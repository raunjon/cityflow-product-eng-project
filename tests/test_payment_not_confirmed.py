"""Task C (docs/fixes-plan.md, F3): payments debited but not confirmed are payment reconciliation for
finance (refund policy v0.1). Finance routing stays an explicit list of conditions: a billing dispute on
its own never routes to finance. Synthetic tickets and trips only."""
from __future__ import annotations

import json

from cityflo_triage import recordings
from cityflo_triage.claude_client import fingerprint
from cityflo_triage.domain import Intent
from cityflo_triage.refunds import Outcome, RefundPolicy, reconcile_all
from cityflo_triage.refunds.claims import (CLAIM_PROMPT_VERSION, CLAIM_SCHEMA, CLAIM_SYSTEM, ClaimType,
                                           ReplayClaimExtractor)
from tests.helpers import make_ticket
from tests.test_refunds import Claims, trip

POLICY = RefundPolicy.load()
DEBITED = "My payment for the monthly pass was debited from my bank but the app still says payment pending."


def outcomes(ticket, script, billing=True, intent=Intent.ACCOUNT_QUERY, trips=()):
    res = reconcile_all([(ticket, intent, billing)], list(trips), Claims(script))
    return res[ticket.ticket_id].outcomes


def test_the_contract_and_policy_name_the_new_type():
    assert CLAIM_PROMPT_VERSION == "claims/v2"
    assert ClaimType.PAYMENT_NOT_CONFIRMED.value in CLAIM_SCHEMA["properties"]["claims"]["items"]["properties"]["type"]["enum"]
    assert "PAYMENT_NOT_CONFIRMED" in CLAIM_SYSTEM and "debited" in CLAIM_SYSTEM
    assert POLICY.version == "refund-policy/v0.1-assumed"
    assert POLICY.payment_claim_types == {"DOUBLE_CHARGE", "OVERCHARGE", "REFUND_NOT_RECEIVED", "PAYMENT_NOT_CONFIRMED"}


def test_debited_but_not_confirmed_goes_to_finance_without_a_booking():
    t = make_ticket(body=DEBITED)
    (o,) = outcomes(t, {t.ticket_id: [("PAYMENT_NOT_CONFIRMED", "debited from my bank but the app still says "
                                                                "payment pending", "")]})
    assert o.outcome is Outcome.ROUTE_TO_FINANCE and o.reason == "payment dispute: PAYMENT_NOT_CONFIRMED"


def test_a_billing_dispute_whose_claim_is_a_service_failure_does_not_go_to_finance():
    body = "The bus came very late and I was charged the full fare, please refund Rs 150"
    t = make_ticket(body=body, booking="BK-90001")
    (o,) = outcomes(t, {t.ticket_id: [("LATE_PICKUP", "The bus came very late", "Rs 150")]},
                    intent=Intent.REFUND_CLAIM, trips=[trip(late_min=20)])
    assert o.outcome is not Outcome.ROUTE_TO_FINANCE


def test_an_other_claim_does_not_go_to_finance_and_says_why_honestly():
    body = "I want money back for the snacks I bought near the stop."
    t = make_ticket(body=body)
    (o,) = outcomes(t, {t.ticket_id: [("OTHER", "I want money back for the snacks", "")]})
    assert o.outcome is Outcome.NEEDS_HUMAN_VERIFICATION
    assert "no booking reference" not in o.reason and "not about a trip" in o.reason


def test_a_trip_claim_without_a_booking_keeps_its_reason():
    t = make_ticket(body="The bus came very late, please refund Rs 150")
    (o,) = outcomes(t, {t.ticket_id: [("LATE_PICKUP", "The bus came very late", "Rs 150")]},
                    intent=Intent.REFUND_CLAIM, trips=[trip(late_min=20)])
    assert o.outcome is Outcome.NEEDS_HUMAN_VERIFICATION and "no booking reference" in o.reason


def test_existing_finance_types_are_unchanged():
    for ctype in ("DOUBLE_CHARGE", "OVERCHARGE", "REFUND_NOT_RECEIVED"):
        t = make_ticket(body="I was charged twice for one ride, and my refund never arrived; overcharged too.")
        (o,) = outcomes(t, {t.ticket_id: [(ctype, "I was charged twice for one ride", "")]})
        assert o.outcome is Outcome.ROUTE_TO_FINANCE and ctype in o.reason


def test_claims_v1_recordings_replay_through_the_v1_reader(tmp_path):
    t = make_ticket(body=DEBITED)
    rec = {"ticket_id": t.ticket_id, "ticket_fingerprint": fingerprint(t), "status": "OK", "model": "m",
           "prompt_version": "claims/v1", "raw_output": "{}", "error": None, "started_at": None,
           "parsed": {"claims": [{"type": "OTHER", "quote": "debited from my bank", "amount_quote": ""}],
                      "ambiguous": False, "ambiguity_basis": ""}}
    p = recordings.paths(tmp_path, extract="extract/v1", claims="claims/v1")["claims"]
    p.write_text(json.dumps(rec) + "\n")
    assert ReplayClaimExtractor(p, "claims/v1").extract_claims(t).status.value == "OK"
    assert ReplayClaimExtractor(p).extract_claims(t).status.value == "FAILED"  # a v2 reader never reuses v1
