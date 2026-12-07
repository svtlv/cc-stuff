"""The changes of the config templates since the record and the settings of the user files that a
new version breaks: the detection, the open changes, the answers and `config-changes`.

A template change is `new` (a key that the record does not have), `default` (another built-in
value) or `choice` (other comment text of a key or a section). A key that left its template goes
into the removed list of the record and stays there until it comes back. A user file that sets
such a key has a `removed` change. A value that a tool or the driver proves to be not valid is
`invalid`. These two kinds are required: they are read from the record and the user files, so
they also show in a repository that comes after the upgrade. The detection reads a tool version
from the cache and a template only when that version is not the recorded one.
"""
import contextlib
import hashlib
import os
import re
import shutil
import sys

from . import common, configvalid, templaterecord, templates
from .common import die, emit, ROUTER, SCRIPT
from .findcli import find_cli
from .ini import cli_config_paths, router_config_paths
from .timing import autopilot_config_paths, global_autopilot_config
from .updates import runner_version, tool_info, version_tag

TOOLS = ('ralphex', 'agrouter', 'autopilot')
CHECKED = ('ralphex', 'agrouter')  # the tools whose own load can prove a value not valid
REQUIRED = ('removed', 'invalid')
ANSWERS = ('applied', 'keep')
NOTHING = {'value': None, 'text': ''}
MANIFEST = SCRIPT.parents[3] / '.claude-plugin/plugin.json'  # it names the autopilot version
# the same version for a host that gets only the skill folders, with no plugin manifest (hosts.md)
SKILL = SCRIPT.parents[1] / 'SKILL.md'
SKILL_VERSION = re.compile(r'(?m)^metadata:\n(?:  .*\n)*?  version: "([^"]+)"$')


