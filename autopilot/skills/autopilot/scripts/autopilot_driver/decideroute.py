"""The route of each decision model start: which model and effort it gets (Story 9).

`decide.new_start` asks `route_start` once for each start, before it reserves the session id:

    route_start(rec, info)
        no router in the repository ──► source `rule`: the host default, no brief, no call, no line
        a secret in the brief ────────► source `default`, fail `secret`: no call
        same job + same brief as an earlier start that agrouter decided ──► that route, `reused`
        else ───────────────────────► `routing.route_decision` (role `decider`): agrouter decides
                                      (`agrouter`) or fails (`default` and a fail class)

The brief (`decidebrief.compose`) goes to `decisions/<id>/brief.md`. The event text goes to
`decisions/<id>/event.txt` at the first start, because a retry composes the brief again and the
caller text is gone by then. The job file stays as it was: the route changes the flags of the
command only (`decide.command_for`), never the job bytes.

Reuse (open question 11 of the epic): only a retry of the same decision with the same `job_sha` and
the same `brief_sha` takes the route of an earlier start, and only when that start has source
`agrouter`. A failed (`default`) or `rule` route is never reused, so a failure asks agrouter again.
There is no cache between decisions.

A failed route is no failure of the flow: the model starts with the host default. The owner chat
gets one fixed `⚠` line (`warning_line`, through `wake.deliver`) and the flow log one `note`. The
line holds the flow id, the event kind and the fail class only, never repository or agrouter text.
`warned` in the start record is saved before the line goes out, so a kill never sends two lines.

`start_rows` reads the routed starts of a flow for the report.

Layer: below `decide`, above `decidebrief` and `routing`. It imports neither `decide` nor
`sessions`: the caller passes the record.
"""
import re
from pathlib import Path

from . import common, decidebrief, decidejob, routing, wake

BRIEF_FILE = 'brief.md'   # the routed brief, beside job.md
EVENT_FILE = 'event.txt'  # the bounded event text, beside job.md
ID_RE = re.compile(r'd[0-9]+')
# the fields of a route that a start record keeps
ROUTE_KEYS = ('host', 'model', 'effort', 'source', 'reason', 'fail', 'brief_sha', 'job_sha',
              'reused')
SOURCE_AGROUTER, SOURCE_DEFAULT, SOURCE_RULE = 'agrouter', 'default', 'rule'
FAIL_SECRET = 'secret'
FAIL_ERROR = routing.FAIL_ERROR
SECRET_REASON = 'the brief holds a secret: agrouter was not called'
UNROUTED_REASON = 'the start has no route (it began before decision starts were routed)'
BRIEF_REASON = 'the brief could not be built or written: agrouter was not called'


def brief_file(rec):
    """The path of the routed brief of the decision `rec`."""
    return Path(rec['job']).parent / BRIEF_FILE


def event_file(rec):
    """The path of the saved event text of the decision `rec`."""
    return Path(rec['job']).parent / EVENT_FILE


def save_event(rec, text):
    """Keep the bounded event text for the briefs of a retry. Call it after the secret check."""
    common.atomic_write(event_file(rec), decidejob.bounded(text or ''))


def event_text(rec):
    """The saved event text, or '' when the file is gone."""
    try:
        return event_file(rec).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ''


def failed_route(host, fail, reason, job_sha=None):
    """A route that never reached agrouter: the host default and the class of the failure."""
    return {'host': host, 'model': None, 'effort': None, 'source': SOURCE_DEFAULT,
            'reason': reason, 'fail': fail, 'brief_sha': None, 'job_sha': job_sha,
            'reused': False}


def reusable(rec, host, brief_sha):
    """The newest earlier start of the decision that agrouter decided for the same job and brief,
    as a route that is `reused`; None when there is none."""
    for begun in reversed(rec.get('starts') or []):
        if begun.get('source') == SOURCE_AGROUTER and begun.get('host') == host \
                and begun.get('job_sha') == rec.get('job_sha') \
                and begun.get('brief_sha') == brief_sha:
            return {**{key: begun.get(key) for key in ROUTE_KEYS}, 'reused': True,
                    'fail': None}
    return None


