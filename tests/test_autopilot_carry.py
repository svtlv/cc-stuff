"""Story 7: the carry of the conversation files to another account folder.

Every test uses fake profile folders in its own temporary folder. No test reads or writes a real
profile, a real login or the live state of the flow runner, and none starts a CLI.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
import temp_home  # noqa: E402,F401  (no test reads the real home folder)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import account, common, quotadisk, sessioncarry  # noqa: E402

START = 1_700_000_000
ID_A = 'aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa'
ID_B = 'bbbbbbbb-2222-4222-8222-bbbbbbbbbbbb'


def write(path, text, at=START + 60):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    os.utime(path, (at, at))
    return path


def files_under(folder):
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob('*') if not p.is_dir())


def transcript(cwd, text='hello'):
    """A transcript whose first line has no `cwd`, like the queue records of Claude."""
    return json.dumps({'type': 'queue-operation'}) + '\n' + \
        json.dumps({'type': 'user', 'cwd': str(cwd), 'text': text}) + '\n'


def rollout(cwd, text='hello'):
    return json.dumps({'type': 'session_meta', 'payload': {'id': ID_A, 'cwd': str(cwd)}}) + \
        '\n' + json.dumps({'type': 'event_msg', 'text': text}) + '\n'


def link(source, name, folder=False):
    try:
        os.symlink(source, name, target_is_directory=folder)
    except (OSError, NotImplementedError) as error:
        raise unittest.SkipTest(f'no symbolic link here: {error}')


class Profiles(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        # the carry marks go to the state folder of the test, never to a live one
        state = mock.patch.dict(os.environ,
                                         {'AUTOPILOT_STATE_DIR': str(self.tmp / 'state')})
        state.start()
        self.addCleanup(state.stop)
        self.old, self.new = self.tmp / 'old', self.tmp / 'new'
        self.repo = self.tmp / 'repo'
        self.repo.mkdir()
        self.project = 'projects/' + sessioncarry.project_name(str(self.repo))
        self.day = 'sessions/2026/12/08'

    def carry(self, cli, folders=None, since=START):
        return sessioncarry.carry(cli, self.old, self.new, folders or [str(self.repo)], since)

    def assert_result(self, result, copied=0, kept=0, older=0, problems=()):
        self.assertEqual(result, {'copied': copied, 'kept': kept, 'older': older,
                                  'problems': list(problems)})


class Claude(Profiles):
    def test_a_long_project_name_matches_its_start_and_needs_the_cwd(self):
        folder = self.tmp / ('a' * 120) / ('b' * 120)
        cut = sessioncarry.project_name(str(folder))[:sessioncarry.NAME_LIMIT]
        try:
            write(self.old / 'projects' / f'{cut}-1x2y3z/{ID_A}.jsonl', transcript(folder))
        except OSError as error:
            if os.name != 'nt':
                raise
            raise unittest.SkipTest(f'no long path here: {error}')
        write(self.old / 'projects' / f'{cut}-4w5v/{ID_B}.jsonl', '{"type": "summary"}\n')
        self.assert_result(self.carry('claude', [str(folder)]), copied=1)
        self.assertEqual(files_under(self.new), [f'projects/{cut}-1x2y3z/{ID_A}.jsonl'])

    def test_a_shared_side_folder_counts_as_already_there(self):
        write(self.old / self.project / f'{ID_A}.jsonl', transcript(self.repo))
        write(self.old / self.project / ID_A / 'subagents/agent-1.jsonl', 'x')
        (self.new / self.project / ID_A).mkdir(parents=True)
        link(self.old / self.project / ID_A / 'subagents',
             self.new / self.project / ID_A / 'subagents', folder=True)
        self.assert_result(self.carry('claude'), copied=1, kept=1)

    def test_a_transcript_that_cannot_be_read_does_not_stop_the_others(self):
        for uuid in (ID_A, ID_B):
            write(self.old / self.project / f'{uuid}.jsonl', transcript(self.repo))
        real = sessioncarry.recorded_cwd

        def read(path):
            if ID_A in path:
                raise PermissionError(13, 'Permission denied')
            return real(path)

        with mock.patch.object(sessioncarry, 'recorded_cwd', read):
            self.assert_result(self.carry('claude'), copied=1,
                               problems=[f'cannot read {ID_A}.jsonl: Permission denied'])


class Codex(Profiles):
    def test_an_unknown_first_line_gives_one_reason_and_the_rest_is_copied(self):
        write(self.old / self.day / 'rollout-1.jsonl', 'not json\n')
        write(self.old / self.day / 'rollout-2.jsonl', '{"type": "other"}\n')
        write(self.old / self.day / 'rollout-3.jsonl', rollout(self.repo))
        self.assert_result(self.carry('codex'), copied=1,
                           problems=[sessioncarry.UNKNOWN_ROLLOUT])

    def test_a_folder_that_cannot_be_read_does_not_stop_the_others(self):
        write(self.old / self.day / 'rollout-1.jsonl', rollout(self.repo))
        write(self.old / 'sessions/2026/11/01/rollout-2.jsonl', rollout(self.repo))
        real = os.scandir

        def scan(path):
            if Path(path).name == '11':
                raise PermissionError(13, 'Permission denied')
            return real(path)

        with mock.patch.object(sessioncarry.os, 'scandir', scan):
            self.assert_result(self.carry('codex'), copied=1,
                               problems=['cannot read 11: Permission denied'])


class Copy(Profiles):
    def setUp(self):
        super().setUp()
        self.names = [f'{self.day}/rollout-1.jsonl', f'{self.day}/rollout-2.jsonl']
        for name in self.names:
            write(self.old / name, rollout(self.repo))

    def test_a_failed_copy_does_not_stop_the_other_files(self):
        real = sessioncarry.publish

        def publish(temp, target):
            if target.name == 'rollout-1.jsonl':
                raise OSError(28, 'No space left on device')
            real(temp, target)

        with mock.patch.object(sessioncarry, 'publish', publish):
            self.assert_result(
                self.carry('codex'), copied=1,
                problems=['cannot copy rollout-1.jsonl: No space left on device'])
        self.assertEqual(files_under(self.new), [self.names[1]])  # no temporary file stays
        self.assertEqual(files_under(self.old), self.names)


class CarriedRecords(Profiles):
    """The quota probe of the new account does not count the records of the old account."""

    def setUp(self):
        super().setUp()
        self.now = common.now()

    def codex_limit(self, at):
        window = {'used_percent': 100, 'resets_at': self.now + 3600}
        return json.dumps({'timestamp': quotadisk.iso_text(at), 'type': 'event_msg',
                           'payload': {'type': 'token_count',
                                       'rate_limits': {'primary': window}}}) + '\n'

    def status(self, cli, folder):
        record = {'claude_config_dir': str(folder), 'codex_home': str(folder),
                  'orca_profile': 'default'}
        answer = quotadisk.disk_step([], record, cli, self.now)
        return answer and answer['status']

    def check(self, cli, name, head, limit):
        write(self.old / name, head + limit(self.now - 120))
        self.assertEqual(self.status(cli, self.old), 'limited')
        self.assert_result(self.carry(cli), copied=1)
        self.assertIsNone(self.status(cli, self.new))
        self.assertEqual(self.status(cli, self.old), 'limited')  # the old account keeps it
        with open(self.new / name, 'a', encoding='utf-8') as handle:
            handle.write(limit(self.now + 60))
        self.assertEqual(self.status(cli, self.new), 'limited')

    def test_a_copied_codex_window_does_not_limit_the_new_account(self):
        self.check('codex', f'{self.day}/rollout-1.jsonl', rollout(self.repo), self.codex_limit)


class Chain(Profiles):
    """The `restore_from` chain, the run folders and a decision log that cannot be written."""

    def session(self, name, **meta):
        folder = self.tmp / 'sessions' / name
        common.write_json(folder / 'session.json', meta)
        return folder

    def test_a_log_that_cannot_be_written_stops_nothing(self):
        before = {'account': account.current({'CLAUDE_CONFIG_DIR': str(self.old)})}
        target = account.current({'CLAUDE_CONFIG_DIR': str(self.new)})
        write(self.old / self.project / f'{ID_A}.jsonl', transcript(self.repo))
        self.session('one', **before)
        meta = {'repo': str(self.repo), 'kind': 'plan', 'executor': 'claude',
                'account': before['account']}
        full = OSError(28, 'No space left on device')
        with mock.patch.object(common, 'log_decision', side_effect=full) as log:
            sessioncarry.carry_session(self.session('two', **meta), meta, target)
            resumed = {'restore_from': 'one', 'account': target}
            sessioncarry.log_not_found(self.session('three', **resumed), resumed, gone('task'))
        self.assertEqual(log.call_count, 2)
        self.assertEqual(files_under(self.new), [f'{self.project}/{ID_A}.jsonl'])


def gone(phase, new=True):
    """The runner line for a session that the CLI of a phase does not find."""
    return f'previous {phase} session no longer exists' + (', starting a new session' if new else '')


if __name__ == '__main__':
    unittest.main()
