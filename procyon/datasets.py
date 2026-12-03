"""Dataset manifests: what pins the input files of an analysis, and how they are verified.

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

Workflows read the files where they are, over XRootD, and copy nothing. Before a file is read,
``verify_remote`` compares it with its manifest entry, so that a dataset that changed under its
identifier stops a workflow instead of changing its result: the size always, and the checksum
where the storage can report one. Storage that cannot is verified by size alone on every run;
``check --checksums`` reads every file and recomputes the checksums, and is the complete check:

    python3 -m procyon.datasets check --manifest analyses/<Area>/<Name>/datasets/<key>.yaml

A dataset of kind ``xrootd`` is a directory: a plan identifier ``EPIC/<path>`` is read from
``<prefix>/<path>``, where the prefix is ``[storage] xrootd_epic`` of ``procyon.toml``.

A dataset of kind ``rucio`` (identifier ``<scope>:<name>``) can hold tens of thousands of files,
so its manifest does not list them. It carries ``kind: rucio``, no ``file_pattern``, under
``files`` only the CI sample, and a summary of the catalogue's listing of the whole dataset:

    catalogue:
      files: <number of files>
      bytes: <their total size>
      sha256: <digest of the listing: one line "<name>\t<size>\t<adler32>\n" per file, by name>

``resolve`` gives the files of a sample: for the full sample of such a dataset it asks the
catalogue and fails unless the listing has the recorded digest. ``locate`` gives the URL each
file is read from; for a Rucio dataset, a replica on disk. A workflow gets both from

    python3 -m procyon.datasets resolve --manifest <manifest> --sample full --output <listing>.yaml
"""

from __future__ import annotations

import argparse
import dataclasses
import fnmatch
import hashlib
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
KINDS = ("xrootd", "rucio")
CATALOGUE_KEYS = ("files", "bytes", "sha256")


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
    file_pattern: str | None
    files: tuple[FileEntry, ...]
    kind: str = "xrootd"
    catalogue: dict | None = None  # kind rucio: the summary of the whole dataset's listing

    def sample(self, sample: str) -> tuple[FileEntry, ...]:
        """The files of the ``ci`` sample (those marked) or of the ``full`` sample (all), in name order.

        The manifest of a Rucio dataset does not list the full sample; ``resolve`` does.
        """
        if sample not in SAMPLES:
            raise ValueError(f"sample must be one of {SAMPLES}, not {sample!r}")
        if sample == "ci":
            return tuple(entry for entry in self.files if entry.ci)
        if self.kind != "xrootd":
            raise DatasetError(f"the manifest of {self.dataset} does not list its full sample; use resolve()")
        return self.files

    def to_document(self) -> dict:
        files = []
        for entry in self.files:
            item = {"name": entry.name, "size": entry.size, "adler32": entry.adler32}
            if entry.ci:
                item["ci"] = True
            files.append(item)
        document = {"dataset": self.dataset, "identifier": self.identifier}
        if self.kind == "xrootd":
            document["file_pattern"] = self.file_pattern
        else:
            document |= {"kind": self.kind, "catalogue": self.catalogue}
        return document | {"files": files}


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
    kind = document.get("kind", "xrootd")
    if kind not in KINDS:
        raise DatasetError(f"{path}: kind {kind!r} is not one of {KINDS}")
    catalogue = document.get("catalogue")
    if kind == "rucio":
        if not isinstance(catalogue, dict) or set(catalogue) != set(CATALOGUE_KEYS):
            raise DatasetError(f"{path}: a Rucio manifest carries a catalogue with the keys {CATALOGUE_KEYS}")
        if not all(entry.ci for entry in files):
            raise DatasetError(f"{path}: a Rucio manifest lists the CI sample only")
    return Manifest(
        document["dataset"], document["identifier"], document.get("file_pattern"), files, kind, catalogue
    )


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


def _filesystem(url: str):
    """The XRootD filesystem object of a URL's server, and the path of the URL on it."""
    from XRootD import client

    parts = urllib.parse.urlsplit(url)
    return client.FileSystem(f"{parts.scheme}://{parts.netloc}"), parts.path


