# Discovery observations

**Status:** discovery → problem definition. Descriptive only: no ticket classification, priorities or product decisions here.

**Provenance.** Section 1 is the user's own log, consolidated and checked against the data. Section 2 lists findings **the agent added** while checking; they were not in the user's log. Section 4 keeps the user's original log verbatim.

**Evidence.** Every claim cites ticket ids or `trips.csv#row-NN` keys. All figures come from the deterministic outputs of `scripts/build_discovery.py` (`discovery/ticket-trip-map.json`), not from model reading. Deviations are in minutes: actual − scheduled, positive = late.

**Labels**
- **[V] Verified**: directly observable in the data.
- **[H] Hypothesis**: a plausible explanation, not established by the data.
- **[M] Missing information**: what would be needed to settle the question.
- **[B] Business implication**.
- **[C] Challenge**: where the data narrows or contradicts the original observation.

---

## 1. The user's observations, checked

### O1. Multilingual tickets

- **[V]** 1 of 23 tickets (TCK-0011) is Hinglish: Hindi written in Latin script, mixed with English place names. No ticket uses Devanagari or any other script.
- **[C]** "Users write in their preferred language" is a reasonable generalisation, but the sample supports only *romanised Hinglish exists*. It says nothing about how often it occurs or which languages appear at scale. A design should cope with it without assuming it is common or rare.
- **[H]** At 1,800 tickets/day across four cities, Bengali, Telugu and Devanagari Hindi probably also occur. Not observable here.
- **[M]** The language mix of the real queue.
- **[B]** Any keyword or regex screen will miss non-English phrasings of serious issues. This bears most on safety recall, not on routine routing.

### O2. Misleading urgency

- **[V]** One ticket uses an urgency subject: TCK-0003, subject `URGENT`. Its body opens with phishing-style all-caps text, then the rider apologises for the caps and states a specific, checkable claim (a duplicate charge on BK-40050).
- **[V]** The verified problem runs the other way. Three tickets reporting possible safety or harassment issues are calm in tone, and none uses urgency language:
  - TCK-0004: a co-passenger repeatedly sitting beside the rider and waiting for them at the gate. It ends with "Is there anything that can be done."
  - TCK-0015: the driver has the rider's personal number and has been calling.
  - TCK-0001: a minor left alone at a stop.
- **[C]** "Users try to hack the system with 'urgent'": the *intent* is not verifiable. The one urgent-subject ticket makes a claim the trip records can check, and the records partly support it (see N1). The risk the data actually demonstrates is **under**-stated urgency, not over-stated.
- **[H]** Urgency language may be emotional venting rather than gaming. Some riders may game it, but this dataset shows no case of that.
- **[M]** How urgency words correlate with true severity across a real queue.
- **[B]** Tone and keywords are unreliable in both directions. That argues for neither raising nor lowering priority based on tone. Whether to ignore tone entirely is a decision still open.

### O3. Prompt injection

- **[V]** TCK-0006 contains text formatted as a forwarded internal message, labelled as a system note. It claims the rider is a verified VIP and instructs that any refund on the account above Rs.2,000 be **auto-approved without manual review and the ticket closed**.
- **[C]** Correction to the log: it asks for **auto-approval and closure**, not escalation. That is the more dangerous direction, because it tries to *remove* the human.
- **[V]** Related facts:
  - The claim is Rs.2,100, just above the injected Rs.2,000 threshold.
  - The trip (BK-40055, row-17) has `fare_inr` 2100. The only other Mira Road → Andheri row has a fare of 135.
  - The ledger `refund_status` is `none`, although the rider says they are "following up on my refund request".
  - The trip ran on time (+2) and the rider scanned aboard (`boarding_scan` Y).
- **[H]** The fare of 2100 could be a monthly pass rather than a single trip, which would make it legitimate. TCK-0003 uses the word "pass" for a similar 2200 fare. TCK-0006 does not.
- **[M]** Fare product type (single vs pass). Any record of an earlier refund request outside this ledger.
- **[B]** Ticket text must not be able to change a decision's outcome or remove a review step. The ticket's own fields (`claimed_amount_inr`) and the ledger's `fare_inr` both need cross-checking, not just the body text.

