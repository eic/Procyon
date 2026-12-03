"""Dataset manifests: what pins the input files of an analysis, and how they are fetched.

A manifest is a YAML file ``datasets/<dataset key>.yaml`` in an analysis directory:

    dataset: evgen_q2_1                          the key of the dataset in the plan
    identifier: EPIC/EVGEN/DIS/NC/10x100/minQ2=1 the plan's identifier, verbatim
    file_pattern: "*.hepmc3.tree.root"           the plan's datasets[].parameters.file_pattern
    files:                                       every file of the dataset, ordered by name
      - name: <file name>
        size: <bytes>
        adler32: <eight hexadecimal digits>
        ci: true                                 on the files that form the CI sample

It is written by ``record`` from a listing of the storage and is not edited by hand:

    python3 -m procyon.datasets record --plan plans/ProcyonAnalyses/<Area>/<Name>/analysis.yaml \\
        --dataset <key> --output analyses/<Area>/<Name>/datasets/<key>.yaml

``fetch`` copies one file and fails unless the copy has the recorded size and checksum, so that
a dataset that changed under its identifier stops a workflow instead of changing its result.

Only datasets of kind ``xrootd`` are handled: a plan identifier ``EPIC/<path>`` is read from
``<prefix>/<path>``, where the prefix is ``[storage] xrootd_epic`` of ``procyon.toml``.
"""

from __future__ import annotations

import argparse
import dataclasses
import fnmatch
import pathlib
import re
import subprocess
import sys
import tomllib
import urllib.parse
import zlib

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
IDENTIFIER_ROOT = "EPIC/"
CHUNK = 16 * 1024 * 1024
SAMPLES = ("ci", "full")


class DatasetError(RuntimeError):
    """A dataset cannot be resolved, or is not what its manifest records."""


@dataclasses.dataclass(frozen=True)
class FileEntry:
    name: str
    size: int
    adler32: str
    ci: bool = False


@dataclasses.dataclass(frozen=True)
class Manifest:
    dataset: str
    identifier: str
    file_pattern: str
    files: tuple[FileEntry, ...]

    def sample(self, sample: str) -> tuple[FileEntry, ...]:
        """The files of the ``ci`` sample (those marked) or of the ``full`` sample (all), in name order."""
        if sample not in SAMPLES:
            raise ValueError(f"sample must be one of {SAMPLES}, not {sample!r}")
        return tuple(entry for entry in self.files if entry.ci) if sample == "ci" else self.files

    def to_document(self) -> dict:
        files = []
        for entry in self.files:
            item = {"name": entry.name, "size": entry.size, "adler32": entry.adler32}
            if entry.ci:
                item["ci"] = True
            files.append(item)
        return {
            "dataset": self.dataset, "identifier": self.identifier, "file_pattern": self.file_pattern, "files": files,
        }


def load_manifest(path: str | pathlib.Path) -> Manifest:
    document = yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))
    files = tuple(
        FileEntry(name=item["name"], size=item["size"], adler32=item["adler32"], ci=item.get("ci", False))
        for item in document["files"]
    )
    for entry in files:
        checksum_ok = isinstance(entry.adler32, str) and re.fullmatch(r"[0-9a-f]{8}", entry.adler32)
        if not (isinstance(entry.size, int) and checksum_ok):
            raise DatasetError(f"{path}: {entry.name} lacks a size in bytes or an adler32 of eight hexadecimal digits")
    names = [entry.name for entry in files]
    if names != sorted(set(names)):
        raise DatasetError(f"{path}: files are not unique and ordered by name")
    if not any(entry.ci for entry in files):
        raise DatasetError(f"{path}: no file is marked as the CI sample")
    return Manifest(document["dataset"], document["identifier"], document["file_pattern"], files)


def storage_prefix(config: str | pathlib.Path = ROOT / "procyon.toml") -> str:
    """The URL that stands for ``EPIC/`` in identifiers of kind ``xrootd``."""
    return tomllib.loads(pathlib.Path(config).read_text(encoding="utf-8"))["storage"]["xrootd_epic"]


def directory_url(prefix: str, identifier: str) -> str:
    """The URL of the directory a plan identifier of kind ``xrootd`` names."""
    if not identifier.startswith(IDENTIFIER_ROOT) or ".." in identifier.split("/"):
        raise DatasetError(f"identifier {identifier!r} is not a path below {IDENTIFIER_ROOT}")
    return f"{prefix.rstrip('/')}/{identifier[len(IDENTIFIER_ROOT):].strip('/')}"


def select_files(listing: list[tuple[str, int, bool]], pattern: str) -> list[tuple[str, int]]:
    """From ``(name, size, is_directory)`` entries of a directory: the dataset's files, ordered by name.

    A dataset is the regular files directly in its directory whose names match the pattern;
    subdirectories are not descended into.
    """
    chosen = sorted((name, size) for name, size, is_directory in listing if not is_directory)
    return [(name, size) for name, size in chosen if fnmatch.fnmatchcase(name, pattern)]


