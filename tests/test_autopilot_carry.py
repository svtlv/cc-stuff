"""Story 7: the carry of the conversation files to another account folder.

Every test uses fake profile folders in its own temporary folder. No test reads or writes a real
profile, a real login or the live state of the flow runner, and none starts a CLI.
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
import temp_home  # noqa: E402,F401  (no test reads the real home folder)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    account, common, quotadisk, report, sessioncarry, sessions, supervisor, timing)
import test_autopilot_kill as kill  # noqa: E402  (module imports: their tests do not run twice)
import test_autopilot_resume as resumes  # noqa: E402

START = 1_700_000_000
ID_A = 'aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa'
ID_B = 'bbbbbbbb-2222-4222-8222-bbbbbbbbbbbb'
LOST = 'exact resume lost: session not on the new account ('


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
    def test_only_the_conversation_files_of_the_run_folder_are_copied(self):
        project = self.old / self.project
        expected = [f'{self.project}/{ID_A}.jsonl',
                    f'{self.project}/{ID_A}/subagents/agent-1.jsonl',
                    f'{self.project}/{ID_A}/subagents/agent-1.meta.json',
                    f'{self.project}/{ID_A}/tool-results/out.txt']
        write(self.old / expected[0], transcript(self.repo))
        for name in expected[1:]:
            write(self.old / name, 'x')
        # none of these belongs to a conversation
        for name in ('memory/MEMORY.md', 'settings.json', 'notes.jsonl',
                     f'{ID_A}/other/file.txt', f'{ID_A}/loose.txt'):
            write(project / name, 'x')
        for name in ('.claude.json', '.credentials.json', 'settings.json', 'history.jsonl',
                     'projects/-another-repo/' + ID_B + '.jsonl'):
            write(self.old / name, 'x')
        self.assert_result(self.carry('claude'), copied=4)
        self.assertEqual(files_under(self.new), sorted(expected))
        self.assertEqual((self.new / expected[0]).read_text(encoding='utf-8'),
                         transcript(self.repo))

    def test_old_files_stay_in_the_old_account(self):
        write(self.old / self.project / f'{ID_A}.jsonl', transcript(self.repo), at=START - 60)
        write(self.old / self.project / f'{ID_B}.jsonl', transcript(self.repo))
        write(self.old / self.project / ID_B / 'tool-results/before.txt', 'x', at=START - 60)
        self.assert_result(self.carry('claude'), copied=1)
        self.assertEqual(files_under(self.new), [f'{self.project}/{ID_B}.jsonl'])

    def test_a_conversation_of_another_cwd_is_skipped(self):
        # `repo/x` and `repo-x` give the same project name
        write(self.old / self.project / f'{ID_A}.jsonl', transcript(str(self.repo) + '-other'))
        self.assert_result(self.carry('claude'))
        self.assertEqual(files_under(self.new), [])

    def test_a_short_name_needs_no_recorded_cwd(self):
        write(self.old / self.project / f'{ID_A}.jsonl', '{"type": "summary"}\n')
        self.assert_result(self.carry('claude'), copied=1)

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

    def test_a_windows_style_path_gives_its_project_name(self):
        self.assertEqual(sessioncarry.project_name(r'C:\Users\me\my repo_1.x'),
                         'C--Users-me-my-repo-1-x')

    def test_a_folder_that_is_gone_still_has_its_files(self):
        gone = self.repo / '.ralphex/worktrees/plan'
        name = 'projects/' + sessioncarry.project_name(str(gone))
        write(self.old / name / f'{ID_A}.jsonl', transcript(gone))
        self.assert_result(self.carry('claude', [str(self.repo), str(gone)]), copied=1)

    def test_links_are_not_copied(self):
        write(self.old / self.project / f'{ID_A}.jsonl', transcript(self.repo))
        secret = write(self.tmp / 'outside/secret.txt', 'x')
        side = self.old / self.project / ID_A
        (side / 'subagents').mkdir(parents=True)
        link(secret, side / 'subagents/agent-1.jsonl')
        link(secret.parent, side / 'tool-results', folder=True)
        link(secret, self.old / self.project / f'{ID_B}.jsonl')
        self.assert_result(self.carry('claude'), copied=1)
        self.assertEqual(files_under(self.new), [f'{self.project}/{ID_A}.jsonl'])

    def test_a_link_in_the_new_account_is_not_followed(self):
        write(self.old / self.project / f'{ID_A}.jsonl', transcript(self.repo))
        write(self.old / self.project / ID_A / 'subagents/agent-1.jsonl', 'x')
        elsewhere = self.tmp / 'elsewhere'
        elsewhere.mkdir()
        (self.new / self.project).mkdir(parents=True)
        link(elsewhere, self.new / self.project / ID_A, folder=True)
        self.assert_result(self.carry('claude'), copied=1,
                           problems=[sessioncarry.LINK_IN_TARGET])
        self.assertEqual(files_under(elsewhere), [])

    def test_a_shared_project_folder_counts_as_already_there(self):
        write(self.old / self.project / f'{ID_A}.jsonl', transcript(self.repo))
        (self.new / 'projects').mkdir(parents=True)
        link(self.old / self.project, self.new / self.project, folder=True)
        self.assert_result(self.carry('claude'), kept=1)

    def test_a_shared_side_folder_counts_as_already_there(self):
        write(self.old / self.project / f'{ID_A}.jsonl', transcript(self.repo))
        write(self.old / self.project / ID_A / 'subagents/agent-1.jsonl', 'x')
        (self.new / self.project / ID_A).mkdir(parents=True)
        link(self.old / self.project / ID_A / 'subagents',
             self.new / self.project / ID_A / 'subagents', folder=True)
        self.assert_result(self.carry('claude'), copied=1, kept=1)

    def test_a_folder_behind_a_link_finds_the_project_of_its_real_path(self):
        alias = self.tmp / 'alias'
        link(self.repo, alias, folder=True)
        write(self.old / self.project / f'{ID_A}.jsonl', transcript(self.repo))
        self.assert_result(self.carry('claude', [str(alias)]), copied=1)

    def test_a_temporary_file_of_a_killed_copy_is_not_carried(self):
        write(self.old / self.project / f'{ID_A}.jsonl', transcript(self.repo))
        write(self.old / self.project / ID_A / 'subagents/.ap-carry-x.tmp', 'half')
        self.assert_result(self.carry('claude'), copied=1)
        self.assertEqual(files_under(self.new), [f'{self.project}/{ID_A}.jsonl'])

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

    def test_an_unknown_layout_gives_a_reason(self):
        self.old.mkdir()
        self.assert_result(self.carry('claude'), problems=[sessioncarry.NO_PROJECTS])
        self.assertFalse(self.new.exists())


class Codex(Profiles):
    def test_only_the_rollouts_of_the_run_folder_are_copied(self):
        wanted = f'{self.day}/rollout-1.jsonl'
        write(self.old / wanted, rollout(self.repo))
        write(self.old / self.day / 'rollout-2.jsonl', rollout(self.tmp / 'another'))
        write(self.old / self.day / 'rollout-3.jsonl', rollout(self.repo), at=START - 60)
        write(self.old / self.day / 'rollout-4.jsonl', '')
        for name in ('auth.json', 'config.toml', 'session_index.jsonl', 'history.jsonl'):
            write(self.old / name, 'x')
        write(self.old / self.day / 'notes.jsonl', rollout(self.repo))
        outside = write(self.tmp / 'outside.jsonl', rollout(self.repo))
        try:
            os.symlink(outside, self.old / self.day / 'rollout-5.jsonl')
        except (OSError, NotImplementedError):
            pass  # no link on this system: the rest of the test counts
        self.assert_result(self.carry('codex'), copied=1)
        self.assertEqual(files_under(self.new), [wanted])

    def test_an_unknown_first_line_gives_one_reason_and_the_rest_is_copied(self):
        write(self.old / self.day / 'rollout-1.jsonl', 'not json\n')
        write(self.old / self.day / 'rollout-2.jsonl', '{"type": "other"}\n')
        write(self.old / self.day / 'rollout-3.jsonl', rollout(self.repo))
        self.assert_result(self.carry('codex'), copied=1,
                           problems=[sessioncarry.UNKNOWN_ROLLOUT])

    def test_a_linked_day_folder_in_the_new_account_is_not_followed(self):
        write(self.old / self.day / 'rollout-1.jsonl', rollout(self.repo))
        elsewhere = self.tmp / 'elsewhere'
        elsewhere.mkdir()
        (self.new / 'sessions').mkdir(parents=True)
        link(elsewhere, self.new / 'sessions/2026', folder=True)
        self.assert_result(self.carry('codex'), problems=[sessioncarry.LINK_IN_TARGET])
        self.assertEqual(files_under(elsewhere), [])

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

    def test_no_sessions_folder_gives_a_reason(self):
        self.old.mkdir()
        self.assert_result(self.carry('codex'), problems=[sessioncarry.NO_SESSIONS])


class Copy(Profiles):
    def setUp(self):
        super().setUp()
        self.names = [f'{self.day}/rollout-1.jsonl', f'{self.day}/rollout-2.jsonl']
        for name in self.names:
            write(self.old / name, rollout(self.repo))

    def test_the_copy_keeps_the_time_and_the_source(self):
        self.assert_result(self.carry('codex'), copied=2)
        for root in (self.old, self.new):
            self.assertEqual(files_under(root), self.names)  # also: no temporary file stays
            self.assertEqual((root / self.names[0]).stat().st_mtime, START + 60)
        # a second carry changes nothing, also for the next switch with the same start
        self.assert_result(self.carry('codex'), kept=2)

    @unittest.skipIf(os.name == 'nt', 'Windows has no POSIX file mode')
    def test_the_copy_is_private(self):
        os.chmod(self.old / self.names[0], 0o644)
        self.carry('codex')
        self.assertEqual((self.new / self.names[0]).stat().st_mode & 0o777, 0o600)

    def test_a_file_that_exists_stays(self):
        short = write(self.new / self.names[0], 'x')
        long = write(self.new / self.names[1], rollout(self.repo) + 'more\n')
        before = long.read_bytes()
        self.assert_result(self.carry('codex'), kept=1, older=1)
        self.assertEqual(short.read_text(encoding='utf-8'), 'x')
        self.assertEqual(long.read_bytes(), before)

    def grow(self, path):
        with open(path, 'a', encoding='utf-8') as handle:
            handle.write('later\n')

    def test_an_earlier_copy_of_the_carry_gets_the_new_lines(self):
        self.assert_result(self.carry('codex'), copied=2)
        self.grow(self.old / self.names[0])  # another session still wrote it
        self.assert_result(self.carry('codex'), copied=1, kept=1)
        self.assertEqual((self.new / self.names[0]).read_bytes(),
                         (self.old / self.names[0]).read_bytes())
        self.assertEqual(files_under(self.new), self.names)

    def test_a_copy_with_lines_of_its_own_stays(self):
        self.carry('codex')
        with open(self.new / self.names[0], 'a', encoding='utf-8') as handle:
            handle.write('mine\n')
        before = (self.new / self.names[0]).read_bytes()
        self.grow(self.old / self.names[0])
        self.grow(self.old / self.names[0])
        self.assert_result(self.carry('codex'), kept=1, older=1)
        self.assertEqual((self.new / self.names[0]).read_bytes(), before)

    def test_a_start_of_the_source_that_the_carry_did_not_make_stays(self):
        mine = write(self.new / self.names[0], rollout(self.repo))
        self.grow(self.old / self.names[0])
        self.assert_result(self.carry('codex'), copied=1, older=1)
        self.assertEqual(mine.read_text(encoding='utf-8'), rollout(self.repo))

    def test_a_link_to_nothing_at_the_target_is_a_problem(self):
        (self.new / self.day).mkdir(parents=True)
        link(self.tmp / 'nothing', self.new / self.names[0])
        result = self.carry('codex')
        self.assertEqual((result['copied'], result['kept']), (1, 0))
        [problem] = result['problems']
        self.assertTrue(problem.startswith('cannot copy rollout-1.jsonl: '), problem)
        self.assertFalse((self.tmp / 'nothing').exists())

    def test_a_file_that_appears_during_the_copy_stays(self):
        def late(temp, target):
            target.write_text('x', encoding='utf-8')
            raise FileExistsError(17, 'File exists')

        with mock.patch.object(sessioncarry, 'publish', late):
            self.assert_result(self.carry('codex'), older=2)
        self.assertEqual(files_under(self.new), self.names)

    def test_publish_cannot_replace_a_file(self):
        temp = write(self.tmp / 'temp', 'new')
        target = write(self.tmp / 'target', 'old')
        with self.assertRaises(FileExistsError):
            sessioncarry.publish(temp, target)
        self.assertEqual(target.read_text(encoding='utf-8'), 'old')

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

    def claude_limit(self, at):
        return json.dumps({'timestamp': quotadisk.iso_text(at), 'cwd': str(self.repo),
                           'rate_limit_info': {'status': 'rejected',
                                               'resetsAt': self.now + 3600}}) + '\n'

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

    def test_a_copied_claude_limit_does_not_limit_the_new_account(self):
        self.check('claude', f'{self.project}/{ID_A}.jsonl', transcript(self.repo),
                   self.claude_limit)

    def test_a_copied_codex_window_does_not_limit_the_new_account(self):
        self.check('codex', f'{self.day}/rollout-1.jsonl', rollout(self.repo), self.codex_limit)

    def test_the_mark_is_there_before_the_copy_and_a_second_carry_keeps_it(self):
        name = f'{self.day}/rollout-1.jsonl'
        write(self.old / name, rollout(self.repo))
        real, seen = sessioncarry.publish, []

        def publish(temp, target):
            seen.append(account.carried_at(target))
            real(temp, target)

        with mock.patch.object(sessioncarry, 'publish', publish):
            self.assert_result(self.carry('codex'), copied=1)
        self.assertIsNotNone(seen[0])
        self.assert_result(self.carry('codex'), kept=1)
        self.assertEqual(account.carried_at(self.new / name), seen[0])
        self.assertIsNone(account.carried_at(self.old / name))

    def test_no_copy_without_its_mark(self):
        write(self.old / self.day / 'rollout-1.jsonl', rollout(self.repo))
        full = OSError(28, 'No space left on device')
        with mock.patch.object(account, 'record_carried', side_effect=full):
            self.assert_result(
                self.carry('codex'),
                problems=['cannot copy rollout-1.jsonl: No space left on device'])
        self.assertEqual(files_under(self.new), [])

    def test_a_later_login_wins_over_the_carry_mark(self):
        name = f'{self.project}/{ID_A}.jsonl'
        write(self.old / name, transcript(self.repo))
        self.assert_result(self.carry('claude'), copied=1)
        with open(self.new / name, 'a', encoding='utf-8') as handle:
            handle.write(self.claude_limit(self.now + 60))  # after the copy
        self.assertEqual(self.status('claude', self.new), 'limited')
        record = {'claude_config_dir': str(self.new), 'codex_home': str(self.new),
                  'orca_profile': 'default', 'account_id': 'aaaaaaaaaaaa'}
        account.record_login(record, self.now + 120)
        self.assertIsNone(quotadisk.disk_step([], record, 'claude', self.now))

    def test_the_mark_applies_through_a_linked_profile_folder(self):
        real = self.tmp / 'real'
        real.mkdir()
        link(real, self.new, folder=True)
        write(self.old / self.project / f'{ID_A}.jsonl',
              transcript(self.repo) + self.claude_limit(self.now - 120))
        self.assert_result(self.carry('claude'), copied=1)
        self.assertIsNone(self.status('claude', self.new))
        self.assertIsNone(self.status('claude', real))


class Kill(BaseException):
    """A stop of the process at a crash point. The error catch of the carry does not take it."""


class ResumeCarry(resumes.ResumeCase):
    """`resume` of a lost session in this process: the carry from account A to another one. A job
    handle stands in for the new supervisor."""

    record = resumes.SwitchedAccount.record
    fake_job = resumes.SwitchedAccount.fake_job
    resume_to = resumes.SwitchedAccount.resume_to

    def account(self, name):
        """The record of an account: its own Claude folder and Codex home."""
        return self.record(name, codex=f'cx-{name}')

    def lost(self, name='case', kind='run', **meta):
        """A lost Claude session of account A that reviews with Codex."""
        ctx = self.case(name, kind=kind, orphan=False)
        ctx.argv = [arg for arg in ctx.argv if arg != '--codex']
        old = common.read_json(ctx.old / 'session.json')
        old.pop('executor_fallback_reason')
        common.write_json(ctx.old / 'session.json', {
            **old, 'executor': 'claude', 'argv': ctx.argv, 'cli_args': [],
            'account': self.account('A'), 'created': START, **meta})
        return ctx

    def profile(self, name, cli='claude'):
        return self.dir / (name if cli == 'claude' else f'cx-{name}')

    @staticmethod
    def conversation(cwd, uuid=ID_A):
        return f'projects/{sessioncarry.project_name(str(cwd))}/{uuid}.jsonl'

    def converse(self, ctx, cwd=None, uuid=ID_A, at=START + 60, account_name='A'):
        """A Claude conversation of the folder `cwd`; its name below the Claude folder."""
        name = self.conversation(cwd or ctx.repo, uuid)
        write(self.profile(account_name) / name, transcript(cwd or ctx.repo), at)
        return name

    def review(self, ctx):
        """A Codex rollout of the run folder in account A, for the review CLI; its name."""
        name = f'sessions/2026/12/08/rollout-1-{ID_B}.jsonl'
        write(self.profile('A', 'codex') / name, rollout(ctx.repo))
        return name

    def carried(self, name, cli='claude'):
        folder = self.profile(name, cli)
        return files_under(folder) if folder.exists() else []

    @staticmethod
    def lines(ctx, start):
        return [d['text'] for d in common.read_jsonl(ctx.old / 'decisions.jsonl')
                if d['text'].startswith(start)]

    def resume_b(self, ctx, to='B'):
        return self.resume_to(ctx, self.account(to))

    def report_texts(self, ctx):
        out = io.StringIO()
        with self.in_case(ctx), contextlib.redirect_stdout(out):
            report.cmd_report(argparse.Namespace(session=None, flow=ctx.flow))
        return [d['chosen'] for d in json.loads(out.getvalue())['without_user']]

    def test_the_files_are_on_the_new_account_when_the_launch_starts(self):
        ctx = self.lost()
        name, other = self.converse(ctx), self.review(ctx)
        seen, launch = [], sessions.launch_reserved

        def start(*args, **kwargs):
            seen.append((self.carried('B'), self.carried('B', 'codex')))
            return launch(*args, **kwargs)

        with mock.patch.object(sessions, 'launch_reserved', side_effect=start):
            self.resume_b(ctx)
        self.assertEqual(seen, [([name], [other])])
        self.assertEqual((self.carried('A'), self.carried('A', 'codex')), ([name], [other]))
        [line] = self.lines(ctx, 'carried ')
        self.assertIn('Claude 1 copied, 0 already there; Codex 1 copied, 0 already there', line)
        self.assertIn(account.describe(self.account('B')), line)
        self.assertEqual(self.lines(ctx, LOST), [])
        self.assertIn(line, self.report_texts(ctx))

    def test_the_same_folder_copies_and_logs_nothing(self):
        login = {**self.account('A'), 'account_id': 'aaaaaaaaaaaa'}
        for name, target in (('the same account', login),
                             ('a new login', {**login, 'account_id': 'bbbbbbbbbbbb'})):
            with self.subTest(name):
                ctx = self.lost(name.replace(' ', '-'), account=login)
                self.converse(ctx)
                with mock.patch.object(sessioncarry, 'carry') as carry:
                    self.resume_to(ctx, target)
                carry.assert_not_called()
                self.assertEqual(self.lines(ctx, 'carried ') + self.lines(ctx, LOST), [])

    def test_only_the_cli_whose_folder_changed_is_carried(self):
        ctx = self.lost()
        name = self.converse(ctx)
        self.review(ctx)
        with mock.patch.object(sessioncarry, 'carry', wraps=sessioncarry.carry) as carry:
            self.resume_to(ctx, self.record('B', codex='cx-A'))
        self.assertEqual([call.args[0] for call in carry.call_args_list], ['claude'])
        self.assertEqual(self.carried('B'), [name])
        [line] = self.lines(ctx, 'carried ')
        self.assertTrue(line.endswith(': Claude 1 copied, 0 already there'), line)
        self.assertEqual(self.lines(ctx, LOST), [])

    def test_a_plan_session_carries_the_files_since_the_first_session_of_its_chain(self):
        first = '20261206-080000-plan-0000'
        ctx = self.lost(kind='plan', restore_from=first, created=START + 500)
        common.write_json(ctx.state / 'sessions' / first / 'session.json', {'created': START})
        name = self.converse(ctx)  # older than the lost session, newer than the first one
        self.converse(ctx, uuid=ID_B, at=START - 60)
        self.resume_b(ctx)
        self.assertEqual(self.carried('B'), [name])

    def test_a_run_whose_worktree_is_gone_carries_its_files(self):
        ctx = self.lost()
        name = self.converse(ctx, cwd=ctx.repo / '.ralphex' / 'worktrees' / 'catalog')
        self.assertFalse((ctx.repo / '.ralphex' / 'worktrees').exists())
        self.resume_b(ctx)
        self.assertEqual(self.carried('B'), [name])

    def test_a_newer_target_after_the_mark_gets_the_files(self):
        ctx = self.lost()
        name = self.converse(ctx)
        with mock.patch.object(sessions, 'launch_reserved', side_effect=common.LockTimeout('x')), \
                self.assertRaises(common.LockTimeout):
            self.resume_b(ctx)
        self.assertIn('carry', common.read_json(ctx.old / 'ops' / 'resume.json')['done'])
        meta, _ = self.resume_b(ctx, 'C')
        self.assertEqual(meta['account'], self.account('C'))
        self.assertEqual((self.carried('B'), self.carried('C')), ([name], [name]))
        self.assertEqual(len(self.lines(ctx, 'carried ')), 2)  # one for each target

    def test_a_kill_at_each_carry_point_gives_no_double_copy(self):
        for point in ('resume.carry.before', 'resume.carry.file', 'resume.carry.done'):
            with self.subTest(point):
                ctx = self.lost(point)
                names = sorted(self.converse(ctx, uuid=uuid) for uuid in (ID_A, ID_B))
                before = self.carried('B')

                def crash(name):
                    if name == point:
                        raise Kill

                with mock.patch.object(common, 'crash_point', crash), self.assertRaises(Kill):
                    self.resume_b(ctx)
                self.assertEqual(self.new_sessions(ctx), [])
                self.resume_b(ctx)
                self.assertEqual(self.carried('B'), sorted({*before, *names}))  # no temp file
                self.assertEqual(len(self.lines(ctx, 'carried ')), 1)
                self.assertEqual(len(self.new_sessions(ctx)), 1)
                self.assertEqual(kill.left_journals(ctx.state), [])
                for path in self.profile('B').rglob('*.jsonl'):
                    path.unlink()  # the next point starts with an empty target

    def test_an_unknown_run_folder_is_a_lost_line_and_the_resume_goes_on(self):
        ctx = self.lost()
        self.converse(ctx)
        with mock.patch.object(sessioncarry, 'run_folders', side_effect=RuntimeError('x')):
            meta, _ = self.resume_b(ctx)
        self.assertEqual(meta['account'], self.account('B'))
        self.assertEqual(self.lines(ctx, LOST),
                         [f'{LOST}cannot find the run folders: RuntimeError)'])

    def test_a_codex_executor_session_carries_its_rollouts(self):
        for number, (arrange, copied, reasons) in enumerate((
                ('rollout', 1, []),
                ('empty', 0, ['no Codex session file of the run folder to copy']),
                ('missing', 0, [sessioncarry.NO_SESSIONS]))):
            with self.subTest(arrange):
                shutil.rmtree(self.dir / 'cx-A', ignore_errors=True)
                shutil.rmtree(self.dir / 'cx-B', ignore_errors=True)
                ctx = self.lost(f'codex-{number}', executor='codex')
                if arrange == 'rollout':
                    self.review(ctx)
                else:
                    store = self.profile('A', 'codex')
                    (store / 'sessions' if arrange == 'empty' else store).mkdir(parents=True)
                self.resume_b(ctx)
                self.assertEqual(len(self.carried('B', 'codex')), copied)
                self.assertEqual(self.carried('B'), [])
                self.assertEqual(self.lines(ctx, LOST), [f'{LOST}{why})' for why in reasons])

    def test_each_lost_line_is_logged_and_the_resume_goes_on(self):
        def failed_copy(ctx):
            self.converse(ctx)
            return mock.patch.object(sessioncarry, 'publish',
                                     side_effect=PermissionError(13, 'Permission denied'))

        def older_copy(ctx):
            name = self.converse(ctx)
            write(self.profile('B') / name, 'short')

        def broken(ctx):
            return mock.patch.object(sessioncarry, 'carry', side_effect=RuntimeError('secret'))

        def no_layout(ctx):
            self.profile('A').mkdir(exist_ok=True)

        def nothing(ctx):
            (self.profile('A') / 'projects').mkdir(parents=True, exist_ok=True)

        def no_review(ctx):
            self.converse(ctx)
            (self.profile('A', 'codex') / 'sessions').mkdir(parents=True, exist_ok=True)

        def no_review_store(ctx):
            self.converse(ctx)

        for number, (arrange, reasons) in enumerate((
                (no_layout, [sessioncarry.NO_PROJECTS]),
                (failed_copy, [f'cannot copy {ID_A}.jsonl: Permission denied']),
                (older_copy, [sessioncarry.OLDER_COPY]),
                (broken, ['cannot carry the Claude files: RuntimeError',
                          'cannot carry the Codex files: RuntimeError']),
                (nothing, ['no Claude session file of the run folder to copy']),
                (no_review, []), (no_review_store, []))):
            with self.subTest(arrange.__name__):
                for name in ('A', 'B', 'cx-A'):
                    shutil.rmtree(self.dir / name, ignore_errors=True)  # of the case before
                ctx = self.lost(f'case-{number}')
                with arrange(ctx) or contextlib.nullcontext():
                    meta, _ = self.resume_b(ctx)
                self.assertEqual(meta['account'], self.account('B'))
                self.assertEqual(self.lines(ctx, LOST), [f'{LOST}{why})' for why in reasons])
                self.assertEqual(kill.left_journals(ctx.state), [])
                if reasons:
                    self.assertIn(f'{LOST}{reasons[0]})', self.report_texts(ctx))


class Chain(Profiles):
    """The `restore_from` chain, the run folders and a decision log that cannot be written."""

    def session(self, name, **meta):
        folder = self.tmp / 'sessions' / name
        common.write_json(folder / 'session.json', meta)
        return folder

    def test_the_chain_starts_at_its_first_session(self):
        self.session('one', created=START)
        self.session('two', created=START + 10, restore_from='one')
        last = {'created': START + 20, 'restore_from': 'two'}
        self.assertEqual(sessioncarry.chain_start(self.session('three', **last), last), START)

    def test_a_cycle_in_the_chain_ends(self):
        self.session('one', created=START, restore_from='two')
        last = {'created': START + 10, 'restore_from': 'one'}
        self.assertEqual(sessioncarry.chain_start(self.session('two', **last), last), START)

    def test_a_lost_older_session_is_asked_back_from_the_mirror(self):
        last = {'created': START, 'restore_from': 'gone'}
        sdir = self.session('two', **last)
        with mock.patch.object(common, 'on_missing') as missing:
            self.assertEqual(sessioncarry.chain_start(sdir, last), START)
        missing.assert_called_once_with(sdir.parent / 'gone')

    def test_the_worktree_of_a_run_is_a_run_folder(self):
        work = str(self.tmp / 'work')
        folders = sessioncarry.run_folders({
            'kind': 'run', 'repo': str(self.repo), 'target': '20261208-plan.md', 'argv': [],
            'worktree': {'branch': 'b', 'path': work, 'base': 'main'}})
        self.assertEqual(folders, [str(self.repo), work,
                                   os.path.join(str(self.repo), '.ralphex', 'worktrees', 'plan')])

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


class NotFound(Profiles):
    """The runner line of a session that is gone, in a session that resumed another one."""

    OLD, NEW = '20261208-080000-run-0000', '20261208-090000-run-0000'

    def record(self, claude, codex='cx-A'):
        return account.current({'CLAUDE_CONFIG_DIR': str(self.tmp / claude),
                                'CODEX_HOME': str(self.tmp / codex)})

    def resumed(self, new=None, name='case', **meta):
        """The folder and session.json of a session on `new` that resumed one of account A."""
        sessions_dir = self.tmp / name / 'sessions'
        common.write_json(sessions_dir / self.OLD / 'session.json',
                          {'account': self.record('A')})
        meta = {'executor': 'claude', 'restore_from': self.OLD,
                'account': new or self.record('B'), **meta}
        sdir = sessions_dir / self.NEW
        common.make_dirs(sdir)
        return sdir, meta

    @staticmethod
    def logged(sdir):
        return [d['text'] for d in common.read_jsonl(sdir / 'decisions.jsonl')]

    def lost(self, phase):
        return f'{LOST}the runner did not find the previous {phase} session)'

    def test_both_line_forms_and_each_phase_name_are_logged(self):
        sdir, meta = self.resumed()
        for line in (gone('task'), gone('claude-eval', new=False), gone('design')):
            sessioncarry.log_not_found(sdir, meta, line)
        self.assertEqual(self.logged(sdir),
                         [self.lost(phase) for phase in ('task', 'claude-eval', 'design')])

    def test_a_repeated_line_logs_once(self):
        sdir, meta = self.resumed()
        for line in (gone('review'), gone('review'), gone('review', new=False)):
            sessioncarry.log_not_found(sdir, meta, line)
        self.assertEqual(self.logged(sdir), [self.lost('review')])

    def test_the_folder_of_the_cli_of_the_phase_decides(self):
        claude_moved, codex_moved = self.record('B'), self.record('A', 'cx-B')
        for number, (new, executor, phase, logs) in enumerate((
                (self.record('A'), 'claude', 'task', False),
                (claude_moved, 'claude', 'task', True),
                (claude_moved, 'claude', 'codex', False),
                (claude_moved, 'codex', 'task', False),
                (codex_moved, 'claude', 'codex', True),
                (codex_moved, 'claude', 'claude-eval', False),
                (codex_moved, 'codex', 'task', True))):
            with self.subTest(number=number, phase=phase, executor=executor):
                sdir, meta = self.resumed(new, f'case-{number}', executor=executor)
                sessioncarry.log_not_found(sdir, meta, gone(phase))
                self.assertEqual(self.logged(sdir), [self.lost(phase)] if logs else [])

    def test_a_session_that_resumed_no_known_session_logs_nothing(self):
        for name, restore_from in (('first', None), ('gone', '20261207-000000-run-0000')):
            with self.subTest(name):
                sdir, meta = self.resumed(name=name, restore_from=restore_from)
                sessioncarry.log_not_found(sdir, meta, gone('task'))
                self.assertEqual(self.logged(sdir), [])

    def test_other_text_with_these_words_logs_nothing(self):
        sdir, meta = self.resumed()
        for line in ('The log says: ' + gone('task'), gone('task') + ' today',
                     '- ' + gone('task'), f'"{gone("task")}"', gone('<phase>'),
                     gone('the old'), 'previous task session no longer exists.'):
            sessioncarry.log_not_found(sdir, meta, line)
        self.assertEqual(self.logged(sdir), [])

    def test_the_supervisor_reads_the_line_of_the_runner(self):
        sdir, meta = self.resumed(
            kind='run', target='p.md', repo=str(self.repo), argv=['ralphex', 'p.md'],
            cli_args=[], policy=timing.load_policy())
        common.write_json(sdir / 'session.json', meta)
        common.make_dirs(sdir / 'inbox')
        sup = supervisor.Supervisor(sdir)
        self.addCleanup(sup.log.close)
        sup.scan_line(common.clean_line('[26-12-08 11:00:00] ' + gone('claude-eval')))
        self.assertEqual(self.logged(sup.sdir), [self.lost('claude-eval')])


if __name__ == '__main__':
    unittest.main()
