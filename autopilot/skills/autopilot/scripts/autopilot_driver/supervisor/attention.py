"""Wake the owner chat when nobody watches and the run needs it."""
import time

from .. import common
from ..common import (
    LINGER_S, now, read_json, WAKE_AFTER_S, WAKE_CHECK_S, WAKE_EVENTS, WAKE_EVERY_S)
from ..wake import notify, wake_argv, wake_mode
from ..watch import events_since, watch_status


def same_step(step):
    """A step id to compare: "6A" and "6a" are one step; None stays None."""
    return None if step is None else str(step).strip().lower()


class AttentionMixin:
    """Find out why the owner chat is needed, wake it, and linger after the end."""

    def needs_chat(self):
        """Why the owner chat is needed now, or None: unseen news, an open prompt, an unreported end."""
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
            notify('autopilot', f'{self.sdir.name}: {why}. Open the chat that runs it.')
        self.event('wake', how=how, why=why)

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
        if (self.meta.get('wake') or wake_mode()) == 'off':
            return
        self.state['lingering'] = True
        self.save()
        end = now() + LINGER_S
        while now() < end and self.needs_chat():
            self.check_wake()
            time.sleep(min(5, WAKE_CHECK_S))
