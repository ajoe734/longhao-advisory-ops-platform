from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator_test_support import DispatchEnvironmentIsolation
from control_plane.domain.dispatch_policy import ReadyDispatchPolicy, resolve_dispatch_target

from control_plane.usecases.task_board_commands import (
    TaskBoardCommandExecutor,
    TaskBoardCommandRuntime,
    run_task_board_command,
)


class TaskBoardCommandExecutorTests(DispatchEnvironmentIsolation, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.status_file = Path(self.temp_dir.name) / "ai-status.json"
        self.status_file.write_text("{}", encoding="utf-8")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_mutation_runs_as_one_load_command_sync_transaction(self) -> None:
        events: list[str] = []
        state = {"value": 1}

        def mutate(payload: dict, _args: list[str]) -> None:
            events.append("command")
            payload["value"] = 2

        runtime = TaskBoardCommandRuntime(
            status_file=self.status_file,
            load_state=lambda: events.append("load") or dict(state),
            save_state=lambda payload: events.append(f"save:{payload['value']}"),
            sync_all=lambda payload: events.append(f"sync:{payload['value']}"),
            read_only_commands={},
            mutation_commands={"change": mutate},
        )

        result = TaskBoardCommandExecutor(runtime).execute("change", [])

        self.assertEqual(result, 0)
        self.assertEqual(events, ["load", "command", "sync:2"])

    def test_sync_failure_restores_pre_command_state(self) -> None:
        restored: list[dict] = []
        state = {"items": ["before"]}

        def mutate(payload: dict, _args: list[str]) -> None:
            payload["items"].append("after")

        def fail_sync(_payload: dict) -> None:
            raise OSError("disk full")

        runtime = TaskBoardCommandRuntime(
            status_file=self.status_file,
            load_state=lambda: {"items": list(state["items"])},
            save_state=lambda payload: restored.append(payload),
            sync_all=fail_sync,
            read_only_commands={},
            mutation_commands={"change": mutate},
        )

        with self.assertRaisesRegex(OSError, "disk full"):
            TaskBoardCommandExecutor(runtime).execute("change", [])

        self.assertEqual(restored, [{"items": ["before"]}])

    def test_read_only_command_never_saves_or_syncs(self) -> None:
        calls: list[str] = []
        runtime = TaskBoardCommandRuntime(
            status_file=self.status_file,
            load_state=lambda: {"value": 1},
            save_state=lambda _payload: calls.append("save"),
            sync_all=lambda _payload: calls.append("sync"),
            read_only_commands={
                "show": lambda payload, _args: calls.append(f"show:{payload['value']}")
            },
            mutation_commands={},
        )

        TaskBoardCommandExecutor(runtime).execute("show", [])

        self.assertEqual(calls, ["show:1"])


class TaskBoardGatewayTests(unittest.TestCase):
    def test_gateway_loads_canonical_command_module(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "ai-status.json").write_text('{"tasks": []}', encoding="utf-8")
            config = {"paths": {"status_file": str(root / "ai-status.json")}}

            result = run_task_board_command(
                config,
                "list",
                environ={"AI_NAME": "Codex2"},
            )

        self.assertTrue(result.ok)

    def test_gateway_reports_unknown_command_without_raising(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            status_file = Path(temp) / "ai-status.json"
            status_file.write_text('{"tasks": []}', encoding="utf-8")
            config = {
                "paths": {"status_file": str(status_file)}
            }

            result = run_task_board_command(config, "not-a-command")

        self.assertFalse(result.ok)
        self.assertIn("Unknown command", result.error)


class DispatchedWorkerAcceptanceTests(DispatchEnvironmentIsolation, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.root = Path(temp_dir.name)
        self.status_file = self.root / "ai-status.json"
        self.config = {"paths": {"status_file": str(self.status_file)}}
        self.task = {
            "id": "TASK-001",
            "title": "Record acceptance",
            "phase": "test",
            "owner": "Codex",
            "reviewer": "Codex2",
            "eligible_agents": {"owner": ["Codex"], "reviewer": ["Codex2"]},
            "status": "acceptance",
            "candidate_lifecycle_version": 1,
            "candidate_sha": "a" * 40,
            "reviewed_sha": "a" * 40,
            "ci_sha": "a" * 40,
            "ci_status": "success",
            "merge_sha": "b" * 40,
            "required_acceptance": ["staging_signoff"],
        }
        self.state = {"sprint": "test", "objective": "Verify acceptance dispatch", "tasks": [self.task]}
        self.env = {
            "AI_NAME": "Codex",
            "ORCH_DISPATCH_ROLE": "owner",
            "ORCH_RUN_ID": "acceptance-run-1",
            "ORCH_DISPATCH_TASK_ID": "TASK-001",
            "ORCH_DISPATCH_AGENT": "Codex",
            "ACCEPTANCE_EVIDENCE_JSON": '{"staging_signoff": "run-42"}',
        }
        self.write_state()

    def write_state(self) -> None:
        self.status_file.write_text(json.dumps(self.state), encoding="utf-8")

    def assert_board_unchanged(self) -> None:
        self.assertEqual(json.loads(self.status_file.read_text(encoding="utf-8")), self.state)
        self.assertFalse((self.root / "ai-activity-log.jsonl").exists())

    def test_dispatched_owner_records_acceptance_for_own_task(self) -> None:
        result = run_task_board_command(
            self.config, "record-acceptance", ["TASK-001", "Staging accepted"], environ=self.env,
        )

        self.assertTrue(result.ok, result.error)
        task = json.loads(self.status_file.read_text(encoding="utf-8"))["tasks"][0]
        self.assertEqual(task["acceptance_evidence"], {"staging_signoff": "run-42"})
        self.assertEqual(task["status"], "done")
        for key in ("candidate_sha", "reviewed_sha", "ci_sha", "ci_status", "merge_sha"):
            self.assertEqual(task[key], self.task[key])

    def test_dispatched_owner_cannot_record_acceptance_for_different_task(self) -> None:
        self.state["tasks"].append({**self.task, "id": "TASK-002"})
        self.write_state()

        result = run_task_board_command(
            self.config, "record-acceptance", ["TASK-002", "Staging accepted"], environ=self.env,
        )

        self.assertFalse(result.ok)
        self.assertIn("Dispatched worker cannot mutate a different task", result.error)
        self.assert_board_unchanged()

    def test_dispatched_owner_cannot_assign_even_own_task(self) -> None:
        result = run_task_board_command(
            self.config, "assign", ["TASK-001", "Codex", "Codex2", "Reassign"], environ=self.env,
        )

        self.assertFalse(result.ok)
        self.assertIn("Dispatched workers must use their assigned task lifecycle commands", result.error)
        self.assert_board_unchanged()

    def test_dispatched_acceptance_still_requires_authorized_actor(self) -> None:
        result = run_task_board_command(
            self.config, "record-acceptance", ["TASK-001", "Staging accepted"],
            environ={**self.env, "AI_NAME": "Claude"},
        )

        self.assertFalse(result.ok)
        self.assertIn("Only the owner, reviewer, or Supervisor can record acceptance", result.error)
        self.assert_board_unchanged()

    def test_dispatched_acceptance_still_requires_acceptance_status(self) -> None:
        self.task["status"] = "integrating"
        self.write_state()

        result = run_task_board_command(
            self.config, "record-acceptance", ["TASK-001", "Staging accepted"], environ=self.env,
        )

        self.assertFalse(result.ok)
        self.assertIn("is not awaiting acceptance evidence", result.error)
        self.assert_board_unchanged()

    def test_dispatched_acceptance_still_rejects_unrequired_evidence(self) -> None:
        result = run_task_board_command(
            self.config, "record-acceptance", ["TASK-001", "Staging accepted"],
            environ={**self.env, "ACCEPTANCE_EVIDENCE_JSON": '{"unrequired_gate": "run-42"}'},
        )

        self.assertFalse(result.ok)
        self.assertIn("Acceptance evidence is not required for TASK-001: unrequired_gate", result.error)
        self.assert_board_unchanged()


class FailedEvidenceBoard(DispatchEnvironmentIsolation):
    """Real Git candidate and board transactions. Only the lane roster is synthetic."""

    def git(self, *args):
        return subprocess.run(
            ["git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", *args],
            cwd=self.root, check=True, capture_output=True, text=True,
        ).stdout.strip()

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = {
            "paths": {key: str(self.root / filename) for key, filename in (
                ("status_file", "ai-status.json"), ("event_queue", "events.jsonl"),
                ("activity_log", "activity.jsonl"), ("approval_queue", "approvals.json"),
                ("task_briefs_dir", "briefs"), ("state_file", "state.json"),
            )},
            "agents": {name.lower(): {"id": name.lower(), "display_name": name,
                                      "provider": name.lower(), "adapter": "codex"}
                       for name in ("Codex", "Codex2")},
            "providers": {}, "branch_strategy": {"worker_worktrees": {"enabled": True}},
        }
        roster = mock.patch("control_plane.infra.review_source.load_config", return_value=self.config)
        roster.start()
        self.addCleanup(roster.stop)
        self.git("init", "-b", "dev")
        self.git("commit", "--allow-empty", "-m", "Pinned product")
        self.product = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/remotes/origin/dev", self.product)
        self.git("switch", "-c", "codex/tool")
        self.git("commit", "--allow-empty", "-m", "Collect results", "-m", "LLM-Agent: Codex")
        self.sha = self.git("rev-parse", "HEAD")
        self.path = Path(self.config["paths"]["status_file"])
        self.path.write_text(json.dumps({
            "sprint": "test", "objective": "Evidence", "tasks": [{
                "id": "TOOL", "owner": "Codex", "reviewer": "Codex2", "status": "in_progress",
                "title": "Evidence tool", "phase": "test", "task_class": "implementation",
                "candidate_lifecycle_version": 1, "mutates_canonical": True, "development_for": "PRODUCT",
                "eligible_agents": {"owner": ["Codex"], "reviewer": ["Codex2"]},
                "acceptance": [f"Keep product {self.product} fixed"], "required_acceptance": ["external"],
            }],
        }))
        self.ci = dict(CANDIDATE_HEAD_SHA=self.sha, CANDIDATE_BRANCH="codex/tool",
                       PR_URL="https://github.com/example/project/pull/5",
                       CI_RUN_URL="https://github.com/example/project/actions/runs/7/job/8",
                       CANDIDATE_CI_STATUS="failure", MERGE_SHA="")
        self.call("handoff", "Codex2", "Review the evidence", CANDIDATE_SHA=self.sha,
                  CANDIDATE_BRANCH=self.ci["CANDIDATE_BRANCH"], PR_URL=self.ci["PR_URL"])
        self.assertEqual(self.decision().target_agent, "Codex2")
        self.call("reconcile-candidate", actor="Supervisor", **self.ci)
        self.assertEqual(self.board()["handoffs"][-1]["status"], "done")
        self.assertEqual(self.decision().target_agent, "Codex")
        self.snapshot = {
            "task_id": "TOOL", "kind": "failed_evidence", "product_sha": self.product,
            **{k: self.task()[k] for k in ("owner", "reviewer", "candidate_sha", "candidate_generation",
                                          "candidate_branch", "ci_status", "ci_sha", "ci_run_url",
                                          "pr_url", "development_for")},
        }

    def board(self):
        return json.loads(self.path.read_text())

    def task(self):
        return self.board()["tasks"][0]

    def decision(self):
        task = self.task()
        return resolve_dispatch_target(task, {"TOOL": task}, ReadyDispatchPolicy())

    def call(self, command, *args, actor="Codex", reject=False, **env):
        before = self.path.read_bytes()
        result = run_task_board_command(self.config, command, ["TOOL", *args], environ={"AI_NAME": actor, **env})
        if reject:
            self.assertFalse(result.ok, command)
            self.assertEqual(self.path.read_bytes(), before)
        else:
            self.assertTrue(result.ok, result.error)

    def request(self, **kwargs):
        self.call("request-acceptance-review", "Review failed assertions", "receipt-7",
                  ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot), **kwargs)


class FailedEvidenceTransactions(FailedEvidenceBoard, unittest.TestCase):
    def test_changed_failure_url_retires_only_the_old_request(self):
        self.call("blocker", "Await assessment", "Codex2")
        before = self.board()
        self.request(actor="Supervisor")
        for suffix in ("7/job/89", "10/job/11"):
            with self.subTest(suffix=suffix):
                old = self.task()["acceptance_review_request"]["request_id"]
                url = "https://github.com/example/project/actions/runs/" + suffix
                observation = {**self.ci, "CI_RUN_URL": url}
                self.call("reconcile-candidate", actor="Supervisor", **observation)
                self.assertEqual(self.task(), {**before["tasks"][0], "ci_run_url": url})
                self.assertIsNone(self.decision())
                self.request(reject=True)
                self.call("decline-acceptance-review", old, "Stale evidence", actor="Codex2",
                          ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot), reject=True)
                self.snapshot["ci_run_url"] = url
                self.request(actor="Supervisor")
                renewed = self.task()
                self.assertNotEqual(renewed["acceptance_review_request"]["request_id"], old)
                self.call("decline-acceptance-review", old, "Stale id", actor="Codex2",
                          ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot), reject=True)
                self.call("reconcile-candidate", actor="Supervisor", **observation)
                self.request(reject=True)
                self.assertEqual(self.task(), renewed)
                self.assertEqual(self.decision().target_agent, "Codex2")
                self.assertEqual(self.board()["blockers"], before["blockers"])
        self.call("decline-acceptance-review", self.task()["acceptance_review_request"]["request_id"],
                  "Findings", actor="Codex2", ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot))
        self.assertEqual(self.task()["ci_status"], "failure")
        self.assertEqual(self.board()["blockers"], before["blockers"])

    def test_retired_request_does_not_prevent_explicit_resumption(self):
        self.call("blocker", "Await assessment", "Codex2")
        self.request(actor="Supervisor")
        self.call("reconcile-candidate", actor="Supervisor", CI_RUN_URL=self.ci["CI_RUN_URL"] + "9")
        self.assertIsNone(self.decision())
        self.assertEqual(self.task()["ci_status"], "failure")
        self.assertEqual(self.board()["blockers"][0]["status"], "open")
        self.call("resume-blocked", "in_progress", "Repair now authorized", actor="Supervisor")
        self.assertEqual(self.decision().target_agent, "Codex")
        self.assertEqual(self.board()["blockers"][0]["status"], "resolved")

    def test_changed_head_revokes_review_without_releasing_the_blocker(self):
        self.call("blocker", "Await assessment", "Codex2")
        self.request(actor="Supervisor")
        before = self.board()
        changed = {**self.ci, "CANDIDATE_HEAD_SHA": self.product}
        for observation in (changed, changed, self.ci):
            self.call("reconcile-candidate", actor="Supervisor", **observation)
            task = self.task()
            self.assertEqual(task["status"], "blocked")
            self.assertIsNone(self.decision())
            for key in ("waiting_for", "next", "acceptance", "candidate_generation"):
                self.assertEqual(task[key], before["tasks"][0][key])
            for key in ("candidate_sha", "candidate_review_handoff", "acceptance_review_request"):
                self.assertNotIn(key, task)
            self.assertEqual(self.board()["blockers"], before["blockers"])
            self.request(reject=True)
        self.call("resume-blocked", "in_progress", "Repair now authorized", actor="Supervisor")
        self.assertEqual(self.decision().target_agent, "Codex")
        self.assertEqual(self.board()["blockers"][0]["status"], "resolved")

    def test_rejects_missing_or_invalidated_handoff_and_ordinary_failure(self):
        initial = self.board()
        handoff = self.task()["candidate_review_handoff"]
        for change in [
            {"candidate_review_handoff": None}, {"candidate_review_handoff": {}},
            *({"candidate_review_handoff": {**handoff, k: "stale"}} for k in handoff),
            {"ci_sha": "b" * 40}, {"ci_status": "closed"}, {"merge_sha": self.sha},
            {"reviewed_sha": self.sha}, {"development_for": None}, {"previous_owners": ["Codex2"]},
            {"acceptance": [f"Keep {self.product} or {'b' * 40}"]}, {"acceptance": []},
            {"product_sha": "c" * 40}, {"manual_hold": True}, {"pending_review_decision": True},
            {"reviewer": "Codex", "candidate_review_handoff": {**handoff, "reviewer": "Codex"}},
        ]:
            with self.subTest(change=change):
                self.path.write_text(json.dumps({**initial, "tasks": [{**initial["tasks"][0], **change}]}))
                self.request(reject=True)
        self.path.write_text(json.dumps(initial))
        self.request(actor="Claude", reject=True)
        self.call("start", "Repairing")
        self.request(reject=True)
        self.assertEqual(self.decision().target_agent, "Codex")

    def test_no_legacy_receipt_fallback_or_unrelated_blocker(self):
        self.call("blocker", "Manual intervention", "Claude")
        self.request(reject=True)
        self.call("blocker", "Await reviewer too", "Codex2")
        self.request(reject=True)
        state = self.board()
        state["blockers"] = []
        task = state["tasks"][0]
        task.update(status="in_progress", waiting_for=None, worker_outcomes={"run": {
            "command": "handoff", "outcome": "advanced", "agent": task["owner"], "role": "owner",
            "candidate_sha": self.sha, "candidate_generation": task["candidate_generation"]}})
        task.pop("candidate_review_handoff")
        self.path.write_text(json.dumps(state))
        self.request(reject=True)

    def test_participant_on_an_earlier_commit_cannot_review(self):
        self.git("commit", "--allow-empty", "-m", "Earlier edits", "-m", "LLM-Agent: Codex2")
        self.git("commit", "--allow-empty", "-m", "Latest edits", "-m", "LLM-Agent: Codex")
        sha = self.git("rev-parse", "HEAD")
        self.call("handoff", "Codex2", "New generation", CANDIDATE_SHA=sha,
                  CANDIDATE_BRANCH="codex/tool", PR_URL=self.ci["PR_URL"])
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_HEAD_SHA": sha})
        self.snapshot.update(candidate_sha=sha, ci_sha=sha, candidate_generation=self.task()["candidate_generation"])
        self.request(reject=True)

    def test_rejects_foreign_snapshot_or_shared_account(self):
        for key in self.snapshot:
            with self.subTest(key=key), mock.patch.dict(self.snapshot, {key: "wrong"}):
                self.request(reject=True)
        original = self.board()
        foreign = "https://github.com/example/other/actions/runs/7"
        drift = {**original["tasks"][0], "ci_run_url": foreign}
        self.path.write_text(json.dumps({**original, "tasks": [drift]}))
        with mock.patch.dict(self.snapshot, ci_run_url=foreign):
            self.request(reject=True)
        self.path.write_text(json.dumps(original))
        self.config["agents"]["codex2"]["provider"] = "codex"
        self.request(reject=True)

    def test_no_blocker_required_to_replace_owner_retry_with_one_request(self):
        self.request()
        self.assertEqual(self.decision().target_agent, "Codex2")
        self.request(reject=True)
        for command, args in (("start", ["rewrite"]), ("handoff", ["Codex2", "again"]),
                              ("reopen", ["discard"]), ("approve", ["ok"]), ("record-acceptance", ["ok"])):
            self.call(command, *args, actor="Codex" if command in ("start", "handoff") else "Codex2",
                      CANDIDATE_SHA=self.sha, CANDIDATE_BRANCH="codex/tool", REVIEWED_SHA=self.sha, reject=True)

    def test_frozen_handoff_survives_failure_and_explicit_reviewer_block(self):
        self.call("blocker", "Evidence needs independent assessment", "Codex2")
        self.assertIsNone(self.decision())
        before = self.board()
        self.request(actor="Supervisor")
        self.call("resume-blocked", "in_progress", "Override", actor="Supervisor", reject=True)
        self.assertEqual(self.decision().target_agent, "Codex2")
        self.call("reconcile-candidate", actor="Supervisor", **self.ci)
        self.assertEqual(self.decision().target_agent, "Codex2")
        self.assertEqual(self.board()["blockers"], before["blockers"])
        task = self.task()
        request = task.pop("acceptance_review_request")
        self.assertEqual(request["product_sha"], self.product)
        self.assertEqual(task, before["tasks"][0])


