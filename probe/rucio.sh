#!/bin/bash
# Temporary: exercises the Rucio paths of procyon.datasets against the real catalogue.
set -x
P=plans/ProcyonAnalyses/Inclusive/NeutralCurrentReducedCrossSection/analysis.yaml
O=results/probe
mkdir -p $O
id; echo "HOME=$HOME"
time python3 -m procyon.datasets record --plan $P --dataset reco_q2_1000 --output $O/reco.yaml && cat $O/reco.yaml
time python3 -m procyon.datasets resolve --manifest $O/reco.yaml --sample ci --output $O/ci.yaml && cat $O/ci.yaml
time python3 -m procyon.datasets resolve --manifest $O/reco.yaml --sample full --output $O/full.yaml && { head -12 $O/full.yaml; grep -c "url:" $O/full.yaml; grep "url:" $O/full.yaml | sed 's|/RECO/.*||' | sort | uniq -c; }
time python3 -m procyon.datasets check --manifest $O/reco.yaml
python3 - <<'PY'
import yaml
from rucio.client import Client
name = yaml.safe_load(open("results/probe/ci.yaml"))["files"][0]["name"]
for item in Client().list_replicas([{"scope": "epic", "name": name}]):
    print({k: v for k, v in item.items() if k not in ("pfns",)})
    for url, properties in item["pfns"].items():
        print(url, properties)
import uproot
url = yaml.safe_load(open("results/probe/ci.yaml"))["files"][0]["url"]
with uproot.open(url) as f:
    print(url, f["events"].num_entries)
PY
time python3 -m procyon.datasets check --manifest analyses/Inclusive/NeutralCurrentReducedCrossSection/datasets/evgen_q2_1000.yaml
# rerun
