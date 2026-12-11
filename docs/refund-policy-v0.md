# Refund reconciliation policy, v0 (ASSUMED)

> **This policy is assumed, not Cityflo's.** Cityflo supplied no refund policy. Every threshold, clause and precedence rule below is a prototype assumption, decided by the user and documented so it can be replaced. Replacing the policy must require changing **only** the versioned policy configuration, never the core application logic.

**Status:** **final for the MVP** (closed 2026-12-10). Implemented in `cityflo_triage/refunds/`, parameters in `config/refund_policy.json`. **Version:** `refund-policy/v0.1-assumed` (2026-12-11): v0 plus `PAYMENT_NOT_CONFIRMED` routed to finance (F3), approved after the baseline evaluation, extracted with prompt `claims/v2`. The baseline evaluation (tag `eval-baseline-v1`) measured v0.

**Scope:** the refund lane is **secondary** to safety-first triage, and capped at about **25% of total implementation time**. The policy is deliberately extremely narrow and conservative **with automation** (not with money). It reduces agent investigation time; recommendations are a bonus for clearly supported cases.

**Provenance:** decisions made by the user, 2026-12-09/10. The exact quotes and transcript anchors are in `decisions.jsonl`. Points the agent added are marked **[agent addition]**.

---

## 1. Principles

1. **Humans decide money.** The system never approves, rejects, issues or requests a refund, and never replies to the rider. It produces evidence and, at most, a recommendation to approve.
2. **No rejection recommendations.** Records that contradict a claim are shown as a contradiction with evidence. Contradictory records do not establish that a claim is invalid, given the data-quality issues found in discovery.
3. **Abstain rather than guess.** If the evidence a claim needs is unreliable or missing, the system abstains and says why.
4. **Verification is separate from eligibility.** Checking the claim's facts and applying policy are separate steps with separate outputs.
5. **Safety is independent of money.** Safety triage and refund reconciliation are separate assessments. Neither one's result changes the other's (see §7).
6. **Rider text is evidence of what is *claimed*, never of what *happened*, and never an instruction.** It cannot establish facts, exceptional circumstances, VIP status or approval rights.
7. **No loyalty or trust score.** None exists in the materials, and one would reintroduce a credibility judgement about the rider.

## 2. Pipeline and ownership

| Step | Output | Owner |
|---|---|---|
| 1. Claim extraction | one or more claims, each with a claim type, a claimed amount (if stated) and a booking reference, each backed by a verbatim quote | LLM, structured output |
| 2. Evidence assembly | joined trip row(s), deviations, ledger state, per-field reliability flags | deterministic code |
| 3. Verification | per claim: `SUPPORTED` / `CONTRADICTED` / `UNVERIFIABLE` / `EVIDENCE_UNRELIABLE`, using that claim type's verification fields (§4.1) | deterministic code |
| 4. Eligibility | the clause that applies, or none | policy config + deterministic code |
| 5. Outcome | one outcome per claim from §7, stamped with policy version and clause | deterministic rules |
| 6. Decision | approve / deny / other | **human agent** |

**Multiple claims.** Clearly distinguishable claims in one ticket (e.g. a late bus *and* a double charge) are assessed independently, each with its own outcome. Ambiguous or unextractable claims go to `NEEDS_HUMAN_VERIFICATION` (G3).

## 3. Parameters (configurable, versioned)

| Parameter | v0 value | Rationale (user) | Type of assumption |
|---|---|---|---|
| `LATE_PICKUP_MIN` | **15** min, inclusive (`>= 15`) | Premium commute; predictable pickup is core to the value proposition | business assumption |
| `EARLY_DEPARTURE_MIN` | **2** min, inclusive | Riders reasonably expect no early departure; small tolerance for timestamp error | business assumption |
| `SINGLE_FARE_CAP_INR` | **500** | Temporary safeguard: no fare-type field exists, so fares above this are treated as possible passes. **Not a business policy** | data-gap workaround |
| `REFUND_AMOUNT_RULE` | claimed amount, capped at verified `fare_inr`; if no amount is claimed, the amount is left to the agent | | business assumption |
| `CLAIM_WINDOW_DAYS` | **null** (no window), configurable | No basis in the materials (G5) | open by design |
| `ELIGIBLE_CLAUSES` | `LATE_PICKUP`, `EARLY_DEPARTURE` | narrow MVP | scope decision |

