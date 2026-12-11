"""The passes of the conductor over a SIMPLE flow (Story 15): one story, no epic.

`Conductor.step` calls `conduct` for a SIMPLE flow after its checks of a quiet flow and of a final
record. The stages of the flow are not here yet, so a pass does no work and ends the process. The
record stays open: no chat worker starts for the flow, and the key `driver_steps` is off by default.

Layer: only `conductor` imports it.
"""


def conduct(conductor, rec, info):
    """One pass over a SIMPLE flow: None to go on, else the result of the process."""
    return conductor.result('quiet', reason='the driver has no stage for a simple flow yet')
