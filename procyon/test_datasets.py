"""Tests of the dataset manifests. Nothing here touches a storage system."""

from __future__ import annotations

import io
import pathlib
import zlib

import pytest
import yaml

from procyon import datasets

PREFIX = "root://server.example:1094//store/EPIC/volatile"


def manifest_file(tmp_path: pathlib.Path, files: list[dict]) -> pathlib.Path:
    path = tmp_path / "evgen.yaml"
    document = {"dataset": "evgen", "identifier": "EPIC/EVGEN/a=1", "file_pattern": "*.root", "files": files}
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


def test_identifier_resolves_below_the_prefix():
    assert datasets.directory_url(PREFIX + "/", "EPIC/EVGEN/DIS/minQ2=1") == PREFIX + "/EVGEN/DIS/minQ2=1"
    for identifier in ("EVGEN/DIS", "/EPIC/EVGEN", "EPIC/../secret"):
        with pytest.raises(datasets.DatasetError):
            datasets.directory_url(PREFIX, identifier)


def test_the_project_configuration_names_a_storage():
    assert datasets.storage_prefix().startswith("root://")


def test_a_dataset_is_the_matching_files_directly_in_its_directory():
    listing = [("b.root", 20, False), ("obsolete", 4096, True), ("a.root", 30, False), ("a.hepmc", 5, False),
               ("old.root", 1, True)]
    assert datasets.select_files(listing, "*.root") == [("a.root", 30), ("b.root", 20)]


def test_the_ci_sample_is_the_smallest_file_then_the_first_by_name():
    assert datasets.smallest([("a", 30), ("c", 20), ("b", 20)]) == "b"


def test_checksum_is_adler32_of_the_bytes():
    data = bytes(range(256)) * 1000
    checksum, length = datasets.adler32_of_stream(io.BytesIO(data), chunk=1000)
    assert (checksum, length) == (f"{zlib.adler32(data):08x}", len(data))
    assert datasets.adler32_of_stream(io.BytesIO(b"")) == ("00000001", 0)


def test_manifest_round_trip_and_samples(tmp_path):
    original = datasets.Manifest(
        "evgen", "EPIC/EVGEN/a=1", "*.root",
        (datasets.FileEntry("a.root", 3, "00000001"), datasets.FileEntry("b.root", 2, "12345678", ci=True)),
    )
    path = tmp_path / "m.yaml"
    path.write_text(yaml.safe_dump(original.to_document(), sort_keys=False), encoding="utf-8")
    loaded = datasets.load_manifest(path)
    assert loaded == original
    assert [entry.name for entry in loaded.sample("ci")] == ["b.root"]
    assert [entry.name for entry in loaded.sample("full")] == ["a.root", "b.root"]
    with pytest.raises(ValueError):
        loaded.sample("all")


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ([{"name": "b", "size": 1, "adler32": "00000001", "ci": True}, {"name": "a", "size": 1, "adler32": "00000001"}],
         "ordered by name"),
        ([{"name": "a", "size": 1, "adler32": "00000001"}], "no file is marked"),
        ([{"name": "a", "size": 1, "adler32": 12345678, "ci": True}], "eight hexadecimal digits"),
        ([{"name": "a", "size": "1", "adler32": "00000001", "ci": True}], "size in bytes"),
    ],
)
def test_a_malformed_manifest_is_rejected(tmp_path, files, message):
    with pytest.raises(datasets.DatasetError, match=message):
        datasets.load_manifest(manifest_file(tmp_path, files))


def test_storage_is_compared_with_the_manifest_entry():
    entry = datasets.FileEntry("a.root", 10, "0a1b2c3d")
    assert datasets.compare_with_entry(entry, 10, "0a1b2c3d") == "size and checksum"
    assert datasets.compare_with_entry(entry, 10, None) == "size"
    with pytest.raises(datasets.DatasetError, match="the storage has 11"):
        datasets.compare_with_entry(entry, 11, "0a1b2c3d")
    with pytest.raises(datasets.DatasetError, match="the storage reports 00000001"):
        datasets.compare_with_entry(entry, 10, "00000001")


def test_checksum_replies_are_parsed():
    assert datasets.parse_checksum("adler32 489672d8\x00") == "489672d8"
    assert datasets.parse_checksum("ADLER32 1F\n") == "0000001f"
    assert datasets.parse_checksum("md5 d41d8cd98f00b204e9800998ecf8427e") is None
    assert datasets.parse_checksum("") is None


def test_check_reports_every_difference(monkeypatch):
    manifest = datasets.Manifest(
        "evgen", "EPIC/EVGEN/a=1", "*.root",
        (datasets.FileEntry("a.root", 3, "00000001", ci=True), datasets.FileEntry("b.root", 2, "12345678"),
         datasets.FileEntry("gone.root", 2, "12345678")),
    )
    listing = [("a.root", 3, False), ("b.root", 5, False), ("new.root", 1, False), ("obsolete", 1, True)]
    seen = []
    monkeypatch.setattr(datasets, "list_directory", lambda url: seen.append(url) or listing)
    errors = datasets.check(manifest, PREFIX)
    assert seen == [PREFIX + "/EVGEN/a=1"]
    assert errors == [
        "new.root: on the storage, not in the manifest",
        "gone.root: in the manifest, not on the storage",
        "b.root: the manifest records 2 bytes, the storage has 5",
    ]
    monkeypatch.setattr(datasets, "remote_checksum", lambda url: ("ffffffff", 0))
    assert "a.root: the manifest records adler32 00000001, the storage reports ffffffff" in datasets.check(
        manifest, PREFIX, checksums=True
    )


