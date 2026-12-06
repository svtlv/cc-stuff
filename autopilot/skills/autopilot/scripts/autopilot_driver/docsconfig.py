"""The routing wrapper and its documentation arguments (set-docs)."""
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

from . import common
from .common import die, emit, ROUTER, SCRIPT, WRAPPER_MARKER
from .ini import cli_config_paths, ini_set, merged


# agrouter reads both `--doc=PATH` and `--doc PATH`
DOC_ARG_RE = re.compile(r'(?<!\S)--doc(?:=|\s+)("(?:[^"\\]|\\.)*"|\S+)')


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


def parse_wrapper(repo, codex_command):
    """What the Codex wrapper feeds the router: docs, folders, and who wrote it."""
    wrapper = Path(repo) / codex_command if codex_command else None
    if not wrapper or not wrapper.is_file():
        return None
    text = wrapper.read_text(encoding='utf-8', errors='replace')
    if wrapper.suffix.lower() == '.cmd':
        companion = wrapper.with_suffix('.py')
        if companion.is_file() and companion.name in text:
            python_text = companion.read_text(encoding='utf-8', errors='replace')
            if WRAPPER_MARKER in python_text:
                text = python_text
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
    return {'path': codex_command, 'style': 'autopilot' if WRAPPER_MARKER in text else 'hand-written',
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
            argv = ['install-wrapper', '--force', '--docs', *args.docs, '--doc-dirs', *args.doc_dirs]
            if Path(wrapper['path']).suffix.lower() == '.cmd':
                argv.append('--windows')
            res = subprocess.run([sys.executable, str(SCRIPT), *argv], cwd=repo,
                                 capture_output=True, text=True)
            result['wrapper'] = json.loads(res.stdout or '{}')
            command = result['wrapper'].get('codex_command')
            if command and command != wrapper['path']:
                local.write_text(ini_set(local.read_text(encoding='utf-8') if local.exists() else '',
                                         'codex_command', command), encoding='utf-8')
    emit(result)
