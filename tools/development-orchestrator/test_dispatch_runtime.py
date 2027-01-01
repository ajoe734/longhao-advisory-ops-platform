#!/usr/bin/env python3
from __future__ import annotations

from copy import deepcopy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from adapters.base import DeliveryResult
from common import apply_worker_unit_env
from control_plane.runtime import supervisor_runtime as supervisor
from control_plane.tests.test_task_board_commands import FailedEvidenceBoard
from orchestrator_test_support import EvidenceOutputIsolation


def _ago_iso(**delta) -> str:
    from datetime import datetime, timedelta, timezone

    moment = datetime.now(timezone.utc) - timedelta(**delta)
    return moment.replace(microsecond=0).isoformat().replace("+00:00", "Z")


class FailedEvidenceDispatchBoard(FailedEvidenceBoard):
    """Exercise the real queue, admission, worktree and receipts, without launching a provider."""

    def setUp(self):
        super().setUp()
        self.state = {"workers": {}}
        adapter = mock.patch.object(supervisor, "build_adapter")
        self.deliver = adapter.start().return_value.deliver
        self.addCleanup(adapter.stop)
        self.deliver.return_value = DeliveryResult(True, "codex", "codex", "codex", True, False, run_id="r1")

    def dispatch(self):
        return supervisor.dispatch_ready_tasks(self.config, self.state, provider_report={})

    def events(self):
        return supervisor.load_event_queue(self.config)

    def restart(self):
        supervisor.save_runtime_state(self.config, self.state)
        self.state = supervisor.load_runtime_state(self.config)

    def process(self):
        return supervisor.process_queue(self.config, self.state, {})

    def dispatch_env(self, run_id, *, evidence=True):
        self.deliver.return_value.run_id = run_id
        self.assertTrue(self.dispatch())
        self.assertTrue(self.process())
        metadata = self.deliver.call_args.args[0].metadata
        self.assertEqual(metadata.get("dispatch_access"), "evidence_only" if evidence else None)
        env = {}
        apply_worker_unit_env(env, self.config, run_id, metadata)
        return env


class FailedEvidenceRecoveryTests(FailedEvidenceDispatchBoard, unittest.TestCase):
    def test_same_sha_success_requires_a_fresh_ordinary_approval_worker(self):
        self.request(actor="Supervisor")
        old = self.dispatch_env("r1")
        self.call("reconcile-candidate", actor="Supervisor",
                  **{**self.ci, "CANDIDATE_CI_STATUS": "success", "CANDIDATE_FULL_CHECK_STATUS": "success"})
        self.assertEqual(self.task()["status"], "review")
        self.assertNotIn("acceptance_review_request", self.task())
        self.call("approve", "Stale approval", actor="Codex2", REVIEWED_SHA=self.sha, reject=True, **old)
        self.call("reopen", "Stale return", actor="Codex2", REVIEWED_SHA=self.sha, reject=True, **old)
        self.assertFalse(supervisor.apply_worker_reported_block(
            self.config, self.state["workers"]["r1"], {"blocker": "Stale blocker"}))
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        fresh = self.dispatch_env("r2", evidence=False)
        self.assertEqual(fresh["ORCH_DISPATCH_CANDIDATE_GENERATION"], self.task()["candidate_generation"])
        self.call("approve", "Fresh approval", actor="Codex2", REVIEWED_SHA=self.sha, **fresh)
        self.assertEqual(self.task()["status"], "integrating")
        self.assertEqual(self.task()["reviewed_sha"], self.sha)
        self.assertNotIn("r1", self.task()["worker_outcomes"])
        self.call("reconcile-candidate", actor="Supervisor",
                  **{**self.ci, "CANDIDATE_CI_STATUS": "success", "MERGE_SHA": self.sha})
        self.assertEqual(self.task()["status"], "acceptance")
        self.call("record-acceptance", "Old worker", actor="Codex2", reject=True,
                  ACCEPTANCE_EVIDENCE_JSON='{"external": "stale"}', **old)
        self.assertNotIn("acceptance_evidence", self.task())


class FailedEvidenceDispatchTests(FailedEvidenceDispatchBoard, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.call("blocker", "Await assessment", "Codex2")
        self.request(actor="Supervisor")

    def test_only_the_bound_worker_can_record_its_own_findings(self):
        env = self.dispatch_env("r1")
        task = self.task()
        request_id = task["acceptance_review_request"]["request_id"]
        args = ("decline-acceptance-review", request_id, "Findings")
        env["ACCEPTANCE_REVIEW_SNAPSHOT_JSON"] = json.dumps(self.snapshot)
        for change in ({"ORCH_DISPATCH_CANDIDATE_GENERATION": task["candidate_generation"]},
                       {"ORCH_DISPATCH_AGENT": "Codex"}, {"ORCH_DISPATCH_ROLE": "owner"},
                       {"ORCH_DISPATCH_CANDIDATE_SHA": self.product}, {"ORCH_DISPATCH_TASK_ID": "PRODUCT"},
                       {"ORCH_RUN_ID": ""}):
            with self.subTest(change=change):
                self.call(*args, actor="Codex2", reject=True, **{**env, **change})
        self.call(*args, actor="Codex", reject=True, **env)
        self.call("note", "Do not overwrite blocker", actor="Codex2", reject=True, **env)
        self.call(*args, actor="Codex2", **env)
        self.assertEqual(self.task()["worker_outcomes"]["r1"]["candidate_generation"], task["candidate_generation"])

    def test_same_sha_success_cannot_let_the_evidence_worker_reopen_the_blocker(self):
        old = self.dispatch_env("r1")
        blockers = self.board()["blockers"]
        self.call("reconcile-candidate", actor="Supervisor",
                  **{**self.ci, "CANDIDATE_CI_STATUS": "success", "CANDIDATE_FULL_CHECK_STATUS": "success"})
        self.assertNotIn("acceptance_review_request", self.task())
        self.call("reopen", "Stale return", actor="Codex2", REVIEWED_SHA=self.sha, reject=True, **old)
        self.assertEqual(self.task()["status"], "blocked")
        self.assertEqual(self.board()["blockers"], blockers)
        self.assertIsNone(self.decision())

    def test_worker_cannot_consume_a_replacement_request_with_its_new_snapshot_and_id(self):
        old = self.dispatch_env("r1")
        self.snapshot["ci_run_url"] = "https://github.com/example/project/actions/runs/10/job/11"
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CI_RUN_URL": self.snapshot["ci_run_url"]})
        self.request(actor="Supervisor")
        current = self.task()["acceptance_review_request"]
        args = ("decline-acceptance-review", current["request_id"], "Assessment")
        snapshot = json.dumps(self.snapshot)
        self.call(*args, actor="Codex2", ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot, reject=True, **old)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        self.restart()
        fresh = self.dispatch_env("r2")
        self.call(*args, actor="Codex2", ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot, **fresh)
        self.assertEqual(self.task()["acceptance_review_request"]["resolved_run_id"], "r2")

    def test_changed_failed_job_rejects_queued_work_across_restart(self):
        self.assertTrue(self.dispatch())
        old, = self.events()
        observation = {**self.ci, "CI_RUN_URL": self.ci["CI_RUN_URL"] + "9"}
        self.call("reconcile-candidate", actor="Supervisor", **observation)
        self.restart()
        self.assertFalse(self.dispatch())
        self.snapshot["ci_run_url"] = observation["CI_RUN_URL"]
        self.request(actor="Supervisor")
        current = self.task()["acceptance_review_request"]
        self.assertTrue(supervisor.stale_dispatch_skip_message(self.config, old, {"TOOL": self.task()}))
        self.process()
        self.deliver.assert_not_called()
        self.assertTrue(self.dispatch())
        self.call("reconcile-candidate", actor="Supervisor", **observation)
        self.restart()
        self.assertFalse(self.dispatch())
        self.assertTrue(self.process())
        self.deliver.assert_called_once()
        metadata = self.deliver.call_args.args[0].metadata
        self.assertEqual(metadata["task"]["acceptance_review_request"], current)
        self.assertEqual(metadata["failed_evidence_snapshot"], self.snapshot)

    def test_no_dispatch_on_open_approval_or_hold_before_or_during_provisioning(self):
        approvals = Path(self.config["paths"]["approval_queue"])
        pending = json.dumps({"pending": [{"task_id": "TOOL", "status": "pending"}]})
        approvals.write_text(pending)
        self.assertFalse(self.dispatch())
        approvals.write_text("{}")
        self.state["dispatch_pauses"] = [{"task_id": "TOOL", "kind": "manual"}]
        self.assertFalse(self.dispatch())
        self.state["dispatch_pauses"] = []
        self.config["agents"]["codex2"]["account"] = "codex"
        self.assertFalse(self.dispatch())
        self.config["agents"]["codex2"].pop("account")
        self.assertTrue(self.dispatch())
        original = supervisor.ensure_execution_workspace

        def pause(*args):
            workspace = original(*args)
            approvals.write_text(pending)
            return workspace

        with mock.patch.object(supervisor, "ensure_execution_workspace", side_effect=pause):
            self.process()
        self.deliver.assert_not_called()
        self.assertEqual(self.state["queue"]["events"][self.events()[0]["event_id"]]["status"], "waiting_capacity")

    def test_never_preempts_and_does_not_overlap_a_worker_or_suspended_approval(self):
        busy = {"run_id": "busy", "task_id": "OTHER", "agent_id": "codex2", "status": "running",
                "request_snapshot": {"reason": "owned_in_progress_dispatch"}}
        self.state["workers"]["busy"] = busy
        self.config["ready_dispatcher"] = {"max_tasks_per_agent": 1}
        self.assertFalse(supervisor.higher_priority_ready_task_exists(
            self.config, busy, {"TOOL": self.task()}, state=self.state))
        self.assertFalse(self.dispatch())
        busy.update(task_id="TOOL", agent_id="codex")
        for status in ("running", "retry_backoff", "suspended_approval"):
            busy.update(status=status)
            self.assertFalse(self.dispatch())
        self.assertEqual(self.events(), [])

    def enable_blocked_watcher(self):
        self.config.update(schema={"tasks_path": "tasks", "handoffs_path": "handoffs", "task_id_field": "id",
                                   "status_field": "status", "assignee_field": "owner", "reviewer_field": "reviewer"},
                           events={"enqueue_runtime_events": True, "status_targets": {"blocked": "owner"}})

    def test_watcher_cannot_wake_owner_after_blocked_head_changes(self):
        self.enable_blocked_watcher()
        supervisor.run_scan(self.config, self.state, replay=True)
        event, = self.events()
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_HEAD_SHA": self.product})
        self.restart()
        supervisor.run_scan(self.config, self.state, replay=True)
        self.process()
        self.deliver.assert_not_called()
        self.assertFalse(self.dispatch())
        self.assertFalse(supervisor.start_worker_for_request(
            self.config, self.state, {}, supervisor.build_request(self.config, event),
            queue_event_id="replay", attempt_count=2, event_id_for_log=None)[0])
        self.call("resume-blocked", "in_progress", "Repair now authorized", actor="Supervisor")
        self.assertTrue(supervisor.stale_dispatch_skip_message(self.config, event, {"TOOL": self.task()}))
        self.assertTrue(self.dispatch())
        self.process()
        self.deliver.assert_called_once()
        self.assertEqual(self.deliver.call_args.args[0].metadata["dispatch_role"], "owner")

    def test_watcher_replay_cannot_bypass_capacity_dispatch(self):
        self.enable_blocked_watcher()
        supervisor.run_scan(self.config, self.state, replay=True)
        replay, = self.events()
        self.assertEqual(replay["reason"], "status:blocked")
        self.process()
        self.deliver.assert_not_called()
        self.assertTrue(self.dispatch())
        self.process()
        self.restart()
        supervisor.run_scan(self.config, self.state, replay=True)
        self.process()
        self.assertFalse(self.dispatch())
        self.deliver.assert_called_once()
        self.assertEqual(self.deliver.call_args.args[0].agent_id, "codex2")

    def test_sync_restart_retry_and_replay_produce_one_assessment(self):
        self.assertTrue(self.dispatch())
        event, = self.events()
        self.assertEqual((event["target_agent"], event["reason"]), ("codex2", "review_ready_dispatch"))
        before = self.board()
        for _ in range(3):
            self.call("reconcile-candidate", actor="Supervisor", **self.ci)
            self.restart()
            self.assertFalse(self.dispatch())
            self.assertEqual(self.events(), [event])
        self.assertTrue(self.process())
        self.deliver.assert_called_once()
        request = self.deliver.call_args.args[0]
        self.assertIn(self.product, request.message)
        self.assertIn("decline-acceptance-review", request.message)
        self.assertNotIn(" approve", request.message)
        self.assertEqual(request.metadata["dispatch_access"], "evidence_only")
        self.assertNotIn("dispatch_merge_sha", request.metadata)
        self.restart()
        worker = self.state["workers"]["r1"]
        workspace = Path(worker["workspace_root"])
        self.assertNotEqual(workspace, self.root)
        self.assertEqual(self.git("-C", str(workspace), "rev-parse", "HEAD"), self.sha)
        self.assertEqual(self.git("-C", str(workspace), "branch", "--show-current"), "")
        self.assertFalse(self.dispatch())
        self.assertFalse(self.process())
        env = {}
        apply_worker_unit_env(env, self.config, "r1", request.metadata)
        request_id = self.task()["acceptance_review_request"]["request_id"]
        args = ("decline-acceptance-review", request_id, "Assertion failed. Keep the evidence and gate.")
        env.update(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot))
        self.call(*args, actor="Codex2", **env)
        self.call(*args, actor="Codex2", reject=True, **env)
        task = self.task()
        self.assertTrue(supervisor.worker_matches_current_assignment(self.config, worker, {"TOOL": task}))
        for field in ("role", "agent", "command", "candidate_sha", "candidate_generation"):
            with self.subTest(field=field), mock.patch.dict(task["worker_outcomes"]["r1"], {field: "stale"}):
                self.assertFalse(supervisor.worker_matches_current_assignment(self.config, worker, {"TOOL": task}))
        expected = supervisor.worker_expected_completion_statuses(self.config, worker, task)
        self.assertIn("blocked", expected)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        self.assertFalse(supervisor.poll_workers(self.config, self.state, provider_report={}))
        self.assertEqual(worker["status"], "completed")
        self.assertEqual(worker["terminal_outcome"], "advanced")
        self.assertEqual(self.state["queue"]["events"][event["event_id"]]["status"], "completed")
        self.restart()
        self.request(reject=True)
        self.call("reconcile-candidate", actor="Supervisor", **self.ci)
        self.assertFalse(self.dispatch())
        self.assertTrue(supervisor.stale_dispatch_skip_message(self.config, event, {"TOOL": self.task()}))
        self.assertFalse(supervisor.start_worker_for_request(
            self.config, self.state, {}, request, queue_event_id="replay",
            attempt_count=2, event_id_for_log=None)[0])
        self.deliver.assert_called_once()
        self.assertEqual(before["blockers"], self.board()["blockers"])
        self.assertEqual(self.board()["handoffs"], before["handoffs"])
        after = self.task()
        self.assertEqual(after.pop("worker_outcomes")["r1"]["command"], args[0])
        self.assertEqual(after.pop("acceptance_review_request")["resolution"], args[-1])
        before["tasks"][0].pop("acceptance_review_request")
        self.assertEqual(after, before["tasks"][0])
        from control_plane.domain.dispatch_policy import declined_failed_evidence_snapshot

        self.call("resume-blocked", "in_progress", "Unbound override", actor="Supervisor", reject=True)
        declined_snap = declined_failed_evidence_snapshot(self.task(), allowed_statuses=("blocked",))
        self.assertIsNotNone(declined_snap)
        self.call(
            "resume-blocked",
            "in_progress",
            "Repair now authorized",
            actor="Supervisor",
            TASK_EXPECTED_OWNER="Codex",
            TASK_EXPECTED_REVIEWER="Codex2",
            TASK_HANDOFF_FROM="Codex2",
            TASK_HANDOFF_TO="Codex",
            ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(declined_snap),
        )
        self.assertEqual(self.decision().target_agent, "Codex")
        self.request(reject=True)


