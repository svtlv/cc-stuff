"""The detached supervisor that runs the plan-and-execute CLI (_supervise)."""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from .. import common
from ..patterns import (
    BANNER_RE, CLAUDE_DOWN_RE, CODEX_DOWN_RE, DIAG_PREFIX_RE, ERROR_RE, EXIT_RE, FATAL_RE,
    FINDINGS_END_RE, HELP_LINE_RE, LIMIT_LINE_RE, LIMIT_WAIT_RE, PHASES, REVIEW_APPLY_Q,
    REVIEW_EXTERNAL, REVIEW_FINDING_RE, REVIEW_LINE_RE, REVIEW_NONE, REVIEW_PICK_Q, REVIEW_SAME,
    ROUTER_SKIP_RE, ROUTER_WARNING_RE, SECTION_RE, SELECTION_RE, STRONG_LIMIT_RE, TRANSIENT_RE,
    TS_RE)
from ..common import (
    clean_line, command_kwargs, DRAFT_OPTIONS, HEARTBEAT_S, HOST_SESSION_VARS, LINGER_S,
    log_decision, now, OTHER, PROGRESS_S, read_json, STALL_S, WAKE_AFTER_S, WAKE_CHECK_S,
    WAKE_EVENTS, WAKE_EVERY_S, write_json)
from ..ini import cli_config_paths, merged, router_log_path
from ..timing import go_duration, load_policy
from ..limits import parse_reset
from ..capabilities import (
    codex_fallback_args, codex_fallback_blocker, plan_review_pick, review_capability)
from ..place import plan_branch
from ..wake import notify, wake_argv, wake_mode
from ..events import (
    fallback_values, model_how, model_label, model_setup, selection_model, steps_summary)
from ..watch import answer_pending, events_since, WAIT_QUIET, watch_status
from ..answers import build_answer


class ResumeBlocked(Exception):
    """Restarting this worktree run would lose its progress."""


