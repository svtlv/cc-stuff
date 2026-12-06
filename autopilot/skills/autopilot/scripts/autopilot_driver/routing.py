"""`AP route-agent`: pick the model and effort of a worker subagent through agrouter.

Story 16. Before a worker starts, the orchestrator writes its brief to a file and runs
`AP route-agent`. The command asks agrouter for a decision (decision mode: it prints JSON and
starts nothing), maps the answer to the options of the host and prints one JSON line. The flow
never stops because of routing: a failure, an unknown value or a missing tool gives the host
default (`model` and `effort` are null) and exit code 0.

Settled answers of Story 16 (built in, no config key):

- Q24, the Claude Code `Agent` tool takes the model words `opus`, `sonnet`, `haiku` and `fable`,
  but the decision holds a full id such as `claude-haiku-5-5`. The decision model is lowercased
  and the one family word that it contains is used. A value with no family word is looked up in
  the router catalog (`name` or `aliases` equal to it), and the family word of that entry is
  used. A value with two family words, or none that resolves, gives the host default. For Codex
  the model id passes as it is.
- Q25, the cache lives as long as the flow: `flows/<flow>/routes.json`, key `host|role|type`.
  Failures are cached too, so a failing agrouter is called at most once for each role and type.
- A worker of type `watch` only waits. It skips agrouter: the cheapest model, effort `low`
  (`haiku` for Claude, `gpt-6-luna` for Codex), only when the router catalog enables it. The
  catalog has no prices, so the two names are fixed here.
- The agrouter call has a fixed timeout of 20 seconds, so a hung router delays a worker start
  by that time at most, once for each role and type.
- An effort passes only when the router catalog lists it for that model.

Layer: this module sits with `capabilities`. It imports `capabilities`, `docsconfig`, `ini`
and `common`.
"""
import argparse
import json
import re
from pathlib import Path

from . import common
from .capabilities import router_catalog
from .docsconfig import claude_docs
from .ini import cli_config_paths, merged

HOSTS = ('claude', 'codex')
TYPES = ('watch', 'plan', 'run', 'review')
ROLE_RE = re.compile(r'[a-z][a-z0-9-]*')
FAMILIES = ('opus', 'sonnet', 'haiku', 'fable')
CHEAPEST = {'claude': 'haiku', 'codex': 'gpt-6-luna'}  # the catalog has no prices
WATCH_EFFORT = 'low'
TIMEOUT_S = 20
LOCK_WAIT_S = 60
DEFAULT_SOURCE = 'host-default'


def role_name(value):
    """argparse type of --role: a role name, never a story id such as 'story 3'."""
    if not ROLE_RE.fullmatch(value or ''):
        raise argparse.ArgumentTypeError(
            f'bad role {value!r}: use a role name that matches [a-z][a-z0-9-]*, for example planner')
    return value


def host_default(reason, source=DEFAULT_SOURCE, by='agrouter'):
    return {'model': None, 'effort': None, 'source': source, 'by': by, 'reason': reason}


def catalog_entry(catalog, host, model):
    """The catalog entry of a host whose name or alias equals model (case ignored), or None."""
    wanted = (model or '').strip().lower()
    for entry in (catalog or {}).get(host, []):
        names = [entry['name']] + entry['aliases'].split(',')
        if wanted and wanted in [n.strip().lower() for n in names]:
            return entry
    return None


def family_word(text):
    """The one family word in text, or None for none or for two."""
    found = [word for word in FAMILIES if word in (text or '').lower()]
    return found[0] if len(found) == 1 else None


def pick_effort(entry, effort):
    """The effort when the catalog lists it for the model, else None."""
    if entry and isinstance(effort, str) and effort in entry['efforts']:
        return effort
    return None


def map_decision(host, model, effort, catalog):
    """Host options for a decided model and effort: (model, effort, reason)."""
    if not isinstance(model, str) or not model.strip():
        return None, None, 'the decision has no model'
    entry = catalog_entry(catalog, host, model)
    if host == 'codex':
        return model.strip(), pick_effort(entry, effort), None
    words = [word for word in FAMILIES if word in model.lower()]
    word = words[0] if len(words) == 1 else None
    if not words and entry:
        word = family_word(f"{entry['name']} {entry['aliases']}")
    if not word:
        return None, None, f'no model family in the decided model {model!r}'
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
            'by': 'rule', 'reason': 'watch-only worker: cheapest model, no agrouter call'}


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


def agrouter_argv(host, brief, docs):
    return [common.ROUTER, '--cli', host, '--prompt-file', str(brief),
            *[f'--doc={doc}' for doc in docs]]


def routing_docs(repo):
    cfg = merged(cli_config_paths(repo)).get('', {})
    if common.ROUTER not in cfg.get('claude_command', ''):
        return []
    return claude_docs(cfg.get('claude_args'))


def ask_agrouter(host, brief, repo, catalog):
    """The route that agrouter decides for the brief; the host default with a reason on a failure."""
    argv = agrouter_argv(host, brief, routing_docs(repo))
    code, out = common.run_quiet(argv, timeout=TIMEOUT_S, cwd=repo, stderr=False)
    if code is None:
        return host_default(f'agrouter did not run: {" ".join(out.split())[:160]}')
    if code != 0:
        tail = ' '.join(out.split())[-160:]
        return host_default(f'agrouter exited with {code}' + (f': {tail}' if tail else ''))
    decision = decision_json(out)
    if decision is None:
        return host_default('agrouter printed no JSON decision')
    if decision.get('cli') != host:
        return host_default(f'agrouter decided for {decision.get("cli")!r}, not for {host}')
    model, effort, why = map_decision(host, field(decision, 'model'), field(decision, 'effort'),
                                      catalog)
    if model is None:
        return host_default(why)
    return {'model': model, 'effort': effort, 'source': 'agrouter', 'by': 'agrouter',
            'reason': 'decided by agrouter' + ('' if effort else '; effort left to the host')}


def cached_route(flow, key, compute):
    """The stored route of key, else compute() stored under the flow lock: (route, cached)."""
    sdir = common.flow_dir(flow, create=True)
    try:
        with common.file_lock(sdir / 'routes.lock', wait=LOCK_WAIT_S):
            routes = common.read_json(sdir / 'routes.json', {})
            if isinstance(routes.get(key), dict):
                return routes[key], True
            route = compute()
            routes = routes if isinstance(routes, dict) else {}
            routes[key] = route
            common.write_json(sdir / 'routes.json', routes)
            return route, False
    except common.LockTimeout:
        return host_default('the route cache is busy', by='agrouter'), False


def route_agent(flow, role, kind, brief, host, repo):
    """Route one worker start; always returns a dict with model, effort, source, by, reason."""
    catalog = catalog_or_none(repo)
    if kind == 'watch':
        return watch_route(host, catalog), False
    if not Path(brief).is_file():
        return host_default(f'the brief file {brief} was not found'), False
    return cached_route(flow, f'{host}|{role}|{kind}',
                        lambda: ask_agrouter(host, brief, repo, catalog))


def cmd_route_agent(args):
    repo = common.git_root() or str(Path.cwd())
    route, cached = route_agent(args.flow, args.role, args.type, args.brief_file, args.host, repo)
    common.log_decision(common.flow_dir(args.flow, create=True), kind='route', by=route['by'],
                        role=args.role, type=args.type, host=args.host, model=route['model'],
                        effort=route['effort'], source=route['source'], cached=cached,
                        reason=route['reason'], session=None)
    common.emit({'model': route['model'], 'effort': route['effort'],
                 'source': route['source'], 'reason': route['reason'], 'cached': cached})