class FailedEvidenceContinuationRuntimeTests(FailedEvidenceDispatchBoard, unittest.TestCase):
    @staticmethod
    def exited_pid():
        # Removing an unconfirmed delivery is not an exit. Give the fixture a real, reaped process.
        with subprocess.Popen([sys.executable, "-c", "pass"]) as child:
            child.wait()
            return child.pid

    def finish_lease(self):
        self.state["workers"]["lease"].update(status="completed", pid=self.exited_pid())
        self.restart()

    def submit_repair(self, run_id):
        env = self.dispatch_env(run_id, evidence=False)
        generation = self.task()["candidate_generation"]
        self.git("commit", "--allow-empty", "-m", "Repair", "-m", "LLM-Agent: Codex")
        self.call("handoff", "Codex2", "Review repair", CANDIDATE_SHA=self.git("rev-parse", "HEAD"),
                  CANDIDATE_BRANCH="codex/tool", PR_URL=self.ci["PR_URL"], **env)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        self.assertEqual(self.state["workers"][run_id]["terminal_outcome"], "advanced")
        self.assertNotEqual(self.task()["candidate_generation"], generation)
        self.assertEqual(self.task()["status"], "review")

    def _declined_snapshot(self):
        from control_plane.domain.dispatch_policy import declined_failed_evidence_snapshot

        snap = declined_failed_evidence_snapshot(self.task())
        self.assertIsNotNone(snap)
        return snap

    def _continue_env(self, snap, **overrides):
        env = {
            "TASK_EXPECTED_OWNER": "Codex",
            "TASK_EXPECTED_REVIEWER": "Codex2",
            "TASK_HANDOFF_FROM": "Codex2",
            "TASK_HANDOFF_TO": "Codex",
            "ACCEPTANCE_REVIEW_SNAPSHOT_JSON": json.dumps(snap),
        }
        env.update(overrides)
        return env

    def authorize_repair(self):
        _, snap = self._decline_initial()
        self.call("reassign", "Codex", "Codex2", "Repair", actor="Supervisor", **self._continue_env(snap))
        self.restart()
        return self.task()

    def test_only_matching_owner_snapshot_can_enter_or_retry_after_reassignment(self):
        task = self.authorize_repair()
        cards = {"TOOL": task}
        self.assertTrue(supervisor.task_is_dispatch_eligible_for_agent(task, "Codex", "owner"))
        for name, role in (("Codex", "reviewer"), ("Codex2", "owner"), ("Codex2", "reviewer")):
            self.assertFalse(supervisor.task_is_dispatch_eligible_for_agent(task, name, role))
        self.assertTrue(self.dispatch())
        event = self.events()[-1]
        for field in ("engineering_continuation", "acceptance_review_request", "candidate_sha",
                      "candidate_generation", "candidate_branch", "pre_ruling"):
            with self.subTest(missing=field):
                stale = deepcopy(event)
                given = stale["metadata"]["task"]
                if field == "pre_ruling":
                    del given["engineering_continuation"], given["acceptance_review_request"]
                else:
                    del given[field]
                self.assertIsNone(supervisor.current_dispatch_event_key(self.config, stale, cards))
                request = supervisor.build_request(self.config, stale)
                worker = {"run_id": "old", "task_id": "TOOL", "agent_id": "codex", "status": "running",
                          "queue_event_id": "stale", "request_snapshot": supervisor.request_snapshot(request)}
                self.assertFalse(supervisor.worker_matches_current_assignment(self.config, worker, cards))
                worker["status"] = "retry_backoff"
                self.assertFalse(supervisor.worker_matches_current_assignment(self.config, worker, cards))
                self.assertFalse(supervisor.start_worker_for_request(
                    self.config, self.state, {}, request, queue_event_id="stale",
                    attempt_count=2, event_id_for_log=None, parent_run_id="old", due_retry_parent=worker)[0])
        self.deliver.assert_called_once()  # only the original assessment

    def test_continuation_checks_holds_at_queue_and_after_provisioning(self):
        task = self.authorize_repair()
        approvals = Path(self.config["paths"]["approval_queue"])
        pending = {"pending": [{"worker_run_id": task["worker_outcomes"]["r1"]["lease_id"], "status": "pending"}]}
        approvals.write_text(json.dumps(pending))
        self.assertFalse(self.dispatch())
        approvals.write_text("{}")
        board = self.board()
        self.path.write_text(json.dumps({**board, "blockers": [{"task_id": "TOOL", "status": "open"}]}))
        self.assertFalse(self.dispatch())
        self.path.write_text(json.dumps(board))
        self.assertTrue(self.dispatch())
        original = supervisor.ensure_execution_workspace

        def hold(*args):
            workspace = original(*args)
            approvals.write_text(json.dumps(pending))
            return workspace

        with mock.patch.object(supervisor, "ensure_execution_workspace", side_effect=hold):
            self.process()
        self.deliver.assert_called_once()
        self.assertEqual(self.state["queue"]["events"][self.events()[-1]["event_id"]]["status"], "waiting_capacity")
        self.assertEqual(self.task(), task)

    def test_final_owner_progress_cannot_rearm_a_continuation_after_restart(self):
        task = self.authorize_repair()
        self.config["supervisor"] = {"progress_retry_seconds": 0}
        action = {"task_id": "TOOL", "action": "dispatch_now", "target_agent": "Codex", "reason": "Repair"}
        self.assertTrue(supervisor.apply_chair_task_action(self.config, self.state, action, {}))
        self.deliver.return_value.run_id = "fix"
        self.assertTrue(self.process())
        request = self.deliver.call_args.args[0]
        env = {}
        apply_worker_unit_env(env, self.config, "fix", request.metadata)
        self.call("progress", "Stopping here", WORKER_DELIVERY_FINAL="1", **env)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        self.assertEqual(self.state["workers"]["fix"]["terminal_outcome"], "progress")
        self.assertEqual(self.task()["acceptance_review_request"], task["acceptance_review_request"])
        self.restart()
        self.assertFalse(self.dispatch())
        # Queue maintenance may already have trimmed the terminal worker.
        self.state["workers"].pop("fix", None)
        self.restart()
        self.assertNotIn("fix", self.state["workers"])
        self.assertFalse(self.dispatch())
        self.assertFalse(supervisor.apply_chair_task_action(self.config, self.state, action, {}))
        self.assertFalse(supervisor.start_worker_for_request(
            self.config, self.state, {}, request, queue_event_id="replay", attempt_count=2, event_id_for_log=None)[0])
        self.assertEqual(len(self.events()), 2)
        self.assertEqual(self.deliver.call_count, 2)

    def test_exit_consumes_only_progress_for_the_same_repair(self):
        from datetime import datetime, timezone

        self.authorize_repair()
        env = self.dispatch_env("fix", evidence=False)
        self.call("progress", "Needs more work", **env)
        worker = self.state["workers"]["fix"]
        self.assertIsNone(supervisor._reported_end(worker, self.task()))
        self.assertTrue(supervisor.finalize_exited_worker(
            self.config, self.state, worker, current_mode="execution", task_status="in_progress",
            expected_completion_statuses={"review"}, now=datetime.now(timezone.utc), provider_report={},
        ))
        self.assertEqual(worker["terminal_outcome"], "progress")
        self.restart()
        self.assertFalse(self.dispatch())

    def test_bound_repair_worker_can_report_a_block_without_settling_the_ruling(self):
        task = self.authorize_repair()
        env = self.dispatch_env("fix", evidence=False)
        self.call("note", "Checking the repair", **env)
        self.call("blocker", "Waiting for a decision", "Codex2", **env)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        self.assertEqual(self.state["workers"]["fix"]["terminal_outcome"], "blocked")
        self.assertEqual(self.task()["acceptance_review_request"], task["acceptance_review_request"])
        self.assertNotIn("acceptance_review_history", self.task())
        self.assertFalse(self.dispatch())

    def test_no_handoff_never_dispatches_and_explicit_continuation_dispatches_once_through_lifecycle(self):
        # Match UX5-PROFILE-DEV-14: in_progress (no blocker), declined failed_evidence, Supervisor note.
        self.request(actor="Supervisor")
        ev_env = self.dispatch_env("r1")
        req_id = self.task()["acceptance_review_request"]["request_id"]
        self.call(
            "decline-acceptance-review",
            req_id,
            "Product defect confirmed; keep failed evidence.",
            actor="Codex2",
            ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot),
            **ev_env,
        )
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        self.call("note", "Supervisor revised plan; keep PR and candidate.", actor="Supervisor")
        self.assertEqual(self.task()["status"], "in_progress")
        events_after_decline = list(self.events())

        # 1. No explicit handoff: 3 consecutive ticks + replay + restart -> 0 dispatches.
        for _ in range(3):
            self.call("reconcile-candidate", actor="Supervisor", **self.ci)
            self.restart()
            self.assertFalse(self.dispatch())
            self.assertEqual(self.events(), events_after_decline)
        self.assertEqual(self.deliver.call_count, 1)

        # Unbound reassign fails and still produces 0 dispatches.
        self.call("reassign", "Codex", "Codex2", "Unbound", actor="Supervisor", reject=True)
        self.assertFalse(self.dispatch())
        self.assertEqual(self.events(), events_after_decline)

        snap = self._declined_snapshot()
        old_gen = self.task()["candidate_generation"]

        # 2. Runtime dispatch_pauses, pending approval, and active leases reject continuation.
        self.state["dispatch_pauses"] = [{"task_id": "TOOL", "kind": "manual"}]
        supervisor.save_runtime_state(self.config, self.state)
        self.call("reassign", "Codex", "Codex2", "Blocked by pause", actor="Supervisor",
                  reject=True, **self._continue_env(snap))
        self.assertFalse(self.dispatch())
        self.state["dispatch_pauses"] = []

        approvals = Path(self.config["paths"]["approval_queue"])
        approvals.write_text(json.dumps({"pending": [{"task_id": "TOOL", "status": "pending"}]}))
        supervisor.save_runtime_state(self.config, self.state)
        self.call("reassign", "Codex", "Codex2", "Blocked by approval", actor="Supervisor",
                  reject=True, **self._continue_env(snap))
        self.assertFalse(self.dispatch())
        approvals.write_text("{}")

        for lease_status in ("running", "retry_backoff", "suspended_approval"):
            with self.subTest(lease_status=lease_status):
                lease = self.state["workers"].setdefault("lease", {"run_id": "lease", "task_id": "TOOL", "agent_id": "codex"})
                lease["status"] = lease_status
                self.restart()
                self.assertEqual(self.state["workers"]["lease"]["status"], lease_status)
                self.call("reassign", "Codex", "Codex2", "Blocked by lease", actor="Supervisor",
                          reject=True, **self._continue_env(snap))
                self.assertFalse(self.dispatch())
        self.finish_lease()

        # 3. Explicit Supervisor continuation -> unique queue event and single owner lease.
        self.call("reassign", "Codex", "Codex2", "Explicit continuation on codex/tool",
                  actor="Supervisor", **self._continue_env(snap))
        self.assertEqual(self.task()["candidate_generation"], old_gen)
        self.assertNotIn("acceptance_review_history", self.task())
        self.assertTrue(self.dispatch())
        self.assertEqual(len(self.events()), len(events_after_decline) + 1)
        cont_event = self.events()[-1]
        self.assertEqual((cont_event["target_agent"], cont_event["reason"]), ("codex", "owned_in_progress_dispatch"))

        # Replay/restart/reconcile/reassign replay do not enqueue again.
        for _ in range(2):
            self.call("reconcile-candidate", actor="Supervisor", **self.ci)
            self.restart()
            self.assertFalse(self.dispatch())
            self.assertEqual(len(self.events()), len(events_after_decline) + 1)
        self.call("reassign", "Codex", "Codex2", "Replay continuation",
                  actor="Supervisor", reject=True, **self._continue_env(snap))

        self.deliver.return_value.run_id = "r2"
        self.assertTrue(self.process())
        self.assertEqual(self.deliver.call_count, 2)
        owner_meta = self.deliver.call_args.args[0].metadata
        self.assertEqual(owner_meta["dispatch_role"], "owner")
        self.assertEqual(owner_meta["dispatch_candidate_generation"], old_gen)
        owner_env = {}
        apply_worker_unit_env(owner_env, self.config, "r2", owner_meta)

        # Active lease r2 prevents duplicate delivery across restart and reconcile replay.
        self.call("reconcile-candidate", actor="Supervisor", **self.ci)
        self.restart()
        self.assertFalse(self.dispatch())
        self.assertFalse(self.process())
        self.assertEqual(self.deliver.call_count, 2)

        # 4. Stale attempts are fenced; r2 submits sha_2 and completes normal dev lifecycle.
        stale_owner_env = {**owner_env, "ORCH_RUN_ID": "stale-owner", "ORCH_DISPATCH_CANDIDATE_GENERATION": old_gen}
        self.call("progress", "Stale write", actor="Codex", reject=True, **stale_owner_env)
        self.git("commit", "--allow-empty", "-m", "Tool repair", "-m", "LLM-Agent: Codex")
        sha2 = self.git("rev-parse", "HEAD")
        self.call("handoff", "Codex2", "New candidate for review", actor="Codex",
                  CANDIDATE_SHA=sha2, CANDIDATE_BRANCH="codex/tool", PR_URL=self.ci["PR_URL"], **owner_env)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        self.assertNotEqual(self.task()["candidate_generation"], old_gen)
        history = self.task()["acceptance_review_history"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["request_id"], req_id)
        self.assertEqual(history[0]["candidate_sha"], self.sha)
        self.assertEqual(history[0]["candidate_branch"], "codex/tool")
        self.assertEqual(history[0]["ci_run_url"], self.ci["CI_RUN_URL"])

        reviewer_env = self.dispatch_env("r3", evidence=False)
        self.call("approve", "Old sha rejected", actor="Codex2", REVIEWED_SHA=self.sha, reject=True, **reviewer_env)
        self.call("approve", "Fresh sha2 approved", actor="Codex2", REVIEWED_SHA=sha2, **reviewer_env)
        self.assertEqual(self.task()["status"], "integrating")
        self.call("reconcile-candidate", actor="Supervisor", **{
            **self.ci, "CANDIDATE_HEAD_SHA": sha2, "CANDIDATE_CI_STATUS": "success",
            "CANDIDATE_FULL_CHECK_STATUS": "success", "MERGE_SHA": sha2,
        })
        self.assertEqual(self.task()["status"], "acceptance")
        self.assertEqual(self.task()["reviewed_sha"], sha2)
        self.assertEqual(self.task()["acceptance_review_history"], history)

    def test_second_failed_evidence_cycle_appends_history_after_continuation(self):
        self.request(actor="Supervisor")
        ev1 = self.dispatch_env("r1")
        req1 = self.task()["acceptance_review_request"]["request_id"]
        self.call("decline-acceptance-review", req1, "First findings", actor="Codex2",
                  ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot), **ev1)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        snap1 = self._declined_snapshot()
        self.call("reassign", "Codex", "Codex2", "First continuation",
                  actor="Supervisor", **self._continue_env(snap1))

        owner_env = self.dispatch_env("r2", evidence=False)
        self.git("commit", "--allow-empty", "-m", "Second attempt", "-m", "LLM-Agent: Codex")
        sha2 = self.git("rev-parse", "HEAD")
        self.call("handoff", "Codex2", "Second failed candidate", actor="Codex",
                  CANDIDATE_SHA=sha2, CANDIDATE_BRANCH="codex/tool", PR_URL=self.ci["PR_URL"], **owner_env)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        ci2 = {**self.ci, "CANDIDATE_HEAD_SHA": sha2, "CI_RUN_URL": "https://github.com/example/project/actions/runs/99/job/100"}
        self.call("reconcile-candidate", actor="Supervisor", **ci2)
        t2 = self.task()
        snap2_req = {
            "task_id": "TOOL", "kind": "failed_evidence", "product_sha": self.product,
            **{k: t2[k] for k in ("owner", "reviewer", "candidate_sha", "candidate_generation",
                                  "candidate_branch", "ci_status", "ci_sha", "ci_run_url",
                                  "pr_url", "development_for")},
        }
        self.call("request-acceptance-review", "Second failed review", "receipt-99", actor="Supervisor",
                  ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snap2_req))
        # Pending review blocks continuation.
        self.call("reassign", "Codex", "Codex2", "Blocked while pending", actor="Supervisor",
                  reject=True, **self._continue_env(snap1))

        ev2 = self.dispatch_env("r3")
        req2 = self.task()["acceptance_review_request"]["request_id"]
        self.assertNotEqual(req2, req1)
        self.call("decline-acceptance-review", req2, "Second findings", actor="Codex2",
                  ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snap2_req), **ev2)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        snap2 = self._declined_snapshot()
        self.call("reassign", "Codex", "Codex2", "Second continuation",
                  actor="Supervisor", **self._continue_env(snap2))
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)
        self.assertEqual(self.task()["acceptance_review_request"]["request_id"], req2)
        self.submit_repair("r4")
        history = self.task()["acceptance_review_history"]
        self.assertEqual(len(history), 2)
        self.assertEqual([h["request_id"] for h in history], [req1, req2])
        self.assertEqual([h["candidate_sha"] for h in history], [self.sha, sha2])
        self.assertNotEqual(history[0]["next_candidate_generation"], history[1]["next_candidate_generation"])

    def test_changed_failure_ci_invalidates_declined_ruling_without_resuming_author(self):
        self.request(actor="Supervisor")
        ev1 = self.dispatch_env("r1")
        req1 = self.task()["acceptance_review_request"]
        self.call(
            "decline-acceptance-review",
            req1["request_id"],
            "Initial failed evidence ruling",
            actor="Codex2",
            ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot),
            **ev1,
        )
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        old_snap = self._declined_snapshot()
        self.assertFalse(self.dispatch())
        events_after_decline = list(self.events())

        new_url = "https://github.com/example/project/actions/runs/7/job/9"
        changed_ci = {**self.ci, "CI_RUN_URL": new_url}
        self.call("reconcile-candidate", actor="Supervisor", **changed_ci)
        self.restart()
        self.assertFalse(self.dispatch())
        self.assertEqual(self.events(), events_after_decline)

        task = self.task()
        self.assertEqual(task["ci_run_url"], new_url)
        self.assertEqual(task["acceptance_review_request"]["state"], "invalidated")
        self.assertEqual(task["acceptance_review_request"]["previous_state"], "declined")
        self.assertEqual(task["acceptance_review_request"]["ci_run_url"], self.ci["CI_RUN_URL"])
        self.assertEqual(len(task["acceptance_review_history"]), 1)
        archived1 = task["acceptance_review_history"][0]
        self.assertEqual(archived1["request_id"], req1["request_id"])
        self.assertEqual(archived1["ci_run_url"], self.ci["CI_RUN_URL"])
        self.assertEqual(archived1["invalidated_reason"], "ci_observation_changed")
        self.assertEqual(archived1["observed_ci_run_url"], new_url)

        # Replay of the changed CI observation stays idempotent and keeps 1 history entry.
        self.call("reconcile-candidate", actor="Supervisor", **changed_ci)
        self.restart()
        self.assertFalse(self.dispatch())
        self.assertEqual(self.events(), events_after_decline)
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

        # Old snapshot/request_id cannot continue, re-request, or decline.
        self.call("reassign", "Codex", "Codex2", "Stale snapshot", actor="Supervisor",
                  reject=True, **self._continue_env(old_snap))
        self.call("request-acceptance-review", "Replay old url", "receipt-old", actor="Supervisor",
                  ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot), reject=True)
        self.call("decline-acceptance-review", req1["request_id"], "Stale decline", actor="Codex2",
                  ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot), reject=True)

        # New evidence at /runs/7/job/9 can be requested and independently reviewed.
        new_req_snapshot = {**self.snapshot, "ci_run_url": new_url}
        self.call("request-acceptance-review", "Review new failed job", "receipt-9", actor="Supervisor",
                  ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(new_req_snapshot))
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)
        ev2 = self.dispatch_env("r2")
        req2 = self.task()["acceptance_review_request"]
        self.assertNotEqual(req2["request_id"], req1["request_id"])
        self.call("decline-acceptance-review", req1["request_id"], "Wrong id", actor="Codex2",
                  ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot), reject=True, **ev2)
        self.call("decline-acceptance-review", req2["request_id"], "Second failed evidence ruling",
                  actor="Codex2", ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(new_req_snapshot), **ev2)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        self.assertFalse(self.dispatch())

        # Old declined snapshot still rejected; explicit continuation with new snapshot succeeds.
        self.call("reassign", "Codex", "Codex2", "Old ruling snapshot", actor="Supervisor",
                  reject=True, **self._continue_env(old_snap))
        new_declined_snap = self._declined_snapshot()
        old_gen = self.task()["candidate_generation"]
        self.call("reassign", "Codex", "Codex2", "Continue after second ruling",
                  actor="Supervisor", **self._continue_env(new_declined_snap))
        self.assertEqual(self.task()["candidate_generation"], old_gen)
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)
        self.assertEqual(self.task()["acceptance_review_request"]["request_id"], req2["request_id"])
        self.submit_repair("repair")
        history = self.task()["acceptance_review_history"]
        self.assertEqual(len(history), 2)
        self.assertEqual([h["request_id"] for h in history], [req1["request_id"], req2["request_id"]])
        self.assertEqual([h["ci_run_url"] for h in history], [self.ci["CI_RUN_URL"], new_url])
        cont_event = self.events()[-1]
        self.assertEqual((cont_event["target_agent"], cont_event["reason"]), ("codex", "owned_in_progress_dispatch"))

    def _invalidated_snapshot(self):
        from control_plane.domain.dispatch_policy import invalidated_failed_evidence_snapshot

        snap = invalidated_failed_evidence_snapshot(self.task())
        self.assertIsNotNone(snap)
        return snap

    def _decline_initial(self):
        self.request(actor="Supervisor")
        ev1 = self.dispatch_env("r1")
        req1 = self.task()["acceptance_review_request"]
        self.call(
            "decline-acceptance-review",
            req1["request_id"],
            "Initial failed evidence ruling",
            actor="Codex2",
            ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot),
            **ev1,
        )
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        old_snap = self._declined_snapshot()
        self.assertFalse(self.dispatch())
        return req1, old_snap

    def test_closed_and_merge_conflict_invalidated_continuation_preserves_history_and_dispatches_once(self):
        for ci_status in ("closed", "merge_conflict"):
            with self.subTest(ci_status=ci_status):
                self.tearDown()
                self.setUp()
                req1, old_snap = self._decline_initial()
                events_after_decline = list(self.events())
                old_gen = self.task()["candidate_generation"]

                self.call("reconcile-candidate", actor="Supervisor",
                          **{**self.ci, "CANDIDATE_CI_STATUS": ci_status, "CI_RUN_URL": ""})
                self.restart()
                self.assertIsNone(self.decision())
                self.assertFalse(self.dispatch())
                self.assertEqual(self.events(), events_after_decline)
                task = self.task()
                self.assertEqual(task["acceptance_review_request"]["state"], "invalidated")
                self.assertIsNone(task["candidate_review_handoff"])
                self.assertIs(task["acceptance_review_request"]["observed_handoff_current"], False)
                self.assertEqual(len(task["acceptance_review_history"]), 1)

                # Replay stays idempotent
                self.call("reconcile-candidate", actor="Supervisor",
                          **{**self.ci, "CANDIDATE_CI_STATUS": ci_status, "CI_RUN_URL": ""})
                self.restart()
                self.assertFalse(self.dispatch())
                self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

                inv_snap = self._invalidated_snapshot()
                # Reject old snapshot & bypasses
                self.call("reassign", "Codex", "Codex2", "Old snap", actor="Supervisor",
                          reject=True, **self._continue_env(old_snap))
                self.call("start", "Bypass", actor="Codex", reject=True)
                self.call("handoff", "Codex2", "Bypass", actor="Codex",
                          CANDIDATE_SHA=self.sha, CANDIDATE_BRANCH="codex/tool", reject=True)
                self.call("reopen", "Bypass", actor="Codex2", reject=True)
                self.call("request-acceptance-review", "Re-request", "r", actor="Supervisor",
                          ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps({**self.snapshot, "ci_status": ci_status}), reject=True)

                # Active lease, pause, and approval block continuation
                self.state["dispatch_pauses"] = [{"task_id": "TOOL", "kind": "manual"}]
                supervisor.save_runtime_state(self.config, self.state)
                self.call("reassign", "Codex", "Codex2", "Paused", actor="Supervisor",
                          reject=True, **self._continue_env(inv_snap))
                self.state["dispatch_pauses"] = []
                approvals = Path(self.config["paths"]["approval_queue"])
                approvals.write_text(json.dumps({"pending": [{"task_id": "TOOL", "status": "pending"}]}))
                supervisor.save_runtime_state(self.config, self.state)
                self.call("reassign", "Codex", "Codex2", "Approval", actor="Supervisor",
                          reject=True, **self._continue_env(inv_snap))
                approvals.write_text("{}")
                self.state["workers"]["lease"] = {"run_id": "lease", "task_id": "TOOL", "agent_id": "codex", "status": "running"}
                supervisor.save_runtime_state(self.config, self.state)
                self.call("reassign", "Codex", "Codex2", "Lease", actor="Supervisor",
                          reject=True, **self._continue_env(inv_snap))
                self.finish_lease()

                # Explicit continuation dispatches owner exactly once
                self.call("reassign", "Codex", "Codex2", f"Continue after {ci_status}",
                          actor="Supervisor", **self._continue_env(inv_snap))
                self.assertEqual(self.task()["candidate_generation"], old_gen)
                self.assertTrue(self.dispatch())
                self.assertEqual(len(self.events()), len(events_after_decline) + 1)
                self.assertEqual((self.events()[-1]["target_agent"], self.events()[-1]["reason"]),
                                 ("codex", "owned_in_progress_dispatch"))
                self.restart()
                self.assertFalse(self.dispatch())
                self.deliver.return_value.run_id = "r2"
                self.assertTrue(self.process())
                owner_env = {}
                apply_worker_unit_env(owner_env, self.config, "r2", self.deliver.call_args.args[0].metadata)
                self.git("commit", "--allow-empty", "-m", f"Fix {ci_status}", "-m", "LLM-Agent: Codex")
                sha2 = self.git("rev-parse", "HEAD")
                self.call("handoff", "Codex2", "Fresh candidate", actor="Codex",
                          CANDIDATE_SHA=sha2, CANDIDATE_BRANCH="codex/tool", PR_URL=self.ci["PR_URL"], **owner_env)
                self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
                rev_env = self.dispatch_env("r3", evidence=False)
                self.call("approve", "Old sha rejected", actor="Codex2", REVIEWED_SHA=self.sha, reject=True, **rev_env)
                self.call("approve", "Fresh sha2 approved", actor="Codex2", REVIEWED_SHA=sha2, **rev_env)
                self.assertEqual(self.task()["status"], "integrating")
                self.assertEqual(len(self.task()["acceptance_review_history"]), 1)
                self.assertEqual(self.task()["acceptance_review_history"][0]["request_id"], req1["request_id"])

    def test_round_trip_failure_ci_invalidated_continuation_blocks_stale_snapshots_and_dispatches_once(self):
        req1, old_snap = self._decline_initial()
        events_after_decline = list(self.events())
        old_gen = self.task()["candidate_generation"]

        url9 = "https://github.com/example/project/actions/runs/7/job/9"
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CI_RUN_URL": url9})
        inv_snap_9 = self._invalidated_snapshot()
        self.assertEqual(inv_snap_9["observation_seq"], 1)

        self.call("reconcile-candidate", actor="Supervisor", **self.ci)
        self.restart()
        self.assertIsNone(self.decision())
        self.assertFalse(self.dispatch())
        self.assertEqual(self.events(), events_after_decline)
        inv_snap_8 = self._invalidated_snapshot()
        self.assertEqual(inv_snap_8["observation_seq"], 2)
        self.assertEqual(inv_snap_8["observed_ci_run_url"], self.ci["CI_RUN_URL"])

        # Replay keeps observation_seq=2 and 1 history entry
        self.call("reconcile-candidate", actor="Supervisor", **self.ci)
        self.assertEqual(self._invalidated_snapshot(), inv_snap_8)
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

        # Reject old declined snapshot, stale /job/9 invalidated snapshot, and re-requesting declined /job/8
        self.call("reassign", "Codex", "Codex2", "Old declined", actor="Supervisor",
                  reject=True, **self._continue_env(old_snap))
        self.call("reassign", "Codex", "Codex2", "Stale seq 1", actor="Supervisor",
                  reject=True, **self._continue_env(inv_snap_9))
        self.call("request-acceptance-review", "Re-request /job/8", "r8", actor="Supervisor",
                  ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot), reject=True)

        # Active lease blocks continuation
        self.state["workers"]["lease"] = {"run_id": "lease", "task_id": "TOOL", "agent_id": "codex", "status": "running"}
        supervisor.save_runtime_state(self.config, self.state)
        self.call("reassign", "Codex", "Codex2", "Lease", actor="Supervisor",
                  reject=True, **self._continue_env(inv_snap_8))
        self.finish_lease()

        # Explicit continuation with current seq 2 snapshot dispatches owner once
        self.call("reassign", "Codex", "Codex2", "Continue after round-trip",
                  actor="Supervisor", **self._continue_env(inv_snap_8))
        self.assertEqual(self.task()["candidate_generation"], old_gen)
        self.assertTrue(self.dispatch())
        self.assertEqual(len(self.events()), len(events_after_decline) + 1)
        self.assertEqual((self.events()[-1]["target_agent"], self.events()[-1]["reason"]),
                         ("codex", "owned_in_progress_dispatch"))
        self.deliver.return_value.run_id = "r2"
        self.assertTrue(self.process())
        owner_env = {}
        apply_worker_unit_env(owner_env, self.config, "r2", self.deliver.call_args.args[0].metadata)
        self.git("commit", "--allow-empty", "-m", "Round-trip fix", "-m", "LLM-Agent: Codex")
        sha2 = self.git("rev-parse", "HEAD")
        self.call("handoff", "Codex2", "Fresh candidate", actor="Codex",
                  CANDIDATE_SHA=sha2, CANDIDATE_BRANCH="codex/tool", PR_URL=self.ci["PR_URL"], **owner_env)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        rev_env = self.dispatch_env("r3", evidence=False)
        self.call("approve", "Fresh sha2 approved", actor="Codex2", REVIEWED_SHA=sha2, **rev_env)
        self.assertEqual(self.task()["status"], "integrating")
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)
        self.assertEqual(self.task()["acceptance_review_history"][0]["request_id"], req1["request_id"])

    def test_changed_head_after_declined_blocks_author_until_explicit_continuation(self):
        req1, old_snap = self._decline_initial()
        events_after_decline = list(self.events())
        old_gen = self.task()["candidate_generation"]

        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_HEAD_SHA": self.product})
        self.restart()
        self.assertIsNone(self.decision())
        self.assertFalse(self.dispatch())
        self.assertEqual(self.events(), events_after_decline)
        self.assertEqual(self.task()["acceptance_review_request"]["state"], "invalidated")
        self.assertEqual(self.task()["acceptance_review_request"]["invalidated_reason"], "candidate_head_changed")
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

        # Replay stays idempotent and still does not dispatch author
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_HEAD_SHA": self.product})
        self.restart()
        self.assertIsNone(self.decision())
        self.assertFalse(self.dispatch())
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

        inv_snap = self._invalidated_snapshot()
        self.call("reassign", "Codex", "Codex2", "Old snap", actor="Supervisor",
                  reject=True, **self._continue_env(old_snap))
        self.call("start", "Bypass", actor="Codex", reject=True)
        self.call("handoff", "Codex2", "Bypass", actor="Codex",
                  CANDIDATE_SHA=self.sha, CANDIDATE_BRANCH="codex/tool", reject=True)
        self.state["workers"]["lease"] = {"run_id": "lease", "task_id": "TOOL", "agent_id": "codex", "status": "running"}
        supervisor.save_runtime_state(self.config, self.state)
        self.call("reassign", "Codex", "Codex2", "Lease", actor="Supervisor",
                  reject=True, **self._continue_env(inv_snap))
        self.finish_lease()

        self.call("reassign", "Codex", "Codex2", "Continue after head change",
                  actor="Supervisor", **self._continue_env(inv_snap))
        self.assertEqual(self.task()["candidate_generation"], old_gen)
        self.assertTrue(self.dispatch())
        self.assertEqual(len(self.events()), len(events_after_decline) + 1)
        self.deliver.return_value.run_id = "r2"
        self.assertTrue(self.process())
        owner_env = {}
        apply_worker_unit_env(owner_env, self.config, "r2", self.deliver.call_args.args[0].metadata)
        self.git("commit", "--allow-empty", "-m", "New head fix", "-m", "LLM-Agent: Codex")
        sha2 = self.git("rev-parse", "HEAD")
        self.call("handoff", "Codex2", "Fresh candidate", actor="Codex",
                  CANDIDATE_SHA=sha2, CANDIDATE_BRANCH="codex/tool", PR_URL=self.ci["PR_URL"], **owner_env)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        rev_env = self.dispatch_env("r3", evidence=False)
        self.call("approve", "Fresh sha2 approved", actor="Codex2", REVIEWED_SHA=sha2, **rev_env)
        self.assertEqual(self.task()["status"], "integrating")
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)
        self.assertEqual(self.task()["acceptance_review_history"][0]["request_id"], req1["request_id"])

    def test_pending_failed_evidence_source_drift_retires_inflight_reviewer_without_author_dispatch(self):
        url9 = "https://github.com/example/project/actions/runs/7/job/9"
        for mode, expected_reason in (
            ("ci_url", "ci_observation_changed"),
            ("head_change", "candidate_head_changed"),
        ):
            with self.subTest(mode=mode):
                self.tearDown()
                self.setUp()
                drift = (
                    {**self.ci, "CI_RUN_URL": url9}
                    if mode == "ci_url"
                    else {**self.ci, "CANDIDATE_HEAD_SHA": self.product}
                )
                self.request(actor="Supervisor")
                self.deliver.return_value.pid = self.exited_pid()
                ev1 = self.dispatch_env("r1")
                self.deliver.return_value.pid = None
                supervisor.save_runtime_state(self.config, self.state)
                req1 = self.task()["acceptance_review_request"]
                events_before = list(self.events())

                self.call("reconcile-candidate", actor="Supervisor", **drift)
                task = self.task()
                self.assertEqual(task["acceptance_review_request"]["state"], "invalidated")
                self.assertEqual(task["acceptance_review_request"]["previous_state"], "pending")
                self.assertEqual(task["acceptance_review_request"]["invalidated_reason"], expected_reason)
                inv_snap = self._invalidated_snapshot()

                # In-flight reviewer cannot decline stale request and blocks reassign
                self.call("decline-acceptance-review", req1["request_id"], "Stale decline", actor="Codex2",
                          ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot), reject=True, **ev1)
                self.call("reassign", "Codex", "Codex2", "Blocked while r1 active", actor="Supervisor",
                          reject=True, **self._continue_env(inv_snap))

                # Poll retires r1; restart yields NO author dispatch
                self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
                self.restart()
                self.assertIsNone(self.decision())
                self.assertFalse(self.dispatch())
                self.assertEqual(self.events(), events_before)
                self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

                if mode == "ci_url":
                    # Fresh request-acceptance-review routes r2 while r1 stays rejected
                    snap9 = {**self.snapshot, "ci_run_url": url9}
                    self.call("request-acceptance-review", "Review /job/9", "r9", actor="Supervisor",
                              ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snap9))
                    ev2 = self.dispatch_env("r2")
                    req2 = self.task()["acceptance_review_request"]
                    self.call("decline-acceptance-review", req2["request_id"], "Old r1", actor="Codex2",
                              ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snap9), reject=True, **ev1)
                    self.call("decline-acceptance-review", req2["request_id"], "r2 findings", actor="Codex2",
                              ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snap9), **ev2)
                    self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
                    self.assertFalse(self.dispatch())
                else:
                    # Explicit continuation yields unique owner dispatch and fresh sha2 review
                    self.call("reassign", "Codex", "Codex2", "Continue after pending head drift",
                              actor="Supervisor", **self._continue_env(inv_snap))
                    self.assertTrue(self.dispatch())
                    self.assertEqual(len(self.events()), len(events_before) + 1)
                    self.assertEqual((self.events()[-1]["target_agent"], self.events()[-1]["reason"]),
                                     ("codex", "owned_in_progress_dispatch"))
                    self.deliver.return_value.run_id = "r2"
                    self.assertTrue(self.process())
                    owner_env = {}
                    apply_worker_unit_env(owner_env, self.config, "r2", self.deliver.call_args.args[0].metadata)
                    self.git("commit", "--allow-empty", "-m", "Pending head fix", "-m", "LLM-Agent: Codex")
                    sha2 = self.git("rev-parse", "HEAD")
                    self.call("handoff", "Codex2", "Fresh candidate", actor="Codex",
                              CANDIDATE_SHA=sha2, CANDIDATE_BRANCH="codex/tool", PR_URL=self.ci["PR_URL"], **owner_env)
                    self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
                    rev_env = self.dispatch_env("r3", evidence=False)
                    self.call("approve", "Fresh sha2 approved", actor="Codex2", REVIEWED_SHA=sha2, **rev_env)
                    self.assertEqual(self.task()["status"], "integrating")

    def test_review_restoration_then_failure_blocks_author_dispatch_and_duplicate_rerequest(self):
        req1, old_snap = self._decline_initial()
        events_after_decline = list(self.events())
        old_gen = self.task()["candidate_generation"]

        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "running"})
        restored = self.task()
        self.assertEqual(restored["status"], "review")
        self.assertNotIn("acceptance_review_request", restored)
        self.assertEqual(len(restored["acceptance_review_history"]), 1)
        self.assertEqual(self.decision().target_agent, "Codex2")

        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "failure"})
        failed = self.task()
        self.assertEqual(failed["status"], "in_progress")
        self.restart()
        self.assertFalse(self.dispatch(), "must not auto-dispatch author after restored review fails again")
        self.assertEqual(self.events(), events_after_decline)
        self.assertEqual(self.task()["candidate_generation"], old_gen)
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)
        self.assertEqual(self.task()["acceptance_review_request"]["state"], "invalidated")
        self.assertEqual(self.task()["acceptance_review_request"]["observation_seq"], 2)

        # Replay stays idempotent
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "failure"})
        self.assertEqual(self.task()["acceptance_review_request"]["observation_seq"], 2)
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

        # Exact already-declined snapshot cannot be re-requested
        self.request(actor="Supervisor", reject=True)

        # Old declined snapshot rejected; latest invalidated snapshot continues once
        inv_snap = self._invalidated_snapshot()
        self.call("reassign", "Codex", "Codex2", "Old declined snapshot", actor="Supervisor",
                  reject=True, **self._continue_env(old_snap))
        self.call("reassign", "Codex", "Codex2", "Continue after restored review failure",
                  actor="Supervisor", **self._continue_env(inv_snap))
        self.assertEqual(self.task()["candidate_generation"], old_gen)
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)
        self.assertEqual(self.task()["acceptance_review_history"][0]["request_id"], req1["request_id"])
        self.assertTrue(self.dispatch())
        self.assertEqual(len(self.events()), len(events_after_decline) + 1)
        self.assertEqual((self.events()[-1]["target_agent"], self.events()[-1]["reason"]),
                         ("codex", "owned_in_progress_dispatch"))
        self.deliver.return_value.run_id = "r2"
        self.assertTrue(self.process())
        owner_meta = self.deliver.call_args.args[0].metadata
        self.assertIsNone(owner_meta.get("dispatch_access"))
        owner_env = {}
        apply_worker_unit_env(owner_env, self.config, "r2", owner_meta)
        self.assertEqual(owner_env["ORCH_DISPATCH_ROLE"], "owner")
        self.assertEqual(owner_env["ORCH_DISPATCH_CANDIDATE_GENERATION"], old_gen)
        self.git("commit", "--allow-empty", "-m", "Fix after restored review failure", "-m", "LLM-Agent: Codex")
        sha2 = self.git("rev-parse", "HEAD")
        self.call("handoff", "Codex2", "Fresh candidate", actor="Codex",
                  CANDIDATE_SHA=sha2, CANDIDATE_BRANCH="codex/tool", PR_URL=self.ci["PR_URL"], **owner_env)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        rev_env = self.dispatch_env("r3", evidence=False)
        self.call("approve", "Fresh sha2 approved", actor="Codex2", REVIEWED_SHA=sha2, **rev_env)
        self.assertEqual(self.task()["status"], "integrating")
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

    def test_review_restoration_then_head_change_blocks_author_dispatch_until_explicit_continuation(self):
        req1, old_snap = self._decline_initial()
        events_after_decline = list(self.events())
        old_gen = self.task()["candidate_generation"]

        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "queued"})
        self.assertEqual(self.task()["status"], "review")
        self.assertNotIn("acceptance_review_request", self.task())
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_HEAD_SHA": self.product})
        self.restart()
        self.assertFalse(self.dispatch(), "must not auto-dispatch author after restored review changes head")
        self.assertEqual(self.events(), events_after_decline)
        self.assertEqual(self.task()["candidate_generation"], old_gen)
        self.assertEqual(self.task()["acceptance_review_request"]["state"], "invalidated")
        self.assertEqual(self.task()["acceptance_review_request"]["invalidated_reason"], "candidate_head_changed")
        self.assertEqual(self.task()["acceptance_review_request"]["observation_seq"], 2)
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

        inv_snap = self._invalidated_snapshot()
        self.call("reassign", "Codex", "Codex2", "Old declined snapshot", actor="Supervisor",
                  reject=True, **self._continue_env(old_snap))
        self.call("reassign", "Codex", "Codex2", "Continue after restored review head change",
                  actor="Supervisor", **self._continue_env(inv_snap))
        self.assertEqual(self.task()["candidate_generation"], old_gen)
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)
        self.assertEqual(self.task()["acceptance_review_history"][0]["request_id"], req1["request_id"])
        self.assertTrue(self.dispatch())
        self.assertEqual((self.events()[-1]["target_agent"], self.events()[-1]["reason"]),
                         ("codex", "owned_in_progress_dispatch"))
        self.deliver.return_value.run_id = "r2"
        self.assertTrue(self.process())
        owner_env = {}
        apply_worker_unit_env(owner_env, self.config, "r2", self.deliver.call_args.args[0].metadata)
        self.git("commit", "--allow-empty", "-m", "Fix after restored head change", "-m", "LLM-Agent: Codex")
        sha2 = self.git("rev-parse", "HEAD")
        self.call("handoff", "Codex2", "Fresh candidate", actor="Codex",
                  CANDIDATE_SHA=sha2, CANDIDATE_BRANCH="codex/tool", PR_URL=self.ci["PR_URL"], **owner_env)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        rev_env = self.dispatch_env("r3", evidence=False)
        self.call("approve", "Fresh sha2 approved", actor="Codex2", REVIEWED_SHA=sha2, **rev_env)
        self.assertEqual(self.task()["status"], "integrating")

    def test_review_restoration_then_closed_or_merge_conflict_blocks_author_dispatch(self):
        for ci_status in ("closed", "merge_conflict"):
            with self.subTest(ci_status=ci_status):
                self.tearDown()
                self.setUp()
                req1, old_snap = self._decline_initial()
                events_after_decline = list(self.events())
                old_gen = self.task()["candidate_generation"]

                self.call("reconcile-candidate", actor="Supervisor",
                          **{**self.ci, "CANDIDATE_CI_STATUS": "success", "CANDIDATE_FULL_CHECK_STATUS": "success"})
                self.assertEqual(self.task()["status"], "review")
                self.assertNotIn("acceptance_review_request", self.task())
                self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

                self.call("reconcile-candidate", actor="Supervisor",
                          **{**self.ci, "CANDIDATE_CI_STATUS": ci_status, "CI_RUN_URL": ""})
                self.restart()
                self.assertFalse(self.dispatch(), f"must not auto-dispatch author after restored review -> {ci_status}")
                self.assertEqual(self.events(), events_after_decline)
                self.assertEqual(self.task()["candidate_generation"], old_gen)
                self.assertIsNone(self.task()["candidate_review_handoff"])
                self.assertEqual(self.task()["acceptance_review_request"]["state"], "invalidated")
                self.assertIs(self.task()["acceptance_review_request"]["observed_handoff_current"], False)
                self.assertEqual(self.task()["acceptance_review_request"]["observation_seq"], 2)
                self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

                inv_snap = self._invalidated_snapshot()
                self.call("reassign", "Codex", "Codex2", "Old declined snapshot", actor="Supervisor",
                          reject=True, **self._continue_env(old_snap))
                self.call("reassign", "Codex", "Codex2", f"Continue after restored review -> {ci_status}",
                          actor="Supervisor", **self._continue_env(inv_snap))
                self.assertEqual(self.task()["candidate_generation"], old_gen)
                self.assertEqual(len(self.task()["acceptance_review_history"]), 1)
                self.assertEqual(self.task()["acceptance_review_history"][0]["request_id"], req1["request_id"])
                self.assertTrue(self.dispatch())
                self.assertEqual((self.events()[-1]["target_agent"], self.events()[-1]["reason"]),
                                 ("codex", "owned_in_progress_dispatch"))

    def test_review_restoration_duplicate_rerequest_rejected_but_new_failure_job_allowed(self):
        req1, _old_snap = self._decline_initial()
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "running"})
        self.assertEqual(self.task()["status"], "review")
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "failure"})
        self.assertEqual(self.task()["status"], "in_progress")
        # Exact declined /job/8 snapshot is rejected
        self.request(actor="Supervisor", reject=True)

        # A genuinely new failure job /job/9 can be requested, reviewed, declined, and continued
        url9 = "https://github.com/example/project/actions/runs/7/job/9"
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CI_RUN_URL": url9})
        self.restart()
        self.assertFalse(self.dispatch())
        self.request(actor="Supervisor", reject=True)
        snap9 = {**self.snapshot, "ci_run_url": url9}
        self.call("request-acceptance-review", "Review new failed job /job/9", "receipt-9", actor="Supervisor",
                  ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snap9))
        self.assertEqual(self.task()["acceptance_review_request"]["state"], "pending")
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)
        ev2 = self.dispatch_env("r2")
        req2 = self.task()["acceptance_review_request"]
        self.assertNotEqual(req2["request_id"], req1["request_id"])
        self.call("decline-acceptance-review", req2["request_id"], "Job 9 findings", actor="Codex2",
                  ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snap9), **ev2)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        self.assertFalse(self.dispatch())
        new_declined_snap = self._declined_snapshot()
        old_gen = self.task()["candidate_generation"]
        self.call("reassign", "Codex", "Codex2", "Continue after job 9 decline",
                  actor="Supervisor", **self._continue_env(new_declined_snap))
        self.assertEqual(self.task()["candidate_generation"], old_gen)
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)
        self.assertEqual(self.task()["acceptance_review_request"]["request_id"], req2["request_id"])
        self.submit_repair("repair")
        history = self.task()["acceptance_review_history"]
        self.assertEqual(len(history), 2)
        self.assertEqual([h["request_id"] for h in history], [req1["request_id"], req2["request_id"]])
        self.assertEqual((self.events()[-1]["target_agent"], self.events()[-1]["reason"]),
                         ("codex", "owned_in_progress_dispatch"))

    def test_review_restoration_multi_bounce_advances_observation_seq_monotonically(self):
        self._decline_initial()
        url9 = "https://github.com/example/project/actions/runs/7/job/9"
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CI_RUN_URL": url9})
        inv1 = self._invalidated_snapshot()
        self.assertEqual(inv1["observation_seq"], 1)

        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "running"})
        self.assertEqual(self.task()["status"], "review")
        self.assertNotIn("acceptance_review_request", self.task())

        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CI_RUN_URL": url9})
        inv2 = self._invalidated_snapshot()
        self.assertEqual(inv2["observation_seq"], 2)
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

        self.call("reassign", "Codex", "Codex2", "Stale seq 1", actor="Supervisor",
                  reject=True, **self._continue_env(inv1))
        self.call("reassign", "Codex", "Codex2", "Current seq 2", actor="Supervisor",
                  **self._continue_env(inv2))
        self.assertNotIn("settled_observation_seq", self.task()["acceptance_review_history"][0])
        self.submit_repair("repair")
        self.assertEqual(self.task()["acceptance_review_history"][0]["settled_observation_seq"], 2)

    def test_review_restoration_legitimate_success_approval_and_ordinary_ci_recovery(self):
        # 1. Legitimate review restoration after declined -> success -> approve -> merge -> acceptance
        self._decline_initial()
        self.call("reconcile-candidate", actor="Supervisor",
                  **{**self.ci, "CANDIDATE_CI_STATUS": "success", "CANDIDATE_FULL_CHECK_STATUS": "success"})
        self.assertEqual(self.task()["status"], "review")
        self.assertNotIn("acceptance_review_request", self.task())
        rev_env = self.dispatch_env("r2", evidence=False)
        self.assertEqual(rev_env["ORCH_DISPATCH_ROLE"], "reviewer")
        self.call("approve", "Independent approval after CI recovery", actor="Codex2", REVIEWED_SHA=self.sha, **rev_env)
        self.assertEqual(self.task()["status"], "integrating")
        self.assertTrue(self.task()["acceptance_review_history"][0].get("settled_at"))
        self.call("reconcile-candidate", actor="Supervisor",
                  **{**self.ci, "CANDIDATE_CI_STATUS": "success", "MERGE_SHA": self.sha})
        self.assertEqual(self.task()["status"], "acceptance")
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

    def test_ordinary_ci_recovery_without_failed_evidence_still_dispatches_author(self):
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "running"})
        self.assertEqual(self.task()["status"], "review")
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "failure"})
        self.assertEqual(self.task()["status"], "in_progress")
        self.restart()
        self.assertTrue(self.dispatch())
        self.assertEqual((self.events()[-1]["target_agent"], self.events()[-1]["reason"]),
                         ("codex", "owned_in_progress_dispatch"))

    def test_restored_review_worker_system_block_resumes_only_via_bound_supervisor_handoff(self):
        from control_plane.domain.dispatch_policy import failed_evidence_continuation_snapshot

        req1, old_snap = self._decline_initial()
        events_after_decline = list(self.events())
        old_gen = self.task()["candidate_generation"]

        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "running"})
        self.assertEqual(self.task()["status"], "review")
        self.dispatch_env("r2", evidence=False)
        events_before_block = list(self.events())
        self.assertTrue(supervisor.apply_worker_reported_block(
            self.config, self.state["workers"]["r2"], {"blocker": "Review requires a policy decision"}
        ))

        # Before poll_workers retires r2, active lease must reject resume-blocked.
        supervisor.save_runtime_state(self.config, self.state)
        inv_snap = failed_evidence_continuation_snapshot(self.task(), allowed_statuses=("blocked",))
        self.assertIsNotNone(inv_snap)
        self.call("resume-blocked", "in_progress", "Blocked while r2 active", actor="Supervisor",
                  reject=True, **self._continue_env(inv_snap))

        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        self.restart()
        task = self.task()
        self.assertEqual(task["status"], "blocked")
        self.assertEqual(task["waiting_for"], "Codex2")
        self.assertEqual(self.board().get("blockers") or [], [])
        req = task["acceptance_review_request"]
        self.assertEqual(req["state"], "invalidated")
        self.assertEqual(req["observation_seq"], 2)
        self.assertEqual(req["system_block_source"], "worker_result_recovery")
        self.assertEqual(req["system_block_run_id"], "r2")

        # Without explicit resume, replay/restart never dispatch.
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "running"})
        self.restart()
        self.assertIsNone(self.decision())
        self.assertFalse(self.dispatch())
        self.assertEqual(self.events(), events_before_block)

        # Reject unbound resume, old declined snapshot, reassign, and owner/reviewer bypasses.
        self.call("resume-blocked", "in_progress", "Unbound", actor="Supervisor", reject=True)
        self.call("resume-blocked", "in_progress", "Old declined snap", actor="Supervisor",
                  reject=True, **self._continue_env(old_snap))
        self.call("reassign", "Codex", "Codex2", "Reassign while blocked", actor="Supervisor",
                  reject=True, **self._continue_env(inv_snap))
        self.call("start", "Bypass start", actor="Codex", reject=True)
        self.call("handoff", "Codex2", "Bypass handoff", actor="Codex",
                  CANDIDATE_SHA=self.sha, CANDIDATE_BRANCH="codex/tool", reject=True)
        self.call("reopen", "Bypass reopen", actor="Codex2", reject=True)

        # Manual pause, pending approval, active lease, unrelated blocker, and manual_hold block resume.
        self.state["dispatch_pauses"] = [{"task_id": "TOOL", "kind": "manual"}]
        supervisor.save_runtime_state(self.config, self.state)
        self.call("resume-blocked", "in_progress", "Paused", actor="Supervisor",
                  reject=True, **self._continue_env(inv_snap))
        self.state["dispatch_pauses"] = []
        approvals = Path(self.config["paths"]["approval_queue"])
        approvals.write_text(json.dumps({"pending": [{"task_id": "TOOL", "status": "pending"}]}))
        supervisor.save_runtime_state(self.config, self.state)
        self.call("resume-blocked", "in_progress", "Approval", actor="Supervisor",
                  reject=True, **self._continue_env(inv_snap))
        approvals.write_text("{}")
        self.state["workers"]["lease"] = {"run_id": "lease", "task_id": "TOOL", "agent_id": "codex", "status": "running"}
        supervisor.save_runtime_state(self.config, self.state)
        self.call("resume-blocked", "in_progress", "Lease", actor="Supervisor",
                  reject=True, **self._continue_env(inv_snap))
        self.finish_lease()

        before_board = self.board()
        for mutate in (
            lambda b: b["tasks"][0].__setitem__("manual_hold", True),
            lambda b: b.__setitem__("blockers", [
                {"task_id": "TOOL", "owner": "Codex", "waiting_for": "Claude", "status": "open"}
            ]),
        ):
            mutated = json.loads(json.dumps(before_board))
            mutate(mutated)
            self.path.write_text(json.dumps(mutated))
            self.call("resume-blocked", "in_progress", "Blocked by hold", actor="Supervisor",
                      reject=True, **self._continue_env(inv_snap))
        self.path.write_text(json.dumps(before_board))

        # Supervisor resumes the owner once, retaining the old ruling through repair.
        self.call("resume-blocked", "in_progress", "Hold resolved; continue repair",
                  actor="Supervisor", **self._continue_env(inv_snap))
        after = self.task()
        self.assertEqual(after["status"], "in_progress")
        self.assertNotIn("waiting_for", after)
        self.assertEqual(after["candidate_generation"], old_gen)
        self.assertEqual(len(after["acceptance_review_history"]), 1)
        self.assertEqual(after["acceptance_review_history"][0]["request_id"], req1["request_id"])
        self.assertEqual(after["acceptance_review_history"], before_board["tasks"][0]["acceptance_review_history"])
        self.assertEqual(after["acceptance_review_request"], before_board["tasks"][0]["acceptance_review_request"])

        # Replay of resume-blocked and reassign rejected.
        self.call("resume-blocked", "in_progress", "Replay", actor="Supervisor",
                  reject=True, **self._continue_env(inv_snap))
        self.call("reassign", "Codex", "Codex2", "Replay reassign", actor="Supervisor",
                  reject=True, **self._continue_env(inv_snap))

        self.assertTrue(self.dispatch())
        self.assertEqual(len(self.events()), len(events_before_block) + 1)
        self.assertEqual((self.events()[-1]["target_agent"], self.events()[-1]["reason"]),
                         ("codex", "owned_in_progress_dispatch"))
        self.restart()
        self.assertFalse(self.dispatch())

        self.deliver.return_value.run_id = "r3"
        self.assertTrue(self.process())
        owner_env = {}
        apply_worker_unit_env(owner_env, self.config, "r3", self.deliver.call_args.args[0].metadata)
        self.git("commit", "--allow-empty", "-m", "Repair after policy hold", "-m", "LLM-Agent: Codex")
        sha2 = self.git("rev-parse", "HEAD")
        self.call("handoff", "Codex2", "Fresh candidate", actor="Codex",
                  CANDIDATE_SHA=sha2, CANDIDATE_BRANCH="codex/tool", PR_URL=self.ci["PR_URL"], **owner_env)
        self.assertTrue(supervisor.poll_workers(self.config, self.state, provider_report={}))
        self.assertNotEqual(self.task()["candidate_generation"], old_gen)
        archived = self.task()["acceptance_review_history"][0]
        self.assertEqual(archived["settled_system_block_run_id"], "r2")
        self.assertEqual(archived["settled_observation_seq"], 2)
        rev_env = self.dispatch_env("r4", evidence=False)
        self.call("approve", "Old sha rejected", actor="Codex2", REVIEWED_SHA=self.sha, reject=True, **rev_env)
        self.call("approve", "Fresh sha2 approved", actor="Codex2", REVIEWED_SHA=sha2, **rev_env)
        self.assertEqual(self.task()["status"], "integrating")
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

    def test_restored_review_system_block_negative_sources_and_manual_wait(self):
        from control_plane.domain.dispatch_policy import failed_evidence_continuation_snapshot

        # 1. Non-worker Supervisor system-block -> waiting_for=None, no dispatch, no continuation snapshot
        self._decline_initial()
        events_after_decline = list(self.events())
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "running"})
        self.call("system-block", "Manual hold", actor="Supervisor")
        task = self.task()
        self.assertEqual(task["status"], "blocked")
        self.assertIsNone(task.get("waiting_for"))
        self.assertIsNone(failed_evidence_continuation_snapshot(task, allowed_statuses=("blocked",)))
        self.assertFalse(self.dispatch())
        self.assertEqual(self.events(), events_after_decline)
        self.call("resume-blocked", "in_progress", "Cannot resume", actor="Supervisor", reject=True)

        # 2. Stale/owner worker apply_worker_reported_block rejected, board unchanged
        self.tearDown()
        self.setUp()
        self._decline_initial()
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "running"})
        before = self.board()
        stale_worker = {
            "run_id": "stale-owner",
            "task_id": "TOOL",
            "request_snapshot": {"metadata": {
                "dispatch_task_id": "TOOL",
                "dispatch_role": "owner",
                "dispatch_agent": "Codex",
                "dispatch_candidate_sha": self.sha,
                "dispatch_candidate_generation": "stale-gen",
            }},
        }
        self.assertFalse(supervisor.apply_worker_reported_block(
            self.config, stale_worker, {"blocker": "Stale owner block"}
        ))
        self.assertEqual(self.board(), before)

        # 3. Pre-existing manual waiting_for is never overwritten by reviewer system-block
        self.dispatch_env("r2", evidence=False)
        manual = self.board()
        manual["tasks"][0]["waiting_for"] = "Claude"
        self.path.write_text(json.dumps(manual))
        self.assertFalse(supervisor.apply_worker_reported_block(
            self.config, self.state["workers"]["r2"], {"blocker": "Policy block on manual wait"}
        ))
        self.assertEqual(self.board(), manual)
        self.assertFalse(self.dispatch())


