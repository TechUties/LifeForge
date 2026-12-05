"""S9.2 canary stage. Loaded at startup; route_check.py is not edited.

The callable is canary.stage. Run end is canary.on_run_finished, which
echoes the token this process issued. The inert marker is canary.inject.
This module does not call a model.
"""
from __future__ import annotations

from canary import stage

STAGE = {"slot": "canary", "impl": stage, "owner": "S9.2"}
