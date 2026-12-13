"""INI config files: read, merge, set, unset and show keys."""
import os
import re
import stat
import sys
from pathlib import Path

from . import common
from .common import die, emit

# the phase model keys of the runner config, in the order of its help text
PHASE_MODEL_KEYS = ('plan_model', 'design_model', 'task_model', 'review_model')

# every character that str.splitlines reads as a line end: the INI reader splits on all of them
LINE_BREAK = re.compile(r'[\n\r\x0b\x0c\x1c-\x1e\x85\u2028\u2029]')


# secret keys: api_key, *_token (not bytes_per_token), *secret*, *password*, *webhook_urls
SECRET_KEY = re.compile(
    r'(?i)(api_key|(?<!_per)_token$|^token$|secret|password|passwd|webhook_urls)')
# a secret in an argument line, such as the `--api-key=<key>` of agrouter in claude_args
SECRET_ARG = re.compile(
    r'''(?i)(--api[-_]?key(?:=|\s+))("(?:[^"\\]|\\.)*"|'[^']*'|[^\s"']+)''')

HEADER_RE = re.compile(r'^\s*([#;]\s*)?\[([^\]]+)\]\s*$')


def _key_re(key):
    return re.compile(r'^\s*([#;]\s*)?' + re.escape(key) + r'\s*=')


def ini_set(text, key, value, section=None, comment=None):
    """Set key (optionally in [section]), reusing a commented template line.

    comment, when given, is written as full-line comments right above the key
    (inline comments would become part of the value) unless already present.
    """
    if not value:
        text = ini_set(text, key, '\0', section, comment)
        return text.replace(f'{key} = \0', f'{key} =')
    if comment:
        text = ini_set(text, key, value, section)
        lines = text.splitlines()
        start = lines.index(f'[{section}]') if section else 0
        target = next(i for i in range(start, len(lines))
                      if lines[i].strip() == f'{key} = {value}'.strip())
        notes = [f'# {c}'.rstrip() for c in comment.splitlines()]
        if lines[max(0, target - len(notes)):target] != notes:
            lines[target:target] = notes
        return '\n'.join(lines) + '\n'
    lines = text.splitlines()
    start, end = 0, len(lines)
    if section:
        start = None
        for i, line in enumerate(lines):
            m = HEADER_RE.match(line)
            if m and m.group(2).strip() == section and (start is None or not m.group(1)):
                start = i
                if not m.group(1):
                    break
        if start is None:
            if lines and lines[-1].strip():
                lines.append('')
            lines += [f'[{section}]', f'{key} = {value}']
            return '\n'.join(lines) + '\n'
        lines[start] = f'[{section}]'
        start += 1
        end = next((i for i in range(start, len(lines)) if HEADER_RE.match(lines[i])
                    and not HEADER_RE.match(lines[i]).group(1)), len(lines))
        # a commented header of another section also ends a template section
        end = next((i for i in range(start, end) if HEADER_RE.match(lines[i])), end)
    else:
        end = next((i for i, l in enumerate(lines) if HEADER_RE.match(l)
                    and not HEADER_RE.match(l).group(1)), len(lines))
    pattern = _key_re(key)
    active = [i for i in range(start, end) if pattern.match(lines[i])
              and not pattern.match(lines[i]).group(1)]
    commented = [i for i in range(start, end) if pattern.match(lines[i])]
    target = active[-1] if active else (commented[-1] if commented else None)
    if target is None:
        insert = end
        while insert > start and not lines[insert - 1].strip():
            insert -= 1
        lines.insert(insert, f'{key} = {value}')
    else:
        lines[target] = f'{key} = {value}'
    return '\n'.join(lines) + '\n'


def split_key(line, delimiters='='):
    """(key, value) of a stripped config line the way the agrouter INI parser reads it, or None.

    A key in double quotes, triple double quotes or backticks ends at its closing quote, and
    text may follow that quote before the `=`. Any other key is the text before the first `=`.
    A line with no `=` gives None (the agrouter parser rejects it). delimiters names the
    characters that end a key, for a tool that reads more than `=`.
    """
    quote = ''
    if line[:1] == '"':
        quote = '"""' if len(line) > 6 and line[:3] == '"""' else '"'
    elif line[:1] == '`':
        quote = '`'
    start = 0
    if quote:
        end = line.find(quote, len(quote))
        if end < 0:
            return None
        key, start = line[len(quote):end].strip(), end + len(quote)
    cut = min((i for i in (line.find(d, start) for d in delimiters) if i >= 0), default=-1)
    if cut < 0:
        return None
    return (key if quote else line[:cut].strip()), line[cut + 1:].strip()


