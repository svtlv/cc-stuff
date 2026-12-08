"""Step 2 of `AP quota-probe`: the CLI's own rate-limit record, read from disk with no call and no
process; and the answer helpers that every step of the probe uses (`quota.py` has the rules).

Layer: this module sits below `quota`. It imports only `account`.
"""
import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from . import account

FRESH_S = 15 * 60  # a record "allowed" or "available" counts for 15 minutes
CLOCK_SKEW_S = 60  # a record this far in the future is still current
TAIL_BYTES = 256 * 1024  # a transcript or a rollout is read from its end only
TRANSCRIPT_FILES = 8  # the newest Claude transcripts that the disk step reads
ROLLOUT_FILES = 5  # the newest Codex rollouts that the disk step reads
MAX_EPOCH = 1e11  # a larger "epoch seconds" value is really milliseconds: no answer
WINDOW_NAMES = ('primary', 'secondary')  # the Codex windows; any other name is ignored
ALLOWED = ('allowed', 'allowed_warning')


def number(value):
    """True for a finite JSON number (a bool is not one)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) \
        and math.isfinite(value)


def epoch(value):
    """The epoch seconds in `value`, or None when it is not a plausible time."""
    return value if number(value) and 0 < value < MAX_EPOCH else None


def iso_epoch(text):
    """Epoch seconds of an ISO time stamp such as `2026-11-10T09:36:25.217Z`, or None."""
    if not isinstance(text, str):
        return None
    m = re.match(r'^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:?\d\d)?$', text.strip())
    if not m:
        return None
    stamp = m.group(1) + ('.' + m.group(2)[:6].ljust(6, '0') if m.group(2) else '')
    zone = m.group(3) or '+00:00'
    stamp += '+00:00' if zone == 'Z' else zone
    try:
        return datetime.fromisoformat(stamp).timestamp()
    except ValueError:
        return None


def iso_text(seconds):
    """The UTC display text of an epoch time."""
    return datetime.fromtimestamp(seconds, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def fresh(stamp, now):
    """True when a record time is younger than 15 minutes (not in the future by more than a skew)."""
    return stamp is not None and -CLOCK_SKEW_S <= now - stamp < FRESH_S


def limited(resets_at, source, resets=None):
    shown = resets or (iso_text(resets_at) if resets_at else None)
    return {'status': 'limited', 'resets_at': resets_at, 'resets': shown, 'source': source}


def free(source):
    return {'status': 'free', 'resets_at': None, 'resets': None, 'source': source}


def by_time(resets_at, source, now, resets=None):
    """`limited` for a future reset time, `free` for a past one."""
    return limited(resets_at, source, resets) if resets_at > now else free(source)


# the disk record ---------------------------------------------------------------------------------

def tail_lines(path):
    """The last lines of a file, newest first. A cut first line is dropped."""
    with open(path, 'rb') as handle:
        handle.seek(0, os.SEEK_END)
        end = handle.tell()
        start = max(0, end - TAIL_BYTES)
        handle.seek(start)
        data = handle.read()
    lines = data.split(b'\n')
    if start > 0:
        lines = lines[1:]
    return [line for line in reversed(lines) if line.strip()]


def home_folder(record, field, name):
    """The config folder of a CLI: the recorded path, else `~/<name>`."""
    value = (record or {}).get(field)
    if isinstance(value, str) and value and value != account.DEFAULT:
        return Path(value)
    return Path.home() / name


def newest_by_time(found, count):
    found.sort(reverse=True)
    return [path for _mtime, path in found[:count]]


def claude_transcripts(root):
    """The newest transcript files under `<root>/projects/<project>/`, newest first."""
    found = []
    try:
        with os.scandir(root / 'projects') as projects:
            for project in projects:
                try:
                    with os.scandir(project.path) as files:
                        for entry in files:
                            if entry.name.endswith('.jsonl') and entry.is_file():
                                found.append((entry.stat().st_mtime, entry.path))
                except OSError:
                    continue  # a file that is not a folder, or a folder we cannot read
    except OSError:
        return []
    return newest_by_time(found, TRANSCRIPT_FILES)


def codex_rollouts(root):
    """The newest rollout files under `<root>/sessions/YYYY/MM/DD/`, newest first."""
    found = []

    def children(path):
        try:
            return sorted((e.name for e in os.scandir(path) if e.is_dir()), reverse=True)
        except OSError:
            return []

    base = root / 'sessions'
    for year in children(base):
        for month in children(base / year):
            for day in children(base / year / month):
                folder = base / year / month / day
                try:
                    for entry in os.scandir(folder):
                        if entry.name.startswith('rollout-') and entry.name.endswith('.jsonl'):
                            found.append((entry.stat().st_mtime, entry.path))
                except OSError:
                    continue
                if len(found) >= ROLLOUT_FILES:
                    return newest_by_time(found, ROLLOUT_FILES)
    return newest_by_time(found, ROLLOUT_FILES)


def find_key(obj, name, depth=4):
    """The first dict under key `name` in nested dicts, or None."""
    if not isinstance(obj, dict) or depth < 0:
        return None
    if isinstance(obj.get(name), dict):
        return obj[name]
    for value in obj.values():
        found = find_key(value, name, depth - 1)
        if found is not None:
            return found
    return None


def newest_record(files, needle, pick, after=None):
    """The newest record that `pick(obj)` returns for a line with `needle`: (time, record).

    The time is the epoch of the line `timestamp` (None when it has none); a record with a time
    beats one without. A malformed line is skipped. With `after`, a record that is older than
    this time, or has no time, is skipped too. The same applies to the time of the carry mark of a
    file: the older records of a copy belong to the account that it came from.
    """
    best = None
    for path in files:
        try:
            lines = tail_lines(path)
        except OSError:
            continue
        since = max((t for t in (after, account.carried_at(path)) if t is not None), default=None)
        for line in lines:
            if needle not in line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            record = pick(obj) if isinstance(obj, dict) else None
            if record is None:
                continue
            stamp = iso_epoch(obj.get('timestamp'))
            if since is not None and (stamp is None or stamp < since):
                continue
            if best is None or (stamp or 0) > (best[0] or 0):
                best = (stamp, record)
    return best


def claude_disk_answer(root, now, notes, login=None):
    """The newest `rate_limit_info` of the Claude transcripts, from after the time `login`."""
    best = newest_record(claude_transcripts(root), b'rate_limit_info',
                         lambda obj: find_key(obj, 'rate_limit_info'), login)
    if best is None:
        notes.append('disk-record: no record')
        return None
    stamp, info = best
    status = info.get('status')
    resets_at = epoch(info.get('resetsAt'))
    if status == 'rejected' and resets_at is not None:
        return by_time(resets_at, 'disk-record', now)
    if status in ALLOWED and fresh(stamp, now):
        return free('disk-record')
    notes.append('disk-record: stale or unclear record')
    return None


def codex_windows(rate_limits):
    """(valid windows as (used_percent, resets_at), True when an unreadable window is exhausted)."""
    valid, unreadable = [], False
    if not isinstance(rate_limits, dict):
        return valid, unreadable
    for name in WINDOW_NAMES:
        window = rate_limits.get(name)
        if not isinstance(window, dict):
            continue
        used, resets_at = window.get('used_percent'), epoch(window.get('resets_at'))
        if number(used) and resets_at is not None:
            valid.append((float(used), resets_at))
        elif number(used) and used >= 100:
            unreadable = True
    return valid, unreadable


def codex_pick(obj):
    """The windows of a `token_count` event that has a valid or an unreadable exhausted window, else None."""
    payload = obj.get('payload')
    if obj.get('type') != 'event_msg' or not isinstance(payload, dict) \
            or payload.get('type') != 'token_count':
        return None
    valid, unreadable = codex_windows(payload.get('rate_limits'))
    return (valid, unreadable) if valid or unreadable else None


def codex_disk_answer(root, now, notes):
    """The newest `token_count` event with a valid window in the Codex rollouts."""
    best = newest_record(codex_rollouts(root), b'token_count', codex_pick)
    if best is None:
        notes.append('disk-record: no record')
        return None
    stamp, (valid, unreadable) = best
    exhausted = [resets_at for used, resets_at in valid if used >= 100 and resets_at > now]
    if exhausted:
        return limited(max(exhausted), 'disk-record')
    if fresh(stamp, now) and not unreadable:
        return free('disk-record')
    notes.append('disk-record: stale or unclear record')
    return None


def disk_step(notes, record, cli, now):
    """The CLI's own record, read from disk with no call and no process.

    After a new login in the Claude folder, its older records belong to the old account.
    """
    if cli == 'codex':
        return codex_disk_answer(home_folder(record, 'codex_home', '.codex'), now, notes)
    return claude_disk_answer(home_folder(record, 'claude_config_dir', '.claude'), now, notes,
                              account.login_time(record))
