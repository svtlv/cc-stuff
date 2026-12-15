"""The decision model of a flow event: the start, the retry and the driver question (Story 10).

A caller starts a decision model for one event of a flow with `start`, then calls `advance` until
the decision is `settled`:

    start(flow, event, text, subject) ──► decisions/<id>/: job.md, decision.json, one session
    advance(ref) ──► running | lost (fix: AP resume <session>) | checking | settled
                       └─ the session ended: the strict read of result.json, the check of the
                          outcome against the real state (`decidecheck`): a state that is not
                          final yet (the CI of a fix runs) is `checking` until an advance finds
                          it final (one check each `ciwait.POLL_S`, at most `decidejob.CHECK_WAIT_S`
                          after the end of the model); a failed check settles `gave-up` (no
                          question when `decidecheck.NO_QUESTION` has the reason); a missing, wrong
                          or `gave-up` result gets one retry with the same job bytes, else
                          `gave-up` with one question; a session that the user stopped: no retry

The folder `<flow_dir>/decisions/<id>/` holds `job.md` (the driver writes it once), `out/result.json`
(the model) and `decision.json` (the driver: id, flow, event, story, subject, state, starts,
job_sha, file_sha, outcome, summary, qid, check, driver_question). The id is `d<N>`, counted
under the lock of the decisions folder. `ref` (`<flow>.d<N>`) names it outside the flow, and it
is the target and the `decision` of each session, so two flows of one repository never share a
target.

Rules:
- A flow in `flows.QUIET_STATES` gets no model. `start` checks it first and makes no record.
  `sessions.launch_supervisor` and `questions.add` reopen a done flow, so the check runs again right
  before each `launch_reserved` call and each `questions.add` call: a quiet flow then settles
  `gave-up` with no launch and no question. The window that stays is the time inside
  `launch_supervisor`; the flow lock of the launch covers it.
- The rights are the ones of a ralphex agent, never wider (open question 17): for Claude only the
  permission flags of the effective `claude_args` (`claude_rights`), for Codex `--sandbox <work>` of
  `capabilities.sandbox_modes`. A read-only Codex sandbox cannot write the result: the start fails
  with the reason class `sandbox`. Both hosts get `--add-dir <decision folder>/out`: with narrow
  rights only that folder, so the model cannot write `decision.json` or `job.md`. Wide rights
  (skipped permissions, a sandbox with full access) do not give this guard. The read of the result
  opens a regular file only (no link, no FIFO) and reads at most `RESULT_BYTES + 1`.
- The model runs in the folder of the event (`folder_of`): the repository of the subject session,
  else the worktree of the story, else the flow repository; the first that is a Git root.
- A start launches a reserved session id that the record holds first, so a rerun after a kill starts
  no second session. A failed start counts as a start. No CLI, a secret in the job, the sandbox, no
  folder, a missing skill text (`no-skill`) and the flow budget (`MAX_FLOW_STARTS`) settle at once,
  with no retry.
- The model summary goes to the flow log only (by `decision-model`). The driver question has fixed
  text with ids only. `wake.deliver` gets one line only: the `⚠` line of a failed route
  (`decideroute.announce`; fixed text, the flow id, the event kind, the fail class).
- Each start is routed (Story 9) in `new_start` (`decideroute.route_start`), and the command gets
  the flags of the route (`command_for`). The route is in the saved start record before any launch.
"""
import contextlib
import hashlib
import io
import json
import os
import re
from pathlib import Path

from . import (
    capabilities, ciwait, common, decidecheck, decidejob, decidelaunch, decideroute, docsconfig,
    flows, gate, guard, hostenv, questions, routing, sessions, simplestory)
from .timing import load_policy

DRIVER = 'driver'               # the sender of the driver question
QUESTION_KEY = decidejob.QUESTION_KEY  # its decision key: a critical question
OPTIONS = ['Stop the story', 'Try the decision again']
# the reason classes that end a decision at once: a retry cannot change them, or the user stopped
# the model (`AP stop`)
NO_RETRY = ('no-cli', 'secret', 'sandbox', 'no-folder', 'no-skill', 'budget', 'job-changed',
            'interrupted', 'session-stopped')