def key_name(line):
    """The key name of a stripped config line, or None (see split_key)."""
    pair = split_key(line)
    return pair[0] if pair else None


def section_name(line):
    """The section name of a stripped `[name]` line (text after the last `]` is a comment)."""
    if line[:1] == '[' and ']' in line:
        return line[1:line.rindex(']')].strip()
    return None


def config_lines(text):
    """The lines of a config text the way the agrouter parser cuts them.

    The parser drops one leading byte order mark and cuts only at a newline. The Python
    `splitlines` also cuts at \\x0b, \\x0c, \\x1c-\\x1e, \\x85, \\u2028, \\u2029 and a lone \\r.
    Use this function to read a line as the parser reads it.
    """
    if text.startswith('\ufeff'):
        text = text[1:]
    return text.split('\n')


def ini_items(text, delimiters='='):
    """Yield (start, stop, section, key, value) for section headers and active key lines.

    config_lines(text)[start:stop] holds the item; a header has the key None. A value that ends
    in a backslash continues on the next lines, as the agrouter parser reads it.
    """
    section = None
    lines = config_lines(text)
    i = 0
    while i < len(lines):
        start = i
        line = lines[i].strip()
        i += 1
        if not line or line[0] in '#;':
            continue
        name = section_name(line)
        if name is not None:
            section = name
            yield start, i, section, None, None
            continue
        pair = split_key(line, delimiters)
        if not pair:
            continue
        key, value = pair
        if value.endswith('\\'):
            value = value[:-1]
            while i < len(lines):
                more = lines[i].strip()
                i += 1
                if not more:
                    break
                value += more
                if not value.endswith('\\'):
                    break
                value = value[:-1]
        yield start, i, section, key, value


def ralphex_items(text):
    """ini_items the way ralphex reads its config.

    A key also ends at a `:`, and the keys of a `[DEFAULT]` section are top keys (section None).
    """
    for start, stop, section, key, value in ini_items(text, '=:'):
        yield start, stop, None if section == 'DEFAULT' else section, key, value


def reader(tool):
    """The function that reads the lines of a config as tool does."""
    return ralphex_items if tool == 'ralphex' else ini_items


def quoted_rest(lines, stop, value):
    """The lines that a value in triple quotes or backquotes takes after its first line."""
    for quote in ('"""', '`'):
        if value.startswith(quote) and quote not in value[len(quote):]:
            end = next((i for i in range(stop, len(lines)) if quote in lines[i]), len(lines))
            return range(stop, end + 1)
    return range(0)


def setting_spans(text, section, key, items=ini_items):
    """[(start, end, value)] of each active line of key in section; config_lines(text)[start:end]
    holds all lines of the setting, also those of a continued or quoted value."""
    lines = config_lines(text)
    found = []
    for start, stop, where, name, value in items(text):
        if (where, name) != (section, key):
            continue
        end = min(max(stop, quoted_rest(lines, stop, value).stop), len(lines))
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1
        found.append((start, end, value))
    return found


def ini_active(text):
    """Yield (section, key, value) for active lines (see ini_items)."""
    for _, _, section, key, value in ini_items(text):
        if key is not None:
            yield section, key, value


GO_FALSE = ('0', 'f', 'F', 'FALSE', 'false', 'False')  # what agrouter's Go ParseBool reads as false
RALPHEX_TRUE = ('true', '1', 't', 'y', 'yes', 'on')  # what ralphex reads as true, in any case


def unquote(value):
    """A config value as the agrouter INI parser reads it (inline comments are not cut).

    A value that starts with three double quotes or a backquote ends at the last such quote;
    text after it is dropped. Otherwise one pair of single or double quotes is dropped when it
    wraps the whole value and no other quote of that kind is inside.
    """
    if not isinstance(value, str):
        return value
    text = value.strip()
    quote = '"""' if len(text) > 3 and text.startswith('"""') else '`' if text.startswith('`') else ''
    if quote:
        end = text[len(quote):].rfind(quote)
        return text[len(quote):len(quote) + end] if end >= 0 else value
    for q in ("'", '"'):
        if len(text) >= 2 and text[0] == q and text[-1] == q and text[1:].find(q) == len(text) - 2:
            return text[1:-1]
    return value


