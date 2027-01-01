from __future__ import annotations

import fcntl
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator_test_support import DispatchEnvironmentIsolation
from control_plane.domain.dispatch_policy import (
    ReadyDispatchPolicy,
    declined_failed_evidence_snapshot,
    failed_evidence_continuation_snapshot,
    invalidated_failed_evidence_snapshot,
    resolve_dispatch_target,
)

from control_plane.infra.runtime_repo import runtime_state_lock_path
from control_plane.usecases.acceptance_collection_transfer import OwnerTransfer
from control_plane.usecases.task_board_commands import (
    TASK_BOARD_SCRIPT,
    TaskBoardCommandExecutor,
    TaskBoardCommandRuntime,
    _load_task_board_module,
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


def save_state(_payload: dict) -> None:
    raise AssertionError("each test puts its own save here")


def sync_all(state: dict) -> None:
    """Like the one of the board command, it finds save_state in its module."""
    state["events"].append(f"sync {state['owner']}")
    save_state(state)


class OwnerTransferCommitTests(DispatchEnvironmentIsolation, unittest.TestCase):
    """The board, the log entry and the last check of a transfer are one step."""

    def setUp(self) -> None:
        super().setUp()
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        root = Path(temp_dir.name)
        self.status_file = root / "ai-status.json"
        self.status_file.write_text('{"owner": "old"}', encoding="utf-8")
        self.state_file, self.approval_file = root / "state.json", root / "approvals.json"
        self.events: list[str] = []

    def is_locked(self) -> bool:
        """Whether another process would have to wait for the approval queue and for the runtime state."""
        held = []
        for path in (self.approval_file.with_suffix(".lock"), runtime_state_lock_path(self.state_file)):
            with path.open("a+") as handle:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    held.append(False)
                except BlockingIOError:
                    held.append(True)
        self.assertEqual(held[0], held[1])
        return held[0]

    def record(self, name: str, error: BaseException | None = None) -> None:
        self.events.append(f"{name}:{'locked' if self.is_locked() else 'free'}")
        if error is not None:
            raise error

    def execute(self, *, stage: bool = True, refused: BaseException | None = None,
                append_error: BaseException | None = None, logged: bool = True) -> None:
        entry = {"type": "reassign", "owner_transfer_id": "transfer-1"}

        def append() -> None:
            self.record("append", append_error)
            if logged:
                with (self.status_file.parent / "ai-activity-log.jsonl").open("a", encoding="utf-8") as log:
                    log.write(json.dumps(entry) + "\n")

        class State(dict):
            owner_transfer = None

        def load() -> State:
            return State(json.loads(self.status_file.read_text(encoding="utf-8")), events=self.events)

        def save(payload: dict) -> None:
            self.record(f"save {payload['owner']}")
            written = self.status_file.with_suffix(".tmp")
            written.write_text(json.dumps({"owner": payload["owner"]}), encoding="utf-8")
            written.replace(self.status_file)

        def change(state: State, _args: list[str]) -> None:
            state["owner"] = "new"
            state.owner_transfer = OwnerTransfer(
                entry, append, self.state_file, self.approval_file,
                lambda: self.record("verify", refused))

        found = save if stage else save_state
        with mock.patch.dict(globals(), save_state=found):
            runtime = TaskBoardCommandRuntime(
                status_file=self.status_file, load_state=load, save_state=save,
                sync_all=sync_all if stage else save, read_only_commands={}, mutation_commands={"change": change})
            try:
                TaskBoardCommandExecutor(runtime).execute("change", [])
            finally:
                self.assertIs(globals()["save_state"], found)
                self.assertFalse(self.is_locked())

    def owner(self) -> str:
        return json.loads(self.status_file.read_text(encoding="utf-8"))["owner"]

    def test_checks_saves_and_logs_under_the_same_locks(self) -> None:
        self.execute()
        self.assertEqual(self.events, ["sync new", "verify:locked", "save new:locked", "append:locked"])
        self.assertEqual(self.owner(), "new")

    def test_a_runtime_whose_save_cannot_be_held_back_syncs_under_the_locks(self) -> None:
        self.execute(stage=False)
        self.assertEqual(self.events, ["verify:locked", "save new:locked", "append:locked"])
        self.assertEqual(self.owner(), "new")

    def test_a_refused_check_saves_nothing(self) -> None:
        before = self.status_file.read_bytes()
        for stage in (True, False):
            with self.subTest(stage=stage):
                self.events.clear()
                with self.assertRaisesRegex(SystemExit, "pending approval"):
                    self.execute(stage=stage, refused=SystemExit("pending approval"))
                self.assertEqual([event for event in self.events if event.startswith(("save", "append"))], [])
                self.assertEqual(self.status_file.read_bytes(), before)

    def test_a_failed_log_entry_restores_the_board_before_the_locks_are_released(self) -> None:
        replace, before = os.replace, self.status_file.read_bytes()

        def recorded(source, target, **options):
            if str(source).endswith(".before-owner-transfer"):
                self.record("restore")
            replace(source, target, **options)

        for error in (OSError("disk full"), KeyboardInterrupt()):
            for stage in (True, False):
                with self.subTest(error=error, stage=stage):
                    self.events.clear()
                    with mock.patch.object(os, "replace", recorded), self.assertRaises(type(error)):
                        self.execute(stage=stage, append_error=error)
                    self.assertEqual([event for event in self.events if event.startswith(("save", "append", "restore"))],
                                     ["save new:locked", "append:locked", "restore:locked"])
                    self.assertEqual(self.status_file.read_bytes(), before)
                    self.assertEqual(list(self.status_file.parent.glob(".ai-status.json.*owner-transfer")), [])


    def test_a_transfer_that_is_not_in_the_log_has_not_happened(self) -> None:
        before = self.status_file.read_bytes()
        with self.assertRaisesRegex(OSError, "did not keep the entry"):
            self.execute(logged=False)
        self.assertEqual(self.status_file.read_bytes(), before)
        self.assertEqual(list(self.status_file.parent.glob(".ai-status.json.*owner-transfer")), [])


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
    def test_former_owner_cannot_receive_or_decide_a_failed_evidence_request(self):
        initial = self.board()
        self.request(actor="Supervisor")
        pending = self.board()
        request_id = self.task()["acceptance_review_request"]["request_id"]
        log = self.root / "ai-activity-log.jsonl"
        for history in (
            {"previous_owners": ["Codex2 (legacy alias)"]},
            {"previous_owners": ["codex 2"]},
            {"seat_fallbacks": [{"seat": "owner", "candidate_sha": self.sha, "previous": "Codex2"}]},
        ):
            for step, board in (("request", initial), ("dispatch", pending), ("decline", pending)):
                with self.subTest(history=history, step=step):
                    self.path.write_text(json.dumps({**board, "tasks": [{**board["tasks"][0], **history}]}))
                    before = self.path.read_bytes(), log.read_bytes()
                    if step == "request":
                        self.request(actor="Supervisor", reject=True)
                    elif step == "dispatch":
                        self.assertIsNone(self.decision())
                    else:
                        self.call("decline-acceptance-review", request_id, "Findings", actor="Codex2",
                                  ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot), reject=True)
                    self.assertEqual((self.path.read_bytes(), log.read_bytes()), before)

        # A seat move for a different candidate does not identify a writer of this one.
        initial["tasks"][0].update(previous_owners=["Claude 2"], seat_fallbacks=[
            {"seat": "owner", "candidate_sha": self.product, "previous": "Codex2"}])
        self.path.write_text(json.dumps(initial))
        self.request(actor="Supervisor")
        self.assertEqual(self.decision().target_agent, "Codex2")
        self.call("decline-acceptance-review", self.task()["acceptance_review_request"]["request_id"],
                  "Findings", actor="Codex2", ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot))
        self.assertEqual(self.task()["acceptance_review_request"]["state"], "declined")

    def test_assignment_cannot_erase_a_pending_assessment(self):
        self.request(actor="Supervisor")
        request = self.task()["acceptance_review_request"]
        log = self.root / "ai-activity-log.jsonl"
        before = log.read_bytes()
        self.call("assign", "Codex", "Codex2", actor="Supervisor", reject=True,
                  TASK_METADATA_JSON='{"acceptance_review_request":null}')
        self.assertEqual(log.read_bytes(), before)
        self.assertEqual(self.decision().target_agent, "Codex2")
        self.call("assign", "Codex", "Codex2", actor="Supervisor", TASK_METADATA_JSON='{"manual_hold":true}')
        self.assertIsNone(self.decision())
        self.call("assign", "Codex", "Codex2", actor="Supervisor", TASK_METADATA_JSON='{"manual_hold":false}')
        self.assertEqual(self.task()["acceptance_review_request"], request)
        self.assertEqual(self.decision().target_agent, "Codex2")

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


