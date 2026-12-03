"""Wake the owner chat: its terminal tab, the typed wake line and desktop notices."""
import os
import shutil
import sys

from . import common


def host_session_id():
    """The chat that runs this command (Claude Code or Codex), or None elsewhere."""
    return os.environ.get('CLAUDE_CODE_SESSION_ID') or os.environ.get('CODEX_THREAD_ID')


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
    applescript = ('tell application "iTerm2"\nrepeat with w in windows\n'
                   'repeat with t in tabs of w\nrepeat with s in sessions of t\n'
                   f'if id of s is "{tab["handle"]}" then tell s to write text "{quoted}"\n'
                   'end repeat\nend repeat\nend repeat\nend tell')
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


def notify(title, text):
    """A desktop notification, best effort: macOS, Linux; nothing elsewhere."""
    if sys.platform == 'darwin' and shutil.which('osascript'):
        msg = text.replace('\\', '').replace('"', "'")
        common.run_quiet(['osascript', '-e', f'display notification "{msg}" with title "{title}"'])
    elif shutil.which('notify-send'):
        common.run_quiet(['notify-send', title, text])


def wake_mode():
    """type (type into the owner's tab, else notify). AUTOPILOT_WAKE=off is for tests only."""
    return 'off' if os.environ.get('AUTOPILOT_WAKE') == 'off' else 'type'
