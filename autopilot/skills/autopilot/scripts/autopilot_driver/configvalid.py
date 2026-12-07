"""The validity check of the user config files: what a tool itself proves to be not valid.

ralphex and agrouter load a copy of the global and repository files in a temporary folder. The
copy has no comment, no secret, no `vcs_command`, no notification setting and no `log_dir`. So
the check runs no configured command, starts no channel, writes nothing outside the folder,
uses no key and sends no request. The response times of autopilot are parsed in this process.
No result holds a value of a user file or the text of a tool.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import common
from .ini import (config_lines, ini_active, ini_items, key_as_read, quoted_rest, ralphex_items,
                  read_config, section_name, SECRET_ARG, SECRET_KEY, is_secret_key, split_key)
from .timing import parse_duration, POLICY

TIMEOUT_S = 30
SCOPES = ('global', 'local')  # the words of both tools, in the order of the config paths
LOCAL_FILE = {'ralphex': '.ralphex/config', 'agrouter': '.agrouter/config'}
FOLDER_ENV = {'ralphex': 'RALPHEX_CONFIG_DIR', 'agrouter': 'AGROUTER_CONFIG_DIR'}
DROPPED_ENV = ('AGROUTER_CLASSIFIER_API_KEY', 'AGROUTER_DEBUG')
BLOCKED = ('vcs_command', 'notify_channels')  # ralphex runs the one and starts the other
MISSING_PLAN = 'autopilot-config-check-no-such-plan.md'
# `error: load config: load values: parse local config: invalid <key>...`: only plain words stand
# before the key, so no value of a user can pose as it
RUNNER_ERROR = re.compile(r'error: load config: (?:[a-z ]+: )*?(?:parse (global|local) config: )?'
                          r'invalid ([A-Za-z0-9_]+)\b')
# `agrouter: config: [<section>] <key> = <value> (global <path>): ...`
ROUTER_ERROR = re.compile(r'agrouter: config: \[([^\]]+)\]:? ([A-Za-z0-9_.-]+)')
ROUTER_SCOPE = re.compile(r'\((global|local) [^\n]*?[\\/]config\)')


class NotRun(Exception):
    """No tool gave an answer: it did not start or end, it may not start, or the files have no
    setting to load. A later command tries again."""


def items_of(tool, text):
    return (ralphex_items if tool == 'ralphex' else ini_items)(text)


def settings(tool, path):
    """{(section, key)} of the active lines of one user file, as the tool reads it; '' is the top
    section. Empty with no file or with one that cannot be read."""
    try:
        text = read_config(path)
    except (OSError, ValueError):
        return set()
    return {(section or '', key) for _, _, section, key, _ in items_of(tool, text)
            if key is not None}


def left_out(tool, key):
    """True for a key whose line the copy never gets."""
    if is_secret_key(key):
        return True
    name = key_as_read(key).lower()
    if tool == 'agrouter':
        return name == 'log_dir'  # it can point out of the temporary folder
    return name == 'vcs_command' or name.startswith('notify_')


def safe_copy(tool, text):
    """text as the check gives it to the tool: a blank line stands for each line that it must
    not get."""
    lines = config_lines(text)
    kept, gone = set(), set()
    for start, stop, _, key, value in items_of(tool, text):
        if key is None:
            continue
        if left_out(tool, key):
            gone.update(range(start, stop))
            gone.update(quoted_rest(lines, stop, value))
        else:
            kept.update(range(start, stop))
    out = []
    for number, line in enumerate(lines):
        bare = line.strip()
        # outside a setting: a comment, or a broken line that can hold a secret
        loose = number not in kept and (bare.startswith(('#', ';')) or bool(
            section_name(bare) is None and SECRET_KEY.search(bare)))
        out.append('' if loose or number in gone else SECRET_ARG.sub(r'\1<set>', line))
    return '\n'.join(out)


def can_hold(text, names):
    """True when a line of text can still set one of names.

    It reads each line on its own, with both line cuts, and it takes a key as the tool cuts it
    and as the text before the first sign. It is wider than the parser on purpose.
    """
    for raw in config_lines(text) + text.splitlines():
        line = raw.strip()
        if not line or line[0] in '#;':
            continue
        pair = split_key(line, '=:')
        keys = {(pair[0] if pair else '').lower(),
                re.sub(r'["\'`]', '', re.split('[=:]', line, maxsplit=1)[0]).strip().lower()}
        if keys & set(names):
            return True
    return False


def run_tool(argv, folder, env):
    """(stdout, stderr) of one load of the config; NotRun when the tool does not start or end."""
    try:
        res = subprocess.run(**common.command_kwargs(argv), capture_output=True, text=True,
                             encoding='utf-8', errors='replace', timeout=TIMEOUT_S, cwd=folder,
                             env=env, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        raise NotRun from exc
    return res.stdout, res.stderr


def runner_findings(out, err):
    """[(scope or None, section, key)] that ralphex names, [] when it loaded the config, None
    when its answer proves neither."""
    lines = [line.strip() for line in f'{out}\n{err}'.splitlines()]
    failed = next((line for line in lines if line.startswith('error: load config:')), None)
    if failed is None:
        # in a folder with no Git repository, ralphex stops with another error after the load
        return [] if any(line.startswith('error:') for line in lines) else None
    match = RUNNER_ERROR.match(failed)
    return [(match.group(1), '', match.group(2))] if match else None


def decided(out):
    """True for a routing answer of agrouter: it read its config to the end."""
    for line in out.splitlines():
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and 'cli' in data:
            return True
    return False


def router_findings(out, err):
    """runner_findings for the answer of agrouter."""
    lines = [line.strip() for line in f'{err}\n{out}'.splitlines()]
    failed = next((line for line in lines if line.startswith('agrouter: config:')), None)
    if failed is None:
        return [] if decided(out) else None
    match = ROUTER_ERROR.match(failed)
    if not match:
        return None
    scope = ROUTER_SCOPE.search(failed)
    return [(scope.group(1) if scope else None, match.group(1).strip(), match.group(2))]


def copies(tool, paths):
    """{scope: safe copy} of the user files that exist."""
    found = {}
    for scope, path in zip(SCOPES, paths):
        try:
            found[scope] = safe_copy(tool, read_config(path))
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            raise NotRun from exc
    return found


def load(tool, program, texts):
    """(stdout, stderr) of program after it loaded the copies in a new temporary folder."""
    root = Path(tempfile.mkdtemp(prefix='ap-config-check-')).resolve()
    try:
        files = {'global': root / 'global/config', 'local': root / 'work' / LOCAL_FILE[tool]}
        for scope, path in files.items():
            common.make_dirs(path.parent)
            if scope in texts:
                common.write_text_atomic(path, texts[scope])
        env = {k: v for k, v in os.environ.items() if k not in DROPPED_ENV}
        env[FOLDER_ENV[tool]] = str(files['global'].parent)
        argv = [program, MISSING_PLAN] if tool == 'ralphex' \
            else [program, '--api-key=', '-p', 'config check']
        return run_tool(argv, root / 'work', env)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def check(tool, program, paths):
    """The settings of the user files that tool (ralphex or agrouter) proves to be not valid.

    paths: the global file and, in a repository, the repository file. Returns [{section, key,
    file}], [] when the tool loads them, or None when its answer proves neither. NotRun: no
    answer.
    """
    texts = copies(tool, paths)
    if not any(key is not None for text in texts.values()
               for _, _, _, key, _ in items_of(tool, text)):
        raise NotRun
    if tool == 'ralphex' and any(can_hold(text, BLOCKED) for text in texts.values()):
        raise NotRun
    out, err = load(tool, program, texts)
    found = (runner_findings if tool == 'ralphex' else router_findings)(out, err)
    if not found:
        return found
    scope, section, key = found[0]
    # a named file must set the key; else the last file that sets it wins in the tool
    setters = [str(path) for name, path in zip(SCOPES, paths)
               if scope in (None, name) and (section, key) in settings(tool, path)]
    return [{'section': section, 'key': key, 'file': setters[-1]}] if setters else None


def unchecked(tool, key):
    """True for a setting that no check may load alone: a secret, a command that ralphex runs,
    the channels that it starts and the log folder that agrouter writes."""
    name = key_as_read(key).lower()
    return is_secret_key(key) or name in (BLOCKED if tool == 'ralphex' else
                                          ('log_dir',) if tool == 'agrouter' else ())


def unreadable_time(section, key, value):
    """True for a response time that the driver cannot parse."""
    if section != 'timeouts' or key.removesuffix('.remind') not in POLICY:
        return False
    try:
        parse_duration(value)
    except ValueError:
        return True
    return False


def check_setting(tool, program, section, key, lines):
    """Whether tool loads a config that holds only this setting: True, False when it names the
    key, or None when its answer proves neither. NotRun: no answer.

    section is '' for a top key, and lines are the lines of the setting. So another bad line of
    a user file cannot hide a bad setting.
    """
    head = [f'[{section}]'] if section else []
    text = '\n'.join(head + [SECRET_ARG.sub(r'\1<set>', line) for line in lines]) + '\n'
    if tool == 'autopilot':
        return not any(unreadable_time(*found) for found in ini_active(text))
    if not program or tool == 'ralphex' and can_hold(text, BLOCKED):
        raise NotRun
    out, err = load(tool, program, {'global': text})
    found = (runner_findings if tool == 'ralphex' else router_findings)(out, err)
    if not found:
        return None if found is None else True
    return False if found[0][1:] == (section, key) else None


def response_times(paths):
    """[{section, key, file}] of the response times that the driver cannot parse.

    The value of the last file that sets a key counts, as load_policy merges the files.
    """
    effective = {}
    for path in paths:
        try:
            text = read_config(path)
        except (OSError, ValueError):
            continue
        for section, key, value in ini_active(text):
            if section == 'timeouts' and key.removesuffix('.remind') in POLICY:
                effective[key] = value, str(path)
    return [{'section': 'timeouts', 'key': key, 'file': path}
            for key, (value, path) in effective.items()
            if unreadable_time('timeouts', key, value)]
