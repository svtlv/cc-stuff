"""Exercise the autopilot driver against a fake plan runner CLI."""
import contextlib
import json
import re
import os
import shlex
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import temp_home  # noqa: E402,F401  (before the driver: no test reads the real home)
import autopilot_ready  # noqa: E402
from autopilot_driver import (  # noqa: E402
    capabilities, common, docsconfig, events, grouped, ini, patterns, place, plancheck, report,
    supervisor, timing, updates, wake, watch, worktree)


def prepare_worktree(repo, plan, cli_args, path=None, baseline=None):
    """The Git steps of run --new-worktree with no journal and no lock (each step runs do,
    unless its check finds the effect): the worktree move without a session."""
    def step(name, do, check=None):
        found = check() if check else None
        return do() if found is None or found is False else found

    branch = place.plan_branch({'argv': ['ralphex', *cli_args], 'target': str(plan)})
    return place.move_to_worktree(step, repo, branch,
                                  place.worktree_plan(repo, plan, branch, path, baseline),
                                  contextlib.nullcontext)


def python_tool(path, source):
    """An executable fixture on POSIX, a Python + CMD pair on Windows."""
    if os.name == 'nt':
        script = path.with_suffix('.py')
        script.write_text(source, encoding='utf-8')
        command = path.with_suffix('.cmd')
        with command.open('w', encoding='utf-8', newline='') as handle:
            handle.write(f'@echo off\r\n"{sys.executable}" -X utf8 "{script}" %*\r\n'
                         'exit /b %ERRORLEVEL%\r\n')
        return command
    path.write_text(f'#!{sys.executable}\n' + source, encoding='utf-8')
    path.chmod(0o755)
    return path


def fake_ssh(fakebin, remote):
    """An `ssh` that serves every repository from the bare folder remote; the env for git."""
    python_tool(fakebin / 'ssh', textwrap.dedent(f'''\
        import subprocess, sys
        if sys.argv[1] == '-G':
            print('hostname ' + sys.argv[-1].split('@')[-1])
            sys.exit(0)
        service = sys.argv[-1].split()[0].replace('git-', '', 1)
        sys.exit(subprocess.call(['git', service, {str(remote)!r}]))
        '''))
    script = fakebin / ('ssh.py' if os.name == 'nt' else 'ssh')
    command = shlex.join([Path(sys.executable).as_posix(), script.as_posix()])
    return {'GIT_SSH_COMMAND': command, 'GIT_SSH_VARIANT': 'ssh'}


