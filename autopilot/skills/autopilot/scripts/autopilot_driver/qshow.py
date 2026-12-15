"""The plain-text form of a question and the reader of a plain-text reply.

The chat shows every timed question as plain text, as the last part of its last message. The
driver builds that text (plain_form), so every host shows the same form. The user replies
with a number or with words, and parse_reply reads the reply (question answer --reply).
This module imports only common and timing: questions.py imports it, not the reverse.
"""
import re
from pathlib import Path

from . import timing
from .common import DRAFT_ACTIONS, one_line, OTHER, YESNO

MORE_MINUTES = 30  # what the reply `wait` adds
WORDS_MORE = ('wait', 'more time')
WORDS_NEVER = ('never', 'no auto-answer')
WORDS_DEFAULT = ('recommended', 'default')
YES, NO = ('yes', 'y'), ('no', 'n')
CRITICAL = ('triage', 'design', 'decide', 'limit', 'recovery')  # policy keys the user must see
LABELS = (  # (pattern of the sender label, who waits)
    (r'(design|simple)-\d+(?:-r\d+)?', 'The {0} worker waits for this answer'),
    (r'story-([0-9a-z]+)(?:-r\d+)?', 'The story {0} worker waits for this answer'),
    # also the conductor (`decide.DRIVER`) and a decision model (`decision-<ref>`)
    (r'orchestrator|driver|decision-.+', 'The flow waits for this answer'),
    (r'autopilot', 'The paused work waits for this answer'),  # the login question
)


class ReplyError(ValueError):
    """A reply that cannot be read as an answer; the text says why."""


def prompt_shape(w):
    """(queue kind, options) of a session prompt."""
    kind = w.get('kind')
    if kind == 'yesno':
        return 'yesno', list(YESNO)
    if kind == 'draft':
        return 'draft', list(DRAFT_ACTIONS)
    if kind in ('choice', 'question'):
        return kind, list(w.get('options') or [])
    return 'text', []


def waiting_label(sender, story=None):
    """Who waits for the answer: the sender of the label, as a short sentence.

    A known story (`Story 3: UserService`) is added in parentheses. The conductor and a decision
    model say "The flow waits", so a question of the driver names no worker.
    """
    sender = one_line(sender) or 'unknown'
    for pattern, text in LABELS:
        m = re.fullmatch(pattern, sender)
        if m:
            label = text.format(*m.groups())
            break
    else:
        label = f'Worker {sender} waits'
    return f'{label} ({story})' if story and sender != 'orchestrator' else label


def never_expires(q):
    """True when the question has no auto-answer: no recommendation, `never`, no timeout, or an
    answer that is kept for it."""
    timeout = q['extended_s'] if q.get('extended_s') is not None else q.get('timeout')
    return not q.get('recommend') or q.get('never') or timeout is None or q.get('kept_answer')


def default_in_s(q, t):
    """Seconds from t until the recommended answer is taken; None when it never is.

    A question that is not shown yet gives its whole wait, as if it were shown at t.
    """
    if never_expires(q):
        return None
    left = (q['deadline'] - t if q.get('shown') else
            q['extended_s'] if q.get('extended_s') is not None else q['timeout'])
    return max(0, int(left))


def numbered(options):
    return [f'  {i}. {one_line(o)}' for i, o in enumerate(options or [], 1)]


def default_line(default_in_s):
    """When the recommended answer is taken, as a clock time; or that no default exists."""
    if default_in_s is None:
        return 'No default: the question waits for you.'
    return f'Default: the recommended answer is taken at {timing.clock(default_in_s)}.'


def recommendation_line(view):
    if view.get('recommended'):
        return f"Recommended: {view['recommended']} ({one_line(view.get('reason'))})"
    return f"Reason: {one_line(view.get('reason'))}"


def how_to_answer(view, default_in_s):
    """The line that tells the user how to reply."""
    kind, opts = view['kind'], view.get('options') or []
    if kind == 'yesno':
        how = 'Reply yes or no.'
    elif kind == 'draft':
        how = 'Reply accept, revise: <your text>, edited or reject. A number from 1 to 4 also works.'
    elif OTHER in opts:
        how = 'Reply a number, or your own text.'
    elif kind == 'choice':
        how = f'Reply a number from 1 to {len(opts)}.'
    else:
        how = 'Reply your answer as text.' + (
            f' A number from 1 to {len(opts)} picks an option.' if opts else '')
    if default_in_s is not None:
        how += f' Reply wait for {MORE_MINUTES} more minutes.'
    return how


def plain_form(view, default_in_s):
    """The text the chat shows for a question: it is the last part of the last message."""
    lines = [f"Question {view['qid']}: {one_line(view['question'])}"]
    lines += numbered(view.get('options'))
    lines += [recommendation_line(view), default_line(default_in_s)]
    if view.get('edited_file'):
        lines.append(f"Draft: {view['edited_file']}")
    if view.get('details_file'):
        lines.append(f"Details: {view['details_file']}")
    lines += [how_to_answer(view, default_in_s), waiting_label(view['from'], view.get('story')) + '.']
    return '\n'.join(lines)


def open_block(view):
    """The short "Open question" block: the chat adds it to every reply while a question waits."""
    lines = [f"Open question {view['qid']} still waits for you: {one_line(view['question'])}"]
    lines += numbered(view.get('options'))
    if view.get('recommended'):
        lines.append(f"Recommended: {view['recommended']}")
    lines.append(default_line(view.get('default_in_s')))
    if view.get('edited_file'):
        lines.append(f"Draft: {view['edited_file']}")
    return '\n'.join(lines)


