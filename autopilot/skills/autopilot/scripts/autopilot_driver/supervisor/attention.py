"""Wake the owner chat when nobody watches and the run needs it."""
import time

from .. import common, grouped, wakeplan
from ..common import (
    LINGER_S, now, read_json, WAKE_AFTER_S, WAKE_CHECK_S, WAKE_EVENTS, WAKE_EVERY_S, write_json)
from ..wake import deliver, wake_mode
from ..watch import events_since, watch_status
from ..flows import DONE, load_flow


def same_step(step):
    """A step id to compare: "6A" and "6a" are one step; None stays None."""
    return None if step is None else str(step).strip().lower()


class AttentionMixin:
    """Find out why the owner chat is needed, wake it, and linger after the end."""

    def needs_chat(self):
        """Why the owner chat is needed now, or None: unseen news, an open prompt, an unreported end.

        For a session of a flow with flow.json, only the flow watcher lease (`flow next`) counts
        as a watching chat (watch_status); a worker lease does not. Its routine events wake no
        chat: `flow next` holds them (grouped). A done flow needs no chat.
        """
        if (load_flow(self.meta.get('flow')) or {}).get('state') == DONE:
            return None
        w = watch_status(self.sdir)
        if w['watched'] or w['reported'] or self.superseded_in_flow():
            return None
        if self.state.get('waiting'):
            return 'a question is waiting'
        if self.state.get('status') in ('done', 'failed', 'stopped'):
            return f"the run ended ({self.state['status']})"
        important = [e for e in events_since(self.sdir, self.state, w['seen'])
                     if e['kind'] in WAKE_EVENTS
                     and not (w['flow_watch'] and grouped.routine(e))]
        return f'{len(important)} update(s) not seen' if important else None

    def check_wake(self):
        """Wake the owner chat when nobody watches and something needs it.

        After its own usage limit, or when its turn ended without a watcher, nothing else wakes
        an idle chat in most hosts. The supervisor is always alive, so it sends one line to the
        owner chat (wake.deliver: typed into its terminal tab, where any agent CLI reads it as a
        user message, else `orca agent send`, else a desktop notification). Repeats every
        WAKE_EVERY_S until watched. A pending wake-up of the flow holds the line back
        (left_to_wake_up).
        """
        t = now()
        if t - getattr(self, 'wake_checked', 0) < WAKE_CHECK_S:
            return
        self.wake_checked = t
        mode = self.meta.get('wake') or wake_mode()
        if mode == 'off':
            return
        why = self.needs_chat()
        if not why:
            self.unwatched_since = None
            return
        self.unwatched_since = getattr(self, 'unwatched_since', None) or t
        if t - self.unwatched_since < WAKE_AFTER_S or t - getattr(self, 'woke_at', 0) < WAKE_EVERY_S:
            return
        meta = read_json(self.sdir / 'session.json', {}) or self.meta
        flow = meta.get('flow')
        info = load_flow(flow) if flow else None
        if info is not None and self.left_to_wake_up(flow, t):
            return
        self.woke_at = t
        if info is not None:
            # the chat watches the whole flow with flow next: one wake line for all its sessions,
            # typed into the tab of the flow's chat (a replacement chat updates it)
            mark = common.flow_dir(flow) / 'woke.json'
            if t - ((read_json(mark, {}) or {}).get('t') or 0) < WAKE_EVERY_S:
                return
            write_json(mark, {'t': t, 'session': self.sdir.name})
            record = info
            text = (f'autopilot: reattach to flow {flow} ({why} in run {self.sdir.name}): run '
                    f'flow next --flow {flow}, then post the missed updates')
        else:
            record = meta
            text = (f'autopilot: reattach to run {self.sdir.name} ({why}): run watch-status and '
                    'next --catch-up, then post the missed updates')
        who = f'flow {flow}' if info is not None else self.sdir.name
        how, error = deliver(record if mode == 'type' else {}, text,
                             f'{who}: {why}. Open the chat that runs it.')
        if error:
            self.state['wake_error'] = error
        self.event('wake', how=how, why=why, **({'flow': flow} if info is not None else {}))

    def left_to_wake_up(self, flow, t):
        """True when the wake-up of the flow, and not this supervisor, brings the next line.

        Before its time only a real event of the run is worth a line: the chat can be on its
        usage limit until then. From that time until a chat takes it, only the watchdog sends
        the line. A waiting question, also the login question, always gets one.
        """
        record = wakeplan.read(flow)
        if self.state.get('waiting') or self.state.get('login') or not wakeplan.pending(record):
            return False
        if t >= record['at']:
            return True
        if self.state.get('status') in ('done', 'failed', 'stopped'):
            return False
        seen = watch_status(self.sdir)['seen']
        return not any(e['kind'] in wakeplan.REAL_EVENTS
                       for e in events_since(self.sdir, self.state, seen))

    def superseded_in_flow(self):
        """A later session of the same flow and step (a resume, a recovery restart) carries on.

        The steps of a design run in parallel in one flow: a session of another step never
        counts. Sessions without a step compare only with other sessions without a step.
        """
        flow, root = self.meta.get('flow'), self.sdir.parent
        if not flow:
            return False
        step = same_step(self.meta.get('step'))
        for d in root.iterdir():
            if not d.is_dir() or d.name <= self.sdir.name:
                continue
            meta = read_json(d / 'session.json', {}) or {}
            if meta.get('flow') == flow and same_step(meta.get('step')) == step:
                return True
        return False

    def linger(self):
        """After the end, keep waking the owner chat until it has seen the end (bounded)."""
        if self.unwritable or (self.meta.get('wake') or wake_mode()) == 'off':
            return  # a state folder that cannot be written holds no lingering supervisor
        self.state['lingering'] = True
        self.save()
        end = now() + LINGER_S
        while now() < end and self.needs_chat():
            self.check_wake()
            time.sleep(min(5, WAKE_CHECK_S))
