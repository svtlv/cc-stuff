"""The repository config problems and the doctor and config-summary commands."""
import json
import re
import shlex
import shutil
import sys
from pathlib import Path

from . import (capabilities, classifier, common, configchanges, gate, jobs, notify, resumematch,
               sleepguard, tools, wake, watchdog)
from .patterns import ROUTER_SOURCES_MIN
from .common import detect_host, die, emit, ROUTER, state_root, WRAPPER_VERSION
from .findcli import find_cli
from .ini import (cli_config_paths, ini_active, is_false, merged, redact, router_config_paths,
                  runner_settings, PHASE_MODEL_KEYS)
from .timing import autopilot_config_paths, load_policy, POLICY
from .templates import OBSOLETE_SECTIONS
from .docsconfig import claude_docs, doc_drift, parse_wrapper
from .updates import (install_via, latest_versions, pending_updates, runner_version, skip_updates,
                      tool_info)
from .capabilities import (codex_routed, review_capability, review_resume, router_catalog,
                           runner_has_design, runner_has_plan_review, sandbox_advice,
                           spec_mode, spec_problems)
from .gate import repo_config_states, routes_through_router
from .sessions import list_sessions
from .layout import detect_layout


# the "Long Context" keys setup writes into .agrouter/config for a repository that routes
# with docs through TypeSafe (config-recipes.md); the global config keeps the short context
LONG_CONTEXT_KEYS = (('classifier.typesafe', 'long_context', 'true'),
                     ('classifier.typesafe', 'request_tokens', '128000'),
                     ('classifier.typesafe', 'bytes_per_token', '2.5'),
                     ('agrouter', 'timeout', '120s'))


LAUNCH_NOTE = ('preferred is the method a new launch tries first, from the tools found; a tool can '
               'be present and still fail (for example systemd-run with no user bus), so the '
               'method that a session recorded is the real one')
SLEEP_NOTE = ('the assertion stops only the automatic idle sleep while a run is active; a sleep '
              'that the user starts (lid close, sleep command) still stops the run and its limit '
              'retries')
WAKE_NOTE = 'autopilot cannot confirm that this host continues a limited chat on its own'
# what the watchdog does at the wake time, for each target of `wake.fallback_target`
WAKE_FALLBACKS = {'tab': 'types a line into this {} tab',
                  'agent': 'sends a line to this Orca chat with `orca agent send`',
                  'notification': 'shows a desktop notification'}


def wake_report():
    """`{auto_continue, fallback, text}` of a usage limit of the chat. No host can be asked
    whether it continues a limited chat, so `auto_continue` is always `unconfirmed`. `fallback`
    is the target of this terminal for the wake line of the watchdog, and `text` says both."""
    target, kind = wake.fallback_target()
    if target == 'none':
        text = (f'{WAKE_NOTE}, and this terminal has no fallback (no tab to type into, no Orca '
                'chat, no notification tool): after the reset, send a message in the chat')
    else:
        text = (f'{WAKE_NOTE}. Fallback: at the reset the autopilot watchdog '
                f'{WAKE_FALLBACKS[target].format(kind)}')
    return {'auto_continue': 'unconfirmed', 'fallback': target, 'text': text}


def active_launches(sessions):
    """The recorded launch of each active session: method, label, the session variables that
    remained (`host_vars`, empty when the environment is clean), the kept account names (names
    only, never values) and the sleep guard of that run. A session from before the launch record
    shows `method: null`."""
    out = []
    for row in sessions:
        meta = common.read_json(state_root() / 'sessions' / row['session'] / 'session.json', {})
        launch = (meta or {}).get('launch')
        launch = launch if isinstance(launch, dict) else {}
        out.append({'session': row['session'], 'method': launch.get('method'),
                    'label': launch.get('label'), 'host_vars': launch.get('host_vars'),
                    'kept_account_vars': launch.get('kept_account_vars'),
                    'sleep_guard': launch.get('sleep_guard')})
    return out


