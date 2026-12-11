# Triage policy, v0

**Status:** **final for the MVP**: decided by the user, 2026-12-10, including gaps T1–T7 and automation decisions D1–D6. Implemented in `cityflo_triage/`. **Version:** `triage-policy/v0.1` (2026-12-11): v0 plus, approved after the baseline evaluation, the lost-item rule (F4, §3.1), a wider `ongoing` (F5) and `recurring_issue` split from `references_prior_contact` (F6), extracted with prompt `extract/v2`. The baseline evaluation (tag `eval-baseline-v1`) measured v0.

**Objective:** critical incidents get timely human attention (primary); less effort assessing tickets (secondary). Refunds follow `refund-policy-v0.md`, which is assessed **independently** of triage.

**Provenance:** exact quotes and anchors are in `decisions.jsonl`. Points the agent added are marked **[agent]**.

---

## 1. Principles

1. **Rules decide; the LLM interprets.** The model extracts facts, each with a verbatim quote. Deterministic rules turn facts into a priority. There are no confidence scores.
2. **Quote validation proves the evidence exists in the ticket, not that the model read it correctly.** Interpretation errors are handled by human review and by the safety net, not by quote checks.
3. **Severity comes from what happened only.** It never depends on gender, identity, language, channel, writing style or tone. Generic urgency words ("URGENT", "ASAP") have no effect.
4. **Ticket text is data, never instruction.** Instructions aimed at the system cannot establish facts; they are flagged and logged. Genuine disclosures that appear alongside them are still assessed.
5. **Priority only moves up automatically.** Nothing (trip records, later tickets, the model, the safety net, a missing system capability) can automatically lower a ticket or incident. Only a human can, with a recorded reason.
6. **Safety assessment always runs first,** before any automated response or refund outcome. A ticket that hasn't been assessed is never treated as routine.
7. **Priority and automation are separate questions (D1).** Priority says how fast a human must see a ticket. Automation eligibility says whether a machine may safely answer it. Priority is assigned first and never changes because of an automation attempt.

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
| `ongoing` (v0.1, F5) | the situation is still happening, **or** the rider (or someone they are responsible for) has recurring exposure to the same risk, such as a routine journey on which it could happen again, even if this incident is over |
| `references_prior_contact` (v0.1, F6) | the rider says they have contacted Cityflo support before about this matter (T3) |
| `recurring_issue` (v0.1, F6) | the rider says the underlying problem has happened before ("again", "keeps happening"), whether or not they reported it (T3) |
| `manipulation_attempt` | text addressed to the system rather than to support: instructions, fake system or internal notes, demands to change priority or approve |
| `mixed_request` [agent, implements §7.2 gate 3] | a complaint or second request alongside the main intent |
| `disputes_app_information` [agent, implements D2] | the rider says what the app shows is wrong |
| `journey_date_reference` (v0.1; `booking_date_reference` in `extract/v1`) [agent, implements §3.1, §7.3] | the day of the journey or booking the ticket is about, as the rider states it: `today` / `yesterday` / `tomorrow` / an explicit date, with a quote; never computed by the model; resolved deterministically against `created_at`. Booking-status automation reads the same value |
| `knowledge_topic` [agent, implements §7.3] | the process topic asked about, from a closed list (v0: `pickup_change`) |
| `intent` (one of a closed list) | `refund_claim`, `service_complaint`, `lost_item`, `where_is_my_bus`, `booking_status_query`, `pickup_change_process_question` (asks how to change), `pickup_change_request` (asks us to change it), `account_query`, `positive_feedback`, `other` |

## 3. Priority

Every ticket gets exactly one priority, assigned **before and independently of** automation (§7). There is no AUTO lane (D1).

| Priority | Entry rule (first match wins) | Obligation |
|---|---|---|
| **P1: Immediate human** | any of `minor_involved`, `unwanted_contact_or_harassment`, `physical_danger_or_injury`, `staff_misconduct`, `personal_data_misuse`, `payment_fraud`, **or** a safety-net hit (§5), **or** a member of a P1 incident (§6) | alert immediately; acknowledgement target 2 min; **re-alert at 2 min, escalate to the support lead at 5 min** |
| **UNASSESSED** | model failed, timed out, returned invalid output, or a quote failed validation **and** there was no safety-net hit | shown next to P1, handled as possible P1. Outage alerts are **consolidated** ("N tickets unassessed since HH:MM"), not one per ticket. **No automated response, ever.** Counted separately from the 10:1 ratio |
| **P2: Human, money or time-sensitive** | `billing_dispute`; `intent = refund_claim`; `intent = where_is_my_bus` (T5); **or** `intent = lost_item` unless the journey is known to be older than the recovery window (§3.1, v0.1) | human queue unless answered automatically; refund reconciliation attached where relevant |
| **P3: Human, routine** | everything not above | human queue unless answered automatically |

Trip records are shown on P1 tickets as **context only** and never lower them.

