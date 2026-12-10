"""`flow recover`: the one action that continues each lost part of a flow after a kill.

It reads flow.json, the claims and leases, the sessions, the question queue and the open
journals, and changes nothing. The work of a flow has parts: the flow itself (triage, the epic,
the only story of a simple flow, the final pull request) and each story of an epic. A part gets
one item with one action, or nothing. The first that fits counts:

    finish-op   an operation that a kill stopped: the same command again
    watch       a live session that no worker watches
    resume      a lost or failed session (blocked: the user must do a step first, or stopped it)
    continue    the worker lives: it runs the command of the next stage
    new-worker  no worker lives: a new one starts with the brief

The next stage comes from what is done: a merged story, a published pull request or an accepted
draft never gives its own stage again.

After an account switch (switchreport.FlowSwitch) the chat gets one more item, for the sessions
that still must move: their parts get none. The chat also gets the items of a kill in the question
queue or in `flow wake`, and of a lost decision model (recoverchat). A decision model (a session
of kind decide) is no session of a part. And a worker that was silent since then gets `continue`
under its own label, in place of `watch` and `new-worker`: it can be alive or gone.

A complex flow that its conductor runs (`conductrec.owns`: `AP flow conduct`, live, lost or given
up by the watchdog) gets no item for its parts: the claim `driver` is no chat worker, and the
watchdog starts a lost conductor again. Only the items of the chat stay.

A part whose claim has a handoff (`flow handoff`) gets no `watch`, no `question wait` and, for a
CI wait, no `merge` while the driver waits. When it is due, the item goes to a new worker under
the same label, with the record in its brief, and counts no restart. A session that waits for the
reset of a long limit is `blocked`: only the user brings it back early.
"""
import collections
import os
import re
import shlex
from pathlib import Path

from . import (
    ciwait, common, conductlaunch, conductrec, decidelaunch, flowdone, guard, handoff, journal,
    recoverchat, switchreport, wakeplan)
from .common import one_line, read_json
from .flows import (
    claim_key, DONE, flow_questions, flow_sessions, lapsed_workers, lease_file, PENDING, ready_steps,
    require_flow, step_id, story_label)
from .flowwatch import worker_quiet
from .publish import RESULT_RE
from .recoverbrief import brief, is_draft, session_label
from .sessions import ENDED, REGISTER_WAIT_S, session_lost
from .uncommitted import resume_lost, RESUME_LOST
from .watch import lease_live

# the journaled operations, the first to finish first; the stage of each (None: of its session)
OPS = {'answer': None, 'resume': None, 'account-switch': None, 'design-start': 'plan',
       'design-worktree': 'plan', 'run-step': 'run', 'new-worktree': 'run', 'publish': 'publish',
       'merge': 'merge', 'wake': None}
CHAT_OPS = ('account-switch', 'wake')  # the chat finishes them (switch_item, wake_item)
STORY_OPS = ('design-worktree', 'run-step', 'publish', 'merge')  # the key is the story id
JOURNAL_RE = re.compile(f"({'|'.join(OPS)})(?:-(.+))?")  # <kind>[-<key>], a journal file name
ORCHESTRATOR = 'orchestrator'  # the chat itself: no worker runs the command
MAX_ROUNDS = 3  # the failed runs of one part before its worker asks the user

# what a part does next; no command: only the claim of the stage
Step = collections.namedtuple('Step', 'stage why command folder', defaults=(None, None))


def created(s):
    return s['meta'].get('created') or 0


def quote(text):
    return shlex.quote(str(text))


def last(items):
    return items[-1] if items else None


