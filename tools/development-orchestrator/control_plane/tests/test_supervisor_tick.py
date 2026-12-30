from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from typing import Any

from adapters.base import DeliveryRequest, DeliveryResult
from adapters.file_inbox import FileInboxAdapter
from control_plane.domain.worker_lifecycle import ACTIVE_WORKER_STATUSES
from control_plane.infra import runtime_repo
from control_plane.runtime import supervisor_runtime as runtime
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
        resume_approved_workers=record("resume_approved", False),
        relaunch_due_workers=record("relaunch_workers", False),
        cleanup_inactive_worker_worktrees=record("cleanup_worktrees", False),
        reconcile_queue_records=record("reconcile_queue", False),
        prune_event_queue=record("prune_queue", False),
        prune_completed_dispatch_pauses=record("prune_dispatch_pauses", False),
        prune_unmatched_provider_pauses=record("prune_provider_pauses", False),
        prune_failure_streaks=record("prune_failure_streaks", False),
        refresh_chair_review_state=record("refresh_chair", False),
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
                TickPhase.RELAUNCH,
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
        self.assertEqual(calls.count("poll_workers"), 2)
        self.assertEqual(calls.count("save_runtime_state"), 3)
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
            "poll_workers",
            "refresh_chair",
            "cleanup_worktrees",
            "github_sync",
            "disk_guard",
            "expire_pauses",
            "prune_provider_pauses",
            "resume_approved",
            "relaunch_workers",
            "queue_chair",
            "dispatch_ready",
            "process_queue",
            "refresh_summary",
        ]
        positions = [calls.index(name) for name in ordered]
        self.assertEqual(positions, sorted(positions))
        commits = [index for index, name in enumerate(calls) if name == "save_runtime_state"]
        self.assertEqual(len(commits), 3)
        self.assertTrue(calls.index("refresh_chair") < commits[1] < calls.index("cleanup_worktrees"))
        polls = [index for index, name in enumerate(calls) if name == "poll_workers"]
        self.assertTrue(calls.index("disk_guard") < polls[1] < calls.index("resume_approved"))
        self.assertTrue(calls.index("process_queue") < commits[2] < calls.index("refresh_summary"))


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
            for action in ("scan", "relaunch_workers", "planning_baton", "queue_chair",
                           "break_deadlock", "dispatch_ready", "process_queue"):
                self.assertNotIn(action, calls)
            for action in ("poll_workers", "resume_approved", "prune_approvals", "expire_pauses", "refresh_chair",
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

        def resume(*_args, **_kwargs):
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
        for action in ("scan", "relaunch_workers", "dispatch_ready", "process_queue"):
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


class TickOnDisk(unittest.TestCase):
    """The state file, read while a step is still blocked, through the real entry point."""

    SLOW_STEPS = ("provider_capabilities", "cleanup_inactive_worker_worktrees",
                  "sync_github_bus", "maintain_disk_guard")

    def setUp(self) -> None:
        self.fresh_root()
        for name in self.SLOW_STEPS:
            target = "build_provider_capabilities" if name == "provider_capabilities" else name
            result = {"providers": {}} if name == "provider_capabilities" else False
            self.patch(target, lambda *_a, _result=result, **_k: _result)
        self.patch("utc_now", self.now)
        self.patch("save_runtime_state", self.save)

    def fresh_root(self) -> None:
        """Start over in a directory of its own: what an earlier scenario ended stays on file there."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        names = {"status_file": "ai-status.json", "activity_log": "activity.jsonl",
                 "state_file": "state.json", "event_queue": "events.jsonl",
                 "approval_queue": "approvals.json",
                 "provider_capabilities": "provider_capabilities.json",
                 "control_plane_summary": "summary.json"}
        self.config = {
            "schema": {"tasks_path": "tasks", "handoffs_path": "handoffs", "task_id_field": "id",
                       "status_field": "status", "assignee_field": "owner",
                       "reviewer_field": "reviewer"},
            "supervisor": {"stall_after_seconds": 3600}, "watcher": {}, "providers": {},
            "ready_dispatcher": {"enabled": False,
                                 "active_worker_statuses": ["running"]},
            "agents": {"codex": {"id": "codex", "display_name": "Codex", "provider": "codex"}},
            "github_bus": {"enabled": False},
            "paths": {key: str(self.root / name) for key, name in names.items()},
        }
        (self.root / "ai-status.json").write_text(json.dumps({
            "tasks": [{"id": "T", "status": "review", "owner": "Codex", "reviewer": "Claude",
                       "candidate_lifecycle_version": 1}], "handoffs": []}))
        self.write_report()
        self.clock = datetime.now(timezone.utc).replace(microsecond=0)
        self.saves = 0

    def patch(self, name: str, value: Any) -> None:
        patcher = patch.object(runtime, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def now(self) -> str:
        return self.clock.isoformat().replace("+00:00", "Z")

    def save(self, config: dict[str, Any], state: dict[str, Any]) -> None:
        self.saves += 1
        runtime_repo.save_runtime_state(config, state)

    def write_report(self, age: int = 0) -> None:
        at = datetime.now(timezone.utc) - timedelta(seconds=age)
        (self.root / "provider_capabilities.json").write_text(json.dumps(
            {"generated_at": at.isoformat(), "providers": {}}))

    def persisted(self) -> dict[str, Any]:
        return json.loads((self.root / "state.json").read_text())

    def edit(self, change: Any) -> None:
        """What the release controller and provider-pause do: rewrite the document."""
        with runtime_repo.runtime_state_lock(self.root / "state.json"):
            state = self.persisted()
            change(state)
            runtime_repo.save_runtime_state(self.config, state)

    def take_lease(self, state: dict[str, Any]) -> None:
        issued = int(self.clock.timestamp())
        live = state["supervisor"]
        state["maintenance"]["release_intake"] = {
            "pid": live["pid"], "started_at": live["started_at"], "marker": "rollout",
            "issued": issued, "expires": issued + 60, "deadline": issued + 120}

    def pause_lane(self, state: dict[str, Any], lane: str = "codex") -> None:
        state["provider_pauses"][lane] = {
            "kind": "quota", "schema": 3, "scope": "lane", "lane_id": lane,
            "resume_at": self.clock.timestamp() + 86400}

    def take_lease_and_pause(self, state: dict[str, Any]) -> None:
        self.take_lease(state)
        self.pause_lane(state)

    def exited_pid(self) -> int:
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait(timeout=30)
        return process.pid

    def seed_exited_worker(self, run_id: str) -> None:
        event = {"event_id": "E", "task_id": "T", "target_agent": "codex", "message": "work"}
        (self.root / "events.jsonl").write_text(json.dumps(event) + "\n")
        stamp = self.now()
        runtime_repo.save_runtime_state(self.config, {
            "initialized_at": stamp,
            "queue": {"events": {"E": {"status": "started", "attempt_count": 1}}},
            "workers": {run_id: {"run_id": run_id, "task_id": "T", "agent_id": "codex",
                              "provider": "codex", "status": "running", "pid": self.exited_pid(),
                              "queue_event_id": "E", "last_event_at": stamp}},
            "supervisor": {"pid": runtime.os.getpid(), "started_at": stamp,
                           "last_heartbeat_at": stamp, "lifecycle": "running"},
        })

    def tick(self, *, watch: bool = True) -> None:
        runtime.run_once(self.config, watch=watch, quiet=True, manage_pid_file=False)

    def tick_blocked_in(self, step: str, inspect: Any, *, watch: bool = True,
                        error: Exception | None = None, result: Any = False) -> BaseException | None:
        """Run one tick, call inspect() while `step` is blocked, then let it return."""
        entered, release = threading.Event(), threading.Event()
        raised: list[BaseException] = []

        def block(*_args: Any, **_kwargs: Any) -> Any:
            entered.set()
            release.wait(30)
            if error:
                raise error
            return {"providers": {}} if step == "provider_capabilities" else result

        def run() -> None:
            try:
                self.tick(watch=watch)
            except Exception as exc:
                raised.append(exc)
            finally:
                entered.set()

        name = "build_provider_capabilities" if step == "provider_capabilities" else step
        if step == "provider_capabilities":
            self.write_report(age=7200)
        with patch.object(runtime, name, block):
            thread = threading.Thread(target=run, daemon=True)
            thread.start()
            try:
                self.assertTrue(entered.wait(30))
                self.assertTrue(thread.is_alive(), raised)
                inspect()
            finally:
                release.set()
                thread.join(30)
        self.assertFalse(thread.is_alive())
        return raised[0] if raised else None


class SlowHousekeepingTests(TickOnDisk):
    def test_heartbeat_and_exit_are_on_disk_before_any_slow_step_returns(self) -> None:
        for step in self.SLOW_STEPS:
            for watch in (True, False):
                with self.subTest(step=step, watch=watch):
                    self.fresh_root()
                    self.seed_exited_worker("W")
                    self.clock += timedelta(seconds=60)
                    began = self.now()

                    def inspect() -> None:
                        state = self.persisted()
                        self.assertEqual(state["supervisor"]["last_heartbeat_at"], began)
                        self.assertNotEqual(state["workers"]["W"]["status"], "running")
                        tick = state["supervisor"]["tick"]
                        self.assertEqual(tick["started_at"], began)
                        self.assertEqual(tick["last_completed_phase"], "reconcile")
                        self.assertNotEqual(tick.get("completed_at"), began)
                        self.clock += timedelta(seconds=90)

                    self.assertIsNone(self.tick_blocked_in(step, inspect, watch=watch))
                    done = self.persisted()["supervisor"]
                    self.assertEqual(done["last_heartbeat_at"], self.now())
                    self.assertEqual(done["tick"]["completed_at"], self.now())
                    self.assertEqual(done["tick"]["started_at"], began)
                    self.assertEqual(done["tick"]["last_completed_phase"], "finalize")

    def test_exit_is_on_disk_while_the_chair_acts_on_what_was_settled(self) -> None:
        """Applying a chair review can ask git and GitHub, before the commit it shares with the exits."""
        self.seed_exited_worker("W")
        self.clock += timedelta(seconds=60)
        began = self.now()

        def inspect() -> None:
            state = self.persisted()
            self.assertNotIn(state["workers"]["W"]["status"], ACTIVE_WORKER_STATUSES)
            self.assertEqual(state["supervisor"]["last_heartbeat_at"], began)
            self.assertEqual(state["supervisor"]["tick"]["started_at"], began)

        self.assertIsNone(self.tick_blocked_in("refresh_chair_review_state", inspect))

    def test_blocked_step_after_a_slow_one_names_the_slow_one_as_finished(self) -> None:
        self.tick()

        def slow_cleanup(*_args: Any) -> bool:
            self.clock += timedelta(seconds=40)
            return False

        def inspect() -> None:
            supervisor = self.persisted()["supervisor"]
            self.assertEqual(supervisor["tick"]["last_completed_phase"], "worktree_cleanup")
            self.assertEqual(supervisor["tick"]["last_completed_at"], self.now())
            self.assertEqual(supervisor["last_heartbeat_at"], self.now())

        with patch.object(runtime, "cleanup_inactive_worker_worktrees", slow_cleanup):
            self.assertIsNone(self.tick_blocked_in("sync_github_bus", inspect))

    def test_quick_tick_writes_state_three_times(self) -> None:
        self.tick()
        self.saves = 0
        self.tick()
        # The scan writes a fourth time through watch_events.
        self.assertEqual(self.saves, 3)

    def test_second_boundary_inside_a_quick_tick_is_not_a_second_heartbeat(self) -> None:
        for seconds, beats in ((1, 1), (2, 2)):
            with self.subTest(seconds=seconds):
                self.tick()
                self.clock += timedelta(seconds=60)
                began = self.now()

                def step(*_args: Any) -> bool:
                    self.clock += timedelta(seconds=seconds)
                    return False

                with patch.object(runtime, "sync_github_bus", step):
                    self.tick()
                supervisor = self.persisted()["supervisor"]
                self.assertEqual(len({began, supervisor["last_heartbeat_at"]}), beats)
                self.assertEqual(supervisor["tick"]["completed_at"], self.now())

    def test_failed_step_keeps_the_committed_lifecycle_and_says_where_it_stopped(self) -> None:
        self.seed_exited_worker("W")
        self.clock += timedelta(seconds=60)
        began = self.now()

        def fail_later() -> None:
            self.clock += timedelta(seconds=45)

        error = self.tick_blocked_in("sync_github_bus", fail_later, error=RuntimeError("gh broke"))
        self.assertEqual(str(error), "gh broke")
        state = self.persisted()
        tick = state["supervisor"]["tick"]
        self.assertEqual(tick["last_failure"], {
            "at": self.now(), "phase": "github_sync", "error": "RuntimeError: gh broke"})
        self.assertEqual((tick["last_completed_phase"], tick["last_completed_at"]),
                         ("worktree_cleanup", began))
        self.assertNotIn("completed_at", tick)
        self.assertEqual(state["supervisor"]["last_heartbeat_at"], began)
        self.assertNotEqual(state["workers"]["W"]["status"], "running")

        self.clock += timedelta(seconds=5)
        self.tick()
        tick = self.persisted()["supervisor"]["tick"]
        self.assertGreater(tick["completed_at"], tick["last_failure"]["at"])

    def test_tick_that_cannot_read_the_board_leaves_the_state_as_it_was(self) -> None:
        self.tick()
        before = (self.root / "state.json").read_bytes()
        self.clock += timedelta(seconds=10)
        (self.root / "ai-status.json").write_text("{")
        with self.assertRaises(ValueError):
            self.tick()
        self.assertEqual((self.root / "state.json").read_bytes(), before)

    def test_nothing_is_launched_when_the_lifecycle_cannot_be_saved(self) -> None:
        self.tick()
        with patch.object(runtime, "save_runtime_state", side_effect=OSError("disk full")), \
                patch.object(runtime, "process_queue", return_value=False) as deliver, \
                self.assertRaisesRegex(OSError, "disk full"):
            self.tick()
        deliver.assert_not_called()

    def test_lease_written_during_a_slow_step_stops_dispatch_and_survives(self) -> None:
        self.tick()

        for seconds, admitted in ((10, False), (90, True)):
            with self.subTest(seconds=seconds), \
                    patch.object(runtime, "dispatch_ready_tasks", return_value=False) as dispatch, \
                    patch.object(runtime, "process_queue", return_value=False) as deliver:
                def inspect() -> None:
                    self.edit(self.take_lease)
                    self.clock += timedelta(seconds=seconds)

                self.assertIsNone(self.tick_blocked_in("sync_github_bus", inspect))
                self.assertEqual((dispatch.called, deliver.called), (admitted, admitted))
                lease = self.persisted()["maintenance"]["release_intake"]
                self.assertEqual(lease["marker"], "rollout")
                # Withdrawn while blocked: it must not come back from memory.
                self.assertIsNone(self.tick_blocked_in(
                    "sync_github_bus",
                    lambda: self.edit(lambda state: state["maintenance"].pop("release_intake"))))
                self.assertNotIn("release_intake", self.persisted()["maintenance"])

    def assert_lease_and_pause_hold(self, dispatch: Any, deliver: Any) -> None:
        dispatch.assert_not_called()
        deliver.assert_not_called()
        state = self.persisted()
        self.assertEqual(state["maintenance"]["release_intake"]["marker"], "rollout")
        self.assertIn("codex", state["provider_pauses"])
        self.assertEqual(state["supervisor"]["tick"]["completed_at"], self.now())

    def publish_against_another_writer(self, publish: Any) -> None:
        """Have a second thread take a lease and pause a lane between the read-back and the save."""
        attempted, finished = threading.Event(), threading.Event()
        errors: list[Exception] = []
        waited: list[bool] = []

        def other_writer() -> None:
            path = runtime_repo.runtime_state_lock_path(self.root / "state.json")
            lock = runtime_repo._runtime_lock_state(path).lock
            free = lock.acquire(blocking=False)
            waited.append(not free)
            attempted.set()
            try:
                self.edit(self.take_lease_and_pause)
            except Exception as exc:
                errors.append(exc)
            finally:
                if free:
                    lock.release()
                finished.set()

        writer = threading.Thread(target=other_writer, daemon=True)

        def save(config: dict[str, Any], state: dict[str, Any]) -> None:
            if not attempted.is_set():
                writer.start()
                self.assertTrue(attempted.wait(10))
                if not waited[0]:
                    self.assertTrue(finished.wait(10))
            runtime_repo.save_runtime_state(config, state)

        with patch.object(runtime, "save_runtime_state", save):
            publish()
        writer.join(10)
        self.assertFalse(writer.is_alive())
        self.assertEqual((errors, waited), ([], [True]))

    def assert_held_on_disk(self) -> None:
        state = self.persisted()
        self.assertEqual(state["maintenance"].get("release_intake", {}).get("marker"), "rollout")
        self.assertIn("codex", state["provider_pauses"])

    def test_no_writer_gets_between_reading_the_state_back_and_saving_it(self) -> None:
        with self.subTest("commit"):
            self.tick()
            runner = SupervisorTickRunner(runtime.supervisor_tick_ports())
            state = runner._load(self.config)

            def commit() -> None:
                runner.ports = runtime.supervisor_tick_ports()
                runner._commit(self.config, state, "execution", complete=True)

            self.publish_against_another_writer(commit)
            self.assert_held_on_disk()
            self.assertTrue(runner._intake_paused(self.config, state))
            self.assertIn("codex", state["provider_pauses"])
        with self.subTest("failure record"):
            self.fresh_root()
            self.tick()

            def record() -> None:
                SupervisorTickRunner(runtime.supervisor_tick_ports())._record_failure(
                    self.config, RuntimeError("offline"))

            self.publish_against_another_writer(record)
            self.assert_held_on_disk()
            self.assertIn("offline", self.persisted()["supervisor"]["tick"]["last_failure"]["error"])
        with self.subTest("whole tick"):
            self.fresh_root()
            self.seed_exited_worker("W")
            with patch.object(runtime, "prune_unmatched_provider_pauses", return_value=False), \
                    patch.object(runtime, "process_queue", return_value=False) as deliver:
                self.publish_against_another_writer(self.tick)
            self.assert_held_on_disk()
            deliver.assert_not_called()

    def test_lease_written_before_the_poll_saves_an_exit_survives_it(self) -> None:
        self.seed_exited_worker("W")

        poll = runtime.poll_workers
        landed: list[bool] = []

        def land(*args: Any, **kwargs: Any) -> bool:
            if not landed:
                landed.append(True)
                self.edit(self.take_lease_and_pause)
            return poll(*args, **kwargs)

        with patch.object(runtime, "poll_workers", land), \
                patch.object(runtime, "prune_unmatched_provider_pauses", return_value=False), \
                patch.object(runtime, "process_queue", return_value=False) as deliver:
            self.tick()
        self.assert_held_on_disk()
        self.assertNotEqual(self.persisted()["workers"]["W"]["status"], "running")
        deliver.assert_not_called()

    def test_failed_save_releases_the_state_lock(self) -> None:
        self.tick()
        with patch.object(runtime, "save_runtime_state", side_effect=OSError("disk full")), \
                self.assertRaisesRegex(OSError, "disk full"):
            self.tick()
        writer = threading.Thread(target=self.edit, args=(self.take_lease_and_pause,), daemon=True)
        writer.start()
        writer.join(10)
        self.assertFalse(writer.is_alive())
        self.assert_held_on_disk()

    def test_lost_state_directory_is_not_made_again(self) -> None:
        directory = self.root / "nested"
        directory.mkdir()
        self.config["paths"]["state_file"] = str(directory / "state.json")
        self.tick()
        runner = SupervisorTickRunner(runtime.supervisor_tick_ports())
        state = runner._load(self.config)
        directory.rename(self.root / "moved")
        with self.assertRaises(runtime_repo.RuntimeStateLost):
            runner._commit(self.config, state, "execution")
        self.assertFalse(directory.exists())

    def test_lease_and_pause_written_while_the_tick_is_saving_stop_dispatch(self) -> None:
        """Another writer replaces the file before the save that preceded it has returned."""
        write_digest = runtime_repo.write_state_digest

        def slow_sync(*_args: Any) -> bool:
            self.clock += timedelta(seconds=10)
            return False

        def withdraw(state: dict[str, Any]) -> None:
            state["maintenance"].pop("release_intake", None)
            state["provider_pauses"].pop("codex", None)

        self.tick()
        for point in ("after_state", "after_digest"):
            with self.subTest(point=point):
                self.edit(withdraw)
                self.clock += timedelta(seconds=10)
                landed: list[str] = []

                def land(state: dict[str, Any], at: str) -> None:
                    tick = (state.get("supervisor") or {}).get("tick") or {}
                    if (at == point and not landed
                            and tick.get("last_completed_phase") == "github_sync"):
                        landed.append(at)
                        self.edit(self.take_lease_and_pause)

                def digest_write(config: dict[str, Any], state: dict[str, Any]) -> None:
                    land(state, "after_state")
                    write_digest(config, state)
                    land(state, "after_digest")

                with patch.object(runtime, "sync_github_bus", slow_sync), \
                        patch.object(runtime_repo, "write_state_digest", digest_write), \
                        patch.object(runtime, "prune_unmatched_provider_pauses", return_value=False), \
                        patch.object(runtime, "dispatch_ready_tasks", return_value=False) as dispatch, \
                        patch.object(runtime, "process_queue", return_value=False) as deliver:
                    self.tick()
                self.assertEqual(landed, [point])
                self.assert_lease_and_pause_hold(dispatch, deliver)

    def test_lease_written_while_dispatching_stops_delivery(self) -> None:
        self.tick()

        def dispatch(*_args: Any) -> bool:
            self.edit(self.take_lease)
            return False

        with patch.object(runtime, "dispatch_ready_tasks", dispatch), \
                patch.object(runtime, "process_queue", return_value=False) as deliver:
            self.tick()
        deliver.assert_not_called()
        self.assertIn("release_intake", self.persisted()["maintenance"])

    def test_pause_changes_made_during_a_slow_step_survive(self) -> None:
        later = self.clock.timestamp() + 86400

        def pause(lane: str) -> dict[str, Any]:
            return {"kind": "quota", "schema": 3, "scope": "lane", "lane_id": lane,
                    "paused_at": "2026-01-01T00:00:00Z", "resume_at": later}

        def failure(run: str) -> dict[str, Any]:
            return {"task_id": "T", "provider": "codex", "worker_run_id": run,
                    "failure_kind": "tool"}

        runtime_repo.save_runtime_state(self.config, {
            "provider_pauses": {key: pause(key) for key in ("cleared", "kept", "contested")},
            "dispatch_pauses": [failure("cleared"), failure("kept")]})

        def operator(state: dict[str, Any]) -> None:
            del state["provider_pauses"]["cleared"]
            state["provider_pauses"]["added"] = pause("added")
            state["provider_pauses"]["contested"].update(reason="operator", paused_at="2026-01-01T00:00:01Z")
            state["dispatch_pauses"] = [failure("kept"), failure("added")]

        def own_pauses(_config: Any, state: dict[str, Any]) -> bool:
            state["provider_pauses"]["own"] = pause("own")
            state["provider_pauses"]["contested"].update(reason="this tick", paused_at="2026-01-01T00:00:02Z")
            return False

        with patch.object(runtime, "cleanup_inactive_worker_worktrees", own_pauses), \
                patch.object(runtime, "prune_completed_dispatch_pauses", return_value=False), \
                patch.object(runtime, "prune_unmatched_provider_pauses", return_value=False):
            self.assertIsNone(self.tick_blocked_in("sync_github_bus", lambda: self.edit(operator)))
        state = self.persisted()
        self.assertEqual(set(state["provider_pauses"]), {"kept", "added", "own", "contested"})
        self.assertEqual(state["provider_pauses"]["contested"]["reason"], "this tick")
        self.assertEqual([item["worker_run_id"] for item in state["dispatch_pauses"]],
                         ["kept", "added"])


class RelaunchTests(TickOnDisk):
    """A retry, a rotation and an inbox fallback start after the exits are on file, or not at all.

    Only the worktree and the provider's CLI are replaced; admission, leases and
    refusals are the real ones.
    """

    KINDS = ("retry", "rotation", "fallback")
    ENDED = {"retry": "retried", "rotation": "rotated", "fallback": "fallback"}

    def setUp(self) -> None:
        super().setUp()
        live = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        self.addCleanup(live.wait, 30)
        self.addCleanup(live.stdin.close)
        self.live_pid = live.pid
        self.delivered: list[tuple[str, str]] = []
        self.delivery_error: str | None = None
        self.workspace_calls = 0
        self.patch("build_adapter", lambda name, **_kwargs: SimpleNamespace(
            deliver=lambda request: self.deliver(name, request)))
        self.patch("ensure_execution_workspace", self.workspace)
        self.detect = runtime.detect_worker_failure_signal
        self.patch("detect_worker_failure_signal", lambda worker: runtime.WorkerFailureSignal(
            "No capacity available", "antigravity_stream_result_error", True,
        ) if worker["run_id"] == "R" and worker["pid"] != self.live_pid else self.detect(worker))

    def deliver(self, adapter: str, request: Any) -> DeliveryResult:
        if self.delivery_error:
            return DeliveryResult(False, adapter, request.agent_id, adapter, False, False, error=self.delivery_error)
        self.delivered.append((adapter, request.task_id))
        return DeliveryResult(True, adapter, request.agent_id, adapter, True, False,
                              run_id=runtime.new_runtime_id("next"), pid=self.live_pid)

    def workspace(self, *_args: Any) -> tuple[Path, str, str, str]:
        self.workspace_calls += 1
        return self.root, "task/u", "dev", "existing_worktree"

    def card(self, task_id: str, owner: str) -> dict[str, Any]:
        return {"id": task_id, "status": "in_progress", "owner": owner, "reviewer": "Pi", "depends_on": [],
                "write_scopes": [f"src/{task_id}"], "mutates_canonical": True, "candidate_lifecycle_version": 1}

    def seed(self, kind: str, lane: str = "codex") -> str:
        """An exited worker W, and R, which something has to follow; returns the lane of R."""
        self.fresh_root()
        self.delivered.clear()
        self.workspace_calls = 0
        lane = "gemini" if kind == "rotation" else lane
        rotation = {"enabled": True, "primary": "", "fallback": "other", "cooldown_seconds": 900}
        self.config["agents"]["gemini"] = {
            "id": "gemini", "display_name": "Gemini", "provider": "gemini", "adapter": "antigravity"}
        if lane == "claude":
            self.config["agents"]["claude"] = {
                "id": "claude", "display_name": "Claude", "provider": "claude", "adapter": "claude_cli"}
        self.config["agents"]["codex"]["adapter"] = "codex"
        self.config["providers"] = {"gemini": {"antigravity": {"model_rotation": rotation}}}
        self.config["paths"]["antigravity_rotation"] = str(self.root / "rotation.json")
        self.config["worker_retry"] = {"max_attempts": 0, "fallback_mode": "file_inbox"}
        # W is over by then. The parent of a retry or a fallback keeps counting in its lane; a rotated one does not.
        self.config["ready_dispatcher"]["max_tasks_per_agent"] = 1 if kind == "rotation" else 2
        self.seed_exited_worker("W")
        card = self.card("U", lane.capitalize())
        board = json.loads((self.root / "ai-status.json").read_text())
        board["tasks"][0]["write_scopes"] = ["src/T"]
        board["tasks"].append(card)
        (self.root / "ai-status.json").write_text(json.dumps(board))
        with (self.root / "events.jsonl").open("a") as queue:
            queue.write(json.dumps({"event_id": "F", "task_id": "U", "target_agent": lane, "message": "go",
                                    "reason": "owned_in_progress_dispatch"}) + "\n")
        request = DeliveryRequest(
            agent_id=lane, provider=lane, delivery_mode="codex", message="go", task_id="U",
            reason="owned_in_progress_dispatch", metadata={"mode": "execution", "task": card})
        parent = {"run_id": "R", "task_id": "U", "agent_id": lane, "provider": lane, "status": "running",
                  "pid": self.exited_pid(), "queue_event_id": "F", "last_event_at": self.now(), "attempt_count": 1,
                  "reservation_id": "lease-R",
                  "retry_count": 0, "request_snapshot": runtime.request_snapshot(request)}
        if kind == "retry":
            parent.update(status="retry_backoff", next_retry_at="2020-01-01T00:00:00Z", retry_count=1)

        def add(state: dict[str, Any]) -> None:
            state["workers"]["R"] = parent
            state["queue"]["events"]["F"] = {"status": "started", "attempt_count": 1, "run_id": "R"}

        self.edit(add)
        return lane

    def edit_board(self, change: Any) -> None:
        board = json.loads((self.root / "ai-status.json").read_text())
        change(board["tasks"])
        (self.root / "ai-status.json").write_text(json.dumps(board))

    def leave_only_the_card(self) -> None:
        """No worker, event or other card, so that the dispatcher queues U itself."""
        self.edit_board(lambda tasks: tasks.pop(0))
        self.config["ready_dispatcher"]["enabled"] = True
        (self.root / "events.jsonl").write_text("")
        state = runtime_repo.load_runtime_state(self.config)
        state["workers"].clear()
        state["queue"]["events"].clear()
        runtime_repo.save_runtime_state(self.config, state)

    def assert_waiting(self, kind: str) -> dict[str, Any]:
        """W is settled on file, and R still holds its card until something follows it."""
        state = self.persisted()
        self.assertNotIn(state["workers"]["W"]["status"], ACTIVE_WORKER_STATUSES)
        waiting = state["workers"]["R"]
        self.assertEqual(waiting["status"], "retry_backoff")
        self.assertEqual((waiting.get("relaunch") or {}).get("kind"), None if kind == "retry" else kind)
        self.assertEqual(state["queue"]["events"]["F"]["status"], "started")
        self.assertEqual(self.delivered, [])
        return state

    def assert_launched(self, kind: str) -> None:
        self.assertEqual(self.delivered, [
            ({"retry": "codex", "rotation": "antigravity", "fallback": "file_inbox"}[kind], "U")])
        workers = self.persisted()["workers"]
        parent = workers["R"]
        self.assertEqual(parent["status"], self.ENDED[kind], parent.get("last_error"))
        self.assertNotIn("relaunch", parent)
        successor = {"retry": "superseded_by_run_id", "rotation": "rotation_redispatch_run_id",
                     "fallback": "fallback_run_id"}[kind]
        child = workers[parent[successor]]
        self.assertEqual((child["parent_run_id"], child["status"]), ("R", "running"))
        self.assertEqual(child["retry_count"], 1 if kind == "retry" else 0)

    def test_exits_are_on_disk_while_the_worktree_of_what_follows_blocks(self) -> None:
        for kind in self.KINDS:
            with self.subTest(kind=kind):
                self.seed(kind)
                self.clock += timedelta(seconds=60)
                began = self.now()

                def inspect() -> None:
                    state = self.assert_waiting(kind)
                    self.assertEqual(state["supervisor"]["last_heartbeat_at"], began)
                    self.assertEqual(state["supervisor"]["tick"]["last_completed_phase"], "reconcile")

                self.assertIsNone(self.tick_blocked_in(
                    "ensure_execution_workspace", inspect, result=self.workspace()))
                self.assert_launched(kind)

    def test_lease_keeps_what_follows_back_until_it_is_over(self) -> None:
        for kind in self.KINDS:
            with self.subTest(kind=kind):
                self.seed(kind)
                self.edit(self.take_lease)
                self.tick()
                self.assertEqual(self.workspace_calls, 0)
                state = self.assert_waiting(kind)
                self.assertEqual(state["maintenance"]["release_intake"]["marker"], "rollout")
                self.clock += timedelta(seconds=90)
                self.tick()
                self.assert_launched(kind)

    def test_lease_or_pause_written_while_the_worktree_blocks_stops_the_launch(self) -> None:
        for kind in self.KINDS:
            for hold in ("lease", "pause"):
                with self.subTest(kind=kind, hold=hold):
                    lane = self.seed(kind)

                    def land() -> None:
                        self.assert_waiting(kind)
                        self.edit(self.take_lease if hold == "lease" else lambda state: self.pause_lane(state, lane))

                    with patch.object(runtime, "prune_unmatched_provider_pauses", return_value=False):
                        self.assertIsNone(self.tick_blocked_in(
                            "ensure_execution_workspace", land, result=self.workspace()))
                    state = self.persisted()
                    if hold == "lease":
                        self.assertEqual(state["maintenance"]["release_intake"]["marker"], "rollout")
                    else:
                        self.assertEqual(state["provider_pauses"][lane]["kind"], "quota")
                    if (kind, hold) == ("fallback", "pause"):
                        self.assert_launched(kind)  # The inbox does not use the lane's provider.
                    else:
                        self.assert_waiting(kind)
                        self.assertFalse([run for run in state["workers"] if run not in ("W", "R")])

    def test_first_relaunch_does_not_let_the_next_one_past_a_new_lease(self) -> None:
        self.seed("retry")

        def second(state: dict[str, Any]) -> None:
            state["workers"]["R2"] = {**deepcopy(state["workers"]["R"]), "run_id": "R2", "task_id": "V",
                                      "queue_event_id": "G"}
            snapshot = state["workers"]["R2"]["request_snapshot"]
            snapshot["task_id"] = "V"
            snapshot["metadata"]["task"] = self.card("V", "Codex")
            state["queue"]["events"]["G"] = {"status": "started", "attempt_count": 1, "run_id": "R2"}

        board = json.loads((self.root / "ai-status.json").read_text())
        board["tasks"].append(self.card("V", "Codex"))
        (self.root / "ai-status.json").write_text(json.dumps(board))
        with (self.root / "events.jsonl").open("a") as queue:
            queue.write(json.dumps({"event_id": "G", "task_id": "V", "target_agent": "codex", "message": "go",
                                    "reason": "owned_in_progress_dispatch"}) + "\n")
        self.config["ready_dispatcher"]["max_tasks_per_agent"] = 9
        self.edit(second)
        deliver = self.deliver

        def deliver_then_lease(adapter: str, request: Any) -> DeliveryResult:
            result = deliver(adapter, request)
            self.edit(self.take_lease)
            return result

        self.deliver = deliver_then_lease
        self.tick()
        self.assertEqual((len(self.delivered), self.workspace_calls), (1, 1))
        state = self.persisted()
        self.assertEqual(sorted(state["workers"][run]["status"] for run in ("R", "R2")), ["retried", "retry_backoff"])
        self.assertIn("release_intake", state["maintenance"])

    def test_lease_written_while_a_dispatched_card_waits_for_its_worktree_defers_it(self) -> None:
        for lease in (False, True):
            with self.subTest(lease=lease):
                self.seed("retry")
                self.leave_only_the_card()
                self.assertIsNone(self.tick_blocked_in(
                    "ensure_execution_workspace",
                    lambda: self.edit(self.take_lease) if lease else None, result=self.workspace()))
                record, = self.persisted()["queue"]["events"].values()
                self.assertEqual(self.delivered, [] if lease else [("codex", "U")])
                self.assertEqual((record["status"], record.get("blocked_reason")),
                                 ("waiting_capacity", "resource_admission:release_intake") if lease
                                 else ("started", None))

    ADAPTERS = {"claude": "claude_cli", "codex": "codex", "gemini": "antigravity"}

    def queue_ordinary(self, lane: str, event: str) -> None:
        """One undelivered event for the lane: a card the dispatcher queued, or a job without a card."""
        self.seed("retry", lane)
        self.leave_only_the_card()
        if event == "card":
            with patch.object(runtime, "process_queue", return_value=False):
                self.tick()
        else:
            self.config["ready_dispatcher"]["enabled"] = False
            (self.root / "events.jsonl").write_text(json.dumps({
                "event_id": "N", "target_agent": lane, "message": "look around", "reason": "manual_wakeup"}) + "\n")
        self.assertEqual(self.delivered, [])

    def lift_pause(self, state: dict[str, Any]) -> None:
        state["provider_pauses"].clear()
        for record in state["queue"]["events"].values():
            record["next_retry_at"] = "2020-01-01T00:00:00Z"

    def test_pause_alone_holds_an_ordinary_event_until_it_is_lifted(self) -> None:
        for lane, adapter in self.ADAPTERS.items():
            for event, task_id in (("card", "U"), ("no card", None)):
                for step in ("sync_github_bus", "ensure_execution_workspace"):
                    with self.subTest(lane=lane, event=event, step=step):
                        self.queue_ordinary(lane, event)
                        self.assertIsNone(self.tick_blocked_in(
                            step, lambda: self.edit(lambda state: self.pause_lane(state, lane)),
                            result=self.workspace() if step == "ensure_execution_workspace" else False))
                        state = self.persisted()
                        self.assertIn(lane, state["provider_pauses"])
                        self.assertEqual((self.delivered, state["workers"]), ([], {}))
                        record, = state["queue"]["events"].values()
                        self.assertEqual((record["status"], record["blocked_reason"]),
                                         ("waiting_capacity", "resource_admission:provider_paused"))
                        if step == "sync_github_bus":
                            self.assertEqual(self.workspace_calls, 0)
                        self.edit(self.lift_pause)
                        self.tick()
                        self.tick()
                        self.assertEqual(self.delivered, [(adapter, task_id)])

    def test_inbox_lane_takes_an_ordinary_event_during_a_pause(self) -> None:
        for step in ("sync_github_bus", "ensure_execution_workspace"):
            with self.subTest(step=step):
                self.queue_ordinary("claude", "no card")
                self.config["agents"]["claude"]["adapter"] = "file_inbox"
                self.assertIsNone(self.tick_blocked_in(
                    step, lambda: self.edit(lambda state: self.pause_lane(state, "claude")),
                    result=self.workspace() if step == "ensure_execution_workspace" else False))
                self.assertEqual(self.delivered, [("file_inbox", None)])

    def test_failed_relaunch_settles_the_attempt_as_before(self) -> None:
        for kind in self.KINDS:
            with self.subTest(kind=kind):
                lane = self.seed(kind)
                self.delivery_error = "cli is gone"
                with patch.object(runtime, "prune_unmatched_provider_pauses", return_value=False):
                    self.tick()
                self.delivery_error = None
                state = self.persisted()
                self.assertEqual(state["workers"]["R"]["status"], "failed")
                self.assertNotIn("relaunch", state["workers"]["R"])
                self.assertEqual(lane in state["provider_pauses"], kind != "retry")

    def test_full_lane_settles_the_attempt_instead_of_waiting_for_itself(self) -> None:
        for kind, room in (("fallback", 1), ("fallback", 0), ("rotation", 0)):
            with self.subTest(kind=kind, room=room):
                lane = self.seed(kind)
                self.config["ready_dispatcher"]["max_tasks_per_agent"] = room
                with patch.object(runtime, "prune_unmatched_provider_pauses", return_value=False):
                    self.tick()
                state = self.persisted()
                self.assertEqual(state["workers"]["R"]["status"], "failed")
                self.assertNotIn("relaunch", state["workers"]["R"])
                self.assertIn(lane, state["provider_pauses"])
                self.assertEqual((self.delivered, self.workspace_calls), ([], 0))

    def test_resource_shortage_after_the_slow_steps_postpones_what_follows(self) -> None:
        for kind in self.KINDS:
            with self.subTest(kind=kind):
                self.seed(kind)

                def sample(_config: Any, state: dict[str, Any]) -> bool:
                    state.setdefault("resource_guard", {})["memory_pressure_some_avg10"] = 95.0
                    return True

                with patch.object(runtime, "maintain_disk_guard", sample):
                    self.tick()
                self.assertEqual(self.workspace_calls, 0)
                self.assert_waiting(kind)

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                       check=True, capture_output=True)

    def seed_approved(self) -> Path:
        """W has just exited; R stopped at an operation that is allowed now, in a worktree of its own."""
        self.seed("retry", "claude")
        self.git("init", "-q", "-b", "dev")
        self.git("commit", "-q", "--allow-empty", "-m", "base")
        workspace = self.root.resolve() / "worktree"
        self.git("worktree", "add", "-q", "-b", "claude/u", str(workspace))

        def suspend(state: dict[str, Any]) -> None:
            worker = state["workers"]["R"]
            worker.update(status="suspended_approval", session_id="s", mode="claude_cli", deferred_action="A",
                          workspace_root=str(workspace), task_branch="claude/u")
            worker.pop("next_retry_at")

        self.edit(suspend)
        self.decide("allow")
        self.resumed: list[str] = []

        def resume(_config: Any, worker: dict[str, Any], *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            self.resumed.append(self.persisted()["workers"]["R"]["delivery_phase"])
            worker.update(pid=self.live_pid, status="running", deferred_action=None)
            return {"pid": self.live_pid}

        self.patch("resume_claude_worker", resume)
        return workspace

    def decide(self, decision: str | None) -> None:
        stamp = self.now()
        entry = {"approval_id": "A", "worker_run_id": "R", "task_id": "U", "created_at": stamp}
        (self.root / "approvals.json").write_text(json.dumps(
            {"pending": [], "history": [{**entry, "decision": decision, "status": "resolved", "resolved_at": stamp}]}
            if decision else {"pending": [{**entry, "status": "pending"}], "history": []}))

    def tick_seen_from_git(self, change: Any = None) -> list[dict[str, Any]]:
        """Run one tick; returns the state file as it was at each `git rev-parse`, after `change` at the first."""
        seen: list[dict[str, Any]] = []
        run = subprocess.run

        def at_git(command: Any, *args: Any, **kwargs: Any) -> Any:
            if isinstance(command, list) and "rev-parse" in command:
                seen.append(self.persisted())
                if change is not None and len(seen) == 1:
                    change()
            return run(command, *args, **kwargs)

        with patch.object(subprocess, "run", at_git):
            self.tick()
        return seen

    def test_approved_session_resumes_once_the_exits_are_on_disk_also_under_a_lease(self) -> None:
        for lease in (False, True):
            with self.subTest(lease=lease):
                self.seed_approved()
                if lease:
                    self.edit(self.take_lease)
                self.clock += timedelta(seconds=30)
                began = self.now()
                seen = self.tick_seen_from_git()
                self.assertGreater(len(seen), 1)
                for state in seen:
                    self.assertNotIn(state["workers"]["W"]["status"], ACTIVE_WORKER_STATUSES)
                    self.assertEqual(state["supervisor"]["last_heartbeat_at"], began)
                    self.assertEqual(state["supervisor"]["tick"]["last_completed_phase"], "reconcile")
                self.assertEqual(self.resumed, ["delivering"])
                worker = self.persisted()["workers"]["R"]
                self.assertEqual((worker["status"], worker["last_approval_id"]), ("running", "A"))
                self.tick()
                self.assertEqual(len(self.resumed), 1)
                self.assertEqual((self.delivered, self.workspace_calls), ([], 0))

    def test_approved_session_waits_for_the_slow_steps_with_the_exits_on_disk(self) -> None:
        for step in self.SLOW_STEPS:
            with self.subTest(step=step):
                self.seed_approved()

                def inspect() -> None:
                    self.assert_approval_unused()
                    self.assertNotIn(self.persisted()["workers"]["W"]["status"], ACTIVE_WORKER_STATUSES)

                self.assertIsNone(self.tick_blocked_in(step, inspect))
                self.assertEqual(self.resumed, ["delivering"])
                self.assertEqual(self.persisted()["workers"]["R"]["status"], "running")

    def test_exit_and_approval_during_a_slow_step_are_settled_in_that_order(self) -> None:
        self.seed_approved()
        self.decide(None)
        process = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        self.edit(lambda state: state["workers"]["W"].update(pid=process.pid))
        self.edit_board(lambda tasks: tasks[0].update(status="in_progress"))

        def sync(*_args: Any) -> bool:
            self.assertEqual(self.persisted()["workers"]["W"]["status"], "running")
            self.edit_board(lambda tasks: tasks[0].update(status="review"))
            process.stdin.close()
            process.wait(30)
            self.decide("allow")
            return False

        with patch.object(runtime, "sync_github_bus", sync):
            seen = self.tick_seen_from_git()
        self.assertGreater(len(seen), 1)
        for state in seen:
            self.assertNotIn(state["workers"]["W"]["status"], ACTIVE_WORKER_STATUSES)
        self.assertEqual(self.resumed, ["delivering"])

    def test_approved_session_is_not_resumed_against_what_changed_while_git_was_asked(self) -> None:
        def replace_worktree() -> None:
            workspace.rename(self.root / "moved")
            workspace.mkdir()

        changes = {"worktree": replace_worktree, "denied": lambda: self.decide("deny"),
                   "asked again": lambda: self.decide(None),
                   "paused": lambda: self.edit(lambda state: self.pause_lane(state, "claude"))}
        for name, change in changes.items():
            with self.subTest(name):
                workspace = self.seed_approved()
                seen = self.tick_seen_from_git(change)
                self.assertNotIn(seen[0]["workers"]["W"]["status"], ACTIVE_WORKER_STATUSES)
                if name == "denied":
                    self.tick()  # The next poll ends it.
                state = self.persisted()
                self.assertEqual((self.resumed, self.delivered), ([], []))
                self.assertEqual(state["workers"]["R"]["status"], {
                    "worktree": "superseded", "denied": "failed"}.get(name, "suspended_approval"))
                if name in ("paused", "asked again"):
                    # The approval was not used up.
                    self.decide("allow")
                    self.edit(lambda state: state["provider_pauses"].clear())
                    self.tick()
                    self.tick()
                    self.assertEqual(self.resumed, ["delivering"])

    def hold(self, reason: str, seconds: int, **identity: str) -> None:
        """What provider-pause writes for the claude lane, or for the account it names."""
        self.edit(lambda state: runtime.pause_provider(
            state, "claude", reason, kind="quota", reset_seconds=seconds, identity=identity or None))

    def assert_held_until_lifted(self, work: str) -> None:
        """The pause on file keeps U or R waiting; without it, that goes on once."""
        state = self.persisted()
        self.assertEqual(len(state["provider_pauses"]), 1)
        if work == "event":
            self.assertEqual((self.delivered, state["workers"]), ([], {}))
            record, = state["queue"]["events"].values()
            self.assertEqual((record["status"], record["blocked_reason"]),
                             ("waiting_capacity", "resource_admission:provider_paused"))
        else:
            self.assert_approval_unused()
        self.edit(self.lift_pause)
        self.assert_goes_on_once(work)

    def assert_approval_unused(self) -> None:
        worker = self.persisted()["workers"]["R"]
        self.assertEqual((self.resumed, worker["status"], worker.get("last_approval_id")),
                         ([], "suspended_approval", None))

    def assert_goes_on_once(self, work: str) -> None:
        self.tick()
        self.tick()
        if work == "event":
            self.assertEqual(self.delivered, [("claude_cli", "U")])
        else:
            self.assertEqual((self.resumed, self.delivered), (["delivering"], []))
            self.assertEqual(self.persisted()["workers"]["R"]["last_approval_id"], "A")

    def seed_work(self, work: str) -> None:
        if work == "event":
            self.queue_ordinary("claude", "card")
        else:
            self.seed_approved()

    def test_pause_written_over_one_that_runs_out_keeps_the_lane_held(self) -> None:
        for work in ("event", "approval"):
            for old in (-1, None, 3600):
                for point in ("poll_workers", "expire_provider_pauses"):
                    with self.subTest(work=work, old=old, point=point):
                        self.seed_work(work)
                        if old is not None:
                            self.hold("old", old)
                        original, landed = getattr(runtime, point), []

                        def land(*args: Any, **kwargs: Any) -> Any:
                            # Before the first poll, or once the old one has been dropped in memory only.
                            result = original(*args, **kwargs) if point == "expire_provider_pauses" else None
                            if not landed:
                                landed.append(True)
                                self.hold("new", 86400)
                            return original(*args, **kwargs) if point == "poll_workers" else result

                        with patch.object(runtime, point, land):
                            self.tick()
                        self.assertEqual(self.persisted()["provider_pauses"]["claude"]["reason"], "new")
                        self.assert_held_until_lifted(work)

    def test_pause_that_runs_out_lets_the_work_go_on_once(self) -> None:
        for work in ("event", "approval"):
            with self.subTest(work=work):
                self.seed_work(work)
                self.hold("old", -1)
                self.assert_goes_on_once(work)
                self.assertEqual(self.persisted()["provider_pauses"], {})

    def test_pause_changed_on_file_and_in_memory(self) -> None:
        """An entry this tick only completed is still the one on file; a later pause is another one."""
        def pause(at: int, **extra: Any) -> dict[str, Any]:
            return {"kind": "quota", "paused_at": f"2026-01-01T00:00:0{at}Z", **extra}

        completed = pause(1, resume_at=5.0)
        cases = {
            "lifted": (completed, None, None),
            "paused again elsewhere": (completed, pause(2), pause(2)),
            "paused again here, lifted elsewhere": (pause(2), None, pause(2)),
            "paused again here, then elsewhere": (pause(2), pause(3), pause(3)),
            "paused again elsewhere, then here": (pause(3), pause(2), pause(3)),
            "dropped here": (None, pause(1), None),
            "dropped here, paused again elsewhere": (None, pause(2), pause(2)),
        }
        for name, (here, on_file, expected) in cases.items():
            with self.subTest(name):
                self.fresh_root()
                runtime_repo.save_runtime_state(self.config, {"provider_pauses": {"claude": pause(1)}})
                runner = SupervisorTickRunner(runtime.supervisor_tick_ports())
                state = runner._load(self.config)

                def put(registry: dict[str, Any], entry: dict[str, Any] | None) -> None:
                    registry.pop("claude")
                    if entry is not None:
                        registry["claude"] = deepcopy(entry)

                put(state["provider_pauses"], here)
                self.edit(lambda disk: put(disk["provider_pauses"], on_file))
                runner._adopt_external_updates(self.config, state)
                found = state["provider_pauses"].get("claude")
                self.assertEqual(found and {key: found[key] for key in expected or found}, expected)

    def report(self, fingerprint: str) -> dict[str, Any]:
        identity = {"fingerprint": fingerprint, "quota_pool": f"claude:{fingerprint}:default"}
        return {"generated_at": "2020-01-01T00:00:00Z",
                "providers": {"claude": {"auth_ready": True, "identity": identity}}}

    def test_account_pause_is_judged_by_the_refreshed_report(self) -> None:
        """The report on file is due for a refresh, which finds the lane on account B."""
        scopes = {"identity": lambda account: {"fingerprint": account},
                  "quota_pool": lambda account: {"fingerprint": account, "quota_pool": f"claude:{account}:default"}}
        for work in ("event", "approval"):
            for scope, identity in scopes.items():
                for cached, paused in (("A", "B"), ("B", "B"), ("A", "A"), ("B", "A")):
                    with self.subTest(work=work, scope=scope, cached=cached, paused=paused):
                        self.seed_work(work)
                        (self.root / "provider_capabilities.json").write_text(json.dumps(self.report(cached)))
                        self.hold("test", 86400, **identity(paused))
                        key, = self.persisted()["provider_pauses"]
                        seen: list[Any] = []

                        def refresh(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
                            seen.append((set(self.persisted()["provider_pauses"]), list(self.delivered),
                                         work == "approval" and list(self.resumed)))
                            return self.report("B")

                        with patch.object(runtime, "build_provider_capabilities", refresh):
                            self.tick()
                            # Whatever the old report says, nothing is dropped or started before the new one.
                            self.assertEqual(seen[0], ({key}, [], work == "approval" and []))
                            if paused == "B":
                                self.assert_held_until_lifted(work)
                            else:
                                self.assertEqual(self.persisted()["provider_pauses"], {})
                                self.assert_goes_on_once(work)

    def test_approval_waits_for_the_resources_sampled_in_this_tick(self) -> None:
        for lease in (False, True):
            with self.subTest(lease=lease):
                self.seed_approved()
                if lease:
                    self.edit(self.take_lease)
                pressure = 95.0

                def sample(_config: Any, state: dict[str, Any]) -> bool:
                    state.setdefault("resource_guard", {})["memory_pressure_some_avg10"] = pressure
                    return True

                with patch.object(runtime, "maintain_disk_guard", sample):
                    self.tick()
                    self.assert_approval_unused()
                    self.assertNotIn(self.persisted()["workers"]["W"]["status"], ACTIVE_WORKER_STATUSES)
                    self.tick()
                    self.assert_approval_unused()
                    pressure = 0.0
                    self.assert_goes_on_once("approval")

    def seed_reassignment(self, retry_count: int, role: str = "owner") -> None:
        """W has just exited, and so has R, whose card U can go from Claude to Codex. The report on file is an hour old."""
        self.seed("fallback", "claude")
        self.config["chair_review"] = {"enabled": False}
        self.config["worker_retry"]["fallback_mode"] = "none"
        self.config["ready_dispatcher"].update(owned_statuses=["in_progress"], review_statuses=["review"])
        self.config["worker_reassignment"] = {
            "enabled": True, "after_attempts": 2, "owner_fallbacks": {"Claude": ["Codex"]},
            "reviewer_fallbacks": {"Claude": ["Codex"]}, "eligible_statuses": ["in_progress", "review"]}
        self.edit_board(lambda tasks: tasks[1].update(
            {"reviewer": "Gemini"} if role == "owner" else {"status": "review", "owner": "Gemini", "reviewer": "Claude"}))

        def change(state: dict[str, Any]) -> None:
            state["workers"]["R"]["retry_count"] = retry_count
            if role == "reviewer":
                state["workers"]["R"]["request_snapshot"]["reason"] = "review_ready_dispatch"

        self.edit(change)
        self.write_report(3600)
        self.reassigned: list[tuple[str, str]] = []

        def persist(_config: Any, **card: Any) -> bool:
            self.reassigned.append((card["new_owner"], card["new_reviewer"]))
            self.edit_board(lambda tasks: tasks[1].update(owner=card["new_owner"], reviewer=card["new_reviewer"]))
            return True

        patcher = patch.object(runtime, "persist_task_reassignment", persist)
        patcher.start()
        self.addCleanup(patcher.stop)

    def codex_report(self, ready: bool) -> dict[str, Any]:
        return {"providers": {"codex": {"auth_ready": ready}}, "generated_at": self.now()}

    def assert_exits_on_disk_undecided(self) -> None:
        state = self.persisted()
        self.assertEqual(state["workers"].get("W", {"status": "completed"})["status"], "completed")
        self.assertEqual(state["workers"]["R"]["status"], "retry_backoff")
        self.assertEqual(state["workers"]["R"]["relaunch"]["kind"], "undecided")
        self.assertEqual(state["provider_pauses"], {})
        self.assertEqual(state["supervisor"]["tick"]["last_completed_phase"], "reconcile")
        self.assertEqual(self.reassigned, [])

    def test_card_of_a_failed_attempt_moves_by_the_refreshed_report(self) -> None:
        for role, moved in (("owner", ("Codex", "Gemini")), ("reviewer", ("Gemini", "Codex"))):
            for retry_count in (0, 1):
                for ready in (True, False):
                    for lease in (False, True):
                        with self.subTest(role=role, retry_count=retry_count, ready=ready, lease=lease):
                            self.seed_reassignment(retry_count, role)
                            if lease:
                                self.edit(self.take_lease)
                            self.assertIsNone(self.tick_blocked_in(
                                "build_provider_capabilities", self.assert_exits_on_disk_undecided,
                                result=self.codex_report(ready)))
                            self.assertEqual(self.reassigned, [moved] if ready else [])
                            worker = self.persisted()["workers"]["R"]
                            self.assertEqual(worker["status"], "reassigned" if ready else "failed")
                            self.assertNotIn("relaunch", worker)
                            self.tick()
                            self.assertEqual(len(self.reassigned), int(ready))
                            self.assertEqual(self.delivered, [])

    def test_retry_below_the_threshold_is_scheduled_once_without_a_report(self) -> None:
        self.seed_reassignment(0)
        self.config["worker_retry"].update(max_attempts=5, backoff_schedule_seconds=[600])

        def scheduled() -> None:
            worker = self.persisted()["workers"]["R"]
            self.assertEqual((worker["status"], worker["retry_count"], self.reassigned), ("retry_backoff", 1, []))
            self.assertNotIn("relaunch", worker)

        self.assertIsNone(self.tick_blocked_in(
            "build_provider_capabilities", scheduled, result=self.codex_report(True)))
        scheduled()

    def test_retry_at_the_threshold_is_scheduled_only_if_no_lane_can_take_the_card(self) -> None:
        for ready in (True, False):
            with self.subTest(ready=ready):
                self.seed_reassignment(1)
                self.config["worker_retry"].update(max_attempts=5, backoff_schedule_seconds=[600])
                self.assertIsNone(self.tick_blocked_in(
                    "build_provider_capabilities", self.assert_exits_on_disk_undecided,
                    result=self.codex_report(ready)))
                worker = self.persisted()["workers"]["R"]
                self.assertEqual((worker["status"], worker["retry_count"]),
                                 ("reassigned", 1) if ready else ("retry_backoff", 2))
                self.assertNotIn("relaunch", worker)
                self.assertEqual(len(self.reassigned), int(ready))

    def test_exit_without_a_known_failure_moves_its_card_by_the_refreshed_report(self) -> None:
        for ready in (True, False):
            with self.subTest(ready=ready):
                self.seed_reassignment(0)
                with patch.object(runtime, "detect_worker_failure_signal", return_value=None):
                    self.assertIsNone(self.tick_blocked_in(
                        "build_provider_capabilities", self.assert_exits_on_disk_undecided,
                        result=self.codex_report(ready)))
                self.assertEqual(self.reassigned, [("Codex", "Gemini")] if ready else [])
                self.assertEqual(self.persisted()["workers"]["R"]["status"], "reassigned" if ready else "failed")

    def test_live_failure_is_acted_on_after_the_refresh(self) -> None:
        for ready in (True, False):
            with self.subTest(ready=ready):
                self.seed_reassignment(1)
                process = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"],
                                           stdin=subprocess.PIPE)
                self.addCleanup(process.wait, 30)
                self.addCleanup(process.stdin.close)
                self.edit(lambda state: state["workers"]["R"].update(pid=process.pid))

                def inspect() -> None:
                    state = self.persisted()
                    self.assertEqual((state["workers"]["W"]["status"], state["workers"]["R"]["status"]),
                                     ("completed", "running"))
                    self.assertIsNone(process.poll())
                    self.assertEqual(self.reassigned, [])

                self.assertIsNone(self.tick_blocked_in(
                    "build_provider_capabilities", inspect, result=self.codex_report(ready)))
                self.assertIsNotNone(process.wait(30))
                self.assertEqual(self.reassigned, [("Codex", "Gemini")] if ready else [])
                self.assertEqual(self.persisted()["workers"]["R"]["status"], "reassigned" if ready else "failed")

    def test_failed_refresh_keeps_the_exit_and_the_next_tick_decides_once(self) -> None:
        self.seed_reassignment(1)
        for _ in range(2):
            error = self.tick_blocked_in("build_provider_capabilities", self.assert_exits_on_disk_undecided,
                                         error=RuntimeError("cli broke"))
            self.assertEqual(str(error), "cli broke")
            self.assert_exits_on_disk_undecided()
        self.assertIsNone(self.tick_blocked_in(
            "build_provider_capabilities", self.assert_exits_on_disk_undecided, result=self.codex_report(True)))
        self.assertEqual(self.persisted()["workers"]["R"]["status"], "reassigned")
        self.tick()
        self.assertEqual(self.reassigned, [("Codex", "Gemini")])

    def test_outcome_reported_during_the_refresh_settles_an_undecided_exit(self) -> None:
        self.seed_reassignment(0)

        def report_outcome() -> None:
            self.assert_exits_on_disk_undecided()
            self.edit_board(lambda tasks: tasks[1].update(status="review", worker_outcomes={"R": {
                "outcome": "advanced", "command": "handoff", "agent": "Claude", "role": "owner", "at": self.now()}}))

        with patch.object(runtime, "detect_worker_failure_signal", return_value=None):
            self.assertIsNone(self.tick_blocked_in(
                "build_provider_capabilities", report_outcome, result=self.codex_report(True)))
        self.assertEqual((self.persisted()["workers"]["R"]["status"], self.reassigned), ("completed", []))

    def leave_rejection_in_log(self) -> None:
        """From here on the real detector reads the log of R, which ends in a rejection by its provider."""
        self.patch("detect_worker_failure_signal", self.detect)
        log = self.root / "R.log"
        log.write_text(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}) + "\n")

        def change(state: dict[str, Any]) -> None:
            parent = state["workers"]["R"]
            parent["log_path"] = str(log)
            parent["request_snapshot"]["metadata"].update(
                dispatch_agent=parent["agent_id"].capitalize(),
                dispatch_role="reviewer" if parent["request_snapshot"]["reason"] == "review_ready_dispatch" else "owner")

        self.edit(change)
        self.assertIsNotNone(self.detect(self.persisted()["workers"]["R"]))

    ENDINGS = {"progress": ("progress", "in_progress"), "handoff": ("advanced", "review"),
               "blocker": ("blocked", "blocked"), "approve": ("advanced", "integrating"),
               "reopen": ("advanced", "in_progress")}

    def report_end(self, command: str, *, run_id: str = "R", **fields: Any) -> None:
        """What the status command puts on the board when R ends with ``command``."""
        parent = self.persisted()["workers"]["R"]
        metadata = parent["request_snapshot"]["metadata"]
        outcome, status = self.ENDINGS[command]
        receipt = {"outcome": outcome, "command": command, "agent": metadata["dispatch_agent"],
                   "role": metadata["dispatch_role"], "summary": "that is all", "at": self.now(),
                   **({"final": True} if command in ("progress", "reopen") else {}), **fields}
        if command == "progress" and metadata["dispatch_role"] == "reviewer":
            status = "review"

        def change(tasks: list[dict[str, Any]]) -> None:
            tasks[1].update(status=status, worker_outcomes={run_id: receipt})
            if command == "handoff":
                tasks[1].update(candidate_sha="a" * 40, candidate_generation="next")

        self.edit_board(change)

    def assert_ended_once(self, command: str) -> None:
        """The outcome of R was taken as reported, nothing followed it, and later ticks leave it at that."""
        first = self.persisted()
        settled = first["workers"]["R"]
        self.assertEqual((settled["status"], settled["terminal_outcome"]),
                         ("completed", self.ENDINGS[command][0]), settled.get("last_error"))
        self.assertEqual("redispatch_after" in settled, command == "progress")
        self.assertNotIn("relaunch", settled)
        for _ in range(2):
            state = self.persisted()
            # Once settled, its record may be tidied away with its event.
            self.assertEqual(state["workers"].get("R", settled), settled)
            self.assertEqual({run for run in state["workers"] if run not in ("W", "R")}, set())
            self.assertEqual(state["queue"]["events"].get("F", {"status": "completed"})["status"], "completed")
            self.assertEqual(state["provider_pauses"], first["provider_pauses"])
            self.assertEqual((self.delivered, getattr(self, "reassigned", [])), ([], []))
            log = [json.loads(line) for line in (self.root / "activity.jsonl").read_text().splitlines()]
            self.assertEqual([entry["type"] for entry in log if entry.get("worker_run_id") == "R"
                              and entry["type"] == "worker_completed"], ["worker_completed"])
            self.tick()

    def test_end_reported_during_the_refresh_outranks_the_rejection_in_the_log(self) -> None:
        for role, commands in (("owner", ("progress", "handoff", "blocker")),
                               ("reviewer", ("progress", "approve", "reopen", "blocker"))):
            for command in commands:
                for retry_count in (0, 1):
                    for lease in (False, True):
                        with self.subTest(role=role, command=command, retry_count=retry_count, lease=lease):
                            self.seed_reassignment(retry_count, role)
                            self.leave_rejection_in_log()

                            def land() -> None:
                                self.assert_exits_on_disk_undecided()
                                self.report_end(command)
                                if lease:
                                    self.edit(self.take_lease)

                            self.assertIsNone(self.tick_blocked_in(
                                "build_provider_capabilities", land, result=self.codex_report(True)))
                            self.assertEqual(self.persisted()["provider_pauses"], {})
                            self.assert_ended_once(command)

    def test_end_reported_before_the_tick_is_settled_ahead_of_the_refresh(self) -> None:
        for name in ("R", "lease-R"):  # A report can come before the launch, and its run id, is on file.
            with self.subTest(name=name):
                self.seed_reassignment(1)
                self.leave_rejection_in_log()
                self.report_end("progress", run_id=name)
                self.assertIsNone(self.tick_blocked_in(
                    "build_provider_capabilities",
                    lambda: self.assertEqual(self.persisted()["workers"]["R"]["status"], "completed"),
                    result=self.codex_report(True)))
                self.assert_ended_once("progress")

    def test_end_reported_during_a_slow_step_leaves_nothing_to_follow(self) -> None:
        for kind in self.KINDS:
            for lane in ("codex", "claude") if kind != "rotation" else ("gemini",):
                for step in ("build_provider_capabilities", "ensure_execution_workspace"):
                    for command in ("progress", "handoff", "blocker"):
                        with self.subTest(kind=kind, lane=lane, step=step, command=command):
                            self.seed(kind, lane)
                            self.leave_rejection_in_log()

                            def land() -> None:
                                self.assert_waiting(kind)
                                self.report_end(command)

                            self.write_report(3600)
                            self.assertIsNone(self.tick_blocked_in(
                                step, land, result=self.workspace() if step == "ensure_execution_workspace"
                                else {"providers": {}, "generated_at": self.now()}))
                            self.assert_ended_once(command)

    # Each is on the board while R waits, and none is the end of R.
    NOT_THE_END: dict[str, dict[str, Any] | None] = {
        "none": None, "not final": {"final": False}, "other run": {"run_id": "R0"},
        "other lease": {"lease_id": "lease-other"}, "other agent": {"agent": "Pi"}, "other role": {"role": "reviewer"}}

    def report_something_else(self, fields: dict[str, Any] | None) -> None:
        if fields is not None:
            self.report_end("progress", **fields)
        state = self.persisted()
        board = json.loads((self.root / "ai-status.json").read_text())
        self.assertIsNone(runtime_repo.delivery_receipt("R", state["workers"]["R"], board["tasks"][1]))

    def test_other_receipts_do_not_keep_the_card_from_the_next_lane(self) -> None:
        for name, fields in self.NOT_THE_END.items():
            for retry_count in (0, 1):
                for ready in (True, False):
                    with self.subTest(receipt=name, retry_count=retry_count, ready=ready):
                        self.seed_reassignment(retry_count)
                        self.leave_rejection_in_log()
                        self.assertIsNone(self.tick_blocked_in(
                            "build_provider_capabilities", lambda: self.report_something_else(fields),
                            result=self.codex_report(ready)))
                        self.assertEqual(self.persisted()["workers"]["R"]["status"], "reassigned" if ready else "failed")
                        self.tick()
                        self.assertEqual(self.reassigned, [("Codex", "Gemini")] if ready else [])

    def test_exit_without_a_failure_is_settled_only_by_a_report_of_its_own(self) -> None:
        for name, fields in self.NOT_THE_END.items():
            with self.subTest(receipt=name):
                self.seed_reassignment(0)
                self.leave_rejection_in_log()
                (self.root / "R.log").write_text("")
                self.assertIsNone(self.tick_blocked_in(
                    "build_provider_capabilities", lambda: self.report_something_else(fields),
                    result=self.codex_report(True)))
                worker = self.persisted()["workers"]["R"]
                if name == "not final":
                    # Nothing went wrong, so where it got to is its outcome, with the usual wait.
                    self.assertEqual((worker["status"], worker["terminal_outcome"]), ("completed", "progress"))
                    self.assertIn("redispatch_after", worker)
                    self.assertEqual(self.reassigned, [])
                else:
                    self.assertEqual((worker["status"], self.reassigned), ("reassigned", [("Codex", "Gemini")]))

    def test_other_receipts_do_not_keep_back_what_follows(self) -> None:
        for kind in self.KINDS:
            for step in ("build_provider_capabilities", "ensure_execution_workspace"):
                for name, fields in self.NOT_THE_END.items():
                    with self.subTest(kind=kind, step=step, receipt=name):
                        self.seed(kind)
                        self.leave_rejection_in_log()

                        def land() -> None:
                            self.assert_waiting(kind)
                            self.report_something_else(fields)

                        self.write_report(3600)
                        self.assertIsNone(self.tick_blocked_in(
                            step, land, result=self.workspace() if step == "ensure_execution_workspace"
                            else {"providers": {}, "generated_at": self.now()}))
                        self.assert_launched(kind)
                        self.tick()
                        self.assertEqual(len(self.delivered), 1)

    def test_end_reported_under_a_lease_is_settled_and_the_rest_waits_for_its_expiry(self) -> None:
        for kind in self.KINDS:
            for step in ("build_provider_capabilities", "ensure_execution_workspace"):
                for ended in (True, False):
                    with self.subTest(kind=kind, step=step, ended=ended):
                        self.seed(kind)
                        self.leave_rejection_in_log()

                        def land() -> None:
                            self.assert_waiting(kind)
                            self.edit(self.take_lease)
                            if ended:
                                self.report_end("progress")

                        self.write_report(3600)
                        self.assertIsNone(self.tick_blocked_in(
                            step, land, result=(self.root, "task/u", "dev", "existing_worktree")
                            if step == "ensure_execution_workspace" else {"providers": {}, "generated_at": self.now()}))
                        self.assertEqual((self.workspace_calls, self.delivered), (0, []))
                        if ended:
                            self.assertEqual(self.persisted()["workers"]["R"]["status"], "completed")
                        else:
                            self.assert_waiting(kind)
                        self.assertIn("release_intake", self.persisted()["maintenance"])
                        self.clock += timedelta(seconds=90)
                        if ended:
                            self.assert_ended_once("progress")
                        else:
                            self.edit(lambda state: state["workers"]["R"].update(next_retry_at="2020-01-01T00:00:00Z"))
                            self.tick()
                            self.tick()
                            self.assert_launched(kind)

    def test_card_whose_attempt_reported_progress_is_dispatched_once_after_its_wait(self) -> None:
        for kind in self.KINDS:
            with self.subTest(kind=kind):
                lane = self.seed(kind)
                self.leave_rejection_in_log()
                self.edit_board(lambda tasks: tasks[0].update(status="done"))
                self.assertIsNone(self.tick_blocked_in(
                    "ensure_execution_workspace", lambda: self.report_end("progress"), result=self.workspace()))
                self.config["ready_dispatcher"].update(enabled=True, owned_statuses=["in_progress"])
                self.assert_ended_once("progress")

                def wait_is_over(state: dict[str, Any]) -> None:
                    state["workers"]["R"]["redispatch_after"] = "2020-01-01T00:00:00Z"
                    state["provider_pauses"].clear()  # The first poll holds the lane of a fallback for a while.

                self.edit(wait_is_over)
                for _ in range(3):
                    self.tick()
                self.assertEqual(self.delivered, [(self.ADAPTERS[lane], "U")])

    def test_live_attempt_that_reported_its_end_is_not_taken_for_a_failed_one(self) -> None:
        for ended in (True, False):
            with self.subTest(ended=ended):
                self.seed_reassignment(1)
                self.leave_rejection_in_log()
                process = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"],
                                           stdin=subprocess.PIPE)
                self.addCleanup(process.wait, 30)
                self.addCleanup(process.stdin.close)
                self.edit(lambda state: state["workers"]["R"].update(pid=process.pid))
                self.assertIsNone(self.tick_blocked_in(
                    "build_provider_capabilities", lambda: self.report_end("progress") if ended else None,
                    result=self.codex_report(True)))
                if ended:
                    # It is only on its way out; the tick after its exit settles it.
                    self.assertIsNone(process.poll())
                    self.assertEqual((self.persisted()["workers"]["R"]["status"], self.reassigned), ("running", []))
                    process.kill()
                    process.wait(30)
                    self.tick()
                    self.assert_ended_once("progress")
                else:
                    self.assertIsNotNone(process.wait(30))
                    self.assertEqual(self.reassigned, [("Codex", "Gemini")])

    def test_stalled_attempt_that_reported_its_end_is_settled_with_it(self) -> None:
        for ended in (True, False):
            with self.subTest(ended=ended):
                self.seed_reassignment(1)
                self.leave_rejection_in_log()
                (self.root / "R.log").unlink()  # New output would mean that it goes on.
                process = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"],
                                           stdin=subprocess.PIPE)
                self.addCleanup(process.wait, 30)
                self.addCleanup(process.stdin.close)
                self.edit(lambda state: state["workers"]["R"].update(
                    pid=process.pid, status="stalled", last_event_at="2020-01-01T00:00:00Z"))
                if ended:
                    self.report_end("progress")
                with patch.object(runtime, "observe_worker_process_activity", return_value=(False, False)):
                    self.assertIsNone(self.tick_blocked_in(
                        "build_provider_capabilities", lambda: None, result=self.codex_report(True)))
                self.assertIsNotNone(process.wait(30))
                if ended:
                    self.assert_ended_once("progress")
                else:
                    self.assertEqual(self.reassigned, [("Codex", "Gemini")])

    def test_pause_written_during_the_refresh_keeps_the_card_from_that_lane(self) -> None:
        self.seed_reassignment(1)
        with patch.object(runtime, "prune_unmatched_provider_pauses", return_value=False):
            self.assertIsNone(self.tick_blocked_in(
                "build_provider_capabilities", lambda: self.edit(self.pause_lane), result=self.codex_report(True)))
        self.assertEqual((self.persisted()["workers"]["R"]["status"], self.reassigned), ("failed", []))

    def test_card_moved_by_the_second_poll_is_dispatched_in_the_same_tick(self) -> None:
        self.seed_reassignment(1)
        self.config["ready_dispatcher"]["enabled"] = True
        self.edit_board(lambda tasks: tasks[0].update(status="done"))
        self.assertIsNone(self.tick_blocked_in(
            "build_provider_capabilities", self.assert_exits_on_disk_undecided, result=self.codex_report(True)))
        self.assertEqual((self.reassigned, self.delivered), ([("Codex", "Gemini")], [("codex", "U")]))
        self.tick()
        self.assertEqual(len(self.delivered), 1)

    def seed_inbox_fallback(self) -> None:
        """U was handed out through the inbox while claude could not sign in; nobody has reported its end."""
        runtime._FALLBACK_REAP_COUNTS.clear()
        self.addCleanup(runtime._FALLBACK_REAP_COUNTS.clear)
        self.queue_ordinary("claude", "card")
        self.config["agents"]["claude"]["adapter"] = "file_inbox"
        self.config["ready_dispatcher"].update(
            owned_statuses=["in_progress"], active_worker_statuses=["running", "manual_pending"])
        self.deliver = lambda _name, request: FileInboxAdapter(
            config=self.config, provider_capabilities={}).deliver(request)
        self.tick()
        worker, = self.persisted()["workers"].values()
        self.assertEqual((worker["status"], worker["mode"]), ("manual_pending", "file_inbox"))
        self.config["agents"]["claude"]["adapter"] = "claude_cli"
        self.deliver = lambda *_args: self.fail("The card was handed out again.")

    def test_inbox_lane_is_freed_only_when_the_refreshed_report_shows_the_sign_in(self) -> None:
        def report(ready: bool) -> dict[str, Any]:
            return {"generated_at": "2020-01-01T00:00:00Z", "providers": {"claude": {
                "auth_ready": ready, "local_cli_worker_supported": True}}}

        for cached in (True, False):
            for ready in (True, False):
                with self.subTest(cached=cached, ready=ready):
                    self.seed_inbox_fallback()
                    (self.root / "provider_capabilities.json").write_text(json.dumps(report(cached)))
                    held = self.persisted()

                    def inspect() -> None:
                        state = self.persisted()
                        self.assertEqual(set(state["workers"]), set(held["workers"]))
                        self.assertEqual(set(state["queue"]["events"]), set(held["queue"]["events"]))
                        self.assertEqual(runtime._FALLBACK_REAP_COUNTS, {})

                    self.assertIsNone(self.tick_blocked_in(
                        "build_provider_capabilities", inspect, result=report(ready)))
                    if not ready:
                        inspect()
                        continue
                    for _ in range(2):
                        state = self.persisted()
                        self.assertEqual((state["workers"], state["queue"]["events"]), ({}, {}))
                        self.assertEqual(runtime._FALLBACK_REAP_COUNTS, {"U": 1})
                        # The payload may have been read, so the card waits for its outcome.
                        run_id, = held["workers"]
                        self.assertIn(run_id, json.dumps(state["maintenance"]))
                        with patch.object(runtime, "build_provider_capabilities", return_value=report(True)):
                            self.tick()

    def test_chair_decision_waits_for_the_refreshed_report(self) -> None:
        self.tick()
        packet = self.root / "chair.json"
        packet.write_text("{}")
        self.edit(lambda state: state.setdefault("chair_review", {}).update(active_review={
            "agent": "Codex", "agent_id": "codex", "reason": "reassignment_triage", "queue_event_id": "C",
            "markdown_path": str(packet), "json_path": str(packet)}))
        reports: list[Any] = []

        def apply(_config: Any, _state: Any, _payload: Any, report: Any) -> bool:
            reports.append(report)
            return False

        fresh = self.codex_report(False)
        self.write_report(3600)
        with patch.object(runtime, "validate_chair_review_payload", return_value=None), \
                patch.object(runtime, "validate_chair_review_context", return_value=None), \
                patch.object(runtime, "apply_chair_reassignment_actions", apply), \
                patch.object(runtime, "apply_chair_task_actions", apply):
            self.assertIsNone(self.tick_blocked_in(
                "build_provider_capabilities", lambda: self.assertEqual(reports, []), result=fresh))
            self.tick()
        self.assertEqual(reports, [fresh, fresh])
        self.assertIsNone(self.persisted()["chair_review"]["active_review"])



if __name__ == "__main__":
    unittest.main()
