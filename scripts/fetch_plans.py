#!/usr/bin/env python3
"""Fetch the plans repository at the commit pinned in ``plans.lock``.

    python3 scripts/fetch_plans.py                # make ./plans a checkout of the pinned commit
    python3 scripts/fetch_plans.py --print        # print 'repository=…' and 'commit=…' lines

The checkout carries the full history and the remote's branches, which
``scripts/check_layout.py`` needs in order to verify that the pin lies on the plans branch.
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from check_layout import ROOT, load_config, parse_lock


def fetch(url: str, commit: str, destination: pathlib.Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(destination), *args], check=True)

    destination.mkdir(parents=True, exist_ok=True)
    if not (destination / ".git").exists():
        git("init", "--quiet")
        git("remote", "add", "origin", url)
    else:
        git("remote", "set-url", "origin", url)
    git("fetch", "--quiet", "--prune", "origin", "+refs/heads/*:refs/remotes/origin/*")
    git("-c", "advice.detachedHead=false", "checkout", "--quiet", "--detach", commit)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--print", action="store_true", help="print the pin and fetch nothing")
    parser.add_argument("--destination", type=pathlib.Path, default=ROOT / "plans")
    parser.add_argument("--url", help="fetch from this URL instead of github.com (for mirrors and tests)")
    parser.add_argument("--root", type=pathlib.Path, default=ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    config = load_config(args.root)
    lock = parse_lock((args.root / config["plans"]["lock"]).read_text(encoding="utf-8"))
    if args.print:
        print(f"repository={lock['repository']}")
        print(f"commit={lock['commit']}")
        return 0
    fetch(args.url or f"https://github.com/{lock['repository']}", lock["commit"], args.destination)
    print(f"plans: {lock['repository']}@{lock['commit']} in {args.destination}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