SUBJECT_KEYS = ('session', 'prompt', 'file', 'story', 'pr', 'review')
REF_RE = re.compile(r'(?P<flow>[A-Za-z0-9][A-Za-z0-9._-]*)\.(?P<id>d[0-9]+)')
ID_RE = re.compile(r'd([0-9]+)')
SKIP_FLAG = '--dangerously-skip-permissions'
SKIP_RE = re.compile(r'(?<!\S)--dangerously-skip-permissions(?!\S)')
MODE_RE = re.compile(r'''(?<!\S)--permission-mode(?:=|\s+)(["']?)([A-Za-z]+)\1(?!\S)''')
DETAIL_CHARS = 300
OUT_DIR = decidelaunch.OUT_DIR  # the folder of a decision that the model may write: result.json


class DecisionError(ValueError):
    """A wrong call: an unknown flow, event or decision, or a missing subject key."""


def ref_of(flow, did):
    return f'{flow}.{did}'


def parse_ref(ref):
    """(flow, id) of a decision ref `<flow>.d<N>`."""
    match = REF_RE.fullmatch(ref or '')
    if not match:
        raise DecisionError(f'bad decision id {ref!r}: it looks like <flow>.d<N>')
    return match['flow'], match['id']


def decisions_dir(flow):
    return common.flow_dir(flow) / 'decisions'


def folder(flow, did):
    return decisions_dir(flow) / did


def result_file(flow, did):
    """The result file of the model: the only file in the one folder it may write."""
    return folder(flow, did) / OUT_DIR / 'result.json'


def read_record(flow, did):
    path = folder(flow, did) / 'decision.json'
    if not path.exists():
        common.on_missing(common.flow_dir(flow))  # a lost state folder: the mirror brings it back
    rec = common.read_json(path)
    if not isinstance(rec, dict):
        raise DecisionError(f'unknown decision: {ref_of(flow, did)}')
    return rec


def save(rec):
    common.write_json(folder(rec['flow'], rec['id']) / 'decision.json', rec)


def record_lock(flow, did):
    """The lock of one decision: one start or advance at a time."""
    return common.file_lock(folder(flow, did) / 'decision.lock')


def log(rec, **entry):
    common.log_decision(common.flow_dir(rec['flow']), decision=rec['ref'], **entry)


def flow_quiet(flow):
    """True when the flow starts no model now: stopping, stopped or done (or gone)."""
    info = flows.load_flow(flow)
    return info is None or info.get('state') in flows.QUIET_STATES


def subject_of(event, subject):
    """The subject of the event: each key that it needs, in one line, and the other known keys
    that the caller gives. DecisionError for an unknown event or a missing key."""
    spec = decidejob.EVENTS.get(event)
    if spec is None:
        raise DecisionError(f"unknown event {event!r}: use {', '.join(decidejob.EVENTS)}")
    out = {key: common.one_line((subject or {}).get(key)) for key in SUBJECT_KEYS}
    out['story'] = flows.step_id(out['story']) if out['story'] else out['story']
    missing = [key for key in spec.subject if not out[key]]
    if missing:
        raise DecisionError(f"the event {event} needs {', '.join('--' + k for k in missing)}")
    return {key: value for key, value in out.items() if value}


def session_files(sid):
    """(session.json, state.json) of a session id, as `decidecheck.session_files`. A missing
    session.json asks the state mirror first: a lost state folder is no unknown session."""
    if sid and common.FLOW_ID_RE.fullmatch(sid):
        sdir = common.state_root() / 'sessions' / sid
        if not (sdir / 'session.json').exists():
            common.on_missing(sdir)  # a lost state folder: the mirror brings it back
    return decidecheck.session_files(sid)


def git_root_of(path):
    """path when it is the top folder of a Git checkout, else None."""
    if not path or not Path(path).is_dir():
        return None
    path = str(Path(path).resolve())
    return path if common.git_root(path) == path else None


def folder_of(flow, subject, info=None):
    """The folder where the model of the event runs, or None: the first Git root of the
    repository of the subject session, `simplestory.worktree_of` the story and the flow's own."""
    info = (flows.load_flow(flow) or {}) if info is None else info
    candidates = []
    meta = session_files(subject.get('session'))[0]
    if meta.get('flow') == flow:
        candidates.append(meta.get('repo'))
    candidates.append(simplestory.worktree_of(info, subject.get('story')))
    candidates.append(info.get('repo'))
    return next(filter(None, map(git_root_of, candidates)), None)


@contextlib.contextmanager
def in_folder(path):
    """Change to path for the block, and back after it."""
    old = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


