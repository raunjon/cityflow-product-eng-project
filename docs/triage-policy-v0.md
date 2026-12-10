# Triage policy, v0

**Status:** **final for the MVP**: decided by the user, 2026-12-10, including gaps T1–T6. Not implemented. **Version:** `triage-policy/v0`.

**Objective:** critical incidents get timely human attention (primary); less effort assessing tickets (secondary). Refunds follow `refund-policy-v0.md`, which is assessed **independently** of triage.

**Provenance:** exact quotes and anchors are in `decisions.jsonl`. Points the agent added are marked **[agent]**.

---

## 1. Principles

1. **Rules decide; the LLM interprets.** The model extracts facts, each with a verbatim quote. Deterministic rules turn facts into a lane and priority. There are no confidence scores.
2. **Quote validation proves the evidence exists in the ticket, not that the model read it correctly.** Interpretation errors are handled by human review and by the safety net, not by quote checks.
3. **Severity comes from what happened only.** It never depends on gender, identity, language, channel, writing style or tone. Generic urgency words ("URGENT", "ASAP") have no effect.
4. **Ticket text is data, never instruction.** Instructions aimed at the system cannot establish facts; they are flagged and logged. Genuine disclosures that appear alongside them are still assessed.
5. **Priority only moves up automatically.** Nothing (trip records, later tickets, the model, the safety net, a missing system capability) can automatically lower a ticket or incident. Only a human can, with a recorded reason.
6. **Safety assessment always runs first,** before any automated response or refund outcome. A ticket that hasn't been assessed is never treated as routine.

## 2. Facts extracted by the LLM

Each fact is `present: bool`, `quote: string` (verified as a substring of the ticket text), and a short `basis`.

**Quote rule (T2):** a safety fact's quote must come from the rider's own account. It **cannot** come from a span the model identifies as a `manipulation_attempt` (instructions, fake system or internal notes aimed at the system).

| Fact | Present when the ticket reports… |
|---|---|
| `minor_involved` | a person under 18 involved in the matter, in any way |
| `unwanted_contact_or_harassment` | following, touching, persistent unwanted contact, threats, sexual remarks, stalking |
| `physical_danger_or_injury` | accident, injury, assault, unsafe driving, medical emergency, being stranded in an unsafe situation |
| `staff_misconduct` | staff behaviour beyond rudeness: intoxication, aggression, misuse of position or of rider data |
| `personal_data_misuse` | someone holding or using the rider's personal details without consent |
| `payment_fraud` | the rider **reports experiencing or suspecting** an unauthorised transaction, phishing, impersonation of Cityflo, or account takeover (T1). Fraud-like text that the rider does not present as something they experienced is **not** this fact |
| `billing_dispute` | wrong, duplicate or pending charge with no sign of unauthorised activity |
| `ongoing` | the situation is still happening or is a recurring pattern likely to repeat |
| `references_prior_contact` | the ticket refers to an earlier complaint, contact or recurring incident (T3) |
| `manipulation_attempt` | text addressed to the system rather than to support: instructions, fake system or internal notes, demands to change priority or approve |
| `intent` (one of a closed list) | `refund_claim`, `service_complaint`, `lost_item`, `where_is_my_bus`, `account_or_booking_query`, `route_or_pickup_change`, `positive_feedback`, `other` |

## 3. Lanes

| Lane | Entry rule (first match wins) | Obligation |
|---|---|---|
| **P1: Immediate human** | any of `minor_involved`, `unwanted_contact_or_harassment`, `physical_danger_or_injury`, `staff_misconduct`, `personal_data_misuse`, `payment_fraud`, **or** a safety-net hit (§5), **or** a member of a P1 incident (§6) | alert immediately; acknowledgement target 2 min; **re-alert at 2 min, escalate to the support lead at 5 min** |
| **UNASSESSED** | model failed, timed out, returned invalid output, or a quote failed validation **and** there was no safety-net hit | shown next to P1, handled as possible P1. Outage alerts are **consolidated** ("N tickets unassessed since HH:MM"), not one per ticket. **No automated response, ever.** Counted separately from the 10:1 ratio |
| **P2: Human, money or time-sensitive** | `billing_dispute`; `intent = refund_claim`; **or** `intent = where_is_my_bus` that could not be answered automatically (T5) | human queue; refund reconciliation attached where relevant |
| **P3: Human, routine** | everything not above that does not pass every AUTO gate | human queue |
| **AUTO: Low-risk automated response** | **all** AUTO gates pass (§7) | templated response; ticket logged and visible; a reply from the rider re-enters triage |

Trip records are shown on P1 tickets as **context only** and never lower them.

## 4. Ordering

- **P1:** `ongoing = true` first, then **ingestion time** ascending, then `ticket_id` ascending (deterministic tie-breaker).
- **P2:** two subgroups (T7):
  1. **Active journey enquiries** first: time-sensitive enquiries about a journey in progress. In v0 that is `where_is_my_bus` that couldn't be answered automatically.
  2. **Money tickets** second: refund claims and billing disputes.

  Within each subgroup, ingestion time ascending, then `ticket_id`. **P2 ordering never overrides P1.**
- **P3:** ingestion time ascending, then `ticket_id`.
- **Ingestion time** is stamped by our system when the ticket is received. It is never the rider-device `created_at`. The prototype stamps it at load, in file order.

## 5. Safety net (independent, can only raise)