def sleep_guard_report(launches):
    """`{tool, available, reason, note}` of the sleep assertion.

    `reason` is the reason of a guard that failed in an active session; else the reason that
    this system has no tool for it; else null. Starts nothing.
    """
    found = sleepguard.availability()
    failed = [(x['sleep_guard'] or {}).get('reason') for x in launches
              if isinstance(x['sleep_guard'], dict) and not x['sleep_guard'].get('active')]
    reason = next((text for text in failed if text), None) or found['reason']
    return {'tool': found['tool'], 'available': found['available'], 'reason': reason,
            'note': SLEEP_NOTE}


def routing_docs(repo, cfg):
    """The docs the router gets: --doc files in claude_args and the Codex wrapper's docs."""
    docs = claude_docs(cfg.get('claude_args')) if ROUTER in cfg.get('claude_command', '') else []
    wrapper = parse_wrapper(repo, cfg.get('codex_command'))
    if wrapper and wrapper['routes']:
        docs += wrapper['docs'] + wrapper['doc_dirs']
    return sorted(set(docs))


def missing_long_context(repo, cfg):
    """The long-context keys the repository router config lacks, as '[section] key = value'.

    Empty unless the repository routes with docs through the TypeSafe classifier and its
    router config does not set long_context = true. Only the repository file counts:
    teammates and CI may have no global config, and the global one stays on the short context.
    """
    router = Path(repo) / '.agrouter/config'
    if not router.exists() or not routes_through_router(repo, cfg) or \
            not routing_docs(repo, cfg):
        return []
    provider = merged(router_config_paths(repo)).get('agrouter', {}).get(
        'classifier_provider', 'typesafe')
    if provider.strip('"\'') != 'typesafe':
        return []
    local = merged([router])

    def value(section, key):
        return str(local.get(section, {}).get(key, '')).strip('"\'').lower()

    if value('classifier.typesafe', 'long_context') == 'true':
        return []
    return [f'[{sec}] {key} = {want}' for sec, key, want in LONG_CONTEXT_KEYS
            if value(sec, key) != want]


def tracked_state(repo, path):
    if not (Path(repo) / path).exists():
        return 'missing'
    code, out = common.run_quiet(['git', 'status', '--porcelain', '--', path], cwd=repo)
    if code != 0:
        return 'unknown'
    if not out:
        return 'committed'
    return 'untracked' if out.startswith('??') else 'modified'


def source_of(key, glob, local):
    """Where the value of a runner key comes from: `local`, `global` or `default`."""
    return 'local' if key in local else 'global' if key in glob else 'default'


def phase_sources(global_paths, local_paths):
    """{key: source} of each phase model key that a config file sets. The caller gives the paths,
    because `doctor` honors `--config-dir` and `config-summary` does not."""
    glob, local = runner_settings(global_paths), runner_settings(local_paths)
    return {key: source_of(key, glob, local) for key in PHASE_MODEL_KEYS
            if key in glob or key in local}


