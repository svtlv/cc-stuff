"""Story 20: setup, preflight, the gate and the final check work the same in each agent host, and
with only one of `claude` and `codex` installed.

Every test uses temporary home, config and state folders and a PATH with placeholder programs.
No test starts a supervisor, a tool, a login check or a network call.
"""
import os
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import capabilities, gate, hostenv, procinfo, sessions  # noqa: E402
from test_autopilot_gate import DoctorCase  # noqa: E402
from test_autopilot_setupcheck import CheckCase  # noqa: E402

# the session variables of the host that runs the skills; an unknown host sets none of them
HOSTS = {'claude-code': {'CLAUDECODE': '1', 'CLAUDE_CODE_SESSION_ID': 'chat-1'},
         'codex': {'CODEX_THREAD_ID': 'thread-1'},
         'unknown': {}}
HOST_VARS = ('CLAUDECODE', 'CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID', 'CODEX_SANDBOX',
             'CODEX_SANDBOX_NETWORK_DISABLED', 'GEMINI_CLI', 'OPENCODE')
LOGIN = {'claude': 'claude auth login', 'codex': 'codex login'}
LOGGED_OUT = {'claude': capabilities.CLAUDE_LOGGED_OUT, 'codex': capabilities.CODEX_LOGGED_OUT}
OTHER = {'claude': 'codex', 'codex': 'claude'}

SKILLS = ROOT / 'autopilot/skills'
HOSTS_MD = SKILLS / 'autopilot/references/hosts.md'
SETUP_TEXTS = [SKILLS / 'autopilot-setup/SKILL.md',
               *sorted((SKILLS / 'autopilot-setup/references').glob('*.md')),
               SKILLS / 'autopilot/references/preflight.md']
HOST_TOOLS = re.compile(r'\b(AskUserQuestion|PushNotification|SendMessage|CronCreate|'
                        r'ScheduleWakeup|run_in_background)\b')
README = ROOT / 'autopilot/README.md'
FINAL_CHECK = SKILLS / 'autopilot-setup/references/final-check.md'
LIMITS = SKILLS / 'autopilot/references/limits.md'
DRIVER = SKILLS / 'autopilot/scripts/autopilot_driver'
# a command as only one host types it: `/autopilot-setup`, `/autopilot:autopilot`, `$autopilot-run`
ONE_HOST_COMMAND = re.compile(r'''(?<![^\s'"`(])(?:/autopilot:autopilot|[/$]autopilot)'''
                              r'''(?:-(?:setup|run|plan|design))?(?![\w/:-])''')


def become(case, host):
    """The environment of a chat in this host; the patch of the case restores it."""
    for name in HOST_VARS:
        os.environ.pop(name, None)
    os.environ.update(HOSTS[host])
    case.assertEqual(procinfo.detect_host()['name'], host)


class GateInEachHost(DoctorCase):
    def results(self):
        """{host: what the gate and `doctor` say} of the same repository."""
        found = {}
        for host in HOSTS:
            become(self, host)
            report = self.report()
            self.assertEqual(report['host']['name'], host)
            found[host] = (self.items(), report['setup_case'], report['setup_gate'])
        return found

    def same(self, found):
        for host in HOSTS:
            with self.subTest(host=host):
                self.assertEqual(found[host], found['unknown'])
        return found['unknown']

    def test_a_ready_repository_is_ready_in_each_host(self):
        self.routed(self.wrapper())
        required, case, report = self.same(self.results())
        self.assertEqual((required, report['required'], report['ready']), ([], [], True))
        self.assertNotEqual(case, 'new')
        for host in HOSTS:
            become(self, host)
            gate.require_ready(str(self.repo))  # it ends the command when an item is open

    def test_an_open_item_is_the_same_in_each_host(self):
        self.routed()
        self.write(self.tmp / 'agrouter/config', '')  # no key
        required, case, report = self.same(self.results())
        self.assertEqual([item['item'] for item in required], ['classifier_key'])
        self.assertEqual((case, report['ready']), ('new', False))


class FinalCheckInEachHost(CheckCase):
    def test_the_report_is_the_same_in_each_host(self):
        self.routed(self.wrapper())
        found = {}
        for host in HOSTS:
            become(self, host)
            report, _ = self.check()
            found[host] = (report['ready'], report['runner_path'], report['items'],
                           self.started())
        for host in HOSTS:
            with self.subTest(host=host):
                self.assertEqual(found[host], found['unknown'])
        self.assertTrue(found['unknown'][0])