def claude_rights(claude_args):
    """The permission flags of an effective claude_args: `--dangerously-skip-permissions` and
    `--permission-mode <value>`, nothing else. The `--doc` values of agrouter's part (before
    ' -- ') never count; a value with no separator is read whole."""
    head, tail = docsconfig.router_split(claude_args)
    text = f'{docsconfig.DOC_ARG_RE.sub(" ", head)} {tail or ""}'
    rights = [SKIP_FLAG] if SKIP_RE.search(text) else []
    modes = MODE_RE.findall(text)
    return rights + (['--permission-mode', modes[-1][1]] if modes else [])


def find_program(name, repo):
    """The file of name on the PATH of a clean environment, or None (`routing.find_program`)."""
    return routing.find_program(name, repo)


def executor_of(workdir):
    """The executor that the next start in workdir uses (the same read as `command_for`)."""
    return gate.effective_config(workdir, ()).get('executor') or 'claude'


def command_for(workdir, job_path, result_dir, route=None):
    """(command keys of the session, None) or (None, reason class) for a model in workdir.

    The prompt goes before `--add-dir`: `claude --add-dir` takes a list and would read a later
    prompt as a folder. For Codex the options end with `--` and the prompt comes last.

    route (`decideroute.route_start`) adds the flags of its model and effort (`hostenv.model_args`),
    after the rights. A route of another host adds nothing: the host decides.
    """
    cfg = gate.effective_config(workdir, ())
    executor = cfg.get('executor') or 'claude'
    headless = hostenv.headless_of(executor)
    program = find_program(headless[0], workdir) if headless else None
    if not program:
        return None, 'no-cli'
    prompt = decidejob.prompt_for(job_path)
    routed = route and route.get('host') == executor
    flags = hostenv.model_args(executor, route.get('model'), route.get('effort')) if routed else []
    if executor == 'codex':
        work = capabilities.sandbox_modes(cfg)[1]
        if work is None:  # read-only: the model cannot write result.json
            return None, 'sandbox'
        rights = ['--sandbox', work]
        argv = [program, *headless[1:], *rights, '--add-dir', str(result_dir), *flags, '--',
                prompt]
    else:
        rights = claude_rights(cfg.get('claude_args'))
        argv = [program, *headless[1:], prompt, *rights, '--add-dir', str(result_dir), *flags]
    return {'argv': argv, 'cli_args': rights, 'executor': executor,
            'runner_command': headless[0], 'policy': load_policy()}, None


def flow_starts(flow):
    """The decision starts of the flow so far, of every decision."""
    root = decisions_dir(flow)
    records = (common.read_json(d / 'decision.json', {}) for d in root.iterdir()
               if ID_RE.fullmatch(d.name)) if root.is_dir() else ()
    return sum(len(r.get('starts') or []) for r in records if isinstance(r, dict))


def new_record(flow, event, subject, timeout):
    """The record of a new decision, with the next id of the flow (under the ids lock)."""
    root = common.make_dirs(decisions_dir(flow))
    with common.file_lock(root / 'ids.lock'):
        numbers = [int(m[1]) for m in (ID_RE.fullmatch(d.name) for d in root.iterdir()) if m]
        did = f'd{max(numbers, default=0) + 1}'
        common.make_dirs(root / did)
        rec = {'id': did, 'ref': ref_of(flow, did), 'flow': flow, 'event': event,
               'story': subject.get('story'), 'subject': subject, 'state': 'starting',
               'created': common.now(), 'timeout_s': timeout,
               'job': str(root / did / 'job.md'), 'job_sha': None, 'folder': None,
               'command': None, 'starts': [], 'outcome': None, 'summary': None, 'qid': None,
               'file_sha': None, 'check': None, 'problem': None, 'driver_question': None}
        save(rec)
    return rec


def start(flow, event, text, subject, timeout=None):
    """Start a decision model for one event of the flow; the record (`view`), or None for a
    quiet flow (no record and no model). DecisionError for a wrong call."""
    info = flows.load_flow(flow)
    if info is None:
        raise DecisionError(f'unknown flow: {flow}')
    subject = subject_of(event, subject)
    try:
        timeout = decidejob.START_TIMEOUT_S if timeout is None else int(timeout)
    except (TypeError, ValueError):
        timeout = 0
    if timeout <= 0:
        raise DecisionError('the time limit must be a number of seconds over 0')
    if flow_quiet(flow):
        return None
    rec = new_record(flow, event, subject, timeout)
    with record_lock(flow, rec['id']):
        first_start(rec, text, info)
    return view(rec)


