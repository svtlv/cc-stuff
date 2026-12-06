"""The account of a process: the Claude and Codex login folders and the Orca profile.

The driver must tell a limit of account A from the quota of account B. So a session, a limit
episode and a flow record the account that their process runs under. The record never holds a
token, a key or any other value of the environment: it holds the two config folders and the
Orca profile id, and nothing else.

The record is `{claude_config_dir, codex_home, orca_profile}`. Each value is a path string or
`default`.

- `claude_config_dir`: `CLAUDE_CONFIG_DIR`, or `default` when it is unset, empty or equal to
  `~/.claude`.
- `codex_home`: `CODEX_HOME`, or `default` when it is unset, empty or equal to `~/.codex`.
- A path is normalized: `~` is expanded, the path is made absolute and `..` is removed. A
  symlink is not resolved. An absolute path never equals the word `default`.
- `orca_profile` (settled answer 10 of Story 5): the id `<id>` when `claude_config_dir` ends in
  `claude-profiles/<id>/home` (Orca keeps one Claude home per profile there); else `default`.

The profile label (for logs and messages) is the Orca profile id when it is not `default`, else
`claude_config_dir` (`default` or the path). A missing or damaged record (an old session has none)
gives the label `unknown`. It makes no claim: `same` is false for it and `env_for` leaves the
environment as it is.

Layer: this module imports only `common` and `hostenv`, so `limits`, `sessions`, `control`,
`supervisor/` and `quota` can import it. It must not import any of them.
"""
import hashlib
import os
import re

from . import common

DEFAULT = 'default'
UNKNOWN = 'unknown'
# the fields of the record, and the environment variable of each of the first two
FIELDS = ('claude_config_dir', 'codex_home', 'orca_profile')
ENV_NAMES = ('CLAUDE_CONFIG_DIR', 'CODEX_HOME')
# the folder of each CLI under the home folder, when no variable is set
HOME_FOLDERS = ('.claude', '.codex')


def folder(value, home_name):
    """`default`, or the normalized path of `value`.

    An unset or empty value, and a path equal to `~/<home_name>`, give `default`.
    """
    text = str(value if value is not None else '').strip()
    if not text:
        return DEFAULT
    path = os.path.abspath(os.path.expanduser(text))
    standard = os.path.abspath(os.path.expanduser(os.path.join('~', home_name)))
    if os.path.normcase(path) == os.path.normcase(standard):
        return DEFAULT
    return path


def profile_of(claude_config_dir):
    """The Orca profile id of a Claude config folder, or `default`."""
    if claude_config_dir == DEFAULT:
        return DEFAULT
    parts = [p for p in re.split(r'[\\/]+', claude_config_dir) if p]
    if len(parts) >= 3 and parts[-1] == 'home' and parts[-3] == 'claude-profiles':
        return parts[-2]
    return DEFAULT


def current(environ=None):
    """The account record of `environ` (default `os.environ`). It reads two variables only."""
    source = os.environ if environ is None else environ
    claude = folder(source.get(ENV_NAMES[0]), HOME_FOLDERS[0])
    codex = folder(source.get(ENV_NAMES[1]), HOME_FOLDERS[1])
    return {'claude_config_dir': claude, 'codex_home': codex, 'orca_profile': profile_of(claude)}


def fields_of(record):
    """The three values of a record as a tuple, or None when it is missing or damaged."""
    if not isinstance(record, dict):
        return None
    values = tuple(record.get(name) for name in FIELDS)
    if all(isinstance(v, str) and v for v in values):
        return values
    return None


def label(record):
    """The profile label of a record: the Orca profile id, else `claude_config_dir`.

    `unknown` for no record, an empty record or a damaged one.
    """
    values = fields_of(record)
    if values is None:
        return UNKNOWN
    claude, _codex, profile = values
    return profile if profile != DEFAULT else claude


def same(a, b):
    """True when two records name the same account (all three fields).

    A missing or damaged record makes no claim, so it is never the same as another.
    """
    first, second = fields_of(a), fields_of(b)
    return first is not None and first == second


def key(record):
    """A short hash of all three fields, for a cache file name. `unknown` for no record."""
    values = fields_of(record)
    if values is None:
        return UNKNOWN
    return hashlib.sha256('\n'.join(values).encode('utf-8')).hexdigest()[:16]


def env_for(record, base):
    """A copy of the environment `base` that runs under the account of `record`.

    `CLAUDE_CONFIG_DIR` and `CODEX_HOME` are set from the record, or removed when the record says
    `default`. Every other variable stays. No record leaves the copy as it is.
    """
    env = dict(base)
    values = fields_of(record)
    if values is None:
        return env
    for name, value in zip(ENV_NAMES, values):
        if value == DEFAULT:
            env.pop(name, None)
        else:
            env[name] = value
    return env


def cmd_account(args):
    """`AP account`: print the account of this environment: the three fields and the label.

    The output is always one JSON object; `--json` is accepted and changes nothing.
    """
    record = current()
    common.emit(dict(record, label=label(record)))
