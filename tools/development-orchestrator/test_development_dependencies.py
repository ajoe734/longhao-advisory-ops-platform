import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from datetime import timedelta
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
    development_receipt, parse_timestamp, resolve_dispatch_target, review_allows_current_merge,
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

    def seat_fallback(self, previous, current, *, seat="reviewer", at="2026-12-24T04:00:00Z", **overrides):
        return {
            **dict(
                at=at,
                by="Supervisor",
                seat=seat,
                previous=previous,
                current=current,
                cause="quota",
                candidate_sha=self.source["candidate_sha"],
            ),
            **overrides,
        }

    def test_reopened_source_resumes_after_reviewer_seat_rotation(self):
        self.source["acceptance_review_request"] = self.reopened_request()
        two_hop_chain = [
            self.seat_fallback("Checker", "MidReviewer", at="2026-12-24T04:00:00Z"),
            self.seat_fallback("Writer", "ReplacementOwner", seat="owner", at="2026-12-24T04:30:00Z"),
            self.seat_fallback("MidReviewer", "Replacement", at="2026-12-24T05:00:00Z"),
        ]
        for label, seat_changes in (
            ("reviewer_only", dict(reviewer="Replacement", seat_fallbacks=two_hop_chain)),
            ("owner_and_reviewer", dict(owner="ReplacementOwner", reviewer="Replacement",
                                        seat_fallbacks=two_hop_chain)),
        ):
            with self.subTest(label=label):
                rotated = {**self.source, **seat_changes, "status": "blocked"}
                self.assertFalse(review_allows_current_merge(rotated))
                self.assertTrue(review_allows_current_merge(rotated, allow_reviewer_seat_chain=True))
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
        fallbacks = [self.seat_fallback("Checker", "Replacement", at="2026-12-24T05:00:00Z")]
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
                self.source, reviewer="Replacement", candidate_review_handoff=handoff, seat_fallbacks=fallbacks
            ):
                self.assertFalse(review_allows_current_merge(self.source))
                self.assertFalse(review_allows_current_merge(self.source, allow_reviewer_seat_chain=True))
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
                self.assertFalse(review_allows_current_merge(self.source, allow_reviewer_seat_chain=True))
                self.assertFalse(self.resumable())
                self.assertIsNone(development_receipt(self.source))
                with self.assertRaisesRegex(SystemExit, "Unverified development integration"):
                    self.bind()
        self.assertNotIn("dependency_tracks", self.target)

    def test_reopen_negative_cases_stay_rejected_after_reviewer_seat_rotation(self):
        current = self.source["candidate_sha"]
        valid_chain = [self.seat_fallback("Checker", "Replacement", at="2026-12-24T05:00:00Z")]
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
        with patch.dict(self.source, reviewer="Replacement", seat_fallbacks=valid_chain):
            for request in requests:
                with self.subTest(request=request), patch.dict(self.source, acceptance_review_request=request):
                    self.assertFalse(review_allows_current_merge(self.source))
                    self.assertFalse(review_allows_current_merge(self.source, allow_reviewer_seat_chain=True))
                    self.assertFalse(self.resumable())
                    with self.assertRaisesRegex(SystemExit, "Unverified development integration"):
                        self.bind()
        self.assertNotIn("dependency_tracks", self.target)

    def test_reviewer_seat_chain_positive_and_all_negative_cases(self):
        sha = "a" * 40
        card = dict(
            id="T", status="blocked", owner="Antigravity2", reviewer="Claude2",
            task_class="implementation", candidate_sha=sha, reviewed_sha=sha, ci_sha=sha,
            ci_status="success", merge_sha="b" * 40, candidate_generation="g2", candidate_branch="br",
            required_acceptance=["operational_acceptance_sha", "windows"], acceptance_evidence={},
            candidate_review_handoff=dict(owner="Codex2", reviewer="Antigravity",
                                          candidate_sha=sha, candidate_branch="br", candidate_generation="g2"),
            acceptance_review_request=dict(
                state="reopened", task_id="T", request_id="r", reviewer="Antigravity",
                resolved_by="Antigravity", resolved_at="2026-12-14T13:20:23Z", resolution="x",
                candidate_sha="e" * 40, reviewed_sha="e" * 40, candidate_generation="g1", merge_sha="f" * 40,
            ),
        )

        def entry(prev, curr, **overrides):
            return {
                **dict(at="2026-12-23T18:03:33Z", by="Supervisor", seat="reviewer",
                       previous=prev, current=curr, cause="quota", candidate_sha=sha),
                **overrides,
            }

        owner_hop = entry("Codex2", "Antigravity2", seat="owner")
        hop1 = entry("Antigravity", "Claude", at="2026-12-23T18:03:33Z")
        hop2 = entry("Claude", "Claude2", at="2026-12-24T04:24:26Z")
        waiting_for_hop1 = entry("Antigravity", "Claude", seat="waiting_for", at="2026-12-23T18:03:33Z")
        waiting_for_hop2 = entry("Claude", "Claude2", seat="waiting_for", at="2026-12-24T04:24:26Z")

        # Valid 2-hop chain with leading, interleaved, or trailing owner / waiting_for records.
        for label, chain in (
            ("leading_owner", [owner_hop, hop1, hop2]),
            ("interleaved_owner", [hop1, owner_hop, hop2]),
            ("trailing_owner", [hop1, hop2, owner_hop]),
            ("leading_waiting_for", [waiting_for_hop1, hop1, hop2]),
            ("interleaved_waiting_for", [hop1, waiting_for_hop1, hop2]),
            ("trailing_waiting_for", [hop1, hop2, waiting_for_hop2]),
            ("owner_and_waiting_for", [owner_hop, hop1, waiting_for_hop1, hop2, waiting_for_hop2]),
        ):
            with self.subTest(valid=label):
                candidate = {**card, "seat_fallbacks": chain}
                self.assertFalse(review_allows_current_merge(candidate))
                self.assertTrue(review_allows_current_merge(candidate, allow_reviewer_seat_chain=True))
                identity = merged_acceptance_resume_identity(candidate)
                self.assertIsNotNone(identity)
                self.assertEqual((identity["owner"], identity["reviewer"]), ("Antigravity2", "Claude2"))
                self.assertIsNone(development_receipt({**candidate, "status": "acceptance"}))

        # No historical reopen: rotated reviewer still requires valid chain.
        no_reopen = {k: v for k, v in card.items() if k != "acceptance_review_request"}
        self.assertIsNotNone(merged_acceptance_resume_identity({**no_reopen, "seat_fallbacks": [hop1, hop2]}))
        self.assertIsNone(merged_acceptance_resume_identity(no_reopen))
        self.assertIsNone(merged_acceptance_resume_identity({**no_reopen, "seat_fallbacks": [hop1]}))

        # Self-review stays rejected even with a valid chain.
        for self_owner in ("Claude2", "claude2"):
            with self.subTest(self_owner=self_owner):
                self_card = {**card, "owner": self_owner, "seat_fallbacks": [owner_hop, hop1, hop2]}
                self.assertFalse(review_allows_current_merge(self_card, allow_reviewer_seat_chain=True))
                self.assertIsNone(merged_acceptance_resume_identity(self_card))

        # All 11 cases from Claude 08:42 review plus extra format/time/field negatives.
        negatives = {
            "no_record": None,
            "empty": [],
            "broken": [hop1, entry("Codex", "Claude2", at="2026-12-24T04:24:26Z")],
            "reversed": [hop2, hop1],
            "wrong_candidate": [hop1, {**hop2, "candidate_sha": "c" * 40}],
            "by_worker": [hop1, {**hop2, "by": "Claude2"}],
            "owner_seat": [hop1, {**hop2, "seat": "owner"}],
            "waiting_for_seat": [hop1, {**hop2, "seat": "waiting_for"}],
            "middle_gap_waiting_for": [
                entry("Antigravity", "Codex", at="2026-12-23T18:03:33Z"),
                entry("Codex", "Claude", seat="waiting_for", at="2026-12-23T19:00:00Z"),
                hop2,
            ],
            "middle_gap_owner": [
                entry("Antigravity", "Codex", at="2026-12-23T18:03:33Z"),
                entry("Codex", "Claude", seat="owner", at="2026-12-23T19:00:00Z"),
                hop2,
            ],
            "only_waiting_for_hop": [waiting_for_hop1],
            "owner_and_waiting_for_only": [owner_hop, waiting_for_hop2],
            "waiting_for_trailing_space": [hop1, {**waiting_for_hop1, "seat": "waiting_for "}, hop2],
            "non_str_seat_int": [hop1, {**hop2, "seat": 123}],
            "non_str_seat_none": [hop1, {**hop2, "seat": None}],
            "non_str_seat_list": [hop1, {**hop2, "seat": ["reviewer"]}],
            "missing_by": [hop1, {k: v for k, v in hop2.items() if k != "by"}],
            "bad_time": [hop1, {**hop2, "at": "not-a-time"}],
            "last_not_current": [hop1],
            "malformed_str": "junk",
            "malformed_dict": {},
            "malformed_item_none": [None],
            "malformed_item_str": ["junk"],
            "before_reopen": [entry("Antigravity", "Claude", at="2026-12-14T13:00:00Z"), hop2],
            "equal_to_reopen": [entry("Antigravity", "Claude", at="2026-12-14T13:20:23Z"), hop2],
            "time_out_of_order": [entry("Antigravity", "Claude", at="2026-12-24T05:00:00Z"), hop2],
            "naive_time": [hop1, {**hop2, "at": "2026-12-24T04:24:26"}],
            "unknown_seat": [hop1, {**hop2, "seat": "admin"}],
            "empty_seat": [hop1, {**hop2, "seat": ""}],
            "missing_seat": [hop1, {k: v for k, v in hop2.items() if k != "seat"}],
            "missing_previous": [hop1, {k: v for k, v in hop2.items() if k != "previous"}],
            "missing_current": [hop1, {k: v for k, v in hop2.items() if k != "current"}],
            "missing_candidate_sha": [hop1, {k: v for k, v in hop2.items() if k != "candidate_sha"}],
            "missing_at": [hop1, {k: v for k, v in hop2.items() if k != "at"}],
            "self_loop": [hop1, entry("Claude", "Claude", at="2026-12-24T04:00:00Z"), hop2],
            "empty_cause": [hop1, {**hop2, "cause": "   "}],
            "only_owner_hop": [owner_hop],
        }
        for label, chain in negatives.items():
            with self.subTest(negative=label):
                test_card = dict(card)
                if chain is not None:
                    test_card["seat_fallbacks"] = chain
                self.assertFalse(review_allows_current_merge(test_card, allow_reviewer_seat_chain=True))
                self.assertIsNone(merged_acceptance_resume_identity(test_card))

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
            "seat_fallbacks": [self.seat_fallback("Checker", "Replacement", at="2026-12-24T05:00:00Z")],
        }
        self.assertFalse(review_allows_current_merge(rotated_legacy))
        self.assertFalse(review_allows_current_merge(rotated_legacy, allow_reviewer_seat_chain=True))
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
                    CANDIDATE_CI_STATUS="success", CANDIDATE_FULL_CHECK_STATUS="success", MERGE_SHA=merge,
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
        reopened_at = parse_timestamp(task_a["acceptance_review_request"]["resolved_at"])
        self.assertIsNotNone(reopened_at)
        hop1_at = (reopened_at + timedelta(seconds=60)).isoformat().replace("+00:00", "Z")
        hop2_at = (reopened_at + timedelta(seconds=120)).isoformat().replace("+00:00", "Z")
        sha = task_a["candidate_sha"]

        # Without seat_fallbacks, rotating reviewer must fail closed.
        no_chain_board = json.loads(self.path.read_text())
        no_chain_task = next(t for t in no_chain_board["tasks"] if t["id"] == "A")
        no_chain_task["owner"] = "Antigravity2"
        no_chain_task["reviewer"] = "Codex2"
        self.path.write_text(json.dumps(no_chain_board))
        self.assertIsNone(merged_acceptance_resume_identity(self.task("A")))

        # With non-Supervisor seat_fallbacks, rotating reviewer must still fail closed.
        bad_chain = [
            dict(at=hop1_at, by="Codex2", seat="reviewer", previous="Codex",
                 current="Claude", cause="quota", candidate_sha=sha),
            dict(at=hop2_at, by="Supervisor", seat="reviewer", previous="Claude",
                 current="Codex2", cause="quota", candidate_sha=sha),
        ]
        bad_board = json.loads(self.path.read_text())
        bad_task = next(t for t in bad_board["tasks"] if t["id"] == "A")
        bad_task["seat_fallbacks"] = bad_chain
        self.path.write_text(json.dumps(bad_board))
        self.assertIsNone(merged_acceptance_resume_identity(self.task("A")))

        # Valid 2-hop Supervisor-recorded chain with interleaved owner record.
        valid_chain = [
            dict(at=hop1_at, by="Supervisor", seat="reviewer", previous="Codex",
                 current="Claude", cause="quota", candidate_sha=sha),
            dict(at=hop1_at, by="Supervisor", seat="owner", previous="Claude2",
                 current="Antigravity2", cause="quota", candidate_sha=sha),
            dict(at=hop2_at, by="Supervisor", seat="reviewer", previous="Claude",
                 current="Codex2", cause="quota", candidate_sha=sha),
        ]
        self.path.write_text(json.dumps(board))
        self.run_ok(
            "Supervisor", "assign", "A", "Antigravity2", "Codex2",
            TASK_METADATA_JSON=json.dumps({"seat_fallbacks": valid_chain}),
        )
        board = json.loads(self.path.read_text())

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
                    "candidate_review_handoff", "acceptance_review_request", "seat_fallbacks"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(after["required_acceptance"], ["operational_acceptance_sha", "windows"])
        self.assertFalse(after.get("acceptance_evidence"))
        self.assertFalse(api.acceptance_complete(after))
        updated_board = json.loads(self.path.read_text())
        self.assertEqual([b["status"] for b in updated_board["blockers"] if b["task_id"] == "A"], ["resolved"])

    def test_resume_blocked_restores_acceptance_when_seat_fallbacks_include_waiting_for(self):
        self.deliver(1)
        observed = json.dumps(acceptance_review_snapshot(self.task("A")))
        self.run_ok("Supervisor", "request-acceptance-review", "A", "Interface incomplete", "report.md",
                    ACCEPTANCE_REVIEW_SNAPSHOT_JSON=observed)
        request_id = self.task("A")["acceptance_review_request"]["request_id"]
        self.run_ok("Codex", "reopen", "A", "Deliver the missing interface",
                    ACCEPTANCE_REVIEW_REQUEST_ID=request_id, ACCEPTANCE_REVIEW_SNAPSHOT_JSON=observed)
        merge = self.deliver(2)
        self.run_ok("Claude2", "blocker", "A", "Waiting for runtime acceptance desktop", "Codex")

        board = json.loads(self.path.read_text())
        task_a = next(t for t in board["tasks"] if t["id"] == "A")
        self.assertEqual(task_a["status"], "blocked")
        self.assertEqual(task_a["waiting_for"], "Codex")
        reopened_at = parse_timestamp(task_a["acceptance_review_request"]["resolved_at"])
        self.assertIsNotNone(reopened_at)
        hop_at = (reopened_at + timedelta(seconds=60)).isoformat().replace("+00:00", "Z")
        hop2_at = (reopened_at + timedelta(seconds=120)).isoformat().replace("+00:00", "Z")
        sha = task_a["candidate_sha"]
        fingerprint, count = open_blocker_fingerprint(board["blockers"], "A")
        self.assertEqual(count, 1)
        log_path = self.root / "ai-activity-log.jsonl"
        self.assertTrue(log_path.exists())

        def identity_payload(owner: str, reviewer: str) -> dict:
            return {
                "task_id": "A",
                "owner": owner,
                "reviewer": reviewer,
                "candidate_sha": sha,
                "candidate_generation": task_a["candidate_generation"],
                "candidate_branch": task_a["candidate_branch"],
                "reviewed_sha": sha,
                "ci_sha": sha,
                "ci_status": "success",
                "merge_sha": merge,
                "required_acceptance": ["operational_acceptance_sha", "windows"],
                "recorded_acceptance": [],
            }

        # Negative cases: (A) waiting_for only, and (B) mixed-seat chain where waiting_for
        # tries to bridge the final reviewer hop. Both must fail closed with zero writes to
        # ai-status.json and ai-activity-log.jsonl.
        negative_cases = (
            ("waiting_for_only", "Claude2", "Codex2", [
                dict(at=hop_at, by="Supervisor", seat="waiting_for", previous="Codex",
                     current="Codex2", cause="quota", candidate_sha=sha),
            ]),
            ("mixed_broken_final_hop", "Antigravity2", "Codex2", [
                dict(at=hop_at, by="Supervisor", seat="owner", previous="Claude2",
                     current="Antigravity2", cause="quota", candidate_sha=sha),
                dict(at=hop_at, by="Supervisor", seat="reviewer", previous="Codex",
                     current="Claude", cause="quota", candidate_sha=sha),
                dict(at=hop2_at, by="Supervisor", seat="waiting_for", previous="Claude",
                     current="Codex2", cause="quota", candidate_sha=sha),
            ]),
        )
        for label, owner, reviewer, chain in negative_cases:
            with self.subTest(negative=label):
                self.run_ok(
                    "Supervisor", "assign", "A", owner, reviewer,
                    TASK_METADATA_JSON=json.dumps({"seat_fallbacks": chain}),
                )
                self.assertIsNone(merged_acceptance_resume_identity(self.task("A")))
                board_before_reject = self.path.read_text(encoding="utf-8")
                log_before_reject = log_path.read_text(encoding="utf-8")
                rejected = self.command(
                    "Supervisor", "resume-blocked", "A", "acceptance",
                    f"Should reject {label}",
                    TASK_RESUME_BASIS=MERGED_RUNTIME_ACCEPTANCE_READY,
                    TASK_RESUME_ACCEPTANCE_IDENTITY_JSON=json.dumps(identity_payload(owner, reviewer)),
                    TASK_RESUME_DEPENDS_ON_JSON=json.dumps([]),
                    TASK_RESUME_DEPENDENCY_DONE_STATUSES=json.dumps(["done"]),
                    TASK_RESUME_BLOCKER_FINGERPRINT=fingerprint,
                    TASK_RESUME_OPEN_BLOCKER_COUNT=str(count),
                )
                self.assertFalse(rejected.ok)
                self.assertIn("independently reviewed, same-SHA green and merged candidate", rejected.error)
                self.assertEqual(self.task("A")["status"], "blocked")
                self.assertEqual(self.path.read_text(encoding="utf-8"), board_before_reject)
                self.assertEqual(log_path.read_text(encoding="utf-8"), log_before_reject)

        # Positive case: mixed owner + reviewer + waiting_for across 2 valid reviewer hops.
        mixed_valid_chain = [
            dict(at=hop_at, by="Supervisor", seat="owner", previous="Claude2",
                 current="Antigravity2", cause="quota", candidate_sha=sha),
            dict(at=hop_at, by="Supervisor", seat="reviewer", previous="Codex",
                 current="Claude", cause="quota", candidate_sha=sha),
            dict(at=hop_at, by="Supervisor", seat="waiting_for", previous="Codex",
                 current="Claude", cause="quota", candidate_sha=sha),
            dict(at=hop2_at, by="Supervisor", seat="reviewer", previous="Claude",
                 current="Codex2", cause="quota", candidate_sha=sha),
            dict(at=hop2_at, by="Supervisor", seat="waiting_for", previous="Claude",
                 current="Codex2", cause="quota", candidate_sha=sha),
        ]
        self.run_ok(
            "Supervisor", "assign", "A", "Antigravity2", "Codex2",
            TASK_METADATA_JSON=json.dumps({"seat_fallbacks": mixed_valid_chain}),
        )
        before = self.task("A")
        identity = merged_acceptance_resume_identity(before)
        self.assertIsNotNone(identity)
        self.assertIsNone(development_receipt({**before, "status": "acceptance"}))
        log_lines_before = log_path.read_text(encoding="utf-8").splitlines()
        self.run_ok(
            "Supervisor", "resume-blocked", "A", "acceptance",
            "Runtime acceptance environment ready after owner, reviewer and waiting_for rotation",
            TASK_RESUME_BASIS=MERGED_RUNTIME_ACCEPTANCE_READY,
            TASK_RESUME_ACCEPTANCE_IDENTITY_JSON=json.dumps(identity),
            TASK_RESUME_DEPENDS_ON_JSON=json.dumps([]),
            TASK_RESUME_DEPENDENCY_DONE_STATUSES=json.dumps(["done"]),
            TASK_RESUME_BLOCKER_FINGERPRINT=fingerprint,
            TASK_RESUME_OPEN_BLOCKER_COUNT=str(count),
        )
        after = self.task("A")
        self.assertEqual(after["status"], "acceptance")
        self.assertEqual(after["merge_sha"], merge)
        for key in ("owner", "reviewer", "candidate_sha", "candidate_generation", "candidate_branch",
                    "reviewed_sha", "ci_sha", "ci_status", "merge_sha",
                    "candidate_review_handoff", "acceptance_review_request", "seat_fallbacks"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(after["required_acceptance"], ["operational_acceptance_sha", "windows"])
        self.assertFalse(after.get("acceptance_evidence"))
        self.assertFalse(api.acceptance_complete(after))
        updated_board = json.loads(self.path.read_text())
        self.assertEqual([b["status"] for b in updated_board["blockers"] if b["task_id"] == "A"], ["resolved"])
        log_lines_after = log_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(log_lines_after), len(log_lines_before) + 1)
        resumed_event = json.loads(log_lines_after[-1])
        self.assertEqual(resumed_event["type"], "blocked_task_resumed")
        self.assertEqual(resumed_event["resume_status"], "acceptance")
        self.assertEqual(resumed_event["merge_sha"], merge)
