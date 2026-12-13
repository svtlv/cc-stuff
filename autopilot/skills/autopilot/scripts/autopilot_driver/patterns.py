"""Regular expressions and fixed texts that read the runner output, and the wrapper marker."""
import re


SECTION_RE = re.compile(r'^--- (.+) ---$')
# the line that the supervisor writes into output.log before each attempt of the runner
ATTEMPT_RE = re.compile(r'^===== autopilot attempt \d+ .*=====$')
TS_RE = re.compile(r'^\[\d\d-\d\d-\d\d \d\d:\d\d:\d\d\] ?')
# lines the CLI itself prints on trouble; model output mentioning "error" is ignored.
# Ralphex (tag v1.7.0-windows.8, pkg/progress/progress.go) wraps agent text at the terminal
# width and writes a timestamp on every wrapped line, so a wrapped line of agent text can
# start with "failed:". The real failure footer is "Failed: <date> <time> (<elapsed>) - <why>":
# capitalised, with the date and the elapsed time. Only that form matches "Failed:", and it
# is case-sensitive. Every other alternative keeps its case-insensitive match (scoped flag).
FAILED_FOOTER_RE = re.compile(r'^Failed: \d{4}-\d\d-\d\d \d\d:\d\d:\d\d \([^)]*\) - ')
ERROR_RE = re.compile(r"(?i:^(?:ERROR:|panic:|fatal:|error:)|^agrouter: (?!selection:|warning:)|"
                      r"hit your (?:usage |session |weekly |org's monthly )?limit|"
                      r'API Error: \d{3})|' + FAILED_FOOTER_RE.pattern)
# broader net used only to pick the line that explains a failed attempt
EXIT_RE = re.compile(r'(?i)(\berror\b|failed|panic|exit status|limit|denied|not found)')
FATAL_RE = re.compile(r'(?i)(unknown flag|unknown option|no such file|not found in PATH|'
                      r'executable file not found|not a git repository|repository root|'
                      r'worktree already exists|not logged in|authentication|invalid api key|'
                      r'config(?:uration)? error|plan file .*not found|uncommitted changes|'
                      r'unfinished git operation|interactive plan creation is not available)')
# ralphex waiting on a rate limit itself (wait_on_limit / --wait)
LIMIT_WAIT_RE = re.compile(r'rate limit detected: "(.+?)" in (\S+) output, waiting (\S+) before retry')
# ralphex retrying a transient API error as a session timeout
TRANSIENT_RE = re.compile(r'transient (\S+) error detected: "(.+?)"')
# ralphex: the CLI did not find the session that a phase (`task`, `claude-eval`, `codex`) resumes
SESSION_GONE_RE = re.compile(r'^previous ([a-z]+(?:-[a-z]+)*) session no longer exists'
                             r'(?:, starting a new session)?$')
# reset time in agrouter's quota line ("resets at 2026-10-13T15:00:00Z") or the CLI's own text
RESET_ISO_RE = re.compile(r'resets? at (\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d)?(?:Z|[+-]\d\d:?\d\d)?)')
RESET_TEXT_RE = re.compile(r'(?i)\bresets? (?:at |on )?([^;|]{2,60})')
# lines that belong to a limit episode: limit wording only, so agrouter config errors and
# ordinary model text still count as normal output
LIMIT_LINE_RE = re.compile(r"(?i)(hit your (?:usage |session |weekly |org's monthly |individual spend )?"
                           r'limit|quota (?:exhausted|exceeded)|insufficient_quota|rate limit|'
                           r'API Error: 429|429 Too Many Requests|at capacity)')
# wording only the CLIs and the router print: may start an episode on its own
STRONG_LIMIT_RE = re.compile(r"(?i)(hit your (?:usage |session |weekly |org's monthly |individual "
                             r'spend )?limit|quota (?:exhausted|exceeded)|insufficient_quota|'
                             r'API Error: 429|429 Too Many Requests|Selected model is at capacity)')
DIAG_PREFIX_RE = re.compile(r'(?i)^(agrouter:|ERROR:|error: detected)')
# the router refusing to start the CLI while its quota is out ("routing skipped: claude
# subscription quota exhausted; ..."), often wrapped after "quota"
ROUTER_SKIP_RE = re.compile(r'(?i)^agrouter: routing skipped: .*\b(quota|limit)')
# the runner's hint after a pattern error; neither a limit line nor new work
HELP_LINE_RE = re.compile(r"^run '.+' for more information")
# what is actually running: the router's selection line, or the codex executor's banner
SELECTION_RE = re.compile(r'^agrouter: selection: (\{.*\})')
ROUTER_WARNING_RE = re.compile(r'^agrouter: warning: (.+)')
# seconds that a router warning ending in ":" waits for its reason before it is posted alone
WARNING_HOLD_S = 2.0
WRAP_DEFAULT, WRAP_MIN, WRAP_MARGIN = 58, 40, 22


