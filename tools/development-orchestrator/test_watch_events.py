#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import watch_events


class WatcherBookkeepingTests(unittest.TestCase):
    def test_run_scan_updates_snapshot_without_queueing_when_runtime_enqueue_disabled(self) -> None:
        config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "status_field": "status",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
                "handoffs_path": "handoffs",
            },
            "events": {
                "enqueue_runtime_events": False,
                "review_statuses": ["review"],
                "pending_handoff_statuses": ["pending"],
            },
            "watcher": {"max_seen_events": 2000},
        }
        state = {
            "initialized_at": "2026-04-06T09:00:00Z",
            "last_scan_at": "2026-04-06T09:00:00Z",
            "tasks": {
                "P3-001": {
                    "id": "P3-001",
                    "status": "in_progress",
                    "owner": "Claude",
                    "reviewer": "Codex",
                }
            },
            "pending_handoff_keys": [],
            "seen_event_keys": {},
        }
        status = {
            "tasks": [
                {
                    "id": "P3-001",
                    "status": "review",
                    "owner": "Claude",
                    "reviewer": "Codex",
                }
            ],
            "handoffs": [],
        }

        with (
            mock.patch.object(watch_events, "load_status", return_value=status),
            mock.patch.object(watch_events, "queue_delivery_event", side_effect=AssertionError("watcher should not queue runtime events")),
            mock.patch.object(watch_events, "save_runtime_state"),
        ):
            changed = watch_events.run_scan(config, state, replay=False)

        self.assertTrue(changed)
        self.assertNotIn("tasks", state)
        self.assertEqual(
            state["watcher"]["task_snapshots"]["P3-001"]["status"],
            "review",
        )
        self.assertEqual(state["pending_handoff_keys"], [])
        self.assertIsNotNone(state["last_scan_at"])

    def test_queue_delivery_event_uses_task_brief_context_for_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            status_path = tmp / "ai-status.json"
            event_queue_path = tmp / "event-queue.jsonl"
            status_path.write_text(
                json.dumps(
                    {
                        "tasks": [
                            {
                                "id": "P3-002",
                                "title": "Execution slice",
                                "status": "review",
                                "owner": "Claude",
                                "reviewer": "Codex",
                                "artifacts": ["docs/example.md"],
                                "next": "Short reviewer handoff.",
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            config = {
                "schema": {
                    "tasks_path": "tasks",
                    "task_id_field": "id",
                    "status_field": "status",
                    "assignee_field": "owner",
                    "reviewer_field": "reviewer",
                    "handoffs_path": "handoffs",
                },
                "paths": {
                    "status_file": str(status_path),
                    "event_queue": str(event_queue_path),
                    "activity_log": str(tmp / "activity.jsonl"),
                    "task_briefs_dir": str(tmp / "task-briefs"),
                },
                "agents": {
                    "codex": {
                        "id": "codex",
                        "display_name": "Codex",
                        "provider": "codex2",
                        "adapter": "codex",
                    }
                },
                "providers": {"codex2": {"delivery_mode": "codex"}},
            }
            event = {
                "key": "P3-002:status:review:Codex",
                "task_id": "P3-002",
                "target_agent": "Codex",
                "reason": "review_ready_dispatch",
                "task": {
                    "id": "P3-002",
                    "status": "review",
                    "owner": "Claude",
                    "reviewer": "Codex",
                    "artifacts": ["docs/example.md"],
                },
            }

            queued = watch_events.queue_delivery_event(config, event)

            self.assertTrue(queued)
            payload = json.loads(event_queue_path.read_text(encoding="utf-8").splitlines()[0])
            self.assertNotIn(".orchestrator/generated/task-briefs/P3-002.md", payload["context_files"])
            self.assertIn("# Task Brief: P3-002", payload["message"])
            self.assertNotIn("current-work.md", payload["context_files"])
            self.assertNotIn("ai-activity-log.jsonl", payload["context_files"])
            self.assertNotIn("tools/development-orchestrator/dashboard/index.html", payload["context_files"])

    def test_queue_delivery_event_omits_repo_external_artifact_targets(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            status_path = tmp / "ai-status.json"
            event_queue_path = tmp / "event-queue.jsonl"
            status_path.write_text('{"tasks": []}', encoding="utf-8")
            config = {
                "paths": {
                    "status_file": str(status_path),
                    "event_queue": str(event_queue_path),
                    "activity_log": str(tmp / "activity.jsonl"),
                    "task_briefs_dir": str(tmp / "task-briefs"),
                },
                "agents": {
                    "codex": {
                        "id": "codex",
                        "display_name": "Codex",
                        "provider": "codex",
                        "adapter": "codex",
                    }
                },
            }
            event = {
                "key": "P3-003:status:review:Codex",
                "task_id": "P3-003",
                "target_agent": "Codex",
                "reason": "review_ready_dispatch",
                "task": {
                    "id": "P3-003",
                    "artifacts": [
                        "docs/example.md",
                        "/home/edna/workspace/tenant-commute-hub/src",
                    ],
                },
            }

            queued = watch_events.queue_delivery_event(config, event)

            self.assertTrue(queued)
            payload = json.loads(event_queue_path.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(payload["target_files"], ["docs/example.md"])
            self.assertIn("## Repo-External Artifacts", payload["message"])
            self.assertIn("/home/edna/workspace/tenant-commute-hub/src", payload["message"])
            self.assertIn("do not stage repo-external paths from this repository", payload["message"])


class RenderWakeupMessageTests(unittest.TestCase):
    """Coverage for the branch-protocol block injected by OPS-GIT-WORKFLOW-005.

    The block must appear with concrete lane/task_id_kebab/base_branch values
    when all three facts are available, and degrade to a blank string when any
    are missing (e.g. planning baton dispatch with no task_id).
    """

    def _config(self, agent_id: str = "claude") -> dict:
        return {
            "agents": {
                agent_id: {
                    "id": agent_id,
                    "display_name": agent_id.capitalize(),
                    "provider": agent_id,
                    "adapter": "claude_cli",
                    "wake_template": "tools/development-orchestrator/templates/wakeup.txt",
                }
            },
            "providers": {agent_id: {"delivery_mode": "claude_cli"}},
        }

    def test_report_only_dispatch_has_no_source_commit_workflow(self) -> None:
        config = self._config(agent_id="gemini")
        event = {"task_id": "REPORT-001", "reason": "owned_in_progress_dispatch",
                 "task": {"id": "REPORT-001", "mutates_canonical": False}}
        with mock.patch.object(watch_events, "selected_shared_files", return_value=[]):
            rendered = watch_events.render_wakeup_message(config, event, "gemini")
        self.assertNotIn("git worktree list", rendered)
        self.assertNotIn("先 commit", rendered)
        self.assertIn("不建立 commit、branch 或 PR", rendered)
        event["reason"] = "review_ready_dispatch"
        event["task"]["candidate_sha"] = "not_applicable"
        with mock.patch.object(watch_events, "selected_shared_files", return_value=[]):
            rendered = watch_events.render_wakeup_message(config, event, "gemini")
        self.assertNotIn("git rev-parse HEAD", rendered)
        self.assertIn("REVIEWED_SHA=not_applicable", rendered)

    def test_backend_task_emits_concrete_branch_block(self) -> None:
        config = self._config(agent_id="claude")
        event = {
            "task_id": "BE-APR-NOTIFY-001",
            "target_agent": "claude",
            "reason": "owned_in_progress_dispatch",
            "task": {"id": "BE-APR-NOTIFY-001"},
            "target_files": [],
        }
        with mock.patch.object(watch_events, "selected_shared_files", return_value=[]):
            rendered = watch_events.render_wakeup_message(config, event, "claude")

        self.assertIn("`claude/be-apr-notify-001`", rendered)
        # v4: backend track now routes to the single `dev` trunk.
        self.assertIn("origin/dev", rendered)
        self.assertIn("git worktree list --porcelain", rendered)
        self.assertIn("git show-ref --verify --quiet refs/heads/claude/be-apr-notify-001", rendered)
        self.assertIn('LLM-Agent: claude', rendered)
        self.assertIn("Task-ID: BE-APR-NOTIFY-001", rendered)
        self.assertIn(str(watch_events.task_board_cli_path()), rendered)
        self.assertIn("tools/development-orchestrator/skills/worker-anchor-commit.md", rendered)
        self.assertNotIn("{{branch_protocol}}", rendered)

    def test_owner_protocol_preserves_published_branch_and_pending_candidate(self) -> None:
        config = self._config(agent_id="codex2")
        event = {
            "task_id": "UV-EXEC-015",
            "target_agent": "codex2",
            "reason": "owned_in_progress_dispatch",
            "task": {"id": "UV-EXEC-015", "execution_branch": "codex2/uv-exec-015"},
        }
        with mock.patch.object(watch_events, "selected_shared_files", return_value=[]):
            rendered = watch_events.render_wakeup_message(config, event, "codex2")

        self.assertIn("refs/remotes/origin/codex2/uv-exec-015", rendered)
        self.assertIn("--track origin/codex2/uv-exec-015", rendered)
        self.assertIn("正在 review 或 CI 的候選保留原 SHA 等待結果", rendered)
        self.assertIn("包括 anchor commit）不得 rebase/amend 或 force push", rendered)
        self.assertIn("git merge origin/dev", rendered)
        self.assertIn("只有確認從未發布、沒有 PR/candidate", rendered)
        self.assertNotIn("git fetch origin && git rebase", rendered)

    def test_branch_setup_recovers_remote_anchor_when_local_branch_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            remote, checkout = root / "remote.git", root / "checkout"
            subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
            subprocess.run(["git", "init", "-b", "dev", str(checkout)], check=True, capture_output=True)

            def git(*args: str) -> str:
                return subprocess.check_output(["git", "-C", str(checkout), *args], stderr=subprocess.PIPE, text=True).strip()

            git("config", "user.email", "test@example.invalid")
            git("config", "user.name", "Test")
            git("commit", "--allow-empty", "-m", "base")
            git("remote", "add", "origin", str(remote))
            git("push", "origin", "dev")
            git("switch", "-c", "codex2/uv-exec-015")
            git("commit", "--allow-empty", "-m", "published anchor")
            anchor = git("rev-parse", "HEAD")
            git("push", "origin", "codex2/uv-exec-015")
            git("switch", "dev")
            git("branch", "-D", "codex2/uv-exec-015")
            block = watch_events.build_branch_protocol_block(
                task_id="UV-EXEC-015", lane="codex2", branch="codex2/uv-exec-015", base_branch="dev"
            )
            script = block.split("```bash\n", 1)[1].split("```", 1)[0]
            subprocess.run(["bash", "-e", "-c", script], cwd=checkout, check=True, capture_output=True)
            self.assertEqual(git("rev-parse", "HEAD"), anchor)
            self.assertEqual(git("branch", "--show-current"), "codex2/uv-exec-015")
            self.assertEqual(git("rev-parse", "@{upstream}"), anchor)
            git("switch", "dev")
            task_worktree = root / "task worktree"
            git("worktree", "add", str(task_worktree), "codex2/uv-exec-015")
            recovered = subprocess.run(
                ["bash", "-e", "-c", script + "\ngit rev-parse --show-toplevel\ngit rev-parse HEAD\n"],
                cwd=checkout, check=True, capture_output=True, text=True,
            )
            self.assertEqual(recovered.stdout.strip().splitlines()[-2:], [str(task_worktree), anchor])
            self.assertEqual(git("branch", "--show-current"), "dev")

    def test_frontend_task_routes_to_frontend_trunk(self) -> None:
        config = self._config(agent_id="gemini2")
        event = {
            "task_id": "UI-CANVAS-OC-PAGE-INCIDENTS-001",
            "target_agent": "gemini2",
            "reason": "owned_in_progress_dispatch",
            "task": {"id": "UI-CANVAS-OC-PAGE-INCIDENTS-001"},
            "target_files": [],
        }
        with mock.patch.object(watch_events, "selected_shared_files", return_value=[]):
            rendered = watch_events.render_wakeup_message(config, event, "gemini2")

        self.assertIn("`gemini2/ui-canvas-oc-page-incidents-001`", rendered)
        # v4: frontend track also routes to the single `dev` trunk.
        self.assertIn("origin/dev", rendered)
        # Lane substitution uses the agent id, not the display name.
        self.assertIn("LLM-Agent: gemini2", rendered)

    def test_execution_branch_override_is_rendered_for_gemini(self) -> None:
        config = self._config(agent_id="gemini")
        event = {
            "task_id": "IAM-SES-002",
            "target_agent": "gemini",
            "reason": "owned_in_progress_dispatch",
            "task": {
                "id": "IAM-SES-002",
                "execution_branch": "codex/iam-ses-002-post-p0",
            },
            "target_files": [],
        }
        with mock.patch.object(watch_events, "selected_shared_files", return_value=[]):
            rendered = watch_events.render_wakeup_message(config, event, "gemini")

        self.assertIn("`codex/iam-ses-002-post-p0`", rendered)
        self.assertIn("refs/heads/codex/iam-ses-002-post-p0", rendered)
        self.assertNotIn("gemini/iam-ses-002", rendered)

    def test_invalid_execution_branch_falls_back_to_lane_task_branch(self) -> None:
        config = self._config(agent_id="gemini")
        event = {
            "task_id": "IAM-SES-002",
            "target_agent": "gemini",
            "reason": "owned_in_progress_dispatch",
            "task": {"id": "IAM-SES-002", "execution_branch": "bad; branch"},
            "target_files": [],
        }
        with mock.patch.object(watch_events, "selected_shared_files", return_value=[]):
            rendered = watch_events.render_wakeup_message(config, event, "gemini")

        self.assertIn("`gemini/iam-ses-002`", rendered)
        self.assertNotIn("bad; branch", rendered)

    def test_missing_task_id_degrades_to_blank_block(self) -> None:
        """Planning-baton or other task-less dispatches must NOT print a
        garbage `git switch -c lane/` line. The block should collapse."""
        config = self._config(agent_id="claude")
        event = {
            "task_id": "",
            "target_agent": "claude",
            "reason": "planning",
            "task": {},
            "target_files": [],
        }
        with mock.patch.object(watch_events, "selected_shared_files", return_value=[]):
            rendered = watch_events.render_wakeup_message(config, event, "claude")

        self.assertNotIn("git switch -c claude/", rendered)
        self.assertNotIn("anchor commit", rendered)
        self.assertNotIn("{{branch_protocol}}", rendered)

    def test_build_branch_protocol_block_requires_all_facts(self) -> None:
        block = watch_events.build_branch_protocol_block(
            task_id="OPS-GIT-WORKFLOW-005",
            lane="claude",
            branch="claude/ops-git-workflow-005",
            base_branch="dev",
        )
        self.assertIn("claude/ops-git-workflow-005", block)
        self.assertIn("origin/dev", block)
        self.assertIn("worker-anchor-commit.md", block)

        # Missing any one fact → empty.
        for missing in [
            {"task_id": ""},
            {"lane": ""},
            {"branch": ""},
            {"base_branch": ""},
        ]:
            kwargs = {
                "task_id": "OPS-GIT-WORKFLOW-005",
                "lane": "claude",
                "branch": "claude/ops-git-workflow-005",
                "base_branch": "backend-dev",
            }
            kwargs.update(missing)
            self.assertEqual(watch_events.build_branch_protocol_block(**kwargs), "")


class WriteScopeSnapshotAndQueueGuardTests(unittest.TestCase):
    def test_build_snapshot_preserves_write_scopes_and_version(self) -> None:
        config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "status_field": "status",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
                "handoffs_path": "handoffs",
            },
            "events": {"pending_handoff_statuses": ["pending"]},
        }
        scopes = ["apps/api/src/modules/commissions/"]
        status = {
            "tasks": [
                {
                    "id": "UX5-ATTRIBUTION",
                    "status": "backlog",
                    "owner": "Claude2",
                    "reviewer": "Claude",
                    "write_scopes": scopes,
                    "write_scope_version": 3,
                }
            ],
            "handoffs": [],
        }
        snap = watch_events.build_snapshot(config, status)
        task_snap = snap["tasks"]["UX5-ATTRIBUTION"]
        self.assertEqual(task_snap["write_scopes"], scopes)
        self.assertEqual(task_snap["write_scope_version"], 3)
        # Shallow copy isolation.
        scopes.append("mutated/")
        self.assertEqual(task_snap["write_scopes"], ["apps/api/src/modules/commissions/"])

    def test_queue_delivery_event_rejects_drifted_write_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            status_path = tmp / "ai-status.json"
            event_queue_path = tmp / "event-queue.jsonl"
            status_path.write_text(
                json.dumps(
                    {
                        "tasks": [
                            {
                                "id": "UX5-ATTRIBUTION",
                                "status": "backlog",
                                "owner": "Claude2",
                                "reviewer": "Claude",
                                "write_scopes": ["apps/api/src/modules/crm/"],
                                "write_scope_version": 2,
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            config = {
                "schema": {
                    "tasks_path": "tasks",
                    "task_id_field": "id",
                    "status_field": "status",
                    "assignee_field": "owner",
                    "reviewer_field": "reviewer",
                    "handoffs_path": "handoffs",
                },
                "paths": {
                    "status_file": str(status_path),
                    "event_queue": str(event_queue_path),
                    "activity_log": str(tmp / "activity.jsonl"),
                    "task_briefs_dir": str(tmp / "task-briefs"),
                },
                "agents": {
                    "claude2": {
                        "id": "claude2",
                        "display_name": "Claude2",
                        "provider": "claude2",
                        "adapter": "codex",
                    }
                },
                "providers": {"claude2": {"delivery_mode": "codex"}},
            }
            stale_event = {
                "key": "UX5-ATTRIBUTION:owner:Claude2:backlog",
                "task_id": "UX5-ATTRIBUTION",
                "target_agent": "Claude2",
                "reason": "assignee_changed",
                "task": {
                    "id": "UX5-ATTRIBUTION",
                    "status": "backlog",
                    "owner": "Claude2",
                    "reviewer": "Claude",
                    "write_scopes": ["apps/api/src/modules/commissions/"],
                    "write_scope_version": 1,
                },
            }
            self.assertFalse(watch_events.queue_delivery_event(config, stale_event))
            self.assertFalse(event_queue_path.exists())

            fresh_event = {
                **stale_event,
                "task": {
                    **stale_event["task"],
                    "write_scopes": ["apps/api/src/modules/crm/"],
                    "write_scope_version": 2,
                },
            }
            self.assertTrue(watch_events.queue_delivery_event(config, fresh_event))
            queued = [json.loads(l) for l in event_queue_path.read_text(encoding="utf-8").splitlines() if l.strip()]
            self.assertEqual(len(queued), 1)
            self.assertEqual(queued[0]["metadata"]["task"]["write_scope_version"], 2)

    def test_run_scan_merges_watcher_fields_without_clobbering_workers(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            status_path = tmp / "ai-status.json"
            state_path = tmp / "state.json"
            status_path.write_text(
                json.dumps(
                    {
                        "tasks": [
                            {
                                "id": "T-1",
                                "status": "backlog",
                                "owner": "Claude",
                                "reviewer": "Codex",
                            }
                        ],
                        "handoffs": [],
                    }
                ),
                encoding="utf-8",
            )
            state_path.write_text(
                json.dumps(
                    {
                        "version": 6,
                        "workers": {"w-live": {"run_id": "w-live", "task_id": "T-1", "status": "running"}},
                        "seen_event_keys": {"existing": "2026-12-28T00:00:00Z"},
                    }
                ),
                encoding="utf-8",
            )
            config = {
                "schema": {
                    "tasks_path": "tasks",
                    "task_id_field": "id",
                    "status_field": "status",
                    "assignee_field": "owner",
                    "reviewer_field": "reviewer",
                    "handoffs_path": "handoffs",
                },
                "paths": {
                    "status_file": str(status_path),
                    "state_file": str(state_path),
                    "event_queue": str(tmp / "event-queue.jsonl"),
                    "activity_log": str(tmp / "activity.jsonl"),
                },
                "events": {"enqueue_runtime_events": False},
                "watcher": {"max_seen_events": 2000, "replay_on_start": False},
            }
            stale_state = {"workers": {}, "pending_handoff_keys": [], "seen_event_keys": {}}
            watch_events.run_scan(config, stale_state, replay=False)
            disk_first = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertIn("w-live", disk_first["workers"])
            self.assertIn("T-1", disk_first["watcher"]["task_snapshots"])

            stale_state["workers"] = {}
            watch_events.run_scan(config, stale_state, replay=False)
            disk_second = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertIn("w-live", disk_second["workers"])

    def test_compute_events_and_queue_skip_closed_task_assignee_changed(self) -> None:
        config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "status_field": "status",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
                "handoffs_path": "handoffs",
            },
            "events": {
                "enqueue_runtime_events": True,
                "watch_assignee_changes": True,
                "watch_reviewer_changes": True,
                "review_statuses": ["review"],
                "pending_handoff_statuses": ["pending"],
            },
        }
        previous = {
            "watcher": {
                "task_snapshots": {
                    "DONE-1": {"id": "DONE-1", "status": "done", "owner": "Codex", "reviewer": "Codex2"}
                }
            },
            "pending_handoff_keys": [],
        }
        current = {
            "tasks": {
                "DONE-1": {"id": "DONE-1", "status": "done", "owner": "Claude", "reviewer": "Claude2"}
            },
            "pending_handoffs": [],
        }
        self.assertEqual(watch_events.compute_events(previous, current, config), [])

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            status_path = tmp / "ai-status.json"
            event_queue_path = tmp / "event-queue.jsonl"
            status_path.write_text(
                json.dumps({"tasks": [{"id": "DONE-1", "status": "done", "owner": "Claude", "reviewer": "Codex2"}]}),
                encoding="utf-8",
            )
            qcfg = {
                **config,
                "paths": {
                    "status_file": str(status_path),
                    "event_queue": str(event_queue_path),
                    "activity_log": str(tmp / "activity.jsonl"),
                },
                "agents": {"claude": {"id": "claude", "display_name": "Claude", "provider": "claude", "adapter": "codex"}},
            }
            ev = {
                "key": "DONE-1:owner:Claude:done",
                "task_id": "DONE-1",
                "target_agent": "Claude",
                "reason": "assignee_changed",
                "task": {"id": "DONE-1", "status": "done", "owner": "Claude", "reviewer": "Codex2"},
            }
            self.assertFalse(watch_events.queue_delivery_event(qcfg, ev))
            self.assertFalse(event_queue_path.exists())


if __name__ == "__main__":
    unittest.main()
