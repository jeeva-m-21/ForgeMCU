"""Hard spending cap shared by every LLM call that uses the same ledger file.

The ledger is a small JSON file, so separate CLI runs and eval runs all count against
one cap. A call is refused *before* it is sent once the remaining budget is below the
worst-case cost of that call.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


class BudgetExceeded(RuntimeError):
    """Raised instead of making an LLM call that could exceed the spending cap."""


@dataclass
class Budget:
    cap_usd: float
    ledger: Optional[Path] = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _spent_mem: float = 0.0

    def spent(self) -> float:
        if self.ledger and self.ledger.is_file():
            try:
                return float(json.loads(self.ledger.read_text()).get("spent_usd", 0.0))
            except (ValueError, OSError):
                return 0.0
        return self._spent_mem

    def remaining(self) -> float:
        return max(0.0, self.cap_usd - self.spent())

    def reserve(self, worst_case_usd: float) -> None:
        if worst_case_usd > self.remaining():
            raise BudgetExceeded(
                f"LLM budget exhausted: spent ${self.spent():.4f} of ${self.cap_usd:.2f}; next call could cost up to ${worst_case_usd:.4f}"
            )

    def record(self, cost_usd: float) -> float:
        with self._lock:
            total = self.spent() + cost_usd
            if self.ledger:
                self.ledger.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.ledger.with_suffix(".tmp")
                tmp.write_text(json.dumps({"spent_usd": round(total, 6), "cap_usd": self.cap_usd}))
                tmp.replace(self.ledger)
            else:
                self._spent_mem = total
            return total
