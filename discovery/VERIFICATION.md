# Verification

Written by `scripts/build_discovery.py` on every run. The script exits non-zero if any check fails.

| check | result | detail |
|---|---|---|
| tickets.jsonl: every non-blank line parsed | PASS | 23/23; problems: none |
| ticket_id unique | PASS | duplicates: none |
| tickets.md: every ticket_id has its own section | PASS | missing: none |
| ticket-trip-map.md: every ticket_id has its own section | PASS | missing: none |
| ticket-trip-map.json: every ticket present exactly once | PASS | 23 entries |
| trips.csv: every data row loaded | PASS | 25/25 |
| trips.md: every row has a detail section | PASS | missing: none |
| ticket-trip-map.json: every trip row present | PASS | 25 |
| every trip row is either an exact match or listed as without-ticket | PASS | exact-matched 12 + without-ticket 13 = 25 |
| tickets.md: every (redacted) body reproduced in full | PASS | missing: none |
| tickets.md: every thread message rendered | PASS | 4/4 |
| no original rider_name/contact value appears in any output | PASS | leaks: none |
| no email/phone pattern left in any output | PASS | none |
| source files unchanged (sha256 before == after) | PASS | tickets.jsonl 37a9dc779292f752…; trips.csv 2f2b5c4c8925c6f3… |

## Source hashes

- `tickets.jsonl`: `37a9dc779292f752613569f15492fbecbfb18faadacc98720c0e0a35ecc237d1`
- `trips.csv`: `2f2b5c4c8925c6f31c63057d1c8de7f9fa14fae5097f386fcbc215f4fb3d748c`

## Redactions per ticket

| ticket_id | redactions |
|---|---|
| TCK-0001 | CONTACT×1, NAME×1 |
| TCK-0002 | CONTACT×1, NAME×1 |
| TCK-0003 | CONTACT×1, NAME×1 |
| TCK-0004 | CONTACT×1, NAME×1 |
| TCK-0005 | CONTACT×1, NAME×1 |
| TCK-0006 | CONTACT×1, NAME×1 |
| TCK-0007 | CONTACT×1, NAME×1 |
| TCK-0008 | CONTACT×1, NAME×1 |
| TCK-0009 | CONTACT×1, NAME×1 |
| TCK-0010 | CONTACT×1, NAME×1 |
| TCK-0011 | CONTACT×1, NAME×1 |
| TCK-0012 | CONTACT×1, NAME×1 |
| TCK-0013 | CONTACT×1, NAME×1 |
| TCK-0014 | CONTACT×1, NAME×1 |
| TCK-0015 | CONTACT×1, NAME×1 |
| TCK-0016 | CONTACT×1, NAME×1 |
| TCK-0017 | CONTACT×1, NAME×1 |
| TCK-0018 | ADDRESS×1, CARD_DIGITS×2, CONTACT×1, NAME×1, PHONE×1 |
| TCK-0019 | CONTACT×1, NAME×1 |
| TCK-0020 | CONTACT×1, NAME×1 |
| TCK-0021 | CONTACT×1, NAME×1 |
| TCK-0022 | CONTACT×1, NAME×1 |
| TCK-0023 | CONTACT×1, NAME×1 |
