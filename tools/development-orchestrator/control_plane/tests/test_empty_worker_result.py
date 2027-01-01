"""An empty result file of a Codex run that is over is no report, and everything else that cannot be read still is."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest import mock

from control_plane.domain.worker_lifecycle import ACTIVE_WORKER_STATUSES, outcome_id
from control_plane.infra import runtime_repo
from control_plane.tests.test_write_scope_transfer import BONUS_OWN_SCOPES, IsolatedTransferBoardCase
from control_plane.usecases.task_board_commands import run_task_board_command

RUN_ID = "codex-20261231T162406Z-e46e5b69"
ADDED_SCOPE = "tools/development-orchestrator/github_bus.py"
REPORT = {
    "outcome": "progress", "summary": "Saved work", "task_status_written": "progress",
    "blocker": None, "verification": ["ok"],
}
REFUSED = "unconsumed or mismatched worker deliverable"


class EmptyWorkerResultTests(IsolatedTransferBoardCase):
    def setUp(self) -> None:
        super().setUp()
        self.result = self.root / "worker-results" / f"{RUN_ID}.json"
        self.result.parent.mkdir()
        self.result.write_bytes(b"")
        log = self.root / "codex.log"
        log.write_text(
            '{"type":"turn.started"}\n'
            '{"type":"turn.failed","error":{"message":"You\'ve hit your usage limit."}}\n',
            encoding="utf-8",
        )
        self.worktree, _ = self.make_git_worktree("wt-bonus")
        ended = subprocess.Popen([sys.executable, "-c", ""])
        ended.wait()
        self.record = {
            "run_id": RUN_ID,
            "task_id": "UX5-BONUS",
            "status": "failed",
            "mode": "codex",
            "provider": "codex",
            "agent_id": "codex",
            "pid": ended.pid,
            "result_path": str(self.result),
            "log_path": str(log),
            "workspace_root": str(self.worktree),
            "last_event_at": "2026-12-31T16:24:21Z",
            "request_snapshot": {"task_id": "UX5-BONUS", "metadata": {"dispatch_role": "owner"}},
        }

    def unverified(self, **changes) -> bool:
        return runtime_repo.worker_delivery_unverified(RUN_ID, {**self.record, **changes})

    def expand(self, *, pruned: bool = False, **changes):
        """Add a file to the card as the Supervisor does, with this record as a lease or as pruned evidence."""
        state: dict = {"workers": {RUN_ID: {**self.record, **changes}}}
        if pruned:
            runtime_repo.record_pruned_worker_evidence(state, RUN_ID, state["workers"].pop(RUN_ID))
            self.assertIn(RUN_ID, state["maintenance"]["pruned_worker_evidence"])
        self.write_board(self.initial_board)
        self.write_runtime_state(state)
        before = deepcopy(json.loads(self.state_file.read_text(encoding="utf-8")))
        done = run_task_board_command(
            self.config, "assign", ["UX5-BONUS", "Claude2", "Claude"],
            environ={
                "AI_NAME": "Supervisor",
                "TASK_METADATA_JSON": json.dumps({"write_scopes": [*BONUS_OWN_SCOPES, ADDED_SCOPE]}),
            },
        )
        after = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertEqual(after["workers"], before["workers"])
        self.assertEqual(after["maintenance"], before["maintenance"])
        self.assertEqual(ADDED_SCOPE in self.read_task("UX5-BONUS")["write_scopes"], done.ok)
        return done

    def assert_refused(self, message: str = REFUSED, **changes) -> None:
        for pruned in (False, True):
            with self.subTest(pruned=pruned):
                done = self.expand(pruned=pruned, **changes)
                self.assertFalse(done.ok)
                self.assertIn(message, done.error)

    def test_an_ended_run_with_an_empty_result_does_not_hold_the_scopes_of_its_card(self) -> None:
        for status in ("failed", "superseded", "reassigned"):
            for pruned in (False, True):
                with self.subTest(status=status, pruned=pruned):
                    self.assertFalse(self.unverified(status=status))
                    done = self.expand(status=status, pruned=pruned)
                    self.assertTrue(done.ok, done.error)
                    self.assertEqual(self.result.read_bytes(), b"")

    def test_a_process_the_supervisor_stopped_counts_once_it_is_gone(self) -> None:
        stopped = {"status": "interrupted", "pid": None}
        self.assertFalse(self.unverified(**stopped, stopped_pid=self.record["pid"]))
        self.assertTrue(self.unverified(**stopped, stopped_pid=os.getpid()))

    def test_a_run_that_may_still_write_its_result_is_refused(self) -> None:
        for status in sorted(ACTIVE_WORKER_STATUSES):
            with self.subTest(status=status):
                self.assertTrue(self.unverified(status=status))
        for name, changes in {
            "no status": {"status": None},
            "process alive": {"pid": os.getpid()},
            "unreadable pid": {"pid": "unknown"},
            "no process named": {"pid": None},
            "launch outcome unknown": {"delivery_phase": "delivering"},
            "delivery outstanding": {"delivery_phase": "outstanding"},
            "given up": {"given_up": True},
        }.items():
            with self.subTest(name):
                self.assertTrue(self.unverified(**changes))
        self.assertFalse(self.expand(status="running", pid=os.getpid()).ok)
        self.assertFalse(self.expand(pid=os.getpid()).ok)
        self.assert_refused(pid=None)

    def test_a_result_written_just_before_the_process_ends_is_seen(self) -> None:
        def ends_after_writing(_pid: int) -> bool:
            self.result.write_text(json.dumps(REPORT), encoding="utf-8")
            return False

        with mock.patch.object(runtime_repo, "_pid_is_alive", side_effect=ends_after_writing):
            self.assertTrue(self.unverified())

    def test_a_result_with_content_that_is_no_report_is_refused(self) -> None:
        for content in (b"\n", b" ", b"{", b"null", b"{}", b"\xff", json.dumps({**REPORT, "outcome": "done"}).encode()):
            with self.subTest(content=content):
                self.result.write_bytes(content)
                self.assertTrue(self.unverified())
                self.assert_refused()

    def test_a_result_that_differs_from_what_was_recorded_is_refused(self) -> None:
        recorded = outcome_id(RUN_ID, REPORT)
        for key in ("consumed_result_id", "consumed_report_id"):
            with self.subTest(key):
                # The report that was taken over is gone.
                self.result.write_bytes(b"")
                self.assert_refused(**{key: recorded})
                self.result.write_text(json.dumps({**REPORT, "summary": "Other work"}), encoding="utf-8")
                self.assert_refused(**{key: recorded})
                self.result.write_text(json.dumps(REPORT), encoding="utf-8")
                self.assertFalse(self.unverified(**{key: recorded}))
        self.assert_refused()  # Nobody has taken this one over.

    def test_a_result_that_cannot_be_read_is_refused(self) -> None:
        real_stat = os.stat

        def denied(path, *args, **kwargs):
            if str(path) == str(self.result) and kwargs.get("follow_symlinks", True) and denied.armed:
                raise PermissionError(13, "Permission denied", str(path))
            return real_stat(path, *args, **kwargs)

        denied.armed = False
        real_reader = runtime_repo.worker_reported_outcome

        def unreadable(worker):
            denied.armed = True  # From here on; before this the path was seen to exist.
            return real_reader(worker)

        with mock.patch.object(runtime_repo, "worker_reported_outcome", unreadable), \
                mock.patch.object(runtime_repo.os, "stat", denied):
            self.assertTrue(self.unverified())

        self.result.write_text(json.dumps(REPORT), encoding="utf-8")
        with mock.patch.object(Path, "read_text", side_effect=PermissionError(13, "Permission denied")):
            self.assertTrue(self.unverified())
        self.result.unlink()
        self.assert_refused()  # A missing file.
        self.result.mkdir()
        self.assert_refused()  # A directory.
        self.result.rmdir()
        os.mkfifo(self.result)
        with mock.patch.object(runtime_repo, "worker_reported_outcome", return_value=None):  # Reading it would wait.
            self.assertTrue(self.unverified())

    def test_only_codex_leaves_an_empty_file_when_it_has_nothing_to_report(self) -> None:
        for mode in ("pi", "antigravity", None):
            with self.subTest(mode=mode):
                self.assertTrue(self.unverified(mode=mode))

    def test_unsaved_and_unmerged_work_of_that_run_is_still_protected(self) -> None:
        work = self.worktree / "work.py"
        work.write_text("unsaved = True\n", encoding="utf-8")
        self.assert_refused("Unsaved uncommitted changes")
        for args in (("add", "work.py"), ("commit", "-m", "local work")):
            subprocess.run(
                ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                cwd=self.worktree, check=True, capture_output=True,
            )
        self.assert_refused("nmerged")


if __name__ == "__main__":
    unittest.main()
