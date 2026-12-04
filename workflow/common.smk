"""Shared preamble of every Procyon analysis workflow. Human-owned.

Each analysis is a Snakemake workflow of its own, run from the repository root:

    snakemake --snakefile analyses/<Area>/<AnalysisName>/Snakefile --config sample=ci --cores 1 ci

Its Snakefile includes this file first:

    include: "../../../workflow/common.smk"

and from then on has:

    ANALYSIS    "<Area>/<AnalysisName>", from the Snakefile's own location
    SAMPLE      "ci" or "full" (--config sample=...; default "ci")
    PLAN_FILE   path of the plan's analysis.yaml in the pinned plans checkout
                (--config plans=DIR; default ./plans). List it as an input of every rule that
                uses a value from PLAN.
    PLAN        that file, parsed. The plan is the configuration: read values from here.
    STACK       the plan's `stack` block by request id (empty when the plan has none): for each
                capability a target takes from a stand-in or from the stack, what the plan has
                it run at this commit (`source`, `cross_check`). Branch on this, never on what
                the container happens to contain.
    RESULTS     "results/<Area>/<AnalysisName>/<SAMPLE>", where every output goes
    HERE        the analysis directory, as a path from the repository root
    PROJECT     procyon.toml, parsed

It also declares the plan's container, by digest, as the container of every rule. Snakemake uses
that only when it runs from the host (scripts/run_analysis.py with --profile or the Slurm
options); a run that is already inside the container ignores it. A rule body is a `shell:`
command, never `run:` or `script:`, which Snakemake would execute outside the container.

The shared library `procyon` is importable from the Snakefile, from scripts and from rules. Nothing
here contains analysis logic.
"""

import pathlib
import shlex
import sys
import tomllib

import yaml
from snakemake.exceptions import WorkflowError
from snakemake.shell import shell

REPOSITORY = pathlib.Path(workflow.current_basedir).parent
PROJECT = tomllib.loads((REPOSITORY / "procyon.toml").read_text(encoding="utf-8"))

try:
    ANALYSIS = pathlib.Path(workflow.basedir).relative_to(REPOSITORY / "analyses").as_posix()
except ValueError:
    ANALYSIS = ""
if ANALYSIS.count("/") != 1:
    raise WorkflowError(f"{workflow.basedir} is not an analysis directory analyses/<Area>/<AnalysisName>")

SAMPLE = config.get("sample", "ci")
if SAMPLE not in ("ci", "full"):
    raise WorkflowError(f"sample must be 'ci' or 'full', not {SAMPLE!r}")

_plans = pathlib.Path(config.get("plans", REPOSITORY / "plans"))
_candidates = [
    _plans / PROJECT["plans"][directory] / ANALYSIS / "analysis.yaml"
    for directory in ("active_dir", "completed_dir")
]
PLAN_FILE = next((str(path) for path in _candidates if path.is_file()), None)
if PLAN_FILE is None:
    raise WorkflowError(
        f"no plan {ANALYSIS} under {_plans}; fetch the pinned plans with scripts/fetch_plans.py"
    )
with open(PLAN_FILE, encoding="utf-8") as _stream:
    PLAN = yaml.safe_load(_stream)
if PLAN.get("id") != ANALYSIS:
    raise WorkflowError(f"{PLAN_FILE} has id {PLAN.get('id')!r}, not {ANALYSIS!r}")
STACK = {entry["request"]: entry for entry in PLAN.get("stack") or []}

# --config container_image=<path> names a local copy of that image (scripts/run_analysis.py passes
# the unpacked copy on CVMFS after checking that it was built from the pinned digest).
container: config.get("container_image") or "docker://{image}@{digest}".format(**PLAN["environment"]["container"])

RESULTS = f"results/{ANALYSIS}/{SAMPLE}"
HERE = f"analyses/{ANALYSIS}"

# The shared library, for the Snakefile itself and for every rule's command. The command's
# prefix is evaluated where the command runs, so it also holds when Snakemake starts the job in
# a container that does not inherit this process's environment.
if str(REPOSITORY) not in sys.path:
    sys.path.insert(0, str(REPOSITORY))
# Snakemake formats the prefix like a rule's command: literal braces are doubled.
_library = shlex.quote(str(REPOSITORY)).replace("{", "{{").replace("}", "}}")
shell.prefix("export PYTHONPATH=" + _library + "${{PYTHONPATH:+:$PYTHONPATH}}; ")
