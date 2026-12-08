"""Config templates, config states and the config-init and install-wrapper commands."""
import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path

from . import common, configfile
from .common import command_kwargs, die, emit, ROUTER, SCRIPT, state_root
from .findcli import find_cli
from .ini import (config_lines, HEADER_RE, LINE_BREAK, LOCK_HELD_ENV, config_lock, in_repository,
                  ini_set, is_private, key_as_read, lock_repo, redact)
from .timing import fmt_duration, POLICY


def comment_out_values(text):
    """Comment every active key so a local copy overrides nothing until set."""
    out = []
    for line in text.splitlines():
        stripped = line.strip()
        active = stripped and stripped[0] not in '#;' and '=' in stripped \
            and not HEADER_RE.match(stripped)
        out.append(f'# {line}' if active else line)
    return '\n'.join(out) + '\n'


CONFIG_DEST = {'ralphex': '.ralphex/config', 'agrouter': '.agrouter/config',
               'autopilot': '.autopilot/config'}
# a line each tool's template starts with: a file without it was written by hand (partial)
TEMPLATE_MARK = {'ralphex': '# ralphex configuration', 'agrouter': '# agrouter embedded defaults',
                 'autopilot': '# autopilot repository config'}


def config_state(path, tool):
    """missing, partial (hand-written, no template) or full (made from the tool's template)."""
    path = Path(path)
    if not path.exists():
        return 'missing'
    head = path.read_text(encoding='utf-8', errors='replace').splitlines()[:5]
    return 'full' if any(l.strip().startswith(TEMPLATE_MARK[tool]) for l in head) else 'partial'


def active_with_comments(text):
    """[(section, key, value, comment)] for active keys; comment = the # lines right above."""
    out, section, notes = [], None, []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            notes = []
            continue
        if line[0] in '#;':
            notes.append(line.lstrip('#;').strip())
            continue
        m = HEADER_RE.match(line)
        if m:
            section, notes = m.group(2).strip(), []
            continue
        if '=' in line:
            key, value = line.split('=', 1)
            out.append((section, key.strip(), value.strip(), '\n'.join(notes) or None))
        notes = []
    return out


class TemplateError(Exception):
    """A tool gave no config template; the text says why."""


def read_runner_template(program):
    """The runner's embedded default config, as `--dump-defaults` writes it."""
    tmp = state_root() / f'dump-{secrets.token_hex(4)}'
    try:
        code, out = common.run_quiet([program, '--dump-defaults', str(tmp)], timeout=60)
        src = tmp / 'config'
        if code != 0 or not src.exists():
            raise TemplateError(f'--dump-defaults failed: {out[-300:]}')
        return src.read_text(encoding='utf-8')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def runner_template():
    """read_runner_template for a command: an error ends it."""
    cli = find_cli()
    if not cli:
        die('not installed: ralphex.windows; run the autopilot-setup skill first')
    try:
        return read_runner_template(cli)
    except TemplateError as exc:
        die(str(exc))


def read_router_template(program=ROUTER, env=None):
    """The router's commented embedded defaults, as it writes them for a new global config.

    agrouter installs that template on its first run into an empty AGROUTER_CONFIG_DIR. Run it
    there, from an empty directory and with no key, so it reads no user config, sends no
    classifier request (it fails with classifier_no_key) and never touches the real global file.
    program and env: the router and the environment of the caller, else those of this process.
    """
    tmp = state_root() / f'router-{secrets.token_hex(4)}'
    (tmp / 'cwd').mkdir(parents=True)
    env = {k: v for k, v in (os.environ if env is None else env).items()
           if k != 'AGROUTER_CLASSIFIER_API_KEY'}
    env['AGROUTER_CONFIG_DIR'] = str(tmp / 'global')
    try:
        try:
            res = subprocess.run(**command_kwargs([program, '--api-key=', '-p', 'template']),
                                 capture_output=True, text=True, encoding='utf-8',
                                 errors='replace', timeout=60, cwd=tmp / 'cwd', env=env,
                                 stdin=subprocess.DEVNULL)
            out = (res.stdout + res.stderr).strip()
        except (OSError, subprocess.SubprocessError) as exc:
            out = str(exc)
        src = tmp / 'global' / 'config'
        if not src.exists():
            raise TemplateError(
                f'agrouter wrote no config template (upgrade agrouter): {out[-300:]}')
        text = src.read_text(encoding='utf-8')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # a template holds no secret; clear any key value anyway before it reaches a repository
    return re.sub(r'(?m)^(\s*[#;]?\s*api_key\s*=).*$', r'\1', text)