class Flow:
    """What the state folder holds about one flow."""

    def __init__(self, flow):
        self.flow, self.info = flow, require_flow(flow)
        self.steps = self.info.get('steps') or {}
        self.workers = self.info.get('workers') or {}
        self.lapsed = {w['worker'] for w in lapsed_workers(flow, self.info)}
        self.conducted = conducted(flow, self.info)  # why no chat worker starts, or None
        self.switch = switchreport.FlowSwitch(flow, self.info)
        self.questions = flow_questions(flow)
        self.sessions, self.decisions = [], []  # the decision models are no part of the work
        for entry in flow_sessions(flow):
            folder = common.state_root() / 'sessions' / entry['session']
            s = dict(entry, step=step_id(entry['step']), dir=folder,
                     meta=read_json(folder / 'session.json', {}) or {},
                     st=read_json(folder / 'state.json', {}) or {})
            if s['status'] == 'starting' and not s['st'].get('pid'):  # it registers soon
                s['alive'] = common.now() - created(s) < REGISTER_WAIT_S
            (self.decisions if decidelaunch.is_decide(s['meta']) else self.sessions).append(s)
        self.sessions.sort(key=lambda s: (created(s), s['session']))
        self.metas = {s['session']: s['meta'] for s in self.sessions}
        self.ops = [self.op(op) for op in journal.open_ops(common.flow_dir(flow) / 'ops')]
        for s in self.sessions:
            self.ops += [self.op(op, s) for op in journal.open_ops(s['dir'] / 'ops')]

    @staticmethod
    def op(record, s=None):
        """An open journal (of session s) with its kind, key, story and whether a live command
        works on it now. The file name counts: it is also there when the file is unreadable."""
        path = Path(record['path'])
        m = JOURNAL_RE.fullmatch(path.stem)
        kind, key = (m[1], m[2]) if m else (None, None)
        owner = common.lock_owner(path.with_suffix('.lock'))
        return {**record, 'kind': kind, 'key': key, 'of': s,
                'step': s['step'] if s else key if kind in STORY_OPS else None,
                'running': bool(owner) and not common.owner_gone(owner[1], owner[3])}

    def story_of(self, q):
        """The story of a question: of its session, else of the claim of its worker."""
        for s in self.sessions:
            if s['session'] == q.get('session'):
                return s['step']
        return step_id((self.workers.get(q.get('from')) or {}).get('step'))


