#!/usr/bin/env python3
"""Run one analysis in the container its plan pins, and check what it produced.

    python3 scripts/run_analysis.py <Area>/<AnalysisName>                  # the CI sample
    python3 scripts/run_analysis.py <Area>/<AnalysisName> --sample full
    python3 scripts/run_analysis.py <Area>/<AnalysisName> --update-reference

This is the one way an analysis is run: by CI, by an agent, and by an operator on a cluster. It

1. makes ``./plans`` a checkout of the commit ``plans.lock`` pins (``scripts/fetch_plans.py``),
2. reads the container image and digest from the plan,
3. runs the analysis's Snakemake target (``ci`` or ``full``) in that container,
4. for the CI sample, compares the tables with ``reference/ci/`` (``scripts/compare_tables.py``)
   and checks that every acceptance quantity was emitted; for the full sample, evaluates the
   acceptance criteria of the targets that emitted quantities (``scripts/check_acceptance.py``).

The exit status is 0 only if every step succeeded.

Two ways of running, chosen by the options:

**In the container** (the default). The whole Snakemake run happens inside the container, started
with the runtime ``--runtime`` names: ``apptainer``, ``docker``, ``podman``, or ``none`` when the
caller is already inside the container (``eic-shell``). Without ``--runtime``, the first of
``apptainer``, ``docker``, ``podman`` found on ``PATH`` is used. The Snakemake that runs is the
container's.

**From the host** (with ``--profile``, or with ``--slurm-account`` or ``--slurm-partition`` for
the full sample). Snakemake runs on the host and starts each job in the plan's container through
Apptainer (``--software-deployment-method apptainer``); with the Slurm options it submits the jobs
through its Slurm executor. This needs ``snakemake`` with ``pyyaml`` on the host (and
``snakemake-executor-plugin-slurm`` for Slurm), a repository checkout on a filesystem the compute
nodes see, and ``--runtime apptainer``.

Under Apptainer the image is, by default, the unpacked copy on CVMFS that ``procyon.toml`` names
for the plan's image (``[container.cvmfs]``), used as it is, with nothing to build. It is used
only if it is the pinned image: the digest it was built from, which Apptainer records in the
image's ``.singularity.d/labels.json``, must be the digest the plan pins. Where there is no such
copy, the image is built from the registry by digest, once, into Apptainer's cache (about 14 GB
and twelve minutes). ``--image-source cvmfs`` requires the CVMFS copy, ``--image-source registry``
never uses it; the default ``auto`` comes from ``PROCYON_IMAGE_SOURCE``.

Under Apptainer the container gets neither the caller's environment nor the caller's home
directory, in either way of running, so that what a login node has loaded cannot reach a result.
Its home is a directory of the checkout instead.
The Slurm options are ignored for the CI sample, which is small enough to run where the caller is.

Defaults come from the environment, so that a worker's operator sets them once:
``PROCYON_CONTAINER_RUNTIME``, ``PROCYON_APPTAINER_CACHEDIR`` (exported as
``APPTAINER_CACHEDIR``), ``PROCYON_SNAKEMAKE_PROFILE``, ``PROCYON_SLURM_ACCOUNT``,
``PROCYON_SLURM_PARTITION``, ``PROCYON_IMAGE_SOURCE``.

``--check-datasets`` runs no workflow: it compares every dataset manifest of the analysis with
the storage and the catalogue as they are now (``python3 -m procyon.datasets check``), in the
container; with ``--checksums`` it reads every file and recomputes its checksum.

``--update-reference`` replaces ``reference/ci/`` by the tables the run produced instead of
comparing with it. ``--print-command`` prints the command that would run the workflow and runs
nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import check_layout
import fetch_plans

ROOT = check_layout.ROOT
RUNTIMES = ("apptainer", "docker", "podman")
IMAGE_SOURCES = ("auto", "cvmfs", "registry")
# Apptainer records the digest of the registry image an unpacked image was built from.
DIGEST_LABEL = "org.opencontainers.image.base.digest"
# Apptainer passes the caller's environment and home directory into the container unless told not
# to; a module loaded on a login node or a package under ~/.local would then change a result. The
# container gets an empty home of its own instead, below the repository's ignored .snakemake/.
APPTAINER_HOME = ".snakemake/home"
DOCKER_IDENTITY = ("-e", "HOME=/tmp", "-e", "USER=procyon", "-e", "LOGNAME=procyon")


class RunError(Exception):
    """The run cannot be started as asked."""


def find_runtime(requested: str | None, which=None) -> str:
    """The container runtime to use: the one requested, or the first of ``RUNTIMES`` on ``PATH``."""
    which = which or shutil.which
    if requested:
        if requested != "none" and which(requested) is None:
            raise RunError(f"the container runtime {requested} is not on PATH")
        return requested
    for runtime in RUNTIMES:
        if which(runtime):
            return runtime
    raise RunError(
        "none of apptainer, docker, podman is on PATH; inside the plan's container, pass --runtime none"
    )


def image_of(plan: dict) -> str:
    """``<image>@<digest>`` of the container a plan pins."""
    container = plan["environment"]["container"]
    return f"{container['image']}@{container['digest']}"


def cvmfs_image(plan: dict, config: dict) -> tuple[pathlib.Path | None, str]:
    """The unpacked copy of the plan's image on CVMFS if it is the pinned image; else None and why not."""
    container = plan["environment"]["container"]
    template = config.get("container", {}).get("cvmfs", {}).get(container["image"])
    if not template:
        return None, f"procyon.toml names no CVMFS copy of {container['image']}"
    if "{tag}" in template and not container.get("tag"):
        return None, "the plan's container has no tag to find a CVMFS copy by"
    path = pathlib.Path(template.format(tag=container.get("tag")))
    try:
        built_from = json.loads((path / ".singularity.d" / "labels.json").read_text(encoding="utf-8")).get(DIGEST_LABEL)
    except (OSError, ValueError):
        return None, f"{path} is not there, or does not say which image it was built from"
    if built_from != container["digest"]:
        return None, f"{path} was built from {built_from}, and the plan pins {container['digest']}"
    return path, ""