FAKE = textwrap.dedent('''\
    import os, subprocess, sys
    from pathlib import Path
    sys.path.insert(0, os.environ['AUTOPILOT_DRIVER_DIR'])
    import autopilot_driver.cli  # noqa: F401
    args = [a for a in sys.argv[1:] if a != '--no-color']
    if args == ['--version']:
        print('ralphex v1.7.0-windows.4'); sys.exit(0)
    if os.environ.get('FAKE_STARTS'):
        # one line for each start: its command, its account folders, its process, the time, and
        # the runners that started before it and still live
        import json, time
        from autopilot_driver import common
        log = Path(os.environ['FAKE_STARTS'])
        before = log.read_text(encoding='utf-8').splitlines() if log.exists() else []
        before = [json.loads(s) for s in before]
        with log.open('a', encoding='utf-8') as fh:
            fh.write(json.dumps({
                'argv': sys.argv, 'cwd': os.getcwd(), 'pid': os.getpid(),
                'token': common.own_token(), 'at': time.time(),
                'account': {k: os.environ.get(k) for k in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME')},
                # a conversation file that is in the Claude folder of this start, or not
                'carried': os.path.isfile(os.path.join(
                    os.environ.get('CLAUDE_CONFIG_DIR', ''), os.environ.get('FAKE_CARRIED', ''))),
                'alive': [s['pid'] for s in before
                          if not common.owner_gone(s['pid'], s['token'])]}) + '\\n')
    def out(s, end='\\n'):
        sys.stdout.write(s + end); sys.stdout.flush()
    def gate(name='FAKE_GATE'):
        # a test that sets FAKE_GATE decides when the run goes on: no race on a slow machine
        import time
        path, end = os.environ.get(name), time.time() + 90
        while path and not os.path.exists(path) and time.time() < end:
            time.sleep(0.05)
    def line():
        return sys.stdin.readline().strip()
    def ask(question, options):
        # like the runner's AskQuestion: fzf (the driver's shim) says "no match", then stdin
        import shutil
        p = subprocess.run([shutil.which('fzf'), '--prompt', question + ': ', '--height', '10'],
                           input='\\n'.join(options + ['Other (type your own answer)']) + '\\n',
                           text=True, capture_output=True)
        assert p.returncode == 1, p.returncode
        out('Enter your answer: ', end='')
        return line()
    def review(plan, noun='plan', file='plan', question='Review the plan before implementation?'):
        # the runner's review loop (plan_review_phase.go): reviewer, findings, revision, then the
        # question again. A design review has its own question, noun and file; the round header
        # and the findings line say "plan review" for both
        for rnd in (1, 2):
            pick = ask(question, ['External reviewer', 'Same agent', 'Skip review'])
            out('REVIEWER: ' + pick)
            if pick == 'Skip review':
                out('[26-01-01 10:00:03] %s review skipped' % noun); return
            out('\\n--- plan review round %d ---\\n' % rnd)
            if rnd == 2:
                out('[26-01-01 10:00:04] %s review found no issues' % noun); return
            out('[26-01-01 10:00:03] plan review findings:')
            out('[26-01-01 10:00:03]   1. CRITICAL: Task 1 - no test step')
            out('[26-01-01 10:00:03]   2. MINOR: Overview - wording')
            out('[26-01-01 10:00:03]   3. MAJOR: Task 1 - wrong path src/a.py, the file')
            out('[26-01-01 10:00:03]   is src/b.py')
            picked = ask('Which findings should be applied?', ['All findings', 'None'])
            out('SELECTED: ' + picked)
            if picked == 'None':
                out('[26-01-01 10:00:03] no findings selected, %s left unchanged' % file); return
            out('[26-01-01 10:00:03] applying selected findings to the %s...' % file)
            plan.write_text(plan.read_text() + '- [ ] test it\\n')
            out('[26-01-01 10:00:04] %s revised' % noun)
            if noun == 'design':  # the format check of the revised epic warns only
                out('[26-01-01 10:00:04] warning: epic format: Story 2 names no files')
    def edit():
        # Interactive review: like the runner, resolve the editor, then execx adds "cmd /C" for
        # a .cmd path
        import shutil
        tmp = Path('edit-tmp.md'); tmp.write_text('x')
        editor = shutil.which(os.environ['VISUAL'])
        argv = [editor, str(tmp)]
        if editor.lower().endswith(('.cmd', '.bat')):
            argv = ['cmd', '/C'] + argv
        subprocess.run(argv, check=True)
        out('[26-01-01 10:00:02] EDITED: ' + tmp.read_text().splitlines()[0]); tmp.unlink()
    def start_story(epic):
        # finishDesign of main.go: the command of the first story, then the start question
        out('start a story: ralphex --story=1 ' + epic)
        out('ANSWER-START: ' + ask('Start the first story now?', ['Start now', 'Stop here']))
    if os.environ.get('FAKE_FATAL'):
        out('error: unknown flag --bogus'); sys.exit(2)
    if os.environ.get('FAKE_MODE') == 'claude-down' and '--codex' not in args:
        out('--- task iteration 1 ---')
        out('ERROR: claude execution: Not logged in. Run claude auth login')
        sys.exit(1)
    if os.environ.get('FAKE_MODE') == 'claude-down' and args[0] != '--plan':
        out('CODEX-FALLBACK: ' + ' '.join(args))
        plan = Path(args[0]); plan.write_text(plan.read_text().replace('- [ ]', '- [x]'))
        sys.exit(0)
    if args[0] == '--plan':
        out('--- plan iteration 1 ---')
        out('agrouter: selection: {"cli":"claude","model":"claude-opus-5-5","effort":"high"}')
        # like the runner: exec.LookPath("fzf") (PATHEXT finds fzf.cmd on Windows), then
        # start the resolved file directly, with no shell (Go's os/exec, not cmd /C)
        import shutil
        p = subprocess.run([shutil.which('fzf'), '--prompt', 'Which cache backend?: ', '--height', '10'],
                           input='Redis\\nIn-memory, local\\nOther (type your own answer)\\n',
                           text=True, capture_output=True)
        assert p.returncode == 1, p.returncode
        out('Enter your answer: ', end='')
        out('[26-01-01 10:00:00] ANSWER: ' + line())
        while True:
            out('\\n━━━ Plan Draft ━━━\\n# Plan: cache\\n### Task 1: add\\n- [ ] do it\\n━━━━━━━━━━━━━━━━━━\\n')
            out('Review the plan draft')
            for i, o in enumerate(['Accept', 'Revise', 'Interactive review', 'Reject'], 1):
                out(f'  {i}) {o}')
            out('Enter number (1-4): ', end='')
            pick = line()
            if pick == '2':
                out('\\nEnter revision feedback: ', end='')
                out('[26-01-01 10:00:01] FEEDBACK: ' + line())
                continue
            if pick == '3':
                edit()
                continue
            break
        plan = Path(os.environ.get('FAKE_PLAN_PATH', 'docs/plans/cache.md'))
        plan.parent.mkdir(parents=True, exist_ok=True)
        plan.write_text('### Task 1: add\\n- [ ] do it\\n')
        if os.environ.get('FAKE_MODE') == 'plan-review':
            review(plan)
        out('\\nplan creation completed in 1s, created ' + plan.as_posix())
        out('Continue with plan implementation? [y/N]: ', end='')
        out('ANSWER-CONTINUE: ' + line())
        sys.exit(0)
    if args[0] == '--design':
        # ralphex runDesign (v1.7.0-windows.8): the creation (its sections are plan iterations,
        # pkg/status/section.go), the epic, its review in the same session, then main.go prints
        # the result line and asks the start question. No "design review completed" line here
        out('ARGS: ' + ' '.join(args))
        out('--- plan iteration 1 ---')
        if os.environ.get('FAKE_MODE') != 'design':
            gate()  # a test that sets FAKE_GATE keeps the session alive until the gate file is there
            sys.exit(0)
        out('[26-01-01 10:00:00] ANSWER: ' + ask('Which cache backend?', ['Redis', 'In-memory']))
        # the first draft has check problems: the runner sends them back to its own session
        out('--- plan iteration 2 ---')
        out('[26-01-01 10:00:01] design draft has check problems, sending them back to the '
            'session (1 of 2)')
        out('[26-01-01 10:00:01] - Story 1 has no Done when')
        n, problems = 3, ['Story 2 names no files', 'the epic has no title']
        while True:
            out('--- plan iteration %d ---' % n)
            if problems:  # askDraftReview: the problems that are left, before the draft
                out('[26-01-01 10:00:02] design draft still has check problems:')
                for problem in problems:
                    out('[26-01-01 10:00:02] - ' + problem)
            out('[26-01-01 10:00:02] design draft ready for review')
            out('\\n━━━ Design Draft ━━━\\n# Epic: cache\\n### Story 1: add\\n- scope: x\\n'
                '━━━━━━━━━━━━━━━━━━\\n')
            out('Review the design draft')
            for i, o in enumerate(['Accept', 'Revise', 'Interactive review', 'Reject'], 1):
                out(f'  {i}) {o}')
            out('Enter number (1-4): ', end='')
            pick = line()
            if pick == '4':
                out('[26-01-01 10:00:02] design rejected by user')
                out('error: design creation: user rejected the design'); sys.exit(1)
            if pick not in ('2', '3'):
                break
            if pick == '2':
                out('\\nEnter revision feedback: ', end='')
                out('[26-01-01 10:00:02] FEEDBACK: ' + line())
            else:
                edit()
            n, problems = n + 1, []
        out('[26-01-01 10:00:03] draft accepted, writing the epic...')
        epic = Path('docs/designs/20261210-cache.md')
        epic.parent.mkdir(parents=True, exist_ok=True)
        epic.write_text('# Epic: cache\\n### Story 1: add\\n- scope: x\\n')
        # writeEpic prints the path of the epic store (absolute in the real runner)
        written = str(epic.resolve()) if os.environ.get('FAKE_EPIC_PATH') == 'absolute' \\
            else epic.as_posix()
        out('[26-01-01 10:00:03] design epic written: ' + written)
        out('[26-01-01 10:00:03] design creation completed')
        review(epic, 'design', 'epic', 'Review the design before planning?')
        out('\\ndesign creation completed in 1s, created ' + epic.as_posix())
        start_story(epic.as_posix())
        sys.exit(0)
    if args[0] == '--design-review':
        # ralphex reviewDesign (main.go): the review loop, the end line, then the start question
        out('ARGS: ' + ' '.join(args))
        if os.environ.get('FAKE_MODE') != 'design':
            out('--- plan review round 1 ---')
            gate()
            sys.exit(0)
        review(Path(args[1]), 'design', 'epic', 'Review the design before planning?')
        out('\\ndesign review completed in 1s')
        start_story(args[1])
        sys.exit(0)
    if args[0] == '--plan-review':
        out('ARGS: ' + ' '.join(args))
        review(Path(args[1]))
        out('\\nplan review completed in 1s')
        out('Continue with plan implementation? [y/N]: ', end='')
        out('ANSWER-CONTINUE: ' + line())
        sys.exit(0)
    mode = os.environ.get('FAKE_MODE', '')
    if mode == 'gated':
        # one task that waits for the test, then does its plan and commits
        plan = Path(args[0])
        out('--- task iteration 1 ---')
        gate()
        out('[26-01-01 10:00:09] after the gate')
        plan.write_text(plan.read_text().replace('- [ ]', '- [x]'))
        subprocess.run(['git', 'add', '-A'], check=True, capture_output=True)
        subprocess.run(['git', 'commit', '-q', '-m', 'Task 1: gated'], check=True,
                       capture_output=True)
        sys.exit(0)
    if mode == 'commit':
        # a run that does every task of its plan and commits the work, as the runner does
        plan = Path(args[0])
        out('--- task iteration 1 ---')
        out('[26-01-01 10:00:00] Task 1: ' + plan.stem)
        plan.write_text(plan.read_text().replace('- [ ]', '- [x]'))
        Path('src').mkdir(exist_ok=True)
        Path('src', plan.stem + '.py').write_text('done = True\\n')
        subprocess.run(['git', 'add', '-A'], check=True, capture_output=True)
        subprocess.run(['git', 'commit', '-q', '-m', 'Task 1: ' + plan.stem], check=True,
                       capture_output=True)
        sys.exit(0)
    if mode == 'gates':
        # a run that the test leads: each task and each review round ends when its gate, a file
        # in FAKE_GATES, is there. The wait prints nothing: the runner outlives its supervisor.
        # A file `limit` there ends one wait as a usage limit that resets after that many seconds.
        import datetime, time
        def wait_gate(name):
            for _ in range(6000):
                if Path(os.environ['FAKE_GATES'], name).exists():
                    return
                limit = Path(os.environ['FAKE_GATES'], 'limit')
                if limit.exists():
                    when = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(
                        seconds=int(limit.read_text()))
                    limit.unlink()
                    out("agrouter: You've hit your limit; weekly subscription quota exhausted; "
                        'resets at ' + when.strftime('%Y-%m-%dT%H:%M:%SZ'))
                    out('error: detected "You' + "'" + 've hit your limit" in claude output')
                    sys.exit(1)
                time.sleep(0.05)
            sys.exit(3)  # the test is gone
        def section(name):
            out('--- ' + name + ' ---')
            out('agrouter: selection: {"cli":"claude","model":"claude-opus-5-5","effort":"high"}')
        plan, n = Path(args[0]), 0
        while '- [ ] ' in plan.read_text(encoding='utf-8'):
            n += 1
            section('task iteration %d' % n)
            box = plan.read_text(encoding='utf-8').split('- [ ] ', 1)[1].splitlines()[0]
            wait_gate(box)
            text = plan.read_text(encoding='utf-8')
            plan.write_text(text.replace('- [ ] ' + box, '- [x] ' + box), encoding='utf-8')
            Path(box + '.txt').write_text(box, encoding='utf-8')
            subprocess.run(['git', 'add', '-A'], check=True, capture_output=True)
            subprocess.run(['git', 'commit', '-q', '-m', 'work: ' + box], check=True,
                           capture_output=True)
        for name in ('claude review 1', 'claude review 2'):
            section(name)
            wait_gate(name)
        sys.exit(0)
    if mode in ('review', 'review-later'):
        import signal, time
        if '--external-review-tool=none' in args:
            out('ARGS-NONE'); sys.exit(0)
        broke = []
        if hasattr(signal, 'SIGQUIT'):
            signal.signal(signal.SIGQUIT, lambda *a: broke.append(1))
        out('--- task iteration 1 ---')
        time.sleep(3 if mode == 'review-later' else 0.2)
        out('--- codex iteration 1 ---')
        for _ in range(100):
            if broke:
                out('[26-01-01 10:00:00] manual break requested, external review terminated early')
                break
            time.sleep(0.1)
        out('--- review 2 ---'); sys.exit(0)
    if mode == 'codex-down':
        if '--external-review-tool=none' in sys.argv:
            out('ARGS-NONE'); sys.exit(0)
        out('--- codex iteration 1 ---')
        out('[26-01-01 10:00:00] ERROR: codex: exec: "codex": executable file not found in $PATH')
        sys.exit(1)
    if mode == 'codex-banner':
        out('--- task iteration 1 ---')
        out('[26-01-01 10:00:00] model: gpt-6.1-sol')
        out('[26-01-01 10:00:00] reasoning effort: high')
        out('[26-01-01 10:00:01] Task 1: working')
        import time; time.sleep(1.5)
        out('agrouter: selection: {"cli":"claude","model":"claude-opus-5-5","effort":"medium"}')
        out('--- claude evaluating codex findings ---')
        time.sleep(1.5)
        sys.exit(0)
    if mode == 'milestones':
        import time
        plan = Path(args[0])
        def done(*boxes):
            text = plan.read_text()
            for b in boxes:
                text = text.replace('- [ ] ' + b, '- [x] ' + b)
            plan.write_text(text)
        def commit(msg):
            subprocess.run(['git', 'add', '-A'], check=True, capture_output=True)
            subprocess.run(['git', 'commit', '-q', '-m', msg], check=True, capture_output=True)
        out('--- task iteration 1 ---')
        # the real runner prints the selection header and its JSON on separate lines
        out('[26-01-01 10:00:00] agrouter: selection:')
        out('[26-01-01 10:00:00] {"cli":"claude","model":"claude-opus-5-5","effort":"xhigh"}')
        Path('src').mkdir(exist_ok=True)
        Path('src/cache.py').write_text('x = 1\\ny = 2\\n')
        gate(); time.sleep(1.2); done('a', 'b'); commit('Task 1: one'); time.sleep(1.5)
        gate('FAKE_GATE_2')  # a test that stops the run after task 1 keeps it closed
        out('--- task iteration 2 ---')
        # routing fails: agrouter warns, then its selection says what fell back, wrapped at spaces
        out("[26-01-01 10:00:01] agrouter: warning: Classifier routing failed at the classify stage")
        out("[26-01-01 10:00:01] (classifier_timeout); model and effort fall back to claude defaults")
        out('[26-01-01 10:00:01] agrouter: selection:')
        import json, textwrap as tw
        sel = json.dumps({'cli': 'claude', 'model': None, 'effort': None,
                          'reason': {'code': 'classifier_timeout', 'stage': 'classify',
                                     'message': 'Model routing timed out'},
                          'fallback': {'action': 'child_defaults', 'fields': ['model', 'effort'],
                                       'message': "Model and effort fall back to the child's defaults"},
                          'effective': {'model': {'value': 'claude-opus-5-5',
                                                  'source': 'verified_child_default'},
                                        'effort': {'value': None, 'source': 'child_default_unknown',
                                                   'reason': {'code': 'default_not_reported'}}}},
                         separators=(',', ':'))
        for part in tw.wrap(sel, 60, break_long_words=False, break_on_hyphens=False):
            out('[26-01-01 10:00:01] ' + part)
        time.sleep(1.2); done('c'); commit('Task 2: two'); time.sleep(1.5)
        out('--- claude review 1 ---')
        out('agrouter: selection: {"cli":"claude","model":"claude-opus-5-5","effort":"high"}')
        time.sleep(1.2); Path('fix.txt').write_text('x'); commit('fix: review finding')
        time.sleep(1.5)
        sys.exit(0)
    if mode == 'env':
        from autopilot_driver import hostenv
        leaked = [k for k in ('CLAUDECODE', 'CODEX_SANDBOX', 'CODEX_THREAD_ID') if k in os.environ]
        out('LEAKED=' + ','.join(leaked))
        out('HOSTVARS=' + ','.join(hostenv.host_vars_in()))  # every session variable of the host
        out('KEPT=' + ','.join(hostenv.kept_account_vars()))  # kept account values, names only
        sys.exit(0)
    if mode == 'limit-wait':
        import time
        out('progress log: .ralphex/progress/progress-p.txt')  # a start line of the real runner
        out('--- task iteration 1 ---')
        out('[26-01-01 10:00:00] I am adding rate limit middleware to the API')
        out('[26-01-01 10:00:01] Task 1: add rate limiting')
        out("agrouter: You've hit your limit; weekly subscription quota exhausted; resets at 2099-01-01T00:00:00Z")
        out('[26-01-01 10:00:02] rate limit detected: "You' + "'" + 've hit your limit" in claude output, waiting 2s before retry...')
        time.sleep(2.5); gate()
        out("agrouter: You've hit your limit; weekly subscription quota exhausted; resets at 2099-01-01T00:00:00Z")
        out('[26-01-01 10:00:05] rate limit detected: "You' + "'" + 've hit your limit" in claude output, waiting 2s before retry...')
        time.sleep(2.5)
        out('[26-01-01 10:00:08] continuing the task after the wait')
        sys.exit(0)
    if mode in ('limit-exit', 'limit-long'):
        import datetime, time
        counter = Path(os.environ['FAKE_COUNTER'])
        n = int(counter.read_text()) if counter.exists() else 0
        counter.write_text(str(n + 1))
        if n == 0:
            secs = 2 if mode == 'limit-exit' else 36000
            when = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=secs))
            out("agrouter: You've hit your limit; weekly subscription quota exhausted; resets at "
                + when.strftime('%Y-%m-%dT%H:%M:%SZ'))
            out('error: detected "You' + "'" + 've hit your limit" in claude output')
            out("run 'claude /usage' for more information")
            sys.exit(1)
        out('--- task iteration 1 ---'); sys.exit(0)
    counter = Path(os.environ['FAKE_COUNTER'])
    n = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(n + 1))
    out('--- task iteration 1 ---')
    if n == 0:
        out('[26-01-01 10:00:00] ERROR: claude execution: signal: killed')
        out('Failed: 2026-01-01 10:00:01 (1s) - runner: task phase: killed'); sys.exit(1)
    plan = Path(args[0]); plan.write_text(plan.read_text().replace('- [ ]', '- [x]'))
    out('--- claude review 1 ---')
    out('[26-01-01 10:00:05] reviewing changes')
    sys.exit(0)
''')


