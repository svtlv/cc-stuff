"""The rules of the user for the conductor (Story 11, open question 21).

A rule is an entry of the flow decision log (`decisions.jsonl`) with `by user` and a text
`rule: <name> [argument]`. The orchestrator writes it with
`AP log --flow F --kind decision --by user --text "rule: ..."`. The conductor reads the rules with
no model:

    rule: skip-review [on|off]        skip the external code review of a run (the limit rule)
    rule: skip-plan-review [on|off]   skip the plan review of a story plan
    rule: reviewer claude|codex       the reviewer of a story plan

The newest entry of a name wins, so `rule: skip-review off` ends an earlier `rule: skip-review`.
An unknown name, an argument that the name does not take and an entry by another sender are no
rule: they are ignored, and an earlier rule of the same name stays. Every decision job lists all
entries of the user (`decidejob.flow_rules`), so a decision model also sees a wish that is not in
this form.

`review_answer` gives the answer of a plan review prompt (the reviewer pick or the findings
question) from the rules, in the form of `supervisor.prompts.fallback_answer`: (send, summary,
reason). It answers only with an option that the prompt offers, else it gives None, and the
caller starts a `review-choice` decision.

Layer: it imports `answers`, `common` and `patterns`.
"""
import collections
import re

from . import answers, common
from .patterns import REVIEW_EXTERNAL, REVIEW_NONE, REVIEW_SAME, REVIEW_SKIP

SKIP_REVIEW, SKIP_PLAN_REVIEW, REVIEWER = 'skip-review', 'skip-plan-review', 'reviewer'
SWITCHES = {None: True, 'on': True, 'off': False}  # the arguments of a skip rule
REVIEWERS = ('claude', 'codex')
ARGUMENTS = {SKIP_REVIEW: SWITCHES, SKIP_PLAN_REVIEW: SWITCHES,
             REVIEWER: {name: name for name in REVIEWERS}}
# `rule: <name>` and at most one argument, in one line (the log keeps each text in one line)
RULE_RE = re.compile(r'rule:\s*([a-z][a-z-]*)(?:\s+([a-z]+))?')

Rule = collections.namedtuple('Rule', 'value text')  # text: the rule as the log has it


def parse(entries):
    """{name: Rule} of the entries of a decision log, oldest first: the newest entry of a name
    wins."""
    found = {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.get('by') != 'user':
            continue
        text = common.one_line(entry.get('text'))
        match = RULE_RE.fullmatch(text.lower())
        if not match:
            continue
        name, argument = match.groups()
        values = ARGUMENTS.get(name)
        if values is None or argument not in values:
            continue  # an unknown name or argument: no rule
        found[name] = Rule(values[argument], text)
    return found


def rules(flow):
    """{name: Rule} of the decision log of the flow."""
    return parse(common.read_jsonl(common.flow_dir(flow) / 'decisions.jsonl'))


def skip_review(flow):
    """True when the user skips the external code review of the runs of the flow."""
    rule = rules(flow).get(SKIP_REVIEW)
    return bool(rule and rule.value)


def skip_plan_review(flow):
    """True when the user skips the plan review of the story plans of the flow."""
    rule = rules(flow).get(SKIP_PLAN_REVIEW)
    return bool(rule and rule.value)


def reviewer(flow):
    """The reviewer of the story plans that the user named (`claude` or `codex`), else None."""
    rule = rules(flow).get(REVIEWER)
    return rule.value if rule else None


def option_of(name, executor, external_tool):
    """The option of the reviewer pick that runs the CLI name: the same agent is the executor of
    the plan session, the external reviewer is the external review tool of the runner."""
    if name == executor:
        return REVIEW_SAME
    if name == external_tool:
        return REVIEW_EXTERNAL
    return None


def choose(waiting, option, reason):
    """(send, summary, reason) of the offered option, else None."""
    options = list(waiting.get('options') or [])
    if option not in options:
        return None
    send, summary = answers.to_runner(waiting, answers.answer_to(
        waiting.get('kind'), options, answers.PROMPT_WORDS, choice=options.index(option) + 1))
    return send, summary, reason


def review_answer(flow, waiting, executor='claude', external_tool='codex'):
    """(send, summary, reason) of a plan review prompt of a story plan from the rules of the
    user, or None when no rule answers it (or the prompt does not offer the answer).

    The reviewer pick: `skip-plan-review` gives `Skip review`; `reviewer` gives the option that
    runs that CLI (executor: of the plan session, external_tool: the external review tool of the
    runner). When the default of the pick is `Skip review` (a review round revised the plan
    already, or no reviewer is usable), `reviewer` keeps it: the rule names the reviewer, not the
    number of rounds. The findings question: `skip-plan-review` gives `None` (no finding is
    applied). A design review prompt (the noun `design`) gets no answer here."""
    review = waiting.get('review') or {}
    if waiting.get('kind') not in ('question', 'choice') or review.get('noun') == 'design' \
            or review.get('step') not in ('pick', 'apply'):
        return None
    found = rules(flow)
    skip = found.get(SKIP_PLAN_REVIEW)
    if skip and skip.value:
        option = REVIEW_SKIP if review['step'] == 'pick' else REVIEW_NONE
        return choose(waiting, option, f'the rule of the user: {skip.text}')
    named = found.get(REVIEWER)
    if review['step'] != 'pick' or not named:
        return None
    default = review.get('default') or {}
    if default.get('answer') == REVIEW_SKIP:
        return choose(waiting, REVIEW_SKIP,
                      f"the rule of the user: {named.text}; {default.get('reason')}")
    return choose(waiting, option_of(named.value, executor, external_tool),
                  f'the rule of the user: {named.text}')
