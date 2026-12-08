"""The fences of the tests: import this module in every autopilot test module.

The mirror fence: the driver mirrors its state into <git common dir>/autopilot-mirror/.
AUTOPILOT_MIRROR_FENCE (test only) limits that to the Git folders below the fence folder. The
fence here is a new empty temporary folder, so the mirror is off for every test and every child
process, and no test can write the mirror of a real repository. The mirror and kill tests set
the fence to the temporary folder that holds their own temporary repository.

The watchdog fence: AUTOPILOT_WATCHDOG=off (test only) stops the driver from starting a watchdog
and from making, changing or removing its user job, in every test and every child process.

The home: `temp_home` gives the test process and its children a temporary home folder.

The Orca fence: the variables that name the Orca chat or tab of the person who runs the tests go
away, so no test records it as a wake target or sends a line to it. A test of these targets sets
its own values and a fake `orca`.
"""
import atexit
import os
import shutil
import tempfile

import temp_home  # noqa: F401  (a test file that runs alone gets the temporary home too)

FENCE = tempfile.mkdtemp(prefix='ap-fence-')
os.environ['AUTOPILOT_MIRROR_FENCE'] = FENCE
os.environ['AUTOPILOT_WATCHDOG'] = 'off'
for name in ('ORCA_AGENT_SESSION_ID', 'ORCA_CLI_COMMAND', 'ORCA_TERMINAL_HANDLE'):
    os.environ.pop(name, None)
atexit.register(shutil.rmtree, FENCE, True)