class AutopilotDriver(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        autopilot_ready.hidden(self.repo)
        fake = base / ('fake-cli.py' if os.name == 'nt' else 'fake-cli')
        fake.write_text(f'#!{sys.executable}\n' + FAKE, encoding='utf-8')
        fake.chmod(0o755)
        self.fakebin = base / 'bin'
        self.fakebin.mkdir()
        for name in ('claude', 'codex'):
            python_tool(self.fakebin / name, textwrap.dedent('''\
                import json, os, sys
                if '--version' in sys.argv:
                    print('cli 0.169.0')
                elif 'auth' in sys.argv:
                    print(json.dumps({'loggedIn': os.environ.get('FAKE_CLAUDE_LOGIN', '1') == '1'}))
                elif 'login' in sys.argv:
                    sys.exit(0 if os.environ.get('FAKE_CODEX_LOGIN', '1') == '1' else 1)
                else:
                    print('No findings.')
                '''))
        self.env = dict(os.environ, AUTOPILOT_CLI=str(fake),
                        AUTOPILOT_STATE_DIR=str(base / 'state'), AUTOPILOT_BACKOFF='0',
                        AUTOPILOT_NO_ROUTER='1', AUTOPILOT_LIMIT_MIN='1', AUTOPILOT_CODEX_LOGIN_OK='1',
                        AUTOPILOT_LAUNCH_METHOD='popen',  # no test calls a real launchctl
                        AUTOPILOT_SLEEP_GUARD='off',  # no test holds a real power assertion
                        RALPHEX_CONFIG_DIR=str(base / 'no-runner-config'),
                        AGROUTER_CONFIG_DIR=str(base / 'no-router-config'),
                        AUTOPILOT_CONFIG=str(base / 'no-autopilot-config'),
                        AUTOPILOT_DRIVER_DIR=str(DRIVER.parent), PYTHONUTF8='1',
                        PATH=autopilot_ready.tool_path(
                            str(self.fakebin) + os.pathsep + os.environ['PATH']),
                        FAKE_COUNTER=str(base / 'counter'), AUTOPILOT_WAKE='off')
        # never type into the terminal the tests run in
        for var in ('ORCA_TERMINAL_HANDLE', 'TMUX', 'TMUX_PANE', 'WEZTERM_PANE', 'KITTY_WINDOW_ID',
                    'KITTY_LISTEN_ON', 'ITERM_SESSION_ID', 'CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID'):
            self.env.pop(var, None)

    def drive(self, *args, env=None):
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=self.repo,
                             env=env or self.env, capture_output=True, text=True,
                             encoding='utf-8', timeout=60)
        self.assertTrue(res.stdout.strip(), res.stderr)
        return json.loads(res.stdout.strip().splitlines()[-1])

    def wait(self, sid, since=0):
        return self.drive('wait', sid, '--timeout', '20', '--since', str(since))

    def until(self, sid, status, since=0):
        deadline = time.time() + 30
        while time.time() < deadline:
            rep = self.wait(sid, since)
            if rep['status'] == status:
                return rep
            since = rep['seq']
        self.fail(f'never reached {status}: {rep}')

    def hook(self, event, env, chat='chat-1'):
        res = subprocess.run([sys.executable, str(DRIVER), 'hook', event], cwd=self.repo, env=env,
                             input=json.dumps({'session_id': chat, 'cwd': str(self.repo)}),
                             capture_output=True, text=True, timeout=30)
        return json.loads(res.stdout) if res.stdout.strip() else None

    def test_wake_commands_for_typeable_terminals(self):
        tmux = wake.wake_argv({'kind': 'tmux', 'handle': '%3', 'bin': 'tmux', 'socket': '/s'}, 'hi')
        self.assertEqual(tmux, ['tmux', '-S', '/s', 'send-keys', '-t', '%3', '-l', 'hi', ';',
                                'send-keys', '-t', '%3', 'Enter'])
        self.assertEqual(wake.wake_argv({'kind': 'wezterm', 'handle': '7', 'bin': 'wezterm'}, 'hi'),
                         ['wezterm', 'cli', 'send-text', '--pane-id', '7', '--no-paste', 'hi\r'])
        self.assertEqual(wake.wake_argv({'kind': 'kitty', 'handle': '2', 'bin': 'kitty',
                                              'to': 'unix:/k'}, 'hi'),
                         ['kitty', '--to', 'unix:/k', '@', 'send-text', '--match', 'id:2', 'hi\r'])
        orca = wake.wake_argv({'kind': 'orca', 'handle': 'h1', 'bin': 'orca'}, 'hi')
        self.assertEqual(orca, ['orca', 'terminal', 'send', '--terminal', 'h1', '--text', 'hi', '--enter'])
        with unittest.mock.patch.dict(os.environ, {'TMUX_PANE': '%9', 'TMUX': '/tmp/sock,1,0'}), \
                unittest.mock.patch('shutil.which', return_value='/usr/bin/tmux'):
            self.assertEqual(wake.own_tab(), {'kind': 'tmux', 'handle': '%9',
                                                   'bin': '/usr/bin/tmux', 'socket': '/tmp/sock'})

    def start_run(self, mode):
        plan = self.repo / 'p.md'
        plan.write_text('### Task 1: a\n- [ ] a\n')
        env = dict(self.env, FAKE_MODE=mode)
        return self.drive('run', '--plan', 'p.md', env=env), env

    def state(self, sid):
        path = Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid / 'state.json'
        end = time.monotonic() + 5
        while True:
            try:
                return json.loads(path.read_text(encoding='utf-8'))
            except PermissionError:  # Windows: the supervisor replaces the file just now
                if time.monotonic() > end:
                    raise
                time.sleep(0.05)

    HOST_CHAT_VARS = {
        'CLAUDECODE': '1', 'CLAUDE_CODE_SESSION_ID': 'chat-1', 'CLAUDE_CODE_ENTRYPOINT': 'cli',
        'CLAUDE_CODE_MESSAGING_TOKEN': 'secret-message-token', 'ORCA_AGENT_SESSION_ID': 'orca-1',
        'ORCA_AGENT_SESSION_SPAWN_TOKEN': 'secret-spawn-token', 'CODEX_THREAD_ID': 'thread-1',
        'CODEX_SANDBOX': 'seatbelt', 'CODEX_SANDBOX_NETWORK_DISABLED': '1'}

    def run_from_a_chat(self, **extra):
        """A run started from a process that has the session variables of a chat."""
        env = dict(self.env, FAKE_MODE='env', **self.HOST_CHAT_VARS, **extra)
        (self.repo / 'p.md').write_text('### Task 1: a\n- [ ] a\n')
        start = self.drive('run', '--plan', 'p.md', env=env)
        rep = self.until(start['session'], 'done')
        meta = json.loads((Path(start['state_dir']) / 'session.json').read_text())
        return start, meta, Path(rep['log']).read_text()

    def test_a_token_login_keeps_its_value_and_shows_only_its_name(self):
        start, meta, log = self.run_from_a_chat(CLAUDE_CODE_OAUTH_TOKEN='secret-oauth-token')
        self.assertEqual(meta['launch']['host_vars'], [])
        self.assertEqual(meta['launch']['kept_account_vars'], ['CLAUDE_CODE_OAUTH_TOKEN'])
        self.assertIn('CLAUDE_CODE_OAUTH_TOKEN', meta['login_vars'])  # the names only
        self.assertIn('HOSTVARS=\n', log)
        self.assertIn('KEPT=CLAUDE_CODE_OAUTH_TOKEN\n', log)
        self.assertNotIn('secret-oauth-token', json.dumps(meta))

    def test_fallback_respects_read_only_codex_and_missing_credentials(self):
        (self.repo / '.ralphex').mkdir(exist_ok=True)
        (self.repo / '.ralphex/config').write_text('codex_sandbox = read-only\n')
        env = dict(self.env, FAKE_CLAUDE_LOGIN='0')
        err = self.drive('plan', '--desc', 'cache', env=env)['error']
        self.assertIn('codex_sandbox is read-only', err)
        self.assertFalse((Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions').exists())
        env = dict(env, FAKE_CODEX_LOGIN='0')
        env.pop('AUTOPILOT_CODEX_LOGIN_OK')
        err = self.drive('plan', '--desc', 'cache', env=env)['error']
        self.assertIn('claude is not logged in', err)
        self.assertIn('autopilot-setup', err)


class DoctorLaunch(unittest.TestCase):
    """`doctor --json` shows how the supervisors started and whether a sleep guard holds.

    Every test uses its own temporary state folder, passed as AUTOPILOT_STATE_DIR only to the
    command under test. No test reads or changes the real state folder.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = (base / 'repo').resolve()
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        self.state = base / 'state'
        self.env = dict(os.environ, AUTOPILOT_STATE_DIR=str(self.state), AUTOPILOT_NO_ROUTER='1',
                        AUTOPILOT_CONFIG=str(base / 'no-autopilot-config'),
                        RALPHEX_CONFIG_DIR=str(base / 'no-runner-config'),
                        AGROUTER_CONFIG_DIR=str(base / 'no-router-config'), PYTHONUTF8='1',
                        **autopilot_ready.NO_SANDBOX_CHECK)

    def add_session(self, name, launch=None, alive=True):
        """A session folder in the temporary state; alive takes this test process as its pid."""
        sdir = self.state / 'sessions' / name
        sdir.mkdir(parents=True)
        meta = {'kind': 'run', 'repo': str(self.repo), 'created_iso': '2026-12-06T10:00:00'}
        if launch is not None:
            meta['launch'] = launch
        (sdir / 'session.json').write_text(json.dumps(meta), encoding='utf-8')
        (sdir / 'state.json').write_text(
            json.dumps({'pid': os.getpid() if alive else None, 'status': 'running'}),
            encoding='utf-8')

    def test_no_secret_value_reaches_the_report(self):
        self.env['CLAUDE_CODE_OAUTH_TOKEN'] = 'secret-oauth-token'
        self.add_session('s-token', {'method': 'popen', 'label': '', 'host_vars': [],
                                     'kept_account_vars': ['CLAUDE_CODE_OAUTH_TOKEN']})
        res = subprocess.run([sys.executable, str(DRIVER), 'doctor', '--json'], cwd=self.repo,
                             env=self.env, capture_output=True, text=True, encoding='utf-8',
                             timeout=60)
        self.assertNotIn('secret-oauth-token', res.stdout)
        self.assertIn('CLAUDE_CODE_OAUTH_TOKEN', res.stdout)


class HostPortability(unittest.TestCase):
    def test_windows_review_skip_restarts_with_an_explicit_review_flag_replaced(self):
        for flags in (['--external-review-tool=codex'], ['--external-review-tool', 'custom']):
            with self.subTest(flags=flags), tempfile.TemporaryDirectory() as tmp:
                directory = Path(tmp)
                (directory / 'session.json').write_text(json.dumps({
                    'repo': tmp, 'argv': ['ralphex.exe', 'plan.md', *flags]}))
                sup = supervisor.Supervisor(directory)
                try:
                    sup.state['skip_external'] = True
                    sup.proc = unittest.mock.Mock(pid=42)
                    sup.proc.poll.return_value = None
                    with unittest.mock.patch.object(common, 'WINDOWS', True), \
                            unittest.mock.patch.object(common, 'kill_tree') as kill:
                        sup.break_external_review()
                    self.assertTrue(sup.restart_now)
                    kill.assert_called_once_with(42)
                    with unittest.mock.patch.object(common, 'WINDOWS', True), \
                            unittest.mock.patch.object(subprocess, 'CREATE_NEW_PROCESS_GROUP',
                                                       512, create=True), \
                            unittest.mock.patch.object(subprocess, 'Popen') as spawn, \
                            unittest.mock.patch.object(threading, 'Thread'):
                        spawn.return_value.pid = 4321  # spawn saves it
                        sup.spawn()
                    kwargs = spawn.call_args.kwargs
                    self.assertEqual(kwargs['args'],
                                     ['ralphex.exe', 'plan.md', '--external-review-tool=none'])
                    self.assertEqual(kwargs['env']['AUTOPILOT_PYTHON'], sys.executable)
                finally:
                    sup.log.close()

    def test_windows_pid_check_uses_the_pid_column(self):
        # win_pid_alive answers on a real Windows host; None makes it fall back to tasklist
        with unittest.mock.patch.object(common, 'WINDOWS', True), \
                unittest.mock.patch.object(common, 'win_pid_alive', return_value=None), \
                unittest.mock.patch.object(common, 'run_quiet') as listing:
            listing.return_value = (0, '"python.exe","1234","Console","1","123 K"')
            self.assertFalse(common.pid_alive(123))
            self.assertTrue(common.pid_alive(1234))
            listing.return_value = (0, 'INFO: No tasks are running which match the specified criteria.')
            self.assertFalse(common.pid_alive(1234))

    def test_windows_batch_clis_and_python_entrypoints(self):
        with unittest.mock.patch.object(common, 'WINDOWS', True), \
                unittest.mock.patch.object(shutil, 'which', return_value='codex.cmd'):
            self.assertEqual(common.command_kwargs(['codex', 'login', 'status']),
                             {'args': ['codex.cmd', 'login', 'status'], 'shell': True})
        self.assertEqual(common.command_kwargs(['helper.py', 'argument']),
                         {'args': [sys.executable, 'helper.py', 'argument']})


class ExecutorSpecs(unittest.TestCase):
    def test_specs_must_fit_the_executor(self):
        pinned = {'plan_model': 'opus:high', 'task_model': ':', 'review_model': 'gpt-6.1-sol:max'}
        codex = capabilities.spec_problems('codex', pinned)
        self.assertTrue(any(p.startswith('plan_model = opus:high') for p in codex))
        self.assertTrue(any('review_model = gpt-6.1-sol:max: the runner drops a phase-level "max"' in p
                            for p in codex))
        claude = capabilities.spec_problems('claude', pinned)
        self.assertEqual(len(claude), 1)
        self.assertTrue(claude[0].startswith('review_model = gpt-6.1-sol:max'))
        self.assertEqual(capabilities.spec_problems('codex', {'plan_model': ':', 'task_model': ''}), [])

    def test_codex_efforts_follow_the_runner_and_the_catalog(self):
        # the runner passes "ultra" in a phase spec and a base "max" through to codex
        ok = {'plan_model': 'gpt-6.1-sol:ultra', 'task_model': ':', 'review_model': ':',
              'codex_reasoning_effort': 'max'}
        self.assertEqual(capabilities.spec_problems('codex', ok), [])
        catalog = {'codex': [{'name': 'gpt-6-luna', 'aliases': 'luna',
                              'efforts': ['low', 'medium', 'high', 'xhigh', 'max'], 'about': ''},
                             {'name': 'gpt-6.1-sol', 'aliases': '',
                              'efforts': ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'], 'about': ''}]}
        self.assertEqual(capabilities.spec_problems('codex', ok, catalog), [])
        bad = capabilities.spec_problems('codex', {'task_model': 'luna:ultra', 'plan_model': ':',
                                                   'review_model': ':'}, catalog)
        self.assertEqual(len(bad), 1)
        self.assertIn('luna supports efforts low, medium, high, xhigh, max', bad[0])
        self.assertIn('not "ultra"', bad[0])
        base = capabilities.spec_problems('codex', {'codex_model': 'gpt-6-luna',
                                                    'codex_reasoning_effort': 'ultra'}, catalog)
        self.assertTrue(base and base[0].startswith('codex_reasoning_effort = ultra'))
        # an unknown or routed model is not judged
        self.assertEqual(capabilities.spec_problems('codex', {'task_model': ':ultra'}, catalog), [])


class ResponsePolicy(unittest.TestCase):
    def test_a_reminder_event_prints_the_marker_and_the_whole_form_in_next(self):
        form = 'Question prompt 3: Pick\n  1. A\n  2. B\nReply a number from 1 to 2.'
        line = events.event_line({'kind': 'reminder', 'question': 'choice: Pick', 'left_s': 600,
                                  'text': form})
        self.assertTrue(line.startswith('\u23f0 REMINDER: choice: Pick still waits for you (10 min left)'))
        self.assertTrue(line.endswith(form))
        self.assertIn('AP notify', line.split('\n')[0])


class Reconfigure(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo, glob = base / 'repo', base / 'global'
        (self.repo / 'docs/arch').mkdir(parents=True)
        glob.mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        for name in ('AGENTS.md', 'README.md', 'docs/arch/a.md', 'docs/arch/b.md'):
            (self.repo / name).write_text('x')
        (glob / 'config').write_text('plan_model = opus:high\nwait_on_limit = 15m\n')
        (self.repo / '.ralphex').mkdir()
        (self.repo / '.ralphex/config').write_text(
            'claude_command = agrouter\n'
            'claude_args = exec claude --doc=AGENTS.md --doc=gone.md -- --verbose --output-format stream-json\n'
            'task_model = :\nreview_model = opus:\n')
        self.env = dict(os.environ, RALPHEX_CONFIG_DIR=str(glob), AGROUTER_CONFIG_DIR=str(glob / 'r'),
                        AUTOPILOT_STATE_DIR=str(base / 'state'), AUTOPILOT_CONFIG='/none',
                        **autopilot_ready.NO_SANDBOX_CHECK)

    def ap(self, *args):
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=self.repo, env=self.env,
                             capture_output=True, text=True)
        return json.loads(res.stdout)

    def test_summary_shows_sources_modes_and_issues(self):
        d = self.ap('config-summary')
        phases = {k: (v['value'], v['source'], v['mode']) for k, v in d['phases'].items()}
        self.assertEqual(phases, {'plan_model': ('opus:high', 'global', 'fixed'),
                                  'design_model': (None, 'default', 'not set (falls back)'),
                                  'task_model': (':', 'local', 'routed'),
                                  'review_model': ('opus:', 'local', 'model pinned, effort routed')})
        self.assertEqual(d['limits']['wait_on_limit']['source'], 'global')
        self.assertEqual(d['docs']['claude_args'], ['AGENTS.md', 'gone.md'])
        self.assertTrue(any('gone.md' in i for i in d['issues']))
        self.assertEqual(d['files']['.ralphex/config'], 'untracked')

    def test_config_set_refuses_a_secret_in_a_repository_config(self):
        res = self.ap('config-set', '.ralphex/config', 'api_key', '--value', 'sk-123')
        self.assertIn('refusing', res['error'])
        self.assertNotIn('sk-123', (self.repo / '.ralphex/config').read_text())

    def test_config_set_takes_a_secret_from_stdin_outside_the_repository_and_hides_it(self):
        target = Path(self.tmp.name) / 'global/r/config'
        res = subprocess.run(
            [sys.executable, str(DRIVER), 'config-set', str(target), 'api_key', '--value-stdin',
             '--private'], cwd=self.repo, env=self.env, input='sk-123\n',
            capture_output=True, text=True)
        out = json.loads(res.stdout)
        self.assertEqual(out['value'], '<set>')
        self.assertIn('sk-123', target.read_text())
        self.assertNotIn('sk-123', res.stdout)

    def test_secrets_never_go_into_repository_configs(self):
        res = subprocess.run([sys.executable, str(DRIVER), 'config-set', '.agrouter/config', 'api_key',
                              '--section', 'classifier.typesafe', '--value', 'K'],
                             cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertFalse((self.repo / '.agrouter/config').exists())
        glob = Path(self.tmp.name) / 'global/r/config'
        self.ap('config-set', str(glob), 'api_key', '--section', 'classifier.typesafe', '--value', 'K')
        self.assertIn('api_key = K', glob.read_text())


class CheckPlan(unittest.TestCase):
    GOOD = """# Plan: cache
## Overview
Add a cache.
## Validation Commands
- `go test ./...`
### Task 1: Add store
- [x] write store
- [ ] add tests
### Task 2.5: Wire it
- [ ] wire
- [ ] run tests
```markdown
### Task 9: example inside a fence
- [ ] not a real box
```
"""

    def check(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'plan.md'
            path.write_text(text)
            return plancheck.check_plan(path)

    def test_a_box_that_only_an_older_runner_waits_for_is_a_warning(self):
        r = self.check('# Plan\n\n### Task 1: Store\n\n- [x] run the tests\n\n'
                       '    ```\n- [ ] example\n    ```\n')
        self.assertEqual((r['verdict'], r['status']), ('warnings', 'complete'))
        self.assertTrue(any('1 open boxes that only a runner before' in w for w in r['warnings']),
                        r['warnings'])

    def test_redesign_cases(self):
        cases = {
            '# Design\n## 1. Decision\nWe will cache.\n## 2. Risks\nNone.\n': 'design or notes',
            '# Plan\n## Task 1: Store\n- [ ] a\n': 'do not use the runner',
            '# План\n### Задача 1: Хранилище\n- [ ] a\n': 'do not use the runner',
            '# Plan\n### Step 1 - store\n- [ ] a\n': 'do not use the runner',
            '# Plan\n### Task 1: Store\nJust prose.\n': 'without checkboxes',
        }
        for text, needle in cases.items():
            with self.subTest(text=text[:25]):
                r = self.check(text)
                self.assertEqual(r['verdict'], 'redesign')
                self.assertTrue(any(needle in p for p in r['problems']), r['problems'])

    @staticmethod
    def tasks(*ids, box='run the tests'):
        return ''.join(f'### Task {task}: Store\n- [ ] {box}\n' for task in ids)

    def warned(self, text):
        """The warnings of a plan that the runner can use."""
        r = self.check('# Plan\n' + text)
        self.assertEqual((r['verdict'], r['problems']),
                         ('warnings' if r['warnings'] else 'ready', []))
        return r['warnings']


class PlanRevision(unittest.TestCase):
    PLAN = '# Plan\n## Validation Commands\n- `make test`\n### Task 1: Store\n- [x] write\n- [ ] test it\n'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / 'repo'
        (self.repo / 'docs/plans').mkdir(parents=True)
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        self.plan = self.repo / 'docs/plans/p.md'
        self.plan.write_text(self.PLAN)
        self.env = dict(os.environ, AUTOPILOT_STATE_DIR=str(Path(self.tmp.name) / 'state'))

    def ap(self, *args):
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=self.repo, env=self.env,
                             capture_output=True, text=True)
        return json.loads(res.stdout)

    def test_replan_round_diffs_old_against_new(self):
        # the documented round: snapshot old, re-plan into a new file, supersede, diff the new one
        self.ap('plan-rev', 'snapshot', 'docs/plans/p.md')
        new = self.repo / 'docs/plans/p2.md'
        new.write_text(self.PLAN + '### Task 2: Cache\n- [ ] add cache\n- [ ] test cache\n')
        self.ap('plan-rev', 'supersede', 'docs/plans/p.md', '--by', 'docs/plans/p2.md')
        d = self.ap('plan-rev', 'diff', 'docs/plans/p2.md')
        self.assertTrue(d['changed'])
        self.assertEqual((d['tasks_before'], d['tasks_after'], d['added']), (1, 2, 3))


class PostedUpdates(unittest.TestCase):
    """The Stop hook holds the owner chat back once when it did not post a `next` line."""

    CODEX_1 = '▶ External review: codex iteration 1 · gpt-6.2-sol (xhigh) · chosen by agrouter'
    CLAUDE_1 = ('▶ External review: claude evaluating codex findings · claude-sonnet-5-5 (high) · '
                'chosen by agrouter')

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.sdir = self.base / 'state/sessions/20261126-034342-run-c2f2'
        self.sdir.mkdir(parents=True)
        common.write_json(self.sdir / 'session.json', {'kind': 'run', 'owner': 'chat-1'})
        self.transcript = self.base / 'chat.jsonl'

    def chat(self, *texts):
        """Assistant messages; None is a tool call (its output holds CODEX_1: never counts)."""
        stamp = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(time.time() + 1))
        with open(self.transcript, 'a', encoding='utf-8') as fh:
            for text in texts:
                if text is None:
                    fh.write(json.dumps({'type': 'assistant', 'timestamp': stamp, 'message': {
                        'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {}}]}}) + '\n')
                    fh.write(json.dumps({'type': 'user', 'timestamp': stamp, 'message': {
                        'content': [{'type': 'tool_result', 'content': self.CODEX_1}]}}) + '\n')
                else:
                    fh.write(json.dumps({'type': 'assistant', 'timestamp': stamp, 'message': {
                        'content': [{'type': 'text', 'text': text}]}}) + '\n')

    def stop(self, chat='chat-1', **extra):
        env = dict(os.environ, AUTOPILOT_STATE_DIR=str(self.base / 'state'))
        data = {'session_id': chat, 'cwd': str(self.base), 'transcript_path': str(self.transcript),
                **extra}
        res = subprocess.run([sys.executable, str(DRIVER), 'hook', 'stop'], env=env,
                             input=json.dumps(data), capture_output=True, text=True, timeout=30)
        return json.loads(res.stdout) if res.stdout.strip() else None

    def test_a_line_the_chat_skipped_blocks_the_stop_once(self):
        watch.note_to_post(self.sdir, [self.CODEX_1, self.CLAUDE_1 + '\n   Plan: x'])
        # CODEX_1 written before a tool call is folded away: only the last message stays
        self.chat(f'```text\n{self.CODEX_1}\n```', None,
                  'The watcher holds the run during the external review.',
                  f'```text\n{self.CLAUDE_1}\n```')
        self.assertIsNone(self.stop(chat='other-chat'))  # only the owner is held back
        out = self.stop()
        self.assertEqual(out['decision'], 'block')
        self.assertIn(self.CODEX_1, out['reason'])
        self.assertIn('last message', out['reason'])
        self.assertNotIn('claude evaluating', out['reason'])
        self.assertIsNone(self.stop())  # checked once: never a loop
        self.assertFalse((self.sdir / watch.TO_POST).exists())


class StepsSummary(unittest.TestCase):
    def test_each_step_is_a_short_phrase(self):
        steps = ['add `SessionSpec{ID string; Resume bool}` and `Result.SessionID` to the executor package',
                 'add `(*ClaudeExecutor).RunSession(ctx, prompt, spec)`; `Run` calls it with an empty spec',
                 '`Loop`: keep one round per iteration. `Loop` handles `TimedOut` first',
                 'cross-compile check: `GOOS=windows go build ./...`']
        self.assertEqual(events.step_phrase(steps[0]),
                         'add SessionSpec and Result.SessionID to the executor package')
        self.assertEqual(events.step_phrase(steps[1]), 'add (*ClaudeExecutor).RunSession')
        self.assertEqual(events.step_phrase(steps[2]), 'Loop: keep one round per iteration')
        self.assertEqual(events.step_phrase(steps[3]), 'cross-compile check: GOOS=windows go build ./...')
        long = events.step_phrase('record the session id from the stderr stream of the process ' * 3)
        self.assertTrue(long.endswith('...') and len(long) <= 70 and ' ' in long[-12:], long)
        self.assertTrue(events.steps_summary(steps).endswith('(+1 more)'))


class ToolUpdates(unittest.TestCase):
    """Newer runner and router releases offered at the start, looked up once a day."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = unittest.mock.patch.dict(os.environ, {
            'AUTOPILOT_STATE_DIR': self.tmp.name, 'AUTOPILOT_CONFIG': '/none'})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop('AUTOPILOT_LATEST', None)
        self.config = unittest.mock.patch.object(timing, 'autopilot_config', return_value={})
        self.config.start()
        self.addCleanup(self.config.stop)

    def info(self, cli='ralphex v1.7.0-windows.4', router='v0.6.0'):
        return {'cli': {'path': '/x/ralphex.windows', 'version': cli, 'name': 'ralphex.windows'},
                'router': {'path': '/x/agrouter' if router else None, 'version': router}}

    def test_install_method_from_the_path(self):
        self.assertEqual(updates.install_via('/opt/homebrew/bin/ralphex.windows'), 'brew')
        self.assertEqual(updates.install_via(str(Path.home() / '.local/bin/ralphex.windows')),
                         'script')
        self.assertEqual(updates.install_via('/usr/bin/agrouter'), 'package')
        with unittest.mock.patch.dict(os.environ, {'LOCALAPPDATA': '/appdata'}):
            self.assertEqual(updates.install_via(
                str(Path('/appdata/Programs/ralphex/ralphex.windows.exe'))), 'script')
        with unittest.mock.patch.dict(os.environ, {'GOBIN': '/gobin'}):
            self.assertEqual(updates.install_via('/gobin/agrouter'), 'go')
        self.assertIsNone(updates.install_via('/usr/local/bin/agrouter'))
        self.assertEqual(updates.version_tag('ralphex v1.7.0-windows.4'), 'v1.7.0-windows.4')


