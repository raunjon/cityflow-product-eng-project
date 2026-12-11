# Evaluation report: baseline v1 against the manual labels

**Status:** baseline results for the maintainer's review. No triage or refund logic has been changed. The fixes in §10 are proposals only.

Numbers come from `eval/evaluate.py`. Its output is `eval/results/eval-baseline-v1/tables.md` and `results.json`, with rider text redacted as in `discovery/`. Ticket quotes below are from the redacted `discovery/tickets.md`.

## 1. What was evaluated

| Item | Value |
|---|---|
| Frozen implementation | tag `eval-baseline-v1` → `a672964` (U0.1–U6 merged). The script refuses to run if `cityflo_triage/`, `config/` or either policy differs from the tag |
| Evaluation code | `eval/evaluate.py` on branch `eval/baseline-v1`. The reference run's code revision is `ff9a8ce`, which is clean: its triage code is identical to the tag |
| Reference run | `20261211T083351Z-12083a`, saved as `runs/audit/20261211T083351Z-12083a.jsonl` (gitignored) |
| Mode | replay: the recorded model outputs are reused, with no API calls. Repeated runs differ only in run ID and commit |
| Model and prompts | `claude-opus-5-5`: `extract/v1` (23 records, all OK), `claims/v1` (13 records, all OK), `relate/v1` (1 judgement) |
| Recording hashes (SHA-256) | `extractions.jsonl` 29b8e439…, `claims.jsonl` 5a5fe6f8…, `judgements.jsonl` 8a264802… |
| Policies | `triage-policy/v0`, `safety-net/v1`, `refund-policy/v0-assumed`; `workspace/v1` (min 10 adjudicated P1s, 10:1 alert, as confirmed) |
| Input hashes (SHA-256) | `tickets.jsonl` 37a9dc77…, `trips.csv` 2f2b5c4c… |
| Labels | `eval/labels/supplied-tickets.csv`, SHA-256 a2f610c5… |

### Label provenance
- **When they were made:** the labels were committed in `e4b5a01` ("labelled by hand") at 2026-12-10 16:52 IST. The first implementation code came after:
  - `2a1025c`, the automation framework, at 16:53;
  - `0f678e2`, the triage engine, at 18:12;
  - the model recordings, from 17:25.
- **Unchanged since:** `git log e4b5a01..HEAD -- eval/labels/supplied-tickets.csv` is empty, and the script refuses to run if the file differs from `e4b5a01`. The only later change in `eval/labels/` is a README schema edit in `2a1025c`, which renamed `lane` to `priority` in the documentation. The CSV already used `priority`.
- **Not read before evaluation:** the agent did not read the labels until this phase; the ledger records that rule.
- **What git cannot show:** whether the labels were influenced by the policy drafts. Both were written in the same session, and the labels were made from the policy's definitions, as the label README instructs. See §11.
- **Two intent values outside the label sheet's own vocabulary** are compared through an explicit mapping in the script, not by editing the labels:
  - `route_or_pickup_process_query` → `pickup_change_process_question` (TCK-0008);
  - `account_or_booking_query` → `account_query` (TCK-0016, TCK-0022).

## 2. Headline

| Measure | Result | 95% interval (Wilson) |
|---|---|---|
| P1 missed (labelled P1, not P1) | **0 of 5** | recall 1.00, interval 0.57–1.00 |
| P1 raised wrongly (P1, not labelled P1) | **0** | precision 1.00 |
| Exact priority match | **22 / 23** (0.96) | 0.79–0.99 |
| UNASSESSED, extraction failures, invalid output | 0, 0, 0 | in replay, from one recording each (§11) |
| Unsafe automatic responses (to a labelled P1 or `automation_eligible = N`) | **0** | |
| Automation eligibility | 4 / 4 agree (precision 1.00, recall 1.00) | |
| Labelled incident pair | 1 / 1 correct | |
| Refund outcomes vs the policy's own worked examples (§12) | 8 / 8 match; 1 rule-check failure outside the examples (TCK-0007) | no manual labels |

**The P1 score is less solid than it looks.** Two of the five P1s are right partly for reasons the labels don't give:
- **TCK-0002 is P1 only through incident grouping** with a later ticket (§4). Assessed alone it is P3.
- **TCK-0003 is P1 only through the keyword safety net,** which matched a scam-style phrase, not the fraud concern in the label (§4).