def wrap_width(columns=None):
    """The width at which the runner wraps agent text: COLUMNS - 22, at least 40.

    ralphex (tag v1.7.0-windows.8, pkg/progress/progress.go; not in this repo) uses 58 when
    COLUMNS is not set and stdout is a pipe, which is the case for the supervisor. The width
    comes from the COLUMNS of the environment that the supervisor gives to the runner.
    """
    try:
        return max(WRAP_MIN, int(columns) - WRAP_MARGIN)
    except (TypeError, ValueError):
        return WRAP_DEFAULT


def continues_wrapped(prev_raw, raw, width=WRAP_DEFAULT):
    """True when the line `raw` is the wrapped rest of the line `prev_raw` (Rule 2).

    Both are lines without their timestamp. The runner wraps a line when the next word does
    not fit: the line before is at most `width` long, and it plus a space plus the first word
    of the next line is longer than `width`. Only the router warning uses this rule.
    """
    words = raw.split()
    if prev_raw is None or not words:
        return False
    return len(prev_raw) <= width and len(prev_raw) + 1 + len(words[0]) > width

BANNER_RE = re.compile(r'^(model|reasoning effort): (\S+)$')
CLAUDE_FAMILY = re.compile(r'(?i)^(opus|sonnet|fable|haiku|claude-)')
CODEX_FAMILY = re.compile(r'(?i)^(gpt-|o\d|codex)')
# codex itself cannot run (as opposed to a finding or a limit)
CODEX_DOWN_RE = re.compile(r'(?i)(codex[^\n]*(executable file not found|not found in PATH|no such file|'
                           r'not logged in|login|unauthori[sz]ed|authentication)|'
                           r'(not logged in|please run codex login))')
CLAUDE_DOWN_RE = re.compile(r'(?im)^(?:(?:ERROR:|error:|agrouter:)\s*claude[^\n]*'
                            r'(?:executable file not found|not found in PATH|not logged in|'
                            r'authentication failed|unauthori[sz]ed)|'
                            r'Not logged in(?:\b.*)?$|Please run claude auth login\b)')
PHASES = [
    (re.compile(r'^task iteration'), 'implementing tasks'),
    (re.compile(r'^claude review|^review \d'), 'code review'),
    (re.compile(r'^codex iteration|^custom review|evaluating codex findings'), 'external review'),
    (re.compile(r'^plan iteration'), 'planning'),
    (re.compile(r'^plan review round'), 'plan review'),
    (re.compile(r'finali[sz]e'), 'finalizing'),
]
# the runner's own plan review (ralphex.windows v1.7.0-windows.4+): its stable prompt texts
REVIEW_PICK_Q = 'Review the plan before implementation?'
REVIEW_APPLY_Q = 'Which findings should be applied?'
REVIEW_EXTERNAL, REVIEW_SAME, REVIEW_SKIP = 'External reviewer', 'Same agent', 'Skip review'
REVIEW_ALL, REVIEW_NONE = 'All findings', 'None'
PLAN_REVIEW_MIN = (1, 7, 0, 4)
# the design step that writes an epic (ralphex.windows v1.7.0-windows.7+)
DESIGN_MIN = (1, 7, 0, 7)
# a retried review round resumes its own session (ralphex.windows v1.7.0-windows.5+)
REVIEW_RESUME_MIN = (1, 7, 0, 5)
# agrouter names the source of each field (effective.*.source) on every selection (v1.0.0+)
ROUTER_SOURCES_MIN = (1, 0, 0)
# "  2. MAJOR: Task 3 - text" under "plan review findings:" (the indent is gone after clean_line)
REVIEW_FINDING_RE = re.compile(r'^(\d+)\.\s+(CRITICAL|MAJOR|MINOR):\s*(.*)$')
# lines that end the findings list: a section, the questions, a menu, the answer prompt
FINDINGS_END_RE = re.compile(r'^--- .+ ---$|' + re.escape(REVIEW_APPLY_Q) + '|'
                             + re.escape(REVIEW_PICK_Q) + r'|^Enter your answer|^\d+\)\s|'
                             r'^(plan review|plan revis|applying selected|SELECTED:)')
