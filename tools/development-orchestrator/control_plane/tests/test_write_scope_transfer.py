from __future__ import annotations

import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest import mock

from orchestrator_test_support import DispatchEnvironmentIsolation

from adapters.base import DeliveryResult
from control_plane.domain.worker_lifecycle import ACTIVE_WORKER_STATUSES
from control_plane.runtime import supervisor_runtime as runtime
from control_plane.usecases.task_board_commands import (
    TaskBoardCommandExecutor,
    TaskBoardCommandRuntime,
    _load_task_board_module,
    run_task_board_command,
    transfer_write_scope,
)
from control_plane.usecases.write_scope_transfer import (
    TRANSFER_PAYLOAD_ENV,
    TRANSFER_WRITE_SCOPE_COMMAND,
    normalize_write_scope,
    scope_contains,
    scopes_overlap,
    task_scope_version,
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
        self.event_queue_file = self.root / "events.jsonl"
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


class WriteScopeTransferTests(IsolatedTransferBoardCase):
    def test_reproduce_refusal_then_atomic_transfer_and_single_writer(self) -> None:
        # Reproduce original refusal: ATTRIBUTION is backlog with no active writer,
        # yet BONUS (updating scopes) and a new card are rejected for commissions/.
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
        for task_id in ("UX5-ATTRIBUTION", "UX5-THIRD"):
            refused = run_task_board_command(
                self.config,
                "assign",
                [task_id, "Codex2", "Codex"],
                environ={
                    "AI_NAME": "Supervisor",
                    "TASK_METADATA_JSON": json.dumps({"write_scopes": ["apps/api/src/modules/commissions/"]}),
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
                dir_scope: [sub_split],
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

        # 8. Valid split succeeds with zero overlap and preserves all unrelated scopes.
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
        board["tasks"][0]["write_scopes"] = ["apps/api/src/modules/commissions/*.py"]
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

        # Exact glob transfer succeeds.
        res = self.transfer(scopes=["apps/api/src/modules/commissions/*.py"])
        self.assertTrue(res.ok, res.error)
        self.assertEqual(self.read_task("UX5-ATTRIBUTION")["write_scopes"], [])
        self.assertIn("apps/api/src/modules/commissions/*.py", self.read_task("UX5-BONUS")["write_scopes"])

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
        self.assertIn("unconsumed worker deliverable", res.error)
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

        # pending_handoff_keys.
        self.write_board(base_board)
        self.write_runtime_state({"workers": {}, "pending_handoff_keys": ["handoff:UX5-BONUS:Claude2"]})
        self.assertFalse(self.transfer().ok)

        # Pending queue.events entry.
        self.write_runtime_state(
            {"workers": {}, "queue": {"events": {"evt-1": {"task_id": "UX5-ATTRIBUTION", "status": "queued"}}}}
        )
        self.assertFalse(self.transfer().ok)

        # Queued event in events.jsonl without terminal record.
        self.write_runtime_state({"workers": {}, "queue": {"events": {}}})
        self.event_queue_file.write_text(
            json.dumps({"event_id": "evt-9", "task_id": "UX5-BONUS"}) + "\n", encoding="utf-8"
        )
        self.assertFalse(self.transfer().ok)
        self.event_queue_file.unlink()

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


if __name__ == "__main__":
    unittest.main()
