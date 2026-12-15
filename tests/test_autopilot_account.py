"""Stories 5 and 6: the account record, `AP account` and `AP quota-probe`.

Every test uses its own temporary folder. No test changes the live state of the flow runner
(`~/.local/state/autopilot`), and none calls a real model, a real `claude` or a real login.
"""
import contextlib
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import account, chataccount, cli, common, jobs, quota, sessions  # noqa: E402
import autopilot_ready  # noqa: E402
from test_autopilot import FAKE, python_tool  # noqa: E402
from test_autopilot_flows import FlowRepo  # noqa: E402

DEFAULT = 'default'
UNKNOWN = 'unknown'
SECRETS = {'CLAUDE_CODE_OAUTH_TOKEN': 'sk-ant-oat-SECRET-1', 'ANTHROPIC_API_KEY': 'sk-ant-api-SECRET-2',
           'AGROUTER_CLASSIFIER_API_KEY': 'agr-SECRET-3'}
UUID_A = '11111111-aaaa-4aaa-8aaa-111111111111'
UUID_B = '22222222-bbbb-4bbb-8bbb-222222222222'


def write_login(folder, uuid):
    """A fake `.claude.json` in `folder`, with the private values of a real one."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / '.claude.json').write_text(json.dumps({
        'numStartups': 3, 'primaryApiKey': 'sk-ant-SECRET-4',
        'oauthAccount': {'accountUuid': uuid, 'emailAddress': 'someone@example.com',
                         'organizationName': 'Example Org'}}), encoding='utf-8')


class TempHome(unittest.TestCase):
    """A fresh home folder in a temporary folder, so `~` never reads the real home."""

    def setUp(self):
        self.tmp_home = Path(tempfile.mkdtemp(prefix='ap-account-'))
        self.addCleanup(shutil.rmtree, self.tmp_home, ignore_errors=True)
        patch = unittest.mock.patch.dict(os.environ, {'HOME': str(self.tmp_home),
                                                      'USERPROFILE': str(self.tmp_home)})
        patch.start()
        self.addCleanup(patch.stop)
        for name in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME'):  # the account of the caller
            os.environ.pop(name, None)  # patch.dict restores them

    def profile_dir(self, name):
        return str(self.tmp_home / 'orca' / 'claude-profiles' / name / 'home')


class AccountCommand(TempHome):
    def run_main(self, *argv, **env):
        out = io.StringIO()
        with unittest.mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out):
            cli.main(['account', *argv])
        return out.getvalue()

    def test_no_secret_value_appears_in_the_output(self):
        text = self.run_main('--json', CLAUDE_CONFIG_DIR=self.profile_dir('p1'), **SECRETS)
        for name, value in SECRETS.items():
            self.assertNotIn(value, text, name)
            self.assertNotIn(name, text)


# the fields of the record of the profile `A` of the tests
def profile_record(home, name, codex=DEFAULT):
    path = str(home / 'orca' / 'claude-profiles' / name / 'home')
    return {'claude_config_dir': path, 'codex_home': codex, 'orca_profile': name,
            'account_id': UNKNOWN}


class SupervisorEnvironment(TempHome):
    """start_job passes the recorded account on purpose (no job starts: launch_job is patched)."""

    def setUp(self):
        super().setUp()
        self.tmp_state = Path(tempfile.mkdtemp(prefix='ap-account-job-'))
        self.addCleanup(shutil.rmtree, self.tmp_state, ignore_errors=True)
        self.sdir = self.tmp_state / 'sessions' / 's1'
        self.sdir.mkdir(parents=True)
        patch = unittest.mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.tmp_state)})
        patch.start()
        self.addCleanup(patch.stop)

    def job_env(self, record, **environ):
        """The environment that start_job hands to the job, for a session.json with `record`."""
        meta = {} if record is None else {'account': record}
        common.write_json(self.sdir / 'session.json', meta)
        with unittest.mock.patch.dict(os.environ, environ), \
                unittest.mock.patch.object(jobs, 'launch_job') as launch:
            for name in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME'):
                if name not in environ:
                    os.environ.pop(name, None)
            sessions.start_job(self.sdir, str(self.tmp_state))
        launch.assert_called_once()
        return launch.call_args[0][4]

    def test_the_token_values_of_the_launcher_still_reach_the_job(self):
        # the record omits them, but the login of the account must work in the runner
        env = self.job_env(profile_record(self.tmp_home, 'A'), **SECRETS)
        for name, value in SECRETS.items():
            self.assertEqual(env[name], value)


class DriverProcess(TempHome):
    """Real driver processes with the fake runner: the account in the files of a session."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='ap-account-run-'))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        autopilot_ready.hidden(self.repo)
        fake = self.tmp / ('fake-cli.py' if os.name == 'nt' else 'fake-cli')
        fake.write_text(f'#!{sys.executable}\n' + FAKE, encoding='utf-8')
        fake.chmod(0o755)
        clis = self.tmp / 'bin'
        clis.mkdir()
        for name in ('claude', 'codex'):
            python_tool(clis / name, ("import json, sys\nif '--version' in sys.argv:\n"
                                      "    print('cli 0.169.0')\nelif 'auth' in sys.argv:\n"
                                      "    print(json.dumps({'loggedIn': True}))\nelse:\n"
                                      "    print('No findings.')\n"))
        self.state = self.tmp / 'state'
        self.env = dict(os.environ, AUTOPILOT_CLI=str(fake), AUTOPILOT_STATE_DIR=str(self.state),
                        AUTOPILOT_BACKOFF='0', AUTOPILOT_NO_ROUTER='1', AUTOPILOT_LIMIT_MIN='1',
                        AUTOPILOT_CODEX_LOGIN_OK='1', AUTOPILOT_LAUNCH_METHOD='popen',
                        AUTOPILOT_SLEEP_GUARD='off', AUTOPILOT_WAKE='off', PYTHONUTF8='1',
                        RALPHEX_CONFIG_DIR=str(self.tmp / 'no-runner-config'),
                        AGROUTER_CONFIG_DIR=str(self.tmp / 'no-router-config'),
                        AUTOPILOT_CONFIG=str(self.tmp / 'no-autopilot-config'),
                        AUTOPILOT_DRIVER_DIR=str(DRIVER.parent), FAKE_COUNTER=str(self.tmp / 'counter'),
                        PATH=autopilot_ready.tool_path(
                            str(clis) + os.pathsep + os.environ['PATH']))
        for var in ('ORCA_TERMINAL_HANDLE', 'TMUX', 'TMUX_PANE', 'WEZTERM_PANE', 'KITTY_WINDOW_ID',
                    'KITTY_LISTEN_ON', 'ITERM_SESSION_ID', 'CLAUDE_CODE_SESSION_ID',
                    'CODEX_THREAD_ID', 'CLAUDE_CONFIG_DIR', 'CODEX_HOME'):
            self.env.pop(var, None)
        super().setUp()
        (self.repo / 'p.md').write_text('### Task 1: a\n- [ ] a\n', encoding='utf-8')

    def drive(self, *args, **env):
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=self.repo,
                             env=dict(self.env, **env), capture_output=True, text=True,
                             encoding='utf-8', timeout=60)
        self.assertTrue(res.stdout.strip(), res.stderr)
        return json.loads(res.stdout.strip().splitlines()[-1])

    def until(self, sid, status):
        since, deadline, rep = 0, time.time() + 40, None
        while time.time() < deadline:
            rep = self.drive('wait', sid, '--timeout', '20', '--since', str(since))
            if rep['status'] == status:
                return rep
            since = rep['seq']
        self.fail(f'never reached {status}: {rep}')

    def sdir(self, sid):
        return self.state / 'sessions' / sid

    def meta(self, sid):
        return json.loads((self.sdir(sid) / 'session.json').read_text(encoding='utf-8'))

    def decisions(self, sid):
        lines = (self.sdir(sid) / 'decisions.jsonl').read_text(encoding='utf-8').splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def test_no_token_value_reaches_the_files_of_the_session(self):
        sid = self.drive('run', '--plan', 'p.md', FAKE_MODE='env',
                         CLAUDE_CONFIG_DIR=self.profile_dir('A'), **SECRETS)['session']
        self.until(sid, 'done')
        files = [f for f in self.sdir(sid).rglob('*') if f.is_file()]
        self.assertTrue(any(f.name == 'session.json' for f in files))
        for path in files:
            text = path.read_text(encoding='utf-8', errors='replace')
            for name, value in SECRETS.items():
                self.assertNotIn(value, text, f'{name} in {path.name}')
        for name in ('session.json', 'state.json', 'decisions.jsonl'):
            self.assertTrue((self.sdir(sid) / name).exists(), name)