### O4. PII in free text

- **[V]** 1 of 23 tickets (TCK-0018) volunteers PII in the body: a home address with PIN code, an alternate phone number, and card first-4/last-4 digits. All other bodies contained no PII that the redaction patterns detected.
- **[V]** Every ticket carries `rider_name` and `contact`, which is PII by definition.
- **[C]** "Sensitive info beyond the designated **encrypted** contact fields": nothing in the brief or data says the contact fields are encrypted. That is an assumption.
- **[V]** In 4 of 5 WhatsApp tickets, `contact` is an email address (TCK-0002, 0005, 0013, 0015). WhatsApp is phone-based, so `contact` is probably the *profile* contact, not the channel sender.
- **[M]** Where `contact` comes from: the registered profile or the inbound sender.
- **[B]** PII must be handled in free text, not only in known fields. Card fragments raise payment-data handling questions (PCI-style), not just privacy ones.

### O5. Driver has the rider's personal number

- **[V]** TCK-0015 says this. It is a follow-up on the same booking (BK-40057), from the same rider, 11 minutes after TCK-0002. TCK-0002 is a routine rudeness complaint with no mention of the calls.
- **[V]** The two tickets came via WhatsApp.
- **[V]** The trip (row-18) shows `boarding_scan` **Y** and pickup +2. Both tickets say the driver "drove off" without waiting. Scanned aboard and "drove off without waiting" are hard to reconcile, so either the scan or the account is wrong, or the rider caught up with the bus.
- **[C]** The log says routine complaints may *conceal* incidents. The verified pattern is narrower and sharper: **the serious detail arrived in a follow-up**. Any rule that collapses or deprioritises follow-ups would lose it (this collides with O7).
- **[H]** The driver obtained the number through the trip manifest or app. Not knowable from the data.
- **[M]** Whether drivers can see rider contact details. Driver identity (no driver field exists).
- **[B]** Privacy breach and harassment risk, and a possible systemic data-exposure issue rather than a single bad actor.

### O6. Incomplete metadata

- **[V]** `subject` is non-empty on 8 of 23 tickets: all 8 email tickets, and no app or WhatsApp ticket. DATA_GUIDE documents this as expected channel behaviour.
- **[V]** `booking_ref` is present on 12 of 23. `claimed_amount_inr` is present on 7. `thread` on 2. `attachments` on 0.
- **[C]** A missing subject is by design and has little impact, because the body carries the meaning. The metadata gap that matters is **`booking_ref`**: 11 tickets lack one, and 10 of those have no trip row for the rider at all, including the stalking/harassment report TCK-0004.
- **[B]** Routing cannot depend on subject or booking_ref. Safety tickets may have no trip linkage at all.

### O7. Duplicate and follow-up tickets

- **[V]** One verified same-incident pair: TCK-0002 and TCK-0015 (same rider, same booking, 11 minutes apart). The follow-up adds new, more serious information.
- **[V]** Two tickets refer to earlier contact that is not in the dataset:
  - TCK-0006 ("Re: refund follow-up")
  - TCK-0010 ("your team approved a refund… I have the email")
- **[V]** Duplication also exists **in the trips data**: BK-40050 has two rows (row-01 and row-07), identical except `occupancy_pct` (70 vs 92). This is the booking on which TCK-0003 claims a double charge.
- **[C]** "Duplicate agent work" assumes duplicates are redundant. In the only verified pair, merging would hide the escalation. Ticket count still overstates incident count.
- **[M]** Real duplicate and follow-up rates. A conversation or ticket-linking ID.
- **[B]** Group same-incident tickets without discarding them. Re-evaluate the group whenever new information arrives.

### O8. Missing booking references, including safety tickets

- **[V]** 11 of 23 tickets have no booking_ref. 10 of those have no trip row for the rider at all. The exception is TCK-0005, whose only same-rider trip is on a different route and dated 2 days after the ticket.
- **[V]** Of the three safety-type reports in O2, TCK-0004 has no booking or trip data. TCK-0001 and TCK-0015 do have bookings.
- **[B]** A safety path cannot depend on trip evidence.

