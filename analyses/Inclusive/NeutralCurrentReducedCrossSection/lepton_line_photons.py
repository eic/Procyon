"""Whether a photon is emitted from the lepton line of each event of one generator-level file.

The lepton line runs from the beam electron to the scattered electron of the event record,
through the parent-daughter links (``procyon.hepmc3.lepton_line``). Its hard-scattering vertex
is the one vertex of the line at which a particle from the hadron side enters as well. A photon
is emitted from the line where a photon leaves one of its vertices, before the hard scattering
or after it (``procyon.hepmc3.lepton_line_radiation``). The output is an ``.npz`` file with the
boolean arrays ``photon_before`` and ``photon_after``, one element per event, in the order of
the file.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

import numpy as np
import yaml

from procyon import datasets, hepmc3
from procyon.pdg import PDG_ID

FIELDS = ("pid", "status", "links1", "links2")


def radiation_of_file(path: str, lepton_pid: int, hadron_pid: int) -> dict[str, np.ndarray]:
    """The arrays ``photon_before`` and ``photon_after`` of all events of a HepMC3 ROOT file."""
    chunks = [
        hepmc3.lepton_line_radiation(events, lepton_pid, hadron_pid)
        for events in hepmc3.iterate_events(path, fields=FIELDS)
    ]
    if not chunks:
        raise ValueError(f"{path} holds no events")
    fields = hepmc3.LeptonLineRadiation._fields
    return {field: np.concatenate([getattr(chunk, field) for chunk in chunks]) for field in fields}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plan", type=pathlib.Path, required=True, help="the plan's analysis.yaml")
    parser.add_argument("--manifest", type=pathlib.Path, required=True, help="the manifest of the dataset")
    parser.add_argument("--name", required=True, help="the name of the file in the manifest")
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args(argv)

    beam = yaml.safe_load(args.plan.read_text(encoding="utf-8"))["parameters"]["beam"]
    location = datasets.verified_url(datasets.load_manifest(args.manifest), args.name)
    arrays = radiation_of_file(location, PDG_ID[beam["lepton"]], PDG_ID[beam["hadron"]])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    np.savez(args.output, **arrays)
    return 0


if __name__ == "__main__":
    sys.exit(main())
