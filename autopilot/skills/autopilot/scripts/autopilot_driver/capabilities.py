"""Claude and Codex status, the Codex sandbox check, executor fallback, review support and model
specs."""
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from . import common, decidelaunch
from .patterns import (CLAUDE_FAMILY, CODEX_FAMILY, DESIGN_MIN, PLAN_REVIEW_MIN, REVIEW_EXTERNAL,
                       REVIEW_RESUME_MIN, REVIEW_SAME, REVIEW_SKIP)
from .common import emit, ROUTER
from .ini import (cli_config_paths, config_lines, ini_active, is_false, merged, read_config,
                  redact, router_config_paths, runner_settings, unquote, PHASE_MODEL_KEYS)
from .docsconfig import parse_wrapper
from .updates import runner_version, tool_info
from .resumematch import session_resume


# reasons that a caller reads: an unchecked login is not a logged-out one
CLAUDE_UNCHECKED = 'claude authentication could not be checked (run: claude auth status)'
CLAUDE_LOGGED_OUT = 'claude is not logged in (run: claude auth login)'
CODEX_LOGGED_OUT = 'codex is not logged in (run: codex login)'
CODEX_UNCHECKED = 'codex login could not be checked (run: codex login status)'

FULL_ACCESS = 'danger-full-access'  # a Codex mode with no sandbox: there is nothing to check
SANDBOX_TIMEOUT_S = 10
UNSUPPORTED_SANDBOX = re.compile(
    r'not (currently |yet )?(supported|available) on (this|your) (platform|system|operating system)|'
    r'unsupported (platform|operating system)', re.I)
# (an error of `codex sandbox`, the commands that fix it, in their order)
SANDBOX_FIXES = (('bwrap: loopback: Failed RTM_NEWADDR', (  # Ubuntu 24.04: AppArmor stops bwrap
    'sudo apt install -y bubblewrap apparmor-profiles',
    'sudo install -m 0644 /usr/share/apparmor/extra-profiles/bwrap-userns-restrict '
    '/etc/apparmor.d/',
    'sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict')),)
SANDBOX_RESULTS = {}  # (codex file, CODEX_HOME): one command runs the check one time


def spec_mode(spec):
    if spec is None or spec == '':
        return 'not set (falls back)'
    model, _, effort = spec.partition(':')
    if not model and not effort:
        return 'routed'
    if model and not effort:
        return 'model pinned, effort routed' if ':' in spec else 'model pinned'
    if effort and not model:
        return 'effort pinned, model routed'
    return 'fixed'


def which(command, env=None):
    """The file of command on the PATH of env (default: of this process), or None."""
    if env is None:
        return shutil.which(command)
    return shutil.which(command, path=env.get('PATH', ''))


def codex_custom_provider(env=None):
    """The model_provider of ~/.codex/config.toml (CODEX_HOME) when it is not OpenAI, else None.

    `codex login status` checks only the OpenAI login. A custom provider (for example a company
    gateway) authenticates with its own key, so that check fails although codex works.
    """
    environ = os.environ if env is None else env
    home = Path(environ.get('CODEX_HOME') or Path.home() / '.codex')
    try:
        text = (home / 'config.toml').read_text(encoding='utf-8')
    except OSError:
        return None
    top = re.split(r'(?m)^\s*\[', text, maxsplit=1)[0]  # keys before the first table
    m = re.search(r'(?m)^\s*model_provider\s*=\s*["\']([^"\']+)["\']', top)
    provider = m.group(1).strip() if m else None
    return provider if provider and provider.lower() not in ('openai', 'chatgpt') else None


