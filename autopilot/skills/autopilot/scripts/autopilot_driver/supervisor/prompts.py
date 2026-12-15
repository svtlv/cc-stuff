"""Prompts of the runner: detect them, take answers from the inbox, deliver, run deadlines.

An answer of the inbox is delivered in this order: a `sending` line (a queue answer, with its
qid), the write to the runner, the closed prompt saved (with `sent_answer`, the qid that closed
it), the `answer` line (the receipt), and only then the inbox message is removed. A kill in any
gap delivers the answer once: a message whose qid has a receipt is removed with no send; one
with no receipt is settled by the prompt state (closed by this qid: the runner got it, log the
receipt; still open: send it; closed by anything else: the answer is stale).

A `switch` message (the account of the chat changed) stops the runner and ends this supervisor with
no end status: a new one continues the session on the new account. From then on no answer goes out.
It stays in the inbox, the prompt stays open, and the queue question moves to the new session.
"""
import argparse
import contextlib
import hashlib
import re
from pathlib import Path

from .. import account, common
from ..patterns import (
    DESIGN_REVIEW_PICK_Q, PLAN_CONTINUE_Q, REVIEW_APPLY_Q, REVIEW_EXTERNAL, REVIEW_NONE,
    REVIEW_PICK_Q, REVIEW_SAME, START_STORY_Q, STOP_HERE)
from ..common import (
    clean_line, DRAFT_OPTIONS, log_decision, now, OTHER, read_json, read_jsonl,
    write_text_atomic)
from ..ini import cli_config_paths, runner_settings
from ..events import DESIGN_MODES
from ..layout import DESIGNS_DIR, plans_dir
from ..timing import load_policy, NOT_ASKED
from ..capabilities import plan_review_pick
from ..watch import answer_lock, answer_pending, claimed, queue_lock
from ..answers import build_answer, describe_prompt, extend_pending, post_answer
from ..qshow import prompt_form

SAFETY_FACTOR = 3  # a queued prompt nobody claims is answered after 3 x the runtime wait
CLAIM_CHECK_S = 2  # past that deadline, the queue is read at most this often
# what the runner prints before it reads the second line of a two-line answer (answers.to_runner)
SECOND_LINE_RE = re.compile('Enter revision feedback: |Enter your answer: ')
DRAFT_HEAD = re.compile(r'^━━━ (?:Plan|Design) Draft ━━━\r?$', re.MULTILINE)
DRAFT_END = re.compile(r'^━{4,}\r?$', re.MULTILINE)
DRAFT_PREFIX = 'autopilot-draft.'
DRAFT_SUFFIX = '.MD'  # the runner discovers plans and designs by their lowercase .md suffix
DRAFT_EXCLUDE = f'{DRAFT_PREFIX}*{DRAFT_SUFFIX}'.encode('ascii')


