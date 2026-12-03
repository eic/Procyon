# Inclusive/NeutralCurrentReducedCrossSection

Implements the plan
[`Inclusive/NeutralCurrentReducedCrossSection`](https://github.com/eic/ProcyonAnalyses/tree/main/ProcyonAnalyses/Inclusive/NeutralCurrentReducedCrossSection)
at the commit `plans.lock` pins. The plan defines every quantity; this file says only what is
implemented and how to run it.

## Targets

| Target | State | Rules | Outputs below `RESULTS` |
| --- | --- | --- | --- |
| T0.1 Truth-level kinematics from the event record | implemented | `truth_kinematics`, `truth_event_counts` | `truth_event_counts.yaml`, `acceptance/T0.1.yaml` |

No other target is implemented. A target is discharged when its acceptance criteria pass on the
complete datasets under `reference/full/`, which no run has produced yet.

## Running

From the repository root, inside the container the plan pins, with the pinned plans checked out
by `scripts/fetch_plans.py`:

```bash
snakemake --snakefile analyses/Inclusive/NeutralCurrentReducedCrossSection/Snakefile --config sample=ci --cores 4 ci
snakemake --snakefile analyses/Inclusive/NeutralCurrentReducedCrossSection/Snakefile --config sample=full --cores 4 full
```

The CI sample is the smallest file of each generator-level dataset, read completely. Each
`truth_kinematics` job copies one file, needs its size in free disk space while it runs, and
removes the copy when it ends.

## How T0.1 is computed

1. `truth_kinematics` (one job per file) copies the file and verifies its size and checksum
   against the manifest ([`procyon.datasets`](../../../procyon/datasets.py)). For every event it
   finds the beam electron, the beam proton and the scattered electron
   ([`procyon.hepmc3.lepton_line`](../../../procyon/hepmc3.py)) and computes Q², x and y from
   them ([`procyon.kinematics.inclusive_invariants`](../../../procyon/kinematics.py)). It writes
   the three arrays, one element per event; this intermediate file is not a deliverable.
2. `truth_event_counts` reduces those arrays to one row per sample and writes the deliverable
   `truth_event_counts` and the quantity `max_fraction_below_threshold`.

The scattered electron is found by following the lepton line only: from the beam electron, at
the vertex where the current electron ends, to the one outgoing electron of that vertex, until a
final-state electron is reached. An event whose record does not give exactly one such line stops
the workflow with an error that names it; no event is skipped and no candidate is chosen by a
kinematic criterion. Nothing is selected or cut at this target: every event of every file read
enters the table, and a value that is not finite would appear in it.

Besides the columns the plan asks for, the table carries `q2_min`, the threshold the fraction
refers to, and `events_below_q2_min`, the numerator of the fraction.

## Datasets

`datasets/` holds the manifests of the four generator-level datasets (`evgen_q2_*`), written by

```bash
python3 -m procyon.datasets record --plan plans/ProcyonAnalyses/Inclusive/NeutralCurrentReducedCrossSection/analysis.yaml \
    --dataset evgen_q2_1 --output analyses/Inclusive/NeutralCurrentReducedCrossSection/datasets/evgen_q2_1.yaml
```

inside the container, and likewise for the other keys. A manifest lists every file of the
dataset with its size and Adler-32 checksum and marks the CI sample.

The manifests of the four reconstructed datasets (`reco_q2_*`) are not here yet. No implemented
target reads those datasets; their manifests come with T1.1, the first target that does.
