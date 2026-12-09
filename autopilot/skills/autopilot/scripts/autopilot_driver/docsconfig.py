"""The routing wrapper and its documentation arguments (set-docs)."""
import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from . import common, configfile
from .common import die, emit, ROUTER, SCRIPT, WRAPPER_VERSION, is_generated_wrapper, wrapper_version
from .ini import (LINE_BREAK, LOCK_HELD_ENV, SECRET_ARG, cli_config_paths, config_lock, ini_set,
                  runner_settings)


# agrouter reads both `--doc=PATH` and `--doc PATH`
DOC_ARG_RE = re.compile(r'(?<!\S)--doc(?:=|\s+)("(?:[^"\\]|\\.)*"|\S+)')


def runner_arg(value):
    """One value for a runner *_args line, quoted the way the runner's splitArgs reads it."""
    if not re.search(r'[\s"\'\\]', value):
        return value
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


def router_split(claude_args):
    """(head, tail) of claude_args at its first ' -- ' separator: the options of agrouter and
    the ones that it passes to claude. tail is None when there is no separator."""
    head, separator, tail = (claude_args or '').partition(' -- ')
    return head, (tail if separator else None)


def claude_docs(claude_args):
    """--doc paths in claude_args before its ' -- ' separator."""
    docs = []
    for raw in DOC_ARG_RE.findall(router_split(claude_args)[0]):
        if raw.startswith('"') and raw.endswith('"') and len(raw) > 1:
            raw = re.sub(r'\\(.)', r'\1', raw[1:-1])
        docs.append(raw)
    return docs


# one whole-argument-list word of a shell script: $@, ${@} or ${@:N}
SH_WHOLE_LIST = re.compile(r'\$@|\$\{@\}|\$\{@:(\d+)\}')
SH_ARRAY_FROM_ARGS = re.compile(r'\b(\w+)=\(([^)]*)\)')


def _without_comments(text, marks):
    """The text with its full-line comments removed (a comment never forwards anything)."""
    return '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith(marks))


def _without_cmd_comments(text):
    """The batch text with its `rem` and `::` lines removed."""
    return '\n'.join(line for line in text.splitlines()
                     if not re.match(r'\s*(rem(\s|$)|::)', line, re.IGNORECASE))


def _sh_whole_list(text):
    """True when the shell text holds a word that stands for every argument."""
    for found in SH_WHOLE_LIST.finditer(text):
        # ${@:N} with N of 2 or less drops at most the leading exec
        if found.group(1) is None or int(found.group(1)) <= 2:
            return True
    return False


def forwards_args(text, suffix):
    """True when a wrapper's text passes all of its arguments on (a heuristic, not a proof).

    The form depends on the file type: "$@" for sh, %* for cmd, sys.argv[1:] for Python,
    @args for PowerShell. A form that drops only the leading exec (shift, "${@:2}",
    sys.argv[2:]) counts. Anything else gives False.
    """
    suffix = (suffix or '').lower()
    if suffix in ('.cmd', '.bat'):
        return '%*' in _without_cmd_comments(text)
    if suffix == '.py':
        return bool(re.search(r'sys\.argv\[[12]:\]', _without_comments(text, '#')))
    if suffix == '.ps1':
        return bool(re.search(r'@args\b|\$args\b', _without_comments(text, '#')))
    text = _without_comments(text, '#')
    if any(int(n) >= 2 for n in re.findall(r'\bshift\s+(\d+)', text)):
        return False  # shift 2 or more drops more than the leading exec
    names = {m.group(1) for m in SH_ARRAY_FROM_ARGS.finditer(text) if _sh_whole_list(m.group(2))}
    rest = SH_ARRAY_FROM_ARGS.sub(lambda m: '' if m.group(1) in names else m.group(0), text)
    if _sh_whole_list(rest):
        return True
    return any(re.search(r'\$\{' + re.escape(name) + r'\[[@*]\]\}', rest) for name in names)


SH_DOUBLE = r'"(?:[^"\\]|\\.)*"'  # a double-quoted word may hold ")" and \" or \\
SH_WORD = re.compile(r"""(?:'[^']*'|""" + SH_DOUBLE + r"""|\\.)+""")
SH_PART = re.compile(r"""'([^']*)'|"((?:[^"\\]|\\.)*)"|\\(.)""")
SH_ARRAY = r"=\(((?:[^)'\"\\]|\\.|'[^']*'|" + SH_DOUBLE + r")*)\)"


