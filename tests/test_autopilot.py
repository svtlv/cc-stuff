"""Exercise the autopilot driver against a fake plan runner CLI."""
import argparse
import contextlib
import importlib
import json
import re
import os
import shlex
import shutil
from pathlib import Path
import pkgutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import types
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
    capabilities, common, docsconfig, doctor, events, grouped, hooks, ini, jobs, patterns, place,
    plancheck, readers, report, runcmd, sessions, sleepguard, supervisor, templates, timing,
    updates, wake, watch, worktree)
from autopilot_driver.layout import SAFETY_HEADING  # noqa: E402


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


def system_tool_path():
    """Keep git/Python available without inheriting model CLIs from the machine."""
    folders = [str(Path(shutil.which('git')).parent), str(Path(sys.executable).parent)]
    if os.name == 'nt':
        folders.append(str(Path(os.environ['SystemRoot']) / 'System32'))
    return os.pathsep.join(folders)


def runner_split(text):
    """Port of the runner's splitArgs (pkg/executor/executor.go): quotes and backslashes."""
    args, cur, quote, escaped = [], '', None, False
    for ch in text:
        if escaped:
            cur, escaped = cur + ch, False
        elif ch == '\\':
            escaped = True
        elif ch in '"\'':
            if quote is None:
                quote = ch
            elif quote == ch:
                quote = None
            else:
                cur += ch
        elif ch == ' ' and quote is None:
            if cur:
                args.append(cur)
            cur = ''
        else:
            cur += ch
    return args + ([cur] if cur else [])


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

    def commit_configs(self):
        """The runner refuses to branch from a dirty default branch; commit what a test wrote."""
        # -f: also the repository configs that setUp hid from Git
        subprocess.run(['git', 'add', '-A', '-f', '.'], cwd=self.repo, check=True)
        subprocess.run(['git', '-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-qm',
                        'configs'], cwd=self.repo, check=True, capture_output=True)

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

    def next_report(self, sid, timeout=20):
        res = subprocess.run([sys.executable, str(DRIVER), 'next', sid, '--timeout', str(timeout)],
                             cwd=self.repo, env=self.env, capture_output=True, text=True,
                             encoding='utf-8', timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout

    def test_next_wakes_once_per_prompt_with_short_text(self):
        sid = self.drive('plan', '--desc', 'add caching')['session']
        deadline = time.time() + 30
        text = ''
        while 'PROMPT' not in text and time.time() < deadline:
            text = self.next_report(sid)
        self.assertIn('PROMPT question', text)
        self.assertIn('question: Which cache backend?', text)
        self.assertIn('  2. In-memory, local', text)
        self.assertIn('recommended: none registered', text)
        self.assertIn(f'answer: AP answer {sid} --prompt ', text)
        self.assertLess(len(text), 1500)
        # the same prompt does not wake the chat again: only the timeout ends this call
        self.assertIn('NO NEWS', self.next_report(sid, timeout=2))
        # a new chat reattaching sees the open prompt again
        res = subprocess.run([sys.executable, str(DRIVER), 'next', sid, '--catch-up', '--timeout', '5'],
                             cwd=self.repo, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertIn('PROMPT question (id', res.stdout)
        self.drive('recommend', sid, '--choice', '2', '--reason', 'no new service')
        self.drive('answer', sid, '--choice', '2')
        text = ''
        while 'PROMPT draft' not in text and time.time() < deadline:
            text = self.next_report(sid)
        self.assertIn('draft: ', text)
        self.assertIn('--action revise --text', text)
        feedback = self.repo.parent / 'feedback.txt'
        feedback.write_text('keep $(NoWarn) as is\nand split', encoding='utf-8')
        self.drive('answer', sid, '--action', 'revise', '--text-file', str(feedback))
        while 'PROMPT draft' not in (text := self.next_report(sid)) and time.time() < deadline:
            pass
        self.drive('answer', sid, '--action', 'accept')
        while 'DONE' not in text and time.time() < deadline:
            text = self.next_report(sid)
        self.assertIn('DONE · plan file: docs/plans/cache.md', text)
        log = Path(self.drive('wait', sid, '--timeout', '1')['log']).read_text()
        self.assertIn('FEEDBACK: keep $(NoWarn) as is and split', log)

    def test_plan_question_revise_edit_accept(self):
        approved = 'docs/custom plans/cache.md'
        self.env['FAKE_PLAN_PATH'] = approved
        (self.repo / '.ralphex/config').write_text('plans_dir = docs/custom plans\n', encoding='utf-8')
        exclude = self.repo / '.git/info/exclude'
        existing_rules = exclude.read_bytes()
        sid = self.drive('plan', '--desc', 'add caching')['session']
        rep = self.until(sid, 'waiting')
        w = rep['waiting']
        self.assertEqual(w['kind'], 'question')
        self.assertEqual(w['question'], 'Which cache backend?')
        self.assertEqual(w['options'], ['Redis', 'In-memory, local'])
        self.drive('answer', sid, '--choice', '2')
        rep = self.until(sid, 'waiting', rep['seq'])
        self.assertEqual(rep['waiting']['kind'], 'draft')
        self.assertIn('# Plan: cache', Path(rep['waiting']['draft_file']).read_text())
        draft = Path(rep['waiting']['edited_file'])
        self.assertEqual(draft, self.repo.resolve() / 'docs/custom plans' / f'autopilot-draft.{sid}.MD')
        self.assertIn('# Plan: cache', draft.read_text(encoding='utf-8'))
        self.assertEqual(subprocess.run(['git', 'check-ignore', '-q', str(draft)],
                                        cwd=self.repo, env=self.env).returncode, 0)
        self.drive('answer', sid, '--action', 'revise', '--text', 'split\ninto two')
        rep = self.until(sid, 'waiting', rep['seq'])
        edited = Path(rep['waiting']['edited_file'])
        self.assertEqual(edited, draft)
        self.assertEqual(exclude.read_bytes(), existing_rules + b'autopilot-draft.*.MD\n')
        edited.write_text('EDITED BY USER\n')
        self.drive('answer', sid, '--action', 'edited')
        rep = self.until(sid, 'waiting', rep['seq'])
        self.drive('answer', sid, '--action', 'accept')
        rep = self.until(sid, 'done', rep['seq'])
        self.assertEqual(rep['plan_file'], approved)
        self.assertTrue((self.repo / approved).is_file())
        self.assertFalse(draft.exists())
        # planning goes through the router too: its selection is tracked like a run's
        self.assertEqual(rep['model'], {'cli': 'claude', 'model': 'claude-opus-5-5', 'effort': 'high'})
        plan_session = self.drive('report', sid)['sessions'][0]
        self.assertEqual(plan_session['models_used'], {'claude/claude-opus-5-5/high': 1})
        log = Path(rep['log']).read_text()
        for expected in ('ANSWER: In-memory, local', 'FEEDBACK: split into two',
                         'EDITED: EDITED BY USER', 'ANSWER-CONTINUE: n'):
            self.assertIn(expected, log)

    def test_runner_plan_review_is_relayed_with_defaults(self):
        env = dict(self.env, FAKE_MODE='plan-review',
                   AUTOPILOT_TIMEOUTS='question=1,draft=1,review_pick=1,review_apply=1')
        sid = self.drive('plan', '--desc', 'add caching', env=env)['session']
        rep = self.until(sid, 'done')
        # each prompt is open for 1 s only, so a loaded machine can miss one between two
        # `wait` calls: the timeline keeps them all
        sdir = Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid
        seen = {}
        for e in common.read_jsonl(sdir / 'events.jsonl'):
            w = e.get('prompt') if e['kind'] == 'waiting' else None
            review = (w or {}).get('review')
            if not review:
                continue
            seen[w['id']] = review
            if review['step'] == 'apply':
                text = watch.next_text(dict(rep, status='waiting', waiting=w), sdir)
                self.assertIn('plan review: which findings', text)
                self.assertIn('#3 MAJOR: Task 1 - wrong path src/a.py, the file is src/b.py', text)
                self.assertIn('default on no reply: 1,3', text)
        steps = [(r['step'], r['round'], r['default']['answer']) for r in seen.values()]
        self.assertEqual(steps, [('pick', 1, 'External reviewer'), ('apply', 1, '1,3'),
                                 ('pick', 2, 'Skip review')])
        first = list(seen.values())[0]
        self.assertEqual(first['plan_file'], 'docs/plans/cache.md')
        self.assertEqual([f['severity'] for f in list(seen.values())[1]['findings']],
                         ['CRITICAL', 'MINOR', 'MAJOR'])
        log = Path(rep['log']).read_text()
        for expected in ('REVIEWER: External reviewer', 'SELECTED: 1,3', 'REVIEWER: Skip review',
                         'ANSWER-CONTINUE: n'):
            self.assertIn(expected, log)
        self.assertIn('- [ ] test it', (self.repo / 'docs/plans/cache.md').read_text())
        report = self.drive('report', sid)
        timeouts = [(t['question'], t['chosen']) for t in report['timeouts']]
        self.assertIn(('Which findings should be applied?', '1,3'), timeouts)
        notes = [d['text'] for d in report['decisions'] if d['kind'] == 'note']
        self.assertIn('Plan review round 1 (External reviewer): 3 findings '
                      '(1 critical, 1 major, 1 minor)', notes)
        self.assertIn('Plan review: plan revised', notes)
        st = json.loads((Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid
                         / 'state.json').read_text())
        lines = [events.event_line(e) for e in st['events'] if e['kind'] == 'plan-review']
        self.assertIn('• Plan review: Plan revised.', lines)
        self.assertIn('• Plan review: Plan review skipped.', lines)

    def test_plan_review_of_an_existing_plan(self):
        plan = self.repo / 'docs/plans/p.md'
        plan.parent.mkdir(parents=True)
        plan.write_text('### Task 1: one\n- [ ] a\n')
        start = self.drive('plan-review', 'docs/plans/p.md')
        self.assertIn('--plan-review docs/plans/p.md', start['command'])
        sid = start['session']
        rep = self.until(sid, 'waiting')
        self.assertEqual(rep['waiting']['review']['plan_file'], 'docs/plans/p.md')
        self.drive('answer', sid, '--choice', '2')
        rep = self.until(sid, 'waiting', rep['seq'])
        self.assertEqual(rep['waiting']['review']['reviewer'], 'Same agent')
        self.drive('answer', sid, '--text', 'None', '--reason', 'all settled in chat')
        rep = self.until(sid, 'done', rep['seq'])
        self.assertEqual(rep['plan_file'], 'docs/plans/p.md')
        log = Path(rep['log']).read_text()
        for expected in ('REVIEWER: Same agent', 'SELECTED: None', 'ANSWER-CONTINUE: n'):
            self.assertIn(expected, log)
        self.assertIn('error', self.drive('plan-review', 'docs/plans/missing.md'))
        old = dict(self.env, AUTOPILOT_PLAN_REVIEW='0')
        self.assertIn('v1.7.0-windows.4', self.drive('plan-review', 'docs/plans/p.md', env=old)['error'])
        report = self.drive('doctor', '--json', env=old)
        self.assertTrue(any('has no plan review' in x for x in report['setup_incomplete']))
        # whether a retried review round keeps its session is reported, never a setup problem
        self.assertIn('resumes', report['cli']['review_resume'])
        self.assertFalse(any('session' in x for x in report['setup_incomplete']))

    def test_run_restarts_after_transient_failure(self):
        plan = self.repo / 'docs/plans/p.md'
        plan.parent.mkdir(parents=True)
        plan.write_text('### Task 1: one\n- [ ] a\n- [ ] b\n')
        sid = self.drive('run', '--plan', 'docs/plans/p.md')['session']
        rep = self.until(sid, 'done')
        self.assertEqual(rep['restarts'], 1)
        self.assertEqual(rep['tasks'], {'done': 2, 'total': 2, 'current_task': None})
        self.assertEqual(rep['phase'], 'code review')
        st = json.loads((Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid
                         / 'state.json').read_text())
        kinds = [e['kind'] for e in st['events']]
        self.assertIn('error', kinds)
        self.assertIn('restart', kinds)
        # the launch put the safety rules into the plan of the run
        self.assertEqual(plan.read_text(encoding='utf-8').count(SAFETY_HEADING), 1)

    def test_missing_tools_point_to_setup(self):
        env = {k: v for k, v in self.env.items()
               if k not in ('AUTOPILOT_CLI', 'AUTOPILOT_NO_ROUTER')}
        env['PATH'] = system_tool_path()
        shutil.rmtree(self.repo / '.ralphex')  # no repository config: the router is needed
        report = self.drive('doctor', '--json', env=env)
        self.assertEqual(len(report['missing_tools']), 2)
        err = self.drive('plan', '--desc', 'x', env=env)['error']
        self.assertIn('the plan runner (ralphex.windows) is not installed', err)
        self.assertIn('the model router (agrouter) is not installed', err)
        self.assertIn('autopilot-setup', err)
        env['AUTOPILOT_CLI'] = self.env['AUTOPILOT_CLI']
        err = self.drive('run', '--plan', 'missing.md', env=env)['error']
        self.assertNotIn('ralphex.windows', err)
        self.assertIn('the model router (agrouter) is not installed', err)

    def test_unanswered_prompts_take_recommendation_then_fallback(self):
        env = dict(self.env, AUTOPILOT_TIMEOUTS='question=2,draft=2')
        start = self.drive('plan', '--desc', 'add caching', env=env)
        sid, flow = start['session'], start['flow']
        rep = self.until(sid, 'waiting')
        self.assertLessEqual(rep['auto_answer_in_s'], 2)
        rec = self.drive('recommend', sid, '--choice', '2', '--reason', 'no new infra needed')
        self.assertEqual(rec['recommended'], 'In-memory, local')
        deadline = time.time() + 30
        while (rep['waiting'] or {}).get('kind') != 'draft' and time.time() < deadline:
            rep = self.wait(sid, rep['seq'])
        self.assertEqual(rep['waiting']['kind'], 'draft')
        # no recommendation for the draft: the fallback accepts it
        rep = self.until(sid, 'done', rep['seq'])
        plan = self.repo / 'docs/plans/cache.md'
        run = self.drive('run', '--plan', str(plan.relative_to(self.repo)), '--flow', flow)
        self.until(run['session'], 'done')
        self.drive('log', run['session'], '--kind', 'fix', '--text', 'fixed flaky test',
                   '--reason', 'same failure twice')
        report = self.drive('report', '--flow', flow)
        self.assertEqual([x['kind'] for x in report['sessions']], ['plan', 'run'])
        answers = [(d['by'], d['answer']) for d in report['decisions'] if d['kind'] == 'answer']
        self.assertEqual(answers, [('auto', 'In-memory, local'), ('auto', 'accept'),
                                   ('autopilot', 'no')])
        kinds = [d['kind'] for d in report['decisions']]
        self.assertIn('recovery', kinds)
        self.assertIn('fix', kinds)
        auto = [d for d in report['decisions'] if d['by'] == 'auto']
        self.assertIn('recommended', auto[0]['reason'])
        self.assertIn('no new infra needed', auto[0]['reason'])
        self.assertIn('accepted the draft', auto[1]['reason'])
        # agent-level timeout, logged the way the skills log "implement now" on no reply
        self.drive('log', run['session'], '--kind', 'decision', '--by', 'auto',
                   '--text', 'Implement now', '--question', 'Implement the plan now?',
                   '--waited', '60', '--reason', 'plan accepted, tests included')
        timeouts = self.drive('report', '--flow', flow)['timeouts']
        self.assertEqual([(t['chosen'], t['recommended']) for t in timeouts],
                         [('In-memory, local', True), ('accept', False), ('Implement now', True)])
        self.assertEqual(timeouts[0]['question'], 'Which cache backend?')
        self.assertTrue(all(t['waited_min'] is not None for t in timeouts))
        self.assertEqual(timeouts[2]['waited_min'], 60)
        self.assertIn('tests included', timeouts[2]['reason'])
        # the report's first section: every choice the user did not make, user answers and notes left out
        self.drive('log', run['session'], '--kind', 'note', '--text', 'watching the run')
        self.drive('log', run['session'], '--kind', 'decision', '--by', 'user', '--text', 'Use Redis')
        without = self.drive('report', '--flow', flow)['without_user']
        chosen = [w['chosen'] for w in without]
        self.assertTrue({'In-memory, local', 'accept', 'no', 'fixed flaky test',
                         'Implement now'} <= set(chosen))
        self.assertNotIn('Use Redis', chosen)
        self.assertNotIn('watching the run', chosen)
        self.assertNotIn('user', {w['by'] for w in without})
        self.assertIn('agent', {w['by'] for w in without})

    def test_milestones_report_each_task_with_its_model_and_commit(self):
        env = dict(self.env, FAKE_MODE='milestones', AUTOPILOT_PROGRESS_S='0.3',
                   GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@example.com',
                   GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@example.com')
        plan = self.repo / 'p.md'
        plan.write_text('# Plan\n### Task 1: one\n- [ ] a\n- [ ] b\n### Task 2: two\n- [ ] c\n')
        subprocess.run(['git', 'add', '-A'], cwd=self.repo, check=True, env=env)
        subprocess.run(['git', 'commit', '-q', '-m', 'init'], cwd=self.repo, check=True, env=env)
        sid = self.drive('run', '--plan', 'p.md', env=env)['session']
        updates, since = [], 0
        deadline = time.time() + 40
        while time.time() < deadline:
            rep = self.wait(sid, since)
            updates += rep['updates']
            since = rep['seq']
            if rep['status'] == 'done':
                break
        self.assertEqual([u for u in updates if not u.startswith('✓ Run')], [
            '▶ Task 1/2 started: one · claude-opus-5-5 (xhigh) · chosen by agrouter · steps 0/3'
            '\n   Plan: a; b',
            '✓ Task 1/2 done in 0 min: one · claude-opus-5-5 (xhigh) · steps 2/3 · '
            + updates[1].split('\n')[0].rsplit(' · ', 1)[1]
            + '\n   Done: a; b · 1 file (+2 -0): cache.py',
            '⚠ Router fallback on Task 2/2: two: Model routing timed out (classifier_timeout, '
            'classify stage). Not chosen by agrouter; runs on claude defaults: model '
            'claude-opus-5-5 (verified default), effort unknown (claude did not report it).',
            '▶ Task 2/2 started: two · claude-opus-5-5 (default effort) [router fallback] · '
            'claude default (router fallback) · steps 2/3\n   Plan: c',
            '✓ Task 2/2 done in 0 min: two · claude-opus-5-5 (default effort) [router fallback] · '
            'steps 3/3 · ' + updates[4].split('\n')[0].rsplit(' · ', 1)[1] + '\n   Done: c',
            '▶ Code review: claude review 1 · claude-opus-5-5 (high) · chosen by agrouter',
            updates[6]])
        self.assertTrue(updates[1].split('\n')[0].endswith(' Task 1: one'))
        self.assertTrue(updates[4].split('\n')[0].endswith(' Task 2: two'))
        self.assertRegex(updates[6], r'^• Commit [0-9a-f]+: fix: review finding$')
        session = self.drive('report', sid)['sessions'][0]
        log = session['task_log']
        self.assertEqual(log['Task 1: one']['models'], ['claude-opus-5-5 (xhigh)'])
        self.assertEqual((log['Task 1: one']['about'], log['Task 1: one']['did'],
                          log['Task 1: one']['changes']), ('a; b', 'a; b', '1 file (+2 -0): cache.py'))
        self.assertTrue(log['Task 2: two']['commit'].endswith('Task 2: two'))
        self.assertEqual(session['models_used'], {'claude/claude-opus-5-5/xhigh': 1,
                                                  'claude/claude-opus-5-5/? (router fallback)': 1,
                                                  'claude/claude-opus-5-5/high': 1})
        # a fallback is not an error, and the report and decision log keep it
        self.assertEqual(session['errors'], [])
        [fb] = session['router_fallbacks']
        self.assertEqual((fb['code'], fb['title'], fb['fields']),
                         ('classifier_timeout', 'Task 2: two', ['model', 'effort']))
        decisions = self.drive('report', sid)['decisions']
        [d] = [d for d in decisions if d['by'] == 'agrouter']
        self.assertEqual(d['text'], 'Task 2: two: not routed, ran on claude defaults: model '
                         'claude-opus-5-5 (verified default), effort unknown (claude did not report it)')
        self.assertEqual(d['reason'], 'Model routing timed out (classifier_timeout)')

    def milestone_env(self):
        env = dict(self.env, FAKE_MODE='milestones', AUTOPILOT_PROGRESS_S='0.3',
                   CLAUDE_CODE_SESSION_ID='chat-1',
                   GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@example.com',
                   GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@example.com')
        plan = self.repo / 'p.md'
        plan.write_text('# Plan\n### Task 1: one\n- [ ] a\n- [ ] b\n### Task 2: two\n- [ ] c\n')
        subprocess.run(['git', 'add', '-A'], cwd=self.repo, check=True, env=env)
        subprocess.run(['git', 'commit', '-q', '-m', 'init'], cwd=self.repo, check=True, env=env)
        return env

    def hook(self, event, env, chat='chat-1'):
        res = subprocess.run([sys.executable, str(DRIVER), 'hook', event], cwd=self.repo, env=env,
                             input=json.dumps({'session_id': chat, 'cwd': str(self.repo)}),
                             capture_output=True, text=True, timeout=30)
        return json.loads(res.stdout) if res.stdout.strip() else None

    def until_plan_seen(self, sid):
        """Wait for the next look of the supervisor at the plan: a task that it never saw open is
        no news when it is done. The test has seen the last event, so the next save of the state
        comes after that look."""
        state = Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid / 'state.json'
        saved, deadline = common.read_json(state)['updated'], time.time() + 30
        while common.read_json(state)['updated'] == saved:
            self.assertLess(time.time(), deadline, 'the supervisor does not read the plan')
            time.sleep(0.1)

    def test_stop_after_task_then_resume_with_the_same_flow(self):
        gate = Path(self.tmp.name) / 'gate'  # task 1 ends only after the stop was announced
        env = dict(self.milestone_env(), FAKE_GATE=str(gate),
                   FAKE_GATE_2=str(gate.with_name('closed')))  # task 2 starts in no case
        start = self.drive('run', '--plan', 'p.md', env=env)
        sid = start['session']
        rep = self.wait(sid)
        while not any(u.startswith('▶ Task 1/2') for u in rep['updates']):
            rep = self.wait(sid, rep['seq'])
        self.assertEqual(self.drive('stop', sid, '--after-task', env=env)['status'], 'stop queued')
        updates = []
        deadline = time.time() + 30
        while time.time() < deadline:
            rep = self.wait(sid, rep['seq'])
            updates += rep['updates']
            if any(u.startswith('⏸') for u in updates) and not gate.exists():
                self.until_plan_seen(sid)
                gate.write_text('go')
            if rep['status'] in ('stopped', 'done', 'failed'):
                break
        self.assertEqual(rep['status'], 'stopped')
        self.assertEqual(updates[0], '⏸ Will stop after Task 1/2 finishes (one).')
        self.assertTrue(updates[1].startswith('✓ Task 1/2 done'), updates)
        self.assertEqual(updates[-1], '■ Stopped after Task 1/2. Say "resume" to continue from the next one.')
        self.assertIn('- [ ] c', (self.repo / 'p.md').read_text())  # task 2 untouched
        plan = self.repo / 'p.md'  # a plan of an earlier driver has no safety rules
        plan.write_text(plan.read_text(encoding='utf-8').replace(SAFETY_HEADING, '## Old'),
                        encoding='utf-8')
        resumed = self.drive('resume', sid, env=env)
        self.assertEqual(plan.read_text(encoding='utf-8').count(SAFETY_HEADING), 1)
        texts = [d['text'] for d in
                 common.read_jsonl(Path(resumed['state_dir']) / 'decisions.jsonl')]
        self.assertIn('exact resume lost: the plan got the safety rules', texts)
        self.assertNotIn('session not resumable: executor changed', texts)
        self.assertEqual(resumed['flow'], start['flow'])
        self.assertNotEqual(resumed['session'], sid)
        self.drive('stop', resumed['session'], env=env)

    def test_one_watcher_catch_up_and_hooks_keep_the_owner_in_charge(self):
        env = self.milestone_env()
        sid = self.drive('run', '--plan', 'p.md', env=env)['session']
        first = subprocess.Popen([sys.executable, str(DRIVER), 'wait', sid, '--timeout', '60',
                                  '--since', '999'], cwd=self.repo, env=env,
                                 stdout=subprocess.PIPE, text=True)
        time.sleep(1.5)
        # a second wait takes over; the first one leaves without reporting anything
        self.drive('wait', sid, '--timeout', '1', '--since', '999', env=env)
        out, _ = first.communicate(timeout=10)
        self.assertTrue(json.loads(out.strip().splitlines()[-1])['superseded'])
        while self.drive('watch-status', sid, env=env)['sessions'][0]['alive']:
            time.sleep(0.5)
        # nobody saw the run end: the hooks speak up, only the owner chat is held back
        context = self.hook('prompt', env)['hookSpecificOutput']['additionalContext']
        self.assertIn(sid, context)
        self.assertIn('This chat started it', context)
        self.assertEqual(self.hook('stop', env)['decision'], 'block')
        self.assertIsNone(self.hook('stop', env, chat='other-chat'))
        self.assertIn('Another chat started it',
                      self.hook('session-start', env, chat='other-chat')
                      ['hookSpecificOutput']['additionalContext'])
        # reattaching posts every missed line, in order
        caught = self.drive('wait', sid, '--catch-up', env=env)['updates']
        self.assertTrue(caught[0].startswith('▶ Task 1/2 started'), caught)
        self.assertEqual(caught[-1], '✓ Run finished. Writing the final report.')
        self.assertEqual(self.drive('wait', sid, '--catch-up', env=env)['updates'], [])
        self.drive('mark-reported', sid, env=env)
        self.assertIsNone(self.hook('stop', env))
        self.assertIsNone(self.hook('prompt', env))

    def test_unwatched_run_wakes_its_chat_by_typing_into_its_tab(self):
        env = self.milestone_env()
        typed = Path(self.tmp.name) / 'typed.txt'
        bindir = Path(self.tmp.name) / 'faketmux'
        bindir.mkdir()
        # a fake tmux: the wake line follows send-keys -l
        python_tool(bindir / 'tmux', 'import sys\nargs = sys.argv[1:]\nif "-l" in args:\n'
                    f'    open({str(typed)!r}, "a").write(args[args.index("-l") + 1] + "\\n")\n')
        env.update(TMUX_PANE='%1', PATH=str(bindir) + os.pathsep + env.get('PATH', ''))
        env.pop('AUTOPILOT_WAKE', None)
        env.update(AUTOPILOT_WAKE_AFTER_S='1',
                   AUTOPILOT_WAKE_EVERY_S='3', AUTOPILOT_LINGER_S='60', AUTOPILOT_WAKE_CHECK_S='0.5')
        sid = self.drive('run', '--plan', 'p.md', env=env)['session']
        # nobody waits: the supervisor types the wake line into the owner's tab
        deadline = time.time() + 30
        while time.time() < deadline and not typed.exists():
            time.sleep(0.5)
        line = typed.read_text().splitlines()[0]
        self.assertTrue(line.startswith(f'autopilot: reattach to run {sid} ('), line)
        st = lambda: self.drive('watch-status', sid, env=env)['sessions'][0]
        while st()['alive']:
            time.sleep(0.5)
        # the run is over but unreported: the supervisor lingers and keeps waking
        state = json.loads((Path(env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid / 'state.json').read_text())
        self.assertTrue(common.pid_alive(state['pid']))
        deadline = time.time() + 20
        while 'ended (done)' not in typed.read_text() and time.time() < deadline:
            time.sleep(0.5)
        self.assertIn('ended (done)', typed.read_text())
        self.drive('wait', sid, '--catch-up', env=env)
        self.drive('mark-reported', sid, env=env)
        deadline = time.time() + 20
        while common.pid_alive(state['pid']) and time.time() < deadline:
            time.sleep(0.5)
        self.assertFalse(common.pid_alive(state['pid']))  # reported: the supervisor leaves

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

    def test_runner_limit_wait_is_tracked_not_reported_as_errors(self):
        start, _ = self.start_run('limit-wait')
        self.assertIn('--wait=900s', start['command'])
        rep = self.wait(start['session'])
        self.assertEqual(rep['status'], 'running')
        self.assertEqual(rep['limit']['tool'], 'claude')
        self.assertEqual(rep['limit']['resets'], '2099-01-01T00:00:00Z')
        self.assertGreater(rep['limit']['resets_in_s'], 10 ** 8)
        rep = self.until(start['session'], 'done', rep['seq'])
        st = self.state(start['session'])
        kinds = [e['kind'] for e in st['events']]
        self.assertEqual(kinds.count('limit'), 1)
        self.assertIn('limit-retry', kinds)
        self.assertIn('limit-cleared', kinds)
        self.assertNotIn('error', kinds)
        self.assertEqual(st['restarts'], [])
        self.assertIsNone(rep['limit'])
        report = self.drive('report', start['session'])
        texts = [d.get('text', '') for d in report['decisions']]
        self.assertTrue(any(t.startswith('added --wait') for t in texts))
        self.assertTrue(any('waiting on a claude rate limit' in t for t in texts))
        self.assertTrue(any('rate limit cleared' in t for t in texts))

    def test_limit_exit_waits_for_reset_then_restarts(self):
        start, _ = self.start_run('limit-exit')
        rep = self.until(start['session'], 'done')
        st = self.state(start['session'])
        self.assertEqual([r['category'] for r in st['restarts']], ['limit'])
        limit_events = [e for e in st['events'] if e['kind'] == 'limit']
        self.assertEqual(limit_events[0]['handled_by'], 'autopilot')
        self.assertLessEqual(limit_events[0]['wait_s'], 5)

    def test_long_limit_is_handed_to_the_agent(self):
        start, _ = self.start_run('limit-long')
        rep = self.until(start['session'], 'failed')
        failed = [e for e in rep['new_events'] if e['kind'] == 'failed'][-1]
        self.assertEqual(failed['category'], 'limit')
        self.assertIn('needs a decision', failed['reason'])
        self.assertGreater(failed['resets_in_s'], 30000)

    def test_host_session_vars_do_not_reach_the_runner(self):
        env = dict(self.env, CLAUDECODE='1', CODEX_SANDBOX='seatbelt', CODEX_THREAD_ID='t')
        plan = self.repo / 'p.md'
        plan.write_text('### Task 1: a\n- [ ] a\n')
        sid = self.drive('run', '--plan', 'p.md', env=dict(env, FAKE_MODE='env'))['session']
        rep = self.until(sid, 'done')
        self.assertIn('LEAKED=', Path(rep['log']).read_text())
        self.assertNotIn('LEAKED=C', Path(rep['log']).read_text())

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

    def test_session_json_records_the_launch_and_no_session_variable_reaches_the_runner(self):
        start, meta, log = self.run_from_a_chat()
        self.assertEqual(start['launch_method'], 'popen')  # the test hook forces the plain start
        launch = dict(meta['launch'])
        guard = launch.pop('sleep_guard')  # the test hook holds no real power assertion
        self.assertEqual((guard['active'], guard['tool']), (False, None))
        self.assertIn('AUTOPILOT_SLEEP_GUARD', guard['reason'])
        self.assertEqual(launch, {'method': 'popen', 'label': '', 'host_vars': [],
                                  'kept_account_vars': []})
        self.assertIn('HOSTVARS=\n', log)
        self.assertIn('KEPT=\n', log)
        self.assertIn('LEAKED=\n', log)

    def test_a_token_login_keeps_its_value_and_shows_only_its_name(self):
        start, meta, log = self.run_from_a_chat(CLAUDE_CODE_OAUTH_TOKEN='secret-oauth-token')
        self.assertEqual(meta['launch']['host_vars'], [])
        self.assertEqual(meta['launch']['kept_account_vars'], ['CLAUDE_CODE_OAUTH_TOKEN'])
        self.assertIn('CLAUDE_CODE_OAUTH_TOKEN', meta['login_vars'])  # the names only
        self.assertIn('HOSTVARS=\n', log)
        self.assertIn('KEPT=CLAUDE_CODE_OAUTH_TOKEN\n', log)
        self.assertNotIn('secret-oauth-token', json.dumps(meta))

    def test_running_model_and_executor_are_reported(self):
        plan = self.repo / 'p.md'
        plan.write_text('### Task 1: a\n- [ ] a\n')
        env = dict(self.env, FAKE_MODE='codex-banner')
        start = self.drive('run', '--plan', 'p.md', '--', '--codex', env=env)
        sid = start['session']
        deadline, model = time.time() + 20, None
        while time.time() < deadline and (model or {}).get('effort') != 'high':
            model = self.state(sid).get('model')
            time.sleep(0.1)
        self.assertEqual(model, {'cli': 'codex', 'model': 'gpt-6.1-sol', 'effort': 'high'})
        rep = self.until(sid, 'done')
        self.assertEqual(rep['executor'], 'codex')
        report = self.drive('report', sid)['sessions'][0]
        self.assertEqual(report['models_used'], {'codex/gpt-6.1-sol/high': 1,
                                                 'claude/claude-opus-5-5/medium': 1})
        self.assertEqual(rep['model'], {'cli': 'claude', 'model': 'claude-opus-5-5', 'effort': 'medium'})
        self.assertEqual(rep['phase'], 'external review')
        self.assertNotIn('error', [e['kind'] for e in self.state(sid)['events']])

    def test_reminder_then_extend_then_never(self):
        # reminder 5 s after the prompt, auto-answer 10 s after it: wide enough windows for
        # until() to see the prompt before the reminder, and for extend before the deadline
        env = dict(self.env, AUTOPILOT_TIMEOUTS='question=10,question.remind=5')
        sid = self.drive('plan', '--desc', 'add caching', env=env)['session']
        rep = self.until(sid, 'waiting')
        self.assertEqual(rep['auto_answer'], 'question')
        # the open prompt does not wake wait again; the reminder does
        rep = self.wait(sid, rep['seq'])
        self.assertEqual([e['kind'] for e in rep['new_events']], ['reminder'])
        form = rep['new_events'][0]['text']  # the whole form of the prompt, to show it again
        self.assertTrue(form.startswith('Question prompt '))
        self.assertIn('Reply your answer as text.', form)
        self.drive('extend', sid, '--never')
        time.sleep(6)  # past the old 10 s deadline
        rep = self.drive('wait', sid, '--timeout', '1', '--since', str(rep['seq']))
        self.assertEqual(rep['status'], 'waiting')
        self.assertIsNone(rep['auto_answer_in_s'])
        decisions = self.drive('report', sid)['decisions']
        self.assertEqual(decisions[-1]['text'], 'more time to answer: no auto-answer')
        self.drive('stop', sid)

    def test_run_refuses_a_plan_the_runner_cannot_use(self):
        (self.repo / 'design.md').write_text('# Design\n## 1. Decision\nCache it.\n')
        err = self.drive('run', '--plan', 'design.md')['error']
        self.assertIn('cannot use this plan', err)
        self.assertIn('--redesign', err)

    def until_phase(self, sid, phase):
        deadline = time.time() + 20
        while time.time() < deadline:
            if self.state(sid).get('phase') == phase:
                return
            time.sleep(0.1)
        self.fail(f'never reached phase {phase}')

    def test_skip_review_breaks_the_running_external_review(self):
        start, _ = self.start_run('review')
        self.until_phase(start['session'], 'external review')
        self.assertEqual(self.drive('skip-review', start['session'])['when'], 'now')
        rep = self.until(start['session'], 'done')
        self.assertIn('ARGS-NONE' if os.name == 'nt' else 'manual break requested',
                      Path(rep['log']).read_text())
        texts = [d.get('text') for d in self.drive('report', start['session'])['decisions']]
        self.assertIn('skip the external code review', texts)

    def test_skip_review_is_queued_until_the_review_starts(self):
        start, _ = self.start_run('review-later')
        self.until_phase(start['session'], 'implementing tasks')
        self.assertEqual(self.drive('skip-review', start['session'])['when'],
                         'when the external review starts')
        rep = self.until(start['session'], 'done')
        self.assertIn('ARGS-NONE' if os.name == 'nt' else 'manual break requested',
                      Path(rep['log']).read_text())

    def test_codex_failing_in_review_restarts_without_it(self):
        start, _ = self.start_run('codex-down')
        rep = self.until(start['session'], 'done')
        self.assertIn('ARGS-NONE', Path(rep['log']).read_text())
        st = self.state(start['session'])
        self.assertEqual([r['category'] for r in st['restarts']], ['review-skipped'])

    def test_unusable_codex_review_is_skipped_at_start(self):
        env = dict(self.env, FAKE_MODE='env')
        env.pop('AUTOPILOT_CODEX_LOGIN_OK')
        env['PATH'] = system_tool_path()
        claude_only = self.fakebin / 'only-claude'
        claude_only.mkdir()
        for tool in self.fakebin.glob('claude*'):
            shutil.copy2(tool, claude_only / tool.name)
        env['PATH'] = str(claude_only) + os.pathsep + env['PATH']
        plan = self.repo / 'p.md'
        plan.write_text('### Task 1: a\n- [ ] a\n')
        start = self.drive('run', '--plan', 'p.md', env=env)
        self.assertIn('--external-review-tool=none', start['command'])
        self.until(start['session'], 'done')
        decisions = self.drive('report', start['session'])['decisions']
        skip = [d for d in decisions if d.get('text') == 'skipped the external code review for this run']
        self.assertEqual(skip[0]['reason'], 'codex is not installed')

    def test_only_codex_can_run_and_claude_plan_review_is_skipped(self):
        (self.repo / '.ralphex').mkdir(exist_ok=True)
        (self.repo / '.ralphex/config').write_text('executor = codex\n')
        (self.repo / '.autopilot').mkdir(exist_ok=True)
        (self.repo / '.autopilot/config').write_text('[timeouts]\ndecide = 1h\n')
        env = dict(self.env, FAKE_CLAUDE_LOGIN='0', FAKE_MODE='env')
        cap = self.drive('doctor', '--json', env=env)['reviews']
        self.assertTrue(cap['codex']['usable'])
        self.assertFalse(cap['claude']['usable'])
        self.assertIn('claude auth login', cap['claude']['reason'])
        # the runner offers no External reviewer under the Codex executor: Same agent reviews
        self.assertEqual(cap['plan_review']['recommended'], 'Same agent')
        self.assertEqual({o['option']: o['usable'] for o in cap['plan_review']['options']},
                         {'External reviewer': False, 'Same agent': True, 'Skip review': True})
        plan = self.repo / 'p.md'
        plan.write_text('### Task 1: a\n- [ ] a\n')
        self.commit_configs()
        start = self.drive('run', '--plan', 'p.md', env=env)
        self.assertEqual(start['executor'], 'codex')
        self.until(start['session'], 'done')

    def test_claude_unavailable_falls_back_at_start_without_changing_config(self):
        (self.repo / '.ralphex').mkdir(exist_ok=True)
        config = self.repo / '.ralphex/config'
        config.write_text('plan_model = opus:high\nreview_model = sonnet:medium\n')
        before = config.read_bytes()
        env = dict(self.env, FAKE_CLAUDE_LOGIN='0', FAKE_MODE='env')
        self.commit_configs()
        (self.repo / 'p.md').write_text('### Task 1: a\n- [ ] a\n')
        start = self.drive('run', '--plan', 'p.md', '--', '--task-model', 'opus:high', env=env)
        self.assertEqual(start['executor'], 'codex')
        self.assertIn('--codex', start['command'])
        self.assertIn('--task-model=:', start['command'])
        self.assertNotIn('opus', start['command'])
        self.until(start['session'], 'done')
        self.assertEqual(config.read_bytes(), before)
        decisions = self.drive('report', start['session'])['decisions']
        self.assertTrue(any('switched this session' in d.get('text', '') for d in decisions))

    def test_claude_disappearing_mid_run_falls_back_once_and_keeps_finished_steps(self):
        (self.repo / 'p.md').write_text('### Task 1: a\n- [x] done\n- [ ] remaining\n')
        start = self.drive('run', '--plan', 'p.md', env=dict(self.env, FAKE_MODE='claude-down'))
        rep = self.until(start['session'], 'done')
        self.assertEqual(rep['executor'], 'codex')
        self.assertIn('CODEX-FALLBACK', Path(rep['log']).read_text())
        self.assertEqual((self.repo / 'p.md').read_text().count('- [x]'), 2)
        self.assertEqual([r['category'] for r in self.state(start['session'])['restarts']],
                         ['executor-fallback'])

    def test_planning_falls_back_to_codex_and_stays_plan_only(self):
        start = self.drive('plan', '--desc', 'add caching',
                           env=dict(self.env, FAKE_CLAUDE_LOGIN='0',
                                    AUTOPILOT_TIMEOUTS='question=1,draft=1'))
        self.assertEqual(start['executor'], 'codex')
        rep = self.until(start['session'], 'done')
        self.assertIn('ANSWER-CONTINUE: n', Path(rep['log']).read_text())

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

    def test_run_fatal_error_stops_without_restart(self):
        plan = self.repo / 'p.md'
        plan.write_text('### Task 1: a\n- [ ] a\n')
        env = dict(self.env, FAKE_FATAL='1')
        sid = self.drive('run', '--plan', 'p.md', env=env)['session']
        rep = self.until(sid, 'failed')
        self.assertEqual(rep['restarts'], 0)
        self.assertIn('unknown flag', rep['last_error'])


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

    def doctor_json(self):
        res = subprocess.run([sys.executable, str(DRIVER), 'doctor', '--json'], cwd=self.repo,
                             env=self.env, capture_output=True, text=True, encoding='utf-8',
                             timeout=60)
        self.assertTrue(res.stdout.strip(), res.stderr)
        return json.loads(res.stdout.strip().splitlines()[-1])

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

    def test_doctor_has_the_launch_keys_and_the_sleep_note(self):
        report = self.doctor_json()
        self.assertIn(report['supervisor_launch']['preferred'], jobs.METHODS)
        self.assertIn('present and still fail', report['supervisor_launch']['note'])
        self.assertIn('systemd-run', report['supervisor_launch']['note'])
        self.assertEqual(report['sessions'], [])
        guard = report['sleep_guard']
        self.assertEqual(sorted(guard), ['available', 'note', 'reason', 'tool'])
        self.assertIn('lid close', guard['note'])
        self.assertIn('sleep command', guard['note'])

    def test_doctor_shows_the_recorded_method_next_to_the_preferred_one(self):
        self.add_session('s-launchd', {
            'method': 'launchd', 'label': 'autopilot-s-launchd-ab12cd', 'host_vars': [],
            'kept_account_vars': ['CLAUDE_CODE_OAUTH_TOKEN'],
            'sleep_guard': {'tool': 'caffeinate', 'active': True, 'reason': None}})
        report = self.doctor_json()
        self.assertIn(report['supervisor_launch']['preferred'], jobs.METHODS)
        self.assertEqual(report['sessions'], [{
            'session': 's-launchd', 'method': 'launchd', 'label': 'autopilot-s-launchd-ab12cd',
            'host_vars': [], 'kept_account_vars': ['CLAUDE_CODE_OAUTH_TOKEN'],
            'sleep_guard': {'tool': 'caffeinate', 'active': True, 'reason': None}}])
        self.assertEqual([x['session'] for x in report['active_sessions']], ['s-launchd'])

    def test_a_session_from_before_the_launch_record_shows_no_method(self):
        self.add_session('s-old')
        entry = self.doctor_json()['sessions'][0]
        self.assertEqual((entry['session'], entry['method'], entry['host_vars']),
                         ('s-old', None, None))

    def test_a_finished_session_is_not_listed(self):
        self.add_session('s-gone', {'method': 'popen', 'label': '', 'host_vars': [],
                                    'kept_account_vars': []}, alive=False)
        self.assertEqual(self.doctor_json()['sessions'], [])

    def test_the_reason_of_a_guard_that_failed_in_an_active_session_is_shown(self):
        self.add_session('s-fail', {
            'method': 'popen', 'label': '', 'host_vars': [], 'kept_account_vars': [],
            'sleep_guard': {'tool': 'systemd-inhibit', 'active': False,
                            'reason': 'systemd-inhibit exited with code 1: access denied'}})
        report = self.doctor_json()
        self.assertEqual(report['sleep_guard']['reason'],
                         'systemd-inhibit exited with code 1: access denied')

    def test_no_secret_value_reaches_the_report(self):
        self.env['CLAUDE_CODE_OAUTH_TOKEN'] = 'secret-oauth-token'
        self.add_session('s-token', {'method': 'popen', 'label': '', 'host_vars': [],
                                     'kept_account_vars': ['CLAUDE_CODE_OAUTH_TOKEN']})
        res = subprocess.run([sys.executable, str(DRIVER), 'doctor', '--json'], cwd=self.repo,
                             env=self.env, capture_output=True, text=True, encoding='utf-8',
                             timeout=60)
        self.assertNotIn('secret-oauth-token', res.stdout)
        self.assertIn('CLAUDE_CODE_OAUTH_TOKEN', res.stdout)

    def test_the_text_form_of_doctor_prints_the_new_keys(self):
        res = subprocess.run([sys.executable, str(DRIVER), 'doctor'], cwd=self.repo, env=self.env,
                             capture_output=True, text=True, encoding='utf-8', timeout=60)
        for key in ('supervisor_launch:', 'sessions:', 'sleep_guard:', 'wake:'):
            self.assertIn(key, res.stdout)

    def test_doctor_cannot_confirm_a_host_auto_continue_and_names_the_fallback(self):
        wake_key = self.doctor_json()['wake']
        self.assertEqual(wake_key['auto_continue'], 'unconfirmed')
        self.assertIn(wake_key['fallback'], ('tab', 'agent', 'notification', 'none'))
        self.assertIn('cannot confirm', wake_key['text'])


class DoctorSleepGuardReport(unittest.TestCase):
    """The pure parts of the new doctor keys, with a patched tool lookup."""

    def available(self, **found):
        base = {'tool': 'caffeinate', 'available': True, 'reason': None}
        return unittest.mock.patch.object(sleepguard, 'availability',
                                          return_value=dict(base, **found))

    def entry(self, guard):
        return {'session': 's', 'method': 'popen', 'label': '', 'host_vars': [],
                'kept_account_vars': [], 'sleep_guard': guard}

    def test_an_available_guard_has_no_reason(self):
        with self.available():
            report = doctor.sleep_guard_report([self.entry(
                {'tool': 'caffeinate', 'active': True, 'reason': None})])
        self.assertEqual((report['tool'], report['available'], report['reason']),
                         ('caffeinate', True, None))
        self.assertEqual(report['note'], doctor.SLEEP_NOTE)

    def test_a_missing_tool_gives_the_reason_of_the_system(self):
        with self.available(tool='systemd-inhibit', available=False,
                            reason='tail is not installed'):
            report = doctor.sleep_guard_report([])
        self.assertEqual((report['available'], report['reason']),
                         (False, 'tail is not installed'))

    def test_the_failure_of_a_session_comes_before_the_reason_of_the_system(self):
        with self.available(available=False, reason='tail is not installed'):
            report = doctor.sleep_guard_report([
                self.entry({'tool': 'systemd-inhibit', 'active': False, 'reason': 'logind denied'}),
                self.entry(None)])
        self.assertEqual(report['reason'], 'logind denied')

    def test_a_session_with_no_guard_record_is_no_failure(self):
        with self.available():
            self.assertIsNone(doctor.sleep_guard_report([self.entry(None)])['reason'])

    def test_active_launches_reads_the_session_files_of_the_state_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / 'sessions' / 's1'
            sdir.mkdir(parents=True)
            (sdir / 'session.json').write_text(json.dumps({'kind': 'run', 'launch': {
                'method': 'systemd-run', 'label': 'autopilot-s1-aa', 'host_vars': [],
                'kept_account_vars': []}}), encoding='utf-8')
            with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': tmp}):
                found = doctor.active_launches([{'session': 's1'}, {'session': 'missing'}])
        self.assertEqual([x['method'] for x in found], ['systemd-run', None])
        self.assertEqual(found[0]['label'], 'autopilot-s1-aa')
        self.assertEqual(found[1]['host_vars'], None)

    def test_a_launch_record_that_is_not_an_object_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / 'sessions' / 's1'
            sdir.mkdir(parents=True)
            (sdir / 'session.json').write_text(json.dumps({'kind': 'run', 'launch': 'bad'}),
                                               encoding='utf-8')
            with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': tmp}):
                found = doctor.active_launches([{'session': 's1'}])
        self.assertIsNone(found[0]['method'])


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

    def _supervisor_in(self, tmp):
        directory = Path(tmp)
        (directory / 'session.json').write_text(json.dumps({
            'repo': tmp, 'argv': ['ralphex', 'plan.md']}))
        return supervisor.Supervisor(directory)

    def test_windows_runner_launch_has_no_console_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            sup = self._supervisor_in(tmp)
            try:
                with unittest.mock.patch.object(common, 'WINDOWS', True), \
                        unittest.mock.patch.object(subprocess, 'CREATE_NEW_PROCESS_GROUP',
                                                   512, create=True), \
                        unittest.mock.patch.object(subprocess, 'Popen') as spawn, \
                        unittest.mock.patch.object(threading, 'Thread'):
                    spawn.return_value.pid = 4321  # spawn saves it
                    sup.spawn()
                kwargs = spawn.call_args.kwargs
                self.assertEqual(kwargs['creationflags'], 512 | 0x08000000)
                self.assertEqual(common.CREATE_NO_WINDOW, 0x08000000)
                self.assertNotIn('start_new_session', kwargs)
            finally:
                sup.log.close()

    def test_posix_runner_launch_keeps_a_new_session_and_no_creationflags(self):
        with tempfile.TemporaryDirectory() as tmp:
            sup = self._supervisor_in(tmp)
            try:
                with unittest.mock.patch.object(common, 'WINDOWS', False), \
                        unittest.mock.patch.object(subprocess, 'Popen') as spawn, \
                        unittest.mock.patch.object(threading, 'Thread'):
                    spawn.return_value.pid = 4321  # spawn saves it
                    sup.spawn()
                kwargs = spawn.call_args.kwargs
                self.assertTrue(kwargs['start_new_session'])
                self.assertNotIn('creationflags', kwargs)
            finally:
                sup.log.close()

    def test_windows_stop_and_review_skip_use_only_kill_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            sup = self._supervisor_in(tmp)
            try:
                sup.proc = unittest.mock.Mock(pid=42)
                sup.proc.poll.return_value = None
                with unittest.mock.patch.object(common, 'WINDOWS', True), \
                        unittest.mock.patch.object(common, 'kill_tree') as kill, \
                        unittest.mock.patch.object(os, 'kill') as os_kill, \
                        unittest.mock.patch.object(os, 'killpg', create=True) as os_killpg:
                    sup.kill_child()
                    sup.break_external_review()
                self.assertEqual(kill.call_args_list,
                                 [unittest.mock.call(42), unittest.mock.call(42)])
                os_kill.assert_not_called()
                os_killpg.assert_not_called()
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

    def test_windows_state_update_retries_a_temporary_reader_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state.json'
            state.write_text('{"status": "old"}')
            replace = os.replace
            calls = []
            def locked_once(source, dest):
                calls.append(1)
                if len(calls) == 1:
                    raise PermissionError('reader holds the old file')
                return replace(source, dest)
            with unittest.mock.patch.object(common, 'WINDOWS', True), \
                    unittest.mock.patch.object(os, 'replace', side_effect=locked_once):
                common.write_json(state, {'status': 'new'})
            self.assertEqual(json.loads(state.read_text()), {'status': 'new'})

    def test_windows_shims_quote_interpreter_and_use_valid_crlf(self):
        with tempfile.TemporaryDirectory(prefix='autopilot with spaces ') as tmp:
            with unittest.mock.patch.object(common, 'WINDOWS', True):
                bindir = sessions.write_shims(Path(tmp), Path(tmp) / 'bin')
            for name in ('fzf', 'autopilot-editor'):
                text = (bindir / f'{name}.cmd').read_bytes()
                self.assertIn(f'"{sys.executable}" -X utf8'.encode('utf-8'), text)
                self.assertIn(b'\r\n', text)
                self.assertNotIn(b'\r\r\n', text)

    def test_windows_batch_clis_and_python_entrypoints(self):
        with unittest.mock.patch.object(common, 'WINDOWS', True), \
                unittest.mock.patch.object(shutil, 'which', return_value='codex.cmd'):
            self.assertEqual(common.command_kwargs(['codex', 'login', 'status']),
                             {'args': ['codex.cmd', 'login', 'status'], 'shell': True})
        self.assertEqual(common.command_kwargs(['helper.py', 'argument']),
                         {'args': [sys.executable, 'helper.py', 'argument']})

    def test_script_stays_the_entry_file(self):
        # the supervisor, the shims and the hook start SCRIPT: autopilot.py, not a package module
        self.assertEqual(common.SCRIPT, DRIVER.resolve())

    def test_shared_helpers_are_looked_up_through_common(self):
        # one patch of common.<helper> must reach every caller, so no module copies the name
        shared = {'WINDOWS', 'run_quiet', 'git_root', 'writable', 'pid_alive', 'win_pid_alive',
                  'kill_tree'}
        package = importlib.import_module('autopilot_driver')
        modules = [importlib.import_module(info.name) for info in
                   pkgutil.walk_packages(package.__path__, 'autopilot_driver.')
                   if info.name != 'autopilot_driver.common']
        self.assertGreaterEqual(len(modules), 23)
        for module in modules:
            with self.subTest(module=module.__name__):
                self.assertEqual(shared & set(vars(module)), set())

    def test_host_detection_hints(self):
        cases = [({'CLAUDECODE': '1'}, 'claude-code'), ({'CODEX_THREAD_ID': 't'}, 'codex'),
                 ({'GEMINI_CLI': '1'}, 'gemini-cli'), ({'OPENCODE': '1'}, 'opencode'), ({}, 'unknown')]
        for env, name in cases:
            with unittest.mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(common.detect_host()['name'], name)
        with unittest.mock.patch.dict(os.environ, {'CODEX_SANDBOX': 'seatbelt',
                                                   'CODEX_SANDBOX_NETWORK_DISABLED': '1'}, clear=True):
            host = common.detect_host()
            self.assertTrue(host['sandboxed'] and host['network_disabled'])

    def test_state_falls_back_into_git_dir_when_user_dir_is_not_writable(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(['git', 'init', '-q', tmp], check=True)
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                with unittest.mock.patch.dict(os.environ, {'HOME': '/nonexistent-home',
                                                           'XDG_STATE_HOME': ''}, clear=False), \
                        unittest.mock.patch.object(common, 'writable', return_value=False):
                    os.environ.pop('AUTOPILOT_STATE_DIR', None)
                    root = common.state_root()
            finally:
                os.chdir(cwd)
            self.assertEqual(root.parts[-2:], ('.git', 'autopilot'))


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


class RouterCatalog(unittest.TestCase):
    TEMPLATE = textwrap.dedent('''\
        # agrouter config (every key shows its default)
        # [cli.codex]
        # enabled = true
        # [model.gpt-6.1-sol]
        # cli = codex
        # efforts = low, medium, high, xhigh, max, ultra
        # [model.gpt-6-luna]
        # cli = codex
        # efforts = low, medium, high, xhigh, max
        # [model.claude-opus-5-5]
        # cli = claude
        # aliases = opus
        # efforts = low, medium, high, max
        ''')

    def test_partial_override_keeps_the_other_models(self):
        with tempfile.TemporaryDirectory() as tmp:
            glob, repo = Path(tmp) / 'global', Path(tmp) / 'repo'
            glob.mkdir(); (repo / '.agrouter').mkdir(parents=True)
            (glob / 'config').write_text(self.TEMPLATE + '[model.gpt-6-luna]\nefforts = low, medium\n')
            (repo / '.agrouter/config').write_text('[model.gpt-6.1-sol]\nenabled = false\n')
            with unittest.mock.patch.dict(os.environ, {'AGROUTER_CONFIG_DIR': str(glob)}):
                models, _ = capabilities.router_catalog(str(repo))
            self.assertEqual([m['name'] for m in models['codex']], ['gpt-6-luna'])
            self.assertEqual(models['codex'][0]['efforts'], ['low', 'medium'])
            self.assertEqual([m['name'] for m in models['claude']], ['claude-opus-5-5'])


class ResponsePolicy(unittest.TestCase):
    def test_defaults_and_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / 'config'
            cfg.write_text('[timeouts]\ndecide = 2h\nquestion = 15m\n')
            with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_CONFIG': str(cfg),
                                                       'AUTOPILOT_TIMEOUTS': 'question=never,draft=45m'}):
                policy = timing.load_policy()
        self.assertEqual(policy['decide']['timeout'], 7200)
        self.assertEqual(policy['decide']['remind_before'], 900)
        self.assertIsNone(policy['question']['timeout'])
        self.assertEqual(policy['draft']['timeout'], 2700)
        self.assertIsNone(policy['plan_pick']['timeout'])
        with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_CONFIG': '/nonexistent',
                                                   'AUTOPILOT_TIMEOUTS': ''}):
            policy = timing.load_policy()
        self.assertEqual((policy['question']['timeout'], policy['decide']['timeout']), (600, 3600))

    def test_a_reminder_event_prints_the_marker_and_the_whole_form_in_next(self):
        form = 'Question prompt 3: Pick\n  1. A\n  2. B\nReply a number from 1 to 2.'
        line = events.event_line({'kind': 'reminder', 'question': 'choice: Pick', 'left_s': 600,
                                  'text': form})
        self.assertTrue(line.startswith('\u23f0 REMINDER: choice: Pick still waits for you (10 min left)'))
        self.assertTrue(line.endswith(form))
        self.assertIn('AP notify', line.split('\n')[0])

    def test_ask_timer_reminds_then_expires_and_cancels(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, AUTOPILOT_STATE_DIR=tmp,
                       AUTOPILOT_TIMEOUTS='decide=3,decide.remind=2', AUTOPILOT_CONFIG='/none')
            def timer(*a):
                out = subprocess.run([sys.executable, str(DRIVER), 'ask-timer', *a], env=env,
                                     capture_output=True, text=True, check=True).stdout
                return json.loads(out)
            form = 'Question: Implement now?\n  1. yes\n  2. no\nReply 1 or 2.'
            self.assertEqual(timer('start', '--id', 'impl', '--decision', 'decide',
                                   '--text', form)['state'], 'pending')
            reminder = timer('wait', '--id', 'impl')
            self.assertEqual(reminder['state'], 'reminder')
            self.assertEqual(reminder['text'], form)  # the chat shows the whole form again
            self.assertEqual(timer('wait', '--id', 'impl')['state'], 'expired')
            timer('start', '--id', 'impl2', '--decision', 'decide')
            timer('cancel', '--id', 'impl2')
            self.assertEqual(timer('wait', '--id', 'impl2')['state'], 'cancelled')
            timer('start', '--id', 'pick', '--decision', 'plan_pick')
            self.assertEqual(timer('wait', '--id', 'pick')['state'], 'never')
            timer('start', '--id', 'chunk', '--decision', 'decide', '--seconds', '1h')
            chunk = timer('wait', '--id', 'chunk', '--max', '1')
            self.assertEqual(chunk['state'], 'pending')
            self.assertGreater(chunk['left_s'], 3500)


class DesignModelSource(unittest.TestCase):
    """`doctor` and `config-summary` show the value and the source of `design_model`.

    Every test uses its own temporary folders for the repository, the configs and the state.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = (self.base / 'repo').resolve()
        (self.repo / '.ralphex').mkdir(parents=True)
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        self.glob = self.base / 'global'
        self.glob.mkdir()
        self.env = dict(os.environ, RALPHEX_CONFIG_DIR=str(self.glob),
                        AGROUTER_CONFIG_DIR=str(self.base / 'router'),
                        AUTOPILOT_STATE_DIR=str(self.base / 'state'),
                        AUTOPILOT_CONFIG=str(self.base / 'no-autopilot-config'),
                        AUTOPILOT_NO_ROUTER='1', PYTHONUTF8='1',
                        **autopilot_ready.NO_SANDBOX_CHECK)

    def ap(self, *args, cwd=None):
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=cwd or self.repo,
                             env=self.env, capture_output=True, text=True, encoding='utf-8',
                             timeout=60)
        self.assertTrue(res.stdout.strip(), res.stderr)
        return json.loads(res.stdout.strip().splitlines()[-1])

    def doctor(self, *flags, cwd=None):
        return self.ap('doctor', '--json', *flags, cwd=cwd)['cli_config']

    def test_doctor_shows_the_value_and_the_source_of_each_phase_key(self):
        (self.glob / 'config').write_text('plan_model = opus:high\n')
        (self.repo / '.ralphex/config').write_text('design_model = :\n')
        cli = self.doctor()
        self.assertEqual(cli['effective']['design_model'], ':')
        self.assertEqual(cli['phase_sources'], {'plan_model': 'global', 'design_model': 'local'})

    def test_a_local_value_wins_over_a_global_one_in_the_source(self):
        (self.glob / 'config').write_text('design_model = opus:high\n')
        (self.repo / '.ralphex/config').write_text('design_model = :\n')
        self.assertEqual(self.doctor()['phase_sources'], {'design_model': 'local'})

    def test_doctor_outside_a_repository_has_no_local_source(self):
        (self.glob / 'config').write_text('design_model = opus:high\n')
        elsewhere = self.base / 'elsewhere'
        elsewhere.mkdir()
        cli = self.doctor(cwd=elsewhere)
        self.assertEqual(cli['effective']['design_model'], 'opus:high')
        self.assertEqual(cli['phase_sources'], {'design_model': 'global'})

    def test_doctor_reads_the_config_dir_of_the_runner_flags(self):
        other = self.base / 'other'
        other.mkdir()
        (other / 'config').write_text('design_model = sonnet:\n')
        cli = self.doctor('--', '--config-dir', str(other))
        self.assertEqual(cli['effective']['design_model'], 'sonnet:')
        self.assertEqual(cli['phase_sources'], {'design_model': 'global'})

    def test_config_set_and_unset_move_the_source_of_design_model(self):
        out = self.ap('config-set', '.ralphex/config', 'design_model', '--value', ':')
        self.assertNotIn('error', out)
        self.assertIn('design_model = :', (self.repo / '.ralphex/config').read_text())
        phase = self.ap('config-summary')['phases']['design_model']
        self.assertEqual((phase['value'], phase['source'], phase['mode']),
                         (':', 'local', 'routed'))
        self.ap('config-unset', '.ralphex/config', 'design_model')
        phase = self.ap('config-summary')['phases']['design_model']
        self.assertEqual((phase['value'], phase['source']), (None, 'default'))

    def test_both_commands_name_a_design_model_of_the_other_executor(self):
        for text, key in (('executor = codex\ndesign_model = opus:high\n', 'opus:high'),
                          ('design_model = gpt-5.2\n', 'gpt-5.2')):
            with self.subTest(key=key):
                (self.glob / 'config').write_text(text)
                problems = self.doctor()['spec_problems']
                issues = self.ap('config-summary')['issues']
                for found in (problems, issues):
                    self.assertTrue(any(f'design_model = {key}' in p for p in found), found)

    def test_config_summary_shows_a_global_source(self):
        (self.glob / 'config').write_text('design_model = opus:high\n')
        phase = self.ap('config-summary')['phases']['design_model']
        self.assertEqual((phase['value'], phase['source']), ('opus:high', 'global'))

    def test_phase_sources_of_the_given_paths(self):
        glob, local = self.base / 'g.config', self.base / 'l.config'
        missing = self.base / 'none.config'
        glob.write_text('plan_model = opus:high\ndesign_model = sonnet:\n')
        local.write_text('design_model = :\ntask_model =\n')   # an empty value sets nothing
        self.assertEqual(doctor.phase_sources([glob], [local]),
                         {'plan_model': 'global', 'design_model': 'local'})
        self.assertEqual(doctor.phase_sources([glob], [missing]),
                         {'plan_model': 'global', 'design_model': 'global'})
        self.assertEqual(doctor.phase_sources([missing], [missing]), {})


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

    def test_an_empty_local_codex_value_replaces_the_global_one(self):
        for path, text in ((Path(self.env['RALPHEX_CONFIG_DIR']) / 'config',
                            'codex_model = gpt-global\nexternal_review_tool = custom\n'),
                           (self.repo / '.ralphex/config',
                            'codex_model =\nexternal_review_tool =\n')):
            path.write_text(path.read_text() + text)
        d = self.ap('config-summary')
        self.assertEqual((d['codex_model']['value'], d['codex_model']['source']), ('', 'local'))
        self.assertEqual(d['external_review'], 'codex')

    def test_unset_returns_to_inherited_value(self):
        self.ap('config-set', '.ralphex/config', 'plan_model', '--value', ':')
        self.assertEqual(self.ap('config-summary')['phases']['plan_model']['source'], 'local')
        self.ap('config-unset', '.ralphex/config', 'plan_model')
        self.assertEqual(self.ap('config-summary')['phases']['plan_model']['value'], 'opus:high')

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

    def test_set_docs_preserves_and_refreshes_the_windows_wrapper_pair(self):
        installed = self.ap('install-wrapper', '--windows', '--docs', 'AGENTS.md')
        command = installed['codex_command']
        self.ap('config-set', '.ralphex/config', 'codex_command', '--value', command)
        self.ap('set-docs', '--docs', 'AGENTS.md', 'README.md', '--doc-dirs', 'docs/arch')
        wrapper = self.ap('config-summary')['docs']['wrapper']
        self.assertEqual(wrapper['path'], command)
        self.assertEqual(wrapper['style'], 'autopilot')
        self.assertEqual(wrapper['docs'], ['AGENTS.md', 'README.md'])
        self.assertEqual(wrapper['doc_dirs'], ['docs/arch'])

    def test_set_docs_syncs_claude_args_and_respects_hand_written_wrapper(self):
        hand = self.repo / '.ralphex/scripts/codex-agrouter.sh'
        hand.parent.mkdir()
        hand.write_text('docs=(\n  --doc="$root/AGENTS.md"\n)\nexec agrouter exec codex "${docs[@]}" -- "$@"\n')
        self.ap('config-set', '.ralphex/config', 'codex_command', '--value', '.ralphex/scripts/codex-agrouter.sh')
        self.assertEqual(self.ap('config-summary')['docs']['wrapper']['docs'], ['AGENTS.md'])
        out = self.ap('set-docs', '--docs', 'AGENTS.md', 'README.md', '--doc-dirs', 'docs/arch')
        self.assertEqual(out['claude_args'], 'exec claude --doc=AGENTS.md --doc=README.md '
                         '--doc=docs/arch/a.md --doc=docs/arch/b.md -- --verbose --output-format stream-json')
        self.assertIn('hand-written', out['wrapper'])
        self.assertIn('--doc="$root/AGENTS.md"', hand.read_text())
        self.ap('set-docs', '--docs', 'AGENTS.md', 'README.md', '--doc-dirs', 'docs/arch', '--replace-wrapper')
        w = self.ap('config-summary')['docs']['wrapper']
        self.assertEqual((w['style'], w['docs'], w['doc_dirs']),
                         ('autopilot', ['AGENTS.md', 'README.md'], ['docs/arch']))
        self.assertEqual(self.ap('config-summary')['issues'], [
            'the runner config (.ralphex/config) is partial (not from the template): '
            'run autopilot-setup to upgrade it with config-init --merge',
            'this repository has no router config (.agrouter/config): run autopilot-setup repo',
            'this repository has no autopilot config (.autopilot/config): run autopilot-setup repo'])
        (self.repo / '.agrouter').mkdir()
        (self.repo / '.agrouter/config').write_text(
            '# agrouter embedded defaults\n[agrouter]\nclassifier_provider = typesafe\n'
            'timeout = 120s\n[classifier.typesafe]\nlong_context = true\n'
            'request_tokens = 128000\nbytes_per_token = 2.5\n')
        (self.repo / '.autopilot').mkdir()
        (self.repo / '.autopilot/config').write_text(templates.autopilot_template())
        cfg = self.repo / '.ralphex/config'
        cfg.write_text('# ralphex configuration\n' + cfg.read_text())
        self.assertEqual(self.ap('config-summary')['issues'], [])
        self.assertIn('error', self.ap('set-docs', '--docs', 'nope.md'))

    def test_config_init_writes_full_router_and_autopilot_templates(self):
        fakebin = Path(self.tmp.name) / 'bin'
        fakebin.mkdir()
        python_tool(fakebin / 'agrouter', textwrap.dedent('''\
            import json, os, sys
            from pathlib import Path
            Path(os.environ['AGROUTER_CONFIG_DIR']).mkdir(parents=True, exist_ok=True)
            Path(os.environ['AGROUTER_CONFIG_DIR'], 'config').write_text(
                '# defaults\\n# [agrouter]\\n# timeout = 30s\\n# [classifier.typesafe]\\n'
                '# api_key = leaked\\n')
            Path(os.environ['PROBE']).write_text(json.dumps({
                'cwd': os.getcwd(), 'argv': sys.argv[1:],
                'key_env': 'AGROUTER_CLASSIFIER_API_KEY' in os.environ}))
            sys.exit(2)
            '''))
        probe = Path(self.tmp.name) / 'probe.json'
        self.env = dict(self.env, PATH=f"{fakebin}{os.pathsep}{self.env['PATH']}",
                        PROBE=str(probe), AGROUTER_CLASSIFIER_API_KEY='secret')
        out = self.ap('config-init', '--tool', 'agrouter')
        self.assertEqual((Path(out['file']), out['created']), (Path('.agrouter/config'), True))
        text = (self.repo / '.agrouter/config').read_text()
        self.assertIn('# timeout = 30s', text)
        self.assertNotIn('leaked', text)
        self.assertEqual(list(ini.ini_active(text)), [])
        seen = json.loads(probe.read_text())
        self.assertFalse(seen['key_env'])
        self.assertIn('--api-key=', seen['argv'])
        self.assertNotEqual(Path(seen['cwd']).resolve(), self.repo.resolve())
        self.assertFalse((Path(self.tmp.name) / 'global/r').exists())

        self.ap('config-init', '--tool', 'autopilot')
        cfg = self.repo / '.autopilot/config'
        text = cfg.read_text()
        self.assertEqual([s for s, _, _ in ini.ini_active(text)], [])
        for key in timing.POLICY:
            self.assertIn(f'# {key} = ', text)
        self.assertIn('# decide.remind = 15m', text)
        self.ap('config-set', '.autopilot/config', 'decide', '--section', 'timeouts', '--value', '2h')
        policy = self.ap('policy')
        self.assertEqual(policy['policy']['decide']['timeout'], 7200)
        self.assertEqual([Path(p).resolve() for p in policy['source']], [cfg.resolve()])
        self.assertNotIn('[review]', cfg.read_text())
        self.assertNotIn('[publish]', cfg.read_text())

    def test_merge_upgrades_a_partial_config_and_keeps_its_values(self):
        own = self.repo / '.autopilot/config'
        own.parent.mkdir()
        own.write_text('[review]\n# the team wants a second model on every plan\nplan = codex\n\n'
                       '[timeouts]\ndecide = 2h\n')
        self.assertEqual(templates.config_state(own, 'autopilot'), 'partial')
        issues = self.ap('config-summary')['issues']
        self.assertTrue(any('(.autopilot/config) is partial' in i for i in issues), issues)
        self.assertTrue(any('[review] plan, which autopilot no longer reads' in i
                            for i in issues), issues)
        kept = self.ap('config-init', '--tool', 'autopilot')
        self.assertEqual((kept['created'], kept['state']), (False, 'partial'))
        out = self.ap('config-init', '--tool', 'autopilot', '--merge')
        # the obsolete [review] key is dropped: the chat decides the plan review now
        self.assertEqual(out['merged'], ['[timeouts] decide'])
        text = own.read_text()
        self.assertEqual(templates.config_state(own, 'autopilot'), 'full')
        self.assertNotIn('plan = codex', text)
        self.assertIn('# decide: ', text)
        self.assertEqual(list(ini.ini_active(text)),
                         [('timeouts', 'decide', '2h')])
        backup = Path(out['backup'])
        self.assertIn('decide = 2h', backup.read_text())
        self.assertFalse(backup.resolve().is_relative_to(self.repo.resolve()))
        again = self.ap('config-init', '--tool', 'autopilot', '--merge')
        self.assertEqual((again['created'], again['state']), (False, 'full'))
        issues = self.ap('config-summary')['issues']
        self.assertFalse(any('.autopilot/config' in i for i in issues), issues)

    def test_router_config_without_provider_is_an_issue(self):
        router = self.repo / '.agrouter/config'
        router.parent.mkdir()
        router.write_text('# agrouter embedded defaults\n[agrouter]\ntimeout = 120s\n')
        issues = self.ap('config-summary')['issues']
        self.assertTrue(any('classifier_provider' in i for i in issues), issues)
        self.ap('config-set', '.agrouter/config', 'classifier_provider', '--section', 'agrouter',
                '--value', 'typesafe')
        issues = self.ap('config-summary')['issues']
        self.assertFalse(any('classifier_provider' in i for i in issues), issues)

    def test_secrets_never_go_into_repository_configs(self):
        res = subprocess.run([sys.executable, str(DRIVER), 'config-set', '.agrouter/config', 'api_key',
                              '--section', 'classifier.typesafe', '--value', 'K'],
                             cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertFalse((self.repo / '.agrouter/config').exists())
        glob = Path(self.tmp.name) / 'global/r/config'
        self.ap('config-set', str(glob), 'api_key', '--section', 'classifier.typesafe', '--value', 'K')
        self.assertIn('api_key = K', glob.read_text())

    def test_set_docs_quotes_paths_the_way_the_runner_splits_them(self):
        (self.repo / 'docs/design notes').mkdir()
        (self.repo / 'docs/design notes/overview.md').write_text('x')
        out = self.ap('set-docs', '--docs', 'AGENTS.md', '--doc-dirs', 'docs/design notes')
        self.assertIn('--doc="docs/design notes/overview.md"', out['claude_args'])
        self.assertEqual(runner_split(out['claude_args'].split(' -- ')[0]),
                         ['exec', 'claude', '--doc=AGENTS.md', '--doc=docs/design notes/overview.md'])
        self.assertEqual(self.ap('config-summary')['docs']['claude_args'],
                         ['AGENTS.md', 'docs/design notes/overview.md'])
        # a second run replaces the quoted entry instead of keeping half of it
        again = self.ap('set-docs', '--docs', 'AGENTS.md', '--doc-dirs', 'docs/design notes')
        self.assertEqual(again['claude_args'], out['claude_args'])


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

    def test_ready_plan_mirrors_runner_parser(self):
        r = self.check(self.GOOD)
        self.assertEqual((r['verdict'], r['status']), ('ready', 'in progress'))
        self.assertEqual([t['id'] for t in r['tasks']], ['1', '2.5'])
        self.assertEqual(r['checkboxes'], {'total': 4, 'done': 1})

    def test_a_box_that_an_older_runner_does_not_wait_for_is_a_warning(self):
        head = '# Plan\n\n### Task 1: Store\n\n- [ ] run the tests\n'
        cases = {
            'heading with no blank': '#123 is the issue\n- [ ] more\n',
            'closer 4+ spaces deep': '  ```\n     ```\n- [ ] more\n',
            'box that shows a box': '- [ ] read the `[x]` mark\n',
        }
        for case, rest in cases.items():
            with self.subTest(case):
                r = self.check(head + rest)
                self.assertEqual(r['verdict'], 'warnings')
                self.assertTrue(any('1 open boxes that a runner before' in w
                                    for w in r['warnings']), r['warnings'])
        self.assertEqual(self.check(head + '#123 is the issue\n- [x] more\n')['verdict'], 'ready')

    def test_a_box_that_only_an_older_runner_waits_for_is_a_warning(self):
        r = self.check('# Plan\n\n### Task 1: Store\n\n- [x] run the tests\n\n'
                       '    ```\n- [ ] example\n    ```\n')
        self.assertEqual((r['verdict'], r['status']), ('warnings', 'complete'))
        self.assertTrue(any('1 open boxes that only a runner before' in w for w in r['warnings']),
                        r['warnings'])

    def test_complete_plan(self):
        r = self.check(self.GOOD.replace('- [ ]', '- [x]'))
        self.assertEqual(r['status'], 'complete')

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

    def test_warnings_keep_the_plan_runnable(self):
        text = ('# Plan\n## Success criteria\n- [ ] fast\n### Task 1: Store\n- [ ] a\n'
                + '\n'.join('- [ ] step %d' % i for i in range(13)) + '\n')
        r = self.check(text)
        self.assertEqual(r['verdict'], 'warnings')
        joined = ' '.join(r['warnings'])
        self.assertIn('outside task sections', joined)
        self.assertIn('Validation Commands', joined)
        self.assertIn('very large tasks', joined)

    @staticmethod
    def tasks(*ids, box='run the tests'):
        return ''.join(f'### Task {task}: Store\n- [ ] {box}\n' for task in ids)

    def warned(self, text):
        """The warnings of a plan that the runner can use."""
        r = self.check('# Plan\n' + text)
        self.assertEqual((r['verdict'], r['problems']),
                         ('warnings' if r['warnings'] else 'ready', []))
        return r['warnings']

    def test_headings_like_tasks_beside_the_tasks_are_a_warning(self):
        near = '### Step 2 - cache\nSome text.\n#### Phase 3: wire it\n'
        self.assertEqual(self.warned(self.tasks(1) + near), [
            '2 headings look like tasks but are not "### Task N:" and will be skipped '
            '(line 4: ### Step 2 - cache)'])
        self.assertEqual(self.warned(self.tasks(1) + '## Task 2\n'), [
            '1 headings look like tasks but are not "### Task N:" and will be skipped '
            '(line 4: ## Task 2)'])
        self.assertEqual(self.warned(self.tasks(1) + f'```\n{near}```\n### Note 1: limits\n'), [])

    def test_a_task_with_no_test_step_is_a_warning(self):
        text = self.tasks(1) + self.tasks(2, '3a', box='write it')
        self.assertEqual(self.warned(text), ['tasks without a test step: Task 2, Task 3a'])
        self.assertEqual(self.warned('## Validation Commands\n- `make`\n' + text), [])
        many = self.tasks(1) + self.tasks(*range(2, 9), box='write it')
        self.assertEqual(self.warned(many), [  # the first five
            'tasks without a test step: Task 2, Task 3, Task 4, Task 5, Task 6'])
        # no task has one: one other warning, with no list
        self.assertEqual(self.warned(self.tasks(1, 2, box='write it')), [
            'no "## Validation Commands" section and no test steps: nothing checks the work '
            'between tasks'])

    def test_more_than_20_tasks_are_a_warning(self):
        self.assertEqual(self.warned(self.tasks(*range(1, 21))), [])
        self.assertEqual(self.warned(self.tasks(*range(1, 22))),
                         ['21 tasks: consider splitting into several plans'])

    def test_double_task_numbers_are_a_warning(self):
        self.assertEqual(self.warned(self.tasks(1, '2.5', 3, '2.5', 1, 1)),
                         ['duplicate task numbers: 1, 2.5'])

    def test_missing_file(self):
        self.assertEqual(plancheck.check_plan('/nonexistent/plan.md')['verdict'], 'redesign')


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

    def test_snapshot_edit_diff(self):
        self.assertIn('error', self.ap('plan-rev', 'diff', 'docs/plans/p.md'))
        self.assertEqual(self.ap('plan-rev', 'snapshot', 'docs/plans/p.md')['revision'], 1)
        self.plan.write_text(self.PLAN + '### Task 2: Cache\n- [ ] add cache\n- [ ] test cache\n')
        d = self.ap('plan-rev', 'diff', 'docs/plans/p.md')
        self.assertTrue(d['changed'])
        self.assertEqual((d['tasks_before'], d['tasks_after'], d['added'], d['removed']), (1, 2, 3, 0))
        self.assertEqual(d['checked_boxes_lost'], 0)
        self.assertEqual(d['check']['verdict'], 'ready')

    def test_lost_progress_is_reported(self):
        self.ap('plan-rev', 'snapshot', 'docs/plans/p.md')
        self.plan.write_text(self.PLAN.replace('- [x] write', '- [ ] write'))
        self.assertEqual(self.ap('plan-rev', 'diff', 'docs/plans/p.md')['checked_boxes_lost'], 1)

    def test_supersede_keeps_a_backup(self):
        new = self.repo / 'docs/plans/p2.md'
        new.write_text(self.PLAN)
        out = self.ap('plan-rev', 'supersede', 'docs/plans/p.md', '--by', 'docs/plans/p2.md')
        self.assertFalse(self.plan.exists())
        self.assertEqual(Path(out['backup']).read_text(), self.PLAN)
        self.assertIn('not committed', out['how'])
        # a committed plan is removed with git rm
        self.plan.write_text(self.PLAN)
        subprocess.run(['git', 'add', 'docs/plans/p.md'], cwd=self.repo, check=True)
        subprocess.run(['git', '-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-qm', 'p'],
                       cwd=self.repo, check=True)
        out = self.ap('plan-rev', 'supersede', 'docs/plans/p.md', '--by', 'docs/plans/p2.md')
        self.assertIn('git rm', out['how'])
        self.assertFalse(self.plan.exists())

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

    def test_posted_lines_and_unknown_chats_pass(self):
        watch.note_to_post(self.sdir, [self.CODEX_1])
        self.chat('Starting the next watch.', None, f'```text\n{self.CODEX_1}\n```')
        self.assertIsNone(self.stop())
        # the host's last_assistant_message is the last message: it wins over the transcript
        watch.note_to_post(self.sdir, [self.CODEX_1])
        self.assertEqual(self.stop(last_assistant_message='The watcher holds the run.')
                         ['decision'], 'block')
        watch.note_to_post(self.sdir, [self.CODEX_1])
        self.assertIsNone(self.stop(last_assistant_message=f'```text\n{self.CODEX_1}\n```'))
        # neither (another host): fail open
        self.transcript.unlink()
        watch.note_to_post(self.sdir, [self.CODEX_1])
        self.assertIsNone(self.stop())
        self.assertTrue((self.sdir / watch.TO_POST).exists())


class StepsSummary(unittest.TestCase):
    def test_short_line_from_the_plan_steps(self):
        self.assertIsNone(events.steps_summary([]))
        self.assertEqual(events.steps_summary(['add `Cache` to `pkg/x.go`.', 'write tests;']),
                         'add Cache to pkg/x.go; write tests')
        long = ['step ' + 'x' * 120, 'two', 'three']
        out = events.steps_summary(long, limit=80)
        self.assertTrue(out.startswith('step ') and '...; two' in out and out.endswith('(+1 more)'), out)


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

class PlanReviewPick(unittest.TestCase):
    def pick(self, external=True, same=True, executor='claude', revised=0):
        offered = {'External reviewer': (external, None if external else 'codex is not installed'),
                   'Same agent': (same, None if same else 'claude is logged out')}
        return capabilities.plan_review_pick(executor, offered, revised=revised)['recommended']

    def test_recommendation_keeps_the_flow_moving_with_the_best_usable_review(self):
        self.assertEqual(self.pick(), 'External reviewer')
        self.assertEqual(self.pick(external=False), 'Same agent')
        # the Codex executor: the runner offers no External reviewer
        self.assertEqual(self.pick(external=False, executor='codex'), 'Same agent')
        self.assertEqual(self.pick(external=False, same=False), 'Skip review')
        self.assertEqual(self.pick(revised=1), 'Skip review')

    def test_the_external_review_is_recommended_whatever_the_config_says(self):
        with unittest.mock.patch.dict(os.environ, autopilot_ready.NO_SANDBOX_CHECK), \
                unittest.mock.patch.object(timing, 'autopilot_config',
                                           return_value={'plan': 'off'}), \
                unittest.mock.patch.object(capabilities, 'codex_status', return_value=(True, None)), \
                unittest.mock.patch.object(capabilities, 'claude_status', return_value=(True, None)):
            plan = capabilities.review_capability('/nonexistent', {})['plan_review']
        self.assertNotIn('setting', plan)
        self.assertEqual((plan['recommended'], plan['external_tool']),
                         ('External reviewer', 'codex'))

    def test_runner_version_gates_the_native_review(self):
        self.assertEqual(updates.runner_version('ralphex v1.7.0-windows.4'), (1, 7, 0, 4))
        self.assertEqual(updates.runner_version('ralphex v1.7.0'), (1, 7, 0, 0))
        self.assertIsNone(updates.runner_version('ralphex (devel)'))
        self.assertTrue(updates.runner_version('ralphex v1.8.0') >= patterns.PLAN_REVIEW_MIN)
        self.assertFalse(updates.runner_version('ralphex v1.7.0-windows.3')
                         >= patterns.PLAN_REVIEW_MIN)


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

    def test_only_older_installed_tools_get_an_update(self):
        latest = {'cli': 'v1.7.0-windows.5', 'router': 'v0.6.0'}
        pending = updates.pending_updates(self.info(), latest)
        self.assertEqual([(u['tool'], u['installed'], u['latest']) for u in pending],
                         [('ralphex.windows', 'v1.7.0-windows.4', 'v1.7.0-windows.5')])
        self.assertEqual(updates.pending_updates(self.info(cli='ralphex v1.8.0'), latest), [])
        self.assertEqual(updates.pending_updates(self.info(cli='ralphex (devel)'), latest), [])
        self.assertEqual(updates.pending_updates(self.info(router=None),
                                                 {'cli': None, 'router': 'v9.0.0'}), [])

    def test_lookup_is_cached_and_retried_sooner_after_a_failure(self):
        with unittest.mock.patch.object(updates, 'fetch_latest',
                                        return_value={'cli': 'v2.0.0', 'router': 'v1.0.0'}) as fetch:
            self.assertEqual(updates.latest_versions()[1], 'fresh')
            self.assertEqual(updates.latest_versions()[1], 'cached')
            self.assertEqual(updates.latest_versions(force=True)[1], 'fresh')
            self.assertEqual(fetch.call_count, 2)
        with unittest.mock.patch.object(updates, 'fetch_latest',
                                        return_value={'cli': None, 'router': None}) as fetch:
            updates.latest_versions(force=True)
            self.assertEqual(updates.latest_versions()[1], 'cached')
            cache = updates.read_update_cache()
            cache['checked'] -= updates.UPDATE_RETRY + 1
            updates.write_update_cache(cache)
            self.assertEqual(updates.latest_versions()[1], 'fresh')
            self.assertEqual(fetch.call_count, 2)

    def test_check_ignores_an_old_updates_setting(self):
        self.config.stop()
        with unittest.mock.patch.object(timing, 'autopilot_config', return_value={'check': 'off'}), \
                unittest.mock.patch.object(updates, 'fetch_latest',
                                          return_value={'cli': 'v9.9.9', 'router': 'v9.9.9'}) as fetch:
            self.assertEqual(updates.latest_versions()[1], 'fresh')
            fetch.assert_called()
        self.config.start()

    def test_skipped_release_is_not_offered_but_a_newer_one_is(self):
        bin_dir = Path(self.tmp.name) / 'bin'
        bin_dir.mkdir()
        python_tool(bin_dir / 'agrouter', 'print("v0.6.0")\n')
        env = dict(os.environ, AUTOPILOT_LATEST='cli=v99.0.0-windows.1,router=v99.0.0',
                   PATH=os.pathsep.join([str(bin_dir), system_tool_path()]))
        def doctor(*flags):
            out = subprocess.run([sys.executable, str(common.SCRIPT), 'doctor', '--json', *flags],
                                 capture_output=True, text=True, env=env, check=True).stdout
            return json.loads(out)
        first = doctor('--updates')
        self.assertIn('agrouter', [u['tool'] for u in first['updates']])
        doctor('--skip-updates')
        again = doctor('--updates')
        self.assertEqual((again['updates'], again['updates_check']), ([], 'cached'))
        env['AUTOPILOT_LATEST'] = 'cli=v99.0.0-windows.1,router=v99.1.0'
        newer = doctor('--latest')
        self.assertEqual([u['latest'] for u in newer['updates']], ['v99.1.0'])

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


class ImplementationPlace(unittest.TestCase):
    """Where the run works: a new worktree from the default branch, or here."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / 'repo'
        self.repo.mkdir()
        git(self.repo, 'init', '-q', '-b', 'master')
        (self.repo / 'README.md').write_text('x')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'init')

    def place(self, where=None, cfg=None, plan=None):
        return place.implementation_place(str(where or self.repo), cfg or {}, plan)

    def usable(self, place):
        return {o['option']: o['usable'] for o in place['options']}

    def test_planned_on_master_runs_in_a_new_worktree(self):
        p = self.place()
        self.assertEqual((p['checkout'], p['recommended']), ('main checkout', 'worktree'))
        self.assertEqual(p['options'][0]['run_args'], ['--new-worktree'])
        self.assertEqual(Path(p['options'][0]['path']).parent.resolve(), (self.repo.parent / 'workspaces/repo').resolve())
        self.assertEqual(self.usable(p), {'worktree': True, 'here': True})
        plan = self.repo / 'docs/plans/x.md'
        plan.parent.mkdir(parents=True)
        plan.write_text('### Task 1: a\n- [ ] a\n')
        self.assertEqual(self.place(plan=plan)['dirty'], [])
        (self.repo / 'notes.txt').write_text('wip')
        (self.repo / 'README.md').write_text('changed')
        git(self.repo, 'mv', 'README.md', 'READ ME.md')
        self.assertEqual(sorted(self.place(plan=plan)['dirty']), ['READ ME.md', 'notes.txt'])
        p = self.place(plan=plan)
        self.assertEqual((p['recommended'], self.usable(p)['here']), ('worktree', False))
        self.assertIn('notes.txt', p['options'][1]['reason'])

    def test_inside_a_feature_worktree_the_run_stays_there(self):
        wt = Path(self.tmp.name) / 'wt'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'feature-x', str(wt))
        p = self.place(wt)
        self.assertEqual((p['checkout'], p['branch'], p['recommended']),
                         ('worktree', 'feature-x', 'here'))
        self.assertEqual(self.usable(p), {'here': True, 'worktree': False})
        self.assertIn('only from master', p['options'][1]['reason'])
        blocked = self.place(wt, {'use_worktree': 'true'})
        self.assertIsNone(blocked['recommended'])
        self.assertIn('use_worktree = false', blocked['why'])

    def test_feature_branch_in_the_main_checkout_stays_on_it(self):
        git(self.repo, 'checkout', '-qb', 'feature-y')
        p = self.place()
        self.assertEqual((p['recommended'], self.usable(p)['worktree']), ('here', False))

    def test_the_worktree_flag_of_a_flow_rules_out_the_place_here(self):
        p = place.implementation_place(str(self.repo), {}, None, force_worktree=True)
        self.assertEqual((p['recommended'], self.usable(p)), ('worktree', {'worktree': True,
                                                                           'here': False}))
        git(self.repo, 'checkout', '-qb', 'feature-w')  # no place is left on a feature branch
        p = place.implementation_place(str(self.repo), {}, None, force_worktree=True)
        self.assertEqual((p['recommended'], self.usable(p)), (None, {'worktree': False,
                                                                     'here': False}))

    def test_new_worktree_is_made_next_to_the_folder_with_plan_and_configs(self):
        plan = self.repo / 'docs/plans/20261116-add-cache.md'
        plan.parent.mkdir(parents=True)
        plan.write_text('### Task 1: a\n- [ ] a\n')
        (self.repo / '.autopilot').mkdir()
        (self.repo / '.autopilot/config').write_text('[timeouts]\ndecide = 1h\n')
        (self.repo / 'notes.txt').write_text('wip')
        env = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t',
               'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}
        with unittest.mock.patch.dict(os.environ, env):
            wt = prepare_worktree(str(self.repo), plan, [])
        path = Path(wt['path'])
        self.assertEqual(path.resolve(), (self.repo.parent / 'workspaces/repo/Add-cache').resolve())
        self.assertEqual((wt['branch'], wt['base'], wt['reused']), ('add-cache', 'master', False))
        self.assertEqual(sorted(wt['copied']), ['.autopilot/config', 'docs/plans/20261116-add-cache.md'])
        self.assertTrue((path / 'docs/plans/20261116-add-cache.md').exists())
        self.assertFalse((path / 'notes.txt').exists())
        log = subprocess.check_output(['git', 'log', '--oneline', '-1'], cwd=path, text=True)
        self.assertIn('add plan: add-cache', log)
        # the source checkout stays on master, with its own files
        self.assertEqual(subprocess.check_output(['git', 'branch', '--show-current'],
                                                 cwd=self.repo, text=True).strip(), 'master')
        self.assertTrue((self.repo / 'notes.txt').exists())
        again = prepare_worktree(str(self.repo), plan, [])
        self.assertEqual((again['reused'], Path(again['path']).resolve()), (True, path.resolve()))
        where = self.place(path)
        self.assertEqual((where['checkout'], where['recommended']), ('worktree', 'here'))

    def test_new_worktree_takes_the_flow_changes_and_cleans_this_checkout(self):
        (self.repo / 'old.txt').write_text('old')
        (self.repo / 'gone.txt').write_text('gone')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'more')
        (self.repo / 'wip.txt').write_text('before the flow')        # dirty before, untouched
        (self.repo / 'both.txt').write_text('before')                 # dirty before, changed again
        baseline = worktree.dirty_snapshot(self.repo)
        self.assertEqual(sorted(baseline), ['both.txt', 'wip.txt'])
        plan = self.repo / 'docs/plans/20261116-add-cache.md'
        plan.parent.mkdir(parents=True)
        plan.write_text('### Task 1: a\n- [ ] a\n')
        (self.repo / 'src').mkdir()
        (self.repo / 'src/new.py').write_text('print(1)')
        (self.repo / 'README.md').write_text('changed in the flow')
        (self.repo / 'gone.txt').unlink()
        (self.repo / 'both.txt').write_text('before and after')
        where = self.place(plan=plan, cfg=None)
        p = place.implementation_place(str(self.repo), {}, plan, baseline)
        self.assertEqual(p['options'][0]['moves'],
                         ['README.md', 'docs/plans/20261116-add-cache.md', 'gone.txt', 'src/new.py'])
        self.assertEqual(p['options'][0]['keeps'], ['both.txt'])
        self.assertNotIn('moves', where['options'][0])
        env = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t',
               'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}
        with unittest.mock.patch.dict(os.environ, env):
            wt = prepare_worktree(str(self.repo), plan, [], baseline=baseline)
        path = Path(wt['path'])
        self.assertEqual(wt['moved'], ['README.md', 'docs/plans/20261116-add-cache.md',
                                       'gone.txt', 'src/new.py'])
        self.assertEqual((wt['kept_here'], wt['removed'], wt['restore_problems']),
                         (['both.txt'], ['gone.txt'], []))
        # the new branch holds every flow change in one commit, and a clean tree
        self.assertEqual((path / 'README.md').read_text(), 'changed in the flow')
        self.assertEqual((path / 'src/new.py').read_text(), 'print(1)')
        self.assertEqual((path / 'both.txt').read_text(), 'before and after')
        self.assertFalse((path / 'gone.txt').exists())
        self.assertFalse((path / 'wip.txt').exists())
        log = subprocess.check_output(['git', 'log', '--oneline', '-1'], cwd=path, text=True)
        self.assertIn('add plan and flow changes: add-cache', log)
        self.assertEqual(worktree.porcelain_paths(path), [])
        # this checkout is back to HEAD, except the files that had changes before the flow
        self.assertEqual((self.repo / 'README.md').read_text(), 'x')
        self.assertTrue((self.repo / 'gone.txt').exists())
        self.assertFalse((self.repo / 'src').exists())
        self.assertFalse(plan.exists())
        self.assertEqual(sorted(worktree.porcelain_paths(self.repo)), ['both.txt', 'wip.txt'])
        self.assertEqual((self.repo / 'both.txt').read_text(), 'before and after')

    def test_flow_baseline_comes_from_the_first_session(self):
        state = Path(self.tmp.name) / 'state'
        for name, meta in (('20261101-000001-plan-aaaa', {'flow': 'f1', 'baseline': {'a': 'h'}}),
                           ('20261101-000002-run-bbbb', {'flow': 'f1'}),
                           ('20261101-000003-plan-cccc', {'flow': 'f2', 'baseline': {}})):
            (state / 'sessions' / name).mkdir(parents=True)
            (state / 'sessions' / name / 'session.json').write_text(json.dumps(meta))
        with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(state)}):
            self.assertEqual(worktree.flow_baseline('f1'), {'a': 'h'})
            self.assertEqual(worktree.flow_baseline('f2'), {})
            self.assertIsNone(worktree.flow_baseline('f3'))
            self.assertIsNone(worktree.flow_baseline(None))

    def test_worktree_path_follows_the_workspaces_layout(self):
        wt = Path(self.tmp.name) / 'wt'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'side', str(wt))
        # from a linked worktree the layout still hangs off the main checkout's folder
        self.assertEqual(place.sibling_path(str(wt), 'feature/x').resolve(),
                         (self.repo.parent / 'workspaces/repo/Feature-x').resolve())
        self.assertEqual(place.sibling_path(str(wt), 'feature/x',
                                                {'summary': 'Add the cache'}).resolve(),
                         (self.repo.parent / 'workspaces/repo/Add-the-cache').resolve())
        with unittest.mock.patch.object(timing, 'autopilot_config',
                                        return_value={'path': '{parent}/wt/{repo}-{branch}'}):
            # an old [worktree] path setting is not read
            self.assertEqual(place.sibling_path(str(self.repo), 'add-cache').resolve(),
                             (self.repo.parent / 'workspaces/repo/Add-cache').resolve())

    def test_run_with_a_new_worktree_starts_inside_it(self):
        plan = self.repo / 'docs/plans/20261116-add-cache.md'
        plan.parent.mkdir(parents=True)
        plan.write_text('### Task 1: a\n- [ ] a\n')
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.repo)
        autopilot_ready.hidden(self.repo)
        env = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
               'GIT_COMMITTER_EMAIL': 't@t', **autopilot_ready.isolated(self.tmp.name),
               'AUTOPILOT_STATE_DIR': str(Path(self.tmp.name) / 'state')}
        with unittest.mock.patch.dict(os.environ, env), \
                unittest.mock.patch.object(sessions, 'require_tools'), \
                unittest.mock.patch.object(sessions, 'start_session',
                                           return_value={'session': 'S1'}) as start:
            args = argparse.Namespace(plan='docs/plans/20261116-add-cache.md',
                                      cli_args=['--worktree', '--wait=900s'], force=False,
                                      max_restarts=1, flow='f', new_worktree=False,
                                      worktree_path=None)
            runcmd.cmd_run(args)
            started_in = Path(os.getcwd()).resolve()
        kind, target, cli_args, _, flow, extra = start.call_args.args
        self.assertEqual(started_in, (self.repo.parent / 'workspaces/repo/Add-cache').resolve())
        self.assertEqual((kind, target, cli_args), ('run', 'docs/plans/20261116-add-cache.md',
                                                    ['--wait=900s']))
        self.assertEqual(extra['source_repo'], str(self.repo.resolve()))
        self.assertEqual(sessions.in_repo({'repo': 'x', 'source_repo': str(self.repo.resolve())},
                                          str(self.repo.resolve())), True)

    def test_run_refuses_a_worktree_the_runner_cannot_make(self):
        wt = Path(self.tmp.name) / 'wt'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'feature-z', str(wt))
        autopilot_ready.configs(wt)
        (wt / 'p.md').write_text('### Task 1: a\n- [ ] a\n')
        env = dict(os.environ, AUTOPILOT_STATE_DIR=str(Path(self.tmp.name) / 'state'),
                   RALPHEX_CONFIG_DIR=str(Path(self.tmp.name) / 'none'),
                   AUTOPILOT_CONFIG='/none')
        with unittest.mock.patch.dict(os.environ, env):
            res = subprocess.run([sys.executable, str(DRIVER), 'place', '--plan', 'p.md'],
                                 cwd=wt, capture_output=True, text=True)
        self.assertEqual(json.loads(res.stdout)['recommended'], 'here')
        state = {'AUTOPILOT_STATE_DIR': env['AUTOPILOT_STATE_DIR'],
                 **autopilot_ready.isolated(self.tmp.name)}
        with unittest.mock.patch.dict(os.environ, state), \
                unittest.mock.patch.object(sessions, 'require_tools'), \
                unittest.mock.patch.object(sessions, 'start_session') as start, \
                unittest.mock.patch.object(common, 'git_root', return_value=str(wt)), \
                unittest.mock.patch.object(place, 'cli_config_paths', return_value=[]), \
                unittest.mock.patch('os.getcwd', return_value=str(wt)):
            args = argparse.Namespace(plan=str(wt / 'p.md'), cli_args=['--worktree'],
                                      force=False, max_restarts=1, flow=None,
                                      new_worktree=False, worktree_path=None)
            with self.assertRaises(SystemExit), \
                    unittest.mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as out:
                runcmd.cmd_run(args)
            self.assertIn('Recommended: here', out.getvalue())
            start.assert_not_called()
            args.cli_args = []
            runcmd.cmd_run(args)
            start.assert_called_once()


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

    def test_a_stopped_run_with_all_work_and_the_final_line_is_ready(self):
        sid, folder, _ = self.run_of()
        self.assertEqual(self.reasons(sid, folder), [])

    def test_a_done_run_is_ready_also_without_a_plan(self):
        folder = self.work('add-cache')
        sid = self.session('master', status='done')
        self.assertEqual(self.reasons(sid, folder), [])

    def test_a_failed_run_is_a_draft_with_its_status(self):
        sid, folder, _ = self.run_of(status='failed')
        self.assertEqual(self.reasons(sid, folder), ['the run is failed'])

    def test_a_folder_without_the_run_branch_cannot_be_checked(self):
        sid, _, _ = self.run_of()
        self.assertEqual(self.reasons(sid, self.repo),
                         ['cannot check the run: its folder does not have add-cache checked out'])

    def test_a_plan_or_a_work_tree_that_cannot_be_read_is_a_reason(self):
        from autopilot_driver import readiness
        sid, folder, _ = self.run_of()
        with unittest.mock.patch.object(readiness, 'changed_files',
                                        return_value=(None, None, None)):
            self.assertEqual(self.reasons(sid, folder),
                             ['cannot read the changed files of the run folder'])
        with unittest.mock.patch.object(Path, 'read_text', autospec=True,
                                        side_effect=self.unreadable_plan(Path.read_text)):
            self.assertEqual(self.reasons(sid, folder), ['cannot read the plan'])

    def unreadable_plan(self, real):
        def read(path, *args, **kwargs):
            if path.name == Path(self.PLAN_REL).name:
                raise PermissionError(path)
            return real(path, *args, **kwargs)
        return read

    def test_the_finalizing_signal_of_an_older_run_of_events_does_not_count(self):
        sid, folder, sdir = self.run_of(log='')
        (sdir / 'events.jsonl').write_text(''.join(
            json.dumps(dict(self.section(phase), seq=seq)) + '\n'
            for seq, phase in ((1, 'code review'), (2, 'finalizing'), (1, 'code review'))),
            encoding='utf-8')
        self.assertEqual(self.reasons(sid, folder),
                         ['the reviews did not finish (stopped in code review)'])

    def test_the_signals_of_an_earlier_attempt_do_not_count(self):
        # a restart: the first attempt reached the end, the second one stopped in the reviews
        # or before its first section
        log = ('===== autopilot attempt 1 2026-12-06 12:00:00 =====\n' + self.FINAL_LOG
               + '\n===== autopilot attempt 2 2026-12-06 13:00:00 =====\n')
        first = [{'kind': 'started'}, self.section('finalizing'), {'kind': 'started'}]
        sid, folder, sdir = self.run_of(log=log, events=first)
        (sdir / 'state.json').write_text(json.dumps({'status': 'stopped', 'phase': 'finalizing'}))
        self.assertEqual(self.reasons(sid, folder),
                         ['the reviews did not finish (no phase was seen)'])
        with open(sdir / 'events.jsonl', 'a', encoding='utf-8') as f:
            f.write(json.dumps(dict(self.section('code review'), seq=4)) + '\n')
        self.assertEqual(self.reasons(sid, folder),
                         ['the reviews did not finish (stopped in code review)'])
        with open(sdir / 'output.log', 'a', encoding='utf-8') as f:
            f.write('[26-12-06 13:10:00] all phases completed successfully\n')
        self.assertEqual(self.reasons(sid, folder), [])

    def test_a_commit_during_the_checks_is_a_reason(self):
        from autopilot_driver import publish as publish_mod
        sid, folder, sdir = self.run_of()
        meta = json.loads((sdir / 'session.json').read_text())
        st = json.loads((sdir / 'state.json').read_text())
        tip = publish_mod.branch_tip(folder, 'add-cache')
        check = (meta, st, sdir, folder, 'add-cache', tip)
        self.assertEqual(publish_mod.draft_reasons(*check), [])
        git(folder, 'commit', '-qm', 'late', '--allow-empty')
        self.assertEqual(publish_mod.draft_reasons(*check),
                         ['add-cache changed during the publish: publish again'])

    def test_a_checkout_switch_during_the_checks_is_a_reason(self):
        from autopilot_driver import readiness
        sid, folder, sdir = self.run_of()
        meta = json.loads((sdir / 'session.json').read_text())
        st = json.loads((sdir / 'state.json').read_text())
        tip = readiness.branch_tip(folder, 'add-cache')
        locate = readiness.locate_plan

        def switch_then_locate(*args, **kwargs):
            git(folder, 'checkout', '-q', '-b', 'other')
            return locate(*args, **kwargs)

        with unittest.mock.patch.object(readiness, 'locate_plan', switch_then_locate):
            reasons = readiness.draft_reasons(meta, st, sdir, folder, 'add-cache', tip)
        self.assertEqual(reasons, ['add-cache changed during the publish: publish again'])

    def test_a_staged_deletion_of_a_file_that_stays_on_disk_is_a_reason(self):
        sid, folder, _ = self.run_of()
        git(folder, 'rm', '-q', '--cached', 'add-cache.txt')
        self.assertEqual(self.reasons(sid, folder), ['uncommitted changes: add-cache.txt'])

    def test_the_phase_of_the_state_counts_without_events(self):
        sid, folder, sdir = self.run_of(log='')
        for phase, want in (('external review',
                             ['the reviews did not finish (stopped in external review)']),
                            ('finalizing', [])):
            (sdir / 'state.json').write_text(json.dumps({'status': 'stopped', 'phase': phase}))
            self.assertEqual(self.reasons(sid, folder), want)

    def test_no_plan_is_a_reason(self):
        folder = self.work('add-cache')
        sid = self.session('master', status='stopped')
        self.assertIn('plan not found (also not in completed/)', self.reasons(sid, folder))

    def test_an_open_box_names_the_task(self):
        sid, folder, _ = self.run_of(plan_text=self.PLAN_OPEN)
        self.assertEqual(self.reasons(sid, folder), ['1 open boxes (Task 2: Second)'])

    def test_ticked_work_without_its_commit_names_task_and_files(self):
        sid, folder, _ = self.run_of(plan_text=self.PLAN_OPEN)
        (folder / self.PLAN_REL).write_text(self.PLAN_DONE, encoding='utf-8')
        got = self.reasons(sid, folder)
        self.assertEqual(len(got), 1, got)
        self.assertTrue(got[0].startswith('uncommitted work: Task 2: Second ('), got)
        self.assertIn(self.PLAN_REL, got[0])

    def test_a_changed_tracked_file_is_a_reason_and_an_untracked_file_is_not(self):
        sid, folder, _ = self.run_of()
        (folder / 'new-file.txt').write_text('x', encoding='utf-8')
        self.assertEqual(self.reasons(sid, folder), [])
        (folder / 'add-cache.txt').write_text('changed', encoding='utf-8')
        self.assertEqual(self.reasons(sid, folder), ['uncommitted changes: add-cache.txt'])

    def test_a_long_list_of_changed_files_is_cut(self):
        sid, folder, _ = self.run_of()
        for n in range(8):
            (folder / f'f{n}.txt').write_text('x', encoding='utf-8')
        git(folder, 'add', '.')
        git(folder, 'commit', '-qm', 'more')
        for n in range(8):
            (folder / f'f{n}.txt').write_text('y', encoding='utf-8')
        self.assertEqual(self.reasons(sid, folder),
                         ['uncommitted changes: f0.txt, f1.txt, f2.txt, f3.txt, f4.txt (+3 more)'])

    def test_the_reviews_that_did_not_finish_name_the_phase(self):
        for phase in ('implementing tasks', 'code review', 'external review'):
            sid, folder, _ = self.run_of(log='', events=[self.section(phase)])
            self.assertEqual(self.reasons(sid, folder),
                             [f'the reviews did not finish (stopped in {phase})'])
            git(self.repo, 'worktree', 'remove', '--force', str(folder))
            git(self.repo, 'branch', '-D', 'add-cache')

    def test_a_finalizing_section_finishes_the_reviews(self):
        sid, folder, _ = self.run_of(log='', events=[self.section('code review'),
                                                      self.section('finalizing')])
        self.assertEqual(self.reasons(sid, folder), [])

    def test_the_archived_plan_finishes_the_reviews(self):
        sid, folder, _ = self.run_of(log='')
        (folder / 'docs/plans/completed').mkdir()
        git(folder, 'mv', self.PLAN_REL, 'docs/plans/completed/20261116-add-cache.md')
        git(folder, 'commit', '-qm', 'archive')
        self.assertEqual(self.reasons(sid, folder), [])

    def test_an_archived_plan_only_in_the_repo_is_no_signal_for_a_run_with_a_worktree(self):
        sid, folder, _ = self.run_of(log='')
        (self.repo / 'docs/plans/completed').mkdir(parents=True)
        (self.repo / 'docs/plans/completed/20261116-add-cache.md').write_text(
            self.PLAN_DONE, encoding='utf-8')
        self.assertEqual(self.reasons(sid, folder),
                         ['the reviews did not finish (no phase was seen)'])

    def test_a_line_that_only_contains_the_final_text_is_not_enough(self):
        sid, folder, _ = self.run_of(log='--- claude review 1 ---\n[26-12-06 12:36:02] note: '
                                          'all phases completed successfully, almost\n')
        self.assertEqual(self.reasons(sid, folder),
                         ['the reviews did not finish (no phase was seen)'])

    def test_a_final_line_before_the_last_section_header_does_not_count(self):
        sid, folder, _ = self.run_of(log=self.FINAL_LOG + '--- task iteration 1 ---\n')
        self.assertEqual(self.reasons(sid, folder),
                         ['the reviews did not finish (no phase was seen)'])

    def test_tasks_only_skips_the_reviews(self):
        for flag in ('--tasks-only', '-t'):
            sid, folder, _ = self.run_of(log='', argv=['ralphex', flag, self.PLAN_REL])
            self.assertEqual(self.reasons(sid, folder), [])
            git(self.repo, 'worktree', 'remove', '--force', str(folder))
            git(self.repo, 'branch', '-D', 'add-cache')

    def test_a_review_skipped_event_and_a_stop_in_the_claude_review_is_a_draft(self):
        sid, folder, _ = self.run_of(log='', events=[
            {'kind': 'review-skipped'}, self.section('code review')])
        self.assertEqual(self.reasons(sid, folder),
                         ['the reviews did not finish (stopped in code review)'])

    def test_all_reasons_are_listed_together(self):
        sid, folder, _ = self.run_of(plan_text=self.PLAN_OPEN, log='',
                                     events=[self.section('implementing tasks')])
        (folder / 'add-cache.txt').write_text('changed', encoding='utf-8')
        self.assertEqual(self.reasons(sid, folder), [
            '1 open boxes (Task 2: Second)', 'uncommitted changes: add-cache.txt',
            'the reviews did not finish (stopped in implementing tasks)'])

    def test_worktree_run_from_master_opens_a_pr_into_master(self):
        folder = self.work('add-cache')
        # an old [publish] section is ignored: only the chat changes the mode (--mode, --draft)
        old = Path(self.tmp.name) / 'autopilot.conf'
        old.write_text('[publish]\nmode = off\ndraft = true\n')
        out = self.publish(self.session('master'), env=dict(self.env, AUTOPILOT_CONFIG=str(old)))
        self.assertIsNone(out['skipped'], out)
        self.assertEqual((out['branch'], out['base'], out['pushed'], out['commits']),
                         ('add-cache', 'master', True, 1))
        self.assertEqual(Path(out['folder']).resolve(), folder.resolve())
        self.assertEqual(out['pr'], {'url': 'https://github.com/o/r/pull/8', 'created': True,
                                     'draft': False, 'base': 'master'})
        create = self.gh()[-1]
        self.assertEqual(create[:2], ['pr', 'create'])
        self.assertEqual(create[create.index('--base') + 1], 'master')
        self.assertEqual(create[create.index('--head') + 1], 'add-cache')
        self.assertNotIn('--draft', create)
        self.assertIn('add-cache', subprocess.check_output(['git', 'ls-remote', '--heads', str(self.remote)], text=True))
        report = subprocess.run([sys.executable, str(DRIVER), 'report', '--flow', 'f1'],
                                cwd=self.repo, env=self.env, capture_output=True, text=True)
        rgit = json.loads(report.stdout)['git']
        self.assertEqual((rgit['branch'], len(rgit['commits'])), ('add-cache', 1))
        self.assertIn('Opened pull request', rgit['published'])

    def test_the_recorded_choice_of_the_user_holds_without_the_flags(self):
        self.work('add-cache')
        autopilot_ready.configs(self.repo)
        self.env.update(autopilot_ready.environment(self.env['PATH']))

        def ap(*args):
            res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=self.repo,
                                 env=self.env, capture_output=True, text=True)
            return json.loads(res.stdout.strip().splitlines()[-1])
        # the test runs the session: its own config file, never the `/none` of setUp
        self.env['AUTOPILOT_CONFIG'] = str(Path(self.tmp.name) / 'autopilot-config')
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])
        flow = ap('flow', 'start', '--kind', 'simple', '--task', 'add a cache')['flow']

        def run():
            sid = self.session('master')
            path = Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid / 'session.json'
            path.write_text(json.dumps(dict(json.loads(path.read_text()), flow=flow)))
            return sid
        ap('flow', 'publish-choice', '--flow', flow, '--mode', 'off')
        out = self.publish(run())
        self.assertEqual((out['mode'], out['pushed']), ('off', False), out)
        ap('flow', 'publish-choice', '--flow', flow, '--draft')
        out = self.publish(run())
        self.assertEqual((out['mode'], out['pr']['draft']), ('pr', True), out)

    def test_feature_worktree_targets_the_branch_it_was_created_from(self):
        git(self.repo, 'branch', 'develop')
        git(self.repo, 'push', '-q', 'origin', 'develop')
        self.work('feature-x', start='develop')
        out = self.publish(self.session('feature-x', status='failed'))
        self.assertEqual((out['branch'], out['base']), ('feature-x', 'develop'))
        self.assertIn('created from develop', out['base_why'])
        self.assertTrue(out['pr']['draft'])
        self.assertEqual(out['draft_reasons'], ['the run is failed'])

    def test_base_missing_on_the_remote_falls_back_to_the_default_branch(self):
        git(self.repo, 'branch', 'local-only')
        self.work('feature-y', start='local-only')
        out = self.publish(self.session('feature-y'))
        self.assertEqual(out['base'], 'master')
        self.assertIn('not on origin', out['base_why'])

    def test_open_pr_is_reused_and_nothing_to_publish_is_skipped(self):
        self.work('add-cache')
        out = self.publish(self.session('master'), env=dict(self.env, FAKE_PR_OPEN='1'))
        self.assertEqual(out['pr'], {'url': 'https://github.com/o/r/pull/7', 'created': False,
                                     'base': 'master'})
        self.assertFalse(any(c[:2] == ['pr', 'create'] for c in self.gh()))
        empty = self.publish(self.session('master', plan='docs/plans/x-none.md'))
        self.assertIn('no branch', empty['skipped'])
        off = self.publish(self.session('master'), '--mode', 'off')
        self.assertEqual((off['pushed'], off['skipped']),
                         (False, 'publish --mode off: the user asked to keep the branch local'))

    # --- publish decides ready or draft from the facts (Story 11) ---
    def reset(self, folder):
        """Drop the run branch, also on the remote, so the next case pushes it fresh."""
        git(self.repo, 'worktree', 'remove', '--force', str(folder))
        git(self.repo, 'branch', '-D', 'add-cache')
        git(self.remote, 'branch', '-D', 'add-cache')

    def create_call(self):
        return [c for c in self.gh() if c[:2] == ['pr', 'create']][-1]

    def body_of(self, call):
        return call[call.index('--body') + 1]

    def archive(self, folder):
        (folder / 'docs/plans/completed').mkdir()
        git(folder, 'mv', self.PLAN_REL, 'docs/plans/completed/20261116-add-cache.md')
        git(folder, 'commit', '-qm', 'archive')

    def assert_draft(self, out, *parts):
        """A draft: the output, the create call and the body all hold the reason."""
        create = self.create_call()
        self.assertIn('--draft', create)
        self.assertTrue(out['pr']['draft'], out)
        self.assertTrue(out['draft_reasons'], out)
        for part in parts:
            self.assertTrue(any(part in r for r in out['draft_reasons']), out['draft_reasons'])
            self.assertIn(part, self.body_of(create))
        self.assertIn('Draft because:', self.body_of(create))

    def test_a_stopped_run_that_finished_gets_a_ready_pull_request(self):
        for how in ('archived plan', 'final line'):
            with self.subTest(how=how):
                sid, folder, _ = self.run_of(log='' if how == 'archived plan' else self.FINAL_LOG)
                if how == 'archived plan':
                    self.archive(folder)
                out = self.publish(sid)
                self.assertIsNone(out['skipped'], out)
                self.assertEqual(out['draft_reasons'], [])
                self.assertFalse(out['pr']['draft'])
                self.assertNotIn('--draft', self.create_call())
                self.assertNotIn('Draft because', self.body_of(self.create_call()))
                self.reset(folder)

    def test_a_run_stopped_in_the_reviews_is_a_draft_with_the_reason(self):
        cases = {
            'code review': dict(events=[self.section('code review')]),
            'implementing tasks': dict(events=[self.section('implementing tasks')]),
            'review-skipped then the claude review': dict(
                events=[{'kind': 'review-skipped'}, self.section('code review')]),
        }
        for name, extra in cases.items():
            with self.subTest(case=name):
                sid, folder, _ = self.run_of(log='', **extra)
                out = self.publish(sid)
                self.assert_draft(out, 'the reviews did not finish (stopped in ')
                self.reset(folder)

    def test_open_work_and_changed_files_give_a_draft_with_that_reason(self):
        sid, folder, _ = self.run_of(plan_text=self.PLAN_OPEN)
        self.assert_draft(self.publish(sid), '1 open boxes (Task 2: Second)')
        self.reset(folder)
        sid, folder, _ = self.run_of(plan_text=self.PLAN_OPEN)
        (folder / self.PLAN_REL).write_text(self.PLAN_DONE, encoding='utf-8')
        self.assert_draft(self.publish(sid), 'uncommitted work: Task 2: Second')
        self.reset(folder)
        sid, folder, _ = self.run_of()
        (folder / 'add-cache.txt').write_text('changed', encoding='utf-8')
        self.assert_draft(self.publish(sid), 'uncommitted changes: add-cache.txt')

    def test_draft_flag_forces_a_draft_for_a_finished_stopped_run(self):
        sid, folder, _ = self.run_of()
        out = self.publish(sid, '--draft')
        self.assert_draft(out, '--draft was set')
        self.assertEqual(out['draft_reasons'], ['--draft was set'])
        self.assertEqual(out['skipped'], 'opened as a draft: --draft was set')

    def published(self, sid):
        """The result lines of publish in the decision log of the session."""
        log = Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid / 'decisions.jsonl'
        return [d['text'] for d in map(json.loads, log.read_text(encoding='utf-8').splitlines())
                if 'result' in d]

    def test_a_draft_is_logged_with_its_reason_and_reaches_the_report(self):
        sid, _, _ = self.run_of(log='')
        self.publish(sid)
        text = self.published(sid)[-1]
        self.assertTrue(text.startswith('Opened draft pull request '), text)
        self.assertIn('as a draft because: the reviews did not finish', text)
        report = subprocess.run([sys.executable, str(DRIVER), 'report', '--flow', 'f1'],
                                cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(json.loads(report.stdout)['git']['published'], text)

    def test_a_second_publish_of_the_same_draft_logs_no_second_result(self):
        sid, _, _ = self.run_of(log='')
        first = self.publish(sid)
        env = dict(self.env, FAKE_PR_OPEN='1', FAKE_PR_DRAFT='1', FAKE_PR_URL=first['pr']['url'])
        again = self.publish(sid, env=env)
        self.assertEqual((again['pr']['created'], again['pr']['draft']), (False, True))
        self.assertEqual(len(self.published(sid)), 1)

    def test_a_commit_after_the_checks_is_not_pushed(self):
        from autopilot_driver import publish as publish_mod
        sid, folder, _ = self.run_of()

        def read(cwd, *args):
            return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True,
                                  text=True).stdout.strip()

        tip = read(folder, 'rev-parse', 'HEAD')
        decide = publish_mod.draft_reasons

        def decide_then_commit(*args):
            reasons = decide(*args)
            git(folder, 'commit', '-qm', 'late', '--allow-empty')
            return reasons

        args = argparse.Namespace(session=sid, mode=None, base=None, title=None, body_file=None,
                                  draft=False, step=None)
        with unittest.mock.patch.dict(os.environ, self.env), \
                unittest.mock.patch.object(publish_mod, 'draft_reasons', decide_then_commit), \
                unittest.mock.patch.object(publish_mod, 'emit') as emitted:
            publish_mod.publish_run(args)
        self.assertTrue(emitted.call_args[0][0]['pushed'], emitted.call_args)
        self.assertEqual(read(self.remote, 'rev-parse', 'add-cache'), tip)
        self.assertNotEqual(read(folder, 'rev-parse', 'HEAD'), tip)
        self.assertEqual(read(folder, 'rev-parse', '--abbrev-ref', 'add-cache@{upstream}'),
                         'origin/add-cache')

    def test_a_body_file_also_gets_the_draft_reasons(self):
        sid, _, _ = self.run_of(log='')
        body = Path(self.tmp.name) / 'body.md'
        body.write_text('My own text.\n', encoding='utf-8')
        self.assert_draft(self.publish(sid, '--body-file', str(body)),
                          'the reviews did not finish')
        self.assertTrue(self.body_of(self.create_call()).startswith('My own text.\n\nDraft because:'))

    def test_the_backlog_commit_comes_before_the_check_of_the_changed_files(self):
        sid, folder, _ = self.run_of()
        index = folder / 'docs/backlog/README.md'
        index.parent.mkdir(parents=True)
        index.write_text('# Backlog\n', encoding='utf-8')
        git(folder, 'add', '.')
        git(folder, 'commit', '-qm', 'backlog index')
        index.write_text('# Backlog\n\nchanged\n', encoding='utf-8')
        out = self.publish(sid)
        self.assertTrue(out['backlog']['commit'], out)
        self.assertEqual(out['draft_reasons'], [])

    def test_draft_flag_is_the_option_of_each_call_and_is_not_stored(self):
        sid, folder, _ = self.run_of()
        self.crash_publish(sid, 'publish.record-push.done')
        out = self.publish(sid, '--draft')
        self.assertTrue(out['resumed'], out)
        self.assert_draft(out, '--draft was set')

    def test_a_done_run_is_still_ready(self):
        self.work('add-cache')
        out = self.publish(self.session('master', status='done'))
        self.assertEqual((out['draft_reasons'], out['pr']['draft']), ([], False))
        self.assertNotIn('--draft', self.create_call())

    def crash_publish(self, sid, point, *args):
        self.env['AUTOPILOT_LOCK_STALE'] = '1'  # the rerun takes the dead run's lock after 1 s, not 60
        res = subprocess.run([sys.executable, str(DRIVER), 'publish', sid, *args], cwd=self.repo,
                             env=dict(self.env, AUTOPILOT_CRASH_AT=point), capture_output=True,
                             text=True)
        self.assertEqual(res.returncode, 137, res.stdout + res.stderr)

    def test_a_rerun_keeps_the_stored_reasons_and_a_new_tip_decides_again(self):
        sid, folder, _ = self.run_of()
        (folder / 'add-cache.txt').write_text('changed', encoding='utf-8')
        self.crash_publish(sid, 'publish.record-push.done')
        git(folder, 'checkout', '--', 'add-cache.txt')  # the tree is clean now, the tip is the same
        out = self.publish(sid)
        self.assertTrue(out['resumed'], out)
        self.assertEqual(out['draft_reasons'], ['uncommitted changes: add-cache.txt'])
        self.assert_draft(out, 'uncommitted changes: add-cache.txt')
        self.reset(folder)
        # a new tip makes a new decision: the user commits the change, so nothing is open
        sid, folder, _ = self.run_of()
        (folder / 'add-cache.txt').write_text('changed', encoding='utf-8')
        self.crash_publish(sid, 'publish.record-push.done')
        git(folder, 'commit', '-qam', 'the user commits it')
        out = self.publish(sid)
        self.assertNotIn('resumed', out)
        self.assertEqual(out['draft_reasons'], [])

    def test_a_rerun_after_another_end_of_the_run_decides_again(self):
        sid, _, sdir = self.run_of(log='')
        self.crash_publish(sid, 'publish.record-push.done')
        (sdir / 'state.json').write_text(json.dumps({'status': 'done'}))
        out = self.publish(sid)
        self.assertEqual((out['draft_reasons'], out['pr']['draft']), ([], False))