def remote_size(url: str) -> int:
    """The size in bytes the storage reports for a file."""
    filesystem, path = _filesystem(url)
    status, info = filesystem.stat(path)
    if not status.ok:
        raise DatasetError(f"cannot stat {url}: {status.message.strip()}")
    return int(info.size)


def parse_checksum(response: str) -> str | None:
    """The Adler-32 of a server's checksum reply, as eight hexadecimal digits; None for another algorithm."""
    fields = response.strip("\x00 \n").split()
    if len(fields) == 2 and fields[0].lower() == "adler32" and re.fullmatch(r"[0-9a-fA-F]{1,8}", fields[1]):
        return fields[1].lower().zfill(8)
    return None


def server_checksum(url: str) -> str | None:
    """The Adler-32 checksum the storage reports for a file, or None where it reports none."""
    from XRootD.client.flags import QueryCode

    filesystem, path = _filesystem(url)
    status, response = filesystem.query(QueryCode.CHECKSUM, path)
    if not status.ok or not response:
        return None
    return parse_checksum(response.decode(errors="replace"))


def compare_with_entry(entry: FileEntry, size: int, checksum: str | None) -> str:
    """Compare what the storage reports for a file with its manifest entry.

    Returns what was verified, ``"size and checksum"`` or ``"size"``; raises ``DatasetError`` on
    any difference.
    """
    if size != entry.size:
        raise DatasetError(f"{entry.name}: the manifest records {entry.size} bytes, the storage has {size}")
    if checksum is None:
        return "size"
    if checksum != entry.adler32:
        raise DatasetError(
            f"{entry.name}: the manifest records adler32 {entry.adler32}, the storage reports {checksum}"
        )
    return "size and checksum"


def verify_remote(url: str, entry: FileEntry) -> str:
    """Verify one file on the storage against its manifest entry; see ``compare_with_entry``."""
    return compare_with_entry(entry, remote_size(url), server_checksum(url))


def list_directory(url: str) -> list[tuple[str, int, bool]]:
    """``(name, size, is_directory)`` of the entries of a directory on an XRootD server."""
    from XRootD.client.flags import DirListFlags, StatInfoFlags

    filesystem, path = _filesystem(url)
    status, listing = filesystem.dirlist(path, DirListFlags.STAT)
    if not status.ok:
        raise DatasetError(f"cannot list {url}: {status.message.strip()}")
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


def split_did(identifier: str) -> tuple[str, str]:
    """The scope and the name of a Rucio identifier ``<scope>:<name>``."""
    scope, separator, name = identifier.partition(":")
    if not (scope and separator and name):
        raise DatasetError(f"identifier {identifier!r} is not a Rucio identifier <scope>:<name>")
    return scope, name


def catalogue_entries(listing) -> tuple[FileEntry, ...]:
    """The files of a Rucio dataset, ordered by name.

    ``listing`` is what the Rucio client's ``list_files`` yields: mappings with ``name``, ``bytes``
    and ``adler32``. A file without a size or an Adler-32 checksum is an error.
    """
    entries = []
    for item in listing:
        checksum = item.get("adler32")
        if not isinstance(item.get("bytes"), int) or not re.fullmatch(r"[0-9a-fA-F]{8}", checksum or ""):
            raise DatasetError(f"{item.get('name')}: the catalogue has no size or no adler32 for it")
        entries.append(FileEntry(name=item["name"], size=item["bytes"], adler32=checksum.lower()))
    names = [entry.name for entry in entries]
    if len(set(names)) != len(names):
        raise DatasetError("the catalogue lists a file name twice")
    return tuple(sorted(entries, key=lambda entry: entry.name))


def summarise_catalogue(entries: tuple[FileEntry, ...]) -> dict:
    """The summary of a dataset's listing that a Rucio manifest records."""
    digest = hashlib.sha256()
    for entry in entries:
        digest.update(f"{entry.name}\t{entry.size}\t{entry.adler32}\n".encode())
    return {"files": len(entries), "bytes": sum(entry.size for entry in entries), "sha256": digest.hexdigest()}


def rucio_listing(identifier: str) -> tuple[FileEntry, ...]:
    """The files of a Rucio dataset as the catalogue lists them now; see ``catalogue_entries``."""
    from rucio.client import Client

    scope, name = split_did(identifier)
    return catalogue_entries(Client().list_files(scope, name))