class FailedEvidenceContinuationCommandTests(FailedEvidenceBoard, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.request(actor="Supervisor")
        req = self.task()["acceptance_review_request"]
        self.call(
            "decline-acceptance-review",
            req["request_id"],
            "Product defect confirmed; keep failed evidence.",
            actor="Codex2",
            ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot),
            ORCH_RUN_ID="ev-1",
            ORCH_DISPATCH_ROLE="reviewer",
            ORCH_DISPATCH_AGENT="Codex2",
            ORCH_DISPATCH_TASK_ID="TOOL",
            ORCH_DISPATCH_CANDIDATE_SHA=self.sha,
            ORCH_DISPATCH_CANDIDATE_GENERATION=(
                "failed_evidence:" + json.dumps([req["candidate_generation"], req["request_id"]])
            ),
        )
        self.declined_request = dict(self.task()["acceptance_review_request"])
        self.declined_snapshot = declined_failed_evidence_snapshot(self.task())
        self.assertIsNotNone(self.declined_snapshot)

    def continue_env(self, **overrides):
        env = {
            "TASK_EXPECTED_OWNER": "Codex",
            "TASK_EXPECTED_REVIEWER": "Codex2",
            "TASK_HANDOFF_FROM": "Codex2",
            "TASK_HANDOFF_TO": "Codex",
            "ACCEPTANCE_REVIEW_SNAPSHOT_JSON": json.dumps(self.declined_snapshot),
        }
        env.update(overrides)
        return env

    def assert_unchanged(self, command, *args, actor="Supervisor", **env):
        log_path = self.root / "ai-activity-log.jsonl"
        board_before = self.path.read_bytes()
        log_before = log_path.read_bytes() if log_path.exists() else b""
        result = run_task_board_command(self.config, command, ["TOOL", *args], environ={"AI_NAME": actor, **env})
        self.assertFalse(result.ok, f"{command} unexpectedly succeeded")
        self.assertEqual(self.path.read_bytes(), board_before)
        self.assertEqual(log_path.read_bytes() if log_path.exists() else b"", log_before)

    def ruling_message(self):
        return f"Continue request_id={self.declined_request['request_id']} candidate_sha={self.sha}"

    @staticmethod
    def delivery(task):
        from control_plane.tests.test_acceptance_collection_transfer import MANAGED, MANAGED_FIELDS

        checks = {"ci_run_url", "pr_url", "quick_check_status", "full_check_status", "full_check_run_url"}
        return {key: value for key, value in task.items()
                if MANAGED.search(key) or key in MANAGED_FIELDS or key in checks}

    def test_message_bound_same_assignment(self):
        message = self.ruling_message()
        env = {"TASK_EXPECTED_OWNER": "Codex", "TASK_EXPECTED_REVIEWER": "Codex2"}
        before = self.delivery(self.task())
        self.assertIsNone(self.decision())
        self.call("reassign", "Codex", "Codex2", message, actor="Supervisor", **env)
        self.assertEqual(self.delivery(self.task()), before)
        self.assertEqual(self.decision().target_agent, "Codex")
        self.assert_unchanged("reassign", "Codex", "Codex2", message, **env)
        self.assert_unchanged("assign", "Codex", "Codex2", TASK_METADATA_JSON=json.dumps(
            {"engineering_continuation": self.task()["engineering_continuation"]}))

    def test_assign_preserves_the_ruling_but_can_still_pause_the_owner(self):
        before = self.delivery(self.task())
        for continuing in (False, True):
            if continuing:
                self.call("reassign", "Codex", "Codex2", "Continue", actor="Supervisor", **self.continue_env())
            original = self.path.read_bytes()
            for change in ({"acceptance_review_request": None}, {"candidate_generation": "other"},
                           {"ci_status": "success"}, {"acceptance_review_history": []},
                           {"mutates_canonical": 1}, {"merge_sha": None},
                           {"worker_outcomes": {}}, {"required_acceptance": []}, {"previous_owners": []},
                           {"evidence_refs": ["replacement"]}, {"review_file": "other.md"}):
                with self.subTest(continuing=continuing, change=change):
                    self.path.write_bytes(original)
                    self.assert_unchanged("assign", "Codex", "Codex2", TASK_METADATA_JSON=json.dumps(change))
            self.path.write_bytes(original)
            self.assert_unchanged("assign", "Codex", "Codex2", TASK_ACCEPTANCE="Different obligation")
            self.assert_unchanged("assign", "Claude", "Codex2")
            with self.subTest(continuing=continuing, pause=True):
                self.call("assign", "Codex", "Codex2", actor="Supervisor", TASK_METADATA_JSON='{"manual_hold":true}')
                self.assertIsNone(self.decision())
                self.assert_unchanged("assign", "Codex", "Codex2", actor="Codex",
                                      TASK_METADATA_JSON='{"manual_hold":false}')
                self.call("assign", "Codex", "Codex2", actor="Supervisor", TASK_METADATA_JSON='{"manual_hold":false}')
                self.assertEqual(self.delivery(self.task()), {**before, "manual_hold": False})
                if continuing:
                    self.assertEqual(self.decision().target_agent, "Codex")
                else:
                    self.assertIsNone(self.decision())

    def test_continuation_checks_original_owner_against_legacy_eligibility_lists(self):
        board = self.board()
        task = board["tasks"][0]
        for eligibility in (["Codex2"], {"agents": ["Codex2"]}, {"owner": ["Claude"], "reviewer": ["Codex2"]}):
            with self.subTest(eligibility=eligibility):
                task["eligible_agents"] = eligibility
                self.path.write_text(json.dumps(board))
                self.assert_unchanged("reassign", "Codex", "Codex2", "Continue", **self.continue_env())
        task["eligible_agents"] = ["Codex", "Codex2"]
        self.path.write_text(json.dumps(board))
        self.call("reassign", "Codex", "Codex2", "Continue", actor="Supervisor", **self.continue_env())
        self.assertEqual(self.decision().target_agent, "Codex")

    def test_continuation_cannot_change_seats_even_if_eligible(self):
        board = self.board()
        for role in ("owner", "reviewer"):
            board["tasks"][0]["eligible_agents"][role].append("Claude")
        self.path.write_text(json.dumps(board))
        for owner, reviewer in (("Claude", "Codex2"), ("Codex", "Claude"), ("Claude", "Codex")):
            with self.subTest(owner=owner, reviewer=reviewer):
                self.assert_unchanged("reassign", owner, reviewer, self.ruling_message(),
                                      TASK_EXPECTED_OWNER="Codex", TASK_EXPECTED_REVIEWER="Codex2")
                self.assert_unchanged("reassign", owner, reviewer, "Continue",
                                      **self.continue_env(TASK_HANDOFF_TO=owner))

    def test_message_bound_reassignment_dispatches_once(self):
        from adapters.base import DeliveryResult
        from common import apply_worker_unit_env
        from control_plane.runtime import supervisor_runtime as runtime

        board = self.board()
        task = board["tasks"][0]
        task.update(quick_check_status="success", full_check_status="failure",
                    full_check_run_url=self.ci["CI_RUN_URL"], acceptance_review_history=[{"request_id": "prior"}])
        self.path.write_text(json.dumps(board))
        before = self.delivery(task)
        state = {"workers": {}, "queue": {"events": {}}}
        self.assertFalse(runtime.dispatch_ready_tasks(self.config, state, {}))
        self.assertEqual(self.delivery(self.task()), before)
        message = self.ruling_message()
        self.assertTrue(runtime.persist_task_reassignment(
            self.config, task_id="TOOL", new_owner="Codex", new_reviewer="Codex2", message=message,
        ))
        self.assertEqual(self.delivery(self.task()), before)
        handoff, = self.board()["handoffs"][len(board["handoffs"]):]
        self.assertEqual((handoff["from"], handoff["to"], handoff["message"]), ("Codex2", "Codex", message))
        self.assert_unchanged("reassign", "Codex", "Codex2", message,
                              TASK_EXPECTED_OWNER="Codex", TASK_EXPECTED_REVIEWER="Codex2")
        self.assertEqual(self.decision().target_agent, "Codex")
        with mock.patch.object(runtime, "build_adapter") as adapter:
            deliver = adapter.return_value.deliver
            deliver.return_value = DeliveryResult(True, "codex", "codex", "codex", True, False, run_id="fix")
            for _ in range(4):
                runtime.dispatch_ready_tasks(self.config, state, {})
                runtime.process_queue(self.config, state, {})
                runtime.save_runtime_state(self.config, state)
                state = runtime.load_runtime_state(self.config)
                self.assertEqual(self.delivery(self.task()), before)
            if not deliver.called:
                current = self.task()
                self.fail(
                    f"Expected one owner delivery, got none. "
                    f"Owner eligible={runtime.task_is_dispatch_eligible_for_agent(current, current['owner'])}, "
                    f"failed review available={runtime._failed_review_available(self.config, state, current, {})}, "
                    f"events={len(runtime.load_event_queue(self.config))}"
                )
            deliver.assert_called_once()
            self.assertEqual(state["workers"]["fix"]["agent_id"], "codex")
            self.assertEqual(len(runtime.load_event_queue(self.config)), 1)
            metadata = deliver.call_args.args[0].metadata
            self.assertEqual(metadata["dispatch_role"], "owner")
            self.assertNotEqual(metadata.get("dispatch_access"), "evidence_only")
            env = {}
            apply_worker_unit_env(env, self.config, "fix", metadata)
            self.call("start", "Repair", **env)
            self.call("progress", "Verifying", **env)
            self.assertEqual(self.delivery(self.task()), before)
            self.git("commit", "--allow-empty", "-m", "Repair", "-m", "LLM-Agent: Codex")
            sha2 = self.git("rev-parse", "HEAD")
            self.call("handoff", "Codex2", "Review repair", CANDIDATE_SHA=sha2,
                      CANDIDATE_BRANCH="codex/tool", PR_URL=self.ci["PR_URL"], **env)
            worker = state["workers"]["fix"]
            submitted = self.task()
            self.assertIsNotNone(runtime._reported_end(worker, submitted))
            for field, value in (("agent", "Codex2"), ("role", "reviewer"), ("candidate_sha", self.sha),
                                 ("candidate_generation", before["candidate_generation"]), ("command", "approve")):
                with self.subTest(stale_receipt=field), mock.patch.dict(submitted["worker_outcomes"]["fix"], {field: value}):
                    self.assertIsNone(runtime._reported_end(worker, submitted))
            self.assertTrue(runtime.poll_workers(self.config, state, provider_report={}))
            self.assertEqual(worker["terminal_outcome"], "advanced")
        self.assert_fresh_handoff(before, sha2)

    def assert_fresh_handoff(self, before, sha):
        task = self.task()
        self.assertNotIn("engineering_continuation", task)
        self.assertNotEqual(task["candidate_generation"], before["candidate_generation"])
        archived = task["acceptance_review_history"][-1]
        self.assertEqual({k: archived[k] for k in self.declined_request}, self.declined_request)
        self.assertEqual(archived["next_candidate_generation"], task["candidate_generation"])
        expected = dict(before)
        for field in ("acceptance_review_request", "ci_status", "ci_sha", "ci_run_url",
                      "quick_check_status", "full_check_status", "full_check_run_url"):
            expected.pop(field, None)
        expected.update(status="review", candidate_sha=sha, candidate_generation=task["candidate_generation"],
                        candidate_review_handoff={**before["candidate_review_handoff"], "candidate_sha": sha,
                                                  "candidate_generation": task["candidate_generation"]},
                        acceptance_review_history=[*before.get("acceptance_review_history", []), archived])
        self.assertEqual(self.delivery(task), expected)
        self.assertEqual(self.decision().target_agent, "Codex2")
        self.assert_unchanged("approve", "Old sha", actor="Codex2", REVIEWED_SHA=self.sha)
        self.assert_unchanged("approve", "Self approval", actor="Codex", REVIEWED_SHA=sha)
        self.call("approve", "Fresh review", actor="Codex2", REVIEWED_SHA=sha)
        self.assertEqual(self.task()["status"], "integrating")
        self.assertEqual(self.task()["reviewed_sha"], sha)
        self.assertEqual(self.task()["acceptance_review_history"], expected["acceptance_review_history"])

    def test_message_bound_reassignment_rejects_stale_or_partial_binding(self):
        rid = self.declined_request["request_id"]
        env = {"TASK_EXPECTED_OWNER": "Codex", "TASK_EXPECTED_REVIEWER": "Codex2"}
        for message in ("Continue", rid, self.sha, f"{rid[:-1]} {self.sha}", f"{rid} {self.sha[:12]}",
                        f"x{rid} {self.sha}", f"{rid} {self.sha}0", f"{rid} {self.product}"):
            with self.subTest(message=message):
                self.assert_unchanged("reassign", "Codex", "Codex2", message, **env)
        explicit = self.continue_env()
        keys = sorted(explicit.keys() - env.keys())
        for mask in range(1, 7):
            partial = {k: explicit[k] for i, k in enumerate(keys) if mask & (1 << i)}
            with self.subTest(keys=list(partial)):
                self.assert_unchanged("reassign", "Codex", "Codex2", self.ruling_message(), **env, **partial)
        self.assert_unchanged("reassign", "Codex", "Codex2", self.ruling_message(), **env, TASK_HANDOFF_TO="")
        board = self.board()
        board["tasks"][0]["acceptance_review_request"]["request_id"] = "0" * 32
        self.path.write_text(json.dumps(board))
        self.assertIsNotNone(declined_failed_evidence_snapshot(self.task()))
        for stale in (rid, self.ruling_message()):
            self.assert_unchanged("reassign", "Codex", "Codex2", stale, **env)

    def test_message_bound_reassignment_preserves_authority_and_holds(self):
        def reject(**changes):
            env = {"TASK_EXPECTED_OWNER": "Codex", "TASK_EXPECTED_REVIEWER": "Codex2", **changes}
            self.assert_unchanged("reassign", "Codex", "Codex2", self.ruling_message(), **env)

        for change in ({"actor": "Codex"}, {"actor": "Codex2"}, {"ORCH_RUN_ID": "worker"},
                       {"TASK_EXPECTED_OWNER": ""}, {"TASK_EXPECTED_REVIEWER": ""},
                       {"TASK_EXPECTED_OWNER": "Claude"}, {"TASK_EXPECTED_REVIEWER": "Claude"},
                       {"TASK_REASSIGN_REOPEN": "1"}, {"TASK_EVIDENCE_REF": "not a repair"}):
            with self.subTest(change=change):
                reject(**change)
        initial = self.board()
        for change in ({"operator_pause": True}, {"paused": True}, {"pending_approval": True},
                       {"requires_human_approval": True}, {"gate_status": "pending_approval"},
                       {"previous_owners": ["Codex2"]}, {"previous_owners": ["Codex2 (legacy alias)"]},
                       {"seat_fallbacks": [{"seat": "owner", "previous": "codex 2", "candidate_sha": self.sha}]},
                       {"acceptance_review_request": {**self.declined_request, "state": "pending"}}):
            self.path.write_text(json.dumps({**initial, "tasks": [{**initial["tasks"][0], **change}]}))
            reject()
        self.path.write_text(json.dumps({**initial, "blockers": [{"task_id": "TOOL", "status": "open"}]}))
        reject()
        self.path.write_text(json.dumps(initial))
        state = Path(self.config["paths"]["state_file"])
        for status in ("running", "retry_backoff", "suspended_approval"):
            state.write_text(json.dumps({"workers": {"w": {"task_id": "TOOL", "status": status}}}))
            reject()
        state.write_text(json.dumps({"dispatch_pauses": [{"task_id": "TOOL", "kind": "manual"}]}))
        reject()
        state.write_text(json.dumps({"workers": {}}))
        Path(self.config["paths"]["approval_queue"]).write_text(json.dumps({
            "pending": [{"task_id": "TOOL", "status": "pending"}],
        }))
        reject()

    def test_human_authorization_holds_apply_before_and_after_continuation(self):
        original = self.board()
        task = original["tasks"][0]
        for field in ("operator_authorization_required", "human_gate"):
            with self.subTest(before=field):
                self.path.write_text(json.dumps({**original, "tasks": [{**task, field: True}]}))
                self.assert_unchanged("reassign", "Codex", "Codex2", self.ruling_message(),
                                      TASK_EXPECTED_OWNER="Codex", TASK_EXPECTED_REVIEWER="Codex2")
        self.path.write_text(json.dumps(original))
        self.call("reassign", "Codex", "Codex2", "Continue", actor="Supervisor", **self.continue_env())
        continued = self.board()
        self.assertEqual(self.decision().target_agent, "Codex")
        for field in ("operator_authorization_required", "human_gate"):
            with self.subTest(after=field):
                held = {**continued["tasks"][0], field: True}
                self.path.write_text(json.dumps({**continued, "tasks": [held]}))
                self.assertIsNone(self.decision())
                self.assert_unchanged("start", "Repair", actor="Codex")

    def test_pending_approval_of_a_dropped_run_cannot_be_attributed_to_another_card(self):
        from control_plane.infra.runtime_repo import _run_mark

        state = Path(self.config["paths"]["state_file"])
        approvals = Path(self.config["paths"]["approval_queue"])
        approvals.write_text(json.dumps({"pending": [{"task_id": "OTHER", "worker_run_id": " gone "}]}))
        original = self.path.read_bytes()
        for history in ({"ended_runs": [_run_mark("gone")]}, {}):
            with self.subTest(history=history):
                self.path.write_bytes(original)
                state.write_text(json.dumps({"workers": {}, "maintenance": history}))
                self.assert_unchanged("reassign", "Codex", "Codex2", "Continue", **self.continue_env())

        # With a complete history, an unrelated approval does not hold this card.
        self.path.write_bytes(original)
        state.write_text(json.dumps({"workers": {}, "maintenance": {"ended_runs": []}}))
        self.call("reassign", "Codex", "Codex2", "Continue", actor="Supervisor", **self.continue_env())
        self.assertEqual(self.decision().target_agent, "Codex")

    def test_continuation_checks_the_card_named_on_the_lease_and_pending_queue(self):
        state = Path(self.config["paths"]["state_file"])
        approvals = Path(self.config["paths"]["approval_queue"])
        lease = {"task_id": "OTHER", "request_snapshot": {"metadata": {"task": {"id": "TOOL"}}}}
        initial = self.path.read_bytes()
        for status, pauses, pending in (
            ("running", [], []), ("manual_pending", [], []),
            ("completed", [{"worker_run_id": "w"}], []),
            ("completed", [], [{"worker_run_id": "w"}]),
        ):
            with self.subTest(status=status, pauses=pauses, pending=pending):
                self.path.write_bytes(initial)
                state.write_text(json.dumps({"workers": {"w": {**lease, "status": status}},
                                             "dispatch_pauses": pauses}))
                approvals.write_text(json.dumps({"pending": pending}))
                self.assert_unchanged("reassign", "Codex", "Codex2", self.ruling_message(),
                                      TASK_EXPECTED_OWNER="Codex", TASK_EXPECTED_REVIEWER="Codex2")

    def test_continuation_cannot_hide_holds_by_changing_runtime_paths(self):
        initial = self.path.read_bytes()
        for env_key, key, hold in (
            ("ORCH_STATE_FILE", "state_file", {"dispatch_pauses": [{"task_id": "TOOL"}]}),
            ("ORCH_APPROVAL_QUEUE_FILE", "approval_queue", {"pending": [{"task_id": "TOOL"}]}),
        ):
            path = Path(self.config["paths"][key])
            path.write_text(json.dumps(hold))
            with self.subTest(env_key=env_key):
                self.path.write_bytes(initial)
                self.assert_unchanged("reassign", "Codex", "Codex2", "Continue",
                                      **self.continue_env(**{env_key: ""}))
            path.unlink()
        settings = self.root / ".orchestrator" / "config.json"
        settings.parent.mkdir(exist_ok=True)
        settings.write_text(json.dumps({"paths": {"state_file": "actual-state.json"}}))
        (self.root / "actual-state.json").write_text(json.dumps({
            "workers": {"active": {"task_id": "TOOL", "status": "running"}},
        }))
        self.path.write_bytes(initial)
        self.assert_unchanged("reassign", "Codex", "Codex2", "Continue", **self.continue_env())

    def test_continuation_refuses_a_lost_runtime_lease(self):
        from control_plane.infra.runtime_repo import save_runtime_state

        initial = self.path.read_bytes()
        path = Path(self.config["paths"]["state_file"])
        save_runtime_state(self.config, {"workers": {"active": {"task_id": "TOOL", "status": "running"}}})
        for replacement in (None, {}, {"workers": {}}):
            with self.subTest(replacement=replacement):
                self.path.write_bytes(initial)
                if replacement is None:
                    path.unlink()
                else:
                    path.write_text(json.dumps(replacement))
                self.assert_unchanged("reassign", "Codex", "Codex2", "Continue", **self.continue_env())

    def test_late_holds_prevent_continuation_before_board_and_log_writes(self):
        api = _load_task_board_module(self.root, TASK_BOARD_SCRIPT)
        original = api.recompute_workload
        for command in ("reassign", "resume-blocked"):
            if command == "resume-blocked":
                self.call("blocker", "Waiting", "Codex2")
            args = ("Codex", "Codex2") if command == "reassign" else ("in_progress",)
            initial = self.path.read_bytes()
            for key, hold in (
                ("state_file", {"dispatch_pauses": [{"task_id": "TOOL"}]}),
                ("state_file", {"workers": {"active": {"task_id": "TOOL", "status": "running"}}}),
                ("approval_queue", {"pending": [{"task_id": "TOOL"}]}),
            ):
                path = Path(self.config["paths"][key])

                def before_save(state):
                    original(state)
                    path.write_text(json.dumps(hold))

                with self.subTest(command=command, hold=hold), mock.patch.object(api, "recompute_workload", before_save):
                    self.path.write_bytes(initial)
                    self.assert_unchanged(command, *args, "Continue", **self.continue_env())
                    self.assertTrue(path.is_file())
                path.unlink()
                self.path.write_bytes(initial)

    def test_owner_cannot_act_on_a_continuation_held_after_reassignment(self):
        self.call("reassign", "Codex", "Codex2", "Continue", actor="Supervisor", **self.continue_env())
        before = self.delivery(self.task())
        self.git("commit", "--allow-empty", "-m", "Repair", "-m", "LLM-Agent: Codex")
        sha = self.git("rev-parse", "HEAD")
        candidate = {"CANDIDATE_SHA": sha, "CANDIDATE_BRANCH": "codex/tool", "PR_URL": self.ci["PR_URL"]}
        initial = self.path.read_bytes()
        for key, hold in (
            ("state_file", {"dispatch_pauses": [{"task_id": "TOOL", "kind": "manual"}]}),
            ("approval_queue", {"pending": [{"task_id": "TOOL", "status": "pending"}]}),
            ("state_file", {"workers": {"w": {"task_id": "TOOL", "status": "running", "agent_id": "codex"}}}),
        ):
            path = Path(self.config["paths"][key])
            path.write_text(json.dumps(hold))
            for command, args in (("start", ["Repair"]), ("progress", ["Tests"]), ("handoff", ["Codex2", "Review"])):
                with self.subTest(hold=key, command=command, reason=list(hold)):
                    self.path.write_bytes(initial)
                    self.assert_unchanged(command, *args, actor="Codex", **candidate)
            path.unlink()

        # Another task's lease does not prevent the owner from finishing this one.
        self.path.write_bytes(initial)
        Path(self.config["paths"]["state_file"]).write_text(json.dumps(
            {"workers": {"w": {"task_id": "ELSEWHERE", "status": "running"}}}))
        self.call("start", "Repair")
        self.call("progress", "Tests")
        self.assertEqual(self.delivery(self.task()), before)
        self.call("handoff", "Codex2", "Review", **candidate)
        self.assert_fresh_handoff(before, sha)

    def test_only_the_current_continuation_lease_can_be_its_own_writer(self):
        from control_plane.runtime import supervisor_runtime as runtime

        self.call("reassign", "Codex", "Codex2", "Continue", actor="Supervisor", **self.continue_env())
        api = _load_task_board_module(self.root, TASK_BOARD_SCRIPT)
        state = Path(self.config["paths"]["state_file"])
        approvals = Path(self.config["paths"]["approval_queue"])
        task = self.task()
        event = runtime.build_dispatch_event(task, "Codex", "owned_in_progress_dispatch", {"TOOL": task})
        given = event["task"]
        # Exercise the commit guard separately from the scheduler's admission decision.
        metadata = {"task": given, "dispatch_role": "owner", "dispatch_agent": "Codex",
                    "dispatch_task_id": "TOOL", "dispatch_candidate_sha": self.sha,
                    "dispatch_candidate_generation": task["candidate_generation"]}
        worker = {"run_id": "fix", "reservation_id": "lease-fix", "task_id": "TOOL", "status": "running",
                  "agent_id": "codex", "request_snapshot": {"metadata": metadata, "reason": event["reason"]}}

        def check(current, **others):
            state.write_text(json.dumps({"workers": {"fix": current, **others}}))
            with mock.patch.dict(os.environ, ORCH_RUN_ID="fix", ORCH_DISPATCH_LEASE_ID="lease-fix"):
                api._guard_runtime_continuation_holds(self.board(), self.task(), state, approvals)

        check(worker)
        for missing in ("engineering_continuation", "acceptance_review_request", "candidate_generation"):
            with self.subTest(missing=missing), self.assertRaises(SystemExit):
                stale = {k: v for k, v in given.items() if k != missing}
                check({**worker, "request_snapshot": {"metadata": {**metadata, "task": stale}}})
        for status in ("retry_backoff", "suspended_approval", "waiting_approval", "completed"):
            with self.subTest(status=status), self.assertRaises(SystemExit):
                check({**worker, "status": status})
        with self.assertRaises(SystemExit):
            check(worker, other={"task_id": "TOOL", "status": "running"})
        approvals.write_text(json.dumps({"pending": [{"worker_run_id": "lease-fix"}]}))
        with self.assertRaises(SystemExit):
            check(worker)

    def test_continuation_keeps_pause_and_approval_locks_through_both_writes(self):
        api = _load_task_board_module(self.root, TASK_BOARD_SCRIPT)
        locks = (Path(self.config["paths"]["approval_queue"]).with_suffix(".lock"),
                 runtime_state_lock_path(Path(self.config["paths"]["state_file"])))
        writes = []

        def observe(write):
            def record(payload):
                for path in locks:
                    with path.open("a+") as handle, self.assertRaises(BlockingIOError):
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                writes.append(write.__name__)
                write(payload)
            return record

        before = self.delivery(self.task())
        with mock.patch.object(api, "save_state", observe(api.save_state)), \
                mock.patch.object(api, "append_log", observe(api.append_log)):
            self.call("reassign", "Codex", "Codex2", "Continue", actor="Supervisor", **self.continue_env())
        self.assertCountEqual(writes, ["save_state", "append_log"])
        self.assertEqual(self.delivery(self.task()), before)
        for path in locks:
            with path.open("a+") as handle:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_unsettled_delivery_requires_its_own_ending_before_continuation(self):
        state = Path(self.config["paths"]["state_file"])
        initial = self.path.read_bytes()
        # The reviewer has a real ending on this board. It cannot end a
        # different run or a different delivery under a reused run name.
        worker = {"status": "interrupted", "task_id": "TOOL", "mode": "file_inbox"}
        for run, details in (
            ("other", worker),
            ("other", {"status": "failed", "task_id": "TOOL", "delivery_phase": "delivering"}),
            ("other", {"status": "completed", "task_id": "TOOL", "given_up": True}),
            ("ev-1", {**worker, "request_snapshot": {"metadata": {"dispatch_role": "owner"}}}),
        ):
            for pruned in (False, True):
                with self.subTest(run=run, details=details, pruned=pruned):
                    self.path.write_bytes(initial)
                    records = {run: details}
                    runtime = ({"maintenance": {"pruned_worker_evidence": records}} if pruned
                               else {"workers": records})
                    state.write_text(json.dumps(runtime))
                    self.assert_unchanged("reassign", "Codex", "Codex2", self.ruling_message(),
                                          TASK_EXPECTED_OWNER="Codex", TASK_EXPECTED_REVIEWER="Codex2")

        self.path.write_bytes(initial)
        before = self.delivery(self.task())
        state.write_text(json.dumps({"workers": {"ev-1": worker}}))
        self.call("reassign", "Codex", "Codex2", self.ruling_message(), actor="Supervisor",
                  TASK_EXPECTED_OWNER="Codex", TASK_EXPECTED_REVIEWER="Codex2")
        self.assertEqual(self.delivery(self.task()), before)

    def test_continuation_waits_for_the_recorded_worker_result(self):
        from control_plane.domain.worker_lifecycle import consume_result

        state = Path(self.config["paths"]["state_file"])
        result = self.root / "result.json"
        report = {"outcome": "progress", "summary": "Finished collecting", "task_status_written": "progress",
                  "blocker": None, "verification": []}
        worker = {"run_id": "collect", "task_id": "TOOL", "result_path": str(result)}
        self.assertTrue(consume_result(worker, report, completed_at=self.declined_request["resolved_at"]))
        pruned = {"maintenance": {"pruned_worker_evidence": {"collect": worker}}}
        result.write_text(json.dumps({**report, "outcome": "blocked", "blocker": "Waiting"}))
        original = self.path.read_bytes()
        for command, args in (("reassign", ("Codex", "Codex2")), ("resume-blocked", ("in_progress",))):
            if command == "resume-blocked":
                self.call("blocker", "Waiting", "Codex2")
            initial = self.path.read_bytes()
            for runtime in ({"workers": {"collect": worker}}, pruned):
                with self.subTest(command=command, pruned=runtime is pruned):
                    self.path.write_bytes(initial)
                    state.write_text(json.dumps(runtime))
                    self.assert_unchanged(command, *args, "Continue", **self.continue_env())
            self.path.write_bytes(original)

        # An unrelated run cannot hold this card. A recorded result for this
        # run still counts after the worker moves out of the live list.
        result.write_text(json.dumps(report))
        other = {**worker, "run_id": "other", "task_id": "OTHER"}
        state.write_text(json.dumps({**pruned, "workers": {"other": other}}))
        before = self.delivery(self.task())
        self.call("reassign", "Codex", "Codex2", "Continue", actor="Supervisor", **self.continue_env())
        self.assertEqual(self.delivery(self.task()), before)

    def test_receipt_still_identifies_pauses_and_approvals_after_worker_pruning(self):
        state = Path(self.config["paths"]["state_file"])
        approvals = Path(self.config["paths"]["approval_queue"])
        board = self.board()
        board["tasks"][0]["worker_outcomes"]["ev-1"]["lease_id"] = "reservation-1"
        for run in ("ev-1", "reservation-1"):
            for kind in ("dispatch_pauses", "pending"):
                with self.subTest(run=run, kind=kind):
                    self.path.write_text(json.dumps(board))
                    hold = {kind: [{"worker_run_id": run}]}
                    state.write_text(json.dumps(hold if kind == "dispatch_pauses" else {}))
                    approvals.write_text(json.dumps(hold if kind == "pending" else {}))
                    self.assert_unchanged("reassign", "Codex", "Codex2", "Hold", **self.continue_env())

    def test_active_and_pruned_records_share_a_reservation_but_not_a_reused_name(self):
        state = Path(self.config["paths"]["state_file"])
        initial = self.path.read_bytes()
        old = {"run_id": "old", "task_id": "TOOL", "reservation_id": "shared", "status": "completed"}
        live = {"run_id": "current", "task_id": "OTHER", "reservation_id": "shared", "status": "running"}
        history = {"maintenance": {"pruned_worker_evidence": {"old": old}}}
        for change in (
            {"workers": {"current": live}},
            {"workers": {"current": {**live, "status": "completed"}},
             "dispatch_pauses": [{"worker_run_id": "current", "task_id": "OTHER"}]},
        ):
            with self.subTest(change=change):
                self.path.write_bytes(initial)
                state.write_text(json.dumps({**history, **change}))
                self.assert_unchanged("reassign", "Codex", "Codex2", "Hold", **self.continue_env())

        self.path.write_bytes(initial)
        other = {**live, "run_id": "old", "reservation_id": "unrelated"}
        state.write_text(json.dumps({**history, "workers": {"old": other}}))
        self.call("reassign", "Codex", "Codex2", "Continue", actor="Supervisor", **self.continue_env())
        self.assertEqual(self.decision().target_agent, "Codex")

    def test_rejects_unauthorized_unpinned_held_leased_or_bypass_continuation(self):
        # Unauthorized actors and worker env
        self.assert_unchanged("reassign", "Codex", "Codex2", "Continue", actor="Codex", **self.continue_env())
        self.assert_unchanged("reassign", "Codex", "Codex2", "Continue", actor="Codex2", **self.continue_env())
        self.assert_unchanged(
            "reassign", "Codex", "Codex2", "Continue", actor="Supervisor",
            ORCH_RUN_ID="worker-run", **self.continue_env(),
        )
        # Missing/wrong handoff/expected/snapshot/reopen
        for bad in (
            {"TASK_HANDOFF_FROM": ""},
            {"TASK_HANDOFF_FROM": "Claude"},
            {"TASK_HANDOFF_FROM": "Codex"},
            {"TASK_HANDOFF_FROM": "Supervisor"},
            {"TASK_HANDOFF_TO": ""},
            {"TASK_HANDOFF_TO": "Codex2"},
            {"TASK_EXPECTED_OWNER": ""},
            {"TASK_EXPECTED_OWNER": "Codex2"},
            {"TASK_EXPECTED_REVIEWER": ""},
            {"TASK_EXPECTED_REVIEWER": "Codex"},
            {"ACCEPTANCE_REVIEW_SNAPSHOT_JSON": ""},
            {"ACCEPTANCE_REVIEW_SNAPSHOT_JSON": "{bad"},
            {"ACCEPTANCE_REVIEW_SNAPSHOT_JSON": json.dumps({**self.declined_snapshot, "candidate_sha": self.product})},
            {"ACCEPTANCE_REVIEW_SNAPSHOT_JSON": json.dumps({**self.declined_snapshot, "request_id": "other"})},
            {"TASK_REASSIGN_REOPEN": "1"},
        ):
            with self.subTest(bad=bad):
                self.assert_unchanged("reassign", "Codex", "Codex2", "Continue", **self.continue_env(**bad))
        # Owner bypass via start / handoff
        self.assert_unchanged("start", "Bypass start", actor="Codex")
        self.assert_unchanged(
            "handoff", "Codex2", "Bypass handoff", actor="Codex",
            CANDIDATE_SHA=self.sha, CANDIDATE_BRANCH="codex/tool",
        )
        # Ineligible owner
        self.assert_unchanged("reassign", "Claude", "Codex2", "Ineligible", **self.continue_env(TASK_HANDOFF_TO="Claude"))

        initial = self.board()
        for board_change in (
            {"tasks": [{**initial["tasks"][0], "human_hold": True}]},
            {"tasks": [{**initial["tasks"][0], "manual_hold": True}]},
            {"tasks": [{**initial["tasks"][0], "operator_hold": True}]},
            {"tasks": [{**initial["tasks"][0], "operator_pause": True}]},
            {"tasks": [{**initial["tasks"][0], "external_gate": True}]},
            {"tasks": [{**initial["tasks"][0], "dispatch_hold_reason": "manual"}]},
            {"tasks": [{**initial["tasks"][0], "non_dispatchable": True}]},
            {"tasks": [{**initial["tasks"][0], "previous_owners": ["Codex2"]}]},
            {"tasks": [{**initial["tasks"][0], "acceptance_review_history": "bad"}]},
            {"tasks": [{**initial["tasks"][0], "acceptance_review_request": {**self.declined_request, "state": "pending"}}]},
            {**initial, "blockers": [{"task_id": "TOOL", "owner": "Codex", "waiting_for": "Codex2", "status": "open"}]},
        ):
            with self.subTest(board_change=list(board_change.keys())):
                self.path.write_text(json.dumps({**initial, **board_change}))
                self.assert_unchanged("reassign", "Codex", "Codex2", "Continue", **self.continue_env())
        self.path.write_text(json.dumps(initial))

        # Runtime state holds: active worker leases, dispatch_pauses, malformed JSON
        state_file = Path(self.config["paths"]["state_file"])
        approvals_file = Path(self.config["paths"]["approval_queue"])
        for status in ("running", "retry_backoff", "suspended_approval"):
            with self.subTest(lease_status=status):
                state_file.write_text(json.dumps({"workers": {"w1": {"task_id": "TOOL", "status": status}}}))
                self.assert_unchanged("reassign", "Codex", "Codex2", "Continue", **self.continue_env())
        state_file.write_text(json.dumps({"workers": {}, "dispatch_pauses": [{"task_id": "TOOL", "kind": "manual"}]}))
        self.assert_unchanged("reassign", "Codex", "Codex2", "Continue", **self.continue_env())
        state_file.write_text("{broken")
        self.assert_unchanged("reassign", "Codex", "Codex2", "Continue", **self.continue_env())
        # Pending approval directly on task and indirectly via worker_run_id
        state_file.write_text(json.dumps({"workers": {"w1": {"task_id": "TOOL", "status": "completed"}}}))
        approvals_file.write_text(json.dumps({"pending": [{"task_id": "TOOL", "status": "pending"}]}))
        self.assert_unchanged("reassign", "Codex", "Codex2", "Continue", **self.continue_env())
        approvals_file.write_text(json.dumps({"pending": [{"worker_run_id": "w1", "status": "pending"}]}))
        self.assert_unchanged("reassign", "Codex", "Codex2", "Continue", **self.continue_env())
        approvals_file.write_text("{broken")
        self.assert_unchanged("reassign", "Codex", "Codex2", "Continue", **self.continue_env())

    def test_explicit_continuation_preserves_delivery_until_replacement_review(self):
        before = self.delivery(self.task())
        self.call("reassign", "Codex", "Codex2", "Continue tool fix", actor="Supervisor", **self.continue_env())
        record = self.task()["engineering_continuation"]
        self.assertEqual(record["by"], "Supervisor")
        for key in ("task_id", "request_id", "candidate_sha", "candidate_generation", "owner", "reviewer"):
            self.assertEqual(record[key], self.declined_request[key])
        self.assertEqual(self.delivery(self.task()), before)
        entries = [json.loads(line) for line in (self.root / "ai-activity-log.jsonl").read_text().splitlines()]
        self.assertEqual(entries[-1]["engineering_continuation"], record)
        self.assert_unchanged("reassign", "Codex", "Codex2", "Replay", **self.continue_env())
        self.assert_unchanged("reopen", "Bypass", actor="Codex")
        self.assert_unchanged("handoff", "Codex2", "Same candidate", actor="Codex",
                              CANDIDATE_SHA=self.sha[:12], CANDIDATE_BRANCH="codex/tool")
        self.call("start", "Repair")
        self.assertEqual(self.delivery(self.task()), before)
        self.call("progress", "Tests")
        self.assertEqual(self.delivery(self.task()), before)
        self.git("commit", "--allow-empty", "-m", "Follow-up fix", "-m", "LLM-Agent: Codex")
        sha2 = self.git("rev-parse", "HEAD")
        for head in (self.sha, sha2):
            self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_HEAD_SHA": head})
            self.assertEqual(self.delivery(self.task()), before)
        self.assert_unchanged("handoff", "Codex2", "Missing branch", actor="Codex",
                              CANDIDATE_SHA=sha2, CANDIDATE_BRANCH="")
        self.call("handoff", "Codex2", "New candidate", CANDIDATE_SHA=sha2,
                  CANDIDATE_BRANCH="codex/tool", PR_URL=self.ci["PR_URL"])
        self.assertEqual(self.task()["acceptance_review_history"][-1]["engineering_continuation"], record)
        self.assert_unchanged("reassign", "Codex", "Codex2", self.ruling_message(),
                              TASK_EXPECTED_OWNER="Codex", TASK_EXPECTED_REVIEWER="Codex2")
        self.assert_fresh_handoff(before, sha2)

    def test_drifted_continuation_cannot_dispatch_start_or_hand_off(self):
        self.call("reassign", "Codex", "Codex2", "Continue", actor="Supervisor", **self.continue_env())
        self.git("commit", "--allow-empty", "-m", "Repair", "-m", "LLM-Agent: Codex")
        new_sha = self.git("rev-parse", "HEAD")
        initial = self.board()
        task = initial["tasks"][0]
        record = task["engineering_continuation"]
        request = task["acceptance_review_request"]
        for change in (
            *({"engineering_continuation": {**record, key: "stale"}} for key in (
                "by", "via", "ruling_digest", "request_id", "candidate_sha", "candidate_generation", "owner", "reviewer"
            )),
            *({"acceptance_review_request": {**request, key: "drift"}} for key in (
                "request_id", "candidate_sha", "resolved_by", "resolution", "reason", "evidence_ref", "resolved_run_id"
            )),
            {"engineering_continuation": {**record, "via": "resume-blocked"}},
            {"engineering_continuation": {**record, "reason": "Different instruction"}},
            {"engineering_continuation": None}, {"acceptance_review_request": None},
            {"candidate_review_handoff": None}, {"candidate_generation": "new"}, {"ci_sha": new_sha},
            {"full_check_status": "success"}, {"acceptance_review_history": []}, {"manual_hold": True},
            {"quick_check_status": None}, {"full_check_run_url": None}, {"reviewed_sha": ""},
            {"merge_sha": None}, {"required_acceptance": []}, {"acceptance_evidence": {"external": "other"}},
            {"evidence_refs": ["replacement"]}, {"review_file": "other.md"},
        ):
            with self.subTest(change=change):
                self.path.write_text(json.dumps({**initial, "tasks": [{**task, **change}]}))
                self.assertIsNone(self.decision())
                self.assert_unchanged("start", "No authority", actor="Codex")
                self.assert_unchanged("progress", "No authority", actor="Codex")
                self.assert_unchanged("handoff", "Codex2", "No authority", actor="Codex",
                                      CANDIDATE_SHA=new_sha, CANDIDATE_BRANCH="codex/tool")
        self.path.write_text(json.dumps(initial))
        self.git("commit", "--allow-empty", "-m", "Reviewer wrote code", "-m", "LLM-Agent: Codex2")
        self.assert_unchanged("handoff", "Codex2", "Conflicting author", actor="Codex",
                              CANDIDATE_SHA=self.git("rev-parse", "HEAD"), CANDIDATE_BRANCH="codex/tool")

    def test_blocker_and_resume_blocked_enforce_shared_continuation_validation(self):
        self.call("blocker", "waiting", "Codex2", actor="Codex")
        initial = self.board()
        state_file = Path(self.config["paths"]["state_file"])
        approvals_file = Path(self.config["paths"]["approval_queue"])
        old_gen = self.task()["candidate_generation"]

        # Unbound resume-blocked without snapshot/handoff env is rejected.
        self.assert_unchanged("resume-blocked", "in_progress", self.ruling_message(),
                              TASK_EXPECTED_OWNER="Codex", TASK_EXPECTED_REVIEWER="Codex2")
        self.assert_unchanged("resume-blocked", "in_progress", "Continue")
        self.assertIsNone(self.decision())

        # Unauthorized actor, worker env, wrong status, helper resume, and bad env bindings.
        self.assert_unchanged("resume-blocked", "in_progress", "Continue", actor="Codex", **self.continue_env())
        self.assert_unchanged(
            "resume-blocked", "in_progress", "Continue", ORCH_RUN_ID="worker-run", **self.continue_env(),
        )
        self.assert_unchanged("resume-blocked", "todo", "Continue", **self.continue_env())
        self.assert_unchanged(
            "resume-blocked", "in_progress", "Continue", TASK_RESUME_HELPER_ID="HELPER-1", **self.continue_env(),
        )
        for bad in (
            {"TASK_HANDOFF_FROM": ""},
            {"TASK_HANDOFF_FROM": "Claude"},
            {"TASK_HANDOFF_FROM": "Codex"},
            {"TASK_HANDOFF_TO": ""},
            {"TASK_HANDOFF_TO": "Codex2"},
            {"TASK_EXPECTED_OWNER": ""},
            {"TASK_EXPECTED_OWNER": "Codex2"},
            {"TASK_EXPECTED_REVIEWER": ""},
            {"TASK_EXPECTED_REVIEWER": "Codex"},
            {"ACCEPTANCE_REVIEW_SNAPSHOT_JSON": ""},
            {"ACCEPTANCE_REVIEW_SNAPSHOT_JSON": json.dumps({**self.declined_snapshot, "request_id": "other"})},
            {"TASK_REASSIGN_REOPEN": "1"},
        ):
            with self.subTest(bad=bad):
                self.assert_unchanged("resume-blocked", "in_progress", "Continue", **self.continue_env(**bad))
                self.assertIsNone(self.decision())

        # Active worker leases, dispatch_pauses, pending approvals, and malformed runtime JSON.
        for status in ("running", "retry_backoff", "suspended_approval"):
            with self.subTest(lease_status=status):
                state_file.write_text(json.dumps({"workers": {"live": {"task_id": "TOOL", "status": status}}}))
                self.assert_unchanged("resume-blocked", "in_progress", "Continue", **self.continue_env())
                self.assertIsNone(self.decision())
        state_file.write_text(json.dumps({"workers": {}, "dispatch_pauses": [{"task_id": "TOOL", "kind": "manual"}]}))
        self.assert_unchanged("resume-blocked", "in_progress", "Continue", **self.continue_env())
        state_file.write_text("{broken")
        self.assert_unchanged("resume-blocked", "in_progress", "Continue", **self.continue_env())
        state_file.write_text(json.dumps({"workers": {"w1": {"task_id": "TOOL", "status": "completed"}}}))
        approvals_file.write_text(json.dumps({"pending": [{"task_id": "TOOL", "status": "pending"}]}))
        self.assert_unchanged("resume-blocked", "in_progress", "Continue", **self.continue_env())
        approvals_file.write_text(json.dumps({"pending": [{"worker_run_id": "w1", "status": "pending"}]}))
        self.assert_unchanged("resume-blocked", "in_progress", "Continue", **self.continue_env())
        approvals_file.write_text("{broken")
        self.assert_unchanged("resume-blocked", "in_progress", "Continue", **self.continue_env())
        state_file.unlink()
        approvals_file.unlink()

        # Task holds, unrelated open blocker, malformed history, and wrong waiting_for.
        for board_change in (
            {"tasks": [{**initial["tasks"][0], "manual_hold": True}]},
            {"tasks": [{**initial["tasks"][0], "operator_pause": True}]},
            {"tasks": [{**initial["tasks"][0], "external_gate": True}]},
            {"tasks": [{**initial["tasks"][0], "waiting_for": "Claude"}]},
            {"tasks": [{**initial["tasks"][0], "acceptance_review_history": "bad"}]},
            {**initial, "blockers": [*initial["blockers"], {"task_id": "TOOL", "owner": "Codex", "waiting_for": "Claude", "status": "open"}]},
        ):
            with self.subTest(board_change=list(board_change.keys())):
                self.path.write_text(json.dumps({**initial, **board_change}))
                self.assert_unchanged("resume-blocked", "in_progress", "Continue", **self.continue_env())
        self.path.write_text(json.dumps(initial))

        # Source drift (changed CI_RUN_URL) invalidates the declined ruling and rejects old snapshot.
        self.call(
            "reconcile-candidate", actor="Supervisor",
            **{**self.ci, "CI_RUN_URL": "https://github.com/example/project/actions/runs/7/job/9"},
        )
        self.assert_unchanged("resume-blocked", "in_progress", "Continue", **self.continue_env())
        self.assertIsNone(self.decision())
        self.path.write_text(json.dumps(initial))

        # Only status and the reviewer wait change. Delivery stays frozen until handoff.
        self.call("resume-blocked", "in_progress", "Continue blocked fix", actor="Supervisor", **self.continue_env())
        task = self.task()
        self.assertEqual(task["status"], "in_progress")
        self.assertNotIn("waiting_for", task)
        self.assertEqual(self.delivery(task), {**self.delivery(initial["tasks"][0]), "status": "in_progress"})
        self.assertEqual(task["candidate_generation"], old_gen)
        self.assertEqual(self.board()["blockers"][0]["status"], "resolved")
        self.assertEqual(self.decision().target_agent, "Codex")
        recorded = self.board()["handoffs"][-1]
        self.assertEqual((recorded["from"], recorded["to"], recorded["message"]), ("Codex2", "Codex", "Continue blocked fix"))
        log_lines = [json.loads(line) for line in (self.root / "ai-activity-log.jsonl").read_text().splitlines()]
        resume_log = [entry for entry in log_lines if entry.get("type") == "blocked_task_resumed"][-1]
        self.assertEqual(resume_log["engineering_continuation"], task["engineering_continuation"])
        # Replay is rejected because the task is no longer blocked.
        self.assert_unchanged("resume-blocked", "in_progress", "Replay", **self.continue_env())

    def test_incomplete_worker_identity_cannot_claim_an_unfenced_owner_handoff(self):
        from control_plane.infra.runtime_repo import save_runtime_state

        self.call("reassign", "Codex", "Codex2", "Continue", actor="Supervisor", **self.continue_env())
        self.git("commit", "--allow-empty", "-m", "Repair", "-m", "LLM-Agent: Codex")
        sha = self.git("rev-parse", "HEAD")
        worker = {"task_id": "TOOL", "agent_id": "codex", "run_id": "old", "status": "running"}
        save_runtime_state(self.config, {"workers": {"old": worker}})
        original = self.path.read_bytes()
        env = {"ORCH_RUN_ID": "old", "ORCH_DISPATCH_ROLE": "owner", "ORCH_DISPATCH_AGENT": "Codex",
               "ORCH_DISPATCH_TASK_ID": "TOOL", "ORCH_DISPATCH_CANDIDATE_SHA": self.sha,
               "ORCH_DISPATCH_CANDIDATE_GENERATION": self.task()["candidate_generation"]}
        # Even a complete environment is stale when its lease predates the ruling.
        for missing in ("ORCH_DISPATCH_ROLE", "ORCH_RUN_ID", None):
            for command, args in (("start", ["Repair"]), ("progress", ["Tests"]),
                                  ("note", ["Stale instructions"]), ("blocker", ["Hold", "Codex2"]),
                                  ("system-block", ["Old worker stopped"]),
                                  ("handoff", ["Codex2", "Replace"])):
                with self.subTest(missing=missing, command=command):
                    self.path.write_bytes(original)
                    incomplete = {key: value for key, value in env.items() if key != missing}
                    self.assert_unchanged(command, *args, actor="Codex", CANDIDATE_SHA=sha,
                                          CANDIDATE_BRANCH="codex/tool", **incomplete)

        # An operator can still annotate or stop a continuation directly.
        before = self.delivery(self.task())
        self.call("note", "Check the new result", actor="Supervisor")
        self.assertEqual(self.delivery(self.task()), before)
        self.call("system-block", "Waiting for a decision", actor="Supervisor")
        self.assertEqual(self.delivery(self.task()), {**before, "status": "blocked"})

    def test_owner_worker_requires_matching_generation_on_progress_and_handoff(self):
        old_gen = self.task()["candidate_generation"]
        self.call("reassign", "Codex", "Codex2", "Continue tool fix", actor="Supervisor", **self.continue_env())
        self.assertEqual(self.task()["candidate_generation"], old_gen)

        base_worker = {
            "ORCH_RUN_ID": "old",
            "ORCH_DISPATCH_ROLE": "owner",
            "ORCH_DISPATCH_AGENT": "Codex",
            "ORCH_DISPATCH_TASK_ID": "TOOL",
        }
        for label, extra in (
            ("omitted", {}),
            ("empty", {"ORCH_DISPATCH_CANDIDATE_GENERATION": ""}),
            ("old", {"ORCH_DISPATCH_CANDIDATE_GENERATION": old_gen}),
        ):
            with self.subTest(generation_case=label):
                env = {**base_worker, **extra}
                self.assert_unchanged("progress", "unbound worker", actor="Codex", **env)
                self.assert_unchanged(
                    "handoff", "Codex2", "unbound handoff", actor="Codex",
                    CANDIDATE_SHA=self.sha, CANDIDATE_BRANCH="codex/tool", **env,
                )

        # The positive case uses the real dispatched environment in
        # test_message_bound_reassignment_dispatches_once.

    def test_invalidated_closed_and_merge_conflict_continuation_and_guards(self):
        initial = self.board()
        state_file = Path(self.config["paths"]["state_file"])
        approvals_file = Path(self.config["paths"]["approval_queue"])
        for ci_status in ("closed", "merge_conflict"):
            with self.subTest(ci_status=ci_status):
                self.path.write_text(json.dumps(initial))
                if state_file.exists():
                    state_file.unlink()
                if approvals_file.exists():
                    approvals_file.unlink()
                old_gen = self.task()["candidate_generation"]
                self.call("reconcile-candidate", actor="Supervisor",
                          **{**self.ci, "CANDIDATE_CI_STATUS": ci_status, "CI_RUN_URL": ""})
                task = self.task()
                self.assertEqual(task["acceptance_review_request"]["state"], "invalidated")
                self.assertEqual(task["acceptance_review_request"]["previous_state"], "declined")
                self.assertIs(task["acceptance_review_request"]["observed_handoff_current"], False)
                self.assertIsNone(task["candidate_review_handoff"])
                self.assertIsNone(self.decision())
                self.assertEqual(len(task["acceptance_review_history"]), 1)

                inv_snap = invalidated_failed_evidence_snapshot(task)
                self.assertIsNotNone(inv_snap)
                # The old identifiers still match, but the CI observation has changed.
                self.assert_unchanged("reassign", "Codex", "Codex2", self.ruling_message(),
                                      TASK_EXPECTED_OWNER="Codex", TASK_EXPECTED_REVIEWER="Codex2")
                # Reject old declined snapshot and bypasses
                self.assert_unchanged("reassign", "Codex", "Codex2", "Old snap", **self.continue_env())
                self.assert_unchanged("start", "Bypass start", actor="Codex")
                self.assert_unchanged("handoff", "Codex2", "Bypass handoff", actor="Codex",
                                      CANDIDATE_SHA=self.sha, CANDIDATE_BRANCH="codex/tool")
                self.assert_unchanged("reopen", "Bypass reopen", actor="Codex2")
                self.assert_unchanged(
                    "request-acceptance-review", "Re-request", "r", actor="Supervisor",
                    ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps({**self.snapshot, "ci_status": ci_status}),
                )
                self.assert_unchanged("reassign", "Codex", "Codex2", "Wrong from",
                                      **self.continue_env(TASK_HANDOFF_FROM="Codex",
                                                          ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(inv_snap)))
                # Runtime lease/pause/approval guards
                for lease_status in ("running", "retry_backoff", "suspended_approval"):
                    state_file.write_text(json.dumps({"workers": {"w": {"task_id": "TOOL", "status": lease_status}}}))
                    self.assert_unchanged("reassign", "Codex", "Codex2", "Leased",
                                          **self.continue_env(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(inv_snap)))
                state_file.write_text(json.dumps({"workers": {}, "dispatch_pauses": [{"task_id": "TOOL"}]}))
                self.assert_unchanged("reassign", "Codex", "Codex2", "Paused",
                                      **self.continue_env(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(inv_snap)))
                state_file.unlink()
                approvals_file.write_text(json.dumps({"pending": [{"task_id": "TOOL", "status": "pending"}]}))
                self.assert_unchanged("reassign", "Codex", "Codex2", "Pending approval",
                                      **self.continue_env(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(inv_snap)))
                approvals_file.unlink()

                # The observation must remain unmodified until the actual replacement handoff.
                self.call("reassign", "Codex", "Codex2", f"Continue after {ci_status}", actor="Supervisor",
                          **self.continue_env(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(inv_snap)))
                after = self.task()
                self.assertEqual(self.delivery(after), self.delivery(task))
                self.assertEqual(after["candidate_generation"], old_gen)
                self.assertEqual(self.decision().target_agent, "Codex")
                # Replay rejected
                self.assert_unchanged("reassign", "Codex", "Codex2", "Replay",
                                      **self.continue_env(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(inv_snap)))

        # New candidate sha2 completes fresh review
        self.git("commit", "--allow-empty", "-m", "Repair closed/conflict", "-m", "LLM-Agent: Codex")
        sha2 = self.git("rev-parse", "HEAD")
        self.call("handoff", "Codex2", "New candidate", CANDIDATE_SHA=sha2,
                  CANDIDATE_BRANCH="codex/tool", PR_URL=self.ci["PR_URL"])
        self.assert_unchanged("approve", "Old sha", actor="Codex2", REVIEWED_SHA=self.sha)
        self.call("approve", "Fresh sha2", actor="Codex2", REVIEWED_SHA=sha2)
        self.assertEqual(self.task()["status"], "integrating")
        h, = self.task()["acceptance_review_history"]
        self.assertEqual(h["request_id"], self.declined_request["request_id"])
        self.assertEqual(h["settled_from_state"], "invalidated")
        self.assertEqual(h["settled_observed_ci_status"], "merge_conflict")
        self.assertIs(h["settled_observed_handoff_current"], False)

    def test_invalidated_round_trip_failure_ci_rejects_stale_snapshots_and_re_request(self):
        old_gen = self.task()["candidate_generation"]
        url9 = "https://github.com/example/project/actions/runs/7/job/9"
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CI_RUN_URL": url9})
        inv_snap_9 = invalidated_failed_evidence_snapshot(self.task())
        self.assertEqual(inv_snap_9["observation_seq"], 1)
        self.assertEqual(inv_snap_9["observed_ci_run_url"], url9)

        # Bounce back to /job/8
        self.call("reconcile-candidate", actor="Supervisor", **self.ci)
        inv_snap_8 = invalidated_failed_evidence_snapshot(self.task())
        self.assertEqual(inv_snap_8["observation_seq"], 2)
        self.assertEqual(inv_snap_8["observed_ci_run_url"], self.ci["CI_RUN_URL"])
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

        # Replay of /job/8 keeps observation_seq=2
        self.call("reconcile-candidate", actor="Supervisor", **self.ci)
        self.assertEqual(invalidated_failed_evidence_snapshot(self.task()), inv_snap_8)
        self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

        # Old declined snapshot, stale /job/9 invalidated snapshot, and re-requesting declined /job/8 all rejected
        self.assert_unchanged("reassign", "Codex", "Codex2", "Old declined", **self.continue_env())
        self.assert_unchanged("reassign", "Codex", "Codex2", "Stale seq 1",
                              **self.continue_env(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(inv_snap_9)))
        self.assert_unchanged("request-acceptance-review", "Re-request declined /job/8", "r8", actor="Supervisor",
                              ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot))

        before = self.delivery(self.task())
        self.call("reassign", "Codex", "Codex2", "Continue after round-trip", actor="Supervisor",
                  **self.continue_env(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(inv_snap_8)))
        task = self.task()
        self.assertEqual(self.delivery(task), before)
        self.assertEqual(task["candidate_generation"], old_gen)
        self.assertEqual(task["acceptance_review_request"]["observation_seq"], 2)
        self.assertEqual(self.decision().target_agent, "Codex")

        # The original invalidation and the final observation are distinct.
        # A replacement handoff must keep both, even after CI returns to job 8.
        self.git("commit", "--allow-empty", "-m", "Repair", "-m", "LLM-Agent: Codex")
        self.call("handoff", "Codex2", "New candidate", CANDIDATE_SHA=self.git("rev-parse", "HEAD"),
                  CANDIDATE_BRANCH="codex/tool", PR_URL=self.ci["PR_URL"])
        archived, = self.task()["acceptance_review_history"]
        original, = before["acceptance_review_history"]
        self.assertEqual({key: archived[key] for key in original}, original)
        self.assertEqual(archived["observed_ci_run_url"], url9)
        for key, value in task["acceptance_review_request"].items():
            if key.startswith(("invalidated_", "observed_")) or key == "observation_seq":
                with self.subTest(field=key):
                    self.assertEqual(archived.get("settled_" + key), value)

    def test_changed_head_still_requires_original_ruling_and_independent_reviewer(self):
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_HEAD_SHA": self.product})
        board = self.board()
        task = board["tasks"][0]
        self.assertNotIn("candidate_sha", task)
        snapshot = invalidated_failed_evidence_snapshot(task)
        self.assertIsNotNone(snapshot)
        archived, = task["acceptance_review_history"]
        move = {"seat": "owner", "candidate_sha": self.sha, "previous": "codex 2"}
        for change in (
            {"seat_fallbacks": [move]},
            {"acceptance_review_history": [{**archived, "observation_seq": True}]},
            {"acceptance_review_history": [{**archived, "observation_seq": 1.0}]},
            {"acceptance_review_history": [{**archived, "settled_at": archived["resolved_at"]}, archived]},
            *({"acceptance_review_history": [{**archived, key: "drift"}]} for key in (
                "product_sha", "ci_sha", "ci_run_url", "requested_by", "requested_at",
                "resolved_run_id", "observation_seq",
            )),
        ):
            with self.subTest(change=change):
                self.path.write_text(json.dumps({**board, "tasks": [{**task, **change}]}))
                self.assert_unchanged("reassign", "Codex", "Codex2", "Continue",
                                      **self.continue_env(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snapshot)))

    def test_invalidated_handoff_still_checks_the_original_git_authors(self):
        initial = self.board()
        for observation in ({"CANDIDATE_HEAD_SHA": self.product}, {"CANDIDATE_CI_STATUS": "closed"}):
            with self.subTest(observation=observation):
                self.path.write_text(json.dumps(initial))
                self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, **observation})
                task = self.task()
                self.assertIsNone(task.get("candidate_review_handoff"))
                snapshot = invalidated_failed_evidence_snapshot(task)
                self.assertIsNotNone(snapshot)
                env = self.continue_env(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snapshot))
                with mock.patch.dict(self.config["agents"]["codex2"], provider="codex"):
                    self.assert_unchanged("reassign", "Codex", "Codex2", "Shared account", **env)
                self.call("reassign", "Codex", "Codex2", "Independent", actor="Supervisor", **env)
                self.assertEqual(self.delivery(self.task()), self.delivery(task))

    def test_continuation_snapshot_requires_unambiguous_json_and_exact_types(self):
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "closed"})
        task = self.task()
        snapshot = invalidated_failed_evidence_snapshot(task)
        self.assertEqual(snapshot["observation_seq"], 1)
        self.assertIs(snapshot["observed_handoff_current"], False)
        initial = self.path.read_bytes()
        for supplied in (
            '{"request_id":"stale",' + json.dumps(snapshot)[1:],
            json.dumps({**snapshot, "observation_seq": True}),
            json.dumps({**snapshot, "observation_seq": 1.0}),
            json.dumps({**snapshot, "observed_handoff_current": 0}),
        ):
            with self.subTest(supplied=supplied):
                self.path.write_bytes(initial)
                self.assert_unchanged("reassign", "Codex", "Codex2", "Continue",
                                      **self.continue_env(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=supplied))
        self.path.write_bytes(initial)
        self.call("reassign", "Codex", "Codex2", "Continue", actor="Supervisor",
                  **self.continue_env(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snapshot, sort_keys=True)))
        self.assertEqual(self.delivery(self.task()), self.delivery(task))

    def test_invalidated_candidate_head_changed_for_in_progress_and_blocked(self):
        # in_progress case
        old_gen = self.task()["candidate_generation"]
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_HEAD_SHA": self.product})
        task = self.task()
        self.assertEqual(task["acceptance_review_request"]["state"], "invalidated")
        self.assertEqual(task["acceptance_review_request"]["invalidated_reason"], "candidate_head_changed")
        self.assertIsNone(self.decision())
        self.assert_unchanged("reassign", "Codex", "Codex2", "Unbound", actor="Supervisor")
        self.assert_unchanged("reassign", "Codex", "Codex2", "Old snap", **self.continue_env())
        inv_snap = failed_evidence_continuation_snapshot(task)
        self.assertIsNotNone(inv_snap)
        self.call("reassign", "Codex", "Codex2", "Continue after head change", actor="Supervisor",
                  **self.continue_env(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(inv_snap)))
        after = self.task()
        self.assertEqual(after["acceptance_review_request"], task["acceptance_review_request"])
        self.assertEqual(after["acceptance_review_history"], task["acceptance_review_history"])
        self.assertEqual(after["candidate_generation"], old_gen)
        self.assertEqual(len(after["acceptance_review_history"]), 1)
        self.assertEqual(after["acceptance_review_request"]["observed_head_sha"], self.product)
        self.assertEqual(self.decision().target_agent, "Codex")
        self.assert_unchanged("reassign", "Codex", "Codex2", "Replay",
                              **self.continue_env(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(inv_snap)))

    def test_invalidated_candidate_head_changed_while_blocked_resume(self):
        self.call("blocker", "waiting", "Codex2", actor="Codex")
        old_gen = self.task()["candidate_generation"]
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_HEAD_SHA": self.product})
        task = self.task()
        self.assertEqual(task["status"], "blocked")
        self.assertEqual(task["acceptance_review_request"]["state"], "invalidated")
        self.assertIsNone(self.decision())
        self.assert_unchanged("resume-blocked", "in_progress", "Unbound")
        self.assert_unchanged("resume-blocked", "in_progress", "Old snap", **self.continue_env())
        inv_snap = invalidated_failed_evidence_snapshot(task, allowed_statuses=("blocked",))
        self.assertIsNotNone(inv_snap)
        self.call("resume-blocked", "in_progress", "Resume after head change", actor="Supervisor",
                  **self.continue_env(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(inv_snap)))
        after = self.task()
        self.assertEqual(after["status"], "in_progress")
        self.assertEqual(after["acceptance_review_request"], task["acceptance_review_request"])
        self.assertEqual(after["acceptance_review_history"], task["acceptance_review_history"])
        self.assertEqual(after["candidate_generation"], old_gen)
        self.assertEqual(len(after["acceptance_review_history"]), 1)
        self.assertEqual(self.board()["blockers"][0]["status"], "resolved")
        self.assertEqual(self.decision().target_agent, "Codex")
        self.assert_unchanged("resume-blocked", "in_progress", "Replay",
                              **self.continue_env(ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(inv_snap)))


