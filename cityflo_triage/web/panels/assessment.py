"""Panel 3: what the model claimed and what the rules decided. Every fact is shown with its
quote; a fact the rules did not use says why."""
from __future__ import annotations

from dataclasses import dataclass

from ...extraction import ExtractionStatus


@dataclass(frozen=True)
class FactRow:
    name: str
    quote: str
    basis: str
    problem: str | None  # None for a fact the rules used


@dataclass(frozen=True)
class AssessmentView:
    source: str  # "replayed recording" | "live model call" | "not assessed"
    model: str
    prompt_version: str
    failure: str | None
    complete: bool
    intent: str | None
    intent_quote: str
    used: tuple[FactRow, ...]
    not_used: tuple[FactRow, ...]
    problems: tuple[str, ...]
    reasons: tuple[tuple[str, str, str], ...]  # (rule, detail, evidence), in decision order
    net_version: str
    net_hits: tuple[tuple[str, str, str], ...]  # (category, matched text, segment)
    disagreements: tuple[str, ...]


def build(ctx) -> AssessmentView:
    o = ctx.outcome
    x, v = o.extraction, o.validated
    ok = x.status is ExtractionStatus.OK
    facts = v.facts.values() if v else ()
    return AssessmentView(
        source=("replayed recording" if x.replayed else "live model call") if ok else "not assessed",
        model=x.model, prompt_version=x.prompt_version, failure=None if ok else (x.error or "extraction failed"),
        complete=bool(v and v.complete),
        intent=str(v.intent) if v and v.intent else None, intent_quote=v.intent_quote if v else "",
        used=tuple(FactRow(f.name, f.quote, f.basis, None) for f in facts if f.usable),
        not_used=tuple(FactRow(f.name, f.quote, f.basis, f.problem or "not usable")
                       for f in facts if f.present and not f.usable),
        problems=tuple(v.problems) if v else (),
        reasons=tuple((r.rule, r.detail, r.evidence) for r in o.final.reasons),
        net_version=o.net.version, net_hits=tuple((h.category, h.matched, h.segment) for h in o.net.hits),
        disagreements=tuple(o.final.disagreements),
    )