class Publish(unittest.TestCase):
    """Push the run's branch and open a pull request against the branch it started from."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo, self.remote, fakebin = base / 'repo', base / 'remote.git', base / 'bin'
        fakebin.mkdir()
        git(base, 'init', '-q', '--bare', str(self.remote))
        self.repo.mkdir()
        git(self.repo, 'init', '-q', '-b', 'master')
        (self.repo / 'README.md').write_text('x')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'init')
        git(self.repo, 'remote', 'add', 'origin', 'git@github.com:o/r.git')
        ssh = fake_ssh(fakebin, self.remote)
        patcher = unittest.mock.patch.dict(os.environ, ssh)
        patcher.start()
        self.addCleanup(patcher.stop)
        git(self.repo, 'push', '-q', 'origin', 'master')
        self.calls = base / 'gh.jsonl'
        gh = textwrap.dedent(f'''\
            import json, os, sys
            with open({str(self.calls)!r}, 'a') as f:
                f.write(json.dumps(sys.argv[1:]) + '\\n')
            if sys.argv[1:3] == ['pr', 'list']:
                found = [{{'url': os.environ.get('FAKE_PR_URL', 'https://github.com/o/r/pull/7'),
                          'state': 'OPEN', 'baseRefName': 'master',
                          'isDraft': bool(os.environ.get('FAKE_PR_DRAFT'))}}] \
                    if os.environ.get('FAKE_PR_OPEN') else []
                print(json.dumps(found))
                sys.exit(0)
            print('https://github.com/o/r/pull/8')
            ''')
        self.env = dict(os.environ, PATH=f"{fakebin}{os.pathsep}{os.environ['PATH']}",
                        AUTOPILOT_STATE_DIR=str(base / 'state'), AUTOPILOT_CONFIG='/none',
                        RALPHEX_CONFIG_DIR=str(base / 'none'),
                        GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@t',  # a CI machine has no identity
                        GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@t')
        if os.name == 'nt':  # cmd.exe cuts %* at a newline of --body: run gh.py without CMD
            (fakebin / 'gh.py').write_text(gh, encoding='utf-8')
            self.env['PATHEXT'] = os.environ.get('PATHEXT', '') + os.pathsep + '.PY'
        else:
            python_tool(fakebin / 'gh', gh)
        self.n = 0

    def session(self, start_branch, status='done', plan='docs/plans/20261116-add-cache.md'):
        self.n += 1
        sid = f'20261116-000000-run-{self.n:04d}'
        sdir = Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid
        sdir.mkdir(parents=True)
        (sdir / 'session.json').write_text(json.dumps({
            'kind': 'run', 'target': plan, 'repo': str(self.repo), 'argv': ['ralphex', plan],
            'start_branch': start_branch, 'flow': f'f{self.n}'}))
        (sdir / 'state.json').write_text(json.dumps({'status': status, 'events': []}))
        return sid

    def work(self, branch, start='master', worktree=True):
        where = self.repo
        if worktree:
            where = self.repo / '.ralphex/worktrees' / branch
            git(self.repo, 'worktree', 'add', '-q', '-b', branch, str(where), start)
        else:
            git(self.repo, 'checkout', '-qb', branch, start)
        (where / f'{branch}.txt').write_text('done')
        git(where, 'add', '.')
        git(where, 'commit', '-qm', f'work on {branch}')
        return where

    def publish(self, *args, env=None):
        res = subprocess.run([sys.executable, str(DRIVER), 'publish', *args], cwd=self.repo,
                             env=env or self.env, capture_output=True, text=True)
        # an error shows its own text: once on Windows CI a publish printed nothing
        self.assertTrue(res.stdout.strip(), f'exit code {res.returncode}: {res.stderr}')
        return json.loads(res.stdout.strip().splitlines()[-1])

    def gh(self):
        return [json.loads(l) for l in self.calls.read_text().splitlines()] if self.calls.exists() else []

    # --- the facts that decide ready or draft (Story 11) ---
    PLAN_REL = 'docs/plans/20261116-add-cache.md'
    PLAN_OPEN = '# Plan\n\n### Task 1: First\n\n- [x] code\n\n### Task 2: Second\n\n- [ ] more\n'
    PLAN_DONE = '# Plan\n\n### Task 1: First\n\n- [x] code\n\n### Task 2: Second\n\n- [x] more\n'
    # a line copied from a real output.log, after the header of the last review round
    FINAL_LOG = ('--- claude review 1: critical/major ---\n'
                 '[26-12-06 12:36:01] review done\n'
                 '[26-12-06 12:36:02] all phases completed successfully\n')

    def run_of(self, status='stopped', plan_text=PLAN_DONE, commit=True, log=FINAL_LOG, argv=None,
               events=()):
        """A stopped run in a worktree with its plan at its place: (sid, folder, sdir)."""
        folder = self.work('add-cache')
        plan = folder / self.PLAN_REL
        plan.parent.mkdir(parents=True, exist_ok=True)
        plan.write_text(plan_text, encoding='utf-8')
        if commit:
            git(folder, 'add', '.')
            git(folder, 'commit', '-qm', 'plan')
        sid = self.session('master', status=status)
        sdir = Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid
        if argv:
            meta = json.loads((sdir / 'session.json').read_text())
            (sdir / 'session.json').write_text(json.dumps(dict(meta, argv=argv)))
        if log is not None:
            (sdir / 'output.log').write_text(log, encoding='utf-8')
        if events:
            (sdir / 'events.jsonl').write_text(
                ''.join(json.dumps(dict(e, seq=i)) + '\n' for i, e in enumerate(events, 1)),
                encoding='utf-8')
        return sid, folder, sdir

    def reasons(self, sid, folder, branch='add-cache'):
        from autopilot_driver import publish as publish_mod
        sdir = Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid
        meta = json.loads((sdir / 'session.json').read_text())
        st = json.loads((sdir / 'state.json').read_text())
        return publish_mod.draft_reasons(meta, st, sdir, folder, branch)

    def section(self, phase):
        return {'kind': 'section', 'section': 'x', 'phase': phase}

    def test_an_open_box_names_the_task(self):
        sid, folder, _ = self.run_of(plan_text=self.PLAN_OPEN)
        self.assertEqual(self.reasons(sid, folder), ['1 open boxes (Task 2: Second)'])

    # --- publish decides ready or draft from the facts (Story 11) ---
    def reset(self, folder):
        """Drop the run branch, also on the remote, so the next case pushes it fresh."""
        git(self.repo, 'worktree', 'remove', '--force', str(folder))
        git(self.repo, 'branch', '-D', 'add-cache')
        git(self.remote, 'branch', '-D', 'add-cache')

    def published(self, sid):
        """The result lines of publish in the decision log of the session."""
        log = Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid / 'decisions.jsonl'
        return [d['text'] for d in map(json.loads, log.read_text(encoding='utf-8').splitlines())
                if 'result' in d]


class ClaudeAvailability(unittest.TestCase):
    def test_fallback_preserves_explicit_external_review_requests(self):
        for flags in (['--external-only'], ['-c'], ['--external-review-tool=codex'],
                      ['--external-review-tool', 'custom']):
            with self.subTest(flags=flags):
                self.assertIn('requires Claude', capabilities.codex_fallback_blocker('/none', {}, flags))
        with unittest.mock.patch.object(shutil, 'which', return_value='/bin/codex'):
            self.assertIsNone(capabilities.codex_fallback_blocker(
                '/none', {}, ['--external-review-tool=none']))


class UpgradeWrapper(unittest.TestCase):
    """The versioned wrapper marker, AP upgrade-wrapper and set-docs (Story 14)."""
    DOCS = ["Agent's Guide.md", 'AGENTS.md']
    DOC_DIRS = ['docs/arch']
    V1 = 'autopilot-wrapper: generated by autopilot-setup; set-docs regenerates it.'
    V2 = f'autopilot-wrapper v{common.WRAPPER_VERSION}: generated by autopilot-setup; set-docs regenerates it.'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        (self.repo / 'docs/arch').mkdir(parents=True)
        (base / 'global').mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        for name in (*self.DOCS, 'README.md', 'docs/arch/a.md'):
            (self.repo / name).write_text('x')
        (self.repo / '.ralphex').mkdir()
        self.config = self.repo / '.ralphex/config'
        self.env = dict(os.environ, RALPHEX_CONFIG_DIR=str(base / 'global'),
                        AGROUTER_CONFIG_DIR=str(base / 'global/r'),
                        AUTOPILOT_STATE_DIR=str(base / 'state'), AUTOPILOT_CONFIG='/none')

    def ap(self, *args):
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=self.repo, env=self.env,
                             capture_output=True, text=True, encoding='utf-8')
        return json.loads(res.stdout)

    def install(self, *flags, old=True):
        """Install the wrapper, point codex_command at it and (old) give it the v1 marker."""
        out = self.ap('install-wrapper', '--docs', *self.DOCS, '--doc-dirs', *self.DOC_DIRS, *flags)
        command = out['codex_command']
        self.config.write_text(f'codex_command = {command}\n')
        if old:
            for name in out['files']:
                path = self.repo / name
                data = path.read_bytes()
                self.assertEqual(data.count(self.V2.encode()), 1, name)
                path.write_bytes(data.replace(self.V2.encode(), self.V1.encode()))
        return command

    def parsed(self, command):
        return docsconfig.parse_wrapper(str(self.repo), command)

    def test_upgrade_keeps_the_cmd_and_python_pair_and_its_docs(self):
        command = self.install('--windows')
        self.assertEqual(self.parsed(command)['version'], 1)
        out = self.ap('upgrade-wrapper')
        self.assertTrue(out['upgraded'], out)
        after = self.parsed(command)
        self.assertEqual((after['version'], after['style'], after['docs'], after['doc_dirs']),
                         (common.WRAPPER_VERSION, 'autopilot', list(self.DOCS), self.DOC_DIRS))
        for suffix in ('.cmd', '.py'):
            text = (self.repo / command).with_suffix(suffix).read_text(encoding='utf-8')
            self.assertIn(self.V2, text)
        self.assertFalse((self.repo / '.ralphex/scripts/codex-agrouter.sh').exists())
        self.assertIn(f'codex_command = {command}', self.config.read_text())


class IniEditing(unittest.TestCase):
    TEMPLATE = textwrap.dedent('''\
        # [agrouter]
        # classifier_provider = typesafe

        # [classifier.typesafe]
        # url = https://example.test
        # api_key =

        # [classifier.openai]
        # api_key =
    ''')

    def test_replaces_active_key_and_appends_missing(self):
        text = '[agrouter]\ntimeout = 10s\n\n[cli.codex]\nenabled = true\n'
        out = ini.ini_set(text, 'timeout', '30s', 'agrouter')
        out = ini.ini_set(out, 'classifier_provider', 'openai', 'agrouter')
        self.assertIn('[agrouter]\ntimeout = 30s\nclassifier_provider = openai\n', out)
        out = ini.ini_set(out, 'api_key', 'K', 'classifier.openai')
        self.assertTrue(out.endswith('[classifier.openai]\napi_key = K\n'))

    def test_comment_above_key_once(self):
        out = ini.ini_set('# task_model =\n', 'task_model', ':', None, 'routed by the classifier')
        out = ini.ini_set(out, 'task_model', ':', None, 'routed by the classifier')
        self.assertEqual(out, '# routed by the classifier\ntask_model = :\n')

    def test_redaction(self):
        self.assertEqual(ini.redact('api_key', 'abc'), '<set>')
        self.assertEqual(ini.redact('notify_telegram_token', 'abc'), '<set>')
        self.assertEqual(ini.redact('task_model', 'opus'), 'opus')
        self.assertEqual(ini.redact('bytes_per_token', '2.5'), '2.5')
        self.assertEqual(ini.redact('request_tokens', '128000'), '128000')


if __name__ == '__main__':
    unittest.main()


DRAFT_MENU = ('\n━━━ Plan Draft ━━━\n# Plan: cache\n### Task 1: add\n- [ ] do it\n━━━━━━━━━━\n'
              'Review the plan draft\n  1) Accept\n  2) Revise\n  3) Interactive review\n'
              '  4) Reject\nEnter number (1-4): ')


class FakeProc:
    def __init__(self, rc=0):
        self.pid, self.rc = 0, rc
        self.stdin = unittest.mock.MagicMock()
        self.stdout = unittest.mock.MagicMock()
        self.returncode = rc

    def poll(self):
        return self.rc


class SupervisorUnits(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sdir = Path(self.tmp.name)
        (self.sdir / 'inbox').mkdir()
        common.write_json(self.sdir / 'session.json', {
            'kind': 'plan', 'target': 'add caching', 'repo': self.tmp.name,
            'argv': ['ralphex', '--plan', 'add caching'], 'policy': timing.load_policy()})
        self.sup = supervisor.Supervisor(self.sdir)
        self.addCleanup(self.sup.log.close)

    def test_a_resumed_draft_keeps_its_repository_file_and_edit(self):
        self.sup.buf = DRAFT_MENU
        edited = Path(self.sup.detect_prompt()['edited_file'])
        edited.write_text('Keep my edit\n', encoding='utf-8')
        with tempfile.TemporaryDirectory(dir=self.sdir.parent) as folder:
            common.write_json(Path(folder) / 'session.json',
                              dict(self.sup.meta, restore_from=self.sdir.name))
            resumed = supervisor.Supervisor(folder)
            with resumed.log:
                resumed.buf = DRAFT_MENU
                replay = resumed.detect_prompt()
                self.assertEqual(Path(replay['edited_file']), edited)
                self.assertEqual(edited.read_text(encoding='utf-8'), 'Keep my edit\n')

    def test_cleanup_keeps_the_review_copy_until_there_is_a_separate_approved_file(self):
        self.sup.buf = DRAFT_MENU
        draft = Path(self.sup.detect_prompt()['edited_file'])
        approved = draft.with_name('cache.md')
        for path in (None, approved, draft):
            self.sup.clean_draft(path)
            self.assertTrue(draft.is_file())
        approved.write_text('# Approved plan\n', encoding='utf-8')
        draft.write_text('Local edit\n', encoding='utf-8')
        self.sup.clean_draft(approved)
        self.assertEqual(draft.read_text(encoding='utf-8'), 'Local edit\n')
        self.assertEqual(approved.read_text(encoding='utf-8'), '# Approved plan\n')

    def run_supervisor(self, ralphex_cfg, cli_args=(), router_cfg='', executor='claude'):
        repo = Path(self.tmp.name) / 'repo'
        (repo / '.ralphex/scripts').mkdir(parents=True)
        (repo / '.agrouter').mkdir()
        (repo / '.ralphex/config').write_text(ralphex_cfg)
        (repo / '.ralphex/scripts/codex-agrouter.sh').write_text('exec agrouter exec codex -- "$@"\n')
        (repo / '.agrouter/config').write_text('[agrouter]\nlog_dir = .agrouter/logs\n' + router_cfg)
        sdir = Path(self.tmp.name) / 'run'
        (sdir / 'inbox').mkdir(parents=True)
        common.write_json(sdir / 'session.json', {
            'kind': 'run', 'target': 'p.md', 'repo': str(repo), 'executor': executor,
            'argv': ['ralphex', 'p.md', *cli_args], 'cli_args': list(cli_args),
            'policy': timing.load_policy()})
        none = Path(self.tmp.name) / 'none'
        patch = unittest.mock.patch.dict(os.environ, {'RALPHEX_CONFIG_DIR': str(none),
                                                      'AGROUTER_CONFIG_DIR': str(none)})
        patch.start()
        self.addCleanup(patch.stop)
        sup = supervisor.Supervisor(sdir)
        self.addCleanup(sup.log.close)
        return sup, repo

    def test_report_takes_every_model_from_the_agrouter_log(self):
        sup, repo = self.run_supervisor('claude_command = agrouter\n')
        start = time.time() - 3600
        meta = {'repo': str(repo), 'created': start, 'kind': 'run'}
        clock = lambda s: time.strftime('%H:%M:%S', time.localtime(start + s))
        utc = lambda s: time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(start + s))
        events = [{'t': clock(0), 'kind': 'section', 'section': 'task iteration 1',
                   'phase': 'implementing tasks'},
                  {'t': clock(2), 'kind': 'task-start', 'title': 'Task 1: one'},
                  {'t': clock(600), 'kind': 'section', 'section': 'claude review 1',
                   'phase': 'code review'},
                  {'t': clock(1200), 'kind': 'section', 'section': 'codex iteration 1',
                   'phase': 'external review'}]
        (sup.sdir / 'events.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in events))
        sel = lambda cli, model, effort: json.dumps({
            'cli': cli, 'model': model, 'effort': effort, 'effective': {
                'model': {'value': model, 'source': 'router'},
                'effort': {'value': effort, 'source': 'router'}}})
        log = repo / '.agrouter/logs/agrouter.log'
        log.parent.mkdir(parents=True)
        log.write_text(''.join(f'{utc(s)} pid={s + 10} agrouter: selection: {j}\n' for s, j in (
            (-600, sel('claude', 'claude-haiku-5-5', 'low')),      # an earlier session
            (1, sel('claude', 'claude-opus-5-5', 'xhigh')),
            (601, sel('claude', 'claude-opus-5-5', 'high')),
            (900, sel('claude', 'claude-sonnet-5-5', 'high')),     # the retry after a limit
            (1201, sel('codex', 'gpt-6.2-sol', 'xhigh')))) + 'agrouter: other line\n')
        out = report.router_selections(sup.sdir, meta, {'ended': start + 1800})
        self.assertTrue(out['found'])
        rows = [(x['section'], x['task'], x['model'], x['how']) for x in out['selections']]
        self.assertEqual(rows, [
            ('task iteration 1', 'Task 1: one', 'claude-opus-5-5 (xhigh)', 'chosen by agrouter'),
            ('claude review 1', None, 'claude-opus-5-5 (high)', 'chosen by agrouter'),
            ('claude review 1', None, 'claude-sonnet-5-5 (high)', 'chosen by agrouter'),
            ('codex iteration 1', None, 'gpt-6.2-sol (xhigh)', 'chosen by agrouter')])
        log.unlink()
        self.assertEqual(report.router_selections(sup.sdir, meta, {})['found'], False)

    def test_every_step_says_its_model_and_who_chose_it(self):
        sup, repo = self.run_supervisor(
            'claude_command = agrouter\nreview_model = :high\ncodex_command = '
            '.ralphex/scripts/codex-agrouter.sh\n', ['--task-model=opus:xhigh'])
        log = repo / '.agrouter/logs/agrouter.log'
        log.parent.mkdir(parents=True)
        log.write_text('2026-11-19T16:25:25Z pid=1 agrouter: selection: {"cli":"codex",'
                       '"model":"gpt-6.2-sol","effort":"xhigh"}\n')
        of_kind = lambda kind: [e for e in sup.state['events'] if e['kind'] == kind]
        sup.scan_line('--- task iteration 1 ---')
        sup.scan_line('agrouter: selection: {"cli":"claude","model":"claude-opus-5-5","effort":"xhigh"}')
        sup.scan_line('--- claude review 0: all findings ---')
        sup.scan_line('agrouter: selection: {"cli":"claude","model":"claude-sonnet-5-5","effort":"high"}')
        # the first codex call shows the banner, but agrouter's log names the choice
        sup.scan_line('--- codex iteration 1 ---')
        with open(log, 'a') as fh:
            fh.write('2026-11-19T16:25:26Z pid=3 agrouter: selection: {"cli":"codex",'
                     '"model":"gpt-6.2-sol","effort":"max"}\n')
        sup.scan_line('model: gpt-6.2-sol')
        sup.scan_line('reasoning effort: xhigh')
        # later codex calls show nothing: the choice is only in agrouter's log
        sup.scan_line('--- codex iteration 2 ---')
        with open(log, 'a') as fh:
            fh.write('2026-11-19T16:30:56Z pid=2 agrouter: selection: {"cli":"codex",'
                     '"model":"gpt-6.2-sol","effort":"high"}\n')
        sup.step['at'] -= 30
        sup.track_progress()
        # nothing logged and nothing printed: say so, never "runner default model"
        sup.scan_line('--- codex iteration 3 ---')
        sup.step['at'] -= 30
        sup.track_progress()
        task = of_kind('task-start')[0]
        self.assertEqual(task['how'], 'set by --task-model=opus:xhigh on the run')
        phases = of_kind('phase-start')
        self.assertEqual([p['how'] for p in phases], [
            'model chosen by agrouter, effort set by review_model = :high in .ralphex/config',
            'chosen by agrouter', 'chosen by agrouter', 'not reported'])
        self.assertEqual(phases[1]['model'], {'cli': 'codex', 'model': 'gpt-6.2-sol', 'effort': 'max'})
        self.assertEqual(phases[1]['via'], 'agrouter log')
        self.assertEqual(phases[2]['model'], {'cli': 'codex', 'model': 'gpt-6.2-sol', 'effort': 'high'})
        self.assertEqual(phases[2]['via'], 'agrouter log')
        lines = [events.event_line(p) for p in phases]
        self.assertEqual(lines[2], '▶ External review: codex iteration 2 · gpt-6.2-sol (high) · '
                                   'chosen by agrouter')
        self.assertIn('model and effort not reported by the runner', lines[3])
        self.assertNotIn('runner default', lines[3])
        self.assertIn('set by --task-model=opus:xhigh on the run', events.event_line(task))
        self.assertEqual([s['how'] for s in sup.state['steps']][:2],
                         ['set by --task-model=opus:xhigh on the run', phases[0]['how']])

    def test_limit_restore_reports_the_model_the_work_resumed_on(self):
        # the lines of a real run: a review hits the quota, the router refuses to start the CLI
        # on every retry (its message wrapped at the terminal width), then routes another model
        sup, _ = self.run_supervisor('claude_command = agrouter\n')
        sup.scan_line('--- claude review 1: critical/major ---')
        sup.scan_line('agrouter: selection:')
        sup.scan_line('{"cli":"claude","model":"claude-opus-5-5","effort":"high","effective":'
                      '{"model":{"value":"claude-opus-5-5","source":"router"},'
                      '"effort":{"value":"high","source":"router"}}}')
        sup.scan_line('Reviewing the diff')
        sup.scan_line('rate limit detected: "API Error: 429" in claude output, waiting 15m0s before retry...')
        for _ in range(2):
            sup.scan_line('agrouter: routing skipped: claude subscription quota')
            sup.scan_line('exhausted; routing provider was not called; child CLI was')
            sup.scan_line('not started')
            sup.scan_line("agrouter: You've hit your limit; five-hour subscription")
            sup.scan_line('quota exhausted; resets at 2026-11-26T15:30:00Z')
            sup.scan_line('rate limit detected: "You\'ve hit your limit" in claude output, '
                          'waiting 15m0s before retry...')
        self.assertEqual(sup.state['limit']['resets'], '2026-11-26T15:30:00Z')
        sup.scan_line('agrouter: selection:')
        sup.scan_line('{"cli":"claude","model":"claude-sonnet-5-5","effort":"high","effective":'
                      '{"model":{"value":"claude-sonnet-5-5","source":"router"},'
                      '"effort":{"value":"high","source":"router"}}}')
        sup.scan_line('The earlier agents hit a rate limit before they returned.')
        kinds = [e['kind'] for e in sup.state['events']]
        self.assertEqual(kinds.count('limit'), 1)
        self.assertEqual(kinds.count('limit-retry'), 2)
        self.assertEqual(kinds.count('limit-cleared'), 1)
        self.assertNotIn('error', kinds)
        self.assertIsNone(sup.state['limit'])
        cleared = next(e for e in sup.state['events'] if e['kind'] == 'limit-cleared')
        self.assertEqual(cleared['model']['model'], 'claude-sonnet-5-5')
        self.assertEqual(cleared['how'], 'chosen by agrouter')
        self.assertEqual(cleared['before'], 'claude-opus-5-5 (high)')
        self.assertEqual(events.event_line(cleared),
                         '▶ Limit cleared after 0 min; work continues on claude review 1: '
                         'critical/major · claude-sonnet-5-5 (high) (was claude-opus-5-5 (high)) · '
                         'chosen by agrouter')
        self.assertEqual(sup.state['steps'][-1]['model'], 'claude-sonnet-5-5 (high)')
        self.assertEqual(sup.state['steps'][-1]['after'], 'rate limit')

    def test_review_rounds_resume_only_through_the_real_clis(self):
        new, old = (1, 7, 0, 5), (1, 7, 0, 4)
        routed = {'claude_command': 'agrouter',
                  'claude_args': 'exec claude --doc=CLAUDE.md -- --dangerously-skip-permissions'}
        cases = [
            (new, {}, 'claude', True),
            (new, {'claude_command': 'C:\\bin\\claude.cmd'}, 'claude', True),
            (new, routed, 'claude', True),
            (new, dict(routed, claude_args='exec codex -- x'), 'claude', False),
            (new, dict(routed, claude_args=routed['claude_args'] + ' --no-session-persistence'),
             'claude', False),
            (new, {'claude_command': '.ralphex/scripts/codex-as-claude.sh'}, 'claude', False),
            (new, {'codex_command': '/usr/local/bin/codex'}, 'codex', True),
            (new, {'codex_command': '.ralphex/scripts/codex-agrouter.sh'}, 'codex', False),
            # from the session resume on, every codex_command resumes (no repository to read)
            ((1, 7, 0, 6), {'codex_command': '.ralphex/scripts/codex-agrouter.sh'}, 'codex', True),
            (old, routed, 'claude', False),
            (None, routed, 'claude', None),
        ]
        for version, cfg, executor, want in cases:
            with self.subTest(cfg=cfg, executor=executor, version=version):
                got = capabilities.review_resume(version, cfg, executor)
                self.assertIs(got['resumes'], want)
                self.assertEqual(got['reason'] is None, want is True)

    def ask(self):
        """The prompt that the next poll finds, asked."""
        prompt = self.sup.detect_prompt()
        if prompt:
            self.sup.handle_prompt(dict(prompt))
        return prompt

    def reply(self, send):
        self.assertTrue(self.sup.deliver(self.sup.state['waiting'], send, send.strip(), 'user'))

    def design_sup(self, mode='design', name=None):
        """A supervisor of a design session: kind plan, mode design or design-review."""
        sdir = self.sdir / f'session-{name or mode}'
        (sdir / 'inbox').mkdir(parents=True)
        common.write_json(sdir / 'session.json', {
            'kind': 'plan', 'target': 'add caching', 'repo': self.tmp.name, 'mode': mode,
            'argv': ['ralphex', f'--{mode}', 'add caching'], 'policy': timing.load_policy()})
        sup = supervisor.Supervisor(sdir)
        self.addCleanup(sup.log.close)
        return sup

    @staticmethod
    def scan(sup, *lines):
        for raw in lines:
            sup.scan_line(common.clean_line(raw), raw)

    @staticmethod
    def of_kind(sup, kind):
        return [e for e in sup.state['events'] if e['kind'] == kind]

    def test_each_design_review_line_gives_its_event_with_the_design_noun(self):
        sup = self.design_sup()
        self.scan(sup, '--- plan review round 1 ---', 'plan review findings:',
                  '  1. MAJOR: Story 2 - the scope is open', 'and too wide',
                  'design review skipped', 'design revised',
                  '[26-12-10 10:00:00] warning: design review changed the epic file, restored it '
                  'from the saved copy',
                  'no findings selected, epic left unchanged',
                  'applying selected findings to the epic...',
                  'max design review rounds (5) reached, continuing...',
                  'warning: design revision ended without PLAN_READY, design review ends',
                  'design review found no issues')
        reviews = self.of_kind(sup, 'plan-review')
        self.assertEqual([e['text'] for e in reviews], [
            'design review skipped', 'design revised',
            'design review changed the epic file, restored it from the saved copy',
            'no findings selected, epic left unchanged', 'applying selected findings to the epic',
            'max design review rounds (5) reached, continuing',
            'design revision ended without PLAN_READY, design review ends',
            'design review found no issues'])
        self.assertEqual({e.get('noun') for e in reviews}, {'design'})
        self.assertEqual([e['warning'] for e in reviews],
                         [False, False, True, False, False, False, True, False])
        self.assertEqual(sup.state['review_revised'], 1)
        self.assertEqual(sup.state['review_findings'], [
            {'n': 1, 'severity': 'MAJOR', 'text': 'Story 2 - the scope is open and too wide'}])
        notes = [d['text'] for d in common.read_jsonl(sup.sdir / 'decisions.jsonl')]
        self.assertIn('Design review: design review skipped', notes)
        self.assertFalse([n for n in notes if n.startswith('Plan review')])

    def test_an_epic_with_problems_ends_the_design_session_with_a_warning(self):
        sup = self.design_sup()
        self.scan(sup, 'design creation completed in 2m3s, created docs/designs/20261210-cache.md',
                  'the epic has problems, fix them first, because no story of it can start:',
                  '- Story 2 has no Done when', '- a cycle: 3, 4')
        self.assertEqual([e['path'] for e in self.of_kind(sup, 'epic-problems')],
                         ['docs/designs/20261210-cache.md'])
        self.assertEqual(sup.state['epic_problems'],
                         ['Story 2 has no Done when', 'a cycle: 3, 4'])
        self.assertEqual(common.read_json(sup.sdir / 'state.json')['epic_problems'],
                         ['Story 2 has no Done when', 'a cycle: 3, 4'])
        line = events.event_line(self.of_kind(sup, 'epic-problems')[0])
        self.assertTrue(line.startswith('⚠ The epic has problems'), line)
        self.assertFalse(grouped.routine(self.of_kind(sup, 'epic-problems')[0]))
        # another line ends the list: a later "- " line is no problem of the epic
        self.scan(sup, 'done', '- not a problem')
        self.assertEqual(len(sup.state['epic_problems']), 2)
        # a plan session has no such end
        self.scan(self.sup, 'the epic has problems, fix them first, because no story of it '
                            'can start:')
        self.assertEqual(self.of_kind(self.sup, 'epic-problems'), [])

    def test_the_draft_problems_are_saved_replaced_and_the_sent_back_ones_skipped(self):
        sup = self.design_sup()
        problems = sup.sdir / 'draft-problems.md'
        self.scan(sup, 'design draft has check problems, sending them back to the session (1 of 2)',
                  '- Story 1 has no Done when',
                  'design draft still has check problems:',
                  '[26-12-10 10:00:00] - Story 2 names no files', '- the epic has no title',
                  'design draft ready for review')
        self.assertEqual(sup.state['draft_problems'], ['Story 2 names no files',
                                                       'the epic has no title'])
        self.assertEqual(common.read_json(sup.sdir / 'state.json')['draft_problems'],
                         sup.state['draft_problems'])
        text = problems.read_text(encoding='utf-8')
        self.assertIn('- Story 2 names no files\n- the epic has no title\n', text)
        self.assertNotIn('Done when', text)
        # a sent-back list ends at the first other line, and that line is scanned as usual
        self.scan(sup, 'design draft has check problems, sending them back to the session (2 of 2)',
                  '- Story 3 is too big', 'design review skipped')
        self.assertEqual([e['text'] for e in self.of_kind(sup, 'plan-review')],
                         ['design review skipped'])
        self.assertEqual(sup.state['draft_problems'], ['Story 2 names no files',
                                                       'the epic has no title'])
        # a later draft with no problems clears them
        self.scan(sup, 'design draft ready for review')
        self.assertEqual(sup.state['draft_problems'], [])
        self.assertFalse(problems.exists())
        # a broken list (another line before the ready line) is dropped
        self.scan(sup, 'design draft still has check problems:', '- x', 'something else',
                  'design draft ready for review')
        self.assertEqual(sup.state['draft_problems'], [])

    @staticmethod
    def review_ask(question, options=(patterns.REVIEW_EXTERNAL, patterns.REVIEW_SAME,
                                      patterns.REVIEW_SKIP)):
        return {'kind': 'question', 'question': question, 'options': list(options),
                'free_text': True}

    def next_of(self, sup, worker=None, **extra):
        """The `AP next` text of sup's saved state."""
        sup.save()
        out = dict(watch.report(sup.sdir, sup.state, 0), **extra)
        return watch.next_text(out, sup.sdir, worker)

    def test_next_names_the_design_review_and_its_epic(self):
        sup = self.design_sup()
        self.scan(sup, 'design epic written: docs/designs/e.md')
        sup.handle_prompt(self.review_ask(patterns.DESIGN_REVIEW_PICK_Q))
        text = self.next_of(sup)
        self.assertIn('· design review: which reviewer', text)
        self.assertIn('epic: docs/designs/e.md · round 1', text)
        self.assertNotIn('plan review', text)
        self.assertNotIn('plan:', text)
        sup.state['waiting'] = None
        self.scan(sup, 'plan review findings:', '  1. MAJOR: Story 2 is too wide')
        sup.handle_prompt(self.review_ask(patterns.REVIEW_APPLY_Q, ('All findings', 'None')))
        text = self.next_of(sup)
        self.assertIn('· design review: which findings', text)
        self.assertIn('epic: docs/designs/e.md · round 1', text)
        self.assertIn('  #1 MAJOR: Story 2 is too wide', text)
        # a plan review keeps its words
        self.sup.handle_prompt(self.review_ask(patterns.REVIEW_PICK_Q))
        text = self.next_of(self.sup)
        self.assertIn('· plan review: which reviewer', text)
        self.assertIn('plan: unknown · round 1', text)


