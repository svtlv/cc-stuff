"""`AP quota-probe`: is the account free, or limited until a reset time?

Story 6 must tell a limit of the runner account from the quota of the chat account. The probe
answers for the account of the current environment (`account.current()`). It follows the token
budget: it makes no model call unless nothing else answers.

Settled answer 9 of Story 5 (which quota probe): a built-in order, no config key. Each step that
gives no answer goes on to the next step.

1. The limit episode. Take the newest open episode (`state.json` `limit` set) of a session with
   the same account. A future `resets_at` gives `limited`; a past one gives `free`. No process
   starts.
2. The CLI's own rate-limit record, read from disk with no call and no process.
   - Claude: `rate_limit_info` (`status`, `resetsAt`) in the transcripts under
     `<CLAUDE_CONFIG_DIR or ~/.claude>/projects/`. `rejected` with a future `resetsAt` gives
     `limited`; `rejected` with a past one gives `free`; `allowed` or `allowed_warning` younger
     than 15 minutes gives `free`; an older `allowed` gives no answer.
   - Codex: the nested `rate_limits` of the `token_count` events in the rollouts under
     `<CODEX_HOME or ~/.codex>/sessions/` (the Codex rule below).
3. Only when nothing answers: one cheap `claude -p` call (smallest model, no tools, a fixed
   one-word prompt, with a timeout and a kill of the process tree). Exit 0 gives `free`. Output
   with limit wording (`STRONG_LIMIT_RE`, `LIMIT_LINE_RE`) gives `limited` with `parse_reset`.
   Any other failure (not logged in, offline, timeout) ends with an error that names it: the
   probe never guesses. The call runs in the quota folder of the state (so no project file is
   read), under `account.env_for(current, hostenv.clean_env())` (so it uses the current
   account), and with no hook and no MCP server. Codex has no step 3: with no answer it ends
   with an error that says so, with no call and no cache.

agrouter's classifier is never called by the probe: it spends classifier tokens, and agrouter
1.0.x prints no `readiness` in decision mode. Change from the epic: the epic names agrouter's
quota data as step 2. This probe builds no agrouter step now. agrouter's quota check
(`sdk-control-usage-v1`) is an undocumented control protocol with a known gap (it reports
`not_reported` on the Claude Ultra plan), and a copy here would be a second code base for the
same protocol and the same gap. agrouter 1.0.x has no prompt-free quota command. When one exists,
the probe adds it as a new step between 1 and 2 (see the backlog item for it).

The "no answer" rule, for every step: a missing, null, renamed or unknown field, an unknown
window name, non-JSON output, a malformed line, a timeout, a missing tool or a non-zero exit is
"no answer". The probe goes on to the next step. It never raises: a wrapper turns every
exception into "no answer" and a short note. Only a clear "exhausted" window with a reset time
gives `limited`. Only a clear "available" record gives `free`. Anything else is "no answer". The
output has a short `notes` list of the steps that gave no answer and why (for example
`limit-episode: no reset time`, `disk-record: no record`). It never holds a raw reply.

The Codex rule (real shape of a rollout): a `token_count` event has `payload.rate_limits`, which
is `null` in many events (no answer), else the windows `primary` and `secondary`, each
`{used_percent, window_minutes, resets_at}` (epoch seconds). A window that is missing, null or
not an object, or has a non-number field, is skipped. The newest event with a valid window
answers: `limited` when a valid window has `used_percent` of 100 or more and a future
`resets_at` (the reset time is the latest of those; a window at 100 with a past reset does not
count); else `free` when the event is younger than 15 minutes, else no answer. A skipped window
at 100 or more with no usable reset time is an exhausted window that the probe cannot read, so
the event never gives `free`. `limit_id`, `limit_name`, `credits`, `plan_type` and
`rate_limit_reached_type` are not used.

The cache of step 3 is `<state>/quota/<account.key>.json` (one file for each full account
record): `{checked_at, kind: free|limited|error, resets_at, message}`. It holds no secret and no
raw reply: `message` is the reset text of a limit, or the name of the failure. `free` and
`error` are returned for 10 minutes after `checked_at`, so a failing call is not repeated
either. `limited` is returned until its `resets_at` (10 minutes when the text gave no time); a
past reset is not returned, so the probe asks once more. A lock file in that folder makes two
probes at the same time wait, so the second reads the cache. The output of step 3 has `cached`
and `checked_at`; `model_call` is true only for the probe that made the call.

The limit of this guard: the 10-minute window is what enforces "at most one call per wake-up",
because a wake-up is not a stored unit. A wake-up that comes sooner than 10 minutes after a call
reuses the cache, so a cached `free` can hide a limit that came within the 10 minutes. This is
accepted: steps 1 and 2 run before the cache on every probe, so a limit that a runner hit leaves
an episode (step 1) or a disk record (step 2) that beats the cached `free`. Only a limit that
came in the last 10 minutes with no episode and no disk record stays hidden until the cache
ends. The output shows `cached` and `checked_at`, so the caller can see it.

A limit episode that names its tool (`claude` or `codex`) counts only for a probe of that CLI. An
episode that names no tool counts for both.

The probe never reads or prints a credential file. It uses the CLIs' own login. The output holds
the account record and its label (no token), the status, the reset time and the source.

Layer: this module sits with `sessions`. It imports `account`, `sessions`, `limits`, `patterns`,
`hostenv`, `ini` and `common`.
"""
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import account, common, hostenv, limits, sessions
from .ini import cli_config_paths, merged
from .patterns import LIMIT_LINE_RE, STRONG_LIMIT_RE

