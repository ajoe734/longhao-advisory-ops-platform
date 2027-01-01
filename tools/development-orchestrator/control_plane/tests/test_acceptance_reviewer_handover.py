"""Reviewer handover for pending acceptance review requests."""
from __future__ import annotations

import importlib
import json
import os
import re
import sys
from copy import deepcopy
from unittest import mock

from control_plane.domain.dispatch_policy import (
    _verified_reviewer_seat_chain,
    current_engineering_continuation,
    declined_failed_evidence_snapshot,
    development_receipt,
    failed_evidence_continuation_snapshot,
    invalidated_failed_evidence_snapshot,
    pending_acceptance_review,
)
from control_plane.tests.test_acceptance_collection_transfer import (
    BRANCH,
    NEW,
    OLD,
    REVIEWER,
    TASK,
    AcceptanceCollectionBoard,
)
from control_plane.usecases.acceptance_collection_transfer import (
    acceptance_review_handover_block,
    acceptance_transfer_block,
)
from control_plane.usecases.task_board_commands import TASK_BOARD_SCRIPT

PRESERVED_DELIVERY_KEYS = (
    "owner",
    "previous_owners",
    "owner_transfer_id",
    "status",
    "candidate_sha",
    "candidate_branch",
    "candidate_generation",
    "candidate_lifecycle_version",
    "candidate_review_handoff",
    "reviewed_sha",
    "ci_sha",
    "ci_status",
    "full_check_status",
    "quick_check_status",
    "merge_sha",
    "worker_outcomes",
    "required_acceptance",
    "acceptance_evidence",
    "next",
)


