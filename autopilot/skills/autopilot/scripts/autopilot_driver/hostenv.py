"""The clean environment of the supervisor and the runner.

The chat that starts a run sets session variables (`CLAUDECODE`, `ORCA_*`, `CLAUDE_CODE_*`,
`CODEX_THREAD_ID`, `CODEX_SANDBOX*` and others). A process that keeps them can think it runs
inside that chat, and the host (Orca) can end it with the chat. So the supervisor and the runner
start without them.

Settled rules (Story 1, answer 2):

- Remove `CLAUDECODE`, `ORCA_*`, `CLAUDE_CODE_*`, `CODEX_THREAD_ID`, `CODEX_SANDBOX*`,
  `GEMINI_CLI` and `OPENCODE`.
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

This module reads `os.environ` only and imports nothing from the package.
"""
import hashlib
import json
import os

# a name that starts with one of these is a session variable of the host
HOST_PREFIXES = ('ORCA_', 'CLAUDE_CODE_', 'CODEX_SANDBOX')
# a name that is one of these is a session variable of the host
HOST_NAMES = frozenset({'CLAUDECODE', 'CODEX_THREAD_ID', 'GEMINI_CLI', 'OPENCODE'})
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


def is_host_var(name):
    """True when `name` is a session variable that the clean environment removes."""
    if name in KEPT_NAMES:
        return False
    return name in HOST_NAMES or name.startswith(HOST_PREFIXES)


def clean_env(environ=None):
    """A copy of `environ` (default `os.environ`) without the session variables."""
    source = os.environ if environ is None else environ
    return {k: v for k, v in source.items() if not is_host_var(k)}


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
