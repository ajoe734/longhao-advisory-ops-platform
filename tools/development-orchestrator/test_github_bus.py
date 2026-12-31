#!/usr/bin/env python3
from __future__ import annotations

import contextlib
import copy
import itertools
import json
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import quote

import github_bus
from control_plane.domain.dispatch_policy import ReadyDispatchPolicy, resolve_dispatch_target
from control_plane.usecases.task_board_commands import run_task_board_command
from github_command_parser import GitHubCommand
from orchestrator_test_support import DispatchEnvironmentIsolation

_REAL_RUN_GH = github_bus.run_gh

PASSED_RUN = {"status": "success", "url": "https://github.com/ajoe734/pantheon/actions/runs/99", "detail": ""}
PASSED_CHECKS = {"ci_status": "success", "ci_run_url": PASSED_RUN["url"], "detail": "",
                 "quick": PASSED_RUN, "full": PASSED_RUN}


class BoundCandidatePRReadinessTests(unittest.TestCase):
    """Exercise real upsert/observation code; double only GitHub and log I/O."""

    REPO = "ajoe734/longhao-advisory-ops-platform"
    CASES = (
        (
            "PAX-FARE-COPY-20261015", 2724,
            "a06e2010bbee0fda55f449250bb2159a8ab2b2de",
            "codex/pax-fare-copy-20261015-delivery-r2-20261016",
        ),
        (
            "TENANT-RULES-SLA-WEBHOOK-DURABLE-FLOW-20261015", 2708,
            "3f4a0218380d5384611fd950b342f7c4798a5c33",
            "codex/tenant-rules-sla-webhook-durable-flow-20261015-delivery-r4-20261015",
        ),
    )

    def setUp(self) -> None:
        self.config = {"github_bus": {"default_branch": "dev"}}
        self.calls = []
        self.failure = None
        self.gh = self.enterContext(mock.patch.object(github_bus, "run_gh", side_effect=self.github))
        self.enterContext(mock.patch.object(github_bus, "write_activity_log"))
        self.metadata = self.enterContext(mock.patch.object(github_bus, "sync_optional_pr_metadata"))
        self.board = self.enterContext(mock.patch.object(github_bus, "run_ai_status"))
        self.configure_case(self.CASES[0])

    def configure_case(self, case, cache="cold", draft=True) -> None:
        task_id, self.number, sha, branch = case
        self.task = {
            "id": task_id, "title": "Original candidate", "status": "integrating",
            "owner": "Codex", "reviewer": "Claude2", "mutates_canonical": True,
            "candidate_sha": sha, "candidate_branch": branch,
            "pr_url": f"https://github.com/{self.REPO}/pull/{self.number}",
        }
        self.bound = {
            "number": self.number, "url": self.task["pr_url"],
            "branch": branch, "head_sha": sha, "state": "bound",
        }
        self.observation = {
            "url": self.task["pr_url"], "state": "OPEN", "isDraft": draft,
            "headRefName": branch, "headRefOid": sha, "statusCheckRollup": [],
        }
        self.state = {"tasks": {}}
        entry = github_bus.task_bus_entry(self.state, task_id)
        if cache == "warm":
            entry["review_pr"] = copy.deepcopy(self.bound)
        elif cache == "stale":
            entry["review_pr"] = {
                "number": 1404, "url": f"https://github.com/{self.REPO}/pull/1404",
                "branch": "codex/older-candidate", "head_sha": "b" * 40, "state": "open",
            }
            entry["last_review_hash"] = "preserved stale metadata"
        self.calls.clear()

    def github(self, args):
        self.calls.append(args)
        if args == self.view_argv():
            if self.failure == "observe":
                raise github_bus.GitHubBusOffline("observation unavailable")
            return subprocess.CompletedProcess(["gh", *args], 0, json.dumps(self.observation), "")
        if args == self.ready_argv():
            if self.failure == "ready":
                raise github_bus.GitHubBusError("ready failed")
            self.observation["isDraft"] = False
            return subprocess.CompletedProcess(["gh", *args], 0, "", "")
        self.fail(f"Unexpected GitHub create/edit/search/alternate call: {args}")

    def view_argv(self):
        return [
            "pr", "view", str(self.number), "--repo", self.REPO, "--json",
            "url,state,isDraft,headRefName,headRefOid,mergeStateStatus,mergeCommit,statusCheckRollup",
        ]

    def ready_argv(self):
        return ["pr", "ready", str(self.number), "--repo", self.REPO]

    def upsert(self):
        status = {"tasks": [self.task], "agents": [{"name": "Codex", "branch": "codex/stale"}]}
        original = copy.deepcopy(status)
        result = github_bus.upsert_review_pr(self.config, self.state, status, self.REPO, self.task)
        self.assertEqual(status, original)
        self.metadata.assert_not_called()
        self.board.assert_not_called()
        return result

    def test_sealed_real_four_cases_observe_and_ready_bound_candidate(self) -> None:
        # The two sealed identities, each with cold and actual identical bound cache.
        for case in self.CASES:
            for cache in ("cold", "warm"):
                with self.subTest(task=case[0], cache=cache):
                    self.configure_case(case, cache)
                    self.assertTrue(self.upsert())
                    self.assertEqual(self.calls, [self.view_argv(), self.ready_argv()])
                    self.assertEqual(self.state["tasks"][case[0]]["review_pr"], self.bound)
                    # A fresh observation on the next tick proves no redundant ready.
                    self.assertFalse(self.upsert())
                    self.assertEqual(self.calls, [self.view_argv(), self.ready_argv(), self.view_argv()])

    def test_already_ready_is_observed_without_mutation_even_with_identical_cache(self) -> None:
        for cache in ("cold", "warm"):
            with self.subTest(cache=cache):
                self.configure_case(self.CASES[0], cache, draft=False)
                self.assertEqual(self.upsert(), cache == "cold")
                self.assertFalse(self.upsert())
                self.assertEqual(self.calls, [self.view_argv(), self.view_argv()])
                self.assertEqual(self.state["tasks"][self.task["id"]]["review_pr"], self.bound)

    def test_bound_handoff_wins_over_stale_cached_pr(self) -> None:
        self.configure_case(self.CASES[0], "stale")
        self.assertTrue(self.upsert())
        self.assertEqual(self.calls, [self.view_argv(), self.ready_argv()])
        entry = self.state["tasks"][self.task["id"]]
        self.assertEqual(entry["review_pr"], self.bound)
        self.assertEqual(entry["last_review_hash"], "preserved stale metadata")

    def test_drift_closed_or_untrustworthy_observation_defers_and_preserves_cache(self) -> None:
        overrides = (
            {"headRefOid": "b" * 40}, {"headRefOid": ""},
            {"headRefName": "codex/other"}, {"headRefName": ""},
            {"state": "CLOSED"}, {"state": "MERGED"}, {"state": ""},
            {"isDraft": "true"}, {"isDraft": None}, {"isDraft": 1},
        )
        for cache in ("cold", "warm", "stale"):
            for override in overrides:
                with self.subTest(cache=cache, override=override):
                    self.configure_case(self.CASES[0], cache)
                    self.observation.update(override)
                    before = copy.deepcopy(self.state)
                    self.assertFalse(self.upsert())
                    self.assertEqual(self.calls, [self.view_argv()])
                    self.assertEqual(self.state, before)

    def test_missing_or_noncanonical_locked_candidate_never_falls_back_to_other_pr(self) -> None:
        overrides = (
            {"candidate_sha": None}, {"candidate_sha": ""},
            {"candidate_sha": "not_applicable"}, {"candidate_sha": "abc123"},
            {"candidate_sha": "z" * 40}, {"candidate_branch": None},
            {"candidate_branch": ""}, {"candidate_branch": "not_applicable"},
            {"mutates_canonical": False},
        )
        for cache in ("cold", "warm", "stale"):
            for override in overrides:
                with self.subTest(cache=cache, override=override):
                    self.configure_case(self.CASES[0], cache)
                    self.task.update(override)
                    before = copy.deepcopy(self.state)
                    self.assertFalse(self.upsert())
                    self.assertEqual(self.calls, [])
                    self.assertEqual(self.state, before)

    def test_observation_and_ready_failures_preserve_metadata_and_retry_normally(self) -> None:
        for cache in ("cold", "warm", "stale"):
            for failure in ("observe", "ready", "bad_payload"):
                with self.subTest(cache=cache, failure=failure):
                    self.configure_case(self.CASES[0], cache)
                    self.failure = failure
                    if failure == "bad_payload":
                        self.observation = []
                    before = copy.deepcopy(self.state)
                    original_task = copy.deepcopy(self.task)
                    with self.assertRaises(github_bus.GitHubBusError):
                        self.upsert()
                    expected = [self.view_argv()]
                    if failure == "ready":
                        expected.append(self.ready_argv())
                    self.assertEqual(self.calls, expected)
                    self.assertEqual(self.state, before)
                    self.assertEqual(self.task, original_task)
                    self.board.assert_not_called()
                    self.metadata.assert_not_called()
                    # Failure is not cached as success; ordinary next call retries.
                    self.failure = None
                    self.observation = {
                        "state": "OPEN", "isDraft": True,
                        "headRefOid": self.task["candidate_sha"],
                        "headRefName": self.task["candidate_branch"],
                    }
                    self.assertTrue(self.upsert())
                    self.assertEqual(self.calls, expected + [self.view_argv(), self.ready_argv()])


class GitHubBusCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = {
            "github_bus": {
                "reviewers": {
                    "Claude": ["ajoe734"],
                    "Codex": ["ajoe734"],
                }
            }
        }
        self.bus_state = {"tasks": {}}

    def test_pr_head_drift_never_replaces_a_handoff_candidate(self) -> None:
        task = {"id": "DRIFT-001", "status": "review", "candidate_sha": "reviewed-sha", "candidate_branch": "claude/drift"}
        with (
            mock.patch.object(github_bus, "candidate_pr_for_task", return_value=77),
            mock.patch.object(github_bus, "candidate_pr_observation", return_value={"headRefOid": "later-wip-sha", "headRefName": "claude/drift"}),
            mock.patch.object(github_bus, "run_ai_status") as reconcile,
            mock.patch.object(github_bus, "write_activity_log") as activity_log,
        ):
            changed = github_bus.reconcile_candidate_lifecycle(self.config, self.bus_state, {"tasks": [task]}, "ajoe734/pantheon")

        self.assertTrue(changed)
        reconcile.assert_not_called()
        self.assertEqual(
            self.bus_state["tasks"]["DRIFT-001"]["candidate_head_mismatch"],
            {"candidate_sha": "reviewed-sha", "head_sha": "later-wip-sha", "pr": 77},
        )
        self.assertEqual(activity_log.call_args.args[1]["type"], "github_candidate_head_mismatch")

    def test_a_matching_head_clears_a_stale_drift_marker(self) -> None:
        task = {"id": "DRIFT-002", "status": "review", "candidate_sha": "reviewed-sha", "candidate_branch": "claude/drift"}
        self.bus_state["tasks"]["DRIFT-002"] = {"candidate_head_mismatch": {"candidate_sha": "reviewed-sha", "head_sha": "old", "pr": 77}}
        observation = {"headRefOid": "reviewed-sha", "headRefName": "claude/drift", "state": "OPEN", "mergeStateStatus": "CLEAN", "mergeCommit": None, "statusCheckRollup": []}
        with (
            mock.patch.object(github_bus, "candidate_pr_for_task", return_value=77),
            mock.patch.object(github_bus, "candidate_pr_observation", return_value=observation),
            mock.patch.object(github_bus, "run_ai_status"),
            mock.patch.object(github_bus, "write_activity_log"),
        ):
            github_bus.reconcile_candidate_lifecycle(self.config, self.bus_state, {"tasks": [task]}, "ajoe734/pantheon")

        self.assertNotIn("candidate_head_mismatch", self.bus_state["tasks"]["DRIFT-002"])

    def test_apply_bus_command_review_approve_uses_reviewer_actor(self) -> None:
        status = {
            "tasks": [
                {
                    "id": "LIN-001",
                    "status": "review",
                    "owner": "Codex",
                    "reviewer": "Claude",
                    "candidate_sha": "abc123",
                    "candidate_branch": "feature/lin-001",
                    "next": "ready for review",
                }
            ]
        }
        command = GitHubCommand(verb="approve", target="LIN-001", raw="/approve LIN-001")

        with (
            mock.patch.object(github_bus, "run_ai_status") as run_ai_status,
            mock.patch.object(github_bus, "write_activity_log"),
        ):
            changed, reply = github_bus.apply_bus_command(
                self.config,
                self.bus_state,
                status,
                "ajoe734/pantheon",
                command,
                "ajoe734",
                issue_number=4,
            )

        self.assertTrue(changed)
        self.assertEqual(reply, "Applied `/approve` to `LIN-001`.")
        run_ai_status.assert_called_once_with(
            self.config,
            "approve",
            "LIN-001",
            "GitHub approval bus approved via issue #4 by @ajoe734.",
            actor="Claude",
            extra_env={"REVIEWED_SHA": "abc123"},
        )

    def test_poll_pr_reviews_approved_uses_reviewer_approval(self) -> None:
        status = {
            "tasks": [
                {
                    "id": "LIN-001",
                    "status": "review",
                    "owner": "Codex",
                    "reviewer": "Claude",
                    "candidate_sha": "abc123",
                    "candidate_branch": "feature/lin-001",
                    "next": "ready for review",
                }
            ]
        }
        bus_state = {
            "processed_review_ids": [],
            "tasks": {
                "LIN-001": {
                    "review_pr": {"number": 12},
                }
            },
        }

        with (
            mock.patch.object(
                github_bus,
                "gh_json",
                return_value=[
                    {
                        "id": 999,
                        "state": "APPROVED",
                        "body": "looks good",
                        "user": {"login": "ajoe734"},
                        "commit_id": "abc123",
                    }
                ],
            ),
            mock.patch.object(github_bus, "run_ai_status") as run_ai_status,
            mock.patch.object(github_bus, "write_activity_log") as write_activity_log,
        ):
            changed = github_bus.poll_pr_reviews(self.config, bus_state, status, "ajoe734/pantheon")

        self.assertTrue(changed)
        run_ai_status.assert_called_once_with(
            self.config,
            "approve",
            "LIN-001",
            "GitHub PR approved via PR #12 by @ajoe734.",
            actor="Claude",
            extra_env={"REVIEWED_SHA": "abc123"},
        )
        self.assertEqual(bus_state["processed_review_ids"], ["review:999"])
        write_activity_log.assert_called_once()

    def test_poll_pr_reviews_only_polls_tasks_inside_the_candidate_lifecycle(self) -> None:
        """147 done tasks' PRs were polled serially every sync -- a 104s stall per tick."""
        status = {
            "tasks": [
                {"id": "DONE-001", "status": "done", "reviewer": "Claude"},
                {"id": "BLOCKED-001", "status": "blocked", "reviewer": "Claude"},
                {"id": "TODO-001", "status": "todo", "reviewer": "Claude"},
                {"id": "LIVE-001", "status": "review", "reviewer": "Claude", "candidate_sha": "abc123"},
                {"id": "LIVE-002", "status": "integrating", "reviewer": "Claude", "candidate_sha": "def456"},
            ]
        }
        bus_state = {
            "processed_review_ids": [],
            "tasks": {tid: {"review_pr": {"number": n}} for tid, n in
                      (("DONE-001", 1), ("BLOCKED-001", 2), ("TODO-001", 3), ("LIVE-001", 4), ("LIVE-002", 5))},
        }
        with (
            mock.patch.object(github_bus, "gh_json", return_value=[]) as gh_json,
            mock.patch.object(github_bus, "run_ai_status"),
            mock.patch.object(github_bus, "write_activity_log"),
        ):
            github_bus.poll_pr_reviews(self.config, bus_state, status, "ajoe734/pantheon")

        polled = sorted(call.args[0][1] for call in gh_json.call_args_list)
        self.assertEqual(
            polled,
            ["repos/ajoe734/pantheon/pulls/4/reviews?per_page=100", "repos/ajoe734/pantheon/pulls/5/reviews?per_page=100"],
        )

    def test_poll_issue_comments_asks_github_only_for_comments_since_the_previous_sync(self) -> None:
        """16 open tasks' issue threads were re-read in full every sync, ~2s each, inside the tick."""
        status = {"tasks": [{"id": "BLOCKED-001", "status": "blocked"}]}
        bus_state = {
            "processed_comment_ids": [],
            "last_sync_at": "2026-09-22T05:30:00Z",
            "tasks": {"BLOCKED-001": {"ops_issue": {"number": 8}}},
        }
        with mock.patch.object(github_bus, "gh_json", return_value=[]) as gh_json:
            github_bus.poll_issue_comments(self.config, bus_state, status, "ajoe734/pantheon")

        self.assertEqual(
            [call.args[0][1] for call in gh_json.call_args_list],
            ["repos/ajoe734/pantheon/issues/8/comments?per_page=100&since=2026-09-22T05:20:00Z"],
        )

    def test_the_first_sync_reads_every_comment(self) -> None:
        status = {"tasks": [{"id": "BLOCKED-001", "status": "blocked"}]}
        bus_state = {"processed_comment_ids": [], "tasks": {"BLOCKED-001": {"ops_issue": {"number": 8}}}}
        with mock.patch.object(github_bus, "gh_json", return_value=[]) as gh_json:
            github_bus.poll_issue_comments(self.config, bus_state, status, "ajoe734/pantheon")

        self.assertEqual([call.args[0][1] for call in gh_json.call_args_list],
                         ["repos/ajoe734/pantheon/issues/8/comments?per_page=100"])

    def test_poll_issue_comments_skips_done_tasks(self) -> None:
        status = {
            "tasks": [
                {"id": "DONE-001", "status": "done"},
                {"id": "BLOCKED-001", "status": "blocked"},
            ]
        }
        bus_state = {
            "processed_comment_ids": [],
            "tasks": {"DONE-001": {"ops_issue": {"number": 7}}, "BLOCKED-001": {"ops_issue": {"number": 8}}},
        }
        with mock.patch.object(github_bus, "gh_json", return_value=[]) as gh_json:
            github_bus.poll_issue_comments(self.config, bus_state, status, "ajoe734/pantheon")

        self.assertEqual([call.args[0][1] for call in gh_json.call_args_list],
                         ["repos/ajoe734/pantheon/issues/8/comments?per_page=100"])

    def test_run_ai_status_uses_in_process_task_board_gateway(self) -> None:
        result = mock.Mock(ok=True, error="")
        with mock.patch.object(
            github_bus, "run_task_board_command", return_value=result
        ) as gateway:
            github_bus.run_ai_status(
                self.config,
                "reconcile-candidate",
                "LIN-001",
                "Reconciled",
                actor="Supervisor",
                extra_env={"CANDIDATE_HEAD_SHA": "abc123"},
            )

        gateway.assert_called_once_with(
            self.config,
            "reconcile-candidate",
            ["LIN-001", "Reconciled"],
            environ={"AI_NAME": "Supervisor", "CANDIDATE_HEAD_SHA": "abc123"},
        )

    def test_upsert_review_pr_creates_core_pr_before_optional_metadata(self) -> None:
        config = {
            "github_bus": {
                "default_branch": "dev",
                "auto_request_reviewers": True,
                "reviewers": {"Claude": ["ajoe734"]},
                "labels": {"review": ["pantheon-bus", "pantheon-review"]},
                "templates": {"review_pr": "tools/development-orchestrator/templates/github_review_pr.md"},
            }
        }
        bus_state = {"tasks": {}}
        status = {
            "agents": [{"name": "Codex", "branch": "feature/lin-001"}],
            "tasks": [],
        }
        task = {
            "id": "LIN-001",
            "title": "Lineage task",
            "summary_zh": "review me",
            "status": "review",
            "owner": "Codex",
            "reviewer": "Claude",
            "depends_on": [],
            "artifacts": ["foo.md"],
            "next": "ready for review",
            "candidate_sha": "abc123",
            "candidate_branch": "feature/lin-001",
        }

        with (
            mock.patch.object(github_bus, "branch_exists", return_value=True),
            mock.patch.object(github_bus, "branch_has_diff", return_value=True),
            mock.patch.object(github_bus, "find_existing_pr", return_value=None),
            mock.patch.object(github_bus, "build_template_body", return_value="body\n"),
            mock.patch.object(
                github_bus,
                "run_gh",
                return_value=subprocess.CompletedProcess(
                    ["gh"],
                    0,
                    "https://github.com/ajoe734/pantheon/pull/12\n",
                    "",
                ),
            ) as run_gh,
            mock.patch.object(github_bus, "write_activity_log"),
            mock.patch.object(github_bus, "candidate_pr_observation", return_value={"isDraft": True}),
        ):
            changed = github_bus.upsert_review_pr(config, bus_state, status, "ajoe734/pantheon", task)

        self.assertTrue(changed)
        self.assertEqual(run_gh.call_count, 3)
        args = run_gh.call_args_list[0].args[0]
        self.assertNotIn("--label", args)
        self.assertNotIn("--add-label", args)
        self.assertNotIn("--reviewer", args)
        self.assertIn("--draft", args)
        metadata_args = run_gh.call_args_list[1].args[0]
        self.assertIn("--add-label", metadata_args)
        self.assertIn("--add-reviewer", metadata_args)
        self.assertEqual(run_gh.call_args_list[2].args[0][:3], ["pr", "ready", "12"])

    def test_find_existing_pr_uses_exact_head_and_base(self) -> None:
        with mock.patch.object(github_bus, "gh_json", return_value=[]) as gh_json:
            found = github_bus.find_existing_pr(
                "ajoe734/pantheon", "feature/lin-001", "dev"
            )

        self.assertIsNone(found)
        args = gh_json.call_args.args[0]
        self.assertEqual(args[args.index("--head") + 1], "feature/lin-001")
        self.assertEqual(args[args.index("--base") + 1], "dev")
        self.assertNotIn("--search", args)

    def test_upsert_review_pr_adopts_existing_branch_pr_with_any_title(self) -> None:
        config = {
            "github_bus": {
                "default_branch": "dev",
                "auto_request_reviewers": False,
                "templates": {
                    "review_pr": "tools/development-orchestrator/templates/github_review_pr.md"
                },
            }
        }
        task = {
            "id": "LIN-001",
            "title": "Lineage task",
            "status": "integrating",
            "owner": "Codex",
            "reviewer": "Claude",
            "candidate_sha": "abc123",
            "candidate_branch": "feature/lin-001",
        }
        bus_state = {"tasks": {}}
        with (
            mock.patch.object(github_bus, "branch_has_diff", return_value=True),
            mock.patch.object(github_bus, "build_template_body", return_value="body\n"),
            mock.patch.object(
                github_bus,
                "find_existing_pr",
                return_value={
                    "number": 1393,
                    "url": "https://github.com/ajoe734/pantheon/pull/1393",
                    "title": "Release candidate",
                    "headRefOid": "abc123",
                },
            ) as find_existing,
            mock.patch.object(github_bus, "run_gh") as run_gh,
            mock.patch.object(
                github_bus, "candidate_pr_observation", return_value={"isDraft": False}
            ),
            mock.patch.object(github_bus, "write_activity_log"),
        ):
            changed = github_bus.upsert_review_pr(
                config, bus_state, {"tasks": [task]}, "ajoe734/pantheon", task
            )

        self.assertTrue(changed)
        find_existing.assert_called_once_with(
            "ajoe734/pantheon", "feature/lin-001", "dev"
        )
        self.assertEqual(bus_state["tasks"]["LIN-001"]["review_pr"]["number"], 1393)
        self.assertEqual(run_gh.call_count, 1)

    def test_optional_pr_metadata_failure_does_not_fail_lifecycle(self) -> None:
        config = {
            "github_bus": {
                "auto_request_reviewers": False,
            }
        }
        with (
            mock.patch.object(
                github_bus, "run_gh", side_effect=github_bus.GitHubBusError("label missing")
            ),
            mock.patch.object(github_bus, "write_activity_log") as write_activity_log,
        ):
            github_bus.sync_optional_pr_metadata(
                config,
                "ajoe734/pantheon",
                {"id": "LIN-001"},
                12,
                ["pantheon-bus"],
            )

        write_activity_log.assert_called_once()

    def test_upsert_ops_issue_creates_core_issue_before_optional_labels(self) -> None:
        config = {
            "github_bus": {
                "labels": {"ops": ["pantheon-bus", "pantheon-blocked"]},
                "templates": {
                    "ops_issue": "tools/development-orchestrator/templates/github_ops_issue.md"
                },
            }
        }
        bus_state = {"tasks": {}}
        task = {
            "id": "LIN-001",
            "title": "Blocked lineage task",
            "status": "blocked",
            "owner": "Codex",
            "reviewer": "Claude",
        }

        def run_gh(args: list[str]) -> subprocess.CompletedProcess[str]:
            if args[:2] == ["issue", "create"]:
                return subprocess.CompletedProcess(
                    ["gh"],
                    0,
                    "https://github.com/ajoe734/pantheon/issues/44\n",
                    "",
                )
            raise github_bus.GitHubBusError("label missing")

        with (
            mock.patch.object(github_bus, "find_existing_issue", return_value=None),
            mock.patch.object(github_bus, "build_template_body", return_value="body\n"),
            mock.patch.object(github_bus, "run_gh", side_effect=run_gh) as run_gh_mock,
            mock.patch.object(github_bus, "write_activity_log") as write_activity_log,
        ):
            changed = github_bus.upsert_ops_issue(
                config,
                bus_state,
                "ajoe734/pantheon",
                task,
                "blocked",
                "details",
            )

        self.assertTrue(changed)
        self.assertEqual(run_gh_mock.call_count, 2)
        create_args = run_gh_mock.call_args_list[0].args[0]
        self.assertNotIn("--label", create_args)
        self.assertNotIn("--add-label", create_args)
        metadata_args = run_gh_mock.call_args_list[1].args[0]
        self.assertIn("--add-label", metadata_args)
        self.assertEqual(bus_state["tasks"]["LIN-001"]["ops_issue"]["number"], 44)
        self.assertEqual(
            [call.args[1]["type"] for call in write_activity_log.call_args_list],
            ["github_ops_issue_metadata_failed", "github_ops_issue_synced"],
        )

    def test_upsert_review_pr_skips_support_only_task(self) -> None:
        task = {
            "id": "LIN-001-SIDECAR-REVIEW",
            "title": "Support review",
            "status": "review",
            "candidate_sha": "not_applicable",
        }
        with (
            mock.patch.object(github_bus, "run_gh") as run_gh,
            mock.patch.object(github_bus, "write_activity_log"),
        ):
            changed = github_bus.upsert_review_pr(
                self.config,
                self.bus_state,
                {"tasks": [task]},
                "ajoe734/pantheon",
                task,
            )

        self.assertTrue(changed)
        run_gh.assert_not_called()
        self.assertEqual(self.bus_state["tasks"][task["id"]]["review_pr"]["state"], "skipped_no_candidate")

    def test_sync_outbound_opens_pr_after_fast_review_reaches_integrating(self) -> None:
        task = {
            "id": "LIN-001",
            "status": "integrating",
            "candidate_sha": "abc123",
            "candidate_branch": "feature/lin-001",
        }
        status = {"tasks": [task], "blockers": []}

        with mock.patch.object(github_bus, "upsert_review_pr", return_value=True) as upsert:
            changed = github_bus.sync_outbound(
                self.config,
                self.bus_state,
                status,
                {},
                "ajoe734/pantheon",
            )

        self.assertTrue(changed)
        upsert.assert_called_once_with(
            self.config,
            self.bus_state,
            status,
            "ajoe734/pantheon",
            task,
        )

    def test_candidate_ci_status_requires_all_checks_to_complete(self) -> None:
        running, _ = github_bus.candidate_ci_status(
            {
                "state": "OPEN",
                "mergeStateStatus": "CLEAN",
                "statusCheckRollup": [{"status": "IN_PROGRESS", "conclusion": None}],
            }
        )
        failed, _ = github_bus.candidate_ci_status(
            {
                "state": "OPEN",
                "mergeStateStatus": "CLEAN",
                "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "FAILURE"}],
            }
        )
        successful, _ = github_bus.candidate_ci_status(
            {
                "state": "OPEN",
                "mergeStateStatus": "CLEAN",
                "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS"}],
            }
        )

        self.assertEqual(running, "running")
        self.assertEqual(failed, "failure")
        self.assertEqual(successful, "success")

    def test_candidate_ci_status_ignores_a_cancelled_run_superseded_by_a_rerun(self) -> None:
        # A concurrency-group rerun cancels the older run for the same job
        # name but GitHub keeps both entries in statusCheckRollup. Only the
        # most recently started entry per name should decide the outcome.
        status, _ = github_bus.candidate_ci_status(
            {
                "state": "OPEN",
                "mergeStateStatus": "CLEAN",
                "statusCheckRollup": [
                    {
                        "workflowName": "CI",
                        "name": "Smoke acceptance",
                        "status": "COMPLETED",
                        "conclusion": "CANCELLED",
                        "startedAt": "2026-08-23T05:19:49Z",
                    },
                    {
                        "workflowName": "CI",
                        "name": "Smoke acceptance",
                        "status": "COMPLETED",
                        "conclusion": "SUCCESS",
                        "startedAt": "2026-08-23T05:20:16Z",
                    },
                ],
            }
        )

        self.assertEqual(status, "success")

    def test_candidate_ci_status_still_fails_when_the_latest_run_failed(self) -> None:
        status, _ = github_bus.candidate_ci_status(
            {
                "state": "OPEN",
                "mergeStateStatus": "CLEAN",
                "statusCheckRollup": [
                    {
                        "workflowName": "CI",
                        "name": "unit",
                        "status": "COMPLETED",
                        "conclusion": "SUCCESS",
                        "startedAt": "2026-08-23T05:19:49Z",
                    },
                    {
                        "workflowName": "CI",
                        "name": "unit",
                        "status": "COMPLETED",
                        "conclusion": "FAILURE",
                        "startedAt": "2026-08-23T05:20:16Z",
                    },
                ],
            }
        )

        self.assertEqual(status, "failure")

    def test_reconcile_skips_an_unchanged_same_sha_observation(self) -> None:
        task = {
            "id": "LIN-001",
            "status": "integrating",
            "candidate_sha": "abc123",
            "candidate_branch": "feature/lin-001",
            "ci_sha": "abc123",
            "ci_status": "success",
            "pr_url": "https://github.com/ajoe734/pantheon/pull/12",
            "ci_run_url": "https://github.com/ajoe734/pantheon/actions/runs/99",
            "quick_check_status": "success",
            "full_check_status": "success",
            "full_check_run_url": "https://github.com/ajoe734/pantheon/actions/runs/99",
            "merge_sha": "",
        }
        bus_state = {"tasks": {"LIN-001": {"review_pr": {"number": 12}}}}
        observation = {
            "url": task["pr_url"],
            "state": "OPEN",
            "headRefName": task["candidate_branch"],
            "headRefOid": task["candidate_sha"],
            "mergeStateStatus": "CLEAN",
            "mergeCommit": None,
            "statusCheckRollup": [
                {
                    "status": "COMPLETED",
                    "conclusion": "SUCCESS",
                    "detailsUrl": task["ci_run_url"],
                }
            ],
        }
        with (
            mock.patch.object(github_bus, "candidate_pr_observation", return_value=observation),
            mock.patch.object(github_bus, "candidate_check_status", return_value=PASSED_CHECKS),
            mock.patch.object(github_bus, "run_ai_status") as run_ai_status,
        ):
            changed = github_bus.reconcile_candidate_lifecycle(
                self.config, bus_state, {"tasks": [task]}, "ajoe734/pantheon"
            )

        self.assertFalse(changed)
        run_ai_status.assert_not_called()

    def test_candidate_pr_prefers_handoff_bound_pr_over_stale_cache(self) -> None:
        task = {
            "id": "LIN-001",
            "candidate_sha": "new-sha",
            "candidate_branch": "codex/lin-001-clean",
            "pr_url": "https://github.com/ajoe734/pantheon/pull/1419",
        }
        bus_state = {
            "tasks": {
                "LIN-001": {
                    "review_pr": {
                        "number": 1404,
                        "branch": "codex/lin-001",
                        "head_sha": "old-sha",
                    }
                }
            }
        }

        number = github_bus.candidate_pr_for_task(self.config, bus_state, "ajoe734/pantheon", task)

        self.assertEqual(number, 1419)
        self.assertEqual(bus_state["tasks"]["LIN-001"]["review_pr"]["head_sha"], "new-sha")

    def test_candidate_pr_discards_unbound_stale_cache_before_branch_lookup(self) -> None:
        task = {
            "id": "LIN-001",
            "candidate_sha": "new-sha",
            "candidate_branch": "codex/lin-001-clean",
        }
        bus_state = {
            "tasks": {
                "LIN-001": {
                    "review_pr": {
                        "number": 1404,
                        "branch": "codex/lin-001",
                        "head_sha": "old-sha",
                    }
                }
            }
        }
        found = {
            "number": 1419,
            "url": "https://github.com/ajoe734/pantheon/pull/1419",
            "headRefName": "codex/lin-001-clean",
            "headRefOid": "new-sha",
            "state": "OPEN",
        }

        with mock.patch.object(github_bus, "find_existing_pr", return_value=found) as find_existing:
            number = github_bus.candidate_pr_for_task(self.config, bus_state, "ajoe734/pantheon", task)

        self.assertEqual(number, 1419)
        find_existing.assert_called_once_with("ajoe734/pantheon", "codex/lin-001-clean", "main")
        self.assertEqual(bus_state["tasks"]["LIN-001"]["review_pr"]["head_sha"], "new-sha")

    def test_upsert_review_pr_does_not_edit_stale_candidate_pr(self) -> None:
        config = {
            "github_bus": {
                "default_branch": "dev",
                "auto_request_reviewers": False,
                "templates": {
                    "review_pr": "tools/development-orchestrator/templates/github_review_pr.md"
                },
            }
        }
        task = {
            "id": "LIN-001",
            "title": "Lineage task",
            "summary_zh": "review me",
            "status": "review",
            "owner": "Codex",
            "reviewer": "Claude",
            "depends_on": [],
            "artifacts": ["foo.md"],
            "next": "ready for review",
            "candidate_sha": "new-sha",
            "candidate_branch": "codex/lin-001-clean",
        }
        bus_state = {
            "tasks": {
                "LIN-001": {
                    "review_pr": {
                        "number": 1404,
                        "branch": "codex/lin-001",
                        "head_sha": "old-sha",
                    }
                }
            }
        }
        found = {
            "number": 1419,
            "url": "https://github.com/ajoe734/pantheon/pull/1419",
            "headRefName": "codex/lin-001-clean",
            "headRefOid": "new-sha",
        }

        with (
            mock.patch.object(github_bus, "branch_has_diff", return_value=True),
            mock.patch.object(github_bus, "build_template_body", return_value="body\n"),
            mock.patch.object(github_bus, "find_existing_pr", return_value=found),
            mock.patch.object(github_bus, "run_gh") as run_gh,
            mock.patch.object(github_bus, "candidate_pr_observation", return_value={"isDraft": False}),
            mock.patch.object(github_bus, "write_activity_log"),
        ):
            changed = github_bus.upsert_review_pr(
                config, bus_state, {"tasks": [task]}, "ajoe734/pantheon", task
            )

        self.assertTrue(changed)
        self.assertTrue(all("1404" not in call.args[0] for call in run_gh.call_args_list))
        self.assertEqual(bus_state["tasks"]["LIN-001"]["review_pr"]["number"], 1419)

    def test_auto_merge_is_requested_once_for_a_same_sha_candidate(self) -> None:
        task = {
            "id": "LIN-001",
            "status": "integrating",
            "candidate_sha": "abc123",
            "candidate_branch": "codex/lin-001",
            "reviewed_sha": "abc123",
            "ci_sha": "abc123",
            "ci_status": "success",
        }
        config = {"github_bus": {"auto_merge": {"enabled": True}}}
        bus_state = {
            "tasks": {
                "LIN-001": {
                    "review_pr": {
                        "number": 12,
                        "branch": "codex/lin-001",
                        "head_sha": "abc123",
                    }
                }
            }
        }
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            mock.patch.object(github_bus, "run_gh") as run_gh,
            mock.patch.object(github_bus, "candidate_pr_observation", return_value={
                "headRefOid": "abc123", "headRefName": task["candidate_branch"], "state": "OPEN"}),
            mock.patch.object(github_bus, "candidate_check_status", return_value=PASSED_CHECKS),
            mock.patch.object(github_bus, "write_activity_log"),
        ):
            config["paths"] = {"github_bus_state": str(Path(tmpdir) / "bus.json")}
            first = github_bus.request_candidate_auto_merge(
                config, bus_state, {"tasks": [task]}, "ajoe734/pantheon"
            )
            second = github_bus.request_candidate_auto_merge(
                config, bus_state, {"tasks": [task]}, "ajoe734/pantheon"
            )

        self.assertTrue(first)
        self.assertFalse(second)
        run_gh.assert_called_once_with(
            ["pr", "merge", "12", "--repo", "ajoe734/pantheon", "--squash", "--match-head-commit", "abc123"])