CLIS = ('claude', 'codex')
FRESH_S = 15 * 60  # a record "allowed" or "available" counts for 15 minutes
CLOCK_SKEW_S = 60  # a record this far in the future is still current
TAIL_BYTES = 256 * 1024  # a transcript or a rollout is read from its end only
TRANSCRIPT_FILES = 8  # the newest Claude transcripts that the disk step reads
ROLLOUT_FILES = 5  # the newest Codex rollouts that the disk step reads
RECENT_SESSIONS = 20  # the newest sessions that the episode step looks at
MAX_EPOCH = 1e11  # a larger "epoch seconds" value is really milliseconds: no answer
WINDOW_NAMES = ('primary', 'secondary')  # the Codex windows; any other name is ignored
ALLOWED = ('allowed', 'allowed_warning')
CACHE_S = 10 * 60  # step 3: a result is reused for 10 minutes (a `limited` one until its reset)
CALL_TIMEOUT_S = 60  # step 3: the longest wait for the cheap call
CALL_PROMPT = 'Reply with the single word: ok'
# smallest model, low effort, no tools, no saved session, no MCP server, no hook
CALL_FLAGS = ('-p', '--model', 'haiku', '--effort', 'low', '--tools', '', '--no-session-persistence',
              '--strict-mcp-config', '--settings', '{"disableAllHooks":true}')
CACHE_KINDS = ('free', 'limited', 'error')
# the failure names: fixed words, never a part of the reply
FAILURES = ((re.compile(r'(?i)not logged in|/login|invalid api key|authentication'),
             'claude is not logged in'),
            (re.compile(r'(?i)ECONNREFUSED|ENOTFOUND|ETIMEDOUT|unable to connect|network|offline'),
             'claude could not reach the network'))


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


def default_cli():
    """The executor of the repository config, else `claude`."""
    try:
        effective = merged(cli_config_paths(common.git_root())).get('', {})
        value = effective.get('executor')
    except (OSError, ValueError):
        value = None
    return value if value in CLIS else 'claude'


def limited(resets_at, source, resets=None):
    shown = resets or (iso_text(resets_at) if resets_at else None)
    return {'status': 'limited', 'resets_at': resets_at, 'resets': shown, 'source': source}


def free(source):
    return {'status': 'free', 'resets_at': None, 'resets': None, 'source': source}


def by_time(resets_at, source, now, resets=None):
    """`limited` for a future reset time, `free` for a past one."""
    return limited(resets_at, source, resets) if resets_at > now else free(source)


# step 1: the limit episode ------------------------------------------------------------------

def session_folders(session):
    """The session folders that step 1 reads, newest first, and a note when `session` is unknown."""
    root = common.state_root() / 'sessions'
    if session:
        text = str(session)
        for path in (Path(text), root / text if not re.search(r'[\\/]', text) else None):
            if path is not None and (path / 'session.json').exists():
                return [path], None
        return [], 'limit-episode: unknown session'
    return [root / s['session'] for s in sessions.list_sessions()[:RECENT_SESSIONS]], None


