"""Triage pipeline: extract → validate → safety net → priority → incidents → automation.

Each stage is a separate, inspectable result on TriageOutcome, so the audit trail can show what
the model saw, what it said, which rule fired and why.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .automation import AutomationEngine, AutomationRecord, build_engine
from .domain import Intent, Priority, Ticket, TriageView
from .extraction import ExtractionRecord, ExtractionStatus, Extractor, ValidatedExtraction, validate
from .related import (Candidate, Judgement, Relationship, RelationshipJudge, UncertainJudge, find_candidates,
                      incidents)
from .rules import RANK, PriorityDecision, Reason, TriageConfig, decide, queue_key, raise_to
from .safety_net import SafetyNet, SafetyNetResult


@dataclass
class TriageOutcome:
    ticket: Ticket
    extraction: ExtractionRecord
    validated: ValidatedExtraction | None
    net: SafetyNetResult
    own: PriorityDecision  # before incident grouping
    final: PriorityDecision  # after incident grouping (raise-only)
    incident_id: str
    links: list[tuple[Candidate, Judgement]] = field(default_factory=list)
    automation: AutomationRecord | None = None

    @property
    def manipulation_flagged(self) -> bool:
        return bool(self.validated and (self.validated.has("manipulation_attempt") or self.validated.manipulation_spans))


def view_of(o: TriageOutcome) -> TriageView:
    v = o.validated
    open_link = any(j.relationship in (Relationship.SAME, Relationship.UNCERTAIN) and c.later == o.ticket.ticket_id
                    for c, j in o.links)
    return TriageView(
        ticket_id=o.ticket.ticket_id,
        priority=o.final.priority,
        intent=v.intent if v else None,
        safety_facts=v.usable_safety_facts if v else frozenset(),
        safety_net_hit=o.net.hit,
        billing_dispute=bool(v and v.has("billing_dispute")),
        manipulation_attempt=o.manipulation_flagged,
        mixed_request=bool(v and v.has("mixed_request")),
        follow_up_to_open_human_ticket=open_link,
        disputes_app_information=bool(v and v.has("disputes_app_information")),
        booking_date_reference=v.booking_date_reference if v else None,
        knowledge_topic=v.knowledge_topic if v else None,
    )


def triage_all(tickets: list[Ticket], extractor: Extractor, judge: RelationshipJudge | None = None,
               net: SafetyNet | None = None, engine: AutomationEngine | None = None) -> list[TriageOutcome]:
    net = net or SafetyNet()
    config = TriageConfig.load()
    judge = judge or UncertainJudge()
    engine = engine or build_engine()

    stage: dict[str, tuple] = {}
    for t in tickets:
        rec = extractor.extract(t)
        validated = validate(t, rec.parsed, rec.prompt_version) if rec.status is ExtractionStatus.OK else None
        scan = net.scan(t)
        stage[t.ticket_id] = (rec, validated, scan, decide(validated, scan, t, config))

    # Related tickets: candidates are deterministic; the judge only labels them.
    extends = {tid: bool(v and (v.has("references_prior_contact") or v.has("recurring_issue") or v.has("ongoing")))
               for tid, (_, v, _, _) in stage.items()}
    by_id = {t.ticket_id: t for t in tickets}
    judged = [(c, judge.judge(by_id[c.earlier], by_id[c.later])) for c in find_candidates(tickets, extends)]
    incident_of = incidents([t.ticket_id for t in tickets], judged)

    # Incident priority = highest member priority; raise only.
    best: dict[str, PriorityDecision] = {}
    for tid, (_, _, _, own) in stage.items():
        inc = incident_of[tid]
        if inc not in best or RANK[own.priority] < RANK[best[inc].priority]:
            best[inc] = own

    outcomes = []
    for t in tickets:
        rec, validated, scan, own = stage[t.ticket_id]
        inc = incident_of[t.ticket_id]
        top = best[inc]
        final = raise_to(own, top.priority, Reason("INCIDENT_MEMBER", f"same incident as {inc}", ""))
        if top.priority is Priority.P1 and top.ongoing and not final.ongoing:
            final = PriorityDecision(final.priority, final.reasons, True, final.journey_enquiry, final.disagreements)
        links = [(c, j) for c, j in judged if t.ticket_id in (c.earlier, c.later)]
        o = TriageOutcome(t, rec, validated, scan, own, final, inc, links)
        o.automation = engine.run(t, view_of(o))
        outcomes.append(o)
    return sorted(outcomes, key=lambda o: queue_key(o.ticket, o.final))
