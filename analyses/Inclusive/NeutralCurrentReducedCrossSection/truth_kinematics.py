"""Truth-level x, Q² and y of every event of one generator-level file (target T0.1).

Implements convention 1 of the plan for HepMC3 events: the invariants of the project
conventions, from the beam electron, the beam proton and the scattered electron of the event
record, with the beams taken event by event and the scattered electron reached through the
parent-daughter links. The output is an ``.npz`` file with the arrays ``Q2`` (GeV²), ``x`` and
``y``, one element per event, in the order of the file.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

import numpy as np
import yaml

from procyon import datasets, hepmc3
from procyon.kinematics import inclusive_invariants
from procyon.pdg import PDG_ID


def kinematics_of_file(path: str, lepton_pid: int, hadron_pid: int) -> dict[str, np.ndarray]:
    """The arrays ``Q2``, ``x`` and ``y`` of all events of a HepMC3 ROOT file, local or on XRootD storage."""
    chunks = []
    for events in hepmc3.iterate_events(path):
        line = hepmc3.lepton_line(events, lepton_pid, hadron_pid)
        chunks.append(
            inclusive_invariants(
                lepton_in=line.beam_lepton, lepton_out=line.scattered_lepton, hadron_in=line.beam_hadron
            )
        )
    if not chunks:
        raise ValueError(f"{path} holds no events")
    return {field: np.concatenate([getattr(chunk, field) for chunk in chunks]) for field in ("Q2", "x", "y")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plan", type=pathlib.Path, required=True, help="the plan's analysis.yaml")
    parser.add_argument("--manifest", type=pathlib.Path, required=True, help="the manifest of the dataset")
    parser.add_argument("--name", required=True, help="the name of the file in the manifest")
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args(argv)

    beam = yaml.safe_load(args.plan.read_text(encoding="utf-8"))["parameters"]["beam"]
    manifest = datasets.load_manifest(args.manifest)
    entry = next(item for item in manifest.files if item.name == args.name)
    url = datasets.directory_url(datasets.storage_prefix(), manifest.identifier)
    location = f"{url}/{entry.name}"
    verified = datasets.verify_remote(location, entry)
    print(f"{entry.name}: {verified} verified against the manifest; reading from {url}", file=sys.stderr)
    arrays = kinematics_of_file(location, PDG_ID[beam["lepton"]], PDG_ID[beam["hadron"]])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    np.savez(args.output, **arrays)
    return 0


if __name__ == "__main__":
    sys.exit(main())
