#!/usr/bin/env python3
"""Evaluate a plan's acceptance criteria on the quantities a workflow emitted.

    python3 scripts/check_acceptance.py --plan plans/ProcyonAnalyses/<Area>/<Name>/analysis.yaml \\
                                        --values results/<Area>/<Name>/full/acceptance

``--values`` is a directory holding one file ``<target id>.yaml`` per evaluated target, each a
flat mapping from the acceptance quantities the plan names for that target to numbers. The
criteria themselves (relation and bound) are read from the plan, never from the workflow.

By default the targets that have a values file are evaluated. ``--all`` evaluates every target
of the plan that carries acceptance criteria, and ``--targets`` a chosen list; a selected target
with no values file fails. ``--presence-only`` checks that each quantity is emitted as a finite
number but does not apply the relation (for the CI sample, which is too small for the bounds
to be meaningful).

A plan's ``stack`` block may hold a cross-check: while an entry has ``cross_check: true``, the
stand-in and the stack's implementation both run, and the entry's ``equivalence`` criteria compare
them. Those quantities are emitted in ``stack.<request>.yaml``. A cross-check is evaluated with
every selection that includes one of the entry's targets, and its relation is always applied,
``--presence-only`` or not: agreement between two implementations on the same events does not
need a large sample. A ``stack.<request>.yaml`` for a cross-check the plan does not run fails.

Exit status is 0 when at least one criterion was evaluated and all of them hold, and 1
otherwise.
"""

from __future__ import annotations

import argparse
import math
import operator
import pathlib
import sys
from dataclasses import asdict, dataclass

import yaml

RELATIONS = {"<": operator.lt, "<=": operator.le, "==": operator.eq, ">=": operator.ge, ">": operator.gt}
STACK = "stack."


@dataclass
class Outcome:
    target: str
    quantity: str
    relation: str
    bound: float
    value: float | None
    passed: bool
    note: str = ""


def is_finite_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def cross_checks(plan: dict) -> dict[str, dict]:
    """The entries of the plan's ``stack`` block, by the name their values file has."""
    return {STACK + entry["request"]: entry for entry in plan.get("stack") or []}


def select(plan: dict, values: dict[str, dict], everything: bool, targets: list[str] | None) -> list[str]:
    """What to evaluate: the chosen targets, and every cross-check the plan runs for one of them."""
    known = [target["id"] for target in plan["targets"]]
    if everything:
        selected = [target["id"] for target in plan["targets"] if target.get("acceptance")]
        selected += sorted(set(values) - set(known))
    else:
        selected = list(targets or sorted(values))
    for name, entry in cross_checks(plan).items():
        wanted = everything or bool(set(entry["targets"]) & set(selected))
        if entry["cross_check"] and wanted and name not in selected:
            selected.append(name)
    return selected


def evaluate(plan: dict, values: dict[str, dict], selected: list[str], presence_only: bool = False) -> list[Outcome]:
    """Evaluate the acceptance criteria of the selected targets, and the selected cross-checks.

    ``values`` maps a target id, or ``stack.<request>``, to the mapping its workflow emitted. A
    selected name that is absent from ``values``, a missing or non-finite quantity, an emitted
    quantity the plan does not name there, and a cross-check the plan does not run are all
    failures. ``presence_only`` leaves the relation of a target's criteria unapplied; a
    cross-check's relation is always applied.
    """
    criteria = {target["id"]: target.get("acceptance", []) for target in plan["targets"]}
    checks = cross_checks(plan)
    outcomes = []
    for target in selected:
        if target in checks:
            if not checks[target]["cross_check"]:
                outcomes.append(
                    Outcome(target, "", "", math.nan, None, False, "the plan does not run this cross-check")
                )
                continue
            wanted, apply = checks[target]["equivalence"], True
        elif target in criteria:
            wanted, apply = criteria[target], not presence_only
        else:
            outcomes.append(Outcome(target, "", "", math.nan, None, False, "not a target of the plan"))
            continue
        emitted = values.get(target)
        if emitted is not None and not isinstance(emitted, dict):
            outcomes.append(Outcome(target, "", "", math.nan, None, False, "values file is not a mapping"))
            continue
        for criterion in wanted:
            quantity, relation, bound = criterion["quantity"], criterion["relation"], criterion["value"]
            if emitted is None:
                outcomes.append(Outcome(target, quantity, relation, bound, None, False, "no values file"))
            elif quantity not in emitted:
                outcomes.append(Outcome(target, quantity, relation, bound, None, False, "not emitted"))
            elif not is_finite_number(emitted[quantity]):
                outcomes.append(Outcome(target, quantity, relation, bound, None, False, "not a finite number"))
            else:
                value = emitted[quantity]
                passed = not apply or RELATIONS[relation](value, bound)
                note = "" if apply else "relation not applied"
                outcomes.append(Outcome(target, quantity, relation, bound, value, passed, note))
        planned = {criterion["quantity"] for criterion in wanted}
        for quantity in sorted(set(emitted or {}) - planned):
            outcomes.append(Outcome(target, quantity, "", math.nan, None, False, "not a quantity of this target"))
    return outcomes


def load_values(directory: pathlib.Path) -> dict[str, dict]:
    return {
        path.stem: yaml.safe_load(path.read_text(encoding="utf-8")) for path in sorted(directory.glob("*.yaml"))
    }


def render(outcomes: list[Outcome]) -> str:
    lines = ["| Target | Quantity | Criterion | Value | Result |", "| --- | --- | --- | --- | --- |"]
    for outcome in outcomes:
        criterion = f"{outcome.relation} {outcome.bound:g}" if outcome.relation else ""
        value = "" if outcome.value is None else f"{outcome.value:g}"
        result = "pass" if outcome.passed else "FAIL"
        if outcome.note:
            result += f" ({outcome.note})"
        lines.append(f"| {outcome.target} | `{outcome.quantity}` | {criterion} | {value} | {result} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plan", type=pathlib.Path, required=True, help="the plan's analysis.yaml")
    parser.add_argument("--values", type=pathlib.Path, required=True, help="directory of <target id>.yaml files")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--all", action="store_true", help="every target with acceptance criteria")
    selection.add_argument("--targets", nargs="+", metavar="ID")
    parser.add_argument("--presence-only", action="store_true")
    parser.add_argument("--report", type=pathlib.Path, help="also write the outcomes as YAML")
    args = parser.parse_args(argv)
    if not args.values.is_dir():
        print(f"error: {args.values} is not a directory", file=sys.stderr)
        return 1
    plan = yaml.safe_load(args.plan.read_text(encoding="utf-8"))
    values = load_values(args.values)
    outcomes = evaluate(plan, values, select(plan, values, args.all, args.targets), args.presence_only)
    print(render(outcomes))
    if args.report:
        args.report.write_text(yaml.safe_dump([asdict(o) for o in outcomes], sort_keys=False), encoding="utf-8")
    if not outcomes:
        print("error: nothing was evaluated", file=sys.stderr)
        return 1
    failed = sum(not outcome.passed for outcome in outcomes)
    if failed:
        print(f"{failed} criterion/criteria failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
