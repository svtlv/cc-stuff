"""The router decision of `setup-check --routing`: one paid classifier question with the key.

agrouter runs in a new empty folder with a config that leaves one model, so only its effort stage
can ask. It sends that question again after HTTP 429, 503 or 529, until its short timeout. A
repository config that sets a key or an unknown provider stops the check before a start. A
result holds a fixed text, a reason code, key names and an HTTP status, never the output of
agrouter.
"""
import os
import re
import shutil
import tempfile
from pathlib import Path

from . import classifier, common, routing, templates, toolcheck
from .capabilities import router_settings
from .common import ROUTER
from .ini import is_false, merged, router_config_paths, unquote

PROMPT = 'rename one local variable'
ROUTE_TIMEOUT = '10s'    # [agrouter] timeout: it ends the repeats after an overload answer
PROCESS_TIMEOUT_S = 20
# a line of AGROUTER_DEBUG=1; the first status of the line is the one that the classifier sent
HTTP_STATUS = re.compile(r'(?m)^agrouter debug: .*?classifier: HTTP (\d{3})\b')
CONFIG_ERROR = re.compile(r'(?m)^agrouter: config: ')
REASON_CODE = re.compile(r'[a-z_]{1,64}')
UNSAFE_URL = re.compile(r'["\'`\\\s]')


def repository_problem(repo):
    """(ready, text, fix) when the repository config stops the check, else None."""
    if not repo:
        return None
    fix = 'check .agrouter/config of this repository'
    try:
        found = routing.repo_classifier_keys(repo)
    except (OSError, ValueError):
        return None, ('no router decision: autopilot cannot read .agrouter/config of this '
                      'repository, so it does not start agrouter'), fix
    if not found:
        return None
    # the names of the keys only: a section name is text of the repository
    keys = ', '.join(dict.fromkeys(entry.rsplit(' ', 1)[-1] for entry in found))
    return None, (f'no router decision: .agrouter/config of this repository sets {keys}, so '
                  'autopilot does not start agrouter. The key belongs in the user settings, and '
                  'the provider must be typesafe or openai'), f'{fix}: remove these keys'


def one_question_model(settings, clis):
    """(cli, [the model sections to turn off]) that leaves one model with two or more efforts,
    for the first CLI of clis that has such a model, else None."""
    for cli in clis:
        if is_false(settings.get(f'cli.{cli}', {}).get('enabled')):
            continue
        models = {name: values for name, values in settings.items()
                  if name.startswith('model.') and values.get('cli') == cli}
        for kept, values in models.items():
            efforts = {e.strip() for e in values.get('efforts', '').split(',') if e.strip()}
            if len(efforts) >= 2 and not is_false(values.get('enabled')):
                return cli, [name for name in models if name != kept]
    return None


def repository_url(repo, provider):
    """The classifier url that the repository config sets for the provider, or None.

    A value with a quote, a backslash or a break (a value of more than one line) raises
    ValueError: it could change the other lines of the check config."""
    values = merged(router_config_paths(repo)[1:]).get(classifier.section_of(provider), {})
    url = unquote(values.get('url', '')).strip()
    if UNSAFE_URL.search(url):
        raise ValueError('the url of the classifier is not a plain value')
    return url or None


def check_config(provider, off, url=None):
    """The .agrouter/config of the check folder. url: the one of the repository, so the check
    asks the endpoint that the runs ask."""
    lines = ['[agrouter]', f'classifier_provider = {provider}', f'timeout = {ROUTE_TIMEOUT}']
    if url:
        lines += ['', f'[{classifier.section_of(provider)}]', f'url = {url}']
    for section in off:
        lines += ['', f'[{section}]', 'enabled = false']
    return '\n'.join(lines) + '\n'


def run_router(argv, env, folder):
    """(exit code, stdout, stderr) of the decision; the code is None when agrouter cannot start
    or takes too long."""
    try:
        return toolcheck.run_bounded(argv, env, folder, PROCESS_TIMEOUT_S)
    except OSError:
        return None, '', ''


