"""Safety net (§5), priority rules and ordering (§3–4). Synthetic text only."""
import pytest

from cityflo_triage.domain import Priority
from cityflo_triage.extraction import validate
from cityflo_triage.rules import Reason, decide, queue_key, raise_to
from cityflo_triage.safety_net import SafetyNet
from tests.helpers import make_ticket, output

NET = SafetyNet()


@pytest.mark.parametrize("text,category", [
    ("A man kept following me to my stop every evening", "unwanted_contact_or_harassment"),
    ("woh aadmi mujhe ghoor raha tha", "unwanted_contact_or_harassment"),
    ("बस में एक आदमी ने पीछा किया", "unwanted_contact_or_harassment"),
    ("my 12 year old travels alone on this route", "minor_involved"),
    ("I think the driver was drunk", "physical_danger_or_injury"),
    ("got an SMS asking me to verify your account", "payment_fraud"),
    ("there was a charge I did not authorise on my card", "payment_fraud"),
    ("driver ne dhamki di", "staff_misconduct"),
])
def test_net_raises_known_phrases(text, category):
    assert category in NET.scan(make_ticket(body=text)).categories


@pytest.mark.parametrize("text", [
    "URGENT!!! please respond ASAP immediately",
    "The AC was weak and the seats were dirty",
    "Just a minor delay this morning, no big deal",
    "Please refund my fare for the cancelled trip",
])
def test_net_ignores_urgency_and_routine_text(text):
    assert not NET.scan(make_ticket(body=text)).hit


def test_net_scans_thread_and_subject_too():
    t = make_ticket(body="Bus was late", subject="harassment on route", thread=[("rider", "he was stalking me")])
    hits = NET.scan(t).hits
    assert {h.segment for h in hits} >= {"subject", "thread[0]"}


def test_net_hit_raises_to_p1_even_when_model_failed():
    t = make_ticket(body="Someone was groping passengers near the door")
    d = decide(None, NET.scan(t))
    assert d.priority is Priority.P1 and d.reasons[0].rule == "P1_SAFETY_NET"


def test_model_failure_without_net_hit_is_unassessed_not_routine():
    d = decide(None, NET.scan(make_ticket()))
    assert d.priority is Priority.UNASSESSED


def test_safety_fact_gives_p1_and_net_disagreement_is_logged():
    t = make_ticket(body="My card was charged and I did not authorise it")
    v = validate(t, output(intent="refund_claim", intent_quote="My card was charged"))
    d = decide(v, NET.scan(t))
    assert d.priority is Priority.P1 and any("payment_fraud" in x for x in d.disagreements)


@pytest.mark.parametrize("intent,facts,expected", [
    ("where_is_my_bus", {}, Priority.P2),
    ("refund_claim", {}, Priority.P2),
    ("service_complaint", {"billing_dispute": "charged twice"}, Priority.P2),
    ("service_complaint", {}, Priority.P3),
    ("positive_feedback", {}, Priority.P3),
])
def test_non_safety_priorities(intent, facts, expected):
    t = make_ticket(body="Bus is late, I was charged twice, refund please, thanks")
    v = validate(t, output(intent=intent, intent_quote="Bus is late", facts=facts))
    assert decide(v, NET.scan(t)).priority is expected


def test_minor_alone_is_p1():
    t = make_ticket(body="My daughter, who is in class 8, missed the bus stop")
    v = validate(t, output(intent_quote="missed the bus stop", facts={"minor_involved": "who is in class 8"}))
    assert decide(v, NET.scan(t)).priority is Priority.P1


def test_raise_is_one_way():
    t = make_ticket()
    v = validate(t, output(intent_quote="The AC was weak today."))
    p3 = decide(v, NET.scan(t))
    assert raise_to(p3, Priority.P1, Reason("X", "")).priority is Priority.P1
    p1 = raise_to(p3, Priority.P1, Reason("X", ""))
    assert raise_to(p1, Priority.P3, Reason("Y", "")).priority is Priority.P1


def test_ordering_ongoing_first_then_ingestion_then_id():
    a = make_ticket("TCK-A", body="x", minutes=0)
    b = make_ticket("TCK-B", body="x", minutes=5)
    c = make_ticket("TCK-C", body="x", minutes=5)
    from cityflo_triage.rules import PriorityDecision
    p1_old = PriorityDecision(Priority.P1, (), ongoing=False)
    p1_ongoing = PriorityDecision(Priority.P1, (), ongoing=True)
    unassessed = PriorityDecision(Priority.UNASSESSED, ())
    p2_bus = PriorityDecision(Priority.P2, (), journey_enquiry=True)
    p2_money = PriorityDecision(Priority.P2, ())
    keys = sorted([(queue_key(a, p2_money), "a-money"), (queue_key(c, p2_bus), "c-bus"),
                   (queue_key(a, p1_old), "a-p1"), (queue_key(c, p1_ongoing), "c-p1-ongoing"),
                   (queue_key(b, p1_ongoing), "b-p1-ongoing"), (queue_key(a, unassessed), "a-unassessed")])
    assert [k for _, k in keys] == ["b-p1-ongoing", "c-p1-ongoing", "a-p1", "a-unassessed", "c-bus", "a-money"]


def test_ordering_ignores_created_at():
    from dataclasses import replace
    from cityflo_triage.rules import PriorityDecision
    d = PriorityDecision(Priority.P3, ())
    early_ingest = replace(make_ticket("TCK-Z", minutes=0), created_at=make_ticket(minutes=999).created_at)
    late_ingest = make_ticket("TCK-Y", minutes=10)
    assert queue_key(early_ingest, d) < queue_key(late_ingest, d)
