#!/usr/bin/env python3
"""Look for what the register of stack requests does not yet record.

    python3 scripts/stack_probe.py container
    python3 scripts/stack_probe.py observe --tag TAG --out observed.yaml
    python3 scripts/stack_probe.py report --register requests.yaml --observed observed.yaml

A capability Procyon asked the shared EIC software for arrives in stages: released by its home
project, built into a container, produced in a simulation campaign. The plans repository's
register (``StackRequests/requests.yaml``) records the stage each request has reached, by hand.
This script looks at the world instead:

``container``  prints, as ``tag=`` and ``image=`` lines, the newest stable tag of the container
               image ``procyon.toml`` names, read from the registry.
``observe``    runs inside that container. It records the version of each home project's software
               the container carries, and the collections in one reconstructed file of each of the
               newest campaigns on the storage.
``report``     compares those observations, and the releases of the home projects on GitHub, with
               the register, and prints a Markdown table. Exit status is 1 when the register is
               behind what was found, or records a stage that was looked for and not found.

It changes nothing and files nothing. A stage the register does not record is a human's to
record, and what an analysis runs is the plan's to decide.

``GITHUB_TOKEN`` in the environment, if set, authenticates the requests to the GitHub API.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

import check_layout
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
API = "https://api.github.com"
ORDER = ("proposed", "requested", "accepted", "released", "in_container", "in_campaign")
STAGES = ORDER[3:]
CLOSED = ("declined", "withdrawn")
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+)+")
CAMPAIGN = re.compile(r"[0-9]+(?:\.[0-9]+)*")
PULL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([0-9]+)")
TIMEOUT = 60
LISTINGS = 60


class ProbeError(RuntimeError):
    """Something the probe needs could not be read."""


def version(text: object) -> tuple[int, ...] | None:
    """The first dotted version number in a text, as a tuple of integers."""
    found = VERSION.search(text) if isinstance(text, str) else None
    return tuple(int(part) for part in found.group().split(".")) if found else None


def get(url: str, headers: dict[str, str] | None = None) -> tuple[int, dict, object]:
    """The status, the headers and the decoded JSON body of a GET. A 404 is an answer, not an error."""
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return response.status, dict(response.headers), json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return 404, dict(error.headers), None
        raise ProbeError(f"{url}: HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        raise ProbeError(f"{url}: {error}") from error


def github(path: str) -> object:
    """A GitHub REST resource, or None where there is none."""
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    return get(f"{API}/{path}", headers)[2]


# --- container: the newest stable tag ---------------------------------------------------------


def registry_tags(image: str, fetch=get) -> list[str]:
    """Every tag of an image, from its registry's own listing."""
    host, _, name = image.partition("/")
    token = fetch(f"https://{host}/token?scope=repository:{name}:pull")[2]
    if not isinstance(token, dict) or not token.get("token"):
        raise ProbeError(f"{host} issued no token for {name}")
    headers = {"Authorization": f"Bearer {token['token']}"}
    url, tags = f"https://{host}/v2/{name}/tags/list?n=1000", []
    while url:
        _, response_headers, body = fetch(url, headers)
        if not isinstance(body, dict):
            raise ProbeError(f"{url}: no tag list")
        tags += body.get("tags") or []
        link = re.search(r'<([^>]+)>;\s*rel="next"', response_headers.get("Link") or response_headers.get("link") or "")
        url = urllib.parse.urljoin(f"https://{host}", link.group(1)) if link else None
    return tags


def newest(tags: list[str], pattern: str) -> str:
    """The tag with the highest version among those the pattern accepts."""
    stable = [tag for tag in tags if re.fullmatch(pattern, tag) and version(tag)]
    if not stable:
        raise ProbeError(f"no tag matches {pattern}")
    return max(stable, key=version)


# --- observe: inside the newest container -----------------------------------------------------


