"""Autopilot Story 10: the job file and the result file of a decision model (`decidejob`), and the
headless command of each host row (`hostenv.headless_of`). Story 9 adds the route type of each event
(`Event.route`) and the model and effort flags of each host row (`hostenv.model_args`)."""
import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import decidejob  # noqa: E402
from autopilot_driver.decidejob import ResultError, parse_result, secret_in  # noqa: E402

SUBJECTS = {
    'design-prompt': ('session', 'prompt'), 'plan-prompt': ('session', 'prompt'),
    'review-choice': ('session', 'prompt'), 'design-format': ('file',),
    'run-failed': ('story', 'session'), 'ci-failed': ('story', 'pr'),
    'merge-conflict': ('story',), 'plan-change': ('story', 'file'),
}


def job(text='the event text', rules=(), event='plan-prompt', subject=None):
    subject = subject or {'session': 'ap-1', 'prompt': '3'}
    return decidejob.build_job('d1', 'flow-1', event, subject, text, list(rules),
                               '/state/flows/flow-1/decisions/d1/result.json')


class BoundsTest(unittest.TestCase):
    def test_a_long_text_keeps_its_head_and_its_tail(self):
        text = 'H' * 9000 + 'M' * 2000 + 'T' * 9000
        out = decidejob.bounded(text)
        head, marker, tail = out.split('\n')
        self.assertEqual(len(head) + len(tail), decidejob.TEXT_LIMIT)
        self.assertTrue(text.startswith(head))
        self.assertTrue(text.endswith(tail))
        self.assertIn(str(len(text) - decidejob.TEXT_LIMIT), marker)
        self.assertNotIn('M', out)


class JobTest(unittest.TestCase):
    def test_a_clean_job_has_no_secret(self):
        self.assertIsNone(secret_in(job(rules=['answer | Which token limit? | 2'])))
        for event in SKILL_EVENTS:
            with self.subTest(event=event):
                self.assertIsNone(secret_in(job(event=event, subject=subject_of(event))))


DESIGN_EVENTS = ('design-prompt', 'design-format')
STORY_EVENTS = ('plan-prompt', 'review-choice', 'run-failed', 'plan-change',  # Stories 11, 13
                'ci-failed', 'merge-conflict')  # Story 12
SKILL_EVENTS = DESIGN_EVENTS + STORY_EVENTS


def subject_of(event):
    return {key: 'ap-1' if key == 'session' else '3' for key in SUBJECTS[event]}


class SkillTextTest(unittest.TestCase):
    """Story 4: the job of `design-prompt` and `design-format` names the decision-model text.
    Story 11: so does the job of `plan-prompt`, `review-choice` and `run-failed`. Story 13: and
    the job of `plan-change`. Story 12: and the job of `ci-failed` and `merge-conflict`."""

    def setUp(self):
        patcher = unittest.mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in decidejob.ROOT_VARS:
            os.environ.pop(name, None)

    def test_a_missing_reference_fails_the_job_build(self):
        empty = Path(tempfile.mkdtemp(prefix='ap-skill-'))
        with unittest.mock.patch.object(decidejob, 'plugin_roots', lambda: [empty]):
            for event in SKILL_EVENTS:
                with self.subTest(event=event), \
                        self.assertRaises(decidejob.JobError) as caught:
                    job(event=event, subject=subject_of(event))
                self.assertEqual(caught.exception.reason, 'no-skill')
            # each event has the skill text now: no event builds without the reference