class GitHubBusProcessTests(unittest.TestCase):
    def test_run_gh_process_kills_process_group_on_timeout(self) -> None:
        class FakePopen:
            def __init__(self) -> None:
                self.pid = 4321
                self.returncode = None
                self.wait_calls: list[float | None] = []

            def wait(self, timeout: float | None = None) -> int:
                self.wait_calls.append(timeout)
                raise subprocess.TimeoutExpired(cmd=["gh", "api"], timeout=timeout)

        fake_process = FakePopen()

        with (
            mock.patch.object(github_bus.subprocess, "Popen", return_value=fake_process),
            mock.patch.object(github_bus.os, "killpg") as killpg,
        ):
            with self.assertRaises(subprocess.TimeoutExpired):
                github_bus.run_gh_process(["api", "repos/ajoe734/pantheon/issues/4/comments"], timeout_seconds=1.0)

        killpg.assert_called_once_with(4321, github_bus.signal.SIGKILL)
        self.assertEqual(fake_process.wait_calls, [1.0, 0.2])

    def test_run_gh_classifies_connection_drops_as_offline_and_http_errors_as_bus_error(self) -> None:
        offline_errors = (
            "Post https://api.github.com/graphql: read tcp 1.2.3.4:5678: connection reset by peer",
            "unexpected EOF",
            "i/o timeout",
            "net/http: TLS handshake timeout",
        )
        for stderr in offline_errors:
            with (
                self.subTest(stderr=stderr),
                mock.patch.object(github_bus, "command_exists", return_value=True),
                mock.patch.object(github_bus, "load_config", return_value={"github_bus": {"command_timeout_seconds": 8}}),
                mock.patch.object(
                    github_bus,
                    "run_gh_process",
                    return_value=subprocess.CompletedProcess(["gh", "pr", "merge"], 1, "", stderr),
                ),
            ):
                with self.assertRaises(github_bus.GitHubBusOffline):
                    github_bus.run_gh(["pr", "merge", "1"])

        for stderr in (
            "HTTP 405: Pull Request is not mergeable",
            "HTTP 502: 502 Bad Gateway",
            "HTTP 504: 504 Gateway Timeout",
        ):
            with (
                self.subTest(http_stderr=stderr),
                mock.patch.object(github_bus, "command_exists", return_value=True),
                mock.patch.object(github_bus, "load_config", return_value={"github_bus": {"command_timeout_seconds": 8}}),
                mock.patch.object(
                    github_bus,
                    "run_gh_process",
                    return_value=subprocess.CompletedProcess(["gh", "pr", "merge"], 1, "", stderr),
                ),
            ):
                with self.assertRaises(github_bus.GitHubBusError) as ctx:
                    github_bus.run_gh(["pr", "merge", "1"])
                self.assertNotIsInstance(ctx.exception, github_bus.GitHubBusOffline)

    def test_persist_bus_state_raises_when_path_missing(self) -> None:
        with self.assertRaises(KeyError):
            github_bus.persist_bus_state({}, {})


class GitHubBusLabelTests(unittest.TestCase):
    REPO = "ajoe734/pantheon"
    CONFIG = {"github_bus": {"auto_request_reviewers": False}}

    def setUp(self) -> None:
        github_bus._LABELS_UNAVAILABLE.clear()

    def test_happy_path_adds_no_extra_gh_call(self) -> None:
        """The label repair must not cost anything when the label exists."""
        with (
            mock.patch.object(github_bus, "run_gh") as run_gh,
            mock.patch.object(github_bus, "write_activity_log") as write_activity_log,
        ):
            github_bus.sync_optional_pr_metadata(
                self.CONFIG, self.REPO, {"id": "LIN-001"}, 12, ["pantheon-bus"]
            )

        run_gh.assert_called_once()
        self.assertIn("--add-label", run_gh.call_args.args[0])
        write_activity_log.assert_not_called()

    def test_missing_label_is_created_then_the_edit_is_retried(self) -> None:
        calls: list[list[str]] = []

        def run_gh(args: list[str]) -> None:
            calls.append(args)
            if args[:2] == ["pr", "edit"] and len(calls) == 1:
                raise github_bus.GitHubBusError("'pantheon-bus' not found")

        with (
            mock.patch.object(github_bus, "run_gh", side_effect=run_gh),
            mock.patch.object(github_bus, "write_activity_log") as write_activity_log,
        ):
            github_bus.sync_optional_pr_metadata(
                self.CONFIG, self.REPO, {"id": "LIN-001"}, 12, ["pantheon-bus"]
            )

        self.assertEqual(
            calls[1], ["label", "create", "pantheon-bus", "--repo", self.REPO]
        )
        self.assertEqual(calls[2][:2], ["pr", "edit"])
        logged = [call.args[1]["type"] for call in write_activity_log.call_args_list]
        self.assertEqual(logged, ["github_bus_label_created"])

    def test_uncreatable_label_is_reported_once_then_dropped(self) -> None:
        """The regression: one bad label, one failure event, every cycle, forever."""

        def run_gh(args: list[str]) -> None:
            if args[:2] == ["label", "create"]:
                raise github_bus.GitHubBusError("permission denied")
            raise github_bus.GitHubBusError("'pantheon-bus' not found")

        with (
            mock.patch.object(github_bus, "run_gh", side_effect=run_gh) as run_gh_mock,
            mock.patch.object(github_bus, "write_activity_log") as write_activity_log,
        ):
            for _ in range(3):
                github_bus.sync_optional_pr_metadata(
                    self.CONFIG, self.REPO, {"id": "LIN-001"}, 12, ["pantheon-bus"]
                )

        logged = [call.args[1]["type"] for call in write_activity_log.call_args_list]
        # First cycle: the edit fails, creation fails, both are recorded. Cycles
        # two and three send no label at all, so `pr edit` has nothing to do and
        # is never called -- no repeat of either event.
        self.assertEqual(
            logged, ["github_bus_label_unavailable", "github_review_pr_metadata_failed"]
        )
        self.assertEqual(
            [args.args[0][:2] for args in run_gh_mock.call_args_list],
            [["pr", "edit"], ["label", "create"]],
        )

    def test_unrelated_failure_is_not_treated_as_a_missing_label(self) -> None:
        with (
            mock.patch.object(
                github_bus,
                "run_gh",
                side_effect=github_bus.GitHubBusError("HTTP 502 upstream"),
            ) as run_gh,
            mock.patch.object(github_bus, "write_activity_log") as write_activity_log,
        ):
            github_bus.sync_optional_pr_metadata(
                self.CONFIG, self.REPO, {"id": "LIN-001"}, 12, ["pantheon-bus"]
            )

        run_gh.assert_called_once()
        logged = [call.args[1]["type"] for call in write_activity_log.call_args_list]
        self.assertEqual(logged, ["github_review_pr_metadata_failed"])
        self.assertEqual(github_bus._LABELS_UNAVAILABLE, {})

    def test_repair_ignores_a_label_the_caller_did_not_send(self) -> None:
        repaired = github_bus.repair_missing_label(
            self.CONFIG,
            self.REPO,
            ["pantheon-bus"],
            github_bus.GitHubBusError("'some-other-label' not found"),
        )
        self.assertFalse(repaired)



class WorkflowRunProvenanceTests(unittest.TestCase):
    HEAD = "a" * 40
    BRANCH = "claude/acceptance"

    def run_record(self, run_id, **updates):
        record = {"id": run_id, "workflow_id": 7, "event": "pull_request",
                  "head_branch": self.BRANCH, "head_sha": self.HEAD,
                  "pull_requests": [{"number": 1916}],
                  "created_at": f"2026-09-10T14:0{run_id}:00Z",
                  "status": "completed", "conclusion": "success",
                  "html_url": f"https://github.com/example/repo/actions/runs/{run_id}"}
        record.update(updates)
        return record

    def check(self, run_id, name, **updates):
        check = {"workflowName": "CI", "name": name, "status": "COMPLETED",
                 "conclusion": "SUCCESS", "startedAt": f"2026-09-10T14:0{run_id}:01Z",
                 "detailsUrl": f"https://github.com/example/repo/actions/runs/{run_id}/job/{run_id * 10}"}
        check.update(updates)
        return check

    def observation(self):
        # The replacement aggregate job has no CheckRun yet. Its earlier jobs
        # have passed, while the canceled run's aggregate reported FAILURE.
        return {"state": "OPEN", "headRefOid": self.HEAD, "headRefName": self.BRANCH,
                "statusCheckRollup": [self.check(1, "Smoke acceptance", conclusion="FAILURE"),
                                      self.check(2, "Change scope")],
                "workflowRuns": [self.run_record(1, conclusion="cancelled"),
                                 self.run_record(2, status="in_progress", conclusion=None)]}

    def test_old_cancelled_aggregate_does_not_outvote_live_replacement(self):
        self.assertEqual(github_bus.candidate_ci_status(self.observation())[0], "running")

    def test_completed_replacement_can_prove_success(self):
        observation = self.observation()
        observation["workflowRuns"][1] = self.run_record(2)
        self.assertEqual(github_bus.candidate_ci_status(observation)[0], "success")

    def test_new_workflow_must_finish_even_when_all_visible_jobs_passed(self):
        observation = self.observation()
        observation["statusCheckRollup"] = [self.check(2, "Change scope")]
        self.assertEqual(github_bus.candidate_ci_status(observation)[0], "running")

    def test_latest_workflow_failure_is_not_masked(self):
        observation = self.observation()
        observation["workflowRuns"][1] = self.run_record(2, conclusion="failure")
        self.assertEqual(github_bus.candidate_ci_status(observation)[0], "failure")

    def test_latest_job_failure_is_not_masked_by_successful_run_metadata(self):
        observation = self.observation()
        observation["workflowRuns"][1] = self.run_record(2)
        observation["statusCheckRollup"].append(self.check(2, "unit", conclusion="FAILURE"))
        self.assertEqual(github_bus.candidate_ci_status(observation)[0], "failure")

    def test_old_late_starting_aggregate_does_not_select_old_workflow(self):
        observation = self.observation()
        observation["statusCheckRollup"][0]["startedAt"] = "2026-09-10T14:09:00Z"
        self.assertEqual(github_bus.candidate_ci_status(observation)[0], "running")

    def test_other_workflow_or_event_or_pr_cannot_be_superseded(self):
        for updates in ({"workflow_id": 8}, {"event": "workflow_dispatch"},
                        {"pull_requests": [{"number": 1917}]}):
            with self.subTest(updates=updates):
                observation = self.observation()
                observation["workflowRuns"][1] = self.run_record(2, **updates)
                self.assertEqual(github_bus.candidate_ci_status(observation)[0], "failure")

    def test_distinct_context_checks_are_not_collapsed_by_same_job_name(self):
        observation = self.observation()
        observation["workflowRuns"] = [self.run_record(1), self.run_record(2, event="workflow_dispatch")]
        observation["statusCheckRollup"][1] = self.check(2, "Smoke acceptance")
        self.assertEqual(github_bus.candidate_ci_status(observation)[0], "failure")

    def test_same_run_rerun_uses_latest_attempt_job(self):
        observation = self.observation()
        observation["workflowRuns"][1] = self.run_record(2, run_attempt=2)
        observation["statusCheckRollup"].extend([
            self.check(2, "unit", conclusion="FAILURE", startedAt="2026-09-10T14:02:02Z"),
            self.check(2, "unit", startedAt="2026-09-10T14:03:02Z"),
        ])
        self.assertEqual(github_bus.candidate_ci_status(observation)[0], "success")

    def test_missing_or_foreign_provenance_never_proves_pass(self):
        mutations = [lambda o: o.update(workflowRuns=[]),
                     lambda o: o.update(workflowRunLookupFailed=True),
                     lambda o: o["workflowRuns"][1].update(head_sha="b" * 40),
                     lambda o: o["workflowRuns"][1].update(head_branch="other"),
                     lambda o: o["workflowRuns"][1].update(pull_requests=None),
                     lambda o: o["workflowRuns"][1].update(created_at="bad"),
                     lambda o: o["workflowRuns"][1].update(status="completed", conclusion="unknown")]
        for mutate in mutations:
            observation = self.observation()
            mutate(observation)
            with self.subTest(observation=observation):
                self.assertEqual(github_bus.candidate_ci_status(observation)[0], "running")

    def test_non_actions_failure_is_preserved(self):
        observation = self.observation()
        observation["workflowRuns"][1] = self.run_record(2)
        observation["statusCheckRollup"].append({"name": "external", "status": "COMPLETED",
            "conclusion": "FAILURE", "detailsUrl": "https://ci.example.invalid/check/1"})
        self.assertEqual(github_bus.candidate_ci_status(observation)[0], "failure")

    def test_metadata_fetch_once_for_actions_and_uses_exact_head(self):
        observation = self.observation()
        runs = observation.pop("workflowRuns")
        with mock.patch.object(github_bus, "gh_json", side_effect=[observation, [{"workflow_runs": runs}]]) as gh:
            result = github_bus.candidate_pr_observation("example/repo", 1916)
        self.assertEqual(result["workflowRuns"], runs)
        self.assertEqual(gh.call_count, 2)
        self.assertEqual(gh.call_args.args[0], ["api", f"repos/example/repo/actions/runs?head_sha={self.HEAD}&per_page=100", "--paginate", "--slurp"])
        with mock.patch.object(github_bus, "gh_json", return_value={"state": "OPEN", "statusCheckRollup": [{"name": "external", "detailsUrl": "https://ci.example.invalid/1"}]}) as gh:
            github_bus.candidate_pr_observation("example/repo", 1916)
        self.assertEqual(gh.call_count, 1)

    def test_unobserved_new_run_still_blocks_old_success(self):
        observation = self.observation()
        observation["statusCheckRollup"] = [self.check(1, "unit")]
        observation["workflowRuns"][0] = self.run_record(1)
        self.assertEqual(github_bus.candidate_ci_status(observation)[0], "running")

    def test_unobserved_new_run_failure_is_not_masked(self):
        observation = self.observation()
        observation["statusCheckRollup"] = [self.check(1, "unit")]
        observation["workflowRuns"][0] = self.run_record(1)
        observation["workflowRuns"][1] = self.run_record(2, conclusion="failure")
        self.assertEqual(github_bus.candidate_ci_status(observation)[0], "failure")

    def test_conflicting_duplicate_metadata_stays_pending(self):
        observation = self.observation()
        observation["workflowRuns"].append(self.run_record(2))
        self.assertEqual(github_bus.candidate_ci_status(observation)[0], "running")

    def test_metadata_lookup_failure_stays_pending(self):
        observation = self.observation()
        observation.pop("workflowRuns")
        with mock.patch.object(github_bus, "gh_json", side_effect=[observation, github_bus.GitHubBusError("unavailable")]):
            result = github_bus.candidate_pr_observation("example/repo", 1916)
        self.assertEqual(github_bus.candidate_ci_status(result)[0], "running")



class PreMergeIntegrationGateTests(unittest.TestCase):
    """A candidate's green CI describes its own head, not where it will land.

    On 2026-08-17 #1461 and #1462 shared no changed file, each merged green 45
    seconds apart, and together broke dev: one's new test called a function
    whose contract the other had changed. Replayed against this gate, the
    candidate is refused with the exact FileNotFoundError that broke dev, while
    a healthy candidate on current dev still reports `Ran 629 tests ... OK`.
    """

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def _task(self) -> dict:
        return {
            "id": "T-1",
            "status": "integrating",
            "candidate_sha": "abc123",
            "reviewed_sha": "abc123",
            "ci_sha": "abc123",
            "ci_status": "success",
        }

    def _run(self, integrates: tuple[bool, str]):
        config = {
            "paths": {
                "activity_log": "/dev/null",
                "github_bus_state": str(self.root / "bus.json"),
            },
            "github_bus": {"repo": "o/r", "auto_merge": {"enabled": True}},
        }
        status = {"tasks": [self._task()]}
        bus_state = {"tasks": {}}
        with mock.patch.object(github_bus, "integrates_cleanly_with_dev", return_value=integrates), \
             mock.patch.object(github_bus, "candidate_pr_for_task", return_value=7), \
             mock.patch.object(github_bus, "candidate_pr_observation", return_value={"headRefOid": "abc123", "state": "OPEN"}), \
             mock.patch.object(github_bus, "candidate_check_status", return_value=PASSED_CHECKS), \
             mock.patch.object(github_bus, "write_activity_log") as log, \
             mock.patch.object(github_bus, "run_gh") as run_gh:
            github_bus.request_candidate_auto_merge(config, bus_state, status, "o/r")
        return run_gh, log, bus_state

    def test_a_candidate_that_breaks_dev_is_not_merged(self) -> None:
        run_gh, log, _ = self._run((False, "orchestrator suite fails on top of origin/dev"))

        run_gh.assert_not_called()
        kinds = [c.args[1].get("type") for c in log.call_args_list]
        self.assertIn("candidate_premerge_check_failed", kinds)

    def test_a_healthy_candidate_still_merges(self) -> None:
        run_gh, _, _ = self._run((True, "Ran 629 tests in 13.9s on top of origin/dev"))

        self.assertEqual(run_gh.call_args.args[0][:2], ["pr", "merge"])

    def test_a_blocked_candidate_is_reported_once_not_every_tick(self) -> None:
        config = {
            "paths": {
                "activity_log": "/dev/null",
                "github_bus_state": str(self.root / "bus.json"),
            },
            "github_bus": {"repo": "o/r", "auto_merge": {"enabled": True}},
        }
        status = {"tasks": [self._task()]}
        bus_state = {"tasks": {}}
        with mock.patch.object(github_bus, "integrates_cleanly_with_dev", return_value=(False, "nope")), \
             mock.patch.object(github_bus, "candidate_pr_for_task", return_value=7), \
             mock.patch.object(github_bus, "candidate_pr_observation", return_value={"headRefOid": "abc123", "state": "OPEN"}), \
             mock.patch.object(github_bus, "candidate_check_status", return_value=PASSED_CHECKS), \
             mock.patch.object(github_bus, "write_activity_log") as log, \
             mock.patch.object(github_bus, "run_gh"):
            for _ in range(4):
                github_bus.request_candidate_auto_merge(config, bus_state, status, "o/r")

        failures = [c for c in log.call_args_list
                    if c.args[1].get("type") == "candidate_premerge_check_failed"]
        self.assertEqual(len(failures), 1, "a stuck candidate logged on every tick")

    def test_auto_merge_refuses_a_pr_head_that_drifted_after_review(self) -> None:
        config = {
            "paths": {"github_bus_state": str(self.root / "bus.json")},
            "github_bus": {"repo": "o/r", "auto_merge": {"enabled": True}},
        }
        with (
            mock.patch.object(github_bus, "candidate_pr_for_task", return_value=7),
            mock.patch.object(github_bus, "candidate_pr_observation", return_value={"headRefOid": "later-wip"}),
            mock.patch.object(github_bus, "integrates_cleanly_with_dev") as integrates,
            mock.patch.object(github_bus, "write_activity_log") as log,
            mock.patch.object(github_bus, "run_gh") as run_gh,
        ):
            changed = github_bus.request_candidate_auto_merge(
                config, {"tasks": {}}, {"tasks": [self._task()]}, "o/r"
            )

        self.assertFalse(changed)
        integrates.assert_not_called()
        run_gh.assert_not_called()
        self.assertEqual(log.call_args.args[1]["type"], "candidate_auto_merge_deferred")

    def test_the_gate_abstains_when_it_cannot_run(self) -> None:
        """A gate must never be the reason something else fails."""
        allowed, detail = github_bus.integrates_cleanly_with_dev({}, "abc123")

        self.assertTrue(allowed)
        self.assertIn("skipped", detail)


class RealGitPreMergeGateTests(unittest.TestCase):
    """No-mock regression coverage for `integrates_cleanly_with_dev`.

    On 2026-09-28 the gate's own internal `git merge --no-edit` ran this
    repo's commit-msg hook. The auto-generated merge message ("Merge <sha>
    into HEAD") has no Task-ID trailer, so husky rejected it, and the gate
    read that hook rejection back as "candidate does not merge cleanly" --
    a false conflict on a candidate that never touched a conflicting line.
    These tests build a real repo with a real trailer-enforcing commit-msg
    hook and drive the gate against it, asserting on its actual return
    value rather than a mocked one.
    """

    def _run_git(self, cwd: Path, *args: str) -> None:
        result = subprocess.run(
            ["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=30
        )
        self.assertEqual(result.returncode, 0, f"git {args} failed: {result.stderr}")

    def _init_repo(self, repo_root: Path) -> None:
        self._run_git(repo_root, "init", "-q", "-b", "dev")
        self._run_git(repo_root, "config", "user.email", "test@example.com")
        self._run_git(repo_root, "config", "user.name", "Test")
        # The gate runs `python3 -m unittest discover` inside this path; it
        # needs at least one passing test or discovery itself exits nonzero
        # ("NO TESTS RAN"), which would masquerade as a broken candidate.
        orch_dir = repo_root / "tools" / "development-orchestrator"
        orch_dir.mkdir(parents=True)
        (orch_dir / "test_placeholder.py").write_text(
            "import unittest\n\n"
            "class PlaceholderTest(unittest.TestCase):\n"
            "    def test_true(self) -> None:\n"
            "        self.assertTrue(True)\n"
        )
        self._commit(repo_root, "base")

    def _install_trailer_hook(self, repo_root: Path) -> None:
        # Mirrors this repo's real husky commit-msg gate: any commit message
        # missing a `Task-ID:` trailer is rejected.
        hook = repo_root / ".git" / "hooks" / "commit-msg"
        hook.write_text("#!/bin/sh\ngrep -q '^Task-ID:' \"$1\" || exit 1\n")
        hook.chmod(0o755)

    def _commit(self, repo_root: Path, message: str) -> str:
        self._run_git(repo_root, "add", "-A")
        result = subprocess.run(
            ["git", "commit", "-q", "--no-verify", "-m", message],
            cwd=str(repo_root), capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, f"commit failed: {result.stderr}")
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(repo_root), capture_output=True, text=True, timeout=30,
        ).stdout.strip()

    def _write(self, repo_root: Path, relpath: str, content: str) -> None:
        target = repo_root / relpath
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)

    def _config(self, repo_root: Path) -> dict:
        return {"paths": {"status_file": str(repo_root / "status.json")}}

    def test_hook_rejected_merge_message_is_not_reported_as_a_conflict(self) -> None:
        """dev has advanced since the candidate branched: a real merge commit
        is required, its auto-generated message has no trailer, and the
        commit-msg hook would reject it -- but this is not a conflict."""
        with tempfile.TemporaryDirectory(prefix="premerge-nohook-") as tmp:
            repo_root = Path(tmp)
            self._init_repo(repo_root)
            self._install_trailer_hook(repo_root)

            self._run_git(repo_root, "checkout", "-q", "-b", "candidate")
            self._write(repo_root, "candidate.txt", "candidate change\n")
            candidate_sha = self._commit(repo_root, "candidate change\n\nTask-ID: X\n")

            self._run_git(repo_root, "checkout", "-q", "dev")
            self._write(repo_root, "dev.txt", "dev advances\n")
            self._commit(repo_root, "dev advances\n\nTask-ID: X\n")

            allowed, detail = github_bus.integrates_cleanly_with_dev(
                self._config(repo_root), candidate_sha, integration_ref="dev"
            )

        self.assertTrue(allowed, detail)

    def test_a_real_conflict_is_still_reported(self) -> None:
        """Same hook, but the candidate and dev now edit the same line: this
        must still be refused, so the fix must not have silenced conflict
        detection along with the hook."""
        with tempfile.TemporaryDirectory(prefix="premerge-conflict-") as tmp:
            repo_root = Path(tmp)
            self._init_repo(repo_root)
            self._write(repo_root, "shared.txt", "base\n")
            self._commit(repo_root, "shared base\n\nTask-ID: X\n")
            self._install_trailer_hook(repo_root)

            self._run_git(repo_root, "checkout", "-q", "-b", "candidate")
            self._write(repo_root, "shared.txt", "candidate change\n")
            candidate_sha = self._commit(repo_root, "candidate change\n\nTask-ID: X\n")

            self._run_git(repo_root, "checkout", "-q", "dev")
            self._write(repo_root, "shared.txt", "dev change\n")
            self._commit(repo_root, "dev change\n\nTask-ID: X\n")

            allowed, detail = github_bus.integrates_cleanly_with_dev(
                self._config(repo_root), candidate_sha, integration_ref="dev"
            )

        self.assertFalse(allowed, detail)
        self.assertIn("does not merge", detail)


POLICY = github_bus.load_ci_check_policy()
QUICK, FULL = POLICY["quick_checks"], POLICY["full_checks"]


class FakeGitHub:
    """GitHub as `gh` answers it: one PR, its workflow runs and their jobs."""

    REPO = "example/project"

    def __init__(self, head, branch):
        self.pr = {"url": f"https://github.com/{self.REPO}/pull/5", "state": "OPEN", "isDraft": False,
                   "headRefName": branch, "headRefOid": head, "mergeStateStatus": "CLEAN", "mergeCommit": None}
        self.runs, self.jobs, self.calls = [], {}, []
        self.now = datetime(2026, 12, 27, 1, 0, tzinfo=timezone.utc)
        self.on_dispatch = "start"
        self.on_merge = "merge"
        self.on_disk_at_merge = None
        self.merge_sha = "e" * 40
        self.broken = None
        self.broken_error = "HTTP 502"
        self.on_disk_at_dispatch = None

    def add_run(self, event, jobs=None, head=None, run_status="completed", conclusion="success", **fields):
        """`jobs` maps a job name to its conclusion; None means it is still running."""
        run_id = max((run["id"] for run in self.runs), default=0) + 1
        run = {"id": run_id, "run_attempt": 1, "workflow_id": 7, "path": POLICY["workflow"], "event": event,
               "head_branch": self.pr["headRefName"], "head_sha": head or self.pr["headRefOid"],
               "pull_requests": [{"number": 5}] if event == "pull_request" else [],
               "created_at": self.now.strftime("%Y-%m-%dT%H:%M:%SZ"), "status": run_status,
               "conclusion": conclusion if run_status == "completed" else None,
               "html_url": f"https://github.com/{self.REPO}/actions/runs/{run_id}", **fields}
        self.runs.append(run)
        self.set_jobs(run, jobs or {})
        return run

    def set_jobs(self, run, jobs, **changes):
        run.update(changes)
        self.jobs[run["id"]] = [
            {"id": run["id"] * 100 + i, "name": name, "head_sha": run["head_sha"], "run_id": run["id"],
             "status": "completed" if conclusion else "in_progress", "conclusion": conclusion,
             "html_url": f"{run['html_url']}/job/{run['id'] * 100 + i}"}
            for i, (name, conclusion) in enumerate(jobs.items())]

    def finish(self, run, conclusion="success", **jobs):
        self.set_jobs(run, {**dict.fromkeys(FULL, "success"), **jobs}, status="completed", conclusion=conclusion)

    def quick_run(self, conclusion="success"):
        """A pull_request run after ci.yml starts only the quick check for pull requests."""
        return self.add_run("pull_request", {**dict.fromkeys(QUICK, conclusion), **dict.fromkeys(FULL, "skipped")},
                            conclusion=conclusion)

    def profile_runs(self):
        """Reconstruct the two six-job PRs (#623 and #638) on a single fixture commit."""
        self.pr["url"] = f"https://github.com/{self.REPO}/pull/638"
        jobs = dict.fromkeys(FULL, "success")
        previous = self.add_run("pull_request", jobs, head_branch="claude2/ux5-profile",
                                pull_requests=[{"number": 623}])
        self.now += timedelta(minutes=55)
        current = self.add_run("pull_request", jobs, pull_requests=[{"number": 638}])
        return previous, current

    def gh(self, args, **_):
        self.calls.append(args)
        ok = lambda data="": subprocess.CompletedProcess(["gh", *args], 0, json.dumps(data) if data != "" else "", "")
        if args[:2] == ["pr", "view"]:
            if self.broken == "pr":
                raise github_bus.GitHubBusError(self.broken_error)
            rollup = [
                {"workflowName": "CI", "name": job["name"], "status": job["status"].upper(),
                 "conclusion": (job["conclusion"] or "").upper(), "startedAt": run["created_at"],
                 "detailsUrl": job["html_url"]}
                for run in self.runs if run["head_sha"] == self.pr["headRefOid"] for job in self.jobs[run["id"]]
                if run["id"] != getattr(self, "hidden_run", None)
                and job.get("id") != getattr(self, "hidden_job", -1)]
            return ok({**self.pr, "statusCheckRollup": rollup})
        if args[:2] == ["pr", "merge"]:
            if getattr(self, "read_state", None):
                self.on_disk_at_merge = self.read_state()
            assert args[args.index("--match-head-commit") + 1] == self.pr["headRefOid"]
            if self.on_merge == "merge_crash":
                self.pr.update(state="MERGED", mergeCommit={"oid": self.merge_sha})
                raise KeyboardInterrupt("crash during merge")
            if isinstance(self.on_merge, dict):
                if self.on_merge.get("landed"):
                    self.pr.update(state="MERGED", mergeCommit={"oid": self.merge_sha})
                process_kwargs = {
                    "return_value": subprocess.CompletedProcess(
                        ["gh", *args],
                        int(self.on_merge.get("returncode", 1)),
                        str(self.on_merge.get("stdout", "")),
                        str(self.on_merge.get("stderr", "")),
                    )
                }
            elif self.on_merge == "merge":
                self.pr.update(state="MERGED", mergeCommit={"oid": self.merge_sha})
                process_kwargs = {"return_value": subprocess.CompletedProcess(["gh", *args], 0, "", "")}
            elif self.on_merge == "merge_timeout":
                self.pr.update(state="MERGED", mergeCommit={"oid": self.merge_sha})
                process_kwargs = {"side_effect": subprocess.TimeoutExpired(cmd=["gh", *args], timeout=8.0)}
            elif self.on_merge == "merge_disconnect":
                self.pr.update(state="MERGED", mergeCommit={"oid": self.merge_sha})
                process_kwargs = {
                    "return_value": subprocess.CompletedProcess(
                        ["gh", *args],
                        1,
                        "",
                        "Post https://api.github.com/graphql: read tcp: connection reset by peer",
                    )
                }
            elif self.on_merge == "open_timeout":
                process_kwargs = {"side_effect": subprocess.TimeoutExpired(cmd=["gh", *args], timeout=8.0)}
            elif self.on_merge == "refuse":
                process_kwargs = {
                    "return_value": subprocess.CompletedProcess(
                        ["gh", *args], 1, "", "HTTP 405: Pull Request is not mergeable"
                    )
                }
            else:
                raise AssertionError(f"Unexpected on_merge mode: {self.on_merge}")
            with (
                mock.patch.object(github_bus, "command_exists", return_value=True),
                mock.patch.object(
                    github_bus, "load_config", return_value={"github_bus": {"command_timeout_seconds": 8}}
                ),
                mock.patch.object(github_bus, "run_gh_process", **process_kwargs),
            ):
                return _REAL_RUN_GH(args)
        path = args[3] if args[1] == "--method" else args[1]
        if path.endswith("/dispatches"):
            return self.dispatch(args)
        if "/pulls?state=all&head=" in path:
            expected_head = quote(f"{self.REPO.split('/')[0]}:{self.pr['headRefName']}", safe="")
            assert args == ["api", f"repos/{self.REPO}/pulls?state=all&head={expected_head}&per_page=100",
                            "--paginate", "--slurp"]
            if self.broken == "history":
                raise github_bus.GitHubBusError(self.broken_error)
            return ok(self.history)
        if "/actions/runs?" in path:
            if self.broken == "runs":
                raise github_bus.GitHubBusError(self.broken_error)
            head = path.split("head_sha=")[1].split("&")[0]
            return ok([{"workflow_runs": [run for run in self.runs if run["head_sha"] == head]}])
        if path.endswith("/jobs?filter=latest&per_page=100"):
            run_id = int(path.split("/")[-2])
            if self.broken in ("jobs", f"jobs/{run_id}"):
                raise github_bus.GitHubBusError(self.broken_error)
            return ok([{"jobs": self.jobs[run_id]}])
        if path.endswith("/reviews?per_page=100"):
            return ok([])
        raise AssertionError(f"Unexpected GitHub call: {args}")

    def dispatch(self, args):
        assert args == ["api", "--method", "POST", f"repos/{self.REPO}/actions/workflows/ci.yml/dispatches",
                        "-f", f"ref={self.pr['headRefName']}"]
        self.on_disk_at_dispatch = self.read_state()
        if self.on_dispatch == "refuse":
            raise github_bus.GitHubBusError("HTTP 403: Resource not accessible")
        if self.on_dispatch in {"start", "start but time out"}:
            self.add_run("workflow_dispatch", dict.fromkeys(FULL), run_status="in_progress")
        if self.on_dispatch in {"start but time out", "time out"}:
            raise github_bus.GitHubBusOffline("GitHub CLI timed out after 8s")
        return subprocess.CompletedProcess(["gh", *args], 0, "", "")

    def count(self, *prefix):
        return sum(args[:len(prefix)] == list(prefix) for args in self.calls)

    @property
    def dispatches(self):
        return self.count("api", "--method", "POST")

    @property
    def merges(self):
        return self.count("pr", "merge")


