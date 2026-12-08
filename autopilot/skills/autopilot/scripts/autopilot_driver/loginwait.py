"""A login that stopped working: the error of the runner, the login status and the one question.

A failed attempt whose last lines say that the Claude or Codex login stopped working is no failure
of the work, so a restart is no help (`failed_tool`). The supervisor pauses the session instead
(supervisor/login.py) and asks once for each tool and account (`ask`). A session of no flow with
flow.json shows the same text as its own prompt.

The status of a login is `{logged_in, expires}` from `claude auth status --json` or
`codex login status` (`status`): no model call and no read of a credential file. Nothing else of
the answer is kept, so no name, email or organization reaches a file, an event or a message.
The login works again when its status becomes good, or when it gets a new expiry (`renewed`). A
status that was good already when the pause began says nothing: only the user knows then.

Layer: above `questions`, below `supervisor/`.
"""
import contextlib
import datetime
import json
import os
import re
import shutil
import tempfile

from . import account, common, guard, hostenv, questions, toolcheck, tools
from .flows import flow_questions, load_flow, unanswered
from .sessions import ENDED

COMMANDS = {'claude': 'claude auth login', 'codex': 'codex login'}
STATUS_ARGS = {'claude': ('auth', 'status', '--json'), 'codex': ('login', 'status')}
STATUS_TIMEOUT_S = 20
SENDER = 'autopilot'  # of the login question: no worker asks it

LAST_LINES = 15  # the lines of a failed attempt that can name its login error
# Wording that only one CLI uses for a login that stopped working. A wrong match stops a run until
# the user answers, so each phrase is long: the output of a task can hold shorter ones. The runner
# wraps a long line, so these match the last lines joined with one space
PHRASES = {
    'claude': re.compile(r'(?i)this login reached its time limit and cannot be renewed|'
                         r'OAuth token has expired\. Please obtain a new token|'
                         r'(?:·|-) Please run /login\b'),
    'codex': re.compile(r'(?i)your access token could not be refreshed|'
                        r'Provided authentication token is expired|'
                        r'please run `?codex login\b'),
}
# the prefix of both CLIs for a refused login: the tool is the one that runs now
EITHER = re.compile(r'Failed to authenticate[.:] ')
# a short text counts only at the start of a line of the CLI: other tools print it too
LINE = re.compile(r'(?i)^(?:(?:ERROR|agrouter):\s*(claude|codex)\b.*\bnot logged in\b|'
                  r'not logged in\b|please run (claude) auth login\b)')


def failed_tool(lines, default):
    """The tool (`claude` or `codex`) whose login the last lines of a failed attempt say stopped
    working, or None.

    lines: the clean, non-empty lines. default: the tool that runs now, for wording that names
    no tool.
    """
    lines = lines[-LAST_LINES:]
    text = ' '.join(lines)
    found = [(max(m.start() for m in rx.finditer(text)), tool)
             for tool, rx in PHRASES.items() if rx.search(text)]
    if found:
        return max(found)[1]  # the last one is the error that ended the run
    if EITHER.search(text):
        return default
    named = [m for m in map(LINE.match, lines) if m]
    return (named[-1][1] or named[-1][2] or default).lower() if named else None


# --- the status

def expiry(value):
    """The epoch seconds of an ISO time text, or None."""
    if not isinstance(value, str):
        return None
    try:
        at = datetime.datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
        return at.timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def status(tool, meta):
    """{logged_in, expires} of the login of `tool` that the session of `meta` runs under, or None
    when the check cannot tell. expires: epoch seconds, or None."""
    env = account.env_for(meta.get('account'), hostenv.clean_env())
    # never a program of the repository: its text is not trusted
    path = toolcheck.lookup(tool, tools.machine(meta.get('repo'), env))[0]
    if not path:
        return None
    folder = tempfile.mkdtemp(prefix='ap-login-')  # no project file changes the answer
    try:
        code, out = common.run_quiet([path, *STATUS_ARGS[tool]], cwd=folder, env=env,
                                     timeout=STATUS_TIMEOUT_S, stderr=False)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if code is None:
        return None
    if tool == 'codex':
        return {'logged_in': code == 0, 'expires': None}
    try:
        found = json.loads(out)
        logged_in = found['loggedIn'] is True and code == 0
    except (ValueError, LookupError, TypeError):
        return None
    return {'logged_in': logged_in, 'expires': expiry(found.get('loginExpiresAt'))}


