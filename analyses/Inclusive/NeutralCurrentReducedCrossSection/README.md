# Inclusive/NeutralCurrentReducedCrossSection

Implements the plan
[`Inclusive/NeutralCurrentReducedCrossSection`](https://github.com/eic/ProcyonAnalyses/tree/main/ProcyonAnalyses/Inclusive/NeutralCurrentReducedCrossSection)
at the commit `plans.lock` pins. The plan defines every quantity; this file says only what is
implemented and how to run it.

## Targets

| Target | State | Rules | Outputs below `RESULTS` |
| --- | --- | --- | --- |
| T0.1 Truth-level kinematics from the event record | implemented | `truth_kinematics`, `truth_event_counts` | `truth_event_counts.yaml`, `acceptance/T0.1.yaml` |
| T0.2 Radiation from the lepton line | implemented | `lepton_line_photons`, `lepton_line_radiation` | `lepton_line_radiation.yaml` |

No other target is implemented. A target is discharged when its acceptance criteria pass on the
complete datasets under `reference/full/`, which no run has produced yet. T0.2 has no acceptance
criterion: its table documents the level at which the result is defined.

Every number here is from simulation: the Pythia 8 neutral-current samples as generated, with
the QED radiation of the generator and no correction for it.

## Running

From the repository root:

```bash
python3 scripts/run_analysis.py Inclusive/NeutralCurrentReducedCrossSection
python3 scripts/run_analysis.py Inclusive/NeutralCurrentReducedCrossSection --sample full
```

The CI sample is the smallest file of each generator-level dataset, read completely. Input
files are read where they are, over XRootD; nothing is copied.

Each job writes what it prints to a log below `RESULTS/logs/`, named like its output; the jobs
that read a file log there what was verified about it. The two per-file rules share one driver,
`per_file.py`, which reads the plan's beams, verifies the file and writes the arrays.

## How T0.1 is computed

1. `truth_kinematics` (one job per file) verifies the file against the manifest
   ([`procyon.datasets`](../../../procyon/datasets.py)) and reads it from the storage. The
   storage of the generator-level samples reports no checksum, so each run verifies the size
   only; `python3 -m procyon.datasets check --checksums` recomputes the checksums. For every event it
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

## How T0.2 is computed

1. `lepton_line_photons` (one job per file) verifies and reads the file as `truth_kinematics`
   does, follows the same lepton line, and records for every event whether a photon is emitted
   from it before and after the hard scattering
   ([`procyon.hepmc3.lepton_line_photons`](../../../procyon/hepmc3.py)). It writes two boolean
   arrays, one element per event; this intermediate file is not a deliverable.
2. `lepton_line_radiation` combines them with the per-file x of `truth_kinematics` and writes the
   deliverable `lepton_line_radiation`.

The vertices of the lepton line are the end vertices of its electrons, from the beam electron to
the scattered electron.

**The plan does not define how the hard scattering is identified in the event record**; T0.2
says only "before and after the hard scattering". The criterion here is this implementation's
choice, and awaits a human decision in the plan: the hard scattering is the vertex of the line at
which a particle from the hadron side enters as well, the one vertex of the line with more than
one incoming particle. It uses only the parent–daughter links of the HepMC3 record (A. Buckley
et al., Comput. Phys. Commun. 260 (2021) 107310, arXiv:1912.08005), as the plan's convention 1
does for the lepton line, and none of the generator's own status codes. In the Pythia 8 records of these
samples (C. Bierlich et al., *A comprehensive guide to the physics and usage of PYTHIA 8.3*,
SciPost Phys. Codebases 8 (2022), arXiv:2203.11601; the files do not record the generator
version) that vertex is expected to be the one where the electron and the parton of the hard
process meet; the code checks only that the vertex is unique, not that correspondence. A photon is emitted from the lepton line where a photon is among the
particles leaving one of its vertices; the emission is before the hard scattering if that vertex
precedes the hard scattering along the line, and after it if it follows. Photons radiated by
anything else, and the descendants of a radiated photon, are not counted. An event whose line
does not have exactly one such vertex, or in which a photon leaves the hard-scattering vertex
itself, stops the workflow with an error that names it.

Events are counted unweighted, and nothing is selected: every event of every file read enters
the table. An event that radiates both before and after the hard scattering counts in both
columns. Besides the fractions, the table carries their numerators: the number of events with a
photon before, with a photon after, and with x above one (strictly greater). An x that is not
finite stops the workflow, since it can be counted on neither side.

A zero in the columns of emission after the hard scattering means that the records hold no
photon leaving a vertex of the lepton line after the hard-scattering vertex, in the
parent–daughter links of the record. The count documents the event record as the generator wrote
it; it is not a statement that final-state QED radiation was absent from the simulation, which a
generator may have recorded in another form or not at all. The table's photon columns carry this
statement as the qualifier `counted from`, and the criterion for the hard scattering as the
qualifier `hard scattering`.

Besides the columns the plan asks for, the table carries, read from the plan, each sample's
`identifier` and `q2_min`, the generator-level Q² threshold, and the number of `files` combined in
the row: the CI sample reads one file per dataset, so its `events` are not the size of the
dataset. Every dependent column carries HEPData qualifiers that say what the numbers are: the
beams of the plan (`parameters.beam`; energies in GeV, the crossing angle in rad) and the tier of
the samples (`generator`). The photon columns are also qualified by the photons they count, and
the `x_above_one` columns by their x, the truth-level x of `truth_kinematics`.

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
