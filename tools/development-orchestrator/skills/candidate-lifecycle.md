# Candidate Lifecycle

The status transaction is the only lifecycle authority:

`backlog/todo -> in_progress -> review -> integrating -> acceptance -> done`

The supervisor automatically migrates older task records once before it can
dispatch them. Do not repair legacy lifecycle fields manually.

Owners, reviewers and Supervisor must apply the delivery-quality and repeated
rework rules in [AI Collaboration Guide §0.7](../../../AI_COLLABORATION_GUIDE.md#07-交付品質與退修規範).
Keep finding-level verification evidence in the existing task artifact and
reference it at handoff; use the lifecycle below without extra transitions.

1. The owner works on its task branch and may push checkpoint commits. Checkpoints are recoverability evidence, not review candidates.
2. The owner runs scoped verification, pushes the final branch head, then records `CANDIDATE_SHA` and `CANDIDATE_BRANCH` with `ai-status.sh handoff`. A passing quick check on the pull request is enough to hand off. Do not wait for the full check: it starts only after approval, so waiting for it would never end.
3. The reviewer checks that exact SHA. Reviewers do not edit, commit, push, amend, rebase, or change the candidate branch. Approval records `REVIEWED_SHA`, which must exactly equal `CANDIDATE_SHA`.
4. After approval the GitHub bus starts the full check once for that SHA and merges only when it passed (see below). It records CI and merge only when the PR head is the same candidate SHA. A later push needs a fresh handoff, a new review and a new full check.
5. A merged task with `required_acceptance` enters `acceptance`; record each required key through `record-acceptance`. Tasks with no outstanding acceptance evidence become `done` automatically after the same-SHA merge.

Never call `done` directly. Never use branch-only, a merged commit message, or a stale CI run as a substitute for candidate evidence.

## Quick check and full check

| | Quick check | Full check |
| --- | --- | --- |
| When | every push to the pull request | once per approved SHA |
| Started by | GitHub | the GitHub bus, or a person with `workflow_dispatch` |
| Decides | whether the candidate is worth reviewing | whether it may merge |
| Board fields | `quick_check_status` | `full_check_status`, `full_check_run_url` |

Until `ci.yml` has a `quick-checks` job, a pull request run is itself the full check and
`quick_check_status` stays `not_run`. Hand off after scoped local verification then; do not
wait for that run.

`ci_status` is the merge gate. It is `success` only when every job in the
`full_checks` list of `config/ci-check-policy.json` completed with `success` in one
workflow run of the candidate SHA. A job that is missing, SKIPPED, NEUTRAL, CANCELLED
or still running, a run of another SHA and a failed GitHub query are not a pass.
`queued` means that nothing failed and the full check has not passed yet.

- A full check that already passed for the SHA is used as it is, also when a person
  started it before approval or when the pull request run contained the full jobs.
  Start one early for a high-risk change.
- A request that GitHub refuses, a run that does not appear and a cancelled run are
  tried again with a growing delay. Each request and its reason are in the activity
  log (`candidate_full_check_*`) and under `full_check` in the bus state. After six
  requests the task returns to `in_progress` with the last reason.
- A failed full check returns the task to the owner.
- A pull request that somebody merged without a passing full check of its SHA is not
  recorded as merged. A person decides.

During `acceptance` or after `done`, owner `progress` reports behave as `note`:
they update the message while preserving the candidate, review, CI, merge,
acceptance evidence and outstanding gates. `start` rejects those states so a
stale owner dispatch cannot silently reopen completed implementation. Use
`record-acceptance` to record verified gates; if code changes are required, ask
the reviewer to explicitly `reopen` the candidate before starting implementation.
Only the assigned reviewer may `reopen` from `acceptance` or `done`; an owner
attempt is rejected without changing state or recording a log entry. Other
implementation states retain the existing owner/reviewer reopen permissions.

When acceptance findings need the original reviewer to decide, the owner,
assigned reviewer or Supervisor can request that decision through the normal
status CLI. This records routing metadata only; it does not reopen source,
approve a candidate or grant acceptance credit. Scope is merged canonical
`acceptance` tasks with matching candidate/review/green CI and a merge SHA.

1. Read the single task using `show`. Set `ACCEPTANCE_REVIEW_SNAPSHOT_JSON`
   to a JSON object containing exactly `task_id`, `candidate_sha`,
   `candidate_generation`, `reviewed_sha`, `merge_sha`, and `reviewer` from
   that task. Use the full frozen SHAs and current assigned reviewer.
2. With your actual `AI_NAME`, run
   `request-acceptance-review <task-id> <reason> <evidence-ref>`. A second
   valid pending request is rejected. Stale metadata may be replaced only
   with a new exact current snapshot through this transaction; prior requests
   remain in the append-only log. No task status, roles, dependencies, CI,
   merge or acceptance evidence changes.
3. Normal dispatch routes the same original task through `review_ready_dispatch`
   to its current reviewer in a detached candidate workspace. It waits for any
   active/pending original-task worker, retains eligibility and dependency/
   external gates, and rejects stale queued requests and retries. Reviewers
   remain read-only: do not edit, commit, push or change branches.
4. The reviewer reads the request evidence and keeps the dispatched task/role/
   candidate fence intact. For a decision set the exact snapshot above and
   `ACCEPTANCE_REVIEW_REQUEST_ID` to the pending `request_id` supplied in the
   prompt. Source repair uses existing `reopen <task-id> <findings>`, which
   consumes the request and clears candidate/acceptance evidence under the
   existing contract. A dispatched worker must have the actual reviewer role
   and `AI_NAME` matching its dispatched agent to consume a pending request
   through reopen, and for every other reopen of a merged delivery, also while it
   is `blocked` or `done`; owner dispatch cannot claim the reviewer identity. Genuine
   unfenced reviewer decisions and nonacceptance reopen permissions retain
   their existing behavior. If no repair is needed, use
   `decline-acceptance-review <task-id> <request-id> <reason>`; it resolves only
   routing metadata and restores ordinary acceptance-owner routing. Owners and
   Supervisor cannot decline or substitute for the reviewer decision.

Invalid/stale pending requests hold dispatch closed; never change task status,
global `review_statuses`, or another worker's task/fence to route a review.
A blocker does not settle a pending request on a merged task. While both exist, `assign`
cannot change a seat, `resume-blocked` refuses every status, a finished unblock helper
leaves the task as it is, and later pull request observations are ignored. The assigned
reviewer can still decide from `blocked` with the exact snapshot and request ID. After a
decline, Supervisor restores `acceptance` through the ordinary checked resume. The
dispatcher does not wake a reviewer for a blocked task, so Supervisor has to ask for it.
While a request is pending, `record-acceptance` refuses the evidence that would complete
the task, because a `done` task has no request left to decide. Other evidence can still be
recorded. After a decline the last evidence completes the task as usual.
Requests and decisions are recorded in the existing append-only activity log.
`done` reopen permissions and all review/CI/merge/acceptance gates stay intact.

### Resuming acceptance after a repair reviewed by someone else

When a reviewer has already ruled `reopened`, keep the complete request with the
original delivery. If Supervisor changes the reviewer during the repair, a later
merge can return from `blocked` to `acceptance` through the existing
`resume-blocked` command with `TASK_RESUME_BASIS=merged_runtime_acceptance_ready`.
Use the usual identity, dependency snapshot and blocker fingerprint. Before
resuming, compare the original finding and evidence with the repair, regression
results and reviewer findings for the new delivery. Leave the task blocked if
any finding remains unresolved.

The Supervisor projection and the locked command check the original reviewer's
recorded decision, the subsequent Supervisor `reassign` naming the new reviewer
and submitting owner, the handoff, independent approval and successful merge
observation. Implementation reassignment is recorded in the activity log, which
can include rotated segments. A note, a changed seat alone or an incomplete
history cannot authorize recovery. Keep the approval receipt for the exact new
SHA and generation. The command verifies both merges in Git and checks authorship,
including former owners. Reusing any of the original SHA, generation or merge
fails. Pending reviews, failed-evidence reviews and dependency receipts keep
their existing rules.

Check ownership across the live log and **every retained archive**, including
segments older than the ruling. The board records the owner in `reassign`
and the acting owner in `start`, `progress` and `candidate_handoff`. A legacy
`assign` message generated by the board can also identify an earlier owner.
It can only disqualify a reviewer. The structured Supervisor `reassign` after
the ruling is still required. An unreadable segment blocks resumption.

If a commit attributed to the new reviewer appears in the original branch,
another `Task-ID` alone cannot clear the conflict. For a separately merged
task, the locked command needs a single distinct task ID and full candidate
and merge SHAs from that card. The candidate must contain the exact commit,
replaying its merge must reproduce the recorded tree, and that merge must be
reachable from the original merge's first parent. This covers earlier squash
merges whose source commits still appear on the original branch. Missing or
ambiguous proof keeps the task blocked.

Only Supervisor may resume. The command resolves the observed blockers and
restores evidence collection without changing the frozen delivery or awarding
any key. Supervisor cannot decide, approve or record acceptance for this repair.

#### DEV-FIX-MERGED-REOPEN-REVIEWER-20270102 verification and follow-up

| Finding | Evidence and result |
| --- | --- |
| UX5-MATCH | On read-only `show` copies at `5f0687d5`, `acceptance_review_snapshot` succeeded but `review_allows_current_merge` rejected the change from Codex2 to Antigravity2. The original reviewer reopened #727 at 2026-12-29T17:32:24Z. Supervisor recorded the new assignment at 2026-12-30T00:14:22Z. The W05 fix and the 412/413 regression results are in [the merged verification table](../../../tests/modules/matching/ux5-match-acceptance.md#2026-12-30-w05-412-測試等待條件). The new approval covers `041d24b451` and #756 merged as `ec5beb8e53`. At `2b483bae`, `validate_merged_acceptance_resume` admitted the copy. |
| UX5-CATALOG | The same reviewer remained assigned. The #765 copy had failed full CI, a cleared handoff and no merge. Both versions refused it. Resolve that delivery separately. |
| Command and refusal checks | From `tools/development-orchestrator`, run `python3 -B -m unittest -v control_plane.tests.test_merged_reopen_reviewer_change`. At `61a63e9d` the two positive cases failed with exit 1. At `2b483bae` all eight tests passed with exit 0. They compare delivery fields after resume and board and log bytes on refusal. |
| Module boundary and log decoding | At `3f9c159e`, the boundary test found an infrastructure import in the domain. At `813acbb2`, the standard library decoder rejects duplicate fields. The nine repair tests, `test_runtime_module_boundaries` and `test_development_dependencies` passed together, 36 tests with exit 0. A separate `apply_supervisor_merged_acceptance_resume` probe on the isolated board restored collection once. Repeating it left the board and log unchanged. |
| Orchestrator regression | The full pre-merge suite at `813acbb26964a352b02f14fc86373b6ac0c6f216` ran 2,485 tests with zero failures or skips, exit 0. Use a clean checkout with the repository's actual `origin/HEAD` (`origin/main`). Run the command below from its root. |

Claude2 returned [#796](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/796)
at `1386a5da83438883b344a647dc1fa55c1d8b9226` on base
`5f0687d5f4ccc0529e8927d68167ec2ec7a3a50d`. The repaired code and tests are at
`4039779ee5094f6bcc1c0f4f384b1ef41e6c6165`. To reproduce, copy only the repaired
`control_plane/tests/test_merged_reopen_reviewer_change.py` into a clean copy
of the returned version. Run the command in the refusal row above on each version.

| Finding or check | Source and observed result |
| --- | --- |
| F1, original author with a different task ID | `bin/ai_status.py` checks the other card in `_verify_reassigned_repair`. The returned command wrongly resumed on a missing card, a sibling commit with the same tree, the original merge itself, a mismatched tree and an abbreviated SHA. The repair refuses all five and permits the verified earlier squash. |
| F1, UX5-MATCH | `8de5218e`, `ffb4f3be`, `eda51c0c` and `ea86b96a` by Antigravity2 are ancestors of UX5-MATCH-DEV-21 candidate `ee5ced05`. The tree from `git merge-tree --write-tree 112535b6^ ee5ced05` matches #553. `git merge-base --is-ancestor 112535b6 562b9208^1` exited 0. Comparing the added ranges of `git diff -U0 562b9208^ 562b9208` with `git blame --line-porcelain 82772df9` on each changed file attributed all 1,333 additions to 21 commits marked Codex. |
| F2, owners before rotation | `unblock_resolution._reopen_activity` supplies the complete history to `dispatch_policy._verified_replacement_review`. The returned command ignored earlier reassignments, an isolated start, progress, handoff or assignment, a broken archive and an archive changed after projection. All seven now block. The tests compare board, live log and archived bytes before and after refusal. |
| Formal command and adjacent paths | The identical 19-test module produced 12 failed assertions including subtests on the returned code, exit 1. All 19 passed on the repair. At `c215c32c`, the module plus `test_acceptance_reviewer_handover`, `test_acceptance_collection_transfer`, `test_runtime_module_boundaries` and `test_development_dependencies` passed 190 tests, exit 0. After adding the archive replacement case, the repair module and the last two modules passed 46 tests, exit 0. |
| Read-only projection and validation | Used `show` copies of UX5-MATCH, UX5-MATCH-DEV-21 and UX5-CATALOG with an empty blocker list and copies of nine archives plus the live log. At `5f0687d5` both were refused. At `4039779e`, five calls to `merged_acceptance_resume_context` for MATCH took 3.418, 0.513, 0.483, 0.396 and 0.420 seconds. Each call reads every archive and reuses matching lines only for identical compressed content and task ID. `validate_merged_acceptance_resume` passed in 0.873 seconds. CATALOG remained ineligible. Input checksums and in-memory task fields were unchanged. Actual resumption requires a fresh blocker fingerprint. |
| Full orchestrator suite | In a clean checkout at `4039779e`, the first run passed 2,493 with no failures and two skips, exit 1. The isolated shell had dropped `XDG_RUNTIME_DIR` and `DBUS_SESSION_BUS_ADDRESS`. Restoring both from the user session let `python3 -m unittest -v test_worker_unit_cwd` pass all five tests. The full rerun below passed all **2,495** in 1,082.349 seconds with zero failures or skips, exit 0. Only this document changed after that code revision. |

```sh
export ORCH_STATUS_ROOT="$PWD"
cd tools/development-orchestrator
env -i HOME="$HOME" PATH="$PATH" LANG=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 \
  XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" DBUS_SESSION_BUS_ADDRESS="$DBUS_SESSION_BUS_ADDRESS" \
  ORCH_STATUS_ROOT="$ORCH_STATUS_ROOT" python3 bin/run_test_suite.py
```

Earlier discovery runs exposed three test environment differences. The worker's
untracked dependency link triggered the workspace check even at the baseline.
Using the tools directory as the status root broke six path checks. Cloning
from the task branch made one default-branch check see that branch as
`origin/HEAD`. The clean run keeps the dependency link in the worker checkout
and uses the repository root and default branch in the test copy.

After this fix merges and Supervisor loads the new release, Supervisor can
resume UX5-MATCH through that route. Claude must verify the four artifacts of
[run 53167792320](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53167792320)
against `ec5beb8e535639738e1f5df523523993758eb2ae` before recording
`operational_acceptance_sha` and `ux_v5_acceptance_report` on the original card.
The tooling delivery in #789 grants neither key.

### Transferring an acceptance collection to another owner

A merged task in `acceptance` can change its owner through the ordinary `reassign`
command. The reviewer, status, candidate, generation, branches, CI, merge and all
acceptance requirements and evidence stay as recorded. When no pending acceptance
review request exists, changing the reviewer in `acceptance` is refused; when a
pending non-`failed_evidence` acceptance review request exists, Supervisor can hand
that request over to an eligible independent reviewer through the separate `reassign`
path described below. `assign` cannot change either role in `acceptance`.

Native management does this with `reassign <new-owner> <same-reviewer> <message>`.
From the CLI, read the task, then bind that exact record:

```sh
export AI_NAME=Supervisor
CLAIM="$("$STATUS_CLI" show "$TASK_ID" --claim-snapshot)"
TASK_EXPECTED_OWNER="$OWNER" TASK_EXPECTED_REVIEWER="$REVIEWER" TASK_CLAIM_SNAPSHOT="$CLAIM" \
  "$STATUS_CLI" reassign "$TASK_ID" "$NEW_OWNER" "$REVIEWER" "$REASON"
```

One board transaction checks everything before it writes. Right before the save it checks
the runtime state, the approval queue and the worktrees again. It holds the locks of the
approval queue and the runtime state, in this order and after the board lock, until the
board and the log entry are written. An approval, pause or lease that was there first
refuses the transfer, and a later one waits. The transaction refuses, and leaves the board
and activity log unchanged, when:

- a binding is missing or the task changed since the snapshot, even by a note;
- review, CI and merge do not cover the same candidate, or no required acceptance is
  outstanding. Review needs the independent reviewer's `approve` receipt for this
  generation. A task with any quick or full check field needs `full_check_status=success`;
- a recorded `operational_acceptance_sha` or `dev_deploy_sha` is not the `merge_sha`;
- `merge_sha` is not on the integration trunk, or is not the merge of this candidate.
  Merging the candidate into that commit's first parent must give the same tree, which
  holds for a squash merge and for a merge commit;
- the new owner is outside `eligible_agents`, or the reviewer is a previous owner or the
  owner who submitted the candidate. Names are compared as the board reads them, so an alias
  such as `Codex (legacy alias)` or `claude 2` in an earlier record is the same agent. The
  record keeps the name it has;
- the current or the new owner is the reviewer who approved this candidate or decided its
  recorded acceptance review, also when another agent has that seat now. As a previous owner
  it could no longer be the independent reviewer, and the collection could not change hands
  again;
- an acceptance review request is outstanding or has no complete reviewer decision. A
  pending request stays, and the assigned reviewer settles it first. A decision counts when
  its reviewer had the seat from the request to the decision, whoever has it now. After a
  seat change only a complete chain of `seat_fallbacks` for this candidate shows that: from
  the reviewer of the handoff to the current one, recorded by Supervisor, in order. This
  holds as well when the reviewer of the handoff is back in the seat. Without any recorded
  change of that seat they had it all the time. Changes for an earlier candidate do not
  count, here and for the review of the merge, if they stand in front, are recorded by
  Supervisor in order, and are older than the first change for this candidate and than the
  request. Resuming a blocked task and dependency receipts still read the whole record;
- a hold, any human, credential, production, deployment or external data gate,
  `requires_human_approval`, a pending `gate_status`, a completion track in
  `external_wait`, `waiting_for` or an open blocker exists;
- a worker of this task is not in a terminal status, may still have a process, or has a
  result that is not recorded. This includes workers that are only left in
  `maintenance.pruned_worker_evidence`. A delivery without a process, such as an inbox
  payload, ends only with its own final receipt on the task, whatever its status says. If
  only another record of the run names this task, that receipt is on the task it names;
- the task has a dispatch pause or a pending approval. Every entry in the queue's `pending`
  list counts, whatever its own status says. Workers, pauses and approvals belong to every
  task named by the record, its worker, that worker's request snapshot or the receipt of
  the run. A receipt counts by its run ID and its `lease_id`, also when the record of a
  running worker names another task, and for every other name that the records of that run
  have: `run_id`, `launched_run_id` and `reservation_id`. Several records can be of one run,
  such as two with the same reservation, and then a task that any of them names counts for
  all of them. Two records with one name and different reservations are of different runs. A
  pause or approval that waits under such a name counts for both. One that names no task
  counts as this task's, unless it is a chair, planning or coordination run without a task's
  write scopes. So does an approval whose run may have been dropped from the runtime state;
- the runtime state or approval queue is missing or cannot be read, the runtime state lost
  a section or a worker it had, or `ORCH_STATE_FILE` or `ORCH_APPROVAL_QUEUE_FILE` is
  empty or names another file than the configuration;
- a worktree of this task has uncommitted or untracked files, or a task branch has
  commits that were never pushed. This includes the dispatcher's numbered directories,
  detached worktrees, review worktrees, the worktrees of earlier owners, and every worktree
  and every branch that a recorded run of this task had, wherever the worktree was moved and
  whatever it has checked out now. Only the `node_modules` links that the dispatcher makes,
  to the same place in the main checkout, are no work;
- a recorded run of this task worked in a place of its own, and work is left there: a clone
  with uncommitted files or commits that were never pushed, or a directory with files that
  no Git worktree accounts for. In the main checkout, which everyone uses, only uncommitted
  files within the `write_scopes` of the task count. A place that is gone holds nothing;
- a registered worktree of this task is missing, or something else is in its place;
- a run of other work that may still act uses the same branch or one of these worktrees.
  Its workspace, branch and Git registration count wherever the dispatcher looks for them:
  in the run's record, its request or the metadata its adapter reported. If the branch is in
  no worktree, this includes the directory that the dispatcher would make for the new owner,
  and the registration that Git would give it, which can be the one of a removed worktree;
- the dispatcher would start nobody in the workspace of the new owner because a record of a
  writer that does not name this task still has it, also when the run itself is over. It goes
  by each record alone: one dropped to `maintenance.pruned_worker_evidence` in an open status
  such as `manual_pending` keeps its branch, directory and registration whatever its receipt
  says, and an inbox delivery that names several tasks ends only with the receipt on the first
  one. This also counts where another record of the same run names this task;
- the dispatcher would not continue on the recorded branch: `execution_branch` is not
  text, there is none and `candidate_branch` is `not_applicable`, or Git or a shell does not
  take the name. It would start a new branch for the new owner instead;
- the dispatcher would send the new owner to the main checkout: the task is a `planning`
  one, `worker_worktrees.enabled` is `false`, or Git cannot check the branch out, because an
  existing branch such as `a/b` rules out `a/b/c`, or an unfinished rebase or bisect holds
  it. A branch that is only on the remote, or not made yet, is no obstacle;
- the branch is checked out where the dispatcher would not continue: outside its worktree
  root or at that root itself, in the reviewers' directory, in more than one worktree, or at
  a path that it misreads, with a blank at the end or a line break. It would otherwise add a
  second writable checkout or not find the directory;
- the branch is in no worktree, and the dispatcher could not make one for the new owner. The
  first directory name of that owner and task that is free, or has the branch checked out,
  holds a clone or a link with the branch, where it would start nobody, or is a broken link
  or a missing worktree that is still registered. A clone on another branch is no obstacle;
- another unfinished task has a `dependency-track` on this delivery. That receipt names
  the implementation owner, so a transfer would stop the dependent work.

The transfer adds the old owner to `previous_owners` and records a new
`owner_transfer_id`. Native management compares every candidate, acceptance, merge and
branch field before and after the command and rejects any change, so
`candidate_generation` and `execution_branch` stay as they were. The dispatcher sends the
owner of a transferred collection to its `execution_branch`, or to its `candidate_branch`
when none is set.

The activity log entry carries the `owner_transfer_id` and is written after the board is
saved. If an error is reported, the log decides, not the call that failed:

- the whole entry is there as a line that ends with LF: the transfer has happened and the
  command succeeds, also when closing the log failed;
- it is not: the board is restored, and the same command can be repeated. Restoring the
  board only renames a second name of it and needs no space on a full disk.
  `current-work.md` may name the new owner until the next command writes it again;
- the log or a new archived segment cannot be read, or the old board cannot be put back: the
  command fails and says that the transfer is not settled. Do not repeat it. Run `sync` first.

In the last case, and when the process dies on the way, the entry is kept in
`.ai-status.json.owner-transfer`. The next command that changes the board settles it before
anything else. It looks for the `owner_transfer_id` in the log and in every segment that was
rotated out of it since the transfer began, under the lock of the log. It writes the entry
only if the board has that transfer and none of them has the whole line, and refuses if one
of them cannot be read. The file goes only after that check. A rotation itself archives the
whole log and keeps its last lines, so one entry can be in both places; recovery adds none.

Every board command writes its log entries in the same way:

1. The entry is kept in `.ai-activity-log.jsonl.unfinished`.
2. A line of blanks of the same length is appended. It needs all the space, and a cut one
   does no harm, because readers skip blanks.
3. The entry goes over these blanks. Only that place decides whether it is written. An equal
   entry of an earlier command does not count and is never touched.
4. If that fails, blanks go over it again and the command fails. The kept file goes last.

The activity log is never cut or rewritten for this, because a writer without its lock may
append at any time. Such a writer can only append behind the line, never join it. Lines of
blanks can stay behind. If the blanks cannot be written either, or the process dies, the
kept file stays. The next command that changes the board clears the rest first, wherever it
stopped and also after a rotation, and refuses while it cannot. Until then that one line is
not valid JSON. An ordinary command that dies between its whole entry and the board leaves
that entry in the log, as before.

Only LF separates entries of the activity log. Entries escape U+0085, U+2028 and U+2029, and
readers must not split on them.

The new owner collects evidence only. Until the reviewer reopens it, a transferred delivery
keeps its candidate, merge and evidence on every route:

- its owner cannot use `start`, `reopen` or `handoff`, and `progress` only updates the message;
- `resume-blocked` restores only `acceptance`, through the checked merged-acceptance resume;
- a finished unblock helper leaves it blocked, and Supervisor then restores `acceptance`.
  A helper that records `resolved_parent_status: blocked` still updates what it waits for;
- later pull request observations through `reconcile-candidate` are ignored;
- while it is blocked, `assign` can move a seat, but not make an earlier owner the reviewer,
  or the reviewer who approved the candidate or decided its acceptance review the owner.
  Whoever gives up the owner seat is added to `previous_owners` and counts as an earlier
  owner at once, also when both seats change in one command. This holds for every merged
  delivery, transferred or not. For a transferred one, `assign` also cannot change the
  status, candidate, merge, evidence, required acceptance or the acceptance text, whether
  they come from `TASK_ACCEPTANCE` or from the metadata.

A long collection keeps the approval of the reviewer it was submitted to, and of the one in
that seat now, when older worker receipts are dropped, also while it is blocked.

The reviewer's `reopen` starts development again. It records the same branch as
`execution_branch`, because it clears the candidate, and ends the transfer, so the next
candidate follows the ordinary lifecycle.

After a transfer, `candidate_review_handoff` still names the owner who submitted the
candidate, and `previous_owners` includes them. For this reason a new development
`dependency-track` cannot be bound to the delivery. Dependents wait for its completion.

`next` keeps the current collection instructions. The message is stored with the handoff
and in the activity log. Use `note` afterwards if the instructions must change. A used
snapshot never matches again, so repeating the command cannot hand the task over twice.

`TASK_CLAIM_SNAPSHOT` also binds an ordinary `reassign` when it is supplied, and `next`
is then kept in the same way. Without it, ordinary reassignment works as before.

### Handing over a pending acceptance review to another reviewer

When a merged task in `acceptance` has a pending non-`failed_evidence`
`acceptance_review_request` bound to the current candidate (for example, because the
assigned reviewer exhausted quota), Supervisor can hand that review over to another
eligible independent reviewer while keeping the owner unchanged:

```sh
export AI_NAME=Supervisor
CLAIM="$("$STATUS_CLI" show "$TASK_ID" --claim-snapshot)"
TASK_EXPECTED_OWNER="$OWNER" TASK_EXPECTED_REVIEWER="$OLD_REVIEWER" TASK_CLAIM_SNAPSHOT="$CLAIM" \
  "$STATUS_CLI" reassign "$TASK_ID" "$OWNER" "$NEW_REVIEWER" "$REASON"
```

The transaction requires `TASK_EXPECTED_OWNER`, `TASK_EXPECTED_REVIEWER`,
`TASK_CLAIM_SNAPSHOT` and a non-empty reason, and rejects conflicting flags
(`TASK_REASSIGN_REOPEN`, `TASK_EVIDENCE_REF`, `TASK_HANDOFF_FROM`, `TASK_HANDOFF_TO`,
`ACCEPTANCE_REVIEW_SNAPSHOT_JSON`), `failed_evidence` requests, active holds or open
blockers, non-`done` downstream tasks bound via `dependency_tracks`, unverified merges,
owner changes, ineligible reviewers, and any reviewer who worked on the delivery
(`worked_on_it`, `former_owners` including owner receipts in `worker_outcomes`,
`_source_independent`, including aliases and commits in the merged range). It reuses
the same idle-runtime, dispatch-pause and pending-approval checks as owner transfer, and
rechecks them under the approval and runtime locks before committing board and log
together.

The handover keeps `owner`, `previous_owners`, `candidate_sha`, `candidate_branch`,
`candidate_generation`, `candidate_review_handoff`, `reviewed_sha`, `ci_sha`,
`ci_status`, `merge_sha`, the original approval receipt in `worker_outcomes`,
`required_acceptance`, `acceptance_evidence`, and the original request's `request_id`,
`requested_at`, `requested_by`, `reason`, `evidence_ref` and `original_reviewer`. It
updates `reviewer` and `acceptance_review_request.reviewer` to the new reviewer,
records `handed_over_to`, `handed_over_at`, `handed_over_by` and `handover_id` on the
request, and appends a Supervisor-recorded `seat_fallbacks` entry with
`seat: "reviewer"` bound to `candidate_sha`.

`pending_acceptance_review` and `_is_settled_review` verify the handover against the
complete `seat_fallbacks` chain for this candidate. Once handed over, the old reviewer
can no longer settle the request with a late `decline-acceptance-review` or `reopen`,
and the task remains blocked from owner transfer and completing `record-acceptance`
until the new reviewer decides. After the new reviewer settles the request (verified
from `handed_over_at` through `resolved_at` with an unbroken chain), ordinary owner
transfer and `record-acceptance` become eligible again. No reviewer who approved the
candidate, held its reviewer seat in `seat_fallbacks`, or decided any acceptance review
for this candidate may later take the owner seat. Quota exhaustion can justify a
handover. It provides no acceptance evidence. Supervisor cannot decide, approve or
record acceptance in place of the reviewer.

To compare the board with an installed management release, run the following
from `tools/development-orchestrator` in a clean shell. Point `DEVELOPMENT_SUPERVISOR_DIR`
at the directory containing the installed `native.py`.

```sh
DEVELOPMENT_SUPERVISOR_DIR="$HOME/.local/share/development-supervisor/active" \
  python3 -B -m unittest -v control_plane.tests.test_acceptance_reviewer_handover.ManagementHandoverProbeTests
```

Both cases exercise `reassign` on temporary boards. With the directory set, they
also check the installed entry point's first refusal and compare the board and log
byte for byte. The current management checks reject a pending handover with
`acceptance is not transferable` and a same-seat continuation with
`unchanged assignment`. A passing board test alone cannot establish support
in management.

### Continuing a declined failed-evidence review

For an in-progress task, Supervisor can use the existing
`reassign <task-id> <owner> <reviewer> <message>` with both roles unchanged. Read the task with `show`, set `TASK_EXPECTED_OWNER` and
`TASK_EXPECTED_REVIEWER` to the current roles, and put the full current
`request_id` and `candidate_sha` near the start of the message as separate
values. The Supervisor limits the message to 280 characters.

Leave `TASK_HANDOFF_FROM`, `TASK_HANDOFF_TO` and
`ACCEPTANCE_REVIEW_SNAPSHOT_JSON` unset together. Under the board lock,
the transaction checks both identifiers against the current decline, derives
the sender from the ruling reviewer and checks the original owner, reviewer
independence, open blockers, holds, approvals and active workers. A note alone
cannot authorize work. A replay or a change of either seat is refused.

Before requesting, routing or deciding a failed-evidence review, check
the reviewer against the owner, earlier owners and owner seat changes for
the submitted SHA. Use the board's agent aliases for these comparisons.
The same check applies to a continuation after the branch head has changed.

While a failed-evidence request is pending, declined or invalidated, ordinary
`assign` cannot replace the request, either seat, the submitted candidate,
its CI results, the review file or the evidence references. Supervisor can
still set and clear a manual hold. The original owner must remain eligible
under the card's role lists or its legacy agent list.

Check live and pruned worker records together. A pause or pending approval
can identify the task by the run or reservation on its receipt. Removing a
worker from the live list does not end an outstanding delivery. For example,
an inbox delivery needs its own ending receipt even after interruption.
If a worker has a result file, verify that the recorded result matches
that file. A later report of a blocker must be accounted for before repair.
If a pending approval refers to a dropped run whose card can no longer be
verified, resolve that approval before continuing.
Use the configured runtime and approval files. An empty path override, a
conflicting path or a lost lease prevents continuation. Both commands recheck
holds just before saving and keep the approval queue and runtime state locked
through the board and activity log writes.

Explicit callers must supply all three values with the exact current
snapshot. This remains required for invalidated evidence (the same IDs can
span multiple CI observations) and failed-evidence `resume-blocked`.
Partial bindings, duplicate JSON keys, mismatched value types and abbreviated
identifiers fail closed. Even after a PR closes or its head changes, verify
reviewer independence against the original submission recorded in the ruling.
A checked `resume-blocked` resolves the reviewer wait and restores `in_progress`.

Both commands record the Supervisor's `engineering_continuation` separately
from the failed delivery. It binds the task, owner, reviewer, request ID,
candidate SHA and generation to the complete decision and CI observation.
The decision stays in `acceptance_review_request`. Keep the original handoff,
history, failure receipt and acceptance requirements intact during repair.
A change to the ruling or candidate invalidates the authorization.

Verify that the dispatcher actually delivers one development run to the
original owner. A successful board command or a dispatch policy decision
alone does not establish delivery. Check the queue, the lease and the owner's
receipt on the same isolated board. Automatic and manual dispatch both check
the original submission and the current holds. The owner gets the existing
candidate generation and a writable development workspace. The queued task
and the lease must also carry the same continuation and ruling, since an
older attempt may have the same owner and generation.

Successful launch records the ruling digest in
`queue.delivered_continuations[task_id]` with the worker lease. Waiting for
capacity or approval before launch does not consume the delivery. A restart,
a retry of the old worker or a final progress report cannot launch the same
repair again. Never turn a declined request back into
a pending review to make it dispatch. An owner worker must retain its run ID
and role through `start`, `progress` and `handoff`, including when it writes
a note or reports a blocker.

Before saving `start`, `progress` or `handoff`, the board checks for pauses,
pending approvals and competing deliveries again under the approval and
runtime locks. The owner's own lease must identify the same continuation,
ruling and candidate. A lease waiting for approval or retry cannot submit
the repair. A direct owner command cannot take over a worker's live lease.

Only the owner's formal `handoff` of a different commit to the independent
reviewer archives the ruling in `acceptance_review_history` and consumes the
continuation. The same transaction creates the replacement generation and
clears prior check results. The archived ruling links the owner's handoff
receipt to both the replacement SHA and the replacement generation. If CI invalidated the request, the original
history entry keeps the first observation. Its `settled_*` fields record
the final observation, including who invalidated the request and when.
Follow the usual review and CI gates for that
exact SHA. The failed collection grants no external acceptance credit.

For an unblock helper, completing the helper does not erase later parent
blockers. If a planning or recovery delivery leaves routing or implementation
work outstanding, record `resolved_parent_status: blocked`,
`resolved_parent_next` and `resolved_parent_waiting_for` through canonical task
metadata before merge. The merge transaction preserves that disposition and
records `resolved_parent_at`; it must not silently replace it with `todo`.

A helper-backed `resume-blocked` must name a completed helper for that parent,
with a resumable disposition and no open parent blocker newer than its
resolution. Legacy helpers without a valid `resolved_parent_at` remain held;
mutable `last_update` is never completion evidence. Updating a note or progress
does not renew resolution evidence. The chair keeps
such held parents visible as `wait_for_parent_resolution`, without repeatedly
dispatching their owners or creating the same helper. After actually resolving
the remaining blocker, Supervisor can explicitly resume the parent with the
new evidence and without claiming the old helper resolved it.

## Development-only dependencies

Normal dependencies retain their terminal meaning. Only when the task specification
permits development against an integrated interface can the Supervisor explicitly
bind an existing edge of an unstarted implementation that has its own final gate.
Leave UAT, release and other acceptance dependencies untouched. Never infer this
permission from the name of a task, a passing check, or an outstanding external gate.

```sh
AI_NAME=Supervisor "$STATUS_CLI" dependency-track "$TASK_ID" "$UPSTREAM_ID" development "$MERGE_SHA" "$REASON"
```

The transaction verifies a reachable merge, the exact handoff and reviewer approval
generation, green CI on the reviewed candidate, PR and CI references, and recorded
operational evidence for that merge. It logs the rationale and stores the delivery on
that edge. It grants no acceptance credit and changes neither owner nor status.
Reopening or changing the source invalidates the development shortcut. Other edges
still apply. Final acceptance waits for upstream completion.

Before work starts, restore the ordinary edge by repeating the command with
`terminal` instead of `development` and the same bound merge SHA. A subsequent
development binding requires fresh evidence. Dispatched workers cannot set tracks.
