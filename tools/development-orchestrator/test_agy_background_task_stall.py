#!/usr/bin/env python3
"""Multi-poll stall accounting for agy workers that wait on background tasks.

agy moves a long command to the background, prints one plain-text line
(`root agent idle; waiting up to 2h0m0s for 1 background task(s)`) and then
stays silent until the command ends. These tests drive the real poll_workers
over many polls with a simulated clock, log and CPU counter; only the host
probes and the status/approval stores are mocked.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from control_plane.runtime import supervisor_runtime as supervisor
from orchestrator_test_support import EvidenceOutputIsolation

PID = 1234
STALL_AFTER = 300
POLL_SECONDS = 30
START = datetime(2026, 12, 24, 2, 49, 0, tzinfo=timezone.utc)
IDLE_LINE = "root agent idle; waiting up to 2h0m0s for 1 background task(s)"


def step(index: int, step_type: str, state: str = "DONE") -> str:
    return json.dumps({
        "event": "step_update",
        "step_update": {
            "conversation_id": "5e2ac40e-097b-46d7-8841-0e9e910bcd6a",
            "step_index": index,
            "state": state,
            "step_type": step_type,
        },
    })


def result(status: str) -> str:
    return json.dumps({"event": "result", "result": {"status": status, "response": ""}})


class AgyBackgroundTaskStallTests(EvidenceOutputIsolation, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        self.log_path = Path(tmpdir.name) / "worker.log"
        self.now = START
        self.cpu = 100
        self.activity: list[str] = []
        self.start_worker("antigravity")

    def start_worker(self, adapter: str) -> None:
        self.config = {
            "schema": {
                "tasks_path": "tasks",
                "task_id_field": "id",
                "assignee_field": "owner",
                "reviewer_field": "reviewer",
            },
            "supervisor": {"stall_after_seconds": STALL_AFTER},
            "ready_dispatcher": {
                "review_statuses": ["review"],
                "owned_statuses": ["in_progress", "todo"],
                "done_statuses": ["done"],
                "active_worker_statuses": ["running", "stalled"],
            },
            "providers": {},
            "agents": {adapter: {"id": adapter, "display_name": adapter.title(), "adapter": adapter}},
        }
        self.tasks = {
            "tasks": [{"id": "AGY-BG", "status": "in_progress", "owner": adapter.title(), "reviewer": "Reviewer"}]
        }
        self.worker = {
            "run_id": "run-1",
            "task_id": "AGY-BG",
            "provider": adapter,
            "agent_id": adapter,
            "status": "running",
            "queue_event_id": "evt-1",
            "pid": PID,
            "log_path": str(self.log_path),
        }
        self.state = {"queue": {"events": {"evt-1": {"status": "started"}}}, "workers": {"run-1": self.worker}}

    def append(self, *lines: str) -> None:
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.writelines(f"{line}\n" for line in lines)
        os.utime(self.log_path, (self.now.timestamp(), self.now.timestamp()))

    def poll(self, *, cpu_active: bool) -> None:
        """Advance the clock by one poll interval and run one real poll."""
        self.now += timedelta(seconds=POLL_SECONDS)
        if cpu_active:
            self.cpu += 50
        clock = mock.Mock(wraps=datetime)
        clock.now.side_effect = lambda tz=None: self.now
        with (
            mock.patch.object(supervisor, "datetime", clock),
            mock.patch.object(supervisor, "load_approval_state", return_value={"pending": [], "history": []}),
            mock.patch.object(supervisor, "load_status", return_value=self.tasks),
            mock.patch.object(supervisor, "load_provider_report", return_value={}),
            mock.patch.object(supervisor, "retry_due_workers", return_value=False),
            mock.patch.object(supervisor, "pid_is_alive", return_value=True),
            mock.patch.object(supervisor, "worker_process_tree_cpu_ticks", return_value={PID: self.cpu}),
            mock.patch.object(supervisor, "terminate_worker_pid") as terminate,
            mock.patch.object(supervisor, "finalize_terminal_worker_outcome") as finalize,
            mock.patch.object(
                supervisor, "write_activity_log",
                side_effect=lambda _config, entry: self.activity.append(entry["type"]),
            ),
        ):
            supervisor.poll_workers(self.config, self.state)
        if terminate.called:
            finalize.assert_called_once()
            self.activity.append("terminated")

    def poll_until(self, event: str, *, cpu_active: bool, limit: int = 60, before_poll=None) -> float:
        """Poll until `event` is recorded; return the simulated seconds it took."""
        started = self.now
        for index in range(limit):
            if before_poll is not None:
                before_poll(index)
            self.poll(cpu_active=cpu_active)
            if event in self.activity:
                return (self.now - started).total_seconds()
        self.fail(f"{event} not recorded within {limit} polls: {self.activity}")

    def launch_background_task(self) -> None:
        """The log shape of the worker killed on 2026-12-24 (run ...024858Z-0b95ff56)."""
        self.append(step(0, "user_input"), step(1, "agent_response"), step(2, "tool", "ACTIVE"))
        self.poll(cpu_active=True)
        self.append(IDLE_LINE)

    def test_background_task_using_cpu_is_never_stalled(self) -> None:
        self.launch_background_task()
        for _ in range(60):  # 30 minutes of silence, six times the stall limit
            self.poll(cpu_active=True)
        self.assertEqual(self.activity, [])
        self.assertEqual(self.worker["status"], "running")

    def test_background_task_announced_by_a_final_response_is_never_stalled(self) -> None:
        self.append(step(0, "user_input"), step(1, "tool"))
        self.poll(cpu_active=True)
        self.append(step(2, "agent_response"))
        for _ in range(60):
            self.poll(cpu_active=True)
        self.assertEqual(self.activity, [])

    def test_background_task_started_after_a_recovered_retry_is_never_stalled(self) -> None:
        self.append(step(0, "user_input"), step(1, "tool"))
        self.poll(cpu_active=True)
        self.append(step(2, "error_message"))
        self.poll(cpu_active=True)
        self.append(step(3, "agent_response"), IDLE_LINE)
        for _ in range(60):
            self.poll(cpu_active=True)
        self.assertEqual(self.activity, [])

    def test_finished_background_task_without_cpu_stalls_on_the_original_limits(self) -> None:
        self.launch_background_task()
        for _ in range(20):
            self.poll(cpu_active=True)
        self.assertEqual(self.activity, [])
        finished_at = self.now
        self.poll_until("worker_stalled", cpu_active=False)
        self.assertEqual((self.now - finished_at).total_seconds(), STALL_AFTER)
        self.poll_until("terminated", cpu_active=False)
        self.assertEqual((self.now - finished_at).total_seconds(), STALL_AFTER * 2)

    def assert_retry_loop_ignores_cpu(self, append_retry) -> None:
        self.append(step(0, "user_input"))
        last_progress = self.now
        self.poll(cpu_active=False)
        self.poll_until("worker_stalled", cpu_active=True, before_poll=append_retry)
        # Whichever poll first sees the loop may already have credited CPU.
        self.assertLessEqual((self.now - last_progress).total_seconds(), STALL_AFTER + 2 * POLL_SECONDS)
        self.poll_until("terminated", cpu_active=True, before_poll=append_retry)
        self.assertLessEqual((self.now - last_progress).total_seconds(), STALL_AFTER * 2 + 2 * POLL_SECONDS)
        self.assertNotIn("worker_recovered", self.activity)

    def test_error_only_retries_are_terminated_despite_cpu(self) -> None:
        self.assert_retry_loop_ignores_cpu(lambda i: self.append(step(i + 1, "error_message")))

    def test_sparse_error_retries_get_no_cpu_credit_between_appends(self) -> None:
        """Polls that land between two retries see an unchanged log; that quiet
        gap belongs to the retry loop and must not renew the stall clock."""
        def append_retry(index: int) -> None:
            if index % 4 == 0:
                self.append(step(index // 4 + 1, "error_message"))

        self.assert_retry_loop_ignores_cpu(append_retry)

    def test_response_then_error_retries_are_terminated_despite_cpu(self) -> None:
        self.assert_retry_loop_ignores_cpu(
            lambda i: self.append(step(i + 1, "error_message" if i % 2 else "agent_response"))
        )

    def test_retries_after_a_background_wait_are_terminated_despite_cpu(self) -> None:
        self.launch_background_task()
        for _ in range(20):
            self.poll(cpu_active=True)
        self.assertEqual(self.activity, [])
        retries_began = self.now
        self.poll_until(
            "terminated", cpu_active=True, before_poll=lambda i: self.append(step(i + 3, "error_message"))
        )
        self.assertLessEqual((self.now - retries_began).total_seconds(), STALL_AFTER * 2)
        self.assertNotIn("worker_recovered", self.activity)

    def test_error_result_gets_no_cpu_credit(self) -> None:
        self.append(step(0, "user_input"), step(1, "tool"))
        self.poll(cpu_active=False)
        self.append(result("ERROR"))
        self.poll_until("terminated", cpu_active=True)

    def test_other_adapters_keep_cpu_credit_for_any_log_text(self) -> None:
        self.start_worker("codex")
        self.append(step(0, "user_input"))
        self.poll(cpu_active=True)
        self.append(step(1, "error_message"), IDLE_LINE)
        for _ in range(60):
            self.poll(cpu_active=True)
        self.assertEqual(self.activity, [])
        quiet_from = self.now
        self.poll_until("worker_stalled", cpu_active=False)
        self.assertEqual((self.now - quiet_from).total_seconds(), STALL_AFTER)


if __name__ == "__main__":
    unittest.main()
