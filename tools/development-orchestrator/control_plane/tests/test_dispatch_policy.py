from __future__ import annotations

import json
import unittest
from unittest import mock

from control_plane.domain import dispatch_policy
from control_plane.domain.dispatch_policy import (
    DispatchReason,
    ReadyDispatchPolicy,
    resolve_dispatch_target,
)
from control_plane.tests.test_task_board_commands import FailedEvidenceBoard


class FailedEvidencePolicyTests(FailedEvidenceBoard, unittest.TestCase):
    def test_request_drift_holds_both_roles_and_keeps_merged_acceptance_separate(self):
        self.request()
        task = self.task()
        self.assertIsNone(dispatch_policy.acceptance_review_snapshot(task))
        self.assertIsNone(dispatch_policy.development_receipt(task))
        request = task["acceptance_review_request"]
        for change in [
            *({k: "drifted"} for k in ("candidate_generation", "candidate_sha", "candidate_branch",
                                        "reviewer", "owner", "ci_status", "ci_sha", "ci_run_url", "pr_url")),
            *({k: True} for k in ("manual_hold", "operator_hold", "human_hold", "operator_pause",
                                  "approval_binding", "pending_review_decision", "review_decision_intent",
                                  "dispatch_hold_reason", "non_dispatchable", "external_gate")),
            {"candidate_review_handoff": None}, {"waiting_for": "Supervisor"}, {"depends_on": ["DEP"]},
            {"acceptance_review_request": {**request, "request_id": ""}},
            {"acceptance_review_request": {**request, "product_sha": self.sha}},
            {"acceptance_review_request": {**request, "state": "declined"}},
        ]:
            with self.subTest(change=change):
                stale = {**task, **change}
                self.assertIsNone(resolve_dispatch_target(
                    stale, {"TOOL": stale, "DEP": {"id": "DEP", "status": "blocked"}}, ReadyDispatchPolicy()))

    def test_only_the_explicit_request_owns_an_event_across_progress_updates(self):
        task = self.task()
        task["next"] = "failed_evidence review requested"
        self.assertEqual(resolve_dispatch_target(task, {}, ReadyDispatchPolicy()).reason, DispatchReason.OWNED_IN_PROGRESS)
        self.request()
        task = self.task()
        decision = self.decision()
        first = dispatch_policy.build_dispatch_event(task, decision, {})
        self.assertEqual(decision.reason, DispatchReason.REVIEW_READY)
        task.update(last_update="tomorrow", next="updated notes")
        self.assertEqual(dispatch_policy.build_dispatch_event(task, decision, {})["key"], first["key"])
        task["acceptance_review_request"]["request_id"] = "another"
        self.assertNotEqual(dispatch_policy.build_dispatch_event(task, decision, {})["key"], first["key"])

    def test_only_the_original_owner_gets_one_stable_continuation_event(self):
        self.request(actor="Supervisor")
        request_id = self.task()["acceptance_review_request"]["request_id"]
        self.call("decline-acceptance-review", request_id, "Keep the receipt", actor="Codex2",
                  ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot))
        declined = self.task()
        self.assertIsNone(self.decision())
        self.call("reassign", "Codex", "Codex2", f"Continue {request_id} {self.sha}",
                  actor="Supervisor", TASK_EXPECTED_OWNER="Codex", TASK_EXPECTED_REVIEWER="Codex2")
        task = self.task()
        decision = self.decision()
        self.assertEqual(decision.target_agent, "Codex")
        self.assertEqual(decision.reason, DispatchReason.OWNED_IN_PROGRESS)
        self.assertIsNone(dispatch_policy.pending_acceptance_review(task))
        first = dispatch_policy.build_dispatch_event(task, decision, {})
        self.assertEqual(first["task"]["engineering_continuation"], task["engineering_continuation"])
        self.assertEqual(first["task"]["acceptance_review_request"], declined["acceptance_review_request"])
        self.assertNotEqual(dispatch_policy.material_task_fingerprint(task, {}),
                            dispatch_policy.material_task_fingerprint(declined, {}))
        updated = {**task, "last_update": "later", "next": "Another note"}
        self.assertEqual(first["key"], dispatch_policy.build_dispatch_event(updated, decision, {})["key"])
        self.assertEqual(dispatch_policy.material_task_fingerprint(task, {}),
                         dispatch_policy.material_task_fingerprint(updated, {}))

        for change in (
            *({key: True} for key in dispatch_policy.FAILED_EVIDENCE_HOLD_FIELDS),
            {"owner": "Claude"}, {"reviewer": "Claude"}, {"previous_owners": ["Codex2"]},
            {"status": "review"}, {"status": "blocked"}, {"status": "todo"},
            {"acceptance_review_request": {**task["acceptance_review_request"], "state": "pending"}},
            {"engineering_continuation": {}}, {"depends_on": ["DEP"]},
        ):
            with self.subTest(change=change):
                self.assertIsNone(resolve_dispatch_target(
                    {**task, **change}, {"DEP": {"id": "DEP", "status": "blocked"}}, ReadyDispatchPolicy()))
        self.assertIsNone(resolve_dispatch_target(task, {}, ReadyDispatchPolicy(in_progress_statuses=frozenset())))

    def test_declined_failed_evidence_snapshot_binds_full_ruling_and_fails_closed(self):
        self.request()
        task = self.task()
        request = task["acceptance_review_request"]
        request.update(
            state="declined",
            resolved_by="Codex2",
            resolved_at="2099-01-01T00:00:00Z",
            resolution="Product defect confirmed; keep evidence.",
        )
        expected = {
            **{
                k: request[k]
                for k in (
                    "owner", "reviewer", "candidate_sha", "candidate_branch", "candidate_generation",
                    "task_id", "kind", "product_sha", "ci_status", "ci_sha", "ci_run_url",
                    "pr_url", "development_for", "request_id", "state", "resolved_by", "resolved_at",
                )
            }
        }
        self.assertEqual(dispatch_policy.declined_failed_evidence_snapshot(task), expected)

        blocked_task = {**task, "status": "blocked", "waiting_for": "Codex2"}
        self.assertIsNone(dispatch_policy.declined_failed_evidence_snapshot(blocked_task))
        self.assertEqual(
            dispatch_policy.declined_failed_evidence_snapshot(blocked_task, allowed_statuses=("blocked",)),
            expected,
        )
        for bad_blocked in (
            {"status": "in_progress", "waiting_for": None},
            {"waiting_for": None},
            {"waiting_for": "Claude"},
            {"acceptance_review_request": {**request, "state": "invalidated"}},
            *({k: True} for k in dispatch_policy.FAILED_EVIDENCE_HOLD_FIELDS),
        ):
            with self.subTest(bad_blocked=bad_blocked):
                self.assertIsNone(
                    dispatch_policy.declined_failed_evidence_snapshot(
                        {**blocked_task, **bad_blocked}, allowed_statuses=("blocked",),
                    )
                )

        invalidated_task = {**task, "acceptance_review_request": {**request, "state": "invalidated"}}
        self.assertIsNone(resolve_dispatch_target(invalidated_task, {"TOOL": invalidated_task}, ReadyDispatchPolicy()))

        for task_change in (
            {"status": "blocked"},
            {"status": "review"},
            {"status": "todo"},
            {"ci_status": "success"},
            {"reviewed_sha": self.sha},
            {"waiting_for": "Codex2"},
            {"candidate_review_handoff": None},
            *({k: True} for k in dispatch_policy.FAILED_EVIDENCE_HOLD_FIELDS),
        ):
            with self.subTest(task_change=task_change):
                self.assertIsNone(dispatch_policy.declined_failed_evidence_snapshot({**task, **task_change}))

        for req_change in (
            {"state": "pending"},
            {"state": "reopened"},
            {"request_id": ""},
            {"request_id": " pad "},
            {"requested_at": "invalid"},
            {"requested_at": "2026-12-26T10:00:00"},
            {"resolved_at": "invalid"},
            {"resolved_at": "2020-01-01T00:00:00Z"},
            {"resolved_at": "2026-12-26T10:00:00"},
            {"resolved_by": "Codex"},
            {"resolved_by": "Supervisor"},
            {"resolved_by": " Codex2"},
            {"requested_by": "Gemini"},
            {"reason": "   "},
            {"evidence_ref": ""},
            {"resolution": ""},
            {"candidate_generation": "drifted"},
            {"candidate_sha": self.product},
            {"product_sha": self.sha},
        ):
            with self.subTest(req_change=req_change):
                drifted = {**task, "acceptance_review_request": {**request, **req_change}}
                self.assertIsNone(dispatch_policy.declined_failed_evidence_snapshot(drifted))

    def test_manual_holds_block_dispatch_without_blocking_external_gate_prep(self):
        task = self.task()
        for key in dispatch_policy.TASK_DISPATCH_HOLD_FIELDS:
            with self.subTest(key=key):
                held = {**task, key: True}
                self.assertIsNone(resolve_dispatch_target(held, {"TOOL": held}, ReadyDispatchPolicy()))
        prep = {**task, "external_gate": True}
        decision = resolve_dispatch_target(prep, {"TOOL": prep}, ReadyDispatchPolicy())
        self.assertIsNotNone(decision)
        self.assertEqual(decision.reason, DispatchReason.OWNED_IN_PROGRESS)

    def test_generation_rotation_and_history_update_signature_and_fingerprint(self):
        task = self.task()
        task["candidate_generation"] = "gen-1"
        task_map = {"TOOL": task}
        sig1 = dispatch_policy.ready_dispatch_signature(task, DispatchReason.OWNED_IN_PROGRESS, task_map)
        fp1 = dispatch_policy.material_task_fingerprint(task, task_map)
        rotated = {**task, "candidate_generation": "gen-2"}
        self.assertNotEqual(
            dispatch_policy.ready_dispatch_signature(rotated, DispatchReason.OWNED_IN_PROGRESS, {"TOOL": rotated}),
            sig1,
        )
        self.assertNotEqual(
            dispatch_policy.material_task_fingerprint(rotated, {"TOOL": rotated}),
            fp1,
        )
        with_history = {**task, "acceptance_review_history": [{"request_id": "r1"}]}
        self.assertNotEqual(
            dispatch_policy.material_task_fingerprint(with_history, {"TOOL": with_history}),
            fp1,
        )
        with_hold = {**task, "manual_hold": True}
        self.assertNotEqual(
            dispatch_policy.material_task_fingerprint(with_hold, {"TOOL": with_hold}),
            fp1,
        )

    def test_invalidated_failed_evidence_snapshot_binds_observation_and_fails_closed(self) -> None:
        self.request()
        base_task = self.task()
        base_req = {
            **base_task["acceptance_review_request"],
            "state": "invalidated",
            "previous_state": "declined",
            "resolved_by": "Codex2",
            "resolved_at": "2026-12-26T12:00:00Z",
            "resolution": "Product defect confirmed; keep evidence.",
            "requested_at": "2026-12-26T11:00:00Z",
            "invalidated_at": "2026-12-26T13:00:00Z",
            "invalidated_by": "Supervisor",
            "invalidated_reason": "ci_observation_changed",
            "observation_seq": 1,
        }

        # 1. closed and merge_conflict with cleared handoff
        for ci_status in ("closed", "merge_conflict"):
            with self.subTest(ci_status=ci_status):
                req = {
                    **base_req,
                    "observed_ci_status": ci_status,
                    "observed_ci_sha": self.sha,
                    "observed_ci_run_url": base_task["ci_run_url"],
                    "observed_pr_url": base_task["pr_url"],
                    "observed_handoff_current": False,
                }
                task = {
                    **base_task,
                    "ci_status": ci_status,
                    "candidate_review_handoff": None,
                    "acceptance_review_request": req,
                }
                snap = dispatch_policy.invalidated_failed_evidence_snapshot(task)
                self.assertIsNotNone(snap)
                self.assertEqual(dispatch_policy.failed_evidence_continuation_snapshot(task), snap)
                self.assertIsNone(dispatch_policy.declined_failed_evidence_snapshot(task))
                self.assertIsNone(resolve_dispatch_target(task, {"TOOL": task}, ReadyDispatchPolicy()))
                self.assertEqual(snap["observed_ci_status"], ci_status)
                self.assertIs(snap["observed_handoff_current"], False)
                # Reject if handoff is still live for closed/merge_conflict
                bad = {**task, "candidate_review_handoff": base_task["candidate_review_handoff"]}
                self.assertIsNone(dispatch_policy.invalidated_failed_evidence_snapshot(bad))

        # 2. changed / round-tripped ci_run_url with observation_seq=2, in_progress and blocked
        url_req = {
            **base_req,
            "observation_seq": 2,
            "observed_ci_status": "failure",
            "observed_ci_sha": self.sha,
            "observed_ci_run_url": base_task["ci_run_url"],
            "observed_pr_url": base_task["pr_url"],
            "observed_handoff_current": True,
        }
        url_task = {**base_task, "acceptance_review_request": url_req}
        url_snap = dispatch_policy.failed_evidence_continuation_snapshot(url_task)
        self.assertIsNotNone(url_snap)
        self.assertEqual(url_snap["observation_seq"], 2)
        self.assertIs(url_snap["observed_handoff_current"], True)
        self.assertIsNone(resolve_dispatch_target(url_task, {"TOOL": url_task}, ReadyDispatchPolicy()))
        blocked_url_task = {**url_task, "status": "blocked", "waiting_for": "Codex2"}
        self.assertIsNone(dispatch_policy.invalidated_failed_evidence_snapshot(blocked_url_task))
        self.assertEqual(
            dispatch_policy.failed_evidence_continuation_snapshot(blocked_url_task, allowed_statuses=("blocked",)),
            url_snap,
        )

        # 3. candidate_head_changed from declined and pending, in_progress and blocked
        for prev_state in ("declined", "pending"):
            with self.subTest(head_changed_from=prev_state):
                head_req = {
                    **base_req,
                    "previous_state": prev_state,
                    "invalidated_reason": "candidate_head_changed",
                    "observed_head_sha": self.product,
                }
                if prev_state == "pending":
                    for k in ("resolved_by", "resolved_at", "resolution"):
                        head_req.pop(k, None)
                head_task = {
                    **base_task,
                    "candidate_sha": None,
                    "candidate_branch": None,
                    "candidate_review_handoff": None,
                    "ci_status": None,
                    "ci_sha": None,
                    "ci_run_url": None,
                    "pr_url": None,
                    "acceptance_review_request": head_req,
                }
                head_snap = dispatch_policy.failed_evidence_continuation_snapshot(head_task)
                self.assertIsNotNone(head_snap)
                self.assertEqual(head_snap["previous_state"], prev_state)
                self.assertEqual(head_snap["observed_head_sha"], self.product)
                self.assertIsNone(resolve_dispatch_target(head_task, {"TOOL": head_task}, ReadyDispatchPolicy()))
                if prev_state == "pending":
                    self.assertNotIn("resolved_by", head_snap)
                else:
                    self.assertEqual(head_snap["resolved_by"], "Codex2")
                # Non-None live candidate field rejected
                self.assertIsNone(dispatch_policy.invalidated_failed_evidence_snapshot({**head_task, "candidate_sha": self.sha}))
                blocked_head = {**head_task, "status": "blocked", "waiting_for": "Codex2"}
                self.assertEqual(
                    dispatch_policy.invalidated_failed_evidence_snapshot(blocked_head, allowed_statuses=("blocked",)),
                    head_snap,
                )

        # 4. Fail-closed checks
        for req_change in (
            {"previous_state": "invalid"},
            {"invalidated_reason": "other"},
            {"observation_seq": None},
            {"observation_seq": 0},
            {"observation_seq": -1},
            {"observation_seq": True},
            {"observation_seq": "1"},
            {"observed_ci_status": "closed"},
            {"observed_ci_sha": self.product},
            {"observed_ci_run_url": base_task["ci_run_url"] + "9"},
            {"observed_pr_url": "https://github.com/example/project/pull/999"},
            {"observed_handoff_current": False},
            {"invalidated_by": "Codex2"},
            {"invalidated_at": "2026-12-26T11:30:00Z"},
            {"invalidated_at": "2026-12-26T13:00:00"},
            {"resolved_at": "2026-12-26T14:00:00Z"},
            {"resolved_by": "Codex"},
            {"resolution": "   "},
            {"requested_at": "2026-12-26T11:00:00"},
            {"state": "declined"},
        ):
            with self.subTest(bad_req=req_change):
                drifted = {**url_task, "acceptance_review_request": {**url_req, **req_change}}
                self.assertIsNone(dispatch_policy.invalidated_failed_evidence_snapshot(drifted))

        for task_change in (
            {"ci_status": "success"},
            {"previous_owners": ["Codex2"]},
            {"previous_owners": "bad"},
            *({k: True} for k in dispatch_policy.FAILED_EVIDENCE_HOLD_FIELDS),
        ):
            with self.subTest(bad_task=task_change):
                self.assertIsNone(dispatch_policy.invalidated_failed_evidence_snapshot({**url_task, **task_change}))

    def test_unsettled_failed_evidence_history_entry_and_dispatch_guard(self) -> None:
        self.request()
        base = self.task()
        gen = base["candidate_generation"]
        declined = {
            **base["acceptance_review_request"],
            "state": "declined",
            "resolved_by": "Codex2",
            "resolved_at": "2026-12-26T12:00:00Z",
            "resolution": "Findings.",
        }
        pending = {**base["acceptance_review_request"], "state": "pending"}
        for entry in (declined, pending):
            with self.subTest(entry_state=entry["state"]):
                task = {
                    k: v for k, v in base.items() if k != "acceptance_review_request"
                }
                task["acceptance_review_history"] = [entry]
                self.assertEqual(dispatch_policy.unsettled_failed_evidence_history_entry(task), entry)
                # Defense-in-depth blocks owner dispatch across in_progress/todo/backlog
                for status in ("in_progress", "todo", "backlog"):
                    self.assertIsNone(
                        resolve_dispatch_target({**task, "status": status}, {"TOOL": task}, ReadyDispatchPolicy())
                    )
                # Restored review still dispatches the independent reviewer
                review_decision = resolve_dispatch_target(
                    {**task, "status": "review"}, {"TOOL": task}, ReadyDispatchPolicy()
                )
                self.assertIsNotNone(review_decision)
                self.assertEqual(review_decision.target_agent, "Codex2")
                self.assertEqual(review_decision.reason, DispatchReason.REVIEW_READY)

                # Settled entry or rotated generation unlocks dispatch
                settled = {**task, "acceptance_review_history": [{**entry, "settled_at": "2026-12-26T13:00:00Z"}]}
                self.assertIsNone(dispatch_policy.unsettled_failed_evidence_history_entry(settled))
                self.assertEqual(
                    resolve_dispatch_target(settled, {"TOOL": settled}, ReadyDispatchPolicy()).target_agent, "Codex"
                )
                rotated = {**task, "candidate_generation": gen + "-next"}
                self.assertIsNone(dispatch_policy.unsettled_failed_evidence_history_entry(rotated))
                self.assertEqual(
                    resolve_dispatch_target(rotated, {"TOOL": rotated}, ReadyDispatchPolicy()).target_agent, "Codex"
                )

        # Latest entry on the same generation being settled prevents scanning back to an earlier unsettled one
        mixed = {
            k: v for k, v in base.items() if k != "acceptance_review_request"
        }
        mixed["acceptance_review_history"] = [
            {**declined, "request_id": "older"},
            {**declined, "request_id": "newer", "settled_at": "2026-12-26T14:00:00Z"},
        ]
        self.assertIsNone(dispatch_policy.unsettled_failed_evidence_history_entry(mixed))
        self.assertEqual(
            resolve_dispatch_target(mixed, {"TOOL": mixed}, ReadyDispatchPolicy()).target_agent, "Codex"
        )

        # Malformed history fails closed
        malformed = {
            **{k: v for k, v in base.items() if k != "acceptance_review_request"},
            "acceptance_review_history": "bad",
        }
        self.assertIsNone(resolve_dispatch_target(malformed, {"TOOL": malformed}, ReadyDispatchPolicy()))

    def test_invalidated_system_block_provenance_validation_and_fail_closed(self) -> None:
        self.request()
        base_task = self.task()
        base_req = {
            **base_task["acceptance_review_request"],
            "state": "invalidated",
            "previous_state": "declined",
            "resolved_by": "Codex2",
            "resolved_at": "2026-12-26T12:00:00Z",
            "resolution": "Product defect confirmed.",
            "requested_at": "2026-12-26T11:00:00Z",
            "invalidated_at": "2026-12-26T13:00:00Z",
            "invalidated_by": "Supervisor",
            "invalidated_reason": "ci_observation_changed",
            "observation_seq": 2,
            "observed_ci_status": "running",
            "observed_ci_sha": self.sha,
            "observed_ci_run_url": base_task["ci_run_url"],
            "observed_pr_url": base_task["pr_url"],
            "observed_handoff_current": True,
        }
        valid_receipt = {
            "command": "system-block",
            "outcome": "blocked",
            "role": "reviewer",
            "agent": "Codex2",
            "candidate_sha": self.sha,
            "candidate_generation": base_task["candidate_generation"],
        }

        for source in ("worker_result_recovery", "reviewer_worker"):
            with self.subTest(source=source):
                req = {**base_req, "system_block_source": source, "system_block_run_id": "r2"}
                task = {
                    **base_task,
                    "status": "blocked",
                    "waiting_for": "Codex2",
                    "ci_status": "running",
                    "acceptance_review_request": req,
                    "worker_outcomes": {"r2": dict(valid_receipt)},
                }
                snap = dispatch_policy.invalidated_failed_evidence_snapshot(task, allowed_statuses=("blocked",))
                self.assertIsNotNone(snap)
                self.assertEqual(snap["system_block_source"], source)
                self.assertEqual(snap["system_block_run_id"], "r2")
                self.assertEqual(
                    dispatch_policy.failed_evidence_continuation_snapshot(task, allowed_statuses=("blocked",)),
                    snap,
                )
                self.assertIsNone(dispatch_policy.invalidated_failed_evidence_snapshot(task))

        # candidate_head_changed with system-block provenance remains verifiable
        head_req = {
            **base_req,
            "invalidated_reason": "candidate_head_changed",
            "observed_head_sha": self.product,
            "system_block_source": "worker_result_recovery",
            "system_block_run_id": "r2",
        }
        for key in (
            "observed_ci_status", "observed_ci_sha", "observed_ci_run_url",
            "observed_pr_url", "observed_handoff_current",
        ):
            head_req.pop(key, None)
        head_task = {
            **base_task,
            "status": "blocked",
            "waiting_for": "Codex2",
            "candidate_sha": None,
            "candidate_branch": None,
            "candidate_review_handoff": None,
            "ci_status": None,
            "ci_sha": None,
            "ci_run_url": None,
            "pr_url": None,
            "acceptance_review_request": head_req,
            "worker_outcomes": {"r2": dict(valid_receipt)},
        }
        head_snap = dispatch_policy.invalidated_failed_evidence_snapshot(head_task, allowed_statuses=("blocked",))
        self.assertIsNotNone(head_snap)
        self.assertEqual(head_snap["system_block_source"], "worker_result_recovery")
        self.assertEqual(head_snap["system_block_run_id"], "r2")

        # Negative fail-closed checks
        valid_req = {
            **base_req,
            "system_block_source": "worker_result_recovery",
            "system_block_run_id": "r2",
        }
        valid_task = {
            **base_task,
            "status": "blocked",
            "waiting_for": "Codex2",
            "ci_status": "running",
            "acceptance_review_request": valid_req,
            "worker_outcomes": {"r2": dict(valid_receipt)},
        }
        for bad_task in (
            {"waiting_for": None},
            {"waiting_for": "Claude"},
            {"status": "in_progress", "waiting_for": None},
            {"worker_outcomes": {}},
            {"worker_outcomes": None},
            {"acceptance_review_request": {**valid_req, "system_block_source": "unknown"}},
            {"acceptance_review_request": {k: v for k, v in valid_req.items() if k != "system_block_source"}},
            {"acceptance_review_request": {k: v for k, v in valid_req.items() if k != "system_block_run_id"}},
            {"acceptance_review_request": {**valid_req, "system_block_run_id": " r2 "}},
            *({"worker_outcomes": {"r2": {**valid_receipt, k: v}}} for k, v in (
                ("command", "blocker"),
                ("outcome", "progress"),
                ("role", "owner"),
                ("agent", "Codex"),
                ("candidate_sha", self.product),
                ("candidate_generation", "stale-gen"),
            )),
            *({k: True} for k in dispatch_policy.FAILED_EVIDENCE_HOLD_FIELDS),
        ):
            with self.subTest(bad_task=bad_task):
                self.assertIsNone(
                    dispatch_policy.invalidated_failed_evidence_snapshot(
                        {**valid_task, **bad_task}, allowed_statuses=("blocked",),
                    )
                )


class CandidateDispatchPolicyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = ReadyDispatchPolicy()

    def task(self, status: str, **extra: object) -> dict[str, object]:
        return {
            "id": "TASK-001",
            "owner": "Codex",
            "reviewer": "Claude",
            "status": status,
            "depends_on": [],
            **extra,
        }

    def test_owner_receives_working_and_ready_tasks(self) -> None:
        for status, reason in (("todo", DispatchReason.OWNED_READY), ("backlog", DispatchReason.OWNED_READY), ("in_progress", DispatchReason.OWNED_IN_PROGRESS)):
            with self.subTest(status=status):
                task = self.task(status)
                decision = resolve_dispatch_target(task, {task["id"]: task}, self.policy)
                self.assertIsNotNone(decision)
                assert decision is not None
                self.assertEqual(decision.target_agent, "Codex")
                self.assertEqual(decision.reason, reason)

    def test_reviewer_receives_only_locked_review(self) -> None:
        task = self.task("review", candidate_sha="abc123")
        decision = resolve_dispatch_target(task, {task["id"]: task}, self.policy)
        self.assertIsNotNone(decision)
        assert decision is not None
        self.assertEqual(decision.target_agent, "Claude")
        self.assertEqual(decision.reason, DispatchReason.REVIEW_READY)

    def test_acceptance_dispatches_to_owner_without_reopening_candidate_work(self) -> None:
        task = self.task("acceptance", merge_sha="abc123")
        decision = resolve_dispatch_target(task, {task["id"]: task}, self.policy)
        self.assertIsNotNone(decision)
        assert decision is not None
        self.assertEqual(decision.target_agent, "Codex")
        self.assertEqual(decision.reason, DispatchReason.ACCEPTANCE_READY)

    def test_requested_original_acceptance_routes_current_reviewer(self) -> None:
        from control_plane.tests.acceptance_review_routing.fixtures import requested_task

        task = requested_task()
        decision = resolve_dispatch_target(task, {task["id"]: task}, self.policy)
        self.assertIsNotNone(decision)
        self.assertEqual(decision.task_id, task["id"])
        self.assertEqual(decision.target_agent, "Codex")
        self.assertEqual(decision.reason, DispatchReason.REVIEW_READY)

    def test_stale_or_malformed_acceptance_requests_fail_closed(self) -> None:
        from control_plane.tests.acceptance_review_routing.fixtures import requested_task

        changes = [{key: "drifted"} for key in (
            "candidate_sha", "candidate_generation", "reviewed_sha", "merge_sha", "reviewer", "task_id"
        )] + [{key: ""} for key in ("request_id", "requested_at", "reason", "evidence_ref")] + [
            {"requested_by": "Gemini"}, {"requested_by": []}, {"requested_at": "invalid"},
            {"requested_at": "2026-10-13T01:28:18"}
        ]
        for change in changes:
            with self.subTest(change=change):
                task = requested_task()
                task["acceptance_review_request"].update(change)
                self.assertIsNone(resolve_dispatch_target(task, {task["id"]: task}, self.policy))
        for malformed in ("pending", [], {}, {"state": "bogus"}, {"state": []}):
            task = requested_task()
            task["acceptance_review_request"] = malformed
            self.assertIsNone(resolve_dispatch_target(task, {task["id"]: task}, self.policy))

    def test_requested_acceptance_preserves_dependency_external_and_ci_floors(self) -> None:
        from control_plane.tests.acceptance_review_routing.fixtures import requested_task

        for changes in ({"depends_on": ["DEP"]}, {"external_gate": True}, {"ci_status": "failure"},
                        {"ci_sha": "a" * 40}, {"mutates_canonical": False}):
            task = {**requested_task(), **changes}
            self.assertIsNone(resolve_dispatch_target(task, {task["id"]: task, "DEP": {"id": "DEP", "status": "blocked"}}, self.policy))

    def test_request_and_resolution_change_signatures_without_progress_noise(self) -> None:
        from control_plane.tests.acceptance_review_routing.fixtures import acceptance_task, requested_task
        from control_plane.domain.dispatch_policy import material_task_fingerprint, ready_dispatch_signature

        task = acceptance_task()
        task_map = {task["id"]: task}
        original_fingerprint = material_task_fingerprint(task, task_map)
        original_signature = ready_dispatch_signature(task, DispatchReason.ACCEPTANCE_READY, task_map)
        task["acceptance_review_request"] = requested_task()["acceptance_review_request"]
        requested_fingerprint = material_task_fingerprint(task, task_map)
        self.assertNotEqual(requested_fingerprint, original_fingerprint)
        self.assertNotEqual(ready_dispatch_signature(task, DispatchReason.ACCEPTANCE_READY, task_map), original_signature)
        task["next"] = "Progress only"
        task["last_update"] = "Later timestamp"
        self.assertEqual(material_task_fingerprint(task, task_map), requested_fingerprint)
        task["acceptance_review_request"]["state"] = "declined"
        self.assertNotEqual(material_task_fingerprint(task, task_map), requested_fingerprint)

    def test_external_acceptance_waits_until_existing_gate_is_released(self) -> None:
        task = self.task("acceptance", merge_sha="abc123", external_gate=True)
        for update in ("first verification", "same missing phone resources"):
            task["last_update"] = update
            self.assertIsNone(resolve_dispatch_target(task, {task["id"]: task}, self.policy))
        task["external_gate"] = False
        decision = resolve_dispatch_target(task, {task["id"]: task}, self.policy)
        self.assertIsNotNone(decision)
        self.assertEqual(decision.reason, DispatchReason.ACCEPTANCE_READY)

    def test_external_acceptance_gate_does_not_block_preparation_work(self) -> None:
        task = self.task("in_progress", external_gate=True)
        decision = resolve_dispatch_target(task, {task["id"]: task}, self.policy)
        self.assertIsNotNone(decision)
        self.assertEqual(decision.reason, DispatchReason.OWNED_IN_PROGRESS)

    def test_integrating_done_and_blocked_never_dispatch_workers(self) -> None:
        for status in ("integrating", "done", "blocked"):
            with self.subTest(status=status):
                task = self.task(status)
                self.assertIsNone(resolve_dispatch_target(task, {task["id"]: task}, self.policy))

    def test_unsatisfied_dependency_blocks_owner_dispatch(self) -> None:
        dependency = self.task("in_progress")
        dependency["id"] = "DEP-001"
        task = self.task("todo", depends_on=["DEP-001"])
        self.assertIsNone(resolve_dispatch_target(task, {"TASK-001": task, "DEP-001": dependency}, self.policy))