def apptainer_image(plan: dict, config: dict, source: str) -> str:
    """What Apptainer is given for the plan's image: the verified copy on CVMFS, or the registry by digest."""
    if source != "registry":
        path, reason = cvmfs_image(plan, config)
        if path is not None:
            return str(path)
        if source == "cvmfs":
            raise RunError(reason)
        print(f"note: {reason}; Apptainer builds the image from the registry", file=sys.stderr)
    return f"docker://{image_of(plan)}"


def runs_from_host(sample: str, profile: str | None, slurm: dict[str, str]) -> bool:
    """Whether Snakemake runs on the host and starts each job in the container itself."""
    return bool(profile) or (sample == "full" and bool(slurm))


def snakemake_command(
    analysis: str,
    sample: str,
    plans: pathlib.Path,
    cores: int,
    profile: str | None = None,
    slurm: dict[str, str] | None = None,
    jobs: int | None = None,
    apptainer_prefix: str | None = None,
    binds: tuple[pathlib.Path, ...] = (),
    container_image: str | None = None,
) -> list[str]:
    """The Snakemake command line of one run; see the module documentation for the two ways."""
    slurm = slurm if sample == "full" and slurm else {}
    command = [
        "snakemake",
        "--snakefile", f"analyses/{analysis}/Snakefile",
        "--config", f"sample={sample}", f"plans={plans.as_posix()}",
    ]  # fmt: skip
    if runs_from_host(sample, profile, slurm):
        if container_image and not container_image.startswith("docker://"):
            command.append(f"container_image={container_image}")  # still --config: a local, verified image
        # Snakemake makes the working directory the container's home; the rest of the caller's
        # environment is kept out. The '=' keeps argparse from reading the value as options.
        arguments = ["--cleanenv", *(argument for path in binds for argument in ("--bind", str(path)))]
        command += ["--software-deployment-method", "apptainer", f"--apptainer-args={shlex.join(arguments)}"]
        if apptainer_prefix:
            command += ["--apptainer-prefix", apptainer_prefix]
    if profile:
        command += ["--profile", profile]
    if slurm:
        command += ["--executor", "slurm", "--jobs", str(jobs or 100)]
        command += ["--default-resources", *(f"slurm_{key}={value}" for key, value in sorted(slurm.items()))]
    else:
        command += ["--cores", str(cores)]
    return [*command, sample]


