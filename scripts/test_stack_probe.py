"""Tests of the weekly probe of stack requests, against a GitHub, a registry and a storage that are faked."""

from __future__ import annotations

import pathlib
import sys

import pytest
import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import stack_probe

ROOT = pathlib.Path(__file__).resolve().parents[1]
REPOSITORIES = {"EICrecon": "eic/EICrecon"}
PULL = "https://github.com/eic/EICrecon/pull/3101"
MERGE = "a" * 40
BORN = "InclusiveKinematicsTruthBorn"
OBSERVED = {
    "container": {"image": "ghcr.io/eic/eic_xl", "tag": "26.12.0-stable", "versions": {"EICrecon": "1.44.0"}},
    "campaigns": [
        {"tag": "26.07.4", "file": "root://host//RECO/26.07.4/a.root", "collections": ["MCParticles"]},
        {"tag": "26.07.3", "file": "root://host//RECO/26.07.3/a.root", "collections": ["MCParticles"]},
    ],
}


def request(**changes) -> dict:
    entry = {"id": "truth-lepton-line", "home": "EICrecon", "status": "requested", "upstream": PULL,
             "provides": {"version": "1.44.0", "collections": [BORN]}}
    entry.update(changes)
    return {key: value for key, value in entry.items() if value is not None}


def api(resources: dict):
    """A GitHub that holds exactly the given resources, and records what was asked of it."""
    asked = []

    def fetch(path: str):
        asked.append(path)
        return resources.get(path)

    fetch.asked = asked
    return fetch


TAGGED = {"repos/eic/EICrecon/git/ref/tags/v1.44.0": {"ref": "refs/tags/v1.44.0"}}
MERGED = {
    "repos/eic/EICrecon/pulls/3101": {"merged": True, "merge_commit_sha": MERGE, "merged_at": "2026-11-13T10:00:00Z"},
    "repos/eic/EICrecon/releases?per_page=100": [
        {"tag_name": "v1.45.0", "published_at": "2026-12-20T00:00:00Z"},
        {"tag_name": "v1.44.0", "published_at": "2026-11-27T00:00:00Z"},
        {"tag_name": "v1.44.0-rc1", "published_at": "2026-11-20T00:00:00Z", "prerelease": True},
        {"tag_name": "v1.43.0", "published_at": "2026-10-30T00:00:00Z"},
    ],
    f"repos/eic/EICrecon/compare/{MERGE}...v1.44.0": {"status": "ahead"},
    f"repos/eic/EICrecon/compare/{MERGE}...v1.45.0": {"status": "ahead"},
}


def test_versions_are_compared_as_numbers():
    assert stack_probe.version("EICrecon version: 1.44.0\nJANA version: 2.4.3") == (1, 44, 0)
    assert stack_probe.version("26.12.0-stable") > stack_probe.version("26.9.1-stable")
    assert stack_probe.version("main") is None and stack_probe.version(None) is None


def test_the_newest_stable_tag_is_read_from_every_page_of_the_registry():
    pages = {
        "https://ghcr.io/token?scope=repository:eic/eic_xl:pull": ({}, {"token": "t"}),
        "https://ghcr.io/v2/eic/eic_xl/tags/list?n=1000": (
            {"Link": '</v2/eic/eic_xl/tags/list?n=1000&last=x>; rel="next"'},
            {"tags": ["26.9.1-stable", "nightly", "26.11.0-stable", "unstable-pr-9"]},
        ),
        "https://ghcr.io/v2/eic/eic_xl/tags/list?n=1000&last=x": ({}, {"tags": ["26.12.0-stable", "26.12.0-stable-x"]}),
    }
    seen = []

    def fetch(url: str, headers: dict | None = None):
        seen.append((url, headers))
        return 200, *pages[url]

    tags = stack_probe.registry_tags("ghcr.io/eic/eic_xl", fetch)
    assert seen[0][1] is None and seen[1][1] == {"Authorization": "Bearer t"} and len(seen) == 3
    pattern = stack_probe.check_layout.load_config(ROOT)["stack"]["probe"]["tags"]
    assert stack_probe.newest(tags, pattern) == "26.12.0-stable"
    with pytest.raises(stack_probe.ProbeError):
        stack_probe.newest(["nightly"], pattern)
    with pytest.raises(stack_probe.ProbeError):
        stack_probe.registry_tags("ghcr.io/eic/eic_xl", lambda url, headers=None: (200, {}, {}))


