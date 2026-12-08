"""A killed watchdog, with real processes: a supervisor is killed at work, then the watchdog that
restarts its session is killed too. The next watchdog must leave one new session and one counted
restart. A watchdog process here does one check, for a temporary state folder."""
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (no state mirror and no watchdog job in tests)
from autopilot_driver import common, guard, watchdog  # noqa: E402
import test_autopilot_resume_kill as resume_kill  # noqa: E402

RUN = ('watchdog', 'run', '--once')


class KilledWatchdog(resume_kill.SupervisorKilled):

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(resume_kill.kill, 'STALE_S', 0)  # a watchdog waits for no lock
        patcher.start()
        self.addCleanup(patcher.stop)

    def lost_run(self):
        """The folder of a run whose supervisor was killed, old enough for the watchdog."""
        old = self.run_plan()
        self.at(old, 'task-start', task=1)
        self.kill_supervisor(old)
        meta = common.read_json(old / 'session.json')
        common.write_json(old / 'session.json',
                          dict(meta, created=meta['created'] - watchdog.START_GRACE_S))
        return old

    def restarts(self, *folders):
        return [guard.read(folder)['restarts'] for folder in folders]

    def new_one(self, old):
        """The folder of the one other session: two of one second have names in any order."""
        [new] = [folder for folder in self.folders() if folder != old]
        return new

    def assert_one_restart(self, old):
        """One new session goes on with the work of old, and the restart counts once."""
        new = self.new_one(old)
        self.runs_again(old, new, orphan=True)
        event = self.at(new, 'supervisor-restarted')
        self.assertEqual((event['old'], event['new']), (old.name, new.name))
        self.at(new, 'restored')
        self.started_twice(old, new)
        self.assertEqual(self.restarts(old, new), [1, 1])

    def test_before_the_resume(self):
        old = self.lost_run()
        self.run_killed(RUN, 'watchdog.restart.decided', cwd=self.repo, env=self.env)
        self.assertEqual((self.folders(), self.restarts(old)), ([old], [1]))
        for lock in (old / guard.MOVE_LOCK, self.state / 'watchdog' / 'run.lock'):
            self.assertTrue(lock.exists(), lock)
        self.assertEqual(self.cli(*RUN), {'ended': watchdog.ONCE})
        self.assert_one_restart(old)
        self.assert_state_sound()

    def test_after_the_resume(self):
        old = self.lost_run()
        self.run_killed(RUN, 'watchdog.restart.done', cwd=self.repo, env=self.env)
        self.assertEqual(self.cli(*RUN), {'ended': watchdog.ONCE})
        self.assert_one_restart(old)
        looks_after = self.cli('watchdog', 'status')['sessions']
        self.assertEqual(list(looks_after), [self.new_one(old).name])


if __name__ == '__main__':
    unittest.main()
