"""The deliverable ``lepton_line_radiation``: how much of each generator-level sample radiates from the lepton line.

For each sample: the number of events; the number and the fraction of events in which a photon
is emitted from the lepton line before the hard scattering, and likewise after it; and the number
and the fraction of events whose truth-level x exceeds one. An event can radiate both before and
after, and then counts in both. Events are counted unweighted, every event of every file read,
with nothing selected; an x that is not finite stops the computation.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

import numpy as np

from procyon.tables import column, write_table

COUNTS = ("photon_before_hard_scattering", "photon_after_hard_scattering", "x_above_one")


def summarise(photons: list[pathlib.Path], kinematics: list[pathlib.Path]) -> dict[str, int | float]:
    """The row of one sample, from its per-file photon flags and the per-file truth-level kinematics.

    The two lists name the files of the sample in the same order, and the arrays of a file pair
    hold the same events in the same order; a pair whose lengths differ is an error.
    """
    if len(photons) != len(kinematics):
        raise ValueError(f"{len(photons)} files of photon flags and {len(kinematics)} of kinematics")
    events = 0
    counts = dict.fromkeys(COUNTS, 0)
    for photon_path, kinematics_path in zip(photons, kinematics, strict=True):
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
    row: dict[str, int | float] = {"events": events}
    for name in COUNTS:
        row[f"events_{name}"] = counts[name]
        row[f"fraction_{name}"] = counts[name] / events
    return row


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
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

    rows = [summarise(photons, kinematics) for photons, kinematics in zip(args.photons, args.kinematics, strict=True)]
    write_table(
        args.table,
        independent=[column("dataset", "", args.dataset)],
        dependent=[column(name, "", [row[name] for row in rows]) for name in rows[0]],
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