class CheckEvidenceTests(unittest.TestCase):
    """What the required job list accepts, one deviation at a time."""

    HEAD = "a" * 40

    def setUp(self):
        self.reset()
        self.enterContext(mock.patch.object(github_bus, "run_gh", side_effect=lambda args: self.hub.gh(args)))

    def reset(self):
        github_bus._FINISHED_RUN_JOBS.clear()
        self.hub = FakeGitHub(self.HEAD, "codex/tool")

    def read(self):
        observation = github_bus.candidate_pr_observation(self.hub.REPO, 5)
        return github_bus.candidate_check_status(self.hub.REPO, observation)

    def test_same_sha_pr_rollup_keeps_only_the_current_pr_after_its_own_full_pass(self):
        self.hub = FakeGitHub("d078df9baa3fadc5781067c8426b54ebf5cdaf04", "codex/ux5-profile")
        previous, current = self.hub.profile_runs()
        observation = github_bus.candidate_pr_observation(self.hub.REPO, 638)
        self.assertEqual(len(observation["statusCheckRollup"]), 12)
        for first in (previous, current):
            with self.subTest(first=first["head_branch"]):
                observation["statusCheckRollup"].sort(key=lambda c: github_bus.action_run_id(c) != first["id"])
                result = github_bus.candidate_check_status(self.hub.REPO, observation)
                self.assertEqual((result["ci_status"], result["ci_run_url"]), ("success", current["html_url"]))
                self.assertEqual(result["full"]["run_id"], current["id"])
                rows, runs = github_bus.latest_workflow_checks(observation)
                self.assertEqual(runs, [current])
                self.assertCountEqual([row["name"] for row in rows], FULL)
                self.assertEqual({github_bus.action_run_id(row) for row in rows}, {current["id"]})
                self.assertEqual(github_bus.candidate_ci_status(observation)[0], "success")

    def test_other_pr_cannot_supply_or_replace_a_required_job(self):
        for problem, expected in (("absent", "not_started"), ("missing", "incomplete"), ("failure", "failure"),
                                  ("skipped", "incomplete"), ("cancelled", "cancelled"), (None, "running")):
            with self.subTest(problem=problem):
                self.reset()
                previous, current = self.hub.profile_runs()
                if problem == "absent":
                    self.hub.runs.remove(current)
                else:
                    jobs = dict.fromkeys(FULL, "success")
                    if problem == "missing":
                        del jobs[FULL[0]]
                    else:
                        jobs[FULL[0]] = problem
                    self.hub.set_jobs(current, jobs, status="completed" if problem else "in_progress")
                observation = github_bus.candidate_pr_observation(self.hub.REPO, 638)
                result = github_bus.candidate_check_status(self.hub.REPO, observation)
                self.assertEqual(result["full"]["status"], expected)
                self.assertNotEqual(result["ci_status"], "success")
                self.assertNotEqual(result["full"].get("run_id"), previous["id"])
                self.assertNotEqual(github_bus.candidate_ci_status(observation)[0], "success")
                path = f"repos/{self.hub.REPO}/actions/runs/{previous['id']}/jobs?filter=latest&per_page=100"
                self.assertEqual(self.hub.count("api", path), 0)

    def test_cross_branch_requires_both_pr_identities_and_matching_workflow(self):
        previous, current = self.hub.profile_runs()
        original = github_bus.candidate_pr_observation(self.hub.REPO, 638)
        for index, changes in (
            (0, {"pull_requests": []}), (0, {"pull_requests": [{"number": 638}]}),
            (0, {"pull_requests": [{"number": 623}, {"number": 638}]}),
            (0, {"pull_requests": [{"number": 623, "head": {"ref": "other", "sha": self.HEAD}}]}),
            (0, {"pull_requests": [{"number": True}]}), (1, {"pull_requests": [{"number": 623}]}),
            (1, {"pull_requests": None}), (0, {"head_branch": current["head_branch"]}),
            (0, {"head_branch": ""}), (0, {"head_sha": "b" * 40}), (1, {"head_sha": "b" * 40}),
            (0, {"event": "workflow_dispatch"}), (0, {"workflow_id": 42}), (0, {"path": "other.yml"}),
            (0, {"html_url": "https://github.com/other/project/actions/runs/1"}),
            (1, {"html_url": previous["html_url"]}), (0, {"created_at": "invalid"}), (0, {"run_attempt": 0}),
            (0, {"conclusion": "cancelled"}), (0, {"conclusion": "failure"}),
            (0, {"status": "in_progress", "run_attempt": 2}), (1, {"status": "queued", "run_attempt": 2}),
        ):
            with self.subTest(index=index, changes=changes):
                observation = copy.deepcopy(original)
                observation["workflowRuns"][index].update(changes)
                self.assertNotEqual(github_bus.candidate_check_status(self.hub.REPO, observation)["ci_status"], "success")
                self.assertNotEqual(github_bus.candidate_ci_status(observation)[0], "success")
        with self.assertRaises(github_bus.GitHubBusError):
            github_bus.candidate_pr_observation(self.hub.REPO, 623)

    def test_cross_branch_requires_complete_consistent_jobs_and_rollup(self):
        previous, current = self.hub.profile_runs()
        original = github_bus.candidate_pr_observation(self.hub.REPO, 638)
        for run in (previous, current):
            for changes in ({"status": "IN_PROGRESS"}, {"conclusion": "FAILURE"}, {"name": "extra"},
                            {"detailsUrl": None}, {"detailsUrl": run["html_url"] + "/job/999"}):
                with self.subTest(run=run["id"], check=changes):
                    observation = copy.deepcopy(original)
                    rows = observation["statusCheckRollup"]
                    next(row for row in rows if github_bus.action_run_id(row) == run["id"]).update(changes)
                    self.assertNotEqual(github_bus.candidate_check_status(self.hub.REPO, observation)["ci_status"], "success")
            for changes in ({"head_sha": "b" * 40}, {"conclusion": "skipped"}, {"conclusion": "failure"},
                            {"status": "in_progress"}, {"run_id": 99}, {"run_attempt": 2}):
                with self.subTest(run=run["id"], job=changes):
                    github_bus._FINISHED_RUN_JOBS.clear()
                    with mock.patch.dict(self.hub.jobs[run["id"]][0], changes):
                        self.assertNotEqual(github_bus.candidate_check_status(self.hub.REPO, original)["ci_status"], "success")
        github_bus._FINISHED_RUN_JOBS.clear()
        for problem in ("no own rows", "no metadata", "conflict", "newer unseen rerun", "no PR", "unknown jobs"):
            with self.subTest(problem=problem):
                observation = copy.deepcopy(original)
                if problem == "no own rows":
                    del observation["statusCheckRollup"][len(FULL):]
                elif problem == "no metadata":
                    observation["workflowRuns"].pop(0)
                elif problem == "conflict":
                    observation["workflowRuns"].append({**previous, "conclusion": "failure"})
                elif problem == "newer unseen rerun":
                    observation["workflowRuns"].append({**previous, "id": 3, "status": "queued", "conclusion": None,
                                                        "created_at": self.hub.now.isoformat()})
                elif problem == "no PR":
                    observation.pop("url")
                else:
                    for row in observation["statusCheckRollup"][:len(FULL)]:
                        row.pop("detailsUrl")
                self.assertNotEqual(github_bus.candidate_check_status(self.hub.REPO, observation)["ci_status"], "success")

    def test_cross_branch_lookup_failures_and_unrelated_checks_remain_blocking(self):
        previous, _ = self.hub.profile_runs()
        sibling_jobs = f"jobs/{previous['id']}"
        for broken in ("runs", "jobs", sibling_jobs):
            with self.subTest(broken=broken):
                github_bus._FINISHED_RUN_JOBS.clear()
                self.hub.broken = broken
                observation = github_bus.candidate_pr_observation(self.hub.REPO, 638)
                result = github_bus.candidate_check_status(self.hub.REPO, observation)
                self.assertEqual(result["ci_status"], "running")
                self.assertEqual(result["full"]["status"], "success" if broken == sibling_jobs else "unknown")
        self.hub.broken = None
        observation = github_bus.candidate_pr_observation(self.hub.REPO, 638)
        observation["statusCheckRollup"].append({"name": "external", "status": "COMPLETED", "conclusion": "FAILURE"})
        self.assertEqual(github_bus.candidate_check_status(self.hub.REPO, observation)["ci_status"], "failure")

    def test_required_jobs_without_any_run_links_cannot_prove_a_pass(self):
        self.hub.profile_runs()
        observation = github_bus.candidate_pr_observation(self.hub.REPO, 638)
        # No Actions link means the PR query did not initiate a runs lookup.
        observation.pop("workflowRuns")
        for row in observation["statusCheckRollup"]:
            row.pop("detailsUrl")
            row.pop("workflowName")
        self.assertEqual(github_bus.candidate_ci_status(observation)[0], "running")
        self.assertEqual(github_bus.candidate_check_status(self.hub.REPO, observation)["ci_status"], "running")

    def test_every_required_job_must_succeed_on_this_sha(self):
        for event in ("workflow_dispatch", "pull_request"):
            for name in FULL:
                for value in ("missing", "skipped", "neutral", "cancelled", "failure", "timed_out", None, "other SHA"):
                    with self.subTest(event=event, name=name, value=value):
                        self.reset()
                        jobs = dict.fromkeys(FULL, "success")
                        if value == "missing":
                            del jobs[name]
                        elif value != "other SHA":
                            jobs[name] = value
                        run = self.hub.add_run(event, jobs, run_status="completed" if value else "in_progress",
                                               conclusion="success")
                        if value == "other SHA":
                            next(j for j in self.hub.jobs[run["id"]] if j["name"] == name)["head_sha"] = "b" * 40
                        checks = self.read()
                        self.assertNotEqual(checks["ci_status"], "success")
                        self.assertEqual(checks["full"]["status"], {
                            "cancelled": "cancelled", "failure": "failure", "timed_out": "failure", None: "running",
                        }.get(value, "incomplete"))

    def test_a_complete_full_check_passes_from_any_event(self):
        for event in ("workflow_dispatch", "pull_request"):
            with self.subTest(event=event):
                self.reset()
                run = self.hub.add_run(event, dict.fromkeys(FULL, "success"))
                checks = self.read()
                self.assertEqual((checks["ci_status"], checks["ci_run_url"]), ("success", run["html_url"]))

    def test_quick_check_alone_leaves_the_candidate_reviewable_but_unproven(self):
        self.hub.quick_run()
        checks = self.read()
        self.assertEqual((checks["ci_status"], checks["quick"]["status"], checks["full"]["status"]),
                         ("queued", "success", "not_started"))
        # The generic rollup is green here, which is why it is not merge evidence.
        observation = github_bus.candidate_pr_observation(self.hub.REPO, 5)
        self.assertEqual(github_bus.candidate_ci_status(observation)[0], "success")

    def test_quick_check_states(self):
        for jobs, status, expected in (({QUICK[0]: "failure"}, "completed", ("failure", "failure")),
                                       ({QUICK[0]: None}, "in_progress", ("running", "running")),
                                       ({QUICK[0]: "cancelled"}, "completed", ("queued", "cancelled")),
                                       ({}, "queued", ("running", "not_run"))):
            with self.subTest(jobs=jobs):
                self.reset()
                self.hub.add_run("pull_request", jobs, run_status=status, conclusion=jobs.get(QUICK[0]))
                checks = self.read()
                self.assertEqual((checks["ci_status"], checks["quick"]["status"]), expected)

    def test_a_run_of_another_sha_workflow_or_branch_is_not_evidence(self):
        for fields in ({"head": "b" * 40}, {"path": ".github/workflows/other.yml"}, {"head_branch": "other"}):
            with self.subTest(fields=fields):
                self.reset()
                self.hub.quick_run()
                self.hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "success"), **fields)
                checks = self.read()
                self.assertNotEqual(checks["ci_status"], "success")
                self.assertEqual(checks["full"]["status"], "not_started")

    def test_the_newest_conclusive_full_run_decides(self):
        success, failed = dict.fromkeys(FULL, "success"), {**dict.fromkeys(FULL, "success"), FULL[0]: "failure"}
        cancelled = dict.fromkeys(FULL, "cancelled")
        for older, newer, expected in ((failed, success, "success"), (success, failed, "failure"),
                                       (success, cancelled, "success"), (cancelled, success, "success"),
                                       (cancelled, cancelled, "queued")):
            with self.subTest(older=older[FULL[0]], newer=newer[FULL[0]]):
                self.reset()
                for jobs in (older, newer):
                    self.hub.now += timedelta(minutes=1)
                    self.hub.add_run("workflow_dispatch", jobs, conclusion=jobs[FULL[0]])
                self.assertEqual(self.read()["ci_status"], expected)

    def test_a_dispatched_run_without_every_job_goes_back_to_the_author(self):
        self.hub.quick_run()
        self.hub.add_run("workflow_dispatch", dict.fromkeys(FULL[1:], "success"))
        checks = self.read()
        self.assertEqual((checks["ci_status"], checks["detail"]), ("failure", f"{FULL[0]}=missing"))

    def test_older_failed_quick_only_run_does_not_mask_newer_passing_quick_run(self):
        self.hub.quick_run(conclusion="failure")
        self.hub.now += timedelta(minutes=1)
        self.hub.quick_run(conclusion="success")
        checks = self.read()
        self.assertEqual((checks["ci_status"], checks["quick"]["status"], checks["full"]["status"]),
                         ("queued", "success", "not_started"))

    def test_quick_only_run_with_failed_unlisted_job_is_reported_as_failure(self):
        self.hub.add_run(
            "pull_request",
            {**dict.fromkeys(QUICK, "success"), **dict.fromkeys(FULL, "skipped"), "other": "failure"},
            conclusion="failure",
        )
        checks = self.read()
        self.assertEqual((checks["ci_status"], checks["quick"]["status"], checks["full"]["status"]),
                         ("failure", "success", "failure"))

    def test_failed_lookups_and_an_unusable_policy_prove_nothing(self):
        self.hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
        for broken in ("runs", "jobs"):
            with self.subTest(broken=broken):
                github_bus._FINISHED_RUN_JOBS.clear()
                self.hub.broken = broken
                checks = self.read()
                self.assertEqual((checks["ci_status"], checks["full"]["status"]), ("running", "unknown"))
        self.hub.broken = None
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "config/ci-check-policy.json"
            path.parent.mkdir()
            for text in (None, "{", "[]", json.dumps({**POLICY, "full_checks": []}),
                         json.dumps({**POLICY, "quick_checks": FULL[:1]}), json.dumps({**POLICY, "workflow": "../x.yml"})):
                with self.subTest(policy=text), mock.patch.object(github_bus, "SOURCE_ROOT", Path(root)):
                    if text is not None:
                        path.write_text(text)
                    self.assertEqual(self.read()["full"]["status"], "unknown")
                    self.assertEqual(self.read()["ci_status"], "running")

    def test_another_workflow_on_the_head_still_counts(self):
        self.hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
        for conclusion, expected in (("failure", "failure"), (None, "running"), ("success", "success"),
                                     ("skipped", "success")):
            with self.subTest(conclusion=conclusion):
                other = self.hub.add_run("pull_request", {"windows evidence": conclusion}, workflow_id=8,
                                         path=".github/workflows/windows.yml", conclusion=conclusion,
                                         run_status="completed" if conclusion else "in_progress")
                self.assertEqual(self.read()["ci_status"], expected)
                self.hub.runs.remove(other)

    def test_open_gate_for_visible_and_hidden_extra_workflows(self):
        self.hub.quick_run()
        full = self.hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
        for event, visible, result in itertools.product(
                ("pull_request", "workflow_dispatch"), (True, False), ("success", "failure", "cancelled", None)):
            with self.subTest(event=event, visible=visible, result=result):
                extra = self.hub.add_run(event, {"probe": result}, conclusion=result, workflow_id=41,
                                         path=".github/workflows/extra.yml",
                                         run_status="completed" if result else "in_progress")
                self.hub.hidden_run = None if visible else extra["id"]
                checks = self.read()
                expected = "success" if not visible or result == "success" else ("failure" if result else "running")
                self.assertEqual(checks["ci_status"], expected)
                self.assertEqual(checks["full"]["url"], full["html_url"])
                self.hub.runs.remove(extra)

    def test_a_finished_run_is_read_once_per_attempt(self):
        run = self.hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "failure"), conclusion="failure")
        jobs = ["api", f"repos/{self.hub.REPO}/actions/runs/1/jobs?filter=latest&per_page=100"]
        self.assertEqual([self.read()["ci_status"] for _ in range(3)], ["failure"] * 3)
        self.assertEqual(self.hub.count(*jobs), 1)
        self.hub.finish(run)
        run["run_attempt"] = 2
        self.assertEqual(self.read()["ci_status"], "success")
        self.assertEqual(self.hub.count(*jobs), 2)

    def test_workflow_run_attempt_ordering_for_reruns_and_controls(self):
        full_ok = dict.fromkeys(FULL, "success")
        # Older run rerun (attempt 2) in_progress or failure supersedes newer-created success.
        for conclusion, expected_ci, expected_full in (
            (None, "running", "running"),
            ("failure", "failure", "failure"),
        ):
            with self.subTest(case="older_rerun_attempt_2", conclusion=conclusion):
                self.reset()
                r1 = self.hub.add_run("pull_request", full_ok)
                self.hub.now += timedelta(minutes=1)
                self.hub.add_run("workflow_dispatch", full_ok)
                self.hub.now += timedelta(minutes=1)
                stamp = self.hub.now.isoformat()
                self.hub.set_jobs(
                    r1,
                    dict.fromkeys(FULL, conclusion),
                    status="completed" if conclusion else "in_progress",
                    conclusion=conclusion,
                    run_attempt=2,
                    run_started_at=stamp,
                    updated_at=stamp,
                )
                checks = self.read()
                self.assertEqual((checks["ci_status"], checks["full"]["status"]), (expected_ci, expected_full))

        # Active attempt 3 rerun with older run_started_at but newer updated_at supersedes r2.
        with self.subTest(case="older_rerun_attempt_3_active_updated_at"):
            self.reset()
            t0 = self.hub.now
            r1 = self.hub.add_run("workflow_dispatch", full_ok)
            t1 = t0 + timedelta(minutes=1)
            t2 = t0 + timedelta(minutes=2)
            t3 = t0 + timedelta(minutes=3)
            self.hub.now = t2
            self.hub.add_run(
                "workflow_dispatch",
                full_ok,
                run_started_at=t2.isoformat(),
                updated_at=t2.isoformat(),
            )
            self.hub.set_jobs(
                r1,
                dict.fromkeys(FULL, None),
                status="in_progress",
                conclusion=None,
                run_attempt=3,
                run_started_at=t1.isoformat(),
                updated_at=t3.isoformat(),
            )
            checks = self.read()
            self.assertEqual((checks["ci_status"], checks["full"]["status"]), ("running", "running"))

        # Positive control: slow historical failure (attempt 1) is still superseded by newer success.
        with self.subTest(case="slow_historical_failure_superseded"):
            self.reset()
            t0 = self.hub.now
            t1 = t0 + timedelta(minutes=1)
            t2 = t0 + timedelta(minutes=2)
            t10 = t0 + timedelta(minutes=10)
            self.hub.add_run(
                "workflow_dispatch",
                dict.fromkeys(FULL, "failure"),
                conclusion="failure",
                run_attempt=1,
                run_started_at=t0.isoformat(),
                updated_at=t10.isoformat(),
            )
            self.hub.now = t1
            self.hub.add_run(
                "workflow_dispatch",
                full_ok,
                run_attempt=1,
                run_started_at=t1.isoformat(),
                updated_at=t2.isoformat(),
            )
            self.assertEqual(self.read()["ci_status"], "success")

        # Positive control: historical failed rerun (attempt 2) is superseded by newer run r2.
        with self.subTest(case="historical_failed_rerun_superseded"):
            self.reset()
            t0 = self.hub.now
            t1 = t0 + timedelta(minutes=1)
            t2 = t0 + timedelta(minutes=2)
            t3 = t0 + timedelta(minutes=3)
            t5 = t0 + timedelta(minutes=5)
            self.hub.add_run(
                "workflow_dispatch",
                dict.fromkeys(FULL, "failure"),
                conclusion="failure",
                run_attempt=2,
                run_started_at=t1.isoformat(),
                updated_at=t5.isoformat(),
            )
            self.hub.now = t2
            self.hub.add_run(
                "workflow_dispatch",
                full_ok,
                run_attempt=1,
                run_started_at=t2.isoformat(),
                updated_at=t3.isoformat(),
            )
            self.assertEqual(self.read()["ci_status"], "success")

        # Positive control: newer quick-only run does not replace older full check success.
        for event in ("pull_request", "workflow_dispatch"):
            with self.subTest(case="newer_quick_does_not_replace_full", event=event):
                self.reset()
                self.hub.add_run(event, full_ok)
                self.hub.now += timedelta(minutes=2)
                self.hub.quick_run()
                checks = self.read()
                self.assertEqual((checks["ci_status"], checks["full"]["status"]), ("success", "success"))