class ProcessQueueDispatchGuardTests(EvidenceOutputIsolation, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "status_field": "status",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
            },
            "ready_dispatcher": {},
            "agents": {
                "codex": {
                    "id": "codex",
                    "name": "Codex",
                    "display_name": "Codex",
                    "provider": "codex",
                    "adapter": "codex",
                }
            },
            "providers": {
                "codex": {
                    "delivery_mode": "codex",
                }
            },
        }
        self.provider_report: dict[str, object] = {}

    def test_build_request_uses_provider_model_preference_for_qwen_agent(self) -> None:
        config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
            },
            "agents": {
                "qwen": {
                    "id": "qwen",
                    "display_name": "Qwen",
                    "provider": "qwen",
                    "adapter": "qwen",
                }
            },
            "providers": {
                "qwen": {
                    "delivery_mode": "qwen",
                    "model_preference": {
                        "qwen": "qwen3-coder-plus",
                    },
                }
            },
        }

        request = supervisor.build_request(
            config,
            {
                "target_agent": "qwen",
                "message": "wake",
            },
        )

        self.assertEqual(request.agent_id, "qwen")
        self.assertEqual(request.provider, "qwen")
        self.assertEqual(request.metadata["model_preference"], "qwen3-coder-plus")

    def test_skips_stale_owned_dispatch_event_after_task_completion(self) -> None:
        queued_task = {
            "id": "BUS-VAL-001",
            "status": "in_progress",
            "owner": "Codex",
            "reviewer": "Gemini",
            "depends_on": [],
            "last_update": "2026-04-05T11:45:16Z",
        }
        queued_event = supervisor.build_dispatch_event(
            queued_task,
            "Codex",
            "owned_in_progress_dispatch",
            {"BUS-VAL-001": queued_task},
        )
        queue_payload = {
            "event_id": "evt-stale",
            "event_key": queued_event["key"],
            "task_id": "BUS-VAL-001",
            "target_agent": "codex",
            "target_display_name": "Codex",
            "reason": "owned_in_progress_dispatch",
            "message": "wake",
        }
        state = {"queue": {"events": {}}, "workers": {}}
        current_status = {
            "tasks": [
                {
                    **queued_task,
                    "status": "done",
                    "last_update": "2026-04-05T12:00:00Z",
                }
            ]
        }

        with (
            mock.patch.object(supervisor, "load_event_queue", return_value=[queue_payload]),
            mock.patch.object(supervisor, "load_status", return_value=current_status),
            mock.patch.object(supervisor, "start_worker_for_request", side_effect=AssertionError("stale event should not start a worker")),
            mock.patch.object(supervisor, "write_activity_log") as write_activity_log,
        ):
            changed = supervisor.process_queue(self.config, state, self.provider_report)

        self.assertTrue(changed)
        record = state["queue"]["events"]["evt-stale"]
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["skip_reason"], "stale_dispatch_event")

    def test_marks_event_without_message_manual_pending_without_crashing(self) -> None:
        task = {
            "id": "BUS-VAL-MALFORMED-001",
            "status": "in_progress",
            "owner": "Codex",
            "reviewer": "Gemini",
            "depends_on": [],
            "last_update": "2026-04-05T11:45:16Z",
        }
        queue_payload = {
            "event_id": "evt-missing-message",
            "task_id": task["id"],
            "target_agent": "codex",
            "target_display_name": "Codex",
            "reason": "owned_in_progress_dispatch",
        }
        state = {"queue": {"events": {}}, "workers": {}}

        with (
            mock.patch.object(supervisor, "load_event_queue", return_value=[queue_payload]),
            mock.patch.object(supervisor, "load_status", return_value={"tasks": [task]}),
            mock.patch.object(
                supervisor,
                "start_worker_for_request",
                side_effect=AssertionError("malformed event must not start a worker"),
            ),
            mock.patch.object(supervisor, "write_activity_log") as write_activity_log,
        ):
            changed = supervisor.process_queue(self.config, state, self.provider_report)

        self.assertTrue(changed)
        record = state["queue"]["events"]["evt-missing-message"]
        self.assertEqual(record["status"], "manual_pending")
        self.assertEqual(record["error"], "invalid_queue_event_missing_message")
        write_activity_log.assert_called_once()

    def test_skips_queued_dispatch_when_task_is_integrating(self) -> None:
        task = {
            "id": "BUS-VAL-CI-001",
            "status": "integrating",
            "owner": "Codex",
            "reviewer": "Gemini",
            "depends_on": [],
            "ci_status": "pending",
            "pr_url": "https://github.com/example/repo/pull/1",
            "last_update": "2026-04-05T11:45:16Z",
        }
        queued_event = supervisor.build_dispatch_event(
            task,
            "Codex",
            "owned_in_progress_dispatch",
            {"BUS-VAL-CI-001": task},
        )
        queue_payload = {
            "event_id": "evt-ci-pending",
            "event_key": queued_event["key"],
            "task_id": "BUS-VAL-CI-001",
            "target_agent": "codex",
            "target_display_name": "Codex",
            "reason": "owned_in_progress_dispatch",
            "message": "wake",
        }
        state = {"queue": {"events": {}}, "workers": {}}

        with (
            mock.patch.object(supervisor, "load_event_queue", return_value=[queue_payload]),
            mock.patch.object(supervisor, "load_status", return_value={"tasks": [task]}),
            mock.patch.object(
                supervisor,
                "start_worker_for_request",
                side_effect=AssertionError("Integrating task should not start a worker"),
            ),
            mock.patch.object(supervisor, "write_activity_log"),
        ):
            changed = supervisor.process_queue(self.config, state, self.provider_report)

        self.assertTrue(changed)
        record = state["queue"]["events"]["evt-ci-pending"]
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["skip_reason"], "stale_dispatch_event")

    def test_chair_does_not_dispatch_evidence_only_integration(self) -> None:
        task = {
            "id": "BUS-VAL-CI-002",
            "status": "integrating",
            "owner": "Codex",
            "reviewer": "Gemini",
            "depends_on": [],
            "ci_status": "pending",
        }

        self.assertIsNone(
            supervisor.chair_dispatch_action_reason(
                self.config,
                task,
                {"BUS-VAL-CI-002": task},
            )
        )

    def test_proactive_claim_does_not_reassign_evidence_only_integration(self) -> None:
        task = {
            "id": "BUS-VAL-CI-003",
            "status": "integrating",
            "owner": "Codex",
            "reviewer": "Gemini",
            "depends_on": [],
            "ci_status": "pending",
        }

        plan = supervisor.proactive_claim_plan_for_idle_agent(
            self.config,
            task=task,
            task_map={"BUS-VAL-CI-003": task},
            idle_agent_name="Gemini",
            idle_agent_names=["Gemini"],
            agent_loads={"Codex": [1], "Gemini": []},
            helper_settings={
                "enabled": True,
                "task_statuses": ["integrating"],
                "availability_first": True,
                "allow_any_idle_lane": True,
            },
        )

        self.assertIsNone(plan)

    def test_build_request_uses_task_brief_context_for_execution_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            status_path = tmp / "ai-status.json"
            status_path.write_text(
                json.dumps(
                    {
                        "tasks": [
                            {
                                "id": "BUS-VAL-002",
                                "title": "Execution review",
                                "status": "review",
                                "owner": "Claude",
                                "reviewer": "Qwen",
                                "artifacts": ["docs/example.md"],
                                "next": "Review the execution slice.",
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            config = {
                "paths": {
                    "status_file": str(status_path),
                    "task_briefs_dir": str(tmp / "task-briefs"),
                },
                "schema": {
                    "tasks_path": "tasks",
                    "task_id_field": "id",
                    "status_field": "status",
                    "assignee_field": "owner",
                    "reviewer_field": "reviewer",
                },
                "agents": {
                    "qwen": {
                        "id": "qwen",
                        "display_name": "Qwen",
                        "provider": "qwen",
                        "adapter": "qwen",
                    }
                },
                "providers": {"qwen": {"delivery_mode": "qwen"}},
            }

            request = supervisor.build_request(
                config,
                {
                    "target_agent": "qwen",
                    "message": "wake",
                    "task_id": "BUS-VAL-002",
                    "metadata": {
                        "mode": "execution",
                        "task": {
                            "id": "BUS-VAL-002",
                            "status": "review",
                            "owner": "Claude",
                            "reviewer": "Qwen",
                            "artifacts": ["docs/example.md"],
                        },
                    },
                },
            )

            self.assertIn(str(tmp / "task-briefs" / "BUS-VAL-002.md"), request.context_files)
            self.assertNotIn("current-work.md", request.context_files)
            self.assertNotIn("ai-activity-log.jsonl", request.context_files)
            self.assertNotIn("tools/development-orchestrator/dashboard/index.html", request.context_files)

    def test_dispatch_ready_tasks_accepts_backlog_as_owned_ready(self) -> None:
        state = {"queue": {"events": {}}, "workers": {}, "seen_event_keys": {}}
        status = {
            "tasks": [
                {
                    "id": "BUS-VAL-003",
                    "status": "backlog",
                    "owner": "Codex",
                    "reviewer": "",
                    "depends_on": [],
                    "artifacts": ["docs/example.md"],
                }
            ]
        }

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as queue_delivery_event,
        ):
            changed = supervisor.dispatch_ready_tasks(self.config, state)

        self.assertTrue(changed)
        queue_delivery_event.assert_called_once()
        event = queue_delivery_event.call_args.args[1]
        self.assertEqual(event["reason"], "owned_ready_dispatch")
        self.assertEqual(event["task_id"], "BUS-VAL-003")

    def test_dispatcher_honors_codex2_lane_capacity_override(self) -> None:
        config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "status_field": "status",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
            },
            "ready_dispatcher": {
                "max_tasks_per_agent": 1,
                "max_tasks_per_agent_by_lane": {"codex2": 3},
                "max_dispatches_per_tick": 4,
            },
            "agents": {
                "codex2": {
                    "id": "codex2",
                    "display_name": "Codex2",
                    "provider": "codex2",
                    "adapter": "codex",
                }
            },
            "providers": {"codex2": {"delivery_mode": "codex"}},
        }
        state = {
            "queue": {"events": {}},
            "workers": {
                "run-active": {
                    "run_id": "run-active",
                    "task_id": "CODEX2-ACTIVE",
                    "agent_id": "codex2",
                    "provider": "codex2",
                    "status": "running",
                    "request_snapshot": {"reason": "owned_in_progress_dispatch"},
                }
            },
            "seen_event_keys": {},
        }
        status = {
            "tasks": [
                {"id": "CODEX2-ACTIVE", "status": "in_progress", "owner": "Codex2", "reviewer": "Codex", "depends_on": []},
                {"id": "CODEX2-NEXT-1", "status": "todo", "owner": "Codex2", "reviewer": "Codex", "depends_on": []},
                {"id": "CODEX2-NEXT-2", "status": "todo", "owner": "Codex2", "reviewer": "Codex", "depends_on": []},
                {"id": "CODEX2-NEXT-3", "status": "todo", "owner": "Codex2", "reviewer": "Codex", "depends_on": []},
            ]
        }

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as queue_delivery_event,
        ):
            changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})

        self.assertTrue(changed)
        queued_task_ids = [call.args[1]["task_id"] for call in queue_delivery_event.call_args_list]
        self.assertEqual(queued_task_ids, ["CODEX2-NEXT-1", "CODEX2-NEXT-2"])

    def test_lane_capacity_override_zero_disables_lane(self) -> None:
        settings = {
            "max_tasks_per_agent": 4,
            "max_tasks_per_agent_by_lane": {"gemini": 0},
        }

        self.assertEqual(supervisor.max_tasks_per_agent_for_lane(settings, "Gemini"), 0)

    def test_first_viable_agent_skips_disabled_lane(self) -> None:
        config = {
            "ready_dispatcher": {
                "max_tasks_per_agent": 2,
                "max_tasks_per_agent_by_lane": {"gemini": 0, "codex": 2},
            },
            "agents": {
                "gemini": {"display_name": "Gemini", "provider": "gemini"},
                "codex": {"display_name": "Codex", "provider": "codex"},
            },
        }

        result = supervisor.first_viable_agent(
            config,
            ["Gemini", "Codex"],
            exclude=set(),
        )

        self.assertEqual(result, "Codex")

    def test_dispatcher_round_robins_ready_reviews_across_lanes(self) -> None:
        config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "status_field": "status",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
            },
            "ready_dispatcher": {
                "max_tasks_per_agent": 1,
                "max_tasks_per_agent_by_lane": {"claude": 5, "claude2": 3},
                "max_dispatches_per_tick": 2,
            },
            "agents": {
                "claude": {
                    "id": "claude",
                    "display_name": "Claude",
                    "provider": "claude",
                },
                "claude2": {
                    "id": "claude2",
                    "display_name": "Claude2",
                    "provider": "claude2",
                },
            },
            "providers": {},
        }
        state = {"queue": {"events": {}}, "workers": {}, "seen_event_keys": {}}
        status = {
            "tasks": [
                {"id": "CLAUDE-REV-1", "status": "review", "owner": "Codex", "reviewer": "Claude", "depends_on": []},
                {"id": "CLAUDE-REV-2", "status": "review", "owner": "Codex", "reviewer": "Claude", "depends_on": []},
                {"id": "CLAUDE2-REV-1", "status": "review", "owner": "Codex", "reviewer": "Claude2", "depends_on": []},
                {"id": "CLAUDE2-REV-2", "status": "review", "owner": "Codex", "reviewer": "Claude2", "depends_on": []},
            ]
        }

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as queue_delivery_event,
        ):
            changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})

        self.assertTrue(changed)
        queued = [(call.args[1]["task_id"], call.args[1]["target_agent"]) for call in queue_delivery_event.call_args_list]
        self.assertEqual(
            queued,
            [("CLAUDE-REV-1", "Claude"), ("CLAUDE2-REV-1", "Claude2")],
        )

    def test_dispatcher_returns_to_first_lane_after_each_ready_lane_gets_one(self) -> None:
        config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "status_field": "status",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
            },
            "ready_dispatcher": {
                "max_tasks_per_agent": 1,
                "max_tasks_per_agent_by_lane": {"claude": 5, "claude2": 3},
                "max_dispatches_per_tick": 3,
            },
            "agents": {
                "claude": {
                    "id": "claude",
                    "display_name": "Claude",
                    "provider": "claude",
                },
                "claude2": {
                    "id": "claude2",
                    "display_name": "Claude2",
                    "provider": "claude2",
                },
            },
            "providers": {},
        }
        state = {"queue": {"events": {}}, "workers": {}, "seen_event_keys": {}}
        status = {
            "tasks": [
                {"id": "CLAUDE-REV-1", "status": "review", "owner": "Codex", "reviewer": "Claude", "depends_on": []},
                {"id": "CLAUDE-REV-2", "status": "review", "owner": "Codex", "reviewer": "Claude", "depends_on": []},
                {"id": "CLAUDE2-REV-1", "status": "review", "owner": "Codex", "reviewer": "Claude2", "depends_on": []},
            ]
        }

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as queue_delivery_event,
        ):
            changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})

        self.assertTrue(changed)
        queued = [(call.args[1]["task_id"], call.args[1]["target_agent"]) for call in queue_delivery_event.call_args_list]
        self.assertEqual(
            queued,
            [("CLAUDE-REV-1", "Claude"), ("CLAUDE2-REV-1", "Claude2"), ("CLAUDE-REV-2", "Claude")],
        )

    def test_dispatcher_rotates_start_lane_across_ticks(self) -> None:
        config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "status_field": "status",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
            },
            "ready_dispatcher": {
                "max_tasks_per_agent": 1,
                "max_tasks_per_agent_by_lane": {"claude": 5, "claude2": 3, "codex": 3, "codex2": 3},
                "max_dispatches_per_tick": 2,
            },
            "agents": {
                "claude": {"id": "claude", "display_name": "Claude", "provider": "claude"},
                "claude2": {"id": "claude2", "display_name": "Claude2", "provider": "claude2"},
                "codex": {"id": "codex", "display_name": "Codex", "provider": "codex"},
                "codex2": {"id": "codex2", "display_name": "Codex2", "provider": "codex2"},
            },
            "providers": {},
        }
        status = {
            "tasks": [
                {"id": "CLAUDE-REV-1", "status": "review", "owner": "Ops", "reviewer": "Claude", "depends_on": []},
                {"id": "CLAUDE2-REV-1", "status": "review", "owner": "Ops", "reviewer": "Claude2", "depends_on": []},
                {"id": "CODEX-REV-1", "status": "review", "owner": "Ops", "reviewer": "Codex", "depends_on": []},
                {"id": "CODEX2-REV-1", "status": "review", "owner": "Ops", "reviewer": "Codex2", "depends_on": []},
            ]
        }
        first_state = {"queue": {"events": {}}, "workers": {}, "seen_event_keys": {}, "ready_dispatcher": {}}

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as first_queue_delivery_event,
        ):
            changed = supervisor.dispatch_ready_tasks(config, first_state, provider_report={})

        self.assertTrue(changed)
        first_queued = [
            (call.args[1]["task_id"], call.args[1]["target_agent"]) for call in first_queue_delivery_event.call_args_list
        ]
        self.assertEqual(
            first_queued,
            [("CLAUDE-REV-1", "Claude"), ("CLAUDE2-REV-1", "Claude2")],
        )
        self.assertEqual(first_state["ready_dispatcher"]["next_agent_cursor"], 2)

        second_state = {
            "queue": {"events": {}},
            "workers": {},
            "seen_event_keys": {},
            "ready_dispatcher": {"next_agent_cursor": first_state["ready_dispatcher"]["next_agent_cursor"]},
        }
        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as second_queue_delivery_event,
        ):
            changed = supervisor.dispatch_ready_tasks(config, second_state, provider_report={})

        self.assertTrue(changed)
        second_queued = [
            (call.args[1]["task_id"], call.args[1]["target_agent"]) for call in second_queue_delivery_event.call_args_list
        ]
        self.assertEqual(
            second_queued,
            [("CODEX-REV-1", "Codex"), ("CODEX2-REV-1", "Codex2")],
        )

    def test_outstanding_delivery_counts_skip_events_with_active_workers(self) -> None:
        config = {
            "ready_dispatcher": {
                "active_worker_statuses": ["running", "manual_pending"],
            }
        }
        state = {
            "queue": {
                "events": {
                    "evt-active": {"status": "started"},
                    "evt-pending": {"status": "queued"},
                }
            },
            "workers": {
                "run-active": {
                    "queue_event_id": "evt-active",
                    "agent_id": "codex2",
                    "task_id": "CODEX2-ACTIVE",
                    "status": "running",
                }
            },
        }
        events = [
            {
                "event_id": "evt-active",
                "event_key": "dispatcher:Codex2:CODEX2-ACTIVE",
                "target_agent": "codex2",
                "task_id": "CODEX2-ACTIVE",
            },
            {
                "event_id": "evt-pending",
                "event_key": "dispatcher:Codex2:CODEX2-PENDING",
                "target_agent": "codex2",
                "task_id": "CODEX2-PENDING",
            },
        ]

        with mock.patch.object(supervisor, "load_event_queue", return_value=events):
            agents, task_agents, event_keys = supervisor.outstanding_delivery_indexes(config, state)
            counts = supervisor.outstanding_delivery_agent_counts(config, state)

        self.assertEqual(agents, {"codex2"})
        self.assertEqual(task_agents, {("CODEX2-PENDING", "codex2")})
        self.assertEqual(event_keys, {"dispatcher:Codex2:CODEX2-PENDING"})
        self.assertEqual(counts, {"codex2": 1})

    def test_dispatcher_does_not_double_count_started_events_against_lane_capacity(self) -> None:
        config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "status_field": "status",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
            },
            "ready_dispatcher": {
                "max_tasks_per_agent": 1,
                "max_tasks_per_agent_by_lane": {"codex2": 3},
                "max_dispatches_per_tick": 4,
            },
            "agents": {
                "codex2": {
                    "id": "codex2",
                    "display_name": "Codex2",
                    "provider": "codex2",
                    "adapter": "codex",
                }
            },
            "providers": {"codex2": {"delivery_mode": "codex"}},
        }
        active_task = {"id": "CODEX2-ACTIVE", "status": "in_progress", "owner": "Codex2", "reviewer": "Codex", "depends_on": []}
        active_event = supervisor.build_dispatch_event(
            active_task,
            "Codex2",
            "owned_in_progress_dispatch",
            {"CODEX2-ACTIVE": active_task},
        )
        active_event["event_id"] = "evt-active"
        state = {
            "queue": {"events": {"evt-active": {"status": "started", "run_id": "run-active"}}},
            "workers": {
                "run-active": {
                    "run_id": "run-active",
                    "queue_event_id": "evt-active",
                    "task_id": "CODEX2-ACTIVE",
                    "agent_id": "codex2",
                    "provider": "codex2",
                    "status": "running",
                    "request_snapshot": {"reason": "owned_in_progress_dispatch"},
                }
            },
            "seen_event_keys": {},
        }
        status = {
            "tasks": [
                active_task,
                {"id": "CODEX2-NEXT-1", "status": "todo", "owner": "Codex2", "reviewer": "Codex", "depends_on": []},
                {"id": "CODEX2-NEXT-2", "status": "todo", "owner": "Codex2", "reviewer": "Codex", "depends_on": []},
                {"id": "CODEX2-NEXT-3", "status": "todo", "owner": "Codex2", "reviewer": "Codex", "depends_on": []},
            ]
        }

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[active_event]),
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as queue_delivery_event,
        ):
            changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})

        self.assertTrue(changed)
        queued_task_ids = [call.args[1]["task_id"] for call in queue_delivery_event.call_args_list]
        self.assertEqual(queued_task_ids, ["CODEX2-NEXT-1", "CODEX2-NEXT-2"])

    def test_prune_completed_dispatch_pauses_removes_done_task_entries(self) -> None:
        state = {
            "dispatch_pauses": [
                {"task_id": "DONE-1", "worker_run_id": "run-1"},
                {"task_id": "ACTIVE-1", "worker_run_id": "run-2"},
            ]
        }
        status = {
            "tasks": [
                {"id": "DONE-1", "status": "done"},
                {"id": "ACTIVE-1", "status": "review"},
            ]
        }

        changed = supervisor.prune_completed_dispatch_pauses(state, status)

        self.assertTrue(changed)
        self.assertEqual(state["dispatch_pauses"], [{"task_id": "ACTIVE-1", "worker_run_id": "run-2"}])

    def test_prune_completed_dispatch_pauses_removes_stale_entries_when_task_has_active_worker(self) -> None:
        state = {
            "dispatch_pauses": [
                {"task_id": "ACTIVE-1", "worker_run_id": "run-1"},
                {"task_id": "PAUSED-1", "worker_run_id": "run-2"},
            ],
            "workers": {
                "live-1": {"task_id": "ACTIVE-1", "status": "running"},
            },
        }
        status = {
            "tasks": [
                {"id": "ACTIVE-1", "status": "in_progress"},
                {"id": "PAUSED-1", "status": "backlog"},
            ]
        }

        changed = supervisor.prune_completed_dispatch_pauses(state, status)

        self.assertTrue(changed)
        self.assertEqual(state["dispatch_pauses"], [{"task_id": "PAUSED-1", "worker_run_id": "run-2"}])

    def test_prune_completed_dispatch_pauses_removes_entries_for_tasks_updated_after_pause(self) -> None:
        state = {
            "dispatch_pauses": [
                {"task_id": "REASSIGNED-1", "worker_run_id": "run-1", "paused_at": "2026-04-19T16:03:02Z"},
                {"task_id": "CURRENT-1", "worker_run_id": "run-2", "paused_at": "2026-04-19T16:10:43Z"},
            ],
            "workers": {},
        }
        status = {
            "tasks": [
                {"id": "REASSIGNED-1", "status": "backlog", "last_update": "2026-04-19T16:10:27Z"},
                {"id": "CURRENT-1", "status": "backlog", "last_update": "2026-04-19T16:10:35Z"},
            ]
        }

        changed = supervisor.prune_completed_dispatch_pauses(state, status)

        self.assertTrue(changed)
        self.assertEqual(state["dispatch_pauses"], [{"task_id": "CURRENT-1", "worker_run_id": "run-2", "paused_at": "2026-04-19T16:10:43Z"}])

    def test_prune_completed_dispatch_pauses_removes_recovered_taskless_auth_pause(self) -> None:
        state = {
            "provider_pauses": {
                "gemini": {
                    "kind": "quota",
                    "reason": "quota exhausted",
                    "paused_at": "2026-05-17T13:51:45Z",
                    "resume_at": 9999999999,
                }
            },
            "dispatch_pauses": [
                {
                    "provider": "codex",
                    "task_id": None,
                    "worker_run_id": "codex-stale-auth",
                    "failure_kind": "auth",
                    "summary": "auth: archived log context mentioned token_invalidated",
                    "paused_at": "2026-05-17T15:27:57Z",
                },
                {
                    "provider": "gemini",
                    "task_id": None,
                    "worker_run_id": "gemini-quota",
                    "failure_kind": "quota/terminal",
                    "summary": "quota/terminal: reason: 'QUOTA_EXHAUSTED'",
                    "paused_at": "2026-05-17T13:51:45Z",
                },
            ],
            "workers": {},
        }
        provider_report = {
            "providers": {"codex": {"auth_ready": True}, "gemini": {"auth_ready": True}},
            "agent_adapters": {"codex": {"supported": True}, "gemini": {"supported": True}},
        }

        changed = supervisor.prune_completed_dispatch_pauses(
            state,
            {"tasks": []},
            config=self.config,
            provider_report=provider_report,
        )

        self.assertTrue(changed)
        self.assertEqual(
            state["dispatch_pauses"],
            [
                {
                    "provider": "gemini",
                    "task_id": None,
                    "worker_run_id": "gemini-quota",
                    "failure_kind": "quota/terminal",
                    "summary": "quota/terminal: reason: 'QUOTA_EXHAUSTED'",
                    "paused_at": "2026-05-17T13:51:45Z",
                }
            ],
        )

    def _taskless(self, **overrides) -> dict:
        pause = {
            "provider": "gemini",
            "task_id": None,
            "worker_run_id": "gemini-20260813T155207Z-aaafb200",
            "failure_kind": "quota/terminal",
            "summary": "quota/terminal: Individual quota reached.",
            "paused_at": "2026-08-13T15:52:16Z",
            "blocked_until": None,
        }
        pause.update(overrides)
        return pause

    HEALTHY = {"providers": {"gemini": {"auth_ready": True}},
               "agent_adapters": {"gemini": {"supported": True}}}

    def test_a_taskless_quota_pause_on_a_recovered_lane_is_pruned(self) -> None:
        """The entry found on the live board six days after it was written.

        Nothing could remove it. It names no task, so every task-based rule
        skipped it, and the taskless rule only recognised failure_kind `auth`.
        It blocks no dispatch -- the consumer drops taskless records -- but it
        counts as a failure on every surface reading the list, forever, and each
        new one adds another.
        """
        state = {"provider_pauses": {}, "dispatch_pauses": [self._taskless()], "workers": {}}

        changed = supervisor.prune_completed_dispatch_pauses(
            state, {"tasks": []}, config=self.config, provider_report=self.HEALTHY)

        self.assertTrue(changed)
        self.assertEqual(state["dispatch_pauses"], [])

    def test_a_taskless_pause_inside_its_retry_window_is_kept(self) -> None:
        """blocked_until is the lane's own answer to when it is worth trying
        again; recovering it early would dispatch straight back into the wall."""
        state = {"provider_pauses": {},
                 "dispatch_pauses": [self._taskless(blocked_until="2099-01-01T00:00:00Z")],
                 "workers": {}}

        changed = supervisor.prune_completed_dispatch_pauses(
            state, {"tasks": []}, config=self.config, provider_report=self.HEALTHY)

        self.assertFalse(changed)
        self.assertEqual(len(state["dispatch_pauses"]), 1)

    def test_a_lane_keyed_provider_pause_still_holds_the_dispatch_pause(self) -> None:
        """The registry names the lane in the key, and for lane-scoped entries
        that is the only place it appears. Reading only the lane_id field made
        those invisible, so widening the rule above would have cleared a lane
        that is still recorded as paused."""
        state = {"provider_pauses": {"gemini": {"kind": "quota", "resume_at": 9999999999}},
                 "dispatch_pauses": [self._taskless()], "workers": {}}

        changed = supervisor.prune_completed_dispatch_pauses(
            state, {"tasks": []}, config=self.config, provider_report=self.HEALTHY)

        self.assertFalse(changed)
        self.assertEqual(len(state["dispatch_pauses"]), 1)

    def _orphan(self, **overrides) -> dict:
        """The record from the live board, reduced to what the rule reads.

        `PLANNING-PHASE1-CLAUDE2` is a worker-run label from a planning round,
        not a board task id, so no task-based rule could ever match it.
        """
        pause = {
            "provider": "claude2",
            "task_id": "PLANNING-PHASE1-CLAUDE2",
            "worker_run_id": "claude2-20260913T143057Z-9a14d58d",
            "failure_kind": "quota/terminal",
            "summary": "quota/terminal: {\"type\":\"rate_limit_event\",\"rate_limit_info\":{\"status\":\"rejec",
            "paused_at": _ago_iso(days=3),
            "blocked_until": None,
        }
        pause.update(overrides)
        return pause

    def test_a_dispatch_pause_naming_a_task_the_board_never_had_is_pruned(self) -> None:
        """The 2026-09-16 incident. Four of these, written on 2026-09-13
        against worker-run labels, outlived every rule here: the done check
        read a status off a task that does not exist, the active-worker and
        updated-task checks had nothing to compare, and the taskless rule
        returns early because the id is present, just wrong. Three days later
        a chair read them as current lane health and paused both Claude lanes
        indefinitely on a quota window that had already reset."""
        state = {"provider_pauses": {}, "dispatch_pauses": [self._orphan()], "workers": {}}

        changed = supervisor.prune_completed_dispatch_pauses(
            state, {"tasks": []}, config=self.config, provider_report=self.HEALTHY)

        self.assertTrue(changed)
        self.assertEqual(state["dispatch_pauses"], [])

    def test_an_unknown_task_id_inside_the_grace_period_is_kept(self) -> None:
        """A pause is written the moment a dispatch fails; the board file is
        written by another path. A task can legitimately be missing from it
        for a tick, and retiring the record in that window would discard a
        live failure."""
        state = {"provider_pauses": {},
                 "dispatch_pauses": [self._orphan(paused_at=_ago_iso(seconds=30))],
                 "workers": {}}

        changed = supervisor.prune_completed_dispatch_pauses(
            state, {"tasks": []}, config=self.config, provider_report=self.HEALTHY)

        self.assertFalse(changed)
        self.assertEqual(len(state["dispatch_pauses"]), 1)

    def test_an_unknown_task_id_still_inside_its_stated_reset_is_kept(self) -> None:
        """Whether the board knows the task is a separate question from
        whether the provider window it recorded has elapsed."""
        state = {"provider_pauses": {},
                 "dispatch_pauses": [self._orphan(
                     summary="quota/terminal: You've hit your usage limit. Resets in 96h.")],
                 "workers": {}}

        changed = supervisor.prune_completed_dispatch_pauses(
            state, {"tasks": []}, config=self.config, provider_report=self.HEALTHY)

        self.assertFalse(changed)
        self.assertEqual(len(state["dispatch_pauses"]), 1)

    def test_an_unknown_task_id_inside_its_retry_window_is_kept(self) -> None:
        state = {"provider_pauses": {},
                 "dispatch_pauses": [self._orphan(blocked_until="2099-01-01T00:00:00Z")],
                 "workers": {}}

        changed = supervisor.prune_completed_dispatch_pauses(
            state, {"tasks": []}, config=self.config, provider_report=self.HEALTHY)

        self.assertFalse(changed)
        self.assertEqual(len(state["dispatch_pauses"]), 1)

    def test_an_archived_task_id_is_pruned_without_waiting_out_the_grace(self) -> None:
        """The grace period buys time for a board write that may not have
        landed yet. An id the board has explicitly archived needs none."""
        state = {"provider_pauses": {},
                 "dispatch_pauses": [self._orphan(task_id="SR-FLEET-SETTLE-001",
                                                  paused_at=_ago_iso(seconds=30))],
                 "workers": {}}
        status = {"tasks": [], "archived_task_ids": ["SR-FLEET-SETTLE-001"]}

        changed = supervisor.prune_completed_dispatch_pauses(
            state, status, config=self.config, provider_report=self.HEALTHY)

        self.assertTrue(changed)
        self.assertEqual(state["dispatch_pauses"], [])

    def test_a_pause_whose_task_is_on_the_board_is_untouched_by_the_orphan_rule(self) -> None:
        """The existing rules own that case; the orphan rule must not
        second-guess them just because the task is old."""
        state = {"provider_pauses": {}, "dispatch_pauses": [self._orphan(task_id="REAL-1")],
                 "workers": {}}
        status = {"tasks": [{"id": "REAL-1", "status": "blocked"}]}

        changed = supervisor.prune_completed_dispatch_pauses(
            state, status, config=self.config, provider_report=self.HEALTHY)

        self.assertFalse(changed)
        self.assertEqual(len(state["dispatch_pauses"]), 1)

    def test_lane_has_recorded_pause_reads_the_key_as_well_as_the_field(self) -> None:
        self.assertTrue(supervisor.lane_has_recorded_pause(
            {"provider_pauses": {"gemini": {"kind": "quota"}}}, "gemini"))
        self.assertTrue(supervisor.lane_has_recorded_pause(
            {"provider_pauses": {"identity:gemini:abc": {"lane_id": "gemini"}}}, "gemini"))
        self.assertFalse(supervisor.lane_has_recorded_pause(
            {"provider_pauses": {"codex": {"kind": "quota"}}}, "gemini"))

    def test_starts_current_owned_dispatch_event(self) -> None:
        current_task = {
            "id": "BUS-VAL-004",
            "status": "in_progress",
            "owner": "Codex",
            "reviewer": "Gemini",
            "depends_on": [],
            "last_update": "2026-04-05T14:54:01Z",
        }
        current_event = supervisor.build_dispatch_event(
            current_task,
            "Codex",
            "owned_in_progress_dispatch",
            {"BUS-VAL-004": current_task},
        )
        queue_payload = {
            "event_id": "evt-current",
            "event_key": current_event["key"],
            "task_id": "BUS-VAL-004",
            "target_agent": "codex",
            "target_display_name": "Codex",
            "reason": "owned_in_progress_dispatch",
            "message": "wake",
        }
        state = {"queue": {"events": {}}, "workers": {}}
        request = object()
        delivery = {"manual_confirmation_required": False, "auto_delivered": True}

        state["workers"]["run-123"] = {"status": "running"}
        with (
            mock.patch.object(supervisor, "load_event_queue", return_value=[queue_payload]),
            mock.patch.object(supervisor, "load_status", return_value={"tasks": [current_task]}),
            mock.patch.object(supervisor, "build_request", return_value=request) as build_request,
            mock.patch.object(supervisor, "start_worker_for_request", return_value=(True, "run-123", delivery)) as start_worker,
        ):
            changed = supervisor.process_queue(self.config, state, self.provider_report)

        self.assertTrue(changed)
        record = state["queue"]["events"]["evt-current"]
        self.assertEqual(record["status"], "started")
        self.assertEqual(record["run_id"], "run-123")
        build_request.assert_called_once_with(self.config, queue_payload)
        start_worker.assert_called_once()

    def test_process_queue_defers_worker_start_when_disk_guard_blocks_dispatch(self) -> None:
        queued_task = {
            "id": "BUS-VAL-005",
            "status": "in_progress",
            "owner": "Codex",
            "reviewer": "Gemini",
            "depends_on": [],
            "last_update": "2026-04-05T14:54:01Z",
        }
        queued_event = supervisor.build_dispatch_event(
            queued_task,
            "Codex",
            "owned_in_progress_dispatch",
            {"BUS-VAL-005": queued_task},
        )
        queue_payload = {
            "event_id": "evt-disk",
            "event_key": queued_event["key"],
            "task_id": "BUS-VAL-005",
            "target_agent": "codex",
            "target_display_name": "Codex",
            "reason": "owned_in_progress_dispatch",
            "message": "wake",
        }
        state = {
            "queue": {"events": {}},
            "workers": {},
            "disk_guard": {
                "dispatch_blocked": True,
                "reason": "disk usage 90.00% >= 85.00%",
            },
        }
        config = {**self.config, "supervisor": {"disk_guard": {"enabled": True}}}

        with (
            mock.patch.object(supervisor, "load_event_queue", return_value=[queue_payload]),
            mock.patch.object(supervisor, "load_status", return_value={"tasks": [queued_task]}),
            mock.patch.object(supervisor, "build_request", side_effect=AssertionError("worker request should be deferred")),
            mock.patch.object(supervisor, "start_worker_for_request", side_effect=AssertionError("worker should not start")),
            mock.patch.object(supervisor, "write_activity_log"),
        ):
            changed = supervisor.process_queue(config, state, self.provider_report)

        self.assertTrue(changed)
        record = state["queue"]["events"]["evt-disk"]
        self.assertEqual(record["status"], "queued")
        self.assertEqual(record["attempt_count"], 0)
        self.assertEqual(record["deferred_reason"], "disk_guard")

    def test_dispatcher_can_requeue_same_task_after_previous_failure(self) -> None:
        current_task = {
            "id": "REG-002",
            "status": "in_progress",
            "owner": "Codex",
            "reviewer": "Claude",
            "depends_on": [],
            "last_update": "2026-04-06T09:00:00Z",
            "artifacts": ["services/registry/promotion/"],
            "next": "continue",
        }
        state = {
            "queue": {
                "events": {
                    "evt-old": {
                        "status": "failed",
                        "run_id": "old-run",
                    }
                }
            },
            "workers": {
                "old-run": {
                    "run_id": "old-run",
                    "queue_event_id": "evt-old",
                    "task_id": "REG-002",
                    "agent_id": "codex",
                    "status": "failed",
                }
            },
            "seen_event_keys": {"dispatcher:Codex:REG-002:owned_in_progress_dispatch:stale-signature": "2026-04-06T08:59:00Z"},
        }
        status = {"tasks": [current_task]}

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as queue_delivery_event,
        ):
            changed = supervisor.dispatch_ready_tasks(self.config, state)

        self.assertTrue(changed)
        queue_delivery_event.assert_called_once()
        queued_event = queue_delivery_event.call_args.args[1]
        self.assertEqual(queued_event["task_id"], "REG-002")
        self.assertEqual(queued_event["target_agent"], "Codex")
        self.assertEqual(queued_event["reason"], "owned_in_progress_dispatch")

    def test_dispatcher_does_not_queue_new_events_when_disk_guard_blocks_dispatch(self) -> None:
        current_task = {
            "id": "REG-DISK-001",
            "status": "in_progress",
            "owner": "Codex",
            "reviewer": "Claude",
            "depends_on": [],
        }
        state = {
            "queue": {"events": {}},
            "workers": {},
            "seen_event_keys": {},
            "disk_guard": {
                "dispatch_blocked": True,
                "reason": "disk usage 90.00% >= 85.00%",
            },
        }
        status = {"tasks": [current_task]}
        config = {**self.config, "supervisor": {"disk_guard": {"enabled": True}}}

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "queue_delivery_event", side_effect=AssertionError("new event should not be queued")),
            mock.patch.object(supervisor, "write_activity_log"),
        ):
            changed = supervisor.dispatch_ready_tasks(config, state)

        self.assertTrue(changed)
        self.assertEqual(state["queue"]["events"], {})
        self.assertEqual(state["disk_guard"]["last_dispatch_block_source"], "ready_dispatcher")

    def test_dispatcher_never_queues_evidence_only_integration(self) -> None:
        current_task = {
            "id": "REG-002",
            "status": "integrating",
            "owner": "Codex",
            "reviewer": "Claude",
            "depends_on": ["REG-001"],
            "last_update": "2026-04-06T15:00:00Z",
        }
        dependency = {
            "id": "REG-001",
            "status": "done",
            "owner": "Codex",
            "reviewer": "Gemini",
            "depends_on": [],
            "last_update": "2026-04-06T14:00:00Z",
        }
        state = {"queue": {"events": {}}, "workers": {}}
        status = {"tasks": [dependency, current_task]}

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as queue_delivery_event,
        ):
            changed = supervisor.dispatch_ready_tasks(self.config, state)

        self.assertFalse(changed)
        queue_delivery_event.assert_not_called()

    def test_dispatcher_waits_for_done_not_integrating_dependencies(self) -> None:
        current_task = {
            "id": "FB-003",
            "status": "todo",
            "owner": "Claude",
            "reviewer": "Codex",
            "depends_on": ["REG-002"],
            "last_update": "2026-04-06T15:00:00Z",
        }
        dependency = {
            "id": "REG-002",
            "status": "integrating",
            "owner": "Codex",
            "reviewer": "Claude",
            "depends_on": ["REG-001"],
            "last_update": "2026-04-06T14:00:00Z",
        }
        state = {"queue": {"events": {}}, "workers": {}}
        status = {"tasks": [dependency, current_task]}

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as queue_delivery_event,
        ):
            changed = supervisor.dispatch_ready_tasks(self.config, state)

        self.assertFalse(changed)
        queue_delivery_event.assert_not_called()

    def test_dispatcher_helper_claims_ready_todo_when_owner_is_busy(self) -> None:
        config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
            },
            "ready_dispatcher": {
                "helper_claim": {
                    "enabled": True,
                    "task_statuses": ["todo"],
                    "require_owner_higher_priority_load": True,
                }
            },
            "worker_reassignment": {
                "owner_fallbacks": {
                    "Copilot": ["Codex", "Claude", "Gemini"],
                }
            },
            "agents": {
                "copilot": {"id": "copilot", "display_name": "Copilot", "provider": "copilot"},
                "codex": {"id": "codex", "display_name": "Codex", "provider": "codex"},
                "claude": {"id": "claude", "display_name": "Claude", "provider": "claude"},
            },
            "providers": {},
        }
        state = {
            "queue": {"events": {}},
            "workers": {
                "run-owner": {
                    "run_id": "run-owner",
                    "task_id": "LP-005",
                    "provider": "copilot",
                    "agent_id": "copilot",
                    "status": "running",
                    "request_snapshot": {"reason": "review_ready_dispatch"},
                }
            },
        }
        status = {
            "tasks": [
                {"id": "LP-005", "status": "review", "owner": "Copilot", "reviewer": "Codex", "depends_on": []},
                {"id": "FB-003", "status": "todo", "owner": "Copilot", "reviewer": "Codex", "depends_on": []},
            ]
        }

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "persist_task_reassignment", return_value=True) as persist,
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as queue_delivery_event,
            mock.patch.object(supervisor, "write_activity_log"),
        ):
            changed = supervisor.dispatch_ready_tasks(config, state)

        self.assertTrue(changed)
        persist.assert_called_once()
        kwargs = persist.call_args.kwargs
        self.assertEqual(kwargs["task_id"], "FB-003")
        self.assertEqual(kwargs["new_owner"], "Codex")
        self.assertEqual(kwargs["new_reviewer"], "Copilot")
        self.assertEqual(kwargs["handoff_to"], "Codex")
        queued_event = queue_delivery_event.call_args.args[1]
        self.assertEqual(queued_event["task_id"], "FB-003")
        self.assertEqual(queued_event["target_agent"], "Codex")
        self.assertEqual(queued_event["reason"], "owned_ready_dispatch")

    def test_dispatcher_availability_first_claims_in_progress_when_owner_is_busy(self) -> None:
        config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
            },
            "ready_dispatcher": {
                "helper_claim": {
                    "enabled": True,
                    "task_statuses": ["in_progress", "review", "todo"],
                    "availability_first": True,
                    "allow_any_idle_lane": True,
                    "require_assigned_agent_busy": True,
                }
            },
            "agents": {
                "copilot": {"id": "copilot", "display_name": "Copilot", "provider": "copilot"},
                "codex": {"id": "codex", "display_name": "Codex", "provider": "codex"},
                "claude": {"id": "claude", "display_name": "Claude", "provider": "claude"},
            },
            "providers": {},
        }
        state = {
            "queue": {"events": {}},
            "workers": {
                "run-busy": {
                    "run_id": "run-busy",
                    "task_id": "BUSY-1",
                    "provider": "copilot",
                    "agent_id": "copilot",
                    "status": "running",
                    "request_snapshot": {"reason": "owned_in_progress_dispatch"},
                }
            },
        }
        status = {
            "tasks": [
                {"id": "BUSY-1", "status": "in_progress", "owner": "Copilot", "reviewer": "Claude", "depends_on": []},
                {"id": "REG-100", "status": "in_progress", "owner": "Copilot", "reviewer": "Claude", "depends_on": []},
            ]
        }

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "persist_task_reassignment", return_value=True) as persist,
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as queue_delivery_event,
            mock.patch.object(supervisor, "write_activity_log"),
        ):
            changed = supervisor.dispatch_ready_tasks(config, state)

        self.assertTrue(changed)
        persist.assert_called_once()
        kwargs = persist.call_args.kwargs
        self.assertEqual(kwargs["task_id"], "REG-100")
        self.assertEqual(kwargs["new_owner"], "Codex")
        self.assertEqual(kwargs["new_reviewer"], "Claude")
        self.assertEqual(kwargs["handoff_to"], "Codex")
        queued_event = queue_delivery_event.call_args.args[1]
        self.assertEqual(queued_event["task_id"], "REG-100")
        self.assertEqual(queued_event["target_agent"], "Codex")
        self.assertEqual(queued_event["reason"], "owned_in_progress_dispatch")

    def test_dispatcher_availability_first_skips_quota_paused_idle_lane(self) -> None:
        config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
            },
            "ready_dispatcher": {
                "helper_claim": {
                    "enabled": True,
                    "task_statuses": ["in_progress"],
                    "availability_first": True,
                    "allow_any_idle_lane": True,
                    "require_assigned_agent_busy": True,
                }
            },
            "agents": {
                "copilot": {"id": "copilot", "display_name": "Copilot", "provider": "copilot"},
                "codex": {"id": "codex", "display_name": "Codex", "provider": "codex"},
                "claude": {"id": "claude", "display_name": "Claude", "provider": "claude"},
            },
            "providers": {},
        }
        state = {
            "queue": {"events": {}},
            "provider_pauses": {
                "codex": {
                    "schema": 3,
                    "scope": "lane",
                    "lane_id": "codex",
                    "kind": "quota",
                    "reason": "provider quota exhausted",
                    "paused_at": "2026-04-16T00:00:00Z",
                    "resume_at": 9999999999,
                }
            },
            "workers": {
                "run-busy": {
                    "run_id": "run-busy",
                    "task_id": "BUSY-PAUSED",
                    "provider": "copilot",
                    "agent_id": "copilot",
                    "status": "running",
                    "request_snapshot": {"reason": "owned_in_progress_dispatch"},
                }
            },
        }
        status = {
            "tasks": [
                {"id": "BUSY-PAUSED", "status": "in_progress", "owner": "Copilot", "reviewer": "Claude", "depends_on": []},
                {"id": "REG-PAUSED", "status": "in_progress", "owner": "Copilot", "reviewer": "Claude", "depends_on": []},
            ]
        }

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "persist_task_reassignment", return_value=True) as persist,
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as queue_delivery_event,
            mock.patch.object(supervisor, "write_activity_log"),
        ):
            changed = supervisor.dispatch_ready_tasks(config, state)

        self.assertTrue(changed)
        kwargs = persist.call_args.kwargs
        self.assertEqual(kwargs["task_id"], "REG-PAUSED")
        self.assertEqual(kwargs["new_owner"], "Claude")
        self.assertEqual(kwargs["new_reviewer"], "Copilot")
        queued_event = queue_delivery_event.call_args.args[1]
        self.assertEqual(queued_event["task_id"], "REG-PAUSED")
        self.assertEqual(queued_event["target_agent"], "Claude")
        self.assertEqual(queued_event["reason"], "owned_in_progress_dispatch")

    def test_dispatcher_does_not_claim_evidence_only_integration_when_owner_is_busy(self) -> None:
        config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
            },
            "ready_dispatcher": {
                "helper_claim": {
                    "enabled": True,
                    "task_statuses": ["integrating"],
                    "availability_first": True,
                    "allow_any_idle_lane": True,
                    "require_assigned_agent_busy": True,
                }
            },
            "agents": {
                "copilot": {"id": "copilot", "display_name": "Copilot", "provider": "copilot"},
                "codex": {"id": "codex", "display_name": "Codex", "provider": "codex"},
                "claude": {"id": "claude", "display_name": "Claude", "provider": "claude"},
            },
            "providers": {},
        }
        state = {
            "queue": {"events": {}},
            "workers": {
                "run-busy": {
                    "run_id": "run-busy",
                    "task_id": "BUSY-2",
                    "provider": "copilot",
                    "agent_id": "copilot",
                    "status": "running",
                    "request_snapshot": {"reason": "owned_in_progress_dispatch"},
                }
            },
        }
        status = {
            "tasks": [
                {"id": "BUSY-2", "status": "in_progress", "owner": "Copilot", "reviewer": "Claude", "depends_on": []},
                {"id": "FIN-100", "status": "integrating", "owner": "Copilot", "reviewer": "Claude", "depends_on": []},
            ]
        }

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "persist_task_reassignment", return_value=True) as persist,
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as queue_delivery_event,
            mock.patch.object(supervisor, "write_activity_log"),
        ):
            changed = supervisor.dispatch_ready_tasks(config, state)

        self.assertFalse(changed)
        persist.assert_not_called()
        queue_delivery_event.assert_not_called()

    def test_dispatcher_availability_first_claims_review_when_reviewer_is_busy(self) -> None:
        config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
            },
            "ready_dispatcher": {
                "helper_claim": {
                    "enabled": True,
                    "task_statuses": ["review"],
                    "availability_first": True,
                    "allow_any_idle_lane": True,
                    "require_assigned_agent_busy": True,
                }
            },
            "agents": {
                "copilot": {"id": "copilot", "display_name": "Copilot", "provider": "copilot"},
                "codex": {"id": "codex", "display_name": "Codex", "provider": "codex"},
                "claude": {"id": "claude", "display_name": "Claude", "provider": "claude"},
            },
            "providers": {},
        }
        state = {
            "queue": {"events": {}},
            "workers": {
                "run-busy": {
                    "run_id": "run-busy",
                    "task_id": "BUSY-3",
                    "provider": "copilot",
                    "agent_id": "copilot",
                    "status": "running",
                    "request_snapshot": {"reason": "review_ready_dispatch"},
                }
            },
        }
        status = {
            "tasks": [
                {"id": "BUSY-3", "status": "review", "owner": "Claude", "reviewer": "Copilot", "depends_on": []},
                {"id": "REV-100", "status": "review", "owner": "Claude", "reviewer": "Copilot", "depends_on": []},
            ]
        }

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "persist_task_reassignment", return_value=True) as persist,
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as queue_delivery_event,
            mock.patch.object(supervisor, "write_activity_log"),
        ):
            changed = supervisor.dispatch_ready_tasks(config, state)

        self.assertTrue(changed)
        kwargs = persist.call_args.kwargs
        self.assertEqual(kwargs["task_id"], "REV-100")
        self.assertEqual(kwargs["new_owner"], "Claude")
        self.assertEqual(kwargs["new_reviewer"], "Codex")
        queued_event = queue_delivery_event.call_args.args[1]
        self.assertEqual(queued_event["task_id"], "REV-100")
        self.assertEqual(queued_event["target_agent"], "Codex")
        self.assertEqual(queued_event["reason"], "review_ready_dispatch")

    def test_dispatcher_does_not_helper_claim_when_owner_is_not_busy(self) -> None:
        config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
            },
            "ready_dispatcher": {
                "helper_claim": {
                    "enabled": True,
                    "task_statuses": ["todo"],
                    "require_owner_higher_priority_load": True,
                }
            },
            "worker_reassignment": {
                "owner_fallbacks": {
                    "Copilot": ["Codex", "Claude", "Gemini"],
                }
            },
            "agents": {
                "copilot": {"id": "copilot", "display_name": "Copilot", "provider": "copilot"},
                "codex": {"id": "codex", "display_name": "Codex", "provider": "codex"},
            },
            "providers": {},
        }
        state = {"queue": {"events": {}}, "workers": {}}
        status = {
            "tasks": [
                {"id": "FB-003", "status": "todo", "owner": "Copilot", "reviewer": "Codex", "depends_on": []},
            ]
        }

        with (
            mock.patch.object(supervisor, "load_status", return_value=status),
            mock.patch.object(supervisor, "load_event_queue", return_value=[]),
            mock.patch.object(supervisor, "persist_task_reassignment", return_value=True) as persist,
            mock.patch.object(supervisor, "queue_delivery_event", return_value=True) as queue_delivery_event,
        ):
            changed = supervisor.dispatch_ready_tasks(config, state)

        self.assertTrue(changed)
        persist.assert_not_called()
        queued_event = queue_delivery_event.call_args.args[1]
        self.assertEqual(queued_event["task_id"], "FB-003")
        self.assertEqual(queued_event["target_agent"], "Copilot")

    def test_skips_duplicate_start_when_active_worker_already_exists(self) -> None:
        current_task = {
            "id": "P3-001",
            "status": "review",
            "owner": "Claude",
            "reviewer": "Gemini",
            "depends_on": [],
            "last_update": "2026-04-06T05:30:43Z",
        }
        current_event = supervisor.build_dispatch_event(
            current_task,
            "Gemini",
            "review_ready_dispatch",
            {"P3-001": current_task},
        )
        queue_payload = {
            "event_id": "evt-current",
            "event_key": current_event["key"],
            "task_id": "P3-001",
            "target_agent": "gemini",
            "target_display_name": "Gemini",
            "reason": "review_ready_dispatch",
            "message": "wake",
        }
        state = {
            "queue": {"events": {}},
            "workers": {
                "gemini-run-1": {
                    "run_id": "gemini-run-1",
                    "queue_event_id": "evt-current",
                    "status": "running",
                }
            },
        }

        with (
            mock.patch.object(supervisor, "load_event_queue", return_value=[queue_payload]),
            mock.patch.object(supervisor, "load_status", return_value={"tasks": [current_task]}),
            mock.patch.object(supervisor, "start_worker_for_request", side_effect=AssertionError("duplicate queue event should not start another worker")),
        ):
            changed = supervisor.process_queue(self.config, state, self.provider_report)

        self.assertTrue(changed)
        record = state["queue"]["events"]["evt-current"]
        self.assertEqual(record["status"], "started")
        self.assertEqual(record["run_id"], "gemini-run-1")

