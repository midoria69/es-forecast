"""Journal de santé des sources de données : affiché sur le site, jamais bloquant."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Health:
    items: list[dict] = field(default_factory=list)

    def _add(self, status: str, sid: str, label: str, detail: str, rows=None, asof=None, fallback=None):
        self.items = [i for i in self.items if i["id"] != sid]
        self.items.append({"id": sid, "label": label, "status": status, "detail": detail,
                           "rows": rows, "asof": asof, "fallback": fallback})

    def ok(self, sid, label, detail="", rows=None, asof=None, fallback=None):
        self._add("ok", sid, label, detail, rows, asof, fallback)

    def warn(self, sid, label, detail, rows=None, asof=None, fallback=None):
        self._add("degraded", sid, label, detail, rows, asof, fallback)

    def fail(self, sid, label, detail):
        self._add("missing", sid, label, detail)

    def to_list(self) -> list[dict]:
        return list(self.items)
