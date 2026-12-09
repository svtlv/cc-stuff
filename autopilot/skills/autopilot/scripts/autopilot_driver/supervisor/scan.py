"""Read the runner's output: sections, plan review lines, model and router selections."""
import codecs
import json
import os
import re
import time

from ..patterns import (
    BANNER_RE, ERROR_RE, FINDINGS_END_RE, PHASES, REVIEW_FINDING_RE, REVIEW_LINE_RE,
    ROUTER_WARNING_RE, SECTION_RE, SELECTION_RE, TRANSIENT_RE, TS_RE, continues_wrapped,
    wrap_width)
from ..common import clean_line, log_decision, now
from ..ini import router_log_path
from ..events import fallback_values, selection_model
from .. import routerlog, sessioncarry


class ScanMixin:
    """The output reader and the line scanners that turn runner lines into state and events."""

    def reader(self):
        fd = self.proc.stdout.fileno()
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
            with self.lock:  # survive.py swaps the log handle under this lock
                self.buf += text
                self.last_output = now()
                self.log.write(text)
                self.log.flush()
            lines = (partial + text).split('\n')
            partial = lines.pop()
            for line in lines:
                self.read_line(line)
        if partial:
            self.read_line(partial)
        self.flush_warning()  # the output ended: a held warning has no reason coming

    def read_line(self, line):
        """One output line: scan it with the wrap flag, then keep it as the previous line."""
        raw = TS_RE.sub('', line)
        stamped = TS_RE.match(line) is not None
        continued = stamped and continues_wrapped(self.prev_raw, raw, wrap_width(self.columns))
        self.prev_raw = raw if stamped else None
        self.scan_line(clean_line(line), raw, continued)

    def scan_line(self, line, raw=None, continued=False):
        """Scan one line. `continued` is true when the runner wrapped it from the line before."""
        if self.switching:
            return  # the last lines of a runner that a switch stops: no news, and no limit ends
        if self.hold_or_join_warning(line, continued):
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
        m = re.search(r'created (\S+\.md)\s*$', line)
        if m and self.meta['kind'] == 'plan':
            self.state['plan_file'] = m.group(1)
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
        """The runner's plan review: collect its numbered findings, report its outcome lines.

        The findings come between "plan review findings:" and the findings question, one
        "N. SEVERITY: text" line each. The runner wraps a long finding at the terminal width
        without an indent, and a finding can hold line breaks of its own: every other text line
        belongs to the finding above it, until a section, an outcome line or the question.
        """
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
            if self.findings and line and not FINDINGS_END_RE.search(line) \
                    and not REVIEW_LINE_RE.match(line):
                self.findings[-1]['text'] += ' ' + line
                return True
            self.findings = None
        if not REVIEW_LINE_RE.match(line):
            return False
        if line == 'plan revised':
            self.state['review_revised'] = self.state.get('review_revised', 0) + 1
        what = re.sub(r'^(warning|note): ', '', line).rstrip('.')
        warn = line.startswith(('warning:', 'note:'))
        self.event('plan-review', text=what, warning=warn)
        log_decision(self.sdir, kind='note', by='ralphex', text=f'Plan review: {what}')
        return True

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
