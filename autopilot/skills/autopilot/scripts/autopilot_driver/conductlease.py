"""The claim and the leases of the conductor (Story 11, moved out of `conductor.py`).

One `Leases` object of the conductor process holds three things of its label (`driver`):

    the claim          flows.claim(flow, label, stage)     `flow status` shows the stage
    the claim lease    flows.worker_lease (a thread)       no lapsed claim while it lives
    the watch leases   worker.json of each watched session  `flow next` shows no lost worker

Note: the claim and its lease say that the conductor works on the flow; a watch lease says that
it follows one session. The story stages watch more than one session at a time (a set).

Rules:
- `watch(sid)` writes `worker.json` of the session with the own pid. `alone=True` first ends each
  other watch: the design session of a resume replaces the old one.
- `unwatch(sid)` and `end_all()` change a lease only when its `pid` is the own pid: a worker that
  took the session over keeps its lease.
- `watch_set(sids)` watches exactly these sessions: the story stages watch the newest plan or
  run session of each story.
- `hold(command)` holds the claim lease once; after `release()` it holds it again (the story
  stages claim again after `design start`).
- `release()` ends the claim and the claim lease; a second call changes nothing. `close()` ends
  the watch leases too.

Layer: it imports `common` and `flows`. Only `conductor` imports it.
"""
import contextlib
import os

from . import common, flows


def session_folder(sid):
    return common.state_root() / 'sessions' / str(sid)


class Leases:
    """The claim, the claim lease and the watch leases of one conductor process."""

    def __init__(self, flow, label):
        self.flow, self.label = flow, label
        self.claimed = None       # the stage of the claim that this process made
        self.watched = set()      # the sessions whose worker.json this process holds
        self.held = False         # the claim lease is held
        self.stack = contextlib.ExitStack()

    def hold(self, command):
        """Hold the claim lease of the label while the process runs (renewed by a thread); a
        second call changes nothing."""
        if not self.held:
            self.stack.enter_context(flows.worker_lease(self.flow, self.label, command))
            self.held = True

    def claim(self, stage):
        if self.claimed != stage:
            flows.claim(self.flow, self.label, stage)
            self.claimed = stage

    def release(self):
        """End the claim of the label and its lease; a second call changes nothing."""
        with contextlib.suppress(flows.FlowError):
            flows.release(self.flow, self.label)
        self.claimed = None
        self.stack.close()
        self.held = False

    def watch(self, sid, alone=False):
        """Hold `worker.json` of the session sid: a live watch lease of the label. alone: end
        each other watch first. False when the session has no folder."""
        if alone:
            for old in sorted(self.watched - {sid}):
                self.unwatch(old)
        if sid in self.watched:
            return True
        sdir = session_folder(sid)
        if not sdir.is_dir():
            return False
        with common.file_lock(sdir / 'worker.lock'):
            common.write_json(sdir / 'worker.json', {
                'pid': os.getpid(), 'owner': None, 'since': 0, 'started': common.now(),
                'worker': self.label})
        self.watched.add(sid)
        return True

    def unwatch(self, sid):
        """End the watch lease of the session sid when this process holds it."""
        self.watched.discard(sid)
        sdir = session_folder(sid)
        if not sdir.is_dir():  # file_lock would make the folder of a gone session
            return
        with contextlib.suppress(OSError, common.LockTimeout):
            with common.file_lock(sdir / 'worker.lock'):
                lease = common.read_json(sdir / 'worker.json', {}) or {}
                if lease.get('pid') == os.getpid():
                    common.write_json(sdir / 'worker.json', {
                        'pid': None, 'owner': None, 'ended': common.now(),
                        'worker': self.label})

    def watch_set(self, sids):
        """Watch exactly the sessions sids: end each other watch lease of this process first."""
        for old in sorted(self.watched - set(sids)):
            self.unwatch(old)
        for sid in sorted(sids):
            self.watch(sid)

    def end_all(self):
        """End each watch lease of this process."""
        for sid in sorted(self.watched):
            self.unwatch(sid)

    def close(self):
        """The end of the process: each watch lease, then the claim lease."""
        self.end_all()
        self.stack.close()
        self.held = False
