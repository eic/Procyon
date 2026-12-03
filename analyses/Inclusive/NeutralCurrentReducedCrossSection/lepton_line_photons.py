"""Whether a photon is emitted from the lepton line of each event of one generator-level file.

The lepton line runs from the beam electron to the scattered electron of the event record,
through the parent-daughter links (``procyon.hepmc3.lepton_line``). Its hard-scattering vertex
is the one vertex of the line at which a particle from the hadron side enters as well. A photon
is emitted from the line where a photon leaves one of its vertices, before the hard scattering
or after it (``procyon.hepmc3.lepton_line_photons``). The output is an ``.npz`` file with the
boolean arrays ``photon_before`` and ``photon_after``, one element per event, in the order of
the file.
"""

from __future__ import annotations

import sys

import numpy as np
from per_file import per_file_main

from procyon import hepmc3


def photons_of_file(path: str, lepton_pid: int, hadron_pid: int) -> dict[str, np.ndarray]:
    """The arrays ``photon_before`` and ``photon_after`` of all events of a HepMC3 ROOT file."""
    return hepmc3.concatenate(
        (
            hepmc3.lepton_line_photons(events, lepton_pid, hadron_pid)
            for events in hepmc3.iterate_events(path, fields=hepmc3.LEPTON_LINE_PHOTONS_FIELDS)
        ),
        path,
    )


if __name__ == "__main__":
    sys.exit(per_file_main(__doc__.splitlines()[0], photons_of_file))
