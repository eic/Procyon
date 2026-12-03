"""The driver of the per-file steps: one generator-level file of a manifest in, one ``.npz`` file out.

A per-file step computes per-event arrays from one HepMC3 file, given the PDG codes of the plan's
beam lepton and beam hadron (``parameters.beam``). The driver reads the plan, verifies the file
against its manifest entry (``procyon.datasets.verified_url``), calls the step on the file where
it is, over XRootD, and writes the arrays it returns to ``--output``.
"""

from __future__ import annotations

import argparse
import pathlib
from collections.abc import Callable

import numpy as np
import yaml

from procyon import datasets
from procyon.pdg import PDG_ID


def per_file_main(
    description: str, compute: Callable[[str, int, int], dict[str, np.ndarray]], argv: list[str] | None = None
) -> int:
    """Run ``compute(location, lepton_pid, hadron_pid)`` on the file named on the command line."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--plan", type=pathlib.Path, required=True, help="the plan's analysis.yaml")
    parser.add_argument("--manifest", type=pathlib.Path, required=True, help="the manifest of the dataset")
    parser.add_argument("--name", required=True, help="the name of the file in the manifest")
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args(argv)

    beam = yaml.safe_load(args.plan.read_text(encoding="utf-8"))["parameters"]["beam"]
    location = datasets.verified_url(datasets.load_manifest(args.manifest), args.name)
    arrays = compute(location, PDG_ID[beam["lepton"]], PDG_ID[beam["hadron"]])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    np.savez(args.output, **arrays)
    return 0
