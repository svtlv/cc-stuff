"""The diff and the write of one config change: `config-changes --set <id>`.

The change goes into the global file of the tool (`--scope user`) or into the repository file
(`--scope repo`). Every rule is checked before a byte is written, and without `--write` nothing
is written. Each other line and its line end stay. The diff shows no secret, and a refusal names
a key and no value.
"""
import contextlib
import difflib
import shutil
import sys

from . import (common, configchanges, configfile, configvalid, notify, templaterecord, templates,
               userconfig)
from .common import die, emit, ROUTER
from .findcli import find_cli
from .ini import (config_lines, config_lock, in_repository, ini_items, is_private, is_secret_key,
                  key_as_read, LINE_BREAK, lock_repo, quoted_rest, ralphex_items, redact,
                  SECRET_ARG, SECRET_KEY, section_name, setting_spans, split_key)

SCOPES = ('user', 'repo')  # in the order of the config files of a tool


class Refused(Exception):
    """A change that a rule does not allow; fields go into the output."""

    def __init__(self, error, **fields):
        super().__init__(error)
        self.fields = {'error': error, **fields}


def reader(tool):
    """The function that reads the lines of a config as tool does."""
    return ralphex_items if tool == 'ralphex' else ini_items


def public_line(line):
    """A line outside an active setting as an output can show it."""
    bare = line.strip()
    if LINE_BREAK.search(bare):  # another parser can read more than one line in it
        return '<set>'
    if bare[:1] in ('#', ';'):
        pair = split_key(bare.lstrip('#;').strip(), '=:')
        if pair and pair[1] and is_secret_key(pair[0]):
            return f'# {key_as_read(pair[0])} = <set>'
    elif section_name(bare) is None and SECRET_KEY.search(bare) and not split_key(bare, '=:'):
        return '<set>'  # a broken line that can hold a secret
    return SECRET_ARG.sub(r'\1<set>', line)


def shown(tool, text):
    """The lines of text (as config_lines cuts them), each one as an output can show it."""
    lines = [line.rstrip('\r') for line in config_lines(text)]
    out = [public_line(line) for line in lines]
    for start, stop, _, key, value in reader(tool)(text):
        if key is not None and value and (is_secret_key(key) or SECRET_ARG.search(value)):
            end = min(max(stop, quoted_rest(lines, stop, value).stop), len(lines))
            out[start] = f'{key_as_read(key)} = {redact(key, value)}'
            out[start + 1:end] = ['<set>'] * (end - start - 1)
    return out