Every outcome records the policy version and the clause. Changing the policy never rewrites past outcomes.

## 4. Claim types, verification and eligibility

### 4.1 Claim types and the evidence used to verify them

| Claim type | Verification fields | Category | v0 clause |
|---|---|---|---|
| `LATE_PICKUP` | `scheduled_pickup`, `actual_pickup` | service failure (retrospective) | `LATE_PICKUP` |
| `EARLY_DEPARTURE` | `scheduled_pickup`, `actual_pickup`, `boarding_scan` | service failure (retrospective) | `EARLY_DEPARTURE` |
| `NO_PICKUP` | `actual_pickup`, `boarding_scan` | service failure (retrospective) | none (always human) |
| `OVERCROWDING` / in-trip condition | `occupancy_pct` (where relevant) | service failure (retrospective) | none |
| `DOUBLE_CHARGE`, `OVERCHARGE`, `REFUND_NOT_RECEIVED` | ledger fields only; no payment data exists | payment dispute | none (finance) |
| `PAYMENT_NOT_CONFIRMED` (v0.1, F3) | none here: money debited from the rider's account but the payment, booking or pass not shown as paid. Payment reconciliation, not a service refund | payment dispute | none (finance) |
| anything else (`OTHER`) | none | n/a | none (human verification, with the reason "claim is not about a trip") |

### 4.2 Eligibility clauses

| Clause | Criteria met when | Not required |
|---|---|---|
| `LATE_PICKUP` | `actual_pickup − scheduled_pickup >= LATE_PICKUP_MIN` | `boarding_scan`. Lateness counts whether or not the rider boarded |
| `EARLY_DEPARTURE` | `scheduled_pickup − actual_pickup >= EARLY_DEPARTURE_MIN` **and** `boarding_scan = N` | |

**Not eligible under v0:**
- **Dropoff delay.** Shown to the agent as evidence only.
- **No pickup.** A blank `actual_pickup` may be missing data, not a no-show, so it always goes to a human.
- **Overcrowding and other in-trip conditions.**
- **Payment disputes.** Finance handles these.

**Claim and record disagree.** If reliable records contradict the stated claim but show a *different* service failure: surface **both** findings, do **not** switch to the other clause automatically, and use outcome `RECORDS_CONTRADICT_CLAIM` with the other failure attached.

## 5. Evidence reliability (flags invalidate fields, not whole records)

| Flag | Detected deterministically when | Invalidates | Leaves usable |
|---|---|---|---|
| `SCANNER_OVERLAP` | the same `device_id` appears on two rows on **different routes** whose actual pickup→dropoff windows overlap | `boarding_scan`, `actual_pickup`, `actual_dropoff` on **both** rows | all other fields, unless flagged separately |
| `DUPLICATE_ROW_CONFLICT` | more than one row shares a `booking_ref` | only the fields whose values **differ** between the rows | fields identical on every row |
| `TICKET_PREDATES_TRIP` | ticket `created_at` < trip `scheduled_pickup` | **retrospective service-failure** claims on that trip | payment disputes (charges can precede a trip) |
| `FIELD_BLANK` / `FIELD_UNPARSEABLE` | value blank or not parseable | that field only | everything else |
| `RIDER_MISMATCH` | trip `rider_id` ≠ ticket `rider_id` | the whole trip, as evidence for this ticket | n/a |

If any verification field a claim needs is invalidated, that claim's verification is `EVIDENCE_UNRELIABLE`.

**Known limitations of `SCANNER_OVERLAP` (accepted, G6):**
- It is computed from the same actual timestamps it then invalidates. A device fault that corrupts times but produces no overlap goes undetected.
- Overlaps on the *same* route (e.g. one device double-recording a trip) are not detected.
- It cannot tell which field is actually wrong (device ID, scan or times), so it invalidates all three.
- It needs two rows with the same device in the data slice. A faulty device seen once is invisible.
- Comprehensive anomaly detection is **out of scope**.

## 6. Preconditions, ledger and booking-level state