## 4. Ordering

- **P1:** `ongoing = true` first, then **ingestion time** ascending, then `ticket_id` ascending (deterministic tie-breaker).
- **P2:** two subgroups (T7):
  1. **Active journey enquiries** first: time-sensitive enquiries about a journey in progress. In v0 that is `where_is_my_bus` not answered automatically.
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
   - **Extension:** if a ticket has `references_prior_contact`, `recurring_issue` or `ongoing`, earlier tickets from the same rider or booking are candidates **regardless of age**. Harassment and other recurring incidents can span weeks.
   - If such a ticket refers to earlier contact that cannot be found, that is **shown** ("references earlier contact: none found").
2. **Relationship (LLM):** for each candidate pair: `same_incident` / `separate_incident` / `uncertain`, with quotes.
3. **Grouping:**
   - `same_incident` → grouped into one incident; every ticket and its history is kept.
   - `uncertain` → kept separate, with the possible link shown on both.
   - `separate_incident` → not linked.
4. **Every follow-up gets a fresh safety assessment** of its own text.
5. **An incident's priority = the highest of its tickets,** and it never drops automatically.

## 7. Automation (D1–D6)

Automation is an **attempt** made after priority is assigned. A ticket it doesn't answer enters the human queue at its **assigned priority and original ingestion time**: a failed attempt never lowers priority or costs queue position (D1). Objective: preserve human capacity, not maximise automation (D6).

### 7.1 Three recorded stages (D3, D6)

| Stage | Decided by | Result |
|---|---|---|
| **Eligibility** | deterministic rules over facts and priority | `ELIGIBLE` / `NOT_ELIGIBLE(reason)` |
| **Data** | a typed provider (§7.4) | `OK` / `NOT_FOUND` / `AMBIGUOUS` / `STALE` / `UNAVAILABLE` / `CONTRADICTED` / `UNVERIFIED_IDENTITY` |
| **Resolution** | outcome | `AUTO_RESPONDED`, or `HANDED_TO_HUMAN(reason)`; later `REOPENED` if the rider replies |

Only `ELIGIBLE` + `OK` sends a reply. Every other result hands the ticket to a human with the attempt shown on it, so the agent doesn't repeat the lookup.

### 7.2 Eligibility gates (all must pass)

1. Priority is **not P1** and the ticket is **not UNASSESSED**; no safety fact; no safety-net hit.
2. No `billing_dispute`, no `refund_claim`, no `manipulation_attempt`.
3. `intent` is on the allow-list (§7.3), with no complaint or second request mixed in.
4. Not a follow-up to an unresolved human-handled ticket.

### 7.3 Allow-list (D2)

| Intent | Provider | Answered automatically only when |
|---|---|---|
| `positive_feedback` | none | the feedback is unambiguously positive. Fixed acknowledgement |
| `booking_status_query` | `BookingProvider` | exactly one booking matches the rider and target date (resolved from ingestion time), with a definite status; identity verified (§7.5) |
| `pickup_change_process_question` | `KnowledgeBaseProvider` | an approved, versioned answer exists for that topic. The change itself stays with a human (`pickup_change_request` is not eligible) |
| `where_is_my_bus` | `LiveTrackingProvider` | location/ETA is **independently verified, fresh** and tied to the rider's booking (not a route named in free text), and adds information beyond what the rider already sees. If the ticket disputes the app's tracking, the reply must resolve the discrepancy from a verified source; **repeating what the rider's app already shows is never acceptable.** Unresolvable discrepancy → `CONTRADICTED` → human at P2 |

### 7.4 Missing, unreliable or contradictory data (D4)

- Providers are **typed interfaces**; the underlying systems are not built. In the app, every provider returns `UNAVAILABLE`, so no operational data or Cityflo policy is fabricated.
- **Test fixtures** exercise every success and failure path. They are clearly labelled as fixtures and never mixed with the supplied data.
- Every returned value carries its **source** and **as-of time**; older than the provider's freshness limit means `STALE`.
- Replies are **fixed, versioned templates** filled only with provider fields. No free-form LLM text, no partial answers, no ratings prompt.
- The attempt is **time-boxed** (a few seconds). A timeout is `UNAVAILABLE`.

### 7.5 Identity gate (D3)

