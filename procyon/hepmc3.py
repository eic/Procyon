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

from collections.abc import Iterable, Iterator
from typing import NamedTuple

import awkward as ak
import numpy as np
import uproot

from procyon.pdg import PDG_ID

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


class LeptonLinePhotons(NamedTuple):
    """Per event, whether a photon is emitted from the lepton line before and after the hard scattering."""

    photon_before: np.ndarray
    photon_after: np.ndarray


# The keys of ``BRANCHES`` that ``lepton_line_photons`` reads: the particle identities and the graph.
LEPTON_LINE_PHOTONS_FIELDS = ("pid", "status", "links1", "links2")


def iterate_events(
    path: str, step: int = 100_000, fields: tuple[str, ...] = tuple(BRANCHES)
) -> Iterator[dict[str, ak.Array]]:
    """Yield the events of a file in order, ``step`` at a time, as arrays keyed like ``BRANCHES``.

    ``fields`` are the keys of ``BRANCHES`` to read; ``momentum_unit`` is always read, and every
    event must be in GeV. Where a file holds several cycles of the tree, the highest one is read;
    it is the complete one.
    """
    keys = list(dict.fromkeys(("momentum_unit", *fields)))
    with uproot.open(path) as file:
        tree = file[TREE]
        for start in range(0, tree.num_entries, step):
            stop = min(start + step, tree.num_entries)
            events = {
                key: tree[BRANCHES[key]].array(entry_start=start, entry_stop=stop, library="ak") for key in keys
            }
            if not np.all(ak.to_numpy(events["momentum_unit"]) == MOMENTUM_UNIT_GEV):
                raise RecordError(f"{path}: events {start}..{stop} are not all in GeV")
            yield events


def concatenate(chunks: Iterable[tuple[np.ndarray, ...]], path: str) -> dict[str, np.ndarray]:
    """The per-event arrays of the chunks of one file, joined in order and keyed by their field names.

    ``chunks`` are NamedTuples of one type with one array per field, one element per event, as
    the functions of this module return them for the chunks of ``iterate_events``. A file that
    gave no chunk holds no events, which is an error.
    """
    chunks = list(chunks)
    if not chunks:
        raise ValueError(f"{path} holds no events")
    return {field: np.concatenate([getattr(chunk, field) for chunk in chunks]) for field in chunks[0]._fields}


def _first(mask: np.ndarray) -> int:
    return int(np.flatnonzero(mask)[0])


class _Graph(NamedTuple):
    """The particles and links of a chunk of events as flat arrays; particles are indexed across the chunk.

    Vertices are numbered across the chunk too, from 0; ``NO_VERTEX`` marks a particle without one.
    """

    n_events: int
    event_of_particle: np.ndarray
    pid: np.ndarray
    status: np.ndarray
    end_vertex: np.ndarray
    production_vertex: np.ndarray
    incoming: np.ndarray  # per vertex: the number of particles that end at it
    outgoing_photon: np.ndarray  # per vertex: whether a photon is produced at it


NO_VERTEX = -1


def _graph(events: dict[str, ak.Array]) -> _Graph:
    counts = ak.to_numpy(ak.num(events["pid"])).astype(np.int64)
    n_events = len(counts)
    first_particle = np.concatenate(([0], np.cumsum(counts)))[:-1]
    event_of_particle = np.repeat(np.arange(n_events), counts)
    pid = ak.to_numpy(ak.flatten(events["pid"]))
    status = ak.to_numpy(ak.flatten(events["status"]))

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
    vertex_number = np.where(ends, -second, -first)  # from 1 within its event
    vertices_of_event = np.zeros(n_events, dtype=np.int64)
    np.maximum.at(vertices_of_event, event_of_link, vertex_number)
    first_vertex = np.concatenate(([0], np.cumsum(vertices_of_event)))[:-1]
    vertex = first_vertex[event_of_link] + vertex_number - 1
    n_vertices = int(vertices_of_event.sum())
    for kind in (ends, starts):
        if len(np.unique(particle[kind])) != int(kind.sum()):
            raise RecordError("a particle has more than one production or end vertex")
    end_vertex = np.full(len(pid), NO_VERTEX, dtype=np.int64)
    end_vertex[particle[ends]] = vertex[ends]
    production_vertex = np.full(len(pid), NO_VERTEX, dtype=np.int64)
    production_vertex[particle[starts]] = vertex[starts]
    photon_starts = starts & (pid[particle] == PDG_ID["photon"])
    return _Graph(
        n_events=n_events,
        event_of_particle=event_of_particle,
        pid=pid,
        status=status,
        end_vertex=end_vertex,
        production_vertex=production_vertex,
        incoming=np.bincount(vertex[ends], minlength=n_vertices),
        outgoing_photon=np.bincount(vertex[photon_starts], minlength=n_vertices) > 0,
    )