def first_start(rec, text, info):
    """Write the job and launch the first start, or settle at once (see NO_RETRY)."""
    flow = rec['flow']
    if flow_starts(flow) >= decidejob.MAX_FLOW_STARTS:
        return settle(rec, 'gave-up', 'budget')
    workdir = folder_of(flow, rec['subject'], info)
    if workdir is None:
        return failed_start(rec, 'no-folder')
    job_path = Path(rec['job'])
    rules = decidejob.flow_rules(flow)
    out = result_file(flow, rec['id'])
    try:
        job = decidejob.build_job(rec['ref'], flow, rec['event'], rec['subject'], text or '',
                                  rules, str(out))
    except decidejob.JobError as exc:  # no job without its rules: `no-skill`
        return failed_start(rec, exc.reason)
    known = set(decidejob.known_secrets(workdir)) | set(decidejob.known_secrets(info.get('repo')))
    # a known value only in the parts from outside: a part of a webhook path (`autopilot`) is
    # also in the paths of the fixed job text
    outside = '\n'.join([text or '', *rules, *rec['subject'].values()])
    if decidejob.secret_in(job) or decidejob.secret_in(outside, sorted(known)):
        return failed_start(rec, 'secret')  # the text is stored nowhere
    raw = job.encode('utf-8')
    common.atomic_write(job_path, raw)
    decideroute.save_event(rec, text)  # after the secret check: a retry composes its brief from it
    common.make_dirs(out.parent)
    command, problem = command_for(workdir, job_path, out.parent)
    rec.update(job_sha=hashlib.sha256(raw).hexdigest(), folder=workdir, command=command)
    rec['file_sha'] = decidecheck.file_sha(rec)  # plan-change: the plan before the model
    if problem:
        return failed_start(rec, problem)
    new_start(rec)
    return None


def failed_start(rec, problem):
    """A start that never launched: it counts as a start, and the decision settles."""
    rec['starts'].append({'session': None, 'time': common.now(), 'end': common.now(),
                          'problem': problem})
    log(rec, kind='note', by='autopilot', text=f"the start of decision {rec['ref']} failed",
        reason=problem)
    return settle(rec, 'gave-up', problem)


def new_start(rec):
    """Route a start, reserve a session id in the record, then launch it: the one place that
    routes (Story 9). The order is a kill rule:

        1 route (the brief, a reuse or one agrouter call) and the command with its flags
        2 reserve the session id
        3 append the start record (route, `brief_sha`, `warned`) and keep the command
        4 save    a kill before this leaves no start: `step` settles `interrupted`
        5 the flow log entry and the `⚠` line of a failed route (a kill before it loses both;
          the start record still holds the reason)
        6 launch  a kill after step 4: a rerun launches this id with the stored command
    """
    info = flows.load_flow(rec['flow']) or {}
    # the executor of the config now, not the one of the last start: a retry may have changed it
    route = decideroute.route_start(rec, info, executor_of(rec['folder']))
    command, problem = command_for(rec['folder'], Path(rec['job']),
                                   result_file(rec['flow'], rec['id']).parent, route)
    if problem:
        return failed_start(rec, problem)
    sid = sessions.new_session_id(decidelaunch.KIND)
    begun = {'session': sid, 'time': common.now(), 'end': None, 'problem': None,
             **decideroute.start_fields(route)}
    rec['starts'].append(begun)
    rec.update(command=command, state='starting')
    save(rec)  # first: a rerun after a kill launches this id and no second session
    log(rec, kind='note', by='autopilot',
        text=f"started decision {rec['ref']} ({rec['event']}) as session {sid}",
        reason=f"start {len(rec['starts'])} of {decidejob.MAX_STARTS}")
    decideroute.announce(rec, begun, info)
    launch(rec)


def error_of(out):
    """The error line that common.die printed, in one bounded line."""
    for line in reversed(out.getvalue().splitlines()):
        with contextlib.suppress(ValueError, TypeError, AttributeError):
            return common.one_line(json.loads(line).get('error'))[:DETAIL_CHARS]
    return 'the launch ended with no error line'


