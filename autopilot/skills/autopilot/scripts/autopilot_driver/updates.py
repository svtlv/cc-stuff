"""Tool versions, release lookup and pending or skipped updates."""
import json
import os
import re
import shutil
import threading
import time
import urllib.request
from pathlib import Path

from . import common, templaterecord
from .common import CLI_NAMES, ROUTER, state_root


def latest_release(repo, contains=None, timeout=10):
    url = f'https://api.github.com/repos/{repo}/releases?per_page=10'
    req = urllib.request.Request(url, headers={'User-Agent': 'autopilot-skill',
                                               'Accept': 'application/vnd.github+json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for rel in json.loads(resp.read().decode()):
                tag = rel.get('tag_name', '')
                if rel.get('draft') or (contains and contains not in tag):
                    continue
                return tag
    except (OSError, ValueError):
        return None
    return None


def tool_info(name, env=None, fresh=False):
    """{path, version line} of a tool; env: the environment of the lookup and the run.

    The line comes from the record while the tool file is the same, so no process starts.
    fresh (the setup commands) reads it again.
    """
    path = shutil.which(name) if env is None else shutil.which(name, path=env.get('PATH', ''))
    if not path and os.path.isfile(name):  # a file path that PATHEXT does not list (.py on Windows)
        path = name
    if not path:
        return {'path': None, 'version': None}
    stamp = templaterecord.file_stamp(path)  # before the run: an upgrade during it shows later
    version = None if fresh or not stamp else templaterecord.cached_version(path, stamp)
    if version is None:
        code, out = common.run_quiet([path, '--version'], env=env)
        version = out.splitlines()[0] if out else None
        if code == 0 and version and stamp:
            templaterecord.keep_version(path, stamp, version)
    return {'path': path, 'version': version}


# where the newest releases come from: doctor key -> (GitHub repository, tag filter)
UPDATE_SOURCES = {'cli': ('svtlv/ralphex', '-windows'), 'router': ('svtlv/agrouter', None)}
UPDATE_INTERVAL = 24 * 3600   # how long a release lookup stays fresh
UPDATE_RETRY = 3600       # a failed lookup (offline, GitHub limit) is retried after an hour


def install_via(path):
    """How a tool was installed, from where it lives: brew, package, script, go or None (unknown).

    brew, package (.deb/.rpm in /usr/bin) and script (the release installers) are the
    supported ways; go marks an old `go install` copy that setup replaces."""
    if not path:
        return None
    where, real = Path(path), str(Path(path).resolve()).replace('\\', '/')
    if '/Caskroom/' in real or '/Cellar/' in real or where.as_posix().startswith(
            ('/opt/homebrew/', '/home/linuxbrew/')):
        return 'brew'
    if where.parent.as_posix() == '/usr/bin':
        return 'package'
    local = os.environ.get('LOCALAPPDATA')
    if where.parent == Path.home() / '.local/bin' or (
            local and where.parent.parent == Path(local) / 'Programs'):
        return 'script'
    gobin = os.environ.get('GOBIN') or Path(os.environ.get('GOPATH') or Path.home() / 'go') / 'bin'
    if where.parent == Path(gobin):
        return 'go'
    return None


def other_copies(name, first):
    """Other copies of a command later on PATH: an upgrade must replace the first one."""
    seen, out = {os.path.normcase(str(Path(first).resolve()))} if first else set(), []
    for folder in os.environ.get('PATH', '').split(os.pathsep):
        found = folder and shutil.which(name, path=folder)
        key = found and os.path.normcase(str(Path(found).resolve()))
        if found and key not in seen:
            seen.add(key)
            out.append(found)
    return out


def version_tag(text):
    """'v1.7.0-windows.4' from 'ralphex v1.7.0-windows.4'; the text itself when no version is in it."""
    m = re.search(r'v?\d+\.\d+\.\d+(?:-[\w.]+)?', text or '')
    return m.group(0) if m else text


def update_cache_path():
    return state_root() / 'updates.json'


def read_update_cache():
    try:
        data = json.loads(update_cache_path().read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_update_cache(data):
    path = update_cache_path()
    try:
        common.atomic_write(path, json.dumps(data, indent=1))
    except OSError:
        pass  # the check still works, it just runs again next time


def fetch_latest():
    """{'cli': tag|None, 'router': tag|None}; AUTOPILOT_LATEST="cli=v1,router=v2" stands in for GitHub."""
    fake = os.environ.get('AUTOPILOT_LATEST')
    if fake is not None:
        pairs = dict(item.split('=', 1) for item in fake.split(',') if '=' in item)
        return {key: pairs.get(key) or None for key in UPDATE_SOURCES}
    found = {}
    threads = [threading.Thread(target=lambda k=k, r=r, c=c: found.__setitem__(
        k, latest_release(r, c, timeout=5)), daemon=True) for k, (r, c) in UPDATE_SOURCES.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join(12)
    return {key: found.get(key) for key in UPDATE_SOURCES}


def latest_versions(force=False):
    """(latest tags, how they were got: fresh / cached / off, skipped tags per tool).

    The lookup runs at most once per UPDATE_INTERVAL (24h), so each start of a skill costs no
    GitHub request; force (doctor --latest) always asks GitHub.
    """
    cache = read_update_cache()
    skipped = cache.get('skipped') or {}
    interval = UPDATE_INTERVAL
    latest = cache.get('latest') or {}
    complete = all(latest.get(key) for key in UPDATE_SOURCES)
    fresh_for = interval if complete else min(interval or 0, UPDATE_RETRY)
    if not force and latest and time.time() - cache.get('checked', 0) < fresh_for:
        return latest, 'cached', skipped
    latest = fetch_latest()
    cache.update(checked=time.time(), latest=latest)
    write_update_cache(cache)
    return latest, 'fresh', skipped


def pending_updates(info, latest):
    """Installed tools with a newer release: one entry per tool, newest tag and how to reach it."""
    out = []
    for key, name in (('cli', info['cli'].get('name') or CLI_NAMES[0]), ('router', ROUTER)):
        tool, tag = info.get(key) or {}, latest.get(key)
        have, want = runner_version(tool.get('version')), runner_version(tag)
        if not tool.get('path') or have is None or want is None or want <= have:
            continue
        out.append({'tool': name, 'key': key, 'installed': version_tag(tool['version']),
                    'latest': tag, 'path': tool['path'], 'via': install_via(tool['path']),
                    'other_copies': other_copies(name, tool['path'])})
    return out


def skip_updates(updates):
    """Do not offer these releases again; a newer release is offered as usual."""
    cache = read_update_cache()
    skipped = cache.get('skipped') or {}
    for item in updates:
        skipped[item['tool']] = item['latest']
    cache['skipped'] = skipped
    write_update_cache(cache)


def runner_version(text):
    """(1, 7, 0, 4) from 'ralphex v1.7.0-windows.4'; None when the version is unknown."""
    m = re.search(r'v?(\d+)\.(\d+)\.(\d+)(?:-windows\.(\d+))?', text or '')
    return tuple(int(g or 0) for g in m.groups()) if m else None