def cmd_config_summary(args):
    """Current repository setup, property by property, with where each value comes from."""
    repo = common.git_root()
    if not repo:
        die('not inside a git repository')
    cpaths, rpaths = cli_config_paths(repo), router_config_paths(repo)
    glob, local = runner_settings(cpaths[:1]), runner_settings(cpaths[1:])
    eff = runner_settings(cpaths)

    def prop(key, default=None):
        return {'value': eff.get(key, default), 'source': source_of(key, glob, local)}

    executor = capabilities.executor_of(eff)
    wrapper = parse_wrapper(repo, eff.get('codex_command'))
    rlocal = merged([rpaths[1]])
    rall = merged(rpaths)
    classified = classifier.state(repo)
    provider = classified['provider']
    unreadable = []
    policy, defaults = load_policy(unreadable), {k: v[0] for k, v in POLICY.items()}
    drift = doc_drift(repo, eff.get('claude_args', ''), eff.get('codex_command')) \
        if ROUTER in eff.get('claude_command', '') else None
    issues = (missing_repo_configs(repo, eff) if cpaths[1].exists() else []) \
        + spec_problems(executor, eff, router_catalog(repo)[0]) \
        + ([f'doc drift: {drift}'] if drift else []) \
        + [f'the response time [timeouts] {key} cannot be read, so the built-in time applies: '
           'correct the line' for key in unreadable]
    summary = {
        'configured': cpaths[1].exists(),
        'executor': dict(prop('executor', 'claude'), value=executor),
        'router': {'claude': ROUTER in eff.get('claude_command', ''),
                   'codex': bool(wrapper and wrapper['routes'])},
        'phases': {k: dict(prop(k), mode=spec_mode(eff.get(k)))
                   for k in PHASE_MODEL_KEYS},
        'codex_model': prop('codex_model'), 'codex_reasoning_effort': prop('codex_reasoning_effort'),
        'docs': {'claude_args': claude_docs(eff.get('claude_args')), 'wrapper': wrapper},
        'external_review': ('skipped (codex executor)' if executor == 'codex'
                            else capabilities.review_tool(eff)),
        'reviews': review_capability(repo, eff),
        'codex_sandbox': prop('codex_sandbox'),
        'limits': {k: prop(k) for k in ('wait_on_limit', 'idle_timeout', 'session_timeout')},
        'router_local': {
            'file': str(rpaths[1]), 'exists': rpaths[1].exists(),
            'timeout': rlocal.get('agrouter', {}).get('timeout'),
            'long_context': rlocal.get(f'classifier.{provider}', {}).get('long_context'),
            'request_tokens': rlocal.get(f'classifier.{provider}', {}).get('request_tokens'),
            'bytes_per_token': rlocal.get(f'classifier.{provider}', {}).get('bytes_per_token'),
            'long_context_missing': missing_long_context(repo, eff),
            'disabled_clis': sorted(s[4:] for s, v in rall.items()
                                    if s.startswith('cli.') and s.count('.') == 1
                                    and is_false(v.get('enabled'))),
        },
        'classifier': classified,
        'notifications': notify.state(repo)['on'],
        'response_times': {k: v['timeout'] for k, v in policy.items()
                           if v['timeout'] != defaults[k]},
        'issues': issues,
        'files': {f: tracked_state(repo, f) for f in
                  ('.ralphex/config', '.agrouter/config', '.autopilot/config',
                   (wrapper or {}).get('path') or '.ralphex/scripts/codex-agrouter.sh')},
    }
    emit(summary)


def config_line(path, state):
    """The line about a missing or partial repository config."""
    what = {'.ralphex/config': 'runner config', '.agrouter/config': 'router config',
            '.autopilot/config': 'autopilot config'}[path]
    if state == 'missing':
        return f'this repository has no {what} ({path}): run autopilot-setup repo'
    return (f'the {what} ({path}) is partial (not from the template): '
            'run autopilot-setup to upgrade it with config-init --merge')


def missing_repo_configs(repo, cfg):
    """Repository configs setup writes so a clone runs without any global config but the key."""
    issues = [config_line(path, state)
              for path, state in repo_config_states(repo, cfg).items() if state != 'full']
    router = Path(repo) / '.agrouter/config'
    if router.exists() and not any(sec == 'agrouter' and k == 'classifier_provider'
                                   for sec, k, _ in ini_active(router.read_text(encoding='utf-8'))):
        issues.append('the router config (.agrouter/config) does not set '
                      '[agrouter] classifier_provider: users without a global config '
                      'would route with the default provider')
    short = missing_long_context(repo, cfg)
    if short:
        issues.append('router: short context; long task prompts fail with request_too_long: '
                      f"set {', '.join(short)} in .agrouter/config (autopilot-setup reconfigure)")
    if codex_routed(repo, cfg):
        prefix = merged(router_config_paths(repo)).get(
            'cli.codex.availability.limits', {}).get('error_prefix')
        if prefix is not None and prefix.strip('"\'') != 'ERROR: agrouter: ':
            issues.append(f'the Codex quota prefix is {prefix}, not "ERROR: agrouter: ": the '
                          'runner would stop on a Codex limit instead of waiting; set it in '
                          '.agrouter/config')
    own = Path(repo) / '.autopilot/config'
    old = sorted({f'[{sec}] {k}' for sec, k, _ in ini_active(own.read_text(encoding='utf-8'))
                  if sec in OBSOLETE_SECTIONS}) if own.exists() else []
    if old:
        issues.append(f"the autopilot config (.autopilot/config) sets {', '.join(old)}, which "
                      'autopilot no longer reads (only [timeouts] is configurable; names, '
                      'updates and wake are fixed; there is no compaction step): remove them')
    return issues


