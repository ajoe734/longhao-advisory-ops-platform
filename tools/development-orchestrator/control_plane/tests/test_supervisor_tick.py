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
from unittest.mock import patch
from typing import Any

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
        # One read of the cached report for polling, one that may refresh it for dispatch.
        self.assertEqual(calls.count("load_provider_report"), 2)
        self.assertEqual(calls.count("poll_workers"), 2)
        self.assertEqual(calls.count("save_runtime_state"), 2)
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
            for action in ("scan", "planning_baton", "queue_chair",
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
        for action in ("scan", "dispatch_ready", "process_queue"):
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


class SlowHousekeepingTests(unittest.TestCase):
    """The state file, read while a slow step is still blocked, through the real entry point."""

    SLOW_STEPS = ("provider_capabilities", "cleanup_inactive_worker_worktrees",
                  "sync_github_bus", "maintain_disk_guard")

    def setUp(self) -> None:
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
        for name in self.SLOW_STEPS:
            target = "build_provider_capabilities" if name == "provider_capabilities" else name
            result = {"providers": {}} if name == "provider_capabilities" else False
            self.patch(target, lambda *_a, _result=result, **_k: _result)
        self.patch("utc_now", self.now)
        self.patch("save_runtime_state", self.save)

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
        state = self.persisted()
        change(state)
        runtime_repo.save_runtime_state(self.config, state)

    def take_lease(self, state: dict[str, Any]) -> None:
        issued = int(self.clock.timestamp())
        live = state["supervisor"]
        state["maintenance"]["release_intake"] = {
            "pid": live["pid"], "started_at": live["started_at"], "marker": "rollout",
            "issued": issued, "expires": issued + 60, "deadline": issued + 120}

    def seed_exited_worker(self, run_id: str) -> None:
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait(timeout=30)
        event = {"event_id": "E", "task_id": "T", "target_agent": "codex", "message": "work"}
        (self.root / "events.jsonl").write_text(json.dumps(event) + "\n")
        stamp = self.now()
        runtime_repo.save_runtime_state(self.config, {
            "initialized_at": stamp,
            "queue": {"events": {"E": {"status": "started", "attempt_count": 1}}},
            "workers": {run_id: {"run_id": run_id, "task_id": "T", "agent_id": "codex",
                              "provider": "codex", "status": "running", "pid": process.pid,
                              "queue_event_id": "E", "last_event_at": stamp}},
            "supervisor": {"pid": runtime.os.getpid(), "started_at": stamp,
                           "last_heartbeat_at": stamp, "lifecycle": "running"},
        })

    def tick(self, *, watch: bool = True) -> None:
        runtime.run_once(self.config, watch=watch, quiet=True, manage_pid_file=False)

    def tick_blocked_in(self, step: str, inspect: Any, *, watch: bool = True,
                        error: Exception | None = None) -> BaseException | None:
        """Run one tick, call inspect() while `step` is blocked, then let it return."""
        entered, release = threading.Event(), threading.Event()
        raised: list[BaseException] = []

        def block(*_args: Any, **_kwargs: Any) -> Any:
            entered.set()
            release.wait(30)
            if error:
                raise error
            return {"providers": {}} if step == "provider_capabilities" else False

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

    def test_heartbeat_and_exit_are_on_disk_before_any_slow_step_returns(self) -> None:
        for step in self.SLOW_STEPS:
            for watch in (True, False):
                with self.subTest(step=step, watch=watch):
                    self.write_report()
                    run_id = f"{step}-{watch}"
                    self.seed_exited_worker(run_id)
                    self.clock += timedelta(seconds=60)
                    began = self.now()

                    def inspect() -> None:
                        state = self.persisted()
                        self.assertEqual(state["supervisor"]["last_heartbeat_at"], began)
                        self.assertNotEqual(state["workers"][run_id]["status"], "running")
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
        # The scan writes once more through watch_events.
        self.assertEqual(self.saves, 2)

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

    def take_lease_and_pause(self, state: dict[str, Any]) -> None:
        self.take_lease(state)
        state["provider_pauses"]["codex"] = {
            "kind": "quota", "schema": 3, "scope": "lane", "lane_id": "codex",
            "resume_at": self.clock.timestamp() + 86400}

    def assert_lease_and_pause_hold(self, dispatch: Any, deliver: Any) -> None:
        dispatch.assert_not_called()
        deliver.assert_not_called()
        state = self.persisted()
        self.assertEqual(state["maintenance"]["release_intake"]["marker"], "rollout")
        self.assertIn("codex", state["provider_pauses"])
        self.assertEqual(state["supervisor"]["tick"]["completed_at"], self.now())
        self.assertEqual(sorted(self.root.glob(".tick-*")), [])

    def test_lease_and_pause_written_while_the_tick_is_saving_stop_dispatch(self) -> None:
        """Another writer lands at each point of one save: before, between and after its writes."""
        write_json, write_digest = runtime_repo.write_json_if_changed, runtime_repo.write_state_digest

        def slow_sync(*_args: Any) -> bool:
            self.clock += timedelta(seconds=10)
            return False

        for point in ("before_state", "after_state", "after_digest"):
            with self.subTest(point=point):
                (self.root / "state.json").unlink(missing_ok=True)
                self.tick()
                self.clock += timedelta(seconds=10)
                landed: list[str] = []

                def land(state: dict[str, Any], at: str) -> None:
                    tick = (state.get("supervisor") or {}).get("tick") or {}
                    if (at == point and not landed
                            and tick.get("last_completed_phase") == "github_sync"):
                        landed.append(at)
                        self.edit(self.take_lease_and_pause)

                def state_write(path: Path, payload: Any) -> bool:
                    if path.name == "state.json":
                        land(payload, "before_state")
                    return write_json(path, payload)

                def digest_write(config: dict[str, Any], state: dict[str, Any]) -> None:
                    land(state, "after_state")
                    write_digest(config, state)
                    land(state, "after_digest")

                with patch.object(runtime, "sync_github_bus", slow_sync), \
                        patch.object(runtime_repo, "write_json_if_changed", state_write), \
                        patch.object(runtime_repo, "write_state_digest", digest_write), \
                        patch.object(runtime, "prune_unmatched_provider_pauses", return_value=False), \
                        patch.object(runtime, "dispatch_ready_tasks", return_value=False) as dispatch, \
                        patch.object(runtime, "process_queue", return_value=False) as deliver:
                    self.tick()
                self.assertEqual(landed, [point])
                self.assert_lease_and_pause_hold(dispatch, deliver)

    def test_lease_written_right_after_a_save_is_not_taken_for_our_own(self) -> None:
        self.tick()
        self.clock += timedelta(seconds=10)
        replace_file, landed = Path.replace, []

        def slow_sync(*_args: Any) -> bool:
            self.clock += timedelta(seconds=10)
            return False

        def move(source: Path, target: Path) -> Path:
            moved = replace_file(source, target)
            if (not landed and Path(target) == self.root / "state.json"
                    and self.persisted()["supervisor"]["tick"].get("last_completed_phase")
                    == "github_sync"):
                landed.append(True)
                self.edit(self.take_lease_and_pause)
            return moved

        with patch.object(runtime, "sync_github_bus", slow_sync), \
                patch.object(Path, "replace", move), \
                patch.object(runtime, "prune_unmatched_provider_pauses", return_value=False), \
                patch.object(runtime, "dispatch_ready_tasks", return_value=False) as dispatch, \
                patch.object(runtime, "process_queue", return_value=False) as deliver:
            self.tick()
        self.assertEqual(landed, [True])
        self.assert_lease_and_pause_hold(dispatch, deliver)

    def test_lease_written_during_the_scan_survives_its_save(self) -> None:
        self.tick()
        scan = runtime.run_scan

        def interrupted(*args: Any, **kwargs: Any) -> bool:
            self.edit(self.take_lease_and_pause)
            return scan(*args, **kwargs)

        with patch.object(runtime, "run_scan", side_effect=interrupted) as scanned, \
                patch.object(runtime, "prune_unmatched_provider_pauses", return_value=False), \
                patch.object(runtime, "dispatch_ready_tasks", return_value=False) as dispatch, \
                patch.object(runtime, "process_queue", return_value=False) as deliver:
            self.tick()
        scanned.assert_called_once()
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

    def test_a_file_rewritten_on_every_attempt_stops_the_tick(self) -> None:
        self.tick()
        self.saves = 0

        def contested(config: dict[str, Any], state: dict[str, Any]) -> None:
            self.edit(lambda disk: disk["maintenance"].update(edits=self.saves))
            self.save(config, state)

        with patch.object(runtime, "save_runtime_state", contested), \
                patch.object(runtime, "process_queue", return_value=False) as deliver, \
                self.assertRaisesRegex(OSError, "rewritten during every save attempt"):
            self.tick(watch=False)
        deliver.assert_not_called()
        self.assertEqual(self.persisted()["maintenance"]["edits"], self.saves - 1)

    def test_pause_changes_made_during_a_slow_step_survive(self) -> None:
        later = self.clock.timestamp() + 86400

        def pause(lane: str) -> dict[str, Any]:
            return {"kind": "quota", "schema": 3, "scope": "lane", "lane_id": lane,
                    "resume_at": later}

        def failure(run: str) -> dict[str, Any]:
            return {"task_id": "T", "provider": "codex", "worker_run_id": run,
                    "failure_kind": "tool"}

        runtime_repo.save_runtime_state(self.config, {
            "provider_pauses": {key: pause(key) for key in ("cleared", "kept", "contested")},
            "dispatch_pauses": [failure("cleared"), failure("kept")]})

        def operator(state: dict[str, Any]) -> None:
            del state["provider_pauses"]["cleared"]
            state["provider_pauses"]["added"] = pause("added")
            state["provider_pauses"]["contested"]["reason"] = "operator"
            state["dispatch_pauses"] = [failure("kept"), failure("added")]

        def own_pauses(_config: Any, state: dict[str, Any]) -> bool:
            state["provider_pauses"]["own"] = pause("own")
            state["provider_pauses"]["contested"]["reason"] = "this tick"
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


if __name__ == "__main__":
    unittest.main()
