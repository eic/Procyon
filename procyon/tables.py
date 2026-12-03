"""Writing result tables and acceptance quantities.

Result tables are in the HEPData YAML table format (project convention 22): one file per table,
with ``independent_variables`` and ``dependent_variables``, each a header with a name and units
and a list of values. Every column declares its units; a dimensionless one declares ``""``
(convention 3). A dependent variable may carry HEPData ``qualifiers``: the conditions every one
of its values holds under, each a name, a value and units.
"""

from __future__ import annotations

import pathlib
from collections.abc import Iterable, Mapping

import numpy as np
import yaml


def _plain(value: object) -> object:
    """A NumPy scalar as the Python number it holds, so that YAML writes it as a plain scalar."""
    return value.item() if isinstance(value, np.generic) else value


def qualifier(name: str, value: object, units: str) -> dict:
    """One qualifier of a dependent variable, for ``column``."""
    return {"name": name, "value": _plain(value), "units": units}


def column(name: str, units: str, values: Iterable[object], qualifiers: Iterable[dict] = ()) -> dict:
    """One variable of a table: its header, its qualifiers if it has any, and its values, in row order."""
    variable: dict = {"header": {"name": name, "units": units}}
    qualifiers = list(qualifiers)
    if qualifiers:
        variable["qualifiers"] = qualifiers
    variable["values"] = [{"value": _plain(value)} for value in values]
    return variable


def _write(path: str | pathlib.Path, document: object) -> None:
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(document, sort_keys=False, allow_unicode=True), encoding="utf-8")


def write_table(path: str | pathlib.Path, independent: list[dict], dependent: list[dict]) -> None:
    """Write a table whose variables were built with ``column``; all must have the same number of rows."""
    rows = {len(variable["values"]) for variable in [*independent, *dependent]}
    if len(rows) != 1:
        raise ValueError(f"the columns of {path} have different numbers of rows: {sorted(rows)}")
    _write(path, {"independent_variables": independent, "dependent_variables": dependent})


def write_acceptance(path: str | pathlib.Path, quantities: Mapping[str, object]) -> None:
    """Write the acceptance quantities of one target: a flat mapping from the plan's name to a number.

    The relation and the bound are not applied here; ``scripts/check_acceptance.py`` reads them
    from the plan.
    """
    _write(path, {name: _plain(value) for name, value in quantities.items()})