class OneAgentOnly(CheckCase):
    """Each CLI alone: the gate passes with the configured agent or the Codex fallback, the other
    CLI is optional, and no check or run needs it."""

    def setups(self, name):
        """(label, executor) of each repository setup that the CLI name alone can run."""
        self.direct()
        yield 'no router', 'claude'
        self.routed(self.wrapper())
        yield 'routed', 'claude'
        if name == 'codex':
            self.direct('executor = codex\n')
            yield 'codex setup', 'codex'

    def ready_with(self, name, runs):
        """Check each setup with only the CLI name, then call runs(executor of the setup)."""
        other = OTHER[name]
        self.remove(other)
        for label, executor in self.setups(name):
            with self.subTest(setup=label):
                self.assertEqual(self.items(), [])
                report, items = self.check()
                self.assertTrue(report['ready'], items)
                self.assertEqual(self.state(items, f'agent:{name}'), (True, True))
                self.assertFalse(items[f'agent:{other}']['required'])
                self.assertNotIn(other, self.started())
                for item in items.values():
                    if item['required']:
                        self.assertNotIn(LOGIN[other], item['fix'] or '')
                runs(executor)

    def command(self, kind):
        keys, _ = sessions.new_command('runner', kind, 'docs/plans/x.md', [], str(self.repo),
                                       'a task', False)
        return keys['executor'], keys['argv']

    def test_only_claude(self):
        def runs(configured):
            executor, argv = self.command('run')
            self.assertEqual(executor, 'claude')
            self.assertNotIn('--codex', argv)
            self.assertIn('--external-review-tool=none', argv)  # no review needs Codex
            self.assertEqual(self.command('plan')[0], 'claude')

        self.ready_with('claude', runs)

    def test_only_codex(self):
        def runs(configured):
            for kind in ('plan', 'run'):
                executor, argv = self.command(kind)
                self.assertEqual(executor, 'codex')
                # the fallback of a Claude setup passes --codex; a Codex setup has it already
                self.assertEqual('--codex' in argv, configured == 'claude')
                self.assertNotIn('claude', ' '.join(argv))

        self.ready_with('codex', runs)


class OneAgentLoggedOut(DoctorCase):
    def test_the_fix_names_no_command_of_the_missing_cli(self):
        for name in ('claude', 'codex'):
            with self.subTest(only=name):
                other = OTHER[name]
                self.program(self.bin / name)
                self.remove(other)
                self.direct()
                self.logins = {name: (False, LOGGED_OUT[name]),
                               other: (False, f'{other} is not installed')}
                report = self.report()
                self.assertEqual(self.required(report), ['agent'])
                fix = report['setup_gate']['required'][0]['fix']
                self.assertIn(LOGIN[name], fix)
                self.assertNotIn(LOGIN[other], fix)

    def test_with_both_installed_the_fix_offers_both_logins(self):
        self.direct()
        self.logins = {name: (False, why) for name, why in LOGGED_OUT.items()}
        fix = self.report()['setup_gate']['required'][0]['fix']
        for command in LOGIN.values():
            self.assertIn(command, fix)