class ChatAccountFlow(FlowRepo):
    """The account of the chat in flow.json: `flow next`, the hooks and the owner lookup.

    The flow lives in the state folder of the test (a fresh temporary folder, never a real flow).
    """

    def setUp(self):
        super().setUp()
        # the hook of an in-process test changes the folder to the repository: restore it before
        # the temporary folder goes, or the next test starts in a folder that no longer exists
        self.addCleanup(os.chdir, os.getcwd())
        self.home = Path(self.tmp.name) / 'home'
        self.home.mkdir()
        for var in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME'):
            self.env.pop(var, None)
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home))
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])  # no conductor: the owner only
        patcher = unittest.mock.patch.dict(os.environ, {'HOME': str(self.home),
                                                        'USERPROFILE': str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        for var in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME'):
            os.environ.pop(var, None)  # patch.dict puts them back after the test

    def profile(self, name):
        return str(self.home / 'orca' / 'claude-profiles' / name / 'home')

    def start(self, chat='chat-1', **env):
        """A flow that `chat` started (the owner is the chat id, as `flow start` writes it)."""
        env = dict(self.env, **env, **({'CLAUDE_CODE_SESSION_ID': chat} if chat else {}))
        return self.ap('flow', 'start', '--kind', 'complex', '--task', 'build the digest',
                       env=env)['flow']

    def flow_next(self, flow, chat, **env):
        """`flow next` of `chat` under the given environment; it ends at once (timeout 0)."""
        return self.ap('flow', 'next', '--flow', flow, '--timeout', '0', '--json',
                       env=dict(self.env, CLAUDE_CODE_SESSION_ID=chat, **env))

    def hook(self, event, chat, check=True, **env):
        res = subprocess.run([sys.executable, str(DRIVER), 'hook', event], cwd=self.repo,
                             env=dict(self.env, **env), input=json.dumps(
                                 {'session_id': chat, 'cwd': str(self.repo)}),
                             capture_output=True, text=True, timeout=60)
        if check:
            self.assertEqual(res.returncode, 0, res.stderr)
        return res

    def record(self, flow):
        info = self.flow_json(flow)
        return info.get('chat_account'), info.get('chat_account_owner'), info.get('chat_account_at')

    def test_the_flow_file_holds_no_token_value(self):
        flow = self.start()
        self.flow_next(flow, 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'), **SECRETS)
        self.hook('prompt', 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'), **SECRETS)
        for path in (self.state / 'flows' / flow).rglob('*'):
            if path.is_file():
                text = path.read_text(encoding='utf-8', errors='replace')
                for name, value in SECRETS.items():
                    self.assertNotIn(value, text, f'{name} in {path.name}')


# ---- Story 6: the pending switch of a holder ----


class SwitchCase(TempHome):
    """A holder in the state folder of the test, with a patched clock: no process, no repository."""

    FLOW = 'flow-20261201-100000-abcd'
    START = 1_796_000_000.0

    def setUp(self):
        super().setUp()
        TMP_STATE = Path(tempfile.mkdtemp(prefix='ap-switch-state-'))
        self.addCleanup(shutil.rmtree, TMP_STATE, ignore_errors=True)
        self.addCleanup(os.chdir, os.getcwd())  # a hook changes the folder
        self.state = TMP_STATE
        env = unittest.mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(TMP_STATE)})
        env.start()
        self.addCleanup(env.stop)
        for name in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'AUTOPILOT_SESSION'):
            os.environ.pop(name, None)  # patch.dict puts them back after the test
        self.clock = self.START
        clock = unittest.mock.patch.object(common, 'now', lambda: self.clock)
        clock.start()
        self.addCleanup(clock.stop)

    def make_flow(self, owner='chat-1', flow=FLOW):
        common.write_json(self.state / 'flows' / flow / 'flow.json', {'flow': flow, 'owner': owner})
        return flow

    def session(self, name, owner='chat-1', status='running', limit=None, **meta):
        sdir = self.state / 'sessions' / name
        common.write_json(sdir / 'session.json', {'kind': 'run', 'owner': owner, **meta})
        common.write_json(sdir / 'state.json', {'status': status, 'limit': limit})
        return sdir

    def profile(self, name, codex=None, uuid=None):
        """The record of the profile `name`; `uuid` is its login."""
        if uuid:
            write_login(self.profile_dir(name), uuid)
        return account.current({'CLAUDE_CONFIG_DIR': self.profile_dir(name),
                                'CODEX_HOME': str(self.tmp_home / codex) if codex else ''})

    def observe(self, holder, record, after=0, chat='chat-1'):
        self.clock += after
        return chataccount.observe(holder, record, chat)

    def left(self, holder):
        """The left values of the switch: (part, folder, login, since, until), times from START."""
        def rel(at):
            return None if at is None else at - self.START
        return [(x['part'], x['value'].get('orca_profile') or Path(x['value']['codex_home']).name,
                 x['value'].get('account_id'), rel(x['since']), rel(x['until']))
                for x in chataccount.load_holder(holder)['account_switch']['from']]


# ---- Story 5, Task 4: AP quota-probe, steps 1 and 2 (no model call) ----


def iso(seconds):
    """An ISO time stamp with milliseconds and `Z`, the form of the transcripts and rollouts."""
    return datetime.fromtimestamp(seconds, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.') + \
        '%03dZ' % int((seconds % 1) * 1000)


def claude_line(status, resets_at=None, stamp=None, field='status'):
    """A transcript line with the real nesting: `apiErrorParams.rate_limit_info`."""
    info = {field: status, 'rateLimitType': 'five_hour', 'overageStatus': 'rejected',
            'isUsingOverage': False}
    if resets_at is not None or field != 'status':
        info['resetsAt'] = resets_at
    return json.dumps({'type': 'assistant', 'timestamp': iso(stamp or time.time()),
                       'apiErrorParams': {'rate_limit_info': info},
                       'message': {'content': 'RAW-REPLY-TEXT that never reaches the output'}})


def window(used, resets_at, minutes=300):
    return {'used_percent': used, 'window_minutes': minutes, 'resets_at': resets_at}


def codex_line(rate_limits, stamp=None):
    """A rollout line with the real nesting: `payload.rate_limits` of a `token_count` event."""
    return json.dumps({'timestamp': iso(stamp or time.time()), 'type': 'event_msg',
                       'payload': {'type': 'token_count', 'info': None,
                                   'rate_limits': rate_limits}})


def codex_limits(primary, secondary, **extra):
    return dict({'limit_id': 'codex', 'limit_name': None, 'primary': primary,
                 'secondary': secondary, 'credits': {'has_credits': False, 'unlimited': False},
                 'plan_type': 'plus', 'rate_limit_reached_type': None}, **extra)


FAKE_CLAUDE = """import json, os, subprocess, sys, time
record = {{'argv': sys.argv[1:], 'cwd': os.getcwd(),
          'env': {{k: os.environ.get(k) for k in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'CLAUDECODE')}}}}
with open({log!r}, 'a') as handle:
    handle.write(json.dumps(record) + '\\n')
try:
    behaviour = json.load(open({behaviour!r}))
except OSError:
    behaviour = {{}}
if behaviour.get('child'):
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
    open(behaviour['child'], 'w').write(str(child.pid))
time.sleep(behaviour.get('sleep', 0))
print(behaviour.get('out', 'ok'))
sys.exit(behaviour.get('exit', 0))
"""


class QuotaCase(TempHome):
    """A probe in its own state folder, with a fake `claude` that counts its starts."""

    def setUp(self):
        super().setUp()
        TMP_STATE = Path(tempfile.mkdtemp(prefix='ap-quota-state-'))
        self.addCleanup(shutil.rmtree, TMP_STATE, ignore_errors=True)
        self.tmp_root = TMP_STATE
        self.state = TMP_STATE / 'state'
        self.fakebin = TMP_STATE / 'bin'
        self.fakebin.mkdir()
        self.start_log = TMP_STATE / 'claude-starts.log'
        self.behaviour = TMP_STATE / 'claude-behaviour.json'
        python_tool(self.fakebin / 'claude', FAKE_CLAUDE.format(log=str(self.start_log),
                                                                behaviour=str(self.behaviour)))
        patch = unittest.mock.patch.dict(os.environ, {
            'AUTOPILOT_STATE_DIR': str(self.state),
            'PATH': str(self.fakebin) + os.pathsep + os.environ.get('PATH', ''), **SECRETS})
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop('CLAUDE_CONFIG_DIR', None)
        os.environ.pop('CODEX_HOME', None)

    def starts(self):
        """How many times the fake `claude` started."""
        return len(self.calls())

    def calls(self):
        """One dict for each start of the fake `claude`: its arguments, folder and environment."""
        if not self.start_log.exists():
            return []
        return [json.loads(line) for line in self.start_log.read_text(encoding='utf-8').splitlines()]

    def behave(self, **behaviour):
        """What the fake `claude` does next: `exit`, `out`, `sleep` (seconds), `child` (a process)."""
        self.behaviour.write_text(json.dumps(behaviour), encoding='utf-8')

    def make_session(self, name, limit=None, status='running'):
        sdir = self.state / 'sessions' / name
        sdir.mkdir(parents=True)
        common.write_json(sdir / 'session.json', {'kind': 'run', 'target': 'p.md',
                                                  'repo': str(self.tmp_root)})
        common.write_json(sdir / 'state.json', {'status': status, 'limit': limit})
        return sdir

    def episode(self, resets_at=None, record=None, tool=None, resets=None, **extra):
        """A limit episode of the account `record` (default: the current account)."""
        episode = {'since': time.time() - 60, 'retries': 1, 'account': record or account.current()}
        if tool:
            episode['tool'] = tool
        if resets is not None or resets_at is not None:
            episode.update({'resets': resets or iso(resets_at), 'resets_at': resets_at})
        episode.update(extra)
        return episode

    def write_lines(self, path, lines, mtime=None):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        if mtime:
            os.utime(path, (mtime, mtime))
        return path

    def transcript(self, lines, name='t1', home=None, mtime=None):
        home = home or (self.tmp_home / '.claude')
        return self.write_lines(home / 'projects' / '-proj' / f'{name}.jsonl', lines, mtime)

    def rollout(self, lines, name='a', home=None, day='2026/12/06', mtime=None):
        home = home or (self.tmp_home / '.codex')
        return self.write_lines(home / 'sessions' / day / f'rollout-{day.replace("/", "-")}-{name}.jsonl',
                                lines, mtime)

    def probe(self, cli='claude', **kwargs):
        """Steps 1 and 2 only: step 3 is cut off, and every process start is forbidden."""
        with unittest.mock.patch('subprocess.Popen') as popen, \
                unittest.mock.patch.object(quota, 'model_step', return_value=None):
            result = quota.probe(cli, **kwargs)
        # a raise would be turned into a note by the probe, so count the starts instead
        self.assertEqual(popen.call_count, 0, 'a process was started')
        # the output holds no raw reply, no token and no secret value
        text = json.dumps(result)
        self.assertNotIn('RAW-REPLY-TEXT', text)
        for value in SECRETS.values():
            self.assertNotIn(value, text)
        self.assertIs(result['model_call'], False)
        return result

    def assertNoStart(self):
        self.assertEqual(self.starts(), 0)


class QuotaEpisodeStep(QuotaCase):
    """Step 1: the reset time of the limit episode of a session with the same account."""

    def test_an_old_episode_with_no_account_key_is_skipped_with_a_note(self):
        episode = self.episode(int(time.time()) + 3600)
        del episode['account']
        self.make_session('s1', episode)
        result = self.probe()
        self.assertFalse(result['ok'])
        self.assertIn('limit-episode: no account record', result['notes'])
        self.assertNoStart()

    def test_an_exception_in_a_step_becomes_a_note(self):
        with unittest.mock.patch.object(quota.sessions, 'list_sessions', side_effect=OSError('x')):
            result = self.probe()
        self.assertFalse(result['ok'])
        self.assertIn('limit-episode: failed (OSError)', result['notes'])
        self.assertIn('disk-record: no record', result['notes'])


class QuotaClaudeDiskStep(QuotaCase):
    """Step 2, Claude: `rate_limit_info` in the transcripts, read from disk."""

    def test_a_renamed_null_or_unknown_field_gives_no_answer(self):
        for line in (claude_line('rejected', field='state'),  # `status` renamed
                     claude_line(None, int(time.time()) + 3600),  # `status` null
                     claude_line('rejected', None),  # no reset time
                     claude_line('rejected', 'tomorrow'),  # a text reset time
                     claude_line('rejected', int(time.time()) * 1000),  # milliseconds
                     claude_line('overloaded', int(time.time()) + 3600),  # an unknown status
                     json.dumps({'timestamp': iso(time.time()),
                                 'apiErrorParams': {'rate_limit_info': None}}),
                     json.dumps({'timestamp': iso(time.time()),
                                 'apiErrorParams': {'rate_limit_info': 'rejected'}})):
            self.transcript([line])
            result = self.probe()
            self.assertFalse(result['ok'], line)
        self.assertNoStart()

    def test_the_disk_step_starts_no_process_and_reads_no_credential_file(self):
        (self.tmp_home / '.claude').mkdir()
        credentials = self.tmp_home / '.claude' / '.credentials.json'
        credentials.write_text('{"claudeAiOauth": {"accessToken": "TOKEN-IN-FILE"}}')
        self.transcript([claude_line('rejected', int(time.time()) + 3600)])
        opened = []
        real_open = open

        def spy(path, *args, **kwargs):
            opened.append(str(path))
            return real_open(path, *args, **kwargs)

        with unittest.mock.patch('builtins.open', spy):
            result = self.probe()
        self.assertEqual(result['status'], 'limited')
        self.assertFalse([p for p in opened if 'credentials' in p])
        self.assertNotIn('TOKEN-IN-FILE', json.dumps(result))
        self.assertNoStart()


class QuotaCodexDiskStep(QuotaCase):
    """Step 2, Codex: the nested `rate_limits` of the `token_count` events of the rollouts."""

    def answer(self, *lines, **kwargs):
        self.rollout(list(lines))
        return self.probe('codex', **kwargs)

    def test_odd_windows_are_skipped_without_a_raise(self):
        now = int(time.time())
        low = window(10.0, now + 600)
        cases = {
            'missing secondary': ({'primary': low}, 'free'),
            'null primary': (codex_limits(None, window(100.0, now + 600)), 'limited'),
            'null both': (codex_limits(None, None), None),
            'string used_percent': (codex_limits(window('100', now + 600), None), None),
            'string with a valid window': (codex_limits(window('100', now + 600), low), 'free'),
            'string resets_at': (codex_limits(window(100.0, 'soon'), None), None),
            'a window that is a list': (codex_limits([100.0], low), 'free'),
            'a window that is a number': (codex_limits(100, low), 'free'),
            'a bool used_percent': (codex_limits(window(True, now + 600), None), None),
            'unknown extra key': (dict(codex_limits(low, None),
                                       tertiary=window(100.0, now + 600)), 'free'),
            'rate_limits is a list': ([window(100.0, now + 600)], None),
            'rate_limits is a string': ('limited', None),
            'resets_at in milliseconds': (codex_limits(window(100.0, now * 1000), None), None),
        }
        for name, (limits_value, want) in cases.items():
            result = self.answer(codex_line(limits_value))
            self.assertEqual(result['status'], want, name)
            self.assertEqual(result['ok'], want is not None, name)
        self.assertNoStart()

    def test_other_lines_and_event_types_are_ignored(self):
        now = int(time.time())
        other = json.dumps({'timestamp': iso(time.time()), 'type': 'event_msg',
                            'payload': {'type': 'agent_message', 'message': 'token_count',
                                        'rate_limits': codex_limits(window(100.0, now + 600), None)}})
        wrong_type = json.dumps({'timestamp': iso(time.time()), 'type': 'response_item',
                                 'payload': {'type': 'token_count',
                                             'rate_limits': codex_limits(window(100.0, now + 600),
                                                                         None)}})
        result = self.answer('{"token_count": ', other, wrong_type, 'token_count')
        self.assertFalse(result['ok'])


class QuotaAfterLogin(QuotaCase):
    """A new login in the same folder: the older records of the folder are of the old account."""

    def setUp(self):
        super().setUp()
        os.environ.pop('AUTOPILOT_SESSION', None)
        self.now = time.time()
        self.future = int(self.now) + 3600
        write_login(self.tmp_home, UUID_A)

    def log_in(self, ago=600):
        """The chat sees a new login in the default folder, `ago` seconds ago."""
        flow = 'flow-20261201-100000-abcd'
        common.write_json(self.state / 'flows' / flow / 'flow.json', {'owner': 'chat-1'})
        with unittest.mock.patch.object(common, 'now', lambda: self.now - ago):
            self.assertTrue(chataccount.record_chat(flow, 'chat-1'))
            write_login(self.tmp_home, UUID_B)
            self.assertTrue(chataccount.record_chat(flow, 'chat-1'))
        self.assertEqual(account.login_time(account.current()), self.now - ago)

    def old_record(self):
        """The current account as a record from before Story 6: it makes no claim on the login."""
        return {k: v for k, v in account.current().items() if k != 'account_id'}

    def test_an_episode_with_no_start_time_is_ignored_after_a_login(self):
        self.make_session('s1', self.episode(self.future, record=self.old_record(), since=None))
        self.assertEqual(self.probe()['status'], 'limited')
        self.log_in()
        self.assertFalse(self.probe()['ok'])

    def test_the_cached_call_of_the_old_login_is_not_used(self):
        folder = self.state / 'quota'
        folder.mkdir(parents=True)
        common.write_json(folder / f'{account.key(account.current())}.json', {
            'checked_at': self.now - 60, 'kind': 'limited', 'resets_at': self.future,
            'message': 'soon'})
        self.assertEqual(quota.probe('claude')['status'], 'limited')
        self.log_in()
        result = quota.probe('claude')
        self.assertEqual((result['status'], result['model_call']), ('free', True))


class QuotaProbeCommand(QuotaCase):
    """`AP quota-probe` on the command line."""

    def run_main(self, *argv):
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                cli.main(['quota-probe', *argv])
            code = 0
        except SystemExit as exc:
            code = exc.code
        return code, json.loads(out.getvalue())

    def test_the_session_option(self):
        self.make_session('s1', self.episode(int(time.time()) - 60))
        code, data = self.run_main('--cli', 'claude', '--session', 's1')
        self.assertEqual((code, data['status']), (0, 'free'))
        code, data = self.run_main('--cli', 'codex', '--session', 'zz')
        self.assertEqual(code, 1)
        self.assertIn('limit-episode: unknown session', data['notes'])


# ---- Story 5, Task 5: AP quota-probe, step 3 (one cheap call) and the cache ----


class QuotaModelCall(QuotaCase):
    """Step 3: one cheap `claude -p` call, and the cache that guards it."""

    def call_probe(self, cli='claude', **kwargs):
        """The probe with the fake `claude` allowed. Its output holds no raw reply and no secret."""
        result = quota.probe(cli, **kwargs)
        text = json.dumps(result)
        self.assertNotIn('RAW-REPLY-TEXT', text)
        for value in SECRETS.values():
            self.assertNotIn(value, text)
        return result

    def cache_files(self):
        folder = self.state / 'quota'
        return sorted(folder.glob('*.json')) if folder.exists() else []

    # the three results of one call

    # what the call is

    def test_judge_reads_the_exit_code_and_the_limit_wording(self):
        for code, out, kind in ((0, 'ok', 'free'), (0, '', 'free'), (1, '', 'error'),
                                (1, "API Error: 429 RAW-REPLY-TEXT", 'limited'),
                                (2, 'rate limit reached, resets 3pm', 'limited'),
                                ('timeout', '', 'error'), ('start', '', 'error')):
            with self.subTest(code=code, out=out):
                self.assertEqual(quota.judge(code, out)[0], kind)

    # the cache

    def test_the_cache_entry_has_four_fields_and_no_secret_and_no_raw_reply(self):
        self.behave(exit=1, out='something broke RAW-REPLY-TEXT')
        self.call_probe()
        (path,) = self.cache_files()
        self.assertEqual(path.name, account.key(account.current()) + '.json')
        entry = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(sorted(entry), ['checked_at', 'kind', 'message', 'resets_at'])
        self.assertEqual((entry['kind'], entry['message']), ('error', 'the claude call failed (exit code 1)'))
        for value in SECRETS.values():
            self.assertNotIn(value, path.read_text(encoding='utf-8'))
        self.assertNotIn('RAW-REPLY-TEXT', path.read_text(encoding='utf-8'))
        self.assertEqual(sorted(p.name for p in (self.state / 'quota').iterdir()), [path.name])

    # no call unless nothing else answers


class QuotaHelpers(unittest.TestCase):
    def test_iso_epoch_reads_the_forms_of_the_cli_stamps(self):
        want = 1794322800.0
        for text in ('2026-11-10T15:00:00Z', '2026-11-10T15:00:00.000Z', '2026-11-10T15:00:00+00:00',
                     '2026-11-10T15:00:00.123456789Z', '2026-11-10T17:00:00+02:00'):
            self.assertAlmostEqual(quota.iso_epoch(text), want, delta=1, msg=text)
        for text in (None, 5, '', 'yesterday', '2026-11-10', '2026-13-40T99:00:00Z'):
            self.assertIsNone(quota.iso_epoch(text), text)


if __name__ == '__main__':
    unittest.main()
