"""The facts of each agent host, and the clean environment of the supervisor and the runner.

`HOSTS` is the one table of the agent hosts: the variables that show a host, the id of its chat,
its sandbox, the headless command of a decision model (`headless_of`) and the flags that pick its
model and effort (`model_args`). `procinfo.detect_host`,
`wake.host_session_id` and `clean_env` read it at call time.
So a new host needs one row there, and no other code ("Add a New Host" in `hosts.md`).

The chat that starts a run sets session variables (`CLAUDECODE`, `ORCA_*`, `CLAUDE_CODE_*`,
`CODEX_THREAD_ID`, `CODEX_SANDBOX*` and others). A process that keeps them can think it runs
inside that chat, and the host (Orca) can end it with the chat. So the supervisor and the runner
start without them.

Settled rules (Story 1, answer 2):

- Remove each variable of `HOSTS` and of `TERMINAL_VARS`: `CLAUDECODE`, `ORCA_*`,
  `CLAUDE_CODE_*`, `CODEX_THREAD_ID`, `CODEX_SANDBOX*`, `GEMINI_CLI` and `OPENCODE`.
- Keep everything else, so `PATH`, `CLAUDE_CONFIG_DIR` and `CODEX_HOME` stay.
- One refinement: keep `CLAUDE_CODE_OAUTH_TOKEN`, `CLAUDE_CODE_USE_BEDROCK`,
  `CLAUDE_CODE_USE_VERTEX` and `CLAUDE_CODE_USE_FOUNDRY`. They are account or provider settings,
  not session variables: without them a token or cloud-provider login would break.
- A second refinement (code review): keep the user settings `CLAUDE_CODE_GIT_BASH_PATH`,
  `CLAUDE_CODE_SKIP_BEDROCK_AUTH`, `CLAUDE_CODE_SKIP_VERTEX_AUTH`, `CLAUDE_CODE_SKIP_FOUNDRY_AUTH`,
  `CLAUDE_CODE_SUBAGENT_MODEL` and `CLAUDE_CODE_MAX_OUTPUT_TOKENS`. The user sets them on purpose;
  the runner needs them (Git Bash on Windows, a gateway login). They hold no session identity.

So an empty `host_vars_in()` list proves that no session variable remains. `kept_account_vars()`
lists the names (never the values) of the kept values that are set, so a reader sees the
exception.

New work also gets a `PATH` with no folder that ends with the chat session that starts it
(`without_session_folders`). `clean_env()` keeps `PATH`, so work that exists already keeps its
own.

This module reads the environment and looks at `PATH` folders. It imports nothing from the
package.
"""
import hashlib
import json
import os
import re
from typing import NamedTuple


class Host(NamedTuple):
    """One agent host. The clean environment removes each variable that its row names."""
    name: str
    markers: tuple          # one of these is set: the command runs in this host
    session_id: str = ''    # the id of the chat
    sandbox: tuple = ()     # one of these is set: the host runs the command in a sandbox
    no_network: tuple = ()  # one of these is set: the sandbox has no network
    removed: tuple = ()     # more session variables; `NAME*` is each name that starts with NAME
    executor: str = ''      # the ralphex `executor` value whose CLI this host is
    headless: tuple = ()    # the command of a decision model with no chat (the prompt follows)
    model_args: tuple = ()  # the flags that pick a model; `{}` is the model
    effort_args: tuple = ()  # the flags that pick an effort; `{}` is the effort


# the first host with a set marker is the host of the command
HOSTS = (
    Host('claude-code', markers=('CLAUDECODE', 'CLAUDE_CODE_SESSION_ID'),
         session_id='CLAUDE_CODE_SESSION_ID', removed=('CLAUDE_CODE_*',),
         executor='claude', headless=('claude', '-p'), model_args=('--model', '{}'),
         effort_args=('--effort', '{}')),
    Host('codex', markers=('CODEX_THREAD_ID', 'CODEX_SANDBOX'), session_id='CODEX_THREAD_ID',
         sandbox=('CODEX_SANDBOX',), no_network=('CODEX_SANDBOX_NETWORK_DISABLED',),
         removed=('CODEX_SANDBOX*',), executor='codex', headless=('codex', 'exec'),
         model_args=('-m', '{}'), effort_args=('-c', 'model_reasoning_effort="{}"')),
    Host('gemini-cli', markers=('GEMINI_CLI',)),
    Host('opencode', markers=('OPENCODE',)),
)
# the session variables of a terminal app: it can end a chat with them, but it is no agent host
TERMINAL_VARS = ('ORCA_*',)
# account, provider and user settings: they match a prefix above, but they are not session variables
ACCOUNT_VARS = ('CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX',
                'CLAUDE_CODE_USE_FOUNDRY', 'CLAUDE_CODE_GIT_BASH_PATH',
                'CLAUDE_CODE_SKIP_BEDROCK_AUTH', 'CLAUDE_CODE_SKIP_VERTEX_AUTH',
                'CLAUDE_CODE_SKIP_FOUNDRY_AUTH', 'CLAUDE_CODE_SUBAGENT_MODEL',
                'CLAUDE_CODE_MAX_OUTPUT_TOKENS')
