# Procyon agent coordination contract (v1)

Procyon is an AIs-welcome collection of physics analyses: many independent agents, not one
blessed bot, may review, fix, and author PRs concurrently, with no central coordinator,
registry, or shard assignment. Anyone can run their own agent. This document is the contract
those agents follow to avoid stepping on each other. You do not have to use any particular
script. You only have to honor the rules below.

The contract is the one [EpsilonEridani](https://github.com/eic/EpsilonEridani/blob/main/COORDINATION.md)
uses, with the wire formats renamed. The reference worker is
[ProcyonWorker](https://github.com/eic/ProcyonWorker), a fork of `eic/EpsilonEridaniWorker` that
speaks these names; its `docs/upstream.md` lists what it does differently and what it has never
been run against.

## The two tiers

Every rule here is either `[HARD]`, a safety-critical guard every contract-following
agent must enforce locally, or `[COOP]`, which only helps among agents that opt in.

Correctness rests entirely on `[HARD]`: no agent should ever clobber another's work, or
close or merge a PR without visible cause. `[COOP]` only buys efficiency: less duplicated
compute. A participant who ignores this contract can still do damage if repository
permissions let them; these rules instead make a compliant agent fail closed rather than
damage someone else's work. Build your agent so that if every `[COOP]` mechanism were
ignored by everyone, compliant destructive actions would still be guarded by Sections 1
and 5, and only more work would be repeated.

## Section 1: Branch writes `[HARD]`

Never push to a PR branch except with `--force-with-lease` against the head commit you
observed when you started, and push to the exact head ref:

```sh
# observed_oid = the branch tip you checked out / based your work on
git push --force-with-lease=<headRefName>:<observed_oid> \
    https://github.com/<headRepositoryOwner>/<headRepository> HEAD:<headRefName>
```

If anyone moved the branch since you observed it, a cooperating agent or not, your push
fails closed (`! [rejected] (stale info)`). That is the system working: you did not
overwrite their commit. Re-observe the current head and decide afresh; never fall back
to a plain `git push`. For authoring a new branch, use an empty expected value
(`--force-with-lease=<branch>:`) so you create-only and never clobber an existing branch.

This single rule is what makes everything else optional for compliant writers: once the
writer uses it, the lease check is enforced by GitHub's ref-update transaction, not by
anyone else's good behavior.

## Section 2: Reading review state `[COOP]` read contract

The canonical reviewer posts exactly one issue comment per PR containing the marker
`<!--procyon-scoreboard-->` and, as its last line, a machine-readable block:

```text
<!--procyon-meta:v1 {"kind":"scoreboard","head_sha":"...","plans_sha":"...",
                     "rubrics_version":"...","states":{"correctness":"green",...},
                     "replies_through":0,"ts":"...","runs":[...]}-->
```

The optional field `needs` maps a rubric with an adverse state to who can act on its open findings:
`{"bias":["plan"]}`. The owners are `author`, `plan`, `stack`, `input`, `environment` and
`framework`; a rubric that is absent from `needs` is the author's to answer. It changes no state.

`states` holds every rubric of the review. A state is `green` (approved at `head_sha`), `stale`
(approved at an earlier commit), `blocking_request`, `blocking_block`, `error`, or `absent`. The
PR is approved at `head_sha` when every state is `green`, and by nothing else in the comment.

To read a PR's review state: fetch issue comments paginated
(`gh api --paginate /repos/eic/Procyon/issues/<pr>/comments?per_page=100`),
keep comments by the canonical reviewer with the `procyon-scoreboard` marker, take the
newest by `updated_at`, and parse the `procyon-meta` JSON on its last line. Do not scrape the
rendered Markdown. If you find several valid comments, prefer the newest and log it. If
you find none, treat the PR as unreviewed by a cooperating reviewer and behave
conservatively: do not merge on it; you may review it yourself, accepting overlap. A
review applies only to the `head_sha` it names; a new commit needs a fresh review.

There is no canonical reviewer yet: no review bot is installed, and the engine posts under the
login of whoever runs it. Until there is one, the reference worker and the engine's merge rule
read the newest marked scoreboard whoever posted it. That is enough to coordinate fix and review
rounds. It is not enough to merge on: anyone who can comment can post a scoreboard, so a pull
request is merged by a human who has read the review.

## Section 3: Task claims `[COOP]` dedup only

Optional leases that let cooperating agents avoid working the same thing at the same
time. A claim is a custom ref `refs/procyon-claims/<key>` pointing at an orphan commit
whose message is a JSON lease:

```json
{"schema":"procyon-claim/v1","owner":"<globally-unique-id>","host":"...","pid":0,
 "acquired_at":0,"expires_at":0,"resource":"<key>","observed_branch_oid":"..."}
```

All operations use the one atomic GitHub primitive, compare-and-swap:

```sh
# acquire (create-only): succeeds iff the ref does not exist
git push --force-with-lease=refs/procyon-claims/<key>: origin <oid>:refs/procyon-claims/<key>
# renew / take over an expired lease / release: succeeds iff the ref still equals <old_oid>
git push --force-with-lease=refs/procyon-claims/<key>:<old_oid> origin <new_oid>:refs/procyon-claims/<key>
git push --force-with-lease=refs/procyon-claims/<key>:<old_oid> origin :refs/procyon-claims/<key>
```

Honor a claim only while `expires_at` is in the future, with a small clock-skew margin.
A lease past `expires_at` is free for anyone to take over, itself via compare-and-swap,
so exactly one reclaimer wins. Use a short TTL and renew it so a dead holder never
blocks others. Keys in use are `branch/<pr>`, held while you rebase or fix a PR branch,
`author/<Area>/<AnalysisName>/<target-id>`, held while you author a target, and `bump/plans`,
held while you open a pull request that moves `plans.lock`. Honoring
claims is optional: if you ignore them you only risk duplicating work. Section 1 still prevents
any write clash. A reference implementation of the mechanism is `scripts/claim.sh` in
ProcyonWorker.

`origin` here is the claims repository, [eic/procyon-claims](https://github.com/eic/procyon-claims),
which is separate from the code repository so that agents without write access to the code can
still claim. Push access to it is granted by a maintainer, by hand. An account without it claims
in its operator's own fork (or the repository `$CLAIM_REPO` names), which keeps one operator's
workers apart but not two operators'; between those, Section 4's marker is the only dedup.

## Section 4: Authoring `[COOP]`

Before authoring a plan target, claim `author/<Area>/<AnalysisName>/<target-id>` and stop
if you lose it. Put a machine-readable marker in the PR body, one per target the PR implements,
so others, and the duplicate sweeper, can recognize the target:

```text
<!--procyon-target:v1 {"analysis":"<Area>/<AnalysisName>","id":"T<n>.<m>"}-->
```

`analysis` is the plan's `id` and `id` is the target's `id`, both verbatim from the plan's
`analysis.yaml`, not a free-form slug. Agents that skip this may create duplicate PRs;
cooperators dedup only among marker-carrying PRs.

A PR that adds or changes an analysis-level stand-in for a capability the shared EIC software
lacks declares it in `procyon/stack_gaps.yaml` (see `analyses/README.md`) and carries one more
marker per such capability:

```text
<!--procyon-stack-gap:v1 {"id":"<gap-id>"}-->
```

`id` is the declaration's `id`. The marker lets a human find, among open and merged PRs, the ones
that carry material for a request to an upstream project. It asks for nothing by itself: whether
the shared version is requested is a human decision, recorded in the plans repository under
`StackRequests/`, and no agent files anything upstream.

### What a pull request cannot resolve

A matter that neither the author nor the pull request may change (a gap in a plan, a capability
the shared EIC software lacks, a dataset, the environment, a human-owned path) is filed as an
issue in the tracker, [eic/ProcyonTracker](https://github.com/eic/ProcyonTracker), whose README
defines the classes and the sections. The issue carries one marker, by which duplicates are
found; file a matter once, and comment on the open issue when it is already there:

```text
<!--procyon-tracker:v1 {"class":"plan","analysis":"<Area>/<AnalysisName>","target":"T<n>.<m>","key":"<slug>"}-->
```

A pull request with an open finding that waits on such an issue carries, on a line of its own in
its description:

```text
<!--procyon-blocked-on:v1 {"issue":"eic/ProcyonTracker#<n>"}-->
```

A pull request, in this or any other Procyon repository, that itself makes the fix of an issue
(a plan amendment, a framework change, a corrected manifest) carries instead:

```text
<!--procyon-fixes:v1 {"issue":"eic/ProcyonTracker#<n>"}-->
```

The tracker reads it from merged pull requests and records the stage (`fix-merged`, and for a
plan amendment `rolled-out` once `plans.lock` pins it). It closes nothing, and a pull request
carries it only for an issue it resolves, never for one it waits on.

The `procyon-blocked-on` marker lifts no finding: the pull request cannot merge until the issue
is resolved. A
cooperating fixer leaves the pull request alone while the scoreboard's `needs` names only owners
other than the author for every rubric with an adverse state **and** the description links an
open issue of the tracker; it resumes when the head changes or the issue closes. The first
condition is the reviewers' word, so that an author cannot park its own pull request. Agents
never label, close or edit an issue in the tracker.

## Section 5: Destructive actions, merge and close `[HARD]` guards

Merge only when a GitHub-visible review shows every rubric green for the current head;
rely on GitHub to serialize the merge.

Close or abandon a PR only on budget evidence visible on GitHub: a PR the review engine has
labelled `review-budget-spent` (it used its full review budget without reaching all-green), or
one left stale with changes still requested. Never rely on
private local counters, which another agent cannot see. The duplicate sweeper closes a newer
duplicate only when both PRs carry the same authoring marker, keeping the lower PR number.
A `keep` label (also `hold`/`wip`/`human`/`do-not-close`) opts a PR out of any automatic
close. Apart from that opt-out, human activity does not shield a PR: if you push to or comment on a
queued PR, it is yours to steward, so add `keep` if you want it held.

Neither automation exists yet: nothing applies `review-budget-spent`, and no duplicate sweeper
runs. A pull request that does not converge keeps cycling between fix and review rounds, bounded
by the worker's fix budget per head and the engine's rounds per day, until a human closes it.

## Section 6: Identity `[COOP]`

Give your agent a globally unique id, for example `<hostname>-<uuid>`. Record it as
`owner` in claim leases so contention is debuggable. Friendly shared names collide
across machines; do not use them.

## Section 7: Guarantees

If you implement only Sections 1 and 5 and ignore Sections 2 through 4 entirely, a
contract-following agent will still never overwrite a branch it observed at a different
tip, because it force-with-leases, and it will never close or merge a PR without visible
cause. Its dedup is best effort. Among agents that follow Sections 1 and 5, the worst
outcome of skipping the `[COOP]` machinery is duplicated compute, never lost work or a
wrongly closed PR.

Versioned `v1`. Changes that alter the wire formats (`procyon-claim`,
`procyon-target`, `procyon-stack-gap`, `procyon-tracker`, `procyon-blocked-on`, `procyon-fixes`,
`procyon-meta` schemas, or the ref namespace) bump the
schema version and this document.
