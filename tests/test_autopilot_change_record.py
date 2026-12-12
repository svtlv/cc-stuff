"""Story 13: the record of the change requests (`changes`) and its commands (`changecli`).

Each test has its own temporary state folder, home and config files (`TempCase`). The commands
run in this process through `cli.main`. No test starts a conductor, a runner or a model.
"""
import contextlib
import io
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import changes, cli, common, conductrec, flows, mirror  # noqa: E402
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

    def log(self):
        """The entries of the flow log that belong to a change."""
        return [entry for entry in common.read_jsonl(common.flow_dir(FLOW) / 'decisions.jsonl')
                if entry.get('kind') == 'change']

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

    def test_a_change_of_the_flow_targets_each_story_that_is_not_merged(self):
        out = self.add()
        self.assertEqual((out['story'], out['target'], out['state']), (None, 'flow', 'recorded'))
        self.assertEqual(sorted(out['stories']), ['2', '3'])

    def test_a_flow_change_before_the_stories_exist(self):
        self.flow(steps={})
        out = self.add()
        self.assertEqual((out['state'], out['stories']), ('recorded', {}))
        self.assertEqual([v['id'] for v in changes.pending(FLOW)], ['c1'])

    def test_the_ids_grow_also_when_calls_run_at_the_same_time(self):
        threads = [threading.Thread(target=changes.add, args=(FLOW, None, f'change {n}'))
                   for n in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual([line['id'] for line in changes.lines(FLOW)],
                         [f'c{n}' for n in range(1, 7)])
        self.assertEqual(self.add('--step', '3')['id'], 'c7')

    def test_the_text_comes_from_a_file(self):
        text = f'First line "{MARKER}"\nsecond line: ümlaut'
        file = self.tmp / 'change.md'
        file.write_text(text + '\n', encoding='utf-8')
        out = self.ap('add', '--flow', FLOW, '--step', '2', '--text-file', str(file))
        self.assertNotIn(MARKER, self.printed)
        self.assertEqual(self.ap('show', out['change'])['text'], text)

    def test_a_file_that_cannot_be_read_writes_nothing(self):
        binary = self.tmp / 'binary'
        binary.write_bytes(b'\xff\xfe\x00')
        for file in (self.tmp / 'missing.md', binary):
            with self.subTest(file=file.name):
                error = self.ap('add', '--flow', FLOW, '--text-file', str(file), code=1)
                self.assertIn('cannot read --text-file', error['error'])
                self.assertFalse(self.path().exists())
                self.assertFalse((common.flow_dir(FLOW) / changes.LOCK).exists())

    def test_the_text_is_required_and_has_one_source(self):
        for args in ((), ('--text', 'a', '--text-file', 'b')):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as caught:
                cli.main(['change', 'add', '--flow', FLOW, *args])
            self.assertEqual(caught.exception.code, 2)


class RefusedText(ChangeCase):
    def test_an_empty_text(self):
        for text in ('', ' \n\t'):
            with self.subTest(text=text):
                self.assertIn('empty', self.refused_call(text=text))

    def test_a_text_over_the_limit(self):
        self.add(text='x' * changes.TEXT_CHARS)
        error = self.refused_call(text=f'{MARKER} ' + 'x' * changes.TEXT_CHARS)
        self.assertIn(str(changes.TEXT_CHARS), error)

    def test_a_text_that_is_no_utf_8(self):
        self.assertIn('UTF-8', self.refused_call(text=f'{MARKER} \udcff'))

    def test_a_text_that_no_command_line_can_hold(self):
        self.assertIn('NUL', self.refused_call(text=f'{MARKER} \0 column'))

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


class RefusedFlow(ChangeCase):
    """A flow or a story where no conductor can apply the change: an error and no write."""

    def test_driver_steps_off_names_the_manual_path(self):
        self.config('off')
        error = self.refused_call('--step', '2')
        for words in ('driver_steps is off', 'Mid-Run Requests', 'control.md'):
            self.assertIn(words, error)

    def test_the_manual_path_is_a_section_of_control_md(self):
        text = (ROOT / 'autopilot/skills/autopilot/references/control.md').read_text(
            encoding='utf-8')
        self.assertIn('\n## Mid-Run Requests\n', text)

    def test_a_flow_with_no_kind_yet(self):
        self.flow(kind='pending')
        error = self.refused_call()
        self.assertIn('is pending', error)
        self.assertIn('only in a simple or a complex flow', error)

    def test_a_flow_with_no_conductor_at_work(self):
        self.flow(conductor=None)
        (common.flow_dir(FLOW) / conductrec.RECORD).unlink()
        self.assertIn('no conductor at work', self.refused_call())
        for state in conductrec.FINAL:
            with self.subTest(state=state):
                conductrec.update(FLOW, state=state)
                self.assertIn('no conductor at work', self.refused_call('--step', '2'))
        conductrec.update(FLOW, state='running', refused='the watchdog gave up')
        self.assertIn('no conductor at work', self.refused_call('--step', '2'))

    def test_an_unknown_flow_and_a_bad_id(self):
        for flow in ('flow-unknown', '../flow'):
            for args in (('add', '--flow', flow, '--text', TEXT), ('list', '--flow', flow)):
                with self.subTest(flow=flow, command=args[0]):
                    self.assertIn('unknown flow', self.ap(*args, code=1)['error'])
            self.assertFalse((self.state / 'flows' / flow).exists())

    def test_an_unknown_story(self):
        for step in ('9', ''):
            with self.subTest(step=step):
                error = self.refused_call('--step', step)
                self.assertTrue(error.startswith('unknown-story: '), error)
                self.assertIn('1, 2, 3', error)
        self.flow(steps={})
        self.assertIn('design start', self.refused_call('--step', '2'))


class RefusedRecord(ChangeCase):
    """A merged story and a quiet flow: a record whose first line is `refused`, exit code 0."""

    def check(self, reason, *args):
        before = len(changes.lines(FLOW))
        out = self.add(*args)
        self.assertEqual((out['state'], out['reason']), ('refused', reason))
        self.assertNotIn(MARKER, self.printed)
        entry = self.log()[-1]  # the full reason
        self.assertEqual((entry['kind'], entry['by'], entry['change'], entry['story']),
                         ('change', 'autopilot', out['change'], out['story']))
        self.assertTrue(entry['text'].endswith(f'refused: {reason}'), entry['text'])
        self.assertIn('is merged' if reason == 'story-merged' else 'the flow is ',
                      entry['reason'])
        self.assertNotIn(MARKER, str(entry))
        self.assertEqual(len(changes.lines(FLOW)), before + 1)
        self.assertEqual(changes.pending(FLOW), [])

    def test_a_merged_story(self):
        self.check('story-merged', '--step', '1')

    def test_a_flow_change_with_no_unmerged_story(self):
        self.flow(steps={'1': 'done', '2': 'done'}, conductor='done')
        self.check('story-merged')
        self.check('story-merged', '--step', '2')

    def test_a_quiet_flow(self):
        for state in flows.QUIET_STATES:
            with self.subTest(state=state):
                self.flow(state=state)
                self.check('flow-stopping')
                self.check('flow-stopping', '--step', '2')
                self.check('story-merged', '--step', '1')

    def test_a_quiet_flow_with_no_story(self):
        self.flow(steps={}, state='stopping')
        self.check('flow-stopping')


class SimpleFlow(ChangeCase):
    """A simple flow has one story with a fixed id and no `steps` entry."""

    def setUp(self):
        super().setUp()
        self.flow(steps={}, kind='simple')

    def test_each_change_is_for_the_one_story(self):
        for n, args in enumerate(((), ('--step', 'simple'), ('--step', 'Simple')), 1):
            with self.subTest(args=args):
                out = self.add(*args)
                self.assertEqual((out['id'], out['story'], out['target'], out['state']),
                                 (f'c{n}', 'simple', 'story', 'recorded'))
                self.assertEqual(list(out['stories']), ['simple'])
        self.assertEqual([v['id'] for v in changes.pending(FLOW, 'simple')], ['c1', 'c2', 'c3'])

    def test_another_story_is_unknown(self):
        error = self.refused_call('--step', '1')
        self.assertTrue(error.startswith('unknown-story: '), error)
        self.assertTrue(error.endswith('its stories: simple'), error)

    def test_the_key_off_and_no_conductor_refuse_as_before(self):
        self.config('off')
        error = self.refused_call()
        self.assertIn('driver_steps is off', error)
        self.assertIn(changes.MANUAL, error)
        self.config('on')
        (common.flow_dir(FLOW) / conductrec.RECORD).unlink()  # the worker path of a chat
        error = self.refused_call()
        self.assertIn('no conductor at work', error)
        self.assertIn(changes.MANUAL, error)

    def test_a_flow_that_stops_or_is_done_refuses_at_once(self):
        for state, reason in (('stopping', 'flow-stopping'), ('stopped', 'flow-stopping'),
                              ('done', 'story-merged')):
            with self.subTest(state=state):
                self.flow(steps={}, kind='simple', state=state)
                out = self.add()
                self.assertEqual((out['state'], out['reason']), ('refused', reason))
                self.assertIn('the flow is', self.log()[-1]['reason'])
                self.assertNotIn('simple', self.log()[-1]['text'])
        self.assertEqual(changes.pending(FLOW), [])

    def test_the_update_lines_name_the_flow_and_hold_fixed_text_only(self):
        self.add()
        self.add()
        changes.mark(FLOW, 'c1', 'applying')
        changes.mark(FLOW, 'c1', 'applied', task=2)
        changes.refuse(FLOW, 'c2', 'no-edit', f'the {MARKER} is there')
        out = changes.update_lines(FLOW, changes.lines(FLOW))
        point = 'the driver applies it at the next safe point'
        self.assertEqual(out, [f'• Change {FLOW}.c1 · flow · recorded: {point}',
                               f'• Change {FLOW}.c2 · flow · recorded: {point}',
                               f'✓ Change {FLOW}.c1 · flow · applied · Task 2',
                               f'✗ Change {FLOW}.c2 · flow · refused: no-edit'])

    def test_a_change_of_the_whole_flow_has_the_one_story_in_its_view(self):
        changes._append(FLOW, 'c1', None, 'flow', 'recorded', text=TEXT)
        self.assertEqual(changes.view(FLOW, 'c1')['stories'],
                         {'simple': {'state': 'recorded', 'task': None, 'reason': None}})
        self.flow(steps={}, kind='simple', state='done')
        self.assertEqual(changes.view(FLOW, 'c1')['stories'], {})

    def test_only_an_applied_change_is_in_the_text_of_a_plan(self):
        self.add()
        changes.take_open(FLOW, 'simple')  # a conductor is at work: its router decides
        self.assertEqual(changes.story_block(FLOW, 'simple'), '')
        (common.flow_dir(FLOW) / conductrec.RECORD).unlink()
        changes.take_open(FLOW, 'simple')
        self.assertEqual(changes.story_block(FLOW, 'simple'), f'{changes.BLOCK}: (c1) {TEXT}')


class ListAndShow(ChangeCase):
    def test_list_gives_each_change_with_no_text(self):
        self.assertEqual(self.ap('list', '--flow', FLOW), {'flow': FLOW, 'changes': []})
        added = [self.add('--step', '2'), self.add()]
        self.assertEqual(self.ap('list', '--flow', FLOW), {'flow': FLOW, 'changes': added})
        self.assertNotIn(MARKER, self.printed)

    def test_show_gives_the_text_and_changes_nothing(self):
        added = self.add('--step', '2')
        before = self.path().read_bytes()
        self.assertEqual(self.ap('show', added['change']), {**added, 'text': TEXT})
        self.assertEqual(self.path().read_bytes(), before)

    def test_show_of_a_bad_or_unknown_id(self):
        for ref, words in (('c1', 'bad change id'), (f'{FLOW}.d1', 'bad change id'),
                           (f'{FLOW}.c9', 'unknown change'), ('other.c1', 'unknown change')):
            with self.subTest(ref=ref):
                self.assertIn(words, self.ap('show', ref, code=1)['error'])

    def test_the_readers_work_with_the_key_off(self):
        added = self.add()
        self.config('off')
        self.assertEqual(self.ap('list', '--flow', FLOW)['changes'], [added])
        self.assertEqual(self.ap('show', added['change'])['text'], TEXT)


class Fold(ChangeCase):
    """The state of a change comes from its lines."""

    def newest(self):
        return changes.view(FLOW, 'c1')['state']

    def left(self, sid=None):
        return [v['id'] for v in changes.pending(FLOW, sid)]

    def test_the_state_of_the_stories_of_a_flow_change(self):
        for states, wanted in (
                ([], 'recorded'), (['recorded', 'recorded'], 'recorded'),
                (['refused', 'recorded'], 'recorded'), (['applying', 'recorded'], 'applying'),
                (['applied', 'recorded'], 'applying'), (['applied', 'refused'], 'applied'),
                (['applied', 'applied'], 'applied'), (['refused', 'refused'], 'refused')):
            with self.subTest(states=states):
                self.assertEqual(changes.folded(states), wanted)

    def test_a_story_change_has_the_state_of_its_newest_line(self):
        self.add('--step', '2')
        self.assertEqual((self.left(), self.left('2'), self.left('3')), (['c1'], ['c1'], []))
        changes.mark(FLOW, 'c1', 'applying')
        self.assertEqual((self.newest(), self.left('2')), ('applying', ['c1']))
        changes.mark(FLOW, 'c1', 'applied', '2', task=4)
        found = changes.view(FLOW, 'c1')
        self.assertEqual((found['state'], found['task'], found['text']), ('applied', 4, TEXT))
        self.assertEqual((self.left(), self.left('2')), ([], []))
        self.assertEqual([line.get('text') for line in changes.lines(FLOW)], [TEXT, None, None])

    def test_a_flow_change_ends_when_each_story_has_its_final_line(self):
        self.add()
        changes.mark(FLOW, 'c1', 'applied', '2', task=3)
        self.assertEqual(self.newest(), 'applying')
        self.assertEqual((self.left('1'), self.left('2'), self.left('3')), ([], [], ['c1']))
        changes.mark(FLOW, 'c1', 'refused', '3', reason='no-decision')
        found = changes.view(FLOW, 'c1')
        self.assertEqual((found['state'], found['story'], found['target']),
                         ('applied', None, 'flow'))
        self.assertEqual(found['stories'], {
            '2': {'state': 'applied', 'task': 3, 'reason': None},
            '3': {'state': 'refused', 'task': None, 'reason': 'no-decision'}})
        self.assertEqual(self.left(), [])

    def test_a_flow_change_that_each_story_refuses_is_refused(self):
        self.add()
        for sid in ('2', '3'):
            changes.mark(FLOW, 'c1', 'refused', sid, reason='run-finished')
        self.assertEqual(self.newest(), 'refused')

    def test_a_story_that_merges_later_keeps_its_line_and_is_no_new_target(self):
        self.add()
        changes.mark(FLOW, 'c1', 'applied', '2', task=3)
        self.flow(steps={'1': 'done', '2': 'done', '3': 'done'})
        found = changes.view(FLOW, 'c1')
        self.assertEqual((found['state'], sorted(found['stories'])), ('applied', ['2']))

    def test_a_final_line_for_the_flow_ends_the_change(self):
        self.flow(steps={})
        self.add()
        changes.mark(FLOW, 'c1', 'applied')  # the design session took it
        self.flow()  # design start makes the stories
        self.assertEqual((self.newest(), self.left(), self.left('2')), ('applied', [], []))

    def test_a_bad_state_reason_or_change_writes_no_line(self):
        self.add()
        for error, args in ((ValueError, ('c1', 'done')), (flows.FlowError, ('c9', 'applied')),
                            (ValueError, ('c1', 'refused', '2', None, 'some text'))):
            with self.subTest(args=args), self.assertRaises(error):
                changes.mark(FLOW, *args)
        self.assertEqual(len(changes.lines(FLOW)), 1)

    def test_a_torn_last_line_is_no_change_and_its_id_is_used_again(self):
        self.add()
        with open(self.path(), 'ab') as out:
            out.write(b'{"id": "c2", "story": nu')
        self.assertEqual(self.left(), ['c1'])
        self.assertEqual(self.add('--step', '2')['id'], 'c2')
        self.assertEqual(self.left(), ['c1', 'c2'])


class StoryBlock(ChangeCase):
    """The changes in the text of a new plan of a story."""

    def applied(self, text, sid='2', story=None, **fields):
        cid = changes.add(FLOW, story, text)['id']
        changes.mark(FLOW, cid, 'applied', sid, **fields)
        return cid

    def test_it_has_each_change_that_the_story_applied_in_order(self):
        self.applied('one', story='2')
        self.applied('two')                       # a change for the flow
        self.applied('three', story='2', task=4)  # an older plan of the story has it as a task
        self.assertEqual(changes.story_block(FLOW, '2'),
                         'Changes asked by the user: (c1) one (c2) two (c3) three')

    def test_a_change_that_the_story_did_not_apply_is_not_in_it(self):
        self.add('--step', '2')  # recorded: its own path applies it
        self.add('--step', '2')
        changes.mark(FLOW, 'c2', 'applying')
        self.add('--step', '2')
        changes.mark(FLOW, 'c3', 'refused', reason='no-decision')
        self.applied('for story 3', sid='3', story='3')
        self.applied('for the flow', sid='3')
        self.add()
        changes.mark(FLOW, 'c6', 'applied')  # the design session took it: the epic has it
        self.assertEqual(changes.story_block(FLOW, '2'), '')

    def test_a_flow_with_no_change_has_no_block(self):
        self.assertEqual(changes.story_block(FLOW, '2'), '')

    def test_a_text_of_many_lines_is_one_line(self):
        self.applied('Add a column:\r\n\n- name\n\t- date\u2028- size', story='2')
        self.assertEqual(changes.story_block(FLOW, '2'),
                         'Changes asked by the user: (c1) Add a column: - name - date - size')

    def test_one_change_of_the_largest_size_stays_whole(self):
        self.applied('x' * changes.TEXT_CHARS, story='2')
        self.assertEqual(changes.story_block(FLOW, '2'),
                         f"{changes.BLOCK}: (c1) {'x' * changes.TEXT_CHARS}")

    def test_a_long_block_is_cut_at_the_limit_and_names_each_change(self):
        for letter in 'xyz':
            self.applied(letter * changes.TEXT_CHARS, story='2')
        block = changes.story_block(FLOW, '2')
        self.assertLessEqual(len(block), changes.BLOCK_CHARS)
        self.assertGreater(len(block), changes.BLOCK_CHARS - 10)  # no room is lost
        self.assertEqual(block.count(changes.CUT), 3)
        for cid, letter in (('c1', 'x'), ('c2', 'y'), ('c3', 'z')):
            self.assertIn(f'({cid}) {letter * 1000}', block)

    def test_the_changes_that_fit_stay_whole_and_the_first_one_always_fits(self):
        for length in (3000, 1000, 1000):
            changes.add(FLOW, '2', 'x' * length)
        found = changes.pending(FLOW, '2')
        self.assertEqual([v['id'] for v in changes.fitting(found)], ['c1', 'c2'])
        self.assertNotIn(changes.CUT, changes.block(changes.fitting(found)))
        self.assertIn(changes.CUT, changes.block(found))
        self.assertEqual(changes.fitting(found[2:]), found[2:])
        self.assertEqual((changes.fitting([]), changes.block([])), ([], ''))
        changes.add(FLOW, '2', 'x' * changes.TEXT_CHARS)
        last = changes.pending(FLOW, '2')[-1:]
        self.assertEqual(changes.fitting(last), last)

    def test_the_limit_holds_for_any_number_of_changes(self):
        for n in range(1, 701):  # written at once: add and mark read the whole record each time
            changes._append(FLOW, f'c{n}', '2', 'story', 'applied', text='a long text ' * 3)
        self.assertLessEqual(len(changes.story_block(FLOW, '2')), changes.BLOCK_CHARS)


class UpdateLines(ChangeCase):
    """The lines of `flow next`: fixed text, ids, a task number and a reason class."""

    def shown(self):
        return changes.update_lines(FLOW, changes.lines(FLOW))

    def test_one_line_for_each_recorded_applied_or_refused_line(self):
        self.add('--step', '2')
        changes.mark(FLOW, 'c1', 'applying')
        changes.mark(FLOW, 'c1', 'applied', task=4)
        self.add()
        changes.mark(FLOW, 'c2', 'applied', '2')
        changes.refuse(FLOW, 'c2', 'no-decision', 'the decision model gave up', '3')
        after = 'recorded: the driver applies it at the next safe point'
        self.assertEqual(self.shown(), [
            f'• Change {FLOW}.c1 · Story 2 · {after}',
            f'✓ Change {FLOW}.c1 · Story 2 · applied · Task 4',
            f'• Change {FLOW}.c2 · flow · {after}',
            f'✓ Change {FLOW}.c2 · Story 2 · applied',
            f'✗ Change {FLOW}.c2 · Story 3 · refused: no-decision'])
        self.assertEqual(changes.update_lines(FLOW, []), [])

    def test_no_line_holds_the_text_of_the_change_the_title_or_the_full_reason(self):
        self.make_flow(steps={'2': {'state': 'running', 'title': f'The {MARKER} story'}})
        self.add('--step', '2')
        changes.refuse(FLOW, 'c1', 'plan-check', f'task 3 has no {MARKER} test')
        self.assertEqual(len(self.shown()), 2)
        self.assertNotIn(MARKER, '\n'.join(self.shown()))


class Refuse(ChangeCase):
    """A later refusal: the class in the record and the full reason once in the flow log."""

    def test_the_full_reason_is_one_entry_of_the_flow_log(self):
        self.add('--step', '2')
        self.assertEqual(self.log(), [])
        changes.refuse(FLOW, 'c1', 'plan-check', 'task 3\n  has no test')
        found = changes.view(FLOW, 'c1')
        self.assertEqual((found['state'], found['reason']), ('refused', 'plan-check'))
        entry, = self.log()
        self.assertTrue(entry.pop('t'))
        self.assertEqual(entry, {
            'kind': 'change', 'by': 'autopilot', 'change': f'{FLOW}.c1', 'story': '2',
            'text': f'Change {FLOW}.c1 · Story 2 · refused: plan-check',
            'reason': 'task 3 has no test'})

    def test_each_story_of_a_flow_change_has_its_own_entry(self):
        self.add()
        for sid in ('2', '3'):
            changes.refuse(FLOW, 'c1', 'run-finished', 'the run ended', sid)
        self.assertEqual([entry['story'] for entry in self.log()], ['2', '3'])

    def test_a_kill_between_the_log_and_the_record_adds_no_second_entry(self):
        self.add('--step', '2')
        with mock.patch.object(changes, 'mark', side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            changes.refuse(FLOW, 'c1', 'lost-work', 'task 1 is gone')
        self.assertEqual(changes.view(FLOW, 'c1')['state'], 'recorded')  # still open
        changes.refuse(FLOW, 'c1', 'lost-work', 'task 1 is gone')
        self.assertEqual((len(self.log()), changes.view(FLOW, 'c1')['state']), (1, 'refused'))

    def test_a_bad_class_or_change_writes_nothing(self):
        self.add('--step', '2')
        for error, args in ((ValueError, ('c1', 'some text')),
                            (flows.FlowError, ('c9', 'lost-work'))):
            with self.subTest(args=args), self.assertRaises(error):
                changes.refuse(FLOW, *args, 'why')
        self.assertEqual((self.log(), len(changes.lines(FLOW))), ([], 1))


class Safety(ChangeCase):
    def test_the_mirror_lists_the_record_and_not_its_locks(self):
        self.assertIn(changes.RECORD, mirror.MIRRORED['flows'][1])
        self.assertNotIn(changes.LOCK, mirror.MIRRORED['flows'][1])

    def test_a_busy_lock_is_one_error_line(self):
        with common.file_lock(common.flow_dir(FLOW) / changes.LOCK), \
                mock.patch.object(common, 'LOCK_WAIT_S', 0):
            self.assertIn('still locked', self.refused_call())


if __name__ == '__main__':
    unittest.main()
