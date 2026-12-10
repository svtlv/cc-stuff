"""Model setup and labels, step phrases and the one-line text of each event."""
import re
from pathlib import Path

from .common import ROUTER
from .ini import cli_config_paths, runner_settings
from .docsconfig import parse_wrapper


# reasons of the router's "availability unknown" warning, with a plain explanation
AVAILABILITY_REASONS = {
    'not_reported': 'The usage check answered but gave no quota value. The run continues.',
}


def router_warning_line(text):
    """The update line of a router warning: a known reason gets its plain explanation."""
    head, _, reason = (text or '').rpartition(': ')
    why = AVAILABILITY_REASONS.get(reason) if head.endswith('availability unknown') else None
    return f"⚠ Router: {text}" + (f". {why}" if why else '')


SPEC_FLAGS = {'plan_model': '--plan-model', 'design_model': '--design-model',
              'task_model': '--task-model', 'review_model': '--review-model'}
DESIGN_MODES = ('design', 'design-review')
# the phase names of a design session in its chat lines (it prints the plan headers)
DESIGN_PHASES = {'planning': 'designing', 'plan review': 'design review'}


def current_run(events):
    """The events after the last place where seq goes back: an older supervisor started seq
    again at each restart, and only the current run of numbers counts."""
    seqs = [e.get('seq', 0) for e in events]
    cut = max((i for i in range(1, len(seqs)) if seqs[i] < seqs[i - 1]), default=0)
    return events[cut:]


def model_setup(repo, cli_args=(), executor='claude', mode=None):
    """How the runner picks models in repo: each phase spec with where it is set, and routing.

    {'specs': {key: {'value', 'where'}}, 'routed': {'claude': bool, 'codex': bool},
     'executor': ..., 'mode': the session mode or None}. A run flag (--task-model=...) beats the repo config, which beats
    the global one.
    """
    paths = cli_config_paths(repo)
    names = [str(paths[0]).replace(str(Path.home()), '~'), '.ralphex/config']
    specs = {}
    for path, name in zip(paths, names):
        for key, value in runner_settings([path]).items():
            if key in SPEC_FLAGS or key in ('codex_model', 'codex_reasoning_effort'):
                specs[key] = {'value': value, 'where': f'{key} = {value} in {name}'}
    args = list(cli_args or [])
    for key, flag in SPEC_FLAGS.items():
        for i, arg in enumerate(args):
            value = arg.split('=', 1)[1] if arg.startswith(flag + '=') else \
                args[i + 1] if arg == flag and i + 1 < len(args) else None
            if value is not None:
                specs[key] = {'value': value, 'where': f'{flag}={value} on the run'}
    eff = runner_settings(paths)
    wrapper = parse_wrapper(repo, eff.get('codex_command'))
    return {'specs': specs, 'executor': executor or 'claude', 'mode': mode,
            'routed': {'claude': ROUTER in eff.get('claude_command', ''),
                       'codex': bool(wrapper and wrapper['routes'])}}


def step_pins(setup, phase, section):
    """{'model': where or None, 'effort': where or None}: the config that fixes each field.

    Follows the runner: tasks use task_model; reviews and finalize review_model, else
    task_model; planning plan_model, else task_model; a design session design_model, else
    plan_model, else task_model; the external codex review (claude
    mode) codex_model and codex_reasoning_effort. Under the codex executor an unset half of a
    spec inherits codex_model / codex_reasoning_effort.
    """
    specs = setup['specs']

    def spec(*keys):
        return next((specs[k] for k in keys if (specs.get(k) or {}).get('value')), None)

    def default(key):
        s = specs.get(key) or {}
        return s['where'] if s.get('value') else None

    external = setup['executor'] != 'codex' and (section or '').startswith('codex')
    if external:
        return {'model': default('codex_model'), 'effort': default('codex_reasoning_effort')}
    key = {'implementing tasks': ('task_model',),
           'planning': ('plan_model', 'task_model'),
           'plan review': ('plan_model', 'task_model')}.get(phase, ('review_model', 'task_model'))
    if setup.get('mode') in DESIGN_MODES:
        key = ('design_model', 'plan_model', 'task_model')
    s = spec(*key)
    model, _, effort = (s['value'] if s else '').partition(':')
    pins = {'model': s['where'] if s and model else None,
            'effort': s['where'] if s and effort else None}
    if setup['executor'] == 'codex':
        pins['model'] = pins['model'] or default('codex_model')
        pins['effort'] = pins['effort'] or default('codex_reasoning_effort')
    return pins