def verdict(code, stdout, stderr):
    """(state, reason code, HTTP status) of a run.

    state: ready, refused, no_key, config, not_asked or failed. A reason in the JSON is a failed
    routing, also with exit code 0.
    """
    found = HTTP_STATUS.search(stderr)
    status = int(found.group(1)) if found else None
    if code is None:
        return 'failed', None, status
    if CONFIG_ERROR.search(stderr):
        return 'config', None, status
    decision = routing.decision_json(stdout) if code == 0 else None
    if decision is None:
        return 'failed', None, status
    reason = decision.get('reason')
    if reason:
        name = str(reason.get('code', '')) if isinstance(reason, dict) else ''
        name = name if REASON_CODE.fullmatch(name) else None
        if name == 'classifier_unauthorized' or status == 403:
            return 'refused', name, status
        return 'no_key' if name == 'classifier_no_key' else 'failed', name, status
    confidence = decision.get('confidence')
    stages = confidence.get('stages') if isinstance(confidence, dict) else None
    if not isinstance(stages, list):
        return 'failed', None, status
    asked = sum(1 for s in stages if isinstance(s, dict) and s.get('skipped') is False)
    return {0: 'not_asked', 1: 'ready'}.get(asked, 'failed'), None, status


def key_fix(state, repo):
    if state['key_source'] == 'env':
        return (f'set a valid key in {classifier.KEY_ENV} where the runner gets it (it overrides '
                'the config file), or clear it there; then restart the terminal and the chat')
    return (f"set a valid api_key in [{classifier.section_of(state['provider'])}] of "
            f'{router_config_paths(repo)[0]}')


def answer(found, state, repo):
    """(ready, text, fix) of the verdict of a run."""
    kind, name, status = found
    detail = ', '.join(part for part in (name, f'HTTP {status}' if status else None) if part)
    detail = f' ({detail})' if detail else ''
    provider = state['provider']
    if kind == 'ready':
        return True, f'the router decides with the classifier key of {provider}', None
    if kind == 'refused':
        return False, f'the classifier of {provider} refused the API key{detail}', \
            key_fix(state, repo)
    if kind == 'no_key':
        return False, f'agrouter has no classifier API key of {provider}{detail}', \
            key_fix(state, repo)
    if kind == 'config':
        return False, 'agrouter reports an error in its config, so it cannot route', \
            ('run `agrouter --api-key= -p test` in an empty folder: it names the bad setting and '
             f'sends no request; then correct {router_config_paths(repo)[0]}')
    if kind == 'not_asked':
        return None, 'agrouter asked the classifier nothing, so the key is not checked', None
    return None, f'no router decision{detail}: this does not show that the key is refused', \
        'check the network and the classifier service, then check again'


def check(repo, env, host, clis):
    """(ready, text, fix) of one router decision, or None with no key: the classifier_key item
    says that.

    env: the environment of the launch. host: its machine (tools.machine). clis: the agents,
    the usable one first.
    """
    stopped = repository_problem(repo)
    if stopped:
        return stopped
    try:
        state = classifier.state(repo, env)
        if not state['key_set']:
            return None
        program = toolcheck.lookup(ROUTER, host)[0]
        if not program:
            return None, 'no router decision: a run does not find agrouter', None
        child = toolcheck.child_env(host)
        base = child.get('AGROUTER_CONFIG_DIR')
        if base:  # a run starts in the repository root, and this check does not
            child['AGROUTER_CONFIG_DIR'] = os.path.abspath(os.path.join(repo or host.cwd, base))
        defaults = templates.read_router_template(program, child)
        model = one_question_model(router_settings(defaults, router_config_paths(repo)[:1]), clis)
        if not model:
            return None, ('no router decision: no enabled model of agrouter has two or more '
                          'efforts, so it cannot ask one question'), None
        cli, off = model
        url = repository_url(repo, state['provider'])
        folder = tempfile.mkdtemp(prefix='ap-route-')
        try:
            common.atomic_write(Path(folder, '.agrouter', 'config'),
                                check_config(state['provider'], off, url))
            found = verdict(*run_router(
                [program, '--cli', cli, '--verbose', '-p', PROMPT],
                {**child, 'AGROUTER_DEBUG': '1'}, folder))
        finally:
            shutil.rmtree(folder, ignore_errors=True)
    except templates.TemplateError:
        return None, 'no router decision: autopilot cannot read the model list of agrouter', None
    except (OSError, ValueError):  # the text of the error can hold a value of a config
        return None, 'no router decision: autopilot cannot read or write a router config', None
    return answer(found, state, repo)
