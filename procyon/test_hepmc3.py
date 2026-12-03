"""Tests of the lepton-line walk and of the radiation from it, on hand-built event records."""

from __future__ import annotations

import pytest

ak = pytest.importorskip("awkward")
np = pytest.importorskip("numpy")
pytest.importorskip("uproot")

from procyon.hepmc3 import (  # noqa: E402
    LEPTON_LINE_PHOTONS_FIELDS,
    LeptonLinePhotons,
    RecordError,
    concatenate,
    lepton_line,
    lepton_line_photons,
)


def record(*events: tuple[list[tuple[int, int]], list[tuple[int, int]]]) -> dict:
    """Events from ``(particles, links)``; a particle is ``(pid, status)`` and gets p = (n, 0, 0, n)."""
    def jagged(rows):
        return ak.Array([list(row) for row in rows])

    particles = [event[0] for event in events]
    numbers = [[float(i + 1) for i in range(len(p))] for p in particles]
    return {
        "pid": jagged([[pid for pid, _ in p] for p in particles]),
        "status": jagged([[status for _, status in p] for p in particles]),
        "px": jagged(numbers),
        "py": jagged([[0.0] * len(p) for p in particles]),
        "pz": jagged([[0.0] * len(p) for p in particles]),
        "energy": jagged(numbers),
        "links1": ak.values_astype(jagged([[a for a, _ in event[1]] for event in events]), "int32"),
        "links2": ak.values_astype(jagged([[b for _, b in event[1]] for event in events]), "int32"),
    }


# p (4) and e (4); e -> e (21); e (21) + q (21) -> q (23) + e (1).
PLAIN = (
    [(2212, 4), (11, 4), (11, 21), (1, 21), (1, 23), (11, 1)],
    [(1, -1), (-1, 4), (2, -2), (-2, 3), (3, -3), (4, -3), (-3, 5), (-3, 6)],
)
# The final electron of the lepton line is not the first final-state electron of the record:
# a photon radiated before the hard scattering converts into a pair listed earlier.
RADIATIVE = (
    [(2212, 4), (11, 4), (11, 1), (-11, 1), (11, 41), (22, 43), (11, 21), (2, 21), (2, 23), (11, 23), (11, 1), (22, 1)],
    [
        (1, -1), (-1, 8),
        (2, -2), (-2, 5),
        (5, -3), (-3, 6), (-3, 7),
        (6, -4), (-4, 3), (-4, 4),
        (7, -5), (8, -5), (-5, 9), (-5, 10),
        (10, -6), (-6, 11), (-6, 12),
    ],
)


def indices(line, name: str) -> list[int]:
    """The 1-based particle numbers, recovered from the momentum convention of ``record``."""
    return [int(value) for value in getattr(line, name)[:, 0]]


def test_follows_the_links_event_by_event():
    line = lepton_line(record(PLAIN, RADIATIVE, PLAIN), 11, 2212)
    assert indices(line, "beam_lepton") == [2, 2, 2]
    assert indices(line, "beam_hadron") == [1, 1, 1]
    assert indices(line, "scattered_lepton") == [6, 11, 6]
    assert line.scattered_lepton.shape == (3, 4)
    np.testing.assert_array_equal(line.scattered_lepton[1], [11.0, 0.0, 0.0, 11.0])


def test_particle_order_in_the_record_does_not_matter():
    particles, links = PLAIN
    order = [6, 3, 1, 5, 2, 4]  # new position -> old number
    new_number = {old: new + 1 for new, old in enumerate(order)}
    shuffled = (
        [particles[old - 1] for old in order],
        [(new_number[a], b) if a > 0 else (a, new_number[b]) for a, b in links],
    )
    line = lepton_line(record(shuffled), 11, 2212)
    assert indices(line, "scattered_lepton") == [new_number[6]]
    assert indices(line, "beam_lepton") == [new_number[2]]


def broken(particles=None, links=None):
    return (PLAIN[0] if particles is None else particles, PLAIN[1] if links is None else links)