def wrapper_problems(repo, cfg):
    """(setup lines, warnings) about the Codex wrapper.

    An old generated wrapper is a setup line: `AP upgrade-wrapper` clears it. A hand-written
    wrapper that may drop arguments is a warning: setup never changes a hand-written wrapper.
    """
    wrapper = parse_wrapper(repo, cfg.get('codex_command'))
    if not wrapper:
        return [], []
    if wrapper['style'] == 'autopilot':
        if wrapper['version'] is not None and wrapper['version'] < WRAPPER_VERSION:
            return [f"the Codex wrapper {wrapper['path']} is version {wrapper['version']} "
                    f'(current {WRAPPER_VERSION}): run AP upgrade-wrapper'], []
        return [], []
    if wrapper['forwards']:
        return [], []
    return [], [f"the hand-written Codex wrapper {wrapper['path']} could not be seen to forward "
                'all arguments (a heuristic check): ralphex resumes a Codex session through '
                'codex_command as `exec <options> resume <id> -`, so the wrapper must pass every '
                'argument on (see "Codex session resume" in config-recipes.md)']


def agent_states(info):
    """{claude|codex: (True | False | None, reason)} for the login rule of the gate."""
    reviews, offline = info.get('reviews'), info['host']['network_disabled']
    states = {}
    for row in info['tool_check']['tools']:
        name = row['name']
        if row['group'] != 'agents' or name not in tools.AGENTS:
            continue
        if not row['found']:
            states[name] = False, f'{name} is not installed'
        elif row['starts'] is False:
            states[name] = False, f'{name} does not start'
        elif row['fits'] is False:
            states[name] = False, f'{name} is older than the runner needs'
        elif reviews:
            use = reviews['codex_executor' if name == 'codex' else name]
            states[name] = capabilities.agent_state(use, offline)
        else:  # outside a repository there are no review checks
            states[name] = row['login'], f'{name} is not logged in'
    return states


def review_lines(reviews, executor):
    """(lines, fixes, agent_lines, item_names) of setup_incomplete from the review capability.

    A line of a failed Codex sandbox names the error and the commands that repair it; fixes
    holds those commands as the fix of its item.
    """
    lines, fixes, agent_lines, item_names = [], {}, set(), {}
    execution, work, review = (reviews[key] for key in ('execution', 'codex_executor', 'codex'))
    # the repair of each use whose sandbox check failed, else None
    work_repair, review_repair = (sandbox_advice(use) if 'fix' in use else None
                                  for use in (work, review))

    def say(text, repair=None):
        lines.append(text)
        if repair:
            fixes[text] = repair

    if not execution['usable'] and execution['state'] is not None:  # None: not checked
        broken = work_repair if executor == 'codex' else None
        action = broken or ((execution['fallback_blocker'] or 'this run can fall back to Codex')
                            if execution['fallback'] else 'run autopilot-setup or log in')
        say(f"{execution['reason']}: {action}", broken)
        agent_lines.add(lines[-1])
    code_review = reviews['code_review']
    if code_review['tool'] == 'codex' and not code_review['usable']:
        repair = f'{review_repair}; ' if review_repair else ''
        say(f"external code review uses codex, but {code_review['reason']}: runs will skip it "
            f'({repair}or set external_review_tool = none)', review_repair)
        item_names[lines[-1]] = 'review_model'
    # Codex cannot take over from Claude; one line for each error is enough
    if work_repair and executor == 'claude' and (
            not execution['usable'] or code_review['reason'] != work['reason']):
        say(f"Codex cannot take over from Claude: {work['reason']}: {work_repair}", work_repair)
        if not execution['usable']:
            agent_lines.add(lines[-1])
    return lines, fixes, agent_lines, item_names


