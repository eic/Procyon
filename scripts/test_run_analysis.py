"""Tests of the run entry point. Run with: python3 -m pytest -q scripts"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest
import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import run_analysis

ROOT = pathlib.Path(__file__).resolve().parents[1]
ANALYSIS = "Inclusive/Example"
IMAGE = "registry.example.org/image@sha256:" + "0" * 64
PLAN = {
    "id": ANALYSIS,
    "environment": {"container": {"image": "registry.example.org/image", "digest": "sha256:" + "0" * 64}},
    "targets": [{"id": "T0.1", "acceptance": [{"quantity": "largest", "relation": "<=", "value": 1.0}]}],
}
SNAKEFILE = """\
include: "../../../workflow/common.smk"

rule ci:
    input:
        f"{RESULTS}/table.yaml",
        f"{RESULTS}/acceptance/T0.1.yaml",

rule full:
    input:
        rules.ci.input,

rule table:
    output:
        table=f"{RESULTS}/table.yaml",
        acceptance=f"{RESULTS}/acceptance/T0.1.yaml",
    params:
        largest=config.get("largest", 3),
    shell:
        "echo 'rows: 2' > {output.table}; echo 'largest: {params.largest}' > {output.acceptance}"
"""


def test_runtime_is_the_requested_one_or_the_first_found():
    present = {"docker": "/usr/bin/docker", "podman": "/usr/bin/podman"}
    assert run_analysis.find_runtime(None, present.get) == "docker"
    assert run_analysis.find_runtime("podman", present.get) == "podman"
    assert run_analysis.find_runtime("none", {}.get) == "none"
    with pytest.raises(run_analysis.RunError, match="apptainer is not on PATH"):
        run_analysis.find_runtime("apptainer", present.get)
    with pytest.raises(run_analysis.RunError, match="--runtime none"):
        run_analysis.find_runtime(None, {}.get)


def test_image_is_named_by_digest():
    assert run_analysis.image_of(PLAN) == IMAGE


def test_the_container_runs_the_whole_workflow_by_default():
    command = run_analysis.snakemake_command(ANALYSIS, "ci", pathlib.Path("plans"), 4)
    assert command == [
        "snakemake", "--snakefile", f"analyses/{ANALYSIS}/Snakefile",
        "--config", "sample=ci", "plans=plans", "--cores", "4", "ci",
    ]  # fmt: skip
    assert not run_analysis.runs_from_host("ci", None, {"account": "a"})
    # The Slurm options do not apply to the CI sample.
    assert run_analysis.snakemake_command(ANALYSIS, "ci", pathlib.Path("plans"), 4, slurm={"account": "a"}) == command


def test_slurm_and_profiles_run_snakemake_from_the_host():
    slurm = {"partition": "long", "account": "def-someone"}
    assert run_analysis.runs_from_host("full", None, slurm) and run_analysis.runs_from_host("ci", "profile", {})
    command = run_analysis.snakemake_command(
        ANALYSIS, "full", pathlib.Path("plans"), 4, slurm=slurm, jobs=20, apptainer_prefix="/scratch/images"
    )
    deployment = command.index("--software-deployment-method")
    assert command[deployment + 1 : deployment + 3] == ["apptainer", "--apptainer-args=--cleanenv"]
    assert command[command.index("--apptainer-prefix") + 1] == "/scratch/images"
    assert command[command.index("--executor") + 1 :] == [
        "slurm", "--jobs", "20", "--default-resources", "slurm_account=def-someone", "slurm_partition=long", "full",
    ]  # fmt: skip
    assert "--cores" not in command
    command = run_analysis.snakemake_command(ANALYSIS, "ci", pathlib.Path("plans"), 2, profile="/etc/profile")
    assert command[-7:] == [
        "apptainer", "--apptainer-args=--cleanenv", "--profile", "/etc/profile", "--cores", "2", "ci",
    ]  # fmt: skip
    outside = run_analysis.snakemake_command(
        ANALYSIS, "ci", pathlib.Path("/data/plans"), 2, profile="p", binds=(pathlib.Path("/data/plans"),)
    )
    assert "--apptainer-args=--cleanenv --bind /data/plans" in outside


def test_container_commands(tmp_path: pathlib.Path):
    inner = ["snakemake", "--config", "a=b c", "ci"]
    outside = tmp_path.parent / "elsewhere"
    def wrap(runtime: str) -> list[str]:
        image = f"docker://{IMAGE}" if runtime == "apptainer" else IMAGE
        return run_analysis.container_command(runtime, image, tmp_path, [tmp_path / "plans", outside], inner)

    assert wrap("none") == inner
    script = "snakemake --config 'a=b c' ci"
    assert wrap("apptainer") == [
        "apptainer", "exec", "--cleanenv", "--home", str(tmp_path / ".snakemake" / "home"),
        "--bind", str(tmp_path), "--bind", str(outside), "--pwd", str(tmp_path),
        f"docker://{IMAGE}", "bash", "-c", script,
    ]  # fmt: skip
    docker = wrap("docker")
    assert docker == [
        "docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}", *run_analysis.DOCKER_IDENTITY,
        "-v", f"{tmp_path}:{tmp_path}", "-v", f"{outside}:{outside}", "-w", str(tmp_path), IMAGE, "bash", "-c", script,
    ]  # fmt: skip
    podman = wrap("podman")
    assert podman[:3] == ["podman", "run", "--rm"] and "--user" not in podman and podman[-4:] == docker[-4:]
    with pytest.raises(run_analysis.RunError):
        wrap("lxc")


def unpacked(directory: pathlib.Path, digest: str | None) -> dict:
    """A stand-in for an unpacked image on CVMFS, and the configuration that names it."""
    image = directory / "eic_xl:26.11.0-stable"
    (image / ".singularity.d").mkdir(parents=True)
    if digest is not None:
        labels = {run_analysis.DIGEST_LABEL: digest}
        (image / ".singularity.d" / "labels.json").write_text(json.dumps(labels), encoding="utf-8")
    return {"container": {"cvmfs": {"registry.example.org/image": str(directory / "eic_xl:{tag}")}}}


def test_the_cvmfs_copy_is_used_only_if_it_is_the_pinned_image(tmp_path: pathlib.Path, capsys: pytest.CaptureFixture):
    plan = {"environment": {"container": PLAN["environment"]["container"] | {"tag": "26.11.0-stable"}}}
    registry = f"docker://{IMAGE}"
    config = unpacked(tmp_path / "same", "sha256:" + "0" * 64)
    assert run_analysis.apptainer_image(plan, config, "auto") == str(tmp_path / "same" / "eic_xl:26.11.0-stable")
    assert run_analysis.apptainer_image(plan, config, "cvmfs") == str(tmp_path / "same" / "eic_xl:26.11.0-stable")
    assert run_analysis.apptainer_image(plan, config, "registry") == registry

    other = unpacked(tmp_path / "other", "sha256:" + "1" * 64)
    assert run_analysis.apptainer_image(plan, other, "auto") == registry
    assert "was built from sha256:1111" in capsys.readouterr().err
    with pytest.raises(run_analysis.RunError, match="the plan pins sha256:0000"):
        run_analysis.apptainer_image(plan, other, "cvmfs")

    for config, reason in (
        (unpacked(tmp_path / "unlabelled", None), "does not say which image it was built from"),
        ({"container": {"cvmfs": {"registry.example.org/image": str(tmp_path / "absent" / "{tag}")}}}, "is not there"),
        ({}, "names no CVMFS copy"),
    ):
        assert run_analysis.apptainer_image(plan, config, "auto") == registry
        assert reason in capsys.readouterr().err
    assert run_analysis.apptainer_image(PLAN, unpacked(tmp_path / "untagged", None), "auto") == registry
    assert "has no tag" in capsys.readouterr().err


def test_a_local_image_reaches_the_workflow_when_snakemake_runs_from_the_host():
    arguments = (ANALYSIS, "ci", pathlib.Path("plans"), 2)
    local = run_analysis.snakemake_command(*arguments, profile="p", container_image="/cvmfs/images/eic_xl:1")
    configuration = local[local.index("--config") + 1 :][:3]
    assert configuration == ["sample=ci", "plans=plans", "container_image=/cvmfs/images/eic_xl:1"]
    for command in (
        run_analysis.snakemake_command(*arguments, profile="p", container_image=f"docker://{IMAGE}"),
        run_analysis.snakemake_command(*arguments, container_image="/cvmfs/images/eic_xl:1"),
    ):
        assert not any(argument.startswith("container_image=") for argument in command)


def test_reference_becomes_exactly_the_produced_tables(tmp_path: pathlib.Path):
    results, reference = tmp_path / "results", tmp_path / "reference" / "ci"
    for name in ("a.yaml", "acceptance/T0.1.yaml", "intermediate/b.npz"):
        (results / name).parent.mkdir(parents=True, exist_ok=True)
        (results / name).write_text(name, encoding="utf-8")
    (reference / "stale.yaml").parent.mkdir(parents=True)
    (reference / "stale.yaml").write_text("old", encoding="utf-8")
    tables = run_analysis.update_reference(results, reference)
    assert [table.as_posix() for table in tables] == ["a.yaml", "acceptance/T0.1.yaml"]
    assert sorted(p.relative_to(reference).as_posix() for p in reference.rglob("*") if p.is_file()) == [
        "a.yaml", "acceptance/T0.1.yaml",
    ]  # fmt: skip
    with pytest.raises(run_analysis.RunError, match="holds no tables"):
        run_analysis.update_reference(tmp_path / "empty", reference)


def git(repo: pathlib.Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
    return subprocess.run(
        ["git", "-C", str(repo), *identity, *args], capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def repository(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """A code repository with one analysis, and a plans checkout at the commit its lock pins."""
    pytest.importorskip("snakemake")
    monkeypatch.setenv("PATH", f"{pathlib.Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}")
    for variable in [name for name in os.environ if name.startswith("PROCYON_")]:
        monkeypatch.delenv(variable)
    for name in ("procyon.toml", "workflow/common.smk", "procyon/__init__.py"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    analysis = tmp_path / "analyses" / ANALYSIS
    analysis.mkdir(parents=True)
    (analysis / "Snakefile").write_text(SNAKEFILE, encoding="utf-8")
    plan = tmp_path / "plans" / "ProcyonAnalyses" / ANALYSIS / "analysis.yaml"
    plan.parent.mkdir(parents=True)
    plan.write_text(yaml.safe_dump(PLAN), encoding="utf-8")
    git(tmp_path / "plans", "init", "--quiet")
    git(tmp_path / "plans", "add", "-A")
    git(tmp_path / "plans", "commit", "--quiet", "-m", "plan")
    commit = git(tmp_path / "plans", "rev-parse", "HEAD")
    (tmp_path / "plans.lock").write_text(f'repository = "example/Plans"\ncommit = "{commit}"\n', encoding="utf-8")
    return tmp_path


def run(repository: pathlib.Path, *args: str) -> int:
    return run_analysis.main([ANALYSIS, "--runtime", "none", "--cores", "1", "--root", str(repository), *args])


def test_a_run_is_compared_with_the_reference(repository: pathlib.Path, capfd: pytest.CaptureFixture):
    reference = repository / "analyses" / ANALYSIS / "reference" / "ci"
    assert run(repository) == 1  # there is no reference yet
    assert run(repository, "--update-reference") == 0
    assert yaml.safe_load((reference / "table.yaml").read_text()) == {"rows": 2}
    assert yaml.safe_load((reference / "acceptance" / "T0.1.yaml").read_text()) == {"largest": 3}
    assert run(repository) == 0
    assert "relation not applied" in capfd.readouterr().out
    (reference / "table.yaml").write_text("rows: 3\n", encoding="utf-8")
    assert run(repository) == 1


def test_the_full_sample_applies_the_acceptance_criteria(repository: pathlib.Path):
    assert run(repository, "--sample", "full") == 1  # largest = 3 is not <= 1
    assert not (repository / "analyses" / ANALYSIS / "reference").exists()


def test_what_cannot_start_is_reported(repository: pathlib.Path, capsys: pytest.CaptureFixture):
    assert run_analysis.main(["Inclusive/Missing", "--runtime", "none", "--root", str(repository)]) == 2
    assert "analyses/Inclusive/Missing/Snakefile does not exist" in capsys.readouterr().err
    assert run(repository, "--profile", "some/profile") == 2
    assert "use --runtime apptainer" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        run(repository, "--sample", "full", "--update-reference")


def test_print_command_runs_nothing(repository: pathlib.Path, capsys: pytest.CaptureFixture, monkeypatch):
    monkeypatch.setattr(run_analysis.shutil, "which", lambda name: f"/usr/bin/{name}")
    code = run_analysis.main(
        [ANALYSIS, "--runtime", "apptainer", "--sample", "full", "--slurm-account", "def-someone",
         "--print-command", "--root", str(repository)]
    )  # fmt: skip
    printed = capsys.readouterr().out
    assert code == 0 and printed.startswith("snakemake --snakefile analyses/Inclusive/Example/Snakefile")
    assert "--executor slurm" in printed and "slurm_account=def-someone" in printed
    assert not (repository / "results").exists()


def test_dataset_manifests_are_checked_in_the_container(
    repository: pathlib.Path, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    with pytest.raises(run_analysis.RunError, match="holds no manifest"):
        run_analysis.datasets_command(repository, ANALYSIS)
    for name in ("b=1.yaml", "a.yaml"):
        path = repository / "analyses" / ANALYSIS / "datasets" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("", encoding="utf-8")
    command = run_analysis.datasets_command(repository, ANALYSIS, checksums=True)
    assert command[:2] == ["bash", "-c"]
    assert f"for manifest in analyses/{ANALYSIS}/datasets/a.yaml analyses/{ANALYSIS}/datasets/b=1.yaml;" in command[2]
    assert 'python3 -m procyon.datasets check --checksums --manifest "$manifest" || status=1' in command[2]
    monkeypatch.setattr(run_analysis.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert run(repository, "--check-datasets", "--runtime", "docker", "--print-command") == 0
    printed = capsys.readouterr().out
    assert printed.startswith("docker run --rm") and "procyon.datasets check --manifest" in printed
