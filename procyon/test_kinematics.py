"""Tests of the inclusive invariants."""

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("numpy")

from procyon.kinematics import inclusive_invariants, minkowski_dot

ELECTRON_MASS, PROTON_MASS = 0.000511, 0.938272


def four(px: float, py: float, pz: float, mass: float) -> np.ndarray:
    return np.array([px, py, pz, np.sqrt(px**2 + py**2 + pz**2 + mass**2)])


def boost_x(vector: np.ndarray, beta: float) -> np.ndarray:
    gamma = 1.0 / np.sqrt(1.0 - beta**2)
    px, py, pz, energy = vector
    return np.array([gamma * (px - beta * energy), py, pz, gamma * (energy - beta * px)])


def test_minkowski_dot_gives_the_squared_mass():
    assert minkowski_dot(four(0.3, -1.2, 40.0, PROTON_MASS), four(0.3, -1.2, 40.0, PROTON_MASS)) == pytest.approx(
        PROTON_MASS**2, rel=1e-9
    )


def test_fixed_target_values():
    """In the hadron rest frame nu = E - E', y = nu / E and x = Q2 / (2 M nu), masses kept."""
    energy_out, theta = 6.0, 0.4
    k = four(0.0, 0.0, 10.0, ELECTRON_MASS)
    momentum_out = np.sqrt(energy_out**2 - ELECTRON_MASS**2)
    k_out = np.array([momentum_out * np.sin(theta), 0.0, momentum_out * np.cos(theta), energy_out])
    hadron = four(0.0, 0.0, 0.0, PROTON_MASS)
    result = inclusive_invariants(k, k_out, hadron)
    nu = k[3] - energy_out
    q2 = 2.0 * (k[3] * energy_out - k[2] * momentum_out * np.cos(theta)) - 2.0 * ELECTRON_MASS**2
    assert pytest.approx(q2, rel=1e-12) == result.Q2
    assert result.y == pytest.approx(nu / k[3], rel=1e-12)
    assert result.x == pytest.approx(q2 / (2.0 * PROTON_MASS * nu), rel=1e-12)


def test_invariance_under_a_boost_and_over_many_events():
    k = four(0.0, 0.0, -10.0, ELECTRON_MASS)
    hadron = four(-2.5, 0.0, 100.0, PROTON_MASS)
    outs = np.array([four(-0.9, -1.4, -9.0, ELECTRON_MASS), four(3.0, 2.0, 1.0, ELECTRON_MASS)])
    here = inclusive_invariants(k, outs, hadron)
    assert here.Q2.shape == (2,)
    boosted = inclusive_invariants(
        boost_x(k, 0.3), np.array([boost_x(out, 0.3) for out in outs]), boost_x(hadron, 0.3)
    )
    for field in ("Q2", "x", "y"):
        np.testing.assert_allclose(getattr(boosted, field), getattr(here, field), rtol=1e-9)


def test_elastic_scattering_has_x_equal_to_one():
    """With k + P = k' + P' and P'^2 = M^2, Q2 = 2 P.q exactly."""
    k, hadron = four(0.0, 0.0, -10.0, ELECTRON_MASS), four(0.0, 0.0, 100.0, PROTON_MASS)
    total = k + hadron
    s = minkowski_dot(total, total)
    beta = total[2] / total[3]
    gamma = total[3] / np.sqrt(s)
    energy = (s + ELECTRON_MASS**2 - PROTON_MASS**2) / (2.0 * np.sqrt(s))
    momentum = np.sqrt(energy**2 - ELECTRON_MASS**2)
    px, pz = momentum * np.sin(2.0), momentum * np.cos(2.0)
    k_out = np.array([px, 0.0, gamma * (pz + beta * energy), gamma * (energy + beta * pz)])
    assert inclusive_invariants(k, k_out, hadron).x == pytest.approx(1.0, rel=1e-9)