def choose_replica(pfns: dict) -> str | None:
    """Of the replicas of one file, the URL to read: on disk, the one the catalogue ranks first.

    ``pfns`` is the ``pfns`` mapping of one item of the Rucio client's ``list_replicas``. A replica
    on tape is never chosen: reading it would mean staging it.
    """
    on_disk = [
        (properties.get("priority", 0), url) for url, properties in pfns.items() if properties.get("type") == "DISK"
    ]
    return min(on_disk)[1] if on_disk else None


def rucio_replicas(identifier: str, names: list[str], batch: int = 500) -> dict[str, str]:
    """The XRootD URL of a replica on disk for each named file of a Rucio dataset."""
    from rucio.client import Client

    scope, _ = split_did(identifier)
    client, urls = Client(), {}
    for start in range(0, len(names), batch):
        dids = [{"scope": scope, "name": name} for name in names[start : start + batch]]
        for item in client.list_replicas(dids, schemes=["root"]):
            url = choose_replica(item.get("pfns", {}))
            if url is not None:
                urls[item["name"]] = url
    missing = sorted(set(names) - set(urls))
    if missing:
        raise DatasetError(f"{len(missing)} file(s) have no replica on disk readable over XRootD, first {missing[0]}")
    return urls


def resolve(manifest: Manifest, sample: str) -> tuple[FileEntry, ...]:
    """The files of a sample of a dataset, ordered by name, each with the size and checksum that pin it.

    For the full sample of a Rucio dataset the catalogue is asked, and its listing must have the
    digest the manifest records.
    """
    if manifest.kind == "xrootd" or sample == "ci":
        return manifest.sample(sample)
    entries = rucio_listing(manifest.identifier)
    found = summarise_catalogue(entries)
    if found != manifest.catalogue:
        raise DatasetError(
            f"{manifest.dataset}: the catalogue lists {found}, the manifest records {manifest.catalogue}"
        )
    return entries


def locate(manifest: Manifest, entries: tuple[FileEntry, ...], prefix: str | None = None) -> dict[str, str]:
    """The URL each of the given files of a dataset is read from."""
    if manifest.kind == "rucio":
        return rucio_replicas(manifest.identifier, [entry.name for entry in entries])
    url = directory_url(prefix or storage_prefix(), manifest.identifier)
    return {entry.name: f"{url}/{entry.name}" for entry in entries}


def verified_url(manifest: Manifest, name: str, prefix: str | None = None) -> str:
    """The URL of the file ``name`` of a dataset, once the file there has been verified against its entry.

    Raises ``DatasetError`` when the manifest lists no such file or the file differs from its
    entry (``verify_remote``). What was verified is reported on standard error.
    """
    entry = next((item for item in manifest.files if item.name == name), None)
    if entry is None:
        raise DatasetError(f"the manifest of {manifest.dataset} lists no file {name}")
    url = locate(manifest, (entry,), prefix)[name]
    verified = verify_remote(url, entry)
    print(f"{name}: {verified} verified against the manifest; reading from {url}", file=sys.stderr)
    return url


def record_rucio(key: str, identifier: str) -> Manifest:
    """Build the manifest of a Rucio dataset from the catalogue as it is now."""
    entries = rucio_listing(identifier)
    if not entries:
        raise DatasetError(f"the catalogue lists no file of {identifier}")
    ci_file = smallest([(entry.name, entry.size) for entry in entries])
    files = tuple(dataclasses.replace(entry, ci=True) for entry in entries if entry.name == ci_file)
    return Manifest(key, identifier, None, files, kind="rucio", catalogue=summarise_catalogue(entries))


def record(plan: dict, key: str, prefix: str) -> Manifest:
    """Build the manifest of one dataset of a plan from the storage, or the catalogue, as it is now."""
    matches = [dataset for dataset in plan["datasets"] if dataset["key"] == key]
    if len(matches) != 1:
        raise DatasetError(f"the plan has {len(matches)} datasets with key {key!r}")
    dataset = matches[0]
    if dataset["kind"] == "rucio":
        return record_rucio(key, dataset["identifier"])
    if dataset["kind"] != "xrootd":
        raise DatasetError(f"dataset {key} is of kind {dataset['kind']!r}, not one of {KINDS}")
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