def setup_state(repo, cfg, info, covered, agent_lines, item_names, cli_args=(), item_fixes=None):
    """setup_gate and setup_case of a doctor report.

    The setup_incomplete lines become optional items, but for those that a required item says
    already: the covered lines, and the agent_lines when the `agent` item is open. item_names:
    {line: item name} for a line that has its own one. item_fixes: {line: fix} in the same way.
    `epic` holds the item `epic_runner` of an old runner: it is no required or optional item, so
    `ready` and `setup_case` ignore it.
    """
    rows = info['tool_check']['tools']
    required = gate.required_items(repo, cli_args=cli_args)
    if not any(entry['item'] == 'agent' for entry in required):
        work = (info.get('reviews') or {}).get('codex_executor') or {}
        required += gate.login_items(repo, cfg, info['cli_config']['executor'], agent_states(info),
                                     cli_args, sandbox_advice(work) if 'fix' in work else None)
    listed = {entry['item'] for entry in required}
    required += [entry for entry in gate.broken_tool_items(rows) if entry['item'] not in listed]
    required += gate.repo_tool_items(rows)
    if any(entry['item'] == 'agent' for entry in required):
        covered = covered | agent_lines

    item_fixes = item_fixes or {}
    optional = [gate.item(item_names.get(text, 'advice'), text, item_fixes.get(text, gate.SETUP))
                for text in info['setup_incomplete'] if text not in covered]
    optional += [gate.item(f"update:{update['tool']}", f"{update['tool']} {update['installed']} "
                           f"has a newer release: {update['latest']}",
                           'upgrade it with autopilot-setup tools')
                 for update in info.get('updates', [])]
    optional += gate.change_items(repo, gate.router_needed(repo, cfg), cli_args)[1]
    host_clis = gate.host_cli_items(rows)
    optional += host_clis
    if not info['notify']['on'] and not info['notify']['unknown']:
        optional.append(gate.item('notifications', 'notifications are off',
                                  'turn on a channel with autopilot-setup, or skip this'))
    drift = info['cli_config'].get('doc_drift')
    if drift:
        files = '; '.join(f"{kind}: {', '.join(docs)}" for kind, docs in drift.items() if docs)
        optional.append(gate.item('doc_drift', f'the --doc files of claude_args differ ({files})',
                                  'correct claude_args with autopilot-setup'))
    secrets = info['readable_secret_files']
    optional += [gate.item(f'secret_file:{path}', f'other users can read the secret in {path}',
                           f'run: chmod 600 {shlex.quote(path)}') for path in secrets]
    configured = (info['cli_config']['global_exists'] or info['cli_config']['local_exists']
                  or info['router_config']['global_exists'])
    problems = bool(info['setup_incomplete'] or drift or secrets or host_clis)
    return {'setup_gate': {'required': required, 'optional': optional, 'ready': not required,
                           'epic': gate.epic_items()},
            'setup_case': gate.setup_case(required, configured, problems)}