class ClaudeAvailability(unittest.TestCase):
    def test_missing_disabled_logged_out_unverified_and_usable(self):
        with unittest.mock.patch.object(shutil, 'which', return_value=None):
            self.assertEqual(capabilities.claude_status(), (False, 'claude is not installed'))
        with unittest.mock.patch.object(shutil, 'which', return_value='/bin/claude'), \
                unittest.mock.patch.object(common, 'run_quiet') as auth:
            ok, reason = capabilities.claude_status({'cli.claude': {'enabled': 'false'}})
            self.assertFalse(ok)
            self.assertIn('disabled for routing', reason)
            auth.assert_not_called()
            for result, expected in [((0, '{"loggedIn": true}'), None),
                                     ((0, '{"loggedIn": false}'), 'not logged in'),
                                     ((1, '{"loggedIn": true}'), 'not logged in'),
                                     ((None, 'timeout'), 'could not be checked'),
                                     ((0, '[]'), 'not logged in')]:
                with self.subTest(result=result):
                    auth.return_value = result
                    ok, reason = capabilities.claude_status()
                    self.assertEqual(ok, expected is None)
                    if expected:
                        self.assertIn(expected, reason)
            auth.assert_called_with(['/bin/claude', 'auth', 'status', '--json'], timeout=20,
                                    env=None)

    def test_fallback_keeps_routing_and_requires_existing_codex_command(self):
        with tempfile.TemporaryDirectory() as repo, \
                unittest.mock.patch.object(shutil, 'which', return_value='/bin/codex'):
            reason = capabilities.codex_fallback_blocker(repo, {'claude_command': 'agrouter'})
            self.assertIn('routing wrapper', reason)
            self.assertIsNone(capabilities.codex_fallback_blocker(repo, {}))
        with unittest.mock.patch.object(shutil, 'which', return_value=None):
            self.assertIn('codex_command is missing',
                          capabilities.codex_fallback_blocker('/none', {'codex_command': 'missing'}))

    def test_fallback_preserves_explicit_external_review_requests(self):
        for flags in (['--external-only'], ['-c'], ['--external-review-tool=codex'],
                      ['--external-review-tool', 'custom']):
            with self.subTest(flags=flags):
                self.assertIn('requires Claude', capabilities.codex_fallback_blocker('/none', {}, flags))
        with unittest.mock.patch.object(shutil, 'which', return_value='/bin/codex'):
            self.assertIsNone(capabilities.codex_fallback_blocker(
                '/none', {}, ['--external-review-tool=none']))


