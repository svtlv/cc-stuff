"""The wait of a run whose CLI lost its network.

A restart cannot help such a run, so the wait spends none. It pauses, checks the network, and
starts the same runner command again when the check passes: the runner goes on at its step. The
check can be wrong, so the runner also gets a try each TRY_S. After LONGEST_WAIT_S the run is
`failed` with the category `network`. A stop, a switch of the chat account and a lost worktree end
the wait with no new runner of this supervisor.

`state.json` `network` is `{tool, since, slept, pauses, done, started}`, from the first network
error until the work makes progress or the CLI gets an answer of its API (`note_progress`). So a
runner that starts and fails again on the network goes on with the same wait: one event `network`,
one 24-hour limit. `slept` is the time
that the machine slept in the pauses: it does not count. The next supervisor of a lost one keeps
the record (restore.py).
"""
from .. import netwait
from ..common import clean_line, log_decision, now
from ..patterns import SECTION_RE

FIRST_PAUSE_S, LONGEST_PAUSE_S = 30, 5 * 60
TRY_S = 30 * 60
LONGEST_WAIT_S = 24 * 3600
SLEEP_S = 120  # a pause that takes this much longer: the machine slept
# the events that show progress; a second section of one attempt shows it too. A usage limit, a
# refused login and a prompt show that the API answers: their waits are no part of the 24 hours
PROGRESS = ('task-done', 'task-waiting', 'commit', 'done', 'limit', 'login', 'waiting')


def too_long(record):
    return now() - record['since'] - record['slept'] >= LONGEST_WAIT_S


class NetworkMixin:
    """Wait for the network, with no restart spent, and go on when it is back."""

    def wait_out_network(self, tool):
        """The runner failed because the CLI of `tool` lost its network: wait. True to start the
        runner again."""
        done = (self.state.get('tasks') or {}).get('done')
        record = self.state.get('network')
        if record and record['done'] != done:
            self.end_network()  # boxes were ticked since then: this is another loss
            record = None
        self.state['status'] = 'restarting'
        if record:
            record['tool'] = tool
            if too_long(record):
                return self.give_up_network()
        else:
            self.state['network'] = {'tool': tool, 'since': now(), 'slept': 0, 'pauses': 0,
                                     'done': done, 'started': None}
            log_decision(self.sdir, kind='recovery', by='autopilot',
                         text='waiting for the network; no restart is used',
                         reason=netwait.error_text(tool))
            self.event('network', tool=tool)
        return self.network_pause()

    def wait_restored_network(self):
        """Before the first start: go on with the wait of a lost supervisor. True to start."""
        record = self.state.get('network')
        if not record:
            return True
        if netwait.online(netwait.api_url(record['tool'])):
            record['started'] = now()
            return True
        self.state['status'] = 'restarting'
        return self.network_pause()

    def network_pause(self):
        """Pause until the runner gets its next try: True to start it, False when this supervisor
        starts no new one (the end of the wait, a stop, a switch of the account, a loss)."""
        record, tried = self.state['network'], now()
        while True:
            delay = min(FIRST_PAUSE_S * 2 ** record['pauses'], LONGEST_PAUSE_S)
            began = now()
            self.state['next_attempt_at'] = began + delay
            self.save()
            if not self.sleep_interruptible(delay):
                return False
            slept = now() - began - delay
            if slept > SLEEP_S:  # the machine is awake again: the network can be back soon
                record.update(slept=record['slept'] + slept, pauses=0)
                tried = now()
            else:
                record['pauses'] += 1
            if netwait.online(netwait.api_url(record['tool'])):
                break
            if too_long(record):
                return self.give_up_network()
            if now() - tried >= TRY_S:
                break
        record['started'] = now()
        self.save()
        return True

    def give_up_network(self):
        """The wait took too long: the run failed. False."""
        error = netwait.error_text(self.state['network']['tool'])
        reason = f'no network for {LONGEST_WAIT_S // 3600} hours'
        self.state.update(status='failed', last_error=error)
        log_decision(self.sdir, kind='recovery', by='autopilot',
                     text=f'stopped waiting for the network: {reason}', reason=error)
        self.event('failed', error=error, category='network', reason=reason)
        return False

    def note_progress(self, kind):
        """An event of this kind comes now: the wait is over when it shows progress."""
        if kind == 'section':  # the first section of an attempt starts with no network too
            found = [1 for line in self.buf.splitlines() if SECTION_RE.match(clean_line(line))]
            if len(found) < 2:
                return
        elif kind not in PROGRESS:
            return
        self.end_network()

    def end_network(self):
        """The network is back and the work goes on: say it once."""
        with self.state_lock:  # the output reader can get here too
            record = self.state.pop('network', None)
        if not record:
            return
        minutes = round(((record['started'] or now()) - record['since']) / 60)
        log_decision(self.sdir, kind='recovery', by='autopilot',
                     text='continued the run after the lost network',
                     reason=f'the network is back after {minutes} min')
        self.event('network-restored', tool=record['tool'], minutes=minutes)