def container_command(
    runtime: str, image: str, root: pathlib.Path, binds: list[pathlib.Path], inner: list[str]
) -> list[str]:
    """Wrap a command so that it runs in the image, in ``root``, with ``root`` and ``binds`` visible.

    ``image`` is what the runtime is given: ``<image>@<digest>`` for Docker and Podman, and for
    Apptainer the result of ``apptainer_image``.

    The directories keep their paths inside the container, so that paths in logs and in
    Snakemake's metadata mean the same inside and outside.
    """
    script = shlex.join(inner)
    paths = [root, *(path for path in binds if not path.is_relative_to(root))]
    if runtime == "none":
        return inner
    if runtime == "apptainer":
        binding = [argument for path in paths for argument in ("--bind", str(path))]
        isolation = ["--cleanenv", "--home", str(root / APPTAINER_HOME)]
        return ["apptainer", "exec", *isolation, *binding, "--pwd", str(root), image, "bash", "-c", script]
    if runtime in ("docker", "podman"):
        binding = [argument for path in paths for argument in ("-v", f"{path}:{path}")]
        # Files the run writes belong to the caller, not to root. The caller has no entry in the
        # container's user database, so the names that would be looked up there are given.
        user = ["--user", f"{os.getuid()}:{os.getgid()}", *DOCKER_IDENTITY] if runtime == "docker" else []
        return [runtime, "run", "--rm", *user, *binding, "-w", str(root), image, "bash", "-c", script]
    raise RunError(f"unknown container runtime {runtime!r}")


def datasets_command(root: pathlib.Path, analysis: str, checksums: bool = False) -> list[str]:
    """The command that compares every dataset manifest of an analysis with the storage."""
    manifests = sorted((root / "analyses" / analysis / "datasets").glob("*.yaml"))
    if not manifests:
        raise RunError(f"analyses/{analysis}/datasets holds no manifest")
    check = "python3 -m procyon.datasets check" + (" --checksums" if checksums else "") + ' --manifest "$manifest"'
    names = shlex.join(manifest.relative_to(root).as_posix() for manifest in manifests)
    return ["bash", "-c", f"status=0; for manifest in {names}; do {check} || status=1; done; exit $status"]


def ensure_plans(root: pathlib.Path, plans: pathlib.Path) -> None:
    """Make ``plans`` a checkout of the pinned commit, fetching only when it is not one already."""
    config = check_layout.load_config(root)
    lock = check_layout.parse_lock((root / config["plans"]["lock"]).read_text(encoding="utf-8"))
    head = subprocess.run(
        ["git", "-C", str(plans), "rev-parse", "--verify", "--quiet", "HEAD"], capture_output=True, text=True
    )
    if (plans / ".git").exists() and head.returncode == 0 and head.stdout.strip() == lock["commit"]:
        return
    fetch_plans.fetch(f"https://github.com/{lock['repository']}", lock["commit"], plans)


def produced_tables(results: pathlib.Path) -> list[pathlib.Path]:
    """The result tables and acceptance files of a run, as paths below ``results``."""
    return sorted(path.relative_to(results) for path in results.rglob("*.yaml"))


def update_reference(results: pathlib.Path, reference: pathlib.Path) -> list[pathlib.Path]:
    """Make ``reference`` hold exactly the tables under ``results``; returns their relative paths."""
    tables = produced_tables(results)
    if not tables:
        raise RunError(f"{results} holds no tables")
    if reference.exists():
        shutil.rmtree(reference)
    for table in tables:
        (reference / table).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(results / table, reference / table)
    return tables


def step(title: str, command: list[str], root: pathlib.Path, environment: dict[str, str] | None = None) -> bool:
    print(f"== {title}\n   {shlex.join(command)}", flush=True)
    return subprocess.run(command, cwd=root, env=environment).returncode == 0