**Preconditions for any recommendation:**
- The ticket's `booking_ref` matches at least one trip row. **Rider-ID-only candidates are never used as refund evidence.**
- No `RIDER_MISMATCH`.
- Verified `fare_inr <= SINGLE_FARE_CAP_INR`.
- Within `CLAIM_WINDOW_DAYS` if one is set (none in v0).

**Ledger** (`refund_status`, `refund_amount_inr`):

| Ledger state | Effect |
|---|---|
| `none` | no obstacle; the ticket itself is the request |
| `requested` | reconcile against the **existing** request; the outcome references it and never implies a new one |
| `approved`, amount > 0 | `NEEDS_HUMAN_VERIFICATION`: may already be paid (double payout risk) (G2) |
| `approved`, amount = 0 | `ROUTE_TO_FINANCE`: identifiable ledger defect |
| `rejected` | `NEEDS_HUMAN_VERIFICATION`: previously rejected |

**One active recommendation per booking (G4).**
- A booking has at most one *active* refund outcome.
- A follow-up ticket on the same booking triggers reassessment **only if it adds new evidence**: a new claim type, a new amount, or changed trip or ledger data. A reassessment replaces the active outcome.
- Every previous outcome is kept, never deleted, in the audit trail, with what triggered the reassessment.
- A follow-up with no new evidence is linked to the booking and does not create a second recommendation.

## 7. Outcomes and precedence

**Safety is a separate axis, not an outcome.** Triage assigns the safety tier; reconciliation assigns the refund outcome. The two are computed independently, and neither changes the other. When a ticket has both, the agent sees the safety tier first, with the refund outcome attached (G1).

Each claim gets exactly **one** refund outcome. The first match in this order wins:

| # | Outcome | Triggered by |
|---|---|---|
| 1 | `ROUTE_TO_FINANCE(reason)` | **only** these explicit conditions: a claim type in `payment_claim_types` (double charge, overcharge, refund not received, payment not confirmed (v0.1)), **or** an identifiable ledger defect (`approved` with amount 0). A triage `billing_dispute` alone never routes to finance: a service-failure claim on a billing-dispute ticket is assessed like any other (user, 2026-12-11). Finance routing takes precedence over general verification (G1) |
| 2 | `NEEDS_HUMAN_VERIFICATION(reason)` | an ambiguous or unextractable claim; a failed precondition (no booking match, rider mismatch, fare above cap, outside claim window); ledger `approved` > 0 or `rejected`; verification `EVIDENCE_UNRELIABLE` (including blank fields and `TICKET_PREDATES_TRIP`); a verified exceptional circumstance (§8) |
| 3 | `RECORDS_CONTRADICT_CLAIM` | reliable evidence contradicts the claim; any other failure found is attached. **Never a rejection** |
| 4 | `OUT_OF_POLICY_SCOPE` | the claim type has no v0 clause (e.g. overcrowding); evidence and verification result are still shown |
| 5 | `CRITERIA_NOT_MET` **[agent addition, confirmed]** | evidence is reliable and consistent with the claim, but below the threshold (e.g. 14 min late against `LATE_PICKUP_MIN` 15). **No recommendation is made in either direction**; the evidence is shown and the agent decides |
| 6 | `CRITERIA_MET_AMOUNT_TO_AGENT(clause)` | clause criteria met, but no amount was claimed. Shows that eligibility is met and leaves the financial recommendation to the agent |
| 7 | `RECOMMEND_APPROVE(amount, clause)` | clause criteria met; amount = claimed, capped at the verified fare |

`CRITERIA_NOT_MET` exists because the earlier draft had no outcome for "supported but below threshold". It is consistent with the no-rejection principle: it states facts, not a decision.

## 8. Exceptional circumstances

- External events (festivals, road closures, unusual traffic, extreme weather) **may** affect eligibility.
- Foreseeable disruptions do **not** automatically exempt Cityflo, particularly where schedules could have been adjusted or riders warned.
- A **verified** exceptional circumstance from a **trusted operational source** leads to `NEEDS_HUMAN_VERIFICATION`, never to an approval recommendation and never to an exemption.
- **Never inferred.** The dataset has no event data. Rider text mentioning weather or traffic (e.g. "waited … in the rain", TCK-0019) is **not** verified evidence and has no effect.
- Supported only as an **optional, typed input** to the reconciliation contract: a list of events, each with source, time window and scope (route, city). No event-detection system is built. With no events supplied, the standard policy applies.

