"""Particle identifiers of the PDG Monte Carlo numbering scheme, by the names plans use.

A plan names its beam species in words (``parameters.beam.lepton: electron``); event records
carry the numbers. Only species a plan has named are listed.
"""

from __future__ import annotations

PDG_ID = {
    "electron": 11,
    "photon": 22,
    "proton": 2212,
}
