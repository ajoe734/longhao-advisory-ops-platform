from __future__ import annotations

import errno
import concurrent.futures
import json
import multiprocessing
import os
import subprocess
import sys
import tempfile
import time
import unittest
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import watch_events
from orchestrator_test_support import DispatchEnvironmentIsolation

from adapters.base import DeliveryResult
from control_plane.domain.worker_lifecycle import ACTIVE_WORKER_STATUSES, outcome_id
from control_plane.infra import runtime_repo
from control_plane.infra.task_board_repo import task_board_lock_path, task_board_transaction
from control_plane.runtime import supervisor_runtime as runtime
from control_plane.usecases import task_board_commands, write_scope_transfer
from control_plane.usecases.task_board_commands import (
    TaskBoardCommandExecutor,
    TaskBoardCommandRuntime,
    _load_task_board_module,
    run_task_board_command,
    transfer_write_scope,
)
from control_plane.usecases.write_scope_transfer import (
    PENDING_AUDIT_SIDECAR_NAME,
    TRANSFER_PAYLOAD_ENV,
    TRANSFER_WRITE_SCOPE_COMMAND,
    append_transfer_audit_log,
    normalize_write_scope,
    reconcile_pending_transfer_audits,
    scope_contains,
    scopes_overlap,
    task_scope_version,
    write_pending_transfer_audit_sidecar,
)


AI_STATUS_SCRIPT = Path(__file__).resolve().parents[2] / "bin" / "ai_status.py"
TOOL_ROOT = Path(__file__).resolve().parents[2]

COMMISSIONS_SCOPES = [
    "apps/api/src/modules/commissions/",
    "workers/tasks/commissions/",
    "tests/modules/commissions/",
    "apps/admin/src/features/commissions/",
]
ATTRIBUTION_OWN_SCOPES = [
    "apps/api/src/modules/crm/",
    "workers/tasks/crm/",
    "tests/modules/crm/",
    "apps/admin/src/features/crm/",
    "apps/api/src/modules/ownership_pool/",
    "workers/tasks/ownership_pool/",
    "tests/modules/ownership_pool/",
    "apps/admin/src/features/ownership_pool/",
    "apps/api/src/modules/commissions_legacy/",
]
BONUS_OWN_SCOPES = [
    "apps/api/src/modules/finance/",
    "workers/tasks/finance/",
    "tests/modules/finance/",
    "apps/admin/src/features/finance/",
    "database/proposals/ux-v5/bonus/",
    "qa/test_ux_v5_bonus.py",
]


