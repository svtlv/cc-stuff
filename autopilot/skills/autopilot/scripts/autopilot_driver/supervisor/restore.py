"""The state that a new supervisor takes over from a lost one.

A session is lost when its supervisor died before the session ended. The supervisor that starts
again for it continues with the restart counters, the queued stop, an open limit wait and the
open prompt. A session that ended (done, failed, stopped) gives nothing: its queued stop would
stop the new run at once, and its spent restart counter would fail it at once.
"""
import hashlib
from pathlib import Path

from ..common import log_decision, read_json
from ..flows import flow_questions, load_flow
from ..sessions import ENDED, session_lost
from .prompts import describe_prompt

# the keys of state.json that a new supervisor takes over
RESTORED_KEYS = ('restarts', 'attempt', 'skip_external', 'stop_after', 'review_rounds',
                 'review_revised', 'review_reviewer', 'task_log', 'steps', 'limit')
# what a new start in the folder of an ended session must not keep
ENDED_KEYS = ('stop_after', 'stopped_after', 'limit', 'restored_prompt')


def prompt_key(prompt):
    """What makes two prompts the same one: the kind, the text and the options.

    The text of a draft is the draft, and the text of the findings question of a plan review
    includes its findings: an answer to the old ones must not reach new ones.
    """
    key = {'kind': prompt.get('kind'), 'question': describe_prompt(prompt),
           'options': list(prompt.get('options') or prompt.get('actions') or [])}
    if prompt.get('draft_file'):
        try:
            key['draft'] = hashlib.sha1(Path(prompt['draft_file']).read_bytes()).hexdigest()
        except OSError:
            key['draft'] = None
    findings = (prompt.get('review') or {}).get('findings')
    if findings:
        key['findings'] = [[f.get('severity'), f.get('text')] for f in findings]
    return key


def bound_question(flow, session, prompt_id):
    """The id of the newest queue question for this prompt of the session, or None."""
    if load_flow(flow) is None:
        return None
    found = [q['qid'] for q in flow_questions(flow)
             if q.get('session') == session and q.get('prompt_id') == prompt_id]
    return found[-1] if found else None


class RestoreMixin:
    """Find the state of the lost supervisor, take it over, and say so once."""

    def prior_state(self):
        """(session id, state) of the lost supervisor that this one continues, or None.

        A supervisor that ran in this folder before is newer than the session it was resumed
        from (`restore_from`): when it is lost its state counts, when it ended nothing does.
        """
        if self.state.get('pid'):
            return (self.sdir.name, dict(self.state)) if session_lost(self.state) else None
        source = self.meta.get('restore_from')
        if not source:
            return None
        old = read_json(self.sdir.parent / source / 'state.json', {}) or {}
        return (Path(source).name, old) if session_lost(old) else None

    def drop_ended_state(self):
        """A session that ended starts again in its own folder: no stop and no wait of its past."""
        if self.state.get('status') in ENDED:
            for key in ENDED_KEYS:
                self.state.pop(key, None)

    def restore_state(self, session, prior):
        """Take the state over, in memory only: register() saves it with the new pid, so a kill
        loses nothing, and a supervisor that may not run the session writes nothing. The run
        logs it (report_restored)."""
        for key in RESTORED_KEYS:
            if prior.get(key) is not None:
                self.state[key] = prior[key]
        waiting = prior.get('waiting')
        prompt = prior.get('restored_prompt')  # not asked again yet when that one was lost too
        if waiting:
            prompt = {**prompt_key(waiting), 'prompt_id': waiting.get('id'),
                      'qid': bound_question(self.meta.get('flow'), session, waiting.get('id'))}
            if (waiting.get('review') or {}).get('step') == 'pick':
                # the new runner asks for this reviewer again: the same round, counted once
                self.state['review_rounds'] = max(0, self.state.get('review_rounds', 0) - 1)
        self.state['waiting'] = None
        if prompt:
            self.state['restored_prompt'] = prompt
        self.restored = session

    def report_restored(self):
        """One decision and one event for a restored state."""
        if not self.restored:
            return
        kept = []
        restarts = len(self.state.get('restarts') or [])
        if restarts:
            kept.append(f"{restarts} restart{'s' if restarts != 1 else ''}")
        rest = self.restored_wait()
        if rest:
            kept.append(f'the limit wait (next try in {max(1, round(rest / 60))} min)')
        if self.state.get('stop_after'):
            kept.append('the queued stop')
        if self.state.get('restored_prompt'):
            kept.append('the open question')
        log_decision(self.sdir, kind='recovery', by='autopilot',
                     text=f'restored state of {self.restored}',
                     reason='its supervisor was lost'
                            + (f"; kept: {', '.join(kept)}" if kept else ''))
        self.event('restored', session=self.restored, attempt=self.state['attempt'], kept=kept)

    def match_restored(self, prompt):
        """The first prompt of the new runner: the one that the lost session had open, or not."""
        old = self.state.pop('restored_prompt', None)
        if not old:
            return
        about = {'question': old.get('question'), 'qid': old.get('qid')}
        if {k: v for k, v in old.items() if k not in ('prompt_id', 'qid')} == prompt_key(prompt):
            self.event('prompt-restored', prompt_id=prompt['id'],
                       old_prompt_id=old.get('prompt_id'), **about)
        else:
            self.event('prompt-dropped', prompt_id=old.get('prompt_id'),
                       reason='the new runner asked another question', **about)