def good(found, t):
    """True for a status of a login that works at the time t."""
    return bool(found) and found['logged_in'] and (found['expires'] is None or found['expires'] > t)


def renewed(first, found, t):
    """True when the login works again: its status changed from `first`, the one at the start of
    the pause, to a good one or to a new expiry. An unknown status says nothing."""
    if first is None or not good(found, t):
        return False
    return not good(first, t) or found['expires'] != first['expires']


# --- the question

def folder_of(tool, record):
    """The config folder of `tool` in an account record, or `default`."""
    values = account.fields_of(record)
    if values is None:
        return account.DEFAULT
    return values[0] if tool == 'claude' else values[1]


def command_text(tool, record):
    """The login command of `tool` for the user, with the config folder of the account."""
    folder = folder_of(tool, record)
    if folder == account.DEFAULT:
        return f'`{COMMANDS[tool]}`'
    name = account.ENV_NAMES[0 if tool == 'claude' else 1]
    return f'`{COMMANDS[tool]}` with {name} set to {folder}'


def question_text(tool, record):
    """The question of a pause: fixed words, the tool and the config folder, nothing else."""
    return (f'The {tool} login does not work any more. Run {command_text(tool, record)}, then '
            'reply done: the work goes on from the same step.')


def ask(flow, tool, record, keep):
    """The id of the one open login question of a tool and account in the flow.

    keep(qid) records that the caller waits for it, under the same lock as `release`, so the
    question is never cancelled between the two.
    """
    text = question_text(tool, record)
    with common.file_lock(common.flow_dir(flow) / 'login.lock'):
        qid = next((q['qid'] for q in flow_questions(flow) if q.get('from') == SENDER
                    and q.get('question') == text and unanswered(q)), None)
        # `recovery`: a critical question, so an agent never answers it unshown. With no
        # recommendation it has no default
        qid = qid or questions.add(flow, SENDER, text, 'the run is paused until the login works',
                                   'recovery', kind='question')['qid']
        keep(qid)
        return qid


def answered(flow, qid):
    """What became of the login question: `answered`, `gone` (cancelled, stale or lost), or None
    while it waits for the user."""
    q = next((q for q in flow_questions(flow) if q.get('qid') == qid), None)
    if q is not None and unanswered(q):
        return None
    return 'answered' if q and (q.get('answer') or q.get('kept_answer')) else 'gone'


def waiters(flow, qid, own):
    """The other sessions of the flow that wait for the login question qid: not ended, and not
    resumed as another session. A lost one counts: its next supervisor goes on with the wait."""
    metas = {sid: meta for sid, meta in guard.session_metas().items()
             if meta.get('flow') == flow}
    resumed = {meta.get('restore_from') for meta in metas.values()}
    found = []
    for sid in sorted(set(metas) - resumed - {own}):
        st = common.read_json(common.state_root() / 'sessions' / sid / 'state.json', {}) or {}
        if st.get('status') not in ENDED and (st.get('login') or {}).get('qid') == qid:
            found.append(sid)
    return found


def forget(sdir, why):
    """A session that ended with no supervisor waits no longer: release its login question."""
    flow = (common.read_json(sdir / 'session.json', {}) or {}).get('flow')
    st = common.read_json(sdir / 'state.json', {}) or {}
    qid = (st.get('login') or {}).get('qid')
    if qid and st.get('status') in ENDED and load_flow(flow) is not None:
        with contextlib.suppress(OSError, ValueError):  # a busy queue never stops a stop
            release(flow, qid, sdir.name, why)


def release(flow, qid, session, why):
    """Cancel the login question when no other session waits for it than `session`."""
    with common.file_lock(common.flow_dir(flow) / 'login.lock'):
        if not waiters(flow, qid, session):
            questions.cancel(flow, why, qid=qid)
