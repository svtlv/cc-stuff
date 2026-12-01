"""Plan progress: task starts and ends, steps, heartbeats, stalls and commits."""
import os
import re
import time
from pathlib import Path

from .. import common
from ..common import HEARTBEAT_S, now, STALL_S
from ..events import model_how, model_label, steps_summary


class ProgressMixin:
    """Read the plan's checkboxes and the run's commits, and report each task once."""

    def plan_progress(self):
        target = self.state.get('plan_file') or (
            self.meta['target'] if self.meta['kind'] == 'run' else None)
        if not target:
            return None
        repo = Path(self.meta['repo'])
        rel = Path(target)
        if rel.is_absolute():
            try:
                rel = rel.resolve().relative_to(repo.resolve())
            except ValueError:
                rel = None
        # a worktree run ticks the copy inside its worktree, not the source checkout's plan
        candidates = [repo / target]
        if rel is not None and self.meta['kind'] == 'run':
            candidates = [repo / '.ralphex' / 'worktrees' / self.run_branch() / rel] + candidates
        path = next((c for c in candidates if c.exists()), None)
        if not path:
            return None
        self.plan_path = path
        done = total = 0
        current = None
        task = None
        counts = {}  # title -> [done, total], in plan order
        items = {}   # title -> [(ticked, text)]
        for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
            hm = re.match(r'^###\s+(.*)', line)
            if hm:
                task = hm.group(1).strip()
            cm = re.match(r'^\s*- \[([ xX])\]\s*(.*)', line)
            if cm:
                total += 1
                items.setdefault(task, []).append((cm.group(1) != ' ', cm.group(2).strip()))
                c = counts.setdefault(task, [0, 0])
                c[1] += 1
                if cm.group(1) != ' ':
                    done += 1
                    c[0] += 1
                elif current is None:
                    current = task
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
            self.event('phase-start', section=step['section'], phase=step['phase'], model=model,
                       how=how, **({'via': via} if via else {}))
            return
        tasks = self.plan_progress() or {}
        self.state['tasks'] = tasks
        title = tasks.get('current_task')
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
        if self.complete is None:
            self.complete = finished  # done before this session: not news
        for title in [t for t, _, _ in self.plan_tasks if t in finished - self.complete]:
            self.done_pending.append({'title': title, 'at': now()})
        self.complete |= finished
        commits = self.new_commits()
        # the runner ticks a task's boxes, then commits it: the newest commits belong to
        # the newest finished tasks, anything older is a commit of its own (review fixes, ...)
        paired = min(len(commits), len(self.done_pending))
        for h, subject in commits[:len(commits) - paired]:
            self.event('commit', commit=h, subject=subject)
        for pending, commit in zip(self.done_pending[:paired], commits[len(commits) - paired:]):
            self.emit_done(pending, commit)
        del self.done_pending[:paired]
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

    def flush_done(self, force=False):
        """Report finished tasks whose commit did not show up within a minute."""
        while self.done_pending and (force or now() - self.done_pending[0]['at'] > 60):
            self.emit_done(self.done_pending.pop(0), None)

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
        title = pending['title']
        index, count = self.task_position(title)
        entry = self.state['task_log'].setdefault(
            title, {'index': index, 'started': None, 'models': [], 'iterations': 0})
        entry['done'] = now()
        if commit:
            entry['commit'] = f'{commit[0]} {commit[1]}'
        minutes = round((entry['done'] - entry['started']) / 60) if entry.get('started') else None
        entry['minutes'] = minutes
        did = steps_summary([t for ticked, t in getattr(self, 'plan_items', {}).get(title, [])
                             if ticked])
        changes = self.commit_changes(commit[0]) if commit else None
        entry['did'], entry['changes'] = did, changes
        tasks = self.state.get('tasks') or {}
        self.event('task-done', task=index, tasks=count, title=title, minutes=minutes,
                   models=entry['models'], iterations=entry['iterations'],
                   commit=commit[0] if commit else None, subject=commit[1] if commit else None,
                   did=did, changes=changes,
                   steps_done=tasks.get('done'), steps_total=tasks.get('total'))
        self.safe_point(f'Task {index}/{count}' if index else title)