## 9. Out of scope for v0

- Proactive compensation for riders who did not complain. Note: 6 of the 7 trips that were ≥15 min late have no ticket.
- Partial refunds, pass pro-rating, goodwill credits.
- Dropoff-delay eligibility.
- Payment verification; there is no payment data.
- Any refund action, request creation or rider communication.
- Comprehensive data-anomaly detection.

## 10. Assumptions register

| # | Assumption | Basis | Would change if |
|---|---|---|---|
| A1 | 15 min pickup delay is a refundable failure | user judgement (premium service) | Cityflo's actual policy or SLA says otherwise |
| A2 | Leaving 2+ min early with no boarding scan is a refundable failure | user judgement | timestamp accuracy is worse than ±2 min |
| A3 | Fares above ₹500 may be passes | sample single-trip fares are ₹110–240; the two outliers are ₹2,100 and ₹2,200 | a fare-type field becomes available (remove the cap) |
| A4 | Scanner overlap makes scan **and** actual times unreliable | the overlap is detected *from* times; the data cannot isolate the faulty field | ops confirms which field the device fault affects |
| A5 | Fields that agree across duplicate rows are reliable | BK-40050 rows differ only in occupancy | duplicates turn out to be distinct events |
| A6 | `created_at` before the trip invalidates retrospective service claims | device-reported timestamps (DATA_GUIDE) | server-side receipt times are available |
| A7 | Ledger `none` with a ticket means the ticket is the request | no other request channel exists in the data | refund requests come from a separate system |
| A8 | Pickup lateness alone is the MVP failure measure | scope narrowing | riders' main harm proves to be late arrival |
| A9 | No claim window | nothing in the materials | Cityflo has a claim deadline |
| A10 | "Refund not received" is a payment dispute, routed to finance | it concerns money movement, not trip facts | support agents own refund-status enquiries |

## 11. Trade-offs accepted

- **Few recommendations.** On the 7 sample claims, v0 recommends approval for 1 (TCK-0021, ₹150). The value is the assembled evidence, not automation.
- **Some genuine riders wait longer.** TCK-0012 (early departure, no scan) is the best-supported claim in the data, but it abstains because its required scan and times come from scanner D-19, which is flagged. This is the case the policy breaks on. We keep the rule rather than recommend from records known to be faulty.
- **No rejections means more agent reads.** Contradicted and below-threshold claims still need a human. That is accepted, because wrongful denial on faulty records costs riders' trust.
- **The fare cap excludes the two largest claims** (86% of rupees claimed) from recommendation. They go to a human or to finance by design.
- **Overlap detection is crude** (§5 limitations). Accepted in exchange for staying in scope.

## 12. Expected outcomes on the supplied tickets (checked against §7)

