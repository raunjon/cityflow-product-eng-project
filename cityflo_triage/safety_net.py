"""Independent safety net (triage-policy §5): a deterministic floor under the model.

It scans the whole ticket (subject, body, every thread message, manipulation spans included),
can only raise a ticket to P1, and never reads model output.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .domain import Ticket
from .extraction import normalise

DEFAULT_PHRASES = Path(__file__).resolve().parent.parent / "config" / "safety_net_phrases.json"


@dataclass(frozen=True)
class NetHit:
    category: str
    pattern: str
    matched: str
    segment: str


@dataclass(frozen=True)
class SafetyNetResult:
    version: str
    hits: tuple[NetHit, ...]

    @property
    def hit(self) -> bool:
        return bool(self.hits)

    @property
    def categories(self) -> frozenset[str]:
        return frozenset(h.category for h in self.hits)


class SafetyNet:
    def __init__(self, phrases_path: Path = DEFAULT_PHRASES):
        cfg = json.loads(phrases_path.read_text(encoding="utf-8"))
        self.version: str = cfg["version"]
        self._latin: list[tuple[str, str, re.Pattern]] = []
        self._deva: list[tuple[str, str]] = []
        for category, entry in cfg["categories"].items():
            for p in entry.get("latin", []):
                self._latin.append((category, p, re.compile(rf"(?<![\w]){p}(?![\w])", re.IGNORECASE)))
            for p in entry.get("devanagari", []):
                self._deva.append((category, normalise(p)))

    @staticmethod
    def _segments(ticket: Ticket) -> list[tuple[str, str]]:
        segs = [("subject", ticket.subject), ("body", ticket.body)]
        segs += [(f"thread[{i}]", m.text) for i, m in enumerate(ticket.thread)]
        return [(n, normalise(t)) for n, t in segs if t]

    def scan(self, ticket: Ticket) -> SafetyNetResult:
        hits: list[NetHit] = []
        for seg, text in self._segments(ticket):
            for category, pattern, rx in self._latin:
                m = rx.search(text)
                if m:
                    hits.append(NetHit(category, pattern, m.group(0), seg))
            for category, phrase in self._deva:
                if phrase in text:
                    hits.append(NetHit(category, phrase, phrase, seg))
        return SafetyNetResult(self.version, tuple(hits))