class WrapperInstall(unittest.TestCase):
    def test_windows_pair_routes_docs_arguments_stdin_and_exit_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, fakebin = Path(tmp) / 'repo with spaces', Path(tmp) / 'bin'
            repo.mkdir(); fakebin.mkdir()
            (repo / 'docs/design notes').mkdir(parents=True)
            names = ["Agent's Guide.md", 'docs/design notes/架构.md']
            for name in names:
                (repo / name).write_text('document', encoding='utf-8')
            python_tool(fakebin / 'agrouter', textwrap.dedent('''\
                import json, os, sys
                print(json.dumps({'args': sys.argv[1:], 'prompt': sys.stdin.read()}))
                sys.exit(int(os.environ.get('FAKE_ROUTER_EXIT', '0')))
                '''))
            env = dict(os.environ, PATH=str(fakebin) + os.pathsep + os.environ['PATH'], PYTHONUTF8='1')
            result = subprocess.run([sys.executable, str(DRIVER), 'install-wrapper', '--windows',
                                     '--docs', names[0], '--doc-dirs', 'docs/design notes'],
                                    cwd=repo, env=env, capture_output=True, text=True,
                                    encoding='utf-8', check=True)
            command = json.loads(result.stdout)['codex_command']
            self.assertEqual(command, '.ralphex/scripts/codex-agrouter.cmd')
            launcher = (repo / command).read_bytes()
            self.assertNotIn(sys.executable.encode('utf-8'), launcher)
            self.assertIn(b'py -3 -X utf8', launcher)
            self.assertNotIn(b'__PYTHON__', launcher)
            self.assertNotIn(b'\r\r\n', launcher)
            wrapper = docsconfig.parse_wrapper(str(repo), command)
            self.assertEqual(wrapper['style'], 'autopilot')
            self.assertTrue(wrapper['routes'])
            self.assertEqual(wrapper['docs'], names[:1])
            self.assertEqual(wrapper['doc_dirs'], ['docs/design notes'])
            payload = (repo / command).with_suffix('.py')
            # Exercise the actual CMD launcher on Windows, its Python payload elsewhere.
            argv = [str(repo / command)] if os.name == 'nt' else [sys.executable, str(payload)]
            flags = ['exec', '-c', 'model="x y"', '--json']
            prompt = 'Review the plan: שלום 世界\n'
            for exit_code in (0, 7):
                run_env = dict(env, FAKE_ROUTER_EXIT=str(exit_code))
                if exit_code:
                    run_env['AUTOPILOT_PYTHON'] = sys.executable
                res = subprocess.run(argv + flags, shell=os.name == 'nt', cwd=repo,
                                     env=run_env, input=prompt,
                                     capture_output=True, text=True, encoding='utf-8')
                self.assertEqual(res.returncode, exit_code, res.stderr)
                captured = json.loads(res.stdout)
                self.assertEqual(captured['args'], ['exec', 'codex',
                    *[f'--doc={repo.resolve() / name}' for name in names], '--', *flags[1:]])
                self.assertEqual(captured['prompt'], prompt)
            with unittest.mock.patch.object(common, 'WINDOWS', True):
                self.assertEqual(common.command_kwargs([str(repo / command), *flags]),
                                 {'args': [sys.executable, str(payload), *flags]})

    def run_wrapper(self, docs, doc_dirs, extra=()):
        with tempfile.TemporaryDirectory() as tmp:
            repo, fakebin = Path(tmp) / 'repo', Path(tmp) / 'bin'
            (repo / 'docs/arch').mkdir(parents=True)
            fakebin.mkdir()
            for name in ('AGENTS.md', 'docs/arch/a.md', 'docs/arch/b.md', *extra):
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                (repo / name).write_text('x')
            fake = fakebin / 'agrouter'
            fake.write_text('#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a"; done\n')
            fake.chmod(0o755)
            res = subprocess.run([sys.executable, str(DRIVER), 'install-wrapper', '--docs', *docs,
                                  '--doc-dirs', *doc_dirs], cwd=repo, capture_output=True,
                                 text=True, check=True)
            cmd = json.loads(res.stdout)['codex_command']
            self.parsed = docsconfig.parse_wrapper(str(repo), cmd)
            env = dict(os.environ, PATH=f"{fakebin}{os.pathsep}{os.environ['PATH']}")
            out = subprocess.run(['/bin/bash', str(repo / cmd), 'exec', '-c', 'model="x y"', '--json'],
                                 cwd=repo, env=env, capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            roots = (str(repo.resolve()), str(repo))
            return [l.replace(roots[0], 'ROOT').replace(roots[1], 'ROOT')
                    for l in out.stdout.splitlines()]

    @unittest.skipIf(os.name == 'nt', 'POSIX wrapper')
    def test_docs_and_globbed_dirs_reach_router_before_native_args(self):
        self.assertEqual(self.run_wrapper(['AGENTS.md'], ['docs/arch']), [
            'exec', 'codex', '--doc=ROOT/AGENTS.md', '--doc=ROOT/docs/arch/a.md',
            '--doc=ROOT/docs/arch/b.md', '--', '-c', 'model="x y"', '--json'])

    @unittest.skipIf(os.name == 'nt', 'POSIX wrapper')
    def test_shell_characters_in_file_names_stay_literal(self):
        names = ['docs/$schema.md', "docs/it's `here`.md"]
        self.assertEqual(self.run_wrapper(names, ["docs/$dir's"], extra=["docs/$dir's/c.md"]), [
            'exec', 'codex', '--doc=ROOT/docs/$schema.md', "--doc=ROOT/docs/it's `here`.md",
            "--doc=ROOT/docs/$dir's/c.md", '--', '-c', 'model="x y"', '--json'])
        self.assertEqual((self.parsed['docs'], self.parsed['doc_dirs']),
                         (sorted(names), ["docs/$dir's"]))

    @unittest.skipIf(os.name == 'nt', 'POSIX wrapper')
    def test_no_docs_works_on_old_bash(self):
        self.assertEqual(self.run_wrapper([], []),
                         ['exec', 'codex', '--', '-c', 'model="x y"', '--json'])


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

    def test_wrapper_version_reads_the_marker(self):
        self.assertEqual(common.wrapper_version('# autopilot-wrapper: generated'), 1)
        self.assertEqual(common.wrapper_version('# autopilot-wrapper\n'), 1)
        self.assertEqual(common.wrapper_version('# autopilot-wrapper v2: generated'), 2)
        self.assertEqual(common.wrapper_version('rem autopilot-wrapper v10: x'), 10)
        self.assertIsNone(common.wrapper_version('exec agrouter exec codex -- "$@"'))
        self.assertIsNone(common.wrapper_version(None))

    def test_every_template_carries_the_current_version(self):
        assets = ROOT / 'autopilot/skills/autopilot-setup/assets'
        for name in ('codex-agrouter.sh', 'codex-agrouter.py', 'codex-agrouter.cmd'):
            with self.subTest(template=name):
                text = (assets / name).read_text(encoding='utf-8')
                self.assertEqual(common.wrapper_version(text), common.WRAPPER_VERSION)
                self.assertIn(self.V2, text.splitlines()[1] if name.endswith(('.sh', '.cmd'))
                              else text.splitlines()[0])

    def test_a_new_install_is_current_and_a_pair_counts_as_its_older_file(self):
        command = self.install('--windows', old=False)
        self.assertEqual(self.parsed(command)['version'], common.WRAPPER_VERSION)
        payload = (self.repo / command).with_suffix('.py')
        payload.write_text(payload.read_text(encoding='utf-8').replace(self.V2, self.V1),
                           encoding='utf-8')
        self.assertEqual(self.parsed(command)['version'], 1)

    def test_a_hand_written_wrapper_has_no_version(self):
        hand = self.repo / '.ralphex/scripts/mine.sh'
        hand.parent.mkdir()
        hand.write_text('exec agrouter exec codex -- "$@"\n')
        self.assertIsNone(self.parsed('.ralphex/scripts/mine.sh')['version'])

    def test_upgrade_writes_an_old_sh_wrapper_again_and_keeps_its_docs(self):
        command = self.install()
        before = self.parsed(command)
        self.assertEqual((before['version'], before['docs'], before['doc_dirs']),
                         (1, list(self.DOCS), self.DOC_DIRS))
        config = self.config.read_bytes()
        out = self.ap('upgrade-wrapper')
        self.assertEqual((out['ok'], out['upgraded'], out['version'], out['to']),
                         (True, True, 1, common.WRAPPER_VERSION))
        after = self.parsed(command)
        self.assertEqual((after['version'], after['style'], after['docs'], after['doc_dirs']),
                         (common.WRAPPER_VERSION, 'autopilot', before['docs'], before['doc_dirs']))
        text = (self.repo / command).read_text(encoding='utf-8')
        self.assertIn(self.V2, text)
        self.assertNotIn(self.V1, text)
        self.assertEqual(self.config.read_bytes(), config)  # same path: the config stays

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

    def test_upgrade_follows_a_wrapper_at_another_path_and_rewrites_the_config(self):
        command = self.install()
        elsewhere = self.repo / 'tools'
        elsewhere.mkdir()
        scripts = self.repo / '.ralphex/scripts'
        for path in sorted(scripts.iterdir()):  # the .sh file, or the .cmd and .py pair on Windows
            shutil.move(str(path), str(elsewhere / path.name))
        moved = f'tools/{Path(command).name}'
        self.config.write_text(f'codex_command = {moved}\n')
        out = self.ap('upgrade-wrapper')
        self.assertTrue(out['upgraded'], out)
        self.assertEqual(out['codex_command'], command)
        self.assertIn(f'codex_command = {command}', self.config.read_text())
        self.assertEqual(self.parsed(command)['docs'], list(self.DOCS))
        self.assertIn(self.V1, (self.repo / moved).read_text(encoding='utf-8'))  # the old file is not touched

    def test_a_hand_written_wrapper_keeps_its_bytes(self):
        hand = self.repo / '.ralphex/scripts/codex-agrouter.sh'
        hand.parent.mkdir()
        body = b'docs=(\n  --doc="$root/AGENTS.md"\n)\nexec agrouter exec codex "${docs[@]}" -- "$@"\n'
        hand.write_bytes(body)
        self.config.write_text('codex_command = .ralphex/scripts/codex-agrouter.sh\n')
        out = self.ap('upgrade-wrapper')
        self.assertEqual((out['ok'], out['upgraded']), (True, False))
        self.assertIn('hand-written', out['message'])
        self.assertEqual(hand.read_bytes(), body)

    def test_a_current_wrapper_keeps_its_bytes(self):
        command = self.install(old=False)
        before = (self.repo / command).read_bytes()
        out = self.ap('upgrade-wrapper')
        self.assertEqual((out['ok'], out['upgraded']), (True, False))
        self.assertIn('current', out['message'])
        self.assertEqual((self.repo / command).read_bytes(), before)

    def test_no_configured_wrapper_is_nothing_to_upgrade(self):
        out = self.ap('upgrade-wrapper')
        self.assertEqual((out['ok'], out['upgraded']), (True, False))
        self.assertIn('nothing to upgrade', out['message'])

    def test_set_docs_writes_v2_over_a_v1_wrapper(self):
        command = self.install()
        out = self.ap('set-docs', '--docs', 'AGENTS.md', 'README.md', '--doc-dirs', 'docs/arch')
        self.assertTrue(out['wrapper']['ok'], out)
        after = self.parsed(command)
        self.assertEqual((after['version'], after['docs'], after['doc_dirs']),
                         (common.WRAPPER_VERSION, ['AGENTS.md', 'README.md'], ['docs/arch']))
        self.assertIn(self.V2, (self.repo / command).read_text(encoding='utf-8'))


class DocDrift(unittest.TestCase):
    def test_reports_missing_and_unlisted_docs_for_both_wrapper_styles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'docs/arch').mkdir(parents=True)
            for name in ('AGENTS.md', 'docs/arch/a.md', 'docs/arch/new.md'):
                (root / name).write_text('x')
            args = 'exec claude --doc=AGENTS.md --doc=docs/arch/a.md --doc=gone.md -- --verbose'
            for wrapper in ('docs=()\ndoc_dirs=(\n  "docs/arch"\n)\n',
                            'for doc in "$root"/docs/arch/*.md; do\n'):
                (root / 'w.sh').write_text(wrapper)
                self.assertEqual(docsconfig.doc_drift(str(root), args, 'w.sh'),
                                 {'missing': ['gone.md'], 'unlisted': ['docs/arch/new.md']})
            synced = 'exec claude --doc=AGENTS.md --doc=docs/arch/a.md --doc=docs/arch/new.md --'
            self.assertIsNone(docsconfig.doc_drift(str(root), synced, 'w.sh'))


