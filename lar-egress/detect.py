"""Repeated VPN-path failures. Other paths do not count, and nothing is rewritten."""
from __future__ import annotations

THRESHOLD = 3


class Detector:
    def __init__(self, threshold: int = THRESHOLD) -> None:
        self.threshold = threshold
        self.counts: dict[str, int] = {}
        self.raised: set[str] = set()

    def observe(
        self,
        *,
        provider: str,
        egress_path: str,
        status: int | None = None,
        captcha: bool = False,
        connect_failed: bool = False,
    ) -> bool:
        if egress_path != "vpn_tunnel":
            return False
        bad = connect_failed or captcha or status in {403, 451}
        if not bad or not provider:
            return False
        self.counts[provider] = self.counts.get(provider, 0) + 1
        if self.counts[provider] < self.threshold or provider in self.raised:
            return False
        self.raised.add(provider)
        return True
