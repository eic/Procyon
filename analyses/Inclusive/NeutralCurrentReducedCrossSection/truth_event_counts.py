"""The deliverable ``truth_event_counts`` and the quantity ``max_fraction_below_threshold`` (target T0.1).

For each generator-level sample: the number of events, the smallest and largest truth-level
Q², x and y, and the fraction of events whose truth-level Q² is below the sample's ``q2_min``.
The quantity is the largest of these fractions over the samples.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

import numpy as np
import yaml

from procyon.tables import column, write_acceptance, write_table

VARIABLES = {"Q2": "GeV^2", "x": "", "y": ""}


def summarise(files: list[pathlib.Path], q2_min: float) -> dict[str, float | int]:
    """The row of one sample, from the per-file arrays ``Q2``, ``x`` and ``y`` of its events.

    Nothing is filtered: a value that is not finite reaches the table.
    """
    events = below = 0
    smallest = dict.fromkeys(VARIABLES, np.inf)
    largest = dict.fromkeys(VARIABLES, -np.inf)
    for path in files:
        with np.load(path) as arrays:
            events += len(arrays["Q2"])
            below += int(np.count_nonzero(arrays["Q2"] < q2_min))
            for name in VARIABLES:
                smallest[name] = np.minimum(smallest[name], np.min(arrays[name]))
                largest[name] = np.maximum(largest[name], np.max(arrays[name]))
    row: dict[str, float | int] = {"q2_min": q2_min, "events": events}
    for name in VARIABLES:
        row[f"{name}_smallest"] = float(smallest[name])
        row[f"{name}_largest"] = float(largest[name])
    row["events_below_q2_min"] = below
    row["fraction_below_q2_min"] = below / events
    return row


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plan", type=pathlib.Path, required=True, help="the plan's analysis.yaml")
    parser.add_argument(
        "--dataset", nargs="+", action="append", required=True, metavar=("KEY", "FILE"),
        help="a dataset key of the plan and the truth-kinematics files of its events",
    )
    parser.add_argument("--table", type=pathlib.Path, required=True)
    parser.add_argument("--acceptance", type=pathlib.Path, required=True)
    args = parser.parse_args(argv)

    plan = yaml.safe_load(args.plan.read_text(encoding="utf-8"))
    thresholds = {dataset["key"]: dataset["parameters"]["q2_min"] for dataset in plan["datasets"]}
    keys = [group[0] for group in args.dataset]
    rows = [
        summarise([pathlib.Path(name) for name in files], float(thresholds[key])) for key, *files in args.dataset
    ]

    units = {"q2_min": "GeV^2", "events": "", "events_below_q2_min": "", "fraction_below_q2_min": ""}
    for name, unit in VARIABLES.items():
        units[f"{name}_smallest"] = units[f"{name}_largest"] = unit
    write_table(
        args.table,
        independent=[column("dataset", "", keys)],
        dependent=[column(name, units[name], [row[name] for row in rows]) for name in rows[0]],
    )
    write_acceptance(
        args.acceptance, {"max_fraction_below_threshold": max(row["fraction_below_q2_min"] for row in rows)}
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
