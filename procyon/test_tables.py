"""Tests of the table writers."""

from __future__ import annotations

import pytest
import yaml

np = pytest.importorskip("numpy")

from procyon.tables import column, qualifier, write_acceptance, write_table  # noqa: E402


def test_table_is_hepdata_shaped_and_round_trips(tmp_path):
    path = tmp_path / "deep" / "t.yaml"
    write_table(
        path,
        independent=[column("dataset", "", ["a", "b"])],
        dependent=[column("events", "", np.array([3, 4])), column("Q2_smallest", "GeV^2", np.array([0.1, 1 / 3]))],
    )
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert list(document) == ["independent_variables", "dependent_variables"]
    assert document["independent_variables"][0] == {
        "header": {"name": "dataset", "units": ""}, "values": [{"value": "a"}, {"value": "b"}],
    }
    events, q2 = document["dependent_variables"]
    assert [v["value"] for v in events["values"]] == [3, 4] and type(events["values"][0]["value"]) is int
    assert q2["header"] == {"name": "Q2_smallest", "units": "GeV^2"}
    assert q2["values"][1]["value"] == 1 / 3


def test_qualifiers_sit_between_header_and_values(tmp_path):
    path = tmp_path / "t.yaml"
    qualifiers = [qualifier("beam lepton energy", np.float64(10.0), "GeV"), qualifier("tier", "generator", "")]
    write_table(path, [column("dataset", "", ["a"])], [column("events", "", [3], qualifiers)])
    events = yaml.safe_load(path.read_text(encoding="utf-8"))["dependent_variables"][0]
    assert list(events) == ["header", "qualifiers", "values"]
    assert events["qualifiers"] == [
        {"name": "beam lepton energy", "value": 10.0, "units": "GeV"},
        {"name": "tier", "value": "generator", "units": ""},
    ]
    assert "numpy" not in path.read_text(encoding="utf-8")


def test_columns_must_have_equal_length(tmp_path):
    with pytest.raises(ValueError, match="different numbers of rows"):
        write_table(tmp_path / "t.yaml", [column("a", "", [1])], [column("b", "", [1, 2])])


def test_acceptance_is_a_flat_mapping_of_plain_numbers(tmp_path):
    path = tmp_path / "acceptance" / "T0.1.yaml"
    write_acceptance(path, {"max_fraction": np.float64(0.25), "count": np.int64(2)})
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == {"max_fraction": 0.25, "count": 2}
    assert "numpy" not in path.read_text(encoding="utf-8")
