#!/usr/bin/env python3
"""Drive the plan-and-execute CLI for the autopilot skills.

The CLI (ralphex) asks questions through a terminal picker and runs for hours.
Agents call tools without a terminal and cannot hold a session open, so this
helper starts the CLI under a detached supervisor, keeps its stdin open,
detects prompts, accepts answers through an inbox, restarts failed runs and
reports progress as compact JSON.

Commands:
  doctor [--json] [--latest|--updates|--skip-updates]  tools, versions, updates, configs
  plan  --desc TEXT [-- ARGS]         start interactive plan creation (with its plan review)
  plan-review PLAN [-- ARGS]          start the runner's review of an existing plan file
  run   --plan PATH [-- ARGS]         start plan execution with auto-restart
  wait  SESSION [--timeout S]         block until an event or a heartbeat
  answer SESSION ...                  answer the prompt the session waits on
  stop  SESSION                       stop the session and its process tree
  list  [--all]                       sessions for this repository
  config-set FILE KEY [...]           set one INI key (secrets via stdin)
  config-show FILE                    print active INI lines, secrets redacted
  catalog                             models and efforts known to the router
"""
import sys
from pathlib import Path

# the code lives in the autopilot_driver package beside this file
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver.cli import main  # noqa: E402

if __name__ == '__main__':
    sys.exit(main(description=__doc__))
