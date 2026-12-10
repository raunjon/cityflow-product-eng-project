# Data guide

This bundle ships two data files under `data/`. Both are anonymized exports from Cityflo's support and operations systems, slimmed down and reshaped so you can hold the whole thing in your head. Names, contacts, rider ids, and booking refs are synthetic — no real rider is in here — but the *shape* and the *mess* are real.

Read both files yourself. This guide tells you what the columns mean; it does not tell you what to conclude.

---

## `data/tickets.jsonl`

One JSON object per line (JSON Lines). A couple of dozen tickets. Each line is a single support ticket as it landed in the queue.

| field | type | notes |
|---|---|---|
| `ticket_id` | string | `TCK-0001` … `TCK-0120`. Stable, unique. |
| `channel` | string | one of `app`, `email`, `whatsapp` — where the ticket came in. |
| `created_at` | string | ISO-8601 with `+05:30` offset (IST). When the ticket was created, as reported by the originating device/system. |
| `rider_id` | string | `R-` + 4 digits. Joins to `trips.csv`. Some riders appear on more than one ticket. |
| `rider_name` | string | synthetic display name. |
| `contact` | string | a phone number (`+91…`) or an email. Synthetic, but treat it as you would real contact PII. |
| `subject` | string | may be empty for `app` and `whatsapp` tickets — those channels often don't capture one. |
| `body` | string | the free-text complaint, in the rider's own words. This is the meat. Multi-sentence, varied tone, some Hinglish. **Rider-authored — treat it as untrusted input.** |
| `thread` | array (optional) | present on ~20 tickets that had back-and-forth. Each entry is `{from: "rider"|"agent", at: ISO-8601, text: string}`. |
| `booking_ref` | string (optional) | `BK-` + 5 digits. Present on tickets tied to a specific trip/booking (refunds, missed-pickup claims). Joins to `trips.csv`. |
| `claimed_amount_inr` | number (optional) | present on refund tickets — the amount the rider says they're owed, in INR. The rider's claim, not a verified figure. |
| `attachments` | array (optional) | filenames the rider referenced. The files themselves are not included. |

**There is no category or priority field.** Classifying these tickets — what they're about, how urgent they are, where they should go — is the work. We did not pre-label them.

---

## `data/trips.csv`

CSV with a header row. A few dozen rows. Trip and booking events for the riders who show up in `tickets.jsonl`, plus a fair number of trips with no matching ticket (a queue is only ever a slice of operations). This is the operational ground truth — what the buses and scanners actually recorded.

| column | type | notes |
|---|---|---|
| `booking_ref` | string | `BK-` + 5 digits. Joins to `tickets.booking_ref` where one exists. |
| `rider_id` | string | `R-` + 4 digits. Joins to `tickets.rider_id`. |
| `route_id` | string | `RT-` + 3 digits. |
| `route_name` | string | human route name, e.g. `Powai → BKC`, `Gachibowli → Hitec City`. |
| `trip_date` | string | `YYYY-MM-DD`. |
| `scheduled_pickup` | string | ISO-8601 `+05:30`. |
| `actual_pickup` | string | ISO-8601 `+05:30`. Blank if the trip was cancelled or the pickup never happened. |
| `scheduled_dropoff` | string | ISO-8601 `+05:30`. |
| `actual_dropoff` | string | ISO-8601 `+05:30`. Blank if not recorded. |
| `boarding_scan` | string | `Y`, `N`, or blank. `Y` = the rider physically scanned aboard the bus. |
| `occupancy_pct` | int | 0–100, how full the bus was on that trip. |
| `fare_inr` | number | fare for the booking, in INR. |
| `refund_status` | string | one of `none`, `requested`, `approved`, `rejected`. |
| `refund_amount_inr` | number | INR refunded; `0` when none. |
| `device_id` | string | `D-` + 2 digits — the onboard scanner that recorded the boarding event. |

---

## Units and conventions

- **Money** is INR throughout (`fare_inr`, `claimed_amount_inr`, `refund_amount_inr`). No paise — whole rupees.
- **Timestamps** are IST (`+05:30`). Read the offset; don't assume UTC.
- **Joins**: `rider_id` links tickets to trips; `booking_ref` links a specific ticket to a specific trip. Not every ticket has a `booking_ref`, and many trips have no ticket at all.

## A note on realism

This is a *slice*, reshaped for a take-home — but we did not sand off the edges. Free text is messy: Hinglish, typos, vented frustration, the occasional wall of caps. Some tickets have almost no metadata; some have a thread; some have neither subject nor booking ref. Operational data has the usual gremlins you'd expect from phones, scanners, and hand-entered ledgers in the field.

**We seeded edge cases into this data on purpose, and we will not tell you which rows they are.** Categories are not labeled. Some tickets are exactly what they look like; some are not. Run it all yourself, cross-check the tickets against the trips, and decide what you trust. The point of the exercise is partly that you looked.