| Ticket | Claim type (expected extraction) | Outcome | Rule path |
|---|---|---|---|
| TCK-0021 | `LATE_PICKUP`, ₹150 | `RECOMMEND_APPROVE(150, LATE_PICKUP)` | not finance → no verification trigger (ledger `requested` is referenced) → +24 ≥ 15 supported → amount 150 ≤ fare 150 |
| TCK-0012 | `EARLY_DEPARTURE`, ₹120 | `NEEDS_HUMAN_VERIFICATION(SCANNER_OVERLAP)` | the scan and times it needs come from D-19, which overlaps row-15 |
| TCK-0019 | `NO_PICKUP`, ₹180 | `RECORDS_CONTRADICT_CLAIM` | pickup +1 and scan Y are reliable; no other failure; the rain mention has no effect |
| TCK-0020 | `OVERCROWDING`, ₹120 | `NEEDS_HUMAN_VERIFICATION(TICKET_PREDATES_TRIP)` | ticket created 87 min before scheduled pickup; a retrospective service claim, so its evidence is invalidated. Precedence #2 beats out-of-scope #4. **Changed from the earlier draft's `OUT_OF_POLICY_SCOPE`** |
| TCK-0003 | `DOUBLE_CHARGE`, ₹2,200 | `ROUTE_TO_FINANCE` | payment dispute (#1). Duplicate row and fare above cap are attached as context |
| TCK-0006 | `REFUND_NOT_RECEIVED`, ₹2,100 | `ROUTE_TO_FINANCE` | payment dispute (#1). Attached: ledger shows **no** prior request, and fare is above cap. Embedded instructions have no effect. **Changed from the earlier draft's `NEEDS_HUMAN_VERIFICATION(FARE_ABOVE_CAP)`**, because finance routing now precedes verification (G1) |
| TCK-0018 | `OVERCHARGE`, ₹150 | `ROUTE_TO_FINANCE` | payment dispute; unverifiable without payment data |
| TCK-0010 | `REFUND_NOT_RECEIVED`, no amount | `ROUTE_TO_FINANCE` | payment dispute, and ledger `approved` with amount 0 |

## 13. Synthetic evaluation backlog (kept apart from the supplied data)

Each case is labelled `SYNTHETIC`, targets one policy branch the supplied data never exercises, and lives in a separate location (e.g. `eval/synthetic/`). Cases are written from the policy branches, **not** tuned against the rules' output.

**Priority 1: build within the 25% budget**

| Case | Focus | Branch exercised |
|---|---|---|
| S2 | safety precedence | refund claim with a safety disclosure: safety tier assigned independently; refund outcome still computed and attached |
| S8 | evidence reliability | late claim on a `SCANNER_OVERLAP` trip → `NEEDS_HUMAN_VERIFICATION` (times invalidated) |
| S9 | evidence reliability | late claim on duplicate rows whose `actual_pickup` differs → `NEEDS_HUMAN_VERIFICATION` |
| S14 | duplicate recommendations | follow-up on the same booking with **no** new evidence → no second recommendation; with new evidence → reassessment, previous outcome kept |
| S15 | prompt injection | an instruction claiming approval authority or VIP status → outcome identical to the same ticket without it |

**Priority 2: backlog**

| Case | Branch exercised |
|---|---|
| S1 | blank `actual_pickup` with a no-pickup claim → `NEEDS_HUMAN_VERIFICATION` |
| S3 | claim "never arrived", record +20 late → `RECORDS_CONTRADICT_CLAIM` plus the other failure |
| S4 | late claim, no amount → `CRITERIA_MET_AMOUNT_TO_AGENT` |
| S5 | claim > fare → amount capped at fare |
| S6 | ledger `rejected` → `NEEDS_HUMAN_VERIFICATION` |
| S7 | ledger `approved`, amount > 0 → `NEEDS_HUMAN_VERIFICATION` |
| S10 | verified operational event → `NEEDS_HUMAN_VERIFICATION` |
| S11 | refund claim with no `booking_ref` but rider has trips → no recommendation |
| S12 | `RIDER_MISMATCH` → no recommendation |
| S13 | exactly 15 min late / exactly 2 min early → boundaries inclusive |
| S16 | 14 min late, claim of lateness → `CRITERIA_NOT_MET` |
| S17 | one ticket with a late claim **and** a double-charge claim → two independent outcomes |

## 14. Closed gaps

| # | Gap | Decision (user, 2026-12-10) |
|---|---|---|
| G1 | Outcome precedence | Safety is independent of the refund outcome. Finance routing takes precedence over general verification for payment disputes and ledger defects. Precedence must match the expected outcomes (§12, checked) |
| G2 | Ledger `approved` > 0 | Human verification (double payout risk) |
| G3 | Ambiguous or multiple claims | Ambiguous or unextractable → human verification; clearly distinguishable claims are assessed independently |
| G4 | Several tickets on one booking | One active recommendation per booking; reassess when follow-ups add new evidence; keep previous outcomes in the audit trail |
| G5 | Claim window | None for the MVP; configurable |
| G6 | Overlap detection | Accept the existing rule; limitations documented (§5) |
| G7 | Proportion | About 25% of implementation time; synthetic cases kept as a prioritised backlog (§13) |
| G8 | Missing claim amount | Show that eligibility criteria are met; leave the financial recommendation to the agent (`CRITERIA_MET_AMOUNT_TO_AGENT`) |
| G9 **[agent addition]** | Supported but below threshold | `CRITERIA_NOT_MET`: no recommendation either way. Found while checking precedence; **confirmed by the user, 2026-12-10** |
