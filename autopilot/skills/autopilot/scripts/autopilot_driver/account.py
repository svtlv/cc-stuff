"""The account of a process: the Claude and Codex login folders and the Orca profile.

The driver must tell a limit of account A from the quota of account B. So a session, a limit
episode and a flow record the account that their process runs under. The record never holds a
token, a key or any other value of the environment: it holds the two config folders, the Orca
profile id and a short hash of the Claude account id, and nothing else.

The record is `{claude_config_dir, codex_home, orca_profile, account_id}`. Each of the first three
values is a path string or `default`.

- `claude_config_dir`: `CLAUDE_CONFIG_DIR`, or `default` when it is unset, empty or equal to
  `~/.claude`.
- `codex_home`: `CODEX_HOME`, or `default` when it is unset, empty or equal to `~/.codex`.
- A path is normalized: `~` is expanded, the path is made absolute and `..` is removed. A
  symlink is not resolved. An absolute path never equals the word `default`.
- `orca_profile` (settled answer 10 of Story 5): the id `<id>` when `claude_config_dir` ends in
  `claude-profiles/<id>/home` (Orca keeps one Claude home per profile there); else `default`.
- `account_id`: the first 12 hex characters of the SHA-256 of `oauthAccount.accountUuid` in the
  `.claude.json` of the Claude folder (`~/.claude.json` for `default`). It tells a new `/login` in
  the same folder. `unknown` when the file or the field is missing, damaged or cannot be read. The
  uuid itself, the email and the token never leave `account_id_of`. `unknown` makes no claim: it
  never counts as another account. An old record with no field reads as `unknown`.

A record has two parts, and each one can change alone (`PARTS`): `claude` (the Claude folder, its
Orca profile and its `account_id`) and `codex` (the Codex home). `switched` names the parts that
differ, and `moved` gives a record with some parts of another record.

The profile label (for logs and messages) is the Orca profile id when it is not `default`, else
`claude_config_dir` (`default` or the path). A missing or damaged record (an old session has none)
gives the label `unknown`. It makes no claim: `same` is false for it and `env_for` leaves the
environment as it is.

The login time: a new `/login` in a Claude folder leaves the limit records of the old account in
that folder. So the detection of the new login (`chataccount.observe`) writes
`<state>/quota/login-<key>.json` (`record_login`), and the quota probe ignores each older record of
the folder (`login_time`). The key comes from the Claude folder only.

The carry mark: a conversation file that is copied to another account folder (`sessioncarry`) holds
limit records of the old account. So the carry writes `<state>/quota/carried-<hash>.json` for the
copy (`record_carried`), and the quota probe ignores each older record of that file (`carried_at`).
The hash comes from the real path of the file, so a linked profile folder gives the same mark.

Layer: this module imports only `common` and `hostenv`, so `limits`, `sessions`, `control`,
`supervisor/` and `quota` can import it. It must not import any of them.
"""
import hashlib
import json
import os
import re
from pathlib import Path

from . import common

DEFAULT = 'default'
UNKNOWN = 'unknown'
# the fields of the record, and the environment variable of each of the first two
FIELDS = ('claude_config_dir', 'codex_home', 'orca_profile')
ENV_NAMES = ('CLAUDE_CONFIG_DIR', 'CODEX_HOME')
# the parts of an account that can change alone, and the fields of each one
PARTS = {'claude': ('claude_config_dir', 'orca_profile', 'account_id'), 'codex': ('codex_home',)}
# the folder of each CLI under the home folder, when no variable is set
HOME_FOLDERS = ('.claude', '.codex')


def home_folder(record, field, name):
    """The config folder of a CLI: the recorded path, else `~/<name>`."""
    value = (record or {}).get(field)
    if isinstance(value, str) and value and value != DEFAULT:
        return Path(value)
    return Path.home() / name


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


def account_file(claude_config_dir):
    """The `.claude.json` of a Claude config folder: in the home folder for `default`."""
    base = os.path.expanduser('~') if claude_config_dir == DEFAULT else claude_config_dir
    return os.path.join(base, '.claude.json')


def account_id_of(claude_config_dir):
    """The short hash of the account that is logged in to a Claude config folder, or `unknown`.

    It never raises. The file also holds the email and other private values: only the hash of the
    account uuid leaves this function.
    """
    try:
        with open(account_file(claude_config_dir), 'rb') as handle:
            data = json.loads(handle.read())
        uuid = data['oauthAccount']['accountUuid'].strip()
        return hashlib.sha256(uuid.encode('utf-8')).hexdigest()[:12] if uuid else UNKNOWN
    except (OSError, ValueError, LookupError, TypeError, AttributeError, RecursionError):
        return UNKNOWN


def current(environ=None):
    """The account record of `environ` (default `os.environ`).

    It reads two variables and the account uuid of the Claude folder, and nothing else.
    """
    source = os.environ if environ is None else environ
    claude = folder(source.get(ENV_NAMES[0]), HOME_FOLDERS[0])
    codex = folder(source.get(ENV_NAMES[1]), HOME_FOLDERS[1])
    return {'claude_config_dir': claude, 'codex_home': codex, 'orca_profile': profile_of(claude),
            'account_id': account_id_of(claude)}