class WriteScopeAlgebraTests(unittest.TestCase):
    def test_normalization_and_validation(self) -> None:
        self.assertEqual(normalize_write_scope("apps/api/src/modules/commissions/"), "apps/api/src/modules/commissions/")
        self.assertEqual(normalize_write_scope("apps/api/file.py"), "apps/api/file.py")
        for bad in (
            "",
            "   ",
            " apps/api/",
            "apps/api/ ",
            "/apps/api/",
            "/",
            "apps//api/",
            "apps/./api/",
            "apps/../api/",
            "apps\\api\\",
            "apps/api\x00/x",
            123,
            None,
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(SystemExit):
                    normalize_write_scope(bad)

    def test_segment_boundary_and_containment(self) -> None:
        self.assertFalse(scopes_overlap("apps/api/src/modules/commissions/", "apps/api/src/modules/commissions_legacy/"))
        self.assertFalse(scope_contains("apps/api/src/modules/commissions/", "apps/api/src/modules/commissions_legacy/a.py"))
        self.assertTrue(scope_contains("apps/api/src/modules/commissions/", "apps/api/src/modules/commissions/split.py"))
        self.assertTrue(scope_contains("apps/api/src/modules/commissions/", "apps/api/src/modules/commissions/sub/"))
        self.assertTrue(scope_contains("apps/api/src/modules/commissions/", "apps/api/src/modules/commissions/**"))
        self.assertFalse(scope_contains("apps/api/src/modules/commissions/", "apps/api/src/modules/commissions"))
        self.assertTrue(scopes_overlap("apps/api/src/modules/commissions/", "apps/api/src/modules/commissions"))
        self.assertTrue(scopes_overlap("apps/api/*.py", "apps/api/sub/file.py"))
        self.assertFalse(scopes_overlap("apps/api/*.py", "apps/admin/file.py"))
        self.assertFalse(scope_contains("apps/api/*.py", "apps/api/file.py"))


class IsolatedTransferBoardCase(DispatchEnvironmentIsolation, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.root = Path(temp_dir.name)
        self.status_file = self.root / "ai-status.json"
        self.state_file = self.root / "state.json"
        self.approval_file = self.root / "approval-queue.json"
        self.event_queue_file = self.root / ".orchestrator" / "event-queue.jsonl"
        self.event_queue_file.parent.mkdir(parents=True, exist_ok=True)
        self.event_queue_file.write_text("", encoding="utf-8")
        self.log_file = self.root / "ai-activity-log.jsonl"
        self.config = {
            "paths": {
                "status_file": str(self.status_file),
                "state_file": str(self.state_file),
                "approval_queue": str(self.approval_file),
                "event_queue": str(self.event_queue_file),
                "activity_log": str(self.log_file),
                "task_briefs_dir": str(self.root / "briefs"),
            },
            "agents": {
                "claude2": {"id": "claude2", "display_name": "Claude2", "provider": "claude", "adapter": "codex"},
                "claude": {"id": "claude", "display_name": "Claude", "provider": "claude", "adapter": "codex"},
                "codex": {"id": "codex", "display_name": "Codex", "provider": "codex", "adapter": "codex"},
                "codex2": {"id": "codex2", "display_name": "Codex2", "provider": "codex", "adapter": "codex"},
            },
            "providers": {},
            "supervisor": {"helper_claim": {"enabled": False}},
            "branch_strategy": {"worker_worktrees": {"enabled": True}},
        }
        (self.root / ".orchestrator" / "config.json").write_text(
            json.dumps(self.config, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self.initial_board = {
            "sprint": "isolated-test",
            "objective": "Verify native atomic write_scope transfer",
            "tasks": [
                {
                    "id": "UX5-ATTRIBUTION",
                    "title": "Attribution",
                    "phase": "UX v5",
                    "owner": "Claude2",
                    "reviewer": "Claude",
                    "status": "backlog",
                    "depends_on": [],
                    "artifacts": list(ATTRIBUTION_OWN_SCOPES + COMMISSIONS_SCOPES),
                    "acceptance": ["Attribution acceptance"],
                    "required_acceptance": ["operational_acceptance_sha", "ux_v5_acceptance_report"],
                    "write_scopes": list(ATTRIBUTION_OWN_SCOPES + COMMISSIONS_SCOPES),
                    "next": "Attribution waiting",
                    "last_update": "2026-12-27T02:43:00Z",
                    "candidate_lifecycle_version": 1,
                    "task_class": "implementation",
                    "mutates_canonical": True,
                },
                {
                    "id": "UX5-BONUS",
                    "title": "Bonus",
                    "phase": "UX v5",
                    "owner": "Claude2",
                    "reviewer": "Claude",
                    "status": "backlog",
                    "depends_on": [],
                    "artifacts": list(BONUS_OWN_SCOPES),
                    "acceptance": ["Bonus acceptance", "Finance confirmation pending"],
                    "required_acceptance": ["operational_acceptance_sha", "ux_v5_acceptance_report"],
                    "write_scopes": list(BONUS_OWN_SCOPES),
                    "next": "Bonus waiting for commissions scope",
                    "last_update": "2026-12-27T02:42:52Z",
                    "candidate_lifecycle_version": 1,
                    "task_class": "implementation",
                    "mutates_canonical": True,
                },
            ],
            "handoffs": [],
            "blockers": [],
            "agents": [],
        }
        self.write_board(self.initial_board)
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        self.write_approval_queue({"version": 1, "pending": [], "history": []})

    def write_board(self, board: dict) -> None:
        self.status_file.write_text(json.dumps(board, ensure_ascii=False, indent=2), encoding="utf-8")

    def read_board(self) -> dict:
        return json.loads(self.status_file.read_text(encoding="utf-8"))

    def read_task(self, task_id: str) -> dict:
        return next(t for t in self.read_board()["tasks"] if t["id"] == task_id)

    def write_runtime_state(self, data: dict) -> None:
        self.state_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def write_approval_queue(self, data: dict) -> None:
        self.approval_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def read_logs(self) -> list[dict]:
        if not self.log_file.exists():
            return []
        return [json.loads(line) for line in self.log_file.read_text(encoding="utf-8").splitlines() if line.strip()]

    def versions(self, source_id: str = "UX5-ATTRIBUTION", target_id: str = "UX5-BONUS") -> tuple[str, str]:
        return task_scope_version(self.read_task(source_id)), task_scope_version(self.read_task(target_id))

    def transfer(
        self,
        *,
        source_id: str = "UX5-ATTRIBUTION",
        target_id: str = "UX5-BONUS",
        scopes: list[str] | None = None,
        remaining_scopes: dict[str, list[str]] | None = None,
        transfer_id: str | None = None,
        reason: str = "Transfer commissions write_scopes atomically",
        expected_source_version: str | None = None,
        expected_target_version: str | None = None,
        environ: dict[str, str] | None = None,
    ):
        src_ver, tgt_ver = self.versions(source_id, target_id)
        env = {"AI_NAME": "Supervisor"}
        if environ is not None:
            env.update(environ)
        return transfer_write_scope(
            self.config,
            source_task_id=source_id,
            target_task_id=target_id,
            scopes=COMMISSIONS_SCOPES if scopes is None else scopes,
            expected_source_version=src_ver if expected_source_version is None else expected_source_version,
            expected_target_version=tgt_ver if expected_target_version is None else expected_target_version,
            reason=reason,
            remaining_scopes=remaining_scopes,
            transfer_id=transfer_id,
            environ=env,
        )

    def assert_board_unchanged(self, snapshot_bytes: bytes, log_count: int = 0) -> None:
        self.assertEqual(self.status_file.read_bytes(), snapshot_bytes)
        self.assertEqual(len(self.read_logs()), log_count)

    def create_commissions_files(self, names: Sequence[str] | list[str]) -> Path:
        commissions_dir = self.root / "apps/api/src/modules/commissions"
        commissions_dir.mkdir(parents=True, exist_ok=True)
        for name in names:
            target = commissions_dir / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f"# {name}\n", encoding="utf-8")
        return commissions_dir

    def make_git_worktree(self, name: str = "wt-attribution", *, create_base_ref: bool = True) -> tuple[Path, str]:
        wt = self.root / name
        wt.mkdir(parents=True, exist_ok=True)

        def git(*args: str) -> str:
            return subprocess.run(
                ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                cwd=wt,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()

        git("init", "-b", "feature/work")
        (wt / "README.md").write_text("base\n", encoding="utf-8")
        git("add", "README.md")
        git("commit", "-m", "base")
        base_sha = git("rev-parse", "HEAD")
        if create_base_ref:
            git("update-ref", "refs/remotes/origin/dev", base_sha)
        return wt, base_sha


class WriteScopeTransferTests(IsolatedTransferBoardCase):
    def test_reproduce_refusal_then_atomic_transfer_and_single_writer(self) -> None:
        # Note: on base b922c77ee1, `assign` had no write_scope conflict guard at all.
        # Here we verify the new guard rejects direct overlapping `assign` when
        # ATTRIBUTION is backlog with no active writer and directs callers to transfer-write-scope.
        before_bytes = self.status_file.read_bytes()
        refused_bonus = run_task_board_command(
            self.config,
            "assign",
            ["UX5-BONUS", "Claude2", "Claude"],
            environ={
                "AI_NAME": "Supervisor",
                "TASK_METADATA_JSON": json.dumps({"write_scopes": BONUS_OWN_SCOPES + COMMISSIONS_SCOPES}),
            },
        )
        self.assertFalse(refused_bonus.ok)
        self.assertIn("UX5-ATTRIBUTION", refused_bonus.error)
        self.assertIn("commissions", refused_bonus.error)
        self.assertIn(TRANSFER_WRITE_SCOPE_COMMAND, refused_bonus.error)
        self.assert_board_unchanged(before_bytes)

        refused_child = run_task_board_command(
            self.config,
            "assign",
            ["UX5-BONUS-DEV-9", "Codex2", "Codex", "Bonus child"],
            environ={
                "AI_NAME": "Supervisor",
                "TASK_METADATA_JSON": json.dumps({"write_scopes": ["apps/api/src/modules/commissions/payout.py"]}),
            },
        )
        self.assertFalse(refused_child.ok)
        self.assertIn("UX5-ATTRIBUTION", refused_child.error)
        self.assert_board_unchanged(before_bytes)

        # Transfer atomically through formal run_task_board_command entrypoint.
        result = self.transfer(transfer_id="xfer-bonus-commissions-1")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.payload["transfer_id"], "xfer-bonus-commissions-1")

        src = self.read_task("UX5-ATTRIBUTION")
        tgt = self.read_task("UX5-BONUS")
        self.assertEqual(src["write_scopes"], ATTRIBUTION_OWN_SCOPES)
        self.assertEqual(tgt["write_scopes"], BONUS_OWN_SCOPES + COMMISSIONS_SCOPES)
        self.assertEqual(src["status"], "backlog")
        self.assertEqual(tgt["status"], "backlog")
        self.assertEqual(src["write_scope_version"], 1)
        self.assertEqual(tgt["write_scope_version"], 1)

        # Zero overlap between source and target after transfer.
        for s_scope in src["write_scopes"]:
            for t_scope in COMMISSIONS_SCOPES:
                self.assertFalse(scopes_overlap(s_scope, t_scope))

        # Single-writer enforcement: assigning commissions/ back to source or a third card fails.
        after_bytes = self.status_file.read_bytes()
        for task_id, requested_scopes in (
            ("UX5-ATTRIBUTION", ATTRIBUTION_OWN_SCOPES + ["apps/api/src/modules/commissions/"]),
            ("UX5-THIRD", ["apps/api/src/modules/commissions/"]),
        ):
            refused = run_task_board_command(
                self.config,
                "assign",
                [task_id, "Codex2", "Codex"],
                environ={
                    "AI_NAME": "Supervisor",
                    "TASK_METADATA_JSON": json.dumps({"write_scopes": requested_scopes}),
                },
            )
            self.assertFalse(refused.ok)
            self.assertIn("UX5-BONUS", refused.error)
        self.assert_board_unchanged(after_bytes, log_count=1)

        # Audit log records the completed transfer.
        logs = self.read_logs()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["type"], "write_scope_transfer")
        self.assertEqual(logs[0]["source_task_id"], "UX5-ATTRIBUTION")
        self.assertEqual(logs[0]["target_task_id"], "UX5-BONUS")
        self.assertEqual(logs[0]["transfer_id"], "xfer-bonus-commissions-1")

    def test_legacy_overlap_deduplicates_without_leaving_source_overlap(self) -> None:
        board = self.read_board()
        board["tasks"][1]["write_scopes"] = BONUS_OWN_SCOPES + list(COMMISSIONS_SCOPES)
        self.write_board(board)

        result = self.transfer(transfer_id="xfer-dedup-1")
        self.assertTrue(result.ok, result.error)
        src = self.read_task("UX5-ATTRIBUTION")
        tgt = self.read_task("UX5-BONUS")
        self.assertEqual(src["write_scopes"], ATTRIBUTION_OWN_SCOPES)
        self.assertEqual(tgt["write_scopes"], BONUS_OWN_SCOPES + COMMISSIONS_SCOPES)
        self.assertEqual(len(tgt["write_scopes"]), len(set(tgt["write_scopes"])))

    def test_directory_partial_transfer_requires_disjoint_remaining_paths(self) -> None:
        dir_scope = "apps/api/src/modules/commissions/"
        sub_bonus = "apps/api/src/modules/commissions/bonus.py"
        sub_split = "apps/api/src/modules/commissions/split.py"
        sub_policy = "apps/api/src/modules/commissions/policy.py"
        self.create_commissions_files(["bonus.py", "split.py", "policy.py"])
        before_bytes = self.status_file.read_bytes()

        # 1. Missing remaining_scopes rejected.
        res = self.transfer(scopes=[sub_bonus])
        self.assertFalse(res.ok)
        self.assertIn("requires explicit remaining_scopes", res.error)
        self.assert_board_unchanged(before_bytes)

        # 2. Empty remaining_scopes list rejected.
        res = self.transfer(scopes=[sub_bonus], remaining_scopes={dir_scope: []})
        self.assertFalse(res.ok)
        self.assertIn("must not be empty", res.error)
        self.assert_board_unchanged(before_bytes)

        # 3. Overlapping remaining path rejected.
        res = self.transfer(scopes=[sub_bonus], remaining_scopes={dir_scope: [sub_split, sub_bonus]})
        self.assertFalse(res.ok)
        self.assertIn("overlaps transferred scope", res.error)
        self.assert_board_unchanged(before_bytes)

        # 4. Out-of-directory remaining path rejected.
        res = self.transfer(
            scopes=[sub_bonus],
            remaining_scopes={dir_scope: ["apps/api/src/modules/commissions_legacy/a.py"]},
        )
        self.assertFalse(res.ok)
        self.assertIn("must be strictly inside", res.error)
        self.assert_board_unchanged(before_bytes)

        # 5. Stray remaining_scopes key rejected.
        res = self.transfer(
            scopes=[sub_bonus],
            remaining_scopes={
                dir_scope: [sub_split, sub_policy],
                "apps/api/src/modules/crm/": ["apps/api/src/modules/crm/service.py"],
            },
        )
        self.assertFalse(res.ok)
        self.assertIn("Unused remaining_scopes", res.error)
        self.assert_board_unchanged(before_bytes)

        # 6. Specifying remaining_scopes on a whole transfer rejected.
        res = self.transfer(
            scopes=[dir_scope],
            remaining_scopes={dir_scope: [sub_split]},
        )
        self.assertFalse(res.ok)
        self.assertIn("fully transferred scope", res.error)
        self.assert_board_unchanged(before_bytes)

        # 7. Unowned / broader scope transfer rejected.
        res = self.transfer(scopes=["apps/api/src/modules/"])
        self.assertFalse(res.ok)
        self.assertIn("does not own requested scope", res.error)
        self.assert_board_unchanged(before_bytes)

        # 8. Valid lossless split succeeds with zero overlap and preserves all unrelated scopes.
        res = self.transfer(
            scopes=[sub_bonus],
            remaining_scopes={dir_scope: [sub_split, sub_policy]},
        )
        self.assertTrue(res.ok, res.error)
        src_scopes = self.read_task("UX5-ATTRIBUTION")["write_scopes"]
        tgt_scopes = self.read_task("UX5-BONUS")["write_scopes"]
        self.assertNotIn(dir_scope, src_scopes)
        self.assertNotIn(sub_bonus, src_scopes)
        self.assertIn(sub_split, src_scopes)
        self.assertIn(sub_policy, src_scopes)
        self.assertIn("apps/api/src/modules/commissions_legacy/", src_scopes)
        for unrelated in ATTRIBUTION_OWN_SCOPES:
            self.assertIn(unrelated, src_scopes)
        self.assertIn(sub_bonus, tgt_scopes)
        self.assertFalse(any(scopes_overlap(s, sub_bonus) for s in src_scopes))

    def test_glob_scope_rules(self) -> None:
        board = self.read_board()
        board["tasks"][0]["write_scopes"] = [
            "apps/api/src/modules/crm/",
            "apps/api/src/modules/commissions/*.py",
        ]
        self.write_board(board)
        before_bytes = self.status_file.read_bytes()

        # Splitting a glob scope is rejected.
        res = self.transfer(
            scopes=["apps/api/src/modules/commissions/bonus.py"],
            remaining_scopes={"apps/api/src/modules/commissions/*.py": ["apps/api/src/modules/commissions/split.py"]},
        )
        self.assertFalse(res.ok)
        self.assertIn("does not own requested scope", res.error)
        self.assert_board_unchanged(before_bytes)

        # Exact glob transfer succeeds while source retains unrelated scope.
        res = self.transfer(scopes=["apps/api/src/modules/commissions/*.py"])
        self.assertTrue(res.ok, res.error)
        self.assertEqual(self.read_task("UX5-ATTRIBUTION")["write_scopes"], ["apps/api/src/modules/crm/"])
        self.assertIn("apps/api/src/modules/commissions/*.py", self.read_task("UX5-BONUS")["write_scopes"])

    def test_finding3_directory_split_overlap_and_uncovered_files_rejected(self) -> None:
        dir_scope = "apps/api/src/modules/commissions/"
        calc = f"{dir_scope}calculation.py"
        domain = f"{dir_scope}domain.py"
        service = f"{dir_scope}service.py"

        # Case 1: Both A and B already hold D; splitting D transfers calculation.py
        # with remaining=[domain.py], which overlaps B's existing D -> REJECTED.
        self.create_commissions_files(["calculation.py", "domain.py"])
        board = deepcopy(self.initial_board)
        board["tasks"][0]["write_scopes"] = ATTRIBUTION_OWN_SCOPES + [dir_scope]
        board["tasks"][1]["write_scopes"] = BONUS_OWN_SCOPES + [dir_scope]
        self.write_board(board)
        res = self.transfer(scopes=[calc], remaining_scopes={dir_scope: [domain]})
        self.assertFalse(res.ok)
        self.assertIn("overlaps target scope", res.error)

        # Case 2: Only A holds D, repo has service.py too; omitting service.py loses coverage -> REJECTED.
        self.create_commissions_files(["calculation.py", "domain.py", "service.py"])
        board_only_a = deepcopy(self.initial_board)
        board_only_a["tasks"][0]["write_scopes"] = ATTRIBUTION_OWN_SCOPES + [dir_scope]
        board_only_a["tasks"][1]["write_scopes"] = list(BONUS_OWN_SCOPES)
        self.write_board(board_only_a)
        res_loss = self.transfer(scopes=[calc], remaining_scopes={dir_scope: [domain]})
        self.assertFalse(res_loss.ok)
        self.assertIn("uncovered file", res_loss.error)
        self.assertIn(service, res_loss.error)

        # Case 3: Missing directory on disk cannot prove lossless coverage -> REJECTED.
        import shutil

        shutil.rmtree(self.root / "apps/api/src/modules/commissions")
        res_missing = self.transfer(scopes=[calc], remaining_scopes={dir_scope: [domain, service]})
        self.assertFalse(res_missing.ok)
        self.assertIn("directory does not exist", res_missing.error)

        # Case 4: Valid lossless split covering all 3 files succeeds and dispatches disjointly.
        self.create_commissions_files(["calculation.py", "domain.py", "service.py"])
        res_ok = self.transfer(scopes=[calc], remaining_scopes={dir_scope: [domain, service]})
        self.assertTrue(res_ok.ok, res_ok.error)
        src_scopes = self.read_task("UX5-ATTRIBUTION")["write_scopes"]
        tgt_scopes = self.read_task("UX5-BONUS")["write_scopes"]
        self.assertIn(domain, src_scopes)
        self.assertIn(service, src_scopes)
        self.assertNotIn(calc, src_scopes)
        self.assertIn(calc, tgt_scopes)
        for unrelated in ATTRIBUTION_OWN_SCOPES:
            self.assertIn(unrelated, src_scopes)

    def test_finding4_refuses_emptying_source_and_non_writable_target(self) -> None:
        dir_scope = "apps/api/src/modules/commissions/"
        # 1. Emptying source's last write_scope is rejected.
        board = deepcopy(self.initial_board)
        board["tasks"][0]["write_scopes"] = [dir_scope]
        self.write_board(board)
        before_bytes = self.status_file.read_bytes()
        res = self.transfer(scopes=[dir_scope])
        self.assertFalse(res.ok)
        self.assertIn("Cannot empty write_scopes", res.error)
        self.assert_board_unchanged(before_bytes)

        # Confirm why: cloud_relay_tool.land treats scopes=[] as unchecked (ok=True, scopes_checked=False).
        sys.path.insert(0, str(TOOL_ROOT / "bin"))
        import cloud_relay_tool  # noqa: E402

        fake_sha = "a" * 40

        def fake_git(*args: str, timeout: float = 120.0):
            if args[0] == "rev-parse" and args[1].startswith("refs/remotes/origin/"):
                return subprocess.CompletedProcess(args, 0, stdout=fake_sha + "\n", stderr="")
            if args[0] == "rev-parse" and args[1] == "--abbrev-ref":
                return subprocess.CompletedProcess(args, 0, stdout="feature/a\n", stderr="")
            if args[0] == "diff":
                return subprocess.CompletedProcess(args, 0, stdout=f"{dir_scope}payout.py\n", stderr="")
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        with mock.patch.object(cloud_relay_tool, "_git", side_effect=fake_git):
            land_result = cloud_relay_tool.land("feature/a", "dev", fake_sha, [])
        self.assertTrue(land_result["ok"])
        self.assertFalse(land_result["scopes_checked"])

        # 2. Target with mutates_canonical=False / task_class="report" cannot receive write_scopes.
        board_report = deepcopy(self.initial_board)
        board_report["tasks"][1]["mutates_canonical"] = False
        board_report["tasks"][1]["task_class"] = "report"
        self.write_board(board_report)
        res_report = self.transfer()
        self.assertFalse(res_report.ok)
        self.assertIn("non-writable task", res_report.error)

        # 3. Assign cannot create a non-writable task with write_scopes either.
        res_assign_report = run_task_board_command(
            self.config,
            "assign",
            ["UX5-REPORT", "Codex2", "Codex", "Read-only report"],
            environ={
                "AI_NAME": "Supervisor",
                "TASK_METADATA_JSON": json.dumps(
                    {
                        "mutates_canonical": False,
                        "task_class": "report",
                        "write_scopes": ["docs/reports/"],
                    }
                ),
            },
        )
        self.assertFalse(res_assign_report.ok)
        self.assertIn("non-writable task", res_assign_report.error)

    def test_preserves_candidate_approval_history_deps_acceptance_and_status(self) -> None:
        board = self.read_board()
        src = board["tasks"][0]
        src.update(
            {
                "status": "acceptance",
                "candidate_sha": "a" * 40,
                "reviewed_sha": "a" * 40,
                "ci_sha": "a" * 40,
                "ci_status": "success",
                "merge_sha": "b" * 40,
                "candidate_generation": "gen-src-1",
                "candidate_branch": "claude2/ux5-attribution",
                "candidate_review_handoff": {
                    "owner": "Claude2",
                    "reviewer": "Claude",
                    "candidate_sha": "a" * 40,
                    "candidate_generation": "gen-src-1",
                    "candidate_branch": "claude2/ux5-attribution",
                },
                "acceptance_evidence": {"operational_acceptance_sha": "b" * 40},
                "acceptance_review_history": [{"request_id": "req-1", "state": "declined"}],
                "worker_outcomes": {"run-1": {"outcome": "advanced", "command": "approve"}},
                "previous_owners": ["Codex"],
                "seat_fallbacks": [{"seat": "reviewer", "previous": "Codex2", "current": "Claude"}],
                "depends_on": ["UX5-FOUNDATION"],
            }
        )
        tgt = board["tasks"][1]
        tgt.update(
            {
                "status": "blocked",
                "waiting_for": "Codex",
                "depends_on": ["UX5-FOUNDATION", "UX5-ATTRIBUTION", "UX5-LEDGER"],
                "evidence_refs": ["database/proposals/ux-v5/bonus/complete-flow.patch"],
            }
        )
        self.write_board(board)
        before_src = deepcopy(src)
        before_tgt = deepcopy(tgt)

        res = self.transfer(transfer_id="xfer-preserve-1")
        self.assertTrue(res.ok, res.error)

        after_src = self.read_task("UX5-ATTRIBUTION")
        after_tgt = self.read_task("UX5-BONUS")
        mutable_keys = {"write_scopes", "write_scope_version", "last_update", "write_scope_transfer_history"}
        for key, value in before_src.items():
            if key not in mutable_keys:
                self.assertEqual(after_src[key], value, f"source.{key} drifted")
        for key, value in before_tgt.items():
            if key not in mutable_keys:
                self.assertEqual(after_tgt[key], value, f"target.{key} drifted")
        self.assertEqual(after_src["status"], "acceptance")
        self.assertEqual(after_tgt["status"], "blocked")

    def test_rejects_unauthorized_stale_and_unknown_states(self) -> None:
        before_bytes = self.status_file.read_bytes()

        # Authority checks.
        for env in (
            {"AI_NAME": ""},
            {"AI_NAME": "Claude2"},
            {"AI_NAME": "Supervisor", "ORCH_RUN_ID": "worker-1"},
            {"AI_NAME": "Supervisor", "ORCH_DISPATCH_ROLE": "owner"},
        ):
            with self.subTest(env=env):
                res = self.transfer(environ=env)
                self.assertFalse(res.ok)
                self.assert_board_unchanged(before_bytes)

        # Payload / argument checks.
        src_v, tgt_v = self.versions()
        for bad_res in (
            self.transfer(source_id="UX5-ATTRIBUTION", target_id="UX5-ATTRIBUTION"),
            self.transfer(reason="   "),
            self.transfer(scopes=[]),
            self.transfer(scopes=["apps/api/src/modules/commissions/", "apps/api/src/modules/commissions/"]),
            self.transfer(scopes=["apps/api/src/modules/commissions/", "apps/api/src/modules/commissions/a.py"]),
            self.transfer(expected_source_version="v1:stale"),
            self.transfer(expected_target_version="v1:stale"),
            run_task_board_command(
                self.config,
                TRANSFER_WRITE_SCOPE_COMMAND,
                ["UX5-ATTRIBUTION", "UX5-BONUS", "bad", json.dumps({"scopes": COMMISSIONS_SCOPES})],
                environ={"AI_NAME": "Supervisor", TRANSFER_PAYLOAD_ENV: json.dumps({"scopes": ["apps/api/"]})},
            ),
            run_task_board_command(
                self.config,
                TRANSFER_WRITE_SCOPE_COMMAND,
                ["UX5-ATTRIBUTION", "UX5-BONUS", "bad"],
                environ={
                    "AI_NAME": "Supervisor",
                    TRANSFER_PAYLOAD_ENV: json.dumps(
                        {
                            "scopes": COMMISSIONS_SCOPES,
                            "expected_source_version": src_v,
                            "expected_target_version": tgt_v,
                            "unexpected_key": 1,
                        }
                    ),
                },
            ),
        ):
            self.assertFalse(bad_res.ok)
            self.assert_board_unchanged(before_bytes)

        # Version drift after any task mutation.
        self.assertTrue(
            run_task_board_command(
                self.config, "note", ["UX5-ATTRIBUTION", "Minor status note"], environ={"AI_NAME": "Claude2"}
            ).ok
        )
        drifted_bytes = self.status_file.read_bytes()
        stale_res = self.transfer(expected_source_version=src_v, expected_target_version=tgt_v)
        self.assertFalse(stale_res.ok)
        self.assertIn("version mismatch", stale_res.error)
        self.assert_board_unchanged(drifted_bytes, log_count=1)

    def test_rejects_active_or_unknown_worker_leases_and_missing_corrupt_runtime(self) -> None:
        before_bytes = self.status_file.read_bytes()

        # Every active worker status + unknown status.
        for status in (*sorted(ACTIVE_WORKER_STATUSES), "mystery_state"):
            with self.subTest(worker_status=status):
                self.write_runtime_state(
                    {"workers": {"w1": {"task_id": "UX5-ATTRIBUTION", "status": status}}}
                )
                res = self.transfer()
                self.assertFalse(res.ok)
                self.assertIn("active or unknown worker lease", res.error)
                self.assert_board_unchanged(before_bytes)

        # Unconsumed worker result deliverable.
        result_file = self.root / "result.json"
        result_file.write_text('{"outcome": "progress"}', encoding="utf-8")
        self.write_runtime_state(
            {
                "workers": {
                    "w1": {
                        "task_id": "UX5-BONUS",
                        "status": "completed",
                        "result_path": str(result_file),
                    }
                }
            }
        )
        res = self.transfer()
        self.assertFalse(res.ok)
        self.assertIn("worker deliverable", res.error)
        self.assert_board_unchanged(before_bytes)

        # Missing or malformed state.json and approval-queue.json.
        self.state_file.unlink()
        self.assertFalse(self.transfer().ok)
        self.state_file.write_text("{broken", encoding="utf-8")
        self.assertFalse(self.transfer().ok)
        self.write_runtime_state({"workers": {}})

        self.approval_file.unlink()
        self.assertFalse(self.transfer().ok)
        self.approval_file.write_text("{broken", encoding="utf-8")
        self.assertFalse(self.transfer().ok)
        self.write_approval_queue({"version": 1, "pending": []})

        # Malformed events.jsonl.
        self.event_queue_file.write_text("{broken\n", encoding="utf-8")
        self.assertFalse(self.transfer().ok)
        self.assert_board_unchanged(before_bytes)

    def test_rejects_pending_handoffs_approvals_queues_and_deliverables(self) -> None:
        base_board = deepcopy(self.initial_board)

        # Pending board handoff.
        b = deepcopy(base_board)
        b["handoffs"] = [{"task_id": "UX5-ATTRIBUTION", "from": "Claude", "to": "Claude2", "status": "pending"}]
        self.write_board(b)
        self.assertFalse(self.transfer().ok)

        # pending_handoff_keys using canonical watch_events.handoff_key pipe format.
        self.write_board(base_board)
        self.write_runtime_state(
            {
                "workers": {},
                "pending_handoff_keys": ["UX5-BONUS|Claude|Claude2|2026-12-27T02:43:00Z|Review"],
            }
        )
        self.assertFalse(self.transfer().ok)

        # Pending queue.events entry.
        self.write_runtime_state(
            {"workers": {}, "queue": {"events": {"evt-1": {"task_id": "UX5-ATTRIBUTION", "status": "queued"}}}}
        )
        self.assertFalse(self.transfer().ok)

        # Queued event in event-queue.jsonl without terminal record.
        self.write_runtime_state({"workers": {}, "queue": {"events": {}}})
        self.event_queue_file.write_text(
            json.dumps({"event_id": "evt-9", "task_id": "UX5-BONUS"}) + "\n", encoding="utf-8"
        )
        self.assertFalse(self.transfer().ok)
        self.event_queue_file.write_text("", encoding="utf-8")

        # Pending approvals: direct task_id, indirect worker_run_id, and unattributable.
        self.write_runtime_state({"workers": {"w1": {"task_id": "UX5-ATTRIBUTION", "status": "completed"}}})
        for pending in (
            [{"task_id": "UX5-BONUS", "status": "pending"}],
            [{"worker_run_id": "w1", "status": "pending"}],
            [{"status": "pending"}],
        ):
            with self.subTest(pending=pending):
                self.write_approval_queue({"version": 1, "pending": pending})
                self.assertFalse(self.transfer().ok)
        self.write_approval_queue({"version": 1, "pending": []})

        # Task-level approval fields, unresolved acceptance_review_request, unmerged candidate, forbidden statuses.
        for task_idx, patch in (
            (0, {"pending_approval": True}),
            (1, {"pending_review_decision": True}),
            (0, {"acceptance_review_request": {"state": "pending"}}),
            (0, {"candidate_sha": "c" * 40}),
            (1, {"candidate_review_handoff": {"owner": "Claude2"}}),
            (0, {"status": "acceptance"}),  # missing merge_sha
            (0, {"status": "in_progress"}),
            (0, {"status": "review"}),
            (0, {"status": "done"}),
            (1, {"status": "acceptance"}),
            (1, {"status": "integrating"}),
            (1, {"status": "done"}),
        ):
            with self.subTest(task_idx=task_idx, patch=patch):
                b = deepcopy(base_board)
                b["tasks"][task_idx].update(patch)
                self.write_board(b)
                self.assertFalse(self.transfer().ok)

    def test_real_git_worktree_dirty_and_unmerged_commits_rejected_clean_allowed(self) -> None:
        wt = self.root / "wt-attribution"
        wt.mkdir()

        def git(*args: str) -> str:
            return subprocess.run(
                ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                cwd=wt,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()

        git("init", "-b", "dev")
        (wt / "README.md").write_text("base\n", encoding="utf-8")
        git("add", "README.md")
        git("commit", "-m", "base")
        base_sha = git("rev-parse", "HEAD")
        git("update-ref", "refs/remotes/origin/dev", base_sha)

        self.write_runtime_state(
            {"workers": {"w1": {"task_id": "UX5-ATTRIBUTION", "status": "completed", "worktree_path": str(wt)}}}
        )

        # Dirty worktree -> rejected.
        (wt / "dirty.txt").write_text("uncommitted", encoding="utf-8")
        res = self.transfer()
        self.assertFalse(res.ok)
        self.assertIn("Unsaved uncommitted changes", res.error)

        # Unmerged local commit -> rejected.
        git("add", "dirty.txt")
        git("commit", "-m", "unmerged local work")
        res = self.transfer()
        self.assertFalse(res.ok)
        self.assertIn("Unmerged local commits", res.error)

        # Reset back to origin/dev (clean, 0 ahead) -> allowed.
        git("reset", "--hard", base_sha)
        res = self.transfer()
        self.assertTrue(res.ok, res.error)

    def test_finding5_worktree_pid_base_ref_merge_sha_and_deliverable_identity(self) -> None:
        # 1. Dirty worktree recorded in supervisor_runtime's workspace_root field -> REJECTED.
        wt, base_sha = self.make_git_worktree("wt-ws-root")
        (wt / "dirty.txt").write_text("uncommitted", encoding="utf-8")
        self.write_runtime_state(
            {"workers": {"w1": {"task_id": "UX5-ATTRIBUTION", "status": "completed", "workspace_root": str(wt)}}}
        )
        res = self.transfer()
        self.assertFalse(res.ok)
        self.assertIn("Unsaved uncommitted changes", res.error)
        (wt / "dirty.txt").unlink()

        # 2. Completed worker with still-alive PID -> REJECTED.
        self.write_runtime_state(
            {
                "workers": {
                    "w1": {
                        "task_id": "UX5-ATTRIBUTION",
                        "status": "completed",
                        "workspace_root": str(wt),
                        "pid": os.getpid(),
                    }
                }
            }
        )
        res_pid = self.transfer()
        self.assertFalse(res_pid.ok)
        self.assertIn("still alive", res_pid.error)

        # 3. Workspace still held in active_worker_workspace_roots -> REJECTED.
        self.write_runtime_state(
            {
                "workers": {
                    "w1": {"task_id": "UX5-ATTRIBUTION", "status": "completed", "workspace_root": str(wt)},
                    "w2": {"task_id": "UX5-OTHER", "status": "running", "workspace_root": str(wt)},
                }
            }
        )
        res_held = self.transfer()
        self.assertFalse(res_held.ok)
        self.assertIn("still held by an active worker", res_held.error)

        # 4. Disappeared worktree path -> REJECTED.
        self.write_runtime_state(
            {
                "workers": {
                    "w1": {
                        "task_id": "UX5-ATTRIBUTION",
                        "status": "completed",
                        "workspace_root": str(self.root / "nonexistent-wt"),
                    }
                }
            }
        )
        res_gone = self.transfer()
        self.assertFalse(res_gone.ok)
        self.assertIn("disappeared worktree", res_gone.error)

        # 5. Worktree without provable base ref -> REJECTED.
        wt_no_base, _ = self.make_git_worktree("wt-no-base", create_base_ref=False)
        self.write_runtime_state(
            {"workers": {"w1": {"task_id": "UX5-ATTRIBUTION", "status": "completed", "workspace_root": str(wt_no_base)}}}
        )
        res_nobase = self.transfer()
        self.assertFalse(res_nobase.ok)
        self.assertIn("Cannot prove base ref", res_nobase.error)

        # 6. Arbitrary merge_sha="unknown" -> REJECTED.
        board_bad_sha = deepcopy(self.initial_board)
        board_bad_sha["tasks"][0]["merge_sha"] = "unknown"
        self.write_board(board_bad_sha)
        self.write_runtime_state({"workers": {}})
        res_sha = self.transfer()
        self.assertFalse(res_sha.ok)
        self.assertIn("invalid merge_sha", res_sha.error)
        self.write_board(self.initial_board)

        # 7. Antigravity log_path unconsumed result -> REJECTED; exact consumed_result_id -> ALLOWED.
        valid_outcome = {
            "outcome": "progress",
            "summary": "Saved work",
            "task_status_written": "progress",
            "blocker": None,
            "verification": ["ok"],
        }
        agy_log = self.root / "agy.jsonl"
        agy_log.write_text(
            json.dumps({"event": "result", "result": {"status": "SUCCESS", "structured_output": valid_outcome}}) + "\n",
            encoding="utf-8",
        )
        self.write_runtime_state(
            {
                "workers": {
                    "agy-1": {
                        "run_id": "agy-1",
                        "task_id": "UX5-ATTRIBUTION",
                        "mode": "antigravity",
                        "status": "completed",
                        "log_path": str(agy_log),
                    }
                }
            }
        )
        res_agy = self.transfer()
        self.assertFalse(res_agy.ok)
        self.assertIn("unconsumed or mismatched worker deliverable", res_agy.error)

        # 8. Codex result_path with mismatched consumed_result_id -> REJECTED; exact match -> ALLOWED.
        codex_result = self.root / "codex-result.json"
        codex_result.write_text(json.dumps(valid_outcome), encoding="utf-8")
        self.write_runtime_state(
            {
                "workers": {
                    "codex-1": {
                        "run_id": "codex-1",
                        "task_id": "UX5-BONUS",
                        "status": "completed",
                        "result_path": str(codex_result),
                        "consumed_result_id": "outcome:codex-1:stale",
                    }
                }
            }
        )
        res_codex_bad = self.transfer()
        self.assertFalse(res_codex_bad.ok)
        self.assertIn("unconsumed or mismatched worker deliverable", res_codex_bad.error)

        self.write_runtime_state(
            {
                "workers": {
                    "agy-1": {
                        "run_id": "agy-1",
                        "task_id": "UX5-ATTRIBUTION",
                        "mode": "antigravity",
                        "status": "completed",
                        "log_path": str(agy_log),
                        "consumed_result_id": outcome_id("agy-1", valid_outcome),
                    },
                    "codex-1": {
                        "run_id": "codex-1",
                        "task_id": "UX5-BONUS",
                        "status": "completed",
                        "result_path": str(codex_result),
                        "consumed_result_id": outcome_id("codex-1", valid_outcome),
                    },
                }
            }
        )
        res_ok = self.transfer(transfer_id="xfer-f5-ok")
        self.assertTrue(res_ok.ok, res_ok.error)
        self.assertTrue(base_sha)

    def test_finding6_canonical_handoff_keys_approval_status_and_event_queue_paths(self) -> None:
        # 1. Canonical watch_events.handoff_key pipe format blocks matching task; malformed blocks fail-closed.
        for bad_key in (
            "UX5-ATTRIBUTION|Claude|Claude2|2026-12-27T02:43:00Z|Review",
            "UX5-BONUS|Claude|Claude2|2026-12-27T02:43:00Z|Review",
            "handoff:UX5-BONUS:Claude2",
            "not-a-valid-key",
        ):
            with self.subTest(bad_key=bad_key):
                self.write_runtime_state({"workers": {}, "pending_handoff_keys": [bad_key]})
                res = self.transfer()
                self.assertFalse(res.ok)
                self.assertIn("pending handoff key", res.error)

        # Unrelated task in valid canonical pipe format is allowed.
        self.write_runtime_state(
            {
                "workers": {},
                "pending_handoff_keys": ["UX5-OTHER|Claude|Claude2|2026-12-27T02:43:00Z|Unrelated"],
            }
        )

        # 2. Unknown status in approval-queue pending list -> REJECTED.
        for unknown_status in ("in_review", "mystery"):
            with self.subTest(unknown_status=unknown_status):
                self.write_approval_queue(
                    {"version": 1, "pending": [{"task_id": "UX5-BONUS", "status": unknown_status}]}
                )
                res = self.transfer()
                self.assertFalse(res.ok)
                self.assertIn("unknown status", res.error)
        self.write_approval_queue({"version": 1, "pending": []})

        # 3. Missing event queue file -> REJECTED.
        self.event_queue_file.unlink()
        res_missing = self.transfer()
        self.assertFalse(res_missing.ok)
        self.assertIn("event queue file is missing", res_missing.error)

        # 4. Explicit empty ORCH_EVENT_QUEUE_FILE -> REJECTED.
        res_empty_env = self.transfer(environ={"ORCH_EVENT_QUEUE_FILE": ""})
        self.assertFalse(res_empty_env.ok)
        self.assertIn("explicitly empty", res_empty_env.error)

        # 5. Omitting paths.event_queue falls back to authoritative .orchestrator/event-queue.jsonl.
        self.event_queue_file.write_text(
            json.dumps({"event_id": "evt-a", "task_id": "UX5-ATTRIBUTION"}) + "\n"
            + json.dumps({"event_id": "evt-b", "task_id": "UX5-BONUS"}) + "\n",
            encoding="utf-8",
        )
        cfg_no_queue = deepcopy(self.config)
        cfg_no_queue["paths"].pop("event_queue")
        src_v, tgt_v = self.versions()
        res_omitted = transfer_write_scope(
            cfg_no_queue,
            source_task_id="UX5-ATTRIBUTION",
            target_task_id="UX5-BONUS",
            scopes=COMMISSIONS_SCOPES,
            expected_source_version=src_v,
            expected_target_version=tgt_v,
            reason="Should inspect default event-queue.jsonl",
            environ={"AI_NAME": "Supervisor"},
        )
        self.assertFalse(res_omitted.ok)
        self.assertIn("not yet terminal", res_omitted.error)

        # Clear event queue and confirm unrelated pipe handoff key passes.
        self.event_queue_file.write_text("", encoding="utf-8")
        res_ok = self.transfer(transfer_id="xfer-f6-ok")
        self.assertTrue(res_ok.ok, res_ok.error)

    def test_rejects_third_open_task_conflict_ignores_closed(self) -> None:
        board = self.read_board()
        board["tasks"].append(
            {
                "id": "UX5-DONE",
                "owner": "Codex",
                "reviewer": "Codex2",
                "status": "done",
                "write_scopes": list(COMMISSIONS_SCOPES),
            }
        )
        self.write_board(board)
        # Closed third task does not block transfer.
        res = self.transfer(transfer_id="xfer-ignore-done")
        self.assertTrue(res.ok, res.error)

        # Reset and add an open conflicting third task.
        board2 = deepcopy(self.initial_board)
        board2["tasks"].append(
            {
                "id": "UX5-CONFLICT",
                "owner": "Codex",
                "reviewer": "Codex2",
                "status": "todo",
                "write_scopes": ["apps/api/src/modules/commissions/payout.py"],
            }
        )
        self.write_board(board2)
        res2 = self.transfer()
        self.assertFalse(res2.ok)
        self.assertIn("UX5-CONFLICT", res2.error)

    def test_replay_rejected(self) -> None:
        src_v, tgt_v = self.versions()
        first = self.transfer(transfer_id="xfer-replay-id", expected_source_version=src_v, expected_target_version=tgt_v)
        self.assertTrue(first.ok, first.error)

        # Replay with old versions rejected.
        replay_old = self.transfer(
            transfer_id="xfer-replay-id",
            expected_source_version=src_v,
            expected_target_version=tgt_v,
        )
        self.assertFalse(replay_old.ok)
        self.assertIn("version mismatch", replay_old.error)

        # Replay with fresh versions and same transfer_id rejected.
        replay_same_id = self.transfer(transfer_id="xfer-replay-id")
        self.assertFalse(replay_same_id.ok)
        self.assertIn("Replay rejected", replay_same_id.error)
        self.assertEqual(len(self.read_logs()), 1)

    def test_concurrent_thread_and_process_races_allow_exactly_one_winner(self) -> None:
        src_v, tgt_v = self.versions()

        def thread_attempt(idx: int):
            return self.transfer(
                transfer_id=f"xfer-thread-{idx}",
                expected_source_version=src_v,
                expected_target_version=tgt_v,
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(thread_attempt, (1, 2)))
        successes = [r for r in results if r.ok]
        failures = [r for r in results if not r.ok]
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(failures), 1)
        self.assertIn("version mismatch", failures[0].error)
        self.assertEqual(len(self.read_logs()), 1)

        # Multi-process race via real ai_status.py subprocesses.
        self.write_board(self.initial_board)
        self.log_file.unlink(missing_ok=True)
        src_v2, tgt_v2 = self.versions()
        procs = []
        for idx in (1, 2):
            payload = {
                "scopes": COMMISSIONS_SCOPES,
                "expected_source_version": src_v2,
                "expected_target_version": tgt_v2,
                "transfer_id": f"xfer-proc-{idx}",
            }
            env = {
                **os.environ,
                "AI_STATUS_ROOT": str(self.root),
                "ORCH_STATUS_ROOT": str(self.root),
                "ORCH_STATE_FILE": str(self.state_file),
                "ORCH_APPROVAL_QUEUE_FILE": str(self.approval_file),
                "ORCH_EVENT_QUEUE_FILE": str(self.event_queue_file),
                "AI_NAME": "Supervisor",
                TRANSFER_PAYLOAD_ENV: json.dumps(payload),
            }
            procs.append(
                subprocess.Popen(
                    [
                        sys.executable,
                        str(AI_STATUS_SCRIPT),
                        TRANSFER_WRITE_SCOPE_COMMAND,
                        "UX5-ATTRIBUTION",
                        "UX5-BONUS",
                        f"Concurrent process transfer {idx}",
                    ],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
            )
        outcomes = [(p.wait(timeout=30), p.communicate()[1]) for p in procs]
        ok_procs = [o for o in outcomes if o[0] == 0]
        fail_procs = [o for o in outcomes if o[0] != 0]
        self.assertEqual(len(ok_procs), 1, outcomes)
        self.assertEqual(len(fail_procs), 1, outcomes)
        self.assertIn("version mismatch", fail_procs[0][1])
        self.assertEqual(len(self.read_logs()), 1)
        self.assertEqual(self.read_task("UX5-ATTRIBUTION")["write_scopes"], ATTRIBUTION_OWN_SCOPES)
        self.assertEqual(self.read_task("UX5-BONUS")["write_scopes"], BONUS_OWN_SCOPES + COMMISSIONS_SCOPES)

    def test_sync_failure_rolls_back_board_and_skips_audit_log(self) -> None:
        before_bytes = self.status_file.read_bytes()

        # 1. Direct executor rollback test.
        saved: list[dict] = []
        state_holder = deepcopy(self.initial_board)

        def fail_sync(_state: dict) -> None:
            raise OSError("simulated sync failure")

        executor = TaskBoardCommandExecutor(
            TaskBoardCommandRuntime(
                status_file=self.status_file,
                load_state=lambda: deepcopy(state_holder),
                save_state=lambda payload: saved.append(deepcopy(payload)),
                sync_all=fail_sync,
                read_only_commands={},
                mutation_commands={},
            )
        )
        src_v, tgt_v = self.versions()
        with mock.patch.dict(
            os.environ,
            {
                "AI_NAME": "Supervisor",
                "ORCH_STATE_FILE": str(self.state_file),
                "ORCH_APPROVAL_QUEUE_FILE": str(self.approval_file),
                "ORCH_EVENT_QUEUE_FILE": str(self.event_queue_file),
                TRANSFER_PAYLOAD_ENV: json.dumps(
                    {
                        "scopes": COMMISSIONS_SCOPES,
                        "expected_source_version": src_v,
                        "expected_target_version": tgt_v,
                        "transfer_id": "xfer-fail-direct",
                    }
                ),
            },
        ):
            with self.assertRaisesRegex(OSError, "simulated sync failure"):
                executor.execute(TRANSFER_WRITE_SCOPE_COMMAND, ["UX5-ATTRIBUTION", "UX5-BONUS", "Should rollback"])
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["tasks"][0]["write_scopes"], ATTRIBUTION_OWN_SCOPES + COMMISSIONS_SCOPES)
        self.assertEqual(saved[0]["tasks"][1]["write_scopes"], BONUS_OWN_SCOPES)
        self.assertEqual(len(self.read_logs()), 0)

        # 2. Full run_task_board_command rollback when write_current_work fails AFTER save_state writes.
        module = _load_task_board_module(self.root, AI_STATUS_SCRIPT)
        with mock.patch.object(module, "write_current_work", side_effect=OSError("disk full during render")):
            res = self.transfer(transfer_id="xfer-fail-full")
        self.assertFalse(res.ok)
        self.assertIn("disk full during render", res.error)
        self.assertEqual(self.read_task("UX5-ATTRIBUTION")["write_scopes"], ATTRIBUTION_OWN_SCOPES + COMMISSIONS_SCOPES)
        self.assertEqual(self.read_task("UX5-BONUS")["write_scopes"], BONUS_OWN_SCOPES)
        self.assertEqual(len(self.read_logs()), 0)
        self.assertEqual(
            json.loads(self.status_file.read_text(encoding="utf-8"))["tasks"],
            json.loads(before_bytes.decode("utf-8"))["tasks"],
        )

    def test_finding2a_interleaved_dispatch_during_sync_cannot_see_uncommitted_transfer(self) -> None:
        board = self.read_board()
        board["tasks"][1]["owner"] = "Codex2"
        board["tasks"][1]["reviewer"] = "Codex"
        self.write_board(board)
        before_tasks = self.read_board()["tasks"]

        module = _load_task_board_module(self.root, AI_STATUS_SCRIPT)
        delivered: list[tuple[str | None, list[str]]] = []

        def fake_deliver(request):
            task_meta = (request.metadata or {}).get("task") or {}
            delivered.append((request.task_id, list(task_meta.get("write_scopes") or [])))
            return DeliveryResult(True, "codex", request.agent_id, request.agent_id, True, False, run_id=f"run-{len(delivered)}")

        def interleaved_fail(_state, _logs):
            rt_state = {"workers": {}, "queue": {"events": {}}}
            with (
                mock.patch.object(
                    runtime,
                    "ensure_execution_workspace",
                    return_value=(self.root, "dev", "dev", "existing_worktree"),
                ),
                mock.patch.object(runtime, "build_adapter") as adapter,
            ):
                adapter.return_value.deliver.side_effect = fake_deliver
                runtime.dispatch_ready_tasks(self.config, rt_state, {"providers": {}})
                runtime.process_queue(self.config, rt_state, {"providers": {}})
            raise OSError("disk full after interleaved dispatch")

        with mock.patch.object(module, "write_current_work", side_effect=interleaved_fail):
            res = self.transfer(transfer_id="xfer-2a-fail")
        self.assertFalse(res.ok)
        self.assertIn("disk full after interleaved dispatch", res.error)
        self.assertEqual(self.read_board()["tasks"], before_tasks)
        self.assertEqual(
            [entry for entry in self.read_logs() if entry.get("type") == "write_scope_transfer"],
            [],
        )
        for task_id, scopes in delivered:
            if task_id == "UX5-BONUS":
                self.assertNotIn("apps/api/src/modules/commissions/", scopes)

        # Also test non-failing write_current_work that queues an event for A:
        # locked pre-commit re-check must abort BEFORE ai-status.json is overwritten.
        # Reset runtime state before testing the non-failing pre-commit queue-event abort
        # (the interleaved dispatch above persisted active worker run-1 to state.json).
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        self.event_queue_file.write_text("", encoding="utf-8")

        def interleaved_enqueue(_state, _logs):
            self.event_queue_file.write_text(
                json.dumps({"event_id": "evt-race-a", "task_id": "UX5-ATTRIBUTION"}) + "\n",
                encoding="utf-8",
            )

        with mock.patch.object(module, "write_current_work", side_effect=interleaved_enqueue):
            res_abort = self.transfer(transfer_id="xfer-2a-precommit-abort")
        self.assertFalse(res_abort.ok)
        self.assertIn("not yet terminal", res_abort.error)
        self.assertEqual(self.read_board()["tasks"], before_tasks)
        self.assertEqual(
            [entry for entry in self.read_logs() if entry.get("type") == "write_scope_transfer"],
            [],
        )

    def test_finding2b_audit_failure_rollback_retry_idempotency_and_recovery(self) -> None:
        before_tasks = self.read_board()["tasks"]
        src_v, tgt_v = self.versions()

        # 1. Audit append failure rolls back board, writes 0 audit logs, allows clean retry with same transfer_id.
        with mock.patch.object(task_board_commands, "append_transfer_audit_log", side_effect=OSError("audit disk full")):
            failed = self.transfer(
                transfer_id="xfer-2b-retry",
                expected_source_version=src_v,
                expected_target_version=tgt_v,
            )
        self.assertFalse(failed.ok)
        self.assertIn("audit disk full", failed.error)
        self.assertEqual(self.read_board()["tasks"], before_tasks)
        self.assertEqual(len(self.read_logs()), 0)

        retried = self.transfer(
            transfer_id="xfer-2b-retry",
            expected_source_version=src_v,
            expected_target_version=tgt_v,
        )
        self.assertTrue(retried.ok, retried.error)
        logs = self.read_logs()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["transfer_id"], "xfer-2b-retry")

        # 2. Idempotent append ignores duplicate transfer_id.
        append_transfer_audit_log(self.status_file, logs[0])
        self.assertEqual(len(self.read_logs()), 1)

        # 3. Double-fault recovery sidecar flushes committed transfer exactly once and removes sidecar.
        self.log_file.unlink()
        write_pending_transfer_audit_sidecar(self.status_file, logs[0])
        sidecar = self.root / PENDING_AUDIT_SIDECAR_NAME
        self.assertTrue(sidecar.exists())
        flushed = reconcile_pending_transfer_audits(self.status_file, self.read_board())
        self.assertEqual(flushed, 1)
        self.assertFalse(sidecar.exists())
        self.assertEqual(len(self.read_logs()), 1)

    def test_finding7_assign_and_reopen_guards_preserve_single_writer_and_history(self) -> None:
        # 1. A has a running lease; neither non-Supervisor nor Supervisor may clear/shrink A via assign.
        self.write_runtime_state({"workers": {"w-run": {"task_id": "UX5-ATTRIBUTION", "status": "running"}}})
        before_bytes = self.status_file.read_bytes()

        for actor in ("Claude2", "Supervisor"):
            for bad_scopes in ([], None, ATTRIBUTION_OWN_SCOPES):
                with self.subTest(actor=actor, bad_scopes=bad_scopes):
                    res = run_task_board_command(
                        self.config,
                        "assign",
                        ["UX5-ATTRIBUTION", "Claude2", "Claude"],
                        environ={
                            "AI_NAME": actor,
                            "TASK_METADATA_JSON": json.dumps({"write_scopes": bad_scopes}),
                        },
                    )
                    self.assertFalse(res.ok)
                    self.assert_board_unchanged(before_bytes)

        # 2. Neither non-Supervisor nor Supervisor may reset write_scope_version or write_scope_transfer_history.
        self.write_runtime_state({"workers": {}})
        for actor in ("Claude2", "Supervisor"):
            for tamper in ({"write_scope_version": 0}, {"write_scope_transfer_history": []}):
                with self.subTest(actor=actor, tamper=tamper):
                    res = run_task_board_command(
                        self.config,
                        "assign",
                        ["UX5-ATTRIBUTION", "Claude2", "Claude"],
                        environ={
                            "AI_NAME": actor,
                            "TASK_METADATA_JSON": json.dumps(tamper),
                        },
                    )
                    self.assertFalse(res.ok)
                    self.assertIn("system-managed", res.error)
                    self.assert_board_unchanged(before_bytes)

        # 3. Done third card holding D cannot be formally reopened by its reviewer after D transfers to B.
        board = self.read_board()
        board["tasks"].append(
            {
                "id": "UX5-DONE",
                "title": "Done card",
                "phase": "UX v5",
                "owner": "Codex2",
                "reviewer": "Codex",
                "status": "done",
                "depends_on": [],
                "artifacts": list(COMMISSIONS_SCOPES),
                "acceptance": ["Done"],
                "write_scopes": list(COMMISSIONS_SCOPES),
                "last_update": "2026-12-27T01:00:00Z",
                "candidate_lifecycle_version": 1,
                "task_class": "implementation",
                "mutates_canonical": True,
            }
        )
        self.write_board(board)
        self.assertTrue(self.transfer(transfer_id="xfer-f7-1").ok)

        reopen_conflict = run_task_board_command(
            self.config,
            "reopen",
            ["UX5-DONE", "Need rework"],
            environ={"AI_NAME": "Codex"},
        )
        self.assertFalse(reopen_conflict.ok)
        self.assertIn("UX5-BONUS", reopen_conflict.error)
        self.assertEqual(self.read_task("UX5-DONE")["status"], "done")

        # 4. Legitimate assign and reopen on non-conflicting tasks remain allowed.
        assign_ok = run_task_board_command(
            self.config,
            "assign",
            ["UX5-NEW", "Codex2", "Codex", "Independent task"],
            environ={
                "AI_NAME": "Claude2",
                "TASK_METADATA_JSON": json.dumps({"write_scopes": ["apps/api/src/modules/audit/"]}),
            },
        )
        self.assertTrue(assign_ok.ok, assign_ok.error)
        note_assign_ok = run_task_board_command(
            self.config,
            "assign",
            ["UX5-NEW", "Codex2", "Codex", "Updated title"],
            environ={
                "AI_NAME": "Codex2",
                "TASK_METADATA_JSON": json.dumps({"evidence_refs": ["evidence/ok.md"]}),
            },
        )
        self.assertTrue(note_assign_ok.ok, note_assign_ok.error)
        board2 = self.read_board()
        next(t for t in board2["tasks"] if t["id"] == "UX5-NEW")["status"] = "done"
        self.write_board(board2)
        reopen_ok = run_task_board_command(
            self.config,
            "reopen",
            ["UX5-NEW", "Legitimate rework"],
            environ={"AI_NAME": "Codex"},
        )
        self.assertTrue(reopen_ok.ok, reopen_ok.error)

    def test_post_transfer_formal_dispatch_and_cli_entry(self) -> None:
        # Execute via direct ai_status.py CLI (same canonical transaction).
        src_v, tgt_v = self.versions()
        payload = {
            "scopes": COMMISSIONS_SCOPES,
            "expected_source_version": src_v,
            "expected_target_version": tgt_v,
            "transfer_id": "xfer-cli-dispatch",
        }
        proc = subprocess.run(
            [
                sys.executable,
                str(AI_STATUS_SCRIPT),
                TRANSFER_WRITE_SCOPE_COMMAND,
                "UX5-ATTRIBUTION",
                "UX5-BONUS",
                "Transfer for formal dispatch verification",
            ],
            env={
                **os.environ,
                "AI_STATUS_ROOT": str(self.root),
                "ORCH_STATUS_ROOT": str(self.root),
                "ORCH_STATE_FILE": str(self.state_file),
                "ORCH_APPROVAL_QUEUE_FILE": str(self.approval_file),
                "ORCH_EVENT_QUEUE_FILE": str(self.event_queue_file),
                "AI_NAME": "Supervisor",
                TRANSFER_PAYLOAD_ENV: json.dumps(payload),
            },
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

        # Dispatch both tasks via formal supervisor_runtime.dispatch_ready_tasks.
        board = self.read_board()
        board["tasks"][1]["owner"] = "Codex2"
        board["tasks"][1]["reviewer"] = "Codex"
        self.write_board(board)

        sys.path.insert(0, str(TOOL_ROOT / "bin"))
        import cloud_relay_tool  # noqa: E402

        rt_state = {"workers": {}, "queue": {"events": {}}}
        with (
            mock.patch.object(
                runtime,
                "ensure_execution_workspace",
                return_value=(self.root, "dev", "dev", "existing_worktree"),
            ),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.return_value = DeliveryResult(
                True, "codex", "claude2", "claude2", True, False, run_id="run-1"
            )
            runtime.dispatch_ready_tasks(self.config, rt_state, {"providers": {}})

        events = runtime.load_event_queue(self.config)
        by_task = {evt["task_id"]: evt["metadata"]["task"]["write_scopes"] for evt in events}
        self.assertIn("UX5-ATTRIBUTION", by_task)
        self.assertIn("UX5-BONUS", by_task)

        commissions_file = "apps/api/src/modules/commissions/payout.py"
        crm_file = "apps/api/src/modules/crm/service.py"
        self.assertTrue(any(cloud_relay_tool.in_scope(commissions_file, s) for s in by_task["UX5-BONUS"]))
        self.assertFalse(any(cloud_relay_tool.in_scope(commissions_file, s) for s in by_task["UX5-ATTRIBUTION"]))
        self.assertTrue(any(cloud_relay_tool.in_scope(crm_file, s) for s in by_task["UX5-ATTRIBUTION"]))

    def test_finding1_same_second_transfer_invalidates_dispatch_signature_and_stale_queue(self) -> None:
        dir_scope = "apps/api/src/modules/commissions/"
        board = self.read_board()
        board["tasks"][1]["owner"] = "Codex2"
        board["tasks"][1]["reviewer"] = "Codex"
        self.write_board(board)

        src_before = self.read_task("UX5-ATTRIBUTION")
        fixed_ts = src_before["last_update"]
        old_event = runtime.build_dispatch_event(
            src_before,
            "Claude2",
            "owned_ready_dispatch",
            {t["id"]: t for t in self.read_board()["tasks"]},
        )
        self.assertEqual(old_event["task"]["write_scopes"], src_before["write_scopes"])
        self.assertIsNone(old_event["task"].get("write_scope_version"))
        old_sig = runtime.ready_dispatch_signature(
            src_before,
            "owned_ready_dispatch",
            {t["id"]: t for t in self.read_board()["tasks"]},
        )

        # Transfer in the exact same second as A.last_update.
        with mock.patch.object(write_scope_transfer, "_iso_now", return_value=fixed_ts):
            xfer = self.transfer(transfer_id="xfer-f1-same-second")
        self.assertTrue(xfer.ok, xfer.error)

        after_tasks = {t["id"]: t for t in self.read_board()["tasks"]}
        src_after = after_tasks["UX5-ATTRIBUTION"]
        self.assertEqual(src_after["last_update"], fixed_ts)
        self.assertEqual(src_after["write_scope_version"], 1)
        new_sig = runtime.ready_dispatch_signature(src_after, "owned_ready_dispatch", after_tasks)
        self.assertNotEqual(new_sig, old_sig)

        stale_event_record = {
            "event_id": "evt-stale-a",
            "created_at": fixed_ts,
            "event_key": old_event["key"],
            "task_id": "UX5-ATTRIBUTION",
            "target_agent": "claude2",
            "target_display_name": "Claude2",
            "provider": "claude",
            "reason": "owned_ready_dispatch",
            "message": "Stale wake-up for UX5-ATTRIBUTION",
            "metadata": {"task": old_event["task"], "mode": "execution"},
        }
        self.assertIsNotNone(runtime.stale_dispatch_skip_message(self.config, stale_event_record, after_tasks))

        # Process the queued stale event: must skip without invoking adapter.deliver.
        self.event_queue_file.write_text(json.dumps(stale_event_record) + "\n", encoding="utf-8")
        rt_state: dict = {"workers": {}, "queue": {"events": {}}}
        delivered: list[tuple[str | None, list[str]]] = []

        def fake_deliver(request):
            task_meta = (request.metadata or {}).get("task") or {}
            delivered.append((request.task_id, list(task_meta.get("write_scopes") or [])))
            return DeliveryResult(
                True, "codex", request.agent_id, request.agent_id, True, False, run_id=f"run-{len(delivered)}"
            )

        with (
            mock.patch.object(
                runtime,
                "ensure_execution_workspace",
                return_value=(self.root, "dev", "dev", "existing_worktree"),
            ),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.side_effect = fake_deliver
            runtime.process_queue(self.config, rt_state, {"providers": {}})
            self.assertEqual(delivered, [])
            self.assertEqual(rt_state["queue"]["events"]["evt-stale-a"]["status"], "completed")
            self.assertEqual(rt_state["queue"]["events"]["evt-stale-a"]["skip_reason"], "stale_dispatch_event")

            # Next tick dispatches B with D and A without D — never two writers.
            runtime.dispatch_ready_tasks(self.config, rt_state, {"providers": {}})
            runtime.process_queue(self.config, rt_state, {"providers": {}})

        holders = [tid for tid, scopes in delivered if any(scopes_overlap(dir_scope, s) for s in scopes)]
        self.assertEqual(holders, ["UX5-BONUS"])
        attr_scopes = next(scopes for tid, scopes in delivered if tid == "UX5-ATTRIBUTION")
        self.assertEqual(attr_scopes, ATTRIBUTION_OWN_SCOPES)

    def test_finding1_pre_enqueue_transfer_aborts_stale_enqueue_in_dispatch_ready_tasks(self) -> None:
        dir_scope = "apps/api/src/modules/commissions/"
        board = self.read_board()
        board["tasks"][1]["owner"] = "Codex2"
        board["tasks"][1]["reviewer"] = "Codex"
        self.write_board(board)
        fixed_ts = self.read_task("UX5-ATTRIBUTION")["last_update"]

        orig_build = runtime.build_dispatch_event
        calls_for_a = 0

        def build_and_race(task, target_agent, reason, task_map):
            nonlocal calls_for_a
            event = orig_build(task, target_agent, reason, task_map)
            if task.get("id") == "UX5-ATTRIBUTION":
                calls_for_a += 1
                if calls_for_a == 2:
                    with mock.patch.object(write_scope_transfer, "_iso_now", return_value=fixed_ts):
                        xfer = self.transfer(transfer_id="xfer-f1-pre-enqueue")
                    self.assertTrue(xfer.ok, xfer.error)
            return event

        rt_state: dict = {"workers": {}, "queue": {"events": {}}}
        delivered: list[tuple[str | None, list[str]]] = []

        def fake_deliver(request):
            task_meta = (request.metadata or {}).get("task") or {}
            delivered.append((request.task_id, list(task_meta.get("write_scopes") or [])))
            return DeliveryResult(
                True, "codex", request.agent_id, request.agent_id, True, False, run_id=f"run-{len(delivered)}"
            )

        with (
            mock.patch.object(runtime, "build_dispatch_event", side_effect=build_and_race),
            mock.patch.object(
                runtime,
                "ensure_execution_workspace",
                return_value=(self.root, "dev", "dev", "existing_worktree"),
            ),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.side_effect = fake_deliver
            runtime.dispatch_ready_tasks(self.config, rt_state, {"providers": {}})
            runtime.process_queue(self.config, rt_state, {"providers": {}})

        self.assertGreaterEqual(calls_for_a, 2)
        queued_a = [e for e in runtime.load_event_queue(self.config) if e.get("task_id") == "UX5-ATTRIBUTION"]
        self.assertEqual(queued_a, [])
        # Both A's and B's pre-transfer snapshots are stale after the atomic transfer,
        # so tick 1 must not deliver either stale snapshot.
        holders = [tid for tid, scopes in delivered if any(scopes_overlap(dir_scope, s) for s in scopes)]
        self.assertEqual(holders, [])

        # Next tick reads the fresh board and dispatches B with D and A with only its remaining scopes.
        with (
            mock.patch.object(
                runtime,
                "ensure_execution_workspace",
                return_value=(self.root, "dev", "dev", "existing_worktree"),
            ),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.side_effect = fake_deliver
            runtime.dispatch_ready_tasks(self.config, rt_state, {"providers": {}})
            runtime.process_queue(self.config, rt_state, {"providers": {}})

        holders_after = [tid for tid, scopes in delivered if any(scopes_overlap(dir_scope, s) for s in scopes)]
        self.assertEqual(holders_after, ["UX5-BONUS"])
        attr_delivered = [scopes for tid, scopes in delivered if tid == "UX5-ATTRIBUTION"]
        self.assertEqual(attr_delivered, [ATTRIBUTION_OWN_SCOPES])

    def test_finding1_post_workspace_drift_and_retry_settlement(self) -> None:
        dir_scope = "apps/api/src/modules/commissions/"
        board = self.read_board()
        board["tasks"][1]["owner"] = "Codex2"
        board["tasks"][1]["reviewer"] = "Codex"
        self.write_board(board)

        # Sub-case A: write_scopes drift during ensure_execution_workspace refuses delivery & fails queue event.
        rt_state: dict = {"workers": {}, "queue": {"events": {}}}
        with mock.patch.object(
            runtime,
            "ensure_execution_workspace",
            return_value=(self.root, "dev", "dev", "existing_worktree"),
        ):
            self.assertTrue(runtime.dispatch_ready_tasks(self.config, rt_state, {"providers": {}}))
        events_by_task = {e["task_id"]: e for e in runtime.load_event_queue(self.config)}
        evt_a_id = events_by_task["UX5-ATTRIBUTION"]["event_id"]

        def workspace_with_drift(_cfg, req, _routing):
            if req.task_id == "UX5-ATTRIBUTION":
                cur_board = self.read_board()
                for t in cur_board["tasks"]:
                    if t["id"] == "UX5-ATTRIBUTION":
                        t["write_scopes"] = list(ATTRIBUTION_OWN_SCOPES)
                        t["write_scope_version"] = 1
                    elif t["id"] == "UX5-BONUS":
                        t["write_scopes"] = list(BONUS_OWN_SCOPES + COMMISSIONS_SCOPES)
                        t["write_scope_version"] = 1
                self.write_board(cur_board)
            return (self.root, "dev", "dev", "existing_worktree")

        delivered: list[tuple[str | None, list[str]]] = []

        def fake_deliver(request):
            task_meta = (request.metadata or {}).get("task") or {}
            delivered.append((request.task_id, list(task_meta.get("write_scopes") or [])))
            return DeliveryResult(
                True, "codex", request.agent_id, request.agent_id, True, False, run_id=f"run-{len(delivered)}"
            )

        with (
            mock.patch.object(runtime, "ensure_execution_workspace", side_effect=workspace_with_drift),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.side_effect = fake_deliver
            runtime.process_queue(self.config, rt_state, {"providers": {}})

        self.assertEqual(rt_state["queue"]["events"][evt_a_id]["status"], "failed")
        self.assertEqual(rt_state["queue"]["events"][evt_a_id]["error"], "dispatch_write_scope_changed")
        self.assertFalse(any(tid == "UX5-ATTRIBUTION" for tid, _ in delivered))
        self.assertFalse(
            any(w.get("task_id") == "UX5-ATTRIBUTION" and w.get("status") == "running" for w in rt_state["workers"].values())
        )

        # Sub-case B: retry_due_workers settles stale retry_backoff attempt and queue record.
        self.write_board(board)
        self.event_queue_file.write_text("", encoding="utf-8")
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        old_task = self.read_task("UX5-ATTRIBUTION")
        old_req = runtime.DeliveryRequest(
            agent_id="claude2",
            provider="claude",
            delivery_mode="codex",
            message="Retry stale UX5-ATTRIBUTION",
            task_id="UX5-ATTRIBUTION",
            reason="owned_ready_dispatch",
            metadata={"mode": "execution", "task": old_task, "dispatch_role": "owner", "dispatch_agent": "Claude2"},
        )
        due_time = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)
        retry_state: dict = {
            "workers": {
                "w-retry-a": {
                    "run_id": "w-retry-a",
                    "task_id": "UX5-ATTRIBUTION",
                    "agent_id": "claude2",
                    "provider": "claude",
                    "status": "retry_backoff",
                    "queue_event_id": "evt-retry-a",
                    "attempt_count": 1,
                    "retry_count": 1,
                    "next_retry_at": "2026-12-28T11:59:00Z",
                    "request_snapshot": runtime.request_snapshot(old_req),
                }
            },
            "queue": {"events": {"evt-retry-a": {"status": "started", "attempt_count": 1, "run_id": "w-retry-a"}}},
        }
        xfer_retry = self.transfer(transfer_id="xfer-f1-retry")
        self.assertTrue(xfer_retry.ok, xfer_retry.error)

        retry_delivered: list[tuple[str | None, list[str]]] = []

        def fake_retry_deliver(request):
            task_meta = (request.metadata or {}).get("task") or {}
            retry_delivered.append((request.task_id, list(task_meta.get("write_scopes") or [])))
            return DeliveryResult(
                True, "codex", request.agent_id, request.agent_id, True, False, run_id=f"run-r-{len(retry_delivered)}"
            )

        with (
            mock.patch.object(
                runtime,
                "ensure_execution_workspace",
                return_value=(self.root, "dev", "dev", "existing_worktree"),
            ),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.side_effect = fake_retry_deliver
            self.assertTrue(runtime.retry_due_workers(self.config, retry_state, {"providers": {}}, due_time))
            self.assertEqual(retry_delivered, [])
            self.assertEqual(retry_state["workers"]["w-retry-a"]["status"], "failed")
            self.assertEqual(retry_state["workers"]["w-retry-a"]["last_error"], "dispatch_write_scope_changed")
            self.assertEqual(retry_state["queue"]["events"]["evt-retry-a"]["status"], "failed")
            self.assertEqual(retry_state["queue"]["events"]["evt-retry-a"]["error"], "dispatch_write_scope_changed")

            # Now B receives D cleanly and A receives only remaining scopes.
            runtime.dispatch_ready_tasks(self.config, retry_state, {"providers": {}})
            runtime.process_queue(self.config, retry_state, {"providers": {}})

        holders = [tid for tid, scopes in retry_delivered if any(scopes_overlap(dir_scope, s) for s in scopes)]
        self.assertEqual(holders, ["UX5-BONUS"])

    def test_task_board_transaction_same_thread_reentrancy_and_cross_process_race(self) -> None:
        lock_file = task_board_lock_path(self.status_file.resolve())
        probe_script = (
            "import fcntl, os, sys\n"
            "fd = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR, 0o600)\n"
            "try:\n"
            "    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
            "except BlockingIOError:\n"
            "    sys.exit(42)\n"
            "else:\n"
            "    fcntl.flock(fd, fcntl.LOCK_UN)\n"
            "    sys.exit(0)\n"
            "finally:\n"
            "    os.close(fd)\n"
        )

        # Sub-case A: nested same-thread entry does not deadlock and keeps flock held until outermost exits.
        with task_board_transaction(self.status_file):
            with task_board_transaction(self.status_file):
                inner_probe = subprocess.run([sys.executable, "-c", probe_script, str(lock_file)], check=False)
                self.assertEqual(inner_probe.returncode, 42)
            outer_probe = subprocess.run([sys.executable, "-c", probe_script, str(lock_file)], check=False)
            self.assertEqual(outer_probe.returncode, 42)
        released_probe = subprocess.run([sys.executable, "-c", probe_script, str(lock_file)], check=False)
        self.assertEqual(released_probe.returncode, 0)

        # Sub-case B1: real ai_status.py transfer subprocess racing with start_worker_for_request delivery.
        board = self.read_board()
        board["tasks"][1]["owner"] = "Codex2"
        board["tasks"][1]["reviewer"] = "Codex"
        self.write_board(board)
        src_v, tgt_v = self.versions()
        race_payload = {
            "scopes": COMMISSIONS_SCOPES,
            "expected_source_version": src_v,
            "expected_target_version": tgt_v,
            "transfer_id": "xfer-cross-proc-race-1",
        }
        race_env = {
            **os.environ,
            "AI_STATUS_ROOT": str(self.root),
            "ORCH_STATUS_ROOT": str(self.root),
            "ORCH_STATE_FILE": str(self.state_file),
            "ORCH_APPROVAL_QUEUE_FILE": str(self.approval_file),
            "ORCH_EVENT_QUEUE_FILE": str(self.event_queue_file),
            "AI_NAME": "Supervisor",
            TRANSFER_PAYLOAD_ENV: json.dumps(race_payload),
        }
        racing_proc: list[subprocess.Popen[str]] = []

        def deliver_and_spawn_transfer(request):
            proc = subprocess.Popen(
                [
                    sys.executable,
                    str(AI_STATUS_SCRIPT),
                    TRANSFER_WRITE_SCOPE_COMMAND,
                    "UX5-ATTRIBUTION",
                    "UX5-BONUS",
                    "Race against active delivery",
                ],
                env=race_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            racing_proc.append(proc)
            time.sleep(0.15)
            # Must still be blocked on task_board_transaction flock while delivery is in flight.
            self.assertIsNone(proc.poll(), "transfer subprocess bypassed task_board_transaction lock")
            return DeliveryResult(True, "codex", request.agent_id, request.agent_id, True, False, run_id="run-race-1")

        req_a = runtime.DeliveryRequest(
            agent_id="claude2",
            provider="claude",
            delivery_mode="codex",
            message="Start UX5-ATTRIBUTION",
            task_id="UX5-ATTRIBUTION",
            reason="owned_ready_dispatch",
            metadata={"mode": "execution", "task": self.read_task("UX5-ATTRIBUTION")},
        )
        rt_state_1: dict = {"workers": {}, "queue": {"events": {}}}
        with (
            mock.patch.object(
                runtime,
                "ensure_execution_workspace",
                return_value=(self.root, "dev", "dev", "existing_worktree"),
            ),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.side_effect = deliver_and_spawn_transfer
            ok, outcome, _ = runtime.start_worker_for_request(
                self.config,
                rt_state_1,
                {"providers": {}},
                req_a,
                queue_event_id=None,
                attempt_count=1,
                event_id_for_log=None,
            )
        self.assertTrue(ok, outcome)
        self.assertEqual(len(racing_proc), 1)
        _out, err = racing_proc[0].communicate(timeout=30)
        self.assertNotEqual(racing_proc[0].returncode, 0, "transfer must reject after lease persisted")
        self.assertIn("active or unknown worker lease", err)
        self.assertIn("apps/api/src/modules/commissions/", self.read_task("UX5-ATTRIBUTION")["write_scopes"])
        self.assertNotIn("apps/api/src/modules/commissions/", self.read_task("UX5-BONUS")["write_scopes"])

        # Sub-case B2: real ai_status.py transfer commits during ensure_execution_workspace;
        # start_worker_for_request refuses stale delivery and B becomes the sole writer.
        self.write_board(board)
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        src_v2, tgt_v2 = self.versions()
        race_env_2 = {
            **race_env,
            TRANSFER_PAYLOAD_ENV: json.dumps(
                {
                    "scopes": COMMISSIONS_SCOPES,
                    "expected_source_version": src_v2,
                    "expected_target_version": tgt_v2,
                    "transfer_id": "xfer-cross-proc-race-2",
                }
            ),
        }

        def workspace_runs_transfer(_cfg, req, _routing):
            if req.task_id == "UX5-ATTRIBUTION":
                proc = subprocess.run(
                    [
                        sys.executable,
                        str(AI_STATUS_SCRIPT),
                        TRANSFER_WRITE_SCOPE_COMMAND,
                        "UX5-ATTRIBUTION",
                        "UX5-BONUS",
                        "Commit transfer during workspace creation",
                    ],
                    env=race_env_2,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
            return (self.root, "dev", "dev", "existing_worktree")

        req_a2 = runtime.DeliveryRequest(
            agent_id="claude2",
            provider="claude",
            delivery_mode="codex",
            message="Start stale UX5-ATTRIBUTION",
            task_id="UX5-ATTRIBUTION",
            reason="owned_ready_dispatch",
            metadata={"mode": "execution", "task": self.read_task("UX5-ATTRIBUTION")},
        )
        rt_state_2: dict = {"workers": {}, "queue": {"events": {}}}
        with (
            mock.patch.object(runtime, "ensure_execution_workspace", side_effect=workspace_runs_transfer),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            ok2, outcome2, _ = runtime.start_worker_for_request(
                self.config,
                rt_state_2,
                {"providers": {}},
                req_a2,
                queue_event_id=None,
                attempt_count=1,
                event_id_for_log=None,
            )
            self.assertFalse(ok2)
            self.assertEqual(outcome2, "dispatch_write_scope_changed")
            adapter.return_value.deliver.assert_not_called()

    def test_legal_dispatch_positive_paths_before_and_after_transfer(self) -> None:
        dir_scope = "apps/api/src/modules/commissions/"
        board = self.read_board()
        board["tasks"][1]["owner"] = "Codex2"
        board["tasks"][1]["reviewer"] = "Codex"
        self.write_board(board)

        def collect_dispatch() -> dict[str, list[str]]:
            rt_state: dict = {"workers": {}, "queue": {"events": {}}}
            delivered: dict[str, list[str]] = {}

            def fake_deliver(request):
                task_meta = (request.metadata or {}).get("task") or {}
                delivered[str(request.task_id)] = list(task_meta.get("write_scopes") or [])
                return DeliveryResult(
                    True, "codex", request.agent_id, request.agent_id, True, False, run_id=f"run-{request.task_id}"
                )

            with (
                mock.patch.object(
                    runtime,
                    "ensure_execution_workspace",
                    return_value=(self.root, "dev", "dev", "existing_worktree"),
                ),
                mock.patch.object(runtime, "build_adapter") as adapter,
            ):
                adapter.return_value.deliver.side_effect = fake_deliver
                runtime.dispatch_ready_tasks(self.config, rt_state, {"providers": {}})
                runtime.process_queue(self.config, rt_state, {"providers": {}})
            return delivered

        # Before transfer: both tasks dispatch cleanly; only A holds commissions/.
        before = collect_dispatch()
        self.assertEqual(set(before), {"UX5-ATTRIBUTION", "UX5-BONUS"})
        self.assertTrue(any(scopes_overlap(dir_scope, s) for s in before["UX5-ATTRIBUTION"]))
        self.assertFalse(any(scopes_overlap(dir_scope, s) for s in before["UX5-BONUS"]))

        # Reset runtime state (as if prior runs exited cleanly), transfer, and verify both still dispatch.
        self.event_queue_file.write_text("", encoding="utf-8")
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        res = self.transfer(transfer_id="xfer-legal-positive")
        self.assertTrue(res.ok, res.error)

        after = collect_dispatch()
        self.assertEqual(set(after), {"UX5-ATTRIBUTION", "UX5-BONUS"})
        self.assertEqual(after["UX5-ATTRIBUTION"], ATTRIBUTION_OWN_SCOPES)
        self.assertEqual(after["UX5-BONUS"], BONUS_OWN_SCOPES + COMMISSIONS_SCOPES)
        for s_scope in after["UX5-ATTRIBUTION"]:
            for t_scope in after["UX5-BONUS"]:
                self.assertFalse(scopes_overlap(s_scope, t_scope))

    def test_f4_f5_edge_case_hardening(self) -> None:
        # F4: assign changing mutates_canonical=False or task_class=report on a task with write_scopes is rejected.
        before_bytes = self.status_file.read_bytes()
        for env_patch in (
            {"TASK_METADATA_JSON": json.dumps({"mutates_canonical": False})},
            {"TASK_METADATA_JSON": json.dumps({"task_class": "report"})},
            {"TASK_MUTATES_CANONICAL": "false"},
            {"TASK_CLASS": "report"},
        ):
            with self.subTest(env_patch=env_patch):
                res = run_task_board_command(
                    self.config,
                    "assign",
                    ["UX5-ATTRIBUTION", "Claude2", "Claude"],
                    environ={"AI_NAME": "Supervisor", **env_patch},
                )
                self.assertFalse(res.ok)
                self.assertIn("non-writable task", res.error)
                self.assert_board_unchanged(before_bytes)

        # F5: Antigravity worker with nonexistent result_path AND unconsumed log_path is rejected.
        valid_outcome = {
            "outcome": "progress",
            "summary": "Saved work",
            "task_status_written": "progress",
            "blocker": None,
            "verification": ["ok"],
        }
        agy_log = self.root / "agy-missing-result.jsonl"
        agy_log.write_text(
            json.dumps({"event": "result", "result": {"status": "SUCCESS", "structured_output": valid_outcome}}) + "\n",
            encoding="utf-8",
        )
        self.write_runtime_state(
            {
                "workers": {
                    "agy-miss": {
                        "run_id": "agy-miss",
                        "task_id": "UX5-ATTRIBUTION",
                        "mode": "antigravity",
                        "status": "completed",
                        "result_path": str(self.root / "does-not-exist.json"),
                        "log_path": str(agy_log),
                    }
                }
            }
        )
        res_agy = self.transfer()
        self.assertFalse(res_agy.ok)
        self.assertIn("unconsumed or mismatched worker deliverable", res_agy.error)

    def test_r2_finding1_assign_metadata_id_rename_same_scope_writability_and_reopen_no_false_audit(self) -> None:
        # 1A: A dispatched with active lease; assign A with TASK_METADATA_JSON={"id": "UX5-ATTRIBUTION-NEW"} must fail.
        cfg = deepcopy(self.config)
        cfg["ready_dispatcher"] = {"max_dispatches_per_tick": 1}
        board = self.read_board()
        board["tasks"][1]["owner"] = "Codex2"
        board["tasks"][1]["reviewer"] = "Codex"
        self.write_board(board)
        rt_state: dict = {"workers": {}, "queue": {"events": {}}}
        with (
            mock.patch.object(
                runtime,
                "ensure_execution_workspace",
                return_value=(self.root, "dev", "dev", "existing_worktree"),
            ),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.side_effect = lambda req: DeliveryResult(
                True, "codex", req.agent_id, req.agent_id, True, False, run_id=f"run-{req.task_id}"
            )
            runtime.dispatch_ready_tasks(cfg, rt_state, {"providers": {}})
            runtime.process_queue(cfg, rt_state, {"providers": {}})
        self.assertFalse(self.transfer().ok)

        before_bytes = self.status_file.read_bytes()
        before_log_count = len(self.read_logs())
        rename_res = run_task_board_command(
            cfg,
            "assign",
            ["UX5-ATTRIBUTION", "Claude2", "Claude"],
            environ={
                "AI_NAME": "Claude2",
                "TASK_METADATA_JSON": json.dumps({"id": "UX5-ATTRIBUTION-NEW"}),
            },
        )
        self.assertFalse(rename_res.ok, f"metadata id rename should be refused: {rename_res}")
        self.assert_board_unchanged(before_bytes, log_count=before_log_count)
        self.assertEqual(self.read_task("UX5-ATTRIBUTION")["id"], "UX5-ATTRIBUTION")

        # Reset runtime state and perform clean transfer for 1B.
        self.event_queue_file.write_text("", encoding="utf-8")
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        self.assertTrue(self.transfer(transfer_id="xfer-r2-f1").ok)

        # 1B: assign B passing identical write_scopes + mutates_canonical=false / task_class=report must fail.
        b_scopes = list(self.read_task("UX5-BONUS")["write_scopes"])
        before_b_bytes = self.status_file.read_bytes()
        for bad_meta in (
            {"write_scopes": b_scopes, "mutates_canonical": False, "task_class": "report"},
            {"write_scopes": b_scopes, "mutates_canonical": False},
            {"write_scopes": b_scopes, "task_class": "report"},
        ):
            with self.subTest(bad_meta=bad_meta):
                res_bad = run_task_board_command(
                    self.config,
                    "assign",
                    ["UX5-BONUS", "Codex2", "Codex"],
                    environ={"AI_NAME": "Supervisor", "TASK_METADATA_JSON": json.dumps(bad_meta)},
                )
                self.assertFalse(res_bad.ok, f"same-scope non-writable assign should fail: {bad_meta}")
                self.assertEqual(self.status_file.read_bytes(), before_b_bytes)

        # 1C: Conflicting reopen of done third card must fail WITHOUT writing a false reopen audit entry.
        board2 = self.read_board()
        board2["tasks"].append(
            {
                "id": "UX5-DONE-R2",
                "title": "Done card",
                "phase": "UX v5",
                "owner": "Codex2",
                "reviewer": "Codex",
                "status": "done",
                "depends_on": [],
                "artifacts": list(COMMISSIONS_SCOPES),
                "acceptance": ["Done"],
                "write_scopes": list(COMMISSIONS_SCOPES),
                "last_update": "2026-12-27T01:00:00Z",
                "candidate_lifecycle_version": 1,
                "task_class": "implementation",
                "mutates_canonical": True,
            }
        )
        self.write_board(board2)
        reopen_logs_before = [e for e in self.read_logs() if e.get("type") == "reopen"]
        reopen_fail = run_task_board_command(
            self.config,
            "reopen",
            ["UX5-DONE-R2", "Conflict rework"],
            environ={"AI_NAME": "Codex"},
        )
        self.assertFalse(reopen_fail.ok)
        self.assertEqual(self.read_task("UX5-DONE-R2")["status"], "done")
        reopen_logs_after = [e for e in self.read_logs() if e.get("type") == "reopen"]
        self.assertEqual(len(reopen_logs_after), len(reopen_logs_before))

        # Legitimate non-conflicting assign and reopen still succeed and emit audit logs.
        ok_assign = run_task_board_command(
            self.config,
            "assign",
            ["UX5-LEGIT-R2", "Codex2", "Codex", "Legit task"],
            environ={"AI_NAME": "Supervisor", "TASK_METADATA_JSON": json.dumps({"write_scopes": ["apps/api/src/modules/audit/"]})},
        )
        self.assertTrue(ok_assign.ok, ok_assign.error)
        board3 = self.read_board()
        next(t for t in board3["tasks"] if t["id"] == "UX5-LEGIT-R2")["status"] = "done"
        self.write_board(board3)
        ok_reopen = run_task_board_command(
            self.config,
            "reopen",
            ["UX5-LEGIT-R2", "Legitimate rework"],
            environ={"AI_NAME": "Codex"},
        )
        self.assertTrue(ok_reopen.ok, ok_reopen.error)
        self.assertEqual(
            len([e for e in self.read_logs() if e.get("type") == "reopen" and e.get("task_id") == "UX5-LEGIT-R2"]),
            1,
        )

    def test_r2_finding2_watch_events_legacy_assignee_changed_stale_write_scope_blocked(self) -> None:
        dir_scope = "apps/api/src/modules/commissions/"
        cfg = deepcopy(self.config)
        cfg["schema"] = {
            "tasks_path": "tasks",
            "task_id_field": "id",
            "status_field": "status",
            "assignee_field": "owner",
            "reviewer_field": "reviewer",
            "handoffs_path": "handoffs",
        }
        cfg["events"] = {
            "enqueue_runtime_events": True,
            "watch_assignee_changes": True,
            "review_statuses": ["review"],
            "pending_handoff_statuses": ["pending"],
        }
        cfg["watcher"] = {"max_seen_events": 2000, "replay_on_start": False}
        cfg["agents"]["claude2"]["provider"] = "claude2"
        board = self.read_board()
        board["tasks"][0]["owner"] = "Claude"
        board["tasks"][0]["reviewer"] = "Codex"
        board["tasks"][1]["owner"] = "Codex2"
        board["tasks"][1]["reviewer"] = "Codex"
        self.write_board(board)

        watch_state: dict = {"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}}
        with mock.patch.dict(os.environ, {"ORCH_STATUS_ROOT": str(self.root)}, clear=False):
            watch_events.run_scan(cfg, watch_state, replay=False)
            assign_res = run_task_board_command(
                cfg,
                "assign",
                ["UX5-ATTRIBUTION", "Claude2", "Claude"],
                environ={"AI_NAME": "Supervisor"},
            )
            self.assertTrue(assign_res.ok, assign_res.error)

            real_queue_delivery = watch_events.queue_delivery_event
            captured_stale_event: list[dict] = []

            def transfer_before_enqueue(c, event):
                captured_stale_event.append(deepcopy(event))
                xfer = self.transfer(transfer_id="xfer-r2-f2-watch")
                self.assertTrue(xfer.ok, xfer.error)
                return real_queue_delivery(c, event)

            with mock.patch.object(watch_events, "queue_delivery_event", side_effect=transfer_before_enqueue):
                watch_events.run_scan(cfg, watch_state, replay=False)

        self.assertEqual(len(captured_stale_event), 1)
        self.assertEqual(captured_stale_event[0]["reason"], "assignee_changed")
        queued_lines = [l for l in self.event_queue_file.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(queued_lines, [], "stale legacy assignee_changed event must not be enqueued after transfer")

        # Also test an already-queued legacy assignee_changed event that predates the transfer.
        stale_ev = {
            "event_id": "evt-legacy-stale-a",
            "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "event_key": "UX5-ATTRIBUTION:owner:Claude2:backlog",
            "task_id": "UX5-ATTRIBUTION",
            "target_agent": "claude2",
            "target_display_name": "Claude2",
            "provider": "claude2",
            "reason": "assignee_changed",
            "message": "Legacy assignee changed",
            "metadata": {"task": captured_stale_event[0]["task"], "mode": "execution"},
        }
        self.event_queue_file.write_text(json.dumps(stale_ev) + "\n", encoding="utf-8")
        rt_state: dict = {"workers": {}, "queue": {"events": {"evt-legacy-stale-a": {"attempt_count": 0, "status": "queued"}}}}
        delivered: list[tuple[str, list[str]]] = []

        def fake_deliver(req):
            task_meta = (req.metadata or {}).get("task") or {}
            delivered.append((str(req.task_id), list(task_meta.get("write_scopes") or [])))
            return DeliveryResult(True, "codex", req.agent_id, req.agent_id, True, False, run_id=f"run-{req.task_id}")

        with (
            mock.patch.object(runtime, "ensure_execution_workspace", return_value=(self.root, "dev", "dev", "existing_worktree")),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.side_effect = fake_deliver
            runtime.process_queue(cfg, rt_state, {"providers": {}})
            runtime.dispatch_ready_tasks(cfg, rt_state, {"providers": {}})
            runtime.process_queue(cfg, rt_state, {"providers": {}})

        holders = [tid for tid, scopes in delivered if any(scopes_overlap(dir_scope, s) for s in scopes)]
        self.assertEqual(holders, ["UX5-BONUS"])

    def test_r2_finding3_fork_child_rebuilds_board_lock_and_blocks_behind_parent_flock(self) -> None:
        if not hasattr(os, "fork"):
            self.skipTest("fork unavailable on this platform")
        board = self.read_board()
        board["tasks"][1]["owner"] = "Codex2"
        board["tasks"][1]["reviewer"] = "Codex"
        self.write_board(board)
        src_v, tgt_v = self.versions()
        ctx = multiprocessing.get_context("fork")
        result_q = ctx.Queue()

        def child_transfer() -> None:
            res = self.transfer(
                transfer_id="xfer-r2-f3-fork",
                expected_source_version=src_v,
                expected_target_version=tgt_v,
            )
            result_q.put((res.returncode, res.error, time.monotonic()))

        child_holder: list[multiprocessing.process.BaseProcess] = []
        parent_exit_time: list[float] = []

        def deliver_with_fork(req):
            proc = ctx.Process(target=child_transfer)
            proc.start()
            child_holder.append(proc)
            time.sleep(0.2)
            # Parent still holds task_board_transaction lock; fork child must still be blocked.
            self.assertTrue(proc.is_alive(), "fork child bypassed parent task_board_transaction flock")
            return DeliveryResult(True, "codex", req.agent_id, req.agent_id, True, False, run_id="run-fork-a")

        req_a = runtime.DeliveryRequest(
            agent_id="claude2",
            provider="claude",
            delivery_mode="codex",
            message="Start UX5-ATTRIBUTION",
            task_id="UX5-ATTRIBUTION",
            reason="owned_ready_dispatch",
            metadata={"mode": "execution", "task": self.read_task("UX5-ATTRIBUTION")},
        )
        rt_state: dict = {"workers": {}, "queue": {"events": {}}}
        with (
            mock.patch.object(runtime, "ensure_execution_workspace", return_value=(self.root, "dev", "dev", "existing_worktree")),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.side_effect = deliver_with_fork
            ok, run_id, _ = runtime.start_worker_for_request(
                self.config,
                rt_state,
                {"providers": {}},
                req_a,
                queue_event_id=None,
                attempt_count=1,
                event_id_for_log=None,
            )
            parent_exit_time.append(time.monotonic())
        self.assertTrue(ok, run_id)
        self.assertEqual(len(child_holder), 1)
        child_holder[0].join(timeout=10)
        self.assertEqual(child_holder[0].exitcode, 0)
        child_rc, child_err, _child_done = result_q.get(timeout=5)
        self.assertNotEqual(child_rc, 0, f"fork child should have been rejected after seeing A lease: {child_err}")
        self.assertEqual(rt_state["workers"]["run-fork-a"]["status"], "running")

        # Subsequent dispatch of B must NOT grant commissions/.
        delivered_b: list[list[str]] = []
        with (
            mock.patch.object(runtime, "ensure_execution_workspace", return_value=(self.root, "dev", "dev", "existing_worktree")),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.side_effect = lambda req: (
                delivered_b.append(list(((req.metadata or {}).get("task") or {}).get("write_scopes") or []))
                or DeliveryResult(True, "codex", req.agent_id, req.agent_id, True, False, run_id=f"run-{req.task_id}")
            )
            runtime.dispatch_ready_tasks(self.config, rt_state, {"providers": {}})
            runtime.process_queue(self.config, rt_state, {"providers": {}})
        for scopes in delivered_b:
            self.assertFalse(any(scopes_overlap("apps/api/src/modules/commissions/", s) for s in scopes))

    def test_r2_finding4_done_third_card_with_active_lease_blocks_transfer_clean_done_allowed(self) -> None:
        board = self.read_board()
        board["tasks"].append(
            {
                "id": "UX5-DONE-LEASE",
                "title": "Done third card",
                "phase": "UX v5",
                "owner": "Codex",
                "reviewer": "Codex2",
                "status": "done",
                "depends_on": [],
                "artifacts": list(COMMISSIONS_SCOPES),
                "acceptance": ["Done"],
                "write_scopes": list(COMMISSIONS_SCOPES),
                "last_update": "2026-12-27T01:00:00Z",
                "candidate_lifecycle_version": 1,
                "task_class": "implementation",
                "mutates_canonical": True,
            }
        )
        self.write_board(board)
        self.write_runtime_state(
            {
                "workers": {
                    "w-c-running": {
                        "run_id": "w-c-running",
                        "task_id": "UX5-DONE-LEASE",
                        "status": "running",
                        "request_snapshot": {
                            "metadata": {"task": {"id": "UX5-DONE-LEASE", "write_scopes": list(COMMISSIONS_SCOPES)}}
                        },
                    }
                },
                "pending_handoff_keys": [],
                "queue": {"events": {}},
            }
        )
        before_bytes = self.status_file.read_bytes()
        res_blocked = self.transfer(transfer_id="xfer-r2-f4-blocked")
        self.assertFalse(res_blocked.ok, "done third card with active owner lease must block transfer")
        self.assertIn("UX5-DONE-LEASE", res_blocked.error)
        self.assert_board_unchanged(before_bytes)

        # Also reject if C's running lease appears between initial validation and commit.
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        module = _load_task_board_module(self.root, AI_STATUS_SCRIPT)

        def inject_c_lease(_state, _logs):
            self.write_runtime_state(
                {
                    "workers": {
                        "w-c-late": {
                            "run_id": "w-c-late",
                            "task_id": "UX5-DONE-LEASE",
                            "status": "running",
                            "request_snapshot": {
                                "metadata": {"task": {"id": "UX5-DONE-LEASE", "write_scopes": list(COMMISSIONS_SCOPES)}}
                            },
                        }
                    },
                    "pending_handoff_keys": [],
                    "queue": {"events": {}},
                }
            )

        with mock.patch.object(module, "write_current_work", side_effect=inject_c_lease):
            res_late = self.transfer(transfer_id="xfer-r2-f4-late")
        self.assertFalse(res_late.ok, "late active lease on done third card must abort commit")
        self.assertIn("UX5-DONE-LEASE", res_late.error)
        self.assert_board_unchanged(before_bytes)

        # Done third card WITHOUT active lease remains allowed.
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        res_ok = self.transfer(transfer_id="xfer-r2-f4-clean")
        self.assertTrue(res_ok.ok, res_ok.error)

    def test_r2_finding5_full_final_scope_intersection_and_precommit_split_recheck(self) -> None:
        # 5A: B already holds apps/api/src/modules/, full transfer of commissions/ must be rejected.
        board = self.read_board()
        board["tasks"][1]["write_scopes"] = ["apps/api/src/modules/"]
        self.write_board(board)
        before_bytes = self.status_file.read_bytes()
        res_overlap = self.transfer(transfer_id="xfer-r2-f5-parent-overlap")
        self.assertFalse(res_overlap.ok, "full final authorization sets overlap on apps/api/src/modules/crm/service.py")
        self.assert_board_unchanged(before_bytes)

        # 5B: File added inside split directory during write_current_work must abort commit.
        self.write_board(self.initial_board)
        comm_dir = self.create_commissions_files(["calculation.py", "domain.py"])
        before_split_bytes = self.status_file.read_bytes()
        module = _load_task_board_module(self.root, AI_STATUS_SCRIPT)

        def add_file_during_sync(_state, _logs):
            (comm_dir / "service.py").write_text("# newly added\n", encoding="utf-8")

        with mock.patch.object(module, "write_current_work", side_effect=add_file_during_sync):
            res_drift = self.transfer(
                scopes=["apps/api/src/modules/commissions/calculation.py"],
                remaining_scopes={"apps/api/src/modules/commissions/": ["apps/api/src/modules/commissions/domain.py"]},
                transfer_id="xfer-r2-f5-split-drift",
            )
        self.assertFalse(res_drift.ok, "new file added during split must abort transfer")
        self.assert_board_unchanged(before_split_bytes)

        # Enumeration failure must also reject.
        with mock.patch.object(os, "walk", side_effect=OSError("walk permission denied")):
            res_walk_err = self.transfer(
                scopes=["apps/api/src/modules/commissions/calculation.py"],
                remaining_scopes={"apps/api/src/modules/commissions/": ["apps/api/src/modules/commissions/domain.py"]},
                transfer_id="xfer-r2-f5-walk-err",
            )
        self.assertFalse(res_walk_err.ok)
        self.assert_board_unchanged(before_split_bytes)

        # Clean split covering all files succeeds.
        (comm_dir / "service.py").unlink()
        res_split_ok = self.transfer(
            scopes=["apps/api/src/modules/commissions/calculation.py"],
            remaining_scopes={"apps/api/src/modules/commissions/": ["apps/api/src/modules/commissions/domain.py"]},
            transfer_id="xfer-r2-f5-split-ok",
        )
        self.assertTrue(res_split_ok.ok, res_split_ok.error)

    def test_r2_finding6_pruned_terminal_worktree_missing_result_and_forged_acceptance_merge(self) -> None:
        # 6A: Real git root; ensure_execution_workspace creates claude2/ux5-attribution with dirty file;
        # pruning terminal worker via load_runtime_state -> save_runtime_state MUST NOT allow transfer.
        _, base_sha = self.make_git_worktree(".")
        cfg = deepcopy(self.config)
        cfg["branch_strategy"] = {"worker_worktrees": {"enabled": True}}
        req = runtime.DeliveryRequest(
            agent_id="claude2",
            provider="claude2",
            delivery_mode="codex",
            message="Work on A",
            task_id="UX5-ATTRIBUTION",
            reason="owned_ready_dispatch",
            metadata={"mode": "execution", "task": self.read_task("UX5-ATTRIBUTION")},
        )
        wt_path, branch, _base, _source = runtime.ensure_execution_workspace(cfg, req, None)
        self.assertEqual(branch, "claude2/ux5-attribution")
        dirty_file = wt_path / "apps/api/src/modules/commissions/pending.py"
        dirty_file.parent.mkdir(parents=True, exist_ok=True)
        dirty_file.write_text("# uncommitted\n", encoding="utf-8")
        self.write_runtime_state(
            {
                "workers": {
                    "w-term": {
                        "run_id": "w-term",
                        "task_id": "UX5-ATTRIBUTION",
                        "status": "completed",
                        "workspace_root": str(wt_path),
                    }
                },
                "pending_handoff_keys": [],
                "queue": {"events": {}},
            }
        )
        self.assertFalse(self.transfer(transfer_id="xfer-r2-f6-before-prune").ok)
        loaded_rt = runtime_repo.load_runtime_state(cfg)
        runtime_repo.save_runtime_state(cfg, loaded_rt)
        self.assertEqual(loaded_rt["workers"], {})
        res_after_prune = self.transfer(transfer_id="xfer-r2-f6-after-prune")
        self.assertFalse(res_after_prune.ok, "pruned terminal worker must not hide dirty worktree")

        # Cleaning dirty file allows transfer.
        dirty_file.unlink()
        self.assertTrue(self.transfer(transfer_id="xfer-r2-f6-clean-wt").ok)

        # 6B: Completed Codex worker with missing result_path must be rejected.
        self.write_board(self.initial_board)
        self.write_runtime_state(
            {
                "workers": {
                    "w-codex-missing": {
                        "run_id": "w-codex-missing",
                        "task_id": "UX5-ATTRIBUTION",
                        "mode": "codex",
                        "status": "completed",
                        "result_path": str(self.root / "missing-codex-result.json"),
                    }
                },
                "pending_handoff_keys": [],
                "queue": {"events": {}},
            }
        )
        res_missing_result = self.transfer(transfer_id="xfer-r2-f6-missing-result")
        self.assertFalse(res_missing_result.ok)

        # 6C: Forged acceptance task with mismatched SHAs / failed CI must be rejected; real merged acceptance passes.
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        forged_board = deepcopy(self.initial_board)
        forged_board["tasks"][0].update(
            {
                "status": "acceptance",
                "candidate_sha": "a" * 40,
                "merge_sha": "b" * 40,
                "reviewed_sha": "c" * 40,
                "ci_sha": "c" * 40,
                "ci_status": "failure",
                "candidate_generation": "gen-forged",
            }
        )
        self.write_board(forged_board)
        res_forged = self.transfer(transfer_id="xfer-r2-f6-forged-acc")
        self.assertFalse(res_forged.ok, "forged acceptance with mismatched SHAs and ci_status=failure must fail")

        # Real merged acceptance commit on origin/dev with matching same-candidate SHAs passes.
        real_board = deepcopy(self.initial_board)
        real_board["tasks"][0].update(
            {
                "status": "acceptance",
                "candidate_sha": base_sha,
                "merge_sha": base_sha,
                "reviewed_sha": base_sha,
                "ci_sha": base_sha,
                "ci_status": "success",
                "candidate_generation": "gen-real",
            }
        )
        self.write_board(real_board)
        res_real = self.transfer(transfer_id="xfer-r2-f6-real-acc")
        self.assertTrue(res_real.ok, res_real.error)

    def test_r2_finding7_os_exit_crash_and_post_close_oserror_idempotent_recovery(self) -> None:
        # 7A: Child subprocess exits with os._exit(76) right at append_transfer_audit_log entry.
        src_v, tgt_v = self.versions()
        crash_script = (
            "import os, sys\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "from control_plane.usecases import task_board_commands, write_scope_transfer\n"
            "status_root = Path(sys.argv[2])\n"
            "ai_status_py = Path(sys.argv[3])\n"
            "task_board_commands.append_transfer_audit_log = lambda *_a, **_k: os._exit(76)\n"
            "mod = task_board_commands._load_task_board_module(status_root, ai_status_py)\n"
            "mod.execute_command('transfer-write-scope', ['UX5-ATTRIBUTION', 'UX5-BONUS', 'Crash test'])\n"
        )
        env = {
            **os.environ,
            "AI_STATUS_ROOT": str(self.root),
            "ORCH_STATUS_ROOT": str(self.root),
            "ORCH_STATE_FILE": str(self.state_file),
            "ORCH_APPROVAL_QUEUE_FILE": str(self.approval_file),
            "ORCH_EVENT_QUEUE_FILE": str(self.event_queue_file),
            "AI_NAME": "Supervisor",
            TRANSFER_PAYLOAD_ENV: json.dumps(
                {
                    "scopes": COMMISSIONS_SCOPES,
                    "expected_source_version": src_v,
                    "expected_target_version": tgt_v,
                    "transfer_id": "xfer-r2-f7-crash",
                }
            ),
        }
        proc = subprocess.run(
            [sys.executable, "-c", crash_script, str(TOOL_ROOT), str(self.root), str(AI_STATUS_SCRIPT)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 76, proc.stderr)
        self.assertIn("apps/api/src/modules/commissions/", self.read_task("UX5-BONUS")["write_scopes"])
        sidecar = self.root / PENDING_AUDIT_SIDECAR_NAME
        self.assertTrue(sidecar.exists(), "pre-commit recovery sidecar must exist after os._exit crash")
        sync_res = run_task_board_command(self.config, "sync", [], environ={"AI_NAME": "Supervisor"})
        self.assertTrue(sync_res.ok, sync_res.error)
        self.assertFalse(sidecar.exists())
        logs = [e for e in self.read_logs() if e.get("type") == "write_scope_transfer"]
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["transfer_id"], "xfer-r2-f7-crash")
        # Retrying same transfer_id with fresh versions is rejected and keeps exactly 1 audit entry.
        replay = self.transfer(transfer_id="xfer-r2-f7-crash")
        self.assertFalse(replay.ok)
        self.assertEqual(len([e for e in self.read_logs() if e.get("type") == "write_scope_transfer"]), 1)

        # 7B: Late OSError raised AFTER append + close succeeded must NOT roll back the committed board.
        self.write_board(self.initial_board)
        self.log_file.write_text("", encoding="utf-8")
        src_v2, tgt_v2 = self.versions()
        real_append = write_scope_transfer.append_transfer_audit_log

        def append_then_late_oserror(status_file, entry):
            real_append(status_file, entry)
            raise OSError("late close failure")

        with mock.patch.object(task_board_commands, "append_transfer_audit_log", side_effect=append_then_late_oserror):
            late_res = self.transfer(
                transfer_id="xfer-r2-f7-late-err",
                expected_source_version=src_v2,
                expected_target_version=tgt_v2,
            )
        self.assertFalse(late_res.ok)
        self.assertIn("apps/api/src/modules/commissions/", self.read_task("UX5-BONUS")["write_scopes"])
        self.assertFalse((self.root / PENDING_AUDIT_SIDECAR_NAME).exists())
        logs_b = [e for e in self.read_logs() if e.get("type") == "write_scope_transfer"]
        self.assertEqual(len(logs_b), 1)
        self.assertEqual(logs_b[0]["transfer_id"], "xfer-r2-f7-late-err")
        self.assertFalse(self.transfer(transfer_id="xfer-r2-f7-late-err").ok)
        self.assertEqual(len([e for e in self.read_logs() if e.get("type") == "write_scope_transfer"]), 1)

    def test_r2_finding8_conflicting_state_file_override_and_handoff_pipe_in_message(self) -> None:
        # 8A: config.paths.state_file has A running; passing ORCH_STATE_FILE to an empty file must fail.
        self.write_runtime_state({"workers": {"w-run": {"task_id": "UX5-ATTRIBUTION", "status": "running"}}})
        stale_empty_state = self.root / "stale-empty-state.json"
        stale_empty_state.write_text(json.dumps({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}}), encoding="utf-8")
        before_bytes = self.status_file.read_bytes()
        res_override = self.transfer(environ={"ORCH_STATE_FILE": str(stale_empty_state)})
        self.assertFalse(res_override.ok, "conflicting ORCH_STATE_FILE override must be rejected")
        self.assert_board_unchanged(before_bytes)

        # 8B: watch_events.handoff_key with pipe inside message must only split first 4 delimiters.
        unrelated_key = watch_events.handoff_key(
            {
                "task_id": "UX5-OTHER",
                "from": "Claude",
                "to": "Codex",
                "created_at": "2026-12-28T00:00:00Z",
                "message": "build | test",
            }
        )
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [unrelated_key], "queue": {"events": {}}})
        res_unrelated = self.transfer(transfer_id="xfer-r2-f8-unrelated-pipe")
        self.assertTrue(res_unrelated.ok, f"unrelated handoff with pipe in message wrongly blocked: {res_unrelated.error}")

        # Relevant handoff with pipe inside message still blocks.
        self.write_board(self.initial_board)
        related_key = watch_events.handoff_key(
            {
                "task_id": "UX5-ATTRIBUTION",
                "from": "Claude",
                "to": "Claude2",
                "created_at": "2026-12-28T00:00:00Z",
                "message": "build | test",
            }
        )
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [related_key], "queue": {"events": {}}})
        res_related = self.transfer(transfer_id="xfer-r2-f8-related-pipe")
        self.assertFalse(res_related.ok)

    def _configure_board_for_r3(self) -> dict:
        cfg = deepcopy(self.config)
        cfg["schema"] = {
            "tasks_path": "tasks",
            "task_id_field": "id",
            "status_field": "status",
            "assignee_field": "owner",
            "reviewer_field": "reviewer",
            "handoffs_path": "handoffs",
        }
        cfg["events"] = {
            "enqueue_runtime_events": False,
            "watch_assignee_changes": True,
            "review_statuses": ["review"],
            "pending_handoff_statuses": ["pending"],
        }
        cfg["watcher"] = {"max_seen_events": 2000, "replay_on_start": False}
        board = self.read_board()
        board["tasks"][1]["owner"] = "Codex2"
        board["tasks"][1]["reviewer"] = "Codex"
        self.write_board(board)
        return cfg

    def test_r3_finding1_stale_watcher_preserves_new_lease_first_and_subsequent_scan(self) -> None:
        dir_scope = "apps/api/src/modules/commissions/"
        cfg = self._configure_board_for_r3()

        # First-run stale watcher scan after direct start_worker_for_request(A) must preserve A's lease.
        watcher_state_first = runtime_repo.load_runtime_state(cfg)
        dispatch_state = runtime_repo.load_runtime_state(cfg)
        req_a = runtime.DeliveryRequest(
            agent_id="claude2",
            provider="claude",
            delivery_mode="codex",
            message="Start UX5-ATTRIBUTION",
            task_id="UX5-ATTRIBUTION",
            reason="owned_ready_dispatch",
            metadata={"mode": "execution", "task": self.read_task("UX5-ATTRIBUTION")},
        )
        with (
            mock.patch.object(runtime, "ensure_execution_workspace", return_value=(self.root, "dev", "dev", "existing_worktree")),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.return_value = DeliveryResult(
                True, "codex", "claude2", "claude2", True, False, run_id="run-r3-f1-a"
            )
            ok, run_id, _ = runtime.start_worker_for_request(
                cfg, dispatch_state, {"providers": {}}, req_a,
                queue_event_id=None, attempt_count=1, event_id_for_log=None,
            )
        self.assertTrue(ok, run_id)
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f1-before").ok)

        # First scan with stale state loaded before A started.
        watch_events.run_scan(cfg, watcher_state_first, replay=False)
        disk_after_first = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertIn("run-r3-f1-a", disk_after_first["workers"])
        self.assertEqual(disk_after_first["workers"]["run-r3-f1-a"]["status"], "running")
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f1-after-first").ok)

        # Subsequent scan with stale state (already initialized, workers empty) also preserves A's lease.
        watcher_state_subsequent = deepcopy(watcher_state_first)
        watcher_state_subsequent["workers"] = {}
        watch_events.run_scan(cfg, watcher_state_subsequent, replay=False)
        disk_after_sub = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertIn("run-r3-f1-a", disk_after_sub["workers"])
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f1-after-sub").ok)

        # Re-dispatching using the original dispatch_state must not let B also hold commissions/.
        delivered_scopes: list[tuple[str, list[str]]] = []
        with (
            mock.patch.object(runtime, "ensure_execution_workspace", return_value=(self.root, "dev", "dev", "existing_worktree")),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.side_effect = lambda req: (
                delivered_scopes.append((str(req.task_id), list(((req.metadata or {}).get("task") or {}).get("write_scopes") or [])))
                or DeliveryResult(True, "codex", req.agent_id, req.agent_id, True, False, run_id=f"run-{req.task_id}")
            )
            runtime.dispatch_ready_tasks(cfg, dispatch_state, {"providers": {}})
            runtime.process_queue(cfg, dispatch_state, {"providers": {}})
        for tid, scopes in delivered_scopes:
            if tid == "UX5-BONUS":
                self.assertFalse(any(scopes_overlap(dir_scope, s) for s in scopes))
        disk_final = json.loads(self.state_file.read_text(encoding="utf-8"))
        holders = [
            w.get("task_id")
            for w in disk_final["workers"].values()
            if w.get("status") in ACTIVE_WORKER_STATUSES
            and any(scopes_overlap(dir_scope, s) for s in (((w.get("request_snapshot") or {}).get("metadata") or {}).get("task") or {}).get("write_scopes") or [])
        ]
        self.assertEqual(holders, ["UX5-ATTRIBUTION"])

    def test_r3_finding2_write_ahead_lease_survives_post_deliver_save_failure(self) -> None:
        cfg = self._configure_board_for_r3()
        dispatch_state = runtime_repo.load_runtime_state(cfg)
        req_a = runtime.DeliveryRequest(
            agent_id="claude2",
            provider="claude",
            delivery_mode="codex",
            message="Start UX5-ATTRIBUTION",
            task_id="UX5-ATTRIBUTION",
            reason="owned_ready_dispatch",
            metadata={"mode": "execution", "task": self.read_task("UX5-ATTRIBUTION")},
        )
        delivered_once = {"done": False}
        real_atomic_write = runtime.common.atomic_write_text if hasattr(runtime, "common") else None
        import common as common_mod
        real_aw = common_mod.atomic_write_text

        def fail_after_deliver(path, content, *args, **kwargs):
            if delivered_once["done"] and Path(path).resolve() == self.state_file.resolve():
                raise OSError("disk full after deliver")
            return real_aw(path, content, *args, **kwargs)

        def deliver_ok(req):
            delivered_once["done"] = True
            return DeliveryResult(True, "codex", req.agent_id, req.agent_id, True, False, run_id="run-r3-f2-a")

        del real_atomic_write
        with (
            mock.patch.object(runtime, "ensure_execution_workspace", return_value=(self.root, "dev", "dev", "existing_worktree")),
            mock.patch.object(runtime, "build_adapter") as adapter,
            mock.patch.object(common_mod, "atomic_write_text", side_effect=fail_after_deliver),
        ):
            adapter.return_value.deliver.side_effect = deliver_ok
            with self.assertRaises(OSError):
                runtime.start_worker_for_request(
                    cfg, dispatch_state, {"providers": {}}, req_a,
                    queue_event_id=None, attempt_count=1, event_id_for_log=None,
                )

        # Provisional lease must remain durably persisted on disk and block transfer after fault clears.
        disk_workers = json.loads(self.state_file.read_text(encoding="utf-8"))["workers"]
        self.assertTrue(
            any(w.get("task_id") == "UX5-ATTRIBUTION" and w.get("status") in ACTIVE_WORKER_STATUSES for w in disk_workers.values()),
            f"expected durable provisional lease on disk, got {disk_workers}",
        )
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f2-blocked").ok)

        # Re-dispatching B must NOT grant commissions/ while A's provisional lease is active.
        delivered_b: list[list[str]] = []
        with (
            mock.patch.object(runtime, "ensure_execution_workspace", return_value=(self.root, "dev", "dev", "existing_worktree")),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.side_effect = lambda req: (
                delivered_b.append(list(((req.metadata or {}).get("task") or {}).get("write_scopes") or []))
                or DeliveryResult(True, "codex", req.agent_id, req.agent_id, True, False, run_id=f"run-{req.task_id}")
            )
            runtime.dispatch_ready_tasks(cfg, dispatch_state, {"providers": {}})
            runtime.process_queue(cfg, dispatch_state, {"providers": {}})
        for scopes in delivered_b:
            self.assertFalse(any(scopes_overlap("apps/api/src/modules/commissions/", s) for s in scopes))

        # Unknown exception raised by deliver() also retains lease blocking transfer.
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        exc_state = runtime_repo.load_runtime_state(cfg)
        with (
            mock.patch.object(runtime, "ensure_execution_workspace", return_value=(self.root, "dev", "dev", "existing_worktree")),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.side_effect = RuntimeError("adapter crash mid-launch")
            with self.assertRaises(RuntimeError):
                runtime.start_worker_for_request(
                    cfg, exc_state, {"providers": {}}, req_a,
                    queue_event_id=None, attempt_count=1, event_id_for_log=None,
                )
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f2-exc").ok)

        # Explicit deliver failure (ok=False) releases the provisional lease so transfer succeeds.
        self.event_queue_file.write_text("", encoding="utf-8")
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        fail_state = runtime_repo.load_runtime_state(cfg)
        with (
            mock.patch.object(runtime, "ensure_execution_workspace", return_value=(self.root, "dev", "dev", "existing_worktree")),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.return_value = DeliveryResult(
                False, "codex", "claude2", "claude2", False, False, error="explicit launch refusal"
            )
            ok_fail, err_fail, _ = runtime.start_worker_for_request(
                cfg, fail_state, {"providers": {}}, req_a,
                queue_event_id=None, attempt_count=1, event_id_for_log=None,
            )
        self.assertFalse(ok_fail)
        self.assertIn("explicit launch refusal", str(err_fail))
        self.assertEqual(json.loads(self.state_file.read_text(encoding="utf-8"))["workers"], {})
        self.assertTrue(self.transfer(transfer_id="xfer-r3-f2-recovered").ok)

    def test_r3_finding3_done_third_card_assignee_changed_and_queued_event_blocked(self) -> None:
        cfg = self._configure_board_for_r3()
        cfg["events"]["enqueue_runtime_events"] = True
        cfg["events"]["watch_assignee_changes"] = True
        board = self.read_board()
        board["tasks"].append(
            {
                "id": "UX5-C-DONE",
                "title": "Done third card",
                "phase": "UX v5",
                "owner": "Codex",
                "reviewer": "Codex2",
                "status": "done",
                "depends_on": [],
                "artifacts": list(COMMISSIONS_SCOPES),
                "acceptance": ["Done"],
                "write_scopes": list(COMMISSIONS_SCOPES),
                "last_update": "2026-12-27T01:00:00Z",
                "candidate_lifecycle_version": 1,
                "task_class": "implementation",
                "mutates_canonical": True,
            }
        )
        self.write_board(board)

        watch_state = runtime_repo.load_runtime_state(cfg)
        with mock.patch.dict(os.environ, {"ORCH_STATUS_ROOT": str(self.root)}, clear=False):
            watch_events.run_scan(cfg, watch_state, replay=False)
            assign_res = run_task_board_command(
                cfg, "assign", ["UX5-C-DONE", "Claude", "Codex2"], environ={"AI_NAME": "Supervisor"}
            )
            self.assertTrue(assign_res.ok, assign_res.error)
            self.assertEqual(self.read_task("UX5-C-DONE")["status"], "done")
            watch_events.run_scan(cfg, watch_state, replay=False)

        queued_lines = [l for l in self.event_queue_file.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(queued_lines, [], "done third card must not emit assignee_changed wake-up")

        # Clean done third card with no lease and no queued event still allows transfer.
        self.assertTrue(self.transfer(transfer_id="xfer-r3-f3-clean-done").ok)

        # Pre-existing queued assignee_changed event for done card C blocks transfer AND process_queue/retry.
        self.write_board(board)
        legacy_ev = {
            "event_id": "evt-c-legacy-done",
            "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "event_key": "UX5-C-DONE:owner:Claude:done",
            "task_id": "UX5-C-DONE",
            "target_agent": "claude",
            "target_display_name": "Claude",
            "provider": "claude",
            "reason": "assignee_changed",
            "message": "Wake C",
            "metadata": {"task": self.read_task("UX5-C-DONE"), "mode": "execution"},
        }
        self.event_queue_file.write_text(json.dumps(legacy_ev) + "\n", encoding="utf-8")
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f3-queued-c").ok)

        rt_state = {"workers": {}, "queue": {"events": {"evt-c-legacy-done": {"attempt_count": 0, "status": "queued"}}}}
        delivered: list[str] = []
        with (
            mock.patch.object(runtime, "ensure_execution_workspace", return_value=(self.root, "dev", "dev", "existing_worktree")),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.side_effect = lambda req: (
                delivered.append(str(req.task_id))
                or DeliveryResult(True, "codex", req.agent_id, req.agent_id, True, False, run_id=f"run-{req.task_id}")
            )
            runtime.process_queue(cfg, rt_state, {"providers": {}})
        self.assertNotIn("UX5-C-DONE", delivered)

        # Retry of a worker pointing at closed card C is also refused.
        retry_state = {
            "workers": {
                "w-c-retry": {
                    "run_id": "w-c-retry",
                    "task_id": "UX5-C-DONE",
                    "provider": "claude",
                    "agent_id": "claude",
                    "status": "retry_backoff",
                    "queue_event_id": "evt-c-legacy-done",
                    "attempt_count": 1,
                    "next_retry_at": "2020-01-01T00:00:00Z",
                    "request_snapshot": {
                        "agent_id": "claude",
                        "provider": "claude",
                        "delivery_mode": "codex",
                        "message": "Retry C",
                        "task_id": "UX5-C-DONE",
                        "reason": "assignee_changed",
                        "metadata": {"task": self.read_task("UX5-C-DONE"), "mode": "execution"},
                    },
                }
            },
            "queue": {"events": {"evt-c-legacy-done": {"attempt_count": 1, "status": "started"}}},
        }
        with (
            mock.patch.object(runtime, "ensure_execution_workspace", return_value=(self.root, "dev", "dev", "existing_worktree")),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            runtime.retry_due_workers(cfg, retry_state, {"providers": {}}, datetime.now(timezone.utc))
            adapter.return_value.deliver.assert_not_called()
        self.assertEqual(retry_state["workers"]["w-c-retry"]["status"], "failed")

    def test_r3_finding4_pruning_preserves_alive_pid_manual_pending_and_unresolved_evidence(self) -> None:
        board = self.read_board()
        board["tasks"].append(
            {
                "id": "UX5-C-PID",
                "title": "Done C",
                "phase": "UX v5",
                "owner": "Codex",
                "reviewer": "Codex2",
                "status": "done",
                "depends_on": [],
                "artifacts": list(COMMISSIONS_SCOPES),
                "acceptance": ["Done"],
                "write_scopes": list(COMMISSIONS_SCOPES),
                "last_update": "2026-12-27T01:00:00Z",
                "candidate_lifecycle_version": 1,
                "task_class": "implementation",
                "mutates_canonical": True,
            }
        )
        self.write_board(board)

        # 4A: Completed third card C with live PID & snapshot holding D survives reload+save and still blocks transfer.
        self.write_runtime_state(
            {
                "workers": {
                    "w-c-alive": {
                        "run_id": "w-c-alive",
                        "task_id": "UX5-C-PID",
                        "status": "completed",
                        "pid": os.getpid(),
                        "request_snapshot": {
                            "metadata": {"task": {"id": "UX5-C-PID", "write_scopes": list(COMMISSIONS_SCOPES)}}
                        },
                    }
                }
            }
        )
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f4-c-before").ok)
        loaded = runtime_repo.load_runtime_state(self.config)
        runtime_repo.save_runtime_state(self.config, loaded)
        self.assertIn("w-c-alive", loaded["workers"])
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f4-c-after").ok)

        # 4B: manual_pending with live PID and queue_event_id=None survives reload and blocks transfer.
        self.write_board(self.initial_board)
        self.write_runtime_state(
            {
                "workers": {
                    "w-a-mp": {
                        "run_id": "w-a-mp",
                        "task_id": "UX5-ATTRIBUTION",
                        "status": "manual_pending",
                        "pid": os.getpid(),
                        "queue_event_id": None,
                    }
                }
            }
        )
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f4-mp-before").ok)
        loaded_mp = runtime_repo.load_runtime_state(self.config)
        runtime_repo.save_runtime_state(self.config, loaded_mp)
        self.assertIn("w-a-mp", loaded_mp["workers"])
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f4-mp-after").ok)

        # 4C: Missing result_path on A survives capacity eviction behind 200 newer completed workers.
        workers: dict = {
            "w-a-miss": {
                "run_id": "w-a-miss",
                "task_id": "UX5-ATTRIBUTION",
                "mode": "codex",
                "status": "completed",
                "completed_at": "2026-01-01T00:00:00Z",
                "result_path": str(self.root / "missing-codex.json"),
            }
        }
        for i in range(200):
            workers[f"w-other-{i}"] = {
                "run_id": f"w-other-{i}",
                "task_id": "OTHER",
                "mode": "codex",
                "status": "completed",
                "completed_at": f"2026-12-01T00:{i // 60:02d}:{i % 60:02d}Z",
                "log_path": str(self.root / f"other-{i}.log"),
            }
        self.write_runtime_state({"workers": workers})
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f4-ev-before").ok)
        loaded_ev = runtime_repo.load_runtime_state(self.config)
        runtime_repo.save_runtime_state(self.config, loaded_ev)
        pruned_ev = loaded_ev.get("maintenance", {}).get("pruned_worker_evidence", {})
        self.assertIn("w-a-miss", pruned_ev)
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f4-ev-after").ok)

    def test_r3_finding5_unknown_write_authority_and_both_end_eligibility(self) -> None:
        # 5A: Third card C (in_progress, mutates_canonical=True, write_scopes=[]) with running worker snapshot [] blocks.
        board_c = deepcopy(self.initial_board)
        board_c["tasks"].append(
            {
                "id": "UX5-C-EMPTY",
                "title": "Unrestricted C",
                "phase": "UX v5",
                "owner": "Codex",
                "reviewer": "Codex2",
                "status": "in_progress",
                "depends_on": [],
                "artifacts": [],
                "acceptance": ["C"],
                "write_scopes": [],
                "last_update": "2026-12-27T01:00:00Z",
                "candidate_lifecycle_version": 1,
                "task_class": "implementation",
                "mutates_canonical": True,
            }
        )
        self.write_board(board_c)
        self.write_runtime_state(
            {
                "workers": {
                    "w-c-cloud": {
                        "run_id": "w-c-cloud",
                        "task_id": "UX5-C-EMPTY",
                        "status": "running",
                        "request_snapshot": {
                            "metadata": {"task": {"id": "UX5-C-EMPTY", "write_scopes": []}}
                        },
                    }
                }
            }
        )
        res_empty = self.transfer(transfer_id="xfer-r3-f5-empty")
        self.assertFalse(res_empty.ok)

        # 5B: Running worker without top-level task_id, only request_snapshot.metadata.task.id=A blocks.
        self.write_board(self.initial_board)
        self.write_runtime_state(
            {
                "workers": {
                    "w-no-tid": {
                        "run_id": "w-no-tid",
                        "status": "running",
                        "request_snapshot": {"metadata": {"task": {"id": "UX5-ATTRIBUTION"}}},
                    }
                }
            }
        )
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f5-notid").ok)

        # 5C: Non-writable source A (report/false) and unknown target B (unknown_type/null) both fail.
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        board_rep = deepcopy(self.initial_board)
        board_rep["tasks"][0]["task_class"] = "report"
        board_rep["tasks"][0]["mutates_canonical"] = False
        self.write_board(board_rep)
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f5-rep-src").ok)

        board_unk = deepcopy(self.initial_board)
        board_unk["tasks"][1]["task_class"] = "mystery_type"
        board_unk["tasks"][1]["mutates_canonical"] = None
        self.write_board(board_unk)
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f5-unk-tgt").ok)

        # 5D: Provably read-only third-party worker & disjoint third-party worker still allow transfer.
        board_ro = deepcopy(self.initial_board)
        board_ro["tasks"].append(
            {
                "id": "UX5-RO",
                "title": "Readonly",
                "phase": "UX v5",
                "owner": "Codex",
                "reviewer": "Codex2",
                "status": "in_progress",
                "depends_on": [],
                "artifacts": [],
                "acceptance": ["RO"],
                "write_scopes": [],
                "task_class": "report",
                "mutates_canonical": False,
            }
        )
        board_ro["tasks"].append(
            {
                "id": "UX5-DISJOINT",
                "title": "Disjoint",
                "phase": "UX v5",
                "owner": "Codex",
                "reviewer": "Codex2",
                "status": "in_progress",
                "depends_on": [],
                "artifacts": ["apps/api/src/modules/unrelated/"],
                "acceptance": ["D"],
                "write_scopes": ["apps/api/src/modules/unrelated/"],
                "task_class": "implementation",
                "mutates_canonical": True,
            }
        )
        self.write_board(board_ro)
        self.write_runtime_state(
            {
                "workers": {
                    "w-ro": {
                        "run_id": "w-ro",
                        "task_id": "UX5-RO",
                        "status": "running",
                        "request_snapshot": {
                            "metadata": {"dispatch_role": "reviewer", "task": {"id": "UX5-RO", "mutates_canonical": False}}
                        },
                    },
                    "w-disjoint": {
                        "run_id": "w-disjoint",
                        "task_id": "UX5-DISJOINT",
                        "status": "running",
                        "request_snapshot": {
                            "metadata": {"task": {"id": "UX5-DISJOINT", "write_scopes": ["apps/api/src/modules/unrelated/"]}}
                        },
                    },
                }
            }
        )
        res_ok = self.transfer(transfer_id="xfer-r3-f5-ok")
        self.assertTrue(res_ok.ok, res_ok.error)

    def test_r3_finding6_partial_write_late_replace_error_and_fsync_eio(self) -> None:
        # 6A: Partial write (14 bytes + ENOSPC) on audit log fd rolls back; retry with same ID writes 1 clean entry;
        # unrelated X->Y reusing same transfer_id is rejected.
        board = deepcopy(self.initial_board)
        board["tasks"].extend(
            [
                {
                    "id": "X",
                    "title": "X",
                    "phase": "UX v5",
                    "owner": "Codex2",
                    "reviewer": "Codex",
                    "status": "backlog",
                    "depends_on": [],
                    "artifacts": ["c/", "d/"],
                    "acceptance": ["X"],
                    "write_scopes": ["c/", "d/"],
                    "task_class": "implementation",
                    "mutates_canonical": True,
                },
                {
                    "id": "Y",
                    "title": "Y",
                    "phase": "UX v5",
                    "owner": "Codex2",
                    "reviewer": "Codex",
                    "status": "backlog",
                    "depends_on": [],
                    "artifacts": ["t/"],
                    "acceptance": ["Y"],
                    "write_scopes": ["t/"],
                    "task_class": "implementation",
                    "mutates_canonical": True,
                },
            ]
        )
        self.write_board(board)
        real_open = os.open
        real_write = os.write
        log_fds: set[int] = set()
        write_calls = {"n": 0}

        def spy_open(path, flags, *args):
            fd = real_open(path, flags, *args)
            if Path(path).resolve() == self.log_file.resolve():
                log_fds.add(fd)
            return fd

        def partial_write(fd, data):
            if fd in log_fds:
                write_calls["n"] += 1
                if write_calls["n"] == 1:
                    return real_write(fd, data[:14])
                raise OSError(errno.ENOSPC, "no space left on device")
            return real_write(fd, data)

        with mock.patch.object(os, "open", side_effect=spy_open), mock.patch.object(os, "write", side_effect=partial_write):
            res_p1 = self.transfer(transfer_id="partial")
        self.assertFalse(res_p1.ok)
        self.assertEqual(self.log_file.read_bytes(), b"")

        res_p2 = self.transfer(transfer_id="partial")
        self.assertTrue(res_p2.ok, res_p2.error)
        self.assertTrue(write_scope_transfer.transfer_id_in_audit_log(self.status_file, "partial"))

        vx, vy = task_scope_version(self.read_task("X")), task_scope_version(self.read_task("Y"))
        res_xy = run_task_board_command(
            self.config,
            TRANSFER_WRITE_SCOPE_COMMAND,
            ["X", "Y", "Reuse transfer id"],
            environ={
                "AI_NAME": "Supervisor",
                TRANSFER_PAYLOAD_ENV: json.dumps(
                    {
                        "scopes": ["d/"],
                        "expected_source_version": vx,
                        "expected_target_version": vy,
                        "transfer_id": "partial",
                    }
                ),
            },
        )
        self.assertFalse(res_xy.ok, "reusing transfer_id across unrelated tasks must be rejected")
        mod = _load_task_board_module(self.root, AI_STATUS_SCRIPT)
        loaded_partial = [e for e in mod.load_logs() if e.get("transfer_id") == "partial"]
        self.assertEqual(len(loaded_partial), 1)

        # 6B: ai_status.atomic_write_text replaces status_file then raises OSError -> sidecar retained & sync emits 1 audit.
        self.write_board(self.initial_board)
        self.log_file.write_text("", encoding="utf-8")
        real_mod_aw = mod.atomic_write_text

        def replace_then_fail(path, content):
            real_mod_aw(path, content)
            if Path(path).resolve() == self.status_file.resolve():
                raise OSError("late post-replace failure")

        with mock.patch.object(mod, "atomic_write_text", side_effect=replace_then_fail):
            res_late = self.transfer(transfer_id="late-replace")
        self.assertFalse(res_late.ok)
        self.assertIn("apps/api/src/modules/commissions/", self.read_task("UX5-BONUS")["write_scopes"])
        sidecar = self.root / PENDING_AUDIT_SIDECAR_NAME
        self.assertTrue(sidecar.exists(), "sidecar must survive late post-replace OSError")
        sync_res = run_task_board_command(self.config, "sync", [], environ={"AI_NAME": "Supervisor"})
        self.assertTrue(sync_res.ok, sync_res.error)
        self.assertFalse(sidecar.exists())
        late_logs = [e for e in self.read_logs() if e.get("transfer_id") == "late-replace"]
        self.assertEqual(len(late_logs), 1)

        # 6C: os.fsync raising EIO fails closed on both sidecar and audit log.
        self.write_board(self.initial_board)
        self.log_file.write_text("", encoding="utf-8")
        before_bytes = self.status_file.read_bytes()
        with mock.patch.object(os, "fsync", side_effect=OSError(errno.EIO, "fsync IO error")):
            res_eio = self.transfer(transfer_id="eio-fail")
        self.assertFalse(res_eio.ok)
        self.assert_board_unchanged(before_bytes)

        # Audit-only fsync EIO also rolls back board and audit log.
        real_fsync = os.fsync
        fsync_calls = {"n": 0}

        def fail_audit_fsync(fd):
            fsync_calls["n"] += 1
            if fsync_calls["n"] >= 2:
                raise OSError(errno.EIO, "audit fsync IO error")
            return real_fsync(fd)

        with mock.patch.object(os, "fsync", side_effect=fail_audit_fsync):
            res_audit_eio = self.transfer(transfer_id="eio-audit-only")
        self.assertFalse(res_audit_eio.ok)
        self.assertEqual(self.read_board()["tasks"], json.loads(before_bytes.decode("utf-8"))["tasks"])
        self.assertEqual(self.read_logs(), [])

    def test_r3_finding7_acceptance_reopen_same_candidate_and_nonexistent_candidate_rejected(self) -> None:
        _, base_sha = self.make_git_worktree(".")

        # 7A: acceptance_review_request.state=reopened targeting same candidate/generation/merge must reject.
        b_reopen = deepcopy(self.initial_board)
        b_reopen["tasks"][0].update(
            {
                "status": "acceptance",
                "candidate_sha": base_sha,
                "merge_sha": base_sha,
                "reviewed_sha": base_sha,
                "ci_sha": base_sha,
                "ci_status": "success",
                "candidate_generation": "gen-1",
                "candidate_branch": "claude2/ux5-attribution",
                "candidate_review_handoff": {
                    "owner": "Claude2",
                    "reviewer": "Claude",
                    "candidate_sha": base_sha,
                    "candidate_generation": "gen-1",
                    "candidate_branch": "claude2/ux5-attribution",
                },
                "acceptance_review_request": {
                    "state": "reopened",
                    "task_id": "UX5-ATTRIBUTION",
                    "reviewer": "Claude",
                    "resolved_by": "Claude",
                    "resolved_at": "2026-12-28T00:00:00Z",
                    "request_id": "req-r3-7",
                    "resolution": "reopen same candidate",
                    "candidate_generation": "gen-1",
                    "candidate_sha": base_sha,
                    "reviewed_sha": base_sha,
                    "merge_sha": base_sha,
                },
            }
        )
        self.write_board(b_reopen)
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f7-reopened-same").ok)

        # 7B: nonexistent candidate_sha (a*40) with existing merge_sha (base_sha) must reject.
        b_fake = deepcopy(self.initial_board)
        b_fake["tasks"][0].update(
            {
                "status": "acceptance",
                "candidate_sha": "a" * 40,
                "merge_sha": base_sha,
                "reviewed_sha": "a" * 40,
                "ci_sha": "a" * 40,
                "ci_status": "success",
                "candidate_generation": "gen-2",
            }
        )
        self.write_board(b_fake)
        self.assertFalse(self.transfer(transfer_id="xfer-r3-f7-fake-cand").ok)

        # 7C: Legitimate --no-ff merge commit of a real candidate SHA (after an earlier reopen) passes.
        def git(*args: str) -> str:
            proc = subprocess.run(
                ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-C", str(self.root), *args],
                text=True,
                capture_output=True,
                check=True,
            )
            return proc.stdout.strip()

        git("checkout", "-b", "feat-cand")
        (self.root / "feature.py").write_text("# feat\n", encoding="utf-8")
        git("add", "feature.py")
        git("commit", "-m", "feat commit")
        cand_sha = git("rev-parse", "HEAD")
        git("checkout", "feature/work")
        git("merge", "--no-ff", "feat-cand", "-m", "merge feat")
        merge_sha = git("rev-parse", "HEAD")
        git("update-ref", "refs/remotes/origin/dev", merge_sha)

        b_valid = deepcopy(self.initial_board)
        b_valid["tasks"][0].update(
            {
                "status": "acceptance",
                "candidate_sha": cand_sha,
                "merge_sha": merge_sha,
                "reviewed_sha": cand_sha,
                "ci_sha": cand_sha,
                "ci_status": "success",
                "candidate_generation": "gen-3",
                "candidate_branch": "claude2/ux5-attribution",
                "candidate_review_handoff": {
                    "owner": "Claude2",
                    "reviewer": "Claude",
                    "candidate_sha": cand_sha,
                    "candidate_generation": "gen-3",
                    "candidate_branch": "claude2/ux5-attribution",
                },
                "acceptance_review_request": {
                    "state": "reopened",
                    "task_id": "UX5-ATTRIBUTION",
                    "reviewer": "Claude",
                    "resolved_by": "Claude",
                    "resolved_at": "2026-12-28T00:00:00Z",
                    "request_id": "req-r3-old",
                    "resolution": "superseded by new candidate",
                    "candidate_generation": "gen-1",
                    "candidate_sha": base_sha,
                    "reviewed_sha": base_sha,
                    "merge_sha": base_sha,
                },
            }
        )
        self.write_board(b_valid)
        res_valid = self.transfer(transfer_id="xfer-r3-f7-valid-merge")
        self.assertTrue(res_valid.ok, res_valid.error)

    def test_r3_finding8_lossless_directory_split_handles_unicode_filenames(self) -> None:
        self.make_git_worktree(".")
        comm_dir = self.root / "apps/api/src/modules/commissions"
        comm_dir.mkdir(parents=True, exist_ok=True)
        (comm_dir / "calculation.py").write_text("# calc\n", encoding="utf-8")
        (comm_dir / "獎金.py").write_text("# bonus\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(self.root), "add", str(comm_dir / "calculation.py"), str(comm_dir / "獎金.py")],
            check=True,
        )
        subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-C", str(self.root), "commit", "-m", "add unicode files"],
            check=True,
            capture_output=True,
        )

        # Omitting 獎金.py must still be rejected.
        res_missing = self.transfer(
            scopes=["apps/api/src/modules/commissions/calculation.py"],
            remaining_scopes={"apps/api/src/modules/commissions/": ["apps/api/src/modules/commissions/other.py"]},
            transfer_id="xfer-r3-f8-missing",
        )
        self.assertFalse(res_missing.ok)
        self.assertIn("獎金.py", res_missing.error)

        # Explicitly keeping 獎金.py succeeds.
        res_ok = self.transfer(
            scopes=["apps/api/src/modules/commissions/calculation.py"],
            remaining_scopes={"apps/api/src/modules/commissions/": ["apps/api/src/modules/commissions/獎金.py"]},
            transfer_id="xfer-r3-f8-ok",
        )
        self.assertTrue(res_ok.ok, res_ok.error)
        self.assertIn("apps/api/src/modules/commissions/獎金.py", self.read_task("UX5-ATTRIBUTION")["write_scopes"])
        self.assertIn("apps/api/src/modules/commissions/calculation.py", self.read_task("UX5-BONUS")["write_scopes"])


if __name__ == "__main__":
    unittest.main()
