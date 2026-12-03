"""Tests of the mechanical checks. Run with: python3 -m pytest -q scripts"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys

import pytest
import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import check_acceptance
import check_layout
import compare_tables
import fetch_plans
import list_analyses

ROOT = pathlib.Path(__file__).resolve().parents[1]
ANALYSIS = "Inclusive/Example"


def git(repo: pathlib.Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org",
         "-c", "commit.gpgsign=false", *args],
        capture_output=True, text=True, check=True,
    )
    return done.stdout.strip()


def commit(repo: pathlib.Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def write(path: pathlib.Path, text: str = "x\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_plan(upstream: pathlib.Path, status: str = "active", directory: str = "ProcyonAnalyses") -> None:
    write(upstream / directory / ANALYSIS / "analysis.yaml", yaml.safe_dump({"id": ANALYSIS, "status": status}))


class Sandbox:
    """A plans 'remote', a checkout of it, and a code repository pinned to it."""

    def __init__(self, tmp: pathlib.Path) -> None:
        self.upstream, self.plans, self.code = tmp / "upstream", tmp / "plans", tmp / "code"
        self.upstream.mkdir()
        git(self.upstream, "init", "--quiet", "-b", "main")
        write_plan(self.upstream)
        self.first = commit(self.upstream, "plan")
        self.code.mkdir()
        git(self.code, "init", "--quiet", "-b", "main")
        shutil.copy(ROOT / "procyon.toml", self.code / "procyon.toml")
        self.pin(self.first)
        self.base = commit(self.code, "base")

    def pin(self, sha: str) -> None:
        write(self.code / "plans.lock", f'repository = "eic/ProcyonAnalyses"\ncommit = "{sha}"\n')

    def fetch(self) -> None:
        assert fetch_plans.main(["--root", str(self.code), "--destination", str(self.plans),
                                 "--url", str(self.upstream)]) == 0

    def add_analysis(self, *extra: str) -> None:
        for name in ("README.md", "Snakefile", *extra):
            write(self.code / "analyses" / ANALYSIS / name)

    def errors(self, base: bool = True) -> list[str]:
        commit(self.code, "head")
        self.fetch()
        return check_layout.run(self.code, self.plans, self.base if base else None)


@pytest.fixture
def box(tmp_path: pathlib.Path) -> Sandbox:
    return Sandbox(tmp_path)


def has(errors: list[str], fragment: str) -> bool:
    return any(fragment in error for error in errors)


# --- check_layout ---------------------------------------------------------------------------


def test_this_repository_has_a_wellformed_lock_and_config():
    config = check_layout.load_config(ROOT)
    lock = check_layout.parse_lock((ROOT / config["plans"]["lock"]).read_text(encoding="utf-8"))
    assert lock["repository"] == config["repositories"]["plans"]
    files = check_layout.tracked_files(ROOT)
    assert check_layout.check_files(ROOT, config, files) == []
    assert check_layout.analysis_dirs(files)[1] == []


def test_empty_repository_and_valid_analysis_pass(box: Sandbox):
    assert box.errors() == []
    box.add_analysis("reference/ci/table.yaml", "rules/kinematics.py")
    assert box.errors() == []


@pytest.mark.parametrize("text", [
    "", "commit = 'abc'\nrepository = 'eic/ProcyonAnalyses'\n", "repository = 'eic/ProcyonAnalyses'\n",
    f"repository = 'nonsense'\ncommit = '{'a' * 40}'\n", f"repository = 'a/b'\ncommit = '{'a' * 40}'\nextra = 1\n",
    f"repository = 'a/b'\ncommit = '{'A' * 40}'\n", "not toml [",
])
def test_malformed_lock_is_rejected(text: str):
    with pytest.raises(ValueError):
        check_layout.parse_lock(text)


def test_analysis_without_plan_is_rejected(box: Sandbox):
    for name in ("README.md", "Snakefile"):
        write(box.code / "analyses/Inclusive/Unplanned" / name)
    assert has(box.errors(), "no plan Inclusive/Unplanned")


def test_draft_plan_is_rejected(box: Sandbox):
    write_plan(box.upstream, status="draft")
    box.pin(commit(box.upstream, "back to draft"))
    box.add_analysis()
    assert has(box.errors(), "only an active plan may be implemented")


def test_completed_plan_is_accepted(box: Sandbox):
    shutil.rmtree(box.upstream / "ProcyonAnalyses")
    write_plan(box.upstream, directory="Completed")
    box.pin(commit(box.upstream, "complete"))
    box.add_analysis()
    assert box.errors() == []


def test_required_files_and_stray_files(box: Sandbox):
    write(box.code / "analyses" / ANALYSIS / "README.md")
    write(box.code / "analyses/Inclusive/notes.md")
    errors = box.errors()
    assert has(errors, "missing Snakefile")
    assert has(errors, "analyses/Inclusive/notes.md: not inside an analysis directory")


def test_reference_directory_shape(box: Sandbox):
    box.add_analysis("reference/table.yaml", "reference/ci/table.csv")
    errors = box.errors(base=False)
    assert has(errors, "reference/table.yaml: reference/ holds only ci/ and full/")
    assert has(errors, "reference/ci/table.csv: reference tables are .yaml files")


def test_generated_and_oversized_files_are_rejected(box: Sandbox):
    box.add_analysis("plots/q2.PNG", "out.hepmc3.tree.root")
    write(box.code / "procyon" / "big.py", "#" * 1_000_001)
    errors = box.errors()
    assert has(errors, "plots/q2.PNG: files of this type")
    assert has(errors, "out.hepmc3.tree.root: files of this type")
    assert has(errors, "procyon/big.py: larger than")


def test_author_may_not_write_full_results(box: Sandbox):
    box.add_analysis("reference/full/table.yaml")
    assert has(box.errors(), "reference/full/ is written only by the trusted pipeline")
    assert box.errors(base=False) == []


def test_pin_must_match_the_checkout(box: Sandbox):
    box.fetch()
    box.pin(commit(box.upstream, "later"))
    commit(box.code, "bump")
    assert has(check_layout.run(box.code, box.plans, box.base), "plans.lock: pins")


def test_pin_moves_forward(box: Sandbox):
    box.pin(commit(box.upstream, "later"))
    assert box.errors() == []


def test_pin_may_not_move_backward(box: Sandbox):
    later = commit(box.upstream, "later")
    box.pin(later)
    box.base = commit(box.code, "base at later")
    box.pin(box.first)
    assert has(box.errors(), "the pin only moves forward")


def test_pin_must_be_on_the_plans_branch(box: Sandbox):
    git(box.upstream, "checkout", "--quiet", "-b", "proposal")
    write_plan(box.upstream)
    write(box.upstream / "ProcyonAnalyses/Inclusive/Unmerged/analysis.yaml",
          yaml.safe_dump({"id": "Inclusive/Unmerged", "status": "active"}))
    box.pin(commit(box.upstream, "self-approved plan"))
    git(box.upstream, "checkout", "--quiet", "main")
    assert has(box.errors(), "is not on origin/main")


def test_fetch_plans_print(box: Sandbox, capsys: pytest.CaptureFixture):
    assert fetch_plans.main(["--root", str(box.code), "--print"]) == 0
    assert capsys.readouterr().out == f"repository=eic/ProcyonAnalyses\ncommit={box.first}\n"


# --- compare_tables -------------------------------------------------------------------------

TABLE = {"name": "sigma_r", "independent_variables": [{"header": {"name": "Q2", "units": "GeV^2"},
         "values": [{"low": 1.0, "high": 2.0}]}], "dependent_variables": [{"values": [
             {"value": 0.123456789, "errors": [{"label": "stat", "symerror": 0.001}]}], "n": 12, "ok": True}]}


def difference(mutate) -> list[str]:
    produced = yaml.safe_load(yaml.safe_dump(TABLE))
    mutate(produced)
    return compare_tables.compare(TABLE, produced, rtol=1e-9, atol=0.0)


def test_identical_tables_agree():
    assert difference(lambda t: None) == []


def test_float_within_tolerance_agrees_and_outside_differs():
    def nudge(scale):
        def mutate(t):
            t["dependent_variables"][0]["values"][0]["value"] *= scale
        return mutate

    assert difference(nudge(1 + 1e-12)) == []
    errors = difference(nudge(1 + 1e-6))
    assert len(errors) == 1 and errors[0].startswith("$.dependent_variables[0].values[0].value:")


@pytest.mark.parametrize("mutate, fragment", [
    (lambda t: t["dependent_variables"][0].update(n=13), "$.dependent_variables[0].n"),
    (lambda t: t["dependent_variables"][0].update(ok=1), "reference is bool, produced is int"),
    (lambda t: t.update(name="sigma"), "$.name"),
    (lambda t: t.pop("name"), "key 'name' missing from the produced table"),
    (lambda t: t.update(extra=1), "key 'extra' not in the reference table"),
    (lambda t: t["independent_variables"][0]["values"].append({"low": 2.0, "high": 3.0}), "produced has 2"),
    (lambda t: t["independent_variables"][0]["header"].update(units=None), "produced is NoneType"),
])
def test_structural_differences_are_reported(mutate, fragment):
    assert has(difference(mutate), fragment)


def test_nan_equals_nan_only():
    assert compare_tables.compare(float("nan"), float("nan"), 1e-9, 0.0) == []
    assert compare_tables.compare(float("nan"), 1.0, 1e-9, 0.0) != []
    assert compare_tables.compare(0.0, 1e-300, 1e-9, 0.0) != []
    assert compare_tables.compare(1, 1.0, 1e-9, 0.0) == []


def test_directories_must_hold_the_same_tables(tmp_path: pathlib.Path):
    reference, produced = tmp_path / "reference", tmp_path / "produced"
    write(reference / "a.yaml", "x: 1.0\n")
    write(reference / "acceptance/T1.1.yaml", "p: 0.5\n")
    write(produced / "a.yaml", "x: 1.0\n")
    write(produced / "b.yaml", "x: 1.0\n")
    write(produced / "figure.pdf")
    errors = compare_tables.compare_directories(reference, produced, 1e-9, 0.0)
    assert errors == ["acceptance/T1.1.yaml: in the reference, not produced by the workflow",
                      "b.yaml: produced by the workflow, not in the reference"]
    args = ["--reference", str(reference), "--produced", str(produced)]
    assert compare_tables.main(args) == 1
    write(produced / "acceptance/T1.1.yaml", "p: 0.5\n")
    (produced / "b.yaml").unlink()
    assert compare_tables.main(args) == 0
    write(produced / "a.yaml", "x: 1.1\n")
    assert compare_tables.main(args) == 1


# --- check_acceptance -----------------------------------------------------------------------

PLAN = {"targets": [
    {"id": "T1.1", "acceptance": [{"quantity": "closure_p_value", "relation": ">=", "value": 0.01},
                                  {"quantity": "photon_fraction", "relation": "==", "value": 0}]},
    {"id": "T1.2", "acceptance": [{"quantity": "pull", "relation": "<=", "value": 3}]},
    {"id": "T1.3"},
]}


def verdicts(values: dict, selected: list[str], **options) -> dict[tuple[str, str], bool]:
    return {(o.target, o.quantity): o.passed for o in check_acceptance.evaluate(PLAN, values, selected, **options)}


def test_criteria_pass_and_fail_on_the_boundary():
    assert verdicts({"T1.1": {"closure_p_value": 0.01, "photon_fraction": 0.0}}, ["T1.1"]) == {
        ("T1.1", "closure_p_value"): True, ("T1.1", "photon_fraction"): True}
    assert verdicts({"T1.1": {"closure_p_value": 0.0099, "photon_fraction": 1e-12}}, ["T1.1"]) == {
        ("T1.1", "closure_p_value"): False, ("T1.1", "photon_fraction"): False}


@pytest.mark.parametrize("relation, value, expected", [
    ("<", 1.0, False), ("<", 0.9, True), ("<=", 1.0, True), ("==", 1.0, True),
    (">=", 1.0, True), (">", 1.0, False), (">", 1.1, True),
])
def test_each_relation(relation: str, value: float, expected: bool):
    plan = {"targets": [{"id": "T0.1", "acceptance": [{"quantity": "q", "relation": relation, "value": 1.0}]}]}
    assert check_acceptance.evaluate(plan, {"T0.1": {"q": value}}, ["T0.1"])[0].passed is expected


@pytest.mark.parametrize("emitted", [{}, {"pull": float("nan")}, {"pull": float("inf")}, {"pull": "2"},
                                     {"pull": True}, {"pull": None}])
def test_missing_or_non_finite_quantity_fails(emitted: dict):
    assert verdicts({"T1.2": emitted}, ["T1.2"]) == {("T1.2", "pull"): False}
    assert verdicts({"T1.2": emitted}, ["T1.2"], presence_only=True) == {("T1.2", "pull"): False}


def test_selected_target_without_values_fails_and_unknown_target_fails():
    assert verdicts({}, ["T1.2"]) == {("T1.2", "pull"): False}
    assert verdicts({"T9.9": {"q": 1}}, ["T9.9"]) == {("T9.9", ""): False}
    assert verdicts({"T1.2": [1, 2]}, ["T1.2"]) == {("T1.2", ""): False}


def test_unplanned_quantity_fails():
    assert verdicts({"T1.2": {"pull": 1.0, "invented": 0.0}}, ["T1.2"]) == {
        ("T1.2", "pull"): True, ("T1.2", "invented"): False}
    assert verdicts({"T1.3": {"invented": 0.0}}, ["T1.3"]) == {("T1.3", "invented"): False}


def test_presence_only_does_not_apply_the_relation():
    assert verdicts({"T1.2": {"pull": 50.0}}, ["T1.2"], presence_only=True) == {("T1.2", "pull"): True}


def test_command_line(tmp_path: pathlib.Path, capsys: pytest.CaptureFixture):
    plan, values, report = tmp_path / "analysis.yaml", tmp_path / "acceptance", tmp_path / "report.yaml"
    write(plan, yaml.safe_dump(PLAN))
    write(values / "T1.2.yaml", "pull: 2.5\n")
    base = ["--plan", str(plan), "--values", str(values)]
    assert check_acceptance.main([*base, "--report", str(report)]) == 0
    assert "| T1.2 | `pull` | <= 3 | 2.5 | pass |" in capsys.readouterr().out
    assert yaml.safe_load(report.read_text())[0]["passed"] is True
    assert check_acceptance.main([*base, "--all"]) == 1
    assert check_acceptance.main([*base, "--targets", "T1.1"]) == 1
    write(values / "T7.1.yaml", "q: 1\n")
    assert check_acceptance.main([*base, "--all"]) == 1
    assert check_acceptance.main(["--plan", str(plan), "--values", str(tmp_path / "absent")]) == 1
    (tmp_path / "empty").mkdir()
    assert check_acceptance.main(["--plan", str(plan), "--values", str(tmp_path / "empty")]) == 1


def test_exemplar_plan_shape_is_understood():
    """The evaluator reads the acceptance block as the plans repository's schema defines it."""
    plan = {"targets": [{"id": "T0.1", "title": "t", "tier": "generator",
                         "deliverables": [{"id": "d", "kind": "table"}],
                         "acceptance": [
                             {"quantity": "min_true_q2_over_threshold", "relation": ">=", "value": 0.9999}]}]}
    assert check_acceptance.evaluate(plan, {"T0.1": {"min_true_q2_over_threshold": 1.0}}, ["T0.1"])[0].passed


# --- list_analyses --------------------------------------------------------------------------


def test_matrix_lists_each_analysis_with_its_pinned_image(box: Sandbox, capsys: pytest.CaptureFixture):
    box.fetch()
    commit(box.code, "head")
    assert list_analyses.matrix(box.code, box.plans) == []
    container = {"image": "ghcr.io/eic/eic_xl", "tag": "1.0-stable", "digest": "sha256:" + "a" * 64}
    plan = box.plans / "ProcyonAnalyses" / ANALYSIS / "analysis.yaml"
    plan.write_text(yaml.safe_dump({"id": ANALYSIS, "environment": {"container": container}}), encoding="utf-8")
    box.add_analysis()
    commit(box.code, "analysis")
    expected = [{"analysis": ANALYSIS, "plan": plan.as_posix(), "image": "ghcr.io/eic/eic_xl@sha256:" + "a" * 64}]
    assert list_analyses.matrix(box.code, box.plans) == expected
    assert list_analyses.main(["--root", str(box.code), "--plans", str(box.plans)]) == 0
    line = capsys.readouterr().out.splitlines()[-1]
    assert line.startswith("matrix=[{") and "\n" not in line and "1.0-stable" not in line
