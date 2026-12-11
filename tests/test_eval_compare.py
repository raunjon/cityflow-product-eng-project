"""eval/compare.py: a safety property getting worse is a regression even when no label disagreement
changes (Codex review of PR #14). Synthetic result files only."""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("compare", ROOT / "eval" / "compare.py")
compare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compare)


def result(run_id: str) -> dict:
    def ticket(priority="P3"):
        return {"label": {"priority": priority}, "differences": [],
                "system": {"priority": priority, "reasons": [], "intent": "other", "references_prior_contact": False,
                           "ongoing": None, "billing_dispute": False, "automation_resolution": "HANDED_TO_HUMAN"}}
    per = {c: {"precision": 1.0, "recall": 1.0, "f1": 1.0} for c in ("P1", "P2", "P3")}
    return {"provenance": {"run_id": run_id, "labels": {"sha256": "ab" * 32}},
            "priority": {"exact_match": 3, "labelled": 3, "p1_false_negatives": [], "p1_false_positives": [],
                         "per_class": per},
            "automation": {"disagreements": ["TCK-S-1"], "unsafe_auto_responses": []},
            "failures": {"unassessed": [], "extraction_failed": [], "claim_extraction_failed": []},
            "linking": {"labelled_pairs": [], "system_links_not_labelled": []},
            "disagreements_by_field": {}, "refunds": {"tickets": {}},
            "tickets": {"TCK-S-1": ticket(), "TCK-S-2": ticket(), "TCK-S-3": ticket()}}


def test_new_unsafe_reply_and_new_failures_are_regressions(tmp_path, monkeypatch):
    before = result("before")
    after = copy.deepcopy(before)
    after["provenance"]["run_id"] = "after"
    # TCK-S-1's eligibility already disagreed with its label: no new label disagreement appears.
    after["tickets"]["TCK-S-1"]["system"]["automation_resolution"] = "AUTO_RESPONDED"
    after["automation"]["unsafe_auto_responses"] = ["TCK-S-1"]
    after["failures"]["extraction_failed"] = ["TCK-S-2"]
    after["failures"]["claim_extraction_failed"] = ["TCK-S-3"]
    for ref, r in (("b", before), ("a", after)):
        (tmp_path / "eval" / "results" / ref).mkdir(parents=True)
        (tmp_path / "eval" / "results" / ref / "results.json").write_text(json.dumps(r))
    monkeypatch.setattr(compare, "ROOT", tmp_path)
    compare.main("b", "a")
    text = (tmp_path / "eval" / "results" / "a" / "comparison.md").read_text()
    regressions = text.split("## Regressions")[1].split("## Improvements")[0]
    assert "| TCK-S-1 | new unsafe automatic response |" in regressions
    assert "| TCK-S-2 | new extraction failure |" in regressions
    assert "| TCK-S-3 | new claim extraction failure |" in regressions


def test_a_labelled_pair_that_becomes_wrong_is_a_regression(tmp_path, monkeypatch):
    before = result("before")
    pair = {"pair": ["TCK-S-2", "TCK-S-1"], "expected": "same_incident", "actual_judgement": "same_incident",
            "grouped_into_one_incident": True, "correct": True}
    before["linking"]["labelled_pairs"] = [pair, {**pair, "pair": ["TCK-S-3", "TCK-S-1"], "correct": False,
                                                  "actual_judgement": "uncertain"}]
    after = copy.deepcopy(before)
    after["provenance"]["run_id"] = "after"
    after["linking"]["labelled_pairs"][0].update(actual_judgement="uncertain", correct=False)  # grouping unchanged
    after["linking"]["labelled_pairs"][1].update(actual_judgement="same_incident", correct=True)
    for ref, r in (("b", before), ("a", after)):
        (tmp_path / "eval" / "results" / ref).mkdir(parents=True)
        (tmp_path / "eval" / "results" / ref / "results.json").write_text(json.dumps(r))
    monkeypatch.setattr(compare, "ROOT", tmp_path)
    compare.main("b", "a")
    text = (tmp_path / "eval" / "results" / "a" / "comparison.md").read_text()
    regressions = text.split("## Regressions")[1].split("## Improvements")[0]
    improvements = text.split("## Improvements")[1].split("## Other changes")[0]
    assert "| TCK-S-2 ↔ TCK-S-1 | labelled incident pair | same_incident | same_incident | uncertain |" in regressions
    assert "| TCK-S-3 ↔ TCK-S-1 | labelled incident pair | same_incident | uncertain | same_incident |" in improvements
