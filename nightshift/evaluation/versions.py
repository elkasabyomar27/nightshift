"""Runs an older responder on today's scenarios, for a fair side-by-side comparison.

The old ``responder`` package, weights included, is taken from git and placed next to today's
simulator and scoring code in a temporary folder. Nothing in the project is changed.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from nightshift.evaluation.simulate import Run

ROOT = Path(__file__).resolve().parents[2]
VERSION_1 = "b6942b1"
VERSION_2 = "cb2f7fb"
VERSIONS = {"v1": VERSION_1, "v2": VERSION_2}


def run_old(split: str, seed: int | None = None, commit: str = VERSION_1) -> list[Run]:
    """Every scenario of a split, handled by the responder as it was at ``commit``."""
    with tempfile.TemporaryDirectory(prefix="nightshift-old-") as folder:
        tree = Path(folder)
        package = tree / "nightshift"
        skip = shutil.ignore_patterns("responder", "web", "__pycache__")
        shutil.copytree(ROOT / "nightshift", package, ignore=skip)
        packed = subprocess.run(
            ["git", "archive", commit, "nightshift/responder"],
            cwd=ROOT, capture_output=True, check=True,
        ).stdout  # fmt: skip
        with tarfile.open(fileobj=io.BytesIO(packed)) as archive:
            archive.extractall(tree, filter="data")
        out = tree / "runs.json"
        subprocess.run(
            [sys.executable, "-m", "nightshift.evaluation.versions", split, str(seed or ""), str(out)],
            cwd=tree, env=os.environ | {"PYTHONPATH": str(tree)}, check=True,
        )  # fmt: skip
        return [_load(row) for row in json.loads(out.read_text(encoding="utf-8"))]


def _load(row: dict[str, object]) -> Run:
    run = Run(**row)  # type: ignore[arg-type]
    run.truth = [(c, k) for c, k in run.truth]  # JSON has no tuples
    run.ranking = [(c, k, p) for c, k, p in run.ranking]
    run.alternatives = {n: [(c, k) for c, k in g] for n, g in run.alternatives.items()}
    return run


def _child() -> None:
    from dataclasses import asdict

    from nightshift.evaluation.parallel import run_all
    from nightshift.evaluation.scenarios import build
    from nightshift.evaluation.simulate import run_scenario

    split, seed, out = sys.argv[1:4]
    assert Path(__file__).resolve().is_relative_to(Path.cwd().resolve()), "wrong copy imported"
    runs = run_all(run_scenario, build(split, int(seed) if seed else None))  # type: ignore[arg-type]
    Path(out).write_text(json.dumps([asdict(r) for r in runs]), encoding="utf-8")


if __name__ == "__main__":
    _child()