def episode_step(notes, record, cli, session, now):
    """The newest open episode of a session with the same account gives the answer."""
    folders, problem = session_folders(session)
    if problem:
        notes.append(problem)
        return None
    seen = {'open': 0, 'old': 0, 'other': 0}

    def noted(*more):
        """Add the notes of the skipped episodes, then `more`; None, so a step can return it."""
        if seen['old']:
            notes.append('limit-episode: no account record')
        notes.extend(more)

    for folder in folders:
        episode = (common.read_json(folder / 'state.json', {}) or {}).get('limit')
        if not isinstance(episode, dict):
            continue
        seen['open'] += 1
        if account.fields_of(episode.get('account')) is None:
            seen['old'] += 1  # an old session: its account is unknown, so it makes no claim
            continue
        tool = episode.get('tool')
        if not account.same(episode.get('account'), record) or \
                (tool in CLIS and tool != cli):
            seen['other'] += 1
            continue
        resets_at = epoch(episode.get('resets_at'))
        if resets_at is None:
            # the newest episode of this account has only text: ask the next step
            return noted('limit-episode: no reset time')
        noted()
        text = episode.get('resets') if isinstance(episode.get('resets'), str) else None
        return by_time(resets_at, 'limit-episode', now, text)
    more = []
    if seen['other']:
        more.append('limit-episode: only episodes of other accounts')
    if not seen['open']:
        more.append('limit-episode: no open episode')
    return noted(*more)


# step 2: the disk record of the CLI ---------------------------------------------------------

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


def newest_record(files, needle, pick):
    """The newest record that `pick(obj)` returns for a line with `needle`: (time, record).

    The time is the epoch of the line `timestamp` (None when it has none); a record with a time
    beats one without. A malformed line is skipped.
    """
    best = None
    for path in files:
        try:
            lines = tail_lines(path)
        except OSError:
            continue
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
            if best is None or (stamp or 0) > (best[0] or 0):
                best = (stamp, record)
    return best


def claude_disk_answer(root, now, notes):
    """The newest `rate_limit_info` of the Claude transcripts."""
    best = newest_record(claude_transcripts(root), b'rate_limit_info',
                         lambda obj: find_key(obj, 'rate_limit_info'))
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
    """The CLI's own record, read from disk with no call and no process."""
    if cli == 'codex':
        return codex_disk_answer(home_folder(record, 'codex_home', '.codex'), now, notes)
    return claude_disk_answer(home_folder(record, 'claude_config_dir', '.claude'), now, notes)


# step 3: one cheap call, and its cache ------------------------------------------------------

def cache_file(record):
    return common.state_root() / 'quota' / f'{account.key(record)}.json'


def cached_result(record, now):
    """The cache entry of this account that still holds, else None."""
    entry = common.read_json(cache_file(record), None)
    if not isinstance(entry, dict) or entry.get('kind') not in CACHE_KINDS:
        return None
    checked, resets_at = epoch(entry.get('checked_at')), epoch(entry.get('resets_at'))
    if checked is None or checked > now + CLOCK_SKEW_S:
        return None
    if entry['kind'] == 'limited' and resets_at is not None:
        return entry if resets_at > now else None  # a past reset: ask again, once
    return entry if now - checked < CACHE_S else None


def store_result(record, entry):
    """Write the cache entry. A folder that cannot be written loses the cache, not the answer."""
    try:
        cache_file(record).parent.mkdir(parents=True, exist_ok=True)
        common.write_json(cache_file(record), entry)
    except OSError:
        pass


def stop_tree(proc):
    """Kill the process tree of a call that timed out, then reap it."""
    try:
        if common.WINDOWS:
            common.kill_tree(proc.pid)
        else:  # the call has a session of its own, so its group holds the whole tree
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        proc.communicate(timeout=5)
    except (OSError, subprocess.SubprocessError):
        proc.kill()


