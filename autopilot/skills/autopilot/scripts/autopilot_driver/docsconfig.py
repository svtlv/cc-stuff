"""The routing wrapper and its documentation arguments (set-docs)."""
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

from . import common
from .common import die, emit, ROUTER, SCRIPT, WRAPPER_MARKER, WRAPPER_VERSION, wrapper_version
from .ini import cli_config_paths, ini_set, merged


DOC_ARG_RE = re.compile(r'--doc=("(?:[^"\\]|\\.)*"|\S+)')


def runner_arg(value):
    """One value for a runner *_args line, quoted the way the runner's splitArgs reads it."""
    if not re.search(r'[\s"\'\\]', value):
        return value
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


def claude_docs(claude_args):
    """--doc paths in claude_args before its ' -- ' separator."""
    docs = []
    for raw in DOC_ARG_RE.findall((claude_args or '').split(' -- ')[0]):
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


def parse_wrapper(repo, codex_command):
    """What the Codex wrapper feeds the router: docs, folders, and who wrote it."""
    wrapper = Path(repo) / codex_command if codex_command else None
    if not wrapper or not wrapper.is_file():
        return None
    text = wrapper.read_text(encoding='utf-8', errors='replace')
    versions = [wrapper_version(text)]
    forwards = forwards_args(text, wrapper.suffix)
    if wrapper.suffix.lower() == '.cmd':
        companion = wrapper.with_suffix('.py')
        if companion.is_file() and companion.name in text:
            python_text = companion.read_text(encoding='utf-8', errors='replace')
            forwards = forwards and forwards_args(python_text, '.py')
            if WRAPPER_MARKER in python_text:
                text = python_text
                versions.append(wrapper_version(python_text))
    versions = [v for v in versions if v is not None]
    docs, folders = [], []
    literal = {'docs': [], 'doc_dirs': []}  # single-quoted words: exact paths, "$" included
    # template style: docs=( 'x' ) doc_dirs=( 'docs/x' ) (older: "x"); hand-written:
    # --doc="$root/x", "$root"/docs/x/*.md
    for name, target in (('docs', docs), ('doc_dirs', folders)):
        block = re.search(name + r"=\(((?:[^)'\\]|\\.|'[^']*')*)\)", text)
        if block:
            target += re.findall(r'"([^"$]+)"', block.group(1))
            for word in re.findall(r"(?:'[^']*'\\')*'[^']*'", block.group(1)):
                literal[name].append(re.sub(r"'\\''", "'", word)[1:-1])
    docs += re.findall(r'--doc="\$root/([^"]+)"', text)
    folders += re.findall(r'\$root"?/([^"*\s]+)/\*\.md', text)
    for name, target in (('DOCS', docs), ('DOC_DIRS', folders)):
        block = re.search(name + r' = (\[[^\n]*\])', text)
        if block:
            try:
                values = ast.literal_eval(block.group(1))
                target += [v for v in values if isinstance(v, str)]
            except (ValueError, SyntaxError):
                pass
    # quoted fragments of hand-written --doc="$root/x" entries are not paths
    # (nor are shell variables such as the template's own "$root/$doc" loop line)
    def is_path(d):
        return bool(d) and '--doc' not in d and '$' not in d
    docs = [d for d in docs if is_path(d)] + literal['docs']
    folders = [d for d in folders if is_path(d)] + literal['doc_dirs']
    # a cmd and Python pair counts as old when either file is old
    return {'path': codex_command, 'style': 'autopilot' if WRAPPER_MARKER in text else 'hand-written',
            'version': min(versions) if versions else None, 'forwards': forwards,
            'routes': ROUTER in text, 'docs': sorted(set(docs)), 'doc_dirs': sorted(set(folders))}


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


def cmd_set_docs(args):
    """Change the routing docs in claude_args and the Codex wrapper together."""
    repo = common.git_root()
    local = Path(repo) / '.ralphex/config'
    eff = merged(cli_config_paths(repo)).get('', {})
    missing = [d for d in args.docs if not (Path(repo) / d).is_file()] + \
        [d for d in args.doc_dirs if not (Path(repo) / d).is_dir()]
    if missing:
        die(f'not found: {", ".join(missing)}')
    result = {'ok': True}
    claude_args = eff.get('claude_args', '')
    if ROUTER in eff.get('claude_command', '') and ' -- ' in claude_args:
        head, tail = claude_args.split(' -- ', 1)
        head = re.sub(r'\s*' + DOC_ARG_RE.pattern, '', head).strip()
        files = list(args.docs) + sorted(
            str(p.relative_to(repo)).replace('\\', '/')
            for d in args.doc_dirs for p in (Path(repo) / d).glob('*.md'))
        new = ' '.join([head] + [f'--doc={runner_arg(f)}' for f in dict.fromkeys(files)]) \
            + ' -- ' + tail
        local.write_text(ini_set(local.read_text(encoding='utf-8') if local.exists() else '',
                                 'claude_args', new), encoding='utf-8')
        result['claude_args'] = new
    wrapper = parse_wrapper(repo, eff.get('codex_command'))
    if wrapper:
        if wrapper['style'] == 'hand-written' and not args.replace_wrapper:
            result['wrapper'] = (f"{wrapper['path']} is hand-written and was not changed; "
                                 'pass --replace-wrapper to replace it with the template')
        else:
            result['wrapper'] = regenerate_wrapper(repo, wrapper, args.docs, args.doc_dirs)
    emit(result)


def regenerate_wrapper(repo, wrapper, docs, doc_dirs):
    """Write the template again over a wrapper (install-wrapper --force) with the given doc lists.

    The .cmd and .py pair stays a pair. When the new wrapper has another path, codex_command in
    the repository config follows it. Run from the repository root: install-wrapper writes
    the relative folder .ralphex/scripts. Return the install-wrapper result.
    """
    argv = ['install-wrapper', '--force', '--docs', *docs, '--doc-dirs', *doc_dirs]
    if Path(wrapper['path']).suffix.lower() == '.cmd':
        argv.append('--windows')
    res = subprocess.run([sys.executable, str(SCRIPT), *argv], cwd=repo,
                         capture_output=True, text=True)
    result = json.loads(res.stdout or '{}')
    command = result.get('codex_command')
    if command and command != wrapper['path']:
        local = Path(repo) / '.ralphex/config'
        local.write_text(ini_set(local.read_text(encoding='utf-8') if local.exists() else '',
                                 'codex_command', command), encoding='utf-8')
    return result


def cmd_upgrade_wrapper(args):
    """Write an older generated Codex wrapper again, with its doc lists kept.

    A hand-written wrapper and a current one stay as they are. The doc lists come from the
    wrapper itself, so no list is lost.
    """
    repo = common.git_root()
    if not repo:
        die('not inside a git repository')
    eff = merged(cli_config_paths(repo)).get('', {})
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
