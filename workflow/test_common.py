"""Tests of the workflow preamble. Skipped where Snakemake is not installed."""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys

import pytest
import yaml

pytest.importorskip("snakemake")

ROOT = pathlib.Path(__file__).resolve().parents[1]
ANALYSIS = "Inclusive/Example"
SNAKEFILE = """\
include: "../../../workflow/common.smk"

import procyon

assert pathlib.Path(HERE, "Snakefile").is_file() and PROJECT["plans"]["lock"]

rule ci:
    input:
        f"{RESULTS}/probe.yaml",

rule probe:
    input:
        plan=PLAN_FILE,
    output:
        f"{RESULTS}/probe.yaml",
    params:
        analysis=ANALYSIS,
        bins=PLAN["parameters"]["bins"],
    shell:
        "python3 -c 'import procyon; print(\\"analysis: {params.analysis}\\\\nbins: {params.bins}\\")' > {output}"
"""


@pytest.fixture
def repository(tmp_path: pathlib.Path) -> pathlib.Path:
    for name in ("procyon.toml", "workflow/common.smk", "procyon/__init__.py"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    analysis = tmp_path / "analyses" / ANALYSIS
    analysis.mkdir(parents=True)
    (analysis / "Snakefile").write_text(SNAKEFILE, encoding="utf-8")
    return tmp_path


def write_plan(repository: pathlib.Path, directory: str, identifier: str = ANALYSIS) -> None:
    plan = repository / "plans" / directory / ANALYSIS / "analysis.yaml"
    plan.parent.mkdir(parents=True)
    container = {"image": "registry.example.org/image", "digest": "sha256:" + "0" * 64}
    document = {"id": identifier, "parameters": {"bins": 5}, "environment": {"container": container}}
    plan.write_text(yaml.safe_dump(document), encoding="utf-8")


def snakemake(repository: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    command = [sys.executable, "-m", "snakemake", "--snakefile", f"analyses/{ANALYSIS}/Snakefile", "--cores", "1"]
    return subprocess.run(
        [*command, *args], cwd=repository, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False
    )


@pytest.mark.parametrize("directory", ["ProcyonAnalyses", "Completed"])
def test_plan_library_and_results_layout(repository: pathlib.Path, directory: str):
    write_plan(repository, directory)
    done = snakemake(repository, "ci")
    assert done.returncode == 0, done.stdout
    produced = repository / "results" / ANALYSIS / "ci" / "probe.yaml"
    assert yaml.safe_load(produced.read_text()) == {"analysis": ANALYSIS, "bins": 5}
    done = snakemake(repository, "--config", "sample=full", "--", "ci")
    assert done.returncode == 0, done.stdout
    assert (repository / "results" / ANALYSIS / "full" / "probe.yaml").is_file()


def test_missing_plan_wrong_id_and_bad_sample_stop_the_workflow(repository: pathlib.Path):
    done = snakemake(repository, "-n", "ci")
    assert done.returncode != 0 and "no plan Inclusive/Example" in done.stdout
    write_plan(repository, "ProcyonAnalyses", identifier="Inclusive/Other")
    done = snakemake(repository, "-n", "ci")
    assert done.returncode != 0 and "has id 'Inclusive/Other'" in done.stdout
    shutil.rmtree(repository / "plans")
    write_plan(repository, "ProcyonAnalyses")
    done = snakemake(repository, "-n", "--config", "sample=half", "--", "ci")
    assert done.returncode != 0 and "sample must be 'ci' or 'full'" in done.stdout


def test_the_container_is_the_plans_unless_a_local_copy_is_named(repository: pathlib.Path):
    write_plan(repository, "ProcyonAnalyses")
    probe = "\nprint('CONTAINER', workflow.modifier.global_container_img)\n"
    snakefile = repository / "analyses" / ANALYSIS / "Snakefile"
    snakefile.write_text(snakefile.read_text(encoding="utf-8") + probe, encoding="utf-8")
    done = snakemake(repository, "-n", "ci")
    assert "CONTAINER docker://registry.example.org/image@sha256:" + "0" * 64 in done.stdout, done.stdout
    done = snakemake(repository, "-n", "--config", "container_image=/cvmfs/images/eic_xl:1", "--", "ci")
    assert "CONTAINER /cvmfs/images/eic_xl:1" in done.stdout, done.stdout
