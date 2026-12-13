"""The run of a decision model: one attempt of a headless `claude -p` or `codex exec` (Story 10).

A session of kind `decide` (decidelaunch) runs no ralphex runner. `SupervisorCore.run` gives it to
`run_decide`: one start with no restart loop and no prompt scan. The model reads its job file and
writes its result file; its output goes to output.log. While it runs, the supervisor reads the
inbox (a stop, an account switch) and runs the loss checks, and it stops the model after
`timeout_s` of the meta.

    exit code 0     done
    other end       failed, with fixed error text: `exit code N`, `timeout` or `start failed`;
                    never a line of the model
    a stop          stopped
    a switch        no end status: the account switch starts the session again (restore.py)

The events are `decision-start` and `decision-end`: routine in `grouped`, no line for the owner
chat. The model gets the real state folder: it runs the driver commands of its job on the state
of the flow, which `runner_env` hides from a ralphex runner.
"""
import subprocess
import sys
import time

from .. import common, decidejob, hostenv
from ..common import command_kwargs, now


def decision_timeout(meta):
    """The time limit of one start, in seconds: `timeout_s` of the meta, else the default."""
    try:
        value = float(meta.get('timeout_s') or 0)
    except (TypeError, ValueError):
        value = 0
    return value if value > 0 else float(decidejob.START_TIMEOUT_S)


class DecisionMixin:
    """The one attempt of a decision model."""

    def decide_env(self):
        """The environment of the model: no host session variable and no session of this
        supervisor, with the real state folder."""
        env = hostenv.clean_env()
        env['AUTOPILOT_STATE_DIR'] = str(common.state_root())
        env.pop('AUTOPILOT_SESSION', None)
        env.update(NO_COLOR='1', PYTHONUTF8='1', AUTOPILOT_PYTHON=sys.executable)
        return env

    def start_decision(self):
        """Start the model with no input; False when it cannot start."""
        kwargs = {} if common.WINDOWS else {'start_new_session': True}
        if common.WINDOWS:  # no console window: a closed window would stop the model
            kwargs['creationflags'] = subprocess.CREATE_NEW_PROCESS_GROUP | common.CREATE_NO_WINDOW
        self.log.write(f"\n===== autopilot decision model "
                       f"{time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
        self.log.flush()
        # marked before the start: a kill before the pid is saved makes a resume look for it
        self.state.update(attempt=1, child_pid=None, child_token=None, spawning=True)
        self.save()
        try:
            self.proc = subprocess.Popen(
                **command_kwargs(list(self.meta['argv'])), cwd=self.meta['repo'],
                env=self.decide_env(), stdin=subprocess.DEVNULL, stdout=self.log,
                stderr=subprocess.STDOUT, **kwargs)
        except OSError:
            self.state['spawning'] = False
            return False
        self.state.update(child_pid=self.proc.pid, spawning=False, status='running',
                          child_token=common.process_token(self.proc.pid))
        self.save()  # at once: a kill from here on leaves a recorded child that a resume stops
        return True

    def run_decide(self):
        """One attempt of the decision model, to its end status."""
        if not self.start_decision():
            return self.end_decision('failed', 'start failed')
        self.event('decision-start', decision=self.meta.get('decision'), attempt=1)
        deadline, timed_out = now() + decision_timeout(self.meta), False
        while self.proc.poll() is None:
            if self.check_loss():
                break
            self.process_inbox()  # a stop or a switch stops the model (kill_child)
            if self.stop_requested or self.switching:
                break
            if now() >= deadline:
                timed_out = True
                self.kill_child()
                break
            time.sleep(0.2)
        self.kill_child()  # a loss, a stop or a switch: the model must not run on
        rc = self.proc.poll()
        if self.check_loss(force=True, ended=rc == 0):
            return None  # survive reported the loss
        self.state['exit_code'] = rc
        if self.stop_requested:
            return self.end_decision('stopped', None)
        if self.switching:
            return None  # no end status: the session starts again on the new account
        if timed_out or rc is None:
            return self.end_decision('failed', 'timeout')
        if rc == 0:
            return self.end_decision('done', None)
        return self.end_decision('failed', f'exit code {rc}')

    def end_decision(self, status, error):
        """Write the end status and the `decision-end` event (fixed text only)."""
        self.state.update(status=status, waiting=None, ended=now())
        if error:
            self.state['last_error'] = error
        self.event('decision-end', decision=self.meta.get('decision'), status=status,
                   **({'error': error} if error else {}))
