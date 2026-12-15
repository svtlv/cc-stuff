"""The supervisor's state, the runner process and the restart loop."""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from .. import common, decidelaunch, hostenv, loginwait, netwait, resumematch
from ..patterns import (
    CLAUDE_DOWN_RE, CODEX_DOWN_RE, ERROR_RE, EXIT_RE, FAILED_FOOTER_RE, FATAL_RE, STRONG_LIMIT_RE,
    WARNING_HOLD_S)
from ..common import (
    append_jsonl, clean_line, command_kwargs, log_decision, now, PROGRESS_S, read_json,
    write_json)
from ..ini import cli_config_paths, is_true, runner_settings
from ..capabilities import (codex_fallback_args, codex_fallback_blocker, review_capability,
                            runner_has_design)
from ..place import plan_branch
from ..events import model_setup
from ..flows import launch_problem
from ..sessions import register_lock, runner_of, write_shims
from ..uncommitted import RESUME_LOST
from ..watch import tail_run, WAIT_QUIET
from .prompts import describe_prompt
from .restore import RestoreMixin


class ResumeBlocked(Exception):
    """Restarting this worktree run would lose its progress."""


class SupervisorCore(RestoreMixin):
    """State and events, the launch of each attempt, the runner process and the run loop."""

    def __init__(self, sdir):
        self.sdir = Path(sdir)
        self.meta = read_json(self.sdir / 'session.json')
        self.state = read_json(self.sdir / 'state.json', {}) or {}
        self.restored = None    # the lost session whose state this supervisor took over
        self.dropped_login = None  # its login pause, when this one runs on another account
        prior = self.prior_state()
        self.drop_ended_state()
        self.state.update({'status': 'running', 'pid': os.getpid(), 'attempt': 0,
                           'restarts': [], 'started': now()})
        if prior:
            self.restore_state(*prior)  # keeps the counters
        self.state.setdefault('events', [])
        self.state['seq'] = self.state.get('last_seq', self.state.get('seq')) or 0
        self.replay_events()
        self.lock = threading.Lock()
        self.state_lock = threading.RLock()
        self.buf = ''           # output of the current attempt
        self.scanned_lines = 0  # lines of buf that the reader scanned (detect_prompt)
        self.consumed = 0       # buffer length when the last prompt was answered
        self.two_lines = False  # the last answer had a second line, for a prompt after that one
        self.last_output = now()
        self.stop_requested = False
        self.switching = False  # a switch of the chat account stops the runner (take_switch)
        self.restart_now = False
        self.failed_sends = set()  # (prompt id, qid) of answers whose write failed, logged once
        self.claim_read = None  # (prompt id, time): the last queue read of a prompt
        self.proc = None
        self.run_tmp = None     # the temp folder of the runner: its shims and its state root
        self.last_draft = None  # output offset of the draft whose copies were last written
        self.created_document = None  # result path that the runner reported in this attempt
        # the loss checks of survive.py: what to watch, and whether a loss ended the run
        self.watching = self.lost = self.unwritable = self.flow_lost = False
        self.flow_file = self.git_dir = self.run_cwd = None
        self.checkouts = set()
        self.loss_checked = 0
        self.log = open(self.sdir / 'output.log', 'a', encoding='utf-8')
        # milestones: one event per step start (with its model), task done and commit
        self.sel_lines = None   # lines of a selection JSON printed under its own header
        self.prev_raw = None    # the last timestamped line, without its timestamp (wrap rule)
        self.columns = None     # COLUMNS of the runner's environment: it sets the wrap width
        self.warn_pending = None  # (text, time) of a router warning that waits for its reason
        self.warn_lock = threading.Lock()  # the reader and the attempt loop both flush it
        self.step = None        # the section running now, announced once its model is known
        self.plan_path = None   # the plan file progress is read from (worktree copy or repo)
        self.plan_tasks = []    # [(title, done, total)] from the last progress read
        self.complete = None    # titles of finished tasks; None until the first read
        self.done_pending = []  # finished tasks waiting for their commit
        self.head = None        # last commit already reported
        self.head_where = None  # the checkout self.head belongs to
        self.stalled = False
        self.findings = None    # plan review findings being read, None outside that block
        self.problems, self.problems_back = None, False  # scan_draft_problems
        self.epic_problems = None  # scan_epic_problems: None outside its list
        self.state.setdefault('task_log', {})
        self.router_mark = None  # (agrouter.log path, size) when a codex step started
        self.limit_tail = 0     # wrapped lines a limit diagnostic may still have
        # the tool whose login, or whose network, failed the last attempt (classify)
        self.refused_login = self.cut_off = None
        # a restored limit that the new runner has not come to yet: its start lines do not end it
        self.limit_kept = bool(self.restored and self.state.get('limit'))
        try:
            self.setup = model_setup(self.meta['repo'], self.meta.get('cli_args'),
                                     self.meta.get('executor'), self.meta.get('mode'))
        except Exception:  # never let the model-source label stop a run
            self.setup = None

    def register(self):
        """Record this supervisor (its pid and start token) in state.json under register_lock.

        False, with nothing written, when another live supervisor registered first: after a
        launch that a kill stopped, its orphan supervisor and the one of the rerun may both
        start, and only one of them runs the session.
        """
        with register_lock(self.sdir):
            disk = read_json(self.sdir / 'state.json', {}) or {}
            pid = disk.get('pid')
            if pid and pid != os.getpid() and not common.owner_gone(pid, disk.get('pid_token')):
                return False
            self.state['pid_token'] = common.own_token()
            self.save()
        return True

    def save(self):
        with self.state_lock:
            self.state['updated'] = now()
            write_json(self.sdir / 'state.json', self.state)

    def replay_events(self):
        """Put back the events that a kill left only in events.jsonl (logged, state not saved):
        into the 40-entry buffer, with seq and last_seq at the newest of them."""
        logged = tail_run(self.sdir / 'events.jsonl', self.state['seq'])
        missing = [e for e in logged if isinstance(e.get('seq'), int)
                   and e['seq'] > self.state['seq']]
        if missing:
            self.state['events'] = (self.state['events'] + missing)[-40:]
            self.state['seq'] = missing[-1]['seq']
        self.state['last_seq'] = self.state['seq']

    def event(self, kind, **data):
        if self.state.get('network'):  # a wait for the network: progress ends it
            self.note_progress(kind)
        if kind in ('done', 'failed', 'stopped'):
            self.state['ended'] = now()
        if kind not in WAIT_QUIET:
            self.last_news = now()
        with self.state_lock:
            seq = self.state['seq'] + 1
            ev = {'seq': seq, 't': time.strftime('%H:%M:%S'), 'kind': kind, **data}
            # the full timeline first: a chat that reattaches after hours catches up from here,
            # and a kill before the save below loses no event (replay_events puts it back)
            append_jsonl(self.sdir / 'events.jsonl', ev)
            common.crash_point('event.logged')
            self.state['seq'] = self.state['last_seq'] = seq
            self.state['events'] = (self.state['events'] + [ev])[-40:]
            self.save()

    def worktree_mode(self):
        argv = self.meta['argv']
        if '--worktree' in argv:
            return 'flag'
        cfg = runner_settings(cli_config_paths(self.meta['repo']))
        return 'config' if is_true(cfg.get('use_worktree')) else None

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
        paths = [cli_config_paths(None)[0], wt / '.ralphex/config']
        if mode == 'config' or is_true(runner_settings(paths).get('use_worktree')):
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

    def runner_env(self):
        """The environment of the runner: no host session variable, and no path of the real
        state folder or session, so no command of a task can reach them by a variable.

        AUTOPILOT_STATE_DIR names a throwaway folder (unset would give the live default). The
        shims are beside it and are written again for each attempt.
        """
        env = hostenv.clean_env()
        if self.run_tmp is None:
            self.run_tmp = Path(tempfile.mkdtemp(prefix='autopilot-run-'))
        bindir = write_shims(self.sdir, self.run_tmp / 'bin')
        env['PATH'] = str(bindir) + os.pathsep + env.get('PATH', '')
        env['AUTOPILOT_STATE_DIR'] = str(common.make_dirs(self.run_tmp / 'state'))
        # a driver command of a task never reads or writes the mirror of a real repository
        env['AUTOPILOT_MIRROR_FENCE'] = str(self.run_tmp)
        env.pop('AUTOPILOT_SESSION', None)
        return env

    def remove_runner_folder(self):
        """Remove the temp folder that runner_env made: the last step of the supervisor."""
        if self.run_tmp is not None:
            shutil.rmtree(self.run_tmp, ignore_errors=True)
            self.run_tmp = None

    def spawn(self):
        # no host session variable reaches the runner or its nested claude/codex children
        env = self.runner_env()
        env['VISUAL'] = env['EDITOR'] = 'autopilot-editor'
        env['NO_COLOR'] = '1'
        self.columns = env.get('COLUMNS')
        env['PYTHONUTF8'] = '1'
        env['AUTOPILOT_PYTHON'] = sys.executable
        kwargs = {} if common.WINDOWS else {'start_new_session': True}
        if common.WINDOWS:
            # no console window: a closed window would stop the run; the children share the hidden console
            kwargs['creationflags'] = subprocess.CREATE_NEW_PROCESS_GROUP | common.CREATE_NO_WINDOW
        cwd, argv = self.launch()
        self.run_cwd = cwd
        self.watch_checkout(cwd)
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
        # marked before the start: a kill before the pid is saved makes a resume look for it
        self.state.update(child_pid=None, child_token=None, spawning=True)
        self.save()
        self.proc = subprocess.Popen(**command_kwargs(argv), cwd=cwd, env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, **kwargs)
        common.crash_point('proc.runner.spawned')
        self.state.update(child_pid=self.proc.pid, spawning=False)
        # saved at once: a kill from here on leaves a recorded runner that a resume can stop
        self.save()
        threading.Thread(target=self.reader, daemon=True).start()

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

    def attempt(self):
        with self.state_lock:  # read_line counts only the lines of the current attempt
            self.state['attempt'] += 1
            self.scanned_lines = 0
        with self.lock:
            self.buf, self.consumed, self.two_lines = '', 0, False
        # a prompt of the previous process is gone with it: never answer it into the new one
        stale = self.state.get('waiting')
        self.state['waiting'] = None
        self.last_draft = None
        self.created_document = None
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
        common.crash_point('proc.runner.started')
        self.state['child_token'] = common.process_token(self.proc.pid)
        self.state['status'] = 'running'
        self.event('started', attempt=self.state['attempt'])
        if self.head is None:
            self.plan_progress()
            self.new_commits()
        checked = now()
        while self.proc.poll() is None:
            if self.check_loss():
                break
            self.process_inbox()
            self.flush_warning(after=WARNING_HOLD_S)  # a quiet runner after a warning
            if self.switching:  # the runner stops: no prompt, no answer and no wake line of it
                time.sleep(0.2)
                continue
            prompt = self.detect_prompt()
            if prompt:
                self.handle_prompt(prompt)
            self.check_deadline()
            if now() - checked >= PROGRESS_S:
                if self.check_loss(force=True):  # before the progress writes the state
                    break
                checked = now()
                self.track_progress()
                self.check_wake()
                self.record_router_pids()
            time.sleep(0.2)
        time.sleep(0.3)  # let the reader drain
        if self.check_loss(force=True, ended=self.proc.returncode == 0):
            return self.proc.returncode
        self.track_progress()
        # a crashed attempt must not leave a pending task for the next attempt's first commit
        self.end_waits(fire_stop=False)
        self.announce_step(timed_out=True)
        self.step = None
        return self.proc.returncode

    def classify(self):
        with self.lock:
            lines = [clean_line(l) for l in self.buf.splitlines()[-80:]]
        lines = [l for l in lines if l]
        failed = next((l for l in reversed(lines) if FAILED_FOOTER_RE.match(l)), None)
        err = failed or next((l for l in reversed(lines) if ERROR_RE.search(l)), None) \
            or next((l for l in reversed(lines) if EXIT_RE.search(l)), None)
        err = err or (lines[-1] if lines else 'exited without output')
        text = '\n'.join(lines[-30:])
        # before `fatal`, which has "authentication": a login that stopped working pauses the
        # run. The error is fixed text: the lines of the runner can hold an account name
        section = self.state.get('section')
        # in an external review each step that is not Claude's is the reviewer's
        reviewer = self.state.get('phase') == 'external review' \
            and not (section or '').startswith('claude')
        self.refused_login = loginwait.failed_tool(
            lines, 'codex' if reviewer or self.codex_step(section) else 'claude')
        if self.refused_login:
            return 'login', f'the {self.refused_login} login does not work'
        self.cut_off = netwait.failed_tool(lines)
        if self.cut_off:
            return 'network', netwait.error_text(self.cut_off)
        if FATAL_RE.search(text):
            return 'fatal', err
        # a runner that failed before it came to a restored limit did not fail because of it
        kept, self.limit_kept = self.limit_kept, False
        if (self.state.get('limit') and not kept) or STRONG_LIMIT_RE.search(text):
            limit_line = (self.state.get('limit') or {}).get('message')
            return 'limit', limit_line or err
        return 'transient', err

    def run(self):
        self.save()
        # Registered first, then checked: either flow stop sees this session, or the session
        # sees the stop. This holds when the launcher was interrupted and holds no flow lock.
        problem = launch_problem(self.meta.get('flow'))
        self.start_watch()
        if problem:
            self.state['status'] = 'stopped'
            self.state['last_error'] = problem
            log_decision(self.sdir, kind='decision', by='autopilot',
                         text='did not start the runner', reason=problem)
            self.event('stopped', reason=problem)
            return
        if decidelaunch.is_decide(self.meta):
            return self.run_decide()  # one attempt of a decision model (supervisor/decision.py)
        self.report_restored()
        if not self.wait_restored_limit() or not self.wait_restored_login() \
                or not self.wait_restored_network():
            return
        max_restarts = int(self.meta.get('max_restarts', 5))
        streak, last_sig = 0, None
        while True:
            if self.check_loss(force=True):
                return  # a loss that ended the run: it is reported, and nothing starts
            if self.take_stop():  # no runner starts after a stop that waits in the inbox
                self.state['status'] = 'stopped'
                self.report_stop(self.state.get('stopped_after'))
                return
            rc = self.attempt()
            if self.lost:
                return
            if isinstance(rc, ResumeBlocked):
                self.state['status'] = 'failed'
                self.state['last_error'] = str(rc)
                log_decision(self.sdir, kind='recovery', by='autopilot',
                             text=f'{RESUME_LOST}{rc}',
                             reason='a restart would redo finished tasks')
                self.event('failed', error=str(rc), category='fatal',
                           reason='restarting would lose the progress on the run branch')
                return
            self.state['exit_code'] = rc
            if self.switching:
                self.process_inbox()  # a stop that the user sent while the runner stopped
            if self.stop_requested:
                self.state['status'] = 'stopped'
                self.report_stop(self.state.get('stopped_after'))
                return
            if self.switching:
                return  # no end status: a new supervisor restores this state (restore.py)
            if rc == 0:
                self.clean_draft(self.created_document)
                self.state['status'] = 'done'
                self.state['waiting'] = None
                self.event('done', plan_file=self.state.get('plan_file'),
                           epic_file=self.state.get('epic_file'))
                return
            if self.restart_now:
                self.restart_now = False
                continue
            category, err = self.classify()
            self.state['last_error'] = err
            if category == 'network':
                if self.wait_out_network(self.cut_off):
                    continue
                return
            with self.lock:
                recent = '\n'.join(self.buf.splitlines()[-60:])
            # a login error names its tool: the one of Claude never skips the review
            codex_down = self.refused_login == 'codex' if self.refused_login \
                else CODEX_DOWN_RE.search(recent)
            if self.state.get('phase') == 'external review' and codex_down \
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
            why = None  # why no other tool takes over from a logged-out Claude
            if self.meta.get('executor') == 'claude' and category != 'limit' \
                    and self.state.get('phase') != 'external review' \
                    and CLAUDE_DOWN_RE.search('\n'.join(clean_line(l) for l in recent.splitlines())):
                cfg = runner_settings(cli_config_paths(self.meta['repo']))
                codex = review_capability(self.meta['repo'], cfg)['codex_executor']
                blocker = codex_fallback_blocker(self.meta['repo'], cfg, self.meta['argv'])
                if codex['usable'] and not blocker:
                    argv = codex_fallback_args(self.meta['argv'],
                                               runner_has_design(self.meta['argv'][0]) is not False)
                    executor, command = runner_of(self.meta['repo'], argv)
                    changed = resumematch.executor_change(self.meta, executor, command)
                    # all three: the next resume compares this command, not the Claude one
                    self.meta.update(argv=argv, executor=executor, runner_command=command)
                    write_json(self.sdir / 'session.json', self.meta)
                    self.state.update({'waiting': None, 'model': None, 'phase': None})
                    log_decision(self.sdir, kind='recovery', by='autopilot',
                                 text='Claude unavailable: restarted with the Codex executor; '
                                      'phase models reset to routing', reason=err)
                    log_decision(self.sdir, kind='recovery', by='autopilot',
                                 text=resumematch.EXECUTOR_CHANGED, reason=changed)
                    self.state['restarts'].append({'t': time.strftime('%H:%M:%S'), 'error': err,
                                                   'category': 'executor-fallback', 'exit_code': rc})
                    self.event('restart', error=err, category='executor-fallback', delay_s=0,
                               restart=len(self.state['restarts']), executor='codex')
                    continue
                reason = blocker if codex['usable'] else codex['reason']
                why = f'Claude unavailable; Codex fallback unavailable: {reason}'
                if category != 'login':  # a login that stopped working waits for the user
                    self.state['status'] = 'failed'
                    log_decision(self.sdir, kind='recovery', by='autopilot', text=why, reason=err)
                    self.event('failed', error=err, category='fatal', exit_code=rc, reason=why)
                    return
            if category == 'login':
                if self.wait_out_login(self.refused_login, why):
                    continue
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
        """Sleep while serving the inbox; False when a stop or an account switch arrived."""
        end = now() + delay
        while now() < end:
            if self.check_loss():
                return False
            self.process_inbox()
            if self.stop_requested:
                self.state['status'] = 'stopped'
                self.report_stop(self.state.get('stopped_after'))
                return False
            if self.switching:
                return False
            self.check_wake()
            time.sleep(0.5)
        return True
