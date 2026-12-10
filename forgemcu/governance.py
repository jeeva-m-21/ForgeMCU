"""Role-based permission policy with an append-only JSONL audit log.

Every agent action (run, read, write) is checked here and recorded, allowed or not.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, FrozenSet, Mapping, Optional


class PolicyViolation(PermissionError):
    """An agent attempted an action outside its role."""


DEFAULT_PERMISSIONS: Mapping[str, FrozenSet[str]] = {
    "architecture_agent": frozenset({"run:agent", "read:spec", "write:architecture"}),
    "code_agent": frozenset({"run:agent", "read:spec", "read:architecture", "read:module_code", "write:module_code", "write:firmware"}),
    "test_agent": frozenset({"run:agent", "read:spec", "read:module_code", "read:firmware", "write:tests"}),
    "quality_agent": frozenset({"run:agent", "read:spec", "read:module_code", "read:firmware", "read:tests", "write:reports"}),
    "build_agent": frozenset({"run:agent", "read:module_code", "read:firmware", "read:tests", "write:build_log"}),
}


def role_of(agent_id: str) -> str:
    """`code_agent:led` -> `code_agent`."""
    return agent_id.split(":", 1)[0]


class Policy:
    def __init__(self, audit_path: Path, permissions: Optional[Mapping[str, FrozenSet[str]]] = None):
        self.audit_path = Path(audit_path)
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        self.permissions = permissions or DEFAULT_PERMISSIONS
        self._lock = threading.Lock()

    def is_allowed(self, agent_id: str, action: str, resource: str) -> bool:
        perms = self.permissions.get(role_of(agent_id), frozenset())
        return f"{action}:{resource}" in perms or f"{action}:{resource.split(':', 1)[0]}" in perms

    def require(self, agent_id: str, action: str, resource: str, detail: Optional[Dict[str, Any]] = None) -> None:
        allowed = self.is_allowed(agent_id, action, resource)
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "agent_id": agent_id,
            "action": action,
            "resource": resource,
            "allowed": allowed,
        }
        if detail:
            entry["detail"] = detail
        with self._lock, self.audit_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        if not allowed:
            raise PolicyViolation(f"{agent_id} may not {action} {resource}")