def run_call(claude, env, folder):
    """(exit code, output) of the cheap call, or ('timeout' | 'start', '') when it has none."""
    argv = [claude, *CALL_FLAGS, '--', CALL_PROMPT]
    group = common.NO_WINDOW if common.WINDOWS else {'start_new_session': True}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen(**common.command_kwargs(argv), cwd=folder, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                                errors='replace', **group)
    except OSError:
        return 'start', ''
    try:
        output, _ = proc.communicate(timeout=CALL_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        stop_tree(proc)
        return 'timeout', ''
    return proc.returncode, output or ''


def judge(code, output):
    """(kind, resets_at, message) of a finished call. The message never holds the reply."""
    if code == 'timeout':
        return 'error', None, f'the claude call timed out after {CALL_TIMEOUT_S} s'
    if code == 'start':
        return 'error', None, 'the claude call did not start'
    if code == 0:
        return 'free', None, None
    for line in output.splitlines():
        if STRONG_LIMIT_RE.search(line) or LIMIT_LINE_RE.search(line):
            stamp, shown = limits.parse_reset(line)
            return 'limited', epoch(stamp), shown
    name = next((text for pattern, text in FAILURES if pattern.search(output)), None)
    return 'error', None, name or f'the claude call failed (exit code {code})'


def from_result(entry, cached):
    """The answer of a cache entry (`cached`) or of a new call."""
    extra = {'model_call': not cached, 'cached': cached, 'checked_at': entry['checked_at']}
    text = entry.get('message') if isinstance(entry.get('message'), str) else None
    if entry['kind'] == 'error':
        return dict(extra, status='error', source='model-call',
                    message=text or 'the claude call failed')
    if entry['kind'] == 'limited':
        return dict(extra, **limited(epoch(entry.get('resets_at')), 'model-call', text))
    return dict(extra, **free('model-call'))


def model_step(notes, record, now):
    """Step 3 for Claude: the cached result of the last call, else one new call."""
    entry = cached_result(record, now)
    if entry is not None:
        return from_result(entry, True)
    claude = shutil.which('claude')
    if not claude:
        notes.append('model-call: the claude CLI was not found')
        return None
    env = account.env_for(record, hostenv.clean_env())
    # one probe at a time: a second one waits, then reads what the first one cached
    with common.file_lock(cache_file(record).with_suffix('.lock'), wait=CALL_TIMEOUT_S + 15):
        now = common.now()
        entry = cached_result(record, now)
        if entry is not None:
            return from_result(entry, True)
        kind, resets_at, message = judge(*run_call(claude, env, cache_file(record).parent))
        entry = {'checked_at': now, 'kind': kind, 'resets_at': resets_at, 'message': message}
        store_result(record, entry)
        return from_result(entry, False)


# the probe -----------------------------------------------------------------------------------

def attempt(name, step, notes, *args):
    """Run one step. Any exception is "no answer" and a short note (never the message)."""
    try:
        return step(notes, *args)
    except Exception as exc:  # the probe never raises
        notes.append(f'{name}: failed ({type(exc).__name__})')
        return None


def finish(answer, record, cli, notes, now):
    """The output of an answered probe."""
    resets_at = answer.get('resets_at')
    out = {'ok': True, 'status': answer['status'], 'resets_at': resets_at,
           'resets': answer.get('resets'),
           'resets_in_s': max(0, int(resets_at - now)) if resets_at else None,
           'source': answer['source'], 'model_call': answer.get('model_call', False),
           'account': dict(record, label=account.label(record)), 'cli': cli, 'notes': notes}
    for name in ('cached', 'checked_at'):  # only the answers of step 3 have them
        if name in answer:
            out[name] = answer[name]
    return out


def failure(message, record, cli, notes, call=None):
    """The output of a probe with no answer: an error that names the reason.

    `call` is the failed answer of step 3: its source, `model_call`, `cached` and `checked_at`.
    """
    out = {'ok': False, 'status': None, 'error': message, 'resets_at': None, 'resets': None,
           'resets_in_s': None, 'source': None, 'model_call': False,
           'account': dict(record, label=account.label(record)), 'cli': cli, 'notes': notes}
    for name in ('source', 'model_call', 'cached', 'checked_at'):
        if call and name in call:
            out[name] = call[name]
    return out


def probe(cli=None, session=None):
    """The quota answer for the account of this environment. It never raises."""
    record = account.current()
    cli = cli if cli in CLIS else default_cli()
    notes = []
    now = common.now()
    answer = attempt('limit-episode', episode_step, notes, record, cli, session, now)
    if answer is None:
        answer = attempt('disk-record', disk_step, notes, record, cli, now)
    if answer is None and cli == 'claude':
        answer = attempt('model-call', model_step, notes, record, now)
    if answer is None:
        steps = 'the limit episode or the disk record of the codex CLI (it has no model call)' \
            if cli == 'codex' else 'the limit episode, the disk record or the model call'
        return failure('no answer from ' + steps, record, cli, notes)
    if answer['status'] == 'error':
        return failure(answer['message'], record, cli, notes, answer)
    return finish(answer, record, cli, notes, now)


def cmd_quota_probe(args):
    """`AP quota-probe [--cli claude|codex] [--session ID]`: free, or limited until a time."""
    result = probe(getattr(args, 'cli', None), getattr(args, 'session', None))
    common.emit(result)
    if not result['ok']:
        sys.exit(1)