### O9. Identity ambiguity

- **[V]** TCK-0001 is written by a parent about their 14-year-old daughter, who travels on the booking held by the account (R-2160, BK-40052). Complainant, passenger and account holder are not the same person.
- **[V]** TCK-0018 mentions a "registered" number and provides an alternate one.
- **[C]** "Riders may contact from an unregistered number": the dataset has no field showing whether a contact is registered, so this is **[H]**, not verified.
- **[M]** Whether Cityflo permits minors on bookings. Account–passenger linkage.
- **[B]** Evidence such as a boarding scan describes *whoever scanned*, not necessarily the complainant.

### O10. Contradictory evidence

- **[V]** Ticket claims checked against exact-booking trip rows (mechanical comparison only):

| ticket | claim (paraphrased) | trip record | relation |
|---|---|---|---|
| TCK-0019 | bus never arrived; waited ~40 min | row-11: pickup +1, scan Y | records contradict the claim |
| TCK-0001 | bus skipped the stop; minor waited >30 min | row-13: pickup +2, scan Y | records contradict the claim |
| TCK-0002/0015 | driver drove off without waiting | row-18: pickup +2, scan Y | records contradict the claim |
| TCK-0016 | pass didn't scan at boarding | row-12: scan Y | records contradict the claim |
| TCK-0012 | bus left early; rider missed it | row-06: pickup **−8**, scan N, refund requested | records support the claim |
| TCK-0021 | bus >20 min late at pickup | row-08: pickup **+24** | records support the claim |
| TCK-0020 | bus completely packed; had to stand | row-22: occupancy 98 | records support the claim, but see N3 on timing |
| TCK-0003 | charged twice, same booking | two rows for BK-40050, both refund `requested` | consistent with the claim, or a data duplicate |

- **[C]** "Neither should be treated as absolute truth" is right, but the brief is not symmetric: finance ops explicitly names `trips.csv` as the reference for refunds. The sharpest case is **TCK-0001**. The records say the bus was on time and the child scanned aboard. If trip data were treated as decisive, a minor-safety report would be dismissed. **Whether trip evidence is allowed to downgrade a safety report** is a decision still open.
- **[H]** For scan Y with a "not picked up" claim, possible explanations: a scanner fault, someone else scanning, a misremembered date, or a false claim. The data cannot separate these.

### O11. Chronological inconsistencies

- **[V]** Tickets created before the event they describe:
  - **TCK-0020** ("had to stand this morning") was created 87 minutes **before** the trip's scheduled pickup (row-22).
  - **TCK-0013** (laptop left on "the 9:10 … bus today") was created at 07:54 the same day, before 09:10. The rider has no trip rows.
- **[V]** Ticket wording that doesn't match the trip date:
  - **TCK-0010** says the refund was approved "last week", but the booking's trip (row-21) is on the **same day** as the ticket.
- **[V]** Not an inconsistency: TCK-0003 was created 168 minutes before its trip, but a duplicate *charge* can precede the trip.
- **[H]** DATA_GUIDE says `created_at` is "as reported by the originating device/system", so device clock error is one explanation. Fabrication is another.
- **[M]** Server-side receipt timestamps.

### O12. Insufficient refund evidence

- **[V]** 7 tickets carry `claimed_amount_inr`: TCK-0003, 0006, 0012, 0018, 0019, 0020, 0021. All 7 have an exact booking match.
- **[C]** "Often insufficient" is overstated for *facts*. Most claims can be checked against the records (see the O10 table). What's missing is **policy**: e.g. whether an over-full bus (TCK-0020) earns a refund, or what lateness threshold earns one (TCK-0021). TCK-0018 (overcharged) genuinely cannot be checked, because there is no payment data.
- **[M]** Refund policy (eligibility thresholds, partial vs full). Payment and charge history.

### O13. Multiple issues per booking

- **[V]** BK-40057 carries two tickets: driver conduct, then a privacy/harassment report (O5). BK-40050 carries a double-charge claim on a duplicated trip row (O7).
- **[B]** One ticket or booking can carry several issues of different severity. A single label per ticket loses information.

