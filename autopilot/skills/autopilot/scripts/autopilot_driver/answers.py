"""Answer prompts: answer, recommend, extend, skip-review and log."""
import hashlib
import json
import time
from pathlib import Path

from . import common
from .common import die, emit, log_decision, now, OTHER, read_json, session_dir, write_json
from .timing import parse_duration
from .watch import answer_lock, answer_pending, claimed, one_line
from .flows import load_flow


def open_prompt(sdir, meant=None):
    """The open prompt of the session. meant (`--prompt`) is the id the caller writes for:
    another open prompt is refused. After a response time answered a prompt, the id is required,
    so a late reply never answers the next prompt."""
    st = read_json(sdir / 'state.json', {}) or {}
    w = st.get('waiting')
    if not w or st.get('status') != 'waiting':
        die('the session is not waiting for input')
    if meant is not None and meant != w.get('id'):
        die(f"prompt {meant} is closed: nothing done. The session waits on prompt {w.get('id')}")
    if meant is None and st.get('auto_closed') is not None:
        die(f"a response time answered prompt {st['auto_closed']}: nothing done. Add --prompt "
            f"with the id this is for (open now: {w.get('id')})")
    if answer_pending(sdir, st):
        die('this prompt is already answered; run wait for the next one')
    return w


def describe_prompt(w):
    return w.get('question') or w.get('prompt') or w.get('kind')


def prompt_key(prompt):
    """What makes two prompts the same one: the kind, the text and the options.

    The text of a draft is the draft, and the text of the findings question of a plan review
    includes its findings: an answer to the old ones must not reach new ones.
    """
    key = {'kind': prompt.get('kind'), 'question': describe_prompt(prompt),
           'options': list(prompt.get('options') or prompt.get('actions') or [])}
    if prompt.get('draft_file'):
        try:
            key['draft'] = hashlib.sha1(Path(prompt['draft_file']).read_bytes()).hexdigest()
        except OSError:
            key['draft'] = None
    findings = (prompt.get('review') or {}).get('findings')
    if findings:
        key['findings'] = [[f.get('severity'), f.get('text')] for f in findings]
    return key


def build_answer(w, args):
    """Turn answer flags into (stdin text, one-line summary) for prompt w."""
    kind = w['kind']
    if getattr(args, 'text_file', None):
        args.text = Path(args.text_file).read_text(encoding='utf-8')
    text = one_line(args.text) if args.text is not None else None
    if kind == 'question':
        if args.choice:
            if not 1 <= args.choice <= len(w['options']):
                die(f"choice must be 1-{len(w['options'])}")
            text = w['options'][args.choice - 1]
        if not text:
            die('give --choice N or --text')
        return text + '\n', text
    if kind == 'choice':
        opts = w['options']
        if args.choice:
            if not 1 <= args.choice <= len(opts):
                die(f'choice must be 1-{len(opts)}')
            return f'{args.choice}\n', opts[args.choice - 1]
        if text and text in opts:
            return f'{opts.index(text) + 1}\n', text
        if text and OTHER in opts:
            return f'{opts.index(OTHER) + 1}\n{text}\n', text
        die('give --choice N, or --text matching an option')
    if kind == 'draft':
        action = args.action
        if action == 'accept':
            send = '1\n'
        elif action == 'revise':
            if not text:
                die('revise needs --text with the feedback')
            send = f'2\n{text}\n'
        elif action == 'edited':
            edited, draft = Path(w['edited_file']), Path(w['draft_file'] or '')
            if not edited.exists() or (draft.exists() and
                                       edited.read_text() == draft.read_text()):
                die(f'edit {edited} first: it still matches the draft')
            send = '3\n'
        elif action == 'reject':
            send = '4\n'
        else:
            die('draft needs --action accept|revise|edited|reject')
        return send, action + (f': {text}' if text else '')
    if kind == 'yesno':
        if args.yes == args.no:
            die('give --yes or --no')
        return ('y\n', 'yes') if args.yes else ('n\n', 'no')
    if not text:
        die('give --text')
    return text + '\n', text


