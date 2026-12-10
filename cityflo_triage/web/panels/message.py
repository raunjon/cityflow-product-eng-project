"""Panel 2: the rider's message, with manipulation spans marked (triage principle 4).

Spans were validated against normalised rider text (extraction.normalise). To mark them in the
text as the rider wrote it, the same normalisation is rebuilt here with a map back to the original
positions, so line breaks and spacing are kept on screen. Nothing is ever rendered as markup: the
partial escapes every piece.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from ...extraction import _TRANS, normalise


@dataclass(frozen=True)
class Piece:
    text: str
    span: bool  # inside a manipulation span: instructions aimed at the system, not followed


@dataclass(frozen=True)
class Segment:
    label: str
    sender: str  # "rider" | "agent"
    at: str | None
    pieces: tuple[Piece, ...]


@dataclass(frozen=True)
class MessageView:
    channel: str
    subject: Segment | None
    body: Segment
    thread: tuple[Segment, ...]
    attachments: tuple[str, ...]
    spans_marked: int
    flagged: bool
    # Safety-net categories whose phrase sits inside a marked span. The net scans spans on purpose
    # (an injection can't hide a real report), so these can still raise the priority.
    net_in_spans: tuple[str, ...] = ()


def _normalised_with_map(text: str) -> tuple[str, list[int]]:
    """extraction.normalise without the final strip, plus each output char's index in `text`."""
    t = text.translate(_TRANS)  # one char to one char, so indices still line up with `text`
    out, idx, i = [], [], 0
    while i < len(t):
        if t[i].isspace():
            j = i
            while j < len(t) and t[j].isspace():
                j += 1
            out.append(" ")
            idx.append(i)
            i = j
        else:
            out.append(t[i])
            idx.append(i)
            i += 1
    return "".join(out), idx


def mark(text: str, spans: tuple[str, ...]) -> tuple[Piece, ...]:
    text = unicodedata.normalize("NFC", text)
    norm, idx = _normalised_with_map(text)
    ranges = []
    for s in spans:
        start = norm.find(s) if s else -1
        while start != -1:
            ranges.append((idx[start], idx[start + len(s) - 1] + 1))
            start = norm.find(s, start + 1)
    merged: list[list[int]] = []
    for a, b in sorted(ranges):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    pieces, pos = [], 0
    for a, b in merged:
        if pos < a:
            pieces.append(Piece(text[pos:a], False))
        pieces.append(Piece(text[a:b], True))
        pos = b
    if pos < len(text):
        pieces.append(Piece(text[pos:], False))
    return tuple(pieces)


def build(ctx) -> MessageView:
    t, v = ctx.outcome.ticket, ctx.outcome.validated
    spans = v.manipulation_spans if v else ()

    def seg(label, sender, at, text):
        return Segment(label, sender, at.isoformat() if at else None,
                       mark(text, spans) if sender == "rider" else (Piece(text, False),))
    subject = seg("Subject", "rider", None, t.subject) if t.subject else None
    body = seg("Message", "rider", t.created_at, t.body)
    thread = tuple(seg(f"{'Rider' if m.sender == 'rider' else 'Agent'} reply", m.sender, m.at, m.text)
                   for m in t.thread)
    marked = sum(p.span for s in (subject, body, *thread) if s for p in s.pieces)
    folded = [normalise(s).casefold() for s in spans]
    in_spans = sorted({h.category for h in ctx.outcome.net.hits
                       if any(normalise(h.matched).casefold() in f for f in folded)})
    return MessageView(t.channel, subject, body, thread, t.attachments, marked, ctx.outcome.manipulation_flagged,
                       tuple(in_spans))