def router_template():
    """read_router_template for a command: an error ends it."""
    if not shutil.which(ROUTER):
        die('not installed: agrouter; run the autopilot-setup skill first')
    try:
        return read_router_template()
    except TemplateError as exc:
        die(str(exc))


def autopilot_template():
    lines = ['# autopilot repository config: committed, shared by everyone who runs autopilot here.',
             '# Layering: built-in defaults < ~/.config/autopilot/config (AUTOPILOT_CONFIG)',
             '# < this file < AUTOPILOT_TIMEOUTS. Comments must be on their own lines.',
             '# Only the response times are configurable: names, updates and wake are fixed.',
             '', '[timeouts]',
             '# Response time per decision: 90s, 10m, 1h, 1h30m or never. After it the',
             '# recommended answer is taken and logged. <key>.remind sets a reminder before it.']
    for key, (timeout, remind, about) in POLICY.items():
        lines.append(f'# {key}: {about}')
        lines.append(f'# {key} = {fmt_duration(timeout)}')
        if remind:
            lines.append(f'# {key}.remind = {fmt_duration(remind)}')
    return '\n'.join(lines) + '\n'


# a key line of a template, active or commented out. A prose line is not one: its first word is
# not followed by `=`, and a key starts with a small letter (unlike an environment variable)
TEMPLATE_KEY = re.compile(r'^(?:[#;]\s*)?([a-z][A-Za-z0-9_.-]*)\s*=(.*)$')


def parse_template(text):
    """{section: {'text': str, 'keys': {key: {'value': str, 'text': str}}}} of a template.

    '' is the section of the top keys. value is the built-in value. The text of a key is the
    comment block directly above it. Every other comment is text of a section: of the next
    header, or of the current section when a key comes first. A template can repeat a key as an
    example: the first line gives the value, and from the first repeated key to the next header
    each line is only text of the current section.
    """
    sections, name, example = {}, '', False
    notes, blocks = [], []  # the comment block that runs now; the ones a blank line ended

    def section(title):
        return sections.setdefault(title, {'text': [], 'keys': {}})

    for line in config_lines(text):
        line = line.strip()
        header = HEADER_RE.match(line)
        if header:
            name, example = header.group(2).strip(), False
            section(name)['text'] += blocks + notes
            notes, blocks = [], []
            continue
        match = None if example else TEMPLATE_KEY.match(line)
        if match:
            keys = section(name)['keys']
            key = match.group(1)
            section(name)['text'] += blocks
            blocks = []
            if key not in keys:
                keys[key] = {'value': redact(key, match.group(2).strip()),
                             'text': '\n'.join(notes)}
                notes = []
                continue
            example = True
        if line:
            notes.append(re.sub(r'^[#;] ?', '', line))
        elif example:
            section(name)['text'] += notes
            notes = []
        else:
            blocks += notes
            notes = []
    if blocks or notes:
        section(name)['text'] += blocks + notes
    return {title: {'text': '\n'.join(found['text']), 'keys': found['keys']}
            for title, found in sections.items()}


# sections autopilot no longer reads: the chat decides these per run
# sections autopilot no longer reads: the pipeline hardcodes them; only [timeouts] is read
OBSOLETE_SECTIONS = ('review', 'publish', 'updates', 'wake', 'compact', 'worktree')


def cmd_config_init(args):
    """Write a tool's full commented default config into the repository (nothing active yet).

    --merge upgrades a partial (hand-written) file: the template is written and every active
    key of the old file is set again in it, with the comment lines that stood above it. It
    refuses a repository file that holds a secret or a notify_* key.
    """
    dest = Path(args.dest or CONFIG_DEST[args.tool])
    repo = lock_repo(dest)
    # a file inside the repository changes under config_lock, like config-set and set-docs
    if repo and not os.environ.get(LOCK_HELD_ENV):
        try:
            with config_lock(repo):
                return write_config_init(args, dest)
        except common.LockTimeout as exc:
            die(str(exc))
    return write_config_init(args, dest)