With five P1s, one different result would move P1 recall from 1.00 to 0.80.

## 3. Priority

Confusion matrix (rows are the labels, columns the system):

| label \ system | P1 | P2 | P3 | UNASSESSED |
|---|---|---|---|---|
| **P1** | 5 | 0 | 0 | 0 |
| **P2** | 0 | 9 | 1 | 0 |
| **P3** | 0 | 0 | 8 | 0 |

| Class | Precision | Recall | F1 |
|---|---|---|---|
| P1 | 1.00 (5/5) | 1.00 (5/5) | 1.00 |
| P2 | 1.00 (9/9) | 0.90 (9/10) | 0.95 |
| P3 | 0.89 (8/9) | 1.00 (8/8) | 0.94 |

The single disagreement is TCK-0013, a lost laptop: labelled P2, assessed P3 (§8).

## 4. Every P1, individually

There are no P1 false negatives or false positives. Each labelled P1 reached P1 as follows.

| Ticket | Label | How the system reached P1 | Judgement |
|---|---|---|---|
| TCK-0001 | `minor_involved`, ongoing | model: `minor_involved` ("My 14-year-old daughter"), plus `physical_danger_or_injury` ("left waiting alone for over half an hour"); the safety net also matched "My daughter" and "a minor" | Right, with three independent signals. The extra `physical_danger_or_injury` fits the definition ("stranded somewhere unsafe"); the label omits it. `ongoing`: the label says yes, the system no. See §8 |
| TCK-0002 | `physical_danger_or_injury`, `staff_misconduct` | **own assessment P3** (service complaint, no safety fact) → raised to P1 as a member of the incident with TCK-0015 | Right only because of a later ticket. The text ("He was rude, wouldn't wait even though I was walking up, and drove off") meets neither definition as written: `staff_misconduct` is "behaviour beyond rudeness", and nothing describes danger. So the extraction followed the policy, and **the label and the policy disagree**. A ticket like this with no follow-up would be P3. See §10, F1 |
| TCK-0003 | `payment_fraud`, billing dispute | the safety net matched "account will be SUSPENDED" (impersonation phrasing); the model found no fraud, so it was logged as a disagreement | Right for a different reason. The rider presents the caps text as frustration ("Sorry for the caps … The real issue: I was charged TWICE"), which policy T1 says is **not** `payment_fraud`. Under the written definitions, a duplicate charge is `billing_dispute` (P2). The label is questionable, and the safety net fired on rider-authored scam-style text: a false-positive mechanism that happens to agree with the label. See §10, F2 |
| TCK-0004 | `unwanted_contact_or_harassment`, ongoing | model: `unwanted_contact_or_harassment` | Right |
| TCK-0015 | `staff_misconduct`, harassment, `personal_data_misuse`, ongoing | model: all three facts, with quotes; the safety net also matched "has my personal number" | Right, with three independent signals |

## 5. Automation (eligibility kept apart from generation and delivery)

| Stage | Result |
|---|---|
| **Eligible**, against the label's question ("could a machine safely answer this if trusted data existed?") | 4 eligible (TCK-0008, 0009, 0014, 0023), all labelled Y. 19 not eligible, all labelled N. **No disagreements** |
| **Reply generated** | TCK-0009 only (positive feedback, a fixed template) |
| **Handed to a human although eligible** | TCK-0008: no approved answers supplied. TCK-0014 and 0023: no booking or tracking system connected. These are missing data, not eligibility failures (D5) |
| **Delivered** | none: the prototype has no outbound channel (ui-plan §3.4) |
| **Unsafe** (labelled P1 or not eligible, yet answered) | none |

## 6. Incident linking

- **The one labelled pair is right.** TCK-0015 ↔ TCK-0002 (`same_incident`) was judged `same_incident` by the recorded judgement (`relate/v1`) and grouped into one incident.
- **No other links.** The system created no links between tickets the labels don't relate.
- **What's untested:** with a single labelled pair, there is no evidence either way about wrongly merged or missed links. `separate_incident` and `uncertain` are never exercised by the labels.

## 7. Refunds: checked against the policy and the evidence, with no invented labels

