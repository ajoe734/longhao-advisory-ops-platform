from __future__ import annotations

import errno
import concurrent.futures
import importlib.util
import itertools
import json
import multiprocessing
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import watch_events
from orchestrator_test_support import DispatchEnvironmentIsolation

from adapters.base import DeliveryResult
from control_plane.domain.dispatch_policy import ReadyDispatchPolicy, build_dispatch_event, resolve_dispatch_target
from control_plane.domain.worker_lifecycle import ACTIVE_WORKER_STATUSES, outcome_id
from control_plane.infra import runtime_repo
from control_plane.infra.task_board_repo import task_board_lock_path, task_board_transaction
from control_plane.runtime import supervisor_runtime as runtime
from control_plane.usecases import task_board_commands, write_scope_transfer
from control_plane.usecases.supervisor_tick import SupervisorTickRunner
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
        # Processes started here belong to this board, also when a dispatched worker runs the tests.
        env_patch = mock.patch.dict(os.environ, {
            "ORCH_STATUS_ROOT": str(self.root), "AI_STATUS_ROOT": str(self.root),
            "ORCH_CANONICAL_ROOT": str(self.root), "ORCH_TASK_ID": "",
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def write_board(self, board: dict) -> None:
        self.status_file.write_text(json.dumps(board, ensure_ascii=False, indent=2), encoding="utf-8")

    def read_board(self) -> dict:
        return json.loads(self.status_file.read_text(encoding="utf-8"))

    def read_task(self, task_id: str) -> dict:
        return next(t for t in self.read_board()["tasks"] if t["id"] == task_id)

    def write_runtime_state(self, data: dict) -> None:
        """Begin again with this state file, with every lease section a saved one has unless ``workers`` is missing as well.

        Without the markers, as an operator does it: otherwise it would be an old copy of the file before it.
        """
        for marker in (
            runtime_repo.state_file_marker_path(self.state_file), runtime_repo.board_state_marker_path(self.status_file),
        ):
            marker.unlink(missing_ok=True)
        if "workers" in data:
            data = {"queue": {"events": {}}, "maintenance": {}, **data}
            if isinstance(data["maintenance"], dict):
                data["maintenance"] = {"pruned_worker_evidence": {}, "ended_runs": [], **data["maintenance"]}
        self.write_raw_state(data)

    def write_raw_state(self, data: dict) -> None:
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
        git("commit", "--allow-empty", "-m", "base")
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


    # -- Round 4 -----------------------------------------------------------

    COMMISSIONS = "apps/api/src/modules/commissions/"

    def _r4_request(self, task_id: str, agent_id: str, **metadata):
        return runtime.DeliveryRequest(
            agent_id=agent_id,
            provider=self.config["agents"][agent_id]["provider"],
            delivery_mode="codex",
            message=f"Start {task_id}",
            task_id=task_id,
            reason="owned_ready_dispatch",
            metadata={"mode": "execution", "task": self.read_task(task_id), **metadata},
        )

    @contextmanager
    def _r4_delivery(self, workspace: Path | None = None, deliver=None):
        """Replace only the workspace and the external adapter; record every delivery.

        ``workspace`` is A's; another card gets one of its own, as it would from the real thing.
        """
        delivered: list[tuple[str, str, list[str]]] = []

        def default_deliver(req):
            return DeliveryResult(
                True, "codex", req.agent_id, req.agent_id, True, False,
                run_id=f"run-{req.task_id}-{req.agent_id}-{len(delivered)}",
            )

        def record(req):
            result = (deliver or default_deliver)(req)
            scopes = list(((req.metadata or {}).get("task") or {}).get("write_scopes") or [])
            if result.ok:
                delivered.append((str(req.task_id), req.agent_id, scopes))
            return result

        def provide(_config, request, _routing):
            path = workspace or self.root
            if workspace and request.task_id not in (None, "UX5-ATTRIBUTION"):
                path = self.make_git_worktree(f"wt-{request.task_id.lower()}")[0]
            return path, "dev", "dev", "existing_worktree"

        with (
            mock.patch.object(runtime, "ensure_execution_workspace", side_effect=provide),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.side_effect = record
            yield delivered

    def _r4_start(self, cfg: dict, state: dict, request, **kwargs):
        return runtime.start_worker_for_request(
            cfg, state, {"providers": {}}, request,
            queue_event_id=kwargs.pop("queue_event_id", None),
            attempt_count=1, event_id_for_log=None, **kwargs,
        )

    def _r4_disk_workers(self) -> dict:
        return json.loads(self.state_file.read_text(encoding="utf-8")).get("workers") or {}

    def _r4_disk_holders(self, scope: str = COMMISSIONS) -> list[tuple[str, str]]:
        """(task, agent) of every active on-disk lease whose snapshot can write scope."""
        holders = []
        for worker in self._r4_disk_workers().values():
            if worker.get("status") not in ACTIVE_WORKER_STATUSES:
                continue
            task = ((worker.get("request_snapshot") or {}).get("metadata") or {}).get("task") or {}
            if any(scopes_overlap(scope, item) for item in task.get("write_scopes") or []):
                holders.append((worker.get("task_id"), worker.get("agent_id")))
        return holders

    def _r4_reload_and_save(self, cfg: dict) -> dict:
        state = runtime_repo.load_runtime_state(cfg)
        runtime_repo.save_runtime_state(cfg, state)
        return state

    def _r4_third_card(self, task_id: str, status: str, scopes, **extra) -> None:
        board = self.read_board()
        board["tasks"].append(
            {
                "id": task_id, "title": task_id, "phase": "UX v5", "owner": "Claude", "reviewer": "Codex",
                "status": status, "depends_on": [], "artifacts": [], "acceptance": [task_id],
                "write_scopes": scopes, "last_update": "2026-12-27T01:00:00Z",
                "candidate_lifecycle_version": 1, "task_class": "implementation", "mutates_canonical": True,
                **extra,
            }
        )
        self.write_board(board)

    def test_r4_finding1_same_event_from_two_loads_delivers_once(self) -> None:
        cfg = self._configure_board_for_r3()
        self.assertTrue(self.transfer(transfer_id="r4-f1").ok)
        with self._r4_delivery() as delivered:
            seed = runtime_repo.load_runtime_state(cfg)
            runtime.dispatch_ready_tasks(cfg, seed, {"providers": {}})
            first, second = runtime_repo.load_runtime_state(cfg), runtime_repo.load_runtime_state(cfg)
            runtime.process_queue(cfg, first, {"providers": {}})
            runtime.process_queue(cfg, second, {"providers": {}})
            self.assertEqual([d[0] for d in delivered].count("UX5-BONUS"), 1, delivered)
            self.assertEqual([d[0] for d in delivered].count("UX5-ATTRIBUTION"), 1, delivered)
            # The late state adopts the running attempt instead of losing track of it.
            bonus = [w for w in second["workers"].values() if w.get("task_id") == "UX5-BONUS"]
            self.assertEqual(len(bonus), 1)
            runtime_repo.save_runtime_state(cfg, second)
            self.assertEqual(self._r4_disk_holders(), [("UX5-BONUS", "codex2")])

            # A settled event is not replayed by a state that still lists it as queued.
            stale = runtime_repo.load_runtime_state(cfg)
            done = runtime_repo.load_runtime_state(cfg)
            for record in stale["queue"]["events"].values():
                record["status"] = "queued"
            stale["workers"].clear()
            for worker in done["workers"].values():
                worker.update(status="completed", last_event_at="2026-12-28T09:00:00Z")
            runtime.reconcile_queue_records(cfg, done)
            runtime_repo.save_runtime_state(cfg, done)
            self._r4_reload_and_save(cfg)
            before = len(delivered)
            runtime.process_queue(cfg, stale, {"providers": {}})
            self.assertEqual(len(delivered), before, delivered)

    def test_r4_finding1_reassigned_wakeups_deliver_only_to_the_current_seat(self) -> None:
        cfg = self._configure_board_for_r3()
        cfg["events"]["enqueue_runtime_events"] = True
        self.assertTrue(self.transfer(transfer_id="r4-f1-seat").ok)
        state = runtime_repo.load_runtime_state(cfg)
        with mock.patch.dict(os.environ, {"ORCH_STATUS_ROOT": str(self.root)}, clear=False):
            watch_events.run_scan(cfg, state, replay=False)
            for owner in ("Claude", "Codex2"):
                res = run_task_board_command(
                    cfg, "assign", ["UX5-BONUS", owner, "Codex"], environ={"AI_NAME": "Supervisor"}
                )
                self.assertTrue(res.ok, res.error)
                watch_events.run_scan(cfg, state, replay=False)
        state = runtime_repo.load_runtime_state(cfg)
        self.assertEqual(len(state["queue"]["events"]), 2)
        with self._r4_delivery() as delivered:
            runtime.process_queue(cfg, state, {"providers": {}})
        self.assertEqual([(d[0], d[1]) for d in delivered], [("UX5-BONUS", "codex2")])
        self.assertEqual(self._r4_disk_holders(), [("UX5-BONUS", "codex2")])

    def test_r4_finding1_second_writer_waits_and_due_retry_still_runs(self) -> None:
        cfg = self._configure_board_for_r3()
        cfg["ready_dispatcher"] = {"max_tasks_per_agent": 2}
        with self._r4_delivery() as delivered:
            state, blind = runtime_repo.load_runtime_state(cfg), runtime_repo.load_runtime_state(cfg)
            ok, run_id, _ = self._r4_start(cfg, state, self._r4_request("UX5-BONUS", "codex2"))
            self.assertTrue(ok, run_id)
            # Same card, other state that never saw the lease: refused, but retryable.
            ok, outcome, _ = self._r4_start(cfg, blind, self._r4_request("UX5-BONUS", "codex2"))
            self.assertFalse(ok)
            self.assertTrue(str(outcome).startswith("resource_admission:"), outcome)
            self.assertEqual(len(delivered), 1)
            # The attempt's own backoff retry is not a second writer.
            worker = state["workers"][run_id]
            worker.update(status="retry_backoff", next_retry_at="2020-01-01T00:00:00Z", retry_count=1)
            runtime_repo.save_runtime_state(cfg, state)
            late, now = runtime_repo.load_runtime_state(cfg), datetime.now(timezone.utc)
            self.assertTrue(runtime.retry_due_workers(cfg, state, {"providers": {}}, now))
            self.assertEqual(worker["status"], "retried")
            self.assertEqual(len(delivered), 2)
            runtime_repo.save_runtime_state(cfg, state)
            # A copy loaded before that retry neither repeats it nor revives the finished attempt.
            runtime.retry_due_workers(cfg, late, {"providers": {}}, now)
            runtime_repo.save_runtime_state(cfg, late)
            self.assertEqual(len(delivered), 2)
            self.assertEqual(self._r4_disk_workers()[run_id]["status"], "retried")

    def test_r4_finding1_reassigned_card_waits_for_the_previous_writer(self) -> None:
        cfg = self._configure_board_for_r3()
        self.assertTrue(self.transfer(transfer_id="r4-f1-wait").ok)

        def dispatch(state: dict) -> None:
            runtime.dispatch_ready_tasks(cfg, state, {"providers": {}})
            runtime.process_queue(cfg, state, {"providers": {}})
            runtime_repo.save_runtime_state(cfg, state)

        with self._r4_delivery():
            dispatch(runtime_repo.load_runtime_state(cfg))
            res = run_task_board_command(
                cfg, "assign", ["UX5-BONUS", "Claude", "Codex"], environ={"AI_NAME": "Supervisor"}
            )
            self.assertTrue(res.ok, res.error)
            state = runtime_repo.load_runtime_state(cfg)
            dispatch(state)
            self.assertEqual(self._r4_disk_holders(), [("UX5-BONUS", "codex2")])
            # The queued work is kept and reaches the new seat once the old attempt has ended.
            for worker in state["workers"].values():
                if worker["task_id"] == "UX5-BONUS":
                    worker["status"] = "superseded"
            for record in state["queue"]["events"].values():
                record.pop("next_retry_at", None)
            dispatch(state)
            self.assertEqual(self._r4_disk_holders(), [("UX5-BONUS", "claude")])

    def test_r4_finding2_every_saver_preserves_leases_it_never_loaded(self) -> None:
        cfg = self._configure_board_for_r3()
        seeded = runtime_repo.load_runtime_state(cfg)
        seeded["provider_pauses"] = {"lane:claude": {"scope": "lane", "lane_id": "claude", "kind": "auth"}}
        runtime_repo.save_runtime_state(cfg, seeded)
        spec = importlib.util.spec_from_file_location("r4_provider_pause", TOOL_ROOT / "bin" / "provider-pause.py")
        provider_pause = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(provider_pause)

        fresh, stale = runtime_repo.load_runtime_state(cfg), runtime_repo.load_runtime_state(cfg)
        with self._r4_delivery():
            ok, run_id, _ = self._r4_start(cfg, fresh, self._r4_request("UX5-ATTRIBUTION", "claude2"))
        self.assertTrue(ok, run_id)
        self.assertFalse(self.transfer(transfer_id="r4-f2-before").ok)
        self.assertEqual(provider_pause.command_clear(cfg, stale, {"providers": {}}, "claude"), 0)
        disk = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertEqual(disk["provider_pauses"], {}, "the legitimate clear must still land")
        self.assertIn(run_id, disk["workers"])
        self.assertFalse(self.transfer(transfer_id="r4-f2-after").ok)

        # A document built without loading cannot drop a running process either.
        disk["workers"][run_id]["pid"] = os.getpid()
        self.write_runtime_state(disk)
        runtime_repo.save_runtime_state(cfg, {"workers": {}, "queue": {"events": {}}})
        self.assertIn(run_id, self._r4_disk_workers())
        disk["workers"][run_id]["pid"] = None
        self.write_runtime_state(disk)

        # An unchanged older copy does not roll a newer record back, and a real change still lands.
        older = runtime_repo.load_runtime_state(cfg)
        newer = runtime_repo.load_runtime_state(cfg)
        newer["workers"][run_id]["session_id"] = "fresh-session"
        runtime_repo.save_runtime_state(cfg, newer)
        runtime_repo.save_runtime_state(cfg, older)
        self.assertEqual(self._r4_disk_workers()[run_id]["session_id"], "fresh-session")

        # Deliberate settlement by the state that owns the record is honoured, then saves go idle.
        owner = runtime_repo.load_runtime_state(cfg)
        owner["workers"][run_id].update(status="completed", last_event_at="2026-12-28T09:00:00Z")
        runtime_repo.save_runtime_state(cfg, owner)
        self._r4_reload_and_save(cfg)
        self.assertEqual(self._r4_disk_workers(), {})
        idle = runtime_repo.load_runtime_state(cfg)
        runtime_repo.save_runtime_state(cfg, idle)
        stamp = self.state_file.stat().st_mtime_ns
        runtime_repo.save_runtime_state(cfg, idle)
        self.assertEqual(self.state_file.stat().st_mtime_ns, stamp, "idle save must not rewrite")

    def _r4_unknown_delivery(self, cfg: dict) -> str:
        """Deliver A, then fail to record it: only the write-ahead lease is on disk."""
        import common as common_mod

        worktree, _ = self.make_git_worktree()
        real_write = common_mod.atomic_write_text
        launched = {"done": False}

        def deliver(req):
            launched["done"] = True
            return DeliveryResult(True, "codex", req.agent_id, req.agent_id, True, False, run_id="run-r4-lost")

        def failing_write(path, content, *args, **kwargs):
            if launched["done"] and Path(path).resolve() == self.state_file.resolve():
                raise OSError(errno.ENOSPC, "no space left on device")
            return real_write(path, content, *args, **kwargs)

        with (
            self._r4_delivery(worktree, deliver),
            mock.patch.object(common_mod, "atomic_write_text", side_effect=failing_write),
            self.assertRaises(OSError),
        ):
            self._r4_start(
                cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-ATTRIBUTION", "claude2")
            )
        leases = self._r4_disk_workers()
        self.assertEqual(len(leases), 1)
        return next(iter(leases))

    def test_r4_finding3_unknown_delivery_survives_poll_and_shutdown(self) -> None:
        cfg = self._configure_board_for_r3()
        lease_id = self._r4_unknown_delivery(cfg)
        self.assertFalse(self.transfer(transfer_id="r4-f3-0").ok)
        for _ in range(2):
            state = runtime_repo.load_runtime_state(cfg)
            runtime.poll_workers(cfg, state, {"providers": {}})
            runtime_repo.save_runtime_state(cfg, state)
            self.assertIn(self._r4_disk_workers()[lease_id]["status"], ACTIVE_WORKER_STATUSES)
            self.assertFalse(self.transfer(transfer_id="r4-f3-poll").ok)
        self.assertTrue(runtime.mark_supervisor_stopped(cfg, reason="test stop"))
        self.assertIn(self._r4_disk_workers()[lease_id]["status"], ACTIVE_WORKER_STATUSES)
        self.assertFalse(self.transfer(transfer_id="r4-f3-stop").ok)
        # Neither the same card nor a second writer starts while the delivery is unknown.
        with self._r4_delivery() as delivered:
            state = runtime_repo.load_runtime_state(cfg)
            runtime.dispatch_ready_tasks(cfg, state, {"providers": {}})
            runtime.process_queue(cfg, state, {"providers": {}})
        self.assertNotIn("UX5-ATTRIBUTION", [d[0] for d in delivered])

    def test_r4_finding3_unknown_delivery_released_by_committed_receipt(self) -> None:
        cfg = self._configure_board_for_r3()
        lease_id = self._r4_unknown_delivery(cfg)
        # The lost attempt commits its own outcome under the run id the adapter gave it.
        blocked = run_task_board_command(
            cfg, "blocker", ["UX5-ATTRIBUTION", "Waiting for scope", "Claude"],
            environ={"AI_NAME": "Claude2", "ORCH_RUN_ID": "run-r4-lost", "ORCH_DISPATCH_AGENT": "Claude2"},
        )
        self.assertTrue(blocked.ok, blocked.error)
        state = runtime_repo.load_runtime_state(cfg)
        self.assertTrue(runtime.poll_workers(cfg, state, {"providers": {}}))
        self.assertEqual(state["workers"][lease_id]["status"], "completed")
        res = self.transfer(transfer_id="r4-f3-released")
        self.assertTrue(res.ok, res.error)

    def test_r4_finding3_running_process_of_unknown_delivery_is_tracked_again(self) -> None:
        cfg = self._configure_board_for_r3()
        lease_id = self._r4_unknown_delivery(cfg)
        env = {
            **os.environ,
            "ORCH_RUN_ID": "run-r4-lost",
            "ORCH_DISPATCH_TASK_ID": "UX5-ATTRIBUTION",
            "ORCH_DISPATCH_AGENT": "Claude2",
        }
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], env=env)
        try:
            deadline = time.time() + 10
            while b"run-r4-lost" not in Path(f"/proc/{proc.pid}/environ").read_bytes() and time.time() < deadline:
                time.sleep(0.05)
            state = runtime_repo.load_runtime_state(cfg)
            runtime.poll_workers(cfg, state, {"providers": {}})
            self.assertNotIn(lease_id, state["workers"])
            self.assertEqual(state["workers"]["run-r4-lost"]["pid"], proc.pid)
            self.assertEqual(state["workers"]["run-r4-lost"]["status"], "running")
            self.assertEqual(set(self._r4_disk_workers()), {"run-r4-lost"})
            self.assertFalse(self.transfer(transfer_id="r4-f3-adopted").ok)
        finally:
            proc.kill()
            proc.wait(timeout=10)

    def test_r4_finding4_reaped_inbox_delivery_blocks_until_receipt(self) -> None:
        from adapters.file_inbox import FileInboxAdapter

        for path in ("reload", "poll", "stop"):
            with self.subTest(path=path):
                self.write_board(self.initial_board)
                self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
                cfg = self._configure_board_for_r3()
                worktree = self.root / f"wt-{path}"
                self.make_git_worktree(worktree.name)
                with self._r4_delivery(worktree, FileInboxAdapter(config=cfg, provider_capabilities={}).deliver):
                    state = runtime_repo.load_runtime_state(cfg)
                    ok, run_id, _ = self._r4_start(
                        cfg, state, self._r4_request("UX5-ATTRIBUTION", "claude2"),
                        queue_event_id="evt-gone" if path == "poll" else None,
                    )
                self.assertTrue(ok, run_id)
                self.assertEqual(state["workers"][run_id]["status"], "manual_pending")
                payload = Path(state["workers"][run_id]["payload_path"])
                self.assertFalse(self.transfer(transfer_id=f"r4-f4-{path}-0").ok)
                if path == "reload":
                    self._r4_reload_and_save(cfg)
                elif path == "poll":
                    runtime.poll_workers(cfg, state, {"providers": {}})
                    runtime_repo.save_runtime_state(cfg, state)
                else:
                    state["workers"][run_id]["queue_event_id"] = "evt-live"
                    runtime_repo.save_runtime_state(cfg, state)
                    self.event_queue_file.write_text(
                        json.dumps({"event_id": "evt-live", "task_id": "OTHER"}) + "\n", encoding="utf-8"
                    )
                    runtime.mark_supervisor_stopped(cfg, reason="test stop")
                    self.event_queue_file.write_text("", encoding="utf-8")
                self._r4_reload_and_save(cfg)
                self.assertTrue(payload.exists())
                self.assertNotIn(run_id, self._r4_disk_workers())
                blocked = self.transfer(transfer_id=f"r4-f4-{path}-1")
                self.assertFalse(blocked.ok, "an outstanding inbox payload still carries the old scopes")
                receipt = run_task_board_command(
                    cfg, "blocker", ["UX5-ATTRIBUTION", "Inbox item closed", "Claude"],
                    environ={"AI_NAME": "Claude2", "ORCH_RUN_ID": run_id},
                )
                self.assertTrue(receipt.ok, receipt.error)
                res = self.transfer(transfer_id=f"r4-f4-{path}-2")
                self.assertTrue(res.ok, res.error)

    def test_r4_finding4_history_trim_keeps_live_pid_and_unconsumed_result(self) -> None:
        self._r4_third_card("UX5-C-TRIM", "done", list(COMMISSIONS_SCOPES))
        workers = {
            "w-c-live": {
                "run_id": "w-c-live", "task_id": "UX5-C-TRIM", "status": "completed", "pid": os.getpid(),
                "last_event_at": "2026-01-01T00:00:00Z",
                "request_snapshot": {"metadata": {"task": {"id": "UX5-C-TRIM", "write_scopes": list(COMMISSIONS_SCOPES)}}},
            },
            "w-a-lost": {
                "run_id": "w-a-lost", "task_id": "UX5-ATTRIBUTION", "status": "completed", "mode": "codex",
                "last_event_at": "2026-01-01T00:00:00Z", "result_path": str(self.root / "gone.json"),
            },
        }
        # The tick's port, and the bare domain function followed only by a save.
        for name, trim in (
            ("tick", runtime.supervisor_tick_ports().trim_worker_history),
            ("domain", runtime.trim_worker_history),
        ):
            with self.subTest(trim=name):
                self.write_runtime_state({"workers": workers})
                self.assertFalse(self.transfer(transfer_id=f"r4-f4-{name}-0").ok)
                state = runtime_repo.load_runtime_state(self.config)
                state["workers"]["w-a-lost"] = dict(workers["w-a-lost"])
                for i in range(200):
                    state["workers"][f"w-new-{i}"] = {
                        "run_id": f"w-new-{i}", "task_id": "OTHER", "status": "completed",
                        "last_event_at": f"2026-12-01T00:{i // 60:02d}:{i % 60:02d}Z",
                    }
                trim(state, 200)
                runtime_repo.save_runtime_state(self.config, state)
                self.assertIn("w-c-live", self._r4_disk_workers())
                evidence = json.loads(self.state_file.read_text(encoding="utf-8"))["maintenance"]["pruned_worker_evidence"]
                self.assertIn("w-a-lost", evidence)
                self.assertFalse(self.transfer(transfer_id=f"r4-f4-{name}-1").ok)
                self._r4_reload_and_save(self.config)
                blocked = self.transfer(transfer_id=f"r4-f4-{name}-2")
                self.assertFalse(blocked.ok)

    def test_r4_finding5_unscoped_writer_is_not_delivered(self) -> None:
        for scopes in ([], None):
            with self.subTest(scopes=scopes):
                self.write_board(self.initial_board)
                self.event_queue_file.write_text("", encoding="utf-8")
                self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
                cfg = self._configure_board_for_r3()
                self._r4_third_card("UX5-C-OPEN", "backlog", scopes)
                self._r4_third_card(
                    "UX5-RO", "backlog", [], owner="Codex", reviewer="Claude",
                    task_class="report", mutates_canonical=False,
                )
                res = self.transfer(transfer_id=f"r4-f5-{scopes}")
                self.assertTrue(res.ok, res.error)
                with self._r4_delivery() as delivered:
                    state = runtime_repo.load_runtime_state(cfg)
                    runtime.dispatch_ready_tasks(cfg, state, {"providers": {}})
                    runtime.process_queue(cfg, state, {"providers": {}})
                    self.assertEqual({d[0] for d in delivered}, {"UX5-ATTRIBUTION", "UX5-BONUS", "UX5-RO"})
                    # A request that bypasses the scheduler is refused at the delivery end too.
                    ok, outcome, _ = self._r4_start(
                        cfg, {"workers": {}, "queue": {"events": {}}}, self._r4_request("UX5-C-OPEN", "claude")
                    )
                    self.assertFalse(ok)
                    self.assertEqual(outcome, "dispatch_write_scope_missing")
                logs = [e for e in self.read_logs() if e.get("type") == "dispatch_blocked_missing_write_scope"]
                self.assertTrue(any(e.get("task_id") == "UX5-C-OPEN" for e in logs))

    def test_r4_finding6_consumed_receipt_matches_result_file(self) -> None:
        cfg = self._configure_board_for_r3()
        worktree, _ = self.make_git_worktree()
        result_path = self.root / "result.json"
        reported = {
            "outcome": "blocked", "summary": "Waiting for scope", "task_status_written": None,
            "blocker": "Waiting for scope", "verification": None,
        }
        result_path.write_text(json.dumps(reported), encoding="utf-8")

        def deliver(req):
            return DeliveryResult(
                True, "codex", req.agent_id, req.agent_id, True, False, run_id="run-r4-f6",
                metadata={"result_path": str(result_path)},
            )

        with self._r4_delivery(worktree, deliver):
            state = runtime_repo.load_runtime_state(cfg)
            ok, run_id, _ = self._r4_start(cfg, state, self._r4_request("UX5-BONUS", "codex2"))
        self.assertTrue(ok, run_id)
        unconsumed = deepcopy(json.loads(self.state_file.read_text(encoding="utf-8")))
        res = run_task_board_command(
            cfg, "blocker", ["UX5-BONUS", "Waiting for scope", "Claude"],
            environ={"AI_NAME": "Codex2", "ORCH_RUN_ID": run_id, "ORCH_DISPATCH_AGENT": "Codex2"},
        )
        self.assertTrue(res.ok, res.error)
        runtime.poll_workers(cfg, state, {"providers": {}})
        worker = state["workers"][run_id]
        self.assertEqual(worker["status"], "completed")
        self.assertEqual(
            worker["consumed_result_id"], outcome_id(run_id, self.read_task("UX5-BONUS")["worker_outcomes"][run_id])
        )
        board_bytes, consumed_state = self.status_file.read_bytes(), self.state_file.read_bytes()
        for reload_first in (False, True):
            with self.subTest(reload_first=reload_first):
                self.status_file.write_bytes(board_bytes)
                self.state_file.write_bytes(consumed_state)
                if reload_first:
                    self._r4_reload_and_save(cfg)
                    self.assertEqual(self._r4_disk_workers(), {})
                # A result rewritten after consumption is a different deliverable.
                result_path.write_text(json.dumps({**reported, "summary": "Changed later"}), encoding="utf-8")
                self.assertFalse(self.transfer(transfer_id=f"r4-f6-changed-{reload_first}").ok)
                result_path.write_text(json.dumps(reported), encoding="utf-8")
                ok_res = self.transfer(transfer_id=f"r4-f6-ok-{reload_first}")
                self.assertTrue(ok_res.ok, ok_res.error)
        # The same file without any consumption stays refused.
        self.status_file.write_bytes(board_bytes)
        unconsumed["workers"][run_id]["status"] = "completed"
        self.write_runtime_state(unconsumed)
        self.assertFalse(self.transfer(transfer_id="r4-f6-unconsumed").ok)

    def _r4_crash_mid_audit(self, transfer_id: str, reason: str, stop_at: bytes) -> None:
        """Commit the board, write the audit line up to stop_at's first byte, and die."""
        src_v, tgt_v = self.versions()
        script = (
            "import os, sys\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "from control_plane.usecases import task_board_commands as t\n"
            "log = os.path.realpath(sys.argv[4]); stop = bytes.fromhex(sys.argv[5]); fds = set()\n"
            "real_open, real_write = os.open, os.write\n"
            "def spy_open(path, *a, **k):\n"
            "    fd = real_open(path, *a, **k)\n"
            "    if os.path.realpath(path) == log: fds.add(fd)\n"
            "    return fd\n"
            "def spy_write(fd, data):\n"
            "    if fd in fds:\n"
            "        real_write(fd, bytes(data)[: bytes(data).index(stop) + 1]); os._exit(76)\n"
            "    return real_write(fd, data)\n"
            "os.open, os.write = spy_open, spy_write\n"
            "mod = t._load_task_board_module(Path(sys.argv[2]), Path(sys.argv[3]))\n"
            "mod.execute_command('transfer-write-scope', ['UX5-ATTRIBUTION', 'UX5-BONUS', sys.argv[6]])\n"
        )
        env = {
            **os.environ,
            "AI_STATUS_ROOT": str(self.root), "ORCH_STATUS_ROOT": str(self.root),
            "ORCH_STATE_FILE": str(self.state_file), "ORCH_APPROVAL_QUEUE_FILE": str(self.approval_file),
            "ORCH_EVENT_QUEUE_FILE": str(self.event_queue_file), "AI_NAME": "Supervisor",
            TRANSFER_PAYLOAD_ENV: json.dumps(
                {
                    "scopes": COMMISSIONS_SCOPES, "expected_source_version": src_v,
                    "expected_target_version": tgt_v, "transfer_id": transfer_id,
                }
            ),
        }
        proc = subprocess.run(
            [sys.executable, "-c", script, str(TOOL_ROOT), str(self.root), str(AI_STATUS_SCRIPT),
             str(self.log_file), stop_at.hex(), reason],
            env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 76, proc.stderr)
        self.assertIn(self.COMMISSIONS, self.read_task("UX5-BONUS")["write_scopes"])

    def test_r4_finding7_torn_utf8_audit_tail_is_repaired(self) -> None:
        import common as common_mod

        first_byte = "移".encode("utf-8")[:1]
        # (existing log, what another writer does before the next board command)
        intact = json.dumps({"ts": "2026-12-28T00:00:00Z", "agent": "Codex", "type": "note", "message": "保留"}, ensure_ascii=False)
        for name, existing, glued in (
            ("empty", "", False),
            ("after-record", intact + "\n", False),
            ("record-without-newline", intact, False),
            ("glued-append", intact + "\n", True),
        ):
            with self.subTest(name=name):
                self.write_board(self.initial_board)
                self.log_file.write_text(existing, encoding="utf-8")
                self._r4_crash_mid_audit(f"torn-{name}", "移交授權", first_byte)
                self.assertTrue((self.root / PENDING_AUDIT_SIDECAR_NAME).exists())
                with self.assertRaises(UnicodeDecodeError):
                    self.log_file.read_text(encoding="utf-8")
                if glued:
                    common_mod.write_activity_log(self.config, {"type": "tick", "message": "同時寫入"})
                sync = run_task_board_command(self.config, "sync", [], environ={"AI_NAME": "Supervisor"})
                self.assertTrue(sync.ok, sync.error)
                note = run_task_board_command(
                    self.config, "note", ["UX5-BONUS", "after repair"], environ={"AI_NAME": "Supervisor"}
                )
                self.assertTrue(note.ok, note.error)
                logs = self.read_logs()  # every line must be valid JSON
                self.assertEqual([e.get("transfer_id") for e in logs].count(f"torn-{name}"), 1)
                self.assertEqual([e.get("message") for e in logs].count("保留"), 1 if existing else 0)
                self.assertEqual([e.get("message") for e in logs].count("同時寫入"), 1 if glued else 0)
                self.assertFalse(self.transfer(transfer_id=f"torn-{name}").ok)
                self.assertEqual([e.get("transfer_id") for e in self.read_logs()].count(f"torn-{name}"), 1)

    def test_r4_finding8_replay_rejected_across_both_archives(self) -> None:
        import common as common_mod

        cfg = deepcopy(self.config)
        cfg["supervisor"]["task_keep_count"] = 0
        (self.root / ".orchestrator" / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        for task_id, scopes in (("X", ["xx/", "xx2/"]), ("Y", ["yy/"])):
            self._r4_third_card(task_id, "backlog", scopes)
        self.assertTrue(self.transfer(transfer_id="重複-1").ok)
        board = self.read_board()
        for task in board["tasks"][:2]:
            task["status"] = "done"
        self.write_board(board)
        sync = run_task_board_command(cfg, "sync", [], environ={"AI_NAME": "Supervisor"})
        self.assertTrue(sync.ok, sync.error)
        self.assertEqual({t["id"] for t in self.read_board()["tasks"]}, {"X", "Y"})
        common_mod.write_activity_log(cfg, {"type": "tick", "message": "one"})
        with (
            mock.patch.object(common_mod, "ACTIVITY_LOG_MAX_BYTES", 1),
            mock.patch.object(common_mod, "ACTIVITY_LOG_KEEP_LINES", 1),
        ):
            common_mod.write_activity_log(cfg, {"type": "tick", "message": "two"})
        self.assertNotIn("重複-1", self.log_file.read_text(encoding="utf-8"))
        task_archive = self.root / "ai-task-archive.jsonl"
        gz_files = list((self.root / "ai-activity-log-archive").glob("*.gz"))
        self.assertEqual(len(gz_files), 1)
        gz_bytes, archive_bytes = gz_files[0].read_bytes(), task_archive.read_bytes()

        def reuse(transfer_id: str):
            return self.transfer(
                source_id="X", target_id="Y", scopes=["xx/"], transfer_id=transfer_id, reason="Reuse id"
            )

        before = self.status_file.read_bytes()
        for name in ("both", "task-archive-only", "activity-archive-only", "unreadable-archive"):
            with self.subTest(name=name):
                gz_files[0].write_bytes(gz_bytes)
                task_archive.write_bytes(archive_bytes)
                if name == "task-archive-only":
                    gz_files[0].unlink()
                elif name == "activity-archive-only":
                    task_archive.unlink()
                elif name == "unreadable-archive":
                    task_archive.unlink()
                    gz_files[0].write_bytes(gz_bytes[: len(gz_bytes) // 2])
                self.assertFalse(reuse("重複-1").ok)
                self.assertEqual(self.status_file.read_bytes(), before)
        gz_files[0].write_bytes(gz_bytes)
        res = reuse("fresh-id")
        self.assertTrue(res.ok, res.error)

    def test_r4_absent_mutates_canonical_follows_the_board_default(self) -> None:
        # The live cards omit the key; every reader treats absent as canonical. An explicit null stays unknown.
        board = deepcopy(self.initial_board)
        for task in board["tasks"]:
            task.pop("mutates_canonical")
        self.write_board(board)
        res = self.transfer(transfer_id="r4-default")
        self.assertTrue(res.ok, res.error)
        for patch in ({"mutates_canonical": None}, {"task_class": "mystery"}):
            broken = deepcopy(board)
            broken["tasks"][1].update(patch)
            self.write_board(broken)
            self.assertFalse(self.transfer(transfer_id="r4-default-unknown").ok)

    # -- Round 5 -----------------------------------------------------------

    def _r5_dispatch(self, cfg: dict, state: dict, limit: int = 4) -> None:
        cfg["ready_dispatcher"] = {**cfg.get("ready_dispatcher", {}), "max_dispatches_per_tick": limit}
        runtime.dispatch_ready_tasks(cfg, state, {"providers": {}})
        runtime.process_queue(cfg, state, {"providers": {}})
        runtime_repo.save_runtime_state(cfg, state)

    def _r5_tick(self, cfg: dict, state: dict | None = None) -> dict:
        """The phases of a supervisor tick, in its order, without the dispatch of new work."""
        state = runtime_repo.load_runtime_state(cfg) if state is None else state
        providers = {"providers": {}}

        def settle() -> None:
            runtime.poll_workers(cfg, state, providers)
            runtime.reconcile_queue_records(cfg, state)
            runtime_repo.save_runtime_state(cfg, state)

        settle()
        # What is due starts only once the ends are on file, and as the lease and pauses there allow by then.
        runner = SupervisorTickRunner(runtime.supervisor_tick_ports())
        runner._remember_shared(state)

        def intake_paused() -> bool:
            return runner._intake_paused(cfg, state)

        if not intake_paused() and runtime.relaunch_due_workers(cfg, state, providers, intake_paused=intake_paused):
            runtime_repo.save_runtime_state(cfg, state)
            settle()  # What was just started is polled once more before the tick ends.
        return state

    def _r5_command(self, cfg: dict, command: str, args: list[str], **environ: str) -> None:
        res = run_task_board_command(cfg, command, args, environ={"AI_NAME": "Supervisor", **environ})
        self.assertTrue(res.ok, res.error)

    def _r5_inbox(self, cfg: dict):
        from adapters.file_inbox import FileInboxAdapter

        worktree, _ = self.make_git_worktree()
        return self._r4_delivery(worktree, FileInboxAdapter(config=cfg, provider_capabilities={}).deliver)

    def test_r5_finding1_superseded_inbox_payload_holds_its_scope_until_receipt(self) -> None:
        cfg = self._configure_board_for_r3()
        with self._r5_inbox(cfg) as delivered:
            state = runtime_repo.load_runtime_state(cfg)
            self._r5_dispatch(cfg, state, limit=1)
            self.assertEqual([d[:2] for d in delivered], [("UX5-ATTRIBUTION", "claude2")])
            run_id, worker = next(iter(state["workers"].items()))
            self.assertEqual(worker["status"], "manual_pending")
            self.assertFalse(self.transfer(transfer_id="r5-f1-0").ok)

            self._r5_command(cfg, "assign", ["UX5-ATTRIBUTION", "Codex", "Claude"])
            state = self._r5_tick(cfg)
            self.assertTrue(Path(worker["payload_path"]).exists())
            for _ in range(2):  # superseded worker first, pruned evidence after the reload
                blocked = self.transfer(transfer_id="r5-f1-1")
                self.assertFalse(blocked.ok, "the old payload can still be acted on")
                self.assertIn(run_id, blocked.error)
                self._r4_reload_and_save(cfg)
            for _ in range(2):  # The new seat waits too; the unrelated card does not.
                self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
                self.assertEqual([d[0] for d in delivered[1:]], ["UX5-BONUS"])
            notes = [e for e in self.read_logs() if e.get("type") == "dispatch_blocked_unsettled_delivery"]
            self.assertEqual([e["worker_run_id"] for e in notes], [run_id])

            # Another run closing the card is not the end of this delivery.
            with self._r9_run(cfg, "other-run"):
                self._r5_command(
                    cfg, "blocker", ["UX5-ATTRIBUTION", "Other run", "Claude"], AI_NAME="Codex", ORCH_RUN_ID="other-run"
                )
            self._r5_tick(cfg)
            self.assertFalse(self.transfer(transfer_id="r5-f1-2").ok)
            self._r5_command(
                cfg, "blocker", ["UX5-ATTRIBUTION", "Inbox item closed", "Claude"], AI_NAME="Codex", ORCH_RUN_ID=run_id
            )
            bonus_run = next(r for r, w in self._r4_disk_workers().items() if w["task_id"] == "UX5-BONUS")
            self._r5_command(
                cfg, "blocker", ["UX5-BONUS", "Inbox item closed", "Claude"], AI_NAME="Codex2", ORCH_RUN_ID=bonus_run
            )
            self._r5_tick(cfg)
            self._r4_reload_and_save(cfg)
            res = self.transfer(transfer_id="r5-f1-3")
            self.assertTrue(res.ok, res.error)

    def test_r5_finding1_pruned_inbox_delivery_blocks_a_second_seat(self) -> None:
        cfg = self._configure_board_for_r3()
        self.assertTrue(self.transfer(transfer_id="r5-f1-prune").ok)
        with self._r5_inbox(cfg) as delivered:
            state = runtime_repo.load_runtime_state(cfg)
            ok, run_id, _ = self._r4_start(cfg, state, self._r4_request("UX5-BONUS", "codex2"))
            self.assertTrue(ok, run_id)
            runtime_repo.save_runtime_state(cfg, state)
            self._r5_command(cfg, "assign", ["UX5-BONUS", "Claude", "Codex"])
            self._r4_reload_and_save(cfg)
            evidence = json.loads(self.state_file.read_text(encoding="utf-8"))["maintenance"]["pruned_worker_evidence"]
            self.assertIn(run_id, evidence)
            state = runtime_repo.load_runtime_state(cfg)
            self._r5_dispatch(cfg, state)
            self.assertEqual([d[1] for d in delivered if d[0] == "UX5-BONUS"], ["codex2"])
            # A state that never loaded the evidence and a direct request are refused at the delivery end.
            ok, outcome, _ = self._r4_start(
                cfg, {"workers": {}, "queue": {"events": {}}}, self._r4_request("UX5-BONUS", "claude")
            )
            self.assertEqual((ok, outcome), (False, "resource_admission:delivery_unsettled"))

            self._r5_command(
                cfg, "blocker", ["UX5-BONUS", "Inbox item closed", "Codex"], AI_NAME="Claude", ORCH_RUN_ID=run_id
            )
            self._r5_command(cfg, "start", ["UX5-BONUS", "Continue on the new seat"], AI_NAME="Claude")
            self._r5_dispatch(cfg, self._r5_tick(cfg))
            self.assertEqual([d[1] for d in delivered if d[0] == "UX5-BONUS"], ["codex2", "claude"])

    def _r5_suspended(self, cfg: dict) -> dict:
        """A stopped Claude attempt on A whose approval has just been allowed."""
        cfg["providers"] = {"claude": {"runtime": {"cli": "claude"}}}
        request = self._r4_request(
            "UX5-ATTRIBUTION", "claude2", dispatch_role="owner", dispatch_agent="Claude2",
            dispatch_task_id="UX5-ATTRIBUTION",
        )
        self.write_runtime_state({"workers": {"run-a": {
            "run_id": "run-a", "task_id": "UX5-ATTRIBUTION", "provider": "claude", "agent_id": "claude2",
            "session_id": "session-1", "status": "suspended_approval", "pid": None, "mode": "claude_cli",
            "deferred_action": "approval-1", "last_event_at": "2026-12-28T01:00:00Z",
            "request_snapshot": runtime.request_snapshot(request),
        }}, "pending_handoff_keys": [], "queue": {"events": {}}})
        self.write_approval_queue({"version": 1, "pending": [], "history": [{
            "approval_id": "approval-1", "worker_run_id": "run-a", "task_id": "UX5-ATTRIBUTION",
            "decision": "allow", "status": "approved",
        }]})
        return cfg

    @contextmanager
    def _r5_resume(self, during=None, pid: int | None = None):
        spawned: list[list[str]] = []

        def spawn(command, **_kwargs):
            spawned.append(command)
            if during is not None:
                during()
            return mock.Mock(), None

        with (
            mock.patch.object(runtime, "command_exists", return_value="/usr/bin/claude"),
            mock.patch.object(runtime, "spawn_background_process", side_effect=spawn),
            mock.patch.object(runtime, "background_process_pid", return_value=pid or os.getpid()),
            mock.patch.object(runtime, "apply_worker_unit_env", return_value="unit.service"),
        ):
            yield spawned

    def test_r5_finding2_old_approval_cannot_revive_the_previous_writer(self) -> None:
        cfg = self._r5_suspended(self._configure_board_for_r3())
        late = runtime_repo.load_runtime_state(cfg)
        self.assertFalse(self.transfer(transfer_id="r5-f2-0").ok)
        self.assertTrue(runtime.mark_supervisor_stopped(cfg, reason="test", terminate_workers=False))
        res = self.transfer(transfer_id="r5-f2-1")
        self.assertTrue(res.ok, res.error)
        with self._r4_delivery() as delivered:
            state = runtime_repo.load_runtime_state(cfg)
            ok, outcome, _ = self._r4_start(cfg, state, self._r4_request("UX5-BONUS", "codex2"))
            self.assertTrue(ok, outcome)
            runtime_repo.save_runtime_state(cfg, state)
        with self._r5_resume() as spawned:
            for _ in range(2):
                self._r5_tick(cfg, late)
        self.assertEqual(spawned, [])
        self.assertEqual(len(delivered), 1)
        self.assertEqual(self._r4_disk_holders(), [("UX5-BONUS", "codex2")])

    def test_r5_finding2_resume_rechecks_board_and_approval(self) -> None:
        def reassign(cfg):
            self._r5_command(cfg, "assign", ["UX5-ATTRIBUTION", "Codex2", "Claude"])

        def narrow(_cfg):
            board = self.read_board()
            board["tasks"][0].update(write_scopes=list(ATTRIBUTION_OWN_SCOPES), write_scope_version=1)
            self.write_board(board)

        def deny(_cfg):
            queue = json.loads(self.approval_file.read_text(encoding="utf-8"))
            queue["history"].append({**queue["history"][0], "approval_id": "approval-2", "decision": "deny"})
            self.write_approval_queue(queue)

        for change in (reassign, narrow, deny):
            with self.subTest(change=change.__name__):
                self.write_board(self.initial_board)
                cfg = self._r5_suspended(self._configure_board_for_r3())
                state = runtime_repo.load_runtime_state(cfg)
                approval = json.loads(self.approval_file.read_text(encoding="utf-8"))["history"][0]
                change(cfg)
                with self._r5_resume() as spawned:
                    stop, _ = runtime.handle_worker_approval_state(
                        cfg, state, {"providers": {}}, state["workers"]["run-a"],
                        pending=[], resolved=[approval], alive=False,
                    )
                self.assertTrue(stop)
                self.assertEqual(spawned, [])
                self.assertNotEqual(state["workers"]["run-a"]["status"], "running")

    def test_r5_finding2_legitimate_resume_leases_first_and_runs_once(self) -> None:
        cfg = self._r5_suspended(self._configure_board_for_r3())
        state, late = runtime_repo.load_runtime_state(cfg), runtime_repo.load_runtime_state(cfg)
        during: list[dict] = []
        with self._r5_resume(lambda: during.append(self._r4_disk_workers()["run-a"])) as spawned:
            self._r5_tick(cfg, state)
            self.assertEqual(len(spawned), 1)
            self.assertEqual(during[0].get("delivery_phase"), "delivering", "the lease must precede the process")
            lease = self._r4_disk_workers()["run-a"]
            self.assertEqual((lease["status"], lease["pid"]), ("running", os.getpid()))
            self.assertNotIn("delivery_phase", lease)
            self._r5_tick(cfg, late)
            self.assertEqual(len(spawned), 1, "a second copy of the state must not resume it again")
        self.assertEqual(self._r4_disk_workers()["run-a"]["pid"], os.getpid())
        self.assertFalse(self.transfer(transfer_id="r5-f2-live").ok)

        # A launch that raises leaves the outcome unknown, so the scopes stay reserved.
        cfg = self._r5_suspended(cfg)

        def crash():
            raise OSError("launcher failed")

        state = runtime_repo.load_runtime_state(cfg)
        with self._r5_resume(crash), self.assertRaises(OSError):
            runtime.poll_workers(cfg, state, {"providers": {}})
        self.assertEqual(self._r4_disk_workers()["run-a"]["delivery_phase"], "delivering")
        self._r5_tick(cfg)
        self.assertFalse(self.transfer(transfer_id="r5-f2-crash").ok)

    def test_r5_finding3_read_only_card_never_reaches_unrestricted_landing(self) -> None:
        from adapters import claude_cloud_relay as relay

        spec = importlib.util.spec_from_file_location("r5_cloud_relay_tool", TOOL_ROOT / "bin" / "cloud_relay_tool.py")
        relay_tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(relay_tool)
        cfg = self._configure_board_for_r3()
        self._r4_third_card("UX5-RO", "backlog", [], task_class="report", mutates_canonical=False)
        self.assertTrue(self.transfer(transfer_id="r5-f3").ok)
        self.make_git_worktree(".")
        settings = relay.cloud_execution_settings(
            {"execution": "cloud", "cloud": {"environment_id": "env", "repo_url": "https://example.invalid/r"}}
        )
        requests = {}

        def deliver(req):
            requests[req.task_id] = req
            return DeliveryResult(True, "claude_cli", req.agent_id, req.agent_id, True, False, run_id=f"run-{req.task_id}")

        with mock.patch.object(runtime, "build_adapter") as adapter:  # the workspace is a real worktree
            adapter.return_value.deliver.side_effect = deliver
            self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
        self.assertEqual(set(requests), {"UX5-ATTRIBUTION", "UX5-BONUS", "UX5-RO"})
        self.assertTrue(requests["UX5-RO"].metadata["workspace_root"])
        self.assertFalse(relay.should_relay_to_cloud(settings, requests["UX5-RO"]))

        def git(*args, **_kwargs):
            out = {"rev-parse": "a" * 40, "diff": f"{self.COMMISSIONS}payout.py"}.get(args[0], "")
            return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")

        with mock.patch.object(relay_tool, "_git", side_effect=git):
            landed = {}
            for task_id, req in requests.items():
                if relay.should_relay_to_cloud(settings, req):
                    scopes = relay._write_scopes(req.metadata)
                    self.assertTrue(scopes, task_id)
                    landed[task_id] = relay_tool.land("b", "dev", "a" * 40, scopes)["ok"]
        self.assertEqual(landed, {"UX5-ATTRIBUTION": False, "UX5-BONUS": True})

    def test_r5_finding3_card_turned_writable_is_not_delivered_as_read_only(self) -> None:
        cfg = self._configure_board_for_r3()
        self._r4_third_card("UX5-RO", "backlog", [], task_class="report", mutates_canonical=False)
        self.assertTrue(self.transfer(transfer_id="r5-f3-flip").ok)
        with self._r4_delivery() as delivered:
            state = runtime_repo.load_runtime_state(cfg)
            queued_request = self._r4_request("UX5-RO", "claude")
            runtime.dispatch_ready_tasks(cfg, state, {"providers": {}})
            stamp = self.read_task("UX5-RO")["last_update"]
            self._r5_command(
                cfg, "assign", ["UX5-RO", "Claude", "Codex"],
                TASK_METADATA_JSON=json.dumps({"task_class": "implementation", "mutates_canonical": True}),
            )
            board = self.read_board()
            board["tasks"][2]["last_update"] = stamp  # the same second as the queued event
            self.write_board(board)
            self.assertIs(self.read_task("UX5-RO")["mutates_canonical"], True)
            runtime.process_queue(cfg, state, {"providers": {}})
            self.assertEqual({d[0] for d in delivered}, {"UX5-ATTRIBUTION", "UX5-BONUS"})
            ok, outcome, _ = self._r4_start(cfg, {"workers": {}, "queue": {"events": {}}}, queued_request)
            self.assertEqual((ok, outcome), (False, "dispatch_write_scope_changed"))

    def test_r5_finding3_card_flipped_during_workspace_io_is_refused(self) -> None:
        cfg = self._configure_board_for_r3()
        self._r4_third_card("UX5-RO", "backlog", [], task_class="report", mutates_canonical=False)

        def flip(*_args):
            board = self.read_board()
            board["tasks"][2]["mutates_canonical"] = True
            self.write_board(board)
            return self.root, "dev", "dev", "existing_worktree"

        with self._r4_delivery() as delivered, mock.patch.object(
            runtime, "ensure_execution_workspace", side_effect=flip
        ):
            ok, outcome, _ = self._r4_start(
                cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-RO", "claude")
            )
        self.assertEqual((ok, outcome, delivered), (False, "dispatch_write_scope_changed", []))

    @contextmanager
    def _r5_process(self, **identity: str):
        root = str(self.root)
        env = {
            **os.environ, "ORCH_RUN_ID": "run-r4-lost", "ORCH_DISPATCH_TASK_ID": "UX5-ATTRIBUTION",
            "ORCH_DISPATCH_AGENT": "Claude2", "ORCH_DISPATCH_ROLE": "owner",
            "ORCH_STATUS_ROOT": root, "AI_STATUS_ROOT": root, "ORCH_CANONICAL_ROOT": root, **identity,
        }
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], env=env)
        try:
            deadline = time.time() + 10
            while b"ORCH_RUN_ID" not in Path(f"/proc/{proc.pid}/environ").read_bytes() and time.time() < deadline:
                time.sleep(0.05)
            yield proc
        finally:
            proc.kill()
            proc.wait(timeout=10)

    def test_r5_finding4_only_the_exact_process_is_adopted(self) -> None:
        other = str(self.root / "elsewhere")
        for identity in (
            {"ORCH_RUN_ID": "different-run"},
            {"ORCH_DISPATCH_ROLE": "reviewer"},
            {"ORCH_STATUS_ROOT": other},
            {"AI_STATUS_ROOT": other},
            {"ORCH_CANONICAL_ROOT": other},
            {"ORCH_DISPATCH_AGENT": "Claude"},
            {"ORCH_DISPATCH_TASK_ID": "UX5-BONUS"},
        ):
            with self.subTest(identity=identity):
                self.write_board(self.initial_board)
                self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
                cfg = self._configure_board_for_r3()
                lease_id = self._r4_unknown_delivery(cfg)
                with self._r5_process(**identity):
                    self._r5_tick(cfg)
                self.assertEqual(set(self._r4_disk_workers()), {lease_id})
                self.assertFalse(self.transfer(transfer_id="r5-f4-proc").ok)
        with self._r5_process() as proc:
            self._r5_tick(cfg)
            self.assertEqual(self._r4_disk_workers()["run-r4-lost"]["pid"], proc.pid)
        self.assertEqual(set(self._r4_disk_workers()), {"run-r4-lost"})

    def test_r5_finding4_supervisor_crash_is_recovered_by_the_launch_stamp(self) -> None:
        # No launch record at all: only the lease id stamped on the environment ties the two together.
        cfg = self._configure_board_for_r3()
        stamps: list[str] = []

        def deliver(req):
            stamps.append(os.environ.get("ORCH_DISPATCH_LEASE_ID", ""))
            raise KeyboardInterrupt

        with self._r4_delivery(deliver=deliver), self.assertRaises(KeyboardInterrupt):
            self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-ATTRIBUTION", "claude2"))
        self.assertNotIn("ORCH_DISPATCH_LEASE_ID", os.environ)
        self.assertEqual(stamps, list(self._r4_disk_workers()))
        with self._r5_process():
            self._r5_tick(cfg)
        self.assertEqual(set(self._r4_disk_workers()), set(stamps), "an unstamped run id is not proof")
        with self._r5_process(ORCH_DISPATCH_LEASE_ID=stamps[0]) as proc:
            self._r5_tick(cfg)
            self.assertEqual(self._r4_disk_workers()["run-r4-lost"]["pid"], proc.pid)

    def test_r5_finding4_receipt_and_result_must_belong_to_the_delivery(self) -> None:
        cfg = self._configure_board_for_r3()
        failed = {"outcome": "failed", "summary": "Broke", "task_status_written": None, "blocker": None,
                  "verification": None}

        def settle(run_id: str, **environ: str) -> None:
            self._r5_command(
                cfg, "blocker", ["UX5-ATTRIBUTION", "Waiting for scope", "Claude"], AI_NAME="Claude2",
                ORCH_RUN_ID=run_id, **environ,
            )

        for name, run_id, reported, released in (
            ("other-run", "different-run", None, False),
            ("unconsumed-failure", "run-r4-lost", failed, False),
            ("consumed-result", "run-r4-lost", {**failed, "outcome": "blocked"}, True),
            ("receipt-only", "run-r4-lost", None, True),
        ):
            with self.subTest(name=name):
                self.write_board(self.initial_board)
                self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
                cfg = self._configure_board_for_r3()
                lease_id = self._r4_unknown_delivery(cfg)
                result_path = runtime.worker_result_path(cfg, "run-r4-lost")
                result_path.unlink(missing_ok=True)
                if reported is not None:
                    result_path.write_text(json.dumps(reported), encoding="utf-8")
                with self._r9_run(cfg, run_id) if name == "other-run" else nullcontext():
                    settle(run_id, ORCH_DISPATCH_AGENT="Claude2")
                state = self._r5_tick(cfg)
                worker = state["workers"][lease_id]
                self.assertEqual(worker["status"], "started" if name == "other-run" else "completed")
                self.assertEqual(self.transfer(transfer_id=f"r5-f4-{name}").ok, released)
                if not released:
                    self._r4_reload_and_save(cfg)
                    self.assertFalse(self.transfer(transfer_id=f"r5-f4-{name}-reload").ok)

    def _r5_due_retry(self, cfg: dict, delivered: list) -> tuple[dict, dict, str]:
        """B's queued attempt is due for a retry; returns (state, a second copy, run id)."""
        self._r5_command(cfg, "blocker", ["UX5-ATTRIBUTION", "Hold", "Claude"], AI_NAME="Claude2")
        cfg["ready_dispatcher"] = {"max_tasks_per_agent": 2}  # the waiting parent still counts in its lane
        state = runtime_repo.load_runtime_state(cfg)
        self._r5_dispatch(cfg, state)
        self.assertEqual([d[0] for d in delivered], ["UX5-BONUS"])
        run_id = next(iter(state["workers"]))
        state["workers"][run_id].update(status="retry_backoff", next_retry_at="2020-01-01T00:00:00Z", retry_count=1)
        runtime_repo.save_runtime_state(cfg, state)
        return state, runtime_repo.load_runtime_state(cfg), run_id

    def test_r5_finding5_settled_retry_is_not_replayed(self) -> None:
        cfg = self._configure_board_for_r3()
        self.assertTrue(self.transfer(transfer_id="r5-f5").ok)
        now = datetime.now(timezone.utc)
        with self._r4_delivery() as delivered:
            state, late, parent = self._r5_due_retry(cfg, delivered)
            later = runtime_repo.load_runtime_state(cfg)
            self.assertTrue(runtime.retry_due_workers(cfg, state, {"providers": {}}, now))
            self.assertEqual((state["workers"][parent]["status"], len(delivered)), ("retried", 2))
            child = state["workers"][parent]["superseded_by_run_id"]
            self._r5_command(
                cfg, "progress", ["UX5-BONUS", "working"], AI_NAME="Codex2", ORCH_RUN_ID=child,
                ORCH_DISPATCH_AGENT="Codex2",
            )
            runtime.poll_workers(cfg, state, {"providers": {}})
            runtime.reconcile_queue_records(cfg, state)
            runtime.prune_event_queue(cfg, state)
            runtime_repo.save_runtime_state(cfg, state)
            self.assertEqual(state["workers"][child]["status"], "completed")
            self.assertEqual(state["queue"]["events"], {})
            runtime.retry_due_workers(cfg, late, {"providers": {}}, now)
            self.assertEqual(len(delivered), 2, delivered)
            self.assertEqual(late["workers"][parent]["status"], "retried")
            # A rotation or fallback names the parent too, and is refused for the same reason.
            ok, outcome, _ = self._r4_start(
                cfg, later, self._r4_request("UX5-BONUS", "codex2"), parent_run_id=parent,
            )
            self.assertEqual((ok, outcome), (False, "dispatch_event_already_delivered"))
            # The same once both attempts have left the worker history.
            self._r4_reload_and_save(cfg)
            self.assertEqual(self._r4_disk_workers().get(parent), None)
            runtime.retry_due_workers(cfg, later, {"providers": {}}, now)
            runtime_repo.save_runtime_state(cfg, later)
            self.assertEqual(len(delivered), 2, delivered)
            self.assertEqual(self._r4_disk_holders(), [])

    def test_r5_finding6_audit_recovery_looks_into_archives(self) -> None:
        import common as common_mod

        def audits(transfer_id: str) -> tuple[int, int]:
            import gzip

            segments = "".join(
                gzip.open(path, "rt", encoding="utf-8").read()
                for path in sorted((self.root / "ai-activity-log-archive").glob("*.gz"))
            )
            live = self.log_file.read_text(encoding="utf-8")
            return tuple(
                sum(1 for line in text.splitlines() if json.loads(line).get("transfer_id") == transfer_id)
                for text in (live, segments)
            )

        def rotate(cfg: dict) -> None:
            common_mod.write_activity_log(cfg, {"type": "tick", "message": "one"})
            with (
                mock.patch.object(common_mod, "ACTIVITY_LOG_MAX_BYTES", 1),
                mock.patch.object(common_mod, "ACTIVITY_LOG_KEEP_LINES", 1),
            ):
                common_mod.write_activity_log(cfg, {"type": "tick", "message": "two"})

        sidecar = self.root / PENDING_AUDIT_SIDECAR_NAME
        cfg = deepcopy(self.config)

        # The audit was written, clearing the sidecar failed, and rotation moved the record away.
        with mock.patch.object(
            task_board_commands, "clear_pending_transfer_audit_sidecar", side_effect=OSError("sidecar busy")
        ):
            self.transfer(transfer_id="r5-f6-rotated")
        self.assertTrue(sidecar.exists())
        rotate(cfg)
        self.assertEqual(audits("r5-f6-rotated"), (0, 1))
        segment = next((self.root / "ai-activity-log-archive").glob("*.gz"))
        intact = segment.read_bytes()
        segment.write_bytes(intact[: len(intact) // 2])
        self._r5_command(cfg, "sync", [])
        self.assertTrue(sidecar.exists(), "an unreadable archive settles nothing")
        segment.write_bytes(intact)
        self._r5_command(cfg, "sync", [])
        self.assertEqual(audits("r5-f6-rotated"), (0, 1))
        self.assertFalse(sidecar.exists())

        # The audit was never written, and both cards were archived before recovery succeeded.
        segment.unlink()
        self.log_file.write_text("", encoding="utf-8")
        self.write_board(self.initial_board)
        self._r4_third_card("KEEP", "backlog", ["keep/"])
        cfg["supervisor"]["task_keep_count"] = 0
        (self.root / ".orchestrator" / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        self._r4_crash_mid_audit("r5-f6-archived", "Transfer then crash", b'"message"')
        board = self.read_board()
        for task in board["tasks"][:2]:
            task["status"] = "done"
        self.write_board(board)
        with mock.patch.object(write_scope_transfer, "append_transfer_audit_log", side_effect=OSError("disk full")):
            self._r5_command(cfg, "sync", [])
        self.assertEqual([t["id"] for t in self.read_board()["tasks"]], ["KEEP"])
        self.assertTrue(sidecar.exists())
        task_archive = self.root / "ai-task-archive.jsonl"
        task_archive.chmod(0o000)
        if not os.access(task_archive, os.R_OK):
            self._r5_command(cfg, "note", ["KEEP", "archive unreadable"])
            self.assertTrue(sidecar.exists(), "an unreadable archive settles nothing")
        task_archive.chmod(0o644)
        self._r5_command(cfg, "sync", [])
        self.assertEqual(audits("r5-f6-archived"), (1, 0))
        self.assertFalse(sidecar.exists())

        # A transfer nobody committed is still dropped without an audit record.
        write_pending_transfer_audit_sidecar(
            self.status_file, {"type": "write_scope_transfer", "transfer_id": "r5-f6-rolled-back"}
        )
        self._r5_command(cfg, "sync", [])
        self.assertEqual(audits("r5-f6-rolled-back"), (0, 0))
        self.assertFalse(sidecar.exists())


    # -- Round 6 -----------------------------------------------------------

    def _r6_reaped_inbox(self, cfg: dict) -> str:
        """Reap A's inbox fallback after its provider recovered, with the payload open; returns its run id."""
        report = {"providers": {"claude": {"auth_ready": True, "local_cli_worker_supported": True}}}
        with self._r5_inbox(cfg) as delivered:
            state = runtime_repo.load_runtime_state(cfg)
            self._r5_dispatch(cfg, state, limit=1)
        self.assertEqual([d[:2] for d in delivered], [("UX5-ATTRIBUTION", "claude2")])
        run_id, worker = next(iter(state["workers"].items()))
        self.r6_reader = Path(worker["payload_path"]).open(encoding="utf-8")
        self.addCleanup(self.r6_reader.close)
        runtime.poll_workers(cfg, state, report)
        runtime.reconcile_queue_records(cfg, state)
        runtime.prune_event_queue(cfg, state)
        runtime_repo.save_runtime_state(cfg, state)
        self.assertNotIn(run_id, self._r4_disk_workers())
        self.assertTrue(Path(worker["payload_path"]).exists(), "it stays the one valid delivery of this card")
        return run_id

    def test_r6_finding1_same_seat_waits_for_the_original_inbox_receipt(self) -> None:
        for name in ("unread", "read"):
            with self.subTest(name=name):
                self.write_board(self.initial_board)
                self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
                self.event_queue_file.write_text("", encoding="utf-8")
                runtime._FALLBACK_REAP_COUNTS.clear()
                self.addCleanup(runtime._FALLBACK_REAP_COUNTS.clear)
                cfg = self._configure_board_for_r3()
                run_id = self._r6_reaped_inbox(cfg)
                reader = {
                    "AI_NAME": "Claude2", "ORCH_RUN_ID": run_id, "ORCH_DISPATCH_TASK_ID": "UX5-ATTRIBUTION",
                    "ORCH_DISPATCH_AGENT": "Claude2", "ORCH_DISPATCH_ROLE": "owner",
                }
                if name == "read":
                    self.assertIn(f"- Run: `{run_id}`", self.r6_reader.read())
                    self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "Reading the inbox"], **reader)
                    self._r5_command(cfg, "progress", ["UX5-ATTRIBUTION", "Halfway"], **reader)
                self.assertFalse(self.transfer(transfer_id=f"r6-f1-{name}-0").ok)

                # Neither the scheduler nor a direct request hands the same seat a second grant.
                with self._r4_delivery(self.root / "wt-attribution") as delivered:
                    for _ in range(2):
                        self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
                    self.assertEqual([d[0] for d in delivered], ["UX5-BONUS"])
                    ok, outcome, _ = self._r4_start(
                        cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-ATTRIBUTION", "claude2")
                    )
                self.assertEqual((ok, outcome), (False, "resource_admission:delivery_unsettled"))
                bonus_run = next(iter(self._r4_disk_workers()))
                self._r5_command(
                    cfg, "blocker", ["UX5-BONUS", "Hold", "Claude"], AI_NAME="Codex2", ORCH_RUN_ID=bonus_run
                )

                # A newer run of the same seat cannot close the old one, before or after another reap.
                with self._r9_run(cfg, "run-newer"):
                    self._r5_command(
                        cfg, "blocker", ["UX5-ATTRIBUTION", "Newer run", "Claude"], AI_NAME="Claude2",
                        ORCH_RUN_ID="run-newer", ORCH_DISPATCH_AGENT="Claude2",
                    )
                for _ in range(2):
                    self._r5_tick(cfg)
                    blocked = self.transfer(transfer_id=f"r6-f1-{name}-1")
                    self.assertFalse(blocked.ok, "the old payload can still be acted on")
                    self.assertIn(run_id, blocked.error)

                # Its own outcome does, and then both the seat and the transfer go ahead.
                self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "Reader continues"], AI_NAME="Claude2")
                self._r5_command(cfg, "blocker", ["UX5-ATTRIBUTION", "Reader is done", "Claude"], **reader)
                self._r5_tick(cfg)
                self._r4_reload_and_save(cfg)
                before = self.status_file.read_bytes(), self.state_file.read_bytes()
                res = self.transfer(transfer_id=f"r6-f1-{name}-2")
                self.assertTrue(res.ok, res.error)
                self.status_file.write_bytes(before[0])
                self.state_file.write_bytes(before[1])
                self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "Next attempt"], AI_NAME="Claude2")
                with self._r4_delivery(self.root / "wt-attribution") as delivered:
                    self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
                self.assertEqual([d[:2] for d in delivered], [("UX5-ATTRIBUTION", "claude2")])

    def test_r6_finding2_missing_state_file_never_resumes(self) -> None:
        cfg = self._r5_suspended(self._configure_board_for_r3())
        late = runtime_repo.load_runtime_state(cfg)
        self.assertTrue(runtime.mark_supervisor_stopped(cfg, reason="test", terminate_workers=False))
        res = self.transfer(transfer_id="r6-f2")
        self.assertTrue(res.ok, res.error)
        with self._r4_delivery():
            state = runtime_repo.load_runtime_state(cfg)
            ok, outcome, _ = self._r4_start(cfg, state, self._r4_request("UX5-BONUS", "codex2"))
            self.assertTrue(ok, outcome)
            runtime_repo.save_runtime_state(cfg, state)
        aside = self.state_file.with_suffix(".aside")
        self.state_file.rename(aside)

        def restore() -> None:
            if aside.exists():
                os.replace(aside, self.state_file)

        with self._r5_resume(during=restore) as spawned:
            with self.assertRaises(runtime_repo.RuntimeStateLost):
                self._r5_tick(cfg, late)
            restore()
            for _ in range(2):
                self._r5_tick(cfg, late)
        self.assertEqual(spawned, [])
        self.assertEqual(self._r4_disk_holders(), [("UX5-BONUS", "codex2")])

    def test_r6_finding2_valid_approval_survives_the_missing_file_and_resumes_once(self) -> None:
        cfg = self._r5_suspended(self._configure_board_for_r3())
        state = runtime_repo.load_runtime_state(cfg)
        approval = json.loads(self.approval_file.read_text(encoding="utf-8"))["history"][0]
        content = self.state_file.read_bytes()
        self.state_file.unlink()
        with self._r5_resume() as spawned:
            stop, _ = runtime.handle_worker_approval_state(
                cfg, state, {"providers": {}}, state["workers"]["run-a"], pending=[], resolved=[approval], alive=False,
            )
            self.assertTrue(stop)
            self.assertEqual(spawned, [])
            self.assertEqual(state["workers"]["run-a"]["status"], "suspended_approval")
            self.assertNotIn("last_approval_id", state["workers"]["run-a"])
            # An ordinary delivery cannot tell what the missing file would have shown either.
            with self._r4_delivery() as delivered:
                ok, outcome, _ = self._r4_start(cfg, state, self._r4_request("UX5-BONUS", "codex2"))
            self.assertEqual((ok, outcome, delivered), (False, "resource_admission:runtime_state_unreadable", []))
            self.state_file.write_bytes(content)
            for _ in range(2):
                self._r5_tick(cfg, state)
            self.assertEqual(len(spawned), 1)
        self.assertEqual(self._r4_disk_workers()["run-a"]["status"], "running")

    def test_r6_finding3_resume_needs_the_exact_seat_and_role(self) -> None:
        cfg = self._r5_suspended(self._configure_board_for_r3())
        state = runtime_repo.load_runtime_state(cfg)
        worker = state["workers"]["run-a"]

        def matches() -> bool:
            return runtime.worker_matches_current_assignment(
                cfg, worker, {task["id"]: task for task in self.read_board()["tasks"]}
            )

        self.assertTrue(matches())
        # Claude and Claude2 share the provider "claude".
        self._r5_command(cfg, "assign", ["UX5-ATTRIBUTION", "Claude", "Codex"])
        self.assertFalse(matches())
        with self._r5_resume() as spawned:
            for _ in range(2):
                self._r5_tick(cfg, state)
        self.assertEqual(spawned, [])
        self.assertEqual(self._r4_disk_holders(), [])

        # The same seat as reviewer is another dispatch than the owner's attempt.
        board = self.read_board()
        board["tasks"][0].update(owner="Codex", reviewer="Claude2", status="review")
        self.write_board(board)
        self.assertFalse(matches())
        worker["request_snapshot"]["reason"] = "review_ready_dispatch"
        self.assertTrue(matches())
        # Records without an agent only have their provider to go by.
        board["tasks"][0].update(owner="Claude", reviewer="Codex", status="backlog")
        self.write_board(board)
        worker["request_snapshot"]["reason"] = "owned_ready_dispatch"
        worker["agent_id"] = None
        self.assertFalse(matches(), "the request still names Claude2")
        worker["request_snapshot"]["agent_id"] = None
        worker["request_snapshot"]["metadata"].pop("dispatch_agent")
        self.assertTrue(matches())

    def test_r6_finding4_result_written_after_the_receipt_is_checked(self) -> None:
        def report(outcome: str) -> str:
            return json.dumps({
                "outcome": outcome, "summary": "Late message", "task_status_written": None, "blocker": None,
                "verification": None,
            })

        for name, content, released in (
            ("no-file", None, True),
            ("agreeing", report("blocked"), True),
            ("failed", report("failed"), False),
            ("unreadable", "{", False),
        ):
            for reaped in (False, True):
                with self.subTest(name=name, reaped=reaped):
                    self.write_board(self.initial_board)
                    self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
                    cfg = self._configure_board_for_r3()
                    result_path = runtime.worker_result_path(cfg, "run-r4-lost")
                    result_path.unlink(missing_ok=True)
                    lease_id = self._r4_unknown_delivery(cfg)
                    self._r5_command(
                        cfg, "blocker", ["UX5-ATTRIBUTION", "Waiting", "Claude"], AI_NAME="Claude2",
                        ORCH_RUN_ID="run-r4-lost", ORCH_DISPATCH_AGENT="Claude2",
                    )
                    self._r5_tick(cfg)
                    self.assertEqual(self._r4_disk_workers()[lease_id]["status"], "completed")
                    if reaped:
                        self._r4_reload_and_save(cfg)
                        self.assertEqual(self._r4_disk_workers(), {})
                        # The history limit may not drop what is still to be checked.
                        state = runtime_repo.load_runtime_state(cfg)
                        for index in range(250):
                            runtime_repo.record_pruned_worker_evidence(state, f"old-{index}", {
                                "run_id": f"old-{index}", "task_id": "OTHER", "status": "completed", "cwd": "/tmp",
                                "last_event_at": "2027-01-01T00:00:00Z",
                            })
                        runtime_repo.save_runtime_state(cfg, state)
                    if content is not None:
                        result_path.write_text(content, encoding="utf-8")
                    res = self.transfer(transfer_id=f"r6-f4-{name}-{reaped}")
                    self.assertEqual(res.ok, released, res.error)

    def test_r6_finding4_run_id_is_known_from_an_earlier_receipt(self) -> None:
        # No launch record; the attempt reported progress before an operator closed its lease.
        cfg = self._configure_board_for_r3()

        def deliver(_req):
            raise KeyboardInterrupt

        with self._r4_delivery(self.make_git_worktree()[0], deliver), self.assertRaises(KeyboardInterrupt):
            self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-ATTRIBUTION", "claude2"))
        lease_id = next(iter(self._r4_disk_workers()))
        with mock.patch.dict(os.environ, {"ORCH_DISPATCH_LEASE_ID": lease_id}):
            self._r5_command(
                cfg, "progress", ["UX5-ATTRIBUTION", "Halfway"], AI_NAME="Claude2", ORCH_RUN_ID="run-stamped",
                ORCH_DISPATCH_LEASE_ID=lease_id,
            )
        self._r5_command(
            cfg, "blocker", ["UX5-ATTRIBUTION", "Closed by hand", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=lease_id
        )
        worker = self._r5_tick(cfg)["workers"][lease_id]
        self.assertEqual(
            worker["expected_result_path"], str(runtime.worker_result_path(cfg, "run-stamped"))
        )

    def test_r6_finding5_settled_event_is_not_replayed_by_a_late_save(self) -> None:
        def later(minutes: int):
            class Later(datetime):
                @classmethod
                def now(cls, tz=None):
                    return datetime.now(tz) + timedelta(minutes=minutes)

            return mock.patch.object(runtime_repo, "datetime", Later)

        for ending in ("progress", "supervisor-stop"):
            with self.subTest(ending=ending):
                self.write_board(self.initial_board)
                self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
                self.event_queue_file.write_text("", encoding="utf-8")
                cfg = self._configure_board_for_r3()
                self.assertTrue(self.transfer(transfer_id=f"r6-f5-{ending}").ok)
                self._r5_command(cfg, "blocker", ["UX5-ATTRIBUTION", "Hold", "Claude"], AI_NAME="Claude2")
                self._r5_command(cfg, "start", ["UX5-BONUS", "Go"], AI_NAME="Codex2")
                with self._r4_delivery() as delivered:
                    runtime.dispatch_ready_tasks(cfg, runtime_repo.load_runtime_state(cfg), {"providers": {}})
                    first, late, blind = (runtime_repo.load_runtime_state(cfg) for _ in range(3))
                    event_id = next(iter(late["queue"]["events"]))
                    runtime.process_queue(cfg, first, {"providers": {}})
                    runtime_repo.save_runtime_state(cfg, first)
                    self.assertEqual([d[:2] for d in delivered], [("UX5-BONUS", "codex2")])
                    if ending == "progress":
                        stamp = self.read_task("UX5-BONUS")["last_update"]
                        self._r5_command(
                            cfg, "progress", ["UX5-BONUS", "working"], AI_NAME="Codex2",
                            ORCH_RUN_ID=next(iter(first["workers"])), ORCH_DISPATCH_AGENT="Codex2",
                        )
                        board = self.read_board()
                        board["tasks"][1]["last_update"] = stamp  # the same second as the queued event
                        self.write_board(board)
                        self._r5_tick(cfg, first)
                    else:
                        self.assertTrue(
                            runtime.mark_supervisor_stopped(cfg, reason="test", terminate_workers=False)
                        )
                    with later(5):
                        self._r4_reload_and_save(cfg)
                    self.assertEqual(self._r4_disk_workers(), {}, "the first attempt has left the history")

                    settled = json.loads(self.state_file.read_text(encoding="utf-8"))["queue"]["events"][event_id]
                    self.assertIn(settled["status"], {"completed", "failed"})
                    self.assertEqual(late["queue"]["events"][event_id]["status"], "queued")
                    runtime_repo.save_runtime_state(cfg, late)
                    saved = json.loads(self.state_file.read_text(encoding="utf-8"))["queue"]["events"][event_id]
                    self.assertEqual(saved, settled)
                    runtime.process_queue(cfg, late, {"providers": {}})
                    self.assertEqual(len(delivered), 1, delivered)

                    # The evidence of the attempt is enough on its own.
                    disk = json.loads(self.state_file.read_text(encoding="utf-8"))
                    disk["queue"]["events"] = {}
                    self.write_runtime_state(disk)
                    runtime.process_queue(cfg, blind, {"providers": {}})
                    self.assertEqual(len(delivered), 1, delivered)
                    self.assertEqual(self._r4_disk_holders(), [])

    def test_r6_finding5_queue_merge_keeps_new_events_and_deliberate_requeues(self) -> None:
        cfg = self._configure_board_for_r3()
        self.event_queue_file.write_text(
            "".join(json.dumps({"event_id": f"evt-{i}", "task_id": "OTHER"}) + "\n" for i in range(3)), encoding="utf-8"
        )
        self.write_runtime_state({"workers": {}, "queue": {"events": {
            "evt-0": {"status": "completed", "attempt_count": 1}, "evt-1": {"status": "queued", "attempt_count": 0},
        }}})
        mine, other = runtime_repo.load_runtime_state(cfg), runtime_repo.load_runtime_state(cfg)
        other["queue"]["events"]["evt-1"].update(status="failed", attempt_count=1)
        other["queue"]["events"]["evt-new"] = {"status": "queued", "attempt_count": 0}
        runtime_repo.save_runtime_state(cfg, other)
        mine["queue"]["events"]["evt-0"]["status"] = "queued"  # it had seen the event settled
        mine["queue"]["events"]["evt-2"].update(status="waiting_capacity")
        for _ in range(2):
            runtime_repo.save_runtime_state(cfg, mine)
            events = json.loads(self.state_file.read_text(encoding="utf-8"))["queue"]["events"]
            self.assertEqual(
                {key: record["status"] for key, record in events.items()},
                {"evt-0": "queued", "evt-1": "failed", "evt-2": "waiting_capacity", "evt-new": "queued"},
            )

    def test_r6_finding6_line_separators_do_not_duplicate_the_audit(self) -> None:
        import common as common_mod

        def audits(raw: bytes, transfer_id: str) -> list[dict]:
            records = [json.loads(line) for line in raw.split(b"\n") if line.strip()]
            return [r for r in records if r.get("transfer_id") == transfer_id]

        sidecar = self.root / PENDING_AUDIT_SIDECAR_NAME
        for index, char in enumerate(map(chr, (0x2028, 0x2029, 0x85, 0x0B, 0x0C, 0x1C))):
            with self.subTest(char=hex(ord(char))):
                self.write_board(self.initial_board)
                self.log_file.write_text("", encoding="utf-8")
                transfer_id, reason = f"r6{char}f6-{index}", f"移交{char}授權"
                with mock.patch.object(
                    task_board_commands, "clear_pending_transfer_audit_sidecar", side_effect=OSError("sidecar busy")
                ):
                    self.transfer(transfer_id=transfer_id, reason=reason)
                self.assertTrue(sidecar.exists())
                self.assertEqual(len(audits(self.log_file.read_bytes(), transfer_id)), 1)
                self._r5_command(self.config, "sync", [])
                self.assertFalse(sidecar.exists())
                found = audits(self.log_file.read_bytes(), transfer_id)
                self.assertEqual([entry["message"] for entry in found], [reason])
                # Readers that split with str.splitlines() see the same records.
                self.assertEqual(self.read_logs().count(found[0]), 1)
                self.write_board(self.initial_board)
                self.assertIn("audit log", self.transfer(transfer_id=transfer_id).error)

                # Rotation and a record that an older writer left unescaped.
                with (
                    mock.patch.object(common_mod, "ACTIVITY_LOG_MAX_BYTES", 1),
                    mock.patch.object(common_mod, "ACTIVITY_LOG_KEEP_LINES", 1),
                ):
                    common_mod.write_activity_log(self.config, {"type": "tick", "message": "one"})
                    common_mod.write_activity_log(self.config, {"type": "tick", "message": "two"})
                self.assertEqual(audits(self.log_file.read_bytes(), transfer_id), [])
                self.assertIn("already exists in", self.transfer(transfer_id=transfer_id).error)
                raw = json.dumps({"type": "write_scope_transfer", "transfer_id": f"raw{char}{index}"}, ensure_ascii=False)
                self.log_file.write_bytes(raw.encode("utf-8") + b"\n")
                self.assertIn("audit log", self.transfer(transfer_id=f"raw{char}{index}").error)


    # -- Round 7 -----------------------------------------------------------

    def _r7_reader(self, run_id: str) -> dict[str, str]:
        return {
            "AI_NAME": "Claude2", "ORCH_RUN_ID": run_id, "ORCH_DISPATCH_TASK_ID": "UX5-ATTRIBUTION",
            "ORCH_DISPATCH_AGENT": "Claude2", "ORCH_DISPATCH_ROLE": "owner",
        }

    def _r7_assign(self, cfg: dict, task_id: str, owner: str, reviewer: str, **metadata) -> None:
        self._r5_command(cfg, "assign", [task_id, owner, reviewer], TASK_METADATA_JSON=json.dumps(metadata))

    def _r7_reset(self) -> dict:
        self.write_board(self.initial_board)
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        self.event_queue_file.write_text("", encoding="utf-8")
        runtime._FALLBACK_REAP_COUNTS.clear()
        self.addCleanup(runtime._FALLBACK_REAP_COUNTS.clear)
        return self._configure_board_for_r3()

    def test_r7_finding1_closing_the_card_does_not_end_the_delivery(self) -> None:
        for ending in ("blocker", "final-progress"):
            with self.subTest(ending=ending):
                cfg = self._r7_reset()
                run_id = self._r6_reaped_inbox(cfg)
                reader = self._r7_reader(run_id)
                self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "Reading the inbox"], **reader)
                self._r5_command(cfg, "progress", ["UX5-ATTRIBUTION", "Halfway"], **reader)
                newer = {"AI_NAME": "Claude2", "ORCH_RUN_ID": "run-newer"}
                with self._r9_run(cfg, newer["ORCH_RUN_ID"]):
                    self._r5_command(cfg, "blocker", ["UX5-ATTRIBUTION", "Other", "Claude"], **newer)
                self.assertFalse(self.transfer(transfer_id=f"r7-f1-{ending}-0").ok)

                self._r7_assign(cfg, "UX5-ATTRIBUTION", "Claude2", "Claude", status="superseded")
                evidence = self._r5_tick(cfg)["maintenance"]["pruned_worker_evidence"][run_id]
                self.assertNotIn("settled_by_run_id", evidence)
                # Halfway again, now on the closed card, is still not an ending.
                self._r5_command(
                    cfg, "progress", ["UX5-ATTRIBUTION", "Still halfway"], AI_NAME="Claude2", ORCH_RUN_ID=run_id
                )
                evidence = self._r5_tick(cfg)["maintenance"]["pruned_worker_evidence"][run_id]
                self.assertNotIn("settled_by_run_id", evidence)

                if ending == "final-progress":
                    self._r5_command(
                        cfg, "progress", ["UX5-ATTRIBUTION", "Payload discarded"], AI_NAME="Claude2",
                        ORCH_RUN_ID=run_id, WORKER_DELIVERY_FINAL="1",
                    )
                    self.assertEqual(self.read_task("UX5-ATTRIBUTION")["status"], "superseded")
                    evidence = self._r5_tick(cfg)["maintenance"]["pruned_worker_evidence"][run_id]
                    self.assertEqual(evidence["settled_by_run_id"], run_id)
                self._r5_command(cfg, "reopen", ["UX5-ATTRIBUTION", "Needed after all"], AI_NAME="Claude2")
                newer["ORCH_RUN_ID"] = "run-newest"
                with self._r9_run(cfg, newer["ORCH_RUN_ID"]):
                    self._r5_command(cfg, "blocker", ["UX5-ATTRIBUTION", "Other", "Claude"], **newer)
                if ending == "blocker":
                    for _ in range(2):
                        blocked = self.transfer(transfer_id=f"r7-f1-{ending}-1")
                        self.assertFalse(blocked.ok, "the original reader has not reported its end")
                        self.assertIn(run_id, blocked.error)
                        self._r5_tick(cfg)
                    with self._r4_delivery(self.root / "wt-attribution") as delivered:
                        ok, outcome, _ = self._r4_start(
                            cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-BONUS", "codex2")
                        )
                    self.assertTrue(ok, outcome)
                    self.assertFalse(any(scopes_overlap(self.COMMISSIONS, scope) for scope in delivered[0][2]))
                    self._r5_command(
                        cfg, "blocker", ["UX5-BONUS", "Hold", "Claude"], AI_NAME="Codex2", ORCH_RUN_ID=outcome
                    )
                    self._r5_command(cfg, "blocker", ["UX5-ATTRIBUTION", "Reader is done", "Claude"], **reader)
                    state = self._r5_tick(cfg)
                    self.assertEqual(
                        state["maintenance"]["pruned_worker_evidence"][run_id]["settled_by_run_id"], run_id
                    )
                    state["workers"].clear()
                    runtime_repo.save_runtime_state(cfg, state)
                res = self.transfer(transfer_id=f"r7-f1-{ending}-2")
                self.assertTrue(res.ok, res.error)

    def test_r7_finding1_owner_reopen_is_a_start_and_reviewer_reopen_an_end(self) -> None:
        cfg = self._configure_board_for_r3()
        run_id = self._r6_reaped_inbox(cfg)
        reader = {"AI_NAME": "Claude2", "ORCH_RUN_ID": run_id}
        self._r7_assign(cfg, "UX5-ATTRIBUTION", "Claude2", "Claude", status="superseded")
        self._r5_command(cfg, "reopen", ["UX5-ATTRIBUTION", "Continuing here"], **reader)
        self._r5_command(cfg, "blocker", ["UX5-ATTRIBUTION", "Other", "Claude"], AI_NAME="Claude2")
        self._r5_tick(cfg)
        blocked = self.transfer(transfer_id="r7-f1-reopen-0")
        self.assertFalse(blocked.ok)
        self.assertIn(run_id, blocked.error)
        before = self.status_file.read_bytes(), json.loads(self.state_file.read_text(encoding="utf-8"))
        for ending in (("blocker", "Claude"), ("progress",)):
            self.status_file.write_bytes(before[0])
            self.write_runtime_state(before[1])
            self._r5_command(
                cfg, ending[0], ["UX5-ATTRIBUTION", "Reader is done", *ending[1:]], WORKER_DELIVERY_FINAL="1", **reader
            )
            self._r5_tick(cfg)
            self._r5_command(cfg, "blocker", ["UX5-ATTRIBUTION", "Hold", "Claude"], AI_NAME="Claude2")
            res = self.transfer(transfer_id=f"r7-f1-reopen-{ending[0]}")
            self.assertTrue(res.ok, res.error)

        worker = {"run_id": "run-review", "task_id": "UX5-ATTRIBUTION", "mode": "file_inbox"}
        board = self.read_board()
        board["tasks"][0]["status"] = "review"
        self.write_board(board)
        with self._r9_run(cfg, "run-review"):
            self._r5_command(
                cfg, "reopen", ["UX5-ATTRIBUTION", "Please fix"], AI_NAME="Claude", ORCH_RUN_ID="run-review"
            )
        settled = runtime_repo.delivery_receipt("run-review", worker, self.read_task("UX5-ATTRIBUTION"))
        self.assertEqual(settled[0], "run-review")

    def test_r7_finding2_old_copy_cannot_recreate_a_lost_state_file(self) -> None:
        cfg = self._configure_board_for_r3()
        late = runtime_repo.load_runtime_state(cfg)
        run_id = self._r6_reaped_inbox(cfg)
        self.assertFalse(self.transfer(transfer_id="r7-f2-0").ok)
        aside = self.state_file.with_suffix(".aside")
        for lost in ("missing", "blank"):
            with self.subTest(lost=lost):
                self.state_file.rename(aside)
                if lost == "blank":
                    self.state_file.write_text("\n", encoding="utf-8")
                watcher = {"initialized_at": "2026-12-28T00:00:00Z", "watcher": {}, "seen_event_keys": {}}
                lease = {"run_id": "run-x", "task_id": "UX5-BONUS", "status": "running"}
                for write in (
                    lambda: self._r5_tick(cfg, late),
                    lambda: runtime_repo.save_runtime_state(cfg, late),
                    lambda: runtime_repo.save_runtime_state(cfg, {"workers": {}}),
                    lambda: runtime_repo.save_watcher_state(cfg, watcher),
                    lambda: runtime_repo.persist_worker_lease(cfg, late, "run-x", lease),
                    lambda: runtime_repo.release_worker_lease(cfg, late, "run-x"),
                    lambda: runtime_repo.load_runtime_state(cfg),
                    lambda: runtime.run_once(cfg, watch=True, quiet=True, manage_pid_file=False),
                ):
                    with self.assertRaises(runtime_repo.RuntimeStateLost):
                        write()
                self.assertFalse(runtime.mark_supervisor_stopped(cfg, reason="test", terminate_workers=False))
                self.assertFalse(self.transfer(transfer_id="r7-f2-1").ok)
                with self._r4_delivery() as delivered:
                    # A state that was never read from the file knows of the loss as well.
                    for state in (late, {"workers": {}, "queue": {"events": {}}}):
                        ok, outcome, _ = self._r4_start(cfg, state, self._r4_request("UX5-BONUS", "codex2"))
                        self.assertEqual((ok, outcome), (False, "resource_admission:runtime_state_unreadable"))
                    chair = runtime.DeliveryRequest(
                        agent_id="codex", provider="codex", delivery_mode="codex", message="Review", task_id=None,
                        reason="chair_review:test", metadata={"mode": "coordination"},
                    )
                    ok, outcome, _ = self._r4_start(cfg, late, chair)
                    self.assertEqual((ok, outcome), (False, "resource_admission:runtime_state_unreadable"))
                self.assertEqual(delivered, [])
                self.assertEqual(self.state_file.exists(), lost == "blank")
                os.replace(aside, self.state_file)
        # Restored, the old copy merges with what the file knows instead of replacing it.
        self._r5_tick(cfg, late)
        self.assertIn(run_id, runtime_repo.load_runtime_state(cfg)["maintenance"]["pruned_worker_evidence"])
        blocked = self.transfer(transfer_id="r7-f2-2")
        self.assertIn(run_id, blocked.error)

    def test_r7_finding2_approval_resumes_once_across_a_lost_state_file(self) -> None:
        cfg = self._r5_suspended(self._configure_board_for_r3())
        first, late = (runtime_repo.load_runtime_state(cfg) for _ in range(2))
        aside = self.state_file.with_suffix(".aside")
        with self._r5_resume() as spawned:
            self._r5_tick(cfg, first)
            self.assertEqual(len(spawned), 1)
            self.state_file.rename(aside)
            for state in (late, None, late, None):
                with self.assertRaises(runtime_repo.RuntimeStateLost):
                    self._r5_tick(cfg, state)
            self.assertFalse(self.state_file.exists())
            os.replace(aside, self.state_file)
            for state in (late, None, first, None):
                self._r5_tick(cfg, state)
            self.assertEqual(len(spawned), 1)
        self.assertEqual(self._r4_disk_workers()["run-a"]["status"], "running")

    def test_r7_finding2_first_start_creates_the_state_file_once(self) -> None:
        cfg = self._configure_board_for_r3()
        self.state_file.unlink()
        marker = runtime_repo.state_file_marker_path(self.state_file)
        self.assertFalse(marker.exists())
        first, second = (runtime_repo.load_runtime_state(cfg) for _ in range(2))
        first["workers"]["run-first"] = {
            "run_id": "run-first", "task_id": "UX5-ATTRIBUTION", "status": "running", "pid": os.getpid(),
        }
        runtime_repo.save_runtime_state(cfg, first)
        runtime_repo.save_runtime_state(cfg, second)
        self.assertEqual(list(self._r4_disk_workers()), ["run-first"])
        self.assertTrue(marker.exists())
        # Both were loaded before the file existed; neither may write it a second time.
        self.state_file.unlink()
        for state in (first, second):
            with self.assertRaises(runtime_repo.RuntimeStateLost):
                runtime_repo.save_runtime_state(cfg, state)
        # Starting over is an operator decision, and the message says how.
        with self.assertRaises(runtime_repo.RuntimeStateLost) as refused:
            runtime_repo.load_runtime_state(cfg)
        self.assertIn(str(marker), str(refused.exception))
        self.assertIn(str(runtime_repo.board_state_marker_path(self.status_file)), str(refused.exception))
        marker.unlink()
        # The one beside the board outlasts a lost directory, so it takes both.
        with self.assertRaises(runtime_repo.RuntimeStateLost):
            runtime_repo.load_runtime_state(cfg)
        runtime_repo.board_state_marker_path(self.status_file).unlink()
        self._r5_tick(cfg)
        self.assertEqual(self._r4_disk_workers(), {})

    def test_r7_finding3_resume_takes_the_seat_from_the_request(self) -> None:
        for owner, resumed in (("Claude", False), ("Claude2", True)):
            for kept in ("agent_id", "dispatch_agent"):
                with self.subTest(owner=owner, kept=kept):
                    cfg = self._r5_suspended(self._r7_reset())
                    state = runtime_repo.load_runtime_state(cfg)
                    worker = state["workers"]["run-a"]
                    worker["agent_id"] = None
                    if kept == "dispatch_agent":
                        worker["request_snapshot"]["agent_id"] = None
                    runtime_repo.save_runtime_state(cfg, state)
                    self._r5_command(cfg, "assign", ["UX5-ATTRIBUTION", owner, "Codex"])
                    with self._r5_resume() as spawned:
                        for _ in range(2):
                            self._r5_tick(cfg)
                    self.assertEqual(len(spawned), int(resumed))
                    self.assertEqual(
                        self._r4_disk_holders(), [("UX5-ATTRIBUTION", "claude2")] if resumed else []
                    )

    def test_r7_finding3_resume_needs_dispatch_eligibility(self) -> None:
        for task_id in ("UX5-ATTRIBUTION", "UX5-BONUS"):
            for eligible in (["Codex"], ["Claude2"]):
                with self.subTest(task_id=task_id, eligible=eligible):
                    cfg = self._r7_reset()
                    self.assertTrue(self.transfer(transfer_id=f"r7-f3-{task_id}-{eligible[0]}").ok)
                    self._r5_command(cfg, "assign", [task_id, "Claude2", "Claude"])
                    with mock.patch.object(self, "_r4_request", wraps=self._r4_request) as build:
                        build.side_effect = lambda _task, agent, **metadata: type(self)._r4_request(
                            self, task_id, agent, **{**metadata, "dispatch_task_id": task_id}
                        )
                        cfg = self._r5_suspended(cfg)
                    disk = json.loads(self.state_file.read_text(encoding="utf-8"))
                    disk["workers"]["run-a"]["task_id"] = task_id
                    self.write_runtime_state(disk)
                    approvals = json.loads(self.approval_file.read_text(encoding="utf-8"))
                    approvals["history"][0]["task_id"] = task_id
                    self.write_approval_queue(approvals)
                    self._r7_assign(cfg, task_id, "Claude2", "Claude", eligible_agents=eligible)
                    allowed = eligible == ["Claude2"]
                    with self._r5_resume() as spawned:
                        for _ in range(2):
                            self._r5_tick(cfg)
                    self.assertEqual(len(spawned), int(allowed))
                    self.assertEqual(
                        self._r4_disk_workers().get("run-a", {}).get("status") == "running", allowed
                    )
                    if not allowed:
                        with self._r4_delivery() as delivered:
                            ok, outcome, _ = self._r4_start(
                                cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(task_id, "claude2")
                            )
                        self.assertEqual((ok, outcome, delivered), (False, "dispatch_role_contract_changed", []))

    def test_r7_finding4_run_id_survives_a_failed_save(self) -> None:
        def report(outcome: str) -> str:
            return json.dumps({
                "outcome": outcome, "summary": "Late message", "task_status_written": None, "blocker": None,
                "verification": None,
            })

        for outcome, released in (("failed", False), ("blocked", True)):
            for same_copy in (False, True):
                with self.subTest(outcome=outcome, same_copy=same_copy):
                    cfg = self._r7_reset()
                    result_path = runtime.worker_result_path(cfg, "run-r4-lost")
                    result_path.unlink(missing_ok=True)
                    lease_id = self._r4_unknown_delivery(cfg)
                    record = runtime._launch_record_path(cfg, lease_id)
                    self._r5_command(
                        cfg, "blocker", ["UX5-ATTRIBUTION", "Closed by hand", "Claude"], AI_NAME="Claude2",
                        ORCH_RUN_ID=lease_id,
                    )
                    state = runtime_repo.load_runtime_state(cfg)
                    with (
                        mock.patch.object(runtime_repo, "write_json_if_changed", side_effect=OSError("disk full")),
                        self.assertRaises(OSError),
                    ):
                        self._r5_tick(cfg, state)
                    self.assertTrue(record.exists(), "the only place that knows the run id")
                    self.assertEqual(self._r4_disk_workers()[lease_id]["delivery_phase"], "delivering")
                    self.assertFalse(self.transfer(transfer_id=f"r7-f4-{outcome}-{same_copy}-0").ok)

                    result_path.write_text(report(outcome), encoding="utf-8")
                    self._r5_tick(cfg, state if same_copy else None)
                    self.assertFalse(record.exists())
                    self.assertEqual(self._r4_disk_workers()[lease_id]["launched_run_id"], "run-r4-lost")
                    self._r4_reload_and_save(cfg)
                    res = self.transfer(transfer_id=f"r7-f4-{outcome}-{same_copy}-1")
                    self.assertEqual(res.ok, released, res.error)

    def test_r7_finding4_unreadable_launch_record_keeps_the_lease(self) -> None:
        cfg = self._configure_board_for_r3()
        lease_id = self._r4_unknown_delivery(cfg)
        record = runtime._launch_record_path(cfg, lease_id)
        intact = record.read_bytes()
        self._r5_command(
            cfg, "blocker", ["UX5-ATTRIBUTION", "Closed by hand", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=lease_id
        )
        record.write_bytes(intact[: len(intact) // 2])
        for _ in range(2):
            self._r5_tick(cfg)
            self.assertEqual(self._r4_disk_workers()[lease_id]["delivery_phase"], "delivering")
        self.assertEqual(len([e for e in self.read_logs() if str(record) in str(e.get("message"))]), 1)
        record.write_bytes(intact)
        self._r5_tick(cfg)
        self.assertEqual(self._r4_disk_workers()[lease_id]["launched_run_id"], "run-r4-lost")

    def test_r7_finding5_line_breaks_never_reach_the_event_queue(self) -> None:
        directory = self.COMMISSIONS
        names = [f"獎{char}金.py" for char in map(chr, (0x2028, 0x2029, 0x85, 0x0A, 0x0B, 0x1C))]
        self.create_commissions_files(["keep.py", "獎金.py"])
        before = self.status_file.read_bytes()
        for name in names:
            with self.subTest(name=ascii(name)):
                for scopes, remaining in (([name], ["keep.py"]), (["keep.py"], [name])):
                    res = self.transfer(
                        scopes=[directory + item for item in scopes],
                        remaining_scopes={directory: [directory + item for item in remaining]},
                    )
                    self.assertFalse(res.ok)
                    self.assertIn("forbidden character", res.error)
                assigned = run_task_board_command(
                    self.config, "assign", ["UX5-NEW", "Claude2", "Claude"],
                    environ={"AI_NAME": "Supervisor", "TASK_METADATA_JSON": json.dumps({
                        "write_scopes": [f"docs/{name}"], "task_class": "implementation", "mutates_canonical": True,
                    })},
                )
                self.assertFalse(assigned.ok)
                self.assertEqual(self.status_file.read_bytes(), before)

        cfg = self._configure_board_for_r3()
        res = self.transfer(
            scopes=[directory + "獎金.py"], remaining_scopes={directory: [directory + "keep.py"]}, transfer_id="r7-f5"
        )
        self.assertTrue(res.ok, res.error)
        # Free text on the card reaches the same queue, and it may hold such characters.
        self._r5_command(cfg, "start", ["UX5-BONUS", "接手\u2028移交\u0085範圍\u2029。"], AI_NAME="Codex2")
        with self._r4_delivery() as delivered:
            state = runtime_repo.load_runtime_state(cfg)
            runtime.dispatch_ready_tasks(cfg, state, {"providers": {}})
            raw = [json.loads(line) for line in self.event_queue_file.read_bytes().split(b"\n") if line.strip()]
            self.assertEqual([e["event_id"] for e in runtime.load_event_queue(cfg)], [e["event_id"] for e in raw])
            runtime_repo.save_runtime_state(cfg, state)
            state = runtime_repo.load_runtime_state(cfg)
            runtime.process_queue(cfg, state, {"providers": {}})
            runtime_repo.save_runtime_state(cfg, state)
            self._r4_reload_and_save(cfg)
        bonus = [scopes for task_id, _, scopes in delivered if task_id == "UX5-BONUS"]
        self.assertEqual(len(bonus), 1)
        self.assertIn(directory + "獎金.py", bonus[0])

    def test_r7_finding6_provisioned_dependency_links_are_not_unsaved_work(self) -> None:
        cfg = self._configure_board_for_r3()
        excludes = self.root / "excludes"
        excludes.write_text("node_modules/\n", encoding="utf-8")
        self.make_git_worktree(".")
        subprocess.run(["git", "-C", str(self.root), "config", "core.excludesFile", str(excludes)], check=True)
        worktree = runtime.ensure_execution_workspace(cfg, self._r4_request("UX5-ATTRIBUTION", "claude2"), None)[0]
        self.assertNotEqual(worktree, self.root.resolve())
        for path in ("node_modules", "apps/admin/node_modules", "packages/ui/node_modules"):
            (self.root / path).mkdir(parents=True)
            (worktree / path).parent.mkdir(parents=True, exist_ok=True)
        runtime._provision_worktree_node_modules(self.root.resolve(), worktree)
        link = worktree / "apps/admin/node_modules"
        self.assertTrue(link.is_symlink())
        porcelain = subprocess.run(
            ["git", "-C", str(worktree), "status", "--porcelain", "-uall"], capture_output=True, text=True, check=True,
        ).stdout
        self.assertIn("?? apps/admin/node_modules", porcelain)

        target = os.readlink(link)
        elsewhere = self.root / "apps/other/node_modules"
        elsewhere.mkdir(parents=True)
        unsaved = worktree / "apps/admin/page.py"

        def relink(to) -> None:
            link.unlink()
            link.symlink_to(to)

        def replace_with_file() -> None:
            link.unlink()
            link.write_text("work\n", encoding="utf-8")

        def restore() -> None:
            unsaved.unlink(missing_ok=True)
            (worktree / "docs/node_modules").unlink(missing_ok=True)
            relink(target)

        def link_outside_the_managed_places() -> None:
            (worktree / "docs").mkdir(exist_ok=True)
            (worktree / "docs/node_modules").symlink_to(self.root / "docs/node_modules")

        for name, change in (
            ("another package", lambda: relink(elsewhere)),
            ("outside", lambda: relink("/tmp")),
            ("relative", lambda: relink("../../node_modules")),
            ("a file", replace_with_file),
            ("unsaved file beside it", lambda: unsaved.write_text("work\n", encoding="utf-8")),
            ("another place", link_outside_the_managed_places),
        ):
            with self.subTest(name=name):
                change()
                blocked = self.transfer(transfer_id="r7-f6")
                self.assertFalse(blocked.ok)
                self.assertIn("Unsaved uncommitted changes", blocked.error)
                restore()
        res = self.transfer(transfer_id="r7-f6")
        self.assertTrue(res.ok, res.error)


    # -- Round 8 -----------------------------------------------------------

    def _r8_refused(self, cfg: dict, command: str, args: list[str], **environ: str) -> str:
        before = self.status_file.read_bytes()
        res = run_task_board_command(cfg, command, args, environ={"AI_NAME": "Supervisor", **environ})
        self.assertFalse(res.ok, f"{command} must be refused")
        self.assertEqual(self.status_file.read_bytes(), before)
        return res.error

    def test_r8_finding1_ended_run_cannot_work_on(self) -> None:
        for name in ("own-receipt", "settled", "receipt-evicted"):
            with self.subTest(name=name):
                cfg = self._r7_reset()
                run_id = self._r6_reaped_inbox(cfg)
                reader = self._r7_reader(run_id)
                self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "Reading the inbox"], **reader)
                self._r5_command(cfg, "progress", ["UX5-ATTRIBUTION", "Halfway"], **reader)
                self._r5_command(cfg, "blocker", ["UX5-ATTRIBUTION", "Wait", "Claude"], **reader)
                if name != "own-receipt":
                    evidence = self._r5_tick(cfg)["maintenance"]["pruned_worker_evidence"][run_id]
                    self.assertEqual(evidence["settled_by_run_id"], run_id)
                if name == "receipt-evicted":
                    board = self.read_board()
                    board["tasks"][0]["worker_outcomes"].pop(run_id)
                    self.write_board(board)
                without_role = {"AI_NAME": "Claude2", "ORCH_RUN_ID": run_id}
                for identity in (reader, without_role):
                    for command, *rest in (
                        ("start", "Again"), ("progress", "More"), ("note", "More"), ("blocker", "Wait", "Claude"),
                        ("reopen", "More"),
                    ):
                        error = self._r8_refused(cfg, command, ["UX5-ATTRIBUTION", *rest], **identity)
                        self.assertIn(run_id, error)
                self.assertIn(run_id, self._r8_refused(cfg, "start", ["UX5-BONUS", "Again"], **without_role))

                # The card itself is free: a new run works on it, and the next grant excludes the old one.
                newer = {**reader, "ORCH_RUN_ID": "run-newer"}
                with self._r9_run(cfg, "run-newer"):
                    self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "New dispatch"], **newer)
                    self._r5_command(cfg, "progress", ["UX5-ATTRIBUTION", "New dispatch"], **newer)
                    self._r5_command(cfg, "blocker", ["UX5-ATTRIBUTION", "Other", "Claude"], **newer)
                self._r5_tick(cfg)
                res = self.transfer(transfer_id=f"r8-f1-{name}")
                self.assertTrue(res.ok, res.error)
                with self._r4_delivery(self.root / "wt-attribution") as delivered:
                    self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
                self.assertEqual([d[0] for d in delivered], ["UX5-BONUS"])
                self._r8_refused(cfg, "progress", ["UX5-ATTRIBUTION", "More"], **reader)

    def test_r8_finding1_lease_closed_by_hand_ends_the_launched_run(self) -> None:
        cfg = self._configure_board_for_r3()
        lease_id = self._r4_unknown_delivery(cfg)
        self._r5_command(
            cfg, "blocker", ["UX5-ATTRIBUTION", "Closed by hand", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=lease_id
        )
        launched = {"AI_NAME": "Claude2", "ORCH_RUN_ID": "run-r4-lost"}
        # Before the poll only the stamp ties the two together, afterwards the lease names the run.
        self._r8_refused(
            cfg, "start", ["UX5-ATTRIBUTION", "Again"], ORCH_DISPATCH_LEASE_ID=lease_id, **launched
        )
        self._r5_tick(cfg)
        self._r8_refused(cfg, "start", ["UX5-ATTRIBUTION", "Again"], **launched)

    def test_r8_finding1_running_process_may_continue_after_a_blocker(self) -> None:
        cfg = self._configure_board_for_r3()
        reader = self._r7_reader("run-live")
        for pid, allowed in ((os.getpid(), True), (2**22 + 1, False)):
            self.write_board(self.initial_board)
            self.write_runtime_state({"pending_handoff_keys": [], "workers": {"run-live": {
                "run_id": "run-live", "task_id": "UX5-ATTRIBUTION", "agent_id": "claude2", "status": "running",
                "pid": pid, "last_event_at": "2026-12-28T01:00:00Z",
            }}})
            self._r5_command(cfg, "blocker", ["UX5-ATTRIBUTION", "Wait", "Claude"], **reader)
            res = run_task_board_command(cfg, "start", ["UX5-ATTRIBUTION", "Unblocked"], environ=reader)
            self.assertEqual(res.ok, allowed, res.error)
            # The supervisor still reports what a finished process left behind.
            self._r5_command(
                cfg, "system-block", ["UX5-ATTRIBUTION", "Reported blocker"],
                AI_STATUS_PRODUCER="worker_result_recovery", ORCH_RUN_ID="run-live",
            )

    def test_r8_finding2_incomplete_state_file_is_never_completed_from_defaults(self) -> None:
        cfg = self._configure_board_for_r3()
        late = runtime_repo.load_runtime_state(cfg)
        run_id = self._r6_reaped_inbox(cfg)
        complete = json.loads(self.state_file.read_text(encoding="utf-8"))

        def without(*path: str) -> dict:
            document = deepcopy(complete)
            section = document
            for key in path[:-1]:
                section = section[key]
            del section[path[-1]]
            return document

        for name, document in (
            ("only a version", {"version": 6}), ("empty", {}), ("workers", without("workers")),
            ("null workers", {**complete, "workers": None}), ("queue", without("queue")),
            ("queue events", without("queue", "events")), ("maintenance", without("maintenance")),
            ("evidence", without("maintenance", "pruned_worker_evidence")),
        ):
            with self.subTest(name=name):
                self.write_raw_state(document)
                content = self.state_file.read_bytes()
                lease = {"run_id": "run-x", "task_id": "UX5-BONUS", "status": "running"}
                watcher = {"initialized_at": "2026-12-28T00:00:00Z", "watcher": {}, "seen_event_keys": {}}
                for write in (
                    lambda: runtime_repo.load_runtime_state(cfg),
                    lambda: self._r5_tick(cfg, late),
                    lambda: runtime_repo.save_runtime_state(cfg, late),
                    lambda: runtime_repo.save_runtime_state(cfg, {"workers": {}}),
                    lambda: runtime_repo.save_watcher_state(cfg, watcher),
                    lambda: runtime_repo.persist_worker_lease(cfg, late, "run-x", lease),
                    lambda: runtime_repo.release_worker_lease(cfg, late, "run-x"),
                    lambda: runtime.run_once(cfg, watch=True, quiet=True, manage_pid_file=False),
                ):
                    with self.assertRaises(runtime_repo.RuntimeStateLost):
                        write()
                with self._r4_delivery() as delivered:
                    for state in (late, {"workers": {}, "queue": {"events": {}}}):
                        ok, outcome, _ = self._r4_start(cfg, state, self._r4_request("UX5-BONUS", "codex2"))
                        self.assertEqual((ok, outcome), (False, "resource_admission:runtime_state_unreadable"))
                self.assertEqual(delivered, [])
                self.assertFalse(self.transfer(transfer_id=f"r8-f2-{name}").ok)
                self.assertEqual(self.state_file.read_bytes(), content, "nothing may be filled in")
        # Restored, the open delivery is known again.
        self.write_runtime_state(complete)
        self._r5_tick(cfg, late)
        self.assertIn(run_id, self.transfer(transfer_id="r8-f2").error)

    def test_r8_finding2_a_copy_that_lost_a_section_is_not_saved(self) -> None:
        cfg = self._configure_board_for_r3()
        run_id = self._r6_reaped_inbox(cfg)
        before = self.state_file.read_bytes()
        for section in ("workers", "queue", "maintenance"):
            with self.subTest(section=section):
                state = runtime_repo.load_runtime_state(cfg)
                del state[section]
                with self.assertRaises(runtime_repo.RuntimeStateLost):
                    runtime_repo.save_runtime_state(cfg, state)
                self.assertEqual(self.state_file.read_bytes(), before)
        self.assertIn(run_id, self.transfer(transfer_id="r8-f2-copy").error)

    def test_r8_finding2_state_from_an_older_release_is_still_migrated(self) -> None:
        cfg = self._configure_board_for_r3()
        # Written before pruned evidence existed, and never seen by this release.
        self.write_raw_state({"version": 6, "workers": {}, "queue": {"events": {}}, "maintenance": {}})
        state = self._r5_tick(cfg)
        self.assertEqual(state["workers"], {})
        self.assertTrue(self.transfer(transfer_id="r8-f2-old").ok)
        # A marker left by a crash mid-write says only that the file had been in use.
        runtime_repo.state_file_marker_path(self.state_file).write_text("", encoding="utf-8")
        self.write_raw_state({"provider_pauses": {}})
        with self.assertRaises(runtime_repo.RuntimeStateLost):
            runtime_repo.load_runtime_state(cfg)
        # A document no release ever saved has no history to lose; a versioned one had workers.
        runtime_repo.state_file_marker_path(self.state_file).unlink()
        runtime_repo.board_state_marker_path(self.status_file).unlink()
        self.write_raw_state({"version": 6})
        with self.assertRaises(runtime_repo.RuntimeStateLost):
            runtime_repo.load_runtime_state(cfg)
        self.write_raw_state({"provider_pauses": {}})
        self._r5_tick(cfg)
        # From now on the file has the section, so losing it is a fault.
        disk = json.loads(self.state_file.read_text(encoding="utf-8"))
        del disk["maintenance"]["pruned_worker_evidence"]
        self.write_raw_state(disk)
        with self.assertRaises(runtime_repo.RuntimeStateLost):
            runtime_repo.load_runtime_state(cfg)

    def _r8_watched(self) -> dict:
        cfg = self._r7_reset()
        self.make_git_worktree(".")
        cfg["events"].update(enqueue_runtime_events=True, watch_reviewer_changes=True)
        for agent in ("claude", "codex2"):
            cfg["agents"][agent]["adapter"] = "file_inbox"
        return cfg

    def _r8_scan(self, cfg: dict) -> list[dict]:
        with mock.patch.dict(os.environ, {"ORCH_STATUS_ROOT": str(self.root)}, clear=False):
            watch_events.run_scan(cfg, runtime_repo.load_runtime_state(cfg), replay=False)
        return runtime.load_event_queue(cfg)

    def _r8_process(self, cfg: dict) -> dict:
        state = runtime_repo.load_runtime_state(cfg)
        runtime.process_queue(cfg, state, {"providers": {}})
        runtime_repo.save_runtime_state(cfg, state)
        return state

    def _r8_branches(self) -> list[str]:
        return subprocess.run(
            ["git", "-C", str(self.root), "for-each-ref", "--format=%(refname:short)", "refs/heads"],
            capture_output=True, text=True, check=True,
        ).stdout.split()

    def test_r8_finding3_watcher_event_needs_the_seat_to_be_eligible_and_on_turn(self) -> None:
        for name, owner, reviewer, metadata, reason in (
            ("not eligible", "Claude", "Codex", {"eligible_agents": ["Codex"]}, "assignee_changed"),
            ("nothing to review", "Codex2", "Claude", {}, "reviewer_changed"),
            ("held", "Claude", "Codex", {"dispatch_hold_reason": "waiting"}, "assignee_changed"),
        ):
            with self.subTest(name=name):
                cfg = self._r8_watched()
                self.assertTrue(self.transfer(transfer_id=f"r8-f3-{name}").ok)
                self._r8_scan(cfg)
                self._r7_assign(cfg, "UX5-BONUS", owner, reviewer, **metadata)
                if name == "held":
                    board = self.read_board()
                    board["tasks"][1].update(metadata)
                    self.write_board(board)
                events = self._r8_scan(cfg)
                self.assertEqual([(e["reason"], e["target_agent"]) for e in events], [(reason, "claude")])
                # Straight to the delivery, and through the queue.
                ok, _outcome, _ = self._r4_start(
                    cfg, runtime_repo.load_runtime_state(cfg), runtime.build_request(cfg, events[0]),
                    queue_event_id=events[0]["event_id"], from_queue=True,
                )
                self.assertFalse(ok)
                state = self._r8_process(cfg)
                self.assertEqual(state["workers"], {})
                self.assertEqual(state["queue"]["events"][events[0]["event_id"]]["status"], "completed")
                self.assertNotIn("claude/ux5-bonus", self._r8_branches())

    def test_r8_finding3_seat_loses_eligibility_during_workspace_io(self) -> None:
        cfg = self._r8_watched()
        self._r8_scan(cfg)
        self._r7_assign(cfg, "UX5-BONUS", "Claude", "Codex")
        event = self._r8_scan(cfg)[0]

        def workspace(*_args):
            self._r7_assign(cfg, "UX5-BONUS", "Claude", "Codex", eligible_agents=["Codex"])
            return self.root, "dev", "dev", "existing_worktree"

        with self._r4_delivery() as delivered:
            runtime.ensure_execution_workspace.side_effect = workspace
            ok, outcome, _ = self._r4_start(
                cfg, runtime_repo.load_runtime_state(cfg), runtime.build_request(cfg, event)
            )
        self.assertEqual((ok, outcome, delivered), (False, "dispatch_role_contract_changed", []))

    def test_r8_finding3_eligible_owner_is_still_woken(self) -> None:
        cfg = self._r8_watched()
        self._r8_scan(cfg)
        self._r7_assign(cfg, "UX5-BONUS", "Claude", "Codex", eligible_agents=["Claude", "Codex"])
        self._r8_scan(cfg)
        worker = next(iter(self._r8_process(cfg)["workers"].values()))
        self.assertEqual((worker["agent_id"], worker["status"]), ("claude", "manual_pending"))
        self.assertFalse(runtime._worker_is_read_only(worker))
        self.assertEqual(worker["request_snapshot"]["metadata"]["dispatch_role"], "owner")

    def test_r8_finding3_reviewer_wakeup_is_a_read_only_review(self) -> None:
        # The frozen candidate, in a workspace of its own.
        cfg = self._r8_watched()
        candidate = subprocess.run(
            ["git", "-C", str(self.root), "rev-parse", "HEAD"], capture_output=True, text=True, check=True,
        ).stdout.strip()
        board = self.read_board()
        board["tasks"][1].update(
            status="review", candidate_sha=candidate, candidate_generation="gen-1", candidate_branch="feature/work"
        )
        self.write_board(board)
        self._r8_scan(cfg)
        board["tasks"][1]["reviewer"] = "Claude"
        self.write_board(board)
        self.assertEqual([e["reason"] for e in self._r8_scan(cfg)], ["reviewer_changed"])
        worker = next(iter(self._r8_process(cfg)["workers"].values()))
        self.assertEqual((worker["agent_id"], worker["status"]), ("claude", "manual_pending"))
        self.assertTrue(runtime._worker_is_read_only(worker))
        self.assertIn(worker["workspace_source"], {"created_review_worktree", "existing_review_worktree"})
        self.assertNotIn("claude/ux5-bonus", self._r8_branches())
        payload = Path(worker["payload_path"]).read_text(encoding="utf-8")
        self.assertIn(f"只能檢查鎖定 candidate `{candidate}`", payload)
        self.assertNotIn("anchor commit", payload)

    def _r8_acceptance(self, **changes) -> dict:
        """What the board records of a merged card that waits for its acceptance."""
        return {
            "status": "acceptance", "candidate_sha": "a" * 40, "reviewed_sha": "a" * 40, "ci_sha": "a" * 40,
            "ci_status": "success", "merge_sha": "b" * 40, "candidate_generation": "gen-src-1",
            "candidate_branch": "claude2/ux5-attribution",
            "candidate_review_handoff": {
                "owner": "Claude2", "reviewer": "Claude", "candidate_sha": "a" * 40,
                "candidate_generation": "gen-src-1", "candidate_branch": "claude2/ux5-attribution",
            },
            **changes,
        }

    def _r8_update_source(self, **fields) -> None:
        board = self.read_board()
        board["tasks"][0].update(fields)
        self.write_board(board)

    def test_r8_finding4_resume_needs_the_same_phase_and_candidate(self) -> None:
        for name, change in (
            ("acceptance", self._r8_acceptance()),
            ("new candidate", {"status": "in_progress", "candidate_sha": "c" * 40}),
            ("new generation", {"status": "in_progress", "candidate_generation": "gen-2"}),
            ("acceptance decision", {"status": "in_progress", "acceptance_review_request": {"state": "reopened"}}),
        ):
            with self.subTest(name=name):
                cfg = self._r7_reset()
                self.assertTrue(self.transfer(transfer_id=f"r8-f4-{name}").ok)
                cfg = self._r5_suspended(cfg)
                self._r8_update_source(**change)
                with self._r5_resume() as spawned:
                    for _ in range(2):
                        self._r5_tick(cfg)
                self.assertEqual(spawned, [])
                self.assertNotEqual(self._r4_disk_workers().get("run-a", {}).get("status"), "running")

    def test_r8_finding4_approval_still_resumes_the_attempt_it_belongs_to(self) -> None:
        # The owner's own start moves the card from ready to in progress; that is the same phase.
        cfg = self._r5_suspended(self._configure_board_for_r3())
        self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "Working"], AI_NAME="Claude2")
        with self._r5_resume() as spawned:
            for _ in range(2):
                self._r5_tick(cfg)
        self.assertEqual(len(spawned), 1)
        self.assertEqual(self._r4_disk_workers()["run-a"]["status"], "running")

        # An acceptance attempt resumes too, as long as it is about the same merge.
        for merge_sha, access, resumed in (("b", "evidence_only", 1), ("d", "evidence_only", 0), ("b", None, 0)):
            with self.subTest(merge_sha=merge_sha, access=access):
                cfg = self._r7_reset()
                self._r8_update_source(**self._r8_acceptance())
                with mock.patch.object(self, "_r4_request", wraps=self._r4_request) as build:
                    def request(task_id, agent, **metadata):
                        made = type(self)._r4_request(
                            self, task_id, agent, dispatch_access=access, dispatch_merge_sha="b" * 40, **metadata
                        )
                        made.reason = "acceptance_ready_dispatch"
                        return made
                    build.side_effect = request
                    cfg = self._r5_suspended(cfg)
                self._r8_update_source(merge_sha=merge_sha * 40)
                with self._r5_resume() as spawned:
                    for _ in range(2):
                        self._r5_tick(cfg)
                self.assertEqual(len(spawned), resumed)

    def test_r8_finding5_late_poll_keeps_the_recovered_run_id(self) -> None:
        failed = json.dumps({
            "outcome": "failed", "summary": "Late message", "task_status_written": None, "blocker": None,
            "verification": None,
        })
        for order in ((0, 1), (1, 0)):
            with self.subTest(order=order):
                cfg = self._r7_reset()
                result_path = runtime.worker_result_path(cfg, "run-r4-lost")
                result_path.unlink(missing_ok=True)
                lease_id = self._r4_unknown_delivery(cfg)
                self._r5_command(
                    cfg, "blocker", ["UX5-ATTRIBUTION", "Closed by hand", "Claude"], AI_NAME="Claude2",
                    ORCH_RUN_ID=lease_id,
                )
                copies = [runtime_repo.load_runtime_state(cfg) for _ in range(2)]
                self._r5_tick(cfg, copies[order[0]])
                self.assertEqual(self._r4_disk_workers()[lease_id]["launched_run_id"], "run-r4-lost")
                result_path.write_text(failed, encoding="utf-8")
                self.assertFalse(self.transfer(transfer_id="r8-f5-0").ok)
                self._r5_tick(cfg, copies[order[1]])
                self.assertEqual(self._r4_disk_workers()[lease_id]["launched_run_id"], "run-r4-lost")
                self._r4_reload_and_save(cfg)
                for copy in copies:
                    self._r5_tick(cfg, copy)
                res = self.transfer(transfer_id="r8-f5-1")
                self.assertFalse(res.ok, "the failed result still has to be looked at")
                self.assertIn("run-r4-lost", res.error + str(result_path))

    def test_r8_finding5_replaced_lease_is_not_revived(self) -> None:
        from adapters.file_inbox import FileInboxAdapter

        for late_first in (False, True):
            with self.subTest(late_first=late_first):
                cfg = self._r7_reset()
                late: list[dict] = []
                inbox = FileInboxAdapter(config=cfg, provider_capabilities={})

                def deliver(req):
                    late.append(runtime_repo.load_runtime_state(cfg))
                    return inbox.deliver(req)

                with self._r4_delivery(self.make_git_worktree()[0], deliver):
                    ok, run_id, _ = self._r4_start(
                        cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-ATTRIBUTION", "claude2")
                    )
                self.assertTrue(ok, run_id)
                lease_id = next(iter(late[0]["workers"]))
                self.assertNotEqual(lease_id, run_id)
                if late_first:
                    self._r5_tick(cfg, late[0])
                    self.assertEqual(list(self._r4_disk_workers()), [run_id])
                    self.assertIn(run_id, self.transfer(transfer_id="r8-f5-open").error)
                self._r5_command(
                    cfg, "blocker", ["UX5-ATTRIBUTION", "Done", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=run_id
                )
                self._r5_tick(cfg)
                self._r5_tick(cfg, late[0])
                self.assertNotIn(lease_id, late[0]["workers"])
                self._r5_tick(cfg)
                self.assertEqual(self._r4_disk_workers(), {})
                res = self.transfer(transfer_id=f"r8-f5-closed-{late_first}")
                self.assertTrue(res.ok, res.error)

    def test_r8_finding6_anything_still_open_to_a_decision_blocks(self) -> None:
        import approval_queue

        cfg = self._configure_board_for_r3()
        for task_id in ("UX5-ATTRIBUTION", "UX5-BONUS"):
            for fields in (
                {"status": "approved"}, {"status": "resolved", "decision": "allow"}, {"status": "pending"},
                {"status": "denied"},
            ):
                with self.subTest(task_id=task_id, fields=fields):
                    approval = approval_queue.create_approval(
                        cfg, {"task_id": task_id, "provider": "codex", "tool_name": "test", **fields}
                    )
                    res = self.transfer(transfer_id="r8-f6")
                    self.assertFalse(res.ok, "it can still be decided")
                    self.assertIn(task_id, res.error)
                    approval_queue.resolve_approval(cfg, approval["approval_id"], decision="deny")
        # Without a card nobody can tell whose it is.
        stray = approval_queue.create_approval(cfg, {"provider": "codex", "tool_name": "test", "status": "approved"})
        self.assertFalse(self.transfer(transfer_id="r8-f6").ok)
        approval_queue.resolve_approval(cfg, stray["approval_id"], decision="deny")
        # Another card's entry does not matter, and neither does anything decided.
        approval_queue.create_approval(
            cfg, {"task_id": "OTHER", "provider": "codex", "tool_name": "test", "status": "approved"}
        )
        self.assertEqual(len(json.loads(self.approval_file.read_text(encoding="utf-8"))["history"]), 9)
        res = self.transfer(transfer_id="r8-f6")
        self.assertTrue(res.ok, res.error)

    def test_r8_finding7_moved_registered_worktree_is_unaccounted_work(self) -> None:
        for task_id, agent in (("UX5-ATTRIBUTION", "claude2"), ("UX5-BONUS", "codex2")):
            with self.subTest(task_id=task_id):
                cfg = self._r7_reset()
                self.make_git_worktree(".")
                worktree = runtime.ensure_execution_workspace(cfg, self._r4_request(task_id, agent), None)[0]
                unsaved = worktree / "unsaved.py"
                unsaved.write_text("work\n", encoding="utf-8")
                self.assertFalse(self.transfer(transfer_id="r8-f7").ok)
                aside = worktree.with_name("moved-elsewhere")
                worktree.rename(aside)
                res = self.transfer(transfer_id="r8-f7")
                self.assertFalse(res.ok, "nobody knows what the missing worktree holds")
                self.assertIn(str(worktree), res.error)
                aside.rename(worktree)
                unsaved.unlink()
                res = self.transfer(transfer_id=f"r8-f7-{task_id}")
                self.assertTrue(res.ok, res.error)
                subprocess.run(
                    ["git", "-C", str(self.root), "worktree", "remove", str(worktree)], check=True, capture_output=True,
                )


    # -- Round 9 -----------------------------------------------------------

    def _r9_lease(self, cfg: dict, run_id: str, task_id: str = "UX5-ATTRIBUTION", **fields) -> None:
        """Put a running lease for ``run_id`` on disk, or change the one that is there."""
        state = runtime_repo.load_runtime_state(cfg)
        if run_id not in state["workers"]:
            state.opened.add(run_id)  # As a dispatch does; no other save adds a run.
        lease = state["workers"].setdefault(run_id, {
            "run_id": run_id, "task_id": task_id, "agent_id": "claude2", "mode": "codex", "status": "running",
            "pid": os.getpid(), "last_event_at": "2026-12-28T01:00:00Z",
            "request_snapshot": {"task_id": task_id, "metadata": {"task": self.read_task(task_id)}},
        })
        lease.update(fields)
        runtime_repo.save_runtime_state(cfg, state)

    def _r9_end_lease(self, cfg: dict, run_id: str) -> None:
        self._r9_lease(cfg, run_id, status="completed", pid=None, completed_at="2026-12-28T02:00:00Z")

    @contextmanager
    def _r9_run(self, cfg: dict, run_id: str, task_id: str = "UX5-ATTRIBUTION"):
        """Another attempt with a process of its own; its lease ends with the block."""
        self._r9_lease(cfg, run_id, task_id)
        yield
        self._r9_end_lease(cfg, run_id)

    def _r9_settled_inbox(self, cfg: dict) -> dict[str, str]:
        """A's inbox run after it reported its end; returns the identity its old reader still has."""
        run_id = self._r6_reaped_inbox(cfg)
        reader = self._r7_reader(run_id)
        self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "Reading the inbox"], **reader)
        self._r5_command(cfg, "blocker", ["UX5-ATTRIBUTION", "Wait", "Claude"], **reader)
        evidence = self._r5_tick(cfg)["maintenance"]["pruned_worker_evidence"][run_id]
        self.assertEqual(evidence["settled_by_run_id"], run_id)
        return reader

    def test_r9_finding1_ended_run_stays_ended_after_both_histories_dropped_it(self) -> None:
        cfg = self._r7_reset()
        reader = self._r9_settled_inbox(cfg)
        run_id = reader["ORCH_RUN_ID"]
        res = self.transfer(transfer_id="r9-f1")
        self.assertTrue(res.ok, res.error)
        with self._r4_delivery(self.root / "wt-attribution") as delivered:
            self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
            self.assertEqual([d[0] for d in delivered], ["UX5-BONUS"])

            for number in range(32):
                newer = f"run-newer-{number}"
                with self._r9_run(cfg, newer):
                    self._r5_command(
                        cfg, "progress", ["UX5-ATTRIBUTION", "More"], AI_NAME="Claude2", ORCH_RUN_ID=newer
                    )
            self.assertNotIn(run_id, self.read_task("UX5-ATTRIBUTION")["worker_outcomes"])
            state = runtime_repo.load_runtime_state(cfg)
            for number in range(200):
                state["workers"][f"other-{number}"] = {
                    "task_id": "OTHER", "status": "completed", "mode": "codex",
                    "request_snapshot": {"task_id": "OTHER"}, "completed_at": runtime.utc_now(),
                }
            runtime_repo.prune_worker_records(state)
            runtime_repo.save_runtime_state(cfg, state)
            self.assertNotIn(run_id, self.state_file.read_text(encoding="utf-8"))

            without_role = {"AI_NAME": "Claude2", "ORCH_RUN_ID": run_id}
            for identity in (reader, without_role, {**reader, "ORCH_DISPATCH_LEASE_ID": run_id}):
                for command, *rest in (
                    ("start", "Again"), ("progress", "More"), ("note", "More"), ("blocker", "Wait", "Claude"),
                ):
                    self.assertIn(
                        run_id, self._r8_refused(cfg, command, ["UX5-ATTRIBUTION", *rest], **identity)
                    )
            self.assertIn(run_id, self._r8_refused(cfg, "start", ["UX5-BONUS", "Again"], **without_role))

            # A new dispatch brings its own lease and works.
            self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "Go on"], AI_NAME="Claude2")
            self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
            self.assertEqual([d[0] for d in delivered], ["UX5-BONUS", "UX5-ATTRIBUTION"])
            self.assertFalse(any(scopes_overlap(self.COMMISSIONS, scope) for scope in delivered[1][2]))
            fresh = next(r for r, w in self._r4_disk_workers().items() if w["task_id"] == "UX5-ATTRIBUTION")
            self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "New dispatch"], **{**reader, "ORCH_RUN_ID": fresh})
            self._r5_command(cfg, "progress", ["UX5-ATTRIBUTION", "Working"], **{**reader, "ORCH_RUN_ID": fresh})

    def test_r9_finding1_a_run_needs_a_lease_and_only_for_its_own_card(self) -> None:
        cfg = self._configure_board_for_r3()
        unknown = {"AI_NAME": "Claude2", "ORCH_RUN_ID": "run-unknown"}
        self.assertIn("run-unknown", self._r8_refused(cfg, "start", ["UX5-ATTRIBUTION", "Hello"], **unknown))
        # Even without a role in its environment, the lease says which card it is for.
        self._r9_lease(cfg, "run-leased", request_snapshot={
            "task_id": "UX5-ATTRIBUTION", "reason": "owned_ready_dispatch",
            "metadata": {"dispatch_role": "owner", "dispatch_task_id": "UX5-ATTRIBUTION"},
        })
        leased = {"AI_NAME": "Claude2", "ORCH_RUN_ID": "run-leased"}
        self.assertIn(
            "different task", self._r8_refused(cfg, "start", ["UX5-BONUS", "Hello"], **{**leased, "AI_NAME": "Codex2"})
        )
        self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "Hello"], **leased)

        # Whether a run still has its lease cannot be told from a state file nobody can read.
        content = self.state_file.read_bytes()
        for broken in (content + b"\n" + content, b"", None):
            with self.subTest(broken=broken and len(broken)):
                self.state_file.unlink() if broken is None else self.state_file.write_bytes(broken)
                self._r8_refused(cfg, "progress", ["UX5-ATTRIBUTION", "More"], **leased)
        self.state_file.write_bytes(content)
        self._r5_command(cfg, "progress", ["UX5-ATTRIBUTION", "More"], **leased)
        # Someone at the keyboard has no run, and needs none.
        self._r5_command(cfg, "note", ["UX5-ATTRIBUTION", "By hand"], AI_NAME="Claude2")

    def test_r9_finding1_a_chair_run_has_its_lease_before_its_first_command(self) -> None:
        cfg = self._configure_board_for_r3()
        request = runtime.DeliveryRequest(
            agent_id="claude2", provider="claude", delivery_mode="codex", message="Review the board", task_id=None,
            reason="chair_review", metadata={"control_role": "chair", "mode": "coordination"},
        )
        seen: list[bool] = []

        def deliver(_req):
            # Whatever the new process writes to the board has to wait for its lease.
            seen.append(self._r9_board_is_locked())
            return DeliveryResult(True, "codex", "claude2", "claude2", True, False, run_id="run-chair", pid=os.getpid())

        with self._r4_delivery(deliver=deliver):
            ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
        self.assertEqual((ok, outcome, seen), (True, "run-chair", [True]))
        self._r5_command(cfg, "note", ["UX5-BONUS", "Looked at it"], AI_NAME="Claude2", ORCH_RUN_ID="run-chair")

    def _r9_board_is_locked(self) -> bool:
        import fcntl

        with task_board_lock_path(self.status_file).open("a+") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(handle, fcntl.LOCK_UN)
            return False

    def _r9_assert_state_refused(self, cfg: dict, late: dict, transfer_id: str) -> None:
        """Nothing loads, saves, dispatches or transfers on this state file, and nothing changes it."""
        content = self.state_file.read_bytes()
        lease = {"run_id": "run-x", "task_id": "UX5-BONUS", "status": "running"}
        watcher = {"initialized_at": "2026-12-28T00:00:00Z", "watcher": {}, "seen_event_keys": {}}
        for write in (
            lambda: runtime_repo.load_runtime_state(cfg),
            lambda: self._r5_tick(cfg),
            lambda: self._r5_tick(cfg, late),
            lambda: runtime_repo.save_runtime_state(cfg, late),
            lambda: runtime_repo.save_runtime_state(cfg, {"workers": {}}),
            lambda: runtime_repo.save_watcher_state(cfg, watcher),
            lambda: runtime_repo.persist_worker_lease(cfg, late, "run-x", lease),
            lambda: runtime_repo.release_worker_lease(cfg, late, "run-x"),
            lambda: runtime.run_once(cfg, watch=True, quiet=True, manage_pid_file=False),
        ):
            with self.assertRaises(runtime_repo.RuntimeStateLost):
                write()
        with self._r4_delivery() as delivered:
            for state in (late, {"workers": {}, "queue": {"events": {}}}):
                ok, outcome, _ = self._r4_start(cfg, state, self._r4_request("UX5-BONUS", "codex2"))
                self.assertEqual((ok, outcome), (False, "resource_admission:runtime_state_unreadable"))
        self.assertEqual(delivered, [])
        self.assertFalse(self.transfer(transfer_id=transfer_id).ok)
        self.assertEqual(self.state_file.read_bytes(), content, "the file is the only record of its leases")

    def test_r9_finding2_state_file_with_two_documents_is_refused_everywhere(self) -> None:
        cfg = self._configure_board_for_r3()
        late = runtime_repo.load_runtime_state(cfg)
        self._r4_reload_and_save(cfg)
        without_run = self.state_file.read_text(encoding="utf-8")
        run_id = self._r6_reaped_inbox(cfg)
        with_run = self.state_file.read_text(encoding="utf-8")
        for name, content in (
            ("older first", f"{without_run}\n{with_run}"), ("newer first", f"{with_run}\n{without_run}"),
            ("no line break", without_run.strip() + with_run.strip()), ("a list behind it", f"{without_run}[]"),
            ("cut off", with_run[: len(with_run) // 2]), ("commented", f"// restored\n{with_run}"),
            ("not text", None), ("a list", "[]"), ("a repeated section", '{"workers": {}, ' + with_run.lstrip()[1:]),
        ):
            with self.subTest(name=name):
                self.state_file.write_bytes(b"\xff\xfe{}" if content is None else content.encode("utf-8"))
                self._r9_assert_state_refused(cfg, late, f"r9-f2-{name}")
                self._r8_refused(cfg, "start", ["UX5-ATTRIBUTION", "Again"], **self._r7_reader(run_id))
        self.state_file.write_text(with_run, encoding="utf-8")
        self._r5_tick(cfg, late)
        self.assertIn(run_id, self.transfer(transfer_id="r9-f2").error)

    def _r9_without_board(self, how: str):
        """Take the board away; returns what brings it back."""
        content = self.status_file.read_bytes()
        if how == "missing":
            self.status_file.unlink()
        elif how == "empty":
            self.write_board({**self.read_board(), "tasks": []})
        else:
            board = self.read_board()
            self.write_board({**board, "tasks": [t for t in board["tasks"] if t["id"] != "UX5-BONUS"]})
        return lambda: self.status_file.write_bytes(content)

    def _r9_reviewer_event(self, cfg: dict, transfer_id: str) -> dict:
        self.assertTrue(self.transfer(transfer_id=transfer_id).ok)
        self._r8_scan(cfg)
        self._r7_assign(cfg, "UX5-BONUS", "Codex2", "Claude")
        events = self._r8_scan(cfg)
        self.assertEqual([e["reason"] for e in events], ["reviewer_changed"])
        return events[0]

    def test_r9_finding3_watcher_event_is_not_delivered_without_its_card(self) -> None:
        for how in ("missing", "empty", "card gone"):
            with self.subTest(how=how):
                cfg = self._r8_watched()
                event = self._r9_reviewer_event(cfg, f"r9-f3-{how}")
                restore = self._r9_without_board(how)
                for queue_event_id in (event["event_id"], None):
                    ok, outcome, _ = self._r4_start(
                        cfg, runtime_repo.load_runtime_state(cfg), runtime.build_request(cfg, event),
                        queue_event_id=queue_event_id, from_queue=queue_event_id is not None,
                    )
                    self.assertFalse(ok, outcome)
                self.assertEqual(self._r8_process(cfg)["workers"], {})
                # Nothing new is queued for a card that is not there.
                self.assertFalse(watch_events.queue_delivery_event(cfg, {
                    "key": "again", "task_id": "UX5-BONUS", "target_agent": "Claude", "reason": "reviewer_changed",
                    "task": event["metadata"]["task"],
                }))
                self.assertEqual(len(runtime.load_event_queue(cfg)), 1)
                self.assertNotIn("claude/ux5-bonus", self._r8_branches())
                restore()

    def test_r9_finding3_board_vanishes_during_workspace_io(self) -> None:
        for how in ("missing", "empty", "card gone"):
            with self.subTest(how=how):
                cfg = self._r8_watched()
                self._r8_scan(cfg)
                self._r7_assign(cfg, "UX5-BONUS", "Claude", "Codex")
                request = runtime.build_request(cfg, self._r8_scan(cfg)[0])
                state = runtime_repo.load_runtime_state(cfg)

                def workspace(*_args):
                    self._r9_without_board(how)
                    return self.root, "dev", "dev", "existing_worktree"

                with self._r4_delivery() as delivered:
                    runtime.ensure_execution_workspace.side_effect = workspace
                    ok, outcome, _ = self._r4_start(cfg, state, request)
                self.assertEqual((ok, delivered), (False, []), outcome)

    def test_r9_finding3_retry_waits_for_the_board(self) -> None:
        cfg = self._r8_watched()
        self._r8_scan(cfg)
        self._r7_assign(cfg, "UX5-BONUS", "Claude", "Codex")
        self._r8_scan(cfg)
        run_id = next(iter(self._r8_process(cfg)["workers"]))
        state = runtime_repo.load_runtime_state(cfg)
        state["workers"][run_id].update(status="retry_backoff", next_retry_at="2020-01-01T00:00:00Z")
        for how in ("missing", "empty", "card gone"):
            with self.subTest(how=how), self._r4_delivery() as delivered:
                attempt = deepcopy(state)
                restore = self._r9_without_board(how)
                runtime.retry_due_workers(cfg, attempt, {"providers": {}}, datetime.now(timezone.utc))
                self.assertEqual(delivered, [])
                self.assertEqual(list(attempt["workers"]), [run_id])
                self.assertEqual(
                    attempt["workers"][run_id]["status"], "retry_backoff" if how == "missing" else "failed"
                )
                restore()

    def test_r9_finding3_pending_review_outlasts_a_missing_board(self) -> None:
        for how in ("missing", "empty"):
            with self.subTest(how=how):
                cfg = self._r8_watched()
                candidate = subprocess.run(
                    ["git", "-C", str(self.root), "rev-parse", "HEAD"], capture_output=True, text=True, check=True,
                ).stdout.strip()
                board = self.read_board()
                board["tasks"][1].update(
                    status="review", candidate_sha=candidate, candidate_generation="gen-1",
                    candidate_branch="feature/work",
                )
                self.write_board(board)
                self._r8_scan(cfg)
                board["tasks"][1]["reviewer"] = "Claude"
                self.write_board(board)
                event = self._r8_scan(cfg)[0]
                restore = self._r9_without_board(how)
                state = self._r8_process(cfg)
                self.assertEqual(state["workers"], {})
                record = state["queue"]["events"][event["event_id"]]
                self.assertEqual(
                    (record["status"], record["error"]), ("waiting_capacity", "resource_admission:board_unreadable")
                )
                if how == "missing":
                    # The scan must not take the missing file for a board without cards.
                    self._r8_scan(cfg)
                    snapshots = runtime_repo.load_runtime_state(cfg)["watcher"]["task_snapshots"]
                    self.assertEqual(snapshots["UX5-BONUS"]["reviewer"], "Claude")
                restore()
                state = runtime_repo.load_runtime_state(cfg)
                state["queue"]["events"][event["event_id"]]["next_retry_at"] = "2020-01-01T00:00:00Z"
                runtime_repo.save_runtime_state(cfg, state)
                worker = next(iter(self._r8_process(cfg)["workers"].values()))
                self.assertEqual((worker["agent_id"], worker["status"]), ("claude", "manual_pending"))
                self.assertTrue(runtime._worker_is_read_only(worker))

    def _r9_resumable(self, **snapshot) -> tuple[dict, Path]:
        """A's approved attempt with the worker record a real delivery leaves, on a board where Claude2 owns B too."""
        cfg = self._r7_reset()
        self._r7_assign(cfg, "UX5-BONUS", "Claude2", "Claude")
        self.make_git_worktree(".")
        res = self.transfer(transfer_id=f"r9-f4-{len(self.read_logs())}")
        self.assertTrue(res.ok, res.error)
        worktree = runtime.ensure_execution_workspace(cfg, self._r4_request("UX5-ATTRIBUTION", "claude2"), None)[0]
        cfg = self._r5_suspended(cfg)
        state = json.loads(self.state_file.read_text(encoding="utf-8"))
        worker = state["workers"]["run-a"]
        worker.update(workspace_root=str(worktree), metadata={"execution": "local", "worker_unit": "unit.service"})
        worker["request_snapshot"]["metadata"].update({
            "workspace_root": str(worktree), "task_branch": "claude2/ux5-attribution", "dispatch_candidate_sha": "",
            "dispatch_candidate_generation": "", **snapshot,
        })
        self.write_runtime_state(state)
        return cfg, worktree

    @contextmanager
    def _r9_resume(self):
        """Resume with the real identity stamping; yields what each process was started with."""
        import common as common_mod

        started: list[dict] = []

        def spawn(_command, **kwargs):
            started.append(kwargs)
            return mock.Mock(), None

        with self._r5_resume():
            runtime.apply_worker_unit_env.side_effect = common_mod.apply_worker_unit_env
            runtime.spawn_background_process.side_effect = spawn
            yield started

    def test_r9_finding4_resumed_attempt_keeps_identity_and_workspace(self) -> None:
        for name, snapshot in (("complete", {}), ("from an older release", {"dispatch_role": None, "dispatch_agent": None})):
            with self.subTest(name=name):
                cfg, worktree = self._r9_resumable(**snapshot)
                with self._r9_resume() as started:
                    self._r5_tick(cfg)
                self.assertEqual(len(started), 1)
                env = started[0]["env"]
                self.assertEqual(Path(started[0]["cwd"]).resolve(), worktree.resolve())
                self.assertEqual(
                    [env.get(f"ORCH_DISPATCH_{key}") for key in ("ROLE", "TASK_ID", "AGENT")],
                    ["owner", "UX5-ATTRIBUTION", "Claude2"],
                )
                self.assertEqual(Path(env["ORCH_WORKSPACE_ROOT"]).resolve(), worktree.resolve())
                self.assertEqual(env["ORCH_TASK_BRANCH"], "claude2/ux5-attribution")
                self.assertEqual(Path(env["ORCH_STATUS_ROOT"]).resolve(), self.root.resolve())
                resumed = {key: value for key, value in env.items() if key.startswith("ORCH_")}
                resumed.update(AI_NAME="Claude2")
                for command in ("start", "progress"):
                    self._r8_refused(cfg, command, ["UX5-BONUS", "Not mine"], **resumed)
                    self._r5_command(cfg, command, ["UX5-ATTRIBUTION", "Going on"], **resumed)
                self.assertNotIn("run-a", self.read_task("UX5-BONUS").get("worker_outcomes") or {})
                self.assertIn("run-a", self.read_task("UX5-ATTRIBUTION")["worker_outcomes"])

    def test_r9_finding4_candidate_and_access_are_restored_too(self) -> None:
        cfg, _ = self._r9_resumable(dispatch_candidate_sha="c" * 40, dispatch_candidate_generation="gen-7")
        cfg["providers"]["claude"]["runtime"].update(
            execution="cloud", cloud={"environment_id": "env-1", "repo_url": "https://example.invalid/repo"}
        )
        state = json.loads(self.state_file.read_text(encoding="utf-8"))
        state["workers"]["run-a"]["metadata"]["execution"] = "cloud_relay"
        self.write_runtime_state(state)
        with self._r9_resume() as started:
            self._r5_tick(cfg)
        env = started[0]["env"]
        self.assertEqual(env["ORCH_DISPATCH_CANDIDATE_SHA"], "c" * 40)
        self.assertEqual(env["ORCH_DISPATCH_CANDIDATE_GENERATION"], "gen-7")
        # The marker is what keeps a relay from editing files here.
        self.assertEqual((env["ORCH_EXECUTION"], env["ORCH_CLOUD_ENVIRONMENT_ID"]), ("cloud_relay", "env-1"))

    def test_r9_finding4_no_resume_without_the_workspace(self) -> None:
        cfg, worktree = self._r9_resumable()
        worktree.rename(worktree.with_name("moved-elsewhere"))
        with self._r9_resume() as started:
            for _ in range(2):
                self._r5_tick(cfg)
        self.assertEqual(started, [])
        self.assertNotEqual(self._r4_disk_workers().get("run-a", {}).get("status"), "running")

    def test_r9_finding5_an_approval_must_belong_to_one_known_card(self) -> None:
        import approval_queue

        cfg = self._r7_reset()
        reader = self._r9_settled_inbox(cfg)
        ended = reader["ORCH_RUN_ID"]
        state = runtime_repo.load_runtime_state(cfg)
        state["workers"].update({
            "m": {"run_id": "m", "status": "completed", "mode": "codex"},
            "other": {"run_id": "other", "status": "completed", "mode": "codex", "task_id": "OTHER"},
            "torn": {
                "run_id": "torn", "status": "completed", "mode": "codex", "task_id": "OTHER",
                "request_snapshot": {"task_id": "THIRD"},
            },
        })
        # Loading drops finished records without a card, so keep them on disk only.
        self.write_runtime_state(json.loads(json.dumps(state)))
        self.assertIn("m", self._r4_disk_workers())
        for name, allowed, fields in (
            ("worker without a card", False, {"worker_run_id": "m"}),
            ("unknown worker", False, {"worker_run_id": "nobody"}),
            ("neither", False, {}),
            ("ended run of the source under another card", False, {"task_id": "OTHER", "worker_run_id": ended}),
            ("ended run of the source", False, {"worker_run_id": ended}),
            ("another card than its worker's", False, {"task_id": "THIRD", "worker_run_id": "other"}),
            ("worker with two cards", False, {"worker_run_id": "torn"}),
            ("another card", True, {"task_id": "OTHER"}),
            ("another card and its worker", True, {"task_id": "OTHER", "worker_run_id": "other"}),
            ("another card through its worker", True, {"worker_run_id": "other"}),
        ):
            with self.subTest(name=name):
                board = self.status_file.read_bytes()
                approval = approval_queue.create_approval(cfg, {"provider": "codex", "tool_name": "test", **fields})
                res = self.transfer(transfer_id=f"r9-f5-{name}")
                self.assertEqual(res.ok, allowed, res.error)
                if not allowed:
                    self.assertIn("approval", res.error)
                self.status_file.write_bytes(board)
                approval_queue.resolve_approval(cfg, approval["approval_id"], decision="deny")

    def test_r9_finding6_a_merge_does_not_account_for_later_work(self) -> None:
        for detached in (False, True):
            with self.subTest(detached=detached):
                cfg = self._r7_reset()
                _, sha = self.make_git_worktree(".")

                def git(*args: str) -> None:
                    subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

                if detached:
                    # Found through the attempt that worked in it; neither its name nor a branch tells.
                    worktree = self.root / ".artifacts" / "scratch-copy"
                    git("worktree", "add", "--detach", str(worktree))
                    self._r9_lease(cfg, "run-merged", workspace_root=str(worktree))
                    self._r9_end_lease(cfg, "run-merged")
                else:
                    worktree = runtime.ensure_execution_workspace(
                        cfg, self._r4_request("UX5-ATTRIBUTION", "claude2"), None
                    )[0]
                acceptance = self._r8_acceptance(**dict.fromkeys(("candidate_sha", "reviewed_sha", "ci_sha", "merge_sha"), sha))
                acceptance["candidate_review_handoff"]["candidate_sha"] = sha
                self._r8_update_source(**acceptance)
                later = worktree / self.COMMISSIONS / "later.py"
                later.parent.mkdir(parents=True)
                later.write_text("work\n", encoding="utf-8")
                self.assertFalse(self.transfer(transfer_id="r9-f6-0").ok)
                aside = worktree.with_name("moved-elsewhere")
                worktree.rename(aside)
                res = self.transfer(transfer_id="r9-f6-1")
                self.assertFalse(res.ok, "the merge does not contain what was written after it")
                self.assertIn(str(worktree), res.error)
                # Cleaned up the regular way, there is nothing left to account for.
                aside.rename(worktree)
                later.unlink()
                git("worktree", "remove", str(worktree))
                res = self.transfer(transfer_id=f"r9-f6-{detached}")
                self.assertTrue(res.ok, res.error)

    def test_r9_finding7_directory_links_are_part_of_a_split(self) -> None:
        directory = self.COMMISSIONS
        self.make_git_worktree(".")
        commissions = self.create_commissions_files(["calc.py", "keep.py"])
        for name in ("shared-templates", "shared-cache"):
            (self.root / name).mkdir()
        (self.root / "shared-templates" / "outside.txt").write_text("not part of the split\n", encoding="utf-8")
        for link, target in (("templates", "shared-templates"), ("__pycache__", "shared-cache"), ("gone", "nowhere")):
            with self.subTest(link=link):
                (commissions / link).symlink_to(self.root / target, target_is_directory=True)
                for listed in ([], [f"{directory}{link}/"]):  # The link is an entry of its own, not a directory.
                    res = self.transfer(
                        transfer_id=f"r9-f7-{link}", scopes=[f"{directory}calc.py"],
                        remaining_scopes={directory: [f"{directory}keep.py", *listed]},
                    )
                    self.assertFalse(res.ok, "nobody would hold the link afterwards")
                    self.assertIn(f"{directory}{link}", res.error)
                if link != "templates":
                    (commissions / link).unlink()
        res = self.transfer(
            transfer_id="r9-f7", scopes=[f"{directory}calc.py"],
            remaining_scopes={directory: [f"{directory}keep.py", f"{directory}templates"]},
        )
        self.assertTrue(res.ok, res.error)
        self.assertIn(f"{directory}templates", self.read_task("UX5-ATTRIBUTION")["write_scopes"])


    # -- Round 10 ----------------------------------------------------------

    def _r10_evict_receipts(self, cfg: dict) -> None:
        for number in range(32):
            with self._r9_run(cfg, f"run-newer-{number}"):
                self._r5_command(
                    cfg, "progress", ["UX5-ATTRIBUTION", "More"], AI_NAME="Claude2", ORCH_RUN_ID=f"run-newer-{number}"
                )

    def _r10_evict_history(self, cfg: dict) -> None:
        state = runtime_repo.load_runtime_state(cfg)
        for number in range(200):
            state["workers"][f"other-{number}"] = {
                "task_id": "OTHER", "status": "completed", "mode": "codex",
                "request_snapshot": {"task_id": "OTHER"}, "completed_at": runtime.utc_now(),
            }
        runtime_repo.prune_worker_records(state)
        runtime_repo.save_runtime_state(cfg, state)

    def _r10_is_on_file(self, run_id: str) -> bool:
        state = json.loads(self.state_file.read_text(encoding="utf-8"))
        return run_id in state["workers"] or run_id in state["maintenance"]["pruned_worker_evidence"]

    def _r10_assert_run_is_over(self, cfg: dict, reader: dict[str, str]) -> None:
        for identity in (reader, {key: reader[key] for key in ("AI_NAME", "ORCH_RUN_ID")}):
            for command, *rest in (("start", "Again"), ("progress", "More"), ("blocker", "Wait", "Claude")):
                self.assertIn(
                    reader["ORCH_RUN_ID"], self._r8_refused(cfg, command, ["UX5-ATTRIBUTION", *rest], **identity)
                )

    def test_r10_finding1_an_old_copy_cannot_bring_an_ended_run_back(self) -> None:
        for name in ("reaped", "tracked", "without history"):
            with self.subTest(name=name):
                cfg = self._r7_reset()
                if name == "tracked":
                    with self._r5_inbox(cfg):
                        self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg), limit=1)
                    run_id = next(iter(self._r4_disk_workers()))
                else:
                    run_id = self._r6_reaped_inbox(cfg)
                reader = self._r7_reader(run_id)
                self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "Reading the inbox"], **reader)
                late = runtime_repo.load_runtime_state(cfg)
                if name == "without history":
                    late = json.loads(json.dumps(late))
                self._r5_command(cfg, "blocker", ["UX5-ATTRIBUTION", "Wait", "Claude"], **reader)
                for _ in range(2):  # A lease that is still tracked is closed first and settled with the next poll.
                    self._r5_tick(cfg)
                res = self.transfer(transfer_id=f"r10-f1-{name}")
                self.assertTrue(res.ok, res.error)
                with self._r4_delivery() as delivered:
                    self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
                self.assertEqual([d[0] for d in delivered], ["UX5-BONUS"])
                self._r10_evict_receipts(cfg)
                self.assertNotIn(run_id, self.read_task("UX5-ATTRIBUTION")["worker_outcomes"])
                self._r10_evict_history(cfg)
                self.assertFalse(self._r10_is_on_file(run_id))
                self._r10_assert_run_is_over(cfg, reader)

                for _ in range(2):
                    runtime_repo.save_runtime_state(cfg, late)
                    if name != "without history":
                        self.assertFalse(self._r10_is_on_file(run_id))
                    self._r10_assert_run_is_over(cfg, reader)
                if name == "tracked":  # Its own poll files the record elsewhere; it is still the old one.
                    runtime._drop_worker_record(late, run_id)
                    for _ in range(2):
                        runtime_repo.save_runtime_state(cfg, late)
                        self.assertFalse(self._r10_is_on_file(run_id))
                if name != "without history":
                    self.assertEqual(self._r4_disk_holders(), [("UX5-BONUS", "codex2")])

    def test_r10_finding1_a_receipt_outlasts_newer_ones_until_its_delivery_is_settled(self) -> None:
        cfg = self._r7_reset()
        run_id = self._r6_reaped_inbox(cfg)
        reader = self._r7_reader(run_id)
        self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "Reading the inbox"], **reader)
        self._r5_command(cfg, "blocker", ["UX5-ATTRIBUTION", "Wait", "Claude"], **reader)
        res = self.transfer(transfer_id="r10-f1-no-tick")
        self.assertTrue(res.ok, res.error)
        with self._r4_delivery() as delivered:
            self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
            self.assertEqual([d[0] for d in delivered], ["UX5-BONUS"])
            self._r10_evict_receipts(cfg)
            self._r10_assert_run_is_over(cfg, reader)
            # Once the supervisor has settled the delivery, the receipt may go and the run stays ended.
            evidence = self._r5_tick(cfg)["maintenance"]["pruned_worker_evidence"][run_id]
            self.assertEqual(evidence["settled_by_run_id"], run_id)
            self._r10_evict_receipts(cfg)
            receipts = self.read_task("UX5-ATTRIBUTION")["worker_outcomes"]
            self.assertNotIn(run_id, receipts)
            self.assertLessEqual(len(receipts), 32)
            self._r10_evict_history(cfg)
            self._r10_assert_run_is_over(cfg, reader)
            # The card itself goes on with a new dispatch.
            self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "Go on"], AI_NAME="Claude2")
            self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
            self.assertEqual([d[0] for d in delivered], ["UX5-BONUS", "UX5-ATTRIBUTION"])
        fresh = next(r for r, w in self._r4_disk_workers().items() if w["task_id"] == "UX5-ATTRIBUTION")
        for command in ("start", "progress"):
            self._r5_command(cfg, command, ["UX5-ATTRIBUTION", "New dispatch"], **self._r7_reader(fresh))

    def test_r10_finding1_a_lease_is_bound_to_the_scopes_it_was_given(self) -> None:
        cfg = self._r7_reset()
        run_id = self._r6_reaped_inbox(cfg)
        reader = self._r7_reader(run_id)
        before = self.state_file.read_bytes()
        self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "Reading the inbox"], **reader)
        self._r5_command(cfg, "blocker", ["UX5-ATTRIBUTION", "Wait", "Claude"], **reader)
        self._r5_tick(cfg)
        self.assertTrue(self.transfer(transfer_id="r10-f1-bound").ok)
        # Whatever brings the open lease back, and whatever became of its receipt.
        self.state_file.write_bytes(before)
        self._r8_update_source(worker_outcomes={})
        self.assertIn(
            "older than the last one", self._r8_refused(cfg, "progress", ["UX5-ATTRIBUTION", "Going on"], **reader),
        )
        self.write_runtime_state(json.loads(before))
        self._r10_assert_run_is_over(cfg, reader)
        # Saying that the old delivery is over is all that is left to do with it.
        self._r5_command(cfg, "progress", ["UX5-ATTRIBUTION", "Over"], **{**reader, "WORKER_DELIVERY_FINAL": "1"})
        self._r5_tick(cfg)
        self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "Go on"], AI_NAME="Claude2")
        with self._r4_delivery() as delivered:
            self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
        self.assertEqual(sorted(d[0] for d in delivered), ["UX5-ATTRIBUTION", "UX5-BONUS"])

    def _r10_github_retry(self, cfg: dict, transfer_id: str, *, queued_first: bool = False) -> dict:
        """B's retry from GitHub, with Codex2 in the owner's seat of both cards."""
        import github_bus

        self._r7_assign(cfg, "UX5-ATTRIBUTION", "Codex2", "Claude")
        if queued_first:
            # Queued under the old scopes, and only now readable: the transfer itself refuses an open event.
            old_card = self.read_task("UX5-BONUS")
        self.assertTrue(self.transfer(transfer_id=transfer_id).ok)
        with mock.patch.dict(os.environ, {"ORCH_STATUS_ROOT": str(self.root)}, clear=False):
            if queued_first:
                current = self.status_file.read_bytes()
                board = self.read_board()
                board["tasks"][1] = old_card
                self.write_board(board)
                github_bus.queue_resume_for_task(cfg, old_card)
                self.status_file.write_bytes(current)
            else:
                github_bus.queue_resume_for_task(cfg, self.read_task("UX5-BONUS"))
        events = runtime.load_event_queue(cfg)
        self.assertEqual([(e["reason"], e["target_agent"]) for e in events], [("github_retry", "codex2")])
        return events[0]

    def test_r10_finding2_github_retry_needs_its_card(self) -> None:
        for how in ("missing", "empty", "card gone"):
            with self.subTest(how=how):
                cfg = self._r8_watched()
                event = self._r10_github_retry(cfg, f"r10-f2-{how}")
                restore = self._r9_without_board(how)
                for queue_event_id in (event["event_id"], None):
                    ok, outcome, _ = self._r4_start(
                        cfg, runtime_repo.load_runtime_state(cfg), runtime.build_request(cfg, event),
                        queue_event_id=queue_event_id, from_queue=queue_event_id is not None,
                    )
                    self.assertFalse(ok, outcome)
                self.assertEqual(self._r8_process(cfg)["workers"], {})
                self.assertNotIn("codex2/ux5-bonus", self._r8_branches())
                restore()

    def test_r10_finding2_github_retry_works_on_its_own_card_only(self) -> None:
        for queued_first in (False, True):
            with self.subTest(queued_first=queued_first):
                cfg = self._r8_watched()
                self._r10_github_retry(cfg, f"r10-f2-{queued_first}", queued_first=queued_first)
                state = self._r8_process(cfg)
                (run_id, worker), = state["workers"].items()
                self.assertEqual((worker["task_id"], worker["agent_id"], worker["status"]),
                                 ("UX5-BONUS", "codex2", "manual_pending"))
                given = worker["request_snapshot"]["metadata"]
                self.assertEqual((given["dispatch_role"], given["dispatch_agent"]), ("owner", "Codex2"))
                self.assertEqual(given["task"]["write_scopes"], self.read_task("UX5-BONUS")["write_scopes"])
                self.assertEqual(self._r4_disk_holders(), [("UX5-BONUS", "codex2")])
                self.assertIn(self.COMMISSIONS, Path(worker["payload_path"]).read_text(encoding="utf-8"))
                identity = {"AI_NAME": "Codex2", "ORCH_RUN_ID": run_id}
                for command in ("start", "progress"):
                    self.assertIn(
                        "different task", self._r8_refused(cfg, command, ["UX5-ATTRIBUTION", "Not mine"], **identity)
                    )
                    self._r5_command(cfg, command, ["UX5-BONUS", "Going on"], **identity)
                self.assertNotIn("worker_outcomes", self.read_task("UX5-ATTRIBUTION"))

    def test_r10_finding2_github_retry_follows_the_card(self) -> None:
        for name, change in (
            ("another owner", {"owner": "Claude"}), ("not eligible", {"eligible_agents": ["Claude"]}),
            ("blocked", {"status": "blocked"}), ("closed", {"status": "done"}),
            ("in review", {"status": "review", "candidate_sha": "a" * 40, "candidate_generation": "gen-1"}),
        ):
            with self.subTest(name=name):
                cfg = self._r8_watched()
                event = self._r10_github_retry(cfg, f"r10-f2-{name}")
                board = self.read_board()
                board["tasks"][1].update(change)
                self.write_board(board)
                ok, outcome, _ = self._r4_start(
                    cfg, runtime_repo.load_runtime_state(cfg), runtime.build_request(cfg, event),
                    queue_event_id=event["event_id"], from_queue=True,
                )
                self.assertFalse(ok, outcome)
                state = self._r8_process(cfg)
                self.assertEqual(state["workers"], {})
                self.assertEqual(state["queue"]["events"][event["event_id"]]["status"], "completed")

    def test_r10_finding2_any_role_less_lease_is_limited_to_its_card(self) -> None:
        cfg = self._configure_board_for_r3()
        self._r9_lease(cfg, "run-plain")
        identity = {"AI_NAME": "Codex2", "ORCH_RUN_ID": "run-plain"}
        self.assertIn("different task", self._r8_refused(cfg, "start", ["UX5-BONUS", "Not mine"], **identity))
        self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "Mine"], **{**identity, "AI_NAME": "Claude2"})
        # An owner's card can be planning work; that is no licence for other cards.
        self._r9_lease(cfg, "run-planning", request_snapshot={
            "task_id": "UX5-ATTRIBUTION", "metadata": {"mode": "planning", "dispatch_role": "owner"},
        })
        self.assertIn("different task", self._r8_refused(
            cfg, "start", ["UX5-BONUS", "Not mine"], AI_NAME="Codex2", ORCH_RUN_ID="run-planning",
        ))
        # A card nobody has is not a reason to start either, whatever woke the seat.
        request = self._r4_request("UX5-BONUS", "codex2")
        request.reason = "operator_wakeup"
        restore = self._r9_without_board("card gone")
        with self._r4_delivery() as delivered:
            ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
        self.assertEqual((ok, delivered), (False, []), outcome)
        restore()

    @contextmanager
    def _r10_board_reads(self, text: str):
        """Every read of the board returns ``text``; everything else is read as it is."""
        real = Path.read_text

        def read_text(path, *args, **kwargs):
            return text if Path(path).resolve() == self.status_file.resolve() else real(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", read_text):
            yield

    def _r10_boards(self, cfg: dict, transfer_id: str) -> tuple[str, str]:
        before = self.status_file.read_text(encoding="utf-8")
        res = self.transfer(transfer_id=transfer_id)
        self.assertTrue(res.ok, res.error)
        return before, self.status_file.read_text(encoding="utf-8")

    def test_r10_finding3_nothing_is_dispatched_from_a_board_with_two_documents(self) -> None:
        for name in ("older first", "newer first", "no line break", "repeated section", "cut off"):
            with self.subTest(name=name):
                cfg = self._r8_watched()
                cfg["agents"]["claude2"]["adapter"] = "file_inbox"
                before, after = self._r10_boards(cfg, f"r10-f3-{name}")
                text = {
                    "older first": f"{before}\n{after}", "newer first": f"{after}\n{before}",
                    "no line break": before.strip() + after.strip(),
                    "repeated section": after.rstrip()[:-1] + ', "tasks": ' + json.dumps(json.loads(before)["tasks"]) + "}",
                    "cut off": before[: len(before) // 2],
                }[name]
                with self._r10_board_reads(text):
                    self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg), limit=1)
                    self.assertEqual(self._r4_disk_workers(), {})
                    for task_id, agent in (("UX5-ATTRIBUTION", "claude2"), ("UX5-BONUS", "codex2")):
                        task = next(t for t in json.loads(before)["tasks"] if t["id"] == task_id)
                        request = runtime.DeliveryRequest(
                            agent_id=agent, provider="claude", delivery_mode="file_inbox", message="Start",
                            task_id=task_id, reason="owned_ready_dispatch", metadata={"mode": "execution", "task": task},
                        )
                        for reason in ("owned_ready_dispatch", "assignee_changed", "github_retry", "operator_wakeup"):
                            for queue_event_id in (None, "evt-old"):
                                request.reason = reason
                                ok, outcome, _ = self._r4_start(
                                    cfg, runtime_repo.load_runtime_state(cfg), request, queue_event_id=queue_event_id,
                                )
                                self.assertEqual((ok, outcome), (False, "resource_admission:board_unreadable"))
                self.assertEqual(self._r4_disk_workers(), {})
                # With the board back, only what it says now is dispatched.
                self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
                self.assertEqual(self._r4_disk_holders(), [("UX5-BONUS", "codex2")])
                self.assertEqual(len(self._r4_disk_workers()), 2)

    def test_r10_finding3_queued_event_waits_and_the_lock_checks_again(self) -> None:
        cfg = self._r8_watched()
        cfg["agents"]["claude2"]["adapter"] = "file_inbox"
        before, after = self._r10_boards(cfg, "r10-f3-lock")
        state = runtime_repo.load_runtime_state(cfg)
        cfg["ready_dispatcher"] = {"max_dispatches_per_tick": 1}
        runtime.dispatch_ready_tasks(cfg, state, {"providers": {}})
        event = runtime.load_event_queue(cfg)[0]
        with self._r10_board_reads(f"{before}\n{after}"):
            runtime.process_queue(cfg, state, {"providers": {}})
        record = state["queue"]["events"][event["event_id"]]
        self.assertEqual((record["status"], record["error"]), ("waiting_capacity", "resource_admission:board_unreadable"))

        torn = self._r10_board_reads(f"{before}\n{after}")
        with self._r4_delivery() as delivered:
            provide = runtime.ensure_execution_workspace.side_effect

            def workspace(*_args):
                torn.__enter__()
                return self.root, "dev", "dev", "existing_worktree"

            runtime.ensure_execution_workspace.side_effect = workspace
            record.pop("next_retry_at")
            runtime.process_queue(cfg, state, {"providers": {}})
            torn.__exit__(None, None, None)
            self.assertEqual(delivered, [])
            self.assertEqual(record["error"], "resource_admission:board_unreadable")
            runtime.ensure_execution_workspace.side_effect = provide
            record.pop("next_retry_at")
            runtime.process_queue(cfg, state, {"providers": {}})
        self.assertEqual([d[0] for d in delivered], [event["task_id"]])
        self.assertEqual(delivered[0][2], self.read_task(event["task_id"])["write_scopes"])

    def test_r10_finding3_running_work_and_the_watcher_wait_for_the_board(self) -> None:
        cfg = self._r8_watched()
        self._r8_scan(cfg)
        before, _ = self._r10_boards(cfg, "r10-f3-running")
        self._r9_lease(cfg, "run-live", queue_event_id="evt-live")
        # The current one comes first, so that taking it would already move the watcher on.
        self._r7_assign(cfg, "UX5-BONUS", "Claude", "Codex")
        state, moved = self.state_file.read_bytes(), self.status_file.read_text(encoding="utf-8")
        card = self.read_task("UX5-BONUS")
        with self._r10_board_reads(f"{moved}\n{before}"), mock.patch.object(runtime, "terminate_worker_pid") as stopped:
            live = runtime_repo.load_runtime_state(cfg)
            self.assertFalse(runtime.poll_workers(cfg, live, {"providers": {}}))
            self.assertEqual(live["workers"]["run-live"]["status"], "running")
            self.assertEqual(self._r8_scan(cfg), [])
            self.assertFalse(watch_events.queue_delivery_event(cfg, {
                "key": "again", "task_id": "UX5-BONUS", "target_agent": "Claude", "reason": "assignee_changed",
                "task": card,
            }))
            with self.assertRaises(ValueError):
                runtime.run_once(cfg, watch=True, quiet=True, manage_pid_file=False)
        stopped.assert_not_called()
        self.assertEqual(self.state_file.read_bytes(), state)
        self.assertEqual([e["target_agent"] for e in self._r8_scan(cfg)], ["claude"])

    def _r10_move_worktree(self, source: Path, target: Path) -> None:
        subprocess.run(
            ["git", "-C", str(self.root), "worktree", "move", str(source), str(target)], check=True, capture_output=True,
        )

    def test_r10_finding4_resume_needs_the_branch_it_was_launched_on(self) -> None:
        for name, resumed in (("not moved", 1), ("another card's worktree", 0), ("another branch", 0), ("detached", 0)):
            with self.subTest(name=name):
                cfg, worktree = self._r9_resumable()
                self.assertEqual(runtime._current_branch(worktree), "claude2/ux5-attribution")
                if name == "another card's worktree":
                    other = runtime.ensure_execution_workspace(cfg, self._r4_request("UX5-BONUS", "claude2"), None)[0]
                    aside = worktree.with_name("moved-aside")
                    self._r10_move_worktree(worktree, aside)
                    self._r10_move_worktree(other, worktree)
                elif name != "not moved":
                    subprocess.run(
                        ["git", "-C", str(worktree), "switch"]
                        + (["--detach"] if name == "detached" else ["-c", "claude2/something-else"]),
                        check=True, capture_output=True,
                    )
                with self._r9_resume() as started:
                    for _ in range(2):
                        self._r5_tick(cfg)
                self.assertEqual(len(started), resumed)
                if not resumed:
                    self.assertNotEqual(self._r4_disk_workers().get("run-a", {}).get("status"), "running")
                if name == "another card's worktree":
                    self._r10_move_worktree(worktree, other)
                    self._r10_move_worktree(aside, worktree)
                elif not resumed:
                    subprocess.run(
                        ["git", "-C", str(worktree), "switch", "claude2/ux5-attribution"], check=True, capture_output=True,
                    )

    def test_r10_finding4_a_resumed_review_needs_its_locked_candidate(self) -> None:
        cfg = self._configure_board_for_r3()
        _, candidate = self.make_git_worktree(".")
        self._r8_update_source(
            status="review", candidate_sha=candidate, candidate_generation="gen-1", candidate_branch="feature/work",
        )
        cfg["providers"] = {"claude": {"runtime": {"cli": "claude"}}}
        request = self._r4_request("UX5-ATTRIBUTION", "claude")
        request.reason = "review_ready_dispatch"
        worktree, pinned, *_ = runtime.ensure_execution_workspace(cfg, request, None)
        self.assertEqual(pinned, candidate)
        metadata = {"workspace_root": str(worktree), "task_branch": pinned}
        self.assertTrue(runtime._workspace_is_as_launched(cfg, metadata))
        subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-C", str(worktree),
             "commit", "--allow-empty", "-m", "another commit"], check=True, capture_output=True,
        )
        self.assertFalse(runtime._workspace_is_as_launched(cfg, metadata))

    def test_r10_finding5_identifiers_of_another_type_name_nobody(self) -> None:
        import approval_queue

        cfg = self._r7_reset()
        source = "UX5-ATTRIBUTION"
        for field in ("task_id", "worker_run_id"):
            for value in ([source], {"id": source}, True, False, 0, [], {}):
                with self.subTest(field=field, value=value):
                    board = self.status_file.read_bytes()
                    known = {"task_id": "OTHER"} if field == "worker_run_id" else {}
                    approval = approval_queue.create_approval(
                        cfg, {"provider": "codex", "tool_name": "test", **known, field: value}
                    )
                    res = self.transfer(transfer_id=f"r10-f5-{field}-{value}")
                    self.assertFalse(res.ok, "nobody can say whose approval this is")
                    self.assertIn("approval", res.error)
                    self.assertEqual(self.status_file.read_bytes(), board)
                    approval_queue.resolve_approval(cfg, approval["approval_id"], decision="deny")
        approval_queue.create_approval(
            cfg, {"provider": "codex", "tool_name": "test", "task_id": "OTHER", "worker_run_id": None}
        )
        res = self.transfer(transfer_id="r10-f5")
        self.assertTrue(res.ok, res.error)

    def test_r10_finding5_other_records_name_their_card_the_same_way(self) -> None:
        source = "UX5-ATTRIBUTION"
        idle = {"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}}
        done = {"status": "completed", "mode": "codex"}
        for value in ([source], {"id": source}, True, 0):
            for name, state in (
                ("worker", {**idle, "workers": {"w": {**done, "task_id": value}}}),
                ("snapshot", {**idle, "workers": {"w": {
                    **done, "task_id": "OTHER", "request_snapshot": {"metadata": {"dispatch_task_id": value}},
                }}}),
                ("history", {**idle, "maintenance": {"pruned_worker_evidence": {"w": {**done, "task_id": value}}}}),
                ("queue record", {**idle, "queue": {"events": {"e": {"status": "queued", "task_id": value}}}}),
                ("handoff", {**idle, "pending_handoff_keys": [{"task_id": value}]}),
            ):
                with self.subTest(name=name, value=value):
                    self.write_runtime_state(state)
                    self.assertIn("must be text", self.transfer(transfer_id=f"r10-f5-{name}-{value}").error)
            self.write_runtime_state(idle)
            with self.subTest(name="event", value=value):
                self.event_queue_file.write_text(
                    json.dumps({"event_id": "e", "task_id": value, "reason": "review_ready_dispatch"}) + "\n",
                    encoding="utf-8",
                )
                self.assertIn("must be text", self.transfer(transfer_id=f"r10-f5-event-{value}").error)
                self.event_queue_file.write_text("", encoding="utf-8")
            with self.subTest(name="board handoff", value=value):
                board = self.read_board()
                self.write_board({**board, "handoffs": [{"task_id": value, "status": "pending"}]})
                self.assertIn("must be text", self.transfer(transfer_id=f"r10-f5-board-{value}").error)
                self.write_board(board)

    def test_r10_finding6_a_registered_review_worktree_is_found_by_its_name(self) -> None:
        cfg = self._r7_reset()
        _, sha = self.make_git_worktree(".")
        acceptance = self._r8_acceptance(**dict.fromkeys(("candidate_sha", "reviewed_sha", "ci_sha", "merge_sha"), sha))
        acceptance["candidate_review_handoff"]["candidate_sha"] = sha
        self._r8_update_source(**acceptance)
        request = self._r4_request("UX5-ATTRIBUTION", "claude")
        request.reason = "review_ready_dispatch"
        first = runtime.ensure_execution_workspace(cfg, request, None)[0]
        self.assertEqual((first.parent.name, first.name), ("review", f"claude-ux5-attribution-{sha[:12]}"))
        (first / "drift.txt").write_text("left behind\n", encoding="utf-8")
        second = runtime.ensure_execution_workspace(cfg, request, None)[0]
        self.assertEqual(second.name, f"{first.name}-2")
        (first / "drift.txt").unlink()
        self._r9_lease(cfg, "run-merged", workspace_root=str(first))
        self._r9_end_lease(cfg, "run-merged")
        self._r10_evict_history(cfg)
        # The record stays as long as the worktree does. Without it the name is all there is.
        state = json.loads(self.state_file.read_text(encoding="utf-8"))
        state["maintenance"]["pruned_worker_evidence"].pop("run-merged")
        self.write_runtime_state(state)

        for worktree in (first, second):
            later = worktree / self.COMMISSIONS / "later.py"
            later.parent.mkdir(parents=True)
            later.write_text("work\n", encoding="utf-8")
            res = self.transfer(transfer_id="r10-f6")
            self.assertFalse(res.ok, "nobody has saved what is in there")
            self.assertIn(str(worktree), res.error)
            aside = worktree.with_name("moved-elsewhere")
            worktree.rename(aside)
            res = self.transfer(transfer_id="r10-f6")
            self.assertFalse(res.ok, "nobody knows what the missing worktree holds")
            self.assertIn(str(worktree), res.error)
            aside.rename(worktree)
            later.unlink()
            subprocess.run(
                ["git", "-C", str(self.root), "worktree", "remove", str(worktree)], check=True, capture_output=True,
            )
        # A review of another card, whose name only begins like this one's, is none of its business.
        other = self.root / ".artifacts" / "claude-ux5-attribution-report-0123456789ab"
        subprocess.run(
            ["git", "-C", str(self.root), "worktree", "add", "--detach", str(other)], check=True, capture_output=True,
        )
        (other / "notes.txt").write_text("another card\n", encoding="utf-8")
        res = self.transfer(transfer_id="r10-f6")
        self.assertTrue(res.ok, res.error)

    def test_r10_finding7_a_split_covers_files_the_way_landing_does(self) -> None:
        sys.path.insert(0, str(TOOL_ROOT / "bin"))
        self.addCleanup(sys.path.remove, str(TOOL_ROOT / "bin"))
        from cloud_relay_tool import in_scope

        directory = self.COMMISSIONS
        self.make_git_worktree(".")
        self.create_commissions_files(["routes/[id].ts", "shared/keep.ts"])
        path = f"{directory}routes/[id].ts"
        self.assertTrue(in_scope(path, directory))
        remaining = {directory: [f"{directory}shared/"]}
        board = self.status_file.read_bytes()
        res = self.transfer(transfer_id="r10-f7", scopes=[path], remaining_scopes=remaining)
        self.assertFalse(res.ok, "as a scope this name is a pattern that does not match the file")
        self.assertIn(path, res.error)
        res = self.transfer(
            transfer_id="r10-f7", scopes=[f"{directory}shared/"], remaining_scopes={directory: [path]},
        )
        self.assertFalse(res.ok, "the source would lose the file it keeps")
        self.assertIn(path, res.error)
        self.assertEqual(self.status_file.read_bytes(), board)
        res = self.transfer(transfer_id="r10-f7", scopes=[f"{directory}routes/"], remaining_scopes=remaining)
        self.assertTrue(res.ok, res.error)
        holders = [
            task["id"] for task in self.read_board()["tasks"] if any(in_scope(path, s) for s in task["write_scopes"])
        ]
        self.assertEqual(holders, ["UX5-BONUS"])

    # -- Round 11 ----------------------------------------------------------

    @staticmethod
    def _r11_repeat(text: str, key: str, value) -> str:
        """The one JSON object ``text`` is, with ``key`` in it a second time."""
        return f"{text.rstrip()[:-1]}, {json.dumps(key)}: {json.dumps(value)}}}"

    def test_r11_finding1_no_command_runs_on_a_board_with_a_repeated_key(self) -> None:
        cfg = self._r7_reset()
        source_version, target_version = self.versions()
        before, after = self._r10_boards(cfg, "first")
        old_tasks = json.loads(before)["tasks"]
        first = next(e for e in self.read_logs() if e.get("transfer_id") == "first")
        nested = after.replace('"write_scopes"', '"write_scopes": [], "write_scopes"', 1)
        self.assertNotEqual(nested, after)
        logs = self.log_file.read_bytes()
        for name, text in (("section", self._r11_repeat(after, "tasks", old_tasks)), ("inside a card", nested)):
            for pending_audit in (False, True):
                with self.subTest(name=name, pending_audit=pending_audit):
                    sidecar = self.root / PENDING_AUDIT_SIDECAR_NAME
                    if pending_audit:
                        # Recovery would drop or write an audit record by what the board says.
                        write_pending_transfer_audit_sidecar(self.status_file, {**first, "transfer_id": "unknown"})
                    kept = sidecar.read_bytes() if pending_audit else None
                    with self._r10_board_reads(text):
                        res = self.transfer(
                            transfer_id="second", scopes=[self.COMMISSIONS],
                            expected_source_version=source_version, expected_target_version=target_version,
                        )
                        self.assertFalse(res.ok, "nobody can tell which version is the current one")
                        self.assertIn("twice", res.error)
                        for command, *args in (("start", "Go"), ("progress", "Go"), ("note", "Go"), ("sync",)):
                            res = run_task_board_command(
                                cfg, command, ["UX5-ATTRIBUTION", *args] if args else [], environ={"AI_NAME": "Claude2"}
                            )
                            self.assertFalse(res.ok, command)
                    self.assertEqual(self.status_file.read_text(encoding="utf-8"), after)
                    self.assertEqual(self.log_file.read_bytes(), logs)
                    if pending_audit:
                        self.assertEqual(sidecar.read_bytes(), kept)
                        sidecar.unlink()
        res = self.transfer(
            transfer_id="back", source_id="UX5-BONUS", target_id="UX5-ATTRIBUTION", scopes=[self.COMMISSIONS]
        )
        self.assertTrue(res.ok, res.error)

    def test_r11_finding1_other_records_are_read_as_strictly(self) -> None:
        self._r7_reset()
        pending = [{"approval_id": "a", "status": "pending", "task_id": "UX5-ATTRIBUTION"}]
        self.approval_file.write_text(
            self._r11_repeat(json.dumps({"version": 1, "pending": pending, "history": []}), "pending", []),
            encoding="utf-8",
        )
        self.assertIn("pending approvals", self.transfer(transfer_id="r11-f1-approval").error)
        self.write_approval_queue({"version": 1, "pending": [], "history": []})
        event = {"event_id": "e", "task_id": "UX5-ATTRIBUTION", "reason": "owned_ready_dispatch"}
        self.event_queue_file.write_text(self._r11_repeat(json.dumps(event), "task_id", "OTHER") + "\n", encoding="utf-8")
        self.assertIn("event queue", self.transfer(transfer_id="r11-f1-event").error)
        self.event_queue_file.write_text("", encoding="utf-8")
        source_version, target_version = self.versions()
        payload = json.dumps({
            "scopes": COMMISSIONS_SCOPES, "expected_source_version": source_version,
            "expected_target_version": target_version,
        })
        for text, allowed in ((self._r11_repeat(payload, "scopes", [self.COMMISSIONS]), False), (payload, True)):
            res = run_task_board_command(
                self.config, TRANSFER_WRITE_SCOPE_COMMAND, ["UX5-ATTRIBUTION", "UX5-BONUS", "Move"],
                environ={"AI_NAME": "Supervisor", TRANSFER_PAYLOAD_ENV: text},
            )
            self.assertEqual(res.ok, allowed, res.error)

    @contextmanager
    def _r11_board(self, how: str):
        """The board without its cards, in one of the ways it can lose them."""
        if how in ("no cards", "empty file"):
            with self._r10_board_reads('{"tasks":[]}' if how == "no cards" else ""):
                yield
            return
        restore = self._r9_without_board(how)
        try:
            yield
        finally:
            restore()

    def test_r11_finding2_no_first_delivery_for_a_card_that_is_not_there(self) -> None:
        for how in ("no cards", "empty file", "missing", "card gone"):
            for reason in ("owned_ready_dispatch", "operator_wakeup"):
                with self.subTest(how=how, reason=reason):
                    cfg = self._r8_watched()
                    cfg["agents"]["claude2"]["adapter"] = "file_inbox"
                    old = self._r4_request("UX5-ATTRIBUTION", "claude2")
                    new = self._r4_request("UX5-BONUS", "codex2")
                    old.reason = new.reason = reason
                    self.assertTrue(self.transfer(transfer_id=f"r11-f2-{how}-{reason}").ok)
                    current = self._r4_request("UX5-BONUS", "codex2")
                    branches = self._r8_branches()
                    with self._r11_board(how):
                        for request in (old, new):
                            if how == "card gone" and request is old:
                                continue  # Only B is gone; A's request is refused for its old scopes.
                            ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
                            self.assertFalse(ok, outcome)
                    self.assertEqual(self._r4_disk_workers(), {})
                    self.assertEqual(self._r8_branches(), branches)
                    ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), current)
                    self.assertTrue(ok, outcome)
                    self.assertEqual(self._r4_disk_holders(), [("UX5-BONUS", "codex2")])

    def test_r11_finding2_card_vanishes_while_the_workspace_is_made(self) -> None:
        prepare = runtime.ensure_execution_workspace
        for how in ("no cards", "empty file", "missing", "card gone"):
            for reason in ("operator_wakeup", "owned_ready_dispatch"):
                for queued in (True, False) if reason == "operator_wakeup" else (False,):
                    with self.subTest(how=how, reason=reason, queued=queued):
                        cfg = self._r8_watched()
                        self.assertTrue(self.transfer(transfer_id=f"r11-f2-{how}-{reason}-{queued}").ok)
                        request = self._r4_request("UX5-BONUS", "codex2")
                        request.reason = reason
                        if queued:
                            self.assertTrue(watch_events.queue_delivery_event(cfg, {
                                "key": "operator-wake", "task_id": "UX5-BONUS", "target_agent": "Codex2",
                                "reason": reason, "task": self.read_task("UX5-BONUS"),
                            }))
                        gone = self._r11_board(how)

                        def workspace(*args):
                            result = prepare(*args)
                            gone.__enter__()
                            return result

                        with mock.patch.object(runtime, "ensure_execution_workspace", side_effect=workspace) as prepared:
                            try:
                                if queued:
                                    self._r8_process(cfg)
                                else:
                                    ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
                                    self.assertFalse(ok, outcome)
                                prepared.assert_called_once()
                            finally:
                                gone.__exit__(None, None, None)
                        self.assertEqual(self._r4_disk_workers(), {})

                        # What waited for the board goes on with it.
                        state = runtime_repo.load_runtime_state(cfg)
                        for record in state["queue"]["events"].values():
                            record.pop("next_retry_at", None)
                        runtime_repo.save_runtime_state(cfg, state)
                        if queued and next(iter(state["queue"]["events"].values()))["status"] == "waiting_capacity":
                            self._r8_process(cfg)
                        else:
                            request.metadata = {"mode": "execution", "task": self.read_task("UX5-BONUS")}
                            ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
                            self.assertTrue(ok, outcome)
                        self.assertEqual(self._r4_disk_holders(), [("UX5-BONUS", "codex2")])

    def test_r11_finding2_coordination_needs_no_card(self) -> None:
        for task_id in (None, "UX5-BONUS"):
            with self.subTest(task_id=task_id):
                cfg = self._r8_watched()
                request = runtime.DeliveryRequest(
                    agent_id="codex2", provider="codex", delivery_mode="file_inbox", message="Look after the board",
                    task_id=task_id, reason="chair_review", metadata={"mode": "coordination", "control_role": "chair"},
                )
                with self._r11_board("no cards"):
                    ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
                self.assertTrue(ok, outcome)

    def _r11_superseded_run(self, cfg: dict) -> dict[str, str]:
        """A's inbox run whose card lost scopes, locked a candidate and got a handoff since."""
        run_id = self._r6_reaped_inbox(cfg)
        board = self.read_board()
        source, target = board["tasks"]
        source.update(
            write_scopes=list(ATTRIBUTION_OWN_SCOPES), write_scope_version=1, status="backlog", next="Waiting",
            candidate_sha="c" * 40, candidate_branch="claude2/ux5-attribution", reviewed_sha="c" * 40,
        )
        target.update(write_scopes=[*BONUS_OWN_SCOPES, *COMMISSIONS_SCOPES], write_scope_version=1)
        board["handoffs"] = [{
            "task_id": "UX5-ATTRIBUTION", "from": "Claude", "to": "Claude2", "status": "pending", "message": "Look",
            "created_at": "2026-12-28T02:43:00Z",
        }]
        self.write_board(board)
        return self._r7_reader(run_id)

    def test_r11_finding3_closing_a_superseded_run_only_leaves_its_receipt(self) -> None:
        for status in ("backlog", "todo", "integrating", "in_progress", "acceptance", "done"):
            for identity in ("dispatched", "operator"):
                with self.subTest(status=status, identity=identity):
                    cfg = self._r7_reset()
                    reader = self._r11_superseded_run(cfg)
                    run_id = reader["ORCH_RUN_ID"]
                    if identity == "operator":
                        reader = {key: reader[key] for key in ("AI_NAME", "ORCH_RUN_ID")}
                    board = self.read_board()
                    board["tasks"][0]["status"] = status
                    self.write_board(board)
                    self._r5_command(cfg, "sync", [])  # Whatever the board settles by itself is not this run's doing.
                    before = self.read_board()
                    for command, *args in (("start", "Go"), ("progress", "Go"), ("blocker", "Wait", "Claude")):
                        self._r8_refused(cfg, command, ["UX5-ATTRIBUTION", *args], **reader)
                    final = {**reader, "WORKER_DELIVERY_FINAL": "1"}
                    self._r8_refused(cfg, "start", ["UX5-ATTRIBUTION", "Go"], **final)
                    res = run_task_board_command(cfg, "progress", ["UX5-ATTRIBUTION", "Over"], environ=final)
                    self.assertTrue(res.ok, res.error)
                    after = self.read_board()
                    receipt = after["tasks"][0].pop("worker_outcomes")[run_id]
                    self.assertEqual((receipt["outcome"], receipt["final"], receipt["summary"]), ("progress", True, "Over"))
                    self.assertEqual(after["tasks"], before["tasks"])
                    self.assertEqual(after["handoffs"], before["handoffs"])
                    self.assertEqual(
                        [e["worker_run_id"] for e in self.read_logs() if e.get("type") == "delivery_closed"][-1:], [run_id]
                    )
                    # It is over now, for every command and for the supervisor.
                    for command, *args in (("start", "Go"), ("progress", "Go"), ("blocker", "Wait", "Claude")):
                        self._r8_refused(cfg, command, ["UX5-ATTRIBUTION", *args], **reader)
                    self._r8_refused(cfg, "progress", ["UX5-ATTRIBUTION", "Again"], **final)
                    self._r5_tick(cfg)
                    evidence = self._r4_reload_and_save(cfg)["maintenance"]["pruned_worker_evidence"][run_id]
                    self.assertEqual(evidence["settled_by_run_id"], run_id)

    def test_r11_finding3_only_the_owner_closes_and_new_work_starts(self) -> None:
        cfg = self._r7_reset()
        reader = self._r11_superseded_run(cfg)
        final = {"ORCH_RUN_ID": reader["ORCH_RUN_ID"], "WORKER_DELIVERY_FINAL": "1"}
        self.assertIn("owner", self._r8_refused(cfg, "progress", ["UX5-ATTRIBUTION", "Over"], AI_NAME="Codex", **final))
        self._r8_refused(cfg, "progress", ["UX5-ATTRIBUTION"], AI_NAME="Claude2", **final)
        self._r8_refused(cfg, "progress", ["UX5-ATTRIBUTION", "x" * 5000], AI_NAME="Claude2", **final)
        with self._r4_delivery(self.root / "wt-attribution") as delivered:
            self._r5_dispatch(cfg, self._r5_tick(cfg))
            self.assertEqual(delivered, [], "the old payload may still be acted on")
            self._r5_command(cfg, "progress", ["UX5-ATTRIBUTION", "Over"], AI_NAME="Claude2", **final)
            board = self.read_board()
            board["handoffs"] = []
            self.write_board(board)
            self._r5_dispatch(cfg, self._r5_tick(cfg))
        self.assertEqual(sorted(d[0] for d in delivered), ["UX5-ATTRIBUTION", "UX5-BONUS"])
        self.assertEqual(self._r4_disk_holders(), [("UX5-BONUS", "codex2")])
        new_run = next(r for r, w in self._r4_disk_workers().items() if w["task_id"] == "UX5-ATTRIBUTION")
        self._r5_command(cfg, "start", ["UX5-ATTRIBUTION", "New work"], **self._r7_reader(new_run))
        # A run that still has its scopes reports its last progress like any other.
        self._r5_command(
            cfg, "progress", ["UX5-ATTRIBUTION", "Done for now"], **self._r7_reader(new_run), WORKER_DELIVERY_FINAL="1"
        )
        self.assertEqual(self.read_task("UX5-ATTRIBUTION")["next"], "Done for now")

    def test_r11_finding4_resume_does_not_follow_a_replaced_worktree(self) -> None:
        def git(*args: str) -> None:
            subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

        for name in ("linked to the main checkout", "linked to the main checkout on its branch", "plain directory"):
            with self.subTest(name=name):
                cfg, worktree = self._r9_resumable()
                aside = worktree.with_name("moved-aside")
                self._r10_move_worktree(worktree, aside)
                if name != "linked to the main checkout":
                    # The branch alone looks right: Git finds the main checkout from both places.
                    git("switch", "--ignore-other-worktrees", "claude2/ux5-attribution")
                if name == "plain directory":
                    worktree.mkdir()
                else:
                    worktree.symlink_to(self.root, target_is_directory=True)
                with self._r9_resume() as started:
                    for _ in range(2):
                        self._r5_tick(cfg)
                self.assertEqual(started, [])
                self.assertNotEqual(self._r4_disk_workers().get("run-a", {}).get("status"), "running")
                if name == "plain directory":
                    worktree.rmdir()
                else:
                    worktree.unlink()
                git("switch", "--ignore-other-worktrees", "feature/work")
                self._r10_move_worktree(aside, worktree)

    def test_r11_finding4_an_attempt_from_the_main_checkout_resumes_there(self) -> None:
        cfg, _ = self._r9_resumable()
        state = json.loads(self.state_file.read_text(encoding="utf-8"))
        worker = state["workers"]["run-a"]
        root = str(self.root.resolve())
        worker["workspace_root"] = worker["request_snapshot"]["metadata"]["workspace_root"] = root
        self.write_runtime_state(state)
        with self._r9_resume() as started:
            self._r5_tick(cfg)
        self.assertEqual([str(item["cwd"]) for item in started], [root])

    def test_r11_finding4_resume_needs_the_branch_the_card_has_now(self) -> None:
        cfg, worktree = self._r9_resumable()
        cfg["agents"]["claude2"]["adapter"] = "file_inbox"
        branch = "claude2/ux5-attribution"
        self._r7_assign(cfg, "UX5-ATTRIBUTION", "Claude2", "Claude", execution_branch=f"{branch}-v2")
        self._r7_assign(cfg, "UX5-BONUS", "Claude2", "Claude", execution_branch=branch)

        def start_bonus():
            return self._r4_start(
                cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-BONUS", "claude2")
            )[:2]

        # A's attempt may have left unsaved work there, until it is settled that it will not go on.
        self.assertEqual(start_bonus(), (False, "resource_admission:workspace_in_use"))
        with self._r9_resume() as started:
            self._r5_tick(cfg)
        self.assertEqual(started, [])
        ok, outcome = start_bonus()
        self.assertTrue(ok, outcome)
        bonus = next(w for w in self._r4_disk_workers().values() if w["task_id"] == "UX5-BONUS")
        self.assertEqual(Path(bonus["workspace_root"]).resolve(), worktree.resolve())
        with self._r9_resume() as started:
            for _ in range(2):
                self._r5_tick(cfg)
        self.assertEqual(started, [])
        self.assertNotIn("run-a", {r for r, w in self._r4_disk_workers().items() if w["status"] in ACTIVE_WORKER_STATUSES})

    def test_r11_finding4_resume_waits_while_someone_else_has_the_worktree(self) -> None:
        cfg, worktree = self._r9_resumable()
        cfg["agents"]["claude2"]["adapter"] = "file_inbox"
        # The branch is still A's, but B was sent to it as well.
        self._r7_assign(cfg, "UX5-BONUS", "Claude2", "Claude", execution_branch="claude2/ux5-attribution")
        # An older release let B in beside A; no dispatch does that any more.
        with mock.patch.object(runtime, "_workspace_is_in_use", return_value=False):
            ok, run_id, _ = self._r4_start(
                cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-BONUS", "claude2")
            )
        self.assertTrue(ok, run_id)
        with self._r9_resume() as started:
            for _ in range(2):
                self._r5_tick(cfg)
            self.assertEqual(started, [])
            self.assertEqual(self._r4_disk_workers()["run-a"]["status"], "suspended_approval")
            self._r5_command(cfg, "blocker", ["UX5-BONUS", "Over", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
            for _ in range(2):
                self._r5_tick(cfg)
        self.assertEqual([Path(item["cwd"]).resolve() for item in started], [worktree.resolve()])

    def test_r11_finding5_unsaved_files_in_the_main_checkout_of_a_card(self) -> None:
        def git(*args: str) -> str:
            return subprocess.run(
                ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-C", str(self.root), *args],
                check=True, capture_output=True, text=True,
            ).stdout.strip()

        kept = f"{self.COMMISSIONS}kept.py"
        for holder, name in (
            ("UX5-ATTRIBUTION", "untracked"), ("UX5-ATTRIBUTION", "staged"), ("UX5-ATTRIBUTION", "modified"),
            ("UX5-ATTRIBUTION", "deleted"), ("UX5-ATTRIBUTION", "moved out"), ("UX5-ATTRIBUTION", "own scope"),
            ("UX5-ATTRIBUTION", "repository inside"), ("UX5-BONUS", "untracked"),
        ):
            with self.subTest(holder=holder, name=name):
                cfg = self._r7_reset()
                self.make_git_worktree(".")
                self.create_commissions_files(["kept.py"])
                git("add", kept)
                git("commit", "--allow-empty", "-m", "kept")
                git("update-ref", "refs/remotes/origin/dev", "HEAD")
                owner = "Claude2" if holder == "UX5-ATTRIBUTION" else "Codex2"
                self._r7_assign(cfg, holder, owner, "Claude", execution_branch="feature/work")
                later = self.root / self.COMMISSIONS / "later.py"
                affected = later
                if name in ("untracked", "staged"):
                    later.write_text("work\n", encoding="utf-8")
                    if name == "staged":
                        git("add", str(later))
                elif name == "modified":
                    (self.root / kept).write_text("work\n", encoding="utf-8")
                elif name == "deleted":
                    (self.root / kept).unlink()
                elif name == "moved out":
                    git("mv", kept, "elsewhere.py")
                elif name == "own scope":
                    affected = self.root / ATTRIBUTION_OWN_SCOPES[0] / "[id].py"
                    affected.parent.mkdir(parents=True, exist_ok=True)
                    affected.write_text("work\n", encoding="utf-8")
                else:
                    (self.root / "apps/api/src/modules/commissions/inner").mkdir()
                    git("init", str(self.root / "apps/api/src/modules/commissions/inner"))
                    affected = self.root / "apps/api/src/modules/commissions/inner/x.py"
                    affected.write_text("work\n", encoding="utf-8")
                board = self.status_file.read_bytes()
                transfer_id = f"r11-f5-{holder}-{name}"
                res = self.transfer(transfer_id=transfer_id)
                self.assertFalse(res.ok, "nobody has saved what is in there")
                self.assertIn(holder, res.error)
                self.assertIn(self.COMMISSIONS if name != "own scope" else "[id].py", res.error)
                self.assertEqual(self.status_file.read_bytes(), board)
                git("reset", "--hard")
                if name == "repository inside":
                    subprocess.run(["rm", "-rf", str(affected.parent)], check=True)
                affected.unlink(missing_ok=True)
                # Control files, and work outside both cards, are none of the transfer's business.
                (self.root / "notes.txt").write_text("someone else's\n", encoding="utf-8")
                self.assertIn("ai-status.json", git("status", "--porcelain"))
                res = self.transfer(transfer_id=transfer_id)
                self.assertTrue(res.ok, res.error)

    def test_r11_finding5_another_branch_in_the_main_checkout_is_not_this_cards(self) -> None:
        self._r7_reset()
        self.make_git_worktree(".")
        self.create_commissions_files(["later.py"])
        res = self.transfer(transfer_id="r11-f5")
        self.assertTrue(res.ok, res.error)

    def test_r11_finding6_an_open_handoff_must_name_its_card(self) -> None:
        missing = object()
        for value in (missing, None, "", " \t", "UX5-ATTRIBUTION", " UX5-BONUS ", "OTHER"):
            for status in ("pending", None, "done"):
                if value is missing and status == "done":
                    continue  # ai_status.py cannot render that one.
                with self.subTest(value=value, status=status):
                    self._r7_reset()
                    handoff = {
                        "task_id": value, "from": "Claude", "to": "Claude2", "status": status, "message": "await",
                        "created_at": "2026-12-28T02:43:00Z",
                    }
                    if value is missing:
                        del handoff["task_id"]
                    self.write_board({**self.read_board(), "handoffs": [handoff]})
                    before = self.status_file.read_bytes()
                    res = self.transfer(transfer_id=f"r11-f6-{value}-{status}")
                    self.assertEqual(res.ok, status == "done" or value == "OTHER", res.error)
                    if not res.ok:
                        self.assertIn("handoff", res.error)
                        self.assertEqual(self.status_file.read_bytes(), before)

    # -- Round 12 ----------------------------------------------------------

    def _r12_git(self, *args: str) -> str:
        return subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-C", str(self.root), *args],
            check=True, capture_output=True, text=True,
        ).stdout.strip()

    def _r12_inbox_board(self) -> dict:
        cfg = self._r8_watched()
        cfg["agents"]["claude2"]["adapter"] = "file_inbox"
        return cfg

    @staticmethod
    def _r12_wake(cfg: dict, task_id, seat: str, card, reason: str = "operator_wakeup", **event) -> bool:
        return watch_events.queue_delivery_event(cfg, {
            "key": f"{seat}:{task_id}:{reason}", "task_id": task_id, "target_agent": seat, "reason": reason,
            "task": card, **event,
        })

    @staticmethod
    def _r12_enqueue(cfg: dict, task_id, agent_id: str, card, reason: str = "operator_wakeup", **metadata) -> str:
        """An event another writer, or an older release, put into the queue without any check."""
        event_id = f"evt-raw-{len(runtime.load_event_queue(cfg))}"
        watch_events.enqueue_event(cfg, {
            "event_id": event_id, "created_at": runtime.utc_now(), "event_key": event_id, "task_id": task_id,
            "target_agent": agent_id, "target_display_name": cfg["agents"][agent_id]["display_name"],
            "provider": cfg["agents"][agent_id]["provider"], "reason": reason, "message": "Go on",
            "context_files": [], "target_files": [], "metadata": {"task": card, "mode": "execution", **metadata},
        })
        return event_id

    def _r12_holders(self, cfg: dict) -> list[tuple[str, str]]:
        self._r8_process(cfg)
        return self._r4_disk_holders()

    def test_r12_finding1_a_card_is_only_delivered_under_its_own_name(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        for name in ("no name", "empty name", "blank name", "another card", "scopes without a card", "handoff"):
            for reason in ("operator_wakeup", "assignee_changed", "owned_ready_dispatch"):
                with self.subTest(name=name, reason=reason):
                    cfg = self._r12_inbox_board()
                    old = self.read_task(a)
                    self.assertTrue(self.transfer(transfer_id=f"r12-f1-{name}-{reason}").ok)
                    task_id, card, extra = {
                        "no name": (None, old, {}), "empty name": ("", old, {}), "blank name": ("  ", old, {}),
                        "another card": (a, {**self.read_task(a), "id": b}, {}),
                        "scopes without a card": (None, {"write_scopes": [self.COMMISSIONS]}, {}),
                        "handoff": (None, {}, {"handoff": {"task_id": a, "message": "take it"}}),
                    }[name]
                    self.assertTrue(self._r12_wake(cfg, b, "Codex2", self.read_task(b)))
                    self.assertFalse(self._r12_wake(cfg, task_id, "Claude2", card, reason, **extra))
                    self._r12_enqueue(cfg, task_id, "claude2", card, reason, **extra)
                    self.assertEqual(self._r12_holders(cfg), [(b, "codex2")])
                    self.assertEqual([w["agent_id"] for w in self._r4_disk_workers().values()], ["codex2"])
                    request = runtime.DeliveryRequest(
                        agent_id="claude2", provider="claude", delivery_mode="file_inbox", message="Go on",
                        task_id=task_id, reason=reason, metadata={"mode": "execution", "task": card, **extra},
                    )
                    ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
                    self.assertFalse(ok, outcome)

    def test_r12_finding1_a_wakeup_without_a_role_needs_the_seat(self) -> None:
        b = "UX5-BONUS"
        for name, change in (
            ("another seat", {}), ("not eligible", {"eligible_agents": ["Claude"]}), ("blocked", {"status": "blocked"}),
        ):
            for mode in ("execution", "coordination"):
                with self.subTest(name=name, mode=mode):
                    cfg = self._r12_inbox_board()
                    self.assertTrue(self.transfer(transfer_id=f"r12-f1-{name}-{mode}").ok)
                    whole = self.status_file.read_bytes()
                    board = self.read_board()
                    board["tasks"][1].update(change)
                    self.write_board(board)
                    seat = "Codex2" if change else "Claude2"
                    self.assertFalse(self._r12_wake(cfg, b, seat, self.read_task(b), metadata={"mode": mode}))
                    self._r12_enqueue(cfg, b, seat.lower(), self.read_task(b), mode=mode)
                    self.assertEqual(self._r12_holders(cfg), [])
                    self.assertEqual(self._r4_disk_workers(), {})
                    self.status_file.write_bytes(whole)
                    # Nobody is in the way of the one who holds the card.
                    self.assertTrue(self._r12_wake(cfg, b, "Codex2", self.read_task(b)))
                    self.assertEqual(self._r12_holders(cfg), [(b, "codex2")])
                    (worker,) = self._r4_disk_workers().values()
                    self.assertEqual(worker["request_snapshot"]["metadata"]["dispatch_role"], "owner")

    def test_r12_finding1_the_seat_is_checked_again_under_the_lock(self) -> None:
        cfg = self._r12_inbox_board()
        self.assertTrue(self.transfer(transfer_id="r12-f1-lock").ok)
        self.assertTrue(self._r12_wake(cfg, "UX5-BONUS", "Codex2", self.read_task("UX5-BONUS")))
        prepare = runtime.ensure_execution_workspace

        def workspace(*args):
            result = prepare(*args)
            self._r7_assign(cfg, "UX5-BONUS", "Claude2", "Claude")
            return result

        with mock.patch.object(runtime, "ensure_execution_workspace", side_effect=workspace) as prepared:
            self.assertEqual(self._r12_holders(cfg), [])
            prepared.assert_called_once()
        self.assertTrue(self._r12_wake(cfg, "UX5-BONUS", "Claude2", self.read_task("UX5-BONUS")))
        self.assertEqual(self._r12_holders(cfg), [("UX5-BONUS", "claude2")])

    def test_r12_finding1_coordination_without_a_card_goes_on(self) -> None:
        cfg = self._r12_inbox_board()
        self.assertTrue(self.transfer(transfer_id="r12-f1-chair").ok)
        self.assertTrue(self._r12_wake(cfg, None, "Claude2", {}, "chair_review:test", metadata={"mode": "coordination"}))
        self.assertTrue(self._r12_wake(cfg, "UX5-BONUS", "Codex2", self.read_task("UX5-BONUS")))
        self.assertEqual(self._r12_holders(cfg), [("UX5-BONUS", "codex2")])
        self.assertEqual({w["agent_id"] for w in self._r4_disk_workers().values()}, {"claude2", "codex2"})

    def test_r12_finding1_an_attempt_without_a_name_is_not_resumed(self) -> None:
        for name, named in (("no name", None), ("another card", "UX5-BONUS")):
            with self.subTest(name=name):
                cfg, _ = self._r9_resumable()
                state = json.loads(self.state_file.read_text(encoding="utf-8"))
                worker = state["workers"]["run-a"]
                worker["task_id"] = worker["request_snapshot"]["task_id"] = named
                self.write_runtime_state(state)
                queue = json.loads(self.approval_file.read_text(encoding="utf-8"))
                queue["history"][0]["task_id"] = named
                self.write_approval_queue(queue)
                approval = queue["history"][0]
                state = runtime_repo.load_runtime_state(cfg)
                with self._r9_resume() as started:
                    refusal, _ = runtime._resume_approved_worker(
                        cfg, state, {"providers": {}}, state["workers"]["run-a"], approval,
                    )
                self.assertEqual((refusal, started), ("dispatch_card_not_named", []))

    def _r12_split_repo(self) -> dict:
        """dev has kept.py in the directory; the main checkout is on a branch that has nothing to do with the cards."""
        cfg = self._r7_reset()
        for agent in ("claude2", "codex2"):
            cfg["agents"][agent]["adapter"] = "file_inbox"
        self.make_git_worktree(".")
        self.create_commissions_files(["kept.py"])
        self._r12_git("add", f"{self.COMMISSIONS}kept.py")
        self._r12_git("commit", "--allow-empty", "-m", "kept")
        self._r12_git("update-ref", "refs/remotes/origin/dev", "HEAD")
        self.create_commissions_files(["one.py", "two.py"])
        return cfg

    def _r12_split(self, transfer_id: str, *more: str):
        directory = self.COMMISSIONS
        return self.transfer(
            transfer_id=transfer_id, scopes=[f"{directory}one.py"],
            remaining_scopes={directory: [f"{directory}{name}" for name in ("two.py", *more)]},
        )

    def test_r12_finding2_a_split_covers_what_the_workers_will_find(self) -> None:
        in_scope = write_scope_transfer._landing_in_scope()
        for name in ("moved out", "deleted", "only on dev", "older branch of the source", "published branch of the target"):
            with self.subTest(name=name):
                cfg = self._r12_split_repo()
                kept = f"{self.COMMISSIONS}kept.py"
                if name == "deleted":
                    self._r12_git("rm", kept)
                else:
                    self._r12_git("mv", "-f", kept, "renamed-out.py")
                if name not in ("moved out", "deleted"):
                    base = self._r12_git("rev-parse", "HEAD")
                    self._r12_git("commit", "-m", "gone here")
                    if name != "only on dev":
                        self._r12_git("update-ref", "refs/remotes/origin/dev", "HEAD")
                        self._r12_git("update-ref", {
                            "older branch of the source": "refs/heads/claude2/ux5-attribution",
                            "published branch of the target": "refs/remotes/origin/codex2/ux5-bonus",
                        }[name], base)
                (self.root / "notes.txt").write_text("someone else's\n", encoding="utf-8")
                board = self.status_file.read_bytes()
                res = self._r12_split(f"r12-f2-{name}")
                self.assertFalse(res.ok, "a worker would find kept.py and nobody could write it")
                self.assertIn(kept, res.error)
                self.assertEqual(self.status_file.read_bytes(), board)
                res = self._r12_split(f"r12-f2-{name}", "kept.py")
                self.assertTrue(res.ok, res.error)
                for task_id, agent in (("UX5-ATTRIBUTION", "claude2"), ("UX5-BONUS", "codex2")):
                    ok, outcome, _ = self._r4_start(
                        cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(task_id, agent)
                    )
                    self.assertTrue(ok, outcome)
                scopes = [s for t in self.read_board()["tasks"] for s in t["write_scopes"]]
                for worker in self._r4_disk_workers().values():
                    workspace = Path(worker["workspace_root"])
                    self.assertNotEqual(workspace, self.root.resolve())
                    for path in (workspace / self.COMMISSIONS).rglob("*"):
                        found = path.relative_to(workspace).as_posix()
                        self.assertTrue(any(in_scope(found, scope) for scope in scopes), found)
                self._r12_drop_worktrees()

    def _r12_drop_worktrees(self) -> None:
        for worker in self._r4_disk_workers().values():
            self._r12_git("worktree", "remove", worker["workspace_root"])
        for ref in ("refs/heads/claude2/ux5-attribution", "refs/heads/codex2/ux5-bonus",
                    "refs/remotes/origin/codex2/ux5-bonus"):
            self._r12_git("update-ref", "-d", ref)

    def test_r12_finding2_dev_moves_while_the_split_is_committed(self) -> None:
        self._r12_split_repo()
        before = self.status_file.read_bytes()
        module = _load_task_board_module(self.root, AI_STATUS_SCRIPT)

        def publish(_state, _logs):
            self._r12_git("stash", "--include-untracked", "--", self.COMMISSIONS)
            self.create_commissions_files(["late.py"])
            self._r12_git("add", f"{self.COMMISSIONS}late.py")
            tree = self._r12_git("write-tree")
            self._r12_git("update-ref", "refs/remotes/origin/dev", self._r12_git("commit-tree", tree, "-m", "late"))
            self._r12_git("reset", "--hard")
            self._r12_git("stash", "pop")

        with mock.patch.object(module, "write_current_work", side_effect=publish):
            res = self._r12_split("r12-f2-late", "kept.py")
        self.assertFalse(res.ok, "late.py is on dev and in neither card")
        self.assertIn("late.py", res.error)
        self.assertEqual(self.status_file.read_bytes(), before)
        res = self._r12_split("r12-f2-late", "kept.py", "late.py")
        self.assertTrue(res.ok, res.error)

    def test_r12_finding3_nothing_works_from_a_board_that_has_a_card_twice(self) -> None:
        for order in ("older last", "newer last", "same card twice", "padded name"):
            with self.subTest(order=order):
                cfg = self._r12_inbox_board()
                old, before_b = self._r4_request("UX5-ATTRIBUTION", "claude2"), self._r4_request("UX5-BONUS", "codex2")
                before, after = map(json.loads, self._r10_boards(cfg, f"r12-f3-{order}"))
                first, second = {
                    "older last": (after, before), "newer last": (before, after), "same card twice": (after, after),
                    "padded name": (after, {"tasks": [{**t, "id": f" {t['id']} "} for t in before["tasks"]]}),
                }[order]
                current = self._r4_request("UX5-BONUS", "codex2")
                whole = self.status_file.read_bytes()
                text = json.dumps({**first, "tasks": first["tasks"] + second["tasks"]})
                with self._r10_board_reads(text):
                    for request in (old, before_b, current):
                        ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
                        self.assertEqual((ok, outcome), (False, "resource_admission:board_unreadable"))
                    self.assertFalse(self._r12_wake(cfg, "UX5-BONUS", "Codex2", after["tasks"][1]))
                    self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
                    self.assertEqual(self._r8_scan(cfg), [])
                    self._r8_refused(cfg, "progress", ["UX5-BONUS", "Which one?"], AI_NAME="Supervisor")
                self.assertEqual(self._r4_disk_workers(), {})
                self.assertEqual(self.status_file.read_bytes(), whole)
                ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), current)
                self.assertTrue(ok, outcome)
                self.assertEqual(self._r4_disk_holders(), [("UX5-BONUS", "codex2")])

    def _r12_swap_branches(self, cfg: dict) -> str:
        """A moves on to a new branch and leaves its old one to B."""
        branch = "claude2/ux5-attribution"
        self._r7_assign(cfg, "UX5-ATTRIBUTION", "Claude2", "Claude", execution_branch=f"{branch}-v2")
        self._r7_assign(cfg, "UX5-BONUS", "Codex2", "Codex", execution_branch=branch)
        return branch

    def _r12_workspaces(self) -> dict[str, str]:
        """The branch that is checked out where each card's attempt works."""
        return {
            worker["task_id"]: runtime._current_branch(Path(worker["workspace_root"]))
            for worker in self._r4_disk_workers().values() if worker["status"] in ACTIVE_WORKER_STATUSES
        }

    def test_r12_finding4_a_first_dispatch_follows_the_branch_the_card_has_now(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        for reason in ("assignee_changed", "owned_ready_dispatch"):
            with self.subTest(reason=reason):
                cfg = self._r12_inbox_board()
                self.assertTrue(self.transfer(transfer_id=f"r12-f4-{reason}").ok)
                stale = self.read_task(a)
                self._r12_enqueue(cfg, a, "claude2", stale, "assignee_changed")
                branch = self._r12_swap_branches(cfg)
                if reason == "owned_ready_dispatch":
                    self.event_queue_file.write_text("", encoding="utf-8")
                    request = self._r4_request(a, "claude2")
                    request.metadata["task"] = stale
                    ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
                    self.assertFalse(ok, outcome)
                self._r12_enqueue(cfg, b, "codex2", self.read_task(b), "assignee_changed")
                self._r8_process(cfg)
                self.assertEqual(self._r12_workspaces(), {b: branch})
                # A is not lost: the next dispatch takes the card as it is.
                self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
                self.assertEqual(self._r12_workspaces(), {a: f"{branch}-v2", b: branch})
                self._r12_drop_worktrees()
                self._r12_git("branch", "-D", f"{branch}-v2")

    def test_r12_finding4_the_branch_changes_while_the_workspace_is_made(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg = self._r12_inbox_board()
        self.assertTrue(self.transfer(transfer_id="r12-f4-lock").ok)
        prepare = runtime.ensure_execution_workspace

        def workspace(*args):
            result = prepare(*args)
            self._r12_swap_branches(cfg)
            return result

        with mock.patch.object(runtime, "ensure_execution_workspace", side_effect=workspace):
            ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(a, "claude2"))
        self.assertFalse(ok, outcome)
        self.assertEqual(self._r4_disk_workers(), {})
        ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(a, "claude2"))
        self.assertTrue(ok, outcome)
        self.assertEqual(self._r12_workspaces(), {a: "claude2/ux5-attribution-v2"})

    def test_r12_finding4_a_retry_does_not_go_back_to_a_branch_the_card_left(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        for moved in (False, True):
            with self.subTest(moved=moved):
                cfg = self._r12_inbox_board()
                self.assertTrue(self.transfer(transfer_id=f"r12-f4-retry-{moved}").ok)
                self._r12_enqueue(cfg, a, "claude2", self.read_task(a), "assignee_changed")
                self.assertEqual(self._r8_process(cfg)["workers"].keys(), self._r4_disk_workers().keys())
                state = runtime_repo.load_runtime_state(cfg)
                (parent,) = state["workers"]
                # The failed attempt had a process, and that is gone; nothing of it is left to be settled.
                state["workers"][parent].update(
                    status="retry_backoff", next_retry_at="2020-01-01T00:00:00Z", retry_count=1, mode="claude_cli",
                    payload_path=None,
                )
                runtime_repo.save_runtime_state(cfg, state)
                branch = self._r12_swap_branches(cfg) if moved else "claude2/ux5-attribution"
                state = runtime_repo.load_runtime_state(cfg)
                runtime.retry_due_workers(cfg, state, {"providers": {}}, datetime.now(timezone.utc))
                runtime_repo.save_runtime_state(cfg, state)
                if moved:
                    self.assertEqual(self._r12_workspaces(), {})
                    self.assertEqual(state["workers"][parent]["status"], "failed")
                    self._r12_enqueue(cfg, b, "codex2", self.read_task(b), "assignee_changed")
                    self._r8_process(cfg)
                    self.assertEqual(self._r12_workspaces(), {b: branch})
                else:
                    self.assertEqual(self._r12_workspaces(), {a: branch})
                self._r12_drop_worktrees()

    def test_r12_finding4_two_cards_never_share_a_worktree_at_the_same_time(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        cfg = self._r12_inbox_board()
        self.assertTrue(self.transfer(transfer_id="r12-f4-shared").ok)
        branch = "claude2/ux5-attribution"
        self._r7_assign(cfg, b, "Codex2", "Codex", execution_branch=branch)
        self._r12_enqueue(cfg, a, "claude2", self.read_task(a), "assignee_changed")
        event_id = self._r12_enqueue(cfg, b, "codex2", self.read_task(b), "assignee_changed")
        state = self._r8_process(cfg)
        self.assertEqual(self._r12_workspaces(), {a: branch})
        (run_id,) = state["workers"]
        record = state["queue"]["events"][event_id]
        self.assertEqual((record["status"], record["error"]), ("waiting_capacity", "resource_admission:workspace_in_use"))
        self._r5_command(cfg, "blocker", [a, "Over", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
        self._r5_tick(cfg)
        state = runtime_repo.load_runtime_state(cfg)
        for record in state["queue"]["events"].values():
            record.pop("next_retry_at", None)
        runtime_repo.save_runtime_state(cfg, state)
        self._r8_process(cfg)
        self.assertEqual(self._r12_workspaces(), {b: branch})

    def _r12_discard(self, path: Path) -> None:
        """Remove what this test put at ``path``; never anything outside its temporary root, or behind a link."""
        self.assertTrue(path.parent.resolve().is_relative_to(self.root.resolve()), path)
        if path.is_symlink():
            path.unlink()
        elif path.exists():
            shutil.rmtree(path)

    @contextmanager
    def _r12_replaced(self, worktree: Path, how: str):
        """The worktree stands aside, and something else is where it was."""
        worktree.rename(worktree.with_name("aside"))
        try:
            self._r12_replace(worktree, how)
            yield
        finally:
            self._r12_discard(worktree)
            if how == "linked to another worktree":
                self._r12_git("worktree", "remove", str(worktree.with_name("other")))
            worktree.with_name("aside").rename(worktree)

    def _r12_replace(self, worktree: Path, how: str) -> None:
        if how == "linked to the main checkout":
            worktree.symlink_to(self.root, target_is_directory=True)
        elif how == "linked to where it went":
            worktree.symlink_to(worktree.with_name("aside"), target_is_directory=True)
        elif how == "linked to another worktree":
            other = worktree.with_name("other")
            self._r12_git("worktree", "add", "--detach", str(other), "origin/dev")
            worktree.symlink_to(other, target_is_directory=True)
        else:
            worktree.mkdir()
            if how != "plain directory":
                subprocess.run(["git", "init", "-b", "claude2/ux5-attribution", str(worktree)], check=True, capture_output=True)
            if how == "copy of the repository":
                for args in (("fetch", str(self.root), "refs/remotes/origin/dev:refs/remotes/origin/dev"),
                             ("reset", "--hard", "origin/dev")):
                    subprocess.run(["git", "-C", str(worktree), *args], check=True, capture_output=True)

    R12_REPLACEMENTS = (
        "linked to the main checkout", "linked to where it went", "linked to another worktree", "plain directory",
        "another repository", "copy of the repository",
    )

    def test_r12_finding5_a_transfer_looks_for_the_worktree_that_was_registered(self) -> None:
        for how in self.R12_REPLACEMENTS:
            with self.subTest(how=how):
                cfg = self._r7_reset()
                self.make_git_worktree(".")
                worktree = runtime.ensure_execution_workspace(cfg, self._r4_request("UX5-ATTRIBUTION", "claude2"), None)[0]
                unsaved = worktree / self.COMMISSIONS / "unsaved.py"
                unsaved.parent.mkdir(parents=True, exist_ok=True)
                unsaved.write_text("work\n", encoding="utf-8")
                board = self.status_file.read_bytes()
                self.assertFalse(self.transfer(transfer_id=f"r12-f5-{how}").ok)
                try:
                    with self._r12_replaced(worktree, how):
                        res = self.transfer(transfer_id=f"r12-f5-{how}")
                        self.assertFalse(res.ok, "unsaved.py is still in the worktree that was moved")
                        self.assertIn(str(worktree), res.error)
                        self.assertEqual(self.status_file.read_bytes(), board)
                finally:
                    unsaved.unlink()
                res = self.transfer(transfer_id=f"r12-f5-{how}")
                self.assertTrue(res.ok, res.error)
                self._r12_git("worktree", "remove", str(worktree))

    def test_r12_finding5_a_resume_needs_the_worktree_of_this_repository(self) -> None:
        for how in self.R12_REPLACEMENTS:
            with self.subTest(how=how):
                cfg, worktree = self._r9_resumable()
                with self._r12_replaced(worktree, how), self._r9_resume() as started:
                    for _ in range(2):
                        self._r5_tick(cfg)
                    self.assertEqual(started, [])
                cfg, _ = self._r9_resumable()
                with self._r9_resume() as started:
                    self._r5_tick(cfg)
                self.assertEqual([Path(item["cwd"]).resolve() for item in started], [worktree])
        # The way it was reported: Git knows where the worktree went.
        cfg, worktree = self._r9_resumable()
        self._r10_move_worktree(worktree, worktree.with_name("aside"))
        self._r12_replace(worktree, "another repository")
        with self._r9_resume() as started:
            self._r5_tick(cfg)
        self.assertEqual(started, [])

    def test_r12_finding5_no_first_dispatch_into_another_repository(self) -> None:
        cfg = self._r12_inbox_board()
        self.assertTrue(self.transfer(transfer_id="r12-f5-first").ok)
        request = self._r4_request("UX5-ATTRIBUTION", "claude2")
        worktree = runtime.ensure_execution_workspace(cfg, request, None)[0]
        for how in self.R12_REPLACEMENTS:
            if how == "plain directory":
                continue  # Git makes a new worktree there, or finds nothing in the way.
            with self.subTest(how=how), self._r12_replaced(worktree, how):
                ok, outcome, _ = self._r4_start(
                    cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-ATTRIBUTION", "claude2")
                )
                self.assertFalse(ok, outcome)
                self.assertTrue(outcome.startswith("resource_admission:"), outcome)
                self.assertEqual(self._r4_disk_workers(), {})
        ok, outcome, _ = self._r4_start(
            cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-ATTRIBUTION", "claude2")
        )
        self.assertTrue(ok, outcome)

    def test_r12_finding5_the_workspace_is_replaced_before_the_lock(self) -> None:
        """With a repository, and in a place without one, where only the directory itself can be compared."""
        for repository in (True, False):
            for how in ("linked to the main checkout", "plain directory", "another repository"):
                with self.subTest(repository=repository, how=how):
                    case = WriteScopeTransferTests()
                    case.setUp()
                    self.addCleanup(case.doCleanups)
                    cfg = case._r12_inbox_board() if repository else case._r7_reset()
                    cfg["agents"]["claude2"]["adapter"] = "file_inbox"
                    request = case._r4_request("UX5-ATTRIBUTION", "claude2")
                    if repository:
                        made = runtime.ensure_execution_workspace(cfg, request, None)
                    else:
                        made = (case.root / "made" / "workspace", "claude2/ux5-attribution", "dev", "existing_worktree")
                        made[0].mkdir(parents=True)
                    replaced = case._r12_replaced(made[0], how)

                    def provision(*_args):
                        return made

                    lock = runtime._board_transaction

                    @contextmanager
                    def replaced_before_the_lock(config):
                        replaced.__enter__()
                        with lock(config):
                            yield

                    with (
                        mock.patch.object(runtime, "ensure_execution_workspace", side_effect=provision),
                        mock.patch.object(runtime, "_board_transaction", replaced_before_the_lock),
                    ):
                        ok, outcome, _ = case._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
                    self.assertEqual((ok, outcome), (False, "resource_admission:workspace_changed"))
                    self.assertEqual(case._r4_disk_workers(), {})
                    replaced.__exit__(None, None, None)
                    with mock.patch.object(runtime, "ensure_execution_workspace", side_effect=provision):
                        ok, outcome, _ = case._r4_start(
                            cfg, runtime_repo.load_runtime_state(cfg), case._r4_request("UX5-ATTRIBUTION", "claude2")
                        )
                    self.assertTrue(ok, outcome)

    def test_r12_finding5_a_card_can_work_on_dev_itself(self) -> None:
        for holder, owner in (("UX5-ATTRIBUTION", "Claude2"), ("UX5-BONUS", "Codex2")):
            for assigned in (True, False):
                with self.subTest(holder=holder, assigned=assigned):
                    cfg = self._r7_reset()
                    self.make_git_worktree(".")
                    self._r12_git("switch", "-C", "dev", "origin/dev")
                    if assigned:
                        self._r7_assign(cfg, holder, owner, "Claude", execution_branch="dev")
                    self.create_commissions_files(["later.py"])
                    res = self.transfer(transfer_id=f"r12-f5-{holder}-{assigned}")
                    # Without the assignment dev is everyone's, and the file is not known to be a card's.
                    self.assertEqual(res.ok, not assigned, res.error)
                    if assigned:
                        self.assertIn("later.py", res.error)
                        (self.root / self.COMMISSIONS / "later.py").unlink()
                        res = self.transfer(transfer_id=f"r12-f5-{holder}-{assigned}")
                        self.assertTrue(res.ok, res.error)
                    self._r12_git("switch", "feature/work")

    def test_r12_finding6_an_ambiguous_approval_file_resumes_nothing(self) -> None:
        pending = {"worker_run_id": "run-a", "task_id": "UX5-ATTRIBUTION", "approval_id": "approval-2", "status": "pending"}

        def ambiguous(name: str, queue: dict) -> str:
            allowed = queue["history"][0]
            if name == "pending twice":
                return self._r11_repeat(json.dumps({**queue, "pending": [pending]}), "pending", [])
            if name == "history twice":
                return self._r11_repeat(json.dumps({**queue, "history": [{**allowed, "decision": "deny"}]}), "history", [allowed])
            if name == "two documents":
                return json.dumps(queue) + "\n" + json.dumps({**queue, "pending": [pending]})
            if name == "both decisions":
                return json.dumps({**queue, "history": [{**allowed, "decision": "deny"}, allowed]})
            return json.dumps({**queue, **{
                "pending is no list": {"pending": {}}, "history is no list": {"history": {"0": allowed}},
                "broken entry": {"pending": ["approval-2"]},
                "entry without a run": {"pending": [{**pending, "worker_run_id": None}]},
                "run is no text": {"pending": [{**pending, "worker_run_id": ["run-a"]}]},
                "allowed and pending": {"pending": [{**pending, "worker_run_id": "run-b", "approval_id": "approval-1"}]},
            }[name]})

        for name in (
            "pending twice", "history twice", "two documents", "both decisions", "pending is no list", "history is no list",
            "broken entry", "entry without a run", "run is no text", "allowed and pending",
        ):
            with self.subTest(name=name):
                self.write_approval_queue({"version": 1, "pending": [], "history": []})
                cfg, worktree = self._r9_resumable()
                queue = json.loads(self.approval_file.read_text(encoding="utf-8"))
                text = ambiguous(name, queue)
                self.approval_file.write_text(text, encoding="utf-8")
                with self._r9_resume() as started:
                    for _ in range(2):
                        self._r5_tick(cfg)
                    self.assertEqual(started, [])
                    lease = self._r4_disk_workers()["run-a"]
                    self.assertEqual((lease["status"], lease.get("last_approval_id")), ("suspended_approval", None))
                    self.assertEqual(self.approval_file.read_text(encoding="utf-8"), text)
                    other = {**pending, "worker_run_id": "run-b", "task_id": "UX5-BONUS"}
                    self.write_approval_queue({**queue, "pending": [other]})
                    self._r5_tick(cfg)
                self.assertEqual([Path(item["cwd"]).resolve() for item in started], [worktree])


    # Round 13: control runs with scopes, contradictory modes, lost runtime directories, padded card ids,
    # moved or linked worktrees, and approvals for another operation.

    R13_CONTROL = {
        "planning": {"mode": "planning"}, "coordination": {"mode": "coordination"},
        "chair": {"mode": "coordination", "control_role": "chair"},
    }

    def _r13_runs(self, task_id: str) -> list[str]:
        """Attempts on this card that nobody reported the end of, also after their record was pruned."""
        state = json.loads(self.state_file.read_text(encoding="utf-8"))
        return [
            run_id for records in (state["workers"], state["maintenance"]["pruned_worker_evidence"])
            for run_id, worker in records.items()
            if worker["task_id"] == task_id and (
                worker["status"] in ACTIVE_WORKER_STATUSES or runtime_repo.delivery_is_unsettled(worker)
            )
        ]

    def _r13_inbox_board(self) -> dict:
        """Seats with room for more than one attempt, so that only the card and its scopes can refuse one."""
        cfg = self._r12_inbox_board()
        cfg["ready_dispatcher"] = {"max_tasks_per_agent": 9}
        return cfg

    def _r13_due_again(self, cfg: dict) -> None:
        state = runtime_repo.load_runtime_state(cfg)
        for record in state["queue"]["events"].values():
            record.pop("next_retry_at", None)
        runtime_repo.save_runtime_state(cfg, state)

    def test_r13_finding1_a_control_run_with_scopes_needs_its_card(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        for name, metadata in self.R13_CONTROL.items():
            for how in ("no cards", "empty file", "missing", "card gone"):
                with self.subTest(name=name, how=how):
                    cfg = self._r13_inbox_board()
                    old = self.read_task(a)
                    self.assertTrue(self.transfer(transfer_id=f"r13-f1-{name}-{how}").ok)
                    self.assertTrue(self._r12_wake(cfg, b, "Codex2", self.read_task(b)))
                    self.assertEqual(self._r12_holders(cfg), [(b, "codex2")])
                    with self._r11_board(how):
                        self._r12_enqueue(cfg, a, "claude2", old, **metadata)
                        self._r8_process(cfg)
                        request = self._r4_request(a, "claude2") if how == "card gone" else None
                        if request is None:
                            request = runtime.DeliveryRequest(
                                agent_id="claude2", provider="claude", delivery_mode="file_inbox", message="Go on",
                                task_id=a, reason="operator_wakeup", metadata={},
                            )
                        request.reason, request.metadata = "operator_wakeup", {"task": old, **metadata}
                        ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
                        self.assertFalse(ok, outcome)
                    self.assertEqual(self._r4_disk_holders(), [(b, "codex2")])
                    # With the board back the old wake-up is still about scopes A no longer has.
                    self._r13_due_again(cfg)
                    self._r8_process(cfg)
                    self.assertEqual(self._r13_runs(a), [])

    def test_r13_finding1_the_card_vanishes_while_the_workspace_is_made(self) -> None:
        a = "UX5-ATTRIBUTION"
        prepare = runtime.ensure_execution_workspace
        for name, metadata in self.R13_CONTROL.items():
            if name == "chair":
                continue  # It is refused a card with scopes before there is any workspace.
            for how in ("no cards", "missing"):
                with self.subTest(name=name, how=how):
                    cfg = self._r13_inbox_board()
                    request = self._r4_request(a, "claude2", **metadata)
                    request.reason = "operator_wakeup"
                    gone = self._r11_board(how)

                    def workspace(*args):
                        result = prepare(*args)
                        gone.__enter__()
                        return result

                    with mock.patch.object(runtime, "ensure_execution_workspace", side_effect=workspace) as prepared:
                        try:
                            ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
                        finally:
                            gone.__exit__(None, None, None)
                    prepared.assert_called_once()
                    self.assertFalse(ok, outcome)
                    self.assertEqual(self._r4_disk_workers(), {})

    def test_r13_finding1_an_old_control_run_cannot_work_on_the_card(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        for name, metadata in self.R13_CONTROL.items():
            with self.subTest(name=name):
                cfg = self._r7_reset()
                old = self.read_task(a)
                self.assertTrue(self.transfer(transfer_id=f"r13-f1-run-{name}").ok)
                run_id = f"run-{name}"
                self._r9_lease(cfg, run_id, role="chair" if name == "chair" else "worker", request_snapshot={
                    "task_id": a, "reason": "operator_wakeup", "metadata": {"task": old, **metadata},
                })
                identity = {"AI_NAME": "Claude2", "ORCH_RUN_ID": run_id}
                for command in ("start", "progress", "note"):
                    self.assertIn(run_id, self._r8_refused(cfg, command, [a, "Old scopes"], **identity))
                self._r8_refused(cfg, "start", [b, "Not mine"], **{**identity, "AI_NAME": "Codex2"})
                self.assertEqual(self.read_task(a)["status"], "backlog")
                # On the card as it is now the same kind of run may report.
                self._r9_lease(cfg, run_id, request_snapshot={
                    "task_id": a, "reason": "operator_wakeup", "metadata": {"task": self.read_task(a), **metadata},
                })
                self._r5_command(cfg, "note", [a, "Looked at it"], **identity)
                self._r9_end_lease(cfg, run_id)

    def test_r13_finding1_looking_after_the_board_goes_on(self) -> None:
        a = "UX5-ATTRIBUTION"
        for name, metadata in self.R13_CONTROL.items():
            with self.subTest(name=name):
                cfg = self._r13_inbox_board()
                request = runtime.DeliveryRequest(
                    agent_id="codex2", provider="codex", delivery_mode="file_inbox", message="Plan the next step",
                    task_id="PLANNING-ROUND-CODEX2", reason="planning:consensus-packet.md",
                    metadata={**metadata, "task": {"id": "PLANNING-ROUND-CODEX2", "task_class": "planning"}},
                )
                for how in ("no cards", None):
                    with self._r11_board(how) if how else nullcontext():
                        ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
                    self.assertTrue(ok, outcome)
                    # It has no card of its own, so it may look after the others.
                    self._r5_command(cfg, "note", [a, "Seen"], AI_NAME="Codex2", ORCH_RUN_ID=outcome)
                # It writes nothing, so nobody waits for it, and the scopes can still move.
                self.assertTrue(self.transfer(transfer_id=f"r13-f1-free-{name}").ok)
                self.assertTrue(self._r12_wake(cfg, a, "Claude2", self.read_task(a), metadata=metadata))
                self._r8_process(cfg)
                self.assertEqual(len(self._r13_runs(a)), 1)

    def test_r13_finding2_a_card_has_one_writer_whatever_mode_the_event_names(self) -> None:
        b = "UX5-BONUS"
        for mode in ("planning", "coordination"):
            for reason in ("assignee_changed", "operator_wakeup"):
                for first in ("event", "dispatch"):
                    with self.subTest(mode=mode, reason=reason, first=first):
                        cfg = self._r13_inbox_board()
                        self.assertTrue(self.transfer(transfer_id=f"r13-f2-{mode}-{reason}-{first}").ok)
                        late = runtime_repo.load_runtime_state(cfg)
                        self.assertTrue(
                            self._r12_wake(cfg, b, "Codex2", self.read_task(b), reason, metadata={"mode": mode})
                        )
                        if first == "event":
                            self._r8_process(cfg)
                            ok, outcome, _ = self._r4_start(cfg, late, self._r4_request(b, "codex2"))
                            self.assertEqual((ok, outcome), (False, "resource_admission:task_writer_active"))
                        else:
                            ok, outcome, _ = self._r4_start(cfg, late, self._r4_request(b, "codex2"))
                            self.assertTrue(ok, outcome)
                            self._r8_process(cfg)
                        # Once that one is settled, the card goes to the next attempt.
                        (run_id,) = self._r13_runs(b)
                        state = json.loads(self.state_file.read_text(encoding="utf-8"))
                        records = state["workers"], state["maintenance"]["pruned_worker_evidence"]
                        for record in (known[run_id] for known in records if run_id in known):
                            record.update(status="completed", settled_by_run_id=run_id)
                            record.pop("delivery_phase", None)
                        self.write_runtime_state(state)
                        ok, outcome, _ = self._r4_start(
                            cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(b, "codex2", mode=mode)
                        )
                        self.assertTrue(ok, outcome)

    def test_r13_finding2_a_planning_card_is_dispatched_to_its_owner_once(self) -> None:
        """The dispatcher itself runs planning cards in planning mode."""
        b = "UX5-BONUS"
        for scoped in (True, False):
            with self.subTest(scoped=scoped):
                cfg = self._r13_inbox_board()
                self.assertTrue(self.transfer(transfer_id=f"r13-f2-class-{scoped}").ok)
                board = self.read_board()
                board["tasks"][1]["task_class"] = "planning"
                if not scoped:
                    for key in ("write_scopes", "write_scope_version"):
                        board["tasks"][1].pop(key)
                self.write_board(board)
                copies = [runtime_repo.load_runtime_state(cfg) for _ in range(2)]
                outcomes = [
                    self._r4_start(cfg, state, self._r4_request(b, "codex2", mode="planning")) for state in copies
                ]
                self.assertEqual([ok for ok, _, _ in outcomes], [True, False], outcomes)
                self.assertEqual(outcomes[1][1], "resource_admission:task_writer_active")
                # Without scopes it can write nothing another card holds.
                ok, outcome, _ = self._r4_start(
                    cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-ATTRIBUTION", "claude2")
                )
                self.assertTrue(ok, outcome)

    def test_r13_finding2_retry_and_resume_count_as_writers_in_any_mode(self) -> None:
        a = "UX5-ATTRIBUTION"
        for path in ("retry", "resume"):
            with self.subTest(path=path):
                if path == "resume":
                    cfg, worktree = self._r9_resumable(mode="planning")
                else:
                    cfg = self._r13_inbox_board()
                    self.assertTrue(self.transfer(transfer_id="r13-f2-retry").ok)
                    self._r12_enqueue(cfg, a, "claude2", self.read_task(a), "assignee_changed")
                    ((parent, worker),) = self._r8_process(cfg)["workers"].items()
                    worker["request_snapshot"]["metadata"]["mode"] = "planning"
                    # The failed attempt had a process, and that is gone; nothing of it is left to be settled.
                    self._r9_lease(
                        cfg, parent, status="retry_backoff", next_retry_at="2020-01-01T00:00:00Z", retry_count=1,
                        mode="claude_cli", payload_path=None, request_snapshot=worker["request_snapshot"],
                    )
                self._r9_lease(cfg, "run-other")

                def attempt() -> int:
                    if path == "resume":
                        with self._r9_resume() as started:
                            self._r5_tick(cfg)
                        return len(started)
                    before = set(self._r4_disk_workers())
                    state = runtime_repo.load_runtime_state(cfg)
                    state["workers"][parent]["next_retry_at"] = "2020-01-01T00:00:00Z"
                    state["workers"].pop("run-other", None)  # This copy never heard of it.
                    state.baseline["workers"].pop("run-other", None)
                    runtime.retry_due_workers(cfg, state, {"providers": {}}, datetime.now(timezone.utc))
                    runtime_repo.save_runtime_state(cfg, state)
                    return len(set(self._r4_disk_workers()) - before)

                self.assertEqual(attempt(), 0)
                self._r9_end_lease(cfg, "run-other")
                self.assertEqual(attempt(), 1)
                self.assertEqual(attempt(), 0)

    def test_r13_finding2_a_chair_run_is_never_an_owners_dispatch(self) -> None:
        b = "UX5-BONUS"
        cfg = self._r13_inbox_board()
        self.assertTrue(self.transfer(transfer_id="r13-f2-chair").ok)
        for reason in ("assignee_changed", "owned_ready_dispatch"):
            for mode in ("execution", "coordination"):
                with self.subTest(reason=reason, mode=mode):
                    request = self._r4_request(b, "codex2", mode=mode, control_role="chair")
                    request.reason = reason
                    ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
                    self.assertFalse(ok, outcome)
        self.assertEqual(self._r4_disk_workers(), {})

    def test_r13_finding2_a_control_lease_with_scopes_blocks_the_transfer_of_them(self) -> None:
        for name, metadata in {**self.R13_CONTROL, "owner": {"mode": "planning", "dispatch_role": "owner"}}.items():
            for pruned in (False, True):
                with self.subTest(name=name, pruned=pruned):
                    cfg = self._r7_reset()
                    self._r4_third_card("UX5-THIRD", "done", [self.COMMISSIONS])
                    self._r9_lease(
                        cfg, "run-third", "UX5-THIRD", status="manual_pending", pid=None, mode="file_inbox",
                        role="chair" if name == "chair" else "worker", queue_event_id="evt-third",
                        request_snapshot={"task_id": "UX5-THIRD", "metadata": {"task": self.read_task("UX5-THIRD"), **metadata}},
                    )
                    if pruned:
                        state = self._r4_reload_and_save(cfg)
                        self.assertNotIn("run-third", state["workers"])
                        self._r10_evict_history(cfg)
                    res = self.transfer(transfer_id=f"r13-f2-third-{name}-{pruned}")
                    self.assertFalse(res.ok)
                    self.assertIn("run-third", res.error)

    def _r13_runtime_directory(self) -> tuple[dict, Path]:
        """A board whose supervisor keeps its state in a directory of its own."""
        cfg = self._r13_inbox_board()
        directory = self.root / "runtime"
        directory.mkdir()
        self.state_file = self.state_file.rename(directory / "state.json")
        self.addCleanup(setattr, self, "state_file", self.root / "state.json")
        cfg["paths"]["state_file"] = self.config["paths"]["state_file"] = str(self.state_file)
        (self.root / ".orchestrator" / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        return cfg, directory

    def test_r13_finding3_a_lost_runtime_directory_is_no_first_start(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        cfg, directory = self._r13_runtime_directory()
        self.assertTrue(self.transfer(transfer_id="r13-f3").ok)
        early = runtime_repo.load_runtime_state(cfg)
        ok, run_id, _ = self._r4_start(cfg, early, self._r4_request(b, "codex2"))
        self.assertTrue(ok, run_id)
        reader = {"AI_NAME": "Codex2", "ORCH_RUN_ID": run_id}
        self._r5_command(cfg, "progress", [b, "Working"], **reader)
        content = self.state_file.read_bytes()
        aside = self.root / "aside"
        directory.rename(aside)
        for emptied in (False, True):
            with self.subTest(emptied=emptied):
                if emptied:
                    directory.mkdir()  # Someone, or something, made the directory again.
                for state in (early, {"workers": {}, "queue": {"events": {}}}):
                    for request in (self._r4_request(b, "codex2"), self._r4_request(a, "claude2")):
                        ok, outcome, _ = self._r4_start(cfg, state, request)
                        self.assertEqual((ok, outcome), (False, "resource_admission:runtime_state_unreadable"))
                watcher = {"initialized_at": "2026-12-28T00:00:00Z", "watcher": {}, "seen_event_keys": {}}
                for write in (
                    lambda: runtime_repo.load_runtime_state(cfg),
                    lambda: runtime_repo.save_runtime_state(cfg, early),
                    lambda: runtime_repo.save_runtime_state(cfg, {"workers": {}}),
                    lambda: runtime_repo.save_watcher_state(cfg, watcher),
                    lambda: runtime_repo.persist_worker_lease(cfg, early, "run-x", {"run_id": "run-x"}),
                    lambda: runtime_repo.release_worker_lease(cfg, early, "run-x"),
                    lambda: runtime.run_once(cfg, watch=True, quiet=True, manage_pid_file=False),
                ):
                    with self.assertRaises(runtime_repo.RuntimeStateLost):
                        write()
                self._r8_refused(cfg, "progress", [b, "Still here"], **reader)
                self.assertFalse(self.transfer(transfer_id="r13-f3-again").ok)
                self.assertFalse(self.state_file.exists())
                self.assertEqual(directory.exists(), emptied)
        shutil.rmtree(directory)
        aside.rename(directory)
        self.assertEqual(self.state_file.read_bytes(), content)
        ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(b, "codex2"))
        self.assertFalse(ok, outcome)
        self._r5_command(cfg, "progress", [b, "Going on"], **reader)
        self.assertEqual(self._r13_runs(b), [run_id])

    def test_r13_finding3_a_first_start_records_its_first_lease(self) -> None:
        b = "UX5-BONUS"
        for loaded in (True, False):
            with self.subTest(loaded=loaded):
                case = WriteScopeTransferTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                cfg = case._r13_inbox_board()
                self.assertTrue(case.transfer(transfer_id="r13-f3-first").ok)
                case.state_file = case.root / "never" / "made" / "state.json"
                cfg["paths"]["state_file"] = str(case.state_file)
                case.config["paths"]["state_file"] = str(case.state_file)
                (case.root / ".orchestrator" / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
                state = runtime_repo.load_runtime_state(cfg) if loaded else {"workers": {}, "queue": {"events": {}}}
                seen: list[list[str]] = []
                from adapters.file_inbox import FileInboxAdapter

                deliver = FileInboxAdapter.deliver

                def recorded_first(adapter, request):
                    seen.append([worker["status"] for worker in case._r4_disk_workers().values()])
                    return deliver(adapter, request)

                with mock.patch.object(FileInboxAdapter, "deliver", recorded_first):
                    ok, run_id, _ = case._r4_start(cfg, state, case._r4_request(b, "codex2"))
                self.assertTrue(ok, run_id)
                self.assertEqual(seen, [["started"]])
                self.assertEqual(case._r4_disk_holders(), [(b, "codex2")])
                shutil.rmtree(case.root / "never")
                with self.assertRaises(runtime_repo.RuntimeStateLost) as refused:
                    runtime_repo.load_runtime_state(cfg)
                # Starting over is an operator decision, and the message names everything it takes.
                for marker in (
                    runtime_repo.state_file_marker_path(case.state_file),
                    runtime_repo.board_state_marker_path(case.status_file),
                ):
                    self.assertIn(str(marker), str(refused.exception))
                runtime_repo.board_state_marker_path(case.status_file).unlink()
                self.assertEqual(runtime_repo.load_runtime_state(cfg)["workers"], {})

    def test_r13_finding3_no_delivery_when_the_lease_cannot_be_recorded(self) -> None:
        cfg, directory = self._r13_runtime_directory()
        self.assertTrue(self.transfer(transfer_id="r13-f3-lease").ok)
        state = runtime_repo.load_runtime_state(cfg)
        reserve = runtime.open_worker_lease

        def lost_before_the_lease(*args, **kwargs):
            directory.rename(self.root / "aside")
            return reserve(*args, **kwargs)

        with self._r4_delivery() as delivered, mock.patch.object(
            runtime, "open_worker_lease", side_effect=lost_before_the_lease
        ):
            ok, outcome, _ = self._r4_start(cfg, state, self._r4_request("UX5-BONUS", "codex2"))
        self.assertEqual((ok, outcome), (False, "resource_admission:runtime_state_unreadable"))
        self.assertEqual((delivered, state["workers"]), ([], {}))

    def test_r13_finding4_a_card_id_is_written_one_way(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg = self._r7_reset()
        logs = len(self.read_logs())
        for task_id in (f"{a} ", f" {a}", f"{a}\t", f"{a}\n", f"{a}\u00a0", f"{a}\u200b", "UX5 NEW", "UX5-NEW ", "", " "):
            for metadata in ({}, {"write_scopes": ["docs/new/"], "mutates_canonical": True}):
                with self.subTest(task_id=task_id, scoped=bool(metadata)):
                    self._r8_refused(
                        cfg, "assign", [task_id, "Claude2", "Claude", "Test"], TASK_METADATA_JSON=json.dumps(metadata),
                    )
        self.assertEqual(len(self.read_logs()), logs)
        self._r5_command(cfg, "assign", ["UX5-NEW", "Claude2", "Claude", "Test"])
        self.assertEqual([task["id"] for task in self.read_board()["tasks"]], [a, "UX5-BONUS", "UX5-NEW"])
        self.assertTrue(self.transfer(transfer_id="r13-f4").ok)

    def test_r13_finding4_no_command_leaves_a_card_twice(self) -> None:
        cfg = self._r7_reset()
        module = _load_task_board_module(self.root, AI_STATUS_SCRIPT)

        def twice(state, _args):
            state["tasks"].append(deepcopy(state["tasks"][0]))

        with mock.patch.object(module, "command_note", twice):
            self.assertIn("twice", self._r8_refused(cfg, "note", ["UX5-ATTRIBUTION", "x"]))

    def test_r13_finding4_a_padded_card_moves_nothing(self) -> None:
        a = "UX5-ATTRIBUTION"
        for card, handoff in ((f"{a} ", f"{a} "), (f"{a} ", a), (a, f"{a} "), (f" {a}", None)):
            with self.subTest(card=card, handoff=handoff):
                cfg = self._r13_inbox_board()
                board = self.read_board()
                board["tasks"][0]["id"] = card
                if handoff:
                    board["handoffs"] = [{"task_id": handoff, "from": "Claude", "to": "Claude2", "status": "pending"}]
                self.write_board(board)
                before, logs = self.status_file.read_bytes(), len(self.read_logs())
                res = self.transfer(source_id=card, transfer_id=f"r13-f4-{card}-{handoff}")
                self.assertFalse(res.ok)
                self.assertEqual((self.status_file.read_bytes(), len(self.read_logs())), (before, logs))
                if card != a:
                    # Leases and events name cards without the padding, so none could be matched to this one.
                    request = self._r4_request("UX5-BONUS", "codex2")
                    ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
                    self.assertEqual((ok, outcome), (False, "resource_admission:board_unreadable"))

    def _r13_give_branch(self, cfg: dict, branch: str) -> str:
        """B is sent to ``branch`` and woken; returns the id of the event."""
        b = "UX5-BONUS"
        self._r7_assign(cfg, b, "Codex2", "Codex", execution_branch=branch)
        return self._r12_enqueue(cfg, b, "codex2", self.read_task(b), "assignee_changed")

    def test_r13_finding5_a_moved_worktree_still_belongs_to_its_attempt(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        branch = "claude2/ux5-attribution"
        for name in ("moved", "moved to another branch", "branch renamed", "older lease"):
            with self.subTest(name=name):
                case = WriteScopeTransferTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                cfg = case._r13_inbox_board()
                self.assertTrue(case.transfer(transfer_id=f"r13-f5-{name}").ok)
                case._r12_enqueue(cfg, a, "claude2", case.read_task(a), "assignee_changed")
                ((run_id, worker),) = case._r8_process(cfg)["workers"].items()
                worktree = Path(worker["workspace_root"])
                inode = worktree.stat().st_ino
                moved = worktree.with_name("moved")
                case._r10_move_worktree(worktree, moved)
                wanted = branch
                if name == "moved to another branch":
                    wanted = "claude2/other"
                    subprocess.run(["git", "-C", str(moved), "switch", "-c", wanted], check=True, capture_output=True)
                elif name == "branch renamed":
                    wanted = "claude2/renamed"
                    case._r12_git("branch", "-m", branch, wanted)
                elif name == "older lease":
                    state = json.loads(case.state_file.read_text(encoding="utf-8"))
                    state["workers"][run_id].pop("workspace_git_dir", None)
                    state["workers"][run_id]["request_snapshot"]["metadata"].pop("workspace_git_dir", None)
                    case.write_runtime_state(state)
                event_id = case._r13_give_branch(cfg, wanted)
                for _ in range(2):
                    state = case._r8_process(cfg)
                    self.assertEqual(case._r13_runs(b), [])
                    self.assertEqual(state["queue"]["events"][event_id]["error"], "resource_admission:workspace_in_use")
                    case._r13_due_again(cfg)
                # Once A's attempt has reported its end, the worktree is free.
                case._r5_command(cfg, "blocker", [a, "Over", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
                case._r5_tick(cfg)
                case._r13_due_again(cfg)
                case._r8_process(cfg)
                ((_, worker),) = [item for item in case._r4_disk_workers().items() if item[1]["task_id"] == b]
                self.assertEqual(Path(worker["workspace_root"]).stat().st_ino, inode)

    def test_r13_finding5_pruned_evidence_still_names_the_worktree(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        cfg = self._r13_inbox_board()
        self.assertTrue(self.transfer(transfer_id="r13-f5-pruned").ok)
        self._r12_enqueue(cfg, a, "claude2", self.read_task(a), "assignee_changed")
        ((run_id, worker),) = self._r8_process(cfg)["workers"].items()
        self.event_queue_file.write_text("", encoding="utf-8")
        self._r4_reload_and_save(cfg)
        self.assertEqual(self._r4_disk_workers(), {})
        worktree = Path(worker["workspace_root"])
        self._r10_move_worktree(worktree, worktree.with_name("moved"))
        self._r13_give_branch(cfg, "claude2/ux5-attribution")
        self._r8_process(cfg)
        self.assertEqual(self._r13_runs(b), [])

    def test_r13_finding5_a_link_in_the_place_of_a_worktree_is_not_followed(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        cfg = self._r13_inbox_board()
        self.assertTrue(self.transfer(transfer_id="r13-f5-link").ok)
        base = runtime._worker_worktree_base(cfg, self.root)
        base.mkdir(parents=True, exist_ok=True)
        links = {}
        for task_id, owner, reviewer in ((a, "Claude2", "Claude"), (b, "Codex2", "Codex")):
            self._r7_assign(cfg, task_id, owner, reviewer, execution_branch="feature/work")
            links[task_id] = base / runtime._agent_task_slug(owner.lower(), task_id)
            links[task_id].symlink_to(self.root, target_is_directory=True)
            self._r12_enqueue(cfg, task_id, owner.lower(), self.read_task(task_id), "assignee_changed")
        self._r8_process(cfg)
        self.assertEqual(self._r4_disk_workers(), {})
        for link in links.values():
            link.unlink()
        # Now each could have a worktree, but there is one branch, and so one of them at a time.
        self._r13_due_again(cfg)
        state = self._r8_process(cfg)
        (worker,) = self._r4_disk_workers().values()
        self.assertEqual(worker["task_id"], a)
        self.assertNotEqual(Path(worker["workspace_root"]).resolve(), self.root.resolve())
        self.assertIn(
            "resource_admission:workspace_in_use", [record.get("error") for record in state["queue"]["events"].values()]
        )

    def test_r13_finding5_cards_still_work_side_by_side_in_the_main_checkout(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        for branch, expected in ((None, 2), ("feature/work", 1)):
            with self.subTest(branch=branch):
                cfg = self._r13_inbox_board()
                self.assertTrue(self.transfer(transfer_id=f"r13-f5-main-{branch}").ok)
                if branch is None:
                    cfg["branch_strategy"]["worker_worktrees"]["enabled"] = False
                    made = nullcontext()
                else:
                    # No worktree could be made, and both cards were sent to the branch the checkout is on.
                    for task_id, owner, reviewer in ((a, "Claude2", "Claude"), (b, "Codex2", "Codex")):
                        self._r7_assign(cfg, task_id, owner, reviewer, execution_branch=branch)
                    made = mock.patch.object(
                        runtime, "ensure_execution_workspace",
                        return_value=(self.root.resolve(), branch, "dev", "fallback_canonical"),
                    )
                with made:
                    outcomes = [
                        self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(task_id, agent))
                        for task_id, agent in ((a, "claude2"), (b, "codex2"))
                    ]
                self.assertEqual(sum(ok for ok, _, _ in outcomes), expected, outcomes)
                for worker in self._r4_disk_workers().values():
                    self.assertEqual(Path(worker["workspace_root"]).resolve(), self.root.resolve())

    def test_r13_finding6_only_the_awaited_operation_resumes_the_attempt(self) -> None:
        a = "UX5-ATTRIBUTION"
        other = {"approval_id": "approval-2", "worker_run_id": "run-a", "task_id": a, "decision": "allow", "status": "resolved"}
        pending = {"worker_run_id": "run-a", "task_id": a, "approval_id": "approval-2", "status": "pending"}

        def changed(name: str, queue: dict) -> dict:
            allowed = queue["history"][0]
            if name == "no pending section":
                return {key: value for key, value in queue.items() if key != "pending"}
            if name == "no history section":
                return {key: value for key, value in queue.items() if key != "history"}
            return {**queue, **{
                "only another operation": {"history": [other]},
                "padded run": {"pending": [{**pending, "worker_run_id": " run-a "}]},
                "blank run": {"pending": [{**pending, "worker_run_id": "  "}]},
                "padded operation": {"pending": [{**pending, "worker_run_id": "run-b", "approval_id": " approval-1 "}]},
                "allowed twice": {"history": [allowed, allowed]},
                "denied under a padded name": {"history": [{**allowed, "approval_id": "approval-1 ", "decision": "deny"}, allowed]},
                "still pending in history": {"history": [{**allowed, "status": "pending"}]},
                "another card": {"history": [{**allowed, "worker_run_id": "run-b"}, {**other, "worker_run_id": "run-a"}]},
            }[name]}

        for name in (
            "only another operation", "padded run", "blank run", "padded operation", "no pending section",
            "no history section", "allowed twice", "denied under a padded name", "still pending in history", "another card",
        ):
            with self.subTest(name=name):
                self.write_approval_queue({"version": 1, "pending": [], "history": []})
                cfg, worktree = self._r9_resumable()
                queue = json.loads(self.approval_file.read_text(encoding="utf-8"))
                self.write_approval_queue(changed(name, queue))
                with self._r9_resume() as started:
                    for _ in range(2):
                        self._r5_tick(cfg)
                    self.assertEqual(started, [])
                    lease = self._r4_disk_workers()["run-a"]
                    self.assertEqual((lease["status"], lease.get("last_approval_id")), ("suspended_approval", None))
                    self.write_approval_queue(queue)
                    for _ in range(2):
                        self._r5_tick(cfg)
                self.assertEqual([Path(item["cwd"]).resolve() for item in started], [worktree])

    def test_r13_finding6_earlier_and_later_decisions_of_the_same_run(self) -> None:
        for name, order, resumed, status in (
            # A denied operation does not end a session that went on to ask for the next one.
            ("denied before", [("approval-0", "deny"), ("approval-1", "allow")], "approval-1", "running"),
            ("allowed before", [("approval-0", "allow"), ("approval-1", "allow")], "approval-1", "running"),
            ("both allowed", [("approval-1", "allow"), ("approval-2", "allow")], "approval-1", "running"),
            ("awaited denied", [("approval-1", "deny"), ("approval-2", "allow")], None, "failed"),
            ("denied after", [("approval-1", "allow"), ("approval-2", "deny")], None, "failed"),
        ):
            with self.subTest(name=name):
                self.write_approval_queue({"version": 1, "pending": [], "history": []})
                cfg, _ = self._r9_resumable()
                queue = json.loads(self.approval_file.read_text(encoding="utf-8"))
                self.write_approval_queue({**queue, "history": [
                    {**queue["history"][0], "approval_id": approval_id, "decision": decision, "status": "resolved"}
                    for approval_id, decision in order
                ]})
                state = runtime_repo.load_runtime_state(cfg)
                with self._r9_resume() as started:
                    for _ in range(2):
                        runtime.poll_workers(cfg, state, {"providers": {}})
                self.assertEqual(len(started), 1 if resumed else 0)
                worker = state["workers"]["run-a"]
                self.assertEqual(worker["status"], status)
                if resumed:
                    self.assertEqual(worker["last_approval_id"], resumed)

    @staticmethod
    def _r14_copies(state: dict) -> dict[str, dict]:
        """Ways a caller ends up with a state that is older than the file, or was never read from it."""
        return {
            "copy": state.copy(), "plain": dict(state), "json": json.loads(json.dumps(state)),
            "from scratch": runtime_repo.default_state(),
        }

    def test_r14_finding1_a_state_that_never_saw_the_lease_delivers_nothing_again(self) -> None:
        b = "UX5-BONUS"
        for name in ("copy", "plain", "json", "from scratch"):
            for later in ("open", "pruned", "retry_backoff", "suspended_approval", "running"):
                with self.subTest(name=name, later=later):
                    cfg = self._r13_inbox_board()
                    self.assertTrue(self.transfer(transfer_id=f"r14-f1-{name}-{later}").ok)
                    self.assertTrue(self._r12_wake(cfg, b, "Codex2", self.read_task(b)))
                    late = self._r14_copies(runtime_repo.load_runtime_state(cfg))[name]
                    self._r8_process(cfg)
                    ((run_id, _),) = self._r4_disk_workers().items()
                    if later == "pruned":
                        self.event_queue_file.write_text("", encoding="utf-8")
                        self._r4_reload_and_save(cfg)
                        self.assertEqual(self._r4_disk_workers(), {})
                    elif later != "open":
                        # Its process is gone, and nobody has dealt with that yet.
                        self._r9_lease(
                            cfg, run_id, status=later, next_retry_at="2099-01-01T00:00:00Z", mode="codex",
                            payload_path=None, pid=2**22 + 1,
                        )
                    runtime.process_queue(cfg, late, {"providers": {}})
                    ok, outcome, _ = self._r4_start(cfg, late, self._r4_request(b, "codex2"))
                    self.assertFalse(ok, outcome)
                    self.assertEqual(len(self._r13_runs(b)) if later in ("open", "pruned") else 1, 1)
                    # Saving that state does not take the lease off the file either.
                    runtime_repo.save_runtime_state(cfg, late)
                    state = json.loads(self.state_file.read_text(encoding="utf-8"))
                    self.assertEqual(
                        [*state["workers"], *state["maintenance"]["pruned_worker_evidence"]], [run_id],
                    )
                    self._r5_command(cfg, "progress", [b, "Going on"], AI_NAME="Codex2", ORCH_RUN_ID=run_id)

    def test_r14_finding1_a_settled_lease_makes_room_for_the_next_one(self) -> None:
        b = "UX5-BONUS"
        for name in ("copy", "plain", "json", "from scratch"):
            with self.subTest(name=name):
                cfg = self._r13_inbox_board()
                self.assertTrue(self.transfer(transfer_id=f"r14-f1-next-{name}").ok)
                self.assertTrue(self._r12_wake(cfg, b, "Codex2", self.read_task(b)))
                self._r8_process(cfg)
                ((first, _),) = self._r4_disk_workers().items()
                state = runtime_repo.load_runtime_state(cfg)
                state["workers"][first].update(status="completed", settled_by_run_id=first)
                for record in state["queue"]["events"].values():
                    record["status"] = "completed"
                runtime_repo.save_runtime_state(cfg, state)
                late = self._r14_copies(runtime_repo.load_runtime_state(cfg))[name]
                # The event has been served; only a new one starts the card again.
                runtime.process_queue(cfg, late, {"providers": {}})
                self.assertEqual(self._r4_disk_holders(), [])
                ok, second, _ = self._r4_start(cfg, late, self._r4_request(b, "codex2"))
                self.assertTrue(ok, second)
                self.assertNotEqual(second, first)
                self.assertEqual(self._r4_disk_holders(), [(b, "codex2")])

    def test_r14_finding1_a_retry_from_an_unread_state_follows_what_the_file_says(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg = self._r13_inbox_board()
        self.assertTrue(self.transfer(transfer_id="r14-f1-retry").ok)
        self._r12_enqueue(cfg, a, "claude2", self.read_task(a), "assignee_changed")
        ((parent, worker),) = self._r8_process(cfg)["workers"].items()
        self._r9_lease(
            cfg, parent, status="retry_backoff", next_retry_at="2020-01-01T00:00:00Z", retry_count=1,
            mode="claude_cli", payload_path=None,
        )
        late = json.loads(self.state_file.read_text(encoding="utf-8"))
        state = runtime_repo.load_runtime_state(cfg)
        runtime.retry_due_workers(cfg, state, {"providers": {}}, datetime.now(timezone.utc))
        runtime_repo.save_runtime_state(cfg, state)
        (retried,) = set(self._r4_disk_workers()) - {parent}
        for ended in (False, True):
            if ended:
                state = runtime_repo.load_runtime_state(cfg)
                state["workers"][retried].update(status="completed", settled_by_run_id=retried)
                for record in state["queue"]["events"].values():
                    record["status"] = "completed"
                runtime_repo.save_runtime_state(cfg, state)
            with self.subTest(ended=ended), self._r4_delivery() as delivered:
                runtime.retry_due_workers(cfg, deepcopy(late), {"providers": {}}, datetime.now(timezone.utc))
                self.assertEqual(delivered, [])

    def test_r14_finding1_a_copy_does_not_share_what_it_knows(self) -> None:
        cfg = self._r7_reset()
        self._r9_lease(cfg, "run-a")
        state = runtime_repo.load_runtime_state(cfg)
        copied = state.copy()
        self.assertEqual((copied, copied.baseline, copied.on_disk), (state, state.baseline, state.on_disk))
        copied.released.add("run-a")
        copied.baseline["workers"].clear()
        self.assertEqual((state.released, list(state.baseline["workers"])), (set(), ["run-a"]))

    def _r14_review_board(self, transfer_id: str) -> tuple[dict, dict]:
        """B's candidate waits for Claude."""
        cfg = self._r13_inbox_board()
        self.assertTrue(self.transfer(transfer_id=transfer_id).ok)
        board = self.read_board()
        card = board["tasks"][1]
        card.update(
            status="review", reviewer="Claude", candidate_sha=self._r12_git("rev-parse", "HEAD"),
            candidate_generation="gen-1", candidate_branch="feature/work",
        )
        self.write_board(board)
        return cfg, board

    def test_r14_finding2_the_reviewer_gets_a_review_whatever_mode_the_event_names(self) -> None:
        b = "UX5-BONUS"
        for mode in ("planning", "coordination", "execution"):
            for reason in ("operator_wakeup", "planning:next"):
                with self.subTest(mode=mode, reason=reason):
                    cfg, board = self._r14_review_board(f"r14-f2-{mode}-{reason}")
                    card = board["tasks"][1]
                    self.assertTrue(self._r12_wake(cfg, b, "Claude", card, reason, metadata={"mode": mode}))
                    card["candidate_generation"] = "gen-2"
                    self.write_board(board)
                    state = self._r8_process(cfg)
                    self.assertEqual(self._r4_disk_workers(), {})
                    (record,) = state["queue"]["events"].values()
                    self.assertEqual(record["error"], "dispatch_candidate_changed")
                    self.assertTrue(self._r12_wake(cfg, b, "Claude", card, reason, metadata={"mode": mode}))
                    self._r8_process(cfg)
                    (worker,) = self._r4_disk_workers().values()
                    snapshot = worker["request_snapshot"]
                    metadata = snapshot["metadata"]
                    self.assertEqual(snapshot["reason"], "review_ready_dispatch")
                    self.assertEqual(
                        [metadata[key] for key in ("dispatch_role", "mode", "dispatch_candidate_generation")],
                        ["reviewer", "execution", "gen-2"],
                    )
                    self.assertNotEqual(Path(worker["workspace_root"]).resolve(), self.root.resolve())
                    self.assertTrue(runtime._worker_is_read_only(worker))
                    payload = Path(worker["payload_path"]).read_text(encoding="utf-8")
                    self.assertIn("這是 candidate review", payload)
                    self.assertNotIn("anchor commit", payload)
                    self.assertNotIn("普通 non-force push", payload)

    def test_r14_finding2_an_event_cannot_name_its_own_role(self) -> None:
        b = "UX5-BONUS"
        claims = {
            "reviewer": {"dispatch_role": "reviewer"}, "evidence": {"dispatch_access": "evidence_only"},
            "owner": {"dispatch_role": "owner"},
        }
        for mode in ("planning", "coordination", "execution"):
            for name, claimed in claims.items():
                for second in ("assignee_changed", "operator_wakeup"):
                    with self.subTest(mode=mode, name=name, second=second):
                        cfg = self._r13_inbox_board()
                        self.assertTrue(self.transfer(transfer_id=f"r14-f2-{mode}-{name}-{second}").ok)
                        self._r12_enqueue(cfg, b, "codex2", self.read_task(b), mode=mode, **claimed)
                        self._r8_process(cfg)
                        (worker,) = self._r4_disk_workers().values()
                        metadata = worker["request_snapshot"]["metadata"]
                        self.assertEqual((metadata["dispatch_role"], metadata["mode"]), ("owner", "execution"))
                        self.assertNotIn("dispatch_access", metadata)
                        self.assertNotEqual(Path(worker["workspace_root"]).resolve(), self.root.resolve())
                        self.assertTrue(self._r12_wake(cfg, b, "Codex2", self.read_task(b), second))
                        self._r8_process(cfg)
                        self.assertEqual(self._r4_disk_holders(), [(b, "codex2")])
                        self.assertEqual(len(self._r13_runs(b)), 1)

    def test_r14_finding2_looking_after_a_board_stays_that(self) -> None:
        b = "UX5-BONUS"
        cfg = self._r13_inbox_board()
        self.assertTrue(self.transfer(transfer_id="r14-f2-board").ok)
        # A chair is nobody's owner or reviewer, so a card with scopes is not for it.
        self._r12_enqueue(cfg, b, "codex2", self.read_task(b), mode="coordination", control_role="chair")
        self._r8_process(cfg)
        self.assertEqual(self._r4_disk_workers(), {})
        # Without a card, or on one that grants nothing, the run keeps the mode and text it was asked with.
        self._r4_third_card("UX5-PLAN", "in_progress", [])
        board = self.read_board()
        board["tasks"][-1].update(task_class="planning", mutates_canonical=False)
        self.write_board(board)
        self._r12_enqueue(cfg, None, "claude", {}, "chair_review:test", mode="coordination")
        self._r12_enqueue(cfg, "UX5-PLAN", "codex2", self.read_task("UX5-PLAN"), mode="planning")
        self._r8_process(cfg)
        workers = list(self._r4_disk_workers().values())
        self.assertEqual(len(workers), 2)
        for worker in workers:
            self.assertIn(worker["request_snapshot"]["metadata"]["mode"], ("planning", "coordination"))
            self.assertIn(worker["request_snapshot"]["reason"], ("chair_review:test", "operator_wakeup"))
            self.assertIn("Go on", Path(worker["payload_path"]).read_text(encoding="utf-8"))
            self.assertTrue(runtime._worker_is_read_only(worker))

    def test_r14_finding3_what_replaces_a_lost_state_file_needs_its_sections(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        cfg, directory = self._r13_runtime_directory()
        self.assertTrue(self.transfer(transfer_id="r14-f3").ok)
        early = runtime_repo.load_runtime_state(cfg)
        self.assertTrue(self._r12_wake(cfg, b, "Codex2", self.read_task(b)))
        self._r8_process(cfg)
        ((run_id, _),) = self._r4_disk_workers().items()
        reader = {"AI_NAME": "Codex2", "ORCH_RUN_ID": run_id}
        self._r5_command(cfg, "progress", [b, "Working"], **reader)
        content = self.state_file.read_bytes()
        aside = self.root / "aside"
        directory.rename(aside)
        directory.mkdir()
        empty = {"workers": {}, "queue": {"events": {}}, "maintenance": {"pruned_worker_evidence": {}}}
        replacements = {
            "nothing in it": {}, "something else": {"provider_pauses": {}},
            **{f"without {key}": {name: value for name, value in empty.items() if name != key} for key in empty},
            "half a queue": {**empty, "queue": {}}, "half the evidence": {**empty, "maintenance": {}},
            "not an object": {**empty, "workers": []},
        }
        for name, document in replacements.items():
            with self.subTest(name=name):
                self.write_raw_state(document)
                before = self.state_file.read_bytes()
                for state in (early, runtime_repo.default_state()):
                    for request in (self._r4_request(b, "codex2"), self._r4_request(a, "claude2")):
                        ok, outcome, _ = self._r4_start(cfg, state, request)
                        self.assertEqual((ok, outcome), (False, "resource_admission:runtime_state_unreadable"))
                for write in (
                    lambda: self._r8_process(cfg),
                    lambda: runtime_repo.save_runtime_state(cfg, early),
                    lambda: runtime_repo.save_runtime_state(cfg, runtime_repo.default_state()),
                    lambda: runtime_repo.save_watcher_state(cfg, {"watcher": {}, "seen_event_keys": {}}),
                    lambda: runtime_repo.persist_worker_lease(cfg, early, "run-x", {"run_id": "run-x"}),
                    lambda: runtime.run_once(cfg, watch=True, quiet=True, manage_pid_file=False),
                ):
                    with self.assertRaises(runtime_repo.RuntimeStateLost) as refused:
                        write()
                for marker in (
                    runtime_repo.state_file_marker_path(self.state_file),
                    runtime_repo.board_state_marker_path(self.status_file),
                ):
                    self.assertIn(str(marker), str(refused.exception))
                self._r8_refused(cfg, "progress", [b, "Still here"], **reader)
                self.assertFalse(self.transfer(transfer_id="r14-f3-again").ok)
                # The receipt is still needed to settle the delivery once the file is back.
                self.assertEqual(
                    write_scope_transfer.receipts_awaiting_settlement(
                        {"id": b, "worker_outcomes": {run_id: {"outcome": "progress"}}}, status_file=self.status_file,
                    ),
                    {run_id},
                )
                self.assertEqual(self.state_file.read_bytes(), before)
        # The file alone is enough to go on from; the marker beside it comes back by itself.
        self.state_file.write_bytes(content)
        self._r8_process(cfg)
        self.assertEqual(self._r13_runs(b), [run_id])
        self.assertTrue(runtime_repo.state_file_marker_path(self.state_file).exists())
        self._r5_command(cfg, "progress", [b, "Going on"], **reader)

    def test_r14_finding3_first_start_and_older_files_still_work(self) -> None:
        cfg, directory = self._r13_runtime_directory()
        board_marker = runtime_repo.board_state_marker_path(self.status_file)
        # Nobody has recorded a lease here yet, so the file may still be anything a person left.
        self.write_raw_state({})
        self._r5_tick(cfg)
        shutil.rmtree(directory)
        board_marker.unlink()
        directory.mkdir()
        # From a release that had no evidence section: complete for what the file has had.
        older = {"version": 6, "workers": {}, "queue": {"events": {}}, "maintenance": {}}
        self.write_raw_state(older)
        runtime_repo.load_runtime_state(cfg)
        self.write_raw_state(older)
        self._r5_tick(cfg)
        self.write_raw_state(older)
        with self.assertRaises(runtime_repo.RuntimeStateIncomplete):
            runtime_repo.load_runtime_state(cfg)
        # With a marker nobody can read, and no other one, no file is known to be the latest.
        for text in ("", "{", '{"state_files": ["state.json"]}'):
            with self.subTest(text=text):
                runtime_repo.state_file_marker_path(self.state_file).unlink(missing_ok=True)
                board_marker.write_text(text, encoding="utf-8")
                for document in (older, runtime_repo.default_state()):
                    self.write_raw_state(document)
                    with self.assertRaises(runtime_repo.RuntimeStateIncomplete) as refused:
                        runtime_repo.load_runtime_state(cfg)
                    self.assertIn(str(board_marker), str(refused.exception))
                # Whoever knows that this one is can say so.
                board_marker.unlink()
                runtime_repo.load_runtime_state(cfg)
                self.assertIn(str(self.state_file), json.loads(board_marker.read_text(encoding="utf-8"))["state_files"])

    def test_r14_finding4_a_card_id_leaves_no_doubt_in_a_key(self) -> None:
        cfg = self._r7_reset()
        metadata = json.dumps({
            "task_class": "implementation", "mutates_canonical": True, "write_scopes": ["apps/other/"],
        })
        whole = self.status_file.read_bytes()
        for task_id in ("RECEIVER|X", "|RECEIVER", "handoff:RECEIVER", "RECEIVER:owner:Claude2"):
            with self.subTest(task_id=task_id):
                self._r8_refused(cfg, "assign", [task_id, "Claude2", "Claude", "T"], TASK_METADATA_JSON=metadata)
                # One that is on the board all the same stops everything until it is renamed.
                board = self.read_board()
                board["tasks"].append({**self.read_task("UX5-BONUS"), "id": task_id, "write_scopes": ["apps/other/"]})
                self.write_board(board)
                res = self.transfer(transfer_id=f"r14-f4-{task_id}", target_id=task_id)
                self.assertFalse(res.ok)
                self.assertIn("damaged", res.error)
                ok, outcome, _ = self._r4_start(
                    cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-BONUS", "codex2"),
                )
                self.assertEqual((ok, outcome), (False, "resource_admission:board_unreadable"))
                self.status_file.write_bytes(whole)

    def test_r14_finding4_a_pending_handoff_is_matched_whatever_it_says(self) -> None:
        cfg = self._r7_reset()
        self._r5_command(cfg, "assign", ["RECEIVER", "Claude2", "Claude", "T"], TASK_METADATA_JSON=json.dumps({
            "task_class": "implementation", "mutates_canonical": True, "write_scopes": ["apps/other/"],
        }))
        for message in ("ss", "a|b", "|", "x|UX5-THIRD|y", "handoff:UX5-THIRD|"):
            for prefix in ("", "handoff:"):
                for task_id, blocks in (("RECEIVER", True), ("RECEIVER-2", False)):
                    with self.subTest(message=message, prefix=prefix, task_id=task_id):
                        key = prefix + watch_events.handoff_key({
                            "task_id": task_id, "from": "Claude", "to": "Claude2", "created_at": "x", "message": message,
                        })
                        self.assertEqual(
                            write_scope_transfer._pending_handoff_key_matches(key, {"RECEIVER", "UX5-THIRD"}), blocks,
                        )
        matches = write_scope_transfer._pending_handoff_key_matches
        # Keys an earlier release wrote for ids that are refused now.
        self.assertTrue(matches("RECEIVER|X|Claude|Claude2|x|ss", {"RECEIVER|X"}))
        self.assertTrue(matches("handoff:RECEIVER|Claude|Claude2|x|ss", {"handoff:RECEIVER"}))
        state = runtime_repo.load_runtime_state(cfg)
        state["pending_handoff_keys"] = ["RECEIVER|Claude|Claude2|x|a|b"]
        runtime_repo.save_runtime_state(cfg, state)
        self.assertIn("pending handoff", self.transfer(transfer_id="r14-f4", target_id="RECEIVER").error)

    def _r14_swap_worktree(self, worktree: Path, branch: str, aside: str = "aside") -> Path:
        """Move the worktree away with its branch renamed, and make another one at its place on a branch of that name."""
        moved = worktree.with_name(aside)
        self._r10_move_worktree(worktree, moved)
        self._r12_git("branch", "-m", branch, "saved-aside")
        self._r12_git("worktree", "add", "-b", branch, str(worktree), "origin/dev")
        return moved

    def test_r14_finding5_a_transfer_follows_the_worktree_that_was_moved(self) -> None:
        a = "UX5-ATTRIBUTION"
        for pruned in (False, True):
            for left in ("a draft", "a commit"):
                with self.subTest(pruned=pruned, left=left):
                    case = WriteScopeTransferTests()
                    case.setUp()
                    self.addCleanup(case.doCleanups)
                    cfg = case._r13_inbox_board()
                    self.assertTrue(case._r12_wake(cfg, a, "Claude2", case.read_task(a)))
                    ((run_id, worker),) = case._r8_process(cfg)["workers"].items()
                    worktree = Path(worker["workspace_root"])
                    draft = worktree / self.COMMISSIONS / "later.py"
                    draft.parent.mkdir(parents=True)
                    draft.write_text("x = 1\n", encoding="utf-8")
                    git = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-C"]
                    if left == "a commit":
                        subprocess.run([*git, str(worktree), "add", "."], check=True, capture_output=True)
                        subprocess.run([*git, str(worktree), "commit", "-m", "later"], check=True, capture_output=True)
                    case._r5_command(cfg, "blocker", [a, "Over", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
                    case._r5_tick(cfg)
                    if pruned:
                        case.event_queue_file.write_text("", encoding="utf-8")
                        case._r4_reload_and_save(cfg)
                        self.assertEqual(case._r4_disk_workers(), {})
                    self.assertFalse(case.transfer(transfer_id="r14-f5").ok)
                    moved = case._r14_swap_worktree(worktree, worker["task_branch"])
                    res = case.transfer(transfer_id="r14-f5")
                    self.assertFalse(res.ok)
                    self.assertIn(str(moved), res.error)
                    # Something else at the new place accounts for the work no better.
                    hidden = moved.with_name("hidden")
                    moved.rename(hidden)
                    self.assertIn(str(moved), case.transfer(transfer_id="r14-f5").error)
                    moved.mkdir()
                    self.assertIn(str(moved), case.transfer(transfer_id="r14-f5").error)
                    moved.rmdir()
                    hidden.rename(moved)
                    # Once the work is dealt with, the scopes can move.
                    if left == "a commit":
                        subprocess.run([*git, str(moved), "reset", "--hard", "origin/dev"], check=True, capture_output=True)
                    else:
                        (moved / self.COMMISSIONS / "later.py").unlink()
                    res = case.transfer(transfer_id="r14-f5")
                    self.assertTrue(res.ok, res.error)

    def test_r14_finding5_a_worktree_git_removed_is_not_looked_for(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg = self._r13_inbox_board()
        self.assertTrue(self._r12_wake(cfg, a, "Claude2", self.read_task(a)))
        ((run_id, worker),) = self._r8_process(cfg)["workers"].items()
        self._r5_command(cfg, "blocker", [a, "Over", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
        self._r5_tick(cfg)
        worktree, elsewhere = Path(worker["workspace_root"]), self.root / "elsewhere"
        # The directory name of the old registration goes to a worktree nobody gave this attempt.
        self._r12_git("worktree", "remove", "--force", str(worktree))
        self._r12_git("worktree", "add", "-b", "someone/else", str(elsewhere / worktree.name), "origin/dev")
        self.assertEqual(
            runtime._worktree_registration(cfg, elsewhere / worktree.name), worker["workspace_git_dir"],
        )
        self._r12_git("worktree", "add", str(worktree), worker["task_branch"])
        known = self._r4_disk_workers()[run_id]
        self.assertEqual(write_scope_transfer._current_places_of_worktrees(self.root, known), [])
        known.pop("workspace_registered_at")
        known["request_snapshot"]["metadata"].pop("workspace_registered_at", None)
        self.assertEqual(
            write_scope_transfer._current_places_of_worktrees(self.root, known), [elsewhere.resolve() / worktree.name],
        )

    def test_r14_finding5_a_launch_records_its_worktree(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg = self._r13_inbox_board()
        self.assertTrue(self._r12_wake(cfg, a, "Claude2", self.read_task(a)))
        ((run_id, worker),) = self._r8_process(cfg)["workers"].items()
        registration = Path(runtime._worktree_registration(cfg, Path(worker["workspace_root"])))
        expected = [str(registration), (registration / "commondir").stat().st_mtime_ns]
        self.event_queue_file.write_text("", encoding="utf-8")
        pruned = self._r4_reload_and_save(cfg)["maintenance"]["pruned_worker_evidence"][run_id]
        for record in (worker, worker["request_snapshot"]["metadata"], pruned):
            self.assertEqual([record.get(key) for key in ("workspace_git_dir", "workspace_registered_at")], expected)

    def test_r14_finding5_no_resume_in_another_worktree(self) -> None:
        branch = "claude2/ux5-attribution"
        for name, resumed in (("same", 1), ("branch away and back", 1), ("moved and replaced", 0), ("made again", 0)):
            for kept in ("both", "lease", "request"):
                with self.subTest(name=name, kept=kept):
                    case = WriteScopeTransferTests()
                    case.setUp()
                    self.addCleanup(case.doCleanups)
                    cfg, worktree = case._r9_resumable()
                    # What a launch records, see test_r14_finding5_a_launch_records_its_worktree.
                    registration = Path(runtime._worktree_registration(cfg, worktree))
                    recorded = {
                        "workspace_git_dir": str(registration),
                        "workspace_registered_at": (registration / "commondir").stat().st_mtime_ns,
                    }
                    state = json.loads(case.state_file.read_text(encoding="utf-8"))
                    lease = state["workers"]["run-a"]
                    if kept != "request":
                        lease.update(recorded)
                    if kept != "lease":
                        lease["request_snapshot"]["metadata"].update(recorded)
                    case.write_runtime_state(state)
                    if name == "branch away and back":
                        for target in ("elsewhere", branch):
                            subprocess.run(
                                ["git", "-C", str(worktree), "switch", *(["-c"] if target != branch else []), target],
                                check=True, capture_output=True,
                            )
                        case._r10_move_worktree(worktree, worktree.with_name("away"))
                        case._r10_move_worktree(worktree.with_name("away"), worktree)
                    elif name == "moved and replaced":
                        case._r14_swap_worktree(worktree, branch)
                    elif name == "made again":
                        case._r12_git("worktree", "remove", "--force", str(worktree))
                        case._r12_git("worktree", "add", str(worktree), branch)
                    with case._r9_resume() as started:
                        for _ in range(2):
                            case._r5_tick(cfg)
                    self.assertEqual(len(started), resumed)

    def test_r14_finding6_an_attempt_that_exits_still_waits_for_its_operation(self) -> None:
        for before in ("waiting_approval", "suspended_approval"):
            for first, second, resumed in (
                ("deny", "allow", 0), ("allow", "allow", 1), ("allow", "deny", 0), ("deny", "deny", 0), (None, "allow", 0),
            ):
                with self.subTest(before=before, first=first, second=second):
                    self.write_approval_queue({"version": 1, "pending": [], "history": []})
                    cfg, _ = self._r9_resumable()
                    self._r9_lease(cfg, "run-a", status=before)
                    queue = json.loads(self.approval_file.read_text(encoding="utf-8"))
                    asked = {**queue["history"][0], "status": "resolved"}
                    later = {**asked, "approval_id": "approval-2"}
                    decided = [{**asked, "decision": first}] if first else []
                    self.write_approval_queue({
                        **queue, "history": decided, "pending": [{**later, "status": "pending", "decision": None}],
                    })
                    with self._r9_resume() as started:
                        self._r5_tick(cfg)
                        lease = self._r4_disk_workers()["run-a"]
                        self.assertEqual((lease["status"], lease["deferred_action"]), ("suspended_approval", "approval-1"))
                        self.assertEqual(started, [])
                        self.write_approval_queue({
                            **queue, "history": [*decided, {**later, "decision": second}], "pending": [],
                        })
                        for _ in range(3):
                            state = self._r5_tick(cfg)
                    self.assertEqual(len(started), resumed)
                    if first is None:
                        # Nobody has decided about it yet, so the attempt goes on waiting.
                        self.assertEqual(state["workers"]["run-a"]["status"], "suspended_approval")
                    elif not resumed:
                        record = state["workers"].get("run-a") or state["maintenance"]["pruned_worker_evidence"]["run-a"]
                        self.assertEqual(record["status"], "failed")

    def test_r14_finding6_a_live_session_moves_on_to_its_next_operation(self) -> None:
        cfg, _ = self._r9_resumable()
        self._r9_lease(cfg, "run-a", status="waiting_approval", pid=os.getpid())
        queue = json.loads(self.approval_file.read_text(encoding="utf-8"))
        denied = {**queue["history"][0], "decision": "deny", "status": "resolved"}
        later = {**denied, "approval_id": "approval-2"}
        self.write_approval_queue({
            **queue, "history": [denied], "pending": [{**later, "status": "pending", "decision": None}],
        })
        self._r5_tick(cfg)
        self.assertEqual(self._r4_disk_workers()["run-a"]["deferred_action"], "approval-2")
        self._r9_lease(cfg, "run-a", pid=None)
        with self._r9_resume() as started:
            self._r5_tick(cfg)
            self.assertEqual(self._r4_disk_workers()["run-a"]["deferred_action"], "approval-2")
            self.write_approval_queue({**queue, "history": [denied, {**later, "decision": "allow"}], "pending": []})
            for _ in range(2):
                self._r5_tick(cfg)
        self.assertEqual(len(started), 1)


    # -- Round 15 ----------------------------------------------------------

    def test_r15_finding1_a_running_lease_without_a_pid_is_one_for_every_state(self) -> None:
        b = "UX5-BONUS"
        for name in ("copy", "plain", "json", "from scratch"):
            for status in ("running", "started", "stalled", "fallback", "nobody knows"):
                with self.subTest(name=name, status=status):
                    cfg = self._r13_inbox_board()
                    self.assertTrue(self.transfer(transfer_id=f"r15-f1-{name}-{status}").ok)
                    late = self._r14_copies(runtime_repo.load_runtime_state(cfg))[name]
                    self._r9_lease(cfg, "run-a", b, status=status, pid=None, mode="codex", agent_id="codex2")
                    self.assertTrue(self._r12_wake(cfg, b, "Codex2", self.read_task(b)))
                    runtime.process_queue(cfg, late, {"providers": {}})
                    ok, outcome, _ = self._r4_start(cfg, late, self._r4_request(b, "codex2"))
                    self.assertEqual((ok, outcome), (False, "resource_admission:task_writer_active"))
                    self.assertEqual(list(self._r4_disk_workers()), ["run-a"])
                    runtime_repo.save_runtime_state(cfg, late)
                    self.assertEqual(list(self._r4_disk_workers()), ["run-a"])
                    self._r5_command(cfg, "progress", [b, "Going on"], AI_NAME="Codex2", ORCH_RUN_ID="run-a")
                    # Once it has ended, the card goes to the next attempt.
                    self._r9_end_lease(cfg, "run-a")
                    ok, outcome, _ = self._r4_start(cfg, late, self._r4_request(b, "codex2"))
                    self.assertTrue(ok, outcome)

    def test_r15_finding1_saving_another_state_does_not_free_the_scopes(self) -> None:
        for name in ("copy", "plain", "json", "from scratch"):
            with self.subTest(name=name):
                cfg = self._r13_inbox_board()
                late = self._r14_copies(runtime_repo.load_runtime_state(cfg))[name]
                self._r9_lease(cfg, "run-a", pid=None)
                self.assertFalse(self.transfer(transfer_id=f"r15-f1-{name}").ok)
                runtime_repo.save_runtime_state(cfg, late)
                res = self.transfer(transfer_id=f"r15-f1-{name}")
                self.assertFalse(res.ok)
                self.assertIn("run-a", res.error)
                self._r9_end_lease(cfg, "run-a")
                runtime_repo.save_runtime_state(cfg, late)
                res = self.transfer(transfer_id=f"r15-f1-{name}")
                self.assertTrue(res.ok, res.error)

    def test_r15_finding1_a_lease_goes_with_its_queue_event_as_in_any_poll(self) -> None:
        b = "UX5-BONUS"
        for queued in (True, False):
            with self.subTest(queued=queued):
                cfg = self._r13_inbox_board()
                self.assertTrue(self.transfer(transfer_id=f"r15-f1-orphan-{queued}").ok)
                event_id = self._r12_enqueue(cfg, b, "codex2", self.read_task(b)) if queued else "evt-gone"
                self._r9_lease(cfg, "run-a", b, pid=None, agent_id="codex2", queue_event_id=event_id)
                reader = {"AI_NAME": "Codex2", "ORCH_RUN_ID": "run-a"}
                self._r5_command(cfg, "progress", [b, "Working"], **reader)
                ok, run_id, _ = self._r4_start(cfg, runtime_repo.default_state(), self._r4_request(b, "codex2"))
                self.assertEqual(ok, not queued, run_id)
                if queued:
                    self._r5_command(cfg, "progress", [b, "Going on"], **reader)
                    runtime_repo.save_runtime_state(cfg, runtime_repo.default_state())
                    self.assertEqual(self._r4_disk_holders(), [(b, "codex2")])
                    continue
                # Only one of the two may still write to the board.
                self._r8_refused(cfg, "progress", [b, "Going on"], **reader)
                self._r5_command(cfg, "progress", [b, "Working"], AI_NAME="Codex2", ORCH_RUN_ID=run_id)
                self.assertEqual(self._r4_disk_holders(), [(b, "codex2")])

    def _r15_class(self, task_class: str, **fields) -> dict:
        board = self.read_board()
        board["tasks"][1].update(task_class=task_class, **fields)
        self.write_board(board)
        return board["tasks"][1]

    def _r15_drop_worktrees(self) -> None:
        if any(Path(item["workspace_root"]).resolve() != self.root.resolve() for item in self._r4_disk_workers().values()):
            self._r12_drop_worktrees()

    def test_r15_finding2_the_card_says_whether_it_is_planned(self) -> None:
        b = "UX5-BONUS"
        for seat in ("Claude", "Codex2"):
            for given, live in (("planning", "implementation"), ("implementation", "planning")):
                for mode in ("planning", "coordination", "execution", None):
                    with self.subTest(seat=seat, given=given, live=live, mode=mode):
                        name = f"r15-f2-{seat}-{given}-{mode}"
                        if seat == "Claude":
                            cfg, _ = self._r14_review_board(name)
                        else:
                            cfg = self._r13_inbox_board()
                            self.assertTrue(self.transfer(transfer_id=name).ok)
                        card = {**self._r15_class(live), "task_class": given}
                        event = {"metadata": {"mode": mode}} if mode else {}
                        self.assertTrue(self._r12_wake(cfg, b, seat, card, **event))
                        self._r8_process(cfg)
                        (worker,) = self._r4_disk_workers().values()
                        metadata = worker["request_snapshot"]["metadata"]
                        self.assertEqual(metadata["task"]["task_class"], live)
                        planned = live == "planning" and seat == "Codex2"
                        self.assertEqual(metadata["mode"], "planning" if live == "planning" else "execution")
                        self.assertEqual(Path(worker["workspace_root"]).resolve() == self.root.resolve(), planned)
                        self.assertEqual(
                            worker["workspace_source"],
                            None if planned else "created_review_worktree" if seat == "Claude" else "created_worktree",
                        )
                        # A planning run on a card with scopes is still its one writer.
                        self.assertEqual(self._r4_disk_holders(), [(b, seat.lower())])
                        self._r15_drop_worktrees()

    def test_r15_finding2_a_scheduled_dispatch_follows_the_card_too(self) -> None:
        b = "UX5-BONUS"
        for reason, agent in (("owned_ready_dispatch", "codex2"), ("review_ready_dispatch", "claude")):
            with self.subTest(reason=reason):
                cfg, _ = self._r14_review_board(f"r15-f2-{reason}") if agent == "claude" else (self._r13_inbox_board(), None)
                if agent == "codex2":
                    self.assertTrue(self.transfer(transfer_id=f"r15-f2-{reason}").ok)
                request = self._r4_request(b, agent, mode="planning")
                request.reason = reason
                request.metadata["task"]["task_class"] = "planning"
                ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
                self.assertTrue(ok, outcome)
                (worker,) = self._r4_disk_workers().values()
                self.assertEqual(worker["request_snapshot"]["metadata"]["mode"], "execution")
                self.assertNotEqual(Path(worker["workspace_root"]).resolve(), self.root.resolve())
                self._r15_drop_worktrees()

    def test_r15_finding2_the_class_is_checked_again_under_the_lock(self) -> None:
        b = "UX5-BONUS"
        original = runtime.ensure_execution_workspace
        for before, after in (("planning", "implementation"), ("implementation", "planning")):
            for seat in ("Codex2", "Claude"):
                with self.subTest(before=before, after=after, seat=seat):
                    name = f"r15-f2-lock-{before}-{seat}"
                    if seat == "Claude":
                        cfg, _ = self._r14_review_board(name)
                    else:
                        cfg = self._r13_inbox_board()
                        self.assertTrue(self.transfer(transfer_id=name).ok)
                    card = self._r15_class(before)
                    self.assertTrue(self._r12_wake(cfg, b, seat, card))

                    def provide(*args):
                        found = original(*args)
                        self._r15_class(after)
                        return found

                    with mock.patch.object(runtime, "ensure_execution_workspace", side_effect=provide):
                        self._r8_process(cfg)
                    self.assertEqual(self._r4_disk_workers(), {})
                    self._r13_due_again(cfg)
                    self._r8_process(cfg)
                    (worker,) = self._r4_disk_workers().values()
                    self.assertEqual(
                        Path(worker["workspace_root"]).resolve() == self.root.resolve(),
                        after == "planning" and seat == "Codex2",
                    )
                    self._r15_drop_worktrees()

    def test_r15_finding3_an_older_copy_of_the_state_file_is_not_the_latest(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        for how in ("directory", "file"):
            for later in ("delivered", "resumed", "ended"):
                with self.subTest(how=how, later=later):
                    case = WriteScopeTransferTests()
                    case.setUp()
                    self.addCleanup(case.doCleanups)
                    cfg, directory = case._r13_runtime_directory()
                    case._r4_reload_and_save(cfg)
                    if later != "delivered":
                        case._r9_lease(cfg, "run-a", status="suspended_approval", pid=None)
                    backup = case.state_file.read_bytes()
                    if later == "delivered":
                        ok, run_id, _ = case._r4_start(cfg, runtime_repo.load_runtime_state(cfg), case._r4_request(a, "claude2"))
                        self.assertTrue(ok, run_id)
                    else:
                        run_id = "run-a"
                        case._r9_lease(cfg, run_id, status="running", pid=None, resume_count=1)
                        if later == "ended":
                            case._r9_end_lease(cfg, run_id)
                    late = runtime_repo.load_runtime_state(cfg)
                    latest = case.state_file.read_bytes()
                    if how == "directory":
                        directory.rename(case.root / "aside")
                        directory.mkdir()
                    case.state_file.write_bytes(backup)
                    res = case.transfer(transfer_id="r15-f3")
                    self.assertFalse(res.ok)
                    self.assertIn("older", res.error)
                    for card, agent in ((a, "claude2"), (b, "codex2")):
                        for state in (late, runtime_repo.default_state()):
                            ok, outcome, _ = case._r4_start(cfg, state, case._r4_request(card, agent))
                            self.assertEqual((ok, outcome), (False, "resource_admission:runtime_state_unreadable"))
                    for write in (
                        lambda: runtime_repo.load_runtime_state(cfg),
                        lambda: runtime_repo.save_runtime_state(cfg, late),
                        lambda: runtime_repo.save_runtime_state(cfg, runtime_repo.default_state()),
                        lambda: runtime_repo.save_watcher_state(cfg, {"watcher": {}, "seen_event_keys": {}}),
                        lambda: runtime_repo.persist_worker_lease(cfg, late, "run-x", {"run_id": "run-x"}),
                    ):
                        with self.assertRaises(runtime_repo.RuntimeStateLost):
                            write()
                    case._r8_refused(cfg, "progress", [a, "Still here"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
                    self.assertEqual(case.state_file.read_bytes(), backup)
                    # The latest one is enough to go on from.
                    case.state_file.write_bytes(latest)
                    case._r4_reload_and_save(cfg)
                    if later == "ended":
                        res = case.transfer(transfer_id="r15-f3")
                        self.assertTrue(res.ok, res.error)
                        continue
                    case._r5_command(cfg, "progress", [a, "Going on"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
                    self.assertFalse(case.transfer(transfer_id="r15-f3").ok)

    def test_r15_finding3_a_copy_without_a_revision_has_to_name_what_is_open(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg, directory = self._r13_runtime_directory()
        self._r4_reload_and_save(cfg)
        ok, run_id, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(a, "claude2"))
        self.assertTrue(ok, run_id)
        # What a release from before the revision writes, first without the delivery and then with it.
        document = json.loads(self.state_file.read_text(encoding="utf-8"))
        document.pop("lease_revision")
        shutil.rmtree(directory)
        directory.mkdir()
        self.write_raw_state({**document, "workers": {}})
        with self.assertRaises(runtime_repo.RuntimeStateLost) as refused:
            runtime_repo.load_runtime_state(cfg)
        self.assertIn(run_id, str(refused.exception))
        self.assertFalse(self.transfer(transfer_id="r15-f3-old").ok)
        # Even then it may be a copy from before something ended; whoever knows better removes the marker.
        self.write_raw_state(document)
        with self.assertRaises(runtime_repo.RuntimeStateLost):
            runtime_repo.load_runtime_state(cfg)
        runtime_repo.board_state_marker_path(self.status_file).unlink()
        self._r4_reload_and_save(cfg)
        self.assertEqual(self._r13_runs(a), [run_id])
        self.assertIsInstance(json.loads(self.state_file.read_text(encoding="utf-8"))["lease_revision"], int)

    def test_r15_finding3_a_reader_beside_a_writer_is_not_behind(self) -> None:
        """The file and its markers are two writes; a document read just before them is only a moment old."""
        cfg, _ = self._r13_runtime_directory()
        self._r4_reload_and_save(cfg)
        read = runtime_repo.read_state_document
        late = read(self.state_file)
        self._r9_lease(cfg, "run-a")
        with mock.patch.object(runtime_repo, "read_state_document", side_effect=[late, *[mock.DEFAULT] * 0]) as reader:
            reader.side_effect = lambda path, _seen=[]: (
                late if path == self.state_file and not _seen and not _seen.append(1) else read(path)
            )
            runtime_repo.load_runtime_state(cfg)
        # A save that changes no lease leaves the revision, and with it the markers, alone.
        marker = runtime_repo.board_state_marker_path(self.status_file)
        before = marker.stat().st_mtime_ns, read(self.state_file)["lease_revision"]
        state = runtime_repo.load_runtime_state(cfg)
        state["last_scan_at"] = "2026-12-29T00:00:00Z"
        runtime_repo.save_runtime_state(cfg, state)
        self.assertEqual((marker.stat().st_mtime_ns, read(self.state_file)["lease_revision"]), before)

    HANDOFF = "UX5-ATTRIBUTION|Claude|Claude2|x|ss"

    def _r15_pending(self) -> list:
        return json.loads(self.state_file.read_text(encoding="utf-8"))["pending_handoff_keys"]

    def test_r15_finding4_an_ordinary_save_keeps_the_newer_handoff(self) -> None:
        for name in ("loaded", "copy", "plain", "json", "from scratch"):
            for writer in ("state", "watcher", "lease"):
                with self.subTest(name=name, writer=writer):
                    cfg = self._r13_inbox_board()
                    loaded = runtime_repo.load_runtime_state(cfg)
                    late = {"loaded": loaded, **self._r14_copies(loaded)}[name]
                    seen = runtime_repo.load_runtime_state(cfg)
                    seen["pending_handoff_keys"] = [self.HANDOFF]
                    runtime_repo.save_watcher_state(cfg, seen)
                    for _ in range(2):
                        if writer == "state":
                            runtime_repo.save_runtime_state(cfg, late)
                        elif writer == "watcher":
                            runtime_repo.save_watcher_state(cfg, late)
                        else:
                            runtime_repo.persist_worker_lease(cfg, late, "run-x", {
                                "run_id": "run-x", "task_id": "UX5-THIRD", "status": "completed",
                            })
                        self.assertEqual(self._r15_pending(), [self.HANDOFF])
                    res = self.transfer(transfer_id=f"r15-f4-{name}-{writer}")
                    self.assertFalse(res.ok)
                    self.assertIn("pending handoff", res.error)
                    # The scan that no longer finds it settles it, and no older copy brings it back.
                    answered = runtime_repo.load_runtime_state(cfg)
                    behind = runtime_repo.load_runtime_state(cfg)
                    answered["pending_handoff_keys"] = []
                    runtime_repo.save_watcher_state(cfg, answered)
                    for state in (behind, answered):
                        runtime_repo.save_runtime_state(cfg, state)
                        self.assertEqual(self._r15_pending(), [])
                    res = self.transfer(transfer_id=f"r15-f4-{name}-{writer}")
                    self.assertTrue(res.ok, res.error)

    def test_r15_finding4_two_scans_add_and_settle_what_each_of_them_saw(self) -> None:
        cfg = self._r13_inbox_board()
        state = runtime_repo.load_runtime_state(cfg)
        state["pending_handoff_keys"] = ["A|1", "B|1"]
        runtime_repo.save_watcher_state(cfg, state)
        other = runtime_repo.load_runtime_state(cfg)
        # The same state goes on being used after each save, as in one tick of the supervisor.
        state["pending_handoff_keys"] = ["B|1", "C|1"]
        runtime_repo.save_watcher_state(cfg, state)
        other["pending_handoff_keys"] = ["A|1", "D|1"]
        runtime_repo.save_runtime_state(cfg, other)
        self.assertEqual(self._r15_pending(), ["C|1", "D|1"])
        runtime_repo.save_runtime_state(cfg, state)
        self.assertEqual(self._r15_pending(), ["C|1", "D|1"])
        # What is there but no list says nothing about the handoffs, so it stays and the transfer refuses.
        document = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.write_raw_state({**document, "pending_handoff_keys": "C|1"})
        runtime_repo.save_runtime_state(cfg, state)
        self.assertIn("pending_handoff_keys must be a list", self.transfer(transfer_id="r15-f4").error)
        seen = runtime_repo.load_runtime_state(cfg)
        runtime_repo.save_runtime_state(cfg, seen)
        self.assertEqual(self._r15_pending(), "C|1")
        seen["pending_handoff_keys"] = ["C|1"]
        runtime_repo.save_watcher_state(cfg, seen)
        self.assertEqual(self._r15_pending(), ["C|1"])

    def _r15_evict(self, cfg: dict, numbers) -> None:
        """Settled history of other cards, newer than anything here."""
        state = runtime_repo.load_runtime_state(cfg)
        for number in numbers:
            state.opened.add(f"o{number}")
            runtime_repo.record_pruned_worker_evidence(state, f"o{number}", {
                "task_id": "OTHER", "status": "completed", "last_event_at": "2099-01-01T00:00:00Z",
                "workspace_root": str(self.root),
            })
        runtime_repo.save_runtime_state(cfg, state)

    def test_r15_finding5_history_does_not_push_out_whose_a_worktree_is(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg = self._r13_inbox_board()
        self.assertTrue(self._r12_wake(cfg, a, "Claude2", self.read_task(a)))
        ((run_id, worker),) = self._r8_process(cfg)["workers"].items()
        worktree = Path(worker["workspace_root"])
        draft = worktree / self.COMMISSIONS / "later.py"
        draft.parent.mkdir(parents=True)
        draft.write_text("x = 1\n", encoding="utf-8")
        self._r5_command(cfg, "blocker", [a, "Over", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
        for _ in range(2):
            self._r5_tick(cfg)
        moved = self._r14_swap_worktree(worktree, worker["task_branch"])
        self._r15_evict(cfg, range(199))
        self.assertIn(str(moved), self.transfer(transfer_id="r15-f5").error)
        for numbers in (range(199, 200), range(200, 450)):
            self._r15_evict(cfg, numbers)
            evidence = json.loads(self.state_file.read_text(encoding="utf-8"))["maintenance"]["pruned_worker_evidence"]
            self.assertEqual(len(evidence), 200)
            self.assertIn(run_id, evidence)
            res = self.transfer(transfer_id="r15-f5")
            self.assertFalse(res.ok)
            self.assertIn(str(moved), res.error)
        # Once the work is dealt with, the scopes can move; once the worktree is gone, so can its record.
        (moved / self.COMMISSIONS / "later.py").unlink()
        res = self.transfer(transfer_id="r15-f5")
        self.assertTrue(res.ok, res.error)
        self._r12_git("worktree", "remove", "--force", str(moved))
        self._r15_evict(cfg, range(450, 451))
        evidence = json.loads(self.state_file.read_text(encoding="utf-8"))["maintenance"]["pruned_worker_evidence"]
        self.assertNotIn(run_id, evidence)

    def test_r15_finding5_a_state_from_scratch_leaves_whose_a_worktree_is(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg = self._r13_inbox_board()
        self.assertTrue(self._r12_wake(cfg, a, "Claude2", self.read_task(a)))
        ((run_id, worker),) = self._r8_process(cfg)["workers"].items()
        self._r9_lease(cfg, run_id, status="completed", settled_by_run_id=run_id)
        self.assertIn(run_id, self._r4_disk_workers())
        moved = self._r14_swap_worktree(Path(worker["workspace_root"]), worker["task_branch"])
        (moved / "later.py").write_text("x = 1\n", encoding="utf-8")
        runtime_repo.save_runtime_state(cfg, runtime_repo.default_state())
        self.assertEqual(self._r4_disk_workers(), {})
        self.assertIn(str(moved), self.transfer(transfer_id="r15-f5").error)

    def test_r15_finding5_one_record_for_each_card_and_worktree_is_kept(self) -> None:
        cfg = self._r13_inbox_board()
        for name in ("one", "two"):
            self._r12_git("worktree", "add", "-b", f"wt/{name}", str(self.root / name), "origin/dev")
        registered = {
            name: Path(runtime._worktree_registration(cfg, self.root / name)) for name in ("one", "two")
        }
        state = runtime_repo.load_runtime_state(cfg)
        for number in range(6):
            for card in ("CARD-1", "CARD-2"):
                for name, registration in registered.items():
                    known = {
                        "workspace_git_dir": str(registration),
                        "workspace_registered_at": runtime_repo.worktree_registered_at(registration),
                    }
                    if number == 5:  # A release that did not record when it was made.
                        known.pop("workspace_registered_at")
                    runtime_repo.record_pruned_worker_evidence(state, f"{card}-{name}-{number}", {
                        "task_id": card, "status": "completed", "completed_at": f"2026-12-28T0{number}:00:00Z",
                        "workspace_root": str(self.root / name), **known,
                    })
        # One from before registrations were recorded, about a worktree that is still where it was.
        runtime_repo.record_pruned_worker_evidence(state, "CARD-3-one", {
            "task_id": "CARD-3", "status": "completed", "completed_at": "2026-12-28T00:00:00Z",
            "workspace_root": str(self.root / "one"),
        })
        # The name of a removed registration that another worktree has now is no trace of the first.
        runtime_repo.record_pruned_worker_evidence(state, "gone", {
            "task_id": "CARD-1", "status": "completed", "completed_at": "2026-12-28T00:00:00Z",
            "workspace_root": str(self.root / "one"), "workspace_git_dir": str(registered["one"]),
            "workspace_registered_at": 1,
        })
        runtime_repo.save_runtime_state(cfg, state)
        self._r15_evict(cfg, range(200))
        evidence = json.loads(self.state_file.read_text(encoding="utf-8"))["maintenance"]["pruned_worker_evidence"]
        self.assertEqual(
            {run_id for run_id in evidence if not run_id.startswith("o")},
            {f"{card}-{name}-5" for card in ("CARD-1", "CARD-2") for name in ("one", "two")} | {"CARD-3-one"},
        )
        self.assertEqual(len(evidence), 200)

    @contextmanager
    def _r15_without_approvals(self, how: str):
        """The approval queue lost in one of the ways a file is lost; put back afterwards."""
        whole = self.approval_file.read_bytes()
        if how == "missing":
            self.approval_file.unlink()
        elif how == "blank":
            self.approval_file.write_text(" \n", encoding="utf-8")
        else:
            section = {"no history": {"pending": []}, "no pending": {"history": []}, "nothing in it": {},
                       "made anew": {"pending": [], "history": []}}[how]
            self.write_approval_queue({"version": 1, **section})
        yield
        self.approval_file.write_bytes(whole)

    def test_r15_finding6_an_attempt_waits_until_the_decisions_are_back(self) -> None:
        for before in ("waiting_approval", "suspended_approval"):
            for how in ("missing", "blank", "no history", "no pending", "nothing in it", "made anew"):
                for decision, resumed in (("allow", 1), ("deny", 0)):
                    with self.subTest(before=before, how=how, decision=decision):
                        self.write_approval_queue({"version": 1, "pending": [], "history": []})
                        cfg, _ = self._r9_resumable()
                        self._r9_lease(cfg, "run-a", status=before)
                        queue = json.loads(self.approval_file.read_text(encoding="utf-8"))
                        queue["history"][0].update(decision=decision, status="resolved")
                        self.write_approval_queue(queue)
                        with self._r9_resume() as started:
                            with self._r15_without_approvals(how):
                                for _ in range(2):
                                    self._r5_tick(cfg)
                                lease = self._r4_disk_workers()["run-a"]
                                self.assertIn(lease["status"], ("waiting_approval", "suspended_approval"))
                                self.assertEqual(lease["deferred_action"], "approval-1")
                                self.assertFalse(self.transfer(transfer_id="r15-f6").ok)
                            for _ in range(3):
                                state = self._r5_tick(cfg)
                        self.assertEqual(len(started), resumed)
                        if not resumed:
                            record = state["workers"].get("run-a") or state["maintenance"]["pruned_worker_evidence"]["run-a"]
                            self.assertEqual(record["status"], "failed")

    def test_r15_finding6_blanks_around_an_identifier_change_nothing(self) -> None:
        for before in ("waiting_approval", "suspended_approval"):
            for field in ("worker_run_id", "approval_id", "both"):
                for decision, resumed in (("allow", 1), ("deny", 0)):
                    with self.subTest(before=before, field=field, decision=decision):
                        self.write_approval_queue({"version": 1, "pending": [], "history": []})
                        cfg, _ = self._r9_resumable()
                        self._r9_lease(cfg, "run-a", status=before)
                        queue = json.loads(self.approval_file.read_text(encoding="utf-8"))
                        item = queue["history"][0]
                        item.update(decision=decision, status="resolved")
                        for key in ("worker_run_id", "approval_id"):
                            if field in (key, "both"):
                                item[key] = f" {item[key]} "
                        self.write_approval_queue(queue)
                        with self._r9_resume() as started:
                            for _ in range(3):
                                state = self._r5_tick(cfg)
                        self.assertEqual(len(started), resumed)
                        if not resumed:
                            record = state["workers"].get("run-a") or state["maintenance"]["pruned_worker_evidence"]["run-a"]
                            self.assertEqual(record["status"], "failed")

    # -- Round 17 ----------------------------------------------------------

    def _r17_superseded(self, name: str, **lease) -> tuple[dict, dict, str]:
        """B's lost run given up for a new one, and what a state loaded before that remembers."""
        b = "UX5-BONUS"
        cfg = self._r13_inbox_board()
        self.assertTrue(self.transfer(transfer_id=f"r17-{name}").ok)
        self._r9_lease(cfg, "run-a", b, pid=None, agent_id="codex2", queue_event_id="evt-gone", **lease)
        late = runtime_repo.load_runtime_state(cfg)
        ok, run_id, _ = self._r4_start(cfg, runtime_repo.default_state(), self._r4_request(b, "codex2"))
        self.assertTrue(ok, run_id)
        self.assertEqual(self._r4_disk_workers()["run-a"]["status"], "superseded")
        return cfg, late, run_id

    def _r17_settle(self, cfg: dict) -> None:
        """The end of the lost run is told, or no history would push it out; its receipt is gone from the card by now."""
        lost = runtime_repo.recorded_run(runtime_repo.load_runtime_state(cfg), "run-a")
        if lost is None or not runtime_repo.end_is_unknown(lost):
            return
        self._r22_final(cfg, "run-a")
        self._r5_tick(cfg)
        board = self.read_board()
        for task in board["tasks"]:
            (task.get("worker_outcomes") or {}).pop("run-a", None)
        self.write_board(board)

    def _r17_assert_only_writer(self, cfg: dict, run_id: str) -> None:
        b = "UX5-BONUS"
        self._r8_refused(cfg, "progress", [b, "Still here"], AI_NAME="Codex2", ORCH_RUN_ID="run-a")
        self._r5_command(cfg, "progress", [b, "Working"], AI_NAME="Codex2", ORCH_RUN_ID=run_id)
        self.assertEqual(self._r13_runs(b), [run_id])

    def test_r17_finding1_no_copy_brings_an_ended_run_back(self) -> None:
        for name in ("copy", "plain", "json"):
            for writer in ("state", "watcher", "lease"):
                for pruned in (False, True):
                    with self.subTest(name=name, writer=writer, pruned=pruned):
                        cfg, late, run_id = self._r17_superseded(f"f1-{name}-{writer}-{pruned}")
                        late = self._r14_copies(late)[name]
                        if pruned:
                            self._r4_reload_and_save(cfg)
                            self.assertNotIn("run-a", self._r4_disk_workers())
                        for _ in range(2):
                            if writer == "state":
                                runtime_repo.save_runtime_state(cfg, late)
                            elif writer == "watcher":
                                runtime_repo.save_watcher_state(cfg, late)
                            else:
                                runtime_repo.persist_worker_lease(cfg, late, "run-x", {
                                    "run_id": "run-x", "task_id": "UX5-THIRD", "status": "completed",
                                })
                            self._r17_assert_only_writer(cfg, run_id)

    def test_r17_finding1_an_older_copy_does_not_undo_what_a_lease_went_through(self) -> None:
        for name in ("plain", "json"):
            with self.subTest(name=name):
                cfg = self._r13_inbox_board()
                self._r9_lease(cfg, "run-a", status="suspended_approval", pid=None, deferred_action="approval-1")
                late = self._r14_copies(runtime_repo.load_runtime_state(cfg))[name]
                self._r9_lease(
                    cfg, "run-a", deferred_action="approval-2", last_approval_id="approval-1", resume_count=1,
                    last_event_at="2026-12-28T03:00:00Z",
                )
                runtime_repo.save_runtime_state(cfg, late)
                lease = self._r4_disk_workers()["run-a"]
                self.assertEqual((lease["deferred_action"], lease["resume_count"]), ("approval-2", 1))
                # What such a state knows later than the file still counts.
                late = json.loads(json.dumps(runtime_repo.load_runtime_state(cfg)))
                late["workers"]["run-a"].update(status="completed", last_event_at="2026-12-28T04:00:00Z")
                runtime_repo.save_runtime_state(cfg, late)
                self.assertEqual(self._r4_disk_workers()["run-a"]["status"], "completed")

    def test_r17_finding2_a_lease_that_does_not_say_how_it_is_may_still_run(self) -> None:
        b = "UX5-BONUS"
        for status in (None, "", "  \t", "unidentified", "running"):
            for start in ("queue", "from scratch", "loaded"):
                with self.subTest(status=status, start=start):
                    cfg = self._r13_inbox_board()
                    self.assertTrue(self.transfer(transfer_id=f"r17-f2-{status}-{start}").ok)
                    self._r9_lease(cfg, "run-a", b, pid=None, agent_id="codex2", status=status)
                    reader = {"AI_NAME": "Codex2", "ORCH_RUN_ID": "run-a"}
                    self._r5_command(cfg, "progress", [b, "Working"], **reader)
                    if start == "queue":
                        self.assertTrue(self._r12_wake(cfg, b, "Codex2", self.read_task(b)))
                        self._r8_process(cfg)
                    else:
                        state = runtime_repo.default_state() if start == "from scratch" else runtime_repo.load_runtime_state(cfg)
                        ok, outcome, _ = self._r4_start(cfg, state, self._r4_request(b, "codex2"))
                        self.assertEqual((ok, outcome), (False, "resource_admission:task_writer_active"))
                    self.assertEqual(list(self._r4_disk_workers()), ["run-a"])
                    self._r5_command(cfg, "progress", [b, "Going on"], **reader)
                    self.assertFalse(self.transfer(
                        source_id=b, target_id="UX5-ATTRIBUTION", transfer_id=f"r17-f2-back-{status}-{start}",
                    ).ok)
                    self._r9_end_lease(cfg, "run-a")
                    ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(b, "codex2"))
                    self.assertTrue(ok, outcome)

    def _r17_assert_state_refused(self, cfg: dict, late: dict, transfer_id: str, *error: str) -> None:
        """Nothing is moved, dispatched or saved on this state file."""
        before = self.state_file.read_bytes()
        res = self.transfer(transfer_id=transfer_id)
        self.assertFalse(res.ok)
        for text in error:
            self.assertIn(text, res.error)
        for card, agent in (("UX5-ATTRIBUTION", "claude2"), ("UX5-BONUS", "codex2")):
            for state in (late, runtime_repo.default_state()):
                ok, outcome, _ = self._r4_start(cfg, state, self._r4_request(card, agent))
                self.assertEqual((ok, outcome), (False, "resource_admission:runtime_state_unreadable"))
        for write in (
            lambda: runtime_repo.load_runtime_state(cfg),
            lambda: runtime_repo.save_runtime_state(cfg, late),
            lambda: runtime_repo.save_runtime_state(cfg, runtime_repo.default_state()),
            lambda: runtime_repo.save_watcher_state(cfg, {"watcher": {}, "seen_event_keys": {}}),
        ):
            with self.assertRaises(runtime_repo.RuntimeStateLost):
                write()
        self.assertEqual(self.state_file.read_bytes(), before)

    def test_r17_finding3_the_latest_revision_has_to_name_what_is_open(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg, _ = self._r13_runtime_directory()
        self._r4_reload_and_save(cfg)
        ok, run_id, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(a, "claude2"))
        self.assertTrue(ok, run_id)
        late, latest = runtime_repo.load_runtime_state(cfg), self.state_file.read_bytes()
        self.write_raw_state({**json.loads(latest), "workers": {}})
        self._r17_assert_state_refused(cfg, late, "r17-f3", run_id)
        self._r8_refused(cfg, "progress", [a, "Still here"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
        self.state_file.write_bytes(latest)
        self._r4_reload_and_save(cfg)
        self.assertFalse(self.transfer(transfer_id="r17-f3").ok)
        self._r5_command(cfg, "blocker", [a, "Over", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
        self._r5_tick(cfg)
        res = self.transfer(transfer_id="r17-f3")
        self.assertTrue(res.ok, res.error)

    @staticmethod
    def _r17_break(marker: Path) -> None:
        marker.unlink(missing_ok=True)
        marker.mkdir()

    def test_r17_finding3_each_marker_is_written_for_itself(self) -> None:
        a = "UX5-ATTRIBUTION"
        for broken in ("beside the state file", "beside the board"):
            with self.subTest(broken=broken):
                case = WriteScopeTransferTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                cfg, _ = case._r13_runtime_directory()
                case._r4_reload_and_save(cfg)
                old = case.state_file.read_bytes()
                case._r17_break(
                    runtime_repo.state_file_marker_path(case.state_file) if broken == "beside the state file"
                    else runtime_repo.board_state_marker_path(case.status_file)
                )
                ok, run_id, _ = case._r4_start(cfg, runtime_repo.load_runtime_state(cfg), case._r4_request(a, "claude2"))
                self.assertTrue(ok, run_id)
                late, latest = runtime_repo.load_runtime_state(cfg), case.state_file.read_bytes()
                case.state_file.write_bytes(old)
                case._r17_assert_state_refused(cfg, late, "r17-f3", "older")
                # The latest one is enough to go on from.
                case.state_file.write_bytes(latest)
                case._r4_reload_and_save(cfg)
                self.assertIn(run_id, case.transfer(transfer_id="r17-f3").error)
                case._r5_command(cfg, "progress", [a, "Going on"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
                self.assertEqual([path for path in case.root.rglob("*.tmp")], [])

    def test_r17_finding3_an_uncounted_file_starts_with_one_marker_left(self) -> None:
        cfg, _ = self._r13_runtime_directory()
        self._r17_break(runtime_repo.board_state_marker_path(self.status_file))
        runtime_repo.state_file_marker_path(self.state_file).unlink(missing_ok=True)
        # Nobody can tell whether the board has had a later one.
        with self.assertRaises(runtime_repo.RuntimeStateIncomplete):
            runtime_repo.load_runtime_state(cfg)
        runtime_repo.board_state_marker_path(self.status_file).rmdir()
        runtime_repo.load_runtime_state(cfg)
        self._r17_break(runtime_repo.board_state_marker_path(self.status_file))
        self._r5_tick(cfg)
        self.assertTrue(self.transfer(transfer_id="r17-f3").ok)

    def test_r17_finding3_nothing_starts_when_no_marker_can_tell_of_it(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg, _ = self._r13_runtime_directory()
        self._r4_reload_and_save(cfg)
        state, before = runtime_repo.load_runtime_state(cfg), self.state_file.read_bytes()
        markers = runtime_repo.state_file_marker_path(self.state_file), runtime_repo.board_state_marker_path(self.status_file)
        write_json = runtime_repo.write_json

        def full_disk(path, payload):
            if path in markers:
                raise OSError(errno.ENOSPC, "No space left on device")
            write_json(path, payload)

        with mock.patch.object(runtime_repo, "write_json", full_disk), self._r4_delivery() as delivered:
            ok, outcome, _ = self._r4_start(cfg, state, self._r4_request(a, "claude2"))
            self.assertEqual((ok, outcome), (False, "resource_admission:runtime_state_unreadable"))
            self.assertEqual((delivered, self.state_file.read_bytes()), ([], before))
            self._r4_reload_and_save(cfg)  # What changes no lease needs no new marker.
        # With space again everything goes on.
        ok, run_id, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(a, "claude2"))
        self.assertTrue(ok, run_id)
        # And without one that can be read nobody can say whether this is the latest file.
        latest = self.state_file.read_bytes()
        kept = [marker.read_bytes() for marker in markers]
        late = runtime_repo.load_runtime_state(cfg)
        for marker in markers:
            self._r17_break(marker)
        for content in (before, latest):
            self.state_file.write_bytes(content)
            self._r17_assert_state_refused(cfg, late, "r17-f3", *map(str, markers))
        for marker, content in zip(markers, kept):
            marker.rmdir()
            marker.write_bytes(content)
            self._r4_reload_and_save(cfg)
        self.assertEqual(self._r13_runs(a), [run_id])

    def test_r17_finding4_a_pending_handoff_is_not_lost_with_the_file(self) -> None:
        cfg, _ = self._r13_runtime_directory()
        legacy = self.state_file.read_bytes()
        self._r4_reload_and_save(cfg)
        seen = runtime_repo.load_runtime_state(cfg)
        seen["pending_handoff_keys"] = [self.HANDOFF]
        runtime_repo.save_watcher_state(cfg, seen)
        self.assertIn("pending handoff", self.transfer(transfer_id="r17-f4").error)
        late, latest = runtime_repo.load_runtime_state(cfg), self.state_file.read_bytes()
        document = json.loads(latest)
        without_field = {key: value for key, value in document.items() if key != "pending_handoff_keys"}
        without_revision = {key: value for key, value in document.items() if key != "lease_revision"}
        for name, content in (
            ("from before the handoff", legacy),
            ("without the field", without_field),
            ("nothing in the field", {**document, "pending_handoff_keys": None}),
            ("without the entry", {**document, "pending_handoff_keys": []}),
            ("without the entry or a revision", {**without_revision, "pending_handoff_keys": []}),
        ):
            with self.subTest(name=name):
                self.state_file.write_bytes(content) if isinstance(content, bytes) else self.write_raw_state(content)
                self._r17_assert_state_refused(cfg, late, "r17-f4", "handoff")
        # The latest file still has it. One that does not count its saves could be older than the markers.
        self.write_raw_state(without_revision)
        self._r17_assert_state_refused(cfg, late, "r17-f4")
        self.write_raw_state(document)
        self.assertIn("pending handoff", self.transfer(transfer_id="r17-f4").error)
        # Only the scan that no longer finds it settles it.
        self._r4_reload_and_save(cfg)
        self.assertIn("pending handoff", self.transfer(transfer_id="r17-f4").error)
        answered = runtime_repo.load_runtime_state(cfg)
        answered["pending_handoff_keys"] = []
        runtime_repo.save_watcher_state(cfg, answered)
        res = self.transfer(transfer_id="r17-f4")
        self.assertTrue(res.ok, res.error)

    def test_r17_finding4_a_file_that_never_had_the_field_starts(self) -> None:
        cfg, _ = self._r13_runtime_directory()
        self.write_raw_state({"version": 6, "workers": {}, "queue": {"events": {}}, "maintenance": {}})
        for _ in range(2):
            self._r5_tick(cfg)
        self.assertEqual(self._r15_pending(), [])
        res = self.transfer(transfer_id="r17-f4")
        self.assertTrue(res.ok, res.error)

    def _r17_aside(self) -> tuple[Path, Path]:
        """A worktree with a draft that nothing but the record of the attempt ties to A."""
        aside = self.root / "aside"
        self._r12_git("worktree", "add", "-b", "other/work", str(aside), "origin/dev")
        draft = aside / self.COMMISSIONS / "draft.py"
        draft.parent.mkdir(parents=True)
        draft.write_text("x = 1\n", encoding="utf-8")
        return aside, draft

    def test_r17_finding5_every_way_a_record_names_a_worktree_keeps_it(self) -> None:
        a = "UX5-ATTRIBUTION"
        for name, fields in {
            **{key: lambda path, key=key: {key: str(path)} for key in (
                "workspace_root", "worktree_path", "worktree", "workspace", "cwd",
            )},
            "command": lambda path: {"command": ["git", "-C", str(path)]},
            "command_dirs": lambda path: {"command": None, "command_dirs": [str(path)], "log_path": "x"},
            "a directory inside": lambda path: {"cwd": str(path / "apps")},
            "request": lambda path: {"request_snapshot": {"metadata": {"workspace_root": str(path)}}},
        }.items():
            with self.subTest(name=name):
                case = WriteScopeTransferTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                cfg = case._r13_inbox_board()
                aside, draft = case._r17_aside()
                case._r9_lease(cfg, "prior-run", status="completed", pid=None, **fields(aside))
                case._r4_reload_and_save(cfg)
                self.assertIn(str(aside), case.transfer(transfer_id="r17-f5").error)
                case._r15_evict(cfg, range(200))
                self.assertIn(str(aside), case.transfer(transfer_id="r17-f5").error)
                # Once the work is dealt with, the scopes can move; once the worktree is gone, so can its record.
                draft.unlink()
                if name == "a directory inside":
                    (aside / "apps").mkdir(exist_ok=True)
                res = case.transfer(transfer_id="r17-f5")
                self.assertTrue(res.ok, res.error)
                case._r12_git("worktree", "remove", "--force", str(aside))
                case._r15_evict(cfg, range(200, 201))
                evidence = json.loads(case.state_file.read_text(encoding="utf-8"))["maintenance"]["pruned_worker_evidence"]
                self.assertNotIn("prior-run", evidence)
        self.assertEqual(self.read_task(a)["id"], a)

    def test_r17_finding5_what_only_the_request_knows_of_the_worktree_stays(self) -> None:
        a = "UX5-ATTRIBUTION"
        for kept in ("both", "lease", "request"):
            with self.subTest(kept=kept):
                case = WriteScopeTransferTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                cfg = case._r13_inbox_board()
                self.assertTrue(case._r12_wake(cfg, a, "Claude2", case.read_task(a)))
                ((run_id, worker),) = case._r8_process(cfg)["workers"].items()
                worktree = Path(worker["workspace_root"])
                draft = worktree / self.COMMISSIONS / "later.py"
                draft.parent.mkdir(parents=True)
                draft.write_text("x = 1\n", encoding="utf-8")
                case._r5_command(cfg, "blocker", [a, "Over", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
                case._r5_tick(cfg)
                state = runtime_repo.load_runtime_state(cfg)
                record = state["workers"].get(run_id) or state["maintenance"]["pruned_worker_evidence"][run_id]
                for name, where in (("lease", record), ("request", record["request_snapshot"]["metadata"])):
                    if kept not in ("both", name):
                        for key in ("workspace_git_dir", "workspace_registered_at"):
                            where.pop(key, None)
                runtime_repo.save_runtime_state(cfg, state)
                moved = case._r14_swap_worktree(worktree, worker["task_branch"])
                self.assertIn(str(moved), case.transfer(transfer_id="r17-f5").error)
                case.event_queue_file.write_text("", encoding="utf-8")
                for numbers in (range(0), range(200), range(200, 401)):
                    case._r15_evict(cfg, numbers)
                    self.assertEqual(case._r4_disk_workers(), {})
                    self.assertIn(str(moved), case.transfer(transfer_id="r17-f5").error)

    def test_r17_finding5_an_older_file_does_not_hide_whose_a_worktree_is(self) -> None:
        cfg, _ = self._r13_runtime_directory()
        legacy = self.state_file.read_bytes()
        aside, draft = self._r17_aside()
        self._r9_lease(cfg, "prior-run", status="completed", pid=None, worktree_path=str(aside))
        latest = self.state_file.read_bytes()
        self.assertIn(str(aside), self.transfer(transfer_id="r17-f5").error)
        self.state_file.write_bytes(legacy)
        self.assertIn("prior-run", self.transfer(transfer_id="r17-f5").error)
        self.state_file.write_bytes(latest)
        draft.unlink()
        res = self.transfer(transfer_id="r17-f5")
        self.assertTrue(res.ok, res.error)

    def _r17_suspended(self, **lease) -> dict:
        self.write_approval_queue({"version": 1, "pending": [], "history": []})
        cfg, _ = self._r9_resumable()
        self._r9_lease(cfg, "run-a", **lease)
        return cfg

    def _r17_decide(self, decision: str) -> None:
        queue = json.loads(self.approval_file.read_text(encoding="utf-8"))
        queue["history"][0].update(decision=decision, status="resolved")
        self.write_approval_queue(queue)

    def _r17_assert_decided_once(self, cfg: dict, started: list, resumed: int) -> None:
        for _ in range(3):
            state = self._r5_tick(cfg)
        self.assertEqual(len(started), resumed)
        if not resumed:
            record = state["workers"].get("run-a") or state["maintenance"]["pruned_worker_evidence"]["run-a"]
            self.assertEqual(record["status"], "failed")

    def test_r17_finding6_an_attempt_without_its_event_still_waits_for_the_decision(self) -> None:
        for before in ("waiting_approval", "suspended_approval"):
            for how in ("made anew", "missing", "no history"):
                for between in ("tick", "from scratch", "json"):
                    for decision, resumed in (("allow", 1), ("deny", 0)):
                        with self.subTest(before=before, how=how, between=between, decision=decision):
                            cfg = self._r17_suspended(status=before, queue_event_id="gone", pid=2**22 + 1)
                            self._r17_decide(decision)
                            with self._r9_resume() as started:
                                with self._r15_without_approvals(how):
                                    for _ in range(2):
                                        if between == "tick":
                                            self._r5_tick(cfg)
                                        else:
                                            state = self._r14_copies(runtime_repo.load_runtime_state(cfg))[between]
                                            runtime_repo.save_runtime_state(cfg, state)
                                        lease = self._r4_disk_workers()["run-a"]
                                        self.assertIn(lease["status"], ("waiting_approval", "suspended_approval"))
                                        self.assertEqual(lease["deferred_action"], "approval-1")
                                        self.assertFalse(self.transfer(
                                            source_id="UX5-BONUS", target_id="UX5-ATTRIBUTION", transfer_id="reverse",
                                        ).ok)
                                self._r17_assert_decided_once(cfg, started, resumed)

    def test_r17_finding6_a_live_attempt_whose_request_is_lost_keeps_waiting_for_it(self) -> None:
        for how in ("made anew", "missing", "older"):
            for decision, resumed in (("allow", 1), ("deny", 0)):
                with self.subTest(how=how, decision=decision):
                    cfg = self._r17_suspended(status="waiting_approval", pid=os.getpid(), last_approval_id="approval-0")
                    self._r17_decide(decision)
                    whole = self.approval_file.read_bytes()
                    with self._r9_resume() as started:
                        with self._r15_without_approvals("made anew" if how == "older" else how):
                            if how == "older":  # From before the request, with the decision about the one before it.
                                queue = json.loads(whole)
                                queue["history"][0]["approval_id"] = "approval-0"
                                self.write_approval_queue(queue)
                            for _ in range(2):
                                self._r5_tick(cfg)
                                lease = self._r4_disk_workers()["run-a"]
                                self.assertEqual(
                                    (lease["status"], lease["deferred_action"]), ("waiting_approval", "approval-1"),
                                )
                            self._r9_lease(cfg, "run-a", pid=None)
                            self._r5_tick(cfg)
                            self.assertEqual(self._r4_disk_workers()["run-a"]["deferred_action"], "approval-1")
                        self._r17_assert_decided_once(cfg, started, resumed)

    def test_r17_finding6_a_live_attempt_goes_on_once_the_decision_is_back(self) -> None:
        for decision in ("allow", "deny"):
            with self.subTest(decision=decision):
                cfg = self._r17_suspended(status="waiting_approval", pid=os.getpid())
                self._r17_decide(decision)
                with self._r9_resume() as started:
                    with self._r15_without_approvals("made anew"):
                        self._r5_tick(cfg)
                    self._r5_tick(cfg)
                    lease = self._r4_disk_workers()["run-a"]
                self.assertEqual((lease["status"], lease["deferred_action"], started), ("running", None, []))

    def test_r17_finding6_an_attempt_that_reported_its_end_is_over(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg = self._r17_suspended(status="waiting_approval", pid=os.getpid())
        with self._r9_resume() as started, self._r15_without_approvals("made anew"):
            self._r5_tick(cfg)
            # It got its answer from the broker before the queue was lost, and has finished.
            self._r5_command(cfg, "blocker", [a, "Over", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID="run-a")
            self._r9_lease(cfg, "run-a", pid=None)
            state = self._r5_tick(cfg)
            record = state["workers"].get("run-a") or state["maintenance"]["pruned_worker_evidence"]["run-a"]
            self.assertEqual((record["status"], started), ("completed", []))

    def test_r17_finding7_an_attempt_resumes_only_where_its_card_is_worked_on_now(self) -> None:
        def launch(case, cfg, *, mode, shared, task_class):
            state = runtime_repo.load_runtime_state(cfg)
            worker = state["workers"]["run-a"]
            metadata = worker["request_snapshot"]["metadata"]
            metadata["task"].pop("task_class", None)
            if task_class:
                metadata["task"]["task_class"] = task_class
            metadata["mode"] = mode
            if mode is None:
                del metadata["mode"]
            if shared:
                metadata.update(workspace_root=str(case.root), task_branch=None)
                worker.update(workspace_root=str(case.root))
            runtime_repo.save_runtime_state(cfg, state)

        for given in ("implementation", "planning", None):
            for mode in ("execution", "planning", "coordination", None):
                for shared in (False, True):
                    with self.subTest(given=given, mode=mode, shared=shared):
                        case = WriteScopeTransferTests()
                        case.setUp()
                        self.addCleanup(case.doCleanups)
                        cfg, _ = case._r9_resumable()
                        launch(case, cfg, mode=mode, shared=shared, task_class=given)
                        with case._r9_resume() as started:
                            for _ in range(2):
                                case._r5_tick(cfg)
                        fits = not shared and (given == "implementation" or given is None and mode in ("execution", None))
                        self.assertEqual(len(started), 1 if fits else 0)
                        if not fits:  # The card is free for an attempt of the kind it needs now.
                            self.assertNotIn("run-a", [
                                run_id for run_id, worker in case._r4_disk_workers().items()
                                if worker["status"] in ACTIVE_WORKER_STATUSES
                            ])

    def test_r17_finding7_a_planning_card_resumes_in_the_main_checkout(self) -> None:
        for mode, shared, resumed in (("planning", True, 1), ("planning", False, 0), ("execution", True, 0)):
            with self.subTest(mode=mode, shared=shared):
                case = WriteScopeTransferTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                cfg, _ = case._r9_resumable()
                board = case.read_board()
                board["tasks"][0]["task_class"] = "planning"
                case.write_board(board)
                state = runtime_repo.load_runtime_state(cfg)
                worker = state["workers"]["run-a"]
                metadata = worker["request_snapshot"]["metadata"]
                metadata["task"].pop("task_class", None)
                metadata["mode"] = mode
                if shared:
                    metadata.update(workspace_root=str(case.root), task_branch=None)
                    worker.update(workspace_root=str(case.root))
                runtime_repo.save_runtime_state(cfg, state)
                with case._r9_resume() as started:
                    for _ in range(2):
                        case._r5_tick(cfg)
                self.assertEqual(len(started), resumed)

    # -- Round 18 ----------------------------------------------------------

    def _r18_leave(self, cfg: dict, where: str) -> None:
        """How far the ended runs on file have gone out of its histories."""
        if where == "given up by an empty copy":
            runtime_repo.save_runtime_state(cfg, runtime_repo.default_state())
        elif where == "pruned":
            self._r4_reload_and_save(cfg)
        elif where == "evicted":
            self._r17_settle(cfg)
            self._r15_evict(cfg, range(200))
        if where != "on file":
            self.assertNotIn("run-a", self._r4_disk_workers())

    def _r18_write(self, cfg: dict, state: dict, writer: str, run_id: str = "run-a") -> None:
        if writer == "state":
            runtime_repo.save_runtime_state(cfg, state)
        elif writer == "watcher":
            runtime_repo.save_watcher_state(cfg, state)
        else:
            runtime_repo.persist_worker_lease(cfg, state, run_id, deepcopy(state["workers"][run_id]))

    def test_r18_finding1_an_ended_run_stays_ended_wherever_its_record_went(self) -> None:
        for where in ("on file", "given up by an empty copy", "pruned", "evicted"):
            for writer in ("state", "watcher", "lease"):
                cfg, loaded, run_id = self._r17_superseded(f"r18-f1-{where}-{writer}")
                copies = {"loaded": loaded, **self._r14_copies(loaded)}
                del copies["from scratch"]
                self._r18_leave(cfg, where)
                for name, late in copies.items():
                    with self.subTest(where=where, writer=writer, name=name):
                        for _ in range(2):
                            self._r18_write(cfg, late, writer)
                            self._r17_assert_only_writer(cfg, run_id)
                        self._r4_reload_and_save(cfg)
                        self._r17_assert_only_writer(cfg, run_id)

    def test_r18_finding1_a_settled_delivery_is_not_opened_again_by_what_an_old_copy_remembers(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        for name in ("loaded", "copy", "plain", "json"):
            with self.subTest(name=name):
                cfg = self._r13_inbox_board()
                self.assertTrue(self._r12_wake(cfg, a, "Claude2", self.read_task(a)))
                ((run_id, _),) = self._r8_process(cfg)["workers"].items()
                self.event_queue_file.write_text("", encoding="utf-8")
                self._r4_reload_and_save(cfg)
                loaded = runtime_repo.load_runtime_state(cfg)
                self.assertEqual(list(loaded["maintenance"]["pruned_worker_evidence"]), [run_id])
                late = {"loaded": loaded, **self._r14_copies(loaded)}[name]
                reader = {"AI_NAME": "Claude2", "ORCH_RUN_ID": run_id}
                self._r5_command(cfg, "blocker", [a, "Over", "Claude"], **reader)
                self._r5_tick(cfg)
                worktree = next((path for path in self.root.rglob("claude2-ux5-attribution") if path.is_dir()), None)
                if worktree is not None:
                    self._r12_git("worktree", "remove", "--force", str(worktree))
                self._r15_evict(cfg, range(200))
                self.assertNotIn(run_id, json.loads(self.state_file.read_text())["maintenance"]["pruned_worker_evidence"])
                runtime_repo.save_runtime_state(cfg, late)
                self.assertEqual(self._r13_runs(a), [])
                self._r8_refused(cfg, "progress", [a, "Reading on"], **reader)
                res = self.transfer(source_id=a, target_id=b, transfer_id=f"r18-f1-settled-{name}")
                self.assertTrue(res.ok, res.error)

    def test_r18_finding1_a_copy_neither_adds_a_run_nor_takes_a_newer_one_back(self) -> None:
        a = "UX5-ATTRIBUTION"
        for writer in ("state", "lease"):
            for name in ("loaded", "copy", "plain", "json"):
                with self.subTest(writer=writer, name=name):
                    cfg = self._r13_inbox_board()
                    self._r9_lease(cfg, "run-a", status="suspended_approval", pid=None, deferred_action="approval-1")
                    loaded = runtime_repo.load_runtime_state(cfg)
                    late = {"loaded": loaded, **self._r14_copies(loaded)}[name]
                    self._r9_lease(
                        cfg, "run-a", deferred_action="approval-2", last_approval_id="approval-1", resume_count=1,
                        last_event_at="2026-12-28T03:00:00Z",
                    )
                    self._r18_write(cfg, late, writer)
                    lease = self._r4_disk_workers()["run-a"]
                    self.assertEqual((lease["deferred_action"], lease.get("resume_count")), ("approval-2", 1))
                    # A run the file has never had was not started by the dispatcher; the card is taken.
                    stranger = {**late["workers"]["run-a"], "run_id": "run-z", "pid": os.getpid()}
                    late["workers"]["run-z"] = stranger
                    self._r18_write(cfg, late, writer, "run-z")
                    self.assertEqual(list(self._r4_disk_workers()), ["run-a"])
                    self._r8_refused(cfg, "progress", [a, "Hello"], AI_NAME="Claude2", ORCH_RUN_ID="run-z")

    def test_r18_finding1_copies_in_other_processes_leave_one_writer(self) -> None:
        cfg, loaded, run_id = self._r17_superseded("r18-f1-race")
        copies = [loaded, *(self._r14_copies(loaded)[name] for name in ("copy", "plain", "json"))]
        self._r18_leave(cfg, "evicted")

        def save(late: dict) -> None:
            for _ in range(5):
                for writer in ("state", "watcher", "lease"):
                    self._r18_write(cfg, late, writer)

        context = multiprocessing.get_context("fork")
        children = [context.Process(target=save, args=(late,)) for late in copies]
        for child in children:
            child.start()
        for _ in range(5):
            self._r4_reload_and_save(cfg)
        for child in children:
            child.join(120)
        self.assertEqual([child.exitcode for child in children], [0] * len(children))
        self._r17_assert_only_writer(cfg, run_id)
        # A supervisor started anew reads the same, and the next dispatch after this run's end is an ordinary one.
        restarted = subprocess.run(
            [sys.executable, "-c", (
                "import json, sys; from control_plane.infra import runtime_repo as repo; cfg = json.loads(sys.argv[1]); "
                "state = repo.load_runtime_state(cfg); repo.save_runtime_state(cfg, state); "
                "print(json.dumps([*state['workers'], *state['maintenance']['pruned_worker_evidence']]))"
            ), json.dumps(cfg)],
            cwd=Path(runtime_repo.__file__).parents[2], capture_output=True, text=True, check=True,
        )
        self.assertIn(run_id, json.loads(restarted.stdout))
        self.assertNotIn("run-a", json.loads(restarted.stdout))
        b = "UX5-BONUS"
        self._r5_command(cfg, "blocker", [b, "Over", "Claude"], AI_NAME="Codex2", ORCH_RUN_ID=run_id)
        self._r5_command(cfg, "assign", [b, "Codex2", "Codex"], TASK_METADATA_JSON=json.dumps({"status": "todo"}))
        self._r9_end_lease(cfg, run_id)
        self._r5_tick(cfg)
        self.assertEqual(self._r13_runs(b), [])
        ok, newer, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(b, "codex2"))
        self.assertTrue(ok, newer)
        runtime_repo.save_runtime_state(cfg, copies[2])
        self.assertEqual(self._r13_runs(b), [newer])

    def test_r18_finding1_a_full_list_of_ended_runs_lets_no_copy_add_one(self) -> None:
        with mock.patch.object(runtime_repo, "_ENDED_RUNS_LIMIT", 20):
            cfg, late, run_id = self._r17_superseded("r18-f1-full")
            self._r17_settle(cfg)
            for numbers in (range(200), range(200, 400)):
                self._r15_evict(cfg, numbers)
            ended = json.loads(self.state_file.read_text())["maintenance"]["ended_runs"]
            self.assertEqual(len(ended), 20)
            self.assertNotIn(runtime_repo._run_mark("run-a"), ended)  # Forgotten, and still not taken for a new one.
            for name, copy in self._r14_copies(late).items():
                if name == "from scratch":
                    continue
                for writer in ("state", "lease"):
                    with self.subTest(name=name, writer=writer):
                        self._r18_write(cfg, copy, writer)
                        self._r17_assert_only_writer(cfg, run_id)
            a = "UX5-ATTRIBUTION"
            ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(a, "claude2"))
            self.assertTrue(ok, outcome)
            self.assertIn(outcome, self._r4_disk_workers())

    def test_r18_finding1_the_list_of_ended_runs_is_not_lost_unnoticed(self) -> None:
        cfg, late, _ = self._r17_superseded("r18-f1-list")
        self._r17_settle(cfg)
        self._r15_evict(cfg, range(300))
        latest = json.loads(self.state_file.read_bytes())
        self.assertIn(runtime_repo._run_mark("run-a"), latest["maintenance"]["ended_runs"])
        for ended in ([], None, {}, "run-a"):
            with self.subTest(ended=ended):
                self.write_raw_state({**latest, "maintenance": {**latest["maintenance"], "ended_runs": ended}})
                self._r17_assert_state_refused(cfg, late, "r18-f1-list-lost")
        self.write_raw_state(latest)
        runtime_repo.load_runtime_state(cfg)

    def test_r18_finding1_only_an_open_reservation_proves_a_launch(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg, late, run_id = self._r17_superseded("r18-f1-reservation")
        ended = deepcopy(late["workers"]["run-a"])
        load, reserve = runtime_repo.load_runtime_state, runtime_repo.open_worker_lease
        for where in ("on file", "evicted"):
            self._r18_leave(cfg, where)
            for name, replaced in (("none", None), ("unknown", "lease-0"), ("its own name", "run-a"), ("a run", run_id)):
                with self.subTest(where=where, name=name):
                    before = self.state_file.read_bytes()
                    with self.assertRaises(runtime_repo.RunAlreadyKnown):
                        reserve(cfg, load(cfg), "run-a", ended, replace_run_id=replaced)
                    self.assertEqual(self.state_file.read_bytes(), before)
                    self._r17_assert_only_writer(cfg, run_id)
        # A reservation is good for one launch, and not under the name of a run that another card still has.
        launch = {**ended, "task_id": a, "request_snapshot": {"task_id": a}, "pid": os.getpid()}
        reserve(cfg, load(cfg), "lease-1", {**launch, "run_id": "lease-1", "pid": None, "delivery_phase": "delivering"})
        with self.assertRaises(runtime_repo.RunAlreadyKnown):
            reserve(cfg, load(cfg), run_id, {**launch, "run_id": run_id}, replace_run_id="lease-1")
        reserve(cfg, load(cfg), "run-b", {**launch, "run_id": "run-b"}, replace_run_id="lease-1")
        with self.assertRaises(runtime_repo.RunAlreadyKnown):
            reserve(cfg, load(cfg), "run-c", {**launch, "run_id": "run-c"}, replace_run_id="lease-1")
        self.assertEqual((self._r13_runs(a), self._r13_runs("UX5-BONUS")), (["run-b"], [run_id]))
        self._r17_assert_only_writer(cfg, run_id)

    R18_NAMED = {
        "the card at the top of the request": lambda card: {"request_snapshot": {"task": card}},
        "the card in the metadata": lambda card: {"request_snapshot": {"metadata": {"task": card}}},
        "the id in the request": lambda card: {"request_snapshot": {
            "task_id": card["id"], "metadata": {"task": {key: value for key, value in card.items() if key != "id"}},
        }},
        "the id in the metadata": lambda card: {"request_snapshot": {"metadata": {
            "dispatch_task_id": card["id"], "task": {key: value for key, value in card.items() if key != "id"},
        }}},
    }

    def test_r18_finding2_every_place_that_names_the_card_counts_everywhere(self) -> None:
        b = "UX5-BONUS"
        for name, fields in self.R18_NAMED.items():
            for status in (None, "running"):
                for start in ("queue", "from scratch", "loaded"):
                    with self.subTest(name=name, status=status, start=start):
                        cfg = self._r13_inbox_board()
                        self.assertTrue(self.transfer(transfer_id=f"r18-f2-{name}-{status}-{start}").ok)
                        self._r9_lease(cfg, "run-a", b, pid=None, agent_id="codex2", status=status)
                        state = runtime_repo.load_runtime_state(cfg)
                        worker = state["workers"]["run-a"]
                        del worker["task_id"]
                        worker.update(fields(self.read_task(b)))
                        runtime_repo.save_runtime_state(cfg, state)
                        reader = {"AI_NAME": "Codex2", "ORCH_RUN_ID": "run-a"}
                        self._r5_command(cfg, "progress", [b, "Working"], **reader)
                        self._r8_refused(cfg, "progress", ["UX5-ATTRIBUTION", "Not mine"], **{**reader, "AI_NAME": "Claude2"})
                        if start == "queue":
                            self.assertTrue(self._r12_wake(cfg, b, "Codex2", self.read_task(b)))
                            self._r8_process(cfg)
                        else:
                            state = (
                                runtime_repo.default_state() if start == "from scratch"
                                else runtime_repo.load_runtime_state(cfg)
                            )
                            ok, outcome, _ = self._r4_start(cfg, state, self._r4_request(b, "codex2"))
                            self.assertEqual((ok, outcome), (False, "resource_admission:task_writer_active"))
                        self.assertEqual(list(self._r4_disk_workers()), ["run-a"])
                        self._r5_command(cfg, "progress", [b, "Going on"], **reader)
                        self.assertFalse(self.transfer(
                            source_id=b, target_id="UX5-ATTRIBUTION", transfer_id=f"r18-f2-back-{name}-{status}-{start}",
                        ).ok)
                        self._r9_end_lease(cfg, "run-a")
                        ok, outcome, _ = self._r4_start(
                            cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(b, "codex2"),
                        )
                        self.assertTrue(ok, outcome)

    R18_BROKEN = {
        "nothing in it": lambda worker: {},
        "no record": lambda worker: None,
        "a list": lambda worker: [],
        "no card": lambda worker: {
            **{key: value for key, value in worker.items() if key not in ("task_id", "request_snapshot")},
        },
        "no card, but a role": lambda worker: {
            **{key: value for key, value in worker.items() if key != "task_id"},
            "request_snapshot": {"reason": "owned_ready_dispatch", "metadata": {"dispatch_role": "owner"}},
        },
        "a number": lambda worker: {**worker, "task_id": 5},
        "a number in the request": lambda worker: {**worker, "request_snapshot": {"task": {"id": 5}}},
        "no request record": lambda worker: {**worker, "task_id": None, "request_snapshot": "UX5-BONUS"},
    }

    def test_r18_finding3_a_lease_that_does_not_say_whose_it_is_stops_everything(self) -> None:
        b = "UX5-BONUS"
        cfg, _ = self._r13_runtime_directory()
        self.assertTrue(self.transfer(transfer_id="r18-f3").ok)
        ok, run_id, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(b, "codex2"))
        self.assertTrue(ok, run_id)
        late, latest = runtime_repo.load_runtime_state(cfg), json.loads(self.state_file.read_bytes())
        for counted in ("last one written", "without a revision", "never marked"):
            whole = dict(latest)
            if counted != "last one written":
                del whole["lease_revision"]
            for name, broken in self.R18_BROKEN.items():
                with self.subTest(counted=counted, name=name):
                    damaged = {**whole, "workers": {run_id: broken(whole["workers"][run_id])}}
                    if counted == "never marked":
                        self.write_runtime_state(damaged)
                    else:
                        self.write_raw_state(damaged)
                    self._r17_assert_state_refused(cfg, late, "r18-f3")
                    self._r8_refused(cfg, "progress", [b, "Still here"], AI_NAME="Codex2", ORCH_RUN_ID=run_id)
                    self.write_raw_state(latest)  # The whole file is enough to go on from.
                    runtime_repo.load_runtime_state(cfg)
                    self._r5_command(cfg, "progress", [b, "Going on"], AI_NAME="Codex2", ORCH_RUN_ID=run_id)
                    self.assertEqual(self._r13_runs(b), [run_id])

    def test_r18_finding3_an_ended_run_that_never_had_a_card_stops_nothing(self) -> None:
        cfg = self._r13_inbox_board()
        self.write_runtime_state({
            "workers": {"m": {"run_id": "m", "status": "completed", "mode": "codex"}}, "pending_handoff_keys": [],
            "queue": {"events": {}},
        })
        self._r8_refused(cfg, "progress", ["UX5-ATTRIBUTION", "Hello"], AI_NAME="Claude2", ORCH_RUN_ID="m")
        ok, outcome, _ = self._r4_start(
            cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-ATTRIBUTION", "claude2"),
        )
        self.assertTrue(ok, outcome)

    def test_r18_finding3_a_lease_that_names_two_cards_works_on_neither(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        cfg = self._r13_inbox_board()
        self.assertTrue(self.transfer(transfer_id="r18-f3-two").ok)
        for first, second in ((a, b), (b, a)):
            with self.subTest(first=first):
                self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
                self._r9_lease(cfg, "run-a", first, pid=None, request_snapshot={"task_id": second, "metadata": {}})
                for card, seat, agent in ((a, "Claude2", "claude2"), (b, "Codex2", "codex2")):
                    self._r8_refused(cfg, "progress", [card, "Mine?"], AI_NAME=seat, ORCH_RUN_ID="run-a")
                    for state in (runtime_repo.load_runtime_state(cfg), runtime_repo.default_state()):
                        ok, outcome, _ = self._r4_start(cfg, state, self._r4_request(card, agent))
                        self.assertEqual((ok, outcome), (False, "resource_admission:task_writer_active"))
                self.assertFalse(self.transfer(source_id=b, target_id=a, transfer_id=f"r18-f3-{first}").ok)
                self._r9_end_lease(cfg, "run-a")
                ok, outcome, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(b, "codex2"))
                self.assertTrue(ok, outcome)

    def test_r18_finding3_a_copy_cannot_put_such_a_lease_on_file(self) -> None:
        b = "UX5-BONUS"
        for name in ("loaded", "plain"):
            for writer in ("state", "lease"):
                for how, broken in self.R18_BROKEN.items():
                    with self.subTest(name=name, writer=writer, how=how):
                        cfg = self._r13_inbox_board()
                        self._r9_lease(cfg, "run-a", b, agent_id="codex2")
                        loaded, before = runtime_repo.load_runtime_state(cfg), self.state_file.read_bytes()
                        late = {"loaded": loaded, **self._r14_copies(loaded)}[name]
                        late["workers"]["run-a"] = broken(late["workers"]["run-a"])
                        with self.assertRaises(runtime_repo.RuntimeStateLost):
                            self._r18_write(cfg, late, writer)
                        self.assertEqual(self.state_file.read_bytes(), before)
                        self._r5_command(cfg, "progress", [b, "Going on"], AI_NAME="Codex2", ORCH_RUN_ID="run-a")

    def test_r18_finding3_work_that_is_about_no_card_goes_on(self) -> None:
        cfg = self._r13_inbox_board()
        for run_id, metadata, role in (
            ("chair", {"control_role": "chair", "mode": "coordination"}, "chair"), ("planning", {"mode": "planning"}, "worker"),
        ):
            request = runtime.DeliveryRequest(
                agent_id="claude", provider="claude", delivery_mode="codex", message="Look after the board",
                task_id=None, reason="planning:round", metadata=metadata,
            )
            ok, outcome, _ = self._r4_start(
                cfg, runtime_repo.load_runtime_state(cfg), request,
            )
            self.assertTrue(ok, outcome)
            lease = self._r4_disk_workers()[outcome]
            self.assertEqual((lease["task_id"], lease["role"]), (None, role))
        self._r5_tick(cfg)
        res = self.transfer(transfer_id="r18-f3-control")
        self.assertTrue(res.ok, res.error)

    def test_r18_finding4_handoffs_of_another_kind_are_never_an_empty_list(self) -> None:
        for value in ({}, False, 0, "", "handoff", 7, True, {"task_id": "UX5-OTHER"}):
            for counted in (True, False):
                with self.subTest(value=value, counted=counted):
                    cfg = self._r13_inbox_board()
                    self._r4_reload_and_save(cfg)
                    seen = runtime_repo.load_runtime_state(cfg)
                    seen["pending_handoff_keys"] = [self.HANDOFF]
                    runtime_repo.save_watcher_state(cfg, seen)
                    late, latest = runtime_repo.load_runtime_state(cfg), json.loads(self.state_file.read_bytes())
                    damaged = {**latest, "pending_handoff_keys": value}
                    old = [late, *self._r14_copies(late).values()]
                    if not counted:
                        del damaged["lease_revision"]
                    self.write_raw_state(damaged) if counted else self.write_runtime_state(damaged)
                    self.assertFalse(self.transfer(transfer_id="r18-f4").ok)
                    # Nobody can tell that from what the file had, so the kind stays what it is.
                    fresh = runtime_repo.load_runtime_state(cfg)
                    for copy in (*old, fresh, *self._r14_copies(fresh).values()):
                        for write in (runtime_repo.save_runtime_state, runtime_repo.save_watcher_state):
                            write(cfg, deepcopy(copy))
                            self.assertEqual(self._r15_pending(), value)
                            self.assertIs(type(self._r15_pending()), type(value))
                            self.assertFalse(self.transfer(transfer_id="r18-f4").ok)
                    # The scan that finds nothing any more settles it.
                    scanned = runtime_repo.load_runtime_state(cfg)
                    scanned["pending_handoff_keys"] = []
                    runtime_repo.save_watcher_state(cfg, scanned)
                    res = self.transfer(transfer_id=f"r18-f4-{value!r}-{counted}")
                    self.assertTrue(res.ok, res.error)

    def test_r18_finding5_a_worktree_is_followed_from_every_way_a_record_names_it(self) -> None:
        for name, fields in {
            "worktree_path": lambda path: {"worktree_path": str(path)},
            "cwd inside": lambda path: {"cwd": str(path / "apps")},
            "command": lambda path: {"command": ["git", "-C", str(path)]},
            "request": lambda path: {
                "request_snapshot": {"task_id": "UX5-ATTRIBUTION", "metadata": {"workspace_root": str(path)}},
            },
        }.items():
            for history in ("on file", "evicted"):
                with self.subTest(name=name, history=history):
                    case = WriteScopeTransferTests()
                    case.setUp()
                    self.addCleanup(case.doCleanups)
                    cfg = case._r13_inbox_board()
                    aside, _ = case._r17_aside()
                    case._r9_lease(cfg, "prior", status="completed", pid=None, **fields(aside))
                    stale = case._r14_copies(runtime_repo.load_runtime_state(cfg))["json"]
                    self.assertIn(str(aside), case.transfer(transfer_id="r18-f5").error)
                    if history == "evicted":
                        case._r15_evict(cfg, range(200))
                    moved = case._r14_swap_worktree(aside, "other/work", "moved")
                    self.assertIn(str(moved), case.transfer(transfer_id="r18-f5").error)
                    case._r4_reload_and_save(cfg)
                    runtime_repo.save_runtime_state(cfg, stale)
                    case._r15_evict(cfg, range(200, 401))
                    self.assertIn(str(moved), case.transfer(transfer_id="r18-f5").error)
                    # What was saved elsewhere, or removed on purpose, holds nothing back.
                    case._r12_git("worktree", "remove", "--force", str(moved))
                    case._r12_git("worktree", "add", "--detach", str(moved), "origin/dev")
                    (moved / "someone-elses.py").write_text("x = 1\n", encoding="utf-8")
                    (aside / "apps").mkdir(exist_ok=True)
                    res = case.transfer(transfer_id="r18-f5")
                    self.assertTrue(res.ok, res.error)

    def _r18_result(self) -> Path:
        path = self.root / "result.json"
        path.write_text(json.dumps({
            "outcome": "progress", "summary": "Saved a deliverable", "task_status_written": "in_progress",
            "blocker": None, "verification": [],
        }), encoding="utf-8")
        return path

    def test_r18_finding5_a_result_nobody_took_over_is_not_lost_with_the_file(self) -> None:
        cfg, _ = self._r13_runtime_directory()
        legacy = self.state_file.read_bytes()
        path = self._r18_result()
        self._r9_lease(cfg, "prior", status="completed", pid=None, result_path=str(path))
        for how in ("on file", "pruned"):
            if how == "pruned":
                self._r4_reload_and_save(cfg)
                self.assertEqual(self._r4_disk_workers(), {})
            late, latest = runtime_repo.load_runtime_state(cfg), self.state_file.read_bytes()
            self.assertIn("unconsumed", self.transfer(transfer_id="r18-f5").error)
            document = json.loads(latest)
            emptied = {**document, "workers": {}, "maintenance": {**document["maintenance"], "pruned_worker_evidence": {}}}
            without_revision = {key: value for key, value in emptied.items() if key != "lease_revision"}
            for name, content in (("older", legacy), ("emptied", emptied), ("emptied, no revision", without_revision)):
                with self.subTest(how=how, name=name):
                    self.state_file.write_bytes(content) if isinstance(content, bytes) else self.write_raw_state(content)
                    self._r17_assert_state_refused(cfg, late, "r18-f5")
            self.state_file.write_bytes(latest)
        state = runtime_repo.load_runtime_state(cfg)
        record = state["maintenance"]["pruned_worker_evidence"]["prior"]
        record["consumed_result_id"] = outcome_id("prior", runtime_repo.worker_reported_outcome(record))
        runtime_repo.save_runtime_state(cfg, state)
        res = self.transfer(transfer_id="r18-f5")
        self.assertTrue(res.ok, res.error)

    def _r18_next_request(self, cfg: dict, *, looked: bool, answer: str = "allow") -> None:
        """A live attempt that has had its answer to approval-0 and asks for approval-1, which is then lost."""
        a = "UX5-ATTRIBUTION"
        first = {"approval_id": "approval-0", "worker_run_id": "run-a", "task_id": a, "decision": answer, "status": "resolved"}
        second = {"approval_id": "approval-1", "worker_run_id": "run-a", "task_id": a, "status": "pending"}
        self.write_approval_queue({"version": 1, "pending": [], "history": [first]})
        if looked:
            self._r5_tick(cfg)
            self.assertEqual(self._r4_disk_workers()["run-a"]["status"], "running")
        self.write_approval_queue({"version": 1, "pending": [second], "history": [first]})
        self._r5_tick(cfg)
        lease = self._r4_disk_workers()["run-a"]
        self.assertEqual((lease["status"], lease["deferred_action"]), ("waiting_approval", "approval-1"))
        self.write_approval_queue({"version": 1, "pending": [], "history": [first]})

    def test_r18_finding6_a_lost_request_is_not_answered_by_the_one_before_it(self) -> None:
        a = "UX5-ATTRIBUTION"
        for looked, answer in itertools.product((False, True), ("allow", "deny")):
            for decision, resumed in (("allow", 1), ("deny", 0)):
                with self.subTest(looked=looked, answer=answer, decision=decision):
                    cfg = self._r17_suspended(status="waiting_approval", pid=os.getpid(), deferred_action="approval-0")
                    with self._r9_resume() as started:
                        self._r18_next_request(cfg, looked=looked, answer=answer)
                        for pid in (os.getpid(), None):
                            self._r9_lease(cfg, "run-a", pid=pid)
                            for _ in range(2):
                                self._r5_tick(cfg)
                                lease = self._r4_disk_workers()["run-a"]
                                self.assertIn(lease["status"], ("waiting_approval", "suspended_approval"))
                                self.assertEqual(lease["deferred_action"], "approval-1")
                                self.assertFalse(self.transfer(
                                    source_id="UX5-BONUS", target_id=a, transfer_id="reverse",
                                ).ok)
                        self.assertEqual(started, [])
                        queue = json.loads(self.approval_file.read_text(encoding="utf-8"))
                        queue["history"].append({
                            "approval_id": "approval-1", "worker_run_id": "run-a", "task_id": a, "decision": decision,
                            "status": "resolved",
                        })
                        self.write_approval_queue(queue)
                        self._r17_assert_decided_once(cfg, started, resumed)

    def test_r18_finding6_an_attempt_that_got_through_both_requests_ends_as_usual(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg = self._r17_suspended(status="waiting_approval", pid=os.getpid(), deferred_action="approval-0")
        with self._r9_resume() as started:
            self._r18_next_request(cfg, looked=False)
            self._r5_tick(cfg)
            self._r5_command(cfg, "blocker", [a, "Over", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID="run-a")
            self._r9_lease(cfg, "run-a", pid=None)
            state = self._r5_tick(cfg)
            record = state["workers"].get("run-a") or state["maintenance"]["pruned_worker_evidence"]["run-a"]
            self.assertEqual((record["status"], started), ("completed", []))

    def test_r18_finding7_an_unknown_place_is_not_the_main_checkout(self) -> None:
        for isolated in (True, False):
            for registered in ("both", "lease", "request", None):
                for branch in (True, False):
                    for mode in ("execution", None):
                        with self.subTest(isolated=isolated, registered=registered, branch=branch, mode=mode):
                            case = WriteScopeTransferTests()
                            case.setUp()
                            self.addCleanup(case.doCleanups)
                            cfg, worktree = case._r9_resumable()
                            state = runtime_repo.load_runtime_state(cfg)
                            worker = state["workers"]["run-a"]
                            metadata = worker["request_snapshot"]["metadata"]
                            metadata["task"].pop("task_class")
                            metadata["mode"] = mode
                            for record in (worker, metadata):
                                record.pop("workspace_root", None)
                                if not branch:
                                    record.pop("task_branch", None)
                            registration = runtime._registration_of_workspace(cfg, worktree)
                            for name, record in (("lease", worker), ("request", metadata)):
                                if registered in ("both", name):
                                    record.update(registration)
                            runtime_repo.save_runtime_state(cfg, state)
                            cfg["branch_strategy"]["worker_worktrees"]["enabled"] = isolated
                            with case._r9_resume() as started:
                                for _ in range(2):
                                    case._r5_tick(cfg)
                            # Without worktrees, and with no sign of one, the main checkout is where it was.
                            fits = not isolated and not registered and not branch
                            self.assertEqual(len(started), 1 if fits else 0)
                            if not fits:
                                self.assertNotIn("run-a", [
                                    run_id for run_id, lease in case._r4_disk_workers().items()
                                    if lease["status"] in ACTIVE_WORKER_STATUSES
                                ])

    def test_r18_finding7_a_known_place_resumes_once(self) -> None:
        for name in ("its worktree", "sent to the main checkout", "without worktrees"):
            with self.subTest(name=name):
                case = WriteScopeTransferTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                cfg, worktree = case._r9_resumable()
                state = runtime_repo.load_runtime_state(cfg)
                worker = state["workers"]["run-a"]
                metadata = worker["request_snapshot"]["metadata"]
                metadata["task"].pop("task_class")
                metadata["mode"] = "execution"
                expected = worktree
                if name != "its worktree":
                    expected = case.root
                    worker["workspace_root"] = metadata["workspace_root"] = str(case.root.resolve())
                if name == "without worktrees":
                    metadata.pop("task_branch")
                    cfg["branch_strategy"]["worker_worktrees"]["enabled"] = False
                runtime_repo.save_runtime_state(cfg, state)
                with case._r9_resume() as started:
                    for _ in range(3):
                        case._r5_tick(cfg)
                self.assertEqual([Path(item["cwd"]).resolve() for item in started], [expected.resolve()])

    # A merged delivery whose acceptance another seat collects now, as the transfer of #704 leaves the card.
    R18_COLLECTED = {"owner_transfer_id": "f" * 32, "candidate_branch": "antigravity/ux5-attribution"}

    def _r18_collected(self, **changes) -> tuple[dict, dict]:
        """A's board card in acceptance under a new owner, with the delivered branch in its own worktree."""
        cfg = self._r13_inbox_board()
        branch = "antigravity/ux5-attribution"
        if branch not in self._r8_branches():
            self._r12_git("branch", branch, "origin/dev")
        self._r8_update_source(**self._r8_acceptance(**{**self.R18_COLLECTED, **changes}))
        return cfg, self.read_task("UX5-ATTRIBUTION")

    def test_r18_finding8_the_new_owner_continues_the_delivered_branch(self) -> None:
        a, delivered = "UX5-ATTRIBUTION", "antigravity/ux5-attribution"
        own = "claude2/ux5-attribution"
        for name, changes, expected in (
            ("transferred", {}, delivered),
            ("branch on record", {"execution_branch": "claude2/other"}, "claude2/other"),
            ("not transferred", {"owner_transfer_id": None}, own),
            ("not merged", {"merge_sha": None}, own),
            ("no canonical candidate", {"candidate_branch": "not_applicable"}, own),
            ("nothing merged here", {"merge_sha": "not_applicable"}, own),
        ):
            for via in ("dispatcher", "watcher"):
                with self.subTest(name=name, via=via):
                    cfg, card = self._r18_collected(**changes)
                    if via == "dispatcher":
                        decision = resolve_dispatch_target(card, {a: card}, ReadyDispatchPolicy.from_config(cfg))
                        payload = build_dispatch_event(card, decision, {a: card})["task"]
                    else:
                        snapshot = watch_events.build_snapshot(cfg, self.read_board())["tasks"][a]
                        payload = watch_events._attach_scope_snapshot({"id": a}, snapshot)
                    request = self._r4_request(a, "claude2", task=payload)
                    request.reason = "acceptance_ready_dispatch"
                    self.assertEqual(runtime._execution_branch(self.root, request), expected)
                    self.assertEqual(watch_events.execution_branch_for_task(payload, "claude2", a.lower()), expected)
                    self.assertFalse(runtime._execution_branch_changed(cfg, request, card))
                    # The reviewer goes by the locked candidate, as before.
                    request.reason = "review_ready_dispatch"
                    self.assertEqual(runtime._execution_branch(self.root, request), own)
                    self.assertFalse(runtime._execution_branch_changed(cfg, request, {**card, "execution_branch": "x/y"}))

    def test_r18_finding8_both_ways_of_dispatch_use_the_delivered_worktree(self) -> None:
        a, delivered = "UX5-ATTRIBUTION", "antigravity/ux5-attribution"
        for via in ("dispatcher", "watcher", "direct"):
            with self.subTest(via=via):
                case = WriteScopeTransferTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                cfg, _ = case._r18_collected()
                base = runtime._worker_worktree_base(cfg, case.root)
                worktree = base / "antigravity-ux5-attribution"
                case._r12_git("worktree", "add", str(worktree), delivered)
                state = runtime_repo.load_runtime_state(cfg)
                if via == "dispatcher":
                    case._r5_dispatch(cfg, state)
                elif via == "watcher":
                    case._r12_enqueue(cfg, a, "claude2", watch_events._attach_scope_snapshot(
                        {"id": a}, watch_events.build_snapshot(cfg, case.read_board())["tasks"][a],
                    ), "assignee_changed")
                    case._r8_process(cfg)
                else:
                    request = case._r4_request(a, "claude2")
                    request.reason = "acceptance_ready_dispatch"
                    ok, outcome, _ = case._r4_start(cfg, state, request)
                    self.assertTrue(ok, outcome)
                (worker,) = [item for item in case._r4_disk_workers().values() if item["task_id"] == a]
                case._r8_process(cfg)
                self.assertEqual(sum(a in path.read_text() for path in case.root.glob("**/*.inbox-*.md")), 1)
                self.assertEqual(worker["task_branch"], delivered)
                self.assertEqual(Path(worker["workspace_root"]).resolve(), worktree.resolve())
                self.assertNotIn("claude2/ux5-attribution", case._r8_branches())

    def test_r18_finding8_a_request_from_before_the_transfer_is_made_again(self) -> None:
        a, delivered = "UX5-ATTRIBUTION", "antigravity/ux5-attribution"
        cfg, card = self._r18_collected()
        before = {key: value for key, value in card.items() if key != "owner_transfer_id"}
        self._r12_enqueue(cfg, a, "claude2", before, "assignee_changed")
        self._r8_process(cfg)
        self.assertEqual(self._r4_disk_workers(), {})
        self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
        self.assertEqual({
            worker["task_id"]: worker["task_branch"] for worker in self._r4_disk_workers().values() if worker["task_id"] == a
        }, {a: delivered})

    def test_r18_finding8_a_resumed_collection_stays_on_the_delivered_branch(self) -> None:
        a, delivered = "UX5-ATTRIBUTION", "antigravity/ux5-attribution"
        for moved in (False, True):
            with self.subTest(moved=moved):
                case = WriteScopeTransferTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                cfg, card = case._r18_collected()
                request = case._r4_request(
                    a, "claude2", dispatch_role="owner", dispatch_agent="Claude2", dispatch_task_id=a,
                    dispatch_access="evidence_only", dispatch_merge_sha="b" * 40,
                )
                request.reason = "acceptance_ready_dispatch"
                workspace, branch, *_ = runtime.ensure_execution_workspace(cfg, request, None)
                self.assertEqual(branch, delivered)
                with mock.patch.object(case, "_r4_request", return_value=request):
                    request.metadata.update(
                        workspace_root=str(workspace), task_branch=branch, dispatch_candidate_sha="a" * 40,
                        dispatch_candidate_generation="gen-src-1", **runtime._registration_of_workspace(cfg, workspace),
                    )
                    cfg = case._r5_suspended(cfg)
                state = json.loads(case.state_file.read_text(encoding="utf-8"))
                state["workers"]["run-a"].update(workspace_root=str(workspace), metadata={"execution": "local"})
                case.write_runtime_state(state)
                if moved:
                    case._r8_update_source(execution_branch="claude2/elsewhere")
                with case._r9_resume() as started:
                    for _ in range(2):
                        case._r5_tick(cfg)
                self.assertEqual([Path(item["cwd"]).resolve() for item in started], [] if moved else [workspace.resolve()])


    # -- Round 19 ----------------------------------------------------------

    def _r19_run(self, name: str, task_id: str = "UX5-BONUS", /, **fields) -> dict:
        """The record of a run nobody dispatched, as a copy of the state or an older release may have it."""
        return {
            "run_id": name, "task_id": task_id, "status": "running",
            "request_snapshot": {"metadata": {"task": self.read_task(task_id)}}, **fields,
        }

    def _r19_legacy(self, worker: dict, run_id: str = "run-a") -> None:
        self.write_runtime_state({"workers": {run_id: worker}, "pending_handoff_keys": []})

    def _r19_writers(self, cfg: dict, *run_ids: str) -> list[str]:
        """Which of these runs the board takes a report on B from."""
        return [
            run_id for run_id in run_ids
            if run_task_board_command(cfg, "progress", ["UX5-BONUS", "Working"], environ={
                "AI_NAME": "Codex2", "ORCH_RUN_ID": run_id,
            }).ok
        ]

    def test_r19_finding1_a_save_lets_in_one_run_of_a_card(self) -> None:
        for name in ("loaded", "copy", "plain", "json"):
            for place in ("workers", "evidence", "both"):
                with self.subTest(name=name, place=place):
                    cfg = self._r13_inbox_board()
                    self.assertTrue(self.transfer(transfer_id=f"r19-f1-{name}-{place}").ok)
                    loaded = runtime_repo.load_runtime_state(cfg)
                    state = {"loaded": loaded, **self._r14_copies(loaded)}[name]
                    evidence = state["maintenance"]["pruned_worker_evidence"]
                    for run_id, records in {
                        "workers": (("n1", state["workers"]), ("n2", state["workers"])),
                        "evidence": (("n1", evidence), ("n2", evidence)),
                        "both": (("n1", state["workers"]), ("n2", evidence)),
                    }[place]:
                        records[run_id] = self._r19_run(run_id, pid=os.getpid())
                    for _ in range(2):
                        runtime_repo.save_runtime_state(cfg, state)
                        self.assertEqual(self._r19_writers(cfg, "n1", "n2"), ["n1"])
                    self._r4_reload_and_save(cfg)
                    self.assertEqual(self._r19_writers(cfg, "n1", "n2"), ["n1"])

    def test_r19_finding1_the_first_save_lets_in_one_run_of_a_card_too(self) -> None:
        cfg = self._r13_inbox_board()
        self.write_runtime_state({})
        self.state_file.unlink()
        state = runtime_repo.load_runtime_state(cfg)
        state["workers"].update({run_id: self._r19_run(run_id) for run_id in ("n1", "n2")})
        runtime_repo.save_runtime_state(cfg, state)
        self.assertEqual(list(self._r4_disk_workers()), ["n1"])

    R19_HOLDERS = {
        "running": {"pid": None},
        "ended, with a process": {"status": "completed", "pid": os.getpid()},
        "ended, set aside": {"status": "interrupted", "pid": None, "stopped_pid": os.getpid()},
        "ended, an open inbox": {"status": "completed", "mode": "file_inbox", "pid": None},
        "two cards": {"pid": None, "task_id": "UX5-ATTRIBUTION"},
    }

    def test_r19_finding1_whoever_may_still_write_holds_the_card(self) -> None:
        for name, fields in self.R19_HOLDERS.items():
            for where in ("on file", "pruned"):
                for ending in ("running", "ended inbox"):
                    if where == "pruned" and name in ("running", "two cards"):
                        continue  # Nothing prunes those.
                    with self.subTest(name=name, where=where, ending=ending):
                        cfg = self._r13_inbox_board()
                        self.assertTrue(self.transfer(transfer_id=f"r19-f1-{name}-{where}-{ending}").ok)
                        holder = self._r19_run("run-a", **fields)
                        self.write_runtime_state({
                            "workers": {"run-a": holder} if where == "on file" else {}, "pending_handoff_keys": [],
                            "maintenance": {"pruned_worker_evidence": {"run-a": holder} if where == "pruned" else {}},
                        })
                        for name_of_copy, state in {
                            "loaded": runtime_repo.load_runtime_state(cfg), "from scratch": runtime_repo.default_state(),
                        }.items():
                            state["workers"]["n1"] = self._r19_run("n1", **(
                                {"status": "completed", "mode": "file_inbox"} if ending == "ended inbox" else {}
                            ))
                            runtime_repo.save_runtime_state(cfg, state)
                            self.assertEqual(self._r19_writers(cfg, "n1"), [], name_of_copy)
                            self.assertNotIn("n1", self._r4_disk_workers())

    def test_r19_finding1_a_pruned_inbox_still_holds_its_card(self) -> None:
        cfg = self._r13_inbox_board()
        self.assertTrue(self.transfer(transfer_id="r19-f1-inbox").ok)
        ok, inbox, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-BONUS", "codex2"))
        self.assertTrue(ok, inbox)
        state = self._r4_reload_and_save(cfg)
        self.assertEqual(self._r4_disk_workers(), {})
        state["workers"]["n1"] = self._r19_run("n1")
        runtime_repo.save_runtime_state(cfg, state)
        self.assertEqual(self._r19_writers(cfg, "n1", inbox), [inbox])

    def test_r19_finding1_a_run_keeps_the_card_it_was_started_for(self) -> None:
        cfg = self._r13_inbox_board()
        self.assertTrue(self.transfer(transfer_id="r19-f1-card").ok)
        self._r9_lease(cfg, "run-b", "UX5-BONUS", agent_id="codex2")
        self._r9_lease(cfg, "n1", "UX5-ATTRIBUTION")
        for writer in ("state", "lease"):
            state = runtime_repo.load_runtime_state(cfg)
            state["workers"]["n1"] = self._r19_run("n1", pid=os.getpid())
            self._r18_write(cfg, state, writer, "n1")
            self.assertEqual(self._r19_writers(cfg, "n1", "run-b"), ["run-b"])

    def test_r19_finding2_only_settled_history_may_be_without_a_card(self) -> None:
        cardless = {"run_id": "run-a", "status": "completed", "pid": None}
        for name, fields, over in (
            ("an open inbox", {"mode": "file_inbox"}, False),
            ("a process", {"mode": "codex", "pid": os.getpid()}, False),
            ("a process set aside", {"mode": "codex", "stopped_pid": os.getpid()}, False),
            ("an unknown launch", {"mode": "codex", "delivery_phase": "delivering"}, False),
            ("nothing", {"mode": "codex"}, True),
            ("a settled inbox", {"mode": "file_inbox", "settled_by_run_id": "run-a"}, True),
        ):
            for where in ("workers", "evidence"):
                with self.subTest(name=name, where=where):
                    cfg = self._r13_inbox_board()
                    self.assertTrue(self.transfer(transfer_id=f"r19-f2-{name}-{where}").ok)
                    late = runtime_repo.load_runtime_state(cfg)
                    record = {**cardless, **fields}
                    self.write_runtime_state({
                        "workers": {"run-a": record} if where == "workers" else {}, "pending_handoff_keys": [],
                        "maintenance": {"pruned_worker_evidence": {"run-a": record} if where == "evidence" else {}},
                    })
                    self.assertEqual(self._r19_writers(cfg, "run-a"), [])
                    if not over:
                        self._r17_assert_state_refused(cfg, late, "r19-f2-refused")
                        continue
                    ok, run_id, _ = self._r4_start(
                        cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-BONUS", "codex2"),
                    )
                    self.assertTrue(ok, run_id)
                    self.assertEqual(self._r19_writers(cfg, "run-a", run_id), [run_id])

    def test_r19_finding2_a_run_without_a_card_reports_on_none(self) -> None:
        cfg = self._r13_inbox_board()
        self._r19_legacy({
            "run_id": "run-a", "status": "running", "mode": "codex", "pid": os.getpid(),
            "request_snapshot": {"task_id": None, "reason": "operator_wakeup", "metadata": {}},
        })
        runtime_repo.load_runtime_state(cfg)
        self.assertEqual(self._r19_writers(cfg, "run-a"), [])

    def test_r19_finding2_a_record_goes_by_the_name_it_is_filed_under(self) -> None:
        for status, pid in (("running", None), ("running", os.getpid()), ("completed", os.getpid())):
            for missing in ("no key", None, "", "  "):
                with self.subTest(status=status, pid=pid, missing=missing):
                    cfg = self._r13_inbox_board()
                    self.assertTrue(self.transfer(transfer_id=f"r19-f2-{status}-{pid}-{missing!r}").ok)
                    record = self._r19_run("run-a", status=status, pid=pid, agent_id="codex2")
                    if missing == "no key":
                        del record["run_id"]
                    else:
                        record["run_id"] = missing
                    self._r19_legacy(record)
                    self.assertEqual(self._r19_writers(cfg, "run-a"), ["run-a"])
                    self._r5_tick(cfg)
                    if status == "running" and pid:
                        self.assertEqual(self._r4_disk_workers()["run-a"]["run_id"], "run-a")
                    # Also in a copy that was not loaded, or that something was taken out of since.
                    for state in (runtime_repo.load_runtime_state(cfg), runtime_repo.default_state()):
                        state["workers"]["run-a"] = dict(record)
                        runtime.poll_workers(cfg, state, {"providers": {}})
            for alias in ("run-b", " run-a", 5):
                for name in ("run_id", "launched_run_id"):
                    with self.subTest(status=status, pid=pid, alias=alias, name=name):
                        cfg = self._r13_inbox_board()
                        self.assertTrue(self.transfer(transfer_id=f"r19-f2-{status}-{pid}-{alias}-{name}").ok)
                        late = runtime_repo.load_runtime_state(cfg)
                        self._r19_legacy(self._r19_run("run-a", status=status, pid=pid, **{name: alias}))
                        self.assertEqual(self._r19_writers(cfg, "run-a", str(alias)), [])
                        self._r17_assert_state_refused(cfg, late, "r19-f2-alias")

    def test_r19_finding2_a_reservation_keeps_both_its_names(self) -> None:
        cfg = self._r7_reset()
        lease_id = self._r4_unknown_delivery(cfg)
        a = "UX5-ATTRIBUTION"
        runtime_repo.load_runtime_state(cfg)
        self._r5_command(cfg, "progress", [a, "Under the name of the launch"], AI_NAME="Claude2", ORCH_RUN_ID="run-r4-lost")
        self._r5_command(cfg, "blocker", [a, "Over", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=lease_id)
        self._r5_tick(cfg)
        ended = self._r4_disk_workers()[lease_id]
        self.assertEqual((ended["run_id"], ended["launched_run_id"], ended["status"]), (lease_id, "run-r4-lost", "completed"))
        self._r4_reload_and_save(cfg)
        runtime_repo.load_runtime_state(cfg)

    def _r19_start_as(self, cfg: dict, run_id: str, *, pid: int | None, state: dict | None = None):
        """Start B with an adapter that gives its launch this run id."""
        with mock.patch.object(runtime, "build_adapter") as adapter:
            adapter.return_value.deliver.return_value = DeliveryResult(
                True, "codex", "codex2", "codex2", True, False, run_id=run_id, pid=pid,
            )
            return self._r4_start(
                cfg, runtime_repo.load_runtime_state(cfg) if state is None else state, self._r4_request("UX5-BONUS", "codex2"),
            )

    def _r19_reservations(self) -> list[str]:
        return [
            run_id for run_id, lease in self._r4_disk_workers().items()
            if lease["task_id"] == "UX5-BONUS" and lease.get("delivery_phase") == "delivering"
        ]

    def test_r19_finding3_another_runs_record_does_not_settle_a_reservation(self) -> None:
        card, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        for over in (False, True):
            for alive in (True, False):
                with self.subTest(over=over, alive=alive):
                    process = subprocess.Popen(["sleep", "600"]) if alive else None
                    pid = process.pid if process else None
                    cfg = self._r13_inbox_board()
                    self.assertTrue(self.transfer(transfer_id=f"r19-f3-{over}-{alive}").ok)
                    self._r9_lease(
                        cfg, "run-a", card, last_event_at=runtime.utc_now(), **({"status": "completed", "pid": None} if over else {}),
                    )
                    state = runtime_repo.load_runtime_state(cfg)
                    with self.assertRaises(runtime_repo.RunAlreadyKnown):
                        self._r19_start_as(cfg, "run-a", pid=pid, state=state)
                    (lease_id,) = self._r19_reservations()
                    # Neither the copy that started it nor a new one takes the other run's end for this one's.
                    for copy in (state, None, state, None):
                        self._r5_tick(cfg, copy)
                        self.assertEqual(self._r19_reservations(), [lease_id])
                        kept = self._r4_disk_workers().get("run-a") or json.loads(
                            self.state_file.read_text())["maintenance"]["pruned_worker_evidence"]["run-a"]
                        self.assertEqual((kept["task_id"], kept["status"] == "completed"), (card, over))
                        ok, outcome, _ = self._r4_start(
                            cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(b, "codex2"),
                        )
                        self.assertEqual((ok, outcome), (False, "resource_admission:task_writer_active"))
                        self.assertFalse(self.transfer(
                            source_id=b, target_id="UX5-ATTRIBUTION", scopes=BONUS_OWN_SCOPES[:1], transfer_id="r19-f3-back",
                        ).ok)
                    # Its owner says that it is over, which counts once nothing of it runs any more.
                    self._r5_command(cfg, "blocker", [b, "Over", "Claude"], AI_NAME="Codex2", ORCH_RUN_ID=lease_id)
                    self._r5_tick(cfg)
                    self.assertEqual(self._r19_reservations(), [lease_id] if pid else [])
                    if process:
                        process.kill()
                        process.wait()
                        self._r5_tick(cfg)
                        self.assertEqual(self._r19_reservations(), [])
                    if not over:
                        self.assertIn(self._r4_disk_workers()["run-a"]["status"], ACTIVE_WORKER_STATUSES)
                        self._r5_command(
                            cfg, "progress", [card, "Going on"], AI_NAME="Claude2", ORCH_RUN_ID="run-a",
                        )

    def test_r19_finding3_a_launch_does_not_take_the_place_of_an_earlier_result(self) -> None:
        for card in ("UX5-ATTRIBUTION", "UX5-BONUS"):
            for where in ("on file", "pruned"):
                with self.subTest(card=card, where=where):
                    cfg = self._r13_inbox_board()
                    path = self._r18_result()
                    self._r9_lease(cfg, "run-a", card, status="completed", pid=None, result_path=str(path))
                    if where == "pruned":
                        self._r4_reload_and_save(cfg)
                        self.assertEqual(self._r4_disk_workers(), {})
                    self.assertIn("unconsumed", self.transfer(transfer_id="r19-f3-result").error)
                    with self.assertRaises(runtime_repo.RunAlreadyKnown):
                        self._r19_start_as(cfg, "run-a", pid=None)
                    (lease_id,) = self._r19_reservations()
                    self._r5_command(
                        cfg, "blocker", ["UX5-BONUS", "Over", "Claude"], AI_NAME="Codex2", ORCH_RUN_ID=lease_id,
                    )
                    self._r5_tick(cfg)
                    self.assertEqual(self._r19_reservations(), [])
                    self.assertTrue(path.exists())
                    self.assertIn("unconsumed", self.transfer(transfer_id="r19-f3-result").error)

    def test_r19_finding3_a_run_of_the_card_with_nothing_left_makes_way(self) -> None:
        for where in ("on file", "pruned", "evicted"):
            with self.subTest(where=where):
                cfg = self._r13_inbox_board()
                self._r9_lease(cfg, "run-a", "UX5-BONUS", status="completed", pid=None)
                self._r18_leave(cfg, where)
                ok, run_id, _ = self._r19_start_as(cfg, "run-a", pid=os.getpid())
                self.assertEqual((ok, run_id), (True, "run-a"))
                lease = self._r4_disk_workers()["run-a"]
                self.assertEqual((lease["task_id"], lease["status"]), ("UX5-BONUS", "running"))
                self.assertEqual(self._r19_reservations(), [])

    def test_r19_finding4_an_older_copy_does_not_change_what_an_attempt_waits_for(self) -> None:
        a = "UX5-ATTRIBUTION"
        for name in ("loaded", "copy", "plain", "json", "polled"):
            for writer in ("state", "lease", "watcher"):
                for decision, resumed in (("allow", 1), ("deny", 0)):
                    with self.subTest(name=name, writer=writer, decision=decision):
                        cfg = self._r17_suspended(status="waiting_approval", pid=os.getpid(), deferred_action="approval-0")
                        with self._r9_resume() as started:
                            loaded = runtime_repo.load_runtime_state(cfg)
                            polled = runtime_repo.load_runtime_state(cfg)
                            self._r18_next_request(cfg, looked=False)
                            if name == "polled":  # It still has the answer to approval-0 to act on.
                                runtime.poll_workers(cfg, polled, {"providers": {}})
                            late = {"loaded": loaded, "polled": polled, **self._r14_copies(loaded)}[name]
                            for _ in range(2):
                                self._r18_write(cfg, late, writer)
                                lease = self._r4_disk_workers()["run-a"]
                                self.assertEqual((lease["status"], lease["deferred_action"]), ("waiting_approval", "approval-1"))
                            self._r9_lease(cfg, "run-a", pid=None)
                            for _ in range(2):
                                self._r5_tick(cfg)
                            self.assertEqual(started, [])
                            queue = json.loads(self.approval_file.read_text(encoding="utf-8"))
                            queue["history"].append({
                                "approval_id": "approval-1", "worker_run_id": "run-a", "task_id": a, "decision": decision,
                                "status": "resolved",
                            })
                            self.write_approval_queue(queue)
                            self._r17_assert_decided_once(cfg, started, resumed)

    def test_r19_finding4_what_a_copy_changes_counts_as_long_as_it_has_seen_the_latest(self) -> None:
        for name in ("loaded", "copy", "plain", "json"):
            with self.subTest(name=name):
                cfg = self._r13_inbox_board()
                self._r9_lease(cfg, "run-a", status="waiting_approval", deferred_action="approval-0")
                loaded = runtime_repo.load_runtime_state(cfg)
                state = {"loaded": loaded, **self._r14_copies(loaded)}[name]
                # Each at the same second, or even dated back, and each with the same copy.
                for number, stamp in ((1, "2026-12-28T01:00:00Z"), (2, "2026-12-28T00:00:00Z"), (3, "2026-12-28T00:00:00Z")):
                    state["workers"]["run-a"].update(deferred_action=f"approval-{number}", last_event_at=stamp)
                    self._r18_write(cfg, state, "lease" if number == 2 else "state")
                    self.assertEqual(self._r4_disk_workers()["run-a"]["deferred_action"], f"approval-{number}")
                stale = json.loads(json.dumps(state))
                state["workers"]["run-a"]["deferred_action"] = "approval-4"
                runtime_repo.save_runtime_state(cfg, state)
                stamp = self.state_file.stat().st_mtime_ns
                for writer in ("state", "lease"):
                    self._r18_write(cfg, stale, writer)
                runtime_repo.save_runtime_state(cfg, state)
                self.assertEqual(self._r4_disk_workers()["run-a"]["deferred_action"], "approval-4")
                self.assertEqual(self.state_file.stat().st_mtime_ns, stamp)

    def test_r19_finding5_a_file_that_does_not_count_its_saves_is_not_the_latest_one(self) -> None:
        for evicted in (False, True):
            for how in ("as it was", "no number", "text", "yes"):
                with self.subTest(evicted=evicted, how=how):
                    case = WriteScopeTransferTests()
                    case.setUp()
                    self.addCleanup(case.doCleanups)
                    cfg, _ = case._r13_runtime_directory()
                    self.assertTrue(case.transfer(transfer_id=f"r19-f5-{evicted}-{how}").ok)
                    case._r19_legacy(case._r19_run("run-a"))
                    old = json.loads(case.state_file.read_bytes())
                    self.assertEqual(case._r19_writers(cfg, "run-a"), ["run-a"])  # The first migration.
                    case._r9_end_lease(cfg, "run-a")
                    case._r4_reload_and_save(cfg)
                    if evicted:
                        case._r15_evict(cfg, range(200))
                    self.assertEqual(case._r19_writers(cfg, "run-a"), [])
                    late, latest = runtime_repo.load_runtime_state(cfg), case.state_file.read_bytes()
                    case.write_raw_state({**old, **{
                        "as it was": {}, "no number": {"lease_revision": None}, "text": {"lease_revision": "9"},
                        "yes": {"lease_revision": True},
                    }[how]})
                    self.assertEqual(case._r19_writers(cfg, "run-a"), [])
                    case._r17_assert_state_refused(cfg, late, "r19-f5-old")
                    case.state_file.write_bytes(latest)
                    ok, run_id, _ = case._r4_start(
                        cfg, runtime_repo.load_runtime_state(cfg), case._r4_request("UX5-BONUS", "codex2"),
                    )
                    self.assertTrue(ok, run_id)

    def test_r19_finding6_nothing_is_saved_between_the_last_check_and_the_commit(self) -> None:
        import threading

        def handoff(cfg):
            state = runtime_repo.load_runtime_state(cfg)
            state["pending_handoff_keys"] = [self.HANDOFF]
            return lambda: runtime_repo.save_watcher_state(cfg, state)

        def run(**fields):
            def prepare(cfg):
                state = runtime_repo.load_runtime_state(cfg)
                state["workers"]["n1"] = self._r19_run("n1", "UX5-ATTRIBUTION", **fields)
                return lambda: runtime_repo.save_runtime_state(cfg, state)
            return prepare

        writers = {
            "handoff": handoff, "running": run(), "result": run(status="completed", result_path=str(self._r18_result())),
        }
        for name, prepare in writers.items():
            for order in ("before", "within"):
                with self.subTest(name=name, order=order):
                    cfg = self._r13_inbox_board()
                    save = prepare(cfg)
                    if order == "before":
                        save()
                        self.assertFalse(self.transfer(transfer_id=f"r19-f6-{name}-before").ok)
                        continue
                    seen: list[tuple[bool, list]] = []
                    write_sidecar = task_board_commands.write_pending_transfer_audit_sidecar
                    before = self.read_task("UX5-ATTRIBUTION")["write_scopes"]

                    def interleaved(*args):
                        write_sidecar(*args)
                        saver.start()
                        saver.join(0.5)
                        seen.append((saver.is_alive(), self.read_task("UX5-ATTRIBUTION")["write_scopes"]))

                    committed: list[list] = []
                    saver = threading.Thread(target=lambda: (
                        save(), committed.append(self.read_task("UX5-ATTRIBUTION")["write_scopes"]),
                    ))
                    with mock.patch.object(
                        task_board_commands, "write_pending_transfer_audit_sidecar", side_effect=interleaved,
                    ):
                        res = self.transfer(transfer_id=f"r19-f6-{name}-within")
                    saver.join(30)
                    self.assertFalse(saver.is_alive())
                    self.assertTrue(res.ok, res.error)
                    # The save had to wait, and what it found was the board after the transfer.
                    self.assertEqual(seen, [(True, before)])
                    self.assertEqual(committed, [ATTRIBUTION_OWN_SCOPES])
                    self.assertFalse(self.transfer(
                        source_id="UX5-BONUS", target_id="UX5-ATTRIBUTION", transfer_id=f"r19-f6-{name}-back",
                    ).ok)

    def test_r19_finding6_savers_scans_and_transfers_take_their_locks_in_one_order(self) -> None:
        import approval_queue

        cfg = self._r13_inbox_board()
        self._r9_lease(cfg, "other", "UX5-BONUS", status="completed", pid=None, queue_event_id="evt-gone")
        self._r4_reload_and_save(cfg)

        def save_from_scratch() -> None:
            for _ in range(40):  # Reads the event queue with the runtime lock held.
                state = runtime_repo.default_state()
                state["workers"]["done"] = {"run_id": "done", "task_id": "UX5-OTHER", "status": "completed", "queue_event_id": "e"}
                runtime_repo.save_runtime_state(cfg, state)

        def prune_approvals() -> None:
            for _ in range(40):  # Reads the runtime state with the approval lock held.
                approval_queue.prune_stale_approvals(cfg)

        def scan() -> None:
            for number in range(20):
                watch_events.enqueue_event(cfg, {"event_id": f"evt-{number}", "task_id": "UX5-THIRD", "reason": "review_ready_dispatch"})
                runtime_repo.load_runtime_state(cfg)

        context = multiprocessing.get_context("fork")
        children = [context.Process(target=target) for target in (save_from_scratch, prune_approvals, scan)]
        for child in children:
            child.start()
        try:
            for number in range(4):
                source, target = ("UX5-ATTRIBUTION", "UX5-BONUS")[::1 if number % 2 == 0 else -1]
                res = self.transfer(source_id=source, target_id=target, transfer_id=f"r19-f6-order-{number}")
                self.assertTrue(res.ok, res.error)
            for child in children:
                child.join(120)
            self.assertEqual([child.exitcode for child in children], [0, 0, 0])
        finally:
            for child in children:
                child.kill()

    def test_r19_finding7_the_class_of_the_card_says_where_it_was_worked_on(self) -> None:
        for mode, given, unknown in (
            ("planning", "implementation", True), ("planning", None, True), ("execution", "implementation", True),
            ("execution", "planning", True), ("planning", "planning", False),
        ):
            with self.subTest(mode=mode, given=given):
                case = WriteScopeTransferTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                cfg, worktree = case._r9_resumable()
                if given == "planning":
                    case._r8_update_source(task_class="planning")
                state = runtime_repo.load_runtime_state(cfg)
                worker = state["workers"]["run-a"]
                metadata = worker["request_snapshot"]["metadata"]
                metadata["mode"] = mode
                metadata["task"]["task_class"] = given
                for record in (worker, metadata):
                    record.pop("workspace_root", None)
                    record.pop("task_branch", None)
                runtime_repo.save_runtime_state(cfg, state)
                with case._r9_resume() as started:
                    for _ in range(2):
                        state = case._r5_tick(cfg)
                self.assertEqual([Path(item["cwd"]).resolve() for item in started], [] if unknown else [case.root.resolve()])
                if not unknown:
                    continue
                self.assertEqual(
                    [run_id for run_id, lease in case._r4_disk_workers().items() if lease["status"] in ACTIVE_WORKER_STATUSES], [],
                )
                if given != "implementation":
                    continue
                # The card is dispatched again, to a workspace of its own.
                self.assertTrue(case._r12_wake(cfg, "UX5-ATTRIBUTION", "Claude2", case.read_task("UX5-ATTRIBUTION")))
                case._r8_process(cfg)
                (lease,) = [item for item in case._r4_disk_workers().values() if item["status"] in ACTIVE_WORKER_STATUSES]
                self.assertEqual(Path(lease["workspace_root"]).resolve(), worktree.resolve())

    def test_r19_finding8_a_scan_settles_handoffs_of_another_kind(self) -> None:
        for value in (False, True, 0, 7, "", "handoff", {}, {"task_id": "UX5-OTHER"}, None, [{}], [["x"], None]):
            for counted in (True, False):
                with self.subTest(value=value, counted=counted):
                    cfg = self._r13_inbox_board()
                    self._r8_scan(cfg)
                    seen = runtime_repo.load_runtime_state(cfg)
                    seen["pending_handoff_keys"] = [self.HANDOFF]
                    runtime_repo.save_watcher_state(cfg, seen)
                    damaged = {**runtime_repo.read_state_document(self.state_file), "pending_handoff_keys": value}
                    if not counted:
                        del damaged["lease_revision"]
                    self.write_raw_state(damaged) if counted else self.write_runtime_state(damaged)
                    if counted and (value is None or isinstance(value, list)):
                        with self.assertRaises(runtime_repo.RuntimeStateLost):  # The handoff itself is lost there.
                            runtime_repo.load_runtime_state(cfg)
                        continue
                    self.assertFalse(self.transfer(transfer_id="r19-f8").ok)
                    self._r4_reload_and_save(cfg)
                    self.assertEqual(self._r15_pending(), value)
                    self.assertFalse(self.transfer(transfer_id="r19-f8").ok)
                    self._r8_scan(cfg)
                    self.assertEqual(self._r15_pending(), [])
                    res = self.transfer(transfer_id=f"r19-f8-{value!r}-{counted}")
                    self.assertTrue(res.ok, res.error)

    def test_r19_finding8_a_scan_still_reports_the_handoffs_it_finds(self) -> None:
        for value in (False, None, 7):
            with self.subTest(value=value):
                cfg = self._r13_inbox_board()
                self._r8_scan(cfg)
                board = self.read_board()
                board["handoffs"] = [{
                    "task_id": "UX5-ATTRIBUTION", "from": "Claude", "to": "Claude2", "status": "pending",
                    "message": "Go on", "created_at": "2026-12-28T01:00:00Z",
                }]
                self.write_board(board)
                damaged = {**runtime_repo.read_state_document(self.state_file), "pending_handoff_keys": value}
                self.write_raw_state(damaged) if value is not None else self.write_runtime_state(damaged)
                events = self._r8_scan(cfg)
                self.assertEqual([(event["task_id"], event["reason"]) for event in events], [("UX5-ATTRIBUTION", "handoff_pending")])
                self.assertEqual(len(self._r15_pending()), 1)
                self.assertFalse(self.transfer(transfer_id="r19-f8-found").ok)
                self.assertEqual(len(self._r8_scan(cfg)), 1)

    def test_r19_finding8_only_a_missing_key_is_no_handoff(self) -> None:
        cfg = self._r13_inbox_board()
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": None})
        self.assertIn("pending_handoff_keys", self.transfer(transfer_id="r19-f8-null").error)
        self.write_runtime_state({"workers": {}})
        res = self.transfer(transfer_id="r19-f8-missing")
        self.assertTrue(res.ok, res.error)

    # -- Round 20 ----------------------------------------------------------

    def _r20_moved_board(self, transfer_id: str) -> dict:
        """B has the commissions scope, and nobody works on it yet."""
        cfg = self._r13_inbox_board()
        res = self.transfer(transfer_id=transfer_id)
        self.assertTrue(res.ok, res.error)
        return cfg

    def _r20_start(self, cfg: dict, state: dict | None = None, **kwargs):
        """Start B through the entry every dispatch takes, with the real inbox."""
        state = runtime_repo.load_runtime_state(cfg) if state is None else state
        return self._r4_start(cfg, state, self._r4_request("UX5-BONUS", "codex2"), **kwargs)

    def _r20_evidence(self) -> dict:
        return json.loads(self.state_file.read_text(encoding="utf-8"))["maintenance"]["pruned_worker_evidence"]

    def test_r20_finding1_a_pruned_run_with_a_process_holds_its_card(self) -> None:
        for key in ("pid", "stopped_pid"):
            for how in ("queue", "start", "other card"):
                with self.subTest(key=key, how=how):
                    process = subprocess.Popen(["sleep", "600"])
                    self.addCleanup(process.wait)
                    self.addCleanup(process.kill)
                    cfg = self._r20_moved_board(f"r20-f1-{key}-{how}")
                    if how == "other card":  # What it was given is what B may write now.
                        record = self._r19_run("run-a", **{key: process.pid}, status="completed")
                        record["task_id"] = record["request_snapshot"]["metadata"]["task"]["id"] = "UX5-ATTRIBUTION"
                    else:
                        record = self._r19_run("run-a", **{key: process.pid}, agent_id="codex2", status="completed")
                    state = runtime_repo.load_runtime_state(cfg)
                    runtime_repo.record_pruned_worker_evidence(state, "run-a", record)
                    runtime_repo.save_runtime_state(cfg, state)
                    late = runtime_repo.load_runtime_state(cfg)
                    if how == "queue":
                        self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg), limit=3)
                        self.assertEqual([card for card, _ in self._r12_holders(cfg) if card == "UX5-BONUS"], [])
                    for state in (None, late, runtime_repo.default_state()):
                        ok, reason, _ = self._r20_start(cfg, state)
                        self.assertEqual((ok, reason), (
                            False, "dispatch_write_scope_changed" if how == "other card" else "resource_admission:task_writer_active",
                        ))
                    process.kill()
                    process.wait()
                    if how == "queue":
                        self._r13_due_again(cfg)
                        self._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg), limit=3)
                        (run_id,) = self._r13_runs("UX5-BONUS")
                    else:
                        ok, run_id, _ = self._r20_start(cfg)
                        self.assertTrue(ok, run_id)
                    self.assertEqual(self._r19_writers(cfg, "run-a", run_id), [run_id])

    def test_r20_finding1_a_suspended_attempt_waits_for_a_pruned_run_with_a_process(self) -> None:
        for key in ("pid", "stopped_pid"):
            with self.subTest(key=key):
                process = subprocess.Popen(["sleep", "600"])
                self.addCleanup(process.wait)
                self.addCleanup(process.kill)
                cfg, _ = self._r9_resumable()
                state = json.loads(self.state_file.read_text(encoding="utf-8"))
                old = self._r19_run("run-old", "UX5-ATTRIBUTION", status="completed", **{key: process.pid})
                state.setdefault("maintenance", {})["pruned_worker_evidence"] = {"run-old": old}
                self.write_runtime_state(state)
                with self._r9_resume() as started:
                    for _ in range(2):
                        self._r5_tick(cfg)
                    self.assertIn("run-old", self._r20_evidence())
                    self.assertEqual(started, [])
                    process.kill()
                    process.wait()
                    for _ in range(2):
                        self._r5_tick(cfg)
                    self.assertEqual(len(started), 1)

    def _r20_two_runs(self, **runs: tuple[str, dict]) -> None:
        """What an older release can have left: several runs of B, each as a lease or as evidence."""
        records = {"workers": {}, "evidence": {}}
        for name, (place, fields) in runs.items():
            records[place][name] = self._r19_run(name, agent_id="codex2", **fields)
        self.write_runtime_state({
            "workers": records["workers"], "pending_handoff_keys": [],
            "maintenance": {"pruned_worker_evidence": records["evidence"]},
        })

    def test_r20_finding1_two_runs_already_on_file_do_not_both_write(self) -> None:
        b, inbox = "UX5-BONUS", {"pid": None, "mode": "file_inbox", "status": "manual_pending"}
        process = subprocess.Popen(["sleep", "600"])
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        live, unknown = {"pid": process.pid}, {"pid": None}
        for first, second, writers in (
            (live, inbox, ["n1"]), (inbox, live, ["n2"]), (live, live, []), (inbox, inbox, []), (unknown, inbox, []),
        ):
            for places in (("workers", "workers"), ("evidence", "workers"), ("workers", "evidence")):
                with self.subTest(first=first, second=second, places=places):
                    if unknown in (first, second) and "evidence" in places:
                        continue  # Evidence without a process and without a delivery is of a run that is over.
                    cfg = self._r20_moved_board(f"r20-f1-both-{first}-{second}-{places}")
                    self._r20_two_runs(n1=(places[0], first), n2=(places[1], second))
                    for _ in range(2):
                        self.assertEqual(self._r19_writers(cfg, "n1", "n2", "n1"), writers * (2 if writers == ["n1"] else 1))
                        self._r4_reload_and_save(cfg)
                    self.assertFalse(self._r20_start(cfg)[0])
                    self.assertFalse(self.transfer(
                        source_id=b, target_id="UX5-ATTRIBUTION", scopes=BONUS_OWN_SCOPES[:1], transfer_id="r20-f1-back",
                    ).ok)
                    # The one that has to wait can still say that it is over. That leaves the card to the other one.
                    before = self.read_task(b)
                    for run_id, fields in (("n2", second), ("n1", first)):
                        if fields is not live:
                            self._r8_refused(cfg, "blocker", [b, "Wait", "Claude"], AI_NAME="Codex2", ORCH_RUN_ID=run_id)
                            self._r5_command(
                                cfg, "progress", [b, "Over"], AI_NAME="Codex2", ORCH_RUN_ID=run_id, WORKER_DELIVERY_FINAL="1",
                            )
                            after = self.read_task(b)
                            self.assertEqual({key: after[key] for key in before if key != "worker_outcomes"},
                                             {key: value for key, value in before.items() if key != "worker_outcomes"})
                            self.assertEqual(
                                self._r19_writers(cfg, "n1", "n2"), ["n1" if run_id == "n2" else "n2"],
                            )
                            break

    def test_r20_finding1_a_reviewer_works_beside_the_owner(self) -> None:
        cfg = self._r20_moved_board("r20-f1-review")
        self._r9_lease(cfg, "run-b", "UX5-BONUS", agent_id="codex2")
        self._r9_lease(cfg, "run-r", "UX5-BONUS", agent_id="claude", request_snapshot={
            "task_id": "UX5-BONUS", "reason": "review_ready_dispatch",
            "metadata": {"task": self.read_task("UX5-BONUS"), "dispatch_role": "reviewer"},
        })
        self.assertEqual(self._r19_writers(cfg, "run-b"), ["run-b"])

    def _r20_before(self, name: str, act):
        """Let ``act`` finish in another thread just before the first call of ``runtime.<name>``."""
        import threading

        real, acted = getattr(runtime, name), []

        def wrapped(*args, **kwargs):
            if not acted:
                acted.append(True)
                other = threading.Thread(target=act)
                other.start()
                other.join(60)
                self.assertFalse(other.is_alive())
            return real(*args, **kwargs)

        return mock.patch.object(runtime, name, side_effect=wrapped)

    def test_r20_finding2_a_run_saved_just_before_the_reservation_keeps_the_card(self) -> None:
        for name, card in (("same card", "UX5-BONUS"), ("same scope", "UX5-ATTRIBUTION")):
            for place in ("workers", "evidence"):
                with self.subTest(name=name, place=place):
                    cfg = self._r20_moved_board(f"r20-f2-{name}-{place}")
                    late = runtime_repo.load_runtime_state(cfg)
                    record = self._r19_run("run-a", pid=os.getpid())
                    record["task_id"] = record["request_snapshot"]["metadata"]["task"]["id"] = card
                    records = late["workers"] if place == "workers" else late["maintenance"]["pruned_worker_evidence"]
                    records["run-a"] = record
                    with self._r20_before("open_worker_lease", lambda: runtime_repo.save_runtime_state(cfg, late)):
                        ok, reason, _ = self._r20_start(cfg)
                    self.assertEqual((ok, reason), (
                        False, "resource_admission:task_writer_active" if name == "same card" else "dispatch_write_scope_changed",
                    ))
                    self.assertEqual({*self._r4_disk_workers(), *self._r20_evidence()}, {"run-a"})
                    self.assertEqual(self._r19_reservations(), [])
                    self.assertEqual(list(self.root.glob("**/*.inbox-*.md")), [])

    def test_r20_finding2_a_run_saved_just_before_a_resume_keeps_the_card(self) -> None:
        cfg, _ = self._r9_resumable()
        late = runtime_repo.load_runtime_state(cfg)
        # Without a process or a status it is only a lease somebody has to account for.
        late["maintenance"]["pruned_worker_evidence"]["run-b"] = self._r19_run(
            "run-b", "UX5-ATTRIBUTION", pid=os.getpid(), status="completed",
        )
        save = runtime_repo.save_runtime_state
        real = runtime_repo._one_run_a_card
        # A release before this one let it in beside the suspended attempt.
        with mock.patch.object(runtime_repo, "_one_run_a_card", side_effect=lambda *args: lambda *_, **__: True):
            with self._r9_resume() as started, self._r20_before("persist_worker_lease", lambda: save(cfg, late)):
                self._r5_tick(cfg)
        self.assertIs(runtime_repo._one_run_a_card, real)
        self.assertEqual(started, [])
        self.assertIn("run-b", self._r20_evidence())
        self.assertEqual(self._r4_disk_workers()["run-a"]["status"], "suspended_approval")

    def test_r20_finding2_many_dispatches_and_saves_end_in_one_writer(self) -> None:
        cfg = self._r20_moved_board("r20-f2-many")
        states = [runtime_repo.load_runtime_state(cfg) for _ in range(6)]
        for number, state in enumerate(states[:3]):
            state["workers"][f"run-{number}"] = self._r19_run(f"run-{number}", pid=os.getpid())
        request = self._r4_request("UX5-BONUS", "codex2")

        def act(number: int):
            if number < 3:
                runtime_repo.save_runtime_state(cfg, states[number])
                return None
            return self._r4_start(cfg, states[number], deepcopy(request))

        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            started = [result[1] for result in pool.map(act, range(6)) if result and result[0]]
        runs = list(self._r4_disk_workers())
        self.assertEqual(len(runs), 1)
        self.assertLessEqual(set(started), set(runs))
        self.assertEqual(self._r19_writers(cfg, "run-0", "run-1", "run-2", *started), runs)

    def _r20_inbox_named(self, cfg: dict, name: str, state: dict | None = None):
        with mock.patch("adapters.file_inbox.new_runtime_id", return_value=name):
            return self._r20_start(cfg, state)

    def _r20_older_copies(self, state: dict) -> dict[str, dict]:
        copies = {"loaded": state, **self._r14_copies(state)}
        del copies["from scratch"]
        return copies

    def test_r20_finding3_an_older_copy_does_not_hide_a_delivery_of_the_same_name(self) -> None:
        b = "UX5-BONUS"
        for where in ("on file", "pruned", "evicted"):
            for name in ("loaded", "copy", "plain", "json"):
                with self.subTest(where=where, name=name):
                    case = WriteScopeTransferTests()
                    case.setUp()
                    self.addCleanup(case.doCleanups)
                    cfg = case._r20_moved_board("r20-f3")
                    case._r9_lease(cfg, "run-a", b, status="completed", pid=None, agent_id="codex2")
                    late = case._r20_older_copies(runtime_repo.load_runtime_state(cfg))[name]
                    case._r18_leave(cfg, where)
                    ok, run_id, _ = case._r20_inbox_named(cfg, "run-a")
                    self.assertEqual((ok, run_id), (True, "run-a"))
                    new = case._r4_disk_workers()["run-a"]["reservation_id"]
                    for _ in range(2):
                        self.assertIn(case._r20_start(cfg, late)[1], (
                            "resource_admission:task_writer_active", "resource_admission:delivery_unsettled",
                        ))
                        self.assertFalse(case._r20_start(cfg, late, parent_run_id="run-a")[0])
                        for writer in ("state", "watcher", "lease"):
                            case._r18_write(cfg, late, writer) if "run-a" in late["workers"] else None
                            case._r5_tick(cfg, late) if writer == "state" else None
                            (kept,) = [
                                records["run-a"] for records in (case._r4_disk_workers(), case._r20_evidence()) if "run-a" in records
                            ]
                            self.assertEqual(kept["reservation_id"], new)
                            self.assertTrue(runtime_repo.delivery_is_unsettled(kept))
                        case._r4_reload_and_save(cfg)
                    # The name in the payload is that of the earlier run as well, so its reader has to name the reservation.
                    self.assertEqual(case._r19_writers(cfg, "run-a", new), [new])
                    case._r5_command(
                        cfg, "progress", [b, "Over"], AI_NAME="Codex2", ORCH_RUN_ID=new, WORKER_DELIVERY_FINAL="1",
                    )
                    case._r5_tick(cfg)
                    ok, run_id, _ = case._r20_start(cfg)
                    self.assertTrue(ok, run_id)
                    self.assertEqual(case._r19_writers(cfg, "run-a", new, run_id), [run_id])

    def test_r20_finding3_each_delivery_of_a_name_goes_by_its_reservation(self) -> None:
        b = "UX5-BONUS"
        for pid in (os.getpid(), None):
            for where in ("on file", "pruned", "evicted"):
                with self.subTest(pid=pid, where=where):
                    case = WriteScopeTransferTests()
                    case.setUp()
                    self.addCleanup(case.doCleanups)
                    cfg = case._r20_moved_board("r20-f3")
                    reader = {"AI_NAME": "Codex2", "ORCH_RUN_ID": "run-a"}
                    self.assertTrue(case._r19_start_as(cfg, "run-a", pid=None)[0])
                    old = case._r4_disk_workers()["run-a"]["reservation_id"]
                    case._r8_refused(cfg, "progress", [b, "Working"], **reader, ORCH_DISPATCH_LEASE_ID="another")
                    case._r9_end_lease(cfg, "run-a")
                    case._r18_leave(cfg, where)
                    case._r8_refused(cfg, "progress", [b, "Working"], **reader, ORCH_DISPATCH_LEASE_ID=old)
                    self.assertTrue(case._r19_start_as(cfg, "run-a", pid=pid)[0])
                    new = case._r4_disk_workers()["run-a"]["reservation_id"]
                    for _ in range(2):
                        for stamp in ({}, {"ORCH_DISPATCH_LEASE_ID": old}):
                            case._r8_refused(cfg, "progress", [b, "Still here"], **reader, **stamp)
                        case._r8_refused(cfg, "progress", [b, "Still here"], AI_NAME="Codex2", ORCH_RUN_ID=old)
                        case._r5_command(cfg, "progress", [b, "Working"], **reader, ORCH_DISPATCH_LEASE_ID=new)
                        case._r4_reload_and_save(cfg)
                        self.assertFalse(case._r20_start(cfg)[0])

    def test_r20_finding3_a_process_that_reported_its_end_leaves_its_name(self) -> None:
        b = "UX5-BONUS"
        for mode, free in (("codex", True), ("file_inbox", False)):
            with self.subTest(mode=mode):
                cfg = self._r20_moved_board(f"r20-f3-{mode}")
                self.assertTrue(self._r19_start_as(cfg, "run-a", pid=None)[0])
                old = self._r4_disk_workers()["run-a"]["reservation_id"]
                self._r9_lease(cfg, "run-a", status="completed", mode=mode, consumed_result_id="outcome:run-a:0")
                late = runtime_repo.load_runtime_state(cfg)
                self.assertTrue(self._r19_start_as(cfg, "run-a", pid=os.getpid())[0])
                new = self._r4_disk_workers()["run-a"]["reservation_id"]
                self._r8_refused(
                    cfg, "progress", [b, "Still here"], AI_NAME="Codex2", ORCH_RUN_ID="run-a", ORCH_DISPATCH_LEASE_ID=old,
                )
                for _ in range(2):
                    self.assertEqual(self._r19_writers(cfg, "run-a"), ["run-a"] if free else [])
                    runtime_repo.save_runtime_state(cfg, late)
                    self.assertEqual(self._r4_disk_workers()["run-a"]["reservation_id"], new)

    def test_r20_finding3_a_name_with_receipts_or_approvals_is_not_used_again(self) -> None:
        b = "UX5-BONUS"
        for trace in ("progress", "final", "approval", "result"):
            for where in ("on file", "pruned", "evicted"):
                for alive in (False, True):
                    with self.subTest(trace=trace, where=where, alive=alive):
                        case = WriteScopeTransferTests()
                        case.setUp()
                        self.addCleanup(case.doCleanups)
                        process = subprocess.Popen(["sleep", "600"]) if alive else None
                        if process:
                            self.addCleanup(process.wait)
                            self.addCleanup(process.kill)
                        cfg = case._r20_moved_board("r20-f3")
                        self.assertTrue(case._r19_start_as(cfg, "run-a", pid=None)[0])
                        old = case._r4_disk_workers()["run-a"]["reservation_id"]
                        reader = {"AI_NAME": "Codex2", "ORCH_RUN_ID": "run-a"}
                        result = {}
                        if trace in ("progress", "final"):
                            case._r5_command(
                                cfg, "progress", [b, "Working"], **reader, ORCH_DISPATCH_LEASE_ID=old,
                                **({"WORKER_DELIVERY_FINAL": "1"} if trace == "final" else {}),
                            )
                        elif trace == "approval":
                            case.write_approval_queue({"version": 1, "pending": [], "history": [{
                                "approval_id": "approval-0", "worker_run_id": "run-a", "task_id": b, "decision": "allow",
                                "status": "resolved",
                            }]})
                        else:
                            result = {"metadata": {"result_path": str(case._r18_result())}}
                        case._r9_end_lease(cfg, "run-a")
                        case._r18_leave(cfg, where)
                        with mock.patch.object(runtime, "build_adapter") as adapter:
                            adapter.return_value.deliver.return_value = DeliveryResult(
                                True, "codex", "codex2", "codex2", True, False, run_id="run-a",
                                pid=process.pid if process else None, **result,
                            )
                            with self.assertRaises(runtime_repo.RunAlreadyKnown):
                                case._r4_start(cfg, runtime_repo.load_runtime_state(cfg), case._r4_request(b, "codex2"))
                        (new,) = case._r19_reservations()
                        for _ in range(2):
                            for stamp in ({}, {"ORCH_DISPATCH_LEASE_ID": old}):
                                case._r8_refused(cfg, "progress", [b, "Still here"], **reader, **stamp)
                            case._r5_tick(cfg)
                            self.assertEqual(case._r19_reservations(), [new])
                            self.assertFalse(case._r20_start(cfg)[0])
                        # Its owner says that it is over, which counts once nothing of it runs any more.
                        case._r5_command(
                            cfg, "progress", [b, "Over"], AI_NAME="Codex2", ORCH_RUN_ID=new, WORKER_DELIVERY_FINAL="1",
                        )
                        if process:
                            case._r5_tick(cfg)
                            self.assertEqual(case._r19_reservations(), [new])
                            process.kill()
                            process.wait()
                        case._r5_tick(cfg)
                        self.assertEqual(case._r19_reservations(), [])
                        ok, run_id, _ = case._r20_start(cfg)
                        self.assertTrue(ok, run_id)

    def _r20_waiting(self, cfg_answer: str = "allow") -> tuple[dict, dict]:
        """A live attempt that waits for approval-1, and its record from when it waited for approval-0."""
        cfg = self._r17_suspended(status="waiting_approval", pid=os.getpid(), deferred_action="approval-0")
        old = deepcopy(runtime_repo.load_runtime_state(cfg)["workers"]["run-a"])
        self._r18_next_request(cfg, looked=False, answer=cfg_answer)
        return cfg, old

    def test_r20_finding4_a_fresh_state_does_not_vouch_for_an_older_record(self) -> None:
        for name in ("loaded", "copy", "plain", "json"):
            for writer in ("lease", "state"):
                for decision, resumed in (("allow", 1), ("deny", 0)):
                    with self.subTest(name=name, writer=writer, decision=decision), self._r9_resume() as started:
                        cfg, old = self._r20_waiting()
                        loaded = runtime_repo.load_runtime_state(cfg)
                        state = {"loaded": loaded, **self._r14_copies(loaded)}[name]
                        for _ in range(2):
                            if writer == "lease":
                                self.assertFalse(runtime_repo.persist_worker_lease(cfg, state, "run-a", deepcopy(old)))
                            else:
                                state["workers"]["run-a"] = deepcopy(old)
                                runtime_repo.save_runtime_state(cfg, state)
                            self.assertEqual(self._r4_disk_workers()["run-a"]["deferred_action"], "approval-1")
                        self._r9_lease(cfg, "run-a", pid=None)
                        for _ in range(2):
                            self._r5_tick(cfg)
                        self.assertEqual(started, [])
                        queue = json.loads(self.approval_file.read_text(encoding="utf-8"))
                        queue["history"].append({
                            "approval_id": "approval-1", "worker_run_id": "run-a", "task_id": "UX5-ATTRIBUTION",
                            "decision": decision, "status": "resolved",
                        })
                        self.write_approval_queue(queue)
                        self._r17_assert_decided_once(cfg, started, resumed)

    def test_r20_finding4_a_state_knows_what_it_has_persisted(self) -> None:
        for name in ("loaded", "copy", "plain", "json"):
            with self.subTest(name=name):
                cfg = self._r17_suspended(status="waiting_approval", pid=os.getpid(), deferred_action="approval-0")
                loaded = runtime_repo.load_runtime_state(cfg)
                state = {"loaded": loaded, **self._r14_copies(loaded)}[name]
                held = state["workers"]["run-a"]
                for number in (1, 2):
                    self.assertTrue(runtime_repo.persist_worker_lease(
                        cfg, state, "run-a", {**held, "deferred_action": f"approval-{number}"},
                    ))
                    self.assertIs(state["workers"]["run-a"], held)
                    self.assertEqual(held["deferred_action"], f"approval-{number}")
                    for _ in range(2):
                        runtime_repo.save_runtime_state(cfg, state)
                        self.assertEqual(self._r4_disk_workers()["run-a"]["deferred_action"], f"approval-{number}")

    def test_r20_finding5_results_nobody_can_attribute_stop_a_transfer(self) -> None:
        for how in ("result", "worktree", "command"):
            with self.subTest(how=how):
                case = WriteScopeTransferTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                cfg = case._r13_inbox_board()
                record = {"run_id": "run-a", "status": "completed", "mode": "codex", "pid": None}
                if how == "result":
                    path = case._r18_result()
                    record["result_path"] = str(path)
                else:
                    aside, draft = case._r17_aside()
                    record.update({"worktree_path": str(aside)} if how == "worktree" else {"command": ["git", "-C", str(aside)]})
                case._r19_legacy(record)
                before = case.status_file.read_bytes()
                for _ in range(3):
                    error = case.transfer(transfer_id="r20-f5").error
                    self.assertIn("unconsumed" if how == "result" else "Unsaved", error or "")
                    case._r4_reload_and_save(cfg)
                self.assertEqual(case.status_file.read_bytes(), before)
                self.assertEqual(case._r4_disk_workers(), {})
                case._r15_evict(cfg, range(200))
                self.assertFalse(case.transfer(transfer_id="r20-f5").ok)
                if how == "result":
                    state = runtime_repo.load_runtime_state(cfg)
                    kept = state["maintenance"]["pruned_worker_evidence"]["run-a"]
                    kept["consumed_result_id"] = outcome_id("run-a", runtime_repo.worker_reported_outcome(kept))
                    runtime_repo.save_runtime_state(cfg, state)
                else:
                    draft.unlink()
                res = case.transfer(transfer_id="r20-f5")
                self.assertTrue(res.ok, res.error)

    def test_r20_finding5_settled_work_without_a_card_stops_nothing(self) -> None:
        result = self._r18_result()
        for name, fields in {
            "nothing left": {},
            "a settled inbox": {"mode": "file_inbox", "settled_by_run_id": "run-a"},
            "a chair's result": {
                "role": "chair", "result_path": str(result),
                "request_snapshot": {"task_id": None, "reason": "chair_review", "metadata": {"control_role": "chair"}},
            },
        }.items():
            with self.subTest(name=name):
                cfg = self._r13_inbox_board()
                self._r19_legacy({"run_id": "run-a", "status": "completed", "mode": "codex", "pid": None, **fields})
                for number, (source, target) in enumerate(
                    (("UX5-ATTRIBUTION", "UX5-BONUS"), ("UX5-BONUS", "UX5-ATTRIBUTION")),
                ):
                    res = self.transfer(source_id=source, target_id=target, transfer_id=f"r20-f5-{name}-{number}")
                    self.assertTrue(res.ok, res.error)
                    self._r4_reload_and_save(cfg)

    def test_r20_finding6_a_delivery_without_details_is_kept_until_it_is_settled(self) -> None:
        a = "UX5-ATTRIBUTION"
        for status in ("manual_pending", "completed", "interrupted"):
            for payload in (None, "inbox.md"):
                for writer in ("loaded", "from scratch", "dispatch"):
                    with self.subTest(status=status, payload=payload, writer=writer):
                        cfg = self._r13_inbox_board()
                        record = {"run_id": "run-a", "task_id": a, "status": status, "mode": "file_inbox", "pid": None}
                        self._r19_legacy({**record, **({"payload_path": payload} if payload else {})})
                        transfer_id = f"r20-f6-{status}-{payload}-{writer}"
                        for _ in range(3):
                            self.assertIn("run-a", self.transfer(transfer_id=transfer_id).error or "")
                            if writer == "loaded":
                                self._r4_reload_and_save(cfg)
                            elif writer == "from scratch":
                                runtime_repo.save_runtime_state(cfg, runtime_repo.default_state())
                            else:
                                self._r5_tick(cfg)
                        self.assertIn("run-a", {**self._r4_disk_workers(), **self._r20_evidence()})
                        self._r5_command(
                            cfg, "progress", [a, "Over"], AI_NAME="Claude2", ORCH_RUN_ID="run-a", WORKER_DELIVERY_FINAL="1",
                        )
                        self._r5_command(cfg, "blocker", [a, "Wait", "Claude"], AI_NAME="Claude2")
                        self._r5_tick(cfg)
                        self._r4_reload_and_save(cfg)
                        res = self.transfer(transfer_id=transfer_id)
                        self.assertTrue(res.ok, res.error)

    # -- Round 21 ----------------------------------------------------------

    def _r21_case(self) -> WriteScopeTransferTests:
        """A board of its own for a sub-test."""
        case = WriteScopeTransferTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        return case

    def _r21_change_evidence(self, cfg: dict, run_id: str, **fields) -> None:
        state = runtime_repo.load_runtime_state(cfg)
        state["maintenance"]["pruned_worker_evidence"][run_id].update(fields)
        runtime_repo.save_runtime_state(cfg, state)

    def test_r21_finding1_an_older_copy_does_not_undo_what_was_added_to_a_pruned_run(self) -> None:
        for change in ("pid", "stopped_pid", "mode", "result_path"):
            for name in ("loaded", "copy", "plain", "json"):
                with self.subTest(change=change, name=name):
                    case = self._r21_case()
                    cfg = case._r13_inbox_board()
                    case._r9_lease(cfg, "run-a", pid=None, status="completed")
                    case._r4_reload_and_save(cfg)
                    late = case._r20_older_copies(runtime_repo.load_runtime_state(cfg))[name]
                    value = {"mode": "file_inbox", "result_path": str(case._r18_result())}.get(change, os.getpid())
                    case._r21_change_evidence(cfg, "run-a", **{change: value})
                    self.assertFalse(case.transfer(transfer_id="r21-f1").ok)
                    for _ in range(2):
                        runtime_repo.save_runtime_state(cfg, late)
                        self.assertEqual(case._r20_evidence()["run-a"][change], value)
                        self.assertFalse(case.transfer(transfer_id="r21-f1").ok)

    def test_r21_finding1_an_older_copy_does_not_undo_what_was_added_to_a_lease(self) -> None:
        for change in ("pid", "mode", "result_path"):
            for name in ("loaded", "copy", "plain", "json"):
                with self.subTest(change=change, name=name):
                    case = self._r21_case()
                    cfg = case._r13_inbox_board()
                    case._r9_lease(cfg, "run-a", pid=None, status="completed")
                    late = case._r20_older_copies(runtime_repo.load_runtime_state(cfg))[name]
                    self.assertIn("run-a", late["maintenance"]["pruned_worker_evidence"])  # A load prunes it.
                    value = {"mode": "file_inbox", "result_path": str(case._r18_result())}.get(change, os.getpid())
                    self.assertTrue(runtime_repo.persist_worker_lease(
                        cfg, runtime_repo.default_state(), "run-a", {**case._r4_disk_workers()["run-a"], change: value},
                    ))
                    for _ in range(2):
                        runtime_repo.save_runtime_state(cfg, late)
                        self.assertIn(value, [
                            records.get("run-a", {}).get(change) for records in (case._r4_disk_workers(), case._r20_evidence())
                        ])
                        self.assertFalse(case.transfer(transfer_id="r21-f1").ok)

    def test_r21_finding1_a_copy_can_change_a_pruned_run_more_than_once(self) -> None:
        for name in ("loaded", "copy", "plain", "json"):
            with self.subTest(name=name):
                case = self._r21_case()
                cfg = case._r13_inbox_board()
                case._r9_lease(cfg, "run-a", pid=None, status="completed", mode="file_inbox")
                case._r4_reload_and_save(cfg)
                state = case._r20_older_copies(runtime_repo.load_runtime_state(cfg))[name]
                for number in range(3):
                    state["maintenance"]["pruned_worker_evidence"]["run-a"]["last_event_at"] = f"2026-12-28T03:00:0{number}Z"
                    runtime_repo.save_runtime_state(cfg, state)
                    self.assertEqual(case._r20_evidence()["run-a"]["last_event_at"], f"2026-12-28T03:00:0{number}Z")
                state["maintenance"]["pruned_worker_evidence"]["run-a"]["settled_by_run_id"] = "run-a"
                runtime_repo.save_runtime_state(cfg, state)
                res = case.transfer(transfer_id="r21-f1-settled")
                self.assertTrue(res.ok, res.error)

    def test_r21_finding1_an_older_copy_does_not_deliver_beside_a_reopened_delivery(self) -> None:
        for name in ("loaded", "copy", "plain", "json"):
            for where in ("evidence", "lease"):
                with self.subTest(name=name, where=where):
                    case = self._r21_case()
                    cfg = case._r20_moved_board("r21-f1")
                    case._r9_lease(cfg, "run-a", "UX5-BONUS", pid=None, status="completed", agent_id="codex2")
                    if where == "evidence":
                        case._r4_reload_and_save(cfg)
                    late = case._r20_older_copies(runtime_repo.load_runtime_state(cfg))[name]
                    if where == "evidence":
                        case._r21_change_evidence(cfg, "run-a", mode="file_inbox")
                    else:
                        self.assertTrue(runtime_repo.persist_worker_lease(
                            cfg, runtime_repo.default_state(), "run-a",
                            {**case._r4_disk_workers()["run-a"], "mode": "file_inbox"},
                        ))
                    before = {*case._r4_disk_workers(), *case._r20_evidence()}
                    for state in (runtime_repo.load_runtime_state(cfg), late):
                        ok, reason, _ = case._r20_start(cfg, state)
                        self.assertEqual((ok, reason), (False, "resource_admission:delivery_unsettled"))
                    self.assertEqual({*case._r4_disk_workers(), *case._r20_evidence()}, before)
                    self.assertEqual(list(case.root.glob("**/*.inbox-*.md")), [])

    def _r21_ask(self, cfg: dict, task_id: str, run_id: str, approval_id: str, answer: str | None = None) -> None:
        from approval_queue import create_approval, resolve_approval

        create_approval(cfg, {
            "approval_id": approval_id, "task_id": task_id, "worker_run_id": run_id, "mcp_invocation": True,
        })
        if answer:
            resolve_approval(cfg, approval_id, decision=answer)

    def test_r21_finding2_a_decision_just_before_the_reservation_counts(self) -> None:
        for answer, resumed in ((None, 0), ("deny", 0), ("allow", 1)):
            for when in ("before the tick", "before the reservation"):
                with self.subTest(answer=answer, when=when):
                    case = self._r21_case()
                    cfg, _ = case._r9_resumable()

                    def change() -> None:
                        case._r21_ask(cfg, "UX5-ATTRIBUTION", "run-a", "approval-2", answer)

                    with case._r9_resume() as started:
                        if when == "before the tick":
                            change()
                            case._r5_tick(cfg)
                        else:
                            with case._r20_before("persist_worker_lease", change):
                                case._r5_tick(cfg)
                        self.assertEqual(len(started), resumed)
                        if not resumed:
                            self.assertEqual(
                                case._r4_disk_workers()["run-a"].get("delivery_phase"), None,
                            )
                        for _ in range(2):
                            case._r5_tick(cfg)
                        self.assertEqual(len(started), resumed)

    def test_r21_finding2_decisions_and_reservations_take_turns(self) -> None:
        """While the last check and the reservation are made nobody can ask for or decide anything."""
        import fcntl

        cfg, _ = self._r9_resumable()
        lock, real, seen = self.approval_file.with_suffix(".lock"), runtime_repo._lease_is_known, []

        def written(*args, **kwargs):
            with lock.open("a+") as handle:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    seen.append("free")
                except BlockingIOError:
                    seen.append("held")
            return real(*args, **kwargs)

        with mock.patch.object(runtime_repo, "_lease_is_known", side_effect=written), self._r9_resume() as started:
            self._r5_tick(cfg)
        self.assertEqual((len(started), seen[0]), (1, "held"))

    def test_r21_finding3_a_retry_follows_only_what_still_waits_for_it(self) -> None:
        b, now = "UX5-BONUS", datetime.now(timezone.utc)
        for name in ("loaded", "copy", "plain", "json"):
            for how in ("due", "delivering", "suspended", "put off"):
                with self.subTest(name=name, how=how):
                    case = self._r21_case()
                    cfg = case._r20_moved_board("r21-f3")
                    with case._r4_delivery() as sent:
                        _, late, parent = case._r5_due_retry(cfg, sent)
                    late = case._r20_older_copies(late)[name]
                    if how == "delivering":
                        case._r9_lease(cfg, parent, status="started", delivery_phase="delivering")
                    elif how == "suspended":
                        case._r9_lease(cfg, parent, status="suspended_approval", deferred_action="apr-2")
                        case._r21_ask(cfg, b, parent, "apr-2")
                    elif how == "put off":
                        case._r9_lease(cfg, parent, next_retry_at="2099-01-01T00:00:00Z")
                    before = case._r4_disk_workers()[parent]
                    runtime.retry_due_workers(cfg, late, {"providers": {}}, now)
                    runtime_repo.save_runtime_state(cfg, late)
                    children = [run_id for run_id in case._r4_disk_workers() if run_id != parent]
                    if how == "due":
                        self.assertEqual(len(children), 1)
                        self.assertEqual(case._r19_writers(cfg, parent, *children), children)
                        continue
                    self.assertEqual(children, [])
                    self.assertEqual(list(case.root.glob("**/*.inbox-*.md")), [])
                    after = case._r4_disk_workers()[parent]
                    self.assertEqual(
                        [after.get(key) for key in ("status", "delivery_phase", "deferred_action", "next_retry_at")],
                        [before.get(key) for key in ("status", "delivery_phase", "deferred_action", "next_retry_at")],
                    )
                    if how == "put off":  # Once it is due, the state that knows about that starts it.
                        case._r9_lease(cfg, parent, next_retry_at="2020-01-01T00:00:00Z")
                        state = runtime_repo.load_runtime_state(cfg)
                        runtime.retry_due_workers(cfg, state, {"providers": {}}, now)
                        self.assertEqual(state["workers"][parent]["status"], "retried")

    def test_r21_finding3_an_attempt_that_goes_on_just_before_the_reservation_is_not_retried(self) -> None:
        for fields in (
            {"status": "started", "delivery_phase": "delivering"},
            {"status": "suspended_approval", "deferred_action": "apr-2"},
            {"next_retry_at": "2099-01-01T00:00:00Z"},
        ):
            with self.subTest(fields=fields):
                case = self._r21_case()
                cfg = case._r20_moved_board("r21-f3")
                with case._r4_delivery() as sent:
                    state, _, parent = case._r5_due_retry(cfg, sent)
                with case._r20_before("open_worker_lease", lambda: case._r9_lease(cfg, parent, **fields)):
                    runtime.retry_due_workers(cfg, state, {"providers": {}}, datetime.now(timezone.utc))
                runtime_repo.save_runtime_state(cfg, state)
                self.assertEqual(list(case._r4_disk_workers()), [parent])
                self.assertEqual({key: case._r4_disk_workers()[parent][key] for key in fields}, fields)
                self.assertEqual(list(case.root.glob("**/*.inbox-*.md")), [])

    def test_r21_finding3_a_successor_does_not_write_beside_an_attempt_that_is_not_over(self) -> None:
        for fields, writes in (
            ({"status": "retry_backoff"}, True), ({"status": "running"}, True), ({"status": "completed"}, True),
            ({"status": "started", "delivery_phase": "delivering"}, False),
            ({"status": "suspended_approval", "deferred_action": "apr-2"}, False),
            ({"status": "waiting_approval", "deferred_action": "apr-2"}, False),
            ({"status": "manual_pending", "mode": "file_inbox"}, False),
        ):
            with self.subTest(fields=fields):
                cfg = self._r20_moved_board(f"r21-f3-{fields}")
                self._r20_two_runs(
                    parent=("workers", {"pid": None, **fields}),
                    child=("workers", {"pid": None, "mode": "file_inbox", "status": "manual_pending", "parent_run_id": "parent"}),
                )
                self.assertEqual(self._r19_writers(cfg, "child"), ["child"] if writes else [])

    def _r21_forget(self, cfg: dict) -> None:
        """So many runs of other cards have ended since that nothing on file names run-a any more."""
        self._r15_evict(cfg, range(200))
        state = runtime_repo.load_runtime_state(cfg)
        state["workers"].update({
            f"h{number}": {"run_id": f"h{number}", "task_id": "OTHER", "status": "completed"} for number in range(2001)
        })
        runtime_repo.save_runtime_state(cfg, state)
        self._r4_reload_and_save(cfg)
        latest = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertIsNone(runtime_repo.recorded_run(latest, "run-a"))
        self.assertFalse(runtime_repo.run_was_dropped(latest, "run-a"))

    def test_r21_finding4_a_forgotten_name_with_traces_is_not_used_again(self) -> None:
        b, reader = "UX5-BONUS", {"AI_NAME": "Codex2", "ORCH_RUN_ID": "run-a"}
        for trace in ("progress", "final", "approval", "pending", "result"):
            for mode in ("inbox", "running"):
                with self.subTest(trace=trace, mode=mode):
                    case = self._r21_case()
                    cfg = case._r20_moved_board("r21-f4")
                    case._r9_lease(cfg, "run-a", b, agent_id="codex2", pid=None)
                    result = {}
                    if trace in ("progress", "final"):
                        case._r5_command(
                            cfg, "progress", [b, "Working"], **reader,
                            **({"WORKER_DELIVERY_FINAL": "1"} if trace == "final" else {}),
                        )
                    elif trace == "result":
                        result = {"metadata": {"result_path": str(case._r18_result())}}
                    else:
                        case._r21_ask(cfg, b, "run-a", "apr-1", "allow" if trace == "approval" else None)
                    case._r9_end_lease(cfg, "run-a")
                    case._r21_forget(cfg)
                    with mock.patch.object(runtime, "build_adapter") as adapter:
                        adapter.return_value.deliver.return_value = DeliveryResult(
                            True, "file_inbox" if mode == "inbox" else "codex", "codex2", "codex2", mode != "inbox",
                            mode == "inbox", run_id="run-a", **result,
                        )
                        with self.assertRaises(runtime_repo.RunAlreadyKnown):
                            case._r4_start(cfg, runtime_repo.load_runtime_state(cfg), case._r4_request(b, "codex2"))
                    (new,) = case._r19_reservations()
                    for _ in range(2):
                        case._r8_refused(cfg, "progress", [b, "Still here"], **reader)
                        case._r5_tick(cfg)
                        self.assertEqual(case._r19_reservations(), [new])
                        self.assertFalse(case._r20_start(cfg)[0])
                    case._r5_command(
                        cfg, "progress", [b, "Over"], AI_NAME="Codex2", ORCH_RUN_ID=new, WORKER_DELIVERY_FINAL="1",
                    )
                    case._r5_tick(cfg)
                    self.assertEqual(case._r19_reservations(), [])
                    ok, run_id, _ = case._r20_start(cfg)
                    self.assertTrue(ok, run_id)

    def test_r21_finding4_a_forgotten_name_without_traces_goes_by_its_reservation(self) -> None:
        """That nothing on file has the name does not say that nobody still reads the inbox of an earlier run."""
        b = "UX5-BONUS"
        cfg = self._r20_moved_board("r21-f4-new")
        self._r9_lease(cfg, "run-a", b, agent_id="codex2", pid=None)
        self._r9_end_lease(cfg, "run-a")
        self._r21_forget(cfg)
        with mock.patch.object(runtime, "build_adapter") as adapter:
            # A process that is done at once leaves its result before its lease is on file.
            adapter.return_value.deliver.side_effect = lambda _request: DeliveryResult(
                True, "codex", "codex2", "codex2", True, False, run_id="run-a", pid=os.getpid(),
                metadata={"result_path": str(self._r18_result())},
            )
            ok, run_id, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(b, "codex2"))
        self.assertEqual((ok, run_id), (True, "run-a"))
        self.assertEqual(self._r19_writers(cfg, "run-a"), [])
        self._r5_command(
            cfg, "progress", [b, "Working"], AI_NAME="Codex2", ORCH_RUN_ID="run-a",
            ORCH_DISPATCH_LEASE_ID=self._r4_disk_workers()["run-a"]["reservation_id"],
        )

    def test_r21_finding4_a_launch_the_state_refused_keeps_its_own_receipts(self) -> None:
        """What a run reports before its launch is on file is no trace of an earlier one."""
        b = "UX5-BONUS"
        for stamped in (False, True):
            with self.subTest(stamped=stamped):
                case = self._r21_case()
                cfg = case._r20_moved_board("r21-f4-own")
                real = runtime_repo.save_runtime_state

                def save(config, state):
                    if "run-new" in state["workers"]:
                        raise OSError("disk full")
                    return real(config, state)

                with mock.patch.object(runtime, "save_runtime_state", side_effect=save), self.assertRaises(OSError):
                    case._r20_inbox_named(cfg, "run-new")
                (lease,) = case._r19_reservations()
                case._r5_command(
                    cfg, "progress", [b, "Over"], AI_NAME="Codex2", ORCH_RUN_ID="run-new", WORKER_DELIVERY_FINAL="1",
                    **({"ORCH_DISPATCH_LEASE_ID": lease} if stamped else {}),
                )
                for _ in range(2):
                    case._r5_tick(cfg)
                self.assertEqual(case._r19_reservations(), [])
                ok, run_id, _ = case._r20_start(cfg)
                self.assertTrue(ok, run_id)

    def test_r21_finding5_the_reader_of_an_earlier_inbox_still_shares_the_name(self) -> None:
        b, reader = "UX5-BONUS", {"AI_NAME": "Codex2", "ORCH_RUN_ID": "run-a"}
        for where in ("on file", "pruned", "evicted"):
            with self.subTest(where=where):
                case = self._r21_case()
                cfg = case._r20_moved_board("r21-f5")
                case._r9_lease(
                    cfg, "run-a", b, agent_id="codex2", pid=None, status="completed", mode="file_inbox", settled_by_run_id="run-a",
                )
                self.assertTrue(case._r19_start_as(cfg, "run-a", pid=None)[0])
                old = case._r4_disk_workers()["run-a"]["reservation_id"]
                case._r8_refused(cfg, "progress", [b, "Still here"], **reader)
                case._r9_lease(cfg, "run-a", status="completed", mode="codex", consumed_result_id="outcome:run-a:0")
                case._r18_leave(cfg, where)
                self.assertTrue(case._r19_start_as(cfg, "run-a", pid=os.getpid())[0])
                new = case._r4_disk_workers()["run-a"]["reservation_id"]
                for _ in range(2):
                    for stamp in ({}, {"ORCH_DISPATCH_LEASE_ID": old}):
                        case._r8_refused(cfg, "progress", [b, "Still here"], **reader, **stamp)
                    case._r5_command(cfg, "progress", [b, "Working"], **reader, ORCH_DISPATCH_LEASE_ID=new)
                    case._r4_reload_and_save(cfg)

    def test_r21_finding6_a_process_id_does_not_settle_an_inbox(self) -> None:
        a = "UX5-ATTRIBUTION"
        for pid in (None, 0, 2**22 + 1):
            for event in (None, "gone"):
                with self.subTest(pid=pid, event=event):
                    case = self._r21_case()
                    cfg = case._r13_inbox_board()
                    ok, run_id, _ = case._r4_start(
                        cfg, runtime_repo.load_runtime_state(cfg), case._r4_request(a, "claude2"),
                    )
                    self.assertTrue(ok, run_id)
                    lease = case._r4_disk_workers()[run_id]
                    self.assertTrue(runtime_repo.persist_worker_lease(
                        cfg, runtime_repo.load_runtime_state(cfg) if event else runtime_repo.default_state(), run_id,
                        {**lease, "pid": pid, "queue_event_id": event},
                    ))
                    for _ in range(2):
                        self.assertFalse(case.transfer(transfer_id="r21-f6").ok)
                        self.assertFalse(case._r4_start(
                            cfg, runtime_repo.load_runtime_state(cfg), case._r4_request(a, "claude2"),
                        )[0])
                        case._r4_reload_and_save(cfg)
                    case._r5_command(cfg, "blocker", [a, "Wait", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
                    case._r5_tick(cfg)
                    res = case.transfer(transfer_id="r21-f6")
                    self.assertTrue(res.ok, res.error)

    def _r21_dropped(self, cfg: dict) -> str:
        """A's run that never named a process, given up after its event was gone."""
        a = "UX5-ATTRIBUTION"
        with mock.patch.object(runtime, "build_adapter") as adapter:
            adapter.return_value.deliver.return_value = DeliveryResult(
                True, "codex", "claude2", "claude2", True, False, run_id="run-dropped",
            )
            ok, run_id, _ = self._r4_start(
                cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(a, "claude2"), queue_event_id="gone",
            )
        self.assertTrue(ok, run_id)
        self._r5_tick(cfg)
        self.assertNotIn(run_id, self._r4_disk_workers())
        return run_id

    def test_r21_finding7_a_dropped_run_can_be_settled_the_way_the_transfer_says(self) -> None:
        a = "UX5-ATTRIBUTION"
        for evicted in (False, True):
            with self.subTest(evicted=evicted):
                case = self._r21_case()
                cfg = case._r13_inbox_board()
                run_id = case._r21_dropped(cfg)
                if evicted:  # As long as nobody settled it, history does not push it out.
                    case._r15_evict(cfg, range(300))
                reader = {"AI_NAME": "Claude2", "ORCH_RUN_ID": run_id}
                for _ in range(2):
                    error = case.transfer(transfer_id="r21-f7").error
                    self.assertIn(f"WORKER_DELIVERY_FINAL=1 ORCH_RUN_ID={run_id} ai-status.sh progress {a}", error)
                    self.assertNotIn("ai-status.sh blocker", error)
                    before = case.read_task(a)
                    for command, args in (
                        ("start", [a, "Again"]), ("progress", [a, "Working"]), ("blocker", [a, "Wait", "Claude"]),
                    ):
                        self.assertIn("WORKER_DELIVERY_FINAL=1", case._r8_refused(cfg, command, args, **reader))
                    self.assertEqual(case.read_task(a), before)
                    case._r5_tick(cfg)
                case._r5_command(cfg, "progress", [a, "Over"], **reader, WORKER_DELIVERY_FINAL="1")
                after = case.read_task(a)
                self.assertEqual(
                    {key: value for key, value in after.items() if key != "worker_outcomes"},
                    {key: value for key, value in before.items() if key != "worker_outcomes"},
                )
                case._r8_refused(cfg, "progress", [a, "Over"], **reader, WORKER_DELIVERY_FINAL="1")
                case._r5_tick(cfg)
                self.assertEqual(case._r20_evidence()[run_id]["settled_by_run_id"], run_id)
                board = case.read_board()
                for task in board["tasks"]:
                    task.pop("worker_outcomes", None)  # Its record says so now, whatever becomes of the receipt.
                case.write_board(board)
                res = case.transfer(transfer_id="r21-f7")
                self.assertTrue(res.ok, res.error)

    def test_r21_finding7_a_dropped_run_does_not_hold_up_the_next_one(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg = self._r13_inbox_board()
        old = self._r21_dropped(cfg)
        ok, run_id, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(a, "claude2"))
        self.assertTrue(ok, run_id)
        self._r5_command(cfg, "progress", [a, "Working"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
        self._r8_refused(cfg, "progress", [a, "Working"], AI_NAME="Claude2", ORCH_RUN_ID=old)
        self._r5_command(cfg, "progress", [a, "Over"], AI_NAME="Claude2", ORCH_RUN_ID=old, WORKER_DELIVERY_FINAL="1")
        self._r5_command(cfg, "progress", [a, "Working"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)

    def test_r21_finding8_a_request_that_brings_two_versions_of_its_card_holds_both(self) -> None:
        c = "UX5-THIRD"
        for first, second, free in (
            (COMMISSIONS_SCOPES, None, False), (COMMISSIONS_SCOPES, ["elsewhere/"], False),
            (["elsewhere/"], COMMISSIONS_SCOPES, False), (["elsewhere/"], ["elsewhere/"], True),
            (["elsewhere/"], ["elsewhere/", "another/"], True),
        ):
            for place in ("worker", "event"):
                with self.subTest(first=first, second=second, place=place):
                    case = self._r21_case()
                    cfg = case._r13_inbox_board()
                    case._r4_third_card(c, "in_progress", ["elsewhere/"])
                    card = case.read_task(c)
                    request = {"task_id": c, "task": {**card, "write_scopes": first}}
                    if second is not None:
                        request["metadata"] = {"task": {**card, "write_scopes": second}}
                    if place == "event":
                        event = {"event_id": "evt-third", "target_agent": "claude", **request}
                        case.event_queue_file.write_text(json.dumps(event) + "\n", encoding="utf-8")
                        self.assertEqual(case.transfer(transfer_id="r21-f8").ok, free)
                        continue
                    worker = case._r19_run("run-a", c, pid=os.getpid(), agent_id="claude")
                    worker["request_snapshot"] = request
                    case._r19_legacy(worker)
                    res = case.transfer(transfer_id="r21-f8")
                    self.assertEqual(res.ok, free, res.error)
                    if not free:  # The same goes for a card that has these scopes already.
                        board = case.read_board()
                        for task in board["tasks"]:
                            if task["id"] == "UX5-ATTRIBUTION":
                                task["write_scopes"] = ATTRIBUTION_OWN_SCOPES
                            elif task["id"] == "UX5-BONUS":
                                task["write_scopes"] = [*BONUS_OWN_SCOPES, *COMMISSIONS_SCOPES]
                        case.write_board(board)
                    ok, reason, _ = case._r20_start(cfg)
                    self.assertEqual(ok, free, reason)

    def test_r21_finding8_only_what_every_version_calls_read_only_is(self) -> None:
        from control_plane.domain.dispatch_policy import task_given_to

        writes, reads = {"id": "C", "write_scopes": ["a/"], "write_scope_version": 1}, {"id": "C", "mutates_canonical": False}
        for one, other in ((writes, reads), (reads, writes)):
            given = task_given_to({"task": one, "metadata": {"task": other}})
            self.assertEqual((given["write_scopes"], given.get("mutates_canonical") is False), (["a/"], False))
        self.assertIs(task_given_to({"task": reads, "metadata": {"task": dict(reads)}})["mutates_canonical"], False)
        given = task_given_to({"task": writes, "metadata": {"task": {**writes, "write_scope_version": 2}}})
        self.assertNotIn(given["write_scope_version"], (1, 2))
        for unknown in ("a/", [], None):  # No check may take that for the paths of the other version.
            for one, other in ((writes, unknown), (unknown, writes)):
                versions = [card if card is writes else {**writes, "write_scopes": card} for card in (one, other)]
                given = task_given_to({"task": versions[0], "metadata": {"task": versions[1]}})
                with self.assertRaises(SystemExit):
                    write_scope_transfer.validate_write_scopes_list(given["write_scopes"], allow_empty=True, context="given")

    # -- Round 22 ----------------------------------------------------------

    def _r22_final(self, cfg: dict, run_id: str, **environ: str) -> None:
        self._r5_command(
            cfg, "progress", ["UX5-BONUS", "Over"], AI_NAME="Codex2", ORCH_RUN_ID=run_id, WORKER_DELIVERY_FINAL="1", **environ,
        )

    # What a copy of a card can say of its scopes without saying where its run may not write.
    R22_UNKNOWN = {"empty": [], "null": None, "missing": ..., "text": "elsewhere/", "unusable": [7]}

    def _r22_brought(self, card: dict, scopes) -> dict:
        copy = {key: value for key, value in card.items() if key != "write_scopes"}
        return copy if scopes is ... else {**copy, "write_scopes": scopes}

    def test_r22_finding1_each_version_of_a_card_has_to_say_what_it_grants(self) -> None:
        c = "UX5-THIRD"
        for place in ("lease", "pruned", "event"):
            for name, unknown in self.R22_UNKNOWN.items():
                for first, second in ((["elsewhere/"], unknown), (unknown, ["elsewhere/"])):
                    with self.subTest(place=place, name=name, first=first):
                        case = self._r21_case()
                        cfg = case._r13_inbox_board()
                        case._r4_third_card(c, "in_progress", ["elsewhere/"])
                        card = case.read_task(c)
                        request = {
                            "task_id": c, "task": case._r22_brought(card, first),
                            "metadata": {"task": case._r22_brought(card, second)},
                        }
                        if place == "event":
                            event = {"event_id": "evt-third", "target_agent": "claude", **request}
                            case.event_queue_file.write_text(json.dumps(event) + "\n", encoding="utf-8")
                        else:
                            worker = {
                                **case._r19_run("run-a", c, pid=os.getpid(), agent_id="claude"), "request_snapshot": request,
                            }
                            state = {"workers": {"run-a": worker}, "pending_handoff_keys": []}
                            if place == "pruned":
                                state["workers"] = {}
                                runtime_repo.record_pruned_worker_evidence(state, "run-a", {**worker, "status": "superseded"})
                            case.write_runtime_state(state)
                        self.assertFalse(case.transfer(transfer_id="r22-f1").ok)

    def test_r22_finding1_nobody_starts_beside_a_run_that_may_write_anywhere(self) -> None:
        c = "UX5-THIRD"
        for place in ("lease", "pruned", "unsettled"):
            for name, unknown in {**self.R22_UNKNOWN, "known": ["elsewhere/"]}.items():
                for first, second in ((["elsewhere/"], unknown), (unknown, ["elsewhere/"])):
                    with self.subTest(place=place, name=name, first=first):
                        case = self._r21_case()
                        cfg = case._r20_moved_board("r22-f1")
                        case._r4_third_card(c, "in_progress", ["elsewhere/"])
                        card = case.read_task(c)
                        worker = case._r19_run("run-a", c, pid=os.getpid(), agent_id="claude")
                        worker["request_snapshot"] = {
                            "task_id": c, "task": case._r22_brought(card, first),
                            "metadata": {"task": case._r22_brought(card, second)},
                        }
                        if place == "unsettled":
                            worker.update(pid=None, mode="file_inbox", status="superseded")
                        state = {"workers": {"run-a": worker}, "pending_handoff_keys": []}
                        if place != "lease":
                            state["workers"] = {}
                            runtime_repo.record_pruned_worker_evidence(state, "run-a", {**worker, "status": "superseded"})
                        case.write_runtime_state(state)
                        ok, reason, _ = case._r20_start(cfg)
                        self.assertEqual(ok, name == "known", reason)
                        if not ok:  # It can start once that run is over.
                            self.assertEqual(reason, {
                                "unsettled": "resource_admission:delivery_unsettled",
                            }.get(place, "resource_admission:unscoped_writer_active"))

    def test_r23_a_version_of_the_card_that_is_no_record_grants_anything(self) -> None:
        """A request that brings its card twice, and one of the two is lost, does not say where its run ends."""
        c = "UX5-THIRD"
        for place in ("lease", "pruned", "unsettled", "event"):
            for lost in (None, {}):
                for side in ("task", "metadata"):
                    with self.subTest(place=place, lost=lost, side=side):
                        case = self._r21_case()
                        cfg = case._r13_inbox_board()
                        case._r4_third_card(c, "in_progress", ["elsewhere/"])
                        card = case.read_task(c)
                        request = {
                            "task_id": c, "task": lost if side == "task" else card,
                            "metadata": {"task": lost if side == "metadata" else card},
                        }
                        if place == "event":
                            event = {"event_id": "evt-third", "target_agent": "claude", **request}
                            case.event_queue_file.write_text(json.dumps(event) + "\n", encoding="utf-8")
                        else:
                            case._r23_other_run(place, c, request)
                        self.assertFalse(case.transfer(transfer_id="r23-lost").ok)
                        if place == "event":
                            continue
                        case = self._r21_case()
                        cfg = case._r20_moved_board("r23-lost")
                        case._r4_third_card(c, "in_progress", ["elsewhere/"])
                        case._r23_other_run(place, c, request)
                        self.assertFalse(case._r20_start(cfg)[0])

    def _r23_other_run(self, place: str, task_id: str, request: dict) -> None:
        """A run of another card that has not ended: tracked, pruned with its process, or an inbox someone may read."""
        worker = {**self._r19_run("run-a", task_id, pid=os.getpid(), agent_id="claude"), "request_snapshot": request}
        state = {"workers": {"run-a": worker}, "pending_handoff_keys": []}
        if place != "lease":
            state["workers"] = {}
            if place == "unsettled":
                worker.update(pid=None, mode="file_inbox")
            runtime_repo.record_pruned_worker_evidence(state, "run-a", {**worker, "status": "superseded"})
        self.write_runtime_state(state)

    def test_r23_pruning_does_not_mend_a_damaged_card(self) -> None:
        c = "UX5-THIRD"
        for damaged in ("text", [1], 7):
            for side in ("task", "metadata"):
                with self.subTest(damaged=damaged, side=side):
                    case = self._r21_case()
                    case._r13_inbox_board()
                    case._r4_third_card(c, "in_progress", ["elsewhere/"])
                    card = case.read_task(c)
                    case._r23_other_run("pruned", c, {
                        "task_id": c, "task": damaged if side == "task" else card,
                        "metadata": {"task": damaged if side == "metadata" else card},
                    })
                    self.assertFalse(case.transfer(transfer_id="r23-damaged").ok)

    def test_r23_a_dispatch_reads_the_other_card_as_a_transfer_does(self) -> None:
        """What the board says of a card counts for its run too, so it has to say where that ends."""
        c = "UX5-THIRD"
        for place in ("lease", "pruned", "unsettled"):
            for name, unknown in {**self.R22_UNKNOWN, "known": ["elsewhere/"]}.items():
                with self.subTest(place=place, name=name):
                    started = []
                    for moved in (False, True):
                        case = self._r21_case()
                        cfg = case._r20_moved_board("r23-board") if moved else case._r13_inbox_board()
                        case._r4_third_card(c, "in_progress", ["elsewhere/"])
                        card = case.read_task(c)
                        board = case.read_board()
                        board["tasks"] = [case._r22_brought(card, unknown) if t["id"] == c else t for t in board["tasks"]]
                        case.write_board(board)
                        case._r23_other_run(place, c, {"task_id": c, "metadata": {"task": card}})
                        started.append(case._r20_start(cfg)[0] if moved else case.transfer(transfer_id="r23-board").ok)
                    self.assertEqual(started, [name == "known"] * 2)

    def test_r22_finding2_a_reader_of_a_forgotten_inbox_does_not_write_for_a_new_run(self) -> None:
        for how in ("receipt evicted", "settled long ago"):
            for launch in ("process", "inbox"):
                with self.subTest(how=how, launch=launch):
                    case = self._r21_case()
                    cfg = case._r20_moved_board("r22-f2")
                    if how == "receipt evicted":
                        self.assertTrue(case._r20_inbox_named(cfg, "run-a")[0])
                        case._r22_final(cfg, "run-a")
                        case._r5_tick(cfg)
                        for _ in range(32):
                            ok, run_id, _ = case._r20_start(cfg)
                            self.assertTrue(ok, run_id)
                            case._r22_final(cfg, run_id)
                            case._r5_tick(cfg)
                        self.assertNotIn("run-a", case.read_task("UX5-BONUS")["worker_outcomes"])
                    else:
                        case._r9_lease(
                            cfg, "run-a", "UX5-BONUS", agent_id="codex2", pid=None, status="completed", mode="file_inbox",
                            settled_by_run_id="run-a",
                        )
                    case._r21_forget(cfg)
                    if launch == "process":
                        ok, run_id, _ = case._r19_start_as(cfg, "run-a", pid=os.getpid())
                    else:
                        for payload in case.root.glob("**/*.run-a.md"):
                            payload.unlink()  # Its reader has read it.
                        ok, run_id, _ = case._r20_inbox_named(cfg, "run-a")
                    self.assertEqual((ok, run_id), (True, "run-a"))
                    new = case._r4_disk_workers()["run-a"]["reservation_id"]
                    for _ in range(2):
                        self.assertEqual(case._r19_writers(cfg, "run-a"), [])
                        case._r5_command(
                            cfg, "progress", ["UX5-BONUS", "Working"], AI_NAME="Codex2", ORCH_RUN_ID="run-a",
                            ORCH_DISPATCH_LEASE_ID=new,
                        )
                        case._r4_reload_and_save(cfg)

    def test_r22_finding2_an_older_release_does_not_say_which_names_it_has_seen(self) -> None:
        for save in (False, True):
            with self.subTest(save=save):
                case = self._r21_case()
                cfg = case._r20_moved_board("r22-f2-older")
                case.write_runtime_state({"workers": {}, "pending_handoff_keys": []})
                document = json.loads(case.state_file.read_text(encoding="utf-8"))
                del document["maintenance"]["ended_runs"]
                case.write_raw_state(document)
                if save:
                    runtime_repo.save_runtime_state(cfg, runtime_repo.default_state())
                    case._r4_reload_and_save(cfg)
                self.assertTrue(case._r19_start_as(cfg, "run-a", pid=os.getpid())[0])
                self.assertEqual(case._r19_writers(cfg, "run-a"), [])
                case._r9_end_lease(cfg, "run-a")
                ok, run_id, _ = case._r20_start(cfg)
                self.assertTrue(ok, run_id)
                self.assertEqual(case._r19_writers(cfg, run_id), [run_id])

    def test_r22_finding2_a_name_made_for_this_launch_is_its_own(self) -> None:
        """Whoever reads an inbox knows nothing but the name in it, also once the list of ended runs is full."""
        cfg = self._r20_moved_board("r22-f2-own")
        self._r21_forget(cfg)
        ok, run_id, _ = self._r20_start(cfg)
        self.assertTrue(ok, run_id)
        self.assertEqual(self._r19_writers(cfg, run_id), [run_id])
        self._r22_final(cfg, run_id)
        self._r5_tick(cfg)
        # One from before the launch was reserved can have been anybody's.
        ok, run_id, _ = self._r20_inbox_named(cfg, "inbox-20200101T000000Z-0123abcd")
        self.assertTrue(ok, run_id)
        self.assertEqual(self._r19_writers(cfg, run_id), [])

    def test_r22_finding3_an_attempt_that_left_the_histories_is_not_retried(self) -> None:
        b, now = "UX5-BONUS", datetime.now(timezone.utc)
        for name in ("loaded", "copy", "plain", "json"):
            for gone in ("evicted", "forgotten"):
                with self.subTest(name=name, gone=gone):
                    case = self._r21_case()
                    cfg = case._r20_moved_board("r22-f3")
                    with case._r4_delivery() as sent:
                        state, late, parent = case._r5_due_retry(cfg, sent)
                        late = case._r20_older_copies(late)[name]
                        self.assertTrue(runtime.retry_due_workers(cfg, state, {"providers": {}}, now))
                        child = state["workers"][parent]["superseded_by_run_id"]
                        case._r5_command(
                            cfg, "progress", [b, "working"], AI_NAME="Codex2", ORCH_RUN_ID=child, ORCH_DISPATCH_AGENT="Codex2",
                        )
                        runtime.poll_workers(cfg, state, {"providers": {}})
                        runtime.reconcile_queue_records(cfg, state)
                        runtime.prune_event_queue(cfg, state)
                        runtime_repo.save_runtime_state(cfg, state)
                    case._r4_reload_and_save(cfg)
                    case._r15_evict(cfg, range(200))
                    if gone == "forgotten":
                        case._r21_forget(cfg)
                    self.assertEqual(
                        runtime_repo.run_was_dropped(runtime_repo.load_runtime_state(cfg), parent), gone == "evicted",
                    )
                    for _ in range(2):
                        runtime.retry_due_workers(cfg, late, {"providers": {}}, now)
                        runtime_repo.save_runtime_state(cfg, late)
                        self.assertEqual(case._r4_disk_holders(), [])
                        self.assertEqual(list(case.root.glob("**/*.inbox-*.md")), [])

    def test_r22_finding3_the_first_retry_of_an_attempt_in_memory_is_made(self) -> None:
        cfg = self._r20_moved_board("r22-f3-memory")
        with self._r4_delivery() as sent:
            _, late, parent = self._r5_due_retry(cfg, sent)
            late = json.loads(json.dumps(late))
            self.write_runtime_state({"workers": {}, "pending_handoff_keys": []})  # Nobody has saved anything of it.
            self.assertTrue(runtime.retry_due_workers(cfg, late, {"providers": {}}, datetime.now(timezone.utc)))
            self.assertEqual((late["workers"][parent]["status"], len(sent)), ("retried", 2))

    def test_r22_finding4_an_attempt_with_an_open_request_is_not_retried(self) -> None:
        b, a = "UX5-BONUS", "UX5-ATTRIBUTION"
        for when in ("before the tick", "before the reservation"):
            for asked, retried in (("own", False), ("card only", False), ("nobody's", False), ("other", True), ("other run", True)):
                with self.subTest(when=when, asked=asked):
                    case = self._r21_case()
                    cfg = case._r20_moved_board("r22-f4")
                    with case._r4_delivery() as sent:
                        _, late, parent = case._r5_due_retry(cfg, sent)

                    def ask() -> None:
                        case._r21_ask(cfg, *{
                            "own": (b, parent), "card only": (b, None), "nobody's": (None, None),
                            "other": (a, None), "other run": (a, "run-other"),
                        }[asked], "apr-2")

                    if when == "before the tick":
                        ask()
                        case._r5_tick(cfg, late)
                    else:
                        with case._r20_before("open_worker_lease", ask):
                            case._r5_tick(cfg, late)
                    children = [run_id for run_id in case._r4_disk_workers() if run_id != parent]
                    self.assertEqual(len(children), int(retried))
                    self.assertEqual(len(list(case.root.glob("**/*.inbox-*.md"))), int(retried))
                    if asked != "own":
                        continue
                    for _ in range(3):  # What was asked for decides about the attempt, as it does while no retry is due.
                        case._r5_tick(cfg)
                        self.assertEqual(list(case.root.glob("**/*.inbox-*.md")), [])
                    approvals = json.loads(case.approval_file.read_text(encoding="utf-8"))
                    self.assertEqual(approvals["pending"], [])
                    self.assertEqual([item["decision"] for item in approvals["history"]], ["deny"])

    def test_r22_finding4_requests_and_retries_take_turns(self) -> None:
        import fcntl

        cfg = self._r20_moved_board("r22-f4-lock")
        with self._r4_delivery() as sent:
            _, late, _ = self._r5_due_retry(cfg, sent)
        lock, real, seen = self.approval_file.with_suffix(".lock"), runtime_repo._lease_is_known, []

        def written(*args, **kwargs):
            with lock.open("a+") as handle:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    seen.append("free")
                except BlockingIOError:
                    seen.append("held")
            return real(*args, **kwargs)

        with mock.patch.object(runtime_repo, "_lease_is_known", side_effect=written):
            runtime.retry_due_workers(cfg, late, {"providers": {}}, datetime.now(timezone.utc))
        self.assertEqual(seen[0], "held")

    def test_r22_finding5_a_run_whose_end_is_unknown_is_kept_however_little_is_known(self) -> None:
        a = "UX5-ATTRIBUTION"
        for snapshot in (False, True):
            for how in ("tick", "from scratch", "reload"):
                with self.subTest(snapshot=snapshot, how=how):
                    case = self._r21_case()
                    cfg = case._r13_inbox_board()
                    worker = case._r19_run("run-a", a, pid=None, agent_id="claude2", mode="codex", queue_event_id="gone")
                    if not snapshot:
                        del worker["request_snapshot"]
                    case._r19_legacy(worker)
                    self.assertFalse(case.transfer(transfer_id="r22-f5").ok)
                    if how == "tick":
                        case._r5_tick(cfg)
                    elif how == "from scratch":
                        runtime_repo.save_runtime_state(cfg, runtime_repo.default_state())
                    for _ in range(2):
                        case._r5_tick(cfg)
                        case._r15_evict(cfg, range(300))
                        self.assertFalse(case.transfer(transfer_id="r22-f5").ok)
                    self.assertIn("run-a", case._r20_evidence())
                    case._r5_command(
                        cfg, "progress", [a, "Over"], AI_NAME="Claude2", ORCH_RUN_ID="run-a", WORKER_DELIVERY_FINAL="1",
                    )
                    case._r5_tick(cfg)
                    res = case.transfer(transfer_id="r22-f5")
                    self.assertTrue(res.ok, res.error)

    def test_r22_finding5_a_run_given_up_for_the_next_one_still_owes_its_end(self) -> None:
        a = "UX5-ATTRIBUTION"
        for name in ("empty", "loaded"):
            with self.subTest(name=name):
                case = self._r21_case()
                cfg = case._r13_inbox_board()
                case._r19_legacy(
                    case._r19_run("run-a", a, pid=None, agent_id="claude2", mode="codex", queue_event_id="gone"),
                )
                state = runtime_repo.default_state() if name == "empty" else case._r5_tick(cfg)
                ok, run_id, _ = case._r4_start(cfg, state, case._r4_request(a, "claude2"))
                self.assertTrue(ok, run_id)
                case._r8_refused(cfg, "progress", [a, "Working"], AI_NAME="Claude2", ORCH_RUN_ID="run-a")
                case._r5_command(cfg, "blocker", [a, "Wait", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
                for _ in range(2):
                    case._r5_tick(cfg)
                    case._r4_reload_and_save(cfg)
                    case._r15_evict(cfg, range(300))
                    self.assertFalse(case.transfer(transfer_id="r22-f5").ok)
                case._r5_command(
                    cfg, "progress", [a, "Over"], AI_NAME="Claude2", ORCH_RUN_ID="run-a", WORKER_DELIVERY_FINAL="1",
                )
                case._r5_tick(cfg)
                res = case.transfer(transfer_id="r22-f5")
                self.assertTrue(res.ok, res.error)

    def test_r22_finding6_an_inbox_without_its_mode_is_still_one(self) -> None:
        a = "UX5-ATTRIBUTION"
        for pid in (None, 0, 2**22 + 1):
            for how in ("save", "tick", "from scratch"):
                with self.subTest(pid=pid, how=how):
                    case = self._r21_case()
                    cfg = case._r13_inbox_board()
                    ok, run_id, _ = case._r4_start(
                        cfg, runtime_repo.load_runtime_state(cfg), case._r4_request(a, "claude2"),
                    )
                    self.assertTrue(ok, run_id)
                    lease = case._r4_disk_workers()[run_id]
                    del lease["mode"]
                    self.assertTrue(runtime_repo.persist_worker_lease(
                        cfg, runtime_repo.default_state(), run_id, {**lease, "pid": pid},
                    ))
                    for _ in range(2):
                        if how == "tick":
                            case._r5_tick(cfg)
                        elif how == "from scratch":
                            runtime_repo.save_runtime_state(cfg, runtime_repo.default_state())
                        case._r4_reload_and_save(cfg)
                        self.assertFalse(case.transfer(transfer_id="r22-f6").ok)
                    case._r5_command(cfg, "blocker", [a, "Wait", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
                    case._r5_tick(cfg)
                    res = case.transfer(transfer_id="r22-f6")
                    self.assertTrue(res.ok, res.error)

    def test_r22_finding6_a_process_id_does_not_open_a_settled_inbox_again(self) -> None:
        for field in ("pid", "stopped_pid"):
            for mode in (True, False):
                with self.subTest(field=field, mode=mode):
                    case = self._r21_case()
                    cfg = case._r20_moved_board("r22-f6")
                    ok, run_id, _ = case._r20_start(cfg)
                    self.assertTrue(ok, run_id)
                    lease = case._r4_disk_workers()[run_id]
                    if not mode:
                        del lease["mode"]
                    self.assertTrue(runtime_repo.persist_worker_lease(
                        cfg, runtime_repo.load_runtime_state(cfg), run_id, {**lease, field: os.getpid()},
                    ))
                    self.assertEqual(case._r19_writers(cfg, run_id), [run_id])
                    case._r22_final(cfg, run_id)
                    for _ in range(2):
                        self.assertEqual(case._r19_writers(cfg, run_id), [])
                        self.assertIs(case.read_task("UX5-BONUS")["worker_outcomes"][run_id]["final"], True)
                        case._r5_tick(cfg)

    def test_r22_finding6_a_process_goes_on_after_its_report(self) -> None:
        cfg = self._r20_moved_board("r22-f6-process")
        self.assertTrue(self._r19_start_as(cfg, "run-a", pid=os.getpid())[0])
        self._r22_final(cfg, "run-a")
        self.assertEqual(self._r19_writers(cfg, "run-a"), ["run-a"])
        self.assertFalse(self._r20_start(cfg)[0])

    # What a run can be on file as, and what that means: whether a transfer may take the scopes from its card,
    # whether the next run of the card may start, and whether the run itself may still write to the board.
    # At any time at most one of the last two holds.
    R23_LIFECYCLE = {
        "process running": ({"status": "running", "pid": os.getpid()}, (False, False, True)),
        "process gone, nothing reported": ({"status": "running", "pid": 2**22 + 1}, (False, False, True)),
        "never named a process": ({"status": "running", "pid": None}, (False, False, True)),
        "being delivered": ({"status": "started", "pid": None, "delivery_phase": "delivering"}, (False, False, True)),
        "inbox": ({"status": "manual_pending", "pid": None, "mode": "file_inbox"}, (False, False, True)),
        "inbox with a PID": ({"status": "manual_pending", "pid": 2**22 + 1, "mode": "file_inbox"}, (False, False, True)),
        "inbox called off": ({"status": "superseded", "pid": None, "mode": "file_inbox"}, (False, False, True)),
        "waits for a decision": ({"status": "suspended_approval", "pid": None}, (False, False, True)),
        "waits for its retry": (
            {"status": "retry_backoff", "pid": None, "retry_count": 1, "next_retry_at": "2099-01-01T00:00:00Z"},
            (False, False, True),
        ),
        "given up, end unknown": ({"status": "superseded", "pid": None, "given_up": True}, (False, True, False)),
        "reported on the way, end unknown": (
            {"status": "completed", "pid": None, "consumed_result_id": "outcome:run-a:0", "given_up": True}, (False, True, False),
        ),
        "ended, process left": ({"status": "interrupted", "pid": None, "stopped_pid": os.getpid()}, (False, False, True)),
        "ended, taken over": (
            {"status": "completed", "pid": None, "consumed_result_id": "outcome:run-a:0"}, (True, True, False),
        ),
        "inbox settled": (
            {"status": "completed", "pid": None, "mode": "file_inbox", "settled_by_run_id": "run-a"}, (True, True, False),
        ),
    }

    def test_r23_the_life_of_a_run_reads_the_same_everywhere(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        for name, (fields, expected) in self.R23_LIFECYCLE.items():
            for how in ("as it is", "reload", "plain", "json", "from scratch", "forgotten"):
                with self.subTest(name=name, how=how):
                    found = []
                    for asked in ("transfer", "start", "write"):
                        case = self._r21_case()
                        cfg = case._r13_inbox_board() if asked == "transfer" else case._r20_moved_board("r23-life")
                        card, seat = (a, "claude2") if asked == "transfer" else (b, "codex2")
                        case._r19_legacy(case._r19_run("run-a", card, **{"agent_id": seat, "mode": "codex", **fields}))
                        if how in ("reload", "plain", "json"):
                            older = case._r14_copies(runtime_repo.load_runtime_state(cfg)).get(how)
                            case._r4_reload_and_save(cfg)
                            if older is not None:
                                runtime_repo.save_runtime_state(cfg, older)
                        elif how == "from scratch":
                            runtime_repo.save_runtime_state(cfg, runtime_repo.default_state())
                        elif how == "forgotten":
                            case._r15_evict(cfg, range(200))
                        found.append(
                            case.transfer(transfer_id="r23-life").ok if asked == "transfer" else
                            case._r20_start(cfg)[0] if asked == "start" else bool(case._r19_writers(cfg, "run-a"))
                        )
                    self.assertEqual(tuple(found), expected)

    def test_r23_a_run_that_never_named_a_process_owes_its_end_however_it_was_ended(self) -> None:
        """No exit was seen, whatever the supervisor calls it afterwards."""
        a = "UX5-ATTRIBUTION"
        for status in ("running", "stalled"):
            for pid in (None, 0):
                for how in ("poll", "shutdown"):
                    with self.subTest(status=status, pid=pid, how=how):
                        case = self._r21_case()
                        cfg = case._r13_inbox_board()
                        case._r19_legacy(case._r19_run("run-a", a, status=status, pid=pid, agent_id="claude2", mode="codex"))
                        if how == "shutdown":
                            runtime.mark_supervisor_stopped(cfg, reason="test", terminate_workers=False)
                        for _ in range(2):
                            case._r5_tick(cfg)
                            self.assertFalse(case.transfer(transfer_id="r23-end").ok)
                        case._r15_evict(cfg, range(300))
                        self.assertFalse(case.transfer(transfer_id="r23-end").ok)
                        owner = case.read_task(a)["owner"]
                        case._r5_command(
                            cfg, "progress", [a, "Over"], AI_NAME=owner, ORCH_RUN_ID="run-a", WORKER_DELIVERY_FINAL="1",
                        )
                        case._r5_tick(cfg)
                        res = case.transfer(transfer_id="r23-end")
                        self.assertTrue(res.ok, res.error)

    def test_r23_a_process_whose_exit_was_seen_owes_nothing(self) -> None:
        cfg = self._r13_inbox_board()
        self._r19_legacy(self._r19_run("run-a", "UX5-ATTRIBUTION", pid=2**22 + 1, agent_id="claude2", mode="codex"))
        self._r5_tick(cfg)
        res = self.transfer(transfer_id="r23-exit")
        self.assertTrue(res.ok, res.error)

    # -- Round 24 ----------------------------------------------------------

    def _r24_open_board(self, moved: bool, *cards) -> dict:
        """A board with these other cards, before or after the scopes moved to B."""
        cfg = self._r20_moved_board("r24-moved") if moved else self._r13_inbox_board()
        for card, scopes in cards:
            self._r4_third_card(card, "in_progress", scopes)
        return cfg

    def test_r24_finding1_the_only_version_of_a_card_can_be_lost_too(self) -> None:
        """A request that has a place for its card and nothing in it does not say where its run ends."""
        c = "UX5-THIRD"
        card = {"id": c, "write_scopes": ["elsewhere/"]}
        for name, request, free in (
            ("null", {"metadata": {"task": None}}, False), ("empty", {"metadata": {"task": {}}}, False),
            ("text", {"metadata": {"task": "text"}}, False), ("list", {"metadata": {"task": [1]}}, False),
            ("null on top", {"task": None}, False), ("both null", {"task": None, "metadata": {"task": None}}, False),
            ("no metadata", {"metadata": None}, False), ("no request", None, False),
            ("known", {"metadata": {"task": card}}, True), ("known on top", {"task": card}, "event"),
        ):
            for place in ("lease", "pruned", "unsettled", "event"):
                if place == "event" and request is None:
                    continue
                with self.subTest(name=name, place=place):
                    started = []
                    for moved in (False, True):
                        case = self._r21_case()
                        cfg = case._r24_open_board(moved, (c, ["elsewhere/"]))
                        if place == "event":
                            event = {"event_id": "evt-third", "target_agent": "claude", "task_id": c, **request}
                            case.event_queue_file.write_text(json.dumps(event) + "\n", encoding="utf-8")
                        else:
                            case._r23_other_run(place, c, request if request is None else {"task_id": c, **request})
                        if not moved:
                            started.append(case.transfer(transfer_id="r24-lost").ok)
                        elif place != "event":  # One that waits in the queue has yet to pass the same checks.
                            try:
                                started.append(case._r20_start(cfg)[0])
                            except runtime_repo.RuntimeStateLost:  # Nobody acts on a state with such a record.
                                started.append(False)
                    # A delivery hands over the card in the metadata alone; whoever works never saw what stands beside that.
                    self.assertEqual(set(started), {free in (True, place)})

    def test_r24_finding1_who_writes_nothing_needs_no_version_of_the_card(self) -> None:
        for role, request in (
            ("chair", {"task_id": None, "metadata": {"control_role": "chair", "mode": "coordination", "task": None}}),
            ("worker", {"task_id": "UX5-THIRD", "reason": "review_ready_dispatch",
                        "metadata": {"dispatch_role": "reviewer", "task": None}}),
        ):
            with self.subTest(role=role):
                started = []
                for moved in (False, True):
                    case = self._r21_case()
                    cfg = case._r24_open_board(moved, ("UX5-THIRD", ["elsewhere/"]))
                    worker = {**case._r19_run("run-a", "UX5-THIRD", pid=os.getpid(), role=role), "request_snapshot": request}
                    worker["task_id"] = request["task_id"]
                    case._r19_legacy(worker)
                    started.append(case._r20_start(cfg)[0] if moved else case.transfer(transfer_id="r24-reads").ok)
                self.assertEqual(started, [True, True])

    def test_r24_finding2_a_card_whose_scopes_cannot_be_read_is_not_dispatched(self) -> None:
        """Whoever lands the work takes scopes that are no list for none, and then any path will do."""
        b, c = "UX5-BONUS", "UX5-THIRD"
        for name, scopes in {
            "text": "bad", "a record": {"scope": "some"}, "number": 7, "true": True, "partly": ["elsewhere/", 7],
            "blank": [" "], "empty": [], "null": None, "known": ["elsewhere/"],
        }.items():
            with self.subTest(name=name):
                case = self._r21_case()
                cfg = case._r20_moved_board("r24-kind")
                ok, run_id, _ = case._r20_start(cfg)
                self.assertTrue(ok, run_id)
                case._r4_third_card(c, "in_progress", scopes)
                for _ in range(2):
                    case._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
                runs = {**case._r20_evidence(), **case._r4_disk_workers()}
                self.assertEqual(sorted(lease["task_id"] for lease in runs.values() if lease["task_id"] in (b, c)),
                                 [b, c] if name == "known" else [b])
                self.assertEqual(sum(c in path.read_text(encoding="utf-8") for path in case.root.glob("**/*.inbox-*.md")),
                                 int(name == "known"))
                self.assertEqual(case._r19_writers(cfg, run_id), [run_id])

    def test_r24_finding2_the_scopes_can_turn_unreadable_before_the_reservation(self) -> None:
        c = "UX5-THIRD"
        for scopes in ("bad", {"scope": "some"}, ["elsewhere/"]):
            for queued in (False, True):  # Whether the request already brings what the card says now.
                with self.subTest(scopes=scopes, queued=queued):
                    case = self._r21_case()
                    cfg = case._r24_open_board(True, (c, scopes if queued else ["elsewhere/"]))

                    def turn(case=case, scopes=scopes) -> None:
                        board = case.read_board()
                        next(task for task in board["tasks"] if task["id"] == c)["write_scopes"] = scopes
                        case.write_board(board)

                    with case._r20_before("ensure_execution_workspace", turn):
                        ok, _, _ = case._r4_start(cfg, runtime_repo.load_runtime_state(cfg), runtime.DeliveryRequest(
                            agent_id="claude", provider="claude", delivery_mode="codex", message="Start", task_id=c,
                            reason="owned_ready_dispatch", metadata={"mode": "execution", "task": case.read_task(c)},
                        ))
                    self.assertEqual(ok, scopes == ["elsewhere/"])

    def test_r24_finding2_who_only_reads_does_not_need_scopes(self) -> None:
        """A review goes on whatever the scopes of its card, and has no branch on which anything could land."""
        c = "UX5-THIRD"
        for scopes in ("bad", {"scope": "some"}, [7], ["elsewhere/"]):
            for how in ("read-only card", "review"):
                with self.subTest(scopes=scopes, how=how):
                    case = self._r21_case()
                    extra = {"mutates_canonical": False} if how == "read-only card" else {
                        "candidate_sha": "a" * 40, "candidate_generation": "g1", "candidate_branch": "claude/ux5-third",
                    }
                    cfg = case._r24_open_board(True)
                    case._r4_third_card(c, "in_progress" if how == "read-only card" else "review", scopes, **extra)
                    asked, seat = [], "claude" if how == "read-only card" else "codex"

                    def deliver(request, asked=asked):
                        asked.append(dict(request.metadata))
                        return DeliveryResult(True, "codex", seat, seat, True, False, run_id="run-c", pid=os.getpid())

                    request = runtime.DeliveryRequest(
                        agent_id=seat, provider=seat, delivery_mode="codex", message="Start", task_id=c,
                        reason="owned_in_progress_dispatch" if how == "read-only card" else "review_ready_dispatch",
                        metadata={"mode": "execution", "task": case.read_task(c)},
                    )
                    with case._r4_delivery(deliver=deliver):
                        ok, reason, _ = case._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
                    self.assertTrue(ok, reason)
                    self.assertNotIn("task_branch", asked[0])

    def _r24_without_pid(self, cfg: dict, run_id: str = "run-a", pid: int | None = None, **result) -> str:
        """A's run, started by an adapter that reported no process; returns its reservation."""
        with mock.patch.object(runtime, "build_adapter") as adapter:
            adapter.return_value.deliver.return_value = DeliveryResult(
                True, "codex", "codex", "claude2", True, False, run_id=run_id, pid=pid, **result,
            )
            ok, outcome, _ = self._r4_start(
                cfg, runtime_repo.load_runtime_state(cfg), self._r4_request("UX5-ATTRIBUTION", "claude2"),
            )
        self.assertEqual((ok, outcome), (True, run_id))
        return self._r4_disk_workers()[run_id]["reservation_id"]

    def test_r24_finding3_a_report_on_the_way_does_not_end_a_run_nobody_saw_end(self) -> None:
        a = "UX5-ATTRIBUTION"
        for stamped in (True, False):
            for final in (False, True):
                for how in ("tick", "stop"):
                    with self.subTest(stamped=stamped, final=final, how=how):
                        case = self._r21_case()
                        cfg = case._r13_inbox_board()
                        lease = case._r24_without_pid(cfg)
                        reader = {
                            "AI_NAME": "Claude2", "ORCH_RUN_ID": "run-a", **({"ORCH_DISPATCH_LEASE_ID": lease} if stamped else {}),
                        }
                        case._r5_command(
                            cfg, "progress", [a, "Working"], **reader, **({"WORKER_DELIVERY_FINAL": "1"} if final else {}),
                        )
                        case._r5_command(cfg, "blocker", [a, "Other", "Claude"], AI_NAME="Claude2")
                        self.assertEqual(case.transfer(transfer_id="r24-way").ok, False)
                        if how == "stop":
                            runtime.mark_supervisor_stopped(cfg, reason="test", terminate_workers=False)
                        for _ in range(2):
                            case._r5_tick(cfg)
                            self.assertEqual(runtime_repo.delivery_receipt(
                                "run-a", case._r20_evidence().get("run-a") or case._r4_disk_workers().get("run-a") or {
                                    "run_id": "run-a"}, case.read_task(a),
                            ) is not None, final)
                            if not final:
                                self.assertFalse(case.transfer(transfer_id="r24-way").ok)
                                case._r15_evict(cfg, range(300))
                        if not final:
                            case._r5_command(cfg, "progress", [a, "Over"], **reader, WORKER_DELIVERY_FINAL="1")
                            case._r5_tick(cfg)
                        res = case.transfer(transfer_id="r24-way")
                        self.assertTrue(res.ok, res.error)

    def test_r24_finding3_what_shows_an_exit_ends_a_run(self) -> None:
        """A process that is gone, or the result file a process leaves when it is done, also after a report on the way."""
        a = "UX5-ATTRIBUTION"
        for shown in ("process", "result"):
            with self.subTest(shown=shown):
                case = self._r21_case()
                cfg = case._r13_inbox_board()
                result = case.root / "result.json"
                case._r24_without_pid(
                    cfg, pid=2**22 + 1 if shown == "process" else None,
                    **({"metadata": {"result_path": str(result)}} if shown == "result" else {}),
                )
                if shown == "result":
                    result.write_text(json.dumps({
                        "outcome": "progress", "summary": "Done for now", "task_status_written": None, "blocker": None,
                        "verification": None,
                    }), encoding="utf-8")
                case._r5_command(cfg, "progress", [a, "Working"], AI_NAME="Claude2", ORCH_RUN_ID="run-a")
                case._r5_command(cfg, "blocker", [a, "Other", "Claude"], AI_NAME="Claude2")
                case._r5_tick(cfg)
                res = case.transfer(transfer_id="r24-shown")
                self.assertTrue(res.ok, res.error)

    def test_r24_finding3_every_open_run_without_a_process_owes_its_end(self) -> None:
        """Whatever it was waiting for, nobody saw it stop, so the supervisor calling it over says nothing."""
        a = "UX5-ATTRIBUTION"
        for status, how in itertools.product(
            ("started", "running", "stalled", "waiting_approval", "suspended_approval", "retry_backoff", "fallback"),
            ("tick", "stop", "from scratch", "event gone"),
        ):
            with self.subTest(status=status, how=how):
                case = self._r21_case()
                cfg = case._r13_inbox_board()
                case._r19_legacy(case._r19_run(
                    "run-a", a, agent_id="claude2", mode="codex", pid=None, status=status,
                    **({"queue_event_id": "gone"} if how == "event gone" else {}),
                ))
                self.assertFalse(case.transfer(transfer_id="r24-owed").ok)
                if how == "stop":
                    runtime.mark_supervisor_stopped(cfg, reason="test", terminate_workers=False)
                elif how == "from scratch":
                    runtime_repo.save_runtime_state(cfg, runtime_repo.default_state())
                for _ in range(2):
                    case._r5_tick(cfg)
                    self.assertFalse(case.transfer(transfer_id="r24-owed").ok)
                case._r5_command(
                    cfg, "progress", [a, "Over"], AI_NAME=case.read_task(a)["owner"], ORCH_RUN_ID="run-a",
                    WORKER_DELIVERY_FINAL="1",
                )
                case._r5_tick(cfg)
                lease = case._r4_disk_workers().get("run-a")
                if status == "retry_backoff":
                    # Its end is taken as it is reported; no retry has to come first.
                    self.assertIn((lease or {}).get("status"), {None, *runtime_repo.TERMINAL_WORKER_STATUSES})
                if lease is None or lease["status"] in runtime_repo.TERMINAL_WORKER_STATUSES:
                    if case.read_task(a)["status"] == "in_progress":
                        # The run still had its lease, so its report took the card up. That is for the card to undo.
                        self.assertIn("in status 'in_progress'", case.transfer(transfer_id="r24-owed").error)
                        board = case.read_board()
                        next(task for task in board["tasks"] if task["id"] == a)["status"] = "backlog"
                        case.write_board(board)
                    res = case.transfer(transfer_id="r24-owed")
                    self.assertTrue(res.ok, res.error)

    def test_r24_finding3_a_denial_does_not_end_what_nobody_saw_end(self) -> None:
        """A run that asks for something has not stopped because the supervisor cannot see it."""
        a = "UX5-ATTRIBUTION"
        for pid in (None, 2**22 + 1):
            for session in (None, "session-1"):
                with self.subTest(pid=pid, session=session):
                    case = self._r21_case()
                    cfg = case._r13_inbox_board()
                    case._r24_without_pid(cfg, pid=pid, session_id=session)
                    case._r21_ask(cfg, a, "run-a", "apr-1")
                    case._r5_tick(cfg)
                    if session:
                        self.assertEqual(case._r4_disk_workers()["run-a"]["status"], "suspended_approval")
                        from approval_queue import resolve_approval
                        resolve_approval(cfg, "apr-1", decision="deny")
                    for _ in range(2):
                        case._r5_tick(cfg)
                        self.assertEqual(case.transfer(transfer_id="r24-deny").ok, pid is not None)
                        if pid is not None:
                            break
                    if pid is None:
                        case._r5_command(
                            cfg, "progress", [a, "Over"], AI_NAME=case.read_task(a)["owner"], ORCH_RUN_ID="run-a",
                            WORKER_DELIVERY_FINAL="1",
                        )
                        case._r5_tick(cfg)
                        res = case.transfer(transfer_id="r24-deny")
                        self.assertTrue(res.ok, res.error)

    def test_r24_finding3_a_retry_does_not_end_what_nobody_saw_end(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg = self._r13_inbox_board()
        self._r24_without_pid(cfg)
        self._r9_lease(cfg, "run-a", status="retry_backoff", next_retry_at="2020-01-01T00:00:00Z", retry_count=1)
        self._r5_tick(cfg)
        self.assertNotIn("run-a", [run for run, lease in self._r4_disk_workers().items() if lease["status"] == "retry_backoff"])
        for run_id, lease in self._r4_disk_workers().items():
            if run_id != "run-a" and lease["status"] not in runtime_repo.TERMINAL_WORKER_STATUSES:
                self._r5_command(cfg, "blocker", [a, "Wait", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=run_id)
        for _ in range(2):
            self._r5_tick(cfg)
            self.assertFalse(self.transfer(transfer_id="r24-retry").ok)
        self._r5_command(cfg, "progress", [a, "Over"], AI_NAME="Claude2", ORCH_RUN_ID="run-a", WORKER_DELIVERY_FINAL="1")
        self._r5_tick(cfg)
        res = self.transfer(transfer_id="r24-retry")
        self.assertTrue(res.ok, res.error)

    def _r24_refused_launch(self, cfg: dict, run_id: str) -> str:
        """An inbox launch of B under this name whose lease the state file refused; returns its reservation."""
        real = runtime_repo.save_runtime_state

        def save(config, state):
            if run_id in state["workers"]:
                raise OSError("disk full")
            return real(config, state)

        for payload in self.root.glob(f"**/*.{run_id}.md"):
            payload.unlink()
        with mock.patch.object(runtime, "save_runtime_state", side_effect=save), self.assertRaises(OSError):
            self._r20_inbox_named(cfg, run_id)
        (lease,) = self._r19_reservations()
        return lease

    def test_r24_finding4_the_reader_of_a_forgotten_inbox_does_not_speak_for_a_launch_the_state_refused(self) -> None:
        b, reader = "UX5-BONUS", {"AI_NAME": "Codex2", "ORCH_RUN_ID": "run-a"}
        for record in ("whole", "without the mark"):
            for ticks in (0, 1):
                with self.subTest(record=record, ticks=ticks):
                    case = self._r21_case()
                    cfg = case._r20_moved_board("r24-refused")
                    case._r9_lease(
                        cfg, "run-a", b, agent_id="codex2", pid=None, status="completed", mode="file_inbox",
                        settled_by_run_id="run-a",
                    )
                    case._r21_forget(cfg)
                    lease = case._r24_refused_launch(cfg, "run-a")
                    if record != "whole":  # As if reading the state had failed before anyone looked at the name.
                        path = runtime_repo.launch_record_path(case.state_file, lease)
                        kept = json.loads(path.read_text(encoding="utf-8"))
                        kept.pop("name_used_before", None)
                        path.write_text(json.dumps(kept), encoding="utf-8")
                    for _ in range(ticks):
                        case._r5_tick(cfg)
                    case._r8_refused(cfg, "progress", [b, "Still here"], **reader)
                    case._r8_refused(cfg, "progress", [b, "Over"], **reader, WORKER_DELIVERY_FINAL="1")
                    for _ in range(2):
                        self.assertFalse(case._r20_start(cfg)[0])
                        case._r5_tick(cfg)
                    case._r5_command(cfg, "progress", [b, "Working"], **reader, ORCH_DISPATCH_LEASE_ID=lease)
                    case._r5_tick(cfg)
                    self.assertFalse(case._r20_start(cfg)[0])
                    case._r5_command(
                        cfg, "progress", [b, "Over"], **reader, ORCH_DISPATCH_LEASE_ID=lease, WORKER_DELIVERY_FINAL="1",
                    )
                    case._r5_tick(cfg)
                    ok, reason, _ = case._r20_start(cfg)
                    self.assertTrue(ok, reason)

    def test_r24_finding4_the_new_lease_can_report_before_the_state_takes_it(self) -> None:
        b = "UX5-BONUS"
        cfg = self._r20_moved_board("r24-own")
        self._r9_lease(
            cfg, "run-a", b, agent_id="codex2", pid=None, status="completed", mode="file_inbox", settled_by_run_id="run-a",
        )
        self._r21_forget(cfg)
        lease = self._r24_refused_launch(cfg, "run-a")
        self._r22_final(cfg, "run-a", ORCH_DISPATCH_LEASE_ID=lease)
        self._r5_tick(cfg)
        self.assertEqual(self._r19_reservations(), [])
        ok, reason, _ = self._r20_start(cfg)
        self.assertTrue(ok, reason)

    def _r24_reuse(self, cfg: dict, name: str) -> tuple[bool, str | None, str]:
        """Start A with the inbox and this run name; returns whether it is on file, and its reservation."""
        a = "UX5-ATTRIBUTION"
        before, seat = set(self._r4_disk_workers()), self.read_task(a)["owner"].lower()
        cfg["agents"][seat]["adapter"] = "file_inbox"
        with mock.patch("adapters.file_inbox.new_runtime_id", return_value=name):
            try:
                ok, run_id, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(a, seat))
            except runtime_repo.RunAlreadyKnown:
                ok, run_id = False, None
        (new,) = set(self._r4_disk_workers()) - before
        return ok, run_id, self._r4_disk_workers()[new].get("reservation_id") or new

    def _r24_record(self, run_id: str) -> dict:
        return runtime_repo.recorded_run(json.loads(self.state_file.read_text(encoding="utf-8")), run_id)

    def test_r24_finding5_a_name_whose_run_owes_its_end_is_not_used_again(self) -> None:
        a = "UX5-ATTRIBUTION"
        for name in ("run-a", "run-b"):
            for stamped in (True, False):
                with self.subTest(name=name, stamped=stamped):
                    case = self._r21_case()
                    cfg = case._r13_inbox_board()
                    case._r19_legacy(case._r19_run("run-a", a, pid=None, agent_id="claude2", mode="codex"))
                    case._r5_tick(cfg)
                    self.assertTrue(case._r24_record("run-a")["given_up"])
                    self.assertFalse(case.transfer(transfer_id="r24-name").ok)
                    ok, _, lease = case._r24_reuse(cfg, name)
                    self.assertEqual(ok, name == "run-b")
                    self.assertTrue(case._r24_record("run-a")["given_up"])
                    # Two runs of one name would leave their reports in one place, so the new one goes by its reservation.
                    new = {"ORCH_RUN_ID": name if ok else lease, **({"ORCH_DISPATCH_LEASE_ID": lease} if stamped else {})}
                    if not ok:
                        self.assertIn(f"ORCH_RUN_ID={lease}", case._r8_refused(
                            cfg, "blocker", [a, "Wait", "Claude"], AI_NAME=case.read_task(a)["owner"], ORCH_RUN_ID=name,
                            ORCH_DISPATCH_LEASE_ID=lease,
                        ))
                    case._r5_command(cfg, "blocker", [a, "Wait", "Claude"], AI_NAME=case.read_task(a)["owner"], **new)
                    for _ in range(2):
                        case._r5_tick(cfg)
                        case._r15_evict(cfg, range(300))
                        self.assertFalse(case.transfer(transfer_id="r24-name").ok)
                    self.assertIn("run-a", case._r20_evidence())
                    case._r5_command(
                        cfg, "progress", [a, "Over"], AI_NAME=case.read_task(a)["owner"], ORCH_RUN_ID="run-a", WORKER_DELIVERY_FINAL="1",
                    )
                    case._r5_tick(cfg)
                    res = case.transfer(transfer_id="r24-name")
                    self.assertTrue(res.ok, res.error)

    def test_r24_finding5_the_old_end_does_not_settle_the_launch_that_took_its_name(self) -> None:
        a = "UX5-ATTRIBUTION"
        cfg = self._r13_inbox_board()
        self._r19_legacy(self._r19_run("run-a", a, pid=None, agent_id="claude2", mode="codex"))
        self._r5_tick(cfg)
        ok, _, lease = self._r24_reuse(cfg, "run-a")
        self.assertFalse(ok)
        self._r5_command(cfg, "progress", [a, "Over"], AI_NAME=self.read_task(a)["owner"], ORCH_RUN_ID="run-a", WORKER_DELIVERY_FINAL="1")
        for _ in range(2):
            self._r5_tick(cfg)
            self.assertFalse(self.transfer(transfer_id="r24-old").ok)
        self._r5_command(cfg, "blocker", [a, "Wait", "Claude"], AI_NAME=self.read_task(a)["owner"], ORCH_RUN_ID=lease)
        self._r5_tick(cfg)
        res = self.transfer(transfer_id="r24-old")
        self.assertTrue(res.ok, res.error)

    R24_APPROVALS = {
        "missing": None, "blank": " \n", "empty": "{}", "no pending": '{"history": []}', "no history": '{"pending": []}',
        "null": '{"pending": null, "history": []}', "text": "nonsense", "whole": '{"pending": [], "history": []}',
    }

    def test_r24_finding6_a_retry_waits_for_the_approvals_that_were_lost(self) -> None:
        b = "UX5-BONUS"
        for name, text in self.R24_APPROVALS.items():
            for when in ("before the tick", "before the reservation"):
                with self.subTest(name=name, when=when):
                    case = self._r21_case()
                    cfg = case._r20_moved_board("r24-lost")
                    with case._r4_delivery() as sent:
                        _, late, parent = case._r5_due_retry(cfg, sent)
                    if name != "whole":
                        case._r21_ask(cfg, b, parent, "apr-2")
                    whole = case.approval_file.read_bytes()

                    def lose(case=case, text=text) -> None:
                        if text is None:
                            case.approval_file.unlink()
                        else:
                            case.approval_file.write_text(text, encoding="utf-8")

                    if when == "before the tick":
                        lose()
                        case._r5_tick(cfg, late)
                    else:
                        case.approval_file.write_text('{"pending": [], "history": []}', encoding="utf-8")
                        with case._r20_before("open_worker_lease", lose):
                            case._r5_tick(cfg, late)
                    retried = name == "whole"
                    self.assertEqual(len(list(case.root.glob("**/*.inbox-*.md"))), int(retried))
                    self.assertEqual(len([run_id for run_id in case._r4_disk_workers() if run_id != parent]), int(retried))
                    if retried:
                        continue
                    self.assertEqual(case._r4_disk_workers()[parent]["status"], "retry_backoff")
                    case.approval_file.write_bytes(whole)  # Put back, it says what the attempt waits for.
                    self.assertTrue(runtime._open_request_of(cfg, case._r4_disk_workers()[parent]))

    def test_r24_finding6_a_first_start_makes_the_queue_a_retry_asks_for(self) -> None:
        cfg = self._r13_inbox_board()
        for path in (self.approval_file, self.state_file):
            path.unlink()
        for marker in (
            runtime_repo.state_file_marker_path(self.state_file), runtime_repo.board_state_marker_path(self.status_file),
        ):
            marker.unlink(missing_ok=True)
        state = runtime_repo.load_runtime_state(cfg)
        runtime.poll_workers(cfg, state, {"providers": {}})
        runtime_repo.save_runtime_state(cfg, state)
        self.assertIsNone(runtime._open_request_of(cfg, {"run_id": "run-a", "task_id": "UX5-BONUS"}))
        self.approval_file.unlink()  # From now on it has been there, so its absence is a loss.
        self._r5_tick(cfg)
        self.assertFalse(self.approval_file.exists())
        self.assertIsNotNone(runtime._open_request_of(cfg, {"run_id": "run-a", "task_id": "UX5-BONUS"}))

    def test_r24_finding7_a_request_that_names_the_reservation_is_the_run_s(self) -> None:
        a, c = "UX5-ATTRIBUTION", "UX5-THIRD"
        for named in ("reservation", "run", "another run"):
            for where in ("pruned", "evicted"):
                with self.subTest(named=named, where=where):
                    case = self._r21_case()
                    cfg = case._r13_inbox_board()
                    ok, run_id, _ = case._r4_start(cfg, runtime_repo.load_runtime_state(cfg), case._r4_request(a, "claude2"))
                    self.assertTrue(ok, run_id)
                    lease = case._r4_disk_workers()[run_id]["reservation_id"]
                    case._r5_command(
                        cfg, "blocker", [a, "Wait", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=run_id, ORCH_DISPATCH_LEASE_ID=lease,
                    )
                    case._r5_tick(cfg)
                    case._r4_reload_and_save(cfg)
                    if where == "evicted":
                        case._r12_git("worktree", "remove", case._r20_evidence()[run_id]["workspace_root"])
                        case._r15_evict(cfg, range(300))
                        self.assertNotIn(run_id, case._r20_evidence())
                    case._r4_third_card(c, "in_progress", ["elsewhere/"])
                    case._r21_ask(cfg, c, {"reservation": lease, "run": run_id, "another run": "run-c"}[named], "apr-1")
                    before = case.read_task(a)["write_scopes"]
                    self.assertEqual(case.transfer(transfer_id="r24-asked").ok, named == "another run")
                    if named != "another run":
                        self.assertEqual(case.read_task(a)["write_scopes"], before)
                    approvals = json.loads(case.approval_file.read_text(encoding="utf-8"))
                    self.assertEqual([item["approval_id"] for item in approvals["pending"]], ["apr-1"])

    # -- Round 25 ----------------------------------------------------------

    def _r25_relayed(self, cfg: dict, lease: dict) -> tuple[bool, list[str]]:
        """Whether a cloud relay would land what this run was sent for, and on which paths; without any, on every one."""
        from adapters import claude_cloud_relay as relay

        settings = relay.cloud_execution_settings(
            {"execution": "cloud", "cloud": {"environment_id": "env", "repo_url": "https://example.invalid/r"}}
        )
        request = runtime.request_for_worker(cfg, lease)
        return relay.should_relay_to_cloud(settings, request), relay._write_scopes(request.metadata)

    def test_r25_finding1_an_event_from_before_a_card_became_a_report_brings_no_branch(self) -> None:
        """A card that says nothing about it can be written, also in an event."""
        b, c = "UX5-BONUS", "UX5-THIRD"
        for before in (..., None, True, False):
            with self.subTest(before=before):
                case = self._r21_case()
                cfg = case._r20_moved_board("r25-report")
                ok, run_id, _ = case._r20_start(cfg)
                self.assertTrue(ok, run_id)
                case._r7_assign(cfg, c, "Claude", "Codex", task_class="implementation", write_scopes=[])
                board = case.read_board()
                card = next(task for task in board["tasks"] if task["id"] == c)
                card.pop("mutates_canonical", None)
                if before is not ...:
                    card["mutates_canonical"] = before
                case.write_board(board)
                self.assertTrue(case._r12_wake(cfg, c, "Claude", case.read_task(c), "assignee_changed"))
                case._r7_assign(cfg, c, "Claude", "Codex", task_class="report", mutates_canonical=False)
                case._r8_process(cfg)
                sent = [lease for lease in case._r4_disk_workers().values() if lease["task_id"] == c]
                self.assertEqual(len(sent), int(before is False))
                # The dispatch the card calls for now goes on, and has nothing to land.
                case._r5_dispatch(cfg, runtime_repo.load_runtime_state(cfg))
                (sent,) = [lease for lease in case._r4_disk_workers().values() if lease["task_id"] == c]
                self.assertEqual(case._r25_relayed(cfg, sent)[0], False)
                self.assertEqual(case._r19_writers(cfg, run_id), [run_id])

    def test_r25_finding1_a_request_without_its_card_brings_no_branch_for_a_report(self) -> None:
        """Whatever the request says of the card, a report has nowhere to land."""
        c = "UX5-THIRD"
        for name, brought in (("no card", {}), ("no card but its place", {"task": None}), ("the card", None)):
            with self.subTest(name=name):
                case = self._r21_case()
                cfg = case._r20_moved_board("r25-bare")
                case._r4_third_card(c, "in_progress", [], task_class="report", mutates_canonical=False)
                asked = []

                def deliver(request, asked=asked):
                    asked.append(dict(request.metadata))
                    return DeliveryResult(True, "codex", "claude", "claude", True, False, run_id="run-c", pid=os.getpid())

                with case._r4_delivery(deliver=deliver):
                    case._r4_start(cfg, runtime_repo.load_runtime_state(cfg), runtime.DeliveryRequest(
                        agent_id="claude", provider="claude", delivery_mode="codex", message="Start", task_id=c,
                        reason="owned_in_progress_dispatch",
                        metadata={"mode": "execution", **({"task": case.read_task(c)} if brought is None else brought)},
                    ))
                self.assertFalse(any("task_branch" in metadata for metadata in asked))
                self.assertTrue(asked or brought is not None)

    def test_r25_finding1_a_card_that_says_nothing_of_it_is_written_as_before(self) -> None:
        """Neither side saying it, or one saying what the other leaves out, is no change."""
        c = "UX5-THIRD"
        for before, after in itertools.product((..., None, True), repeat=2):
            with self.subTest(before=before, after=after):
                case = self._r21_case()
                cfg = case._r24_open_board(True, (c, ["elsewhere/"]))

                def say(value, case=case) -> None:
                    board = case.read_board()
                    card = next(task for task in board["tasks"] if task["id"] == c)
                    card.pop("mutates_canonical", None)
                    if value is not ...:
                        card["mutates_canonical"] = value
                    case.write_board(board)

                say(before)
                self.assertTrue(case._r12_wake(cfg, c, "Claude", case.read_task(c), "assignee_changed"))
                say(after)
                case._r8_process(cfg)
                (sent,) = [lease for lease in case._r4_disk_workers().values() if lease["task_id"] == c]
                self.assertEqual(case._r25_relayed(cfg, sent), (True, ["elsewhere/"]))

    def test_r25_finding2_a_dispatch_that_lost_its_card_does_not_say_where_it_ends(self) -> None:
        """Every dispatch of a card brings it, so one without a place for it has lost that too."""
        c = "UX5-THIRD"
        whole = {
            "dispatch_task_id": c, "dispatch_role": "owner", "dispatch_agent": "Claude", "task_branch": "claude/ux5-third",
            "mode": "execution",
        }
        reason = {"reason": "owned_in_progress_dispatch"}
        for name, request, known in (
            ("whole", {**reason, "metadata": whole}, False), ("no reason", {"metadata": whole}, False),
            ("reason alone", {**reason, "metadata": {}}, False), ("reason without metadata", reason, False),
            ("role", {"metadata": {"dispatch_role": "owner"}}, False), ("card id", {"metadata": {"dispatch_task_id": c}}, False),
            ("branch", {"metadata": {"task_branch": "claude/ux5-third"}}, False),
            ("wake-up", {"reason": "assignee_changed", "metadata": {}}, False),
            ("card alone", {}, False), ("card and mode", {"metadata": {"mode": "execution"}}, False),
            ("with the card", {**reason, "metadata": {**whole, "task": {"id": c, "write_scopes": ["elsewhere/"]}}}, True),
            ("card on top", {**reason, "metadata": whole, "task": {"id": c, "write_scopes": ["elsewhere/"]}}, "event"),
        ):
            for place in ("lease", "pruned", "unsettled", "event"):
                if place == "event" and name.startswith("card ") and not known and name != "card id":
                    continue  # An event always says why, and one without its card is refused when its turn comes.
                with self.subTest(name=name, place=place):
                    started = []
                    for moved in (False, True):
                        case = self._r21_case()
                        cfg = case._r24_open_board(moved, (c, ["elsewhere/"]))
                        if place == "event":
                            event = {"event_id": "evt-third", "target_agent": "claude", "task_id": c, **request}
                            case.event_queue_file.write_text(json.dumps(event) + "\n", encoding="utf-8")
                        else:
                            case._r23_other_run(place, c, {"task_id": c, **request})
                        if not moved:
                            started.append(case.transfer(transfer_id="r25-lost").ok)
                        elif place != "event":
                            started.append(case._r20_start(cfg)[0])
                    self.assertEqual(set(started), {known in (True, place)})

    def test_r25_finding2_who_only_reads_can_have_lost_its_card(self) -> None:
        """Unless it may be a relay, which would land on the branch it was given; Codex never is one."""
        c = "UX5-THIRD"
        for name, request in (
            ("review", {"reason": "review_ready_dispatch", "metadata": {
                "dispatch_role": "reviewer", "dispatch_task_id": c, "task_branch": "a" * 40,
            }}),
            ("evidence", {"reason": "acceptance_ready_dispatch", "metadata": {
                "dispatch_role": "owner", "dispatch_task_id": c, "dispatch_access": "evidence_only",
            }}),
        ):
            with self.subTest(name=name):
                started = []
                for moved in (False, True):
                    case = self._r21_case()
                    cfg = case._r24_open_board(moved, (c, ["elsewhere/"]))
                    case._r23_other_run("lease", c, {"task_id": c, **request})
                    state = json.loads(case.state_file.read_text(encoding="utf-8"))
                    state["workers"]["run-a"]["mode"] = "codex"
                    case.write_runtime_state(state)
                    started.append(case._r20_start(cfg)[0] if moved else case.transfer(transfer_id="r25-reads").ok)
                self.assertEqual(started, [True, True])

    def test_r25_finding3_the_run_a_retry_starts_owes_its_end_as_well(self) -> None:
        a = "UX5-ATTRIBUTION"
        for pid in (None, 0, 2**22 + 1):
            for own in (None, 2**22 + 1):  # Whether the exit of the first attempt was seen.
                with self.subTest(pid=pid, own=own):
                    case = self._r21_case()
                    cfg = case._r13_inbox_board()
                    case._r24_without_pid(cfg, pid=own)
                    case._r9_lease(
                        cfg, "run-a", status="retry_backoff", next_retry_at="2020-01-01T00:00:00Z", retry_count=1,
                    )
                    with mock.patch.object(runtime, "build_adapter") as adapter:
                        adapter.return_value.deliver.return_value = DeliveryResult(
                            True, "codex", "codex", "claude2", True, False, run_id="run-b", pid=pid,
                        )
                        case._r5_tick(cfg)
                    adapter.return_value.deliver.assert_called_once()
                    owing = [run_id for run_id, seen in (("run-a", own), ("run-b", pid)) if not seen]
                    for run_id in owing:
                        self.assertFalse(case.transfer(transfer_id="r25-child").ok)
                        case._r5_tick(cfg)
                        case._r15_evict(cfg, range(300))
                        self.assertFalse(case.transfer(transfer_id="r25-child").ok)
                        case._r5_command(
                            cfg, "progress", [a, "Over"], AI_NAME=case.read_task(a)["owner"], ORCH_RUN_ID=run_id,
                            WORKER_DELIVERY_FINAL="1",
                        )
                        case._r5_tick(cfg)
                    res = case.transfer(transfer_id="r25-child")
                    self.assertTrue(res.ok, res.error)

    def _r25_suspended(self, pid: int | None) -> tuple[dict, str]:
        """A's run stopped at an operation that is allowed by now; returns its reservation as well."""
        from approval_queue import resolve_approval

        cfg = self._r13_inbox_board()
        cfg["providers"] = {"claude": {"runtime": {"cli": "claude"}}}
        lease = self._r24_without_pid(cfg, session_id="session-1", pid=pid)
        self._r21_ask(cfg, "UX5-ATTRIBUTION", "run-a", "apr-1")
        self._r5_tick(cfg)
        self.assertEqual(self._r4_disk_workers()["run-a"]["status"], "suspended_approval")
        resolve_approval(cfg, "apr-1", decision="allow")
        return cfg, lease

    def test_r25_finding4_the_process_that_goes_on_does_not_show_the_end_of_the_first(self) -> None:
        a = "UX5-ATTRIBUTION"
        for pid in (None, 0, 2**22 + 1):
            for status, evicted in (("suspended_approval", False), ("suspended_approval", True), ("waiting_approval", False)):
                with self.subTest(pid=pid, status=status, evicted=evicted):
                    case = self._r21_case()
                    cfg, _ = case._r25_suspended(pid)
                    if status != "suspended_approval":  # As an older release left it, before anyone marked it.
                        state = json.loads(case.state_file.read_text(encoding="utf-8"))
                        state["workers"]["run-a"]["status"] = status
                        state["workers"]["run-a"].pop("given_up", None)
                        case.write_runtime_state(state)
                    with case._r5_resume(pid=2**22 + 1) as spawned:
                        for _ in range(2):
                            case._r5_tick(cfg)
                    self.assertEqual(len(spawned), 1)
                    if evicted:
                        case._r4_reload_and_save(cfg)
                        case._r15_evict(cfg, range(300))
                    if not pid:
                        for _ in range(2):
                            self.assertFalse(case.transfer(transfer_id="r25-resumed").ok)
                            case._r8_refused(
                                cfg, "start", [a, "Going on"], AI_NAME=case.read_task(a)["owner"], ORCH_RUN_ID="run-a",
                            )
                            case._r5_tick(cfg)
                        case._r5_command(
                            cfg, "progress", [a, "Over"], AI_NAME=case.read_task(a)["owner"], ORCH_RUN_ID="run-a",
                            WORKER_DELIVERY_FINAL="1",
                        )
                        case._r5_tick(cfg)
                    res = case.transfer(transfer_id="r25-resumed")
                    self.assertTrue(res.ok, res.error)

    def test_r25_finding4_the_process_that_goes_on_can_report(self) -> None:
        cfg, lease = self._r25_suspended(None)
        with self._r5_resume(pid=os.getpid()):
            self._r5_tick(cfg)
            self._r5_command(
                cfg, "progress", ["UX5-ATTRIBUTION", "Going on"], AI_NAME="Claude2", ORCH_RUN_ID="run-a", ORCH_DISPATCH_LEASE_ID=lease,
            )
            self._r5_tick(cfg)
        self.assertEqual(self._r4_disk_workers()["run-a"]["status"], "running")
        self.assertFalse(self.transfer(transfer_id="r25-alive").ok)

    def test_r25_finding5_a_request_under_the_reservation_holds_the_run_back(self) -> None:
        a = "UX5-ATTRIBUTION"
        for named in ("run", "reservation", "another run"):
            for answer in (None, "deny", "allow"):
                for when in ("before the tick", "before the reservation"):
                    with self.subTest(named=named, answer=answer, when=when):
                        case = self._r21_case()
                        cfg, lease = case._r25_suspended(2**22 + 1)
                        name = {"run": "run-a", "reservation": lease, "another run": "run-c"}[named]

                        def ask(case=case, cfg=cfg, name=name, answer=answer) -> None:
                            case._r21_ask(cfg, a, name, "apr-2", answer)

                        with case._r9_resume() as started:
                            if when == "before the tick":
                                ask()
                                case._r5_tick(cfg)
                            else:
                                with case._r20_before("persist_worker_lease", ask):
                                    case._r5_tick(cfg)
                            self.assertEqual(len(started), int(named == "another run" or answer == "allow"))
                            if named != "another run" and answer is None:
                                self.assertEqual(case._r4_disk_workers()["run-a"]["status"], "suspended_approval")
                                from approval_queue import resolve_approval
                                resolve_approval(cfg, "apr-2", decision="allow")
                                case._r5_tick(cfg)
                                self.assertEqual(len(started), 1)

    def test_r25_finding5_an_operation_asked_for_under_the_reservation_is_the_run_s(self) -> None:
        """It waits for that one, and goes on once it is allowed."""
        a = "UX5-ATTRIBUTION"
        for answer in ("allow", "deny"):
            with self.subTest(answer=answer):
                case = self._r21_case()
                cfg = case._r13_inbox_board()
                cfg["providers"] = {"claude": {"runtime": {"cli": "claude"}}}
                lease = case._r24_without_pid(cfg, session_id="session-1", pid=2**22 + 1)
                case._r21_ask(cfg, a, lease, "apr-1")
                case._r5_tick(cfg)
                self.assertEqual(case._r4_disk_workers()["run-a"]["status"], "suspended_approval")
                from approval_queue import resolve_approval
                resolve_approval(cfg, "apr-1", decision=answer)
                with case._r9_resume() as started:
                    case._r5_tick(cfg)
                    case._r5_tick(cfg)
                self.assertEqual(len(started), int(answer == "allow"))

    def _r25_left(self, where: str, *, stamped: bool = False) -> tuple[dict, str, str]:
        """A's inbox run that ended with a report under its own name, and what is left of it on file."""
        a = "UX5-ATTRIBUTION"
        cfg = self._r13_inbox_board()
        ok, run_id, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(a, "claude2"))
        self.assertTrue(ok, run_id)
        lease = self._r4_disk_workers()[run_id]["reservation_id"]
        self._r5_command(
            cfg, "blocker", [a, "Wait", "Claude"], AI_NAME="Claude2", ORCH_RUN_ID=run_id,
            **({"ORCH_DISPATCH_LEASE_ID": lease} if stamped else {}),
        )
        self._r5_tick(cfg)
        self._r4_reload_and_save(cfg)
        if where != "pruned":
            self._r12_git("worktree", "remove", self._r20_evidence()[run_id]["workspace_root"])
            self._r15_evict(cfg, range(300))
            self.assertNotIn(run_id, self._r20_evidence())
        if where == "no receipt":  # A card keeps the last 32.
            board = self.read_board()
            next(task for task in board["tasks"] if task["id"] == a)["worker_outcomes"].pop(run_id)
            self.write_board(board)
        return cfg, run_id, lease

    def test_r25_finding6_a_receipt_keeps_whose_reservation_it_was(self) -> None:
        a, c = "UX5-ATTRIBUTION", "UX5-THIRD"
        for where in ("pruned", "evicted", "no receipt"):
            for stamped in (False, True):
                for named in ("reservation",) if stamped else ("reservation", "run", "another run"):
                    with self.subTest(where=where, stamped=stamped, named=named):
                        case = self._r21_case()
                        cfg, run_id, lease = case._r25_left(where, stamped=stamped)
                        case._r4_third_card(c, "in_progress", ["elsewhere/"])
                        before = case.read_task(a)["write_scopes"]
                        case._r21_ask(cfg, c, {"reservation": lease, "run": run_id, "another run": "run-c"}[named], "apr-1")
                        self.assertEqual(case.transfer(transfer_id="r25-asked").ok, named == "another run")
                        if named == "another run":
                            continue
                        self.assertEqual(case.read_task(a)["write_scopes"], before)
                        from approval_queue import resolve_approval
                        resolve_approval(cfg, "apr-1", decision="deny")
                        res = case.transfer(transfer_id="r25-asked")
                        self.assertTrue(res.ok, res.error)

    def test_r25_finding6_a_request_of_a_run_the_card_still_names_is_no_obstacle(self) -> None:
        """The run of a third card ended and left the history; its receipt says whose it was."""
        c = "UX5-THIRD"
        cfg = self._r24_open_board(False, (c, ["elsewhere/"]))
        ok, run_id, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), self._r4_request(c, "claude"))
        self.assertTrue(ok, run_id)
        lease = self._r4_disk_workers()[run_id]["reservation_id"]
        self._r5_command(cfg, "blocker", [c, "Wait", "Claude"], AI_NAME="Claude", ORCH_RUN_ID=run_id)
        self._r5_tick(cfg)
        self._r4_reload_and_save(cfg)
        self._r12_git("worktree", "remove", self._r20_evidence()[run_id]["workspace_root"])
        self._r15_evict(cfg, range(300))
        for number, name in enumerate((run_id, lease)):
            self._r21_ask(cfg, c, name, f"apr-{number}")
        res = self.transfer(transfer_id="r25-third")
        self.assertTrue(res.ok, res.error)

    def test_r25_finding7_the_end_told_for_the_reservation_stays_once_the_run_has_a_name(self) -> None:
        b = "UX5-BONUS"
        for told in ("reservation", "run"):
            for how in ("final", "blocker"):
                with self.subTest(told=told, how=how):
                    case = self._r21_case()
                    cfg = case._r20_moved_board("r25-told")
                    lease = case._r24_refused_launch(cfg, "run-a")
                    name = {"reservation": lease, "run": "run-a"}[told]
                    if how == "final":
                        case._r22_final(cfg, name)
                    else:
                        case._r5_command(cfg, "blocker", [b, "Wait", "Claude"], AI_NAME="Codex2", ORCH_RUN_ID=name)
                    for _ in range(3):
                        self.assertEqual(case._r19_writers(cfg, "run-a", lease), [])
                        case._r5_tick(cfg)
                    self.assertEqual(case._r19_reservations(), [])
                    if how == "blocker":
                        case._r5_command(cfg, "start", [b, "Again"], AI_NAME="Codex2")
                    ok, reason, _ = case._r20_start(cfg)
                    self.assertTrue(ok, reason)
                    self.assertEqual(case._r19_writers(cfg, "run-a", lease), [])

    def test_r25_finding7_a_process_is_over_with_what_was_told_for_its_reservation(self) -> None:
        """What a report on the way says of either name does not end it."""
        b = "UX5-BONUS"
        for pid in (None, 2**22 + 1):
            for final in (True, False):
                with self.subTest(pid=pid, final=final):
                    case = self._r21_case()
                    cfg = case._r20_moved_board("r25-process")
                    real = runtime_repo.save_runtime_state

                    def save(config, state, real=real):
                        if "run-a" in state["workers"]:
                            raise OSError("disk full")
                        return real(config, state)

                    with mock.patch.object(runtime, "build_adapter") as adapter, mock.patch.object(
                        runtime, "save_runtime_state", side_effect=save,
                    ), self.assertRaises(OSError):
                        adapter.return_value.deliver.return_value = DeliveryResult(
                            True, "codex", "codex", "codex2", True, False, run_id="run-a", pid=pid,
                        )
                        case._r20_start(cfg)
                    (lease,) = case._r19_reservations()
                    if final:
                        case._r22_final(cfg, lease)
                    else:
                        case._r5_command(cfg, "progress", [b, "Working"], AI_NAME="Codex2", ORCH_RUN_ID=lease)
                    for _ in range(3):
                        case._r5_tick(cfg)
                    # Without a process nothing says which name the run has, so it goes by its reservation.
                    record = case._r24_record("run-a" if pid else lease)
                    self.assertEqual(runtime_repo.end_is_unknown(record), pid is None and not final)
                    if final:
                        self.assertEqual(case._r19_writers(cfg, "run-a", lease), [])
                        ok, reason, _ = case._r20_start(cfg)
                        self.assertTrue(ok, reason)

    def test_r25_finding8_blanks_around_a_name_do_not_make_it_another_one(self) -> None:
        b = "UX5-BONUS"
        for blank, how in ((" ", "final"), (" ", "blocker"), ("\n", "final"), ("\u00a0", "final")):
            for where in ("run", "lease", "both", "neither"):
                with self.subTest(blank=blank, where=where, how=how):
                    case = self._r21_case()
                    cfg = case._r20_moved_board("r25-blank")
                    ok, run_id, _ = case._r20_start(cfg)
                    self.assertTrue(ok, run_id)
                    lease = case._r4_disk_workers()[run_id]["reservation_id"]
                    names = {
                        "ORCH_RUN_ID": f"{blank}{run_id}{blank}" if where in ("run", "both") else run_id,
                        "ORCH_DISPATCH_LEASE_ID": f"{blank}{lease}{blank}" if where in ("lease", "both") else lease,
                    }
                    if how == "final":
                        case._r22_final(cfg, names["ORCH_RUN_ID"], ORCH_DISPATCH_LEASE_ID=names["ORCH_DISPATCH_LEASE_ID"])
                    else:
                        case._r5_command(cfg, "blocker", [b, "Wait", "Claude"], AI_NAME="Codex2", **names)
                    self.assertEqual(
                        {key: receipt["lease_id"] for key, receipt in case.read_task(b)["worker_outcomes"].items()},
                        {run_id: lease},
                    )
                    for _ in range(2):
                        self.assertEqual(case._r19_writers(cfg, run_id, f"{blank}{run_id}"), [])
                        case._r5_tick(cfg)
                    if how == "blocker":
                        case._r5_command(cfg, "start", [b, "Again"], AI_NAME="Codex2")
                    ok, reason, _ = case._r20_start(cfg)
                    self.assertTrue(ok, reason)

    def test_r25_finding8_blanks_do_not_take_a_dispatched_run_out_of_its_role(self) -> None:
        a, b = "UX5-ATTRIBUTION", "UX5-BONUS"
        cfg = self._r20_moved_board("r25-role")
        ok, run_id, _ = self._r20_start(cfg)
        self.assertTrue(ok, run_id)
        reader = {
            "AI_NAME": "Codex2", "ORCH_RUN_ID": f" {run_id} ", "ORCH_DISPATCH_TASK_ID": f" {b} ",
            "ORCH_DISPATCH_AGENT": " Codex2 ", "ORCH_DISPATCH_ROLE": " owner ",
        }
        self._r8_refused(cfg, "progress", [a, "Not mine"], **reader)
        self.assertIn("assigned task lifecycle commands", self._r8_refused(cfg, "assign", [b, "Claude", "Codex"], **reader))
        self._r5_command(cfg, "progress", [b, "Over"], **reader, WORKER_DELIVERY_FINAL="1")
        receipt = self.read_task(b)["worker_outcomes"][run_id]
        self.assertEqual((receipt["agent"], receipt["role"]), ("Codex2", "owner"))
        self._r5_tick(cfg)
        ok, reason, _ = self._r20_start(cfg)
        self.assertTrue(ok, reason)

    def test_r25_finding8_a_name_of_blanks_alone_is_none(self) -> None:
        cfg = self._r20_moved_board("r25-none")
        self._r5_command(cfg, "progress", ["UX5-BONUS", "By hand"], AI_NAME="Codex2", ORCH_RUN_ID="  ", ORCH_DISPATCH_LEASE_ID=" ")
        self.assertFalse(self.read_task("UX5-BONUS").get("worker_outcomes"))

    # -- Round 26 ----------------------------------------------------------

    def _r26_lands(self, scopes: list[str]) -> bool:
        """Whether the relay tool lands a commit in the commissions scopes, with these scopes on its command line."""
        spec = importlib.util.spec_from_file_location("r26_cloud_relay_tool", TOOL_ROOT / "bin" / "cloud_relay_tool.py")
        relay_tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(relay_tool)

        def git(*args, **_kwargs):
            out = {"rev-parse": "a" * 40, "diff": f"{self.COMMISSIONS}payout.py"}.get(args[0], "")
            return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")

        with mock.patch.object(relay_tool, "_git", side_effect=git):
            return relay_tool.land("claude2/ux5-third", "dev", "a" * 40, scopes)["ok"]

    def _r26_acceptance(self, scopes, before=None) -> tuple[dict, str, str, dict]:
        """C's acceptance on a seat that works in the cloud, by the real adapter; returns its run, prompt and environment.

        ``before`` changes the metadata right before it is delivered.
        """
        from adapters import claude_cli

        c = "UX5-THIRD"
        cfg = self._r13_inbox_board()
        cfg["agents"]["claude2"]["adapter"] = "claude_cli"
        cfg["providers"] = {**cfg.get("providers", {}), cfg["agents"]["claude2"]["provider"]: {
            "delivery_mode": "claude_cli",
            "runtime": {"cli": "claude", "execution": "cloud", "cloud": {"environment_id": "env", "repo_url": "https://example.invalid/r"}},
        }}
        board = self.read_board()
        merged = self._r8_acceptance(candidate_branch="claude2/ux5-third")
        merged["candidate_review_handoff"]["candidate_branch"] = "claude2/ux5-third"
        card = {**board["tasks"][0], "worker_outcomes": {}}
        board["tasks"].append({
            **card, **merged, "id": c, "write_scopes": scopes, "required_acceptance": ["operational_acceptance_sha"],
            "acceptance_evidence": {},
        })
        self.write_board(board)
        real, started = claude_cli.ClaudeCLIAdapter.deliver, []

        def deliver(adapter, request):
            if before is not None:
                before(request.metadata)
            return real(adapter, request)

        def spawn(command, **kwargs):
            started.append((command, kwargs["env"]))
            return mock.Mock(pid=os.getpid()), None

        request = self._r4_request(c, "claude2")
        request.reason, request.delivery_mode = "acceptance_ready_dispatch", "claude_cli"
        with (
            mock.patch.dict(os.environ, {"AI_NAME": "Claude2"}),
            mock.patch.object(claude_cli.ClaudeCLIAdapter, "deliver", deliver),
            mock.patch.object(claude_cli, "_claude_cli_path", return_value="/usr/bin/claude"),
            mock.patch.object(claude_cli, "_claude_auth_ready", return_value=True),
            mock.patch.object(claude_cli, "spawn_background_process", side_effect=spawn),
            mock.patch.object(claude_cli, "background_process_pid", return_value=os.getpid()),
        ):
            ok, run_id, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
        self.assertTrue(ok, run_id)
        ((command, env),) = started
        return cfg, run_id, command[command.index("-p") + 1], env

    def _r26_accept(self, cfg: dict, env: dict) -> None:
        self.assertEqual(env["AI_NAME"], "Claude2")
        c = "UX5-THIRD"
        self._r5_command(
            cfg, "record-acceptance", [c, "Checked in operation"],
            ACCEPTANCE_EVIDENCE_JSON=json.dumps({"operational_acceptance_sha": self.read_task(c)["merge_sha"]}),
            **{key: env[key] for key in env if key in ("AI_NAME", "ORCH_RUN_ID") or key.startswith("ORCH_DISPATCH_")},
        )
        self.assertEqual(self.read_task(c)["status"], "done")

    def _r26_give_a_the_scopes(self, cfg: dict) -> None:
        self._r7_assign(
            cfg, "UX5-ATTRIBUTION", "Claude2", "Claude", task_class="implementation", mutates_canonical=True,
            write_scopes=ATTRIBUTION_OWN_SCOPES + COMMISSIONS_SCOPES,
        )

    def test_r26_finding1_an_acceptance_run_has_nothing_to_land(self) -> None:
        for name, scopes in (("the scopes that move", COMMISSIONS_SCOPES), ("others", ["elsewhere/"]), ("none", [])):
            with self.subTest(name=name):
                case = self._r21_case()
                cfg, run_id, prompt, env = case._r26_acceptance(list(scopes))
                self.assertNotIn("land --branch", prompt)
                self.assertNotIn("ORCH_EXECUTION", env)
                self.assertIn("Acceptance evidence only", prompt)
                self.assertFalse(case._r25_relayed(cfg, case._r4_disk_workers()[run_id])[0])
                case._r26_accept(cfg, env)
                case._r26_give_a_the_scopes(cfg)
                res = case.transfer(transfer_id="r26-accepted")
                self.assertTrue(res.ok, res.error)
                ok, reason, _ = case._r20_start(cfg)
                self.assertTrue(ok, reason)

    def test_r26_finding1_a_relay_an_older_release_sent_for_acceptance_holds_what_it_can_land(self) -> None:
        def as_before(metadata: dict) -> None:
            metadata["task_branch"] = "claude2/ux5-third"

        for place in ("lease", "pruned"):
            for scopes, free in ((COMMISSIONS_SCOPES, False), (["elsewhere/"], True), ([], False)):
                with self.subTest(place=place, scopes=scopes):
                    case = self._r21_case()
                    cfg, run_id, prompt, env = case._r26_acceptance(list(scopes), as_before)
                    self.assertIn("land --branch", prompt)
                    self.assertEqual(env["ORCH_EXECUTION"], "cloud_relay")
                    relayed, given = case._r25_relayed(cfg, case._r4_disk_workers()[run_id])
                    self.assertEqual((relayed, case._r26_lands(given)), (True, not free))
                    case._r26_accept(cfg, env)  # Its card is closed; the process goes on.
                    case._r26_give_a_the_scopes(cfg)
                    if place == "pruned":
                        state = runtime_repo.load_runtime_state(cfg)
                        worker = state["workers"].pop(run_id)
                        runtime_repo.record_pruned_worker_evidence(state, run_id, {**worker, "status": "superseded"})
                        runtime_repo.save_runtime_state(cfg, state)
                        self.assertIn(run_id, case._r20_evidence())
                    self.assertEqual(case.transfer(transfer_id="r26-relay").ok, free)
                    # A copy of the board where the scopes have moved already.
                    board = case.read_board()
                    source, target = board["tasks"][:2]
                    source["write_scopes"], target["write_scopes"] = ATTRIBUTION_OWN_SCOPES, BONUS_OWN_SCOPES + COMMISSIONS_SCOPES
                    case.write_board(board)
                    self.assertEqual(case._r20_start(cfg)[0], free)

    def test_r26_finding1_who_looked_after_the_acceptance_here_holds_nothing(self) -> None:
        """An older release named the branch to a local run as well, and what the launch reported says that it was one."""
        c = "UX5-THIRD"
        for reported, free in (({"execution": "local"}, True), ({"execution": "cloud_relay"}, False), ({}, False), (None, False)):
            with self.subTest(reported=reported):
                started = []
                for moved in (False, True):
                    case = self._r21_case()
                    cfg = case._r24_open_board(moved)
                    case._r4_third_card(c, "done", COMMISSIONS_SCOPES)
                    case._r23_other_run("lease", c, {"task_id": c, "reason": "acceptance_ready_dispatch", "metadata": {
                        "dispatch_role": "owner", "dispatch_task_id": c, "dispatch_access": "evidence_only",
                        "task_branch": "claude/ux5-third", "task": case.read_task(c),
                    }})
                    if reported is not None:
                        state = json.loads(case.state_file.read_text(encoding="utf-8"))
                        state["workers"]["run-a"]["metadata"] = reported
                        case.write_runtime_state(state)
                    started.append(case._r20_start(cfg)[0] if moved else case.transfer(transfer_id="r26-local").ok)
                self.assertEqual(started, [free, free])

    def test_r26_finding2_a_run_goes_by_the_card_its_relay_lands_by(self) -> None:
        """Whatever stands beside the metadata, the relay never saw it."""
        c = "UX5-THIRD"
        whole = {
            "dispatch_task_id": c, "dispatch_role": "owner", "dispatch_agent": "Claude", "task_branch": "claude/ux5-third",
            "mode": "execution",
        }
        for name, on_top, inside, free in (
            ("on top", True, False, False), ("inside", False, True, True), ("both", True, True, True), ("neither", False, False, False),
        ):
            for place in ("lease", "pruned", "unsettled"):
                with self.subTest(name=name, place=place):
                    started = []
                    for moved in (False, True):
                        case = self._r21_case()
                        cfg = case._r24_open_board(moved, (c, ["elsewhere/"]))
                        card = case.read_task(c)
                        case._r23_other_run(place, c, {
                            "task_id": c, "reason": "owned_in_progress_dispatch", "agent_id": "claude", "provider": "claude",
                            "delivery_mode": "claude_cli", "message": "Start", "context_files": [], "target_files": [],
                            "metadata": {**whole, **({"task": card} if inside else {})}, **({"task": card} if on_top else {}),
                        })
                        if place == "lease":
                            relayed, scopes = case._r25_relayed(cfg, case._r4_disk_workers()["run-a"])
                            self.assertEqual((relayed, case._r26_lands(scopes)), (True, not free))
                        started.append(case._r20_start(cfg)[0] if moved else case.transfer(transfer_id="r26-beside").ok)
                    self.assertEqual(started, [free, free])

    def test_r26_finding2_an_event_with_its_card_on_top_is_not_sent_without_scopes(self) -> None:
        c = "UX5-THIRD"
        for inside in (False, True):
            with self.subTest(inside=inside):
                case = self._r21_case()
                cfg = case._r24_open_board(True, (c, ["elsewhere/"]))
                self.assertTrue(case._r12_wake(cfg, c, "Claude", case.read_task(c), "assignee_changed"))
                if not inside:
                    (event,) = [json.loads(line) for line in case.event_queue_file.read_text(encoding="utf-8").splitlines()]
                    event["task"] = event["metadata"].pop("task")
                    case.event_queue_file.write_text(json.dumps(event) + "\n", encoding="utf-8")
                case._r8_process(cfg)
                sent = [lease for lease in case._r4_disk_workers().values() if lease["task_id"] == c]
                self.assertEqual([case._r25_relayed(cfg, lease) for lease in sent], [(True, ["elsewhere/"])] if inside else [])

    def test_r26_finding4_a_run_that_reported_its_end_is_not_resumed(self) -> None:
        a = "UX5-ATTRIBUTION"
        for pid in (None, 2**22 + 1):
            for told in ("final", "blocker", "on the way", "nothing"):
                for when in ("before the tick", "before the reservation"):
                    if told == "nothing" and when != "before the tick":
                        continue
                    for stamped in (True, False):
                        with self.subTest(pid=pid, told=told, when=when, stamped=stamped):
                            case = self._r21_case()
                            cfg, lease = case._r25_suspended(pid)
                            reader = {
                                "AI_NAME": "Claude2", "ORCH_RUN_ID": "run-a",
                                **({"ORCH_DISPATCH_LEASE_ID": lease} if stamped else {}),
                            }

                            def tell(case=case, cfg=cfg, reader=reader, told=told) -> None:
                                if told == "blocker":
                                    case._r5_command(cfg, "blocker", [a, "Wait", "Claude"], **reader)
                                elif told != "nothing":
                                    case._r5_command(
                                        cfg, "progress", [a, "Over" if told == "final" else "Working"], **reader,
                                        **({"WORKER_DELIVERY_FINAL": "1"} if told == "final" else {}),
                                    )

                            ended = told in ("final", "blocker")
                            with case._r5_resume(pid=os.getpid()) as spawned:
                                if when == "before the tick":
                                    tell()
                                    case._r5_tick(cfg)
                                else:
                                    with case._r20_before("_resume_approved_worker", tell):
                                        case._r5_tick(cfg)
                                case._r5_tick(cfg)
                            self.assertEqual(len(spawned), int(not ended))
                            if not ended:
                                self.assertEqual(case._r4_disk_workers()["run-a"]["status"], "running")
                                case._r5_command(cfg, "progress", [a, "Going on"], **reader)
                                self.assertFalse(case.transfer(transfer_id="r26-goes-on").ok)
                                continue
                            receipt = case.read_task(a)["worker_outcomes"]["run-a"]
                            self.assertTrue(runtime_repo.receipt_is_ending(receipt, reviewer=False))
                            case._r8_refused(cfg, "progress", [a, "Still here"], **reader)
                            self.assertEqual(case.read_task(a)["worker_outcomes"]["run-a"], receipt)
                            if told == "final":  # Its card waits for the next dispatch, or for someone to put it back.
                                case._r8_update_source(status="backlog")
                            res = case.transfer(transfer_id="r26-over")
                            self.assertTrue(res.ok, res.error)

    def test_r26_finding5_a_request_of_a_run_nobody_remembers_is_no_other_card_s(self) -> None:
        a, c = "UX5-ATTRIBUTION", "UX5-THIRD"
        for named in ("reservation", "run", "another run"):
            with self.subTest(named=named):
                case = self._r21_case()
                cfg, run_id, lease = case._r25_left("no receipt")
                case._r4_third_card(c, "in_progress", ["elsewhere/"])
                case._r21_ask(cfg, c, {"reservation": lease, "run": run_id, "another run": "run-c"}[named], "apr-1")
                before = case.read_task(a)["write_scopes"]
                self.assertEqual(case.transfer(transfer_id="r26-asked").ok, named == "another run")
                if named == "another run":
                    continue
                case._r21_forget(cfg)
                self.assertFalse(runtime_repo.run_was_dropped(json.loads(case.state_file.read_text(encoding="utf-8")), run_id))
                self.assertFalse(case.transfer(transfer_id="r26-asked").ok)
                self.assertEqual(case.read_task(a)["write_scopes"], before)
                from approval_queue import resolve_approval
                resolve_approval(cfg, "apr-1", decision="deny")
                res = case.transfer(transfer_id="r26-asked")
                self.assertTrue(res.ok, res.error)

    def test_r26_finding5_a_request_of_a_run_on_file_or_on_its_card_is_known_all_the_same(self) -> None:
        """The history has forgotten others, not this one."""
        c = "UX5-THIRD"
        for where in ("on file", "on the card", "about no run"):
            with self.subTest(where=where):
                case = self._r21_case()
                cfg = case._r24_open_board(False, (c, ["elsewhere/"]))
                case._r21_forget(cfg)
                ok, run_id, _ = case._r4_start(cfg, runtime_repo.load_runtime_state(cfg), case._r4_request(c, "claude"))
                self.assertTrue(ok, run_id)
                lease = case._r4_disk_workers()[run_id]["reservation_id"]
                if where == "on the card":
                    case._r5_command(cfg, "blocker", [c, "Wait", "Claude"], AI_NAME="Claude", ORCH_RUN_ID=run_id)
                    case._r5_tick(cfg)
                    case._r4_reload_and_save(cfg)
                    case._r12_git("worktree", "remove", case._r20_evidence()[run_id]["workspace_root"])
                    case._r15_evict(cfg, range(300))
                    self.assertNotIn(run_id, case._r20_evidence())
                for number, name in enumerate(("",) if where == "about no run" else (run_id, lease)):
                    case._r21_ask(cfg, c, name, f"apr-{number}")
                res = case.transfer(transfer_id="r26-known")
                self.assertTrue(res.ok, res.error)

    def test_r26_finding5_the_list_of_ended_runs_goes_on_saying_that_it_forgot_some(self) -> None:
        with mock.patch.object(runtime_repo, "_ENDED_RUNS_LIMIT", 20):
            cfg = self._r13_inbox_board()
            state = runtime_repo.load_runtime_state(cfg)
            state["maintenance"]["ended_runs"] = [runtime_repo._run_mark(f"h{number}") for number in range(19)]
            runtime_repo.save_runtime_state(cfg, state)
            latest = json.loads(self.state_file.read_text(encoding="utf-8"))
            self.assertFalse(runtime_repo.has_forgotten_runs(latest))
            state = runtime_repo.load_runtime_state(cfg)
            state["maintenance"]["ended_runs"] += [runtime_repo._run_mark(f"h{number}") for number in range(19, 25)]
            runtime_repo.save_runtime_state(cfg, state)
            latest = json.loads(self.state_file.read_text(encoding="utf-8"))
            ended = latest["maintenance"]["ended_runs"]
            self.assertEqual((len(ended), ended[-1]), (20, runtime_repo._run_mark("h24")))
            self.assertTrue(runtime_repo.has_forgotten_runs({"workers": {}, "maintenance": {"ended_runs": ended[:5]}}))
            self._r4_reload_and_save(cfg)
            self.assertEqual(json.loads(self.state_file.read_text(encoding="utf-8"))["maintenance"]["ended_runs"], ended)

    def test_r26_finding3_cleaning_up_knows_a_run_by_its_reservation(self) -> None:
        import approval_queue

        a = "UX5-ATTRIBUTION"
        for named in ("reservation", "run", "another run"):
            for answer in ("allow", "deny"):
                with self.subTest(named=named, answer=answer):
                    case = self._r21_case()
                    cfg, lease = case._r25_suspended(2**22 + 1)
                    case._r21_ask(cfg, a, {"reservation": lease, "run": "run-a", "another run": "run-c"}[named], "apr-2")
                    pruned = approval_queue.prune_stale_approvals(cfg)
                    self.assertEqual([item["approval_id"] for item in pruned], ["apr-2"] if named == "another run" else [])
                    with case._r9_resume() as started:
                        case._r5_tick(cfg)
                        self.assertEqual(len(started), int(named == "another run"))
                        if named == "another run":
                            continue
                        self.assertEqual(case._r4_disk_workers()["run-a"]["status"], "suspended_approval")
                        self.assertFalse(case.transfer(transfer_id="r26-pending").ok)
                        approval_queue.resolve_approval(cfg, "apr-2", decision=answer)
                        self.assertEqual(approval_queue.prune_stale_approvals(cfg), [])
                        for _ in range(2):
                            case._r5_tick(cfg)
                        self.assertEqual(len(started), int(answer == "allow"))

    def test_r26_finding3_a_launch_that_is_not_on_file_yet_may_be_the_one_that_asks(self) -> None:
        import approval_queue

        a = "UX5-ATTRIBUTION"
        for card, named, kept in (
            (a, "run-new", True), (None, "run-new", True), ("UX5-THIRD", "run-new", False), (a, "lease-1", True),
        ):
            with self.subTest(card=card, named=named):
                case = self._r21_case()
                cfg = case._r13_inbox_board()
                case._r9_lease(cfg, "lease-1", a, status="started", delivery_phase="delivering", pid=None)
                case._r21_ask(cfg, card, named, "apr-1")
                self.assertEqual(len(approval_queue.prune_stale_approvals(cfg)), int(not kept))
                if kept:
                    self.assertFalse(case.transfer(transfer_id="r26-launching").ok)
                    # The launch came to nothing.
                    case._r9_lease(cfg, "lease-1", status="failed", delivery_phase=None, pid=2**22 + 1)
                    self.assertEqual(len(approval_queue.prune_stale_approvals(cfg)), 1)

    def test_r26_finding3_the_new_process_of_a_resumed_run_can_ask_before_it_is_on_file(self) -> None:
        import approval_queue

        a = "UX5-ATTRIBUTION"
        for named in ("reservation", "run"):
            with self.subTest(named=named):
                case = self._r21_case()
                cfg, lease = case._r25_suspended(2**22 + 1)
                pruned: list = []

                def resume(*_args, **_kwargs) -> bool:
                    case._r21_ask(cfg, a, {"reservation": lease, "run": "run-a"}[named], "apr-2")
                    pruned.append(approval_queue.prune_stale_approvals(cfg))
                    return False

                with mock.patch.object(runtime, "resume_claude_worker", side_effect=resume):
                    case._r5_tick(cfg)
                self.assertEqual(pruned, [[]])


    # Round 27: a run holds what it can land, whatever its card or its role says.

    def _r27_cloud(self, cfg: dict, *roles: str) -> None:
        """Claude's seat works in the cloud."""
        cfg["agents"]["claude"]["adapter"] = "claude_cli"
        cfg["providers"] = {**cfg.get("providers", {}), cfg["agents"]["claude"]["provider"]: {
            "delivery_mode": "claude_cli",
            "runtime": {"cli": "claude", "execution": "cloud", "cloud": {
                "environment_id": "env", "repo_url": "https://example.invalid/r", **({"roles": list(roles)} if roles else {}),
            }},
        }}

    def _r27_launch(self, cfg: dict, task_id: str, reason: str, before=None) -> tuple[str, str, dict]:
        """Start Claude on a card by the real adapter; returns the run, its prompt and its environment.

        ``before`` changes the metadata right before it is delivered, as an older release did.
        """
        from adapters import claude_cli

        real, started = claude_cli.ClaudeCLIAdapter.deliver, []

        def deliver(adapter, request):
            if before is not None:
                before(request.metadata)
            return real(adapter, request)

        def spawn(command, **kwargs):
            started.append((command, kwargs["env"]))
            return mock.Mock(pid=os.getpid()), None

        request = self._r4_request(task_id, "claude")
        request.reason, request.delivery_mode = reason, "claude_cli"
        with (
            mock.patch.object(claude_cli.ClaudeCLIAdapter, "deliver", deliver),
            mock.patch.object(claude_cli, "_claude_cli_path", return_value="/usr/bin/claude"),
            mock.patch.object(claude_cli, "_claude_auth_ready", return_value=True),
            mock.patch.object(claude_cli, "spawn_background_process", side_effect=spawn),
            mock.patch.object(claude_cli, "background_process_pid", return_value=os.getpid()),
        ):
            ok, run_id, _ = self._r4_start(cfg, runtime_repo.load_runtime_state(cfg), request)
        self.assertTrue(ok, run_id)
        ((command, env),) = started
        return run_id, command[command.index("-p") + 1], env

    def _r27_prune(self, cfg: dict, run_id: str, **changes) -> None:
        state = runtime_repo.load_runtime_state(cfg)
        worker = state["workers"].pop(run_id)
        runtime_repo.record_pruned_worker_evidence(state, run_id, {**worker, "status": "superseded", **changes})
        runtime_repo.save_runtime_state(cfg, state)
        self.assertIn(run_id, self._r20_evidence())

    def _r27_scopes_moved(self) -> None:
        """A copy of the board where the scopes have moved to B already."""
        board = self.read_board()
        source, target = board["tasks"][:2]
        source["write_scopes"], target["write_scopes"] = ATTRIBUTION_OWN_SCOPES, BONUS_OWN_SCOPES + COMMISSIONS_SCOPES
        self.write_board(board)

    def test_r27_finding1_a_report_an_older_release_sent_as_a_relay_holds_what_it_can_land(self) -> None:
        c = "UX5-THIRD"

        def as_before(metadata: dict) -> None:
            metadata["task_branch"] = "claude/ux5-third"

        for place in ("lease", "pruned", "unsettled"):
            for scopes, free in (([], False), (COMMISSIONS_SCOPES, False), (["elsewhere/"], True)):
                with self.subTest(place=place, scopes=scopes):
                    case = self._r21_case()
                    cfg = case._r13_inbox_board()
                    case._r27_cloud(cfg)
                    case._r4_third_card(c, "in_progress", scopes, task_class="report", mutates_canonical=False)
                    run_id, prompt, env = case._r27_launch(cfg, c, "owned_in_progress_dispatch", as_before)
                    self.assertIn("land --branch", prompt)
                    self.assertEqual("--scope" in prompt, bool(scopes))
                    self.assertEqual(env["ORCH_EXECUTION"], "cloud_relay")
                    self.assertEqual(case._r26_lands(scopes), not free)
                    if place == "pruned":
                        case._r27_prune(cfg, run_id)
                    elif place == "unsettled":
                        case._r27_prune(cfg, run_id, pid=None, delivery_phase="outstanding")
                    self.assertEqual(case.transfer(transfer_id="r27-report").ok, free)
                    case._r27_scopes_moved()
                    self.assertEqual(case._r20_start(cfg)[0], free)

    def test_r27_finding1_a_report_that_lands_nothing_holds_nothing(self) -> None:
        """Sent now it has no branch; an older release named it one, but that run was a local one."""
        c = "UX5-THIRD"

        def as_before(metadata: dict) -> None:
            metadata["task_branch"] = "claude/ux5-third"

        for name, cloud, before in (("sent now", True, None), ("local", False, as_before)):
            for place in ("lease", "pruned"):
                with self.subTest(name=name, place=place):
                    case = self._r21_case()
                    cfg = case._r13_inbox_board()
                    case._r27_cloud(cfg)
                    if not cloud:
                        cfg["providers"][cfg["agents"]["claude"]["provider"]]["runtime"]["execution"] = "local"
                    case._r4_third_card(c, "in_progress", [], task_class="report", mutates_canonical=False)
                    run_id, prompt, env = case._r27_launch(cfg, c, "owned_in_progress_dispatch", before)
                    self.assertNotIn("land --branch", prompt)
                    self.assertNotIn("ORCH_EXECUTION", env)
                    if place == "pruned":
                        case._r27_prune(cfg, run_id)
                    res = case.transfer(transfer_id="r27-local")
                    self.assertTrue(res.ok, res.error)
                    ok, reason, _ = case._r20_start(cfg)
                    self.assertTrue(ok, reason)
                    case._r5_command(cfg, "progress", [c, "Reading"], AI_NAME="Claude", ORCH_RUN_ID=run_id)

    def test_r27_finding1_what_a_launch_says_of_itself_tells_whether_it_lands(self) -> None:
        c = "UX5-THIRD"
        for name, fields, free in (
            ("relay", {"mode": "claude_cli", "metadata": {"execution": "cloud_relay"}}, False),
            ("local", {"mode": "claude_cli", "metadata": {"execution": "local"}}, True),
            ("does not say", {"mode": "claude_cli", "metadata": {}}, False),
            ("not even how", {}, False),
            ("codex", {"mode": "codex"}, True),
            ("an inbox", {"mode": "file_inbox"}, True),
        ):
            for role, reason in (("owner", "owned_in_progress_dispatch"), ("reviewer", "review_ready_dispatch")):
                with self.subTest(name=name, role=role):
                    started = []
                    for moved in (False, True):
                        case = self._r21_case()
                        cfg = case._r24_open_board(moved)
                        report = {"task_class": "report", "mutates_canonical": False} if role == "owner" else {}
                        case._r4_third_card(c, "in_progress", COMMISSIONS_SCOPES, **report)
                        given = case.read_task(c)
                        board = case.read_board()
                        board["tasks"][-1]["write_scopes"] = ["elsewhere/"]
                        case.write_board(board)
                        case.write_runtime_state({"workers": {"run-a": {
                            **case._r19_run("run-a", c, pid=os.getpid(), agent_id="claude", provider="claude"), **fields,
                            "request_snapshot": {"task_id": c, "reason": reason, "metadata": {
                                "dispatch_role": role, "dispatch_task_id": c, "mode": "execution",
                                "task_branch": "claude/ux5-third", "task": given,
                            }},
                        }}, "pending_handoff_keys": []})
                        started.append(case._r20_start(cfg)[0] if moved else case.transfer(transfer_id="r27-says").ok)
                    # A report still declares its scopes, and a transfer goes by that as well.
                    self.assertEqual(started, [free and role == "reviewer", free])

    def test_r27_finding1_an_old_relay_is_only_resumed_beside_what_it_cannot_land(self) -> None:
        a, b, c = "UX5-ATTRIBUTION", "UX5-BONUS", "UX5-THIRD"
        for execution in ("cloud_relay", "local"):
            for scopes in ([], COMMISSIONS_SCOPES, ["elsewhere/"], "top only"):
                with self.subTest(execution=execution, scopes=scopes):
                    case = self._r21_case()
                    cfg = case._r24_open_board(True)
                    cfg["providers"] = {"claude": {"runtime": {"cli": "claude"}}}
                    board_scopes = ["elsewhere/"] if scopes == "top only" else scopes
                    case._r4_third_card(c, "in_progress", board_scopes, task_class="report", mutates_canonical=False)
                    request = case._r4_request(
                        c, "claude", dispatch_role="owner", dispatch_agent="Claude", dispatch_task_id=c,
                    )
                    request.reason, request.provider = "owned_in_progress_dispatch", "claude"
                    request.metadata.update(task_branch="claude/ux5-third", workspace_root=str(case.root))
                    snapshot = runtime.request_snapshot(request)
                    if scopes == "top only":
                        snapshot["task"] = case.read_task(c)
                        snapshot["metadata"]["task"] = dict(snapshot["task"], write_scopes=[])
                    case.write_runtime_state({"workers": {"run-a": {
                        "run_id": "run-a", "task_id": c, "provider": "claude", "agent_id": "claude", "session_id": "session-1",
                        "status": "suspended_approval", "pid": None, "mode": "claude_cli", "deferred_action": "approval-1",
                        "last_event_at": "2026-12-28T01:00:00Z", "metadata": {"execution": execution},
                        "request_snapshot": snapshot,
                    }}, "pending_handoff_keys": [], "queue": {"events": {}}})
                    case.write_approval_queue({"version": 1, "pending": [], "history": [{
                        "approval_id": "approval-1", "worker_run_id": "run-a", "task_id": c, "decision": "allow",
                        "status": "approved",
                    }]})
                    with case._r5_resume() as spawned:
                        case._r5_tick(cfg)
                    self.assertEqual(len(spawned), int(execution == "local" or scopes == ["elsewhere/"]))
                    self.assertEqual((case.read_task(a)["write_scopes"], case.read_task(b)["write_scopes"]), (
                        ATTRIBUTION_OWN_SCOPES, BONUS_OWN_SCOPES + COMMISSIONS_SCOPES,
                    ))

    def test_r27_finding2_a_run_without_its_request_does_not_say_where_it_ends(self) -> None:
        c = "UX5-THIRD"
        for lost in ("the key", "empty", "null", "nothing", "never overlapped"):
            for place in ("stopped", "lease", "pruned", "unsettled"):
                with self.subTest(lost=lost, place=place):
                    started = []
                    for moved in (False, True):
                        case = self._r21_case()
                        cfg = case._r24_open_board(moved, (c, ["elsewhere/"]))
                        card = case.read_task(c)
                        given = card if lost == "never overlapped" else {**card, "write_scopes": COMMISSIONS_SCOPES}
                        event = case._r12_enqueue(
                            cfg, c, "claude", given, "owned_in_progress_dispatch", dispatch_role="owner", dispatch_task_id=c,
                            dispatch_agent="Claude", task_branch="claude/ux5-third",
                        )
                        worker = case._r19_run(
                            "run-a", c, pid=os.getpid(), agent_id="claude", provider="claude", queue_event_id=event,
                            metadata={"execution": "cloud_relay"}, task_branch="claude/ux5-third",
                        )
                        worker["request_snapshot"] = {"task_id": c, "metadata": {
                            "task": given, "dispatch_role": "owner", "task_branch": "claude/ux5-third",
                        }}
                        if lost in ("empty", "null"):
                            worker["request_snapshot"] = {} if lost == "empty" else None
                        elif lost == "the key":
                            worker.pop("request_snapshot")
                        state = {
                            "workers": {"run-a": worker}, "pending_handoff_keys": [],
                            "queue": {"events": {event: {"status": "started", "task_id": c, "worker_run_id": "run-a"}}},
                        }
                        if place in ("pruned", "unsettled"):
                            state["workers"], state["queue"]["events"][event]["status"] = {}, "failed"
                            if place == "unsettled":
                                worker.update(pid=None, mode="file_inbox")
                            runtime_repo.record_pruned_worker_evidence(state, "run-a", {**worker, "status": "superseded"})
                        case.write_runtime_state(state)
                        if place == "stopped":
                            runtime.mark_supervisor_stopped(cfg, reason="test", terminate_workers=False)
                            self.assertEqual(case._r4_disk_workers()["run-a"]["stopped_pid"], os.getpid())
                        elif place == "lease":
                            state["queue"]["events"][event]["status"] = "failed"
                            case.write_runtime_state(state)
                        started.append(case._r20_start(cfg)[0] if moved else case.transfer(transfer_id="r27-lost").ok)
                    self.assertEqual(started, [lost == "never overlapped"] * 2)

    def test_r27_finding2_a_run_without_its_request_that_is_over_is_no_obstacle(self) -> None:
        c = "UX5-THIRD"
        for moved in (False, True):
            with self.subTest(moved=moved):
                case = self._r21_case()
                cfg = case._r24_open_board(moved, (c, ["elsewhere/"]))
                worker = case._r19_run("run-a", c, status="completed", pid=2**22 + 1, agent_id="claude", provider="claude")
                worker.pop("request_snapshot")
                case.write_runtime_state({"workers": {"run-a": worker}, "pending_handoff_keys": []})
                self.assertTrue(case._r20_start(cfg)[0] if moved else case.transfer(transfer_id="r27-over").ok)

    def test_r27_finding3_a_review_lands_nothing(self) -> None:
        b = "UX5-BONUS"
        for roles in ((), ("owner", "reviewer")):
            with self.subTest(roles=roles):
                case = self._r21_case()
                cfg, board = case._r14_review_board("r27-review")
                case._r27_cloud(cfg, *roles)
                run_id, prompt, env = case._r27_launch(cfg, b, "review_ready_dispatch")
                self.assertNotIn("land --branch", prompt)
                self.assertNotIn("ORCH_EXECUTION", env)
                lease = case._r4_disk_workers()[run_id]
                self.assertEqual(lease["metadata"]["execution"], "local")
                candidate = board["tasks"][1]["candidate_sha"]
                self.assertEqual(lease["task_branch"], candidate)
                self.assertNotEqual(Path(lease["workspace_root"]), case.root)
                self.assertEqual(subprocess.run(
                    ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=lease["workspace_root"], capture_output=True, text=True,
                    check=True,
                ).stdout.strip(), "HEAD")
                case._r5_command(
                    cfg, "reopen", [b, "Not yet", "Codex2"], AI_NAME="Claude", ORCH_RUN_ID=run_id, REVIEWED_SHA=candidate,
                )
                ok, reason, _ = case._r20_start(cfg)
                self.assertTrue(ok, reason)

    def test_r27_finding3_a_review_an_older_release_sent_as_a_relay_writes(self) -> None:
        b = "UX5-BONUS"
        case = self._r21_case()
        cfg, board = case._r14_review_board("r27-relay")
        case._r27_cloud(cfg, "owner", "reviewer")
        candidate = board["tasks"][1]["candidate_sha"]
        run_id, prompt, env = case._r27_launch(
            cfg, b, "review_ready_dispatch", lambda metadata: metadata.update(task_branch=candidate),
        )
        self.assertIn(f"land --branch {candidate}", prompt)
        self.assertIn(COMMISSIONS_SCOPES[0], prompt)
        self.assertEqual(env["ORCH_EXECUTION"], "cloud_relay")
        case._r5_command(
            cfg, "reopen", [b, "Not yet", "Codex2"], AI_NAME="Claude", ORCH_RUN_ID=run_id, REVIEWED_SHA=candidate,
        )
        self.assertEqual(case._r20_start(cfg)[:2], (False, "resource_admission:task_writer_active"))
        # Its process has ended.
        state = json.loads(case.state_file.read_text(encoding="utf-8"))
        state["workers"][run_id].update(status="completed", pid=2**22 + 1)
        case.write_runtime_state(state)
        ok, reason, _ = case._r20_start(cfg)
        self.assertTrue(ok, reason)

    def test_r27_finding4_cleaning_up_leaves_the_next_request_of_a_run_that_can_be_resumed(self) -> None:
        import approval_queue

        a, gone = "UX5-ATTRIBUTION", 2**22 + 1
        for name in ("resumed", "first session", "session only in its log"):
            for named in ("run", "reservation"):
                for answer in ("allow", "deny"):
                    for pruned_first in (True, False):
                        with self.subTest(name=name, named=named, answer=answer, pruned_first=pruned_first):
                            case = self._r21_case()
                            if name == "resumed":
                                cfg, lease = case._r25_suspended(gone)
                                asks = {"run": "run-a", "reservation": lease}[named]
                                with case._r5_resume(pid=gone, during=lambda: case._r21_ask(cfg, a, asks, "apr-2")) as spawned:
                                    case._r5_tick(cfg)
                                self.assertEqual(len(spawned), 1)
                            else:
                                cfg = case._r13_inbox_board()
                                cfg["providers"] = {"claude": {"runtime": {"cli": "claude"}}}
                                session = {"session_id": "session-1"}
                                if name != "first session":
                                    log = case.root / "run-a.log"
                                    log.write_text(json.dumps({"type": "system", **session}) + "\n", encoding="utf-8")
                                    session = {"log_path": str(log)}
                                lease = case._r24_without_pid(cfg, pid=gone, **session)
                                case._r21_ask(cfg, a, {"run": "run-a", "reservation": lease}[named], "apr-2")
                            self.assertEqual(case._r4_disk_workers()["run-a"]["status"], "running")
                            with case._r5_resume() as spawned:
                                if pruned_first:
                                    self.assertEqual(approval_queue.prune_stale_approvals(cfg), [])
                                case._r5_tick(cfg)
                                self.assertEqual(case._r4_disk_workers()["run-a"]["status"], "suspended_approval")
                                self.assertFalse(case.transfer(transfer_id="r27-asked").ok)
                                approval_queue.resolve_approval(cfg, "apr-2", decision=answer)
                                for _ in range(2):
                                    self.assertEqual(approval_queue.prune_stale_approvals(cfg), [])
                                    case._r5_tick(cfg)
                                self.assertEqual(len(spawned), int(answer == "allow"))

    def test_r27_finding4_cleaning_up_still_takes_what_no_run_goes_on_from(self) -> None:
        import approval_queue

        a, gone = "UX5-ATTRIBUTION", 2**22 + 1
        session = {"session_id": "session-1", "resume_token": "session-1"}
        for name, fields, kept in (
            ("can be resumed", {**session}, True), ("stalled", {**session, "status": "stalled"}, True),
            ("still runs", {"session_id": None, "resume_token": None, "pid": os.getpid()}, True),
            ("no session", {"session_id": None, "resume_token": None}, False),
            ("over", {**session, "status": "completed"}, False), ("failed", {**session, "status": "failed"}, False),
            ("no such seat", {**session, "provider": "codex"}, False),
        ):
            with self.subTest(name=name):
                case = self._r21_case()
                cfg = case._r13_inbox_board()
                case._r9_lease(cfg, "run-a", a, **{"status": "running", "pid": gone, "provider": "claude", **fields})
                case._r21_ask(cfg, a, "run-a", "apr-1")
                self.assertEqual(len(approval_queue.prune_stale_approvals(cfg)), int(not kept))

    def test_r27_finding4_a_run_that_reported_its_end_does_not_keep_a_request(self) -> None:
        """It is not resumed any more, so nobody has to decide about it before the card can go on."""
        import approval_queue

        a = "UX5-ATTRIBUTION"
        for told in ("final", "blocker", "on the way"):
            for stamped in (True, False):
                with self.subTest(told=told, stamped=stamped):
                    case = self._r21_case()
                    cfg = case._r13_inbox_board()
                    cfg["providers"] = {"claude": {"runtime": {"cli": "claude"}}}
                    lease = case._r24_without_pid(cfg, session_id="session-1", pid=2**22 + 1)
                    reader = {"AI_NAME": "Claude2", "ORCH_RUN_ID": "run-a", **({"ORCH_DISPATCH_LEASE_ID": lease} if stamped else {})}
                    if told == "blocker":
                        case._r5_command(cfg, "blocker", [a, "Wait", "Claude"], **reader)
                    else:
                        case._r5_command(
                            cfg, "progress", [a, "Told"], **reader, **({"WORKER_DELIVERY_FINAL": "1"} if told == "final" else {}),
                        )
                    case._r21_ask(cfg, a, "run-a", "apr-1")
                    self.assertEqual(len(approval_queue.prune_stale_approvals(cfg)), int(told != "on the way"))
                    for _ in range(2):
                        case._r5_tick(cfg)
                    run = case._r4_disk_workers().get("run-a")
                    self.assertEqual(run is None or runtime.is_terminal_worker(run), told != "on the way")

    def test_r27_a_run_with_a_blank_request_does_not_stop_the_poll(self) -> None:
        c = "UX5-THIRD"
        for request in (None, {}):
            with self.subTest(request=request):
                case = self._r21_case()
                cfg = case._r24_open_board(False, (c, ["elsewhere/"]))
                event = case._r12_enqueue(cfg, c, "claude", case.read_task(c), "owned_in_progress_dispatch")
                case.write_runtime_state({"workers": {"run-a": {
                    **case._r19_run("run-a", c, pid=os.getpid(), agent_id="claude", provider="claude", queue_event_id=event),
                    "request_snapshot": request,
                }}, "pending_handoff_keys": [], "queue": {"events": {event: {
                    "status": "started", "task_id": c, "worker_run_id": "run-a",
                }}}})
                case._r5_tick(cfg)
                self.assertFalse(case.transfer(transfer_id="r27-blank").ok)


    def test_r28_relay_uses_metadata_even_with_a_second_card(self):
        c = "UX5-THIRD"
        for place in ("lease", "pruned", "outstanding"):
            for scopes in ([], ["elsewhere/"], ["different/"]):
                with self.subTest(place=place, scopes=scopes):
                    case = self._r21_case()
                    cfg = case._r24_open_board(False, (c, ["elsewhere/"]))
                    card = case.read_task(c)
                    request = {
                        "task_id": c, "reason": "owned_in_progress_dispatch", "agent_id": "claude", "provider": "claude",
                        "delivery_mode": "claude_cli", "message": "Start", "context_files": [], "target_files": [],
                        "task": card, "metadata": {
                            "dispatch_task_id": c, "dispatch_role": "owner", "dispatch_agent": "Claude",
                            "task_branch": "claude/ux5-third", "mode": "execution",
                            "task": dict(card, task_class="report", mutates_canonical=False, write_scopes=scopes),
                        },
                    }
                    worker = case._r19_run("run-a", c, pid=os.getpid(), agent_id="claude", mode="claude_cli",
                                           metadata={"execution": "cloud_relay"}, request_snapshot=request)
                    self.assertEqual(case._r25_relayed(cfg, worker), (True, scopes))
                    self.assertEqual(case._r26_lands(scopes), not scopes)
                    case._r19_legacy(worker)
                    if place != "lease":
                        changes = dict(pid=None, delivery_phase="outstanding") if place == "outstanding" else {}
                        case._r27_prune(cfg, "run-a", **changes)
                    moved = case.transfer(transfer_id="tx1").ok
                    case._r27_scopes_moved()
                    free = scopes == ["elsewhere/"]
                    self.assertEqual((moved, case._r20_start(cfg)[0]), (free, free))

    def _r28_worker(self):
        cfg = self._r13_inbox_board()
        cfg["providers"] = {"claude": {"runtime": {"cli": "claude"}}}
        proc = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        self.addCleanup(proc.wait, timeout=10)
        self.addCleanup(proc.stdin.close)
        log = self.root / "worker.log"
        reservation = self._r24_without_pid(cfg, pid=proc.pid, session_id="session-1", log_path=str(log))
        event = self._r12_enqueue(cfg, "UX5-ATTRIBUTION", "claude2", self.read_task("UX5-ATTRIBUTION"), "owned_ready_dispatch")
        self._r9_lease(cfg, "run-a", queue_event_id=event)
        return cfg, proc, log, reservation

    def test_r28_approval_at_exit_or_without_event(self):
        import approval_queue

        for when in ("pid_is_alive", "update_from_log", "before"):
            for alias in (False, True):
                with self.subTest(when=when, alias=alias):
                    case = self._r21_case()
                    cfg, proc, log, reservation = case._r28_worker()

                    def ask():
                        case._r21_ask(cfg, "UX5-ATTRIBUTION", reservation if alias else "run-a", "apr-1")
                        if when != "update_from_log":
                            log.write_text(json.dumps({"type": "result", "session_id": "session-1",
                                                       "stop_reason": "tool_deferred", "deferred_tool_use": {"id": "tool-1"}}) + "\n")
                        proc.stdin.close()
                        proc.wait(timeout=10)

                    if when == "before":
                        ask()
                    if when != "pid_is_alive":
                        case.event_queue_file.write_text("")
                    with case._r5_resume() as spawned:
                        with case._r20_before(when, ask) if when != "before" else nullcontext():
                            case._r5_tick(cfg)
                        self.assertEqual(approval_queue.prune_stale_approvals(cfg), [])
                        case._r5_tick(cfg)
                        self.assertEqual(case._r4_disk_workers()["run-a"]["status"], "suspended_approval")
                        if when == "pid_is_alive":
                            self.assertEqual(case._r4_disk_workers()["run-a"]["deferred_tool_use"], {"id": "tool-1"})
                        self.assertFalse(case.transfer(transfer_id="tx1").ok)
                        approval_queue.resolve_approval(cfg, "apr-1", decision="allow")
                        for _ in range(2):
                            case._r5_tick(cfg)
                        self.assertEqual(len(spawned), 1)

    def test_r28_missing_event_cannot_release_a_pending_lease(self):
        import approval_queue

        for operation in ("start", "save"):
            for alias in (False, True):
                with self.subTest(operation=operation, alias=alias):
                    case = self._r21_case()
                    cfg = case._r13_inbox_board()
                    cfg["providers"] = {"claude": {"runtime": {"cli": "claude"}}}
                    reservation = case._r24_without_pid(cfg, pid=2**22+1, session_id="session-1")
                    case._r9_lease(cfg, "run-a", queue_event_id="evt-gone")
                    case._r21_ask(cfg, "UX5-ATTRIBUTION", reservation if alias else "run-a", "apr-1")
                    state = runtime_repo.default_state()
                    if operation == "start":
                        self.assertFalse(case._r4_start(cfg, state, case._r4_request("UX5-ATTRIBUTION", "claude2"))[0])
                    else:
                        runtime_repo.save_runtime_state(cfg, state)
                    self.assertEqual(approval_queue.prune_stale_approvals(cfg), [])
                    self.assertIn("run-a", case._r4_disk_workers())

    def test_r28_live_process_keeps_approval(self):
        import approval_queue

        for pruned, stopped, alias in itertools.product((False, True), repeat=3):
            with self.subTest(pruned=pruned, stopped=stopped, alias=alias):
                case = self._r21_case()
                cfg, proc, _, reservation = case._r28_worker()
                case._r21_ask(cfg, "UX5-ATTRIBUTION", reservation if alias else "run-a", "apr-1")
                runtime.mark_supervisor_stopped(cfg, reason="test", terminate_workers=False)
                state = runtime_repo.load_runtime_state(cfg)
                worker = state["workers"]["run-a"]
                if not stopped:
                    worker["pid"] = worker.pop("stopped_pid")
                if pruned:
                    runtime_repo.record_pruned_worker_evidence(state, "run-a", state["workers"].pop("run-a"))
                case.write_runtime_state(state)
                self.assertIsNone(proc.poll())
                self.assertEqual(approval_queue.prune_stale_approvals(cfg), [])
                self.assertFalse(case.transfer(transfer_id="tx1").ok)

    def test_r28_uncertain_log_is_not_a_consumed_delivery(self):
        outcome = dict(outcome="progress", summary="Saved work", task_status_written="progress", blocker=None, verification=["ok"])
        for damage, pruned in itertools.product(("missing", "short", "tail", "consumed"), (False, True)):
            with self.subTest(damage=damage, pruned=pruned):
                case = self._r21_case()
                log = case.root / "agy.jsonl"
                result = dict(outcome)
                if damage == "missing":
                    del result["verification"]
                line = json.dumps({"event": "result", "result": {"status": "SUCCESS", "structured_output": result}})
                log.write_text(line[:-4] if damage == "short" else line + "\n" + ('{"event":"log"}\n' * 70000 if damage == "tail" else ""))
                worker = dict(run_id="agy", task_id="UX5-ATTRIBUTION", mode="antigravity", status="completed", log_path=str(log))
                if damage == "consumed":
                    worker["consumed_result_id"] = outcome_id("agy", outcome)
                state = {"workers": {}}
                if pruned:
                    runtime_repo.record_pruned_worker_evidence(state, "agy", worker)
                else:
                    state["workers"]["agy"] = worker
                case.write_runtime_state(state)
                self.assertEqual(case.transfer(transfer_id="tx1").ok, damage == "consumed")

    def test_r29_terminal_antigravity_log_without_delivery(self):
        step = '{"event":"step_update","step":1}\n'
        error = '{"event":"result","result":{"status":"ERROR","error":{"message":"rate limit"}}}\n'
        for status, content, allow in (
            ("failed", error, True), ("superseded", step, True), ("completed", step, True),
            ("completed", step + error, True), ("failed", "", False), ("failed", step + "{", False),
            ("failed", "bad\n" + error, False), ("failed", step * 35000, False),
            ("failed", '{"event":"result","result":{"status":"UNKNOWN"}}\n' + error, False),
            ("completed", '{"event":"result","result":{"status":"SUCCESS"}}\n' + error, False),
            ("completed", '{"event":"result","result":42}\n', False),
        ):
            with self.subTest(status=status, sample=content[:80]):
                case = self._r21_case()
                log = case.root / "agy.jsonl"
                log.write_text(content)
                worker = dict(run_id="agy", task_id="UX5-ATTRIBUTION", mode="antigravity", status=status, log_path=str(log))
                case.write_runtime_state({"workers": {"agy": worker}})
                self.assertEqual(case.transfer(transfer_id="tx1").ok, allow)
                self.assertEqual(runtime_repo._is_pinned_pruned_evidence("agy", worker), not allow)

    def test_r30_antigravity_tail_requires_exact_consumption(self):
        outcome = dict(outcome="progress", summary="Saved work", task_status_written="progress", blocker=None, verification=["ok"])
        final = json.dumps({"event": "result", "result": {"status": "SUCCESS", "structured_output": outcome}})
        step = '{"event":"step_update","step":1}\n'
        prefixes = {"large": step * 35000, "stderr": "Warning: deprecated flag\n" + step, "blank": step + "\n"}
        receipt = outcome_id("agy", outcome)
        stale = outcome_id("agy", {**outcome, "summary": "Earlier work"})
        receipts = (
            ({}, False),
            (dict(consumed_result_id=stale, consumed_report_id=stale), False),
            (dict(consumed_result_id=receipt), True),
            (dict(consumed_result_id=stale, consumed_report_id=receipt), True),
        )
        for prefix, (fields, allow), pruned in itertools.product(prefixes, receipts, (False, True)):
            with self.subTest(prefix=prefix, fields=fields, pruned=pruned):
                case = self._r21_case()
                log = case.root / "agy.jsonl"
                log.write_text(prefixes[prefix] + final + "\n")
                worker = dict(run_id="agy", task_id="UX5-ATTRIBUTION", mode="antigravity",
                              status="completed", log_path=str(log), **fields)
                self.assertEqual(runtime_repo.worker_reported_outcome(worker), outcome)
                state = {"workers": {}}
                if pruned:
                    runtime_repo.record_pruned_worker_evidence(state, "agy", worker)
                    worker = state["maintenance"]["pruned_worker_evidence"]["agy"]
                else:
                    state["workers"]["agy"] = worker
                case.write_runtime_state(state)
                transferred = case.transfer(transfer_id="tx1").ok
                pinned = runtime_repo._is_pinned_pruned_evidence("agy", worker)
                self.assertEqual((transferred, pinned), (allow, not allow))

    def test_r29_incomplete_queue_preserves_lease(self):
        import approval_queue

        for how, operation in itertools.product(("blank", "no pending", "made anew"), ("poll", "save", "start")):
            with self.subTest(how=how, operation=operation):
                case = self._r21_case()
                cfg = case._r13_inbox_board()
                cfg["providers"] = {"claude": {"runtime": {"cli": "claude"}}}
                case._r24_without_pid(cfg, pid=2**22+1, session_id="session-1")
                case._r9_lease(cfg, "run-a", queue_event_id="evt-gone")
                orphan = how == "made anew"
                if not orphan:
                    case._r21_ask(cfg, "UX5-ATTRIBUTION", "run-a", "apr-1")
                with case._r15_without_approvals(how):
                    if operation == "poll":
                        case._r5_tick(cfg)
                    elif operation == "save":
                        runtime_repo.save_runtime_state(cfg, runtime_repo.default_state())
                    else:
                        with case._r4_delivery():
                            started, _, _ = case._r4_start(cfg, runtime_repo.default_state(),
                                                           case._r4_request("UX5-ATTRIBUTION", "claude2"))
                        self.assertEqual(started, orphan)
                if operation != "start" or not orphan:
                    self.assertEqual("run-a" in case._r4_disk_workers(), not orphan)
                if not orphan:
                    self.assertEqual(approval_queue.prune_stale_approvals(cfg), [])
                    self.assertFalse(case.transfer(transfer_id="tx1").ok)

    def test_r29_waiting_worker_uses_one_queue_snapshot(self):
        cfg = self._r13_inbox_board()
        self._r9_lease(cfg, "run-a", status="waiting_approval", pid=2**22+1)
        self._r21_ask(cfg, "UX5-ATTRIBUTION", "run-a", "apr-1")
        state = runtime_repo.load_runtime_state(cfg)
        original = Path.read_text
        reads = 0

        def transient_blank(path, *args, **kwargs):
            nonlocal reads
            if path == self.approval_file:
                reads += 1
                if reads <= 2:
                    return ""
            return original(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", transient_blank):
            runtime.poll_workers(cfg, state, {"providers": {}})
        self.assertGreater(reads, 0)
        self.assertEqual(state["workers"]["run-a"]["status"], "waiting_approval")

    def test_r29_prune_matches_ending_receipt_by_worker_key(self):
        import approval_queue

        cfg = self._r13_inbox_board()
        card = "UX5-ATTRIBUTION"
        worker = dict(provider="claude", task_id=card, status="running", pid=2**22+1, session_id="session-1")
        self.write_runtime_state({"workers": {"run-a": worker}})
        self._r21_ask(cfg, card, "run-a", "apr-1")
        self.assertEqual(approval_queue.prune_stale_approvals(cfg), [])
        board = self.read_board()
        task = next(t for t in board["tasks"] if t["id"] == card)
        task["worker_outcomes"] = {"run-a": {"outcome": "advanced", "command": "handoff"}}
        self.write_board(board)
        self.assertEqual([item["approval_id"] for item in approval_queue.prune_stale_approvals(cfg)], ["apr-1"])

    def test_r29_exit_during_prune_preserves_final_session(self):
        import approval_queue

        cfg, proc, log, reservation = self._r28_worker()
        state = runtime_repo.load_runtime_state(cfg)
        state["workers"]["run-a"].update(session_id=None, resume_token=None)
        self.write_runtime_state(state)
        log.write_text("")
        self._r21_ask(cfg, "UX5-ATTRIBUTION", reservation, "apr-1")
        check = approval_queue.worker_pid_alive_or_unknown

        def exit_before_check(worker):
            log.write_text('{"type":"result","session_id":"session-1","stop_reason":"tool_deferred"}\n')
            proc.stdin.close()
            proc.wait(timeout=10)
            return check(worker)

        with mock.patch.object(approval_queue, "worker_pid_alive_or_unknown", exit_before_check):
            self.assertEqual(approval_queue.prune_stale_approvals(cfg), [])
        self.assertIsNotNone(proc.poll())
        self.assertFalse(self.transfer(transfer_id="tx1").ok)


class MergedCandidateAncestorTransferTests(IsolatedTransferBoardCase):
    def _git(self, *args: str, cwd: Path | None = None) -> str:
        proc = subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
            cwd=cwd or self.root,
            check=True,
            capture_output=True,
            text=True,
        )
        return proc.stdout.strip()

    def _add_registered_worktree(self, name: str, *git_args: str, detach: bool = False) -> Path:
        if not hasattr(self, "_wt_parent"):
            temp_dir = tempfile.TemporaryDirectory()
            self.addCleanup(temp_dir.cleanup)
            self._wt_parent = Path(temp_dir.name)
        wt_path = self._wt_parent / name
        cmd = ["worktree", "add"]
        if detach:
            cmd.append("--detach")
        cmd.append(str(wt_path))
        cmd.extend(git_args)
        self._git(*cmd)

        def _cleanup_wt() -> None:
            if (self.root / ".git").exists():
                subprocess.run(
                    ["git", "-C", str(self.root), "worktree", "remove", "--force", str(wt_path)],
                    capture_output=True,
                    check=False,
                )

        self.addCleanup(_cleanup_wt)
        return wt_path

    def _commit_on_unattached_branch(
        self,
        branch: str,
        parent_sha: str,
        rel_path: str,
        content: str,
        message: str,
    ) -> str:
        blob_proc = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            cwd=self.root,
            input=content,
            check=True,
            capture_output=True,
            text=True,
        )
        blob_sha = blob_proc.stdout.strip()
        with tempfile.TemporaryDirectory() as idx_dir:
            idx_env = {**os.environ, "GIT_INDEX_FILE": str(Path(idx_dir) / "index")}
            for cmd in (
                ["git", "read-tree", parent_sha],
                ["git", "update-index", "--add", "--cacheinfo", f"100644,{blob_sha},{rel_path}"],
            ):
                subprocess.run(cmd, cwd=self.root, env=idx_env, check=True, capture_output=True, text=True)
            tree_proc = subprocess.run(
                ["git", "write-tree"],
                cwd=self.root,
                env=idx_env,
                check=True,
                capture_output=True,
                text=True,
            )
            tree_sha = tree_proc.stdout.strip()
        commit_sha = self._git("commit-tree", tree_sha, "-p", parent_sha, "-m", message)
        self._git("update-ref", f"refs/heads/{branch}", commit_sha)
        return commit_sha

    def _setup_squash_merged_ancestor_repo(
        self,
        *,
        source_status: str = "acceptance",
        extra_dev_commit: bool = True,
    ) -> dict[str, str]:
        self._git("init", "-b", "dev")
        (self.root / "README.md").write_text("base\n", encoding="utf-8")
        comm_dir = self.root / "apps/api/src/modules/commissions"
        comm_dir.mkdir(parents=True, exist_ok=True)
        (comm_dir / "payout.py").write_text("def payout(): return 0\n", encoding="utf-8")
        self._git("add", "README.md", "apps/api/src/modules/commissions/payout.py")
        self._git("commit", "-m", "base")
        base_sha = self._git("rev-parse", "HEAD")
        self._git("update-ref", "refs/remotes/origin/dev", base_sha)

        # Older branch with 5 commits ahead of origin/dev (mirrors ba126fc8 vs 4491bcf4).
        self._git("checkout", "-b", "claude/ux5-attribution", base_sha)
        for idx in range(1, 6):
            (comm_dir / f"old_{idx}.py").write_text(f"# old commit {idx}\n", encoding="utf-8")
            self._git("add", f"apps/api/src/modules/commissions/old_{idx}.py")
            self._git("commit", "-m", f"old step {idx}")
        old_tip_sha = self._git("rev-parse", "HEAD")

        # Intermediate unrelated dev commit so candidate merge is non-linear.
        mid_dev_sha = base_sha
        if extra_dev_commit:
            self._git("checkout", "dev")
            (self.root / "unrelated.txt").write_text("dev moved forward\n", encoding="utf-8")
            self._git("add", "unrelated.txt")
            self._git("commit", "-m", "unrelated dev commit")
            mid_dev_sha = self._git("rev-parse", "HEAD")

        # Candidate branch built on top of old_tip_sha (and incorporating mid_dev_sha if present).
        self._git("checkout", "-b", "antigravity2/ux5-attribution", old_tip_sha)
        if extra_dev_commit:
            self._git("merge", "--no-ff", mid_dev_sha, "-m", "sync dev")
        for idx in range(1, 3):
            (comm_dir / f"cand_{idx}.py").write_text(f"# cand commit {idx}\n", encoding="utf-8")
            self._git("add", f"apps/api/src/modules/commissions/cand_{idx}.py")
            self._git("commit", "-m", f"candidate step {idx}")
        candidate_sha = self._git("rev-parse", "HEAD")

        # Squash-merge candidate into dev (simulates GitHub squash merge).
        self._git("checkout", "dev")
        self._git("merge", "--squash", "antigravity2/ux5-attribution")
        self._git("commit", "-m", "squash merge candidate")
        merge_sha = self._git("rev-parse", "HEAD")
        self._git("update-ref", "refs/remotes/origin/dev", merge_sha)

        # Verify fixture matches the real-world ancestor scenario.
        ahead = int(self._git("rev-list", "--count", "origin/dev..refs/heads/claude/ux5-attribution"))
        self.assertEqual(ahead, 5)
        self.assertNotEqual(old_tip_sha, candidate_sha)
        anc = subprocess.run(
            ["git", "-C", str(self.root), "merge-base", "--is-ancestor", old_tip_sha, candidate_sha],
            check=False,
        )
        self.assertEqual(anc.returncode, 0)

        board = deepcopy(self.initial_board)
        board["tasks"][0].update(
            {
                "status": source_status,
                "owner": "Claude2",
                "reviewer": "Claude",
                "candidate_sha": candidate_sha,
                "merge_sha": merge_sha,
                "reviewed_sha": candidate_sha,
                "ci_sha": candidate_sha,
                "ci_status": "success",
                "candidate_generation": "gen-merged-1",
                "candidate_branch": "antigravity2/ux5-attribution",
                "candidate_review_handoff": {
                    "owner": "Claude2",
                    "reviewer": "Claude",
                    "candidate_sha": candidate_sha,
                    "candidate_generation": "gen-merged-1",
                    "candidate_branch": "antigravity2/ux5-attribution",
                },
                "acceptance_evidence": {"operational_acceptance_sha": merge_sha},
            }
        )
        self.write_board(board)
        return {
            "base_sha": base_sha,
            "old_tip_sha": old_tip_sha,
            "candidate_sha": candidate_sha,
            "merge_sha": merge_sha,
        }

    def _run_formal_transfer(self, transfer_id: str, *, scopes: list[str] | None = None):
        src_ver, tgt_ver = self.versions()
        payload = {
            "scopes": COMMISSIONS_SCOPES if scopes is None else scopes,
            "expected_source_version": src_ver,
            "expected_target_version": tgt_ver,
            "transfer_id": transfer_id,
        }
        return run_task_board_command(
            self.config,
            TRANSFER_WRITE_SCOPE_COMMAND,
            ["UX5-ATTRIBUTION", "UX5-BONUS", "Transfer after merged candidate covers ancestor"],
            environ={
                "AI_NAME": "Supervisor",
                TRANSFER_PAYLOAD_ENV: json.dumps(payload),
            },
        )

    def _reset_board_for_case(self, board: dict, runtime_state: dict | None = None) -> bytes:
        self.write_board(deepcopy(board))
        self.write_runtime_state(
            deepcopy(runtime_state)
            if runtime_state is not None
            else {"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}}
        )
        self.write_approval_queue({"version": 1, "pending": [], "history": []})
        if self.log_file.exists():
            self.log_file.unlink()
        return self.status_file.read_bytes()

    def test_reproduce_and_allow_equal_and_ancestor_branch_and_registered_worktree(self) -> None:
        info = self._setup_squash_merged_ancestor_repo(source_status="acceptance")
        base_board = self.read_board()

        # 1. Equal candidate branch only (ancestor branch temporarily absent).
        self._git("branch", "-D", "claude/ux5-attribution")
        self._reset_board_for_case(base_board)
        res_eq = self._run_formal_transfer("xfer-equal-branch")
        self.assertTrue(res_eq.ok, res_eq.error)
        self.assertEqual(len(self.read_logs()), 1)

        # Restore ancestor branch at old_tip_sha (5 commits ahead of origin/dev).
        self._git("branch", "claude/ux5-attribution", info["old_tip_sha"])

        # 2. Ancestor branch alongside candidate branch in status="acceptance" and status="blocked".
        for status in ("acceptance", "blocked"):
            with self.subTest(source_status=status):
                b = deepcopy(base_board)
                b["tasks"][0]["status"] = status
                self._reset_board_for_case(b)
                before_src = deepcopy(self.read_task("UX5-ATTRIBUTION"))
                res = self._run_formal_transfer(f"xfer-ancestor-branch-{status}")
                self.assertTrue(res.ok, res.error)
                after_src = self.read_task("UX5-ATTRIBUTION")
                self.assertEqual(after_src["write_scopes"], ATTRIBUTION_OWN_SCOPES)
                self.assertEqual(after_src["write_scope_version"], 1)
                self.assertEqual(self.read_task("UX5-BONUS")["write_scopes"], BONUS_OWN_SCOPES + COMMISSIONS_SCOPES)
                self.assertEqual(len(self.read_logs()), 1)
                for key in (
                    "status",
                    "candidate_sha",
                    "merge_sha",
                    "reviewed_sha",
                    "ci_sha",
                    "ci_status",
                    "candidate_generation",
                    "acceptance_evidence",
                    "required_acceptance",
                ):
                    self.assertEqual(after_src[key], before_src[key], f"source.{key} drifted")

        # 3. Registered worktrees: ancestor branch, detached at ancestor, at candidate_sha, and worker workspace_root.
        wt_old_branch = self._add_registered_worktree("wt-old-branch", "claude/ux5-attribution")
        wt_old_detached = self._add_registered_worktree("claude-ux5-attribution", info["old_tip_sha"], detach=True)
        wt_cand = self._add_registered_worktree("wt-cand", "antigravity2/ux5-attribution")
        self.assertTrue(wt_old_branch.exists() and wt_old_detached.exists() and wt_cand.exists())

        self._reset_board_for_case(
            base_board,
            {
                "workers": {
                    "w-done-old": {
                        "task_id": "UX5-ATTRIBUTION",
                        "status": "completed",
                        "workspace_root": str(wt_old_branch),
                    }
                },
                "pending_handoff_keys": [],
                "queue": {"events": {}},
            },
        )
        res_wt = self._run_formal_transfer("xfer-ancestor-worktrees")
        self.assertTrue(res_wt.ok, res_wt.error)
        self.assertEqual(len(self.read_logs()), 1)
        self.assertEqual(self.read_task("UX5-ATTRIBUTION")["write_scope_version"], 1)

    def test_rejects_post_candidate_and_diverged_commits_on_branch_and_worktree_with_zero_writes(self) -> None:
        info = self._setup_squash_merged_ancestor_repo(source_status="acceptance")
        base_board = self.read_board()
        wt_branch = self._add_registered_worktree("wt-ux5-attribution", "claude/ux5-attribution")
        wt_cand = self._add_registered_worktree("wt-cand-check", "antigravity2/ux5-attribution")

        # Post-candidate commit on candidate branch & worktree.
        (wt_cand / "extra_after_cand.py").write_text("# unmerged after candidate\n", encoding="utf-8")
        self._git("add", "extra_after_cand.py", cwd=wt_cand)
        self._git("commit", "-m", "post candidate commit", cwd=wt_cand)
        before_bytes = self._reset_board_for_case(
            base_board,
            {
                "workers": {
                    "w-done-cand": {
                        "task_id": "UX5-ATTRIBUTION",
                        "status": "completed",
                        "workspace_root": str(wt_cand),
                    }
                },
                "pending_handoff_keys": [],
                "queue": {"events": {}},
            },
        )
        res_post_cand_wt = self._run_formal_transfer("xfer-reject-post-cand-wt")
        self.assertFalse(res_post_cand_wt.ok)
        self.assertIn("Unmerged local commits", res_post_cand_wt.error)
        self.assertIn("in worktree", res_post_cand_wt.error)
        self.assert_board_unchanged(before_bytes, log_count=0)
        self._git("reset", "--hard", info["candidate_sha"], cwd=wt_cand)

        # Diverged commit on ancestor branch worktree (branched from old_tip_sha, not ancestor of candidate_sha).
        (wt_branch / "diverged.py").write_text("# diverged work\n", encoding="utf-8")
        self._git("add", "diverged.py", cwd=wt_branch)
        self._git("commit", "-m", "diverged from old tip", cwd=wt_branch)
        before_bytes = self._reset_board_for_case(
            base_board,
            {
                "workers": {
                    "w-done-div": {
                        "task_id": "UX5-ATTRIBUTION",
                        "status": "completed",
                        "workspace_root": str(wt_branch),
                    }
                },
                "pending_handoff_keys": [],
                "queue": {"events": {}},
            },
        )
        res_div_wt = self._run_formal_transfer("xfer-reject-diverged-wt")
        self.assertFalse(res_div_wt.ok)
        self.assertIn("Unmerged local commits", res_div_wt.error)
        self.assertIn("in worktree", res_div_wt.error)
        self.assert_board_unchanged(before_bytes, log_count=0)
        self._git("reset", "--hard", info["old_tip_sha"], cwd=wt_branch)

        # Remove registered worktrees so branch-only checks are not masked by worktree checks.
        self._git("worktree", "remove", "--force", str(wt_cand))
        self._git("worktree", "remove", "--force", str(wt_branch))

        # 1. Post-candidate commit on unattached candidate branch.
        self._commit_on_unattached_branch(
            "antigravity2/ux5-attribution",
            info["candidate_sha"],
            "extra_after_cand_br.py",
            "# unmerged after candidate on branch\n",
            "post candidate branch commit",
        )
        before_bytes = self._reset_board_for_case(base_board)
        res_post_cand_br = self._run_formal_transfer("xfer-reject-post-cand-br")
        self.assertFalse(res_post_cand_br.ok)
        self.assertIn("Unmerged local commits", res_post_cand_br.error)
        self.assertIn("on branch antigravity2/ux5-attribution", res_post_cand_br.error)
        self.assert_board_unchanged(before_bytes, log_count=0)
        self._git("update-ref", "refs/heads/antigravity2/ux5-attribution", info["candidate_sha"])

        # 2. Diverged commit on unattached ancestor branch (from old_tip_sha).
        self._commit_on_unattached_branch(
            "claude/ux5-attribution",
            info["old_tip_sha"],
            "diverged_br.py",
            "# diverged work on branch\n",
            "diverged from old tip on branch",
        )
        before_bytes = self._reset_board_for_case(base_board)
        res_div_br = self._run_formal_transfer("xfer-reject-diverged-br")
        self.assertFalse(res_div_br.ok)
        self.assertIn("Unmerged local commits", res_div_br.error)
        self.assertIn("on branch claude/ux5-attribution", res_div_br.error)
        self.assert_board_unchanged(before_bytes, log_count=0)
        self._git("update-ref", "refs/heads/claude/ux5-attribution", info["old_tip_sha"])

        # 3. Diverged unattached branch from base_sha (not ancestor of candidate_sha).
        self._commit_on_unattached_branch(
            "other/ux5-attribution",
            info["base_sha"],
            "from_base_br.py",
            "# from base on branch\n",
            "diverged from base on branch",
        )
        before_bytes = self._reset_board_for_case(base_board)
        res_div_base = self._run_formal_transfer("xfer-reject-diverged-base")
        self.assertFalse(res_div_base.ok)
        self.assertIn("Unmerged local commits", res_div_base.error)
        self.assertIn("on branch other/ux5-attribution", res_div_base.error)
        self.assert_board_unchanged(before_bytes, log_count=0)
        self._git("update-ref", "-d", "refs/heads/other/ux5-attribution")

    def test_rejects_missing_or_invalid_attribution_and_merge_evidence_for_ancestor_refs(self) -> None:
        info = self._setup_squash_merged_ancestor_repo(source_status="acceptance")
        base_board = self.read_board()
        wt_old = self._add_registered_worktree("wt-old-evidence", "claude/ux5-attribution")
        rt_with_wt = {
            "workers": {
                "w-old": {
                    "task_id": "UX5-ATTRIBUTION",
                    "status": "completed",
                    "workspace_root": str(wt_old),
                }
            },
            "pending_handoff_keys": [],
            "queue": {"events": {}},
        }

        # Create a commit not merged into origin/dev for merge_sha checks.
        self._git("checkout", "-b", "unmerged-tip", info["base_sha"])
        (self.root / "unmerged.txt").write_text("not in dev\n", encoding="utf-8")
        self._git("add", "unmerged.txt")
        self._git("commit", "-m", "unmerged")
        unmerged_sha = self._git("rev-parse", "HEAD")
        self._git("checkout", "dev")

        # Create an unrelated merged commit whose tree/patch does not match candidate_sha.
        (self.root / "other_merge.txt").write_text("other\n", encoding="utf-8")
        self._git("add", "other_merge.txt")
        self._git("commit", "-m", "other commit on dev")
        other_dev_sha = self._git("rev-parse", "HEAD")
        self._git("update-ref", "refs/remotes/origin/dev", other_dev_sha)

        bad_patches = [
            ("missing_merge_sha", {"merge_sha": ""}, "has unmerged candidate deliverable"),
            ("not_applicable_merge_sha", {"merge_sha": "not_applicable"}, "has unmerged candidate deliverable"),
            (
                "unmerged_merge_sha",
                {
                    "merge_sha": unmerged_sha,
                    "acceptance_evidence": {"operational_acceptance_sha": unmerged_sha},
                },
                f"Cannot verify merge_sha {unmerged_sha} for UX5-ATTRIBUTION: not an ancestor of origin/dev",
            ),
            (
                "mismatched_merge_sha",
                {
                    "merge_sha": other_dev_sha,
                    "acceptance_evidence": {"operational_acceptance_sha": other_dev_sha},
                },
                f"Cannot prove candidate_sha {info['candidate_sha']} belongs to merge_sha {other_dev_sha} for UX5-ATTRIBUTION",
            ),
            ("missing_generation", {"candidate_generation": ""}, "missing candidate_generation"),
            ("missing_reviewed_sha", {"reviewed_sha": ""}, "reviewed_sha does not match candidate_sha"),
            ("mismatched_reviewed_sha", {"reviewed_sha": info["old_tip_sha"]}, "reviewed_sha does not match candidate_sha"),
            ("mismatched_ci_sha", {"ci_sha": info["old_tip_sha"]}, "ci_sha does not match candidate_sha"),
            ("failed_ci_status", {"ci_status": "failed"}, "ci_status must be 'success'"),
            ("queued_ci_status", {"ci_status": "queued"}, "ci_status must be 'success'"),
            ("same_owner_reviewer", {"reviewer": "Claude2"}, "requires distinct owner and reviewer"),
            ("pending_acceptance_review", {"acceptance_review_request": {"state": "pending"}}, "unresolved acceptance_review_request"),
            (
                "reopened_same_candidate",
                {
                    "acceptance_review_request": {
                        "state": "reopened",
                        "task_id": "UX5-ATTRIBUTION",
                        "reviewer": "Claude",
                        "resolved_by": "Claude",
                        "resolved_at": "2026-12-30T00:00:00Z",
                        "request_id": "req-reopen-same",
                        "resolution": "reopen same candidate",
                        "candidate_generation": "gen-merged-1",
                        "candidate_sha": info["candidate_sha"],
                        "reviewed_sha": info["candidate_sha"],
                        "merge_sha": info["merge_sha"],
                    }
                },
                "review_allows_current_merge",
            ),
            (
                "mismatched_operational_evidence",
                {"acceptance_evidence": {"operational_acceptance_sha": info["base_sha"]}},
                "acceptance_evidence.operational_acceptance_sha does not match merge_sha",
            ),
        ]
        for label, patch, expected_error in bad_patches:
            with self.subTest(case=label):
                b = deepcopy(base_board)
                b["tasks"][0].update(patch)
                before_bytes = self._reset_board_for_case(b, rt_with_wt)
                res = self._run_formal_transfer(f"xfer-bad-{label}")
                self.assertFalse(res.ok, f"{label} unexpectedly succeeded")
                self.assertIn(expected_error, res.error, f"{label} failed for unexpected reason: {res.error}")
                self.assert_board_unchanged(before_bytes, log_count=0)

        # Fail-closed when git merge-base --is-ancestor returns exit code 128 or raises SubprocessError.
        real_run = subprocess.run
        for mode in ("exit128", "timeout"):
            with self.subTest(git_error=mode):
                before_bytes = self._reset_board_for_case(base_board, rt_with_wt)

                def _fail_anc(cmd, *args, **kwargs):
                    if (
                        isinstance(cmd, (list, tuple))
                        and "merge-base" in cmd
                        and "--is-ancestor" in cmd
                        and info["old_tip_sha"] in cmd
                        and info["candidate_sha"] in cmd
                    ):
                        if mode == "timeout":
                            raise subprocess.TimeoutExpired(cmd=cmd, timeout=15)
                        return subprocess.CompletedProcess(cmd, 128, stdout="", stderr="fatal: bad object")
                    return real_run(cmd, *args, **kwargs)

                with mock.patch.object(write_scope_transfer.subprocess, "run", side_effect=_fail_anc):
                    res = self._run_formal_transfer(f"xfer-git-err-{mode}")
                self.assertFalse(res.ok, f"{mode} unexpectedly succeeded")
                self.assertIn("Cannot verify ancestry of", res.error)
                self.assert_board_unchanged(before_bytes, log_count=0)

    def test_rejects_dirty_worktree_pending_approval_and_active_worker_on_ancestor_refs(self) -> None:
        info = self._setup_squash_merged_ancestor_repo(source_status="acceptance")
        base_board = self.read_board()
        wt_old = self._add_registered_worktree("wt-old-dirty", "claude/ux5-attribution")
        rt_with_wt = {
            "workers": {
                "w-old": {
                    "task_id": "UX5-ATTRIBUTION",
                    "status": "completed",
                    "workspace_root": str(wt_old),
                }
            },
            "pending_handoff_keys": [],
            "queue": {"events": {}},
        }

        # 1. Dirty registered worktree: untracked, modified, staged.
        (wt_old / "untracked.txt").write_text("dirty\n", encoding="utf-8")
        before_bytes = self._reset_board_for_case(base_board, rt_with_wt)
        res_untracked = self._run_formal_transfer("xfer-dirty-untracked")
        self.assertFalse(res_untracked.ok)
        self.assertIn("Unsaved uncommitted changes", res_untracked.error)
        self.assert_board_unchanged(before_bytes, log_count=0)
        (wt_old / "untracked.txt").unlink()

        target_file = wt_old / "apps/api/src/modules/commissions/old_1.py"
        orig_text = target_file.read_text(encoding="utf-8")
        target_file.write_text(orig_text + "# edited\n", encoding="utf-8")
        before_bytes = self._reset_board_for_case(base_board, rt_with_wt)
        res_mod = self._run_formal_transfer("xfer-dirty-mod")
        self.assertFalse(res_mod.ok)
        self.assertIn("Unsaved uncommitted changes", res_mod.error)
        self.assert_board_unchanged(before_bytes, log_count=0)

        self._git("add", "apps/api/src/modules/commissions/old_1.py", cwd=wt_old)
        before_bytes = self._reset_board_for_case(base_board, rt_with_wt)
        res_staged = self._run_formal_transfer("xfer-dirty-staged")
        self.assertFalse(res_staged.ok)
        self.assertIn("Unsaved uncommitted changes", res_staged.error)
        self.assert_board_unchanged(before_bytes, log_count=0)
        self._git("reset", "--hard", info["old_tip_sha"], cwd=wt_old)

        # 2. Pending approval in queue, task-level approval fields, pending board handoff.
        before_bytes = self._reset_board_for_case(base_board, rt_with_wt)
        self.write_approval_queue(
            {"version": 1, "pending": [{"approval_id": "apr-1", "task_id": "UX5-ATTRIBUTION", "status": "pending"}]}
        )
        res_apr = self._run_formal_transfer("xfer-pending-apr")
        self.assertFalse(res_apr.ok)
        self.assert_board_unchanged(before_bytes, log_count=0)

        for patch in (
            {"pending_approval": True},
            {"pending_review_decision": True},
        ):
            b = deepcopy(base_board)
            b["tasks"][0].update(patch)
            before_bytes = self._reset_board_for_case(b, rt_with_wt)
            res_fld = self._run_formal_transfer(f"xfer-pending-field-{next(iter(patch))}")
            self.assertFalse(res_fld.ok)
            self.assert_board_unchanged(before_bytes, log_count=0)

        b_handoff = deepcopy(base_board)
        b_handoff["handoffs"] = [{"task_id": "UX5-ATTRIBUTION", "from": "Claude", "to": "Claude2", "status": "pending"}]
        before_bytes = self._reset_board_for_case(b_handoff, rt_with_wt)
        res_ho = self._run_formal_transfer("xfer-pending-handoff")
        self.assertFalse(res_ho.ok)
        self.assert_board_unchanged(before_bytes, log_count=0)

        # 3. Active worker lease, live PID, and registered worktree held by another running worker.
        for label, workers in (
            ("running_owner", {"w-run": {"task_id": "UX5-ATTRIBUTION", "status": "running", "workspace_root": str(wt_old)}}),
            ("live_pid", {"w-pid": {"task_id": "UX5-ATTRIBUTION", "status": "completed", "workspace_root": str(wt_old), "pid": os.getpid()}}),
            (
                "held_by_other",
                {
                    "w-old": {"task_id": "UX5-ATTRIBUTION", "status": "completed", "workspace_root": str(wt_old)},
                    "w-other": {"task_id": "UX5-OTHER", "status": "running", "workspace_root": str(wt_old)},
                },
            ),
        ):
            with self.subTest(worker_case=label):
                before_bytes = self._reset_board_for_case(
                    base_board,
                    {"workers": workers, "pending_handoff_keys": [], "queue": {"events": {}}},
                )
                res_w = self._run_formal_transfer(f"xfer-worker-{label}")
                self.assertFalse(res_w.ok, f"{label} unexpectedly succeeded")
                self.assert_board_unchanged(before_bytes, log_count=0)

        # 4. Canonical checkout on ancestor branch with unsaved file in transferred scope.
        self._git("worktree", "remove", "--force", str(wt_old))
        self._git("checkout", "claude/ux5-attribution")
        unsaved_in_scope = self.root / "apps/api/src/modules/commissions/dirty_shared.py"
        unsaved_in_scope.write_text("# unsaved\n", encoding="utf-8")
        try:
            before_bytes = self._reset_board_for_case(base_board)
            res_shared = self._run_formal_transfer("xfer-dirty-shared-checkout")
            self.assertFalse(res_shared.ok)
            self.assertIn("Unsaved uncommitted changes", res_shared.error)
            self.assert_board_unchanged(before_bytes, log_count=0)
        finally:
            unsaved_in_scope.unlink(missing_ok=True)
            self._git("checkout", "dev")

    def test_three_round_formal_entrypoint_regression_zero_writes_on_reject_and_single_transfer(self) -> None:
        info = self._setup_squash_merged_ancestor_repo(source_status="blocked")
        base_board = self.read_board()
        wt_old = self._add_registered_worktree("wt-old-reg", "claude/ux5-attribution")
        wt_cand = self._add_registered_worktree("wt-cand-reg", "antigravity2/ux5-attribution")
        clean_rt = {
            "workers": {
                "w-old": {
                    "task_id": "UX5-ATTRIBUTION",
                    "status": "completed",
                    "workspace_root": str(wt_old),
                }
            },
            "pending_handoff_keys": [],
            "queue": {"events": {}},
        }

        for round_no in (1, 2, 3):
            with self.subTest(round=round_no):
                # Reject 1: post-candidate commit.
                (wt_cand / f"post_r{round_no}.py").write_text("# post\n", encoding="utf-8")
                self._git("add", f"post_r{round_no}.py", cwd=wt_cand)
                self._git("commit", "-m", f"post round {round_no}", cwd=wt_cand)
                before_bytes = self._reset_board_for_case(base_board, clean_rt)
                res = self._run_formal_transfer(f"r{round_no}-post")
                self.assertFalse(res.ok)
                self.assert_board_unchanged(before_bytes, log_count=0)
                self._git("reset", "--hard", info["candidate_sha"], cwd=wt_cand)

                # Reject 2: diverged commit on ancestor branch.
                (wt_old / f"div_r{round_no}.py").write_text("# div\n", encoding="utf-8")
                self._git("add", f"div_r{round_no}.py", cwd=wt_old)
                self._git("commit", "-m", f"div round {round_no}", cwd=wt_old)
                before_bytes = self._reset_board_for_case(base_board, clean_rt)
                res = self._run_formal_transfer(f"r{round_no}-div")
                self.assertFalse(res.ok)
                self.assert_board_unchanged(before_bytes, log_count=0)
                self._git("reset", "--hard", info["old_tip_sha"], cwd=wt_old)

                # Reject 3: dirty worktree.
                (wt_old / f"dirty_r{round_no}.py").write_text("# dirty\n", encoding="utf-8")
                before_bytes = self._reset_board_for_case(base_board, clean_rt)
                res = self._run_formal_transfer(f"r{round_no}-dirty")
                self.assertFalse(res.ok)
                self.assert_board_unchanged(before_bytes, log_count=0)
                (wt_old / f"dirty_r{round_no}.py").unlink()

                # Reject 4: missing merge evidence.
                b_miss = deepcopy(base_board)
                b_miss["tasks"][0]["merge_sha"] = ""
                before_bytes = self._reset_board_for_case(b_miss, clean_rt)
                res = self._run_formal_transfer(f"r{round_no}-missing-merge")
                self.assertFalse(res.ok)
                self.assert_board_unchanged(before_bytes, log_count=0)

                # Reject 5: pending approval.
                before_bytes = self._reset_board_for_case(base_board, clean_rt)
                self.write_approval_queue(
                    {"version": 1, "pending": [{"approval_id": f"apr-r{round_no}", "task_id": "UX5-ATTRIBUTION", "status": "pending"}]}
                )
                res = self._run_formal_transfer(f"r{round_no}-pending-apr")
                self.assertFalse(res.ok)
                self.assert_board_unchanged(before_bytes, log_count=0)

                # Reject 6: active worker.
                before_bytes = self._reset_board_for_case(
                    base_board,
                    {
                        "workers": {"w-active": {"task_id": "UX5-ATTRIBUTION", "status": "running"}},
                        "pending_handoff_keys": [],
                        "queue": {"events": {}},
                    },
                )
                res = self._run_formal_transfer(f"r{round_no}-active-worker")
                self.assertFalse(res.ok)
                self.assert_board_unchanged(before_bytes, log_count=0)

        # Clean valid transfer executes strictly once, replay and stale-version retries write nothing.
        self._reset_board_for_case(base_board, clean_rt)
        stale_src_ver, stale_tgt_ver = self.versions()
        res_ok = self._run_formal_transfer("xfer-single-ok")
        self.assertTrue(res_ok.ok, res_ok.error)
        self.assertEqual(len(self.read_logs()), 1)
        self.assertEqual(self.read_task("UX5-ATTRIBUTION")["write_scope_version"], 1)
        self.assertEqual(len(self.read_task("UX5-ATTRIBUTION")["write_scope_transfer_history"]), 1)
        self.assertEqual(len(self.read_task("UX5-BONUS")["write_scope_transfer_history"]), 1)
        committed_bytes = self.status_file.read_bytes()

        res_replay = self._run_formal_transfer("xfer-single-ok")
        self.assertFalse(res_replay.ok)
        self.assertIn("Replay rejected", res_replay.error)
        self.assert_board_unchanged(committed_bytes, log_count=1)

        res_stale = self.transfer(
            transfer_id="xfer-stale-retry",
            expected_source_version=stale_src_ver,
            expected_target_version=stale_tgt_ver,
        )
        self.assertFalse(res_stale.ok)
        self.assertIn("version mismatch", res_stale.error)
        self.assert_board_unchanged(committed_bytes, log_count=1)


class DeclaredOverlapDispatchSerializationTests(IsolatedTransferBoardCase):
    SHARED_SCOPES = ["api/openapi.yaml", "apps/admin/src/screens/"]

    def _make_card(
        self,
        task_id: str,
        owner: str,
        *,
        reviewer: str = "Codex",
        status: str = "backlog",
        write_scopes: list[str] | None = None,
        extra: dict | None = None,
    ) -> dict:
        card = {
            "id": task_id,
            "title": task_id,
            "phase": "UX v5",
            "owner": owner,
            "reviewer": reviewer,
            "status": status,
            "depends_on": [],
            "artifacts": list(self.SHARED_SCOPES if write_scopes is None else write_scopes),
            "acceptance": [f"{task_id} acceptance"],
            "write_scopes": list(self.SHARED_SCOPES if write_scopes is None else write_scopes),
            "next": f"{task_id} ready",
            "last_update": "2026-12-31T00:00:00Z",
            "candidate_lifecycle_version": 1,
            "task_class": "implementation",
            "mutates_canonical": True,
        }
        if extra:
            card.update(extra)
        return card

    def _merged_acceptance_fields(self, branch: str) -> dict:
        return {
            "candidate_sha": "a" * 40,
            "reviewed_sha": "a" * 40,
            "ci_sha": "a" * 40,
            "ci_status": "success",
            "merge_sha": "b" * 40,
            "candidate_generation": f"gen-{branch.replace('/', '-')}",
            "candidate_branch": branch,
            "required_acceptance": ["operational_acceptance_sha"],
        }

    def _run_dispatch_cycle(self, rt_state: dict) -> tuple[list[tuple[str, str]], dict]:
        delivered: list[tuple[str, str]] = []

        def fake_deliver(request):
            delivered.append((str(request.task_id), str(request.reason)))
            return DeliveryResult(
                True,
                "codex",
                request.agent_id,
                request.agent_id,
                True,
                False,
                run_id=f"run-{request.task_id}-{len(delivered)}",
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
        runtime_repo.save_runtime_state(self.config, rt_state)
        return delivered, rt_state

    def test_three_overlapping_open_cards_take_turns_with_single_active_writer(self) -> None:
        # Match IsolatedTransferBoardCase.config["agents"] order: claude2, claude, codex, codex2.
        board = {
            **deepcopy(self.initial_board),
            "tasks": [
                self._make_card("UX5-OVERLAP-1", "Claude2", status="backlog"),
                self._make_card("UX5-OVERLAP-2", "Claude", status="backlog"),
                self._make_card("UX5-OVERLAP-3", "Codex2", status="backlog"),
            ],
        }
        self.write_board(board)
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        rt_state = runtime_repo.load_runtime_state(self.config)

        # Round 1: all three overlap by declaration; strictly card 1 starts.
        delivered, rt_state = self._run_dispatch_cycle(rt_state)
        self.assertEqual([tid for tid, _ in delivered], ["UX5-OVERLAP-1"])
        events = runtime.load_event_queue(self.config)
        statuses_by_task = {
            e["task_id"]: rt_state["queue"]["events"][e["event_id"]]
            for e in events
        }
        self.assertEqual(statuses_by_task["UX5-OVERLAP-1"]["status"], "started")
        self.assertEqual(statuses_by_task["UX5-OVERLAP-2"]["status"], "failed")
        self.assertEqual(statuses_by_task["UX5-OVERLAP-2"]["error"], "dispatch_write_scope_changed")
        self.assertEqual(statuses_by_task["UX5-OVERLAP-3"]["status"], "failed")
        self.assertEqual(statuses_by_task["UX5-OVERLAP-3"]["error"], "dispatch_write_scope_changed")

        # While card 1 is still running, neither card 2 nor card 3 may start.
        delivered_active, rt_state = self._run_dispatch_cycle(rt_state)
        self.assertEqual(delivered_active, [])

        # Unsettled / unknown / live-PID runs on card 1 continue blocking card 2 and card 3.
        live_proc = subprocess.Popen(["sleep", "600"])
        self.addCleanup(live_proc.wait)
        self.addCleanup(live_proc.kill)
        card1_snapshot = deepcopy(self.read_task("UX5-OVERLAP-1"))
        unsettled_cases = [
            (
                "manual_pending_inbox",
                {
                    "workers": {
                        "w-c1-inbox": {
                            "run_id": "w-c1-inbox",
                            "task_id": "UX5-OVERLAP-1",
                            "agent_id": "claude2",
                            "provider": "claude",
                            "mode": "file_inbox",
                            "status": "manual_pending",
                            "request_snapshot": {"task_id": "UX5-OVERLAP-1", "metadata": {"task": card1_snapshot}},
                        }
                    },
                    "maintenance": {"pruned_worker_evidence": {}, "ended_runs": []},
                },
            ),
            (
                "mystery_state",
                {
                    "workers": {
                        "w-c1-mystery": {
                            "run_id": "w-c1-mystery",
                            "task_id": "UX5-OVERLAP-1",
                            "agent_id": "claude2",
                            "provider": "claude",
                            "status": "mystery_state",
                            "request_snapshot": {"task_id": "UX5-OVERLAP-1", "metadata": {"task": card1_snapshot}},
                        }
                    },
                    "maintenance": {"pruned_worker_evidence": {}, "ended_runs": []},
                },
            ),
            (
                "completed_with_live_pid",
                {
                    "workers": {
                        "w-c1-live": {
                            "run_id": "w-c1-live",
                            "task_id": "UX5-OVERLAP-1",
                            "agent_id": "claude2",
                            "provider": "claude",
                            "status": "completed",
                            "pid": live_proc.pid,
                            "request_snapshot": {"task_id": "UX5-OVERLAP-1", "metadata": {"task": card1_snapshot}},
                        }
                    },
                    "maintenance": {"pruned_worker_evidence": {}, "ended_runs": []},
                },
            ),
            (
                "pruned_evidence_with_live_pid",
                {
                    "workers": {},
                    "maintenance": {
                        "pruned_worker_evidence": {
                            "w-c1-pruned": {
                                "run_id": "w-c1-pruned",
                                "task_id": "UX5-OVERLAP-1",
                                "agent_id": "claude2",
                                "provider": "claude",
                                "status": "completed",
                                "pid": live_proc.pid,
                                "request_snapshot": {"task_id": "UX5-OVERLAP-1", "metadata": {"task": card1_snapshot}},
                            }
                        },
                        "ended_runs": [],
                    },
                },
            ),
        ]
        # Move card 1 to review so dispatcher only attempts card 2 and card 3 owners.
        b_c1_done = self.read_board()
        b_c1_done["tasks"][0]["status"] = "review"
        b_c1_done["tasks"][0]["candidate_sha"] = "1" * 40
        b_c1_done["tasks"][0]["candidate_generation"] = "gen-c1"
        self.write_board(b_c1_done)

        for label, state_payload in unsettled_cases:
            with self.subTest(unsettled=label):
                self.event_queue_file.write_text("", encoding="utf-8")
                self.write_runtime_state({**state_payload, "pending_handoff_keys": [], "queue": {"events": {}}})
                cur_state = runtime_repo.load_runtime_state(self.config)
                blocked_deliv, cur_state = self._run_dispatch_cycle(cur_state)
                writer_deliv = [pair for pair in blocked_deliv if pair[1] != "review_ready_dispatch"]
                self.assertEqual(writer_deliv, [])
                for e in runtime.load_event_queue(self.config):
                    if e["task_id"] in {"UX5-OVERLAP-2", "UX5-OVERLAP-3"}:
                        rec = cur_state["queue"]["events"][e["event_id"]]
                        self.assertEqual(rec["status"], "failed")
                        self.assertEqual(rec["error"], "dispatch_write_scope_changed")

        # Terminate live process so card 1's execution is genuinely finished.
        live_proc.kill()
        live_proc.wait()
        self.event_queue_file.write_text("", encoding="utf-8")
        self.write_runtime_state(
            {
                "workers": {
                    "w-c1-live": {
                        "run_id": "w-c1-live",
                        "task_id": "UX5-OVERLAP-1",
                        "agent_id": "claude2",
                        "provider": "claude",
                        "status": "completed",
                        "pid": live_proc.pid,
                        "request_snapshot": {"task_id": "UX5-OVERLAP-1", "metadata": {"task": card1_snapshot}},
                    }
                },
                "pending_handoff_keys": [],
                "queue": {"events": {}},
                "maintenance": {"pruned_worker_evidence": {}, "ended_runs": []},
            }
        )
        rt_after_c1 = runtime_repo.load_runtime_state(self.config)
        delivered_c2, rt_after_c1 = self._run_dispatch_cycle(rt_after_c1)
        writer_c2 = [tid for tid, reason in delivered_c2 if reason != "review_ready_dispatch"]
        self.assertEqual(writer_c2, ["UX5-OVERLAP-2"])
        c3_events = [
            rt_after_c1["queue"]["events"][e["event_id"]]
            for e in runtime.load_event_queue(self.config)
            if e["task_id"] == "UX5-OVERLAP-3"
        ]
        self.assertTrue(c3_events)
        self.assertEqual(c3_events[-1]["status"], "failed")
        self.assertEqual(c3_events[-1]["error"], "dispatch_write_scope_changed")

        # Finish card 2 cleanly and transition it to merged acceptance; card 3 now starts.
        card2_snapshot = deepcopy(self.read_task("UX5-OVERLAP-2"))
        b_c2_done = self.read_board()
        b_c2_done["tasks"][1]["status"] = "acceptance"
        b_c2_done["tasks"][1].update(self._merged_acceptance_fields("claude/ux5-overlap-2"))
        self.write_board(b_c2_done)
        self.event_queue_file.write_text("", encoding="utf-8")
        self.write_runtime_state(
            {
                "workers": {
                    "w-c1-live": {
                        "run_id": "w-c1-live",
                        "task_id": "UX5-OVERLAP-1",
                        "agent_id": "claude2",
                        "provider": "claude",
                        "status": "completed",
                        "pid": live_proc.pid,
                        "request_snapshot": {"task_id": "UX5-OVERLAP-1", "metadata": {"task": card1_snapshot}},
                    },
                    "w-c2-done": {
                        "run_id": "w-c2-done",
                        "task_id": "UX5-OVERLAP-2",
                        "agent_id": "claude",
                        "provider": "claude",
                        "status": "completed",
                        "request_snapshot": {"task_id": "UX5-OVERLAP-2", "metadata": {"task": card2_snapshot}},
                    },
                },
                "pending_handoff_keys": [],
                "queue": {"events": {}},
                "maintenance": {"pruned_worker_evidence": {}, "ended_runs": []},
            }
        )
        rt_after_c2 = runtime_repo.load_runtime_state(self.config)
        delivered_c3, _ = self._run_dispatch_cycle(rt_after_c2)
        writer_c3 = [
            tid
            for tid, reason in delivered_c3
            if reason in {"owned_ready_dispatch", "owned_in_progress_dispatch"}
        ]
        self.assertEqual(writer_c3, ["UX5-OVERLAP-3"])
        self.assertIn(("UX5-OVERLAP-2", "acceptance_ready_dispatch"), delivered_c3)

    def test_declared_overlap_across_open_statuses_does_not_block_dispatch(self) -> None:
        sibling_cases = [
            ("backlog", {}),
            ("todo", {}),
            ("in_progress", {}),
            ("blocked", {"waiting_for": "Codex"}),
            ("review", {"candidate_sha": "c" * 40, "candidate_generation": "gen-rev-1"}),
            ("integrating", {"candidate_sha": "c" * 40, "reviewed_sha": "c" * 40, "ci_status": "success"}),
            ("acceptance", self._merged_acceptance_fields("codex2/ux5-sibling")),
        ]
        for sib_status, sib_extra in sibling_cases:
            with self.subTest(sibling_status=sib_status):
                ready_card = self._make_card("UX5-READY", "Claude2", status="backlog")
                sibling_card = self._make_card(
                    "UX5-SIBLING",
                    "Codex2",
                    status=sib_status,
                    extra=sib_extra,
                )
                board = {**deepcopy(self.initial_board), "tasks": [ready_card, sibling_card]}
                self.write_board(board)
                self.event_queue_file.write_text("", encoding="utf-8")
                self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})

                self.assertEqual(
                    write_scope_transfer.find_write_scope_conflicts(board, "UX5-READY", self.SHARED_SCOPES),
                    [],
                )
                task_map = {t["id"]: t for t in board["tasks"]}
                wake_event = {
                    "event_id": f"evt-wake-{sib_status}",
                    "target_agent": "Claude2",
                    "task_id": "UX5-READY",
                    "reason": "status_changed",
                    "task": ready_card,
                }
                self.assertIsNone(runtime.stale_dispatch_skip_message(self.config, wake_event, task_map))

                rt_state = runtime_repo.load_runtime_state(self.config)
                delivered, _ = self._run_dispatch_cycle(rt_state)
                self.assertIn(("UX5-READY", "owned_ready_dispatch"), delivered)

    def test_acceptance_owner_evidence_dispatch_not_blocked_by_declared_overlap(self) -> None:
        acc_card = self._make_card(
            "UX5-ACC-OWNER",
            "Claude2",
            status="acceptance",
            extra=self._merged_acceptance_fields("claude2/ux5-acc-owner"),
        )
        board = {
            **deepcopy(self.initial_board),
            "tasks": [
                acc_card,
                self._make_card("UX5-OVL-BACKLOG", "Codex2", status="backlog"),
                self._make_card("UX5-OVL-BLOCKED", "Claude", status="blocked", extra={"waiting_for": "Codex"}),
                self._make_card(
                    "UX5-OVL-REVIEW",
                    "Codex",
                    reviewer="Codex2",
                    status="review",
                    extra={"candidate_sha": "d" * 40, "candidate_generation": "gen-rev-2"},
                ),
            ],
        }
        self.write_board(board)
        self.event_queue_file.write_text("", encoding="utf-8")
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})

        rt_state = runtime_repo.load_runtime_state(self.config)
        delivered, _ = self._run_dispatch_cycle(rt_state)
        self.assertIn(("UX5-ACC-OWNER", "acceptance_ready_dispatch"), delivered)

        # Legacy watcher wakeup must also pass stale_dispatch_skip_message and start_worker_for_request.
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        task_map = {t["id"]: t for t in board["tasks"]}
        wake_event = {
            "event_id": "evt-acc-wake",
            "target_agent": "Claude2",
            "task_id": "UX5-ACC-OWNER",
            "reason": "status_changed",
            "task": acc_card,
        }
        self.assertIsNone(runtime.stale_dispatch_skip_message(self.config, wake_event, task_map))

        req = runtime.DeliveryRequest(
            agent_id="claude2",
            provider="claude",
            delivery_mode="codex",
            message="Wake acceptance owner",
            task_id="UX5-ACC-OWNER",
            reason="status_changed",
            metadata={"mode": "execution", "task": deepcopy(acc_card)},
        )
        fresh_state = runtime_repo.load_runtime_state(self.config)
        with (
            mock.patch.object(
                runtime,
                "ensure_execution_workspace",
                return_value=(self.root, "dev", "dev", "existing_worktree"),
            ),
            mock.patch.object(runtime, "build_adapter") as adapter,
        ):
            adapter.return_value.deliver.return_value = DeliveryResult(
                True, "codex", "claude2", "claude2", True, False, run_id="run-acc-wake"
            )
            ok, outcome, _ = runtime.start_worker_for_request(
                self.config,
                fresh_state,
                {"providers": {}},
                req,
                queue_event_id=None,
                attempt_count=1,
                event_id_for_log=None,
            )
        self.assertTrue(ok, outcome)

    def test_formal_transfer_keeps_exclusive_dispatch_until_closed_or_retransferred(self) -> None:
        xfer = self.transfer(transfer_id="xfer-excl-1")
        self.assertTrue(xfer.ok, xfer.error)

        transferred_path = "apps/api/src/modules/commissions/payout.py"
        non_transferred_bonus_path = "apps/api/src/modules/finance/"
        base_board = self.read_board()
        base_board["tasks"][1]["owner"] = "Codex2"
        base_board["tasks"][1]["reviewer"] = "Codex"
        third_card = self._make_card("UX5-THIRD", "Claude", write_scopes=[transferred_path])
        fourth_card = self._make_card(
            "UX5-FOURTH", "Codex", reviewer="Codex2", write_scopes=[non_transferred_bonus_path]
        )

        for holder_status, holder_extra in (
            ("backlog", {}),
            ("blocked", {"waiting_for": "Codex"}),
            ("review", {"candidate_sha": "e" * 40, "candidate_generation": "gen-b-rev"}),
            ("acceptance", self._merged_acceptance_fields("codex2/ux5-bonus")),
        ):
            with self.subTest(holder_status=holder_status):
                board = deepcopy(base_board)
                board["tasks"][1]["status"] = holder_status
                board["tasks"][1].update(holder_extra)
                board["tasks"].extend([deepcopy(third_card), deepcopy(fourth_card)])
                self.write_board(board)
                self.event_queue_file.write_text("", encoding="utf-8")
                self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})

                conflicts_third = write_scope_transfer.find_write_scope_conflicts(
                    board, "UX5-THIRD", [transferred_path]
                )
                self.assertTrue(conflicts_third)
                self.assertTrue(all(cid == "UX5-BONUS" for cid, _, _ in conflicts_third))

                conflicts_fourth = write_scope_transfer.find_write_scope_conflicts(
                    board, "UX5-FOURTH", [non_transferred_bonus_path]
                )
                self.assertEqual(conflicts_fourth, [])

                task_map = {t["id"]: t for t in board["tasks"]}
                wake_third = {
                    "event_id": f"evt-third-{holder_status}",
                    "target_agent": "Claude",
                    "task_id": "UX5-THIRD",
                    "reason": "status_changed",
                    "task": third_card,
                }
                skip_msg = runtime.stale_dispatch_skip_message(self.config, wake_third, task_map)
                self.assertIsNotNone(skip_msg)
                self.assertIn("write_scopes conflict", skip_msg)

                wake_fourth = {
                    "event_id": f"evt-fourth-{holder_status}",
                    "target_agent": "Codex",
                    "task_id": "UX5-FOURTH",
                    "reason": "status_changed",
                    "task": fourth_card,
                }
                self.assertIsNone(runtime.stale_dispatch_skip_message(self.config, wake_fourth, task_map))

                rt_state = runtime_repo.load_runtime_state(self.config)
                delivered, rt_state = self._run_dispatch_cycle(rt_state)
                delivered_ids = [tid for tid, _ in delivered]
                self.assertNotIn("UX5-THIRD", delivered_ids)
                third_events = [
                    rt_state["queue"]["events"][e["event_id"]]
                    for e in runtime.load_event_queue(self.config)
                    if e["task_id"] == "UX5-THIRD"
                ]
                self.assertTrue(third_events)
                self.assertEqual(third_events[-1]["status"], "failed")
                self.assertEqual(third_events[-1]["error"], "dispatch_write_scope_changed")
                if holder_status in {"backlog", "blocked", "acceptance"}:
                    self.assertIn("UX5-FOURTH", delivered_ids)
                if holder_status == "review":
                    # Codex is UX5-BONUS's reviewer (higher priority than owned_ready UX5-FOURTH).
                    self.assertIn(("UX5-BONUS", "review_ready_dispatch"), delivered)
                    req_fourth = runtime.DeliveryRequest(
                        agent_id="codex",
                        provider="codex",
                        delivery_mode="codex",
                        message="Wake UX5-FOURTH",
                        task_id="UX5-FOURTH",
                        reason="status_changed",
                        metadata={"mode": "execution", "task": deepcopy(fourth_card)},
                    )
                    self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
                    with (
                        mock.patch.object(
                            runtime,
                            "ensure_execution_workspace",
                            return_value=(self.root, "dev", "dev", "existing_worktree"),
                        ),
                        mock.patch.object(runtime, "build_adapter") as adapter,
                    ):
                        adapter.return_value.deliver.return_value = DeliveryResult(
                            True, "codex", "codex", "codex", True, False, run_id="run-fourth-review"
                        )
                        ok_fourth, outcome_fourth, _ = runtime.start_worker_for_request(
                            self.config,
                            runtime_repo.load_runtime_state(self.config),
                            {"providers": {}},
                            req_fourth,
                            queue_event_id=None,
                            attempt_count=1,
                            event_id_for_log=None,
                        )
                    self.assertTrue(ok_fourth, outcome_fourth)
                if holder_status == "backlog":
                    # Once UX5-FOURTH is not actively writing finance/, UX5-BONUS dispatches cleanly.
                    bonus_only_board = deepcopy(base_board)
                    bonus_only_board["tasks"].append(deepcopy(third_card))
                    self.write_board(bonus_only_board)
                    self.event_queue_file.write_text("", encoding="utf-8")
                    self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
                    bonus_deliv, bonus_state = self._run_dispatch_cycle(runtime_repo.load_runtime_state(self.config))
                    self.assertIn("UX5-BONUS", [tid for tid, _ in bonus_deliv])
                    self.assertNotIn("UX5-THIRD", [tid for tid, _ in bonus_deliv])
                    bonus_third_events = [
                        bonus_state["queue"]["events"][e["event_id"]]
                        for e in runtime.load_event_queue(self.config)
                        if e["task_id"] == "UX5-THIRD"
                    ]
                    self.assertTrue(bonus_third_events)
                    self.assertEqual(bonus_third_events[-1]["status"], "failed")
                    self.assertEqual(bonus_third_events[-1]["error"], "dispatch_write_scope_changed")

        # Partial split of a formally transferred directory tracks remaining and moved parts separately.
        dir_scope = "apps/api/src/modules/commissions/"
        bonus_py = f"{dir_scope}bonus.py"
        split_py = f"{dir_scope}split.py"
        policy_py = f"{dir_scope}policy.py"
        self.create_commissions_files(["bonus.py", "split.py", "policy.py"])
        split_board = deepcopy(base_board)
        split_board["tasks"].append(
            self._make_card("UX5-SPLIT-TARGET", "Claude", write_scopes=["apps/api/src/modules/split_target/"])
        )
        self.write_board(split_board)
        self.event_queue_file.write_text("", encoding="utf-8")
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})

        res_split = self.transfer(
            source_id="UX5-BONUS",
            target_id="UX5-SPLIT-TARGET",
            scopes=[bonus_py],
            remaining_scopes={dir_scope: [split_py, policy_py]},
            transfer_id="xfer-excl-split-1",
        )
        self.assertTrue(res_split.ok, res_split.error)
        after_split = self.read_board()
        self.assertEqual(
            write_scope_transfer.find_write_scope_conflicts(
                after_split, "UX5-BONUS", self.read_task("UX5-BONUS")["write_scopes"]
            ),
            [],
        )
        self.assertEqual(
            write_scope_transfer.find_write_scope_conflicts(
                after_split, "UX5-SPLIT-TARGET", self.read_task("UX5-SPLIT-TARGET")["write_scopes"]
            ),
            [],
        )
        self.assertEqual(
            [c[0] for c in write_scope_transfer.find_write_scope_conflicts(after_split, "UX5-PROBE", [split_py])],
            ["UX5-BONUS"],
        )
        self.assertEqual(
            [c[0] for c in write_scope_transfer.find_write_scope_conflicts(after_split, "UX5-PROBE", [bonus_py])],
            ["UX5-SPLIT-TARGET"],
        )

        # Re-transferring split.py moves exclusivity from UX5-BONUS to UX5-SPLIT-TARGET.
        res_retransfer = self.transfer(
            source_id="UX5-BONUS",
            target_id="UX5-SPLIT-TARGET",
            scopes=[split_py],
            transfer_id="xfer-excl-split-2",
        )
        self.assertTrue(res_retransfer.ok, res_retransfer.error)
        after_retransfer = self.read_board()
        self.assertEqual(
            [c[0] for c in write_scope_transfer.find_write_scope_conflicts(after_retransfer, "UX5-PROBE", [split_py])],
            ["UX5-SPLIT-TARGET"],
        )
        self.assertEqual(
            [c[0] for c in write_scope_transfer.find_write_scope_conflicts(after_retransfer, "UX5-PROBE", [policy_py])],
            ["UX5-BONUS"],
        )

        # Closing the holder releases exclusivity so overlapping cards may dispatch.
        for closed_status in ("done", "superseded"):
            with self.subTest(closed_status=closed_status):
                closed_board = deepcopy(after_retransfer)
                for t in closed_board["tasks"]:
                    if t["id"] == "UX5-SPLIT-TARGET":
                        t["status"] = closed_status
                closed_board["tasks"].append(
                    self._make_card("UX5-AFTER-CLOSE", "Claude", write_scopes=[split_py])
                )
                self.write_board(closed_board)
                self.event_queue_file.write_text("", encoding="utf-8")
                self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
                self.assertEqual(
                    write_scope_transfer.find_write_scope_conflicts(closed_board, "UX5-AFTER-CLOSE", [split_py]),
                    [],
                )
                rt_state = runtime_repo.load_runtime_state(self.config)
                delivered, _ = self._run_dispatch_cycle(rt_state)
                self.assertIn(("UX5-AFTER-CLOSE", "owned_ready_dispatch"), delivered)

    def test_malformed_transfer_history_fails_closed_at_dispatch(self) -> None:
        base_entry = {
            "transfer_id": "xfer-bad-1",
            "direction": "in",
            "source_task_id": "UX5-SRC",
            "target_task_id": "UX5-BAD-HIST",
            "scopes": ["apps/api/src/modules/commissions/"],
            "remaining_scopes": {},
        }
        malformed_histories = [
            ("not_a_list", "not-a-list"),
            ("dict_instead_of_list", {"bad": 1}),
            ("entry_not_mapping", ["not-a-mapping"]),
            ("invalid_direction", [{**base_entry, "direction": "sideways"}]),
            ("missing_transfer_id", [{**base_entry, "transfer_id": ""}]),
            ("mismatched_target_on_in", [{**base_entry, "target_task_id": "UX5-OTHER"}]),
            ("mismatched_source_on_out", [{**base_entry, "direction": "out", "source_task_id": "UX5-OTHER", "target_task_id": "UX5-DST"}]),
            ("equal_source_and_target", [{**base_entry, "source_task_id": "UX5-BAD-HIST"}]),
            ("empty_scopes", [{**base_entry, "scopes": []}]),
            ("non_mapping_remaining", [{**base_entry, "remaining_scopes": ["apps/api/"]}]),
            ("empty_remaining_list", [{**base_entry, "remaining_scopes": {"apps/api/src/modules/commissions/": []}}]),
            (
                "outgoing_split_missing_remaining",
                [
                    base_entry,
                    {
                        "transfer_id": "xfer-bad-2",
                        "direction": "out",
                        "source_task_id": "UX5-BAD-HIST",
                        "target_task_id": "UX5-DST",
                        "scopes": ["apps/api/src/modules/commissions/bonus.py"],
                        "remaining_scopes": {},
                    },
                ],
            ),
        ]
        for label, bad_history in malformed_histories:
            for holder_scopes in ([], None, ["apps/api/src/modules/unrelated/"]):
                with self.subTest(case=label, holder_scopes=holder_scopes):
                    ready_card = self._make_card("UX5-READY", "Claude2", status="backlog")
                    bad_card = self._make_card(
                        "UX5-BAD-HIST",
                        "Codex2",
                        status="blocked",
                        write_scopes=[],
                        extra={"write_scope_transfer_history": bad_history},
                    )
                    bad_card["write_scopes"] = holder_scopes
                    board = {**deepcopy(self.initial_board), "tasks": [ready_card, bad_card]}
                    self.write_board(board)
                    self.event_queue_file.write_text("", encoding="utf-8")
                    self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})

                    with self.assertRaises(SystemExit):
                        write_scope_transfer.find_write_scope_conflicts(board, "UX5-READY", self.SHARED_SCOPES)

                    task_map = {t["id"]: t for t in board["tasks"]}
                    wake_event = {
                        "event_id": f"evt-bad-{label}",
                        "target_agent": "Claude2",
                        "task_id": "UX5-READY",
                        "reason": "status_changed",
                        "task": ready_card,
                    }
                    skip_msg = runtime.stale_dispatch_skip_message(self.config, wake_event, task_map)
                    self.assertIsNotNone(skip_msg)
                    self.assertIn("invalid write_scopes", skip_msg)

                    rt_state = runtime_repo.load_runtime_state(self.config)
                    delivered, rt_state = self._run_dispatch_cycle(rt_state)
                    self.assertEqual(delivered, [])
                    ready_events = [
                        rt_state["queue"]["events"][e["event_id"]]
                        for e in runtime.load_event_queue(self.config)
                        if e["task_id"] == "UX5-READY"
                    ]
                    self.assertTrue(ready_events)
                    self.assertEqual(ready_events[-1]["status"], "failed")
                    self.assertEqual(ready_events[-1]["error"], "dispatch_write_scope_changed")

        # Self-corrupted transfer history on the requesting card also fails closed.
        self_bad = self._make_card(
            "UX5-SELF-BAD",
            "Claude2",
            status="backlog",
            extra={"write_scope_transfer_history": "corrupt"},
        )
        self_board = {**deepcopy(self.initial_board), "tasks": [self_bad]}
        self.write_board(self_board)
        self.event_queue_file.write_text("", encoding="utf-8")
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        with self.assertRaises(SystemExit):
            write_scope_transfer.find_write_scope_conflicts(self_board, "UX5-SELF-BAD", self.SHARED_SCOPES)
        rt_self = runtime_repo.load_runtime_state(self.config)
        delivered_self, rt_self = self._run_dispatch_cycle(rt_self)
        self.assertEqual(delivered_self, [])
        self.assertTrue(
            any(rec["error"] == "dispatch_write_scope_changed" for rec in rt_self["queue"]["events"].values())
        )

    def test_strict_board_mutations_and_transfers_keep_declared_conflict_refusal(self) -> None:
        shared = ["api/openapi.yaml"]
        board = {
            **deepcopy(self.initial_board),
            "tasks": [
                self._make_card("UX5-OPEN-A", "Claude2", write_scopes=shared),
                self._make_card("UX5-OPEN-B", "Codex2", write_scopes=["apps/api/src/modules/finance/"]),
                self._make_card("UX5-CLOSED-C", "Claude", status="done", write_scopes=shared),
            ],
        }
        self.write_board(board)
        before_bytes = self.status_file.read_bytes()

        # 1. Creating a new overlapping card via assign is rejected.
        res_new = run_task_board_command(
            self.config,
            "assign",
            ["UX5-NEW", "Codex", "Codex2", "New overlapping card"],
            environ={"AI_NAME": "Supervisor", "TASK_METADATA_JSON": json.dumps({"write_scopes": shared})},
        )
        self.assertFalse(res_new.ok)
        self.assertIn("UX5-OPEN-A", res_new.error)
        self.assert_board_unchanged(before_bytes)

        # 2. Expanding an existing card into an overlapping declared scope is rejected.
        res_expand = run_task_board_command(
            self.config,
            "assign",
            ["UX5-OPEN-B", "Codex2", "Codex"],
            environ={
                "AI_NAME": "Supervisor",
                "TASK_METADATA_JSON": json.dumps({"write_scopes": ["apps/api/src/modules/finance/", *shared]}),
            },
        )
        self.assertFalse(res_expand.ok)
        self.assertIn("UX5-OPEN-A", res_expand.error)
        self.assert_board_unchanged(before_bytes)

        # 3. Reactivating a done card with overlapping declared scope is rejected across entrypoints.
        for cmd, args, env in (
            ("reopen", ["UX5-CLOSED-C", "Reopen overlap"], {"AI_NAME": "Supervisor"}),
            ("start", ["UX5-CLOSED-C", "Start overlap"], {"AI_NAME": "Claude"}),
            (
                "assign",
                ["UX5-CLOSED-C", "Claude", "Codex"],
                {"AI_NAME": "Supervisor", "TASK_METADATA_JSON": json.dumps({"status": "backlog"})},
            ),
        ):
            with self.subTest(reactivate=cmd):
                res_re = run_task_board_command(self.config, cmd, args, environ=env)
                self.assertFalse(res_re.ok)
                self.assertIn("UX5-OPEN-A", res_re.error)
                self.assert_board_unchanged(before_bytes)

        # 4. Transfer colliding with a third open card's declared scope is rejected.
        xfer_board = deepcopy(self.initial_board)
        xfer_board["tasks"].append(
            self._make_card("UX5-THIRD-OPEN", "Codex", reviewer="Codex2", status="todo", write_scopes=COMMISSIONS_SCOPES)
        )
        self.write_board(xfer_board)
        res_xfer = self.transfer(transfer_id="xfer-strict-third")
        self.assertFalse(res_xfer.ok)
        self.assertIn("UX5-THIRD-OPEN", res_xfer.error)

    def _setup_abc_board(
        self,
        a_scopes: list[str],
        b_scopes: list[str],
        c_scopes: list[str],
    ) -> None:
        board = {
            **deepcopy(self.initial_board),
            "tasks": [
                self._make_card("TASK-A", "Claude2", reviewer="Codex", status="backlog", write_scopes=a_scopes),
                self._make_card("TASK-B", "Claude", reviewer="Codex", status="backlog", write_scopes=b_scopes),
                self._make_card("TASK-C", "Codex2", reviewer="Codex", status="backlog", write_scopes=c_scopes),
            ],
        }
        self.write_board(board)
        self.event_queue_file.write_text("", encoding="utf-8")
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})

    def _add_probe_with_holders_blocked(self, probe_scopes: list[str]) -> tuple[dict, dict]:
        board = self.read_board()
        for task in board["tasks"]:
            task["status"] = "blocked"
            task["waiting_for"] = "Codex"
        probe = self._make_card("PROBE", "Codex", reviewer="Codex2", status="backlog", write_scopes=probe_scopes)
        board["tasks"].append(probe)
        self.write_board(board)
        self.event_queue_file.write_text("", encoding="utf-8")
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        return board, probe

    def _assert_probe_rejected_both_entries(
        self,
        board: dict,
        probe: dict,
        *,
        expected_skip_substring: str,
    ) -> None:
        task_map = {t["id"]: t for t in board["tasks"]}
        wake = {
            "event_id": "evt-probe",
            "target_agent": "Codex",
            "task_id": "PROBE",
            "reason": "assignee_changed",
            "task": probe,
        }
        skip = runtime.stale_dispatch_skip_message(self.config, wake, task_map)
        self.assertIsNotNone(skip)
        self.assertIn(expected_skip_substring, skip)

        rt_state = runtime_repo.load_runtime_state(self.config)
        delivered, rt_state = self._run_dispatch_cycle(rt_state)
        self.assertEqual(delivered, [])
        probe_events = [
            rt_state["queue"]["events"][e["event_id"]]
            for e in runtime.load_event_queue(self.config)
            if e["task_id"] == "PROBE"
        ]
        self.assertTrue(probe_events)
        self.assertEqual(probe_events[-1]["status"], "failed")
        self.assertEqual(probe_events[-1]["error"], "dispatch_write_scope_changed")

    def test_f1_parent_directory_split_emptying_transferred_subdir_allows_dispatch(self) -> None:
        d_scope = "apps/api/src/modules/commissions/"
        s_scope = f"{d_scope}sub/"
        self.create_commissions_files(["sub/a.py", "b.py"])
        self._setup_abc_board(["left-a/", s_scope], ["left-b/"], ["left-c/"])

        res_t1 = self.transfer(source_id="TASK-A", target_id="TASK-B", scopes=[s_scope], transfer_id="f1-xfer-1")
        self.assertTrue(res_t1.ok, res_t1.error)
        res_assign = run_task_board_command(
            self.config,
            "assign",
            ["TASK-B", "Claude", "Codex"],
            environ={
                "AI_NAME": "Supervisor",
                "TASK_METADATA_JSON": json.dumps({"write_scopes": ["left-b/", d_scope]}),
            },
        )
        self.assertTrue(res_assign.ok, res_assign.error)
        res_t2 = self.transfer(
            source_id="TASK-B",
            target_id="TASK-C",
            scopes=[f"{s_scope}a.py"],
            remaining_scopes={d_scope: [f"{d_scope}b.py"]},
            transfer_id="f1-xfer-2",
        )
        self.assertTrue(res_t2.ok, res_t2.error)

        board = self.read_board()
        task_map = {t["id"]: t for t in board["tasks"]}
        for tid in ("TASK-A", "TASK-B", "TASK-C"):
            card = task_map[tid]
            self.assertEqual(
                write_scope_transfer.find_write_scope_conflicts(board, tid, card["write_scopes"]),
                [],
            )
            wake = {
                "event_id": f"evt-{tid}",
                "target_agent": card["owner"],
                "task_id": tid,
                "reason": "assignee_changed",
                "task": card,
            }
            self.assertIsNone(runtime.stale_dispatch_skip_message(self.config, wake, task_map))

        delivered, _ = self._run_dispatch_cycle(runtime_repo.load_runtime_state(self.config))
        self.assertEqual(sorted(tid for tid, _ in delivered), ["TASK-A", "TASK-B", "TASK-C"])

        # History-less control board with the same final scopes produces the same dispatch result.
        control_board = deepcopy(board)
        for task in control_board["tasks"]:
            task.pop("write_scope_transfer_history", None)
        self.write_board(control_board)
        self.event_queue_file.write_text("", encoding="utf-8")
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        control_delivered, _ = self._run_dispatch_cycle(runtime_repo.load_runtime_state(self.config))
        self.assertEqual(
            sorted(tid for tid, _ in control_delivered),
            sorted(tid for tid, _ in delivered),
        )

        # C still exclusively holds sub/a.py while B's declared-only b.py does not block PROBE.
        self.write_board(board)
        probe_c_board, probe_c = self._add_probe_with_holders_blocked([f"{s_scope}a.py"])
        self.assertEqual(
            [c[0] for c in write_scope_transfer.find_write_scope_conflicts(probe_c_board, "PROBE", [f"{s_scope}a.py"])],
            ["TASK-C"],
        )
        self._assert_probe_rejected_both_entries(
            probe_c_board,
            probe_c,
            expected_skip_substring="write_scopes conflict",
        )

        self.write_board(board)
        probe_b_board, probe_b = self._add_probe_with_holders_blocked([f"{d_scope}b.py"])
        self.assertEqual(
            write_scope_transfer.find_write_scope_conflicts(probe_b_board, "PROBE", [f"{d_scope}b.py"]),
            [],
        )
        task_map_b = {t["id"]: t for t in probe_b_board["tasks"]}
        wake_b = {
            "event_id": "evt-probe-b",
            "target_agent": "Codex",
            "task_id": "PROBE",
            "reason": "assignee_changed",
            "task": probe_b,
        }
        self.assertIsNone(runtime.stale_dispatch_skip_message(self.config, wake_b, task_map_b))
        deliv_b, _ = self._run_dispatch_cycle(runtime_repo.load_runtime_state(self.config))
        self.assertEqual([(tid, r) for tid, r in deliv_b], [("PROBE", "owned_ready_dispatch")])

        # Genuinely missing remaining_scopes on an outgoing split of S still fails closed.
        missing_board = deepcopy(board)
        for task in missing_board["tasks"]:
            if task["id"] in {"TASK-B", "TASK-C"}:
                idx = 1 if task["id"] == "TASK-B" else 0
                task["write_scope_transfer_history"][idx]["remaining_scopes"] = {}
        with self.assertRaises(SystemExit):
            write_scope_transfer.find_write_scope_conflicts(missing_board, "TASK-A", ["left-a/"])

    def test_f2_simultaneous_subdir_and_parent_split_merges_retained_intersections(self) -> None:
        d_scope = "apps/api/src/modules/commissions/"
        s_scope = f"{d_scope}sub/"
        self.create_commissions_files(["sub/a.py", "sub/keep/k.py", "b.py"])
        self._setup_abc_board(["left-a/", s_scope], ["left-b/"], ["left-c/"])

        res_t1 = self.transfer(source_id="TASK-A", target_id="TASK-B", scopes=[s_scope], transfer_id="f2-xfer-1")
        self.assertTrue(res_t1.ok, res_t1.error)
        res_assign = run_task_board_command(
            self.config,
            "assign",
            ["TASK-B", "Claude", "Codex"],
            environ={
                "AI_NAME": "Supervisor",
                "TASK_METADATA_JSON": json.dumps({"write_scopes": ["left-b/", s_scope, d_scope]}),
            },
        )
        self.assertTrue(res_assign.ok, res_assign.error)
        res_t2 = self.transfer(
            source_id="TASK-B",
            target_id="TASK-C",
            scopes=[f"{s_scope}a.py"],
            remaining_scopes={
                s_scope: [f"{s_scope}keep/k.py"],
                d_scope: [f"{d_scope}b.py", f"{s_scope}keep/"],
            },
            transfer_id="f2-xfer-2",
        )
        self.assertTrue(res_t2.ok, res_t2.error)

        base_board = self.read_board()
        # PROBE targeting sub/keep/future.py must be blocked by TASK-B across both entries.
        probe_keep_board, probe_keep = self._add_probe_with_holders_blocked([f"{s_scope}keep/future.py"])
        self.assertEqual(
            [
                c[0]
                for c in write_scope_transfer.find_write_scope_conflicts(
                    probe_keep_board,
                    "PROBE",
                    [f"{s_scope}keep/future.py"],
                )
            ],
            ["TASK-B"],
        )
        self._assert_probe_rejected_both_entries(
            probe_keep_board,
            probe_keep,
            expected_skip_substring="write_scopes conflict",
        )

        # Declared-only D/b.py must NOT be locked by the transferred sub/keep/ intersection.
        self.write_board(base_board)
        probe_b_board, probe_b = self._add_probe_with_holders_blocked([f"{d_scope}b.py"])
        self.assertEqual(
            write_scope_transfer.find_write_scope_conflicts(probe_b_board, "PROBE", [f"{d_scope}b.py"]),
            [],
        )
        task_map_b = {t["id"]: t for t in probe_b_board["tasks"]}
        wake_b = {
            "event_id": "evt-probe-declared-b",
            "target_agent": "Codex",
            "task_id": "PROBE",
            "reason": "assignee_changed",
            "task": probe_b,
        }
        self.assertIsNone(runtime.stale_dispatch_skip_message(self.config, wake_b, task_map_b))
        deliv_b, _ = self._run_dispatch_cycle(runtime_repo.load_runtime_state(self.config))
        self.assertEqual([(tid, r) for tid, r in deliv_b], [("PROBE", "owned_ready_dispatch")])

    def test_f3_rejects_null_cleared_inconsistent_and_invalid_split_history_while_preserving_compat(self) -> None:
        d_scope = "apps/api/src/modules/commissions/"
        self.create_commissions_files(["a.py", "b.py"])

        tamper_cases = [
            "null_hist",
            "empty_hist",
            "deleted_hist",
            "unrelated_rem",
            "overlap_rem",
            "cross_task_rem_mismatch",
        ]
        for case in tamper_cases:
            with self.subTest(case=case):
                self._setup_abc_board(["left-a/", d_scope], ["left-b/"], ["left-c/"])
                self.assertTrue(
                    self.transfer(source_id="TASK-A", target_id="TASK-B", scopes=[d_scope], transfer_id=f"f3-{case}-1").ok
                )
                self.assertTrue(
                    self.transfer(
                        source_id="TASK-B",
                        target_id="TASK-C",
                        scopes=[f"{d_scope}a.py"],
                        remaining_scopes={d_scope: [f"{d_scope}b.py"]},
                        transfer_id=f"f3-{case}-2",
                    ).ok
                )
                board = self.read_board()
                task_b = next(t for t in board["tasks"] if t["id"] == "TASK-B")
                if case == "null_hist":
                    task_b["write_scope_transfer_history"] = None
                elif case == "empty_hist":
                    task_b["write_scope_transfer_history"] = []
                elif case == "deleted_hist":
                    task_b.pop("write_scope_transfer_history")
                elif case == "unrelated_rem":
                    task_b["write_scope_transfer_history"][1]["remaining_scopes"] = {d_scope: ["unrelated/"]}
                elif case == "overlap_rem":
                    task_b["write_scope_transfer_history"][1]["remaining_scopes"] = {d_scope: [f"{d_scope}a.py"]}
                elif case == "cross_task_rem_mismatch":
                    task_b["write_scope_transfer_history"][1]["remaining_scopes"] = {d_scope: [f"{d_scope}c.py"]}
                self.write_board(board)

                probe_board, probe = self._add_probe_with_holders_blocked([f"{d_scope}b.py"])
                with self.assertRaises(SystemExit):
                    write_scope_transfer.find_write_scope_conflicts(probe_board, "PROBE", [f"{d_scope}b.py"])
                self._assert_probe_rejected_both_entries(
                    probe_board,
                    probe,
                    expected_skip_substring="invalid write_scopes",
                )

        # Split-rule violations still fail closed even when counterparts A and C are archived.
        for standalone_case, bad_rem in (
            ("unrelated_rem_archived", {d_scope: ["unrelated/"]}),
            ("overlap_rem_archived", {d_scope: [f"{d_scope}a.py"]}),
        ):
            with self.subTest(case=standalone_case):
                self._setup_abc_board(["left-a/", d_scope], ["left-b/"], ["left-c/"])
                self.assertTrue(
                    self.transfer(
                        source_id="TASK-A",
                        target_id="TASK-B",
                        scopes=[d_scope],
                        transfer_id=f"f3-{standalone_case}-1",
                    ).ok
                )
                self.assertTrue(
                    self.transfer(
                        source_id="TASK-B",
                        target_id="TASK-C",
                        scopes=[f"{d_scope}a.py"],
                        remaining_scopes={d_scope: [f"{d_scope}b.py"]},
                        transfer_id=f"f3-{standalone_case}-2",
                    ).ok
                )
                board = self.read_board()
                board["tasks"] = [t for t in board["tasks"] if t["id"] == "TASK-B"]
                board["tasks"][0]["write_scope_transfer_history"][1]["remaining_scopes"] = bad_rem
                self.write_board(board)
                probe_board, probe = self._add_probe_with_holders_blocked([f"{d_scope}b.py"])
                with self.assertRaises(SystemExit):
                    write_scope_transfer.find_write_scope_conflicts(probe_board, "PROBE", [f"{d_scope}b.py"])
                self._assert_probe_rejected_both_entries(
                    probe_board,
                    probe,
                    expected_skip_substring="invalid write_scopes",
                )

        # Compatibility: transfer-free cards (no key or []) and open card with archived/closed counterpart.
        compat_board = {
            **deepcopy(self.initial_board),
            "tasks": [
                self._make_card("NO-HIST", "Claude2", status="backlog", write_scopes=["left-n1/"]),
                self._make_card(
                    "EMPTY-HIST",
                    "Claude",
                    status="backlog",
                    write_scopes=["left-n2/"],
                    extra={"write_scope_transfer_history": []},
                ),
            ],
        }
        self.write_board(compat_board)
        self.event_queue_file.write_text("", encoding="utf-8")
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        compat_deliv, _ = self._run_dispatch_cycle(runtime_repo.load_runtime_state(self.config))
        self.assertEqual(sorted(tid for tid, _ in compat_deliv), ["EMPTY-HIST", "NO-HIST"])

        for counterpart_mode in ("archived", "done"):
            with self.subTest(counterpart=counterpart_mode):
                self._setup_abc_board(["left-a/", d_scope], ["left-b/"], ["left-c/"])
                self.assertTrue(
                    self.transfer(
                        source_id="TASK-A",
                        target_id="TASK-B",
                        scopes=[d_scope],
                        transfer_id=f"f3-compat-{counterpart_mode}",
                    ).ok
                )
                board = self.read_board()
                if counterpart_mode == "archived":
                    board["tasks"] = [t for t in board["tasks"] if t["id"] == "TASK-B"]
                else:
                    board["tasks"] = [t for t in board["tasks"] if t["id"] in {"TASK-A", "TASK-B"}]
                    for t in board["tasks"]:
                        if t["id"] == "TASK-A":
                            t["status"] = "done"
                self.write_board(board)
                probe_board, probe = self._add_probe_with_holders_blocked([f"{d_scope}b.py"])
                self.assertEqual(
                    [c[0] for c in write_scope_transfer.find_write_scope_conflicts(probe_board, "PROBE", [f"{d_scope}b.py"])],
                    ["TASK-B"],
                )
                self._assert_probe_rejected_both_entries(
                    probe_board,
                    probe,
                    expected_skip_substring="write_scopes conflict",
                )

    def test_f4_unhashable_direction_fails_closed_with_system_exit_not_type_error(self) -> None:
        d_scope = "apps/api/src/modules/commissions/"
        self.create_commissions_files(["a.py", "b.py"])
        for bad_dir in ([], {}, 123, None):
            with self.subTest(bad_direction=bad_dir):
                self._setup_abc_board(["left-a/", d_scope], ["left-b/"], ["left-c/"])
                self.assertTrue(
                    self.transfer(
                        source_id="TASK-A",
                        target_id="TASK-B",
                        scopes=[d_scope],
                        transfer_id=f"f4-dir-{type(bad_dir).__name__}",
                    ).ok
                )
                board = self.read_board()
                task_b = next(t for t in board["tasks"] if t["id"] == "TASK-B")
                task_b["write_scope_transfer_history"][0]["direction"] = bad_dir
                self.write_board(board)

                probe_board, probe = self._add_probe_with_holders_blocked([f"{d_scope}b.py"])
                with self.assertRaises(SystemExit):
                    write_scope_transfer.find_write_scope_conflicts(probe_board, "PROBE", [f"{d_scope}b.py"])
                self._assert_probe_rejected_both_entries(
                    probe_board,
                    probe,
                    expected_skip_substring="invalid write_scopes",
                )

    def test_f5_parent_split_non_overlapping_transferred_subdir_then_retransfer_dispatches_cleanly(self) -> None:
        d_scope = "apps/api/src/modules/commissions/"
        s_scope = f"{d_scope}sub/"
        self.create_commissions_files(["sub/x.py", "a.py"])
        self._setup_abc_board(["left-a/", s_scope], ["left-b/"], ["left-c/"])

        res_t1 = self.transfer(source_id="TASK-A", target_id="TASK-B", scopes=[s_scope], transfer_id="f5-xfer-1")
        self.assertTrue(res_t1.ok, res_t1.error)
        res_assign = run_task_board_command(
            self.config,
            "assign",
            ["TASK-B", "Claude", "Codex"],
            environ={
                "AI_NAME": "Supervisor",
                "TASK_METADATA_JSON": json.dumps({"write_scopes": ["left-b/", d_scope]}),
            },
        )
        self.assertTrue(res_assign.ok, res_assign.error)
        res_t2 = self.transfer(
            source_id="TASK-B",
            target_id="TASK-C",
            scopes=[f"{d_scope}a.py"],
            remaining_scopes={d_scope: [f"{s_scope}x.py"]},
            transfer_id="f5-xfer-2",
        )
        self.assertTrue(res_t2.ok, res_t2.error)
        res_t3 = self.transfer(
            source_id="TASK-B",
            target_id="TASK-C",
            scopes=[f"{s_scope}x.py"],
            transfer_id="f5-xfer-3",
        )
        self.assertTrue(res_t3.ok, res_t3.error)

        board = self.read_board()
        task_map = {t["id"]: t for t in board["tasks"]}
        for tid in ("TASK-A", "TASK-B", "TASK-C"):
            card = task_map[tid]
            self.assertEqual(
                write_scope_transfer.find_write_scope_conflicts(board, tid, card["write_scopes"]),
                [],
            )
            wake = {
                "event_id": f"evt-f5-{tid}",
                "target_agent": card["owner"],
                "task_id": tid,
                "reason": "assignee_changed",
                "task": card,
            }
            self.assertIsNone(runtime.stale_dispatch_skip_message(self.config, wake, task_map))

        delivered, _ = self._run_dispatch_cycle(runtime_repo.load_runtime_state(self.config))
        self.assertEqual(sorted(tid for tid, _ in delivered), ["TASK-A", "TASK-B", "TASK-C"])

        # History-less control board with the exact same final scopes produces the same dispatch result.
        control_board = deepcopy(board)
        for task in control_board["tasks"]:
            task.pop("write_scope_transfer_history", None)
        self.write_board(control_board)
        self.event_queue_file.write_text("", encoding="utf-8")
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": [], "queue": {"events": {}}})
        control_delivered, _ = self._run_dispatch_cycle(runtime_repo.load_runtime_state(self.config))
        self.assertEqual(sorted(tid for tid, _ in control_delivered), ["TASK-A", "TASK-B", "TASK-C"])

        # TASK-C still exclusively holds sub/x.py across all entries.
        self.write_board(board)
        probe_board, probe = self._add_probe_with_holders_blocked([f"{s_scope}x.py"])
        self.assertEqual(
            [
                c[0]
                for c in write_scope_transfer.find_write_scope_conflicts(
                    probe_board,
                    "PROBE",
                    [f"{s_scope}x.py"],
                )
            ],
            ["TASK-C"],
        )
        self._assert_probe_rejected_both_entries(
            probe_board,
            probe,
            expected_skip_substring="write_scopes conflict",
        )

    def test_f6_retained_sibling_declared_scope_inside_transferred_dir_keeps_exclusivity(self) -> None:
        d_scope = "apps/api/src/modules/commissions/"
        s_scope = f"{d_scope}sub/"
        self.create_commissions_files(["sub/a.py", "sub/keep/k.py"])
        self._setup_abc_board(["left-a/", s_scope], ["left-b/"], ["left-c/"])

        res_t1 = self.transfer(source_id="TASK-A", target_id="TASK-B", scopes=[s_scope], transfer_id="f6-xfer-1")
        self.assertTrue(res_t1.ok, res_t1.error)
        res_assign = run_task_board_command(
            self.config,
            "assign",
            ["TASK-B", "Claude", "Codex"],
            environ={
                "AI_NAME": "Supervisor",
                "TASK_METADATA_JSON": json.dumps({"write_scopes": ["left-b/", s_scope, f"{s_scope}keep/"]}),
            },
        )
        self.assertTrue(res_assign.ok, res_assign.error)
        res_t2 = self.transfer(
            source_id="TASK-B",
            target_id="TASK-C",
            scopes=[f"{s_scope}a.py"],
            remaining_scopes={s_scope: [f"{s_scope}keep/k.py"]},
            transfer_id="f6-xfer-2",
        )
        self.assertTrue(res_t2.ok, res_t2.error)

        base_board = self.read_board()
        # PROBE targeting sub/keep/future.py must stay exclusively blocked by TASK-B.
        probe_keep_board, probe_keep = self._add_probe_with_holders_blocked([f"{s_scope}keep/future.py"])
        self.assertEqual(
            [
                c[0]
                for c in write_scope_transfer.find_write_scope_conflicts(
                    probe_keep_board,
                    "PROBE",
                    [f"{s_scope}keep/future.py"],
                )
            ],
            ["TASK-B"],
        )
        self._assert_probe_rejected_both_entries(
            probe_keep_board,
            probe_keep,
            expected_skip_substring="write_scopes conflict",
        )

        # Closing TASK-C and re-assigning S to TASK-B must NOT re-lock the already-transferred-out sub/a.py,
        # while keeping sub/keep/future.py exclusively locked by TASK-B.
        closed_board = deepcopy(base_board)
        for task in closed_board["tasks"]:
            if task["id"] == "TASK-C":
                task["status"] = "done"
        self.write_board(closed_board)
        res_reassign = run_task_board_command(
            self.config,
            "assign",
            ["TASK-B", "Claude", "Codex"],
            environ={
                "AI_NAME": "Supervisor",
                "TASK_METADATA_JSON": json.dumps({"write_scopes": ["left-b/", s_scope]}),
            },
        )
        self.assertTrue(res_reassign.ok, res_reassign.error)

        probe_a_board, probe_a = self._add_probe_with_holders_blocked([f"{s_scope}a.py"])
        for task in probe_a_board["tasks"]:
            if task["id"] == "TASK-C":
                task["status"] = "done"
        self.write_board(probe_a_board)
        self.assertEqual(
            write_scope_transfer.find_write_scope_conflicts(probe_a_board, "PROBE", [f"{s_scope}a.py"]),
            [],
        )
        task_map_a = {t["id"]: t for t in probe_a_board["tasks"]}
        wake_a = {
            "event_id": "evt-f6-probe-a",
            "target_agent": "Codex",
            "task_id": "PROBE",
            "reason": "assignee_changed",
            "task": probe_a,
        }
        self.assertIsNone(runtime.stale_dispatch_skip_message(self.config, wake_a, task_map_a))
        deliv_a, _ = self._run_dispatch_cycle(runtime_repo.load_runtime_state(self.config))
        self.assertEqual(deliv_a, [("PROBE", "owned_ready_dispatch")])

        res_reassign_board = deepcopy(probe_a_board)
        res_reassign_board["tasks"] = [t for t in res_reassign_board["tasks"] if t["id"] != "PROBE"]
        self.write_board(res_reassign_board)
        probe_keep_after_board, probe_keep_after = self._add_probe_with_holders_blocked([f"{s_scope}keep/future.py"])
        for task in probe_keep_after_board["tasks"]:
            if task["id"] == "TASK-C":
                task["status"] = "done"
        self.write_board(probe_keep_after_board)
        self.assertEqual(
            [
                c[0]
                for c in write_scope_transfer.find_write_scope_conflicts(
                    probe_keep_after_board,
                    "PROBE",
                    [f"{s_scope}keep/future.py"],
                )
            ],
            ["TASK-B"],
        )
        self._assert_probe_rejected_both_entries(
            probe_keep_after_board,
            probe_keep_after,
            expected_skip_substring="write_scopes conflict",
        )

    def test_seeded_random_legal_assign_and_transfer_sequences_match_expected_held_set(self) -> None:
        d_scope = "apps/api/src/modules/commissions/"
        s_scope = f"{d_scope}sub/"
        k_scope = f"{s_scope}keep/"
        rel_files = ("a.py", "b.py", "sub/x.py", "sub/keep/k.py")
        all_files = tuple(f"{d_scope}{rel}" for rel in rel_files)
        file_probes = all_files + (f"{d_scope}future.py", f"{s_scope}future.py", f"{k_scope}future.py")
        dir_probes = (d_scope, s_scope, k_scope)
        sentinel_points = {dp: f"{dp}__probe_dir__.py" for dp in dir_probes}
        all_points = file_probes + tuple(sentinel_points.values())
        left_by_id = {"TASK-A": "left-a/", "TASK-B": "left-b/", "TASK-C": "left-c/"}
        candidate_scopes_pool = [d_scope, s_scope, k_scope, *all_files]

        def persisted_oracle(task: dict) -> set[str]:
            if task.get("status") in write_scope_transfer.CLOSED_TASK_STATUSES:
                return set()
            w_scopes = list(task.get("write_scopes") or [])
            hist = list(task.get("write_scope_transfer_history") or [])
            held: set[str] = set()
            for idx, entry in enumerate(hist):
                if entry["direction"] != "in":
                    continue
                for pt in all_points:
                    if not any(scope_contains(s, pt) for s in entry["scopes"]):
                        continue
                    if any(
                        scope_contains(out_s, pt)
                        for later in hist[idx + 1 :]
                        if later["direction"] == "out"
                        for out_s in later["scopes"]
                    ):
                        continue
                    if any(scope_contains(ws, pt) for ws in w_scopes):
                        held.add(pt)
            return held

        def expected_conflict_ids(board: dict, probe: str, live_held: dict[str, set[str]]) -> tuple[set[str], set[str]]:
            pts = [pt for pt in all_points if scope_contains(probe, pt)]
            p_ids = {
                t["id"]
                for t in board["tasks"]
                if t["status"] not in write_scope_transfer.CLOSED_TASK_STATUSES
                and any(pt in persisted_oracle(t) for pt in pts)
            }
            l_ids = {
                t["id"]
                for t in board["tasks"]
                if t["status"] not in write_scope_transfer.CLOSED_TASK_STATUSES
                and any(pt in live_held.get(t["id"], set()) for pt in pts)
            }
            return p_ids, l_ids

        def make_random_step(
            rng: random.Random,
            board: dict,
            live_held: dict[str, set[str]],
            step_idx: int,
            do_assign,
            do_transfer,
            refresh_board,
        ) -> bool:
            open_tasks = [
                t for t in board["tasks"] if t["status"] not in write_scope_transfer.CLOSED_TASK_STATUSES
            ]
            if len(open_tasks) < 2:
                return False
            op = rng.random()
            if op < 0.35:
                task = rng.choice(open_tasks)
                tid = task["id"]
                cur = list(task["write_scopes"])
                extras = rng.sample(candidate_scopes_pool, k=rng.randint(1, 2))
                new_scopes = list(dict.fromkeys(cur + extras))
                if new_scopes == cur:
                    return False
                ok = do_assign(tid, new_scopes)
                return ok
            if op < 0.42 and len(open_tasks) >= 3:
                # Occasionally close a non-TASK-A card to verify post-close re-assign exactness.
                closable = [t for t in open_tasks if t["id"] != "TASK-A"]
                if closable:
                    chosen = rng.choice(closable)
                    chosen["status"] = "done"
                    live_held[chosen["id"]] = set()
                    return True

            src = rng.choice(open_tasks)
            tgt = rng.choice([t for t in open_tasks if t["id"] != src["id"]])
            src_scopes = [s for s in src["write_scopes"] if not s.startswith("left-")]
            if not src_scopes:
                return False
            chosen_scope = rng.choice(src_scopes)
            if chosen_scope in all_files:
                xfer_scopes = [chosen_scope]
            else:
                inside_files = [f for f in all_files if scope_contains(chosen_scope, f)]
                pool = [chosen_scope, *inside_files]
                for sub_dir in dir_probes:
                    if sub_dir != chosen_scope and scope_contains(chosen_scope, sub_dir):
                        pool.append(sub_dir)
                pick = rng.choice(pool)
                xfer_scopes = [pick]

            remaining: dict[str, list[str]] = {}
            for s in src["write_scopes"]:
                overlapping = [t for t in xfer_scopes if scopes_overlap(s, t)]
                if not overlapping:
                    continue
                if any(scope_contains(t, s) for t in overlapping):
                    continue
                if not all(scope_contains(s, t) and not scope_contains(t, s) for t in overlapping):
                    return False
                uncovered = [
                    f
                    for f in all_files
                    if scope_contains(s, f) and not any(scope_contains(t, f) for t in overlapping)
                ]
                if not uncovered:
                    return False
                # Choose either exact files or sub-directories covering uncovered files.
                rem_items: list[str] = []
                if rng.random() < 0.45:
                    for sub_dir in (k_scope, s_scope):
                        if (
                            scope_contains(s, sub_dir)
                            and not scope_contains(sub_dir, s)
                            and not any(scopes_overlap(sub_dir, t) for t in overlapping)
                            and any(scope_contains(sub_dir, f) for f in uncovered)
                        ):
                            rem_items.append(sub_dir)
                for f in uncovered:
                    if not any(scope_contains(r, f) for r in rem_items):
                        rem_items.append(f)
                # Ensure disjointness inside remaining_scopes[s].
                dedup_rem: list[str] = []
                for item in rem_items:
                    if any(scope_contains(existing, item) for existing in dedup_rem):
                        continue
                    dedup_rem = [existing for existing in dedup_rem if not scope_contains(item, existing)]
                    dedup_rem.append(item)
                if not dedup_rem:
                    return False
                remaining[s] = dedup_rem

            old_src_scopes = list(src["write_scopes"])
            src_id = src["id"]
            tgt_id = tgt["id"]
            ok = do_transfer(src_id, tgt_id, xfer_scopes, remaining or None, f"rnd-{step_idx}")
            if ok:
                refreshed = refresh_board()
                new_src_task = next(t for t in refreshed["tasks"] if t["id"] == src_id)
                new_src_scopes = list(new_src_task["write_scopes"])
                # Update step-by-step live oracle L(T).
                old_src_live = set(live_held[src_id])
                next_src_live: set[str] = set()
                new_tgt_live = set(live_held[tgt_id])
                for pt in all_points:
                    if any(scope_contains(t, pt) for t in xfer_scopes):
                        new_tgt_live.add(pt)
                        continue
                    if pt in old_src_live:
                        still_in_untouched = any(
                            not any(scopes_overlap(old_s, t) for t in xfer_scopes) and scope_contains(old_s, pt)
                            for old_s in old_src_scopes
                        )
                        still_in_remaining = any(
                            scope_contains(rem_s, pt)
                            for rem_vals in remaining.values()
                            for rem_s in rem_vals
                        )
                        if (still_in_untouched or still_in_remaining) and any(
                            scope_contains(ns, pt) for ns in new_src_scopes
                        ):
                            next_src_live.add(pt)
                live_held[src_id] = next_src_live
                live_held[tgt_id] = new_tgt_live
            return ok

        def check_board(seq_label: str, board: dict, live_held: dict[str, set[str]]) -> None:
            for probe in (*file_probes, *dir_probes):
                conflicts = write_scope_transfer.find_write_scope_conflicts(board, "PROBE", [probe])
                actual_ids = {cid for cid, _, _ in conflicts}
                p_ids, l_ids = expected_conflict_ids(board, probe, live_held)
                self.assertEqual(
                    actual_ids,
                    p_ids,
                    f"{seq_label}: probe={probe} actual={sorted(actual_ids)} persisted={sorted(p_ids)}",
                )
                self.assertTrue(
                    l_ids.issubset(actual_ids),
                    f"{seq_label}: under-lock probe={probe} live={sorted(l_ids)} actual={sorted(actual_ids)}",
                )

        # Part A: real disk + formal command path (run_task_board_command / self.transfer).
        self.create_commissions_files(rel_files)
        rng_disk = random.Random(20261231)
        disk_ops = 0
        for seq_idx in range(25):
            init_owner = rng_disk.choice(("TASK-A", "TASK-B"))
            init_scope = rng_disk.choice((d_scope, s_scope))
            scopes_map = {tid: [left_by_id[tid]] for tid in left_by_id}
            scopes_map[init_owner].append(init_scope)
            self._setup_abc_board(scopes_map["TASK-A"], scopes_map["TASK-B"], scopes_map["TASK-C"])
            live_held = {tid: set() for tid in left_by_id}

            def disk_assign(tid: str, new_scopes: list[str]) -> bool:
                res = run_task_board_command(
                    self.config,
                    "assign",
                    [tid, self.read_task(tid)["owner"], "Codex"],
                    environ={"AI_NAME": "Supervisor", "TASK_METADATA_JSON": json.dumps({"write_scopes": new_scopes})},
                )
                return res.ok

            def disk_transfer(
                src_id: str,
                tgt_id: str,
                xfer_scopes: list[str],
                remaining: dict[str, list[str]] | None,
                tid_suffix: str,
            ) -> bool:
                res = self.transfer(
                    source_id=src_id,
                    target_id=tgt_id,
                    scopes=xfer_scopes,
                    remaining_scopes=remaining,
                    transfer_id=f"disk-{seq_idx}-{tid_suffix}",
                )
                return res.ok

            for step_idx in range(10):
                board_now = self.read_board()
                prev_status = {t["id"]: t["status"] for t in board_now["tasks"]}
                if make_random_step(
                    rng_disk, board_now, live_held, step_idx, disk_assign, disk_transfer, self.read_board
                ):
                    # Sync any close performed in-place on board_now.
                    updated_board = self.read_board()
                    for t in board_now["tasks"]:
                        if prev_status[t["id"]] != t["status"]:
                            for ut in updated_board["tasks"]:
                                if ut["id"] == t["id"]:
                                    ut["status"] = t["status"]
                            self.write_board(updated_board)
                    disk_ops += 1
                    check_board(f"disk-{seq_idx}-{step_idx}", self.read_board(), live_held)
        self.assertGreater(disk_ops, 0)

        # Part B: fast formal-handler path (500 seeded sequences; patches only runtime/deliverables/fs checks).
        rng_fast = random.Random(20261231)
        all_files_set = frozenset(all_files)
        fake_status_file = self.root / "ai-status.json"
        supervisor_env = {"AI_NAME": "Supervisor"}

        def fake_lossless_split(
            _repo_root: Path,
            dir_scope: str,
            transferred_in_dir: Sequence[str],
            remaining_in_dir: Sequence[str],
            _worker_commits: Sequence[str],
        ) -> frozenset[str]:
            partition = list(transferred_in_dir) + list(remaining_in_dir)
            scoped = {f for f in all_files_set if scope_contains(dir_scope, f)}
            uncovered = [f for f in scoped if not any(scope_contains(p, f) for p in partition)]
            if uncovered:
                raise SystemExit(f"Uncovered files in split of {dir_scope}: {uncovered}")
            return frozenset(scoped)

        fast_ops = 0
        with (
            mock.patch.object(write_scope_transfer, "_guard_runtime_and_approvals", return_value=None),
            mock.patch.object(write_scope_transfer, "_guard_board_handoffs_and_deliverables", return_value=None),
            mock.patch.object(write_scope_transfer, "_worker_commits", return_value=[]),
            mock.patch.object(write_scope_transfer, "_verify_lossless_directory_split", side_effect=fake_lossless_split),
            mock.patch.object(write_scope_transfer, "_transfer_id_in_audit_log", return_value=False),
            mock.patch.object(write_scope_transfer, "_transfer_id_archived_in", return_value=None),
            mock.patch.object(write_scope_transfer, "_transfer_id_in_sidecar", return_value=False),
        ):
            for seq_idx in range(500):
                init_owner = rng_fast.choice(("TASK-A", "TASK-B"))
                init_scope = rng_fast.choice((d_scope, s_scope))
                scopes_map = {tid: [left_by_id[tid]] for tid in left_by_id}
                scopes_map[init_owner].append(init_scope)
                board = {
                    "sprint": "random-test",
                    "tasks": [
                        self._make_card("TASK-A", "Claude2", reviewer="Codex", status="backlog", write_scopes=scopes_map["TASK-A"]),
                        self._make_card("TASK-B", "Claude", reviewer="Codex", status="backlog", write_scopes=scopes_map["TASK-B"]),
                        self._make_card("TASK-C", "Codex2", reviewer="Codex", status="backlog", write_scopes=scopes_map["TASK-C"]),
                    ],
                    "handoffs": [],
                    "blockers": [],
                }
                live_held = {tid: set() for tid in left_by_id}

                def fast_assign(tid: str, new_scopes: list[str]) -> bool:
                    meta_env = {**supervisor_env, "TASK_METADATA_JSON": json.dumps({"write_scopes": new_scopes})}
                    try:
                        write_scope_transfer.guard_task_board_pre_mutation(
                            board,
                            "assign",
                            [tid, "Claude", "Codex"],
                            status_file=fake_status_file,
                            environ=meta_env,
                        )
                    except SystemExit:
                        return False
                    for t in board["tasks"]:
                        if t["id"] == tid:
                            t["write_scopes"] = list(new_scopes)
                            break
                    return True

                def fast_transfer(
                    src_id: str,
                    tgt_id: str,
                    xfer_scopes: list[str],
                    remaining: dict[str, list[str]] | None,
                    tid_suffix: str,
                ) -> bool:
                    src_t = next(t for t in board["tasks"] if t["id"] == src_id)
                    tgt_t = next(t for t in board["tasks"] if t["id"] == tgt_id)
                    payload: dict = {
                        "scopes": xfer_scopes,
                        "expected_source_version": task_scope_version(src_t),
                        "expected_target_version": task_scope_version(tgt_t),
                        "transfer_id": f"fast-{seq_idx}-{tid_suffix}",
                    }
                    if remaining is not None:
                        payload["remaining_scopes"] = remaining
                    try:
                        write_scope_transfer.execute_write_scope_transfer(
                            board,
                            [src_id, tgt_id, "Random legal transfer", json.dumps(payload)],
                            status_file=fake_status_file,
                            environ=supervisor_env,
                        )
                    except SystemExit:
                        return False
                    return True

                for step_idx in range(12):
                    if make_random_step(
                        rng_fast, board, live_held, step_idx, fast_assign, fast_transfer, lambda: board
                    ):
                        fast_ops += 1
                        check_board(f"fast-{seq_idx}-{step_idx}", board, live_held)
        self.assertGreater(fast_ops, 0)


class RetainedScopePreexistingOverlapTransferTests(IsolatedTransferBoardCase):
    def _make_open_card(
        self,
        task_id: str,
        *,
        status: str = "backlog",
        owner: str = "Codex",
        reviewer: str = "Claude",
        write_scopes: list[str],
    ) -> dict:
        return {
            "id": task_id,
            "title": task_id,
            "phase": "UX v5",
            "owner": owner,
            "reviewer": reviewer,
            "status": status,
            "depends_on": [],
            "artifacts": list(write_scopes),
            "acceptance": [f"{task_id} acceptance"],
            "write_scopes": list(write_scopes),
            "next": f"{task_id} waiting",
            "last_update": "2026-12-31T00:00:00Z",
            "candidate_lifecycle_version": 1,
            "task_class": "implementation",
            "mutates_canonical": True,
        }

    def test_minimal_third_open_card_on_unchanged_retained_scope_allows_transfer(self) -> None:
        board_before = self.read_board()
        board_before["tasks"].append(
            self._make_open_card("TEST-THIRD", write_scopes=[ATTRIBUTION_OWN_SCOPES[0]])
        )
        self.write_board(board_before)
        before_snapshot = self.read_board()

        res = self.transfer(transfer_id="xfer-retained-preexisting-1")
        self.assertTrue(res.ok, res.error)

        board_after = self.read_board()
        src = self.read_task("UX5-ATTRIBUTION")
        tgt = self.read_task("UX5-BONUS")
        self.assertEqual(src["write_scopes"], ATTRIBUTION_OWN_SCOPES)
        self.assertEqual(tgt["write_scopes"], BONUS_OWN_SCOPES + COMMISSIONS_SCOPES)
        for s_scope in src["write_scopes"]:
            for t_scope in tgt["write_scopes"]:
                self.assertFalse(scopes_overlap(s_scope, t_scope))
        for task in board_after["tasks"]:
            if task["id"] == "UX5-BONUS":
                continue
            for held in task.get("write_scopes", []):
                for xfer in COMMISSIONS_SCOPES:
                    self.assertFalse(scopes_overlap(held, xfer), f"{task['id']} unexpectedly overlaps {xfer}")
        self.assertEqual(len(self.read_logs()), 1)

        write_scope_transfer.verify_transfer_single_writer_postconditions(
            before_snapshot,
            board_after,
            "UX5-ATTRIBUTION",
            "UX5-BONUS",
            COMMISSIONS_SCOPES,
        )

    def test_multiple_third_open_cards_with_unchanged_retained_overlaps_succeed(self) -> None:
        board = self.read_board()
        board["tasks"].extend(
            [
                self._make_open_card(
                    "THIRD-CRM-DIR",
                    status="blocked",
                    write_scopes=["apps/api/src/modules/crm/"],
                ),
                self._make_open_card(
                    "THIRD-CRM-FILE",
                    status="todo",
                    write_scopes=["apps/api/src/modules/crm/lead.py"],
                ),
                self._make_open_card(
                    "THIRD-POOL-GLOB",
                    status="in_progress",
                    write_scopes=["apps/api/src/modules/ownership_pool/*.py"],
                ),
                self._make_open_card(
                    "THIRD-LEGACY-STAR",
                    status="review",
                    write_scopes=["apps/api/src/modules/commissions_legacy/**"],
                ),
            ]
        )
        self.write_board(board)
        before_snapshot = self.read_board()

        res = self.transfer(transfer_id="xfer-multi-third-retained")
        self.assertTrue(res.ok, res.error)

        board_after = self.read_board()
        src = self.read_task("UX5-ATTRIBUTION")
        tgt = self.read_task("UX5-BONUS")
        self.assertEqual(src["write_scopes"], ATTRIBUTION_OWN_SCOPES)
        self.assertEqual(tgt["write_scopes"], BONUS_OWN_SCOPES + COMMISSIONS_SCOPES)
        for task in board_after["tasks"]:
            if task["id"] == "UX5-BONUS":
                continue
            for held in task.get("write_scopes", []):
                for xfer in COMMISSIONS_SCOPES:
                    self.assertFalse(scopes_overlap(held, xfer))
        write_scope_transfer.verify_transfer_single_writer_postconditions(
            before_snapshot,
            board_after,
            "UX5-ATTRIBUTION",
            "UX5-BONUS",
            COMMISSIONS_SCOPES,
        )

    def test_third_card_overlapping_transferred_or_target_scope_still_rejected(self) -> None:
        # (a) Third card overlaps BOTH a retained scope AND a transferred scope.
        board_a = deepcopy(self.initial_board)
        board_a["tasks"].append(
            self._make_open_card(
                "THIRD-BOTH",
                write_scopes=[
                    ATTRIBUTION_OWN_SCOPES[0],
                    "apps/api/src/modules/commissions/payout.py",
                ],
            )
        )
        self.write_board(board_a)
        snap_a = self.status_file.read_bytes()
        res_a = self.transfer(transfer_id="xfer-reject-both")
        self.assertFalse(res_a.ok)
        self.assertIn("THIRD-BOTH", res_a.error)
        self.assert_board_unchanged(snap_a)

        # (b) Third card overlaps target's own pre-existing scope (strict full-set target check).
        board_b = deepcopy(self.initial_board)
        board_b["tasks"].append(
            self._make_open_card("THIRD-TARGET-PRE", write_scopes=[BONUS_OWN_SCOPES[0]])
        )
        self.write_board(board_b)
        snap_b = self.status_file.read_bytes()
        res_b = self.transfer(transfer_id="xfer-reject-target-pre")
        self.assertFalse(res_b.ok)
        self.assertIn("THIRD-TARGET-PRE", res_b.error)
        self.assert_board_unchanged(snap_b)

        # (c) Source and target share a legacy overlap on a non-transferred scope.
        board_c = deepcopy(self.initial_board)
        board_c["tasks"][1]["write_scopes"] = BONUS_OWN_SCOPES + [ATTRIBUTION_OWN_SCOPES[0]]
        self.write_board(board_c)
        snap_c = self.status_file.read_bytes()
        res_c = self.transfer(transfer_id="xfer-reject-src-tgt-overlap")
        self.assertFalse(res_c.ok)
        self.assertIn("overlap", res_c.error)
        self.assert_board_unchanged(snap_c)

    def test_shared_helper_and_postconditions_reject_new_or_expanded_retained_overlaps(self) -> None:
        base_target_scopes = list(BONUS_OWN_SCOPES)
        cases = [
            (
                "narrow-file-expanded-to-dir",
                ["apps/api/src/modules/crm/a.py", *COMMISSIONS_SCOPES],
                ["apps/api/src/modules/crm/"],
                ["apps/api/src/modules/crm/"],
                ["apps/api/src/modules/crm/"],
            ),
            (
                "narrow-file-added-sibling",
                ["apps/api/src/modules/crm/a.py", *COMMISSIONS_SCOPES],
                ["apps/api/src/modules/crm/"],
                ["apps/api/src/modules/crm/a.py", "apps/api/src/modules/crm/b.py"],
                ["apps/api/src/modules/crm/"],
            ),
            (
                "exact-file-expanded-to-dir",
                ["apps/api/src/modules/crm/a.py", *COMMISSIONS_SCOPES],
                ["apps/api/src/modules/crm/a.py"],
                ["apps/api/src/modules/crm/"],
                ["apps/api/src/modules/crm/a.py"],
            ),
            (
                "dir-expanded-to-bare-prefix",
                ["apps/api/src/modules/crm/", *COMMISSIONS_SCOPES],
                ["apps/api/src/modules/crm/"],
                ["apps/api/src/modules/crm"],
                ["apps/api/src/modules/crm/"],
            ),
            (
                "state-after-third-expanded",
                ["apps/api/src/modules/crm/", *COMMISSIONS_SCOPES],
                ["apps/api/src/modules/crm/a.py"],
                ["apps/api/src/modules/crm/"],
                ["apps/api/src/modules/crm/"],
            ),
        ]
        for label, src_before, third_before, src_after, third_after in cases:
            with self.subTest(case=label):
                board_before = {
                    "sprint": "isolated-test",
                    "tasks": [
                        self._make_open_card("UX5-ATTRIBUTION", write_scopes=src_before),
                        self._make_open_card("UX5-BONUS", write_scopes=base_target_scopes),
                        self._make_open_card("TEST-THIRD", write_scopes=third_before),
                    ],
                }
                board_after = {
                    "sprint": "isolated-test",
                    "tasks": [
                        self._make_open_card("UX5-ATTRIBUTION", write_scopes=src_after),
                        self._make_open_card("UX5-BONUS", write_scopes=base_target_scopes + COMMISSIONS_SCOPES),
                        self._make_open_card("TEST-THIRD", write_scopes=third_after),
                    ],
                }
                conflicts = write_scope_transfer.find_new_or_expanded_retained_write_scope_conflicts(
                    board_before,
                    "UX5-ATTRIBUTION",
                    src_after,
                    state_after=board_after,
                    exclude_task_ids={"UX5-ATTRIBUTION", "UX5-BONUS"},
                )
                self.assertTrue(conflicts, f"{label}: expected new/expanded conflict")
                with self.assertRaises(SystemExit) as ctx:
                    write_scope_transfer.verify_transfer_single_writer_postconditions(
                        board_before,
                        board_after,
                        "UX5-ATTRIBUTION",
                        "UX5-BONUS",
                        COMMISSIONS_SCOPES,
                    )
                self.assertIn("TEST-THIRD", str(ctx.exception))

        # Previously closed third card reopened in state_after is treated as new conflict.
        board_closed_before = {
            "sprint": "isolated-test",
            "tasks": [
                self._make_open_card("UX5-ATTRIBUTION", write_scopes=ATTRIBUTION_OWN_SCOPES + COMMISSIONS_SCOPES),
                self._make_open_card("UX5-BONUS", write_scopes=base_target_scopes),
                self._make_open_card("TEST-THIRD", status="done", write_scopes=[ATTRIBUTION_OWN_SCOPES[0]]),
            ],
        }
        board_reopened_after = deepcopy(board_closed_before)
        board_reopened_after["tasks"][0]["write_scopes"] = list(ATTRIBUTION_OWN_SCOPES)
        board_reopened_after["tasks"][1]["write_scopes"] = base_target_scopes + COMMISSIONS_SCOPES
        board_reopened_after["tasks"][2]["status"] = "todo"
        self.assertTrue(
            write_scope_transfer.find_new_or_expanded_retained_write_scope_conflicts(
                board_closed_before,
                "UX5-ATTRIBUTION",
                ATTRIBUTION_OWN_SCOPES,
                state_after=board_reopened_after,
                exclude_task_ids={"UX5-ATTRIBUTION", "UX5-BONUS"},
            )
        )
        with self.assertRaises(SystemExit) as ctx_reopen:
            write_scope_transfer.verify_transfer_single_writer_postconditions(
                board_closed_before,
                board_reopened_after,
                "UX5-ATTRIBUTION",
                "UX5-BONUS",
                COMMISSIONS_SCOPES,
            )
        self.assertIn("TEST-THIRD", str(ctx_reopen.exception))

        # Missing or closed source_before fails closed.
        board_missing_src = {
            "sprint": "isolated-test",
            "tasks": [
                self._make_open_card("UX5-BONUS", write_scopes=base_target_scopes),
                self._make_open_card("TEST-THIRD", write_scopes=[ATTRIBUTION_OWN_SCOPES[0]]),
            ],
        }
        with self.assertRaises(SystemExit):
            write_scope_transfer.find_new_or_expanded_retained_write_scope_conflicts(
                board_missing_src,
                "UX5-ATTRIBUTION",
                ATTRIBUTION_OWN_SCOPES,
                state_after=board_reopened_after,
                exclude_task_ids={"UX5-ATTRIBUTION", "UX5-BONUS"},
            )
        board_closed_src = deepcopy(board_closed_before)
        board_closed_src["tasks"][0]["status"] = "done"
        board_closed_src["tasks"][2]["status"] = "backlog"
        self.assertTrue(
            write_scope_transfer.find_new_or_expanded_retained_write_scope_conflicts(
                board_closed_src,
                "UX5-ATTRIBUTION",
                ATTRIBUTION_OWN_SCOPES,
                state_after=board_reopened_after,
                exclude_task_ids={"UX5-ATTRIBUTION", "UX5-BONUS"},
            )
        )

    def test_directory_split_retained_subscope_preexisting_allowed_and_expanded_or_transferred_rejected(self) -> None:
        self.create_commissions_files(["keep.py", "move.py"])
        dir_scope = "apps/api/src/modules/commissions/"
        keep_file = f"{dir_scope}keep.py"
        move_file = f"{dir_scope}move.py"

        # (a) Positive: third overlaps only retained sub-scope keep.py inside original dir_scope.
        board_ok = deepcopy(self.initial_board)
        board_ok["tasks"].append(self._make_open_card("THIRD-KEEP", write_scopes=[keep_file]))
        self.write_board(board_ok)
        before_ok = self.read_board()
        res_ok = self.transfer(
            scopes=[move_file],
            remaining_scopes={dir_scope: [keep_file]},
            transfer_id="xfer-split-retained-ok",
        )
        self.assertTrue(res_ok.ok, res_ok.error)
        after_ok = self.read_board()
        src = self.read_task("UX5-ATTRIBUTION")
        tgt = self.read_task("UX5-BONUS")
        self.assertIn(keep_file, src["write_scopes"])
        self.assertNotIn(move_file, src["write_scopes"])
        self.assertIn(move_file, tgt["write_scopes"])
        for task in after_ok["tasks"]:
            if task["id"] == "UX5-BONUS":
                continue
            for held in task.get("write_scopes", []):
                self.assertFalse(scopes_overlap(held, move_file))
        write_scope_transfer.verify_transfer_single_writer_postconditions(
            before_ok,
            after_ok,
            "UX5-ATTRIBUTION",
            "UX5-BONUS",
            [move_file],
            {dir_scope: [keep_file]},
        )

        # (b) Negative: third touches transferred file directly or via parent directory.
        for label, third_scopes in (
            ("direct-move", [move_file]),
            ("parent-dir", [dir_scope]),
        ):
            with self.subTest(case=label):
                board_bad = deepcopy(self.initial_board)
                board_bad["tasks"].append(self._make_open_card("THIRD-MOVE", write_scopes=third_scopes))
                self.write_board(board_bad)
                snap = self.status_file.read_bytes()
                res_bad = self.transfer(
                    scopes=[move_file],
                    remaining_scopes={dir_scope: [keep_file]},
                    transfer_id=f"xfer-split-bad-{label}",
                )
                self.assertFalse(res_bad.ok)
                self.assertIn("THIRD-MOVE", res_bad.error)
                self.assert_board_unchanged(snap, log_count=1)

        # (c) Negative: retained sub-scope outside original source scope is rejected everywhere.
        sub_a = f"{dir_scope}sub_a/"
        sub_b = f"{dir_scope}sub_b/"
        self.create_commissions_files(["sub_a/a.py", "sub_a/move.py", "sub_b/b.py"])
        board_out = {
            "sprint": "isolated-test",
            "tasks": [
                self._make_open_card("UX5-ATTRIBUTION", write_scopes=[*ATTRIBUTION_OWN_SCOPES, sub_a]),
                self._make_open_card("UX5-BONUS", write_scopes=list(BONUS_OWN_SCOPES)),
                self._make_open_card("THIRD-PARENT", write_scopes=[dir_scope]),
            ],
        }
        self.write_board(board_out)
        snap_out = self.status_file.read_bytes()
        res_out = self.transfer(
            scopes=[f"{sub_a}move.py"],
            remaining_scopes={sub_a: [sub_b]},
            transfer_id="xfer-split-outside-source",
        )
        self.assertFalse(res_out.ok)
        self.assert_board_unchanged(snap_out, log_count=1)

        board_out_after = deepcopy(board_out)
        board_out_after["tasks"][0]["write_scopes"] = [*ATTRIBUTION_OWN_SCOPES, sub_b]
        board_out_after["tasks"][1]["write_scopes"] = [*BONUS_OWN_SCOPES, f"{sub_a}move.py"]
        self.assertTrue(
            write_scope_transfer.find_new_or_expanded_retained_write_scope_conflicts(
                board_out,
                "UX5-ATTRIBUTION",
                board_out_after["tasks"][0]["write_scopes"],
                state_after=board_out_after,
                exclude_task_ids={"UX5-ATTRIBUTION", "UX5-BONUS"},
            )
        )
        with self.assertRaises(SystemExit) as ctx_out:
            write_scope_transfer.verify_transfer_single_writer_postconditions(
                board_out,
                board_out_after,
                "UX5-ATTRIBUTION",
                "UX5-BONUS",
                [f"{sub_a}move.py"],
                {sub_a: [sub_b]},
            )
        self.assertIn("THIRD-PARENT", str(ctx_out.exception))

    def test_runtime_lease_approval_worktree_and_replay_guards_preserved_with_retained_overlap(self) -> None:
        board = deepcopy(self.initial_board)
        board["tasks"].append(
            self._make_open_card("TEST-THIRD", write_scopes=[ATTRIBUTION_OWN_SCOPES[0]])
        )
        self.write_board(board)
        snap = self.status_file.read_bytes()

        # Active worker lease on source.
        self.write_runtime_state(
            {
                "workers": {
                    "run-src-active": {
                        "task_id": "UX5-ATTRIBUTION",
                        "agent": "Claude2",
                        "status": "running",
                        "pid": os.getpid(),
                    }
                },
                "pending_handoff_keys": [],
            }
        )
        res_src_lease = self.transfer(transfer_id="xfer-guard-src-lease")
        self.assertFalse(res_src_lease.ok)
        self.assert_board_unchanged(snap)

        # Active worker lease on third card holding overlapping retained scope.
        self.write_runtime_state(
            {
                "workers": {
                    "run-third-active": {
                        "task_id": "TEST-THIRD",
                        "agent": "Codex",
                        "status": "running",
                        "pid": os.getpid(),
                    }
                },
                "pending_handoff_keys": [],
            }
        )
        res_third_lease = self.transfer(transfer_id="xfer-guard-third-lease")
        self.assertFalse(res_third_lease.ok)
        self.assert_board_unchanged(snap)

        # Pending approval on source.
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": []})
        self.write_approval_queue(
            {
                "version": 1,
                "pending": [
                    {
                        "approval_id": "appr-src",
                        "task_id": "UX5-ATTRIBUTION",
                        "status": "pending",
                    }
                ],
                "history": [],
            }
        )
        res_appr = self.transfer(transfer_id="xfer-guard-approval")
        self.assertFalse(res_appr.ok)
        self.assertIn("pending approval", res_appr.error)
        self.assert_board_unchanged(snap)

        # Dirty git worktree on source.
        self.write_approval_queue({"version": 1, "pending": [], "history": []})
        wt, _base_sha = self.make_git_worktree("wt-dirty-retained")
        (wt / "dirty.txt").write_text("uncommitted\n", encoding="utf-8")
        self.write_runtime_state(
            {
                "workers": {
                    "run-dirty": {
                        "task_id": "UX5-ATTRIBUTION",
                        "agent": "Claude2",
                        "status": "completed",
                        "workspace": str(wt),
                    }
                },
                "pending_handoff_keys": [],
            }
        )
        res_dirty = self.transfer(transfer_id="xfer-guard-dirty")
        self.assertFalse(res_dirty.ok)
        self.assert_board_unchanged(snap)

        # Clean state succeeds once, replay of same transfer_id is rejected.
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": []})
        src_v, tgt_v = self.versions()
        res_ok = self.transfer(
            transfer_id="xfer-guard-replay",
            expected_source_version=src_v,
            expected_target_version=tgt_v,
        )
        self.assertTrue(res_ok.ok, res_ok.error)
        after_bytes = self.status_file.read_bytes()
        res_replay = self.transfer(
            transfer_id="xfer-guard-replay",
            expected_source_version=src_v,
            expected_target_version=tgt_v,
        )
        self.assertFalse(res_replay.ok)
        self.assert_board_unchanged(after_bytes, log_count=1)

    def test_synthetic_ci_full_check_eight_file_transfer_to_d56_with_uat_and_match_overlaps(self) -> None:
        ci_scopes = [
            ".github/workflows/ci.yml",
            "tools/development-orchestrator/github_bus.py",
            "tools/development-orchestrator/test_github_bus.py",
            "tools/development-orchestrator/bin/ai_status.py",
            "tools/development-orchestrator/test_ai_status.py",
            "tools/development-orchestrator/control_plane/domain/dispatch_policy.py",
            "tools/development-orchestrator/control_plane/runtime/supervisor_runtime.py",
            "tools/development-orchestrator/control_plane/tests/test_dispatch_policy.py",
            "tools/development-orchestrator/control_plane/tests/test_task_board_commands.py",
            "tools/development-orchestrator/test_supervisor.py",
            "tools/development-orchestrator/config/config.example.json",
            "tools/development-orchestrator/config/project.config.json",
            "tools/development-orchestrator/skills/candidate-lifecycle.md",
            "AI_COLLABORATION_GUIDE.md",
            "docs/ops/branch-strategy.md",
            "config/ci-check-policy.json",
            "scripts/run_module_tests.py",
            "scripts/run_quick_checks.py",
            "tests/test_run_module_tests.py",
            "tests/test_run_quick_checks.py",
            "tests/e2e/ux5_uat/test_ci_integration.py",
            "tests/e2e/ux5_uat/README.md",
            "tools/development-orchestrator/test_chair_review.py",
            "tools/development-orchestrator/control_plane/tests/acceptance_review_routing/test_runtime.py",
            "tools/development-orchestrator/test_handoff_context.py",
            "tools/development-orchestrator/test_dispatch_runtime.py",
            "tools/development-orchestrator/test_development_dependencies.py",
            "tools/development-orchestrator/test_dispatch_contract.py",
        ]
        d56_orig_scopes = [
            "tools/development-orchestrator/bin/ai_status.py",
            "tools/development-orchestrator/control_plane/domain/dispatch_policy.py",
            "tools/development-orchestrator/control_plane/tests/test_task_board_commands.py",
            "tools/development-orchestrator/control_plane/tests/test_dispatch_policy.py",
            "tools/development-orchestrator/skills/candidate-lifecycle.md",
        ]
        transfer_eight = d56_orig_scopes + [
            "tools/development-orchestrator/control_plane/runtime/supervisor_runtime.py",
            "tools/development-orchestrator/test_dispatch_runtime.py",
            "tools/development-orchestrator/test_ai_status.py",
        ]
        board = {
            "sprint": "synthetic-8file",
            "objective": "Synthetic 8-file CI-FULL-CHECK to D56 transfer",
            "tasks": [
                self._make_open_card(
                    "CI-FULL-CHECK-AFTER-REVIEW-20261227",
                    status="blocked",
                    owner="Claude",
                    reviewer="Codex",
                    write_scopes=ci_scopes,
                ),
                self._make_open_card(
                    "DEV-FIX-D56A6635A699CB60",
                    status="in_progress",
                    owner="Codex",
                    reviewer="Claude",
                    write_scopes=d56_orig_scopes,
                ),
                self._make_open_card(
                    "UX4-UAT",
                    status="blocked",
                    owner="Antigravity2",
                    reviewer="Claude2",
                    write_scopes=["qa/", "tests/e2e/", "apps/admin/tests/", ".github/workflows/ci.yml"],
                ),
                self._make_open_card(
                    "UX5-UAT",
                    status="backlog",
                    owner="Codex2",
                    reviewer="Claude2",
                    write_scopes=["qa/", "tests/e2e/", "apps/admin/tests/", ".github/workflows/ci.yml"],
                ),
                self._make_open_card(
                    "UX5-MATCH",
                    status="review",
                    owner="Claude",
                    reviewer="Antigravity2",
                    write_scopes=["tests/e2e/ux5_uat/README.md"],
                ),
            ],
            "handoffs": [],
            "blockers": [],
            "agents": [],
        }
        self.write_board(board)
        before_snapshot = self.read_board()

        # Confirm the exact 7 preexisting overlaps exist on the retained scopes before transfer.
        retained_expected = [s for s in ci_scopes if s not in transfer_eight]
        preexisting = write_scope_transfer.find_declared_write_scope_conflicts(
            before_snapshot,
            "CI-FULL-CHECK-AFTER-REVIEW-20261227",
            retained_expected,
            exclude_task_ids={"CI-FULL-CHECK-AFTER-REVIEW-20261227", "DEV-FIX-D56A6635A699CB60"},
        )
        self.assertEqual(len(preexisting), 7)

        res = self.transfer(
            source_id="CI-FULL-CHECK-AFTER-REVIEW-20261227",
            target_id="DEV-FIX-D56A6635A699CB60",
            scopes=transfer_eight,
            transfer_id="xfer-synthetic-8file-d56",
        )
        self.assertTrue(res.ok, res.error)

        after_snapshot = self.read_board()
        ci_after = self.read_task("CI-FULL-CHECK-AFTER-REVIEW-20261227")
        d56_after = self.read_task("DEV-FIX-D56A6635A699CB60")
        self.assertEqual(ci_after["write_scopes"], retained_expected)
        self.assertEqual(len(ci_after["write_scopes"]), 20)
        self.assertEqual(d56_after["write_scopes"], transfer_eight)
        self.assertEqual(len(set(d56_after["write_scopes"])), 8)
        for s_scope in ci_after["write_scopes"]:
            for t_scope in d56_after["write_scopes"]:
                self.assertFalse(scopes_overlap(s_scope, t_scope))
        for task in after_snapshot["tasks"]:
            if task["id"] == "DEV-FIX-D56A6635A699CB60":
                continue
            for held in task.get("write_scopes", []):
                for xfer in transfer_eight:
                    self.assertFalse(
                        scopes_overlap(held, xfer),
                        f"{task['id']} unexpectedly overlaps transferred file {xfer}",
                    )
        write_scope_transfer.verify_transfer_single_writer_postconditions(
            before_snapshot,
            after_snapshot,
            "CI-FULL-CHECK-AFTER-REVIEW-20261227",
            "DEV-FIX-D56A6635A699CB60",
            transfer_eight,
        )


if __name__ == "__main__":
    unittest.main()
