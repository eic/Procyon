"""Truth-level x, Q² and y of every event of one generator-level file (target T0.1).

Implements convention 1 of the plan for HepMC3 events: the invariants of the project
conventions, from the beam electron, the beam proton and the scattered electron of the event
record, with the beams taken event by event and the scattered electron reached through the
parent-daughter links. The output is an ``.npz`` file with the arrays ``Q2`` (GeV²), ``x`` and
``y``, one element per event, in the order of the file.
"""

from __future__ import annotations

import sys

import numpy as np
from per_file import per_file_main

from procyon import hepmc3
from procyon.kinematics import inclusive_invariants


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
    return hepmc3.concatenate(chunks, path)


if __name__ == "__main__":
    sys.exit(per_file_main(__doc__.splitlines()[0], kinematics_of_file))