class AssignSeatRotationCommandTests(DispatchEnvironmentIsolation, unittest.TestCase):
    """Verify assign rejects unauthorized seat/metadata writes without dispatch env."""

    def setUp(self) -> None:
        super().setUp()
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.root = Path(temp_dir.name)
        self.status_file = self.root / "ai-status.json"
        self.config = {"paths": {"status_file": str(self.status_file)}}
        self.sha = "a" * 40
        self.merge = "b" * 40
        self.handoff = {
            "owner": "Claude2",
            "reviewer": "Codex",
            "candidate_sha": self.sha,
            "candidate_generation": "gen-2",
            "candidate_branch": "feature-2",
        }
        self.state = {
            "sprint": "test",
            "objective": "Guard assign seat and protected metadata writes",
            "tasks": [
                {
                    "id": "TASK-MERGED",
                    "title": "Merged blocked task",
                    "phase": "test",
                    "owner": "Claude2",
                    "reviewer": "Codex",
                    "task_class": "implementation",
                    "mutates_canonical": True,
                    "status": "blocked",
                    "depends_on": [],
                    "artifacts": [],
                    "acceptance": [],
                    "next": "Waiting runtime acceptance",
                    "candidate_lifecycle_version": 1,
                    "candidate_sha": self.sha,
                    "candidate_generation": "gen-2",
                    "candidate_branch": "feature-2",
                    "reviewed_sha": self.sha,
                    "ci_sha": self.sha,
                    "ci_status": "success",
                    "merge_sha": self.merge,
                    "candidate_review_handoff": dict(self.handoff),
                    "acceptance_review_request": {
                        "state": "reopened",
                        "task_id": "TASK-MERGED",
                        "request_id": "req-1",
                        "reviewer": "Codex",
                        "resolved_by": "Codex",
                        "resolved_at": "2026-12-24T03:00:00Z",
                        "resolution": "Repair source",
                        "candidate_sha": "e" * 40,
                        "reviewed_sha": "e" * 40,
                        "candidate_generation": "gen-1",
                        "merge_sha": "f" * 40,
                    },
                    "required_acceptance": ["operational_acceptance_sha", "windows"],
                    "acceptance_evidence": {},
                }
            ],
            "blockers": [],
            "handoffs": [],
            "agents": [],
        }
        self.status_file.write_text(json.dumps(self.state), encoding="utf-8")

    def assert_board_unchanged(self) -> None:
        self.assertEqual(json.loads(self.status_file.read_text(encoding="utf-8")), self.state)
        self.assertFalse((self.root / "ai-activity-log.jsonl").exists())

    def test_non_supervisor_assign_cannot_rotate_reviewer_or_forge_chain(self) -> None:
        from control_plane.domain.unblock_resolution import merged_acceptance_resume_identity

        # 1. Direct reviewer rotation via positional arg.
        result = run_task_board_command(
            self.config, "assign", ["TASK-MERGED", "Claude2", "Codex2"],
            environ={"AI_NAME": "Codex2"},
        )
        self.assertFalse(result.ok)
        self.assertIn("Only Supervisor can change owner or reviewer", result.error)
        self.assert_board_unchanged()

        # 2. Forging seat_fallbacks via TASK_METADATA_JSON with unchanged seats.
        forged_chain = [
            {
                "at": "2026-12-24T04:00:00Z", "by": "Supervisor", "seat": "reviewer",
                "previous": "Codex", "current": "Codex2", "cause": "quota", "candidate_sha": self.sha,
            }
        ]
        result = run_task_board_command(
            self.config, "assign", ["TASK-MERGED", "Claude2", "Codex"],
            environ={"AI_NAME": "Codex2", "TASK_METADATA_JSON": json.dumps({"seat_fallbacks": forged_chain})},
        )
        self.assertFalse(result.ok)
        self.assertIn("Only Supervisor can write protected metadata fields", result.error)
        self.assert_board_unchanged()

        # 3. Smuggling reviewer inside TASK_METADATA_JSON.
        result = run_task_board_command(
            self.config, "assign", ["TASK-MERGED", "Claude2", "Codex"],
            environ={"AI_NAME": "Codex2", "TASK_METADATA_JSON": json.dumps({"reviewer": "Codex2"})},
        )
        self.assertFalse(result.ok)
        self.assertIn("Pass owner and reviewer as assign arguments", result.error)
        self.assert_board_unchanged()

        # 4. Non-Supervisor creating a NEW unblock task stays allowed.
        unblock_meta = {
            "task_class": "unblock", "auto_generated": True, "helper_parent": "TASK-MERGED",
            "helper_kind": "manual_unblock", "mutates_canonical": True,
            "auto_created_by": "chairman-blocked-task-triage",
        }
        result = run_task_board_command(
            self.config, "assign", ["TASK-UNBLOCK", "Codex", "Claude", "Unblock helper"],
            environ={"AI_NAME": "Codex", "TASK_METADATA_JSON": json.dumps(unblock_meta)},
        )
        self.assertTrue(result.ok, result.error)

        # 5. Supervisor rotating reviewer without seat_fallbacks still fails resume identity.
        result = run_task_board_command(
            self.config, "assign", ["TASK-MERGED", "Claude2", "Codex2"],
            environ={"AI_NAME": "Supervisor"},
        )
        self.assertTrue(result.ok, result.error)
        board = json.loads(self.status_file.read_text(encoding="utf-8"))
        task = next(t for t in board["tasks"] if t["id"] == "TASK-MERGED")
        self.assertIsNone(merged_acceptance_resume_identity(task))

        # 6. Supervisor recording valid seat_fallbacks unlocks merged_acceptance_resume_identity.
        result = run_task_board_command(
            self.config, "assign", ["TASK-MERGED", "Claude2", "Codex2"],
            environ={"AI_NAME": "Supervisor", "TASK_METADATA_JSON": json.dumps({"seat_fallbacks": forged_chain})},
        )
        self.assertTrue(result.ok, result.error)
        board = json.loads(self.status_file.read_text(encoding="utf-8"))
        task = next(t for t in board["tasks"] if t["id"] == "TASK-MERGED")
        self.assertIsNotNone(merged_acceptance_resume_identity(task))


if __name__ == "__main__":
    unittest.main()