def installed_versions(commands: dict[str, str]) -> dict[str, str]:
    """The version each home project's command reports here; a command that fails reports none."""
    found = {}
    for home, command in commands.items():
        try:
            done = subprocess.run(command.split(), capture_output=True, text=True, timeout=TIMEOUT, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        match = VERSION.search(done.stdout + done.stderr)
        if match:
            found[home] = match.group()
    return found


def campaign_tags(names: list[str], limit: int) -> list[str]:
    """The newest campaign tags among the entries of the storage's directory of campaigns."""
    return sorted((name for name in names if CAMPAIGN.fullmatch(name)), key=version, reverse=True)[:limit]


def first_file(url: str, listing, suffix: str = ".root") -> str | None:
    """The first file under a directory, depth first in the order of the names, within a budget of listings."""
    pending = [url]
    for _ in range(LISTINGS):
        if not pending:
            return None
        current = pending.pop()
        entries = sorted(listing(current))
        files = [name for name, _, is_directory in entries if not is_directory and name.endswith(suffix)]
        if files:
            return f"{current}/{files[0]}"
        pending.extend(f"{current}/{name}" for name, _, is_directory in reversed(entries) if is_directory)
    return None


def collections_of(url: str) -> list[str]:
    """The collections of a reconstructed file: the branches of its event tree, without their parts."""
    import uproot

    with uproot.open(url) as handle:
        return sorted(branch.name for branch in handle["events"].branches if not branch.name.startswith("_"))


def observe(config: dict, tag: str, campaigns: int) -> dict:
    """What the container this runs in, and the newest campaigns on the storage, carry."""
    from procyon import datasets

    probe = config["stack"]["probe"]
    observed = {
        "container": {"image": probe["image"], "tag": tag, "versions": installed_versions(probe["versions"])},
        "campaigns": [],
    }
    base = probe["campaigns"].rstrip("/")
    for name in campaign_tags([entry[0] for entry in datasets.list_directory(base)], campaigns):
        try:
            file = first_file(f"{base}/{name}", datasets.list_directory)
            found = collections_of(file) if file else None
        except Exception as error:  # one unreadable campaign must not hide the others
            file, found = None, None
            print(f"warning: campaign {name}: {type(error).__name__}: {error}", file=sys.stderr)
        observed["campaigns"].append({"tag": name, "file": file, "collections": found})
    return observed


# --- report: the register against what was found ----------------------------------------------


@dataclass
class Finding:
    id: str
    recorded: str
    observed: str | None = None
    verdict: str = "current"
    evidence: list[str] = field(default_factory=list)


def release_of(request: dict, repositories: dict[str, str], api=github) -> tuple[bool | None, str | None, str]:
    """Whether the home project has released the capability: (found, version, evidence).

    Found is None when there is nothing to look for. With ``provides.version`` the release tag
    ``v<version>`` is looked up; otherwise, where ``upstream`` is a pull request of the home
    project, the first release that contains its merge is.
    """
    repository = repositories.get(request.get("home"))
    if repository is None:
        return None, None, f"no release probe for home {request.get('home')}"
    wanted = (request.get("provides") or {}).get("version")
    if wanted:
        if api(f"repos/{repository}/git/ref/tags/v{wanted}") is None:
            return False, str(wanted), f"{repository} has no tag v{wanted}"
        return True, str(wanted), f"{repository} has released v{wanted}"
    pull = PULL.fullmatch(str(request.get("upstream") or ""))
    if pull is None or pull.group(1).lower() != repository.lower():
        return None, None, "no provides.version, and upstream is not a pull request of the home project"
    merged = api(f"repos/{repository}/pulls/{pull.group(2)}")
    if not isinstance(merged, dict) or not merged.get("merged") or not merged.get("merge_commit_sha"):
        return False, None, f"{request['upstream']} is not merged"
    releases = api(f"repos/{repository}/releases?per_page=100") or []
    later = sorted(
        (
            release
            for release in releases
            if not release.get("draft")
            and not release.get("prerelease")
            and version(release.get("tag_name"))
            and str(release.get("published_at") or "") >= str(merged.get("merged_at") or "")
        ),
        key=lambda release: version(release["tag_name"]),
    )
    for release in later:
        compared = api(f"repos/{repository}/compare/{merged['merge_commit_sha']}...{release['tag_name']}")
        if isinstance(compared, dict) and compared.get("status") in ("ahead", "identical"):
            found = VERSION.search(release["tag_name"]).group()
            return True, found, f"{repository} {release['tag_name']} contains the merge of {request['upstream']}"
    return False, None, f"{request['upstream']} is merged; no release contains it yet"


def in_container(request: dict, needed: str | None, container: dict) -> tuple[bool | None, str]:
    """Whether the observed container carries the release the capability needs."""
    home = request.get("home")
    installed = (container.get("versions") or {}).get(home)
    name = f"{container.get('image')}:{container.get('tag')}"
    if installed is None:
        return None, f"no version of {home} was read from {name}"
    if needed is None:
        return None, f"{name} has {home} {installed}; the version that carries the capability is not known"
    carried = version(installed) >= version(needed)
    return carried, f"{name} has {home} {installed}; the capability needs {needed}"


def in_campaign(request: dict, campaigns: list[dict]) -> tuple[bool | None, str | None, str]:
    """Whether a campaign's output has the collections: (found, earliest campaign seen with them, evidence)."""
    wanted = (request.get("provides") or {}).get("collections") or []
    read = [campaign for campaign in campaigns if campaign.get("collections") is not None]
    if not wanted:
        return None, None, "no provides.collections to look for"
    if not read:
        return None, None, "no campaign output was read"
    earliest = None
    for campaign in sorted(read, key=lambda campaign: version(campaign["tag"]), reverse=True):
        if set(wanted) - set(campaign["collections"]):
            break
        earliest = campaign
    if earliest is None:
        newest_read = max(read, key=lambda campaign: version(campaign["tag"]))
        missing = sorted(set(wanted) - set(newest_read["collections"]))
        return False, None, f"campaign {newest_read['tag']} lacks {', '.join(missing)} ({newest_read['file']})"
    return True, earliest["tag"], f"campaign {earliest['tag']} has {', '.join(wanted)} ({earliest['file']})"


def judge(request: dict, observed: dict, repositories: dict[str, str], api=github) -> Finding:
    """One request: the furthest stage found, against the stage the register records."""
    recorded = str(request.get("status"))
    finding = Finding(str(request.get("id")), recorded)
    released, needed, evidence = release_of(request, repositories, api)
    results = {"released": released}
    finding.evidence.append(evidence)
    results["in_container"], evidence = in_container(request, needed, observed.get("container") or {})
    finding.evidence.append(evidence)
    results["in_campaign"], _, evidence = in_campaign(request, observed.get("campaigns") or [])
    finding.evidence.append(evidence)
    reached = [stage for stage in STAGES if results[stage]]
    finding.observed = reached[-1] if reached else None
    if finding.observed is not None and ORDER.index(finding.observed) > ORDER.index(recorded):
        finding.verdict = "behind"
    elif recorded in STAGES and results[recorded] is False:
        finding.verdict = "unconfirmed"
    return finding


def report(requests: list[dict], observed: dict, repositories: dict[str, str], api=github) -> list[Finding]:
    return [
        judge(request, observed, repositories, api)
        for request in requests
        if isinstance(request, dict) and request.get("status") in ORDER
    ]


def render(findings: list[Finding], observed: dict) -> str:
    container = observed.get("container") or {}
    read = [campaign["tag"] for campaign in observed.get("campaigns") or [] if campaign.get("collections") is not None]
    lines = [
        "## Stack requests against the stack",
        "",
        f"Container looked at: `{container.get('image')}:{container.get('tag')}`. "
        f"Campaigns read: {', '.join(read) if read else 'none'}.",
        "",
    ]
    if not findings:
        return "\n".join([*lines, "The register has no open request."])
    lines += ["| Request | Register | Found | Verdict | Evidence |", "| --- | --- | --- | --- | --- |"]
    words = {
        "behind": "**register is behind**",
        "unconfirmed": "**recorded stage not found**",
        "current": "current",
    }
    for finding in findings:
        evidence = "<br>".join(finding.evidence)
        lines.append(
            f"| `{finding.id}` | {finding.recorded} | {finding.observed or 'nothing'} | "
            f"{words[finding.verdict]} | {evidence} |"
        )
    if any(finding.verdict != "current" for finding in findings):
        lines += [
            "",
            "A human moves the entry in `StackRequests/requests.yaml` of the plans repository, or corrects "
            "it. No analysis changes until its plan is amended.",
        ]
    return "\n".join(lines)


# --- command line ----------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=pathlib.Path, default=ROOT, help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("container", help="print the newest stable tag of the container image")
    observing = commands.add_parser("observe", help="record what this container and the newest campaigns carry")
    observing.add_argument("--tag", required=True, help="the tag of the container this runs in")
    observing.add_argument("--campaigns", type=int, default=3, help="how many of the newest campaigns to read")
    observing.add_argument("--out", type=pathlib.Path, required=True)
    reporting = commands.add_parser("report", help="compare the register with the observations")
    reporting.add_argument("--register", type=pathlib.Path, required=True, help="StackRequests/requests.yaml")
    reporting.add_argument("--observed", type=pathlib.Path, required=True, help="the file `observe` wrote")
    args = parser.parse_args(argv)
    config = check_layout.load_config(args.root.resolve())
    probe = config["stack"]["probe"]
    try:
        if args.command == "container":
            print(f"image={probe['image']}")
            print(f"tag={newest(registry_tags(probe['image']), probe['tags'])}")
            return 0
        if args.command == "observe":
            sys.path.insert(0, str(args.root.resolve()))
            observed = observe(config, args.tag, args.campaigns)
            args.out.write_text(yaml.safe_dump(observed, sort_keys=False), encoding="utf-8")
            read = [campaign["tag"] for campaign in observed["campaigns"] if campaign["collections"] is not None]
            print(f"versions: {observed['container']['versions']}; campaigns read: {read}")
            return 0
        register = yaml.safe_load(args.register.read_text(encoding="utf-8"))
        observed = yaml.safe_load(args.observed.read_text(encoding="utf-8"))
        if not isinstance(register, dict) or not isinstance(register.get("requests"), list):
            raise ProbeError(f"{args.register} is not a register of stack requests")
        if not isinstance(observed, dict):
            raise ProbeError(f"{args.observed} holds no observations")
        findings = report(register["requests"], observed, probe["releases"], github)
    except (ProbeError, OSError, yaml.YAMLError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(render(findings, observed))
    return 1 if any(finding.verdict != "current" for finding in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