def git(cwd, *args):
    subprocess.run(['git', '-c', 'user.email=t@t', '-c', 'user.name=t', *args], cwd=cwd,
                   check=True, capture_output=True)


class WorktreeResume(unittest.TestCase):
    PLAN = '# Plan\n### Task 1: a\n- [ ] one\n### Task 2: b\n- [ ] two\n'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        git(self.repo, 'init', '-q', '-b', 'master')
        (self.repo / 'README.md').write_text('x')
        git(self.repo, 'add', 'README.md')
        git(self.repo, 'commit', '-qm', 'init')
        # the source plan stays untracked on master, as after planning
        (self.repo / 'docs/plans').mkdir(parents=True)
        (self.repo / 'docs/plans/2026-11-14-cache.md').write_text(self.PLAN)
        self.sdir = base / 'session'
        (self.sdir / 'inbox').mkdir(parents=True)
        self.env = unittest.mock.patch.dict(os.environ, {
            'RALPHEX_CONFIG_DIR': str(base / 'no-global')})
        self.env.start()
        self.addCleanup(self.env.stop)

    def supervisor(self, *flags):
        target = 'docs/plans/2026-11-14-cache.md'
        common.write_json(self.sdir / 'session.json', {
            'kind': 'run', 'target': target, 'repo': str(self.repo),
            'argv': ['ralphex', '--no-color', target, *flags]})
        sup = supervisor.Supervisor(self.sdir)
        self.addCleanup(sup.log.close)
        return sup

    def make_branch_with_progress(self):
        """What a first --worktree attempt leaves: the branch with Task 1 ticked."""
        wt = self.repo / '.ralphex/worktrees/cache'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'cache', str(wt))
        (wt / 'docs/plans').mkdir(parents=True)
        (wt / 'docs/plans/2026-11-14-cache.md').write_text(self.PLAN.replace('- [ ] one', '- [x] one'))
        git(wt, 'add', '-A')
        git(wt, 'commit', '-qm', 'task 1')
        git(self.repo, 'worktree', 'remove', str(wt))  # the runner removes it when it exits

    def test_restart_continues_the_branch_without_resetting_ticks(self):
        self.make_branch_with_progress()
        sup = self.supervisor('--worktree', '--wait=900s')
        cwd, argv = sup.launch()
        wt = self.repo / '.ralphex/worktrees/cache'
        self.assertEqual(cwd, str(wt))
        self.assertEqual(argv, ['ralphex', '--no-color', 'docs/plans/2026-11-14-cache.md', '--wait=900s'])
        self.assertIn('- [x] one', (wt / 'docs/plans/2026-11-14-cache.md').read_text())
        self.assertEqual(sup.plan_progress()['done'], 1)
        # the existing worktree is reused on the next restart
        self.assertEqual(sup.launch()[0], str(wt))