def is_false(value):
    """True when a config value is false the way agrouter reads it (`false`, `"0"`, `f`, ...)."""
    return unquote(value) in GO_FALSE


def is_true(value):
    """True when a runner config value is true the way ralphex reads it (`true`, `"1"`, `On`)."""
    return str(unquote(value) or '').strip().lower() in RALPHEX_TRUE


def key_as_read(key):
    """The name that a tool reads from key: no quotes, and no text from a `=` or a `:` on.

    ralphex also ends a key name at a `:`.
    """
    return re.split('[=:]', key, maxsplit=1)[0].strip().strip('"\'`').strip()


def names_secret(line):
    """True when a word of a broken line names a secret."""
    return any(map(SECRET_KEY.search, line.split()))


def is_secret_key(key):
    return bool(SECRET_KEY.search(key) or SECRET_KEY.search(key_as_read(key)))


def redact(key, value):
    """value as an output can show it: a secret value and a secret argument read `<set>`."""
    if not value:
        return value
    return '<set>' if is_secret_key(key) else SECRET_ARG.sub(r'\1<set>', value)


def shown_line(key, value):
    """The `key = value` line of config-show, with no secret.

    A `name: value` line of ralphex with a `=` in its value reaches the driver with the start of
    the value inside the key, so a secret one shows only its name.
    """
    if ':' in key and is_secret_key(key):
        return f'{key_as_read(key)} = <set>'
    return f'{key} = {redact(key, value)}'


def is_private(key, value):
    """True for a line that no repository file gets: a notify_* key (also empty) or a secret."""
    if key_as_read(key).lower().startswith('notify_'):
        return True
    return bool(value) and (is_secret_key(key) or bool(SECRET_ARG.search(value)))


LOCK_HELD_ENV = 'AUTOPILOT_CONFIG_LOCK_HELD'


def _repo_above(folder):
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    return common.git_root(folder)


def file_repo(path):
    """The git root of the repository that holds path, found from the file and not from the cwd."""
    return _repo_above(Path(path).expanduser().resolve().parent)


def in_repository(path):
    """True when path, with its links followed, is a file inside a Git repository."""
    repo = file_repo(path)
    return bool(repo) and Path(path).expanduser().resolve().is_relative_to(Path(repo).resolve())


def lock_repo(path):
    """The repository whose config_lock guards path.

    A link guards the repository that holds the link itself. When that is no repository, the
    repository that holds the file the link points to guards it. So a config link that points
    outside Git still takes the lock of the repository where set-docs works.
    """
    path = Path(path).expanduser()
    return _repo_above(path.parent.resolve()) or file_repo(path)


def config_lock(repo):
    """One change of the repository config at a time: set-docs, upgrade-wrapper, config-set.

    set-docs and upgrade-wrapper read the config, write it and may put it back after a failure.
    Without the lock a failed command could put back a config that config-set had just changed.
    """
    git_dir = common.git_common_dir(repo)
    return common.file_lock((git_dir or Path(repo) / '.ralphex') / 'autopilot-set-docs.lock')


def locked_file(command):
    """Run an INI command on --file, holding config_lock when a repository holds the file."""
    def run(args):
        path = Path(args.file).expanduser()
        repo = lock_repo(path)  # the repository of the file, wherever the command runs
        if not repo:
            return command(args)
        try:
            with config_lock(repo):
                return command(args)
        except common.LockTimeout as exc:
            die(str(exc))
    run.__doc__ = command.__doc__
    return run


def config_set(args):
    path = Path(args.file).expanduser()
    if args.value_stdin:
        value = sys.stdin.readline().strip()
    else:
        value = args.value if args.value is not None else ''
    if args.value_stdin and not value:
        die('no value on stdin')
    # the messages name the argument only: its text can be a secret
    for name, text in (('key', args.key), ('section', args.section), ('value', value)):
        if text and LINE_BREAK.search(text):
            die(f'refusing a line break in the {name}: it would add a second line to {path}')
    if is_private(args.key, value) and in_repository(path):
        die(f'refusing to write {key_as_read(args.key)} into {path}: repository configs are '
            'committed, and a secret or a notify_* setting is personal; store it in the global '
            'config (edit that file by hand when it is in a repository) or the environment')
    text = path.read_text(encoding='utf-8') if path.exists() else ''
    path.parent.mkdir(parents=True, exist_ok=True)
    if args.private and not common.WINDOWS:
        os.chmod(path.parent, 0o700)
    path.write_text(ini_set(text, args.key, value, args.section, args.comment),
                    encoding='utf-8')
    if args.private and not common.WINDOWS:
        os.chmod(path, 0o600)
    where = f'[{args.section}] ' if args.section else ''
    emit({'ok': True, 'file': str(path), 'set': f'{where}{args.key}',
          'value': redact(args.key, value) if not args.value_stdin else '<set>'})


