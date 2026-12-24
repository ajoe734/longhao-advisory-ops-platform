import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "track_status", Path(__file__).resolve().parent / "bin/ai_status.py"
)
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)

from control_plane.domain.chair_policy import open_blocker_fingerprint
from control_plane.domain.dispatch_policy import (
    DispatchReason, ReadyDispatchPolicy, acceptance_review_snapshot, dependencies_satisfied, dependency_signature,
    development_receipt, resolve_dispatch_target, review_allows_current_merge,
)
from control_plane.domain.unblock_resolution import MERGED_RUNTIME_ACCEPTANCE_READY, merged_acceptance_resume_identity
from control_plane.usecases.task_board_commands import run_task_board_command
from orchestrator_test_support import DispatchEnvironmentIsolation


class DevelopmentDependencyTests(DispatchEnvironmentIsolation, unittest.TestCase):
    def setUp(self):
        super().setUp()
        sha = "a" * 40
        self.merge = "b" * 40
        identity = dict(owner="Writer", reviewer="Checker", candidate_sha=sha,
                        candidate_generation="gen", candidate_branch="feature")
        self.source = dict(
            **identity, id="A", task_class="implementation", status="acceptance",
            required_acceptance=["operational_acceptance_sha", "windows"],
            candidate_review_handoff=identity.copy(), ci_sha=sha, reviewed_sha=sha,
            ci_status="success", merge_sha=self.merge, pr_url="https://github.com/org/repo/pull/123",
            ci_run_url="https://github.com/org/repo/actions/runs/123/job/4",
            acceptance_evidence=dict(operational_acceptance_sha=self.merge),
            worker_outcomes=dict(approval=dict(role="reviewer", agent="Checker", command="approve",
                                                outcome="advanced", candidate_generation="gen",
                                                candidate_sha=sha)))
        self.target = dict(id="C", owner="Writer", reviewer="Checker", task_class="implementation",
                           status="backlog", depends_on=["A"], required_acceptance=["windows"])
        self.index = {"A": self.source, "C": self.target}
        self.state = {"tasks": list(self.index.values())}
        for key, result in [("current_actor", "Supervisor"), ("merge_reachability", "verified"),
                            ("append_log", None)]:
            mock = patch.object(api, key, return_value=result)
            mock.start()
            self.addCleanup(mock.stop)

    def bind(self, track="development"):
        api.command_dependency_track(
            self.state, ["C", "A", track, self.merge, "Use delivered interface only for implementation"]
        )

    def ready(self):
        return dependencies_satisfied(self.target, self.index, {"done"})

    def test_explicit_reversible_and_idempotent(self):
        self.assertFalse(self.ready())
        prior = dependency_signature(self.target, self.index)
        self.bind()
        self.bind()
        api.append_log.assert_called_once()
        self.assertTrue(self.ready())
        self.assertNotEqual(prior, dependency_signature(self.target, self.index))
        self.assertEqual(self.source["status"], "acceptance")
        self.bind("terminal")
        self.assertFalse(self.ready())

    def test_mixed_edge_and_final_acceptance(self):
        self.bind()
        self.index["Z"] = dict(id="Z", status="acceptance")
        self.target["depends_on"].append("Z")
        self.assertFalse(self.ready())
        self.index["Z"]["status"] = "done"
        self.assertTrue(self.ready())
        self.target["status"] = "acceptance"
        with self.assertRaisesRegex(SystemExit, "completed upstream"):
            api.command_record_acceptance(self.state, ["C", "Review Windows proof"])
        self.source["status"] = "done"
        self.assertTrue(self.ready())

    def test_fail_closed_on_missing_or_drifted_receipts(self):
        self.bind()
        for key, bad in [("candidate_generation", "changed"), ("ci_sha", self.merge),
                         ("ci_status", "failed"), ("worker_outcomes", {}), ("reviewed_sha", None),
                         ("candidate_review_handoff", {}), ("status", "blocked"),
                         ("reviewer", "Writer"), ("acceptance_evidence", {}), ("pr_url", None)]:
            with self.subTest(key=key), patch.dict(self.source, {key: bad}):
                self.assertFalse(self.ready())
                with self.assertRaises(SystemExit):
                    self.bind()
        del self.index["A"]
        self.assertFalse(self.ready())

    def test_actor_reachability_and_holds(self):
        with patch.object(api, "current_actor", return_value="Writer"), self.assertRaises(SystemExit):
            self.bind()
        with patch.object(api, "merge_reachability", return_value="unknown"), self.assertRaises(SystemExit):
            self.bind()
        for key, bad in [("manual_hold", True), ("status", "blocked"), ("required_acceptance", [])]:
            with patch.dict(self.target, {key: bad}), self.assertRaises(SystemExit):
                self.bind()
        with patch.dict(os.environ, {"TASK_METADATA_JSON": '{"dependency_tracks": {}}'}):
            with self.assertRaises(SystemExit):
                api.task_metadata_from_env()
        self.assertNotIn("dependency_tracks", self.target)

    def test_native_scheduler_and_final_boundary(self):
        policy = ReadyDispatchPolicy()
        pick = lambda: resolve_dispatch_target(self.target, self.index, policy)
        self.assertIsNone(pick())
        self.bind()
        self.assertEqual(pick().reason, DispatchReason.OWNED_READY)
        self.target["status"] = "review"
        self.assertEqual(pick().reason, DispatchReason.REVIEW_READY)
        with patch.dict(self.source, {"candidate_generation": "new"}):
            self.assertIsNone(pick())
        self.target.update(status="integrating", acceptance_evidence={"windows": "local-report"})
        api.transition_after_merge(self.state, self.target, message="Merge observed", timestamp=api.iso_now())
        self.assertEqual(self.target["status"], "acceptance")
        self.assertIsNone(pick())
        self.source["status"] = "done"
        self.assertEqual(pick().reason, DispatchReason.ACCEPTANCE_READY)

    def test_malformed_and_foreign_contracts(self):
        self.bind()
        for key, bad in [("ci_run_url", "https://github.com/org/other/actions/runs/1"),
                         ("acceptance_review_request", {"state": "pending"}),
                         ("candidate_branch", ""), ("id", "other")]:
            with patch.dict(self.source, {key: bad}):
                self.assertFalse(self.ready())
        for key, bad in [("dependency_tracks", [1]), ("depends_on", []),
                         ("external_gate", True), ("task_class", "release")]:
            with patch.dict(self.target, {key: bad}):
                self.assertFalse(self.ready())
                self.assertIsInstance(dependency_signature(self.target, self.index), str)
        with patch.dict(os.environ, {"ORCH_RUN_ID": "worker"}), self.assertRaises(SystemExit):
            self.bind()

    def test_changed_delivery_prevents_worker_transition(self):
        self.bind()
        self.source["ci_status"] = "failure"
        with patch.object(api, "current_actor", return_value="Writer"), patch.object(api, "ensure_agent"):
            with self.assertRaisesRegex(SystemExit, "no longer ready"):
                api.command_start(self.state, ["C", "Implement against shared interface"])
            with self.assertRaisesRegex(SystemExit, "no longer ready"):
                api.command_progress(self.state, ["C", "Progress on interface"])
            with self.assertRaisesRegex(SystemExit, "no longer ready"):
                api.command_handoff(self.state, ["C", "Checker", "Review interface"])
            self.assertEqual(self.target["status"], "backlog")

    def test_metadata_cannot_discard_terminal_requirement(self):
        self.bind()
        with patch.dict(os.environ, {"TASK_METADATA_JSON": '{"depends_on": []}'}), patch.object(api, "ensure_agent"):
            with self.assertRaisesRegex(SystemExit, "Restore terminal"):
                api.command_assign(self.state, ["C", "Writer", "Checker"])
        self.assertEqual(self.target["depends_on"], ["A"])

    def test_progress_retains_current_approval_only_within_history_limit(self):
        from control_plane.usecases.task_board_commands import TaskBoardCommandExecutor

        self.bind()
        for i in range(65):
            with patch.dict(os.environ, {"ORCH_RUN_ID": f"run-{i}", "AI_NAME": "Writer"}):
                TaskBoardCommandExecutor._record_worker_outcome(self.state, "progress", ["A", "Waiting"])
        outcomes = self.source["worker_outcomes"]
        self.assertEqual(len(outcomes), 32)
        self.assertIn("run-64", outcomes)
        self.assertTrue(self.ready())
        self.source["candidate_generation"] = "other"
        with patch.dict(os.environ, {"ORCH_RUN_ID": "next", "AI_NAME": "Writer"}):
            TaskBoardCommandExecutor._record_worker_outcome(self.state, "progress", ["A", "Waiting"])
        self.assertNotIn("approval", outcomes)
        self.assertFalse(self.ready())

    def reopened_request(self, **drift):
        old = "e" * 40
        return {**dict(state="reopened", task_id="A", request_id="historical", reviewer="Checker",
                       resolved_by="Checker", resolved_at="2026-12-24T03:58:27Z", resolution="Repair source",
                       candidate_sha=old, reviewed_sha=old, candidate_generation="previous",
                       merge_sha="f" * 40), **drift}

    def resumable(self):
        return merged_acceptance_resume_identity({**self.source, "status": "blocked"}) is not None

    def test_superseded_reopen_binds_without_granting_final_acceptance(self):
        self.source["acceptance_review_request"] = self.reopened_request()
        self.assertTrue(self.resumable())
        self.bind()
        self.assertTrue(self.ready())
        self.assertEqual(self.source["acceptance_review_request"], self.reopened_request())
        self.target["status"] = "acceptance"
        self.assertFalse(self.ready())
        with self.assertRaisesRegex(SystemExit, "completed upstream"):
            api.command_record_acceptance(self.state, ["C", "Review Windows proof"])
        self.source["status"] = "done"
        self.assertTrue(self.ready())

    def test_reopened_source_resumes_after_reviewer_seat_rotation(self):
        self.source["acceptance_review_request"] = self.reopened_request()
        for label, seat_changes in (
            ("reviewer_only", dict(reviewer="Replacement")),
            ("owner_and_reviewer", dict(owner="ReplacementOwner", reviewer="Replacement")),
        ):
            with self.subTest(label=label):
                rotated = {**self.source, **seat_changes, "status": "blocked"}
                identity = merged_acceptance_resume_identity(rotated)
                self.assertIsNotNone(identity)
                for key in ("candidate_sha", "candidate_generation", "candidate_branch",
                            "reviewed_sha", "ci_sha", "ci_status", "merge_sha"):
                    self.assertEqual(identity[key], self.source[key])
                self.assertEqual(rotated["candidate_review_handoff"]["reviewer"], "Checker")
                self.assertEqual(rotated["acceptance_review_request"], self.reopened_request())
                self.assertEqual(identity["owner"], rotated["owner"])
                self.assertEqual(identity["reviewer"], rotated["reviewer"])
                # development_receipt keeps strict handoff and approval checks.
                rotated_acceptance = {**self.source, **seat_changes, "status": "acceptance"}
                self.assertIsNone(development_receipt(rotated_acceptance))
                replacement_approval = dict(self.source["worker_outcomes"]["approval"], agent="Replacement")
                with patch.dict(self.source, **seat_changes):
                    self.assertIsNone(development_receipt(self.source))
                    with self.assertRaisesRegex(SystemExit, "Unverified development integration"):
                        self.bind()
                with patch.dict(self.source, **seat_changes, worker_outcomes={"approval": replacement_approval}):
                    self.assertIsNone(development_receipt(self.source))
                    with self.assertRaisesRegex(SystemExit, "Unverified development integration"):
                        self.bind()
        self.assertNotIn("dependency_tracks", self.target)

    def test_invalid_or_mismatched_handoff_is_rejected_without_fallback(self):
        self.source["acceptance_review_request"] = self.reopened_request()
        base_handoff = self.source["candidate_review_handoff"]
        fallbacks = [dict(seat="reviewer", previous="Checker", current=self.source["reviewer"],
                          cause="quota", candidate_sha=self.source["candidate_sha"])]
        bad_handoffs = [
            {**base_handoff, "candidate_sha": "c" * 40},
            {**base_handoff, "candidate_generation": "other-gen"},
            {**base_handoff, "candidate_branch": "other-branch"},
            {**base_handoff, "reviewer": "Other"},
            {**base_handoff, "owner": "Writer", "reviewer": "Writer"},
            {**base_handoff, "owner": "Writer", "reviewer": "writer"},
            None,
            {},
            [],
            "invalid",
        ]
        for key in ("owner", "reviewer", "candidate_sha", "candidate_generation", "candidate_branch"):
            bad_handoffs.append({**base_handoff, key: ""})
            bad_handoffs.append({**base_handoff, key: "   "})
            missing = base_handoff.copy()
            del missing[key]
            bad_handoffs.append(missing)
        for handoff in bad_handoffs:
            with self.subTest(handoff=handoff), patch.dict(
                self.source, candidate_review_handoff=handoff, seat_fallbacks=fallbacks
            ):
                self.assertFalse(review_allows_current_merge(self.source))
                self.assertFalse(self.resumable())
                self.assertIsNone(development_receipt(self.source))
                with self.assertRaisesRegex(SystemExit, "Unverified development integration"):
                    self.bind()
        self.assertNotIn("dependency_tracks", self.target)

    def test_current_owner_equal_to_reviewer_is_rejected(self):
        self.source["acceptance_review_request"] = self.reopened_request()
        for reviewer in ("Writer", "writer"):
            with self.subTest(reviewer=reviewer), patch.dict(self.source, reviewer=reviewer):
                self.assertFalse(review_allows_current_merge(self.source))
                self.assertFalse(self.resumable())
                self.assertIsNone(development_receipt(self.source))
                with self.assertRaisesRegex(SystemExit, "Unverified development integration"):
                    self.bind()
        self.assertNotIn("dependency_tracks", self.target)

    def test_reopen_negative_cases_stay_rejected_after_reviewer_seat_rotation(self):
        current = self.source["candidate_sha"]
        drifts = [
            dict(resolved_by="Replacement"),
            dict(reviewer="Former", resolved_by="Former"),
            dict(resolved_by="Writer"),
            dict(candidate_sha=current, reviewed_sha=current),
            dict(candidate_generation="gen"),
            dict(merge_sha=self.merge),
            dict(task_id="other"),
            dict(state="pending"),
            dict(resolved_at="not-a-time"),
        ]
        requests = [self.reopened_request(**drift) for drift in drifts]
        for key in self.reopened_request():
            missing = self.reopened_request()
            del missing[key]
            requests.append(missing)
        with patch.dict(self.source, reviewer="Replacement"):
            for request in requests:
                with self.subTest(request=request), patch.dict(self.source, acceptance_review_request=request):
                    self.assertFalse(review_allows_current_merge(self.source))
                    self.assertFalse(self.resumable())
                    with self.assertRaisesRegex(SystemExit, "Unverified development integration"):
                        self.bind()
        self.assertNotIn("dependency_tracks", self.target)

    def test_legacy_record_without_handoff_uses_current_reviewer_only(self):
        legacy = {k: v for k, v in self.source.items() if k != "candidate_review_handoff"}
        legacy["acceptance_review_request"] = self.reopened_request()
        self.assertTrue(review_allows_current_merge(legacy))
        self.assertIsNotNone(merged_acceptance_resume_identity({**legacy, "status": "blocked"}))
        # seat_fallbacks must never act as authorization on legacy records either.
        rotated_legacy = {
            **legacy,
            "status": "blocked",
            "reviewer": "Replacement",
            "seat_fallbacks": [dict(seat="reviewer", previous="Checker", current="Replacement",
                                    cause="quota", candidate_sha=legacy["candidate_sha"])],
        }
        self.assertFalse(review_allows_current_merge(rotated_legacy))
        self.assertIsNone(merged_acceptance_resume_identity(rotated_legacy))

    def test_reopen_that_is_current_incomplete_or_foreign_is_rejected_by_both_callers(self):
        current = self.source["candidate_sha"]
        drifts = [dict(candidate_sha=current, reviewed_sha=current), dict(candidate_generation="gen"),
                  dict(merge_sha=self.merge), dict(resolved_by="Writer"), dict(reviewer="Former", resolved_by="Former"),
                  dict(task_id="other"), dict(state="pending"), dict(state="unknown"),
                  dict(resolved_at="not-a-time"), dict(reviewed_sha="d" * 40), dict(merge_sha="f" * 12)]
        requests = [self.reopened_request(**drift) for drift in drifts]
        for key in self.reopened_request():
            for bad in ("", None):
                requests.append(self.reopened_request(**{key: bad}))
            missing = self.reopened_request()
            del missing[key]
            requests.append(missing)
        requests += [{}, [], "reopened"]
        for request in requests:
            with self.subTest(request=request), patch.dict(self.source, acceptance_review_request=request):
                self.assertFalse(self.resumable())
                with self.assertRaisesRegex(SystemExit, "Unverified development integration"):
                    self.bind()
        self.assertNotIn("dependency_tracks", self.target)

    def test_superseded_reopen_does_not_relax_other_evidence(self):
        self.source["acceptance_review_request"] = self.reopened_request()
        self.bind()
        stale = dict(self.source["worker_outcomes"]["approval"], candidate_generation="previous")
        for key, bad in [("acceptance_evidence", None), ("acceptance_evidence", {"windows": "report"}),
                         ("acceptance_evidence", {"operational_acceptance_sha": "f" * 40}),
                         ("worker_outcomes", {}), ("worker_outcomes", {"approval": stale}),
                         ("ci_sha", "e" * 40), ("ci_status", "queued"), ("pr_url", None),
                         ("reviewer", "Writer"), ("dispatch_hold_reason", "paused"), ("manual_hold", True)]:
            with self.subTest(key=key, bad=bad), patch.dict(self.source, {key: bad}):
                self.assertFalse(self.ready())
                with self.assertRaisesRegex(SystemExit, "Unverified development integration"):
                    self.bind()


