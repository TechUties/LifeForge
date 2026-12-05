import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from compose_support import COMPOSE_PROFILES, compose_config  # noqa: E402,F401