def codex_status(router_cfg=None, path=None, env=None):
    """(usable, reason) for Codex as a reviewer: installed, new enough, logged in, routable.

    path: the codex file to check, else the one on PATH. env: the environment of the lookup
    and the checks, else the one of this process.
    """
    path = path or which('codex', env)
    if not path:
        return False, 'codex is not installed'
    info = tool_info(path, env)
    version = re.search(r'(\d+)\.(\d+)\.(\d+)', info['version'] or '')
    if version and tuple(map(int, version.groups())) < (0, 130, 0):
        return False, 'codex is older than 0.130.0'
    if is_false((router_cfg or {}).get('cli.codex', {}).get('enabled')):
        return False, 'codex is disabled for routing in the agrouter config'
    if os.environ.get('AUTOPILOT_CODEX_LOGIN_OK') != '1' and not codex_custom_provider(env):
        code, _ = common.run_quiet([path, 'login', 'status'], timeout=20, env=env)
        if code != 0:
            return False, CODEX_UNCHECKED if code is None else CODEX_LOGGED_OUT
    return True, None


def claude_status(router_cfg=None, path=None, env=None):
    """(usable, reason) without starting a model session or exposing auth details.

    path: the claude file to check, else the one on PATH. env: the environment of the lookup
    and the check, else the one of this process.
    """
    path = path or which('claude', env)
    if not path:
        return False, 'claude is not installed'
    if is_false((router_cfg or {}).get('cli.claude', {}).get('enabled')):
        return False, 'claude is disabled for routing in the agrouter config'
    code, output = common.run_quiet([path, 'auth', 'status', '--json'], timeout=20, env=env)
    try:
        status = json.loads(output)
    except (ValueError, TypeError):
        return False, CLAUDE_UNCHECKED
    if code != 0 or not isinstance(status, dict) or status.get('loggedIn') is not True:
        return False, CLAUDE_LOGGED_OUT
    return True, None


def executor_of(cfg):
    """'codex' or 'claude', the executor of the runner settings, read as ralphex reads it. The
    runner refuses each other value, and the check of the config files names it."""
    return 'codex' if unquote(cfg.get('executor') or '').strip() == 'codex' else 'claude'


def review_tool(cfg):
    """The external code review tool of the runner settings."""
    return cfg.get('external_review_tool') or (
        'none' if cfg.get('codex_enabled') == 'false' else 'codex')


def sandbox_modes(cfg):
    """(review, work): the sandbox of each use of Codex that needs a check, else None.

    `codex_sandbox` replaces both built-in values. In the Codex setup the reviews are part of
    the work. A read-only work use needs no check: codex_command_problem refuses it.
    """
    configured = (cfg.get('codex_sandbox') or '').strip()
    work = configured or FULL_ACCESS
    if cfg.get('executor') == 'codex':
        review = work
    else:
        review = (configured or 'read-only') if review_tool(cfg) == 'codex' else None
    return review, None if work == 'read-only' else work


def run_sandbox(path, env=None):
    """None when `codex sandbox` works or the driver cannot tell, else {reason, fix}.

    reason: the last error line. fix: the commands that repair it, [] when none is known.
    """
    command = ['cmd', '/c', 'exit', '0'] if common.WINDOWS else ['true']
    folder = tempfile.mkdtemp(prefix='ap-sandbox-')  # no project file changes the check
    try:
        code, output = common.run_quiet([path, 'sandbox', '--', *command], cwd=folder,
                                        timeout=SANDBOX_TIMEOUT_S, env=env)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    # None: it cannot start or takes too long. 2: this Codex has no such command
    if code in (0, 2, None) or UNSUPPORTED_SANDBOX.search(output):
        return None
    lines = [line for line in map(common.clean_line, output.splitlines()) if line.strip()]
    error = lines[-1].strip()[:300] if lines else f'exit code {code}'
    return {'reason': f'codex sandbox: {error}',
            'fix': [fix for known, fixes in SANDBOX_FIXES if known in output for fix in fixes]}