def route_start(rec, info, host=None):
    """The route of the next start of the decision `rec` of the flow `info` for the executor
    `host` that will launch it: a dict with the keys of ROUTE_KEYS. It always returns one (a
    failure gives the host default and a `fail` class). It writes the brief file of a routed
    start. Without `host` the executor of the last command of `rec` is used."""
    host = host or (rec.get('command') or {}).get('executor') or 'claude'
    route_type = decidejob.EVENTS[rec['event']].route
    repo = rec['folder']
    brief = brief_file(rec)
    if not routing.uses_router(repo):  # no brief and no call: the repository has no router
        found = routing.route_decision(route_type, brief, host, repo)
        return {**found, 'host': host, 'brief_sha': None, 'job_sha': rec.get('job_sha'),
                'reused': False}
    try:
        text, brief_sha = decidebrief.compose(rec, info, event_text(rec))
        common.atomic_write(brief, text)
    except decidebrief.BriefError as exc:  # a secret: nothing is stored, nothing is sent
        return failed_route(host, exc.fail, SECRET_REASON, rec.get('job_sha'))
    except OSError:
        return failed_route(host, FAIL_ERROR, BRIEF_REASON, rec.get('job_sha'))
    earlier = reusable(rec, host, brief_sha)
    if earlier:
        return earlier
    found = routing.route_decision(route_type, brief, host, repo)
    return {**found, 'host': host, 'brief_sha': brief_sha, 'job_sha': rec.get('job_sha'),
            'reused': False}


def start_fields(route):
    """The route keys of a start record, and the `warned` mark of a failed route. The mark is
    saved before the line goes out."""
    return {**{key: route.get(key) for key in ROUTE_KEYS}, 'warned': bool(route.get('fail'))}


def warning_line(rec, fail):
    """The fixed `⚠` line for the owner chat: ids and the fail class only."""
    return (f"⚠ autopilot: flow {rec['flow']}: the decision model of {rec['ref']} "
            f"({rec['event']}) starts with the host default model, because its route failed "
            f"({fail}).")


def announce(rec, begun, info):
    """After a start record is saved: the one `⚠` line and the flow log note of a failed route.
    The line goes out when the wake mode is not `off` and the flow id is plain. A start with no
    failed route does nothing."""
    if not begun.get('warned'):
        return False
    common.log_decision(
        common.flow_dir(rec['flow']), kind='note', by='autopilot', decision=rec['ref'],
        text=f"the route of decision {rec['ref']} ({rec['event']}) failed: the model starts "
             f"with the host default",
        reason=f"{begun.get('fail')}: {begun.get('reason')}")
    if wake.wake_mode() != 'off' and common.FLOW_ID_RE.fullmatch(rec['flow']):
        line = warning_line(rec, begun.get('fail'))
        wake.deliver(info, line, line)
    return True


def start_rows(flow):
    """One row for each routed start of the flow, in time order (time, decision, event, story,
    session, host, model, effort, source, reason, reused). A start that never launched has no
    row. A launched start with no route (an earlier record) is a `default` row."""
    root = common.flow_dir(flow) / 'decisions'
    rows = []
    for folder in sorted(root.iterdir()) if root.is_dir() else ():
        rec = common.read_json(folder / 'decision.json', {})
        if not (ID_RE.fullmatch(folder.name) and isinstance(rec, dict)):
            continue
        for begun in rec.get('starts') or []:
            # a start of before Story 9 has a session and no route: it ran with the host default
            if isinstance(begun, dict) and (begun.get('source') or begun.get('session')):
                if not begun.get('source'):
                    begun = {**begun, 'source': SOURCE_DEFAULT, 'reason': UNROUTED_REASON}
                rows.append({'time': begun.get('time'), 'decision': rec.get('ref'),
                             'event': rec.get('event'), 'story': rec.get('story'),
                             'session': begun.get('session'), 'host': begun.get('host'),
                             'model': begun.get('model'), 'effort': begun.get('effort'),
                             'source': begun.get('source'), 'reason': begun.get('reason'),
                             'reused': bool(begun.get('reused'))})
    return sorted(rows, key=lambda row: (row['time'] or 0, row['decision'] or ''))
