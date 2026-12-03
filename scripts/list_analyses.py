#!/usr/bin/env python3
"""List the implemented analyses with the container image each plan pins, as a CI job matrix.

    python3 scripts/list_analyses.py --plans plans

Prints one line, ``matrix=<JSON>``, for ``$GITHUB_OUTPUT``: a list of objects with the keys
``analysis`` (``<Area>/<AnalysisName>``), ``plan`` (the path of its ``analysis.yaml`` in the
plans checkout) and ``image`` (``<image>@<digest>``, never a tag). The analyses are the
directories under ``analyses/`` that hold a tracked ``Snakefile``.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import check_layout

ROOT = pathlib.Path(__file__).resolve().parents[1]


def matrix(root: pathlib.Path, plans: pathlib.Path) -> list[dict[str, str]]:
    config = check_layout.load_config(root)
    files = set(check_layout.tracked_files(root))
    found, _ = check_layout.analysis_dirs(sorted(files))
    entries = []
    for analysis in sorted(found):
        if f"analyses/{analysis}/Snakefile" not in files:
            continue
        plan_path = check_layout.find_plan(plans, config, analysis)
        if plan_path is None:
            raise SystemExit(f"error: no plan {analysis} in {plans}")
        container = yaml.safe_load(plan_path.read_text(encoding="utf-8"))["environment"]["container"]
        entries.append(
            {"analysis": analysis, "plan": plan_path.as_posix(), "image": f"{container['image']}@{container['digest']}"}
        )
    return entries


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plans", type=pathlib.Path, required=True, help="checkout of the plans repository")
    parser.add_argument("--root", type=pathlib.Path, default=ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    print("matrix=" + json.dumps(matrix(args.root, args.plans), separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
