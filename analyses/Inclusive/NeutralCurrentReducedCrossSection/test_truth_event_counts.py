"""Tests of the T0.1 table on made-up kinematics."""

from __future__ import annotations

import pathlib
import sys

import pytest
import yaml

np = pytest.importorskip("numpy")

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))
import truth_event_counts  # noqa: E402


def save(path: pathlib.Path, q2: list[float], x: list[float], y: list[float]) -> str:
    np.savez(path, Q2=np.array(q2), x=np.array(x), y=np.array(y))
    return str(path)


@pytest.fixture
def plan(tmp_path: pathlib.Path) -> str:
    path = tmp_path / "analysis.yaml"
    datasets = [{"key": key, "parameters": {"q2_min": q2_min}} for key, q2_min in (("low", 1), ("high", 10))]
    path.write_text(yaml.safe_dump({"datasets": datasets}), encoding="utf-8")
    return str(path)


def test_rows_combine_the_files_of_a_sample(tmp_path, plan):
    low = [
        save(tmp_path / "low1.npz", [0.5, 2.0, 1.0], [0.1, 0.2, 1.5], [0.3, 0.2, 0.1]),
        save(tmp_path / "low2.npz", [3.0], [0.01], [0.9]),
    ]
    high = [save(tmp_path / "high.npz", [9.0, 9.5, 10.0, 400.0], [0.1, 0.1, 0.1, 0.1], [0.5, 0.5, 0.5, 0.5])]
    table, acceptance = tmp_path / "out" / "t.yaml", tmp_path / "out" / "acceptance" / "T0.1.yaml"
    arguments = ["--plan", plan, "--dataset", "low", *low, "--dataset", "high", *high]
    assert truth_event_counts.main([*arguments, "--table", str(table), "--acceptance", str(acceptance)]) == 0

    document = yaml.safe_load(table.read_text(encoding="utf-8"))
    assert [v["value"] for v in document["independent_variables"][0]["values"]] == ["low", "high"]
    columns = {c["header"]["name"]: ([v["value"] for v in c["values"]], c["header"]["units"])
               for c in document["dependent_variables"]}
    assert columns == {
        "q2_min": ([1.0, 10.0], "GeV^2"),
        "events": ([4, 4], ""),
        "Q2_smallest": ([0.5, 9.0], "GeV^2"),
        "Q2_largest": ([3.0, 400.0], "GeV^2"),
        "x_smallest": ([0.01, 0.1], ""),
        "x_largest": ([1.5, 0.1], ""),
        "y_smallest": ([0.1, 0.5], ""),
        "y_largest": ([0.9, 0.5], ""),
        "events_below_q2_min": ([1, 2], ""),
        "fraction_below_q2_min": ([0.25, 0.5], ""),
    }
    assert yaml.safe_load(acceptance.read_text(encoding="utf-8")) == {"max_fraction_below_threshold": 0.5}


def test_an_event_at_the_threshold_is_not_below_it(tmp_path):
    path = pathlib.Path(save(tmp_path / "a.npz", [1.0, 1.0], [0.1, 0.1], [0.1, 0.1]))
    row = truth_event_counts.summarise([path], 1.0)
    assert row["events_below_q2_min"] == 0 and row["fraction_below_q2_min"] == 0.0


def test_a_value_that_is_not_finite_reaches_the_table(tmp_path):
    row = truth_event_counts.summarise(
        [pathlib.Path(save(tmp_path / "a.npz", [2.0, float("nan")], [0.1, 0.1], [0.1, 0.1]))], 1.0
    )
    assert np.isnan(row["Q2_smallest"]) and np.isnan(row["Q2_largest"])
