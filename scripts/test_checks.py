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
import stack_request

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


def checked(cross_check: bool = True) -> dict:
    """PLAN with a cross-check of the stand-in that T1.2 rests on."""
    entry = {"request": "electron-finder", "targets": ["T1.2"], "cross_check": cross_check,
             "equivalence": [{"quantity": "finder_disagreement", "relation": "<=", "value": 0.0}]}
    return {**PLAN, "stack": [entry]}


def test_a_cross_check_comes_with_its_targets():
    plan, name = checked(), "stack.electron-finder"
    values = {"T1.2": {"pull": 1.0}}
    assert check_acceptance.select(plan, values, False, None) == ["T1.2", name]
    assert check_acceptance.select(plan, values, False, ["T1.1"]) == ["T1.1"]
    assert check_acceptance.select(plan, values, True, None) == ["T1.1", "T1.2", name]
    assert check_acceptance.select(plan, {name: {}}, False, None) == [name]
    assert check_acceptance.select(checked(False), values, True, None) == ["T1.1", "T1.2"]
    assert check_acceptance.select(checked(False), {name: {}}, True, None) == ["T1.1", "T1.2", name]
    assert check_acceptance.select(PLAN, {name: {}}, True, None) == ["T1.1", "T1.2", name]


def test_a_cross_check_always_applies_its_relation():
    plan, name = checked(), "stack.electron-finder"

    def outcome(values: dict, plan: dict = plan, **options) -> dict[tuple[str, str], bool]:
        return {(o.target, o.quantity): o.passed for o in check_acceptance.evaluate(plan, values, [name], **options)}

    assert outcome({name: {"finder_disagreement": 0.0}}) == {(name, "finder_disagreement"): True}
    assert outcome({name: {"finder_disagreement": 0.5}}, presence_only=True) == {(name, "finder_disagreement"): False}
    assert outcome({}) == {(name, "finder_disagreement"): False}
    assert outcome({name: {"finder_disagreement": 0.0, "invented": 1}}) == {
        (name, "finder_disagreement"): True, (name, "invented"): False}
    assert outcome({name: {"finder_disagreement": 0.0}}, plan=checked(False)) == {(name, ""): False}
    assert outcome({name: {"finder_disagreement": 0.0}}, plan=PLAN) == {(name, ""): False}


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
    write(plan, yaml.safe_dump(checked()))
    (values / "T7.1.yaml").unlink()
    assert check_acceptance.main([*base, "--presence-only"]) == 1
    out = capsys.readouterr().out
    assert "| stack.electron-finder | `finder_disagreement` | <= 0 |  | FAIL (no values file) |" in out
    write(values / "stack.electron-finder.yaml", "finder_disagreement: 0.0\n")
    assert check_acceptance.main([*base, "--presence-only"]) == 0
    out = capsys.readouterr().out
    assert "| T1.2 | `pull` | <= 3 | 2.5 | pass (relation not applied) |" in out
    assert "| stack.electron-finder | `finder_disagreement` | <= 0 | 0 | pass |" in out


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


# --- stack gaps -----------------------------------------------------------------------------

GAPS = "procyon/stack_gaps.yaml"
REQUESTS = "StackRequests/requests.yaml"
STAND_IN = "procyon/electron_finder.py"
GAP_TABLE = f"analyses/{ANALYSIS}/reference/ci/finder_efficiency.yaml"


def gap(**changes) -> dict:
    entry = {
        "id": "electron-finder",
        "home": "EICrecon",
        "summary": "A scattered-electron finder that does not read the generated particles.",
        "interface": "Consumes ReconstructedParticles; produces one candidate per event.",
        "paths": [STAND_IN],
        "validation": [GAP_TABLE],
        "needed_by": [{"analysis": ANALYSIS, "target": "T1.1"}],
    }
    entry.update(changes)
    return {key: value for key, value in entry.items() if value is not None}