def sandbox_failure(mode, env=None, path=None):
    """The failed sandbox check of a Codex use with the sandbox `mode` (run_sandbox), or None.

    env: the environment of the runner, else the one of this process. path: the codex file,
    else the one on its PATH. No check runs with no sandbox to check: danger-full-access, or
    RALPHEX_DOCKER=1, with which the runner turns the sandbox off. Inside a Codex sandbox the
    check shows nothing.
    """
    environ = os.environ if env is None else env
    if mode in (None, FULL_ACCESS) or environ.get('RALPHEX_DOCKER') == '1' \
            or any(name.startswith('CODEX_SANDBOX') for name in os.environ):
        return None
    path = path or which('codex', env)
    if not path:
        return None
    key = (path, environ.get('CODEX_HOME'))
    if key not in SANDBOX_RESULTS:
        SANDBOX_RESULTS[key] = run_sandbox(path, env)
    return SANDBOX_RESULTS[key]


def sandbox_advice(failure):
    """What repairs a failed sandbox check, as one line."""
    if failure['fix']:
        return 'run these commands in order: ' + ', then '.join(f'`{c}`' for c in failure['fix'])
    return 'repair the Codex sandbox of this computer, then check again'


def codex_use(status, failure, counts=True):
    """{usable, reason} of one use of Codex, from its (usable, reason) and its sandbox check.

    A failed check adds `fix` (run_sandbox). With counts=False it does not change the use, and
    `sandbox` holds it.
    """
    if failure and counts:
        return {'usable': False, **failure}
    usable, reason = status
    return {'usable': usable, 'reason': reason, **({'sandbox': failure} if failure else {})}


def agent_state(status, offline=False):
    """(True | False | None, reason) of the {usable, reason} of claude_status or codex_status.

    None: the driver cannot check it, for example in a sandbox without network (offline), so
    it never blocks.
    """
    why = status['reason']
    unchecked = why in (CLAUDE_UNCHECKED, CODEX_UNCHECKED) or (
        offline and why in (CLAUDE_LOGGED_OUT, CODEX_LOGGED_OUT))
    return True if status['usable'] else None if unchecked else False, why


def command_found(repo, command, env=None):
    """True when PATH has command, or the repository has it as a file that can start.

    env: the environment of the PATH lookup, else the one of this process.
    """
    if which(command, env):
        return True
    if not repo:
        return False
    path = Path(repo) / command
    return path.is_file() and (common.WINDOWS or os.access(path, os.X_OK))


def codex_command_problem(repo, cfg, env=None):
    """Why the configured codex_command cannot run the Codex executor, or None."""
    if cfg.get('codex_sandbox') == 'read-only':
        # unset means danger-full-access for the Codex executor; an explicit value wins
        return 'codex_sandbox is read-only, so Codex cannot write or commit the tasks'
    command = cfg.get('codex_command') or 'codex'
    if not command_found(repo, command, env):
        # this text reaches doctor, config-summary and the errors of a start
        return f'codex_command is missing or not executable ({redact("codex_command", command)})'
    return None


def codex_routed(repo, cfg):
    """True when Codex runs through the router (the agrouter wrapper as codex_command)."""
    wrapper = parse_wrapper(repo, cfg.get('codex_command'))
    return bool(wrapper and wrapper['routes'])


def codex_fallback_blocker(repo, cfg, cli_args=(), env=None):
    """Respect the configured sandbox and preserve routing when switching executors."""
    for i, arg in enumerate(cli_args):
        if arg in ('--external-only', '--codex-only', '-e', '-c'):
            return 'external-only review requires Claude; log in or skip the external review'
        if arg.startswith('--external-review-tool='):
            tool = arg.split('=', 1)[1]
        elif arg == '--external-review-tool' and i + 1 < len(cli_args):
            tool = cli_args[i + 1]
        else:
            continue
        if tool != 'none':
            return 'explicit external review requires Claude; log in or skip the external review'
    problem = codex_command_problem(repo, cfg, env)
    if problem:
        return f'{problem}; use autopilot-setup to configure the Codex executor'
    if ROUTER in cfg.get('claude_command', '') and not codex_routed(repo, cfg):
        return 'Codex routing wrapper is not configured; use autopilot-setup for the Codex executor'
    return None