def fields_of(record):
    """The values of `FIELDS` as a tuple, or None when the record is missing or damaged.

    `account_id` is not one of them: an old record has none and is still a good record.
    """
    if not isinstance(record, dict):
        return None
    values = tuple(record.get(name) for name in FIELDS)
    if all(isinstance(v, str) and v for v in values):
        return values
    return None


def id_of(record):
    """The `account_id` of a record, or `unknown` (also for an old or a damaged record)."""
    value = record.get('account_id') if isinstance(record, dict) else None
    return value if isinstance(value, str) and value else UNKNOWN


def other_login(a, b):
    """True when two records name two different logins. An unknown id makes no claim."""
    first, second = id_of(a), id_of(b)
    return UNKNOWN not in (first, second) and first != second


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
    """True when two records name the same account (all three fields, and no other login).

    A missing or damaged record makes no claim, so it is never the same as another.
    """
    first, second = fields_of(a), fields_of(b)
    return first is not None and first == second and not other_login(a, b)


def switched(old, new):
    """The parts of the account (`claude`, `codex`) that differ between two records, as a list.

    A missing or damaged record makes no claim, so it gives no part.
    """
    first, second = fields_of(old), fields_of(new)
    if first is None or second is None:
        return []
    parts = []
    if old['claude_config_dir'] != new['claude_config_dir'] or other_login(old, new):
        parts.append('claude')
    if old['codex_home'] != new['codex_home']:
        parts.append('codex')
    return parts


def part_of(record, part):
    """The fields of one part (`claude`, `codex`) of a good record."""
    return {name: id_of(record) if name == 'account_id' else record[name]
            for name in PARTS[part]}


def leaves_limit(limit, old, new):
    """True when the tool of a limit episode runs on another account in the record new than in
    old. A limit that names no tool can be of each one, so it counts for both."""
    changed, tool = switched(old, new), limit.get('tool')
    return tool in changed if tool in PARTS else bool(changed)


def moved(record, to, parts):
    """A copy of `record` with the given `parts` of the record `to`.

    A missing or damaged `record` has no part to keep, so the result is `to`, a good record.
    """
    if fields_of(record) is None:
        return dict(to)
    out = dict(record)
    for part in parts:
        out.update(part_of(to, part))
    return out


def describe(record):
    """A record in one short text for a message: the label, the login hash and the Codex home."""
    values = fields_of(record)
    if values is None:
        return UNKNOWN
    text = label(record)
    if id_of(record) != UNKNOWN:
        text += f' (login {id_of(record)})'
    if values[1] != DEFAULT:
        text += f', Codex home {values[1]}'
    return text


def key(record):
    """A short hash of all three fields and of a known login, for a cache file name.

    `unknown` for no record.
    """
    values = fields_of(record)
    if values is None:
        return UNKNOWN
    if id_of(record) != UNKNOWN:
        values += (id_of(record),)
    return hashlib.sha256('\n'.join(values).encode('utf-8')).hexdigest()[:16]


def login_file(record):
    """The file with the time of the last new login in the Claude folder of a record."""
    name = hashlib.sha256(record['claude_config_dir'].encode('utf-8')).hexdigest()[:16]
    return common.state_root() / 'quota' / f'login-{name}.json'


def record_login(record, at):
    """Keep the time `at` as the login time of the Claude folder of a record.

    A login that is recorded already keeps its first time: a second chat that sees it later must
    not hide the records that the new account made since then.
    """
    path = login_file(record)
    old = common.read_json(path)
    if not isinstance(old, dict) or old.get('account_id') != id_of(record):
        common.write_json(path, {'t': at, 'account_id': id_of(record)})


def time_in(path):
    """The time `t` of a mark file, or None."""
    data = common.read_json(path)
    at = data.get('t') if isinstance(data, dict) else None
    return at if isinstance(at, (int, float)) and not isinstance(at, bool) else None


def login_time(record):
    """The time of the last new login in the Claude folder of a record, or None."""
    if fields_of(record) is None:
        return None
    return time_in(login_file(record))


def carried_file(path):
    """The file with the time at which the file `path` was copied from another account folder."""
    real = os.path.normcase(os.path.realpath(path))
    name = hashlib.sha256(os.fsencode(real)).hexdigest()[:16]
    return common.state_root() / 'quota' / f'carried-{name}.json'


def record_carried(path, at):
    """Keep `at` as the time of the copy at `path`."""
    common.write_json(carried_file(path), {'t': at})


def carried_at(path):
    """The time at which the file `path` was copied from another account folder, or None."""
    return time_in(carried_file(path))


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
    """`AP account`: print the account of this environment: the four fields and the label.

    The output is always one JSON object; `--json` is accepted and changes nothing.
    """
    record = current()
    common.emit(dict(record, label=label(record)))
