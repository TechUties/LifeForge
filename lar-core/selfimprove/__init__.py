"""Self-improvement loop (S5.5).

Runtime failures become one generic, personal-state-free patch proposed as a
draft PR. The human gate is owner review. This package never merges, never
pushes to main or dev, and never starts a subscription runner.
"""

from selfimprove.loop import Loop
from selfimprove.mine import THRESHOLD
from selfimprove.strip import strip_check

__all__ = ["Loop", "THRESHOLD", "strip_check"]