@pytest.mark.parametrize(
    ("event", "message"),
    [
        (broken(particles=[(2212, 4), (11, 4), (11, 4), (1, 21), (1, 23), (11, 1)]), "2 beam leptons"),
        (broken(particles=[(2212, 2), (11, 4), (11, 21), (1, 21), (1, 23), (11, 1)]), "0 beam hadrons"),
        (broken(links=PLAIN[1][:4]), "ends in a particle that is not final"),
        (broken(particles=[(2212, 4), (11, 4), (11, 21), (1, 21), (11, 1), (11, 1)]), "2 leptons leave"),
        (broken(particles=[(2212, 4), (11, 4), (11, 21), (1, 21), (1, 23), (22, 1)]), "0 leptons leave"),
        (broken(links=[*PLAIN[1][:7], (-3, 2)]), "does not terminate"),
        (broken(links=[*PLAIN[1], (3, 4)]), "malformed link"),
        (broken(links=[*PLAIN[1], (9, -3)]), "malformed link"),
        (broken(links=[*PLAIN[1], (3, -2)]), "more than one production or end vertex"),
    ],
)
def test_a_record_without_a_unique_lepton_line_is_an_error(event, message):
    with pytest.raises(RecordError, match=message):
        lepton_line(record(PLAIN, event), 11, 2212)


def test_the_error_names_the_event():
    with pytest.raises(RecordError, match="event 1 of the chunk"):
        lepton_line(record(PLAIN, broken(links=PLAIN[1][:4]), PLAIN), 11, 2212)


# PLAIN with a photon radiated from the outgoing electron only: e (23) -> e (1) + gamma (1).
AFTER_ONLY = (
    [(2212, 4), (11, 4), (11, 21), (1, 21), (1, 23), (11, 23), (11, 1), (22, 1)],
    [(1, -1), (-1, 4), (2, -2), (-2, 3), (3, -3), (4, -3), (-3, 5), (-3, 6), (6, -4), (-4, 7), (-4, 8)],
)
# PLAIN with a photon radiated from the outgoing quark: q (23) -> q (1) + gamma (1). Not from the lepton line.
QUARK_PHOTON = (
    [(2212, 4), (11, 4), (11, 21), (1, 21), (1, 23), (11, 1), (1, 1), (22, 1)],
    [*PLAIN[1], (5, -4), (-4, 7), (-4, 8)],
)


def test_radiation_before_and_after_the_hard_scattering():
    radiation = lepton_line_photons(record(PLAIN, RADIATIVE, AFTER_ONLY, QUARK_PHOTON), 11, 2212)
    assert radiation.photon_before.tolist() == [False, True, False, False]
    assert radiation.photon_after.tolist() == [False, True, True, False]


def test_radiation_reads_only_its_declared_fields():
    events = {key: value for key, value in record(RADIATIVE).items() if key in LEPTON_LINE_PHOTONS_FIELDS}
    radiation = lepton_line_photons(events, 11, 2212)
    assert radiation.photon_before.tolist() == [True] and radiation.photon_after.tolist() == [True]


@pytest.mark.parametrize(
    ("event", "message"),
    [
        # The electron and the quark enter different vertices: no vertex with two incoming particles.
        (broken(links=[(1, -1), (-1, 4), (2, -2), (-2, 3), (3, -3), (4, -5), (-3, 5), (-3, 6)]), "0 vertices"),
        # A second particle also enters the vertex where the beam electron ends.
        (([*PLAIN[0], (1, 21)], [*PLAIN[1], (7, -2)]), "2 vertices"),
        # A photon leaves the hard-scattering vertex.
        (([*PLAIN[0], (22, 1)], [*PLAIN[1], (-3, 7)]), "a photon leaves the hard-scattering vertex"),
        (broken(links=PLAIN[1][:4]), "ends in a particle that is not final"),
    ],
)
def test_a_record_without_one_hard_scattering_on_the_lepton_line_is_an_error(event, message):
    with pytest.raises(RecordError, match=f"event 1 of the chunk.*{message}"):
        lepton_line_photons(record(PLAIN, event), 11, 2212)


def test_concatenate_joins_the_chunks_of_a_file_in_order():
    chunks = [
        LeptonLinePhotons(photon_before=np.array([True, False]), photon_after=np.array([False, False])),
        LeptonLinePhotons(photon_before=np.array([False]), photon_after=np.array([True])),
    ]
    arrays = concatenate(iter(chunks), "file.root")
    assert list(arrays) == ["photon_before", "photon_after"]
    assert arrays["photon_before"].tolist() == [True, False, False]
    assert arrays["photon_after"].tolist() == [False, False, True]


def test_concatenate_of_a_file_without_events_is_an_error():
    with pytest.raises(ValueError, match=r"file\.root holds no events"):
        concatenate(iter([]), "file.root")
