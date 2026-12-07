"""The changes of the config templates since the record: the detection, the open changes and the
answers, and the command `config-changes`.

A change is `new` (a key that the record does not have), `default` (another built-in value) or
`choice` (other comment text of a key or a section). A key that left its template goes into the
removed list of the record and stays there until it comes back. The detection reads a tool
version from the cache and a template only when that version is not the recorded one.
"""
import hashlib
import shutil
import sys

from . import common, templaterecord, templates
from .common import die, emit, ROUTER, SCRIPT
from .findcli import find_cli
from .ini import cli_config_paths, router_config_paths
from .timing import autopilot_config_paths
from .updates import runner_version, tool_info, version_tag

TOOLS = ('ralphex', 'agrouter', 'autopilot')
ANSWERS = ('applied', 'keep')
CONFIG_PATHS = {'ralphex': cli_config_paths, 'agrouter': router_config_paths,
                'autopilot': autopilot_config_paths}
MANIFEST = SCRIPT.parents[3] / '.claude-plugin/plugin.json'  # it names the autopilot version


def installed(tool):
    """(version, reader of the template) of tool, or None when the driver cannot tell."""
    if tool == 'autopilot':
        version = common.read_json(MANIFEST, {}).get('version')
        return (version, templates.autopilot_template) if version else None
    program = find_cli() if tool == 'ralphex' else shutil.which(ROUTER)
    line = tool_info(program)['version'] if program else None
    if runner_version(line) is None:
        return None
    read = templates.read_runner_template if tool == 'ralphex' else templates.read_router_template
    return version_tag(line), lambda: read(program)


def detect():
    """Bring the record up to the installed versions; {tool: version, or None}.

    A template that cannot be read changes nothing, and so does a record that cannot be
    written: a later command tries again.
    """
    known = templaterecord.read().get('templates') or {}
    versions, found = {}, {}
    for tool in TOOLS:
        state = installed(tool)
        versions[tool] = state[0] if state else None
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


def open_changes():
    """The open changes for an output. No field holds a value of a user file."""
    changes = templaterecord.read().get('changes') or {}
    files = {tool: str(CONFIG_PATHS[tool](None)[0]) for tool in TOOLS}
    rows = [{'id': ident, 'tool': c['tool'], 'kind': c['kind'], 'section': c['section'],
             'key': c['key'], 'file': files[c['tool']], 'version': c['version'],
             'old_value': c['old']['value'], 'new_value': c['new']['value'],
             'old_text': c['old']['text'], 'new_text': c['new']['text']}
            for ident, c in changes.items()]
    return sorted(rows, key=lambda r: (TOOLS.index(r['tool']), r['section'], r['key'] or '',
                                       r['kind']))


def answer(wanted):
    """Remember each answer ({id: applied | keep}) and close its change.

    The ids that are neither open nor answered come back; then nothing is stored.
    """
    with templaterecord.update() as data:
        changes, answers = data.get('changes') or {}, data.get('answers') or {}
        unknown = [ident for ident in wanted if ident not in changes and ident not in answers]
        if unknown:
            return unknown
        for ident, value in wanted.items():
            changes.pop(ident, None)
            answers[ident] = value
        data['changes'], data['answers'] = changes, answers
    return []


def cmd_config_changes(args):
    wanted = {}
    for pair in args.answer or ():
        ident, sign, value = pair.rpartition('=')
        if not sign or value not in ANSWERS:
            die(f'use --answer <id>=applied or --answer <id>=keep, not {pair}')
        wanted[ident] = value
    versions = detect()
    if wanted:
        try:
            unknown = answer(wanted)
        except OSError as exc:
            die(f'cannot write {templaterecord.record_path()}: {exc}')
        if unknown:
            emit({'ok': False, 'error': 'unknown_change', 'ids': unknown})
            sys.exit(1)
    emit({'ok': True, 'versions': versions, 'answered': sorted(wanted),
          'changes': open_changes()})
