"""The argparse front end of autopilot.py."""
import argparse
import functools
import sys

from . import changecli, common, conductor, decidecli, designsession, flowdone, setupcli, waitcli
from . import mirror  # noqa: F401  (registers the state mirror hooks of common)
from .account import cmd_account
from .ini import cmd_config_set, cmd_config_show, cmd_config_unset
from .timing import cmd_policy, cmd_timer
from .templates import cmd_config_init, cmd_install_wrapper, CONFIG_DEST
from .docsconfig import cmd_set_docs, cmd_upgrade_wrapper
from .capabilities import cmd_catalog
from .routing import HOSTS as ROUTE_HOSTS, TYPES as ROUTE_TYPES, cmd_route_agent, role_name
from .place import cmd_place
from .plancheck import cmd_check_plan, cmd_plan_rev
from .sessions import cmd_list
from .plancmd import cmd_plan, cmd_plan_review
from .runcmd import cmd_run
from .quota import CLIS as QUOTA_CLIS, cmd_quota_probe
from .doctor import cmd_config_summary, cmd_doctor
from .layout import cmd_layout
from .proberesume import PROBE as RESUME_PROBE
from .probe import ACCOUNT_PROBE, NAMES as PROBE_NAMES, PROBE, cmd_probe, cmd_probe_beat
from .backlog import cmd_backlog_add, cmd_backlog_list
from .flows import KINDS, STAGES, STEP_STATES
from .flowcmd import (
    cmd_design_check, cmd_design_step, cmd_flow_claim, cmd_flow_cleanup, cmd_flow_kind,
    cmd_flow_publish_choice,
    cmd_flow_release, cmd_flow_start, cmd_flow_status, cmd_flow_stop)
from .flowwatch import cmd_flow_list, cmd_flow_next
from .recovertext import cmd_flow_recover
from .switchreport import cmd_watchdog_move, SessionSwitch
from .watch import cmd_next, cmd_wait, cmd_watch_status
from .hooks import cmd_hook
from .answers import cmd_answer, cmd_log, cmd_recommend, cmd_skip_review
from .questions import (
    cmd_question_add, cmd_question_answer, cmd_question_extend, cmd_question_list,
    cmd_question_wait, KINDS as QUESTION_KINDS)
from .qextend import cmd_extend
from .qnudge import cmd_nudge, cmd_question_shown, cmd_timer_nudge, cmd_timer_nudged
from .wake import cmd_notify
from .publish import cmd_publish
from .rebuild import cmd_flow_rebuild
from .steps import cmd_design_publish, cmd_design_worktree
from .designstart import cmd_design_start
from .epicmerge import cmd_design_merge
from .report import cmd_report
from .supervisor import cmd_supervise
from .control import cmd_resume, cmd_shim, cmd_stop
from .watchdog import cmd_watchdog_run, cmd_watchdog_status
from .watchdogjob import cmd_watchdog_ensure, cmd_watchdog_stop


