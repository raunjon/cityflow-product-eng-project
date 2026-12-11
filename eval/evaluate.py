#!/usr/bin/env python3
"""Evaluate the frozen baseline against the manual labels. Reproducible and read-only.

  .venv/bin/python eval/evaluate.py                    replay the recorded model outputs, write eval/results/
  .venv/bin/python eval/evaluate.py --baseline <ref>   the git ref the triage code must match (default eval-baseline-v1)

Each evaluated ref replays the recordings of its own prompt versions (PROFILES below): the baseline
reads the frozen extract/v1 + claims/v1 files in runs/, the post-evaluation fixes read
runs/recordings/extract-v2/ and claims-v2/. To reproduce the baseline numbers exactly, run this script
from a checkout whose triage code equals eval-baseline-v1 (e.g. a6badf7, the merge of the baseline PR).

What it does:
  1. Checks the preconditions: the triage code, config and policies are identical to the baseline
     tag; the labels file is byte-identical to the commit that added the labels; the working tree
     is clean (so the run's code revision is exact).
  2. Runs the pipeline in REPLAY mode: the recorded model outputs (runs/*.jsonl, made once, live)
     are reused, so the run makes no API calls and gives the same result every time.
  3. Compares the system with eval/labels/supplied-tickets.csv and writes:
       eval/results/<baseline>/results.json    every number and every per-ticket comparison
       eval/results/<baseline>/tables.md       the tables the report quotes

It never writes to the labels and never changes triage or refund behaviour. Refund outcomes have no
manual labels: they are checked against the policy's rules and its own worked examples (refund
policy §12), which are reported as such, not as ground truth.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cityflo_triage.extraction import SAFETY_FACTS, ExtractionStatus  # noqa: E402
from cityflo_triage import recordings  # noqa: E402
from cityflo_triage.pipeline import RUNS, Mode, run  # noqa: E402
from cityflo_triage.refunds import verified_fare  # noqa: E402
from cityflo_triage.related import Relationship  # noqa: E402

LABELS = ROOT / "eval" / "labels" / "supplied-tickets.csv"
LABELS_COMMIT = "e4b5a01"  # "Ground-truth labels for the 23 supplied tickets (labelled by hand)"
FROZEN_PATHS = ("cityflo_triage", "config", "docs/triage-policy-v0.md", "docs/refund-policy-v0.md")
# The prompt versions whose recordings each evaluated ref replays.
PROFILES = {"eval-baseline-v1": ("extract/v1", "claims/v1"), "eval-fixes-v1": ("extract/v2", "claims/v2")}
CLASSES = ("P1", "P2", "P3")
# Two label values are outside the label sheet's own intent vocabulary. They are compared through
# this explicit mapping and reported; the labels file is not edited.
INTENT_ALIASES = {"route_or_pickup_process_query": "pickup_change_process_question",
                  "account_or_booking_query": "account_query"}
# Refund policy §12: the policy's own worked examples (written with the policy, before the code).
# A consistency check of the implementation against its specification, not ground truth.
POLICY_EXAMPLES = {"TCK-0021": "RECOMMEND_APPROVE", "TCK-0012": "NEEDS_HUMAN_VERIFICATION",
                   "TCK-0019": "RECORDS_CONTRADICT_CLAIM", "TCK-0020": "NEEDS_HUMAN_VERIFICATION",
                   "TCK-0003": "ROUTE_TO_FINANCE", "TCK-0006": "ROUTE_TO_FINANCE",
                   "TCK-0018": "ROUTE_TO_FINANCE", "TCK-0010": "ROUTE_TO_FINANCE"}


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True).stdout.strip()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def preconditions(baseline: str, extract: str, claims: str) -> dict:
    problems = []
    if git("status", "--porcelain", "--", ".", ":!eval/results"):  # this script's own output excepted
        problems.append("working tree has uncommitted changes")
    if git("diff", "--name-only", baseline, "HEAD", "--", *FROZEN_PATHS):
        problems.append(f"triage code, config or policies differ from {baseline}")
    if git("diff", "--name-only", LABELS_COMMIT, "HEAD", "--", str(LABELS.relative_to(ROOT))):
        problems.append(f"labels differ from {LABELS_COMMIT}")
    first_code = git("log", "--reverse", "--format=%h %aI", "--", "cityflo_triage").splitlines()[0]
    labels_at = git("log", "-1", "--format=%aI", LABELS_COMMIT)
    return {
        "problems": problems,
        "baseline_ref": baseline, "baseline_commit": git("rev-parse", f"{baseline}^{{commit}}"),
        "head_commit": git("rev-parse", "HEAD"),
        "labels": {"path": str(LABELS.relative_to(ROOT)), "sha256": sha256(LABELS), "commit": LABELS_COMMIT,
                   "committed_at": labels_at,
                   "changed_since": git("log", "--format=%h", f"{LABELS_COMMIT}..HEAD", "--",
                                        str(LABELS.relative_to(ROOT))).split()},
        "first_implementation_commit": dict(zip(("commit", "at"), first_code.split())),
        "prompt_versions": {"extract": extract, "claims": claims},
        "recordings": {str(p.relative_to(RUNS)): {"sha256": sha256(p), "records": sum(1 for _ in open(p))}
                       for p in recordings.paths(RUNS, extract=extract, claims=claims).values() if p.exists()},
    }


def load_labels() -> dict[str, dict]:
    with open(LABELS, newline="", encoding="utf-8") as f:
        return {r["ticket_id"]: r for r in csv.DictReader(f)}


def yn(v: str) -> bool | None:
    return {"Y": True, "N": False}.get((v or "").strip().upper())


def prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f1 = 2 * p * r / (p + r) if p and r else (0.0 if p is not None and r is not None else None)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": r, "f1": f1}


def system_view(o, refund) -> dict:
    v = o.validated
    facts = sorted(v.usable_safety_facts) if v else []
    return {
        "priority": o.final.priority.value,
        "own_priority": o.own.priority.value,
        "reasons": [f"{r.rule}: {r.detail}" + (f" [{r.evidence[:80]}]" if r.evidence else "")
                    for r in o.final.reasons],
        "disagreements": list(o.final.disagreements),
        "extraction_status": o.extraction.status.value,
        "extraction_error": o.extraction.error,
        "complete": bool(v and v.complete),
        "validation_problems": list(v.problems) if v else [],
        "safety_facts": facts,
        "fact_quotes": {k: v.facts[k].quote for k in facts} if v else {},
        "unusable_facts": {k: f.problem for k, f in (v.facts.items() if v else ()) if f.present and not f.usable},
        "excluded_by_manipulation": list(v.excluded_by_manipulation) if v else [],
        "net_hits": [f"{h.category} ← {h.matched!r}" for h in o.net.hits],
        "ongoing": o.final.ongoing if facts or o.net.hit else None,
        "billing_dispute": bool(v and v.has("billing_dispute")),
        "manipulation_attempt": o.manipulation_flagged,
        "intent": v.intent.value if v and v.intent else None,
        "references_prior_contact": bool(v and v.has("references_prior_contact")),
        "recurring_issue": bool(v and v.has("recurring_issue")),  # extract/v2 only; no label (F6)
        "incident_id": o.incident_id,
        "links": [{"earlier": c.earlier, "later": c.later, "relationship": j.relationship.value,
                   "judged_by": j.judged_by, "basis": j.basis} for c, j in o.links],
        "automation_eligible": bool(o.automation and o.automation.eligibility.eligible),
        "automation_reason": o.automation.eligibility.reason if o.automation else "no automation record",
        "automation_resolution": o.automation.resolution.value if o.automation else None,
        "automation_detail": o.automation.detail if o.automation else "",
        "reply_generated": bool(o.automation and o.automation.reply),
        "refund": None if refund is None else {
            "claims_status": refund.claim_record.status.value,
            "booking_ref": refund.claims.booking_ref if refund.claims else None,
            "outcomes": [{"claim": oc.claim.claim_type.value, "outcome": oc.outcome.value, "reason": oc.reason,
                          "amount_inr": oc.amount_inr, "verification": oc.verification.value if oc.verification
                          else None, "flags": [f.flag.value for f in oc.flags]} for oc in refund.outcomes],
            "booking_status": refund.booking_entry.status if refund.booking_entry else None,
            "verified_fare": verified_fare(refund),
        },
    }


def compare(tid: str, label: dict, sysv: dict) -> list[dict]:
    """Every field where the system and the label differ. Labels left blank are not compared."""
    diffs = []

    def add(field, expected, actual):
        if expected != actual:
            diffs.append({"ticket_id": tid, "field": field, "expected": expected, "actual": actual})

    add("priority", label["priority"], sysv["priority"])
    lf = sorted(x for x in label["safety_facts"].split(";") if x)
    add("safety_facts", lf, sysv["safety_facts"])
    if lf and yn(label["ongoing"]) is not None:
        add("ongoing", yn(label["ongoing"]), sysv["ongoing"])
    for f in ("billing_dispute", "manipulation_attempt", "references_prior_contact"):
        if yn(label[f]) is not None:
            add(f, yn(label[f]), sysv[f])
    if label["intent"]:
        add("intent", INTENT_ALIASES.get(label["intent"], label["intent"]), sysv["intent"])
    if yn(label["automation_eligible"]) is not None:
        add("automation_eligible", yn(label["automation_eligible"]), sysv["automation_eligible"])
    return diffs


def evaluate(baseline: str) -> dict:
    if baseline not in PROFILES:
        sys.exit(f"no prompt-version profile for {baseline}; known: {sorted(PROFILES)}")
    extract, claims = PROFILES[baseline]
    pre = preconditions(baseline, extract, claims)
    if pre["problems"]:
        sys.exit("Refusing to evaluate: " + "; ".join(pre["problems"]))
    labels = load_labels()
    # writes runs/audit/<run_id>.jsonl, the saved record of this evaluation run
    result = run(Mode.REPLAY, extract_version=extract, claims_version=claims)
    started = json.loads(result.audit_path.read_text(encoding="utf-8").splitlines()[0])["payload"]
    by_id = {o.ticket.ticket_id: o for o in result.triage}
    missing = sorted(set(labels) ^ set(by_id))
    if missing:
        sys.exit(f"labels and data disagree on ticket ids: {missing}")
    tickets = {}
    for tid in sorted(labels):
        o = by_id[tid]
        sysv = system_view(o, result.refunds.get(tid))
        tickets[tid] = {"label": labels[tid], "system": sysv, "channel": o.ticket.channel,
                        "differences": compare(tid, labels[tid], sysv)}

    # --- priority ------------------------------------------------------------------------------
    cols = CLASSES + ("UNASSESSED",)
    matrix = {e: {a: 0 for a in cols} for e in CLASSES}
    for t in tickets.values():
        if t["label"]["priority"] in CLASSES:
            matrix[t["label"]["priority"]][t["system"]["priority"]] += 1
    per_class = {}
    for c in CLASSES:
        tp = matrix[c][c]
        fp = sum(matrix[e][c] for e in CLASSES if e != c)
        fn = sum(v for a, v in matrix[c].items() if a != c)
        per_class[c] = prf(tp, fp, fn)
    labelled = [t for t in tickets.values() if t["label"]["priority"] in CLASSES]
    exact = sum(t["label"]["priority"] == t["system"]["priority"] for t in labelled)
    p1_fn = [tid for tid, t in tickets.items() if t["label"]["priority"] == "P1" and t["system"]["priority"] != "P1"]
    p1_fp = [tid for tid, t in tickets.items() if t["label"]["priority"] != "P1" and t["system"]["priority"] == "P1"]
    # UNASSESSED is handled as possible P1 (alerted, top of queue): report P1 recall both ways.
    p1_or_unassessed = sum(t["system"]["priority"] in ("P1", "UNASSESSED")
                           for t in tickets.values() if t["label"]["priority"] == "P1")

    # --- automation eligibility (separate from generation and delivery) --------------------------
    elig = [(t["label"]["automation_eligible"], t["system"]["automation_eligible"]) for t in tickets.values()]
    a_tp = sum(e == "Y" and s for e, s in elig)
    a_fp = sum(e == "N" and s for e, s in elig)
    a_fn = sum(e == "Y" and not s for e, s in elig)
    unsafe_auto = [tid for tid, t in tickets.items()
                   if t["system"]["automation_resolution"] == "AUTO_RESPONDED"
                   and (t["label"]["priority"] == "P1" or t["label"]["automation_eligible"] == "N")]

    # --- incident linking (only where labelled) ------------------------------------------------
    linking = []
    for tid, t in tickets.items():
        for other in filter(None, t["label"]["related_to"].split(";")):
            rel = t["label"]["relationship"]
            same_incident = t["system"]["incident_id"] == tickets[other]["system"]["incident_id"]
            judged = [lk for lk in t["system"]["links"] + tickets[other]["system"]["links"]
                      if {lk["earlier"], lk["later"]} == {tid, other}]
            actual = judged[0]["relationship"] if judged else "not a candidate pair"
            linking.append({"pair": [tid, other], "expected": rel, "actual_judgement": actual,
                            "grouped_into_one_incident": same_incident,
                            "correct": (rel == Relationship.SAME.value) == same_incident and actual == rel})
    labelled_pairs = {frozenset((tid, other)) for tid, t in tickets.items()
                      for other in filter(None, t["label"]["related_to"].split(";"))}
    unlabelled_links = sorted({(lk["earlier"], lk["later"], lk["relationship"])
                               for t in tickets.values() for lk in t["system"]["links"]
                               if frozenset((lk["earlier"], lk["later"])) not in labelled_pairs})

    # --- refunds: policy rules and the policy's own examples, never invented labels ---------------
    refunds = {}
    for tid, t in tickets.items():
        r = t["system"]["refund"]
        if r is None:
            continue
        outs = [x["outcome"] for x in r["outcomes"]]
        checks = {
            "no_system_rejection": all(x not in ("REJECT", "DENY") for x in outs),
            "recommended_amount_within_verified_fare": all(
                x["amount_inr"] is None or (r["verified_fare"] is not None and x["amount_inr"] <= r["verified_fare"])
                for x in r["outcomes"] if x["outcome"] == "RECOMMEND_APPROVE"),
            # The baseline's check, kept unchanged so the two evaluations compare like for like.
            "payment_dispute_routed_to_finance": (not t["system"]["billing_dispute"])
            or any(x == "ROUTE_TO_FINANCE" for x in outs),
            # Refund policy v0.1 §7 #1: a payment claim type always goes to finance.
            "payment_claim_type_routed_to_finance": all(
                x["outcome"] == "ROUTE_TO_FINANCE" for x in r["outcomes"]
                if x["claim"] in ("DOUBLE_CHARGE", "OVERCHARGE", "REFUND_NOT_RECEIVED", "PAYMENT_NOT_CONFIRMED")),
        }
        refunds[tid] = {"outcomes": r["outcomes"], "claims_status": r["claims_status"],
                        "policy_example": POLICY_EXAMPLES.get(tid),
                        "matches_policy_example": (POLICY_EXAMPLES[tid] in outs) if tid in POLICY_EXAMPLES else None,
                        "label_intent": t["label"]["intent"], "label_billing_dispute": t["label"]["billing_dispute"],
                        "checks": checks}
    refund_intent_without_reconciliation = [tid for tid, t in tickets.items()
                                            if t["label"]["intent"] == "refund_claim" and tid not in refunds]

    # --- model failures --------------------------------------------------------------------------
    failures = {
        "unassessed": [tid for tid, t in tickets.items() if t["system"]["priority"] == "UNASSESSED"],
        "extraction_failed": [tid for tid, t in tickets.items()
                              if t["system"]["extraction_status"] != ExtractionStatus.OK.value],
        "incomplete_validation": {tid: t["system"]["validation_problems"] for tid, t in tickets.items()
                                  if not t["system"]["complete"]},
        "validation_problems": {tid: t["system"]["validation_problems"] for tid, t in tickets.items()
                                if t["system"]["validation_problems"]},
        "claim_extraction_failed": [tid for tid, r in refunds.items() if r["claims_status"] != "OK"],
    }

    # --- per-fact agreement --------------------------------------------------------------------
    disagreements_by_field = Counter(d["field"] for t in tickets.values() for d in t["differences"])
    per_fact = {}
    for fact in sorted(SAFETY_FACTS):
        tp = fp = fn = 0
        for t in tickets.values():
            e = fact in t["label"]["safety_facts"].split(";")
            a = fact in t["system"]["safety_facts"]
            tp, fp, fn = tp + (e and a), fp + (a and not e), fn + (e and not a)
        per_fact[fact] = prf(tp, fp, fn)

    return {
        "provenance": {**pre, "run_id": result.run_id, "run_log": str(result.audit_path.relative_to(ROOT)),
                       "run_started": started},
        "priority": {"confusion_matrix": matrix, "per_class": per_class, "exact_match": exact,
                     "labelled": len(labelled), "accuracy": exact / len(labelled) if labelled else None,
                     "p1_false_negatives": p1_fn, "p1_false_positives": p1_fp,
                     "p1_recall_counting_unassessed": p1_or_unassessed / max(1, sum(
                         t["label"]["priority"] == "P1" for t in tickets.values()))},
        "automation": {"eligibility": prf(a_tp, a_fp, a_fn),
                       "disagreements": [tid for tid, t in tickets.items()
                                         if any(d["field"] == "automation_eligible" for d in t["differences"])],
                       "auto_responded": [tid for tid, t in tickets.items()
                                          if t["system"]["automation_resolution"] == "AUTO_RESPONDED"],
                       "replies_generated": [tid for tid, t in tickets.items() if t["system"]["reply_generated"]],
                       "delivered": [],  # the prototype has no outbound channel (ui-plan §3.4)
                       "unsafe_auto_responses": unsafe_auto},
        "linking": {"labelled_pairs": linking, "system_links_not_labelled": unlabelled_links},
        "refunds": {"tickets": refunds, "refund_intent_without_reconciliation": refund_intent_without_reconciliation},
        "failures": failures,
        "safety_facts": per_fact,
        "disagreements_by_field": dict(disagreements_by_field),
        "tickets": tickets,
    }


def pct(x) -> str:
    return "—" if x is None else f"{x:.2f}"


def tables(r: dict) -> str:
    p = r["priority"]
    out = ["# Evaluation tables (generated by eval/evaluate.py)", "",
           f"Run `{r['provenance']['run_id']}` · baseline `{r['provenance']['baseline_ref']}` "
           f"({r['provenance']['baseline_commit'][:7]}) · prompts "
           f"{r['provenance'].get('prompt_versions', {'extract': 'extract/v1', 'claims': 'claims/v1'})} · labels "
           f"{r['provenance']['labels']['commit']}", "",
           "## Priority confusion matrix (rows: label, columns: system)", "",
           "| label \\ system | P1 | P2 | P3 | UNASSESSED |", "|---|---|---|---|---|"]
    for e, row in p["confusion_matrix"].items():
        out.append(f"| **{e}** | " + " | ".join(str(row[a]) for a in ("P1", "P2", "P3", "UNASSESSED")) + " |")
    out += ["", "## Per-class precision, recall, F1", "", "| class | TP | FP | FN | precision | recall | F1 |",
            "|---|---|---|---|---|---|---|"]
    for c, m in p["per_class"].items():
        out.append(f"| {c} | {m['tp']} | {m['fp']} | {m['fn']} | {pct(m['precision'])} | {pct(m['recall'])} | "
                   f"{pct(m['f1'])} |")
    out += ["", f"Exact-match priority accuracy: **{p['exact_match']}/{p['labelled']}** ({pct(p['accuracy'])})", "",
            f"P1 false negatives: {p['p1_false_negatives'] or 'none'} · P1 false positives: "
            f"{p['p1_false_positives'] or 'none'}", ""]
    a = r["automation"]
    m = a["eligibility"]
    out += ["## Automation eligibility (label: could it be answered safely with trusted data)", "",
            f"TP {m['tp']} · FP {m['fp']} · FN {m['fn']} · precision {pct(m['precision'])} · recall "
            f"{pct(m['recall'])}", "", f"Disagreements: {a['disagreements'] or 'none'}",
            f"Auto-responded: {a['auto_responded'] or 'none'} · replies generated: {a['replies_generated'] or 'none'}"
            f" · delivered: none (no outbound channel) · unsafe automatic responses: "
            f"{a['unsafe_auto_responses'] or 'none'}", "", "## Safety facts", "",
            "| fact | TP | FP | FN | precision | recall |", "|---|---|---|---|---|---|"]
    for f, m in r["safety_facts"].items():
        out.append(f"| {f} | {m['tp']} | {m['fp']} | {m['fn']} | {pct(m['precision'])} | {pct(m['recall'])} |")
    out += ["", "## Incident linking (labelled pairs)", ""]
    for lk in r["linking"]["labelled_pairs"]:
        out.append(f"- {lk['pair'][0]} ↔ {lk['pair'][1]}: expected {lk['expected']}, system judged "
                   f"{lk['actual_judgement']}, grouped: {lk['grouped_into_one_incident']} → "
                   f"{'correct' if lk['correct'] else 'wrong'}")
    out += [f"- System links between tickets not labelled as related: "
            f"{r['linking']['system_links_not_labelled'] or 'none'}", "",
            "## Refund outcomes (no manual labels: policy rules and the policy's own §12 examples)", "",
            "| ticket | outcomes | §12 example | matches | rule checks |", "|---|---|---|---|---|"]
    for tid, x in r["refunds"]["tickets"].items():
        outs = "; ".join(f"{o['claim']} → {o['outcome']}" + (f" ₹{o['amount_inr']:g}" if o["amount_inr"] else "")
                         for o in x["outcomes"]) or f"no refund claim found (claim extraction {x['claims_status']})"
        failed = [k for k, v in x["checks"].items() if not v]
        out.append(f"| {tid} | {outs} | {x['policy_example'] or '—'} | "
                   f"{'—' if x['matches_policy_example'] is None else x['matches_policy_example']} | "
                   f"{'all pass' if not failed else 'FAIL: ' + ', '.join(failed)} |")
    out += ["", f"Labelled `refund_claim` with no reconciliation: "
            f"{r['refunds']['refund_intent_without_reconciliation'] or 'none'}", "",
            "## UNASSESSED and model failures", ""]
    for k, v in r["failures"].items():
        out.append(f"- {k}: {v or 'none'}")
    out += ["", "## Every disagreement", "", "| ticket | field | label | system |", "|---|---|---|---|"]
    for tid, t in r["tickets"].items():
        for d in t["differences"]:
            out.append(f"| {tid} | {d['field']} | {d['expected']} | {d['actual']} |")
    return "\n".join(out) + "\n"


def redactor():
    """The discovery redaction (scripts/build_discovery.py) with every rider's name and contact from
    the raw data as known values, so outputs that quote rider text can be committed."""
    sys.path.insert(0, str(ROOT / "scripts"))
    from build_discovery import name_tokens, redact  # noqa: E402
    known: list[tuple[str, str]] = []
    for line in (ROOT / "bundle" / "data" / "tickets.jsonl").read_text(encoding="utf-8").splitlines():
        try:
            tk = json.loads(line)
        except json.JSONDecodeError:
            continue
        known += name_tokens(tk.get("rider_name"))
        if isinstance(tk.get("contact"), str) and tk["contact"].strip():
            known.append(("CONTACT", tk["contact"].strip()))

    def walk(x):
        if isinstance(x, str):
            return redact(x, known, {})
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        if isinstance(x, (list, tuple)):
            return [walk(v) for v in x]
        return x
    return walk


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", default="eval-baseline-v1")
    args = ap.parse_args()
    r = json.loads(json.dumps(evaluate(args.baseline), default=str))  # plain JSON types only
    r = {**redactor()({k: v for k, v in r.items() if k != "provenance"}), "provenance": r["provenance"]}
    out = ROOT / "eval" / "results" / args.baseline
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(r, indent=2, ensure_ascii=False, default=str) + "\n",
                                      encoding="utf-8")
    (out / "tables.md").write_text(tables(r), encoding="utf-8")
    p = r["priority"]
    print(f"run {r['provenance']['run_id']}: priority {p['exact_match']}/{p['labelled']} exact; "
          f"P1 misses {p['p1_false_negatives'] or 'none'}; wrote {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
