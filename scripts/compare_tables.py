#!/usr/bin/env python3
"""Compare regenerated result tables with the committed reference tables.

    python3 scripts/compare_tables.py --reference analyses/<Area>/<Name>/reference/ci \\
                                      --produced results/<Area>/<Name>/ci

Both directories are searched recursively for ``.yaml`` files. The two sets of files must be
equal, and each pair must hold the same structure: mappings with the same keys, sequences of the
same length, identical strings, booleans and integers, and floating-point numbers equal within
the tolerance of ``procyon.toml`` (``[reference]``), with NaN equal to NaN.

Exit status is 0 when everything agrees and 1 otherwise.
"""

from __future__ import annotations

import argparse
import math
import pathlib
import sys
import tomllib

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]


def is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def compare(reference: object, produced: object, rtol: float, atol: float, where: str = "$") -> list[str]:
    """Return one message per difference between two parsed YAML documents."""
    if is_number(reference) and is_number(produced):
        if isinstance(reference, int) and isinstance(produced, int):
            equal = reference == produced
        elif math.isnan(reference) or math.isnan(produced):
            equal = math.isnan(reference) and math.isnan(produced)
        else:
            equal = math.isclose(reference, produced, rel_tol=rtol, abs_tol=atol)
        return [] if equal else [f"{where}: reference {reference!r}, produced {produced!r}"]
    if type(reference) is not type(produced):
        return [f"{where}: reference is {type(reference).__name__}, produced is {type(produced).__name__}"]
    if isinstance(reference, dict):
        errors = [f"{where}: key {key!r} missing from the produced table" for key in reference.keys() - produced.keys()]
        errors += [f"{where}: key {key!r} not in the reference table" for key in produced.keys() - reference.keys()]
        for key in reference.keys() & produced.keys():
            errors += compare(reference[key], produced[key], rtol, atol, f"{where}.{key}")
        return sorted(errors)
    if isinstance(reference, list):
        if len(reference) != len(produced):
            return [f"{where}: reference has {len(reference)} entries, produced has {len(produced)}"]
        errors = []
        for index, (left, right) in enumerate(zip(reference, produced, strict=True)):
            errors += compare(left, right, rtol, atol, f"{where}[{index}]")
        return errors
    return [] if reference == produced else [f"{where}: reference {reference!r}, produced {produced!r}"]


def tables(directory: pathlib.Path) -> dict[str, pathlib.Path]:
    return {path.relative_to(directory).as_posix(): path for path in sorted(directory.rglob("*.yaml"))}


def compare_directories(reference: pathlib.Path, produced: pathlib.Path, rtol: float, atol: float) -> list[str]:
    left, right = tables(reference), tables(produced)
    errors = [f"{name}: in the reference, not produced by the workflow" for name in sorted(left.keys() - right.keys())]
    errors += [f"{name}: produced by the workflow, not in the reference" for name in sorted(right.keys() - left.keys())]
    for name in sorted(left.keys() & right.keys()):
        try:
            documents = [
                list(yaml.safe_load_all(path.read_text(encoding="utf-8"))) for path in (left[name], right[name])
            ]
        except yaml.YAMLError as error:
            errors.append(f"{name}: does not parse: {error}")
            continue
        errors += [f"{name}: {message}" for message in compare(documents[0], documents[1], rtol, atol)]
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reference", type=pathlib.Path, required=True)
    parser.add_argument("--produced", type=pathlib.Path, required=True)
    parser.add_argument("--config", type=pathlib.Path, default=ROOT / "procyon.toml", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    for directory in (args.reference, args.produced):
        if not directory.is_dir():
            print(f"error: {directory} is not a directory", file=sys.stderr)
            return 1
    tolerance = tomllib.loads(args.config.read_text(encoding="utf-8"))["reference"]
    errors = compare_directories(args.reference, args.produced, tolerance["rtol"], tolerance["atol"])
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    if errors:
        print(f"{len(errors)} difference(s) from {args.reference}", file=sys.stderr)
        return 1
    print(f"tables: {len(tables(args.reference))} file(s) equal to {args.reference}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