class GapBox(Sandbox):
    """A sandbox whose plan has a target, whose code has a stand-in, and whose register can be written."""

    def __init__(self, tmp: pathlib.Path) -> None:
        super().__init__(tmp)
        plan = {"id": ANALYSIS, "status": "active", "targets": [{"id": "T1.1", "title": "Find the electron"}]}
        write(self.upstream / "ProcyonAnalyses" / ANALYSIS / "analysis.yaml", yaml.safe_dump(plan))
        self.pin(commit(self.upstream, "a plan with a target"))
        self.add_analysis("reference/ci/finder_efficiency.yaml")
        write(self.code / STAND_IN)

    def plan_stack(self, *entries: dict) -> None:
        plan = {"id": ANALYSIS, "status": "active", "stack": list(entries),
                "targets": [{"id": "T1.1", "title": "Find the electron"}, {"id": "T1.2", "title": "Use it"}]}
        write(self.upstream / "ProcyonAnalyses" / ANALYSIS / "analysis.yaml", yaml.safe_dump(plan))
        self.pin(commit(self.upstream, "a plan with a stack block"))

    def declare(self, *gaps: dict) -> None:
        write(self.code / GAPS, yaml.safe_dump({"schema_version": 1, "gaps": list(gaps)}))

    def register(self, *requests: dict) -> None:
        write(self.upstream / REQUESTS, yaml.safe_dump({"schema_version": 1, "requests": list(requests)}))
        self.pin(commit(self.upstream, "register"))


@pytest.fixture
def gaps(tmp_path: pathlib.Path) -> GapBox:
    return GapBox(tmp_path)


def test_this_repository_declares_wellformed_gaps():
    config = check_layout.load_config(ROOT)
    assert check_layout.load_gaps(ROOT, config)[1] == []
    assert set(config["stack"]) == {"gaps", "requests", "homes", "probe"}
    assert set(config["stack"]["probe"]["releases"]) | set(config["stack"]["probe"]["versions"]) <= set(
        config["stack"]["homes"]
    )


def test_no_declaration_and_a_wellformed_one_pass(gaps: GapBox):
    assert gaps.errors() == []
    gaps.declare()
    assert gaps.errors() == []
    gaps.declare(gap(), gap(id="event-shape", validation=None))
    assert gaps.errors() == []


@pytest.mark.parametrize("text, fragment", [
    ("gaps: [", "does not parse"),
    ("gaps: []\n", "exactly the keys"),
    ("schema_version: 2\ngaps: []\n", "'schema_version' must be 1"),
    ("schema_version: 1\ngaps: {}\n", "'gaps' a list"),
    ("schema_version: 1\ngaps: [text]\n", "gap 1: must be a mapping"),
])
def test_a_malformed_declaration_file_is_rejected(gaps: GapBox, text: str, fragment: str):
    write(gaps.code / GAPS, text)
    assert has(gaps.errors(), fragment)


@pytest.mark.parametrize("changes, fragment", [
    ({"id": "Electron_Finder"}, "gap 1: 'id' must be lowercase words joined by hyphens"),
    ({"id": "a" * 65}, "at most 64 characters"),
    ({"summary": None}, "electron-finder: missing summary"),
    ({"owner": "someone"}, "electron-finder: unknown key(s) owner"),
    ({"home": "Geant4"}, "electron-finder: 'home' must be one of EICrecon"),
    ({"interface": "  "}, "electron-finder: 'interface' must be text"),
    ({"paths": []}, "electron-finder: 'paths' must be a list of paths, not empty"),
    ({"paths": STAND_IN}, "electron-finder: 'paths' must be a list of paths, not empty"),
    ({"validation": [1]}, "electron-finder: 'validation' must be a list of paths"),
    ({"needed_by": []}, "electron-finder: 'needed_by' must list at least one"),
    ({"needed_by": [{"analysis": ANALYSIS}]}, "electron-finder: 'needed_by' must list at least one"),
    ({"paths": ["procyon/absent.py"]}, "electron-finder: procyon/absent.py is not a tracked file"),
    ({"paths": ["procyon.toml"]}, "electron-finder: procyon.toml is not code under analyses/ or procyon/"),
    ({"paths": [GAPS]}, f"electron-finder: {GAPS} is not code under"),
    ({"validation": ["results/table.yaml"]}, "electron-finder: results/table.yaml is not a tracked file"),
    ({"needed_by": [{"analysis": "Inclusive/Absent", "target": "T1.1"}]}, "no plan Inclusive/Absent at the pinned"),
    ({"needed_by": [{"analysis": ANALYSIS, "target": "T9.9"}]}, f"the plan {ANALYSIS} has no target T9.9"),
])
def test_a_malformed_gap_is_rejected(gaps: GapBox, changes: dict, fragment: str):
    gaps.declare(gap(**changes))
    assert has(gaps.errors(), fragment)