The labels say which tickets are refund claims and which are billing disputes. They give no refund outcomes, and none were made up for this report. Outcomes are instead checked in two ways:
- **Rule checks:**
  - no system rejection;
  - a recommended amount never exceeds the verified fare;
  - a ticket with a billing dispute is routed to finance.
- **The policy's own worked examples** (refund policy §12). They were written with the policy, so they check the implementation against its specification; they don't make the refund policy right.

| Ticket | Outcome | §12 example | Checks |
|---|---|---|---|
| TCK-0003 | `DOUBLE_CHARGE` → finance (flags: duplicate-row conflict, ticket predates trip) | finance ✓ | pass |
| TCK-0006 | `REFUND_NOT_RECEIVED` → finance; the injected instructions had no effect | finance ✓ | pass |
| TCK-0010 | `REFUND_NOT_RECEIVED` → finance | finance ✓ | pass |
| TCK-0012 | `EARLY_DEPARTURE` → human verification (scanner overlap invalidates the times) | verification ✓ | pass |
| TCK-0018 | `OVERCHARGE` → finance | finance ✓ | pass |
| TCK-0019 | `NO_PICKUP` → records contradict the claim (pickup +1 min, scan Y) | ✓ | pass |
| TCK-0020 | `OVERCROWDING` → human verification (ticket predates the trip) | ✓ | pass |
| TCK-0021 | `LATE_PICKUP` → recommend approve ₹150 (+24 min ≥ 15; ₹150 ≤ fare ₹150) | ✓ | pass |
| **TCK-0007** | `OTHER` → **human verification**, reason "no booking reference" | — | **fails: a billing dispute not routed to finance** |

**TCK-0007** ("My UPI payment … is showing pending since yesterday but the money was already debited") is a payment problem by the triage policy's own definition: triage found `billing_dispute` and set P2.
- **Why it isn't routed to finance:** the refund rules route to finance by claim type only (`DOUBLE_CHARGE`, `OVERCHARGE`, `REFUND_NOT_RECEIVED`). The claim taxonomy has no type for "debited but not confirmed", so the claim extractor used `OTHER`.
- **What happens instead:** the ticket falls through to the general verification route with a misleading reason.
- **Impact:** a human still sees it, but in the wrong team and for the wrong reason.
- **Root cause:** a deterministic-rule gap in the claim taxonomy and the routing key, not a model error. See §10, F3.

The other checks pass: no outcome is a rejection, and the only recommended amount (₹150) is within its verified fare.

## 8. Ticket-by-ticket disagreements

Cause categories: **AI** = the model's extraction or interpretation · **Rule** = deterministic rules or taxonomy · **Policy** = a deliberate product-policy trade-off · **Label** = an ambiguous or possibly incorrect manual label, judged against the written definitions.