def autopilot_version():
    version = common.read_json(MANIFEST, {}).get('version')
    if version:
        return version
    try:
        found = SKILL_VERSION.search(SKILL.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return found.group(1) if found else None


def installed(tool):
    """(version, reader of the template, program) of tool, or None when the driver cannot tell."""
    if tool == 'autopilot':
        version = autopilot_version()
        return (version, templates.autopilot_template, None) if version else None
    program = find_cli() if tool == 'ralphex' else shutil.which(ROUTER)
    line = tool_info(program)['version'] if program else None
    if runner_version(line) is None:
        return None
    read = templates.read_runner_template if tool == 'ralphex' else templates.read_router_template
    return version_tag(line), lambda: read(program), program


def config_files(repo, runner=None):
    """{tool: [global file, repository file]} of the user configs; only the global one with no
    repo. runner: the two runner files of a request with `--config-dir`."""
    count = 2 if repo else 1
    return {'ralphex': (runner or cli_config_paths(repo))[:count],
            'agrouter': router_config_paths(repo)[:count],
            'autopilot': autopilot_config_paths(repo) if repo else [global_autopilot_config()]}


def repo_key(repo):
    """The name of a checkout in the record; '' stands for no repository."""
    return os.path.normcase(os.path.realpath(repo)) if repo else ''


def check_files(repo, versions, programs, files):
    """Let each tool load the user files of repo: one time for each repository and tool version,
    and again only while a value is not valid and a file changed.

    An answer that proves nothing keeps the open values. With no answer, nothing is recorded.
    """
    key = repo_key(repo)
    known = (templaterecord.read().get('repos') or {}).get(key) or {}
    results = {}
    for tool in CHECKED:
        if not versions.get(tool):
            continue
        entry = known.get(tool) or {}
        stamps = [templaterecord.file_stamp(path) for path in files[tool]]
        if entry.get('version') == versions[tool] \
                and (not entry.get('invalid') or entry.get('files') == stamps):
            continue
        try:
            found = configvalid.check(tool, programs[tool], files[tool])
        except (configvalid.NotRun, OSError):
            continue
        results[tool] = {'version': versions[tool], 'files': stamps,
                         'invalid': entry.get('invalid') or [] if found is None else found}
    if results:
        with contextlib.suppress(OSError):  # also LockTimeout
            with templaterecord.update() as data:
                data.setdefault('repos', {}).setdefault(key, {}).update(results)


def detect(repo=None, routed=True, files=None):
    """Bring the record up to the installed versions and check the user files of repo; {tool:
    version, or None}. With routed False the repository uses no agrouter, so none starts.

    A template that cannot be read changes nothing, and so does a record that cannot be
    written: a later command tries again.
    """
    known = templaterecord.read().get('templates') or {}
    versions, found, programs = {}, {}, {}
    for tool in TOOLS:
        state = installed(tool) if routed or tool != 'agrouter' else None
        versions[tool] = state[0] if state else None
        programs[tool] = state[2] if state else None
        if not state or (known.get(tool) or {}).get('version') == state[0]:
            continue
        try:
            parsed = templates.parse_template(state[1]())
        except (templates.TemplateError, OSError, ValueError):
            continue
        if any(section['keys'] for section in parsed.values()):
            found[tool] = state[0], parsed
    if found:
        try:
            with templaterecord.update() as data:
                for tool, (version, parsed) in found.items():
                    move(data, tool, version, parsed)
        except OSError:
            pass
    check_files(repo, versions, programs, files or config_files(repo))
    return versions


def move(data, tool, version, parsed):
    """Take version as the recorded one of tool, together with the changes that it opens. With
    no record of the tool there is nothing to compare, so no change opens."""
    records = data.setdefault('templates', {})
    old = records.get(tool)
    if old and old.get('version') == version:  # another command was first
        return
    removed = (old or {}).get('removed') or {}
    if old:
        changes = data.get('changes') or {}
        opened = {slot(c): c for c in changes.values() if c['tool'] == tool}
        compare(opened, removed, tool, version, old['template'], parsed)
        kept = {ident: c for ident, c in changes.items() if c['tool'] != tool}
        for change in opened.values():
            ident = change_id(change)
            if ident not in (data.get('answers') or {}):
                kept[ident] = change
        data['changes'] = kept
    records[tool] = {'version': version, 'template': parsed, 'removed': removed}


def slot(change):
    return change['section'], change['key'], change['kind']


def squeezed(text):
    """text without its layout: a comment that is only wrapped anew did not change."""
    return ' '.join((text or '').split())


def change_id(change):
    """tool:section:key:kind:digest. The same change of a later detection gets the same id, so
    its answer stays."""
    told = change['new']['text' if change['kind'] == 'choice' else 'value']
    digest = hashlib.sha256(squeezed(told).encode('utf-8')).hexdigest()[:8]
    return ':'.join((change['tool'], change['section'], change['key'] or '', change['kind'],
                     digest))


def compare(opened, removed, tool, version, old, new):
    """Bring the open changes of tool ({slot: change}) and its removed list from the template old
    to the template new. An open change keeps what the user knew as its old side."""

    def put(section, key, kind, before, after):
        opened[(section, key, kind)] = {'tool': tool, 'section': section, 'key': key,
                                        'kind': kind, 'version': version, 'old': before,
                                        'new': after}

    def differs(section, key, kind, recorded, after, field):
        pending = opened.get((section, key, kind))
        before = pending['old'] if pending else recorded
        if squeezed(before[field]) == squeezed(after[field]):
            opened.pop((section, key, kind), None)  # it is again what it was
        else:
            put(section, key, kind, before, after)

    empty = {'text': '', 'keys': {}}
    for section in dict.fromkeys([*old, *new]):
        before, after = old.get(section, empty), new.get(section, empty)
        added = [key for key in after['keys'] if key not in before['keys']]
        if section in old and section in new:
            differs(section, None, 'choice', {'value': None, 'text': before['text']},
                    {'value': None, 'text': after['text']}, 'text')
        else:
            opened.pop((section, None, 'choice'), None)
        for key, was in before['keys'].items():
            if key in after['keys']:
                continue
            for kind in ('new', 'default', 'choice'):
                opened.pop((section, key, kind), None)
            removed.setdefault(section, {})[key] = {**was, 'version': version,
                                                    'candidates': added}
        for key, entry in after['keys'].items():
            if key not in before['keys']:
                (removed.get(section) or {}).pop(key, None)  # it came back
                put(section, key, 'new', {'value': None, 'text': ''}, entry)
            elif (section, key, 'new') in opened:  # the user did not see it yet
                put(section, key, 'new', opened[(section, key, 'new')]['old'], entry)
            else:
                differs(section, key, 'default', before['keys'][key], entry, 'value')
                differs(section, key, 'choice', before['keys'][key], entry, 'text')
        if not removed.get(section):
            removed.pop(section, None)


def file_id(tool, section, key, kind, path):
    """The id of a change that one user file causes: its answer is for that file only."""
    name = os.path.normcase(os.path.abspath(path))
    digest = hashlib.sha256(name.encode('utf-8', 'surrogateescape')).hexdigest()[:8]
    return ':'.join((tool, section, key, kind, digest))


def kind_of(ident):
    parts = ident.rsplit(':', 2)
    return parts[1] if len(parts) == 3 else None


def row(ident, tool, kind, slot_of_key, file, version, old, new, candidates=()):
    """One change for an output. No field holds a value of a user file."""
    section, key = slot_of_key
    return {'id': ident, 'tool': tool, 'kind': kind, 'section': section, 'key': key,
            'file': file, 'version': version, 'old_value': old['value'],
            'new_value': new['value'], 'old_text': old['text'], 'new_text': new['text'],
            'candidates': list(candidates)}


def user_lines(files):
    """{tool: {(section, key): [the user files that set it]}}."""
    found = {}
    for tool, paths in files.items():
        lines = found[tool] = {}
        for path in paths:
            for setting in configvalid.settings(tool, path):
                lines.setdefault(setting, []).append(str(path))
    return found


def template_rows(data, files, lines):
    """The template changes. A new key or another built-in value does not reach a user who sets
    the key in one of the files."""
    for ident, c in (data.get('changes') or {}).items():
        setting = c['section'], c['key']
        if c['kind'] == 'choice' or setting not in lines[c['tool']]:
            yield row(ident, c['tool'], c['kind'], setting, str(files[c['tool']][0]),
                      c['version'], c['old'], c['new'])


def removed_rows(data, lines):
    """One change for each user file that sets a removed key, but for a line that stays by the
    answer `keep`."""
    answers = data.get('answers') or {}
    for tool, record in (data.get('templates') or {}).items():
        for section, keys in (record.get('removed') or {}).items():
            for key, was in keys.items():
                for path in lines[tool].get((section, key), ()):
                    ident = file_id(tool, section, key, 'removed', path)
                    if answers.get(ident) != 'keep':
                        yield row(ident, tool, 'removed', (section, key), path, was['version'],
                                  was, NOTHING, was['candidates'])


def invalid_rows(data, repo, files, lines):
    """The values that the last check of repo proved not valid, and the response times that the
    driver cannot parse now. A change whose line is gone is not open."""
    checked = (data.get('repos') or {}).get(repo_key(repo)) or {}
    found = [(tool, entry.get('version'), bad) for tool, entry in checked.items()
             for bad in entry.get('invalid') or ()]
    version = autopilot_version()
    found += [('autopilot', version, bad)
              for bad in configvalid.response_times(files['autopilot'])]
    for tool, version, bad in found:
        section, key = setting = bad['section'], bad['key']
        if bad['file'] not in lines[tool].get(setting, ()):
            continue
        record = (data.get('templates') or {}).get(tool) or {}
        was = ((record.get('removed') or {}).get(section) or {}).get(key)
        now = ((record.get('template') or {}).get(section) or {}).get('keys', {}).get(key)
        yield row(file_id(tool, section, key, 'invalid', bad['file']), tool, 'invalid', setting,
                  bad['file'], version, was or NOTHING, now or NOTHING,
                  was['candidates'] if was else ())


def open_changes(repo=None, routed=True, files=None):
    """The open changes for the user files of repo, from the record and these files: it starts
    no process and writes nothing. With no router, the changes of agrouter are left out."""
    files = files or config_files(repo)
    data = templaterecord.read()
    lines = user_lines(files)
    invalid = list(invalid_rows(data, repo, files, lines))
    # a removed key whose value is also not valid is reported one time, as invalid
    taken = {(r['tool'], r['section'], r['key'], r['file']) for r in invalid}
    rows = list(template_rows(data, files, lines)) + invalid
    rows += [r for r in removed_rows(data, lines)
             if (r['tool'], r['section'], r['key'], r['file']) not in taken]
    return sorted((r for r in rows if routed or r['tool'] != 'agrouter'),
                  key=lambda r: (TOOLS.index(r['tool']), r['section'], r['key'] or '', r['kind'],
                                 r['file']))


def answer(wanted, files):
    """Remember each answer ({id: applied | keep}).

    `keep` closes a template change, or a removed setting for its file. A removed or invalid
    change is a state of a user file: `applied` closes nothing, and the change goes away when
    the file does not cause it any more. An invalid value cannot be kept. Returns None, or
    (error, ids) for the ids that this call cannot answer; then nothing is stored.
    """
    refused = [ident for ident, value in wanted.items()
               if value == 'keep' and kind_of(ident) == 'invalid']
    if refused:
        return 'answer_not_allowed', refused
    with templaterecord.update() as data:
        changes, answers = data.get('changes') or {}, data.get('answers') or {}
        removed = {file_id(tool, section, key, 'removed', path)
                   for tool, record in (data.get('templates') or {}).items()
                   for section, keys in (record.get('removed') or {}).items()
                   for key in keys for path in files[tool]}
        unknown = [ident for ident, value in wanted.items()
                   if ident not in changes and ident not in answers and ident not in removed
                   and not (value == 'applied' and kind_of(ident) in REQUIRED)]
        if unknown:
            return 'unknown_change', unknown
        for ident, value in wanted.items():
            changes.pop(ident, None)
            answers[ident] = value
        data['changes'], data['answers'] = changes, answers
    return None


def cmd_config_changes(args, repo, routed):
    wanted = {}
    for pair in args.answer or ():
        ident, sign, value = pair.rpartition('=')
        if not sign or value not in ANSWERS:
            die(f'use --answer <id>=applied or --answer <id>=keep, not {pair}')
        wanted[ident] = value
    files = config_files(repo)
    versions = detect(repo, routed, files)
    if wanted:
        try:
            failed = answer(wanted, files)
        except OSError as exc:
            die(f'cannot write {templaterecord.record_path()}: {exc}')
        if failed:
            emit({'ok': False, 'error': failed[0], 'ids': failed[1]})
            sys.exit(1)
    emit({'ok': True, 'versions': versions, 'answered': sorted(wanted),
          'changes': open_changes(repo, routed, files)})