class FieldReportFixes(unittest.TestCase):
    """The problems of a Windows run (ATH-2386): one test each."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_custom_codex_provider_skips_the_openai_login_check(self):
        home = self.root / 'codex'
        home.mkdir()
        with unittest.mock.patch.dict(os.environ, {'CODEX_HOME': str(home)}):
            self.assertIsNone(capabilities.codex_custom_provider())
            (home / 'config.toml').write_text('model = "x"\nmodel_provider = "conduit"\n\n'
                                              '[model_providers.conduit]\nname = "Conduit"\n')
            self.assertEqual(capabilities.codex_custom_provider(), 'conduit')
            (home / 'config.toml').write_text('model_provider = "openai"\n')
            self.assertIsNone(capabilities.codex_custom_provider())
            # a provider only inside a profile table is not the default one
            (home / 'config.toml').write_text('[profiles.x]\nmodel_provider = "conduit"\n')
            self.assertIsNone(capabilities.codex_custom_provider())

    def test_heartbeat_and_transcript_activity_in_the_supervisor(self):
        repo = self.root / 'repo'
        repo.mkdir()
        sdir = self.root / 'run'
        (sdir / 'inbox').mkdir(parents=True)
        common.write_json(sdir / 'session.json', {
            'kind': 'run', 'target': 'p.md', 'repo': str(repo), 'argv': ['ralphex', 'p.md'],
            'policy': timing.load_policy()})
        claude = self.root / 'claude'
        with unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(claude),
                                                   'CODEX_HOME': str(self.root / 'none')}):
            sup = supervisor.Supervisor(sdir)
            self.addCleanup(sup.log.close)
            sup.state['status'] = 'running'
            sup.scan_line('--- claude review 0: all findings ---')
            sup.scan_line('agrouter: selection: {"cli":"claude","model":"m","effort":"high"}')
            sup.step['at'] -= 4000
            sup.last_output -= 3000
            sup.last_news = common.now() - 4000
            transcript = claude / 'projects' / re.sub(r'[^A-Za-z0-9]', '-', str(repo.resolve()))
            transcript.mkdir(parents=True)
            (transcript / 's.jsonl').write_text('{}')
            sup.track_progress()
        kinds = [e['kind'] for e in sup.state['events']]
        self.assertIn('heartbeat', kinds)
        self.assertNotIn('stalled', kinds)  # the transcript shows the agent works
        beat = [e for e in sup.state['events'] if e['kind'] == 'heartbeat'][0]
        self.assertEqual((beat['minutes'], beat['active_min']), (67, 0))