class FullCheckAfterApprovalTests(DispatchEnvironmentIsolation, unittest.TestCase):
    """Real board transactions, Git commits and bus sync; only GitHub and the clock are doubles."""

    BRANCH = "codex/tool"

    def git(self, *args):
        return subprocess.run(
            ["git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", *args],
            cwd=self.root, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self):
        self.git("commit", "--allow-empty", "-m", "Candidate", "-m", "LLM-Agent: Codex")
        return self.git("rev-parse", "HEAD")

    def setUp(self):
        super().setUp()
        github_bus._FINISHED_RUN_JOBS.clear()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = {
            "paths": {key: str(self.root / name) for key, name in (
                ("status_file", "ai-status.json"), ("activity_log", "activity.jsonl"),
                ("github_bus_state", "bus.json"), ("approval_queue", "approvals.json"), ("state_file", "state.json"))},
            "agents": {name.lower(): {"id": name.lower(), "display_name": name, "provider": name.lower()}
                       for name in ("Codex", "Codex2")},
            "github_bus": {"enabled": True, "repo": FakeGitHub.REPO, "default_branch": "dev",
                           "auto_merge": {"enabled": True}},
        }
        self.enterContext(mock.patch("control_plane.infra.review_source.load_config", return_value=self.config))
        self.git("init", "-q", "-b", "dev")
        self.git("commit", "--allow-empty", "-qm", "Base")
        self.git("switch", "-qc", self.BRANCH)
        self.sha = self.commit()
        self.board = self.root / "ai-status.json"
        self.board.write_text(json.dumps({"sprint": "test", "objective": "Full check", "tasks": [{
            "id": "CARD", "owner": "Codex", "reviewer": "Codex2", "status": "in_progress", "title": "Card",
            "phase": "test", "task_class": "implementation", "candidate_lifecycle_version": 1,
            "mutates_canonical": True, "depends_on": [], "artifacts": [], "acceptance": [],
            "required_acceptance": ["operational_acceptance_sha"],
            "eligible_agents": {"owner": ["Codex"], "reviewer": ["Codex2"]}}]}))
        self.hub = FakeGitHub(self.sha, self.BRANCH)
        self.hub.read_state = self.bus
        self.enterContext(mock.patch.object(github_bus, "run_gh", side_effect=self.hub.gh))
        self.enterContext(mock.patch.object(github_bus, "_iso_now_dt", side_effect=lambda: self.hub.now))
        self.enterContext(mock.patch.object(
            github_bus, "utc_now", side_effect=lambda: self.hub.now.strftime("%Y-%m-%dT%H:%M:%SZ")))
        self.premerge = self.enterContext(mock.patch.object(
            github_bus, "integrates_cleanly_with_dev", return_value=(True, "suite passed")))

    def call(self, command, *args, actor, **env):
        result = run_task_board_command(self.config, command, ["CARD", *args], environ={"AI_NAME": actor, **env})
        self.assertTrue(result.ok, result.error)

    def handoff(self):
        self.call("handoff", "Codex2", "Quick check passed", actor="Codex", CANDIDATE_SHA=self.sha,
                  CANDIDATE_BRANCH=self.BRANCH, PR_URL=self.hub.pr["url"])

    def approve(self):
        self.call("approve", "Reviewed this SHA", actor="Codex2", REVIEWED_SHA=self.sha)

    def bus(self):
        path = self.root / "bus.json"
        return json.loads(path.read_text())["tasks"]["CARD"] if path.exists() else {}

    def task(self):
        return json.loads(self.board.read_text())["tasks"][0]

    def sync(self, seconds=31):
        self.hub.now += timedelta(seconds=seconds)
        github_bus.sync_github_bus(self.config, {})
        self.assertIsNone(json.loads((self.root / "bus.json").read_text())["last_error"])
        return self.task()

    def next_agent(self):
        decision = resolve_dispatch_target(self.task(), {"CARD": self.task()}, ReadyDispatchPolicy())
        return decision and (decision.target_agent, decision.reason.value)

    def events(self, *types):
        rows = [json.loads(line) for line in (self.root / "activity.jsonl").read_text().splitlines()]
        return [row for row in rows if row["type"] in types]

    def shown(self, task):
        return tuple(task.get(key) for key in ("status", "ci_status", "quick_check_status", "full_check_status"))

    def approved_after_quick(self):
        self.hub.quick_run()
        self.handoff()
        self.sync()
        self.approve()

    def test_same_sha_two_prs_sync_only_the_approved_generation_once(self):
        _, current = self.hub.profile_runs()
        self.handoff()
        binding = self.task()["candidate_review_handoff"]
        for _ in range(2):
            self.assertEqual(self.shown(self.sync()), ("review", "success", "not_run", "success"))
        self.assertEqual(self.hub.merges, 0)
        self.approve()
        self.assertEqual(self.sync()["status"], "integrating")
        accepted = self.sync()
        self.assertEqual((accepted["status"], accepted["merge_sha"]), ("acceptance", "e" * 40))
        self.assertEqual(accepted["candidate_review_handoff"], binding)
        self.assertEqual({key: accepted[key] for key in binding}, binding)
        self.assertEqual((accepted["reviewed_sha"], accepted["ci_sha"]), (self.sha, self.sha))
        self.assertEqual((accepted["ci_run_url"], accepted["full_check_run_url"]), (current["html_url"],) * 2)
        for _ in range(3):
            self.assertEqual(self.sync(), accepted)
        self.assertEqual((self.hub.dispatches, self.hub.merges), (0, 1))
        self.assertEqual(len(self.events("candidate_auto_merge_requested")), 1)

    def test_other_pr_alone_then_failed_own_run_never_advances_the_card(self):
        _, current = self.hub.profile_runs()
        self.hub.runs.remove(current)
        self.handoff()
        for _ in range(2):
            self.assertEqual(self.shown(self.sync()), ("review", "running", "not_run", "not_started"))
        self.approve()
        self.hub.runs.append(current)
        self.hub.finish(current, "failure", **{FULL[0]: "failure"})
        self.assertEqual(self.shown(self.sync()), ("in_progress", "failure", "not_run", "failure"))
        self.assertEqual((self.hub.dispatches, self.hub.merges), (0, 0))

    def test_cross_branch_rerun_during_premerge_then_head_change_requires_new_review(self):
        previous, _ = self.hub.profile_runs()
        self.handoff()
        self.approve()
        generation = self.task()["candidate_generation"]

        def rerun(*_):
            # Run metadata has moved ahead of the previous attempt's six green rows.
            previous.update(run_attempt=2, run_started_at=self.hub.now.isoformat(),
                            status="in_progress", conclusion=None)
            return True, "ok"

        self.premerge.side_effect = rerun
        self.sync()
        self.premerge.assert_called_once()
        self.assertTrue(self.events("candidate_auto_merge_deferred"))
        for _ in range(2):
            task = self.sync()
            self.assertEqual(self.shown(task), ("integrating", "running", "not_run", "success"))
            self.assertEqual((task["candidate_generation"], task["reviewed_sha"]), (generation, self.sha))
        self.hub.pr["headRefOid"] = self.commit()
        self.hub.profile_runs()
        for _ in range(2):
            task = self.sync()
            self.assertEqual(task["status"], "in_progress")
            for key in ("candidate_sha", "reviewed_sha", "ci_sha", "merge_sha"):
                self.assertNotIn(key, task)
        self.assertEqual((self.hub.dispatches, self.hub.merges), (0, 0))

    def _closed_run_without_links(self):
        previous, current = self.hub.profile_runs()
        self.handoff()
        self.approve()
        self.assertEqual(self.sync()["status"], "integrating")
        self.assertEqual(self.hub.merges, 1)
        self.assertEqual(self.task()["full_check_run_url"], current["html_url"])
        self.assertEqual(self.task()["ci_run_url"], current["html_url"])
        repo = {"full_name": self.hub.REPO}
        current.update(pull_requests=[], repository=repo, head_repository=repo,
                       updated_at=self.hub.now.isoformat())
        return previous, current, self._merged_pr(638, previous["created_at"])

    def _merged_pr(self, number, created_at):
        repo = {"full_name": self.hub.REPO}
        pr = {"number": number, "html_url": self.hub.pr["url"], "state": "closed", "draft": False,
              "created_at": created_at, "merged_at": self.hub.now.isoformat(),
              "merge_commit_sha": self.hub.pr["mergeCommit"]["oid"],
              "base": {"ref": "dev", "repo": repo},
              "head": {"ref": self.BRANCH, "sha": self.sha, "repo": repo}}
        self.hub.history = [[pr]]
        return pr

    def _earlier_pr(self, pr, number=575):
        return dict(pr, number=number, html_url=f"https://github.com/{self.hub.REPO}/pull/{number}",
                    created_at="2026-12-26T14:00:00Z", closed_at="2026-12-27T00:59:59Z",
                    merged_at="2026-12-27T00:59:59Z", merge_commit_sha="d" * 40,
                    head=dict(pr["head"], sha=f"{number:040x}"))

    def test_deleted_link_recovers_after_earlier_pr_on_reused_branch(self):
        _, current, pr = self._closed_run_without_links()
        self.hub.history = [[pr, self._earlier_pr(pr)]]
        binding = self.task()["candidate_review_handoff"]
        self.hub.broken = "history"
        self._assert_unknown_source()
        self.hub.broken = None
        observation = github_bus.candidate_pr_observation(self.hub.REPO, pr["number"])
        accepted = self.sync()
        self.assertEqual(self.shown(accepted), ("acceptance", "success", "not_run", "success"))
        self.assertEqual(accepted["merge_sha"], pr["merge_commit_sha"])
        self.assertEqual(accepted["candidate_review_handoff"], binding)
        self.assertEqual((accepted["ci_run_url"], accepted["full_check_run_url"]), (current["html_url"],) * 2)
        for _ in range(3):
            self.assertEqual(self.sync(), accepted)
        self.assertEqual((self.hub.dispatches, self.hub.merges), (0, 1))
        self.assertEqual(github_bus.candidate_pr_observation(self.hub.REPO, pr["number"]), observation)

    def test_deleted_link_reused_branch_keeps_original_observation_unverified(self):
        _, _, pr = self._closed_run_without_links()
        self.hub.history = [[pr, dict(self._earlier_pr(pr), closed_at="2026-12-27T08:59:59+08:00")]]
        observation = github_bus.candidate_pr_observation(self.hub.REPO, pr["number"])
        original = copy.deepcopy(observation)
        verified = github_bus._merged_source(self.config, self.hub.REPO, self.bus(), self.task(), observation)
        self.assertEqual(github_bus.candidate_check_status(self.hub.REPO, verified)["ci_status"], "success")
        self.assertEqual(observation, original)
        self.assertEqual(github_bus.candidate_check_status(self.hub.REPO, observation)["full"]["status"], "unknown")

    def _assert_unknown_source(self):
        pending = self.sync()
        self.assertEqual(self.shown(pending), ("integrating", "running", "unknown", "unknown"))
        self.assertFalse(pending.get("merge_sha"))
        self.assertEqual((self.hub.dispatches, self.hub.merges), (0, 1))

    def test_deleted_link_rejects_ambiguous_or_incomplete_earlier_pr(self):
        _, _, pr = self._closed_run_without_links()
        old = self._earlier_pr(pr)
        head, base = old["head"], old["base"]
        foreign = {"full_name": "other/project"}
        for change in (
            dict(state="open"), dict(closed_at=pr["created_at"]), dict(closed_at="2026-12-27T01:01:00Z"),
            dict(created_at=pr["created_at"]), dict(closed_at=None), dict(closed_at="2026-12-26"),
            dict(merged_at=pr["merged_at"]), dict(number=pr["number"]), dict(html_url=pr["html_url"]),
            dict(head=dict(head, sha=self.sha)), dict(head=dict(head, sha="bad")),
            dict(head=dict(head, ref="other")), dict(head=dict(head, repo=foreign)),
            dict(base=dict(base, repo=foreign)), dict(base=dict(base, ref="main")),
            dict(head={"ref": self.BRANCH, "repo": head["repo"]}),
            dict(closed_at="2026-12-27T09:00:00+08:00"), dict(closed_at="2026-12-27T00:59Z", merged_at=None),
        ):
            with self.subTest(change=change):
                self.hub.history = [[pr, dict(old, **change)]]
                self._assert_unknown_source()
        for field in ("number", "html_url", "state", "created_at", "closed_at", "merged_at", "head", "base"):
            with self.subTest(missing=field):
                self.hub.history = [[pr, {k: v for k, v in old.items() if k != field}]]
                self._assert_unknown_source()
        self.hub.history = [[dict(old, merged_at=None, merge_commit_sha=None), pr]]
        self.assertEqual(self.sync()["status"], "acceptance")

    def test_deleted_link_checks_every_page_of_branch_history(self):
        _, _, pr = self._closed_run_without_links()
        first = [pr] + [self._earlier_pr(pr, n) for n in range(1, 100)]
        old = self._earlier_pr(pr)
        for last in (None, [], [None], [pr], [first[1]], [dict(old, state="open")],
                     [dict(old, head=dict(old["head"], sha=self.sha))]):
            with self.subTest(last=last):
                self.hub.history = [first, last]
                self._assert_unknown_source()
        self.hub.history = [[pr], [old]]
        self._assert_unknown_source()  # A non-final page was truncated.
        self.hub.history = [[old, *first[1:]], [pr]]
        self.assertEqual(self.sync()["status"], "acceptance")

    def test_deleted_link_requires_run_created_strictly_inside_pr_lifetime(self):
        _, current, pr = self._closed_run_without_links()
        self.hub.history = [[pr, self._earlier_pr(pr)]]
        for created in ("2026-12-27T00:59:59Z", pr["created_at"], pr["merged_at"]):
            with self.subTest(created=created), mock.patch.dict(current, created_at=created):
                self._assert_unknown_source()
        self.assertEqual(self.sync()["status"], "acceptance")

    def test_deleted_link_rechecks_the_exact_auto_merged_run(self):
        previous, current, _ = self._closed_run_without_links()
        self.hub.broken = "history"
        pending = self.sync()
        self.assertEqual(self.shown(pending), ("integrating", "running", "unknown", "unknown"))
        self.assertFalse(pending.get("merge_sha"))
        self.hub.broken = None
        accepted = self.sync()
        self.assertEqual((accepted["status"], accepted["merge_sha"]), ("acceptance", "e" * 40))
        self.assertEqual(accepted["ci_run_url"], current["html_url"])
        self.assertEqual(accepted["full_check_status"], "success")
        self.assertEqual(self.sync(), accepted)
        self.assertEqual((self.hub.dispatches, self.hub.merges), (0, 1))
        self.assertEqual(current["pull_requests"], [])
        self.assertEqual(previous["pull_requests"], [{"number": 623}])

    def test_deleted_link_requires_unique_source_branch_and_matching_merge(self):
        previous, current, pr = self._closed_run_without_links()
        for history in ([], [[]], [[pr], [dict(pr, number=639)]], [[None]], [{"items": [pr]}],
                        [[dict(pr, state="open")]], [[dict(pr, draft=True)]],
                        [[dict(pr, number=623)]], [[dict(pr, merge_commit_sha="f" * 40)]],
                        [[dict(pr, merged_at=previous["created_at"])]],
                        [[dict(pr, head=dict(pr["head"], ref="other"))]],
                        [[dict(pr, head=dict(pr["head"], sha="a" * 40))]],
                        [[dict(pr, head=dict(pr["head"], repo={"full_name": "other/project"}))]],
                        [[dict(pr, base=dict(pr["base"], ref="main"))]]):
            self.hub.history = history
            with self.subTest(history=history):
                task = self.sync()
                self.assertEqual(task["status"], "integrating")
                self.assertNotEqual(task["ci_status"], "success")
                self.assertFalse(task.get("merge_sha"))
        self.hub.history = [[pr]]
        for mutation in (dict(run_attempt=2), dict(pull_requests=[{"number": 623}]),
                         dict(conclusion="failure"), dict(head_repository={"full_name": "other/project"}),
                         dict(updated_at="2099-01-01T00:00:00Z"), dict(event="push", status="in_progress")):
            with self.subTest(mutation=mutation), mock.patch.dict(current, mutation):
                self.assertEqual(self.sync()["status"], "integrating")
        with mock.patch.dict(previous, pull_requests=[]):
            self.assertEqual(self.sync()["status"], "integrating")
        self.assertEqual(self.sync()["status"], "acceptance")

    def test_deleted_link_cannot_substitute_jobs_or_another_attempt(self):
        previous, current, _ = self._closed_run_without_links()
        for run in (previous, current):
            jobs = self.hub.jobs[run["id"]]
            for mutation in ({"conclusion": "failure"}, {"head_sha": "a" * 40}, {"run_attempt": 2}):
                github_bus._FINISHED_RUN_JOBS.clear()
                with self.subTest(run=run["id"], change=mutation), mock.patch.dict(jobs[0], mutation):
                    self.assertEqual(self.sync()["status"], "integrating")
            github_bus._FINISHED_RUN_JOBS.clear()
        with mock.patch.dict(self.hub.jobs, {current["id"]: self.hub.jobs[current["id"]][:-1]}):
            self.assertEqual(self.sync()["status"], "integrating")
        github_bus._FINISHED_RUN_JOBS.clear()
        self.assertEqual(self.sync()["status"], "acceptance")

    def test_deleted_link_requires_the_recorded_attempt_and_generation(self):
        _, current, _ = self._closed_run_without_links()
        observation = github_bus.candidate_pr_observation(self.hub.REPO, 638)
        original = copy.deepcopy(observation)
        task, entry = self.task(), self.bus()

        def source(t=task, e=entry, ob=observation):
            return github_bus._merged_source(self.config, self.hub.REPO, e, t, ob)

        self.hub.calls.clear()
        for mutation in (dict(status="review"), dict(reviewed_sha="a" * 40), dict(ci_sha=None),
                         dict(candidate_branch="other"), dict(full_check_run_url=""),
                         dict(ci_run_url=current["html_url"] + "0"), dict(candidate_generation="replacement"),
                         dict(pr_url=self.hub.pr["url"].replace("638", "623"))):
            with self.subTest(fields=list(mutation)):
                self.assertIs(source(t=dict(task, **mutation)), observation)
        for fields in (dict(owner="replacement"), dict(reviewer="replacement"), dict(reviewer=task["owner"])):
            with self.subTest(handoff=fields):
                handoff = dict(task["candidate_review_handoff"], **fields)
                self.assertIs(source(t=dict(task, candidate_review_handoff=handoff)), observation)
        self_review = dict(task, reviewer=task["owner"])
        self_review["candidate_review_handoff"] = dict(task["candidate_review_handoff"], reviewer=task["owner"])
        self.assertIs(source(t=self_review), observation)
        self.assertIs(source(e=dict(entry, auto_merge=None)), observation)
        marker = entry["auto_merge"]
        for mutation in (
            dict(outcome="refused"),
            dict(candidate_sha="a" * 40),
            dict(candidate_generation="replacement"),
            dict(branch="other/branch"),
            dict(pr_number=623),
            dict(pr_url=self.hub.pr["url"].replace("638", "623")),
            dict(full_check_run_url=current["html_url"] + "0"),
        ):
            with self.subTest(auto_merge=mutation):
                self.assertIs(source(e=dict(entry, auto_merge={**marker, **mutation})), observation)
        for state in ("OPEN", "CLOSED"):
            ob = dict(observation, state=state)
            self.assertIs(source(ob=ob), ob)
        self.assertFalse(any("/pulls?" in str(call) for call in self.hub.calls))
        self.assertEqual(observation, original)
        self.assertEqual(github_bus.candidate_check_status(self.hub.REPO, source())["ci_status"], "success")
        self.assertEqual(observation, original)
        self.assertNotEqual(github_bus.candidate_check_status(self.hub.REPO, observation)["ci_status"], "success")

    def test_deleted_link_never_masks_a_newer_run_without_visible_jobs(self):
        _, current, _ = self._closed_run_without_links()
        self.hub.add_run("pull_request", run_status="in_progress", pull_requests=[{"number": 638}])
        self.assertGreater(self.hub.runs[-1]["id"], current["id"])
        self.assertEqual(self.sync()["status"], "integrating")
        self.assertFalse(self.task().get("merge_sha"))

    def test_deleted_link_waits_for_every_extra_job_in_rollup(self):
        _, current, _ = self._closed_run_without_links()
        extra = self.hub.add_run("workflow_dispatch", {"one": "success", "two": "success"},
                                 workflow_id=41, path=".github/workflows/extra.yml")
        self.hub.hidden_job = self.hub.jobs[extra["id"]][-1]["id"]
        for _ in range(2):
            pending = self.sync()
            self.assertEqual(pending["status"], "integrating")
            self.assertFalse(pending.get("merge_sha"))
            self.assertEqual(pending["ci_run_url"], current["html_url"])
        self.hub.hidden_job = None
        self.assertEqual(self.sync()["status"], "acceptance")
        self.assertEqual((self.hub.dispatches, self.hub.merges), (0, 1))

    def test_deleted_link_requires_rollup_for_other_workflows_on_the_same_head(self):
        self._closed_run_without_links()
        extra = self.hub.add_run("pull_request", workflow_id=41, path=".github/workflows/ux5-uat-edge-windows.yml",
                                 pull_requests=[{"number": 638}], conclusion="failure")
        for status, result in (("completed", "failure"), ("queued", None)):
            with self.subTest(status=status), mock.patch.dict(extra, status=status, conclusion=result):
                self.assertEqual(self.sync()["status"], "integrating")
                self.assertFalse(self.task().get("merge_sha"))
        extra.update(event="workflow_dispatch", pull_requests=[], path=".github/workflows/ux5-foundation-windows.yml")
        for status, result in (("completed", "failure"), ("queued", None)):
            # Unlike a PR run, a separate dispatch must have a rollup row to count.
            self.hub.set_jobs(extra, {"evidence": result}, status=status, conclusion=result)
            with self.subTest(dispatch=status):
                self.assertEqual(self.sync()["status"], "integrating")
                self.assertFalse(self.task().get("merge_sha"))
        self.hub.set_jobs(extra, {})
        self.assertEqual(self.sync()["status"], "acceptance")

    def _extra_run(self, jobs=("chrome", "edge"), **fields):
        """Another pull_request workflow on the merged head, as GitHub returns it after the merge."""
        repo = {"full_name": self.hub.REPO}
        fields = {"workflow_id": 41, "path": ".github/workflows/ux5-audit-browser.yml", "pull_requests": [],
                  "repository": repo, "head_repository": repo, "updated_at": self.hub.now.isoformat(),
                  "created_at": self.hub.runs[-1]["created_at"], **fields}
        return self.hub.add_run("pull_request", dict.fromkeys(jobs, "success"), **fields)

    def test_deleted_links_of_two_workflows_settle_once(self):
        previous, current, pr = self._closed_run_without_links()
        self.hub.runs.remove(previous)
        extra = self._extra_run()
        observation = github_bus.candidate_pr_observation(self.hub.REPO, pr["number"])
        original = copy.deepcopy(observation)
        accepted = self.sync()
        self.assertEqual(self.shown(accepted), ("acceptance", "success", "not_run", "success"), accepted["next"])
        self.assertEqual(accepted["merge_sha"], pr["merge_commit_sha"])
        self.assertEqual((accepted["ci_run_url"], accepted["full_check_run_url"]), (current["html_url"],) * 2)
        for _ in range(3):
            self.assertEqual(self.sync(), accepted)
        self.assertEqual((self.hub.dispatches, self.hub.merges), (0, 1))
        self.assertEqual(len(self.events("candidate_auto_merge_requested")), 1)
        board_events = map(json.loads, (self.root / "ai-activity-log.jsonl").read_text().splitlines())
        reconciled = [event["merge_sha"] for event in board_events
                      if event["type"] == "candidate_reconciled" and event.get("merge_sha")]
        self.assertEqual(reconciled, [pr["merge_commit_sha"]])
        self.assertEqual([run["pull_requests"] for run in (current, extra)], [[], []])
        self.assertEqual(github_bus.candidate_pr_observation(self.hub.REPO, pr["number"]), original)

    def _verdict(self):
        """Judge the merged PR as sync does, and prove the API rows were left alone."""
        github_bus._FINISHED_RUN_JOBS.clear()
        number = int(self.hub.pr["url"].split("/")[-1])
        observation = github_bus.candidate_pr_observation(self.hub.REPO, number)
        original = copy.deepcopy(observation)
        verified = github_bus._merged_source(self.config, self.hub.REPO, self.bus(), self.task(), observation)
        result = github_bus.candidate_check_status(self.hub.REPO, verified)
        self.assertEqual(observation, original)
        self.assertEqual({k: v for k, v in verified.items() if k != "_verified_merged_source"}, original)
        return result["ci_status"], result["full"]["status"]

    def test_deleted_links_matrix_of_workflows_links_duplicates_and_history(self):
        previous, current, pr = self._closed_run_without_links()
        linked = [{"number": 638}]
        extras = [self._extra_run(workflow_id=40 + n, path=f".github/workflows/extra-{n}.yml") for n in range(3)]
        for count, own_link, extra_link, duplicate, history in itertools.product(
                range(4), ([], linked), ([], linked), (False, True), ([[pr]], [[pr, self._earlier_pr(pr)]])):
            with self.subTest(extras=count, own=own_link, extra=extra_link, duplicate=duplicate, prs=len(history[0])):
                self.hub.runs = [*([previous] if duplicate else []), current, *extras[:count]]
                self.hub.history = history
                current["pull_requests"] = own_link
                for extra in extras:
                    extra["pull_requests"] = extra_link
                self.assertEqual(self._verdict(), ("success", "success"))
        # Links may also disappear from only some of the other workflows.
        extras[0]["pull_requests"] = []
        self.assertEqual(self._verdict(), ("success", "success"))
        # One unproven workflow among several keeps the candidate waiting.
        with mock.patch.dict(extras[0], created_at=pr["created_at"]):
            self.assertEqual(self._verdict()[0], "running")

    def test_merged_extra_workflow_cannot_disappear_from_the_rollup(self):
        previous, current, pr = self._closed_run_without_links()
        self.hub.runs.remove(previous)
        linked = [{"number": pr["number"]}]
        current["pull_requests"] = linked
        extra = self._extra_run(jobs=())
        for links, status in itertools.product(([], linked), ("queued", "in_progress", "completed")):
            with self.subTest(links=links, status=status), mock.patch.dict(
                    extra, pull_requests=links, status=status, conclusion="success" if status == "completed" else None):
                pending = self.sync()
                self.assertEqual(self.shown(pending), ("integrating", "running", "not_run", "success"))
                self.assertFalse(pending.get("merge_sha"))
        self.hub.set_jobs(extra, {"chrome": "success", "edge": "success"})
        accepted = self.sync()
        self.assertEqual(accepted["merge_sha"], pr["merge_commit_sha"])
        self.assertEqual(self.sync(), accepted)
        self.assertEqual((self.hub.dispatches, self.hub.merges), (0, 1))

    def test_merged_extra_workflow_with_a_link_still_needs_its_own_proof(self):
        previous, current, pr = self._closed_run_without_links()
        self.hub.runs.remove(previous)
        linked = [{"number": pr["number"]}]
        extra = self._extra_run(pull_requests=linked)
        foreign = {"full_name": "other/project"}
        # The standalone rollup reports visible checks without authorizing a merge.
        current["pull_requests"] = linked
        observation = github_bus.candidate_pr_observation(self.hub.REPO, pr["number"])
        self.assertEqual(github_bus.candidate_ci_status(observation)[0], "success")
        self.assertEqual(github_bus.candidate_check_status(self.hub.REPO, observation)["ci_status"], "running")
        for links in ([], linked):
            current["pull_requests"] = links
            for change in (dict(repository=foreign), dict(head_repository=foreign),
                           dict(created_at=pr["created_at"]), dict(created_at=pr["merged_at"]),
                           dict(run_attempt=2), dict(pull_requests=[{"number": 623}])):
                with self.subTest(links=links, change=change), mock.patch.dict(extra, change):
                    self.assertEqual(self._verdict()[0], "running")
            self.hub.hidden_job = self.hub.jobs[extra["id"]][0]["id"]
            self.assertEqual(self._verdict()[0], "running")
            self.hub.hidden_job = None
            self.assertEqual(self._verdict(), ("success", "success"))

    def test_linked_extra_workflow_preserves_quick_and_dispatched_full_checks(self):
        created = self.hub.now.isoformat()
        self.hub.now += timedelta(minutes=1)
        self.hub.quick_run()
        extra = self._extra_run(pull_requests=[{"number": 5}])
        self.handoff()
        self.approve()
        self.sync()
        self.assertEqual(self.hub.dispatches, 1)
        self.hub.finish(self.hub.runs[-1])
        self.assertEqual(self.shown(self.sync()), ("integrating", "success", "success", "success"))
        pr = self._merged_pr(5, created)
        with mock.patch.dict(extra, pull_requests=[]):
            self.assertEqual(self.sync()["status"], "integrating")
        self._split_metadata()
        for run in self.hub.runs:
            run["updated_at"] = pr["merged_at"]
        accepted = self.sync()
        self.assertEqual(self.shown(accepted), ("acceptance", "success", "success", "success"))
        self.assertEqual(accepted["merge_sha"], pr["merge_commit_sha"])
        self.assertEqual((self.hub.dispatches, self.hub.merges), (1, 1))

    def test_deleted_link_of_another_workflow_needs_its_own_proof(self):
        previous, _, pr = self._closed_run_without_links()
        self.hub.runs.remove(previous)
        extra = self._extra_run()
        foreign = {"full_name": "other/project"}
        for mutation in (
            dict(conclusion="failure"), dict(conclusion="cancelled"), dict(conclusion="skipped"),
            dict(status="in_progress", conclusion=None), dict(status="queued", conclusion=None),
            dict(pull_requests=[{"number": 623}]), dict(pull_requests=[{"number": 638}, {"number": 623}]),
            dict(pull_requests=None), dict(head_branch="other/branch"), dict(head_branch=""),
            dict(head_branch="other/branch", pull_requests=[{"number": 623}]),
            dict(repository=foreign), dict(head_repository=foreign), dict(head_repository=None),
            dict(html_url="https://github.com/other/project/actions/runs/3"),
            dict(created_at=pr["created_at"]), dict(created_at="2026-12-27T00:59:59Z"),
            dict(created_at=pr["merged_at"]), dict(created_at="2026-12-27"), dict(created_at=None),
            dict(updated_at="2099-01-01T00:00:00Z"), dict(updated_at=pr["created_at"]), dict(updated_at=None),
            dict(run_attempt=0), dict(run_attempt=None), dict(run_attempt=True), dict(workflow_id=None),
            dict(path=POLICY["workflow"]),
        ):
            with self.subTest(run=mutation), mock.patch.dict(extra, mutation):
                self.assertNotEqual(self._verdict()[0], "success")
                task = self.sync()
                self.assertEqual((task["status"], task["ci_status"]), ("integrating", "running"))
                self.assertFalse(task.get("merge_sha"))
        for field in ("repository", "head_repository", "updated_at", "run_attempt"):
            with self.subTest(missing=field), mock.patch.dict(extra):
                del extra[field]
                self.assertNotEqual(self._verdict()[0], "success")
        jobs = self.hub.jobs[extra["id"]]
        for mutation in (dict(conclusion="failure"), dict(conclusion="cancelled"), dict(conclusion="skipped"),
                         dict(status="in_progress", conclusion=None), dict(head_sha="b" * 40), dict(run_id=99),
                         dict(run_attempt=2), dict(html_url=f"{extra['html_url']}/job/999")):
            with self.subTest(job=mutation), mock.patch.dict(jobs[0], mutation):
                self.assertNotEqual(self._verdict()[0], "success")
        with self.subTest(jobs="none"), mock.patch.dict(self.hub.jobs, {extra["id"]: []}):
            self.assertNotEqual(self._verdict()[0], "success")
        with self.subTest(jobs="one not shown in the rollup"):
            self.hub.hidden_job = jobs[0]["id"]
            self.assertNotEqual(self._verdict()[0], "success")
            self.hub.hidden_job = None
        for broken in ("runs", f"jobs/{extra['id']}", "history"):
            with self.subTest(broken=broken):
                self.hub.broken = broken
                self.assertEqual(self._verdict()[0], "running")
        self.hub.broken = None
        self.hub.history = [[pr, dict(self._earlier_pr(pr), head=pr["head"])]]
        self.assertNotEqual(self._verdict()[0], "success")  # Another PR had this very head.
        self.hub.history = [[pr]]
        accepted = self.sync()
        self.assertEqual((accepted["status"], accepted["merge_sha"]), ("acceptance", pr["merge_commit_sha"]))
        self.assertEqual((self.hub.dispatches, self.hub.merges), (0, 1))

    def test_deleted_links_accept_only_the_verified_rows(self):
        previous, _, _ = self._closed_run_without_links()
        extra = self._extra_run()
        observation = github_bus.candidate_pr_observation(self.hub.REPO, 638)

        def source(ob):
            return github_bus._merged_source(self.config, self.hub.REPO, self.bus(), self.task(), ob)

        verified = source(observation)
        rows = [run for run in verified["workflowRuns"] if run["pull_requests"] == []]
        self.assertEqual([github_bus._run_pr_number(verified, run) for run in rows], [638, 638])
        for run in (copy.deepcopy(rows[1]), dict(rows[1], id=99)):
            with self.assertRaises(ValueError):
                github_bus._run_pr_number(verified, run)
        with self.assertRaises(ValueError):
            github_bus._run_pr_number(observation, rows[1])
        # A foreign branch never borrows this PR's number, even with the same repository and dates.
        foreign_branch = copy.deepcopy(observation)
        foreign_branch["workflowRuns"][0].update({**foreign_branch["workflowRuns"][1], "id": previous["id"],
                                                  "html_url": previous["html_url"],
                                                  "head_branch": previous["head_branch"]})
        verified = source(foreign_branch)
        self.assertEqual(len(verified["_verified_merged_source"].runs), 2)
        with self.assertRaises(ValueError):
            github_bus._run_pr_number(verified, verified["workflowRuns"][0])
        self.assertNotEqual(github_bus.candidate_check_status(self.hub.REPO, verified)["ci_status"], "success")
        # A row of another SHA in the head-specific response discredits all of it.
        foreign_head = copy.deepcopy(observation)
        next(run for run in foreign_head["workflowRuns"] if run["id"] == extra["id"])["head_sha"] = "b" * 40
        self.assertIs(source(foreign_head), foreign_head)
        self.assertNotEqual(github_bus.candidate_check_status(self.hub.REPO, foreign_head)["ci_status"], "success")

    def test_deleted_link_of_a_rerun_needs_every_job_to_name_its_attempt(self):
        _, current, pr = self._closed_run_without_links()
        extra = self._extra_run()
        with mock.patch.dict(extra, run_attempt=2):
            self.assertNotEqual(self._verdict()[0], "success")  # The jobs name no attempt.
            jobs = self.hub.jobs[extra["id"]]
            jobs[0]["run_attempt"] = 2
            self.assertNotEqual(self._verdict()[0], "success")
            jobs[1]["run_attempt"] = 1
            self.assertNotEqual(self._verdict()[0], "success")
            jobs[1]["run_attempt"] = 2
            self.assertEqual(self._verdict(), ("success", "success"))
            with mock.patch.dict(extra, updated_at="2099-01-01T00:00:00Z"):
                self.assertNotEqual(self._verdict()[0], "success")  # Rerun after the merge.
        for job in self.hub.jobs[extra["id"]]:
            del job["run_attempt"]
        # The board keeps the URL of the full check, not its attempt.
        for job in self.hub.jobs[current["id"]]:
            job["run_attempt"] = 2
        with mock.patch.dict(current, run_attempt=2):
            self.assertNotEqual(self._verdict()[0], "success")
            with mock.patch.dict(current, pull_requests=[{"number": 638}]):
                self.assertEqual(self._verdict(), ("success", "success"))
        for job in self.hub.jobs[current["id"]]:
            del job["run_attempt"]
        # A second run of the same workflow that shows no job yet still has to finish.
        newer = self._extra_run(jobs=(), run_status="queued")
        self.assertNotEqual(self._verdict()[0], "success")
        self.hub.runs.remove(newer)
        self.assertEqual(self.sync()["merge_sha"], pr["merge_commit_sha"])

    def test_merged_pr_with_unverified_duplicate_waits_for_jobs_lookup(self):
        previous, _ = self.hub.profile_runs()
        self.handoff()
        self.approve()
        self.hub.pr.update(state="MERGED", mergeCommit={"oid": "e" * 40})
        self.hub.broken = f"jobs/{previous['id']}"
        for _ in range(2):
            task = self.sync()
            self.assertEqual((task["status"], task["ci_status"]), ("integrating", "running"))
            self.assertNotIn("merge_sha", task)
        self.hub.broken = None
        self.assertEqual(self.sync()["status"], "acceptance")
        self.assertEqual((self.hub.dispatches, self.hub.merges), (0, 0))

    def test_same_sha_different_branch_on_final_read_cannot_consume_approval(self):
        _, current = self.hub.profile_runs()
        self.handoff()
        self.approve()

        def change_branch(*_):
            self.hub.pr["headRefName"] = current["head_branch"] = "other/branch"
            return True, "ok"

        self.premerge.side_effect = change_branch
        self.sync()
        self.premerge.assert_called_once()
        self.assertEqual(self.task()["candidate_branch"], self.BRANCH)
        self.assertEqual(self.hub.merges, 0)

    def _split_metadata(self):
        repo = {"full_name": self.hub.REPO}
        for run in self.hub.runs:
            run.update(repository=repo, head_repository=repo, updated_at=self.hub.now.isoformat())
            for job in self.hub.jobs[run["id"]]:
                job["run_attempt"] = run["run_attempt"]
        github_bus._FINISHED_RUN_JOBS.clear()

    def _merged_split_ci(self):
        """#672: only the PR jobs appear in the rollup, including the unexpanded matrix."""
        created = self.hub.now.isoformat()
        self.hub.now += timedelta(minutes=1)
        quick = self.hub.add_run("pull_request", {
            "quick-checks": "success", "contracts-and-documentation": "skipped",
            "ux5-uat": "skipped", "ux5-browser-evidence": "skipped",
            "database-runtime-and-isolation": "skipped"})
        self.handoff()
        self.approve()
        self.sync()
        full = self.hub.runs[-1]
        self.assertEqual(full["event"], "workflow_dispatch")
        self.hub.finish(full, **{"quick-checks": "skipped"})
        self.hub.hidden_run = full["id"]
        self.assertEqual(self.shown(self.sync()), ("integrating", "success", "success", "success"))
        quick["pull_requests"] = []
        self._split_metadata()
        return quick, full, self._merged_pr(5, created)

    def test_merged_dispatch_reconciliation(self):
        cases = ("retry", "cancelled_quick", "before_pr", "no_quick", "failed_quick")
        for case, unlink in itertools.product(cases, (False, True)):
            with self.subTest(case=case, unlink=unlink):
                fixture = FullCheckAfterApprovalTests()
                fixture.setUp()
                try:
                    fixture._check_merged_dispatch(case, unlink)
                finally:
                    fixture.doCleanups()

    def _check_merged_dispatch(self, case, unlink):
        hub = self.hub
        if case == "before_pr":
            full = hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
            hub.now += timedelta(minutes=1)
        created = hub.now.isoformat()
        hub.now += timedelta(minutes=1)
        if case == "cancelled_quick":
            hub.quick_run("cancelled")
            hub.now += timedelta(minutes=1)
        quick = {"no_quick": "not_run", "failed_quick": "failure"}.get(case, "success")
        if quick != "not_run":
            hub.quick_run(quick)
        if case not in ("before_pr", "retry"):
            full = hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
        self.handoff()
        self.approve()
        if case == "retry":
            self.sync()
            hub.finish(hub.runs[-1], "cancelled", **{FULL[0]: "cancelled"})
            self.sync()
            self.sync(61)
            full = hub.runs[-1]
            hub.finish(full)
        self.assertEqual(self.shown(self.sync()), ("integrating", "success", quick, "success"))
        expected = (2 if case == "retry" else 0, 1)
        self.assertEqual((hub.dispatches, hub.merges), expected)
        hub.hidden_run = full["id"]
        pr = self._merged_pr(5, created)
        self._split_metadata()
        if unlink:
            for run in hub.runs:
                run["pull_requests"] = []
        if case == "no_quick":
            hub.broken = "runs"
            self.assertEqual(self.shown(self.sync()), ("integrating", "running", "not_run", "unknown"))
            hub.broken = None
            with mock.patch.dict(full, repository={"full_name": "other/project"}):
                self.assertEqual(self.sync()["status"], "integrating")
        self._assert_settles_once(pr, full, quick, expected)

    def _assert_settles_once(self, pr, full, quick, expected=(0, 1)):
        hub = self.hub
        results = [self.sync() for _ in range(5)]
        accepted = results[0]
        self.assertEqual(self.shown(accepted), ("acceptance", "success", quick, "success"))
        self.assertEqual(results, [accepted] * 5)
        self.assertEqual((accepted["merge_sha"], accepted["ci_run_url"], accepted["full_check_run_url"]),
                         (pr["merge_commit_sha"], full["html_url"], full["html_url"]))
        self.assertEqual((hub.dispatches, hub.merges), expected)
        events = map(json.loads, (self.root / "ai-activity-log.jsonl").read_text().splitlines())
        self.assertEqual([e["merge_sha"] for e in events
                          if e["type"] == "candidate_reconciled" and e.get("merge_sha")], [pr["merge_commit_sha"]])

    def test_merged_check_matrix(self):
        """Each row must first pass OPEN, then settle the same run with either link state."""
        others = [
            ("workflow_dispatch", "off-rollup", result)
            for result in ("success", "failure", "cancelled", "running")
        ] + [
            ("workflow_dispatch", "visible", "success"),
            ("pull_request", "visible", "success"),
            ("pull_request", "visible", "skipped"),
            ("pull_request", "visible", "partial-skip"),
            ("pull_request", "superseded", "failure"),
            ("pull_request", "superseded", "cancelled"),
            ("pull_request", "full", "success"),
            ("workflow_dispatch", "full", "success"),
        ]
        for quick, other, unlink in itertools.product(
                ("success", "failure", "cancelled", "running", "not_run"), others, (False, True)):
            with self.subTest(quick=quick, other=other, unlink=unlink):
                fixture = FullCheckAfterApprovalTests()
                fixture.setUp()
                try:
                    fixture._check_merge_matrix(quick, *other, unlink)
                finally:
                    fixture.doCleanups()

    def _check_merge_matrix(self, quick, event, visibility, result, unlink, *, finish="success"):
        hub = self.hub
        created = hub.now.isoformat()
        hub.now += timedelta(minutes=1)
        if quick == "running":
            pending = hub.add_run("pull_request", {**dict.fromkeys(QUICK), **dict.fromkeys(FULL, "skipped")},
                                  run_status="in_progress")
        elif quick != "not_run":
            hub.quick_run(quick)
        full = hub.add_run(event if visibility == "full" else "workflow_dispatch", dict.fromkeys(FULL, "success"))
        if visibility != "full":
            hub.hidden_run = full["id"]
            workflow = dict(workflow_id=41, path=".github/workflows/ux5-member-browser.yml"
                            if event == "pull_request" else ".github/workflows/ux5-ops-windows.yml")
            if result == "partial-skip":
                extra = hub.add_run(event, {"probe": "success", "journey": "skipped"}, **workflow)
            else:
                extra = hub.add_run(event, {"journey": None if result == "running" else result},
                                    run_status="in_progress" if result == "running" else "completed",
                                    conclusion=result, **workflow)
            if visibility == "off-rollup":
                hub.hidden_job = hub.jobs[extra["id"]][0]["id"]
            if visibility == "superseded":
                hub.now += timedelta(seconds=10)
                hub.add_run(event, {"journey": "success"}, **workflow)
        self.handoff()
        self.approve()
        self.assertEqual(self.shown(self.sync()), ("integrating", "success", quick, "success"))
        self.assertEqual((hub.dispatches, hub.merges), (0, 1))
        pr = self._merged_pr(5, created)
        self._split_metadata()
        if unlink:
            for run in hub.runs:
                run["pull_requests"] = []
        if quick == "running":
            self.assertEqual(self.sync()["status"], "integrating")
            quick = finish
            hub.set_jobs(pending, {**dict.fromkeys(QUICK, quick), **dict.fromkeys(FULL, "skipped")},
                         status="completed", conclusion=quick, updated_at=hub.now.isoformat())
            for job in hub.jobs[pending["id"]]:
                job["run_attempt"] = pending["run_attempt"]
            with mock.patch.dict(full, updated_at=pending["updated_at"]):
                self.assertNotEqual(self._verdict()[0], "success")
            with mock.patch.dict(pending, run_started_at=pr["merged_at"]):
                self.assertNotEqual(self._verdict()[0], "success")
        self._assert_settles_once(pr, full, quick)

    def test_pending_quick_reports_its_final_nonpassing_result(self):
        for result, unlink in itertools.product(("failure", "cancelled"), (False, True)):
            with self.subTest(result=result, unlink=unlink):
                fixture = FullCheckAfterApprovalTests()
                fixture.setUp()
                try:
                    fixture._check_merge_matrix("running", "workflow_dispatch", "full", "success",
                                                unlink, finish=result)
                finally:
                    fixture.doCleanups()

    def test_additional_pr_supersession_requires_same_verified_context(self):
        quick, full, pr = self._merged_split_ci()
        old = self._extra_run(jobs=("probe",), created_at=quick["created_at"])
        self.hub.set_jobs(old, {"probe": "failure"}, conclusion="failure")
        self._split_metadata()
        pending = self.sync()
        self.assertEqual(pending["status"], "integrating")
        self.assertEqual((pending["ci_run_url"], pending["full_check_run_url"]), (full["html_url"],) * 2)
        new = self._extra_run(jobs=("probe",), pull_requests=[{"number": 5}], created_at=full["created_at"],
                              updated_at=pr["merged_at"])
        for change in (dict(workflow_id=42), dict(path=".github/workflows/other.yml"),
                       dict(pull_requests=[{"number": 6}]), dict(head_branch="other")):
            with self.subTest(change=change), mock.patch.dict(new, change):
                self.assertNotEqual(self._verdict()[0], "success")
        for hidden in (old, new):
            with self.subTest(hidden=hidden["id"]):
                self.hub.hidden_job = self.hub.jobs[hidden["id"]][0]["id"]
                self.assertNotEqual(self._verdict()[0], "success")
        self.hub.hidden_job = None
        self._assert_settles_once(pr, full, "success", (1, 1))

    def test_hidden_hosted_run_does_not_replace_a_visible_dispatch(self):
        quick, full, pr = self._merged_split_ci()
        workflow = dict(workflow_id=41, path=".github/workflows/ux5-ops-windows.yml")
        visible = self.hub.add_run("workflow_dispatch", {"probe": "success"}, **workflow)
        other = self.hub.add_run("workflow_dispatch", {"probe": "failure"}, conclusion="failure", **workflow)
        self.hub.hidden_job = self.hub.jobs[other["id"]][0]["id"]
        for linked in (True, False):
            quick["pull_requests"] = [{"number": 5}] if linked else []
            with self.subTest(linked=linked):
                self.assertEqual(self._verdict(), ("success", "success"))
                self.hub.hidden_job = self.hub.jobs[visible["id"]][0]["id"]
                self.assertNotEqual(self._verdict()[0], "success")
                self.hub.hidden_job = self.hub.jobs[other["id"]][0]["id"]
        self._assert_settles_once(pr, full, "success", (1, 1))

    def test_other_workflow_cannot_supply_or_override_ci_evidence(self):
        quick, full, pr = self._merged_split_ci()
        hub = self.hub
        for event, links in itertools.product(("pull_request", "workflow_dispatch"), ([], [{"number": 5}])):
            quick["pull_requests"] = links
            extra = hub.add_run(event, workflow_id=41, path=".github/workflows/extra.yml",
                                created_at=quick["created_at"])
            for result in ("failure", "cancelled", None):
                hub.set_jobs(extra, {"probe": result}, status="completed" if result else "in_progress",
                             conclusion=result)
                self._split_metadata()
                if event == "pull_request":
                    extra["pull_requests"] = links
                with self.subTest(event=event, result=result, links=links):
                    self.assertNotEqual(self._verdict()[0], "success")
            hub.runs.remove(extra)
        for links in ([], [{"number": 5}]):
            quick["pull_requests"] = links
            for change in ("failure", "cancelled"):
                with self.subTest(links=links, regression=change), mock.patch.dict(quick), mock.patch.dict(hub.jobs):
                    hub.set_jobs(quick, dict.fromkeys(QUICK, change), conclusion=change)
                    self._split_metadata()
                    self.assertNotEqual(self._verdict()[0], "success")
        # An unrelated, invisible dispatch cannot replace a missing recorded full check.
        hub.runs.remove(full)
        other = hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "success"), workflow_id=41,
                            path=".github/workflows/extra.yml", created_at=quick["created_at"])
        hub.hidden_run = other["id"]
        self._split_metadata()
        self.assertNotEqual(self._verdict()[0], "success")

    def test_visible_manual_full_check_alone_is_still_bound_to_the_merge(self):
        created = self.hub.now.isoformat()
        self.hub.now += timedelta(minutes=1)
        full = self.hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
        self.handoff()
        self.approve()
        self.sync()
        pr = self._merged_pr(5, created)
        self._split_metadata()
        for change in (dict(event="push"), dict(repository={"full_name": "other/project"}),
                       dict(updated_at="2026-12-27T01:10:00Z")):
            with self.subTest(change=change), mock.patch.dict(full, change):
                self.assertNotEqual(self._verdict()[0], "success")
        for key in ("ci_run_url", "full_check_run_url"):
            with self.subTest(key=key):
                observation = github_bus.candidate_pr_observation(self.hub.REPO, 5)
                task = {**self.task(), key: full["html_url"] + "0"}
                verified = github_bus._merged_source(self.config, self.hub.REPO, self.bus(), task, observation)
                self.assertNotEqual(github_bus.candidate_check_status(self.hub.REPO, verified)["ci_status"], "success")
        self._assert_settles_once(pr, full, "not_run")

    def test_only_older_unsuccessful_dispatch_can_be_superseded(self):
        quick, full, pr = self._merged_split_ci()
        prior = self.hub.add_run("workflow_dispatch", {FULL[0]: "failure"}, conclusion="failure",
                                 created_at=quick["created_at"])
        self._split_metadata()
        self.assertEqual(self._verdict(), ("success", "success"))
        for change in (dict(status="in_progress"), dict(conclusion="success"), dict(conclusion=None),
                       dict(created_at=full["created_at"]), dict(updated_at="2026-12-27T01:10:00Z"),
                       dict(repository={"full_name": "other/project"}), dict(workflow_id=42),
                       dict(run_attempt=2, run_started_at=pr["merged_at"])):
            with self.subTest(change=change), mock.patch.dict(prior, change):
                self.assertNotEqual(self._verdict()[0], "success")
        self.assertEqual(self.sync()["status"], "acceptance")

    def test_merged_split_ci_settles_once_without_dispatch_rollup(self):
        quick, full, pr = self._merged_split_ci()
        accepted = self.sync()
        self.assertEqual(self.shown(accepted), ("acceptance", "success", "success", "success"))
        self.assertEqual((accepted["merge_sha"], accepted["ci_run_url"], accepted["full_check_run_url"]),
                         (pr["merge_commit_sha"], full["html_url"], full["html_url"]))
        for _ in range(3):
            self.assertEqual(self.sync(), accepted)
        self.assertEqual(quick["pull_requests"], [])
        self.assertEqual((self.hub.dispatches, self.hub.merges), (1, 1))
        self.assertEqual(len(self.events("candidate_full_check_requested")), 1)

        events = map(json.loads, (self.root / "ai-activity-log.jsonl").read_text().splitlines())
        self.assertEqual([e["merge_sha"] for e in events
                          if e["type"] == "candidate_reconciled" and e.get("merge_sha")], [pr["merge_commit_sha"]])

    def test_merged_split_ci_links_events_history_and_superseded_quick(self):
        quick, full, pr = self._merged_split_ci()
        linked = [{"number": 5}]
        old = self.hub.quick_run("failure")
        old.update(created_at="2026-12-27T01:00:30Z", pull_requests=[])
        extras = [self._extra_run(workflow_id=50 + n, path=f".github/workflows/extra-{n}.yml") for n in range(2)]
        self._split_metadata()
        for event, links, count, earlier in itertools.product(
                ("pull_request", "workflow_dispatch"), ([], linked), range(3), (True, False)):
            with self.subTest(event=event, links=links, extras=count, earlier=earlier):
                self.hub.runs = [old, quick, full, *extras[:count]]
                self.hub.history = [[pr, self._earlier_pr(pr)]] if earlier else [[pr]]
                quick["pull_requests"] = links
                full["event"] = event
                dispatch = event == "workflow_dispatch"
                self.hub.hidden_run = full["id"] if dispatch else None
                self.hub.finish(full, **({"quick-checks": "skipped"} if dispatch else {}))
                self._split_metadata()
                self.assertEqual(self._verdict(), ("success", "success"))
        with mock.patch.dict(old, created_at=full["created_at"]):
            self.assertNotEqual(self._verdict()[0], "success")
        self.assertEqual(self.sync()["status"], "acceptance")
        self.assertEqual((self.hub.dispatches, self.hub.merges), (1, 1))

    def test_merged_split_ci_rejects_missing_wrong_or_incomplete_evidence(self):
        quick, full, pr = self._merged_split_ci()
        foreign = {"full_name": "other/project"}
        for links, run in itertools.product(([], [{"number": 5}]), (quick, full)):
            quick["pull_requests"] = links
            for change in (dict(repository=foreign), dict(head_repository=foreign), dict(head_branch="other"),
                           dict(workflow_id=42), dict(created_at=pr["created_at"]), dict(created_at=pr["merged_at"]),
                           dict(updated_at="2026-12-27T01:10:00Z"), dict(event="push"), dict(run_attempt=2),
                           dict(html_url=quick["html_url"] if run is full else full["html_url"])):
                with self.subTest(links=links, run=run["id"], change=change), mock.patch.dict(run, change):
                    self.assertNotEqual(self._verdict()[0], "success")
            jobs = self.hub.jobs[run["id"]]
            for field in ("id", "run_id", "run_attempt"):
                with self.subTest(missing=field), mock.patch.dict(jobs[0]):
                    del jobs[0][field]
                    self.assertNotEqual(self._verdict()[0], "success")
            for job in jobs:
                if job["conclusion"] != "success":
                    continue
                for change in (dict(conclusion="skipped"), dict(conclusion="failure"), dict(head_sha="a" * 40),
                               dict(run_attempt=2), dict(run_id=99)):
                    with self.subTest(job=job["name"], change=change), mock.patch.dict(job, change):
                        self.assertNotEqual(self._verdict()[0], "success")
                with mock.patch.dict(self.hub.jobs, {run["id"]: [j for j in jobs if j is not job]}):
                    self.assertNotEqual(self._verdict()[0], "success")
            with mock.patch.dict(jobs[-1], name="unexpected"):
                self.assertNotEqual(self._verdict()[0], "success")
        self.hub.hidden_run = None
        self.hub.hidden_job = self.hub.jobs[full["id"]][0]["id"]
        self.assertNotEqual(self._verdict()[0], "success")
        self.hub.hidden_job = None
        for broken in ("history", "jobs", "runs"):
            self.hub.broken = broken
            github_bus._FINISHED_RUN_JOBS.clear()
            self.assertEqual(self.sync()["status"], "integrating")
        self.hub.broken = None
        self.assertEqual(self.sync()["status"], "acceptance")

    def test_merged_split_ci_does_not_fall_back_to_dispatch_when_quick_disappears(self):
        quick, full, _ = self._merged_split_ci()
        for run in (quick, full):
            with mock.patch.dict(run, head_sha="b" * 40):
                for _ in range(2):
                    self.assertEqual(self.sync()["status"], "integrating")
        self.hub.hidden_run = None
        with mock.patch.dict(quick, head_sha="b" * 40):
            self.assertEqual(self.sync()["status"], "integrating")
        self.assertEqual(self.sync()["status"], "acceptance")

    def test_merged_split_ci_manual_rerun_requires_matching_attempt_before_merge(self):
        quick, full, pr = self._merged_split_ci()
        full["run_attempt"] = 2
        jobs = self.hub.jobs[full["id"]]
        for job in jobs:
            self.assertNotEqual(self._verdict()[0], "success")
            job["run_attempt"] = 2
        with mock.patch.dict(full, run_started_at=pr["merged_at"]):
            self.assertNotEqual(self._verdict()[0], "success")
        self.assertEqual(self._verdict(), ("success", "success"))
        other = self.hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
        self._split_metadata()
        for _ in range(2):
            pending = self.sync()
            self.assertEqual((pending["status"], pending["ci_run_url"]), ("integrating", full["html_url"]))
        self.hub.runs.remove(other)
        self.assertEqual(self.sync()["status"], "acceptance")

    def test_quick_pass_review_one_full_check_then_merge(self):
        self.hub.quick_run()
        self.handoff()
        # No waiting circle: review is open before any full check exists.
        self.assertEqual(self.shown(self.sync()), ("review", "queued", "success", "not_started"))
        self.assertEqual(self.next_agent(), ("Codex2", "review_ready_dispatch"))
        self.assertEqual((self.hub.dispatches, self.hub.merges), (0, 0))

        self.approve()
        self.sync()
        self.assertEqual((self.hub.dispatches, self.hub.merges), (1, 0))
        request, = self.hub.on_disk_at_dispatch["full_check"]["requests"]
        self.assertEqual((request["outcome"], request["reason"]), ("unconfirmed", "approved"))
        for _ in range(3):
            self.assertEqual(self.shown(self.sync()), ("integrating", "running", "success", "running"))
        self.assertEqual((self.hub.dispatches, self.hub.merges), (1, 0))

        run = self.hub.runs[-1]
        self.assertEqual((run["event"], run["head_sha"]), ("workflow_dispatch", self.sha))
        self.hub.finish(run)
        self.assertEqual(self.shown(self.sync()), ("integrating", "success", "success", "success"))
        self.assertEqual((self.hub.dispatches, self.hub.merges), (1, 1))
        self._merged_pr(5, "2026-12-27T00:59:00Z")
        self._split_metadata()
        task = self.sync()
        self.assertEqual((task["status"], task["merge_sha"], task["ci_sha"], task["full_check_run_url"]),
                         ("acceptance", "e" * 40, self.sha, run["html_url"]))
        self.assertEqual((self.hub.dispatches, self.hub.merges), (1, 1))
        request, = self.bus()["full_check"]["requests"]
        self.assertEqual((request["outcome"], request["run_id"], request["conclusion"]),
                         ("accepted", run["id"], "success"))
        self.assertEqual(len(self.events("candidate_full_check_requested")), 1)

    def test_nothing_but_a_complete_full_check_merges(self):
        """Even a board that already says `success` cannot merge without live evidence."""
        full = dict.fromkeys(FULL, "success")
        cases = {
            "quick only": None, "missing": {name: "success" for name in FULL[1:]},
            "skipped": {**full, FULL[0]: "skipped"}, "neutral": {**full, FULL[0]: "neutral"},
            "cancelled": {**full, FULL[0]: "cancelled"}, "running": {**full, FULL[0]: None},
            "failure": {**full, FULL[0]: "failure"}, "other SHA": full, "runs": full, "jobs": full, "pr": full,
        }
        self.approved_after_quick()
        self.call(
            "reconcile-candidate", "stale green", actor="Supervisor",
            CANDIDATE_HEAD_SHA=self.sha, CANDIDATE_CI_STATUS="success", CANDIDATE_FULL_CHECK_STATUS="success",
        )
        github_bus.candidate_pr_for_task(self.config, state := {"tasks": {}}, FakeGitHub.REPO, self.task())
        stale = self.task()
        for name, jobs in cases.items():
            with self.subTest(name):
                github_bus._FINISHED_RUN_JOBS.clear()
                del self.hub.runs[1:]
                self.hub.broken = name if name in {"runs", "jobs", "pr"} else None
                if jobs is not None:
                    self.hub.add_run("workflow_dispatch", jobs, head="b" * 40 if name == "other SHA" else None,
                                     run_status="completed" if name != "running" else "in_progress")
                github_bus.request_candidate_auto_merge(self.config, state, {"tasks": [stale]}, FakeGitHub.REPO)
                self.assertEqual(self.hub.merges, 0)
        self.hub.broken = None
        self.hub.add_run("workflow_dispatch", full)
        github_bus.request_candidate_auto_merge(self.config, state, {"tasks": [stale]}, FakeGitHub.REPO)
        self.assertEqual(self.hub.merges, 1)

    def adopt(self, event):
        run = self.hub.add_run(event, dict.fromkeys(FULL), run_status="in_progress")
        self.handoff()
        self.sync()
        self.approve()
        self.assertEqual(self.shown(self.sync())[::3], ("integrating", "running"))
        self.hub.finish(run)
        self.sync()
        self.assertEqual((self.hub.dispatches, self.hub.merges), (0, 1))
        self._merged_pr(5, "2026-12-27T00:59:00Z")
        self._split_metadata()
        self.assertEqual(self.sync()["status"], "acceptance")

    def test_a_manual_full_check_before_approval_is_adopted(self):
        self.hub.quick_run()
        self.adopt("workflow_dispatch")

    def test_a_pull_request_run_that_still_contains_the_full_check_is_adopted(self):
        self.adopt("pull_request")

    def test_a_refused_request_is_retried_after_the_backoff(self):
        self.approved_after_quick()
        self.hub.on_dispatch = "refuse"
        self.sync()
        self.assertEqual(self.bus()["full_check"]["requests"][0]["outcome"], "failed")
        self.assertEqual(self.shown(self.sync())[3], "requested")
        self.sync()
        self.assertEqual(self.hub.dispatches, 1)
        self.hub.on_dispatch = "start"
        self.sync()
        self.assertEqual(self.hub.dispatches, 2)
        first, second = self.bus()["full_check"]["requests"]
        self.assertIn("HTTP 403", first["ended_reason"])
        self.assertEqual(second["reason"], f"retry: {first['ended_reason']}")
        self.hub.finish(self.hub.runs[-1])
        self.sync()
        self.assertEqual((self.hub.dispatches, self.hub.merges), (2, 1))

    def test_a_run_that_never_appears_is_retried(self):
        self.approved_after_quick()
        self.hub.on_dispatch = "accept but lose"
        self.sync()
        self.sync(280)
        self.assertEqual(self.hub.dispatches, 1)
        self.sync()
        self.assertIn("no run for this SHA appeared", self.bus()["full_check"]["requests"][0]["ended_reason"])
        self.sync(61)
        self.assertEqual(self.hub.dispatches, 2)

    def test_a_timed_out_request_that_started_a_run_is_not_repeated(self):
        self.approved_after_quick()
        self.hub.on_dispatch = "start but time out"
        self.sync()
        self.assertEqual(self.bus()["full_check"]["requests"][0]["outcome"], "unconfirmed")
        self.sync(400)
        self.hub.finish(self.hub.runs[-1])
        self.sync()
        self.assertEqual((self.hub.dispatches, self.hub.merges), (1, 1))

    def test_a_crash_after_the_request_does_not_repeat_it(self):
        self.approved_after_quick()
        with mock.patch.object(github_bus, "write_activity_log", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.sync()
        self.assertEqual(self.hub.dispatches, 1)
        self.sync(400)
        self.assertEqual(self.hub.dispatches, 1)
        self.assertEqual(self.bus()["full_check"]["requests"][0]["run_id"], self.hub.runs[-1]["id"])

    def test_a_cancelled_run_is_retried_and_a_failed_one_goes_back_to_the_author(self):
        self.approved_after_quick()
        self.sync()
        cancelled = self.hub.runs[-1]
        self.hub.finish(cancelled, "cancelled", **{FULL[0]: "cancelled"})
        self.sync()
        self.assertEqual((self.task()["status"], self.hub.dispatches, self.hub.merges), ("integrating", 1, 0))
        self.assertEqual(self.bus()["full_check"]["requests"][0]["ended_reason"], f"run {cancelled['id']} ended cancelled")
        self.sync(61)
        self.assertEqual(self.hub.dispatches, 2)
        self.sync()
        self.hub.finish(self.hub.runs[-1], "failure", **{FULL[1]: "failure"})
        task = self.sync()
        self.assertEqual((task["status"], task["ci_status"], task["full_check_status"]),
                         ("in_progress", "failure", "failure"))
        self.assertIn(f"{FULL[1]}=failure", task["next"])
        self.assertEqual(self.next_agent()[0], "Codex")
        self.sync(3600)
        self.assertEqual((self.hub.dispatches, self.hub.merges), (2, 0))

    def test_requests_that_keep_failing_leave_integrating(self):
        self.approved_after_quick()
        self.hub.on_dispatch = "refuse"
        for _ in range(12):
            self.sync(1801)
        task = self.task()
        self.assertEqual(self.hub.dispatches, github_bus.FULL_CHECK_DEFAULTS["max_attempts"])
        self.assertEqual((task["status"], task["ci_status"]), ("in_progress", "failure"))
        self.assertIn("This is not a test failure", task["next"])
        self.assertEqual(len(self.events("candidate_full_check_exhausted")), 1)
        # The same SHA may be handed off again; it needs a new review and gets a new budget.
        self.hub.on_dispatch = "start"
        self.handoff()
        self.sync()
        self.assertNotIn("reviewed_sha", self.task())
        self.assertEqual(self.hub.dispatches, 6)
        self.approve()
        self.sync()
        self.assertEqual(self.hub.dispatches, 7)

    def test_a_new_version_needs_a_new_review_and_a_new_full_check(self):
        self.approved_after_quick()
        self.sync()
        old = self.hub.runs[-1]
        self.sha = self.hub.pr["headRefOid"] = self.commit()
        self.hub.finish(old)
        self.hub.quick_run()
        self.sync()
        self.sync(400)
        self.assertEqual((self.hub.dispatches, self.hub.merges), (1, 0))
        self.handoff()
        self.assertEqual(self.shown(self.sync()), ("review", "queued", "success", "not_started"))
        self.assertNotIn("reviewed_sha", self.task())
        self.assertEqual((self.hub.dispatches, self.hub.merges), (1, 0))
        self.approve()
        self.sync()
        self.assertEqual((self.hub.dispatches, self.hub.merges), (2, 0))
        self.assertEqual(self.hub.runs[-1]["head_sha"], self.sha)
        self.hub.finish(self.hub.runs[-1])
        self.sync()
        self.assertEqual(self.hub.merges, 1)

    def test_a_push_between_the_last_check_and_the_merge_is_not_merged(self):
        self.approved_after_quick()
        self.sync()
        self.hub.finish(self.hub.runs[-1])
        self.call(
            "reconcile-candidate", "green", actor="Supervisor",
            CANDIDATE_HEAD_SHA=self.sha, CANDIDATE_CI_STATUS="success", CANDIDATE_FULL_CHECK_STATUS="success",
        )

        def push(*_):
            self.hub.pr["headRefOid"] = "d" * 40
            return True, "suite passed"
        self.premerge.side_effect = push
        github_bus.request_candidate_auto_merge(
            self.config, {"tasks": {}}, {"tasks": [self.task()]}, FakeGitHub.REPO)
        self.assertEqual((self.hub.merges, self.hub.pr["state"], self.task()["status"]), (0, "OPEN", "in_progress"))
        self.assertNotIn("reviewed_sha", self.task())

        # Even if the head moves in the narrow window after the post-premerge
        # GitHub read, `--match-head-commit` still rejects the merge.
        t = FullCheckAfterApprovalTests()
        t.setUp()
        try:
            t.approved_after_quick()
            t.sync()
            t.hub.finish(t.hub.runs[-1])
            t.call(
                "reconcile-candidate", "green", actor="Supervisor",
                CANDIDATE_HEAD_SHA=t.sha, CANDIDATE_CI_STATUS="success", CANDIDATE_FULL_CHECK_STATUS="success",
            )
            seen_obs = {"count": 0}
            real_obs = github_bus.candidate_pr_observation

            def late_push(repo, number):
                obs = real_obs(repo, number)
                seen_obs["count"] += 1
                if seen_obs["count"] == 2:
                    t.hub.pr["headRefOid"] = "d" * 40
                return obs

            with mock.patch.object(github_bus, "candidate_pr_observation", side_effect=late_push):
                with self.assertRaises(AssertionError):
                    github_bus.request_candidate_auto_merge(
                        t.config, {"tasks": {}}, {"tasks": [t.task()]}, FakeGitHub.REPO)
            self.assertEqual(t.hub.pr["state"], "OPEN")
        finally:
            t.doCleanups()

    def test_auto_merge_stops_if_rerun_starts_during_premerge(self):
        self.approved_after_quick()
        self.sync()
        run = self.hub.runs[-1]
        self.hub.finish(run)

        def during(*_):
            self.hub.set_jobs(run, dict.fromkeys(FULL), status="in_progress", conclusion=None, run_attempt=2)
            return True, "ok"

        self.premerge.side_effect = during
        self.sync()
        self.assertEqual((self.hub.merges, self.hub.pr["state"]), (0, "OPEN"))
        self.assertTrue(self.events("candidate_auto_merge_deferred"))

    def test_auto_merge_stops_if_review_reopened_during_premerge(self):
        self.approved_after_quick()
        self.sync()
        self.hub.finish(self.hub.runs[-1])

        def during(*_):
            self.call("reopen", "withdraw", actor="Codex2", REVIEWED_SHA=self.sha)
            return True, "ok"

        self.premerge.side_effect = during
        self.sync()
        self.assertEqual((self.hub.merges, self.hub.pr["state"], self.task()["status"]), (0, "OPEN", "in_progress"))
        self.assertTrue(self.events("candidate_auto_merge_deferred"))

    def test_auto_merge_stops_if_post_premerge_github_lookup_fails(self):
        for broken in ("pr", "runs", "jobs"):
            with self.subTest(broken=broken):
                t = FullCheckAfterApprovalTests()
                t.setUp()
                try:
                    t.approved_after_quick()
                    t.sync()
                    t.hub.finish(t.hub.runs[-1])

                    def during(*_, hub=t.hub, target=broken):
                        github_bus._FINISHED_RUN_JOBS.clear()
                        hub.broken = target
                        return True, "ok"

                    t.premerge.side_effect = during
                    t.sync()
                    self.assertEqual((t.hub.merges, t.hub.pr["state"]), (0, "OPEN"))
                finally:
                    t.doCleanups()

    def test_approved_candidate_head_change_invalidates_review_and_returns_to_owner(self):
        self.approved_after_quick()
        self.sync()
        self.hub.finish(self.hub.runs[-1])
        self.premerge.return_value = (False, "hold")
        self.sync()
        original = self.hub.pr["headRefOid"]
        self.hub.pr["headRefOid"] = "b" * 40
        self.hub.quick_run()
        task = self.sync()
        self.assertEqual(task["status"], "in_progress")
        self.assertNotIn("reviewed_sha", task)
        self.assertNotIn("candidate_sha", task)
        self.assertNotIn("full_check_status", task)
        self.assertEqual(self.next_agent(), ("Codex", "owned_in_progress_dispatch"))
        # Restoring the old head after invalidation must not merge.
        self.hub.pr["headRefOid"] = original
        self.premerge.return_value = (True, "ok")
        self.sync()
        self.assertEqual(self.hub.merges, 0)

    def test_a_bound_run_that_disappears_is_timed_retried_and_bounded(self):
        self.approved_after_quick()
        self.sync()
        self.sync()
        bound_id = self.bus()["full_check"]["requests"][0]["run_id"]
        self.assertEqual(bound_id, self.hub.runs[-1]["id"])
        # Healthy long-running bound run must not be treated as disappeared.
        self.sync(3600)
        self.sync(86400)
        self.assertEqual((self.hub.dispatches, len(self.events("candidate_full_check_missing"))), (1, 0))
        # API failure must not start the disappearance timer.
        self.hub.runs.pop()
        self.hub.broken = "runs"
        self.sync(31)
        self.assertNotIn("missing_since", self.bus()["full_check"]["requests"][0])
        self.assertEqual(self.hub.dispatches, 1)
        # Successful lookup missing the bound run starts timing, logs, ends, and retries.
        self.hub.broken = None
        self.sync(31)
        self.assertIn("missing_since", self.bus()["full_check"]["requests"][0])
        self.assertEqual(len(self.events("candidate_full_check_missing")), 1)
        self.assertEqual((self.hub.dispatches, len(self.events("candidate_full_check_ended"))), (1, 0))
        self.sync(301)
        self.assertEqual(len(self.events("candidate_full_check_ended")), 1)
        self.assertIn("disappeared", self.bus()["full_check"]["requests"][0]["ended_reason"])
        self.assertEqual(self.hub.dispatches, 1)
        self.sync(61)
        self.assertEqual(self.hub.dispatches, 2)
        # Repeated disappearances hit max_attempts and leave integrating.
        for _ in range(12):
            if self.hub.runs and self.hub.runs[-1]["event"] == "workflow_dispatch":
                self.hub.runs.pop()
            self.sync(1801)
        self.assertEqual(self.hub.dispatches, github_bus.FULL_CHECK_DEFAULTS["max_attempts"])
        self.assertEqual((self.task()["status"], self.task()["ci_status"]), ("in_progress", "failure"))
        self.assertEqual(len(self.events("candidate_full_check_exhausted")), 1)

    def test_same_sha_rehandoff_preserves_pending_full_check_dedup(self):
        self.approved_after_quick()
        self.hub.on_dispatch = "accept but lose"
        self.sync()
        self.call("reopen", "withdraw", actor="Codex2", REVIEWED_SHA=self.sha)
        self.handoff()
        self.sync()
        self.assertNotIn("reviewed_sha", self.task())
        self.approve()
        self.sync()
        self.assertEqual(self.hub.dispatches, 1)
        self.assertEqual(len(self.bus()["full_check"]["requests"]), 1)
        # After the appear timeout and retry backoff, attempt 2 fires.
        self.sync(301)
        self.assertEqual(self.hub.dispatches, 1)
        self.sync(61)
        self.assertEqual(self.hub.dispatches, 2)

    def test_legacy_reconcile_without_full_check_is_rejected_before_first_poll(self):
        self.hub.quick_run()
        self.handoff()
        self.approve()
        result = run_task_board_command(
            self.config,
            "reconcile-candidate",
            ["CARD", "legacy"],
            environ={
                "AI_NAME": "Supervisor",
                "CANDIDATE_HEAD_SHA": self.sha,
                "CANDIDATE_CI_STATUS": "success",
                "MERGE_SHA": "e" * 40,
                "PR_URL": self.hub.pr["url"],
            },
        )
        self.assertFalse(result.ok)
        self.assertIn("full check is missing", result.error)
        task = self.task()
        self.assertEqual(task["status"], "integrating")
        self.assertNotIn("merge_sha", task)
        self.assertNotEqual(task.get("ci_status"), "success")
        # Positive control with explicit same-SHA full check succeeds.
        self.call(
            "reconcile-candidate", "with-full", actor="Supervisor",
            CANDIDATE_HEAD_SHA=self.sha, CANDIDATE_CI_STATUS="success",
            CANDIDATE_FULL_CHECK_STATUS="success", MERGE_SHA="e" * 40, PR_URL=self.hub.pr["url"],
        )
        self.assertEqual((self.task()["status"], self.task()["merge_sha"]), ("acceptance", "e" * 40))

    def test_pr_workflow_startup_failure_without_quick_job_returns_to_owner(self):
        self.handoff()
        self.approve()
        self.hub.add_run("pull_request", {}, conclusion="failure")
        task = self.sync()
        self.assertEqual((task["status"], task["ci_status"], task["full_check_status"]),
                         ("in_progress", "failure", "failure"))
        self.assertEqual(self.hub.dispatches, 0)

        t = FullCheckAfterApprovalTests()
        t.setUp()
        try:
            t.handoff()
            t.approve()
            t.hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
            t.hub.now += timedelta(minutes=1)
            t.hub.add_run("pull_request", {}, conclusion="failure")
            task = t.sync()
            self.assertEqual(t.hub.merges, 0)
            self.assertEqual((task["status"], task["ci_status"], task["full_check_status"]),
                             ("in_progress", "failure", "failure"))
        finally:
            t.doCleanups()

    def test_a_merge_without_its_full_check_is_left_for_a_person(self):
        self.hub.quick_run()
        self.handoff()
        self.sync()
        self.approve()
        self.hub.pr.update(state="MERGED", mergeCommit={"oid": "e" * 40})
        for _ in range(3):
            task = self.sync()
            self.assertEqual(self.shown(task), ("integrating", "queued", "success", "not_started"))
            self.assertNotIn("merge_sha", task)
        self.assertIn("a person must decide", task["next"])
        self.assertEqual(self.hub.dispatches, 0)
        self.assertEqual(len(self.events("candidate_merged_without_full_check")), 1)
        # A person can still supply the missing evidence for the same SHA.
        self.hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
        self.assertEqual((self.sync()["status"], self.task()["merge_sha"]), ("acceptance", "e" * 40))

    def test_a_failed_lookup_neither_starts_nor_merges(self):
        self.approved_after_quick()
        for broken in ("runs", "jobs"):
            with self.subTest(broken):
                github_bus._FINISHED_RUN_JOBS.clear()
                self.hub.broken = broken
                self.assertEqual(self.shown(self.sync()), ("integrating", "running", "unknown", "unknown"))
                self.assertEqual((self.hub.dispatches, self.hub.merges), (0, 0))

    def test_an_unchanged_observation_writes_nothing(self):
        self.approved_after_quick()
        self.sync()
        self.sync()
        before = self.board.read_bytes()
        self.sync()
        self.assertEqual(self.board.read_bytes(), before)

    def test_auto_merge_stops_if_review_withdrawn_during_final_github_lookup(self):
        self.approved_after_quick()
        self.sync()
        self.hub.finish(self.hub.runs[-1])

        def gh(args, **kw):
            if args[:2] == ["pr", "view"] and self.premerge.called and self.task()["status"] == "integrating":
                self.call("reopen", "withdraw", actor="Codex2", REVIEWED_SHA=self.sha)
            return self.hub.gh(args, **kw)

        github_bus.run_gh.side_effect = gh
        self.sync()
        self.assertEqual((self.task()["status"], self.hub.merges, self.hub.pr["state"]), ("in_progress", 0, "OPEN"))
        self.assertTrue(self.events("candidate_auto_merge_deferred"))

        # Board read failure right before merge must also stop without merging.
        t = FullCheckAfterApprovalTests()
        t.setUp()
        try:
            t.approved_after_quick()
            t.sync()
            t.hub.finish(t.hub.runs[-1])
            real_load_status = github_bus.load_status
            seen_pr_after_premerge = {"flag": False}

            def gh_mark(args, **kw):
                if args[:2] == ["pr", "view"] and t.premerge.called:
                    seen_pr_after_premerge["flag"] = True
                return t.hub.gh(args, **kw)

            def flaky_load(cfg):
                if seen_pr_after_premerge["flag"]:
                    raise OSError("board unavailable")
                return real_load_status(cfg)

            github_bus.run_gh.side_effect = gh_mark
            with mock.patch.object(github_bus, "load_status", side_effect=flaky_load):
                t.call(
                    "reconcile-candidate", "green", actor="Supervisor",
                    CANDIDATE_HEAD_SHA=t.sha, CANDIDATE_CI_STATUS="success", CANDIDATE_FULL_CHECK_STATUS="success",
                )
                github_bus.request_candidate_auto_merge(
                    t.config, {"tasks": {}}, {"tasks": [t.task()]}, FakeGitHub.REPO)
            self.assertEqual((t.hub.merges, t.hub.pr["state"]), (0, "OPEN"))
        finally:
            t.doCleanups()

    def test_full_check_dispatch_stops_if_review_withdrawn_during_github_lookup(self):
        self.approved_after_quick()
        start = self.hub.count("pr", "view")

        def gh(args, **kw):
            if args[:2] == ["pr", "view"] and self.hub.count("pr", "view") - start == 3:
                self.call("reopen", "withdraw", actor="Codex2", REVIEWED_SHA=self.sha)
            return self.hub.gh(args, **kw)

        github_bus.run_gh.side_effect = gh
        self.sync()
        self.assertEqual((self.task()["status"], self.hub.dispatches), ("in_progress", 0))
        self.assertEqual(self.bus().get("full_check", {}).get("requests", []), [])
        self.assertTrue(self.events("candidate_full_check_deferred"))

        # Re-handoff and re-approve still gets the full dispatch budget.
        github_bus.run_gh.side_effect = self.hub.gh
        self.handoff()
        self.sync()
        self.approve()
        self.sync()
        self.assertEqual(self.hub.dispatches, 1)
        self.assertEqual(len(self.bus()["full_check"]["requests"]), 1)

    def test_trusted_head_change_during_merge_or_dispatch_invalidates_old_generation_only(self):
        # Subtest A: head moves during premerge; restoring the old head must not merge.
        self.approved_after_quick()
        self.sync()
        self.hub.finish(self.hub.runs[-1])

        def during_merge(*_):
            self.hub.pr["headRefOid"] = "b" * 40
            self.hub.quick_run()
            return True, "ok"

        self.premerge.side_effect = during_merge
        task = self.sync()
        self.assertEqual((task["status"], self.hub.merges, self.hub.pr["state"]), ("in_progress", 0, "OPEN"))
        for field in ("reviewed_sha", "candidate_sha", "full_check_status"):
            self.assertNotIn(field, task)
        self.hub.pr["headRefOid"] = self.sha
        self.premerge.side_effect = None
        self.sync()
        self.assertEqual((self.hub.merges, self.hub.pr["state"]), (0, "OPEN"))

        # Subtest B: head moves just before full-check dispatch; restoring old head must not dispatch.
        t = FullCheckAfterApprovalTests()
        t.setUp()
        try:
            t.approved_after_quick()
            start = t.hub.count("pr", "view")

            def gh_move(args, **kw):
                if args[:2] == ["pr", "view"] and t.hub.count("pr", "view") - start == 3:
                    t.hub.pr["headRefOid"] = "b" * 40
                return t.hub.gh(args, **kw)

            github_bus.run_gh.side_effect = gh_move
            task = t.sync()
            self.assertEqual((task["status"], t.hub.dispatches), ("in_progress", 0))
            self.assertNotIn("reviewed_sha", task)
            github_bus.run_gh.side_effect = t.hub.gh
            t.hub.pr["headRefOid"] = t.sha
            t.sync()
            self.assertEqual(t.hub.dispatches, 0)
        finally:
            t.doCleanups()

        # Subtest C: stale approved observation must not clobber a newer unapproved handoff.
        t = FullCheckAfterApprovalTests()
        t.setUp()
        try:
            t.approved_after_quick()
            t.sync()
            t.hub.finish(t.hub.runs[-1])
            old_approved_task = t.task()
            new_sha = t.commit()

            def handoff_new(*_):
                t.call("reopen", "new version", actor="Codex", REVIEWED_SHA=t.sha)
                t.sha = t.hub.pr["headRefOid"] = new_sha
                t.handoff()
                return True, "ok"

            t.premerge.side_effect = handoff_new
            t.sync()
            self.assertEqual((t.task()["status"], t.task()["candidate_sha"], t.hub.merges), ("review", new_sha, 0))
            # Direct stale-generation invalidation call must also leave the new handoff untouched.
            self.assertFalse(
                github_bus.invalidate_approved_candidate_on_head_change(
                    t.config,
                    {"tasks": {}},
                    old_approved_task,
                    int(t.hub.pr["url"].rsplit("/", 1)[-1]),
                    {"headRefOid": "b" * 40, "headRefName": t.BRANCH, "state": "OPEN"},
                )
            )
            self.assertEqual((t.task()["status"], t.task()["candidate_sha"]), ("review", new_sha))
            # Unapproved checkpoint push still preserves the handoff instead of invalidating it.
            t.hub.pr["headRefOid"] = "c" * 40
            t.sync()
            self.assertEqual((t.task()["status"], t.task()["candidate_sha"]), ("review", new_sha))
        finally:
            t.doCleanups()

    def test_reconcile_candidate_rejects_first_time_success_without_matching_head(self):
        # 4a: missing CANDIDATE_HEAD_SHA before first poll.
        self.hub.quick_run()
        self.handoff()
        self.approve()
        res = run_task_board_command(
            self.config,
            "reconcile-candidate",
            ["CARD", "missing head"],
            environ={
                "AI_NAME": "Supervisor",
                "CANDIDATE_CI_STATUS": "success",
                "CANDIDATE_FULL_CHECK_STATUS": "success",
                "MERGE_SHA": "e" * 40,
                "PR_URL": self.hub.pr["url"],
            },
        )
        self.assertFalse(res.ok)
        self.assertIn("CANDIDATE_HEAD_SHA is required", res.error)
        self.assertEqual(self.task()["status"], "integrating")
        self.assertNotIn("ci_sha", self.task())
        self.assertNotIn("merge_sha", self.task())

        # 4b: stale run URL after pushing a new SHA, re-handoff, and approve without head.
        t = FullCheckAfterApprovalTests()
        t.setUp()
        try:
            t.approved_after_quick()
            t.sync()
            t.hub.finish(t.hub.runs[-1])
            t.premerge.return_value = (False, "hold")
            t.sync()
            old_run_url = t.task().get("full_check_run_url", "")
            t.sha = t.hub.pr["headRefOid"] = t.commit()
            t.sync()
            t.handoff()
            t.approve()
            res = run_task_board_command(
                t.config,
                "reconcile-candidate",
                ["CARD", "stale run without head"],
                environ={
                    "AI_NAME": "Supervisor",
                    "CANDIDATE_CI_STATUS": "success",
                    "CANDIDATE_FULL_CHECK_STATUS": "success",
                    "CANDIDATE_FULL_CHECK_URL": old_run_url,
                    "MERGE_SHA": "e" * 40,
                    "PR_URL": t.hub.pr["url"],
                },
            )
            self.assertFalse(res.ok)
            self.assertIn("CANDIDATE_HEAD_SHA is required", res.error)
            self.assertEqual(t.task()["status"], "integrating")
            self.assertNotIn("ci_sha", t.task())
            self.assertNotIn("merge_sha", t.task())

            # Positive control: explicit matching head succeeds, then MERGE_SHA reuses it.
            t.call(
                "reconcile-candidate", "confirmed", actor="Supervisor",
                CANDIDATE_HEAD_SHA=t.sha, CANDIDATE_CI_STATUS="success",
                CANDIDATE_FULL_CHECK_STATUS="success", PR_URL=t.hub.pr["url"],
            )
            self.assertEqual((t.task()["ci_sha"], t.task()["ci_status"]), (t.sha, "success"))
            t.call(
                "reconcile-candidate", "merge-reuse", actor="Supervisor",
                MERGE_SHA="e" * 40, PR_URL=t.hub.pr["url"],
            )
            self.assertEqual((t.task()["status"], t.task()["merge_sha"]), ("acceptance", "e" * 40))
        finally:
            t.doCleanups()

    def test_first_read_trusted_head_change_in_sync_outbound_invalidates_approved_candidate(self):
        self.approved_after_quick()
        self.sync()
        self.hub.finish(self.hub.runs[-1])
        self.premerge.return_value = (False, "hold")
        self.sync()
        self.premerge.return_value = (True, "ok")
        start = self.hub.count("pr", "view")

        def gh(args, **kw):
            if args[:2] == ["pr", "view"]:
                self.hub.pr["headRefOid"] = "b" * 40 if self.hub.count("pr", "view") == start else self.sha
            return self.hub.gh(args, **kw)

        github_bus.run_gh.side_effect = gh
        task = self.sync()
        self.assertEqual(task["status"], "in_progress")
        for field in ("reviewed_sha", "candidate_sha", "full_check_status"):
            self.assertNotIn(field, task)
        self.assertEqual((self.hub.merges, self.hub.pr["state"]), (0, "OPEN"))

        # Restoring the old SHA after invalidation must still not merge.
        github_bus.run_gh.side_effect = self.hub.gh
        self.hub.pr["headRefOid"] = self.sha
        self.sync()
        self.assertEqual(self.hub.merges, 0)

        # Branch mismatch, closed PR, or untrustworthy isDraft on an approved candidate
        # must not invalidate the board or mutate bus_state.
        for override in (
            {"headRefName": "other/branch", "headRefOid": "b" * 40},
            {"state": "CLOSED", "headRefOid": "b" * 40},
            {"isDraft": "true", "headRefOid": "b" * 40},
            {"isDraft": None, "headRefOid": "b" * 40},
            {"isDraft": 1, "headRefOid": "b" * 40},
        ):
            with self.subTest(override=override):
                t = FullCheckAfterApprovalTests()
                t.setUp()
                try:
                    t.approved_after_quick()
                    t.sync()
                    before_task = t.task()
                    before_bus = copy.deepcopy(t.bus())
                    obs = {
                        "url": t.hub.pr["url"],
                        "state": "OPEN",
                        "isDraft": False,
                        "headRefName": t.BRANCH,
                        "headRefOid": t.sha,
                        "statusCheckRollup": [],
                        **override,
                    }
                    bus_state = {"tasks": {"CARD": copy.deepcopy(before_bus)}}
                    with mock.patch.object(github_bus, "candidate_pr_observation", return_value=obs):
                        changed = github_bus.upsert_review_pr(
                            t.config, bus_state, {"tasks": [t.task()]}, FakeGitHub.REPO, t.task()
                        )
                    self.assertFalse(changed)
                    self.assertEqual(t.task(), before_task)
                    self.assertEqual(bus_state["tasks"]["CARD"], before_bus)
                finally:
                    t.doCleanups()

    def test_stale_reconcile_and_exhaustion_do_not_clobber_newer_handoff(self):
        # Part A: regular poll must carry EXPECTED_CANDIDATE_GENERATION.
        self.approved_after_quick()
        self.sync()
        self.hub.finish(self.hub.runs[-1])
        new = self.commit()
        swapped = []

        def gh(args, **kw):
            r = self.hub.gh(args, **kw)
            if not swapped and args[:1] == ["api"] and "/actions/runs/2/jobs?" in args[1]:
                swapped.append(True)
                self.call("reopen", "withdraw", actor="Codex", REVIEWED_SHA=self.sha)
                self.sha = self.hub.pr["headRefOid"] = new
                self.hub.quick_run()
                self.handoff()
                self.assertEqual((self.task()["status"], self.task()["candidate_sha"]), ("review", new))
            return r

        github_bus.run_gh.side_effect = gh
        self.sync()
        self.assertTrue(swapped)
        self.assertEqual((self.task()["status"], self.task()["candidate_sha"]), ("review", new))

        # Part B: retry exhaustion reconcile must also guard against a newer generation.
        t = FullCheckAfterApprovalTests()
        t.setUp()
        try:
            t.approved_after_quick()
            t.hub.on_dispatch = "refuse"
            for _ in range(github_bus.FULL_CHECK_DEFAULTS["max_attempts"] * 2):
                if len(t.bus().get("full_check", {}).get("requests", [])) >= github_bus.FULL_CHECK_DEFAULTS["max_attempts"]:
                    break
                t.sync(1801)
            self.assertEqual(len(t.bus()["full_check"]["requests"]), github_bus.FULL_CHECK_DEFAULTS["max_attempts"])
            new2 = t.commit()
            real_log = github_bus.write_activity_log
            exhaust_swapped = []

            def log_and_handoff(config, payload):
                real_log(config, payload)
                if not exhaust_swapped and payload.get("type") == "candidate_full_check_exhausted":
                    exhaust_swapped.append(True)
                    t.call("reopen", "withdraw", actor="Codex", REVIEWED_SHA=t.sha)
                    t.sha = t.hub.pr["headRefOid"] = new2
                    t.hub.quick_run()
                    t.handoff()
                    self.assertEqual((t.task()["status"], t.task()["candidate_sha"]), ("review", new2))

            with mock.patch.object(github_bus, "write_activity_log", side_effect=log_and_handoff):
                t.sync(1801)
            self.assertTrue(exhaust_swapped)
            self.assertEqual((t.task()["status"], t.task()["candidate_sha"]), ("review", new2))
        finally:
            t.doCleanups()

    def test_unapproved_other_sha_preserves_pending_full_check_request_for_previous_sha(self):
        self.approved_after_quick()
        self.hub.on_dispatch = "accept but lose"
        self.sync()
        old = self.sha
        self.call("reopen", "withdraw", actor="Codex", REVIEWED_SHA=old)
        self.sha = self.hub.pr["headRefOid"] = self.commit()
        self.hub.quick_run()
        self.handoff()
        self.sync()
        self.assertEqual(self.bus()["full_check"]["requests"], [])
        self.call("reopen", "withdraw", actor="Codex2", REVIEWED_SHA=self.sha)
        self.sha = self.hub.pr["headRefOid"] = old
        self.handoff()
        self.sync()
        self.assertNotIn("reviewed_sha", self.task())
        self.approve()
        self.sync()
        self.assertEqual(self.hub.dispatches, 1)
        # After appear timeout and backoff, retry attempt 2 fires.
        self.sync(301)
        self.assertEqual(self.hub.dispatches, 1)
        self.sync(61)
        self.assertEqual(self.hub.dispatches, 2)

    def test_preexisting_cancelled_run_within_tolerance_is_not_bound_to_new_dispatch(self):
        self.approved_after_quick()
        self.hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "cancelled"), conclusion="cancelled")
        self.hub.on_dispatch = "accept but lose"
        self.sync()
        self.sync()
        self.sync(61)
        self.assertEqual(self.hub.dispatches, 1)
        req = self.bus()["full_check"]["requests"][0]
        self.assertIsNone(req.get("run_id"))
        self.assertIsNone(req.get("ended_at"))
        self.sync(210)
        self.assertEqual(self.hub.dispatches, 1)
        self.sync(61)
        self.assertEqual(self.hub.dispatches, 2)

        # Positive control: when dispatch creates a new run, it binds run 3, not cancelled run 2.
        t = FullCheckAfterApprovalTests()
        t.setUp()
        try:
            t.approved_after_quick()
            cancelled = t.hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "cancelled"), conclusion="cancelled")
            t.sync()
            t.sync()
            self.assertEqual(t.hub.dispatches, 1)
            bound_id = t.bus()["full_check"]["requests"][0]["run_id"]
            self.assertEqual(bound_id, t.hub.runs[-1]["id"])
            self.assertNotEqual(bound_id, cancelled["id"])
        finally:
            t.doCleanups()

    def test_withdrawal_after_persist_before_dispatch(self):
        self.approved_after_quick()
        persist = github_bus.persist_bus_state
        withdrawn = []

        def save(config, state):
            persist(config, state)
            if not withdrawn and self.bus().get("full_check", {}).get("requests"):
                withdrawn.append(True)
                self.call("reopen", "withdraw", actor="Codex2", REVIEWED_SHA=self.sha)

        with mock.patch.object(github_bus, "persist_bus_state", side_effect=save):
            self.sync()
        self.assertTrue(withdrawn)
        self.assertEqual((self.task()["status"], self.hub.dispatches), ("in_progress", 0))
        self.assertFalse(self.bus().get("full_check", {}).get("requests"))

        self.handoff()
        self.sync()
        self.approve()
        self.sync()
        self.assertEqual(self.hub.dispatches, 1)
        self.assertEqual(len(self.bus()["full_check"]["requests"]), 1)

    def _run_unbound_pr_case(
        self,
        mode,
        *,
        quick_only=False,
        no_diff=False,
        approval_timing="before",
        change_head=True,
        capture=None,
    ):
        t = FullCheckAfterApprovalTests()
        t.setUp()
        try:
            t.config["github_bus"]["templates"] = {
                "review_pr": "tools/development-orchestrator/templates/github_review_pr.md"
            }
            orig_sha = t.sha
            if quick_only:
                t.hub.quick_run()
            else:
                t.hub.add_run("pull_request", dict.fromkeys(FULL, "success"))
            t.call("handoff", "Codex2", "for review", actor="Codex",
                   CANDIDATE_SHA=orig_sha, CANDIDATE_BRANCH=t.BRANCH)
            if approval_timing == "before":
                t.approve()
            new_sha = t.commit()
            if capture is not None:
                capture.update(orig_sha=orig_sha, new_sha=new_sha)
            counts = {"list": 0, "view": 0, "sync": 0}
            approved = {"done": approval_timing == "before"}
            quick_added = {"done": False}
            ready_calls = []

            def wrapped_gh(args, **kw):
                if args[:2] == ["pr", "list"]:
                    counts["list"] += 1
                    trigger = (
                        (mode == "first_list" and counts["list"] == 1)
                        or (mode == "first_sync" and counts["sync"] == 1)
                    )
                    if trigger and approval_timing == "mid_query" and not approved["done"]:
                        t.approve()
                        assert t.task()["reviewed_sha"] == orig_sha
                        approved["done"] = True
                    head = new_sha if (change_head and trigger) else orig_sha
                    t.hub.pr["headRefOid"] = head
                    if approval_timing != "before" and not quick_only and head == new_sha and not quick_added["done"]:
                        t.hub.quick_run()
                        quick_added["done"] = True
                    return subprocess.CompletedProcess(
                        ["gh", *args], 0, json.dumps([dict(t.hub.pr, number=5)]), ""
                    )
                if args[:2] == ["pr", "edit"]:
                    return subprocess.CompletedProcess(["gh", *args], 0, "", "")
                if args[:2] == ["pr", "ready"]:
                    ready_calls.append(t.hub.pr["headRefOid"])
                    return subprocess.CompletedProcess(["gh", *args], 0, "", "")
                if args[:2] == ["pr", "view"]:
                    counts["view"] += 1
                    trigger = (
                        (mode == "first_view" and counts["view"] == 1)
                        or (mode == "first_sync" and counts["sync"] == 1)
                    )
                    if trigger and approval_timing == "mid_query" and not approved["done"]:
                        t.approve()
                        assert t.task()["reviewed_sha"] == orig_sha
                        approved["done"] = True
                    head = new_sha if (change_head and trigger) else orig_sha
                    t.hub.pr["headRefOid"] = head
                    if approval_timing != "before" and not quick_only and head == new_sha and not quick_added["done"]:
                        t.hub.quick_run()
                        quick_added["done"] = True
                return t.hub.gh(args, **kw)

            with (
                mock.patch.object(github_bus, "ROOT", t.root),
                mock.patch.object(github_bus.run_gh, "side_effect", wrapped_gh),
                mock.patch.object(github_bus, "branch_has_diff", return_value=not no_diff),
            ):
                counts["sync"] = 1
                first_task = t.sync()
                counts["sync"] = 2
                second_task = t.sync()
            bus_path = t.root / "bus.json"
            bus_entry = (json.loads(bus_path.read_text())["tasks"].get("CARD") or {}) if bus_path.exists() else {}
            return first_task, second_task, t.hub.dispatches, t.hub.merges, ready_calls, bus_entry
        finally:
            t.doCleanups()

    def test_unbound_pr_discovery_and_adoption_invalidate_approved_candidate_on_head_change(self):
        for quick_only in (False, True):
            for mode in ("first_list", "first_view", "first_sync"):
                with self.subTest(quick_only=quick_only, mode=mode):
                    first_task, second_task, dispatches, merges, ready_calls, bus = self._run_unbound_pr_case(
                        mode, quick_only=quick_only
                    )
                    self.assertEqual(first_task["status"], "in_progress")
                    self.assertEqual(second_task["status"], "in_progress")
                    for field in ("reviewed_sha", "candidate_sha", "full_check_status"):
                        self.assertNotIn(field, second_task)
                    self.assertEqual((dispatches, merges, ready_calls), (0, 0, []))
                    self.assertIsNone(bus.get("review_pr"))

        # branch_has_diff=False forces first pr list into candidate_pr_for_task.
        for quick_only in (False, True):
            with self.subTest(quick_only=quick_only, mode="first_list_no_diff"):
                first_task, second_task, dispatches, merges, ready_calls, bus = self._run_unbound_pr_case(
                    "first_list", quick_only=quick_only, no_diff=True
                )
                self.assertEqual(first_task["status"], "in_progress")
                self.assertEqual(second_task["status"], "in_progress")
                for field in ("reviewed_sha", "candidate_sha", "full_check_status"):
                    self.assertNotIn(field, second_task)
                self.assertEqual((dispatches, merges, ready_calls), (0, 0, []))

        # Positive controls: all reads stay on original SHA A.
        with self.subTest(mode="control_quick"):
            _, second_task, dispatches, merges, _, _ = self._run_unbound_pr_case("none", quick_only=True)
            self.assertEqual((second_task["status"], dispatches, merges), ("integrating", 1, 0))
        with self.subTest(mode="control_full"):
            _, second_task, dispatches, merges, _, _ = self._run_unbound_pr_case("none", quick_only=False)
            self.assertEqual((second_task["status"], dispatches, merges), ("acceptance", 0, 1))

    def test_unbound_pr_discovery_ignores_untrusted_or_unapproved_head_change(self):
        # Untrusted list/view payloads must not invalidate an approved candidate.
        for override in (
            {"headRefName": "other/branch", "headRefOid": "b" * 40},
            {"state": "CLOSED", "headRefOid": "b" * 40},
            {"isDraft": "true", "headRefOid": "b" * 40},
            {"isDraft": None, "headRefOid": "b" * 40},
            {"isDraft": 1, "headRefOid": "b" * 40},
            {"headRefOid": "not-a-sha"},
        ):
            with self.subTest(entry="upsert_list", override=override):
                t = FullCheckAfterApprovalTests()
                t.setUp()
                try:
                    t.config["github_bus"]["templates"] = {
                        "review_pr": "tools/development-orchestrator/templates/github_review_pr.md"
                    }
                    t.hub.quick_run()
                    t.call("handoff", "Codex2", "for review", actor="Codex",
                           CANDIDATE_SHA=t.sha, CANDIDATE_BRANCH=t.BRANCH)
                    t.approve()
                    before_task = t.task()
                    found = {
                        "number": 5, "url": t.hub.pr["url"], "state": "OPEN",
                        "headRefName": t.BRANCH, "headRefOid": t.sha, **override,
                    }
                    with (
                        mock.patch.object(github_bus, "ROOT", t.root),
                        mock.patch.object(github_bus, "branch_has_diff", return_value=True),
                        mock.patch.object(github_bus, "find_existing_pr", return_value=found),
                    ):
                        changed = github_bus.upsert_review_pr(
                            t.config, {"tasks": {}}, {"tasks": [t.task()]}, FakeGitHub.REPO, t.task()
                        )
                    self.assertFalse(changed)
                    self.assertEqual(t.task(), before_task)
                finally:
                    t.doCleanups()

            with self.subTest(entry="candidate_pr_for_task", override=override):
                t = FullCheckAfterApprovalTests()
                t.setUp()
                try:
                    t.hub.quick_run()
                    t.call("handoff", "Codex2", "for review", actor="Codex",
                           CANDIDATE_SHA=t.sha, CANDIDATE_BRANCH=t.BRANCH)
                    t.approve()
                    before_task = t.task()
                    found = {
                        "number": 5, "url": t.hub.pr["url"], "state": "OPEN",
                        "headRefName": t.BRANCH, "headRefOid": t.sha, **override,
                    }
                    with mock.patch.object(github_bus, "find_existing_pr", return_value=found):
                        number = github_bus.candidate_pr_for_task(
                            t.config, {"tasks": {}}, FakeGitHub.REPO, t.task()
                        )
                    self.assertIsNone(number)
                    self.assertEqual(t.task(), before_task)
                finally:
                    t.doCleanups()

            with self.subTest(entry="upsert_view", override=override):
                t = FullCheckAfterApprovalTests()
                t.setUp()
                try:
                    t.config["github_bus"]["templates"] = {
                        "review_pr": "tools/development-orchestrator/templates/github_review_pr.md"
                    }
                    t.hub.quick_run()
                    t.call("handoff", "Codex2", "for review", actor="Codex",
                           CANDIDATE_SHA=t.sha, CANDIDATE_BRANCH=t.BRANCH)
                    t.approve()
                    before_task = t.task()
                    obs = {
                        "url": t.hub.pr["url"], "state": "OPEN", "isDraft": False,
                        "headRefName": t.BRANCH, "headRefOid": t.sha,
                        "statusCheckRollup": [], **override,
                    }
                    def wrapped_gh(args, **kw):
                        if args[:2] == ["pr", "edit"]:
                            return subprocess.CompletedProcess(["gh", *args], 0, "", "")
                        return t.hub.gh(args, **kw)
                    with (
                        mock.patch.object(github_bus, "ROOT", t.root),
                        mock.patch.object(github_bus, "branch_has_diff", return_value=True),
                        mock.patch.object(github_bus, "find_existing_pr",
                                          return_value={"number": 5, "url": t.hub.pr["url"],
                                                        "headRefName": t.BRANCH, "headRefOid": t.sha, "state": "OPEN"}),
                        mock.patch.object(github_bus, "candidate_pr_observation", return_value=obs),
                        mock.patch.object(github_bus.run_gh, "side_effect", wrapped_gh),
                    ):
                        changed = github_bus.upsert_review_pr(
                            t.config, {"tasks": {}}, {"tasks": [t.task()]}, FakeGitHub.REPO, t.task()
                        )
                    self.assertFalse(changed)
                    self.assertEqual(t.task(), before_task)
                finally:
                    t.doCleanups()

        # Stale approved snapshot must not clobber a newer handoff generation.
        with self.subTest(entry="stale_snapshot"):
            t = FullCheckAfterApprovalTests()
            t.setUp()
            try:
                t.config["github_bus"]["templates"] = {
                    "review_pr": "tools/development-orchestrator/templates/github_review_pr.md"
                }
                orig_sha = t.sha
                t.hub.quick_run()
                t.call("handoff", "Codex2", "for review", actor="Codex",
                       CANDIDATE_SHA=orig_sha, CANDIDATE_BRANCH=t.BRANCH)
                t.approve()
                stale_task = t.task()
                new_sha = t.commit()
                t.call("reopen", "new version", actor="Codex", REVIEWED_SHA=orig_sha)
                t.sha = t.hub.pr["headRefOid"] = new_sha
                t.call("handoff", "Codex2", "new review", actor="Codex",
                       CANDIDATE_SHA=new_sha, CANDIDATE_BRANCH=t.BRANCH)
                found = {
                    "number": 5, "url": t.hub.pr["url"], "state": "OPEN",
                    "headRefName": t.BRANCH, "headRefOid": "b" * 40,
                }
                with (
                    mock.patch.object(github_bus, "ROOT", t.root),
                    mock.patch.object(github_bus, "branch_has_diff", return_value=True),
                    mock.patch.object(github_bus, "find_existing_pr", return_value=found),
                ):
                    self.assertFalse(
                        github_bus.upsert_review_pr(
                            t.config, {"tasks": {}}, {"tasks": [stale_task]}, FakeGitHub.REPO, stale_task
                        )
                    )
                    self.assertIsNone(
                        github_bus.candidate_pr_for_task(
                            t.config, {"tasks": {}}, FakeGitHub.REPO, stale_task
                        )
                    )
                self.assertEqual((t.task()["status"], t.task()["candidate_sha"]), ("review", new_sha))
            finally:
                t.doCleanups()

        # Unapproved checkpoint push preserves the handoff checkpoint and does not adopt B.
        with self.subTest(entry="unapproved_review"):
            t = FullCheckAfterApprovalTests()
            t.setUp()
            try:
                t.config["github_bus"]["templates"] = {
                    "review_pr": "tools/development-orchestrator/templates/github_review_pr.md"
                }
                orig_sha = t.sha
                t.hub.quick_run()
                t.call("handoff", "Codex2", "for review", actor="Codex",
                       CANDIDATE_SHA=orig_sha, CANDIDATE_BRANCH=t.BRANCH)
                new_sha = t.commit()
                found = {
                    "number": 5, "url": t.hub.pr["url"], "state": "OPEN",
                    "headRefName": t.BRANCH, "headRefOid": new_sha,
                }
                with (
                    mock.patch.object(github_bus, "ROOT", t.root),
                    mock.patch.object(github_bus, "branch_has_diff", return_value=True),
                    mock.patch.object(github_bus, "find_existing_pr", return_value=found),
                ):
                    self.assertFalse(
                        github_bus.upsert_review_pr(
                            t.config, {"tasks": {}}, {"tasks": [t.task()]}, FakeGitHub.REPO, t.task()
                        )
                    )
                    self.assertIsNone(
                        github_bus.candidate_pr_for_task(
                            t.config, {"tasks": {}}, FakeGitHub.REPO, t.task()
                        )
                    )
                self.assertEqual((t.task()["status"], t.task()["candidate_sha"]), ("review", orig_sha))
            finally:
                t.doCleanups()

    def test_rerun_of_earlier_full_check_run_blocks_merge_and_returns_on_failure(self):
        full_ok = dict.fromkeys(FULL, "success")
        # Group A: rerun begins during premerge re-check.
        for target in ("r1", "r2"):
            for conclusion in (None, "failure"):
                with self.subTest(group="premerge", target=target, conclusion=conclusion):
                    t = FullCheckAfterApprovalTests()
                    t.setUp()
                    try:
                        r1 = t.hub.add_run("pull_request", full_ok)
                        t.hub.now += timedelta(minutes=1)
                        r2 = t.hub.add_run("workflow_dispatch", full_ok)
                        t.handoff()
                        t.approve()
                        chosen = r1 if target == "r1" else r2

                        def during(*_, run=chosen, x=conclusion, hub=t.hub):
                            hub.now += timedelta(minutes=1)
                            stamp = hub.now.isoformat()
                            hub.set_jobs(
                                run,
                                dict.fromkeys(FULL, x),
                                status="completed" if x else "in_progress",
                                conclusion=x,
                                run_attempt=2,
                                run_started_at=stamp,
                                updated_at=stamp,
                            )
                            return True, "ok"

                        t.premerge.side_effect = during
                        t.sync()
                        self.assertEqual((t.hub.merges, t.hub.pr["state"]), (0, "OPEN"))
                        self.assertTrue(t.events("candidate_auto_merge_deferred"))
                    finally:
                        t.doCleanups()

        # Group B: rerun happens before normal sync poll.
        for target in ("r1", "r2"):
            for conclusion in (None, "failure"):
                with self.subTest(group="poll", target=target, conclusion=conclusion):
                    t = FullCheckAfterApprovalTests()
                    t.setUp()
                    try:
                        r1 = t.hub.add_run("workflow_dispatch", full_ok)
                        t.hub.now += timedelta(minutes=1)
                        r2 = t.hub.add_run("workflow_dispatch", full_ok)
                        t.hub.quick_run()
                        t.handoff()
                        t.approve()
                        t.hub.now += timedelta(minutes=1)
                        stamp = t.hub.now.isoformat()
                        chosen = r1 if target == "r1" else r2
                        t.hub.set_jobs(
                            chosen,
                            dict.fromkeys(FULL, conclusion),
                            status="completed" if conclusion else "in_progress",
                            conclusion=conclusion,
                            run_attempt=2,
                            run_started_at=stamp,
                            updated_at=stamp,
                        )
                        task = t.sync()
                        self.assertEqual((t.hub.merges, t.hub.pr["state"]), (0, "OPEN"))
                        if conclusion is None:
                            self.assertEqual(
                                (task["status"], task["ci_status"], task["full_check_status"]),
                                ("integrating", "running", "running"),
                            )
                        else:
                            self.assertEqual(
                                (task["status"], task["ci_status"], task["full_check_status"]),
                                ("in_progress", "failure", "failure"),
                            )
                    finally:
                        t.doCleanups()

    def test_mid_query_approval_with_head_change_on_bound_pr_invalidates_old_generation(self):
        # 6 failing cases (quick_only in False/True x view offset 0/1/2)
        # + 18 controls (pre_approved, unapproved, no_head_change).
        for quick_only in (False, True):
            for offset in (0, 1, 2):
                for mode in ("mid_query", "pre_approved", "unapproved", "no_head_change"):
                    with self.subTest(quick_only=quick_only, offset=offset, mode=mode):
                        t = FullCheckAfterApprovalTests()
                        t.setUp()
                        try:
                            orig_sha = t.sha
                            if quick_only:
                                t.hub.quick_run()
                            else:
                                t.hub.add_run("pull_request", dict.fromkeys(FULL, "success"))
                            t.handoff()
                            t.sync()
                            if mode == "pre_approved":
                                t.approve()
                                self.assertEqual(t.task()["reviewed_sha"], orig_sha)
                            new_sha = t.commit()
                            n = t.hub.count("pr", "view")

                            def gh(args, hub=t.hub, target=n + offset, m=mode, a=orig_sha, b=new_sha, **kw):
                                if args[:2] == ["pr", "view"]:
                                    if hub.count("pr", "view") == target:
                                        if m in ("mid_query", "no_head_change"):
                                            t.approve()
                                            assert t.task()["reviewed_sha"] == a
                                        if m in ("mid_query", "pre_approved", "unapproved"):
                                            hub.pr["headRefOid"] = b
                                            hub.quick_run()
                                    else:
                                        hub.pr["headRefOid"] = a
                                return hub.gh(args, **kw)

                            github_bus.run_gh.side_effect = gh
                            t.sync()
                            row = t.sync()
                            result = (row["status"], bool(row.get("reviewed_sha")), t.hub.dispatches, t.hub.merges)
                            if mode in ("mid_query", "pre_approved"):
                                self.assertEqual(result, ("in_progress", False, 0, 0))
                                for field in ("reviewed_sha", "candidate_sha", "full_check_status"):
                                    self.assertNotIn(field, row)
                                self.assertEqual(t.hub.pr["state"], "OPEN")
                            elif mode == "unapproved":
                                self.assertEqual(result, ("review", False, 0, 0))
                                self.assertEqual(row["candidate_sha"], orig_sha)
                            else:
                                expected = ("integrating", True, 1, 0) if quick_only else ("acceptance", True, 0, 1)
                                self.assertEqual(result, expected)
                        finally:
                            t.doCleanups()

        # After invalidation and restoring A, re-handoff + fresh approval works normally.
        with self.subTest(control="rehandoff_after_invalidation"):
            t = FullCheckAfterApprovalTests()
            t.setUp()
            try:
                orig_sha = t.sha
                t.hub.quick_run()
                t.handoff()
                t.sync()
                new_sha = t.commit()
                n = t.hub.count("pr", "view")

                def gh(args, **kw):
                    if args[:2] == ["pr", "view"]:
                        if t.hub.count("pr", "view") == n:
                            t.approve()
                            assert t.task()["reviewed_sha"] == orig_sha
                            t.hub.pr["headRefOid"] = new_sha
                            t.hub.quick_run()
                        else:
                            t.hub.pr["headRefOid"] = orig_sha
                    return t.hub.gh(args, **kw)

                github_bus.run_gh.side_effect = gh
                t.sync()
                self.assertEqual((t.task()["status"], t.hub.dispatches, t.hub.merges), ("in_progress", 0, 0))
                github_bus.run_gh.side_effect = t.hub.gh
                t.hub.pr["headRefOid"] = orig_sha
                t.sync()
                self.assertEqual((t.task()["status"], t.hub.dispatches, t.hub.merges), ("in_progress", 0, 0))
                t.handoff()
                t.sync()
                t.approve()
                t.sync()
                self.assertEqual((t.task()["status"], t.hub.dispatches, t.hub.merges), ("integrating", 1, 0))
            finally:
                t.doCleanups()

        # Untrusted observations during mid-query approval must not invalidate.
        for override in (
            {"headRefName": "other/branch", "headRefOid": "b" * 40},
            {"state": "CLOSED", "headRefOid": "b" * 40},
            {"isDraft": "true", "headRefOid": "b" * 40},
            {"headRefOid": "not-a-sha"},
        ):
            with self.subTest(control="untrusted_mid_query", override=override):
                t = FullCheckAfterApprovalTests()
                t.setUp()
                try:
                    t.hub.quick_run()
                    t.handoff()
                    stale_review_task = t.task()
                    t.approve()
                    approved_task = t.task()
                    obs = {
                        "url": t.hub.pr["url"],
                        "state": "OPEN",
                        "isDraft": False,
                        "headRefName": t.BRANCH,
                        "headRefOid": t.sha,
                        "statusCheckRollup": [],
                        **override,
                    }
                    changed = github_bus.invalidate_approved_candidate_on_head_change(
                        t.config, {"tasks": {}}, stale_review_task, 5, obs
                    )
                    self.assertFalse(changed)
                    self.assertEqual(t.task(), approved_task)
                finally:
                    t.doCleanups()

        # Stale review snapshot must not clobber a newer handoff generation (review or integrating).
        for g2_approved in (False, True):
            with self.subTest(control="stale_review_snapshot_g2", g2_approved=g2_approved):
                t = FullCheckAfterApprovalTests()
                t.setUp()
                try:
                    t.hub.quick_run()
                    t.handoff()
                    stale_review_task = t.task()
                    t.approve()
                    t.call("reopen", "new version", actor="Codex2", REVIEWED_SHA=t.sha)
                    g2_sha = t.commit()
                    t.sha = t.hub.pr["headRefOid"] = g2_sha
                    t.hub.quick_run()
                    t.handoff()
                    if g2_approved:
                        t.approve()
                    expected_task = t.task()
                    changed = github_bus.invalidate_approved_candidate_on_head_change(
                        t.config,
                        {"tasks": {}},
                        stale_review_task,
                        5,
                        {
                            "url": t.hub.pr["url"],
                            "state": "OPEN",
                            "isDraft": False,
                            "headRefName": t.BRANCH,
                            "headRefOid": "b" * 40,
                        },
                    )
                    self.assertFalse(changed)
                    self.assertEqual(t.task(), expected_task)
                finally:
                    t.doCleanups()

    def test_mid_query_approval_with_head_change_on_unbound_pr_invalidates_old_generation(self):
        # 6 failing cases (quick_only in False/True x first_list, first_view, first_list_no_diff)
        # + 12 controls (unapproved head move, mid_query without head change).
        cases = (("first_list", False), ("first_view", False), ("first_list", True))
        for quick_only in (False, True):
            for mode, no_diff in cases:
                label = f"{mode}_no_diff" if no_diff else mode
                with self.subTest(quick_only=quick_only, mode=label, case="mid_query_head_change"):
                    first_task, second_task, dispatches, merges, ready_calls, bus = self._run_unbound_pr_case(
                        mode,
                        quick_only=quick_only,
                        no_diff=no_diff,
                        approval_timing="mid_query",
                        change_head=True,
                    )
                    self.assertEqual(first_task["status"], "in_progress")
                    self.assertEqual(second_task["status"], "in_progress")
                    for field in ("reviewed_sha", "candidate_sha", "full_check_status"):
                        self.assertNotIn(field, second_task)
                    self.assertEqual((dispatches, merges, ready_calls), (0, 0, []))
                    self.assertIsNone(bus.get("review_pr"))

                with self.subTest(quick_only=quick_only, mode=label, case="control_unapproved"):
                    captured = {}
                    _, second_task, dispatches, merges, _, _ = self._run_unbound_pr_case(
                        mode,
                        quick_only=quick_only,
                        no_diff=no_diff,
                        approval_timing="none",
                        change_head=True,
                        capture=captured,
                    )
                    self.assertEqual(
                        (second_task["status"], bool(second_task.get("reviewed_sha")), dispatches, merges),
                        ("review", False, 0, 0),
                    )
                    self.assertEqual(second_task["candidate_sha"], captured["orig_sha"])

                with self.subTest(quick_only=quick_only, mode=label, case="control_no_head_change"):
                    _, second_task, dispatches, merges, _, _ = self._run_unbound_pr_case(
                        mode,
                        quick_only=quick_only,
                        no_diff=no_diff,
                        approval_timing="mid_query",
                        change_head=False,
                    )
                    expected = ("integrating", True, 1, 0) if quick_only else ("acceptance", True, 0, 1)
                    self.assertEqual(
                        (second_task["status"], bool(second_task.get("reviewed_sha")), dispatches, merges),
                        expected,
                    )

    def test_the_switch_stops_requests_but_not_the_gate(self):
        self.config["github_bus"]["full_check"] = {"enabled": False}
        self.approved_after_quick()
        self.sync()
        self.sync()
        self.assertEqual((self.hub.dispatches, self.hub.merges), (0, 0))

    def _prepare_ux5_match_legacy_state(self, *, quick_links):
        repo = "ajoe734/longhao-advisory-ops-platform"
        branch = "claude/ux5-match-clean"
        candidate_sha = "041d24b451e7fd437a273ccf192b6ae0dad34af0"
        stale_sha = "82772df911be80fd516dfae651704e36f5cbcd61"
        merge_sha = "ec5beb8e535639738e1f5df523523993758eb2ae"
        generation = "36f8652a5eec489f852c361d65775f67"
        pr_number = 756
        pr_url = f"https://github.com/{repo}/pull/{pr_number}"
        quick_id = 52954045463
        full_id = 52954103963
        full_url = f"https://github.com/{repo}/actions/runs/{full_id}"
        quick_url = f"https://github.com/{repo}/actions/runs/{quick_id}"
        repo_obj = {"full_name": repo}

        self.config["github_bus"]["repo"] = repo
        self.config["agents"] = {
            "claude": {"id": "claude", "display_name": "Claude", "provider": "claude"},
            "antigravity2": {"id": "antigravity2", "display_name": "Antigravity2", "provider": "antigravity2"},
        }
        # Mutate the existing FakeGitHub instance because setUp bound run_gh to self.hub.gh.
        self.hub.REPO = repo
        self.hub.merge_sha = merge_sha
        self.hub.read_state = lambda: json.loads((self.root / "bus.json").read_text())["tasks"].get("UX5-MATCH", {})
        self.hub.now = datetime(2026, 12, 31, 14, 15, 0, tzinfo=timezone.utc)
        self.hub.pr.update(
            url=pr_url,
            state="MERGED",
            isDraft=False,
            headRefName=branch,
            headRefOid=candidate_sha,
            mergeStateStatus="UNKNOWN",
            mergeCommit={"oid": merge_sha},
        )
        quick = {
            "id": quick_id,
            "run_attempt": 1,
            "workflow_id": 7,
            "path": POLICY["workflow"],
            "event": "pull_request",
            "head_branch": branch,
            "head_sha": candidate_sha,
            "pull_requests": quick_links,
            "repository": repo_obj,
            "head_repository": repo_obj,
            "created_at": "2026-12-31T13:55:00Z",
            "run_started_at": "2026-12-31T13:55:05Z",
            "updated_at": "2026-12-31T13:56:00Z",
            "status": "completed",
            "conclusion": "success",
            "html_url": quick_url,
        }
        full = {
            "id": full_id,
            "run_attempt": 1,
            "workflow_id": 7,
            "path": POLICY["workflow"],
            "event": "workflow_dispatch",
            "head_branch": branch,
            "head_sha": candidate_sha,
            "pull_requests": [],
            "repository": repo_obj,
            "head_repository": repo_obj,
            "created_at": "2026-12-31T13:57:00Z",
            "run_started_at": "2026-12-31T13:57:05Z",
            "updated_at": "2026-12-31T14:11:00Z",
            "status": "completed",
            "conclusion": "success",
            "html_url": full_url,
        }
        self.hub.runs = [quick, full]
        self.hub.set_jobs(
            quick,
            {**dict.fromkeys(QUICK, "success"), **dict.fromkeys(FULL, "skipped")},
        )
        for job in self.hub.jobs[quick_id]:
            job["run_attempt"] = 1
        self.hub.set_jobs(full, {**dict.fromkeys(QUICK, "skipped"), **dict.fromkeys(FULL, "success")})
        for job in self.hub.jobs[full_id]:
            job["run_attempt"] = 1
        self.hub.hidden_run = full_id
        self.hub.history = [[{
            "number": pr_number,
            "html_url": pr_url,
            "state": "closed",
            "draft": False,
            "created_at": "2026-12-31T13:50:00Z",
            "merged_at": "2026-12-31T14:12:25Z",
            "merge_commit_sha": merge_sha,
            "base": {"ref": "dev", "repo": repo_obj},
            "head": {"ref": branch, "sha": candidate_sha, "repo": repo_obj},
        }]]
        task = {
            "id": "UX5-MATCH",
            "owner": "Claude",
            "reviewer": "Antigravity2",
            "status": "integrating",
            "title": "適合度匹配、釐清與重大變動重評",
            "phase": "UX v5",
            "task_class": "implementation",
            "candidate_lifecycle_version": 1,
            "mutates_canonical": True,
            "depends_on": [],
            "artifacts": [],
            "acceptance": [],
            "required_acceptance": ["operational_acceptance_sha", "ux_v5_acceptance_report"],
            "eligible_agents": {"owner": ["Claude"], "reviewer": ["Antigravity2"]},
            "candidate_sha": candidate_sha,
            "candidate_branch": branch,
            "candidate_generation": generation,
            "candidate_review_handoff": {
                "owner": "Claude",
                "reviewer": "Antigravity2",
                "candidate_sha": candidate_sha,
                "candidate_branch": branch,
                "candidate_generation": generation,
            },
            "pr_url": pr_url,
            "ci_run_url": full_url,
            "ci_status": "running",
            "ci_sha": candidate_sha,
            "quick_check_status": "unknown",
            "full_check_status": "unknown",
            "full_check_run_url": full_url,
            "reviewed_sha": candidate_sha,
        }
        self.board.write_text(json.dumps({"sprint": "test", "objective": "UX5-MATCH", "tasks": [task]}))
        entry = {
            "review_pr": {
                "number": pr_number,
                "url": pr_url,
                "branch": branch,
                "head_sha": candidate_sha,
                "state": "bound",
            },
            "ops_issue": None,
            "last_review_hash": None,
            "last_issue_hash": None,
            "auto_merge_candidate_sha": stale_sha,
            "full_check": {
                "candidate_sha": candidate_sha,
                "candidate_generation": generation,
                "requests": [],
                "by_sha": {
                    stale_sha: {
                        "candidate_generation": "f1aa2c3b997a414a88f9fe5412caeb7c",
                        "requests": [
                            {
                                "requested_at": "2026-12-29T15:14:56Z",
                                "reason": "approved",
                                "outcome": "accepted",
                                "run_id": 52550028149,
                                "run_url": f"https://github.com/{repo}/actions/runs/52550028149",
                                "conclusion": "success",
                            }
                        ],
                    }
                },
            },
            "auto_merge_retry_sha": candidate_sha,
            "auto_merge_retry_at": "2026-12-31T14:17:29+00:00",
            "auto_merge_deferred": (
                f"GitHub CLI timed out after 8s while running: gh pr merge {pr_number} "
                f"--repo {repo} --squash --match-head-commit {candidate_sha}"
            ),
        }
        bus_state = {
            "version": 1,
            "repo": repo,
            "last_sync_at": "2026-12-31T14:14:00Z",
            "offline_until": None,
            "last_error": None,
            "processed_review_ids": [],
            "processed_comment_ids": [],
            "processed_webhook_deliveries": [],
            "tasks": {"UX5-MATCH": entry},
        }
        (self.root / "bus.json").write_text(json.dumps(bus_state))
        return repo, candidate_sha, merge_sha, full_url, quick, full, entry

    def test_timed_out_merge_that_landed_reconciles_once_after_recovery(self):
        created = self.hub.now.isoformat()
        self.hub.now += timedelta(minutes=1)
        quick = self.hub.add_run(
            "pull_request",
            {**dict.fromkeys(QUICK, "success"), **dict.fromkeys(FULL, "skipped")},
        )
        self.handoff()
        self.approve()
        self.sync()
        full = self.hub.runs[-1]
        self.hub.finish(full, **{"quick-checks": "skipped"})
        self._split_metadata()
        self.hub.on_merge = "merge_timeout"
        self.hub.pr["mergeCommit"] = {"oid": self.hub.merge_sha}
        pr = self._merged_pr(5, created)
        # Restore OPEN until gh pr merge executes the timeout-after-merge side effect.
        self.hub.pr.update(state="OPEN", mergeCommit=None)

        after_timeout = self.sync()
        self.assertEqual(after_timeout["status"], "integrating")
        self.assertFalse(after_timeout.get("merge_sha"))
        self.assertEqual(self.hub.pr["state"], "MERGED")
        self.assertEqual(self.hub.merges, 1)
        recorded = self.hub.on_disk_at_merge["auto_merge"]
        self.assertEqual(recorded["outcome"], "unknown")
        self.assertEqual(recorded["candidate_sha"], self.sha)
        self.assertEqual(recorded["candidate_generation"], self.task()["candidate_generation"])
        self.assertEqual(recorded["branch"], self.BRANCH)
        self.assertEqual(recorded["pr_number"], 5)
        self.assertEqual(recorded["pr_url"], self.hub.pr["url"])
        self.assertEqual(recorded["full_check_run_url"], full["html_url"])
        self.assertEqual(self.bus()["auto_merge"]["outcome"], "unknown")

        # After merge GitHub may hide the workflow_dispatch run and drop PR links on quick.
        self.hub.hidden_run = full["id"]
        quick["pull_requests"] = []
        pr["merged_at"] = (self.hub.now + timedelta(seconds=1)).isoformat()
        self.hub.history = [[pr]]
        for run in self.hub.runs:
            run["updated_at"] = self.hub.now.isoformat()
        accepted = self.sync()
        self.assertEqual(self.shown(accepted), ("acceptance", "success", "success", "success"))
        self.assertEqual(accepted["merge_sha"], pr["merge_commit_sha"])
        self.assertEqual((accepted["ci_run_url"], accepted["full_check_run_url"]), (full["html_url"],) * 2)
        self.assertEqual(self.bus()["auto_merge"]["outcome"], "merged")
        for _ in range(3):
            self.assertEqual(self.sync(), accepted)
        self.assertEqual((self.hub.dispatches, self.hub.merges), (1, 1))
        events = map(json.loads, (self.root / "ai-activity-log.jsonl").read_text().splitlines())
        self.assertEqual(
            [e["merge_sha"] for e in events if e["type"] == "candidate_reconciled" and e.get("merge_sha")],
            [pr["merge_commit_sha"]],
        )

    def test_legacy_ux5_match_timed_out_merge_reconciles_without_manual_edits(self):
        for label, quick_links in (("unlinked_quick", []), ("linked_quick", [{"number": 756}])):
            with self.subTest(label=label):
                fixture = FullCheckAfterApprovalTests()
                fixture.setUp()
                try:
                    repo, candidate_sha, merge_sha, full_url, _, _, _ = (
                        fixture._prepare_ux5_match_legacy_state(quick_links=quick_links)
                    )
                    accepted = fixture.sync()
                    self.assertEqual(fixture.shown(accepted), ("acceptance", "success", "success", "success"))
                    self.assertEqual(accepted["merge_sha"], merge_sha)
                    self.assertEqual((accepted["ci_run_url"], accepted["full_check_run_url"]), (full_url, full_url))
                    bus_entry = json.loads((fixture.root / "bus.json").read_text())["tasks"]["UX5-MATCH"]
                    self.assertEqual(bus_entry["auto_merge"]["outcome"], "merged")
                    self.assertEqual(bus_entry["auto_merge"]["candidate_sha"], candidate_sha)
                    for legacy_key in (
                        "auto_merge_candidate_sha",
                        "auto_merge_retry_sha",
                        "auto_merge_retry_at",
                        "auto_merge_deferred",
                    ):
                        self.assertNotIn(legacy_key, bus_entry)
                    for _ in range(3):
                        self.assertEqual(fixture.sync(), accepted)
                    self.assertEqual((fixture.hub.dispatches, fixture.hub.merges), (0, 0))
                    events = map(json.loads, (fixture.root / "ai-activity-log.jsonl").read_text().splitlines())
                    self.assertEqual(
                        [e["merge_sha"] for e in events if e["type"] == "candidate_reconciled" and e.get("merge_sha")],
                        [merge_sha],
                    )
                finally:
                    fixture.doCleanups()

        # Negative controls: legacy shape must never be trusted when any required field is wrong.
        negatives = (
            ("refusal_message", lambda entry, repo, sha: entry.update(auto_merge_deferred="HTTP 405: Pull Request is not mergeable")),
            ("wrong_retry_sha", lambda entry, repo, sha: entry.update(auto_merge_retry_sha="f" * 40)),
            ("wrong_pr_in_deferred", lambda entry, repo, sha: entry.update(
                auto_merge_deferred=f"GitHub CLI timed out after 8s while running: gh pr merge 999 --repo {repo} --squash --match-head-commit {sha}"
            )),
            ("wrong_repo_in_deferred", lambda entry, repo, sha: entry.update(
                auto_merge_deferred=f"GitHub CLI timed out after 8s while running: gh pr merge 756 --repo other/repo --squash --match-head-commit {sha}"
            )),
            ("wrong_generation", lambda entry, repo, sha: entry["full_check"].update(candidate_generation="wrong-gen")),
            ("missing_full_check", lambda entry, repo, sha: entry.pop("full_check", None)),
        )
        for name, mutate in negatives:
            with self.subTest(negative=name):
                fixture = FullCheckAfterApprovalTests()
                fixture.setUp()
                try:
                    repo, candidate_sha, _, _, _, _, entry = (
                        fixture._prepare_ux5_match_legacy_state(quick_links=[])
                    )
                    mutate(entry, repo, candidate_sha)
                    bus_path = fixture.root / "bus.json"
                    bus_state = json.loads(bus_path.read_text())
                    bus_state["tasks"]["UX5-MATCH"] = entry
                    bus_path.write_text(json.dumps(bus_state))
                    result = fixture.sync()
                    self.assertEqual(result["status"], "integrating")
                    self.assertFalse(result.get("merge_sha"))
                finally:
                    fixture.doCleanups()

    def _setup_split_ready_to_merge(self, *, on_merge="merge_timeout"):
        created = self.hub.now.isoformat()
        self.hub.now += timedelta(minutes=1)
        quick = self.hub.add_run(
            "pull_request",
            {**dict.fromkeys(QUICK, "success"), **dict.fromkeys(FULL, "skipped")},
        )
        self.handoff()
        self.approve()
        self.sync()
        full = self.hub.runs[-1]
        self.hub.finish(full, **{"quick-checks": "skipped"})
        self._split_metadata()
        self.hub.on_merge = on_merge
        self.hub.pr["mergeCommit"] = {"oid": self.hub.merge_sha}
        pr = self._merged_pr(5, created)
        self.hub.pr.update(state="OPEN", mergeCommit=None)
        return quick, full, pr

    def _finish_split_merge_metadata(self, quick, full, pr):
        self.hub.hidden_run = full["id"]
        quick["pull_requests"] = []
        pr["merged_at"] = (self.hub.now + timedelta(seconds=1)).isoformat()
        self.hub.history = [[pr]]
        for run in self.hub.runs:
            run["updated_at"] = self.hub.now.isoformat()

    def test_timed_out_merge_still_open_retries_after_backoff_and_merges_once(self):
        quick, full, pr = self._setup_split_ready_to_merge(on_merge="open_timeout")
        first = self.sync()
        self.assertEqual(first["status"], "integrating")
        self.assertEqual(self.hub.pr["state"], "OPEN")
        self.assertEqual(self.hub.merges, 1)
        self.assertEqual(self.bus()["auto_merge"]["outcome"], "unknown")
        self.assertTrue(self.bus()["auto_merge"].get("retry_at"))

        # Respect backoff window before retrying.
        self.sync(31)
        self.sync(200)
        self.assertEqual(self.hub.merges, 1)

        # Once backoff expires and GitHub succeeds, merge completes once and settles.
        self.hub.on_merge = "merge"
        self.sync(100)
        self.assertEqual(self.hub.merges, 2)
        self.assertEqual(self.hub.pr["state"], "MERGED")
        self.assertEqual(self.bus()["auto_merge"]["outcome"], "merged")
        self._finish_split_merge_metadata(quick, full, pr)
        accepted = self.sync()
        self.assertEqual(self.shown(accepted), ("acceptance", "success", "success", "success"))
        self.assertEqual(accepted["merge_sha"], pr["merge_commit_sha"])
        # Calling request_candidate_auto_merge again for same SHA never merges twice.
        bus_state = json.loads((self.root / "bus.json").read_text())
        self.assertFalse(
            github_bus.request_candidate_auto_merge(
                self.config, bus_state, {"tasks": [dict(accepted, status="integrating")]}, self.hub.REPO
            )
        )
        self.assertEqual(self.hub.merges, 2)

        # Crash while PR stayed OPEN respects requested_at + wait backoff; crash while MERGED reconciles.
        for landed in (False, True):
            with self.subTest(crash_landed=landed):
                f = FullCheckAfterApprovalTests()
                f.setUp()
                try:
                    q, fl, p = f._setup_split_ready_to_merge(on_merge="merge_crash")
                    if not landed:
                        def crash_open(args, **kw):
                            if args[:2] == ["pr", "merge"]:
                                f.hub.on_disk_at_merge = f.hub.read_state()
                                raise KeyboardInterrupt("crash before merge landed")
                            return f.hub.gh(args, **kw)
                        github_bus.run_gh.side_effect = crash_open
                    with self.assertRaises(KeyboardInterrupt):
                        f.sync()
                    # Reload persisted state (simulating process restart).
                    self.assertEqual(f.bus()["auto_merge"]["outcome"], "unknown")
                    github_bus.run_gh.side_effect = f.hub.gh
                    f.hub.on_merge = "merge"
                    if landed:
                        f._finish_split_merge_metadata(q, fl, p)
                        res = f.sync()
                        self.assertEqual(res["status"], "acceptance")
                        self.assertEqual(res["merge_sha"], p["merge_commit_sha"])
                        self.assertEqual(f.hub.merges, 1)
                    else:
                        f.sync(31)
                        self.assertEqual(f.hub.pr["state"], "OPEN")
                        f.sync(310)
                        self.assertEqual(f.hub.pr["state"], "MERGED")
                        self.assertEqual(f.bus()["auto_merge"]["outcome"], "merged")
                finally:
                    f.doCleanups()

    def test_explicit_merge_refusal_clears_unknown_marker_and_never_trusts_external_merge(self):
        # Sub-case A: explicit refusal -> external merge without full check warns and refuses.
        f = FullCheckAfterApprovalTests()
        f.setUp()
        try:
            f.hub.quick_run()
            f.handoff()
            f.sync()
            f.approve()
            f.hub.on_merge = "refuse"
            f.hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
            # Refuse during merge.
            f.sync()
            attempt = f.bus()["auto_merge"]
            self.assertEqual(attempt["outcome"], "refused")
            self.assertNotIn("full_check_run_url", attempt)
            self.assertNotIn("pr_number", attempt)
            # Remove the full check and simulate someone else merging externally.
            del f.hub.runs[1:]
            f.hub.pr.update(state="MERGED", mergeCommit={"oid": f.hub.merge_sha})
            for _ in range(2):
                res = f.sync()
                self.assertEqual(f.shown(res), ("integrating", "queued", "success", "not_started"))
                self.assertFalse(res.get("merge_sha"))
            self.assertIn("a person must decide", res["next"])
            self.assertEqual(len(f.events("candidate_merged_without_full_check")), 1)
        finally:
            f.doCleanups()

        # Sub-case B: explicit refusal -> external merge with unlinked PR runs still rejected.
        f = FullCheckAfterApprovalTests()
        f.setUp()
        try:
            quick, full, pr = f._setup_split_ready_to_merge(on_merge="refuse")
            f.sync()
            self.assertEqual(f.bus()["auto_merge"]["outcome"], "refused")
            f.hub.pr.update(state="MERGED", mergeCommit={"oid": f.hub.merge_sha})
            f._finish_split_merge_metadata(quick, full, pr)
            for _ in range(2):
                res = f.sync()
                self.assertEqual(res["status"], "integrating")
                self.assertFalse(res.get("merge_sha"))
        finally:
            f.doCleanups()

        # Sub-case C: explicit refusal -> stays OPEN, respects backoff, succeeds after clearing.
        f = FullCheckAfterApprovalTests()
        f.setUp()
        try:
            quick, full, pr = f._setup_split_ready_to_merge(on_merge="refuse")
            f.sync()
            self.assertEqual(f.hub.merges, 1)
            f.sync(31)
            f.sync(200)
            self.assertEqual(f.hub.merges, 1)
            f.hub.on_merge = "merge"
            f.sync(100)
            self.assertEqual(f.hub.merges, 2)
            self.assertEqual(f.hub.pr["state"], "MERGED")
            self.assertEqual(f.bus()["auto_merge"]["outcome"], "merged")
            f._finish_split_merge_metadata(quick, full, pr)
            self.assertEqual(f.sync()["status"], "acceptance")
        finally:
            f.doCleanups()

    def test_unknown_merge_rejects_mismatched_identity_and_preserves_warnings(self):
        # External merge without any bus marker preserves candidate_merged_without_full_check.
        f = FullCheckAfterApprovalTests()
        f.setUp()
        try:
            f.hub.quick_run()
            f.handoff()
            f.sync()
            f.approve()
            f.hub.pr.update(state="MERGED", mergeCommit={"oid": f.hub.merge_sha})
            res = f.sync()
            self.assertEqual(f.shown(res), ("integrating", "queued", "success", "not_started"))
            self.assertFalse(res.get("merge_sha"))
            self.assertEqual(len(f.events("candidate_merged_without_full_check")), 1)
        finally:
            f.doCleanups()

        # Unknown merge marker with mismatched identity or provenance/timing violations is never trusted.
        quick, full, pr = self._setup_split_ready_to_merge(on_merge="merge_timeout")
        self.sync()
        self._finish_split_merge_metadata(quick, full, pr)
        base_bus = json.loads((self.root / "bus.json").read_text())
        base_board = json.loads(self.board.read_text())
        base_history = copy.deepcopy(self.hub.history)
        base_full = copy.deepcopy(full)
        base_jobs = copy.deepcopy(self.hub.jobs[full["id"]])

        marker_mismatches = (
            ("wrong_sha", {"candidate_sha": "a" * 40}),
            ("wrong_generation", {"candidate_generation": "other-gen"}),
            ("wrong_branch", {"branch": "other/branch"}),
            ("wrong_pr_number", {"pr_number": 999}),
            ("wrong_pr_url", {"pr_url": f"https://github.com/{self.hub.REPO}/pull/999"}),
            ("wrong_full_url", {"full_check_run_url": full["html_url"] + "0"}),
        )
        for name, patch in marker_mismatches:
            with self.subTest(mismatch=name):
                bs = copy.deepcopy(base_bus)
                bs["tasks"]["CARD"]["auto_merge"].update(patch)
                (self.root / "bus.json").write_text(json.dumps(bs))
                self.board.write_text(json.dumps(base_board))
                res = self.sync()
                self.assertEqual(res["status"], "integrating")
                self.assertFalse(res.get("merge_sha"))

        # Board ci_run_url mismatch.
        with self.subTest(mismatch="wrong_ci_run_url"):
            (self.root / "bus.json").write_text(json.dumps(base_bus))
            bd = copy.deepcopy(base_board)
            bd["tasks"][0]["ci_run_url"] = full["html_url"] + "0"
            self.board.write_text(json.dumps(bd))
            res = self.sync()
            self.assertEqual(res["status"], "integrating")
            self.assertFalse(res.get("merge_sha"))

        # Wrong merge_commit_sha in PR history.
        with self.subTest(mismatch="wrong_merge_commit_sha"):
            (self.root / "bus.json").write_text(json.dumps(base_bus))
            self.board.write_text(json.dumps(base_board))
            self.hub.history = [[dict(pr, merge_commit_sha="f" * 40)]]
            res = self.sync()
            self.assertEqual(res["status"], "integrating")
            self.assertFalse(res.get("merge_sha"))
            self.hub.history = copy.deepcopy(base_history)

        # Provenance / job / attempt / timing violations inside _merged_source.
        with self.subTest(mismatch="foreign_repo"):
            full["repository"] = {"full_name": "other/project"}
            res = self.sync()
            self.assertEqual(res["status"], "integrating")
            self.assertFalse(res.get("merge_sha"))
            full.clear()
            full.update(copy.deepcopy(base_full))

        with self.subTest(mismatch="missing_job"):
            self.hub.jobs[full["id"]] = [job for job in base_jobs if job["name"] != FULL[0]]
            github_bus._FINISHED_RUN_JOBS.clear()
            res = self.sync()
            self.assertEqual(res["status"], "integrating")
            self.assertFalse(res.get("merge_sha"))
            self.hub.jobs[full["id"]] = copy.deepcopy(base_jobs)

        with self.subTest(mismatch="wrong_attempt"):
            full["run_attempt"] = 2
            github_bus._FINISHED_RUN_JOBS.clear()
            res = self.sync()
            self.assertEqual(res["status"], "integrating")
            self.assertFalse(res.get("merge_sha"))
            full.clear()
            full.update(copy.deepcopy(base_full))

        with self.subTest(mismatch="timestamp_after_merge"):
            full["updated_at"] = "2099-01-01T00:00:00Z"
            res = self.sync()
            self.assertEqual(res["status"], "integrating")
            self.assertFalse(res.get("merge_sha"))
            full.clear()
            full.update(copy.deepcopy(base_full))

        # Restoring exact matching state reconciles cleanly.
        github_bus._FINISHED_RUN_JOBS.clear()
        accepted = self.sync()
        self.assertEqual(accepted["status"], "acceptance")
        self.assertEqual(accepted["merge_sha"], pr["merge_commit_sha"])

    def test_unknown_merge_preserves_marker_and_urls_during_rate_limit_and_missing_jobs(self):
        quick, full, pr = self._setup_split_ready_to_merge(on_merge="merge_timeout")
        self.sync()
        self._finish_split_merge_metadata(quick, full, pr)
        self.hub.broken_error = "HTTP 403: API rate limit exceeded"

        for broken in ("runs", "jobs", "history", "pr"):
            with self.subTest(rate_limit=broken):
                github_bus._FINISHED_RUN_JOBS.clear()
                self.hub.broken = broken
                if broken == "pr":
                    self.hub.now += timedelta(seconds=31)
                    github_bus.sync_github_bus(self.config, {})
                    bus_doc = json.loads((self.root / "bus.json").read_text())
                    self.assertIn("API rate limit exceeded", bus_doc["last_error"])
                    res = self.task()
                    # Advance past offline backoff for subsequent subtests.
                    bus_doc["offline_until"] = None
                    bus_doc["last_error"] = None
                    (self.root / "bus.json").write_text(json.dumps(bus_doc))
                else:
                    res = self.sync()
                self.assertEqual(res["status"], "integrating")
                self.assertFalse(res.get("merge_sha"))
                self.assertEqual(res["ci_run_url"], full["html_url"])
                self.assertEqual(res["full_check_run_url"], full["html_url"])
                self.assertEqual(res["quick_check_status"], "success")
                self.assertEqual(self.bus()["auto_merge"]["outcome"], "unknown")

        # Missing required job detail in jobs API preserves marker and URLs.
        self.hub.broken = None
        orig_jobs = self.hub.jobs[full["id"]]
        for missing in ([job for job in orig_jobs if job["name"] != FULL[0]], []):
            with self.subTest(missing_jobs=len(missing)):
                github_bus._FINISHED_RUN_JOBS.clear()
                self.hub.jobs[full["id"]] = missing
                res = self.sync()
                self.assertEqual(res["status"], "integrating")
                self.assertFalse(res.get("merge_sha"))
                self.assertEqual(res["ci_run_url"], full["html_url"])
                self.assertEqual(res["full_check_run_url"], full["html_url"])
                self.assertEqual(self.bus()["auto_merge"]["outcome"], "unknown")
        self.hub.jobs[full["id"]] = orig_jobs

        # Also test partial rollup match (one job of full missing from rollup, not hidden_run).
        self.hub.hidden_run = None
        self.hub.hidden_job = orig_jobs[0]["id"]
        github_bus._FINISHED_RUN_JOBS.clear()
        res = self.sync()
        self.assertEqual(res["status"], "integrating")
        self.assertFalse(res.get("merge_sha"))
        self.assertEqual(self.bus()["auto_merge"]["outcome"], "unknown")
        self.hub.hidden_job = None
        self.hub.hidden_run = full["id"]

        # Simulate full reload from disk (clear finished jobs cache + re-read bus.json) and verify recovery.
        github_bus._FINISHED_RUN_JOBS.clear()
        reloaded_state = json.loads((self.root / "bus.json").read_text())
        self.assertEqual(reloaded_state["tasks"]["CARD"]["auto_merge"]["outcome"], "unknown")
        accepted = self.sync()
        self.assertEqual(self.shown(accepted), ("acceptance", "success", "success", "success"))
        self.assertEqual(accepted["merge_sha"], pr["merge_commit_sha"])
        self.assertEqual(self.bus()["auto_merge"]["outcome"], "merged")

    def test_auto_merge_outcome_query_reload_matrix(self):
        outcomes = ("succeeded", "refused", "timed_out_merged", "disconnected_merged", "timed_out_open")
        queries = ("normal", "rate_limited", "missing_jobs")
        reloads = ("in_process", "reloaded")
        merge_modes = {
            "succeeded": "merge",
            "refused": "refuse",
            "timed_out_merged": "merge_timeout",
            "disconnected_merged": "merge_disconnect",
            "timed_out_open": "open_timeout",
        }
        for outcome, query, reload_mode in itertools.product(outcomes, queries, reloads):
            with self.subTest(outcome=outcome, query=query, reload_mode=reload_mode):
                f = FullCheckAfterApprovalTests()
                f.setUp()
                try:
                    quick, full, pr = f._setup_split_ready_to_merge(on_merge=merge_modes[outcome])
                    f.sync()
                    if outcome in ("succeeded", "timed_out_merged", "disconnected_merged"):
                        f._finish_split_merge_metadata(quick, full, pr)
                    orig_jobs = f.hub.jobs[full["id"]]
                    if query == "rate_limited":
                        f.hub.broken = "runs"
                        f.hub.broken_error = "HTTP 403: API rate limit exceeded"
                    elif query == "missing_jobs":
                        f.hub.jobs[full["id"]] = [job for job in orig_jobs if job["name"] != FULL[0]]
                        github_bus._FINISHED_RUN_JOBS.clear()
                    if reload_mode == "reloaded":
                        github_bus._FINISHED_RUN_JOBS.clear()
                    mid = f.sync()
                    if outcome in ("refused", "timed_out_open"):
                        expected_marker = "refused" if outcome == "refused" else "unknown"
                        self.assertFalse(mid.get("merge_sha"))
                        self.assertEqual(f.bus()["auto_merge"]["outcome"], expected_marker)
                        if query == "missing_jobs":
                            # On an OPEN PR, a completed dispatch missing a required job is an
                            # incomplete/failure result and returns the card to in_progress.
                            self.assertEqual(mid["status"], "in_progress")
                            self.assertEqual(mid["ci_status"], "failure")
                            self.assertEqual(f.hub.merges, 1)
                            continue
                        self.assertEqual(mid["status"], "integrating")
                        # After backoff expires and GitHub succeeds, converges cleanly.
                        f.hub.broken = None
                        f.hub.jobs[full["id"]] = orig_jobs
                        github_bus._FINISHED_RUN_JOBS.clear()
                        f.hub.on_merge = "merge"
                        f.sync(310)
                        f._finish_split_merge_metadata(quick, full, pr)
                        done = f.sync()
                        self.assertEqual(done["status"], "acceptance")
                        self.assertEqual(done["merge_sha"], pr["merge_commit_sha"])
                        self.assertEqual(f.bus()["auto_merge"]["outcome"], "merged")
                        self.assertEqual(f.hub.merges, 2)
                    elif query == "normal":
                        self.assertEqual(mid["status"], "acceptance")
                        self.assertEqual(mid["merge_sha"], pr["merge_commit_sha"])
                        self.assertEqual(f.bus()["auto_merge"]["outcome"], "merged")
                        self.assertEqual(f.hub.merges, 1)
                    else:
                        self.assertEqual(mid["status"], "integrating")
                        self.assertFalse(mid.get("merge_sha"))
                        self.assertEqual(mid["ci_run_url"], full["html_url"])
                        self.assertEqual(mid["full_check_run_url"], full["html_url"])
                        expected_marker = "merged" if outcome == "succeeded" else "unknown"
                        self.assertEqual(f.bus()["auto_merge"]["outcome"], expected_marker)
                        f.hub.broken = None
                        f.hub.jobs[full["id"]] = orig_jobs
                        github_bus._FINISHED_RUN_JOBS.clear()
                        done = f.sync()
                        self.assertEqual(done["status"], "acceptance")
                        self.assertEqual(done["merge_sha"], pr["merge_commit_sha"])
                        self.assertEqual(f.bus()["auto_merge"]["outcome"], "merged")
                        self.assertEqual(f.hub.merges, 1)
                finally:
                    f.doCleanups()

    def test_merge_errors_via_run_gh_process_classify_ambiguous_vs_explicit_refusal(self):
        ambiguous_stderrs = (
            'Post "https://api.github.com/graphql": EOF',
            "read tcp 10.0.0.1:54321->140.82.112.6:443: read: connection timed out",
            "http2: server sent GOAWAY and closed the connection",
            "HTTP 502: 502 Bad Gateway",
            "HTTP 504: 504 Gateway Timeout",
            "GraphQL: Something went wrong while executing your query. This may be the result of a timeout, or it could be a GitHub bug.",
        )
        for stderr in ambiguous_stderrs:
            for landed in (True, False):
                with self.subTest(kind="ambiguous", landed=landed, stderr=stderr):
                    f = FullCheckAfterApprovalTests()
                    f.setUp()
                    try:
                        quick, full, pr = f._setup_split_ready_to_merge(
                            on_merge={"landed": landed, "stderr": stderr, "returncode": 1}
                        )
                        after_error = f.sync()
                        bus_doc = json.loads((f.root / "bus.json").read_text())
                        self.assertIsNone(bus_doc["offline_until"])
                        self.assertIsNone(bus_doc["last_error"])
                        self.assertEqual(after_error["status"], "integrating")
                        self.assertFalse(after_error.get("merge_sha"))
                        self.assertEqual(f.hub.pr["state"], "MERGED" if landed else "OPEN")
                        self.assertEqual(f.hub.merges, 1)
                        attempt = bus_doc["tasks"]["CARD"]["auto_merge"]
                        self.assertEqual(attempt["outcome"], "unknown")
                        self.assertEqual(attempt["candidate_sha"], f.sha)
                        self.assertEqual(attempt["candidate_generation"], after_error["candidate_generation"])
                        self.assertEqual(attempt["branch"], f.BRANCH)
                        self.assertEqual(attempt["pr_number"], 5)
                        self.assertEqual(attempt["pr_url"], f.hub.pr["url"])
                        self.assertEqual(attempt["full_check_run_url"], full["html_url"])
                        self.assertTrue(attempt.get("retry_at"))
                        self.assertTrue(attempt.get("error"))
                        if landed:
                            f._finish_split_merge_metadata(quick, full, pr)
                            done = f.sync()
                            self.assertEqual(f.shown(done), ("acceptance", "success", "success", "success"))
                            self.assertEqual(done["merge_sha"], pr["merge_commit_sha"])
                            self.assertEqual(f.bus()["auto_merge"]["outcome"], "merged")
                            self.assertEqual(f.hub.merges, 1)
                        else:
                            f.sync(31)
                            f.sync(200)
                            self.assertEqual(f.hub.merges, 1)
                            f.hub.on_merge = "merge"
                            f.sync(100)
                            self.assertEqual(f.hub.merges, 2)
                            self.assertEqual(f.hub.pr["state"], "MERGED")
                            self.assertEqual(f.bus()["auto_merge"]["outcome"], "merged")
                            f._finish_split_merge_metadata(quick, full, pr)
                            done = f.sync()
                            self.assertEqual(f.shown(done), ("acceptance", "success", "success", "success"))
                            self.assertEqual(done["merge_sha"], pr["merge_commit_sha"])
                    finally:
                        f.doCleanups()

        refusal_stderrs = (
            "HTTP 405: Pull Request is not mergeable",
            "HTTP 403: API rate limit exceeded",
            "GraphQL: Pull Request is not mergeable (mergePullRequest)",
        )
        for stderr in refusal_stderrs:
            for external_merge in (True, False):
                with self.subTest(kind="refused", external_merge=external_merge, stderr=stderr):
                    f = FullCheckAfterApprovalTests()
                    f.setUp()
                    try:
                        quick, full, pr = f._setup_split_ready_to_merge(
                            on_merge={"landed": False, "stderr": stderr, "returncode": 1}
                        )
                        f.sync()
                        attempt = f.bus()["auto_merge"]
                        self.assertEqual(attempt["outcome"], "refused")
                        for bound_key in (
                            "candidate_generation",
                            "branch",
                            "pr_number",
                            "pr_url",
                            "full_check_run_url",
                        ):
                            self.assertNotIn(bound_key, attempt)
                        if external_merge:
                            f.hub.pr.update(state="MERGED", mergeCommit={"oid": f.hub.merge_sha})
                            f._finish_split_merge_metadata(quick, full, pr)
                            for _ in range(2):
                                res = f.sync()
                                self.assertEqual(res["status"], "integrating")
                                self.assertFalse(res.get("merge_sha"))
                        else:
                            f.sync(31)
                            f.sync(200)
                            self.assertEqual(f.hub.merges, 1)
                            f.hub.on_merge = "merge"
                            f.sync(100)
                            self.assertEqual(f.hub.merges, 2)
                            self.assertEqual(f.bus()["auto_merge"]["outcome"], "merged")
                            f._finish_split_merge_metadata(quick, full, pr)
                            self.assertEqual(f.sync()["status"], "acceptance")
                    finally:
                        f.doCleanups()

    def test_unknown_merge_seen_open_then_externally_merged_same_sha_during_backoff(self):
        # Boundary test: after an unknown merge attempt was observed OPEN, if someone else
        # merges the exact same approved SHA/generation/branch/PR/full-check URL during
        # backoff, reconciliation accepts it with only 1 merge command ever sent because
        # every bound condition matches.
        quick, full, pr = self._setup_split_ready_to_merge(on_merge="open_timeout")
        first = self.sync()
        self.assertEqual(first["status"], "integrating")
        self.assertEqual(self.hub.pr["state"], "OPEN")
        self.assertEqual(self.bus()["auto_merge"]["outcome"], "unknown")
        self.assertEqual(self.hub.merges, 1)

        # Next round still during backoff observes PR OPEN.
        still_open = self.sync(31)
        self.assertEqual(still_open["status"], "integrating")
        self.assertEqual(self.hub.pr["state"], "OPEN")
        self.assertEqual(self.bus()["auto_merge"]["outcome"], "unknown")
        self.assertEqual(self.hub.merges, 1)

        # Before retry_at expires, another actor merges the exact same approved SHA.
        self.hub.pr.update(state="MERGED", mergeCommit={"oid": self.hub.merge_sha})
        self._finish_split_merge_metadata(quick, full, pr)
        accepted = self.sync(31)
        self.assertEqual(self.shown(accepted), ("acceptance", "success", "success", "success"))
        self.assertEqual(accepted["merge_sha"], pr["merge_commit_sha"])
        self.assertEqual(self.bus()["auto_merge"]["outcome"], "merged")
        self.assertEqual(self.hub.merges, 1)

        # Contrast with Acceptance 5: external merge during backoff with any mismatched
        # binding field, or after an explicit refusal, is still rejected.
        mismatches = (
            ("wrong_sha", {"candidate_sha": "a" * 40}),
            ("wrong_generation", {"candidate_generation": "other-gen"}),
            ("wrong_branch", {"branch": "other/branch"}),
            ("wrong_full_url", {"full_check_run_url": full["html_url"] + "0"}),
        )
        for name, patch in mismatches:
            with self.subTest(contrast=name):
                f = FullCheckAfterApprovalTests()
                f.setUp()
                try:
                    q, fl, p = f._setup_split_ready_to_merge(on_merge="open_timeout")
                    f.sync()
                    f.sync(31)
                    self.assertEqual(f.hub.pr["state"], "OPEN")
                    bus_path = f.root / "bus.json"
                    bus_doc = json.loads(bus_path.read_text())
                    bus_doc["tasks"]["CARD"]["auto_merge"].update(patch)
                    bus_path.write_text(json.dumps(bus_doc))
                    f.hub.pr.update(state="MERGED", mergeCommit={"oid": f.hub.merge_sha})
                    f._finish_split_merge_metadata(q, fl, p)
                    res = f.sync(31)
                    self.assertEqual(res["status"], "integrating")
                    self.assertFalse(res.get("merge_sha"))
                    self.assertEqual(f.hub.merges, 1)
                finally:
                    f.doCleanups()

        with self.subTest(contrast="after_refused"):
            f = FullCheckAfterApprovalTests()
            f.setUp()
            try:
                q, fl, p = f._setup_split_ready_to_merge(on_merge="refuse")
                f.sync()
                f.sync(31)
                self.assertEqual(f.hub.pr["state"], "OPEN")
                self.assertEqual(f.bus()["auto_merge"]["outcome"], "refused")
                f.hub.pr.update(state="MERGED", mergeCommit={"oid": f.hub.merge_sha})
                f._finish_split_merge_metadata(q, fl, p)
                res = f.sync(31)
                self.assertEqual(res["status"], "integrating")
                self.assertFalse(res.get("merge_sha"))
                self.assertEqual(f.hub.merges, 1)
            finally:
                f.doCleanups()