def launch(rec):
    """Launch the reserved session of the newest start, in the folder of the event. A flow that
    became quiet gets no launch and settles with no question. A busy lock keeps the start open:
    the next advance launches the same id."""
    begun = rec['starts'][-1]
    if flow_quiet(rec['flow']):  # right before the launch: launch_supervisor reopens a done flow
        begun.update(end=common.now(), problem='quiet')
        return settle(rec, 'gave-up', 'quiet')
    extra = {'command': rec['command'], 'decision': rec['ref'], 'job': rec['job'],
             'story': rec.get('story'), 'timeout_s': rec['timeout_s']}
    # the one folder the model may write: also after a restore from the mirror, which brings
    # back the files only
    common.make_dirs(result_file(rec['flow'], rec['id']).parent)
    out = io.StringIO()
    try:
        with in_folder(rec['folder']), contextlib.redirect_stdout(out):
            sessions.launch_reserved(begun['session'], decidelaunch.KIND, rec['ref'],
                                     list(rec['command'].get('cli_args') or []), 0, rec['flow'],
                                     extra)
    except common.LockTimeout:
        return None
    except (SystemExit, OSError) as exc:
        detail = error_of(out) if isinstance(exc, SystemExit) else type(exc).__name__
        begun.update(end=common.now(), problem='launch', detail=detail)
        save(rec)
        log(rec, kind='note', by='autopilot', text=f"the start of decision {rec['ref']} failed",
            reason=f'launch: {detail}')
        return after_end(rec, 'launch')
    rec['state'] = 'running'
    save(rec)
    return None


def advance(ref):
    """Move the decision one step on and return its view. It is idempotent: a settled decision
    stays as it is, a live session gives `running` and a lost one `lost` (fix: AP resume)."""
    flow, did = parse_ref(ref)
    rec = read_record(flow, did)
    if rec.get('state') == 'settled':
        return view(rec)
    with record_lock(flow, did):
        rec = read_record(flow, did)
        step(rec)
    return view(rec)


def step(rec):
    state = rec.get('state')
    if state == 'settled':
        return None
    if state == 'asking':  # a kill came between the settle and the question
        return ask(rec)
    if not rec.get('starts'):  # a kill stopped the first start before its launch
        return settle(rec, 'gave-up', 'interrupted')
    begun = rec['starts'][-1]
    if begun.get('problem'):  # it ended before a model ran, and the retry did not start
        return after_end(rec, begun['problem'])
    meta, st = session_files(begun['session'])
    if not meta or (st.get('status') == 'starting' and not st.get('pid')):
        return launch(rec)  # a launch that a kill or a busy lock stopped: the same id
    sid = guard.newest(begun['session'])  # also a session that resumes it
    st = session_files(sid)[1]
    if st.get('status') in sessions.ENDED:
        return ended(rec, begun, sid, st['status'])
    lost = sessions.session_lost(st)
    begun['newest'] = sid
    rec.update(state='lost' if lost else 'running', fix=f'AP resume {sid}' if lost else None)
    save(rec)
    return None


def read_result(rec):
    """(result, None) of result.json, or (None, reason class)."""
    path = result_file(rec['flow'], rec['id'])
    try:
        raw = decidejob.read_plain(path)
        common.on_written(path, raw)  # the model wrote it with no state hook: mirror it now
        return decidejob.parse_result(raw), None
    except FileNotFoundError:
        return None, 'no-result'
    except OSError:
        return None, 'unreadable'
    except decidejob.ResultError as exc:
        return None, exc.reason


def summary_line(rec, summary):
    """The model summary for the flow log; a summary with a secret is not kept."""
    known = decidejob.known_secrets(rec.get('folder'))
    return '[a summary with a secret is not kept]' \
        if decidejob.secret_in(summary, known) else summary


def ended(rec, begun, sid, status):
    """The session of the newest start ended: read and check its result, or retry."""
    if rec.get('state') == 'checking' and common.now() - (rec.get('checked') or 0) < ciwait.POLL_S:
        return None  # a check can be a lookup of the host: no more of them than in the CI wait
    begun.update(end=begun.get('end') or common.now(), status=status, newest=sid)
    result, problem = read_result(rec)
    if result is None:
        if problem == 'no-result' and status != 'done':
            problem = f'session-{status}'
        return after_end(rec, problem)
    if rec.get('state') != 'checking':  # a check again logs the summary no second time
        summary = summary_line(rec, result['summary'])
        log(rec, kind='note', by='decision-model', text=summary, reason=result['outcome'])
        rec['summary'] = summary
    if result['outcome'] == 'gave-up':
        return after_end(rec, 'gave-up')
    ok, why = decidecheck.check(rec, result)  # the real state, never the model text
    rec['check'] = 'ok' if ok else why
    if why in decidecheck.NOT_FINAL and common.now() - begun['end'] < decidejob.CHECK_WAIT_S:
        rec.update(state='checking', fix=None, checked=common.now())  # the CI of a fix runs
        save(rec)
        return None
    if not ok:
        return settle(rec, 'gave-up', why)
    rec['qid'] = result['qid']
    return settle(rec, result['outcome'])


