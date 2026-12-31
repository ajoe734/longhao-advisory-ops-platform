from __future__ import annotations

from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Callable, ContextManager

from common import config_path, load_json, parse_iso_utc
from control_plane.infra.runtime_repo import runtime_state_lock


class TickPhase(str, Enum):
    RECONCILE = "reconcile"
    RELAUNCH = "relaunch"
    PLANNING = "planning"
    EXECUTION = "execution"
    DELIVERY = "delivery"
    FINALIZE = "finalize"


@dataclass(frozen=True)
class TickPlan:
    focus_mode: str
    phases: tuple[TickPhase, ...]


@dataclass(frozen=True)
class SupervisorTickOptions:
    watch: bool
    replay: bool = False
    quiet: bool = False
    verbose: bool = False
    once: bool = False
    manage_pid_file: bool = True


@dataclass(frozen=True)
class TickResult:
    changed: bool
    saved: bool
    focus_mode: str
    phases: tuple[TickPhase, ...]


@dataclass(frozen=True)
class SupervisorTickPorts:
    utc_now: Callable[[], str]
    current_pid: Callable[[], int]
    notify: Callable[[str], None]
    load_runtime_state: Callable[[dict[str, Any]], dict[str, Any]]
    save_runtime_state: Callable[[dict[str, Any], dict[str, Any]], None]
    refresh_control_plane_summary: Callable[..., None]
    load_status: Callable[[dict[str, Any]], dict[str, Any]]
    load_provider_report: Callable[[dict[str, Any]], dict[str, Any]]
    safe_load_approval_state: Callable[[dict[str, Any]], dict[str, Any]]
    ensure_candidate_lifecycle_migration: Callable[[dict[str, Any], dict[str, Any]], bool]
    write_supervisor_pid: Callable[[dict[str, Any]], None]
    write_activity_log: Callable[[dict[str, Any], dict[str, Any]], None]
    console_log: Callable[..., None]
    desired_focus_mode: Callable[[dict[str, Any]], str]
    update_mode_metadata: Callable[..., None]
    reap_finished_children: Callable[[], int]
    maintain_disk_guard: Callable[[dict[str, Any], dict[str, Any]], bool]
    expire_provider_pauses: Callable[..., list[str]]
    prune_stale_approvals: Callable[[dict[str, Any]], int]
    run_scan: Callable[..., bool]
    poll_workers: Callable[..., bool]
    resume_approved_workers: Callable[..., bool]
    relaunch_due_workers: Callable[..., bool]
    cleanup_inactive_worker_worktrees: Callable[[dict[str, Any], dict[str, Any]], bool]
    reconcile_queue_records: Callable[[dict[str, Any], dict[str, Any]], bool]
    prune_event_queue: Callable[[dict[str, Any], dict[str, Any]], bool]
    prune_completed_dispatch_pauses: Callable[..., bool]
    prune_unmatched_provider_pauses: Callable[..., bool]
    prune_failure_streaks: Callable[[dict[str, Any], dict[str, Any]], bool]
    refresh_chair_review_state: Callable[..., bool]
    ensure_planning_baton_dispatch: Callable[..., bool]
    queue_chair_review: Callable[..., bool]
    break_full_deadlock: Callable[..., bool]
    dispatch_ready_tasks: Callable[..., bool]
    process_queue: Callable[..., bool]
    sync_github_bus: Callable[[dict[str, Any], dict[str, Any]], bool]
    trim_worker_history: Callable[[dict[str, Any], int], None]
    trim_seen_events: Callable[[dict[str, Any], int], None]
    log_runtime_summary: Callable[..., None]


# This is the release controller's safety ceiling, not the requested lease duration.
MAX_INTAKE_LEASE_SECONDS = 300


