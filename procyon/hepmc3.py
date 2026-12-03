"""Reading HepMC3 event records stored as ROOT trees, and following the lepton line in them.

The files are those written by HepMC3's ``WriterRootTree``: a tree ``hepmc3_tree`` with one
``HepMC3::GenEventData`` per entry. Particles and vertices are numbered from 1 within an event,
and the graph is stored as two parallel lists of links ``(links1[i], links2[i])``:

    (particle > 0, vertex < 0)   the particle ends at the vertex
    (vertex < 0, particle > 0)   the particle is produced at the vertex

Status codes follow the project conventions (ProcyonAnalyses ``CONVENTIONS.md``, "Truth
level"): 1 is a final-state particle, 4 a beam particle.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import NamedTuple

import awkward as ak
import numpy as np
import uproot

TREE = "hepmc3_tree"
BRANCHES = {
    "momentum_unit": "hepmc3_event/momentum_unit",
    "pid": "hepmc3_event/particles/particles.pid",
    "status": "hepmc3_event/particles/particles.status",
    "px": "hepmc3_event/particles/particles.momentum.m_v1",
    "py": "hepmc3_event/particles/particles.momentum.m_v2",
    "pz": "hepmc3_event/particles/particles.momentum.m_v3",
    "energy": "hepmc3_event/particles/particles.momentum.m_v4",
    "links1": "hepmc3_event/links1",
    "links2": "hepmc3_event/links2",
}

STATUS_FINAL = 1
STATUS_BEAM = 4
MOMENTUM_UNIT_GEV = 1  # HepMC3::Units::MomentumUnit: MEV = 0, GEV = 1


class RecordError(ValueError):
    """An event record does not have the structure the conventions rely on."""


class LeptonLine(NamedTuple):
    """Four-momenta ``(p_x, p_y, p_z, E)`` in GeV, one row per event."""

    beam_lepton: np.ndarray
    beam_hadron: np.ndarray
    scattered_lepton: np.ndarray


def iterate_events(path: str, step: int = 100_000) -> Iterator[dict[str, ak.Array]]:
    """Yield the events of a file in order, ``step`` at a time, as arrays keyed like ``BRANCHES``.

    Where a file holds several cycles of the tree, the highest one is read; it is the complete one.
    """
    with uproot.open(path) as file:
        tree = file[TREE]
        for start in range(0, tree.num_entries, step):
            stop = min(start + step, tree.num_entries)
            events = {
                key: tree[branch].array(entry_start=start, entry_stop=stop, library="ak")
                for key, branch in BRANCHES.items()
            }
            if not np.all(ak.to_numpy(events["momentum_unit"]) == MOMENTUM_UNIT_GEV):
                raise RecordError(f"{path}: events {start}..{stop} are not all in GeV")
            yield events


def _first(mask: np.ndarray) -> int:
    return int(np.flatnonzero(mask)[0])


def lepton_line(events: dict[str, ak.Array], lepton_pid: int, hadron_pid: int) -> LeptonLine:
    """The beam lepton, the beam hadron and the scattered lepton of every event.

    The scattered lepton is the final-state lepton reached from the beam lepton by following,
    at the vertex where the current lepton ends, the one outgoing particle of the same PDG
    code, until a final-state particle is reached (project convention 13). Radiated photons
    and whatever descends from them are never followed, so the lepton is bare (convention 14).

    Raises ``RecordError``, naming the first offending event of the chunk, when an event does
    not have exactly one beam lepton and one beam hadron, or when the lepton line ends in a
    particle that is not final, branches into several leptons, or does not terminate. No event
    is skipped and no choice is made between candidates.
    """
    counts = ak.to_numpy(ak.num(events["pid"])).astype(np.int64)
    n_events = len(counts)
    first_particle = np.concatenate(([0], np.cumsum(counts)))[:-1]
    event_of_particle = np.repeat(np.arange(n_events), counts)
    pid = ak.to_numpy(ak.flatten(events["pid"]))
    status = ak.to_numpy(ak.flatten(events["status"]))
    momentum = np.stack(
        [ak.to_numpy(ak.flatten(events[c])).astype(np.float64) for c in ("px", "py", "pz", "energy")], axis=1
    )

    link_counts = ak.to_numpy(ak.num(events["links1"]))
    if not np.array_equal(link_counts, ak.to_numpy(ak.num(events["links2"]))):
        raise RecordError("the two link lists of an event differ in length")
    first = ak.to_numpy(ak.flatten(events["links1"])).astype(np.int64)
    second = ak.to_numpy(ak.flatten(events["links2"])).astype(np.int64)
    event_of_link = np.repeat(np.arange(n_events), link_counts)
    ends = (first > 0) & (second < 0)
    starts = (first < 0) & (second > 0)
    particle_number = np.where(ends, first, second)
    malformed = ~(ends | starts) | (particle_number > counts[event_of_link])
    if malformed.any():
        raise RecordError(f"event {event_of_link[_first(malformed)]} of the chunk has a malformed link")
    particle = first_particle[event_of_link] + particle_number - 1
    vertex = np.where(ends, -second, -first)
    for kind in (ends, starts):
        if len(np.unique(particle[kind])) != int(kind.sum()):
            raise RecordError("a particle has more than one production or end vertex")
    end_vertex = np.zeros(len(pid), dtype=np.int64)  # 0: the particle has no end vertex
    end_vertex[particle[ends]] = vertex[ends]
    production_vertex = np.zeros(len(pid), dtype=np.int64)
    production_vertex[particle[starts]] = vertex[starts]

    def one_per_event(mask: np.ndarray, what: str) -> np.ndarray:
        per_event = np.bincount(event_of_particle[mask], minlength=n_events)
        if np.any(per_event != 1):
            event = _first(per_event != 1)
            raise RecordError(f"event {event} of the chunk has {per_event[event]} {what}, not one")
        return np.flatnonzero(mask)

    beam_lepton = one_per_event((status == STATUS_BEAM) & (pid == lepton_pid), "beam leptons")
    beam_hadron = one_per_event((status == STATUS_BEAM) & (pid == hadron_pid), "beam hadrons")

    leptons = np.flatnonzero(pid == lepton_pid)
    event_of_lepton = event_of_particle[leptons]
    current = beam_lepton.copy()
    # A line without a cycle visits each lepton of its event at most once.
    for _ in range(int(np.bincount(event_of_lepton, minlength=n_events).max(initial=0))):
        active = status[current] != STATUS_FINAL
        if not active.any():
            break
        ending_at = end_vertex[current]
        if np.any(active & (ending_at == 0)):
            event = _first(active & (ending_at == 0))
            raise RecordError(f"event {event} of the chunk: the lepton line ends in a particle that is not final")
        follows = active[event_of_lepton] & (production_vertex[leptons] == ending_at[event_of_lepton])
        successors = np.bincount(event_of_lepton[follows], minlength=n_events)
        if np.any(active & (successors != 1)):
            event = _first(active & (successors != 1))
            raise RecordError(
                f"event {event} of the chunk: {successors[event]} leptons leave a vertex of the lepton line, not one"
            )
        current[event_of_lepton[follows]] = leptons[follows]
    else:
        if np.any(status[current] != STATUS_FINAL):
            event = _first(status[current] != STATUS_FINAL)
            raise RecordError(f"event {event} of the chunk: the lepton line does not terminate")

    return LeptonLine(
        beam_lepton=momentum[beam_lepton], beam_hadron=momentum[beam_hadron], scattered_lepton=momentum[current]
    )