def selection_model(sel):
    """An agrouter selection as the step model: cli, model, effort, and who set each field.

    A value agrouter left to the CLI is recorded with what the CLI really runs with, and why.
    """
    model = {k: sel.get(k) for k in ('cli', 'model', 'effort')}
    effective = sel.get('effective') or {}
    defaults, sources = {}, {}
    for field in ('model', 'effort'):
        eff = effective.get(field)
        if isinstance(eff, dict) and eff.get('source'):
            # router, native, verified_child_default or child_default_unknown (agrouter v1.0.0+
            # names it for every field; older ones only for a value left to the CLI)
            sources[field] = eff['source']
        if model[field] is None and eff:
            model[field] = eff.get('value')
            defaults[field] = {'value': eff.get('value'), 'source': eff.get('source'),
                               'why': (eff.get('reason') or {}).get('code')}
    reason = sel.get('reason') or {}
    fallback = sel.get('fallback')
    if fallback or reason:
        model['fallback'] = {'fields': (fallback or {}).get('fields') or list(defaults),
                             'code': reason.get('code'), 'stage': reason.get('stage'),
                             'message': reason.get('message'), 'defaults': defaults}
    elif defaults:
        model['defaults'] = defaults  # routing worked and left these to the CLI on purpose
    if sources:
        model['sources'] = sources
    if (sel.get('readiness') or {}).get('excluded'):
        model['excluded'] = sel['readiness']['excluded']
    return model


def model_how(model, setup, phase, section, selected=False):
    """Who chose the step's model and effort: 'chosen by agrouter', 'set by <config>', ...

    Per field: the source agrouter reported (effective.<field>.source) wins: "router" is
    agrouter's choice, "native" a runner argument (named by the config spec that sets it), a
    child default the CLI's. Without a reported source the answer is rebuilt from the config:
    a spec that fixes the field wins (agrouter only passes it on); else agrouter when the CLI
    runs through it; else the CLI's own default. A router fallback is the CLI default. Fields
    with the same source are said once.
    """
    if not setup:
        return None
    model = model or {}
    cli = model.get('cli') or ('codex' if (section or '').startswith('codex')
                               or setup['executor'] == 'codex' else 'claude')
    pins = step_pins(setup, phase, section)
    routed = setup['routed'].get(cli) or selected
    fallback = set((model.get('fallback') or {}).get('fields') or [])
    left = set((model.get('defaults') or {}))
    sources = model.get('sources') or {}
    how = {}
    for field in ('model', 'effort'):
        source = sources.get(field)
        if source == 'router':
            how[field] = 'chosen by agrouter'
        elif source == 'native':
            how[field] = f'set by {pins[field]}' if pins[field] else 'set by a runner argument'
        elif source and field in fallback:
            how[field] = f'{cli} default (router fallback)'
        elif source:
            how[field] = f'{cli} default (agrouter left it to {cli})'
        elif pins[field]:
            how[field] = f'set by {pins[field]}'
        elif field in fallback:
            how[field] = f'{cli} default (router fallback)'
        elif field in left:
            how[field] = f'{cli} default (agrouter left it to {cli})'
        elif routed and model.get(field):
            how[field] = 'chosen by agrouter'
        elif routed:
            how[field] = 'not reported'
        else:
            how[field] = f'{cli} default (not routed)'
    if how['model'] == how['effort']:
        return how['model']
    return f"model {how['model']}, effort {how['effort']}"