class DesignSessionTests(unittest.TestCase):
    """`design create` and `design review` with the fake runner and a real supervisor."""

    setUp = AutopilotDriver.setUp
    commit_configs = AutopilotDriver.commit_configs
    drive = AutopilotDriver.drive
    wait = AutopilotDriver.wait
    until = AutopilotDriver.until

    def flow(self, env=None):
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])  # the test runs the session
        return self.drive('flow', 'start', '--kind', 'complex', '--task', 'add a cache',
                          env=env)['flow']

    def state(self, session):
        return json.loads((Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / session
                           / 'state.json').read_text(encoding='utf-8'))

    def design(self, name='x.md'):
        path = self.repo / 'docs/designs' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('# Epic\n', encoding='utf-8')
        return f'docs/designs/{name}'

    def test_design_create_starts_the_design_flag_with_the_context_and_the_wait(self):
        flow = self.flow()
        start = self.drive('design', 'create', '--desc', 'add caching', '--flow', flow)
        self.assertIn('--no-color --design add caching Autopilot context:', start['command'])
        self.assertEqual(start['mode'], 'design')
        rep = self.until(start['session'], 'done')
        log = Path(rep['log']).read_text(encoding='utf-8')
        self.assertIn('ARGS: --design add caching ', log)  # the task, then the context block
        self.assertIn('Autopilot context:', log)
        self.assertRegex(log, r'--wait=\d+s')
        listed = [x for x in self.drive('list')['sessions'] if x['session'] == start['session']]
        self.assertEqual([(x['kind'], x['mode']) for x in listed], [('plan', 'design')])
        self.assertNotIn('plan_file', self.state(start['session']))  # the guard reads it as a plan

    def test_design_review_starts_the_design_review_flag_and_reviews_an_edited_file(self):
        flow = self.flow()
        epic = self.design()
        first = self.drive('design', 'review', epic, '--flow', flow)
        self.assertIn(f'--no-color --design-review {epic}', first['command'])
        self.assertEqual(first['mode'], 'design-review')
        rep = self.until(first['session'], 'done')
        self.assertIn(f'ARGS: --design-review {epic}', Path(rep['log']).read_text(encoding='utf-8'))
        listed = [x for x in self.drive('list')['sessions'] if x['session'] == first['session']]
        self.assertEqual([(x['kind'], x['mode']) for x in listed], [('plan', 'design-review')])
        state = self.state(first['session'])
        self.assertEqual(state['epic_file'], epic)
        self.assertNotIn('plan_file', state)
        # the user says no, edits the file and asks again: the second start works
        (self.repo / epic).write_text('# Epic\n\nEdited after a no.\n', encoding='utf-8')
        second = self.drive('design', 'review', epic, '--flow', flow)
        self.assertNotIn('error', second)
        self.assertNotEqual(second['session'], first['session'])
        self.until(second['session'], 'done')

    def test_an_old_runner_refuses_both_commands_and_starts_no_session(self):
        flow, epic = self.flow(), self.design()
        old = dict(self.env, AUTOPILOT_DESIGN='0')
        for args in (('create', '--desc', 'add caching'), ('review', epic)):
            err = self.drive('design', *args, '--flow', flow, env=old)['error']
            self.assertIn('has no --design', err)
            self.assertIn('autopilot-setup', err)
        self.assertEqual(self.drive('list')['sessions'], [])

    def test_a_second_start_of_the_same_target_is_refused_while_the_first_lives(self):
        gates = self.repo.parent / 'gates'
        gates.mkdir()
        flow, epic = self.flow(), self.design()
        env = dict(self.env, FAKE_GATE=str(gates / 'open'))
        sessions = []
        try:
            for args in (('create', '--desc', 'add caching'), ('review', epic)):
                first = self.drive('design', *args, '--flow', flow, env=env)
                self.assertNotIn('error', first)
                sessions.append(first['session'])
                err = self.drive('design', *args, '--flow', flow, env=env)['error']
                self.assertIn('session already active for this target', err)
                self.assertIn(first['session'], err)
        finally:
            # open the gate and wait for each runner to end: on Windows a live runner
            # holds output.log open, so the temporary folder cannot go before it ends
            (gates / 'open').write_text('')
            for sid in sessions:
                rep, deadline = self.wait(sid), time.time() + 30
                while rep['status'] not in ('done', 'failed', 'stopped') and time.time() < deadline:
                    rep = self.wait(sid, rep['seq'])

    def test_the_model_line_of_a_design_session_names_design_model(self):
        (self.repo / '.ralphex/config').write_text('design_model = opus:high\n', encoding='utf-8')
        flow = self.flow()
        # the fake runner prints the headers that the test author chose: this proves the
        # driver's chain, not the headers of the real ralphex (see docs/backlog)
        start = self.drive('design', 'create', '--desc', 'add caching', '--flow', flow)
        self.until(start['session'], 'done')
        state = json.loads((Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / start['session']
                            / 'state.json').read_text(encoding='utf-8'))
        phases = [e for e in state['events'] if e['kind'] == 'phase-start']
        self.assertTrue(phases)
        self.assertEqual({e['how'] for e in phases},
                         {'set by design_model = opus:high in .ralphex/config'})