def exclude_drafts(repo):
    """Keep drafts out of Git status and commits in this checkout and its linked worktrees."""
    git_dir = common.git_common_dir(repo)
    if git_dir is None:
        return
    exclude = git_dir / 'info' / 'exclude'
    with common.file_lock(exclude.with_name('autopilot-drafts.lock')):
        if exclude.is_symlink():
            raise OSError('the local Git exclude file is a symbolic link')
        try:
            data = exclude.read_bytes()
        except FileNotFoundError:
            data = b''
        if DRAFT_EXCLUDE not in data.splitlines():
            separator = b'\n' if data and not data.endswith(b'\n') else b''
            common.atomic_write(exclude, data + separator + DRAFT_EXCLUDE + b'\n')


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
        """Write text to the runner's input. A write that fails raises OSError: the caller
        keeps the answer and logs the error, never takes it as sent.

        The mark comes before the write: the runner can print its next prompt before the write
        returns, and that prompt is not answered yet."""
        with self.lock:
            mark = len(self.buf)
        try:
            self.proc.stdin.write(text.encode('utf-8'))
            self.proc.stdin.flush()
        except (AttributeError, ValueError) as exc:  # no runner, or its input is closed
            raise OSError(f'the runner input is closed ({exc})') from exc
        self.consumed, self.two_lines = mark, text.count('\n') > 1

    def detect_prompt(self):
        with self.lock:
            if len(self.buf) <= self.consumed:
                return None
            buf, idle = self.buf, now() - self.last_output
        second = SECOND_LINE_RE.search(buf, self.consumed) if self.two_lines else None
        if second and second.end() == len(buf):
            return None  # the runner has the answer already: the second line of the last one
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
                design = self.meta.get('mode') in DESIGN_MODES
                with self.state_lock:
                    # the reader adds the output to buf before it scans the lines: a design draft
                    # waits for the scan of its problem lines, so its problems_file never changes
                    if design and self.scanned_lines < buf.count('\n'):
                        return None
                    problems = design and bool(self.state.get('draft_problems'))
                draft = self.extract_draft(buf)
                return {'kind': 'draft', 'question': question,
                        'actions': ['accept', 'revise', 'edited', 'reject'],
                        'draft_file': str(draft) if draft else None,
                        'edited_file': self.state.get('draft_edit_file') if draft else None,
                        **({'problems_file': str(self.sdir / 'draft-problems.md') if problems
                            else None} if design else {})}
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
        headers = list(DRAFT_HEAD.finditer(buf))
        if not headers:
            return None
        header = headers[-1]
        start = header.start()
        path = self.sdir / 'draft.md'
        if start != self.last_draft:
            body = buf[header.end():].replace('\r\n', '\n')
            footers = list(DRAFT_END.finditer(body))
            draft = (body[:footers[-1].start()] if footers else body).strip('\n') + '\n'
            edited = self.publish_draft(draft)
            write_text_atomic(path, draft)
            self.state['draft_edit_file'] = str(edited)
            self.last_draft = start
        return path

    def publish_draft(self, draft):
        """Update the editable Markdown in the checkout. A replay keeps the link and any edit."""
        origin, previous = self.sdir, self.sdir / 'draft.md'
        meta = self.meta
        while meta.get('restore_from'):
            origin = origin.with_name(meta['restore_from'])
            if not (origin / 'session.json').is_file():
                common.on_missing(origin)
            if not previous.is_file():
                previous = origin / 'draft.md'
            meta = read_json(origin / 'session.json', {}) or {}

        try:
            repo = Path(self.run_cwd or self.meta['repo'])
            design = self.meta.get('mode') in DESIGN_MODES
            docs = DESIGNS_DIR if design else plans_dir(str(repo))[0]
            edited = repo / docs / f'{DRAFT_PREFIX}{origin.name}{DRAFT_SUFFIX}'
            exclude_drafts(repo)
            # A new round replaces the draft. The first round after a restart may replay it.
            if not (self.last_draft is None and edited.is_file() and previous.is_file()
                    and previous.read_text(encoding='utf-8') == draft):
                write_text_atomic(edited, draft)
            self.state['repo_draft'] = {'path': str(edited),
                                        'sha256': hashlib.sha256(draft.encode('utf-8')).hexdigest()}
        except (OSError, UnicodeError):
            # Keep the prompt usable when the checkout cannot hold the draft.
            edited = self.sdir / 'draft-edited.md'
            write_text_atomic(edited, draft)
        return edited

    def clean_draft(self, approved):
        """Remove an unmodified review copy when the runner saved a separate document."""
        saved = self.state.get('repo_draft')
        if not approved or not saved:
            return
        draft = Path(saved['path'])
        result = Path(self.run_cwd or self.meta['repo']) / approved
        if not draft.name.startswith(DRAFT_PREFIX) or draft.suffix != DRAFT_SUFFIX:
            return
        try:
            if not result.is_file() or result.resolve() == draft.resolve():
                return
            digest = hashlib.sha256(draft.read_bytes()).hexdigest() if not draft.is_symlink() else None
            if digest == saved['sha256']:
                draft.unlink(missing_ok=True)
                return
            reason = 'the review copy has local changes'
        except FileNotFoundError:
            return
        except (OSError, RuntimeError):
            reason = 'the driver could not remove the review copy'
        log_decision(self.sdir, kind='note', by='autopilot', text='kept the review copy', reason=reason)

    def own_answer(self, prompt):
        """(send, answer, reason) of a prompt that the driver always answers itself, else None."""
        kind, question = prompt['kind'], prompt.get('question') or ''
        if self.meta['kind'] != 'plan':
            return None
        if kind == 'yesno' and PLAN_CONTINUE_Q in question:
            return 'n\n', 'no', 'planning never starts implementation by itself'
        options = prompt.get('options') or []
        if (self.meta.get('mode') in DESIGN_MODES and kind in ('question', 'choice')
                and START_STORY_Q in question and STOP_HERE in options):
            send = STOP_HERE if kind == 'question' else str(options.index(STOP_HERE) + 1)
            return send + '\n', STOP_HERE, 'the driver starts the stories itself'
        return None

    def handle_prompt(self, prompt):
        own = self.own_answer(prompt)
        if own:
            try:
                self.send(own[0])
            except OSError:
                return  # the runner is gone: its prompt goes with it
            log_decision(self.sdir, kind='answer', by='autopilot', prompt=prompt['kind'],
                         question=prompt['question'], answer=own[1], reason=own[2])
            self.event('auto-answer', question=prompt['question'], answer=own[1])
            return
        current = dict(self.state.get('waiting') or {})
        for field in ('id', 'asked_at', 'deadline', 'remind_at', 'reminded', 'policy_key',
                      'review', 'queue', 'needs_input'):
            current.pop(field, None)
        if current != prompt:
            prompt['asked_at'] = now()
            key = prompt['kind'] if self.meta['kind'] == 'plan' or prompt['kind'] == 'text' \
                else 'runtime'
            if key == 'draft' and self.meta.get('mode') in DESIGN_MODES:
                key = 'design'  # the draft of an epic: a flow relays it with --decision design
            review = self.review_prompt(prompt)
            if review:
                prompt['review'] = review
                key = 'review_pick' if review['step'] == 'pick' else 'review_apply'
            policy = self.meta.get('policy') or load_policy()
            rule = policy.get(key) or {}
            prompt['policy_key'] = key
            if self.meta.get('queue_prompts'):
                # a flow worker sends the prompt to the question queue, whose head timer
                # decides: the prompt has only a safety deadline, for when no question add
                # comes, and no reminder
                prompt['queue'] = True
                wait = (policy.get('runtime') or {}).get('timeout')
                self.set_deadline(prompt, None if wait is None else SAFETY_FACTOR * wait)
            else:
                self.set_deadline(prompt, rule.get('timeout'), rule.get('remind_before'))
            # the id is the seq of the prompt's own event: a watch cursor at an earlier event
            # must stay below it. The lock stops the output reader from taking that seq
            with self.state_lock:
                prompt['id'] = self.state['seq'] + 1
                self.state['waiting'] = prompt
                self.state['status'] = 'waiting'
                self.event('waiting', prompt=prompt)
            self.match_restored(prompt)  # takes the queue lock: not under the state lock

    def review_prompt(self, prompt):
        """Context for one of the runner's plan or design review questions, or None for others.

        `default` is the answer taken when the response time passes with no recommendation
        registered: the external reviewer (else the same agent) for the first round, skip
        after a revision, and the CRITICAL and MAJOR findings for the findings question. A design
        session (its mode) has the noun `design` and the epic in `epic_file`, never `plan_file`.
        """
        if self.meta['kind'] != 'plan' or prompt['kind'] not in ('question', 'choice'):
            return None
        design = self.meta.get('mode') in DESIGN_MODES
        question = prompt.get('question', '').rstrip(': ').strip()
        offered = [o for o in prompt.get('options') or [] if o != OTHER]
        if question not in (DESIGN_REVIEW_PICK_Q if design else REVIEW_PICK_Q, REVIEW_APPLY_Q):
            return None
        path = self.review_plan_file()
        target = {'noun': 'design', 'epic_file': path} if design else {'plan_file': path}
        if question != REVIEW_APPLY_Q:
            self.state['review_rounds'] = self.state.get('review_rounds', 0) + 1
            gone = 'the runner does not offer it (no external review tool, or the Codex executor)'
            pick = plan_review_pick(
                self.meta.get('executor') or 'claude',
                {REVIEW_EXTERNAL: (REVIEW_EXTERNAL in offered, None if REVIEW_EXTERNAL in offered
                                   else gone),
                 REVIEW_SAME: (REVIEW_SAME in offered, None)},
                revised=self.state.get('review_revised', 0), what='designs' if design else 'plans')
            return {'step': 'pick', 'round': self.state['review_rounds'], **target,
                    'default': {'answer': pick['recommended'], 'reason': pick['recommended_why']}}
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
                     text=f"{'Design' if design else 'Plan'} review round "
                          f"{self.state.get('review_rounds', 1)} "
                          f"({self.state.get('review_reviewer') or 'reviewer'}): "
                          f"{len(findings)} findings ({counts})")
        return {'step': 'apply', 'round': self.state.get('review_rounds', 1), **target,
                'reviewer': self.state.get('review_reviewer'),
                'findings': findings, 'default': default}

    def review_plan_file(self):
        """The plan under review: known for --plan-review, else the newest plan of this session.

        A design session reviews its epic: `epic_file` (set by `design epic written: <path>` or by
        the start of --design-review), else the newest epic of the designs folder, never a plan."""
        design = self.meta.get('mode') in DESIGN_MODES
        known = self.state.get('epic_file' if design else 'plan_file')
        if known:
            return known
        repo = Path(self.meta['repo'])
        plans = repo / (DESIGNS_DIR if design else (
            runner_settings(cli_config_paths(str(repo))).get('plans_dir') or 'docs/plans'))
        since = self.meta.get('created', 0) - 2
        found = sorted((f.stat().st_mtime, f) for f in plans.glob('*.md')
                       if not (f.name.startswith(DRAFT_PREFIX) and f.suffix == DRAFT_SUFFIX)
                       and f.stat().st_mtime >= since)
        return found[-1][1].relative_to(repo).as_posix() if found else None

    def take_stop(self):
        """True when a stop waits in the inbox, before a runner starts: the message is read, and
        no other one (an answer, a switch). A late supervisor must find the stop of a story that
        is queued again before it starts a runner. The message stays: a second late supervisor of
        the same session, which registers after the first one ended, finds the stop too."""
        for path in sorted((self.sdir / 'inbox').glob('*.json')):
            msg = read_json(path, {})
            if isinstance(msg, dict) and msg.get('stop'):
                self.stop_requested = True
        return self.stop_requested

    def process_inbox(self):
        for path in sorted((self.sdir / 'inbox').glob('*.json')):
            msg = read_json(path, {})
            msg = msg if isinstance(msg, dict) else {}
            if 'send' in msg:  # an answer: its message stays until the receipt is logged
                if not self.switching and self.take_answer(msg):
                    common.crash_point('inbox.receipt')
                    path.unlink(missing_ok=True)
                continue
            path.unlink(missing_ok=True)
            if msg.get('stop'):
                self.stop_requested = True
                self.kill_child()
                continue
            if isinstance(msg.get('switch'), dict):
                self.take_switch(msg['switch'])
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
                    log_decision(self.sdir, kind='note', by=msg.get('by') or 'user',
                                 text='more time to answer: ' + (
                                     f"{msg['extend'] // 60} min" if msg['extend'] is not None
                                     else 'no auto-answer'), reason=describe_prompt(waiting))
                    self.event('extended', seconds=msg['extend'])
                continue

    def take_switch(self, switch):
        """Stop the runner for a switch of the chat account: {id, parts, to}.

        The event is logged before the stop. A user stop wins, and a runner that ended its work
        with code 0 before the stop is done: both ignore the switch."""
        if self.switching or self.stop_requested:
            return
        if self.proc is not None and self.proc.poll() == 0:
            return
        self.switching = True
        self.event('switch', switch=switch.get('id'), parts=switch.get('parts'),
                   old=account.describe(self.meta.get('account')),
                   new=account.describe(switch.get('to')))
        if self.proc is not None and self.proc.poll() == 0:  # it ended during the write above
            self.switching = False
            return
        self.kill_child()

    def take_answer(self, msg):
        """Deliver an answer of the inbox. True when its message can go: delivered now or
        before a kill, or its prompt is gone; False keeps it (the write failed)."""
        qid, waiting = msg.get('qid'), self.state.get('waiting') or {}
        line = self.queue_answer_line(qid) if qid else None
        if line and line['kind'] == 'answer':
            return True  # the receipt is logged: delivered before a kill, never sent twice
        if qid and (self.state.get('sent_answer') or {}).get('qid') == qid:
            # a kill came after the send and before the receipt: the runner got the answer
            found = {k: v for k, v in (line or {}).items() if k not in ('t', 'kind')} or {
                'by': msg.get('by', 'user'), 'answer': msg.get('summary'),
                'reason': msg.get('reason'), 'qid': qid}
            log_decision(self.sdir, kind='answer', how='found', **found)
            return True
        if not waiting or msg.get('prompt_id') != waiting.get('id'):
            self.event('stale-answer', summary=msg.get('summary', ''))
            return True
        if waiting.get('login'):  # a prompt of the driver: no runner waits for it
            return self.login_answered(msg)
        return self.deliver(waiting, msg['send'], msg.get('summary', ''),
                            msg.get('by', 'user'), msg.get('reason'),
                            recommended=msg.get('recommended'), waited=msg.get('waited_min'),
                            qid=qid, logged=bool(line))

    def queue_answer_line(self, qid):
        """The receipt (`answer` line) of the queue answer qid, else its `sending` line, else
        None."""
        found = None
        for d in read_jsonl(self.sdir / 'decisions.jsonl'):
            if d.get('qid') == qid and d.get('kind') in ('answer', 'sending'):
                if d['kind'] == 'answer':
                    return d
                found = d
        return found

    def deliver(self, waiting, send, summary, by, reason=None, recommended=None, waited=None,
                qid=None, logged=False):
        """Send the answer to the runner and log its receipt; False when the write failed (the
        prompt stays open, the error is logged once). logged: the `sending` line of the queue
        answer qid is there already (an earlier try)."""
        extra = {'qid': qid} if qid else {}
        if by == 'auto':
            # timeouts get their own report section: how long nobody answered, and whether
            # the answer was the agent's recommendation or the driver's blind fallback; a
            # queue question counts the minutes from when the user saw it (waited)
            extra.update(waited_min=waited if waited is not None else
                         round((now() - waiting.get('asked_at', now())) / 60, 1),
                         recommended=bool(recommended))
        entry = dict(by=by, prompt=waiting['kind'], question=describe_prompt(waiting),
                     options=waiting.get('options'), answer=summary, reason=reason, **extra)
        if qid and not logged:
            log_decision(self.sdir, kind='sending', **entry)
            common.crash_point('inbox.sending')
        sent_at = now()  # before the write: the next question file is newer (detect_prompt)
        try:
            self.send(send)
        except OSError as exc:
            failed = (waiting.get('id'), qid)
            if failed not in self.failed_sends:
                self.failed_sends.add(failed)
                self.event('error', line=f'could not send the answer "{summary}" to the '
                                         f'runner: {exc}. The answer stays in the inbox.')
            return False
        self.state['answered_at'] = sent_at
        self.state['waiting'] = None
        self.state['status'] = 'running'
        if by == 'auto':
            self.state['auto_closed'] = waiting.get('id')  # see answers.open_prompt
        if qid:
            self.state['sent_answer'] = {'qid': qid, 'prompt_id': waiting.get('id')}
        if (waiting.get('review') or {}).get('step') == 'pick':
            self.state['review_reviewer'] = summary
        self.save()  # the prompt is closed by qid before the receipt: a kill sends no second
        common.crash_point('inbox.sent')
        log_decision(self.sdir, kind='answer', **entry)  # the receipt
        # `decide = 0` waited for no reply: `flow next` posts its one line from the question
        self.event('auto-answered' if by == 'auto' and reason != NOT_ASKED else 'answered',
                   summary=summary, by=by, reason=reason)
        return True

    @staticmethod
    def set_deadline(prompt, timeout, remind_before=None):
        prompt['deadline'] = now() + timeout if timeout is not None else None
        prompt['remind_at'] = (prompt['deadline'] - remind_before
                               if prompt['deadline'] and remind_before else None)
        prompt['reminded'] = False
        prompt.pop('needs_input', None)  # a new deadline starts clean

    def check_deadline(self):
        waiting = self.state.get('waiting')
        if not waiting or self.switching:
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
            return  # an answer is on the way (or its write failed): read no queue for it
        if waiting.get('needs_input') and (read_json(self.sdir / 'recommend.json', {})
                                           or {}).get('prompt_id') != waiting['id']:
            return  # no safe answer: only a late recommendation gives one, so read no queue
        queued = bool(waiting.get('queue') and self.meta.get('flow'))
        last = self.claim_read
        if queued and last and last[0] == waiting['id'] and now() - last[1] < CLAIM_CHECK_S:
            return  # the queue is read at most every CLAIM_CHECK_S seconds
        # `question add` saves its record under the queue lock, and checks there that the prompt
        # is open; `answer`, `recommend` and `extend` do that under the answer lock. Decide
        # and post under both, so a claim or an answer of the user and this answer never cross.
        # The write to the runner comes after: a runner that stalls it holds no lock
        posted = False
        try:
            with queue_lock(self.meta['flow'], wait=0) if queued else contextlib.nullcontext(), \
                    answer_lock(self.sdir, wait=0):
                if queued:
                    self.claim_read = (waiting['id'], now())
                # a claimed prompt keeps its deadline: it applies again after a cancel
                if not (queued and claimed(self.sdir, self.meta, waiting)):
                    posted = self.answer_at_deadline(waiting, queued)
        except common.LockTimeout:
            pass  # a command holds a lock now: the next poll tries again
        if posted:
            self.process_inbox()

    def extend_pending(self, waiting):
        """True while more time for the prompt sits unprocessed in the inbox."""
        return extend_pending(self.sdir, waiting['id'])

    def answer_at_deadline(self, waiting, queued):
        """Put the recommended or the safe answer in the inbox, unless the user came first;
        True when it is there."""
        if answer_pending(self.sdir, self.state) or self.extend_pending(waiting):
            return False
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
            return False
        reason = choice[2].strip()
        if queued:
            reason = f'safety deadline, no question add: {reason}'
        post_answer(self.sdir, waiting, choice[0], choice[1], 'auto', reason,
                    recommended=recommended)
        return True
