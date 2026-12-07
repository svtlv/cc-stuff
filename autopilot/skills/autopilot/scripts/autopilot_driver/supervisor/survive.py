"""Survive a loss under a live run: the state records or the worktree of the session are removed.

About once a second the supervisor checks that session.json, output.log and the flow.json of its
flow are there, and that the folders it runs in are still there. Lost records come back from the
state mirror, else the supervisor writes its session records again from memory, and the runner
goes on. A lost worktree ends the run: no restart could keep its work.
"""
import contextlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from .. import common
from ..common import log_decision
from ..sessions import write_shims

LOSS_CHECK_S = 1.0


class SurviveMixin:
    """Notice a lost state folder or worktree, restore what can be restored, else stop."""

    def start_watch(self):
        """Remember what is there at the start of the run: only that can get lost."""
        repo = self.meta['repo']
        flow = self.meta.get('flow') or ''
        if common.FLOW_ID_RE.fullmatch(flow):
            record = common.state_root() / 'flows' / flow / 'flow.json'
            self.flow_file = record if record.is_file() else None
        if os.path.isdir(repo):
            self.git_dir = common.git_common_dir(repo)
        self.watch_checkout(repo)
        self.watching = True

    def watch_checkout(self, folder):
        """A checkout is also lost when only its .git goes: a process can make the folder again."""
        if os.path.exists(os.path.join(folder, '.git')):
            self.checkouts.add(str(folder))

    def worktree_gone(self):
        """The folder of the session or of the runner that is gone now, or None."""
        for folder in (self.meta['repo'], self.run_cwd):
            if folder and (not os.path.isdir(folder) or str(folder) in self.checkouts
                           and not os.path.exists(os.path.join(folder, '.git'))):
                return str(folder)
        return None

    def leave_worktree(self):
        """Work in the common Git folder, so this process holds no worktree folder (Windows
        cannot remove one that is the working folder of a process). The mirror and the state
        folder are found from there as from a checkout."""
        for folder in (self.git_dir, tempfile.gettempdir()):
            if folder:
                try:
                    os.chdir(folder)
                    return
                except OSError:
                    continue

    def records_lost(self):
        if self.flow_file and self.flow_file.is_file():
            self.flow_lost = False  # it came back: a new loss is news again
        flow_gone = self.flow_file and not self.flow_lost and not self.flow_file.is_file()
        return bool(flow_gone) or not (self.sdir / 'session.json').is_file() \
            or not (self.sdir / 'output.log').is_file()

    def check_loss(self, force=False, ended=False):
        """Handle a loss; True when the run cannot go on. ended: the runner finished its work,
        so its worktree is not needed any more."""
        if not self.watching or self.lost:
            return self.lost
        t = time.monotonic()
        if not force and t - self.loss_checked < LOSS_CHECK_S:
            return False
        self.loss_checked = t
        gone = None if ended else self.worktree_gone()
        if gone:
            self.leave_worktree()
        if self.records_lost():
            self.restore_records()
        if gone and not self.lost:
            self.give_up_worktree(gone)
        return self.lost

    def restore_records(self):
        """Put the records back and report it once. Only a state folder that cannot be written
        again stops the runner."""
        record = self.sdir / 'session.json'
        with self.state_lock:  # the output reader writes events: not in the middle of this
            try:
                if self.flow_file and not self.flow_file.is_file():
                    common.on_missing(self.flow_file.parent)  # brings its sessions too
                if not record.is_file():
                    common.on_missing(self.sdir)
                from_memory = not record.is_file()
                common.make_dirs(self.sdir / 'inbox')
                if from_memory:
                    common.write_json(record, self.meta)
                self.flow_lost = bool(self.flow_file and not self.flow_file.is_file())
                self.reopen_log()
                self.rewrite_events()
                self.rewrite_shims()
                if from_memory or self.flow_lost:
                    log_decision(self.sdir, kind='recovery', by='autopilot',
                                 text='kept the run going after a loss of the state folder'
                                      + ('; the flow record is lost' if self.flow_lost else ''),
                                 reason='the state mirror did not hold the lost records')
                self.event('state-restored', flow_lost=self.flow_lost,
                           source='memory' if from_memory or self.flow_lost else 'mirror')
            except OSError as exc:
                self.give_up_state(exc)

    def reopen_log(self):
        """Open output.log again: the old handle writes into a deleted file."""
        fresh = open(self.sdir / 'output.log', 'a', encoding='utf-8')
        with self.lock:  # the output reader writes the log under this lock
            old, self.log = self.log, fresh
        with contextlib.suppress(OSError):
            old.close()

    def rewrite_events(self):
        """events.jsonl is not mirrored: put the events that the state still holds back."""
        path = self.sdir / 'events.jsonl'
        logged = {e.get('seq', 0): e for e in common.read_jsonl(path)}
        if all(e['seq'] in logged for e in self.state['events']):
            return
        for ev in self.state['events']:
            logged.setdefault(ev['seq'], ev)
        common.atomic_write(path, ''.join(json.dumps(logged[seq], ensure_ascii=False) + '\n'
                                          for seq in sorted(logged)))

    def rewrite_shims(self):
        """The shims are outside the state folder: write them again only when they are gone."""
        if self.run_tmp is None:
            return
        suffix = '.cmd' if common.WINDOWS else ''
        bindir = self.run_tmp / 'bin'
        if not all((bindir / (name + suffix)).is_file() for name in ('fzf', 'autopilot-editor')):
            write_shims(self.sdir, bindir)

    def give_up_state(self, exc):
        """The state folder cannot be written again: stop the runner cleanly."""
        self.lost = self.unwritable = True
        error = f'the state folder of the session cannot be written again: {exc}'
        print(error, file=sys.stderr, flush=True)  # supervisor.log, when it is still there
        self.kill_child()
        self.state.update({'status': 'failed', 'waiting': None, 'last_error': error})
        with contextlib.suppress(OSError):
            log_decision(self.sdir, kind='recovery', by='autopilot',
                         text='stopped the runner', reason=error)
        with contextlib.suppress(OSError):
            self.event('failed', error=error, category='fatal',
                       reason='the state folder cannot be written')

    def give_up_worktree(self, folder):
        """Report the lost worktree at once, stop the runner and start no new attempt."""
        self.lost = True
        error = f'the worktree {folder} is gone'
        self.state.update({'status': 'failed', 'waiting': None, 'last_error': error})
        log_decision(self.sdir, kind='recovery', by='autopilot',
                     text='stopped the run and did not restart it: its worktree is gone',
                     reason=error)
        self.event('failed', error=error, category='fatal',
                   reason='the worktree of the run was removed')
        self.kill_child()
