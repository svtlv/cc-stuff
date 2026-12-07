"""The mirror fence of the tests: import this module in every autopilot test module.

The driver mirrors its state into <git common dir>/autopilot-mirror/. AUTOPILOT_MIRROR_FENCE
(test only) limits that to the Git folders below the fence folder. The fence here is a new
empty temporary folder, so the mirror is off for every test and every child process, and no
test can write the mirror of a real repository. The mirror and kill tests set the fence to
the temporary folder that holds their own temporary repository.
"""
import atexit
import os
import shutil
import tempfile

FENCE = tempfile.mkdtemp(prefix='ap-fence-')
os.environ['AUTOPILOT_MIRROR_FENCE'] = FENCE
atexit.register(shutil.rmtree, FENCE, True)