def after_end(rec, problem):
    """A start ended with no usable result: one retry with the same job bytes when the starts,
    the flow and its budget allow it, else the decision settles `gave-up`."""
    begun = rec['starts'][-1]
    begun['problem'] = problem
    if problem in NO_RETRY or len(rec['starts']) >= decidejob.MAX_STARTS:
        return settle(rec, 'gave-up', problem)
    if flow_quiet(rec['flow']):
        return settle(rec, 'gave-up', problem)
    if flow_starts(rec['flow']) >= decidejob.MAX_FLOW_STARTS:
        return settle(rec, 'gave-up', 'budget')
    job = Path(rec['job'])
    try:
        same = hashlib.sha256(job.read_bytes()).hexdigest() == rec.get('job_sha')
    except OSError:
        same = False
    if not same:
        return settle(rec, 'gave-up', 'job-changed')
    result = result_file(rec['flow'], rec['id'])
    try:
        if result.exists():
            common.on_removed(result)
            result.unlink()
    except OSError:  # a result that stays would be read again: no retry
        return settle(rec, 'gave-up', problem)
    rec['summary'] = None
    drop_questions(rec, 'the decision model starts again')
    new_start(rec)
    return None


def drop_questions(rec, why):
    """Cancel the open questions that the model of this decision added (`--from decision-<ref>`):
    no worker reads their answers. A retry asks again; a decision that gave up has the driver
    question."""
    try:
        questions.cancel(rec['flow'], why, sender=f"decision-{rec['ref']}")
    except (questions.QuestionError, flows.FlowError, OSError) as exc:
        log(rec, kind='note', by='autopilot',
            text=f"the model questions of decision {rec['ref']} stay open",
            reason=type(exc).__name__)


def settle(rec, outcome, problem=None):
    """Record and log the outcome. `gave-up` cancels the model questions and adds the driver
    question (not in a quiet flow, nor for a `decidecheck.NO_QUESTION` problem)."""
    rec.update(outcome=outcome, problem=problem, fix=None,
               state='asking' if outcome == 'gave-up' else 'settled')
    save(rec)
    log(rec, kind='decision', by='autopilot',
        text=f"decision {rec['ref']} ({rec['event']}) settled: {outcome}",
        reason=problem or f"the driver checked the {outcome} outcome")
    if outcome == 'gave-up':
        return ask(rec)
    return None


def question_text(rec):
    """The fixed text of the driver question: the ids only, never model or repository text."""
    sid = rec.get('story')  # the ref names the flow, so the virtual story needs no name
    story = f', story {sid}' if sid and sid != simplestory.SIMPLE_ID else ''
    return (f"The decision model found no answer for decision {rec['ref']} "
            f"(event {rec['event']}{story}). Stop the story, or try the decision again?")


def asked_before(rec):
    """The qid of the driver question of this decision in the queue, or None."""
    text = question_text(rec)
    for q in flows.flow_questions(rec['flow']):
        if q.get('from') == DRIVER and q.get('question') == text:
            return q['qid']
    return None


def ask(rec):
    """Cancel the open questions of the model, add the one driver question of a decision that
    gave up, then settle it."""
    drop_questions(rec, 'the decision model gave up')
    qid = asked_before(rec)
    if qid is None and not decidejob.draft_review(rec['event'], rec['subject']) \
            and rec.get('problem') not in decidecheck.NO_QUESTION \
            and not flow_quiet(rec['flow']):  # right before: questions.add reopens
        try:
            qid = questions.add(rec['flow'], DRIVER, question_text(rec),
                                'the decision model did not settle the event; the flow '
                                'decision log has the reason', QUESTION_KEY,
                                options=OPTIONS, kind='choice', recommend=1)['qid']
        except (questions.QuestionError, flows.FlowError) as exc:
            log(rec, kind='note', by='autopilot',
                text=f"no driver question for decision {rec['ref']}",
                reason=type(exc).__name__)
    rec.update(driver_question=qid, state='settled')
    save(rec)
    if qid:
        log(rec, kind='note', by='autopilot',
            text=f"asked the driver question {qid} for decision {rec['ref']}",
            reason='the decision gave up')
    return None


def view(rec):
    """The record with the session of its newest start."""
    begun = (rec.get('starts') or [{}])[-1]
    return dict(rec, session=begun.get('newest') or begun.get('session'))
