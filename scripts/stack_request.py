#!/usr/bin/env python3
"""Draft, for a human to file, the request that the shared EIC software provide a capability.

    python3 scripts/stack_request.py [--plans plans]          # the declared gaps and their requests
    python3 scripts/stack_request.py <id> [--plans plans]     # the draft for one gap, as Markdown

A stack gap is a capability the shared software lacks and this repository stands in for; the gaps
are declared in ``procyon/stack_gaps.yaml``. Whether the shared version is asked for is a human
decision, recorded in the plans repository's register of stack requests. This script files
nothing and contacts nothing: it assembles what the declaration already holds — the specification,
the reference implementation and its validation, each as a link to the commit checked out here —
into a text for a person to read, correct and submit in their own name.

``--plans`` is the checkout ``scripts/fetch_plans.py`` makes. Exit status is 0, 1 when the
declarations are malformed or the gap is not declared, and 2 when the checkout cannot be read.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

import check_layout

ROOT = pathlib.Path(__file__).resolve().parents[1]
GITHUB = "https://github.com"
NOTICE = (
    "<!-- A draft assembled by scripts/stack_request.py from the declaration in {gaps}.\n"
    "     For a human to read, correct and file in their own name. An agent does not file it. -->"
)


def blob(repository: str, commit: str, path: str) -> str:
    return f"{GITHUB}/{repository}/blob/{commit}/{path}"


def listing(gaps: list[dict], requests: dict[str, dict]) -> str:
    """One line per declared gap: its id, its home, and where its request stands."""
    if not gaps:
        return "no stack gap is declared"
    lines = []
    for gap in gaps:
        request = requests.get(gap["id"])
        state = "not in the register" if request is None else str(request.get("status"))
        if request is not None and request.get("upstream"):
            state += f" ({request['upstream']})"
        lines.append(f"{gap['id']}\t{gap['home']}\t{state}")
    return "\n".join(lines)


def draft(gap: dict, request: dict | None, config: dict, plans: pathlib.Path, commit: str, pin: str) -> str:
    """The Markdown text of the request for one declared gap."""
    code, plans_repository = config["repositories"]["content"], config["repositories"]["plans"]
    title = request["title"] if request is not None and request.get("title") else gap["id"]
    needs = []
    for item in gap["needed_by"]:
        titles = check_layout.plan_targets(plans, config, item["analysis"]) or {}
        plan_path = check_layout.find_plan(plans, config, item["analysis"])
        where = plan_path.parent.relative_to(plans).as_posix() if plan_path is not None else ""
        link = item["analysis"]
        if where:
            link = f"[{link}]({blob(plans_repository, pin, where + '/README.md')})"
        target_title = titles.get(item["target"], "")
        needs.append(f"- {link}, target {item['target']}" + (f": {target_title}" if target_title else ""))
    implementation = [f"- [`{path}`]({blob(code, commit, path)})" for path in gap["paths"]]
    validation = [f"- [`{path}`]({blob(code, commit, path)})" for path in gap.get("validation", [])]
    if request is None:
        register = f"No entry for `{gap['id']}` in the register of `{plans_repository}` at the pinned commit."
    else:
        register = f"Entry `{gap['id']}` in the register of `{plans_repository}`: status `{request.get('status')}`."
        if request.get("upstream"):
            register += f" Already filed: {request['upstream']}"
    sections = [
        f"# {title}",
        NOTICE.format(gaps=config["stack"]["gaps"]),
        "## Requested capability",
        gap["summary"].strip(),
        "## Interface",
        gap["interface"].strip(),
        "## Where it would belong",
        str(gap["home"]),
        "## Why it is needed",
        f"[Procyon]({GITHUB}/{code}) implements pre-registered analysis plans. These targets need the capability:",
        "\n".join(needs),
        "## Reference implementation",
        f"An analysis-level implementation, in `{code}` at `{commit}`. It shows the intended behaviour; "
        "it is not proposed as the upstream code.",
        "\n".join(implementation),
        "## Validation",
        "\n".join(validation) if validation else "None recorded in the declaration.",
        "## Record",
        register,
    ]
    return "\n\n".join(sections) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("id", nargs="?", help="the gap to draft the request for; without it, list the gaps")
    parser.add_argument("--plans", type=pathlib.Path, default=None, help="checkout of the plans repository")
    parser.add_argument("--root", type=pathlib.Path, default=ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    plans = (args.plans or root / "plans").resolve()
    config = check_layout.load_config(root)
    try:
        files = check_layout.tracked_files(root)
        commit = check_layout.git_out(root, "rev-parse", "HEAD").strip()
        pin = check_layout.parse_lock((root / config["plans"]["lock"]).read_text(encoding="utf-8"))["commit"]
    except (RuntimeError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if not plans.is_dir():
        print(f"error: no plans checkout at {plans}; run scripts/fetch_plans.py", file=sys.stderr)
        return 2
    errors = check_layout.check_stack_gaps(root, plans, config, files)
    if errors:
        for error in errors:
            print(f"error: {error}", file=sys.stderr)
        return 1
    gaps, _ = check_layout.load_gaps(root, config)
    requests = check_layout.load_requests(plans, config)
    if args.id is None:
        print(listing(gaps, requests))
        return 0
    chosen = [gap for gap in gaps if gap["id"] == args.id]
    if not chosen:
        print(f"error: no stack gap {args.id!r} is declared in {config['stack']['gaps']}", file=sys.stderr)
        return 1
    print(draft(chosen[0], requests.get(args.id), config, plans, commit, pin), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