RUCIO = "epic:/RECO/1.0/minQ2=1"
LISTING = [
    {"scope": "epic", "name": "/RECO/1.0/minQ2=1/b.root", "bytes": 5, "adler32": "0000000B", "events": 10},
    {"scope": "epic", "name": "/RECO/1.0/minQ2=1/a.root", "bytes": 7, "adler32": "0000000a", "events": 20},
    {"scope": "epic", "name": "/RECO/1.0/minQ2=1/c.root", "bytes": 5, "adler32": "0000000c", "events": None},
]


def test_catalogue_listing_is_ordered_summed_and_digested():
    entries = datasets.catalogue_entries(LISTING)
    assert [entry.name[-6:] for entry in entries] == ["a.root", "b.root", "c.root"]
    assert entries[1].adler32 == "0000000b"
    summary = datasets.summarise_catalogue(entries)
    assert {key: summary[key] for key in ("files", "bytes")} == {"files": 3, "bytes": 17}
    changed = datasets.summarise_catalogue((*entries[:2], datasets.FileEntry(entries[2].name, 5, "0000000d")))
    assert changed["sha256"] != summary["sha256"] and len(summary["sha256"]) == 64
    with pytest.raises(datasets.DatasetError, match="no size or no adler32"):
        datasets.catalogue_entries([{"name": "x", "bytes": 1, "adler32": None}])
    with pytest.raises(datasets.DatasetError, match="twice"):
        datasets.catalogue_entries([LISTING[0], LISTING[0]])
    with pytest.raises(datasets.DatasetError, match="not a Rucio identifier"):
        datasets.split_did("EPIC/EVGEN")


def test_a_replica_on_disk_is_chosen_by_rank():
    pfns = {
        "root://tape.example.org//a": {"type": "TAPE", "priority": 1},
        "root://far.example.org//a": {"type": "DISK", "priority": 3},
        "root://near.example.org//a": {"type": "DISK", "priority": 2},
    }
    assert datasets.choose_replica(pfns) == "root://near.example.org//a"
    assert datasets.choose_replica({"root://tape.example.org//a": {"type": "TAPE", "priority": 1}}) is None


def test_rucio_manifest_pins_the_listing_without_listing_it(tmp_path: pathlib.Path, monkeypatch):
    monkeypatch.setattr(datasets, "rucio_listing", lambda identifier: datasets.catalogue_entries(LISTING))
    plan = {"datasets": [{"key": "reco", "kind": "rucio", "identifier": RUCIO}]}
    manifest = datasets.record(plan, "reco", PREFIX)
    assert [entry.name for entry in manifest.files] == ["/RECO/1.0/minQ2=1/b.root"]  # the first of the smallest
    path = tmp_path / "reco.yaml"
    path.write_text(yaml.safe_dump(manifest.to_document(), sort_keys=False), encoding="utf-8")
    loaded = datasets.load_manifest(path)
    assert loaded == manifest and loaded.kind == "rucio" and loaded.catalogue["files"] == 3
    assert datasets.resolve(loaded, "ci") == manifest.files
    assert [entry.size for entry in datasets.resolve(loaded, "full")] == [7, 5, 5]
    with pytest.raises(datasets.DatasetError, match="use resolve"):
        loaded.sample("full")

    monkeypatch.setattr(datasets, "rucio_listing", lambda identifier: datasets.catalogue_entries(LISTING[:2]))
    with pytest.raises(datasets.DatasetError, match="the manifest records"):
        datasets.resolve(loaded, "full")
    assert "the catalogue lists" in datasets.check(loaded, PREFIX)[0]

    document = manifest.to_document() | {"catalogue": {"files": 3}}
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(datasets.DatasetError, match="carries a catalogue"):
        datasets.load_manifest(path)


def test_files_are_located_by_kind(monkeypatch):
    entries = (datasets.FileEntry("a.root", 3, "00000001"),)
    directory = datasets.Manifest("evgen", "EPIC/EVGEN/a=1", "*.root", entries)
    assert datasets.locate(directory, entries, PREFIX) == {"a.root": PREFIX + "/EVGEN/a=1/a.root"}
    asked = []
    monkeypatch.setattr(datasets, "rucio_replicas", lambda identifier, names: asked.append((identifier, names)) or {})
    catalogued = datasets.Manifest("reco", RUCIO, None, entries, kind="rucio", catalogue={})
    datasets.locate(catalogued, entries)
    assert asked == [(RUCIO, ["a.root"])]


def test_a_file_is_read_only_once_verified(monkeypatch):
    entries = (datasets.FileEntry("a.root", 3, "00000001"), datasets.FileEntry("b.root", 4, "00000002"))
    directory = datasets.Manifest("evgen", "EPIC/EVGEN/a=1", "*.root", entries)
    verified = []
    monkeypatch.setattr(datasets, "verify_remote", lambda url, entry: verified.append((url, entry)) or "size")
    assert datasets.verified_url(directory, "b.root", PREFIX) == PREFIX + "/EVGEN/a=1/b.root"
    assert verified == [(PREFIX + "/EVGEN/a=1/b.root", entries[1])]
    with pytest.raises(datasets.DatasetError, match=r"lists no file c\.root"):
        datasets.verified_url(directory, "c.root", PREFIX)
    monkeypatch.undo()
    monkeypatch.setattr(datasets, "remote_size", lambda url: 5)
    monkeypatch.setattr(datasets, "server_checksum", lambda url: None)
    with pytest.raises(datasets.DatasetError, match="the storage has 5"):
        datasets.verified_url(directory, "a.root", PREFIX)