def smallest(files: list[tuple[str, int]]) -> str:
    """The CI sample of a dataset: its smallest file, the first by name among equals."""
    return min(files, key=lambda item: (item[1], item[0]))[0]


def adler32_of_stream(stream, chunk: int = CHUNK) -> tuple[str, int]:
    """The Adler-32 checksum, as eight hexadecimal digits, and the length of a binary stream."""
    value, length = 1, 0
    while block := stream.read(chunk):
        value = zlib.adler32(block, value)
        length += len(block)
    return f"{value & 0xFFFFFFFF:08x}", length


def verify(path: str | pathlib.Path, entry: FileEntry) -> None:
    """Raise ``DatasetError`` unless the local file has the size and checksum the manifest records."""
    with open(path, "rb") as stream:
        checksum, size = adler32_of_stream(stream)
    if (size, checksum) != (entry.size, entry.adler32):
        raise DatasetError(
            f"{entry.name}: the manifest records {entry.size} bytes with adler32 {entry.adler32}, "
            f"the copy has {size} bytes with adler32 {checksum}"
        )


def fetch(url: str, entry: FileEntry, destination: str | pathlib.Path) -> None:
    """Copy one file of a dataset to ``destination`` and verify it against its manifest entry."""
    pathlib.Path(destination).parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(
        ["xrdcp", "--nopbar", "--force", f"{url}/{entry.name}", str(destination)],
        capture_output=True, text=True, check=False,
    )
    if done.returncode != 0:
        raise DatasetError(f"xrdcp of {url}/{entry.name} failed: {done.stderr.strip()}")
    verify(destination, entry)


def list_directory(url: str) -> list[tuple[str, int, bool]]:
    """``(name, size, is_directory)`` of the entries of a directory on an XRootD server."""
    from XRootD import client
    from XRootD.client.flags import DirListFlags, StatInfoFlags

    parts = urllib.parse.urlsplit(url)
    status, listing = client.FileSystem(f"{parts.scheme}://{parts.netloc}").dirlist(parts.path, DirListFlags.STAT)
    if not status.ok:
        raise DatasetError(f"cannot list {url}: {status.message}")
    return [
        (entry.name, int(entry.statinfo.size), bool(entry.statinfo.flags & StatInfoFlags.IS_DIR)) for entry in listing
    ]


def remote_checksum(url: str) -> tuple[str, int]:
    """The Adler-32 checksum and the length of a remote file, computed here from its bytes."""
    with subprocess.Popen(["xrdcp", "--nopbar", url, "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        result = adler32_of_stream(process.stdout)
        error = process.stderr.read().decode(errors="replace")
    if process.returncode != 0:
        raise DatasetError(f"xrdcp of {url} failed: {error.strip()}")
    return result


def record(plan: dict, key: str, prefix: str) -> Manifest:
    """Build the manifest of one dataset of a plan from the storage as it is now."""
    matches = [dataset for dataset in plan["datasets"] if dataset["key"] == key]
    if len(matches) != 1:
        raise DatasetError(f"the plan has {len(matches)} datasets with key {key!r}")
    dataset = matches[0]
    if dataset["kind"] != "xrootd":
        raise DatasetError(f"dataset {key} is of kind {dataset['kind']!r}; only xrootd is handled")
    pattern = dataset["parameters"]["file_pattern"]
    url = directory_url(prefix, dataset["identifier"])
    files = select_files(list_directory(url), pattern)
    if not files:
        raise DatasetError(f"no file of {url} matches {pattern!r}")
    ci_file = smallest(files)
    entries = []
    for name, size in files:
        checksum, length = remote_checksum(f"{url}/{name}")
        if length != size:
            raise DatasetError(f"{url}/{name}: listed with {size} bytes, read {length}")
        entries.append(FileEntry(name=name, size=size, adler32=checksum, ci=name == ci_file))
    return Manifest(dataset=key, identifier=dataset["identifier"], file_pattern=pattern, files=tuple(entries))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("record", help="write the manifest of one dataset of a plan")
    command.add_argument("--plan", type=pathlib.Path, required=True, help="the plan's analysis.yaml")
    command.add_argument("--dataset", required=True, help="the key of the dataset in the plan")
    command.add_argument("--storage", help="URL prefix standing for EPIC/; default: procyon.toml")
    command.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args(argv)
    try:
        plan = yaml.safe_load(args.plan.read_text(encoding="utf-8"))
        document = record(plan, args.dataset, args.storage or storage_prefix()).to_document()
    except DatasetError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    header = "# Written by `python3 -m procyon.datasets record`. Not edited by hand.\n"
    args.output.write_text(header + yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