class SecretTest(unittest.TestCase):
    def test_a_secret_argument_refuses(self):
        for text in ('claude_args = --api-key=sk-abc123', 'run with --api_key "s3cr3t value"',
                     "--apikey 'x'"):
            with self.subTest(text=text):
                self.assertEqual(secret_in(text), 'secret-arg')

    def test_a_secret_line_refuses(self):
        for text in ('api_key = sk-123', 'notify_smtp_password: hunter22',
                     'line one\n  - GITHUB_TOKEN=ghp_abc', '# client_secret = "xyz"',
                     'notify_webhook_urls = https://hooks.example/abc', 'token: abc'):
            with self.subTest(text=text):
                self.assertEqual(secret_in(text), 'secret-line')

    def test_a_masked_value_passes(self):
        for text in ('api_key = <set>', 'notify_smtp_password: ***', 'token = [hidden]',
                     'secret: [REDACTED]', 'password =', '--api-key=<set>',
                     'bytes_per_token = 4', 'the token limit was hit'):
            with self.subTest(text=text):
                self.assertIsNone(secret_in(text))

    def test_a_known_secret_value_refuses_in_each_form(self):
        secret = 'ab/cd+ef:gh'
        for form in (secret, 'ab%2Fcd%2Bef%3Agh', base64.b64encode(secret.encode()).decode()):
            with self.subTest(form=form):
                self.assertEqual(secret_in(f'the log said {form} here', [secret]),
                                 'secret-value')
        self.assertIsNone(secret_in('nothing here', [secret]))

    def test_a_short_known_value_is_not_looked_for(self):
        self.assertIsNone(secret_in('the value is true', ['true']))

    def test_known_secrets_reads_the_runner_configs(self):
        home = tempfile.mkdtemp(prefix='ap-decision-job-')
        repo = Path(tempfile.mkdtemp(prefix='ap-decision-repo-'))
        Path(home, 'config').write_text(
            'notify_telegram_token = 12345:AAbbCCddEEff\n'
            'claude_args = exec claude --api-key=sk-route-key9 -- --verbose\n'
            'executor = claude\n', encoding='utf-8')
        (repo / '.ralphex').mkdir()
        (repo / '.ralphex/config').write_text('notify_smtp_password = "pw-local-77"\n',
                                              encoding='utf-8')
        with unittest.mock.patch.dict(os.environ, {'RALPHEX_CONFIG_DIR': home}):
            found = decidejob.known_secrets(repo)
            self.assertIsNone(secret_in('a text', found))
            for value in ('12345:AAbbCCddEEff', 'AAbbCCddEEff', 'sk-route-key9', 'pw-local-77'):
                with self.subTest(value=value):
                    self.assertIn(value, found)
                    self.assertEqual(secret_in(f'x {value} y', found), 'secret-value')
            self.assertNotIn('claude', found)

    def test_a_plain_word_of_a_webhook_path_is_no_secret(self):
        home = tempfile.mkdtemp(prefix='ap-decision-job-')
        url = 'https://hooks.slack.com/services/T0AB12CD/B0CD34EF/XyZtoken12345678'
        Path(home, 'config').write_text(f'notify_webhook_urls = {url}\n', encoding='utf-8')
        with unittest.mock.patch.dict(os.environ, {'RALPHEX_CONFIG_DIR': home}):
            found = decidejob.known_secrets(None)
        self.assertNotIn('services', found)
        self.assertIsNone(secret_in('restart the services of the app', found))
        for value in (url, 'T0AB12CD', 'B0CD34EF', 'XyZtoken12345678'):
            with self.subTest(value=value):
                self.assertEqual(secret_in(f'x {value} y', found), 'secret-value')

    def test_known_secrets_skips_an_unreadable_config(self):
        home = tempfile.mkdtemp(prefix='ap-decision-job-')
        os.mkdir(os.path.join(home, 'config'))  # a folder, not a config file
        with unittest.mock.patch.dict(os.environ, {'RALPHEX_CONFIG_DIR': home}):
            self.assertEqual(decidejob.known_secrets(None), [])


class ResultTest(unittest.TestCase):
    def test_each_wrong_result_is_refused_with_its_class(self):
        good = {'outcome': 'fixed', 'summary': 'done'}
        cases = {
            'size': json.dumps(dict(good, summary='x' * 5000)),
            'encoding': b'{"outcome": "fixed", "summary": "\xff"}',
            'not-json': '{"outcome": "fixed", "summary": "done"',
            'not-object': '[{"outcome": "fixed", "summary": "done"}]',
            'duplicate-key': '{"outcome": "fixed", "outcome": "asked", "summary": "s"}',
            'keys': json.dumps(dict(good, extra=1)),
            'outcome': json.dumps(dict(good, outcome='done')),
            'summary': json.dumps(dict(good, summary='two\nlines')),
            'qid': json.dumps({'outcome': 'asked', 'summary': 's'}),
        }
        for reason, text in cases.items():
            with self.subTest(reason=reason):
                with self.assertRaises(ResultError) as caught:
                    parse_result(text)
                self.assertEqual(caught.exception.reason, reason)
                self.assertEqual(str(caught.exception), reason)

    def test_more_wrong_forms(self):
        cases = [
            ('not-json', '{"outcome": "fixed", "summary": NaN}'),
            ('not-json', '{"outcome": "fixed", "summary": "s", "qid": Infinity}'),
            ('not-json', '{"outcome": "fixed", "summary": "s"} {}'),
            ('not-json', ''),
            ('keys', '{"outcome": "fixed"}'),
            ('keys', '{"summary": "s"}'),
            ('outcome', '{"outcome": ["fixed"], "summary": "s"}'),
            ('summary', '{"outcome": "fixed", "summary": ""}'),
            ('summary', '{"outcome": "fixed", "summary": "   "}'),
            ('summary', '{"outcome": "fixed", "summary": 5}'),
            ('summary', json.dumps({'outcome': 'fixed', 'summary': 'x' * 201})),
            ('summary', json.dumps({'outcome': 'fixed', 'summary': 'a b'})),
            ('qid', '{"outcome": "fixed", "summary": "s", "qid": "flow-1.q1"}'),
            ('qid', '{"outcome": "asked", "summary": "s", "qid": ""}'),
            ('qid', '{"outcome": "asked", "summary": "s", "qid": 3}'),
            ('qid', '{"outcome": "asked", "summary": "s", "qid": "a b"}'),
            ('qid', '{"outcome": "asked", "summary": "s", "qid": "flow-1.q3\\n"}'),
        ]
        for reason, text in cases:
            with self.subTest(text=text):
                with self.assertRaises(ResultError) as caught:
                    parse_result(text)
                self.assertEqual(caught.exception.reason, reason)


if __name__ == '__main__':
    unittest.main()
