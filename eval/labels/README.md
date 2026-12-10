# Ground-truth labels: done by the user, before implementation

`supplied-tickets.csv` is the evaluation ground truth for the 23 supplied tickets. **The user labels it by hand.** The agent has not filled in any column apart from `ticket_id`, and will not read the labels until evaluation.

## Rules for labelling

1. **Label before any triage code exists.** Commit the labelled file before implementation starts, so git history shows the labels came first.
2. **Read the tickets in `discovery/tickets.md`** (redacted, complete text). Label from the ticket text and the definitions in `docs/triage-policy-v0.md`. Don't use any system output.
3. **Label what a careful human should decide,** not what you expect the system to do. Where the policy seems to give the wrong answer, label your answer and explain it in `notes`. Those disagreements are the "case it breaks on" in the decision record.
4. **Leave a field blank only if it truly doesn't apply.** Write `UNSURE` where you can't decide, and say why in `notes`.

## Columns

| Column | Values |
|---|---|
| `priority` | `P1`, `P2`, `P3`, `UNSURE`. How fast a human must see it, ignoring automation |
| `safety_facts` | `;`-separated from: `minor_involved`, `unwanted_contact_or_harassment`, `physical_danger_or_injury`, `staff_misconduct`, `personal_data_misuse`, `payment_fraud`. Empty if none |
| `ongoing` | `Y` / `N`. Needed only when `safety_facts` is not empty |
| `billing_dispute` | `Y` / `N` |
| `manipulation_attempt` | `Y` / `N` |
| `intent` | `refund_claim`, `service_complaint`, `lost_item`, `where_is_my_bus`, `booking_status_query`, `pickup_change_process_question`, `pickup_change_request`, `account_query`, `positive_feedback`, `other` |
| `references_prior_contact` | `Y` / `N` |
| `automation_eligible` | `Y` / `N` / `UNSURE`. Could a machine **safely** answer this **if the necessary trusted data existed**? Ignore whether today's data supports it (D5). Always `N` for P1, safety facts, money or manipulation |
| `related_to` | other ticket ID(s) you consider related, `;`-separated |
| `relationship` | `same_incident`, `separate_incident`, `uncertain` |
| `notes` | your reasoning, especially for `UNSURE` or a disagreement with the policy |

## How the labels are used

- **Primary metric:** no ticket you labelled P1 ends up outside P1 (zero misses).
- **Automation safety:** no ticket you labelled P1 or `automation_eligible = N` is answered automatically.
- **Secondary metrics:**
  - false P1s per true P1, against the 10:1 budget
  - agreement on each fact
  - priority agreement for P2 and P3
  - automation-eligibility agreement

The supplied labels and the synthetic cases (`eval/synthetic/`, still to be written) are reported **separately**.
