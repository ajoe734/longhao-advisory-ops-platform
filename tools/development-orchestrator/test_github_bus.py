#!/usr/bin/env python3
from __future__ import annotations

import contextlib
import copy
import fcntl
import itertools
import json
import os
import subprocess
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import common
import github_bus
from control_plane.domain.dispatch_policy import ReadyDispatchPolicy, resolve_dispatch_target
from control_plane.infra.task_board_repo import task_board_lock_path
from control_plane.usecases.task_board_commands import TaskBoardCommandExecutor, run_task_board_command
from github_command_parser import GitHubCommand
from orchestrator_test_support import DispatchEnvironmentIsolation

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
            expected={"candidate_sha": "abc123", "candidate_generation": "", "candidate_branch": "feature/lin-001",
                      "pr": "", "status": "review"},
            on_board=mock.ANY,
            extra_env={"REVIEWED_SHA": "abc123"},
        )

    def test_poll_pr_reviews_approved_uses_reviewer_approval(self) -> None:
        sha = "abc123" + "0" * 34
        status = {
            "tasks": [
                {
                    "id": "LIN-001",
                    "status": "review",
                    "owner": "Codex",
                    "reviewer": "Claude",
                    "candidate_sha": sha,
                    "candidate_branch": "feature/lin-001",
                    "next": "ready for review",
                }
            ]
        }
        bus_state = {
            "repo": "ajoe734/pantheon",
            "processed_review_ids": [],
            "tasks": {
                "LIN-001": {
                    "review_pr": {"number": 12, "branch": "feature/lin-001", "head_sha": sha},
                }
            },
        }

        with (
            mock.patch.object(github_bus, "persist_bus_state"),
            mock.patch.object(
                github_bus, "candidate_pr_observation", return_value={"headRefName": "feature/lin-001"}
            ),
            mock.patch.object(
                github_bus,
                "gh_json",
                return_value=[[
                    {
                        "id": 999,
                        "state": "APPROVED",
                        "body": "looks good",
                        "user": {"login": "ajoe734"},
                        "commit_id": sha,
                    }
                ]],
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
            expected={"candidate_sha": sha, "candidate_generation": "", "candidate_branch": "feature/lin-001",
                      "pr": frozenset({"", "ajoe734/pantheon#12"}), "status": github_bus.REVIEW_POLL_STATUSES},
            on_board=mock.ANY,
            extra_env={"REVIEWED_SHA": sha},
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
                {"id": "LIVE-001", "status": "review", "reviewer": "Claude", "candidate_sha": "abc123",
                 "candidate_branch": "claude/live"},
                {"id": "LIVE-002", "status": "integrating", "reviewer": "Claude", "candidate_sha": "abc123",
                 "candidate_branch": "claude/live"},
            ]
        }
        bus_state = {
            "processed_review_ids": [],
            "tasks": {tid: {"review_pr": {"number": n, "branch": "claude/live", "head_sha": "abc123"}} for tid, n in
                      (("DONE-001", 1), ("BLOCKED-001", 2), ("TODO-001", 3), ("LIVE-001", 4), ("LIVE-002", 5))},
        }
        with (
            mock.patch.object(github_bus, "gh_json", return_value=[[]]) as gh_json,
            mock.patch.object(github_bus, "candidate_pr_observation", return_value={"headRefName": "claude/live"}),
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
        with mock.patch.object(github_bus, "gh_json", return_value=[[]]) as gh_json:
            github_bus.poll_issue_comments(self.config, bus_state, status, "ajoe734/pantheon")

        self.assertEqual(
            [call.args[0][1] for call in gh_json.call_args_list],
            ["repos/ajoe734/pantheon/issues/8/comments?per_page=100&since=2026-09-22T05:20:00Z"],
        )

    def test_the_first_sync_reads_every_comment(self) -> None:
        status = {"tasks": [{"id": "BLOCKED-001", "status": "blocked"}]}
        bus_state = {"processed_comment_ids": [], "tasks": {"BLOCKED-001": {"ops_issue": {"number": 8}}}}
        with mock.patch.object(github_bus, "gh_json", return_value=[[]]) as gh_json:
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
        with mock.patch.object(github_bus, "gh_json", return_value=[[]]) as gh_json:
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
            mock.patch.object(github_bus, "run_gh") as run_gh,
            mock.patch.object(github_bus, "candidate_pr_observation", return_value={
                "headRefOid": "abc123", "headRefName": task["candidate_branch"], "state": "OPEN"}),
            mock.patch.object(github_bus, "candidate_check_status", return_value=PASSED_CHECKS),
            mock.patch.object(github_bus, "write_activity_log"),
        ):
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
        config = {"paths": {"activity_log": "/dev/null"}, "github_bus": {"repo": "o/r", "auto_merge": {"enabled": True}}}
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
        config = {"paths": {"activity_log": "/dev/null"}, "github_bus": {"repo": "o/r", "auto_merge": {"enabled": True}}}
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
        config = {"github_bus": {"repo": "o/r", "auto_merge": {"enabled": True}}}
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
        self.broken = None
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
                raise github_bus.GitHubBusError("HTTP 502")
            rollup = [
                {"workflowName": "CI", "name": job["name"], "status": job["status"].upper(),
                 "conclusion": (job["conclusion"] or "").upper(), "startedAt": run["created_at"],
                 "detailsUrl": job["html_url"]}
                for run in self.runs if run["head_sha"] == self.pr["headRefOid"] for job in self.jobs[run["id"]]
                if run["id"] != getattr(self, "hidden_run", None)
                and job.get("id") != getattr(self, "hidden_job", -1)]
            return ok({**self.pr, "statusCheckRollup": rollup})
        if args[:2] == ["pr", "merge"]:
            assert args[args.index("--match-head-commit") + 1] == self.pr["headRefOid"]
            self.pr.update(state="MERGED", mergeCommit={"oid": "e" * 40})
            return ok()
        path = args[3] if args[1] == "--method" else args[1]
        if path.endswith("/dispatches"):
            return self.dispatch(args)
        if "/pulls?state=all&head=" in path:
            assert args == ["api", f"repos/{self.REPO}/pulls?state=all&head=example%3Acodex%2Ftool&per_page=100",
                            "--paginate", "--slurp"]
            if self.broken == "history":
                raise github_bus.GitHubBusError("HTTP 502")
            return ok(self.history)
        if "/actions/runs?" in path:
            if self.broken == "runs":
                raise github_bus.GitHubBusError("HTTP 502")
            head = path.split("head_sha=")[1].split("&")[0]
            return ok([{"workflow_runs": [run for run in self.runs if run["head_sha"] == head]}])
        if path.endswith("/jobs?filter=latest&per_page=100"):
            run_id = int(path.split("/")[-2])
            if self.broken in ("jobs", f"jobs/{run_id}"):
                raise github_bus.GitHubBusError("HTTP 502")
            return ok([{"jobs": self.jobs[run_id]}])
        if path.endswith("/reviews?per_page=100"):
            assert args[2:] == ["--paginate", "--slurp"]
            return ok([[]])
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
        self.assertIs(source(e=dict(entry, auto_merge_candidate_sha=None)), observation)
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
        self.enterContext(mock.patch.object(github_bus, "run_gh", side_effect=self.gh))
        self.enterContext(mock.patch.object(github_bus, "_iso_now_dt", side_effect=lambda: self.now))
        self.enterContext(mock.patch.object(
            github_bus, "utc_now", side_effect=self.clock))
        self.enterContext(mock.patch.object(
            github_bus, "integrates_cleanly_with_dev", return_value=(True, "suite passed")))
        self.execute = TaskBoardCommandExecutor.execute_with_result
        self.enterContext(mock.patch.object(
            TaskBoardCommandExecutor, "execute_with_result", lambda executor, command, args: self.board_entry(
                executor, command, args)))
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
        self.before_write, self.by_test = None, False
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
        # The board and GitHub live in the same time as the bus.
        board = github_bus._load_task_board_module(self.root.resolve(), github_bus.TASK_BOARD_SCRIPT)
        self.enterContext(mock.patch.object(board, "iso_now", side_effect=self.clock))

    def clock(self):
        return self.now.strftime("%Y-%m-%dT%H:%M:%SZ")

    def gh(self, args, **kwargs):
        if self.offline and self.offline(args):
            raise github_bus.GitHubBusOffline("dial tcp: no such host")
        path = args[1]
        if args[:2] == ["issue", "comment"]:
            self.posted.append((int(args[2]), args[-1]))
            return subprocess.CompletedProcess(["gh", *args], 0, "", "")
        if args[:2] == ["pr", "edit"]:
            return subprocess.CompletedProcess(["gh", *args], 0, "", "")
        for hub in self.hubs.values():
            rows = {f"/pulls/{hub.number}/reviews?": hub.reviews, f"/issues/{hub.number}/comments?": hub.comments}
            for part, value in rows.items():
                if part in path:
                    since = path.partition("&since=")[2]
                    value = [row for row in value if not row or row.get("updated_at", since) >= since]
                    return subprocess.CompletedProcess(["gh", *args], 0, json.dumps(self.pages(value, args)), "")
            if ((args[0] == "pr" and args[2] == str(hub.number))
                    or args[-1] == f"ref={hub.pr['headRefName']}" or path.endswith("filter=latest&per_page=100")
                    or f"head_sha={hub.pr['headRefOid']}" in path):
                hub.now = self.now
                return hub.gh(args, **kwargs)
        raise AssertionError(f"Unexpected GitHub call: {args}")

    @staticmethod
    def pages(rows, args):
        """GitHub gives 100 rows a page, and only the first page unless it is asked for all of them."""
        pages = [rows[start:start + 100] for start in range(0, len(rows), 100)] or [[]]
        return pages if "--paginate" in args else pages[0]

    def board_entry(self, executor, command, args):
        """The entry every bus write shares, just before the board lock is taken.

        The real transaction follows, unless the test makes the board refuse
        this command for one card. `before_write` is another writer who gets
        the lock first.
        """
        if not self.by_test:
            if command in self.refuse.get(args[0], ()):
                raise self.refuse.get("error") or SystemExit(f"refused {command}")
            if self.before_write:
                self.before_write(command, args[0])
        return self.execute(executor, command, args)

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
        with mock.patch.object(self, "by_test", True), mock.patch.dict(os.environ):
            # Another process: the environment of the bus's own write in progress is not its own.
            for key in [key for key in os.environ if key.startswith(("CANDIDATE_", "CI_", "EXPECTED_", "MERGE_", "PR_", "REVIEWED_"))]:
                del os.environ[key]
            result = run_task_board_command(self.config, command, [name, *args], environ={"AI_NAME": actor, **env})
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
                said = [row for row in self.events("note", "github_board_update_refused", "github_candidate_head_mismatch",
                                                   "candidate_auto_merge_deferred", "github_review_pr_failed")
                        if row["task_id"] == "MIDDLE"]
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
        said = [row for row in self.events("note", "candidate_auto_merge_deferred") if row["task_id"] == "MIDDLE"]
        self.assertEqual(len(said), 1)

    def assert_reason_on_card_and_logged_once(self, *kept):
        text = self.card("MIDDLE")["next"]
        for part in ("on branch claude/middle", "names codex2/middle", *kept):
            self.assertEqual(text.count(part), 1, part)
        rows = [json.loads(line) for line in (self.root / "ai-activity-log.jsonl").read_text().splitlines()]
        self.assertEqual(len([row for row in rows if "names codex2/middle" in row["message"]]), 1)

    def test_the_reason_stays_on_the_card_and_is_logged_once_per_candidate(self):
        self.hand_off_all("codex2/middle", "review")
        self.round()
        self.approve("MIDDLE")
        self.assertNotIn("codex2/middle", self.card("MIDDLE")["next"])
        for _ in range(3):
            self.assertIsNone(self.round())
        self.assert_reason_on_card_and_logged_once("Reviewed this SHA")
        self.assertEqual(self.card("MIDDLE")["reviewed_sha"], self.hubs["MIDDLE"].pr["headRefOid"])
        # A command on the issue writes over `next` too; its text is kept below the reason.
        self.comment("MIDDLE", 80, "/deny")
        for _ in range(3):
            self.assertIsNone(self.round())
        self.assert_reason_on_card_and_logged_once("denial noted")
        after = self.card("MIDDLE")
        self.round()
        self.assertEqual(self.card("MIDDLE"), after)
        # The PR leaves and comes back: the same difference is not news.
        for branch in ("codex2/middle", "claude/middle"):
            self.hubs["MIDDLE"].pr["headRefName"] = branch
            self.round()
        self.assert_reason_on_card_and_logged_once()
        # A new generation with the same mistake is.
        self.handoff("MIDDLE", "codex2/middle")
        self.round()
        self.assertEqual(sum("names codex2/middle" in row["message"] for row in self.events("note")), 2)

    def test_another_pr_branch_replaces_the_previous_reason(self):
        self.hand_off_all("codex2/middle")
        self.round()
        self.hubs["MIDDLE"].pr["headRefName"] = "other/middle"
        self.round()
        text = self.card("MIDDLE")["next"]
        self.assertIn("other/middle", text)
        self.assertNotIn("claude/middle", text)
        self.assertIn("Reviewed this SHA", text)

    def test_a_long_handoff_keeps_its_place_and_the_reason_still_fits(self):
        self.handoff("MIDDLE", "codex2/middle", message="x" * 4000)
        self.assertIsNone(self.round())
        text = self.card("MIDDLE")["next"]
        self.assertEqual(len(text), 4000)
        self.assertTrue(text.startswith("PR #6 is on branch claude/middle"))
        self.assertIn("Full text: activity log of MIDDLE", text)
        self.assertIn("x" * 4000, self.events("candidate_handoff")[0]["message"])

    def once(self, command, writer):
        """Let another writer get the board lock just before the bus's first `command` for MIDDLE."""
        def before(current, name):
            if (current, name) == (command, "MIDDLE") and not done:
                done.append(True)
                writer()
        done, self.before_write = [], before
        return done

    def new_head(self):
        self.hubs["MIDDLE"].pr["headRefOid"] = self.commit()
        self.hubs["MIDDLE"].quick_run()

    def test_a_reopen_just_before_the_reason_is_written_is_kept(self):
        self.hand_off_all("codex2/middle")
        done = self.once("note", lambda: self.call("MIDDLE", "reopen", "Repair the parser", actor="Codex2"))
        for _ in range(2):
            self.assertIsNone(self.round())
        self.assertTrue(done)
        self.assertEqual((self.card("MIDDLE")["status"], self.card("MIDDLE")["next"]), ("in_progress", "Repair the parser"))
        self.assertEqual([row["message"] for row in self.events("note")], [])

    def test_text_written_just_before_the_reason_is_kept_below_it(self):
        self.hand_off_all("codex2/middle")
        self.once("note", lambda: self.call("MIDDLE", "note", "Fresh finding", actor="Codex2"))
        self.assertIsNone(self.round())
        self.assert_reason_on_card_and_logged_once("Fresh finding")

    def test_a_verdict_never_reaches_a_candidate_handed_off_just_before_it(self):
        """First attempt and retry of a refused one; the new candidate has another SHA or only another generation."""
        commands = {"CHANGES_REQUESTED": "reopen", "APPROVED": "approve", "COMMENTED": "note"}
        for (state, command), refused_first, new_sha, offline in itertools.product(
                commands.items(), (False, True), (False, True), (False, True)):
            if refused_first and offline:
                continue  # test_a_refused_review_is_not_carried_over_to_the_next_candidate
            with self.subTest(state, refused_first=refused_first, new_sha=new_sha, offline=offline):
                self.build()
                self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
                self.hand_off_all(middle_status="review")
                self.review("MIDDLE", 70, state)
                if refused_first:
                    self.refuse = {"MIDDLE": (command,)}
                    self.round()
                    self.refuse = {}

                def hand_off_again():
                    if new_sha:
                        self.new_head()
                        self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
                    self.handoff("MIDDLE", message="Second candidate")

                done = self.once(command, hand_off_again)
                if offline:
                    self.offline = lambda args: "/pulls/7/reviews" in args[1]
                with mock.patch.object(github_bus, "reconcile_candidate_lifecycle", return_value=False):
                    self.assertEqual(self.round(), "dial tcp: no such host" if offline else None)
                self.assertTrue(done)
                task = self.card("MIDDLE")
                self.assertEqual((task["status"], task["next"]), ("review", "Second candidate"))
                self.assertEqual(task["candidate_sha"], self.hubs["MIDDLE"].pr["headRefOid"])
                # Nor does a later round bring it back.
                self.offline = None
                for _ in range(2):
                    self.assertIsNone(self.round(301))
                self.assert_other_cards_were_served()
                self.assertEqual(self.card("MIDDLE")["status"], "review")
                self.assertNotIn("reviewed_sha", self.card("MIDDLE"))
                self.assertEqual(self.events("note", "reopen"), [])
                self.assertEqual(self.bus_state()["processed_review_ids"], ["review:70"])
                # A review of the new candidate counts as usual.
                self.review("MIDDLE", 71, "CHANGES_REQUESTED")
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], "in_progress")

    def assert_middle_waits(self, *processed, **fields):
        self.assert_other_cards_were_served()
        card = self.card("MIDDLE")
        self.assertEqual({key: card.get(key) for key in fields}, fields)
        self.assertEqual(self.bus_state()["processed_review_ids"], list(processed))

    REVIEW_RESULTS = {"APPROVED": "integrating", "CHANGES_REQUESTED": "in_progress", "COMMENTED": "review"}

    def test_a_review_waits_until_the_pr_is_confirmed_for_this_very_handoff(self):
        """In mid-round a new handoff names another branch, or the PR itself moves to one."""
        hand_off = lambda: self.handoff("MIDDLE", "codex2/middle")
        move_pr = lambda: self.hubs["MIDDLE"].pr.update(headRefName="other/middle")
        cases = (("codex2/middle", "note", hand_off), (None, "reconcile-candidate", hand_off),
                 (None, "reconcile-candidate", move_pr))
        for (state, result), (index, (branch, command, writer)) in itertools.product(
                self.REVIEW_RESULTS.items(), enumerate(cases)):
            with self.subTest(state, case=index):
                self.build()
                self.hand_off_all(branch, "review")
                self.review("MIDDLE", 70, state)
                done = self.once(command, writer)
                self.assertIsNone(self.round())
                self.assertTrue(done)
                frozen = self.card("MIDDLE")
                self.assertEqual(frozen["candidate_sha"], self.hubs["MIDDLE"].pr["headRefOid"])
                for _ in range(3):
                    self.assert_middle_waits(status="review", candidate_generation=frozen["candidate_generation"],
                                             candidate_branch=frozen["candidate_branch"], reviewed_sha=None)
                    self.assertIsNone(self.round())
                # The review counts once the branch is right, but for the handoff it was submitted for only.
                self.hubs["MIDDLE"].pr["headRefName"] = frozen["candidate_branch"]
                self.assertIsNone(self.round())
                again = writer is hand_off
                self.assertEqual(self.card("MIDDLE")["status"], "review" if again else result)
                self.assertEqual(self.bus_state()["processed_review_ids"], ["review:70"])
                self.assertEqual(len(self.events("github_review_not_applied")), int(again))
                if again:
                    self.review("MIDDLE", 71, state)
                    self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE")["status"], result)

    def test_a_review_waits_for_the_branch_while_reconciling_is_switched_off(self):
        for state, result in self.REVIEW_RESULTS.items():
            with self.subTest(state):
                self.build()
                self.hand_off_all(middle_status="review")
                self.assertIsNone(self.round())
                self.config["github_bus"]["candidate_reconcile_enabled"] = False
                self.hubs["MIDDLE"].pr["headRefName"] = "other/middle"
                self.review("MIDDLE", 70, state)
                before = self.card("MIDDLE")
                for _ in range(2):
                    self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE"), before)
                self.assert_middle_waits()
                self.hubs["MIDDLE"].pr["headRefName"] = "claude/middle"
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], result)

    def test_reviews_of_the_previous_pr_never_reach_a_handoff_that_names_another_pr(self):
        """The other PR has the same SHA, on another branch or even on the same one."""
        for state, (first, command, branch) in itertools.product(self.REVIEW_RESULTS, (
                ("codex2/middle", "note", "codex2/middle"), (None, "reconcile-candidate", "claude/middle"))):
            with self.subTest(state, branch=branch):
                self.build()
                self.hand_off_all(first, "review")
                self.review("MIDDLE", 70, state)
                old = self.hubs["MIDDLE"]

                def rebind():
                    self.hubs["MIDDLE"] = CardPR(8, old.pr["headRefOid"], branch, old)
                    self.hubs["OLD"] = old
                    self.handoff("MIDDLE")

                self.once(command, rebind)
                for _ in range(3):
                    self.assertIsNone(self.round())
                    self.assert_middle_waits(status="review", pr_url=self.hubs["MIDDLE"].pr["url"], reviewed_sha=None)
                self.review("MIDDLE", 71, "CHANGES_REQUESTED")
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], "in_progress")
                self.assertEqual(self.bus_state()["processed_review_ids"], ["review:71"])

    def test_a_branch_confirmed_late_in_the_round_does_not_skip_its_reviews(self):
        """However late the PR is seen on the right branch, a change request comes before the check and the merge."""
        late = (("other/middle", 1), ("other/middle", 2), ("", 2), ("other/middle", 3), ("other/middle", 4))
        for green, (branch, views), objection in itertools.product((True, False), late, (True, False)):
            with self.subTest(green=green, branch=branch, views=views, objection=objection):
                self.build()
                hub, seen = self.hubs["MIDDLE"], []
                if green:
                    hub.add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
                self.hand_off_all()
                if objection:
                    self.review("MIDDLE", 70, "CHANGES_REQUESTED")

                def view(args):
                    if args[:3] == ["pr", "view", "6"]:
                        seen.append(args)
                        hub.pr["headRefName"] = branch if len(seen) <= views else "claude/middle"
                    return False

                self.offline = view
                for _ in range(3):
                    self.assertIsNone(self.round())
                    if objection:
                        self.assert_other_cards_were_served()
                if objection:
                    self.assertEqual(self.card("MIDDLE")["status"], "in_progress")
                    self.assertEqual(self.bus_state()["processed_review_ids"], ["review:70"])
                else:
                    self.assertEqual(self.merged(), ["FIRST", "MIDDLE"] if green else ["FIRST"])
                    self.assertEqual(sorted(self.dispatched()), ["LAST"] if green else ["LAST", "MIDDLE"])

    def test_a_candidate_approved_after_the_reviews_were_read_waits_a_round(self):
        for green in (True, False):
            with self.subTest(green=green):
                self.build()
                if green:
                    self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
                self.hand_off_all()

                def hand_off_and_approve(args):
                    if "/pulls/7/reviews" in args[1] and not self.hubs["MIDDLE"].reviews:
                        self.handoff("MIDDLE")
                        self.approve("MIDDLE")
                        self.now += timedelta(seconds=5)
                        self.review("MIDDLE", 70, "CHANGES_REQUESTED")
                    return False

                self.offline = hand_off_and_approve
                self.assertIsNone(self.round())
                self.assert_middle_waits(status="integrating")
                self.assertIsNone(self.round())
                self.assert_middle_waits("review:70", status="in_progress")

    def test_a_review_tried_before_a_crash_is_not_applied_to_the_next_candidate(self):
        for state, command in (("CHANGES_REQUESTED", "reopen"), ("APPROVED", "approve"), ("COMMENTED", "note")):
            with self.subTest(state):
                self.build()
                self.hand_off_all(middle_status="review")
                self.review("MIDDLE", 70, state)

                def crash():
                    raise KeyboardInterrupt

                self.once(command, crash)
                with self.assertRaises(KeyboardInterrupt):
                    self.round()
                self.handoff("MIDDLE")
                for _ in range(2):
                    self.assertIsNone(self.round())
                self.assert_middle_waits("review:70", status="review", reviewed_sha=None)
                self.assertEqual(self.events("note", "reopen"), [])

    def test_a_merged_card_takes_a_review_only_from_its_confirmed_pr(self):
        self.hand_off_all()
        self.assertIsNone(self.round())
        self.edit("FIRST", status="acceptance", merge_sha="e" * 40)
        hub, before = self.hubs["FIRST"], self.card("FIRST")
        views = hub.count("pr", "view", "5")
        self.assertIsNone(self.round())
        self.assertEqual(hub.count("pr", "view", "5"), views)
        hub.pr["headRefName"] = "other/first"
        self.review("FIRST", 70, "CHANGES_REQUESTED")
        for _ in range(2):
            self.assertIsNone(self.round())
        self.assertEqual(self.card("FIRST"), before)
        self.assertEqual(self.bus_state()["processed_review_ids"], [])
        hub.pr["headRefName"] = "claude/first"
        self.assertIsNone(self.round())
        self.assertEqual(self.card("FIRST")["status"], "in_progress")

    def test_a_review_without_its_commit_changes_nothing(self):
        for state, status, missing in itertools.product(self.REVIEW_RESULTS, ("review", "integrating"), ("absent", None)):
            if (state, status) == ("APPROVED", "integrating"):
                continue
            with self.subTest(state, status=status, missing=missing):
                self.build()
                self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
                self.hand_off_all(middle_status=status)
                self.review("MIDDLE", 70, state, commit_id=None)
                if missing == "absent":
                    del self.hubs["MIDDLE"].reviews[0]["commit_id"]
                before = self.card("MIDDLE")
                for _ in range(3):
                    self.assertIsNone(self.round())
                card = self.card("MIDDLE")
                for key in ("candidate_sha", "candidate_generation", "reviewed_sha"):
                    self.assertEqual(card.get(key), before.get(key))
                said = self.events("github_review_of_another_commit")
                self.assertEqual(len(said), 1)
                self.assertIn("does not say which commit", said[0]["message"])
                self.assertEqual(self.events("note", "reopen"), [])
                if (state, status) == ("COMMENTED", "integrating"):
                    self.assertEqual(self.merged(), ["FIRST", "MIDDLE"])
                    continue
                # An objection that may be about this candidate is not merged over either.
                self.assert_middle_waits(status=status)
                self.assertEqual("until it is dismissed" in said[0]["message"], state == "CHANGES_REQUESTED")
                self.hubs["MIDDLE"].reviews[0]["commit_id"] = card["candidate_sha"]
                self.assertIsNone(self.round())
                self.assertIn("review:70", self.bus_state()["processed_review_ids"])
                self.assertEqual(self.card("MIDDLE")["status"] == "in_progress", state == "CHANGES_REQUESTED")

    def test_a_review_the_card_no_longer_takes_is_kept_in_the_activity_log(self):
        """After a change request in the same round, after a refusal, or after a crash; once each time."""
        log = lambda: [row["message"] for row in self.events("github_review_not_applied")]
        for state, command in (("CHANGES_REQUESTED", "reopen"), ("COMMENTED", "note")):
            for case in ("same round", "refused", "crash"):
                with self.subTest(state, case=case):
                    self.build()
                    self.hand_off_all(middle_status="review")
                    if case == "same round":
                        self.review("MIDDLE", 70, "CHANGES_REQUESTED", body="First finding")
                        self.review("MIDDLE", 71, state, body="Second finding")
                        self.assertIsNone(self.round())
                        self.assertIn("First finding", self.card("MIDDLE")["next"])
                        self.assertEqual(len(log()), 1)
                    else:
                        self.review("MIDDLE", 71, state, body="Second finding")
                        self.refuse = {"MIDDLE": (command,)}
                        if case == "crash":
                            self.refuse["error"] = KeyboardInterrupt()
                        with self.assertRaises(KeyboardInterrupt) if case == "crash" else contextlib.nullcontext():
                            self.round()
                        self.assertEqual((self.root / "ai-activity-log.jsonl").read_text().count("Second finding"), 0)
                        self.refuse = {}
                    self.new_head()
                    self.handoff("MIDDLE", message="Second candidate")
                    for _ in range(3):
                        self.assertIsNone(self.round())
                    self.assert_other_cards_were_served()
                    self.assertEqual(self.card("MIDDLE")["status"], "review")
                    self.assertNotIn("finding", self.card("MIDDLE")["next"])
                    message, = log()
                    self.assertIn("Second finding", message)
                    self.assertIn("review:71", self.bus_state()["processed_review_ids"])

    def test_a_comment_on_an_earlier_commit_does_not_replace_the_new_handoff_text(self):
        self.hand_off_all(middle_status="review")
        self.review("MIDDLE", 70, "COMMENTED")
        self.new_head()
        self.handoff("MIDDLE", message="Second candidate")
        with mock.patch.object(github_bus, "reconcile_candidate_lifecycle", return_value=False):
            for _ in range(2):
                self.assertIsNone(self.round())
        self.assertEqual(self.card("MIDDLE")["next"], "Second candidate")
        said, = self.events("github_review_of_another_commit")
        self.assertIn("text", said["message"])

    def test_a_review_never_changes_a_card_that_left_review_just_before_it(self):
        for state, command in (("CHANGES_REQUESTED", "reopen"), ("APPROVED", "approve"), ("COMMENTED", "note")):
            for status in ("review", "integrating"):
                if (state, status) == ("APPROVED", "integrating"):
                    continue
                with self.subTest(state, status=status):
                    self.build()
                    self.hand_off_all(middle_status=status)
                    self.review("MIDDLE", 70, state)
                    done = self.once(command, lambda: self.call(
                        "MIDDLE", "blocker", "Awaiting confirmation", "Codex2", actor="Codex"))
                    before = self.card("MIDDLE")
                    for _ in range(3):
                        self.assertIsNone(self.round())
                        self.assert_middle_waits(status="blocked", next="Awaiting confirmation", waiting_for="Codex2",
                                                 candidate_sha=before["candidate_sha"],
                                                 candidate_generation=before["candidate_generation"])
                    self.assertTrue(done)
                    blockers = json.loads(self.board.read_text())["blockers"]
                    self.assertEqual([(row["task_id"], row["status"]) for row in blockers], [("MIDDLE", "open")])

    def test_a_change_request_still_counts_when_the_card_was_approved_just_before_it(self):
        self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
        self.hand_off_all(middle_status="review")
        self.review("MIDDLE", 70, "CHANGES_REQUESTED")
        done = self.once("reopen", lambda: self.approve("MIDDLE"))
        for _ in range(2):
            self.assertIsNone(self.round())
        self.assertTrue(done)
        self.assert_middle_waits("review:70", status="in_progress")

    def test_each_difference_is_logged_once_per_candidate_whatever_the_order(self):
        self.hand_off_all("codex2/middle")
        branches = ("claude/middle", "other/middle")
        logged = lambda: [sum(f"is on branch {branch}," in row["message"] for row in self.events("note"))
                          for branch in branches]
        for generation in (1, 2):
            for branch in (*branches, "", *branches, *branches):
                self.hubs["MIDDLE"].pr["headRefName"] = branch
                for _ in range(2):
                    self.assertIsNone(self.round())
                if branch:
                    text = self.card("MIDDLE")["next"]
                    self.assertEqual([text.count(f"is on branch {name},") for name in branches],
                                     [int(name == branch) for name in branches])
            self.assertEqual(logged(), [generation, generation])
            self.assertEqual(len(self.events("github_candidate_branch_unverified")), generation)
            self.handoff("MIDDLE", "codex2/middle")
        self.assert_other_cards_were_served()

    def test_an_unknown_branch_that_comes_and_goes_is_logged_once(self):
        self.hand_off_all()
        for branch in ("", "claude/middle", "", "claude/middle"):
            self.hubs["MIDDLE"].pr["headRefName"] = branch
            self.assertIsNone(self.round())
        self.assertEqual(len(self.events("github_candidate_branch_unverified")), 1)

    def test_an_issue_command_never_reaches_a_candidate_handed_off_just_before_it(self):
        for body, command in (("/deny", "reopen"), ("/approve", "approve"), ("/retry", "reopen")):
            with self.subTest(body):
                self.build()
                self.hand_off_all(middle_status="review")
                self.round()
                self.comment("MIDDLE", 80, body)
                self.once(command, lambda: self.handoff("MIDDLE", message="Second candidate"))
                self.assertIsNone(self.round())
                self.assertEqual((self.card("MIDDLE")["status"], self.card("MIDDLE")["next"]), ("review", "Second candidate"))
                self.assertIn("the card changed", self.posted[0][1])
                self.assertEqual(self.resumed, [])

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
        self.assertEqual(self.events("note"), [])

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
        self.refuse = {"MIDDLE": ("note",)}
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

        def refuse_exhaustion(command, name):
            if os.environ.get("CANDIDATE_CI_STATUS") == "failure":
                raise SystemExit("refused exhaustion")

        self.before_write = refuse_exhaustion
        for _ in range(3):
            self.assertIsNone(self.round())
        self.assert_other_cards_were_served(extra=["MIDDLE"])
        self.assert_refused_once("full-check-exhausted")
        self.assertEqual(len(self.events("candidate_full_check_exhausted")), 1)
        self.before_write = None
        self.round()
        self.assertEqual((self.card("MIDDLE")["status"], self.card("MIDDLE")["ci_status"]), ("in_progress", "failure"))

    def review(self, name, review_id, state, **fields):
        self.hubs[name].reviews.append({"id": review_id, "state": state, "body": "text", "user": {"login": "human"},
                                        "submitted_at": None if state == "PENDING" else self.clock(),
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
        """Not even when the round that drops it ends early because GitHub goes offline at a later card."""
        for new_sha in (False, True):
            for offline in (False, True):
                with self.subTest(new_sha=new_sha, offline=offline):
                    self.build()
                    self.hand_off_all(middle_status="review")
                    self.review("MIDDLE", 70, "CHANGES_REQUESTED")
                    self.refuse = {"MIDDLE": ("reopen",)}
                    self.round()
                    self.refuse = {}
                    if new_sha:
                        self.new_head()
                    self.handoff("MIDDLE")
                    if offline:
                        self.offline = lambda args: "/pulls/7/reviews" in args[1]
                    self.assertEqual(self.round(), "dial tcp: no such host" if offline else None)
                    self.assertEqual(self.bus_state()["processed_review_ids"], ["review:70"])
                    self.offline = None
                    self.assertIsNone(self.round(301))
                    self.assertEqual(self.card("MIDDLE")["status"], "review")
                    self.assertEqual(self.card("MIDDLE")["candidate_sha"], self.hubs["MIDDLE"].pr["headRefOid"])

    def test_reviews_of_a_pr_on_another_branch_wait_until_the_branch_is_right(self):
        kept = ("status", "candidate_sha", "candidate_generation", "candidate_branch", "reviewed_sha")
        applied = {"APPROVED": "integrating", "CHANGES_REQUESTED": "in_progress"}
        for status in ("review", "integrating"):
            for state in ("APPROVED", "CHANGES_REQUESTED", "COMMENTED"):
                for refuse in ({}, {"MIDDLE": ("note",)}):
                    with self.subTest(state, status=status, refuse=refuse):
                        self.build()
                        self.hand_off_all("codex2/middle", status)
                        self.review("MIDDLE", 70, state)
                        before = self.card("MIDDLE")
                        self.refuse = refuse
                        for _ in range(3):
                            self.assertIsNone(self.round())
                        self.refuse = {}
                        self.assertIsNone(self.round())
                        self.assert_other_cards_were_served()
                        self.assert_reason_on_card_and_logged_once(before["next"])
                        self.assertEqual([self.card("MIDDLE").get(key) for key in kept], [before.get(key) for key in kept])
                        self.assertEqual(self.bus_state()["processed_review_ids"], [])
                        # The PR is confirmed as this candidate's: now the review counts.
                        self.hubs["MIDDLE"].pr["headRefName"] = "codex2/middle"
                        self.assertIsNone(self.round())
                        self.assertEqual(self.card("MIDDLE")["status"], applied.get(state, status) if (
                            status == "review" or state != "APPROVED") else "integrating")

    def test_reviews_of_another_head_on_another_branch_are_not_applied(self):
        self.hand_off_all("codex2/middle")
        self.review("MIDDLE", 70, "CHANGES_REQUESTED")
        self.review("MIDDLE", 71, "COMMENTED")
        before = self.card("MIDDLE")
        self.new_head()
        for _ in range(2):
            self.assertIsNone(self.round())
        self.assertEqual(self.card("MIDDLE"), before)

    def test_a_verdict_counts_only_for_the_commit_it_was_given_on(self):
        for state, status in (("CHANGES_REQUESTED", "in_progress"), ("APPROVED", "integrating")):
            with self.subTest(state):
                self.build()
                self.hand_off_all(middle_status="review")
                before = self.card("MIDDLE")["candidate_sha"]
                self.new_head()
                self.review("MIDDLE", 70, state)
                for _ in range(3):
                    self.assertIsNone(self.round())
                self.assertEqual((self.card("MIDDLE")["status"], self.card("MIDDLE")["candidate_sha"]), ("review", before))
                self.assertEqual(len(self.events("github_review_of_another_commit")), 1)
                # That commit becomes the candidate, so its review is no longer about another one.
                self.handoff("MIDDLE")
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], status)

    def test_a_refused_change_request_withholds_the_full_check_and_the_merge(self):
        for green in (True, False):
            for release in ("retry", "new generation", "dismissed"):
                with self.subTest(green=green, release=release):
                    self.build()
                    if green:
                        self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
                    self.hand_off_all()
                    self.review("MIDDLE", 70, "CHANGES_REQUESTED")
                    self.refuse = {"MIDDLE": ("reopen",)}
                    for _ in range(3):
                        self.assertIsNone(self.round())
                    self.assert_other_cards_were_served()
                    self.assertEqual(self.card("MIDDLE")["status"], "integrating")
                    self.refuse = {}
                    if release == "new generation":
                        self.handoff("MIDDLE")
                        self.approve("MIDDLE")
                    elif release == "dismissed":
                        self.hubs["MIDDLE"].reviews[0]["state"] = "DISMISSED"
                    self.round()
                    self.round()
                    if release == "retry":
                        self.assertEqual(self.card("MIDDLE")["status"], "in_progress")
                        self.assert_other_cards_were_served()
                    else:
                        self.assertEqual(self.merged(), ["FIRST", "MIDDLE"] if green else ["FIRST"])
                        self.assertEqual(self.dispatched().count("MIDDLE"), 0 if green else 1)

    def test_a_refused_ci_record_does_not_merge_on_the_older_record(self):
        self.hand_off_all(middle_status="review")
        self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
        self.round()
        self.assertEqual(self.card("MIDDLE")["ci_status"], "success")
        self.approve("MIDDLE")
        self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
        self.refuse = {"MIDDLE": ("reconcile-candidate",)}
        for _ in range(3):
            self.assertIsNone(self.round())
        self.assert_other_cards_were_served()
        self.refuse = {}
        self.assertIsNone(self.round())
        self.assertEqual(self.merged(), ["FIRST", "MIDDLE"])

    def test_a_refused_invalidation_no_longer_holds_once_the_head_is_back(self):
        self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
        self.hand_off_all()
        head = self.hubs["MIDDLE"].pr["headRefOid"]
        self.new_head()
        self.refuse = {"MIDDLE": ("reconcile-candidate",)}
        self.round()
        self.assert_other_cards_were_served()
        self.refuse = {}
        self.hubs["MIDDLE"].pr["headRefOid"] = head
        self.assertIsNone(self.round())
        self.assertEqual(self.merged(), ["FIRST", "MIDDLE"])

    def without_branch(self, name):
        """The board as read by the bus, with this card's `candidate_branch` missing."""
        def load(config, _load=github_bus.load_status):
            status = _load(config)
            next(row for row in status["tasks"] if row["id"] == name).pop("candidate_branch", None)
            return status
        return mock.patch.object(github_bus, "load_status", side_effect=load)

    def test_an_unknown_branch_on_either_side_holds_only_its_own_card(self):
        for missing in ("board", "GitHub", "both"):
            for status in ("review", "integrating"):
                with self.subTest(missing, status=status):
                    self.build()
                    self.hubs["MIDDLE"].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))
                    self.hand_off_all(middle_status=status)
                    self.review("MIDDLE", 70, "CHANGES_REQUESTED")
                    before = self.card("MIDDLE")
                    if missing != "board":
                        self.hubs["MIDDLE"].pr["headRefName"] = ""
                    with self.without_branch("MIDDLE") if missing != "GitHub" else contextlib.nullcontext():
                        for _ in range(3):
                            self.assertIsNone(self.round())
                    self.assert_other_cards_were_served()
                    self.assertEqual(self.card("MIDDLE"), before)
                    self.assertEqual(len(self.events("github_candidate_branch_unverified")), 1)
                    # Known and equal again.
                    self.hubs["MIDDLE"].pr["headRefName"] = "claude/middle"
                    self.hubs["MIDDLE"].reviews.clear()
                    self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE")["ci_status"], "success")

    def test_a_pr_branch_that_disappears_does_not_count_as_corrected(self):
        self.hand_off_all("codex2/middle")
        self.round()
        noted = self.card("MIDDLE")
        hub = self.hubs["MIDDLE"]
        for state in ("OPEN", "CLOSED"):
            hub.pr.update(headRefName="", state=state)
            for _ in range(2):
                self.assertIsNone(self.round())
            self.assertEqual(self.card("MIDDLE"), noted)
        hub.pr.update(headRefName="claude/middle", state="OPEN")
        self.assertIsNone(self.round())
        self.assertEqual(self.card("MIDDLE"), noted)
        self.assert_reason_on_card_and_logged_once()

    def comment(self, name, comment_id, body, **fields):
        state = self.bus_state()
        state["tasks"][name]["ops_issue"] = {"number": self.hubs[name].number, "state": "closed"}
        (self.root / "bus.json").write_text(json.dumps(state))
        self.hubs[name].comments.append({"id": comment_id, "body": body, "user": {"login": "human"},
                                         "updated_at": self.clock(), **fields})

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
                self.assertIn(f"refused {command}", self.posted[0][1])
                self.assertEqual(sorted(self.bus_state()["processed_comment_ids"]), ["issue:80", "issue:81"])
                self.assert_refused_once(body)
                self.assertEqual(self.resumed, [])

    def test_an_internal_error_stays_on_this_host(self):
        errors = (OSError(13, "Permission denied", "/home/operator/ai-status.json"), KeyError("internal_field"),
                  SystemExit("Cannot read /home/operator/approvals.json"))
        for error in errors:
            with self.subTest(repr(error)):
                self.build()
                self.hand_off_all(middle_status="review")
                self.round()
                self.comment("MIDDLE", 80, "/approve")
                self.refuse = {"MIDDLE": ("approve",), "error": error}
                self.assertIsNone(self.round())
                (_, reply), = self.posted
                self.assertIn("`/approve` was not applied to `MIDDLE`", reply)
                for private in ("operator", "Error", "internal_field"):
                    self.assertNotIn(private, reply)
                self.assertIn(str(error), self.events("github_board_update_refused")[0]["message"])

    def test_a_reply_that_finds_github_offline_is_sent_later_without_the_command(self):
        for refused in (False, True):
            with self.subTest(refused=refused):
                self.build()
                self.hand_off_all(middle_status="review")
                self.round()
                self.comment("MIDDLE", 80, "/approve")
                self.refuse = {"MIDDLE": ("approve",)} if refused else {}
                self.offline = lambda args: args[:2] == ["issue", "comment"]
                self.assertIn("no such host", self.round())
                self.assertEqual(self.posted, [])
                self.offline, self.refuse = None, {}
                # A repeated `/approve` on an integrating card would reopen it.
                for _ in range(2):
                    self.assertIsNone(self.round(301))
                self.assertEqual(self.card("MIDDLE")["status"], "review" if refused else "integrating")
                (number, reply), = self.posted
                self.assertEqual(number, 6)
                self.assertIn("refused approve" if refused else "Applied `/approve`", reply)
                self.assertEqual(self.bus_state()["pending_replies"], [])

    def test_a_reply_github_took_before_failing_is_not_posted_twice(self):
        """It timed out or answered 502; the card is still open or was finished before the next round."""
        errors = (github_bus.GitHubBusOffline("timed out"), github_bus.GitHubBusError("HTTP 502"))
        for error, done in itertools.product(errors, (False, True)):
            timed_out = isinstance(error, github_bus.GitHubBusOffline)
            with self.subTest(timed_out=timed_out, done=done):
                self.build()
                self.hand_off_all(middle_status="review")
                self.round()
                self.comment("MIDDLE", 80, "/status")
                self.comment("MIDDLE", 81, "/status")
                comments = self.hubs["MIDDLE"].comments

                def take_and_fail(_repo, _number, body):
                    comments.append({"id": 100 + len(comments), "body": body, "user": {"login": "bot"}})
                    raise error

                with mock.patch.object(github_bus, "post_issue_comment", side_effect=take_and_fail):
                    self.round()
                if done:
                    self.edit("MIDDLE", status="done")
                for _ in range(2):
                    self.assertIsNone(self.round(301))
                self.assertEqual(self.bus_state()["pending_replies"], [])
                bodies = [comment["body"] for comment in comments[2:]] + [body for _, body in self.posted]
                # The timeout ended the round before the second command, which was read by then.
                self.assertEqual([sum(f"reply-to issue:{key} " in body for body in bodies) for key in (80, 81)], [1, 1])

    def test_a_finished_cards_reply_is_given_up_when_its_issue_cannot_be_read(self):
        self.hand_off_all(middle_status="review")
        self.round()
        self.comment("MIDDLE", 80, "/status")
        self.offline = lambda args: args[:2] == ["issue", "comment"]
        self.round()
        self.offline = None
        self.edit("MIDDLE", status="done")
        read = github_bus.gh_json

        def gone(args):
            if "/issues/6/comments" in args[1]:
                raise github_bus.GitHubBusError("HTTP 410: This issue was deleted")
            return read(args)

        with mock.patch.object(github_bus, "gh_json", side_effect=gone):
            for _ in range(github_bus.MAX_REPLY_ATTEMPTS + 1):
                self.assertIsNone(self.round(301))
        self.assertEqual((self.posted, self.bus_state()["pending_replies"]), ([], []))
        self.assertEqual(len(self.events("github_reply_dropped")), 1)

    def test_a_reply_github_keeps_refusing_is_given_up_without_stopping_a_round(self):
        self.hand_off_all(middle_status="review")
        self.round()
        self.comment("MIDDLE", 80, "/status")
        with mock.patch.object(github_bus, "post_issue_comment", side_effect=github_bus.GitHubBusError("HTTP 403: locked")) as post:
            for attempts in (1, 2, 3, 4, 5, 5, 5):
                self.assertIsNone(self.round())
                self.assertEqual(post.call_count, attempts)
        self.assertEqual(post.call_count, github_bus.MAX_REPLY_ATTEMPTS)
        self.assertEqual(self.bus_state()["pending_replies"], [])
        self.assertEqual([len(self.events(kind)) for kind in ("github_reply_failed", "github_reply_dropped")], [1, 1])

    def test_a_waiting_reply_is_sent_after_its_card_is_done(self):
        self.hand_off_all(middle_status="review")
        self.round()
        self.comment("MIDDLE", 80, "/status")
        self.offline = lambda args: args[:2] == ["issue", "comment"]
        self.round()
        self.offline = None
        self.edit("MIDDLE", status="done")
        self.assertIsNone(self.round(301))
        self.assertEqual([number for number, _ in self.posted], [6])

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

    def green(self, name="MIDDLE"):
        self.hubs[name].add_run("workflow_dispatch", dict.fromkeys(FULL, "success"))

    def rebind(self, suffix=""):
        """The board's own way to name another PR for the same candidate and generation."""
        old = self.hubs["MIDDLE"]
        old.pr["state"] = "CLOSED"
        old.runs[:] = [run for run in old.runs if run["pull_requests"] != [{"number": old.number}]]
        self.hubs["OLD"] = old
        self.hubs["MIDDLE"] = CardPR(8, old.pr["headRefOid"], old.pr["headRefName"], old)
        self.hubs["MIDDLE"].quick_run()
        self.bind(8, suffix)

    def rebind_back(self):
        """After `rebind`: the card names PR #6 again, which is `OLD` here, and everything is green on it."""
        old = self.hubs["OLD"]
        old.pr["state"], self.hubs["MIDDLE"].pr["state"] = "OPEN", "CLOSED"
        old.runs[:] = [run for run in old.runs if run["pull_requests"] != [{"number": 8}]]
        self.bind(6)
        old.quick_run()
        self.green("OLD")

    def bind(self, number, suffix="", link=None):
        before = self.card("MIDDLE")["candidate_generation"]
        self.call("MIDDLE", "reconcile-candidate", "new PR", actor="Supervisor",
                  PR_URL=link or f"https://github.com/{FakeGitHub.REPO}/pull/{number}{suffix}")
        self.assertEqual(self.card("MIDDLE")["candidate_generation"], before)

    def unbound(self):
        """MIDDLE's handoff named no PR; the bus finds #6 by its branch and never writes it to the board."""
        self.edit("MIDDLE", pr_url="")
        self.config["github_bus"]["candidate_reconcile_enabled"] = False
        found = {**self.hubs["MIDDLE"].pr, "number": 6}
        for name, value in (("find_existing_pr", found), ("branch_has_diff", True), ("build_template_body", "body")):
            self.enterContext(mock.patch.object(github_bus, name, return_value=value))
        self.enterContext(mock.patch.object(github_bus, "sync_optional_pr_metadata"))

    def test_a_review_never_applies_once_the_card_names_another_pr(self):
        commands = {"CHANGES_REQUESTED": "reopen", "APPROVED": "approve", "COMMENTED": "note"}
        for (state, command), bound in itertools.product(commands.items(), (True, False)):
            with self.subTest(state, bound=bound):
                self.build()
                self.hand_off_all(middle_status="review")
                if not bound:
                    self.unbound()
                self.review("MIDDLE", 70, state)
                before = self.card("MIDDLE")
                done = self.once(command, self.rebind)
                for _ in range(3):
                    self.assertIsNone(self.round())
                    card = self.card("MIDDLE")
                    self.assertEqual((card["status"], card["candidate_sha"], card["candidate_generation"], card["pr_url"]),
                                     ("review", before["candidate_sha"], before["candidate_generation"],
                                      self.hubs["MIDDLE"].pr["url"]))
                    self.assertNotIn("reviewed_sha", card)
                self.assertTrue(done)
                self.assertEqual(self.events("note", "reopen"), [])
                self.review("MIDDLE", 71, "CHANGES_REQUESTED")
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], "in_progress")

    def test_a_review_still_applies_when_the_card_was_just_bound_to_that_same_pr(self):
        for state, command in (("CHANGES_REQUESTED", "reopen"), ("APPROVED", "approve")):
            with self.subTest(state):
                self.build()
                self.hand_off_all(middle_status="review")
                self.unbound()
                self.review("MIDDLE", 70, state)
                done = self.once(command, lambda: self.bind(6))
                self.assertIsNone(self.round())
                self.assertTrue(done)
                self.assertEqual(self.card("MIDDLE")["status"], self.REVIEW_RESULTS[state])
                self.assertEqual(self.events("github_review_not_applied"), [])

    def test_no_other_write_decided_on_the_previous_pr_reaches_the_card(self):
        """CI evidence, a moved head, the branch reason and an issue command."""
        for case in ("evidence", "head", "reason", "command"):
            with self.subTest(case):
                self.build()
                self.hand_off_all("codex2/middle" if case == "reason" else None,
                                  "review" if case == "command" else "integrating")
                command = {"reason": "note", "command": "approve"}.get(case, "reconcile-candidate")
                if case == "command":
                    self.assertIsNone(self.round())
                    self.comment("MIDDLE", 80, "/approve")
                before, head = self.card("MIDDLE"), self.hubs["MIDDLE"].pr["headRefOid"]
                if case == "head":
                    self.hubs["MIDDLE"].pr["headRefOid"] = self.commit()

                def rebind():
                    self.hubs["MIDDLE"].pr["headRefOid"] = head
                    self.rebind()
                    if case == "reason":
                        self.hubs["MIDDLE"].pr["headRefName"] = "codex2/middle"

                done = self.once(command, rebind)
                self.assertIsNone(self.round())
                self.assertTrue(done)
                card = self.card("MIDDLE")
                self.assertEqual((card["status"], card["pr_url"], card["candidate_sha"], card.get("reviewed_sha")),
                                 (before["status"], self.hubs["MIDDLE"].pr["url"], head, before.get("reviewed_sha")))
                self.assertNotIn("PR #6 is on branch", card["next"])
                refused = [row["operation"] for row in self.events("github_board_update_refused")]
                self.assertEqual(refused, ["/approve"] if case == "command" else [])

    def test_reviews_read_from_the_previous_pr_do_not_release_the_new_one(self):
        """The card names another PR after its reviews were read, just before the check, or during the premerge test."""
        for green, moment in itertools.product((True, False), ("reviews", "last look", "premerge")):
            if moment == "premerge" and not green:
                continue
            with self.subTest(green=green, moment=moment):
                self.build()
                if green:
                    self.green()
                self.hand_off_all()
                done, looks = [], []

                def switch():
                    if not done:
                        done.append(True)
                        self.rebind()
                        self.review("MIDDLE", 71, "CHANGES_REQUESTED")

                def watch(args):
                    if moment == "reviews" and "/pulls/7/reviews" in args[1]:
                        switch()
                    return False

                def check(repo, observation, _check=github_bus.candidate_check_status):
                    # Two looks reconcile; the third is the last one before the check or the merge.
                    if observation["url"].endswith("/6"):
                        looks.append(True)
                        if moment == "last look" and len(looks) == 3:
                            switch()
                    return _check(repo, observation)

                def premerge(_config, sha):
                    if moment == "premerge" and sha == self.hubs["MIDDLE"].pr["headRefOid"]:
                        switch()
                    return True, "suite passed"

                self.offline = watch
                with (mock.patch.object(github_bus, "candidate_check_status", side_effect=check),
                      mock.patch.object(github_bus, "integrates_cleanly_with_dev", side_effect=premerge)):
                    self.assertIsNone(self.round())
                    self.assertTrue(done)
                    self.assert_middle_waits(status="integrating", pr_url=self.hubs["MIDDLE"].pr["url"])
                    self.assertIsNone(self.round())
                self.assert_middle_waits("review:71", status="in_progress")

    def test_a_new_pr_without_objections_is_released_after_its_own_reviews_were_read(self):
        for green in (True, False):
            with self.subTest(green=green):
                self.build()
                if green:
                    self.green()
                self.hand_off_all()

                def watch(args):
                    if "/pulls/7/reviews" in args[1] and "OLD" not in self.hubs:
                        self.rebind()
                    return False

                self.offline = watch
                self.assertIsNone(self.round())
                self.assert_other_cards_were_served()
                self.assertIsNone(self.round())
                self.assertEqual(self.merged(), ["FIRST", "MIDDLE"] if green else ["FIRST"])
                self.assertEqual(self.dispatched().count("MIDDLE"), 0 if green else 1)

    def test_a_change_request_on_a_later_page_comes_before_the_check_and_the_merge(self):
        for green in (True, False):
            with self.subTest(green=green):
                self.build()
                if green:
                    self.green()
                self.hand_off_all()
                for review_id in range(100, 200):
                    self.review("MIDDLE", review_id, "DISMISSED")
                self.review("MIDDLE", 200, "CHANGES_REQUESTED")
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], "in_progress")
                self.assert_other_cards_were_served()

    def test_reviews_that_were_not_read_completely_release_nothing(self):
        for green, answer in itertools.product((True, False), ("next page fails", {"message": "Bad"}, [[], {"message": "Bad"}], [])):
            with self.subTest(green=green, answer=answer):
                self.build()
                if green:
                    self.green()
                self.hand_off_all()
                self.review("MIDDLE", 70, "CHANGES_REQUESTED")
                read = github_bus.gh_json

                def incomplete(args):
                    if "/pulls/6/reviews" not in args[1]:
                        return read(args)
                    if isinstance(answer, str):
                        raise github_bus.GitHubBusError("HTTP 502 on page 2")
                    return answer

                with mock.patch.object(github_bus, "gh_json", side_effect=incomplete):
                    for _ in range(2):
                        error = self.round(301)
                        self.assertNotIn("MIDDLE", self.merged() + self.dispatched())
                        self.assertEqual(self.card("MIDDLE")["status"], "integrating")
                        self.assertEqual(self.bus_state()["processed_review_ids"], [])
                        if isinstance(answer, str):
                            self.assertIn("HTTP 502 on page 2", error)
                        else:
                            self.assert_other_cards_were_served()
                self.assertIsNone(self.round(301))
                self.assert_middle_waits("review:70", status="in_progress")

    def test_a_pending_review_counts_once_it_is_submitted(self):
        for green in (True, False):
            with self.subTest(green=green):
                self.build()
                if green:
                    self.green()
                self.hand_off_all(middle_status="review")
                self.review("MIDDLE", 70, "PENDING")
                self.assertIsNone(self.round())
                self.assertEqual(self.bus_state()["processed_review_ids"], [])
                self.approve("MIDDLE")
                self.hubs["MIDDLE"].reviews[0]["state"] = "CHANGES_REQUESTED"
                self.assertIsNone(self.round())
                self.assert_middle_waits("review:70", status="in_progress")

    def test_a_used_review_stays_used_after_the_shared_list_dropped_it(self):
        """Also one that only the shared list knows, as written by the version before this one."""
        for state, known in itertools.product(("APPROVED", "CHANGES_REQUESTED", "COMMENTED"), ("card", "shared list")):
            with self.subTest(state, known=known):
                self.build()
                self.hand_off_all(middle_status="review")
                self.review("MIDDLE", 70, state)
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], self.REVIEW_RESULTS[state])
                if known == "shared list":
                    saved = self.bus_state()
                    saved["tasks"]["MIDDLE"].pop("handled", None)
                    (self.root / "bus.json").write_text(json.dumps(saved))
                    self.handoff("MIDDLE")
                    self.assertIsNone(self.round())
                if self.card("MIDDLE")["status"] != "in_progress":
                    self.call("MIDDLE", "reopen", "Another look", actor="Codex2")
                with mock.patch.object(github_bus, "MAX_PROCESSED_IDS", 3):
                    for review_id in range(100, 104):
                        self.review("LAST", review_id, "DISMISSED")
                    self.assertIsNone(self.round())
                    self.assertNotIn("review:70", self.bus_state()["processed_review_ids"])
                    self.handoff("MIDDLE", message="Second candidate")
                    for _ in range(2):
                        self.assertIsNone(self.round())
                        card = self.card("MIDDLE")
                        self.assertEqual((card["status"], card["next"].startswith("GitHub PR")), ("review", False))
                    self.review("MIDDLE", 71, state)
                    self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE")["status"], self.REVIEW_RESULTS[state])
                    self.assertIn("review:71", self.bus_state()["processed_review_ids"])

    def test_a_used_issue_command_stays_used_after_the_shared_list_dropped_it(self):
        self.hand_off_all(middle_status="review")
        self.round()
        self.comment("MIDDLE", 80, "/approve")
        self.assertIsNone(self.round())
        self.assertEqual(self.card("MIDDLE")["status"], "integrating")
        with mock.patch.object(github_bus, "MAX_PROCESSED_IDS", 3):
            for comment_id in range(100, 104):
                self.hubs["MIDDLE"].comments.append({"id": comment_id, "body": "Thanks", "user": {"login": "human"}})
            for _ in range(3):
                self.assertIsNone(self.round())
        self.assertNotIn("issue:80", self.bus_state()["processed_comment_ids"])
        self.assertEqual(self.card("MIDDLE")["status"], "integrating")
        self.assertEqual(len(self.posted), 1)

    def failing_save(self, times):
        """The board's save fails after its log line was written, for MIDDLE's first `times` branch reasons."""
        path = Path(self.config["paths"]["status_file"]).resolve().parent
        module = github_bus._load_task_board_module(path, github_bus.TASK_BOARD_SCRIPT)
        write, failed = module.write_current_work, []

        def save(state, logs):
            card = next(row for row in state["tasks"] if row["id"] == "MIDDLE")
            if "is on branch" in card["next"] and len(failed) < times:
                failed.append(True)
                raise OSError(28, "No space left on device")
            return write(state, logs)

        self.enterContext(mock.patch.object(module, "write_current_work", side_effect=save))
        return failed

    def test_a_rolled_back_reason_is_put_on_the_card_later_without_a_second_log_line(self):
        for times, offline in ((1, False), (4, False), (1, True)):
            with self.subTest(times=times, offline=offline):
                self.build()
                self.hand_off_all("codex2/middle")
                failed = self.failing_save(times)
                if offline:
                    self.offline = lambda args: "/pulls/7/reviews" in args[1]
                    self.round()
                    self.offline = None
                for _ in range(5):
                    self.assertIsNone(self.round(301))
                self.assertEqual(len(failed), times)
                self.assert_reason_on_card_and_logged_once("Reviewed this SHA")
                self.assertEqual(len(self.events("note")), 1)
                self.assert_refused_once("note-branch-mismatch")
                self.assert_other_cards_were_served()
                # A later loss of the reason is a new event and is logged as such.
                self.call("MIDDLE", "note", "Fresh finding", actor="Codex2")
                self.assertIsNone(self.round())
                self.assert_reason_on_card_and_logged_once("Fresh finding")
                self.assertEqual(len(self.events("note")), 3)

    def test_a_reply_is_looked_up_on_every_page_before_it_is_posted_again(self):
        for done, taken in itertools.product((False, True), (True, False)):
            with self.subTest(done=done, taken=taken):
                self.build()
                self.hand_off_all(middle_status="review")
                self.round()
                self.comment("MIDDLE", 80, "/status")
                comments = self.hubs["MIDDLE"].comments
                for comment_id in range(100, 199):
                    comments.append({"id": comment_id, "body": "Thanks", "user": {"login": "human"}})

                def fail(_repo, _number, body):
                    if taken:
                        comments.append({"id": 200, "body": body, "user": {"login": "bot"}})
                    raise github_bus.GitHubBusOffline("timed out")

                with mock.patch.object(github_bus, "post_issue_comment", side_effect=fail):
                    self.round()
                if done:
                    self.edit("MIDDLE", status="done")
                # An answer that is not a complete list proves nothing, so nothing is posted on it.
                read = github_bus.gh_json
                partial = lambda args: [comments[:100], None] if "/issues/6/comments" in args[1] else read(args)
                with mock.patch.object(github_bus, "gh_json", side_effect=partial):
                    self.assertIsNone(self.round(301))
                self.assertEqual((self.posted, len(self.bus_state()["pending_replies"])), ([], 1))
                for _ in range(2):
                    self.assertIsNone(self.round(301))
                self.assertEqual([number for number, _ in self.posted], [] if taken else [6])
                self.assertEqual(self.bus_state()["pending_replies"], [])

    def test_a_branch_seen_wrong_only_at_the_last_look_is_said_in_that_round(self):
        for green in (True, False):
            with self.subTest(green=green):
                self.build()
                if green:
                    self.green()
                self.hand_off_all()
                hub, seen = self.hubs["MIDDLE"], []

                def view(args):
                    if args[:3] == ["pr", "view", "6"]:
                        seen.append(args)
                        if len(seen) == 4:
                            hub.pr["headRefName"] = "other/middle"
                    return False

                self.offline = view
                for _ in range(3):
                    self.assertIsNone(self.round())
                    self.assert_other_cards_were_served()
                    self.assertEqual(self.card("MIDDLE")["next"].count("PR #6 is on branch other/middle"), 1)
                    self.assertEqual(len(self.events("note")), 1)
                hub.pr["headRefName"] = "claude/middle"
                self.assertIsNone(self.round())
                self.assertEqual(self.merged(), ["FIRST", "MIDDLE"] if green else ["FIRST"])
                self.assertEqual(self.dispatched().count("MIDDLE"), 0 if green else 1)

    def test_an_approval_the_card_no_longer_takes_keeps_its_text(self):
        self.hand_off_all(middle_status="review")
        self.review("MIDDLE", 70, "CHANGES_REQUESTED", body="First finding")
        self.review("MIDDLE", 71, "APPROVED", body="second details")
        for _ in range(2):
            self.assertIsNone(self.round())
        self.assertEqual(self.card("MIDDLE")["status"], "in_progress")
        message, = [row["message"] for row in self.events("github_review_not_applied")]
        for part in ("APPROVED", "@human", "second details"):
            self.assertIn(part, message)
        # Nor does the card show the text of an approval it does take.
        self.handoff("MIDDLE")
        self.now += timedelta(seconds=5)
        self.review("MIDDLE", 72, "APPROVED", body="third details")
        self.assertIsNone(self.round())
        self.assertEqual(self.card("MIDDLE")["status"], "integrating")
        self.assertIn("third details", self.events("github_candidate_approved")[0]["message"])

    LINK_ENDINGS = ("#issuecomment-567", "/", "/files", "?notification=1")

    def test_a_link_to_a_place_inside_the_new_pr_names_that_pr(self):
        """A longer link is not an empty one: what was read on #6 stays off a card that names #8."""
        commands = {"CHANGES_REQUESTED": "reopen", "APPROVED": "approve", "COMMENTED": "note"}
        for (state, command), bound, ending in itertools.product(commands.items(), (True, False), self.LINK_ENDINGS):
            with self.subTest(state, bound=bound, ending=ending):
                self.build()
                self.hand_off_all(middle_status="review")
                if not bound:
                    self.unbound()
                self.review("MIDDLE", 70, state)
                before = self.card("MIDDLE")
                done = self.once(command, lambda: self.rebind(ending))
                for _ in range(3):
                    self.assertIsNone(self.round())
                    card = self.card("MIDDLE")
                    self.assertEqual([card.get(key) for key in ("status", "candidate_sha", "candidate_generation", "reviewed_sha")],
                                     ["review", before["candidate_sha"], before["candidate_generation"], None])
                    self.assertIn("/pull/8", card["pr_url"])
                self.assertTrue(done)
                self.assertEqual(self.events("note", "reopen"), [])
                self.review("MIDDLE", 71, "CHANGES_REQUESTED")
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], "in_progress")

    def test_a_card_moved_to_a_place_inside_the_new_pr_never_returns_to_the_old_one(self):
        for green, ending in itertools.product((True, False), self.LINK_ENDINGS):
            with self.subTest(green=green, ending=ending):
                self.build()
                if green:
                    self.green()
                self.hand_off_all()

                def watch(args):
                    if "/pulls/7/reviews" in args[1] and "OLD" not in self.hubs:
                        self.rebind(ending)
                        self.review("MIDDLE", 71, "CHANGES_REQUESTED")
                    return False

                self.offline = watch
                self.assertIsNone(self.round())
                self.assert_middle_waits(status="integrating", pr_url=self.hubs["MIDDLE"].pr["url"])
                self.assertNotEqual(self.card("MIDDLE").get("ci_status"), "closed")
                self.assertIsNone(self.round())
                self.assert_middle_waits("review:71", status="in_progress")

    UNCLEAR_LINKS = ("https://github.com/other/project/pull/6", "https://github.com/example/project/pull/6x",
                     "https://github.com/example/project/issues/6", "PR 6")

    def test_a_link_that_names_no_pr_of_this_repository_holds_only_its_own_card(self):
        for (status, state), green, link in itertools.product(
                (("review", "APPROVED"), ("review", "CHANGES_REQUESTED"), ("integrating", "CHANGES_REQUESTED")),
                (True, False), self.UNCLEAR_LINKS):
            with self.subTest(status=status, state=state, green=green, link=link):
                self.build()
                if green:
                    self.green()
                self.hand_off_all(middle_status=status)
                self.assertIsNone(self.round()) if status == "review" else None
                self.bind(0, link=link)
                self.review("MIDDLE", 70, state)
                before = self.card("MIDDLE")
                for _ in range(3):
                    self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE"), before)
                self.assert_other_cards_were_served()
                held, = self.events("github_candidate_pr_link_unclear")
                self.assertEqual(held["task_id"], "MIDDLE")
                self.assertIn(link, held["message"])
                self.comment("MIDDLE", 80, "/approve")
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE"), before)
                self.assertIn("was not applied", self.posted[0][1])
                self.bind(6)
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], self.REVIEW_RESULTS[state])

    def test_a_refused_change_request_of_the_previous_pr_does_not_hold_the_new_one(self):
        for green in (True, False):
            with self.subTest(green=green):
                self.build()
                if green:
                    self.green()
                self.hand_off_all()
                self.review("MIDDLE", 70, "CHANGES_REQUESTED")
                self.refuse = {"MIDDLE": ("reopen",)}
                for _ in range(2):
                    self.assertIsNone(self.round())
                    self.assert_other_cards_were_served()
                self.refuse = {}
                self.hubs["MIDDLE"].reviews[0]["state"] = "DISMISSED"
                self.rebind()
                for _ in range(2):
                    self.assertIsNone(self.round())
                self.assertEqual(self.merged(), ["FIRST", "MIDDLE"] if green else ["FIRST"])
                self.assertEqual(self.dispatched().count("MIDDLE"), 0 if green else 1)

    def test_a_refused_change_request_still_holds_the_new_pr_that_has_its_own(self):
        for green in (True, False):
            with self.subTest(green=green):
                self.build()
                if green:
                    self.green()
                self.hand_off_all()
                self.review("MIDDLE", 70, "CHANGES_REQUESTED")
                self.refuse = {"MIDDLE": ("reopen",)}
                self.assertIsNone(self.round())
                self.rebind()
                self.review("MIDDLE", 71, "CHANGES_REQUESTED")
                for _ in range(2):
                    self.assertIsNone(self.round())
                    self.assert_other_cards_were_served()
                    self.assertEqual(self.card("MIDDLE")["status"], "integrating")
                self.refuse = {}
                self.assertIsNone(self.round())
                self.assert_middle_waits("review:71", status="in_progress")

    COMMANDS_ON_A_CANDIDATE = (("/approve", "review"), ("/approve", "integrating"), ("/deny", "review"),
                               ("/retry", "review"), ("/retry", "integrating"))

    def test_a_command_never_changes_a_candidate_whose_pr_is_on_another_branch(self):
        """From the issue of the card itself, from another card's, and when the branch is wrong only now."""
        for (body, status), moment in itertools.product(self.COMMANDS_ON_A_CANDIDATE, ("own", "other", "late", "unknown")):
            with self.subTest(body=body, status=status, moment=moment):
                self.build()
                self.hand_off_all("codex2/middle" if moment in ("own", "other") else None, status)
                self.assertIsNone(self.round())
                hub = self.hubs["MIDDLE"]
                if moment == "other":
                    self.comment("LAST", 80, f"{body} middle")
                else:
                    self.comment("MIDDLE", 80, body)

                def late(args):
                    if moment in ("late", "unknown") and f"/issues/{hub.number}/comments" in args[1]:
                        hub.pr["headRefName"] = "other/middle" if moment == "late" else None
                    return False

                self.offline = late
                kept = ("status", "candidate_sha", "candidate_generation", "candidate_branch", "candidate_review_handoff",
                        "reviewed_sha", "pr_url")
                before = [self.card("MIDDLE").get(key) for key in kept]
                self.assertIsNone(self.round())
                self.assertEqual([self.card("MIDDLE").get(key) for key in kept], before)
                self.assertEqual((before[0], bool(before[5])), (status, status == "integrating"))
                (_, reply), = self.posted
                self.assertIn(f"`{body}{' middle' if moment == 'other' else ''}` was not applied to `MIDDLE`", reply)
                self.assertIn("PR #6", reply)
                self.assertEqual(self.resumed, [])
                if moment == "late":
                    # Said in this very round, although both reconciles were over.
                    self.assertEqual(self.card("MIDDLE")["next"].count("PR #6 is on branch other/middle"), 1)
                    self.assertEqual(len(self.events("note")), 1)
                for _ in range(2):
                    self.assertIsNone(self.round())
                self.assertEqual(len(self.posted), 1)
                self.assertEqual(len(self.events("note")), 0 if moment == "unknown" else 1)
                if moment == "late":
                    self.assertEqual(self.card("MIDDLE")["next"].count("PR #6 is on branch other/middle"), 1)
                self.assert_other_cards_were_served(self.dispatched()[:-1])

    def test_two_commands_that_find_the_branch_wrong_log_the_reason_once(self):
        self.hand_off_all(middle_status="review")
        self.assertIsNone(self.round())
        self.comment("MIDDLE", 80, "/approve")
        self.comment("MIDDLE", 81, "/deny")

        def late(args):
            if "/issues/6/comments" in args[1]:
                self.hubs["MIDDLE"].pr["headRefName"] = "other/middle"
            return False

        self.offline = late
        for _ in range(2):
            self.assertIsNone(self.round())
            self.assertEqual((len(self.posted), len(self.events("note"))), (2, 1))
            self.assertEqual(self.card("MIDDLE")["next"].count("PR #6 is on branch other/middle"), 1)

    def test_a_command_on_another_head_does_not_blame_the_branch(self):
        self.hand_off_all(middle_status="review")
        self.assertIsNone(self.round())
        self.comment("MIDDLE", 80, "/approve")

        def late(args):
            if "/issues/6/comments" in args[1]:
                self.hubs["MIDDLE"].pr.update(headRefName="other/middle", headRefOid="d" * 40)
            return False

        self.offline = late
        self.assertIsNone(self.round())
        self.assertIn("was not applied", self.posted[0][1])
        self.assertEqual((self.card("MIDDLE")["status"], self.events("note")), ("review", []))

    def offline_after_reading(self, name):
        """GitHub is lost as soon as the comments of this card's issue were read."""
        read = []

        def offline(args):
            lost = bool(read) and args[:3] == ["pr", "view", "6"]
            read.extend([True] * (f"/issues/{self.hubs[name].number}/comments" in args[1]))
            return lost

        self.offline = offline

    def test_a_command_read_before_an_outage_never_reaches_a_later_handoff(self):
        """Sent on the card's own issue or on another card's, and the card changed before GitHub was back."""
        for body, status, sent_on, change in self.COMMAND_CASES:
            if not change:
                continue
            with self.subTest(body=body, status=status, sent_on=sent_on, change=change):
                self.build()
                self.hand_off_all(middle_status=status)
                self.assertIsNone(self.round())
                self.comment(sent_on, 80, body if sent_on == "MIDDLE" else f"{body} middle")
                self.offline_after_reading(sent_on)
                self.assertIn("no such host", self.round())
                self.assertEqual((self.posted, self.card("MIDDLE")["status"]), ([], status))
                self.offline = None
                self.change_middle(change)
                self.green()
                kept = ("status", "candidate_sha", "candidate_generation", "reviewed_sha")
                before = [self.card("MIDDLE").get(key) for key in kept]
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                for _ in range(3):
                    self.assertIsNone(self.round(301))
                    self.assertEqual([self.card("MIDDLE").get(key) for key in kept], before)
                (_, reply), = self.posted
                self.assertIn("was not applied to `MIDDLE`: the card changed", reply)
                self.assertEqual((self.resumed, self.bus_state()["waiting_commands"]), ([], []))
                # The next command is about the card as it is now.
                self.comment(sent_on, 81, "/retry" if sent_on == "MIDDLE" else "/retry middle")
                self.assertIsNone(self.round())
                self.assertEqual((self.card("MIDDLE")["status"], self.resumed), ("in_progress", ["MIDDLE"]))

    def test_a_command_outlives_any_outage_and_is_applied_and_answered_once(self):
        """GitHub is lost after the command was read; its answer to `since` no longer holds the comment by then."""
        for (body, status), sent_on, unbound in itertools.product(
                self.COMMANDS_ON_A_CANDIDATE, ("MIDDLE", "LAST"), (False, True)):
            with self.subTest(body=body, status=status, sent_on=sent_on, unbound=unbound):
                self.build()
                self.hand_off_all(middle_status=status)
                if unbound:
                    self.unbound()
                self.assertIsNone(self.round())
                self.comment(sent_on, 80, body if sent_on == "MIDDLE" else f"{body} middle")
                self.offline_after_reading(sent_on)
                for seconds in (31, 301, 301, 301):
                    self.assertIn("no such host", self.round(seconds))
                self.assertEqual((self.posted, self.card("MIDDLE")["status"]), ([], status))
                self.offline = None
                for _ in range(3):
                    self.assertIsNone(self.round(301))
                applied = "integrating" if (body, status) == ("/approve", "review") else "in_progress"
                self.assertEqual(self.card("MIDDLE")["status"], applied)
                self.assertEqual(self.resumed, ["MIDDLE"] if body == "/retry" else [])
                (_, reply), = self.posted
                self.assertNotIn("not applied", reply)
                self.assertEqual(len(self.events("github_issue_command_applied")), 1)

    def test_a_command_written_during_an_outage_is_read_after_it(self):
        """It counts, unless the candidate it would change was handed off only after it was written."""
        for handed_off_later in (False, True):
            with self.subTest(handed_off_later=handed_off_later):
                self.build()
                self.hand_off_all(middle_status="review")
                self.assertIsNone(self.round())
                self.offline = lambda args: args[:3] == ["pr", "view", "6"]
                self.assertIn("no such host", self.round())
                self.comment("MIDDLE", 80, "/approve")
                self.comment("LAST", 81, "/status")
                for _ in range(4):
                    self.assertIn("no such host", self.round(301))
                if handed_off_later:
                    self.new_head()
                    self.handoff("MIDDLE")
                self.offline = None
                for _ in range(2):
                    self.assertIsNone(self.round(301))
                self.assertEqual([number for number, _ in self.posted], [6, 7])
                self.assertEqual(self.card("MIDDLE")["status"], "review" if handed_off_later else "integrating")
                self.assertEqual("not handed off before the command was written" in self.posted[0][1], handed_off_later)
                self.comment("MIDDLE", 82, "/approve")
                self.assertIsNone(self.round())
                # On the approved card a second one resumes work, as ever.
                self.assertEqual(self.card("MIDDLE")["status"], "integrating" if handed_off_later else "in_progress")

    def test_every_command_of_an_issue_is_bound_to_the_card_when_it_is_read(self):
        """The first one's reply ends the round; the second must not wait for a later candidate."""
        self.hand_off_all(middle_status="review")
        self.assertIsNone(self.round())
        self.comment("MIDDLE", 80, "/status")
        self.comment("MIDDLE", 81, "/approve")
        self.offline = lambda args: args[:2] == ["issue", "comment"]
        self.assertIn("no such host", self.round())
        self.offline = None
        self.new_head()
        self.handoff("MIDDLE")
        for _ in range(2):
            self.assertIsNone(self.round(301))
        self.assertEqual(self.card("MIDDLE")["status"], "review")
        self.assertEqual({key: "the card changed" in text for _, text in self.posted for key in (80, 81)
                          if f"reply-to issue:{key} " in text}, {80: False, 81: True})
        self.assertEqual(len(self.posted), 2)

    CARD_CHANGES = ("other PR", "approved", "same head", "new head")

    def change_middle(self, change):
        """What someone else does to MIDDLE between a command and the round that settles it."""
        if change == "other PR":
            self.rebind()
        elif change == "approved":
            self.approve("MIDDLE")
        elif change:
            if change == "new head":
                self.new_head()
            self.handoff("MIDDLE", message="Second candidate")

    def assert_command_settled(self, body, status, change, key, seconds=301):
        """Refused without any trace on a card that changed, applied exactly once on one that did not; answered once."""
        kept = ("status", "candidate_sha", "candidate_generation", "reviewed_sha")
        before = [self.card("MIDDLE").get(field) for field in kept]
        self.config["github_bus"]["auto_merge"]["enabled"] = False
        for _ in range(3):
            self.assertIsNone(self.round(seconds))
        reply, = [text for _, text in self.posted if f"reply-to {key} " in text]
        self.assertEqual("was not applied to `MIDDLE`" in reply, bool(change))
        if change:
            self.assertEqual([self.card("MIDDLE").get(field) for field in kept], before)
            self.assertNotIn("MIDDLE", self.resumed)
        else:
            applied = "integrating" if (body, status) == ("/approve", "review") else "in_progress"
            self.assertEqual(self.card("MIDDLE")["status"], applied)
            self.assertEqual(self.resumed.count("MIDDLE"), int(body == "/retry"))
        self.assertEqual(self.bus_state()["waiting_commands"], [])

    # Every command meets every change once, by turns on the card's own issue and on another card's.
    COMMAND_CASES = tuple(
        (*command, ("MIDDLE", "LAST")[(row + column) % 2], change)
        for (row, command), (column, change) in itertools.product(
            enumerate(COMMANDS_ON_A_CANDIDATE), enumerate((*CARD_CHANGES, None)))
        if change != "approved" or command[1] == "review")

    @contextlib.contextmanager
    def command_case(self, body, status, sent_on, change, **more):
        """MIDDLE handed off and seen by the bus; gives the text that sends this command to it."""
        with self.subTest(body=body, status=status, sent_on=sent_on, change=change, **more):
            self.build()
            self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
            self.hand_off_all(middle_status=status)
            self.assertIsNone(self.round())
            yield body if sent_on == "MIDDLE" else f"{body} middle"

    def test_a_command_behind_an_unsent_reply_is_bound_to_the_card_when_it_is_read(self):
        """The reply to an earlier command finds GitHub offline in the very round that reads the next command."""
        for body, status, sent_on, change in self.COMMAND_CASES:
            with self.command_case(body, status, sent_on, change) as text:
                self.comment(sent_on, 80, "/status")
                self.offline = lambda args: args[:2] == ["issue", "comment"]
                self.assertIn("no such host", self.round())
                self.comment(sent_on, 81, text)
                self.assertIn("no such host", self.round(301))
                self.offline = None
                self.change_middle(change)
                self.assert_command_settled(body, status, change, "issue:81")
                self.assertEqual(sorted("issue:80" in text for _, text in self.posted), [False, True])

    def test_a_command_behind_another_waiting_command_is_bound_to_the_card_when_it_is_read(self):
        """LAST's own command finds GitHub offline twice; what is new in the second round is saved before that."""
        settle, settling = github_bus.settle_waiting_commands, []

        def watch(*args):
            settling.append(True)
            return settle(*args)

        for body, status, sent_on, change in self.COMMAND_CASES:
            with self.command_case(body, status, sent_on, change) as text:
                self.comment("LAST", 80, "/retry")
                # Only the look at the PR for the command fails, not those before it.
                self.offline = lambda args: args[:3] == ["pr", "view", "7"] and settling
                with mock.patch.object(github_bus, "settle_waiting_commands", side_effect=watch):
                    for seconds in (31, 301):
                        settling.clear()
                        self.assertIn("no such host", self.round(seconds))
                        if seconds == 31:
                            self.comment(sent_on, 81, text)
                self.offline = None
                self.change_middle(change)
                self.assert_command_settled(body, status, change, "issue:81")

    def test_a_command_first_read_after_the_card_changed_is_not_applied(self):
        """GitHub was away when it was written, and the other PR or the approval came before it could be read."""
        for index, (body, status, sent_on, change) in enumerate(self.COMMAND_CASES):
            if (body, change) == ("/deny", "approved"):
                continue  # On an approved card it is only a note.
            outage = index % 3 != 2
            with self.command_case(body, status, sent_on, change, outage=outage) as text:
                if outage:
                    self.offline = lambda args: args[:2] == ["pr", "view"]
                    self.assertIn("no such host", self.round())
                self.comment(sent_on, 81, text)
                self.now += timedelta(seconds=5)
                self.change_middle(change)
                if outage:
                    self.assertIn("no such host", self.round(301))
                self.offline = None
                self.assert_command_settled(body, status, change, "issue:81", 301 if outage else 31)

    def test_a_command_written_after_the_card_changed_is_applied(self):
        for change in self.CARD_CHANGES:
            with self.subTest(change):
                self.build()
                self.hand_off_all(middle_status="review")
                self.assertIsNone(self.round())
                self.change_middle(change)
                self.assertIsNone(self.round())
                self.comment("MIDDLE", 81, "/retry")
                self.assertIsNone(self.round())
                self.assertEqual((self.card("MIDDLE")["status"], self.resumed), ("in_progress", ["MIDDLE"]))

    def test_a_command_that_gets_its_author_later_counts_for_the_card_it_was_read_for(self):
        """Also once the usual window of ten minutes no longer holds the comment."""
        for index, (body, status, sent_on, change) in enumerate(self.COMMAND_CASES):
            late = index % 3 != 2
            with self.command_case(body, status, sent_on, change, late=late) as text:
                self.comment(sent_on, 81, text, user=None)
                for _ in range(3 if late else 1):
                    self.assertIsNone(self.round(301 if late else 31))
                self.assertEqual((self.posted, self.card("MIDDLE")["status"]), ([], status))
                comment, = self.hubs[sent_on].comments
                self.change_middle(change)
                comment["user"] = {"login": "human"}
                self.assert_command_settled(body, status, change, "issue:81", 301 if late else 31)
                self.assertEqual(len(self.events("github_command_without_author")), 1)

    def test_a_command_that_never_gets_an_author_holds_nothing_else(self):
        self.hand_off_all(middle_status="review")
        self.assertIsNone(self.round())
        self.comment("MIDDLE", 80, "/deny", user=None)
        for _ in range(4):
            self.assertIsNone(self.round(301))
        self.comment("MIDDLE", 81, "/approve")
        self.comment("LAST", 82, "/status")
        self.assertIsNone(self.round(301))
        self.assertEqual((self.card("MIDDLE")["status"], [number for number, _ in self.posted]), ("integrating", [6, 7]))
        # Only its own issue is read from the old comment on.
        self.assertEqual(self.bus_state()["comments_read_at"], self.clock())
        read = {args[1] for args in self.hubs["FIRST"].calls if "/comments?" in args[1]}
        self.assertEqual(read, set())
        with mock.patch.object(github_bus, "_api_list", side_effect=github_bus._api_list) as listed:
            self.assertIsNone(self.round())
        since = {call.args[0].split("/")[4]: call.args[0].partition("since=")[2] for call in listed.call_args_list
                 if "/issues/" in call.args[0]}
        self.assertLess(since["6"], since["7"])
        self.assertEqual(since["7"], github_bus.comment_poll_since(
            (self.now - timedelta(seconds=31)).strftime("%Y-%m-%dT%H:%M:%SZ")))
        self.assertEqual(len(self.events("github_command_without_author")), 1)

    def test_a_command_without_an_author_is_dropped_when_it_is_not_a_reviewers_and_read_anew_when_edited(self):
        cases = (("stranger", "/approve", "review", 0), ("human", "Thanks", "review", 0), ("human", "/retry", "in_progress", 1))
        for author, text, status, replies in cases:
            with self.subTest(author=author, text=text):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.hand_off_all(middle_status="review")
                self.assertIsNone(self.round())
                self.comment("MIDDLE", 80, "/approve", user=None)
                self.assertIsNone(self.round())
                # Only an edit makes this a command about the second candidate.
                self.now += timedelta(seconds=5)
                self.handoff("MIDDLE")
                self.now += timedelta(seconds=5)
                self.hubs["MIDDLE"].comments[0].update(body=text, user={"login": author}, updated_at=self.clock())
                for _ in range(2):
                    self.assertIsNone(self.round())
                self.assertEqual((self.card("MIDDLE")["status"], len(self.posted)), (status, replies))
                state = self.bus_state()
                self.assertEqual((state["waiting_commands"], state["processed_comment_ids"]), ([], ["issue:80"]))

    def test_a_comment_without_its_text_or_id_is_read_once_it_has_it(self):
        """Also once the usual window of ten minutes no longer holds it; the other issues do not wait for it."""
        for late, change, missing in itertools.product((True, False), (None, "other PR", "same head"), ({"body": None}, {"body": " \n"}, {"id": None})):
            with self.subTest(late=late, change=change, missing=missing):
                self.build()
                self.hand_off_all(middle_status="review")
                self.assertIsNone(self.round())
                self.comment("MIDDLE", 80, "/approve")
                comment, = self.hubs["MIDDLE"].comments
                whole = dict(comment)
                comment.update(missing)
                for _ in range(3 if late else 1):
                    self.assertIsNone(self.round(301 if late else 31))
                self.assertEqual(self.bus_state()["comments_read_at"], self.clock())
                self.change_middle(change)
                comment.update(whole)
                self.assert_command_settled("/approve", "review", change, "issue:80", 301 if late else 31)
                # Once it was read, this issue is read from the usual point again.
                with mock.patch.object(github_bus, "_api_list", side_effect=github_bus._api_list) as listed:
                    self.assertIsNone(self.round())
                paths = [call.args[0] for call in listed.call_args_list if "/issues/" in call.args[0]]
                self.assertEqual([path.partition("since=")[2] for path in paths], [github_bus.comment_poll_since(
                    (self.now - timedelta(seconds=31)).strftime("%Y-%m-%dT%H:%M:%SZ"))])

    def test_an_issue_that_cannot_be_read_does_not_hold_a_command_read_before(self):
        self.hand_off_all(middle_status="review")
        self.assertIsNone(self.round())
        self.comment("LAST", 80, "/status")
        self.comment("MIDDLE", 81, "/approve")
        self.offline = lambda args: "/issues/7/comments" in args[1]
        for _ in range(2):
            self.assertIn("no such host", self.round(301))
            self.assertEqual((self.card("MIDDLE")["status"], len(self.posted)), ("integrating", 1))
        self.offline = None
        self.assertIsNone(self.round(301))
        self.assertEqual([number for number, _ in self.posted], [6, 7])

    def test_an_issue_that_cannot_be_read_completely_is_read_again_from_where_it_was(self):
        self.hand_off_all(middle_status="review")
        self.assertIsNone(self.round())
        self.comment("MIDDLE", 80, "/approve")
        read = github_bus.gh_json
        with mock.patch.object(github_bus, "gh_json", side_effect=lambda args: (
                [] if "/issues/6/comments" in args[1] else read(args))):
            for _ in range(4):
                self.assertIsNone(self.round(301))
        self.assertIsNone(self.round(301))
        self.assertEqual((self.card("MIDDLE")["status"], len(self.posted)), ("integrating", 1))

    def test_a_command_without_an_author_is_not_applied(self):
        for allowed in (True, False):
            with self.subTest(allowed=allowed):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]} if allowed else {}
                self.hand_off_all(middle_status="review")
                self.assertIsNone(self.round())
                self.comment("MIDDLE", 80, "/approve", user=None)
                for _ in range(2):
                    self.assertIsNone(self.round())
                self.assertEqual((self.card("MIDDLE")["status"], self.posted), ("review", []))
                self.assertEqual(len(self.events("github_command_without_author")), 1)
                self.hubs["MIDDLE"].comments[0]["user"] = {"login": "human"}
                self.assertIsNone(self.round())
                self.assertEqual((self.card("MIDDLE")["status"], len(self.posted)), ("integrating", 1))

    def test_commands_work_again_on_the_right_branch_and_queries_always_do(self):
        self.hand_off_all("codex2/middle", "review")
        self.assertIsNone(self.round())
        before = self.card("MIDDLE")
        for comment_id, body in enumerate(("/status", "/recheck"), 80):
            self.comment("MIDDLE", comment_id, body)
        self.assertIsNone(self.round())
        self.assertEqual(self.card("MIDDLE"), before)
        self.assertEqual(len(self.posted), 2)
        self.assertNotIn("not applied", "".join(text for _, text in self.posted))
        self.handoff("MIDDLE")
        self.now += timedelta(seconds=5)
        self.comment("MIDDLE", 82, "/approve")
        self.assertIsNone(self.round())
        self.assertEqual(self.card("MIDDLE")["status"], "integrating")
        self.now += timedelta(seconds=5)
        self.comment("MIDDLE", 83, "/retry")
        self.assertIsNone(self.round())
        self.assertEqual((self.card("MIDDLE")["status"], self.resumed), ("in_progress", ["MIDDLE"]))

    def test_a_command_waits_while_github_is_offline_and_is_answered_when_its_pr_cannot_be_read(self):
        for error in (github_bus.GitHubBusOffline("dial tcp"), github_bus.GitHubBusError("HTTP 502")):
            with self.subTest(type(error).__name__):
                self.build()
                self.hand_off_all(middle_status="review")
                self.assertIsNone(self.round())
                self.comment("MIDDLE", 80, "/approve")
                reading, observe = [], github_bus.candidate_pr_observation

                def watch(args):
                    reading.extend([True] * ("/issues/6/comments" in args[1]))
                    return False

                def fail(repo, number):
                    if reading:
                        raise error
                    return observe(repo, number)

                self.offline = watch
                with mock.patch.object(github_bus, "candidate_pr_observation", side_effect=fail):
                    offline = self.round()
                self.assertEqual(self.card("MIDDLE")["status"], "review")
                self.assertIsNone(self.round(301))
                if isinstance(error, github_bus.GitHubBusOffline):
                    self.assertIn("dial tcp", offline)
                    self.assertEqual(self.card("MIDDLE")["status"], "integrating")
                else:
                    self.assertIsNone(offline)
                    self.assertEqual(self.card("MIDDLE")["status"], "review")
                    self.assertIn("was not applied", self.posted[0][1])
                self.assertEqual(len(self.posted), 1)

    def test_an_incomplete_review_row_releases_nothing_and_holds_only_its_own_card(self):
        broken = ({"id": None}, {"id": "x"}, {"state": None}, {"state": "NEW_STATE"}, {"commit_id": 5}, {"body": 5},
                  {"user": "human"}, {"user": None}, None)
        for green, fields in itertools.product((True, False), broken):
            with self.subTest(green=green, fields=fields):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                if green:
                    self.green()
                self.hand_off_all()
                self.review("MIDDLE", 70, "CHANGES_REQUESTED")
                rows = self.hubs["MIDDLE"].reviews
                whole = rows[0]
                rows[0] = {**whole, **fields} if fields else None
                for _ in range(3):
                    self.assertIsNone(self.round())
                    self.assert_other_cards_were_served()
                    self.assertEqual(self.card("MIDDLE")["status"], "integrating")
                self.assertEqual(self.bus_state()["processed_review_ids"], [])
                self.assertEqual(len(self.events("github_reviews_incomplete")), 1)
                rows[0] = whole
                self.assertIsNone(self.round())
                self.assert_middle_waits("review:70", status="in_progress")

    def test_a_change_request_that_may_be_about_this_candidate_waits_until_it_is_whole(self):
        """GitHub leaves out who objects, to which commit, or both."""
        commits = (None, "", " ", "unknown", "short")
        for index, (green, status, author, commit) in enumerate(itertools.product(
                (True, False), ("review", "integrating"), ("human", None, " "), commits)):
            allowed = index % 2 == 0
            with self.subTest(green=green, status=status, allowed=allowed, author=author, commit=commit):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]} if allowed else {}
                if green:
                    self.green()
                self.hand_off_all(middle_status=status)
                sha = self.card("MIDDLE")["candidate_sha"]
                self.review("MIDDLE", 70, "CHANGES_REQUESTED", user=author and {"login": author},
                            commit_id=sha[:12] if commit == "short" else commit)
                for _ in range(2):
                    self.assertIsNone(self.round())
                    self.assert_middle_waits(status=status)
                self.hubs["MIDDLE"].reviews[0].update(user={"login": "human"}, commit_id=sha)
                self.assertIsNone(self.round())
                self.assert_middle_waits("review:70", status="in_progress")

    def test_an_objection_to_another_commit_holds_nothing_but_counts_once_that_commit_is_the_candidate(self):
        for author in ("human", None):
            with self.subTest(author=author):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.hand_off_all()
                head = self.hubs["MIDDLE"].pr["headRefOid"]
                self.new_head()
                other = self.hubs["MIDDLE"].pr["headRefOid"]
                self.hubs["MIDDLE"].pr["headRefOid"] = head
                self.review("MIDDLE", 70, "CHANGES_REQUESTED", user=author and {"login": author}, commit_id=other)
                self.assertIsNone(self.round())
                self.assert_other_cards_were_served(extra=["MIDDLE"])
                self.assertEqual(self.bus_state()["processed_review_ids"], [])
                self.hubs["MIDDLE"].pr["headRefOid"] = other
                self.handoff("MIDDLE")
                self.approve("MIDDLE")
                self.hubs["MIDDLE"].reviews[0]["user"] = {"login": "human"}
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], "in_progress")

    def test_a_verdict_without_an_author_is_not_applied_and_counts_once_it_has_one(self):
        for state, allowed, user in itertools.product(("APPROVED", "COMMENTED"), (True, False), (None, {}, {"login": " "})):
            with self.subTest(state, allowed=allowed, user=user):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]} if allowed else {}
                self.green()
                self.hand_off_all(middle_status="review")
                self.review("MIDDLE", 70, state, user=user, body="Read all of it")
                for _ in range(2):
                    self.assertIsNone(self.round())
                    self.assert_middle_waits(status="review")
                self.assertEqual(self.events("note", "approve", "github_candidate_approved"), [])
                said, = self.events("github_review_without_author")
                self.assertIn("Read all of it", said["message"])
                self.hubs["MIDDLE"].reviews[0]["user"] = {"login": "human"}
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], self.REVIEW_RESULTS[state])
                self.assertIn("review:70", self.bus_state()["processed_review_ids"])

    def test_a_review_that_is_completed_later_counts_for_the_handoff_it_was_read_for(self):
        """What was missing was the author, the commit or the state; the same SHA may be handed off again before it is known."""
        missing = ({"user": None}, {"commit_id": None}, {"user": None, "commit_id": None}, {"state": None})
        for (row, state), (column, fields) in itertools.product(enumerate(self.REVIEW_RESULTS), enumerate(missing)):
            change = (None, "same head", "new head")[(row + column) % 3]
            with self.subTest(state, fields=fields, change=change):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                self.hand_off_all(middle_status="review")
                self.review("MIDDLE", 70, state)
                row, = self.hubs["MIDDLE"].reviews
                whole = dict(row)
                row.update(fields)
                for _ in range(2):
                    self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE")["status"], "review")
                if change:
                    self.now += timedelta(seconds=5)
                    self.change_middle(change)
                    self.assertIsNone(self.round())
                generation = self.card("MIDDLE")["candidate_generation"]
                row.update(whole)
                for _ in range(2):
                    self.assertIsNone(self.round())
                expected = "review" if change else self.REVIEW_RESULTS[state]
                self.assertEqual(self.card("MIDDLE")["status"], expected)
                if change:
                    self.assertEqual(self.card("MIDDLE")["candidate_generation"], generation)
                    self.assertNotIn(" via PR #6", self.card("MIDDLE")["next"])
                    self.assertEqual(len(self.events("github_review_not_applied")), 1)
                self.assertNotIn("review_attempts", self.bus_state()["tasks"]["MIDDLE"])
                # The next review is about the card as it is now.
                if change:
                    self.review("MIDDLE", 71, state)
                    self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE")["status"], self.REVIEW_RESULTS[state])

    def test_a_review_read_without_its_commit_counts_for_the_later_candidate_it_turns_out_to_be_about(self):
        for state, result in self.REVIEW_RESULTS.items():
            with self.subTest(state):
                self.build()
                self.hand_off_all(middle_status="review")
                self.review("MIDDLE", 70, state, commit_id=None)
                self.assertIsNone(self.round())
                self.new_head()
                self.handoff("MIDDLE")
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], "review")
                self.hubs["MIDDLE"].reviews[0]["commit_id"] = self.hubs["MIDDLE"].pr["headRefOid"]
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], result)

    def when(self, wanted, act):
        """Runs `act` once, at the first GitHub call that is `wanted`; what `act` returns true for finds GitHub offline from then on."""
        done, lost = [], []

        def offline(args):
            if not done and wanted(args):
                done.append(True)
                lost.append(act())
                return False
            return bool(lost and lost[0]) and lost[0](args)

        self.offline = offline

    def test_a_command_counts_for_the_pr_the_card_named_when_it_was_written(self):
        """The card gets another PR for the same candidate during a round, in one that ends offline, or between two."""
        def lose_github():
            self.rebind()
            return lambda args: args[:2] == ["pr", "view"]

        cases = itertools.product(self.COMMANDS_ON_A_CANDIDATE, enumerate(("during", "after an outage", "offline", "between")), (True, False))
        for (body, status), (index, moment), written_before in cases:
            sent_on = ("MIDDLE", "LAST")[(index + written_before) % 2]
            with self.command_case(body, status, sent_on, moment, written_before=written_before) as text:
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                if moment == "after an outage":
                    self.offline = lambda args: args[:3] == ["pr", "view", "6"]
                    self.assertIn("no such host", self.round())
                    self.offline = None
                if written_before:
                    self.comment(sent_on, 81, text)
                self.now += timedelta(seconds=5)
                if moment == "between":
                    self.rebind()
                else:
                    self.when(lambda args: "/pulls/7/reviews" in args[1], lose_github if moment == "offline" else self.rebind)
                    self.round(301)
                    self.assertEqual(str(self.card("MIDDLE").get("pr_url"))[-2:], "/8")
                self.offline = None
                if not written_before:
                    self.now += timedelta(seconds=5)
                    self.comment(sent_on, 81, text)
                self.assert_command_settled(body, status, written_before and "other PR", "issue:81", 301)
                if written_before:
                    self.comment(sent_on, 82, text)
                    self.posted.clear()
                    self.assert_command_settled(body, status, None, "issue:82", 31)

    def test_a_command_for_a_pr_the_bus_never_saw_or_a_blocked_card_is_not_applied_to_the_next_pr(self):
        self.enterContext(mock.patch.object(github_bus, "upsert_ops_issue", return_value=False))
        for blocked, other_pr in itertools.product((True, False), repeat=2):
            with self.command_case("/retry", "review", "MIDDLE", other_pr, blocked=blocked) as text:
                self.now += timedelta(seconds=5)
                if blocked:
                    self.call("MIDDLE", "blocker", "Waiting for a decision", "Codex2", actor="Codex")
                    self.assertIsNone(self.round())
                else:
                    self.handoff("MIDDLE")
                self.now += timedelta(seconds=5)
                self.comment("MIDDLE", 81, text)
                self.now += timedelta(seconds=5)
                if other_pr:
                    self.rebind()
                before = self.card("MIDDLE")
                self.assertTrue(before["candidate_sha"])
                self.assertIsNone(self.round())
                kept = [self.card("MIDDLE").get(key) == before[key] for key in ("status", "candidate_sha")]
                self.assertEqual(kept, [other_pr] * 2)
                self.assertEqual((self.resumed, len(self.posted)), ([] if other_pr else ["MIDDLE"], 1))

    def test_an_approval_of_the_previous_pr_never_merges_the_one_named_during_the_round(self):
        for written_before in (True, False):
            with self.command_case("/approve", "review", "LAST", "other PR", written_before=written_before) as text:
                if written_before:
                    self.comment("LAST", 81, text)
                    self.now += timedelta(seconds=5)
                self.when(lambda args: "/pulls/7/reviews" in args[1], lambda: self.rebind() or self.green())
                self.assertIsNone(self.round())
                self.now += timedelta(seconds=5)
                if not written_before:
                    self.comment("LAST", 82, text)
                for _ in range(2):
                    self.assertIsNone(self.round())
                self.assertEqual(self.merged(), ["FIRST"] if written_before else ["FIRST", "MIDDLE"])
                self.assertEqual(len(self.posted), 1)

    def test_a_review_that_was_read_never_counts_for_a_later_handoff(self):
        """The round read it whole, and something else kept it from being applied before the same SHA was handed off again."""
        other = {"id": 71, "state": "CHANGES_REQUESTED", "body": "text", "user": {"login": "human"}}
        spoilers = ("offline", {"user": None}, {"state": None}, {"body": 5}, {"id": "x"}, None, "page")
        for index, (spoiler, state, again) in enumerate(itertools.product(spoilers, self.REVIEW_RESULTS, (True, False))):
            if not again and index % 3:
                continue  # Without a new handoff every review counts, whatever delayed it.
            with self.subTest(spoiler=spoiler, state=state, again=again):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.green()
                self.hand_off_all(middle_status="review")
                self.review("MIDDLE", 70, state)
                rows = self.hubs["MIDDLE"].reviews
                if spoiler == "offline":
                    self.when(lambda args: "/pulls/6/reviews" in args[1], lambda: lambda args: args[:3] == ["pr", "view", "6"])
                elif spoiler != "page":
                    rows.append(spoiler and {**other, "commit_id": rows[0]["commit_id"], **spoiler})
                pages = self.pages
                with mock.patch.object(self, "pages", side_effect=lambda value, args: (
                        pages(value, args) + [{"message": "error"}] * (spoiler == "page" and "/pulls/6/reviews" in args[1]))):
                    self.round()
                self.assertEqual(self.card("MIDDLE")["status"], "review")
                self.offline = None
                self.now += timedelta(seconds=5)
                if again:
                    self.handoff("MIDDLE")
                generation = self.card("MIDDLE")["candidate_generation"]
                del rows[1:]
                self.assertIsNone(self.round(301))
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], "review" if again else self.REVIEW_RESULTS[state])
                self.assertEqual("MIDDLE" in self.merged(), not again and state == "APPROVED")
                self.assertEqual(len(self.events("github_review_not_applied")), int(again))
                if again:
                    self.assertEqual(self.card("MIDDLE")["candidate_generation"], generation)
                    self.review("MIDDLE", 72, state)
                    self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE")["status"], self.REVIEW_RESULTS[state])

    def test_a_review_is_kept_for_its_handoff_before_anything_can_stop_the_round(self):
        """The process ends right after the reviews were read."""
        self.hand_off_all(middle_status="review")
        self.review("MIDDLE", 70, "APPROVED")

        def crash():
            raise KeyboardInterrupt

        look = github_bus.candidate_pr_observation
        read = []
        self.when(lambda args: "/pulls/6/reviews" in args[1], lambda: read.append(True))
        with mock.patch.object(github_bus, "candidate_pr_observation", side_effect=lambda repo, number: (
                crash() if read else look(repo, number))), self.assertRaises(KeyboardInterrupt):
            self.round()
        self.offline = None
        self.now += timedelta(seconds=5)
        self.handoff("MIDDLE")
        for _ in range(2):
            self.assertIsNone(self.round())
        self.assertEqual((self.card("MIDDLE")["status"], len(self.events("github_review_not_applied"))), ("review", 1))

    def test_every_pr_the_bus_saw_a_card_name_in_a_round_counts(self):
        """The card gets PR #8 in mid-round, while its new CI is written or before it goes back to PR #6."""
        for (body, status), returns, valid in itertools.product(self.COMMANDS_ON_A_CANDIDATE, (True, False), (True, False)):
            with self.command_case(body, status, "LAST", "other PR", returns=returns, valid=valid) as text:
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                self.comment("LAST", 80, "hello")
                named = []

                def at_the_new_pr():
                    self.now += timedelta(seconds=5)
                    if returns != valid:
                        self.comment("LAST", 81, text)
                    self.now += timedelta(seconds=5)
                    if returns:
                        self.rebind_back()
                    self.assertEqual(self.card("MIDDLE")["pr_url"][-2:], "/6" if returns else "/8")
                    named.append(True)

                def change():
                    if not returns and not valid:
                        self.comment("LAST", 81, text)
                    self.rebind()
                    self.green()
                    self.when(lambda args: args[:3] == ["pr", "view", "8"], at_the_new_pr)

                self.when(lambda args: "/pulls/7/reviews" in args[1], change)
                self.round()
                self.offline = None
                if returns and valid:
                    self.now += timedelta(seconds=5)
                    self.comment("LAST", 81, text)
                self.assertEqual(named, [True])
                if returns:
                    self.hubs["NEW"], self.hubs["MIDDLE"] = self.hubs["MIDDLE"], self.hubs.pop("OLD")
                self.assert_command_settled(body, status, None if valid else "other PR", "issue:81")

    def test_a_command_written_after_a_change_made_while_the_issues_are_read_is_applied(self):
        for change, later, body in itertools.product(("other PR", "same head", "new head"), (True, False), ("/approve", "/deny", "/retry")):
            with self.command_case(body, "review", "LAST", change, later=later) as text:
                self.comment("FIRST", 79, "hello")
                self.edit("FIRST", status="in_progress")

                def act():
                    if not later:
                        self.comment("LAST", 81, text)
                    self.change_middle(change)
                    self.now += timedelta(seconds=5)
                    if later:
                        self.comment("LAST", 81, text)
                    self.green()
                    changed.append(self.card("MIDDLE"))

                changed = []
                self.comment("LAST", 80, "hello")
                self.when(lambda args: "/issues/5/comments" in args[1], act)
                for _ in range(3):
                    self.assertIsNone(self.round())
                    self.config["github_bus"]["auto_merge"]["enabled"] = False
                after, (before,) = self.card("MIDDLE"), changed
                kept = all(after.get(key) == before[key] for key in ("candidate_sha", "candidate_generation"))
                self.assertEqual((after["status"], kept), ("review", True) if not later else {
                    "/approve": ("integrating", True)}.get(body, ("in_progress", False)))
                self.assertEqual(self.resumed, ["MIDDLE"] * (later and body == "/retry"))
                self.assertEqual(len(self.posted), 1)

    def test_a_command_of_the_same_second_as_a_change_is_not_applied(self):
        """GitHub and the board give whole seconds, so which of the two came first is not known."""
        changes = {
            "same head": lambda: self.handoff("MIDDLE"),
            "new head": lambda: (self.new_head(), self.handoff("MIDDLE")),
            "other PR, handed off": lambda: (self.rebind(), self.handoff("MIDDLE")),
            "handed off, other PR": lambda: (self.handoff("MIDDLE"), self.rebind()),
            "other PR": self.rebind,
            "approved": lambda: self.approve("MIDDLE"),
        }
        for (body, (change, act)), order in itertools.product(
                itertools.product(("/approve", "/deny", "/retry"), changes.items()), ("before", "same second", "after")):
            if (body, change) == ("/deny", "approved") or (body, change, order) == ("/approve", "approved", "after"):
                continue  # On an approved card the first is only a note, and the second reopens it.
            with self.command_case(body, "review", "LAST", change, order=order) as text:
                self.now += timedelta(seconds=5)
                if order != "after":
                    self.comment("LAST", 81, text)
                self.now += timedelta(seconds=5 * (order == "before"))
                act()
                if order == "after":
                    self.now += timedelta(seconds=1)
                    self.comment("LAST", 81, text)
                self.green()
                before = self.card("MIDDLE")
                for _ in range(2):
                    self.assertIsNone(self.round())
                if order != "after":
                    for key in ("candidate_sha", "candidate_generation", "reviewed_sha"):
                        self.assertEqual(self.card("MIDDLE").get(key), before.get(key))
                    self.assertEqual((self.events("reopen"), self.resumed), ([], []))
                    self.assertEqual("MIDDLE" in self.merged(), change == "approved")
                    self.assertIn("was not applied to `MIDDLE`", self.posted[0][1])
                elif body == "/approve":
                    self.assertIn("MIDDLE", self.merged())
                else:
                    self.assertEqual(self.card("MIDDLE")["status"], "in_progress")
                self.assertEqual(len(self.posted), 1)

    def test_a_blocked_candidate_keeps_to_the_pr_of_its_command(self):
        """The board does not date a move to another PR while blocked, and the bus may not have seen the candidate before."""
        self.enterContext(mock.patch.object(github_bus, "upsert_ops_issue", return_value=False))
        for body, move, (sent_on, seen) in itertools.product(
                ("/retry", "/approve"), ("before", "same second", "after", "back", None), (("MIDDLE", False), ("LAST", False), ("MIDDLE", True))):
            if seen and move == "back":
                continue  # Nothing tells the bus of a PR that came and went between two reads.
            with self.command_case(body, "review", sent_on, move, seen=seen) as text:
                self.now += timedelta(seconds=5)
                self.handoff("MIDDLE")
                self.now += timedelta(seconds=5)
                self.call("MIDDLE", "blocker", "Need a decision", "Codex2", actor="Codex")
                self.now += timedelta(seconds=5)
                if seen:
                    self.assertIsNone(self.round())
                if move == "before":
                    self.rebind()
                    self.now += timedelta(seconds=5)
                if move == "back":
                    self.bind(8)
                    self.now += timedelta(seconds=5)
                self.comment(sent_on, 81, text)
                self.now += timedelta(seconds=5 * (move != "same second"))
                if move in ("same second", "after"):
                    self.rebind()
                if move == "back":
                    self.bind(6)
                before = self.card("MIDDLE")
                for _ in range(2):
                    self.assertIsNone(self.round())
                applied = move in ("before", None)
                self.assertEqual(self.card("MIDDLE")["status"], "in_progress" if applied else "blocked")
                self.assertEqual(self.card("MIDDLE").get("candidate_generation") == before["candidate_generation"]
                                 and bool(self.card("MIDDLE").get("candidate_sha")), not applied)
                self.assertEqual(self.resumed, ["MIDDLE"] * (applied and body == "/retry"))
                self.assertEqual(len(self.posted), 1)

    def test_a_pr_that_only_a_refused_write_saw_counts_too(self):
        with self.command_case("/approve", "review", "LAST", "other PR") as text:
            def return_to_the_old_pr():
                self.now += timedelta(seconds=5)
                self.comment("LAST", 81, text)
                self.now += timedelta(seconds=5)
                self.hubs["NEW"], self.hubs["MIDDLE"] = self.hubs["MIDDLE"], self.hubs.pop("OLD")
                self.hubs["MIDDLE"].pr["state"] = "OPEN"
                self.bind(6)

            def move():
                self.rebind()
                self.when(lambda args: args[:3] == ["pr", "view", "7"], return_to_the_old_pr)

            self.green()
            self.comment("LAST", 80, "hello")
            done = self.once("reconcile-candidate", move)
            self.assertIsNone(self.round())
            self.assertEqual((done, self.card("MIDDLE")["pr_url"][-2:]), ([True], "/6"))
            self.assert_command_settled("/approve", "review", "other PR", "issue:81")

    def test_a_pr_seen_in_mid_round_is_not_forgotten_when_the_process_ends(self):
        with self.command_case("/approve", "review", "LAST", "other PR") as text:
            self.when(lambda args: "/pulls/7/reviews" in args[1], self.rebind)
            reconcile, calls = github_bus.reconcile_candidate_lifecycle, []

            def crash(*args):
                calls.append(True)
                if len(calls) == 2:
                    raise KeyboardInterrupt
                return reconcile(*args)

            with mock.patch.object(github_bus, "reconcile_candidate_lifecycle", side_effect=crash), self.assertRaises(KeyboardInterrupt):
                self.round()
            self.offline = None
            self.now += timedelta(seconds=5)
            self.comment("LAST", 81, text)
            self.now += timedelta(seconds=5)
            self.hubs["NEW"], self.hubs["MIDDLE"] = self.hubs["MIDDLE"], self.hubs.pop("OLD")
            self.hubs["MIDDLE"].pr["state"] = "OPEN"
            self.bind(6)
            self.assert_command_settled("/approve", "review", "other PR", "issue:81")

    def test_a_blocked_candidate_without_its_handoff_in_the_log_takes_no_command_from_before(self):
        """The log was cut meanwhile, so nothing tells whether the card named another PR."""
        self.enterContext(mock.patch.object(github_bus, "upsert_ops_issue", return_value=False))
        with self.command_case("/retry", "review", "MIDDLE", None) as text:
            self.now += timedelta(seconds=5)
            self.handoff("MIDDLE")
            self.now += timedelta(seconds=5)
            self.call("MIDDLE", "blocker", "Need a decision", "Codex2", actor="Codex")
            log = self.root / "ai-activity-log.jsonl"
            log.write_text("cut off\n" + "".join(line for line in log.read_text().splitlines(True) if "candidate_handoff" not in line))
            self.now += timedelta(seconds=5)
            self.comment("MIDDLE", 81, text)
            self.assertIsNone(self.round())
            self.assertEqual((self.card("MIDDLE")["status"], self.resumed), ("blocked", []))
            self.now += timedelta(seconds=5)
            self.comment("MIDDLE", 82, text)
            self.assertIsNone(self.round())
            self.assertEqual((self.card("MIDDLE")["status"], self.resumed), ("in_progress", ["MIDDLE"]))

    def test_a_review_whose_commit_is_known_late_counts_for_the_first_handoff_of_that_commit(self):
        """Read for candidate A without its commit, which is B; B is handed off twice, and something delays the review in between."""
        delays = ("offline", "other review", "author", "commit")
        for index, (delay, state, again) in enumerate(itertools.product(delays, self.REVIEW_RESULTS, (True, False))):
            with self.subTest(delay=delay, state=state, again=again):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.hand_off_all(middle_status="review")
                self.new_head()
                self.review("MIDDLE", 70, state, commit_id=None)
                rows = self.hubs["MIDDLE"].reviews
                self.round()
                self.assertEqual(self.card("MIDDLE")["status"], "review")
                self.now += timedelta(seconds=5)
                self.handoff("MIDDLE")
                self.green()
                head = self.hubs["MIDDLE"].pr["headRefOid"]
                if delay != "commit":
                    rows[0]["commit_id"] = head
                if delay == "offline":
                    self.when(lambda args: "/pulls/6/reviews" in args[1], lambda: lambda args: args[:3] == ["pr", "view", "6"])
                elif delay == "other review":
                    self.review("MIDDLE", 71, "CHANGES_REQUESTED", user=None)
                elif delay == "author":
                    rows[0]["user"] = None
                self.round()
                self.assertEqual(self.card("MIDDLE")["status"], "review")
                self.offline = None
                self.now += timedelta(seconds=5)
                if again:
                    self.handoff("MIDDLE")
                generation = self.card("MIDDLE")["candidate_generation"]
                if again:
                    del rows[1:]
                for row in rows[1:]:
                    row["state"] = "DISMISSED"
                rows[0].update(commit_id=head, user={"login": "human"})
                for seconds in (301, 31, 31):
                    self.assertIsNone(self.round(seconds))
                self.assertEqual(self.card("MIDDLE")["status"] == "review", again or state == "COMMENTED")
                self.assertEqual("MIDDLE" in self.merged(), not again and state == "APPROVED")
                self.assertEqual(" via PR #6" in self.card("MIDDLE")["next"], not again and state != "APPROVED")
                self.assertEqual(len(self.events("github_review_not_applied")), int(again))
                self.assertNotIn("review:70", self.bus_state()["tasks"]["MIDDLE"].get("review_attempts", {}))
                if again:
                    self.assertEqual(self.card("MIDDLE")["candidate_generation"], generation)
                    self.review("MIDDLE", 72, state)
                    self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE")["status"] == "review", state == "COMMENTED")

    def test_reviews_that_were_not_about_this_handoff_yet_still_count_later(self):
        """Read while they were pending or about the next commit, although the rest of that answer was incomplete."""
        for early in ("pending", "next commit"):
            with self.subTest(early):
                self.build()
                self.hand_off_all(middle_status="review")
                head = self.hubs["MIDDLE"].pr["headRefOid"]
                if early == "next commit":
                    self.new_head()
                    self.review("MIDDLE", 70, "CHANGES_REQUESTED")
                    after, self.hubs["MIDDLE"].pr["headRefOid"] = self.hubs["MIDDLE"].pr["headRefOid"], head
                else:
                    self.review("MIDDLE", 70, "PENDING")
                    after = head
                self.review("MIDDLE", 71, None)
                self.assertIsNone(self.round())
                self.now += timedelta(seconds=5)
                self.hubs["MIDDLE"].pr["headRefOid"] = after
                self.handoff("MIDDLE")
                review = self.hubs["MIDDLE"].reviews
                del review[1:]
                if early == "pending":
                    self.now += timedelta(seconds=5)
                    review[0]["submitted_at"] = self.clock()
                review[0]["state"] = "CHANGES_REQUESTED"
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], "in_progress")

    def test_a_blank_comment_stops_nothing(self):
        for blank in ("", " ", " \t\n ", "\r\n\r\n", " "):
            with self.subTest(blank=blank):
                self.build()
                self.hand_off_all(middle_status="review")
                self.assertIsNone(self.round())
                self.comment("MIDDLE", 80, blank)
                self.comment("MIDDLE", 81, "/approve")
                self.comment("LAST", 82, "/status")
                for seconds in (31, 301):
                    self.assertIsNone(self.round(seconds))
                self.assertEqual((self.card("MIDDLE")["status"], [number for number, _ in self.posted]), ("integrating", [6, 7]))

    def test_what_only_the_shared_list_knows_outlives_it(self):
        """State of the version before this one: the card itself has no record, and is not read again in time."""
        for kind, prefilled in itertools.product(("review", "command"), (True, False)):
            with self.subTest(kind, prefilled=prefilled):
                self.build()
                self.hand_off_all(middle_status="review")
                self.green()
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                self.assertIsNone(self.round())
                if kind == "review":
                    self.review("MIDDLE", 70, "APPROVED")
                else:
                    self.comment("MIDDLE", 80, "/approve")
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], "integrating")
                saved = self.bus_state()
                saved["tasks"]["MIDDLE"].pop("handled", None)
                name, key = ("processed_review_ids", "review:70") if kind == "review" else ("processed_comment_ids", "issue:80")
                self.assertEqual(saved[name], [key])
                if prefilled:
                    saved[name] += [f"old:{number}" for number in range(github_bus.MAX_PROCESSED_IDS - 1)]
                (self.root / "bus.json").write_text(json.dumps(saved))
                if kind == "review":
                    self.call("MIDDLE", "reopen", "more", actor="Codex2")
                for number in range(1000, 1001 if prefilled else 1000 + github_bus.MAX_PROCESSED_IDS):
                    if kind == "review":
                        self.review("LAST", number, "DISMISSED")
                    else:
                        self.hubs["MIDDLE"].comments.append({"id": number, "body": "Thanks", "user": {"login": "human"}})
                self.assertIsNone(self.round())
                self.assertNotIn(key, self.bus_state()[name])
                self.config["github_bus"]["auto_merge"]["enabled"] = True
                if kind == "review":
                    self.handoff("MIDDLE")
                for _ in range(2):
                    self.assertIsNone(self.round())
                if kind == "review":
                    self.assertEqual((self.card("MIDDLE")["status"], self.merged()), ("review", ["FIRST"]))
                    self.assertEqual(len(self.events("github_candidate_approved")), 1)
                    self.review("MIDDLE", 71, "APPROVED")
                    self.assertIsNone(self.round())
                    self.assertEqual(self.merged(), ["FIRST", "MIDDLE"])
                else:
                    self.assertEqual((len(self.posted), self.merged()), (1, ["FIRST", "MIDDLE"]))
                    self.comment("MIDDLE", 81, "/status")
                    self.assertIsNone(self.round())
                    self.assertEqual(len(self.posted), 2)

    def test_a_pr_that_only_a_locked_write_saw_counts_for_the_next_command(self):
        """The first command finds the card on PR #8, or another card's does; #6 is back before the board is read again."""
        verbs = ("/approve", "/deny", "/retry")
        for first, body, order in itertools.product((*verbs, "another card"), verbs, ("before", "after")):
            with self.command_case(body, "review", "LAST", "other PR", first=first, order=order) as text:
                self.now += timedelta(seconds=5)
                self.comment("LAST", 80, "/retry" if first == "another card" else f"{first} middle")
                moved = []

                def move(command, name):
                    if command in ("approve", "reopen") and not moved:
                        moved.append(name)
                        self.rebind()

                def at_the_reply():
                    self.now += timedelta(seconds=5)
                    if order == "before":
                        self.comment("LAST", 81, text)
                        self.now += timedelta(seconds=5)
                    self.rebind_back()

                self.before_write = move
                self.when(lambda args: args[:2] == ["issue", "comment"], at_the_reply)
                self.assertIsNone(self.round())
                self.offline = None
                self.assertEqual(moved, ["LAST" if first == "another card" else "MIDDLE"])
                self.assertEqual("was not applied" in self.posted[0][1], first != "another card")
                if order == "after":
                    self.now += timedelta(seconds=5)
                    self.comment("LAST", 81, text)
                self.assert_command_settled(body, "review", order == "before" and "other PR", "issue:81", 31)

    def test_a_command_written_while_the_link_named_no_pr_is_not_applied_once_it_does(self):
        for link, body, order in itertools.product(self.UNCLEAR_LINKS, ("/approve", "/deny", "/retry"), ("before", "after")):
            with self.command_case(body, "review", "LAST", "other PR", link=link, order=order) as text:
                self.now += timedelta(seconds=5)
                self.bind(0, link=link)
                self.assertIsNone(self.round())
                for step in ("before", "after"):
                    self.now += timedelta(seconds=5)
                    if step == order:
                        self.comment("LAST", 81, text)
                    if step == "before":
                        self.now += timedelta(seconds=5)
                        self.bind(6)
                        self.green()
                self.assert_command_settled(body, "review", order == "before" and "other PR", "issue:81", 31)

    def test_a_review_counts_for_the_handoff_of_its_commit_that_came_in_the_round_that_read_it(self):
        """The card is handed off before, while or after its reviews are read; the same SHA may be handed off once more later."""
        moments = {"before": "/pulls/5/reviews", "while": "/pulls/6/reviews", "after": "/pulls/7/reviews"}
        for (moment, call), new, known, state, again in itertools.product(
                moments.items(), (True, False), (True, False), self.REVIEW_RESULTS, (True, False)):
            if not new and moment != "before":
                continue  # The same SHA again while it is read or later: told apart by its time, tested on its own.
            with self.subTest(moment=moment, new=new, known=known, state=state, again=again):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.hand_off_all(middle_status="review")
                if new:
                    self.new_head()
                fields = {} if known else {"commit_id": None}
                if moment == "after":
                    self.review("MIDDLE", 70, state, **fields)

                def hand_off():
                    self.now += timedelta(seconds=5)
                    self.handoff("MIDDLE")
                    self.now += timedelta(seconds=5)
                    if moment != "after":
                        self.review("MIDDLE", 70, state, **fields)

                self.when(lambda args: call in args[1], hand_off)
                self.assertIsNone(self.round())
                self.offline = None
                self.now += timedelta(seconds=5)
                if again:
                    self.handoff("MIDDLE")
                generation = self.card("MIDDLE").get("candidate_generation")
                self.hubs["MIDDLE"].reviews[0]["commit_id"] = self.hubs["MIDDLE"].pr["headRefOid"]
                self.green()
                for _ in range(3):
                    self.assertIsNone(self.round())
                self.assertEqual("MIDDLE" in self.merged(), not again and state == "APPROVED")
                self.assertEqual(len(self.events("reopen")), int(not again and state == "CHANGES_REQUESTED"))
                self.assertEqual(sum("comment via PR #6" in row["message"] for row in self.events("note")),
                                 int(not again and state == "COMMENTED"))
                self.assertIn("review:70", self.bus_state()["processed_review_ids"])
                if again:
                    self.assertEqual((self.card("MIDDLE")["status"], self.card("MIDDLE")["candidate_generation"]),
                                     ("review", generation))
                    self.assertEqual(len(self.events("github_review_not_applied")), 1)
                    self.review("MIDDLE", 72, state)
                    self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE")["status"], self.REVIEW_RESULTS[state])

    def test_a_review_of_a_handoff_found_while_another_is_applied_waits_for_it(self):
        """The first review finds the card handed off again with the commit of the second."""
        for state, again in itertools.product(self.REVIEW_RESULTS, (True, False)):
            with self.subTest(state=state, again=again):
                self.build()
                self.hand_off_all(middle_status="review")
                self.review("MIDDLE", 70, "COMMENTED")
                old = self.hubs["MIDDLE"].pr["headRefOid"]
                self.new_head()
                self.review("MIDDLE", 71, state)
                new, self.hubs["MIDDLE"].pr["headRefOid"] = self.hubs["MIDDLE"].pr["headRefOid"], old

                def hand_off():
                    self.now += timedelta(seconds=5)
                    self.hubs["MIDDLE"].pr["headRefOid"] = new
                    self.handoff("MIDDLE")

                done = self.once("note", hand_off)
                self.assertIsNone(self.round())
                self.assertEqual((done, self.bus_state()["processed_review_ids"]), ([True], []))
                self.now += timedelta(seconds=5)
                if again:
                    self.handoff("MIDDLE")
                self.green()
                for _ in range(3):
                    self.assertIsNone(self.round())
                self.assertEqual("MIDDLE" in self.merged(), not again and state == "APPROVED")
                self.assertEqual(self.card("MIDDLE")["status"] == "in_progress", not again and state == "CHANGES_REQUESTED")
                self.assertEqual(sum("comment via PR #6" in row["message"] for row in self.events("note")),
                                 int(not again and state == "COMMENTED"))
                self.assertEqual(len(self.events("github_review_not_applied")), 1 + again)

    def test_a_review_that_two_pages_repeat_counts_once(self):
        for state, second in itertools.product(self.REVIEW_RESULTS, ("same", "other id", "dismissed")):
            with self.subTest(state=state, second=second):
                self.build()
                self.hand_off_all(middle_status="review" if state == "APPROVED" else "integrating")
                for number in range(200, 299):
                    self.review("MIDDLE", number, "DISMISSED")
                self.review("MIDDLE", 70, state)
                self.review("MIDDLE", 71 if second == "other id" else 70, "DISMISSED" if second == "dismissed" else state)
                self.assertIsNone(self.round())
                counted = {"same": 1, "other id": 2 if state == "COMMENTED" else 1, "dismissed": 0}[second]
                checked = (state, second) in {("COMMENTED", "same"), ("COMMENTED", "other id"), ("COMMENTED", "dismissed"),
                                              ("CHANGES_REQUESTED", "dismissed"), ("APPROVED", "same"), ("APPROVED", "other id")}
                self.assert_other_cards_were_served(extra=["MIDDLE"] * checked)
                applied = {"APPROVED": "github_candidate_approved", "CHANGES_REQUESTED": "github_review_changes_requested",
                           "COMMENTED": "note"}[state]
                self.assertEqual(len(self.events(applied)), counted)
                used = self.bus_state()["processed_review_ids"]
                self.assertEqual(used.count("review:70"), 1)

    def test_a_comment_that_two_pages_repeat_counts_once(self):
        for author in (True, False):
            with self.subTest(author=author):
                self.build()
                self.hand_off_all(middle_status="review")
                self.assertIsNone(self.round())
                self.now += timedelta(seconds=5)
                for _ in range(2):
                    self.comment("MIDDLE", 80, "/approve", **({} if author else {"user": None}))
                self.assertIsNone(self.round())
                for row in self.hubs["MIDDLE"].comments:
                    row["user"] = {"login": "human"}
                for _ in range(2):
                    self.assertIsNone(self.round())
                self.assertEqual((self.card("MIDDLE")["status"], len(self.posted)), ("integrating", 1))
                self.assertEqual(self.bus_state()["waiting_commands"], [])

    def test_a_command_without_a_usable_time_never_touches_a_candidate(self):
        """Nothing tells whether it is older than the candidate, so its sender is asked to send it again."""
        no_time = ({}, {"updated_at": "unknown"}, {"updated_at": "unknown", "created_at": "unknown"}, {"created_at": None})
        for (body, status), change, (times, usable) in itertools.product(
                self.COMMANDS_ON_A_CANDIDATE, ("new head", "same head", None),
                (*((times, False) for times in no_time), ({"created_at": True}, True),
                 ({"updated_at": "unknown", "created_at": True}, True))):
            with self.command_case(body, status, "LAST", change, times=times) as text:
                self.now += timedelta(seconds=5)
                self.comment("LAST", 80, "/status middle")
                self.comment("LAST", 81, text)
                for row in self.hubs["LAST"].comments:
                    row.pop("updated_at")
                    row.update({key: self.clock() if value is True else value for key, value in times.items()})
                self.now += timedelta(seconds=5)
                self.change_middle(change)
                self.green()
                self.assert_command_settled(body, status, change or not usable and "no time", "issue:81", 31)
                answers = {key: text for _, text in self.posted for key in (80, 81) if f"reply-to issue:{key} " in text}
                self.assertNotIn("not applied", answers[80])
                self.assertEqual("GitHub gave no time" in answers[81], not usable)

    def test_a_command_that_gets_its_author_and_time_later_is_applied(self):
        with self.command_case("/approve", "review", "MIDDLE", None) as text:
            self.now += timedelta(seconds=5)
            self.comment("MIDDLE", 81, text, user=None)
            row, = self.hubs["MIDDLE"].comments
            written_at = row.pop("updated_at")
            self.assertIsNone(self.round())
            self.assertEqual((self.card("MIDDLE")["status"], self.posted), ("review", []))
            row.update(user={"login": "human"}, updated_at=written_at)
            self.assert_command_settled("/approve", "review", None, "issue:81", 31)

    @contextlib.contextmanager
    def stops(self, name, when, before=False):
        """The process ends at the first call of this `github_bus` function that `when` names, before or after its work."""
        real, stopped = getattr(github_bus, name), []

        def call(*args, **kwargs):
            wanted = not stopped and when(*args)
            if wanted:
                stopped.append(True)
            if wanted and before:
                raise KeyboardInterrupt
            try:
                return real(*args, **kwargs)
            finally:
                if wanted:
                    raise KeyboardInterrupt

        with mock.patch.object(github_bus, name, side_effect=call), self.assertRaises(KeyboardInterrupt):
            yield
        self.assertEqual(stopped, [True])

    def test_a_refused_command_is_not_tried_again_when_the_process_ends(self):
        """The locked board shows PR #8; the card is back on PR #6 when the bus starts again."""
        def refusal(_config, row):
            return row["type"] == "github_board_update_refused"

        stops = {"before the log": ("write_activity_log", refusal, True), "after the log": ("write_activity_log", refusal),
                 "after the lock": ("run_card_transaction", lambda _config, command, *_: command in ("approve", "reopen")),
                 "at the reply": ("post_replies", lambda _config, _state, _repo, replies: bool(replies), True)}
        for (moment, stop), (body, status), sent_on in itertools.product(
                stops.items(), self.COMMANDS_ON_A_CANDIDATE, ("LAST", "MIDDLE")):
            if (body, status) == ("/deny", "integrating"):
                continue  # Only a note, which leaves the candidate as it is.
            with self.command_case(body, status, sent_on, "other PR", moment=moment) as text:
                self.now += timedelta(seconds=5)
                self.comment(sent_on, 80, text)
                self.once("approve" if (body, status) == ("/approve", "review") else "reopen", self.rebind)
                with self.stops(*stop):
                    self.round()
                self.assertEqual([item["key"] for item in self.bus_state()["waiting_commands"]], [])
                self.now += timedelta(seconds=5)
                self.rebind_back()
                self.assertEqual(self.posted, [])
                kept = [self.card("MIDDLE").get(key) for key in ("status", "candidate_sha", "candidate_generation", "reviewed_sha")]
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                for _ in range(3):
                    self.assertIsNone(self.round(301))
                self.assertEqual([self.card("MIDDLE").get(key) for key in (
                    "status", "candidate_sha", "candidate_generation", "reviewed_sha")], kept)
                self.assertEqual((self.resumed, self.events("github_issue_command_applied")), ([], []))
                (_, answer), = self.posted
                self.assertIn("may not have been applied to" if moment == "after the lock" else "was not applied to", answer)
                self.assertIn("reply-to issue:80 ", answer)
                # Sent again for the PR the card names now, it counts.
                self.comment(sent_on, 81, text)
                self.assert_command_settled(body, status, None, "issue:81", 31)

    def test_an_applied_command_is_not_applied_again_when_the_process_ends(self):
        def applied(_config, row):
            return row["type"] == "github_issue_command_applied"

        stops = {"before the log": ("write_activity_log", applied, True), "after the log": ("write_activity_log", applied),
                 "after the lock": ("run_card_transaction", lambda _config, command, *_: command in ("approve", "reopen", "note"))}
        for (moment, stop), (body, status) in itertools.product(stops.items(), self.COMMANDS_ON_A_CANDIDATE):
            with self.command_case(body, status, "LAST", None, moment=moment) as text:
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                self.now += timedelta(seconds=5)
                self.comment("LAST", 80, text)
                with self.stops(*stop):
                    self.round()
                card, resumed = self.card("MIDDLE"), list(self.resumed)
                written = len(self.events("approve", "reopen", "note", "candidate_approved"))
                for _ in range(3):
                    self.assertIsNone(self.round(301))
                self.assertEqual((self.card("MIDDLE")["status"], self.resumed), (card["status"], resumed))
                self.assertEqual(len(self.events("approve", "reopen", "note", "candidate_approved")), written)
                (_, answer), = self.posted
                self.assertNotIn("was not applied", answer)
                self.assertEqual("may not have been applied" in answer, moment == "after the lock")

    def test_a_command_refused_for_its_branch_stays_refused_when_the_process_ends(self):
        for body, status in self.COMMANDS_ON_A_CANDIDATE:
            if (body, status) == ("/deny", "integrating"):
                continue
            with self.command_case(body, status, "LAST", "branch") as text:
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                self.now += timedelta(seconds=5)
                self.comment("LAST", 80, text)
                branch, self.hubs["MIDDLE"].pr["headRefName"] = self.hubs["MIDDLE"].pr["headRefName"], "claude/other"
                with self.stops("write_activity_log", lambda _config, row: row.get("operation") == f"{body}"):
                    self.round()
                self.hubs["MIDDLE"].pr["headRefName"] = branch
                self.assert_command_settled(body, status, "branch", "issue:80")

    def test_a_resume_that_was_queued_is_not_queued_again_when_the_process_ends(self):
        self.hand_off_all(middle_status="review")
        self.assertIsNone(self.round())
        self.now += timedelta(seconds=5)
        self.comment("LAST", 80, "/resume codex")
        with self.stops("queue_resume_for_agent", lambda *_: True):
            self.round()
        self.assertEqual(len(self.resumed), 1)
        for _ in range(2):
            self.assertIsNone(self.round(301))
        self.assertEqual((len(self.resumed), len(self.posted)), (1, 1))

    REVIEW_TIMES = ("after", "before", "same second", "no time", "unknown time")

    def test_a_review_counts_for_the_handoff_it_was_submitted_for_when_the_same_sha_comes_again_while_it_is_read(self):
        for given, state, approved, known in itertools.product(
                self.REVIEW_TIMES, self.REVIEW_RESULTS, (True, False), (True, False)):
            with self.subTest(given=given, state=state, approved=approved, known=known):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.hand_off_all(middle_status="review")

                def submit():
                    at = {"no time": {"submitted_at": None}, "unknown time": {"submitted_at": "unknown"}}.get(given, {"submitted_at": self.clock()})
                    self.review("MIDDLE", 70, state, **at, **({} if known else {"commit_id": None}))

                def hand_off():
                    self.now += timedelta(seconds=5)
                    if given == "before":
                        submit()
                        self.now += timedelta(seconds=5)
                    self.handoff("MIDDLE")
                    if given == "same second":
                        submit()
                    self.now += timedelta(seconds=5)
                    if approved:
                        self.approve("MIDDLE")
                    self.now += timedelta(seconds=5)
                    if given in ("after", "no time", "unknown time"):
                        submit()

                self.when(lambda args: "/pulls/6/reviews" in args[1], hand_off)
                self.assertIsNone(self.round())
                self.assert_other_cards_were_served()
                self.offline = None
                generation = self.card("MIDDLE")["candidate_generation"]
                self.hubs["MIDDLE"].reviews[0]["commit_id"] = self.hubs["MIDDLE"].pr["headRefOid"]
                self.green()
                for _ in range(3):
                    self.assertIsNone(self.round(301))
                counts = given == "after"
                objected = state == "CHANGES_REQUESTED"
                unclear = not counts and given != "before"
                self.assertEqual("MIDDLE" in self.merged(),
                                 (approved or (counts and state == "APPROVED")) and not (objected and (counts or unclear)))
                self.assertNotIn("MIDDLE", self.dispatched())
                self.assertEqual(self.card("MIDDLE")["status"] == "in_progress", counts and objected)
                self.assertEqual(sum("comment via PR #6" in row["message"] for row in self.events("note")),
                                 int(counts and state == "COMMENTED"))
                if not counts:
                    self.assertEqual(self.card("MIDDLE")["candidate_generation"], generation)
                    self.assertEqual(len(self.events("github_review_not_applied")), 1)
                if unclear and objected:
                    # It holds this handoff only until somebody says what it is worth.
                    self.hubs["MIDDLE"].reviews[0]["state"] = "DISMISSED"
                    for _ in range(2):
                        self.assertIsNone(self.round())
                    self.assertEqual("MIDDLE" in self.merged(), approved)
                    self.assertEqual(len(self.events("github_review_not_applied")), 1)

    def test_a_review_read_as_the_process_ends_is_told_apart_by_its_time(self):
        """It is saved, and the same SHA was handed off again before the reviews were read or is right after the process ended."""
        for state, given in itertools.product(self.REVIEW_RESULTS, ("for the new handoff", "for the old one")):
            with self.subTest(state=state, given=given):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.hand_off_all(middle_status="review")

                def hand_off():
                    self.now += timedelta(seconds=5)
                    self.handoff("MIDDLE")

                def submit():
                    self.now += timedelta(seconds=5)
                    if given == "for the new handoff":
                        hand_off()
                        self.now += timedelta(seconds=5)
                    self.review("MIDDLE", 70, state, submitted_at=self.clock())
                    saved.append(True)

                saved = []
                self.when(lambda args: "/pulls/6/reviews" in args[1], submit)
                with self.stops("persist_bus_state", lambda *_: bool(saved)):
                    self.round()
                self.offline = None
                if given == "for the old one":
                    hand_off()
                self.now += timedelta(seconds=5)
                self.approve("MIDDLE")
                self.green()
                for _ in range(3):
                    self.assertIsNone(self.round(301))
                new = given == "for the new handoff"
                self.assertEqual("MIDDLE" in self.merged(), not (new and state == "CHANGES_REQUESTED"))
                self.assertEqual(sum("via PR #6 by @human" in row["message"] for row in self.events("note", "reopen")),
                                 int(new and state != "APPROVED"))
                self.assertEqual(len(self.events("github_review_not_applied")), int(not new))

    def test_an_unclear_change_request_no_longer_holds_the_handoff_after_it(self):
        self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
        self.hand_off_all(middle_status="review")

        def hand_off():
            self.now += timedelta(seconds=5)
            self.handoff("MIDDLE")
            self.review("MIDDLE", 70, "CHANGES_REQUESTED", submitted_at=self.clock())
            self.approve("MIDDLE")

        self.when(lambda args: "/pulls/6/reviews" in args[1], hand_off)
        self.green()
        for _ in range(3):
            self.assertIsNone(self.round())
        self.assertEqual((self.card("MIDDLE")["status"], self.merged()), ("integrating", ["FIRST"]))
        self.now += timedelta(seconds=5)
        self.handoff("MIDDLE")
        self.approve("MIDDLE")
        for _ in range(2):
            self.assertIsNone(self.round())
        self.assertEqual((self.merged(), len(self.events("github_review_not_applied"))), (["FIRST", "MIDDLE"], 1))

    def test_a_review_of_a_handoff_that_was_taken_back_while_it_was_read_does_not_hold_the_next(self):
        for state in self.REVIEW_RESULTS:
            with self.subTest(state=state):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.hand_off_all(middle_status="review")

                def hand_off_and_reopen():
                    self.now += timedelta(seconds=5)
                    self.handoff("MIDDLE")
                    self.now += timedelta(seconds=5)
                    self.review("MIDDLE", 70, state, submitted_at=self.clock())
                    self.now += timedelta(seconds=5)
                    self.call("MIDDLE", "reopen", "more", actor="Codex2")

                self.when(lambda args: "/pulls/6/reviews" in args[1], hand_off_and_reopen)
                self.green()
                self.assertIsNone(self.round())
                self.now += timedelta(seconds=5)
                self.handoff("MIDDLE")
                self.approve("MIDDLE")
                for _ in range(2):
                    self.assertIsNone(self.round())
                self.assertEqual((self.merged(), len(self.events("github_review_not_applied"))), (["FIRST", "MIDDLE"], 1))
                self.assertEqual(sum("via PR #6" in row["message"] for row in self.events("note", "reopen")), 0)

    def test_a_change_request_between_a_handoff_and_a_reassignment_still_holds(self):
        """The board lists the reassignment as a handoff too, so the last one listed is not the candidate's own."""
        self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
        self.hand_off_all(middle_status="review")

        def hand_off():
            self.now += timedelta(seconds=5)
            self.handoff("MIDDLE")
            self.now += timedelta(seconds=5)
            self.review("MIDDLE", 70, "CHANGES_REQUESTED", submitted_at=self.clock())
            self.now += timedelta(seconds=5)
            state = json.loads(self.board.read_text())
            state["handoffs"].append({"task_id": "MIDDLE", "from": "Codex", "to": "Codex2", "message": "reassigned",
                                      "status": "pending", "created_at": self.clock()})
            self.board.write_text(json.dumps(state))
            self.approve("MIDDLE")

        self.when(lambda args: "/pulls/6/reviews" in args[1], hand_off)
        self.green()
        for _ in range(3):
            self.assertIsNone(self.round())
        self.assertEqual(self.merged(), ["FIRST"])

    def test_a_comment_edited_between_two_pages_counts_once_as_it_is_now(self):
        """The copies come in either order, with or without an author on one of them."""
        for first, last, order, unsigned in itertools.product(
                ("/approve", "/deny", "/retry"), ("/approve", "/deny", "/retry", "/status", "hello"), (1, -1), (None, 0, 1)):
            if first == last:
                continue
            with self.command_case(first, "review", "LAST", last, order=order, unsigned=unsigned) as text:
                self.now += timedelta(seconds=5)
                for number in range(200, 299):
                    self.comment("LAST", number, "hello")
                copies = []
                for body in (text, last if last == "hello" else f"{last} middle"):
                    self.comment("LAST", 80, body)
                    copies.append(self.hubs["LAST"].comments.pop())
                    self.now += timedelta(seconds=5)
                if unsigned is not None:
                    copies[unsigned]["user"] = None
                self.hubs["LAST"].comments += copies[::order]
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                for _ in range(3):
                    self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], {"/approve": "integrating", "/status": "review", "hello": "review"}.get(
                    last, "in_progress"))
                self.assertEqual((self.resumed, len(self.posted)), (["MIDDLE"] * (last == "/retry"), int(last != "hello")))
                self.assertEqual(self.bus_state()["waiting_commands"], [])
                self.assertEqual(self.bus_state()["processed_comment_ids"].count("issue:80"), 1)

    def test_copies_of_a_comment_that_contradict_each_other_change_nothing_until_they_agree(self):
        now, later = {}, {"later": True}
        cases = {
            "same time": (("/approve", now), ("/deny", now)),
            "one without time": (("/approve", {"updated_at": "unknown"}), ("/deny", now)),
            "the other without time": (("/approve", now), ("/deny", {"updated_at": "unknown"})),
            "none with time": (("/approve", {"updated_at": "unknown"}), ("/retry", {"updated_at": "unknown"})),
            "newest without text": (("/approve", now), ("", later)),
            "text without time": (("/approve", {"updated_at": "unknown"}), ("", now)),
            "no text at all": (("", {"updated_at": "unknown"}), ("", {"updated_at": "unknown"})),
            "two authors": (("/approve", now), ("/approve", {"user": {"login": "stranger"}})),
        }
        for (name, copies), order in itertools.product(cases.items(), (1, -1)):
            with self.command_case("/approve", "review", "LAST", name, order=order):
                self.now += timedelta(seconds=5)
                rows = self.hubs["LAST"].comments
                for body, fields in copies:
                    fields = dict(fields)
                    self.now += timedelta(seconds=5 * bool(fields.pop("later", None)))
                    self.comment("LAST", 80, body and f"{body} middle", **{"created_at": self.clock(), **fields})
                rows[:] = rows[::order]
                # GitHub's filter by time is not what is tested here.
                gh = self.gh
                with mock.patch.object(github_bus, "run_gh", side_effect=lambda args, **kwargs: gh(
                        [part.partition("&since=")[0] for part in args], **kwargs)):
                    for _ in range(3):
                        self.assertIsNone(self.round())
                    self.assertEqual((self.card("MIDDLE")["status"], self.resumed, self.posted), ("review", [], []))
                    self.assertEqual(len(self.events("github_comment_unclear")), int(name not in ("newest without text", "no text at all")))
                    self.assertEqual(self.merged(), ["FIRST"])
                    rows[:] = [{"id": 80, "body": "/approve middle", "user": {"login": "human"}, "updated_at": self.clock()}]
                    for _ in range(2):
                        self.assertIsNone(self.round())
                self.assertEqual((self.card("MIDDLE")["status"], len(self.posted)), ("integrating", 1))

    def test_copies_of_a_comment_with_the_same_text_complete_each_other(self):
        for missing in ("updated_at", "user", "body"):
            for order in (1, -1):
                with self.command_case("/approve", "review", "LAST", missing, order=order):
                    self.now += timedelta(seconds=5)
                    for _ in range(2):
                        self.comment("LAST", 80, "/approve middle", created_at=self.clock())
                    self.hubs["LAST"].comments[::order][0][missing] = "unknown" if missing == "updated_at" else None
                    gh = self.gh
                    with mock.patch.object(github_bus, "run_gh", side_effect=lambda args, **kwargs: gh(
                            [part.partition("&since=")[0] for part in args], **kwargs)):
                        for _ in range(2):
                            self.assertIsNone(self.round())
                    self.assertEqual((self.card("MIDDLE")["status"], len(self.posted)), ("integrating", 1))
                    self.assertNotIn("not applied", self.posted[0][1])

    EARLIER_HANDOFFS = ("wrong branch", "unusable link", "never seen", "during the round")

    def hand_off_same_sha_twice(self, first, submit):
        """MIDDLE's SHA is handed off, `submit` runs, and it is handed off again before its reviews were ever read.

        `submit` returns true when the second handoff has to come at once.
        """
        if first in ("wrong branch", "unusable link"):
            # The bus saw this handoff and could not read the reviews of its PR.
            self.hand_off_all("codex2/middle" if first == "wrong branch" else None, "review")
            if first == "unusable link":
                self.bind(0, link=self.UNCLEAR_LINKS[0])
            self.assertIsNone(self.round())
            if not submit():
                self.assertIsNone(self.round())
            self.assertEqual(self.events("github_candidate_approved", "reopen"), [])
            self.handoff("MIDDLE")
            return
        self.hand_off_all(middle_status="review")
        if first == "never seen":
            self.now += timedelta(seconds=5)
            submit()
            self.handoff("MIDDLE")
            return

        def act():
            self.now += timedelta(seconds=5)
            submit()
            self.handoff("MIDDLE")

        self.when(lambda args: "/pulls/5/reviews" in args[1], act)
        self.assertIsNone(self.round())
        self.offline = None

    def test_a_review_submitted_for_an_earlier_handoff_of_the_same_sha_does_not_count_for_this_one(self):
        """It is read for the first time once the same SHA was handed off again; only its time tells them apart."""
        for first, given, state, logged in itertools.product(
                self.EARLIER_HANDOFFS, ("before", "same second", "no time", "after"), self.REVIEW_RESULTS, (True, False)):
            if not logged and (first != "wrong branch" or given not in ("before", "after")):
                continue
            approved = state != "APPROVED"
            with self.subTest(first=first, given=given, state=state, logged=logged):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}

                def submit():
                    if given in ("before", "no time"):
                        self.review("MIDDLE", 70, state, submitted_at=self.clock() if given == "before" else None)
                    self.now += timedelta(seconds=5)
                    if given == "same second":
                        self.review("MIDDLE", 70, state, submitted_at=self.clock())
                    return given == "same second"

                self.hand_off_same_sha_twice(first, submit)
                self.now += timedelta(seconds=5)
                if approved:
                    self.approve("MIDDLE")
                if given == "after":
                    self.review("MIDDLE", 70, state, submitted_at=self.clock())
                if not logged:
                    log = self.root / "ai-activity-log.jsonl"
                    log.write_text("".join(line for line in log.read_text().splitlines(True) if '"candidate_handoff"' not in line))
                before = self.card("MIDDLE")
                self.green()
                for _ in range(3):
                    self.assertIsNone(self.round())
                card = self.card("MIDDLE")
                counts, objected = given == "after", state == "CHANGES_REQUESTED"
                # Without the log it is still known: the bus saw the earlier handoff after that review was submitted.
                unclear = given in ("same second", "no time")
                self.assertEqual("MIDDLE" in self.merged(),
                                 (approved or (counts and state == "APPROVED")) and not (objected and (counts or unclear)))
                self.assertEqual(card["status"] == "in_progress", counts and objected)
                self.assertEqual(self.dispatched().count("MIDDLE"), 0)
                if not counts:
                    self.assertEqual(card["candidate_generation"], before["candidate_generation"])
                    self.assertEqual(self.events("github_candidate_approved", "reopen"), [])
                    self.assertEqual(sum("via PR #6" in row["message"] for row in self.events("note")), 0)
                    self.assertEqual(len(self.events("github_review_not_applied")), 1)

    def test_a_review_first_read_for_a_later_handoff_counts_when_it_was_given_for_it(self):
        """The PR returns to its branch, a pending review is submitted, or its commit was not the candidate when it was given."""
        for case, (state, result) in itertools.product(
                ("branch is back", "pending", "first handoff", "another candidate in between"), self.REVIEW_RESULTS.items()):
            with self.subTest(case=case, state=state):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                hub = self.hubs["MIDDLE"]
                tick = lambda: setattr(self, "now", self.now + timedelta(seconds=5))
                if case == "first handoff":
                    self.review("MIDDLE", 70, state, submitted_at=self.clock())
                    tick()
                self.hand_off_all(middle_status="review")
                if case == "pending":
                    self.review("MIDDLE", 70, "PENDING")
                if case != "first handoff":
                    self.assertIsNone(self.round())
                    self.handoff("MIDDLE")
                    tick()
                if case == "branch is back":
                    hub.pr["headRefName"] = "other/middle"
                    self.assertIsNone(self.round())
                    self.review("MIDDLE", 70, state, submitted_at=self.clock())
                    self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE")["status"], "review")
                    hub.pr["headRefName"] = "claude/middle"
                elif case == "pending":
                    hub.reviews[0].update(state=state, submitted_at=self.clock())
                elif case == "another candidate in between":
                    sha = hub.pr["headRefOid"]
                    self.new_head()
                    self.handoff("MIDDLE")
                    tick()
                    self.review("MIDDLE", 70, state, submitted_at=self.clock(), commit_id=sha)
                    tick()
                    hub.pr["headRefOid"] = sha
                    self.handoff("MIDDLE")
                for _ in range(2):
                    self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], result)
                self.assertEqual(self.bus_state()["processed_review_ids"], ["review:70"])
                self.assertEqual(self.events("github_review_not_applied"), [])

    def test_a_handoff_the_board_could_not_save_takes_no_review_from_the_one_before(self):
        """Its line stays in the activity log although the card was rolled back."""
        for state, result in self.REVIEW_RESULTS.items():
            with self.subTest(state=state):
                self.build()
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                self.hand_off_all(middle_status="review")
                self.now += timedelta(seconds=5)
                self.review("MIDDLE", 70, state)
                self.now += timedelta(seconds=5)
                line = {**self.events("candidate_handoff")[1], "ts": self.clock()}
                self.assertEqual(line["task_id"], "MIDDLE")
                with (self.root / "ai-activity-log.jsonl").open("a") as log:
                    log.write(json.dumps(line) + "\n")
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], result)

    OBJECTIONS = ("unclear", "after the handoff", "refused", "no author", "no commit", "no state", "offline")

    def object_and_lose_it(self, seen, rows=0):
        """MIDDLE is approved. GitHub gives a change request that is not settled in that round, and leaves it out from then on."""
        self.build()
        self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
        self.hand_off_all(middle_status="review")
        for number in range(1000, 1000 + rows):
            self.review("MIDDLE", number, "DISMISSED")
        fields = {"no author": {"user": None}, "no commit": {"commit_id": None}, "no state": {"state": None}}.get(seen, {})

        def act():
            self.now += timedelta(seconds=5)
            self.handoff("MIDDLE")
            if seen != "unclear":
                self.now += timedelta(seconds=5)
            self.review("MIDDLE", 70, "CHANGES_REQUESTED", submitted_at=self.clock())
            self.now += timedelta(seconds=5)
            self.approve("MIDDLE")

        if seen in ("unclear", "after the handoff"):
            self.when(lambda args: "/pulls/6/reviews" in args[1], act)
        else:
            act()
            self.hubs["MIDDLE"].reviews[-1].update(fields)
        if seen == "refused":
            self.refuse = {"MIDDLE": ("reopen",)}
        if seen == "offline":
            self.when(lambda args: "/pulls/6/reviews" in args[1], lambda: lambda args: args[:3] == ["pr", "view", "6"])
        self.round()
        self.refuse, self.offline = {}, None
        if seen == "unclear":
            self.assertIsNone(self.round())
        self.assertEqual((self.card("MIDDLE")["status"], "MIDDLE" in self.merged()), ("integrating", False))
        return {**self.hubs["MIDDLE"].reviews.pop(), "user": {"login": "human"}, "state": "CHANGES_REQUESTED",
                "commit_id": self.hubs["MIDDLE"].pr["headRefOid"]}

    def test_a_change_request_that_was_seen_still_holds_when_github_leaves_it_out(self):
        for seen, green, rows in itertools.product(self.OBJECTIONS, (True, False), (0, 100)):
            if rows and seen not in ("unclear", "after the handoff"):
                continue
            with self.subTest(seen=seen, green=green, rows=rows):
                lost = self.object_and_lose_it(seen, rows)
                if green:
                    self.green()
                for _ in range(3):
                    self.assertIsNone(self.round(301))
                    self.assertEqual((self.card("MIDDLE")["status"], self.merged()), ("integrating", ["FIRST"]))
                self.assertEqual(self.dispatched(), ["LAST"])
                self.assertEqual(len(self.events("github_change_request_missing")), 1)
                # It is back: it counts for the handoff it was given for.
                self.hubs["MIDDLE"].reviews.append(lost)
                for _ in range(2):
                    self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], "integrating" if seen == "unclear" else "in_progress")
                self.assertEqual((self.merged(), self.dispatched()), (["FIRST"], ["LAST"]))

    def test_a_change_request_that_github_leaves_out_holds_nothing_else(self):
        """It is dismissed, the candidate is handed off again, the card names another PR, or it was never a reviewer's."""
        for seen, change in itertools.product(self.OBJECTIONS, ("dismissed", "handed off again", "other PR")):
            with self.subTest(seen=seen, change=change):
                lost = self.object_and_lose_it(seen)
                self.now += timedelta(seconds=5)
                if change == "dismissed":
                    self.hubs["MIDDLE"].reviews.append({**lost, "state": "DISMISSED"})
                elif change == "handed off again":
                    self.handoff("MIDDLE")
                    self.approve("MIDDLE")
                else:
                    self.rebind()
                self.green()
                for _ in range(3):
                    self.assertIsNone(self.round(301))
                self.assertEqual(self.merged(), ["FIRST", "MIDDLE"])

    def test_a_change_request_of_someone_else_or_another_commit_holds_nothing_when_it_is_left_out(self):
        for fields in ({"user": {"login": "stranger"}}, {"commit_id": "e" * 40}):
            with self.subTest(fields=fields):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.hand_off_all()
                self.green()
                self.review("MIDDLE", 70, "CHANGES_REQUESTED", submitted_at=self.clock(), **fields)
                self.when(lambda args: "/pulls/6/reviews" in args[1], lambda: lambda args: args[:3] == ["pr", "view", "6"])
                self.round()
                self.offline = None
                self.hubs["MIDDLE"].reviews.clear()
                self.assertIsNone(self.round(301))
                self.assertEqual(self.merged(), ["FIRST", "MIDDLE"])

    def test_a_change_request_of_the_next_commit_holds_that_candidate_when_it_is_left_out(self):
        self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
        self.hand_off_all(middle_status="review")
        old = self.hubs["MIDDLE"].pr["headRefOid"]
        self.new_head()
        self.review("MIDDLE", 70, "CHANGES_REQUESTED", submitted_at=self.clock())
        new, self.hubs["MIDDLE"].pr["headRefOid"] = self.hubs["MIDDLE"].pr["headRefOid"], old
        self.assertIsNone(self.round())
        self.hubs["MIDDLE"].pr["headRefOid"] = new
        self.handoff("MIDDLE")
        self.approve("MIDDLE")
        lost = self.hubs["MIDDLE"].reviews.pop()
        self.green()
        for _ in range(2):
            self.assertIsNone(self.round())
        self.assertEqual(self.merged(), ["FIRST"])
        self.hubs["MIDDLE"].reviews.append(lost)
        self.assertIsNone(self.round())
        self.assertEqual(self.card("MIDDLE")["status"], "in_progress")

    def tick(self):
        self.now += timedelta(seconds=5)

    def first_handoff(self, seen=True):
        """MIDDLE waits for its reviewer; its PR is on another branch, so none of its reviews was read yet."""
        self.build()
        self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
        self.hand_off_all("codex2/middle", "review")
        if seen:
            self.assertIsNone(self.round())
        self.tick()
        return self.hubs["MIDDLE"].pr["headRefOid"]

    def failed_handoff(self):
        """The board cannot be saved, and the activity log keeps the handoff."""
        path = Path(self.config["paths"]["status_file"]).resolve().parent
        module = github_bus._load_task_board_module(path, github_bus.TASK_BOARD_SCRIPT)
        before = self.card("MIDDLE")
        with mock.patch.object(module, "write_current_work", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(AssertionError):
                self.handoff("MIDDLE")
        self.assertEqual(self.card("MIDDLE"), before)
        self.assertEqual(self.events("candidate_handoff")[-1]["candidate_sha"], self.hubs["MIDDLE"].pr["headRefOid"])

    def rotate_log(self):
        with mock.patch.object(common, "ACTIVITY_LOG_MAX_BYTES", 1), mock.patch.object(common, "ACTIVITY_LOG_KEEP_LINES", 1):
            for _ in range(2):
                common.write_activity_log(self.config, {"type": "test_rotation", "task_id": "LAST", "message": "rotate"})
        self.assertEqual(self.events("candidate_handoff"), [])

    def assert_review_was_for_an_earlier_handoff(self, said=1):
        """Nothing of the review reaches this handoff, however often GitHub is asked."""
        before = self.card("MIDDLE")
        for _ in range(2):
            self.assertIsNone(self.round())
        card = self.card("MIDDLE")
        self.assertEqual((card["status"], card["candidate_generation"]), ("review", before["candidate_generation"]))
        self.assertNotIn(" via PR #6", card["next"])
        self.assertEqual((self.dispatched().count("MIDDLE"), {"MIDDLE", "OLD"} & set(self.merged())), (0, set()))
        self.assertEqual(self.events("github_candidate_approved", "reopen"), [])
        self.assertEqual(len(self.events("github_review_not_applied")), said)

    def test_a_review_for_an_earlier_handoff_stays_one_while_the_card_names_another_pr(self):
        for state, change in itertools.product(self.REVIEW_RESULTS, ("unusable link", "other PR")):
            with self.subTest(state=state, change=change):
                self.first_handoff()
                self.review("MIDDLE", 70, state)
                self.tick()
                self.handoff("MIDDLE")
                self.when(lambda args: "/pulls/6/reviews" in args[1], lambda: (
                    self.rebind() if change == "other PR" else self.bind(0, link=self.UNCLEAR_LINKS[0])))
                self.assertIsNone(self.round())
                self.offline = None
                self.tick()
                if change == "other PR":
                    self.rebind_back()
                else:
                    self.bind(6)
                    self.green()
                self.assert_review_was_for_an_earlier_handoff()

    def test_a_review_whose_commit_is_known_late_is_told_apart_by_its_time_too(self):
        """Submitted for the first handoff of A and read without its commit while B was the candidate."""
        for state, given in itertools.product(self.REVIEW_RESULTS, ("for the first", "for the next")):
            with self.subTest(state=state, given=given):
                sha = self.first_handoff()
                if given == "for the first":
                    self.review("MIDDLE", 70, state)
                    self.tick()
                self.new_head()
                self.handoff("MIDDLE")
                if given == "for the next":
                    self.tick()
                    self.review("MIDDLE", 70, state)
                row, = self.hubs["MIDDLE"].reviews
                row["commit_id"] = None
                self.assertIsNone(self.round())
                self.tick()
                self.hubs["MIDDLE"].pr["headRefOid"] = row["commit_id"] = sha
                self.handoff("MIDDLE")
                if given == "for the first":
                    self.green()
                    self.assert_review_was_for_an_earlier_handoff()
                else:
                    self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE")["status"], self.REVIEW_RESULTS[state])
                    self.assertEqual(self.bus_state()["processed_review_ids"], ["review:70"])

    def test_a_handoff_the_board_could_not_save_does_not_come_between_two_of_the_same_sha(self):
        """With the board's list of handoffs full, it cannot be told from one that was saved: nothing is applied then either."""
        for state, saved, full, green in itertools.product(self.REVIEW_RESULTS, (False, True), (False, True), (True, False)):
            if saved and (full or green):
                continue
            with self.subTest(state=state, saved=saved, full=full, green=green):
                sha = self.first_handoff()
                self.config["supervisor"] = {"handoff_keep_count": 0 if full else 200}
                self.new_head()
                if saved:
                    self.handoff("MIDDLE")
                else:
                    self.failed_handoff()
                self.tick()
                self.hubs["MIDDLE"].pr["headRefOid"] = sha
                self.review("MIDDLE", 70, state)
                self.tick()
                self.handoff("MIDDLE")
                if green:
                    self.green()
                if saved:
                    self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE")["status"], self.REVIEW_RESULTS[state])
                    self.assertEqual(self.events("github_review_not_applied"), [])
                else:
                    self.assert_review_was_for_an_earlier_handoff()

    def test_a_review_from_before_the_activity_log_begins_counts_only_for_a_handoff_that_is_known(self):
        """The handoff it was submitted for is no longer in the log: the bus saw it, saw none, or saw only one before it."""
        for state, seen in itertools.product(self.REVIEW_RESULTS, ("it", "none", "one before", "both")):
            with self.subTest(state=state, seen=seen):
                sha = self.first_handoff(seen=seen != "none")
                if seen in ("one before", "both"):
                    self.new_head()
                    self.handoff("MIDDLE")
                    self.tick()
                self.review("MIDDLE", 70, state)
                if seen == "both":
                    # Its commit is not the candidate yet, so it is for the next handoff of it.
                    self.hubs["MIDDLE"].reviews[0]["commit_id"] = sha
                    self.assertIsNone(self.round())
                self.tick()
                if seen == "one before":
                    self.handoff("MIDDLE")
                self.rotate_log()
                self.tick()
                if seen == "both":
                    self.hubs["MIDDLE"].pr["headRefOid"] = sha
                if seen != "one before":
                    self.handoff("MIDDLE")
                if seen == "both":
                    self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE")["status"], self.REVIEW_RESULTS[state])
                    continue
                self.green()
                self.assert_review_was_for_an_earlier_handoff()
                # What is submitted for this handoff counts.
                self.hubs["MIDDLE"].reviews.clear()
                self.review("MIDDLE", 71, state)
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], self.REVIEW_RESULTS[state])

    def test_a_change_request_for_a_handoff_made_while_the_reviews_are_read_holds_when_github_takes_it_back(self):
        """GitHub leaves it out of its next answers, or shows it as it was before it was submitted."""
        fields = {"known": {}, "no commit": {"commit_id": None}, "no state": {"state": None}}
        for then, lacks, green in itertools.product(("left out", "pending"), fields, (True, False)):
            for end in ("back", "dismissed", "handed off again"):
                with self.subTest(then=then, lacks=lacks, green=green, end=end):
                    self.build()
                    self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                    self.hand_off_all(middle_status="review")

                    def act():
                        self.tick()
                        self.new_head()
                        self.handoff("MIDDLE")
                        self.tick()
                        self.review("MIDDLE", 70, "CHANGES_REQUESTED")
                        self.hubs["MIDDLE"].reviews[0].update(fields[lacks])
                        self.tick()
                        self.approve("MIDDLE")
                        if green:
                            self.green()

                    self.when(lambda args: "/pulls/6/reviews" in args[1], act)
                    self.assertIsNone(self.round())
                    self.offline = None
                    rows = self.hubs["MIDDLE"].reviews
                    whole = {**rows[0], "commit_id": self.hubs["MIDDLE"].pr["headRefOid"], "state": "CHANGES_REQUESTED"}
                    rows[:] = [] if then == "left out" else [{**rows[0], "state": "PENDING"}]
                    for _ in range(2):
                        self.assertIsNone(self.round())
                        self.assertEqual((self.card("MIDDLE")["status"], self.merged(), self.dispatched()),
                                         ("integrating", ["FIRST"], ["LAST"]))
                    self.assertEqual(len(self.events("github_change_request_missing")), 1)
                    if end == "handed off again":
                        self.tick()
                        self.handoff("MIDDLE")
                        self.approve("MIDDLE")
                    else:
                        rows[:] = [whole if end == "back" else {**whole, "state": "DISMISSED"}]
                    for _ in range(2):
                        self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE")["status"] == "in_progress", end == "back")
                    self.assertEqual("MIDDLE" in self.merged(), green and end != "back")
                    self.assertEqual(self.dispatched().count("MIDDLE"), int(not green and end != "back"))

    def test_a_handoff_that_is_taken_back_while_the_board_is_read_never_counts(self):
        """The board has it for a moment: it is saved before the last step of its transaction fails."""
        for state, green in itertools.product(self.REVIEW_RESULTS, (True, False)):
            with self.subTest(state=state, green=green):
                sha = self.first_handoff()
                module = github_bus._load_task_board_module(self.root.resolve(), github_bus.TASK_BOARD_SCRIPT)
                before, saved, github_asked = self.card("MIDDLE"), threading.Event(), threading.Event()
                self.new_head()

                def fail(*_):
                    saved.set()
                    github_asked.wait(0.5)
                    raise OSError(28, "No space left on device")

                def hand_off():
                    with mock.patch.object(module, "write_current_work", side_effect=fail):
                        with self.assertRaises(AssertionError):
                            self.handoff("MIDDLE", "codex2/middle")

                writer = threading.Thread(target=hand_off)
                self.when(lambda args: True, lambda: (github_asked.set(), writer.join()) and None)
                writer.start()
                self.assertTrue(saved.wait(10))
                self.assertIsNone(self.round())
                self.offline = None
                writer.join()
                self.assertEqual(self.card("MIDDLE")["candidate_generation"], before["candidate_generation"])
                self.assertEqual(len([row for row in self.events("candidate_handoff") if row["task_id"] == "MIDDLE"]), 2)
                self.tick()
                self.hubs["MIDDLE"].pr["headRefOid"] = sha
                self.review("MIDDLE", 70, state)
                self.tick()
                self.handoff("MIDDLE")
                if green:
                    self.green()
                self.assert_review_was_for_an_earlier_handoff()

    def test_a_board_that_returns_to_an_earlier_handoff_took_back_the_later_ones(self):
        """The bus saw the later one, and then the board was put back."""
        for state in self.REVIEW_RESULTS:
            with self.subTest(state=state):
                sha = self.first_handoff()
                board = self.board.read_text()
                self.new_head()
                self.handoff("MIDDLE", "codex2/middle")
                self.assertIsNone(self.round())
                self.board.write_text(board)
                self.tick()
                self.hubs["MIDDLE"].pr["headRefOid"] = sha
                self.assertIsNone(self.round())
                self.review("MIDDLE", 70, state)
                self.tick()
                self.handoff("MIDDLE")
                self.green()
                self.assert_review_was_for_an_earlier_handoff()

    def test_every_read_of_the_board_waits_for_the_transaction_in_progress_and_asks_github_nothing_meanwhile(self):
        self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
        self.hand_off_all(middle_status="review")
        self.review("MIDDLE", 70, "APPROVED")
        self.assertIsNone(self.round())
        self.tick()
        self.comment("MIDDLE", 80, "/retry")
        load, reads, asked = github_bus.load_status, [], []

        def held():
            with task_board_lock_path(self.board.resolve()).open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True
                return False

        def read(config):
            reads.append(held())
            return load(config)

        self.offline = lambda args: asked.append(held())
        self.tick()
        with mock.patch.object(github_bus, "load_status", side_effect=read):
            self.assertIsNone(self.round())
        self.assertEqual(self.card("MIDDLE")["status"], "in_progress")
        self.assertGreater(len(reads), 8)
        self.assertEqual((set(reads), set(asked)), ({True}, {False}))

    def drop_done_handoffs(self, keep):
        """The board keeps only this many handoffs that are done, as in production where its list is always full."""
        self.config["supervisor"] = {"handoff_keep_count": keep}
        module = github_bus._load_task_board_module(self.root.resolve(), github_bus.TASK_BOARD_SCRIPT)
        self.enterContext(mock.patch.object(
            module, "_retention_keeps", return_value={"handoffs": keep, "tasks": 150, "blockers": 100}))

    def hand_off_and_fail_to(self, state, *, keep, fails=("same",)):
        """MIDDLE is handed off again, gets this review, and then handoffs that may not have been saved."""
        sha = self.first_handoff()
        self.drop_done_handoffs(keep)
        self.handoff("MIDDLE")
        self.tick()
        if state:
            self.review("MIDDLE", 70, state)
            self.tick()
        for commit in fails:
            if commit == "another":
                self.new_head()
            self.failed_handoff()
            self.hubs["MIDDLE"].pr["headRefOid"] = sha
            self.tick()

    def test_a_change_request_holds_when_the_last_handoff_in_the_log_may_have_failed(self):
        ends = (("dismissed", ("same",)), ("handed off again", ("same",)), ("dismissed", ("another", "same")),
                ("dismissed", ("same", "another", "same")), ("not failed", ()), ("not failed", ("another",)))
        for (keep, green), (end, fails) in itertools.product(((1, True), (4, False)), ends):
            with self.subTest(keep=keep, green=green, end=end, fails=fails):
                self.hand_off_and_fail_to("CHANGES_REQUESTED", keep=keep, fails=fails)
                self.approve("MIDDLE")
                if green:
                    self.green()
                for _ in range(2):
                    self.assertIsNone(self.round())
                    self.assertEqual((self.merged(), self.dispatched()), (["FIRST"], ["LAST"]))
                if end == "not failed":
                    self.assertEqual(self.card("MIDDLE")["status"], "in_progress")
                    continue
                self.assertEqual(self.card("MIDDLE")["status"], "integrating")
                if end == "dismissed":
                    self.hubs["MIDDLE"].reviews[0]["state"] = "DISMISSED"
                else:
                    self.handoff("MIDDLE")
                    self.approve("MIDDLE")
                for _ in range(2):
                    self.assertIsNone(self.round())
                self.assertEqual("MIDDLE" in self.merged(), green)
                self.assertEqual(self.dispatched().count("MIDDLE"), int(not green))

    def test_a_review_after_a_handoff_that_may_have_failed_counts(self):
        for state, keep in itertools.product(self.REVIEW_RESULTS, (1, 4)):
            with self.subTest(state=state, keep=keep):
                self.hand_off_and_fail_to(None, keep=keep)
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                self.review("MIDDLE", 70, state)
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], self.REVIEW_RESULTS[state])
                self.assertEqual(self.bus_state()["processed_review_ids"], ["review:70"])

    def lose_id(self, review_id, state="CHANGES_REQUESTED", **fields):
        """A review of MIDDLE that GitHub gives without its id; returns it as it really is."""
        self.review("MIDDLE", review_id, state, **fields)
        whole = self.hubs["MIDDLE"].reviews[-1]
        self.hubs["MIDDLE"].reviews[-1] = {**whole, "id": None}
        return whole

    def test_a_change_request_without_its_id_holds_until_it_is_settled(self):
        lacks = ({}, {"id": "70"}, {"user": None}, {"commit_id": None}, {"state": None}, {"submitted_at": None})
        for fields, green, end in itertools.product(lacks, (True, False), ("back", "dismissed", "handed off again", "other PR")):
            if fields and not green:
                continue
            with self.subTest(fields=fields, green=green, end=end):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.hand_off_all()
                self.tick()
                whole, rows = self.lose_id(70), self.hubs["MIDDLE"].reviews
                rows[0].update(fields)
                if green:
                    self.green()
                for listed in (rows[:], [], []):
                    rows[:] = listed
                    self.assertIsNone(self.round())
                    self.assertEqual((self.card("MIDDLE")["status"], self.merged(), self.dispatched()),
                                     ("integrating", ["FIRST"], ["LAST"]))
                self.assertEqual(len(self.events("github_change_request_missing")), 1)
                if end == "handed off again":
                    self.handoff("MIDDLE")
                    self.approve("MIDDLE")
                elif end == "other PR":
                    self.rebind()
                    if green:
                        self.green()
                else:
                    rows[:] = [whole if end == "back" else {**whole, "state": "DISMISSED"}]
                    if end == "dismissed" and {"user", "commit_id", "submitted_at"} & set(fields):
                        # What was missing may have told it from the one that is dismissed.
                        self.assertIsNone(self.round())
                        self.assertEqual((self.card("MIDDLE")["status"], self.merged()), ("integrating", ["FIRST"]))
                        self.handoff("MIDDLE")
                        self.approve("MIDDLE")
                for _ in range(3):
                    self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"] == "in_progress", end == "back")
                self.assertEqual("MIDDLE" in self.merged(), green and end != "back")
                self.assertEqual(self.dispatched().count("MIDDLE"), int(not green and end != "back"))

    def test_a_review_without_its_id_holds_nothing_it_does_not_object_to(self):
        """It is an approval, a comment, not a reviewer's, about another commit, or for the handoff before this one."""
        cases = ({"state": "APPROVED"}, {"state": "COMMENTED"}, {"user": {"login": "stranger"}}, {"commit_id": "e" * 40}, None)
        for fields in cases:
            with self.subTest(fields=fields):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.hand_off_all()
                self.tick()
                self.lose_id(70, **{"state": "CHANGES_REQUESTED", **(fields or {})})
                self.tick()
                if fields is None:
                    self.handoff("MIDDLE")
                    self.approve("MIDDLE")
                self.green()
                self.assertIsNone(self.round())
                self.hubs["MIDDLE"].reviews.clear()
                self.assertIsNone(self.round())
                self.assertEqual(self.merged(), ["FIRST", "MIDDLE"])

    def test_two_change_requests_without_their_ids_each_hold_on_their_own(self):
        """Settling the first, or any other review, does not settle the second, also when GitHub gave no time for them."""
        for timed, other in itertools.product((True, False), ("first", "another", "listed beside", "used before")):
            with self.subTest(timed=timed, other=other):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.hand_off_all(middle_status="review")
                rows = self.hubs["MIDDLE"].reviews
                self.tick()
                if other in ("listed beside", "used before"):
                    self.review("MIDDLE", 60, "CHANGES_REQUESTED", commit_id="e" * 40)
                    beside = rows.pop()
                    if other == "used before":
                        rows.append({**beside, "state": "DISMISSED"})
                        self.assertIsNone(self.round())
                        rows.clear()
                self.tick()
                first = self.lose_id(70)
                self.tick()
                second = self.lose_id(71)
                if not timed:
                    for row in rows:
                        row["submitted_at"] = None
                if other == "listed beside":
                    rows.append(beside)
                self.approve("MIDDLE")
                self.green()
                self.assertIsNone(self.round())
                rows.clear()
                self.assertIsNone(self.round())
                if other == "first":
                    settled = {**first, "state": "DISMISSED"}
                elif other == "another":
                    self.review("MIDDLE", 72, "DISMISSED")
                    settled = rows.pop()
                else:
                    settled = {**beside, "state": "DISMISSED", "commit_id": first["commit_id"]}
                rows.append(settled)
                for _ in range(2):
                    self.assertIsNone(self.round())
                    self.assertEqual((self.card("MIDDLE")["status"], self.merged()), ("integrating", ["FIRST"]))
                rows[:] = [settled, {**first, "state": "DISMISSED"}, {**second, "state": "DISMISSED"}]
                if not timed:
                    self.assertIsNone(self.round())
                    self.assertEqual(self.merged(), ["FIRST"])
                    self.handoff("MIDDLE")
                    self.approve("MIDDLE")
                for _ in range(2):
                    self.assertIsNone(self.round())
                self.assertEqual(self.merged(), ["FIRST", "MIDDLE"])

    def test_a_review_that_may_be_another_one_never_settles_a_change_request_without_its_id(self):
        """Nothing GitHub says of the other one contradicts it, or it says the very same of both; still it may be another."""
        others = {
            "of the handoff before": {}, "another author": {"user": {"login": "another"}}, "another commit": {"commit_id": "e" * 40},
            "never seen whole": {"user": {"login": "another"}}, "used before": {}, "another text": {"body": "other"}}
        for index, (case, fields) in enumerate(others.items()):
            with self.subTest(case=case):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.hand_off_all(middle_status="review")
                rows = self.hubs["MIDDLE"].reviews
                self.tick()
                self.review("MIDDLE", 69, "DISMISSED", **fields)
                other = rows.pop()
                if case == "of the handoff before":
                    self.tick()
                    self.handoff("MIDDLE")
                    self.tick()
                whole = self.lose_id(70)
                if case == "of the handoff before":
                    rows[0]["submitted_at"] = None
                unnamed = rows.pop()
                if case in ("another author", "another commit", "used before"):
                    rows[:] = [other]
                    self.assertIsNone(self.round())
                self.tick()
                self.approve("MIDDLE")
                if index % 2:
                    self.green()
                partly = {"another author": {"user": None}, "never seen whole": {"user": None}, "another commit": {"commit_id": None}}
                for answer in ([unnamed], [{**other, **partly.get(case, {})}], [other], []):
                    rows[:] = answer
                    self.assertIsNone(self.round())
                    self.assertEqual((self.card("MIDDLE")["status"], self.merged(), self.dispatched()),
                                     ("integrating", ["FIRST"], ["LAST"]))
                if case == "of the handoff before":
                    # Nothing can tell any more when it was submitted.
                    self.handoff("MIDDLE")
                    self.approve("MIDDLE")
                else:
                    rows[:] = [{**whole, "state": "DISMISSED"}]
                for _ in range(2):
                    self.assertIsNone(self.round())
                self.assertEqual("MIDDLE" in self.merged(), bool(index % 2))
                self.assertEqual(self.dispatched().count("MIDDLE"), int(not index % 2))

    def test_change_requests_without_their_ids_in_different_answers_are_not_taken_for_one(self):
        """The first lacks its author, or its time and came before this handoff. The second is dismissed, or left out."""
        for lacks in ("user", "submitted_at"):
            with self.subTest(lacks=lacks):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.hand_off_all(middle_status="review")
                rows = self.hubs["MIDDLE"].reviews
                self.tick()
                self.lose_id(70, **{lacks: None})
                if lacks == "submitted_at":
                    self.assertIsNone(self.round())
                    self.tick()
                    self.handoff("MIDDLE")
                    self.tick()
                    rows.clear()
                    self.lose_id(71, submitted_at=None)
                    answers = [], []
                else:
                    self.assertIsNone(self.round())
                    whole = {**rows[0], "id": 71, "user": {"login": "human"}}
                    rows[:] = [{**whole, "id": None}]
                    answers = [{**whole, "state": "DISMISSED"}], []
                self.approve("MIDDLE")
                self.green()
                self.assertIsNone(self.round())
                for answer in answers:
                    rows[:] = answer
                    self.assertIsNone(self.round())
                    self.assertEqual((self.card("MIDDLE")["status"], self.merged()), ("integrating", ["FIRST"]))
                self.handoff("MIDDLE")
                self.approve("MIDDLE")
                self.assertIsNone(self.round())
                self.assertEqual(self.merged(), ["FIRST", "MIDDLE"])

    def test_a_review_that_may_have_been_dismissed_is_not_applied_and_a_change_request_holds(self):
        """The dismissal came without its id and without its author or time, so it may be of this review or of another."""
        for state, lacks in itertools.product(self.REVIEW_RESULTS, ("user", "submitted_at")):
            with self.subTest(state=state, lacks=lacks):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                self.hand_off_all(middle_status="review")
                rows = self.hubs["MIDDLE"].reviews
                self.tick()
                whole = self.lose_id(70, "DISMISSED", **{lacks: None})
                self.assertIsNone(self.round())
                rows[:] = [{**whole, "state": state, "user": {"login": "human"}, "submitted_at": whole["submitted_at"] or "2026-12-27T01:00:05Z"}]
                for _ in range(2):
                    self.assertIsNone(self.round())
                    self.assertEqual(self.card("MIDDLE")["status"], "review")
                    self.assertNotIn(" via PR #6", self.card("MIDDLE")["next"])
                self.assertEqual(len(self.events("github_review_not_applied")), 1)
                self.approve("MIDDLE")
                self.assertIsNone(self.round())
                self.assertEqual("MIDDLE" in self.dispatched(), state != "CHANGES_REQUESTED")
                # One that was submitted since counts.
                self.handoff("MIDDLE")
                self.tick()
                self.review("MIDDLE", 71, state)
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], self.REVIEW_RESULTS[state])
                self.assertIn("review:71", self.bus_state()["processed_review_ids"])

    def test_a_dismissed_review_never_counts_again_in_an_earlier_state(self):
        """GitHub showed the dismissal in an answer that could not be used, for the next handoff or beside a broken row."""
        ways = (("mid round", 1, 0), ("beside a broken row", 2, 0), ("without its id", 1, 0), ("without its id", 1, 1), ("without its id", 1, 2))
        for state, (seen, back, unnamed) in itertools.product(self.REVIEW_RESULTS, ways):
            with self.subTest(state=state, seen=seen, back=back, unnamed=unnamed):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                self.hand_off_all(middle_status="review")
                rows = self.hubs["MIDDLE"].reviews

                def act():
                    self.tick()
                    self.new_head()
                    self.handoff("MIDDLE")
                    self.tick()
                    self.review("MIDDLE", 70, "DISMISSED")

                if seen == "mid round":
                    self.when(lambda args: "/pulls/6/reviews" in args[1], act)
                else:
                    self.tick()
                    self.review("MIDDLE", 70, "DISMISSED")
                    if seen == "without its id":
                        rows[0]["id"] = None
                    else:
                        self.lose_id(69, "COMMENTED")
                self.green()
                self.assertIsNone(self.round())
                self.offline, before = None, self.card("MIDDLE")
                for _ in range(unnamed):
                    rows[:] = [{**rows[0], "state": state}]
                    self.assertIsNone(self.round())
                rows[:] = [{**rows[0], "id": 70, "state": state}] * back
                for _ in range(2):
                    self.assertIsNone(self.round())
                    card = self.card("MIDDLE")
                    self.assertEqual((card["status"], card["candidate_generation"]), ("review", before["candidate_generation"]))
                    self.assertNotIn(" via PR #6", card["next"])
                self.assertEqual(self.events("github_candidate_approved", "reopen"), [])
                # Another review counts.
                self.tick()
                self.review("MIDDLE", 71, state)
                self.assertIsNone(self.round())
                self.assertEqual(self.card("MIDDLE")["status"], self.REVIEW_RESULTS[state])
                self.assertIn("review:71", self.bus_state()["processed_review_ids"])

    def test_a_command_written_before_a_change_is_refused_when_the_board_dropped_its_handoff(self):
        """Its list of handoffs then shows neither the handoff nor the approval that came after the command."""
        commands = itertools.cycle((("/approve", "LAST"), ("/retry", "MIDDLE"), ("/retry", "MIDDLE"), ("/approve", "LAST")))
        for change, seen, keep, logged in itertools.product(
                ("approved", "handed off and approved"), (True, False), (1, 200), (True, False)):
            body, sent_on = next(commands)
            with self.subTest(body=body, change=change, seen=seen, keep=keep, logged=logged):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                self.drop_done_handoffs(keep)
                self.hand_off_all(middle_status="review")
                self.offline = None if seen else (lambda args: args[:3] == ["pr", "view", "6"])
                self.round()
                self.offline = None
                if not seen:
                    # The bus learns of the card only once all of it is over.
                    state = self.bus_state()
                    state["tasks"]["MIDDLE"] = {"ops_issue": None}
                    (self.root / "bus.json").write_text(json.dumps(state))
                self.tick()
                text = body if sent_on == "MIDDLE" else f"{body} middle"
                self.comment(sent_on, 81, text)
                self.tick()
                if change != "approved":
                    self.handoff("MIDDLE")
                    self.tick()
                self.approve("MIDDLE")
                if keep == 1:
                    left = [row["task_id"] for row in json.loads(self.board.read_text())["handoffs"]]
                    self.assertNotIn("MIDDLE", left)
                if not logged:
                    log = self.root / "ai-activity-log.jsonl"
                    log.write_text("".join(line for line in log.read_text().splitlines(True) if '"candidate_' not in line))
                self.assert_command_settled(body, "integrating", change, "issue:81")
                # Written after it, it counts.
                self.comment(sent_on, 82, text)
                self.assert_command_settled(body, "integrating", None, "issue:82")

    def test_the_time_of_an_approval_is_that_of_the_card_even_when_it_was_updated_since(self):
        """The approval is first seen after another update of the card, and with an approval of an earlier handoff still in the log.

        That one may be of the very second of this handoff, and so may the approval of this handoff itself.
        """
        for logged, written, together in (
                (True, "before", None), (True, "after", None), (False, "before", None),
                (True, "before", "earlier approval"), (False, "before", "earlier approval"), (True, "after", "approval")):
            with self.subTest(logged=logged, written=written, together=together):
                self.build()
                self.config["github_bus"]["reviewers"] = {"Codex2": ["human"]}
                self.config["github_bus"]["auto_merge"]["enabled"] = False
                self.drop_done_handoffs(1)
                self.hand_off_all()
                if together != "earlier approval":
                    self.tick()
                self.handoff("MIDDLE")
                self.assertIsNone(self.round(0 if together == "approval" else 31))
                if together != "approval":
                    self.tick()
                before = self.clock()
                if together != "approval":
                    self.tick()
                self.approve("MIDDLE")
                self.tick()
                after = self.clock()
                self.handoff("LAST")
                self.approve("LAST")
                self.assertEqual({row["task_id"] for row in json.loads(self.board.read_text())["handoffs"]}, {"LAST"})
                self.tick()
                self.call("MIDDLE", "note", "Looked at again", actor="Codex2")
                if not logged:
                    log = self.root / "ai-activity-log.jsonl"
                    rows = log.read_text().splitlines(True)
                    last = max(index for index, row in enumerate(rows) if '"candidate_approved"' in row and '"MIDDLE"' in row)
                    log.write_text("".join(rows[:last] + rows[last + 1:]))
                self.assertIsNone(self.round())
                self.comment("MIDDLE", 81, "/retry", updated_at=before if written == "before" else after)
                self.assert_command_settled("/retry", "integrating", "approved" if written == "before" else None, "issue:81")

    def test_a_command_whose_pr_is_seen_on_another_branch_is_refused_for_good(self):
        """The process ends anywhere after GitHub named that branch; the PR is back on its branch when the bus starts again."""
        always = lambda *_: True
        stops = {"at the check": ("require_confirmed_pr", always), "at the refusal": ("public_refusal", always),
                 "after the note": ("note_candidate_branch_mismatch", always),
                 "note on the board": ("run_card_transaction", lambda _config, command, *_: command == "note"),
                 "log": ("write_activity_log", lambda _config, row: row["type"] == "github_board_update_refused", True),
                 "unknown branch": ("write_activity_log", lambda _config, row: row["type"] == "github_candidate_branch_unverified"),
                 "reply": ("post_replies", lambda _config, _state, _repo, replies: bool(replies), True)}
        for index, ((moment, stop), (body, status)) in enumerate(itertools.product(stops.items(), self.COMMANDS_ON_A_CANDIDATE)):
            sent_on = ("LAST", "MIDDLE")[index % 2]
            with self.command_case(body, status, sent_on, "branch", moment=moment) as text:
                hub = self.hubs["MIDDLE"]
                self.now += timedelta(seconds=5)
                self.comment(sent_on, 80, text)
                self.when(lambda args: f"/issues/{self.hubs[sent_on].number}/comments" in args[1], lambda: hub.pr.update(
                    headRefName=None if moment == "unknown branch" else "other/middle"))
                kept = [self.card("MIDDLE").get(key) for key in ("status", "candidate_sha", "candidate_generation", "reviewed_sha")]
                with self.stops(*stop):
                    self.round()
                saved = self.bus_state()
                self.assertEqual((saved["waiting_commands"], len(saved["pending_replies"])), ([], 1))
                self.offline, hub.pr["headRefName"] = None, "claude/middle"
                self.now += timedelta(seconds=5)
                self.assert_command_settled(body, status, "branch", "issue:80", 301)
                self.assertEqual([self.card("MIDDLE").get(key) for key in (
                    "status", "candidate_sha", "candidate_generation", "reviewed_sha")], kept)
                self.assertEqual((self.resumed, len(self.posted)), ([], 1))
                self.assertIn("PR #6 is not confirmed to be on the branch", self.posted[0][1])
                # Sent again now, it counts.
                self.comment(sent_on, 81, text)
                self.assert_command_settled(body, status, None, "issue:81", 31)


if __name__ == "__main__":
    unittest.main()