def changed_lines(old, new, shown_old, shown_new):
    """The lines that differ, as `- <old>` and `+ <new>`, from the redacted lines of each side."""
    before, after = ([line.rstrip('\r\n') for line in userconfig.split_lines(text)]
                     for text in (old, new))
    out = []
    matcher = difflib.SequenceMatcher(None, before, after, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != 'equal':
            out += [f'- {line}' for line in shown_old[i1:i2]]
            out += [f'+ {line}' for line in shown_new[j1:j2]]
    return out


def renamed(line, name, tool):
    """The line of a setting with name in place of its key; the rest of the line stays."""
    body = line.rstrip('\r\n')
    text = body.lstrip()
    start = 0
    for quote in ('"""', '"', '`'):
        if text.startswith(quote):
            start = text.find(quote, len(quote)) + len(quote)
            break
    marks = (text.find(mark, start) for mark in ('=:' if tool == 'ralphex' else '='))
    cut = min((at for at in marks if at >= 0), default=-1)
    if cut < 0:  # a line that was hidden from an output
        return f'{name} = <set>'
    head = text[:cut]
    return (body[:len(body) - len(text)] + name + head[len(head.rstrip()):] + text[cut:]
            + userconfig.line_end(line))


def target(change, scope, files):
    """(number, path) of the file that the change goes into.

    A removed or invalid setting is in one file, so only that file can take its change.
    """
    paths = files[change['tool']]
    number = SCOPES.index(scope)
    if number >= len(paths):
        raise Refused('no_repository')
    if change['kind'] in configchanges.REQUIRED and str(paths[number]) != change['file']:
        raise Refused('wrong_scope', file=change['file'])
    return number, paths[number]


def check_rename(change, name, path):
    """The new key is a candidate that the template still has, and the file does not set it."""
    tool, section = change['tool'], change['section']
    record = (templaterecord.read().get('templates') or {}).get(tool) or {}
    keys = ((record.get('template') or {}).get(section) or {}).get('keys') or {}
    if name not in change['candidates'] or name not in keys:
        raise Refused('not_a_candidate', key=name, candidates=change['candidates'])
    if (section, name) in configvalid.settings(tool, path):
        raise Refused('already_set', key=name, file=str(path))


def check_rules(change, operation, argument, scope, path):
    """The rules that need no new text: the kind of change, line breaks, the new key and the
    values that no repository file gets."""
    key, section = change['key'], change['section']
    if key is None:
        raise Refused('no_key')  # the text of a section changed: there is no line to write
    given = 'new name' if operation == 'rename' else 'value'
    for name, text in (('key', key), ('section', section), (given, argument)):
        if text and LINE_BREAK.search(text):
            raise Refused('line_break', field=name, key=key)
    if path.exists() and not path.is_file():  # a read of a pipe never ends
        raise Refused('no_file', file=str(path))
    if operation == 'value':
        if change['kind'] == 'removed':
            raise Refused('removed_key', key=key)
        # a trailing backslash or an open quote makes the next line a part of the value
        if argument.endswith('\\') or quoted_rest([], 0, argument):
            raise Refused('open_value', key=key)
        if scope == 'repo' and not path.is_file():
            raise Refused('no_file', file=str(path))
    elif operation == 'rename':
        check_rename(change, argument, path)
    if operation == 'comment' or not (scope == 'repo' or in_repository(path)):
        return
    if operation == 'value':
        private = [key] if is_private(key, argument) else []
    else:
        spans = setting_spans(userconfig.read_text(path), section or None, key,
                              reader(change['tool']))
        private = [name for name in (key, argument)
                   if any(is_private(name, value) for _, _, value in spans)]
    if private:
        raise Refused('personal_value', key=private[0], file=str(path))


def template_of(tool):
    return {'ralphex': templates.runner_template, 'agrouter': templates.router_template,
            'autopilot': templates.autopilot_template}[tool]


def plan(change, operation, argument, path):
    """The new text of path, with nothing written: (old text, text that the change starts from,
    new text, redacted lines of the new text, (key, lines) of the new setting or None)."""
    tool, key = change['tool'], change['key']
    section = change['section'] or None
    if operation == 'value':
        old, base, new = userconfig.planned(path, [(section, key, argument)], tool,
                                            template_of(tool), replace={(section, key)})
        start, end, _ = setting_spans(new, section, key, reader(tool))[-1]
        lines = [line.rstrip('\r') for line in config_lines(new)[start:end]]
        return old, base, new, shown(tool, new), (key, lines)
    old = userconfig.read_text(path)
    mark = '﻿' if old.startswith('﻿') else ''
    base = old[len(mark):]
    spans = setting_spans(base, section, key, reader(tool))
    if not spans:
        raise Refused('not_set', key=key, file=str(path))
    lines, seen = userconfig.split_lines(base), shown(tool, base)
    after, proposed = list(seen), None
    for start, end, _ in spans:
        if operation == 'comment':
            lines[start:end] = [f'# {line}' for line in lines[start:end]]
            after[start:end] = [f'# {line}' for line in seen[start:end]]
            continue
        lines[start] = renamed(lines[start], argument, tool)
        after[start] = renamed(seen[start], argument, tool)
        if is_secret_key(argument):
            after[start:end] = [f'{argument} = <set>'] + ['<set>'] * (end - start - 1)
        proposed = argument, [line.rstrip('\r\n') for line in lines[start:end]]
    return old, base, mark + ''.join(lines), after, proposed


def check_first(change, proposed, number, paths, new):
    """Refuse a new setting that its tool does not load, and a result that stops the
    notifications of ralphex."""
    tool = change['tool']
    if proposed and not configvalid.unchecked(tool, proposed[0]):
        key, lines = proposed
        program = find_cli() if tool == 'ralphex' else \
            shutil.which(ROUTER) if tool == 'agrouter' else None
        try:
            good = configvalid.check_setting(tool, program, change['section'], key, lines)
        except (configvalid.NotRun, OSError):
            good = None
        if good is not True:
            raise Refused('not_checked' if good is None else 'invalid_value', key=key)
    if tool != 'ralphex':
        return
    datas = [notify.values(path) for path in paths]
    before = set(notify.stoppers(datas))
    datas[number] = notify.values_in(new)
    written = {change['key'], proposed[0] if proposed else None}
    # a new problem, or one of a setting that this change writes
    bad = [(kind, key, detail) for kind, key, detail in notify.stoppers(datas)
           if (kind, key, detail) not in before
           or key in written and (kind != 'parse' or detail == number)]
    if bad:
        raise Refused('notification', keys=sorted({key for _, key, _ in bad}))


def apply(change, scope, operation, argument, write, files):
    """Check the change and, with write, put it into its file; the fields of the output."""
    number, path = target(change, scope, files)
    check_rules(change, operation, argument, scope, path)
    repo = lock_repo(path)
    with config_lock(repo) if repo else contextlib.nullcontext():
        old, base, new, after, proposed = plan(change, operation, argument, path)
        check_first(change, proposed, number, files[change['tool']], new)
        diff = changed_lines(base, new, shown(change['tool'], base), after)
        written = write and new != old
        if written:
            configfile.write_atomic(path, new.encode('utf-8'), private=scope == 'user')
    return {'file': str(path), 'new_file': not old.strip(), 'written': written, 'diff': diff}


def settle(change, repo, routed, files):
    """After a write: remember `applied`; True when the change is still open.

    A value that was not valid closes only when a new check of the files does not name it.
    """
    def still_open():
        return any(row['id'] == change['id']
                   for row in configchanges.open_changes(repo, routed, files))

    if change['kind'] == 'invalid':
        configchanges.detect(repo, routed, files)
        if still_open():
            return True
    try:
        configchanges.answer({change['id']: 'applied'}, files)
    except OSError:  # the file is written; a record that cannot be changed keeps the change
        pass
    return still_open()


def operation_of(args):
    """(operation, its value or new key) of the flags."""
    if args.value_stdin:
        value = sys.stdin.read().strip()
        if not value:
            die('no value on stdin')
        return 'value', value
    if args.value is not None:
        return 'value', args.value.strip()
    return ('comment', None) if args.comment_out else ('rename', args.rename.strip())


def cmd_set(args, repo, routed):
    operation, argument = operation_of(args)
    files = configchanges.config_files(repo)
    configchanges.detect(repo, routed, files)
    change = next((row for row in configchanges.open_changes(repo, routed, files)
                   if row['id'] == args.set), None)
    try:
        if change is None:
            raise Refused('unknown_change')
        done = apply(change, args.scope, operation, argument, args.write, files)
    except Refused as exc:
        emit({'ok': False, 'id': args.set, **exc.fields})
        sys.exit(1)
    except common.LockTimeout as exc:
        die(str(exc))
    except (OSError, ValueError) as exc:  # the text names a file or one byte, never a value
        die(f"cannot read or write a config of {change['tool']}: {exc}")
    if args.write:
        done['open'] = settle(change, repo, routed, files)
    emit({'ok': True, 'id': args.set, 'scope': args.scope, **done})