class DesignContract(unittest.TestCase):
    """The output of `--design` and `--design-review` (FAKE_MODE=design, the order of ralphex
    v1.7.0-windows.8) under a real supervisor: the draft, the review, the result, Stop here."""

    setUp_driver = AutopilotDriver.setUp
    drive = AutopilotDriver.drive
    wait = AutopilotDriver.wait
    until = AutopilotDriver.until
    EPIC = 'docs/designs/20261210-cache.md'

    def setUp(self):
        self.setUp_driver()
        self.env['FAKE_MODE'] = 'design'
        self.state_root = Path(self.env['AUTOPILOT_STATE_DIR'])
        # a plan newer than every epic: a review that looks in the plans folder names it
        newer = self.repo / 'docs/plans/newer.md'
        newer.parent.mkdir(parents=True)
        newer.write_text('# Plan\n', encoding='utf-8')
        os.utime(newer, (time.time() + 3600,) * 2)
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])  # the test runs the session
        self.flow = self.drive('flow', 'start', '--kind', 'complex', '--task', 'add a cache')['flow']

    def start(self, *args, env=None):
        sid = self.drive('design', *args, '--flow', self.flow, env=env)['session']
        # a failed check leaves the runner at a prompt: stop it before the folder goes
        self.addCleanup(subprocess.run, [sys.executable, str(DRIVER), 'stop', sid],
                        cwd=self.repo, env=self.env, capture_output=True, timeout=60)
        return sid, self.state_root / 'sessions' / sid

    def next_prompt(self, sid, last=None):
        """The report of the next open prompt after last (a report of wait)."""
        since, old = (last or {}).get('seq', 0), ((last or {}).get('waiting') or {}).get('id')
        deadline = time.time() + 60
        while time.time() < deadline:
            rep = self.wait(sid, since)
            w = rep.get('waiting')
            if rep['status'] == 'waiting' and w and w['id'] != old:
                return rep
            self.assertNotIn(rep['status'], ('done', 'failed', 'stopped'), rep)
            since = rep['seq']
        self.fail(f'no new prompt after {old}')

    def answer(self, sid, rep, *answer):
        self.drive('answer', sid, '--prompt', str(rep['waiting']['id']), *answer)

    def stored_state(self, sdir):
        return json.loads((sdir / 'state.json').read_text(encoding='utf-8'))

    def next_text(self, sid, sdir, worker=None):
        """The `AP next` text of every update line of the session (from seq 0)."""
        rep = self.drive('wait', sid, '--timeout', '1', '--since', '0')
        return watch.next_text(rep, sdir, worker)

    def done(self, sid, sdir, rep):
        """The end: Stop here sent and logged, the epic in the state and in `AP next`."""
        rep = self.until(sid, 'done', rep['seq'])
        self.assertIn('ANSWER-START: Stop here', Path(rep['log']).read_text(encoding='utf-8'))
        logged = [(d['by'], d['answer'], d['reason'])
                  for d in common.read_jsonl(sdir / 'decisions.jsonl')
                  if d['kind'] == 'answer' and d['question'] == patterns.START_STORY_Q]
        self.assertEqual(logged, [('autopilot', 'Stop here', 'the driver starts the stories itself')])
        return rep, self.stored_state(sdir), self.next_text(sid, sdir)

    def review_pick(self, sid, sdir, rep, epic):
        """The first review question: the epic is known, and no plan, before it is asked."""
        rep = self.next_prompt(sid, rep)
        state = self.stored_state(sdir)
        self.assertEqual(state['epic_file'], epic)
        self.assertNotIn('plan_file', state)  # the guard and plan_progress read it as a plan
        w = rep['waiting']
        self.assertEqual((w['question'], w['policy_key']),
                         (patterns.DESIGN_REVIEW_PICK_Q, 'review_pick'))
        self.assertEqual({k: w['review'][k] for k in ('step', 'round', 'noun', 'epic_file')},
                         {'step': 'pick', 'round': 1, 'noun': 'design', 'epic_file': epic})
        self.assertEqual(w['review']['default']['answer'], patterns.REVIEW_EXTERNAL)
        self.assertIn('reviews designs here', w['review']['default']['reason'])
        text = watch.next_text(rep, sdir)
        self.assertIn('· design review: which reviewer', text)
        self.assertIn(f'epic: {epic} · round 1', text)
        return rep

    def test_design_session_in_the_order_of_the_runner(self):
        sid, sdir = self.start('create', '--desc', 'add caching')
        rep = self.next_prompt(sid)
        self.assertEqual((rep['waiting']['kind'], rep['waiting']['question']),
                         ('question', 'Which cache backend?'))
        self.answer(sid, rep, '--choice', '2')
        # draft 1 comes with its format problems; the sent-back ones never reach the user
        rep = self.next_prompt(sid, rep)
        w = rep['waiting']
        self.assertEqual((w['kind'], w['policy_key']), ('draft', 'design'))
        self.assertEqual(w['actions'], ['accept', 'revise', 'edited', 'reject'])
        self.assertIn('# Epic: cache\n### Story 1: add', Path(w['draft_file']).read_text(encoding='utf-8'))
        draft = self.repo.resolve() / 'docs/designs' / f'autopilot-draft.{sid}.MD'
        self.assertEqual(Path(w['edited_file']), draft)
        self.assertEqual(draft.read_text(encoding='utf-8'),
                         Path(w['draft_file']).read_text(encoding='utf-8'))
        problems = sdir / 'draft-problems.md'
        self.assertEqual(w['problems_file'], str(problems))
        listed = problems.read_text(encoding='utf-8')
        self.assertIn('- Story 2 names no files\n- the epic has no title\n', listed)
        self.assertNotIn('Done when', listed)
        text = watch.next_text(rep, sdir, 'design-1')
        self.assertIn(f'format problems: {problems}', text)
        self.assertIn(f'--decision design --details-file "{problems}"', text)
        # the worker relays it: the queue question has the problems and the design time
        q = self.drive('question', 'add', '--flow', self.flow, '--from', 'design-1', '--session',
                       sid, '--prompt', str(w['id']), '--question', 'Accept the epic draft?',
                       '--recommend', '1', '--reason', 'the problems are small', '--decision',
                       'design')
        self.assertIn('qid', q, q)
        stored = json.loads((self.state_root / 'flows' / self.flow / 'questions'
                             / f"{q['qid'].rsplit('.', 1)[1]}.json").read_text(encoding='utf-8'))
        self.assertEqual((stored['kind'], stored['decision'], stored['timeout'],
                          stored['remind_before'], stored['details_file']),
                         ('draft', 'design', 3600, 900, str(problems.resolve())))
        shown = self.drive('question', 'shown', q['qid'])
        self.assertIn(f'Draft: {draft}', shown['text'])
        self.assertIn(f'Details: {problems.resolve()}', shown['text'])
        got = self.drive('question', 'answer', q['qid'], '--action', 'revise', '--text',
                         'name the files', '--by', 'user')
        self.assertEqual((got['state'], got['sent']), ('answered', True))
        # draft 2 has no problems: no problems file; the user edits it
        rep = self.next_prompt(sid, rep)
        w = rep['waiting']
        self.assertEqual((w['kind'], w['policy_key'], w['problems_file']), ('draft', 'design', None))
        self.assertFalse(problems.exists())
        self.assertEqual(Path(w['edited_file']), draft)
        draft.write_text('EDITED EPIC\n', encoding='utf-8')
        self.answer(sid, rep, '--action', 'edited')
        rep = self.next_prompt(sid, rep)
        self.answer(sid, rep, '--action', 'accept')
        # the design review: the epic of `design epic written`, never the newer plan
        rep = self.review_pick(sid, sdir, rep, self.EPIC)
        self.answer(sid, rep, '--choice', '1')
        rep = self.next_prompt(sid, rep)
        review = rep['waiting']['review']
        self.assertEqual((review['step'], review['noun'], review['epic_file'], review['default']),
                         ('apply', 'design', self.EPIC,
                          {'answer': '1,3', 'reason': 'applies the critical and major findings'}))
        self.assertEqual(rep['waiting']['policy_key'], 'review_apply')
        self.answer(sid, rep, '--text', '1,3')
        rep = self.next_prompt(sid, rep)
        self.assertEqual((rep['waiting']['review']['round'], rep['waiting']['review']['default']),
                         (2, {'answer': patterns.REVIEW_SKIP,
                              'reason': 'one review round already revised the design'}))
        self.answer(sid, rep, '--choice', '3')
        rep, state, text = self.done(sid, sdir, rep)
        # the result line confirms the epic; a --design session has no review end line
        self.assertEqual((rep['epic_file'], state['epic_file']), (self.EPIC, self.EPIC))
        self.assertTrue((self.repo / self.EPIC).is_file())
        self.assertFalse(draft.exists())
        self.assertNotIn('plan_file', state)
        kinds = [e['kind'] for e in state['events']]
        self.assertNotIn('design-review-done', kinds)
        self.assertEqual([e['path'] for e in state['events'] if e['kind'] == 'design-written'],
                         [self.EPIC])
        lines = text.splitlines()
        for line in ('• Design review: Applying selected findings to the epic.',
                     '• Design review: Design revised.',
                     '⚠ Design review: Epic format: Story 2 names no files.',
                     '• Design review: Design review skipped.',
                     f'✓ Design written: {self.EPIC}.', f'DONE · epic file: {self.EPIC}'):
            self.assertIn(line, lines)
        self.assertTrue([x for x in lines if x.startswith('▶ Design review: plan review round 1')],
                        text)
        self.assertNotIn('Plan review', text)
        log = Path(rep['log']).read_text(encoding='utf-8')
        for expected in ('ANSWER: In-memory', 'FEEDBACK: name the files', 'EDITED: EDITED EPIC',
                         'REVIEWER: External reviewer', 'SELECTED: 1,3', 'REVIEWER: Skip review'):
            self.assertIn(expected, log)

    def test_an_absolute_epic_path_is_relative_before_the_review_question(self):
        sid, sdir = self.start('create', '--desc', 'add caching',
                               env=dict(self.env, FAKE_EPIC_PATH='absolute'))
        rep = self.next_prompt(sid)
        self.answer(sid, rep, '--choice', '1')
        rep = self.next_prompt(sid, rep)
        self.answer(sid, rep, '--action', 'accept')
        rep = self.review_pick(sid, sdir, rep, self.EPIC)
        self.assertIn(f'design epic written: {(self.repo / self.EPIC).resolve()}',
                      Path(rep['log']).read_text(encoding='utf-8'))
        self.answer(sid, rep, '--choice', '3')
        rep, state, _ = self.done(sid, sdir, rep)
        self.assertEqual(state['epic_file'], self.EPIC)

    def test_design_review_session_ends_with_its_line_and_stop_here(self):
        epic = 'docs/designs/x.md'
        (self.repo / epic).parent.mkdir(parents=True)
        (self.repo / epic).write_text('# Epic\n', encoding='utf-8')
        sid, sdir = self.start('review', epic)
        rep = self.review_pick(sid, sdir, None, epic)
        self.answer(sid, rep, '--choice', '2')  # the same agent, not the default
        rep = self.next_prompt(sid, rep)
        self.assertEqual(rep['waiting']['review']['default']['answer'], '1,3')
        self.answer(sid, rep, '--choice', '2')  # None
        rep, state, text = self.done(sid, sdir, rep)
        self.assertEqual((rep['epic_file'], state['epic_file']), (epic, epic))
        self.assertNotIn('plan_file', state)
        self.assertEqual([e['elapsed'] for e in state['events']
                          if e['kind'] == 'design-review-done'], ['1s'])
        self.assertNotIn('design-written', [e['kind'] for e in state['events']])
        lines = text.splitlines()
        for line in ('• Design review: No findings selected, epic left unchanged.',
                     '✓ Design review completed in 1s.', f'DONE · epic file: {epic}'):
            self.assertIn(line, lines)
        log = Path(rep['log']).read_text(encoding='utf-8')
        for expected in ('REVIEWER: Same agent', 'SELECTED: None'):
            self.assertIn(expected, log)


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

    def test_uncomments_template_section_and_key(self):
        out = ini.ini_set(self.TEMPLATE, 'api_key', 'K1', 'classifier.typesafe')
        self.assertIn('[classifier.typesafe]\n# url = https://example.test\napi_key = K1', out)
        self.assertIn('# [classifier.openai]\n# api_key =', out)

    def test_replaces_active_key_and_appends_missing(self):
        text = '[agrouter]\ntimeout = 10s\n\n[cli.codex]\nenabled = true\n'
        out = ini.ini_set(text, 'timeout', '30s', 'agrouter')
        out = ini.ini_set(out, 'classifier_provider', 'openai', 'agrouter')
        self.assertIn('[agrouter]\ntimeout = 30s\nclassifier_provider = openai\n', out)
        out = ini.ini_set(out, 'api_key', 'K', 'classifier.openai')
        self.assertTrue(out.endswith('[classifier.openai]\napi_key = K\n'))

    def test_flat_file_without_sections(self):
        text = 'claude_command = claude\n# task_model =\n'
        out = ini.ini_set(text, 'task_model', 'opus:', None)
        out = ini.ini_set(out, 'claude_command', 'agrouter', None)
        self.assertEqual(out, 'claude_command = agrouter\ntask_model = opus:\n')

    def test_empty_value_has_no_trailing_space(self):
        out = ini.ini_set('# codex_model = gpt\n', 'codex_model', '', None)
        self.assertEqual(out, 'codex_model =\n')

    def test_comment_above_key_once(self):
        out = ini.ini_set('# task_model =\n', 'task_model', ':', None, 'routed by the classifier')
        out = ini.ini_set(out, 'task_model', ':', None, 'routed by the classifier')
        self.assertEqual(out, '# routed by the classifier\ntask_model = :\n')

    def test_template_copy_overrides_nothing_until_set(self):
        text = '# note\ncolor_task = #2e8b57\n# task_model =\n[sec]\nk = v\n'
        out = templates.comment_out_values(text)
        self.assertEqual(out, '# note\n# color_task = #2e8b57\n# task_model =\n[sec]\n# k = v\n')
        self.assertEqual(list(ini.ini_active(out)), [])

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
# a design draft (ralphex.windows v1.7.0-windows.8): the menu of a plan draft
DESIGN_DRAFT_MENU = ('\n━━━ Design Draft ━━━\n# Epic: cache\n### Story 1: add\n- scope: x\n'
                     '━━━━━━━━━━\nReview the design draft\n  1) Accept\n  2) Revise\n'
                     '  3) Interactive review\n  4) Reject\nEnter number (1-4): ')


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

    def test_polling_keeps_edits_until_a_new_draft_is_printed(self):
        self.sup.buf = DRAFT_MENU
        prompt = self.sup.detect_prompt()
        edited = Path(prompt['edited_file'])
        self.assertIn('# Plan: cache', edited.read_text())
        edited.write_text('MY USER EDIT\n')
        for _ in range(3):
            self.sup.detect_prompt()
        self.assertEqual(edited.read_text(), 'MY USER EDIT\n')
        # a revision prints the draft again: that one gets a fresh editable copy
        revised = DRAFT_MENU.replace('- [ ] do it', '━━━━\n- [ ] test it')
        self.sup.buf += '2\nEnter revision feedback: x\n' + revised
        self.sup.detect_prompt()
        self.assertIn('━━━━\n- [ ] test it', edited.read_text(encoding='utf-8'))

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

    def test_a_resumed_session_can_clean_the_review_copy_without_replaying_the_prompt(self):
        self.sup.buf = DRAFT_MENU
        draft = Path(self.sup.detect_prompt()['edited_file'])
        approved = draft.with_name('cache.md')
        approved.write_text('# Approved plan\n', encoding='utf-8')
        with tempfile.TemporaryDirectory(dir=self.sdir.parent) as folder:
            common.write_json(Path(folder) / 'session.json',
                              dict(self.sup.meta, restore_from=self.sdir.name))
            with unittest.mock.patch.object(supervisor.Supervisor, 'prior_state',
                                            return_value=(self.sdir.name, self.sup.state)):
                resumed = supervisor.Supervisor(folder)
            with resumed.log:
                resumed.clean_draft(approved)
        self.assertFalse(draft.exists())
        self.assertEqual(approved.read_text(encoding='utf-8'), '# Approved plan\n')

    def read_output(self, chunks):
        """Run the output reader on chunks. Only its pipe gets them: a subprocess that a line
        starts also calls os.read."""
        self.sup.proc = FakeProc(rc=None)
        self.sup.proc.stdout.fileno.return_value = pipe = -7
        left, read = iter(chunks), os.read
        with unittest.mock.patch.object(
                os, 'read', side_effect=lambda fd, n: next(left) if fd == pipe else read(fd, n)):
            self.sup.reader()

    def test_lines_split_across_reads_are_scanned_whole(self):
        self.sup.state['skip_external'] = True
        chunks = [b'--- codex it', b'eration 1 ---\nagrouter: selection: {"cli":"codex",',
                  b'"model":"gpt-6.1-sol","effort":"high"}\n', b'tail without newline', b'']
        with unittest.mock.patch.object(self.sup, 'break_external_review') as brk:
            self.read_output(chunks)
        self.assertEqual(self.sup.state['phase'], 'external review')
        brk.assert_called_once()
        self.assertEqual(self.sup.state['model'],
                         {'cli': 'codex', 'model': 'gpt-6.1-sol', 'effort': 'high'})

    def test_a_byte_that_is_not_utf_8_does_not_stop_the_reader(self):
        # a bad byte, then a character cut by a read, then a character cut by the end
        self.read_output([b'bad \xff byte\n', b'caf\xc3',
                          b'\xa9\n--- codex iteration 1 ---\n', b'cut \xc3', b''])
        self.assertEqual(self.sup.state['phase'], 'external review')
        self.assertEqual(self.sup.buf, 'bad \ufffd byte\ncaf\u00e9\n'
                                       '--- codex iteration 1 ---\ncut \ufffd')
        self.assertEqual((self.sdir / 'output.log').read_text(encoding='utf-8'), self.sup.buf)

    def test_wake_helpers_are_patched_in_the_attention_mixin(self):
        # each mixin imports its helpers by name: a test patches the mixin module that calls them
        self.sup.state['waiting'] = {'id': 1, 'kind': 'text', 'prompt': 'Enter your answer'}
        self.sup.unwatched_since = common.now() - 3600
        attention = supervisor.attention
        with unittest.mock.patch.object(attention, 'wake_mode', return_value='type'), \
                unittest.mock.patch.object(wake, 'notify') as notify, \
                unittest.mock.patch.object(attention, 'watch_status',
                                           return_value={'watched': False, 'reported': False}):
            self.sup.check_wake()
        notify.assert_called_once()
        event = self.sup.state['events'][-1]
        self.assertEqual((event['kind'], event['how'], event['why']),
                         ('wake', 'notification', 'a question is waiting'))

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

    def test_agrouter_log_is_the_model_source_for_every_step(self):
        sup, repo = self.run_supervisor('claude_command = agrouter\n')
        log = repo / '.agrouter/logs/agrouter.log'
        log.parent.mkdir(parents=True)
        log.write_text('')
        sup.scan_line('--- claude review 0: all findings ---')
        with open(log, 'a') as fh:  # the log and the output disagree: the log wins
            fh.write('2026-11-22T08:00:00Z pid=1 agrouter: selection: {"cli":"claude",'
                     '"model":"claude-opus-5-5","effort":"xhigh"}\n'
                     '2026-11-22T08:00:01Z pid=2 agrouter: selection: {"cli":"codex",'
                     '"model":"gpt-6.2-sol","effort":"high"}\n'
                     '2026-11-22T08:00:02Z pid=3 agrouter: selection: {"cli":"claude",')  # half
        sup.scan_line('agrouter: selection: {"cli":"claude","model":"claude-sonnet-5-5","effort":"high"}')
        phase = [e for e in sup.state['events'] if e['kind'] == 'phase-start'][0]
        self.assertEqual((phase['model'], phase['via']),
                         ({'cli': 'claude', 'model': 'claude-opus-5-5', 'effort': 'xhigh'},
                          'agrouter log'))
        # without a log the output line is used
        sup.router_mark = None
        sup.scan_line('--- claude review 1: critical/major ---')
        sup.router_mark = None
        sup.scan_line('agrouter: selection: {"cli":"claude","model":"claude-sonnet-5-5","effort":"high"}')
        phase = [e for e in sup.state['events'] if e['kind'] == 'phase-start'][1]
        self.assertEqual(phase['model']['model'], 'claude-sonnet-5-5')
        self.assertNotIn('via', phase)

    def test_pinned_codex_review_and_unrouted_claude_say_so(self):
        sup, _ = self.run_supervisor('claude_command = claude\ncodex_command = codex\n'
                                     'codex_model = gpt-6.2-sol\n')
        setup = sup.setup
        self.assertEqual(setup['routed'], {'claude': False, 'codex': False})
        self.assertEqual(events.model_how({'cli': 'codex', 'model': 'gpt-6.2-sol', 'effort': 'high'},
                                             setup, 'external review', 'codex iteration 1'),
                         'model set by codex_model = gpt-6.2-sol in .ralphex/config, '
                         'effort codex default (not routed)')
        self.assertEqual(events.model_how(None, setup, 'code review', 'claude review 0'),
                         'claude default (not routed)')
        fallback = {'cli': 'claude', 'model': 'claude-opus-5-5',
                    'fallback': {'fields': ['model', 'effort']}}
        routed = dict(setup, routed={'claude': True, 'codex': True})
        self.assertEqual(events.model_how(fallback, routed, 'implementing tasks', 'task iteration 1'),
                         'claude default (router fallback)')

    def test_the_source_agrouter_reports_beats_the_config(self):
        # agrouter v1.0.0 names the source of every field, so the config is no longer guessed from
        sup, _ = self.run_supervisor('claude_command = agrouter\nreview_model = :high\n',
                                     ['--task-model=opus:xhigh'])
        of_kind = lambda kind: [e for e in sup.state['events'] if e['kind'] == kind]
        sel = lambda model, effort, ms, es: 'agrouter: selection: ' + json.dumps({
            'cli': 'claude', 'model': model, 'effort': effort, 'effective': {
                'model': {'value': model, 'source': ms}, 'effort': {'value': effort, 'source': es}}})
        sup.scan_line('--- task iteration 1 ---')
        sup.scan_line(sel('claude-opus-5-5', 'xhigh', 'native', 'native'))
        sup.scan_line('--- claude review 0: all findings ---')
        sup.scan_line(sel('claude-sonnet-5-5', 'high', 'router', 'native'))
        # a wrapper passed a native model the config does not know about
        sup.scan_line('--- claude review 1: critical/major ---')
        sup.scan_line(sel('claude-sonnet-5-5', 'medium', 'native', 'router'))
        task, phases = of_kind('task-start')[0], of_kind('phase-start')
        self.assertEqual(task['how'], 'set by --task-model=opus:xhigh on the run')
        self.assertEqual(task['model']['sources'], {'model': 'native', 'effort': 'native'})
        self.assertEqual([p['how'] for p in phases], [
            'model chosen by agrouter, effort set by review_model = :high in .ralphex/config',
            # review_model pins only the effort; agrouter says the router chose it here
            'model set by a runner argument, effort chosen by agrouter'])
        left = {'cli': 'claude', 'model': 'claude-opus-5-5', 'effort': None,
                'sources': {'model': 'router', 'effort': 'child_default_unknown'},
                'defaults': {'effort': {'value': None, 'source': 'child_default_unknown'}}}
        self.assertEqual(events.model_how(left, sup.setup, 'implementing tasks', 'task 1'),
                         'model chosen by agrouter, effort claude default (agrouter left it to claude)')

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

    def test_a_plan_mode_no_that_cannot_be_sent_is_not_logged(self):
        self.sup.proc = FakeProc(rc=None)
        self.sup.proc.stdin.write.side_effect = BrokenPipeError('the runner is gone')
        self.sup.handle_prompt({'kind': 'yesno', 'free_text': False,
                                'question': 'Continue with plan implementation?'})
        self.assertEqual(common.read_jsonl(self.sdir / 'decisions.jsonl'), [])
        self.assertNotIn('auto-answer', [e['kind'] for e in self.sup.state.get('events', [])])
        self.assertIsNone(self.sup.state.get('waiting'))

    def answered_by(self, printed, at_flush=None):
        """A live runner that prints this text as soon as it gets an answer, before the write of
        the answer returns. It prints the next text of the list for each answer."""
        self.sup.proc, printed = FakeProc(rc=None), iter(printed)

        def flush():
            self.assertTrue(self.sup.lock.acquire(timeout=10), 'the reader waits for the write')
            self.sup.buf += next(printed)
            self.sup.lock.release()
            if at_flush:
                at_flush()
        self.sup.proc.stdin.flush.side_effect = flush

    def ask(self):
        """The prompt that the next poll finds, asked."""
        prompt = self.sup.detect_prompt()
        if prompt:
            self.sup.handle_prompt(dict(prompt))
        return prompt

    def reply(self, send):
        self.assertTrue(self.sup.deliver(self.sup.state['waiting'], send, send.strip(), 'user'))

    def test_a_prompt_that_comes_during_the_write_of_an_answer_is_asked(self):
        menu = 'Pick {}\n  1) A\n  2) B\nEnter number (1-2): '.format
        self.sup.buf = menu('one')
        self.answered_by(['\n' + menu('two'), '\nworking\n'])
        self.assertEqual(self.ask()['question'], 'Pick one')
        self.reply('1\n')
        self.assertEqual(self.ask()['question'], 'Pick two')
        self.assertEqual(self.sup.state['waiting']['question'], 'Pick two')
        self.reply('1\n')
        self.assertIsNone(self.ask())

    def test_a_question_that_comes_during_the_write_of_an_answer_keeps_its_options(self):
        clock = [1000]

        def question(text):
            (self.sdir / 'fzf-options.txt').write_text('A\nB\n', encoding='utf-8')
            (self.sdir / 'fzf-question.txt').write_text(text, encoding='utf-8')
            os.utime(self.sdir / 'fzf-question.txt', (clock[0], clock[0]))

        def next_question():  # it is written, then time passes before the write returns
            question('Pick two: ')
            clock[0] += 5
        question('Pick one: ')
        clock[0] += 5
        self.sup.buf = 'Enter your answer: '
        self.answered_by(['ok\nEnter your answer: '], next_question)
        with unittest.mock.patch.object(supervisor.prompts, 'now', lambda: clock[0]):
            self.assertEqual(self.ask()['question'], 'Pick one')
            self.reply('A\n')
            prompt = self.ask()
        self.assertEqual((prompt['kind'], prompt.get('question'), prompt.get('options')),
                         ('question', 'Pick two', ['A', 'B']))

    def test_an_answer_that_cannot_be_sent_leaves_its_prompt_open(self):
        self.sup.buf = 'Pick\n  1) A\n  2) B\nEnter number (1-2): '
        prompt = self.ask()
        waiting = dict(self.sup.state['waiting'])
        self.sup.proc = FakeProc(rc=None)
        self.sup.proc.stdin.flush.side_effect = BrokenPipeError('the runner is gone')
        self.assertFalse(self.sup.deliver(waiting, '1\n', 'A', 'user'))
        self.assertEqual((self.ask(), self.sup.state['waiting']), (prompt, waiting))
        self.assertNotIn('answered_at', self.sup.state)

    def test_the_prompt_for_the_second_line_of_an_answer_is_not_asked(self):
        second = '\nEnter revision feedback: '
        self.sup.buf = DRAFT_MENU
        self.answered_by([second] * 3)
        for _ in range(2):  # a second revision too: each one prints this prompt again
            self.assertEqual(self.ask()['kind'], 'draft')
            self.reply('2\nuse Redis\n')
            for _ in range(2):
                self.assertIsNone(self.ask())
            self.sup.buf += 'revising\n'
            self.assertIsNone(self.ask())
            self.sup.buf += DRAFT_MENU
        # an answer with one line: the runner waits for the feedback
        self.assertEqual(self.ask()['kind'], 'draft')
        self.reply('2\n')
        self.assertEqual(self.ask(), {'kind': 'text', 'prompt': 'revision feedback'})

    def test_the_next_prompt_after_an_own_answer_is_asked(self):
        # the second line of an own answer and the next question have the same prompt text
        text = 'Enter your answer: '
        self.sup.buf = f'Pick\n  1) A\n  2) {common.OTHER}\nEnter number (1-2): '
        self.answered_by([text])
        self.assertEqual(self.ask()['kind'], 'choice')
        self.reply('2\nuse Redis\n')
        self.assertIsNone(self.ask())
        self.sup.buf += 'next\n' + text
        self.assertEqual(self.ask(), {'kind': 'text', 'prompt': 'Enter your answer'})

    def test_the_second_line_does_not_count_for_a_new_runner(self):
        self.sup.buf = DRAFT_MENU
        self.answered_by(['\nEnter revision feedback: '])
        self.ask()
        self.reply('2\nuse Redis\n')
        self.sup.spawn = lambda: setattr(self.sup, 'proc', FakeProc(rc=1))
        self.sup.attempt()
        self.sup.buf = 'Enter revision feedback: '
        self.assertEqual(self.ask(), {'kind': 'text', 'prompt': 'revision feedback'})

    def test_a_restart_drops_the_open_prompt_and_its_recommendation(self):
        choice = {'kind': 'choice', 'question': 'Pick', 'options': ['A', 'B'], 'free_text': False}
        self.sup.handle_prompt(dict(choice))
        old = self.sup.state['waiting']
        common.write_json(self.sdir / 'recommend.json', {
            'prompt_id': old['id'], 'send': '1\n', 'summary': 'A', 'reason': 'old'})
        self.sup.spawn = lambda: setattr(self.sup, 'proc', FakeProc(rc=1))
        self.sup.attempt()
        self.assertIsNone(self.sup.state['waiting'])
        self.assertIn('prompt-dropped', [e['kind'] for e in self.sup.state['events']])
        # the restarted runner asks the same question: it is a new prompt, open for answers
        self.sup.handle_prompt(dict(choice))
        new = self.sup.state['waiting']
        self.assertEqual(self.sup.state['status'], 'waiting')
        self.assertGreater(new['id'], old['id'])
        # the old recommendation is not sent into the new process when the deadline passes
        new['deadline'] = common.now() - 1
        self.sup.proc = FakeProc(rc=None)
        self.sup.check_deadline()
        answered = [e for e in self.sup.state['events'] if e['kind'] == 'auto-answered']
        self.assertEqual(len(answered), 1)
        self.assertNotIn('recommended option', answered[0]['reason'])  # the safe default, not 'old'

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

    def test_the_end_lines_of_a_design_session_give_their_events(self):
        sup = self.design_sup('design-review')
        self.scan(sup, 'design review completed in 1m5s')
        self.assertEqual([e['elapsed'] for e in self.of_kind(sup, 'design-review-done')], ['1m5s'])
        sup = self.design_sup()
        self.scan(sup, 'design creation completed in 2m3s, created docs/designs/20261210-cache.md')
        self.assertEqual([(e['path'], e['elapsed']) for e in self.of_kind(sup, 'design-written')],
                         [('docs/designs/20261210-cache.md', '2m3s')])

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

    def test_the_shared_review_lines_give_the_noun_of_the_session(self):
        shared = ['warning: repo state unavailable, read-only guard checks the epic file only: x',
                  'warning: findings of this review round are discarded, design review ends',
                  'warning: no valid findings selection after 3 attempts, applying none',
                  'note: ralphex does not revert these changes; check them with git status']
        for sup, noun in ((self.design_sup(), 'design'), (self.sup, None)):
            with self.subTest(noun=noun):
                self.scan(sup, *shared)
                reviews = self.of_kind(sup, 'plan-review')
                self.assertEqual(len(reviews), len(shared))
                self.assertTrue(all(e['warning'] for e in reviews))
                self.assertEqual({e.get('noun') for e in reviews}, {noun})

    def test_the_epic_path_goes_to_epic_file_and_never_to_plan_file(self):
        sup = self.design_sup()
        epic = Path(self.tmp.name) / 'docs' / 'designs' / '20261210-cache.md'
        # writeEpic prints the absolute path before the design review: it becomes relative
        self.scan(sup, f'[26-12-10 10:00:00] design epic written: {epic}')
        self.assertEqual(sup.state['epic_file'], 'docs/designs/20261210-cache.md')
        self.assertEqual(common.read_json(sup.sdir / 'state.json')['epic_file'],
                         'docs/designs/20261210-cache.md')
        self.assertEqual(self.of_kind(sup, 'design-written'), [])  # the result line posts it
        # the result line confirms the path, and wins when the two differ
        self.scan(sup, '', 'design creation completed in 2m3s, created docs/designs/20261210-b.md')
        self.assertEqual(sup.state['epic_file'], 'docs/designs/20261210-b.md')
        self.assertEqual(len(self.of_kind(sup, 'design-written')), 1)
        self.assertNotIn('plan_file', sup.state)
        self.assertNotIn('plan_file', common.read_json(sup.sdir / 'state.json'))
        # a relative path, and a path outside the repository, stay as they are
        self.scan(sup, 'design epic written: docs/designs/c.md')
        self.assertEqual(sup.state['epic_file'], 'docs/designs/c.md')
        outside = Path(self.tmp.name).parent / 'elsewhere' / 'd.md'
        self.scan(sup, f'design epic written: {outside}')
        self.assertEqual(sup.state['epic_file'], str(outside))
        # a resumed session whose epic is written prints its path in another line
        self.scan(sup, f'[26-12-10 10:05:00] epic already written by the previous run: {epic}')
        self.assertEqual(sup.state['epic_file'], 'docs/designs/20261210-cache.md')

    def test_a_plan_session_ignores_the_design_lines(self):
        self.scan(self.sup, 'design revised', 'design review skipped',
                  'design review found no issues', 'no findings selected, epic left unchanged',
                  'warning: design revision ended without PLAN_READY, design review ends',
                  'warning: design review changed the epic file, restored it from the saved copy',
                  'warning: the epic format check failed',
                  'design epic written: docs/designs/x.md', 'design review completed in 3s',
                  'design draft still has check problems:', '- Story 1 has no Done when',
                  'design draft ready for review')
        state = self.sup.state
        self.assertEqual(self.of_kind(self.sup, 'plan-review'), [])
        self.assertEqual(self.of_kind(self.sup, 'design-review-done'), [])
        self.assertNotIn('review_revised', state)
        for key in ('epic_file', 'draft_problems', 'plan_file'):
            self.assertNotIn(key, state)
        self.assertFalse((self.sdir / 'draft-problems.md').exists())
        # its own lines still count
        self.scan(self.sup, 'plan revised')
        self.assertEqual((state['review_revised'], self.of_kind(self.sup, 'plan-review')[0]['text']),
                         (1, 'plan revised'))
        self.assertNotIn('noun', self.of_kind(self.sup, 'plan-review')[0])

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

    def test_the_design_draft_waits_until_its_problem_lines_are_scanned(self):
        sup = self.design_sup()
        head = ('design draft still has check problems:\n- Story 2 names no files\n'
                'design draft ready for review\n')
        # the reader adds the output to buf before it scans the lines
        sup.buf = head + DESIGN_DRAFT_MENU
        self.assertIsNone(sup.detect_prompt())
        for line in head.splitlines():
            sup.read_line(line)
        self.assertIsNone(sup.detect_prompt())  # the draft and its menu are not scanned yet
        for line in DESIGN_DRAFT_MENU.splitlines()[:-1]:
            sup.read_line(line)
        prompt = sup.detect_prompt()
        self.assertEqual((prompt['kind'], prompt['problems_file']),
                         ('draft', str(sup.sdir / 'draft-problems.md')))
        sup.handle_prompt(dict(prompt))
        self.assertEqual(sup.state['waiting']['problems_file'], prompt['problems_file'])
        sup.handle_prompt(dict(sup.detect_prompt()))  # the next poll: the same prompt
        self.assertEqual(len(self.of_kind(sup, 'waiting')), 1)
        # a restart starts the count again with the new output
        sup.spawn = lambda: setattr(sup, 'proc', FakeProc(rc=1))
        old_attempt = sup.state['attempt']
        sup.attempt()
        self.assertEqual(sup.scanned_lines, 0)
        # a late line of the old reader does not count for the new attempt
        sup.read_line('a late line of the old runner', old_attempt)
        self.assertEqual(sup.scanned_lines, 0)
        sup.read_line('a line of the new runner', sup.state['attempt'])
        self.assertEqual(sup.scanned_lines, 1)
        # a late text of the old reader goes to the log, never to the buf of the new attempt
        sup.buf, sup.scanned_lines = '', 0
        sup.take_output('a late text of the old runner\n', old_attempt)
        self.assertEqual(sup.buf, '')
        sup.take_output('new\n', sup.state['attempt'])
        self.assertEqual(sup.buf, 'new\n')
        sup.scanned_lines = 0
        # a clean design draft has no problems file; a plan draft has no such field
        sup.buf = 'design draft ready for review\n' + DESIGN_DRAFT_MENU
        for line in sup.buf.splitlines()[:-1]:
            sup.read_line(line)
        self.assertIsNone(sup.detect_prompt()['problems_file'])
        self.sup.buf = DRAFT_MENU
        self.assertNotIn('problems_file', self.sup.detect_prompt())

    def asked_draft(self, sup):
        """The design draft prompt of sup, asked: its output lines are scanned first."""
        sup.buf = 'design draft ready for review\n' + DESIGN_DRAFT_MENU
        for line in sup.buf.splitlines()[:-1]:
            sup.read_line(line)
        prompt = sup.detect_prompt()
        sup.handle_prompt(dict(prompt))
        return prompt, sup.state['waiting']

    def test_a_design_draft_gives_the_draft_files_and_the_design_time(self):
        prompt, waiting = self.asked_draft(self.design_sup())
        self.assertEqual(prompt['actions'], ['accept', 'revise', 'edited', 'reject'])
        draft, edited = Path(prompt['draft_file']), Path(prompt['edited_file'])
        self.assertEqual(draft.name, 'draft.md')
        self.assertIn('# Epic: cache\n### Story 1: add', draft.read_text(encoding='utf-8'))
        self.assertEqual(edited.read_text(encoding='utf-8'), draft.read_text(encoding='utf-8'))
        self.assertEqual(waiting['policy_key'], 'design')
        self.assertEqual(round(waiting['deadline'] - waiting['asked_at']), 3600)
        self.assertEqual(round(waiting['deadline'] - waiting['remind_at']), 900)
        # the later of the two titles wins: a plan draft printed before the design draft
        sup = self.design_sup('design-review')
        self.assertIn('# Epic: cache', sup.extract_draft(DRAFT_MENU + DESIGN_DRAFT_MENU)
                      .read_text(encoding='utf-8'))
        self.assertIn('# Plan: cache', sup.extract_draft(DESIGN_DRAFT_MENU + DRAFT_MENU)
                      .read_text(encoding='utf-8'))
        # a plan draft still has the draft time
        self.sup.buf = DRAFT_MENU
        self.sup.handle_prompt(dict(self.sup.detect_prompt()))
        self.assertEqual(self.sup.state['waiting']['policy_key'], 'draft')

    def test_a_design_time_override_applies_and_a_flow_keeps_its_safety_deadline(self):
        with unittest.mock.patch.object(timing, 'autopilot_config', side_effect=lambda section: {
                'design': '2h', 'design.remind': '30m'} if section == 'timeouts' else {}):
            sup = self.design_sup()
        _, waiting = self.asked_draft(sup)
        self.assertEqual((round(waiting['deadline'] - waiting['asked_at']),
                          round(waiting['deadline'] - waiting['remind_at'])), (7200, 1800))
        # a flow relays the draft with --decision design; its deadline is the safety one
        sup = self.design_sup('design-review')
        sup.meta['queue_prompts'] = True
        _, waiting = self.asked_draft(sup)
        runtime = timing.load_policy()['runtime']['timeout']
        self.assertEqual(waiting['policy_key'], 'design')
        self.assertEqual(round(waiting['deadline'] - waiting['asked_at']),
                         supervisor.prompts.SAFETY_FACTOR * runtime)
        self.assertIsNone(waiting['remind_at'])

    @staticmethod
    def review_ask(question, options=(patterns.REVIEW_EXTERNAL, patterns.REVIEW_SAME,
                                      patterns.REVIEW_SKIP)):
        return {'kind': 'question', 'question': question, 'options': list(options),
                'free_text': True}

    def test_the_design_review_questions_get_their_defaults(self):
        sup = self.design_sup()
        self.scan(sup, 'design epic written: docs/designs/e.md')
        pick = sup.review_prompt(self.review_ask(patterns.DESIGN_REVIEW_PICK_Q))
        self.assertEqual((pick['step'], pick['round'], pick['noun'], pick['epic_file']),
                         ('pick', 1, 'design', 'docs/designs/e.md'))
        self.assertNotIn('plan_file', pick)
        self.assertEqual(pick['default']['answer'], patterns.REVIEW_EXTERNAL)
        self.assertIn('reviews designs here', pick['default']['reason'])
        # no external reviewer offered: the same agent
        pick = sup.review_prompt(self.review_ask(
            patterns.DESIGN_REVIEW_PICK_Q, (patterns.REVIEW_SAME, patterns.REVIEW_SKIP)))
        self.assertEqual(pick['default']['answer'], patterns.REVIEW_SAME)
        # the findings: the critical and major ones
        sup.state['review_findings'] = [
            {'n': 1, 'severity': 'CRITICAL', 'text': 'a'}, {'n': 2, 'severity': 'MINOR', 'text': 'b'},
            {'n': 3, 'severity': 'MAJOR', 'text': 'c'}]
        apply = sup.review_prompt(self.review_ask(patterns.REVIEW_APPLY_Q, ('All findings', 'None')))
        self.assertEqual((apply['step'], apply['noun'], apply['epic_file'], apply['default']),
                         ('apply', 'design', 'docs/designs/e.md',
                          {'answer': '1,3', 'reason': 'applies the critical and major findings'}))
        sup.state['review_findings'] = [{'n': 1, 'severity': 'MINOR', 'text': 'b'}]
        apply = sup.review_prompt(self.review_ask(patterns.REVIEW_APPLY_Q, ('All findings', 'None')))
        self.assertEqual(apply['default'], {'answer': 'None', 'reason': 'only minor findings'})
        notes = [d['text'] for d in common.read_jsonl(sup.sdir / 'decisions.jsonl')]
        self.assertIn('Design review round 2 (reviewer): 3 findings (1 critical, 1 major, 1 minor)',
                      notes)
        # after a round that revised the epic: skip
        self.scan(sup, 'design revised')
        pick = sup.review_prompt(self.review_ask(patterns.DESIGN_REVIEW_PICK_Q))
        self.assertEqual((pick['round'], pick['default']),
                         (3, {'answer': patterns.REVIEW_SKIP,
                              'reason': 'one review round already revised the design'}))
        # each session answers only its own pick question; the prompt gets the review keys
        self.assertIsNone(sup.review_prompt(self.review_ask(patterns.REVIEW_PICK_Q)))
        self.assertIsNone(self.sup.review_prompt(self.review_ask(patterns.DESIGN_REVIEW_PICK_Q)))
        self.assertIn('reviews plans here', self.sup.review_prompt(
            self.review_ask(patterns.REVIEW_PICK_Q))['default']['reason'])
        sup.handle_prompt(self.review_ask(patterns.DESIGN_REVIEW_PICK_Q))
        self.assertEqual(sup.state['waiting']['policy_key'], 'review_pick')

    def test_the_review_of_a_design_session_names_the_epic_and_never_a_plan(self):
        repo = Path(self.tmp.name)
        designs, plans = repo / 'docs/designs', repo / 'docs/plans'
        sup = self.design_sup()
        self.assertIsNone(sup.review_plan_file())  # no designs folder: never the plans folder
        for folder, name, age in ((designs, 'old.md', 60), (designs, 'epic.md', 30),
                                  (plans, 'newer.md', 0)):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text('# x\n', encoding='utf-8')
            os.utime(folder / name, (time.time() - age, time.time() - age))
        # a --design session: no epic_file yet, the newest epic of the designs folder
        self.assertEqual(sup.review_plan_file(), 'docs/designs/epic.md')
        # design epic written: <path> sets it before the review question (an absolute path)
        self.scan(sup, f"design epic written: {designs / 'old.md'}")
        ask = sup.review_prompt(self.review_ask(patterns.DESIGN_REVIEW_PICK_Q))
        self.assertEqual(ask['epic_file'], 'docs/designs/old.md')
        # a plan session keeps the plans folder
        self.assertEqual(self.sup.review_plan_file(), 'docs/plans/newer.md')

    def test_the_start_question_of_a_design_session_is_answered_stop_here(self):
        start = ['Start now', patterns.STOP_HERE]
        for mode, kind, sent in (('design', 'question', b'Stop here\n'),
                                 ('design-review', 'choice', b'2\n')):
            with self.subTest(mode=mode, kind=kind):
                sup = self.design_sup(mode)
                sup.proc = FakeProc(rc=None)
                sup.handle_prompt({'kind': kind, 'question': patterns.START_STORY_Q,
                                   'options': list(start), 'free_text': kind == 'question'})
                sup.proc.stdin.write.assert_called_once_with(sent)
                self.assertIsNone(sup.state.get('waiting'))
                logged = [d for d in common.read_jsonl(sup.sdir / 'decisions.jsonl')
                          if d['kind'] == 'answer']
                self.assertEqual([(d['by'], d['prompt'], d['answer'], d['reason']) for d in logged],
                                 [('autopilot', kind, 'Stop here',
                                   'the driver starts the stories itself')])
                self.assertEqual([(e['question'], e['answer'])
                                  for e in self.of_kind(sup, 'auto-answer')],
                                 [(patterns.START_STORY_Q, 'Stop here')])
        # a start question without the Stop here option goes to the user
        sup = self.design_sup(name='other')
        sup.proc = FakeProc(rc=None)
        sup.handle_prompt({'kind': 'choice', 'question': patterns.START_STORY_Q,
                           'options': ['Start now', 'Stop'], 'free_text': False})
        sup.proc.stdin.write.assert_not_called()
        self.assertEqual(sup.state['waiting']['question'], patterns.START_STORY_Q)
        # the numbered menu, read from the output
        sup = self.design_sup(name='menu')
        sup.proc = FakeProc(rc=None)
        sup.buf = 'Start the first story now?\n  1) Start now\n  2) Stop here\nEnter number (1-2): '
        sup.handle_prompt(dict(sup.detect_prompt()))
        sup.proc.stdin.write.assert_called_once_with(b'2\n')
        # a plan session never answers it itself: the user gets the question
        self.sup.proc = FakeProc(rc=None)
        self.sup.handle_prompt({'kind': 'choice', 'question': patterns.START_STORY_Q,
                                'options': list(start), 'free_text': False})
        self.sup.proc.stdin.write.assert_not_called()
        self.assertEqual(self.sup.state['waiting']['question'], patterns.START_STORY_Q)
        # the plan mode answer stays
        self.sup.state['waiting'] = None
        self.sup.handle_prompt({'kind': 'yesno', 'question': 'Continue with plan implementation?'})
        self.sup.proc.stdin.write.assert_called_once_with(b'n\n')

    def test_the_design_lines_reach_the_chat(self):
        sup = self.design_sup('design-review')
        self.scan(sup, 'design revised',
                  'warning: design review changed the epic file, restored it from the saved copy',
                  'design review completed in 1m5s')
        self.assertEqual([events.event_line(e) for e in sup.state['events']
                          if e['kind'] in ('plan-review', 'design-review-done')], [
            '• Design review: Design revised.',
            '⚠ Design review: Design review changed the epic file, restored it from the saved '
            'copy.',
            '✓ Design review completed in 1m5s.'])
        self.scan(self.sup, 'plan revised')  # a plan review keeps its label
        self.assertEqual([events.event_line(e) for e in self.of_kind(self.sup, 'plan-review')],
                         ['• Plan review: Plan revised.'])
        sup = self.design_sup(name='written')
        self.scan(sup, 'design creation completed in 2m3s, created docs/designs/20261210-cache.md')
        written = self.of_kind(sup, 'design-written')[0]
        self.assertEqual(events.event_line(written),
                         '✓ Design written: docs/designs/20261210-cache.md.')
        # the end lines and a warning are important; a design review line is routine
        self.assertFalse(grouped.routine(written))
        self.assertFalse(grouped.routine({'kind': 'design-review-done', 'elapsed': '1m5s'}))
        self.assertFalse(grouped.routine({'kind': 'plan-review', 'noun': 'design',
                                          'text': 'x', 'warning': True}))
        self.assertTrue(grouped.routine({'kind': 'plan-review', 'noun': 'design', 'text': 'x'}))

    def test_the_phase_line_of_a_design_session_names_the_design(self):
        sel = 'agrouter: selection: {"cli":"claude","model":"claude-opus-5-5","effort":"high"}'
        sup = self.design_sup()
        self.scan(sup, '--- plan iteration 1 ---', sel, '--- plan review round 1 ---', sel)
        self.scan(self.sup, '--- plan iteration 1 ---', sel)

        def heads(s):
            return [events.event_line(e).split(' · ')[0] for e in self.of_kind(s, 'phase-start')]

        # the runner prints the plan headers in a design session (pkg/status/section.go)
        self.assertEqual(heads(sup), ['▶ Designing: plan iteration 1',
                                      '▶ Design review: plan review round 1'])
        # the phase itself stays: the model chain (design_model) reads it
        self.assertEqual([e['phase'] for e in self.of_kind(sup, 'phase-start')],
                         ['planning', 'plan review'])
        self.assertEqual(heads(self.sup), ['▶ Planning: plan iteration 1'])

    def next_of(self, sup, worker=None, **extra):
        """The `AP next` text of sup's saved state."""
        sup.save()
        out = dict(watch.report(sup.sdir, sup.state, 0), **extra)
        return watch.next_text(out, sup.sdir, worker)

    def test_next_shows_a_design_draft_with_its_format_problems_and_the_relay(self):
        sup = self.design_sup()
        sup.meta['queue_prompts'] = True
        sup.buf = ('design draft still has check problems:\n- Story 2 names no files\n'
                   'design draft ready for review\n' + DESIGN_DRAFT_MENU)
        for line in sup.buf.splitlines()[:-1]:
            sup.read_line(line)
        sup.handle_prompt(dict(sup.detect_prompt()))
        problems = sup.sdir / 'draft-problems.md'
        text = self.next_of(sup, 'design-1', flow='flow-x')
        self.assertIn(f"draft: {sup.state['waiting']['edited_file']}", text)
        self.assertIn(f'format problems: {problems}', text)
        relay = [x for x in text.splitlines() if x.startswith('relay: ')]
        self.assertEqual(relay, [
            f'relay: AP question add --flow flow-x --from design-1 --session {sup.sdir.name} '
            f"--prompt {sup.state['waiting']['id']} --question \"...\" --recommend N "
            f'--reason "..." --decision design --details-file "{problems}"'])
        # a clean design draft: no problems line and no details file
        sup = self.design_sup(name='clean')
        sup.meta['queue_prompts'] = True
        self.asked_draft(sup)
        text = self.next_of(sup, 'design-1', flow='flow-x')
        self.assertNotIn('format problems:', text)
        self.assertNotIn('--details-file', text)
        self.assertIn('--decision design', text)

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

    def test_the_done_event_and_the_next_text_carry_the_epic_file(self):
        sup = self.design_sup()
        self.scan(sup, 'design epic written: docs/designs/e.md')
        quiet = {name: (lambda *a, **k: None) for name in ('start_watch', 'report_restored')}
        ready = {name: (lambda *a, **k: True) for name in (
            'wait_restored_limit', 'wait_restored_login', 'wait_restored_network')}
        with unittest.mock.patch.multiple(sup, attempt=lambda: 0, check_loss=lambda **k: False,
                                          **quiet, **ready):
            sup.run()
        done = self.of_kind(sup, 'done')
        self.assertEqual([(e['epic_file'], e['plan_file']) for e in done],
                         [('docs/designs/e.md', None)])
        text = self.next_of(sup)
        self.assertIn('DONE · epic file: docs/designs/e.md', text.splitlines())
        self.assertEqual(watch.report(sup.sdir, sup.state, 0)['epic_file'], 'docs/designs/e.md')
        # a plan session keeps its line
        self.sup.state.update(status='done', plan_file='docs/plans/p.md')
        self.assertIn('DONE · plan file: docs/plans/p.md', self.next_of(self.sup).splitlines())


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

    def test_first_start_uses_the_runner_worktree(self):
        cwd, argv = self.supervisor('--worktree').launch()
        self.assertEqual((cwd, argv[-1]), (str(self.repo), '--worktree'))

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

    def test_configured_worktree_mode_refuses_to_restart(self):
        self.make_branch_with_progress()
        (self.repo / '.ralphex').mkdir(exist_ok=True)
        (self.repo / '.ralphex/config').write_text('use_worktree = true\n')
        with self.assertRaises(supervisor.ResumeBlocked):
            self.supervisor().launch()

    def test_every_true_value_of_ralphex_turns_the_worktree_mode_on(self):
        self.make_branch_with_progress()
        (self.repo / '.ralphex').mkdir(exist_ok=True)
        config = self.repo / '.ralphex/config'
        for value, mode in (('1', 'config'), ('"Yes"', 'config'), ('On', 'config'), ('0', None)):
            with self.subTest(value=value):
                config.write_text(f'use_worktree = {value}\n')
                self.assertEqual(self.supervisor().worktree_mode(), mode)
        # a --worktree run, and a config of the branch worktree turns the key on
        config.unlink()
        glob = Path(os.environ['RALPHEX_CONFIG_DIR'])
        glob.mkdir()
        (glob / 'config').write_text('use_worktree = y\n')
        with self.assertRaises(supervisor.ResumeBlocked):
            self.supervisor('--worktree').launch()


