import importlib.util
import os
import unittest
from pathlib import Path
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "track_status", Path(__file__).resolve().parent / "bin/ai_status.py"
)
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)

from control_plane.domain.dispatch_policy import (
    DispatchReason, ReadyDispatchPolicy, dependencies_satisfied, dependency_signature, resolve_dispatch_target,
)


class DevelopmentDependencyTests(unittest.TestCase):
    def setUp(self):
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