def cmd_doctor(args):
    if args.repo_tools and not args.setup:
        die('--repo-tools needs --setup')
    try:
        entries = tools.read_list(args.repo_tools) if args.repo_tools else []
    except (OSError, ValueError) as exc:
        die(f'cannot read the tool list {args.repo_tools}: {exc}')
    repo = common.git_root()
    cli = find_cli()
    cli_args = getattr(args, 'cli_args', ())  # the runner flags of the request, after `--`
    cfg = gate.effective_config(repo, cli_args)
    # first: with --setup it reads each tool version into the cache again, for the reads below
    tool_check = tools.report(repo, entries, full=args.setup, cfg=cfg)
    info = {
        'host': detect_host(),
        'os': sys.platform,
        'python': sys.version.split()[0],
        'cli': tool_info(cli) if cli else {'path': None, 'version': None},
        'router': tool_info(ROUTER),
        'tools': {n: bool(shutil.which(n)) for n in
                  ('claude', 'codex', 'brew', 'apt', 'dnf', 'gh', 'git', 'fzf')},
        'repo': repo,
        'docs_layout': None,
    }
    if cli:
        info['cli']['name'] = Path(cli).name
    if repo:
        _, status = common.run_quiet(['git', 'status', '--porcelain'], cwd=repo)
        _, branch = common.run_quiet(['git', 'branch', '--show-current'], cwd=repo)
        info['repo_clean'] = not status
        info['branch'] = branch
        info['docs_layout'] = detect_layout(repo)
    cpaths, rpaths = gate.config_paths(repo, cli_args), router_config_paths(repo)
    info['cli_config'] = {
        'global': str(cpaths[0]), 'global_exists': cpaths[0].exists(),
        'local': str(cpaths[1]) if repo else None,
        'local_exists': bool(repo) and cpaths[1].exists(),
        'effective': {k: redact(k, cfg[k]) for k in (
            'claude_command', 'claude_args', 'executor', 'codex_command', 'plan_model',
            'design_model', 'task_model', 'review_model', 'codex_model', 'codex_reasoning_effort',
            'external_review_tool', 'wait_on_limit', 'idle_timeout', 'plans_dir') if k in cfg},
        'uses_router': ROUTER in cfg.get('claude_command', '') + cfg.get('codex_command', ''),
        'phase_sources': phase_sources(cpaths[:1], cpaths[1:]),
    }
    executor = cfg.get('executor') or 'claude'
    info['cli_config']['executor'] = executor
    info['cli_config']['spec_problems'] = spec_problems(
        executor, cfg, router_catalog(repo)[0] if executor == 'codex' else None)
    if repo and ROUTER in cfg.get('claude_command', ''):
        info['cli_config']['doc_drift'] = doc_drift(
            repo, cfg.get('claude_args', ''), cfg.get('codex_command', ''))
    info['router_config'] = {
        'global': str(rpaths[0]), 'global_exists': rpaths[0].exists(),
        'local_exists': bool(repo) and rpaths[1].exists(),
        **classifier.state(repo),
    }
    for key in ('cli', 'router'):
        if info[key]['path']:
            info[key]['via'] = install_via(info[key]['path'])
    if args.latest or args.updates or args.skip_updates:
        if info['host']['network_disabled'] and not args.latest:
            info['updates_check'] = 'offline'
        else:
            latest, how, skipped = latest_versions(force=args.latest)
            info['updates_check'] = how if any(latest.values()) or how == 'off' else 'offline'
            if how != 'off':
                info['latest'] = latest
            updates = pending_updates(info, latest)
            if args.skip_updates:
                skip_updates(updates)
                skipped = {u['tool']: u['latest'] for u in updates}
            info['updates'] = [u for u in updates if skipped.get(u['tool']) != u['latest']]
            info['updates_skipped'] = [u for u in updates if skipped.get(u['tool']) == u['latest']]
    routed = gate.router_needed(repo, cfg)
    # the config changes of a new tool version; the gate below reads them from the record
    configchanges.detect(repo, routed, configchanges.config_files(repo, cpaths))
    missing = []
    if not cli:
        missing.append('plan runner (ralphex.windows) is not installed')
    if routed and not info['router']['path']:
        missing.append('model router (agrouter) is not installed')
    incomplete = []
    warnings = []
    covered, agent_lines, item_names, item_fixes = set(), set(), {}, {}  # for setup_state
    if cli:
        info['cli']['plan_review'] = runner_has_plan_review(cli)
        info['cli']['design'] = runner_has_design(cli)
        if info['cli']['plan_review'] is False:
            incomplete.append(f"{info['cli']['name']} {info['cli']['version']} has no plan review "
                              '(v1.7.0-windows.4 or newer): upgrade it with autopilot-setup')
        version = runner_version(info['cli']['version'])
        info['cli']['review_resume'] = review_resume(version, cfg, executor, repo)
        info['cli']['session_resume'] = resumematch.session_resume(version)
        if info['cli']['session_resume'] == 'no':
            warnings.append(f"{info['cli']['name']} {info['cli']['version']} has no session resume "
                            f'({resumematch.SESSION_RESUME_RELEASE} or newer): a restart repeats '
                            'the interrupted step; upgrade it with autopilot-setup')
    if info['router']['path']:
        version = runner_version(info['router']['version'])
        # older routers name the source only for a value left to the CLI: the rest is rebuilt
        # from the runner config
        info['router']['field_sources'] = None if version is None else \
            version[:3] >= ROUTER_SOURCES_MIN
    said = [gate.line(entry) for entry in
            gate.key_items(repo, routed) + gate.notification_items(repo, cli_args)]
    incomplete += said
    covered.update(said)
    apaths = autopilot_config_paths(repo)
    info['autopilot_config'] = {'global': str(apaths[0]), 'global_exists': apaths[0].exists(),
                                'local_exists': bool(repo) and apaths[-1].exists()}
    if repo:
        info['repo_configs'] = repo_config_states(repo, cfg)
        incomplete += missing_repo_configs(repo, cfg)
        for path, state in info['repo_configs'].items():
            if state == 'missing':
                covered.add(config_line(path, state))
            elif state == 'partial':
                item_names[config_line(path, state)] = f'partial_config:{path}'
        wrapper_setup, wrapper_warnings = wrapper_problems(repo, cfg)
        incomplete += wrapper_setup
        warnings += wrapper_warnings
        warnings += resumematch.setting_warnings(
            repo, cfg, executor, capabilities.base_command(cfg.get('claude_command')))
    info['state_dir'] = str(state_root())
    if info['host']['network_disabled']:
        incomplete.append('the shell runs in a sandbox without network: run autopilot '
                          'commands with full access (outside the sandbox)')
    for problem in info['cli_config']['spec_problems']:
        incomplete.append(problem)
    if executor == 'codex' or capabilities.review_tool(cfg) == 'codex':
        version = re.search(r'(\d+)\.(\d+)\.(\d+)', tool_info('codex')['version'] or '')
        if shutil.which('codex') and version and tuple(map(int, version.groups())) < (0, 130, 0):
            incomplete.append('codex CLI is older than 0.130.0, which the runner needs')
            if executor == 'codex':
                agent_lines.add(incomplete[-1])
    if repo:
        info['reviews'] = review_capability(repo, cfg)
        lines, fixes, agent, names = review_lines(info['reviews'], executor)
        incomplete += lines
        item_fixes.update(fixes)
        agent_lines.update(agent)
        item_names.update(names)
    info['missing_tools'] = missing
    info['setup_incomplete'] = incomplete
    info['tool_check'] = tool_check
    info['notify'] = notify.state(repo, cpaths)
    info['readable_secret_files'] = gate.readable_secret_files(repo)
    info['warnings'] = warnings + [
        f'{path} holds a secret that other users of this computer can read: run chmod 600 '
        f'{shlex.quote(path)}' for path in info['readable_secret_files']]
    info['notes'] = resumematch.model_notes(cfg)  # to know, with nothing to change
    info.update(setup_state(repo, cfg, info, covered, agent_lines, item_names, cli_args,
                            item_fixes))
    sessions = [s for s in list_sessions(repo) if s['alive']] if repo else []
    info['active_sessions'] = sessions
    info['supervisor_launch'] = {'preferred': jobs.preferred_method(), 'note': LAUNCH_NOTE}
    info['sessions'] = active_launches(sessions)
    info['sleep_guard'] = sleep_guard_report(info['sessions'])
    info['watchdog'] = watchdog.status()
    info['wake'] = wake_report()
    if args.json:
        emit(info)
        return
    for key, value in info.items():
        print(f'{key}: {json.dumps(value, ensure_ascii=False)}')