def test_campaigns_are_ordered_by_version_and_main_is_not_one():
    names = ["main", "26.07.1", "26.07.10", "26.07.4", "25.12.0", "README"]
    assert stack_probe.campaign_tags(names, 3) == ["26.07.10", "26.07.4", "26.07.1"]


def test_a_file_of_a_campaign_is_found_by_descending():
    tree = {
        "base/26.07.4": [("epic_craterlake", 0, True), ("notes.txt", 5, False)],
        "base/26.07.4/epic_craterlake": [("DIS", 0, True), ("BACKGROUNDS", 0, True), ("EXCLUSIVE", 0, True)],
        "base/26.07.4/epic_craterlake/BACKGROUNDS": [("logs", 0, True)],
        "base/26.07.4/epic_craterlake/BACKGROUNDS/logs": [("a.log", 1, False)],
        "base/26.07.4/epic_craterlake/DIS": [("b.root", 9, False), ("a.root", 9, False), ("a.log", 1, False)],
        "base/empty": [],
    }
    assert stack_probe.first_file("base/26.07.4", tree.__getitem__) == "base/26.07.4/epic_craterlake/DIS/a.root"
    assert stack_probe.first_file("base/empty", tree.__getitem__) is None
    assert stack_probe.first_file("loop", lambda url: [("again", 0, True)]) is None


def test_installed_versions_come_from_the_commands_output():
    found = stack_probe.installed_versions({
        "EICrecon": f"{sys.executable} -c print('EICrecon\\x20version:\\x201.44.0')",
        "EDM4eic": f"{sys.executable} -c print('nothing')",
        "other": "a-command-that-does-not-exist-anywhere",
    })
    assert found == {"EICrecon": "1.44.0"}


@pytest.mark.parametrize("entry, resources, expected", [
    (request(), TAGGED, (True, "1.44.0", "eic/EICrecon has released v1.44.0")),
    (request(), {}, (False, "1.44.0", "eic/EICrecon has no tag v1.44.0")),
    (request(provides=None), MERGED, (True, "1.44.0", f"eic/EICrecon v1.44.0 contains the merge of {PULL}")),
    (request(provides=None), {**MERGED, f"repos/eic/EICrecon/compare/{MERGE}...v1.44.0": {"status": "diverged"}},
     (True, "1.45.0", f"eic/EICrecon v1.45.0 contains the merge of {PULL}")),
    (request(provides=None), {"repos/eic/EICrecon/pulls/3101": {"merged": False}},
     (False, None, f"{PULL} is not merged")),
    (request(provides=None), {key: value for key, value in MERGED.items() if "compare" not in key},
     (False, None, f"{PULL} is merged; no release contains it yet")),
    (request(provides=None, upstream="https://github.com/eic/EICrecon/issues/7"), MERGED,
     (None, None, "no provides.version, and upstream is not a pull request of the home project")),
    (request(provides=None, upstream="https://github.com/eic/EDM4eic/pull/3101"), MERGED,
     (None, None, "no provides.version, and upstream is not a pull request of the home project")),
    (request(home="campaign"), TAGGED, (None, None, "no release probe for home campaign")),
])
def test_a_release_is_found_by_its_tag_or_by_the_merge_it_contains(entry: dict, resources: dict, expected: tuple):
    assert stack_probe.release_of(entry, REPOSITORIES, api(resources)) == expected


def test_a_release_before_the_merge_is_not_asked_about():
    fetch = api(MERGED)
    stack_probe.release_of(request(provides=None), REPOSITORIES, fetch)
    assert not any("v1.43.0" in path or "rc1" in path for path in fetch.asked)


def test_the_container_carries_a_release_when_its_version_is_not_older():
    container = OBSERVED["container"]
    assert stack_probe.in_container(request(), "1.44.0", container)[0] is True
    assert stack_probe.in_container(request(), "1.9.0", container)[0] is True
    assert stack_probe.in_container(request(), "1.44.1", container)[0] is False
    assert stack_probe.in_container(request(), None, container)[0] is None
    assert stack_probe.in_container(request(home="EDM4eic"), "8.0.0", container)[0] is None
    assert stack_probe.in_container(request(), "1.44.0", {})[0] is None


def campaigns(*carrying: str) -> list[dict]:
    return [
        {"tag": tag, "file": f"root://host//RECO/{tag}/a.root",
         "collections": ["MCParticles", BORN] if tag in carrying else ["MCParticles"]}
        for tag in ("26.07.4", "26.07.3", "26.07.2")
    ]


