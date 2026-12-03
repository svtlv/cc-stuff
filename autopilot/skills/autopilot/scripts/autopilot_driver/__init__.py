"""The code behind `autopilot.py`; a module imports only from the modules above it.

    patterns, common          runner-output patterns; shared constants and helpers
    ini, timing, limits       INI files and config paths; durations and policy; limits
    templates, docsconfig     config templates; the routing wrapper and its docs
    updates, capabilities     tool versions and updates; Claude, Codex and review support
    worktree, place, wake     checkout state; where a run works; waking the owner chat
    plancheck, sessions       plan checks; sessions and the plan, plan-review and run commands
    doctor, events            the doctor and config-summary commands; event lines and models
    watch, hooks, answers     wait and next; the Stop hook; answers to prompts
    publish, report           pull requests; the final report
    supervisor, control, cli  the detached supervisor; stop, resume and shims; argparse
"""
