"""Lorentz-invariant kinematic variables of inclusive lepton-hadron scattering.

The definitions are those of the project conventions (ProcyonAnalyses ``CONVENTIONS.md``,
"Kinematic variables"): with ``k`` and ``k'`` the four-momenta of the incoming and scattered
lepton, ``P`` that of the incoming hadron, and ``q = k - k'``,

    Q² = -q²,    x = Q² / (2 P·q),    y = (P·q) / (P·k).

No mass is neglected. Four-momenta are arrays whose last axis is ``(p_x, p_y, p_z, E)``, the
component order of the HepMC3 and EDM4hep records, in GeV.
"""

from __future__ import annotations

from typing import NamedTuple

import numpy as np


class InclusiveInvariants(NamedTuple):
    """The invariants of one or more events; ``Q2`` in GeV², ``x`` and ``y`` dimensionless."""

    Q2: np.ndarray
    x: np.ndarray
    y: np.ndarray


def minkowski_dot(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """The product ``a·b`` with metric (+, -, -, -) of four-momenta stored as ``(p_x, p_y, p_z, E)``."""
    a, b = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
    return a[..., 3] * b[..., 3] - a[..., 0] * b[..., 0] - a[..., 1] * b[..., 1] - a[..., 2] * b[..., 2]


def inclusive_invariants(
    lepton_in: np.ndarray, lepton_out: np.ndarray, hadron_in: np.ndarray
) -> InclusiveInvariants:
    """Q², x and y from the incoming lepton ``k``, the scattered lepton ``k'`` and the incoming hadron ``P``.

    The arrays broadcast against one another over their leading axes. Where ``P·q`` or ``P·k``
    vanishes the quotient is infinite or NaN, as IEEE arithmetic gives it; nothing is clipped.
    """
    k = np.asarray(lepton_in, dtype=np.float64)
    q = k - np.asarray(lepton_out, dtype=np.float64)
    q_squared = -minkowski_dot(q, q)
    hadron_dot_q = minkowski_dot(hadron_in, q)
    with np.errstate(divide="ignore", invalid="ignore"):
        return InclusiveInvariants(
            Q2=q_squared,
            x=q_squared / (2.0 * hadron_dot_q),
            y=hadron_dot_q / minkowski_dot(hadron_in, k),
        )