def post_answer(sdir, w, send, summary, by, reason=None, **extra):
    """Put the answer to prompt w in the session inbox; the supervisor sends it to the runner.

    extra goes into the inbox message (the question queue adds qid, recommended, waited_min).
    The answer of a queue question has the fixed name answer-<qid>.json: a second write of it
    replaces the first, so the inbox never holds it twice.
    """
    name = f"answer-{extra['qid']}" if extra.get('qid') else str(time.time_ns())
    common.atomic_write(Path(sdir) / 'inbox' / f'{name}.json',
                        json.dumps({'send': send, 'summary': summary[:200], 'by': by,
                                    'reason': reason, 'prompt_id': w.get('id'), **extra}))
    write_json(Path(sdir) / 'answered.json', {'prompt_id': w.get('id')})


def cmd_answer(args):
    sdir = session_dir(args.session)
    with answer_lock(sdir):
        w = open_prompt(sdir, getattr(args, 'prompt', None))
        send, summary = build_answer(w, args)
        post_answer(sdir, w, send, summary, args.by, args.reason)
    emit({'ok': True, 'answered': summary[:200], 'by': args.by})


def cmd_recommend(args):
    """Register the answer to take when nobody replies before the deadline."""
    sdir = session_dir(args.session)
    with answer_lock(sdir):
        w = open_prompt(sdir, getattr(args, 'prompt', None))
        send, summary = build_answer(w, args)
        write_json(sdir / 'recommend.json', {'prompt_id': w.get('id'), 'send': send,
                                             'summary': summary[:200], 'reason': args.reason})
    # a queue question holds the safety deadline: no time of this prompt applies
    held = w.get('queue') and claimed(sdir, read_json(sdir / 'session.json', {}) or {}, w)
    left = int(w['deadline'] - now()) if w.get('deadline') and not held else None
    emit({'ok': True, 'recommended': summary[:200],
          'auto_answer_in_s': max(0, left) if left is not None else None})


def cmd_skip_review(args):
    """Skip the external code review of a run: now if it runs, otherwise when it starts."""
    sdir = session_dir(args.session)
    st = read_json(sdir / 'state.json', {}) or {}
    if common.owner_gone(st.get('pid'), st.get('pid_token')):
        die('the session is not running')
    common.atomic_write(sdir / 'inbox' / f'{time.time_ns()}.json', json.dumps(
        {'skip_external': True, 'by': args.by, 'reason': args.reason}))
    emit({'ok': True, 'when': 'now' if st.get('phase') == 'external review'
          else 'when the external review starts'})


def cmd_extend(args):
    """Give the user more time on the open prompt (or switch its auto-answer off)."""
    sdir = session_dir(args.session)
    seconds = None if args.never else parse_duration(args.by)
    with answer_lock(sdir):
        w = open_prompt(sdir, getattr(args, 'prompt', None))
        common.atomic_write(sdir / 'inbox' / f'{time.time_ns()}.json',
                            json.dumps({'extend': seconds, 'prompt_id': w.get('id')}))
    emit({'ok': True, 'auto_answer_in_s': seconds})


def cmd_log(args):
    """Record an agent decision (recovery, fix, choice) in the decision log of the session, or
    of the flow with --flow (flow-level decisions: triage, the epic, a story order)."""
    flow = getattr(args, 'flow', None)
    if bool(args.session) == bool(flow):
        die('give a session or --flow ID, not both')
    if flow:
        if load_flow(flow) is None:
            die(f'unknown flow {flow}: it has no flow.json; start it with flow start')
        sdir = common.flow_dir(flow)
    else:
        sdir = session_dir(args.session)
    extra = {}
    if args.question:
        extra['question'] = one_line(args.question)
    if args.waited is not None:
        extra['waited_min'] = args.waited
    if args.by == 'auto':
        extra['recommended'] = True
    log_decision(sdir, kind=args.kind, by=args.by, text=one_line(args.text),
                 reason=one_line(args.reason) if args.reason else None, **extra)
    emit({'ok': True})