def test_the_earliest_campaign_read_that_has_the_collections_is_named():
    assert stack_probe.in_campaign(request(), campaigns())[:2] == (False, None)
    assert "campaign 26.07.4 lacks InclusiveKinematicsTruthBorn" in stack_probe.in_campaign(request(), campaigns())[2]
    assert stack_probe.in_campaign(request(), campaigns("26.07.4"))[:2] == (True, "26.07.4")
    assert stack_probe.in_campaign(request(), campaigns("26.07.4", "26.07.3"))[:2] == (True, "26.07.3")
    assert stack_probe.in_campaign(request(), campaigns("26.07.4", "26.07.2"))[:2] == (True, "26.07.4")
    assert stack_probe.in_campaign(request(), campaigns("26.07.3"))[:2] == (False, None)
    assert stack_probe.in_campaign(request(provides={"version": "1.44.0"}), campaigns("26.07.4"))[0] is None
    unread = [{"tag": "26.07.4", "file": None, "collections": None}]
    assert stack_probe.in_campaign(request(), unread)[0] is None


def with_campaign() -> dict:
    return {**OBSERVED, "campaigns": campaigns("26.07.4")}


@pytest.mark.parametrize("entry, observed, resources, found, verdict", [
    (request(), OBSERVED, TAGGED, "in_container", "behind"),
    (request(status="released"), OBSERVED, TAGGED, "in_container", "behind"),
    (request(status="in_container"), OBSERVED, TAGGED, "in_container", "current"),
    (request(status="in_container"), with_campaign(), TAGGED, "in_campaign", "behind"),
    (request(status="in_campaign"), with_campaign(), TAGGED, "in_campaign", "current"),
    (request(status="in_campaign"), OBSERVED, TAGGED, "in_container", "unconfirmed"),
    (request(status="in_container", provides={"version": "1.45.0"}), OBSERVED,
     {"repos/eic/EICrecon/git/ref/tags/v1.45.0": {}}, "released", "unconfirmed"),
    (request(status="released"), OBSERVED, {}, "in_container", "behind"),
    (request(status="accepted", provides={"version": "1.46.0"}), OBSERVED, {}, None, "current"),
    (request(status="proposed", upstream=None, provides=None), OBSERVED, {}, None, "current"),
    (request(status="in_campaign", home="campaign", provides=None), OBSERVED, {}, None, "current"),
])
def test_the_register_is_judged_against_the_furthest_stage_found(
    entry: dict, observed: dict, resources: dict, found: str | None, verdict: str
):
    finding = stack_probe.judge(entry, observed, REPOSITORIES, api(resources))
    assert (finding.observed, finding.verdict) == (found, verdict)
    assert len(finding.evidence) == 3


def test_closed_requests_are_not_probed_and_the_report_names_what_was_looked_at():
    entries = [request(), request(id="gone", status="withdrawn"), request(id="no", status="declined"), "text"]
    findings = stack_probe.report(entries, OBSERVED, REPOSITORIES, api(TAGGED))
    assert [finding.id for finding in findings] == ["truth-lepton-line"]
    text = stack_probe.render(findings, OBSERVED)
    assert "Container looked at: `ghcr.io/eic/eic_xl:26.12.0-stable`. Campaigns read: 26.07.4, 26.07.3." in text
    assert "| `truth-lepton-line` | requested | in_container | **register is behind** |" in text
    assert "ghcr.io/eic/eic_xl:26.12.0-stable has EICrecon 1.44.0; the capability needs 1.44.0" in text
    assert "A human moves the entry" in text
    assert stack_probe.render([], OBSERVED).endswith("The register has no open request.")


def test_the_report_command_fails_only_when_the_register_disagrees(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    register, observed = tmp_path / "requests.yaml", tmp_path / "observed.yaml"
    observed.write_text(yaml.safe_dump(OBSERVED), encoding="utf-8")
    monkeypatch.setattr(stack_probe, "github", api(TAGGED))
    arguments = ["report", "--register", str(register), "--observed", str(observed)]
    register.write_text(yaml.safe_dump({"schema_version": 1, "requests": []}), encoding="utf-8")
    assert stack_probe.main(arguments) == 0
    register.write_text(yaml.safe_dump({"schema_version": 1, "requests": [request(status="in_container")]}))
    assert stack_probe.main(arguments) == 0
    register.write_text(yaml.safe_dump({"schema_version": 1, "requests": [request()]}), encoding="utf-8")
    assert stack_probe.main(arguments) == 1
    assert "**register is behind**" in capsys.readouterr().out
    register.write_text("requests: {}\n", encoding="utf-8")
    assert stack_probe.main(arguments) == 2
    assert "is not a register of stack requests" in capsys.readouterr().err
