"""The probe `AP probe account-resume`: does a session resume under another account folder.

`resume` copies the conversation files to the new account (`sessioncarry`). The probe checks with
a real CLI that this is enough:

1. In a throw-away folder it starts a session of the CLI under the `--from` folder.
2. It carries the session files of that folder to the `--to` folder.
3. It resumes the session under the `--to` folder.
4. It prints one JSON result: `ok`, `same_session`, both ids, the carry counts and the error.

Rules:

- The probe is a check only. No other command reads its result, and it blocks no code. The user
  runs it by hand: it makes two model calls.
- The probe deletes no file of a profile, so the session stays in both of them.
- The error holds fixed words, never a part of the output of the CLI: that output can name a login.
- The CLI never comes from the repository or the current folder (`toolcheck.lookup`).
- `--from` and `--to` that name the same folder, or a folder that is not there, stop it with exit
  code 2.

The time limit of one run is the one of `proberesume`.

This module starts the CLIs. It imports `account`, `common`, `hostenv`, `proberesume`,
`sessioncarry`, `toolcheck` and `tools` from the package.
"""
import json
import os
import re
import shutil
import tempfile

from . import account, common, hostenv, proberesume, sessioncarry, toolcheck, tools

PROBE = 'account-resume'
# smallest model, one turn, no tools, no MCP server, no hook; the session is saved
CLAUDE_ARGS = ('-p', '--output-format', 'json', '--model', 'haiku', '--max-turns', '1',
               '--tools', '', '--strict-mcp-config', '--settings', '{"disableAllHooks":true}')
# the failure names: fixed words, never a part of the output
FAILURES = (
    (re.compile(r'(?i)no conversation found|no rollout found|'
                r'(session|thread|conversation) not found'), 'the CLI did not find the session'),
    (re.compile(r'(?i)not logged in|/login|invalid api key|authentication|401 unauthorized'),
     'the CLI is not logged in'),
    (re.compile(r'(?i)ECONNREFUSED|ENOTFOUND|ETIMEDOUT|unable to connect|network error|offline'),
     'the CLI could not reach the network'),
)


def account_record(value, cli):
    """The account record of this environment with `value` as the folder of `cli`."""
    _name, field, home = sessioncarry.CLIS[cli]
    folder = account.DEFAULT if value == account.DEFAULT else account.folder(value, home)
    return dict(account.current(), **{field: folder})


def claude_reply(out):
    """The result object in the output of `claude -p --output-format json`, or {}.

    With the setting `verbose` the output is a list of all messages.
    """
    try:
        data = json.loads(out)
    except (ValueError, RecursionError):
        return {}
    items = data if isinstance(data, list) else [data]
    return next((item for item in reversed(items)
                 if isinstance(item, dict) and item.get('type') == 'result'), {})


def call(cli, program, argv, prompt, folder, env):
    """One run of the CLI: its `session_id` and its `error`, each one or None."""
    code, out, err = proberesume.run_wrapper(program, argv, prompt, folder, env)
    if code is None:  # no start or no end: `err` is our own text
        return {'session_id': None, 'error': err}
    if cli == 'claude':
        reply = claude_reply(out)
        session, failed = reply.get('session_id'), reply.get('is_error') is True
        text = f"{reply.get('result')}\n{err}"
    else:
        session, failed = proberesume.read_banner(err)['session_id'], False
        text = err
    # only a session id goes to the next command line
    if not (isinstance(session, str) and re.fullmatch(proberesume.UUID, session, re.IGNORECASE)):
        session = None
    error = None
    if code != 0 or failed:
        error = next((name for pattern, name in FAILURES if pattern.search(text)),
                     f'the CLI failed (exit code {code})')
    elif not session:
        error = 'no session id in the output'
    return {'session_id': session, 'error': error}


def run_probe(cli, program, old, new, folder):
    """(first call, carry result, resume call). The last two are None when the first one failed."""
    def run(record, argv, prompt):
        env = account.env_for(record, hostenv.clean_env())
        return call(cli, program, argv, prompt, folder, env)

    argv = list(CLAUDE_ARGS) if cli == 'claude' else ['exec', *proberesume.OPTIONS]
    first = run(old, argv, proberesume.FIRST_PROMPT)
    if first['error']:
        return first, None, None
    carried = sessioncarry.carry(cli, sessioncarry.account_folder(old, cli),
                                 sessioncarry.account_folder(new, cli), [folder])
    session = first['session_id']
    resume = ['--resume', session] if cli == 'claude' else ['resume', session, '-']
    return first, carried, run(new, argv + resume, proberesume.SECOND_PROMPT)


def cmd_probe_account_resume(args):
    """`probe account-resume --from <folder|default> --to <folder|default> [--cli claude|codex]`."""
    if args.report or args.stop or args.wrapper:
        common.die('--report, --stop and --wrapper belong to the other probes', 2)
    if not args.source or not args.target:
        common.die(f'`probe {PROBE}` needs --from <folder|default> and --to <folder|default>', 2)
    cli = args.cli or 'claude'
    field = sessioncarry.CLIS[cli][1]
    old, new = account_record(args.source, cli), account_record(args.target, cli)
    paths = [sessioncarry.account_folder(record, cli) for record in (old, new)]
    if sessioncarry.folder_key(paths[0]) == sessioncarry.folder_key(paths[1]):
        common.die('--from and --to name the same folder', 2)
    for record, path in zip((old, new), paths):
        # a typing error must not make a new profile folder with copies in it
        if record[field] != account.DEFAULT and not os.path.isdir(path):
            common.die(f'the folder {path} does not exist', 2)
    program = toolcheck.lookup(cli, tools.machine(common.git_root(), os.environ))[0]
    if not program:
        common.die(f'{cli} not found on PATH: the probe needs the real {cli}')
    folder = os.path.realpath(tempfile.mkdtemp(prefix='autopilot-probe-account-'))
    try:
        first, carried, resume = run_probe(cli, program, old, new, folder)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    same = bool(resume and not resume['error'] and first['session_id'] == resume['session_id'])
    error = None
    if first['error']:
        error = f"the first call: {first['error']}"
    elif resume['error']:
        error = f"the resume: {resume['error']}"
    elif not same:
        error = 'the resume opened another session'
    common.emit({'probe': PROBE, 'ok': same, 'cli': cli, 'from': old[field], 'to': new[field],
                 'same_session': same, 'session_id': first['session_id'],
                 'resume_session_id': resume and resume['session_id'], 'carry': carried,
                 'error': error})
