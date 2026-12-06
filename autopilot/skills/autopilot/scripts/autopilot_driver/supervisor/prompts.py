"""Prompts of the runner: detect them, take answers from the inbox, deliver, run deadlines."""
import argparse
import re
from pathlib import Path

from ..patterns import (
    REVIEW_APPLY_Q, REVIEW_EXTERNAL, REVIEW_NONE, REVIEW_PICK_Q, REVIEW_SAME)
from ..common import clean_line, DRAFT_OPTIONS, log_decision, now, OTHER, read_json
from ..ini import cli_config_paths, merged
from ..timing import load_policy
from ..capabilities import plan_review_pick
from ..watch import answer_pending
from ..answers import build_answer
from ..qshow import prompt_form


def describe_prompt(w):
    return w.get('question') or w.get('prompt') or w.get('kind')


def fallback_answer(w):
    """Safe default when nobody answered and no recommendation was registered."""
    kind = w['kind']
    default = (w.get('review') or {}).get('default')
    if default:
        send, summary = build_answer(w, argparse.Namespace(
            text=default['answer'], choice=None, text_file=None))
        return send, summary, f"took the default: {default['reason']}"
    if kind in ('question', 'choice') and w.get('options'):
        first = w['options'][0]
        send = first + '\n' if kind == 'question' else '1\n'
        return send, first, 'no reply and no recommendation: took the first option'
    if kind == 'draft':
        return '1\n', 'accept', 'no reply: accepted the draft as written'
    if kind == 'yesno':
        return 'n\n', 'no', 'no reply: answered no (the safe default)'
    return None