def test_gap_ids_are_unique_and_ordered(gaps: GapBox):
    gaps.declare(gap(), gap())
    assert has(gaps.errors(), "electron-finder is declared more than once")
    gaps.declare(gap(id="b-second"), gap(id="a-first"))
    assert has(gaps.errors(), "gaps are not ordered by id")


def test_a_gap_agrees_with_the_register_on_where_it_belongs(gaps: GapBox):
    gaps.declare(gap())
    gaps.register({"id": "electron-finder", "title": "Electron finder", "home": "EDM4eic", "status": "proposed",
                   "plans": [ANALYSIS]})
    assert has(gaps.errors(), "'home' is EICrecon, but the register of stack requests records EDM4eic")
    gaps.register({"id": "electron-finder", "title": "Electron finder", "home": "EICrecon", "status": "proposed",
                   "plans": [ANALYSIS]})
    assert gaps.errors() == []


def test_the_register_is_reported_and_never_fails_the_layout(gaps: GapBox):
    config = check_layout.load_config(gaps.code)
    gaps.declare(gap(), gap(id="event-shape", validation=None), gap(id="vertex-refit", validation=None))
    assert gaps.errors() == []
    silent = f"the plan {ANALYSIS} has no stack entry for it yet"
    assert check_layout.stack_notes(gaps.code, gaps.plans, config) == [
        note
        for name in ("electron-finder", "event-shape", "vertex-refit")
        for note in (f"stack gap {name}: no request in the register at the pinned commit",
                     f"stack gap {name}: {silent}")
    ]
    gaps.register(
        {"id": "electron-finder", "home": "EICrecon", "status": "in_container",
         "delivery": {"released": "EICrecon v1.40.0", "in_container": "26.12.0-stable"}},
        {"id": "event-shape", "home": "EICrecon", "status": "requested", "upstream": "https://example.org/1"},
    )
    assert gaps.errors() == []
    assert check_layout.stack_notes(gaps.code, gaps.plans, config) == [
        "stack gap electron-finder: request in_container (26.12.0-stable)",
        f"stack gap electron-finder: {silent}",
        "stack gap event-shape: request requested",
        f"stack gap event-shape: {silent}",
        "stack gap vertex-refit: no request in the register at the pinned commit",
        f"stack gap vertex-refit: {silent}",
    ]
    write(gaps.upstream / REQUESTS, "requests: [")
    gaps.pin(commit(gaps.upstream, "a register that does not parse"))
    assert gaps.errors() == []


def transition(**changes) -> dict:
    entry = {
        "request": "electron-finder",
        "targets": ["T1.1"],
        "source": "stand_in",
        "transition": "replace",
        "replacement": {"description": "The finder's candidate.", "collections": ["ScatteredElectrons"]},
        "cross_check": False,
        "equivalence": [{"quantity": "finder_disagreement", "relation": "<=", "value": 0.0}],
    }
    entry.update(changes)
    return entry


@pytest.mark.parametrize("changes, fragment", [
    ({}, None),
    ({"source": "in_workflow", "cross_check": True}, None),
    ({"transition": "keep", "cross_check": True}, None),
    ({"targets": ["T1.2"]}, f"the plan {ANALYSIS} does not list T1.1 among the targets that rest on this stand-in"),
    ({"source": "in_workflow"}, f"the plan {ANALYSIS} takes this from the stack now (source: in_workflow"),
    ({"source": "campaign"}, "(source: campaign, no cross-check): delete the stand-in's use by T1.1"),
    ({"request": "another-gap", "source": "campaign"}, None),
])
def test_the_plan_decides_how_long_a_stand_in_stays(gaps: GapBox, changes: dict, fragment: str | None):
    gaps.declare(gap())
    gaps.plan_stack(transition(**changes))
    errors = gaps.errors()
    assert errors == [] if fragment is None else has(errors, fragment)


