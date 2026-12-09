"""The brief of the worker that does one item of `flow recover`: the same facts as a dict and as
one text. It only reads what `recover.Part` holds.

Layer: below `recover`.
"""
from .common import one_line
from .flows import abs_state_root
from .layout import SAFETY_RULES

# agents/story-worker.md of this plugin: a general worker whose prompt cache lasts 1 hour. Only
# the worker of a story starts as it, and only Claude Code has it.
STORY_AGENT = 'autopilot:story-worker'


DESIGN_LABELS = {'design': 'design session', 'design-review': 'design review session'}


def session_label(meta):
    """The name of a session in an item text: from its mode, so a lost design session says so.
    The command of the item stays `AP resume <id>`: the resume carries the old argv."""
    return DESIGN_LABELS.get((meta or {}).get('mode'), 'session')


def is_draft(q):
    """A draft of the epic (the drafts of a plan are prompts of its session)."""
    return q.get('kind') == 'draft' and not q.get('session')


def brief(part, item, first):
    """What the worker needs to go on: a dict, and the same as one text.

    first: the claim command that comes before the command of the item, or None.
    """
    drafts = [q for q in part.questions if is_draft(q)]
    draft = {'round': len(drafts), 'qid': drafts[-1]['qid'], 'state': drafts[-1]['state'],
             'answer': (drafts[-1].get('answer') or {}).get('summary')} if drafts else None
    done = {'plan': part.plan_file(), 'pr': part.step.get('pr'),
            'accepted_design': (part.info.get('accepted_design') or {}).get('path'),
            'merged': [k for k, s in part.data.steps.items() if s.get('state') == 'done']}
    out = {**{k: item[k] for k in ('worker', 'stage', 'step', 'story', 'session')},
           'flow': part.flow, 'role': part.role, 'task': part.info.get('task'), 'draft': draft,
           'open_questions': [q['qid'] for q in part.questions if q['state'] == 'open'],
           'done': done}
    agent = None
    if part.role.startswith('story '):
        out['agent_type'] = STORY_AGENT
        agent = f'{STORY_AGENT} (Claude Code; another host starts a general worker)'
    env = f'AUTOPILOT_STATE_DIR={part.info.get("state_root") or abs_state_root()}'
    where = [f"stage {item['stage']}", item['story'],
             f"session {item['session']}" if item['session'] else None]
    facts = [f"plan {done['plan']}" if done['plan'] else None,
             f"pull request {done['pr']}" if done['pr'] else None,
             f"accepted epic {done['accepted_design']}" if done['accepted_design'] else None,
             f"merged stories {', '.join(done['merged'])}" if done['merged'] else None]
    note = item.get('handoff') or {}  # what the worker before this one left to the driver
    branch = f"branch {note['branch']}" if note.get('branch') else None
    place = f"; in place of {', '.join(item['replaces'])}" if item['replaces'] else ''
    rows = [('worker', f'{part.worker} (role: {part.role}{place}); follow references/worker.md'),
            ('agent type', agent),
            ('flow', f"{part.flow}: {one_line(out['task'])}"), ('env', env),
            ('safety', ' '.join(SAFETY_RULES)),
            ('at', ' · '.join(x for x in where if x)),
            ('done', ' · '.join(x for x in facts if x)),
            ('draft', draft and f"round {draft['round']}, {draft['qid']}: {draft['state']}"
             + (f" ({draft['answer']})" if draft['answer'] else '')),
            ('open questions', ', '.join(out['open_questions'])),
            ('why', item['why']),
            ('handoff', ' · '.join(x for x in (note.get('due'), branch) if x)),
            ('next', note.get('next')), ('first', first), ('folder', item['folder']),
            ('run', item['command'])]
    out['text'] = '\n'.join(f'{name}: {value}' for name, value in rows if value)
    return out