class CardPR(FakeGitHub):
    """One card's PR; the cards share the repository's runs, jobs and call log."""

    def __init__(self, number, head, branch, shared):
        super().__init__(head, branch)
        self.number, self.reviews, self.comments = number, [], []
        self.pr["url"] = f"https://github.com/{self.REPO}/pull/{number}"
        if shared:
            self.runs, self.jobs, self.calls = shared.runs, shared.jobs, shared.calls
        self.read_state = lambda: None

    def add_run(self, event, *args, **fields):
        if event == "pull_request":
            fields["pull_requests"] = [{"number": self.number}]
        return super().add_run(event, *args, **fields)


class OneCardNeverStopsTheRoundTests(DispatchEnvironmentIsolation, unittest.TestCase):
    """Three cards, real board transactions, Git commits and whole bus rounds; GitHub and the clock are doubles.

    FIRST has passed everything, MIDDLE is the card with a problem, LAST waits
    for its full check. Before the fix MIDDLE ended the round for the other two.
    """

    CARDS = ("FIRST", "MIDDLE", "LAST")
    git, commit = FullCheckAfterApprovalTests.git, FullCheckAfterApprovalTests.commit

    def setUp(self):
        super().setUp()
        self.gateway = github_bus.run_task_board_command
        self.enterContext(mock.patch.object(github_bus, "run_gh", side_effect=self.gh))
        self.enterContext(mock.patch.object(github_bus, "_iso_now_dt", side_effect=lambda: self.now))
        self.enterContext(mock.patch.object(
            github_bus, "utc_now", side_effect=lambda: self.now.strftime("%Y-%m-%dT%H:%M:%SZ")))
        self.enterContext(mock.patch.object(
            github_bus, "integrates_cleanly_with_dev", return_value=(True, "suite passed")))
        self.enterContext(mock.patch.object(github_bus, "run_task_board_command", side_effect=self.board_gateway))
        self.enterContext(mock.patch(
            "control_plane.infra.review_source.load_config", side_effect=lambda *_: self.config))
        self.enterContext(mock.patch.object(github_bus, "queue_resume_for_task", side_effect=self.queued))
        self.build()

    def build(self):
        """A fresh repository, board and GitHub with three cards handed to nobody yet."""
        github_bus._FINISHED_RUN_JOBS.clear()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = datetime(2026, 12, 27, 1, 0, tzinfo=timezone.utc)
        self.refuse, self.offline, self.posted, self.resumed = {}, None, [], []
        self.config = {
            "paths": {key: str(self.root / name) for key, name in (
                ("status_file", "ai-status.json"), ("activity_log", "ai-activity-log.jsonl"),
                ("github_bus_state", "bus.json"), ("approval_queue", "approvals.json"), ("state_file", "state.json"))},
            "agents": {name.lower(): {"id": name.lower(), "display_name": name, "provider": name.lower()}
                       for name in ("Codex", "Codex2")},
            "github_bus": {"enabled": True, "repo": FakeGitHub.REPO, "default_branch": "dev",
                           "auto_merge": {"enabled": True}},
        }
        self.git("init", "-q", "-b", "dev")
        self.git("commit", "--allow-empty", "-qm", "Base")
        self.hubs = {}
        for number, card in enumerate(self.CARDS, 5):
            self.git("switch", "-qc", f"claude/{card.lower()}")
            self.hubs[card] = CardPR(number, self.commit(), f"claude/{card.lower()}", self.hubs.get("FIRST"))
            self.hubs[card].quick_run()
        self.board = self.root / "ai-status.json"
        self.board.write_text(json.dumps({"sprint": "test", "objective": "Isolation", "tasks": [{
            "id": card, "owner": "Codex", "reviewer": "Codex2", "status": "in_progress", "title": card,
            "phase": "test", "task_class": "implementation", "candidate_lifecycle_version": 1,
            "mutates_canonical": True, "depends_on": [], "artifacts": [], "acceptance": [],
            "required_acceptance": ["operational_acceptance_sha"],
            "eligible_agents": {"owner": ["Codex"], "reviewer": ["Codex2"]}} for card in self.CARDS]}))

    def gh(self, args, **kwargs):
        if self.offline and self.offline(args):
            raise github_bus.GitHubBusOffline("dial tcp: no such host")
        path = args[1]
        if args[:2] == ["issue", "comment"]:
            self.posted.append((int(args[2]), args[-1]))
            return subprocess.CompletedProcess(["gh", *args], 0, "", "")
        for hub in self.hubs.values():
            rows = {f"/pulls/{hub.number}/reviews?": hub.reviews, f"/issues/{hub.number}/comments?": hub.comments}
            for part, value in rows.items():
                if part in path:
                    return subprocess.CompletedProcess(["gh", *args], 0, json.dumps(value), "")
            if ((args[0] == "pr" and args[2] == str(hub.number))
                    or args[-1] == f"ref={hub.pr['headRefName']}" or path.endswith("filter=latest&per_page=100")
                    or f"head_sha={hub.pr['headRefOid']}" in path):
                hub.now = self.now
                return hub.gh(args, **kwargs)
        raise AssertionError(f"Unexpected GitHub call: {args}")

    def board_gateway(self, config, command, args, **kwargs):
        """The real transaction, except a command or message the test makes the board refuse for one card."""
        refused = self.refuse.get(args[0], ())
        if refused(args[1]) if callable(refused) else command in refused:
            return mock.Mock(ok=False, error=f"refused {command}")
        return self.gateway(config, command, args, **kwargs)

    def queued(self, _config, task):
        self.resumed.append(task["id"])
        return True

    def card(self, name):
        return next(row for row in json.loads(self.board.read_text())["tasks"] if row["id"] == name)

    def events(self, *types):
        # The board and the bus share one activity log, as they do in production.
        rows = [json.loads(line) for line in (self.root / "ai-activity-log.jsonl").read_text().splitlines()]
        return [row for row in rows if row["type"] in types]

    def edit(self, name, **fields):
        state = json.loads(self.board.read_text())
        next(row for row in state["tasks"] if row["id"] == name).update(fields)
        self.board.write_text(json.dumps(state))

    def bus_state(self):
        return json.loads((self.root / "bus.json").read_text())

    def call(self, name, command, *args, actor, **env):
        result = self.gateway(self.config, command, [name, *args], environ={"AI_NAME": actor, **env})
        self.assertTrue(result.ok, result.error)

    def handoff(self, name, branch=None, message="Quick check passed"):
        pr = self.hubs[name].pr
        self.call(name, "handoff", "Codex2", message, actor="Codex", CANDIDATE_SHA=pr["headRefOid"],
                  CANDIDATE_BRANCH=branch or pr["headRefName"], PR_URL=pr["url"])

    def approve(self, name):
        self.call(name, "approve", "Reviewed this SHA", actor="Codex2",
                  REVIEWED_SHA=self.hubs[name].pr["headRefOid"])

    def hand_off_all(self, middle_branch=None, middle_status="integrating"):
        self.hubs["FIRST"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
        for name in self.CARDS:
            self.handoff(name, middle_branch if name == "MIDDLE" else None)
            if name != "MIDDLE" or middle_status == "integrating":
                self.approve(name)

    def round(self, seconds=31):
        self.now += timedelta(seconds=seconds)
        github_bus.sync_github_bus(self.config, {})
        return self.bus_state()["last_error"]

    def dispatched(self):
        return [args[-1].removeprefix("ref=claude/").upper()
                for args in self.hubs["FIRST"].calls if args[:2] == ["api", "--method"]]

    def merged(self):
        return [name for name, hub in self.hubs.items() if hub.pr["state"] == "MERGED"]

    def assert_other_cards_were_served(self, extra=()):
        """FIRST was reconciled and merged, LAST got exactly one full check, and nothing backed off."""
        state = self.bus_state()
        self.assertEqual((state["last_error"], state["offline_until"]), (None, None))
        self.assertEqual(self.merged(), ["FIRST"])
        self.assertEqual(self.dispatched(), [*extra, "LAST"])
        for name in ("FIRST", "LAST"):
            self.assertEqual(self.card(name)["ci_sha"], self.hubs[name].pr["headRefOid"])

    def said_about_middle(self):
        rows = self.events("candidate_reconciled", "note", "github_board_update_refused", "github_candidate_head_mismatch",
                           "candidate_auto_merge_deferred", "github_review_pr_failed")
        return [row for row in rows if row["task_id"] == "MIDDLE" and "is on branch" in row["message"]]

    def test_a_branch_mismatch_holds_only_its_own_card_and_is_said_once(self):
        kept = ("status", "candidate_sha", "candidate_generation", "candidate_branch", "candidate_review_handoff",
                "reviewed_sha", "pr_url")
        for status in ("review", "integrating"):
            with self.subTest(status):
                self.build()
                self.hand_off_all("codex2/middle", status)
                before = self.card("MIDDLE")
                self.assertEqual(before["status"], status)
                self.assertIsNone(self.round())
                self.assert_other_cards_were_served()
                noted = self.card("MIDDLE")
                self.assertEqual([noted.get(key) for key in kept], [before.get(key) for key in kept])
                for key in ("ci_status", "ci_sha", "full_check_status", "merge_sha"):
                    self.assertNotIn(key, noted)
                for text in ("PR #6", "claude/middle", "codex2/middle", before["next"]):
                    self.assertEqual(noted["next"].count(text), 1, text)
                for _ in range(4):
                    self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE"), noted)
                self.assertEqual(self.dispatched(), ["LAST"])
                said = self.said_about_middle()
                self.assertEqual([row["message"] for row in said], [noted["next"]])

    def test_a_mismatched_card_that_was_already_green_or_merged_records_nothing_more(self):
        self.hand_off_all(middle_status="review")
        hub = self.hubs["MIDDLE"]
        hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
        self.round()
        self.assertEqual(self.card("MIDDLE")["ci_status"], "success")
        self.approve("MIDDLE")
        hub.pr["headRefName"] = "other/middle"
        for state in ("OPEN", "MERGED"):
            hub.pr.update(state=state, mergeCommit={"oid": "d" * 40} if state == "MERGED" else None)
            for _ in range(2):
                self.assertIsNone(self.round())
            self.assertEqual(self.card("MIDDLE")["status"], "integrating")
            self.assertNotIn("merge_sha", self.card("MIDDLE"))
        self.assertEqual(hub.count("pr", "merge", "6"), 0)
        self.assertEqual(len(self.said_about_middle()), 1)

    def test_approval_after_the_reason_keeps_the_card_waiting_and_adds_no_second_row(self):
        self.hand_off_all("codex2/middle", "review")
        self.round()
        self.approve("MIDDLE")
        for _ in range(3):
            self.assertIsNone(self.round())
        self.assert_other_cards_were_served()
        self.assertEqual(self.card("MIDDLE")["reviewed_sha"], self.hubs["MIDDLE"].pr["headRefOid"])
        self.assertEqual(len(self.said_about_middle()), 1)

    def test_a_long_handoff_keeps_its_place_and_the_reason_still_fits(self):
        self.handoff("MIDDLE", "codex2/middle", message="x" * 4000)
        self.assertIsNone(self.round())
        text = self.card("MIDDLE")["next"]
        self.assertEqual(len(text), 4000)
        self.assertTrue(text.startswith("PR #6 is on branch claude/middle"))
        self.assertIn("Full text: activity log of MIDDLE", text)
        self.assertIn("x" * 4000, self.events("candidate_handoff")[0]["message"])

    def test_a_new_handoff_just_before_the_reason_is_written_is_not_overwritten(self):
        self.handoff("MIDDLE", "codex2/middle")
        stale = self.card("MIDDLE")
        self.handoff("MIDDLE", message="Corrected branch")
        github_bus.note_candidate_branch_mismatch(self.config, {}, stale, 6, self.hubs["MIDDLE"].pr)
        self.assertEqual(self.card("MIDDLE")["next"], "Corrected branch")

    def test_a_branch_name_missing_on_either_side_holds_only_its_own_card(self):
        for side in ("card", "PR"):
            with self.subTest(side):
                self.build()
                self.hand_off_all()
                if side == "card":
                    self.edit("MIDDLE", candidate_branch="")
                else:
                    self.hubs["MIDDLE"].pr["headRefName"] = ""
                before = self.card("MIDDLE")
                for _ in range(2):
                    self.assertIsNone(self.round())
                self.assert_other_cards_were_served()
                self.assertEqual(self.card("MIDDLE"), before)
                self.assertEqual([row["task_id"] for row in self.events("github_candidate_branch_unknown")], ["MIDDLE"])
                self.edit("MIDDLE", candidate_branch="claude/middle")
                self.hubs["MIDDLE"].pr["headRefName"] = "claude/middle"
                self.assertIsNone(self.round())
                self.assertEqual(self.dispatched(), ["LAST", "MIDDLE"])

    def test_a_corrected_handoff_resumes_with_a_single_full_check(self):
        self.hand_off_all("codex2/middle")
        self.round()
        self.handoff("MIDDLE")
        self.round()
        self.assertEqual((self.card("MIDDLE")["status"], self.card("MIDDLE")["ci_status"]), ("review", "queued"))
        self.assertNotIn("candidate_branch_mismatch", self.bus_state()["tasks"]["MIDDLE"])
        self.approve("MIDDLE")
        for _ in range(4):
            self.assertIsNone(self.round())
        self.assertEqual(self.dispatched(), ["LAST", "MIDDLE"])
        self.hubs["MIDDLE"].finish(self.hubs["MIDDLE"].runs[-1])
        self.round()
        self.assertEqual(self.merged(), ["FIRST", "MIDDLE"])

    def test_a_pr_that_returns_to_the_frozen_branch_drops_the_reason(self):
        self.hand_off_all()
        self.round()
        self.hubs["MIDDLE"].pr["headRefName"] = "other/middle"
        self.round()
        self.assertIn("other/middle", self.card("MIDDLE")["next"])
        self.hubs["MIDDLE"].pr["headRefName"] = "claude/middle"
        for _ in range(2):
            self.assertIsNone(self.round())
        self.assertNotIn("other/middle", self.card("MIDDLE")["next"])
        self.assertEqual(sorted(self.dispatched()), ["LAST", "MIDDLE"])

    def test_another_sha_on_another_branch_stays_a_head_mismatch(self):
        self.hand_off_all("codex2/middle")
        before = self.card("MIDDLE")
        self.hubs["MIDDLE"].pr["headRefOid"] = self.commit()
        for _ in range(3):
            self.assertIsNone(self.round())
        self.assert_other_cards_were_served()
        self.assertEqual(self.card("MIDDLE"), before)
        self.assertEqual(len(self.events("github_candidate_head_mismatch")), 1)
        self.assertEqual(self.said_about_middle(), [])

    def assert_refused_once(self, operation):
        rows = [row for row in self.events("github_board_update_refused") if row["operation"] == operation]
        self.assertEqual([row["task_id"] for row in rows], ["MIDDLE"])

    def test_a_refused_ci_record_waits_on_its_own_card_and_is_retried(self):
        self.hand_off_all()
        # The board's own rule, not a double: it refuses a malformed history.
        self.edit("MIDDLE", acceptance_review_history="broken")
        before = self.card("MIDDLE")
        for _ in range(3):
            self.assertIsNone(self.round())
        self.assert_other_cards_were_served()
        self.assertEqual(self.card("MIDDLE"), before)
        self.assert_refused_once("reconcile-candidate")
        self.assertIn("Malformed acceptance_review_history", self.events("github_board_update_refused")[0]["message"])
        self.edit("MIDDLE", acceptance_review_history=[])
        self.round()
        self.assertEqual(self.card("MIDDLE")["ci_status"], "queued")
        self.assertEqual(self.dispatched(), ["LAST", "MIDDLE"])
        self.assertNotIn("board_refusals", self.bus_state()["tasks"]["MIDDLE"])

    def test_a_refused_note_is_retried_and_does_not_count_as_said(self):
        self.hand_off_all("codex2/middle")
        self.refuse = {"MIDDLE": ("reconcile-candidate",)}
        for _ in range(3):
            self.assertIsNone(self.round())
        self.assert_other_cards_were_served()
        self.assert_refused_once("note-branch-mismatch")
        self.refuse = {}
        self.round()
        self.assertIn("codex2/middle", self.card("MIDDLE")["next"])

    def test_a_refused_invalidation_holds_every_entry_point(self):
        """Bound PR in outbound sync and reconcile, and a PR found by branch."""
        for bound in (True, False):
            with self.subTest(bound=bound):
                self.build()
                self.hand_off_all()
                old = self.card("MIDDLE")
                self.hubs["MIDDLE"].pr["headRefOid"] = self.commit()
                self.edit("MIDDLE", acceptance_review_history="broken", **({} if bound else {"pr_url": ""}))
                found = {**self.hubs["MIDDLE"].pr, "number": 6}
                with (mock.patch.object(github_bus, "find_existing_pr", return_value=found),
                      mock.patch.object(github_bus, "branch_has_diff", return_value=True),
                      mock.patch.object(github_bus, "build_template_body", return_value="body")):
                    for _ in range(3):
                        self.assertIsNone(self.round())
                    self.assert_other_cards_were_served()
                    self.assertEqual(self.card("MIDDLE")["reviewed_sha"], old["reviewed_sha"])
                    self.assert_refused_once("invalidate-candidate")
                    self.assertEqual(self.events("github_review_pr_failed"), [])
                    self.edit("MIDDLE", acceptance_review_history=[])
                    self.round()
                self.assertEqual(self.card("MIDDLE")["status"], "in_progress")
                self.assertNotIn("reviewed_sha", self.card("MIDDLE"))

    def test_a_refused_invalidation_late_in_the_round_neither_checks_nor_merges(self):
        for phase in ("full check", "merge"):
            with self.subTest(phase):
                self.build()
                self.hand_off_all()
                self.edit("MIDDLE", ci_sha=self.hubs["MIDDLE"].pr["headRefOid"], full_check_status="success",
                          ci_status="success")
                if phase == "full check":
                    self.edit("MIDDLE", ci_status="queued", full_check_status="not_started")
                self.hubs["MIDDLE"].pr["headRefOid"] = self.commit()
                self.refuse = {"MIDDLE": ("reconcile-candidate",)}
                # Only this phase sees the new head.
                run = github_bus.request_full_checks if phase == "full check" else github_bus.request_candidate_auto_merge
                state = {"tasks": {}}
                for _ in range(2):
                    run(self.config, state, json.loads(self.board.read_text()), FakeGitHub.REPO)
                self.assertEqual((self.dispatched(), self.merged()), ([], []))
                self.assert_refused_once("invalidate-candidate")

    def test_a_refused_retry_exhaustion_is_reported_once_and_later_recorded(self):
        self.config["github_bus"]["full_check"] = {"max_attempts": 1}
        self.hand_off_all()
        self.hubs["MIDDLE"].on_dispatch = "refuse"
        self.round()
        self.refuse = {"MIDDLE": lambda message: "This is not a test failure" in message}
        for _ in range(3):
            self.assertIsNone(self.round())
        self.assert_other_cards_were_served(extra=["MIDDLE"])
        self.assert_refused_once("full-check-exhausted")
        self.assertEqual(len(self.events("candidate_full_check_exhausted")), 1)
        self.refuse = {}
        self.round()
        self.assertEqual((self.card("MIDDLE")["status"], self.card("MIDDLE")["ci_status"]), ("in_progress", "failure"))

    def review(self, name, review_id, state, **fields):
        self.hubs[name].reviews.append({"id": review_id, "state": state, "body": "text", "user": {"login": "human"},
                                        "commit_id": self.hubs[name].pr["headRefOid"], **fields})

    def test_each_refused_pr_review_leaves_the_other_cards_alone(self):
        commands = {"APPROVED": "approve", "CHANGES_REQUESTED": "reopen", "COMMENTED": "note"}
        for state, command in commands.items():
            with self.subTest(state):
                self.build()
                self.hand_off_all(middle_status="review")
                self.review("MIDDLE", 70, state)
                self.review("LAST", 71, "COMMENTED")
                self.refuse = {"MIDDLE": (command,)}
                for _ in range(3):
                    self.assertIsNone(self.round())
                self.assert_other_cards_were_served()
                self.assert_refused_once("review:70")
                self.assertEqual(self.card("MIDDLE")["status"], "review")
                self.assertEqual(self.bus_state()["processed_review_ids"], ["review:71"])
                self.assertEqual([row["task_id"] for row in self.events("note")], ["LAST"])
                # The board accepts it later: the review of this same candidate still counts.
                self.refuse = {}
                self.round()
                self.assertIn("review:70", self.bus_state()["processed_review_ids"])
                self.assertEqual(self.card("MIDDLE")["status"],
                                 {"APPROVED": "integrating", "CHANGES_REQUESTED": "in_progress"}.get(state, "review"))

    def test_a_refused_review_is_not_carried_over_to_the_next_candidate(self):
        self.hand_off_all(middle_status="review")
        self.review("MIDDLE", 70, "CHANGES_REQUESTED")
        self.refuse = {"MIDDLE": ("reopen",)}
        self.round()
        self.refuse = {}
        self.handoff("MIDDLE")
        # Kept as consumed even when a later card ends this round.
        self.offline = lambda args: "/pulls/7/reviews" in args[1]
        self.round()
        self.offline = None
        self.round(301)
        self.assertEqual(self.card("MIDDLE")["status"], "review")
        self.assertEqual(self.bus_state()["processed_review_ids"], ["review:70"])

    def test_a_review_on_another_branch_never_changes_the_card(self):
        for status in ("review", "integrating"):
            for state in ("APPROVED", "CHANGES_REQUESTED", "COMMENTED"):
                with self.subTest(status=status, state=state):
                    self.build()
                    self.hand_off_all("codex2/middle", status)
                    self.review("MIDDLE", 70, state)
                    self.assertIsNone(self.round())
                    noted = self.card("MIDDLE")
                    self.assertEqual(noted["status"], status)
                    for _ in range(2):
                        self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE"), noted)
                    self.assert_other_cards_were_served()

    def test_a_review_on_another_branch_waits_even_when_the_reason_was_refused(self):
        for status in ("review", "integrating"):
            for state in ("APPROVED", "CHANGES_REQUESTED", "COMMENTED"):
                with self.subTest(status=status, state=state):
                    self.build()
                    self.hand_off_all("codex2/middle", status)
                    self.review("MIDDLE", 70, state)
                    before = self.card("MIDDLE")
                    self.refuse = {"MIDDLE": ("reconcile-candidate",)}
                    self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE"), before)
                    self.assert_other_cards_were_served()

    def test_a_branch_restored_within_the_round_does_not_pass_an_unread_review(self):
        for step in ("reconcile_candidate_lifecycle", "request_full_checks"):
            for other in ("other/middle", ""):
                for green in (True, False):
                    with self.subTest(step=step, other=other, green=green):
                        self.build()
                        self.hand_off_all()
                        pr, real = self.hubs["MIDDLE"].pr, getattr(github_bus, step)
                        if green:
                            self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
                        self.edit("MIDDLE", ci_sha=pr["headRefOid"], ci_status="success" if green else "queued",
                                  full_check_status="success" if green else "not_started")
                        self.review("MIDDLE", 70, "CHANGES_REQUESTED")
                        pr["headRefName"] = other

                        def restored(config, bus_state, *args):
                            # The first reconcile of the round still sees the other branch.
                            if "candidate_branch_mismatch" in bus_state["tasks"]["MIDDLE"]:
                                pr["headRefName"] = "claude/middle"
                            return real(config, bus_state, *args)

                        with mock.patch.object(github_bus, step, side_effect=restored):
                            self.assertIsNone(self.round())
                        self.assertEqual(pr["headRefName"], "claude/middle")
                        self.assert_other_cards_were_served()
                        self.assertIsNone(self.round())
                        self.assertEqual(self.card("MIDDLE")["status"], "in_progress")
                        self.assert_other_cards_were_served()

    def test_a_refused_reopen_holds_the_full_check_and_the_merge_until_it_is_settled(self):
        for green in (True, False):
            with self.subTest(green=green):
                self.build()
                self.hand_off_all()
                if green:
                    self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
                self.review("MIDDLE", 70, "CHANGES_REQUESTED")
                self.refuse = {"MIDDLE": ("reopen",)}
                for _ in range(3):
                    self.assertIsNone(self.round())
                self.assert_other_cards_were_served()
                self.refuse = {}
                self.round()
                self.assertEqual(self.card("MIDDLE")["status"], "in_progress")
                self.assertEqual(self.merged(), ["FIRST"])

    def test_a_dismissed_review_releases_the_card_it_held(self):
        self.hand_off_all()
        self.review("MIDDLE", 70, "CHANGES_REQUESTED")
        self.refuse = {"MIDDLE": ("reopen",)}
        self.round()
        self.hubs["MIDDLE"].reviews[0]["state"] = "DISMISSED"
        self.round()
        self.assertEqual(self.dispatched(), ["LAST", "MIDDLE"])

    def comment(self, name, comment_id, body):
        state = self.bus_state()
        state["tasks"][name]["ops_issue"] = {"number": self.hubs[name].number, "state": "closed"}
        (self.root / "bus.json").write_text(json.dumps(state))
        self.hubs[name].comments.append({"id": comment_id, "body": body, "user": {"login": "human"}})

    def test_each_refused_issue_command_is_answered_and_consumed(self):
        cases = (("/approve", "review", "approve"), ("/approve", "integrating", "reopen"), ("/deny", "review", "reopen"),
                 ("/deny", "integrating", "note"), ("/retry", "integrating", "reopen"))
        for body, status, command in cases:
            with self.subTest(body=body, status=status):
                self.build()
                self.hand_off_all(middle_status=status)
                self.round()
                self.comment("MIDDLE", 80, body)
                self.comment("LAST", 81, "/status")
                self.refuse = {"MIDDLE": (command,)}
                for _ in range(3):
                    self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], status)
                self.assertEqual([number for number, _ in self.posted], [6, 7])
                self.assertIn("was refused by the task board", self.posted[0][1])
                # The board's own words may name local paths; they stay on this host.
                self.assertNotIn(f"refused {command}", self.posted[0][1])
                self.assertEqual(sorted(self.bus_state()["processed_comment_ids"]), ["issue:80", "issue:81"])
                self.assert_refused_once(body)
                self.assertEqual(self.resumed, [])

    def test_a_command_never_changes_a_card_whose_pr_is_on_another_branch(self):
        for status in ("review", "integrating"):
            for body in ("/approve", "/deny", "/retry"):
                for source in ("MIDDLE", "LAST"):
                    with self.subTest(status=status, body=body, source=source):
                        self.build()
                        self.hand_off_all("codex2/middle", status)
                        self.assertIsNone(self.round())
                        noted = self.card("MIDDLE")
                        self.comment(source, 80, body if source == "MIDDLE" else f"{body} middle")
                        for _ in range(2):
                            self.assertIsNone(self.round())
                        self.assertEqual(self.card("MIDDLE"), noted)
                        self.assertEqual((self.resumed, len(self.posted)), ([], 1))
                        self.assertIn("Not applied to `MIDDLE`", self.posted[0][1])
                        self.assert_other_cards_were_served()

    def test_queries_other_cards_and_new_commands_after_the_correction_still_work(self):
        self.hand_off_all("codex2/middle", "review")
        self.round()
        self.comment("MIDDLE", 80, "/status")
        self.comment("LAST", 81, "/retry")
        self.round()
        self.assertIn("Task `MIDDLE` is `review`", self.posted[0][1])
        self.assertEqual((self.resumed, self.card("LAST")["status"]), (["LAST"], "in_progress"))
        self.handoff("MIDDLE")
        self.comment("MIDDLE", 82, "/approve")
        self.assertIsNone(self.round())
        self.assertEqual(self.card("MIDDLE")["status"], "integrating")

    def test_resuming_an_agent_passes_over_a_card_held_by_its_branch(self):
        self.hand_off_all("codex2/middle", "review")
        self.round()
        self.comment("MIDDLE", 80, "/resume codex")
        self.round()
        self.assertEqual(self.resumed, [])
        self.edit("LAST", status="in_progress")
        self.comment("MIDDLE", 81, "/resume codex")
        self.round()
        self.assertEqual(self.resumed, ["LAST"])

    def test_a_command_right_after_a_new_handoff_looks_at_the_branch_first(self):
        """The merge step can take minutes, so a handoff may land between the last reconcile and the comments."""
        real = github_bus.request_candidate_auto_merge
        for branch, status in (("codex2/middle", "review"), (None, "in_progress")):
            with self.subTest(branch):
                self.build()
                self.hand_off_all(middle_status="review")
                self.round()
                self.comment("MIDDLE", 80, "/retry")

                def slow_merge(*args):
                    self.handoff("MIDDLE", branch)
                    return real(*args)

                with mock.patch.object(github_bus, "request_candidate_auto_merge", side_effect=slow_merge):
                    self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], status)
                self.assertEqual(self.resumed, [] if branch else ["MIDDLE"])
                self.assertIsNone(self.round())
                self.assertEqual(len(self.said_about_middle()), 1 if branch else 0)

    def test_a_review_waits_until_the_branch_of_a_new_handoff_was_looked_at(self):
        for state in ("APPROVED", "CHANGES_REQUESTED"):
            for moment in ("reason", "reconciled", "reviews"):
                for branch in ("codex2/middle", None):
                    with self.subTest(state=state, moment=moment, branch=branch):
                        self.build()
                        self.hand_off_all("codex2/middle" if moment == "reason" else None, "review")
                        moved = []

                        def hand_off_again():
                            if not moved:
                                self.handoff("MIDDLE", branch)
                                if state == "CHANGES_REQUESTED":
                                    self.approve("MIDDLE")
                                moved.append(self.card("MIDDLE"))
                                self.review("MIDDLE", 70, state)
                            return False

                        real, real_gh = github_bus.poll_pr_reviews, github_bus.gh_json

                        def poll(*args):
                            hand_off_again()
                            args[2].update(json.loads(self.board.read_text()))
                            return real(*args)

                        def reviews(args):
                            if "/pulls/6/reviews" in args[1]:
                                hand_off_again()
                            return real_gh(args)

                        if moment == "reason":
                            self.refuse = {"MIDDLE": lambda message: "is on branch" in message and hand_off_again()}
                        with (mock.patch.object(github_bus, "poll_pr_reviews", side_effect=poll)
                              if moment == "reconciled" else
                              mock.patch.object(github_bus, "gh_json", side_effect=reviews)
                              if moment == "reviews" else contextlib.nullcontext()):
                            self.assertIsNone(self.round())
                        kept = ("status", "candidate_sha", "candidate_generation", "reviewed_sha")
                        # Handed off with the right branch before its reviews are read, it needs no other round.
                        if branch or moment == "reviews":
                            self.assertEqual([self.card("MIDDLE").get(key) for key in kept],
                                             [moved[0].get(key) for key in kept])
                        self.assert_other_cards_were_served(
                            extra=["MIDDLE"] if state == "APPROVED" and not branch and moment != "reviews" else [])
                        self.assertIsNone(self.round())
                        if branch:
                            self.assertEqual([self.card("MIDDLE").get(key) for key in kept],
                                             [moved[0].get(key) for key in kept])
                            self.assertEqual(len(self.said_about_middle()), 1)
                        else:
                            self.assertEqual(self.card("MIDDLE")["status"],
                                             "integrating" if state == "APPROVED" else "in_progress")

    def test_a_branch_that_moves_at_any_look_of_the_round_is_said_in_that_round(self):
        for green, looks in ((False, (2, 3, 4)), (True, (2, 3, 4, 5))):
            for look in looks:
                with self.subTest(green=green, look=look):
                    self.build()
                    self.hand_off_all()
                    if green:
                        self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
                    pr, seen = self.hubs["MIDDLE"].pr, []

                    def moves(args):
                        if args[:3] == ["pr", "view", "6"]:
                            seen.append(args)
                            pr["headRefName"] = "other/middle" if len(seen) >= look else "claude/middle"
                        return False

                    self.offline = moves
                    for _ in range(3):
                        self.assertIsNone(self.round())
                        self.assertEqual(self.card("MIDDLE")["next"].count("is on branch other/middle"), 1)
                        self.assertEqual(len(self.said_about_middle()), 1)
                    self.assert_other_cards_were_served()

    def test_each_different_branch_is_said_once_and_the_handoff_stays(self):
        for status in ("review", "integrating"):
            with self.subTest(status):
                self.build()
                self.hand_off_all("codex2/middle", status)
                handoff = self.card("MIDDLE")["next"]
                for branch in ("claude/middle", "other/middle", "claude/middle", "other/middle"):
                    self.hubs["MIDDLE"].pr["headRefName"] = branch
                    self.assertIsNone(self.round())
                text = self.card("MIDDLE")["next"]
                for part in ("is on branch claude/middle", "is on branch other/middle", handoff):
                    self.assertEqual(text.count(part), 1, part)
                self.assertEqual(len(self.said_about_middle()), 2)
                self.hubs["MIDDLE"].pr["headRefName"] = "claude/middle"
                self.handoff("MIDDLE")
                self.round()
                self.assertEqual(self.card("MIDDLE")["ci_status"], "queued")

    def test_a_second_branch_keeps_the_place_of_the_full_handoff(self):
        self.handoff("MIDDLE", "codex2/middle", message="x" * 4000)
        written = "2026-12-27T00:59:00Z"
        self.edit("MIDDLE", last_update=written)
        for branch in ("claude/middle", "other/middle"):
            self.hubs["MIDDLE"].pr["headRefName"] = branch
            self.round()
        text = self.card("MIDDLE")["next"]
        self.assertEqual(len(text), 4000)
        self.assertTrue(text.endswith(f" [...] Full text: activity log of MIDDLE, {written}."))
        self.assertEqual(text.count("Full text: activity log"), 1)

    def test_a_reason_written_before_a_crash_is_not_written_again(self):
        class Killed(BaseException):
            pass

        def killed(*_):
            raise Killed

        for status in ("review", "integrating"):
            for moment in ("later", "before the marker is saved"):
                with self.subTest(status=status, moment=moment):
                    self.build()
                    self.hand_off_all("codex2/middle", status)
                    if moment == "later":
                        self.offline = lambda args: "/pulls/7/reviews" in args[1] and killed()
                        with self.assertRaises(Killed):
                            self.round()
                        self.offline = None
                        if status == "review":
                            # The approval replaces the text; only the saved marker still knows.
                            self.approve("MIDDLE")
                    else:
                        with (mock.patch.object(github_bus, "persist_bus_state", side_effect=killed),
                              self.assertRaises(Killed)):
                            self.round()
                    before = self.card("MIDDLE")
                    for _ in range(2):
                        self.assertIsNone(self.round(301))
                    self.assertEqual(self.card("MIDDLE"), before)
                    self.assertEqual(len(self.said_about_middle()), 1)
                    self.assert_other_cards_were_served()

    def test_a_known_mismatch_ends_only_when_the_branch_is_seen_to_match(self):
        for status in ("review", "integrating"):
            for state in ("OPEN", "CLOSED", "MERGED"):
                for refused in (False, True):
                    with self.subTest(status=status, state=state, refused=refused):
                        self.build()
                        self.hand_off_all("codex2/middle", status)
                        self.refuse = {"MIDDLE": ("reconcile-candidate",)} if refused else {}
                        self.round()
                        self.refuse = {}
                        noted, pr = self.card("MIDDLE"), self.hubs["MIDDLE"].pr
                        self.review("MIDDLE", 70, "CHANGES_REQUESTED")
                        pr.update(state=state, mergeCommit={"oid": "d" * 40} if state == "MERGED" else None)
                        real = github_bus.gh_json

                        def unnamed(args):
                            answer = real(args)
                            if args[:3] == ["pr", "view", "6"]:
                                del answer["headRefName"]
                            return answer

                        with mock.patch.object(github_bus, "gh_json", side_effect=unnamed):
                            for _ in range(2):
                                self.assertIsNone(self.round())
                        self.assertEqual(self.card("MIDDLE"), noted)
                        self.assertEqual(self.dispatched(), ["LAST"])
                        self.assertEqual(self.hubs["FIRST"].pr["state"], "MERGED")

    def when(self, *plan):
        """Run each action once, right before the given look at GitHub whose arguments contain its text."""
        looks = [0] * len(plan)

        def hook(args):
            for index, (part, action, look) in enumerate(plan):
                if part in " ".join(args):
                    looks[index] += 1
                    if looks[index] == look:
                        action()
            return False

        self.offline = hook

    KEPT = ("status", "candidate_sha", "candidate_generation", "candidate_branch", "reviewed_sha")

    def kept(self, name="MIDDLE"):
        return [self.card(name).get(key) for key in self.KEPT]

    def test_a_card_handed_off_after_the_first_look_keeps_its_candidate(self):
        """No look at the PR of this generation came before its reviews were read."""
        for state in ("APPROVED", "CHANGES_REQUESTED", "COMMENTED"):
            for branch in ("codex2/middle", None):
                with self.subTest(state=state, branch=branch):
                    self.build()
                    self.hand_off_all(middle_status="review")
                    before = []

                    def reopened():
                        self.call("MIDDLE", "reopen", "Owner to resubmit", actor="Codex2",
                                  REVIEWED_SHA=self.hubs["MIDDLE"].pr["headRefOid"])

                    def again():
                        self.handoff("MIDDLE", branch)
                        if state != "APPROVED":
                            self.approve("MIDDLE")
                        self.review("MIDDLE", 70, state)
                        before.extend(self.kept())

                    self.when(("pr view 7", reopened, 1), ("pr view 5", again, 2))
                    self.assertIsNone(self.round())
                    if branch:
                        for _ in range(2):
                            self.assertEqual(self.kept(), before)
                            self.assertEqual(len(self.said_about_middle()), 1)
                            self.assertEqual(self.bus_state()["processed_review_ids"], [])
                            self.assert_other_cards_were_served()
                            self.assertIsNone(self.round())
                        self.handoff("MIDDLE")
                        self.round()
                    self.assertEqual(self.bus_state()["processed_review_ids"], ["review:70"])
                    if state == "CHANGES_REQUESTED":
                        self.assertEqual(self.card("MIDDLE")["status"], "in_progress")

    def test_a_generation_waits_until_its_own_reviews_were_read(self):
        for status in ("review", "integrating"):
            for green in (True, False):
                for old in ("codex2/middle", None):
                    for reviewed in (True, False):
                        with self.subTest(status=status, green=green, old=old, reviewed=reviewed):
                            self.build()
                            self.hand_off_all(old, status)
                            if green:
                                self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))

                            def corrected():
                                self.handoff("MIDDLE")
                                self.approve("MIDDLE")
                                if reviewed:
                                    self.review("MIDDLE", 70, "CHANGES_REQUESTED")

                            self.when(("/pulls/5/reviews", corrected, 1))
                            self.assertIsNone(self.round())
                            self.assertEqual(self.card("MIDDLE")["status"], "integrating")
                            self.assert_other_cards_were_served()
                            self.assertIsNone(self.round())
                            if reviewed:
                                self.assertEqual(self.card("MIDDLE")["status"], "in_progress")
                                self.assert_other_cards_were_served()
                            else:
                                self.assertEqual(self.merged(), ["FIRST", "MIDDLE"] if green else ["FIRST"])
                                self.assertEqual(self.dispatched(), ["LAST"] if green else ["LAST", "MIDDLE"])

    def test_a_new_handoff_with_another_pr_waits_for_the_reviews_of_that_pr(self):
        self.hand_off_all()
        self.git("switch", "-qc", "claude/next")
        new = self.hubs["NEXT"] = CardPR(8, self.commit(), "claude/next", self.hubs["FIRST"])
        new.quick_run()
        self.review("NEXT", 70, "CHANGES_REQUESTED")
        real = github_bus.poll_pr_reviews

        def poll(config, state, status, *args):
            if self.card("MIDDLE")["candidate_sha"] != new.pr["headRefOid"]:
                self.call("MIDDLE", "handoff", "Codex2", "Another PR", actor="Codex", PR_URL=new.pr["url"],
                          CANDIDATE_SHA=new.pr["headRefOid"], CANDIDATE_BRANCH="claude/next")
                self.call("MIDDLE", "approve", "Reviewed", actor="Codex2", REVIEWED_SHA=new.pr["headRefOid"])
            return real(config, state, json.loads(self.board.read_text()), *args)

        with mock.patch.object(github_bus, "poll_pr_reviews", side_effect=poll):
            self.assertIsNone(self.round())
        self.round()
        self.assertEqual(self.card("MIDDLE")["status"], "in_progress")
        self.assertEqual((self.dispatched(), self.merged()), (["LAST"], ["FIRST"]))

    def test_a_handoff_during_the_last_look_is_not_changed_by_an_older_review_or_command(self):
        for kind in ("review", "/approve", "/deny", "/retry"):
            with self.subTest(kind):
                self.build()
                self.hand_off_all(middle_status="review")
                self.round()
                if kind == "review":
                    self.review("MIDDLE", 70, "CHANGES_REQUESTED")
                else:
                    self.comment("MIDDLE", 80, kind)
                real, before = github_bus.current_card, []

                def moved(*args):
                    if not before:
                        self.handoff("MIDDLE")
                        before.extend(self.kept())
                    return real(*args)

                with mock.patch.object(github_bus, "current_card", side_effect=moved):
                    self.assertIsNone(self.round())
                self.assertEqual(self.kept(), before)
                self.assertEqual(self.resumed, [])
                if kind != "review":
                    self.assertIn("Not applied to `MIDDLE`", self.posted[0][1])

    def test_reviews_after_a_reopen_stay_with_the_candidate_they_were_read_for(self):
        self.hand_off_all(middle_status="review")
        for number, state in ((70, "CHANGES_REQUESTED"), (71, "COMMENTED"), (72, "CHANGES_REQUESTED")):
            self.review("MIDDLE", number, state)
        self.assertIsNone(self.round())
        self.assertEqual(sorted(self.bus_state()["processed_review_ids"]), ["review:70", "review:71", "review:72"])
        self.handoff("MIDDLE")
        self.round()
        self.assertEqual(self.card("MIDDLE")["status"], "review")

    def test_commands_of_one_batch_follow_each_other(self):
        self.hand_off_all(middle_status="review")
        self.round()
        for number, body in ((80, "/deny"), (81, "/retry"), (82, "/resume codex")):
            self.comment("MIDDLE", number, body)
        self.assertIsNone(self.round())
        self.assertEqual(self.resumed, ["MIDDLE", "MIDDLE"])
        self.assertNotIn("Not applied", str(self.posted))

    def test_the_commands_of_one_batch_keep_the_candidate_they_were_read_for(self):
        """The replies between two commands take time, so the owner may hand off again behind the first one."""
        for source, first in (("MIDDLE", "/recheck LAST"), ("MIDDLE", "/status LAST"), ("FIRST", "/recheck LAST"),
                              ("MIDDLE", "/approve"), ("MIDDLE", "/deny"), ("MIDDLE", "/retry")):
            for second in ("/approve MIDDLE", "/deny MIDDLE", "/retry MIDDLE"):
                for new_sha in (True, False) if first == "/recheck LAST" else (True,):
                    with self.subTest(source=source, first=first, second=second, new_sha=new_sha):
                        self.build()
                        self.hand_off_all(middle_status="review")
                        self.assertIsNone(self.round())
                        self.comment(source, 80, first)
                        self.comment("MIDDLE", 81, second)
                        hub, before, resumed = self.hubs["MIDDLE"], [], []

                        def replace():
                            if new_sha:
                                hub.pr["headRefOid"] = self.commit()
                                hub.quick_run()
                            hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
                            self.handoff("MIDDLE")
                            before.extend(self.kept())
                            resumed.extend(self.resumed)

                        self.when((f"issue comment {self.hubs[source].number}", replace, 1))
                        for _ in range(2):
                            self.assertIsNone(self.round())
                            self.assertEqual(self.kept(), before)
                        self.assertEqual((before[0], self.resumed), ("review", resumed))
                        self.assertIn("Not applied to `MIDDLE`", self.posted[1][1])
                        self.assert_other_cards_were_served()
                        # A command that is sent for the new handoff works as usual.
                        self.comment("MIDDLE", 82, second)
                        self.assertIsNone(self.round())
                        self.assertEqual(
                            self.card("MIDDLE")["status"], "integrating" if "approve" in second else "in_progress")

    def test_the_commands_of_one_batch_mean_what_they_did_when_it_was_read(self):
        """An answer to the card that was read is not turned into another one by the command before it."""
        cases = (
            ("review", "/approve", "/deny", ["candidate_approved", "reopen"], "in_progress"),
            ("review", "/approve", "/retry", ["candidate_approved", "reopen"], "in_progress"),
            ("review", "/approve", "/approve", ["candidate_approved", "github_board_update_refused"], "integrating"),
            ("review", "/deny", "/deny", ["reopen", "reopen"], "in_progress"),
            ("review", "/deny", "/approve", ["reopen", "github_board_update_refused"], "in_progress"),
            ("integrating", "/deny", "/retry", ["note", "reopen"], "in_progress"),
            ("integrating", "/retry", "/deny", ["reopen", "note"], "in_progress"),
        )
        for status, first, second, expected, after in cases:
            for source in ("MIDDLE", "FIRST"):
                with self.subTest(status=status, first=first, second=second, source=source):
                    self.build()
                    self.hand_off_all(middle_status=status)
                    self.assertIsNone(self.round())
                    self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
                    # A green candidate would be merged before its commands are read.
                    self.config["github_bus"]["auto_merge"]["enabled"] = False
                    sha, types = self.card("MIDDLE")["candidate_sha"], set(sum((case[3] for case in cases), []))
                    known = len(self.events(*types))
                    self.comment(source, 80, f"{first} MIDDLE")
                    self.comment("MIDDLE", 81, second)
                    self.assertIsNone(self.round())
                    self.assertEqual([row["type"] for row in self.events(*types)[known:]], expected)
                    self.assertEqual(self.card("MIDDLE")["status"], after)
                    self.assertEqual(self.card("MIDDLE").get("reviewed_sha"), sha if after == "integrating" else None)
                    self.assertEqual(self.resumed, ["MIDDLE"] if "/retry" in (first, second) else [])
                    self.config["github_bus"]["auto_merge"]["enabled"] = True
                    self.assertIsNone(self.round())
                    self.assertEqual("MIDDLE" in self.merged(), after == "integrating")

    def test_a_handoff_right_after_a_reopen_is_not_taken_for_what_that_reopen_left(self):
        for kind in ("reviews", "commands"):
            with self.subTest(kind):
                self.build()
                self.hand_off_all(middle_status="review")
                self.assertIsNone(self.round())
                for number in (80, 81):
                    if kind == "reviews":
                        self.review("MIDDLE", number, "CHANGES_REQUESTED")
                    else:
                        self.comment("MIDDLE", number, "/deny")
                real, before = github_bus.run_ai_status, []

                def handed_off(config, command, *args, **kwargs):
                    real(config, command, *args, **kwargs)
                    if command == "reopen" and not before:
                        self.handoff("MIDDLE")
                        before.extend(self.kept())

                with mock.patch.object(github_bus, "run_ai_status", side_effect=handed_off):
                    self.assertIsNone(self.round())
                self.assertEqual((self.kept(), before[0]), (before, "review"))

    def test_resuming_picks_the_next_card_when_the_first_is_not_on_its_branch(self):
        for moment in ("before", "/issues/6/comments", "pr merge 5"):
            for other in (True, False):
                for batch in (("/resume codex",), ("/retry", "/resume codex")):
                    with self.subTest(moment=moment, other=other, batch=batch):
                        self.build()
                        self.config["github_bus"]["auto_merge"]["enabled"] = False
                        self.hand_off_all("codex2/middle" if moment == "before" else None, "review")
                        self.round()
                        self.config["github_bus"]["auto_merge"]["enabled"] = True
                        self.edit("LAST", status="todo" if other else "done", last_update="2099-01-01T00:00:00Z")
                        for number, body in enumerate(batch, 80):
                            self.comment("MIDDLE", number, body)
                        if moment != "before":
                            self.when((moment, lambda: self.handoff("MIDDLE", "codex2/middle"), 1))
                        self.assertIsNone(self.round())
                        self.assertEqual(self.card("MIDDLE")["status"], "review")
                        self.assertEqual(self.resumed, ["LAST"] if other else [])

    def test_a_command_for_a_card_whose_pr_cannot_be_read_stops_nothing_else(self):
        self.hand_off_all()
        self.round()
        self.edit("MIDDLE", status="blocked")
        self.comment("MIDDLE", 80, "/retry")
        self.comment("LAST", 81, "/status")
        real = github_bus.gh_json

        def missing(args):
            if args[:3] == ["pr", "view", "6"]:
                raise github_bus.GitHubBusError("Could not resolve to a PullRequest")
            return real(args)

        with mock.patch.object(github_bus, "gh_json", side_effect=missing):
            self.assertIsNone(self.round())
        self.assertEqual((self.card("MIDDLE")["status"], self.resumed), ("blocked", []))
        self.assertEqual([number for number, _ in self.posted], [6, 7])

    def test_cards_without_a_bound_pr_or_without_reconciliation_still_get_checked_and_merged(self):
        for bound in (True, False):
            for reconcile in (True, False):
                with self.subTest(bound=bound, reconcile=reconcile):
                    self.build()
                    self.hand_off_all(middle_status="review")
                    self.round()
                    self.assertEqual(self.dispatched(), ["LAST"])
                    self.approve("MIDDLE")
                    self.config["github_bus"]["candidate_reconcile_enabled"] = reconcile
                    if not bound:
                        self.edit("MIDDLE", pr_url="")
                        state = self.bus_state()
                        state["tasks"]["MIDDLE"]["review_pr"] = None
                        (self.root / "bus.json").write_text(json.dumps(state))
                    found = {**self.hubs["MIDDLE"].pr, "number": 6}
                    with (mock.patch.object(github_bus, "find_existing_pr", return_value=found),
                          mock.patch.object(github_bus, "branch_has_diff", return_value=True),
                          mock.patch.object(github_bus, "sync_optional_pr_metadata"),
                          mock.patch.object(github_bus, "build_template_body", side_effect=github_bus.GitHubBusError("no template"))):
                        for _ in range(2):
                            self.assertIsNone(self.round())
                        self.assertEqual(self.dispatched(), ["LAST", "MIDDLE"])
                        self.hubs["MIDDLE"].finish(self.hubs["MIDDLE"].runs[-1])
                        if not reconcile:
                            self.edit("MIDDLE", ci_status="success", full_check_status="success")
                        for _ in range(2):
                            self.assertIsNone(self.round())
                    self.assertEqual(self.merged(), ["FIRST", "MIDDLE"])

    def test_a_branch_that_differs_again_after_the_correction_is_said_again(self):
        for status in ("review", "integrating"):
            for offline in (False, True):
                with self.subTest(status=status, offline=offline):
                    self.build()
                    self.hand_off_all(middle_status=status)
                    pr = self.hubs["MIDDLE"].pr
                    for expected in (1, 2):
                        pr["headRefName"] = "other/middle"
                        for _ in range(3):
                            self.assertIsNone(self.round())
                            self.assertEqual(self.card("MIDDLE")["next"].count("is on branch other/middle"), 1)
                            self.assertEqual(len(self.said_about_middle()), expected)
                        pr["headRefName"] = "claude/middle"
                        if offline:
                            self.offline = lambda args: "/pulls/6/reviews" in args[1]
                            self.assertIn("no such host", self.round())
                            self.offline = None
                            self.now += timedelta(seconds=300)
                        else:
                            self.assertIsNone(self.round())
                        self.assertNotIn("other/middle", self.card("MIDDLE")["next"])

    def test_real_offline_still_ends_the_round_and_backs_off(self):
        self.hand_off_all()
        self.offline = lambda args: args[:3] == ["pr", "view", "6"]
        self.assertEqual(self.round(), "dial tcp: no such host")
        self.assertEqual(self.bus_state()["offline_until"], (self.now + timedelta(seconds=300)).strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.assertEqual((self.dispatched(), self.merged()), ([], []))
        calls = len(self.hubs["FIRST"].calls)
        self.offline = None
        self.round()
        self.assertEqual(len(self.hubs["FIRST"].calls), calls)
        self.assertIsNone(self.round(301))
        self.assert_other_cards_were_served(extra=["MIDDLE"])
        self.assertEqual(self.events("github_board_update_refused"), [])

    def test_a_review_applied_before_github_goes_offline_is_not_applied_again(self):
        self.hand_off_all(middle_status="review")
        self.review("MIDDLE", 70, "COMMENTED")
        self.offline = lambda args: "/pulls/7/reviews" in args[1]
        self.assertIn("no such host", self.round())
        self.offline = None
        self.assertIsNone(self.round(301))
        self.assertEqual(len(self.events("note")), 1)

    def test_a_command_applied_before_github_goes_offline_is_not_applied_again(self):
        self.hand_off_all()
        self.round()
        self.comment("MIDDLE", 80, "/deny")
        self.comment("LAST", 81, "/status")
        self.offline = lambda args: "/issues/7/comments" in args[1]
        self.assertIn("no such host", self.round())
        self.offline = None
        self.assertIsNone(self.round(301))
        self.assertEqual(len(self.events("note")), 1)
        self.assertEqual([number for number, _ in self.posted], [6, 7])


if __name__ == "__main__":
    unittest.main()
