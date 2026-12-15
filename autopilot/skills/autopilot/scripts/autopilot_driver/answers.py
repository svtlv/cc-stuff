"""Answer prompts: answer, recommend, extend, skip-review and log."""
import hashlib
import json
import time
from pathlib import Path

from . import common
from .common import (
    die, DRAFT_ACTIONS, emit, log_decision, now, one_line, OTHER, read_json, session_dir,
    write_json, YESNO)
from .timing import parse_duration
from .watch import answer_lock, answer_pending, claimed
from .flows import load_flow

# what `answer` and `recommend` say when the answer to a prompt of this kind is missing (`revise`:
# the text of that action)
PROMPT_WORDS = {
    'draft': 'draft needs --action accept|revise|edited|reject',
    'revise': 'revise needs --text with the feedback',
    'yesno': 'give --yes or --no',
    'question': 'give --choice N or --text',
    'choice': 'give --choice N, or --text matching an option',
    'text': 'give --text',
}


class AnswerError(ValueError):
    """An answer that does not fit its prompt; the text says why, with the flags of the command."""


def open_prompt(sdir, meant=None, pending_ok=False):
    """The open prompt of the session. meant (`--prompt`) is the id the caller writes for:
    another open prompt is refused. After a response time answered a prompt, the id is required,
    so a late reply never answers the next prompt. pending_ok keeps a prompt whose answer is
    still in the inbox (the extend of a held prompt: the queue says what it refuses)."""
    st = read_json(sdir / 'state.json', {}) or {}
    w = st.get('waiting')
    if not w or st.get('status') != 'waiting':
        die('the session is not waiting for input')
    if meant is not None and meant != w.get('id'):
        die(f"prompt {meant} is closed: nothing done. The session waits on prompt {w.get('id')}")
    if meant is None and st.get('auto_closed') is not None:
        die(f"a response time answered prompt {st['auto_closed']}: nothing done. Add --prompt "
            f"with the id this is for (open now: {w.get('id')})")
    if not pending_ok and answer_pending(sdir, st):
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


def answer_to(kind, options, words, choice=None, action=None, text=None):
    """The answer {choice, action, text, summary} to a prompt or a queue question of this kind.

    The one rule of `answer`, `recommend` and the question queue: yes and no are the options 1 and
    2, a draft takes an action (revise with its text), a choice takes an option (other text only
    with the Other option), a question takes an option or text, and the rest takes text. words:
    what the command says when the answer is missing, for each kind (PROMPT_WORDS).
    """
    text = one_line(text) or None
    if kind == 'draft':
        if action not in DRAFT_ACTIONS:
            raise AnswerError(words['draft'])
        if action == 'revise' and not text:
            raise AnswerError(words['revise'])
        return {'choice': DRAFT_ACTIONS.index(action) + 1, 'action': action, 'text': text,
                'summary': action + (f': {text}' if text else '')}
    if kind == 'yesno':
        if choice not in (1, 2):
            raise AnswerError(words['yesno'])
        options = YESNO
    elif choice is None:
        if not text:
            raise AnswerError(words[kind])
        if kind == 'choice' and text in options:
            choice = options.index(text) + 1
        elif kind == 'choice' and OTHER not in options:
            raise AnswerError('give --choice N, or --text matching an option')
        else:
            return {'choice': None, 'action': None, 'text': text, 'summary': text}
    if not 1 <= choice <= len(options):
        raise AnswerError(f'choice must be 1-{len(options)}')
    return {'choice': choice, 'action': None, 'text': None, 'summary': options[choice - 1]}


def to_runner(w, a):
    """(stdin text, one-line summary) of the answer a (answer_to) for the session prompt w."""
    kind, send = w['kind'], a['summary']
    if kind == 'draft':
        if a['action'] == 'edited':
            if not w.get('edited_file'):
                die('the runner did not provide a draft to edit')
            edited, draft = Path(w['edited_file']), Path(w['draft_file'] or '')
            if not edited.is_file() or (draft.is_file() and edited.read_text(encoding='utf-8')
                                        == draft.read_text(encoding='utf-8')):
                die(f'edit {edited} first: it still matches the draft')
        send = str(a['choice']) + (f"\n{a['text']}" if a['action'] == 'revise' else '')
    elif kind == 'yesno':
        send = 'y' if a['choice'] == 1 else 'n'
    elif kind == 'choice':
        send = str(a['choice']) if a['choice'] else \
            f"{w['options'].index(OTHER) + 1}\n{a['text']}"
    return send + '\n', a['summary']


def read_text_file(args):
    """Put the content of --text-file into args.text: one JSON error and exit code 1 if it fails.

    The commands call it before any lock or write, so a bad file sends nothing.
    """
    path = getattr(args, 'text_file', None)
    if not path:
        return
    try:
        args.text = Path(path).read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as exc:
        die(f'cannot read --text-file {path}: {getattr(exc, "strerror", None) or exc}')


def build_answer(w, args):
    """Turn answer flags into (stdin text, one-line summary) for prompt w."""
    kind, choice = w['kind'], None
    if kind in ('question', 'choice'):
        choice = args.choice or None
    elif kind == 'yesno' and args.yes != args.no:
        choice = 1 if args.yes else 2
    try:
        a = answer_to(kind, w.get('options') or [], PROMPT_WORDS, choice,
                      args.action if kind == 'draft' else None, args.text)
    except AnswerError as exc:
        die(str(exc))
    return to_runner(w, a)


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
    read_text_file(args)
    with answer_lock(sdir):
        w = open_prompt(sdir, getattr(args, 'prompt', None))
        send, summary = build_answer(w, args)
        post_answer(sdir, w, send, summary, args.by, args.reason)
    emit({'ok': True, 'answered': summary[:200], 'by': args.by})


def cmd_recommend(args):
    """Register the answer to take when nobody replies before the deadline."""
    sdir = session_dir(args.session)
    read_text_file(args)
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


def post_extend(sdir, w, seconds, by=None):
    """Put more time for prompt w in the session inbox: seconds from now, or None (no
    auto-answer). The supervisor sets the deadline and logs the note by `by` (default user).
    Hold the answer lock and check the prompt first (`cmd_extend`, `conductprompt.hold`)."""
    common.atomic_write(Path(sdir) / 'inbox' / f'{time.time_ns()}.json',
                        json.dumps({'extend': seconds, 'prompt_id': w.get('id'),
                                    **({'by': by} if by else {})}))


def extend_pending(sdir, prompt_id):
    """True while more time for the prompt sits unprocessed in the session inbox."""
    return any(isinstance(msg, dict) and 'extend' in msg and msg.get('prompt_id') == prompt_id
               for msg in (read_json(path, {}) for path in (Path(sdir) / 'inbox').glob('*.json')))


def cmd_extend(args):
    """Give the user more time on the open prompt (or switch its auto-answer off)."""
    sdir = session_dir(args.session)
    seconds = None if args.never else parse_duration(args.by)
    with answer_lock(sdir):
        w = open_prompt(sdir, getattr(args, 'prompt', None))
        post_extend(sdir, w, seconds)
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
