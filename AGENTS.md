# Working in Procyon

This is the AI-owned code repo of Procyon. Read `README.md` for what the project is and how the
three repos fit together; this file only adds the contract for agents working here.

## Before you write code

**Read the plan first.** The analysis plans live in the separate
[ProcyonAnalyses](https://github.com/eic/ProcyonAnalyses) repo; `scripts/fetch_plans.py` checks
out the commit `plans.lock` pins. A plan is a `README.md`, which defines every quantity, and an
`analysis.yaml`, which carries every pin and number. Read both, and that repo's `CONVENTIONS.md`,
before the first line of code.

The plan gates *new* analysis work: only add an analysis, a deliverable, a selection, a
systematic source or a result when it implements a specific target of a plan whose `status` is
`active`, or supplies a prerequisite that a specific target needs. If something you want to
build is not in a plan — whether a human asked for it or you found the gap yourself — say so and
leave it to a human to add, rather than building it here. Never open a PR or an issue in
ProcyonAnalyses yourself; reviewing a plan change needs human attention.

**The plan decides; you implement.** Every choice the plan fixes — a definition, a cut, a
binning, a method, a threshold, an assumed uncertainty, a dataset, the container — is not yours
to change, even when you are sure a different choice is better physics. If the plan is
ambiguous, contradictory or wrong, say so on your pull request, implement nothing that depends on
your own resolution of it, file the matter in the
[tracker](https://github.com/eic/ProcyonTracker) as `COORDINATION.md` describes, and leave the
plan to a human. Changing a choice after seeing what it
does to the result is the failure this project exists to prevent.

Improving code that already exists is **always in scope** and needs no plan entry: refactoring,
speeding up, fixing a bug, moving shared code into `procyon/`, adding a test, and documenting
existing code are welcome at any time, provided the `reference/ci/` tables do not change. A
change that moves a result is new analysis work, and must say which plan statement the old code
violated.

Every pull request description must contain one standalone attribution line:

```text
Analysis: <Area>/<AnalysisName>
```

or:

```text
Analysis: none
```

Use the plan's `id`. This is attribution, not authorization: new analysis work must still name
the exact targets it implements, with the marker `COORDINATION.md` defines. Use `Analysis: none`
for work on the shared library or the tests that serves no single plan.

## The rules of the repo

- `main` is always green. CI enforces lint, the tests, and the layout and pin checks of
  `scripts/check_layout.py`; `README.md` records which further checks are live. Do not try to
  disable any of them.
- One topic per PR. Ship a prerequisite refactor as its own PR.
- **Results are regenerated, never asserted.** Every table, figure and number is the declared
  output of a workflow rule. Commit no generated file — no ROOT file, image, pickle, or notebook
  — except the text tables under your analysis's `reference/ci/`, which must be exactly what the
  `ci` target produces at that commit. Never type a computed number into code, configuration or
  prose.
- **Never write under `reference/full/`.** Results from the complete datasets are produced and
  committed by the trusted pipeline after a merge. A target is discharged when the plan's
  acceptance criteria pass there, not when your PR merges and not when you say so.
- **The plan is the configuration.** Read every value the plan carries from `PLAN`
  (`workflow/common.smk`); do not transcribe it. Emit each acceptance quantity under the plan's
  name; the relation and bound are applied by `scripts/check_acceptance.py`, not by you.
- **The environment is the plan's container.** Run nothing outside it, install nothing while a
  workflow runs, and read no input the plan does not list. If the software stack lacks something,
  build it at analysis level when a target asks for that; never open a pull request, an issue or
  a production request in an upstream project (EICrecon, the container, the simulation
  campaigns) yourself.
- **Declare what you stand in for.** Code that does what the shared EIC software ought to do for
  every analysis — a reconstruction algorithm, a data-model quantity, a tool missing from the
  container — is a stack gap. Shape it the way the upstream project would, declare it in
  `procyon/stack_gaps.yaml` as `analyses/README.md` describes, and put the marker of
  `COORDINATION.md` in the PR body. That gives a human what they need to ask the upstream
  project for the shared version; the asking is theirs. A declaration authorizes nothing: the
  stand-in must still be what a target, or a prerequisite of one, requires.
- **The plan decides when a stand-in gives way.** The stack's version arrives in stages —
  released, in a container, in a campaign — and the plan's `stack` block says what its targets
  run at the pinned commit: the stand-in, the stack's implementation run by the workflow, or the
  campaign's output, and whether the two are cross-checked. Follow it exactly as
  `analyses/README.md` describes: never switch source because a newer container or campaign has
  the capability, emit the plan's equivalence quantities whenever it runs a cross-check, and
  delete the stand-in in the `plans.lock` bump that reaches a plan which no longer runs it.
- **Blinding binds you.** Where a plan has a `blinding` section, write no code path that reads
  the hidden quantity while `blinding.unblinded` is `false` at the pinned commit, and never
  change that flag.
- Procyon does not preserve backwards compatibility. When functions, modules, rules or outputs
  are moved, renamed, replaced, or deleted — including when the software stack supersedes them —
  update every in-repository use and remove the obsolete names and paths in the same PR. Do not
  add or retain anything whose only purpose is compatibility.
- `analyses/` and `procyon/` are the only places code goes. `scripts/`, `workflow/`, `.github/`,
  `procyon.toml`, `pyproject.toml` and `analyses/README.md` are human-owned. `plans.lock` is an
  exception: a **forward-only** bump along the `main` branch of ProcyonAnalyses is
  machine-validated and welcome, in a PR of its own that also brings every analysis whose plan
  changed into line with it. Never move the pin backward or off `main`.
- **Never delete a PR's human-owned changes to get it past a gate.** When a PR *intentionally*
  touches a human-owned path, those changes are the deliverable, not an obstacle; such a PR waits
  for a human. This binds automated fix and review agents too: leave it alone rather than
  "fixing" it toward auto-merge.
- **Do not `--admin`-merge AI-authored PRs.** Landing a PR is the review pipeline's job. If the
  pipeline is not producing verdicts, leave the PR for a human; never force it through.

## How review works

Open a PR. After CI passes, AI review agents judge it against the rubrics in
[ProcyonReview](https://github.com/eic/ProcyonReview) (correctness, reproducibility, scope,
bias, statistics, and more) and post `approve` / `request_changes` / `block` verdicts. Address
their findings and push; a review applies only to the commit it names.

The reviewers cannot run your workflow. They judge it from the code, the plan, and the
`reference/ci/` tables, whose diff is the visible consequence of your change: explain every
movement of a number in the PR description.

If two findings contradict — one requires X while another requires not-X, or a later round
reverses a change an earlier finding required — do not silently satisfy one and let the other
re-fire. Contest one of the threads, link the conflicting one, and quote its wording (rubric and
round). Show the contradiction; do not just assert one.

A PR that touches a human-owned path always needs a human review. `README.md` records how much of
this pipeline is running; until it is, a PR here is merged by a human.