def release_intake_active(state: dict[str, Any], pid: int, heartbeat: str) -> bool:
    """A lease suppresses new admissions only, and belongs to exactly one running supervisor."""
    maintenance = state.get("maintenance")
    lease = maintenance.get("release_intake") if isinstance(maintenance, dict) else None
    live = state.get("supervisor") or {}
    if not isinstance(lease, dict) or not isinstance(live, dict):
        return False
    if (type(lease.get("pid")) is not int or lease["pid"] != pid or live.get("pid") != pid
            or not isinstance(lease.get("started_at"), str) or not lease["started_at"]
            or lease["started_at"] != live.get("started_at")
            or not isinstance(lease.get("marker"), str) or not lease["marker"].strip()):
        return False
    issued, expires, deadline = (lease.get(k) for k in ("issued", "expires", "deadline"))
    if not all(type(t) is int for t in (issued, expires, deadline)):
        return False
    try:
        stamp = datetime.fromisoformat(heartbeat.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            return False
        current = stamp.timestamp()
    except (AttributeError, ValueError, TypeError, OverflowError, OSError):
        return False
    return (issued <= current < expires <= deadline
            and expires - issued <= MAX_INTAKE_LEASE_SECONDS)


def build_tick_plan(focus_mode: str, *, draining: bool = False) -> TickPlan:
    mode = "planning" if str(focus_mode).strip().lower() == "planning" else "execution"
    if draining:
        # Reconciliation polls existing workers, including suspended approvals.
        return TickPlan(focus_mode=mode, phases=(TickPhase.RECONCILE, TickPhase.FINALIZE))
    mode_phase = TickPhase.PLANNING if mode == "planning" else TickPhase.EXECUTION
    return TickPlan(
        focus_mode=mode,
        phases=(
            TickPhase.RECONCILE,
            TickPhase.RELAUNCH,
            mode_phase,
            TickPhase.DELIVERY,
            TickPhase.FINALIZE,
        ),
    )


def _persisted_version(config: dict[str, Any]) -> tuple[int, int, int] | None:
    """Identify the state document on disk; every write replaces the inode."""
    try:
        info = config_path(config, "state_file").stat()
    except (KeyError, OSError):
        return None
    return info.st_ino, info.st_size, info.st_mtime_ns


def _state_lock(config: dict[str, Any]) -> ContextManager[None]:
    """Keep other writers out from reading the state back until it is saved.

    A lost directory is not made again just to lock it; the save reports it.
    """
    try:
        state_file = config_path(config, "state_file")
    except KeyError:
        return nullcontext()
    return runtime_state_lock(state_file) if state_file.parent.exists() else nullcontext()


def _persisted_state(config: dict[str, Any]) -> dict[str, Any]:
    try:
        state = load_json(config_path(config, "state_file"), default={})
    except (KeyError, OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _paused_at(pause: Any) -> str:
    return str(pause.get("paused_at") or "") if isinstance(pause, dict) else ""


class SupervisorTickRunner:
    def __init__(self, ports: SupervisorTickPorts) -> None:
        self.ports = ports
        self._begin()

    def _begin(self) -> None:
        # Persisted as supervisor.tick. started_at after completed_at means the tick
        # has not finished: it is past last_completed_phase, or stopped at last_failure.
        self._tick: dict[str, Any] = {}
        self._phase = TickPhase.RECONCILE.value
        self._heartbeat: str | None = None
        self._version: tuple[int, int, int] | None = None
        self._shared: dict[str, Any] = {}

    def run(
        self,
        config: dict[str, Any],
        options: SupervisorTickOptions,
    ) -> TickResult:
        self._begin()
        try:
            return self._run(config, options)
        except Exception as exc:
            # Without a heartbeat this tick has written nothing, and an unreadable
            # board must leave the state as it was; the activity log has the error.
            if self._heartbeat is not None:
                self._record_failure(config, exc)
            raise

    def _run(
        self,
        config: dict[str, Any],
        options: SupervisorTickOptions,
    ) -> TickResult:
        started_at = self.ports.utc_now()
        state = self._load(config)
        supervisor_state = state.get("supervisor", {})
        previous_heartbeat = supervisor_state.get("last_heartbeat_at")
        self._tick = {**(supervisor_state.get("tick") or {}), "started_at": started_at}
        changed = False
        reaped_children = self.ports.reap_finished_children()
        if reaped_children:
            changed = True
            self.ports.write_activity_log(
                config,
                {
                    "type": "worker_child_processes_reaped",
                    "message": (
                        f"Reaped {reaped_children} finished supervisor child process(es)."
                    ),
                    "count": reaped_children,
                },
            )
        if options.manage_pid_file:
            self.ports.write_supervisor_pid(config)

        status = self.ports.load_status(config)
        if self.ports.ensure_candidate_lifecycle_migration(config, status):
            changed = True
            status = self.ports.load_status(config)
        focus_mode = self.ports.desired_focus_mode(status)
        self.ports.notify("WATCHDOG=1")
        if self.ports.prune_stale_approvals(config):
            changed = True

        draining = self._intake_paused(config, state)
        if options.watch and not draining:
            # The scan persists only what the watcher owns.
            changed = self.ports.run_scan(
                config,
                state,
                replay=options.replay,
            ) or changed
            state = self._load(config)
        self._commit(config, state, focus_mode)

        def save() -> None:
            self._commit(config, state, focus_mode)

        def intake_paused() -> bool:
            return self._intake_paused(config, state)

        status = self.ports.load_status(config)
        # The provider report on file may be out of date and refreshing it can block, so
        # what depends on it (another lane for a card, an inbox lane to be freed, a chair
        # decision) waits for the second poll.
        changed = self.ports.poll_workers(
            config, state, save=save, resume_approved=False, before_refresh=True
        ) or changed
        changed = self._reconcile_queue(config, state, status, changed)
        # The chair reads the worker and event settled just above, and a reload
        # prunes both, so all three belong to one commit.
        changed = self.ports.refresh_chair_review_state(config, state, None) or changed
        self._complete()
        # Exits are published here, before anything that can block, and nothing has
        # been started for them yet. If that fails the tick stops, rather than start
        # workers it cannot record.
        self._commit(config, state, focus_mode)
        provider_report, changed = self._housekeep(config, state, focus_mode, changed)

        status = self.ports.load_status(config)
        # Only now: the report on file until here can name an account the lane has left.
        # Expiry applies once, to the state that will actually be dispatched.
        self._phase = "provider_pauses"
        self._adopt_external_updates(config, state)
        changed = bool(self.ports.expire_provider_pauses(config, state, provider_report)) or changed
        changed = self._prune_pauses(config, state, status, provider_report, changed)
        self._complete()
        # Ahead of new work, which could take the slot, and also under a lease. What
        # exited during the slow steps is put on file first.
        self._phase = "approval_resume"
        changed = self.ports.poll_workers(
            config, state, provider_report, save=save, resume_approved=False
        ) or changed
        if self.ports.resume_approved_workers(
            config, state, provider_report,
            sync=lambda: self._adopt_external_updates(config, state),
        ):
            changed = True
            self._complete()
            save()
        self._phase = "chair_review"
        if self.ports.refresh_chair_review_state(config, state, provider_report):
            changed = True
            self._complete()
            save()
        # The poll and the chair may have given cards to another lane.
        status = self.ports.load_status(config)
        focus_mode = self.ports.desired_focus_mode(status)
        plan = build_tick_plan(focus_mode, draining=draining)
        completed = [TickPhase.RECONCILE]
        for phase in plan.phases[1:]:
            # A lease or pause can arrive during any step before this one.
            if phase != TickPhase.FINALIZE:
                draining = intake_paused() or draining
                if draining:
                    continue
            self._phase = phase.value
            if phase == TickPhase.RELAUNCH:
                # After the slow steps, with the resources and pauses they left.
                if self.ports.relaunch_due_workers(
                    config, state, provider_report, intake_paused=intake_paused
                ):
                    changed = True
                    self._complete()
                    save()
            elif phase == TickPhase.PLANNING:
                changed = self.ports.ensure_planning_baton_dispatch(
                    config, state, status
                ) or changed
            elif phase == TickPhase.EXECUTION:
                changed = self._execute_mode_work(
                    config, state, status, provider_report, changed
                )
            elif phase == TickPhase.DELIVERY:
                changed = self.ports.process_queue(
                    config, state, provider_report, intake_paused=intake_paused
                ) or changed
            elif phase == TickPhase.FINALIZE:
                status = self.ports.load_status(config)
                changed = self._reconcile_queue(config, state, status, changed)
                changed = self._prune_pauses(config, state, status, provider_report, changed)
            self._complete()
            completed.append(phase)

        self.ports.trim_worker_history(
            state, int(config.get("supervisor", {}).get("max_worker_history", 200))
        )
        self.ports.trim_seen_events(
            state, int(config.get("watcher", {}).get("max_seen_events", 2000))
        )
        try:
            self._commit(config, state, plan.focus_mode, complete=True)
        except OSError as exc:
            self.ports.console_log(
                f"unable to save runtime state: {exc}", quiet=options.quiet
            )
            return TickResult(changed, False, plan.focus_mode, tuple(completed))
        try:
            self.ports.refresh_control_plane_summary(
                config,
                state,
                provider_report,
            )
        except Exception as exc:
            try:
                self.ports.write_activity_log(
                    config,
                    {
                        "type": "control_plane_summary_refresh_failed",
                        "message": f"{type(exc).__name__}: {exc}",
                    },
                )
            except Exception:
                pass
        self.ports.log_runtime_summary(
            state,
            self.ports.safe_load_approval_state(config),
            changed=changed,
            quiet=options.quiet,
            verbose=options.verbose,
            previous_heartbeat=previous_heartbeat,
            warn_after_seconds=float(
                config.get("supervisor", {}).get(
                    "heartbeat_warn_after_seconds", 10.0
                )
            ),
            once=options.once,
        )
        return TickResult(changed, True, plan.focus_mode, tuple(completed))

    def _housekeep(
        self,
        config: dict[str, Any],
        state: dict[str, Any],
        focus_mode: str,
        changed: bool,
    ) -> tuple[dict[str, Any], bool]:
        """Run the steps that can wait on a CLI, git or GitHub, after the reaping commit."""
        provider_report: dict[str, Any] = {}

        def refresh_provider_report() -> bool:
            nonlocal provider_report
            provider_report = self.ports.load_provider_report(config)
            return False

        steps: tuple[tuple[str, Callable[[], bool]], ...] = (
            ("provider_report", refresh_provider_report),
            ("worktree_cleanup",
             lambda: self.ports.cleanup_inactive_worker_worktrees(config, state)),
            ("github_sync", lambda: self.ports.sync_github_bus(config, state)),
            # Last: admission below reads the memory sample this takes.
            ("disk_guard", lambda: self.ports.maintain_disk_guard(config, state)),
        )
        for name, step in steps:
            self._phase = name
            began = self.ports.utc_now()
            changed = step() or changed
            self._complete()
            # A step that returned at once is not worth another full write.
            if self.ports.utc_now() != began:
                self._commit(config, state, focus_mode)
        return provider_report, changed

    def _load(self, config: dict[str, Any]) -> dict[str, Any]:
        self._version = _persisted_version(config)
        state = self.ports.load_runtime_state(config)
        self._remember_shared(state)
        return state

    def _commit(
        self,
        config: dict[str, Any],
        state: dict[str, Any],
        focus_mode: str,
        *,
        complete: bool = False,
    ) -> None:
        """Persist the state with a heartbeat taken now, not when the tick began."""
        with _state_lock(config):
            self._adopt_external_updates(config, state)
            now = self.ports.utc_now()
            if complete:
                self._tick["completed_at"] = now
            self._stamp(state, focus_mode, now)
            self.ports.save_runtime_state(config, state)
        # What is on disk by now may already be another writer's, so do not take its
        # version for ours: the next look compares its contents with what we saved.
        self._version = None
        self._remember_shared(state)

    def _remember_shared(self, state: dict[str, Any]) -> None:
        self._shared = deepcopy({
            "provider_pauses": state.get("provider_pauses") or {},
            "dispatch_pauses": state.get("dispatch_pauses") or [],
        })

    def _adopt_external_updates(self, config: dict[str, Any], state: dict[str, Any]) -> None:
        """Keep what the release controller or provider-pause wrote since our last write."""
        version = _persisted_version(config)
        if version is None or version == self._version:
            return
        disk = _persisted_state(config)
        if not disk:
            return
        maintenance = disk.get("maintenance")
        if isinstance(maintenance, dict):
            # Only the release controller writes the lease.
            if "release_intake" in maintenance:
                state.setdefault("maintenance", {})["release_intake"] = maintenance["release_intake"]
            else:
                state.setdefault("maintenance", {}).pop("release_intake", None)

        known, found = self._shared["provider_pauses"], disk.get("provider_pauses") or {}
        pauses = state.setdefault("provider_pauses", {})
        for key in known.keys() | found.keys():
            if found.get(key) == known.get(key):
                continue
            # Dropping or completing the entry known here says nothing about what was
            # written since. Only a pause this tick recorded itself, and no earlier, stays.
            ours = _paused_at(pauses.get(key))
            if ours and ours != _paused_at(known.get(key)) and ours >= _paused_at(found.get(key)):
                continue
            if key in found:
                pauses[key] = found[key]
            else:
                pauses.pop(key, None)

        known, found = self._shared["dispatch_pauses"], disk.get("dispatch_pauses") or []
        kept = [item for item in state.get("dispatch_pauses") or []
                if item in found or item not in known]
        state["dispatch_pauses"] = kept + [
            item for item in found if item not in known and item not in kept
        ]
        self._version = version
        self._remember_shared(disk)

    def _intake_paused(self, config: dict[str, Any], state: dict[str, Any]) -> bool:
        self._adopt_external_updates(config, state)
        return release_intake_active(state, self.ports.current_pid(), self.ports.utc_now())

    def _complete(self) -> None:
        self._tick.update(
            last_completed_phase=self._phase,
            last_completed_at=self.ports.utc_now(),
        )

    def _record_failure(self, config: dict[str, Any], exc: Exception) -> None:
        """Note where the tick stopped, on the last persisted state and nothing else."""
        try:
            with _state_lock(config):
                disk = _persisted_state(config)
                if not disk:
                    return
                supervisor_state = disk.setdefault("supervisor", {})
                supervisor_state["tick"] = {
                    **(supervisor_state.get("tick") or {}),
                    **self._tick,
                    "last_failure": {
                        "at": self.ports.utc_now(),
                        "phase": self._phase,
                        "error": f"{type(exc).__name__}: {exc}"[:500],
                    },
                }
                self.ports.save_runtime_state(config, disk)
        except Exception as record_exc:
            self.ports.console_log(
                f"unable to record tick failure: {record_exc}", quiet=False
            )

    def _stamp(
        self, state: dict[str, Any], focus_mode: str, heartbeat_at: str | None = None
    ) -> None:
        heartbeat_at = heartbeat_at or self.ports.utc_now()
        # Stamps carry whole seconds, so a quick tick can straddle two of them. Readers
        # count distinct heartbeats as ticks; completed_at keeps the exact second.
        previous, current = parse_iso_utc(self._heartbeat), parse_iso_utc(heartbeat_at)
        if previous and current and 0 <= (current - previous).total_seconds() < 2:
            heartbeat_at = self._heartbeat
        self._heartbeat = heartbeat_at
        supervisor_state = state.setdefault("supervisor", {})
        previous_pid = supervisor_state.get("pid")
        current_pid = self.ports.current_pid()
        supervisor_state["pid"] = current_pid
        supervisor_state["last_heartbeat_at"] = heartbeat_at
        supervisor_state["lifecycle"] = "running"
        if not supervisor_state.get("started_at") or previous_pid != current_pid:
            supervisor_state["started_at"] = heartbeat_at
        supervisor_state["tick"] = dict(self._tick)
        self.ports.update_mode_metadata(
            state,
            focus_mode=focus_mode,
            heartbeat_at=heartbeat_at,
        )

    def _execute_mode_work(
        self,
        config: dict[str, Any],
        state: dict[str, Any],
        status: dict[str, Any],
        provider_report: dict[str, Any],
        changed: bool,
    ) -> bool:
        changed = self.ports.queue_chair_review(
            config, state, status, provider_report
        ) or changed
        changed = self.ports.break_full_deadlock(
            config, state, status, provider_report=provider_report
        ) or changed
        changed = self.ports.dispatch_ready_tasks(
            config, state, provider_report
        ) or changed
        return changed

    def _reconcile_queue(
        self,
        config: dict[str, Any],
        state: dict[str, Any],
        status: dict[str, Any],
        changed: bool,
    ) -> bool:
        changed = self.ports.reconcile_queue_records(config, state) or changed
        changed = self.ports.prune_event_queue(config, state) or changed
        return self.ports.prune_failure_streaks(state, status) or changed

    def _prune_pauses(
        self,
        config: dict[str, Any],
        state: dict[str, Any],
        status: dict[str, Any],
        provider_report: dict[str, Any],
        changed: bool,
    ) -> bool:
        """Drop pauses without a subject, which takes a report refreshed in this tick."""
        changed = self.ports.prune_completed_dispatch_pauses(
            state, status, config=config, provider_report=provider_report
        ) or changed
        return self.ports.prune_unmatched_provider_pauses(
            config, config, state, provider_report
        ) or changed
