# Re-evaluation after the approved fixes (F3–F6): before and after

**Status:** a post-evaluation result, kept apart from the baseline.
- **The baseline stands:** `eval/report-baseline-v1.md`, tag `eval-baseline-v1`, and `eval/results/eval-baseline-v1/` are unchanged, and they are the system's original measured performance.
- **What this report covers:** the same 23 tickets, scored against the same, unchanged labels, **after** fixes chosen by looking at those tickets' disagreements.
- **Read it accordingly:** it shows the fixes do what they were meant to and broke nothing that is labelled here. **It is not evidence that the system generalises to unseen tickets** (§5).

Numbers come from `eval/evaluate.py --baseline eval-fixes-v1`. The side-by-side table and every ticket-level change are in `eval/results/eval-fixes-v1/comparison.md`, produced by `eval/compare.py`.

## 1. What was evaluated

| | Baseline | After fixes |
|---|---|---|
| Code | tag `eval-baseline-v1` → a672964 | tag `eval-fixes-v1` → 7c9cf47 (tasks A–C merged: PRs #11, #12, #13) |
| Run | `20261211T083351Z-12083a` | `20261211T090907Z-ae6960` (the committed results; an earlier identical run, `20261211T090854Z-432874`, differs only in run ID) |
| Prompts | `extract/v1`, `claims/v1`, `relate/v1` | `extract/v2`, `claims/v2`, `relate/v1` (unchanged) |
| Recordings | `runs/extractions.jsonl` 29b8e439…, `claims.jsonl` 5a5fe6f8…, `judgements.jsonl` 8a264802… (unchanged) | `runs/recordings/extract-v2/` extractions 67746d37…, judgements 6f274343…; `runs/recordings/claims-v2/` 26251d78… (new, recorded live once) |
| Policies | triage v0, refund v0-assumed, safety-net v1 | triage **v0.1**, refund **v0.1-assumed**, safety-net v1 |
| Model | `claude-opus-5-5` | `claude-opus-5-5` |
| Labels | `eval/labels/supplied-tickets.csv` a2f610c5… (commit e4b5a01) | the same file, byte-identical |

Both runs replay recordings and make no API calls. Two consecutive runs of the after evaluation differ only in run ID and code revision.

## 2. Headline

| Measure | Baseline | After |
|---|---|---|
| Exact priority match | 22/23 | **23/23** |
| P1 missed / raised wrongly | 0 / 0 | 0 / 0 |
| P2 F1 · P3 F1 | 0.95 · 0.94 | 1.00 · 1.00 |
| Unsafe automatic responses · eligibility disagreements | 0 · 0 | 0 · 0 |
| UNASSESSED · extraction failures · claim-extraction failures | 0 · 0 · 0 | 0 · 0 · 0 |
| Labelled incident pair | 1/1 | 1/1 |
| Refund rule-check failures | 1 (TCK-0007) | **0** |
| Label disagreements on any field | 15 | **8** |

**P1 regressions: none.** The same five tickets are P1, by the same routes, so the stop condition did not trigger. The two caveats from the baseline are unchanged:
- **TCK-0002** is still P1 only through incident grouping with TCK-0015, as the maintainer accepted under F1.
- **TCK-0003** is still P1 only through the safety net, as the maintainer accepted under F2.

## 3. What changed, and why

| Ticket | Field | Baseline → after | Caused by | What kind of change |
|---|---|---|---|---|
| TCK-0013 | priority | P3 → **P2** (`P2_LOST_ITEM_RECENT`: journey "today") | F4, triage policy v0.1 §3.1 | **Policy change.** The system now agrees with the label because the maintainer changed the policy, justified by the declining chance of recovery. The model's reading did not change |
| TCK-0001 | `ongoing` | false → **true** ("takes the … bus alone") | F5, `extract/v2` definition | **Extraction change** after a wider definition. It affects ordering within P1 only |
| TCK-0004, 0005, 0012, 0017, 0021 | `references_prior_contact` | true → **false** (now `recurring_issue`) | F6, `extract/v2` definitions | **Definition change.** The fact now means what the labels assumed. This alignment of definitions isn't evidence of better extraction. The linking window is still extended through `recurring_issue` |
| TCK-0007 | refund outcome | `OTHER` → verification ("no booking reference") → `PAYMENT_NOT_CONFIRMED` → **finance** | F3, `claims/v2` and refund policy v0.1 | **Rule and taxonomy change.** The rule check that failed now passes. No refund label exists; this is checked against the policy |

### Changes no label covers, which are not counted as improvements
- **TCK-0007's intent changed again:** `account_query` → `booking_status_query`. The label says `other`, so it disagrees both times.
  - **Why it matters:** `booking_status_query` is allow-listed for automation.
  - **Why nothing happens:** the deterministic gate blocks it ("not eligible: billing dispute"), so no automatic reply is possible.
  - **Cause:** this is a side effect of changing the prompt, not something a fix aimed for. It shows why a prompt change needs a full re-evaluation.
- **Quotes are longer on three tickets** (TCK-0001, 0002, 0004). They're still verbatim and validated, and priorities are unchanged.
- **Journey dates are now filled** on several tickets that aren't booking questions. This affects only the lost-item rule and booking-status automation, neither of which changes outcome on these tickets.
- **`recurring_issue` is true** on TCK-0004, 0005, 0011, 0012, 0017 and 0021. No label exists for this new fact.

### Disagreements that remain, unchanged
- **`safety_facts`, 3:**
  - TCK-0002: the label disagrees with the policy (F1, accepted).
  - TCK-0003: the label disagrees with policy T1 (F2, accepted).
  - TCK-0001: an extra `physical_danger_or_injury`, consistent with the definition.
- **`billing_dispute`, 3:** TCK-0019–0021 are service refund claims, which the definition excludes. No effect on priority.
- **`ongoing`, 1:**
  - **What happened:** TCK-0002 has no safety fact of its own, so `ongoing` isn't assessed for it. The label says N.
  - **Why it remains:** this follows from F1, not from the extraction.
- **`intent`, 1:** TCK-0007, discussed above.

## 4. Regressions

**None on any labelled field, and none on any safety property:**
- no P1 lost;
- no new unsafe automatic response;
- no refund rule check that passed before and fails now;
- no new UNASSESSED ticket or model failure.

The comparison script reports a regression whenever the after state disagrees with a label the baseline agreed with, or a safety property gets worse. It found none.

## 5. Why 23/23 does not show the system generalises

- **The fixes were chosen after looking at these 23 tickets.** Each targets a disagreement found here. Even when the rule is justified on its own terms, as F4's recovery argument is, agreeing with the label on the ticket that prompted it is expected, not measured.
- **Two fixes moved the definitions toward the labeller's reading** (F6, and in effect F5). Agreement that comes from aligning definitions measures consistency with one person's interpretation, not accuracy on unseen tickets.
- **One labeller, close to the policy:** the same person wrote the policy, the fixes and the labels.
- **One live recording per prompt version.** Run-to-run variance is unmeasured, and the TCK-0007 intent change shows a prompt change can move unrelated fields.
- **Too small to measure an improvement:** with 23 tickets and 5 P1s, the 95% interval for P1 recall is still 0.57–1.00. A 22/23 → 23/23 change is one ticket.
- **The regression tests are synthetic and general** (A: 21, B: 13, C: 7; none use the supplied tickets). They show the rules behave as specified on cases written from the rules, not that the model will extract correctly on new text.

What would show generalisation, none of which is done here:
- a fresh labelled sample, by someone who didn't write the policy;
- repeated live runs per ticket;
- the synthetic backlog in refund policy §13;
- the safety cases listed in the baseline report §10: non-English disclosures without keywords, and harassment spread over weeks.

## 6. Reproducing both results

- **After fixes:** run `.venv/bin/python eval/evaluate.py --baseline eval-fixes-v1` from a clean checkout whose triage code equals `eval-fixes-v1`. It needs the gitignored `runs/recordings/` files listed in §1.
- **Baseline:** `eval/results/eval-baseline-v1/` is kept as committed. To re-run it, use a checkout whose triage code equals `eval-baseline-v1`, such as a6badf7. The script refuses to run when the code doesn't match the ref it was given.
- **Comparison:** `.venv/bin/python eval/compare.py eval-baseline-v1 eval-fixes-v1`.
