"""CL.1 clearance stage. Loaded at startup; callers keep using stages.get('clearance')."""
from __future__ import annotations

from classify import check

STAGE = {"slot": "clearance", "impl": check, "owner": "CL.1"}