class ReopenedPrerequisiteCommandTests(DispatchEnvironmentIsolation, unittest.TestCase):
    """Drive the production commands against a temporary board and git repository."""

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q", "-b", "dev")
        self.path = self.root / "ai-status.json"
        base = dict(owner="Claude2", reviewer="Codex", task_class="implementation", mutates_canonical=True,
                    phase="test", artifacts=[], acceptance=[], next="Start", last_update="2026-12-24T00:00:00Z",
                    candidate_lifecycle_version=1)
        self.path.write_text(json.dumps({"sprint": "test", "objective": "Development dependency", "tasks": [
            dict(base, id="A", title="Shared interface", status="in_progress", depends_on=[],
                 required_acceptance=["operational_acceptance_sha", "windows"]),
            dict(base, id="C", title="Downstream", status="backlog", depends_on=["A"],
                 required_acceptance=["windows"]),
        ], "blockers": [], "handoffs": []}))

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                              cwd=self.root, check=True, text=True, capture_output=True).stdout.strip()

    def commit(self, message):
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def command(self, actor, command, *args, **environ):
        return run_task_board_command({"paths": {"status_file": str(self.path)}}, command, args,
                                      environ={"AI_NAME": actor, **environ})

    def run_ok(self, *args, **environ):
        result = self.command(*args, **environ)
        self.assertTrue(result.ok, result.error)

    def task(self, key):
        return next(t for t in json.loads(self.path.read_text())["tasks"] if t["id"] == key)

    def deliver(self, number):
        candidate, merge = self.commit(f"candidate {number}"), self.commit(f"merge {number}")
        self.run_ok("Claude2", "handoff", "A", "Codex", "Review", CANDIDATE_SHA=candidate,
                    CANDIDATE_BRANCH=f"feature-{number}", PR_URL=f"https://github.com/org/repo/pull/{number}")
        self.run_ok("Codex", "approve", "A", "Approved", REVIEWED_SHA=candidate, ORCH_RUN_ID=f"review-{number}",
                    ORCH_DISPATCH_ROLE="reviewer", ORCH_DISPATCH_TASK_ID="A", ORCH_DISPATCH_AGENT="Codex",
                    ORCH_DISPATCH_CANDIDATE_SHA=candidate,
                    ORCH_DISPATCH_CANDIDATE_GENERATION=self.task("A")["candidate_generation"])
        self.run_ok("Supervisor", "reconcile-candidate", "A", CANDIDATE_HEAD_SHA=candidate,
                    CANDIDATE_CI_STATUS="success", MERGE_SHA=merge,
                    CI_RUN_URL=f"https://github.com/org/repo/actions/runs/{number}")
        self.assertEqual(self.task("A")["status"], "acceptance")
        return merge

    def track(self, merge):
        return self.command("Supervisor", "dependency-track", "C", "A", "development", merge, "Use delivered interface")

    def test_redelivery_after_reopen_unlocks_development_only(self):
        rejected = self.deliver(1)
        observed = json.dumps(acceptance_review_snapshot(self.task("A")))
        self.run_ok("Supervisor", "request-acceptance-review", "A", "Interface incomplete", "report.md",
                    ACCEPTANCE_REVIEW_SNAPSHOT_JSON=observed)
        self.assertIn("Unverified", self.track(rejected).error)
        request_id = self.task("A")["acceptance_review_request"]["request_id"]
        self.run_ok("Codex", "reopen", "A", "Deliver the missing interface",
                    ACCEPTANCE_REVIEW_REQUEST_ID=request_id, ACCEPTANCE_REVIEW_SNAPSHOT_JSON=observed)
        merge = self.deliver(2)
        history = self.task("A")["acceptance_review_request"]
        self.assertEqual((history["state"], history["merge_sha"]), ("reopened", rejected))
        self.assertIn("Unverified", self.track(merge).error)
        self.run_ok("Supervisor", "record-acceptance", "A", "Operational check passed",
                    ACCEPTANCE_EVIDENCE_JSON=json.dumps({"operational_acceptance_sha": merge}))
        self.assertIn("Unverified", self.track(rejected).error)

        self.run_ok("Supervisor", "dependency-track", "C", "A", "development", merge, "Use delivered interface")
        self.assertEqual(self.task("C")["dependency_tracks"]["A"]["receipt"]["merge_sha"], merge)
        self.assertEqual(self.task("A")["status"], "acceptance")
        self.assertEqual(self.task("A")["acceptance_review_request"], history)
        self.run_ok("Claude2", "start", "C", "Implement against the delivered interface")
        self.assertEqual(self.task("C")["status"], "in_progress")

    def test_resume_blocked_restores_acceptance_after_reviewer_seat_rotation_with_evidence_missing(self):
        rejected = self.deliver(1)
        observed = json.dumps(acceptance_review_snapshot(self.task("A")))
        self.run_ok("Supervisor", "request-acceptance-review", "A", "Interface incomplete", "report.md",
                    ACCEPTANCE_REVIEW_SNAPSHOT_JSON=observed)
        request_id = self.task("A")["acceptance_review_request"]["request_id"]
        self.run_ok("Codex", "reopen", "A", "Deliver the missing interface",
                    ACCEPTANCE_REVIEW_REQUEST_ID=request_id, ACCEPTANCE_REVIEW_SNAPSHOT_JSON=observed)
        merge = self.deliver(2)
        self.run_ok("Claude2", "blocker", "A", "Waiting for runtime acceptance desktop", "Codex")

        # Simulate post-merge quota seat rotation on the isolated temp board while
        # retaining the bound candidate_review_handoff for the merged candidate.
        board = json.loads(self.path.read_text())
        task_a = next(t for t in board["tasks"] if t["id"] == "A")
        self.assertEqual(task_a["status"], "blocked")
        self.assertEqual(task_a["acceptance_review_request"]["merge_sha"], rejected)
        task_a["owner"] = "Antigravity2"
        task_a["reviewer"] = "Codex2"
        self.path.write_text(json.dumps(board))

        before = self.task("A")
        identity = merged_acceptance_resume_identity(before)
        self.assertIsNotNone(identity)
        fingerprint, count = open_blocker_fingerprint(board["blockers"], "A")
        self.assertEqual(count, 1)

        resume_env = dict(
            TASK_RESUME_BASIS=MERGED_RUNTIME_ACCEPTANCE_READY,
            TASK_RESUME_ACCEPTANCE_IDENTITY_JSON=json.dumps(identity),
            TASK_RESUME_DEPENDS_ON_JSON=json.dumps([]),
            TASK_RESUME_DEPENDENCY_DONE_STATUSES=json.dumps(["done"]),
            TASK_RESUME_BLOCKER_FINGERPRINT=fingerprint,
            TASK_RESUME_OPEN_BLOCKER_COUNT=str(count),
        )

        # Mismatched candidate_review_handoff must still reject resume-blocked.
        drifted_board = json.loads(self.path.read_text())
        drifted_task = next(t for t in drifted_board["tasks"] if t["id"] == "A")
        drifted_task["candidate_review_handoff"]["candidate_branch"] = "drifted-branch"
        self.path.write_text(json.dumps(drifted_board))
        rejected_result = self.command(
            "Supervisor", "resume-blocked", "A", "acceptance",
            "Should reject drifted handoff branch", **resume_env,
        )
        self.assertFalse(rejected_result.ok)
        self.assertEqual(self.task("A")["status"], "blocked")

        # Restore original board and resume via official resume-blocked command.
        self.path.write_text(json.dumps(board))
        self.run_ok(
            "Supervisor", "resume-blocked", "A", "acceptance",
            "Runtime acceptance environment ready after seat rotation", **resume_env,
        )
        after = self.task("A")
        self.assertEqual(after["status"], "acceptance")
        self.assertEqual(after["merge_sha"], merge)
        for key in ("owner", "reviewer", "candidate_sha", "candidate_generation", "candidate_branch",
                    "reviewed_sha", "ci_sha", "ci_status", "merge_sha",
                    "candidate_review_handoff", "acceptance_review_request"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(after["required_acceptance"], ["operational_acceptance_sha", "windows"])
        self.assertFalse(after.get("acceptance_evidence"))
        self.assertFalse(api.acceptance_complete(after))
        updated_board = json.loads(self.path.read_text())
        self.assertEqual([b["status"] for b in updated_board["blockers"] if b["task_id"] == "A"], ["resolved"])
