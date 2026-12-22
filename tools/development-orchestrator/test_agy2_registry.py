import importlib.util
import os
import unittest
from pathlib import Path
from unittest import mock


SPEC = importlib.util.spec_from_file_location("ai_status", Path(__file__).parent / "bin" / "ai_status.py")
assert SPEC is not None and SPEC.loader is not None
ai_status = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ai_status)


class SecondAntigravityTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, {"AI_NAME": "Supervisor"}, clear=True))
        self.enterContext(mock.patch.object(ai_status, "append_log"))
        self.state = ai_status.default_state()

    def test_original_aliases_still_select_antigravity(self):
        for alias in ("agy", "AGY", "antigravity", "Antigravity"):
            with self.subTest(alias=alias):
                self.assertEqual(ai_status.get_agent(self.state, alias)["name"], "Antigravity")

    def test_second_lane_has_its_own_branch_and_zero_target_workload(self):
        for alias in ("agy2", " AGY2 ", "Antigravity2", "antigravity2"):
            with self.subTest(alias=alias):
                agent = ai_status.get_agent(self.state, alias)
                self.assertEqual(agent["name"], "Antigravity2")
                self.assertIn("spec-review", agent["capability_lane"])
                self.assertIn("api-implementation", agent["capability_lane"])
                self.assertEqual(agent["branch"], "feat/antigravity2-review")
        self.assertEqual(self.state["workload"]["Antigravity2"], 0)

    def test_each_lane_can_own_work_and_review_the_other_lane(self):
        from control_plane.domain.dispatch_policy import ReadyDispatchPolicy, resolve_dispatch_target

        sha = "a" * 40
        self.enterContext(mock.patch.object(ai_status, "resolve_full_commit_sha", side_effect={sha: sha}.get))
        for task_id, owner, reviewer, expected in (
            ("T1", "agy", "agy2", ("Antigravity", "Antigravity2")),
            ("T2", "agy2", "agy", ("Antigravity2", "Antigravity")),
        ):
            with self.subTest(owner=owner, reviewer=reviewer):
                ai_status.command_assign(self.state, [task_id, owner, reviewer])
                task = ai_status.get_task(self.state, task_id)
                self.assertEqual((task["owner"], task["reviewer"]), expected)
                with mock.patch.dict(
                    os.environ, AI_NAME=owner, CANDIDATE_SHA=sha, CANDIDATE_BRANCH=f"{owner}/test"
                ):
                    ai_status.command_start(self.state, [task_id, "Implement"])
                    ai_status.command_handoff(self.state, [task_id, reviewer, "Ready for review"])
                    with self.assertRaisesRegex(SystemExit, "Only the reviewer"):
                        ai_status.command_approve(self.state, [task_id, "Self-review"])

                ai_status.validate_state(self.state)
                decision = resolve_dispatch_target(task, {task_id: task}, ReadyDispatchPolicy())
                self.assertIsNotNone(decision)
                self.assertEqual(decision.target_agent, task["reviewer"])
                with mock.patch.dict(os.environ, AI_NAME=reviewer, REVIEWED_SHA=sha):
                    ai_status.command_approve(self.state, [task_id, "Reviewed"])
                self.assertEqual(task["status"], "integrating")
                self.assertEqual(task["reviewed_sha"], sha)

    def test_assignment_rejects_self_review_through_alias(self):
        with self.assertRaisesRegex(SystemExit, "Reviewer cannot equal owner"):
            ai_status.command_assign(self.state, ["T1", "agy2", "Antigravity2"])
        self.assertEqual(self.state["tasks"], [])

    def test_unknown_owner_or_reviewer_stays_unregistered(self):
        for owner, reviewer in (("agy3", "agy"), ("agy", "agy3")):
            with self.subTest(owner=owner, reviewer=reviewer):
                with self.assertRaisesRegex(SystemExit, "Unknown agent: agy3"):
                    ai_status.command_assign(self.state, ["T1", owner, reviewer])
        self.assertEqual(self.state["tasks"], [])