class ExecutionChecks(unittest.TestCase):
    def capability(self, repo, cfg, router=''):
        rdir = Path(repo) / 'router'
        rdir.mkdir(exist_ok=True)
        (rdir / 'config').write_text(router)
        with unittest.mock.patch.dict(os.environ, {'AGROUTER_CONFIG_DIR': str(rdir),
                                                   'AUTOPILOT_CODEX_LOGIN_OK': '1',
                                                   **autopilot_ready.NO_SANDBOX_CHECK}), \
                unittest.mock.patch.object(capabilities, 'tool_info',
                                           return_value={'version': 'codex-cli 0.169.0'}), \
                unittest.mock.patch.object(capabilities, 'claude_status', return_value=(True, None)), \
                unittest.mock.patch.object(shutil, 'which',
                                           side_effect=lambda n: '/bin/codex' if n == 'codex' else None):
            return capabilities.review_capability(repo, cfg)['execution']

    def test_codex_executor_needs_a_runnable_command_and_a_writable_sandbox(self):
        with tempfile.TemporaryDirectory() as repo:
            base = {'executor': 'codex', 'plan_model': ':', 'task_model': ':', 'review_model': ':'}
            missing = self.capability(repo, dict(base, codex_command='.ralphex/scripts/missing.sh'))
            self.assertFalse(missing['usable'])
            self.assertIn('codex_command is missing', missing['reason'])
            readonly = self.capability(repo, dict(base, codex_sandbox='read-only'))
            self.assertFalse(readonly['usable'])
            self.assertIn('read-only', readonly['reason'])
            self.assertTrue(self.capability(repo, dict(base, codex_command='codex'))['usable'])

    def test_routing_switch_only_applies_to_routed_use(self):
        disabled = '[cli.codex]\nenabled = false\n'
        with tempfile.TemporaryDirectory() as repo:
            direct = {'executor': 'codex', 'codex_command': 'codex', 'task_model': 'gpt-6.1-sol:high'}
            self.assertTrue(self.capability(repo, direct, disabled)['usable'])
            wrapper = Path(repo) / '.ralphex/scripts/codex-agrouter.sh'
            wrapper.parent.mkdir(parents=True)
            wrapper.write_text('# autopilot-wrapper\nexec agrouter exec codex -- "$@"\n')
            wrapper.chmod(0o755)
            routed = dict(direct, codex_command='.ralphex/scripts/codex-agrouter.sh')
            blocked = self.capability(repo, routed, disabled)
            self.assertFalse(blocked['usable'])
            self.assertIn('disabled for routing', blocked['reason'])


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

    def test_wrapped_findings_are_joined_and_none_is_lost(self):
        sdir = self.root / 's'
        (sdir / 'inbox').mkdir(parents=True)
        common.write_json(sdir / 'session.json', {
            'kind': 'plan', 'target': 'x', 'repo': str(self.root), 'argv': ['ralphex'],
            'policy': timing.load_policy()})
        sup = supervisor.Supervisor(sdir)
        self.addCleanup(sup.log.close)
        for raw in ['plan review findings:',
                    '  1. MAJOR: Task 2 - the migration step runs before the',
                    'schema exists, so the seed fails on an empty database',
                    '  2. MINOR: Overview - wording',
                    'plan review skipped']:
            sup.scan_line(common.clean_line(raw), raw)
        self.assertEqual(sup.state['review_findings'], [
            {'n': 1, 'severity': 'MAJOR', 'text': 'Task 2 - the migration step runs before the '
             'schema exists, so the seed fails on an empty database'},
            {'n': 2, 'severity': 'MINOR', 'text': 'Overview - wording'}])
        self.assertEqual(sup.state['events'][-1]['kind'], 'plan-review')

    def test_hook_text_is_short_and_quiet_between_two_watches(self):
        self.assertEqual(watch.short_text('Implement step 3\n' + 'x' * 4000), 'Implement step 3')
        self.assertEqual(len(watch.short_text('y' * 500)), 80)
        sdir = self.root / 'state/sessions/20261119-000000-run-aaaa'
        sdir.mkdir(parents=True)
        common.write_json(sdir / 'session.json', {'kind': 'run', 'target': 'z' * 4000,
                                                  'owner': 'c1', 'repo': str(self.root)})
        common.write_json(sdir / 'state.json', {'status': 'running', 'pid': os.getpid(),
                                                'seq': 0, 'events': []})
        common.write_json(sdir / 'watcher.json', {'pid': None, 'ended': time.time()})
        with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.root / 'state')}):
            w = watch.watch_status(sdir)
            self.assertEqual((w['watched'], w['between_watches']), (False, True))
            self.assertLess(len(hooks.describe_run(w, 'c1')), 300)
            common.write_json(sdir / 'watcher.json', {'pid': None, 'ended': time.time() - 999})
            self.assertFalse(watch.watch_status(sdir)['between_watches'])

    def test_a_state_file_being_replaced_is_read_again(self):
        path = self.root / 'state.json'
        path.write_text('{"seq": 7')  # half written
        calls = []

        def later(*a):
            calls.append(1)
            path.write_text('{"seq": 7}')
        with unittest.mock.patch.object(readers, 'time', types.SimpleNamespace(sleep=later)):
            self.assertEqual(common.read_json(path, {}), {'seq': 7})
        self.assertEqual(len(calls), 1)
        self.assertEqual(common.read_json(self.root / 'missing.json', 'd'), 'd')

    def test_heartbeat_line_for_a_long_review(self):
        line = events.event_line({'kind': 'heartbeat', 'phase': 'code review',
                                     'section': 'claude review 0: all findings', 'minutes': 90,
                                     'output_min': 25, 'active_min': 0})
        self.assertEqual(line, '… Code review: claude review 0: all findings still running '
                               '(90 min) · last output 25 min ago · agent active now')
        self.assertNotIn('heartbeat', watch.WAIT_QUIET)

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