def shell_words(block):
    """The literal words of a shell array body, read left to right as bash reads them.

    A quote inside another quote is part of the word ('Guide "v2".md' is one word). A word
    with a shell variable in double quotes is no literal path and is left out.
    """
    words = []
    for match in SH_WORD.finditer(block):
        parts = SH_PART.findall(match.group(0))
        # an escaped \$ or \` is literal; a bare one starts an expansion
        if any(re.search(r'[$`]', re.sub(r'\\.', '', double)) for _single, double, _escaped in parts):
            continue
        words.append(''.join(single or re.sub(r'\\([\\"$`])', r'\1', double) or escaped
                             for single, double, escaped in parts))
    return words


def parse_wrapper(repo, codex_command):
    """What the Codex wrapper feeds the router: docs, folders, and who wrote it."""
    wrapper = Path(repo) / codex_command if codex_command else None
    if not wrapper or not wrapper.is_file():
        return None
    text = wrapper.read_text(encoding='utf-8', errors='replace')
    versions = [wrapper_version(text)]
    generated = is_generated_wrapper(text)  # the configured file itself, not a helper behind it
    forwards = forwards_args(text, wrapper.suffix)
    if wrapper.suffix.lower() == '.cmd':
        companion = wrapper.with_suffix('.py')
        if companion.is_file() and companion.name in text:
            python_text = companion.read_text(encoding='utf-8', errors='replace')
            forwards = forwards and forwards_args(python_text, '.py')
            if is_generated_wrapper(python_text):
                text = python_text
                # a hand-written .cmd that starts a generated .py stays hand-written
                if generated:
                    versions.append(wrapper_version(python_text))
    versions = [v for v in versions if v is not None]
    docs, folders = [], []
    literal = {'docs': [], 'doc_dirs': []}  # exact paths: "$" and quotes stay as written
    # template style: docs=( 'x' ) doc_dirs=( 'docs/x' ) (older: "x"); hand-written:
    # --doc="$root/x", "$root"/docs/x/*.md
    for name in ('docs', 'doc_dirs'):
        # the name starts a line (after an optional local/declare): "doc_dirs=()" inside a file name is no array
        block = re.search(r'(?m)^[ \t]*(?:(?:local|declare|typeset|readonly)[ \t]+(?:-\w+[ \t]+)*)?'
                          + name + SH_ARRAY, text)
        if block:
            literal[name] += shell_words(block.group(1))
    docs += re.findall(r'--doc="\$root/([^"]+)"', text)
    folders += re.findall(r'\$root"?/([^"*\s]+)/\*\.md', text)
    for name, key in (('DOCS', 'docs'), ('DOC_DIRS', 'doc_dirs')):
        block = re.search(r'(?m)^[ \t]*' + name + r' = (\[[^\n]*\])', text)
        if block:
            try:
                values = ast.literal_eval(block.group(1))
                literal[key] += [v for v in values if isinstance(v, str)]
            except (ValueError, SyntaxError):
                pass
    # quoted fragments of hand-written --doc="$root/x" entries are not paths
    # (nor are shell variables such as the template's own "$root/$doc" loop line)
    def is_path(d):
        return bool(d) and '--doc' not in d and '$' not in d
    docs = [d for d in docs if is_path(d)] + literal['docs']
    folders = [d for d in folders if is_path(d)] + literal['doc_dirs']
    # a cmd and Python pair counts as old when either file is old
    return {'path': codex_command, 'style': 'autopilot' if generated else 'hand-written',
            'version': min(versions) if versions else None, 'forwards': forwards,
            'routes': ROUTER in text, 'docs': docs, 'doc_dirs': folders}


def doc_drift(repo, claude_args, codex_command):
    """Compare claude_args --doc files with the disk and the wrapper's doc folders."""
    listed = claude_docs(claude_args)
    root = Path(repo)
    missing = [d for d in listed if not (root / d).is_file()]
    wrapper = parse_wrapper(repo, codex_command) or {'doc_dirs': []}
    found = sorted({str(p.relative_to(root)).replace('\\', '/')
                    for f in wrapper['doc_dirs'] for p in (root / f).glob('*.md')})
    unlisted = [f for f in found if f not in listed]
    return {'missing': missing, 'unlisted': unlisted} if missing or unlisted else None


def locked(command):
    """Run a command that changes the repository config while it holds config_lock."""
    def run(args):
        repo = common.git_root()
        if not repo:
            die('not inside a git repository')
        try:
            with config_lock(repo):
                command(args, repo)
        except common.LockTimeout as exc:
            die(str(exc))
    run.__doc__ = command.__doc__
    return run