# a login or a provider: a restart by the watchdog must have each one that its session had, and no
# other one
LOGIN_VARS = ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL', 'OPENAI_API_KEY',
              'OPENAI_BASE_URL', 'CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_CODE_USE_BEDROCK',
              'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY', 'CLAUDE_CODE_SKIP_BEDROCK_AUTH',
              'CLAUDE_CODE_SKIP_VERTEX_AUTH', 'CLAUDE_CODE_SKIP_FOUNDRY_AUTH')
# the config folders: no rule matches them, so they stay; the list names them for the reader
KEPT_NAMES = frozenset(ACCOUNT_VARS) | {'CLAUDE_CONFIG_DIR', 'CODEX_HOME'}
# (config folder variable, its default below the home folder, the folder whose content belongs to
# a session): one Codex session, and the plugin folders that Claude Code puts on PATH
SESSION_ROOTS = (('CODEX_HOME', '.codex', 'tmp'), ('CLAUDE_CONFIG_DIR', '.claude', 'plugins'))


def headless_of(executor):
    """The command tuple of the decision model of the ralphex `executor`; None for no such host."""
    for host in HOSTS:
        if host.executor and host.executor == executor and host.headless:
            return host.headless
    return None


# a model or an effort that goes into a command: a plain word, so no value can add a flag, break a
# quote or reach a shell (a Windows batch launcher runs through one)
FLAG_VALUE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')


def model_args(executor, model, effort):
    """The flags of the ralphex `executor` that pick a model and an effort, as a list.

    A value of None adds nothing, and so does a value that is not a plain word (`FLAG_VALUE`),
    so the host decides it. An executor with no row gives an empty list.
    """
    for host in HOSTS:
        if host.executor and host.executor == executor:
            flags = []
            for pattern, value in ((host.model_args, model), (host.effort_args, effort)):
                if pattern and isinstance(value, str) and FLAG_VALUE.fullmatch(value):
                    flags += [part.replace('{}', value) for part in pattern]
            return flags
    return []


def any_set(names):
    """True when `os.environ` has a value for one of `names`."""
    return any(os.environ.get(name) for name in names)


def session_vars():
    """The names and `NAME*` patterns that the clean environment removes."""
    found = set(TERMINAL_VARS)
    for host in HOSTS:
        found.update(host.markers, host.sandbox, host.no_network, host.removed)
        if host.session_id:
            found.add(host.session_id)
    return found


def is_host_var(name):
    """True when `name` is a session variable that the clean environment removes."""
    if name in KEPT_NAMES:
        return False
    return any(name.startswith(var[:-1]) if var.endswith('*') else name == var
               for var in session_vars())


def clean_env(environ=None):
    """A copy of `environ` (default `os.environ`) without the session variables."""
    source = os.environ if environ is None else environ
    return {k: v for k, v in source.items() if not is_host_var(k)}


def without_session_folders(path, *environs):
    """`path` (a PATH value) with no folder that ends with a chat session.

    It drops the `bin` folder beside a `session.json` (an older autopilot session), each folder
    below `CODEX_HOME/tmp` (one Codex session) and each folder below `CLAUDE_CONFIG_DIR/plugins`,
    with the config folders of each environment in `environs` (default `os.environ`). Every other
    entry stays, in its order.
    """
    roots = set()
    for environ in environs or (os.environ,):
        for name, home, sub in SESSION_ROOTS:
            base = environ.get(name) or os.path.join('~', home)
            roots |= _forms(os.path.join(os.path.expanduser(base), sub))
    return os.pathsep.join(entry for entry in path.split(os.pathsep)
                           if not _of_a_session(entry, roots))


def _forms(folder):
    """folder as written and with its links followed, ready to compare."""
    return {os.path.normcase(os.path.abspath(folder)), os.path.normcase(os.path.realpath(folder))}


def _of_a_session(entry, roots):
    folder = entry.strip('"')
    if not os.path.isabs(folder):  # an empty or relative entry names no session folder
        return False
    folder = os.path.normpath(folder)
    if os.path.normcase(os.path.basename(folder)) == 'bin' and os.path.isfile(
            os.path.join(os.path.dirname(folder), 'session.json')):
        return True
    return any(form.startswith(os.path.join(root, ''))
               for form in _forms(folder) for root in roots)


def host_vars_in(environ=None):
    """The sorted names of the session variables that `environ` still holds."""
    source = os.environ if environ is None else environ
    return sorted(k for k in source if is_host_var(k))


def kept_account_vars(environ=None):
    """The sorted names (no values) of the kept account and provider values that are set."""
    source = os.environ if environ is None else environ
    return sorted(k for k in ACCOUNT_VARS if k in source)


def login_vars(environ=None):
    """The sorted names (no values) of the login and provider variables that are set."""
    source = os.environ if environ is None else environ
    return sorted(k for k in LOGIN_VARS if k in source)


def login_marks(environ=None):
    """{name: a short hash of its value} of the login and provider variables that are set. It
    tells another value from the same one, and holds no value."""
    source = os.environ if environ is None else environ
    return {name: hashlib.sha256(source[name].encode('utf-8', 'surrogateescape')).hexdigest()[:16]
            for name in login_vars(source)}


def load_env_file(path):
    """Read the JSON mapping in `path`, delete the file and return the mapping.

    A missing, unreadable or malformed file returns None (the file is still removed when it
    exists), so the caller can treat it as "nothing to start".
    """
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        data = None
    try:
        os.unlink(path)
    except OSError:
        pass
    if not isinstance(data, dict):
        return None
    return {str(k): str(v) for k, v in data.items()}