class PromptMixin:
    """The open prompt: detect it, set its deadline, take answers and deliver them."""

    def send(self, text):
        try:
            self.proc.stdin.write(text.encode('utf-8'))
            self.proc.stdin.flush()
        except (OSError, ValueError):
            pass
        with self.lock:
            self.consumed = len(self.buf)

    def detect_prompt(self):
        with self.lock:
            if len(self.buf) <= self.consumed:
                return None
            buf, idle = self.buf, now() - self.last_output
        tail = buf[buf.rfind('\n') + 1:]
        lines = buf.splitlines()
        if tail.endswith('Enter your answer: '):
            qfile, ofile = self.sdir / 'fzf-question.txt', self.sdir / 'fzf-options.txt'
            if qfile.exists() and qfile.stat().st_mtime >= self.state.get('answered_at', 0):
                opts = [o for o in ofile.read_text(encoding='utf-8').splitlines()
                        if o.strip() and o != OTHER]
                q = qfile.read_text(encoding='utf-8').strip()
                return {'kind': 'question', 'question': q.rstrip(': ').strip(),
                        'options': opts, 'free_text': True}
            return {'kind': 'text', 'prompt': 'Enter your answer'}
        m = re.search(r'Enter number \(1-(\d+)\): $', tail)
        if m:
            n = int(m.group(1))
            opts, question = [], ''
            for line in reversed(lines[:-1]):
                om = re.match(r'^\s+(\d+)\) (.*)$', line)
                if om and len(opts) < n:
                    opts.insert(0, om.group(2))
                    continue
                if line.strip():
                    question = clean_line(line)
                    break
            if opts == DRAFT_OPTIONS:
                draft = self.extract_draft(buf)
                return {'kind': 'draft', 'question': question,
                        'actions': ['accept', 'revise', 'edited', 'reject'],
                        'draft_file': str(draft) if draft else None,
                        'edited_file': str(self.sdir / 'draft-edited.md')}
            return {'kind': 'choice', 'question': question, 'options': opts,
                    'free_text': OTHER in opts}
        if tail.endswith('[y/N]: '):
            return {'kind': 'yesno', 'question': tail[:-7].strip()}
        if tail.endswith('Enter revision feedback: '):
            return {'kind': 'text', 'prompt': 'revision feedback'}
        if tail.strip() and idle > 5 and re.search(r'[:?]\s*$', tail):
            return {'kind': 'text', 'prompt': tail.strip()}
        return None

    def extract_draft(self, buf):
        start = buf.rfind('━━━ Plan Draft ━━━')
        if start < 0:
            return None
        body = buf[start:].split('\n', 1)[1] if '\n' in buf[start:] else ''
        end = body.find('\n━━━━')
        draft = (body[:end] if end >= 0 else body).strip('\n') + '\n'
        path = self.sdir / 'draft.md'
        if start != self.last_draft:
            # a newly printed draft: write both copies once; later polls keep the user's edits
            path.write_text(draft, encoding='utf-8')
            (self.sdir / 'draft-edited.md').write_text(draft, encoding='utf-8')
            self.last_draft = start
        return path

    def handle_prompt(self, prompt):
        if (prompt['kind'] == 'yesno' and self.meta['kind'] == 'plan'
                and 'Continue with plan implementation' in prompt['question']):
            self.send('n\n')
            log_decision(self.sdir, kind='answer', by='autopilot', prompt='yesno',
                         question=prompt['question'], answer='no',
                         reason='planning never starts implementation by itself')
            self.event('auto-answer', question=prompt['question'], answer='no')
            return
        current = dict(self.state.get('waiting') or {})
        for field in ('id', 'asked_at', 'deadline', 'remind_at', 'reminded', 'policy_key',
                      'review', 'queue'):
            current.pop(field, None)
        if current != prompt:
            prompt['id'] = self.state['seq'] + 1
            prompt['asked_at'] = now()
            key = prompt['kind'] if self.meta['kind'] == 'plan' or prompt['kind'] == 'text' \
                else 'runtime'
            review = self.review_prompt(prompt)
            if review:
                prompt['review'] = review
                key = 'review_pick' if review['step'] == 'pick' else 'review_apply'
            rule = (self.meta.get('policy') or load_policy()).get(key) or {}
            prompt['policy_key'] = key
            if self.meta.get('queue_prompts'):
                # a flow worker sends the prompt to the question queue, whose head timer
                # decides: the prompt has no deadline and no reminder of its own
                prompt['queue'] = True
                self.set_deadline(prompt, None)
            else:
                self.set_deadline(prompt, rule.get('timeout'), rule.get('remind_before'))
            self.state['waiting'] = prompt
            self.state['status'] = 'waiting'
            self.event('waiting', prompt=prompt)

    def review_prompt(self, prompt):
        """Context for one of the runner's plan review questions, or None for other prompts.

        `default` is the answer taken when the response time passes with no recommendation
        registered: the external reviewer (else the same agent) for the first round, skip
        after a revision,
        and the CRITICAL and MAJOR findings for the findings question.
        """
        if self.meta['kind'] != 'plan' or prompt['kind'] not in ('question', 'choice'):
            return None
        question = prompt.get('question', '').rstrip(': ').strip()
        offered = [o for o in prompt.get('options') or [] if o != OTHER]
        plan = self.review_plan_file()
        if question == REVIEW_PICK_Q:
            self.state['review_rounds'] = self.state.get('review_rounds', 0) + 1
            gone = 'the runner does not offer it (no external review tool, or the Codex executor)'
            pick = plan_review_pick(
                self.meta.get('executor') or 'claude',
                {REVIEW_EXTERNAL: (REVIEW_EXTERNAL in offered, None if REVIEW_EXTERNAL in offered
                                   else gone),
                 REVIEW_SAME: (REVIEW_SAME in offered, None)},
                revised=self.state.get('review_revised', 0))
            return {'step': 'pick', 'round': self.state['review_rounds'], 'plan_file': plan,
                    'default': {'answer': pick['recommended'], 'reason': pick['recommended_why']}}
        if question == REVIEW_APPLY_Q:
            findings = list(self.state.get('review_findings') or [])
            serious = [str(f['n']) for f in findings if f['severity'] in ('CRITICAL', 'MAJOR')]
            if serious:
                default = {'answer': ','.join(serious),
                           'reason': 'applies the critical and major findings'}
            else:
                default = {'answer': REVIEW_NONE, 'reason': 'only minor findings' if findings
                           else 'the findings could not be read'}
            counts = ', '.join(f"{sum(f['severity'] == s for f in findings)} {s.lower()}"
                               for s in ('CRITICAL', 'MAJOR', 'MINOR'))
            log_decision(self.sdir, kind='note', by='ralphex',
                         text=f"Plan review round {self.state.get('review_rounds', 1)} "
                              f"({self.state.get('review_reviewer') or 'reviewer'}): "
                              f"{len(findings)} findings ({counts})")
            return {'step': 'apply', 'round': self.state.get('review_rounds', 1),
                    'plan_file': plan, 'reviewer': self.state.get('review_reviewer'),
                    'findings': findings, 'default': default}
        return None

    def review_plan_file(self):
        """The plan under review: known for --plan-review, else the newest plan of this session."""
        if self.state.get('plan_file'):
            return self.state['plan_file']
        repo = Path(self.meta['repo'])
        plans = repo / (merged(cli_config_paths(str(repo))).get('', {}).get('plans_dir')
                        or 'docs/plans')
        since = self.meta.get('created', 0) - 2
        found = sorted((f.stat().st_mtime, f) for f in plans.glob('*.md')
                       if f.stat().st_mtime >= since) if plans.is_dir() else []
        return found[-1][1].relative_to(repo).as_posix() if found else None

    def process_inbox(self):
        for path in sorted((self.sdir / 'inbox').glob('*.json')):
            msg = read_json(path, {})
            path.unlink(missing_ok=True)
            if msg.get('stop'):
                self.stop_requested = True
                self.kill_child()
                continue
            if 'stop_after_task' in msg:
                self.state['stop_after'] = bool(msg['stop_after_task'])
                tasks = self.state.get('tasks') or {}
                title = tasks.get('current_task') if self.state.get('phase') == \
                    'implementing tasks' else None
                index, count = self.task_position(title)
                self.event('stop-queued' if msg['stop_after_task'] else 'stop-cancelled',
                           task=index, tasks=count, title=title, section=self.state.get('section'))
                log_decision(self.sdir, kind='decision', by=msg.get('by', 'user'),
                             text=('stop after the current ' + ('task' if title else 'step'))
                             if msg['stop_after_task'] else 'cancelled the stop after this task',
                             reason=msg.get('reason'))
                continue
            if msg.get('skip_external'):
                if not self.state.get('skip_external'):
                    self.state['skip_external'] = True
                    log_decision(self.sdir, kind='decision', by=msg.get('by', 'user'),
                                 text='skip the external code review',
                                 reason=msg.get('reason') or 'asked by the user')
                if self.state.get('phase') == 'external review':
                    self.break_external_review()
                else:
                    self.event('review-skip-queued')
                continue
            if 'extend' in msg:
                waiting = self.state.get('waiting')
                if waiting and msg.get('prompt_id') == waiting.get('id'):
                    self.set_deadline(waiting, msg['extend'])
                    log_decision(self.sdir, kind='note', by='user',
                                 text='more time to answer: ' + (
                                     f"{msg['extend'] // 60} min" if msg['extend'] is not None
                                     else 'no auto-answer'), reason=describe_prompt(waiting))
                    self.event('extended', seconds=msg['extend'])
                continue
            if 'send' not in msg:
                continue
            waiting = self.state.get('waiting') or {}
            if msg.get('prompt_id') != waiting.get('id'):
                self.event('stale-answer', summary=msg.get('summary', ''))
                continue
            if waiting:
                self.deliver(waiting, msg['send'], msg.get('summary', ''),
                             msg.get('by', 'user'), msg.get('reason'),
                             recommended=msg.get('recommended'), waited=msg.get('waited_min'),
                             qid=msg.get('qid'))

    def deliver(self, waiting, send, summary, by, reason=None, recommended=None, waited=None,
                qid=None):
        self.send(send)
        extra = {'qid': qid} if qid else {}
        if by == 'auto':
            # timeouts get their own report section: how long nobody answered, and whether
            # the answer was the agent's recommendation or the driver's blind fallback; a
            # queue question counts the minutes from when the user saw it (waited)
            extra.update(waited_min=waited if waited is not None else
                         round((now() - waiting.get('asked_at', now())) / 60, 1),
                         recommended=bool(recommended))
        self.state['answered_at'] = now()
        self.state['waiting'] = None
        self.state['status'] = 'running'
        if (waiting.get('review') or {}).get('step') == 'pick':
            self.state['review_reviewer'] = summary
        log_decision(self.sdir, kind='answer', by=by, prompt=waiting['kind'],
                     question=describe_prompt(waiting), options=waiting.get('options'),
                     answer=summary, reason=reason, **extra)
        self.event('auto-answered' if by == 'auto' else 'answered',
                   summary=summary, by=by, reason=reason)

    @staticmethod
    def set_deadline(prompt, timeout, remind_before=None):
        prompt['deadline'] = now() + timeout if timeout is not None else None
        prompt['remind_at'] = (prompt['deadline'] - remind_before
                               if prompt['deadline'] and remind_before else None)
        prompt['reminded'] = False

    def check_deadline(self):
        waiting = self.state.get('waiting')
        if not waiting:
            return
        if waiting.get('remind_at') and not waiting.get('reminded') \
                and now() >= waiting['remind_at'] and not answer_pending(self.sdir, self.state):
            waiting['reminded'] = True
            rec = read_json(self.sdir / 'recommend.json', {}) or {}
            rec = rec if rec.get('prompt_id') == waiting['id'] else None
            left = int(waiting['deadline'] - now())
            fb = None if rec else fallback_answer(waiting)  # what the deadline takes without one
            self.event('reminder', question=describe_prompt(waiting), left_s=left,
                       text=prompt_form(waiting, self.meta.get('kind') or 'run', rec, left,
                                        (fb[1], 'no recommendation was registered: the safe '
                                                'fallback') if fb else None))
        if waiting.get('deadline') is None or now() < waiting['deadline']:
            return
        if answer_pending(self.sdir, self.state):
            return
        rec = read_json(self.sdir / 'recommend.json', {}) or {}
        if rec.get('prompt_id') == waiting['id']:
            minutes = round((now() - waiting['asked_at']) / 60)
            choice = (rec['send'], rec['summary'],
                      f'no reply in {minutes} min: took the recommended option. '
                      + (rec.get('reason') or ''))
            recommended = True
        else:
            choice = fallback_answer(waiting)
            recommended = False
        if not choice:
            if not waiting.get('needs_input'):
                waiting['needs_input'] = True
                self.event('needs-input', question=describe_prompt(waiting))
            return
        self.deliver(waiting, choice[0], choice[1], 'auto', choice[2].strip(),
                     recommended=recommended)