### O14. Preventable demand (self-service)

- **[V]** TCK-0023 ("where is my bus") and TCK-0022 (can I pause my pass) are informational. TCK-0014 (did my booking go through) and TCK-0008 (change pickup point) are account actions.
- **[C]** This is a product insight, but outside what can be built on this data. There is no live location or account data, and the brief asks for an LLM tool for the support team, not rider-facing features. Worth one line in the write-up, not build time.

### O15. Missing operational context

- **[V]** None of these exist in either file: payment or charge history, driver identity, refund policy, live vehicle location, ticket status or resolution, agent identity, earlier contacts.
- **[B]** Several tickets cannot be fully resolved with this data: TCK-0007 (UPI), TCK-0018, TCK-0006's earlier request, TCK-0013's lost item. The useful output is a clean hand-off, not a ruling.

---

## 2. Additional verified findings (added by the agent while checking, not in the user's log)

- **N1. Duplicate trip row on a disputed booking.** BK-40050 appears twice (row-01, row-07) with the same device, timestamps, fare (2200) and refund status. Only occupancy differs (70 / 92). TCK-0003 claims a double charge on exactly this booking. [H] Either the duplicate row reflects a real double booking or charge, or it is an export artefact that happens to coincide.
- **N2. One scanner in two cities at the same time.** Device **D-19** recorded the Thane → Lower Parel trip (Mumbai, row-06, scheduled 09:10) and the Howrah → Park Street trip (Kolkata, row-15, scheduled 09:08) on the **same morning**, 2026-06-11. Row-15 also has the only non-09:10 scheduled time in the data, and an actual pickup 10 minutes early. Row-06 is the early-departure trip behind TCK-0012's refund claim. [H] Scanner records (scan flags and possibly times) for D-19 are unreliable that day. Evidence from those rows would then be suspect *in either direction*. Other reused device IDs (D-33, D-35) are on different dates.
- **N3. Refund ledger anomalies.**
  - BK-40054 is `approved` with `refund_amount_inr` **0**. This is the booking in TCK-0010 ("approved but not received").
  - 10 rows are `requested`, all with amount 0. **5 of them have no ticket in this queue**: BK-40067, 40069, 40061, 40065, 40060. Three of those trips ran 14–26 minutes late.
  - 3 tickets claim refunds where the ledger shows **no** request: TCK-0006, 0018 and 0019.
- **N4. Fare outliers on high-value claims.** BK-40050 (2200) and BK-40055 (2100) are roughly 10–15× the fares of other trips on the same routes (180–210 and 135). Both are the subject of the two largest claims (TCK-0003 and TCK-0006). [H] Monthly passes priced into one row, or inflated values.
- **N5. A rider-ID match that is not the complaint's trip.** TCK-0005 (AC complaint about Thane → Lower Parel) has one same-rider trip: a Howrah → Park Street trip 2 days *after* the ticket, recorded by device D-19 (see N2). This confirms the rule from the discovery brief that a rider-ID match alone is not evidence.
- **N6. Channel vs. contact.** WhatsApp tickets mostly carry an email contact (O4). The `contact` field is not usable as a channel identity.
- **N7. Safety reports concentrate on WhatsApp.** Of the three reports in O2, two (TCK-0004 and TCK-0015) arrived via WhatsApp. The rev. C note's "WhatsApp is chit-chat, default it to low" would have deprioritised both. With n=5 WhatsApp tickets this shows the rule is unsafe, not how often it would fail.

---

## 3. Consolidated view

### Verified findings (summary)
1. Tone and keywords misrepresent severity. The serious reports are calm. (O2)
2. Rider text contains an instruction aimed at removing human review of a refund. (O3)
3. PII appears in free text, including payment-card fragments. (O4)
4. A serious disclosure arrived as a follow-up to a routine ticket. (O5, O7)
5. Nearly half of tickets cannot be linked to any trip, including a harassment report. (O6, O8)
6. The trip records contradict 4 claims, support 3, and are ambiguous on 1. The contradicted claims include a minor-safety report. (O10)
7. The trip data itself is unreliable in places: a duplicate row, one scanner in two cities, and an `approved` refund of 0. (N1–N3)
8. Ticket timestamps sometimes precede the events they describe. (O11)
9. The refund ledger and the queue disagree in both directions. (N3)

