"""Rate-limit episodes: track them in the output, report their end, wait out a limit exit."""
import os
import time

from ..patterns import (
    DIAG_PREFIX_RE, HELP_LINE_RE, LIMIT_LINE_RE, LIMIT_WAIT_RE, ROUTER_SKIP_RE, STRONG_LIMIT_RE)
from .. import account
from ..common import log_decision, now
from ..timing import go_duration
from ..limits import parse_reset
from ..events import model_how, model_label


def episode_account(meta):
    """The account record of an episode: the one of the session, else the one of this process.

    An old session has no record. Its supervisor started from the environment of the chat, so
    the environment of this process still names the account it runs under.
    """
    return (meta or {}).get('account') or account.current()


class LimitMixin:
    """One rate-limit episode at a time, from the first limit line to the resumed work."""

    def new_limit(self):
        """A new rate-limit episode, with the model the step ran on when it started."""
        step = self.step or {}
        return {'since': now(), 'retries': 0, 'account': episode_account(self.meta),
                'before': model_label(step['model']) if step.get('model') else None}

    def scan_limit(self, line):
        """Track a rate-limit episode; True when the line belongs to one."""
        limit = self.state.get('limit')
        m = LIMIT_WAIT_RE.search(line)
        if m:
            self.limit_tail, self.limit_kept = 0, False
            wait_s = go_duration(m.group(3)) or 0
            # the router's quota line may have opened the episode: the first wait still counts
            first = not limit or not limit.get('retries')
            limit = limit or self.new_limit()
            limit.update({'pattern': m.group(1), 'tool': m.group(2), 'wait_s': wait_s,
                          'next_retry_at': now() + wait_s, 'handled_by': 'ralphex'})
            limit['retries'] += 1
            self.state['limit'] = limit
            if first:
                log_decision(self.sdir, kind='recovery', by='ralphex',
                             text=f"waiting on a {limit['tool']} rate limit, retrying every "
                                  f'{wait_s} s', reason=limit['pattern'])
            self.event('limit' if first else 'limit-retry', tool=limit['tool'],
                       pattern=limit['pattern'], wait_s=wait_s, retries=limit['retries'],
                       resets=limit.get('resets'))
            return True
        diag = DIAG_PREFIX_RE.search(line)
        # the runner wraps a diagnostic at the terminal width: "...subscription quota" /
        # "exhausted; routing provider was not called; child CLI was" / "not started"
        tail = bool(limit and self.limit_tail and line and not diag)
        self.limit_tail = self.limit_tail - 1 if tail else 0
        starts = STRONG_LIMIT_RE.search(line) or ROUTER_SKIP_RE.search(line) or (
            diag and LIMIT_LINE_RE.search(line))
        if starts or tail or (limit and LIMIT_LINE_RE.search(line)):
            self.limit_kept = False
            epoch, text = parse_reset(line)
            limit = limit or self.new_limit()
            limit['message'] = (f"{limit.get('message', '')} {line}" if tail else line)[:200]
            if text:
                limit.update({'resets': text, 'resets_at': epoch})
            self.state['limit'] = limit
            if diag:
                self.limit_tail = 3
            self.save()
            return True
        if HELP_LINE_RE.search(line):
            return True
        if limit and line and not self.limit_kept:
            return self.end_limit()
        return False

    def end_limit(self):
        """The episode is over: report how long it took and the model the work resumed on.

        False, so the line that ended it is still scanned as normal output."""
        limit = self.state.get('limit') or {}
        self.state['limit'] = None
        self.limit_tail = 0
        if not limit.get('retries'):
            return False  # a limit message without any wait: nothing to report
        minutes = round((now() - limit['since']) / 60)
        step = self.step or {}
        model = step.get('model')
        how = model_how(model, self.setup, step['phase'], step['section'],
                        step.get('selected')) if step else None
        label = model_label(model, how) if step else None
        on = ''
        if label:
            on = f' on {label}' + (f' ({how})' if how else '')
        before = limit.get('before')
        changed = bool(label and before and model and before != model_label(model))
        log_decision(self.sdir, kind='recovery', by='ralphex',
                     text=f'rate limit cleared after {minutes} min, work resumed{on}'
                          + (f' (was {before})' if changed else ''),
                     reason=limit.get('pattern'))
        extra = {}
        if step:
            title = (self.state.get('tasks') or {}).get('current_task') \
                if step['phase'] == 'implementing tasks' else None
            extra = {'section': step['section'], 'phase': step['phase'], 'model': model,
                     'how': how, **({'title': title} if title else {}),
                     **({'before': before} if changed else {})}
            self.record_resumed(step, model, how)
        self.event('limit-cleared', minutes=minutes, retries=limit.get('retries', 0), **extra)
        return False

    def record_resumed(self, step, model, how):
        """Keep the model a step resumed on after a limit in the report's steps and task log."""
        if not model:
            return
        steps = self.state.setdefault('steps', [])
        steps.append({'t': time.strftime('%H:%M:%S'), 'section': step['section'],
                      'phase': step['phase'], 'model': model_label(model, how), 'how': how,
                      'after': 'rate limit'})
        self.state['steps'] = steps[-300:]
        if step['phase'] != 'implementing tasks':
            return
        title = (self.state.get('tasks') or {}).get('current_task')
        entry = self.state['task_log'].get(title) if title else None
        if entry is not None and model_label(model) not in entry['models']:
            entry['models'].append(model_label(model))

    def restored_wait(self):
        """Seconds left of the limit wait that a lost supervisor had begun; 0 for none.

        Only a wait of autopilot counts: the runner keeps its own wait on a limit it handles."""
        limit = self.state.get('limit') or {}
        if not self.restored or limit.get('handled_by') != 'autopilot':
            return 0
        return max(0, (limit.get('next_retry_at') or 0) - now())

    def wait_restored_limit(self):
        """Before the first start: wait the rest of a restored limit wait, to the same retry time.

        A retry time in the past starts the runner at once. False when a stop arrived."""
        rest = self.restored_wait()
        if not rest:
            return True
        self.state['status'] = 'restarting'
        self.state['next_attempt_at'] = self.state['limit']['next_retry_at']
        self.save()
        return self.sleep_interruptible(rest)

    def wait_out_limit(self, err):
        """The CLI exited on a limit: wait for the reset and restart, or hand over."""
        limit = self.state.get('limit') or {'since': now(), 'retries': 0,
                                            'account': episode_account(self.meta)}
        default = int(os.environ.get('AUTOPILOT_LIMIT_WAIT', 900))
        longest = int(os.environ.get('AUTOPILOT_MAX_LIMIT_WAIT', 6 * 3600))
        margin = int(os.environ.get('AUTOPILOT_LIMIT_MIN', 60))
        resets_at = limit.get('resets_at')
        delay = max(margin, int(resets_at - now()) + margin) if resets_at else default
        if delay > longest:
            self.state['status'] = 'failed'
            self.state['limit'] = dict(limit, handled_by='agent')
            reason = (f"limit resets in {round(delay / 3600, 1)} h "
                      f"({limit.get('resets', 'unknown time')}): needs a decision")
            log_decision(self.sdir, kind='recovery', by='autopilot',
                         text='handed a long rate limit to the agent', reason=f'{err}; {reason}')
            self.event('failed', error=err, category='limit', reason=reason,
                       resets=limit.get('resets'), resets_in_s=delay)
            return False
        limit.update({'handled_by': 'autopilot', 'next_retry_at': now() + delay})
        limit['retries'] = limit.get('retries', 0) + 1
        self.state['limit'] = limit
        self.state['restarts'].append({'t': time.strftime('%H:%M:%S'), 'error': err,
                                       'category': 'limit', 'exit_code': self.state['exit_code']})
        log_decision(self.sdir, kind='recovery', by='autopilot',
                     text=f'waiting {delay} s for a rate limit, then restarting',
                     reason=f"{err}; resets {limit.get('resets', 'unknown')}")
        self.state['status'] = 'restarting'
        self.state['next_attempt_at'] = now() + delay
        self.event('limit', tool=limit.get('tool'), pattern=err, wait_s=delay,
                   resets=limit.get('resets'), handled_by='autopilot')
        return self.sleep_interruptible(delay)