class TextsForEachHost(unittest.TestCase):
    def body(self, path):
        """The text without the frontmatter of a skill, as one line."""
        text = path.read_text(encoding='utf-8')
        if text.startswith('---'):
            text = text.split('---', 2)[2]
        return ' '.join(text.split())

    def test_each_host_tool_has_a_fallback_in_hosts_md(self):
        table = HOSTS_MD.read_text(encoding='utf-8').split('## Optional, With Fallbacks')[1]
        table = table.split('\n## ')[0]
        used = {name for path in SETUP_TEXTS for name in HOST_TOOLS.findall(self.body(path))}
        self.assertIn('AskUserQuestion', used)
        for name in used:
            with self.subTest(tool=name):
                self.assertIn(name, table)

    def test_a_sandbox_decides_by_capability_and_not_by_the_host_name(self):
        for path in SETUP_TEXTS:
            with self.subTest(file=path.name):
                self.assertNotRegex(self.body(path), r'\bIn Codex,|\bCodex needs network')
        for path in ('autopilot/references/preflight.md',
                     'autopilot-setup/references/final-check.md'):
            self.assertIn('In a host with a command sandbox', self.body(SKILLS / path))
        self.assertIn('`doctor`, `setup-check` and the build commands of setup',
                      self.body(HOSTS_MD))

    def test_no_command_or_advice_needs_one_agent(self):
        install = self.body(SKILLS / 'autopilot-setup/references/install.md')
        self.assertNotRegex(install, r'agrouter --cli (claude|codex)\b')
        final = self.body(SKILLS / 'autopilot-setup/references/final-check.md')
        self.assertIn('Advise a separate account for the chat and for the runner', final)
        self.assertIn('When the other agent is usable', final)

    def test_the_account_advice_fits_a_chat_of_either_agent(self):
        for path in (README, LIMITS, FINAL_CHECK):
            with self.subTest(file=path.name):
                text = self.body(path)
                self.assertRegex(text, r'(?i)a separate account for the chat and for the runner')
                self.assertIn('Codex under a Claude chat, Claude under a Codex chat', text)
                self.assertNotRegex(text, r'separate Claude account|[Uu]se Codex for the runner')

    def test_no_driver_text_gives_the_command_form_of_one_host(self):
        for form in ('run /autopilot-setup, or', 'type `$autopilot-run`', '/autopilot:autopilot'):
            self.assertRegex(form, ONE_HOST_COMMAND)
        for path in sorted(DRIVER.rglob('*.py')):
            with self.subTest(module=path.name):
                self.assertEqual(ONE_HOST_COMMAND.findall(path.read_text(encoding='utf-8')), [])

    def test_setup_gives_the_commands_of_each_host(self):
        starts = ('`/autopilot:autopilot-setup`', '`$autopilot-setup`',
                  '"use the autopilot-setup skill"')
        for path in (README, SKILLS / 'autopilot-setup/SKILL.md', FINAL_CHECK):
            for start in starts:
                with self.subTest(file=path.name, start=start):
                    self.assertIn(start, self.body(path))
        hosts = HOSTS_MD.read_text(encoding='utf-8').split('## Naming the Commands')[1]
        final = FINAL_CHECK.read_text(encoding='utf-8')
        for host in ('Claude Code (plugin)', 'Codex'):
            named = next(line for line in hosts.splitlines() if line.startswith(f'| {host} |'))
            row = next(line for line in final.splitlines() if line.startswith(f'| {host} |'))
            full, _, plan, run, setup = re.findall(r'`([^`]+)`', named)
            for command in (setup, f'{full} <task>', f'{plan} <task>', f'{run} <plan.md>'):
                with self.subTest(host=host, command=command):
                    self.assertIn(f'`{command}`', row)
        self.assertIn('"use the autopilot-run skill on <plan.md>"', self.body(FINAL_CHECK))
        self.assertIn('"use the autopilot-run skill on docs/plans/cache.md"', self.body(README))


class ReadmeSetup(unittest.TestCase):
    def section(self, heading):
        text = README.read_text(encoding='utf-8')
        body = text.split(f'\n{heading}\n', 1)[1]
        level = heading.split()[0]
        return ' '.join(re.split(rf'(?m)^#{{1,{len(level)}}} ', body)[0].split())

    def test_the_setup_section_has_each_part(self):
        setup = self.section('## Setup')
        for words in ('Setup always checks first', '**Classifier**', '"No router"', '**Tools**',
                      '**Key**', '**Notifications**', '**Final check**',
                      'one paid router decision', '"Setup is complete"',
                      '### The Gate for New Work', '### After a New Version',
                      '### The `PATH` of a Run'):
            with self.subTest(words=words):
                self.assertIn(words, setup)
        self.assertNotIn('with the option to continue anyway', setup)

    def test_only_new_work_waits(self):
        gate_text = self.section('### The Gate for New Work')
        self.assertIn('existing flow, resume, runner restart, story worker, recovery ─► no gate',
                      gate_text)
        self.assertIn('Waits, with no time limit', gate_text)
        self.assertIn('Offered; you can skip it', gate_text)

    def test_the_path_rule_names_the_folders_of_the_driver(self):
        rule = self.section('### The `PATH` of a Run')
        for name, home, sub in hostenv.SESSION_ROOTS:
            with self.subTest(folder=name):
                self.assertIn(f'below `{name}/{sub}` (default `~/{home}/{sub}`)', rule)
        self.assertIn('`bin` beside a `session.json`', rule)

    def test_a_repository_with_no_router_gets_the_host_default_for_a_subagent(self):
        row = next(line for line in README.read_text(encoding='utf-8').splitlines()
                   if line.startswith('| Which model runs each subagent |'))
        self.assertIn('"No router" gets the host default too, with no agrouter call', row)


if __name__ == '__main__':
    unittest.main()
