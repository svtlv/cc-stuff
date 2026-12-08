"""The story worker: the plugin agent with a prompt cache of 1 hour, and who starts as it.

Only a worker with the role `story <id>` uses the agent. The brief of `flow recover` names it,
and the references say what each host does.
"""
import json
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
import temp_home  # noqa: E402,F401  (a temporary HOME, before the driver)

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / 'autopilot'
AGENT = PLUGIN / 'agents/story-worker.md'
sys.path.insert(0, str(PLUGIN / 'skills/autopilot/scripts'))
from autopilot_driver import flows, recoverbrief, recovertext  # noqa: E402
from test_autopilot_recover import Recover  # noqa: E402

NAME = 'autopilot:story-worker'
LINE = f'agent type: {NAME} (Claude Code; another host starts a general worker)'


def agent_file():
    """(the frontmatter lines, the body) of the agent definition."""
    head, front, body = AGENT.read_text(encoding='utf-8').split('---\n', 2)
    assert not head, 'the file starts with its frontmatter'
    return front.rstrip('\n').split('\n'), body


class AgentDefinition(unittest.TestCase):
    def test_it_has_a_name_a_description_and_the_cache_time_only(self):
        front, _ = agent_file()
        keys = [line.partition(':')[0] for line in front if not line.startswith(' ')]
        self.assertEqual(keys, ['name', 'description', 'experimental'])  # no model, no tools
        # the nested field counts: a flat `cacheTtl` has no effect
        self.assertEqual(front[-2:], ['experimental:', '  cacheTtl: 1h'])

    def test_the_description_is_one_plain_yaml_value(self):
        description = agent_file()[0][1].partition(': ')[2]
        self.assertIn('role `story <id>`', description)
        for mark in (': ', ' #'):  # YAML would cut the value there, or not read the file
            self.assertNotIn(mark, description)

    def test_the_driver_names_this_agent_of_this_plugin(self):
        manifest = json.loads((PLUGIN / '.claude-plugin/plugin.json').read_text(encoding='utf-8'))
        name = agent_file()[0][0].partition(': ')[2]
        self.assertEqual(name, AGENT.stem)
        self.assertEqual((recoverbrief.STORY_AGENT, f"{manifest['name']}:{name}"), (NAME, NAME))

    def test_the_body_sends_the_worker_to_its_rules(self):
        body = ' '.join(agent_file()[1].split())
        self.assertIn('`references/worker.md`', body)
        self.assertIn('Never talk to the user', body)


class Briefs(Recover):
    """The brief of a story worker names the agent. No other brief does."""

    def story_flow(self):
        """An epic where only story 1 has work."""
        flow = self.epic()
        self.story(flow, '2', 'failed')
        return flow

    def planning(self, flow):
        self.story(flow, '1', 'planning', worktree=str(self.repo), branch='story-1')

    def named(self, flow, **expected):
        item = self.one(flow)
        self.check(item, **expected)
        self.assertEqual(item['brief']['agent_type'], NAME)
        self.assertEqual(item['brief']['text'].splitlines()[1], LINE)
        self.assertIn(f'     {LINE}', recovertext.recover_text(self.recover(flow)))

    def general(self, flow, role):
        item = self.one(flow)
        self.assertEqual(item['brief']['role'], role)
        self.assertNotIn('agent_type', item['brief'])
        text = recovertext.recover_text(self.recover(flow))
        self.assertNotIn('agent type', text)
        self.assertNotIn(NAME, text)

    def test_a_new_story_worker(self):
        self.named(self.story_flow(), action='new-worker', worker='story-1')

    def test_a_story_worker_in_place_of_a_lost_one(self):
        flow = self.story_flow()
        self.planning(flow)
        self.claim(flow, 'story-1', 'plan', '1')
        self.named(flow, action='new-worker', worker='story-1-r1')

    def test_a_story_worker_that_lives(self):
        flow = self.story_flow()
        self.planning(flow)
        self.claim(flow, 'story-1', 'plan', '1', lost=False)
        self.named(flow, action='continue', worker='story-1')

    def test_the_simple_worker_stays_general(self):
        self.general(self.simple(), 'simple')

    def test_the_design_worker_stays_general(self):
        flow = flows.start_flow('complex', 'build the digest platform', str(self.repo))['flow']
        self.general(flow, 'design')

    def test_the_final_worker_stays_general(self):
        self.general(self.epic('1', '2', '3'), 'final')


class Documents(unittest.TestCase):
    def section(self, name, heading):
        """The text under a heading, to the next heading of its level or above, in one line."""
        path = PLUGIN / 'skills/autopilot/references' / name
        body = path.read_text(encoding='utf-8').partition(f'\n{heading}\n')[2]
        self.assertTrue(body, f'{name} has no {heading!r}')
        level = len(heading) - len(heading.lstrip('#'))
        return ' '.join(re.split(rf'\n#{{1,{level}}} ', body)[0].split())

    def test_the_orchestrator_starts_a_story_worker_as_the_agent(self):
        body = self.section('orchestrator.md', '### The Story Worker Agent')
        for words in ('only a worker with the role `story <id>`', f'`{NAME}`', '`subagent_type`',
                      'the `model` and `effort` of `route-agent`',
                      'The `simple`, `design` and `final` workers are general workers',
                      '`agent type` line'):
            with self.subTest(words=words):
                self.assertIn(words, body)
        self.assertIn('`agent type` line', self.section('orchestrator.md', '## Restart a Worker'))

    def test_the_hosts_reference_has_a_path_for_every_host(self):
        body = self.section('hosts.md', '## Optional, With Fallbacks')
        row = body.partition(f'| Plugin agent `{NAME}`')[2]
        self.assertIn('A general worker with the same brief, in Codex and in every other host', row)
        self.assertIn('`subagentPromptCacheTtl`', body)


if __name__ == '__main__':
    unittest.main()
