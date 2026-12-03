"""Temporary: what can be probed about campaigns from inside the plan's container."""
import re
import sys

sys.path.insert(0, ".")
from procyon import datasets

DID = "epic:/RECO/26.07.1/epic_craterlake/DIS/NC/10x100/minQ2=1"
scope, name = datasets.split_did(DID)
from rucio.client import Client

client = Client()
for label, filters, kind in (
    ("same sample, any campaign", {"name": "/RECO/*/epic_craterlake/DIS/NC/10x100/minQ2=1"}, "all"),
    ("campaign level", {"name": "/RECO/*"}, "container"),
    ("campaign level, all types", {"name": "/RECO/2*"}, "all"),
):
    try:
        found = sorted(str(item) for item in client.list_dids(scope, filters, did_type=kind))
        print(f"list_dids {label}: {len(found)} ->", found[:40])
    except Exception as error:  # exploration only
        print(f"list_dids {label}: {type(error).__name__}: {str(error)[:200]}")
entries = datasets.rucio_listing(DID)
first = min(entries, key=lambda entry: entry.size)
print("smallest file:", first.name, first.size)
urls = datasets.rucio_replicas(DID, [first.name])
url = urls[first.name]
print("replica:", url)
parts = url.split("/RECO/")
if len(parts) == 2:
    try:
        listing = datasets.list_directory(parts[0] + "/RECO/")
        print("RECO directory:", sorted(entry[0] for entry in listing)[-30:])
    except Exception as error:
        print(f"directory listing: {type(error).__name__}: {str(error)[:300]}")
import uproot

with uproot.open(url) as handle:
    print("top-level keys:", [key for key in handle.keys()][:20])
    events = handle["events"]
    branches = [branch.name for branch in events.branches]
    print("event branches:", len(branches))
    print("truth/inclusive/electron:", [b for b in branches if re.search("InclusiveKinematics|ScatteredElectron|Truth", b)])
    for tree in ("podio_metadata", "runs", "metadata"):
        if tree in handle:
            print(tree, "branches:", [branch.name for branch in handle[tree].branches][:40])