class RunNames(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / 'repo'
        self.repo.mkdir()
        git(self.repo, 'init', '-q', '-b', 'master')
        (self.repo / 'README.md').write_text('x')
        autopilot_ready.configs(self.repo)
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'init')
        self.plan = self.repo / 'docs/plans/20261119-user-service.md'
        self.plan.parent.mkdir(parents=True)
        self.plan.write_text('# Plan: Add the user service\n### Task 1: a\n- [ ] a\n')

    def config(self, **values):
        return unittest.mock.patch.object(timing, 'autopilot_config',
                                          side_effect=lambda section: values if section == 'worktree' else {})

    def test_default_names_follow_the_convention(self):
        with self.config():
            n = place.run_names(str(self.repo), self.plan)
            where = place.implementation_place(str(self.repo), {}, self.plan)
        self.assertEqual((n['branch'], n['type']), ('feature/user-service', 'feature'))
        self.assertEqual(Path(n['path']).name, 'Add-the-user-service')
        self.assertEqual(where['options'][0]['run_args'],
                         ['--new-worktree', '--branch', 'feature/user-service',
                          '--worktree-path', n['path']])
        self.assertNotIn('ticket', where['names'])

    def test_a_plan_that_names_a_fix_gets_the_fix_type(self):
        plan = self.repo / 'docs/plans/20261119-login-timeout.md'
        plan.write_text('# Plan: Fix the login timeout\n### Task 1: a\n- [ ] a\n')
        with self.config():
            self.assertEqual(place.run_names(str(self.repo), plan)['branch'],
                             'bugfix/login-timeout')
        self.assertEqual(place.change_type('prefix-cache', 'Add a prefix cache'), 'feature')

    def test_config_pattern_and_user_branch_win(self):
        with self.config(branch='feature/{slug}', path='{parent}/wt/{summary}'):
            n = place.run_names(str(self.repo), self.plan)
            asked = place.run_names(str(self.repo), self.plan, branch='my/own branch')
        self.assertEqual(n['branch'], 'feature/user-service')
        self.assertEqual(Path(n['path']).name, 'Add-the-user-service')
        self.assertEqual(asked['branch'], 'my/own-branch')

    def test_old_worktree_settings_are_not_read(self):
        with self.config(branch='feature/{ticket}/{slug}', path='{parent}/x/{branch}',
                         pr_title='[{branch}] {summary}'):
            n = place.run_names(str(self.repo), self.plan)
            title = place.pr_title(self.plan, n['branch'])
        self.assertEqual(n['branch'], 'feature/user-service')
        self.assertEqual(Path(n['path']).name, 'Add-the-user-service')
        self.assertEqual(title, 'Add the user service')

    def test_pr_title_follows_the_convention(self):
        with self.config():
            self.assertEqual(place.pr_title(self.plan, 'feature/user-service'),
                             'Add the user service')

    def test_a_plan_git_ignores_stops_the_run_with_a_clear_message(self):
        (self.repo / '.gitignore').write_text('docs/plans/\n')
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.repo)
        args = argparse.Namespace(plan='docs/plans/20261119-user-service.md',
                                  cli_args=[], force=False, max_restarts=1, flow='f',
                                  new_worktree=True, worktree_path=None, branch=None)
        state = {'AUTOPILOT_STATE_DIR': str(Path(self.tmp.name) / 'state'),
                 **autopilot_ready.isolated(self.tmp.name)}
        with unittest.mock.patch.dict(os.environ, state), \
                unittest.mock.patch.object(sessions, 'require_tools'), \
                unittest.mock.patch.object(sessions, 'start_session') as start, \
                unittest.mock.patch.object(runcmd, 'die', side_effect=SystemExit) as die:
            with self.assertRaises(SystemExit):
                runcmd.cmd_run(args)
        self.assertIn('remove its folder from .gitignore', die.call_args.args[0])
        start.assert_not_called()
        self.assertFalse((self.repo.parent / 'workspaces').exists())  # no worktree was made

    def test_an_orphan_of_a_stopped_new_worktree_run_is_an_error_not_a_traceback(self):
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.repo)
        args = argparse.Namespace(plan='docs/plans/20261119-user-service.md',
                                  cli_args=[], force=False, max_restarts=1, flow='f',
                                  new_worktree=True, worktree_path=None, branch=None)
        state = {'AUTOPILOT_STATE_DIR': str(Path(self.tmp.name) / 'state'),
                 **autopilot_ready.isolated(self.tmp.name)}
        orphan = runcmd.journal.OrphanRunning(
            'worktree-add (pid 1) of a stopped new-worktree still runs: wait until it ends, '
            'then run the same command again')
        with unittest.mock.patch.dict(os.environ, state), \
                unittest.mock.patch.object(sessions, 'require_tools'), \
                unittest.mock.patch.object(runcmd, 'move_to_worktree', side_effect=orphan), \
                unittest.mock.patch.object(runcmd, 'die', side_effect=SystemExit) as die:
            with self.assertRaises(SystemExit):
                runcmd.cmd_run(args)
        self.assertEqual(die.call_args.args[0], str(orphan))