def model_label(model, how=None):
    """'claude-opus-5-5 (xhigh)'; marks CLI defaults and router fallbacks."""
    if not model or not (model.get('model') or model.get('cli')):
        return 'model and effort not reported by the runner' if how == 'not reported' \
            else 'runner default model'
    left = (model.get('fallback') or {}).get('defaults') or model.get('defaults') or {}
    name = model.get('model') or f"{model.get('cli')} default model"
    if model.get('effort'):
        label = f"{name} ({model['effort']})"
    else:
        label = f"{name} (default effort)" if 'effort' in left or model.get('fallback') else name
    return label + (' [router fallback]' if model.get('fallback') else '')


DEFAULT_WHY = {'default_not_reported': 'did not report it',
               'default_for_other_model': 'reported it for another model'}


def fallback_values(e):
    """'model claude-opus-5-5 (verified default), effort unknown (claude did not report it)'."""
    cli = e.get('cli') or 'the CLI'
    out = []
    for field in e.get('fields') or []:
        d = (e.get('defaults') or {}).get(field) or {}
        if d.get('value'):
            how = 'verified default' if d.get('source') == 'verified_child_default' else d.get('source')
            out.append(f"{field} {d['value']} ({how})")
        else:
            out.append(f"{field} unknown ({cli} {DEFAULT_WHY.get(d.get('why'), 'did not report it')})")
    return ', '.join(out) or f'{cli} defaults'


def step_phrase(text, width=70):
    """One plan step as a short phrase: no {...} groups or argument lists, the first sentence,
    cut at a word boundary."""
    text = re.sub(r'\s+', ' ', text.replace('`', '')).strip()
    for _ in range(3):  # nested groups
        text = re.sub(r'\{[^{}]*\}|\([^()]*,[^()]*\)|\([^()]{25,}\)', '', text)
    text = re.sub(r'\s+([.,;:])(?=\s|$)', r'\1', re.sub(r'\s{2,}', ' ', text)).strip()
    cuts = [m.start() for m in re.finditer(r'\. |; | — | - ', text) if m.start() >= 20]
    if cuts:
        text = text[:cuts[0]]
    end = re.compile(r'(?<![./])[\s.;,:]+$')  # sentence ends, not "./..." in a command
    text = end.sub('', text)
    if len(text) > width:
        space = text.rfind(' ', 0, width - 3)
        text = end.sub('', text[:space] if space >= 40 else text[:width - 3]) + '...'
    return text


def steps_summary(steps, limit=200, most=3):
    """The plan's checklist items of one task as one short line, or None."""
    items = [step_phrase(t) for t in steps]
    items = [t for t in items if t]
    out, used = [], 0
    for text in items:
        if out and (len(out) >= most or used + len(text) + 2 > limit):
            break
        out.append(text)
        used += len(text) + 2
    if not out:
        return None
    rest = len(items) - len(out)
    return '; '.join(out) + (f' (+{rest} more)' if rest > 0 else '')


def uncommitted_stop_line(e, shown=6):
    """The `stopped` line when ticked tasks have no commit: it names them and the files."""
    files = e.get('files') or []
    names = ', '.join(files[:shown]) + (f', +{len(files) - shown} more' if len(files) > shown else '')
    head = f"■ Stopped after {e['after']}." if e.get('after') else '■ Run stopped.'
    tasks = '; '.join(e.get('tasks') or []) or 'a task'
    return (f"{head} Boxes are ticked but not committed: {tasks}"
            + (f" (files: {names})" if names else '')
            + '. Commit or discard these changes before "resume".')


def task_label(e):
    """The label of the task of an event: `Task n/m`, `Task n` or `An unknown task`; never `?`."""
    if not e.get('task'):
        return 'An unknown task'
    return f"Task {e['task']}/{e['tasks']}" if e.get('tasks') else f"Task {e['task']}"


