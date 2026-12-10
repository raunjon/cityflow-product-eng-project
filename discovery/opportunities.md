# Problem definition: candidate users and opportunities

**Status:** options for the user to decide between. **No product has been selected.** No implementation or stack choices are made here.

**Inputs:** `bundle/BRIEF.md`, `discovery/observations.md` (cited as O#/N#).

**Sizing caveat.** The 23-ticket sample is *seeded with edge cases*, so its proportions do not reflect the real queue (for example, 3 of 23 safety-type reports versus the brief's "a small number"). Volumes below use the brief's 1,800 tickets/day. Shares are explicitly assumed, not measured.

---

## 1. Candidate primary users

| # | User | Their job | Pain the brief or data evidences |
|---|---|---|---|
| U1 | **Frontline support agent** | Works tickets one by one, approves refunds, replies | Copy-paste replies; hand-checking refunds against records, getting it wrong or being gamed (brief) |
| U2 | **Support lead** (queue owner) | Decides what gets human attention and in what order; owns the routing SLA | Serious tickets found late; finite review budget; "what earns attention *is* the product" (brief) |
| U3 | **Finance ops** (refund reviewer) | Approves and disburses refunds; owns leakage | "We eat the cost" (brief); ledger anomalies (N3); outlier fares on the biggest claims (N4) |
| U4 | **Ops manager / leadership** | Morning view of the queue's makeup and where it "lies" | Wants composition plus data-integrity signals (brief; N1–N3) |
| U5 | **Trust & safety / incident responder** | Acts on safety, harassment, minor and fraud cases | Calm reports (O2), follow-up disclosures (O5), no trip linkage (O8) |
| U6 | **Downstream team or agent** | Consumes a typed triage or reconciliation service | The brief's "platform seam" requirement |

**Challenges on users**
- **U5 may not exist as a role.** The brief names only agent, lead, ops manager or a downstream team. Choosing U5 assumes a team Cityflo may not have. Safety work is more likely owned by **U2** today.
- **U6 is a consumer of the design, not a person with a problem.** It is weak as "the one user", but whatever user you pick, the seam should serve U6.
- **U3 and U1 overlap on refunds.** The difference is who decides. U1 decides per ticket at speed. U3 audits in aggregate and owns the money. The choice changes what "done" means: faster decisions versus less leakage.

---

## 2. Underlying problems worth solving

| # | Problem | Evidence |
|---|---|---|
| P-A | **Serious tickets are indistinguishable from routine ones** by tone, channel, metadata or even trip evidence | O2, O5, O8, N7; TCK-0001 contradicted by records (O10) |
| P-B | **Refund decisions are made on claims that are unchecked, or checked against unreliable records** | O10 table; N1–N4; injection aimed at auto-approval (O3) |
| P-C | **Untrusted text can steer the system** (injection, urgency theatre) | O3, O2 |
| P-D | **Repetitive answers consume agent time** | brief; O14 |
| P-E | **Nobody sees what the queue is made of, or where the data is wrong** | brief; N1–N3, O11 |
| P-F | **Same-incident tickets fragment context; a later message changes severity** | O5, O7, O13 |

P-C and P-F are **cross-cutting**: whatever opportunity you choose has to handle them. They are poor candidates to be the product on their own.

---

## 3. Opportunities

- **OP1. Safety-first intake and routing (U2).** Assess every ticket for severity, regardless of tone, channel or metadata. Put P1 candidates in front of a human with the reason shown, and re-assess when a follow-up arrives. The LLM does semantic severity detection: calm phrasing, Hinglish, implied risk. *Grading hook:* the brief scores the exchange rate (false escalations per miss) explicitly.
- **OP2. Refund claim reconciliation and drafted ruling (U1 or U3).** For each refund claim:
  1. Extract what is claimed: no-show, late, early departure, double charge, overcrowding, and so on.
  2. Compare it deterministically against the trip row(s).
  3. Flag evidence-quality problems: duplicates, scanner anomalies, ledger mismatches.
  4. Draft a ruling (approve, reject or needs-info) with the evidence attached, for a human to sign off.

  The LLM extracts the claim and drafts the text. The comparison itself should arguably not be done by the LLM. *Grading hook:* "whether your rulings survive being checked against `trips.csv`".
- **OP3. Combined: triage every ticket, go deep only on the refund lane (U2 or U1).** OP1's screen in front of OP2's reconciliation. This is the classic "smallest end-to-end" shape, at the risk of doing two things half-well.
- **OP4. Queue integrity monitor: "where is it lying" (U4 or U3).** Ledger versus queue mismatches, scanner collisions, duplicate rows, impossible timestamps, outlier fares. Mostly deterministic, so the LLM's role is thin (summarising). On its own it may not meet "AI mandatory, put it where it earns its keep".
- **OP5. Reply drafting for routine and informational tickets (U1).** Drafts for where-is-my-bus, pass questions and pickup changes. The biggest share of volume by the brief's description, but the data offers nothing to ground drafts in (no live location or account data, O15). It also touches the rev. C "5 stars" note.
- **OP6. Leadership morning digest (U4).** Queue composition and anomalies. Depends on OP1's or OP4's outputs, so it is a view, not a standalone product.

---

## 4. Evaluation

Ratings: **H** = strong, **M** = moderate, **L** = weak, on each criterion as named. For *Financial risk*, H means the opportunity **reduces** a large financial risk. Each rating carries its reason.

| Criterion | OP1 Safety triage | OP2 Refund reconciliation | OP3 Triage + refund lane | OP4 Integrity monitor | OP5 Reply drafting | OP6 Digest |
|---|---|---|---|---|---|---|
| **Business impact** | H. A late-found incident is the brief's headline failure, with reputational and regulatory exposure | M–H. Leakage plus agent time on the most frequent ticket type (refunds are listed first among routine tickets) | H. Covers both headline failures | M. Real but indirect; nothing changes until someone acts on it | M. Volume relief, but no grounding data | L–M. Visibility only |
| **Rider safety and trust** | **H**. Directly the point | M. Fair rulings protect trust, but a refund lane alone can swallow a safety disclosure (TCK-0015 sits on a booking) | **H**. If the screen comes first | L | L. Risk of a tone-deaf auto-reply to a serious ticket | L |
| **Human workload reduction** | M. *Concentrates* rather than reduces effort, and the over-escalation the SLA demands adds load. Gains come from ordering, not removal | **H**. If an agent can approve a drafted ruling in seconds | H | L–M | H in theory, M here | L |
| **Financial risk** | L–M. Payment-fraud detection is in the SLA's scope, but there is little fraud evidence | **H**. 7 claims total Rs.5,020; the two outlier-fare claims (TCK-0003, TCK-0006) are Rs.4,300 of it (86%), and one carries the injection | H | M–H. Ledger anomalies are leakage indicators (N3) | L. A wrong promise in a draft could create liability | L |
| **Data available and its limits** | M. Text only; 10 of 23 tickets have no trip link, which is fine since safety shouldn't need it. Tiny labelled sample, so recall is unmeasurable here | M–H. Exact booking links on all 7 claims. But no refund policy, no payment data, and the records themselves are unreliable (N1–N3) | M | **H** for detection, but no ground truth on which anomalies are real | **L**. No location, account or pass data | M |
| **Scalability (to 300k rides/day)** | H. Per-ticket, stateless apart from follow-up grouping | H. Per-claim and deterministic at its core | H | H | H | H |
| **Platform reusability** | H. A "severity and route" contract other channels or agents can call | **H**. A "verify a claim against trip records" tool is reusable by any agent or team | H | M. Report-shaped | M | L |
| **Feasibility in 8–12h** | H. Narrow, but the decision record (exchange rate, rules) is the hard part | M–H. The comparison logic is small; the policy calls take the time | **M**. The biggest scope risk; two lanes to defend in the record | H. But a thin LLM role | M | H, as an add-on |

### What the matrix does not settle (your calls)
1. **Whether trip evidence may ever lower a safety assessment.** TCK-0001: the records say on time and scanned; the parent says the child was left behind. OP1 and OP3 both hinge on this.
2. **Whether a refund lane can stand without a safety screen in front of it.** BK-40057 shows a safety disclosure arriving on a booked, refund-shaped ticket. If OP2 is chosen alone, the risk is that the refund lane rules on a ticket that should have gone to safety.
3. **The review budget.** The brief never gives a number, and the exchange rate in OP1 and OP3 is meaningless without one.
4. **Policy gaps in OP2:** what lateness or overcrowding earns a refund, and what happens when the records themselves are suspect (D-19, the duplicate row). These are product decisions, not data facts.
5. **Who the "one user" is,** which decides whether success means speed (U1), leakage (U3) or no misses (U2).

---

## 5. Challenges to assumptions so far

- **"The LLM should do the triage."** For safety recall, an LLM can be argued out of escalating by calm or adversarial text, which is exactly O2 and O3. A model-only screen is one option. A deterministic over-inclusive screen *plus* the model is another. The record must defend whichever is chosen.
- **"Reduce workload" and "never miss safety" pull against each other.** The SLA's 10:1 over-escalation tolerance *adds* human load. Any opportunity that claims both needs a number for each.
- **"Ground truth" is a misnomer here.** N1–N3 show the operational records are themselves part of "where the queue is lying". An OP2 that treats `trips.csv` as infallible would wrongly deny TCK-0012 if D-19's scan data is faulty, and would also deny the claim in TCK-0001 if that were a refund.
- **Graders rerun on unseen data.** Opportunities whose value depends on recognising *these* 23 tickets (e.g. specific phrasings) will not survive the debrief. Rules must be predicates over fields and evidence.
- **Not choosing is also a choice.** OP3 feels safest because it covers everything, but the brief warns against breadth: "a small, sharp, well-reasoned slice beats a sprawling half-built platform". OP3 is defensible only if its triage half is deliberately thin.
