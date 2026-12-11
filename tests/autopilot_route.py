"""A decision model start with no real router: the fixture of the tests that start a decision.

`decide.new_start` routes each start (Story 9). A repository with no `.ralphex/config` counts as
"router needed", so a test that starts a decision would call the real `agrouter` of the PATH, send
a line to the owner chat and add flow log lines that the test counts. `no_router` patches
`routing.uses_router` to false: the route has source `rule`, makes no call and sends no line.

    class MyCase(unittest.TestCase):
        def setUp(self):
            autopilot_route.no_router(self)       # the `setUp` form

    with autopilot_route.no_router_for():         # the context manager form
        decide.start(...)

A patch does not reach another process. A test whose decisions start in a real conductor process
gives that process a PATH with no `agrouter` (`path_without_router`), so no real router can start.
Its repository has a `.ralphex/config` with no router (`autopilot_ready.configs`), so the route has
source `rule` there too.

A test of the route itself uses a fake `agrouter` and does not use this fixture.
"""
import contextlib
from unittest import mock

import autopilot_fence  # (the fences of every autopilot test, also when this runs alone)
from autopilot_driver import common, routing


@contextlib.contextmanager
def no_router_for():
    """The block runs with a router check that says: no router."""
    with mock.patch.object(routing, 'uses_router', return_value=False):
        yield


def no_router(case):
    """Patch the router check for the whole test `case`, and undo it at its cleanup."""
    patcher = mock.patch.object(routing, 'uses_router', return_value=False)
    patcher.start()
    case.addCleanup(patcher.stop)


def path_without_router(path):
    """`path` (a PATH value) with no `agrouter`, for the processes that a test starts."""
    return autopilot_fence.path_without(common.ROUTER, path)
