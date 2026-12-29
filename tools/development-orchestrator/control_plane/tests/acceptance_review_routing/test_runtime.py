from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from adapters.base import DeliveryRequest, DeliveryResult
from common import apply_worker_unit_env
from control_plane.domain import worker_lifecycle
from control_plane.domain.task_records import build_dispatch_event, task_is_dispatch_eligible_for_agent
from control_plane.infra import runtime_repo
from control_plane.runtime import supervisor_runtime as runtime
from control_plane.tests.test_supervisor_tick import recording_ports
from control_plane.usecases.task_board_commands import run_task_board_command
from orchestrator_test_support import DispatchEnvironmentIsolation

from .fixtures import acceptance_task, requested_task, snapshot


def report_task():
    task = acceptance_task()
    task.update(mutates_canonical=False, candidate_sha="not_applicable", candidate_branch="not_applicable",
                reviewed_sha="not_applicable", merge_sha="not_applicable")
    task.pop("ci_sha")
    task.pop("ci_status")
    return task


class ManagedAcceptanceReviewRuntime(DispatchEnvironmentIsolation, unittest.TestCase):
    """Actual policy/queue/admission/workspace/fence metadata; process delivery is mocked."""

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = {
            "paths": {"status_file": str(self.root / "ai-status.json"),
                      "event_queue": str(self.root / "events.jsonl"),
                      "activity_log": str(self.root / "activity.jsonl"),
                      "task_briefs_dir": str(self.root / "briefs"),
                      "state_file": str(self.root / "state.json")},
            "agents": {name.lower(): {"id": name.lower(), "display_name": name, "provider": name.lower(), "adapter": "codex"}
                       for name in ("Codex", "Codex2")},
            "providers": {},
            "branch_strategy": {"worker_worktrees": {"enabled": True}},
            "supervisor": {"helper_claim": {"enabled": False}},
            "ready_dispatcher": {"max_tasks_per_agent": 3},
        }
        self.task = requested_task()

    def request(self, task=None, agent="codex", reason="review_ready_dispatch"):
        return DeliveryRequest(agent, agent, "codex", "Review original acceptance task", self.task["id"], reason,
                               metadata={"mode": "execution", "task": deepcopy(task or self.task)})

    def start(self, request, state=None):
        return runtime.start_worker_for_request(self.config, state or {"workers": {}}, {}, request,
                                                queue_event_id="evt-original", attempt_count=1, event_id_for_log=None)

    def use_own_state_file(self):
        """A deployment for each case: nobody saw the runs of the one before end, so their names could not be used again."""
        self.config["paths"]["state_file"] = str(Path(tempfile.mkdtemp(dir=self.root)) / "state.json")

    def seed_board(self, task, *others):
        Path(self.config["paths"]["status_file"]).write_text(json.dumps({
            "sprint": "test", "objective": "Acceptance CI", "tasks": [task, *others], "blockers": [], "handoffs": [],
        }))

    def test_queued_owner_waits_for_reconciled_ci_and_recovers_evidence_only(self):
        task = acceptance_task()
        task.pop("mutates_canonical")  # Git candidates are required by default.
        report = {"providers": {}}

        def reconcile(ci_status):
            result = run_task_board_command(self.config, "reconcile-candidate", [task["id"]], environ={
                "AI_NAME": "Supervisor", "CANDIDATE_HEAD_SHA": task["candidate_sha"],
                "CANDIDATE_CI_STATUS": ci_status, "MERGE_SHA": "",
                **({"CANDIDATE_FULL_CHECK_STATUS": "success"} if ci_status == "success" else {}),
            })
            self.assertTrue(result.ok, result.error)
            live = runtime.load_status(self.config)["tasks"][0]
            self.assertEqual((live["ci_sha"], live["ci_status"]), (task["candidate_sha"], ci_status))
            self.assertEqual(live["status"], "in_progress" if ci_status == "failure" else "acceptance")

        for ci_status in ("running", "queued", "failure"):
            with (self.subTest(ci_status=ci_status),
                  mock.patch.object(runtime, "ensure_execution_workspace", return_value=(
                      self.root / "uat", task["candidate_branch"], "dev", "existing_worktree")) as provision,
                  mock.patch.object(runtime, "build_adapter") as adapter):
                self.config["paths"]["event_queue"] = str(self.root / f"{ci_status}.jsonl")
                self.use_own_state_file()
                self.seed_board(task)
                state = {"workers": {}, "queue": {"events": {}}}
                deliver = adapter.return_value.deliver
                deliver.return_value = DeliveryResult(True, "codex", "codex2", "codex", True, False, run_id="evidence")
                reconcile("success")
                self.assertTrue(runtime.dispatch_ready_tasks(self.config, state, report))
                event, = runtime.load_event_queue(self.config)
                self.assertEqual(event["reason"], "acceptance_ready_dispatch")
                reconcile(ci_status)
                self.assertTrue(runtime.process_queue(self.config, state, report))
                self.assertEqual(deliver.call_count, 0)
                provision.assert_not_called()
                record = runtime.queue_status(state, event["event_id"])
                if ci_status == "failure":
                    self.assertEqual(record["skip_reason"], "stale_dispatch_event")
                    continue
                self.assertEqual(record["error"], "dispatch_acceptance_review_changed")
                action = {"action": "dispatch_now", "task_id": task["id"], "reason": "Collect evidence"}
                self.assertFalse(runtime.apply_chair_task_action(self.config, state, action, report))
                for _ in range(2):
                    self.assertFalse(runtime.dispatch_ready_tasks(self.config, state, report))
                    self.assertFalse(runtime.process_queue(self.config, state, report))
                self.assertEqual(len(runtime.load_event_queue(self.config)), 1)
                reconcile("success")
                self.assertTrue(runtime.dispatch_ready_tasks(self.config, state, report))
                self.assertTrue(runtime.process_queue(self.config, state, report))
                deliver.assert_called_once()
                request = deliver.call_args.args[0]
                self.assertEqual(request.metadata["dispatch_access"], "evidence_only")
                self.assertEqual(request.metadata["dispatch_merge_sha"], task["merge_sha"])
                self.assertIn("Acceptance evidence only", request.message)
                self.assertIn(task["merge_sha"], request.message)

    def test_owner_without_worktrees_keeps_git_and_report_routes_distinct_on_retry(self):
        self.config["branch_strategy"]["worker_worktrees"]["enabled"] = False
        for canonical in (True, False):
            with self.subTest(canonical=canonical), mock.patch.object(runtime, "build_adapter") as adapter:
                task = acceptance_task() if canonical else report_task()
                self.seed_board(task)
                self.config["paths"]["event_queue"] = str(self.root / f"owner-{canonical}.jsonl")
                self.use_own_state_file()
                state = {"workers": {}, "queue": {"events": {}}}
                deliver = adapter.return_value.deliver
                deliver.side_effect = [
                    DeliveryResult(True, "codex", "codex2", "codex", True, False, run_id=run_id)
                    for run_id in ("first", "second")
                ]
                self.assertTrue(runtime.dispatch_ready_tasks(self.config, state, {"providers": {}}))
                self.assertTrue(runtime.process_queue(self.config, state, {}))
                parent = state["workers"]["first"]
                runtime.schedule_worker_retry(self.config, parent, "synthetic transient")
                due = datetime.fromisoformat(parent["next_retry_at"].replace("Z", "+00:00"))
                self.assertTrue(runtime.retry_due_workers(self.config, state, {}, due))
                self.assertEqual((parent["status"], deliver.call_count), ("retried", 2), parent.get("last_error"))
                for call in deliver.call_args_list:
                    request = call.args[0]
                    self.assertEqual(request.metadata["dispatch_role"], "owner")
                    self.assertEqual(request.message.count("Acceptance evidence only"), int(canonical))
                    if canonical:
                        self.assertEqual(request.metadata["dispatch_access"], "evidence_only")
                        self.assertEqual(request.metadata["dispatch_merge_sha"], task["merge_sha"])
                    else:
                        self.assertNotIn("dispatch_access", request.metadata)
                        self.assertNotIn("dispatch_merge_sha", request.metadata)

    def test_stale_development_retry_cannot_start_an_acceptance_owner(self):
        self.config["branch_strategy"]["worker_worktrees"]["enabled"] = False
        task = acceptance_task()
        self.seed_board({"id": task["id"], "owner": task["owner"], "reviewer": task["reviewer"], "status": "in_progress"})
        state = {"workers": {}, "queue": {"events": {}}}
        with mock.patch.object(runtime, "build_adapter") as adapter:
            deliver = adapter.return_value.deliver
            deliver.side_effect = [
                DeliveryResult(True, "codex", "codex2", "codex", True, False, run_id=run_id)
                for run_id in ("dev", "stale")
            ]
            self.assertTrue(runtime.dispatch_ready_tasks(self.config, state, {"providers": {}}))
            self.assertTrue(runtime.process_queue(self.config, state, {}))
            parent = state["workers"]["dev"]
            self.assertEqual(parent["request_snapshot"]["reason"], "owned_in_progress_dispatch")
            runtime.schedule_worker_retry(self.config, parent, "synthetic transient")
            due = datetime.fromisoformat(parent["next_retry_at"].replace("Z", "+00:00"))
            self.seed_board(task)
            self.assertTrue(runtime.retry_due_workers(self.config, state, {}, due))
            self.assertEqual(deliver.call_count, 1)
            self.assertEqual(parent["last_error"], "dispatch_acceptance_review_changed")

    @contextmanager
    def development_attempt(self, status, retry, *, before=None, during=None):
        """Drive the queue or its due retry, interleaving a board change with real provisioning."""
        task = {key: self.task[key] for key in ("id", "owner", "reviewer", "title", "phase", "artifacts",
                                                "acceptance", "depends_on", "last_update", "eligible_agents")}
        task.update(status=status, next="Develop", required_acceptance=["operational_acceptance_sha"],
                    execution_branch="codex2/c123")
        self.seed_board(task)
        Path(self.config["paths"]["event_queue"]).unlink(missing_ok=True)
        self.use_own_state_file()
        state = {"workers": {}, "queue": {"events": {}}}
        self.assertTrue(runtime.dispatch_ready_tasks(self.config, state, {"providers": {}}))
        event, = runtime.load_event_queue(self.config)
        reason = "owned_in_progress_dispatch" if status == "in_progress" else "owned_ready_dispatch"
        self.assertEqual(event["reason"], reason)
        provision = runtime.ensure_execution_workspace

        def workspace(*args):
            result = provision(*args)
            if self.config["branch_strategy"]["worker_worktrees"]["enabled"]:
                self.assertIn(result[3], {"created_worktree", "existing_worktree"})
            if during:
                during()
            return result

        with mock.patch.object(runtime, "build_adapter") as adapter:
            deliver = adapter.return_value.deliver
            deliver.side_effect = [
                DeliveryResult(True, "codex", "codex2", "codex", True, False, run_id=run_id)
                for run_id in ("dev", "second")
            ]
            if retry:
                self.assertTrue(runtime.process_queue(self.config, state, {}))
                parent = state["workers"]["dev"]
                runtime.schedule_worker_retry(self.config, parent, "synthetic transient")
                due = datetime.fromisoformat(parent["next_retry_at"].replace("Z", "+00:00"))
                deliver.reset_mock()
            if before:
                before()
            with mock.patch.object(runtime, "ensure_execution_workspace", side_effect=workspace) as prepare:
                if retry:
                    self.assertTrue(runtime.retry_due_workers(self.config, state, {}, due))
                else:
                    self.assertTrue(runtime.process_queue(self.config, state, {}))
            yield state, runtime.queue_status(state, event["event_id"]), deliver, prepare

    def test_development_dispatch_rejects_phase_change_and_requeues_merged_evidence(self):
        self.git(self.root, "init", "-b", "dev")
        self.git(self.root, "commit", "--allow-empty", "-m", "candidate")
        sha = self.git(self.root, "rev-parse", "HEAD")
        merge = self.task["merge_sha"]

        def command(name, actor, *args, **env):
            result = run_task_board_command(self.config, name, [self.task["id"], *args],
                                            environ={"AI_NAME": actor, **env})
            self.assertTrue(result.ok, result.error)

        def integrate():
            command("handoff", "Codex2", "Codex", "Review", CANDIDATE_SHA=sha, CANDIDATE_BRANCH="codex2/c123")
            command("approve", "Codex", "Approved", REVIEWED_SHA=sha)

        def reconcile():
            command("reconcile-candidate", "Supervisor", CANDIDATE_HEAD_SHA=sha,
                    CANDIDATE_CI_STATUS="success", CANDIDATE_FULL_CHECK_STATUS="success", MERGE_SHA=merge)

        def accept():
            integrate()
            reconcile()

        for status in ("in_progress", "todo"):
            for retry, timing in ((False, "before"), (False, "during"), (True, "before"),
                                  (True, "during"), (True, "integrating")):
                before, during = {"before": (accept, None), "during": (None, accept),
                                  "integrating": (integrate, reconcile)}[timing]
                with (self.subTest(status=status, retry=retry, timing=timing),
                      self.development_attempt(status, retry, before=before, during=during) as attempt):
                    state, record, deliver, prepare = attempt
                    self.assertEqual(deliver.call_count, 0)
                    self.assertEqual(prepare.call_count, int(timing == "during"))
                    if retry:
                        parent = state["workers"]["dev"]
                        self.assertEqual((parent["status"], parent["last_error"]),
                                         ("failed", "dispatch_acceptance_review_changed"))
                    if not retry and timing == "before":
                        self.assertEqual(record["skip_reason"], "stale_dispatch_event")
                    else:
                        self.assertEqual(record["status"], "failed")
                    if timing == "integrating":
                        self.assertEqual(runtime.load_status(self.config)["tasks"][0]["status"], "integrating")
                        reconcile()
                    self.assertEqual(runtime.load_status(self.config)["tasks"][0]["status"], "acceptance")
                    self.assertTrue(runtime.dispatch_ready_tasks(self.config, state, {"providers": {}}))
                    self.assertTrue(runtime.process_queue(self.config, state, {}))
                    deliver.assert_called_once()
                    request = deliver.call_args.args[0]
                    self.assertEqual(request.reason, "acceptance_ready_dispatch")
                    self.assertEqual(request.metadata["dispatch_access"], "evidence_only")
                    self.assertEqual(request.metadata["dispatch_merge_sha"], merge)
                    self.assertEqual(request.metadata["dispatch_candidate_sha"], sha)
                    self.assertIn("Acceptance evidence only", request.message)
                    self.assertIn(merge, request.message)

    def test_development_dispatch_rechecks_locked_phases_and_assignment(self):
        self.config["branch_strategy"]["worker_worktrees"]["enabled"] = False
        for change in ({"status": "review"}, {"status": "integrating"}, {"status": "done"},
                       {"status": "acceptance"}, {"status": "blocked"}, {"dispatch_hold_reason": "operator"},
                       {"non_dispatchable": True}, {"owner": "Gemini"},
                       {"eligible_agents": {"owner": [], "reviewer": ["Codex"]}},
                       {"id": "other"}):
            def update():
                self.seed_board({**runtime.load_status(self.config)["tasks"][0], **change})

            for retry, timing in ((True, "before"), (False, "during"), (True, "during")):
                with (self.subTest(change=change, retry=retry, timing=timing),
                      self.development_attempt("in_progress", retry, **{timing: update}) as attempt):
                    state, record, deliver, prepare = attempt
                    self.assertEqual(deliver.call_count, 0)
                    self.assertEqual(prepare.call_count, int(timing == "during"))
                    self.assertEqual(record["status"], "failed")
                    if retry:
                        self.assertEqual(state["workers"]["dev"]["status"], "failed")
                        later = datetime.now(timezone.utc) + timedelta(days=1)
                        self.assertFalse(runtime.retry_due_workers(self.config, state, {}, later))
                    self.assertFalse(runtime.process_queue(self.config, state, {}))

    def test_development_dispatch_cannot_treat_locked_phases_as_configured_owner_work(self):
        self.config["branch_strategy"]["worker_worktrees"]["enabled"] = False
        locked = ["review", "integrating", "acceptance", "done"]
        self.config["ready_dispatcher"].update(owned_statuses=locked, review_statuses=["custom_review"],
                                               acceptance_statuses=["custom_uat"])
        for status in locked:
            def lock():
                self.seed_board({**runtime.load_status(self.config)["tasks"][0], "status": status})

            with self.subTest(status=status), self.development_attempt("in_progress", True, before=lock) as attempt:
                state, _, deliver, prepare = attempt
                self.assertEqual(state["workers"]["dev"]["status"], "failed")
                prepare.assert_not_called()
                self.assertEqual(deliver.call_count, 0)

    def test_development_dispatch_keeps_first_and_retry_in_development(self):
        self.config["branch_strategy"]["worker_worktrees"]["enabled"] = False
        for status in ("in_progress", "todo", "backlog"):
            for retry in (False, True):
                with self.subTest(status=status, retry=retry), self.development_attempt(status, retry) as attempt:
                    state, _, deliver, prepare = attempt
                    prepare.assert_called_once()
                    deliver.assert_called_once()
                    request = deliver.call_args.args[0]
                    self.assertNotIn("dispatch_access", request.metadata)
                    self.assertNotIn("dispatch_merge_sha", request.metadata)
                    self.assertNotIn("Acceptance evidence only", request.message)
                    if retry:
                        self.assertEqual(state["workers"]["dev"]["status"], "retried")

    def test_development_dispatch_retry_after_owner_starts_a_ready_task(self):
        self.config["branch_strategy"]["worker_worktrees"]["enabled"] = False

        def start():
            result = run_task_board_command(self.config, "start", [self.task["id"], "Started"],
                                            environ={"AI_NAME": "Codex2"})
            self.assertTrue(result.ok, result.error)

        with self.development_attempt("todo", True, before=start) as (state, _, deliver, _):
            self.assertEqual(runtime.load_status(self.config)["tasks"][0]["status"], "in_progress")
            self.assertEqual(state["workers"]["dev"]["status"], "retried")
            deliver.assert_called_once()
            self.assertNotIn("dispatch_access", deliver.call_args.args[0].metadata)

    def test_development_dispatch_direct_call_without_board_or_queue(self):
        self.config["branch_strategy"]["worker_worktrees"]["enabled"] = False
        request = self.request({"id": self.task["id"]}, "codex2", "owned_ready_dispatch")
        with mock.patch.object(runtime, "build_adapter") as adapter:
            adapter.return_value.deliver.return_value = DeliveryResult(
                True, "codex", "codex2", "codex", True, False, run_id="dev")
            started, error, _ = runtime.start_worker_for_request(
                self.config, {"workers": {}}, {}, request, queue_event_id=None, attempt_count=1, event_id_for_log=None)
            self.assertTrue(started, error)
            adapter.return_value.deliver.assert_called_once()

    def test_owner_rechecks_ci_and_report_mode_after_workspace_io(self):
        candidate = acceptance_task()
        for task, change in ((candidate, {"ci_status": "running"}), (candidate, {"ci_status": "queued"}),
                             (report_task(), {"mutates_canonical": True})):
            current = {**task, **change}
            with (self.subTest(change=change),
                  mock.patch.object(runtime, "load_status", side_effect=[{"tasks": [task]}, {"tasks": [current]}]),
                  mock.patch.object(runtime, "ensure_task_brief"),
                  mock.patch.object(runtime, "ensure_execution_workspace", return_value=(
                      self.root / "uat", task["candidate_branch"], "dev", "existing_worktree")) as provision,
                  mock.patch.object(runtime, "build_adapter") as adapter):
                request = self.request(task, "codex2", "acceptance_ready_dispatch")
                adapter.return_value.deliver.return_value = DeliveryResult(
                    True, "codex", "codex2", "codex", True, False, run_id="stale")
                self.assertEqual(self.start(request)[1], "dispatch_acceptance_review_changed")
                provision.assert_called_once()
                adapter.assert_not_called()

    def test_frozen_owner_is_evidence_only_and_cannot_run_after_a_source_change(self):
        task = acceptance_task()
        task["write_scopes"] = ["service.py"]
        request = self.request(task, "codex2", "acceptance_ready_dispatch")
        result = DeliveryResult(True, "codex", "codex2", "codex", True, False, run_id="evidence")
        state = {"workers": {}}
        with (mock.patch.object(runtime, "load_status", return_value={"tasks": [task]}),
              mock.patch.object(runtime, "ensure_task_brief"),
              mock.patch.object(runtime, "ensure_execution_workspace", return_value=(
                  self.root / "uat", task["candidate_branch"], "dev", "existing_worktree")),
              mock.patch.object(runtime, "build_adapter") as adapter):
            adapter.return_value.deliver.return_value = result
            self.assertTrue(self.start(request, state)[0])
        meta = state["workers"]["evidence"]["request_snapshot"]["metadata"]
        self.assertEqual(meta["dispatch_access"], "evidence_only")
        self.assertEqual(meta["dispatch_merge_sha"], task["merge_sha"])
        self.assertEqual(meta["dispatch_role"], "owner")
        self.assertIn("Do not edit product sources", request.message)
        changed = {**task, "merge_sha": "9" * 40}
        with (mock.patch.object(runtime, "load_status", side_effect=[{"tasks": [task]}, {"tasks": [changed]}]),
              mock.patch.object(runtime, "ensure_task_brief"),
              mock.patch.object(runtime, "ensure_execution_workspace", return_value=(
                  self.root / "uat", task["candidate_branch"], "dev", "existing_worktree")),
              mock.patch.object(runtime, "build_adapter") as adapter):
            self.assertEqual(self.start(request)[1], "dispatch_acceptance_review_changed")
            adapter.assert_not_called()

    @contextmanager
    def scheduled_acceptance_retry(self, role):
        self.use_own_state_file()
        if role == "owner":
            task = acceptance_task()
            reason = "acceptance_ready_dispatch"
            workspace = (self.root / "uat", task["candidate_branch"], "dev", "existing_worktree")
        else:
            task = requested_task()
            reason = "review_ready_dispatch"
            workspace = (self.root / "reviews", task["candidate_sha"], "dev", "existing_review_worktree")
        # Real queue events carry a projection, not the full board or its CI fields.
        event = build_dispatch_event(task, task[role], reason, {task["id"]: task})
        request = self.request(event["task"], event["target_agent"].lower(), event["reason"])
        state = {"workers": {}}
        with (mock.patch.object(runtime, "load_status", return_value={"tasks": [task]}),
              mock.patch.object(runtime, "ensure_task_brief"),
              mock.patch.object(runtime, "ensure_execution_workspace", return_value=workspace) as provision,
              mock.patch.object(runtime, "build_adapter") as adapter):
            deliver = adapter.return_value.deliver
            deliver.side_effect = [
                DeliveryResult(True, "codex", request.agent_id, "codex", True, False, run_id=run_id)
                for run_id in ("first", "second")
            ]
            self.assertTrue(self.start(request, state)[0])
            parent = state["workers"]["first"]
            runtime.schedule_worker_retry(self.config, parent, "synthetic transient")
            self.assertEqual(parent["status"], "retry_backoff")
            due = datetime.fromisoformat(parent["next_retry_at"].replace("Z", "+00:00"))
            yield task, state, due, deliver, provision

    def test_due_acceptance_retry_replaces_only_its_parent_and_remains_evidence_only(self):
        for role in ("owner", "reviewer"):
            with self.subTest(role=role), self.scheduled_acceptance_retry(role) as (task, state, due, deliver, _):
                parent = state["workers"]["first"]
                self.assertFalse(runtime.retry_due_workers(self.config, state, {}, due - timedelta(seconds=1)))
                self.assertEqual((parent["status"], deliver.call_count), ("retry_backoff", 1))
                self.assertTrue(runtime.retry_due_workers(self.config, state, {}, due))
                self.assertEqual((parent["status"], deliver.call_count), ("retried", 2), parent.get("last_error"))
                child = state["workers"][parent["superseded_by_run_id"]]
                self.assertEqual(child["parent_run_id"], "first")
                self.assertEqual(child["queue_event_id"], parent["queue_event_id"])
                self.assertEqual((child["attempt_count"], child["retry_count"]), (2, 1))
                meta = child["request_snapshot"]["metadata"]
                self.assertEqual(meta["dispatch_role"], role)
                self.assertEqual(meta["dispatch_access"], "evidence_only")
                self.assertEqual(meta["dispatch_merge_sha"], task["merge_sha"])
                self.assertEqual(meta["dispatch_candidate_sha"], task["candidate_sha"])
                self.assertEqual(meta["dispatch_candidate_generation"], task["candidate_generation"])
                self.assertFalse(runtime.retry_due_workers(self.config, state, {}, due))
                self.assertEqual(deliver.call_count, 2)

    def test_due_owner_retry_rechecks_prior_wait_and_releases_stale_event(self):
        with self.scheduled_acceptance_retry("owner") as (task, state, due, deliver, provision):
            parent = state["workers"]["first"]
            record = runtime.queue_status(state, parent["queue_event_id"])
            record["status"] = "started"
            # New evidence allowed the first attempt, but it failed before reporting progress.
            prior = deepcopy(task)
            prior["acceptance_evidence"]["previous_gate"] = "A"
            previous = dict(run_id="previous", task_id=task["id"], agent_id="codex2", status="running")
            state["workers"]["previous"] = previous
            self.assertTrue(runtime.consume_progress_outcome(
                self.config, previous, {"outcome": "progress"}, now=due - timedelta(seconds=30),
                state=state, task=prior))
            provision.side_effect = lambda *_: task.update(prior) or mock.DEFAULT
            with mock.patch.object(worker_lifecycle, "datetime") as clock:
                clock.now.return_value = due
                self.assertTrue(runtime.retry_due_workers(self.config, state, {}, due))
            self.assertEqual(provision.call_count, 2)
            deliver.assert_called_once()
            self.assertFalse(runtime.is_active_worker(parent))
            self.assertEqual((record["status"], record["error"]), ("failed", "acceptance_redispatch_deferred"))

    def test_parent_id_alone_cannot_bypass_acceptance_exclusion(self):
        for role in ("owner", "reviewer"):
            with self.subTest(role=role), self.scheduled_acceptance_retry(role) as (_, state, _, deliver, _):
                parent = state["workers"]["first"]
                request = runtime.request_for_worker(self.config, parent)
                started, error, _ = runtime.start_worker_for_request(
                    self.config, state, {}, request, queue_event_id=parent["queue_event_id"],
                    attempt_count=2, event_id_for_log=None, parent_run_id=parent["run_id"],
                    delivery_mode_override="file_inbox", activity_type="worker_fallback_started")
                self.assertFalse(started)
                self.assertEqual(error, "dispatch_original_task_active")
                self.assertEqual((parent["status"], deliver.call_count), ("retry_backoff", 1))

    def test_due_acceptance_retry_still_defers_under_resource_pressure(self):
        for role in ("owner", "reviewer"):
            with self.subTest(role=role), self.scheduled_acceptance_retry(role) as (_, state, due, deliver, _):
                state["resource_guard"] = {"memory_pressure_some_avg10": 90}
                self.assertTrue(runtime.retry_due_workers(self.config, state, {}, due))
                parent = state["workers"]["first"]
                self.assertEqual((parent["status"], deliver.call_count), ("retry_backoff", 1))
                state["resource_guard"].clear()
                resume = datetime.fromisoformat(parent["next_retry_at"].replace("Z", "+00:00"))
                self.assertTrue(runtime.retry_due_workers(self.config, state, {}, resume))
                self.assertEqual((parent["status"], deliver.call_count), ("retried", 2))

    def test_acceptance_retry_cannot_displace_another_worker_or_backoff_sibling(self):
        for role in ("owner", "reviewer"):
            for status in ("running", "retry_backoff"):
                with self.subTest(role=role, status=status), self.scheduled_acceptance_retry(role) as (
                        task, state, due, deliver, _):
                    parent = state["workers"]["first"]
                    # A lower-id sibling survives the queue's newer-run check.
                    other = {"task_id": task["id"], "status": status, "run_id": "earlier",
                             "agent_id": "codex" if role == "owner" else "codex2",
                             "queue_event_id": "other" if status == "running" else parent["queue_event_id"],
                             "next_retry_at": (due + timedelta(minutes=1)).isoformat()}
                    state["workers"]["earlier"] = other
                    self.assertTrue(runtime.retry_due_workers(self.config, state, {}, due))
                    self.assertEqual((parent["status"], parent["last_error"]), ("failed", "dispatch_original_task_active"))
                    self.assertEqual((other["status"], deliver.call_count), (status, 1))

    def test_acceptance_retry_rechecks_parent_after_workspace_io(self):
        for role in ("owner", "reviewer"):
            for change in ({"status": "running"}, {"queue_event_id": "replacement"}, {"run_id": "replacement"},
                           {"task_id": "other"}, {"agent_id": "other"}):
                with self.subTest(role=role, change=change), self.scheduled_acceptance_retry(role) as (
                        _, state, due, deliver, provision):
                    parent = state["workers"]["first"]
                    provision.side_effect = lambda *_: parent.update(change) or mock.DEFAULT
                    self.assertTrue(runtime.retry_due_workers(self.config, state, {}, due))
                    self.assertEqual(parent["last_error"], "dispatch_original_task_active")
                    self.assertEqual(deliver.call_count, 1)

    def test_acceptance_retry_requires_current_evidence_and_dispatch_gates(self):
        for role in ("owner", "reviewer"):
            replacement = {**requested_task()["acceptance_review_request"], "request_id": "replacement"}
            changed = "dispatch_acceptance_review_changed"
            candidate_error = "dispatch_candidate_changed" if role == "reviewer" else changed
            for change, error in (
                    ({"merge_sha": "a" * 40}, changed), ({"acceptance_review_request": replacement}, changed),
                    ({"dispatch_hold_reason": "operator"}, changed), ({"external_gate": True}, changed),
                    ({"reviewed_sha": "a" * 40}, changed), ({"ci_status": "failure"}, changed),
                    ({"ci_status": "running"}, changed), ({"ci_status": "queued"}, changed),
                    ({"ci_sha": "a" * 40}, changed), ({"mutates_canonical": False}, changed),
                    ({"candidate_sha": "a" * 40}, candidate_error), ({"candidate_generation": "new"}, candidate_error),
                    ({role: "Gemini"}, "dispatch_role_contract_changed"),
                    ({"eligible_agents": {"owner": [], "reviewer": []}}, "dispatch_role_contract_changed")):
                with self.subTest(role=role, change=change), self.scheduled_acceptance_retry(role) as (
                        task, state, due, deliver, _):
                    task.update(change)
                    self.assertTrue(runtime.retry_due_workers(self.config, state, {}, due))
                    parent = state["workers"]["first"]
                    self.assertEqual((parent["status"], parent["last_error"]), ("failed", error))
                    self.assertEqual(deliver.call_count, 1)

    def test_unchanged_evidence_wait_survives_reload_and_new_evidence_wakes_immediately(self):
        task = acceptance_task()
        state = {"workers": {}, "queue": {"events": {}}}
        for attempt in range(2):
            state = runtime_repo.migrate_state(state)
            worker = {"run_id": str(attempt), "task_id": task["id"], "agent_id": "codex2", "status": "running"}
            state["workers"][worker["run_id"]] = worker
            task["next"] = f"Still waiting, attempt {attempt}"
            self.assertTrue(runtime.consume_progress_outcome(
                self.config, worker, {"outcome": "progress", "summary": task["next"]},
                now=datetime(2099, 1, 1, 0, attempt * 3, tzinfo=timezone.utc),
                state=state, task=task, task_map={task["id"]: task}))
            self.assertEqual(worker["progress_streak"], attempt + 1)
        with (mock.patch.object(runtime, "load_status", return_value={"tasks": [task]}),
              mock.patch.object(runtime, "load_event_queue", return_value=[]),
              mock.patch.object(runtime, "queue_delivery_event", return_value=True) as queue):
            task["last_update"] = "2099-01-01T00:04:00Z"
            runtime.dispatch_ready_tasks(self.config, state, provider_report={})
            queue.assert_not_called()
            task["acceptance_evidence"]["previous_gate"] = "new-receipt"
            task["dispatch_hold_reason"] = "operator"
            runtime.dispatch_ready_tasks(self.config, state, provider_report={})
            queue.assert_not_called()
            task.pop("dispatch_hold_reason")
            runtime.dispatch_ready_tasks(self.config, state, provider_report={})
            queue.assert_called_once()
            self.assertEqual(queue.call_args.args[1]["reason"], "acceptance_ready_dispatch")

    def test_owner_redispatch_rechecks_evidence_at_delivery(self):
        for phase, second, receipt, send in (
            ("queued", 10, "B", True),
            ("queued", 10.5, "A", False),
            ("queued", 11, "A", False),
            ("capacity", 119.5, "A", False),
            ("workspace", 11, "A", False),
            ("workspace", 11, "C", True),
            ("workspace", 120, "A", True),
        ):
            with self.subTest(phase=phase, second=second, receipt=receipt):
                self.check_owner_redispatch(phase, second, receipt, send)

    def check_owner_redispatch(self, phase, second, receipt, send):
        task = acceptance_task()
        config = self.config
        # A deployment each: the run of the case before never ended, so its name could not be used again.
        case = self.root / f"{phase}-{second}-{receipt}"
        config["paths"].update(state_file=str(case / "state.json"), event_queue=str(case / "events.jsonl"))
        start = datetime(2099, 1, 1, tzinfo=timezone.utc)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return start + timedelta(seconds=elapsed)

        def publish(value):
            task["acceptance_evidence"]["previous_gate"] = value
            # The board timestamp has only second precision, even for distinct receipts.
            task["last_update"] = Clock.now().replace(microsecond=0).isoformat()
            self.seed_board(task)

        def provision(*args):
            nonlocal elapsed
            if phase == "workspace" and elapsed == 10:
                elapsed = second
                publish(receipt)
            return self.root / "uat", task["candidate_branch"], "dev", "existing_worktree"

        with (mock.patch.object(worker_lifecycle, "datetime", Clock), mock.patch.object(runtime_repo, "datetime", Clock),
              mock.patch.object(runtime, "datetime", Clock),
              mock.patch.object(runtime, "ensure_execution_workspace", side_effect=provision),
              mock.patch.object(runtime, "build_adapter") as adapter):
            deliver = adapter.return_value.deliver
            deliver.return_value = DeliveryResult(True, "codex", "codex2", "codex", True, False, run_id="next")
            elapsed = 0
            publish("A")
            state = runtime_repo.default_state()
            previous = dict(run_id="previous", task_id=task["id"], agent_id="codex2", status="running")
            state["workers"]["previous"] = previous
            self.assertTrue(runtime.consume_progress_outcome(
                config, previous, {"outcome": "progress"}, now=Clock.now(), state=state, task=task))
            runtime_repo.save_runtime_state(config, state)

            elapsed = 119 if phase == "capacity" else 10
            state = runtime_repo.load_runtime_state(config)
            publish("B")
            self.assertTrue(runtime.dispatch_ready_tasks(config, state, {"providers": {}}))
            event, = runtime.load_event_queue(config)
            if phase == "capacity":
                # The capacity retry is later than the original evidence deadline.
                state["resource_guard"]["memory_pressure_some_avg10"] = 90
                self.assertTrue(runtime.process_queue(config, state, {}))
                self.assertEqual(runtime.queue_status(state, event["event_id"])["status"], "waiting_capacity")
                state["resource_guard"].clear()
            if phase in ("queued", "capacity"):
                elapsed = second
                publish(receipt)
            self.assertTrue(runtime.process_queue(config, state, {}))
            self.assertEqual(elapsed, second)
            if not send:
                self.assertEqual(deliver.call_count, 0)
                record = runtime.queue_status(state, event["event_id"])
                self.assertEqual((record["status"], record["skip_reason"]), ("completed", "stale_dispatch_event"))
                self.assertFalse({"error", "blocked_reason", "next_retry_at"}.intersection(record))
                self.assertFalse(runtime.outstanding_delivery_indexes(config, state)[1])
                # Leave the old event on disk. It must neither run nor reserve the task on reload.
                runtime_repo.save_runtime_state(config, state)
                elapsed = 119.9
                state = runtime_repo.load_runtime_state(config)
                self.assertFalse(runtime.dispatch_ready_tasks(config, state, {"providers": {}}))
                self.assertFalse(runtime.process_queue(config, state, {}))
                elapsed = 120
                self.assertTrue(runtime.dispatch_ready_tasks(config, state, {"providers": {}}))
                self.assertTrue(runtime.process_queue(config, state, {}))
                self.assertNotEqual(state["workers"]["next"]["queue_event_id"], event["event_id"])
            deliver.assert_called_once()
            meta = deliver.call_args.args[0].metadata
            self.assertEqual((meta["dispatch_access"], meta["dispatch_merge_sha"]), ("evidence_only", task["merge_sha"]))

    def test_full_lane_redispatch_across_watch_ticks(self):
        for slots, second, change, preempt in (
            (1, 660, None, False), (1, 662, None, False), (3, 662, None, False),
            (1, 662, "evidence", True), (1, 662, "queued", False), (1, 840, None, True),
            (1, 660, "evidence", False), (3, 662, "evidence", True), (3, 840, None, True),
            (3, 839, "note", False),
        ):
            with self.subTest(slots=slots, second=second, change=change):
                # One more worker than the cap: the acceptance wait plus a full lane.
                self.config["supervisor"]["max_worker_history"] = slots
                self.check_full_lane_tick(slots, second, change, preempt)

    def test_full_lane_redispatch_at_default_history_limit(self):
        # 200 independent waits and a developer must survive the same tick.
        self.check_full_lane_tick(1, 662, None, False, extra_waits=199)

    def check_full_lane_tick(self, slots, second, change, preempt, *, extra_waits=0):
        config = self.config
        config["ready_dispatcher"]["max_tasks_per_agent"] = slots
        config["branch_strategy"]["worker_worktrees"]["enabled"] = False
        config["schema"] = {"tasks_path": "tasks", "handoffs_path": "handoffs", "task_id_field": "id",
                            "status_field": "status", "assignee_field": "owner", "reviewer_field": "reviewer"}
        case = self.root / f"{slots}-{second}-{change}"
        config["paths"].update(state_file=str(case / "state.json"), event_queue=str(case / "events.jsonl"),
                               approval_queue=str(case / "approvals.json"))
        task = acceptance_task()
        dev = [dict(id=f"DEV{i}", status="in_progress", owner="Codex2", reviewer="Codex") for i in range(slots)]
        self.seed_board(task, *dev)
        start = datetime(2099, 1, 1, tzinfo=timezone.utc)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return start + timedelta(seconds=elapsed)

        # Keep the real watch scan, both polls, queue and persistence. No external automation or processes.
        ports = replace(
            recording_ports([], focus_mode="execution"), utc_now=runtime.utc_now, load_status=runtime.load_status,
            load_runtime_state=runtime_repo.load_runtime_state, save_runtime_state=runtime_repo.save_runtime_state,
            load_provider_report=lambda _: {"providers": {}}, run_scan=runtime.run_scan,
            poll_workers=runtime.poll_workers, reconcile_queue_records=runtime.reconcile_queue_records,
            prune_event_queue=runtime.prune_event_queue, dispatch_ready_tasks=runtime.dispatch_ready_tasks,
            process_queue=runtime.process_queue, trim_worker_history=runtime.trim_worker_history,
        )
        runner = runtime.SupervisorTickRunner(ports)
        options = runtime.SupervisorTickOptions(watch=True, manage_pid_file=False)
        with (mock.patch.object(worker_lifecycle, "datetime", Clock), mock.patch.object(runtime_repo, "datetime", Clock),
              mock.patch.object(runtime, "datetime", Clock), mock.patch("common.datetime", Clock),
              mock.patch.object(runtime, "pid_is_alive", return_value=True),
              mock.patch.object(runtime, "terminate_worker_pid") as stop,
              mock.patch.object(runtime, "build_adapter") as adapter):
            for elapsed, due in ((0, 120), (120, 360), (360, 840)):
                state = runtime_repo.load_runtime_state(config)
                worker = dict(run_id=str(elapsed), task_id=task["id"], agent_id="codex2", status="running")
                state["workers"][worker["run_id"]] = worker
                self.assertTrue(runtime.consume_progress_outcome(
                    config, worker, {"outcome": "progress"}, now=Clock.now(), state=state, task=task))
                self.assertEqual(runtime.parse_runtime_timestamp(worker["redispatch_after"]), start + timedelta(seconds=due))
                runtime_repo.save_runtime_state(config, state)

            elapsed = 361
            if extra_waits:
                state = runtime_repo.load_runtime_state(config)
                for i in range(extra_waits):
                    other = dict(acceptance_task(), id=f"OTHER-{i}")
                    worker = dict(run_id=other["id"], task_id=other["id"], agent_id="codex2")
                    state["workers"][worker["run_id"]] = worker
                    self.assertTrue(runtime.consume_progress_outcome(
                        config, worker, {"outcome": "progress"}, now=Clock.now(), state=state, task=other))
                runtime_repo.save_runtime_state(config, state)
            deliver = adapter.return_value.deliver
            deliver.side_effect = lambda request: DeliveryResult(
                True, "codex", "codex", "codex2", True, False, pid=2**22 + 1,
                run_id=f"codex2-{Clock.now():%Y%m%dT%H%M%SZ}-{request.task_id}")
            self.assertTrue(runner.run(config, options).saved)
            self.assertEqual([call.args[0].task_id for call in deliver.call_args_list], [d["id"] for d in dev])
            stop.assert_not_called()
            deliver.reset_mock()
            saved = runtime_repo.load_runtime_state(config)
            self.assertEqual(len(saved["workers"]), slots + 1 + extra_waits)
            self.assertEqual(runtime.parse_runtime_timestamp(saved["workers"]["360"]["redispatch_after"]),
                             start + timedelta(seconds=840))

            elapsed = second
            if change == "evidence":
                task["acceptance_evidence"]["previous_gate"] = "new"
            elif change == "queued":
                task["ci_status"] = "queued"
            elif change == "note":
                task.update(next="Still waiting", last_update=runtime.utc_now())
            self.seed_board(task, *dev)
            state = runtime_repo.load_runtime_state(config)
            for worker in state["workers"].values():
                if worker["status"] == "running":
                    worker["last_event_at"] = Clock.now().isoformat()
            runtime_repo.save_runtime_state(config, state)
            self.assertTrue(runner.run(config, options).saved)
            sent = [call.args[0] for call in deliver.call_args_list]
            self.assertEqual((stop.call_count, [r.task_id for r in sent]), (1, [task["id"]]) if preempt else (0, []))
            if preempt:
                self.assertEqual(sent[0].reason, "acceptance_ready_dispatch")
                self.assertEqual(sent[0].metadata["dispatch_access"], "evidence_only")
                self.assertEqual(sent[0].metadata["dispatch_merge_sha"], task["merge_sha"])
            saved = runtime_repo.load_runtime_state(config)
            self.assertEqual(runtime.parse_runtime_timestamp(saved["last_scan_at"]), Clock.now())
            running = [w for w in saved["workers"].values() if w["status"] == "running"]
            self.assertEqual(len(running), slots)

    def test_full_lane_cannot_preempt_for_acceptance_busy_on_another_agent(self):
        self.config["ready_dispatcher"]["max_tasks_per_agent"] = 1
        for task, target, other in ((acceptance_task(), "codex2", "codex"), (requested_task(), "codex", "codex2")):
            worker = dict(task_id="DEV", agent_id=target, status="running",
                          request_snapshot={"reason": "owned_in_progress_dispatch"})
            state = {"workers": {"dev": worker}}
            task_map = {task["id"]: task}
            self.assertTrue(runtime.higher_priority_ready_task_exists(self.config, worker, task_map, state=state))
            for busy in ("active", "pending"):
                with (self.subTest(target=target, busy=busy),
                      mock.patch.object(runtime, "load_event_queue", return_value=[]) as queue):
                    state = {"workers": {"dev": worker}}
                    if busy == "active":
                        state["workers"]["other"] = dict(task_id=task["id"], agent_id=other, status="running")
                    else:
                        queue.return_value = [dict(event_id="other", task_id=task["id"], target_agent=other)]
                    self.assertFalse(runtime.higher_priority_ready_task_exists(self.config, worker, task_map, state=state))
                    review = dict(id="REVIEW", status="review", reviewer=runtime.display_name_for(self.config, target))
                    self.assertTrue(runtime.higher_priority_ready_task_exists(
                        self.config, worker, {**task_map, review["id"]: review}, state=state))

    def test_redispatch_after_evidence_returns_to_a_at_b_expiry_across_ticks(self):
        self.config["branch_strategy"]["worker_worktrees"]["enabled"] = False
        task = acceptance_task()
        self.seed_board(task)
        start = datetime(2099, 1, 1, tzinfo=timezone.utc)
        with (mock.patch.object(runtime_repo, "datetime") as storage_clock,
              mock.patch.object(worker_lifecycle, "datetime") as dispatch_clock,
              mock.patch.object(runtime, "build_adapter") as adapter):
            deliver = adapter.return_value.deliver
            deliver.side_effect = [
                DeliveryResult(True, "codex", "codex2", "codex", True, False, run_id=str(i)) for i in range(4)
            ]
            ticks = ((0, "A", 120), (120, None, 240), (140, "B", 120), (260, "A", None))
            for i, (second, evidence, delay) in enumerate(ticks):
                now = start + timedelta(seconds=second)
                storage_clock.now.return_value = dispatch_clock.now.return_value = now
                if evidence:
                    result = run_task_board_command(self.config, "record-acceptance", [task["id"], "receipt"], environ={
                        "AI_NAME": "Codex2", "ACCEPTANCE_EVIDENCE_JSON": json.dumps({"previous_gate": evidence}),
                    })
                    self.assertTrue(result.ok, result.error)
                state = runtime_repo.load_runtime_state(self.config)
                runtime.dispatch_ready_tasks(self.config, state, {"providers": {}})
                runtime.process_queue(self.config, state, {})
                self.assertEqual(deliver.call_count, i + 1, second)
                worker = state["workers"][str(i)]
                metadata = worker["request_snapshot"]["metadata"]
                self.assertEqual(metadata["dispatch_access"], "evidence_only")
                if delay is None:
                    break
                env = {"AI_NAME": "Codex2"}
                apply_worker_unit_env(env, self.config, str(i), metadata)
                result = run_task_board_command(self.config, "progress", [task["id"], "waiting"], environ=env)
                self.assertTrue(result.ok, result.error)
                self.assertTrue(runtime.finalize_exited_worker(
                    self.config, state, worker, current_mode="execution", task_status="acceptance",
                    expected_completion_statuses=set(), now=now))
                self.assertEqual(runtime.parse_runtime_timestamp(worker["redispatch_after"]),
                                 now + timedelta(seconds=delay))
                runtime.reconcile_queue_records(self.config, state)
                runtime.prune_event_queue(self.config, state)
                runtime_repo.save_runtime_state(self.config, state)

    def test_redispatch_same_second_progress_replaces_only_its_own_timer_once(self):
        task = acceptance_task()
        now = datetime(2099, 1, 1, tzinfo=timezone.utc)
        state = runtime_repo.default_state()
        workers = state["workers"]
        receipt = {"outcome": "progress", "summary": "waiting"}
        for run_id, evidence in (("z-first", "A"), ("a-second", "B")):
            task["acceptance_evidence"]["previous_gate"] = evidence
            worker = {"run_id": run_id, "task_id": task["id"], "agent_id": "codex2"}
            workers[run_id] = worker
            self.assertTrue(runtime.consume_progress_outcome(
                self.config, worker, receipt, now=now, state=state, task=task))
            if evidence == "A":
                workers["peer"] = dict(worker, run_id="peer", agent_id="codex")
                workers["other"] = dict(worker, run_id="other", task_id="other")
        self.assertFalse(runtime.consume_progress_outcome(
            self.config, workers["z-first"], receipt, now=now, state=state, task=task))
        self.assertTrue(runtime.redispatch_is_deferred(
            workers, task["id"], "Codex2", now=now, current_fingerprint=lambda: worker["progress_fingerprint"]))
        self.assertEqual({key for key, value in workers.items() if "redispatch_after" in value},
                         {"peer", "other", "a-second"})

        # A late event must not reorder tied completions during trimming.
        workers["z-first"]["last_event_at"] = (now + timedelta(seconds=1)).isoformat()
        workers["expired"] = {"status": "failed", "last_event_at": now.isoformat()}
        runtime.trim_worker_history(state, 1)
        self.assertIn("z-first", state["workers"])
        self.assertNotIn("expired", state["workers"])
        runtime_repo.save_runtime_state(self.config, state)
        restored = runtime_repo.load_runtime_state(self.config)["workers"]
        self.assertEqual(set(restored), {"peer", "other", "a-second"})
        self.assertTrue(runtime.redispatch_is_deferred(
            restored, task["id"], "Codex2", now=now, current_fingerprint=lambda: worker["progress_fingerprint"]))

    def test_redispatch_committed_advance_or_block_retires_progress_before_reload(self):
        self.git(self.root, "init", "-b", "dev")
        self.git(self.root, "commit", "--allow-empty", "-m", "candidate")
        sha = self.git(self.root, "rev-parse", "HEAD")
        self.config["branch_strategy"]["worker_worktrees"]["enabled"] = False
        now = datetime(2099, 1, 1, tzinfo=timezone.utc)
        for command, args, outcome in (("handoff", ["Codex", "Review"], "advanced"),
                                       ("blocker", ["Need input", "Codex"], "blocked"),
                                       ("system-block", [], "blocked")):
            with self.subTest(command=command), self.development_attempt("in_progress", False) as (state, _, _, _):
                new = state["workers"]["dev"]
                old = {"task_id": new["task_id"], "agent_id": "Codex2", "run_id": "old"}
                state["workers"]["old"] = old
                self.assertTrue(runtime.consume_progress_outcome(
                    self.config, old, {"outcome": "progress"}, now=now, state=state))
                runtime.trim_worker_history(state, 1)
                self.assertEqual(set(state["workers"]), {"dev", "old"})
                if command == "system-block":
                    path = self.root / "result.json"
                    path.write_text(json.dumps({"outcome": "blocked", "summary": "Need input", "blocker": "Need input",
                                                "task_status_written": None, "verification": None}))
                    new["result_path"] = str(path)
                else:
                    env = {"AI_NAME": "Codex2", "CANDIDATE_SHA": sha, "CANDIDATE_BRANCH": "codex2/c123"}
                    apply_worker_unit_env(env, self.config, "dev", new["request_snapshot"]["metadata"])
                    result = run_task_board_command(self.config, command, [new["task_id"], *args], environ=env)
                    self.assertTrue(result.ok, result.error)
                self.assertTrue(runtime.finalize_exited_worker(
                    self.config, state, new, current_mode="execution", task_status="in_progress",
                    expected_completion_statuses=set(), now=now + timedelta(seconds=1)))
                live = runtime.load_status(self.config)["tasks"][0]
                self.assertEqual(live["worker_outcomes"]["dev"]["command"], command)
                self.assertNotIn("redispatch_after", old)
                self.assertEqual(new["terminal_outcome"], outcome)
                runtime.trim_worker_history(state, 1)
                self.assertEqual(list(state["workers"]), ["dev"])
                runtime_repo.save_runtime_state(self.config, state)
                self.assertFalse(runtime_repo.load_runtime_state(self.config)["workers"])

    def test_redispatch_legacy_snapshots_choose_latest_before_pruning(self):
        old = {"task_id": "T", "agent_id": "Codex2", "run_id": "z-old", "status": "completed",
               "terminal_outcome": "progress", "completed_at": "2099-01-01T00:00:00Z",
               "redispatch_after": "2099-01-01T01:00:00Z"}
        now = datetime(2099, 1, 1, 0, 2, tzinfo=timezone.utc)

        def deferred(workers):
            return runtime.redispatch_is_deferred(workers, "T", "codex2", now=now, current_fingerprint=lambda: "B")

        with mock.patch.object(runtime_repo, "datetime") as clock:
            clock.now.return_value = now
            runtime_repo.save_runtime_state(self.config, {"workers": {"z-old": old}})
            self.assertTrue(deferred(runtime_repo.load_runtime_state(self.config)["workers"]))
            for outcome, deadline in (("progress", now.isoformat()), ("advanced", None), ("blocked", None)):
                with self.subTest(outcome=outcome):
                    new = dict(old, run_id="a-new", agent_id="codex2", terminal_outcome=outcome)
                    new.pop("redispatch_after")
                    if deadline:
                        new["redispatch_after"] = deadline
                    workers = {"z-old": old.copy(), "a-new": new}
                    runtime_repo.save_runtime_state(self.config, {"workers": workers})
                    self.assertFalse(deferred(workers))
                    self.assertFalse(runtime_repo.load_runtime_state(self.config)["workers"])

    def test_redispatch_keeps_queue_history_without_reviving_its_timer(self):
        old = {"task_id": "T", "agent_id": "codex2", "status": "completed", "terminal_outcome": "progress",
               "queue_event_id": "pending", "last_event_at": "2099-01-01T00:00:00Z",
               "redispatch_after": "2099-01-01T01:00:00Z"}
        # The newer completion is first in storage, only a fraction of a second later.
        new = dict(old, completed_at="2099-01-01T00:00:00.100Z", redispatch_after="2099-01-01T00:02:00Z",
                   queue_event_id=None)
        active = {"task_id": "T", "agent_id": "codex2", "status": "running", "queue_event_id": "pending",
                  "last_event_at": "2099-01-01T00:00:01Z"}
        state = {"queue": {"events": {"pending": {"status": "started"}}},
                 "workers": {"new": new, "old": old, "active": active}}
        with mock.patch.object(runtime_repo, "datetime") as clock:
            clock.now.return_value = datetime(2099, 1, 1, 0, 1, tzinfo=timezone.utc)
            runtime_repo.prune_worker_records(state)
            self.assertIn("redispatch_after", new)
            self.assertNotIn("redispatch_after", old)
            clock.now.return_value += timedelta(minutes=1)
            runtime_repo.prune_worker_records(state)
            self.assertEqual(state["workers"], {"old": old, "active": active})
            self.assertFalse(runtime.redispatch_is_deferred(state["workers"], "T", "Codex2", now=clock.now()))

    def test_history_limit_counts_only_inactive_attempts_without_a_live_wait(self):
        now = datetime(2099, 1, 1, 0, 2, tzinfo=timezone.utc)
        active = {status: {"status": status, "last_event_at": "2098-12-31T23:59:59Z"}
                  for status in worker_lifecycle.ACTIVE_WORKER_STATUSES}
        state = {"workers": dict(active)}
        for run_id, offset in (("expired", -1), ("due", 0), ("live", 1)):
            worker = dict(run_id=run_id, task_id=run_id, agent_id="codex2")
            state["workers"][run_id] = worker
            self.assertTrue(runtime.consume_progress_outcome(
                self.config, worker, {"outcome": "progress"}, state=state,
                now=now - timedelta(seconds=120) + timedelta(microseconds=offset)))
        with mock.patch.object(worker_lifecycle, "datetime") as clock:
            clock.now.return_value = now
            runtime.trim_worker_history(state, 1)
            self.assertEqual(set(state["workers"]), set(active) | {"due", "live"})
            runtime.trim_worker_history(state, 0)
            self.assertEqual(set(state["workers"]), set(active) | {"live"})
            clock.now.return_value += timedelta(microseconds=1)
            runtime.trim_worker_history(state, 0)
            self.assertEqual(state["workers"], active)

    def test_history_limit_retires_old_timer_before_evicting_newer_completion(self):
        # A late event on the older attempt must not make it the latest completion.
        old = dict(task_id="T", agent_id="Codex2", status="completed", terminal_outcome="progress",
                   completed_at="2099-01-01T00:00:00Z", last_event_at="2099-01-01T00:00:02Z",
                   redispatch_after="2099-01-01T01:00:00Z")
        new = dict(task_id="T", agent_id="codex2", status="completed", terminal_outcome="advanced",
                   completed_at="2099-01-01T00:00:01Z", last_event_at="2099-01-01T00:00:01Z")
        state = {"workers": {"old": old, "new": new}}
        runtime.trim_worker_history(state, 1)
        self.assertEqual(list(state["workers"]), ["old"])
        self.assertNotIn("redispatch_after", old)
        runtime_repo.save_runtime_state(self.config, state)
        self.assertFalse(runtime_repo.load_runtime_state(self.config)["workers"])

    def test_redispatch_subsecond_completion_survives_history_limit_and_queue_rebuild(self):
        state = {"workers": {}, "queue": {"events": {"event": {"status": "started"}}}}
        Path(self.config["paths"]["event_queue"]).write_text(json.dumps({"event_id": "event"}) + "\n")
        for run_id, micros in (("first", 0), ("second", 100000)):
            now = datetime(2099, 1, 1, microsecond=micros, tzinfo=timezone.utc)
            worker = {"run_id": run_id, "task_id": "T", "agent_id": "codex2", "queue_event_id": "event"}
            state["workers"][run_id] = worker
            self.assertTrue(runtime.consume_progress_outcome(
                self.config, worker, {"outcome": "progress"}, now=now, state=state))
        runtime.reconcile_queue_records(self.config, state)
        runtime_repo.save_runtime_state(self.config, state)
        restored = runtime_repo.load_runtime_state(self.config)
        # The live wait does not consume the one available history entry.
        runtime.trim_worker_history(state, 1)
        self.assertEqual(list(state["workers"]), ["first", "second"])
        self.assertNotIn("redispatch_after", state["workers"]["first"])
        runtime.trim_worker_history(state, 0)
        self.assertEqual(list(state["workers"]), ["second"])
        for snapshot in (state, restored):
            processed = snapshot["queue"]["events"]["event"]["processed_at"]
            self.assertEqual(runtime.parse_runtime_timestamp(processed), now)
            self.assertTrue(runtime.redispatch_is_deferred(snapshot["workers"], "T", "Codex2", now=now))

    def test_normal_dispatch_only_original_assigned_reviewer_with_role_eligibility(self):
        state = {"workers": {}, "queue": {"events": {}}}
        with (mock.patch.object(runtime, "load_status", return_value={"tasks": [self.task]}),
              mock.patch.object(runtime, "load_event_queue", return_value=[]),
              mock.patch.object(runtime, "queue_delivery_event", return_value=True) as queue):
            runtime.dispatch_ready_tasks(self.config, state, provider_report={})
        queue.assert_called_once()
        event = queue.call_args.args[1]
        self.assertEqual(event["task_id"], self.task["id"])
        self.assertEqual(event["target_agent"], "Codex")
        self.assertEqual(event["reason"], "review_ready_dispatch")
        self.assertEqual(event["task"]["candidate_sha"], self.task["candidate_sha"])
        self.assertEqual(event["task"]["acceptance_review_request"], self.task["acceptance_review_request"])
        self.assertTrue(task_is_dispatch_eligible_for_agent(self.task, "Codex"))
        self.assertFalse(task_is_dispatch_eligible_for_agent(self.task, "Codex2"))
        self.assertEqual(self.task["status"], "acceptance")

    def test_no_review_overlap_with_active_original_owner_or_reviewer(self):
        for agent in ("codex", "codex2"):
            state = {"workers": {"active": {"task_id": self.task["id"], "agent_id": agent, "status": "running"}},
                     "queue": {"events": {}}}
            with (mock.patch.object(runtime, "load_status", return_value={"tasks": [self.task]}),
                  mock.patch.object(runtime, "load_event_queue", return_value=[]),
                  mock.patch.object(runtime, "queue_delivery_event") as queue):
                runtime.dispatch_ready_tasks(self.config, state, provider_report={})
                self.assertEqual(self.start(self.request(), state)[1], "dispatch_original_task_active")
            queue.assert_not_called()

    def test_queued_original_owner_event_becomes_stale_and_cannot_retry(self):
        owner_task = acceptance_task()
        event = build_dispatch_event(owner_task, "Codex2", "acceptance_ready_dispatch", {owner_task["id"]: owner_task})
        event["event_key"] = event.pop("key")
        self.assertIsNotNone(runtime.stale_dispatch_skip_message(self.config, event, {self.task["id"]: self.task}))
        with mock.patch.object(runtime, "load_status", return_value={"tasks": [self.task]}):
            self.assertEqual(self.start(self.request(owner_task, "codex2", "acceptance_ready_dispatch"))[1],
                             "dispatch_acceptance_review_changed")

    def test_queued_review_drift_rejected_before_delivery(self):
        event = build_dispatch_event(self.task, "Codex", "review_ready_dispatch", {self.task["id"]: self.task})
        event["event_key"] = event.pop("key")
        for changes in ({"candidate_sha": "a" * 40}, {"candidate_generation": "new"}, {"merge_sha": "a" * 40},
                        {"reviewed_sha": "a" * 40}, {"reviewer": "Gemini"}, {"external_gate": True},
                        {"ci_status": "failure"}, {"depends_on": ["DEP"]}):
            with self.subTest(changes=changes):
                current = {**deepcopy(self.task), **changes}
                board = {"tasks": [current, {"id": "DEP", "status": "blocked"}]}
                self.assertIsNotNone(runtime.stale_dispatch_skip_message(self.config, event, {t["id"]: t for t in board["tasks"]}))
                with (mock.patch.object(runtime, "load_status", return_value=board),
                      mock.patch.object(runtime, "build_adapter") as adapter):
                    self.assertFalse(self.start(self.request())[0])
                adapter.assert_not_called()
        for state in ("declined", "reopened"):
            current = deepcopy(self.task)
            current["acceptance_review_request"]["state"] = state
            with mock.patch.object(runtime, "load_status", return_value={"tasks": [current]}):
                self.assertFalse(self.start(self.request())[0])

    def test_missing_board_task_and_request_identity_drift_reject_retry(self):
        for tasks in ([], [{**self.task, "acceptance_review_request": {
                **self.task["acceptance_review_request"], "request_id": "replacement"}}]):
            with (mock.patch.object(runtime, "load_status", return_value={"tasks": tasks}),
                  mock.patch.object(runtime, "build_adapter") as adapter):
                self.assertEqual(self.start(self.request())[1], "dispatch_acceptance_review_changed")
            adapter.assert_not_called()

    def test_request_resolved_during_workspace_io_rejected_before_delivery(self):
        current = deepcopy(self.task)
        current["acceptance_review_request"]["state"] = "declined"
        with (mock.patch.object(runtime, "load_status", side_effect=[{"tasks": [self.task]}, {"tasks": [current]}]),
              mock.patch.object(runtime, "ensure_task_brief"),
              mock.patch.object(runtime, "ensure_execution_workspace", return_value=(
                  self.root / "reviews", self.task["candidate_sha"], "dev", "existing_review_worktree")),
              mock.patch.object(runtime, "build_adapter") as adapter):
            self.assertEqual(self.start(self.request())[1], "dispatch_acceptance_review_changed")
        adapter.assert_not_called()

    def test_pending_original_owner_queue_prevents_second_review_enqueue(self):
        owner_task = acceptance_task()
        event = build_dispatch_event(owner_task, "Codex2", "acceptance_ready_dispatch", {owner_task["id"]: owner_task})
        event.update(event_id="evt-owner", target_agent="codex2", event_key=event.pop("key"))
        state = {"workers": {}, "queue": {"events": {"evt-owner": {"status": "queued"}}}}
        with (mock.patch.object(runtime, "load_status", return_value={"tasks": [self.task]}),
              mock.patch.object(runtime, "load_event_queue", return_value=[event]),
              mock.patch.object(runtime, "queue_delivery_event") as queue):
            runtime.dispatch_ready_tasks(self.config, state, provider_report={})
        queue.assert_not_called()

    def test_original_review_dispatch_completion_keeps_existing_receipt_protocol(self):
        worker = {"request_snapshot": {"reason": "review_ready_dispatch", "metadata": {"task": self.task}}}
        statuses = runtime.worker_expected_completion_statuses(self.config, worker, self.task)
        self.assertIn("in_progress", statuses)
        self.assertIn("acceptance", statuses)
        self.assertNotIn("integrating", statuses)

    def test_current_request_does_not_enable_helper_reassignment(self):
        self.assertIsNone(runtime.proactive_claim_plan_for_idle_agent(
            self.config, task=self.task, task_map={self.task["id"]: self.task}, idle_agent_name="Gemini",
            idle_agent_names=["Gemini"], agent_loads={"Codex": [0]}, helper_settings={"enabled": True, "task_statuses": ["acceptance"]}))

    def test_config_disabling_worktrees_cannot_deliver_acceptance_review_in_root(self):
        self.config["branch_strategy"]["worker_worktrees"]["enabled"] = False
        with (mock.patch.object(runtime, "load_status", return_value={"tasks": [self.task]}),
              mock.patch.object(runtime, "ensure_task_brief"),
              mock.patch.object(runtime, "build_adapter") as adapter):
            result = self.start(self.request())
        self.assertFalse(result[0])
        self.assertEqual(result[1], "reviewer_workspace_unavailable:acceptance_review_requires_pinned_workspace")
        adapter.assert_not_called()

    def git(self, root, *args):
        return subprocess.run(["git", "-c", "user.name=Routing Test", "-c", "user.email=test@example.invalid", *args],
                              cwd=root, check=True, capture_output=True, text=True).stdout.strip()

    def test_actual_managed_detached_workspace_and_original_task_fence(self):
        self.git(self.root, "init", "-b", "dev")
        (self.root / "candidate.txt").write_text("frozen candidate\n")
        self.git(self.root, "add", "candidate.txt")
        self.git(self.root, "commit", "-m", "test candidate")
        sha = self.git(self.root, "rev-parse", "HEAD")
        self.task.update(candidate_sha=sha, reviewed_sha=sha, ci_sha=sha, merge_sha=sha)
        self.task["acceptance_review_request"].update(snapshot(self.task))
        owner = self.root / ".artifacts/worktrees/auto/owner"
        self.git(self.root, "worktree", "add", "-b", "codex2/c123", str(owner), "dev")
        (owner / "candidate.txt").write_text("unrelated owner WIP\n")
        owner_before = self.git(owner, "status", "--porcelain")
        result = DeliveryResult(True, "codex", "codex", "codex", True, False, run_id="test-review-run")
        state = {"workers": {}}
        # Only I/O reads of the board and worker launch are mocked. Worktree
        # provisioning, role/admission checks, prompt and fence metadata run.
        with (mock.patch.object(runtime, "load_status", return_value={"tasks": [self.task]}),
              mock.patch.object(runtime, "ensure_task_brief"),
              mock.patch.object(runtime, "build_adapter") as adapter):
            adapter.return_value.deliver.return_value = result
            request = self.request()
            started = self.start(request, state)
        self.assertTrue(started[0], started[1])
        adapter.return_value.deliver.assert_called_once()
        worker = state["workers"]["test-review-run"]
        self.assertEqual(worker["request_snapshot"]["metadata"]["dispatch_access"], "evidence_only")
        workspace = Path(worker["workspace_root"])
        self.assertNotEqual(workspace, owner)
        self.assertNotEqual(workspace, self.root)
        self.assertEqual(self.git(workspace, "rev-parse", "HEAD"), sha)
        self.assertEqual(self.git(workspace, "branch", "--show-current"), "")
        self.assertEqual((workspace / "candidate.txt").read_text(), "frozen candidate\n")
        self.assertEqual(self.git(owner, "status", "--porcelain"), owner_before)
        env = {}
        apply_worker_unit_env(env, self.config, "test-review-run", request.metadata)
        self.assertEqual(env["ORCH_DISPATCH_TASK_ID"], self.task["id"])
        self.assertEqual(env["ORCH_DISPATCH_ROLE"], "reviewer")
        self.assertEqual(env["ORCH_DISPATCH_AGENT"], "Codex")
        self.assertEqual(env["ORCH_DISPATCH_CANDIDATE_SHA"], sha)
        self.assertEqual(env["ORCH_DISPATCH_CANDIDATE_GENERATION"], self.task["candidate_generation"])
        self.assertIn("do not edit, commit, push", request.message)
        self.assertIn("decline-acceptance-review", request.message)
        self.assertIn("ACCEPTANCE_REVIEW_SNAPSHOT_JSON", request.message)
        runtime.attach_workspace_metadata(self.config, request, workspace, sha, "dev", worker["workspace_source"])
        self.assertEqual(request.message.count("Acceptance reviewer decision (original task only)"), 1)