def set_docs(args, repo):
    """Change the routing docs in claude_args and the Codex wrapper together."""
    local = Path(repo) / '.ralphex/config'
    eff = runner_settings(cli_config_paths(repo))
    missing = [d for d in args.docs if not (Path(repo) / d).is_file()] + \
        [d for d in args.doc_dirs if not (Path(repo) / d).is_dir()]
    if missing:
        die(f'not found: {", ".join(missing)}')
    bad = [d for d in list(args.docs) + list(args.doc_dirs) if LINE_BREAK.search(d)]
    if bad:
        die(f'a name with a line break is not allowed: {", ".join(map(repr, bad))}')
    wrapper = parse_wrapper(repo, eff.get('codex_command'))
    replaces = bool(wrapper) and (wrapper['style'] != 'hand-written' or args.replace_wrapper)
    if replaces:
        # refuse before any file changes: claude_args and the wrapper change together or not at all
        conflict = wrapper_conflict(repo, wrapper)
        if conflict:
            die(conflict)
    result = {'ok': True}
    new_args = None
    claude_args = eff.get('claude_args', '')
    if ROUTER in eff.get('claude_command', '') and ' -- ' in claude_args:
        head, tail = router_split(claude_args)
        head = re.sub(r'\s*' + DOC_ARG_RE.pattern, '', head).strip()
        files = list(args.docs) + sorted(
            str(p.relative_to(repo)).replace('\\', '/')
            for d in args.doc_dirs for p in (Path(repo) / d).glob('*.md'))
        bad = [f for f in files if LINE_BREAK.search(f)]  # a name found in a folder
        if bad:
            die(f'a name with a line break is not allowed: {", ".join(map(repr, bad))}')
        new_args = ' '.join([head] + [f'--doc={runner_arg(f)}' for f in dict.fromkeys(files)]) \
            + ' -- ' + tail
        if SECRET_ARG.search(new_args):  # the effective value can come from the global config
            die('claude_args holds an --api-key value, and set-docs writes claude_args into '
                '.ralphex/config, which is committed: remove it from claude_args and store the '
                'key in the global agrouter config')
        result['claude_args'] = new_args
    before = local.read_text(encoding='utf-8') if local.exists() else None
    if new_args is not None:
        # claude_args goes first: a failed write here leaves the wrapper as it was
        try:
            local.parent.mkdir(parents=True, exist_ok=True)
            configfile.write_atomic(local, ini_set(before or '', 'claude_args', new_args))
        except BaseException:
            restore_config(local, before, new_args)  # a partial write must not stay
            raise
    if wrapper:
        if not replaces:
            result['wrapper'] = (f"{wrapper['path']} is hand-written and was not changed; "
                                 'pass --replace-wrapper to replace it with the template')
        else:
            try:
                result['wrapper'] = regenerate_wrapper(repo, wrapper, args.docs, args.doc_dirs)
            except BaseException:
                restore_config(local, before, new_args)
                raise
            if not result['wrapper'].get('ok'):
                # the install failed: put claude_args back, so both lists stay the same
                restore_config(local, before, new_args)
                die(f"the wrapper {wrapper['path']} was not changed: "
                    f"{result['wrapper'].get('error') or 'install-wrapper gave no result'}")
    emit(result)


def restore_config(local, before, new_args):
    """Put the repository config back as it was before set-docs changed claude_args."""
    if new_args is None:
        return
    if before is None:
        # a link to a missing file stays a link: write_atomic made the file it points to
        Path(os.path.realpath(local)).unlink(missing_ok=True)
    else:
        configfile.write_atomic(local, before)


def writes_windows_pair(wrapper):
    """True when install-wrapper writes the .cmd and .py pair: for a .cmd wrapper, or on Windows."""
    return Path(wrapper['path']).suffix.lower() == '.cmd' or common.WINDOWS


def wrapper_conflict(repo, wrapper):
    """The error text when install-wrapper would overwrite a file that autopilot did not generate.

    install-wrapper writes the fixed folder .ralphex/scripts. A wrapper with another path does
    not own the files there. Every file the install writes is checked, not only the wrapper's own.
    """
    own = (Path(repo) / wrapper['path']).resolve()
    for name in ('codex-agrouter.cmd', 'codex-agrouter.py') if writes_windows_pair(wrapper) \
            else ('codex-agrouter.sh',):
        dest = Path(repo) / '.ralphex/scripts' / name
        if dest.is_file() and dest.resolve() != own and \
                not is_generated_wrapper(dest.read_text(encoding='utf-8', errors='replace')):
            return (f'{dest.relative_to(repo).as_posix()} exists and is not an autopilot wrapper: '
                    'it was not overwritten')
    return None


WRAPPER_FILES = ('codex-agrouter.cmd', 'codex-agrouter.py', 'codex-agrouter.sh')