def custom_command(repo, cfg, name):
    """True when the config starts another program than the CLI of this name or the router, so
    the login of that CLI says nothing."""
    command = (cfg.get(f'{name}_command') or '').strip()
    if not command or base_command(command) == ROUTER \
            or (name == 'codex' and codex_routed(repo, cfg)):
        return False
    return '/' in command or '\\' in command or base_command(command) != name


def command_state(repo, cfg, name, checked, env=None):
    """(True | False | None, reason) of the command that a run starts for the agent `name`.

    checked: the state of the CLI `name` itself. A command of the user (custom_command) has no
    login check: only a missing one is False. A configured file or wrapper must exist.
    """
    command = (cfg.get(f'{name}_command') or '').strip()
    # the bare name of the CLI or the router: the checks of those two say if it is there
    if command not in ('', name, ROUTER) and not command_found(repo, command, env):
        key = f'{name}_command'
        return False, f'{key} is missing or not executable ({redact(key, command)})'
    if custom_command(repo, cfg, name):
        return None, f'autopilot cannot check the login of {name}_command'
    return checked


def executor_state(repo, cfg, name, checked, fallback=False, cli_args=(), env=None):
    """(True | False | None, reason) of the agent `name` as the executor of a run.

    The gate, setup-check and the launch all ask here. checked: (True | False | None, reason)
    of the CLI `name` (installed, starts, login). fallback: Codex takes over from Claude, with
    the runner flags cli_args. None never blocks.
    """
    problem = None
    if name == 'codex':
        problem = codex_fallback_blocker(repo, cfg, cli_args, env) if fallback \
            else codex_command_problem(repo, cfg, env)
    return (False, problem) if problem else command_state(repo, cfg, name, checked, env)


def codex_fallback_args(cli_args, design=True):
    """Clear Claude phase selections; design is false for a runner without --design-model."""
    result, skip = [], False
    flags = ('--plan-model', '--design-model', '--task-model', '--review-model')
    for arg in cli_args:
        if skip:
            skip = False
        elif arg in flags:
            skip = True
        elif arg == '--codex' or any(arg.startswith(f + '=') for f in flags):
            continue
        else:
            result.append(arg)
    return result + ['--codex'] + [f + '=:' for f in flags if design or f != flags[1]]


def plan_review_pick(executor, offered, external_tool='codex', revised=0, what='plans'):
    """The answer to the runner's plan (or design, what='designs') review pick on no reply.

    The runner asks the question itself (External reviewer, Same agent, Skip review) and
    autopilot relays it; this recommendation only keeps an unattended flow moving, and the
    user picks another reviewer (or none) in the chat. `offered` maps each reviewer option to
    (usable, reason). The external reviewer comes first, then the same agent, so a missing
    reviewer downgrades the review instead of dropping it. After a round that revised the
    plan, skip: one review round is enough without the user.
    """
    options = [{'option': name, 'usable': offered.get(name, (False,))[0],
                'reason': offered.get(name, (False, None))[1]}
               for name in (REVIEW_EXTERNAL, REVIEW_SAME)]
    options.append({'option': REVIEW_SKIP, 'usable': True, 'reason': None})

    def result(option, why):
        return {'options': options, 'recommended': option, 'recommended_why': why}

    if revised:
        return result(REVIEW_SKIP, f'one review round already revised the {what[:-1]}')
    want = REVIEW_EXTERNAL
    names = {REVIEW_EXTERNAL: f'the external review tool ({external_tool})',
             REVIEW_SAME: f'the same agent ({executor}, read-only)'}
    for option in (REVIEW_EXTERNAL, REVIEW_SAME):
        ok, why = offered.get(option, (False, 'not offered'))
        if ok:
            if option == want:
                return result(option, f'{names[option]} reviews {what} here')
            reason = offered.get(want, (False, 'not offered'))[1] or 'not offered'
            return result(option, f'{want} is not usable ({reason}); {names[option]} reviews instead')
    return result(REVIEW_SKIP, 'no reviewer is usable: ' + '; '.join(
        f"{o['option']}: {o['reason']}" for o in options[:2]))