def event_line(e):
    """The fixed one-line chat update for an event; None for events the chat skips."""
    k = e['kind']
    task = task_label(e)
    # "### Task 2: Seed migration" -> "Seed migration": the number is already in `task`
    title = (re.sub(r'^Task\s+\d+\s*[:.\-–]?\s*', '', e.get('title') or '') or e.get('title')
             or 'title unknown')
    steps = f"steps {e['steps_done']}/{e['steps_total']}" if e.get('steps_total') else None
    if k == 'task-start':
        how = f"continued (iteration {e['iteration']})" if e.get('continued') and e.get('iteration') \
            else 'continued' if e.get('continued') else 'started'
        line = ' · '.join(x for x in (f"▶ {task} {how}: {title}",
                                      model_label(e.get('model'), e.get('how')),
                                      e.get('how'), steps) if x)
        return line + (f"\n   Plan: {e['about']}" if e.get('about') else '')
    if k == 'all-tasks-done':
        return '▶ All tasks done; checking the plan, then reviews'
    if k == 'task-done':
        took = f" in {e['minutes']} min" if e.get('minutes') is not None else ''
        commit = f"{e['commit']} {e['subject']}" if e.get('commit') else None
        models = ', '.join(e.get('models') or []) or 'runner default model'
        line = ' · '.join(x for x in (f"✓ {task} done{took}: {title}",
                                      models, steps, commit) if x)
        done = ' · '.join(x for x in (e.get('did'), e.get('changes')) if x)
        return line + (f"\n   Done: {done}" if done else '')
    if k == 'task-waiting':
        return f"… {task}: {title}: boxes ticked, waiting for the commit"
    if k == 'phase-start':
        phase = e['phase']
        if e.get('noun') == 'design':  # the section stays the runner's own words
            phase = DESIGN_PHASES.get(phase, phase)
        return ' · '.join(x for x in (
            f"▶ {phase[:1].upper()}{phase[1:]}: {e['section']}",
            model_label(e.get('model'), e.get('how')), e.get('how')) if x)
    if k == 'commit':
        return f"• Commit {e['commit']}: {e['subject']}"
    if k == 'router-fallback':
        where = f"{task}: {title}" if e.get('title') else e.get('section') or 'this step'
        code = ', '.join(x for x in (e.get('code'), e.get('stage') and f"{e['stage']} stage") if x)
        why = (e.get('message') or 'routing failed') + (f' ({code})' if code else '')
        return (f"⚠ Router fallback on {where}: {why}. Not chosen by agrouter; "
                f"runs on {e.get('cli') or 'CLI'} defaults: {fallback_values(e)}.")
    if k == 'router-warning':
        return router_warning_line(e.get('text'))
    if k == 'stalled':
        where = f"{task}: {title}" if e.get('title') else e.get('section') or 'the run'
        return f"⚠ No output for {e['minutes']} min on {where}. Checking the log."
    if k == 'restart':
        delay = f" in {e['delay_s']} s" if e.get('delay_s') else ''
        of = f" of {e['max_restarts']}" if e.get('max_restarts') else ''
        return (f"⚠ Attempt failed ({e.get('category')}): {e.get('error')}. "
                f"Restarting{delay} (restart {e.get('restart')}{of}); finished tasks are kept.")
    if k == 'failed':
        return f"✗ Run failed ({e.get('category')}): {e.get('error')}"
    if k == 'restored':
        kept = ', '.join(e.get('kept') or [])
        return (f"↻ The supervisor of {e.get('session')} was lost. A new one continues the work"
                + (f'; kept: {kept}.' if kept else '.'))
    if k == 'supervisor-restarted':
        return f"↻ The watchdog restarted the lost session {e.get('old')} as {e.get('new')}."
    if k == 'switch':
        return (f"↻ ACCOUNT CHANGED: {e.get('old')} → {e.get('new')}. This session stops and "
                'continues on the new account.')
    if k == 'stopped':
        if e.get('uncommitted'):
            return uncommitted_stop_line(e)
        if e.get('after'):
            return f"■ Stopped after {e['after']}. Say \"resume\" to continue from the next one."
        return '■ Run stopped.'
    if k == 'stop-queued':
        where = f"{task} finishes ({title})" if e.get('title') else \
            f"the current step finishes ({e.get('section') or 'now'})"
        return f"⏸ Will stop after {where}."
    if k == 'stop-cancelled':
        return '▶ Stop cancelled; the run continues.'
    if k == 'done':
        return '✓ Run finished. Writing the final report.'
    if k == 'limit':
        wait = f", next try in {max(1, round(e['wait_s'] / 60))} min" if e.get('wait_s') else ''
        resets = f", resets {e['resets']}" if e.get('resets') else ''
        return (f"⏸ Usage limit ({e.get('tool') or 'model'}): {e.get('pattern')}{resets}{wait}. "
                'Finished tasks are kept.')
    if k == 'limit-cleared':
        line = f"▶ Limit cleared after {e.get('minutes')} min; work continues"
        if 'model' not in e:
            return line + '.'
        was = f" (was {e['before']})" if e.get('before') else ''
        return ' · '.join(x for x in (
            f"{line} on {e.get('title') or e.get('section') or 'this step'}",
            model_label(e.get('model'), e.get('how')) + was, e.get('how')) if x)
    if k == 'login':
        how = f"answer question {e['qid']}" if e.get('qid') else 'reply done to its prompt'
        return (f"⏸ The {e.get('tool')} login does not work any more: the run is paused. Run "
                f"{e.get('command')}, then {how}. Finished tasks are kept.")
    if k == 'login-restored':
        why = 'you answered' if e.get('how') == 'answer' else 'the login works again'
        return (f"▶ The {e.get('tool')} login pause ended after {e.get('minutes')} min "
                f"({why}); the work continues.")
    if k == 'network':
        return (f"⏸ The {e.get('tool')} CLI cannot reach its API: the network is off or blocked. The run "
                'waits for it and goes on by itself. Finished tasks are kept.')
    if k == 'network-restored':
        return f"▶ The network is back after {e.get('minutes')} min; the work continues."
    if k == 'needs-input':
        return f"⚠ Still needs input: {e.get('question')}. No safe answer: reply to it."
    if k == 'auto-answered':
        return f"⏱ No reply: answered \"{e.get('summary')}\". {e.get('reason') or ''}".strip()
    if k == 'reminder':  # the form follows: the chat shows all of it again, then `AP notify`
        left = f" ({max(1, round(e['left_s'] / 60))} min left)" if e.get('left_s') is not None else ''
        return (f"⏰ REMINDER: {e.get('question')} still waits for you{left}. Show this form "
                'again as the last part of your message, and run AP notify.'
                + (f"\n{e['text']}" if e.get('text') else ''))
    if k == 'review-skipped':
        return f"• External review skipped ({e.get('how')})."
    if k == 'plan-review':  # scan_review gives the event of a design session the noun design
        text, noun = e.get('text') or '', 'Design' if e.get('noun') == 'design' else 'Plan'
        return f"{'⚠' if e.get('warning') else '•'} {noun} review: {text[:1].upper()}{text[1:]}."
    if k == 'design-written':
        return f"✓ Design written: {e.get('path') or 'path unknown'}."
    if k == 'epic-problems':
        return (f"⚠ The epic has problems, so no story of it can start: "
                f"{e.get('path') or 'path unknown'}.")
    if k == 'design-review-done':
        return f"✓ Design review completed in {e.get('elapsed') or 'unknown time'}."
    if k == 'error':
        return f"⚠ {e.get('line')}"
    if k == 'heartbeat':
        where = f"{task}: {title}" if e.get('title') else \
            f"{(e.get('phase') or 'step')[:1].upper()}{(e.get('phase') or 'step')[1:]}: {e.get('section')}"
        active = '' if e.get('active_min') is None else \
            (' · agent active now' if e['active_min'] < 1 else f" · agent active {e['active_min']} min ago")
        return (f"… {where} still running ({e.get('minutes')} min) · last output "
                f"{e.get('output_min')} min ago{active}")
    if k == 'state-restored':
        how = 'restored from the state mirror' if e.get('source') == 'mirror' \
            else 'written again from memory'
        flow = ' The flow record is lost.' if e.get('flow_lost') else ''
        return f'⚠ The state folder lost records of this run: {how}. The run goes on.{flow}'
    if k == 'wake':
        return None  # for the chat that was asleep: the catch-up shows what happened
    return None