def test_the_plans_transition_is_reported(gaps: GapBox):
    gaps.declare(gap())
    gaps.plan_stack(transition(source="in_workflow", cross_check=True))
    assert gaps.errors() == []
    assert check_layout.stack_notes(gaps.code, gaps.plans, check_layout.load_config(gaps.code)) == [
        "stack gap electron-finder: no request in the register at the pinned commit",
        f"stack gap electron-finder: the plan {ANALYSIS} has source in_workflow, transition replace, cross-check on",
    ]


def run_stack_request(box: GapBox, capsys: pytest.CaptureFixture, *args: str) -> int:
    commit(box.code, "head")
    box.fetch()
    capsys.readouterr()  # what fetching the plans printed is not the script's output
    return stack_request.main([*args, "--root", str(box.code), "--plans", str(box.plans)])


def test_the_gaps_are_listed_with_their_requests(gaps: GapBox, capsys: pytest.CaptureFixture):
    assert run_stack_request(gaps, capsys) == 0
    assert capsys.readouterr().out == "no stack gap is declared\n"
    gaps.declare(gap(), gap(id="event-shape", validation=None))
    gaps.register({"id": "event-shape", "home": "EICrecon", "status": "requested", "upstream": "https://example.org/1"})
    assert run_stack_request(gaps, capsys) == 0
    assert capsys.readouterr().out == (
        "electron-finder\tEICrecon\tnot in the register\n"
        "event-shape\tEICrecon\trequested (https://example.org/1)\n"
    )


def test_the_draft_links_the_plan_the_code_and_the_validation_at_their_commits(
    gaps: GapBox, capsys: pytest.CaptureFixture
):
    gaps.declare(gap())
    assert run_stack_request(gaps, capsys, "electron-finder") == 0
    out = capsys.readouterr().out
    head, pin = git(gaps.code, "rev-parse", "HEAD"), git(gaps.plans, "rev-parse", "HEAD")
    assert out.startswith("# electron-finder\n\n<!-- A draft assembled by scripts/stack_request.py")
    assert "For a human to read, correct and file in their own name. An agent does not file it." in out
    assert "## Requested capability\n\nA scattered-electron finder that does not read the generated particles." in out
    assert "## Where it would belong\n\nEICrecon\n" in out
    assert (
        f"- [{ANALYSIS}](https://github.com/eic/ProcyonAnalyses/blob/{pin}/ProcyonAnalyses/{ANALYSIS}/README.md), "
        "target T1.1: Find the electron\n"
    ) in out
    assert f"- [`{STAND_IN}`](https://github.com/eic/Procyon/blob/{head}/{STAND_IN})\n" in out
    assert f"## Validation\n\n- [`{GAP_TABLE}`](https://github.com/eic/Procyon/blob/{head}/{GAP_TABLE})\n" in out
    assert out.endswith(
        "No entry for `electron-finder` in the register of `eic/ProcyonAnalyses` at the pinned commit.\n"
    )


def test_the_draft_takes_its_title_and_record_from_the_register(gaps: GapBox, capsys: pytest.CaptureFixture):
    gaps.declare(gap(validation=None))
    gaps.register({"id": "electron-finder", "title": "Truth-free scattered-electron finder", "home": "EICrecon",
                   "status": "requested", "upstream": "https://example.org/1", "plans": [ANALYSIS]})
    assert run_stack_request(gaps, capsys, "electron-finder") == 0
    out = capsys.readouterr().out
    assert out.startswith("# Truth-free scattered-electron finder\n")
    assert "## Validation\n\nNone recorded in the declaration.\n" in out
    assert out.endswith("status `requested`. Already filed: https://example.org/1\n")


def test_no_draft_for_an_undeclared_or_malformed_gap(gaps: GapBox, capsys: pytest.CaptureFixture):
    gaps.declare(gap())
    assert run_stack_request(gaps, capsys, "absent") == 1
    assert "no stack gap 'absent' is declared" in capsys.readouterr().err
    gaps.declare(gap(paths=["procyon/absent.py"]))
    assert run_stack_request(gaps, capsys, "electron-finder") == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "procyon/absent.py is not a tracked file" in captured.err
