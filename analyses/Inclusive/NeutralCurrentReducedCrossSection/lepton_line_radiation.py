"""The deliverable ``lepton_line_radiation``: how much of each generator-level sample radiates from the lepton line.

For each sample: its identifier and generator-level Q² threshold ``q2_min`` from the plan; the
number of files and of events read; the number and the fraction of events in which a photon is
emitted from the lepton line before the hard scattering, and likewise after it; and the number
and the fraction of events whose x exceeds one. The x is the truth-level x that
``truth_kinematics`` writes: x = Q²/(2 P·q), from the beam electron, the beam proton and the bare
scattered electron of the event record, reached through its parent-daughter links. An event can
radiate both before and after, and then counts in both. Events are counted unweighted, every
event of every file read, with nothing selected; an x that is not finite stops the computation.

So that the table can be read without the note, every dependent column is qualified by the beams
of the plan (``parameters.beam``; energies in GeV, the crossing angle in rad) and by the tier of
the samples; the photon columns also by which photons they count, and the x columns by which x.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

import numpy as np
import yaml

from procyon.tables import column, qualifier, write_table

COUNTS = ("photon_before_hard_scattering", "photon_after_hard_scattering", "x_above_one")

# What the columns of each count are, as a qualifier: which photons, and which x.
PHOTON_SOURCE = (
    "a photon among the outgoing particles of a vertex of the lepton line, in the parent-daughter links of the record"
)
HARD_SCATTERING = (
    "the one vertex of the lepton line with more than one incoming particle;"
    " this implementation's criterion, which the plan does not fix"
)
RECORD = (
    "the event record as the generator wrote it; a zero is not a statement that the simulation"
    " had no QED radiation from the lepton"
)
X_DEFINITION = "truth level: from the beam electron, the beam proton and the scattered electron of the event record"
PHOTONS = (("photon source", PHOTON_SOURCE), ("hard scattering", HARD_SCATTERING), ("counted from", RECORD))
COUNT_QUALIFIERS = {
    "photon_before_hard_scattering": (*PHOTONS, ("emission", "at a lepton-line vertex before the hard scattering")),
    "photon_after_hard_scattering": (*PHOTONS, ("emission", "at a lepton-line vertex after the hard scattering")),
    "x_above_one": (("x", X_DEFINITION),),
}

# The units of the entries of the plan's parameters.beam: energies in GeV and angles in rad
# (ProcyonAnalyses CONVENTIONS.md, "Units"); the species are names.
BEAM_UNITS = {"lepton": "", "hadron": "", "lepton_energy": "GeV", "hadron_energy": "GeV", "crossing_angle": "rad"}


def summarise(photons: list[pathlib.Path], kinematics: list[pathlib.Path]) -> dict[str, int | float]:
    """The row of one sample, from its per-file photon flags and the per-file truth-level kinematics.

    The two lists name the files of the sample in the same order, each pair under the same file
    name, and the arrays of a pair hold the same events in the same order; a pair whose names or
    lengths differ is an error.
    """
    if len(photons) != len(kinematics):
        raise ValueError(f"{len(photons)} files of photon flags and {len(kinematics)} of kinematics")
    events = 0
    counts = dict.fromkeys(COUNTS, 0)
    for photon_path, kinematics_path in zip(photons, kinematics, strict=True):
        if photon_path.name != kinematics_path.name:
            raise ValueError(f"{photon_path} and {kinematics_path} are not of the same input file")
        with np.load(photon_path) as flags, np.load(kinematics_path) as arrays:
            before, after, x = flags["photon_before"], flags["photon_after"], arrays["x"]
            if not len(before) == len(after) == len(x):
                raise ValueError(f"{photon_path} and {kinematics_path} do not hold the same number of events")
            if not np.all(np.isfinite(x)):
                raise ValueError(f"{kinematics_path} holds an x that is not finite; it neither exceeds one nor not")
            events += len(x)
            counts["photon_before_hard_scattering"] += int(np.count_nonzero(before))
            counts["photon_after_hard_scattering"] += int(np.count_nonzero(after))
            counts["x_above_one"] += int(np.count_nonzero(x > 1.0))
    if events == 0:
        raise ValueError("a sample without events has no fractions")
    row: dict[str, int | float] = {"files": len(photons), "events": events}
    for name in COUNTS:
        row[f"events_{name}"] = counts[name]
        row[f"fraction_{name}"] = counts[name] / events
    return row


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plan", type=pathlib.Path, required=True, help="the plan's analysis.yaml")
    parser.add_argument("--dataset", action="append", required=True, help="a dataset key of the plan")
    parser.add_argument(
        "--photons", nargs="+", action="append", required=True, type=pathlib.Path,
        help="the photon-flag files of the preceding --dataset, in file order",
    )
    parser.add_argument(
        "--kinematics", nargs="+", action="append", required=True, type=pathlib.Path,
        help="the truth-kinematics files of the same files, in the same order",
    )
    parser.add_argument("--table", type=pathlib.Path, required=True)
    args = parser.parse_args(argv)
    if not len(args.dataset) == len(args.photons) == len(args.kinematics):
        parser.error("give --photons and --kinematics once for each --dataset")

    plan = yaml.safe_load(args.plan.read_text(encoding="utf-8"))
    entries = {dataset["key"]: dataset for dataset in plan["datasets"]}
    tiers = {entries[key]["tier"] for key in args.dataset}
    if len(tiers) != 1:
        parser.error(f"the datasets are of several tiers, {sorted(tiers)}, and the table qualifies them by one")
    qualifiers = [
        *(qualifier(f"beam {name}", value, BEAM_UNITS[name]) for name, value in plan["parameters"]["beam"].items()),
        qualifier("tier", tiers.pop(), ""),
    ]

    def qualifiers_of(name: str) -> list[dict]:
        count = name.removeprefix("events_").removeprefix("fraction_")
        if count not in COUNT_QUALIFIERS:
            return qualifiers
        return [*qualifiers, *(qualifier(name, value, "") for name, value in COUNT_QUALIFIERS[count])]

    q2_min = [float(entries[key]["parameters"]["q2_min"]) for key in args.dataset]
    rows = [summarise(photons, kinematics) for photons, kinematics in zip(args.photons, args.kinematics, strict=True)]
    write_table(
        args.table,
        independent=[
            column("dataset", "", args.dataset),
            column("identifier", "", [entries[key]["identifier"] for key in args.dataset]),
        ],
        dependent=[
            column("q2_min", "GeV^2", q2_min, qualifiers),
            *(column(name, "", [row[name] for row in rows], qualifiers_of(name)) for name in rows[0]),
        ],
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