def runner_has_plan_review(cli):
    """True when the runner reviews plans itself; None when its version cannot be read."""
    if os.environ.get('AUTOPILOT_PLAN_REVIEW') in ('0', '1'):  # tests and unusual builds
        return os.environ['AUTOPILOT_PLAN_REVIEW'] == '1'
    version = runner_version(tool_info(cli)['version'] if cli else None)
    return None if version is None else version >= PLAN_REVIEW_MIN


def design_supported(version_text):
    """True, False (an older runner) or None (unknown); AUTOPILOT_DESIGN=0|1 wins."""
    if os.environ.get('AUTOPILOT_DESIGN') in ('0', '1'):
        return os.environ['AUTOPILOT_DESIGN'] == '1'
    version = runner_version(version_text)
    return None if version is None else version >= DESIGN_MIN


def runner_has_design(cli):
    """design_supported for the version record of `cli`; an override needs no record."""
    override = os.environ.get('AUTOPILOT_DESIGN') in ('0', '1')
    return design_supported(None if override or not cli else tool_info(cli)['version'])


def base_command(command):
    """'claude' from '/usr/bin/claude', 'C:\\bin\\claude.cmd' or an empty command (the default)."""
    name = re.split(r'[\\/]', (command or '').strip())[-1]
    return re.sub(r'(?i)\.(exe|cmd|bat)$', '', name)


def review_resume(version, cfg, executor='claude', repo=None):
    """Whether a retried review round resumes its session: {'resumes', 'reason'}.

    The runner (v1.7.0-windows.5+) resumes the session of a review round on a rate-limit wait, a
    transient retry or a session timeout. For Claude it does so only with claude, or agrouter
    with "exec claude" first in claude_args, and not with --no-session-persistence. For Codex,
    v1.7.0-windows.5 needs codex itself. A runner with the session resume (resumematch) resumes
    with every codex_command, but not through a wrapper of repo that drops the resume arguments;
    a restart of such a runner can also resume the round. resumes is None when the runner version
    is unknown.
    """
    if version is None:
        return {'resumes': None, 'reason': 'the runner version is unknown'}
    if tuple(version) < REVIEW_RESUME_MIN:
        return {'resumes': False, 'reason': 'the runner is older than v1.7.0-windows.5'}
    if executor == 'codex':
        command = cfg.get('codex_command')
        name = base_command(command)
        if name in ('', 'codex'):  # the CLI itself: no wrapper to read
            return {'resumes': True, 'reason': None}
        if session_resume(version) != 'yes':
            return {'resumes': False, 'reason': f'codex_command runs {name}, not codex: routed '
                                                'Codex review rounds start a new session on a '
                                                'retry'}
        wrapper = parse_wrapper(repo, command) if repo else None
        if wrapper and not wrapper['forwards']:
            return {'resumes': False, 'reason': 'the Codex wrapper does not forward the resume '
                                                'arguments, so a review round starts a new '
                                                'session'}
        return {'resumes': True, 'reason': None}
    args = (cfg.get('claude_args') or '').split()
    if '--no-session-persistence' in args:
        return {'resumes': False, 'reason': 'claude_args has --no-session-persistence'}
    name = base_command(cfg.get('claude_command'))
    if name in ('', 'claude') or (name == ROUTER and args[:2] == ['exec', 'claude']):
        return {'resumes': True, 'reason': None}
    if name == ROUTER:
        return {'resumes': False, 'reason': 'claude_args does not start with "exec claude"'}
    return {'resumes': False, 'reason': f'claude_command runs {name}, not claude or agrouter'}


