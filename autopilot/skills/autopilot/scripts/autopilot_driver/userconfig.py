"""Lines in a global config of the user, and the line and command to edit it.

`apply` makes some lines active. What it does depends on the file:

| State of the file | Action |
|---|---|
| Missing or empty | the full template, all values commented, the wanted lines active, mode 0600 |
| Template with no active key | the same lines are activated in place |
| Any other file | only the missing lines are inserted; each other line and its line end stay |

The commands that use it write only global configs: `in_repository` names a file to refuse.
"""
import shlex
import shutil
import sys
from pathlib import Path

from . import configfile
from .ini import HEADER_RE, file_repo, ini_items, split_key, unquote
from .templates import comment_out_values, config_state

EDITORS = ('nano', 'vim', 'vi')  # outside Windows, the first one found


def in_repository(path):
    """True when path, with its links followed, is a file inside a Git repository."""
    repo = file_repo(path)
    return bool(repo) and Path(path).expanduser().resolve().is_relative_to(Path(repo).resolve())


def read_text(path):
    """The text of path with its line ends as they are; '' when the file does not exist."""
    try:
        return Path(path).read_bytes().decode('utf-8')
    except FileNotFoundError:
        return ''


def needs_template(path):
    return not read_text(path).strip()


def line_of(text, section, key):
    """The line number (from 1) of the last active line of key in section, or None."""
    found = [start for start, _, sec, name, _ in ini_items(text) if (sec, name) == (section, key)]
    return found[-1] + 1 if found else None


def split_lines(text):
    """The lines of text, each with its line end; only a newline ends a line, as in agrouter."""
    parts = text.split('\n')
    return [part + '\n' for part in parts[:-1]] + ([parts[-1]] if parts[-1] else [])


def line_end(line):
    return line[len(line.rstrip('\r\n')):]


def commented_pair(line):
    """(key, value) of a commented key line; ('', '') for any other line."""
    text = line.strip()
    if text[:1] not in ('#', ';'):
        return '', ''
    return split_key(text.lstrip('#;').strip()) or ('', '')


def activate(lines, section, key, value, eol):
    """Uncomment the template line of key in section, and its header.

    A commented line that holds a value stays when the new value is empty (a place for the user
    to fill): the new line goes below it. False when the file has no such section.
    """
    headers = [(i, m) for i, m in ((i, HEADER_RE.match(line.strip()))
                                   for i, line in enumerate(lines)) if m]
    if section is None:
        head = -1
    else:
        found = [(bool(m.group(1)), i) for i, m in headers if m.group(2).strip() == section]
        if not found:
            return False
        head = min(found)[1]  # an active header before a commented one
        lines[head] = f'[{section}]' + (line_end(lines[head]) or eol)
    end = next((i for i, _ in headers if i > head), len(lines))
    commented = [i for i in range(head + 1, end) if commented_pair(lines[i])[0] == key]
    new = f'{key} = {value}'.rstrip()
    if commented and (value or not commented_pair(lines[commented[0]])[1]):
        lines[commented[0]] = new + (line_end(lines[commented[0]]) or eol)
    else:
        insert_at(lines, commented[-1] + 1 if commented else head + 1, [new], eol)
    return True


def insert_at(lines, at, block, eol):
    if at and not lines[at - 1].endswith('\n'):
        lines[at - 1] += eol
    before = lines[at - 1].strip() if at else ''
    if before.endswith('\\') and before[:1] not in ('#', ';'):
        block = ['', *block]  # a blank line ends a continued value
    lines[at:at] = [line + eol for line in block]


def insert(lines, section, new, eol):
    """Add the line new to section: after its last active line, else in a new section at the end."""
    items = list(ini_items(''.join(lines)))
    stops = [stop for _, stop, sec, _, _ in items if sec == section]
    if stops:
        insert_at(lines, min(stops[-1], len(lines)), [new], eol)
    elif section is None:
        first = next((start for start, _, _, name, _ in items if name is None), len(lines))
        insert_at(lines, first, [new], eol)
    else:
        gap = [''] if lines and lines[-1].strip() else []
        insert_at(lines, len(lines), [*gap, f'[{section}]', new], eol)


def add_lines(text, wanted, in_place=False, replace=()):
    """text with each wanted (section, key, value) active.

    A key that is active already stays as it is, except a (section, key) of replace with another
    value. in_place activates the commented line of a template; else a missing line is inserted.
    """
    lines = split_lines(text)
    eol = '\r\n' if '\r\n' in text else '\n'
    for section, key, value in wanted:
        new = f'{key} = {value}'.rstrip()
        found = [(start, stop, old) for start, stop, sec, name, old in ini_items(''.join(lines))
                 if (sec, name) == (section, key)]
        if found:
            for start, stop, old in reversed(found):
                if (section, key) in replace and unquote(old) != value:
                    stop = min(stop, len(lines))
                    while stop > start + 1 and not lines[stop - 1].strip():
                        stop -= 1
                    lines[start:stop] = [new + line_end(lines[stop - 1])]
        elif not (in_place and activate(lines, section, key, value, eol)):
            insert(lines, section, new, eol)
    return ''.join(lines)


def apply(path, wanted, tool, template, replace=()):
    """Make each wanted line active in the user config path; True when the file changed.

    template() gives the full template of tool. It runs only for a missing or empty file.
    """
    old = read_text(path)
    if old.strip():
        base = old
        in_place = config_state(path, tool) == 'full' and \
            all(key is None for _, _, _, key, _ in ini_items(old))
    else:
        base, in_place = comment_out_values(template()), True
    new = add_lines(base, wanted, in_place, replace)
    if new == old:
        return False
    configfile.write_atomic(path, new.encode('utf-8'), private=True)
    return True


def editor_command(path, line=None, system=None, which=shutil.which):
    """The command that opens path at line, or None when the system has no known editor."""
    if (system or sys.platform) == 'win32':
        return f'notepad "{path}"'
    editor = next((name for name in EDITORS if which(name)), None)
    if not editor:
        return None
    return ' '.join([editor, *([f'+{line}'] if line else []), shlex.quote(str(path))])
