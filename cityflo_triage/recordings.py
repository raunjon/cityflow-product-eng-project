"""Where recorded model outputs live, by prompt version (docs/fixes-plan.md).

The baseline recordings (extract/v1 with its relationship judgements, and claims/v1) keep their
original paths in runs/ and are frozen: the evaluation baseline (tag eval-baseline-v1) was measured
on them. Any other prompt version records into its own folder, runs/recordings/<version>/, so a new
prompt never overwrites or displaces an earlier recording. Relationship judgements are kept with the
extraction version, because the candidate pairs they judge depend on the extracted facts."""
from __future__ import annotations

from pathlib import Path

BASELINE = {"extract/v1": ("extractions.jsonl", "judgements.jsonl"), "claims/v1": ("claims.jsonl",)}


class FrozenRecording(RuntimeError):
    pass


def _folder(runs_dir: Path, version: str) -> Path:
    return runs_dir if version in BASELINE else runs_dir / "recordings" / version.replace("/", "-")


def paths(runs_dir: Path, extract: str | None = None, claims: str | None = None) -> dict[str, Path]:
    if extract is None or claims is None:
        from .extraction import PROMPT_VERSION
        from .refunds.claims import CLAIM_PROMPT_VERSION
        extract, claims = extract or PROMPT_VERSION, claims or CLAIM_PROMPT_VERSION
    return {"extractions": _folder(runs_dir, extract) / "extractions.jsonl",
            "judgements": _folder(runs_dir, extract) / "judgements.jsonl",
            "claims": _folder(runs_dir, claims) / "claims.jsonl"}


def prepare_live(targets: dict[str, Path], only: tuple[str, ...] | None = None) -> None:
    """Before a live run writes `targets` (or the `only` kinds): refuse a baseline file; keep an
    existing recording of the same version as .previous.jsonl; create the folder."""
    chosen = {k: p for k, p in targets.items() if only is None or k in only}
    frozen = [str(p) for p in chosen.values() if p.parent.parent.name != "recordings"]
    if frozen:
        raise FrozenRecording(f"baseline recordings are frozen; bump the prompt version to record anew: {frozen}")
    for p in chosen.values():
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            p.rename(p.with_suffix(".previous.jsonl"))
