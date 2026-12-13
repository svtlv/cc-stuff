"""Wake the owner chat: its terminal tab or its Orca chat, the wake line and desktop notices.

The wake line goes to one target only, in this order (`deliver`): typed into the tab, else
`orca agent send`, else a desktop notification. A missing or failed command goes to the next. So
any terminal and any agent host works, and Orca is optional.
"""
import contextlib
import os
import shutil
import sys

from . import common, hostenv

SENT_TO_AGENT = 'sent to the Orca chat'
NOTIFIED = 'notification'


def host_session_id():
    """The id of the chat that runs this command, in a host that gives one (`hostenv.HOSTS`);
    None elsewhere."""
    ids = (os.environ.get(host.session_id) for host in hostenv.HOSTS if host.session_id)
    return next(filter(None, ids), None)


# Terminals that tell a process which tab it runs in and can type a line into that tab.
# Typing the wake line works for any agent CLI (Claude Code, Codex, Gemini, ...): to the
# agent it is an ordinary user message. {handle} is the tab id, {text} the line.
WAKE_TERMINALS = [
    ('orca', 'ORCA_TERMINAL_HANDLE',
     ['{bin}', 'terminal', 'send', '--terminal', '{handle}', '--text', '{text}', '--enter']),
    ('tmux', 'TMUX_PANE',
     ['{bin}', 'send-keys', '-t', '{handle}', '-l', '{text}', ';', 'send-keys', '-t', '{handle}', 'Enter']),
    ('wezterm', 'WEZTERM_PANE', ['{bin}', 'cli', 'send-text', '--pane-id', '{handle}', '--no-paste', '{text_nl}']),
    ('kitty', 'KITTY_WINDOW_ID', ['{bin}', '@', 'send-text', '--match', 'id:{handle}', '{text_nl}']),
    ('iterm', 'ITERM_SESSION_ID', ['osascript', '-e', '{applescript}']),
]


def own_tab():
    """The terminal tab this command runs in, when its terminal can be typed into; else None."""
    for kind, var, _ in WAKE_TERMINALS:
        handle = os.environ.get(var, '').strip()
        if not handle:
            continue
        tab = {'kind': kind, 'handle': handle}
        if kind == 'orca':
            tab['bin'] = os.environ.get('ORCA_CLI_COMMAND') or shutil.which('orca')
        elif kind == 'tmux':
            tab['bin'] = shutil.which('tmux')
            tab['socket'] = os.environ.get('TMUX', '').split(',')[0] or None
        elif kind == 'kitty':
            tab['bin'] = shutil.which('kitty')
            tab['to'] = os.environ.get('KITTY_LISTEN_ON')
            if not tab['to']:
                continue  # kitty accepts remote control only through its socket
        elif kind == 'iterm':
            tab['handle'] = handle.split(':', 1)[-1]  # w0t0p0:<unique id>
            tab['bin'] = shutil.which('osascript')
        else:
            tab['bin'] = shutil.which(kind)
        if tab.get('bin'):
            return tab
    return None


def wake_argv(tab, text):
    """The command that types text (and Enter) into tab."""
    spec = next(t for k, _, t in WAKE_TERMINALS if k == tab['kind'])
    quoted = text.replace('\\', '\\\\').replace('"', '\\"')
    # no session with the id (a closed tab) is an error: osascript then exits with code 1, so the
    # caller goes on to the next target and does not count the line as sent
    applescript = ('tell application "iTerm2"\nset found to false\nrepeat with w in windows\n'
                   'repeat with t in tabs of w\nrepeat with s in sessions of t\n'
                   f'if id of s is "{tab["handle"]}" then\ntell s to write text "{quoted}"\n'
                   'set found to true\nend if\n'
                   'end repeat\nend repeat\nend repeat\n'
                   'if not found then error "no session with this id"\nend tell')
    values = {'{bin}': tab.get('bin') or '', '{handle}': tab['handle'], '{text}': text,
              '{text_nl}': text + '\r', '{applescript}': applescript}
    argv = []
    for arg in spec:
        for key, value in values.items():
            arg = arg.replace(key, value)
        argv.append(arg)
    if tab['kind'] == 'tmux' and tab.get('socket'):
        argv[1:1] = ['-S', tab['socket']]
    if tab['kind'] == 'kitty' and tab.get('to'):
        argv[1:1] = ['--to', tab['to']]
    return argv