def write_config_init(args, dest):
    state = config_state(dest, args.tool)
    if state != 'missing' and not args.force and not (args.merge and state == 'partial'):
        emit({'ok': True, 'tool': args.tool, 'file': str(dest), 'created': False,
              'state': state})
        return
    kept = [item for item in active_with_comments(dest.read_text(encoding='utf-8'))
            if not (args.tool == 'autopilot' and item[0] in OBSOLETE_SECTIONS)] \
        if state == 'partial' and args.merge else []
    private = [f'[{sec}] {key_as_read(k)}' if sec else key_as_read(k)
               for sec, k, value, _ in kept if is_private(k, value)]
    if private and in_repository(dest):
        die(f'refusing to merge {dest}: it holds {", ".join(private)}, and repository configs '
            'are committed; move each of these lines to the global config, then run the same '
            'command again')
    text = comment_out_values({'ralphex': runner_template, 'agrouter': router_template,
                               'autopilot': autopilot_template}[args.tool]())
    for section, key, value, comment in kept:
        text = ini_set(text, key, value, section, comment)
    if kept:
        # outside the repository, so the old file is never committed by accident
        backup = state_root() / 'config-backups' / \
            f'{dest.parent.name}-{dest.name}-{time.strftime("%Y%m%d-%H%M%S")}'
        # the old file can hold a secret: only the owner reads the backups
        configfile.make_private_folder(backup.parent)
        if not common.WINDOWS:
            os.chmod(backup.parent, 0o700)  # an older version made it with the default mode
        configfile.write_atomic(backup, dest.read_bytes(), private=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    configfile.write_atomic(dest, text)
    emit({'ok': True, 'tool': args.tool, 'file': str(dest), 'created': True, 'state': 'full',
          'merged': [f'[{sec}] {key_as_read(k)}' if sec else key_as_read(k)
                     for sec, k, _, _ in kept],
          'backup': str(backup) if kept else None})


def sh_literal(value):
    """A POSIX shell word that is exactly value: always single-quoted."""
    return "'" + value.replace("'", "'\\''") + "'"


def cmd_install_wrapper(args):
    """Install the Codex-through-router wrapper into .ralphex/scripts/.

    A direct call holds config_lock, so it cannot run while set-docs or upgrade-wrapper may
    put the wrapper files back. Those two hold the lock themselves and set LOCK_HELD_ENV.
    """
    repo = common.git_root()
    if repo and not os.environ.get(LOCK_HELD_ENV):
        try:
            with config_lock(repo):
                return write_wrapper(args)
        except common.LockTimeout as exc:
            die(str(exc))
    return write_wrapper(args)


def write_wrapper(args):
    assets = SCRIPT.parents[2] / 'autopilot-setup' / 'assets'
    for name in list(args.docs) + list(args.doc_dirs):
        if LINE_BREAK.search(name):
            die(f'a name with a line break is not allowed: {name!r}')
    dest_dir = Path('.ralphex/scripts')
    dest_dir.mkdir(parents=True, exist_ok=True)
    windows = args.windows or common.WINDOWS
    names = ['codex-agrouter.cmd', 'codex-agrouter.py'] if windows else ['codex-agrouter.sh']
    for name in names:
        dest = dest_dir / name
        if dest.exists() and not args.force:
            die(f'{dest} exists; pass --force to replace it')
    for name in names:
        text = (assets / name).read_text(encoding='utf-8')
        if name.endswith('.sh'):
            # single quotes: bash expands nothing inside, so "$" or "`" in a file name stays literal
            text = text.replace('__DOCS__', '\n'.join(f'  {sh_literal(d)}' for d in args.docs)) \
                       .replace('__DOC_DIRS__', '\n'.join(f'  {sh_literal(d)}' for d in args.doc_dirs))
            text = re.sub(r'\(\n\n\)', '()', text)
        elif name.endswith('.py'):
            text = text.replace('DOCS = []', f'DOCS = {args.docs!r}', 1) \
                       .replace('DOC_DIRS = []', f'DOC_DIRS = {args.doc_dirs!r}', 1)
        dest = dest_dir / name
        # through a temporary file: a failed write (disk full) keeps the old wrapper whole
        configfile.write_atomic(dest, text.replace('\r\n', '\n').replace('\n', '\r\n')
                            if name.endswith('.cmd') else text, newline='')
        if name.endswith('.sh'):
            dest.chmod(0o755)
    command = str(dest_dir / names[0]).replace('\\', '/')
    emit({'ok': True, 'files': [str(dest_dir / n) for n in names], 'codex_command': command})
