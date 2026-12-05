"""Supervisor-ticket rules from §2.3a. The production gateway is S2.1."""
from __future__ import annotations


class Relay:
    def __init__(self):
        self.tickets: dict[str, dict] = {}
        self.executions: list[dict] = []
        self.proposals: list[dict] = []
        self.legacy_rows: list[dict] = []

    def delegate(self, *, request_id, tool, arguments_hash, ns, decision, act, proposal_id, now, timeout_s=45):
        if decision not in ("allow", "confirmed"):
            return {"ok": False, "status": 403, "code": "POLICY_DENIED"}
        self.tickets[request_id] = {
            "request_id": request_id,
            "tool": tool,
            "arguments_hash": arguments_hash,
            "ns": ns,
            "act": act,
            "proposal_id": proposal_id,
            "exp": now + timeout_s + 5,
            "used": False,
        }
        return {"ok": True, "token_iss": "svc:mcp_gateway", "act": act}

    def callback(self, *, request_id, tool, arguments_hash, act, iss, now, marker=True):
        ticket = self.tickets.get(request_id)
        if not marker or iss != "svc:langgraph_supervisor" or ticket is None:
            self._deny()
            return {"ok": False, "status": 403, "code": "POLICY_DENIED"}
        if ticket["used"] or now > ticket["exp"]:
            self._deny()
            return {"ok": False, "status": 403, "code": "POLICY_DENIED"}
        if ticket["tool"] != tool or ticket["arguments_hash"] != arguments_hash or ticket["act"] != act:
            self._deny()
            return {"ok": False, "status": 403, "code": "POLICY_DENIED"}
        ticket["used"] = True
        self.executions.append({"request_id": request_id, "tool": tool})
        return {"ok": True, "status": 200, "executed": 1}

    def _deny(self):
        return None