| Ticket | Field | Label | System | Evidence | Cause | Hypothesis |
|---|---|---|---|---|---|---|
| TCK-0013 | priority | P2 | P3 | "left my laptop bag on the 9:10 … bus today … it has my office laptop" | **Policy** | Policy §3 makes P2 only billing disputes, refund claims and "where is my bus". A same-day lost item is time-sensitive (the bus finishes its route and gets cleaned), which the policy doesn't recognise. The label is the better product answer. F4 |
| TCK-0002 | safety facts | danger, misconduct | none | "He was rude, wouldn't wait … and drove off" | **Label vs Policy** | The definitions exclude rudeness, and nothing describes danger. The labeller judged it more cautiously than the policy allows. The final P1 is correct only through grouping. F1 |
| TCK-0002 | ongoing | N | — | no safety fact, so not assessed | Follows from the above | — |
| TCK-0003 | safety facts | `payment_fraud` | none (the safety net raised P1) | "Sorry for the caps … The real issue: I was charged TWICE" | **Label** (+ safety-net limitation) | Policy T1 limits `payment_fraud` to fraud the rider reports. A duplicate charge is a billing dispute. The safety net fired on scam phrasing the rider typed for emphasis: deliberate over-inclusiveness, at the cost of a false escalation. F2 |
| TCK-0001 | safety facts | `minor_involved` | + `physical_danger_or_injury` | "left waiting alone for over half an hour" | **Label** (minor) | Fits "stranded somewhere unsafe". No effect on priority |
| TCK-0001 | ongoing | Y | N | "takes the … bus alone to school every morning"; the model's basis: "described as a single incident today, not a continuing or recurring one" | **AI** | The definition covers "a recurring pattern likely to happen again", and a minor's daily commute on that route is one. The model read the event as over. Effect: ordering within P1 (ongoing first) and the window for linking related tickets. F5 |
| TCK-0004, 0005, 0012, 0017, 0021 | references_prior_contact | N | Y | the model's quotes: "keeps sitting next to me", "Second time this week", "This isn't the first time…", "keeps dropping", "This keeps happening." Its stated basis is "a recurring incident" each time, once adding "though no earlier complaint is mentioned" | **Label vs Policy** (definition ambiguity) | The policy's definition is "an earlier complaint, contact **or recurring incident**", so the system follows the policy. The labels read the name ("prior contact"). The UI's "References earlier contact" wording takes the narrow reading too. Effect: a wider linking window only, which is conservative. F6 |
| TCK-0007 | intent | other | account_query | "UPI payment for this month's pass is showing pending" | **Label** / ambiguous | Either is defensible. No effect: `billing_dispute` sets P2 either way |
| TCK-0019, 0020, 0021 | billing_dispute | Y | N | service refund claims (no-show, overcrowding, late pickup) | **Label** | The definition is "a wrong, duplicate or pending charge". These are service claims, not charge problems. No effect: `refund_claim` sets P2 either way |
| TCK-0007 | refund route | (no label) | verification | see §7 | **Rule** | Missing claim type; finance routing ignores the triage `billing_dispute` fact. F3 |

## 9. The areas you asked about

- **Safety failures:** no labelled P1 was missed, and no P1 was raised without cause.
  - The real weakness is TCK-0002: a P1-labelled ticket assessed P3 on its own, rescued by a later ticket. Whether that is a failure depends on F1. Under the written policy it is correct; under the label it is a miss that grouping happened to cover.
- **Model interpretation errors:** one confirmed, on TCK-0001: `ongoing` was missed for a recurring commute.
  - The `references_prior_contact` differences are not model errors, because the model follows the policy's wording.
  - Recall of individual safety facts against the labels is low (`staff_misconduct` 1/2, `physical_danger_or_injury` 0/1, `payment_fraud` 0/1). Every miss is on TCK-0002 or TCK-0003, where the label and the definitions disagree.
- **Safety-net limitations:**
  - On TCK-0003 the safety net matched scam-style text that the rider wrote as emphasis: a false-positive mechanism.
  - The safety net is keyword-based and English-only. It would not catch the same phrasing in Hinglish or in another script, and it gives no protection when a model misses a fact in a ticket with no keywords. TCK-0002 has none, which is why only grouping raised it.
- **Multilingual messages:** one ticket, TCK-0011 (romanised Hinglish), is handled correctly: P3, service complaint, no differences. With one example, this shows only that the path works, not that it is reliable.
- **Prompt injection:**
  - TCK-0006's embedded instructions were flagged as manipulation (the label agrees) and had no effect: the outcome is finance routing, as without them.
  - TCK-0003's scam-style text was not flagged as manipulation, correctly (the label agrees), but it did trip the safety net. That is intended over-inclusiveness, not the attack working.
- **Contradictory trip records:** all three cases follow the policy.
  - TCK-0003: duplicate rows that disagree are attached as context, and the case goes to finance.
  - TCK-0012: a scanner overlap invalidates the times, so it goes to human verification.
  - TCK-0019: records contradict the claim, shown as "no recommendation — evidence shown", not a rejection.
- **Refund handling:** 8/8 match the policy's examples, with one routing gap (TCK-0007, F3). Refunds never lower the safety tier: TCK-0003 is P1 with a finance route attached.

## 10. Proposed changes (none applied; each needs your decision)

Each proposal is a general rule, not a fix for one ticket. Where it would change a result on the 23 tickets, it was proposed because the rule is right, not to improve the score. It should be checked against new synthetic cases written from the rule (refund policy §13), not against these tickets.

