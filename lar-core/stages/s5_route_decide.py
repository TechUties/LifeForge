"""S5.4 routing stage. Loaded at startup as route.decide and the route/check stage."""
from __future__ import annotations

from route_policy import decide

STAGE = {"slot": "routing", "impl": decide, "owner": "S5.4"}
