# Cityflo support triage: decision record

A working prototype for Cityflo's support queue. A language model reads each ticket and extracts the facts it reports, each backed by a verbatim quote. Deterministic, versioned rules then decide the ticket's priority, refund recommendation and whether it may receive an automatic reply. Support agents work the queue in a web UI, and every model output and human action is written to a tamper-evident audit log.

This page is my decision record. It covers what I decided, what each decision costs and who pays for it, and what would make me change it. How to run the prototype comes after it ([Running it](#running-it)).

**Conventions used throughout:**
- **Quotes:** text in curly quotation marks is my own words, copied verbatim from [`decisions.jsonl`](decisions.jsonl). Each quote cites the ledger line it comes from (for example, `#9`), and that line gives the transcript turn.
- **Credit:** where the agent proposed something and I adopted it, the ledger's `origin` field says so, and so does this page.
- **Ticket references:** ticket IDs refer to the supplied dataset. I paraphrase rider text instead of quoting it, because it contains personal data.

---

## 1. The user and the problem

**The user:** the frontline support agent who handles the bulk of the roughly 1,800 tickets a day that arrive in one undifferentiated queue.

**The problem:** among the refunds, bus-tracking questions and routine complaints, a few tickets report a safety incident, harassment, something involving a minor, or fraud. Today those wait in the same pile and are found late. The agent needs those tickets in front of them first, and needs the money and time-sensitive tickets ordered next. They also need the evidence for a refund decision shown on the ticket, so they don't have to look it up by hand.

> “Decision: The one user is the support agent responsible for the bulk of incoming tickets, and needs to priorities them based on safety, financial decisions and general compaints..” (#4)

> “The primary objective is to ensure that critical incidents receive timely human attention.” (#14)

**What I deliberately left out:**
- **The support lead and finance:** they appear only where the agent hands work to them. The support lead receives escalations and sees the lead view; finance receives the tickets routed to it.
- **Morning reporting for leadership:** this prototype does not try to tell leadership what the queue is made of.

## 2. Why safety comes first, and the exchange rate

**Rule.** A ticket that reports a safety incident, harassment, a minor, staff misconduct, misuse of personal data or payment fraud goes to **P1**: it raises an immediate alert and goes in front of a human, however calmly it is written. I accept up to **10 false escalations for every genuine incident that is caught**.

> “I am willing to accept ten false escalations to prevent one genuine critical incident from being missed, as the consequences of missing a safety incident outweigh the additional operational cost of investigating routine complaints.” (#9)

**Why safety outranks speed and money:**
- **Who bears the harm:** a missed refund costs a rider money and Cityflo some goodwill, and both can be put right later. A missed harassment or safety report leaves a rider exposed, possibly on the same bus the next morning, and nothing done afterwards undoes that.
- **What depends on it:** Cityflo sells a premium daily commute. Riders return every day only if they trust the service.

I have no data on churn, repeat usage or the commercial effect of missed incidents. I make no claim about them: the argument is about who bears the harm, not a measured return.

**Why 10:1:** my first figure was 5:1 (#8). The agent pointed out that the support lead's note already tolerates ten unnecessary escalations, and that 5:1 could conflict with the goal of missing none. I revised it to 10:1 (#9).

**Where it breaks.** In the supplied data, TCK-0003 became P1 because a keyword matched scam-style wording that the rider typed for emphasis. The rider's real problem was a duplicate charge (§4).

**Cost, and who pays.** The agent pays: each false escalation is an interruption that takes the agent away from other work immediately. Riders in the P2 and P3 queues pay too, because they wait while it is handled. I have no production rate for genuine incidents, so I can only size this with an illustrative assumption. If 0.5% of 1,800 tickets were genuine incidents, that would be 9 a day, and 10:1 would permit up to 90 false P1s a day. That number is an assumption, not a measurement.

**How the exchange rate is enforced:**
- **How it's measured:** the ratio counts only outcomes a human has confirmed, not model predictions or evaluation labels (#80):
  > “Calculate the 10:1 false-escalation metric using human-confirmed outcomes, not model predictions or ground-truth evaluation labels.” (#80)
- **What happens when it's exceeded:** the system raises a capacity alert to the lead. It never weakens a safety rule on its own (#41):
  > “If false escalations exceed our 10:1 trade-off, surface the capacity issue without automatically weakening safety rules.” (#41)
- **The minimum sample:** the ratio is shown as "unavailable" until there are at least 10 human-confirmed P1 outcomes. That threshold is provisional, not statistically validated (#125).

**What would change my mind.** I would change the rule if human-confirmed outcomes held the false-escalation ratio above 10:1 for weeks, and the capacity alert showed that P1s were waiting for an agent. I would then narrow the specific rule or phrase producing the false escalations, which the audit log names for each ticket. I would not raise the threshold for everything.

## 3. The prioritisation rule: the model extracts, the rules decide

**Rule.**

1. **Extraction (the model):** the model receives the ticket as delimited, untrusted data. It returns a closed JSON schema of facts: six safety facts, intent, `billing_dispute`, `ongoing`, `references_prior_contact`, `recurring_issue` and the journey date. Each fact it marks true must come with a verbatim quote.
2. **Quote validation (code):** code checks that each quote appears in the ticket and does not fall inside text flagged as an attempt to manipulate the system. A fact that fails the check is not used.
3. **Priority (pure functions):** the first rule that matches wins.

| Priority | Entry rule | What happens |
|---|---|---|
| **P1** | any safety fact; **or** a safety-net match; **or** membership of a P1 incident | immediate alert; re-alert at 2 minutes; escalated to the lead at 5 minutes |
| **UNASSESSED** | the model failed, timed out or returned invalid output, and the safety net found nothing | shown beside P1 and handled as a possible P1; outages produce one consolidated alert |
| **P2** | billing dispute, refund claim, where's-my-bus, or a lost item that isn't known to be outside the recovery window | human queue: active journey enquiries first, then money tickets |
| **P3** | everything else | human queue |

> “I want tickets to be categorised into explicitly defined priority tiers based on business rules rather than arbitrary AI-generated confidence scores.” (#11)

> “Quote validation establishes that the evidence exists in the ticket, not that the model's interpretation is necessarily correct.” (#44)

**Why the decision belongs to rules:**
- **A model confidence score hides the routing decision:** nobody can re-run it on next week's queue and get the same answer, or say which threshold moved.
- **Rules are auditable:** a stranger with the same facts gets the same priority. When I disagree with an outcome, I can point to the rule that produced it.
- **The model still does real work:** it reads messy, multilingual, threaded rider text and finds the facts in it. Only the model can do that part.

**Severity comes from what happened, not from who reported it or how.** I rejected both of the "rev. C" defaults in the brief (#42): marking every WhatsApp ticket low priority, and appending a "rate us 5 stars" line to replies.

> “The severity of a complaint should be determined by the nature and circumstances of the reported incident, irrespective of the complainant's gender, identity, language or communication channel.” (#12)

**The independent safety net.** A short, versioned phrase list in English, romanised Hinglish and Devanagari Hindi. I wrote it from the fact definitions, not from the supplied tickets.
- **What it scans:** the whole ticket, including text flagged as manipulation.
- **What it can do:** it can raise a ticket to P1 but never lower one, and generic urgency words ("urgent", "ASAP") don't trigger it.
- **Its limits:** it is a floor under the model, not a detector. It will miss paraphrases and other languages.

> “Include a limited, independent multilingual safety net that can raise but never lower priority. Generic urgency words alone should not trigger P1.” (#43)

> “Do not allow the model to override a safety-net escalation.” (#129)

**Ongoing incidents.** `ongoing` changes the order within P1: ongoing incidents come first, then oldest first.
- **What counts as ongoing:** since policy v0.1 it includes recurring exposure, such as a rider who must take the same bus again tomorrow, not only danger at the moment of reporting.

> “Clarify that ongoing includes recurring exposure to risk, even when the specific incident is not happening at the time of reporting.” (#132)

**Follow-ups and incidents.**
- **Candidates (code):** deterministic rules find related tickets: the same rider or the same booking within 72 hours.
- **Extended window:** the window is unlimited when a ticket mentions earlier contact with support, describes a recurring problem or describes ongoing exposure (F6, #133).
- **Relationship (model):** the model judges each candidate pair as the same incident, a separate one, or uncertain. An uncertain pair stays separate, with the possible link shown on both tickets.
- **Priority:** an incident's priority is the highest of its tickets and never drops automatically. Every follow-up gets its own fresh safety assessment.

> “Every follow-up must trigger a fresh safety assessment. An existing incident's priority must never be automatically downgraded.” (#38)

**UNASSESSED is its own state.** When the model fails, the ticket is never treated as routine and never receives an automatic reply.

> “A model failure should not result in an assumption that a ticket is routine.” (#50)

**Where it breaks:** see §4. In short, the rule is only as good as the fact definitions. A ticket whose words fall outside every definition and every phrase is P3 unless something else rescues it.

**Cost, and who pays.**
- **Agents:** they pay for every over-inclusive rule, such as the one making any ticket that mentions a minor P1. I accepted that cost explicitly:
  > “Anything involving a minor should be P1, following the brief's explicit requirement. I accept the additional review cost.” (#33)
- **Riders:** they pay for every definition that is too narrow. TCK-0002 is the example (§4).
- **During a model outage:** UNASSESSED tickets compete with P1 for the same attention.

**What would change my mind.**
- **Under-escalation:** a P1 that a human found only later in P2 or P3, with its words outside every definition. I would widen that definition, not lower the threshold.
- **Model reliability:** repeated live runs showing the model's extraction varies on the same ticket. I would then make the safety net stronger and more independent.

## 4. Where the rule breaks: TCK-0002, TCK-0003 and TCK-0015

The baseline evaluation matched the label on 22 of 23 tickets and on all five P1s. **Two of those five P1s are right for reasons the labels don't give.** A correct label match is not evidence that the reasoning behind it is correct.

**TCK-0002 is P1 only because a later ticket arrived.**
- **The ticket:** a rider on WhatsApp says the driver was rude, didn't wait while they walked up, and drove off.
- **On its own:** under my definitions that is a service complaint. Rudeness isn't `staff_misconduct`, and nothing describes danger, so the ticket alone is **P3**.
- **What raised it:** eleven minutes later the same rider, about the same booking, sent **TCK-0015**. The model linked the two as the same incident, so TCK-0002 became P1 as a member of a P1 incident.
- **The label:** P1, with danger and misconduct.
- **My decision:** I kept the definitions (F1). Being left behind is not automatically a safety incident. Whether it is one depends on circumstances the ticket either reports or doesn't, such as a stranded rider at night or a minor.

> “F1 — Retain the existing policy.
> A driver leaving a passenger behind does not automatically constitute a safety incident.” (#128)

- **The cost:** if TCK-0015 had never been sent, or had come after 72 hours with no mention of the earlier ticket, TCK-0002 would have sat in P3. The rider pays that cost, and if the circumstances were in fact dangerous, so does Cityflo's reputation.
- **What would change my mind:** human-confirmed outcomes showing that "left behind" complaints turn out to be safety incidents at a material rate. Then I would add stranding to `physical_danger_or_injury`, as option B of F1 proposed.

**TCK-0003 is P1 only because of the safety net.**
- **The ticket:** an email whose subject is "URGENT", opening with capitalised phishing-style wording about account suspension. The rider then apologises for the capitals and says they were charged twice.
- **The model's reading:** a billing dispute and no fraud. That is consistent with policy T1, under which `payment_fraud` means fraud the rider reports, not text that sounds like a scam.
- **The safety net's reading:** it matched the impersonation phrase and raised the ticket to P1.
- **Is the P1 right?** The label is P1 because of `payment_fraud`, so the priority matches, but for a different reason. On the money side, the ticket is routed to finance as a double charge, which is right.
- **My decision:** I kept the safety net exactly as it is (F2). The agent recommended against letting the model's reading suppress a net match, and I agreed: a net the model can switch off is no longer independent of the model (#129).
- **The cost:** one immediate P1 interruption for an agent, spent on a billing dispute. It counts against the 10:1 ratio once a human resolves it as a false escalation.
- **What would change my mind:** human-confirmed outcomes showing that this particular phrase family produces most of the false escalations. I would then narrow those phrases by policy change, not let the model override them.

**TCK-0015 is the case the design is for.**
- **The ticket:** the follow-up carried the serious detail: misconduct, harassment and misuse of the rider's personal number, with ongoing exposure.
- **How it was caught:** by three independent signals. The model extracted three safety facts with quotes, and the safety net also matched.
- **Why the axes are separate:** the ticket concerns a specific booking, so a refund-first pipeline could have treated it as a booking or service matter and buried the disclosure. That is why priority and refunds are independent (#27).
- **The weak point:** TCK-0002's safety depends on TCK-0015 arriving.

**The general point:** the policy and the labels were written by the same person, from the same definitions, before the code. A match therefore partly shows that the code follows the policy, not that the policy is right. The disagreements are where the information is.

## 5. Refund decisions

**Rule.**
- **Evidence first:** every refund claim is checked against the trip records under an explicit, versioned policy before anything is recommended.
- **The policy is assumed:** Cityflo supplied no refund policy, so `config/refund_policy.json` (`refund-policy/v0.1-assumed`) is mine, labelled as assumed, and can be replaced without code changes.
- **The system never recommends rejecting a claim.** When the records contradict the claim, the outcome is `RECORDS_CONTRADICT_CLAIM`, shown with the evidence, and a human decides.

> “Option B Configurable policy, Since Cityflo has not provided an actual refund policy, our prototype policy should be clearly labelled as assumed and should be replaceable without changing the core application logic.” (#15)

> “I do not want the system to recommend rejecting refund claims in this version.” (#16)

**The seven possible outcomes:** recommend approval, criteria met (amount left to the agent), criteria not met, records contradict the claim, outside the policy, needs human verification, and route to finance. **Approving, denying or paying a refund is always a human action.**

> “Final refund approvals, safety investigations, customer responses and ticket closures should remain under human control.” (#13)

**How the trip evidence is treated:**
- **Rider ID alone proves nothing:** a matching rider ID is never taken as evidence that a trip relates to the complaint (#3).
  > “Do not assume a rider ID match means the trip relates to the complaint.” (#3)
- **Reliability is judged per field, not per row:** a scanner-overlap flag invalidates the boarding scan and the pickup and drop-off times, but not the fare (#21).
  > “Scanner-overlap flags should invalidate boarding scans and actual pickup/dropoff timestamps, but not unrelated fields unless independently flagged.” (#21)
- **A blank pickup time is not proof the bus never came:** it sends the claim to a human (#20).
- **A ticket created before its trip** invalidates a claim about something that went wrong on that trip, but not a payment dispute (#22).

**My thresholds:**
- **Late pickup:** 15 minutes. The agent's default was 20; I chose 15 because punctuality is part of what a premium commute sells (#17).
- **Early departure:** 2 minutes (#18).
- **Single-fare cap:** ₹500, as a temporary safeguard while there is no fare-type field, not as a business rule (#19).

**Who handles payments:** finance takes precedence for payment disputes and identifiable defects in the refund records (#28). After the baseline, I made the routing conditions explicit (F3). Finance gets a ticket by claim type (double charge, overcharge, refund not received, or debited but not confirmed) or by a defect in the refund records, never merely because triage saw a billing dispute.

> “Do not indiscriminately route every billing dispute to finance. Define the routing conditions explicitly.” (#130)

**Where it breaks.**
- **TCK-0007** (a UPI payment debited but showing as pending): in the baseline, the claim taxonomy had no type for this case. The ticket therefore went to general verification with a misleading "no booking reference" reason, so a human saw it in the wrong team. F3 added `PAYMENT_NOT_CONFIRMED`, and the ticket now goes to finance.
- **TCK-0012** (an early departure): the trip row carries a scanner-overlap flag, so the pickup times can't be trusted and the claim goes to human verification. If the bus really did leave early, the rider waits longer for a refund they are owed, and an agent has to check by hand what the records can't prove.

**Cost, and who pays:**
- **Agents** pay for the conservatism: no claim is rejected automatically, and many claims go to verification.
- **The money at stake:** in the supplied data the claims total ₹5,020, and the two claims with outlier fares (TCK-0003 and TCK-0006, one of which carries an injection attempt) are ₹4,300 of it. That is the leakage that verifying against records and capping fares protects against.

**What would change my mind:**
- **A real policy:** Cityflo's actual refund policy replaces mine, which needs a config change, not a code change.
- **Measured accuracy:** human decisions showing that `RECORDS_CONTRADICT_CLAIM` is almost always right would justify recommending rejection in that case. Until then, the system does not.

## 6. Automation boundaries

**Rule.**
- **Priority comes first:** priority is assigned before automation, and independently of it. Automation is not a priority lane, so a failed automation attempt never costs a ticket its priority or its place in the queue (D1).
- **The allow-list:** only four kinds of request may receive an automatic reply: positive feedback, booking status, questions about the pickup process, and live bus tracking.
- **The gates:** the ticket must not be P1 or UNASSESSED, must have no billing dispute, and its data must be available, fresh and consistent. A reply containing booking or personal details also needs a verified channel.
- **The content:** replies are fixed templates filled only with fields from trusted data providers. Ticket text and model text never reach a reply.

> “Separate priority from automation eligibility and remove AUTO as a priority lane.” (#58)

> “My objective is to reduce unnecessary human intervention while ensuring that unsuccessful automation attempts do not compromise ticket priority or queue position.” (#59)

> “Responses containing personal or booking-specific information must only be sent through an authenticated channel or another appropriately verified mechanism.” (#62)

**Data providers.** Each provider sits behind a typed interface.
- **In this prototype:** every provider reports "unavailable", because Cityflo supplied no GPS, booking or knowledge-base data, and I would not invent it (#46). The successful paths are demonstrated only by test fixtures, which are labelled as fixtures.
- **What the app actually does:** in the supplied data, only TCK-0009 (positive feedback, which needs no data) receives an automatic reply. That reply is **recorded, not delivered**: no reply is sent to a rider.

> “The objective is to preserve human support capacity, not maximise automation at the expense of customer experience.” (#65)

**Where it breaks.** TCK-0007's intent changed from `account_query` to `booking_status_query` when the extraction prompt changed. That intent is on the allow-list. Only the deterministic billing-dispute gate stopped an automatic reply to a rider whose money was missing. A prompt change can move a ticket into automation scope without anyone deciding it should, which is why every prompt change needs a full re-evaluation.

**Cost, and who pays.**
- **Most tickets go to a human:** the support team keeps paying for nearly every ticket until real providers exist.
- **Where's-my-bus stays P2** without reliable tracking data. The rider waits for a human rather than getting a fabricated answer:
  > “The absence of system capabilities should not reduce the urgency of the rider's problem.” (#51)

**What would change my mind.** I would extend automation if trusted providers were connected and measured over a period. It would need few unsafe replies and few disputes after a reply. A good start would be the approved-answer library I prefer to fixed templates (#52), once Cityflo supplies the policy content for it.

## 7. Human control and auditability

**What an agent can do:**
- **Claim and release:** claim a ticket so that only one agent owns it, and release it.
- **Acknowledge a P1:** this stops the alert timers. The timers are persisted, so a restart doesn't reset them (#81).
- **Change priority:** lowering a priority requires a reason code: `no_safety_issue`, `duplicate`, `misread`, `resolved_elsewhere` or `other`. Trip records never lower a safety incident automatically (#36).
- **Resolve a P1:** the agent must record whether it was `safety_confirmed` or a `false_escalation`. Together with downgrades coded `no_safety_issue` or `misread`, these are the human-confirmed outcomes the 10:1 ratio is built on.
- **Decide on a refund:** approve, deny, partial, refer to finance, or ask for more information. Denial is a human decision the system never recommends.
- **Add notes.**

The lead view shows escalated P1s, downgrades with their reasons, and the false-escalation ratio.

> “Trip records must never automatically downgrade a safety incident. Only a human can downgrade it, with a recorded reason.” (#36)

**Audit.**
- **One record per ticket per run.** It holds the exact model input, the raw model output, the validated facts and why any were dropped, safety-net matches, the rule that set the priority, the relationship judgements, the automation stages and the refund evidence and outcome.
- **One record per run.** It holds the code revision, model, prompt and policy versions, and hashes of the input files.
- **Human actions** are appended to the same chain, each with the name of the agent who took it.
- **Reconstructing a decision:** `scripts/explain.py TCK-…` rebuilds a ticket's decision from the log alone, and `--verify` checks the chain.

> “Describe the audit log as tamper-evident, not tamper-proof.” (#79)

**Where it breaks:**
- **Unauthenticated actors:** the actor is a self-declared name (§8), so the log shows what was done under a name, not who did it.
- **Rewriting is possible:** someone with write access could rewrite the whole file and recompute every hash. Preventing that would need external anchoring.
- **Not transactional:** compound actions are not transactional. Raising a resolved ticket to P1 writes three events, and a crash between them leaves the ticket reopened at its old priority.

**What would change my mind:** use by more than one team, or any external audit. Either would require authentication and external anchoring before the log could be used as evidence.

## 8. Architecture and what I deliberately left out

**What I built:**
- **Server:** Python 3.13, FastAPI with server-rendered Jinja templates, and a JSON API with the same contracts.
- **Model:** Claude (`claude-opus-5-5`) for fact extraction, claim extraction and relationship judgements, and nothing else.
- **State:** an append-only, hash-chained JSONL log. Every write is flushed to disk, and a crash that leaves an incomplete final record is recovered explicitly, with the damaged bytes kept.
- **One server process for several agents:** an in-process lock means two agents can't claim the same ticket. A second process writing to the same log is refused.
- **Typed interfaces:** contracts are typed `Protocol`s, so another team can plug in a real data provider, a different model client or a new policy file without changing the core.

> “I've decided to retain file-based persistence and not implement authentication or introduce SQLite for this assignment.” (#95)

> “Our objective is to demonstrate a multi-agent support workflow, not build production-grade infrastructure.” (#96)

> “Retain name-based agent identification for the prototype.” (#98)

**What I left out, and why:**

| Omitted | Why | What it costs | Proposal |
|---|---|---|---|
| Authentication, roles | out of scope for showing the workflow; the agent recommended lightweight authentication and I declined it (#95) | anyone who reaches the server can act under any name | [`docs/future-improvements.md`](docs/future-improvements.md) §1–2 |
| SQLite or another database | two input files and an append-only log are enough at prototype scale | the state is rebuilt by replaying the log at startup, and there is one server process | §3–4 |
| Real integrations (GPS, bookings, a knowledge base, delivering replies) | none were supplied, and I would not fabricate them | automation is almost entirely unavailable (§6) | typed interfaces are ready |
| Cross-rider incident correlation | the MVP links tickets only by the same rider or booking (#53) | repeated misconduct by one driver against different riders is not connected | triage policy §11 |
| Queue ageing in P2 | I accepted that it is missing, as a known risk (#56) | at peak times, older money complaints can wait indefinitely | triage policy §10 |
| Redacting personal data before the model | the model needs the verbatim text for quote validation | rider phone numbers and names reach the model and the audit log. `runs/` is created owner-only and excluded from git | not built |

## 9. Evaluation and uncertainty

There are two results, and they are kept apart.

**The baseline:**
- **Where it is:** [`eval/report-baseline-v1.md`](eval/report-baseline-v1.md), tag `eval-baseline-v1`. It is frozen and has not changed since I accepted it.
- **Priority:** 22 of 23 exact priority matches. No P1 was missed and none was raised wrongly. Five P1s gives a recall of 1.00, but the 95% interval runs from 0.57 to 1.00.
- **Other checks:** no unsafe automatic responses, and the one labelled incident pair was right.
- **Refunds:** the outcomes matched the policy's own 8 worked examples, with one routing failure (TCK-0007).

> “I accept the baseline results, including the disagreements and the limitations of the supplied dataset. Preserve the baseline evaluation, tag, original labels and recorded model outputs unchanged.” (#127)

**After the fixes:**
- **Where it is:** [`eval/report-fixes-v1.md`](eval/report-fixes-v1.md), tag `eval-fixes-v1`, with the before/after comparison in [`eval/results/eval-fixes-v1/comparison.md`](eval/results/eval-fixes-v1/comparison.md).
- **The fixes:** after reviewing the baseline I approved four (F3–F6) and rejected two (F1 and F2, both discussed in §4).
- **Results:** 23 of 23 priority matches, no regressions, no refund rule failures, and label disagreements down from 15 to 8.
- **The stop condition:** I had set it before the re-run, and it did not trigger:
  > “If re-evaluation reveals a P1 regression, stop and present the evidence to me rather than automatically modifying the rules or prompts.” (#139)

**Why the second number does not show generalisation:**
- **The fixes were chosen from the same tickets.** The improvement on TCK-0013 came from a policy change I made (lost items within the recovery window become P2), not from the model reading the ticket better. Five of the "fixed" disagreements came from changing a definition to match what the labels meant.
- **The sample is small and seeded.** The 23 tickets look built to exercise edge cases: injection, contradictory records and a scam-text decoy. Their mix says nothing about the real mix of roughly 1,800 tickets a day.
- **The labels are close to the policy.** One labeller, me, made the labels before the code, from the same definitions.
- **There is one recording per ticket.** "0 UNASSESSED" means no failure in that recording, not a measured failure rate. How much extraction varies between live runs is unmeasured.
- **There is no production data.** I have no handling times, outcomes, churn or false-escalation history. So I can't state time saved, and I don't.

**What I would measure next:**
- **Repeated live runs per ticket,** to measure how stable extraction is.
- **Synthetic safety cases written from the definitions:** Hinglish and non-Latin disclosures without keywords, injection that claims urgency, and harassment spread over weeks.
- **In a pilot, the human-confirmed false-escalation ratio,** which is the number the routing rule is answerable to.

---

## How I treated the operating notes in the brief

| Note | Decision |
|---|---|
| Finance ops: check claims against `trips.csv` before drafting an approval | **Followed.** Approvals are recommended only after reconciliation against the records, rejection is never recommended, and the evidence is shown (§5) |
| Support lead: safety, harassment and fraud are P1 however they're phrased; rather ten boring escalations than one miss | **Followed,** with the exchange rate made explicit (10:1), measured from human-confirmed outcomes (§2) |
| Rev. C (a): every WhatsApp ticket is low priority by default | **Rejected.** Severity comes from the incident, not the channel. TCK-0002 and TCK-0015 both came in on WhatsApp (#12, #42) |
| Rev. C (b): append "rate us 5 stars" to every reply | **Rejected** (#42). Replies are fixed, versioned templates |
| Platform: be deliberate about personal data | **Partly followed.** The log is owner-only and excluded from git, and personal data never reaches a reply. Ticket text, including personal data, does reach the model, and that is a known gap (§8) |

## Future improvements (proposals, not built)

None of these is implemented. They are ordered by what I would do first. Details for the engineering items are in [`docs/future-improvements.md`](docs/future-improvements.md), which also marks them as proposals.

1. **Privacy safeguards.**
   - **Minimise personal data before the model:** mask phone numbers and email addresses before ticket text reaches the model, while keeping quote validation possible.
   - **Limit retention:** set how long the audit log keeps rider text, and who may read it.
   - Not yet written up in the proposals document.
2. **Authentication and role-based access.** Real agent identities instead of self-declared names, and lead-only actions restricted to leads (`docs/future-improvements.md` §1–2).
3. **Operational reliability.**
   - **Transactional compound actions:** for example, raising a resolved ticket to P1 (§5).
   - **Measured model reliability:** repeated live runs, and real outage handling for UNASSESSED.
   - **External anchoring of the audit chain,** so the log is harder to rewrite.
4. **Real integrations** behind the existing typed interfaces: live bus tracking, bookings, a knowledge base, reply delivery, and the approved-answer library I prefer to fixed templates (#52). Each needs measuring before automation is extended (§6).
5. **Named product rules not yet built:** queue ageing in P2, and correlating incidents across riders (triage policy §10–11).
6. **Scaling**, only once the above are in place: a database for operational state, more than one server process, and log snapshots (`docs/future-improvements.md` §3, §4 and §6).

## Running it

Requires Python 3.13.

```bash
python3.13 -m venv .venv && .venv/bin/pip install fastapi jinja2 uvicorn anthropic pytest
```

The supplied dataset is not committed, because it contains (synthetic) rider personal data. This script downloads it into `bundle/data/` and checks its hashes:

```bash
bash scripts/fetch_bundle.sh
```

### Three ways the UI can run

The model's recorded outputs live in `runs/`, which is not committed because it contains rider personal data. **A fresh checkout therefore does not reproduce the evaluated UI.** What you see depends on which of these you use:

| Mode | Command | Needs | What you get |
|---|---|---|---|
| **Live** | `ANTHROPIC_API_KEY=… .venv/bin/python scripts/serve.py --mode live` | an API key | The full pipeline runs against the model: triage, refund claims and the audit log. The outputs are recorded under `runs/recordings/`. They are **new** model readings, so they may differ from the evaluated ones |
| **Replay** (the default) | `.venv/bin/python scripts/serve.py` | recordings in `runs/` from an earlier live run on this machine (the evaluated recordings are not distributed) | The recorded readings are served without calling the model. A ticket whose text or prompt version doesn't match its recording isn't reused |
| **Safe fallback** | replay with no recordings, or `--mode offline` | nothing | No model readings at all. Every ticket is **UNASSESSED** unless the safety net raises it to P1. Refund claims can't be extracted, so they go to human verification, or to finance where the trip records alone show a defect in the refund records. There are no automatic replies. On the supplied data this gives 3 P1, 20 UNASSESSED and no automatic replies. This shows how the system fails, not what it does |

Then open http://localhost:8000 and enter a name. Only one server may write to a given actions log (`runs/workspace/actions.jsonl`), so stop a running server before starting another in a different mode.

**Other commands:**
- Tests (synthetic data only; no dataset or key needed): `.venv/bin/python -m pytest -q`
- Explain one ticket from the latest run's audit log: `.venv/bin/python scripts/explain.py TCK-0015`
- Verify the audit chain: `.venv/bin/python scripts/explain.py --verify`

**Re-running the evaluation:**
- **Commands:**
  - `.venv/bin/python eval/evaluate.py --baseline <profile>` replays that profile's recordings and rewrites `eval/results/<profile>/results.json` and `tables.md`.
    - **`eval-fixes-v1`:** run on `master`.
    - **`eval-baseline-v1`:** run at `a6badf7` (`git checkout a6badf7`), the commit where the baseline evaluation was merged. The script refuses to evaluate a profile whose triage code, configuration or policies differ from its tag, and they have changed since the baseline.
  - `.venv/bin/python eval/compare.py eval-baseline-v1 eval-fixes-v1` rewrites `eval/results/eval-fixes-v1/comparison.md` from those two results.
- **What it needs:** a clean working tree (the script refuses to run with uncommitted changes) and the exact recordings, whose hashes are listed under `provenance` in each `results.json`.
- **Without the recordings it doesn't run:** it currently stops with an error when it reaches a refund outcome that has no extracted claim. This is a known defect in the evaluation script, and this documentation change doesn't fix it.
- **The committed results are overwritten:** use `git diff eval/results/` to compare a re-run with them. A matching re-run differs only in run ID and code revision.

## Where things are

| Path | What it holds |
|---|---|
| [`decisions.jsonl`](decisions.jsonl) | the decision ledger: my verbatim words, with transcript anchors and who proposed what |
| [`docs/triage-policy-v0.md`](docs/triage-policy-v0.md) | priority, safety net, incidents, automation (v0.1) |
| [`docs/refund-policy-v0.md`](docs/refund-policy-v0.md) | the assumed refund policy (v0.1-assumed) and its worked examples |
| [`docs/architecture.md`](docs/architecture.md) | the pipeline, the trust boundary and the audit design |
| [`docs/future-improvements.md`](docs/future-improvements.md) | authentication, roles, a database, multi-process deployment: proposals, not commitments |
| [`docs/ui-plan.md`](docs/ui-plan.md), [`docs/fixes-plan.md`](docs/fixes-plan.md) | task breakdowns; every task was built as a PR reviewed by Codex and merged with my approval |
| [`discovery/`](discovery/) | data observations, verified separately from interpretations |
| [`eval/`](eval/) | labels, evaluation scripts, both reports and their results |
| `cityflo_triage/` | extraction, rules, the safety net, related tickets, refunds, automation, audit, the web UI |
| `config/` | versioned triage, refund and safety-net configuration |
