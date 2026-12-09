"""The pause of a run whose Claude or Codex login stopped working.

A restart cannot help such a run, so the pause spends none. It ends when the user answers the
login question, or when the login status says that the login works again (loginwait.renewed):
then the same runner command starts again and goes on at its step. A stop, a switch of the chat
account and a lost worktree end the pause with no new runner of this supervisor.

A session of a flow asks the one question of its tool and account in the queue of the flow. A
session of no flow with flow.json shows the same text as its own prompt, with no time limit.

`state.json` `login` is `{tool, since, first, qid}`, set while the pause lasts: `first` is the
status at its start, which the next supervisor of a lost one keeps (restore.py).
"""
import contextlib
import os
import time

from .. import common, loginwait
from ..common import log_decision, now
from ..flows import load_flow, STOP_STATES
from ..wake import notify, wake_mode

CHECK_S = float(os.environ.get('AUTOPILOT_LOGIN_CHECK_S', 60))  # from one status check to the next
POLL_S = 0.5
ANSWERED, RENEWED = 'answer', 'status'  # how a pause ends with a new runner


class LoginMixin:
    """Pause on a login that stopped working, ask once, and go on when it works again."""

    def wait_out_login(self, tool, note=None):
        """The runner failed on the login of `tool`: pause. True to start the runner again.

        note: why no other tool takes the work over, for the decision log.
        """
        first = loginwait.status(tool, self.meta)
        self.state['login'] = {'tool': tool, 'since': now(), 'first': first, 'qid': None}
        self.state.update({'status': 'restarting', 'waiting': None, 'next_attempt_at': None})
        self.save()
        log_decision(self.sdir, kind='recovery', by='autopilot',
                     text=f'paused the run: the {tool} login does not work; no restart is used',
                     reason=note or 'a restart cannot help')
        # from the script: the chat can have the same login problem
        if (self.meta.get('wake') or wake_mode()) != 'off':
            notify('autopilot', f'A run is paused: the {tool} login does not work. Run '
                   f"{loginwait.command_text(tool, self.meta.get('account'))}, then answer "
                   'autopilot.')
        self.ask_login()
        return self.login_pause()

    def wait_restored_login(self):
        """Before the first start: go on with the pause of a lost supervisor. True to start."""
        login = self.state.get('login')
        if not login:
            return True
        self.state['status'] = 'restarting'
        self.save()
        flow, qid = self.login_flow(), login.get('qid')
        answered = login.get('answered') or bool(
            flow and qid and loginwait.answered(flow, qid) == 'answered')
        if not answered:
            self.ask_login()
        return self.login_pause()

    def login_flow(self):
        """The flow whose queue takes the login question, or None."""
        flow = self.meta.get('flow')
        return flow if load_flow(flow) is not None else None

    def ask_login(self):
        """Ask the user once: in the queue of the flow, else with an own prompt."""
        login, flow = self.state['login'], self.login_flow()
        tool, record = login['tool'], self.meta.get('account')

        def keep(qid):
            login['qid'] = qid
            self.save()
        qid = None
        if flow:
            try:
                qid = loginwait.ask(flow, tool, record, keep)
            except (ValueError, common.LockTimeout) as exc:  # the prompt takes its place
                self.event('error', line=f'could not add the login question: {exc}')
        self.event('login', tool=tool, command=loginwait.command_text(tool, record), qid=qid)
        if qid:
            return
        prompt = {'kind': 'text', 'prompt': loginwait.question_text(tool, record), 'login': tool,
                  'asked_at': now(), 'deadline': None, 'remind_at': None, 'reminded': False}
        with self.state_lock:  # the id is the seq of the prompt's own event (handle_prompt)
            login['qid'] = None
            prompt['id'] = self.state['seq'] + 1
            self.state['waiting'] = prompt
            self.state['status'] = 'waiting'
            self.event('waiting', prompt=prompt)

    def login_answered(self, msg):
        """The answer to the own login prompt: nothing goes to a runner, the pause ends."""
        waiting = self.state['waiting']
        log_decision(self.sdir, kind='answer', by=msg.get('by', 'user'), prompt='text',
                     question=waiting.get('prompt'), answer=msg.get('summary'),
                     reason=msg.get('reason'))
        self.state['login']['answered'] = True
        self.state.update({'waiting': None, 'status': 'restarting', 'answered_at': now()})
        self.event('answered', summary=msg.get('summary'), by=msg.get('by', 'user'))
        return True

    def login_pause(self):
        """Wait until the login works again: True to start the runner, False when this
        supervisor starts no new one (a stop, a switch of the account, a loss)."""
        checked = now()
        while True:
            over = self.login_question_over()
            if not over and now() - checked >= CHECK_S:
                over = RENEWED if self.login_renewed() else None
                checked = now()
            if self.check_loss():
                self.leave_login('its run cannot go on')
                return False
            # last, so a stop or a switch that came meanwhile wins: no runner starts then
            self.process_inbox()
            if self.stop_requested:
                self.leave_login('its run is stopped')
                self.state['status'] = 'stopped'
                self.report_stop(self.state.get('stopped_after'))
                return False
            if self.switching:
                self.leave_login('its session moves to another account')
                return False
            if over:
                return self.end_login(over)
            self.check_wake()
            time.sleep(POLL_S)

    def login_question_over(self):
        """ANSWERED when the user answered; None while the question waits. A question that is
        gone with no answer comes again, unless the flow stops."""
        login, flow = self.state['login'], self.login_flow()
        if login.get('answered'):
            return ANSWERED
        if not (flow and login.get('qid')):
            return None
        found = loginwait.answered(flow, login['qid'])
        if found == 'answered':
            return ANSWERED
        if found and load_flow(flow).get('state') not in STOP_STATES:
            self.ask_login()
        return None

    def login_renewed(self):
        """True when the status says that the login works again. The first status that can be
        read is the one to compare with."""
        login = self.state['login']
        found = loginwait.status(login['tool'], self.meta)
        if login.get('first') is None:
            login['first'] = found
            self.save()
            return False
        return loginwait.renewed(login['first'], found, now())

    def end_login(self, how):
        """The pause is over: take the question back, say it, and go on at the same step."""
        login = self.state['login']
        self.leave_login('the login works again')
        self.state['status'] = 'running'
        log_decision(self.sdir, kind='recovery', by='autopilot',
                     text=f"continued the run after the {login['tool']} login pause",
                     reason='the user answered' if how == ANSWERED else 'the login works again')
        self.event('login-restored', tool=login['tool'], how=how,
                   minutes=round((now() - login['since']) / 60))
        return True

    def leave_login(self, why):
        """This session waits no longer: its own prompt goes, and the question of the flow too
        when no other session waits for it."""
        login = self.state.pop('login', None) or {}
        if (self.state.get('waiting') or {}).get('login'):
            self.state.update({'waiting': None, 'status': 'restarting'})
        with contextlib.suppress(OSError, ValueError):  # a lost folder or a busy queue
            self.save()
            flow = self.login_flow()
            if flow and login.get('qid'):
                loginwait.release(flow, login['qid'], self.sdir.name, why)