def _walk(graph: _Graph, lepton_pid: int, hadron_pid: int) -> tuple[np.ndarray, np.ndarray, list[np.ndarray]]:
    """The beam lepton and the beam hadron of every event, and the lepton line step by step.

    The steps are particle indices, one per event: the first is the beam lepton, each next one
    the lepton leaving the end vertex of the one before, and the last the scattered lepton. An
    event whose line has reached a final-state particle keeps it in the steps that follow.
    """
    status, event_of_particle, n_events = graph.status, graph.event_of_particle, graph.n_events

    def one_per_event(mask: np.ndarray, what: str) -> np.ndarray:
        per_event = np.bincount(event_of_particle[mask], minlength=n_events)
        if np.any(per_event != 1):
            event = _first(per_event != 1)
            raise RecordError(f"event {event} of the chunk has {per_event[event]} {what}, not one")
        return np.flatnonzero(mask)

    beam_lepton = one_per_event((status == STATUS_BEAM) & (graph.pid == lepton_pid), "beam leptons")
    beam_hadron = one_per_event((status == STATUS_BEAM) & (graph.pid == hadron_pid), "beam hadrons")

    leptons = np.flatnonzero(graph.pid == lepton_pid)
    event_of_lepton = event_of_particle[leptons]
    steps = [beam_lepton]
    current = beam_lepton.copy()
    # A line without a cycle visits each lepton of its event at most once.
    for _ in range(int(np.bincount(event_of_lepton, minlength=n_events).max(initial=0))):
        active = status[current] != STATUS_FINAL
        if not active.any():
            break
        ending_at = graph.end_vertex[current]
        if np.any(active & (ending_at == NO_VERTEX)):
            event = _first(active & (ending_at == NO_VERTEX))
            raise RecordError(f"event {event} of the chunk: the lepton line ends in a particle that is not final")
        follows = active[event_of_lepton] & (graph.production_vertex[leptons] == ending_at[event_of_lepton])
        successors = np.bincount(event_of_lepton[follows], minlength=n_events)
        if np.any(active & (successors != 1)):
            event = _first(active & (successors != 1))
            raise RecordError(
                f"event {event} of the chunk: {successors[event]} leptons leave a vertex of the lepton line, not one"
            )
        current = current.copy()
        current[event_of_lepton[follows]] = leptons[follows]
        steps.append(current)
    else:
        if np.any(status[current] != STATUS_FINAL):
            event = _first(status[current] != STATUS_FINAL)
            raise RecordError(f"event {event} of the chunk: the lepton line does not terminate")
    return beam_lepton, beam_hadron, steps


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
    beam_lepton, beam_hadron, steps = _walk(_graph(events), lepton_pid, hadron_pid)
    momentum = np.stack(
        [ak.to_numpy(ak.flatten(events[c])).astype(np.float64) for c in ("px", "py", "pz", "energy")], axis=1
    )
    return LeptonLine(
        beam_lepton=momentum[beam_lepton], beam_hadron=momentum[beam_hadron], scattered_lepton=momentum[steps[-1]]
    )


def lepton_line_photons(events: dict[str, ak.Array], lepton_pid: int, hadron_pid: int) -> LeptonLinePhotons:
    """Whether a photon is emitted from the lepton line of each event, before and after the hard scattering.

    The lepton line is the one ``lepton_line`` follows, and its vertices are the end vertices of
    its leptons, from the beam lepton to the scattered lepton. The hard scattering is the vertex
    of the line at which a particle from the hadron side enters as well: the one vertex of the
    line with more than one incoming particle. A photon is emitted from the line where a photon
    is among the outgoing particles of one of its vertices; the emission is before the hard
    scattering at a vertex that precedes it along the line, and after it at one that follows.
    Only the fields ``LEPTON_LINE_PHOTONS_FIELDS`` of ``events`` are read.

    Raises ``RecordError``, naming the first offending event of the chunk, where ``lepton_line``
    would, where the line does not have exactly one vertex with more than one incoming particle,
    and where a photon leaves the hard-scattering vertex itself, which is neither before nor after.
    """
    graph = _graph(events)
    _, _, steps = _walk(graph, lepton_pid, hadron_pid)
    hard_scatterings = np.zeros(graph.n_events, dtype=np.int64)
    before = np.zeros(graph.n_events, dtype=bool)
    after = np.zeros(graph.n_events, dtype=bool)
    for current in steps:
        on_line = graph.status[current] != STATUS_FINAL
        vertex = graph.end_vertex[current[on_line]]
        hard = np.zeros(graph.n_events, dtype=bool)
        hard[on_line] = graph.incoming[vertex] > 1
        photon = np.zeros(graph.n_events, dtype=bool)
        photon[on_line] = graph.outgoing_photon[vertex]
        if np.any(hard & photon):
            raise RecordError(f"event {_first(hard & photon)} of the chunk: a photon leaves the hard-scattering vertex")
        before |= photon & (hard_scatterings == 0)
        after |= photon & (hard_scatterings > 0)
        hard_scatterings += hard
    if np.any(hard_scatterings != 1):
        event = _first(hard_scatterings != 1)
        raise RecordError(
            f"event {event} of the chunk: the lepton line has {hard_scatterings[event]} vertices"
            " with more than one incoming particle, not one"
        )
    return LeptonLinePhotons(photon_before=before, photon_after=after)
