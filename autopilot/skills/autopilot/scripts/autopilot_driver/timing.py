"""Durations, the response-time policy and the policy, timer and ask-timer commands."""
import os
import re
import time
from pathlib import Path

from . import common
from .common import die, emit, now, read_json, state_root, write_json
from .ini import ini_active


def go_duration(text):
    """Seconds in a Go duration such as 15m0s or 1h30m; None when unparsable."""
    parts = re.findall(r'(\d+(?:\.\d+)?)(h|ms|m|s)', text or '')
    if not parts:
        return None
    unit = {'h': 3600, 'm': 60, 's': 1, 'ms': 0.001}
    return int(sum(float(n) * unit[u] for n, u in parts))


# How long to wait for the user before taking the recommended answer, and when to remind.
# None = never auto-answer. Override in ~/.config/autopilot/config [timeouts] (or
# AUTOPILOT_CONFIG) and with AUTOPILOT_TIMEOUTS="draft=45m,decide=2h,draft.remind=15m";
# values: 90s, 10m, 1h, never. `decide = 0` (0s, now) means: do not ask, implement.
POLICY = {
    'question':  (600, None, 'planner clarifying question'),
    'choice':    (600, None, 'planner multiple choice'),
    'yesno':     (600, None, 'planner yes/no'),
    'draft':     (1800, 600, 'plan draft review'),
    'text':      (None, None, 'free-text prompt without a safe default'),
    'runtime':   (600, None, 'runner prompt during execution (the run is blocked)'),
    'decide':    (3600, 900, 'implement or stop after the plan explanation; 0: do not ask'),
    'run_start': (1800, 600, 'start a standalone run'),
    'limit':     (1800, None, 'long rate limit: switch executor or wait'),
    'recovery':  (900, None, 'recovery step that needs a choice'),
    'preflight': (600, None, 'preflight choice (worktree, spec override, doc drift, session)'),
    'plan_pick': (None, None, 'which plan to run when several exist'),
    'plan_check': (900, None, 'redesign a plan the runner cannot run well'),
    'plan_review': (1800, None, 'any changes to the finished plan (plan-only flow)'),
    'review_pick': (600, None, "the runner's plan review: External reviewer, Same agent or Skip review"),
    'review_apply': (900, None, "which of the runner's plan review findings to apply"),
    'triage': (900, None, 'one story or an epic: the path of a new task'),
    'design': (3600, 900, 'design (epic) draft review'),
}


# the reason of an implement decision that `[timeouts] decide = 0` made: nobody was asked
NOT_ASKED = 'decide = 0'


def parse_duration(text):
    """Seconds for 90s / 10m / 1h / 1h30m / 600; 0 for now; None for never/off/none."""
    text = str(text).strip().lower()
    if text in ('never', 'off', 'none', ''):
        return None
    if text == 'now':
        return 0
    if text.isdigit():
        return int(text)
    value = go_duration(text)
    if value is None:
        raise ValueError(f'bad duration: {text}')
    return value


def global_autopilot_config():
    """The autopilot config of the user."""
    return Path(os.environ.get('AUTOPILOT_CONFIG') or Path.home() / '.config/autopilot/config')


def autopilot_config_paths(repo=None):
    """Global then repository autopilot config; the repository file wins."""
    paths = [global_autopilot_config()]
    repo = repo or common.git_root()
    if repo:
        paths.append(Path(repo) / '.autopilot/config')
    return paths


def autopilot_config(section, repo=None):
    """Merged [section] of ~/.config/autopilot/config (AUTOPILOT_CONFIG) and <repo>/.autopilot/config
    (repo: the repository, else the one of the current folder)."""
    values = {}
    for cfg in autopilot_config_paths(repo):
        if cfg.exists():
            for sec, key, value in ini_active(cfg.read_text(encoding='utf-8')):
                if sec == section:
                    values[key] = value
    return values


def driver_steps(repo=None):
    """True when the driver runs the steps of a flow itself (the conductor of Story 4). repo: the
    repository of the flow; else the one of the current folder (the watchdog runs outside it).

    The driver runs the steps by default (Story 14). The top-level key `driver_steps` of the
    autopilot config turns it off only with the value `off` (any case); a missing key or any other
    value is on. The repository file (`<repo>/.autopilot/config`) wins over the global one
    (`~/.config/autopilot/config` or AUTOPILOT_CONFIG). The value `off` keeps the old worker path
    for its tests only, so the config template and the docs have no line for it (backlog item
    `docs/backlog/20261211-autopilot-remove-the-worker-path-code.md`).
    """
    values = autopilot_config(None, repo)
    return (values.get('driver_steps') or '').strip().lower() != 'off'