class Part:
    """One story of the flow, or the flow itself (sid None)."""

    def __init__(self, data, sid=None):
        self.data, self.flow, self.info, self.sid = data, data.flow, data.info, sid
        self.step = data.steps.get(sid) or {}
        claims = sorted((w for w in data.workers.values() if w.get('state') == 'active'
                         and step_id(w.get('step')) == sid and not (
                             data.conducted and w.get('worker') == conductrec.LABEL)),
                        key=lambda w: w.get('claimed') or 0)
        self.lost = [w['worker'] for w in claims if w['worker'] in data.lapsed]
        self.claim = last(claims) or {}
        silent = [w for w in claims if data.switch.silent(w)]
        alive = last([w for w in claims if w['worker'] not in data.lapsed and w not in silent])
        self.silent = bool(silent) and not alive  # since an account switch: alive, or gone with it
        alive = alive or last(silent)
        # a session that ended before the story was queued again belongs to an older try
        self.again = max((h.get('t') or 0 for h in self.step.get('history') or ()
                          if h.get('to') == 'queued'), default=0)
        self.sessions = [s for s in data.sessions if s['step'] == sid
                         and (s['alive'] or created(s) >= self.again)]
        # the newest one carries on every older one (a resume makes a new session)
        self.session = last(self.sessions)
        self.questions = [q for q in data.questions if data.story_of(q) == sid]
        # of an operation that the chat finishes, only a damaged journal counts here
        self.ops = [op for op in data.ops if op['step'] == sid and op['kind'] != 'answer'
                    and (op['kind'] not in CHAT_OPS or op.get('error'))]
        self.role = (f'story {sid}' if sid is not None else 'simple' if self.kind == 'simple'
                     else 'final' if self.info.get('epic') else 'design')
        self.lives = bool(alive)
        self.worker = alive['worker'] if alive else self.new_label()
        self.handed = self.claim.get('handoff')  # its worker ended: the driver waits for it
        self.due = self.handed and handoff.due(self.flow, self.handed, data.metas)
        if self.handed:
            self.lives, self.silent, self.worker = False, False, self.claim['worker']
        if self.kind == PENDING:
            self.by_chat()

    kind = property(lambda self: self.info.get('kind'))
    state = property(lambda self: self.step.get('state') or 'queued')  # of a story

    def by_chat(self):
        """The chat does the work of this part itself."""
        self.worker = self.role = ORCHESTRATOR
        self.lives, self.silent, self.handed = True, False, None

    def new_label(self):
        """A label that no worker of the flow has: story-3, then story-3-r1, story-3-r2."""
        base = last(self.lost) or (f'story-{self.sid}' if self.sid is not None
                                   else f'{self.role}-1')
        base = label = re.sub(r'-r\d+$', '', base)
        n = 0
        while label in self.data.workers:
            n += 1
            label = f'{base}-r{n}'
        return label

    # --- the choice of the action

    def recover(self):
        """The item of this part. None: its work goes on. A text: it has no work now, and why
        (empty: nothing to say)."""
        if self.data.conducted:
            return self.data.conducted if self.sid is None else ''
        if any(op['running'] for op in self.ops):
            return None
        ops = [op for op in self.ops if not self.outdated(op)]
        switch = self.data.switch
        if any(s['session'] in switch.moves for s in self.sessions) \
                and not any(op.get('error') for op in ops):
            return None  # the item of the chat (switch_item) moves it
        if ops:
            order = list(OPS)
            return self.finish(min(ops, key=lambda op: order.index(op['kind'])
                                   if op['kind'] in order else -1))
        s = self.session
        if s and s['session'] in switch.blocked:
            return self.block(stage_of(s), switch.blocked[s['session']])
        if self.handed and not self.due:
            return self.while_driver_waits(s)
        if s and s['alive'] and not switch.why_stopped(s['session']):
            return None if self.watched(s) else self.item(
                'continue' if self.silent else 'watch', stage_of(s),
                self.due or f"session {s['session']} is live, but no worker watches it",
                f"AP next {s['session']} --worker {self.worker} --catch-up")
        ended = self.ended()
        if ended is not None:
            return ended
        # after a CI wait the result of the checks decides, not the end of the published run
        checked = bool(self.handed and self.handed.get('ci'))
        if s and s['status'] != 'done' and not self.published_end(s) \
                and not (checked and s['status'] in ENDED):
            return self.resume(s)
        todo = self.next_flow_step() if self.sid is None else self.next_story_step()
        if checked:
            todo = self.after_checks(todo)
        elif todo == '' and self.handed:  # the state names no next stage: the handoff does
            todo = Step(self.handed['stage'], self.due)
        if isinstance(todo, str):
            return todo
        if self.lives and self.busy():
            return None
        return self.item('continue' if self.lives else 'new-worker', *todo)

    def while_driver_waits(self, s):
        """The result for a handoff that is not due: no `watch` and no `question wait`. Only a
        session that nothing brings back by itself gets its item: one that an account switch
        could not start again, or one that is lost while the handoff waits for a question."""
        ended = self.ended()
        if ended is not None:
            return ended
        lost = s and self.handed.get('question') and session_lost(s['st'])
        return self.resume(s) if s and (lost or self.data.switch.why_stopped(s['session'])) \
            else None

    def after_checks(self, todo):
        """The next Step after a CI wait. The state can call the part finished (a published
        run), but the result of the checks still needs a worker. A run that ended with no `done`
        is published already, so the handoff says what is next. And a story merge is the next
        step only when that result allows it."""
        if isinstance(todo, str) or self.session and self.session['status'] != 'done':
            return Step(self.handed['stage'], self.due)
        if todo.stage == 'merge' and not ciwait.allows_merge(self.handed):
            return Step(self.handed['stage'], f'{self.due}: look at the request before any merge')
        return todo

    def outdated(self, op):
        """True when a newer session, which the operation did not start, carries on the work. A
        started run whose story is not marked running yet is never outdated."""
        s = self.session
        if op.get('error') or not s or created(s) <= (op.get('started') or 0):
            return False
        mark = (op.get('done') or {}).get('reserve') or {}
        mine = (op.get('data') or {}).get('session') or (mark.get('data') or {}).get('session')
        return s['session'] != mine and not (op['kind'] == 'run-step' and self.state == 'planning')

    def watched(self, s):
        """True when a worker watches the live session s, or did so a moment ago."""
        if lease_live(read_json(s['dir'] / 'worker.json', {}) or {}):
            return True
        return not (self.lost or self.silent or self.handed) \
            and worker_quiet(self.flow, s['dir'], s['st']) is None

    def busy(self):
        """True while the worker runs a command (question wait, publish ...)."""
        lease = read_json(lease_file(self.flow, self.worker), {}) or {}
        return bool(lease.get('holding')) and common.pid_alive(lease.get('pid'))

    def ended(self):
        """Why a story has no work for a worker, or None."""
        if self.sid is None or not handoff.step_ended(self.step):
            return None
        return '' if self.state == 'done' else f'{self.name()} is {self.state}'

    def published_end(self, s):
        """True for a failed or stopped run of a simple flow that is published already: the
        flow is finished (a run is published whatever its outcome)."""
        return self.kind == 'simple' and s['kind'] == 'run' and s['status'] in ENDED \
            and bool(publish_result(s))

    def resume(self, s):
        """The item of a session that ended before its work was done."""
        blocked = resume_lost(s['meta'], s['kind']) or self.user_first(s)
        if blocked:
            return self.block(stage_of(s), blocked)
        status = s['status']
        # a lost session whose folder changed: the runner would work on the wrong branch
        record = None if status in ENDED else guard.read(s['dir'])
        problem = record and guard.folder_problem(s['meta'], record)
        if problem:
            return self.block(stage_of(s), f'{RESUME_LOST}{problem}\nBring the branch of the '
                              'session back in its folder, then run AP flow recover again. If '
                              f"the change is wanted, run AP resume {s['session']}.")
        why = {'stopped': 'was stopped',  # and the answer of the user came after that
               'failed': f"failed: {one_line(s['st'].get('last_error'))[:200] or 'no error text'}"
               }.get(status, f'is lost (its supervisor is gone, status {status})')
        switched = status not in ENDED and self.data.switch.why_stopped(s['session'])
        why = switched or f"{session_label(s['meta'])} {s['session']} {why}"
        # each handoff starts a new worker, so no worker can count the recovery rounds
        failed = sum(x['status'] == 'failed' for x in self.sessions)
        if self.handed and status == 'failed' and failed >= MAX_ROUNDS:
            why += (f' · {failed} runs of this part failed: ask a recovery question before any '
                    'new start')
        return self.item('resume', stage_of(s), why, f"AP resume {s['session']}")

    def user_first(self, s):
        """Why a session that ended must not just resume, with the step of the user in the next
        line, or None. A stop is a choice of the user, and the idle wake-up brings the chat here
        with no word of the user; only a handed question or CI wait tells what comes after it. A
        long limit of a handed session waits for the user or for its reset."""
        sid, handed = s['session'], self.handed or {}
        label = session_label(s['meta'])
        if s['status'] == 'stopped' and not (handed.get('question') or handed.get('ci')):
            return (f'{label} {sid} was stopped\nStart no worker. Run AP resume {sid} only when '
                    'the user wants this work to go on.')
        reset = handed and wakeplan.long_limit(s['dir'], s['meta'], s['st'], common.now())
        if not reset:
            return None
        return (f'{label} {sid} hit a usage limit that resets at {wakeplan.local_iso(reset)}\n'
                'Start no worker. Ask the user first ("Long Limits" in references/limits.md). '
                'After the reset, run AP flow recover again.')

    def block(self, stage, text):
        """The item that waits for the user: the reason, then the step in the lines below it."""
        why, _, step = text.partition('\n')
        return self.item('blocked', stage, why, user_step=step)

    def finish(self, op):
        """The item of an operation that a kill stopped."""
        kind = op['kind']
        stage = OPS.get(kind) or (stage_of(op['of']) if op['of'] else self.info.get('stage'))
        if op.get('error') or kind is None:
            return self.block(stage, f"the journal {op['path']} cannot be read\nShow this file to "
                                     'the user. Do not remove or edit it without asking.')
        params, w = op.get('params') or {}, f'--worker {self.worker}'
        run = op['of'] or last([s for s in self.sessions if s['kind'] == 'run']) or {}
        run, folder = run.get('session') or self.step.get('session'), None
        if kind == 'resume':
            command = f"AP resume {params.get('session')}"
        elif kind == 'publish' and op['of']:  # a single run
            mode = '' if params.get('mode') == 'pr' else f" --mode {params.get('mode')}"
            command = f"AP publish {run}{mode} --base {quote(params.get('base'))} {w}"
        elif kind == 'publish':
            command = f'AP publish {run} --step {self.sid} {w}'
        elif kind == 'run-step':
            command, folder = self.run_command(params.get('plan')), self.step.get('worktree')
        elif kind == 'new-worktree':
            path = params.get('path')
            folder = params.get('repo')
            command = (f"{self.run_command(params.get('plan'))} --new-worktree --branch "
                       f"{quote(params.get('branch'))}" + (
                           f' --worktree-path {quote(path)}' if path else ''))
        elif kind == 'design-start':
            command, folder = self.start_command(params.get('design')), self.info.get('repo')
        else:
            command = f"AP design {kind.replace('design-', '')} {self.sid} --flow {self.flow} {w}"
        done = ', '.join(op.get('done') or {}) or 'no step'
        return self.item('finish-op', stage, f'a kill stopped {kind} (done: {done})', command,
                         folder)

    # --- the next stage

    def run_command(self, plan):
        step = f' --step {self.sid}' if self.sid is not None else ''
        return f'AP run --plan {quote(plan)} --flow {self.flow}{step}'

    def start_command(self, design):
        return f'AP design start {quote(design)} --flow {self.flow} --worker {self.worker}'

    def wait_for(self, stage, q):
        return Step(stage, f"{q['qid']} waits for the user",
                    f"AP question wait {q['qid']} --worker {self.worker}")

    def plan_file(self):
        """The plan file of the part: of its newest session that has one, or of its story."""
        for s in reversed(self.sessions):
            found = s['target'] if s['kind'] == 'run' or s['meta'].get('mode') == 'review' \
                else s['st'].get('plan_file')
            if found:
                return found
        if self.sid is None:
            return self.info.get('plan')  # the plan file that the flow started with
        return None if self.again else self.step.get('plan')

    def next_story_step(self):
        """The next Step of a story that has no live, lost or stopped session."""
        sid, step, flow, w = self.sid, self.step, self.flow, f'--worker {self.worker}'
        if self.state == 'queued' and sid not in ready_steps(self.info):
            return ''  # it waits for other stories or for a free slot
        merge = f'AP design merge {sid} --flow {flow} {w}'
        if self.state == 'blocked' and step.get('conflict_sha') == step.get('published_sha'):
            epic = (self.info.get('epic') or {}).get('branch')
            return Step('merge', f"the merge has conflicts in {', '.join(step['conflicts'][:5])}: "
                        'resolve them, run the tests, commit, then publish and merge again',
                        f'git merge {epic}', step.get('worktree'))
        if self.state in ('merging', 'blocked'):
            return Step('merge', 'the story is not merged yet', merge)
        s = self.session
        if s and s['kind'] == 'run':
            if step.get('pr') and (step.get('published_session'), step.get('published_status')) \
                    == (s['session'], 'done'):
                return Step('merge', f"the pull request {step['pr']} is open", merge)
            return Step('publish', f"the run {s['session']} is done",
                        f"AP publish {s['session']} --step {sid} {w}")
        folder = step.get('worktree')
        if self.state == 'queued' or not folder or not os.path.isdir(folder):
            return Step('plan', 'the story can start', f'AP design worktree {sid} --flow {flow} {w}')
        plan = self.plan_file()
        if plan:
            return Step('run', f'the plan {plan} is ready', self.run_command(plan), folder)
        return Step('plan', 'the story has no plan yet', f'AP plan --flow {flow} --step {sid}',
                    folder)

    def next_flow_step(self):
        """The next Step of the flow itself, or a text why there is none."""
        if self.kind == PENDING:
            return self.next_triage_step()
        if self.kind == 'simple':
            return self.next_simple_step()
        return self.next_epic_step() if self.info.get('epic') else self.next_design_step()

    def next_triage_step(self):
        q = last([q for q in self.questions if q.get('decision') == 'triage'])
        if q and q['state'] == 'open':
            return f"it waits for the answer of {q['qid']}: AP flow next shows it"
        if q and q['state'] == 'answered':
            answer = q['answer']['summary']
            kind = 'complex' if 'epic' in answer.lower() else 'simple'
            return Step('triage', f"{q['qid']} is answered: {answer}", f'AP flow kind --flow '
                        f'{self.flow} --kind {kind} --reason {quote(answer)}')
        return 'ask the triage question ("Start the Flow" in orchestrator.md)'

    def next_simple_step(self):
        """After a done session: plan, then explain, decide, run, publish and report."""
        s, flow, repo = self.session, self.flow, self.info.get('repo')
        if s and s['kind'] == 'run':
            result = publish_result(s)
            if result:
                return f'it is finished: {result}'
            return Step('publish', f"the run {s['session']} is done",
                        f"AP publish {s['session']} --worker {self.worker}")
        plan, claimed = self.plan_file(), self.claim.get('stage')
        if not plan and claimed in ('explain', 'decide', 'run'):
            plan = '<plan file>'  # no session and no flow record knows its path
        if not plan:
            return Step('plan', 'it has no plan yet',
                        f"AP plan --desc {quote(self.info.get('task'))} --flow {flow}", repo)
        q = last([q for q in self.questions if q.get('decision') == 'decide'
                  and (not s or (q.get('created') or 0) >= created(s))])
        if q and q['state'] == 'open':
            return self.wait_for('decide', q)
        answer = q['answer']['summary'] if q and q['state'] == 'answered' else None
        if answer and answer.lower().startswith('stop'):
            return f"it is finished: the user stopped it after the plan {plan}"
        if answer and answer.lower().startswith('revise'):
            return Step('plan', f"{q['qid']}: revise the plan {plan} ({answer}), then ask again")
        if answer or claimed == 'run':
            why = f"{q['qid']}: {answer}" if answer else f'the plan {plan} is ready'
            return Step('run', f'{why}; first run AP place --plan {quote(plan)} --flow {flow} and '
                        'add the run_args of the chosen place to the run command',
                        self.run_command(plan), repo)
        return Step('explain', f'the plan {plan} is ready: explain it, then ask the decide question',
                    f'AP place --plan {quote(plan)} --flow {flow}', repo)

    def next_design_step(self):
        """The epic: drafts, then the design review, then its start."""
        accepted = (self.info.get('accepted_design') or {}).get('path')
        if accepted:
            return Step('plan', f'the epic {accepted} is accepted', self.start_command(accepted),
                        self.info.get('repo'))
        end = f'run AP flow stop --flow {self.flow}, then report'
        q = last([q for q in self.questions if q['state'] in ('open', 'answered')
                  and (q.get('design_review') or is_draft(q))])
        if q and q['state'] == 'open':
            return self.wait_for('design-review' if q.get('design_review') else 'design', q)
        if q and q['state'] == 'answered' and q.get('design_review'):
            if q['answer']['choice'] == 2:
                return f'the user did not approve the epic: {end}'
            return Step('design-review', f"{q['qid']} approved no revision "
                        f"({q.get('accept_error')}): ask the design-review question again")
        if q and q['state'] == 'answered':
            action, answer = q['answer']['action'], q['answer']['summary']
            if action == 'reject':
                return f'the user rejected the epic draft: {end}'
            if action == 'accept':
                return Step('design-review', f"the draft {q.get('details_file') or q['qid']} is "
                            'accepted: write the epic, explain it, then ask the design-review '
                            'question')
            return Step('design', f"{q['qid']} wants a new draft ({answer})")
        if self.claim.get('stage') == 'design-review':
            return Step('design-review', 'the epic has no approval yet')
        return Step('design', 'the epic has no accepted draft yet')

    def next_epic_step(self):
        """The final pull request of the epic, when every story is merged."""
        epic, steps = self.info['epic'], self.data.steps
        if any(s.get('state') != 'done' for s in steps.values()):
            return ''
        merged = max((s.get('merged_at') or 0 for s in steps.values()), default=0)
        if epic.get('pr') and (epic.get('published_at') or 0) >= merged:
            return f"it is finished: every story is merged, the pull request is {epic['pr']}"
        return Step('report', 'every story is merged: open the final pull request',
                    f'AP design publish --flow {self.flow} --worker {self.worker}')

    # --- the item

    def name(self):
        return story_label(self.info, self.sid)

    def item(self, action, stage, why, command=None, folder=None, **more):
        """One action of this part, with the brief of the worker that does it."""
        claim = None
        if self.worker != ORCHESTRATOR and action != 'blocked':
            claim = f'AP flow claim --flow {self.flow} --worker {self.worker} --stage {stage}' + (
                f' --step {self.sid}' if self.sid is not None else '')
            if not command:
                command = claim
        restarts = max((self.info.get('restarts') or {}).get(claim_key(x, self.sid), 0)
                       for x in (stage, self.claim.get('stage')))
        item = {'action': action, 'step': self.sid, 'story': self.name(), 'stage': stage,
                'why': why, 'command': command, 'folder': folder,
                'session': self.session['session'] if self.session else None,
                'worker': self.worker, 'worker_lives': self.lives, 'worker_silent': self.silent,
                'replaces': [] if self.lives else self.lost,
                'restarts': 0 if self.lives or self.handed else restarts, **more}
        if self.handed:
            item.update(folder=folder or self.handed.get('folder'),
                        handoff=dict(self.handed, due=self.due))
        first = claim if claim != command and not (
            self.lives and self.claim.get('stage') == stage) else None
        item['brief'] = brief(self, item, first)
        return item