def tools_used(meta):
    """The CLIs whose account a session (its session.json) uses, as a list of `claude` and `codex`.

    Its executor, and Codex when that is the external review tool of a Claude run. The tool in the
    runner argv wins over the config; an unreadable config sets nothing. A decision model: executor.
    """
    if decidelaunch.is_decide(meta) or meta.get('executor') == 'codex':
        return [meta.get('executor') or 'claude']  # no external review
    argv, tool = [str(arg) for arg in meta.get('argv') or []], None
    for arg, after in zip(argv, [*argv[1:], None]):
        flag, _, value = arg.partition('=')
        if flag == '--external-review-tool':
            tool = value or after
    if tool is None:
        try:
            tool = review_tool(runner_settings(cli_config_paths(meta.get('repo'))))
        except (OSError, ValueError):
            tool = review_tool({})
    return ['claude', 'codex'] if tool == 'codex' else ['claude']


def review_capability(repo, cfg=None, existing=False):
    """What can review and work here: the runner's external code review, its plan review and
    the executor.

    Codex has one state for each use, so that a failed sandbox of one never changes the other:
    `codex` for reviews and `codex_executor` for the work. existing: a new session of an
    existing flow, where a failed sandbox does not change the work.
    """
    cfg = cfg if cfg is not None else runner_settings(cli_config_paths(repo))
    rcfg = merged(router_config_paths(repo))
    executor = executor_of(cfg)
    # "[cli.X] enabled = false" only matters where X is reached through the router: a direct
    # (No router) codex_command or claude_command runs the CLI without asking agrouter
    codex_ok, codex_why = codex_status(rcfg if codex_routed(repo, cfg) else None)
    claude_ok, claude_why = claude_status(rcfg if ROUTER in cfg.get('claude_command', '') else None)
    # a command of the user may not be Codex at all, and a Codex that cannot work needs no check
    checked = (codex_ok or codex_why == CODEX_UNCHECKED) \
        and not custom_command(repo, cfg, 'codex')
    review_failure, work_failure = (sandbox_failure(mode) if checked else None
                                    for mode in sandbox_modes(dict(cfg, executor=executor)))
    review = codex_use((codex_ok, codex_why), review_failure)
    work = codex_use((codex_ok, codex_why), work_failure, counts=not existing)
    tool = review_tool(cfg)
    if executor == 'codex':
        code = {'tool': 'none', 'usable': False, 'reason': 'skipped by the Codex executor'}
    elif tool == 'codex':
        code = {'tool': 'codex', 'usable': review['usable'], 'reason': review['reason']}
    elif tool == 'custom':
        script = cfg.get('custom_review_script', '')
        ok = bool(script) and Path(script).expanduser().exists()
        code = {'tool': 'custom', 'usable': ok, 'reason': None if ok else 'custom script missing'}
    else:
        code = {'tool': 'none', 'usable': False, 'reason': 'external review is off'}
    usable = {'codex': (work['usable'], work['reason']), 'claude': (claude_ok, claude_why)}
    offline = common.detect_host()['network_disabled']
    state, why = executor_state(repo, cfg, executor, agent_state(
        dict(zip(('usable', 'reason'), usable[executor])), offline))
    # the runner's plan review: External reviewer is its external review tool (never under the
    # Codex executor), Same agent is the planner executor, read-only
    offered = {REVIEW_EXTERNAL: (code['usable'], code['reason']),
               REVIEW_SAME: usable[executor]}
    plan = {'by': 'runner', 'external_tool': code['tool']}
    plan.update(plan_review_pick(executor, offered, code['tool']))
    run_ok, run_why = usable[executor]
    # installed and logged in is not enough: the runner must be able to start the configured
    # command, and codex must be able to write (the same checks the Claude fallback uses)
    if state is False and (run_ok or custom_command(repo, cfg, executor)):
        run_ok, run_why = False, why
    fallback = 'codex' if executor == 'claude' and not run_ok and work['usable'] else None
    # usable: the check passed. state: None when the driver cannot tell, which never blocks
    execution = {'configured': executor, 'usable': run_ok, 'state': state,
                 'reason': run_why, 'fallback': fallback,
                 'fallback_blocker': codex_fallback_blocker(repo, cfg) if fallback else None}
    return {'code_review': code, 'plan_review': plan, 'execution': execution,
            'codex': review, 'codex_executor': work,
            'claude': {'usable': claude_ok, 'reason': claude_why}}