def snapshot_files(paths):
    """The bytes and mode of each file in paths (None for a file that does not exist)."""
    saved = {}
    for path in paths:
        path = Path(path)
        saved[path] = (path.read_bytes(), path.stat().st_mode & 0o7777) if path.is_file() else None
    return saved


def restore_files(saved):
    """Put every file of a snapshot back as it was.

    A file that did not change is left alone, so a read-only file that the install never wrote
    cannot stop the rollback. A file that cannot be restored does not stop the others: the
    error is raised after every file was tried.
    """
    failed = []
    for path, state in saved.items():
        try:
            if state is None:
                if path.exists():
                    path.unlink()
            elif snapshot_files([path])[path] != state:
                configfile.write_atomic(path, state[0])
                path.chmod(state[1])
        except OSError as exc:
            failed.append(f'{path}: {exc}')
    if failed:
        raise OSError('could not put back: ' + '; '.join(failed))


def regenerate_wrapper(repo, wrapper, docs, doc_dirs):
    """Write the template again over a wrapper (install-wrapper --force) with the given doc lists.

    The .cmd and .py pair stays a pair. When the new wrapper has another path, codex_command in
    the repository config follows it. Run from the repository root: install-wrapper writes
    the relative folder .ralphex/scripts. Return the install-wrapper result. When the install
    or the config write fails, the wrapper files and the config are put back as they were.
    """
    windows = writes_windows_pair(wrapper)
    conflict = wrapper_conflict(repo, wrapper)
    if conflict:
        return {'ok': False, 'error': conflict}
    # --docs=<name> keeps a name that starts with "-" from reading as an option
    argv = ['install-wrapper', '--force', *(f'--docs={d}' for d in docs),
            *(f'--doc-dirs={d}' for d in doc_dirs)]
    if windows:
        argv.append('--windows')
    local = Path(repo) / '.ralphex/config'
    saved = snapshot_files([Path(repo) / '.ralphex/scripts' / n for n in WRAPPER_FILES] + [local])
    try:
        res = subprocess.run([sys.executable, str(SCRIPT), *argv], cwd=repo,
                             capture_output=True, text=True,
                             env=dict(os.environ, **{LOCK_HELD_ENV: '1'}))
        try:
            result = json.loads(res.stdout or '{}')
        except ValueError:
            result = {'ok': False, 'error': (res.stderr or res.stdout or '').strip()[-300:]}
        if not result.get('ok'):
            # the install may have written some files before it failed
            restore_files(saved)
            return result
        command = result.get('codex_command')
        if command and command != wrapper['path']:
            configfile.write_atomic(local, ini_set(local.read_text(encoding='utf-8') if local.exists() else '',
                                               'codex_command', command))
    except BaseException:
        restore_files(saved)
        raise
    return result


def upgrade_wrapper(args, repo):
    """Write an older generated Codex wrapper again, with its doc lists kept.

    A hand-written wrapper and a current one stay as they are. The doc lists come from the
    wrapper itself, so no list is lost.
    """
    eff = runner_settings(cli_config_paths(repo))
    wrapper = parse_wrapper(repo, eff.get('codex_command'))
    if not wrapper:
        emit({'ok': True, 'upgraded': False, 'wrapper': None,
              'message': 'no Codex wrapper is configured (codex_command); nothing to upgrade'})
        return
    base = {'ok': True, 'upgraded': False, 'path': wrapper['path'], 'version': wrapper['version']}
    if wrapper['style'] == 'hand-written':
        emit(dict(base, message=f"{wrapper['path']} is hand-written and was not changed; "
                                'pass --replace-wrapper to set-docs to replace it with the template'))
    elif wrapper['version'] >= WRAPPER_VERSION:
        emit(dict(base, message=f"{wrapper['path']} is version {wrapper['version']}: "
                                'it is current and was not changed'))
    else:
        install = regenerate_wrapper(repo, wrapper, wrapper['docs'], wrapper['doc_dirs'])
        if 'error' in install or not install.get('ok'):
            die(f"the wrapper {wrapper['path']} was not upgraded: "
                f"{install.get('error') or 'install-wrapper gave no result'}")
        emit(dict(base, upgraded=True, to=WRAPPER_VERSION, files=install.get('files'),
                  codex_command=install.get('codex_command'),
                  docs=wrapper['docs'], doc_dirs=wrapper['doc_dirs'],
                  message=f"{wrapper['path']} was version {wrapper['version']}; "
                          f'it is now version {WRAPPER_VERSION}'))


cmd_set_docs = locked(set_docs)
cmd_upgrade_wrapper = locked(upgrade_wrapper)