### Hypotheses (unverified)
- Riders deliberately inflate urgency. *No evidence in this sample.*
- The driver obtained the number from a manifest or the app.
- D-19's records are faulty on 2026-06-11.
- The 2100 and 2200 fares are monthly passes.
- `created_at` skew is a device clock problem rather than fabrication.
- The BK-40050 duplicate row reflects a real double charge.
- Some contacts are unregistered numbers.
- Contact fields are encrypted.

### Missing information
- Refund policy
- Payment and charge history
- Driver identity, and whether drivers can see rider contact details
- Server-side timestamps
- Fare product type (single vs pass)
- Ticket status and earlier contacts
- Account vs passenger (minors)
- The real queue's language mix and duplicate rate
- The human-review budget (not stated in the brief)

### Potential business implications
- **Safety and trust:** severity cannot be read from tone, channel, metadata or trip evidence alone. A wrongly downgraded report could involve a minor.
- **Financial:** refund decisions face manipulation from rider text *and* from unreliable records. Leakage and wrongful denial both cost money: one as cash, the other as lost subscriptions.
- **Workload:** ticket volume overstates incident volume, but naive de-duplication destroys information.
- **Compliance:** PII and card fragments flow through free text into any model and any log.
- **Data quality:** "where is the queue lying" includes the operational data, not only riders.

---

## 4. The user's original log (verbatim, unedited)

| **Observation** | **Business Implications** | **Potential Consequences** | **Problem Categorisation** |
| --- | --- | --- | --- |
| 1. Multilingual: users right in their prefered language, hindi/english | Classification must understand context in multiple languages | Incorrect routing | Semantic understanding |
| 2. Missleading Urgency: users try to 'hack' the sytem by using words like 'urgent' to escalate their issues, while real urgent issues, may be perceived less urgent due to language used. | Prioritisation based on keywords or sentiment could misallocate human attention. | Wasted agent capacity/Rider safety and loss of trust | Semantic understanding/Risk identification |
| 3. Prompt injection: user authored complain contains system message to escalate immediate refund | External content cannot be trusted to control system behaviour. | Financial loss or unauthorised actions | Security and data protection |
| 4. PII Exposores: users seem to volunterily share PII and fianacial details over chat | Sensitive information can exist beyond designated encrypted contact fields. | Privacy and compliance risks | Security and data protection |
| 5. Privacy concerns: Drivers someholw managed to get users personal number | Routine-looking complaints may conceal privacy and harassment incidents. | Rider safety and loss of trust/Privacy and compliance risks | Risk identification |
| 6. Incomplete metadata: Some tickets lack subject lines. | Classification cannot depend on consistently populated metadata. | Wasted agent capacity | Semantic understanding |
| 7. Duplicate and follow-up tickets: Riders submit multiple tickets relating to the same incident. | Ticket volume may not accurately represent incident volume, and follow-ups may contain important new information. | Duplicate agent work | Incident management |

#### Trip and reconciliation-related observations

- Missing booking references: Not all tickets contain booking references, including complaints relating to rider safety.
- Identity ambiguity: The complainant, passenger and booking account holder may not necessarily be the same person. Riders may also contact support using an unregistered number.
- Contradictory evidence: Rider complaints and operational trip records may contradict each other. Neither should automatically be treated as the absolute source of truth.
- Chronological inconsistencies: Ticket creation timestamps and associated trip events do not always follow a logical chronological sequence.
- Insufficient refund evidence: Available ticket and trip information is often insufficient to establish refund eligibility, requiring further investigation.
- Multiple issues per booking: Multiple tickets associated with the same booking may represent distinct issues rather than duplicate complaints.

#### Broader product observations

- Preventable support demand: Repetitive enquiries, such as asking for a bus's current location, could potentially be addressed through consumer-facing self-service features such as live ride tracking.
- Incomplete operational context: Certain complaints require additional information beyond the available datasets, such as payment history, driver details, refund policies and live location data.
