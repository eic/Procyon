"""Particle identifiers of the PDG Monte Carlo numbering scheme, by the names plans use.

The PDG codes of the species the analyses refer to, keyed by the names plans use for them. A
plan names its beam species in words (``parameters.beam.lepton: electron``), and its text names
the particles it counts (the photons radiated from the lepton line); event records carry the
numbers. Only species an analysis refers to are listed, beams among them.
"""

from __future__ import annotations

PDG_ID = {
    "electron": 11,
    "photon": 22,
    "proton": 2212,
}
