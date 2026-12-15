"""Read the runner's output: sections, plan and design review lines, the design session lines,
model and router selections."""
import codecs
import json
import os
import re
import time

from ..patterns import (
    BANNER_RE, DESIGN_EPIC_WRITTEN_RE, DESIGN_FINDINGS_END_RE, DESIGN_RESULT_RE,
    DESIGN_REVIEW_DONE_RE, DESIGN_REVIEW_LINE_RE, DRAFT_PROBLEMS_BACK, DRAFT_PROBLEMS_HEAD,
    DRAFT_READY, EPIC_PROBLEMS_HEAD, ERROR_RE, FINDINGS_END_RE, PHASES, REVIEW_FINDING_RE,
    REVIEW_LINE_RE, ROUTER_WARNING_RE, SECTION_RE, SELECTION_RE, TRANSIENT_RE, TS_RE, continues_wrapped,
    wrap_width)
from ..common import clean_line, log_decision, now, write_text_atomic
from ..ini import router_log_path
from ..events import DESIGN_MODES, fallback_values, selection_model
from ..layout import repo_relative
from .. import routerlog, sessioncarry


class ScanMixin:
    """The output reader and the line scanners that turn runner lines into state and events."""

    def reader(self):
        fd = self.proc.stdout.fileno()
        attempt = self.state['attempt']  # a late line of an old runner counts for no new attempt
        # a read can end inside a character; a bad byte becomes U+FFFD and holds nothing back
        decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        partial = ''  # an unfinished line: a pipe read can end anywhere
        chunk = True
        while chunk:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                chunk = b''
            text = decoder.decode(chunk, final=not chunk)
            if not text:
                continue
            self.take_output(text, attempt)
            lines = (partial + text).split('\n')
            partial = lines.pop()
            for line in lines:
                self.read_line(line, attempt)
        if partial:
            self.read_line(partial, attempt)
        self.flush_warning()  # the output ended: a held warning has no reason coming

    def take_output(self, text, attempt):
        """Write the output of the reader of `attempt` to the log, and to buf for its attempt only.

        attempt() empties buf and sets `scanned_lines` to 0 for the new runner. A late text of
        an old runner goes to the log only: in buf it would be a line that read_line never
        counts, and detect_prompt would hold a design draft for the rest of the attempt.
        """
        with self.lock:  # survive.py swaps the log handle under this lock
            if attempt == self.state['attempt']:
                self.buf += text
                self.last_output = now()
            self.log.write(text)
            self.log.flush()

    def read_line(self, line, attempt=None):
        """One output line: scan it with the wrap flag, then keep it as the previous line.

        `attempt` is the attempt of the reader: a line of an earlier attempt is not counted in
        `scanned_lines`, which attempt() set to 0 for the new runner.
        """
        raw = TS_RE.sub('', line)
        stamped = TS_RE.match(line) is not None
        continued = stamped and continues_wrapped(self.prev_raw, raw, wrap_width(self.columns))
        self.prev_raw = raw if stamped else None
        self.scan_line(clean_line(line), raw, continued)
        with self.state_lock:  # detect_prompt reads it: the lines up to here are scanned
            if attempt is None or attempt == self.state['attempt']:
                self.scanned_lines += 1

    def scan_line(self, line, raw=None, continued=False):
        """Scan one line. `continued` is true when the runner wrapped it from the line before."""
        if self.switching:
            return  # the last lines of a runner that a switch stops: no news, and no limit ends
        if self.hold_or_join_warning(line, continued):
            return
        design = self.meta.get('mode') in DESIGN_MODES
        if design and self.scan_design(line):
            return
        if self.meta['kind'] == 'plan' and self.scan_review(line, raw if raw is not None else line):
            return
        sessioncarry.log_not_found(self.sdir, self.meta, line)
        m = SECTION_RE.match(line)
        if m:
            label = m.group(1)
            phase = next((p for rx, p in PHASES if rx.search(label)), label)
            self.state.update({'section': label, 'phase': phase})
            self.limit_kept = False  # the work starts: what comes now tells about a limit
            self.event('section', section=label, phase=phase)
            self.sel_lines = None
            with self.state_lock:  # the runner moved on: track_progress ends the wait for a commit
                for pending in self.done_pending:
                    pending['section_seen'] = True
            self.announce_step()  # a previous step that never reported its model
            if self.step and self.step['phase'] != 'implementing tasks':
                self.safe_point(self.step['section'])  # a review round ended
            self.step = {'section': label, 'phase': phase, 'at': now(), 'model': None}
            self.router_mark = self.router_log_mark()  # agrouter logs every selection there
            if phase == 'external review' and self.state.get('skip_external'):
                self.break_external_review()
            return
        created_plan = re.match(r'^plan creation completed in [^,]+, created (.+\.md)\s*$', line)
        m = created_plan or re.search(r'created (\S+\.md)\s*$', line)
        if m and self.meta['kind'] == 'plan' and not design:  # an epic is no plan (scan_design)
            self.state['plan_file'] = m.group(1)
            if created_plan:
                self.created_document = m.group(1)
            self.save()
        if self.scan_model(line):
            return
        if self.scan_limit(line):
            return
        m = TRANSIENT_RE.search(line)
        if m:
            self.event('transient', tool=m.group(1), pattern=m.group(2))
            return
        m = ROUTER_WARNING_RE.match(line)
        if m:
            # the classifier-failure warning repeats the selection JSON's fallback: reported there.
            # A router warning comes at every step: one for each run is enough
            if not m.group(1).startswith('Classifier routing failed') \
                    and not self.state.get('router_warned'):
                text = m.group(1)[:300]
                if text.endswith(':'):
                    # the runner wraps the reason onto the next line: wait for it
                    with self.warn_lock:
                        self.warn_pending = (text, now())
                else:
                    self.post_warning(text)
            return
        if line and ERROR_RE.search(line):
            errs = self.state.setdefault('errors', [])
            errs.append({'t': time.strftime('%H:%M:%S'), 'line': line[:300]})
            self.state['errors'] = errs[-8:]
            self.event('error', line=line[:300])

    def hold_or_join_warning(self, line, continued):
        """A held router warning takes the line as its reason when the runner wrapped it.

        Any other line posts the warning alone. True when the line was the reason.
        """
        with self.warn_lock:
            pending, self.warn_pending = self.warn_pending, None
        if not pending:
            return False
        text = pending[0]
        reason = line.strip()
        # a line of the router itself is never the reason: the selection line must stay
        joined = bool(continued and reason and not reason.startswith('agrouter:'))
        if joined:
            text = f'{text} {reason}'[:300]
        self.post_warning(text)
        return joined

    def flush_warning(self, after=0.0):
        """Post a held router warning that has waited `after` seconds (0: at once)."""
        with self.warn_lock:
            pending = self.warn_pending
            if not pending or now() - pending[1] < after:
                return
            self.warn_pending = None
        self.post_warning(pending[0])

    def post_warning(self, text):
        """The one router warning of a run. The flag is set with the event, so a held warning
        that a lost supervisor never posted is not marked as posted."""
        self.state['router_warned'] = True  # the event saves it
        self.event('router-warning', text=text)

    def scan_review(self, line, raw):
        """The runner's plan or design review: collect its numbered findings, report its outcome
        lines.

        The findings come between "plan review findings:" and the findings question, one
        "N. SEVERITY: text" line each. The runner wraps a long finding at the terminal width
        without an indent, and a finding can hold line breaks of its own: every other text line
        belongs to the finding above it, until a section, an outcome line or the question.
        A session with a design mode reads the outcome lines of a design review only, and any
        other session those of a plan review only: a plan session that prints "design revised"
        counts no revision.
        """
        design = self.meta.get('mode') in DESIGN_MODES
        end_re, line_re = ((DESIGN_FINDINGS_END_RE, DESIGN_REVIEW_LINE_RE) if design
                           else (FINDINGS_END_RE, REVIEW_LINE_RE))
        if line == 'plan review findings:':
            self.findings = []
            self.state['review_findings'] = self.findings
            return True
        if self.findings is not None:
            m = REVIEW_FINDING_RE.match(line)
            if m:
                self.findings.append({'n': int(m.group(1)), 'severity': m.group(2),
                                      'text': m.group(3).strip()})
                return True
            if self.findings and line and not end_re.search(line) and not line_re.match(line):
                self.findings[-1]['text'] += ' ' + line
                return True
            self.findings = None
        if not line_re.match(line):
            return False
        if line == ('design revised' if design else 'plan revised'):
            self.state['review_revised'] = self.state.get('review_revised', 0) + 1
        what = re.sub(r'^(warning|note): ', '', line).rstrip('.')
        warn = line.startswith(('warning:', 'note:'))
        self.event('plan-review', text=what, warning=warn, **({'noun': 'design'} if design else {}))
        log_decision(self.sdir, kind='note', by='ralphex',
                     text=f"{'Design' if design else 'Plan'} review: {what}")
        return True

    def scan_design(self, line):
        """The lines of a design session (--design, --design-review); True when the line was one.

        `design epic written: <path>` comes before the design review of a --design session, so
        it sets `epic_file` first (a resumed session prints `epic already written by the
        previous run: <path>` there); the result line `design creation completed in <t>, created
        <path>` sets it again and wins. The epic is never `plan_file`: plan_progress and the
        guard read that one as a plan.
        """
        if self.scan_epic_problems(line):
            return True
        if self.scan_draft_problems(line):
            return True
        m = DESIGN_EPIC_WRITTEN_RE.match(line)
        if m:
            self.take_epic_file(m.group(1))
            return True
        m = DESIGN_RESULT_RE.match(line)
        if m:
            self.created_document = self.take_epic_file(m.group(2))
            self.event('design-written', path=self.created_document, elapsed=m.group(1))
            return True
        m = DESIGN_REVIEW_DONE_RE.match(line)
        if m:
            self.event('design-review-done', elapsed=m.group(1))
            return True
        return False

    def take_epic_file(self, path):
        """Save the epic path of the runner in the state: relative when it is in the repository."""
        path = repo_relative(self.meta['repo'], path.strip())
        with self.state_lock:
            self.state['epic_file'] = path
            self.save()
        return path

    def scan_epic_problems(self, line):
        """The end of a design session whose epic fails the check; True for one of its lines.

        The runner (main.go finishDesign) prints `the epic has problems, fix them first, ...`
        and one `- <problem>` line for each, then ends with no start question: no story of
        that epic can start. The header gives the warning `epic-problems`; the problems go to
        `epic_problems` in the state.
        """
        if line.startswith(EPIC_PROBLEMS_HEAD):
            self.epic_problems = []
            with self.state_lock:
                self.state['epic_problems'] = []
                self.save()
            self.event('epic-problems', path=self.state.get('epic_file'))
            return True
        if self.epic_problems is None:
            return False
        if line.startswith('- '):
            self.epic_problems.append(line[2:].strip())
            with self.state_lock:
                self.state['epic_problems'] = list(self.epic_problems)
                self.save()
            return True
        self.epic_problems = None
        return False

    def scan_draft_problems(self, line):
        """The check problems of a design draft; True when the line was one of their lines.

        The runner (plan_creation.go askDraftReview) prints `design draft still has check
        problems:` and one `- <problem>` line for each, then `design draft ready for review`
        before every design draft. That line saves the problems (to `draft_problems` and
        draft-problems.md), or clears them for a draft with no problems. Only `- ` lines come
        between the two: any other line breaks the list, which is dropped, and is scanned as
        usual. The problems that the runner sends back to its own session (`... sending them
        back to the session`) never reach the user: their `- ` lines are skipped.
        """
        if line == DRAFT_PROBLEMS_HEAD:
            self.problems, self.problems_back = [], False
            return True
        if line.startswith(DRAFT_PROBLEMS_BACK):
            self.problems, self.problems_back = None, True
            return True
        if line == DRAFT_READY:
            problems, self.problems, self.problems_back = self.problems or [], None, False
            path = self.sdir / 'draft-problems.md'
            if problems:
                write_text_atomic(path, 'Format problems of the design draft (the runner '
                                        'checks the epic format):\n\n'
                                  + ''.join(f'- {p}\n' for p in problems))
            else:
                path.unlink(missing_ok=True)
            with self.state_lock:
                self.state['draft_problems'] = problems
                self.save()
            return True
        if not line:
            return False
        if line.startswith('- ') and (self.problems is not None or self.problems_back):
            if self.problems is not None:
                self.problems.append(line[2:].strip())
            return True
        self.problems, self.problems_back = None, False
        return False

    def scan_model(self, line):
        """Record which CLI/model/effort runs now; True when the line was a selection.

        The runner prints the router's selection either on one line or as a bare
        "agrouter: selection:" header followed by the JSON on the next line(s).
        """
        if self.sel_lines is not None:
            self.sel_lines.append(TS_RE.sub('', line))
            try:
                # the runner word-wraps long lines: a break was a space (JSON allows it between tokens)
                sel = json.loads(' '.join(self.sel_lines))
            except ValueError:
                if len(self.sel_lines) >= 40 or not self.sel_lines[0].startswith('{'):
                    self.sel_lines = None
                    return False
                return True
            self.sel_lines = None
            self.take_selection(sel)
            return True
        if line.rstrip() == 'agrouter: selection:':
            self.sel_lines = []
            return True
        m = SELECTION_RE.search(line)
        if m:
            try:
                sel = json.loads(m.group(1))
            except ValueError:
                return True
            self.take_selection(sel)
            return True
        m = BANNER_RE.match(line)
        if m and m.group(1) != 'model' and self.step and self.use_logged_selection():
            return True  # agrouter's log names what it chose: that beats the banner
        if m:
            model = self.state.setdefault('model', {}) or {}
            if m.group(1) == 'model':
                model = {'cli': 'codex', 'model': m.group(2)}
            else:
                model['effort'] = m.group(2)
            self.state['model'] = model
            if m.group(1) != 'model':
                self.count_model(model)
                if self.step:
                    self.step['model'] = dict(model)
                    self.announce_step()
            self.save()
            return True
        return False

    def codex_step(self, section):
        return (section or '').startswith('codex') or self.meta.get('executor') == 'codex'

    def router_log(self):
        """agrouter's console log for this repo (<log_dir>/agrouter.log), or None."""
        return router_log_path(self.meta['repo'])

    def router_log_mark(self):
        path = self.router_log()
        try:
            return (path, path.stat().st_size) if path else None
        except OSError:
            return (path, 0)

    def take_selection(self, sel):
        """A selection line in the runner's output: agrouter's log first, this line if not."""
        if not (self.step and self.use_logged_selection()):
            self.use_selection(sel)

    def use_logged_selection(self):
        """Take the step's model from agrouter's log; True when the log had a new selection."""
        sel = self.selection_from_log()
        if not sel:
            return False
        self.step['model_via'] = 'agrouter log'
        self.use_selection(sel)  # fills the step's model and announces it
        return True

    def selection_from_log(self):
        """The last selection agrouter logged since the last read in this step, or None.

        agrouter appends every selection to its console log (<log_dir>/agrouter.log), also when
        the runner hides its stderr (the runner never shows agrouter's line for Codex and
        prints the Codex banner only once). So the log is the model source for every step;
        the runner's output is the fallback when there is no log. Only whole lines are read,
        and the mark moves past them, so a second call in the same step sees only new ones.
        """
        if not self.router_mark or not self.step:
            return None
        want = 'codex' if self.codex_step(self.step['section']) else 'claude'
        path, start = self.router_mark
        try:
            with open(path, 'rb') as fh:
                fh.seek(start)
                data = fh.read(256 * 1024)
        except OSError:
            return None
        whole = data[:data.rfind(b'\n') + 1]
        self.router_mark = (path, start + len(whole))
        if not whole:
            return None
        # a log shared with a parallel session: only the lines of this runner's pids
        self.record_router_pids()
        mine = routerlog.line_filter(self.sdir, path, self.step['at'] - 5, now() + 5)
        found = None
        for line in whole.decode('utf-8', 'replace').splitlines():
            m = re.search(r'agrouter: selection: (\{.*\})\s*$', line)
            if m and mine(routerlog.line_pid(line)):
                try:
                    sel = json.loads(m.group(1))
                except ValueError:
                    continue
                if sel.get('cli') in (None, want):
                    found = sel
        return found

    def record_router_pids(self):
        """Record the pids of the runner process tree, which agrouter writes in its log."""
        proc = getattr(self, 'proc', None)
        if proc is None or proc.poll() is not None or not self.router_log():
            return
        routerlog.record_pids(self.sdir, proc.pid)

    def use_selection(self, sel):
        if self.step:
            self.step['selected'] = True  # an agrouter selection line: the router ran this step
        model = selection_model(sel)
        fallback = sel.get('fallback')
        self.state['model'] = model
        self.count_model(model)
        if model.get('fallback'):
            tasks = self.plan_progress() or {}
            title = tasks.get('current_task') if self.step and \
                self.step['phase'] == 'implementing tasks' else None
            index, count = self.task_position(title)
            entry = {'t': time.strftime('%H:%M:%S'), 'section': self.state.get('section'),
                     'task': index, 'tasks': count, 'title': title, 'cli': model.get('cli'),
                     **model['fallback']}
            self.state.setdefault('router_fallbacks', []).append(entry)
            self.event('router-fallback', **entry)
            where = entry['title'] or entry['section'] or 'this step'
            log_decision(self.sdir, kind='recovery', by='agrouter',
                         text=f"{where}: not routed, ran on {entry['cli'] or 'CLI'} defaults: "
                              f"{fallback_values(entry)}",
                         reason=' '.join(x for x in (entry.get('message'), entry.get('code')
                                                     and f"({entry['code']})") if x))
        if self.step:
            self.step['model'] = dict(self.state['model'])
            self.announce_step()
        if self.state.get('limit'):
            self.end_limit()  # the router chose a model again: the retry runs, on this model

    def count_model(self, model):
        """Tally calls per cli/model/effort for the final report."""
        key = '/'.join(str(model.get(k) or '?') for k in ('cli', 'model', 'effort'))
        if model.get('fallback'):
            key += ' (router fallback)'
        used = self.state.setdefault('models_used', {})
        used[key] = used.get(key, 0) + 1
        self.save()
