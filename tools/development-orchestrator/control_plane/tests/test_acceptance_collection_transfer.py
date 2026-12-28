"""Owner transfer of an acceptance collection, through the installed board command."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest import mock

from control_plane.domain.dispatch_policy import ReadyDispatchPolicy, resolve_dispatch_target
from control_plane.domain.worker_lifecycle import ACTIVE_WORKER_STATUSES
from control_plane.usecases.task_board_commands import (
    TASK_BOARD_SCRIPT,
    TaskBoardCommandExecutor,
    _load_task_board_module,
    _temporary_environ,
    run_task_board_command,
)
from orchestrator_test_support import DispatchEnvironmentIsolation

TASK = "CI-COLLECT-1"
OLD, NEW, REVIEWER = "Antigravity2", "Claude2", "Codex"
BRANCH = "antigravity2/ci-collect-1"
MESSAGE = "Continue collecting the remaining evidence"


class AcceptanceCollectionBoard(DispatchEnvironmentIsolation, unittest.TestCase):
    """Real Git history, worktrees, transaction, persistence and activity log.

    Only the board root is isolated. No guard, handler or policy is mocked.
    """

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "board"
        self.root.mkdir()
        for key in [name for name in os.environ if name.startswith(("TASK_", "AI_STATUS_", "ORCH_"))]:
            del os.environ[key]
        self.git("init", "-q", "-b", "dev")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        (self.root / ".gitignore").write_text("/ai-*\n/.ai-*\n/current-work.md\n/docs-site/\n")
        self.commit("base")
        remote = self.root.parent / "origin.git"
        self.git("init", "-q", "--bare", str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.worktree = self.root.parent / "auto" / "antigravity2-ci-collect-1"
        self.git("worktree", "add", "-q", "-b", BRANCH, str(self.worktree))
        self.candidate = self.commit("candidate", self.worktree)
        self.git("push", "-q", "origin", BRANCH)
        # A squash merge: the candidate is not an ancestor of the trunk.
        self.git("merge", "-q", "--squash", BRANCH)
        self.git("commit", "-q", "-m", "merged")
        self.merge = self.git("rev-parse", "HEAD")
        self.git("push", "-q", "origin", "dev")

        self.path = self.root / "ai-status.json"
        self.log = self.root / "ai-activity-log.jsonl"
        # Not under .orchestrator: that directory makes an in-process sync write
        # task briefs, and `common` may have resolved the canonical root already.
        self.runtime = self.root.parent / "state.json"
        self.approvals = self.root.parent / "approval-queue.json"
        self.config = {"paths": {"status_file": str(self.path), "state_file": str(self.runtime),
                                 "approval_queue": str(self.approvals)}}
        self.runtime.write_text(json.dumps({"workers": {}, "dispatch_pauses": []}))
        self.approvals.write_text(json.dumps({"pending": []}))
        handoff = {"owner": OLD, "reviewer": REVIEWER, "candidate_sha": self.candidate,
                   "candidate_branch": BRANCH, "candidate_generation": "generation-1"}
        self.write({
            **handoff, "id": TASK, "title": "Collect", "phase": "test", "status": "acceptance",
            "task_class": "implementation", "mutates_canonical": True, "candidate_lifecycle_version": 1,
            "candidate_review_handoff": handoff, "reviewed_sha": self.candidate, "ci_sha": self.candidate,
            "ci_status": "success", "merge_sha": self.merge, "depends_on": [], "artifacts": [],
            "acceptance": ["Three real cards"], "required_acceptance": ["operational_acceptance_sha", "cards"],
            "acceptance_evidence": {"cards": "docs/cards.md"}, "last_update": "2026-12-28T13:10:08Z",
            "next": "Collect the three cards, then record the acceptance",
            "worker_outcomes": {"codex-1": {
                "outcome": "advanced", "command": "approve", "agent": REVIEWER, "role": "reviewer",
                "candidate_sha": self.candidate, "candidate_generation": "generation-1"}},
        })

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.root, check=True, capture_output=True, text=True,
                              env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull}).stdout.strip()

    def commit(self, name, cwd=None):
        ((cwd or self.root) / f"{name}.txt").write_text(name)
        self.git("add", "-A", cwd=cwd)
        self.git("commit", "-q", "-m", name, cwd=cwd)
        return self.git("rev-parse", "HEAD", cwd=cwd)

    def write(self, task, *others, **state):
        self.path.write_text(json.dumps({"sprint": "test", "objective": "transfer", "tasks": [task, *others],
                                         "blockers": [], "handoffs": [], **state}))
        # Normalize through the same command before comparing bytes.
        result = self.command("sync", [])
        self.assertTrue(result.ok, result.error)

    def edit(self, **changes):
        task = {**self.task(), **changes}
        self.write({key: value for key, value in task.items() if value is not None})

    def state(self):
        return json.loads(self.path.read_text())

    def task(self):
        return self.state()["tasks"][0]

    @property
    def api(self):
        return _load_task_board_module(self.root, TASK_BOARD_SCRIPT)

    def command(self, command, args, actor="Supervisor", **env):
        return run_task_board_command(self.config, command, args, environ={"AI_NAME": actor, **env})

    def binding(self):
        task = self.task()
        return {"TASK_EXPECTED_OWNER": task["owner"], "TASK_EXPECTED_REVIEWER": task["reviewer"],
                "TASK_CLAIM_SNAPSHOT": self.api.claim_snapshot(task)}

    def transfer(self, owner=NEW, reviewer=REVIEWER, message=MESSAGE, actor="Supervisor", **env):
        return self.command("reassign", [TASK, owner, reviewer, message], actor, **{**self.binding(), **env})

    def log_bytes(self):
        return self.log.read_bytes() if self.log.exists() else b""

    def assert_refused(self, action, error):
        board, log = self.path.read_bytes(), self.log_bytes()
        result = action()
        self.assertFalse(result.ok)
        self.assertIn(error, result.error)
        self.assertEqual(self.path.read_bytes(), board)
        self.assertEqual(self.log_bytes(), log)

    def assert_transferred(self, before):
        after = self.task()
        self.assertEqual(after["owner"], NEW)
        self.assertEqual(after["previous_owners"], [*before.get("previous_owners", []), OLD])
        for task in (before, after):
            for key in ("owner", "previous_owners", "last_update"):
                task.pop(key, None)
        self.assertEqual(after, before)


class TransferTests(AcceptanceCollectionBoard):
    def test_changes_only_the_owner_and_hands_over_once(self):
        before = self.task()
        result = self.transfer()
        self.assertTrue(result.ok, result.error)
        self.assert_transferred(before)

        handoffs = [(row["from"], row["to"], row["message"]) for row in self.state()["handoffs"]]
        self.assertEqual(handoffs, [(OLD, NEW, MESSAGE)])
        entries = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([entry["type"] for entry in entries], ["reassign"])
        self.assertEqual((entries[0]["previous_owner"], entries[0]["owner"], entries[0]["message"]), (OLD, NEW, MESSAGE))
        self.assertEqual((entries[0]["candidate_sha"], entries[0]["candidate_generation"],
                          entries[0]["candidate_branch"], entries[0]["merge_sha"]),
                         (self.candidate, "generation-1", BRANCH, self.merge))

    def test_only_the_new_owner_can_continue_and_the_obligation_stays(self):
        self.assertTrue(self.transfer().ok)
        task = self.task()
        decision = resolve_dispatch_target(task, {TASK: task}, ReadyDispatchPolicy())
        self.assertEqual((decision.target_agent, decision.reason.value), (NEW, "acceptance_ready_dispatch"))
        self.assertEqual(task["required_acceptance"], ["operational_acceptance_sha", "cards"])

        def as_worker(agent, command, args, **env):
            return self.command(command, args, agent, ORCH_RUN_ID=f"run-{agent}", ORCH_DISPATCH_ROLE="owner",
                                ORCH_DISPATCH_TASK_ID=TASK, ORCH_DISPATCH_AGENT=agent,
                                ORCH_DISPATCH_CANDIDATE_GENERATION="generation-1", **env)

        evidence = {"ACCEPTANCE_EVIDENCE_JSON": json.dumps({"operational_acceptance_sha": self.merge})}
        self.assert_refused(lambda: as_worker(OLD, "progress", [TASK, "stale"]), "Worker assignment changed")
        self.assert_refused(lambda: as_worker(OLD, "record-acceptance", [TASK, "stale"], **evidence),
                            "Worker assignment changed")
        self.assertTrue(as_worker(NEW, "record-acceptance", [TASK, "collected"], **evidence).ok)
        self.assertEqual(self.task()["status"], "done")

    def test_reviewer_keeps_the_right_to_request_and_reopen(self):
        self.assertTrue(self.transfer().ok)
        snapshot = json.dumps(self.api.review_request_snapshot(self.task(), None))
        self.assertTrue(self.command("request-acceptance-review", [TASK, "check", "docs/x.md"], NEW,
                                     ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot).ok)
        request = self.task()["acceptance_review_request"]["request_id"]
        result = self.command("reopen", [TASK, "repair"], REVIEWER, ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot,
                              ACCEPTANCE_REVIEW_REQUEST_ID=request)
        self.assertTrue(result.ok, result.error)
        self.assertEqual((self.task()["status"], self.task()["owner"]), ("in_progress", NEW))

    def test_shell_entry_point_binds_the_shown_snapshot(self):
        before = self.task()
        settings = self.root / ".orchestrator" / "config.json"
        settings.parent.mkdir()
        settings.write_text(json.dumps(self.config))
        env = {"PATH": os.environ["PATH"], "HOME": str(self.root), "AI_NAME": "Supervisor",
               "ORCH_STATUS_ROOT": str(self.root), "PYTHONDONTWRITEBYTECODE": "1"}
        script = str(TASK_BOARD_SCRIPT.with_name("ai-status.sh"))

        def run(*args, **extra):
            return subprocess.run(["bash", script, *args], env={**env, **extra}, capture_output=True, text=True)

        shown = run("show", TASK, "--claim-snapshot").stdout.strip()
        self.assertEqual(shown, self.api.claim_snapshot(before))
        self.assertEqual(json.loads(run("show", TASK).stdout), before)
        binding = {"TASK_EXPECTED_OWNER": OLD, "TASK_EXPECTED_REVIEWER": REVIEWER, "TASK_CLAIM_SNAPSHOT": shown}
        result = run("reassign", TASK, NEW, REVIEWER, MESSAGE, **binding)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_transferred(before)
        board, log = self.path.read_bytes(), self.log_bytes()
        self.assertEqual(run("reassign", TASK, NEW, REVIEWER, MESSAGE, **binding).returncode, 1)
        self.assertEqual((self.path.read_bytes(), self.log_bytes()), (board, log))

    def test_management_calls_in_one_transaction(self):
        """The calls native management makes under the board lock, with its argument names."""
        api, before = self.api, self.task()

        def manage(state, _args):
            row = state["tasks"][0]
            self.assertIs(api.transferable_acceptance(row), True)
            with _temporary_environ({"TASK_EXPECTED_OWNER": row["owner"], "TASK_EXPECTED_REVIEWER": row["reviewer"],
                                     "TASK_CLAIM_SNAPSHOT": api.claim_snapshot(row)}):
                api.command_reassign(state, [TASK, NEW, REVIEWER, MESSAGE])

        runtime = api._command_runtime()
        runtime.mutation_commands["supervisor-plan"] = manage
        with _temporary_environ({"AI_NAME": "Supervisor", "ORCH_STATE_FILE": str(self.runtime),
                                 "ORCH_APPROVAL_QUEUE_FILE": str(self.approvals)}):
            TaskBoardCommandExecutor(runtime).execute("supervisor-plan", [])
        self.assert_transferred(before)

    def test_replay_cannot_hand_over_twice(self):
        binding = self.binding()
        self.assertTrue(self.transfer().ok)
        self.assert_refused(lambda: self.transfer(**binding), "owner changed")
        self.assert_refused(lambda: self.transfer(TASK_CLAIM_SNAPSHOT=binding["TASK_CLAIM_SNAPSHOT"]), "changed after")
        self.assert_refused(self.transfer, "already owns it")
        # Back and forth is a new decision each time, never a reuse of an old one.
        self.assertTrue(self.transfer(OLD).ok)
        self.assert_refused(lambda: self.transfer(**binding), "changed after")
        self.assertEqual(self.task()["previous_owners"], [OLD, NEW])

    def test_failed_save_leaves_the_previous_board(self):
        before = self.state()
        with mock.patch.object(self.api, "write_current_work", side_effect=OSError("disk full")):
            self.assertFalse(self.transfer().ok)
        self.assertEqual(self.state(), before)


class RefusalTests(AcceptanceCollectionBoard):
    def test_every_binding_is_required_and_current(self):
        for name in self.binding():
            with self.subTest(missing=name):
                binding = self.binding()
                del binding[name]
                self.assert_refused(lambda: self.command(
                    "reassign", [TASK, NEW, REVIEWER, MESSAGE], **binding), name)
        self.assert_refused(lambda: self.transfer(TASK_CLAIM_SNAPSHOT=""), "changed after")
        stale = self.binding()
        self.assertTrue(self.command("note", [TASK, "New instructions"], OLD).ok)
        self.assert_refused(lambda: self.transfer(**stale), "changed after")
        self.assertTrue(self.transfer().ok)
        self.assertEqual(self.task()["next"], "New instructions")

    def test_only_the_supervisor_moves_only_the_owner(self):
        self.assert_refused(lambda: self.transfer(actor=OLD), "Only Supervisor")
        self.assert_refused(lambda: self.transfer(ORCH_RUN_ID="run"), "Only Supervisor")
        self.assert_refused(lambda: self.transfer(reviewer="Claude"), "Owner reassignment is not allowed")
        self.assert_refused(lambda: self.transfer(OLD, "Claude"), "Reviewer reassignment is not allowed")
        self.assert_refused(lambda: self.transfer(REVIEWER), "Reviewer cannot equal owner")
        self.assert_refused(lambda: self.transfer(OLD), "already owns it")
        for name in ("TASK_REASSIGN_REOPEN", "TASK_EVIDENCE_REF", "TASK_HANDOFF_FROM", "TASK_HANDOFF_TO",
                     "ACCEPTANCE_REVIEW_SNAPSHOT_JSON"):
            with self.subTest(name=name):
                self.assert_refused(lambda: self.transfer(**{name: "1"}), name)

    def test_delivery_evidence_must_be_complete(self):
        other = "c" * 40
        cases = {
            "reviewed_sha": other, "ci_sha": other, "ci_status": "queued", "full_check_status": "running",
            "merge_sha": "b" * 40, "candidate_branch": "other", "candidate_generation": "generation-2",
            "mutates_canonical": False, "previous_owners": [REVIEWER.lower()],
            "acceptance_evidence": {"operational_acceptance_sha": self.merge, "cards": "docs/cards.md"},
            "required_acceptance": [],
        }
        original = self.task()
        for name, value in cases.items():
            with self.subTest(name=name):
                self.write({**original, name: value})
                # Only Git can disprove a well-formed merge SHA.
                self.assertIs(self.api.transferable_acceptance(self.task()), name == "merge_sha")
                self.assert_refused(self.transfer, "not verified" if name == "merge_sha" else "Cannot transfer")
        self.write({**original, "full_check_status": "success"})
        self.assertIs(self.api.transferable_acceptance(self.task()), True)
        for value in (None, [], "row", {}):
            self.assertIs(self.api.transferable_acceptance(value), False)
            self.assertIsNone(self.api.claim_snapshot(value))

    def test_eligibility_still_limits_the_new_owner(self):
        for allowed in ([OLD, REVIEWER], {"owner": [OLD], "reviewer": [REVIEWER]}):
            with self.subTest(allowed=allowed):
                self.edit(eligible_agents=allowed)
                self.assert_refused(self.transfer, "outside task eligibility")
        self.edit(eligible_agents={"owner": [OLD, NEW], "reviewer": [REVIEWER]})
        self.assertTrue(self.transfer().ok)

    def test_outstanding_review_request_survives(self):
        snapshot = json.dumps(self.api.review_request_snapshot(self.task(), None))
        self.assertTrue(self.command("request-acceptance-review", [TASK, "check", "docs/x.md"], OLD,
                                     ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot).ok)
        request = self.task()["acceptance_review_request"]
        self.assert_refused(self.transfer, "review request is outstanding")
        self.assert_refused(lambda: self.transfer(OLD, "Claude"), "Reviewer reassignment is not allowed")
        self.assert_refused(lambda: self.transfer(NEW, "Claude"), "is not allowed")
        self.assertEqual(self.task()["acceptance_review_request"], request)
        self.assertTrue(self.command("decline-acceptance-review", [TASK, request["request_id"], "No repair"], REVIEWER,
                                     ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot).ok)
        settled = self.task()["acceptance_review_request"]
        self.assertTrue(self.transfer().ok)
        self.assertEqual(self.task()["acceptance_review_request"], settled)

    def test_malformed_review_request_is_not_ignored(self):
        for request in ("pending", {}, {"state": "unknown"}, {"kind": "failed_evidence", "state": "declined"}):
            with self.subTest(request=request):
                self.edit(acceptance_review_request=request)
                self.assertIs(self.api.transferable_acceptance(self.task()), False)
                self.assertFalse(self.transfer().ok)
                self.assertEqual((self.task()["owner"], self.task()["acceptance_review_request"]), (OLD, request))

    def test_human_holds_and_open_blockers(self):
        original = self.task()
        for name in ("manual_hold", "human_hold", "operator_hold", "operator_pause", "paused", "external_gate",
                     "non_dispatchable", "dispatch_hold_reason", "pending_approval", "waiting_for"):
            with self.subTest(name=name):
                self.write({**original, name: REVIEWER})
                self.assert_refused(self.transfer, name)
        self.write(original, blockers=[{"task_id": TASK, "owner": OLD, "waiting_for": REVIEWER, "status": "open",
                                        "message": "wait", "created_at": "2026-12-28T13:00:00Z"}])
        self.assert_refused(self.transfer, "open blocker")
        self.write(original, blockers=[{"task_id": TASK, "owner": OLD, "waiting_for": REVIEWER, "status": "resolved",
                                        "message": "wait", "created_at": "2026-12-28T13:00:00Z"}])
        self.assertTrue(self.transfer().ok)

    def test_live_worker_pause_and_approval(self):
        def runtime(**state):
            self.runtime.write_text(json.dumps({"workers": {}, "dispatch_pauses": [], **state}))

        for status in sorted(ACTIVE_WORKER_STATUSES):
            with self.subTest(status=status):
                runtime(workers={"w": {"task_id": TASK, "status": status}})
                self.assert_refused(self.transfer, "active worker lease")
        runtime(dispatch_pauses=[{"task_id": TASK}])
        self.assert_refused(self.transfer, "dispatch pause")
        runtime(workers={"w": {"task_id": TASK, "status": "completed"}, "x": {"task_id": "OTHER", "status": "running"}},
                dispatch_pauses=[{"task_id": "OTHER"}])
        for item in ({"task_id": TASK}, {"worker_run_id": "w"}):
            with self.subTest(item=item):
                self.approvals.write_text(json.dumps({"pending": [item]}))
                self.assert_refused(self.transfer, "pending approval")
        self.approvals.write_text(json.dumps({"pending": [{"task_id": "OTHER"}, {"task_id": TASK, "decision": "allow"}]}))
        self.assertTrue(self.transfer().ok)

    def test_unverifiable_runtime_is_not_an_idle_runtime(self):
        for path in (self.runtime, self.approvals):
            good = path.read_text()
            for content in ("{", "[]", "{}", '{"workers": [], "pending": {}}', '{"workers": {"w": 1}, "pending": [1]}'):
                with self.subTest(path=path.name, content=content):
                    path.write_text(content)
                    self.assert_refused(self.transfer, "Cannot verify")
            path.unlink()
            self.assert_refused(self.transfer, "Cannot verify")
            path.write_text(good)
        self.assertTrue(self.transfer().ok)

    def test_unsaved_work_of_the_outgoing_owner(self):
        (self.worktree / "notes.md").write_text("draft")
        self.assert_refused(self.transfer, "uncommitted changes")
        (self.worktree / "notes.md").unlink()
        (self.worktree / "candidate.txt").write_text("edited")
        self.assert_refused(self.transfer, "uncommitted changes")
        self.commit("later", self.worktree)
        self.assert_refused(self.transfer, "never pushed")
        # The registration may outlive the directory, and the branch outlives both.
        self.git("worktree", "remove", "--force", str(self.worktree))
        self.assert_refused(self.transfer, "never pushed")
        self.git("push", "-q", "origin", BRANCH)
        self.assertTrue(self.transfer().ok)

    def test_detached_worktree_of_the_task_is_checked(self):
        self.git("checkout", "-q", "--detach", cwd=self.worktree)
        self.commit("detached", self.worktree)
        self.assert_refused(self.transfer, "never pushed")

    def test_dispatcher_link_and_deleted_remote_branch_are_not_unsaved_work(self):
        (self.worktree / "node_modules").symlink_to(self.root)
        self.git("push", "-q", "origin", "--delete", BRANCH)
        self.git("fetch", "-q", "--prune", "origin")
        self.assertTrue(self.transfer().ok)

    def test_unreadable_worktree_is_not_a_clean_one(self):
        (self.worktree / ".git").write_text("gitdir: /nonexistent\n")
        self.assert_refused(self.transfer, "Cannot verify saved work")

    def test_development_bound_to_this_delivery_keeps_its_receipt(self):
        dependent = {"id": "CHILD", "title": "Child", "phase": "test", "owner": "Claude", "reviewer": REVIEWER,
                     "status": "in_progress", "depends_on": [TASK], "artifacts": [], "last_update": "2026-12-28T13:00:00Z",
                     "dependency_tracks": {TASK: {"track": "development", "receipt": {}}}}
        original = self.task()
        self.write(original, dependent)
        self.assert_refused(self.transfer, "CHILD develops against")
        self.write(original, {**dependent, "status": "done"})
        self.assertTrue(self.transfer().ok)


class OrdinaryReassignmentTests(AcceptanceCollectionBoard):
    def setUp(self):
        super().setUp()
        task = {key: value for key, value in self.task().items()
                if key not in ("reviewed_sha", "merge_sha", "acceptance_evidence", "candidate_review_handoff")}
        self.write({**task, "status": "in_progress", "ci_status": "failure"})

    def test_without_a_snapshot_the_message_replaces_next(self):
        before = self.task()
        result = self.command("reassign", [TASK, NEW, REVIEWER, MESSAGE])
        self.assertTrue(result.ok, result.error)
        after = self.task()
        self.assertEqual(after, {**before, "owner": NEW, "next": MESSAGE, "last_update": after["last_update"]})
        self.assertEqual(self.state()["handoffs"], [])

    def test_quota_recovery_with_a_snapshot_keeps_the_instructions(self):
        """Management binds ordinary work as soon as claim_snapshot exists, and rejects a changed next."""
        before = self.task()
        self.assertIs(self.api.transferable_acceptance(before), False)
        self.assert_refused(lambda: self.transfer(TASK_CLAIM_SNAPSHOT="claim-v1:stale"), "changed after")
        result = self.transfer()
        self.assertTrue(result.ok, result.error)
        after = self.task()
        self.assertEqual(after, {**before, "owner": NEW, "last_update": after["last_update"]})
        self.assertEqual(json.loads(self.log.read_text().splitlines()[-1])["message"], MESSAGE)

    def test_other_phases_still_refuse_an_owner_change(self):
        original = self.task()
        for status in ("review", "integrating", "blocked", "done"):
            with self.subTest(status=status):
                self.write({**original, "status": status})
                self.assert_refused(self.transfer, "Owner reassignment is not allowed")


if __name__ == "__main__":
    unittest.main()
