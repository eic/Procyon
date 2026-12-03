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


def test_verify_detects_a_changed_file(tmp_path):
    data = b"the events"
    path = tmp_path / "a.root"
    path.write_bytes(data)
    entry = datasets.FileEntry("a.root", len(data), f"{zlib.adler32(data):08x}")
    datasets.verify(path, entry)
    path.write_bytes(b"THE events")
    with pytest.raises(datasets.DatasetError, match="the copy has"):
        datasets.verify(path, entry)
    path.write_bytes(data + b"!")
    with pytest.raises(datasets.DatasetError, match="11 bytes"):
        datasets.verify(path, entry)
