"""Story 13: the record of the change requests (`changes`) and its commands (`changecli`).

Each test has its own temporary state folder, home and config files (`TempCase`). The commands
run in this process through `cli.main`. No test starts a conductor, a runner or a model.
"""
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import changes, cli, common, conductrec  # noqa: E402
import test_autopilot_conductor_record as records  # noqa: E402  (its tests do not run twice)

FLOW = records.FLOW
MARKER = 'zebra'  # a word of each change text: no output but `change show` may hold it
TEXT = f'Add the {MARKER} column to the list'
STEPS = {'1': 'done', '2': 'running', '3': 'queued'}


class ChangeCase(records.TempCase):
    """A complex flow with three stories, driver_steps on and a conductor record."""

    def setUp(self):
        super().setUp()
        self.config('on')
        self.flow()

    def config(self, value):
        self.global_config.write_text(f'driver_steps = {value}\n', encoding='utf-8')

    def flow(self, steps=None, conductor='running', **fields):
        steps = STEPS if steps is None else steps
        self.make_flow(steps={sid: {'state': state} for sid, state in steps.items()}, **fields)
        if conductor:
            conductrec.update(FLOW, state=conductor)

    def ap(self, *args, code=0):
        """The JSON line of one command, with its exit code checked."""
        out, found = io.StringIO(), 0
        with contextlib.redirect_stdout(out):
            try:
                cli.main(['change', *args])
            except SystemExit as exc:
                found = exc.code
        self.assertEqual(found, code, out.getvalue())
        self.assertEqual(len(out.getvalue().splitlines()), 1, out.getvalue())
        self.printed = out.getvalue()
        return json.loads(self.printed)

    def add(self, *args, text=TEXT, code=0):
        return self.ap('add', '--flow', FLOW, *args, '--text', text, code=code)

    def path(self):
        return common.flow_dir(FLOW) / changes.RECORD

    def refused_call(self, *args, text=TEXT):
        """The error of a call that writes nothing and prints no part of the text."""
        before = self.path().read_bytes() if self.path().exists() else None
        error = self.add(*args, text=text, code=1)
        self.assertEqual(list(error), ['error'])
        self.assertNotIn(MARKER, self.printed)
        self.assertEqual(self.path().read_bytes() if self.path().exists() else None, before)
        return error['error']


class Add(ChangeCase):
    def test_a_change_of_a_story(self):
        out = self.add('--step', 'Story 2')
        self.assertEqual((out['change'], out['id'], out['flow']), (f'{FLOW}.c1', 'c1', FLOW))
        self.assertEqual((out['story'], out['target'], out['state']), ('2', 'story', 'recorded'))
        self.assertEqual((out['task'], out['reason']), (None, None))
        self.assertEqual(out['stories'],
                         {'2': {'state': 'recorded', 'task': None, 'reason': None}})
        self.assertNotIn(MARKER, self.printed)
        line, = changes.lines(FLOW)
        self.assertTrue(line.pop('t'))
        self.assertEqual(line, {'id': 'c1', 'story': '2', 'target': 'story', 'text': TEXT,
                                'state': 'recorded', 'task': None, 'reason': None})


class RefusedText(ChangeCase):
    def test_a_text_with_a_secret_or_the_name_of_a_secret_key(self):
        for text in (f'use api_key {MARKER}', f'{MARKER}\nset password here',
                     f'access_token: {MARKER}1234', f'run it with --api-key={MARKER}1234'):
            with self.subTest(text=text):
                self.assertIn('secret', self.refused_call(text=text))

    def test_a_text_with_a_known_secret_value_of_the_runner_config(self):
        config = self.repo / '.ralphex/config'
        config.parent.mkdir()
        config.write_text(f'notify_telegram_token = {MARKER}-987654321\n', encoding='utf-8')
        self.assertIn('secret', self.refused_call(text=f'send {MARKER}-987654321 to it'))
        self.assertEqual(self.add(text='send the number to it')['state'], 'recorded')


class ListAndShow(ChangeCase):
    def test_show_of_a_bad_or_unknown_id(self):
        for ref, words in (('c1', 'bad change id'), (f'{FLOW}.d1', 'bad change id'),
                           (f'{FLOW}.c9', 'unknown change'), ('other.c1', 'unknown change')):
            with self.subTest(ref=ref):
                self.assertIn(words, self.ap('show', ref, code=1)['error'])


if __name__ == '__main__':
    unittest.main()