class Supervisor:
    def __init__(self, sdir):
        self.sdir = Path(sdir)
        self.meta = read_json(self.sdir / 'session.json')
        self.state = read_json(self.sdir / 'state.json', {}) or {}
        self.state.update({'status': 'running', 'pid': os.getpid(), 'attempt': 0,
                           'restarts': [], 'seq': 0, 'events': [], 'started': now()})
        self.lock = threading.Lock()
        self.state_lock = threading.RLock()
        self.buf = ''           # output of the current attempt
        self.consumed = 0       # buffer length when the last prompt was answered
        self.last_output = now()
        self.stop_requested = False
        self.restart_now = False
        self.proc = None
        self.last_draft = None  # output offset of the draft whose copies were last written
        self.log = open(self.sdir / 'output.log', 'a', encoding='utf-8')
        # milestones: one event per step start (with its model), task done and commit
        self.sel_lines = None   # lines of a selection JSON printed under its own header
        self.step = None        # the section running now, announced once its model is known
        self.plan_path = None   # the plan file progress is read from (worktree copy or repo)
        self.plan_tasks = []    # [(title, done, total)] from the last progress read
        self.complete = None    # titles of finished tasks; None until the first read
        self.done_pending = []  # finished tasks waiting briefly for their commit
        self.head = None        # last commit already reported
        self.head_where = None  # the checkout self.head belongs to
        self.stalled = False
        self.findings = None    # plan review findings being read, None outside that block
        self.state.setdefault('task_log', {})
        self.router_mark = None  # (agrouter.log path, size) when a codex step started
        self.limit_tail = 0     # wrapped lines a limit diagnostic may still have
        try:
            self.setup = model_setup(self.meta['repo'], self.meta.get('cli_args'),
                                     self.meta.get('executor'))
        except Exception:  # never let the model-source label stop a run
            self.setup = None

    # -- state
    def save(self):
        with self.state_lock:
            self.state['updated'] = now()
            write_json(self.sdir / 'state.json', self.state)

    def event(self, kind, **data):
        if kind in ('done', 'failed', 'stopped'):
            self.state['ended'] = now()
        if kind not in WAIT_QUIET:
            self.last_news = now()
        with self.state_lock:
            self.state['seq'] += 1
            ev = {'seq': self.state['seq'], 't': time.strftime('%H:%M:%S'),
                  'kind': kind, **data}
            self.state['events'] = (self.state['events'] + [ev])[-40:]
            self.save()
            # the full timeline: a chat that reattaches after hours catches up from here
            with open(self.sdir / 'events.jsonl', 'a', encoding='utf-8') as fh:
                fh.write(json.dumps(ev, ensure_ascii=False) + '\n')

    # -- worktree runs
    def worktree_mode(self):
        argv = self.meta['argv']
        if '--worktree' in argv:
            return 'flag'
        cfg = merged(cli_config_paths(self.meta['repo'])).get('', {})
        return 'config' if cfg.get('use_worktree', '').lower() == 'true' else None

    def run_branch(self):
        """The branch the runner uses for this plan (--branch, or the plan name sans date)."""
        return plan_branch(self.meta)

    def launch(self):
        """(cwd, argv) for the next attempt.

        A worktree run that already has its branch must not start with --worktree again: the
        runner would copy the source checkout's plan (unchecked, when it was never committed
        there) over the branch's ticked plan and redo finished tasks. Such a run continues
        inside the branch's worktree without --worktree; the runner then works on the
        checked-out branch and reads its plan with the progress kept.
        """
        repo, argv = self.meta['repo'], list(self.meta['argv'])
        mode = self.meta.get('kind') == 'run' and self.worktree_mode()
        if not mode:
            return repo, argv
        branch = self.run_branch()
        target = Path(self.meta['target'])
        try:
            rel = (target if not target.is_absolute()
                   else target.resolve().relative_to(Path(repo).resolve())).as_posix()
        except ValueError:
            return repo, argv
        if common.run_quiet(['git', 'rev-parse', '--verify', '-q', f'refs/heads/{branch}'], cwd=repo)[0] != 0 \
                or common.run_quiet(['git', 'cat-file', '-e', f'{branch}:{rel}'], cwd=repo)[0] != 0:
            return repo, argv  # first start: the runner creates the branch and commits the plan
        wt = Path(repo) / '.ralphex' / 'worktrees' / branch
        if not wt.is_dir():
            common.run_quiet(['git', 'worktree', 'prune'], cwd=repo)
            code, out = common.run_quiet(['git', 'worktree', 'add', str(wt), branch], cwd=repo, timeout=60)
            if code != 0:
                raise ResumeBlocked(f'cannot check out {branch} in {wt}: {out}')
        if mode == 'config' or merged([cli_config_paths(None)[0], wt / '.ralphex/config']).get(
                '', {}).get('use_worktree', '').lower() == 'true':
            raise ResumeBlocked(
                f'use_worktree = true would make the runner copy the unticked plan over the '
                f'progress on {branch}; set use_worktree = false (or remove it) and start the run '
                f'again with -- --worktree, which autopilot resumes in {wt}')
        result, skip = [], False
        for arg in argv:
            if skip:
                skip = False
            elif arg == '--branch':
                skip = True
            elif arg == '--worktree' or arg.startswith('--branch='):
                continue
            else:
                result.append(rel if arg == self.meta['target'] else arg)
        if not self.state.get('resumed_in'):
            self.state['resumed_in'] = str(wt)
            log_decision(self.sdir, kind='recovery', by='autopilot',
                         text=f'continued the run on branch {branch} in {wt} without --worktree',
                         reason='the branch already holds the ticked plan; --worktree would '
                                'replace it with the unticked source plan')
        return str(wt), result

    # -- child
    def spawn(self):
        env = {k: v for k, v in os.environ.items() if k not in HOST_SESSION_VARS}
        bindir = self.sdir / 'bin'
        env['PATH'] = str(bindir) + os.pathsep + env.get('PATH', '')
        env['AUTOPILOT_SESSION'] = str(self.sdir)
        env['VISUAL'] = env['EDITOR'] = 'autopilot-editor'
        env['NO_COLOR'] = '1'
        env['PYTHONUTF8'] = '1'
        env['AUTOPILOT_PYTHON'] = sys.executable
        kwargs = {} if common.WINDOWS else {'start_new_session': True}
        if common.WINDOWS:
            kwargs['creationflags'] = subprocess.CREATE_NEW_PROCESS_GROUP
        cwd, argv = self.launch()
        if self.state.get('skip_external'):
            # Replace explicit flags too: Windows resumes without the review after a stop.
            result, skip = [], False
            for arg in argv:
                if skip:
                    skip = False
                elif arg == '--external-review-tool':
                    skip = True
                elif not arg.startswith('--external-review-tool='):
                    result.append(arg)
            argv = result
            argv.append('--external-review-tool=none')
        self.proc = subprocess.Popen(**command_kwargs(argv), cwd=cwd, env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, **kwargs)
        self.state['child_pid'] = self.proc.pid
        threading.Thread(target=self.reader, daemon=True).start()

    def reader(self):
        fd = self.proc.stdout.fileno()
        pending = b''
        partial = ''  # an unfinished line: a pipe read can end anywhere
        while True:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            pending += chunk
            try:
                text, pending = pending.decode('utf-8'), b''
            except UnicodeDecodeError:
                continue
            with self.lock:
                self.buf += text
                self.last_output = now()
            self.log.write(text)
            self.log.flush()
            lines = (partial + text).split('\n')
            partial = lines.pop()
            for line in lines:
                self.scan_line(clean_line(line), TS_RE.sub('', line))
        if partial:
            self.scan_line(clean_line(partial), TS_RE.sub('', partial))

    def scan_line(self, line, raw=None):
        if self.meta['kind'] == 'plan' and self.scan_review(line, raw if raw is not None else line):
            return
        m = SECTION_RE.match(line)
        if m:
            label = m.group(1)
            phase = next((p for rx, p in PHASES if rx.search(label)), label)
            self.state.update({'section': label, 'phase': phase})
            self.event('section', section=label, phase=phase)
            self.sel_lines = None
            self.flush_done(force=True)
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
            # the classifier-failure warning repeats the selection JSON's fallback: reported there
            if not m.group(1).startswith('Classifier routing failed'):
                self.event('router-warning', text=m.group(1)[:300])
            return
        if line and ERROR_RE.search(line):
            errs = self.state.setdefault('errors', [])
            errs.append({'t': time.strftime('%H:%M:%S'), 'line': line[:300]})
            self.state['errors'] = errs[-8:]
            self.event('error', line=line[:300])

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
        found = None
        for line in whole.decode('utf-8', 'replace').splitlines():
            m = re.search(r'agrouter: selection: (\{.*\})\s*$', line)
            if m:
                try:
                    sel = json.loads(m.group(1))
                except ValueError:
                    continue
                if sel.get('cli') in (None, want):
                    found = sel
        return found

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

    def new_limit(self):
        """A new rate-limit episode, with the model the step ran on when it started."""
        step = self.step or {}
        return {'since': now(), 'retries': 0,
                'before': model_label(step['model']) if step.get('model') else None}

    def scan_limit(self, line):
        """Track a rate-limit episode; True when the line belongs to one."""
        limit = self.state.get('limit')
        m = LIMIT_WAIT_RE.search(line)
        if m:
            self.limit_tail = 0
            wait_s = go_duration(m.group(3)) or 0
            # the router's quota line may have opened the episode: the first wait still counts
            first = not limit or not limit.get('retries')
            limit = limit or self.new_limit()
            limit.update({'pattern': m.group(1), 'tool': m.group(2), 'wait_s': wait_s,
                          'next_retry_at': now() + wait_s, 'handled_by': 'ralphex'})
            limit['retries'] += 1
            self.state['limit'] = limit
            if first:
                log_decision(self.sdir, kind='recovery', by='ralphex',
                             text=f"waiting on a {limit['tool']} rate limit, retrying every "
                                  f'{wait_s} s', reason=limit['pattern'])
            self.event('limit' if first else 'limit-retry', tool=limit['tool'],
                       pattern=limit['pattern'], wait_s=wait_s, retries=limit['retries'],
                       resets=limit.get('resets'))
            return True
        diag = DIAG_PREFIX_RE.search(line)
        # the runner wraps a diagnostic at the terminal width: "...subscription quota" /
        # "exhausted; routing provider was not called; child CLI was" / "not started"
        tail = bool(limit and self.limit_tail and line and not diag)
        self.limit_tail = self.limit_tail - 1 if tail else 0
        starts = STRONG_LIMIT_RE.search(line) or ROUTER_SKIP_RE.search(line) or (
            diag and LIMIT_LINE_RE.search(line))
        if starts or tail or (limit and LIMIT_LINE_RE.search(line)):
            epoch, text = parse_reset(line)
            limit = limit or self.new_limit()
            limit['message'] = (f"{limit.get('message', '')} {line}" if tail else line)[:200]
            if text:
                limit.update({'resets': text, 'resets_at': epoch})
            self.state['limit'] = limit
            if diag:
                self.limit_tail = 3
            self.save()
            return True
        if HELP_LINE_RE.search(line):
            return True
        if limit and line:
            return self.end_limit()
        return False

    def end_limit(self):
        """The episode is over: report how long it took and the model the work resumed on.

        False, so the line that ended it is still scanned as normal output."""
        limit = self.state.get('limit') or {}
        self.state['limit'] = None
        self.limit_tail = 0
        if not limit.get('retries'):
            return False  # a limit message without any wait: nothing to report
        minutes = round((now() - limit['since']) / 60)
        step = self.step or {}
        model = step.get('model')
        how = model_how(model, self.setup, step['phase'], step['section'],
                        step.get('selected')) if step else None
        label = model_label(model, how) if step else None
        on = ''
        if label:
            on = f' on {label}' + (f' ({how})' if how else '')
        before = limit.get('before')
        changed = bool(label and before and model and before != model_label(model))
        log_decision(self.sdir, kind='recovery', by='ralphex',
                     text=f'rate limit cleared after {minutes} min, work resumed{on}'
                          + (f' (was {before})' if changed else ''),
                     reason=limit.get('pattern'))
        extra = {}
        if step:
            title = (self.state.get('tasks') or {}).get('current_task') \
                if step['phase'] == 'implementing tasks' else None
            extra = {'section': step['section'], 'phase': step['phase'], 'model': model,
                     'how': how, **({'title': title} if title else {}),
                     **({'before': before} if changed else {})}
            self.record_resumed(step, model, how)
        self.event('limit-cleared', minutes=minutes, retries=limit.get('retries', 0), **extra)
        return False

    def record_resumed(self, step, model, how):
        """Keep the model a step resumed on after a limit in the report's steps and task log."""
        if not model:
            return
        steps = self.state.setdefault('steps', [])
        steps.append({'t': time.strftime('%H:%M:%S'), 'section': step['section'],
                      'phase': step['phase'], 'model': model_label(model, how), 'how': how,
                      'after': 'rate limit'})
        self.state['steps'] = steps[-300:]
        if step['phase'] != 'implementing tasks':
            return
        title = (self.state.get('tasks') or {}).get('current_task')
        entry = self.state['task_log'].get(title) if title else None
        if entry is not None and model_label(model) not in entry['models']:
            entry['models'].append(model_label(model))

    def send(self, text):
        try:
            self.proc.stdin.write(text.encode('utf-8'))
            self.proc.stdin.flush()
        except (OSError, ValueError):
            pass
        with self.lock:
            self.consumed = len(self.buf)

    # -- prompts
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
                      'review'):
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
                             msg.get('by', 'user'), msg.get('reason'))

    def deliver(self, waiting, send, summary, by, reason=None, recommended=None):
        self.send(send)
        extra = {}
        if by == 'auto':
            # timeouts get their own report section: how long nobody answered, and whether
            # the answer was the agent's recommendation or the driver's blind fallback
            extra = {'waited_min': round((now() - waiting.get('asked_at', now())) / 60, 1),
                     'recommended': bool(recommended)}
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

    def break_external_review(self):
        """End the running external review: SIGQUIT is the runner's manual break.

        The runner treats SIGQUIT as "end the external review loop" only in that phase; during
        tasks it pauses instead, so this is called only while the review runs. Windows has no
        SIGQUIT: the attempt is stopped and restarted with --external-review-tool=none.
        """
        if not self.proc or self.proc.poll() is not None:
            return
        if common.WINDOWS or not hasattr(signal, 'SIGQUIT'):
            self.restart_now = True
            common.kill_tree(self.proc.pid)
            self.event('review-skipped', how='restart without external review')
            return
        os.kill(self.proc.pid, signal.SIGQUIT)
        self.event('review-skipped', how='manual break (SIGQUIT)')

    def check_deadline(self):
        waiting = self.state.get('waiting')
        if not waiting:
            return
        if waiting.get('remind_at') and not waiting.get('reminded') \
                and now() >= waiting['remind_at'] and not answer_pending(self.sdir, self.state):
            waiting['reminded'] = True
            self.event('reminder', question=describe_prompt(waiting),
                       left_s=int(waiting['deadline'] - now()))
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

    # -- progress
    def plan_progress(self):
        target = self.state.get('plan_file') or (
            self.meta['target'] if self.meta['kind'] == 'run' else None)
        if not target:
            return None
        repo = Path(self.meta['repo'])
        rel = Path(target)
        if rel.is_absolute():
            try:
                rel = rel.resolve().relative_to(repo.resolve())
            except ValueError:
                rel = None
        # a worktree run ticks the copy inside its worktree, not the source checkout's plan
        candidates = [repo / target]
        if rel is not None and self.meta['kind'] == 'run':
            candidates = [repo / '.ralphex' / 'worktrees' / self.run_branch() / rel] + candidates
        path = next((c for c in candidates if c.exists()), None)
        if not path:
            return None
        self.plan_path = path
        done = total = 0
        current = None
        task = None
        counts = {}  # title -> [done, total], in plan order
        items = {}   # title -> [(ticked, text)]
        for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
            hm = re.match(r'^###\s+(.*)', line)
            if hm:
                task = hm.group(1).strip()
            cm = re.match(r'^\s*- \[([ xX])\]\s*(.*)', line)
            if cm:
                total += 1
                items.setdefault(task, []).append((cm.group(1) != ' ', cm.group(2).strip()))
                c = counts.setdefault(task, [0, 0])
                c[1] += 1
                if cm.group(1) != ' ':
                    done += 1
                    c[0] += 1
                elif current is None:
                    current = task
        self.plan_tasks = [(t, d, n) for t, (d, n) in counts.items()]
        self.plan_items = items
        return {'done': done, 'total': total, 'current_task': current}

    # -- milestones
    def task_position(self, title):
        titles = [t for t, _, _ in self.plan_tasks]
        return (titles.index(title) + 1 if title in titles else None), len(titles)

    def announce_step(self, timed_out=False):
        """One event per step: task-start (task, model, steps) or phase-start (review, ...)."""
        step = self.step
        if not step or step.get('announced') or not (step['model'] or timed_out):
            return
        if not step['model'] and self.router_mark and self.use_logged_selection():
            return
        step['announced'] = True
        model = step['model']
        how = model_how(model, self.setup, step['phase'], step['section'], step.get('selected'))
        via = step.get('model_via')
        steps = self.state.setdefault('steps', [])
        steps.append({'t': time.strftime('%H:%M:%S'), 'section': step['section'],
                      'phase': step['phase'], 'model': model_label(model, how), 'how': how,
                      **({'via': via} if via else {})})
        self.state['steps'] = steps[-300:]
        if step['phase'] != 'implementing tasks':
            self.event('phase-start', section=step['section'], phase=step['phase'], model=model,
                       how=how, **({'via': via} if via else {}))
            return
        tasks = self.plan_progress() or {}
        self.state['tasks'] = tasks
        title = tasks.get('current_task')
        index, count = self.task_position(title)
        log = self.state['task_log']
        entry = log.get(title) if title else None
        continued = bool(entry)
        if title and not entry:
            entry = log[title] = {'index': index, 'started': now(), 'models': [], 'iterations': 0}
        if entry is not None:
            entry['iterations'] += 1
            key = model_label(model)
            if key not in entry['models']:
                entry['models'].append(key)
        m = re.search(r'(\d+)\s*$', step['section'])
        todo = [t for ticked, t in getattr(self, 'plan_items', {}).get(title, []) if not ticked]
        about = steps_summary(todo)
        if entry is not None and about and not entry.get('about'):
            entry['about'] = about
        self.event('task-start', task=index, tasks=count, title=title, model=model, how=how,
                   about=about,
                   iteration=int(m.group(1)) if m else None, continued=continued,
                   steps_done=tasks.get('done'), steps_total=tasks.get('total'))

    def agent_activity_age(self):
        """Seconds since the agent CLI last wrote its transcript for this run, or None.

        Claude Code writes ~/.claude/projects/<cwd with non-alphanumerics as ->/<id>.jsonl on
        every message and tool call; Codex writes today's rollout files under
        ~/.codex/sessions/. Only files written after the current step started count.
        """
        if not self.step:
            return None
        t = now()
        if t - getattr(self, 'activity_checked', 0) < 30:
            return getattr(self, 'activity_age', None)
        self.activity_checked = t
        cwd = self.state.get('resumed_in') or self.meta['repo']
        dirs = [Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'projects'
                / re.sub(r'[^A-Za-z0-9]', '-', str(Path(cwd).resolve())),
                Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex') / 'sessions'
                / time.strftime('%Y/%m/%d')]
        newest = None
        for folder in dirs:
            try:
                for f in folder.glob('*.jsonl'):
                    m = f.stat().st_mtime
                    if m >= self.step['at'] - 5 and (newest is None or m > newest):
                        newest = m
            except OSError:
                continue
        self.activity_age = None if newest is None else max(0.0, t - newest)
        return self.activity_age

    def heartbeat(self, active):
        """One "still running" event when a step had no news for HEARTBEAT_S."""
        step = self.step
        if not step or not step.get('announced') or self.state.get('waiting') \
                or self.state.get('limit') or self.state.get('status') != 'running':
            return
        t = now()
        if t - max(step['at'], getattr(self, 'last_news', 0)) < HEARTBEAT_S:
            return
        title = (self.state.get('tasks') or {}).get('current_task') \
            if step['phase'] == 'implementing tasks' else None
        index, count = self.task_position(title)
        self.event('heartbeat', section=step['section'], phase=step['phase'], title=title,
                   task=index, tasks=count, minutes=round((t - step['at']) / 60),
                   output_min=round((t - self.last_output) / 60),
                   active_min=None if active is None else round(active / 60))

    def git_here(self, *argv):
        where = self.plan_path.parent if self.plan_path else Path(self.meta['repo'])
        return common.run_quiet(['git', *argv], cwd=where)

    def new_commits(self):
        """[(hash, subject)] committed since the last check, oldest first."""
        code, head = self.git_here('rev-parse', '--short', 'HEAD')
        if code != 0 or not head:
            return []
        where = str(self.plan_path.parent if self.plan_path else self.meta['repo'])
        if self.head is None or head == self.head or where != self.head_where:
            # first look, nothing new, or progress moved into a worktree: new baseline
            self.head, self.head_where = head, where
            return []
        code, out = self.git_here('log', '--reverse', '--format=%h%x09%s', f'{self.head}..HEAD')
        self.head = head
        return [tuple(l.split('\t', 1)) for l in out.splitlines() if '\t' in l] if code == 0 else []

    def track_progress(self):
        """Called every few seconds: record progress, report finished tasks and new commits."""
        self.state['tasks'] = self.plan_progress()
        finished = {t for t, d, n in self.plan_tasks if n and d == n}
        if self.complete is None:
            self.complete = finished  # done before this session: not news
        for title in [t for t, _, _ in self.plan_tasks if t in finished - self.complete]:
            self.done_pending.append({'title': title, 'at': now()})
        self.complete |= finished
        commits = self.new_commits()
        # the runner ticks a task's boxes, then commits it: the newest commits belong to
        # the newest finished tasks, anything older is a commit of its own (review fixes, ...)
        paired = min(len(commits), len(self.done_pending))
        for h, subject in commits[:len(commits) - paired]:
            self.event('commit', commit=h, subject=subject)
        for pending, commit in zip(self.done_pending[:paired], commits[len(commits) - paired:]):
            self.emit_done(pending, commit)
        del self.done_pending[:paired]
        self.flush_done()
        step = self.step
        if step and not step.get('announced') and now() - step['at'] > 20:
            self.announce_step(timed_out=True)
        # the runner prints little in a review: the agent's own transcript shows it works
        active = self.agent_activity_age()
        idle = now() - self.last_output
        if active is not None:
            idle = min(idle, active)
        self.heartbeat(active)
        if idle < 60:
            self.stalled = False
        elif not self.stalled and idle > STALL_S and not self.state.get('waiting') \
                and not self.state.get('limit'):
            self.stalled = True
            self.event('stalled', minutes=round(idle / 60), task=self.task_position(
                (self.state.get('tasks') or {}).get('current_task'))[0],
                title=(self.state.get('tasks') or {}).get('current_task'),
                section=self.state.get('section'))
        self.save()

    def flush_done(self, force=False):
        """Report finished tasks whose commit did not show up within a minute."""
        while self.done_pending and (force or now() - self.done_pending[0]['at'] > 60):
            self.emit_done(self.done_pending.pop(0), None)

    def commit_changes(self, commit):
        """'3 files (+120 -8): a.go, b.go, c_test.go' for one commit, or None.

        The plan file is left out: the runner commits its ticked boxes with the code.
        """
        code, out = self.git_here('show', '--numstat', '--format=', commit)
        if code != 0:
            return None
        plan = self.plan_path.name if self.plan_path else None
        files, added, removed = [], 0, 0
        for line in out.splitlines():
            parts = line.split('\t')
            if len(parts) != 3 or (plan and Path(parts[2]).name == plan):
                continue
            files.append(parts[2])
            added += int(parts[0]) if parts[0].isdigit() else 0
            removed += int(parts[1]) if parts[1].isdigit() else 0
        if not files:
            return None
        shown = ', '.join(Path(f).name for f in files[:4]) + (f', +{len(files) - 4} more'
                                                             if len(files) > 4 else '')
        return f"{len(files)} file{'s' if len(files) != 1 else ''} (+{added} -{removed}): {shown}"

    def emit_done(self, pending, commit):
        title = pending['title']
        index, count = self.task_position(title)
        entry = self.state['task_log'].setdefault(
            title, {'index': index, 'started': None, 'models': [], 'iterations': 0})
        entry['done'] = now()
        if commit:
            entry['commit'] = f'{commit[0]} {commit[1]}'
        minutes = round((entry['done'] - entry['started']) / 60) if entry.get('started') else None
        entry['minutes'] = minutes
        did = steps_summary([t for ticked, t in getattr(self, 'plan_items', {}).get(title, [])
                             if ticked])
        changes = self.commit_changes(commit[0]) if commit else None
        entry['did'], entry['changes'] = did, changes
        tasks = self.state.get('tasks') or {}
        self.event('task-done', task=index, tasks=count, title=title, minutes=minutes,
                   models=entry['models'], iterations=entry['iterations'],
                   commit=commit[0] if commit else None, subject=commit[1] if commit else None,
                   did=did, changes=changes,
                   steps_done=tasks.get('done'), steps_total=tasks.get('total'))
        self.safe_point(f'Task {index}/{count}' if index else title)

    # -- waking the chat in charge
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
        """A later session of the same flow (a resume, a recovery restart) carries on."""
        flow, root = self.meta.get('flow'), self.sdir.parent
        return bool(flow) and any(
            d.name > self.sdir.name and (read_json(d / 'session.json', {}) or {}).get('flow') == flow
            for d in root.iterdir() if d.is_dir())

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

    def kill_child(self):
        """Stop the runner's process group and reap it.

        kill_tree checks liveness with signal 0, which an unreaped child (a zombie) still
        passes; the Popen handle sees the exit, so stopping takes a moment, not 30 s.
        """
        proc = self.proc
        if not proc or proc.poll() is not None:
            return
        if common.WINDOWS:
            common.kill_tree(proc.pid)
            return
        try:
            pgid = os.getpgid(proc.pid)
        except ProcessLookupError:
            return
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pgid, sig)
            except ProcessLookupError:
                return
            for _ in range(50):
                if proc.poll() is not None:
                    return
                time.sleep(0.2)

    def safe_point(self, where):
        """A task or step just finished: stop here when the user asked to."""
        if not self.state.get('stop_after') or self.stop_requested:
            return
        self.stop_requested = True
        self.state['stopped_after'] = where
        self.kill_child()

    # -- main loop
    def attempt(self):
        self.state['attempt'] += 1
        with self.lock:
            self.buf, self.consumed = '', 0
        # a prompt of the previous process is gone with it: never answer it into the new one
        stale = self.state.get('waiting')
        self.state['waiting'] = None
        self.last_draft = None
        if stale:
            self.event('prompt-dropped', prompt_id=stale.get('id'),
                       question=describe_prompt(stale), reason='the runner restarted')
        self.log.write(f"\n===== autopilot attempt {self.state['attempt']} "
                       f"{time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
        self.log.flush()
        try:
            self.spawn()
        except ResumeBlocked as exc:
            return exc
        self.state['status'] = 'running'
        self.event('started', attempt=self.state['attempt'])
        if self.head is None:
            self.plan_progress()
            self.new_commits()
        checked = now()
        while self.proc.poll() is None:
            self.process_inbox()
            prompt = self.detect_prompt()
            if prompt:
                self.handle_prompt(prompt)
            self.check_deadline()
            if now() - checked >= PROGRESS_S:
                checked = now()
                self.track_progress()
                self.check_wake()
            time.sleep(0.2)
        time.sleep(0.3)  # let the reader drain
        self.track_progress()
        self.flush_done(force=True)
        self.announce_step(timed_out=True)
        self.step = None
        return self.proc.returncode

    def classify(self):
        with self.lock:
            lines = [clean_line(l) for l in self.buf.splitlines()[-80:]]
        lines = [l for l in lines if l]
        failed = next((l for l in reversed(lines) if l.startswith('Failed:')), None)
        err = failed or next((l for l in reversed(lines) if ERROR_RE.search(l)), None) \
            or next((l for l in reversed(lines) if EXIT_RE.search(l)), None)
        err = err or (lines[-1] if lines else 'exited without output')
        text = '\n'.join(lines[-30:])
        if FATAL_RE.search(text):
            return 'fatal', err
        if self.state.get('limit') or STRONG_LIMIT_RE.search(text):
            limit_line = (self.state.get('limit') or {}).get('message')
            return 'limit', limit_line or err
        return 'transient', err

    def run(self):
        self.save()
        max_restarts = int(self.meta.get('max_restarts', 5))
        streak, last_sig = 0, None
        while True:
            rc = self.attempt()
            if isinstance(rc, ResumeBlocked):
                self.state['status'] = 'failed'
                self.state['last_error'] = str(rc)
                log_decision(self.sdir, kind='recovery', by='autopilot',
                             text='did not restart: it would redo finished tasks', reason=str(rc))
                self.event('failed', error=str(rc), category='fatal',
                           reason='restarting would lose the progress on the run branch')
                return
            self.state['exit_code'] = rc
            if self.stop_requested:
                self.state['status'] = 'stopped'
                self.event('stopped', after=self.state.get('stopped_after'))
                return
            if rc == 0:
                self.state['status'] = 'done'
                self.state['waiting'] = None
                self.event('done', plan_file=self.state.get('plan_file'))
                return
            if self.restart_now:
                self.restart_now = False
                continue
            category, err = self.classify()
            self.state['last_error'] = err
            with self.lock:
                recent = '\n'.join(self.buf.splitlines()[-60:])
            if self.state.get('phase') == 'external review' and CODEX_DOWN_RE.search(recent) \
                    and not self.state.get('skip_external') and self.meta.get('executor') != 'codex':
                self.state['skip_external'] = True
                log_decision(self.sdir, kind='recovery', by='autopilot',
                             text='codex failed during the external review: restarted without it',
                             reason=err)
                self.event('restart', error=err, category='review-skipped', delay_s=0,
                           restart=len(self.state['restarts']) + 1)
                self.state['restarts'].append({'t': time.strftime('%H:%M:%S'), 'error': err,
                                               'category': 'review-skipped', 'exit_code': rc})
                continue
            if self.meta.get('executor') == 'claude' and category != 'limit' \
                    and self.state.get('phase') != 'external review' \
                    and CLAUDE_DOWN_RE.search('\n'.join(clean_line(l) for l in recent.splitlines())):
                cfg = merged(cli_config_paths(self.meta['repo'])).get('', {})
                cap = review_capability(self.meta['repo'], cfg)
                blocker = codex_fallback_blocker(self.meta['repo'], cfg, self.meta['argv'])
                if cap['codex']['usable'] and not blocker:
                    self.meta['argv'] = codex_fallback_args(self.meta['argv'])
                    self.meta['executor'] = 'codex'
                    write_json(self.sdir / 'session.json', self.meta)
                    self.state.update({'waiting': None, 'model': None, 'phase': None})
                    log_decision(self.sdir, kind='recovery', by='autopilot',
                                 text='Claude unavailable: restarted with the Codex executor; '
                                      'phase models reset to routing', reason=err)
                    self.state['restarts'].append({'t': time.strftime('%H:%M:%S'), 'error': err,
                                                   'category': 'executor-fallback', 'exit_code': rc})
                    self.event('restart', error=err, category='executor-fallback', delay_s=0,
                               restart=len(self.state['restarts']), executor='codex')
                    continue
                reason = blocker if cap['codex']['usable'] else cap['codex']['reason']
                self.state['status'] = 'failed'
                log_decision(self.sdir, kind='recovery', by='autopilot',
                             text=f'Claude unavailable; Codex fallback unavailable: {reason}', reason=err)
                self.event('failed', error=err, category='fatal', exit_code=rc,
                           reason=f'Claude unavailable; Codex fallback unavailable: {reason}')
                return
            if category == 'limit':
                if self.wait_out_limit(err):
                    continue
                return
            tasks = self.state.get('tasks') or {}
            sig = (err, tasks.get('done'))
            streak = streak + 1 if sig == last_sig else 1
            last_sig = sig
            used = len([r for r in self.state['restarts'] if r['category'] != 'limit'])
            reason = None
            if category == 'fatal':
                reason = 'needs a fix before it can continue'
            elif used >= max_restarts:
                reason = f'restart limit reached ({max_restarts})'
            elif streak >= 3:
                reason = 'same error three times with no progress'
            if reason:
                self.state['status'] = 'failed'
                log_decision(self.sdir, kind='recovery', by='autopilot',
                             text=f'stopped restarting: {reason}', reason=err)
                self.event('failed', error=err, category=category, reason=reason, exit_code=rc)
                return
            delay = min(int(os.environ.get('AUTOPILOT_BACKOFF', 30)) * 2 ** used, 600)
            self.state['restarts'].append({'t': time.strftime('%H:%M:%S'), 'error': err,
                                           'category': category, 'exit_code': rc})
            log_decision(self.sdir, kind='recovery', by='autopilot',
                         text=f'restarted after a {category} failure (restart {used + 1}, '
                              f'after {delay} s)', reason=err)
            self.state['status'] = 'restarting'
            self.state['next_attempt_at'] = now() + delay
            self.event('restart', error=err, category=category, delay_s=delay,
                       restart=used + 1, max_restarts=max_restarts)
            if not self.sleep_interruptible(delay):
                return

    def sleep_interruptible(self, delay):
        """Sleep while serving the inbox; False when a stop arrived."""
        end = now() + delay
        while now() < end:
            self.process_inbox()
            if self.stop_requested:
                self.state['status'] = 'stopped'
                self.event('stopped')
                return False
            self.check_wake()
            time.sleep(0.5)
        return True

    def wait_out_limit(self, err):
        """The CLI exited on a limit: wait for the reset and restart, or hand over."""
        limit = self.state.get('limit') or {'since': now(), 'retries': 0}
        default = int(os.environ.get('AUTOPILOT_LIMIT_WAIT', 900))
        longest = int(os.environ.get('AUTOPILOT_MAX_LIMIT_WAIT', 6 * 3600))
        margin = int(os.environ.get('AUTOPILOT_LIMIT_MIN', 60))
        resets_at = limit.get('resets_at')
        delay = max(margin, int(resets_at - now()) + margin) if resets_at else default
        if delay > longest:
            self.state['status'] = 'failed'
            self.state['limit'] = dict(limit, handled_by='agent')
            reason = (f"limit resets in {round(delay / 3600, 1)} h "
                      f"({limit.get('resets', 'unknown time')}): needs a decision")
            log_decision(self.sdir, kind='recovery', by='autopilot',
                         text='handed a long rate limit to the agent', reason=f'{err}; {reason}')
            self.event('failed', error=err, category='limit', reason=reason,
                       resets=limit.get('resets'), resets_in_s=delay)
            return False
        limit.update({'handled_by': 'autopilot', 'next_retry_at': now() + delay})
        limit['retries'] = limit.get('retries', 0) + 1
        self.state['limit'] = limit
        self.state['restarts'].append({'t': time.strftime('%H:%M:%S'), 'error': err,
                                       'category': 'limit', 'exit_code': self.state['exit_code']})
        log_decision(self.sdir, kind='recovery', by='autopilot',
                     text=f'waiting {delay} s for a rate limit, then restarting',
                     reason=f"{err}; resets {limit.get('resets', 'unknown')}")
        self.state['status'] = 'restarting'
        self.state['next_attempt_at'] = now() + delay
        self.event('limit', tool=limit.get('tool'), pattern=err, wait_s=delay,
                   resets=limit.get('resets'), handled_by='autopilot')
        return self.sleep_interruptible(delay)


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


def cmd_supervise(args):
    sup = Supervisor(args.sdir)
    try:
        sup.run()
        sup.linger()
    except Exception as exc:  # report, never leave a silent dead session
        sup.state['status'] = 'failed'
        sup.event('failed', error=f'supervisor crashed: {exc!r}', category='internal',
                  reason='autopilot helper error')
        raise