class PendingFailedEvidenceDriftCommandTests(FailedEvidenceBoard, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.request(actor="Supervisor")

    def test_pending_in_progress_ci_drift_preserves_invalidated_route_for_continue_or_rerequest(self):
        initial = self.board()
        url9 = "https://github.com/example/project/actions/runs/7/job/9"
        old_gen = self.task()["candidate_generation"]
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CI_RUN_URL": url9})
        task = self.task()
        self.assertEqual(task["acceptance_review_request"]["state"], "invalidated")
        self.assertEqual(task["acceptance_review_request"]["previous_state"], "pending")
        self.assertIsNone(self.decision())
        self.assertEqual(len(task["acceptance_review_history"]), 1)

        inv_snap = invalidated_failed_evidence_snapshot(task)
        self.assertIsNotNone(inv_snap)
        env = {
            "TASK_EXPECTED_OWNER": "Codex",
            "TASK_EXPECTED_REVIEWER": "Codex2",
            "TASK_HANDOFF_FROM": "Codex2",
            "TASK_HANDOFF_TO": "Codex",
            "ACCEPTANCE_REVIEW_SNAPSHOT_JSON": json.dumps(inv_snap),
        }
        # Wrong TASK_HANDOFF_FROM rejected
        for wrong_from in ("Supervisor", "Codex"):
            self.call("reassign", "Codex", "Codex2", "Wrong from", actor="Supervisor",
                      reject=True, **{**env, "TASK_HANDOFF_FROM": wrong_from})
        # The pending decision was already archived on invalidation.
        self.call("reassign", "Codex", "Codex2", "Continue after pending drift", actor="Supervisor", **env)
        after = self.task()
        self.assertEqual(after["acceptance_review_request"], task["acceptance_review_request"])
        self.assertEqual(after["acceptance_review_history"], task["acceptance_review_history"])
        self.assertEqual(after["candidate_generation"], old_gen)
        self.assertEqual(len(after["acceptance_review_history"]), 1)
        self.assertEqual(after["acceptance_review_history"][0]["state"], "pending")
        self.assertEqual(after["acceptance_review_request"]["state"], "invalidated")
        self.assertEqual(self.decision().target_agent, "Codex")

        # Separate path: fresh request-acceptance-review replaces invalidated pending route
        self.path.write_text(json.dumps(initial))
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CI_RUN_URL": url9})
        snap9 = {**self.snapshot, "ci_run_url": url9}
        self.call("request-acceptance-review", "Review /job/9", "r9", actor="Supervisor",
                  ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snap9))
        self.assertEqual(self.task()["acceptance_review_request"]["state"], "pending")
        self.assertEqual(self.task()["acceptance_review_request"]["ci_run_url"], url9)
        self.assertEqual(self.decision().target_agent, "Codex2")

    def test_pending_review_restoration_then_failure_or_head_change_blocks_author_dispatch(self):
        initial = self.board()
        for label, second_env, expected_reason in (
            ("failure", {**self.ci, "CANDIDATE_CI_STATUS": "failure"}, "ci_observation_changed"),
            ("head_change", {**self.ci, "CANDIDATE_HEAD_SHA": self.product}, "candidate_head_changed"),
        ):
            with self.subTest(case=label):
                self.path.write_text(json.dumps(initial))
                old_gen = self.task()["candidate_generation"]
                self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "running"})
                self.assertEqual(self.task()["status"], "review")
                self.assertNotIn("acceptance_review_request", self.task())
                self.assertEqual(len(self.task()["acceptance_review_history"]), 1)

                self.call("reconcile-candidate", actor="Supervisor", **second_env)
                task = self.task()
                self.assertEqual(task["status"], "in_progress")
                self.assertEqual(task["acceptance_review_request"]["state"], "invalidated")
                self.assertEqual(task["acceptance_review_request"]["previous_state"], "pending")
                self.assertEqual(task["acceptance_review_request"]["invalidated_reason"], expected_reason)
                self.assertEqual(task["acceptance_review_request"]["observation_seq"], 2)
                self.assertEqual(len(task["acceptance_review_history"]), 1)
                self.assertIsNone(self.decision())

                inv_snap = invalidated_failed_evidence_snapshot(task)
                self.assertIsNotNone(inv_snap)
                self.call(
                    "reassign", "Codex", "Codex2", f"Continue after pending restore -> {label}", actor="Supervisor",
                    TASK_EXPECTED_OWNER="Codex", TASK_EXPECTED_REVIEWER="Codex2",
                    TASK_HANDOFF_FROM="Codex2", TASK_HANDOFF_TO="Codex",
                    ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(inv_snap),
                )
                self.assertEqual(self.task()["candidate_generation"], old_gen)
                self.assertEqual(self.task()["acceptance_review_request"], task["acceptance_review_request"])
                self.assertEqual(len(self.task()["acceptance_review_history"]), 1)
                self.assertEqual(self.decision().target_agent, "Codex")

    def test_request_acceptance_review_rejects_declined_history_even_when_request_is_absent(self):
        self.call(
            "decline-acceptance-review",
            self.task()["acceptance_review_request"]["request_id"],
            "Declined findings",
            actor="Codex2",
            ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot),
            ORCH_RUN_ID="ev-1",
            ORCH_DISPATCH_ROLE="reviewer",
            ORCH_DISPATCH_AGENT="Codex2",
            ORCH_DISPATCH_TASK_ID="TOOL",
            ORCH_DISPATCH_CANDIDATE_SHA=self.sha,
            ORCH_DISPATCH_CANDIDATE_GENERATION=(
                "failed_evidence:" + json.dumps([self.task()["candidate_generation"],
                                                  self.task()["acceptance_review_request"]["request_id"]])
            ),
        )
        board = self.board()
        declined = board["tasks"][0].pop("acceptance_review_request")
        board["tasks"][0]["acceptance_review_history"] = [declined]
        self.path.write_text(json.dumps(board))
        self.request(actor="Supervisor", reject=True)

    def test_reassign_rejects_reviewer_rotation_during_restored_review_with_unsettled_history(self):
        self.call(
            "decline-acceptance-review",
            self.task()["acceptance_review_request"]["request_id"],
            "Declined findings",
            actor="Codex2",
            ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot),
            ORCH_RUN_ID="ev-1",
            ORCH_DISPATCH_ROLE="reviewer",
            ORCH_DISPATCH_AGENT="Codex2",
            ORCH_DISPATCH_TASK_ID="TOOL",
            ORCH_DISPATCH_CANDIDATE_SHA=self.sha,
            ORCH_DISPATCH_CANDIDATE_GENERATION=(
                "failed_evidence:" + json.dumps([self.task()["candidate_generation"],
                                                  self.task()["acceptance_review_request"]["request_id"]])
            ),
        )
        self.call("reconcile-candidate", actor="Supervisor",
                  **{**self.ci, "CANDIDATE_CI_STATUS": "success", "CANDIDATE_FULL_CHECK_STATUS": "success"})
        self.assertEqual(self.task()["status"], "review")
        self.assertNotIn("acceptance_review_request", self.task())
        self.call("reassign", "Codex", "Claude", "Rotate reviewer", actor="Supervisor", reject=True)

    def _restore_review_from_history(self, *, previous_state: str = "declined") -> str:
        if previous_state == "declined":
            self.call(
                "decline-acceptance-review",
                self.task()["acceptance_review_request"]["request_id"],
                "Declined findings",
                actor="Codex2",
                ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(self.snapshot),
                ORCH_RUN_ID="ev-1",
                ORCH_DISPATCH_ROLE="reviewer",
                ORCH_DISPATCH_AGENT="Codex2",
                ORCH_DISPATCH_TASK_ID="TOOL",
                ORCH_DISPATCH_CANDIDATE_SHA=self.sha,
                ORCH_DISPATCH_CANDIDATE_GENERATION=(
                    "failed_evidence:" + json.dumps([
                        self.task()["candidate_generation"],
                        self.task()["acceptance_review_request"]["request_id"],
                    ])
                ),
            )
        self.call("reconcile-candidate", actor="Supervisor", **{**self.ci, "CANDIDATE_CI_STATUS": "running"})
        self.assertEqual(self.task()["status"], "review")
        self.assertNotIn("acceptance_review_request", self.task())
        return self.task()["candidate_generation"]

    def test_restored_review_system_block_provenance_and_resume_blocked_continuation(self):
        initial = self.board()
        for previous_state, actor, producer, expected_source in (
            ("declined", "Supervisor", "worker_result_recovery", "worker_result_recovery"),
            ("pending", "Supervisor", "worker_result_recovery", "worker_result_recovery"),
            ("declined", "Codex2", "", "reviewer_worker"),
        ):
            with self.subTest(previous_state=previous_state, expected_source=expected_source):
                self.path.write_text(json.dumps(initial))
                old_gen = self._restore_review_from_history(previous_state=previous_state)
                block_env = {
                    "ORCH_RUN_ID": "r-block",
                    "ORCH_DISPATCH_ROLE": "reviewer",
                    "ORCH_DISPATCH_AGENT": "Codex2",
                    "ORCH_DISPATCH_TASK_ID": "TOOL",
                    "ORCH_DISPATCH_CANDIDATE_SHA": self.sha,
                    "ORCH_DISPATCH_CANDIDATE_GENERATION": old_gen,
                }
                if producer:
                    block_env["AI_STATUS_PRODUCER"] = producer
                self.call("system-block", "Needs policy decision", actor=actor, **block_env)
                task = self.task()
                self.assertEqual(task["status"], "blocked")
                self.assertEqual(task["waiting_for"], "Codex2")
                self.assertEqual(self.board().get("blockers") or [], [])
                req = task["acceptance_review_request"]
                self.assertEqual(req["state"], "invalidated")
                self.assertEqual(req["observation_seq"], 2)
                self.assertEqual(req["system_block_source"], expected_source)
                self.assertEqual(req["system_block_run_id"], "r-block")
                self.assertEqual(task["worker_outcomes"]["r-block"]["command"], "system-block")
                self.assertIsNone(self.decision())

                inv_snap = failed_evidence_continuation_snapshot(task, allowed_statuses=("blocked",))
                self.assertIsNotNone(inv_snap)
                self.assertEqual(inv_snap["system_block_source"], expected_source)
                self.assertEqual(inv_snap["system_block_run_id"], "r-block")

                cont_env = {
                    "TASK_EXPECTED_OWNER": "Codex",
                    "TASK_EXPECTED_REVIEWER": "Codex2",
                    "TASK_HANDOFF_FROM": "Codex2",
                    "TASK_HANDOFF_TO": "Codex",
                    "ACCEPTANCE_REVIEW_SNAPSHOT_JSON": json.dumps(inv_snap),
                }
                self.call("resume-blocked", "in_progress", "Unbound", actor="Supervisor", reject=True)
                self.call("resume-blocked", "in_progress", "Resume repair", actor="Supervisor", **cont_env)
                after = self.task()
                self.assertEqual(after["status"], "in_progress")
                self.assertNotIn("waiting_for", after)
                self.assertEqual(after["acceptance_review_request"], req)
                self.assertEqual(after["candidate_generation"], old_gen)
                self.assertEqual(after["acceptance_review_history"], task["acceptance_review_history"])
                self.assertEqual(self.decision().target_agent, "Codex")
                self.call("resume-blocked", "in_progress", "Replay", actor="Supervisor", reject=True, **cont_env)

    def test_restored_review_system_block_ci_drift_and_head_change_preserve_provenance(self):
        initial = self.board()
        for label, drift_env, expected_reason in (
            ("failure", {**self.ci, "CANDIDATE_CI_STATUS": "failure"}, "ci_observation_changed"),
            ("closed", {**self.ci, "CANDIDATE_CI_STATUS": "closed", "CI_RUN_URL": ""}, "ci_observation_changed"),
            ("head_change", {**self.ci, "CANDIDATE_HEAD_SHA": self.product}, "candidate_head_changed"),
        ):
            with self.subTest(drift=label):
                self.path.write_text(json.dumps(initial))
                old_gen = self._restore_review_from_history(previous_state="declined")
                self.call(
                    "system-block", "Needs policy decision", actor="Supervisor",
                    AI_STATUS_PRODUCER="worker_result_recovery",
                    ORCH_RUN_ID="r-block",
                    ORCH_DISPATCH_ROLE="reviewer",
                    ORCH_DISPATCH_AGENT="Codex2",
                    ORCH_DISPATCH_TASK_ID="TOOL",
                    ORCH_DISPATCH_CANDIDATE_SHA=self.sha,
                    ORCH_DISPATCH_CANDIDATE_GENERATION=old_gen,
                )
                snap_seq2 = failed_evidence_continuation_snapshot(self.task(), allowed_statuses=("blocked",))
                self.assertEqual(snap_seq2["observation_seq"], 2)

                self.call("reconcile-candidate", actor="Supervisor", **drift_env)
                task = self.task()
                self.assertEqual(task["status"], "blocked")
                self.assertEqual(task["waiting_for"], "Codex2")
                self.assertEqual(task["acceptance_review_request"]["invalidated_reason"], expected_reason)
                self.assertEqual(task["acceptance_review_request"]["observation_seq"], 3)
                self.assertEqual(task["acceptance_review_request"]["system_block_run_id"], "r-block")

                snap_seq3 = failed_evidence_continuation_snapshot(task, allowed_statuses=("blocked",))
                self.assertIsNotNone(snap_seq3)
                self.assertEqual(snap_seq3["observation_seq"], 3)
                base_env = {
                    "TASK_EXPECTED_OWNER": "Codex",
                    "TASK_EXPECTED_REVIEWER": "Codex2",
                    "TASK_HANDOFF_FROM": "Codex2",
                    "TASK_HANDOFF_TO": "Codex",
                }
                self.call("resume-blocked", "in_progress", "Stale seq 2", actor="Supervisor",
                          reject=True, **base_env, ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snap_seq2))
                self.call("resume-blocked", "in_progress", "Fresh seq 3", actor="Supervisor",
                          **base_env, ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(snap_seq3))
                self.assertEqual(self.task()["status"], "in_progress")
                self.assertEqual(self.task()["acceptance_review_request"]["observation_seq"], 3)
                self.assertEqual(self.task()["acceptance_review_request"]["system_block_run_id"], "r-block")

    def test_restored_review_system_block_rejects_spoofed_actor_forged_wait_and_preserves_holds(self):
        initial = self.board()
        old_gen = self._restore_review_from_history(previous_state="declined")
        restored_board = self.board()
        block_env = {
            "ORCH_RUN_ID": "r-block",
            "ORCH_DISPATCH_ROLE": "reviewer",
            "ORCH_DISPATCH_AGENT": "Codex2",
            "ORCH_DISPATCH_TASK_ID": "TOOL",
            "ORCH_DISPATCH_CANDIDATE_SHA": self.sha,
            "ORCH_DISPATCH_CANDIDATE_GENERATION": old_gen,
        }

        # Spoofed actors with ORCH_RUN_ID rejected by _guard_worker_command
        self.call("system-block", "Spoofed owner", actor="Codex", reject=True, **block_env)
        self.call("system-block", "Spoofed supervisor", actor="Supervisor", reject=True, **block_env)

        # Non-worker Supervisor system-block leaves waiting_for=None and cannot resume
        self.call("system-block", "Manual system block", actor="Supervisor")
        self.assertIsNone(self.task().get("waiting_for"))
        self.assertIsNone(failed_evidence_continuation_snapshot(self.task(), allowed_statuses=("blocked",)))
        self.assertIsNone(self.decision())

        # Forged waiting_for=reviewer with 0 open blockers and no system_block_run_id is still rejected
        forged = self.board()
        forged["tasks"][0]["waiting_for"] = "Codex2"
        self.path.write_text(json.dumps(forged))
        forged_snap = failed_evidence_continuation_snapshot(self.task(), allowed_statuses=("blocked",))
        self.assertIsNotNone(forged_snap)
        self.call(
            "resume-blocked", "in_progress", "Forged wait", actor="Supervisor", reject=True,
            TASK_EXPECTED_OWNER="Codex", TASK_EXPECTED_REVIEWER="Codex2",
            TASK_HANDOFF_FROM="Codex2", TASK_HANDOFF_TO="Codex",
            ACCEPTANCE_REVIEW_SNAPSHOT_JSON=json.dumps(forged_snap),
        )

        # Pre-existing waiting_for, manual_hold, and unrelated open blocker are never overwritten
        for label, mutate in (
            ("waiting_for", lambda b: b["tasks"][0].__setitem__("waiting_for", "Claude")),
            ("manual_hold", lambda b: b["tasks"][0].__setitem__("manual_hold", True)),
            ("unrelated_blocker", lambda b: b.__setitem__("blockers", [
                {"task_id": "TOOL", "owner": "Codex", "waiting_for": "Claude", "status": "open"}
            ])),
        ):
            with self.subTest(preserve=label):
                board = json.loads(json.dumps(restored_board))
                mutate(board)
                self.path.write_text(json.dumps(board))
                if label in ("waiting_for", "manual_hold"):
                    # _guard_worker_command rejects worker system-block when waiting_for/manual_hold is set
                    self.call("system-block", f"Attempt over {label}", actor="Supervisor",
                              AI_STATUS_PRODUCER="worker_result_recovery", reject=True, **block_env)
                    self.assertEqual(self.board(), board)
                else:
                    self.call("system-block", f"Attempt over {label}", actor="Supervisor",
                              AI_STATUS_PRODUCER="worker_result_recovery", **block_env)
                    task = self.task()
                    self.assertEqual(task["status"], "blocked")
                    self.assertNotIn("system_block_run_id", task["acceptance_review_request"])
                    self.assertIsNone(task.get("waiting_for"))
                    self.assertIsNone(failed_evidence_continuation_snapshot(task, allowed_statuses=("blocked",)))

        # worker_outcomes pruning preserves system_block_run_id past 32 entries
        self.path.write_text(json.dumps(initial))
        old_gen = self._restore_review_from_history(previous_state="declined")
        board = self.board()
        board["tasks"][0]["worker_outcomes"] = {
            f"old-{i}": {"outcome": "progress", "command": "progress"} for i in range(32)
        }
        self.path.write_text(json.dumps(board))
        self.call("system-block", "Keep receipt", actor="Supervisor",
                  AI_STATUS_PRODUCER="worker_result_recovery",
                  ORCH_RUN_ID="r-keep",
                  ORCH_DISPATCH_ROLE="reviewer",
                  ORCH_DISPATCH_AGENT="Codex2",
                  ORCH_DISPATCH_TASK_ID="TOOL",
                  ORCH_DISPATCH_CANDIDATE_SHA=self.sha,
                  ORCH_DISPATCH_CANDIDATE_GENERATION=old_gen)
        # Adding another outcome via command pruning still retains r-keep
        from control_plane.usecases.task_board_commands import TaskBoardCommandExecutor
        state = self.board()
        state["tasks"][0]["worker_outcomes"]["extra-1"] = {"outcome": "progress", "command": "progress"}
        with mock.patch.dict("os.environ", {"ORCH_RUN_ID": "extra-2", "ORCH_DISPATCH_AGENT": "Codex2",
                                            "ORCH_DISPATCH_ROLE": "reviewer"}):
            TaskBoardCommandExecutor._record_worker_outcome(state, "note", ["TOOL", "touch"])
            TaskBoardCommandExecutor._record_worker_outcome(state, "progress", ["TOOL", "touch"])
        self.assertIn("r-keep", state["tasks"][0]["worker_outcomes"])
        self.assertEqual(len(state["tasks"][0]["worker_outcomes"]), 32)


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

        # 2. Forging seat_fallbacks or acceptance_review_history via TASK_METADATA_JSON with unchanged seats.
        forged_chain = [
            {
                "at": "2026-12-24T04:00:00Z", "by": "Supervisor", "seat": "reviewer",
                "previous": "Codex", "current": "Codex2", "cause": "quota", "candidate_sha": self.sha,
            }
        ]
        for protected_payload in ({"seat_fallbacks": forged_chain}, {"acceptance_review_history": [{"request_id": "forged"}]}):
            result = run_task_board_command(
                self.config, "assign", ["TASK-MERGED", "Claude2", "Codex"],
                environ={"AI_NAME": "Codex2", "TASK_METADATA_JSON": json.dumps(protected_payload)},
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
