from __future__ import annotations

import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from unittest.mock import patch
from typing import Any

from control_plane.usecases.supervisor_tick import (
    SupervisorTickOptions,
    SupervisorTickPorts,
    SupervisorTickRunner,
    TickPhase,
    build_tick_plan,
)


def recording_ports(calls: list[str], *, focus_mode: str) -> SupervisorTickPorts:
    state: dict[str, Any] = {
        "supervisor": {},
        "workers": {},
        "queue": {"events": {}},
    }

    def record(name: str, result: Any = False):
        def callback(*_args: Any, **_kwargs: Any) -> Any:
            calls.append(name)
            return result

        return callback

    return SupervisorTickPorts(
        utc_now=record("utc_now", "2026-07-18T00:00:00Z"),
        current_pid=record("current_pid", 42),
        notify=record("notify", None),
        load_runtime_state=record("load_runtime_state", state),
        save_runtime_state=record("save_runtime_state", None),
        refresh_control_plane_summary=record("refresh_summary", None),
        load_status=record("load_status", {"execution_mode": focus_mode}),
        load_provider_report=record("load_provider_report", {}),
        safe_load_approval_state=record("load_approvals", {"pending": []}),
        ensure_candidate_lifecycle_migration=record("migrate_candidate", False),
        write_supervisor_pid=record("write_pid", None),
        write_activity_log=record("activity_log", None),
        console_log=record("console_log", None),
        desired_focus_mode=record("desired_focus_mode", focus_mode),
        update_mode_metadata=record("update_mode", None),
        reap_finished_children=record("reap_children", 0),
        maintain_disk_guard=record("disk_guard", False),
        expire_provider_pauses=record("expire_pauses", []),
        prune_stale_approvals=record("prune_approvals", []),
        run_scan=record("scan", False),
        poll_workers=record("poll_workers", False),
        cleanup_inactive_worker_worktrees=record("cleanup_worktrees", False),
        reconcile_queue_records=record("reconcile_queue", False),
        prune_event_queue=record("prune_queue", False),
        prune_completed_dispatch_pauses=record("prune_dispatch_pauses", False),
        prune_unmatched_provider_pauses=record("prune_provider_pauses", False),
        prune_failure_streaks=record("prune_failure_streaks", False),
        refresh_chair_review_state=record("refresh_chair", False),
        reconcile_optional_automation=record("reconcile_optional", False),
        ensure_planning_baton_dispatch=record("planning_baton", False),
        queue_chair_review=record("queue_chair", False),
        break_full_deadlock=record("break_deadlock", False),
        dispatch_ready_tasks=record("dispatch_ready", False),
        process_queue=record("process_queue", False),
        sync_github_bus=record("github_sync", False),
        trim_worker_history=record("trim_workers", None),
        trim_seen_events=record("trim_events", None),
        log_runtime_summary=record("runtime_summary", None),
    )


class SupervisorTickPlanTests(unittest.TestCase):
    def test_planning_mode_has_no_execution_phase(self) -> None:
        plan = build_tick_plan("planning")

        self.assertEqual(
            plan.phases,
            (
                TickPhase.RECONCILE,
                TickPhase.PLANNING,
                TickPhase.DELIVERY,
                TickPhase.FINALIZE,
            ),
        )

    def test_unknown_mode_fails_closed_to_execution_plan(self) -> None:
        plan = build_tick_plan("unexpected")

        self.assertEqual(plan.focus_mode, "execution")
        self.assertIn(TickPhase.EXECUTION, plan.phases)


class SupervisorTickRunnerTests(unittest.TestCase):
    def test_scan_expires_pauses_once_on_the_final_snapshot(self) -> None:
        calls: list[str] = []
        runner = SupervisorTickRunner(recording_ports(calls, focus_mode="execution"))
        runner.run({"supervisor": {}, "watcher": {}}, SupervisorTickOptions(watch=True))
        self.assertEqual(calls.count("load_provider_report"), 1)
        self.assertEqual(calls.count("reconcile_queue"), 2)
        self.assertEqual(calls.count("expire_pauses"), 1)
        self.assertLess(calls.index("scan"), calls.index("expire_pauses"))
        self.assertLess(calls.index("expire_pauses"), calls.index("dispatch_ready"))

    def test_planning_tick_excludes_execution_policies(self) -> None:
        calls: list[str] = []
        runner = SupervisorTickRunner(recording_ports(calls, focus_mode="planning"))

        result = runner.run(
            {"supervisor": {}, "watcher": {}},
            SupervisorTickOptions(watch=False, manage_pid_file=False),
        )

        self.assertEqual(result.focus_mode, "planning")
        self.assertIn("planning_baton", calls)
        self.assertNotIn("queue_chair", calls)
        self.assertNotIn("dispatch_ready", calls)
        self.assertLess(calls.index("save_runtime_state"), calls.index("refresh_summary"))
        self.assertLess(calls.index("refresh_summary"), calls.index("runtime_summary"))

    def test_execution_tick_orders_reconcile_policy_delivery_finalize(self) -> None:
        calls: list[str] = []
        runner = SupervisorTickRunner(recording_ports(calls, focus_mode="execution"))

        result = runner.run(
            {"supervisor": {}, "watcher": {}},
            SupervisorTickOptions(watch=False, manage_pid_file=False),
        )

        self.assertEqual(result.focus_mode, "execution")
        ordered = [
            "migrate_candidate",
            "cleanup_worktrees",
            "refresh_chair",
            "queue_chair",
            "dispatch_ready",
            "process_queue",
            "github_sync",
            "save_runtime_state",
            "refresh_summary",
        ]
        positions = [calls.index(name) for name in ordered]
        self.assertEqual(positions, sorted(positions))


class ReleaseIntakeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 1_800_000_000
        self.lease = {
            "pid": 42, "started_at": "worker-supervisor-start", "marker": "release fence",
            "issued": self.now, "expires": self.now + 30, "deadline": self.now + 120,
        }
        self.state = {
            "supervisor": {"pid": 42, "started_at": self.lease["started_at"]},
            "maintenance": {"release_intake": self.lease},
            "workers": {"one": {"status": "waiting_approval"}, "two": {"status": "suspended_approval"}},
            "queue": {"events": {"one": {"status": "manual_pending"}}},
            "provider_pauses": {"pool:example": {"kind": "quota"}},
        }

    def run_tick(self, mode: str = "execution", *, at: int = 0, pid: int = 42):
        calls: list[str] = []
        stamp = datetime.fromtimestamp(self.now + at, timezone.utc).isoformat()
        ports = replace(
            recording_ports(calls, focus_mode=mode),
            current_pid=lambda: pid, utc_now=lambda: stamp,
            load_runtime_state=lambda _: self.state,
        )
        result = SupervisorTickRunner(ports).run(
            {"supervisor": {}, "watcher": {}}, SupervisorTickOptions(watch=True, manage_pid_file=False)
        )
        return calls, result

    def test_preserves_current_work_and_approval_polling_in_both_modes(self) -> None:
        for mode in ("execution", "planning"):
            snapshot = deepcopy(self.state)
            calls, result = self.run_tick(mode)
            self.assertEqual(result.phases, (TickPhase.RECONCILE, TickPhase.FINALIZE))
            for action in ("scan", "planning_baton", "reconcile_optional", "queue_chair",
                           "break_deadlock", "dispatch_ready", "process_queue"):
                self.assertNotIn(action, calls)
            for action in ("poll_workers", "prune_approvals", "expire_pauses", "refresh_chair",
                           "reconcile_queue", "github_sync", "save_runtime_state", "refresh_summary"):
                self.assertIn(action, calls)
            for key in ("workers", "queue", "provider_pauses"):
                self.assertEqual(self.state[key], snapshot[key])

    def test_approval_resume_and_quota_recovery_do_not_start_other_work(self) -> None:
        calls: list[str] = []
        ports = recording_ports(calls, focus_mode="execution")

        def recover(*_args):
            self.state["provider_pauses"].pop("pool:example", None)
            return ["pool:example"]

        def resume(*_args):
            self.state["workers"]["two"]["status"] = "running"
            return True

        runner = SupervisorTickRunner(replace(
            ports, load_runtime_state=lambda _: self.state,
            utc_now=lambda: datetime.fromtimestamp(self.now, timezone.utc).isoformat(),
            expire_provider_pauses=recover, poll_workers=resume,
        ))
        runner.run({"supervisor": {}, "watcher": {}}, SupervisorTickOptions(watch=True))
        self.assertEqual(self.state["workers"]["two"]["status"], "running")
        self.assertEqual(self.state["provider_pauses"], {})
        self.assertNotIn("dispatch_ready", calls)
        self.assertNotIn("process_queue", calls)
        self.assertIn("save_runtime_state", calls)

    def test_expiry_is_automatic_even_without_a_controller(self) -> None:
        self.assertNotIn("dispatch_ready", self.run_tick(at=29)[0])
        calls, _ = self.run_tick(at=30)
        for action in ("scan", "reconcile_optional", "dispatch_ready", "process_queue"):
            self.assertIn(action, calls)
        self.assertIn("planning_baton", self.run_tick("planning", at=31)[0])

    def test_does_not_pause_another_process_or_obey_invalid_records(self) -> None:
        for update in ({"started_at": "earlier"}, {"pid": 900}, {"pid": True},
                       {"expires": self.now + 301, "deadline": self.now + 900},
                       {"expires": None}, {"expires": float("inf")}, {"issued": self.now + 8},
                       {"deadline": self.now + 5}, {"marker": ""}, {"expires": "later"}):
            with self.subTest(update=update), patch.dict(self.lease, update):
                self.assertIn("dispatch_ready", self.run_tick()[0])
        self.assertIn("dispatch_ready", self.run_tick(pid=51)[0])
        self.assertIn("dispatch_ready", self.run_tick(pid=51, at=1)[0])

    def test_no_active_lease_keeps_the_normal_scheduler(self) -> None:
        for value in (None, [], {}, "busy"):
            self.state["maintenance"]["release_intake"] = value
            self.assertIn("process_queue", self.run_tick()[0])


if __name__ == "__main__":
    unittest.main()