def load_policy(bad=None):
    """{key: {'timeout': s|None, 'remind_before': s|None, 'about': str}} after overrides.

    A value that cannot be read raises ValueError. With a list `bad`, its key goes into the list
    and keeps the built-in time.
    """
    policy = {k: {'timeout': t, 'remind_before': r, 'about': a} for k, (t, r, a) in POLICY.items()}
    overrides = dict(autopilot_config('timeouts'))
    for item in os.environ.get('AUTOPILOT_TIMEOUTS', '').split(','):
        if '=' in item:
            key, value = item.split('=', 1)
            overrides[key.strip()] = value.strip()
    for key, value in overrides.items():
        name, field = (key[:-7], 'remind_before') if key.endswith('.remind') else (key, 'timeout')
        if name not in policy:
            continue
        try:
            seconds = parse_duration(value)
        except ValueError:
            if bad is None:
                raise
            bad.append(key)
            continue
        policy[name][field] = seconds or 0 if field == 'remind_before' else seconds  # 0: off
    for rule in policy.values():
        if rule['remind_before'] and (rule['timeout'] is None
                                      or rule['remind_before'] >= rule['timeout']):
            rule['remind_before'] = None
    return policy


def cmd_policy(args):
    emit({'policy': load_policy(),
          'source': [str(p) for p in autopilot_config_paths() if p.exists()]
          + (['AUTOPILOT_TIMEOUTS'] if os.environ.get('AUTOPILOT_TIMEOUTS') else [])})


def fmt_duration(seconds):
    if seconds is None:
        return 'never'
    if seconds % 3600 == 0:
        return f'{seconds // 3600}h'
    if seconds % 60 == 0:
        return f'{seconds // 60}m'
    return f'{seconds}s'


def clock(seconds_from_now):
    """'17:15 (in 30 min)' for a deadline seconds_from_now away."""
    at = time.strftime('%H:%M', time.localtime(now() + seconds_from_now))
    return f'{at} (in {max(1, round(seconds_from_now / 60))} min)'


def timer_path(tid):
    if not re.fullmatch(r'[\w.-]+', tid):
        die('timer id: letters, digits, dot, dash, underscore')
    return common.make_dirs(state_root() / 'timers') / f'{tid}.json'


def cmd_ask_timer(args, nudge=None):
    """Timer for agent-level questions: start, wait (in chunks), cancel, extend.

    `start --nudge` also starts the process that wakes a chat with no completion notice;
    nudge(id) starts it (qnudge.launch_timer) and its status goes into the result.
    """
    path = timer_path(args.id)
    t = read_json(path, {}) or {}
    if args.action == 'start':
        rule = load_policy().get(args.decision)
        if not rule:
            die(f'unknown decision: {args.decision}; see the policy command')
        timeout = parse_duration(args.seconds) if args.seconds else rule['timeout']
        t = {'decision': args.decision, 'started': now(), 'state': 'pending',
             'deadline': now() + timeout if timeout is not None else None,
             'remind_before': rule['remind_before'], 'reminded': False,
             'text': args.text}  # the form the chat showed: a reminder gives it back
    elif not t:
        die(f'no timer {args.id}')
    elif args.action == 'cancel':
        t['state'] = 'cancelled'
    elif args.action == 'extend':
        seconds = None if args.never else parse_duration(args.by)
        t.update({'deadline': now() + seconds if seconds is not None else None,
                  'reminded': False, 'state': 'pending'})
    elif args.action == 'wait':
        end = now() + args.max
        while t.get('state') == 'pending':
            deadline = t.get('deadline')
            if deadline is None:
                t['state_now'] = 'never'
                break
            remind_at = deadline - t['remind_before'] if t.get('remind_before') else None
            if remind_at and not t.get('reminded') and now() >= remind_at:
                t['reminded'] = True
                write_json(path, t)
                emit({'state': 'reminder', 'left_s': int(deadline - now()),
                      'decision': t['decision'], 'text': t.get('text')})
                return
            if now() >= deadline:
                t['state'] = 'expired'
                break
            if now() >= end:
                write_json(path, t)
                emit({'state': 'pending', 'left_s': int(deadline - now()),
                      'decision': t['decision']})
                return
            time.sleep(1)
            t = read_json(path, t) or t
    write_json(path, t)
    left = int(t['deadline'] - now()) if t.get('deadline') else None
    out = {'state': t.pop('state_now', None) or t['state'], 'decision': t['decision'],
           'left_s': max(0, left) if left is not None else None,
           'waited_min': round((now() - t['started']) / 60, 1)}
    if args.action == 'start' and getattr(args, 'nudge', False) and nudge:
        out['nudge'] = nudge(args.id)
    emit(out)


def cmd_timer(args):
    """Sleep up to S seconds (for timed agent-level questions); prints elapsed time."""
    start = now()
    time.sleep(max(0, args.seconds))
    emit({'ok': True, 'elapsed_s': round(now() - start)})
