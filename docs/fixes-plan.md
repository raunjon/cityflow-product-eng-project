# Post-evaluation fixes (F3–F6): tasks A–D

Approved by the maintainer after the baseline evaluation (`eval/report-baseline-v1.md`, tag `eval-baseline-v1`). F1 and F2 were declined: the policy and safety net stay as they are. The decisions and their exact wording are in `decisions.jsonl` (turns 44–45).

## Rules for this work
- **The baseline is preserved byte for byte:** the recordings (`runs/extractions.jsonl`, `claims.jsonl`, `judgements.jsonl`), the labels, the tag and `eval/results/eval-baseline-v1/`.
- **A prompt change means a new version and new recordings.** They go under `runs/recordings/<prompt-version>/`.
- **Tests:** synthetic regression tests (positive, negative and ambiguous); never the supplied tickets.
- **Matching the 23 labels is not an acceptance criterion.**
- **A P1 regression in the re-evaluation stops the work** for the maintainer's decision.
- **Time box:** 2–3 focused hours. Reassess with the maintainer if the work grows substantially. Financial routing and safety extraction come first.

## Tasks

| Task | Branch | Scope | Status | PR |
|---|---|---|---|---|
| A | `fix/a-recordings-lost-item` | versioned recordings; lost-item urgency (F4); triage policy v0.1 | merged (177aaa2) | [#11](https://github.com/raunjon/cityflow-product-eng-project/pull/11) |
| B | `fix/b-extract-v2` | `extract/v2`: `ongoing` (F5), `recurring_issue` split from prior contact (F6), `journey_date_reference` (backward compatible) | merged (369da47) | [#12](https://github.com/raunjon/cityflow-product-eng-project/pull/12) |
| C | `fix/c-payment-not-confirmed` | `claims/v2`: `PAYMENT_NOT_CONFIRMED`, explicit finance routing (F3); refund policy v0.1 | merged (8b55d67) | [#13](https://github.com/raunjon/cityflow-product-eng-project/pull/13) |
| D | `eval/fixes-v1` | re-evaluation on tag `eval-fixes-v1`; before/after comparison | merged (71553e8) | [#14](https://github.com/raunjon/cityflow-product-eng-project/pull/14) |

### F4: lost-item urgency (triage policy v0.1, §3)
- `intent = lost_item` is **P2** when the journey is recent, unknown or inconsistent, and **P3** only when it is known to be older than the window.
  - **Recent:** the journey date is the same day or up to `lost_item_recent_days` (default 1) before the day the rider sent the ticket, in IST.
  - **Missing or ambiguous date:** P2. Losing a recovery opportunity costs more than an extra human look.
  - **Future date:** P2, with the flag `JOURNEY_DATE_INCONSISTENT`, because it may be a reporting or extraction error.
- **Safety still wins.** A lost-item ticket with a safety fact or safety-net hit is P1. The rule never lowers a priority that another rule set.
