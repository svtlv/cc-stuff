"""Plan progress: task starts and ends, steps, heartbeats, stalls and commits."""
import os
import re
import time
from pathlib import Path

from .. import common, uncommitted
from ..common import HEARTBEAT_S, now, STALL_S
from ..events import DESIGN_MODES, model_how, model_label, steps_summary


def stop_label(index, count, title):
    """Where a queued stop fired: 'Task 2/5', or the plan's own title without a number."""
    return f'Task {index}/{count}' if index else title


class ProgressMixin:
    """Read the plan's checkboxes and the run's commits, and report each task once."""

    def plan_progress(self):
        target = self.state.get('plan_file') or (
            self.meta['target'] if self.meta['kind'] == 'run' else None)
        if not target:
            return None
        path = uncommitted.locate_plan(self.meta, target)
        if not path:
            return None
        self.plan_path = path
        done = total = 0
        current = None
        counts = {}  # title -> [done, total], in plan order
        items = {}   # title -> [(ticked, text)]
        text = path.read_text(encoding='utf-8', errors='replace')
        for task, ticked, box in uncommitted.plan_boxes(text):
            total += 1
            done += ticked
            if not ticked and current is None:
                current = task
            if task is not None:
                items.setdefault(task, []).append((ticked, box))
                c = counts.setdefault(task, [0, 0])
                c[0] += ticked
                c[1] += 1
        self.plan_tasks = [(t, d, n) for t, (d, n) in counts.items()]
        self.plan_items = items
        return {'done': done, 'total': total, 'current_task': current}

    def task_position(self, title):
        titles = [t for t, _, _ in self.plan_tasks]
        return (titles.index(title) + 1 if title in titles else None), len(titles)

    def announce_step(self, timed_out=False):
        """One event per step: task-start (task, model, steps) or phase-start (review, ...)."""
        step = self.step
        if not step or step.get('announced') or not (step['model'] or timed_out):
            return
        if not step['model'] and self.router_mark and self.use_logged_selection():
            return
        step['announced'] = True
        model = step['model']
        how = model_how(model, self.setup, step['phase'], step['section'], step.get('selected'))
        via = step.get('model_via')
        steps = self.state.setdefault('steps', [])
        steps.append({'t': time.strftime('%H:%M:%S'), 'section': step['section'],
                      'phase': step['phase'], 'model': model_label(model, how), 'how': how,
                      **({'via': via} if via else {})})
        self.state['steps'] = steps[-300:]
        if step['phase'] != 'implementing tasks':
            # a design session prints the plan headers: its line names the design (noun)
            design = {'noun': 'design'} if self.meta.get('mode') in DESIGN_MODES else {}
            self.event('phase-start', section=step['section'], phase=step['phase'], model=model,
                       how=how, **({'via': via} if via else {}), **design)
            return
        tasks = self.plan_progress() or {}
        self.state['tasks'] = tasks
        title = tasks.get('current_task')
        if not title and tasks.get('total') and tasks.get('done') == tasks.get('total'):
            # every box is ticked: the section only checks the plan, so it starts no task
            self.event('all-tasks-done', steps_done=tasks.get('done'), steps_total=tasks.get('total'))
            return
        index, count = self.task_position(title)
        log = self.state['task_log']
        entry = log.get(title) if title else None
        continued = bool(entry)
        if title and not entry:
            entry = log[title] = {'index': index, 'started': now(), 'models': [], 'iterations': 0}
        if entry is not None:
            entry['iterations'] += 1
            key = model_label(model)
            if key not in entry['models']:
                entry['models'].append(key)
        m = re.search(r'(\d+)\s*$', step['section'])
        todo = [t for ticked, t in getattr(self, 'plan_items', {}).get(title, []) if not ticked]
        about = steps_summary(todo)
        if entry is not None and about and not entry.get('about'):
            entry['about'] = about
        self.event('task-start', task=index, tasks=count, title=title, model=model, how=how,
                   about=about,
                   iteration=int(m.group(1)) if m else None, continued=continued,
                   steps_done=tasks.get('done'), steps_total=tasks.get('total'))

    def agent_activity_age(self):
        """Seconds since the agent CLI last wrote its transcript for this run, or None.

        Claude Code writes ~/.claude/projects/<cwd with non-alphanumerics as ->/<id>.jsonl on
        every message and tool call; Codex writes today's rollout files under
        ~/.codex/sessions/. Only files written after the current step started count.
        """
        if not self.step:
            return None
        t = now()
        if t - getattr(self, 'activity_checked', 0) < 30:
            return getattr(self, 'activity_age', None)
        self.activity_checked = t
        cwd = self.state.get('resumed_in') or self.meta['repo']
        dirs = [Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'projects'
                / re.sub(r'[^A-Za-z0-9]', '-', str(Path(cwd).resolve())),
                Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex') / 'sessions'
                / time.strftime('%Y/%m/%d')]
        newest = None
        for folder in dirs:
            try:
                for f in folder.glob('*.jsonl'):
                    m = f.stat().st_mtime
                    if m >= self.step['at'] - 5 and (newest is None or m > newest):
                        newest = m
            except OSError:
                continue
        self.activity_age = None if newest is None else max(0.0, t - newest)
        return self.activity_age

    def heartbeat(self, active):
        """One "still running" event when a step had no news for HEARTBEAT_S."""
        step = self.step
        if not step or not step.get('announced') or self.state.get('waiting') \
                or self.state.get('limit') or self.state.get('status') != 'running':
            return
        t = now()
        if t - max(step['at'], getattr(self, 'last_news', 0)) < HEARTBEAT_S:
            return
        title = (self.state.get('tasks') or {}).get('current_task') \
            if step['phase'] == 'implementing tasks' else None
        index, count = self.task_position(title)
        self.event('heartbeat', section=step['section'], phase=step['phase'], title=title,
                   task=index, tasks=count, minutes=round((t - step['at']) / 60),
                   output_min=round((t - self.last_output) / 60),
                   active_min=None if active is None else round(active / 60))

    def git_here(self, *argv):
        where = self.plan_path.parent if self.plan_path else Path(self.meta['repo'])
        return common.run_quiet(['git', *argv], cwd=where)

    def new_commits(self):
        """[(hash, subject)] committed since the last check, oldest first."""
        code, head = self.git_here('rev-parse', '--short', 'HEAD')
        if code != 0 or not head:
            return []
        where = str(self.plan_path.parent if self.plan_path else self.meta['repo'])
        if self.head is None or head == self.head or where != self.head_where:
            # first look, nothing new, or progress moved into a worktree: new baseline
            self.head, self.head_where = head, where
            return []
        code, out = self.git_here('log', '--reverse', '--format=%h%x09%s', f'{self.head}..HEAD')
        self.head = head
        return [tuple(l.split('\t', 1)) for l in out.splitlines() if '\t' in l] if code == 0 else []

    def track_progress(self):
        """Called every few seconds: record progress, report finished tasks and new commits."""
        self.state['tasks'] = self.plan_progress()
        finished = {t for t, d, n in self.plan_tasks if n and d == n}
        with self.state_lock:  # scan_line marks the same list from the reader thread
            if self.complete is None:
                self.complete = finished  # done before this session: not news
            for title in [t for t, _, _ in self.plan_tasks if t in finished - self.complete]:
                self.done_pending.append({'title': title, 'at': now(), 'waiting_posted': False,
                                          'section_seen': False})
            self.complete |= finished
            # The runner commits before it prints its next section header. A header seen before
            # the commits are read therefore ends the wait; one that arrives later waits a tick.
            moved_on = [p for p in self.done_pending if p['section_seen']]
        commits = self.new_commits()
        # the runner ticks a task's boxes, then commits it: the newest commits belong to
        # the newest finished tasks, anything older is a commit of its own (review fixes, ...)
        with self.state_lock:
            paired = min(len(commits), len(self.done_pending))
            pairs = list(zip(self.done_pending[:paired], commits[len(commits) - paired:]))
            del self.done_pending[:paired]
        for h, subject in commits[:len(commits) - paired]:
            self.event('commit', commit=h, subject=subject)
        for pending, commit in pairs:
            self.emit_done(pending, commit)
        self.end_waits(moved_on)
        self.flush_done()
        step = self.step
        if step and not step.get('announced') and now() - step['at'] > 20:
            self.announce_step(timed_out=True)
        # the runner prints little in a review: the agent's own transcript shows it works
        active = self.agent_activity_age()
        idle = now() - self.last_output
        if active is not None:
            idle = min(idle, active)
        self.heartbeat(active)
        if idle < 60:
            self.stalled = False
        elif not self.stalled and idle > STALL_S and not self.state.get('waiting') \
                and not self.state.get('limit'):
            self.stalled = True
            self.event('stalled', minutes=round(idle / 60), task=self.task_position(
                (self.state.get('tasks') or {}).get('current_task'))[0],
                title=(self.state.get('tasks') or {}).get('current_task'),
                section=self.state.get('section'))
        self.save()

    def flush_done(self):
        """Say once that a finished task's commit did not show up within a minute.

        The task stays pending: only its commit, or the runner moving on, ends the wait.
        """
        with self.state_lock:
            late = [p for p in self.done_pending
                    if not p['waiting_posted'] and now() - p['at'] > 60]
        for pending in late:
            self.emit_waiting(pending)

    def end_waits(self, ended=None, fire_stop=True):
        """Stop waiting for the commit of the pending tasks in `ended` (all when None).

        Each one that never got its waiting line gets it now. The task leaves `done_pending`,
        so a later commit (a review fix, say) is a plain commit line and never pairs with it.
        The runner's next section may fire a queued stop; the end of an attempt does not.
        """
        with self.state_lock:
            ids = None if ended is None else {id(p) for p in ended}
            gone = [p for p in self.done_pending if ids is None or id(p) in ids]
            taken = {id(p) for p in gone}
            self.done_pending[:] = [p for p in self.done_pending if id(p) not in taken]
        for pending in gone:
            self.emit_waiting(pending)
        if gone and fire_stop:
            index, count = self.task_position(gone[-1]['title'])
            self.safe_point(stop_label(index, count, gone[-1]['title']))

    def commit_changes(self, commit):
        """'3 files (+120 -8): a.go, b.go, c_test.go' for one commit, or None.

        The plan file is left out: the runner commits its ticked boxes with the code.
        """
        code, out = self.git_here('show', '--numstat', '--format=', commit)
        if code != 0:
            return None
        plan = self.plan_path.name if self.plan_path else None
        files, added, removed = [], 0, 0
        for line in out.splitlines():
            parts = line.split('\t')
            if len(parts) != 3 or (plan and Path(parts[2]).name == plan):
                continue
            files.append(parts[2])
            added += int(parts[0]) if parts[0].isdigit() else 0
            removed += int(parts[1]) if parts[1].isdigit() else 0
        if not files:
            return None
        shown = ', '.join(Path(f).name for f in files[:4]) + (f', +{len(files) - 4} more'
                                                             if len(files) > 4 else '')
        return f"{len(files)} file{'s' if len(files) != 1 else ''} (+{added} -{removed}): {shown}"

    def emit_done(self, pending, commit):
        """A finished task with its commit: the only place that marks a task done."""
        title = pending['title']
        index, count = self.task_position(title)
        entry = self.state['task_log'].setdefault(
            title, {'index': index, 'started': None, 'models': [], 'iterations': 0})
        entry['done'] = now()
        entry['commit'] = f'{commit[0]} {commit[1]}'
        minutes = round((entry['done'] - entry['started']) / 60) if entry.get('started') else None
        entry['minutes'] = minutes
        did = steps_summary([t for ticked, t in getattr(self, 'plan_items', {}).get(title, [])
                             if ticked])
        changes = self.commit_changes(commit[0])
        entry['did'], entry['changes'] = did, changes
        tasks = self.state.get('tasks') or {}
        self.event('task-done', task=index, tasks=count, title=title, minutes=minutes,
                   models=entry['models'], iterations=entry['iterations'],
                   commit=commit[0], subject=commit[1], did=did, changes=changes,
                   steps_done=tasks.get('done'), steps_total=tasks.get('total'))
        self.safe_point(stop_label(index, count, title))

    def emit_waiting(self, pending):
        """Say once that a task's boxes are ticked and its commit is still missing.

        This is not the end of the task: nothing goes into `task_log`, so the report counts a
        task as done only with its commit, and no stop fires.
        """
        if pending['waiting_posted']:
            return
        pending['waiting_posted'] = True
        title = pending['title']
        index, count = self.task_position(title)
        tasks = self.state.get('tasks') or {}
        self.event('task-waiting', task=index, tasks=count, title=title,
                   steps_done=tasks.get('done'), steps_total=tasks.get('total'))

    def report_stop(self, after=None):
        """The `stopped` event. It names ticked work that has no commit, so nobody skips it."""
        extra = {}
        if self.plan_progress() is not None and self.plan_path:
            work = uncommitted.uncommitted_work(self.plan_path)
            if work:
                extra = {'uncommitted': True, 'files': work['files'], 'tasks': work['tasks']}
        self.event('stopped', **({'after': after} if after else {}), **extra)