def prompt_form(prompt, sender, recommend=None, left_s=None, fallback=None):
    """The plain-text form of a runner prompt that has no queue question (a standalone run).

    `next` gives it with the `reminder` event, so the chat shows the whole form again. With no
    recommendation the runner takes `fallback` (summary, reason) at the deadline, when it has one.
    """
    if not recommend and fallback:
        recommend = {'summary': fallback[0], 'reason': fallback[1]}
    view = {'qid': f"prompt {prompt.get('id')}", 'from': sender, 'story': None,
            'kind': prompt.get('kind') or 'question',
            'options': prompt.get('actions') or prompt.get('options') or [],
            'question': prompt.get('question') or prompt.get('prompt') or prompt.get('kind'),
            'edited_file': prompt.get('edited_file'),
            'recommended': (recommend or {}).get('summary'),
            'reason': (recommend or {}).get('reason')}
    return plain_form(view, left_s if recommend else None)


NOTICE_MAX = 140  # characters of the question line in a push notification


def notice(view):
    """(title, text) of the push notification of a shown question.

    The text is the question line and the clock time of the default, nothing more.
    """
    title = f"Autopilot question · {view['flow']}" + (
        f" · {view['story']}" if view.get('story') else '')
    line = one_line(view['question'])
    if len(line) > NOTICE_MAX:
        line = line[:NOTICE_MAX - 1].rstrip() + '…'
    left = view.get('default_in_s')
    if left is not None:
        line += f" (default at {timing.clock(left).split(' ')[0]})"
    return title, line


def number_reply(q, n):
    """The answer of the option number n (a choice, a draft action or a yes/no)."""
    opts = q['options']
    if not 1 <= n <= len(opts):
        raise ReplyError(f'there is no option {n}: reply a number from 1 to {len(opts)}')
    if opts[n - 1] == OTHER:
        raise ReplyError(f'option {n} is Other: reply your own answer as text')
    if q['kind'] == 'draft':
        return word_reply(q, opts[n - 1], opts[n - 1])
    return 'answer', {'choice': n}


def word_reply(q, word, reply):
    """The answer of a kind word (yes, no, a draft action), or None when word is not one."""
    kind = q['kind']
    if kind == 'yesno' and word in YES + NO:
        return 'answer', {'choice': 1 if word in YES else 2}
    if kind == 'draft':
        m = re.fullmatch(r'revise\b\s*:?\s*(.*)', reply, re.IGNORECASE | re.DOTALL)
        if m:
            if not m[1].strip():
                raise ReplyError('revise needs the new text: reply revise: <your text>')
            return 'answer', {'action': 'revise', 'text': m[1]}
        if word in ('accept', 'edited', 'reject'):
            return 'answer', {'action': word}
    return None


def parse_reply(q, text):
    """What a plain-text reply to the stored question q says.

    Returns ('answer', arguments of questions.resolve) or ('more', never): more time, or no
    auto-answer. An option comes before a control word. A reply that is none of these is
    refused (ReplyError), unless the question takes free text: a question, a session text
    prompt, or a choice with the Other option.
    """
    reply = one_line(text)
    if not reply:
        raise ReplyError('the reply is empty')
    word = reply.lower().rstrip('.!')
    kind, opts = q['kind'], q.get('options') or []
    if opts and re.fullmatch(r'\d+', word):
        return number_reply(q, int(word))
    if kind in ('choice', 'question'):
        for strip in (False, True):  # the exact label first: a label may end with a period
            key = word if strip else reply.lower()
            names = [one_line(o).lower().rstrip('.!' if strip else '') for o in opts]
            if key in names and opts[names.index(key)] != OTHER:
                return 'answer', {'choice': names.index(key) + 1}
    found = word_reply(q, word, reply)
    if found:
        return found
    if word in WORDS_MORE or word in WORDS_NEVER:
        return 'more', word in WORDS_NEVER
    if word in WORDS_DEFAULT:
        rec = q.get('recommend')
        if not rec:
            raise ReplyError('this question has no recommendation: answer it')
        return 'answer', {'choice': None if rec.get('action') else rec.get('choice'),
                          'action': rec.get('action'), 'text': rec.get('text')}
    if kind in ('question', 'text') or (kind == 'choice' and OTHER in opts):
        return 'answer', {'text': reply}
    raise ReplyError(f'cannot read {reply!r} as an answer to this question')


def unshown_warning(q, by, answer=None, reason=None):
    """The warning for an agent answer to a critical question that was never shown, else None."""
    seen = q.get('shown') and q.get('shown_by') != 'driver'  # a driver timer is no show
    if by != 'agent' or q.get('decision') not in CRITICAL or seen:
        return None
    if (q.get('kind') == 'draft' and q.get('session') and q.get('edited_file')
            and not (q.get('from') or '').startswith('decision-')
            and (answer or {}).get('action') in ('accept', 'revise')
            and (reason or '').startswith('trivial: ')):
        return None
    return (f"question {q['qid']} is critical and was never shown to the user: show every "
            'critical question. Answer it by agent only when the latest message of the user '
            'answers it already, and give --reason: the reason goes to the decision log')


def details_warning(path):
    """Why a design-review question has no usable explanation of the epic, or None."""
    if not path:
        why = 'it has no --details-file'
    elif not Path(path).is_file():
        why = f'the details file {path} was not found'
    elif not Path(path).read_text(encoding='utf-8', errors='replace').strip():
        why = f'the details file {path} is empty'
    else:
        return None
    return (f'the design-review question has no explanation of the epic: {why}. Explain and '
            'summarize the epic first. Pass the explanation with --details-file FILE')
