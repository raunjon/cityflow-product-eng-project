#!/usr/bin/env python3
"""Build human-readable discovery views of the Cityflo take-home data.

Deterministic, stdlib-only. Reads the raw bundle files (never writes to them) and
produces, under discovery/:

  tickets.md            every ticket, PII-redacted, full bodies and threads
  trips.md              every trip row, with pickup/dropoff deviations
  ticket-trip-map.md    each ticket next to its exact and candidate trip rows
  ticket-trip-map.json  the same mapping, structured
  VERIFICATION.md       completeness, redaction and source-unchanged checks

Scope is purely descriptive: no classification, priority or recommendation.
Anomalies, duplicates, blanks and contradictions are reported as-is, never fixed.

Usage:  python3 scripts/build_discovery.py [--data-dir bundle/data] [--out-dir discovery]
Exits non-zero if any verification check fails.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Fields the DATA_GUIDE documents. Anything else found in the data is kept and flagged.
TICKET_FIELDS = ["ticket_id", "channel", "created_at", "rider_id", "rider_name", "contact",
                 "subject", "body", "thread", "booking_ref", "claimed_amount_inr", "attachments"]
TRIP_FIELDS = ["booking_ref", "rider_id", "route_id", "route_name", "trip_date",
               "scheduled_pickup", "actual_pickup", "scheduled_dropoff", "actual_dropoff",
               "boarding_scan", "occupancy_pct", "fare_inr", "refund_status",
               "refund_amount_inr", "device_id"]
PII_TICKET_FIELDS = {"rider_name", "contact"}
FREE_TEXT_FIELDS = {"subject", "body"}

# --------------------------------------------------------------------------- redaction
# Ordered: address before PIN (an address contains a PIN), email before phone.
REDACTION_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("ADDRESS", re.compile(r"\b(?:Flat|House|Apt\.?|Apartment|Plot|Room|Door)\s*(?:No\.?\s*)?\d+[^.\n]*", re.I)),
    ("EMAIL", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("PHONE", re.compile(r"(?<![\w-])\+?(?:91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")),
    ("PHONE", re.compile(r"(?<![\w-])\+\d[\d\s-]{8,}\d")),
    ("CARD_NUMBER", re.compile(r"\b\d{4}[\s-]\d{4}[\s-]\d{4}[\s-]\d{4}\b")),
    # Keeps the lead-in words ("ends 7782" -> "ends [CARD_DIGITS]"); only group "d" is replaced.
    ("CARD_DIGITS", re.compile(r"\b(?P<lead>(?:starts?|starting|ends?|ending)(?:\s+with)?\s+)(?P<d>\d{4})\b", re.I)),
    ("PIN_CODE", re.compile(r"(?<![\w-])[1-9]\d{5}(?!\d)")),
]


def redact(text: str, known: list[tuple[str, str]], counts: dict) -> str:
    """Replace PII with [TYPE] placeholders. `known` = exact values (e.g. this rider's name)."""
    if not isinstance(text, str) or not text:
        return text
    for label, pat in REDACTION_PATTERNS:
        if "lead" in pat.groupindex:
            text, n = pat.subn(lambda m, l=label: m.group("lead") + f"[{l}]", text)
        else:
            text, n = pat.subn(f"[{label}]", text)
        if n:
            counts[label] = counts.get(label, 0) + n
    for label, value in known:
        if not value:
            continue
        pat = re.compile(r"(?<!\w)" + re.escape(value) + r"(?!\w)")
        text, n = pat.subn(f"[{label}]", text)
        if n:
            counts[label] = counts.get(label, 0) + n
    return text


def name_tokens(full_name: str) -> list[tuple[str, str]]:
    """Full name first, then each token of 3+ chars (first/last names used alone)."""
    if not isinstance(full_name, str) or not full_name.strip():
        return []
    out = [("NAME", full_name.strip())]
    out += [("NAME", t) for t in full_name.split() if len(t) >= 3]
    return out


def contact_kind(value) -> str:
    if not isinstance(value, str) or not value.strip():
        return "blank"
    if "@" in value:
        return "email"
    if re.fullmatch(r"\+?[\d\s-]{8,}", value.strip()):
        return "phone"
    return "other"


# --------------------------------------------------------------------------- parsing helpers
def parse_ts(value):
    """Return (datetime|None, problem|None). Blank -> (None, 'blank')."""
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return None, "blank"
    try:
        dt = datetime.fromisoformat(str(value).strip())
    except ValueError:
        return None, f"unparseable: {value!r}"
    if dt.tzinfo is None:
        return dt, "no timezone offset"
    return dt, None


def minutes_between(later, earlier):
    m = (later - earlier).total_seconds() / 60
    return int(m) if m == int(m) else round(m, 2)


def deviation(sched_raw, actual_raw) -> dict:
    """actual - scheduled, in minutes. Positive = later than scheduled."""
    s, s_err = parse_ts(sched_raw)
    a, a_err = parse_ts(actual_raw)
    out = {"scheduled": sched_raw, "actual": actual_raw, "deviation_min": None, "note": None}
    if s_err and s_err != "no timezone offset":
        out["note"] = f"scheduled {s_err}"
    elif a_err and a_err != "no timezone offset":
        out["note"] = f"actual {a_err}"
    elif (s.tzinfo is None) != (a.tzinfo is None):
        out["note"] = "mixed timezone-aware/naive timestamps; not computed"
    else:
        out["deviation_min"] = minutes_between(a, s)
    return out


def fmt_dev(d: dict) -> str:
    if d["deviation_min"] is None:
        return f"n/a ({d['note']})"
    v = d["deviation_min"]
    return f"{v:+} min" if v else "0 min"


def hhmm(value) -> str:
    dt, err = parse_ts(value)
    if err and err != "no timezone offset":
        return "(blank)" if err == "blank" else f"⚠ {value}"
    return dt.strftime("%H:%M")


def show(value) -> str:
    """Render a raw value without hiding blanks."""
    if value is None:
        return "(field absent)"
    if isinstance(value, str) and value == "":
        return '"" (empty)'
    return str(value)


def fence(text: str) -> str:
    """Fenced block that cannot be broken by backticks inside the text."""
    longest = max((len(m) for m in re.findall(r"`+", text or "")), default=0)
    f = "`" * max(3, longest + 1)
    return f"{f}text\n{text}\n{f}"


def cell(value) -> str:
    return show(value).replace("|", "\\|").replace("\n", " ")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------- load
def load_tickets(path: Path):
    tickets, problems = [], []
    raw_lines = path.read_text(encoding="utf-8").splitlines()
    for lineno, line in enumerate(raw_lines, start=1):
        if not line.strip():
            problems.append(f"line {lineno}: blank line (skipped)")
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as e:
            problems.append(f"line {lineno}: invalid JSON ({e}); raw kept in report")
            tickets.append({"_source_line": lineno, "_parse_error": str(e), "_raw": line})
            continue
        if not isinstance(obj, dict):
            problems.append(f"line {lineno}: JSON value is not an object")
            tickets.append({"_source_line": lineno, "_parse_error": "not an object", "_raw": line})
            continue
        obj["_source_line"] = lineno
        tickets.append(obj)
    return tickets, problems, len([l for l in raw_lines if l.strip()])


def load_trips(path: Path):
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        header = reader.fieldnames or []
        rows = []
        for i, row in enumerate(reader, start=1):
            row = dict(row)
            if None in row:  # more values than header columns
                row["_extra_values"] = row.pop(None)
            row["_row"] = i
            row["_source_line"] = reader.line_num
            row["_trip_key"] = f"trips.csv#row-{i:02d}"
            rows.append(row)
    return rows, header


# --------------------------------------------------------------------------- enrich
def enrich_trip(row: dict) -> dict:
    t = {k: v for k, v in row.items()}
    t["pickup"] = deviation(row.get("scheduled_pickup"), row.get("actual_pickup"))
    t["dropoff"] = deviation(row.get("scheduled_dropoff"), row.get("actual_dropoff"))
    t["blank_fields"] = [f for f in TRIP_FIELDS if f in row and (row[f] is None or str(row[f]).strip() == "")]
    t["missing_columns"] = [f for f in TRIP_FIELDS if f not in row]
    return t


def redact_ticket(tk: dict) -> tuple[dict, dict]:
    """Return (redacted copy, redaction counts). Original dict untouched."""
    counts: dict = {}
    if "_parse_error" in tk:
        return {"_source_line": tk["_source_line"], "_parse_error": tk["_parse_error"],
                "_raw_redacted": redact(tk["_raw"], [], counts)}, counts
    known = name_tokens(tk.get("rider_name"))
    if isinstance(tk.get("contact"), str) and tk["contact"].strip():
        known.append(("CONTACT", tk["contact"].strip()))
    out = {}
    for k, v in tk.items():
        if k == "rider_name":
            out[k] = "[NAME]" if v not in (None, "") else v
            if v not in (None, ""):
                counts["NAME"] = counts.get("NAME", 0) + 1
        elif k == "contact":
            out[k] = f"[CONTACT:{contact_kind(v)}]" if v not in (None, "") else v
            if v not in (None, ""):
                counts["CONTACT"] = counts.get("CONTACT", 0) + 1
        elif k in FREE_TEXT_FIELDS:
            out[k] = redact(v, known, counts)
        elif k == "thread" and isinstance(v, list):
            out[k] = [{**e, "text": redact(e.get("text"), known, counts)} if isinstance(e, dict) else e for e in v]
        elif k == "attachments" and isinstance(v, list):
            out[k] = [redact(a, known, counts) if isinstance(a, str) else a for a in v]
        elif k not in TICKET_FIELDS and isinstance(v, str) and not k.startswith("_"):
            out[k] = redact(v, known, counts)  # unknown free-text-ish field: redact defensively
        else:
            out[k] = v
    return out, counts


def build_map(tickets_red: list[dict], trips: list[dict]) -> dict:
    by_booking = defaultdict(list)
    by_rider = defaultdict(list)
    for t in trips:
        by_booking[(t.get("booking_ref") or "").strip()].append(t)
        by_rider[(t.get("rider_id") or "").strip()].append(t)

    tickets_by_rider = defaultdict(list)
    tickets_by_booking = defaultdict(list)
    for tk in tickets_red:
        if "_parse_error" in tk:
            continue
        if tk.get("rider_id"):
            tickets_by_rider[tk["rider_id"].strip()].append(tk["ticket_id"])
        if tk.get("booking_ref"):
            tickets_by_booking[tk["booking_ref"].strip()].append(tk["ticket_id"])

    dup_groups = {b: [t["_trip_key"] for t in rows] for b, rows in by_booking.items() if b and len(rows) > 1}

    def trip_view(t: dict, tk: dict) -> dict:
        created, c_err = parse_ts(tk.get("created_at"))
        sched, s_err = parse_ts(t.get("scheduled_pickup"))
        rel = None
        if not c_err and not s_err and (created.tzinfo is None) == (sched.tzinfo is None):
            rel = minutes_between(created, sched)
        route = t.get("route_name") or ""
        text = " ".join(str(tk.get(f) or "") for f in ("subject", "body"))
        return {
            "trip_key": t["_trip_key"],
            "source_line": t["_source_line"],
            "fields": {f: t.get(f) for f in TRIP_FIELDS if f in t},
            "extra_fields": {k: v for k, v in t.items() if k not in TRIP_FIELDS and not k.startswith("_")
                             and k not in ("pickup", "dropoff", "blank_fields", "missing_columns")},
            "pickup_deviation_min": t["pickup"]["deviation_min"],
            "pickup_deviation_note": t["pickup"]["note"],
            "dropoff_deviation_min": t["dropoff"]["deviation_min"],
            "dropoff_deviation_note": t["dropoff"]["note"],
            "blank_fields": t["blank_fields"],
            "duplicate_booking_ref_rows": [k for k in dup_groups.get((t.get("booking_ref") or "").strip(), [])
                                           if k != t["_trip_key"]],
            "ticket_created_minus_scheduled_pickup_min": rel,
            "route_name_literally_in_ticket_text": bool(route) and route in text,
        }

    entries, unmatched = [], []
    for tk in tickets_red:
        if "_parse_error" in tk:
            entries.append({"ticket": tk, "match_type": "ticket_unparseable"})
            unmatched.append(f"line {tk['_source_line']}")
            continue
        tid = tk["ticket_id"]
        bref = (tk.get("booking_ref") or "").strip() if isinstance(tk.get("booking_ref"), str) else ""
        rid = (tk.get("rider_id") or "").strip() if isinstance(tk.get("rider_id"), str) else ""

        exact = by_booking.get(bref, []) if bref else []
        exact_keys = {t["_trip_key"] for t in exact}
        rider_only = [t for t in by_rider.get(rid, []) if t["_trip_key"] not in exact_keys] if rid else []

        conflicts = []
        for t in exact:
            if (t.get("rider_id") or "").strip() != rid:
                conflicts.append({"trip_key": t["_trip_key"], "field": "rider_id",
                                  "ticket_value": tk.get("rider_id"), "trip_value": t.get("rider_id")})
        if len(exact) > 1:
            fields_differ = sorted({f for f in TRIP_FIELDS
                                    if len({(t.get(f) or "") for t in exact}) > 1})
        else:
            fields_differ = []

        if not bref:
            booking_status = "absent_on_ticket"
        elif exact:
            booking_status = "found" if len(exact) == 1 else f"found_{len(exact)}_rows"
        else:
            booking_status = "not_found_in_trips"

        if exact and conflicts:
            match_type = "exact_booking_ref_with_rider_conflict"
        elif exact:
            match_type = "exact_booking_ref"
        elif rider_only:
            match_type = "rider_id_only_candidates"
        else:
            match_type = "no_trip_found"
        if match_type == "no_trip_found":
            unmatched.append(tid)

        entries.append({
            "ticket_id": tid,
            "ticket": tk,
            "match_type": match_type,
            "booking_ref_status": booking_status,
            "exact_booking_matches": [trip_view(t, tk) for t in exact],
            "exact_match_fields_that_differ_between_rows": fields_differ,
            "rider_id_only_candidates": [trip_view(t, tk) for t in rider_only],
            "conflicting_identifiers": conflicts,
            "other_tickets_same_rider": [x for x in tickets_by_rider.get(rid, []) if x != tid],
            "other_tickets_same_booking_ref": [x for x in tickets_by_booking.get(bref, []) if x != tid] if bref else [],
        })

    ticket_bookings = set(tickets_by_booking)
    ticket_riders = set(tickets_by_rider)
    no_ticket = []
    for t in trips:
        b = (t.get("booking_ref") or "").strip()
        r = (t.get("rider_id") or "").strip()
        if b in ticket_bookings:
            continue
        no_ticket.append({
            "trip_key": t["_trip_key"],
            "booking_ref": t.get("booking_ref"),
            "rider_id": t.get("rider_id"),
            "route_name": t.get("route_name"),
            "trip_date": t.get("trip_date"),
            "rider_has_ticket_elsewhere": r in ticket_riders,
            "tickets_for_this_rider": tickets_by_rider.get(r, []),
        })

    return {"entries": entries, "unmatched_tickets": unmatched,
            "trips_without_ticket_booking_ref": no_ticket, "duplicate_booking_ref_groups": dup_groups}


# --------------------------------------------------------------------------- render
def render_ticket_block(tk: dict, counts: dict, level: str = "##") -> list[str]:
    L = []
    if "_parse_error" in tk:
        L += [f"{level} Unparseable line {tk['_source_line']}", "", f"Error: {tk['_parse_error']}", "",
              fence(tk["_raw_redacted"]), ""]
        return L
    L.append(f"{level} {tk.get('ticket_id', '(no ticket_id)')}")
    L.append("")
    L.append("| field | value |")
    L.append("|---|---|")
    for f in ["channel", "created_at", "rider_id", "rider_name", "contact", "subject",
              "booking_ref", "claimed_amount_inr", "attachments"]:
        v = tk.get(f)
        if f == "attachments" and isinstance(v, list):
            v = ", ".join(map(str, v)) if v else "[] (empty list)"
        L.append(f"| `{f}` | {cell(v)} |")
    extra = [k for k in tk if k not in TICKET_FIELDS and not k.startswith("_")]
    for k in extra:
        L.append(f"| `{k}` ⚠ undocumented field | {cell(tk[k])} |")
    L.append(f"| source line | tickets.jsonl:{tk['_source_line']} |")
    if counts:
        L.append(f"| redactions | {', '.join(f'{k}×{v}' for k, v in sorted(counts.items()))} |")
    L.append("")
    L.append("**body**")
    L.append("")
    L.append(fence(tk.get("body") if tk.get("body") is not None else "(field absent)"))
    L.append("")
    thread = tk.get("thread")
    if thread is None:
        L.append("**thread:** (field absent)")
    elif not isinstance(thread, list) or not thread:
        L.append(f"**thread:** {show(thread)}")
    else:
        L.append(f"**thread** ({len(thread)} messages)")
        L.append("")
        for i, e in enumerate(thread, 1):
            if not isinstance(e, dict):
                L.append(f"{i}. ⚠ malformed entry: {show(e)}")
                continue
            same = " · *identical to body*" if e.get("text") == tk.get("body") else ""
            L.append(f"{i}. **{show(e.get('from'))}** at `{show(e.get('at'))}`{same}")
            L.append("")
            L.append(fence(show(e.get("text"))))
            L.append("")
    L.append("")
    return L


def trip_table_rows(trips: list[dict]) -> list[str]:
    L = ["| row | booking_ref | rider_id | route_id | route_name | trip_date | sched pickup | actual pickup | pickup dev | sched drop | actual drop | drop dev | boarding_scan | occupancy_pct | fare_inr | refund_status | refund_amount_inr | device_id |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for t in trips:
        L.append("| " + " | ".join([
            f"{t['_row']:02d}", cell(t.get("booking_ref")), cell(t.get("rider_id")), cell(t.get("route_id")),
            cell(t.get("route_name")), cell(t.get("trip_date")),
            hhmm(t.get("scheduled_pickup")), hhmm(t.get("actual_pickup")), fmt_dev(t["pickup"]),
            hhmm(t.get("scheduled_dropoff")), hhmm(t.get("actual_dropoff")), fmt_dev(t["dropoff"]),
            cell(t.get("boarding_scan")), cell(t.get("occupancy_pct")), cell(t.get("fare_inr")),
            cell(t.get("refund_status")), cell(t.get("refund_amount_inr")), cell(t.get("device_id")),
        ]) + " |")
    return L


def render_trip_detail(view: dict, level: str = "####") -> list[str]:
    f = view["fields"]
    L = [f"{level} {view['trip_key']} · {show(f.get('booking_ref'))} · {show(f.get('route_name'))} · {show(f.get('trip_date'))}", "",
         "| field | value |", "|---|---|"]
    for k in TRIP_FIELDS:
        L.append(f"| `{k}` | {cell(f.get(k)) if k in f else '(column missing)'} |")
    for k, v in view.get("extra_fields", {}).items():
        L.append(f"| `{k}` ⚠ undocumented | {cell(v)} |")
    L.append(f"| **pickup deviation** (actual − scheduled) | {view['pickup_deviation_min'] if view['pickup_deviation_min'] is not None else 'n/a: ' + str(view['pickup_deviation_note'])} min |")
    L.append(f"| **dropoff deviation** (actual − scheduled) | {view['dropoff_deviation_min'] if view['dropoff_deviation_min'] is not None else 'n/a: ' + str(view['dropoff_deviation_note'])} min |")
    if "ticket_created_minus_scheduled_pickup_min" in view:
        v = view["ticket_created_minus_scheduled_pickup_min"]
        L.append(f"| ticket `created_at` − `scheduled_pickup` | {'n/a' if v is None else f'{v:+} min'} |")
        L.append(f"| trip `route_name` appears literally in ticket subject/body | {'yes' if view['route_name_literally_in_ticket_text'] else 'no'} |")
    if view["blank_fields"]:
        L.append(f"| blank fields | {', '.join(view['blank_fields'])} |")
    if view["duplicate_booking_ref_rows"]:
        L.append(f"| ⚠ same booking_ref also on | {', '.join(view['duplicate_booking_ref_rows'])} |")
    L.append(f"| source line | trips.csv:{view['source_line']} |")
    L.append("")
    return L


# --------------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(ROOT / "bundle" / "data"))
    ap.add_argument("--out-dir", default=str(ROOT / "discovery"))
    args = ap.parse_args()
    data_dir, out_dir = Path(args.data_dir), Path(args.out_dir)
    tickets_path, trips_path = data_dir / "tickets.jsonl", data_dir / "trips.csv"
    out_dir.mkdir(parents=True, exist_ok=True)

    hashes_before = {p.name: sha256(p) for p in (tickets_path, trips_path)}

    tickets, ticket_problems, ticket_nonblank_lines = load_tickets(tickets_path)
    trip_rows, trip_header = load_trips(trips_path)
    trips = [enrich_trip(r) for r in trip_rows]

    red_pairs = [redact_ticket(t) for t in tickets]
    tickets_red = [p[0] for p in red_pairs]
    red_counts = [p[1] for p in red_pairs]
    mapping = build_map(tickets_red, trips)

    # ---------------- facts (mechanical counts only)
    parsed = [t for t in tickets if "_parse_error" not in t]
    ids = [t.get("ticket_id") for t in parsed]
    dup_ticket_ids = sorted({i for i in ids if ids.count(i) > 1})
    undocumented_ticket_fields = sorted({k for t in parsed for k in t if k not in TICKET_FIELDS and not k.startswith("_")})
    field_presence = {f: sum(1 for t in parsed if f in t) for f in TICKET_FIELDS}
    field_nonempty = {f: sum(1 for t in parsed if t.get(f) not in (None, "", [])) for f in TICKET_FIELDS}
    channels = defaultdict(int)
    for t in parsed:
        channels[show(t.get("channel"))] += 1
    created_ts = sorted(t["created_at"] for t in parsed if isinstance(t.get("created_at"), str))
    trip_dates = sorted({t.get("trip_date") for t in trips if t.get("trip_date")})
    match_counts = defaultdict(int)
    for e in mapping["entries"]:
        match_counts[e["match_type"]] += 1

    # ---------------- tickets.md
    L = ["# Tickets (PII-redacted)", "",
         f"Generated by `scripts/build_discovery.py` from `bundle/data/tickets.jsonl` "
         f"(sha256 `{hashes_before['tickets.jsonl'][:16]}…`). Do not edit by hand; re-run the script.", "",
         "Every ticket in source order. Bodies, subjects and thread messages are complete; only PII is replaced "
         "with `[TYPE]` placeholders (see *Redaction* below). Blank values are shown as `\"\" (empty)` and absent "
         "fields as `(field absent)` so the two are not confused.", "",
         "**Rider-authored text is untrusted input.** It is reproduced verbatim inside fenced blocks and is not "
         "acted upon.", "",
         "## Summary counts", "",
         f"- Ticket lines (non-blank): {ticket_nonblank_lines}; parsed: {len(parsed)}; unparseable: {len(tickets) - len(parsed)}",
         f"- `ticket_id` range: {min(ids) if ids else '-'} … {max(ids) if ids else '-'}; duplicate ids: {dup_ticket_ids or 'none'}",
         f"- `created_at` range: {created_ts[0] if created_ts else '-'} … {created_ts[-1] if created_ts else '-'}",
         f"- By channel: " + ", ".join(f"{k}: {v}" for k, v in sorted(channels.items())),
         f"- Undocumented fields present: {undocumented_ticket_fields or 'none'}", "",
         "| field | present on N tickets | non-empty on N tickets |", "|---|---|---|"]
    L += [f"| `{f}` | {field_presence[f]} | {field_nonempty[f]} |" for f in TICKET_FIELDS]
    L += ["", "## Index", "", "| ticket_id | channel | created_at | rider_id | booking_ref | claimed_amount_inr | subject | thread msgs |",
          "|---|---|---|---|---|---|---|---|"]
    for t in tickets_red:
        if "_parse_error" in t:
            L.append(f"| ⚠ line {t['_source_line']} unparseable | | | | | | | |")
            continue
        th = t.get("thread")
        L.append(f"| [{t['ticket_id']}](#{t['ticket_id'].lower()}) | {cell(t.get('channel'))} | {cell(t.get('created_at'))} | "
                 f"{cell(t.get('rider_id'))} | {cell(t.get('booking_ref'))} | {cell(t.get('claimed_amount_inr'))} | "
                 f"{cell(t.get('subject'))} | {len(th) if isinstance(th, list) else '-'} |")
    L += ["", "## Redaction", "",
          "Applied deterministically by regex plus this ticket's own `rider_name`/`contact` values. Replaced: "
          "`rider_name` → `[NAME]`, `contact` → `[CONTACT:email|phone]`; in free text: addresses (`Flat/House/Apt… <n>` "
          "to sentence end) → `[ADDRESS]`, emails → `[EMAIL]`, Indian/international phone numbers → `[PHONE]`, "
          "16-digit card numbers → `[CARD_NUMBER]`, 4-digit groups after *starts/ends (with)* → `[CARD_DIGITS]`, "
          "6-digit PIN codes → `[PIN_CODE]`, the rider's full name and name tokens of 3+ letters → `[NAME]`. "
          "Regex redaction is best-effort: names of *other* people, or PII in an unusual format, can slip through.", ""]
    L += ["---", ""]
    for t, c in zip(tickets_red, red_counts):
        L += render_ticket_block(t, c)
    (out_dir / "tickets.md").write_text("\n".join(L), encoding="utf-8")

    # ---------------- trips.md
    L = ["# Trips", "",
         f"Generated by `scripts/build_discovery.py` from `bundle/data/trips.csv` "
         f"(sha256 `{hashes_before['trips.csv'][:16]}…`). Do not edit by hand; re-run the script.", "",
         "Every CSV data row in source order; `row` is the 1-based data-row number (CSV line = row + 1). "
         "Rows are never merged or corrected: rows sharing a `booking_ref` are all listed.", "",
         "**Deviation** = actual − scheduled, in minutes. Positive = later than scheduled, negative = earlier. "
         "Computed from the full ISO-8601 timestamps with their offsets; `n/a` when a value is blank or unparseable.", "",
         "## Summary counts", "",
         f"- Data rows: {len(trips)}; header columns: {len(trip_header)}",
         f"- Header matches DATA_GUIDE columns exactly: {'yes' if trip_header == TRIP_FIELDS else 'no — ' + str(trip_header)}",
         f"- Distinct `booking_ref`: {len({t.get('booking_ref') for t in trips})}; "
         f"distinct `rider_id`: {len({t.get('rider_id') for t in trips})}; "
         f"distinct `route_id`: {len({t.get('route_id') for t in trips})}; "
         f"distinct `device_id`: {len({t.get('device_id') for t in trips})}",
         f"- `trip_date` values: {', '.join(trip_dates)}",
         f"- Rows sharing a `booking_ref`: " + ("; ".join(f"{b}: {', '.join(k)}" for b, k in mapping['duplicate_booking_ref_groups'].items()) or "none"),
         f"- Rows with any blank field: {sum(1 for t in trips if t['blank_fields'])}",
         ""]
    for col in ("boarding_scan", "refund_status"):
        vc = defaultdict(int)
        for t in trips:
            vc[show(t.get(col))] += 1
        L.append(f"- `{col}` values: " + ", ".join(f"{k}: {v}" for k, v in sorted(vc.items())))
    L += ["", "## All rows (times shown as HH:MM local; full timestamps below)", ""]
    L += trip_table_rows(trips)
    if mapping["duplicate_booking_ref_groups"]:
        L += ["", "## Rows sharing a booking_ref: field-by-field", ""]
        for b, keys in mapping["duplicate_booking_ref_groups"].items():
            rows = [t for t in trips if t["_trip_key"] in keys]
            L += [f"### {b}", "", "| field | " + " | ".join(t["_trip_key"] for t in rows) + " | differs |",
                  "|---|" + "---|" * len(rows) + "---|"]
            for f in TRIP_FIELDS:
                vals = [t.get(f) for t in rows]
                L.append(f"| `{f}` | " + " | ".join(cell(v) for v in vals) + f" | {'**yes**' if len(set(vals)) > 1 else ''} |")
            L.append("")
    L += ["", "## Row detail", ""]
    for t in trips:
        view = {"trip_key": t["_trip_key"], "source_line": t["_source_line"],
                "fields": {f: t.get(f) for f in TRIP_FIELDS if f in t},
                "extra_fields": {k: v for k, v in t.items() if k not in TRIP_FIELDS and not k.startswith("_")
                                 and k not in ("pickup", "dropoff", "blank_fields", "missing_columns")},
                "pickup_deviation_min": t["pickup"]["deviation_min"], "pickup_deviation_note": t["pickup"]["note"],
                "dropoff_deviation_min": t["dropoff"]["deviation_min"], "dropoff_deviation_note": t["dropoff"]["note"],
                "blank_fields": t["blank_fields"],
                "duplicate_booking_ref_rows": [k for k in mapping["duplicate_booking_ref_groups"].get(t.get("booking_ref"), [])
                                               if k != t["_trip_key"]]}
        L += render_trip_detail(view, "###")
    (out_dir / "trips.md").write_text("\n".join(L), encoding="utf-8")

    # ---------------- ticket-trip-map.md
    L = ["# Ticket ↔ trip map", "",
         "Generated by `scripts/build_discovery.py`. Each ticket (PII-redacted) followed by the trip rows that "
         "can be joined to it. Descriptive only: no classification, priority or ruling.", "",
         "## How matches are defined", "",
         "- **Exact booking match**: the ticket has a `booking_ref` and a `trips.csv` row has the same value. "
         "Every such row is listed, including duplicates.",
         "- **Rider-ID-only candidate**: a trip row with the ticket's `rider_id` that is *not* an exact booking match. "
         "**This is only a shared rider. It does not establish that the trip is the one the ticket is about.**",
         "- **Conflicting identifiers**: an exact booking match whose `rider_id` differs from the ticket's.",
         "- `ticket created_at − scheduled_pickup`: minutes between ticket creation and that trip's scheduled pickup "
         "(negative = ticket created before the scheduled pickup).",
         "- `route_name appears literally`: exact substring test of the trip's `route_name` against the ticket's "
         "subject and body. A literal string check, not a judgement of relevance.", "",
         "| match_type | meaning |", "|---|---|",
         "| `exact_booking_ref` | ticket `booking_ref` found in trips; rider ids agree |",
         "| `exact_booking_ref_with_rider_conflict` | ticket `booking_ref` found, but the trip row's `rider_id` differs |",
         "| `rider_id_only_candidates` | no booking match (none given, or not found); trips exist for the same `rider_id` |",
         "| `no_trip_found` | no booking match and no trips for this `rider_id` |", "",
         "## Overview", "",
         "| ticket_id | match_type | booking_ref_status | exact rows | rider-only candidates | conflicts | other tickets same rider |",
         "|---|---|---|---|---|---|---|"]
    for e in mapping["entries"]:
        if e["match_type"] == "ticket_unparseable":
            L.append(f"| ⚠ unparseable line {e['ticket']['_source_line']} | ticket_unparseable | | | | | |")
            continue
        L.append(f"| [{e['ticket_id']}](#{e['ticket_id'].lower()}) | `{e['match_type']}` | `{e['booking_ref_status']}` | "
                 f"{', '.join(v['trip_key'] for v in e['exact_booking_matches']) or '-'} | "
                 f"{', '.join(v['trip_key'] for v in e['rider_id_only_candidates']) or '-'} | "
                 f"{len(e['conflicting_identifiers']) or '-'} | {', '.join(e['other_tickets_same_rider']) or '-'} |")
    L += ["", "Match type counts: " + ", ".join(f"`{k}`: {v}" for k, v in sorted(match_counts.items())), "", "---", ""]
    for e, c in zip(mapping["entries"], red_counts):
        tk = e["ticket"]
        L += render_ticket_block(tk, c, "##")
        if e["match_type"] == "ticket_unparseable":
            continue
        L += [f"**match_type:** `{e['match_type']}` · **booking_ref_status:** `{e['booking_ref_status']}`", ""]
        if e["other_tickets_same_rider"]:
            L.append(f"Other tickets from the same `rider_id`: {', '.join(e['other_tickets_same_rider'])}")
        if e["other_tickets_same_booking_ref"]:
            L.append(f"Other tickets with the same `booking_ref`: {', '.join(e['other_tickets_same_booking_ref'])}")
        if e["other_tickets_same_rider"] or e["other_tickets_same_booking_ref"]:
            L.append("")
        L.append(f"### Exact booking_ref matches ({len(e['exact_booking_matches'])})")
        L.append("")
        if not e["exact_booking_matches"]:
            L += ["None." + ("" if e["booking_ref_status"] == "absent_on_ticket"
                             else f" Ticket `booking_ref` {tk.get('booking_ref')} does not appear in trips.csv."), ""]
        if e["conflicting_identifiers"]:
            L.append("⚠ **Conflicting identifiers:**")
            for cf in e["conflicting_identifiers"]:
                L.append(f"- {cf['trip_key']}: `{cf['field']}` ticket={cf['ticket_value']} trip={cf['trip_value']}")
            L.append("")
        if e["exact_match_fields_that_differ_between_rows"]:
            L += [f"⚠ **{len(e['exact_booking_matches'])} rows share this booking_ref; fields that differ:** "
                  + ", ".join(f"`{f}`" for f in e["exact_match_fields_that_differ_between_rows"]), ""]
        for v in e["exact_booking_matches"]:
            L += render_trip_detail(v)
        L.append(f"### Rider-ID-only candidates ({len(e['rider_id_only_candidates'])}): same rider, relationship to this ticket NOT established")
        L.append("")
        if not e["rider_id_only_candidates"]:
            L += ["None.", ""]
        for v in e["rider_id_only_candidates"]:
            L += render_trip_detail(v)
        L += ["---", ""]
    L += ["## Tickets with no trip found", ""]
    L += [f"- {x}" for x in mapping["unmatched_tickets"]] or ["None."]
    L += ["", "## Trips whose booking_ref is not on any ticket", "",
          "| trip_key | booking_ref | rider_id | route_name | trip_date | rider has a ticket elsewhere |",
          "|---|---|---|---|---|---|"]
    for t in mapping["trips_without_ticket_booking_ref"]:
        L.append(f"| {t['trip_key']} | {cell(t['booking_ref'])} | {cell(t['rider_id'])} | {cell(t['route_name'])} | "
                 f"{cell(t['trip_date'])} | {', '.join(t['tickets_for_this_rider']) or 'no'} |")
    (out_dir / "ticket-trip-map.md").write_text("\n".join(L), encoding="utf-8")

    # ---------------- ticket-trip-map.json
    def clean_ticket(tk):
        return {k: v for k, v in tk.items() if not k.startswith("_")} | {"source_line": tk.get("_source_line")}

    doc = {
        "generated_by": "scripts/build_discovery.py",
        "sources": {"tickets.jsonl": {"sha256": hashes_before["tickets.jsonl"], "nonblank_lines": ticket_nonblank_lines,
                                      "parsed": len(parsed)},
                    "trips.csv": {"sha256": hashes_before["trips.csv"], "data_rows": len(trips), "header": trip_header}},
        "conventions": {
            "deviation_min": "actual - scheduled in minutes; positive = later than scheduled; null when blank/unparseable",
            "ticket_created_minus_scheduled_pickup_min": "ticket created_at - trip scheduled_pickup; negative = created before",
            "rider_id_only_candidates": "share rider_id only; relationship to the ticket NOT established",
            "pii": "ticket rider_name/contact replaced; free text regex-redacted with [TYPE] placeholders (best-effort)",
            "match_types": ["exact_booking_ref", "exact_booking_ref_with_rider_conflict",
                            "rider_id_only_candidates", "no_trip_found", "ticket_unparseable"],
        },
        "counts": {"tickets": len(tickets), "trips": len(trips), "match_types": dict(match_counts),
                   "unmatched_tickets": len(mapping["unmatched_tickets"]),
                   "trips_without_ticket_booking_ref": len(mapping["trips_without_ticket_booking_ref"])},
        "tickets": [
            {**{k: v for k, v in e.items() if k != "ticket"},
             "ticket": clean_ticket(e["ticket"]), "redactions": c}
            for e, c in zip(mapping["entries"], red_counts)],
        "unmatched_tickets": mapping["unmatched_tickets"],
        "trips_without_ticket_booking_ref": mapping["trips_without_ticket_booking_ref"],
        "duplicate_booking_ref_groups": mapping["duplicate_booking_ref_groups"],
        "trips": [{"trip_key": t["_trip_key"], "source_line": t["_source_line"],
                   "fields": {f: t.get(f) for f in TRIP_FIELDS if f in t},
                   "pickup": t["pickup"], "dropoff": t["dropoff"], "blank_fields": t["blank_fields"]} for t in trips],
    }
    (out_dir / "ticket-trip-map.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")

    # ---------------- verification
    checks = []

    def check(name, ok, detail=""):
        checks.append((name, bool(ok), detail))

    outputs = {p: (out_dir / p).read_text(encoding="utf-8")
               for p in ("tickets.md", "trips.md", "ticket-trip-map.md", "ticket-trip-map.json")}
    check("tickets.jsonl: every non-blank line parsed", len(parsed) == ticket_nonblank_lines,
          f"{len(parsed)}/{ticket_nonblank_lines}; problems: {ticket_problems or 'none'}")
    check("ticket_id unique", not dup_ticket_ids, f"duplicates: {dup_ticket_ids or 'none'}")
    for name in ("tickets.md", "ticket-trip-map.md"):
        missing = [i for i in ids if f"\n## {i}\n" not in "\n" + outputs[name]]
        check(f"{name}: every ticket_id has its own section", not missing, f"missing: {missing or 'none'}")
    json_ids = [e["ticket"].get("ticket_id") for e in doc["tickets"]]
    check("ticket-trip-map.json: every ticket present exactly once", sorted(json_ids) == sorted(ids),
          f"{len(json_ids)} entries")
    raw_csv_rows = sum(1 for _ in csv.reader(trips_path.open(encoding="utf-8", newline=""))) - 1
    check("trips.csv: every data row loaded", len(trips) == raw_csv_rows, f"{len(trips)}/{raw_csv_rows}")
    missing_rows = [t["_trip_key"] for t in trips if f"### {t['_trip_key']} " not in outputs["trips.md"]]
    check("trips.md: every row has a detail section", not missing_rows, f"missing: {missing_rows or 'none'}")
    check("ticket-trip-map.json: every trip row present", len(doc["trips"]) == len(trips), f"{len(doc['trips'])}")
    # each trip is either referenced by a ticket booking_ref or listed as without-ticket
    referenced = {v["trip_key"] for e in doc["tickets"] for v in e.get("exact_booking_matches", [])}
    listed = {t["trip_key"] for t in mapping["trips_without_ticket_booking_ref"]}
    every = {t["_trip_key"] for t in trips}
    check("every trip row is either an exact match or listed as without-ticket",
          referenced | listed == every and not (referenced & listed),
          f"exact-matched {len(referenced)} + without-ticket {len(listed)} = {len(every)}")
    # bodies survive (after redaction) in full: compare redacted bodies in json vs md
    body_missing = [e["ticket"]["ticket_id"] for e in doc["tickets"]
                    if e["ticket"].get("body") and e["ticket"]["body"] not in outputs["tickets.md"]]
    check("tickets.md: every (redacted) body reproduced in full", not body_missing, f"missing: {body_missing or 'none'}")
    thread_msgs = sum(len(t.get("thread") or []) for t in parsed if isinstance(t.get("thread"), list))
    thread_rendered = outputs["tickets.md"].count(" at `")
    check("tickets.md: every thread message rendered", thread_msgs == thread_rendered,
          f"{thread_rendered}/{thread_msgs}")
    # PII: no original name / contact value appears in any output
    leaks = []
    for t in parsed:
        for f in PII_TICKET_FIELDS:
            v = t.get(f)
            if isinstance(v, str) and v.strip():
                for name, text in outputs.items():
                    if v.strip() in text:
                        leaks.append(f"{t['ticket_id']}.{f} in {name}")
    check("no original rider_name/contact value appears in any output", not leaks, f"leaks: {leaks or 'none'}")
    residual = []
    for label, pat in REDACTION_PATTERNS:
        if label in ("EMAIL", "PHONE"):
            for name, text in outputs.items():
                hits = [h for h in pat.findall(text)]
                if hits:
                    residual.append(f"{label} pattern in {name}: {len(hits)}")
    check("no email/phone pattern left in any output", not residual, f"{residual or 'none'}")
    hashes_after = {p.name: sha256(p) for p in (tickets_path, trips_path)}
    check("source files unchanged (sha256 before == after)", hashes_before == hashes_after,
          "; ".join(f"{k} {v[:16]}…" for k, v in hashes_after.items()))

    V = ["# Verification", "", "Written by `scripts/build_discovery.py` on every run. The script exits non-zero if any check fails.", "",
         "| check | result | detail |", "|---|---|---|"]
    V += [f"| {n} | {'PASS' if ok else '**FAIL**'} | {cell(d)} |" for n, ok, d in checks]
    V += ["", "## Source hashes", ""] + [f"- `{k}`: `{v}`" for k, v in hashes_after.items()]
    V += ["", "## Redactions per ticket", "", "| ticket_id | redactions |", "|---|---|"]
    for t, c in zip(tickets_red, red_counts):
        V.append(f"| {t.get('ticket_id', '?')} | {', '.join(f'{k}×{v}' for k, v in sorted(c.items()))} |")
    (out_dir / "VERIFICATION.md").write_text("\n".join(V) + "\n", encoding="utf-8")

    failed = [n for n, ok, _ in checks if not ok]
    for n, ok, d in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {n}  ({d})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
