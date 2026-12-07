"""Lines in a global config of the user, and the line and command to edit it.

`apply` makes some lines active. What it does depends on the file:

| State of the file | Action |
|---|---|
| Missing or empty | the full template, all values commented, the wanted lines active, mode 0600 |
| Template with no active key | the same lines are activated in place |
| Any other file | only the missing lines are inserted; each other line and its line end stay |

`planned` gives the new text without a write. `classifier` and `notifications` write only global
configs: `ini.in_repository` names a file to refuse.
items reads the active lines as the tool does: `ini.ini_items`, or `ini.ralphex_items`.
"""
import shlex
import shutil
import sys
from pathlib import Path

from . import configfile
from .ini import (config_lines, HEADER_RE, ini_items, quoted_rest, ralphex_items, setting_spans,
                  split_key, unquote)
from .templates import comment_out_values, config_state

EDITORS = ('nano', 'vim', 'vi')  # outside Windows, the first one found


def read_text(path):
    """The text of path with its line ends as they are; '' when the file does not exist."""
    try:
        return Path(path).read_bytes().decode('utf-8')
    except FileNotFoundError:
        return ''


def needs_template(path):
    return not read_text(path).strip()


def line_of(text, section, key, items=ini_items):
    """The line number (from 1) of the last active line of key in section, or None."""
    found = [start for start, _, sec, name, _ in items(text) if (sec, name) == (section, key)]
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


def insert(lines, section, new, eol, items=ini_items):
    """Add the line new to section: after its last active line, else in a new section at the end."""
    text = ''.join(lines)
    raw, found = config_lines(text), list(items(text))
    # never inside a quoted value that runs over more lines
    stops = [max(stop, quoted_rest(raw, stop, value or '').stop)
             for _, stop, sec, _, value in found if sec == section]
    if stops:
        insert_at(lines, min(max(stops), len(lines)), [new], eol)
    elif section is None:
        first = next((start for start, _, _, name, _ in found if name is None), len(lines))
        insert_at(lines, first, [new], eol)
    else:
        gap = [''] if lines and lines[-1].strip() else []
        insert_at(lines, len(lines), [*gap, f'[{section}]', new], eol)


def add_lines(text, wanted, in_place=False, replace=(), items=ini_items):
    """text with each wanted (section, key, value) active.

    A key that is active already stays as it is, except a (section, key) of replace with another
    value. in_place activates the commented line of a template; else a missing line is inserted.
    """
    lines = split_lines(text)
    eol = '\r\n' if '\r\n' in text else '\n'
    for section, key, value in wanted:
        new = f'{key} = {value}'.rstrip()
        found = setting_spans(''.join(lines), section, key, items)
        if found:
            for start, end, old in reversed(found):
                if (section, key) in replace and unquote(old) != value:
                    lines[start:end] = [new + line_end(lines[end - 1])]
        elif not (in_place and activate(lines, section, key, value, eol)):
            insert(lines, section, new, eol, items)
    return ''.join(lines)


def planned(path, wanted, tool, template, replace=()):
    """(the text of path, the text that the change starts from, that text with each wanted line
    active). It writes nothing.

    template() gives the full template of tool. It runs only for a missing or empty file, and
    that template is then the start.
    """
    old = read_text(path)
    items = ralphex_items if tool == 'ralphex' else ini_items
    if old.strip():
        base = old
        in_place = config_state(path, tool) == 'full' and \
            all(key is None for _, _, _, key, _ in items(old))
    else:
        base, in_place = comment_out_values(template()), True
    return old, base, add_lines(base, wanted, in_place, replace, items)


def apply(path, wanted, tool, template, replace=()):
    """Make each wanted line active in the user config path (see planned); True when the file
    changed."""
    old, _, new = planned(path, wanted, tool, template, replace)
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
