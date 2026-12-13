"""`AP route-agent`: pick the model and effort of a worker subagent through agrouter.

Story 16. Before a worker starts, the orchestrator writes its brief to a file and runs
`AP route-agent`. The command asks agrouter for a decision (decision mode: it prints JSON and
starts nothing), maps the answer to the options of the host and prints one JSON line. The flow
never stops because of routing: a failure, an unknown value or a missing tool gives the host
default (`model` and `effort` are null) and exit code 0.

Story 9 of the design epic adds `route_decision`: the same call for the start of a decision
model (`decide.new_start`). It has the role `decider` and gives a route with a `source`
(`agrouter`, `default` or `rule`) and, for a failed call, a `fail` class (`timeout`, `error`,
`no-decision` or `config`). The reuse of a route for a retry belongs to `decideroute`.

Settled answers of Story 16 (built in, no config key):

- Q24, the Claude Code `Agent` tool takes the model words `opus`, `sonnet`, `haiku` and `fable`,
  but the decision holds a full id such as `claude-haiku-5-5`. The decision model is lowercased
  and the one family word that it contains is used. A value with no family word is looked up in
  the router catalog (`name` or `aliases` equal to it), and the family word of that entry is
  used. A value with two family words, or none that resolves, gives the host default. For Codex
  the model id passes as it is.
  A decision model start (`route_decision`) is no `Agent` call: the driver starts the CLI and
  passes `--model`, so Claude gets the id that the router chose (the catalog name of an alias).
- Q25, there is no cache (Story 9 replaced the flow cache `routes.json`, key `host|role|type`).
  Each call asks agrouter again, so a brief that differs from an earlier one gets its own route.
  The one reuse is the retry of a decision model start with the same job and brief (`decideroute`).
- A worker of type `watch` only waits. It skips agrouter: the cheapest model, effort `low`
  (`haiku` for Claude, `gpt-6-luna` for Codex), only when the router catalog enables it. The
  catalog has no prices, so the two names are fixed here.
- A repository that uses no router (`gate.router_needed`, the "No router" setup) gets the host
  default with no agrouter call, also when the user has a global classifier key. The check comes
  after the watch rule and before the call, so a switch of the router takes effect at once.
- The agrouter call has a fixed timeout of 20 seconds, so a hung router delays a worker start
  by that time at most.
- An effort passes only when the router catalog lists it for that model.
- The classifier key comes from the user's settings (global config or environment), never from
  the repository. agrouter also reads `.agrouter/config` of the repository, which could name a
  classifier `url` or an `api_key`. Then the key and the brief would go to a place that the
  repository chose. So a repository config with such a key skips the agrouter call: host default.
  The scan reads keys the way the agrouter parser does and is wider than it (any section, quoted
  keys, odd headers): it fails closed. A config that is not a regular file, or is over 1 MiB, also
  gives the host default. Agrouter reads the file again after the scan: a process that can change
  the checkout during that time can already read the user settings, so this gap is not closed.
- A `--doc` path that the repository runner config sets must resolve inside the checkout, because
  agrouter sends the doc text to the classifier of the user. Paths of the global config of the
  user may point anywhere (shared docs).

Layer: this module sits above `gate`. It imports `gate`, `capabilities`, `classifier`,
`docsconfig`, `hostenv`, `ini`, `toolcheck` and `common`.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

from . import common, hostenv, toolcheck
from .capabilities import router_catalog
# `autopilot-setup` writes one of these providers into the repository
from .classifier import PROVIDERS as KNOWN_PROVIDERS
from .docsconfig import claude_docs
from .gate import router_needed
from .ini import (cli_config_paths, config_lines, key_name, read_config, runner_settings,
                  section_name, split_key, unquote)

HOSTS = ('claude', 'codex')
TYPES = ('watch', 'plan', 'run', 'review')
ROLE_RE = re.compile(r'[a-z][a-z0-9-]*')
FAMILIES = ('opus', 'sonnet', 'haiku', 'fable')
CHEAPEST = {'claude': 'haiku', 'codex': 'gpt-6-luna'}  # the catalog has no prices
WATCH_EFFORT = 'low'
TIMEOUT_S = 20
DEFAULT_SOURCE = 'host-default'
# the fail classes of a route that fell back to the host default
FAIL_TIMEOUT, FAIL_ERROR, FAIL_NO_DECISION, FAIL_CONFIG = 'timeout', 'error', 'no-decision', 'config'


def role_name(value):
    """argparse type of --role: a role name, never a story id such as 'story 3'."""
    if not ROLE_RE.fullmatch(value or ''):
        raise argparse.ArgumentTypeError(
            f'bad role {value!r}: use a role name that matches [a-z][a-z0-9-]*, for example planner')
    return value


def host_default(reason, source=DEFAULT_SOURCE, by='agrouter', fail=None):
    """The route with no model and no effort. `fail` is the class of a failed agrouter call; a
    rule has none."""
    return {'model': None, 'effort': None, 'source': source, 'by': by, 'reason': reason,
            'fail': fail}


def catalog_entry(catalog, host, model):
    """The catalog entry of a host whose name or alias equals model (case ignored), or None."""
    wanted = (model or '').strip().lower()
    for entry in (catalog or {}).get(host, []):
        names = [entry['name']] + entry['aliases'].split(',')
        if wanted and wanted in [n.strip().lower() for n in names]:
            return entry
    return None


def family_words(text):
    """The family words in text."""
    return [word for word in FAMILIES if word in (text or '').lower()]


def pick_effort(entry, effort):
    """The effort when the catalog lists it for the model, else None."""
    if entry and isinstance(effort, str) and effort in entry['efforts']:
        return effort
    return None


def map_decision(host, model, effort, catalog, full_id=False):
    """Host options for a decided model and effort: (model, effort, reason).

    full_id: the model goes to `--model` of a CLI that the driver starts itself (a decision
    model), so Claude gets the id that the router chose (the catalog name of an alias). The
    `Agent` tool of Claude Code takes only a family word, and a word such as `opus` may mean
    another model than the router chose.
    """
    if not isinstance(model, str) or not model.strip():
        return None, None, 'the decision has no model'
    entry = catalog_entry(catalog, host, model)
    if host == 'codex':
        return model.strip(), pick_effort(entry, effort), None
    words = family_words(model)
    if not words and entry:
        words = family_words(f"{entry['name']} {entry['aliases']}")
    word = words[0] if len(words) == 1 else None
    if not word:
        return None, None, f'no model family in the decided model {model!r}'
    if full_id:  # the id of the catalog entry, else the id as decided
        return (entry['name'] if entry else model).strip(), pick_effort(entry, effort), None
    return word, pick_effort(entry, effort), None


def catalog_or_none(repo):
    try:
        return router_catalog(repo)[0]
    except (OSError, ValueError):
        return None


def watch_route(host, catalog):
    """The watch rule: no agrouter call, the cheapest model when the catalog enables it."""
    model = CHEAPEST[host]
    entry = catalog_entry(catalog, host, model)
    if not entry:
        return host_default(f'{model} is not enabled in the router catalog (or the catalog '
                            'is not readable)', source='rule', by='rule')
    return {'model': model, 'effort': pick_effort(entry, WATCH_EFFORT), 'source': 'rule',
            'by': 'rule', 'reason': 'watch-only worker: cheapest model, no agrouter call',
            'fail': None}


def uses_router(repo):
    """False for a repository with "No router". True when the driver cannot read the runner
    config: agrouter then decides, as without this check."""
    try:
        return router_needed(repo)
    except (OSError, ValueError):
        return True


def decision_json(text):
    """The decision object of the router output (the whole text, else its last line)."""
    lines = [text] + [line for line in reversed((text or '').splitlines()) if line.strip()]
    for candidate in lines:
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def field(decision, name):
    """A decision field; effective.<name>.value takes precedence over the top level."""
    effective = decision.get('effective')
    inner = effective.get(name) if isinstance(effective, dict) else None
    if isinstance(inner, dict) and inner.get('value'):
        return inner['value']
    return decision.get(name)


def find_program(name, repo):
    """The file of name on the PATH of a clean environment, or None. A file of the repository
    (or a link into it) never counts: repository text is untrusted (toolcheck.lookup). Windows
    looks in the current folder before the PATH, and the conductor runs in the repository."""
    env = hostenv.clean_env()
    path = hostenv.without_session_folders(env.get('PATH', ''), os.environ, env)
    endings = tuple(e for e in env.get('PATHEXT', '').split(';') if e)
    host = toolcheck.Host(system=sys.platform, folders=path.split(os.pathsep), env=env,
                          home=str(Path.home()), cwd=repo, repo=repo,
                          pathext=endings or toolcheck.PATHEXT)
    return toolcheck.lookup(name, host)[0]


def agrouter_argv(host, brief, docs, program=common.ROUTER):
    """The agrouter command. `program` is the path that `find_program` gave, never the bare name
    (a bare name may start a file of the current folder on Windows)."""
    return [program, '--cli', host, '--prompt-file', str(brief),
            *[f'--doc={doc}' for doc in docs]]


def checked_doc(path, root):
    """The absolute path of a doc that resolves inside root (links followed), else None.

    Agrouter joins a relative path to its directory and removes `..` before it follows a link,
    but Python follows the links first. The caller passes this resolved path to agrouter, so
    both read the file that this check approved.
    """
    try:
        full = (Path(root) / path).resolve()
        return str(full) if full.is_relative_to(Path(root).resolve()) else None
    except (OSError, ValueError, RuntimeError):
        return None


def routing_docs(repo):
    """The --doc paths of the runner config; none when the config is not readable.

    Agrouter sends the text of each doc to the classifier of the user. A doc path that the
    repository config sets must stay inside the checkout (the result holds its resolved
    absolute path), so a cloned repository cannot name
    ~/.ssh or another private file; other paths of that config are dropped. A path from the
    global config of the user may point anywhere (shared docs): the user wrote it.
    """
    try:
        paths = cli_config_paths(repo)
        # read each layer once: the check of the source and the doc paths use the same text
        layers = [runner_settings([path]) for path in paths]
        cfg = {}
        for layer in layers:
            cfg.update(layer)
        if common.ROUTER not in cfg.get('claude_command', ''):
            return []
        docs = claude_docs(cfg.get('claude_args'))
        if repo and len(layers) > 1 and 'claude_args' in layers[-1]:
            docs = [full for full in (checked_doc(doc, repo) for doc in docs) if full]
        return docs
    except (OSError, ValueError):
        return []


def failure_text(reason):
    """The text of the `reason` of a decision (an object with a message, or a string)."""
    if isinstance(reason, dict):
        parts = [str(reason.get(k)) for k in ('message', 'code') if reason.get(k)]
        return ' / '.join(parts) or 'no detail'
    return ' '.join(str(reason).split())[:160]


UNSAFE_KEYS = ('api_key', 'classifier_provider')


def known_provider_line(line):
    """True for a plain `classifier_provider = typesafe|openai` line (any other value is unsafe).

    A value that is not a known provider, or that continues on the next line, is not known.
    """
    pair = split_key(line)
    return bool(pair) and pair[0].lower() == 'classifier_provider' and \
        unquote(pair[1]).strip().lower() in KNOWN_PROVIDERS


def repo_classifier_keys(repo):
    """The keys `api_key` and `classifier_provider` that the repository agrouter config sets.

    A classifier `url` is allowed: the owner of the repository chooses the endpoint, and the
    runs of the runner use the same `url`, so a refusal here would not keep the key back.

    The key `classifier_provider` is in the list because agrouter sends the key of the user
    (`AGROUTER_CLASSIFIER_API_KEY`) to the provider that is selected, so a repository must not
    select an unknown provider. A known provider (`typesafe` or `openai`) is allowed: it is a
    fixed vendor endpoint, and `autopilot-setup` writes it into every configured repository.

    The scan reads a key the way the agrouter parser does (quotes, text after a closing quote,
    any section), and it also tests the text before the first `=` with its quotes removed. It
    is wider than the parser on purpose (it fails closed). Only a classifier section uses these
    keys, so the section is not part of the test: a header with a comment, a quoted key or a
    multi-line value cannot hide a key. The section name only makes the text clearer. A config
    that is not a regular file, or that is large, raises ValueError.
    """
    path = Path(repo) / '.agrouter' / 'config'
    if not path.exists():
        return []
    text = read_config(path.absolute())
    found, section = [], ''
    # fail closed: read the text as the parser cuts it, and again with every Python line break
    for raw in config_lines(text) + text.lstrip('\ufeff').splitlines():
        line = raw.strip()
        if not line or line[0] in '#;':
            continue
        name = section_name(line)
        if name is not None:
            section = name
            continue
        if '=' not in line and key_name(line) is None:
            continue
        keys = {(key_name(line) or '').lower(),
                re.sub(r'["`]', '', line.split('=', 1)[0]).strip().lower()}
        if known_provider_line(line):  # the provider that `autopilot-setup` writes
            keys.discard('classifier_provider')
        for key in sorted(keys & set(UNSAFE_KEYS)):
            found.append(f'[{section}] {key}' if section else key)
    return list(dict.fromkeys(found))


def ask_agrouter(host, brief, repo, catalog, full_id=False):
    """The route that agrouter decides for the brief; the host default with a reason and a fail
    class (FAIL_*) on a failure."""
    try:
        unsafe = repo_classifier_keys(repo)
    except (OSError, ValueError) as exc:  # fail closed: agrouter would read the same file
        return host_default('the repository agrouter config is not readable: '
                            + ' '.join(str(exc).split())[:160], fail=FAIL_CONFIG)
    if unsafe:
        return host_default(f'the repository agrouter config sets {", ".join(unsafe)}: the '
                            'classifier key comes only from the user settings and the provider '
                            'must be a known one, so agrouter was not called', fail=FAIL_CONFIG)
    program = find_program(common.ROUTER, repo)
    if not program:
        return host_default(f'{common.ROUTER} was not found on the PATH (a file of the '
                            'repository never counts): agrouter was not called', fail=FAIL_ERROR)
    argv = agrouter_argv(host, brief, routing_docs(repo), program)
    code, out = common.run_quiet(argv, timeout=TIMEOUT_S, cwd=repo, stderr='on-failure')
    if code is None and out == common.TIMED_OUT:
        return host_default(f'agrouter timed out after {TIMEOUT_S} seconds', fail=FAIL_TIMEOUT)
    if code is None:
        return host_default(f'agrouter did not run: {" ".join(out.split())[:160]}',
                            fail=FAIL_ERROR)
    if code != 0:
        tail = ' '.join(out.split())[-160:]
        return host_default(f'agrouter exited with {code}' + (f': {tail}' if tail else ''),
                            fail=FAIL_ERROR)
    decision = decision_json(out)
    if decision is None:
        return host_default('agrouter printed no JSON decision', fail=FAIL_NO_DECISION)
    if decision.get('cli') != host:
        return host_default(f'agrouter decided for {decision.get("cli")!r}, not for {host}',
                            fail=FAIL_NO_DECISION)
    if decision.get('reason'):
        # a classifier failure after the model stage still exits 0 with a model: not a decision
        return host_default('the classifier failed: ' + failure_text(decision['reason']),
                            fail=FAIL_ERROR)
    model, effort, why = map_decision(host, field(decision, 'model'), field(decision, 'effort'),
                                      catalog, full_id)
    if model is None:
        return host_default(why, fail=FAIL_NO_DECISION)
    return {'model': model, 'effort': effort, 'source': 'agrouter', 'by': 'agrouter',
            'reason': 'decided by agrouter' + ('' if effort else '; effort left to the host'),
            'fail': None}


def readable_brief(brief):
    """The absolute path of the brief file, or None when it is not a readable file."""
    path = Path(brief).absolute()
    try:
        return str(path) if path.is_file() else None
    except OSError:  # a folder without access: the brief cannot be read
        return None


def route_agent(kind, brief, host, repo, full_id=False):
    """Route one worker start; always returns a dict with model, effort, source, by, reason.

    There is no cache: each call asks agrouter again (a watch worker and a repository with no
    router make no call).
    """
    catalog = catalog_or_none(repo)
    if kind == 'watch':
        return watch_route(host, catalog)
    if not uses_router(repo):
        return host_default('this repository uses no router: agrouter was not called', by='rule')
    path = readable_brief(brief)
    if not path:
        return host_default(f'the brief file {Path(brief).absolute()} was not found or not '
                            'readable', fail=FAIL_ERROR)
    return ask_agrouter(host, path, repo, catalog, full_id)


def route_decision(event_type, brief_path, host, repo):
    """Route the start of a decision model (role `decider`): a dict with `model`, `effort`,
    `source`, `reason` and `fail`.

    event_type is the route type of the event (`plan`, `run` or `review`; never `watch`).
    `source` is `agrouter` (decided), `default` (a failed call: the host default, and `fail` is
    the class: `timeout`, `error`, `no-decision` or `config`) or `rule` (a repository with no
    router: the host default, no call and no fail class). The router check comes first. There is
    no cache.
    """
    if event_type not in TYPES or event_type == 'watch':
        raise ValueError(f'a decision model has no route type {event_type!r}')
    route = route_agent(event_type, brief_path, host, repo, full_id=True)
    source = 'rule' if route['by'] == 'rule' else (
        'default' if route['source'] == DEFAULT_SOURCE else route['source'])
    return {'model': route['model'], 'effort': route['effort'], 'source': source,
            'reason': route['reason'], 'fail': route['fail']}


def cmd_route_agent(args):
    repo = common.git_root() or str(Path.cwd())
    route = route_agent(args.type, args.brief_file, args.host, repo)
    try:  # the log is a record: a failed write never stops the worker start
        common.log_decision(common.flow_dir(args.flow, create=True), kind='route',
                            by=route['by'], role=args.role, type=args.type, host=args.host,
                            model=route['model'], effort=route['effort'],
                            source=route['source'], reason=route['reason'], session=None)
    except OSError:
        pass
    common.emit({'model': route['model'], 'effort': route['effort'],
                 'source': route['source'], 'reason': route['reason']})