# the outcome lines that a plan review and a design review share (no "plan" and no "design")
REVIEW_SHARED = (r'warning: .*(review round|read-only guard|valid findings selection)|'
                 r'note: ralphex does not revert')
# the review loop's outcome lines: posted to the chat as plan review updates
REVIEW_LINE_RE = re.compile(
    r'^(plan review skipped|plan review found no issues|no findings selected, plan left unchanged|'
    r'applying selected findings to the plan|plan revised$|max plan review rounds|'
    r'warning: .*(plan review|plan revision)|' + REVIEW_SHARED + ')')
# The design step (ralphex.windows v1.7.0-windows.8: pkg/processor/phase/plan_review_phase.go,
# plan_creation.go, cmd/ralphex.windows/main.go). Its review keeps the round header "plan review
# round N", "plan review findings:" and the findings question of a plan review; the outcome lines
# name the design and the epic. Only a session with a design mode reads these (scan_review).
DESIGN_REVIEW_PICK_Q = 'Review the design before planning?'
START_STORY_Q = 'Start the first story now?'
PLAN_CONTINUE_Q = 'Continue with plan implementation'  # the supervisor answers it `no`
STOP_HERE = 'Stop here'
DESIGN_FINDINGS_END_RE = re.compile(
    r'^--- .+ ---$|' + re.escape(REVIEW_APPLY_Q) + '|' + re.escape(DESIGN_REVIEW_PICK_Q)
    + r'|^Enter your answer|^\d+\)\s|^(plan review|design review|design revis|applying selected|'
    r'SELECTED:)')
DESIGN_REVIEW_LINE_RE = re.compile(
    r'^(design review skipped|design review found no issues|'
    r'no findings selected, epic left unchanged|applying selected findings to the epic|'
    r'design revised$|max design review rounds|'
    r'warning: .*(design review|design revision|epic file|epic format)|' + REVIEW_SHARED + ')')
# writeEpic, before the review of a --design session: the first source of the epic path. A
# resumed session whose epic is written prints the second form (plan_creation.go useWrittenFile)
DESIGN_EPIC_WRITTEN_RE = re.compile(
    r'^(?:design epic written|epic already written by the previous run): (.+?)\s*$')
# the result lines of main.go: a --design session, and a --design-review session
DESIGN_RESULT_RE = re.compile(r'^design creation completed in (\S+), created (.+\.md)\s*$')
DESIGN_REVIEW_DONE_RE = re.compile(r'^design review completed in (\S+?)\.?\s*$')
# the check problems of a design draft: shown before the draft (kept), or sent back to the
# session of the runner (never shown to the user); each problem is one "- " line
DRAFT_PROBLEMS_HEAD = 'design draft still has check problems:'
DRAFT_PROBLEMS_BACK = 'design draft has check problems, sending them back'
DRAFT_READY = 'design draft ready for review'
# finishDesign (main.go): an accepted epic that fails the check ends the run with this line and one
# "- <problem>" line for each problem, and with no start question
EPIC_PROBLEMS_HEAD = 'the epic has problems, fix them first'


WRAPPER_MARKER = 'autopilot-wrapper'
# The version of the generated Codex wrappers. The first marker line of a template reads
# `autopilot-wrapper v<N>: ...`; a marker with no `v<N>` is version 1. v2 carries a Codex
# session resume (`exec <options> resume <id> -`) through unchanged.
WRAPPER_VERSION = 2
# The marker counts only at the start of a comment line (`#`, `rem` or `::`): the name, an
# optional ` v<N>`, then `:` or the end of the line. A script that names a path such as
# tools/autopilot-wrapper, or a comment such as `# autopilot-wrapper is installed separately`,
# holds no marker.
WRAPPER_VERSION_RE = re.compile(
    r'(?im)^[ \t]*(?:#|rem\b|::)[ \t]*' + re.escape(WRAPPER_MARKER)
    + r'(?:[ \t]+v(\d+))?(?=:|[ \t]*$)')


def is_generated_wrapper(text):
    """True when the text holds the marker of a generated wrapper."""
    return bool(WRAPPER_VERSION_RE.search(text or ''))


def wrapper_version(text):
    """The version a generated wrapper's marker names: 1 for a bare marker, None for no marker."""
    found = WRAPPER_VERSION_RE.search(text or '')
    if not found:
        return None
    return int(found.group(1)) if found.group(1) else 1
