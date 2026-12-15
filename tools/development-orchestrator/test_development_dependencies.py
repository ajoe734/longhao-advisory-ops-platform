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

from control_plane.domain.dispatch_policy import dependencies_satisfied, dependency_signature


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