if __name__ == "__main__":
    unittest.main()


class DependencyLookupCostTests(unittest.TestCase):
    """Dependency checks must not scale with the size of the board.

    `dependencies_satisfied` converted the entire task map to TaskRecords on
    every call, and the dispatcher asks once per (task, agent) pair. On a real
    board -- 125 tasks, 7 lanes -- that was ~110,000 object constructions per
    tick, for a board where every task was already `done`. It measured 21% of
    a core, continuously, and profiling put 36.6M generator evaluations and
    46M str.strip() calls underneath it.
    """

    def _board(self, size: int) -> dict:
        return {
            f"T-{index}": {"id": f"T-{index}", "status": "done"}
            for index in range(size)
        }

    def _conversions(self, board: dict, task: dict) -> int:
        calls = {"n": 0}
        real = dispatch_policy._task

        def counting(value):
            calls["n"] += 1
            return real(value)

        with mock.patch.object(dispatch_policy, "_task", counting):
            dispatch_policy.dependencies_satisfied(task, board, frozenset({"done"}))
        return calls["n"]

    def test_cost_does_not_grow_with_the_board(self) -> None:
        task = {"id": "X", "status": "todo", "depends_on": ["T-1"]}

        small = self._conversions(self._board(10), task)
        large = self._conversions(self._board(500), task)

        self.assertEqual(
            small,
            large,
            f"dependency check scaled with board size ({small} -> {large} conversions); "
            "it is resolving the whole map instead of the dependencies it names",
        )

    def test_a_task_without_dependencies_touches_nothing(self) -> None:
        task = {"id": "X", "status": "todo"}

        self.assertEqual(self._conversions(self._board(500), task), 1)

    def test_signature_also_resolves_only_named_dependencies(self) -> None:
        board = self._board(500)
        task = {"id": "X", "status": "todo", "depends_on": ["T-1", "GONE"]}
        calls = {"n": 0}
        real = dispatch_policy._task

        def counting(value):
            calls["n"] += 1
            return real(value)

        with mock.patch.object(dispatch_policy, "_task", counting):
            signature = dispatch_policy.dependency_signature(task, board)

        self.assertEqual(signature, "T-1:done|GONE:archived")
        self.assertLessEqual(calls["n"], 3, "signature converted more than it named")