def build_parser(description=None):
    """The parser of every command; description is the help text of autopilot.py."""
    p = argparse.ArgumentParser(prog='autopilot.py', description=description,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('doctor')
    s.add_argument('--json', action='store_true')
    s.add_argument('--latest', action='store_true', help='look up latest releases on GitHub')
    s.add_argument('--updates', action='store_true',
                   help='report newer releases of the runner and router (looked up once a day)')
    s.add_argument('--skip-updates', action='store_true',
                   help='stop offering the releases --updates reports now')
    s.add_argument('--setup', action='store_true', help='run each tool version and login check')
    s.add_argument('--repo-tools', metavar='FILE|-',
                   help='with --setup: the tool list of this repository (JSON, as `tools --list`)')
    s.set_defaults(fn=cmd_doctor)
    setupcli.add_parsers(sub)
    decidecli.add_parsers(sub)
    changecli.add_parsers(sub)
    s = sub.add_parser('plan')
    s.add_argument('--desc', help='what to plan (required unless --flow and --step)')
    s.add_argument('--max-restarts', type=int, default=2)
    s.add_argument('--flow', help='flow id shared by the sessions of one full run')
    s.add_argument('--step', help='a story of the flow\'s design: without --desc the '
                                  'description comes from the design')
    s.add_argument('--no-context', action='store_true',
                   help='do not add the context files and the side-finding rule to the description')
    s.set_defaults(fn=cmd_plan)
    s = sub.add_parser('plan-review')
    s.add_argument('plan')
    s.add_argument('--max-restarts', type=int, default=2)
    s.add_argument('--flow', help='flow id shared by the sessions of one full run')
    s.set_defaults(fn=cmd_plan_review)
    s = sub.add_parser('run')
    s.add_argument('--plan', required=True)
    s.add_argument('--max-restarts', type=int, default=5)
    s.add_argument('--force', action='store_true', help='run even when check-plan says redesign')
    s.add_argument('--flow', help='flow id shared by the sessions of one full run')
    s.add_argument('--new-worktree', action='store_true',
                   help='make a worktree in <parent>/workspaces/<repo>/<Summary> and run there')
    s.add_argument('--worktree-path', help='folder for the new worktree (implies --new-worktree)')
    s.add_argument('--branch', help='name of the run branch (passed to the runner as --branch)')
    s.add_argument('--step', help='a story of the flow\'s design: run in its worktree and '
                                  'record the session in flow.json (needs --flow)')
    s.set_defaults(fn=cmd_run)
    s = sub.add_parser('wait')
    s.add_argument('session')
    s.add_argument('--timeout', type=int, default=240)
    s.add_argument('--since', type=int)
    s.add_argument('--any', action='store_true', help='also return on phase changes')
    s.add_argument('--catch-up', action='store_true',
                   help='start after the last event a wait reported (reattaching)')
    s.add_argument('--worker', metavar='LABEL',
                   help='a flow worker watches: worker lease and cursor, not the chat\'s')
    s.set_defaults(fn=cmd_wait)
    s = sub.add_parser('next')
    s.add_argument('session')
    s.add_argument('--timeout', type=int, default=6900)
    s.add_argument('--json', action='store_true', help='the full wait report instead of text')
    s.add_argument('--catch-up', action='store_true',
                   help='reattach: also return an open prompt an earlier watch reported')
    s.add_argument('--worker', metavar='LABEL',
                   help='a flow worker watches: worker lease and cursor, no owner change, no '
                        'update lines for the chat')
    s.set_defaults(fn=functools.partial(cmd_next, switch=SessionSwitch))
    s = sub.add_parser('watch-status')
    s.add_argument('session', nargs='?')
    s.set_defaults(fn=cmd_watch_status)
    s = sub.add_parser('resume')
    s.add_argument('session')
    s.add_argument('--by', choices=['watchdog'],
                   help='the watchdog starts it: no wait for another resume, and exit code 75 '
                        'when it must try again later (a busy lock, a child of a killed resume '
                        'that still runs, or a story that it could not record)')
    s.set_defaults(fn=cmd_resume)
    s = sub.add_parser('hook')
    s.add_argument('event', choices=['session-start', 'prompt', 'stop'])
    s.set_defaults(fn=cmd_hook)
    s = sub.add_parser('answer')
    s.add_argument('session')
    s.add_argument('--choice', type=int)
    s.add_argument('--text')
    s.add_argument('--text-file', help='read --text from a file (no shell quoting)')
    s.add_argument('--action', choices=['accept', 'revise', 'edited', 'reject'])
    s.add_argument('--yes', action='store_true')
    s.add_argument('--no', action='store_true')
    s.add_argument('--by', default='user', choices=['user', 'agent'])
    s.add_argument('--reason')
    s.add_argument('--prompt', type=int, help='the id of the open prompt this is for')
    s.set_defaults(fn=cmd_answer)
    s = sub.add_parser('recommend')
    s.add_argument('session')
    s.add_argument('--choice', type=int)
    s.add_argument('--text')
    s.add_argument('--text-file', help='read --text from a file (no shell quoting)')
    s.add_argument('--action', choices=['accept', 'revise', 'edited', 'reject'])
    s.add_argument('--yes', action='store_true')
    s.add_argument('--no', action='store_true')
    s.add_argument('--reason', required=True)
    s.add_argument('--prompt', type=int, help='the id of the open prompt this is for')
    s.set_defaults(fn=cmd_recommend)
    s = sub.add_parser('log')
    s.add_argument('session', nargs='?', help='the session (or --flow for a flow decision)')
    s.add_argument('--flow', help='write a flow-level decision (flows/<flow>/decisions.jsonl)')
    s.add_argument('--kind', required=True,
                   choices=['decision', 'recovery', 'fix', 'answer', 'note'])
    s.add_argument('--text', required=True)
    s.add_argument('--reason')
    s.add_argument('--by', default='agent',
                   help='user, agent, or auto (taken on a timeout without a reply)')
    s.add_argument('--question', help='what was asked (for timeout decisions)')
    s.add_argument('--waited', type=float, help='minutes without a reply before a timeout decision')
    s.set_defaults(fn=cmd_log)
    s = sub.add_parser('skip-review')
    s.add_argument('session')
    s.add_argument('--by', default='user', choices=['user', 'agent'])
    s.add_argument('--reason')
    s.set_defaults(fn=cmd_skip_review)
    s = sub.add_parser('extend')
    s.add_argument('session')
    s.add_argument('--by', default='30m', help='more time from now: 10m, 1h, ...')
    s.add_argument('--never', action='store_true', help='switch auto-answer off')
    s.add_argument('--prompt', type=int, help='the id of the open prompt this is for')
    s.set_defaults(fn=cmd_extend)
    s = sub.add_parser('ask-timer')
    s.add_argument('action', choices=['start', 'wait', 'cancel', 'extend'])
    s.add_argument('--id', required=True)
    s.add_argument('--decision', help='policy key, for start')
    s.add_argument('--seconds', help='override the policy timeout, for start (10m, 1h, never)')
    s.add_argument('--text', help='the full form the chat showed, for start: a `reminder` '
                                  'result gives it back as `text`')
    s.add_argument('--nudge', action='store_true',
                   help='for start, on a host with no completion notice: start the process '
                        'that types a wake line into this tab at the reminder time and at the '
                        'deadline (no model call)')
    s.add_argument('--max', type=int, default=1500, help='longest single wait call (s)')
    s.add_argument('--by', default='30m')
    s.add_argument('--never', action='store_true')
    s.set_defaults(fn=cmd_timer_nudged)
    s = sub.add_parser('notify', description='send a desktop notification; exit code 0 when '
                                             'sent, 1 when not (the chat then uses its own tool)')
    s.add_argument('--text', required=True)
    s.add_argument('--title', default='autopilot')
    s.set_defaults(fn=cmd_notify)
    s = sub.add_parser('policy')
    s.set_defaults(fn=cmd_policy)
    s = sub.add_parser('timer')
    s.add_argument('seconds', type=int)
    s.set_defaults(fn=cmd_timer)
    s = sub.add_parser('report')
    s.add_argument('session', nargs='?')
    s.add_argument('--flow')
    s.set_defaults(fn=cmd_report)
    s = sub.add_parser('stop')
    s.add_argument('session')
    s.add_argument('--after-task', action='store_true',
                   help='stop once the current task (or review step) is finished and committed')
    s.add_argument('--cancel', action='store_true', help='cancel a queued --after-task stop')
    s.add_argument('--by', default='user')
    s.add_argument('--reason')
    s.set_defaults(fn=cmd_stop)
    s = sub.add_parser('publish')
    s.add_argument('session', help='the run session')
    s.add_argument('--mode', choices=['pr', 'push', 'off'],
                   help='default pr; push or off only when the user asks for it in the chat')
    s.add_argument('--base', help='target branch (default: the branch the run started from)')
    s.add_argument('--title')
    s.add_argument('--body-file', help='pull request description (Markdown)')
    s.add_argument('--draft', action='store_true',
                   help='open as a draft (also when the run did not finish its tasks or reviews)')
    s.add_argument('--step', help='the story of the run: the PR goes into the integration '
                                  'branch of the epic (default: the step of the session)')
    s.add_argument('--worker', metavar='LABEL',
                   help='the flow worker that runs this: renews its lease while it runs')
    s.set_defaults(fn=cmd_publish)
    s = sub.add_parser('place')
    s.add_argument('--plan', help='the plan file (an uncommitted plan does not count as dirty)')
    s.add_argument('--flow', help='the flow: lists the files a new worktree takes from here')
    s.add_argument('--branch', help='a run branch name the user asked for (wins over the convention)')
    s.add_argument('--summary', help='text for {summary} (default: the plan title)')
    s.set_defaults(fn=cmd_place)
    s = sub.add_parser('list')
    s.add_argument('--all', action='store_true')
    s.set_defaults(fn=cmd_list)
    s = sub.add_parser('config-set')
    s.add_argument('file')
    s.add_argument('key')
    s.add_argument('--section')
    s.add_argument('--value')
    s.add_argument('--value-stdin', action='store_true')
    s.add_argument('--private', action='store_true', help='0600 file, 0700 directory')
    s.add_argument('--comment', help='full-line comment(s) written above the key')
    s.set_defaults(fn=cmd_config_set)
    s = sub.add_parser('install-wrapper')
    s.add_argument('--docs', nargs='*', action='extend', default=[],
                   help='doc files, relative to the repo root (repeat --docs=<file> for a name that starts with -)')
    s.add_argument('--doc-dirs', nargs='*', action='extend', default=[],
                   help='directories whose *.md are docs')
    s.add_argument('--windows', action='store_true', help='install the .cmd + .py pair')
    s.add_argument('--force', action='store_true')
    s.set_defaults(fn=cmd_install_wrapper)
    s = sub.add_parser('config-init')
    s.add_argument('dest', nargs='?', help='default: the tool\'s repository config path')
    s.add_argument('--tool', choices=sorted(CONFIG_DEST), default='ralphex')
    s.add_argument('--merge', action='store_true',
                   help='upgrade a partial file: full template plus its current values (backup in the state dir)')
    s.add_argument('--force', action='store_true')
    s.set_defaults(fn=cmd_config_init)
    s = sub.add_parser('plan-rev')
    s.add_argument('action', choices=['snapshot', 'diff', 'supersede'])
    s.add_argument('plan')
    s.add_argument('--by', help='new plan file, for supersede')
    s.set_defaults(fn=cmd_plan_rev)
    s = sub.add_parser('check-plan')
    s.add_argument('plan')
    s.set_defaults(fn=cmd_check_plan)
    s = sub.add_parser('config-summary')
    s.set_defaults(fn=cmd_config_summary)
    s = sub.add_parser('config-unset')
    s.add_argument('file')
    s.add_argument('key')
    s.add_argument('--section')
    s.set_defaults(fn=cmd_config_unset)
    s = sub.add_parser('set-docs')
    s.add_argument('--docs', nargs='*', default=[])
    s.add_argument('--doc-dirs', nargs='*', default=[])
    s.add_argument('--replace-wrapper', action='store_true',
                   help='replace a hand-written wrapper with the template')
    s.set_defaults(fn=cmd_set_docs)
    s = sub.add_parser('upgrade-wrapper')
    s.set_defaults(fn=cmd_upgrade_wrapper)
    s = sub.add_parser('config-show')
    s.add_argument('file')
    s.set_defaults(fn=cmd_config_show)
    s = sub.add_parser('catalog')
    s.set_defaults(fn=cmd_catalog)
    s = sub.add_parser('route-agent')
    s.add_argument('--flow', required=True)
    s.add_argument('--role', required=True, type=role_name,
                   help='worker role name, e.g. planner (never a story id)')
    s.add_argument('--type', required=True, choices=ROUTE_TYPES, help='brief type')
    s.add_argument('--brief-file', required=True, help='the worker brief (not parsed here)')
    s.add_argument('--host', required=True, choices=ROUTE_HOSTS)
    s.set_defaults(fn=cmd_route_agent)
    s = sub.add_parser('layout')
    s.add_argument('--create', action='store_true',
                   help='make the missing docs folders and the backlog README skeleton')
    s.set_defaults(fn=cmd_layout)
    s = sub.add_parser('backlog')
    backlog = s.add_subparsers(dest='backlog_cmd', required=True)
    s = backlog.add_parser('add', help='write one item in docs/backlog (no commit)')
    s.add_argument('--title', required=True)
    s.add_argument('--slug', required=True, help='file name: docs/backlog/<YYYYMMDD>-<slug>.md')
    s.add_argument('--worth', required=True, help='yes, no or later')
    s.add_argument('--priority', required=True, help='P1, P2 or P3')
    s.add_argument('--finding-key', required=True, help='one item per key (in the repo and the flow)')
    s.add_argument('--where', help='path:line the item is about')
    s.add_argument('--evidence-file', required=True, help='the evidence (Markdown)')
    s.add_argument('--criterion', action='extend', nargs='+', required=True,
                   help='acceptance criteria, one per value')
    s.add_argument('--related', action='append', help='related work, one per flag')
    s.add_argument('--flow', help='the flow: one item per key in all worktrees of the flow')
    s.add_argument('--step', help='the design step of this worktree (default: from flow.json)')
    s.add_argument('--worker', metavar='LABEL',
                   help='the flow worker that runs this: renews its lease while it runs')
    s.set_defaults(fn=cmd_backlog_add)
    s = backlog.add_parser('list', help='the items of docs/backlog, or of a flow with --flow')
    s.add_argument('--flow')
    s.set_defaults(fn=cmd_backlog_list)
    s = sub.add_parser('design')
    design = s.add_subparsers(dest='design_cmd', required=True)
    s = design.add_parser('check', help='check a design (epic) file: sections, steps, dependencies')
    s.add_argument('file')
    s.add_argument('--flow', help='the flow of --worker')
    s.add_argument('--worker', metavar='LABEL',
                   help='the flow worker that runs this: renews its lease while it runs')
    s.set_defaults(fn=cmd_design_check)
    designsession.add_parsers(design)
    s = design.add_parser('step', help='set the state of one design step (story) of a flow')
    s.add_argument('step', help='the step id, for example 3 or 6a')
    s.add_argument('--flow', required=True)
    s.add_argument('--state', required=True, choices=STEP_STATES,
                   help='done and merging are set only by design merge')
    s.add_argument('--reason')
    s.add_argument('--plan', help='the plan file of the step')
    s.add_argument('--session', help='the runner session of the step')
    s.add_argument('--pr', help='the pull request of the step')
    s.add_argument('--worker', metavar='LABEL',
                   help='the flow worker that runs this: renews its lease while it runs')
    s.set_defaults(fn=cmd_design_step)
    s = design.add_parser('start', help='make the integration branch epic/<slug> and its '
                                        'worktree with the design; queue every story')
    s.add_argument('file', help='the design (epic) file')
    s.add_argument('--flow', required=True)
    s.add_argument('--worker', metavar='LABEL',
                   help='the flow worker that runs this: renews its lease while it runs')
    s.set_defaults(fn=cmd_design_start)
    s = design.add_parser('worktree', help='reserve a story and make its branch and worktree '
                                           'from the integration branch')
    s.add_argument('step', help='the story id, for example 3 or 6a')
    s.add_argument('--flow', required=True)
    s.add_argument('--worker', metavar='LABEL',
                   help='the flow worker that runs this: renews its lease while it runs')
    s.set_defaults(fn=cmd_design_worktree)
    s = design.add_parser('merge', help='merge the published commit of a story into the '
                                        'integration branch and push it')
    s.add_argument('step', help='the story id')
    s.add_argument('--flow', required=True)
    s.add_argument('--worker', metavar='LABEL',
                   help='the flow worker that runs this: renews its lease while it runs')
    s.set_defaults(fn=cmd_design_merge)
    s = design.add_parser('publish', help='open the final pull request of the epic into the '
                                          'base branch')
    s.add_argument('--flow', required=True)
    s.add_argument('--body-file', help='pull request description (Markdown)')
    s.add_argument('--title', help='pull request title (default: the design title)')
    s.add_argument('--worker', metavar='LABEL',
                   help='the flow worker that runs this: renews its lease while it runs')
    s.set_defaults(fn=cmd_design_publish)
    s = sub.add_parser('flow')
    flow = s.add_subparsers(dest='flow_cmd', required=True)
    s = flow.add_parser('start', help='make the flow folder and flow.json; prints the state root')
    s.add_argument('--kind', choices=KINDS,
                   help='without it the flow starts in triage (kind pending): see flow kind')
    s.add_argument('--task', required=True, help='the task of the user, in one line')
    s.add_argument('--base', help='the base branch (default: the current branch)')
    s.add_argument('--plan', help='the plan file, when a plan file is the input of the flow')
    s.set_defaults(fn=cmd_flow_start)
    s = flow.add_parser('kind', help='record the triage result of a pending flow (once)')
    s.add_argument('--flow', required=True)
    s.add_argument('--kind', required=True, choices=KINDS,
                   help='simple: one story; complex: an epic')
    s.add_argument('--reason')
    s.set_defaults(fn=cmd_flow_kind)
    s = flow.add_parser('publish-choice', help='record what the user chose for the publish of '
                                               'a single run')
    s.add_argument('--flow', required=True)
    s.add_argument('--mode', choices=['pr', 'push', 'off'], default='pr')
    s.add_argument('--draft', action='store_true')
    s.set_defaults(fn=cmd_flow_publish_choice)
    s = flow.add_parser('stop', help='stop the whole flow: no new runner, stop its sessions')
    s.add_argument('--flow', required=True)
    s.add_argument('--after-task', action='store_true',
                   help='let each runner finish and commit its current task first')
    s.add_argument('--by', default='user')
    s.add_argument('--reason')
    s.set_defaults(fn=cmd_flow_stop)
    s = flow.add_parser('cleanup', help='simple flow: remove the run worktree and branch after '
                                        'its pull request is merged')
    s.add_argument('--flow', required=True)
    s.set_defaults(fn=cmd_flow_cleanup)
    s = flow.add_parser('rebuild', help='bring a lost flow back: from the state mirror, else '
                                        'a complex flow from its Git branches')
    s.add_argument('--flow', required=True)
    s.add_argument('--epic', help='the epic/<slug> branch (default: the one with the owner mark '
                                  'of the flow)')
    s.add_argument('--base', help='the base branch (default: the branch of the main checkout)')
    s.set_defaults(fn=cmd_flow_rebuild)
    s = flow.add_parser('status', help='stage, claims, restarts, steps and sessions of a flow')
    s.add_argument('--flow', required=True)
    s.set_defaults(fn=cmd_flow_status)
    s = flow.add_parser('next', help='the orchestrator chat watches the flow: block until it '
                                     'needs the chat, then print short text')
    s.add_argument('--flow', required=True)
    s.add_argument('--timeout', type=int, default=6900)
    s.add_argument('--json', action='store_true', help='the full report instead of text')
    s.set_defaults(fn=cmd_flow_next)
    s = flow.add_parser('recover', help='after a kill: one action and one brief for each lost '
                                        'worker, session and unfinished operation (changes nothing)')
    s.add_argument('--flow', required=True)
    s.add_argument('--json', action='store_true', help='the full result instead of text')
    s.set_defaults(fn=cmd_flow_recover)
    s = flow.add_parser('list', help='the flows of this repository (any of its worktrees)')
    s.add_argument('--repo', help='a folder of the repository (default: the current folder)')
    s.add_argument('--active', action='store_true', help='only flows that still run')
    s.set_defaults(fn=cmd_flow_list)
    s = flow.add_parser('claim', help='record the worker of a stage (and step) before it starts')
    s.add_argument('--flow', required=True)
    s.add_argument('--worker', required=True, help='the worker label')
    s.add_argument('--stage', required=True, choices=STAGES)
    s.add_argument('--step', help='the design step of the claim')
    s.set_defaults(fn=cmd_flow_claim)
    s = flow.add_parser('release', help='end the claim of a worker')
    s.add_argument('--flow', required=True)
    s.add_argument('--worker', required=True)
    s.set_defaults(fn=cmd_flow_release)
    waitcli.add_parsers(flow)
    flowdone.add_parsers(sub, flow)
    conductor.add_parsers(flow)
    s = sub.add_parser('question')
    question = s.add_subparsers(dest='question_cmd', required=True)
    s = question.add_parser('add', help='add a critical question of a worker to the flow\'s queue')
    s.add_argument('--flow', required=True)
    s.add_argument('--from', dest='sender', required=True, help='the worker label')
    s.add_argument('--question', required=True, help='the question, in one line')
    s.add_argument('--option', action='append', help='an option, one per flag (not with --session)')
    s.add_argument('--kind', choices=QUESTION_KINDS,
                   help='default: the kind of the session prompt, else choice with options, '
                        'else question (free text)')
    s.add_argument('--recommend', type=int, metavar='N', help='the recommended option')
    s.add_argument('--recommend-text', metavar='T',
                   help='the recommended text (a draft: the revision text of --recommend 2)')
    s.add_argument('--reason', required=True, help='why the recommendation')
    s.add_argument('--decision', required=True, help='the policy key of the response time')
    s.add_argument('--details-file', help='more for the user (Markdown), relayed with the question')
    s.add_argument('--session', help='the runner session whose prompt this question is')
    s.add_argument('--prompt', type=int, help='the ID of the open prompt of --session')
    s.add_argument('--approve-design', metavar='FILE',
                   help='the design-review question of this epic file: a yes records its '
                        'revision as accepted (design start takes only that revision)')
    s.set_defaults(fn=cmd_question_add)
    s = question.add_parser('shown', help='the orchestrator showed the head question: its '
                                          'timer starts')
    s.add_argument('qid')
    s.add_argument('--notify', action='store_true',
                   help='send one desktop notification (status in `notified`); also for a '
                        'question shown before')
    s.add_argument('--nudge', action='store_true',
                   help='start the timer process that types a wake line into the chat tab at '
                        'the reminder time and at the deadline (no model call)')
    s.set_defaults(fn=cmd_question_shown)
    s = question.add_parser('wait', help='wait for the answer of a question (worker)')
    s.add_argument('qid')
    # below the 10-minute command limit of Claude Code
    s.add_argument('--timeout', type=int, default=540)
    s.add_argument('--worker', metavar='LABEL',
                   help='the flow worker that runs this: renews its lease while it runs')
    s.set_defaults(fn=cmd_question_wait)
    s = question.add_parser('answer', help='answer a question; a session question goes to its '
                                           'prompt')
    s.add_argument('qid')
    s.add_argument('--choice', type=int)
    s.add_argument('--action', choices=['accept', 'revise', 'edited', 'reject'])
    s.add_argument('--text', help='the answer text (with --action revise: the revision text)')
    s.add_argument('--text-file', help='read --text from a file (no shell quoting)')
    s.add_argument('--reply', metavar='TEXT',
                   help='the plain-text reply of the user: a number, an option, a word '
                        '(accept, revise: TEXT, yes, no, recommended, wait, never) or free '
                        'text. An unclear reply is refused (exit code 2) with the form again')
    s.add_argument('--by', choices=['user', 'agent'],
                   help='who answers; required, except with --reply (then user)')
    s.add_argument('--reason')
    s.set_defaults(fn=cmd_question_answer)
    s = question.add_parser('extend', help='more time for a question, or no auto-answer')
    s.add_argument('qid')
    s.add_argument('--by', default='30m', help='more time from now: 10m, 1h, ...')
    s.add_argument('--never', action='store_true', help='switch auto-answer off')
    s.set_defaults(fn=cmd_question_extend)
    s = question.add_parser('list', help='the questions of a flow, the head first among the open')
    s.add_argument('--flow', required=True)
    s.set_defaults(fn=cmd_question_list)
    s = sub.add_parser('account', description='print the account of this environment: the '
                                              'Claude config folder, the Codex home, the Orca '
                                              'profile and a short hash of the Claude login '
                                              '(no token), and the profile label')
    s.add_argument('--json', action='store_true', help='accepted; the output is always JSON')
    s.set_defaults(fn=cmd_account)
    s = sub.add_parser('quota-probe', description='is the account of this environment free, or '
                                                  'limited until a reset time? Reads the limit '
                                                  'episodes and the CLI\'s own record on disk '
                                                  'first; makes one cheap model call only when '
                                                  'nothing else answers')
    s.add_argument('--cli', choices=QUOTA_CLIS,
                   help='the CLI to ask about (default: the executor of the repository config, '
                        'else claude)')
    s.add_argument('--session', help='read the limit episode of this session only')
    s.set_defaults(fn=cmd_quota_probe)
    s = sub.add_parser('probe')
    s.add_argument('name', choices=[PROBE, RESUME_PROBE, ACCOUNT_PROBE],
                   help=f'{PROBE}: check what survives the end of a chat (a check only): start '
                   f'three dummy processes ({", ".join(PROBE_NAMES)}) and compare them after the '
                   f'chat ends. {RESUME_PROBE}: check with the real codex and agrouter that a '
                   'resume through the Codex wrapper keeps the session id. '
                   f'{ACCOUNT_PROBE}: two model calls check a resume under another account folder')
    s.add_argument('--report', action='store_true',
                   help=f'({PROBE} only) read the dummies: alive, beat, host variables, survived')
    s.add_argument('--stop', action='store_true',
                   help=f'({PROBE} only) end the dummies and release the job')
    s.add_argument('--wrapper', help=f'({RESUME_PROBE} only) the Codex wrapper to probe '
                                     '(default: codex_command of the repository)')
    s.add_argument('--from', dest='source', help=f'({ACCOUNT_PROBE} only) a folder or default')
    s.add_argument('--to', dest='target', help=f'({ACCOUNT_PROBE} only) a folder or default')
    s.add_argument('--cli', choices=QUOTA_CLIS, help=f'({ACCOUNT_PROBE} only) default: claude')
    s.set_defaults(fn=cmd_probe)
    s = sub.add_parser('watchdog')
    watchdog = s.add_subparsers(dest='watchdog_cmd', required=True, metavar='{status,stop}')
    s = watchdog.add_parser('status', help='the watchdog of this state folder: is it running, '
                                           'its last check, the sessions that it looks after')
    s.set_defaults(fn=cmd_watchdog_status)
    s = watchdog.add_parser('stop', help='stop the watchdog and remove its user job; the '
                                         'supervisors continue')
    s.set_defaults(fn=cmd_watchdog_stop)
    s = watchdog.add_parser('run')  # hidden: the watchdog process
    s.add_argument('--once', action='store_true', help='one check only')
    s.add_argument('--root', help='the state folder (its job has no environment variable for it)')
    s.set_defaults(fn=cmd_watchdog_run)
    s = watchdog.add_parser('move')  # hidden: the watchdog runs it for an account switch
    s.add_argument('session')
    s.set_defaults(fn=cmd_watchdog_move)
    s = watchdog.add_parser('ensure')  # hidden: a session start runs it, detached
    s.set_defaults(fn=cmd_watchdog_ensure)
    s = sub.add_parser('_probe_beat')
    s.add_argument('dir')
    s.add_argument('--env-file', help='the clean environment of a service-manager start')
    s.add_argument('--launch-method', default='popen', help='how the launcher started this process')
    s.add_argument('--launch-label', default='', help='the job label in the service manager')
    s.set_defaults(fn=cmd_probe_beat)
    s = sub.add_parser('_supervise')
    s.add_argument('sdir')
    s.add_argument('--env-file', help='the clean environment of a service-manager start: load, '
                                      'delete and re-execute with it')
    s.add_argument('--launch-method', default='popen', help='how the launcher started this process')
    s.add_argument('--launch-label', default='', help='the job label in the service manager')
    s.set_defaults(fn=cmd_supervise)
    s = sub.add_parser('_nudge')
    s.add_argument('flow')
    s.add_argument('qid')
    s.set_defaults(fn=cmd_nudge)
    s = sub.add_parser('_timer_nudge')
    s.add_argument('id')
    s.set_defaults(fn=cmd_timer_nudge)
    s = sub.add_parser('_shim')
    s.add_argument('name')
    s.add_argument('sdir')
    s.add_argument('rest', nargs=argparse.REMAINDER)
    s.set_defaults(fn=cmd_shim)
    return p


def main(argv=None, description=None):
    if common.WINDOWS:
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            if hasattr(stream, 'reconfigure'):
                stream.reconfigure(encoding='utf-8')
    argv = list(sys.argv[1:] if argv is None else argv)
    cli_args = []
    if '--' in argv:
        i = argv.index('--')
        argv, cli_args = argv[:i], argv[i + 1:]
    args = build_parser(description).parse_args(argv)
    args.cli_args = cli_args
    if args.cmd == '_shim':
        args.rest = args.rest + cli_args
    args.fn(args)