def own_agent():
    """The Orca chat of this command, when `orca agent send` can reach it; else None.

    An Orca chat has an agent id and no terminal tab. The record keeps the resolved `orca` path:
    the supervisor and the watchdog have no ORCA_* variable.
    """
    agent = os.environ.get('ORCA_AGENT_SESSION_ID', '').strip()
    orca = agent and shutil.which(os.environ.get('ORCA_CLI_COMMAND') or 'orca')
    # a relative result is a file of the current folder: another process must never start it
    return {'id': agent, 'bin': orca} if orca and os.path.isabs(orca) else None


def targets_of(record, owner, tab, agent):
    """The `tab` and `agent` of a flow or session record after a call of the chat `owner`.

    A new chat, and a call with a target of its own, replaces both: nothing goes to a pane or a
    chat of an earlier owner. A call with no target of the same (or an unknown) chat keeps them.
    """
    if tab or agent or (owner and record.get('owner') != owner):
        return {'tab': tab, 'agent': agent}
    return {'tab': record.get('tab'), 'agent': record.get('agent')}


def send_commands(record, text):
    """[(how, argv)] for each target of record that a command can reach, in their order."""
    tab, agent, found = record.get('tab'), record.get('agent'), []
    with contextlib.suppress(LookupError, StopIteration, TypeError):  # a damaged record
        if tab:
            found.append((f"typed into the {tab['kind']} tab", wake_argv(tab, text)))
    with contextlib.suppress(LookupError, TypeError):
        if agent:
            found.append((SENT_TO_AGENT, [agent['bin'], 'agent', 'send', agent['id'], text]))
    return found


def reach_chat(record, text):
    """Send the wake line text to the first target of record that works: (how, error).

    how is `typed into the <kind> tab` or SENT_TO_AGENT; it is None when no target worked
    (no notification is tried). error is the end of the output of the last failed command.
    """
    error = None
    for how, argv in send_commands(record, text):
        code, out = common.run_quiet(argv, timeout=20)
        if code == 0:
            return how, error
        error = out[-200:]
    return None, error


def deliver(record, text, notice):
    """Bring the wake line text to the chat of record (its `tab` and `agent`), else show notice.

    text and notice are fixed text and ids only, never repository text: the chat reads the line
    as a message of the user. Returns (how, error): how is `typed into the <kind> tab`,
    SENT_TO_AGENT or NOTIFIED; error is the end of the output of the last failed command, or None.
    """
    how, error = reach_chat(record, text)
    if how:
        return how, error
    notify('autopilot', notice)
    return NOTIFIED, error


def fallback_target():
    """The first target that `deliver` has for the chat of this command: `tab` (with the kind of
    the terminal), `agent`, `notification` or `none`, as (target, kind or None). It sends
    nothing."""
    tab = own_tab()
    if tab:
        return 'tab', tab['kind']
    if own_agent():
        return 'agent', None
    return ('notification' if notice_argv('autopilot', '') else 'none'), None


def notice_argv(title, text):
    """The command of a desktop notification on macOS or Linux, or None: no `osascript`, no
    `notify-send`, or Windows. The title and the text are argv items, so a quote or a backslash
    in them cannot change an AppleScript."""
    if sys.platform == 'darwin' and shutil.which('osascript'):
        return ['osascript', '-e', 'on run argv',
                '-e', 'display notification (item 1 of argv) with title (item 2 of argv)',
                '-e', 'end run', '--', text, title]  # `--`: a text with a leading dash is no option
    if not common.WINDOWS and shutil.which('notify-send'):
        return ['notify-send', '--', title, text]
    return None


def notify(title, text):
    """Show a desktop notification; the status: sent, no-tool or failed.

    no-tool: this system has no command for it (`notice_argv`). failed: the tool exited with a
    non-zero code or did not start.
    """
    argv = notice_argv(title, text)
    if not argv:
        return 'no-tool'
    code, _ = common.run_quiet(argv)
    return 'sent' if code == 0 else 'failed'


def cmd_notify(args):
    """`notify --text T [--title T]`: send a desktop notification; exit code 0 only when sent."""
    status = notify(args.title, args.text)
    common.emit({'sent': status == 'sent', 'status': status})
    if status != 'sent':
        sys.exit(1)  # the chat then uses the notification tool of its host


def wake_mode():
    """type (type into the owner's tab, else notify). AUTOPILOT_WAKE=off is for tests only."""
    return 'off' if os.environ.get('AUTOPILOT_WAKE') == 'off' else 'type'