def spec_problems(executor, cfg, catalog=None):
    """Phase model specs that name the other executor's models (often inherited globally),
    and Codex efforts the runner drops or the model does not support."""
    problems = []
    wrong = CLAUDE_FAMILY if executor == 'codex' else CODEX_FAMILY
    for key in PHASE_MODEL_KEYS:
        model = cfg.get(key, '').split(':')[0].strip()
        if model and wrong.search(model):
            problems.append(f'{key} = {cfg[key]} names a model the {executor} executor cannot '
                            f'run (often inherited from the global config): set it to ":" or a '
                            f'{executor} model in .ralphex/config')
    if executor != 'codex':
        return problems
    base_model = cfg.get('codex_model', '').strip()
    base_effort = cfg.get('codex_reasoning_effort', '').strip()
    for key in PHASE_MODEL_KEYS:
        spec = cfg.get(key, '')
        model, _, effort = spec.partition(':')
        model, effort = model.strip() or base_model, effort.strip()
        if effort.lower() == 'max':
            # ResolveCodexModelEffort drops a phase-level "max" and keeps codex_reasoning_effort;
            # a base codex_reasoning_effort = max (or ultra anywhere) reaches codex unchanged
            problems.append(f'{key} = {spec}: the runner drops a phase-level "max" effort for codex '
                            f'and keeps codex_reasoning_effort ({base_effort or "routed"}); set '
                            f'codex_reasoning_effort = max, or another effort the model supports')
        elif effort:
            problems += effort_problem(key, spec, model, effort, catalog)
    if base_effort:
        problems += effort_problem('codex_reasoning_effort', base_effort, base_model, base_effort,
                                   catalog)
    return problems


def effort_problem(key, value, model, effort, catalog):
    """An effort the catalog says the model does not support (unknown models pass)."""
    if not model or not catalog:
        return []
    entry = next((m for m in catalog.get('codex', []) if model == m['name']
                  or model in [a.strip() for a in m['aliases'].split(',')]), None)
    if not entry or not entry['efforts'] or effort in entry['efforts']:
        return []
    return [f'{key} = {value}: {model} supports efforts {", ".join(entry["efforts"])} '
            f'(router catalog), not "{effort}"']


def router_settings(defaults, paths):
    """{section: {key: value}} as agrouter merges them.

    defaults: a commented copy of the embedded defaults (a template), whose uncommented text is
    the lowest layer. The active lines of paths then override per section and key, so a partial
    override (one model disabled, one effort list changed) keeps every other model.
    """
    text = '\n'.join(re.sub(r'^\s*[#;]\s?', '', l) for l in config_lines(defaults))
    data = {}
    for section, key, value in ini_active(text):
        data.setdefault(section or '', {})[key] = unquote(value)
    for section, values in merged(paths).items():
        data.setdefault(section, {}).update({k: unquote(v) for k, v in values.items()})
    return data


def router_catalog(repo):
    """Models per CLI as agrouter merges them: embedded defaults, then global, then local.

    The embedded defaults are not exposed by the router; the installed global config is a
    commented copy of them, so it stands in for that layer.
    """
    paths = router_config_paths(repo)
    data = router_settings(read_config(paths[0]) if paths[0].exists() else '', paths)
    models = {}
    for section, values in data.items():
        if not section.startswith('model.') or is_false(values.get('enabled')):
            continue
        cli = values.get('cli', '?')
        if is_false(data.get(f'cli.{cli}', {}).get('enabled')):
            continue
        models.setdefault(cli, []).append({
            'name': values.get('name', section[6:]),
            'aliases': values.get('aliases', ''),
            'efforts': [e.strip() for e in values.get('efforts', '').split(',') if e.strip()],
            'about': values.get('description', '')[:160],
        })
    return models, [str(p) for p in paths if p.exists()]


def cmd_catalog(args):
    models, sources = router_catalog(common.git_root())
    emit({'models': models, 'source': sources})
