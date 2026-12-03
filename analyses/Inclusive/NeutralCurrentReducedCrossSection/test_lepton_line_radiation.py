"""Tests of the lepton_line_radiation table on made-up photon flags and kinematics."""

from __future__ import annotations

import pathlib
import sys

import pytest
import yaml

np = pytest.importorskip("numpy")

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))
import lepton_line_radiation  # noqa: E402


def save(directory: pathlib.Path, name: str, before: list[bool], after: list[bool], x: list[float]) -> tuple[str, str]:
    """Write one input file's photon flags and kinematics as the workflow lays them out: same name, two directories."""
    photons, kinematics = directory / "photons" / f"{name}.npz", directory / "kinematics" / f"{name}.npz"
    photons.parent.mkdir(parents=True, exist_ok=True)
    kinematics.parent.mkdir(parents=True, exist_ok=True)
    np.savez(photons, photon_before=np.array(before), photon_after=np.array(after))
    np.savez(kinematics, Q2=np.ones(len(x)), x=np.array(x), y=np.full(len(x), 0.5))
    return str(photons), str(kinematics)


PLAN = {
    "datasets": [
        {"key": "low", "tier": "generator", "identifier": "EVGEN/low", "parameters": {"q2_min": 1}},
        {"key": "high", "tier": "generator", "identifier": "EVGEN/high", "parameters": {"q2_min": 10}},
        {"key": "reco", "tier": "simulation", "identifier": "RECO/low", "parameters": {"q2_min": 1}},
    ],
    "parameters": {"beam": {"lepton": "electron", "lepton_energy": 5.0, "crossing_angle": 0.025}},
}


def write_plan(directory: pathlib.Path) -> str:
    path = directory / "analysis.yaml"
    path.write_text(yaml.safe_dump(PLAN, sort_keys=False), encoding="utf-8")
    return str(path)


def test_rows_combine_the_files_of_a_sample(tmp_path):
    low = [
        save(tmp_path, "low1", [True, False, False], [True, False, True], [1.2, 0.1, 0.5]),
        save(tmp_path, "low2", [False], [False], [1.0]),
    ]
    high = [save(tmp_path, "high", [False, False], [False, False], [0.3, 0.4])]
    table = tmp_path / "out" / "lepton_line_radiation.yaml"
    arguments = ["--plan", write_plan(tmp_path)]
    for key, files in (("low", low), ("high", high)):
        arguments += ["--dataset", key, "--photons", *(p for p, _ in files), "--kinematics", *(k for _, k in files)]
    assert lepton_line_radiation.main([*arguments, "--table", str(table)]) == 0

    document = yaml.safe_load(table.read_text(encoding="utf-8"))
    assert [[v["value"] for v in c["values"]] for c in document["independent_variables"]] == [
        ["low", "high"], ["EVGEN/low", "EVGEN/high"],
    ]
    columns = {c["header"]["name"]: ([v["value"] for v in c["values"]], c["header"]["units"])
               for c in document["dependent_variables"]}
    assert columns == {
        "q2_min": ([1.0, 10.0], "GeV^2"),
        "files": ([2, 1], ""),
        "events": ([4, 2], ""),
        "events_photon_before_hard_scattering": ([1, 0], ""),
        "fraction_photon_before_hard_scattering": ([0.25, 0.0], ""),
        "events_photon_after_hard_scattering": ([2, 0], ""),
        "fraction_photon_after_hard_scattering": ([0.5, 0.0], ""),
        "events_x_above_one": ([1, 0], ""),
        "fraction_x_above_one": ([0.25, 0.0], ""),
    }
    common = [
        {"name": "beam lepton", "value": "electron", "units": ""},
        {"name": "beam lepton_energy", "value": 5.0, "units": "GeV"},
        {"name": "beam crossing_angle", "value": 0.025, "units": "rad"},
        {"name": "tier", "value": "generator", "units": ""},
    ]
    for variable in document["dependent_variables"]:
        name, extra = variable["header"]["name"], variable["qualifiers"][len(common):]
        assert variable["qualifiers"][: len(common)] == common
        if "photon" in name:
            assert [q["name"] for q in extra] == ["photon source", "hard scattering", "counted from", "emission"]
            assert "vertex of the lepton line" in extra[0]["value"]
            assert extra[3]["value"].endswith(("before the hard scattering", "after the hard scattering"))
            assert ("before" if "before" in name else "after") in extra[3]["value"]
        elif "x_above_one" in name:
            assert [q["name"] for q in extra] == ["x"] and extra[0]["value"].startswith("truth level")
        else:
            assert extra == []


def test_datasets_of_several_tiers_are_an_error(tmp_path):
    photons, kinematics = save(tmp_path, "a", [False], [False], [0.1])
    arguments = ["--plan", write_plan(tmp_path), "--table", str(tmp_path / "t.yaml")]
    for key in ("low", "reco"):
        arguments += ["--dataset", key, "--photons", photons, "--kinematics", kinematics]
    with pytest.raises(SystemExit):
        lepton_line_radiation.main(arguments)


def test_files_that_do_not_hold_the_same_events_are_an_error(tmp_path):
    photons, _ = save(tmp_path / "one", "a", [True, False], [False, False], [0.1, 0.2])
    _, kinematics = save(tmp_path / "two", "a", [True], [False], [0.1])
    with pytest.raises(ValueError, match="same number of events"):
        lepton_line_radiation.summarise([pathlib.Path(photons)], [pathlib.Path(kinematics)])


def test_an_x_that_is_not_finite_is_an_error(tmp_path):
    photons, kinematics = save(tmp_path, "a", [False, False], [False, False], [0.1, float("nan")])
    with pytest.raises(ValueError, match="not finite"):
        lepton_line_radiation.summarise([pathlib.Path(photons)], [pathlib.Path(kinematics)])


def test_files_of_different_inputs_are_an_error(tmp_path):
    photons, _ = save(tmp_path, "a", [False], [False], [0.1])
    _, kinematics = save(tmp_path, "b", [False], [False], [0.1])
    with pytest.raises(ValueError, match="not of the same input file"):
        lepton_line_radiation.summarise([pathlib.Path(photons)], [pathlib.Path(kinematics)])