def conducted(flow, info):
    """Why no chat worker starts for a part of the flow: its conductor runs it. None when no
    conductor owns the flow."""
    if not conductrec.owns(flow, flowdone.flow_finished(info), info):
        return None
    rec = conductrec.read(flow) or {}
    if rec.get('refused'):
        log = common.flow_dir(flow) / conductlaunch.FOLDER / conductlaunch.LOG
        return (f"its conductor stopped ({rec['refused']}): read {log}, then run AP flow "
                f'conduct --flow {flow}')
    return ('its conductor runs it (AP flow conduct, claim driver): the watchdog starts a lost '
            'conductor again')


def stage_of(s):
    """The stage of a session."""
    return 'run' if s['kind'] == 'run' else 'plan'


def publish_result(s):
    """The last result that publish logged for the run session s, or None."""
    return last([d['text'] for d in common.read_jsonl(s['dir'] / 'decisions.jsonl')
                 if d.get('by') == 'autopilot' and RESULT_RE.match(d.get('text') or '')])


def plan(flow):
    """What continues the flow: {items, why, notes}; it reads the state and changes nothing.

    why says why there is no item. notes: the lost workers that have nothing left to do.
    """
    data = Flow(flow)
    info, state = data.info, data.info.get('state') or 'active'
    out = {'flow': flow, 'kind': info.get('kind'), 'stage': info.get('stage'), 'state': state,
           'items': [], 'notes': [], 'why': None}
    if state in ('stopped', DONE):
        return dict(out, why=f'it is {state}')
    parts = [Part(data)] + [Part(data, sid) for sid in data.steps]
    found = [(part, part.recover()) for part in parts]
    chat = Part(data)
    chat.by_chat()  # the items that the chat does itself
    items = recoverchat.items(data, chat) + [x for _, x in found if isinstance(x, dict)]
    if state == 'stopping':  # it starts nothing, but a runner that ends its task can still ask
        items = [i for i in items if i['action'] == 'watch']
        return dict(out, items=items, why=None if items else 'it is stopping')
    idle = [(part, x) for part, x in found if isinstance(x, str)]
    out.update(items=items, notes=[
        f'worker {w} has no work left: run AP flow release --flow {flow} --worker {w}'
        for part, _ in idle if part.silent or not part.lives
        for w in part.lost + ([part.worker] if part.handed else [])])
    if not items:
        out['why'] = '; '.join(text for _, text in idle if text) or \
            'no worker, session or operation is lost'
    return out