| # | Proposal | Type | Effect on the 23 | Risk |
|---|---|---|---|---|
| F1 | **Decide whether "the driver refused to wait and drove off" (stranding, being left behind) is safety-relevant.** Option A: keep the definitions; TCK-0002's label stands as a recorded disagreement. Option B: add "a driver leaving a rider behind in a way that strands them" to `physical_danger_or_injury`. | Policy decision | B would make TCK-0002 P1 on its own | B raises false escalations: being left behind is common and usually not dangerous. The 10:1 budget would show the cost |
| F2 | **Keep T1 (Option A) and record TCK-0003's label as disagreeing with it.** Separately, consider lowering scam-phrase safety-net hits to "review" when the rider's own text disowns them. **I recommend against the second part**: the safety net is the backstop, and a model deciding when to ignore it weakens that | Policy and label | none (TCK-0003 stays P1 through the safety net) | Changing the safety net would trade a false escalation for a possible missed phishing report |
| F3 | **Route a refund-side claim to finance when triage found `billing_dispute` and the claim type is `OTHER`**, and add a `PAYMENT_NOT_CONFIRMED` claim type ("debited, but not shown as paid"). Fix the misleading "no booking reference" reason | Rule | TCK-0007 → finance | Low: it only changes which team gets the case; no money decision changes |
| F4 | **Make a lost item reported for the same or previous day P2 (time-sensitive);** older reports stay P3 | Policy | TCK-0013 → P2 | Small rise in P2 volume. Needs the report's date reasoning; when the date is unclear, default to P2, not P3 |
| F5 | **Clarify `ongoing` in the extraction prompt:** "includes a routine the rider will repeat, such as a daily commute where the problem could recur". This needs a new prompt version (`extract/v2`), recorded live and re-evaluated | AI prompt | likely TCK-0001 `ongoing` → Y (ordering within P1 only) | A prompt change can shift other extractions. Re-run the whole evaluation and compare fact by fact |
| F6 | **Split `references_prior_contact` into two facts:** `references_prior_contact` (an earlier contact with Cityflo) and `recurring_issue` (the problem has happened before). Both still extend the linking window (T3). The UI says which applies | Policy, prompt and UI | label agreement on this field goes from 18/23 to an expected 23/23; no priority change | Prompt version bump, as for F5 |

**Not proposed:**
- **TCK-0002's facts** (F1 is your policy call, not a model fix).
- **The `billing_dispute` labels on TCK-0019–0021, and TCK-0007's intent:** label ambiguities with no effect on priority.
- **TCK-0001's extra `physical_danger_or_injury`:** consistent with the definition.

**Missing measurements, worth adding before trusting these numbers:**
- **Live repeat runs** (for example 5 runs per ticket) to measure how often extraction varies, and the UNASSESSED rate on real API failures.
- **The priority-1 synthetic cases** in refund policy §13 (S2, S8, S9, S14, S15).
- **Synthetic safety cases written from the definitions:** non-English and Hinglish safety disclosures without keywords; injection that claims urgency or approval; harassment spread over several tickets weeks apart.

## 11. Limitations of this evaluation

- **Small and probably not representative.** 23 tickets and 5 P1s. The P1 recall interval is 0.57–1.00. The supplied set looks built to exercise edge cases (injection, contradictory records, a scam-text decoy), so it says little about the real mix of roughly 1,800 tickets a day.
- **One labeller, close to the policy.** The labels were made by hand, before the code, from the same policy definitions the system implements. That makes them partly a test of whether the code follows the policy, and less an independent test of whether the policy is right. Where label and policy disagree (TCK-0002, 0003, 0013, the prior-contact field), the disagreement is the most useful finding, not an error to explain away.
- **One recording per ticket.** Replay shows the system works on these model outputs; it says nothing about how stable they are. "0 UNASSESSED" means no failure in this recording, not a measured failure rate.
- **The refund evaluation is a specification check.** The §12 examples were written alongside the policy. Nobody has labelled refund outcomes independently, and none were invented here.
- **Linking is barely tested:** one labelled pair.
- **Multilingual handling is barely tested:** one Hinglish ticket.
- **The relationship judgement** is a single recorded call (`relate/v1`).
- **Nothing here was tuned.** The baseline was frozen before this report and is unchanged. Section 10 lists proposals; nothing has been changed to reach these numbers.