def main(argv: list[str] | None = None) -> int:
    environ = os.environ
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("analysis", help="<Area>/<AnalysisName>")
    parser.add_argument("--sample", choices=("ci", "full"), default="ci")
    parser.add_argument(
        "--runtime", choices=(*RUNTIMES, "none"), default=environ.get("PROCYON_CONTAINER_RUNTIME") or None,
        help="default: $PROCYON_CONTAINER_RUNTIME, else the first of apptainer, docker, podman on PATH",
    )  # fmt: skip
    parser.add_argument(
        "--image-source", choices=IMAGE_SOURCES, default=environ.get("PROCYON_IMAGE_SOURCE") or "auto",
        help="under Apptainer: the verified copy on CVMFS, the registry, or (auto) the first where there is one",
    )  # fmt: skip
    parser.add_argument("--cores", type=int, default=os.cpu_count() or 1, help="default: all")
    parser.add_argument(
        "--profile", default=environ.get("PROCYON_SNAKEMAKE_PROFILE") or None,
        help="a Snakemake profile directory; Snakemake then runs from the host",
    )  # fmt: skip
    parser.add_argument("--slurm-account", default=environ.get("PROCYON_SLURM_ACCOUNT") or None)
    parser.add_argument("--slurm-partition", default=environ.get("PROCYON_SLURM_PARTITION") or None)
    parser.add_argument("--jobs", type=int, help="with Slurm: the largest number of jobs queued at once")
    parser.add_argument("--plans", type=pathlib.Path, default=pathlib.Path("plans"), help="default: ./plans")
    parser.add_argument("--update-reference", action="store_true", help="replace reference/ci/ by the produced tables")
    parser.add_argument("--check-datasets", action="store_true", help="compare the dataset manifests with the storage")
    parser.add_argument("--checksums", action="store_true", help="with --check-datasets: recompute every checksum")
    parser.add_argument("--print-command", action="store_true", help="print the workflow command and run nothing")
    parser.add_argument("--root", type=pathlib.Path, default=ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.update_reference and args.sample != "ci":
        parser.error("--update-reference applies to the CI sample only")

    root = args.root.resolve()
    plans = args.plans if args.plans.is_absolute() else root / args.plans
    slurm = {"account": args.slurm_account, "partition": args.slurm_partition} if args.sample == "full" else {}
    slurm = {key: value for key, value in slurm.items() if value}
    cache = environ.get("PROCYON_APPTAINER_CACHEDIR")
    environment = {**environ, **({"APPTAINER_CACHEDIR": cache} if cache else {})}
    try:
        if not (root / "analyses" / args.analysis / "Snakefile").is_file():
            raise RunError(f"analyses/{args.analysis}/Snakefile does not exist")
        if not args.print_command or not plans.is_dir():
            ensure_plans(root, plans)
        plan_path = check_layout.find_plan(plans, check_layout.load_config(root), args.analysis)
        if plan_path is None:
            raise RunError(f"the pinned plans hold no plan {args.analysis}")
        plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
        runtime = find_runtime(args.runtime)
        image = image_of(plan)
        if runtime == "apptainer":
            image = apptainer_image(plan, check_layout.load_config(root), args.image_source)
        plans_argument = plans.relative_to(root) if plans.is_relative_to(root) else plans
        outside = () if plans.is_relative_to(root) else (plans,)
        inner = snakemake_command(
            args.analysis, args.sample, plans_argument, args.cores, args.profile, slurm, args.jobs, cache, outside,
            image,
        )  # fmt: skip
        if args.check_datasets:
            command = container_command(runtime, image, root, [], datasets_command(root, args.analysis, args.checksums))
        elif runs_from_host(args.sample, args.profile, slurm):
            if runtime != "apptainer":
                raise RunError(
                    "--profile and the Slurm options start each job through Apptainer: use --runtime apptainer"
                )
            command = inner
        else:
            command = container_command(runtime, image, root, [plans], inner)
    except (RunError, subprocess.CalledProcessError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if args.print_command:
        print(shlex.join(command))
        return 0
    if runtime == "apptainer":
        (root / APPTAINER_HOME).mkdir(parents=True, exist_ok=True)

    if args.check_datasets:
        return 0 if step(f"{args.analysis}: dataset manifests against the storage", command, root, environment) else 1
    results = root / "results" / args.analysis / args.sample
    reference = root / "analyses" / args.analysis / "reference" / "ci"
    if not step(f"{args.analysis}: the {args.sample} target in {image}", command, root, environment):
        print(f"error: the {args.sample} target failed", file=sys.stderr)
        return 1
    script = [sys.executable, str(pathlib.Path(__file__).resolve().parent / "check_acceptance.py")]
    acceptance = [*script, "--plan", str(plan_path), "--values", str(results / "acceptance")]
    passed = True
    if args.sample == "ci":
        if args.update_reference:
            tables = update_reference(results, reference)
            print(f"== {reference.relative_to(root)} now holds {len(tables)} table(s)")
        else:
            compare = [sys.executable, str(pathlib.Path(__file__).resolve().parent / "compare_tables.py")]
            compare += ["--reference", str(reference), "--produced", str(results)]
            passed &= step("tables against reference/ci", compare, root)
        acceptance.append("--presence-only")
    if (results / "acceptance").is_dir():
        passed &= step("acceptance quantities", acceptance, root)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