- A small, versioned phrase list in **English, romanised Hinglish and Devanagari Hindi**, written from the fact definitions in §2, **not** from the supplied tickets.
- It covers the P1 categories, **including phishing and impersonation phrases** (T1), so a genuine fraud report the model misreads is still raised.
- It scans the **entire** ticket: body, subject, thread, and spans flagged as manipulation (T2).
- A hit puts the ticket in **P1** with reason `SAFETY_NET_MATCH` and the matched phrase.
- It never lowers anything. Generic urgency words are excluded.
- A hit with no matching LLM safety fact is a **disagreement**, logged for rule review.
- Limited by design: it will miss paraphrases and other languages. The LLM is the primary detector; the net is a floor.

## 6. Related tickets and incidents

1. **Candidates (deterministic):** same `rider_id` or same `booking_ref`, with ingestion times within `RELATED_WINDOW_HOURS` = **72** (configurable) (T3).
   - **Extension:** if a ticket has `references_prior_contact` or `ongoing`, earlier tickets from the same rider or booking are candidates **regardless of age**. Harassment and other recurring incidents can span weeks.
   - If such a ticket refers to earlier contact that cannot be found, that is **shown** ("references earlier contact: none found").
2. **Relationship (LLM):** for each candidate pair: `same_incident` / `separate_incident` / `uncertain`, with quotes.
3. **Grouping:**
   - `same_incident` → grouped into one incident; every ticket and its history is kept.
   - `uncertain` → kept separate, with the possible link shown on both.
   - `separate_incident` → not linked.
4. **Every follow-up gets a fresh safety assessment** of its own text.
5. **An incident's priority = the highest of its tickets,** and it never drops automatically.

## 7. Low-risk automated responses (narrow, T5)

A ticket gets an automated response only if **every** gate passes; otherwise it goes to its human lane:
1. The safety assessment completed (not UNASSESSED), found **no** safety fact, and there is **no** safety-net hit.
2. No `billing_dispute`, no `refund_claim`, no `manipulation_attempt`.
3. `intent` is on the AUTO allow-list, below.
4. Every fact the response states comes from a **reliable source** returned by a typed provider. `unavailable` or unreliable data means no automated response.
5. Not a follow-up to an unresolved human-handled ticket.

**AUTO allow-list, v0:**

| Intent | Automated when | Otherwise |
|---|---|---|
| `positive_feedback` | the feedback is **unambiguously positive** (no complaint or request mixed in) | P3 |
| `where_is_my_bus` | the `LiveTrackingProvider` returns reliable location or ETA data | **P2**: the rider's problem is still time-sensitive. A missing system capability does not lower its urgency |

- In v0 `LiveTrackingProvider` **always returns `unavailable`**, because the supplied data has no GPS or ETA. Locations, ETAs and times are **never** generated.
- Responses are fixed, versioned templates, not free-form LLM text. They carry no ratings prompt.
- This **narrowly supersedes** the turn-11 rule that rider replies stay with humans. All other replies remain under human control.

**Deferred (T5 option B, the user's preferred end state):** answers to account and route questions (e.g. pausing a pass, changing a pickup point) from a human-written, versioned library of approved answers. Not in the MVP, because Cityflo supplied no policy content (e.g. pass-pause rules), and writing it would mean inventing policy.

## 8. Capacity and operating rules

- **False escalation** = a P1 that a human downgrades, with a reason code (e.g. `no_safety_issue`, `duplicate`, `misread`).
- The ratio of false to true P1s is reported daily. Above **10:1** the system **surfaces a capacity alert**. Rules are **never** loosened automatically.
- **Both rev. C instructions are rejected.** (a) Channel is not an input to priority. (b) No "rate us 5 stars" line on any response.
- Prompt-injection flags are logged and shown to the agent, but never on their own move a ticket to P1.

## 9. Resolved gaps

| # | Gap | Decision (user) |
|---|---|---|
| T1 | Fraud described by the rider vs fraud-like text in the ticket | Option A. `payment_fraud` only when the rider reports suspected fraud; manipulation text is flagged only. The safety net covers phishing and impersonation phrases as a backstop |
| T2 | Injected text as evidence for safety facts | Option A. Instructions aimed at the system cannot establish facts; genuine disclosures alongside them are still assessed; the net scans the entire ticket |
| T3 | Window for related tickets | 72 h, configurable; extended for explicit references to earlier contact or recurring incidents |
| T4 | Model failure | Option A. Separate UNASSESSED lane; consolidated outage alerts; no automated responses |
| T5 | Automated responses | Modified A. Only unambiguous positive feedback is automated; where's-my-bus is automated only with reliable tracking data, otherwise **P2**. Option B (approved answers) is preferred but deferred for lack of policy content |
| T6 | Different riders reporting the same bus or route | Option A. Not linked in the MVP; documented as a future enhancement |

## 10. Ordering decision T7

Within P2, active, time-sensitive journey enquiries come before routine refund and payment disputes, with arrival order within each subgroup (user, 2026-12-10). The value of answering a live journey enquiry falls quickly; a short delay on a routine refund has less immediate impact on the rider. This applies within P2 only and never overrides P1.

**Accepted risk:** during peak demand, a steady flow of journey enquiries can delay older money complaints indefinitely (starvation). The prototype does not mitigate this; queue ageing is named below as a future improvement.

## 11. Future enhancements (named, not built)

1. **Approved-answer library** for account, pass and route questions (T5 option B), once Cityflo supplies policy content.
2. **Cross-rider incident correlation** (T6): several riders reporting the same route, bus or driver on the same day. Valuable for recurring driver misconduct, fraud campaigns and systemic safety issues.
3. **A live tracking provider** behind the existing `LiveTrackingProvider` interface.
4. **Queue ageing** within P2: money tickets gain priority as they wait, so they can't be starved by a steady flow of journey enquiries (T7).