class ActiveWorkerDetectionTests(unittest.TestCase):
    def test_active_worker_agent_counts_normalizes_case(self) -> None:
        from control_plane.usecases import dispatch_runtime
        
        state = {
            "workers": {
                "w1": {"status": "running", "agent_id": "Gemini2", "task_id": "T1"},
                "w2": {"status": "running", "agent_id": "gemini2", "task_id": "T2"},
            }
        }
        active_statuses = {"running"}
        
        # Test active_worker_agent_counts
        counts = dispatch_runtime.active_worker_agent_counts(state, active_statuses)
        self.assertEqual(counts, {"gemini2": 2})

        # Test active_worker_indexes
        agents, task_agents = dispatch_runtime.active_worker_indexes(state, active_statuses)
        self.assertEqual(agents, {"gemini2"})
        self.assertEqual(task_agents, {("T1", "gemini2"), ("T2", "gemini2")})


class CardPriorityDispatchTests(EvidenceOutputIsolation, unittest.TestCase):
    def _write_temp_board(
        self,
        tmp: Path,
        tasks: list[dict[str, object]],
        *,
        agents: dict[str, dict[str, object]] | None = None,
        ready_dispatcher: dict[str, object] | None = None,
        helper_claim: dict[str, object] | None = None,
    ) -> tuple[dict[str, object], Path]:
        status_path = tmp / "ai-status.json"
        queue_path = tmp / "event-queue.jsonl"
        activity_path = tmp / "ai-activity-log.jsonl"
        briefs_dir = tmp / "task-briefs"
        status_path.write_text(
            json.dumps({"tasks": tasks}, ensure_ascii=False),
            encoding="utf-8",
        )
        configured_agents = agents or {
            "codex": {
                "id": "codex",
                "name": "Codex",
                "display_name": "Codex",
                "provider": "codex",
                "adapter": "codex",
            }
        }
        providers = {
            str(agent.get("provider") or agent_id): {"delivery_mode": str(agent.get("adapter") or "codex")}
            for agent_id, agent in configured_agents.items()
        }
        dispatcher_cfg: dict[str, object] = {
            "max_tasks_per_agent": 1,
            "max_dispatches_per_tick": 4,
        }
        if ready_dispatcher:
            dispatcher_cfg.update(ready_dispatcher)
        config: dict[str, object] = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "status_field": "status",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
                "handoffs_path": "handoffs",
            },
            "paths": {
                "status_file": str(status_path),
                "event_queue": str(queue_path),
                "activity_log": str(activity_path),
                "task_briefs_dir": str(briefs_dir),
            },
            "ready_dispatcher": dispatcher_cfg,
            "agents": configured_agents,
            "providers": providers,
        }
        if helper_claim is not None:
            dispatcher_cfg["helper_claim"] = helper_claim
        return config, queue_path

    def _read_queue_events(self, queue_path: Path) -> list[dict[str, object]]:
        if not queue_path.exists():
            return []
        return [
            json.loads(line)
            for line in queue_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def test_dispatch_ready_tasks_prefers_p1_todo_over_earlier_unmarked_todo(self) -> None:
        tasks = [
            {
                "id": "TASK-UNMARKED",
                "title": "Earlier unmarked todo",
                "status": "todo",
                "owner": "Codex",
                "reviewer": "Claude",
                "depends_on": [],
            },
            {
                "id": "TASK-P1",
                "title": "Later P1 todo",
                "status": "todo",
                "owner": "Codex",
                "reviewer": "Claude",
                "depends_on": [],
                "priority": "P1",
            },
        ]
        state: dict[str, object] = {"queue": {"events": {}}, "workers": {}, "seen_event_keys": {}}

        with tempfile.TemporaryDirectory() as tmpdir:
            config, queue_path = self._write_temp_board(Path(tmpdir), tasks)
            changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})
            events = self._read_queue_events(queue_path)

        self.assertTrue(changed)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["task_id"], "TASK-P1")
        self.assertEqual(events[0]["reason"], "owned_ready_dispatch")

    def test_dispatch_category_outranks_card_priority(self) -> None:
        scenarios = [
            (
                "review_beats_in_progress_and_ready",
                [
                    {"id": "READY-P0", "title": "P0 todo", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P0"},
                    {"id": "WIP-P0", "title": "P0 wip", "status": "in_progress", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P0"},
                    {"id": "REV-P3", "title": "P3 review", "status": "review", "owner": "Claude", "reviewer": "Codex", "depends_on": [], "priority": "P3"},
                ],
                "REV-P3",
                "review_ready_dispatch",
            ),
            (
                "acceptance_beats_in_progress_and_ready",
                [
                    {"id": "READY-P0", "title": "P0 todo", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P0"},
                    {"id": "WIP-P1", "title": "P1 wip", "status": "in_progress", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P1"},
                    {"id": "ACC-P3", "title": "P3 acceptance", "status": "acceptance", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P3", "mutates_canonical": False},
                ],
                "ACC-P3",
                "acceptance_ready_dispatch",
            ),
            (
                "in_progress_beats_ready",
                [
                    {"id": "READY-P0", "title": "P0 todo", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P0"},
                    {"id": "READY-P1", "title": "P1 todo", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P1"},
                    {"id": "WIP-P3", "title": "P3 wip", "status": "in_progress", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P3"},
                ],
                "WIP-P3",
                "owned_in_progress_dispatch",
            ),
            (
                "in_progress_unmarked_beats_ready_p0",
                [
                    {"id": "READY-P0", "title": "P0 todo", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P0"},
                    {"id": "WIP-UNMARKED", "title": "Unmarked wip", "status": "in_progress", "owner": "Codex", "reviewer": "Claude", "depends_on": []},
                ],
                "WIP-UNMARKED",
                "owned_in_progress_dispatch",
            ),
        ]

        for name, tasks, expected_task_id, expected_reason in scenarios:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as tmpdir:
                state: dict[str, object] = {"queue": {"events": {}}, "workers": {}, "seen_event_keys": {}}
                config, queue_path = self._write_temp_board(Path(tmpdir), tasks)
                changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})
                events = self._read_queue_events(queue_path)

                self.assertTrue(changed)
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["task_id"], expected_task_id)
                self.assertEqual(events[0]["reason"], expected_reason)

    def test_same_category_and_same_priority_keeps_board_order(self) -> None:
        scenarios = [
            (
                "todo_same_p1_keeps_board_order",
                [
                    {"id": "TODO-P1-FIRST", "title": "First P1", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P1"},
                    {"id": "TODO-P1-SECOND", "title": "Second P1", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P1"},
                ],
                "TODO-P1-FIRST",
            ),
            (
                "todo_unmarked_matches_p2_keeps_board_order",
                [
                    {"id": "TODO-UNMARKED-FIRST", "title": "Unmarked first", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": []},
                    {"id": "TODO-P2-SECOND", "title": "Explicit P2 second", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P2"},
                ],
                "TODO-UNMARKED-FIRST",
            ),
            (
                "review_p1_beats_earlier_p2",
                [
                    {"id": "REV-P2-FIRST", "title": "P2 review", "status": "review", "owner": "Claude", "reviewer": "Codex", "depends_on": [], "priority": "P2"},
                    {"id": "REV-P1-SECOND", "title": "P1 review", "status": "review", "owner": "Claude", "reviewer": "Codex", "depends_on": [], "priority": "P1"},
                ],
                "REV-P1-SECOND",
            ),
            (
                "review_same_p1_keeps_board_order",
                [
                    {"id": "REV-P1-FIRST", "title": "First P1 review", "status": "review", "owner": "Claude", "reviewer": "Codex", "depends_on": [], "priority": "P1"},
                    {"id": "REV-P1-SECOND", "title": "Second P1 review", "status": "review", "owner": "Claude", "reviewer": "Codex", "depends_on": [], "priority": "P1"},
                ],
                "REV-P1-FIRST",
            ),
            (
                "p0_beats_earlier_p1",
                [
                    {"id": "TODO-P1", "title": "P1 todo", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P1"},
                    {"id": "TODO-P0", "title": "P0 todo", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P0"},
                ],
                "TODO-P0",
            ),
            (
                "p1_beats_earlier_p2",
                [
                    {"id": "TODO-P2", "title": "P2 todo", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P2"},
                    {"id": "TODO-P1", "title": "P1 todo", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P1"},
                ],
                "TODO-P1",
            ),
            (
                "unmarked_p2_beats_earlier_p3",
                [
                    {"id": "TODO-P3", "title": "P3 todo", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P3"},
                    {"id": "TODO-UNMARKED", "title": "Unmarked todo", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": []},
                ],
                "TODO-UNMARKED",
            ),
        ]

        for name, tasks, expected_task_id in scenarios:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as tmpdir:
                state: dict[str, object] = {"queue": {"events": {}}, "workers": {}, "seen_event_keys": {}}
                config, queue_path = self._write_temp_board(Path(tmpdir), tasks)
                changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})
                events = self._read_queue_events(queue_path)

                self.assertTrue(changed)
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["task_id"], expected_task_id)

    def test_missing_or_unrecognized_priority_defaults_to_p2_without_breaking_dispatch(self) -> None:
        invalid_values: list[object] = [None, "", "   ", "URGENT", "P99", 123, ["P0"], {"level": "P0"}]

        for raw_priority in invalid_values:
            with self.subTest(case="invalid_beats_earlier_p3", raw_priority=raw_priority), tempfile.TemporaryDirectory() as tmpdir:
                tasks = [
                    {"id": "TASK-P3", "title": "Earlier P3", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P3"},
                    {"id": "TASK-INVALID", "title": "Invalid priority", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": raw_priority},
                ]
                state: dict[str, object] = {"queue": {"events": {}}, "workers": {}, "seen_event_keys": {}}
                config, queue_path = self._write_temp_board(Path(tmpdir), tasks)
                changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})
                events = self._read_queue_events(queue_path)

                self.assertTrue(changed)
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["task_id"], "TASK-INVALID")

            with self.subTest(case="p1_beats_earlier_invalid", raw_priority=raw_priority), tempfile.TemporaryDirectory() as tmpdir:
                tasks = [
                    {"id": "TASK-INVALID", "title": "Earlier invalid", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": raw_priority},
                    {"id": "TASK-P1", "title": "Later P1", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P1"},
                ]
                state: dict[str, object] = {"queue": {"events": {}}, "workers": {}, "seen_event_keys": {}}
                config, queue_path = self._write_temp_board(Path(tmpdir), tasks)
                changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})
                events = self._read_queue_events(queue_path)

                self.assertTrue(changed)
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["task_id"], "TASK-P1")

        with self.subTest(case="padded_lowercase_p1_recognized"), tempfile.TemporaryDirectory() as tmpdir:
            tasks = [
                {"id": "TASK-UNMARKED", "title": "Earlier unmarked", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": []},
                {"id": "TASK-P1-NORM", "title": "Padded lowercase p1", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": " p1 "},
            ]
            state: dict[str, object] = {"queue": {"events": {}}, "workers": {}, "seen_event_keys": {}}
            config, queue_path = self._write_temp_board(Path(tmpdir), tasks)
            changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})
            events = self._read_queue_events(queue_path)

            self.assertTrue(changed)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["task_id"], "TASK-P1-NORM")

    def test_ineligible_p1_with_unsatisfied_dep_pause_or_active_writer_is_not_dispatched(self) -> None:
        with self.subTest(case="unsatisfied_dependency"), tempfile.TemporaryDirectory() as tmpdir:
            tasks = [
                {"id": "DEP-OPEN", "title": "Open dep", "status": "in_progress", "owner": "Claude", "reviewer": "Codex2", "depends_on": []},
                {"id": "TASK-P1-DEP", "title": "Blocked P1", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": ["DEP-OPEN"], "priority": "P1"},
                {"id": "TASK-UNMARKED", "title": "Ready unmarked", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": []},
            ]
            state: dict[str, object] = {"queue": {"events": {}}, "workers": {}, "seen_event_keys": {}}
            config, queue_path = self._write_temp_board(Path(tmpdir), tasks)
            changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})
            events = self._read_queue_events(queue_path)

            self.assertTrue(changed)
            self.assertEqual([event["task_id"] for event in events], ["TASK-UNMARKED"])

        with self.subTest(case="task_paused_or_non_dispatchable"), tempfile.TemporaryDirectory() as tmpdir:
            tasks = [
                {"id": "TASK-P1-HOLD", "title": "Held P1", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P1", "dispatch_hold_reason": "operator_hold"},
                {"id": "TASK-P1-NONDISP", "title": "Non-dispatchable P1", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P1", "non_dispatchable": True},
                {"id": "TASK-UNMARKED", "title": "Ready unmarked", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": []},
            ]
            state: dict[str, object] = {"queue": {"events": {}}, "workers": {}, "seen_event_keys": {}}
            config, queue_path = self._write_temp_board(Path(tmpdir), tasks)
            changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})
            events = self._read_queue_events(queue_path)

            self.assertTrue(changed)
            self.assertEqual([event["task_id"] for event in events], ["TASK-UNMARKED"])

        with self.subTest(case="lane_paused"), tempfile.TemporaryDirectory() as tmpdir:
            tasks = [
                {"id": "TASK-P1", "title": "Ready P1", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P1"},
            ]
            state: dict[str, object] = {"queue": {"events": {}}, "workers": {}, "seen_event_keys": {}}
            config, queue_path = self._write_temp_board(Path(tmpdir), tasks)
            changed = supervisor.dispatch_ready_tasks(
                config,
                state,
                provider_report={"providers": {"codex": {"auth_ready": False}}},
            )
            events = self._read_queue_events(queue_path)

            self.assertFalse(changed)
            self.assertEqual(events, [])

        with self.subTest(case="active_writer_same_lane"), tempfile.TemporaryDirectory() as tmpdir:
            tasks = [
                {"id": "TASK-P1", "title": "Active P1", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P1"},
                {"id": "TASK-UNMARKED", "title": "Ready unmarked", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": []},
            ]
            state: dict[str, object] = {
                "queue": {"events": {}},
                "workers": {
                    "run-p1": {
                        "run_id": "run-p1",
                        "task_id": "TASK-P1",
                        "agent_id": "codex",
                        "provider": "codex",
                        "status": "running",
                        "request_snapshot": {"reason": "owned_ready_dispatch"},
                    }
                },
                "seen_event_keys": {},
            }
            config, queue_path = self._write_temp_board(
                Path(tmpdir),
                tasks,
                ready_dispatcher={"max_tasks_per_agent": 2, "max_dispatches_per_tick": 4},
            )
            changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})
            events = self._read_queue_events(queue_path)

            self.assertTrue(changed)
            self.assertEqual([event["task_id"] for event in events], ["TASK-UNMARKED"])

        with self.subTest(case="active_writer_other_lane_blocks_helper_claim"), tempfile.TemporaryDirectory() as tmpdir:
            tasks = [
                {"id": "TASK-P1", "title": "Active P1 on Codex", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P1"},
            ]
            agents = {
                "codex": {"id": "codex", "name": "Codex", "display_name": "Codex", "provider": "codex", "adapter": "codex"},
                "codex2": {"id": "codex2", "name": "Codex2", "display_name": "Codex2", "provider": "codex2", "adapter": "codex"},
            }
            state: dict[str, object] = {
                "queue": {"events": {}},
                "workers": {
                    "run-p1": {
                        "run_id": "run-p1",
                        "task_id": "TASK-P1",
                        "agent_id": "codex",
                        "provider": "codex",
                        "status": "running",
                        "request_snapshot": {"reason": "owned_ready_dispatch"},
                    }
                },
                "seen_event_keys": {},
            }
            config, queue_path = self._write_temp_board(
                Path(tmpdir),
                tasks,
                agents=agents,
                ready_dispatcher={"max_tasks_per_agent": 1, "max_dispatches_per_tick": 4},
                helper_claim={
                    "enabled": True,
                    "availability_first": True,
                    "allow_any_idle_lane": True,
                    "task_statuses": ["backlog", "todo", "in_progress", "review"],
                },
            )
            self.assertTrue(supervisor.helper_claim_settings(config)["enabled"])
            with mock.patch.object(supervisor, "persist_task_reassignment", return_value=True) as persist:
                changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})
            events = self._read_queue_events(queue_path)

            self.assertFalse(changed)
            self.assertEqual(events, [])
            persist.assert_not_called()

        with self.subTest(case="helper_claim_positive_control_when_owner_busy_on_other_task"), tempfile.TemporaryDirectory() as tmpdir:
            tasks = [
                {"id": "TASK-P1", "title": "Ready P1 while Codex is busy on another task", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P1"},
            ]
            agents = {
                "codex": {"id": "codex", "name": "Codex", "display_name": "Codex", "provider": "codex", "adapter": "codex"},
                "codex2": {"id": "codex2", "name": "Codex2", "display_name": "Codex2", "provider": "codex2", "adapter": "codex"},
            }
            state: dict[str, object] = {
                "queue": {"events": {}},
                "workers": {
                    "run-other": {
                        "run_id": "run-other",
                        "task_id": "TASK-OTHER",
                        "agent_id": "codex",
                        "provider": "codex",
                        "status": "running",
                        "request_snapshot": {"reason": "owned_ready_dispatch"},
                    }
                },
                "seen_event_keys": {},
            }
            config, queue_path = self._write_temp_board(
                Path(tmpdir),
                tasks,
                agents=agents,
                ready_dispatcher={"max_tasks_per_agent": 1, "max_dispatches_per_tick": 4},
                helper_claim={
                    "enabled": True,
                    "availability_first": True,
                    "allow_any_idle_lane": True,
                    "task_statuses": ["backlog", "todo", "in_progress", "review"],
                },
            )
            self.assertTrue(supervisor.helper_claim_settings(config)["enabled"])
            with mock.patch.object(supervisor, "persist_task_reassignment", return_value=True) as persist:
                changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})
            events = self._read_queue_events(queue_path)

            self.assertTrue(changed)
            persist.assert_called_once()
            self.assertEqual(persist.call_args.kwargs["task_id"], "TASK-P1")
            self.assertEqual(persist.call_args.kwargs["new_owner"], "Codex2")
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["task_id"], "TASK-P1")
            self.assertEqual(events[0]["target_agent"], "codex2")
            self.assertEqual(events[0]["reason"], "owned_ready_dispatch")

    def test_card_priority_does_not_preempt_running_worker_and_preserves_preemption_rules(self) -> None:
        for running_reason in ("owned_ready_dispatch", "owned_in_progress_dispatch"):
            with self.subTest(case="no_preempt_by_card_priority", running_reason=running_reason), tempfile.TemporaryDirectory() as tmpdir:
                running_status = "todo" if running_reason == "owned_ready_dispatch" else "in_progress"
                tasks = [
                    {"id": "TASK-RUNNING", "title": "Running P2", "status": running_status, "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P2"},
                    {"id": "TASK-P0", "title": "Ready P0", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P0"},
                    {"id": "TASK-P1", "title": "Ready P1", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P1"},
                ]
                task_map = {str(task["id"]): task for task in tasks}
                worker = {
                    "run_id": "run-active",
                    "task_id": "TASK-RUNNING",
                    "agent_id": "codex",
                    "provider": "codex",
                    "status": "running",
                    "request_snapshot": {"reason": running_reason},
                }
                state: dict[str, object] = {
                    "queue": {"events": {}},
                    "workers": {"run-active": worker},
                    "seen_event_keys": {},
                }
                config, queue_path = self._write_temp_board(Path(tmpdir), tasks)

                self.assertFalse(
                    supervisor.higher_priority_ready_task_exists(config, worker, task_map, state=state)
                )
                changed = supervisor.dispatch_ready_tasks(config, state, provider_report={})
                events = self._read_queue_events(queue_path)

                self.assertFalse(changed)
                self.assertEqual(events, [])

        with self.subTest(case="review_still_preempts_in_progress"), tempfile.TemporaryDirectory() as tmpdir:
            tasks = [
                {"id": "TASK-RUNNING", "title": "Running P0 wip", "status": "in_progress", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P0"},
                {"id": "TASK-REV-P3", "title": "Ready P3 review", "status": "review", "owner": "Claude", "reviewer": "Codex", "depends_on": [], "priority": "P3"},
            ]
            task_map = {str(task["id"]): task for task in tasks}
            worker = {
                "run_id": "run-active",
                "task_id": "TASK-RUNNING",
                "agent_id": "codex",
                "provider": "codex",
                "status": "running",
                "request_snapshot": {"reason": "owned_in_progress_dispatch"},
            }
            state: dict[str, object] = {
                "queue": {"events": {}},
                "workers": {"run-active": worker},
                "seen_event_keys": {},
            }
            config, _queue_path = self._write_temp_board(Path(tmpdir), tasks)

            self.assertTrue(
                supervisor.higher_priority_ready_task_exists(config, worker, task_map, state=state)
            )

    def test_multi_round_dispatch_and_restart_do_not_duplicate_tasks(self) -> None:
        tasks = [
            {"id": "TASK-UNMARKED", "title": "Earlier unmarked", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": []},
            {"id": "TASK-P3", "title": "Middle P3", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P3"},
            {"id": "TASK-P1", "title": "Later P1", "status": "todo", "owner": "Codex", "reviewer": "Claude", "depends_on": [], "priority": "P1"},
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            config, queue_path = self._write_temp_board(
                Path(tmpdir),
                tasks,
                ready_dispatcher={"max_tasks_per_agent": 2, "max_dispatches_per_tick": 1},
            )
            state: dict[str, object] = {"queue": {"events": {}}, "workers": {}, "seen_event_keys": {}}

            # Round 1: picks P1
            self.assertTrue(supervisor.dispatch_ready_tasks(config, state, provider_report={}))
            self.assertEqual([event["task_id"] for event in self._read_queue_events(queue_path)], ["TASK-P1"])

            # Round 2: picks unmarked (P2), does not repeat P1
            self.assertTrue(supervisor.dispatch_ready_tasks(config, state, provider_report={}))
            self.assertEqual(
                [event["task_id"] for event in self._read_queue_events(queue_path)],
                ["TASK-P1", "TASK-UNMARKED"],
            )

            # Round 3: capacity full, queues nothing
            self.assertFalse(supervisor.dispatch_ready_tasks(config, state, provider_report={}))
            self.assertEqual(
                [event["task_id"] for event in self._read_queue_events(queue_path)],
                ["TASK-P1", "TASK-UNMARKED"],
            )

            # Simulated restart with fresh in-memory state reading persisted temp queue
            restarted_state: dict[str, object] = {"queue": {"events": {}}, "workers": {}, "seen_event_keys": {}}
            self.assertFalse(supervisor.dispatch_ready_tasks(config, restarted_state, provider_report={}))
            self.assertEqual(
                [event["task_id"] for event in self._read_queue_events(queue_path)],
                ["TASK-P1", "TASK-UNMARKED"],
            )

            # Expanding capacity after restart dispatches only the remaining P3 task once
            config["ready_dispatcher"]["max_tasks_per_agent"] = 3  # type: ignore[index]
            self.assertTrue(supervisor.dispatch_ready_tasks(config, restarted_state, provider_report={}))
            self.assertEqual(
                [event["task_id"] for event in self._read_queue_events(queue_path)],
                ["TASK-P1", "TASK-UNMARKED", "TASK-P3"],
            )
            self.assertFalse(supervisor.dispatch_ready_tasks(config, restarted_state, provider_report={}))
            self.assertEqual(
                [event["task_id"] for event in self._read_queue_events(queue_path)],
                ["TASK-P1", "TASK-UNMARKED", "TASK-P3"],
            )


class AcceptanceReviewerHandoverRuntimeTests(
    __import__("control_plane.tests.test_acceptance_collection_transfer", fromlist=["AcceptanceCollectionBoard"]).AcceptanceCollectionBoard,
):
    """Isolated dispatch tests proving only the new reviewer is dispatched once and late rulings fail."""

    def _dispatcher_config(self):
        place = self.root.parent
        agents = {}
        for name in ("Antigravity2", "Claude2", "Codex", "Claude", "Gemini"):
            agents[name.lower()] = {
                "id": name.lower(),
                "display_name": name,
                "provider": name.lower(),
                "adapter": "file_inbox",
                "file_inbox_path": str(place / "inbox" / f"{name.lower()}.md"),
            }
        return {
            **self.config,
            "providers": {name.lower(): {} for name in ("Antigravity2", "Claude2", "Codex", "Claude", "Gemini")},
            "paths": {
                **self.config["paths"],
                "state_file": str(self.runtime),
                "event_queue": str(place / "events.jsonl"),
                "activity_log": str(place / "dispatch-log.jsonl"),
                "task_briefs_dir": str(self.briefs),
            },
            "agents": agents,
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "status_field": "status",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
                "handoffs_path": "handoffs",
            },
            "events": {"enqueue_runtime_events": True, "watch_assignee_changes": True, "review_statuses": ["review"]},
            "branch_strategy": {"worker_worktrees": {"enabled": True, "root": str(self.auto)}},
        }

    def test_handover_retires_old_queue_dispatches_new_reviewer_once_and_rejects_late_ruling(self) -> None:
        from control_plane.tests.test_acceptance_collection_transfer import NEW, OLD, REVIEWER, TASK
        from control_plane.infra import runtime_repo

        snap = self.api.review_request_snapshot(self.task(), None)
        res = self.command(
            "request-acceptance-review",
            [TASK, "Verify F-E01", "docs/e.md"],
            OLD,
            ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snap),
        )
        self.assertTrue(res.ok, res.error)
        req_id = self.task()["acceptance_review_request"]["request_id"]
        old_snap_json = json.dumps(snap)

        config = self._dispatcher_config()
        rt_state = runtime_repo.load_runtime_state(config)
        deliver_mock = mock.Mock(
            side_effect=lambda req: DeliveryResult(
                True, req.agent_id, req.provider, req.agent_id, True, False, run_id=f"run-{req.agent_id}-1"
            )
        )
        with (
            mock.patch.dict(
                "os.environ",
                {"ORCH_STATUS_ROOT": str(self.root), "ORCH_CANONICAL_ROOT": str(self.root)},
            ),
            mock.patch.object(supervisor, "build_adapter") as adapter_factory,
        ):
            adapter_factory.return_value.deliver = deliver_mock
            # Queue dispatch for the original reviewer before handover.
            self.assertTrue(supervisor.dispatch_ready_tasks(config, rt_state, provider_report={}))
            runtime_repo.save_runtime_state(config, rt_state)

            # Hand over the pending acceptance review to Claude.
            handover = self.command(
                "reassign", [TASK, OLD, "Claude", "Quota exhausted"], "Supervisor", **self.binding()
            )
            self.assertTrue(handover.ok, handover.error)
            new_snap = self.api.review_request_snapshot(self.task(), None)
            self.assertEqual(new_snap["reviewer"], "Claude")

            # First process_queue retires the stale Codex event without delivering it.
            self.assertTrue(supervisor.process_queue(config, rt_state, provider_report={}))
            self.assertEqual(deliver_mock.call_count, 0)
            # Next tick dispatches and delivers only Claude once.
            self.assertTrue(supervisor.dispatch_ready_tasks(config, rt_state, provider_report={}))
            self.assertTrue(supervisor.process_queue(config, rt_state, provider_report={}))
            runtime_repo.save_runtime_state(config, rt_state)

            self.assertEqual(deliver_mock.call_count, 1)
            delivered = deliver_mock.call_args.args[0]
            self.assertEqual(delivered.agent_id, "claude")
            self.assertEqual(delivered.metadata["dispatch_role"], "reviewer")
            self.assertEqual(delivered.metadata["dispatch_access"], "evidence_only")
            self.assertIn(req_id, delivered.message)
            self.assertIn('"reviewer": "Claude"', delivered.message)

            # Second tick must not re-dispatch Claude.
            self.assertFalse(supervisor.dispatch_ready_tasks(config, rt_state, provider_report={}))
            self.assertFalse(supervisor.process_queue(config, rt_state, provider_report={}))
            self.assertEqual(deliver_mock.call_count, 1)

            # Late decline/reopen by old reviewer (fenced or direct) must be rejected.
            old_env = {
                "ORCH_RUN_ID": "old-codex-run",
                "ORCH_DISPATCH_ROLE": "reviewer",
                "ORCH_DISPATCH_TASK_ID": TASK,
                "ORCH_DISPATCH_AGENT": REVIEWER,
                "ORCH_DISPATCH_CANDIDATE_SHA": self.candidate,
                "ORCH_DISPATCH_CANDIDATE_GENERATION": self.task()["candidate_generation"],
                "ACCEPTANCE_REVIEW_SNAPSHOT_JSON": old_snap_json,
                "ACCEPTANCE_REVIEW_REQUEST_ID": req_id,
            }
            self.assert_refused(
                lambda: self.command("decline-acceptance-review", [TASK, req_id, "late"], REVIEWER, **old_env),
                "Worker assignment changed",
            )
            self.assert_refused(
                lambda: self.command("reopen", [TASK, "late"], REVIEWER, **old_env),
                "Worker assignment changed",
            )
            self.assert_refused(
                lambda: self.command(
                    "decline-acceptance-review", [TASK, req_id, "late"], REVIEWER,
                    ACCEPTANCE_REVIEW_SNAPSHOT_JSON=old_snap_json, ACCEPTANCE_REVIEW_REQUEST_ID=req_id,
                ),
                "Only the assigned reviewer",
            )

            # Dispatched new reviewer settles the request cleanly.
            new_env = {}
            apply_worker_unit_env(new_env, config, "run-claude-1", delivered.metadata)
            decline = self.command(
                "decline-acceptance-review", [TASK, req_id, "No repair required"], "Claude",
                **new_env,
                ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(new_snap),
                ACCEPTANCE_REVIEW_REQUEST_ID=req_id,
            )
            self.assertTrue(decline.ok, decline.error)
            self.assertEqual(self.task()["acceptance_review_request"]["state"], "declined")
            self.assertEqual(self.task()["acceptance_review_request"]["resolved_by"], "Claude")

            # Settle worker and verify next dispatch routes to owner and allows transfer + completion.
            self.assertTrue(supervisor.poll_workers(config, rt_state, provider_report={}))
            runtime_repo.save_runtime_state(config, rt_state)
            self.assertTrue(self.command("reassign", [TASK, NEW, "Claude", "Transfer after ruling"], "Supervisor", **self.binding()).ok)
            rec = self.command(
                "record-acceptance", [TASK, "Verified"], NEW,
                ACCEPTANCE_EVIDENCE_JSON=json.dumps({"operational_acceptance_sha": self.merge}),
            )
            self.assertTrue(rec.ok, rec.error)
            self.assertEqual(self.task()["status"], "done")