class AcceptanceReviewerHandoverTests(AcceptanceCollectionBoard):
    def request_pending_review(self, requester: str = OLD, reason: str = "Verify F-E01", evidence_ref: str = "docs/e.md"):
        snapshot = self.api.review_request_snapshot(self.task(), None)
        self.assertIsNotNone(snapshot)
        result = self.command(
            "request-acceptance-review",
            [TASK, reason, evidence_ref],
            requester,
            ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snapshot),
        )
        self.assertTrue(result.ok, result.error)
        return self.task()["acceptance_review_request"], snapshot

    def handover(self, reviewer: str = "Claude", *, owner: str = OLD, message: str = "Quota exhausted", actor: str = "Supervisor", **env):
        return self.command(
            "reassign",
            [TASK, owner, reviewer, message],
            actor,
            **{**self.binding(), **env},
        )

    def review_snapshot_env(self, reviewer: str | None = None):
        task = self.task()
        request = task["acceptance_review_request"]
        snap = self.api.review_request_snapshot(task, None)
        if reviewer is not None:
            snap["reviewer"] = reviewer
        return {
            "ACCEPTANCE_REVIEW_SNAPSHOT_JSON": json.dumps(snap),
            "ACCEPTANCE_REVIEW_REQUEST_ID": request["request_id"],
        }

    def test_handover_preserves_request_and_delivery_facts_and_binds_seat_chain(self):
        for requester in (OLD, REVIEWER, "Supervisor"):
            with self.subTest(requester=requester):
                self.setUp()
                original_request, _ = self.request_pending_review(requester=requester, reason="Check edge", evidence_ref="note#1")
                before = deepcopy(self.task())
                binding = self.binding()
                result = self.handover("Claude", message="Quota exhausted; hand over review")
                self.assertTrue(result.ok, result.error)
                after = self.task()

                self.assertEqual(after["reviewer"], "Claude")
                for key in PRESERVED_DELIVERY_KEYS:
                    self.assertEqual(after.get(key), before.get(key), f"field {key} changed")

                req = after["acceptance_review_request"]
                for key in ("request_id", "requested_at", "requested_by", "reason", "evidence_ref", "task_id",
                            "candidate_sha", "candidate_generation", "reviewed_sha", "merge_sha"):
                    self.assertEqual(req[key], original_request[key], f"request.{key} changed")
                self.assertEqual(req["state"], "pending")
                self.assertEqual(req["reviewer"], "Claude")
                self.assertEqual(req["original_reviewer"], REVIEWER)
                self.assertEqual(req["handed_over_to"], "Claude")
                self.assertEqual(req["handed_over_by"], "Supervisor")
                self.assertRegex(req["handover_id"], r"^[0-9a-f]{32}$")
                self.assertTrue(req["handed_over_at"])

                moves = after["seat_fallbacks"]
                self.assertEqual(len(moves), 1)
                self.assertEqual(moves[0]["by"], "Supervisor")
                self.assertEqual(moves[0]["seat"], "reviewer")
                self.assertEqual(moves[0]["previous"], REVIEWER)
                self.assertEqual(moves[0]["current"], "Claude")
                self.assertEqual(moves[0]["cause"], "Quota exhausted; hand over review")
                self.assertEqual(moves[0]["candidate_sha"], self.candidate)
                self.assertEqual(moves[0]["at"], req["handed_over_at"])
                self.assertTrue(_verified_reviewer_seat_chain(after, REVIEWER, "Claude"))
                self.assertIsNotNone(pending_acceptance_review(after))

                entries = [json.loads(line) for line in self.log.read_text().splitlines()]
                self.assertEqual(entries[-1]["type"], "reassign")
                self.assertEqual(entries[-1]["review_handover_id"], req["handover_id"])
                self.assertEqual(entries[-1]["previous_reviewer"], REVIEWER)
                self.assertEqual(entries[-1]["original_reviewer"], REVIEWER)
                self.assertEqual(entries[-1]["request_id"], req["request_id"])

                # Replay with stale snapshot is refused without changing bytes.
                self.assert_refused(
                    lambda: self.command("reassign", [TASK, OLD, "Claude", "replay"], "Supervisor", **binding),
                    "reviewer changed before reassignment",
                )

    def test_requires_bindings_supervisor_actor_and_forbids_conflicting_inputs(self):
        self.request_pending_review()
        self.assert_refused(lambda: self.handover("Claude", actor=OLD), "Only Supervisor")
        self.assert_refused(lambda: self.handover("Claude", actor=REVIEWER), "Only Supervisor")
        with self.lease(OLD) as run:
            self.assert_refused(lambda: self.handover("Claude", **run), "Only Supervisor")
        for missing in ("TASK_EXPECTED_OWNER", "TASK_EXPECTED_REVIEWER", "TASK_CLAIM_SNAPSHOT"):
            with self.subTest(missing=missing):
                binding = self.binding()
                del binding[missing]
                self.assert_refused(
                    lambda: self.command("reassign", [TASK, OLD, "Claude", "quota"], "Supervisor", **binding),
                    missing,
                )
        stale = self.binding()
        self.assertTrue(self.command("note", [TASK, "Updated note"], OLD).ok)
        self.assert_refused(
            lambda: self.command("reassign", [TASK, OLD, "Claude", "quota"], "Supervisor", **stale),
            "changed after",
        )
        for flag in ("TASK_REASSIGN_REOPEN", "TASK_EVIDENCE_REF", "TASK_HANDOFF_FROM", "TASK_HANDOFF_TO",
                     "ACCEPTANCE_REVIEW_SNAPSHOT_JSON"):
            with self.subTest(flag=flag):
                self.assert_refused(lambda: self.handover("Claude", **{flag: "1"}), flag)
        self.assert_refused(lambda: self.handover("Claude", message="   "), "reason is required")

    def test_rejects_ineligible_or_non_independent_reviewers_and_leaves_bytes_unchanged(self):
        self.request_pending_review()
        self.assert_refused(lambda: self.handover(OLD), "cannot equal owner")
        self.assert_refused(lambda: self.handover("agy2"), "cannot equal owner")
        self.assert_refused(lambda: self.handover("Antigravity2 (legacy alias)"), "cannot equal owner")

        original = deepcopy(self.task())
        for name, changes in (
            ("previous_owners", {"previous_owners": ["Claude"]}),
            ("previous_owners alias", {"previous_owners": ["claude 2"]}),
            ("handoff owner", {"candidate_review_handoff": {**original["candidate_review_handoff"], "owner": "Claude"}}),
            ("seat_fallbacks owner move", {"seat_fallbacks": [{
                "at": "2026-12-28T10:00:00Z", "by": "Supervisor", "seat": "owner",
                "previous": "Claude", "current": OLD, "cause": "quota", "candidate_sha": self.candidate,
            }]}),
            ("legacy eligibility list", {"eligible_agents": [OLD, REVIEWER]}),
            ("strict eligibility dict", {"eligible_agents": {"owner": [OLD], "reviewer": [REVIEWER]}}),
        ):
            with self.subTest(name=name):
                self.write({**original, **changes})
                target = "Claude2" if "alias" in name else "Claude"
                self.assert_refused(lambda: self.handover(target), "Cannot hand over acceptance review")

    def _failed_evidence_task(self, req_state: str, branch: str = BRANCH) -> tuple[dict, dict]:
        """Build a valid failed_evidence card on this isolated board for pending/declined/invalidated."""
        product_sha = "b" * 40
        pr_url = "https://github.com/example/project/pull/5"
        ci_run_url = "https://github.com/example/project/actions/runs/7/job/8"
        base_request = {
            "task_id": TASK,
            "kind": "failed_evidence",
            "owner": OLD,
            "reviewer": REVIEWER,
            "candidate_sha": self.candidate,
            "candidate_branch": branch,
            "candidate_generation": "gen-1",
            "product_sha": product_sha,
            "ci_status": "failure",
            "ci_sha": self.candidate,
            "ci_run_url": ci_run_url,
            "pr_url": pr_url,
            "development_for": "PRODUCT",
            "request_id": "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6",
            "state": "pending",
            "requested_by": OLD,
            "requested_at": "2026-12-26T13:49:30Z",
            "reason": "Review failed assertions",
            "evidence_ref": "receipt-1",
        }
        task = {
            "id": TASK,
            "title": "Failed evidence",
            "phase": "test",
            "owner": OLD,
            "reviewer": REVIEWER,
            "status": "in_progress",
            "task_class": "implementation",
            "mutates_canonical": True,
            "development_for": "PRODUCT",
            "acceptance": [f"Keep product {product_sha} fixed"],
            "depends_on": [],
            "artifacts": [],
            "candidate_lifecycle_version": 1,
            "candidate_sha": self.candidate,
            "candidate_branch": branch,
            "candidate_generation": "gen-1",
            "candidate_review_handoff": {
                "owner": OLD,
                "reviewer": REVIEWER,
                "candidate_sha": self.candidate,
                "candidate_branch": branch,
                "candidate_generation": "gen-1",
            },
            "ci_status": "failure",
            "ci_sha": self.candidate,
            "ci_run_url": ci_run_url,
            "pr_url": pr_url,
            "last_update": "2026-12-28T13:10:08Z",
            "next": "Review failed evidence",
        }
        if req_state == "pending":
            task["acceptance_review_request"] = base_request
            return task, {}
        declined_request = {
            **base_request,
            "state": "declined",
            "resolved_by": REVIEWER,
            "resolved_at": "2026-12-26T14:04:12Z",
            "resolution": "Product defect confirmed; keep failed evidence.",
        }
        if req_state == "declined":
            task["acceptance_review_request"] = declined_request
            snap = declined_failed_evidence_snapshot(task)
            self.assertIsNotNone(snap)
            return task, snap
        if req_state == "invalidated":
            history_entry = {
                **declined_request,
                "resolved_run_id": "run-rev-1",
                "observation_seq": 1,
            }
            invalidated_request = {
                **declined_request,
                "resolved_run_id": "run-rev-1",
                "state": "invalidated",
                "previous_state": "declined",
                "invalidated_reason": "ci_observation_changed",
                "invalidated_at": "2026-12-26T14:10:00Z",
                "invalidated_by": "Supervisor",
                "observation_seq": 1,
                "observed_ci_status": "running",
                "observed_ci_sha": self.candidate,
                "observed_ci_run_url": ci_run_url,
                "observed_pr_url": pr_url,
                "observed_handoff_current": False,
            }
            task.pop("candidate_review_handoff")
            task["ci_status"] = "running"
            task["acceptance_review_request"] = invalidated_request
            task["acceptance_review_history"] = [history_entry]
            snap = invalidated_failed_evidence_snapshot(task)
            self.assertIsNotNone(snap)
            return task, snap
        raise ValueError(f"unknown req_state: {req_state}")

    def test_rejects_commit_author_for_squash_and_true_merge(self):
        # Create a candidate commit carrying LLM-Agent: Claude2 trailer.
        (self.worktree / "authored.txt").write_text("by claude2")
        self.git("add", "-A", cwd=self.worktree)
        self.git("commit", "-q", "-m", "feat: by claude2\n\nLLM-Agent: Claude2", cwd=self.worktree)
        candidate = self.git("rev-parse", "HEAD", cwd=self.worktree)
        self.git("push", "-q", "--force", "origin", BRANCH)

        for merge_mode in ("squash", "merge"):
            with self.subTest(merge_mode=merge_mode):
                self.git("reset", "-q", "--hard", f"{self.merge}^")
                if merge_mode == "squash":
                    self.git("merge", "-q", "--squash", BRANCH)
                    self.git("commit", "-q", "-m", "squashed")
                else:
                    self.git("merge", "-q", "--no-ff", "-m", "merged", BRANCH)
                self.git("push", "-q", "--force", "origin", "dev")
                merge = self.git("rev-parse", "HEAD")
                task = deepcopy(self.task())
                task["candidate_sha"] = candidate
                task["reviewed_sha"] = candidate
                task["ci_sha"] = candidate
                task["merge_sha"] = merge
                task["candidate_review_handoff"]["candidate_sha"] = candidate
                task["worker_outcomes"]["codex-1"]["candidate_sha"] = candidate
                task.pop("acceptance_review_request", None)
                self.write(task)
                self.request_pending_review()
                self.assert_refused(lambda: self.handover("Claude2"), "not source-independent")

    def test_rejects_former_owner_from_worker_outcomes_for_squash_and_true_merge(self):
        # F1: neutral summaries and empty role in worker_outcomes must still block handover,
        # without relying on commit trailers or previous_owners / seat_fallbacks.
        for merge_mode in ("squash", "merge"):
            with self.subTest(merge_mode=merge_mode):
                self.setUp()
                # Ensure candidate commit has NO LLM-Agent trailer.
                (self.worktree / f"plain-{merge_mode}.txt").write_text("neutral commit")
                self.git("add", "-A", cwd=self.worktree)
                self.git("commit", "-q", "-m", "chore: neutral commit without trailer", cwd=self.worktree)
                candidate = self.git("rev-parse", "HEAD", cwd=self.worktree)
                self.git("push", "-q", "--force", "origin", BRANCH)
                self.git("reset", "-q", "--hard", f"{self.merge}^")
                if merge_mode == "squash":
                    self.git("merge", "-q", "--squash", BRANCH)
                    self.git("commit", "-q", "-m", "squashed")
                else:
                    self.git("merge", "-q", "--no-ff", "-m", "merged", BRANCH)
                self.git("push", "-q", "--force", "origin", "dev")
                merge = self.git("rev-parse", "HEAD")

                base_task = deepcopy(self.task())
                base_task["candidate_sha"] = candidate
                base_task["reviewed_sha"] = candidate
                base_task["ci_sha"] = candidate
                base_task["merge_sha"] = merge
                base_task["candidate_review_handoff"]["candidate_sha"] = candidate
                base_task["worker_outcomes"]["codex-1"]["candidate_sha"] = candidate
                base_task.pop("previous_owners", None)
                base_task.pop("seat_fallbacks", None)
                base_task.pop("acceptance_review_request", None)

                # Neutral summaries with role="owner" and role="" (no previous_owners/seat_fallbacks).
                for role, agent, target, summary in (
                    ("owner", "Claude", "Claude", "接續處理，尚未交審"),
                    ("owner", "Claude", "Claude", "Running the finance regression suites"),
                    ("", "Claude", "Claude", "接續處理，尚未交審"),
                    ("", "Claude", "Claude", "Running the finance regression suites"),
                    ("owner", "claude 2", "Claude2", "接續處理，尚未交審"),
                    ("", "Claude2 (legacy alias)", "Claude2", "Running the finance regression suites"),
                    ("owner", "Claude", "Claude (legacy alias)", "接續處理，尚未交審"),
                ):
                    with self.subTest(merge_mode=merge_mode, role=role, agent=agent, target=target, summary=summary):
                        task = deepcopy(base_task)
                        task["worker_outcomes"] = {
                            "prior-0": {
                                "agent": agent, "role": role, "outcome": "progress", "command": "progress",
                                "candidate_sha": None, "candidate_generation": None, "summary": summary,
                                "at": "2026-12-01T00:00:00Z", "lease_id": "l0",
                            },
                            **task["worker_outcomes"],
                        }
                        self.write(task)
                        self.request_pending_review()
                        self.assert_refused(lambda: self.handover(target), "worked on this delivery")

                # Real CLI sequence: progress under lease -> ordinary in_progress reassign -> merged delivery.
                in_progress = {k: v for k, v in base_task.items()
                               if not k.startswith(("candidate_", "ci_", "merge", "reviewed", "quick", "full"))
                               and k != "worker_outcomes"}
                in_progress["candidate_lifecycle_version"] = 1
                in_progress.update(status="in_progress", owner="Claude")
                self.write(in_progress)
                with self.lease("Claude") as run:
                    prog = self.command("progress", [TASK, "Running the finance regression suites"], "Claude", **run)
                    self.assertTrue(prog.ok, prog.error)
                moved = self.command("reassign", [TASK, OLD, REVIEWER, "move"], "Supervisor")
                self.assertTrue(moved.ok, moved.error)
                self.assertIsNone(self.task().get("previous_owners"))
                self.assertIsNone(self.task().get("seat_fallbacks"))
                cli_outcomes = self.task()["worker_outcomes"]
                self.write({**base_task, "worker_outcomes": {**cli_outcomes, **base_task["worker_outcomes"]}})
                self.request_pending_review()
                self.assert_refused(lambda: self.handover("Claude"), "worked on this delivery")

                # Positive non-regression: reviewer-only receipts (including empty role) must NOT block handover.
                for role, cmd in (
                    ("reviewer", "approve"),
                    ("reviewer", "reopen"),
                    ("reviewer", "decline-acceptance-review"),
                    ("reviewer", "request-acceptance-review"),
                    ("", "approve"),
                    ("", "decline-acceptance-review"),
                    ("", "reopen"),
                    ("", "request-acceptance-review"),
                ):
                    with self.subTest(merge_mode=merge_mode, reviewer_only_role=role, command=cmd):
                        task = deepcopy(base_task)
                        task["worker_outcomes"] = {
                            "rev-0": {
                                "agent": "Claude", "role": role, "outcome": "progress", "command": cmd,
                                "candidate_sha": None, "candidate_generation": None, "summary": "review note",
                                "at": "2026-12-01T00:00:00Z", "lease_id": "lr0",
                            },
                            **task["worker_outcomes"],
                        }
                        self.write(task)
                        self.request_pending_review()
                        res = self.handover("Claude", message="Independent reviewer with prior review receipt")
                        self.assertTrue(res.ok, res.error)

    def test_two_round_handover_bars_every_prior_decider_from_owning(self):
        # F2: Codex approves -> handover Claude -> decline -> request #2 -> handover Gemini -> decline.
        req1, _ = self.request_pending_review(reason="round 1")
        self.assertTrue(self.handover("Claude", message="hop 1").ok)
        self.assertTrue(self.command("decline-acceptance-review", [TASK, req1["request_id"], "r1 ok"], "Claude",
                                     **self.review_snapshot_env()).ok)

        req2, _ = self.request_pending_review(reason="round 2", evidence_ref="docs/e2.md")
        self.assertTrue(self.handover("Gemini", message="hop 2").ok)
        self.assertTrue(self.command("decline-acceptance-review", [TASK, req2["request_id"], "r2 ok"], "Gemini",
                                     **self.review_snapshot_env()).ok)

        # Neither approver nor any round's decider (including alias) may take owner seat.
        for forbidden, expected in (
            ("Claude", "reviewed this candidate"),
            ("claude", "reviewed this candidate"),
            (REVIEWER, "reviewed this candidate"),
            ("Gemini", "Reviewer cannot equal owner"),
        ):
            with self.subTest(transfer_owner=forbidden):
                self.assert_refused(lambda: self.transfer(forbidden, "Gemini"), expected)

        # Independent owner transfer succeeds.
        self.assertTrue(self.transfer(NEW, "Gemini").ok)
        self.assertEqual(self.task()["owner"], NEW)

        # Same guard applies to assign while blocked with a different reviewer.
        self.assertTrue(self.as_worker(NEW, "blocker", [TASK, "Waiting", "Gemini"]).ok)
        for forbidden in ("Claude", "claude", REVIEWER, "Gemini"):
            with self.subTest(blocked_assign_owner=forbidden):
                self.assert_refused(
                    lambda: self.command("assign", [TASK, forbidden, "Codex2"]),
                    "reviewed this candidate",
                )

    def test_rejects_handover_when_downstream_tracks_development_receipt(self):
        # F3: non-done downstream tasks binding this delivery's development receipt must block handover.
        self.edit(
            task_class="implementation",
            required_acceptance=["operational_acceptance_sha", "report"],
            acceptance_evidence={"operational_acceptance_sha": self.merge},
            pr_url="https://github.com/a/b/pull/1",
            ci_run_url="https://github.com/a/b/actions/runs/1",
        )
        receipt = development_receipt(self.task())
        self.assertIsNotNone(receipt)
        upstream = self.task()
        down1 = {
            "id": "DOWN", "title": "d1", "phase": "x", "owner": NEW, "reviewer": "Claude",
            "status": "in_progress", "depends_on": [TASK],
            "dependency_tracks": {TASK: {"track": "development", "receipt": receipt}},
            "task_class": "implementation", "artifacts": [], "acceptance": [],
            "next": "n", "last_update": "2026-12-01T00:00:00Z", "candidate_lifecycle_version": 1,
        }
        down2 = {**down1, "id": "DOWN2", "title": "d2"}
        self.write(upstream, down1, down2)
        self.request_pending_review()
        self.assert_refused(lambda: self.handover("Claude"), "DOWN, DOWN2 develops against this delivery")

        # Single non-done downstream task.
        self.write(self.task(), down1, {**down2, "status": "done"})
        self.assert_refused(lambda: self.handover("Claude"), "DOWN develops against this delivery")

        # Once all downstream tasks are done, handover succeeds.
        self.write(self.task(), {**down1, "status": "done"}, {**down2, "status": "done"})
        res = self.handover("Claude", message="Quota exhausted")
        self.assertTrue(res.ok, res.error)

    def test_rejects_active_worker_pause_approval_and_before_save_race(self):
        self.request_pending_review()
        idle, queue = self.runtime.read_bytes(), self.approvals.read_bytes()

        for label, setup, err in (
            ("running worker", lambda: self.set_runtime(workers={"w": {"task_id": TASK, "status": "running"}}), "active worker lease"),
            ("starting worker", lambda: self.set_runtime(workers={"w": {"task_id": TASK, "status": "starting"}}), "not known to have stopped"),
            ("pruned unsettled worker", lambda: self.set_runtime(maintenance={
                "ended_runs": [], "pruned_worker_evidence": {"w": {"task_id": TASK, "status": "superseded", "given_up": True}},
            }), "Cannot transfer acceptance"),
            ("dispatch pause", lambda: self.set_runtime(dispatch_pauses=[{"task_id": TASK}]), "dispatch pause"),
            ("pending approval", lambda: self.approvals.write_text(json.dumps({"pending": [{"task_id": TASK}]})), "pending approval"),
            ("dropped approval run", lambda: self.approvals.write_text(json.dumps({"pending": [{"worker_run_id": "gone"}]})), "pending approval"),
        ):
            with self.subTest(label=label):
                self.runtime.write_bytes(idle)
                self.approvals.write_bytes(queue)
                setup()
                self.assert_refused(lambda: self.handover("Claude"), err)

        self.runtime.write_bytes(idle)
        self.approvals.write_bytes(queue)
        # Race right before save inside locks.
        def insert_approval():
            self.approvals.write_text(json.dumps({"pending": [{"task_id": TASK}]}))

        prepare = self.api.sync_canonical_document_metadata
        done = []

        def once(state):
            if any(row.get("reviewer") == "Claude" for row in state.get("tasks", [])) and not done:
                done.append(True)
                insert_approval()
            return prepare(state)

        with mock.patch.object(self.api, "sync_canonical_document_metadata", once):
            self.assert_refused(lambda: self.handover("Claude"), "pending approval")

    def test_handover_then_late_old_decision_refused_then_new_decline_allows_owner_transfer_and_completion(self):
        original_request, old_snap = self.request_pending_review()
        self.assertTrue(self.handover("Claude", message="Quota exhausted").ok)
        old_snap_env = {
            "ACCEPTANCE_REVIEW_SNAPSHOT_JSON": json.dumps(old_snap),
            "ACCEPTANCE_REVIEW_REQUEST_ID": original_request["request_id"],
        }
        new_snap_env = self.review_snapshot_env()

        # Still blocked from owner transfer and completing acceptance while pending.
        self.assert_refused(lambda: self.transfer(NEW, "Claude"), "review request is outstanding")
        self.assert_refused(
            lambda: self.command(
                "record-acceptance", [TASK, "done"], OLD,
                ACCEPTANCE_EVIDENCE_JSON=json.dumps({"operational_acceptance_sha": self.merge}),
            ),
            "must settle the pending acceptance review",
        )

        # Old reviewer late decisions are refused with both old and new snapshot.
        for actor in (REVIEWER, OLD, "Supervisor"):
            for snap in (old_snap_env, new_snap_env):
                self.assert_refused(
                    lambda: self.command("decline-acceptance-review", [TASK, original_request["request_id"], "late"], actor, **snap),
                    "Only the assigned reviewer",
                )
        self.assert_refused(lambda: self.command("reopen", [TASK, "late"], REVIEWER, **old_snap_env), "Only the owner")
        # New reviewer with stale old snapshot is refused.
        self.assert_refused(
            lambda: self.command("decline-acceptance-review", [TASK, original_request["request_id"], "stale snap"], "Claude", **old_snap_env),
            "must exactly match the current original-task snapshot",
        )

        # New reviewer declines using new snapshot.
        res = self.command("decline-acceptance-review", [TASK, original_request["request_id"], "No code fix needed"], "Claude", **new_snap_env)
        self.assertTrue(res.ok, res.error)
        self.assertEqual(self.task()["acceptance_review_request"]["state"], "declined")
        self.assertEqual(self.task()["acceptance_review_request"]["resolved_by"], "Claude")

        # Now owner transfer is allowed for independent owner, but NOT for approver or deciding reviewer.
        self.assertIsNone(acceptance_transfer_block(self.task(), self.api.canonical_agent_name))
        self.assert_refused(lambda: self.transfer(REVIEWER, "Claude"), "reviewed this candidate")
        self.assert_refused(lambda: self.transfer("Claude", "Claude"), "Reviewer cannot equal owner")
        self.assertTrue(self.transfer(NEW, "Claude").ok)
        self.assertEqual(self.task()["owner"], NEW)
        self.assertEqual(self.task()["acceptance_review_request"]["state"], "declined")
        # Even via assign while blocked with another reviewer, neither approver nor deciding reviewer can own.
        self.assertTrue(self.as_worker(NEW, "blocker", [TASK, "Waiting", "Claude"]).ok)
        for forbidden_owner in (REVIEWER, "Claude"):
            self.assert_refused(lambda: self.command("assign", [TASK, forbidden_owner, "Gemini"]), "reviewed this candidate")
        self.assertTrue(self.command("resume-blocked", [TASK, "acceptance", "Resume"], "Supervisor",
                                     TASK_RESUME_BASIS="merged_runtime_acceptance_ready",
                                     TASK_RESUME_ACCEPTANCE_IDENTITY_JSON=json.dumps(self.api.merged_acceptance_resume_identity(self.task())),
                                     TASK_RESUME_DEPENDS_ON_JSON="[]",
                                     TASK_RESUME_DEPENDENCY_DONE_STATUSES='["done"]',
                                     TASK_RESUME_BLOCKER_FINGERPRINT=self.api.open_blocker_fingerprint(self.state().get("blockers"), TASK)[0],
                                     TASK_RESUME_OPEN_BLOCKER_COUNT="1").ok)

        # Completing required acceptance moves task to done.
        rec = self.command(
            "record-acceptance", [TASK, "verified"], NEW,
            ACCEPTANCE_EVIDENCE_JSON=json.dumps({"operational_acceptance_sha": self.merge}),
        )
        self.assertTrue(rec.ok, rec.error)
        self.assertEqual(self.task()["status"], "done")

    def test_new_reviewer_can_reopen_after_handover(self):
        req, _ = self.request_pending_review()
        self.assertTrue(self.handover("Claude", message="Quota exhausted").ok)
        snap = self.review_snapshot_env()
        self.assert_refused(lambda: self.command("reopen", [TASK, "old reopen"], REVIEWER, **snap), "Only the owner")
        res = self.command("reopen", [TASK, "Needs code fix"], "Claude", **snap)
        self.assertTrue(res.ok, res.error)
        self.assertEqual(self.task()["status"], "in_progress")
        self.assertEqual(self.task()["acceptance_review_request"]["state"], "reopened")

    def test_multi_hop_handover_preserves_original_reviewer_and_supports_transfer(self):
        req, _ = self.request_pending_review(requester=REVIEWER)
        self.assertTrue(self.handover("Claude", message="hop 1").ok)
        self.assertTrue(self.handover("Gemini", message="hop 2").ok)
        after = self.task()
        self.assertEqual(after["acceptance_review_request"]["original_reviewer"], REVIEWER)
        self.assertEqual(after["acceptance_review_request"]["handed_over_to"], "Gemini")
        self.assertEqual(len(after["seat_fallbacks"]), 2)
        self.assertIsNotNone(pending_acceptance_review(after))

        # Tampered seat chain fails closed.
        broken = deepcopy(after)
        broken["seat_fallbacks"] = broken["seat_fallbacks"][1:]
        self.assertIsNone(pending_acceptance_review(broken))
        self.assertIsNotNone(acceptance_review_handover_block(broken, self.api.canonical_agent_name))

        snap = self.review_snapshot_env()
        self.assertTrue(self.command("decline-acceptance-review", [TASK, req["request_id"], "Ok"], "Gemini", **snap).ok)
        self.assert_refused(lambda: self.transfer(REVIEWER, "Gemini"), "reviewed this candidate")
        self.assert_refused(lambda: self.transfer("Gemini", "Gemini"), "Reviewer cannot equal owner")
        self.assertTrue(self.transfer(NEW, "Gemini").ok)
        # Verify deciding reviewer cannot become owner even after moving to another reviewer seat while blocked.
        self.assertTrue(self.as_worker(NEW, "blocker", [TASK, "Waiting", "Gemini"]).ok)
        for forbidden_owner in (REVIEWER, "Gemini"):
            self.assert_refused(lambda: self.command("assign", [TASK, forbidden_owner, "Codex2"]), "reviewed this candidate")

    def test_state_action_cross_matrix(self):
        # 1. acceptance + no request: reviewer handover denied, owner transfer allowed
        self.assert_refused(lambda: self.handover("Claude"), "Reviewer reassignment is not allowed")
        self.assert_refused(lambda: self.transfer(NEW, "Claude"), "is not allowed")
        self.assertTrue(self.transfer(NEW, REVIEWER).ok)

        # Reset to acceptance + pending request: reviewer handover allowed, owner transfer denied, both denied
        self.setUp()
        req, _ = self.request_pending_review()
        self.assert_refused(lambda: self.transfer(NEW, REVIEWER), "review request is outstanding")
        self.assert_refused(lambda: self.transfer(NEW, "Claude"), "is not allowed")
        self.assertTrue(self.handover("Claude").ok)

        # 2. acceptance + declined request: reviewer handover denied, owner transfer allowed
        snap = self.review_snapshot_env()
        self.assertTrue(self.command("decline-acceptance-review", [TASK, req["request_id"], "Ok"], "Claude", **snap).ok)
        self.assert_refused(lambda: self.handover("Gemini"), "Reviewer reassignment is not allowed")
        self.assertTrue(self.transfer(NEW, "Claude").ok)

        # 3. blocked + pending request: both denied
        self.setUp()
        self.request_pending_review()
        self.edit(status="blocked", waiting_for=REVIEWER)
        self.assert_refused(lambda: self.handover("Claude"), "Reviewer reassignment is not allowed")
        self.assert_refused(lambda: self.transfer(NEW, REVIEWER), "Owner reassignment is not allowed")

        # 4. failed_evidence (pending / declined / invalidated): real reassign command runs for both actions (T1).
        for req_state, plain_err in (
            ("pending", "Await the assigned evidence reviewer"),
            ("declined", "Reassign message requires the full current request_id and candidate_sha"),
            ("invalidated", "Invalidated evidence requires an explicit continuation snapshot"),
        ):
            with self.subTest(failed_evidence_state=req_state):
                self.setUp()
                fe_task, fe_snap = self._failed_evidence_task(req_state)
                self.write(fe_task)
                self.assertIsNotNone(acceptance_review_handover_block(self.task(), self.api.canonical_agent_name))

                # Plain binding: both reviewer change and owner change refused.
                self.assert_refused(lambda: self.handover("Gemini"), plain_err)
                self.assert_refused(lambda: self.transfer(NEW, REVIEWER), plain_err)

                # For declined / invalidated, also test with valid continuation snapshot env.
                if fe_snap:
                    self.assert_refused(
                        lambda: self.handover(
                            "Gemini",
                            TASK_HANDOFF_FROM=REVIEWER,
                            TASK_HANDOFF_TO=OLD,
                            ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(fe_snap),
                        ),
                        "original owner and reviewer",
                    )
                    self.assert_refused(
                        lambda: self.transfer(
                            NEW,
                            REVIEWER,
                            TASK_HANDOFF_FROM=REVIEWER,
                            TASK_HANDOFF_TO=NEW,
                            ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(fe_snap),
                        ),
                        "original owner and reviewer",
                    )

    def test_handover_rolls_back_on_log_failure(self):
        self.request_pending_review()
        before_board, before_log = self.path.read_bytes(), self.log_bytes()
        with mock.patch.object(self.api, "append_log", side_effect=OSError(28, "No space left on device")):
            result = self.handover("Claude", message="Quota exhausted")
        self.assertFalse(result.ok)
        self.assertEqual(self.path.read_bytes(), before_board)
        self.assertEqual(self.log_bytes(), before_log)

    def test_interrupted_handover_log_is_settled_by_next_command(self):
        original_request, _ = self.request_pending_review()
        result = self.handover("Claude", message="Quota exhausted")
        self.assertTrue(result.ok, result.error)
        after = self.task()
        handover_id = after["acceptance_review_request"]["handover_id"]
        entries = [json.loads(line) for line in self.log.read_text().splitlines()]
        handover_entry = next(e for e in entries if e.get("review_handover_id") == handover_id)
        # Simulate crash after board save but before log append: drop the log entry and leave sidecar.
        self.log.write_text("".join(json.dumps(e) + "\n" for e in entries if e.get("review_handover_id") != handover_id))
        pending_sidecar = self.path.with_name(f".{self.path.name}.owner-transfer")
        pending_sidecar.write_text(json.dumps([handover_entry, {"older_segments": []}]))
        self.assertTrue(self.command("sync", []).ok)
        self.assertFalse(pending_sidecar.exists())
        recovered = [json.loads(line) for line in self.log.read_text().splitlines()]
        matches = [e for e in recovered if e.get("review_handover_id") == handover_id]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["request_id"], original_request["request_id"])
        # Subsequent sync must not duplicate the entry.
        self.assertTrue(self.command("sync", []).ok)
        recovered_again = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual(len([e for e in recovered_again if e.get("review_handover_id") == handover_id]), 1)