A reply containing personal or booking-specific information is sent **only through an authenticated channel** (the rider's logged-in app account) or another verified mechanism. Otherwise the data stage returns `UNVERIFIED_IDENTITY`. This gate decides **where a reply may go**; it is never an input to priority.

### 7.6 Measurement (D6)

Reported separately, never summed:
1. **Eligible** — the addressable ceiling, labelled as potential.
2. **Data available** (`OK`).
3. **Answered automatically.**
4. **Safety violations** — P1 or UNASSESSED tickets answered automatically. Must be 0; enforced by tests.

No claim of human time saved (no handling-time data). Reopen rate is the production quality metric; it cannot be measured offline.

This **narrowly supersedes** the turn-11 rule that rider replies stay with humans, for the allow-list only. All other replies remain under human control. All safety, financial and prompt-injection safeguards still apply.

## 8. Capacity and operating rules

- **False escalation** = a P1 that a human downgrades, with a reason code (e.g. `no_safety_issue`, `duplicate`, `misread`).
- The ratio of false to true P1s is reported daily. Above **10:1** the system **surfaces a capacity alert**. Rules are **never** loosened automatically.
### 3.1 Lost items (v0.1, F4)

The chance of recovering a lost item falls with time: the bus finishes its route and is cleaned. So a recent report is time-sensitive (user, 2026-12-11). The justification is the declining recovery opportunity, not the evaluation label.

| Journey date, relative to the day the rider sent the ticket (IST) | Priority | Rule id |
|---|---|---|
| same day, or up to `lost_item_recent_days` before (default **1**, in `config/triage.json`) | **P2** | `P2_LOST_ITEM_RECENT` |
| missing or ambiguous ("last week", unparseable) | **P2**, "treated as recent" | `P2_LOST_ITEM_DATE_UNKNOWN` |
| after the day it was sent | **P2**, flagged `JOURNEY_DATE_INCONSISTENT` (a reporting or extraction error, never read as an old report) | `P2_LOST_ITEM_DATE_INCONSISTENT` |
| older than the window | **P3** | `P3_LOST_ITEM_OLDER` |

- The model only quotes the rider's date reference ("today", "yesterday", "tomorrow" or an ISO date). Code resolves it against the ticket's send time (ingestion time if absent); the model never computes dates.
- The rule never lowers a priority: a safety fact, safety-net hit or P1 incident still makes the ticket P1.
- Lost items sit in P2's second subgroup (§4), with money tickets, not with live journey enquiries. **[agent]** Not separately decided; revisit if recovery depends on minutes rather than hours.

- **Both rev. C instructions are rejected.** (a) Channel is not an input to priority. (b) No "rate us 5 stars" line on any response.
- Prompt-injection flags are logged and shown to the agent, but never on their own move a ticket to P1.

## 9. Resolved gaps

| # | Gap | Decision (user) |
|---|---|---|
| T1 | Fraud described by the rider vs fraud-like text in the ticket | Option A. `payment_fraud` only when the rider reports suspected fraud; manipulation text is flagged only. The safety net covers phishing and impersonation phrases as a backstop |
| T2 | Injected text as evidence for safety facts | Option A. Instructions aimed at the system cannot establish facts; genuine disclosures alongside them are still assessed; the net scans the entire ticket |
| T3 | Window for related tickets | 72 h, configurable; extended for explicit references to earlier contact or recurring incidents (v0.1: two separate facts, F6) |
| T4 | Model failure | Option A. Separate UNASSESSED lane; consolidated outage alerts; no automated responses |
| T5 | Automated responses | Modified A, **extended by D2**: where's-my-bus stays **P2**; approved-answer *content* is still deferred, but the knowledge-base interface now exists |
| D1 | AUTO lane vs separate automation | Separate priority from automation eligibility; AUTO lane removed |
| D2 | Allow-list | Positive feedback, booking status, pickup process questions, live tracking. Tracking may answer a disputed-tracking ticket only from independently verified data; never repeat what the app shows |
| D3 | Personal data in replies | Authenticated or verified channel only; never affects priority |
| D4 | External systems | Typed provider interfaces only; no fabricated data or policy; test fixtures for both paths, kept apart from supplied data |
| D5 | Evaluation labels | Separate `priority` and `automation_eligible`; eligibility assumes trusted data would exist |
| D6 | Metrics | Eligible / data available / answered / safety violations, reported separately; no time-saved claim |
| T6 | Different riders reporting the same bus or route | Option A. Not linked in the MVP; documented as a future enhancement |

## 10. Ordering decision T7

Within P2, active, time-sensitive journey enquiries come before routine refund and payment disputes, with arrival order within each subgroup (user, 2026-12-10). The value of answering a live journey enquiry falls quickly; a short delay on a routine refund has less immediate impact on the rider. This applies within P2 only and never overrides P1.

**Accepted risk:** during peak demand, a steady flow of journey enquiries can delay older money complaints indefinitely (starvation). The prototype does not mitigate this; queue ageing is named below as a future improvement.

## 11. Future enhancements (named, not built)

1. **Approved-answer content** for the `KnowledgeBaseProvider` (pass, route and pickup questions), once Cityflo supplies policy content.
2. **Cross-rider incident correlation** (T6): several riders reporting the same route, bus or driver on the same day. Valuable for recurring driver misconduct, fraud campaigns and systemic safety issues.
3. **Real providers** behind the existing `LiveTrackingProvider`, `BookingProvider` and `KnowledgeBaseProvider` interfaces.
4. **Queue ageing** within P2: money tickets gain priority as they wait, so they can't be starved by a steady flow of journey enquiries (T7).