def cmd_config_show(args):
    path = Path(args.file).expanduser()
    if not path.exists():
        die(f'missing: {path}')
    out, last = [], object()
    for section, key, value in ini_active(path.read_text(encoding='utf-8')):
        if section != last and section:
            out.append(f'[{section}]')
        last = section
        out.append(shown_line(key, value))
    print('\n'.join(out) if out else '(no active settings: template only)')


def router_config_paths(repo):
    base = os.environ.get('AGROUTER_CONFIG_DIR')
    glob = Path(base) if base else Path.home() / '.config/agrouter'
    paths = [glob / 'config']
    if repo:
        paths.append(Path(repo) / '.agrouter/config')
    return paths


def router_log_path(repo):
    """agrouter's console log for a repo (<log_dir>/agrouter.log), or None without log_dir."""
    if not repo:
        return None
    repo = Path(repo)
    log_dir = merged(router_config_paths(repo)).get('agrouter', {}).get('log_dir')
    if not log_dir:
        return None
    path = Path(log_dir).expanduser()
    return (path if path.is_absolute() else repo / path) / 'agrouter.log'


def cli_config_paths(repo):
    base = os.environ.get('RALPHEX_CONFIG_DIR')
    glob = Path(base) if base else Path.home() / '.config/ralphex'
    paths = [glob / 'config']
    if repo:
        paths.append(Path(repo) / '.ralphex/config')
    return paths


MAX_CONFIG_BYTES = 1024 * 1024


def read_config(path, limit=MAX_CONFIG_BYTES):
    """The text of a regular config file; a ValueError for any other kind or a file over limit.

    A repository can link its config file to a pipe or a device. The read opens without
    blocking, checks the opened file (not the path) and reads at most limit bytes.
    """
    flags = os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0)
    fd = os.open(str(path), flags)
    with os.fdopen(fd, 'rb') as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError(f'{path} is not a regular file')
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f'{path} is larger than {limit} bytes')
    return data.decode('utf-8')


def merged(paths):
    data = {}
    for path in paths:
        if path.exists():
            for section, key, value in ini_active(read_config(path)):
                data.setdefault(section or '', {})[key] = value
    return data


# ralphex takes an empty value of these keys as a value, so it replaces an earlier file
EMPTY_REPLACES = ('executor', 'codex_model', 'codex_reasoning_effort', 'codex_sandbox',
                  'external_review_tool')


def runner_settings(paths):
    """{key: value} of the runner config files paths as ralphex reads them; a later file wins.

    See ralphex_items for the lines. Quotes around a value are dropped. An empty value sets
    nothing, so the value of an earlier file stays, except for the keys of EMPTY_REPLACES.
    """
    data = {}
    for path in paths:
        if path.exists():
            layer = {key: unquote(value).strip()
                     for _, _, section, key, value in ralphex_items(read_config(path))
                     if section is None and key is not None}
            data.update((key, value) for key, value in layer.items()
                        if value or key in EMPTY_REPLACES)
    return data


def config_unset(args):
    """Comment out a key so it inherits again (global config or default)."""
    path = Path(args.file).expanduser()
    if not path.exists():
        die(f'missing: {path}')
    lines = path.read_text(encoding='utf-8').splitlines()
    section, changed = None, 0
    for i, line in enumerate(lines):
        m = HEADER_RE.match(line)
        if m and not m.group(1):
            section = m.group(2).strip()
            continue
        km = _key_re(args.key).match(line)
        if km and not km.group(1) and section == args.section:
            lines[i] = '# ' + line
            changed += 1
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    emit({'ok': True, 'file': str(path), 'unset': args.key, 'lines': changed})


cmd_config_set = locked_file(config_set)
cmd_config_unset = locked_file(config_unset)
