"""Wake the owner chat when nobody watches and the run needs it."""
import time

from .. import common
from ..common import (
    LINGER_S, now, read_json, WAKE_AFTER_S, WAKE_CHECK_S, WAKE_EVENTS, WAKE_EVERY_S, write_json)
from ..wake import notify, wake_argv, wake_mode
from ..watch import events_since, watch_status
from ..flows import load_flow


def same_step(step):
    """A step id to compare: "6A" and "6a" are one step; None stays None."""
    return None if step is None else str(step).strip().lower()


class AttentionMixin:
    """Find out why the owner chat is needed, wake it, and linger after the end."""

    def needs_chat(self):
        """Why the owner chat is needed now, or None: unseen news, an open prompt, an unreported end.

        For a session of a flow with flow.json, only the flow watcher lease (`flow next`) counts
        as a watching chat (watch_status); a worker lease does not.
        """
        w = watch_status(self.sdir)
        if w['watched'] or w['reported'] or self.superseded_in_flow():
            return None
        if self.state.get('waiting'):
            return 'a question is waiting'
        if self.state.get('status') in ('done', 'failed', 'stopped'):
            return f"the run ended ({self.state['status']})"
        important = [e for e in events_since(self.sdir, self.state, w['seen'])
                     if e['kind'] in WAKE_EVENTS]
        return f'{len(important)} update(s) not seen' if important else None

    def check_wake(self):
        """Wake the owner chat when nobody watches and something needs it.

        After its own usage limit, or when its turn ended without a watcher, nothing else wakes
        an idle chat in most hosts. The supervisor is always alive, so it types one line into the
        owner's terminal tab (any agent CLI reads it as a user message), or shows a desktop
        notification when the tab cannot be typed into. Repeats every WAKE_EVERY_S until watched.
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
        self.woke_at = t
        meta = read_json(self.sdir / 'session.json', {}) or self.meta
        flow = meta.get('flow')
        info = load_flow(flow) if flow else None
        if info is not None:
            # the chat watches the whole flow with flow next: one wake line for all its sessions,
            # typed into the tab of the flow's chat (a replacement chat updates it)
            mark = common.flow_dir(flow) / 'woke.json'
            if t - ((read_json(mark, {}) or {}).get('t') or 0) < WAKE_EVERY_S:
                return
            write_json(mark, {'t': t, 'session': self.sdir.name})
            tab = info.get('tab') if mode == 'type' else None
            text = (f'autopilot: reattach to flow {flow} ({why} in run {self.sdir.name}): run '
                    f'flow next --flow {flow}, then post the missed updates')
        else:
            tab = meta.get('tab') if mode == 'type' else None
            text = (f'autopilot: reattach to run {self.sdir.name} ({why}): run watch-status and '
                    'next --catch-up, then post the missed updates')
        how = 'notification'
        if tab:
            code, out = common.run_quiet(wake_argv(tab, text), timeout=20)
            how = f"typed into the {tab['kind']} tab" if code == 0 else 'notification'
            if code != 0:
                self.state['wake_error'] = out[-200:]
        if how == 'notification':
            notify('autopilot', f"{f'flow {flow}' if info is not None else self.sdir.name}: "
                                f'{why}. Open the chat that runs it.')
        self.event('wake', how=how, why=why, **({'flow': flow} if info is not None else {}))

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