class ManagementHandoverProbeTests(AcceptanceCollectionBoard):
    """Run the board contract everywhere and compare the installed entry point when supplied."""

    def check_installed_refusal(self, reviewer: str, message: str, error: str):
        native = os.environ.get("DEVELOPMENT_SUPERVISOR_DIR")
        if not native:
            return
        before_board, before_log = self.path.read_bytes(), self.log_bytes()
        cfg = {"store": "board", "actor": "Supervisor", "root": str(self.root), "script": str(TASK_BOARD_SCRIPT),
               "runtime": str(self.runtime), "state": str(self.root.parent)}
        plan = {"id": TASK, "native": ["reassign", OLD, reviewer, message], "reason": "review"}
        env = {
            "AI_NAME": "Supervisor", "AI_STATUS_ROOT": str(self.root), "ORCH_STATUS_ROOT": str(self.root),
            "ORCH_STATE_FILE": str(self.runtime), "ORCH_APPROVAL_QUEUE_FILE": str(self.approvals),
        }
        self.addCleanup(os.chdir, os.getcwd())
        with mock.patch.object(sys, "path", [native, *sys.path]), mock.patch.dict(os.environ, env):
            sys.modules.pop("ai_status", None)
            try:
                with self.assertRaisesRegex(ValueError, f"^{re.escape(error)}$"):
                    importlib.import_module("native").execute(cfg, self.state(), plan)
            finally:
                sys.modules.pop("ai_status", None)
        self.assertEqual(self.path.read_bytes(), before_board)
        self.assertEqual(self.log_bytes(), before_log)

    def test_pending_handover_through_management_and_board(self):
        snap = self.api.review_request_snapshot(self.task(), None)
        self.assertTrue(self.command("request-acceptance-review", [TASK, "check", "docs/x.md"], OLD,
                                     ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snap)).ok)
        request_id = self.task()["acceptance_review_request"]["request_id"]
        self.check_installed_refusal("Claude", "Quota exhausted", "acceptance is not transferable")
        result = self.transfer(OLD, "Claude", "Quota exhausted")
        self.assertTrue(result.ok, result.error)
        request = pending_acceptance_review(self.task())
        self.assertIsNotNone(request)
        self.assertEqual((request["request_id"], request["reviewer"]), (request_id, "Claude"))

    def test_same_seat_failed_evidence_continuation_through_management_and_board(self):
        # This path needs an attributable, unmerged candidate for the source independence check.
        branch = "antigravity2/failed-collection"
        self.git("switch", "-q", "-c", branch)
        self.git("commit", "-q", "--allow-empty", "-m", "Collect evidence", "-m", f"LLM-Agent: {OLD}")
        self.candidate = self.git("rev-parse", "HEAD")
        self.git("push", "-q", "origin", branch)
        fe_task, fe_snap = AcceptanceReviewerHandoverTests._failed_evidence_task(self, "declined", branch)
        self.write(fe_task)
        self.assertIsNotNone(failed_evidence_continuation_snapshot(self.task()))
        req_id = fe_snap["request_id"]
        cand_sha = fe_snap["candidate_sha"]
        msg = f"Continue {req_id} on {cand_sha}"
        self.assertLessEqual(len(msg), 280)
        self.check_installed_refusal(REVIEWER, msg, "unchanged assignment")
        # A release checkout has no live roster. Only supply the fixture identities,
        # leaving the Git attribution and reviewer independence checks in place.
        agents = {name.lower(): {"display_name": name} for name in (OLD, REVIEWER)}
        with mock.patch("control_plane.infra.review_source.load_config", return_value={"agents": agents}):
            result = self.transfer(OLD, REVIEWER, msg)
        self.assertTrue(result.ok, result.error)
        continuation = current_engineering_continuation(self.task())
        self.assertIsNotNone(continuation)
        self.assertEqual((continuation["request_id"], continuation["candidate_sha"]), (req_id, cand_sha))
        self.assertEqual(self.task()["acceptance_review_request"], fe_task["acceptance_review_request"])