def check(manifest: Manifest, prefix: str, checksums: bool = False) -> list[str]:
    """Differences between a manifest and the storage as it is now; an empty list when there are none.

    The listing must hold exactly the manifest's files with their sizes. With ``checksums``,
    every file is read and its checksum recomputed. For a Rucio dataset the catalogue's listing
    must have the recorded digest and hold the CI sample as recorded, and the files of the CI
    sample are verified on the storage.
    """
    if manifest.kind == "rucio":
        entries = rucio_listing(manifest.identifier)
        found, listed = summarise_catalogue(entries), {entry.name: entry for entry in entries}
        errors = [] if found == manifest.catalogue else [
            f"the catalogue lists {found}, the manifest records {manifest.catalogue}"
        ]  # fmt: skip
        errors += [
            f"{entry.name}: not in the catalogue as recorded"
            for entry in manifest.files
            if listed.get(entry.name) != dataclasses.replace(entry, ci=False)
        ]
        if errors:
            return errors
        for name, url in locate(manifest, manifest.files).items():
            try:
                checksum = remote_checksum(url)[0] if checksums else server_checksum(url)
                compare_with_entry(listed[name], remote_size(url), checksum)
            except DatasetError as error:
                errors.append(str(error))
        return errors
    url = directory_url(prefix, manifest.identifier)
    listed = dict(select_files(list_directory(url), manifest.file_pattern))
    recorded = {entry.name: entry for entry in manifest.files}
    errors = [f"{name}: on the storage, not in the manifest" for name in sorted(listed.keys() - recorded.keys())]
    errors += [f"{name}: in the manifest, not on the storage" for name in sorted(recorded.keys() - listed.keys())]
    for name in sorted(listed.keys() & recorded.keys()):
        try:
            checksum = remote_checksum(f"{url}/{name}")[0] if checksums else None
            compare_with_entry(recorded[name], listed[name], checksum)
        except DatasetError as error:
            errors.append(str(error))
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("record", help="write the manifest of one dataset of a plan")
    command.add_argument("--plan", type=pathlib.Path, required=True, help="the plan's analysis.yaml")
    command.add_argument("--dataset", required=True, help="the key of the dataset in the plan")
    command.add_argument("--output", type=pathlib.Path, required=True)
    command = commands.add_parser("check", help="compare a manifest with the storage as it is now")
    command.add_argument("--manifest", type=pathlib.Path, required=True)
    command.add_argument("--checksums", action="store_true", help="read every file and recompute its checksum")
    command = commands.add_parser("resolve", help="write the files of a sample of a dataset, with their URLs")
    command.add_argument("--manifest", type=pathlib.Path, required=True)
    command.add_argument("--sample", choices=SAMPLES, required=True)
    command.add_argument("--output", type=pathlib.Path, required=True)
    for command in commands.choices.values():
        command.add_argument("--storage", help="URL prefix standing for EPIC/; default: procyon.toml")
    args = parser.parse_args(argv)
    prefix = args.storage or storage_prefix()
    try:
        if args.command == "check":
            errors = check(load_manifest(args.manifest), prefix, args.checksums)
            for error in errors:
                print(f"error: {error}", file=sys.stderr)
            if not errors:
                print(f"{args.manifest}: equal to the storage")
            return 1 if errors else 0
        if args.command == "resolve":
            manifest = load_manifest(args.manifest)
            entries = resolve(manifest, args.sample)
            urls = locate(manifest, entries, prefix)
            files = [dataclasses.asdict(entry) | {"url": urls[entry.name]} for entry in entries]
            document = {"dataset": manifest.dataset, "sample": args.sample, "files": files}
        else:
            plan = yaml.safe_load(args.plan.read_text(encoding="utf-8"))
            document = record(plan, args.dataset, prefix).to_document()
    except DatasetError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    header = f"# Written by `python3 -m procyon.datasets {args.command}`. Not edited by hand.\n"
    args.output.write_text(header + yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
