#!/usr/bin/env python3
from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import os
import socket
import random
import re
import shlex
import signal
import subprocess
import sys
import time
import traceback
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

THIS_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = THIS_DIR.parents[1]
SUPERVISOR_ENTRYPOINT = Path(__file__).resolve()
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from adapters import build_adapter
from approval_queue import prune_stale_approvals, resolve_approval
from adapters.base import DeliveryRequest
from branch_routing import route_task
from control_plane.domain.dispatch_policy import (
    DEVELOPMENT_REASONS,
    branch_continued_by_owner,
    card_of_lease,
    cards_of_lease,
    claims_write_scopes,
    in_control_mode,
    DispatchDecision as DomainDispatchDecision,
    DispatchReason as DomainDispatchReason,
    ReadyDispatchPolicy,
    acceptance_review_snapshot,
    current_engineering_continuation,
    failed_evidence_dispatch_generation,
    failed_evidence_submission,
    is_failed_evidence_request,
    is_unscoped_planning_owner,
    lands_on_a_branch,
    lease_is_read_only as _worker_is_read_only,
    lease_occupies_card,
    material_task_fingerprint,
    misnamed_card,
    names_its_scopes,
    pending_acceptance_review,
    review_request_snapshot,
    resolve_dispatch_target as resolve_domain_dispatch_target,
    task_given_to,
    task_given_to_run,
)
from control_plane.domain.worker_lifecycle import (
    heartbeat_lag_seconds,
    parse_worker_dispatched_at,
    trim_worker_history,
    worker_event_time,
    worker_last_activity_at,
    worker_reported_outcome,
    worker_supports_approval_resume,
    ACTIVE_WORKER_STATUSES as ACTIVE_RUNTIME_STATUSES,
    OCCUPIED_WORKER_STATUSES,
    consume_result as consume_worker_result,
    is_active_worker,
    is_terminal_worker,
    outcome_id,
    redispatch_is_deferred,
    retire_superseded_redispatches,
)
from control_plane.domain.failure_policy import (
    classify_failure as classify_domain_failure,
    infer_pause_resume_at as infer_domain_pause_resume_at,
    infer_rejected_rate_limit_resume_at,
    retry_settings as domain_retry_settings,
)
from control_plane.domain.resource_admission import decide as resource_admission_decision
from control_plane.domain.lane_health import pause_matches_lane
from control_plane.domain.unblock_resolution import (
    MERGED_RUNTIME_ACCEPTANCE_READY,
    merged_acceptance_resume_identity,
    parent_resume_blocker,
)
from control_plane.domain.chair_policy import (
    CANDIDATE_CI_RECOVERED,
    MERGED_ACCEPTANCE_RESUME_ACTION_KEYS,
    candidate_ci_recovery_identity,
    normalize_review_defaults as normalize_domain_review_defaults,
    open_blocker_fingerprint,
)
from control_plane.infra.approval_repo import approval_repository, load_approval_state
from control_plane.infra.review_source import _source_independent, task_is_dispatch_eligible_for_agent
from control_plane.domain.task_records import (
    _has_dispatchable_backlog,
    _task_branch,
    build_dispatch_event,
    current_dispatch_event_key,
    dispatch_reason_priority,
    outstanding_queue_event_references,
    ready_dispatch_signature,
    same_engineering_assignment,
    task_index_from_status,
    task_is_noncanonical_report,
    task_role_for_dispatch_reason,
)
from control_plane.infra.agent_directory import (
    adapter_info_for_agent,
    display_name_is_legacy_alias,
    known_agent_display_names,
    ordered_idle_agent_names,
    provider_report_age_seconds,
    provider_report_key_for_agent,
    resolve_agent_model_preference,
    status_agent_names_by_lane,
)
from control_plane.infra.host_probes import (
    observe_worker_process_activity,
    read_cgroup_memory_working_set_bytes,
    worker_process_tree_cpu_ticks,
    worker_unit_cpu_usage,
    _current_cgroup_path,
    _host_available_memory_bytes,
    _read_cgroup_number,
    _read_memory_pressure_avg10,
    _sd_notify,
    _signal_worker_pid,
    parse_proc_stat_process_accounting,
    reap_child_pid,
    reap_finished_children,
)
from control_plane.infra.queue_repo import (
    enqueue_event,
    load_event_queue,
    queue_repository,
)
from control_plane.infra.runtime_repo import (
    LeaseRefused,
    RunAlreadyKnown,
    RuntimeState,
    RuntimeStateLost,
    card_fault,
    clear_dispatch_pause,
    complete_records,
    delivery_is_unsettled,
    delivery_receipt,
    end_is_unknown,
    end_was_shown,
    exit_cannot_be_seen,
    has_forgotten_runs,
    is_other_delivery,
    lease_is_outdated,
    lease_started_elsewhere,
    lease_was_loaded,
    load_runtime_state,
    mark_delivery_unsettled,
    name_is_shared,
    names_a_process,
    names_of_run,
    open_worker_lease,
    report_agrees,
    persist_worker_lease,
    queue_event_record,
    launch_record_path,
    orphaned_leases,
    lease_is_orphaned,
    read_approval_snapshot,
    read_approvals as _read_approvals,
    worker_pid_alive_or_unknown,
    read_state_document,
    record_pruned_worker_evidence,
    refuse_incomplete_state,
    recorded_run,
    release_worker_lease,
    retain_evicted_workers,
    run_ended_on_file,
    run_was_dropped,
    run_name_is_taken,
    runtime_state_lock,
    runtime_state_lost,
    save_runtime_state,
    session_named_in,
    state_file_existed,
    upsert_dispatch_pause,
    waits_for_decision,
    worktree_registered_at,
)
from control_plane.infra.worker_failure_detector import (
    WorkerFailureSignal,
    detect_worker_failure,
    detect_worker_failure_signal,
)
from control_plane.infra.worker_evidence import (
    brief_reason_text,
    record_worker_evidence,
    summarize_worker_failure,
)
from control_plane.infra.artifact_retention import (
    prune_runtime_artifacts,
    prune_stale_releases,
)
from control_plane.infra.scratch_cleanup import maintain_scratch_cleanup
from control_plane.infra.worktree_maintenance import (
    _disk_guard_path,
    _disk_guard_should_cleanup,
    _prune_worktree_archive,
    cleanup_inactive_worker_worktrees,
    disk_guard_settings,
    disk_usage_snapshot,
    prune_stale_worker_worktrees,
    worktree_cleanup_settings,
)
from control_plane.projections.control_plane_summary import (
    refresh_control_plane_summary,
)
from control_plane.usecases.supervisor_tick import (
    SupervisorTickOptions,
    SupervisorTickPorts,
    SupervisorTickRunner,
)
from control_plane.usecases.acceptance_collection_transfer import _attribute_runs, _named_tasks
from control_plane.usecases.task_board_commands import run_task_board_command
from control_plane.usecases.write_scope_transfer import (
    CLOSED_TASK_STATUSES,
    find_write_scope_conflicts,
    is_registered_worktree,
    normalize_write_scope,
    registered_place,
    scopes_overlap,
    settle_delivery_hint,
    validate_write_scopes_list,
)
from control_plane.infra.task_board_repo import read_task_board, task_board_transaction
from control_plane.usecases.dispatch_runtime import (
    active_worker_agent_counts,
    active_worker_indexes,
    active_worker_queue_event_ids,
    agent_has_dispatchable_primary_work,
    dependencies_satisfied,
    governance_lineage_depth,
    helper_claim_settings,
    is_governance_artifact,
    lane_dispatch_disabled,
    max_tasks_per_agent_for_lane,
    ready_dispatch_settings,
    redispatch_candidate_statuses,
    task_phase_priority,
)
from control_plane.usecases.chair_review_policy import (
    blocked_task_holds_delivery,
    blocked_task_triage_kind,
    chair_provider_pause_reason_is_actionable,
    chair_task_action_index,
    pending_approval_items,
    validate_chair_review_payload,
)
from common import (
    AI_GUIDE_PATH,
    ROOT as CANONICAL_ROOT,
    ROTATION_FALLBACK_SLOT,
    ROTATION_PRIMARY_SLOT,
    agent_config_for,
    antigravity_rotation_config,
    apply_orchestrator_runtime_env,
    apply_worker_unit_env,
    background_process_pid,
    canonical_relpath,
    command_exists,
    config_path,
    delivery_workspace_root,
    record_rotation_cooldown,
    select_rotation_model,
    display_name_for,
    ensure_task_brief,
    load_config,
    load_json,
    new_runtime_id,
    normalize_agent_id,
    parse_iso_utc as parse_runtime_timestamp,
    relpath,
    runtime_env_overrides,
    selected_shared_files,
    shell_quote,
    snapshot_task,
    spawn_background_process,
    task_board_cli_path,
    utc_now,
    worker_result_path,
    write_activity_log,
    write_json,
)
from github_bus import (
    GitHubBusError,
    action_run_id,
    bound_task_pr,
    candidate_check_status,
    candidate_ci_status,
    candidate_pr_observation,
    infer_repo_slug,
    latest_check_runs,
    latest_workflow_checks,
    sync_github_bus,
)
from provider_permissions import (
    APPROVAL_TOOL_ROOT_ENV,
    bind_approval_release,
    provider_capabilities as build_provider_capabilities,
    write_provider_capabilities,
)
from control_plane.runtime import codex_quota
from watch_events import (
    build_task_status_event,
    queue_delivery_event,
    render_wakeup_message,
    run_scan,
    trim_seen_events,
    wakeup_decision,
    wakeup_needs_seat,
)


# Reserved prefix: a worker cannot override it on its status commands.
LAUNCH_LEASE_ENV = "ORCH_DISPATCH_LEASE_ID"

URL_PATTERN = re.compile(r"https://github\.com/[^\s)]+")

LOCAL_TZ = ZoneInfo("Asia/Taipei")
SUPERVISOR_LOG_QUIET = False
# Process-lifetime counter for the fallback-reap oscillation breaker. Kept as a
# module global (not in `state`) because `state` is reloaded from disk each cycle,
# which would reset per-cycle increments and defeat the cap. Resets on restart.
_FALLBACK_REAP_COUNTS: dict[str, int] = {}
MODE_BUCKETS = ("planning", "execution", "coordination")
EXECUTION_DISPATCH_REASONS = {
    "review_ready_dispatch",
    "owned_in_progress_dispatch",
    "owned_ready_dispatch",
    "acceptance_ready_dispatch",
}
CHAIRMAN_SKILL_PATH = THIS_DIR / "skills" / "chairman-operational-review.md"


# Shutdown timing budget. systemd's TimeoutStopSec is 30s (see the unit file);
# everything below must finish well inside it so the stop never escalates to a
# SIGKILL of the control group, which is what strands in-flight `git worktree
# add` calls as permanently locked `initializing` worktrees.
WORKER_TERM_GRACE_SECONDS = 1.0
WORKER_TERM_POLL_SECONDS = 0.05
SHUTDOWN_TOTAL_BUDGET_SECONDS = 10.0


class SupervisorShutdown(BaseException):
    """Raised from the SIGTERM/SIGINT handler to unwind the tick and stop cleanly.

    Derives from BaseException, not Exception, for the same reason
    KeyboardInterrupt and SystemExit do: a shutdown request is not a failure
    that recovery code may absorb, it is an instruction to leave.

    This used to derive from Exception, and a tick crosses 17 `except
    Exception` handlers that log-and-continue or `pass` (worktree node_modules
    provisioning, recovery probes, approval classification, tick accounting).
    Any of them silently ate the shutdown, so the supervisor kept ticking as
    if nothing had been asked of it. systemd waited out TimeoutStopSec=30 and
    escalated to SIGKILL of the whole control group, which killed whatever
    `git worktree add` was in flight and left the worktree locked
    `initializing` forever -- residue the disk guard then skips by design.
    Two SIGKILLs on 2026-08-17 (03:24, 05:00) and 21 stranded worktrees
    holding 13 GB came from that chain.

    Consequence to respect when editing: `except Exception` no longer runs
    during shutdown. Cleanup that must survive a stop belongs in `finally`.
    """

    def __init__(self, signum: int) -> None:
        self.signum = signum
        self.reason = supervisor_shutdown_reason(signum)
        super().__init__(self.reason)


CHAIRMAN_JSON_TEMPLATE_PATH = THIS_DIR / "templates" / "chairman-decision-packet.example.json"
CHAIRMAN_REPORT_TEMPLATE_PATH = THIS_DIR / "templates" / "chairman-review-report-template.md"
PREMATURE_EXIT_REASON = "Worker exited before the task reached a terminal status."
TASK_ID_MENTION_PATTERN = re.compile(r"\b[A-Z][A-Z0-9]+(?:-[A-Z0-9]+)+\b")


def supervisor_pid_path(config: dict[str, Any]) -> Path:
    return config_path(config, "state_file").parent / "supervisor.pid"


def write_supervisor_pid(config: dict[str, Any]) -> None:
    path = supervisor_pid_path(config)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{os.getpid()}\n", encoding="utf-8")
    except OSError as exc:
        console_log(f"unable to write supervisor pid file {path}: {exc}", quiet=SUPERVISOR_LOG_QUIET)


def clear_supervisor_pid(config: dict[str, Any]) -> None:
    path = supervisor_pid_path(config)
    if not path.exists():
        return
    try:
        current = path.read_text(encoding="utf-8").strip()
    except OSError:
        return
    if current == str(os.getpid()):
        path.unlink(missing_ok=True)




def maintain_disk_guard(config: dict[str, Any], state: dict[str, Any]) -> bool:
    resource_changed = maintain_resource_guard(config, state)
    # Has its own switch: reclaiming /tmp must not require opting in to the
    # usage threshold below, which stops dispatch.
    resource_changed = maintain_scratch_cleanup(config, state) or resource_changed
    settings = disk_guard_settings(config)
    if not settings.get("enabled", False):
        return resource_changed

    record = state.setdefault("disk_guard", {})
    # Sampling cadence, not policy cadence. Unthrottled, this stamped a fresh
    # last_check_at and a fresh used/free byte count into the runtime state on
    # every 2s tick, which dirtied the whole 274 KB document for readings that
    # nothing acts on until they cross an 80/85% threshold -- 14 GB/day of
    # rewrites on a completely idle fleet. maintain_resource_guard, right above,
    # has had exactly this throttle all along.
    #
    # Cleanup scheduling is unaffected: _disk_guard_should_cleanup keys off
    # last_cleanup_at against cleanup_interval_seconds (3600s by default), so a
    # coarser check just evaluates that condition on a coarser grid.
    now = datetime.now(timezone.utc)
    last_check = parse_runtime_timestamp(str(record.get("last_check_at") or ""))
    check_interval = float(settings.get("check_interval_seconds", 30.0))
    if last_check is not None and (now - last_check).total_seconds() < max(1.0, check_interval):
        return resource_changed

    path = _disk_guard_path(config, settings)
    snapshot = disk_usage_snapshot(path)
    if snapshot is None:
        record["last_check_at"] = utc_now()
        record["last_error"] = f"Unable to read disk usage for {path}"
        return True

    changed = resource_changed
    before_blocked = bool(record.get("dispatch_blocked"))
    record.update(snapshot)
    record["last_check_at"] = utc_now()

    cleanup_result: dict[str, Any] | None = None
    if _disk_guard_should_cleanup(record, settings, snapshot):
        cleanup_result = prune_stale_worker_worktrees(config, state, settings)
        # Cleanup archives dirty worktrees; keep that archive bounded so it does
        # not itself fill the disk and perpetuate the dispatch block.
        archive_prune = _prune_worktree_archive(worktree_cleanup_settings(config))
        if int(archive_prune.get("removed") or 0) > 0:
            record["last_archive_prune"] = archive_prune
        # Worktrees were the only thing this sweep reclaimed, so everything else
        # the fleet writes per run grew without a ceiling: 491 MB of worker logs,
        # 7099 chair-review files, 895 worker results, none of it referenced once
        # its run ended. Same cadence, same disk, same sweep.
        retention_result = prune_runtime_artifacts(config, state)
        if int(retention_result.get("removed") or 0) > 0:
            record["last_artifact_retention"] = retention_result
            write_activity_log(
                config,
                {
                    "type": "runtime_artifact_retention",
                    "message": (
                        f"Aged out {retention_result['removed']} run artifact(s), "
                        f"freeing {retention_result['bytes'] / (1024 * 1024):.1f} MB"
                    ),
                    "directories": retention_result.get("directories"),
                    "errors": retention_result.get("errors"),
                },
            )
        release_prune = prune_stale_releases(config, disk_guard_settings(config))
        if int(release_prune.get("removed") or 0) > 0 or release_prune.get("ok") is False:
            record["last_release_prune"] = release_prune
        record["last_cleanup_at"] = utc_now()
        record["last_cleanup"] = cleanup_result
        changed = True
        refreshed = disk_usage_snapshot(path)
        if refreshed is not None:
            snapshot = refreshed
            record.update(snapshot)

    usage_percent = float(snapshot.get("usage_percent") or 0.0)
    free_gb = float(snapshot.get("free_gb") or 0.0)
    block_percent = float(settings.get("block_dispatch_usage_percent", 85.0))
    min_free_gb = float(settings.get("min_free_gb", 5.0))
    dispatch_blocked = usage_percent >= block_percent or free_gb < min_free_gb
    record["dispatch_blocked"] = dispatch_blocked
    record["reason"] = (
        f"disk usage {usage_percent:.2f}% >= {block_percent:.2f}% or free {free_gb:.2f}GB < {min_free_gb:.2f}GB"
        if dispatch_blocked
        else None
    )
    if before_blocked != dispatch_blocked:
        changed = True

    warn_percent = float(settings.get("warn_usage_percent", 80.0))
    if cleanup_result and int(cleanup_result.get("removed") or 0) > 0:
        archived = int(cleanup_result.get("archived") or 0)
        message = f"Pruned {cleanup_result.get('removed')} stale auto worktree(s)"
        if archived > 0:
            message += f" after archiving {archived} dirty worktree(s)"
        message += f"; disk usage now {usage_percent:.2f}% with {free_gb:.2f}GB free."
        try:
            write_activity_log(
                config,
                {
                    "type": "disk_guard_worktree_prune",
                    "message": message,
                    "checked": cleanup_result.get("checked"),
                    "removed": cleanup_result.get("removed"),
                    "skipped": cleanup_result.get("skipped"),
                    "failed": cleanup_result.get("failed"),
                    "archived": cleanup_result.get("archived"),
                    "errors": cleanup_result.get("errors"),
                    "usage_percent": usage_percent,
                    "free_gb": free_gb,
                },
            )
        except OSError:
            pass
    if dispatch_blocked or usage_percent >= warn_percent:
        console_log(
            (
                "disk guard: "
                f"usage={usage_percent:.2f}% free={free_gb:.2f}GB "
                f"dispatch_blocked={dispatch_blocked}"
            ),
            quiet=SUPERVISOR_LOG_QUIET,
        )
    return changed


def maintain_resource_guard(config: dict[str, Any], state: dict[str, Any]) -> bool:
    record = state.setdefault("resource_guard", {})
    now = datetime.now(timezone.utc)
    last = parse_runtime_timestamp(str(record.get("last_check_at") or ""))
    settings = ((config.get("supervisor") or {}).get("resource_guard") or {})
    interval = float(settings.get("check_interval_seconds", 5.0))
    has_working_set = record.get("worker_memory_working_set_bytes") is not None
    if has_working_set and last is not None and (now - last).total_seconds() < max(1.0, interval):
        return False

    cgroup = _current_cgroup_path()
    workers_by_unit = {
        str(worker.get("worker_unit") or ""): worker
        for worker in (state.get("workers") or {}).values()
        if isinstance(worker, dict) and worker.get("worker_unit")
    }
    worker_units: dict[str, int] = {}
    control_units: dict[str, int] = {}
    if cgroup is not None:
        try:
            for child in cgroup.glob("longhao-worker-*.service"):
                usage = _read_cgroup_number(child, "memory.current")
                if usage is None:
                    continue
                worker = workers_by_unit.get(child.name)
                if worker is not None:
                    previous = worker.get("resource_usage") if isinstance(worker.get("resource_usage"), dict) else {}
                    peak = _read_cgroup_number(child, "memory.peak") or usage
                    worker["resource_usage"] = {
                        "sampled_at": utc_now(),
                        "memory_current_bytes": usage,
                        "memory_peak_bytes": max(int(previous.get("memory_peak_bytes") or 0), peak, usage),
                        "memory_high_bytes": _read_cgroup_number(child, "memory.high"),
                        "memory_max_bytes": _read_cgroup_number(child, "memory.max"),
                    }
                role = str((worker or {}).get("role") or ((worker or {}).get("metadata") or {}).get("control_role") or "")
                if role == "chair":
                    control_units[child.name] = usage
                else:
                    working_set = read_cgroup_memory_working_set_bytes(child, current_bytes=usage)
                    worker_units[child.name] = usage if working_set is None else working_set
        except OSError:
            pass

    snapshot = {
        "last_check_at": utc_now(),
        "cgroup_path": str(cgroup) if cgroup else None,
        "memory_current_bytes": _read_cgroup_number(cgroup, "memory.current"),
        "worker_memory_working_set_bytes": sum(worker_units.values()),
        "control_memory_current_bytes": sum(control_units.values()),
        "worker_unit_count": len(worker_units),
        "control_unit_count": len(control_units),
        "host_available_bytes": _host_available_memory_bytes(),
        "memory_max_bytes": _read_cgroup_number(cgroup, "memory.max"),
        "memory_pressure_some_avg10": _read_memory_pressure_avg10(cgroup),
    }
    changed = record != snapshot
    record.clear()
    record.update(snapshot)
    return changed


def disk_guard_dispatch_blocked(config: dict[str, Any], state: dict[str, Any]) -> bool:
    settings = disk_guard_settings(config)
    if not settings.get("enabled", False):
        return False
    record = state.get("disk_guard") if isinstance(state.get("disk_guard"), dict) else {}
    if bool(record.get("dispatch_blocked")):
        return True
    snapshot = disk_usage_snapshot(_disk_guard_path(config, settings))
    if snapshot is None:
        return False
    return (
        float(snapshot.get("usage_percent") or 0.0) >= float(settings.get("block_dispatch_usage_percent", 85.0))
        or float(snapshot.get("free_gb") or 0.0) < float(settings.get("min_free_gb", 5.0))
    )


def note_dispatch_blocked_by_disk_guard(config: dict[str, Any], state: dict[str, Any], source: str) -> bool:
    if not disk_guard_dispatch_blocked(config, state):
        return False
    guard = state.setdefault("disk_guard", {})
    reason = str(guard.get("reason") or "disk guard blocked dispatch")
    now = utc_now()
    last_at = parse_runtime_timestamp(guard.get("last_dispatch_block_log_at"))
    cooldown_seconds = 300.0
    if (
        guard.get("last_dispatch_block_source") == source
        and guard.get("last_dispatch_block_reason") == reason
        and last_at is not None
        and (datetime.now(timezone.utc) - last_at).total_seconds() < cooldown_seconds
    ):
        return False
    guard["last_dispatch_block_source"] = source
    guard["last_dispatch_block_reason"] = reason
    guard["last_dispatch_block_log_at"] = now
    try:
        write_activity_log(
            config,
            {
                "type": "dispatch_blocked_disk_guard",
                "source": source,
                "message": reason,
                "usage_percent": guard.get("usage_percent"),
                "free_gb": guard.get("free_gb"),
            },
        )
    except OSError:
        pass
    console_log(f"dispatch blocked by disk guard ({source}): {reason}", quiet=SUPERVISOR_LOG_QUIET)
    return True


def mark_dispatch_deferred_by_disk_guard(
    config: dict[str, Any],
    state: dict[str, Any],
    record: dict[str, Any],
    *,
    event_id: str | None = None,
    task_id: str | None = None,
    target_agent: str | None = None,
) -> bool:
    reason = str((state.get("disk_guard") or {}).get("reason") or "disk guard blocked dispatch")
    now = utc_now()
    changed = record.get("status") != "queued" or record.get("deferred_reason") != "disk_guard"
    record["status"] = "queued"
    record["deferred_reason"] = "disk_guard"
    record["last_deferred_at"] = now
    record["last_deferred_message"] = reason
    try:
        write_activity_log(
            config,
            {
                "type": "dispatch_deferred_disk_guard",
                "task_id": task_id,
                "target_agent": target_agent,
                "queue_event_id": event_id,
                "message": reason,
                "usage_percent": (state.get("disk_guard") or {}).get("usage_percent"),
                "free_gb": (state.get("disk_guard") or {}).get("free_gb"),
            },
        )
    except OSError:
        pass
    return changed


def supervisor_shutdown_reason(signum: int) -> str:
    try:
        signal_name = signal.Signals(signum).name
    except ValueError:
        signal_name = str(signum)
    return f"signal:{signal_name}"


def raise_supervisor_shutdown(signum: int, _frame: Any) -> None:
    raise SupervisorShutdown(signum)


def install_supervisor_signal_handlers() -> None:
    signal.signal(signal.SIGTERM, raise_supervisor_shutdown)
    signal.signal(signal.SIGINT, raise_supervisor_shutdown)


def suspend_supervisor_signal_handlers() -> None:
    """Stop converting stop signals into exceptions once shutdown has begun.

    Shutdown cleanup writes runtime state and reaps workers. A second SIGTERM
    landing mid-cleanup would raise a fresh SupervisorShutdown out of that
    work and persist a half-written stop, which is worse than finishing.
    Cleanup is deadline-bounded (SHUTDOWN_TOTAL_BUDGET_SECONDS), so ignoring
    the signal cannot hang: systemd's SIGKILL remains the outer backstop.
    """
    for signum in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(signum, signal.SIG_IGN)
        except (OSError, ValueError):  # not the main thread, or unsupported
            pass


def _supervisor_script_arg_matches(
    part: str,
    *,
    current_script: str,
    current_script_name: str,
    current_script_rel: str,
) -> bool:
    return part == current_script or part == current_script_rel or part.endswith(f"/{current_script_name}")


def supervisor_cmdline_matches_current_script(parts: list[str], proc_cwd: str) -> bool:
    """Is this /proc entry a supervisor for this repository?

    The cwd gate exists to avoid matching a supervisor serving some other
    checkout on the same machine, which is a real thing to guard against. It
    was written as `proc_cwd != str(REPO_ROOT)`, and REPO_ROOT is derived from
    where this file lives. Once the supervisor ran from a pinned release those
    stopped being the same directory:

        proc cwd    /home/lupin/longhao-advisory-ops-platform
        REPO_ROOT   .../.artifacts/releases/orchestrator-<sha>

    The comparison could not come out true, so this returned False for every
    process, and terminate_older_supervisors -- the only caller's caller -- had
    nothing to terminate. It did not start failing; it never had the ability to
    succeed. A second supervisor ran 43 hours alongside the systemd one and was
    found only because someone read `ps`.

    Equality was the wrong shape besides. That orphan's cwd was
    `<repo>/tools/development-orchestrator`, a subdirectory, so even against
    the correct root it would not have matched. The question the gate wants to
    ask is whether the process stands inside this repository, which is what it
    now asks.
    """
    current_script = str(SUPERVISOR_ENTRYPOINT.resolve())
    current_script_name = SUPERVISOR_ENTRYPOINT.name
    current_script_rel = "tools/development-orchestrator/control_plane/runtime/supervisor_runtime.py"
    if not parts or not proc_cwd:
        return False
    if not _path_is_within(Path(proc_cwd), CANONICAL_ROOT):
        return False

    # Only match the actual supervisor process, not a parent wrapper such as
    # `timeout ... python3 tools/development-orchestrator/control_plane/runtime/supervisor_runtime.py` or a shell/nohup launcher.
    executable = Path(parts[0]).name
    if _supervisor_script_arg_matches(
        parts[0],
        current_script=current_script,
        current_script_name=current_script_name,
        current_script_rel=current_script_rel,
    ):
        return True
    if executable.startswith("python") and len(parts) > 1:
        return _supervisor_script_arg_matches(
            parts[1],
            current_script=current_script,
            current_script_name=current_script_name,
            current_script_rel=current_script_rel,
        )
    return False


def supervisor_config_argument(parts: list[str], proc_cwd: str) -> str:
    """The --config a supervisor command line names, resolved to a real path.

    Two supervisors are duplicates when they manage the same machine truth,
    not when they merely run the same code out of the same checkout. The
    default matches parse_args, resolved against the process's own cwd because
    that is what the process itself would have done.
    """
    value = ""
    for index, part in enumerate(parts):
        if part == "--config" and index + 1 < len(parts):
            value = parts[index + 1]
            break
        if part.startswith("--config="):
            value = part.split("=", 1)[1]
            break
    candidate = Path(value or ".orchestrator/config.json")
    if not candidate.is_absolute():
        if not proc_cwd:
            return ""
        candidate = Path(proc_cwd) / candidate
    try:
        return str(candidate.resolve())
    except OSError:
        return str(candidate)


def iter_matching_supervisor_pids() -> list[int]:
    """Live supervisors managing the same machine truth as this process.

    The cwd gate alone answers "is this a supervisor for this repository",
    which is not the same question. test_supervisor_shutdown starts the
    shipped entrypoint against a throwaway config to prove a real SIGTERM
    stops it cleanly. That child is a supervisor, it does stand inside the
    repository, and main() runs terminate_older_supervisors for it -- so it
    found the production supervisor, saw a lower pid, and killed it. Running
    the orchestrator suite took the fleet's supervisor down with it, and the
    pre-merge gate runs that suite on every candidate.

    It left no trace where anyone would look: the child writes its
    supervisor_replaced record through its own throwaway config, so the
    canonical activity log shows none and the guard reads as though it had
    never fired.

    Config identity is the question the guard wants. A supervisor on another
    config manages another state file and another queue, and is not a
    duplicate of anything.
    """
    own_config = supervisor_config_argument(list(sys.argv), os.getcwd())
    matches: list[int] = []
    for proc_dir in Path("/proc").iterdir():
        if not proc_dir.name.isdigit():
            continue
        pid = int(proc_dir.name)
        cmdline_path = proc_dir / "cmdline"
        try:
            raw = cmdline_path.read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        parts = [part.decode("utf-8", errors="ignore") for part in raw.split(b"\x00") if part]
        try:
            proc_cwd = str((proc_dir / "cwd").resolve())
        except OSError:
            proc_cwd = ""
        if not supervisor_cmdline_matches_current_script(parts, proc_cwd):
            continue
        if not own_config or supervisor_config_argument(parts, proc_cwd) != own_config:
            continue
        matches.append(pid)
    return sorted(matches)


def process_start_ticks(pid: int | None) -> int | None:
    """When a process started, in clock ticks since boot, or None.

    Field 22 of /proc/<pid>/stat, counted from after the final ')'. The comm
    field is parenthesised and may itself contain spaces and parentheses, so
    splitting the whole line would let a process named `(a b)` shift every
    offset after it.
    """
    if not pid:
        return None
    try:
        stat_text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    # The remainder after the last ')' begins at field 3 (state), which puts
    # field 22 (starttime) at index 19.
    fields = stat_text.rpartition(")")[2].split()
    if len(fields) < 20:
        return None
    try:
        return int(fields[19])
    except ValueError:
        return None


def supervisor_is_older_than_current(
    candidate_pid: int,
    candidate_start_ticks: int | None,
    current_pid: int,
    current_start_ticks: int | None,
) -> bool:
    """Did `candidate_pid` start before this process did?

    This was `candidate_pid < current_pid`, which reads PID order as start
    order. Linux issues PIDs cyclically up to /proc/sys/kernel/pid_max and
    wraps, and this host has wrapped: processes days old hold PIDs above
    3_000_000 while minutes-old ones sit near 2_000_000. After a wrap a fresh
    supervisor takes a low PID, so `candidate_pid < current_pid` is false for
    every pre-wrap orphan and the guard skips exactly the process it exists to
    terminate. That is the same "a second supervisor ran beside the systemd
    one" this module already documents, reached by a second, independent
    route: the cwd gate was widened to make orphans visible, and then this
    comparison declined to act on them.

    Start order is what the question is actually about, so read it rather than
    infer it. PID order stays the tiebreak for the two cases it can still
    answer -- a shared start tick, and a /proc read that returned nothing.
    """
    if candidate_pid == current_pid:
        return False
    if candidate_start_ticks is None or current_start_ticks is None:
        return candidate_pid < current_pid
    if candidate_start_ticks != current_start_ticks:
        return candidate_start_ticks < current_start_ticks
    return candidate_pid < current_pid


def terminate_older_supervisors(config: dict[str, Any]) -> None:
    current_pid = os.getpid()
    current_start_ticks = process_start_ticks(current_pid)
    terminated: list[int] = []
    for pid in iter_matching_supervisor_pids():
        if not supervisor_is_older_than_current(
            pid, process_start_ticks(pid), current_pid, current_start_ticks
        ):
            continue
        if not pid_is_alive(pid):
            continue
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            continue
        deadline = time.time() + 2.0
        while time.time() < deadline and pid_is_alive(pid):
            time.sleep(0.1)
        if pid_is_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
            deadline = time.time() + 1.0
            while time.time() < deadline and pid_is_alive(pid):
                time.sleep(0.05)
        terminated.append(pid)
    for pid in terminated:
        write_activity_log(
            config,
            {
                "type": "supervisor_replaced",
                "message": f"Terminated older supervisor process {pid} while starting {current_pid}.",
                "old_pid": pid,
                "new_pid": current_pid,
            },
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the local orchestrator supervisor loop.")
    parser.add_argument("--config", default=".orchestrator/config.json")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--no-watch", action="store_true", help="Process the event queue without running watch_events first.")
    parser.add_argument("--replay", action="store_true", help="Pass replay through to watch_events for the first scan.")
    parser.add_argument("--poll-interval", type=float, default=None)
    parser.add_argument("--quiet", action="store_true", help="Suppress terminal heartbeat output.")
    parser.add_argument("--verbose", action="store_true", help="Print active worker and queue details each tick.")
    return parser.parse_args()


def console_log(message: str, *, quiet: bool = False) -> None:
    if quiet:
        return
    timestamp = datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{timestamp}] {message}", flush=True)


def format_runtime_timestamp_local(ts: str | None) -> str:
    dt = parse_runtime_timestamp(ts)
    if dt is None:
        return "-"
    return dt.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _git_capture(repo_root: Path, args: list[str], *, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        text=True,
        capture_output=True,
        timeout=timeout,
    )


def _execution_branch(repo_root: Path, request: DeliveryRequest) -> str:
    """Prefer a task-scoped branch override only when Git accepts it.

    The override is owner-authored (e.g. a successor branch published after a
    CI repair) and names the owner's own in-progress branch. A reviewer
    dispatch for the same task must never inherit it: doing so makes
    `_worktree_for_branch` resolve to the owner's existing, possibly-dirty
    worktree instead of an isolated review workspace (see
    SR-ORCH-REVIEW-WORKTREE-ISOLATION-20260923). Reviewers always get their
    own agent-scoped default branch, which cannot collide with the owner's.
    """
    default_branch = _task_branch(request.agent_id, request.task_id or "")
    if task_role_for_dispatch_reason(request.reason) == "reviewer":
        return default_branch
    metadata = request.metadata if isinstance(request.metadata, dict) else {}
    continued = branch_continued_by_owner(metadata.get("task"))
    if continued is None:
        return default_branch

    result = _git_capture(
        repo_root,
        ["check-ref-format", "--branch", continued],
    )
    if result.returncode != 0:
        return default_branch
    return (result.stdout or "").strip() or default_branch


def _worktree_entries(repo_root: Path) -> list[dict[str, str]]:
    result = _git_capture(repo_root, ["worktree", "list", "--porcelain"])
    if result.returncode != 0:
        return []
    entries: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in result.stdout.splitlines():
        if not line.strip():
            if current:
                entries.append(current)
                current = {}
            continue
        key, _, value = line.partition(" ")
        current[key] = value.strip()
    if current:
        entries.append(current)
    return entries


def _path_is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def _worktree_for_branch(
    repo_root: Path,
    branch: str,
    *,
    exclude: Path | None = None,
    within: Path | None = None,
    exclude_within: Path | None = None,
) -> Path | None:
    ref = f"refs/heads/{branch}"
    excluded = exclude.resolve() if exclude else None
    required_parent = within.resolve() if within else None
    excluded_parent = exclude_within.resolve() if exclude_within else None
    for entry in _worktree_entries(repo_root):
        if entry.get("branch") == ref and entry.get("worktree"):
            # Where it was registered, not where a link that has taken its place leads.
            path = registered_place(Path(entry["worktree"]))
            if excluded is not None and path == excluded:
                continue
            if required_parent is not None and not _path_is_within(path.parent, required_parent):
                continue
            if excluded_parent is not None and _path_is_within(path.parent, excluded_parent):
                continue
            return path
    return None


def _current_branch(path: Path) -> str | None:
    result = _git_capture(path, ["branch", "--show-current"])
    if result.returncode != 0:
        return None
    return (result.stdout or "").strip() or None


def _branch_exists(repo_root: Path, branch: str) -> bool:
    return _git_capture(repo_root, ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"]).returncode == 0


def _remote_branch_exists(repo_root: Path, branch: str) -> bool:
    return _git_capture(repo_root, ["rev-parse", "--verify", "--quiet", f"origin/{branch}"]).returncode == 0


def _worker_worktree_base(config: dict[str, Any], repo_root: Path) -> Path:
    settings = ((config.get("branch_strategy") or {}).get("worker_worktrees") or {})
    raw_root = str(settings.get("root") or ".artifacts/worktrees/auto").strip()
    base = Path(raw_root).expanduser()
    if not base.is_absolute():
        base = repo_root / base
    return base.resolve()


def _worker_worktrees_enabled(config: dict[str, Any]) -> bool:
    settings = ((config.get("branch_strategy") or {}).get("worker_worktrees") or {})
    return settings.get("enabled", True) is not False


def _agent_task_slug(agent_id: str, task_id: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", f"{normalize_agent_id(agent_id)}-{task_id.lower()}").strip("-")


def _candidate_worktree_path(base: Path, agent_id: str, task_id: str, branch: str) -> Path:
    slug = _agent_task_slug(agent_id, task_id)
    candidate = base / slug
    if not candidate.exists():
        return candidate
    if _current_branch(candidate) == branch:
        return candidate
    for index in range(2, 20):
        suffixed = base / f"{slug}-{index}"
        if not suffixed.exists() or _current_branch(suffixed) == branch:
            return suffixed
    return base / f"{slug}-{new_runtime_id('wt')}"


def _owner_override_branch(repo_root: Path, request: DeliveryRequest) -> str | None:
    """The ref a task's owner-authored `execution_branch` override currently names, if valid.

    Mirrors the same `check-ref-format` validation `_execution_branch` applies
    for the owner role.
    """
    metadata = request.metadata if isinstance(request.metadata, dict) else {}
    task = metadata.get("task") if isinstance(metadata.get("task"), dict) else {}
    configured_branch = task.get("execution_branch")
    if not isinstance(configured_branch, str) or not configured_branch.strip():
        return None
    result = _git_capture(
        repo_root,
        ["check-ref-format", "--branch", configured_branch.strip()],
    )
    if result.returncode != 0:
        return None
    return (result.stdout or "").strip() or None


def _reviewer_workspace_base(base: Path) -> Path:
    """Dedicated namespace reviewer workspaces live in, and owner workspaces never do.

    Owner and coordination worktrees are always allocated directly under
    `base` (see `_candidate_worktree_path`, `_candidate_coordination_worktree_path`);
    neither one ever descends into a `review/` subdirectory. Giving reviewers
    their own subtree therefore rules out ever landing on an owner's path by
    construction, instead of by comparing branch names or directory slugs
    after the fact and hoping every edge case was enumerated -- the exact
    class of bug this closed, reopened, and closed again (see
    SR-ORCH-REVIEW-WORKTREE-ISOLATION-20260923 F1, F1.a, F1.b): an owner's
    `execution_branch` override is an arbitrary Git ref an owner can (by
    coincidence or design) set equal to whatever name a reviewer-branch
    picker would ever choose. No name comparison can close that off for
    good; a disjoint namespace does.
    """
    return base / "review"


def _reviewer_owner_branch(repo_root: Path, request: DeliveryRequest) -> str:
    """The branch the task's *owner* is actually working from.

    Used only as a last-resort source of commit content when the task has no
    `candidate_sha` pinned yet -- never to pick the reviewer's own worktree
    path or branch, and never surfaced verbatim in reviewer-facing metadata
    or messages (see `_reviewer_candidate_commit`, which resolves this down
    to a commit before it goes anywhere near reviewer output).
    """
    metadata = request.metadata if isinstance(request.metadata, dict) else {}
    task = metadata.get("task") if isinstance(metadata.get("task"), dict) else {}
    owner_agent = str(task.get("owner") or "").strip() or request.agent_id
    default_branch = _task_branch(owner_agent, request.task_id or "")
    return _owner_override_branch(repo_root, request) or default_branch


def _reviewer_candidate_commit(
    repo_root: Path, request: DeliveryRequest, owner_branch: str
) -> tuple[str, bool]:
    """Resolve the exact, immutable commit a reviewer dispatch must examine.

    Prefers the owner's pinned `candidate_sha` handoff -- the same value the
    wake-up prompt's review guardrails already tell the reviewer to check
    `git rev-parse HEAD` against (see `watch_events.render_wakeup_message`).
    All worktrees of one repository share a single object database, so any
    commit any worktree has made -- pushed or not -- is resolvable here
    without a network fetch. Falls back to the current tip of the owner's
    branch only when no candidate has been pinned yet.

    Returns `(commit, pin_unresolvable)`. `pin_unresolvable` is True only
    when the task pinned an explicit `candidate_sha` that could not be
    resolved locally even after an attempted `git fetch origin` for that
    exact object -- in that case `commit` is the pinned SHA itself (not "",
    and never a substituted owner-branch tip), so callers can report the
    locked candidate's identity instead of silently reviewing something
    else (see SR-ORCH-REVIEW-WORKTREE-ISOLATION-20260923 R3-N2). When no
    candidate is pinned at all and the owner branch also doesn't resolve,
    `commit` is "" and `pin_unresolvable` is False.
    """
    metadata = request.metadata if isinstance(request.metadata, dict) else {}
    task = metadata.get("task") if isinstance(metadata.get("task"), dict) else {}
    raw_sha = task.get("candidate_sha")
    if isinstance(raw_sha, str) and raw_sha.strip() and raw_sha.strip().lower() != "not_applicable":
        pinned = raw_sha.strip()
        result = _git_capture(repo_root, ["rev-parse", "--verify", "--quiet", f"{pinned}^{{commit}}"])
        resolved = (result.stdout or "").strip()
        if result.returncode == 0 and resolved:
            return resolved, False
        _git_capture(repo_root, ["fetch", "origin", pinned], timeout=60.0)
        result = _git_capture(repo_root, ["rev-parse", "--verify", "--quiet", f"{pinned}^{{commit}}"])
        resolved = (result.stdout or "").strip()
        if result.returncode == 0 and resolved:
            return resolved, False
        return pinned, True
    for ref in (f"refs/heads/{owner_branch}", f"refs/remotes/origin/{owner_branch}"):
        result = _git_capture(repo_root, ["rev-parse", "--verify", "--quiet", ref])
        resolved = (result.stdout or "").strip()
        if result.returncode == 0 and resolved:
            return resolved, False
    return "", False


def _current_commit(path: Path) -> str | None:
    result = _git_capture(path, ["rev-parse", "--verify", "--quiet", "HEAD"])
    value = (result.stdout or "").strip()
    return value if result.returncode == 0 and value else None


def _worktree_is_dirty(path: Path) -> bool:
    result = _git_capture(path, ["status", "--porcelain"])
    return result.returncode != 0 or bool((result.stdout or "").strip())


def _reusable_review_worktree(path: Path, commit: str) -> bool:
    """True only when `path` is still exactly what a fresh reviewer allocation would be.

    Detached at `commit`, clean, and -- critically -- still detached (no
    branch checked out). A path that used to satisfy the commit/clean checks
    but has since had a branch attached (e.g. an owner's `execution_branch`
    override coincidentally checked out there, or any other drift) is no
    longer safe to hand back as "the reviewer's existing workspace": a
    branch ref there is exactly what let an owner's branch lookup steal it
    back before (see SR-ORCH-REVIEW-WORKTREE-ISOLATION-20260923 R3-N1). Such
    a path is left untouched and a fresh one is allocated instead.
    """
    return (
        _current_commit(path) == commit
        and not _worktree_is_dirty(path)
        and _current_branch(path) is None
    )


def _candidate_reviewer_worktree_path(review_base: Path, agent_id: str, task_id: str, commit: str) -> Path:
    """Pick a path for a reviewer's detached workspace, reusing a clean one already on `commit`.

    Never resets or force-checks-out an existing path: if something already
    occupies the natural slug and isn't already a clean, still-detached
    checkout of this exact commit (e.g. earlier drift/WIP, or a branch
    checked out there, left by a prior review round), a fresh,
    distinctly-suffixed path is allocated instead -- the existing workspace
    is left untouched (see SR-ORCH-REVIEW-WORKTREE-ISOLATION-20260923).
    """
    slug = f"{_agent_task_slug(agent_id, task_id)}-{commit[:12]}"
    candidate = review_base / slug
    if not candidate.exists() or _reusable_review_worktree(candidate, commit):
        return candidate
    for index in range(2, 20):
        suffixed = review_base / f"{slug}-{index}"
        if not suffixed.exists() or _reusable_review_worktree(suffixed, commit):
            return suffixed
    return review_base / f"{slug}-{new_runtime_id('rev')}"


def ensure_reviewer_review_workspace(
    config: dict[str, Any],
    repo_root: Path,
    request: DeliveryRequest,
    base: Path,
    base_branch: str,
) -> tuple[Path, str | None, str | None, str | None]:
    """Give a reviewer a workspace that can never be -- or become -- the owner's.

    Detached at the resolved candidate commit, inside a namespace
    (`_reviewer_workspace_base`) the owner's own path allocator can never
    write into. No branch is ever checked out here, so there is no ref for a
    future owner override to coincidentally collide with.
    """
    owner_branch = _reviewer_owner_branch(repo_root, request)
    commit, pin_unresolvable = _reviewer_candidate_commit(repo_root, request, owner_branch)
    if pin_unresolvable:
        # A candidate_sha was explicitly pinned but no local object (even
        # after `git fetch origin`) matches it. Never substitute the owner's
        # branch tip for a present, locked candidate -- that would silently
        # review the wrong commit under the pinned SHA's name (see
        # SR-ORCH-REVIEW-WORKTREE-ISOLATION-20260923 R3-N2). Report the
        # exact identity we could not provision and fail this dispatch.
        write_activity_log(
            config,
            {
                "type": "worker_workspace_fallback",
                "task_id": request.task_id,
                "target_agent": display_name_for(config, request.agent_id),
                "message": (
                    f"Pinned reviewer candidate_sha `{commit}` could not be resolved locally or via "
                    "`git fetch origin`; refusing to substitute the owner branch tip. Falling back to "
                    f"canonical workspace. owner_branch={owner_branch}"
                ),
            },
        )
        return repo_root, commit, base_branch, "unresolvable_pinned_candidate"
    if not commit:
        write_activity_log(
            config,
            {
                "type": "worker_workspace_fallback",
                "task_id": request.task_id,
                "target_agent": display_name_for(config, request.agent_id),
                "message": (
                    "Could not resolve any locally-reachable commit for reviewer candidate; "
                    f"falling back to canonical workspace. owner_branch={owner_branch}"
                ),
            },
        )
        return repo_root, None, base_branch, "fallback_canonical"

    review_base = _reviewer_workspace_base(base)
    review_base.mkdir(parents=True, exist_ok=True)
    destination = _candidate_reviewer_worktree_path(review_base, request.agent_id, request.task_id or "", commit)
    if _is_git_worktree(destination) and _reusable_review_worktree(destination, commit):
        return registered_place(destination), commit, base_branch, "existing_review_worktree"

    result = _git_capture(repo_root, ["worktree", "add", "--detach", str(destination), commit], timeout=90.0)
    if result.returncode != 0:
        write_activity_log(
            config,
            {
                "type": "worker_workspace_fallback",
                "task_id": request.task_id,
                "target_agent": display_name_for(config, request.agent_id),
                "message": (
                    "Could not create isolated reviewer worktree; falling back to canonical workspace. "
                    f"commit={commit} stderr={(result.stderr or result.stdout or '').strip()}"
                ),
            },
        )
        return repo_root, commit, base_branch, "fallback_canonical"
    _provision_worktree_node_modules(repo_root, destination)
    return destination.resolve(), commit, base_branch, "created_review_worktree"


def _coordination_workspace_key(request: DeliveryRequest) -> str:
    metadata = request.metadata if isinstance(request.metadata, dict) else {}
    chair_review = metadata.get("chair_review") if isinstance(metadata.get("chair_review"), dict) else {}
    raw = (
        metadata.get("workspace_key")
        or metadata.get("coordination_workspace_key")
        or chair_review.get("reason")
        or request.reason
        or "coordination"
    )
    slug = re.sub(r"[^a-z0-9._-]+", "-", str(raw).lower()).strip("-")
    return slug or "coordination"


def _is_git_worktree(path: Path) -> bool:
    if not path.is_dir():
        return False
    result = _git_capture(path, ["rev-parse", "--is-inside-work-tree"])
    return result.returncode == 0 and (result.stdout or "").strip() == "true"


def _candidate_coordination_worktree_path(base: Path, agent_id: str, workspace_key: str) -> Path:
    slug = re.sub(
        r"[^a-z0-9._-]+",
        "-",
        f"{normalize_agent_id(agent_id)}-coordination-{workspace_key}",
    ).strip("-")
    candidate = base / slug
    if not candidate.exists() or _is_git_worktree(candidate):
        return candidate
    for index in range(2, 20):
        suffixed = base / f"{slug}-{index}"
        if not suffixed.exists() or _is_git_worktree(suffixed):
            return suffixed
    return base / f"{slug}-{new_runtime_id('wt')}"


def ensure_coordination_workspace(
    config: dict[str, Any],
    request: DeliveryRequest,
) -> tuple[Path, str | None, str | None, str | None]:
    repo_root = config_path(config, "status_file").parents[0].resolve()
    base_branch = str(
        ((config.get("branch_strategy") or {}).get("worker_worktrees") or {}).get("coordination_base_branch")
        or "dev"
    )
    base = _worker_worktree_base(config, repo_root)
    base.mkdir(parents=True, exist_ok=True)
    workspace_key = _coordination_workspace_key(request)
    destination = _candidate_coordination_worktree_path(base, request.agent_id, workspace_key)
    if _is_git_worktree(destination):
        _provision_worktree_node_modules(repo_root, destination)
        return registered_place(destination), None, base_branch, "existing_coordination_worktree"

    base_ref = f"origin/{base_branch}" if _remote_branch_exists(repo_root, base_branch) else base_branch
    result = _git_capture(
        repo_root,
        ["worktree", "add", "--detach", str(destination), base_ref],
        timeout=90.0,
    )
    if result.returncode != 0:
        write_activity_log(
            config,
            {
                "type": "worker_workspace_fallback",
                "task_id": request.task_id,
                "target_agent": display_name_for(config, request.agent_id),
                "message": (
                    "Could not create isolated coordination worktree; falling back to canonical workspace. "
                    f"key={workspace_key} stderr={(result.stderr or result.stdout or '').strip()}"
                ),
            },
        )
        return repo_root, None, base_branch, "fallback_canonical"
    _provision_worktree_node_modules(repo_root, destination)
    return destination.resolve(), None, base_branch, "created_coordination_worktree"


def _provision_worktree_node_modules(repo_root: Path, destination: Path) -> None:
    """Symlink node_modules from the canonical checkout into a fresh task worktree.

    Worktrees start empty of node_modules (gitignored) and nothing else provisioned
    them, so a worker that didn't run a slow `pnpm install` itself failed tsc/next
    build at closeout → task stranded `blocked`. pnpm's content-addressable store is
    shared, so symlinks resolve correctly and cost nothing. Best-effort: never raises.
    See fix/orchestrator-rca-worktree-nm-and-unblock-recursion.
    """
    try:
        if destination.resolve() == repo_root.resolve():
            return  # canonical fallback already has node_modules
        src_root = repo_root / "node_modules"
        if src_root.is_dir():
            dst_root = destination / "node_modules"
            if not dst_root.exists():
                try:
                    dst_root.symlink_to(src_root)
                except OSError:
                    pass
        for parent in ("apps", "packages"):
            base = repo_root / parent
            if not base.is_dir():
                continue
            for pkg in base.iterdir():
                src = pkg / "node_modules"
                if not src.is_dir():
                    continue
                dst = destination / parent / pkg.name / "node_modules"
                if dst.parent.is_dir() and not dst.exists():
                    try:
                        dst.symlink_to(src)
                    except OSError:
                        pass
    except Exception:
        pass


def ensure_execution_workspace(
    config: dict[str, Any],
    request: DeliveryRequest,
    routing: Any | None,
) -> tuple[Path, str | None, str | None, str | None]:
    repo_root = config_path(config, "status_file").parents[0].resolve()
    mode = str((request.metadata or {}).get("mode") or "").strip().lower()
    if not _worker_worktrees_enabled(config):
        return repo_root, None, None, None
    if mode == "coordination":
        workspace, branch, base_branch, source = ensure_coordination_workspace(config, request)
        _provision_worktree_node_modules(repo_root, workspace)
        return workspace, branch, base_branch, source
    is_reviewer = task_role_for_dispatch_reason(request.reason) == "reviewer"
    candidate = (task_given_to({"metadata": request.metadata}) or {}).get("candidate_sha")
    # A locked candidate is reviewed in a checkout of its own, also on a planning card.
    if not request.task_id or mode == "planning" and not (is_reviewer and candidate not in (None, "", "not_applicable")):
        return repo_root, None, None, None

    base_branch = routing.base_branch if routing else "dev"
    base = _worker_worktree_base(config, repo_root)

    if is_reviewer:
        return ensure_reviewer_review_workspace(config, repo_root, request, base, base_branch)

    branch = _execution_branch(repo_root, request)
    # Never let an owner's branch lookup resolve into the reviewer namespace:
    # if a reviewer workspace has drifted onto a branch that happens to equal
    # the owner's execution_branch override, it must stay the reviewer's --
    # not get claimed here as the owner's "existing_worktree" (see
    # SR-ORCH-REVIEW-WORKTREE-ISOLATION-20260923 R3-N1).
    existing = _worktree_for_branch(
        repo_root,
        branch,
        exclude=repo_root,
        within=base,
        exclude_within=_reviewer_workspace_base(base),
    )
    if existing is not None:
        return existing, branch, base_branch, "existing_worktree"

    base.mkdir(parents=True, exist_ok=True)
    destination = _candidate_worktree_path(base, request.agent_id, request.task_id, branch)
    if destination.exists() and _current_branch(destination) == branch:
        # Not where a link there leads: that is someone else's place, or the main checkout.
        return registered_place(destination), branch, base_branch, "existing_path"

    branch_checked_out = _worktree_for_branch(repo_root, branch) is not None
    if _branch_exists(repo_root, branch):
        command = ["worktree", "add"]
        if branch_checked_out:
            command.append("--force")
        command.extend([str(destination), branch])
    elif _remote_branch_exists(repo_root, branch):
        command = ["worktree", "add", "-b", branch, str(destination), f"origin/{branch}"]
    else:
        base_ref = f"origin/{base_branch}" if _remote_branch_exists(repo_root, base_branch) else base_branch
        command = ["worktree", "add", "-b", branch, str(destination), base_ref]
    result = _git_capture(repo_root, command, timeout=90.0)
    if result.returncode != 0:
        write_activity_log(
            config,
            {
                "type": "worker_workspace_fallback",
                "task_id": request.task_id,
                "target_agent": display_name_for(config, request.agent_id),
                "message": (
                    "Could not create isolated worker worktree; falling back to canonical workspace. "
                    f"branch={branch} stderr={(result.stderr or result.stdout or '').strip()}"
                ),
            },
        )
        return repo_root, branch, base_branch, "fallback_canonical"
    _provision_worktree_node_modules(repo_root, destination)
    return destination.resolve(), branch, base_branch, "created_worktree"


def attach_workspace_metadata(
    config: dict[str, Any],
    request: DeliveryRequest,
    workspace_root: Path,
    branch: str | None,
    base_branch: str | None,
    workspace_source: str | None,
) -> None:
    canonical_root = config_path(config, "status_file").parents[0].resolve()
    request.metadata = dict(request.metadata or {})
    request.metadata["workspace_root"] = str(workspace_root)
    request.metadata["canonical_root"] = str(canonical_root)
    if branch:
        request.metadata["task_branch"] = branch
    if base_branch:
        request.metadata["base_branch"] = base_branch
    if workspace_source:
        request.metadata["workspace_source"] = workspace_source

    mode = str(request.metadata.get("mode") or "").strip().lower()
    vm_restriction_notice = (
        "- VM restriction: supervisor/workers may run repository checks, but must not start product "
        "development servers, preview/browser test servers, or Docker Compose infrastructure here. "
        "Do not run `pnpm exec playwright`, `playwright test`, `pnpm dev`, or `docker compose`; "
        "if a task requires a running environment, record the concrete blocker instead.\n"
    )
    is_reviewer = task_role_for_dispatch_reason(request.reason) == "reviewer"
    status_cli = task_board_cli_path()
    task_payload = request.metadata.get("task")
    task_payload = task_payload if isinstance(task_payload, dict) else {}
    review_request = task_payload.get("acceptance_review_request")
    acceptance_review_notice = ""
    if request.metadata.get("dispatch_access") == "evidence_only" and not is_reviewer:
        acceptance_review_notice = (
            "\nAcceptance evidence only. The original write scopes are historical. "
            "Do not edit product sources, create a candidate, or grant approval. "
            f"Verify the exact merged SHA {request.metadata['dispatch_merge_sha']} "
            "and record only observed evidence via the task CLI. Request review for source defects.\n"
        )
    if is_reviewer and is_failed_evidence_request(review_request):
        snapshot = request.metadata["failed_evidence_snapshot"]
        # The generic candidate prompt tells reviewers to approve or reopen.
        # Neither command is a disposition of failed evidence.
        request.message = (
            f"請先讀 AI_COLLABORATION_GUIDE.md §0.7 和 `{status_cli} show {request.task_id}` 的原卡。"
            "本次只讀獨審失敗證據。核對工具候選與固定產品版本、原件及逐項結果，列清工具修正與證據缺件。"
            "不得修改程式、重派、核准、退回候選、變更阻塞或登錄驗收。\n"
            f"請求理由為 {review_request['reason']}，證據在 {review_request['evidence_ref']}。\n"
            f"將 ACCEPTANCE_REVIEW_SNAPSHOT_JSON 設為 `{json.dumps(snapshot, sort_keys=True)}`，"
            f"使用 `{status_cli} decline-acceptance-review {request.task_id} {review_request['request_id']} "
            "'<逐項結論與證據位置>'` 記錄結論。只結清這次審查請求，保留失敗與原阻塞。"
        )
    elif is_reviewer and isinstance(review_request, dict) and review_request.get("state") == "pending":
        snapshot = {key: review_request[key] for key in (
            "task_id", "candidate_sha", "candidate_generation", "reviewed_sha", "merge_sha", "reviewer"
        )}
        acceptance_review_notice = (
            "\nAcceptance reviewer decision (original task only):\n"
            f"- Request `{review_request['request_id']}`: {review_request['reason']}\n"
            f"- Evidence: `{review_request['evidence_ref']}`. Review the frozen candidate read-only; "
            "do not edit, commit, push, switch branches or approve it again.\n"
            f"- Set `ACCEPTANCE_REVIEW_SNAPSHOT_JSON` to `{json.dumps(snapshot, sort_keys=True)}` "
            f"and `ACCEPTANCE_REVIEW_REQUEST_ID` to `{review_request['request_id']}` for your decision.\n"
            f"- If source repair is required, use existing `reopen {request.task_id} <findings>`; "
            f"otherwise use `decline-acceptance-review {request.task_id} {review_request['request_id']} <reason>`. "
            "Only the assigned reviewer decides; the request grants no acceptance credit.\n"
        )
    if (
        request.task_id
        and is_reviewer
        and task_is_noncanonical_report(task_payload)
        and workspace_root == canonical_root
    ):
        # No Git candidate exists to isolate for an explicit
        # `mutates_canonical=false` report/verification review --
        # `workspace_source` is `fallback_canonical` by construction here,
        # not a provisioning failure. Say so honestly instead of reusing the
        # "isolated review workspace could not be created" wording below
        # (see SR-ORCH-REVIEW-WORKTREE-ISOLATION-20260923 R5-N1). If the
        # report task's owner branch happens to exist, `_reviewer_candidate_commit`
        # resolves a real commit and this task gets an actual isolated
        # worktree instead (`workspace_root != canonical_root`); that case
        # falls through to the ordinary isolated-workspace notice below
        # rather than falsely claiming "canonical workspace" here (see
        # SR-ORCH-REVIEW-WORKTREE-ISOLATION-20260923 R6-N2).
        notice = (
            "\n\nSupervisor-assigned workspace:\n"
            f"- Worker cwd: `{workspace_root}` (canonical workspace; this is a report/evidence review "
            "with no Git candidate to isolate).\n"
            f"- Canonical machine-truth root: `{canonical_root}`.\n"
            "- Do not `git switch` the canonical root for task code.\n"
            f"{vm_restriction_notice}"
        )
    elif request.task_id and is_reviewer and workspace_source == "unresolvable_pinned_candidate":
        # The task locked a candidate_sha we could not resolve to any local
        # object (see `_reviewer_candidate_commit`). Report that honestly
        # instead of quietly handing back some other commit under the
        # locked SHA's name (see SR-ORCH-REVIEW-WORKTREE-ISOLATION-20260923
        # R3-N2).
        notice = (
            "\n\nSupervisor-assigned workspace:\n"
            f"- Worker cwd: `{workspace_root}` (canonical workspace fallback; locked candidate could not "
            "be provisioned).\n"
            f"- Locked candidate `{branch}` is not resolvable in this repository, even after an "
            "attempted `git fetch origin` -- do NOT review this workspace's HEAD as if it were that "
            "candidate. Report `blocker`/`progress` and wait for the object to become available.\n"
            f"- Canonical machine-truth root: `{canonical_root}`.\n"
            "- Do not `git switch` the canonical root for task code.\n"
            f"{vm_restriction_notice}"
        )
    elif request.task_id and is_reviewer and workspace_root != canonical_root:
        # `branch` is actually the resolved candidate commit here (see
        # `ensure_reviewer_review_workspace`) -- no branch is ever checked
        # out in a reviewer workspace, so the prompt must say so honestly
        # instead of implying a branch exists to `git switch` to (see
        # SR-ORCH-REVIEW-WORKTREE-ISOLATION-20260923).
        notice = (
            "\n\nSupervisor-assigned workspace:\n"
            f"- Worker cwd: `{workspace_root}` (isolated, detached review workspace).\n"
            f"- Reviewing candidate `{branch}`; no branch is checked out here -- do not `git switch`.\n"
            f"- Canonical machine-truth root: `{canonical_root}`.\n"
            f"- Use `{status_cli}` for state changes; it runs current release code and writes through "
            "`ORCH_STATUS_ROOT` / `AI_STATUS_ROOT` to canonical machine truth.\n"
            f"{vm_restriction_notice}"
        )
    elif request.task_id and is_reviewer and workspace_root == canonical_root:
        notice = (
            "\n\nSupervisor-assigned workspace:\n"
            f"- Worker cwd: `{workspace_root}` (canonical workspace fallback; isolated review workspace "
            "could not be created).\n"
            f"- Canonical machine-truth root: `{canonical_root}`.\n"
            "- Do not `git switch` the canonical root for task code.\n"
            f"{vm_restriction_notice}"
        )
    elif request.task_id and (branch or acceptance_review_notice):
        if workspace_root == canonical_root:
            workspace_line = (
                f"- Worker cwd: `{workspace_root}` (canonical workspace fallback; avoid switching it to another task branch)."
            )
        else:
            workspace_line = f"- Worker cwd: `{workspace_root}` (isolated task worktree)."
        branch_line = f"- Task branch: `{branch}` from base `{base_branch or 'dev'}`.\n" if branch else ""
        notice = (
            "\n\nSupervisor-assigned workspace:\n"
            f"{workspace_line}\n"
            f"{branch_line}"
            f"- Canonical machine-truth root: `{canonical_root}`.\n"
            f"- Use `{status_cli}` for state changes; it runs current release code and writes through "
            "`ORCH_STATUS_ROOT` / `AI_STATUS_ROOT` to canonical machine truth.\n"
            "- Do not `git switch` the canonical root for task code; use the assigned cwd/branch.\n"
            f"{vm_restriction_notice}"
        )
    elif mode == "coordination" and workspace_root != canonical_root:
        notice = (
            "\n\nSupervisor-assigned workspace:\n"
            f"- Worker cwd: `{workspace_root}` (isolated coordination worktree).\n"
            f"- Canonical machine-truth root: `{canonical_root}`.\n"
            "- Read/write machine truth through the absolute canonical paths above or `ORCH_STATUS_ROOT`; "
            "do not infer live status from this worktree's checked-out copy.\n"
            "- Do not edit product code from a coordination run.\n"
            f"{vm_restriction_notice}"
        )
    else:
        return
    # Retries reconstruct `request` from a worker's `request_snapshot`
    # (`request_for_worker` -> `retry_due_workers`), which already carries a
    # previously-rendered notice for whatever workspace that earlier attempt
    # was assigned. `ensure_execution_workspace` may legitimately reallocate
    # a *different* workspace this time (e.g. the prior reviewer checkout
    # went dirty or had a branch attached, see `_reusable_review_worktree`).
    # Always replace any prior notice with the one reflecting the current
    # allocation instead of leaving a stale heading/path/branch in place
    # (see SR-ORCH-REVIEW-WORKTREE-ISOLATION-20260923 R6-N1).
    marker = "\n\nSupervisor-assigned workspace:"
    marker_index = request.message.find(marker)
    base_message = request.message[:marker_index] if marker_index != -1 else request.message
    request.message = base_message.rstrip() + notice + acceptance_review_notice


def summarize_runtime(state: dict[str, Any], approval_state: dict[str, Any]) -> dict[str, Any]:
    workers = state.get("workers", {}) or {}
    queue_events = state.get("queue", {}).get("events", {}) or {}
    pending_approvals = pending_approval_items(approval_state)
    active_workers = [
        {
            "run_id": run_id,
            "task_id": worker.get("task_id"),
            "agent_id": worker.get("agent_id"),
            "provider": worker.get("provider"),
            "status": worker.get("status"),
        }
        for run_id, worker in workers.items()
        if is_active_worker(worker)
    ]
    queue_items = [
        {
            "event_id": event_id,
            "status": record.get("status"),
            "run_id": record.get("run_id"),
            "error": record.get("error"),
        }
        for event_id, record in queue_events.items()
        if str(record.get("status") or "") not in {"completed", "done"}
    ]
    return {
        "active_worker_count": len(active_workers),
        "queue_count": len(queue_items),
        "pending_approval_count": len(pending_approvals),
        "active_workers": active_workers,
        "queue_items": queue_items,
    }


def _approvals_of_run(items: list[dict[str, Any]], worker: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The entries about this attempt, in the order of the queue, whichever of its names they give."""
    names = names_of_run(worker)
    return [item for item in items if item.get("worker_run_id") in names]


def safe_load_approval_state(config: dict[str, Any]) -> dict[str, Any]:
    try:
        state = load_approval_state(config)
    except KeyError:
        return {"pending": [], "history": []}
    pending = [item for item in (state.get("pending", []) or []) if item.get("status") == "pending"]
    return {
        **state,
        "pending": pending,
        "history": state.get("history", []) or [],
    }


def log_runtime_summary(
    state: dict[str, Any],
    approval_state: dict[str, Any],
    *,
    changed: bool,
    quiet: bool,
    verbose: bool,
    previous_heartbeat: str | None = None,
    warn_after_seconds: float = 10.0,
    once: bool = False,
) -> None:
    summary = summarize_runtime(state, approval_state)
    heartbeat = (
        state.get("supervisor", {}).get("last_heartbeat_at")
        or "-"
    )
    heartbeat_local = format_runtime_timestamp_local(heartbeat if heartbeat != "-" else None)
    lag_seconds = heartbeat_lag_seconds(previous_heartbeat, heartbeat)
    lag_summary = f"{lag_seconds:.1f}s" if lag_seconds is not None else "-"
    mode = "once" if once else "tick"
    console_log(
        (
            f"supervisor {mode}: heartbeat={heartbeat_local} lag={lag_summary} changed={'yes' if changed else 'no'} "
            f"queue={summary['queue_count']} "
            f"approvals={summary['pending_approval_count']} "
            f"active_workers={summary['active_worker_count']}"
        ),
        quiet=quiet,
    )
    if lag_seconds is not None and lag_seconds > warn_after_seconds:
        console_log(
            f"WARNING heartbeat lag exceeded threshold: {lag_seconds:.1f}s > {warn_after_seconds:.1f}s",
            quiet=quiet,
        )
    if not verbose or quiet:
        return
    console_log(f"heartbeat: {heartbeat_local} (utc={heartbeat}, lag={lag_summary})", quiet=quiet)
    if summary["active_workers"]:
        details = ", ".join(
            f"{item['agent_id'] or item['provider']}:{item['task_id']}({item['status']})"
            for item in summary["active_workers"]
        )
        console_log(f"active workers: {details}", quiet=quiet)
    else:
        console_log("active workers: none", quiet=quiet)
    if summary["queue_items"]:
        details = ", ".join(
            f"{item['event_id']}({item['status']})"
            for item in summary["queue_items"]
        )
        console_log(f"queue: {details}", quiet=quiet)
    else:
        console_log("queue: empty", quiet=quiet)


def desired_focus_mode_from_status(status: dict[str, Any]) -> str:
    execution_mode = str(status.get("execution_mode") or "").strip()
    if execution_mode == "discussion_planning":
        return "planning"
    return "execution"


def runtime_mode_for_snapshot(reason: str | None, metadata: dict[str, Any] | None) -> str:
    metadata = metadata or {}
    explicit = str(metadata.get("mode") or "").strip().lower()
    if explicit in MODE_BUCKETS:
        return explicit
    normalized_reason = str(reason or "").strip().lower()
    if normalized_reason.startswith("planning:"):
        return "planning"
    if normalized_reason.startswith("coordination:"):
        return "coordination"
    return "execution"


def worker_runtime_mode(worker: dict[str, Any]) -> str:
    snapshot = dict(worker.get("request_snapshot", {}) or {})
    return runtime_mode_for_snapshot(snapshot.get("reason"), snapshot.get("metadata"))


def update_supervisor_mode_metadata(
    state: dict[str, Any],
    *,
    focus_mode: str,
    heartbeat_at: str,
) -> None:
    supervisor_state = state.setdefault("supervisor", {})
    previous_focus = str(supervisor_state.get("focus_mode") or "").strip()
    supervisor_state["focus_mode"] = focus_mode
    supervisor_state["mode_status"] = "active"
    supervisor_state.setdefault("mode_switch_requested", None)
    if previous_focus and previous_focus != focus_mode:
        supervisor_state["last_mode_switch_at"] = heartbeat_at

    occupancy = {
        "planning": {"running": 0, "pending": 0, "queued": 0},
        "execution": {"running": 0, "pending": 0, "queued": 0},
        "coordination": {"running": 0, "pending": 0, "queued": 0},
    }

    for worker in state.get("workers", {}).values():
        worker_status = str(worker.get("status") or "")
        if worker_status not in ACTIVE_RUNTIME_STATUSES:
            continue
        snapshot = dict(worker.get("request_snapshot", {}) or {})
        bucket = runtime_mode_for_snapshot(snapshot.get("reason"), snapshot.get("metadata"))
        occupancy.setdefault(bucket, {"running": 0, "pending": 0, "queued": 0})
        occupancy[bucket]["pending" if worker_status == "suspended_approval" else "running"] += 1

    active_event_ids = active_worker_queue_event_ids(state, ACTIVE_RUNTIME_STATUSES)
    for event_id, record in state.get("queue", {}).get("events", {}).items():
        if event_id in active_event_ids:
            continue
        queue_status = str(record.get("status") or "").strip().lower()
        if queue_status in {"completed", "failed", "done"}:
            continue
        bucket = str(record.get("mode") or "execution").strip().lower()
        if bucket not in occupancy:
            bucket = "execution"
        if queue_status == "queued":
            occupancy[bucket]["queued"] += 1
        else:
            occupancy[bucket]["pending"] += 1

    supervisor_state["mode_occupancy"] = occupancy


def mark_supervisor_stopped(
    config: dict[str, Any],
    *,
    reason: str,
    signum: int | None = None,
    terminate_workers: bool = True,
) -> bool:
    stopped_at = utc_now()
    message = f"Supervisor stopped before worker completed: {reason}"
    changed = False
    try:
        state = load_runtime_state(config)
    except Exception as exc:
        console_log(f"unable to load runtime state during supervisor shutdown: {exc}", quiet=SUPERVISOR_LOG_QUIET)
        return False

    supervisor_state = state.setdefault("supervisor", {})
    previous_pid = supervisor_state.get("pid")
    supervisor_state["last_pid"] = previous_pid
    supervisor_state["pid"] = None
    supervisor_state["lifecycle"] = "stopped"
    supervisor_state["mode_status"] = "stopped"
    supervisor_state["stopped_at"] = stopped_at
    supervisor_state["stop_reason"] = reason
    if signum is not None:
        supervisor_state["stop_signal"] = signum
    changed = True

    active_statuses = set(ACTIVE_RUNTIME_STATUSES)
    doomed_pids: list[int] = []
    for worker in state.setdefault("workers", {}).values():
        status = str(worker.get("status") or "")
        if status not in active_statuses:
            continue
        if worker.get("delivery_phase") == "delivering":
            # Whether this launch produced a process is unknown, and there is no
            # PID to stop. Stopping the supervisor does not answer that question.
            worker["supervisor_stopped_at"] = stopped_at
            changed = True
            continue
        mark_delivery_unsettled(worker)
        worker["previous_status"] = status
        worker["status"] = "interrupted"
        worker["last_event_at"] = stopped_at
        worker["last_error"] = message
        worker["interrupted_by"] = "supervisor_shutdown"
        worker["supervisor_stopped_at"] = stopped_at
        if worker.get("pid"):
            worker["stopped_pid"] = worker.get("pid")
            doomed_pids.append(int(worker["pid"]))
        worker["pid"] = None
        queue_event_id = worker.get("queue_event_id")
        if queue_event_id:
            record = queue_status(state, str(queue_event_id))
            if str(record.get("status") or "") not in {"completed", "failed", "done"}:
                record["status"] = "failed"
                record["processed_at"] = stopped_at
                record["error"] = message
        changed = True

    # One overlapped sweep instead of a serial grace period per worker, so a
    # full fleet costs ~1s of the stop budget rather than ~12s.
    if terminate_workers and doomed_pids:
        terminate_worker_pids(doomed_pids)

    chair = state.setdefault("chair_review", {})
    active_review = chair.get("active_review")
    if active_review:
        queue_event_id = active_review.get("queue_event_id")
        if queue_event_id:
            record = queue_status(state, str(queue_event_id))
            if str(record.get("status") or "") not in {"completed", "failed", "done"}:
                record["status"] = "failed"
                record["processed_at"] = stopped_at
                record["error"] = f"Supervisor stopped before chair review completed: {reason}"
        chair["interrupted_review"] = {
            **dict(active_review),
            "interrupted_at": stopped_at,
            "interruption_reason": reason,
        }
        chair["active_review"] = None
        changed = True

    update_supervisor_mode_metadata(
        state,
        focus_mode=str(supervisor_state.get("focus_mode") or "execution"),
        heartbeat_at=stopped_at,
    )
    supervisor_state["lifecycle"] = "stopped"
    supervisor_state["mode_status"] = "stopped"
    supervisor_state["pid"] = None

    try:
        save_runtime_state(config, state)
        write_activity_log(
            config,
            {
                "type": "supervisor_stopped",
                "message": f"Supervisor stopped cleanly: {reason}",
                "old_pid": previous_pid,
                "stopped_at": stopped_at,
                "signal": signum,
            },
        )
    except Exception as exc:
        console_log(f"unable to save runtime state during supervisor shutdown: {exc}", quiet=SUPERVISOR_LOG_QUIET)
        return False
    return changed


def planning_primary_file(workspace: Path, status: dict[str, Any], current_owner: str) -> str:
    discussion_loop = status.get("discussion_loop", {}) if isinstance(status.get("discussion_loop"), dict) else {}
    starter = str(discussion_loop.get("starter") or "").strip()
    supervisor = str(discussion_loop.get("supervisor") or "").strip()

    if current_owner == supervisor:
        return "consensus-packet.md"
    if current_owner == starter and not (workspace / "review-round-1.md").exists():
        return "starter-draft.md"
    for candidate in ("review-round-1.md", "review-round-2.md", "review-round-3.md", "review-round-4.md"):
        if (workspace / candidate).exists():
            return candidate
    return "starter-draft.md"


def planning_target_files(workspace: Path, primary_file: str) -> list[str]:
    candidates = [
        "README.md",
        "starter-draft.md",
        "scope-matrix.md",
        "backlog-proposal.md",
        "baton-log.md",
        "supervisor-queue.md",
        primary_file,
        "consensus-packet.md",
    ]
    result: list[str] = []
    for candidate in candidates:
        path = workspace / candidate
        if path.exists():
            result.append(relpath(path))
    return list(dict.fromkeys(result))


def build_planning_baton_message(
    config: dict[str, Any],
    *,
    workspace: str,
    current_owner: str,
    primary_file: str,
    target_files: list[str],
    status: dict[str, Any] | None = None,
) -> str:
    shared_files = [
        relpath(path)
        for path in selected_shared_files(
            config,
            mode="planning",
            status=status,
        )
    ]
    shared_block = "\n".join(f"- {path}" for path in shared_files) if shared_files else "- (none)"
    target_block = "\n".join(f"- {path}" for path in target_files) if target_files else "- (none)"
    return (
        f"You are the current planning baton owner for `{workspace}`.\n\n"
        f"Primary file to advance: `{primary_file}`\n"
        f"Current baton owner: `{current_owner}`\n\n"
        "Planning goals:\n"
        "- Read the shared canonical files first.\n"
        "- Update the active planning artifact with cited feedback or synthesis.\n"
        "- Do not start execution tasks or implementation commits from this planning dispatch.\n\n"
        "Shared files:\n"
        f"{shared_block}\n\n"
        "Target files:\n"
        f"{target_block}\n"
    )


def ensure_planning_baton_dispatch(
    config: dict[str, Any],
    state: dict[str, Any],
    status: dict[str, Any],
) -> bool:
    if desired_focus_mode_from_status(status) != "planning":
        return False

    workspace_value = str(status.get("discussion_workspace") or "").strip()
    discussion_loop = status.get("discussion_loop", {}) if isinstance(status.get("discussion_loop"), dict) else {}
    current_owner = str(discussion_loop.get("current_owner") or "").strip()
    if not workspace_value or not current_owner:
        return False

    workspace = Path(workspace_value)
    if not workspace.is_absolute():
        # Against the checkout that owns the status file, not against the
        # release copy this code was cut into -- a relative value resolved
        # there points at a path that cannot exist, and the exists() check
        # below then turns that into a silently disabled feature.
        workspace = (CANONICAL_ROOT / workspace).resolve()
    if not workspace.exists():
        return False

    primary_file = planning_primary_file(workspace, status, current_owner)
    workspace_label = workspace.name
    planning_key = f"planning:{workspace_label}:{current_owner}:{primary_file}"

    for worker in state.get("workers", {}).values():
        if str(worker.get("status") or "") not in ACTIVE_RUNTIME_STATUSES:
            continue
        snapshot = dict(worker.get("request_snapshot", {}) or {})
        metadata = dict(snapshot.get("metadata", {}) or {})
        if metadata.get("planning_event_key") == planning_key:
            return False

    queue_records = state.get("queue", {}).get("events", {})
    for event in load_event_queue(config):
        if str(event.get("event_key") or "") != planning_key:
            continue
        record = queue_records.get(str(event.get("event_id") or ""), {})
        if str(record.get("status") or "").lower() not in {"completed", "failed", "done"}:
            return False

    target_files = planning_target_files(workspace, primary_file)
    planning_task_id = f"PLANNING-{workspace_label}-{current_owner}".upper()
    agent = agent_config_for(config, current_owner)
    queue_payload = {
        "event_id": new_runtime_id("evt"),
        "created_at": utc_now(),
        "event_key": planning_key,
        "task_id": planning_task_id,
        "target_agent": agent["id"],
        "target_display_name": display_name_for(config, agent["id"]),
        "provider": agent.get("provider", agent["id"]),
        "reason": f"planning:{primary_file}",
        "message": build_planning_baton_message(
            config,
            workspace=workspace_value,
            current_owner=current_owner,
            primary_file=primary_file,
            target_files=target_files,
            status=status,
        ),
        "context_files": [
            relpath(path)
            for path in selected_shared_files(
                config,
                mode="planning",
                status=status,
            )
        ],
        "target_files": target_files,
        "metadata": {
            "mode": "planning",
            "planning_event_key": planning_key,
            "workspace": workspace_value,
            "current_owner": current_owner,
            "primary_file": primary_file,
            "task": {
                "id": planning_task_id,
                "task_class": "planning",
                "artifacts": target_files,
                "next": f"Advance {primary_file} for the active planning baton.",
            },
        },
    }
    enqueue_event(config, queue_payload)
    queue_record = queue_event_record(state, queue_payload["event_id"])
    queue_record["status"] = "queued"
    queue_record["attempt_count"] = 0
    queue_record["mode"] = "planning"
    write_activity_log(
        config,
        {
            "type": "planning_wake_queued",
            "task_id": planning_task_id,
            "target_agent": display_name_for(config, agent["id"]),
            "message": f"Queued planning baton wake-up for {current_owner}: {primary_file}",
            "queue_event_id": queue_payload["event_id"],
        },
    )
    return True


def load_provider_report(config: dict[str, Any]) -> dict[str, Any]:
    try:
        supervisor_cfg = config.get("supervisor", {})
        path = config_path(config, "provider_capabilities")
        report = load_json(path, default={}) or {}
        # The native poll interval must not drive provider CLI calls.
        interval = float(
            supervisor_cfg.get("provider_capabilities_refresh_interval_seconds", 900.0)
        )
        if interval > 0 and provider_report_age_seconds(path, report) >= interval:
            report = build_provider_capabilities(config)
            write_provider_capabilities(config, report=report)
        return report
    except KeyError:
        return {}


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def extract_prompt_text(command: list[str]) -> str | None:
    if not command:
        return None
    if "--prompt" in command:
        index = command.index("--prompt")
        if index + 1 < len(command):
            return str(command[index + 1])
    # `cli [options] -- <prompt>` (pi): the prompt is the one argument after `--`.
    if len(command) >= 2 and command[-2] == "--":
        return str(command[-1])
    if "-p" in command:
        index = command.index("-p")
        if index + 1 < len(command):
            return str(command[index + 1])
    if len(command) >= 2 and command[0] == "codex" and command[1] == "exec":
        return str(command[-1])
    return None


def summarize_command_for_activity_log(command: list[str]) -> dict[str, Any]:
    if not command:
        return {}
    prompt = extract_prompt_text(command)
    sanitized_args: list[str] = []
    skip_next = False
    for index, token in enumerate(command):
        if skip_next:
            skip_next = False
            continue
        if token in {"--prompt", "-p"}:
            skip_next = True
            continue
        if prompt is not None and index == len(command) - 1 and token == prompt:
            continue
        sanitized_args.append(token)
    summary: dict[str, Any] = {
        "argv0": command[0],
        "argc": len(command),
        "args_preview": sanitized_args[:12],
    }
    if len(sanitized_args) > 12:
        summary["args_truncated"] = True
    if prompt:
        summary["prompt_chars"] = len(prompt)
        summary["prompt_sha256"] = _sha256_text(prompt)
        summary["prompt_preview"] = prompt[:240] + ("..." if len(prompt) > 240 else "")
    return summary


def build_request(config: dict[str, Any], event: dict[str, Any]) -> DeliveryRequest:
    agent = agent_config_for(config, event["target_agent"])
    metadata = dict(event.get("metadata", {}) or {})
    model_preference = resolve_agent_model_preference(config, agent)
    if model_preference and "model_preference" not in metadata:
        metadata["model_preference"] = model_preference
    task_payload = metadata.get("task") if isinstance(metadata.get("task"), dict) else {}
    mode = str(metadata.get("mode") or "").strip().lower()
    if mode not in {"planning", "execution", "coordination"}:
        mode = "planning" if str(task_payload.get("task_class") or "").lower() == "planning" else "execution"
    context_files = event.get("context_files")
    if not context_files:
        context_files = [
            relpath(path)
            for path in selected_shared_files(
                config,
                mode=mode,
                task=task_payload,
            )
        ]
    return DeliveryRequest(
        agent_id=agent["id"],
        provider=agent.get("provider", agent["id"]),
        delivery_mode=config.get("providers", {}).get(agent.get("provider", agent["id"]), {}).get(
            "delivery_mode", agent.get("adapter", "file_inbox")
        ),
        message=event["message"],
        task_id=event.get("task_id"),
        reason=event.get("reason"),
        context_files=context_files,
        target_files=event.get("target_files", []),
        metadata=metadata,
    )


def queue_status(state: dict[str, Any], event_id: str) -> dict[str, Any]:
    return queue_event_record(state, event_id)


def request_snapshot(request: DeliveryRequest) -> dict[str, Any]:
    return {
        "agent_id": request.agent_id,
        "provider": request.provider,
        "delivery_mode": request.delivery_mode,
        "message": request.message,
        "task_id": request.task_id,
        "reason": request.reason,
        "context_files": list(request.context_files),
        "target_files": list(request.target_files),
        "metadata": dict(request.metadata),
    }


def request_from_snapshot(snapshot: dict[str, Any]) -> DeliveryRequest:
    return DeliveryRequest(
        agent_id=snapshot["agent_id"],
        provider=snapshot["provider"],
        delivery_mode=snapshot["delivery_mode"],
        message=snapshot["message"],
        task_id=snapshot.get("task_id"),
        reason=snapshot.get("reason"),
        context_files=list(snapshot.get("context_files", []) or []),
        target_files=list(snapshot.get("target_files", []) or []),
        metadata=dict(snapshot.get("metadata", {}) or {}),
    )


def _continuation_refusal(
    config: dict[str, Any], state: dict[str, Any], task: dict[str, Any], board: dict[str, Any],
    provider_report: dict[str, Any] | None = None,
) -> str | None:
    """Check the live holds and the last delivered ruling, including on a stale supervisor copy."""
    task_id = task["id"]
    held = "resource_admission:evidence_review_held"
    if any(row.get("task_id") == task_id and row.get("status") == "open" for row in board.get("blockers", [])):
        return held
    try:
        pending = _read_approvals(config)["pending"]
        state_path = config_path(config, "state_file")
        disk = read_state_document(state_path) or {}
        refuse_incomplete_state(state_path, disk, config_path(config, "status_file"))
    except (KeyError, OSError, ValueError):
        return held
    repair = task["engineering_continuation"]
    records = []
    pauses = []
    for source in (state, disk):
        queue = source.get("queue", {})
        delivered = queue.get("delivered_continuations", {}) if isinstance(queue, dict) else None
        if not isinstance(delivered, dict) or not isinstance(source.get("dispatch_pauses", []), list):
            return held
        if delivered.get(task_id) == repair["ruling_digest"]:
            return "dispatch_event_already_delivered"
        records.extend(_dict_records(source.get("workers")).items())
        records.extend(_pruned_worker_evidence(source).items())
        pauses.extend(source.get("dispatch_pauses") or [])
    if any(_task_given_to(worker).get("engineering_continuation") == repair for _, worker in records
           if worker.get("task_id") == task_id):
        return "dispatch_event_already_delivered"
    if pending or pauses:
        # Pauses and approvals can name just the reservation, even after a run was dropped.
        _, runs = _attribute_runs(records, task, task_index_from_status(config, board))
        for item in [*pending, *pauses]:
            if not isinstance(item, dict):
                return held
            named = _named_tasks(item, runs)
            if named is None or task_id in named:
                return held
        for item in pending:
            run = str(item.get("worker_run_id") or "").strip()
            if run and run not in runs and any(
                run_was_dropped(source, run) or has_forgotten_runs(source) for source in (state, disk)
            ):
                return held
    # The final check under the lease lock only repeats the volatile runtime checks, never Git I/O.
    if provider_report is not None:
        if is_agent_dispatch_paused(config, state, task["owner"], provider_report=provider_report):
            return held
        submitted = failed_evidence_submission(task)
        if _source_independent(submitted, task["reviewer"], config_path(config, "status_file").parent) is not True:
            return held
    return None


def _remember_continuation_delivery(state: dict[str, Any], task: Mapping[str, Any]) -> None:
    # One receipt per card survives trimming the worker and queue history. A later ruling has another digest.
    receipts = state.setdefault("queue", {}).setdefault("delivered_continuations", {})
    receipts[task["id"]] = task["engineering_continuation"]["ruling_digest"]


def _failed_review_available(
    config: dict[str, Any], state: dict[str, Any], task: dict[str, Any], provider_report: dict[str, Any],
) -> bool:
    """Check live holds and authorship at admission and again after worktree I/O."""
    if "engineering_continuation" in task:
        if not current_engineering_continuation(task):
            return False
        board = _load_dispatch_board(config)
        return bool(board) and not _continuation_refusal(config, state, task, board, provider_report)
    if not is_failed_evidence_request(task.get("acceptance_review_request")):
        return True
    if not pending_acceptance_review(task):
        return False
    if any(pause.get("task_id") == task["id"] for pause in state.get("dispatch_pauses") or []):
        return False
    for item in pending_approval_items(safe_load_approval_state(config)):
        if task["id"] == item.get("task_id") or any(
            worker.get("task_id") == task["id"] and item.get("worker_run_id") in names_of_run(worker)
            for worker in _dict_records(state.get("workers")).values()
        ):
            return False
    if is_agent_dispatch_paused(config, state, task["reviewer"], provider_report=provider_report):
        return False
    return _source_independent(task, task["reviewer"], config_path(config, "status_file").parent) is True


def load_status(config: dict[str, Any]) -> dict[str, Any]:
    """The task board; raises ``TaskBoardUnreadable`` (a ``ValueError``) if it is not one JSON object with every card once."""
    return read_task_board(config_path(config, "status_file"), config.get("schema"))


def _load_dispatch_board(config: dict[str, Any]) -> dict[str, Any] | None:
    """The board for a dispatch decision, or None when nobody can tell what it says and the dispatch has to wait."""
    try:
        return load_status(config)
    except ValueError as exc:
        console_log(str(exc), quiet=SUPERVISOR_LOG_QUIET)
        return None


# Someone asked on GitHub for another attempt. The event names the card and nothing else.
GITHUB_RETRY_REASON = "github_retry"


def _legacy_task_wakeup(reason: str | None) -> bool:
    return (reason or "").startswith("status:") or reason in (
        "handoff_pending", "assignee_changed", "reviewer_changed", GITHUB_RETRY_REASON
    )


def _wakeup_without_scopes(reason: str | None, queued_task: Any) -> bool:
    """A retry that claims no scopes, so there is nothing to compare: it takes what the card grants now."""
    return reason == GITHUB_RETRY_REASON and isinstance(queued_task, Mapping) and not (
        {"write_scopes", "write_scope_version"} & set(queued_task)
    )


@contextmanager
def _board_transaction(config: dict[str, Any]) -> Iterator[None]:
    """Serialize board reads/checks/delivery with task-board transactions when backed by a real dir."""
    if not isinstance(config, dict) or not (config.get("paths") or {}).get("status_file"):
        yield
        return
    status_path = config_path(config, "status_file")
    if not status_path.exists() and not status_path.parent.exists():
        yield
        return
    with task_board_transaction(status_path):
        yield


def _missing_card_refusal(task_map: Mapping[str, Any]) -> str:
    """Why nothing may start for a card that is not on the board.

    A board without a single card is more likely damaged than finished, so the
    event waits until the board is back or the grace of orphaned events is over.
    """
    return "dispatch_acceptance_review_changed" if task_map else "resource_admission:board_unreadable"


def _card_is_required(config: dict[str, Any], request: DeliveryRequest) -> bool:
    """Whether a delivery that names a card needs that card on the board.

    Only a place that has neither a board nor a supervisor's state yet can take a
    direct call for a card nobody recorded, and then not one that claims scopes.
    """
    if claims_write_scopes((request.metadata or {}).get("task")):
        return True
    paths = (config.get("paths") or {}) if isinstance(config, dict) else {}
    status_file = config_path(config, "status_file") if paths.get("status_file") else None
    if status_file is not None and status_file.exists():
        return True
    if not paths.get("state_file"):
        return False
    state_file = config_path(config, "state_file")
    return state_file.exists() or state_file_existed(state_file, status_file)


def _missing_card_is_refused(
    config: dict[str, Any], request: DeliveryRequest, *, is_control_run: bool, known_elsewhere: bool,
) -> bool:
    """Whether a delivery without a role may not start because its card is not on the board.

    A control run looks after the board and may name a card nobody recorded.
    Not when it brings the card's scopes: nobody can tell who holds those now.
    """
    if is_control_run:
        return claims_write_scopes((request.metadata or {}).get("task"))
    return known_elsewhere or _card_is_required(config, request)


def _parse_write_scope_version(task: Mapping[str, Any]) -> int | None:
    raw = task.get("write_scope_version")
    if raw is None:
        return 0
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    return raw


def _write_scope_drifted(snapshot_task: Any, live_task: Mapping[str, Any] | None) -> bool:
    if live_task is None:
        return False
    if not isinstance(snapshot_task, Mapping):
        return bool(live_task.get("write_scopes")) or (
            live_task.get("write_scope_version") not in (None, 0)
        )
    if snapshot_task.get("write_scopes") != live_task.get("write_scopes"):
        return True
    snap_ver = _parse_write_scope_version(snapshot_task)
    live_ver = _parse_write_scope_version(live_task)
    if snap_ver is None or live_ver is None or snap_ver != live_ver:
        return True
    return False


def _writability_changed(snapshot_task: Any, live_task: Mapping[str, Any] | None) -> bool:
    """A card can turn writable, or stop being so, while its scopes stay the same.

    One that says nothing about it can be written, on the board and in an event alike.
    """
    return (
        live_task is not None
        and isinstance(snapshot_task, Mapping)
        and (snapshot_task.get("mutates_canonical") is False) != (live_task.get("mutates_canonical") is False)
    )


def _enqueue_verified_dispatch_event(
    config: dict[str, Any],
    event: dict[str, Any],
    *,
    pending_event_keys: set[str] | None = None,
    reassigned_fields: Mapping[str, Any] | None = None,
) -> bool:
    """Enqueue a task dispatch event only after re-verifying live scope/key under board lock."""
    event_key = str(event.get("key") or "")
    if pending_event_keys is not None and event_key and event_key in pending_event_keys:
        return False
    task_id = str(event.get("task_id") or "")
    reason = str(event.get("reason") or "")
    if not task_id or reason not in TASK_DISPATCH_REASONS:
        return queue_delivery_event(config, event)
    with _board_transaction(config):
        live_task_map = task_index_from_status(config, _load_dispatch_board(config) or {})
        live_task = live_task_map.get(task_id)
        if live_task is None:
            return False
        if _write_scope_drifted(event.get("task"), live_task):
            return False
        check_map = live_task_map
        if reassigned_fields:
            check_map = {**live_task_map, task_id: {**live_task, **reassigned_fields}}
        expected_key = current_dispatch_event_key(
            config,
            {**event, "event_key": event_key},
            check_map,
        )
        if expected_key is None or (event_key and expected_key != event_key):
            return False
        return queue_delivery_event(config, event)


def _legacy_wakeup_held(live: dict[str, Any], queued: Any) -> bool:
    # A watcher event has no authority to release a blocker, reopen a closed
    # task, or take over a review. After resumption only fresh work may wake the owner.
    return any(isinstance(task, dict) and (
        task.get("status") == "blocked"
        or str(task.get("status") or "").strip().lower() in CLOSED_TASK_STATUSES
        or is_failed_evidence_request(task.get("acceptance_review_request"))
    ) for task in (live, queued))


def _legacy_wakeup_misrouted(
    config: dict[str, Any], reason: str | None, target: str | None, live: Mapping[str, Any] | None,
) -> bool:
    """A watcher event wakes the seat it was queued for; reassignment moves the seat."""
    if live is None or not _legacy_task_wakeup(reason):
        return False
    schema = config.get("schema") if isinstance(config.get("schema"), dict) else {}
    owner = live.get(schema.get("assignee_field", "owner"))
    reviewer = live.get(schema.get("reviewer_field", "reviewer"))
    if reason in ("assignee_changed", GITHUB_RETRY_REASON):
        seats = [owner]
    elif reason == "reviewer_changed":
        seats = [reviewer]
    elif reason == "handoff_pending":
        seats = [owner, reviewer]
    else:
        live_status = str(live.get("status") or "")
        if str(reason)[len("status:"):].strip().lower() != live_status.lower():
            return True
        event = build_task_status_event(str(live.get("id") or ""), dict(live), live_status, config)
        seats = [event.get("target_agent") if event else None]
    wanted = normalize_agent_id(display_name_for(config, str(target or "")) or str(target or ""))
    return wanted not in {
        normalize_agent_id(display_name_for(config, str(seat)) or str(seat)) for seat in seats if seat
    }


def _same_dispatch_phase(given: str | None, current: str) -> bool:
    """An owner's own ``start`` moves a card from ready to in progress; anything else is another job."""
    return given == current or {given, current} <= DEVELOPMENT_REASONS


def _write_scope_is_missing(task: Mapping[str, Any], task_map: Mapping[str, Mapping[str, Any]]) -> bool:
    """True for a writable card without scopes on a board that divides writes by scope.

    Relay landing takes an empty list, and anything that is no list, for "any
    path", so such a card would write over every scope another card declares. A
    board where no card declares scopes has nothing to protect and keeps working.
    """
    if task.get("mutates_canonical") is False:
        return False
    if "write_scopes" in task:
        return not names_its_scopes(task)
    return any(
        bool(other.get("write_scopes"))
        and other is not task
        and str(other.get("status") or "").strip().lower() not in CLOSED_TASK_STATUSES
        for other in task_map.values()
    )


def _task_given_to(worker: Mapping[str, Any]) -> Mapping[str, Any]:
    return task_given_to_run(worker) or {}


def _worker_process_alive(worker: Mapping[str, Any]) -> bool:
    return worker_pid_alive_or_unknown(worker, alive=pid_is_alive)


def _worker_may_still_run(worker: Mapping[str, Any]) -> bool:
    """Everything but an attempt that is known to have ended, also one that does not say how it is."""
    return not is_terminal_worker(worker) or _worker_process_alive(worker)


def _own_records(
    state: Mapping[str, Any], disk_workers: Mapping[str, dict[str, Any]], disk_evidence: Mapping[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """The leases and the evidence of this copy, without what the file has a later record or another delivery of."""
    return tuple(
        {
            run_id: record for run_id, record in records.items()
            if not lease_is_outdated(state, run_id, record, disk_workers.get(run_id, disk_evidence.get(run_id)))
        }
        for records in (_dict_records(state.get("workers")), _pruned_worker_evidence(state))
    )


def _pruned_but_running(
    evidence: Mapping[str, dict[str, Any]], disk_evidence: Mapping[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Runs that are only on file as evidence and still have a process; that one writes on, whatever became of its lease."""
    return {
        run_id: record for records in (disk_evidence, evidence) for run_id, record in records.items()
        if _worker_process_alive(record)
    }


def _load_disk_leases(
    config: dict[str, Any], *, required: bool = False,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Workers, queue records and pruned-worker evidence other writers persisted since this state was loaded.

    Once the file has existed, its absence hides leases instead of meaning that
    there are none. ``required`` says so for a caller that knows it did.
    """
    if not isinstance(config, dict) or not (config.get("paths") or {}).get("state_file"):
        return {}, {}, {}
    disk = read_state_document(config_path(config, "state_file"))
    if disk is None:
        if required or runtime_state_lost(config):
            raise FileNotFoundError("runtime state file is missing")
        disk = {}
    status_file = config_path(config, "status_file") if config["paths"].get("status_file") else None
    refuse_incomplete_state(config_path(config, "state_file"), disk, status_file)
    queue = disk.get("queue") if isinstance(disk.get("queue"), dict) else {}
    workers, evidence = _dict_records(disk.get("workers")), _pruned_worker_evidence(disk)
    complete_records(workers)
    complete_records(evidence)
    return workers, _dict_records(queue.get("events")), evidence


def _dict_records(value: Any) -> dict[str, dict[str, Any]]:
    return {str(key): item for key, item in value.items() if isinstance(item, dict)} if isinstance(value, dict) else {}


def _pruned_worker_evidence(state: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    maintenance = state.get("maintenance") if isinstance(state.get("maintenance"), dict) else {}
    return _dict_records(maintenance.get("pruned_worker_evidence"))


def _delivery_unaccounted(run_id: str, worker: Mapping[str, Any], task: Mapping[str, Any] | None) -> bool:
    """An inbox payload or unrecorded launch that nobody has reported the end of."""
    return delivery_is_unsettled(worker) and delivery_receipt(run_id, worker, task) is None


def _unaccounted_deliveries(
    workers: Mapping[str, dict[str, Any]],
    evidence: Mapping[str, dict[str, Any]],
    disk_workers: Mapping[str, dict[str, Any]],
    disk_evidence: Mapping[str, dict[str, Any]],
    task_map: Mapping[str, Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Writers whose end nobody reported, including ones the lifecycle already closed or dropped."""
    found: dict[str, dict[str, Any]] = {}
    for records in (disk_evidence, disk_workers, evidence, workers):
        for run_id, record in records.items():
            # Later sources know more: this state's own record outranks the one on file that it goes back to.
            found.pop(run_id, None)
            if lease_occupies_card(record) and _delivery_unaccounted(
                run_id, record, task_map.get(card_of_lease(record))
            ):
                found[run_id] = record
    return found


def _request_is_read_only(request: DeliveryRequest, role: str | None) -> bool:
    metadata = request.metadata if isinstance(request.metadata, dict) else {}
    task = metadata.get("task") if isinstance(metadata.get("task"), Mapping) else {}
    return (
        role == "reviewer"
        or metadata.get("dispatch_access") == "evidence_only"
        or in_control_mode(metadata) and not claims_write_scopes(task)
        or task.get("mutates_canonical") is False
    )


def _same_task_delivery_conflict(
    config: dict[str, Any],
    state: dict[str, Any],
    request: DeliveryRequest,
    *,
    queue_event_id: str | None,
    parent_run_id: str | None,
    is_read_only: bool,
    from_queue: bool,
    task_map: Mapping[str, Mapping[str, Any]],
) -> str | None:
    """Refuse a second attempt for an event or a card that already has one.

    ``state`` can be older than the file, so an attempt another copy started is
    only visible on disk. A retry, rotation or fallback names its parent, which
    must have ended without a successor before this one starts. A resumed attempt
    is its own parent.
    """
    try:
        raw_disk_workers, disk_events, disk_evidence = _load_disk_leases(
            config, required=isinstance(state, RuntimeState) and state.on_disk
        )
    except (OSError, ValueError):
        return "resource_admission:runtime_state_unreadable"
    workers = state.get("workers") if isinstance(state.get("workers"), Mapping) else {}
    if any(
        card_fault(record, tracked=records is workers)
        for records in (workers, _pruned_worker_evidence(state)) for record in records.values()
    ):
        return "resource_admission:runtime_state_unreadable"
    if parent_run_id in workers and lease_is_outdated(
        state, parent_run_id, workers[parent_run_id],
        raw_disk_workers.get(parent_run_id, disk_evidence.get(parent_run_id)),
    ):
        return "dispatch_event_already_delivered"
    workers, evidence = _own_records(state, raw_disk_workers, disk_evidence)
    given_up = _orphaned_leases(config, state, raw_disk_workers)
    disk_workers = {
        run_id: worker for run_id, worker in raw_disk_workers.items()
        if run_id in workers or run_id not in given_up and lease_started_elsewhere(state, run_id, worker)
    }
    if parent_run_id is not None:
        if _attempt_already_followed(
            config, state, parent_run_id,
            {run_id: worker for run_id, worker in raw_disk_workers.items() if run_id not in given_up},
            {**disk_evidence, **evidence},
        ):
            return "dispatch_event_already_delivered"
        if _reported_end(workers.get(parent_run_id) or {}, task_map.get(request.task_id)) is not None:
            return "resource_admission:attempt_has_ended"  # It is to be settled with that, not followed.
    elif queue_event_id and any(
        worker.get("queue_event_id") == queue_event_id
        for worker in [
            *workers.values(), *disk_workers.values(), *disk_evidence.values(), *evidence.values(),
        ]
        if isinstance(worker, Mapping)
    ):
        return "dispatch_event_already_delivered"
    event_status = str(disk_events.get(queue_event_id, {}).get("status") or "")
    known = from_queue or lease_was_loaded(state, str(parent_run_id))
    if queue_event_id and (
        event_status in {"completed", "failed"} and (known or parent_run_id in raw_disk_workers)
        # Without a history of its own the state cannot have put the event back into the queue.
        or from_queue and not isinstance(state, RuntimeState) and event_status in {"started", "manual_pending"}
        or known and not any(event.get("event_id") == queue_event_id for event in load_event_queue(config))
    ):
        return "dispatch_event_already_delivered"
    if is_read_only and not is_unscoped_planning_owner(request.reason, request.metadata or {}):
        return None
    for run_id in {**disk_workers, **workers}:
        mine, theirs = workers.get(run_id), disk_workers.get(run_id)
        if run_id == parent_run_id:
            if any(_worker_process_alive(copy) for copy in (mine, theirs) if copy):
                return "resource_admission:task_writer_active"
            continue
        # This state's own record is newer unless the other copy has a process.
        if isinstance(mine, Mapping):
            running = _worker_may_still_run(mine) or (theirs is not None and _worker_process_alive(theirs))
            worker = mine
        else:
            running, worker = _worker_may_still_run(theirs), theirs
        if running and request.task_id in cards_of_lease(worker) and lease_occupies_card(worker):
            return "resource_admission:task_writer_active"
    if any(
        request.task_id in cards_of_lease(record) and lease_occupies_card(record)
        for record in _pruned_but_running(evidence, disk_evidence).values()
    ):
        return "resource_admission:task_writer_active"
    task = task_map.get(str(request.task_id)) or task_given_to({"metadata": request.metadata}) or {}
    unaccounted = _unaccounted_deliveries(workers, evidence, disk_workers, disk_evidence, task_map)
    if _delivery_in_the_way(unaccounted, str(request.task_id), task, task_map):
        return "resource_admission:delivery_unsettled"
    return None


def _orphaned_leases(
    config: dict[str, Any], state: Mapping[str, Any], disk_workers: Mapping[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Leases ``poll_workers`` would drop, for a state that was never loaded and so was not polled either."""
    given_up = set() if isinstance(state, RuntimeState) else orphaned_leases(config, disk_workers)
    return {run_id: disk_workers[run_id] for run_id in given_up}


def _give_up_orphaned_leases(config: dict[str, Any], state: dict[str, Any], task_id: str) -> None:
    """End them on file before the next lease of the card is: only one run may write to the board for it.

    Those that never named a process still owe their end, as one ``poll_workers`` drops does.
    """
    for run_id, worker in _orphaned_leases(config, state, _load_disk_leases(config)[0]).items():
        if task_id not in cards_of_lease(worker):
            continue
        message = "Dropped orphaned worker after its queue event disappeared; its card is dispatched again."
        persist_worker_lease(
            config, state, run_id,
            {
                **worker, "status": "superseded", "given_up": bool(worker.get("given_up")) or not names_a_process(worker),
                "last_event_at": utc_now(), "last_error": message,
            },
            save_fn=save_runtime_state,
        )
        write_activity_log(config, {
            "type": "worker_reaped", "provider": worker.get("provider"), "task_id": task_id, "message": message,
            "worker_run_id": run_id,
        })


def _may_write_anywhere(given: Mapping[str, Any] | None, on_board: Mapping[str, Any] | None) -> bool:
    """Whether a version of the card a writer works on does not say where that ends.

    That is what it was given, or what the board says now. A card that is not on
    the board any more has no version there, and one that turned read-only since
    adds nothing to what the run was given.
    """
    return given is not None and not names_its_scopes(given) or (
        on_board is not None and on_board.get("mutates_canonical") is not False and not names_its_scopes(on_board)
    )


def _delivery_in_the_way(
    unaccounted: Mapping[str, dict[str, Any]],
    task_id: str,
    task: Mapping[str, Any],
    task_map: Mapping[str, Mapping[str, Any]],
) -> str | None:
    """The delivery that may still write what this card grants.

    The seat does not matter: whoever read the old payload acts for the old run,
    also when the next one would go to the same seat.
    """
    for run_id, record in unaccounted.items():
        other_id = card_of_lease(record)
        if task_id in cards_of_lease(record):
            return run_id
        if _worker_is_read_only(record):
            continue
        versions = (task_given_to_run(record), task_map.get(other_id))
        ours = task.get("write_scopes") or []
        if ours and _may_write_anywhere(*versions):
            return run_id
        try:
            theirs = [scope for version in versions if version for scope in version.get("write_scopes") or []]
            if ours and not theirs or any(
                scopes_overlap(normalize_write_scope(left), normalize_write_scope(right))
                for left in ours for right in theirs
            ):
                return run_id
        except (SystemExit, TypeError):
            return run_id  # Unreadable scopes could be any path.
    return None


def _attempt_already_followed(
    config: dict[str, Any],
    state: Mapping[str, Any],
    parent_run_id: str,
    disk_workers: Mapping[str, Mapping[str, Any]],
    evidence: Mapping[str, Mapping[str, Any]],
) -> bool:
    """Whether another copy of the state already closed this attempt or started its successor.

    An attempt that was pruned is over for everyone, also once its record is gone
    again. Otherwise only a loaded state can be an older copy of what the file
    says is over; one that was never read from it still gives way to a successor
    someone may be working on.
    """
    workers = _dict_records(state.get("workers"))
    if parent_run_id in evidence:
        return True
    if not isinstance(state, RuntimeState):
        disk_workers, evidence = (
            {run_id: record for run_id, record in records.items() if lease_started_elsewhere(state, run_id, record)}
            for records in (disk_workers, evidence)
        )
    if any(
        record.get("parent_run_id") == parent_run_id
        for record in [*workers.values(), *disk_workers.values(), *evidence.values()]
    ):
        return True
    parent = disk_workers.get(parent_run_id)
    if parent is not None:
        return is_terminal_worker(parent)
    # Loaded from the file and gone since: whoever removed it had settled it. A copy that does not
    # say whether it was loaded goes by what the file remembers of the runs that ended.
    return lease_was_loaded(state, parent_run_id) or run_ended_on_file(config, parent_run_id)


def _follow_other_copy(config: dict[str, Any], worker: dict[str, Any], message: str) -> None:
    """Take over what another copy of the state recorded for this attempt."""
    try:
        theirs = _load_disk_leases(config)[0].get(str(worker.get("run_id") or ""))
    except (OSError, ValueError):
        theirs = None
    if theirs is not None and (
        is_terminal_worker(theirs) or theirs.get("delivery_phase") or _worker_process_alive(theirs)
        or lease_is_outdated({}, str(worker.get("run_id")), worker, theirs)
    ):
        worker.clear()
        worker.update(theirs)
        return
    worker.update(status="superseded", last_event_at=utc_now(), last_error=message)


def _adopt_delivered_attempt(config: dict[str, Any], state: dict[str, Any], event_id: str) -> dict[str, Any] | None:
    """Bring the attempt another state started for this event into ``state``."""
    workers = state.setdefault("workers", {})
    disk_workers, _, _ = _load_disk_leases(config)
    for run_id, worker in disk_workers.items():
        if worker.get("queue_event_id") == event_id and is_active_worker(worker):
            return workers.setdefault(run_id, worker)
    return None


def _task_write_scope_delivery_conflict(
    config: dict[str, Any],
    state: dict[str, Any],
    task_id: str,
    live_task: Mapping[str, Any] | None,
    queued_task: Any,
    task_map: Mapping[str, Mapping[str, Any]],
    *,
    role: str | None,
    is_read_only: bool,
    lands: bool = False,
    exclude_run_ids: frozenset[str] = frozenset(),
) -> str | None:
    """Why this delivery may not write beside what other cards and runs hold, or None.

    ``lands`` is for a run that goes on as a relay: it lands what its request
    grants, whatever its role is and also if its card only is a report.
    """
    if live_task is not None and str(live_task.get("status") or "").strip().lower() in CLOSED_TASK_STATUSES:
        return "dispatch_acceptance_review_changed"
    if is_read_only:
        return None
    if not lands and role == "reviewer":
        return None
    if not lands and live_task is not None and live_task.get("mutates_canonical") is False:
        return None
    if lands and not names_its_scopes(queued_task if isinstance(queued_task, Mapping) else {}):
        return "dispatch_write_scope_missing"
    if live_task is not None and _write_scope_is_missing(live_task, task_map) or (
        # Whoever lands the work goes by what the request brings, also if the card is not on the board.
        isinstance(queued_task, Mapping) and queued_task.get("write_scopes") and not names_its_scopes(queued_task)
    ):
        return "dispatch_write_scope_missing"

    eff_scopes: list[str] = []
    for candidate in (queued_task, live_task):
        if isinstance(candidate, Mapping) and isinstance(candidate.get("write_scopes"), list) and candidate["write_scopes"]:
            try:
                eff_scopes.extend(validate_write_scopes_list(candidate["write_scopes"], allow_empty=True))
            except SystemExit:
                return "dispatch_write_scope_changed"
    eff_scopes = list(dict.fromkeys(eff_scopes))
    if not eff_scopes:
        return None

    try:
        conflicts = find_write_scope_conflicts({"tasks": list(task_map.values())}, task_id, eff_scopes)
    except SystemExit:
        return "dispatch_write_scope_changed"
    if conflicts:
        return "dispatch_write_scope_changed"

    # Also check active/alive workers held in memory and on disk for any other task.
    try:
        disk_workers, _, disk_evidence = _load_disk_leases(config)
    except (OSError, ValueError):
        return "dispatch_write_scope_changed"
    workers, evidence = _own_records(state, disk_workers, disk_evidence)
    workers_to_check = [
        (run_id, worker)
        for records in (workers, disk_workers)
        for run_id, worker in records.items()
        if _worker_may_still_run(worker)
    ] + list(_pruned_but_running(evidence, disk_evidence).items())
    for rid, worker in workers_to_check:
        if rid in exclude_run_ids or _worker_is_read_only(worker):
            continue
        snap_task = task_given_to_run(worker)
        other_tid = card_of_lease(worker)
        if task_id in cards_of_lease(worker):
            continue  # _same_task_delivery_conflict judges this card's own attempts.
        other_board_task = task_map.get(other_tid) if other_tid else None
        if _may_write_anywhere(snap_task, other_board_task):
            return "resource_admission:unscoped_writer_active"
        other_scopes: list[str] = []
        for src in (snap_task, other_board_task):
            if isinstance(src, Mapping) and isinstance(src.get("write_scopes"), list):
                try:
                    other_scopes.extend(validate_write_scopes_list(src["write_scopes"], allow_empty=True))
                except SystemExit:
                    return "dispatch_write_scope_changed"
        if not other_scopes:
            if other_tid:
                return "resource_admission:unscoped_writer_active"
            continue
        for ours in eff_scopes:
            for theirs in other_scopes:
                if scopes_overlap(ours, theirs):
                    return "dispatch_write_scope_changed"
    return None


@contextmanager
def _launch_identity(lease_id: str | None) -> Iterator[None]:
    """Stamp the lease id on the process an adapter launches and on the receipts it commits.

    Adapters choose their own run id and copy this environment. If the supervisor
    dies before recording that run id, the stamp is what still ties the two together.
    """
    if lease_id is None:
        yield
        return
    previous = os.environ.get(LAUNCH_LEASE_ENV)
    os.environ[LAUNCH_LEASE_ENV] = lease_id
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(LAUNCH_LEASE_ENV, None)
        else:
            os.environ[LAUNCH_LEASE_ENV] = previous


def _launch_record_path(config: dict[str, Any], lease_id: str) -> Path:
    return launch_record_path(config_path(config, "state_file"), lease_id)


def _keep_launch_record(config: dict[str, Any], lease_id: str | None, worker_record: dict[str, Any]) -> None:
    """Put a launch the state file refused where the next poll can find it."""
    try:
        path = _launch_record_path(config, str(lease_id))
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, worker_record)
    except OSError as exc:
        console_log(f"unable to keep the launch record of {lease_id}: {exc}", quiet=SUPERVISOR_LOG_QUIET)


def _load_launch_record(config: dict[str, Any], lease_id: str) -> dict[str, Any] | None:
    """What the launch reported; empty if it left nothing, None if that cannot be read."""
    path = _launch_record_path(config, lease_id)
    try:
        record = read_state_document(path)
    except (OSError, ValueError):
        return None
    if record is not None and record.get("run_id"):
        return record
    return None if path.exists() else {}


def _drop_launch_record(config: dict[str, Any], lease_id: str) -> None:
    """Only after the state file holds what the record says."""
    try:
        _launch_record_path(config, lease_id).unlink(missing_ok=True)
    except OSError as exc:
        console_log(f"unable to remove the launch record of {lease_id}: {exc}", quiet=SUPERVISOR_LOG_QUIET)


def _run_name_has_traces(
    config: dict[str, Any], run_id: str, reservation: Mapping[str, Any] | None, launched: Mapping[str, Any],
) -> bool | None:
    """Whether a receipt, an approval or a result goes by the name this launch reported and is of an earlier run.

    None if that cannot be told now. The list of ended runs forgets the oldest,
    so a name it does not have need not be new; then whatever was there before
    the launch was reserved is of an earlier run. A launch that is not on file
    yet says itself what there was, as its own run can have reported since.
    """
    if reservation is None:
        return False
    if isinstance(launched.get("name_has_traces"), bool):
        return launched["name_has_traces"]
    lease_id, reserved_at = reservation["run_id"], parse_runtime_timestamp(reservation.get("reserved_at"))
    disk = read_state_document(config_path(config, "state_file")) or {}
    taken = run_name_is_taken(config, run_id, lease_id)
    shared = name_is_shared(disk, run_id, lease_id, reservation)
    if not taken and (reserved_at is None or recorded_run(disk, run_id) is not None):
        return False  # An older release reserved it without saying when, or it is on file as this very launch.

    def was_there(at: Any) -> bool:
        made_at = parse_runtime_timestamp(at)
        return taken or made_at is None or made_at <= reserved_at

    try:
        board = _load_dispatch_board(config)
        approvals = _read_approvals(config, complete=shared) if (config.get("paths") or {}).get("approval_queue") else {}
        result_path = launched.get("result_path")
        has_result = not taken and has_forgotten_runs(disk) and bool(result_path) and os.path.lexists(str(result_path)) and (
            os.lstat(str(result_path)).st_mtime < reserved_at.timestamp()
        )
    except (OSError, ValueError):
        return None
    if board is None:
        return None
    receipts = [
        outcomes[run_id] for outcomes in (
            _dict_records(task.get("worker_outcomes")) for task in task_index_from_status(config, board).values()
        ) if run_id in outcomes
    ]
    return has_result or any(
        taken or receipt.get("lease_id") != lease_id and was_there(receipt.get("at")) for receipt in receipts
    ) or any(
        run_id == item["worker_run_id"] and was_there(item.get("created_at"))
        for items in approvals.values() for item in items
    )


def _misnamed_request(request: DeliveryRequest) -> str | None:
    metadata = request.metadata if isinstance(request.metadata, Mapping) else {}
    return misnamed_card(
        request.task_id, metadata.get("task"), metadata.get("handoff"), metadata.get("dispatch_task_id"),
        required=bool(task_role_for_dispatch_reason(request.reason)) or _legacy_task_wakeup(request.reason),
    )


def _execution_branch_changed(config: dict[str, Any], request: DeliveryRequest, live_task: Mapping[str, Any]) -> bool:
    """Whether the card has moved to another branch since this request was made.

    The branch the request names, and the worktree on it, can be another card's by now.
    """
    if task_role_for_dispatch_reason(request.reason) == "reviewer":
        return False  # A review goes by its locked candidate.
    metadata = request.metadata if isinstance(request.metadata, dict) else {}
    given = metadata.get("task") if isinstance(metadata.get("task"), Mapping) else {}
    if branch_continued_by_owner(given) == branch_continued_by_owner(live_task):
        return False
    repo_root = config_path(config, "status_file").parent.resolve()
    now = replace(request, metadata={**metadata, "task": live_task})
    return _execution_branch(repo_root, request) != _execution_branch(repo_root, now)


def _is_planning_card(task: Mapping[str, Any]) -> bool:
    return str(task.get("task_class") or "").strip().lower() == "planning"


def _use_mode_of_card(request_metadata: dict[str, Any], live_task: Mapping[str, Any] | None) -> None:
    """An owner or reviewer works on the card as it is now, whatever mode and class the event named."""
    given = request_metadata.get("task")
    if live_task is not None and isinstance(given, Mapping) and given.get("task_class") != live_task.get("task_class"):
        request_metadata["task"] = {**given, "task_class": live_task.get("task_class")}
    task = live_task if live_task is not None else given if isinstance(given, Mapping) else {}
    if _is_planning_card(task):
        request_metadata["mode"] = "planning"
    elif in_control_mode(request_metadata):
        request_metadata["mode"] = "execution"


def start_worker_for_request(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any],
    request: DeliveryRequest,
    *,
    queue_event_id: str | None,
    attempt_count: int,
    event_id_for_log: str | None,
    parent_run_id: str | None = None,
    due_retry_parent: dict[str, Any] | None = None,
    retry_count: int = 0,
    delivery_mode_override: str | None = None,
    activity_type: str = "worker_started",
    activity_message: str | None = None,
    from_queue: bool = False,
    intake_paused: Callable[[], bool] | None = None,
) -> tuple[bool, str | None, dict[str, Any] | None]:
    agent = agent_config_for(config, request.agent_id)

    def original_task_available() -> bool:
        # Rotation and fallback also use parent_run_id. Only retry_due_workers
        # supplies the actual attempt whose backoff has expired.
        workers = state.get("workers") or {}
        if due_retry_parent is not None and (
            not parent_run_id or workers.get(parent_run_id) is not due_retry_parent
            or due_retry_parent.get("run_id") != parent_run_id
            or due_retry_parent.get("status") != "retry_backoff"
            or due_retry_parent.get("task_id") != request.task_id
            or due_retry_parent.get("agent_id") != agent["id"]
            or not queue_event_id or due_retry_parent.get("queue_event_id") != queue_event_id
        ):
            return False
        return not any(
            worker is not due_retry_parent and worker.get("task_id") == request.task_id and is_active_worker(worker)
            for worker in workers.values()
        )

    request_metadata = request.metadata if isinstance(request.metadata, dict) else {}
    role = task_role_for_dispatch_reason(request.reason)
    watched = _legacy_task_wakeup(request.reason)
    wakeup_reason = request.reason
    woken_for: str | None = None
    misnamed = _misnamed_request(request)
    if misnamed:
        console_log(f"refused delivery to {agent['id']} ({request.reason}): {misnamed}", quiet=SUPERVISOR_LOG_QUIET)
        return False, "dispatch_card_not_named", None
    if request_metadata.get("control_role") == "chair" and (role or watched):
        return False, "dispatch_role_contract_changed", None  # The chair looks after the board; it is nobody's owner.
    # A retry can retain metadata from an earlier phase, and an event can bring any. Derive access anew.
    for name in ("dispatch_access", "dispatch_merge_sha", "failed_evidence_snapshot"):
        request_metadata.pop(name, None)
    if request_metadata.get("dispatch_role") != role:
        request_metadata.pop("dispatch_role", None)
    exclude_run_ids = frozenset({parent_run_id}) if due_retry_parent is not None and parent_run_id else frozenset()
    if request.task_id and not role:
        live_status = _load_dispatch_board(config)
        if live_status is None:
            return False, "resource_admission:board_unreadable", None
        live_map = task_index_from_status(config, live_status)
        live_task = live_map.get(request.task_id)
        queued_task = request_metadata.get("task")
        is_control_run = in_control_mode(request_metadata)
        takes_current_scopes = _wakeup_without_scopes(request.reason, queued_task)
        if live_task is None and _missing_card_is_refused(
            config, request, is_control_run=is_control_run,
            known_elsewhere=bool(queue_event_id or parent_run_id or live_map),
        ):
            return False, _missing_card_refusal(live_map), None
        needs_seat = watched or wakeup_needs_seat(request.reason, request_metadata, live_task)
        if needs_seat:
            if live_task is None:
                return False, _missing_card_refusal(live_map), None
            if _legacy_wakeup_held(live_task, queued_task):
                return False, "dispatch_acceptance_review_changed", None
            if _legacy_wakeup_misrouted(config, request.reason, request.agent_id, live_task):
                return False, "dispatch_role_contract_changed", None
            if not isinstance(queued_task, Mapping):
                return False, "dispatch_write_scope_changed", None
        if not takes_current_scopes and (
            _write_scope_drifted(queued_task, live_task) or _writability_changed(queued_task, live_task)
        ):
            return False, "dispatch_write_scope_changed", None
        if needs_seat:
            if request_metadata.get("control_role") == "chair":
                return False, "dispatch_role_contract_changed", None
            decision, error = wakeup_decision(config, request.agent_id, live_task, live_map)
            if decision is None:
                return False, error, None
            # From here on it is the dispatch the card calls for, with that role's mode,
            # workspace, access and checks. The event itself carries no authority.
            request.reason = woken_for = decision.reason.value
            role = task_role_for_dispatch_reason(request.reason)
            if takes_current_scopes:
                queued_task = build_dispatch_event(live_task, decision.target_agent, request.reason, live_map)["task"]
                request_metadata["task"] = queued_task
            reclassified = _is_planning_card(queued_task) != _is_planning_card(live_task)
            _use_mode_of_card(request_metadata, live_task)
            queued_task = request_metadata["task"]
            # The queued text may still tell an owner to branch and commit, quote scopes the card had
            # then, or be about looking after the board.
            if role == "reviewer" or takes_current_scopes or is_control_run or reclassified:
                request.message = render_wakeup_message(
                    config,
                    {"task_id": request.task_id, "reason": request.reason, "task": queued_task},
                    request.agent_id,
                    status=live_status,
                )
        scope_conflict = _task_write_scope_delivery_conflict(
            config,
            state,
            request.task_id,
            live_task,
            queued_task,
            live_map,
            role=role,
            is_read_only=not role and is_control_run and _request_is_read_only(request, role),
            exclude_run_ids=exclude_run_ids,
        )
        if scope_conflict:
            return False, scope_conflict, None
    acceptance_review_dispatch = False
    acceptance_owner_dispatch = request.reason == "acceptance_ready_dispatch"
    development_owner_dispatch = role == "owner" and not acceptance_owner_dispatch
    if role == "owner" and not request.task_id:
        return False, "dispatch_acceptance_review_changed", None

    def dispatch_contract_error(
        board: dict[str, Any], task_map: dict[str, dict[str, Any]], target: str,
    ) -> str | None:
        task = task_map.get(request.task_id)
        if task is None:
            # Allow direct calls without a board. A queued, retried or already
            # bound request must not outlive its board entry.
            if queue_event_id or parent_run_id or task_map or request_metadata.get("dispatch_task_id"):
                return "dispatch_acceptance_review_changed"
            return _missing_card_refusal(task_map) if _card_is_required(config, request) else None
        if task.get(role) != target or not task_is_dispatch_eligible_for_agent(task, target, role):
            return "dispatch_role_contract_changed"
        if _write_scope_drifted(request_metadata.get("task"), task):
            return "dispatch_write_scope_changed"
        if _execution_branch_changed(config, request, task):
            return "dispatch_branch_changed"
        if development_owner_dispatch:
            if _writability_changed(request_metadata.get("task"), task):
                return "dispatch_write_scope_changed"
            if not same_engineering_assignment(task, request_metadata.get("task")):
                return "dispatch_acceptance_review_changed"
            if "engineering_continuation" in task:
                if request.reason != DomainDispatchReason.OWNED_IN_PROGRESS.value:
                    return "dispatch_acceptance_review_changed"
                if parent_run_id:
                    return "dispatch_event_already_delivered"
                refusal = _continuation_refusal(config, state, task, board, provider_report)
                if refusal:
                    return refusal
                if not original_task_available():
                    return "resource_admission:task_writer_active"
            # A todo can become in_progress before retry. Configuration may
            # narrow these routes, but cannot unlock a later lifecycle phase.
            if task.get("status") not in ("backlog", "todo", "in_progress"):
                return "dispatch_acceptance_review_changed"
            decision = resolve_domain_dispatch_target(task, task_map, ReadyDispatchPolicy.from_config(config))
            if (decision is None or decision.target_agent != target
                    or decision.reason not in (DomainDispatchReason.OWNED_READY, DomainDispatchReason.OWNED_IN_PROGRESS)):
                return "dispatch_acceptance_review_changed"
        return None

    evidence_snapshot = None
    if request.task_id and role:
        status = _load_dispatch_board(config)
        if status is None or not status and (queue_event_id or parent_run_id):
            return False, "resource_admission:board_unreadable", None
        task_map = task_index_from_status(config, status)
        task = task_map.get(request.task_id)
        _use_mode_of_card(request_metadata, task)
        snapshot_task = request_metadata.get("task") or {}
        if task is None and (acceptance_owner_dispatch or snapshot_task.get("acceptance_review_request") is not None):
            return False, "dispatch_acceptance_review_changed", None
        target = display_name_for(config, agent["id"])
        error = dispatch_contract_error(status, task_map, target)
        if error:
            return False, error, None
        if task is not None:
            if role == "reviewer" and any(snapshot_task.get(key) != task.get(key)
                                          for key in ("candidate_sha", "candidate_generation")):
                return False, "dispatch_candidate_changed", None
            review_request = snapshot_task.get("acceptance_review_request")
            if acceptance_owner_dispatch:
                decision = resolve_domain_dispatch_target(task, task_map, ReadyDispatchPolicy.from_config(config))
                if (decision is None or decision.reason.value != request.reason or decision.target_agent != target
                        or (snapshot_task.get("mutates_canonical") is False) != (task.get("mutates_canonical") is False)
                        or review_request != task.get("acceptance_review_request")
                        or any(snapshot_task.get(k) != task.get(k) for k in
                               ("candidate_sha", "candidate_generation", "reviewed_sha", "merge_sha"))):
                    return False, "dispatch_acceptance_review_changed", None
            if role == "reviewer" and (task.get("status") == "acceptance"
                    or is_failed_evidence_request(task.get("acceptance_review_request"))
                    or is_failed_evidence_request(review_request) or (
                    isinstance(review_request, dict) and review_request.get("state") == "pending")):
                current_request = pending_acceptance_review(task)
                decision = resolve_domain_dispatch_target(task, task_map,
                                                          ReadyDispatchPolicy.from_config(config))
                if (current_request is None or review_request != current_request or decision is None
                        or decision.reason.value != request.reason or decision.target_agent != target):
                    return False, "dispatch_acceptance_review_changed", None
                if not original_task_available():
                    return False, "dispatch_original_task_active", None
                if is_failed_evidence_request(current_request):
                    if snapshot_task.get("candidate_branch") != task.get("candidate_branch"):
                        return False, "dispatch_acceptance_review_changed", None
                    if not _failed_review_available(config, state, task, provider_report):
                        return False, "resource_admission:evidence_review_held", None
                acceptance_review_dispatch = True
            elif role == "reviewer" and task.get("ci_status") == "failure":
                return False, "dispatch_acceptance_review_changed", None
            dispatch_generation = task.get("candidate_generation") or ""
            if acceptance_review_dispatch or (acceptance_owner_dispatch and task.get("mutates_canonical") is not False):
                evidence_snapshot = review_request_snapshot(task, review_request)
                if evidence_snapshot is None:
                    return False, "dispatch_acceptance_review_changed", None
                request.metadata.update(dispatch_access="evidence_only")
                if is_failed_evidence_request(evidence_snapshot):
                    request.metadata["failed_evidence_snapshot"] = evidence_snapshot
                    dispatch_generation = failed_evidence_dispatch_generation(review_request)
                else:
                    request.metadata["dispatch_merge_sha"] = evidence_snapshot["merge_sha"]
            request.metadata.update({"dispatch_role": role, "dispatch_task_id": request.task_id,
                                     "dispatch_agent": target,
                                     "dispatch_candidate_sha": task.get("candidate_sha") or "",
                                     "dispatch_candidate_generation": dispatch_generation})
    adapter_name = delivery_mode_override or agent.get("adapter", "file_inbox")
    if adapter_name == "codex" and state.get("provider_pauses") and (
            codex_quota.dispatch_model(config, agent["id"], request_metadata)
            != codex_quota.dispatch_model(config, agent["id"])):
        expire_provider_pauses(config, state, provider_report, request=request)

    def launch_held() -> str | None:
        """Asked again once the worktree is there: a lease or a pause can come while Git is at work."""
        if intake_paused is not None and intake_paused():
            return "resource_admission:release_intake"
        # Queued events and retries can predate the failure, or override the
        # model used by the scheduler. Apply the same admission check to the
        # request the adapter will actually deliver. The inbox uses no provider.
        if (adapter_name != "file_inbox" or due_retry_parent is not None) and is_agent_dispatch_paused(
                config, state, agent["id"], provider_report=provider_report or {"providers": {}},
                request_metadata=request_metadata):
            return "resource_admission:provider_paused"
        return None

    held = launch_held()
    if held:
        return False, held, None
    admission_state = state
    if _relaunch_kind(due_retry_parent) == "rotation":
        # Unlike a retry's parent, a rotated attempt has given its slot up.
        admission_state = {
            **state, "workers": {key: item for key, item in state["workers"].items() if item is not due_retry_parent},
        }
    admission = resource_admission_decision(config, admission_state, request_metadata, agent_id=agent["id"])
    if not admission.allowed:
        reason = f"resource_admission:{admission.reason}"
        queue_record = queue_status(state, event_id_for_log) if event_id_for_log else {}
        if queue_record.get("blocked_reason") != reason:
            write_activity_log(
                config,
                {
                    "type": "worker_dispatch_deferred",
                    "task_id": request.task_id,
                    "provider": request.provider,
                    "target_agent": display_name_for(config, agent["id"]),
                    "queue_event_id": event_id_for_log,
                    "message": reason,
                    "execution_count": admission.execution_count,
                    "control_count": admission.control_count,
                    "heavy_count": admission.heavy_count,
                    "total_count": admission.total_count,
                },
            )
        return False, reason, None
    if request.task_id:
        # Checked again under the board lock; this one spares the worktree I/O.
        repeated = _same_task_delivery_conflict(
            config, state, request, queue_event_id=queue_event_id, parent_run_id=parent_run_id,
            is_read_only=_request_is_read_only(request, role), from_queue=from_queue,
            task_map=task_map if role else live_map,
        )
        if repeated:
            return False, repeated, None
        ensure_task_brief(config, task=(request.metadata or {}).get("task"), task_id=request.task_id)
    elif runtime_state_lost(config):
        return False, "resource_admission:runtime_state_unreadable", None
    # OPS-GIT-WORKFLOW-006: refuse dispatch when a fragile-surface diff is
    # uncommitted, so the next dispatch cannot quietly stash design-intent
    # work. Opt-in via `branch_strategy.worker_tree_guard.enabled`.
    guard_block = check_worker_tree_guard(config, reason=request.reason)
    if guard_block and not guard_block.get("log_only"):
        offender_summary = ", ".join(
            f"{item['path']} ~ {item['glob']}" for item in guard_block["offenders"][:5]
        )
        if len(guard_block["offenders"]) > 5:
            offender_summary += f" (+{len(guard_block['offenders']) - 5} more)"
        write_activity_log(
            config,
            {
                "type": "dispatch_blocked_dirty_tree",
                "task_id": request.task_id,
                "target_agent": display_name_for(config, agent["id"]),
                "reason": request.reason,
                "queue_event_id": event_id_for_log,
                "parent_run_id": parent_run_id,
                "dirty_paths": guard_block["dirty_paths"],
                "matched_globs": guard_block["matched_globs"],
                "message": (
                    "Worker dispatch refused: uncommitted fragile-surface diffs in working tree "
                    "(see docs/ops/branch-strategy.md §11). Anchor-commit required before next dispatch. "
                    f"Offenders: {offender_summary}"
                ),
            },
        )
        return False, "dispatch_blocked_dirty_tree", None
    if guard_block and guard_block.get("log_only"):
        write_activity_log(
            config,
            {
                "type": "dispatch_dirty_tree_warning",
                "task_id": request.task_id,
                "target_agent": display_name_for(config, agent["id"]),
                "reason": request.reason,
                "queue_event_id": event_id_for_log,
                "parent_run_id": parent_run_id,
                "dirty_paths": guard_block["dirty_paths"],
                "matched_globs": guard_block["matched_globs"],
                "message": (
                    "worker_tree_guard log_only canary: would have refused dispatch due to "
                    f"uncommitted fragile-surface diffs ({len(guard_block['offenders'])} offenders)."
                ),
            },
        )
    routing = route_task(request.task_id, config=config) if request.task_id else None
    workspace_root, task_branch, base_branch, workspace_source = ensure_execution_workspace(
        config,
        request,
        routing,
    )
    attach_workspace_metadata(config, request, workspace_root, task_branch, base_branch, workspace_source)
    provisioned = _directory_identity(workspace_root)
    request.metadata.update(_registration_of_workspace(config, workspace_root))

    task_payload = request_metadata.get("task")
    task_payload = task_payload if isinstance(task_payload, dict) else {}
    if acceptance_review_dispatch and (
            workspace_root == config_path(config, "status_file").parent.resolve()
            or workspace_source not in {"existing_review_worktree", "created_review_worktree"}
            or task_branch != task_payload.get("candidate_sha")):
        return False, "reviewer_workspace_unavailable:acceptance_review_requires_pinned_workspace", None
    if (
        role == "reviewer"
        and workspace_source in ("unresolvable_pinned_candidate", "fallback_canonical")
        and not task_is_noncanonical_report(task_payload)
    ):
        # Provisioning the reviewer's isolated workspace failed outright --
        # either the locked `candidate_sha` could not be resolved locally
        # even after `git fetch origin`, or `git worktree add` itself
        # failed. `attach_workspace_metadata` already put an honest warning
        # in the wake-up prompt, but a prompt warning is not a failed
        # dispatch: without this gate the reviewer was still launched in the
        # mutable canonical/owner workspace and a "running" worker record
        # was created for it (see SR-ORCH-REVIEW-WORKTREE-ISOLATION-20260923
        # R4-N1). Defer through the same queue/retry path `resource_admission`
        # already uses instead of ever delivering a review there.
        #
        # Explicit `mutates_canonical=false` report/verification reviews are
        # exempt: they have no Git candidate to isolate at all (candidate_sha
        # and candidate_branch are `not_applicable`), so `workspace_source`
        # is *always* `fallback_canonical` for them by construction, never a
        # transient failure. Gating on it here would defer these reviews
        # forever, since no owner Git ref will ever appear to resolve
        # (see SR-ORCH-REVIEW-WORKTREE-ISOLATION-20260923 R5-N1).
        reason = f"reviewer_workspace_unavailable:{workspace_source}"
        write_activity_log(
            config,
            {
                "type": "worker_dispatch_deferred",
                "task_id": request.task_id,
                "provider": request.provider,
                "target_agent": display_name_for(config, agent["id"]),
                "queue_event_id": event_id_for_log,
                "message": (
                    "Reviewer dispatch deferred: could not provision an isolated review "
                    f"workspace ({workspace_source}). Refusing to deliver into the canonical/owner "
                    "workspace."
                ),
            },
        )
        return False, reason, None

    delivery_failed_message: str | None = None
    # The new process can only write to the board after its lease is on disk.
    with _board_transaction(config):
        if request.task_id:
            # Worktree I/O can outlast handoff, review, merge, or write_scope
            # transfer. Re-verify the live board once under the canonical
            # transaction lock before calling the adapter or recording a lease.
            current_status = _load_dispatch_board(config)
            if current_status is None or not current_status and (queue_event_id or parent_run_id):
                return False, "resource_admission:board_unreadable", None
            current_map = task_index_from_status(config, current_status)
            current_live = current_map.get(request.task_id)
            misnamed = _misnamed_request(request)
            if misnamed:
                return False, "dispatch_card_not_named", None
            if woken_for is None and wakeup_needs_seat(request.reason, request_metadata, current_live):
                return False, "dispatch_acceptance_review_changed", None  # The card was not there a moment ago.
            if woken_for:
                if current_live is None:
                    return False, _missing_card_refusal(current_map), None
                if _legacy_wakeup_held(current_live, task_payload):
                    return False, "dispatch_acceptance_review_changed", None
                if _legacy_wakeup_misrouted(config, wakeup_reason, request.agent_id, current_live):
                    return False, "dispatch_role_contract_changed", None
                if not isinstance(request_metadata.get("task"), Mapping):
                    return False, "dispatch_write_scope_changed", None
                decision, error = wakeup_decision(config, request.agent_id, current_live, current_map)
                if decision is None:
                    return False, error, None
                if not _same_dispatch_phase(woken_for, decision.reason.value):
                    return False, "dispatch_acceptance_review_changed", None
            if not role and current_live is None and _missing_card_is_refused(
                config, request, is_control_run=is_control_run,
                known_elsewhere=bool(queue_event_id or parent_run_id or current_map or live_map),
            ):
                return False, _missing_card_refusal(current_map), None
            if not role and current_live is not None and _write_scope_drifted(request_metadata.get("task"), current_live):
                return False, "dispatch_write_scope_changed", None
            if role:
                error = dispatch_contract_error(current_status, current_map, target)
                if error:
                    return False, error, None
                planned = request_metadata.get("mode") == "planning"
                if current_live is not None and _is_planning_card(current_live) != planned:
                    # The workspace is the one for the other class; the next attempt gets its own.
                    return False, "resource_admission:task_class_changed", None
                current_task_check = current_map.get(request.task_id)
                if (
                    role == "reviewer"
                    and current_task_check is not None
                    and any(
                        task_payload.get(key) != current_task_check.get(key)
                        for key in ("candidate_sha", "candidate_generation")
                    )
                ):
                    return False, "dispatch_candidate_changed", None
            is_read_only_delivery = acceptance_review_dispatch or _request_is_read_only(request, role)

            def other_run_in_the_way() -> str | None:
                """Goes by the runs on file alone; the lease is only taken if it still holds then."""
                conflict = _same_task_delivery_conflict(
                    config, state, request, queue_event_id=queue_event_id, parent_run_id=parent_run_id,
                    is_read_only=is_read_only_delivery, from_queue=from_queue, task_map=current_map,
                ) or _task_write_scope_delivery_conflict(
                    config,
                    state,
                    request.task_id,
                    current_live,
                    request_metadata.get("task"),
                    current_map,
                    role=role,
                    is_read_only=is_read_only_delivery,
                    exclude_run_ids=exclude_run_ids,
                )
                if conflict:
                    return conflict
                try:
                    in_use = _workspace_is_in_use(
                        config, state, parent_run_id, request.metadata, current_map, beside_task_id=request.task_id,
                    )
                except (OSError, ValueError):
                    return "resource_admission:runtime_state_unreadable"
                return "resource_admission:workspace_in_use" if in_use else None

            conflict = other_run_in_the_way()
            if conflict:
                return False, conflict, None
            if not _workspace_is_as_provisioned(config, request.metadata, provisioned):
                return False, "resource_admission:workspace_changed", None
            if acceptance_owner_dispatch or acceptance_review_dispatch:
                current_task = current_map.get(request.task_id) or {}
                current_decision = resolve_domain_dispatch_target(
                    current_task,
                    current_map,
                    ReadyDispatchPolicy.from_config(config),
                )
                if (current_task.get("acceptance_review_request") != task_payload.get("acceptance_review_request")
                        or (evidence_snapshot is None and current_task.get("mutates_canonical") is not False)
                        or review_request_snapshot(current_task, current_task.get("acceptance_review_request")) != evidence_snapshot
                        or current_decision is None or current_decision.reason.value != request.reason
                        or current_decision.target_agent != request.metadata["dispatch_agent"]
                        or not task_is_dispatch_eligible_for_agent(current_task, current_decision.target_agent, role)):
                    return False, "dispatch_acceptance_review_changed", None
                if not _failed_review_available(config, state, current_task, provider_report):
                    return False, "resource_admission:evidence_review_held", None
                if not original_task_available():
                    return False, "dispatch_original_task_active", None
                # The evidence or deadline can change during worktree I/O. Compare the
                # live board with the last completed attempt for this worker lane.
                if acceptance_owner_dispatch and _ready_dispatch_must_wait(
                        state, request.task_id, current_task, current_map, agent["id"]):
                    return False, "acceptance_redispatch_deferred", None
            if _writability_changed(task_payload, current_live):
                return False, "dispatch_write_scope_changed", None
            if (
                is_read_only_delivery
                or (current_live or task_payload).get("mutates_canonical") is False
                or request.metadata.get("dispatch_access") == "evidence_only"
            ):
                # Landing checks paths only against declared scopes, so without any it takes
                # every path. The relay needs a branch to land on; without one the run stays local.
                # A card that is read-only now has none, whatever the request says of it, and neither
                # has the acceptance of a merged delivery: its scopes can be someone else's by now. A review
                # keeps its detached worktree, and the lease says which candidate is in there.
                request.metadata.pop("task_branch", None)

        # A card's lease always goes on file, also when that takes making the directory for a first start.
        can_persist_lease = bool(
            isinstance(config, dict)
            and (config.get("paths") or {}).get("state_file")
            and (request.task_id or config_path(config, "state_file").parent.exists())
        )
        provisional_run_id: str | None = None
        continuing = bool(request.task_id and development_owner_dispatch and current_live
                          and "engineering_continuation" in current_live)
        if can_persist_lease and request.task_id:
            # Reserve a durable write-ahead lease BEFORE invoking adapter.deliver()
            # so a crash or post-deliver state_file write error cannot leave a
            # delivered worker invisible to transfers or concurrent dispatchers.
            provisional_run_id = new_runtime_id(f"lease-{request.provider}")
            provisional_worker = {
                "run_id": provisional_run_id,
                "provider": request.provider,
                "agent_id": agent["id"],
                "role": "chair" if request_metadata.get("control_role") == "chair" else "worker",
                "task_id": request.task_id,
                "status": "started",
                "delivery_phase": "delivering",
                "adapter": adapter_name,
                "last_event_at": utc_now(),
                # To the fraction of a second: it tells what an earlier run of the same name left from what this one does.
                "reserved_at": datetime.now(timezone.utc).isoformat(),
                "attempt_count": attempt_count,
                "queue_event_id": queue_event_id,
                "workspace_root": str(workspace_root),
                "canonical_root": str(config_path(config, "status_file").parents[0].resolve()),
                "task_branch": task_branch,
                "workspace_git_dir": request.metadata.get("workspace_git_dir"),
                "workspace_registered_at": request.metadata.get("workspace_registered_at"),
                "workspace_source": workspace_source,
                "request_snapshot": request_snapshot(request),
                "parent_run_id": parent_run_id,
                "retry_count": retry_count,
                "track": routing.track if routing else None,
                "base_branch": routing.base_branch if routing else None,
                "publish_branch": routing.publish_branch if routing else None,
            }

            followed = (state.get("workers") or {}).get(parent_run_id) or (
                {"run_id": parent_run_id, "task_id": request.task_id} if parent_run_id else None
            )

            def lease_refusal() -> str | None:
                # Whoever saves the state, or asks for an approval, does not take the board lock, so a run or a
                # request can have come on file since the check.
                conflict = launch_held()
                if conflict is None and continuing:
                    conflict = _continuation_refusal(config, state, current_live, current_status)
                if conflict is None and followed is not None:
                    conflict = _open_request_of(config, followed)
                conflict = conflict or other_run_in_the_way()
                if conflict is None:
                    _give_up_orphaned_leases(config, state, request.task_id)
                return conflict

            try:
                open_worker_lease(
                    config,
                    state,
                    provisional_run_id,
                    provisional_worker,
                    refusal=lease_refusal,
                    beside=approval_repository(config).lock()
                    if (followed or continuing) and config["paths"].get("approval_queue") else None,
                    save_fn=save_runtime_state,
                )
            except LeaseRefused as exc:
                return False, exc.reason, None
            except RuntimeStateLost as exc:
                console_log(f"nothing is delivered without a lease: {exc}", quiet=SUPERVISOR_LOG_QUIET)
                return False, "resource_admission:runtime_state_unreadable", None
            state.setdefault("workers", {})[provisional_run_id] = provisional_worker
        else:
            held = launch_held()
            if held:
                return False, held, None

        adapter = build_adapter(adapter_name, config=config, provider_capabilities=provider_report)
        with _launch_identity(provisional_run_id):
            result = adapter.deliver(request)
        if not result.ok:
            if provisional_run_id is not None:
                state.setdefault("workers", {}).pop(provisional_run_id, None)
                release_worker_lease(
                    config,
                    state,
                    provisional_run_id,
                    save_fn=save_runtime_state,
                )
            delivery_failed_message = result.error or result.notes or "Worker delivery failed."
        else:
            worker_run_id = result.run_id or new_runtime_id(request.provider)
            provider_identity = provider_info_for_agent(config, provider_report, agent["id"]).get("identity")
            # Branch-strategy routing: stamp the worker record with the integration
            # track it belongs to so the dashboard, promote-nightly workflow, and
            # any downstream PR-creation can see where this work is supposed to land.
            # See docs/ops/branch-strategy.md §4 and orchestrator-integration-guide.md.
            worker_record = {
                "run_id": worker_run_id,
                "provider": request.provider,
                "agent_id": agent["id"],
                "identity": provider_identity if isinstance(provider_identity, dict) else None,
                "role": "chair" if request_metadata.get("control_role") == "chair" else "worker",
                "task_id": request.task_id,
                "session_id": result.session_id,
                "mode": result.mode,
                "status": "manual_pending" if result.manual_confirmation_required and not result.auto_delivered else "running",
                "last_event_at": utc_now(),
                "deferred_action": None,
                "resume_token": result.resume_token or result.session_id,
                "pr_url": normalize_pr_url(config, result.pr_url),
                "session_url": result.session_url,
                "attempt_count": attempt_count,
                "queue_event_id": queue_event_id,
                "command": result.command,
                "log_path": result.log_path,
                "payload_path": result.payload_path,
                "result_path": (result.metadata or {}).get("result_path"),
                "pid": result.pid,
                "notes": result.notes,
                "metadata": result.metadata,
                "worker_unit": (result.metadata or {}).get("worker_unit"),
                "workspace_root": str(workspace_root),
                "canonical_root": str(config_path(config, "status_file").parents[0].resolve()),
                "task_branch": task_branch,
                "workspace_git_dir": request.metadata.get("workspace_git_dir"),
                "workspace_registered_at": request.metadata.get("workspace_registered_at"),
                "workspace_source": workspace_source,
                "request_snapshot": request_snapshot(request),
                "parent_run_id": parent_run_id,
                "retry_count": retry_count,
                "next_retry_at": None,
                "last_error": None,
                "last_error_kind": None,
                "last_error_summary": None,
                "last_evidence_ref": None,
                "reservation_id": provisional_run_id,
                "track": routing.track if routing else None,
                "base_branch": routing.base_branch if routing else None,
                "publish_branch": routing.publish_branch if routing else None,
                "gate_layer": "feat" if routing else None,
                "routing_matched_rule": routing.matched_rule_index if routing else None,
            }
            worker_record["identity"] = codex_quota.worker_identity(config, worker_record)
            if can_persist_lease:
                def save_delivery(config, disk_state):
                    _remember_continuation_delivery(disk_state, current_live)
                    save_runtime_state(config, disk_state)

                has_traces = None
                try:
                    has_traces = _run_name_has_traces(
                        config, worker_run_id, provisional_worker if provisional_run_id is not None else None, worker_record,
                    )
                    open_worker_lease(
                        config,
                        state,
                        worker_run_id,
                        worker_record,
                        replace_run_id=provisional_run_id,
                        clear_pause_task_id=request.task_id,
                        name_has_traces=has_traces is not False,
                        save_fn=save_delivery if continuing else save_runtime_state,
                    )
                except BaseException:
                    if provisional_run_id is not None:
                        # The reservation stays in this copy as well: the name may be that of another run it has.
                        _keep_launch_record(config, provisional_run_id, {**worker_record, "name_has_traces": has_traces})
                    raise
            if provisional_run_id is not None and provisional_run_id != worker_run_id:
                state.setdefault("workers", {}).pop(provisional_run_id, None)
            state.setdefault("workers", {})[worker_run_id] = worker_record
            if continuing:
                _remember_continuation_delivery(state, current_live)
            clear_dispatch_pause(state, task_id=request.task_id, worker_run_id=worker_run_id)
    if delivery_failed_message is not None:
        write_activity_log(
            config,
            {
                "type": "worker_failed",
                "task_id": request.task_id,
                "target_agent": display_name_for(config, agent["id"]),
                "delivery_mode": result.mode,
                "message": delivery_failed_message,
                "queue_event_id": event_id_for_log,
                "parent_run_id": parent_run_id,
            },
        )
        return False, delivery_failed_message, None
    write_activity_log(
        config,
        {
            "type": activity_type,
            "task_id": request.task_id,
            "target_agent": display_name_for(config, agent["id"]),
            "provider": request.provider,
            "delivery_mode": result.mode,
            "message": activity_message or f"Worker started via {result.adapter}: {request.reason}",
            "queue_event_id": event_id_for_log,
            "worker_run_id": worker_run_id,
            "parent_run_id": parent_run_id,
            "command_summary": summarize_command_for_activity_log(result.command),
            "log_path": result.log_path,
            "payload_path": result.payload_path,
        },
    )
    return True, worker_run_id, result.as_dict()


def _skip_stale_dispatch(
    config: dict[str, Any], event: dict[str, Any], record: dict[str, Any], message: str,
) -> None:
    record.update(status="completed", processed_at=utc_now(), skip_reason="stale_dispatch_event")
    for key in ("error", "blocked_reason", "next_retry_at"):
        record.pop(key, None)
    write_activity_log(
        config,
        {
            "type": "wake_skipped",
            "task_id": event.get("task_id"),
            "target_agent": event.get("target_display_name") or event.get("target_agent"),
            "message": message,
            "queue_event_id": event["event_id"],
        },
    )


def _queue_worker_status(worker: dict[str, Any]) -> str:
    return "manual_pending" if worker["status"] in {"manual_pending", "waiting_approval", "suspended_approval"} else "started"


def process_queue(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any],
    *,
    intake_paused: Callable[[], bool] | None = None,
) -> bool:
    changed = False
    status = _load_dispatch_board(config) or {}
    task_map = task_index_from_status(config, status)
    active_statuses = {str(value) for value in ready_dispatch_settings(config).get("active_worker_statuses", [])}
    for event in load_event_queue(config):
        event_id = event.get("event_id")
        if not event_id:
            continue
        record = queue_status(state, event_id)
        if record.get("status") in {"started", "manual_pending", "completed", "failed"}:
            continue
        # Receipts can revert within the queue key's one-second timestamp.
        # A capacity retry may be later than the original evidence deadline.
        task_id = str(event.get("task_id") or "")
        task = task_map.get(task_id)
        evidence_wait = (
            event.get("reason") == DomainDispatchReason.ACCEPTANCE_READY.value
            and task is not None
            and _ready_dispatch_must_wait(state, task_id, task, task_map, str(event.get("target_agent") or ""))
        )
        if record.get("status") == "waiting_capacity" and not evidence_wait:
            next_retry = parse_runtime_timestamp(record.get("next_retry_at"))
            if next_retry is not None and next_retry > datetime.now(timezone.utc):
                continue
        active_worker = next(
            (
                worker
                for worker in state.get("workers", {}).values()
                if worker.get("queue_event_id") == event_id and worker.get("status") in active_statuses
            ),
            None,
        )
        if active_worker:
            desired_status = _queue_worker_status(active_worker)
            if record.get("status") != desired_status or record.get("run_id") != active_worker.get("run_id"):
                record["status"] = desired_status
                record["run_id"] = active_worker.get("run_id") or event_id
                record["processed_at"] = record.get("processed_at") or utc_now()
                changed = True
            continue
        evidence_wait_message = f"Skipped evidence collection for {task_id} because the previous wait still applies."
        # Without the board nothing can be called stale; the delivery defers the event instead.
        skip_message = evidence_wait_message if evidence_wait else (
            None if task_id and not status else stale_dispatch_skip_message(config, event, task_map)
        )
        if skip_message:
            _skip_stale_dispatch(config, event, record, skip_message)
            changed = True
            continue
        if disk_guard_dispatch_blocked(config, state):
            changed = mark_dispatch_deferred_by_disk_guard(
                config,
                state,
                record,
                event_id=event_id,
                task_id=event.get("task_id"),
                target_agent=event.get("target_display_name") or event.get("target_agent"),
            ) or changed
            continue
        if not isinstance(event.get("message"), str) or not event["message"].strip():
            # Never let a malformed persisted event crash the supervisor or be auto-delivered.
            record["status"] = "manual_pending"
            record["processed_at"] = utc_now()
            record["error"] = "invalid_queue_event_missing_message"
            write_activity_log(
                config,
                {
                    "type": "wake_manual_pending",
                    "task_id": event.get("task_id"),
                    "target_agent": event.get("target_display_name") or event.get("target_agent"),
                    "message": "Queue event is missing a non-empty delivery message; manual reconciliation required.",
                    "queue_event_id": event_id,
                },
            )
            changed = True
            continue
        request = build_request(config, event)
        next_attempt = int(record.get("attempt_count", 0)) + 1
        ok, outcome, _ = start_worker_for_request(
            config,
            state,
            provider_report,
            request,
            queue_event_id=event_id,
            attempt_count=next_attempt,
            event_id_for_log=event_id,
            from_queue=True,
            intake_paused=intake_paused,
        )
        if not ok:
            if outcome == "dispatch_event_already_delivered":
                running = _adopt_delivered_attempt(config, state, event_id)
                if running is None:
                    _skip_stale_dispatch(config, event, record, f"Queued event {event_id} was already delivered.")
                else:
                    record.update(status=_queue_worker_status(running), run_id=running.get("run_id"),
                                  processed_at=utc_now())
                changed = True
                continue
            if outcome == "acceptance_redispatch_deferred":
                _skip_stale_dispatch(config, event, record, evidence_wait_message)
                changed = True
                continue
            deferred = str(outcome or "").startswith(("resource_admission:", "reviewer_workspace_unavailable:"))
            record["status"] = "waiting_capacity" if deferred else "failed"
            record["error"] = outcome
            if deferred:
                seconds = max(1, int((config.get("supervisor") or {}).get("dispatch_defer_retry_seconds", 15)))
                record["next_retry_at"] = (
                    datetime.now(timezone.utc) + timedelta(seconds=seconds)
                ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
                record["blocked_reason"] = outcome
            changed = True
            continue

        now = utc_now()
        record.update(attempt_count=next_attempt, last_attempt_at=now, processed_at=now,
                      run_id=outcome, status=_queue_worker_status(state["workers"][outcome]))
        record.pop("error", None)
        record.pop("blocked_reason", None)
        record.pop("next_retry_at", None)
        changed = True
    return changed


def pid_is_alive(pid: int | None) -> bool:
    if not pid:
        return False
    proc_stat = Path(f"/proc/{pid}/stat")
    try:
        stat_text = proc_stat.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        stat_text = ""
    if stat_text:
        parts = stat_text.split()
        if len(parts) >= 3 and parts[2] == "Z":
            reap_child_pid(pid)
            return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def terminate_worker_pid(pid: int | None) -> bool:
    if not pid:
        return False
    if not _signal_worker_pid(int(pid), signal.SIGTERM):
        return False
    deadline = time.time() + WORKER_TERM_GRACE_SECONDS
    while time.time() < deadline:
        if not pid_is_alive(pid):
            reap_child_pid(pid)
            return True
        time.sleep(WORKER_TERM_POLL_SECONDS)
    # SIGKILL failing here means the pid is already gone, which is the outcome
    # we wanted; SIGTERM was delivered either way.
    _signal_worker_pid(int(pid), signal.SIGKILL)
    reap_child_pid(pid)
    return True


def terminate_worker_pids(
    pids: Iterable[int | None],
    *,
    budget_seconds: float = SHUTDOWN_TOTAL_BUDGET_SECONDS,
) -> dict[int, bool]:
    """SIGTERM every worker at once, then collect them all against one deadline.

    Terminating serially cost WORKER_TERM_GRACE_SECONDS per worker, so stopping
    a full fleet (`supervisor.resource_guard.max_total_workers` is 12) spent
    ~12s of systemd's 30s TimeoutStopSec waiting out grace periods that could
    have overlapped. Signalling first and waiting once bounds the sweep by the
    grace period plus polling no matter how many workers are running.

    Returns {pid: whether a stop signal was delivered}.
    """
    targets = [int(pid) for pid in pids if pid]
    if not targets:
        return {}
    delivered = {pid: _signal_worker_pid(pid, signal.SIGTERM) for pid in targets}
    pending = [pid for pid, ok in delivered.items() if ok]
    deadline = time.time() + min(WORKER_TERM_GRACE_SECONDS, budget_seconds)
    while pending and time.time() < deadline:
        pending = [pid for pid in pending if _still_running_after_reap(pid)]
        if pending:
            time.sleep(WORKER_TERM_POLL_SECONDS)
    for pid in pending:
        _signal_worker_pid(pid, signal.SIGKILL)
        reap_child_pid(pid)
    return delivered


def _still_running_after_reap(pid: int) -> bool:
    if pid_is_alive(pid):
        return True
    reap_child_pid(pid)
    return False


def normalize_pr_url(config: dict[str, Any], url: str | None) -> str | None:
    if not url:
        return None
    repo = (((config.get("github_bus") or {}).get("repo")) or "").strip()
    if not repo:
        return url
    expected = f"github.com/{repo}/"
    if "github.com/" in url and expected not in url:
        return None
    return url


def file_iso_mtime(path: Path) -> str | None:
    if not path.exists():
        return None
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _agy_stream_productive_event_count(content: str) -> int | None:
    """Count agy `--output-format stream-json` events that are real turn progress.

    agy's stream floods the log with `step_update` events as the turn runs,
    including repeated `error_message` steps while it retries/stalls
    internally; those advance the log's mtime without the turn actually
    moving forward. Returns ``None`` when the log has no agy event-shaped
    JSON at all, so callers fall back to plain mtime-based visibility for
    every other adapter's log format.

    Otherwise returns a count of turn steps that actually represent forward
    progress, so `update_from_log` can tell transport visibility (bytes were
    appended) apart from productive progress (the turn advanced):

    - `step_update` entries are deduplicated by `(conversation_id,
      step_index)`, so a replayed/duplicated line for an already-seen step
      never inflates the count.
    - an `agent_response` step immediately followed by an `error_message`
      step (same conversation, next step_index) is a failed attempt, not
      progress -- agy's stream shows this as a continuous retry-then-fail
      loop while a turn is stuck, and none of those attempts ever produced
      a usable response.
    - an `agent_response` step with no known successor yet, and no terminal
      `result` event yet, is *unconfirmed*: a later append could still
      reveal it as a failed retry, so it is not counted until a following
      event (another step, or the terminal result) proves it wasn't. Without
      this, a from-scratch recount on every poll credits each retry's
      optimistic response immediately, an `error_message` invalidates it,
      and the *next* retry's optimistic response gets credited all over
      again -- so repeated failed retries keep re-triggering recovery and
      resetting the stall clock even though the turn never produces a
      usable response.
    - the terminal `result` event only counts when its status is not
      `ERROR`; a structured failure is not progress no matter how much
      stream noise led up to it.
    - `step_update` and `result` payloads are only trusted when their
      nested `step_update`/`result` value is actually a dict. Some other
      providers' logs reuse the `event` field name with a differently
      shaped value (e.g. a plain string), which must neither crash this
      parser nor be misidentified as agy-shaped.
    - a `result` event only establishes agy's schema when the nested dict
      carries a `status` key, mirroring
      ``worker_failure_detector._is_antigravity_result_event``. Some other
      providers' logs reuse `{"event": "result", ...}` with an unrelated
      dict shape (e.g. `{"message": "Task complete"}`), which must not be
      misidentified as agy-shaped either.

    Callers must still scope this to a worker whose configured adapter is
    actually antigravity: captured tool output that happens to embed a
    literal agy stream-json line (e.g. another worker's log inspected via
    `cat`) can carry this exact shape without the worker itself being an
    agy process.
    """
    found_schema = False
    steps: dict[tuple[str, int], str] = {}
    step_order: list[tuple[str, int]] = []
    result_statuses: list[str] = []
    for line in content.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        event = payload.get("event")
        if event == "step_update":
            step = payload.get("step_update")
            if not isinstance(step, dict):
                continue
            found_schema = True
            try:
                step_index = int(step.get("step_index"))
            except (TypeError, ValueError):
                continue
            key = (str(step.get("conversation_id") or ""), step_index)
            if key not in steps:
                step_order.append(key)
            steps[key] = str(step.get("step_type") or "").strip()
        elif event == "result":
            result = payload.get("result")
            if not isinstance(result, dict) or "status" not in result:
                continue
            found_schema = True
            result_statuses.append(str(result.get("status") or "").strip().upper())
    if not found_schema:
        return None
    turn_finished = bool(result_statuses)
    last_key = step_order[-1] if step_order else None
    count = 0
    for key in step_order:
        conversation_id, step_index = key
        step_type = steps[key]
        if step_type == "error_message":
            continue
        if step_type == "agent_response":
            next_type = steps.get((conversation_id, step_index + 1))
            if next_type == "error_message":
                continue
            if next_type is None and key == last_key and not turn_finished:
                continue
        count += 1
    count += sum(1 for status in result_statuses if status and status != "ERROR")
    return count


# agy prints this plain-text line when its turn has yielded to commands it moved
# to the background, then stays silent until one of them ends.
AGY_BACKGROUND_WAIT_PREFIX = "root agent idle; waiting"


def _agy_stream_tail_is_retrying(content: str) -> bool:
    """Whether an agy stream currently ends inside an error/retry loop.

    An `error_message` step or an `ERROR` result enters the loop. It lasts
    until the stream shows the turn moved on: a new step of any other type, a
    non-error result, or agy announcing that it is idle waiting for background
    tasks. A lone `agent_response` does not leave the loop, because the next
    `error_message` may still invalidate it, and neither does a replayed step.
    """
    retrying = False
    seen_steps: set[tuple[str, str]] = set()
    for line in content.splitlines():
        line = line.strip()
        if line.startswith(AGY_BACKGROUND_WAIT_PREFIX):
            retrying = False
            continue
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        event = payload.get("event")
        detail = payload.get(event) if event in ("step_update", "result") else None
        if not isinstance(detail, dict):
            continue
        if event == "result":
            status = str(detail.get("status") or "").strip().upper()
            if status:
                retrying = status == "ERROR"
            continue
        key = (str(detail.get("conversation_id") or ""), str(detail.get("step_index")))
        step_type = str(detail.get("step_type") or "").strip()
        if step_type == "error_message":
            retrying = True
        elif step_type != "agent_response" and key not in seen_steps:
            retrying = False
        seen_steps.add(key)
    return retrying


def update_from_log(config: dict[str, Any], worker: dict[str, Any]) -> None:
    log_path_value = worker.get("log_path")
    if not log_path_value:
        return
    log_path = Path(log_path_value)
    if not log_path.exists():
        return
    mtime = file_iso_mtime(log_path)
    try:
        content = log_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        content = None
    # Only a worker whose *configured* adapter is antigravity may ever be
    # treated as agy-shaped. Matching on log content shape alone (any
    # `{"event": ...}` line) misidentifies other adapters' logs: a Codex
    # worker that captures tool output embedding a literal agy stream-json
    # line (e.g. `cat`-ing another worker's agy log) would otherwise gain
    # `_agy_stream_productive_event_count` and have its own ordinary
    # progress ignored by the agy-only stall-clock logic below.
    agent = agent_config_for(config, str(worker.get("agent_id") or worker.get("provider") or ""))
    is_agy_adapter = str(agent.get("adapter") or "") == "antigravity"
    productive_count = (
        _agy_stream_productive_event_count(content) if content is not None and is_agy_adapter else None
    )
    if productive_count is None:
        worker["_agy_retry_noise_detected"] = False
        if mtime and (not worker.get("last_event_at") or mtime > worker.get("last_event_at", "")):
            worker["last_event_at"] = mtime
    else:
        # The baseline is recorded on every call, not only inside the
        # mtime-advanced branch below. `file_iso_mtime` truncates to whole
        # seconds, so two polls landing in the same second used to skip
        # storing this counter entirely on the poll that first observed a
        # real step (last_event_at was unchanged that tick, so the old code
        # never ran `worker["_agy_stream_productive_event_count"] = ...`).
        # The next poll then compared against a phantom zero baseline and
        # credited every already-seen step as fresh progress, which is
        # exactly how a trailing error-only append on an already-observed
        # log used to falsely mark a stalled worker as recovered.
        previous_count = int(worker.get("_agy_stream_productive_event_count") or 0)
        worker["_agy_stream_productive_event_count"] = productive_count
        # last_event_at only moves on productive gain, so once any
        # non-productive line lands this stays true on every later poll, not
        # just the poll that saw the append. That alone is therefore not
        # evidence of retry noise: agy's one-line background-wait notice looks
        # the same while a long test keeps running. Only a stream that ends in
        # an error/retry loop loses its CPU-tick activity credit, and it stays
        # lost through the quiet gaps between retries.
        log_bytes_advanced = bool(mtime and (not worker.get("last_event_at") or mtime > worker.get("last_event_at", "")))
        worker["_agy_retry_noise_detected"] = (
            log_bytes_advanced
            and not (productive_count > previous_count)
            and _agy_stream_tail_is_retrying(content)
        )
        if (
            productive_count > previous_count
            and log_bytes_advanced
        ):
            worker["last_event_at"] = mtime
    if content is None:
        return
    for line in content.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not worker.get("session_id") and payload.get("session_id"):
            worker["session_id"] = payload.get("session_id")
            worker.setdefault("resume_token", worker["session_id"])
        if payload.get("type") == "result":
            if payload.get("stop_reason") == "tool_deferred":
                worker["status"] = "waiting_approval"
                worker["deferred_tool_use"] = payload.get("deferred_tool_use")
            if payload.get("pr_url") and not worker.get("pr_url"):
                worker["pr_url"] = normalize_pr_url(config, payload.get("pr_url"))
            if payload.get("session_url") and not worker.get("session_url"):
                worker["session_url"] = payload.get("session_url")
    if not worker.get("session_id"):
        session_id = session_named_in(content)
        if session_id:
            worker["session_id"] = session_id
            worker.setdefault("resume_token", session_id)
    if not worker.get("pr_url"):
        for url in URL_PATTERN.findall(content):
            if "/pull/" in url:
                worker["pr_url"] = normalize_pr_url(config, url)
                break
    worker["pr_url"] = normalize_pr_url(config, worker.get("pr_url"))
    if not worker.get("session_url"):
        for url in URL_PATTERN.findall(content):
            if "/agent" in url or "/sessions/" in url:
                worker["session_url"] = url
                break


def resolve_terminal_worker_reason(worker: dict[str, Any], reason: str) -> str:
    if reason != PREMATURE_EXIT_REASON:
        return reason
    detected = detect_worker_failure(worker)
    return detected or reason


def classify_worker_failure(config: dict[str, Any], worker: dict[str, Any], reason: str | None) -> dict[str, Any]:
    return classify_domain_failure(config, worker, reason).as_mapping()


def infer_pause_resume_at(reason: str | None, *, paused_at: datetime | None = None) -> float | None:
    return infer_domain_pause_resume_at(reason, paused_at=paused_at)


def worker_retry_settings(config: dict[str, Any], provider: str | None) -> dict[str, Any]:
    return domain_retry_settings(config, provider)


def provider_info_for_agent(
    config: dict[str, Any],
    provider_report: dict[str, Any],
    agent_id: str,
) -> dict[str, Any]:
    provider_key = provider_report_key_for_agent(config, agent_id)
    candidates = [provider_key, normalize_agent_id(agent_id)]
    providers = (provider_report.get("providers", {}) or {}) if isinstance(provider_report, dict) else {}
    for candidate in candidates:
        info = providers.get(candidate)
        if isinstance(info, dict):
            return info
    return {}


def provider_pause_registry(state: dict[str, Any]) -> dict[str, Any]:
    state["provider_pause_schema"] = 3
    return state.setdefault("provider_pauses", {})


def _hydrate_reason_hint_resume_at(state: dict[str, Any], agent_id: str, entry: dict[str, Any]) -> float | None:
    kind = str(entry.get("kind") or "")
    if kind not in {"quota", "capacity"}:
        return None
    resume_at = entry.get("resume_at")
    if resume_at is not None:
        try:
            return float(resume_at)
        except (TypeError, ValueError):
            return None
    hinted = infer_pause_resume_at(
        str(entry.get("reason") or ""),
        paused_at=parse_runtime_timestamp(str(entry.get("paused_at") or "")),
    )
    if hinted is None:
        return None
    entry["resume_at"] = hinted
    entry["resume_at_source"] = "reason_hint"
    return hinted


def _quota_pause_key(registry: dict[str, Any], entry: dict[str, Any]) -> str:
    """Keep the original pool key for the first hold, isolate other models.

    The pool still determines admission and probe throttling. Only the stored
    failure and its retirement need a model-specific key. Reuse that key even
    after the original hold expires, so a repeat failure updates one record.
    """
    pool = entry.get("quota_pool")
    key = f"pool:{pool}"
    if "model" not in entry:
        return key
    # Encode both parts unambiguously, including an unknown launch model.
    model_key = "pool-model:" + json.dumps([pool, entry["model"]], separators=(",", ":"))
    if model_key in registry:
        return model_key
    previous = registry.get(key)
    if not isinstance(previous, dict) or previous.get("model") == entry["model"]:
        return key
    # As in codex_quota.recovered, a missing legacy model can be inferred
    # from a per-model pool, never from a fixed scope or an explicit None.
    if "model" not in previous and not (previous.get("quota_scope") or entry.get("quota_scope")):
        return key
    return model_key


def pause_provider(
    state: dict[str, Any],
    agent_id: str,
    reason: str,
    *,
    kind: str,
    reset_seconds: int | None = None,
    identity: dict[str, Any] | None = None,
    model: str | None = None,
    worker_run_id: str | None = None,
) -> None:
    normalized = normalize_agent_id(agent_id) or str(agent_id).strip()
    resume_at = (
        datetime.now(timezone.utc).timestamp() + reset_seconds
        if reset_seconds is not None
        else None
    )
    resume_source = "reset_seconds" if reset_seconds is not None else None
    if kind in {"quota", "capacity"}:
        hinted = infer_pause_resume_at(reason)
        # The provider states when the quota actually resets; a caller-supplied
        # default (quota pauses hardcode 4h) is only a guess. Waking earlier than
        # the stated reset just burns an attempt and re-pauses, so take whichever
        # is later.
        if hinted is not None and (resume_at is None or hinted > resume_at):
            resume_at = hinted
            resume_source = "reason_hint"
    entry = {
        "kind": kind,
        "reason": reason,
        "paused_at": utc_now(),
        "resume_at": resume_at,
        "schema": 3,
        "lane_id": normalized,
    }
    registry = provider_pause_registry(state)
    pool = str((identity or {}).get("quota_pool") or "")
    fingerprint = str((identity or {}).get("fingerprint") or "")
    if kind == "quota" and pool:
        entry.update({"scope": "quota_pool", "quota_pool": pool, "identity_fingerprint": fingerprint})
        if model is not None or (identity or {}).get("provider_family") == "codex":
            # Explicit None distinguishes an unknown launch model from a legacy pause.
            entry["model"] = model
            if "quota_scope" in (identity or {}):
                entry["quota_scope"] = identity["quota_scope"]
            if worker_run_id:
                entry["worker_run_id"] = worker_run_id
        registry_key = _quota_pause_key(registry, entry)
    elif fingerprint:
        entry.update({"scope": "identity", "identity_fingerprint": fingerprint})
        registry_key = f"identity:{normalized}:{fingerprint}"
    else:
        entry["scope"] = "lane"
        registry_key = normalized
    if resume_source:
        entry["resume_at_source"] = resume_source
    registry[registry_key] = entry
    console_log(
        f"{kind} pause: agent={normalized} reset_in={reset_seconds or 0}s reason={reason}",
        quiet=SUPERVISOR_LOG_QUIET,
    )


def _pause_worker_quota(config: dict, state: dict, worker: dict, agent_id: str, reason: str) -> None:
    identity = codex_quota.worker_identity(config, worker)
    if (identity or {}).get("quota_pool"):
        # A legacy override may still occupy this default model's key. Move
        # that hold to its own pool before registering the independent failure.
        registry = provider_pause_registry(state)
        key = f"pool:{identity['quota_pool']}"
        previous = registry.get(key)
        if isinstance(previous, dict):
            actual = codex_quota.effective_pause(config, previous)
            if actual.get("quota_pool") != previous.get("quota_pool"):
                registry.setdefault(_quota_pause_key(registry, actual), actual)
                del registry[key]
    # A native rejected event supplies an authoritative reset. Other
    # textual hints retain the existing four-hour minimum.
    pause_provider(
        state, agent_id, reason, kind="quota",
        reset_seconds=None if infer_rejected_rate_limit_resume_at(reason) is not None else 14400,
        identity=identity, model=codex_quota.worker_model(worker), worker_run_id=worker.get("run_id"),
    )


def maybe_pause_provider_for_terminal_failure(
    config: dict[str, Any],
    state: dict[str, Any],
    worker: dict[str, Any],
    reason: str,
) -> None:
    failure = classify_worker_failure(config, worker, reason)
    agent_id = str(worker.get("agent_id") or worker.get("provider") or "")
    if not agent_id:
        return
    if failure.get("kind") == "quota_terminal":
        _pause_worker_quota(config, state, worker, agent_id, reason)
    elif failure.get("kind") == "auth":
        pause_provider(state, agent_id, reason, kind="auth", reset_seconds=None, identity=worker.get("identity"))


def _antigravity_rotation_for_worker(config: dict[str, Any], worker: dict[str, Any]) -> dict[str, Any]:
    """Return the normalized model_rotation config for a worker's Antigravity lane
    (enabled=False for non-Antigravity lanes)."""
    agent = agent_config_for(config, str(worker.get("agent_id") or worker.get("provider") or ""))
    if str(agent.get("adapter") or "") != "antigravity":
        return {"enabled": False}
    provider_key = str(agent.get("provider") or "").strip()
    provider = config.get("providers", {}).get(provider_key, {})
    settings = provider.get("antigravity", {}) if isinstance(provider, dict) else {}
    return antigravity_rotation_config(settings)


def maybe_rotate_antigravity_lane(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any],
    worker: dict[str, Any],
    failure: dict[str, Any],
    reason: str,
    *,
    authorized: bool,
    before_refresh: bool = False,
) -> bool:
    """Handle a quota/capacity failure on a rotation-enabled Antigravity lane by
    cooling the model the worker just used and having retry_due_workers re-dispatch
    on the SAME lane so the adapter switches to the other model — instead of
    pausing the whole lane.

    The lane is only truly paused when BOTH model pools are cooling. Returns True
    when the failure was handled here (the caller must stop its own
    pause/retry/finalize flow for this worker)."""
    if not authorized:
        return False
    if failure.get("kind") not in {"quota_terminal", "capacity"}:
        return False
    rotation = _antigravity_rotation_for_worker(config, worker)
    if not rotation.get("enabled"):
        return False
    # Idempotency guard: the failing primary run keeps its log on disk, so every
    # subsequent tick re-reads the same quota line, re-classifies it, and would
    # fire another rotation redispatch. Observed 2026-07-27: one gemini worker
    # spawned 30 identical fallback children off a single queue event (all with
    # attempt_count=2, all parented to the same run) and drove load to 48 on a
    # 12-core box. Once we have redispatched this worker, the rotation is done.
    if worker.get("rotation_redispatch_run_id") or _relaunch_kind(worker) == "rotation":
        return True
    agent_id = str(worker.get("agent_id") or worker.get("provider") or "")
    if not agent_id:
        return False
    request = request_for_worker(config, worker)
    if request is None:
        return False

    metadata = worker.get("metadata") if isinstance(worker.get("metadata"), dict) else {}
    slot = str(metadata.get("rotation_slot") or "").strip().lower()
    if slot not in {ROTATION_PRIMARY_SLOT, ROTATION_FALLBACK_SLOT}:
        # Unknown which model this run used (e.g. metadata lost); assume the
        # primary pool, which is agy's default.
        slot = ROTATION_PRIMARY_SLOT
    other = ROTATION_FALLBACK_SLOT if slot == ROTATION_PRIMARY_SLOT else ROTATION_PRIMARY_SLOT

    cooldown_seconds = int(rotation.get("cooldown_seconds", 900))
    now = datetime.now(timezone.utc).timestamp()
    # Prefer the provider's own reset hint over the fixed cooldown. agy reports
    # "Resets in 29h35m13s"; retrying that pool every 900s just burns one
    # instant-fail call per cycle (~40 pointless rotations/day were observed on
    # 2026-07-27/28). Only ever extend the cooldown, never shorten it.
    hinted_resume = infer_domain_pause_resume_at(reason)
    slot_until = now + cooldown_seconds
    if hinted_resume is not None and float(hinted_resume) > slot_until:
        slot_until = float(hinted_resume)
    cooldowns = record_rotation_cooldown(config, agent_id, slot, slot_until)
    other_until = float(cooldowns.get(f"{other}_until", 0) or 0)

    terminate_worker_pid(worker.get("pid"))
    _failure_kind, failure_summary = summarize_worker_failure(config, worker, reason)

    if other_until > now:
        if before_refresh and _reassignment_due(config, worker, terminal=True):
            _leave_undecided(worker, reason)
            return True
        # Both pools cooling — really pause the lane until the sooner pool frees
        # (so it wakes to retry the moment a model is available again), then fall
        # back to normal terminal handling so the task can reassign to a healthy
        # lane instead of stranding on the paused one.
        resume_at = min(slot_until, other_until)
        reset_seconds = max(1, int(resume_at - now))
        pause_provider(state, agent_id, failure_summary, kind="quota", reset_seconds=reset_seconds)
        write_activity_log(
            config,
            {
                "type": "antigravity_rotation_paused",
                "provider": worker.get("provider"),
                "task_id": worker.get("task_id"),
                "message": (
                    f"Antigravity {agent_id}: both rotation pools cooling; lane paused "
                    f"{reset_seconds}s ({failure_summary})."
                ),
                "worker_run_id": worker.get("run_id"),
            },
        )
        console_log(
            f"antigravity rotation: {agent_id} both pools cooling; lane paused {reset_seconds}s",
            quiet=SUPERVISOR_LOG_QUIET,
        )
        finalize_terminal_worker_outcome(config, state, worker, failure_summary, provider_report=provider_report)
        return True

    # The other pool is warm: retire this worker cleanly (no lane pause, no
    # failure-streak penalty, no reassignment away) once it is re-dispatched on
    # the SAME lane, where the adapter selects the other model.
    evidence_ref = record_worker_evidence(config, worker, reason)
    worker["last_error"] = failure_summary
    worker["last_error_kind"] = _failure_kind
    worker["last_error_summary"] = failure_summary
    worker["last_evidence_ref"] = evidence_ref
    _leave_relaunch(
        worker,
        "rotation",
        reason,
        activity_type="antigravity_rotation_redispatch",
        activity_message=(
            f"Antigravity {agent_id} exhausted its {slot} model ({failure_summary}); "
            f"re-dispatched on the same lane to switch to {other}."
        ),
    )
    return True


def clear_provider_pause(
    state: dict[str, Any], agent_id: str, *,
    pause_keys: list[str] | None = None, affected_lanes: set[str] | None = None,
    quota_paused_at: str | None = None,
    quota_worker_run_id: str | None = None,
    auth_only: bool = False,
) -> dict[str, Any]:
    """Retire a provider pause and the failure records that could resurrect it."""
    normalized = normalize_agent_id(agent_id) or str(agent_id).strip()
    registry = provider_pause_registry(state)
    keys = pause_keys if pause_keys is not None else [
        key for key, entry in registry.items()
        if key == normalized or (isinstance(entry, dict) and entry.get("lane_id") == normalized)
    ]
    if auth_only:
        keys = [key for key in keys if (registry.get(key) or {}).get("kind") == "auth"]
    cleared = {key: registry.pop(key) for key in keys if key in registry}
    lanes = affected_lanes or {normalized}

    def matches_failure(entry: dict) -> bool:
        kind = entry.get("failure_kind")
        if kind not in {"quota/terminal", "quota_terminal", "auth"}:
            return False
        if auth_only and kind != "auth":
            return False
        if quota_paused_at is not None:
            if kind == "auth" or entry.get("blocked_until"):
                return False
            # The failure record names the provider, which may serve many
            # lanes. Prefer the exact run to the legacy lane/timestamp pair.
            if quota_worker_run_id:
                if entry.get("worker_run_id") != quota_worker_run_id:
                    return False
            elif entry.get("paused_at") != quota_paused_at:
                return False
            elif entry.get("worker_run_id") and any(
                isinstance(hold, dict) and hold.get("worker_run_id") == entry["worker_run_id"]
                for hold in registry.values()
            ):
                # A legacy timestamp can coincide with another model's
                # failure. Its surviving hold still owns that run.
                return False
        return normalize_agent_id(str(entry.get("provider") or "")) in lanes

    retired = [entry for entry in state.get("dispatch_pauses", []) if cleared and matches_failure(entry)]
    state["dispatch_pauses"] = [entry for entry in state.get("dispatch_pauses", [])
                                if entry not in retired]
    return {"cleared_provider_pauses": cleared, "retired_dispatch_pauses": retired}


def lane_has_recorded_pause(state: dict[str, Any], agent_id: str) -> bool:
    """Whether the registry holds a pause naming this lane, by key or by field.

    The key carries the name too, and for lane-scoped entries it is the only
    place it appears -- `{"gemini": {...}}` with no lane_id inside. Reading the
    field alone made those entries invisible here while clear_provider_pause,
    asking the same question two functions away, found them by checking both.
    """
    normalized = normalize_agent_id(agent_id) or str(agent_id).strip()
    return any(
        key == normalized or (isinstance(entry, dict) and entry.get("lane_id") == normalized)
        for key, entry in provider_pause_registry(state).items()
    )


def pause_covers_lane(
    config: dict[str, Any],
    provider_report: dict[str, Any],
    pause: dict[str, Any],
    agent_id: str,
    *,
    request_metadata: dict[str, Any] | None = None,
) -> bool:
    """Whether one pause entry applies to one lane.

    A pause is not always keyed by lane. An identity-scoped entry is keyed by
    the account fingerprint and therefore covers every lane sharing that
    account, which is the whole point: when codex2 returned 401 the same
    credentials backed codex, so both had to stop. Anything that answers "can
    this lane take work" must go through here, or it will disagree with the
    dispatcher -- the chair briefing used to look pauses up by lane name, could
    not see the identity-scoped entry, and offered the chair a lane the
    dispatcher was silently refusing.
    """
    normalized = normalize_agent_id(agent_id) or str(agent_id).strip()
    provider_info = provider_info_for_agent(config, provider_report, normalized)
    identity = provider_info.get("identity") if isinstance(provider_info.get("identity"), dict) else None
    pool = codex_quota.dispatch_pool(config, normalized, provider_info, request_metadata)
    if not pause_matches_lane(codex_quota.effective_pause(config, pause), identity, pool, normalized):
        return False
    if str(pause.get("scope") or "lane") == "lane" and pause.get("lane_id") not in {None, normalized}:
        return False
    return True


def lanes_covered_by_pause(
    config: dict[str, Any],
    provider_report: dict[str, Any],
    pause: dict[str, Any],
) -> list[str]:
    """Every configured lane the given pause takes out, not just its trigger."""
    return sorted(
        normalize_agent_id(agent_id) or str(agent_id).strip()
        for agent_id in (config.get("agents", {}) or {})
        if pause_covers_lane(config, provider_report, pause, agent_id)
    )


def is_agent_dispatch_paused(
    config: dict[str, Any],
    state: dict[str, Any],
    agent_id: str,
    *,
    provider_report: dict[str, Any] | None = None,
    request_metadata: dict[str, Any] | None = None,
) -> bool:
    normalized = normalize_agent_id(agent_id) or str(agent_id).strip()
    report = load_provider_report(config) if provider_report is None else provider_report
    provider_info = provider_info_for_agent(config, report, normalized)
    if provider_info.get("auth_ready") is False:
        return True
    rotation = _antigravity_rotation_for_worker(config, {"agent_id": normalized})
    if rotation["enabled"]:
        key = provider_report_key_for_agent(config, normalized)
        _, _, cooling = select_rotation_model(config, key, rotation)
        if cooling:
            return True
    for entry in provider_pause_registry(state).values():
        if not isinstance(entry, dict) or not pause_covers_lane(
                config, report, entry, normalized, request_metadata=request_metadata):
            continue
        if str(entry.get("kind") or "") == "auth":
            return True
        if str(entry.get("resume_at_source") or "") == "reason_hint":
            return True
        resume_at = entry.get("resume_at")
        if resume_at is None or float(resume_at) > datetime.now(timezone.utc).timestamp():
            return True
    return False


def _force_recovery_probe(config: dict[str, Any]) -> dict[str, Any] | None:
    """Recheck login evidence once when all dispatchable lanes are stuck."""
    try:
        report = build_provider_capabilities(config)
        write_provider_capabilities(config, report=report)
        return report
    except Exception as exc:  # noqa: BLE001 - recovery probe must never crash the tick
        console_log(f"recovery probe failed: {exc}", quiet=SUPERVISOR_LOG_QUIET)
        return None


def _lane_probe_healthy(
    config: dict[str, Any], report: dict[str, Any] | None, agent_id: str
) -> bool | None:
    """True only if a capability probe says the lane is installed AND auth-ready.
    NOTE: verifies install + login, NOT quota — a chronic-quota lane can still
    read healthy here, so callers must treat True as 'worth retrying', not
    'guaranteed to dispatch'."""
    if not report:
        return None
    info = provider_info_for_agent(config, report, agent_id)
    if not info:
        return None
    if info.get("installed") is False:
        return False
    auth_ready = info.get("auth_ready")
    if auth_ready is None:
        return None
    return bool(auth_ready)


def expire_provider_pauses(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any],
    *,
    request: DeliveryRequest | None = None,
) -> list[str]:
    pauses = provider_pause_registry(state)
    expired: list[str] = []
    now_ts = datetime.now(timezone.utc).timestamp()
    for pause_key, entry in list(pauses.items()):
        agent_id = str(entry.get("lane_id") or pause_key)
        kind = str(entry.get("kind") or "")
        if request is not None and (
                kind != "quota" or entry.get("scope") != "quota_pool"
                or agent_id != normalize_agent_id(request.agent_id)
                or not pause_covers_lane(config, provider_report, entry, agent_id, request_metadata=request.metadata)):
            continue
        if kind == "auth":
            # Auth failures from real worker runs are stronger evidence than a
            # lightweight capability probe. Keep the lane paused until a human or
            # explicit repair flow clears it. (break_full_deadlock may clear it as
            # a last resort when the whole fleet is wedged.)
            continue
        resume_at = entry.get("resume_at")
        if resume_at is None:
            resume_at = _hydrate_reason_hint_resume_at(state, agent_id, entry)
        if resume_at is not None and float(resume_at) <= now_ts:
            pauses.pop(pause_key, None)
            expired.append(pause_key)
            console_log(f"provider pause expired: scope={pause_key} now available", quiet=SUPERVISOR_LOG_QUIET)
        elif (resume_at is not None and kind == "quota" and entry.get("scope") == "quota_pool"
              and pause_key == _quota_pause_key(pauses, entry)
              and codex_quota.recovered(config, entry, provider_info_for_agent(config, provider_report, agent_id),
                                        request.metadata if request is not None else None)):
            result = clear_provider_pause(
                state, agent_id, pause_keys=[pause_key], quota_paused_at=entry["paused_at"],
                quota_worker_run_id=entry.get("worker_run_id"),
                affected_lanes={agent_id, normalize_agent_id(provider_report_key_for_agent(config, agent_id))}
                if entry.get("worker_run_id") else None,
            )
            expired.append(pause_key)
            retired = len(result["retired_dispatch_pauses"])
            console_log(f"live quota verified: lane={agent_id} retired={retired}", quiet=SUPERVISOR_LOG_QUIET)
    return expired


def worker_reassignment_settings(config: dict[str, Any]) -> dict[str, Any]:
    settings = dict(config.get("worker_reassignment", {}) or {})
    settings.setdefault("enabled", True)
    settings.setdefault("after_attempts", 2)
    settings.setdefault("reassign_on_terminal_failure", True)
    default_eligible_statuses: list[str] = []
    ready_settings = ready_dispatch_settings(config)
    for key in ("owned_statuses", "review_statuses"):
        for value in ready_settings.get(key, []) or []:
            normalized = str(value).strip().lower()
            if normalized and normalized not in default_eligible_statuses:
                default_eligible_statuses.append(normalized)
    settings.setdefault("eligible_statuses", default_eligible_statuses or ["backlog", "todo", "in_progress", "review"])
    default_fallbacks = {
        "Claude": ["Claude2", "Codex", "Codex2", "Gemini", "Gemini2", "Copilot"],
        "Claude2": ["Codex", "Codex2", "Claude", "Gemini", "Gemini2", "Copilot"],
        "Gemini": ["Gemini2", "Codex", "Codex2", "Claude", "Claude2", "Copilot"],
        "Gemini2": ["Gemini", "Codex", "Codex2", "Claude", "Claude2", "Copilot"],
        "Codex": ["Codex2", "Claude2", "Claude", "Gemini", "Gemini2", "Copilot"],
        "Codex2": ["Codex", "Claude2", "Claude", "Gemini", "Gemini2", "Copilot"],
        "Copilot": ["Codex", "Codex2", "Claude2", "Claude", "Gemini", "Gemini2"],
    }
    settings.setdefault("owner_fallbacks", default_fallbacks)
    return settings


from worker_tree_guard import (  # noqa: E402
    check_worker_tree_guard,
)


def chair_review_settings(config: dict[str, Any]) -> dict[str, Any]:
    settings = dict(config.get("chair_review", {}) or {})
    settings.setdefault("enabled", False)
    settings.setdefault("cooldown_seconds", 900)
    # How long an unchanged operational review may be skipped before the chair
    # looks anyway. 0 disables the floor and skips for as long as nothing moves.
    settings.setdefault("idle_review_interval_seconds", 86400)
    settings.setdefault(
        "failure_streak_threshold",
        int(worker_reassignment_settings(config).get("after_attempts", 2)),
    )
    settings.setdefault("default_approval_ttl_minutes", 45)
    # Max depth of the auto-generated unblock/repair lineage. 1 = a first-class task
    # may get one unblock child, but that child can never spawn its own repair
    # (no -repair-repair). Raise only if you deliberately want deeper auto-chains.
    settings.setdefault("max_unblock_lineage_depth", 1)
    return settings


def chair_review_dir(config: dict[str, Any]) -> Path:
    path = config_path(config, "state_file").parent / "chair-reviews"
    path.mkdir(parents=True, exist_ok=True)
    return path


def failure_streak_key(task_id: str, role: str) -> str:
    return f"{task_id}:{role}"


def failure_streak_registry(state: dict[str, Any]) -> dict[str, Any]:
    return state.setdefault("failure_streaks", {})


def lane_failure_autopause_settings(config: dict[str, Any]) -> dict[str, Any]:
    """Defense-in-depth: pause a whole lane whose workers keep dying terminally
    across distinct tasks, even when the failure text isn't classified/authorized
    for a provider pause (e.g. an unrecognized CLI auth format that only surfaces
    as a premature exit). Catches "silently dying lane" magnets that the
    availability-first scheduler would otherwise keep re-selecting."""
    settings = dict((config.get("ready_dispatcher", {}) or {}).get("lane_failure_autopause", {}) or {})
    settings.setdefault("enabled", True)
    settings.setdefault("threshold", 3)          # distinct-task terminal failures
    # Total terminal failures, repeats included. Distinct tasks alone never
    # tripped on 2026-10-06: a model the ChatGPT account rejects failed the
    # Codex lane every ~3 s for 10 hours, but only ever on two tasks.
    settings.setdefault("failure_threshold", 6)
    settings.setdefault("window_seconds", 900)   # rolling window
    settings.setdefault("reset_seconds", 1800)   # capacity pause auto-expiry (self-correcting)
    return settings


def lane_failure_registry(state: dict[str, Any]) -> dict[str, Any]:
    return state.setdefault("lane_failure_streaks", {})


def record_lane_terminal_failure(
    config: dict[str, Any],
    state: dict[str, Any],
    agent_id: str,
    task_id: str | None,
) -> bool:
    """Track per-lane terminal failures in a rolling window, both distinct
    tasks and total attempts. Returns True when either crosses its threshold."""
    settings = lane_failure_autopause_settings(config)
    if not settings.get("enabled", True):
        return False
    normalized = normalize_agent_id(agent_id) or str(agent_id or "").strip()
    if not normalized:
        return False
    now = datetime.now(timezone.utc).timestamp()
    window = float(settings.get("window_seconds", 900))
    registry = lane_failure_registry(state)
    entry = registry.get(normalized)
    if not isinstance(entry, dict) or (now - float(entry.get("window_start") or 0)) > window:
        entry = {"window_start": now, "tasks": []}
    tasks = entry.setdefault("tasks", [])
    tid = str(task_id or "").strip()
    if tid and tid not in tasks:
        tasks.append(tid)
    elif not tid:
        # no task id — count as an anonymous distinct failure slot
        tasks.append(f"__anon_{len(tasks)}")
    entry["count"] = len(tasks)
    entry["failures"] = int(entry.get("failures") or 0) + 1
    entry["last_failure_at"] = utc_now()
    registry[normalized] = entry
    return entry["count"] >= int(settings.get("threshold", 3)) or entry["failures"] >= int(
        settings.get("failure_threshold", 6)
    )


def clear_lane_failure(state: dict[str, Any], agent_id: str) -> None:
    normalized = normalize_agent_id(agent_id) or str(agent_id or "").strip()
    if normalized:
        lane_failure_registry(state).pop(normalized, None)


def maybe_autopause_unhealthy_lane(
    config: dict[str, Any],
    state: dict[str, Any],
    worker: dict[str, Any],
    reason: str,
) -> None:
    """Lane-level safety net, independent of allow_provider_pause: if a lane racks
    up enough terminal (non-transient) failures, across distinct tasks or in
    total, pause it so the scheduler stops routing to a dead/broken lane (e.g.
    revoked auth token that only 401s at worker runtime)."""
    settings = lane_failure_autopause_settings(config)
    if not settings.get("enabled", True):
        return
    agent_id = str(worker.get("agent_id") or worker.get("provider") or "")
    normalized = normalize_agent_id(agent_id) or agent_id.strip()
    if not normalized:
        return
    # Already paused (by classification or earlier) — reset the counter and stop.
    if lane_has_recorded_pause(state, normalized):
        clear_lane_failure(state, normalized)
        return
    failure = classify_worker_failure(config, worker, reason)
    if failure.get("transient"):
        return  # transient (retryable) failures don't count toward lane health
    if record_lane_terminal_failure(config, state, normalized, worker.get("task_id")):
        entry = lane_failure_registry(state).get(normalized) or {}
        window = int(settings.get("window_seconds", 900))
        pause_provider(
            state,
            normalized,
            (
                f"Auto-paused (lane health): {entry.get('failures')} terminal worker failures "
                f"across {entry.get('count')} distinct tasks within {window}s — lane appears "
                f"unhealthy (e.g. revoked auth that only 401s at runtime, or a model the "
                f"account rejects). Latest: {reason}"
            ),
            kind="capacity",
            reset_seconds=int(settings.get("reset_seconds", 1800)),
        )
        clear_lane_failure(state, normalized)


def chair_reassignment_guard_registry(state: dict[str, Any]) -> dict[str, Any]:
    return state.setdefault("chair_reassignment_guards", {})


def chair_reassignment_guard_key(task_id: str, role: str) -> str:
    return f"{task_id}:{role}"


def remember_chair_reassignment_guard(
    config: dict[str, Any],
    state: dict[str, Any],
    *,
    task_id: str,
    role: str,
    from_agent: str,
    to_agent: str,
) -> None:
    seconds = float(chair_review_settings(config).get("reassignment_guard_seconds", 1800))
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=max(60.0, seconds))).replace(microsecond=0)
    chair_reassignment_guard_registry(state)[chair_reassignment_guard_key(task_id, role)] = {
        "task_id": task_id,
        "role": role,
        "from": from_agent,
        "to": to_agent,
        "created_at": utc_now(),
        "expires_at": expires_at.isoformat().replace("+00:00", "Z"),
    }


def chair_reassignment_guard_active(state: dict[str, Any] | None, task_id: str, role: str, assigned_agent: str) -> bool:
    if state is None:
        return False
    guard = chair_reassignment_guard_registry(state).get(chair_reassignment_guard_key(task_id, role))
    if not isinstance(guard, dict):
        return False
    expires_at = parse_runtime_timestamp(guard.get("expires_at"))
    if expires_at is not None and expires_at <= datetime.now(timezone.utc):
        chair_reassignment_guard_registry(state).pop(chair_reassignment_guard_key(task_id, role), None)
        return False
    return str(guard.get("to") or "") == str(assigned_agent or "")


def clear_failure_streak(state: dict[str, Any], task_id: str, role: str | None = None) -> None:
    registry = failure_streak_registry(state)
    if role is None:
        prefix = f"{task_id}:"
        for key in [key for key in registry if key.startswith(prefix)]:
            registry.pop(key, None)
        return
    registry.pop(failure_streak_key(task_id, role), None)


def _worker_seat(worker: Mapping[str, Any]) -> str:
    """The seat this attempt was given to.

    Several seats share a provider, so the provider only stands in for records
    that name no agent anywhere, including the request they were started with.
    """
    snapshot = worker.get("request_snapshot") if isinstance(worker.get("request_snapshot"), Mapping) else {}
    metadata = snapshot.get("metadata") if isinstance(snapshot.get("metadata"), Mapping) else {}
    return str(
        worker.get("agent_id") or snapshot.get("agent_id") or metadata.get("dispatch_agent")
        or worker.get("provider") or ""
    )


def _worker_seat_ids(config: dict[str, Any], worker: Mapping[str, Any]) -> set[str]:
    seat = _worker_seat(worker)
    return {normalize_agent_id(seat), normalize_agent_id(display_name_for(config, seat))} - {""}


def worker_assignment_role(config: dict[str, Any], worker: dict[str, Any], task: dict[str, Any] | None) -> str | None:
    role = task_role_for_dispatch_reason(((worker.get("request_snapshot") or {}).get("reason")))
    if role:
        return role
    if not task:
        return None
    agent_ids = _worker_seat_ids(config, worker)
    task_status = str(task.get("status") or "").lower()
    if task_status == "review" and normalize_agent_id(str(task.get("reviewer") or "")) in agent_ids:
        return "reviewer"
    if normalize_agent_id(str(task.get("owner") or "")) in agent_ids:
        return "owner"
    return None


def repeated_failure_records(
    state: dict[str, Any],
    status: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    return [
        dict(record)
        for record in failure_streak_registry(state).values()
        if isinstance(record, dict) and record.get("awaiting_chair")
    ]


def active_provider_pause_records(state: dict[str, Any]) -> list[dict[str, Any]]:
    now_ts = datetime.now(timezone.utc).timestamp()
    records: list[dict[str, Any]] = []
    for pause_key, entry in provider_pause_registry(state).items():
        if not isinstance(entry, dict):
            continue
        resume_at = entry.get("resume_at")
        if resume_at is not None and float(resume_at or 0) <= now_ts:
            continue
        records.append(
            {
                "agent_id": entry.get("lane_id") or pause_key,
                "pause_scope": pause_key,
                "kind": entry.get("kind") or "quota",
                "reason": entry.get("reason") or "",
                "paused_at": entry.get("paused_at"),
                "resume_at": resume_at,
            }
        )
    return sorted(records, key=lambda item: str(item.get("paused_at") or ""), reverse=True)


def actionable_dispatch_pause_records(
    state: dict[str, Any],
    status: dict[str, Any] | None = None,
    *,
    limit: int = 8,
) -> list[dict[str, Any]]:
    records = [
        dict(item)
        for item in state.get("dispatch_pauses", []) or []
        if isinstance(item, dict) and str(item.get("task_id") or "").strip()
    ]
    records.sort(key=lambda item: str(item.get("paused_at") or ""), reverse=True)
    return records[:limit]


def chair_attention_watermark(state: dict[str, Any]) -> datetime | None:
    """When the chair last looked at the fleet's urgent signals.

    Novelty used to be measured against last_review_at alone, which advances
    only when a review succeeds. A chair that kept failing therefore saw the
    same pause as unseen information on every tick, bypassed its own cooldown
    forever, and left the cadence with no brake at all. An attempt is a look:
    the chair was dispatched with that information in its briefing whether or
    not it managed to produce a verdict.
    """
    chair_state = state.get("chair_review") or {}
    seen = [
        stamp
        for stamp in (
            parse_runtime_timestamp(chair_state.get("last_review_at")),
            parse_runtime_timestamp(chair_state.get("last_attempt_at")),
        )
        if stamp is not None
    ]
    return max(seen) if seen else None


def chair_review_needs_immediate_attention(
    state: dict[str, Any],
    status: dict[str, Any] | None = None,
    approval_state: dict[str, Any] | None = None,
) -> bool:
    # Failure streaks carry an awaiting_chair flag that the chair clears, so a
    # streak that is still awaiting review is always new information.
    if repeated_failure_records(state, status):
        return True
    # Approvals and pauses both persist until something else resolves them, so
    # both are judged against the same watermark: only a signal recorded since
    # the chair last looked is new information. Pending approvals previously had
    # no watermark at all, which made their bypass permanent while one sat in
    # the queue.
    watermark = chair_attention_watermark(state)
    for item in pending_approval_items(approval_state or {}):
        created_at = parse_runtime_timestamp(str(item.get("created_at") or ""))
        if watermark is None or created_at is None or created_at > watermark:
            return True
    for pause in (
        *actionable_dispatch_pause_records(state, status, limit=1),
        *active_provider_pause_records(state),
    ):
        paused_at = parse_runtime_timestamp(str(pause.get("paused_at") or ""))
        if watermark is None or paused_at is None or paused_at > watermark:
            return True
    return False


def prune_failure_streaks(state: dict[str, Any], status: dict[str, Any]) -> bool:
    task_map = {str(task.get("id") or ""): task for task in status.get("tasks", []) or [] if task.get("id")}
    keep: dict[str, Any] = {}
    changed = False
    for key, record in failure_streak_registry(state).items():
        task_id = str(record.get("task_id") or "")
        role = str(record.get("role") or "")
        agent = str(record.get("agent") or "")
        task = task_map.get(task_id)
        if not task:
            changed = True
            continue
        task_status = str(task.get("status") or "").lower()
        if task_status in {"done", "superseded"}:
            changed = True
            continue
        if role == "reviewer":
            if task_status != "review" or str(task.get("reviewer") or "") != agent:
                changed = True
                continue
        elif role == "owner":
            if task_status not in {"todo", "backlog", "in_progress"} or str(task.get("owner") or "") != agent:
                changed = True
                continue
        keep[key] = record
    if changed:
        state["failure_streaks"] = keep
    return changed


def register_worker_failure_streak(
    config: dict[str, Any],
    state: dict[str, Any],
    worker: dict[str, Any],
    reason: str,
    *,
    terminal: bool,
) -> dict[str, Any] | None:
    task_id = str(worker.get("task_id") or "").strip()
    if not task_id:
        return None
    status = load_status(config)
    task = next((item for item in status.get("tasks", []) or [] if str(item.get("id") or "") == task_id), None)
    if task is None:
        return None
    role = worker_assignment_role(config, worker, task)
    if role is None:
        return None
    agent_name = display_name_for(config, str(worker.get("agent_id") or worker.get("provider") or ""))
    if not agent_name:
        return None
    failure = classify_worker_failure(config, worker, reason)
    kind = str(failure.get("kind") or "terminal")
    threshold = 1 if kind in {"auth", "quota_terminal"} else int(chair_review_settings(config).get("failure_streak_threshold", 2))
    registry = failure_streak_registry(state)
    key = failure_streak_key(task_id, role)
    previous = registry.get(key, {}) if isinstance(registry.get(key), dict) else {}
    count = int(previous.get("count", 0)) + 1 if previous.get("agent") == agent_name else 1
    record = {
        "task_id": task_id,
        "role": role,
        "agent": agent_name,
        "count": count,
        "threshold": threshold,
        "awaiting_chair": bool(terminal and count >= threshold),
        "last_failure_at": utc_now(),
        "last_failure_kind": kind,
        "last_failure_summary": str(worker.get("last_error_summary") or reason),
        "last_worker_run_id": worker.get("run_id"),
        "last_evidence_ref": worker.get("last_evidence_ref"),
    }
    registry[key] = record
    return record


def task_waiting_on_chair_reassignment(
    state: dict[str, Any],
    task: dict[str, Any],
    *,
    reason: str,
    target_agent: str,
) -> bool:
    role = task_role_for_dispatch_reason(reason)
    if role is None:
        return False
    task_id = str(task.get("id") or "")
    record = failure_streak_registry(state).get(failure_streak_key(task_id, role))
    if not isinstance(record, dict) or not record.get("awaiting_chair"):
        return False
    return str(record.get("agent") or "") == str(target_agent or "")


def normalized_mapping_values(mapping: dict[str, Any], key: str) -> list[str]:
    target = (key or "").strip().casefold()
    for candidate_key, values in mapping.items():
        if str(candidate_key).strip().casefold() != target:
            continue
        return [str(value).strip() for value in list(values or []) if str(value).strip()]
    return []


def task_agent_display_name(config: dict[str, Any], status: dict[str, Any] | None, agent_id: str) -> str:
    agent = agent_config_for(config, agent_id)
    configured = str(agent.get("display_name") or agent.get("name") or agent_id).strip()
    by_lane = status_agent_names_by_lane(status)
    for candidate in (
        agent.get("provider"),
        agent.get("id"),
        agent_id,
        configured,
    ):
        normalized = normalize_agent_id(str(candidate or ""))
        if normalized in by_lane:
            return by_lane[normalized]
    return configured


def agent_supports_auto_delivery(
    config: dict[str, Any],
    provider_report: dict[str, Any] | None,
    agent_id: str,
) -> bool:
    report = provider_report if isinstance(provider_report, dict) else {}
    provider_info = provider_info_for_agent(config, report, agent_id)
    if provider_info.get("auth_ready") is False:
        return False
    adapter_info = adapter_info_for_agent(config, report, agent_id)
    if adapter_info:
        expected_adapter = str(agent_config_for(config, agent_id).get("adapter") or "").strip()
        reported_adapter = str(adapter_info.get("adapter") or "").strip()
        if expected_adapter and reported_adapter and expected_adapter != reported_adapter:
            return False
        if adapter_info.get("supported") is False or adapter_info.get("can_auto_deliver") is False:
            return False
        if adapter_info.get("can_auto_deliver") is True:
            return True
    if provider_info.get("local_cli_worker_supported") is False:
        return False
    return True


def reviewer_candidates_for(config: dict[str, Any], settings: dict[str, Any], current: str) -> list[str]:
    """Preserve configured order without losing newly registered reviewers."""
    registered = known_agent_display_names(config)
    preferred = normalized_mapping_values(settings.get("reviewer_fallbacks", {}), current)
    return [name for name in dict.fromkeys([*preferred, *sorted(registered)])
            if name in registered and name != current]


def first_viable_agent(
    config: dict[str, Any],
    preferred: list[str],
    exclude: set[str],
    state: dict[str, Any] | None = None,
    *,
    provider_report: dict[str, Any] | None = None,
    task: dict[str, Any] | None = None,
    role: str | None = None,
) -> str | None:
    known = known_agent_display_names(config)
    seen: set[str] = set()
    effective_provider_report = provider_report
    if effective_provider_report is None and state is not None:
        effective_provider_report = load_provider_report(config)
    for candidate in preferred:
        name = str(candidate or "").strip()
        if not name or name in seen or name in exclude or display_name_is_legacy_alias(name):
            continue
        seen.add(name)
        if task is not None and not task_is_dispatch_eligible_for_agent(task, name, role):
            continue
        if name in known:
            if lane_dispatch_disabled(config, name):
                continue
            if state is not None and is_agent_dispatch_paused(
                config,
                state,
                name,
                provider_report=effective_provider_report,
            ):
                continue
            return name
    return None


def recovered_taskless_dispatch_pause(
    config: dict[str, Any],
    state: dict[str, Any],
    pause: dict[str, Any],
    provider_report: dict[str, Any],
) -> bool:
    if str(pause.get("task_id") or "").strip():
        return False
    # The kind of failure that recorded it is not what makes it stale. This used
    # to clear only `auth`, so a taskless quota/terminal entry could never be
    # removed by anything: it names no task, so the task-based rules skip it,
    # and it named the wrong kind, so this one did too. One from 2026-08-13 was
    # still on the board six days later. It blocks nothing -- the consumer drops
    # taskless records -- but it counts as a failure on every surface that reads
    # the list, forever, and each new one adds another.
    #
    # What the guards below check is whether the lane still has a subject: a
    # recorded provider pause, an unfinished retry window, or a probe that says
    # it is unusable. Those are the same questions for a quota failure as for an
    # auth one, which is why the existing auth case still keeps a lane whose
    # provider pause has not expired.
    blocked_until = parse_runtime_timestamp(str(pause.get("blocked_until") or ""))
    if blocked_until is not None and blocked_until > datetime.now(timezone.utc):
        return False
    agent_id = normalize_agent_id(str(pause.get("provider") or ""))
    if not agent_id:
        return False
    if lane_has_recorded_pause(state, agent_id):
        return False
    provider_info = provider_info_for_agent(config, provider_report, agent_id)
    if provider_info.get("auth_ready") is False:
        return False
    adapter_info = adapter_info_for_agent(config, provider_report, agent_id)
    if adapter_info and adapter_info.get("supported") is False:
        return False
    return True


def prune_unmatched_provider_pauses(
    config_paths: dict[str, Any],
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any],
) -> bool:
    """Retire pause records that can no longer stop any configured lane.

    A pause is scoped to a lane, an identity or a quota pool. When the lane it
    was recorded against moves to a different account -- as codex2 did when its
    adapter changed -- the record outlives what it described: it cannot block
    dispatch any more, but it keeps the probe warning about a fault that no
    longer exists and pins the chair to provider_health_triage, because
    chair_review_reason picks that topic whenever any pause is on file. Stale
    state that still speaks is the failure this whole series has been removing.

    Identity- and pool-scoped records are only retired when at least one lane's
    identity actually resolved. A transient probe failure makes every account
    invisible at once, and dropping a real pause because we momentarily could
    not see the account is far worse than carrying a stale one for a cycle.
    Lane-scoped records need no identity, so they are judged on the lane alone.
    """
    registry = provider_pause_registry(state)
    if not registry:
        return False
    agent_ids = list((config.get("agents", {}) or {}))
    identities_resolved = any(
        isinstance(provider_info_for_agent(config, provider_report, agent_id).get("identity"), dict)
        for agent_id in agent_ids
    )
    kept: dict[str, Any] = {}
    retired: list[str] = []
    for key, entry in registry.items():
        if not isinstance(entry, dict):
            retired.append(key)
            continue
        if str(entry.get("scope") or "lane") != "lane" and not identities_resolved:
            kept[key] = entry
            continue
        if any(pause_covers_lane(config, provider_report, entry, agent_id) for agent_id in agent_ids):
            kept[key] = entry
            continue
        # A different model on the same account can use its own pool without
        # losing the original model's hold before its stated reset.
        if any(codex_quota.held_for_other_model(
                entry, provider_info_for_agent(config, provider_report, lane)) for lane in agent_ids):
            kept[key] = entry
            continue
        retired.append(key)
    if not retired:
        return False
    state["provider_pauses"] = kept
    write_activity_log(
        config_paths or config,
        {
            "type": "provider_pause_retired",
            "message": (
                "Retired provider pause(s) that no longer cover any configured lane: "
                + ", ".join(retired)
            ),
            "pause_scopes": retired,
        },
    )
    return True


ORPHANED_RECORD_GRACE_SECONDS = 3600.0


def orphaned_dispatch_pause(
    status: dict[str, Any],
    pause: dict[str, Any],
    task_by_id: dict[str, dict[str, Any]],
) -> bool:
    """Retire a pause whose task_id names a subject the board does not have.

    Every other rule here asks the board about the task the pause names: it is
    done, it has a live worker, it moved on since. A task_id that resolves to
    nothing answers none of those questions, so such a record survives all of
    them, forever. `recovered_taskless_dispatch_pause` does not catch it
    either -- that one returns early unless the task_id is empty, and these are
    not empty, they are wrong.

    Four of them, written on 2026-09-13 against worker-run labels
    (`PLANNING-PHASE1-CLAUDE2`) instead of board task ids, were still on the
    list three days later. By themselves they block no dispatch. But
    provider_health_triage reads this list as current lane health, and on
    2026-09-16 a chair did exactly that and paused both Claude lanes with no
    resume_at, on a seven-day quota window that had reset two days earlier.
    That pause then held the only reviewer the remaining live tasks had.

    An unknown id is not on its own proof of an orphan: a pause is written the
    moment a dispatch fails and the board file is written by another path, so a
    genuinely new task can be missing from it for a tick. Hence the grace
    period. An id the board has explicitly archived needs no such benefit of
    the doubt.
    """
    task_id = str(pause.get("task_id") or "").strip()
    if not task_id or task_id in task_by_id:
        return False
    now = datetime.now(timezone.utc)
    blocked_until = parse_runtime_timestamp(str(pause.get("blocked_until") or ""))
    if blocked_until is not None and blocked_until > now:
        return False
    paused_at = parse_runtime_timestamp(str(pause.get("paused_at") or ""))
    resume_at = infer_pause_resume_at(str(pause.get("summary") or ""), paused_at=paused_at)
    if resume_at is not None and resume_at > now.timestamp():
        return False
    archived = status.get("archived_task_ids", []) or []
    if isinstance(archived, list) and task_id in {str(item) for item in archived}:
        return True
    if paused_at is None:
        return False
    return (now - paused_at).total_seconds() >= ORPHANED_RECORD_GRACE_SECONDS


def prune_completed_dispatch_pauses(
    state: dict[str, Any],
    status: dict[str, Any],
    *,
    config: dict[str, Any] | None = None,
    provider_report: dict[str, Any] | None = None,
) -> bool:
    tasks = status.get("tasks", [])
    if not isinstance(tasks, list):
        return False
    if provider_report is None:
        provider_report = load_provider_report(config) if config else {}
    task_by_id = {
        str(task.get("id") or ""): task
        for task in tasks
        if str(task.get("id") or "").strip()
    }
    active_task_ids = {
        str(worker.get("task_id") or "")
        for worker in (state.get("workers", {}) or {}).values()
        if str(worker.get("task_id") or "").strip() and is_active_worker(worker)
    }

    def pause_is_stale_for_updated_task(pause: dict[str, Any]) -> bool:
        task = task_by_id.get(str(pause.get("task_id") or ""))
        if not isinstance(task, dict):
            return False
        paused_at = str(pause.get("paused_at") or "").strip()
        last_update = str(task.get("last_update") or "").strip()
        return bool(paused_at and last_update and last_update > paused_at)

    pauses = list(state.get("dispatch_pauses", []) or [])
    keep = [
        pause
        for pause in pauses
        if str(task_by_id.get(str(pause.get("task_id") or ""), {}).get("status") or "").strip().lower() != "done"
        and str(pause.get("task_id") or "") not in active_task_ids
        and not pause_is_stale_for_updated_task(pause)
        and not recovered_taskless_dispatch_pause(config, state, pause, provider_report)
        and not orphaned_dispatch_pause(status, pause, task_by_id)
    ]
    if len(keep) == len(pauses):
        return False
    state["dispatch_pauses"] = keep
    return True


def _ready_dispatch_target(
    task: dict[str, Any], task_map: dict[str, dict[str, Any]], policy: ReadyDispatchPolicy,
) -> DomainDispatchDecision | None:
    """Filter new work without changing role resolution or existing event keys."""
    decision = resolve_domain_dispatch_target(task, task_map, policy)
    if (decision is not None and decision.reason == DomainDispatchReason.ACCEPTANCE_READY
            and task.get("mutates_canonical") is not False and acceptance_review_snapshot(task) is None):
        return None
    return decision


def proactive_claim_plan_for_idle_agent(
    config: dict[str, Any],
    *,
    task: dict[str, Any],
    task_map: dict[str, dict[str, Any]],
    idle_agent_name: str,
    idle_agent_names: list[str],
    agent_loads: dict[str, list[int]],
    helper_settings: dict[str, Any],
    state: dict[str, Any] | None = None,
) -> dict[str, str] | None:
    if not helper_settings.get("enabled", True):
        return None
    review_request = task.get("acceptance_review_request")
    if review_request is not None and (task.get("status") == "acceptance" or is_failed_evidence_request(review_request)):
        return None

    allowed_statuses = {str(value).lower() for value in helper_settings.get("task_statuses", ["backlog", "todo", "in_progress", "review"])}
    task_status = str(task.get("status") or "").lower()
    if task_status not in allowed_statuses:
        return None
    decision = _ready_dispatch_target(task, task_map, ReadyDispatchPolicy.from_config(config))
    if decision is None or decision.target_agent == idle_agent_name:
        return None
    reason = decision.reason.value
    assigned_agent = decision.target_agent
    owner = str(task.get("owner") or "")
    reviewer = str(task.get("reviewer") or "")
    counterpart_agent = str(task.get("owner") or "") if reason == "review_ready_dispatch" else str(task.get("reviewer") or "")
    claim_role = "reviewer" if reason == "review_ready_dispatch" else "owner"

    if not task_is_dispatch_eligible_for_agent(task, idle_agent_name, claim_role):
        return None

    if chair_reassignment_guard_active(state, str(task.get("id") or ""), claim_role, assigned_agent):
        return None

    if helper_settings.get("prefer_assigned_when_idle", True) and assigned_agent in idle_agent_names:
        return None

    # Respect explicit owner when their lane is paused (not just busy).
    # `idle_agent_names` excludes both paused and at-capacity agents, so
    # `assigned_agent not in idle_agent_names` conflates the two. Without
    # this guard, a task explicitly owned by a paused lane (e.g. Gemini
    # under quota_exhausted, or Codex with broken CLI) gets reshuffled
    # to whoever is idle — typically cascading the entire queue onto a
    # single lane. See feedback_supervisor_ignores_explicit_owner.md.
    if helper_settings.get("respect_explicit_owner_when_paused", True) and state is not None:
        if not lane_dispatch_disabled(config, assigned_agent) and is_agent_dispatch_paused(config, state, assigned_agent):
            assigned_load = len(agent_loads.get(assigned_agent, []))
            if assigned_load == 0:
                return None

    current_priority = dispatch_reason_priority(reason)
    assigned_loads = agent_loads.get(assigned_agent, [])
    has_higher_priority_load = current_priority is not None and any(priority < current_priority for priority in assigned_loads)
    if lane_dispatch_disabled(config, assigned_agent):
        # A lane ban (`max_tasks_per_agent_by_lane = 0`) means the assigned lane
        # cannot service this task on the current host, so waiting for
        # higher-priority load on that lane would deadlock dispatch.
        has_higher_priority_load = True
    assigned_busy = assigned_agent not in idle_agent_names

    if helper_settings.get("require_owner_higher_priority_load", False):
        if not has_higher_priority_load and not (helper_settings.get("availability_first", True) and assigned_busy):
            return None
    elif helper_settings.get("require_assigned_agent_busy", True) and not (assigned_busy or has_higher_priority_load):
        return None

    reassignment_settings = worker_reassignment_settings(config)
    ordered_idle = ordered_idle_agent_names(
        [
            name
            for name in idle_agent_names
            if name != assigned_agent and (claim_role != "reviewer" or name != counterpart_agent)
        ],
        agent_loads,
    )
    if claim_role == "reviewer":
        fallback_candidates = reviewer_candidates_for(config, reassignment_settings, assigned_agent)
    else:
        fallback_candidates = normalized_mapping_values(reassignment_settings.get("owner_fallbacks", {}), assigned_agent)
    candidate_order = list(fallback_candidates)
    if helper_settings.get("availability_first", True) or helper_settings.get("allow_any_idle_lane", True):
        candidate_order.extend(ordered_idle)
    best_agent = first_viable_agent(
        config,
        candidate_order,
        exclude={assigned_agent, counterpart_agent} if claim_role == "reviewer" else {assigned_agent},
        state=state, task=task, role=claim_role,
    )
    if best_agent != idle_agent_name:
        return None

    if claim_role == "reviewer":
        return {
            "reason": reason,
            "claim_role": claim_role,
            "assigned_agent": assigned_agent,
            "claim_agent": idle_agent_name,
            "new_owner": owner,
            "new_reviewer": idle_agent_name,
            "handoff_from": assigned_agent,
            "handoff_to": idle_agent_name,
        }

    reviewer_candidates: list[str] = []
    if reviewer:
        reviewer_candidates.append(reviewer)
    if owner and owner != reviewer:
        reviewer_candidates.append(owner)
    reviewer_candidates.extend(reviewer_candidates_for(config, reassignment_settings, assigned_agent))
    if helper_settings.get("availability_first", True) or helper_settings.get("allow_any_idle_lane", True):
        reviewer_candidates.extend(ordered_idle)

    new_reviewer = first_viable_agent(
        config, reviewer_candidates, exclude={idle_agent_name}, state=state, task=task, role="reviewer"
    )
    if not new_reviewer:
        return None
    return {
        "reason": reason,
        "claim_role": claim_role,
        "assigned_agent": assigned_agent,
        "claim_agent": idle_agent_name,
        "new_owner": idle_agent_name,
        "new_reviewer": new_reviewer,
        "handoff_from": assigned_agent,
        "handoff_to": idle_agent_name,
    }


def ensure_candidate_lifecycle_migration(
    config: dict[str, Any], status: dict[str, Any]
) -> bool:
    tasks = status.get("tasks", []) or []
    if not any(
        isinstance(task, dict) and task.get("candidate_lifecycle_version") != 1
        for task in tasks
    ):
        return False
    result = run_task_board_command(config, "migrate-candidate-lifecycle")
    if result.ok:
        return True
    write_activity_log(
        config,
        {
            "type": "candidate_lifecycle_migration_failed",
            "message": result.error,
        },
    )
    return False


def upsert_worker_dispatch_pause(
    state: dict[str, Any],
    worker: dict[str, Any],
    *,
    failure_kind: str,
    summary: str,
    raw_ref: str,
    blocked_until: str | None = None,
) -> None:
    upsert_dispatch_pause(
        state,
        {
            "provider": worker.get("provider"),
            "task_id": worker.get("task_id"),
            "worker_run_id": worker.get("run_id"),
            "paused_at": utc_now(),
            "blocked_until": blocked_until,
            "failure_kind": failure_kind,
            "summary": summary,
            "raw_ref": raw_ref,
            "mode_bucket": "execution",
        },
    )


def persist_task_reassignment(
    config: dict[str, Any],
    *,
    task_id: str,
    new_owner: str,
    new_reviewer: str,
    message: str,
    handoff_to: str | None = None,
    handoff_from: str | None = None,
    evidence_ref: str | None = None,
) -> bool:
    status = load_status(config)
    task = next((item for item in status.get("tasks", []) or [] if item.get("id") == task_id), None)
    if task is None:
        return False
    short_message = brief_reason_text(message, max_length=280)
    environ = {
        "AI_NAME": "Supervisor",
        "TASK_EXPECTED_OWNER": str(task.get("owner") or ""),
        "TASK_EXPECTED_REVIEWER": str(task.get("reviewer") or ""),
    }
    if evidence_ref:
        environ["TASK_EVIDENCE_REF"] = evidence_ref
    if handoff_to:
        environ["TASK_HANDOFF_TO"] = handoff_to
    if handoff_from:
        environ["TASK_HANDOFF_FROM"] = handoff_from
    result = run_task_board_command(
        config,
        "reassign",
        [task_id, new_owner, new_reviewer, short_message],
        environ=environ,
    )
    if result.ok:
        return True
    write_activity_log(
        config,
        {
            "type": "task_reassignment_failed",
            "task_id": task_id,
            "message": result.error,
        },
    )
    return False


def _reassignment_due(
    config: dict[str, Any], worker: dict[str, Any], *, terminal: bool,
) -> tuple[dict[str, Any], str] | None:
    """The card a failed attempt may lose to another lane, and its role on it, before asking which lanes are fit."""
    settings = worker_reassignment_settings(config)
    if not settings.get("enabled", True) or chair_review_settings(config).get("enabled", True):
        return None
    attempt_number = int(worker.get("retry_count", 0)) + 1
    if not terminal and attempt_number < int(settings.get("after_attempts", 2)):
        return None
    if terminal and not settings.get("reassign_on_terminal_failure", True):
        return None

    task_id = str(worker.get("task_id") or "")
    if not task_id:
        return None
    status = load_status(config)
    task = next((item for item in status.get("tasks", []) if item.get("id") == task_id), None)
    if task is None:
        return None

    task_status = str(task.get("status") or "").lower()
    if task_status not in {str(value).lower() for value in settings.get("eligible_statuses", [])}:
        return None

    dispatch_settings = ready_dispatch_settings(config)
    review_statuses = {str(value).lower() for value in dispatch_settings.get("review_statuses", ["review"])}
    owned_statuses = {str(value).lower() for value in dispatch_settings.get("owned_statuses", ["in_progress", "todo", "backlog"])}
    failing_agent = display_name_for(config, str(worker.get("agent_id") or worker.get("provider") or ""))
    if task_status in review_statuses and str(task.get("reviewer") or "") == failing_agent:
        return task, "reviewer"
    if task_status in owned_statuses and str(task.get("owner") or "") == failing_agent:
        return task, "owner"
    return None


def maybe_reassign_task_after_worker_failure(
    config: dict[str, Any],
    worker: dict[str, Any],
    reason: str,
    *,
    terminal: bool = False,
    state: dict[str, Any] | None = None,
    provider_report: dict[str, Any] | None = None,
) -> str | None:
    settings = worker_reassignment_settings(config)
    if not settings.get("enabled", True):
        return None

    if chair_review_settings(config).get("enabled", True):
        if state is not None and terminal:
            register_worker_failure_streak(config, state, worker, reason, terminal=True)
        return None

    due = _reassignment_due(config, worker, terminal=terminal)
    if due is None:
        return None
    task, role = due
    task_id = str(worker["task_id"])

    failing_agent = display_name_for(config, str(worker.get("agent_id") or worker.get("provider") or ""))
    failure_label, failure_summary = summarize_worker_failure(config, worker, reason)
    evidence_ref = str(worker.get("last_evidence_ref") or "").strip() or None
    owner = str(task.get("owner") or "")
    reviewer = str(task.get("reviewer") or "")

    if role == "reviewer":
        candidates = reviewer_candidates_for(config, settings, failing_agent)
        new_reviewer = first_viable_agent(
            config,
            candidates,
            task=task, role=role,
            exclude={owner, reviewer},
            state=state,
            provider_report=provider_report,
        )
        if not new_reviewer:
            return None
        message = f"Auto-reassigned review from {reviewer} to {new_reviewer} after repeated {failing_agent} {failure_summary}"
        if evidence_ref:
            message += f" (raw_ref: {evidence_ref})"
        if not persist_task_reassignment(
            config,
            task_id=task_id,
            new_owner=owner,
            new_reviewer=new_reviewer,
            message=message,
            handoff_to=new_reviewer,
            handoff_from=reviewer,
            evidence_ref=evidence_ref,
        ):
            return None
        write_activity_log(
            config,
            {
                "type": "task_reassigned",
                "task_id": task_id,
                "message": message,
                "from_reviewer": reviewer,
                "to_reviewer": new_reviewer,
                "worker_run_id": worker.get("run_id"),
            },
        )
        console_log(
            f"reassigned review: task={task_id} from={reviewer} to={new_reviewer} kind={failure_label}",
            quiet=SUPERVISOR_LOG_QUIET,
        )
        return new_reviewer

    if role == "owner":
        candidates = normalized_mapping_values(settings.get("owner_fallbacks", {}), failing_agent)
        new_owner = first_viable_agent(
            config,
            candidates,
            task=task, role=role,
            exclude={owner, reviewer},
            state=state,
            provider_report=provider_report,
        )
        if not new_owner:
            return None
        reviewer_candidates = [reviewer]
        reviewer_candidates.extend(reviewer_candidates_for(config, settings, failing_agent))
        new_reviewer = first_viable_agent(
            config,
            reviewer_candidates,
            task=task, role="reviewer",
            exclude={new_owner},
            state=state,
            provider_report=provider_report,
        )
        if not new_reviewer:
            return None
        message = f"Auto-reassigned ownership from {owner} to {new_owner} after repeated {failing_agent} {failure_summary}"
        if evidence_ref:
            message += f" (raw_ref: {evidence_ref})"
        if not persist_task_reassignment(
            config,
            task_id=task_id,
            new_owner=new_owner,
            new_reviewer=new_reviewer,
            message=message,
            handoff_from=owner,
            evidence_ref=evidence_ref,
        ):
            return None
        write_activity_log(
            config,
            {
                "type": "task_reassigned",
                "task_id": task_id,
                "message": message,
                "from_owner": owner,
                "to_owner": new_owner,
                "from_reviewer": reviewer,
                "to_reviewer": new_reviewer,
                "worker_run_id": worker.get("run_id"),
            },
        )
        console_log(
            f"reassigned owner: task={task_id} from={owner} to={new_owner} kind={failure_label}",
            quiet=SUPERVISOR_LOG_QUIET,
        )
        return new_owner

    return None


def is_transient_worker_failure(config: dict[str, Any], worker: dict[str, Any], reason: str | None) -> bool:
    if not reason:
        return False
    if not worker_retry_settings(config, worker.get("provider")).get("enabled", True):
        return False
    return bool(classify_worker_failure(config, worker, reason).get("transient"))


def retry_delay_seconds(config: dict[str, Any], worker: dict[str, Any]) -> float:
    retry = worker_retry_settings(config, worker.get("provider"))
    retry_count = int(worker.get("retry_count", 0))
    schedule = list(retry.get("backoff_schedule_seconds", []) or [5, 15, 30, 60, 120])
    index = min(retry_count, len(schedule) - 1)
    base_delay = float(schedule[index])
    jitter = float(retry.get("jitter_seconds", 0) or 0)
    return base_delay + (random.uniform(0, jitter) if jitter > 0 else 0)


def request_for_worker(config: dict[str, Any], worker: dict[str, Any]) -> DeliveryRequest | None:
    snapshot = worker.get("request_snapshot")
    if isinstance(snapshot, dict) and snapshot.get("message"):
        return request_from_snapshot(snapshot)
    queue_event_id = worker.get("queue_event_id")
    if not queue_event_id:
        return None
    for event in load_event_queue(config):
        if event.get("event_id") == queue_event_id:
            return build_request(config, event)
    return None


def schedule_worker_retry(config: dict[str, Any], worker: dict[str, Any], reason: str) -> None:
    delay = retry_delay_seconds(config, worker)
    retry_at = datetime.fromtimestamp(datetime.now(timezone.utc).timestamp() + delay, tz=timezone.utc)
    worker["status"] = "retry_backoff"
    worker["retry_count"] = int(worker.get("retry_count", 0)) + 1
    worker["next_retry_at"] = retry_at.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    worker["last_error"] = reason
    worker["last_event_at"] = utc_now()


def _leave_relaunch(worker: dict[str, Any], kind: str, reason: str, **details: Any) -> None:
    """Have ``retry_due_workers`` start what follows this attempt, as a rotation or an inbox fallback.

    Starting it can wait on Git, and by then the end of this attempt has to be on
    file. Until it is started the attempt keeps its card, as before any retry.
    """
    worker["relaunch"] = {"kind": kind, "reason": reason, **details}
    worker["status"] = "retry_backoff"
    worker["next_retry_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    worker["last_event_at"] = utc_now()


def _leave_undecided(worker: dict[str, Any], reason: str) -> None:
    """Put the end of a failed attempt on file and leave what follows to the poll after the provider report's refresh.

    It keeps its card until then, and that poll looks at the failure as if it had just been seen.
    """
    _leave_relaunch(worker, "undecided", reason)
    worker["last_error"] = reason


def _relaunch_kind(worker: Mapping[str, Any] | None) -> str | None:
    relaunch = (worker or {}).get("relaunch")
    return relaunch.get("kind") if isinstance(relaunch, Mapping) else None


def existing_file_inbox_fallback_run_id(state: dict[str, Any], queue_event_id: str | None, exclude_run_id: str | None = None) -> str | None:
    if not queue_event_id:
        return None
    fallback_statuses = {"manual_pending", "waiting_approval", "running", "retry_backoff", "fallback", "completed"}
    for candidate in state.get("workers", {}).values():
        if candidate.get("run_id") == exclude_run_id:
            continue
        if candidate.get("queue_event_id") != queue_event_id:
            continue
        if candidate.get("mode") != "file_inbox":
            continue
        if candidate.get("status") not in fallback_statuses:
            continue
        run_id = candidate.get("run_id")
        if run_id:
            return str(run_id)
    return None


def maybe_trigger_retry_or_fallback(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any],
    worker: dict[str, Any],
    reason: str,
    *,
    allow_provider_pause: bool = True,
) -> tuple[bool, bool]:
    retry = worker_retry_settings(config, worker.get("provider"))
    failure = classify_worker_failure(config, worker, reason)
    failure_kind, failure_summary = summarize_worker_failure(config, worker, reason)
    evidence_ref = record_worker_evidence(config, worker, reason)
    worker["last_error"] = failure_summary
    worker["last_error_kind"] = failure_kind
    worker["last_error_summary"] = failure_summary
    worker["last_evidence_ref"] = evidence_ref
    max_attempts = int(retry.get("max_attempts", 5))
    retry_count = int(worker.get("retry_count", 0))
    request = request_for_worker(config, worker)
    if request is None:
        return False, False
    reassigned_to = maybe_reassign_task_after_worker_failure(
        config, worker, reason, state=state, provider_report=provider_report,
    )
    if reassigned_to:
        worker["status"] = "reassigned"
        worker["reassigned_to"] = reassigned_to
        worker["last_error"] = reason
        worker["last_event_at"] = utc_now()
        finalize_queue_event_record(config, state, worker, "completed")
        return True, True
    if retry_count < max_attempts:
        schedule_worker_retry(config, worker, failure_summary)
        if failure.get("kind") == "capacity":
            hinted = infer_pause_resume_at(reason)
            current_retry_ts = datetime.fromisoformat(worker["next_retry_at"].replace("Z", "+00:00")).timestamp()
            target_ts = current_retry_ts
            if hinted is not None and hinted > target_ts:
                target_ts = hinted
            
            reset_seconds = int(
                worker_retry_settings(config, worker.get("provider")).get("capacity_pause_seconds", 300)
            )
            if reset_seconds > 0:
                fallback_ts = datetime.now(timezone.utc).timestamp() + reset_seconds
                if fallback_ts > target_ts:
                    target_ts = fallback_ts
            
            if target_ts > current_retry_ts:
                worker["next_retry_at"] = datetime.fromtimestamp(target_ts, tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        upsert_worker_dispatch_pause(
            state,
            worker,
            failure_kind=failure_kind,
            summary=failure_summary,
            raw_ref=evidence_ref,
            blocked_until=worker.get("next_retry_at"),
        )
        write_activity_log(
            config,
            {
                "type": "worker_retry_scheduled",
                "provider": worker.get("provider"),
                "task_id": worker.get("task_id"),
                "message": f"Transient worker failure detected ({failure_kind}); retry {worker.get('retry_count')} scheduled at {worker.get('next_retry_at')}: {failure_summary} (raw_ref: {evidence_ref})",
                "worker_run_id": worker["run_id"],
                "next_retry_at": worker.get("next_retry_at"),
            },
        )
        console_log(
            f"retry scheduled: provider={worker.get('provider')} task={worker.get('task_id')} kind={failure_kind} next={worker.get('next_retry_at')}",
            quiet=SUPERVISOR_LOG_QUIET,
        )
        return True, True

    if retry.get("fallback_mode") != "file_inbox":
        return False, False
    existing_fallback = existing_file_inbox_fallback_run_id(
        state,
        worker.get("queue_event_id"),
        exclude_run_id=worker.get("run_id"),
    )
    if not existing_fallback and worker.get("fallback_run_id"):
        return False, False
    # Without a fallback the caller ends the attempt and records this pause itself.
    if failure.get("kind") == "capacity" and allow_provider_pause:
        agent_id = str(worker.get("agent_id") or worker.get("provider") or "")
        if agent_id:
            reset_seconds = int(
                worker_retry_settings(config, worker.get("provider")).get("capacity_pause_seconds", 300)
            )
            if reset_seconds > 0:
                pause_provider(state, agent_id, failure_summary, kind="capacity", reset_seconds=reset_seconds)

    if existing_fallback:
        worker["status"] = "fallback"
        worker["fallback_run_id"] = existing_fallback
        worker["last_event_at"] = utc_now()
        return True, True
    _leave_relaunch(
        worker,
        "fallback",
        reason,
        authorized=allow_provider_pause,
        activity_type="worker_fallback_started",
        activity_message=f"Worker fell back to file inbox after transient failures: {reason}",
    )
    return True, True


def missing_declared_outputs(paths: Any) -> list[str]:
    """Which of the declared output paths do not exist.

    One implementation, because two layers ask it: the worker lifecycle checks
    the contract the dispatch event declared, and the chair checks the same
    contract before trusting a decision packet. The chair used to hand-roll its
    own `markdown_path.exists()` test, which is the same question asked a second
    way -- and a second way is how the two drift apart.
    """
    return [str(path) for path in (paths or []) if not Path(str(path)).exists()]


def undelivered_declared_outputs(worker: dict[str, Any]) -> list[str]:
    """Outputs the dispatch event declared that the run never produced.

    Workers are launched detached and observed through /proc, so no exit status
    is ever captured. Completion was therefore inferred from two negatives --
    the process is gone, and no line in its log matched one of the known failure
    patterns -- which makes success the default for every failure mode nobody
    has written a pattern for yet. An antigravity run whose entire log read
    "Error: Agent execution terminated due to error." was recorded as having
    exited cleanly, and the lane failure was never attributed to anyone.

    The dispatch already states what the run must produce, so that contract is
    the positive evidence the runtime has been throwing away. Enforcing it here
    is what stops the pattern list from being the only line of defence; the list
    goes back to its real job, deciding whether a fault belongs to the provider.
    An empty declaration stays a no-op -- only a stated contract can be checked.
    """
    return missing_declared_outputs((worker.get("request_snapshot") or {}).get("target_files"))


def finalize_terminal_worker_outcome(
    config: dict[str, Any],
    state: dict[str, Any],
    worker: dict[str, Any],
    reason: str,
    *,
    allow_provider_pause: bool = False,
    provider_report: dict[str, Any] | None = None,
    before_refresh: bool = False,
) -> bool:
    if before_refresh and _reassignment_due(config, worker, terminal=True):
        _leave_undecided(worker, reason)
        return False
    reason = resolve_terminal_worker_reason(worker, reason)
    if allow_provider_pause:
        maybe_pause_provider_for_terminal_failure(config, state, worker, reason)
    # Lane-health safety net runs regardless of allow_provider_pause: an
    # unclassified/unauthorized terminal failure (e.g. codex's revoked-token 401
    # that surfaces only as a premature exit) still counts toward the lane's
    # distinct-task failure streak so a dead lane gets paused instead of staying a
    # zero-load magnet for re-dispatch.
    maybe_autopause_unhealthy_lane(config, state, worker, reason)
    failure_kind, failure_summary = summarize_worker_failure(config, worker, reason)
    evidence_ref = record_worker_evidence(config, worker, reason)
    worker["last_error"] = failure_summary
    worker["last_error_kind"] = failure_kind
    worker["last_error_summary"] = failure_summary
    worker["last_evidence_ref"] = evidence_ref
    reassigned_to = maybe_reassign_task_after_worker_failure(
        config,
        worker,
        reason,
        terminal=True,
        state=state,
        provider_report=provider_report,
    )
    if reassigned_to:
        worker["status"] = "reassigned"
        worker["reassigned_to"] = reassigned_to
        worker["last_event_at"] = utc_now()
        upsert_worker_dispatch_pause(
            state,
            worker,
            failure_kind=failure_kind,
            summary=failure_summary,
            raw_ref=evidence_ref,
        )
        finalize_queue_event_record(config, state, worker, "completed")
        return True

    worker["status"] = "failed"
    worker["last_event_at"] = utc_now()
    upsert_worker_dispatch_pause(
        state,
        worker,
        failure_kind=failure_kind,
        summary=failure_summary,
        raw_ref=evidence_ref,
    )
    write_activity_log(
        config,
        {
            "type": "worker_failed",
            "provider": worker.get("provider"),
            "task_id": worker.get("task_id"),
            "message": f"{failure_summary} (raw_ref: {evidence_ref})",
            "worker_run_id": worker["run_id"],
            "pr_url": worker.get("pr_url"),
            "session_url": worker.get("session_url"),
        },
    )
    finalize_queue_event_record(config, state, worker, "failed", f"{failure_summary} (raw_ref: {evidence_ref})")
    return False


def worker_expected_completion_statuses(
    config: dict[str, Any],
    worker: dict[str, Any],
    task: dict[str, Any] | None,
) -> set[str]:
    settings = ready_dispatch_settings(config)
    review_statuses = {str(value).lower() for value in settings.get("review_statuses", ["review"])}
    integrating_statuses = {"integrating"}
    done_statuses = {str(value).lower() for value in settings.get("dependency_done_statuses", ["done"])}
    statuses = set(done_statuses)

    reason = str(((worker.get("request_snapshot") or {}).get("reason")) or "").strip().lower()
    if reason in {"owned_ready_dispatch", "owned_in_progress_dispatch"}:
        statuses.update(review_statuses)
        return statuses
    if reason == "review_ready_dispatch":
        snapshot_task = ((worker.get("request_snapshot") or {}).get("metadata") or {}).get("task") or {}
        if is_failed_evidence_request(snapshot_task.get("acceptance_review_request")):
            # The phase alone cannot distinguish an assessment from a
            # superseded attempt whose replacement is waiting on the same hold.
            return {"blocked", "in_progress"} if task and _failed_review_receipt_matches(worker, task) else set()
        if (snapshot_task.get("acceptance_review_request") or {}).get("state") == "pending":
            statuses.update({"acceptance", "in_progress"})
            return statuses
        statuses.update(integrating_statuses)
        return statuses
    if reason == "acceptance_ready_dispatch":
        # An acceptance worker either records all required same-SHA evidence,
        # leaves the task in acceptance for a later evidence source, or
        # reopens implementation when deployed verification finds a defect.
        statuses.update({"acceptance", "in_progress"})
        return statuses

    if not task:
        return statuses

    schema = config.get("schema", {})
    owner_field = schema.get("assignee_field", "owner")
    reviewer_field = schema.get("reviewer_field", "reviewer")
    agent_id = normalize_agent_id(str(worker.get("agent_id") or worker.get("provider") or ""))
    owner_id = normalize_agent_id(str(task.get(owner_field) or ""))
    reviewer_id = normalize_agent_id(str(task.get(reviewer_field) or ""))
    if agent_id and agent_id == reviewer_id:
        statuses.update(integrating_statuses)
    elif agent_id and agent_id == owner_id:
        statuses.update(review_statuses)
    return statuses


def worker_progress_retry_seconds(config: dict[str, Any]) -> int:
    settings = config.get("supervisor") or {}
    return max(0, int(settings.get("progress_retry_seconds", 120)))


def worker_progress_retry_max_seconds(config: dict[str, Any]) -> int:
    settings = config.get("supervisor") or {}
    return max(worker_progress_retry_seconds(config), int(settings.get("progress_retry_max_seconds", 3600)))


# A streak nobody has extended for this long belongs to a task that is no
# longer being dispatched; dropping it keeps state.json from growing one entry
# for every task that ever reported progress.
PROGRESS_STREAK_RETENTION_SECONDS = 48 * 3600


def record_progress_streak(
    state: dict[str, Any],
    worker: dict[str, Any],
    fingerprint: str,
    now: datetime,
) -> int:
    """Count consecutive progress attempts that left the task materially unchanged.

    An owner waiting on something outside its control can only report "still
    waiting", and that report rewrites last_update, which makes the task look
    dispatchable again. With a flat progress_retry_seconds every such attempt
    came back two minutes later, indefinitely: on 2026-10-03..07 three waiting
    tasks took more than half of the Codex lane's tokens that way.
    """
    registry = state.setdefault("progress_streaks", {})
    cutoff = now - timedelta(seconds=PROGRESS_STREAK_RETENTION_SECONDS)
    for key in [
        key
        for key, entry in registry.items()
        if not isinstance(entry, dict) or (parse_runtime_timestamp(entry.get("updated_at")) or cutoff) <= cutoff
    ]:
        registry.pop(key, None)
    task_id = str(worker.get("task_id") or "").strip()
    agent_id = normalize_agent_id(str(worker.get("agent_id") or worker.get("provider") or ""))
    key = f"{task_id}:{agent_id}"
    previous = registry.get(key)
    count = int(previous.get("count") or 0) + 1 if previous and previous.get("fingerprint") == fingerprint else 1
    registry[key] = {
        "task_id": task_id,
        "agent_id": agent_id,
        "fingerprint": fingerprint,
        "count": count,
        "updated_at": now.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    }
    return count


def consume_progress_outcome(
    config: dict[str, Any],
    worker: dict[str, Any],
    outcome: dict[str, Any],
    *,
    now: datetime | None = None,
    state: dict[str, Any] | None = None,
    task: dict[str, Any] | None = None,
    task_map: dict[str, dict[str, Any]] | None = None,
) -> bool:
    """Persist one completed progress attempt and replace its predecessor's wait.

    Given the runtime state and the task as the attempt left it, the wait
    doubles for each consecutive attempt that changed nothing material, up to
    progress_retry_max_seconds. Any material change starts over at
    progress_retry_seconds.
    """
    current = now or datetime.now(timezone.utc)
    completed_at = current.isoformat().replace("+00:00", "Z")
    delay = worker_progress_retry_seconds(config)
    retry_after = current + timedelta(seconds=delay)
    consumed = consume_worker_result(
        worker,
        outcome,
        completed_at=completed_at,
        redispatch_after=retry_after.isoformat().replace("+00:00", "Z"),
        workers=state.get("workers") if state is not None else None,
    )
    # Only a first consumption extends the streak; an exact replay must not.
    if consumed and state is not None and task:
        fingerprint = material_task_fingerprint(task, task_map or {})
        worker["progress_fingerprint"] = fingerprint
        streak = record_progress_streak(state, worker, fingerprint, current)
        delay = min(worker_progress_retry_max_seconds(config), delay * 2 ** min(streak - 1, 16))
        retry_after = current + timedelta(seconds=delay)
        worker["progress_streak"] = streak
        worker["redispatch_after"] = retry_after.isoformat().replace("+00:00", "Z")
    return consumed


def apply_worker_reported_block(
    config: dict[str, Any], worker: dict[str, Any], outcome: dict[str, Any]
) -> bool:
    task_id = str(worker.get("task_id") or "").strip()
    if not task_id:
        return False
    reported_reason = str(outcome.get("blocker") or outcome.get("summary") or "")
    if classify_worker_failure(config, worker, reported_reason).get("kind") == "environment":
        return False
    summary = brief_reason_text(reported_reason or "Worker reported a blocker.", max_length=280)
    result_path = str(worker.get("result_path") or "").strip()
    evidence_ref = canonical_relpath(config, Path(result_path)) if result_path else ""
    result = run_task_board_command(
        config,
        "system-block",
        [task_id, summary],
        environ={
            "AI_NAME": "Supervisor",
            "AI_STATUS_PRODUCER": "worker_result_recovery",
            "ORCH_RUN_ID": str(worker.get("run_id") or ""),
            "EVIDENCE_REF": evidence_ref,
            **{f"ORCH_DISPATCH_{key.upper()}": str(((worker.get("request_snapshot") or {}).get("metadata") or {}).get(f"dispatch_{key}") or "")
               for key in ("task_id", "role", "agent", "candidate_sha", "candidate_generation")},
        },
    )
    return result.ok


def retry_due_workers(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any],
    now: datetime,
    *,
    intake_paused: Callable[[], bool] | None = None,
) -> bool:
    """Start what follows each attempt whose backoff is over: a retry, a rotation or an inbox fallback.

    Nothing follows one that has reported its end by then, which can also happen
    while the worktree is made ready.
    """
    changed = False
    active_sibling_statuses = {"running", "manual_pending", "waiting_approval", "suspended_approval", "stalled", "fallback"}
    for worker in list(state.get("workers", {}).values()):
        if worker.get("status") != "retry_backoff" or _relaunch_kind(worker) == "undecided":
            continue
        next_retry_at = parse_runtime_timestamp(worker.get("next_retry_at"))
        if next_retry_at is None or next_retry_at > now:
            continue
        undecided = _open_request_of(config, worker)
        if undecided:
            # The poll goes on with what it asked for; a retry would leave that behind.
            console_log(f"no retry of {worker.get('run_id')} yet: {undecided}", quiet=SUPERVISOR_LOG_QUIET)
            continue
        if _settle_by_reported_end(config, state, worker):
            changed = True
            continue
        queue_event_id = worker.get("queue_event_id")
        run_id = str(worker.get("run_id") or "")
        shadowed = False
        for sibling in state.get("workers", {}).values():
            if sibling is worker or sibling.get("queue_event_id") != queue_event_id:
                continue
            sibling_status = str(sibling.get("status") or "")
            sibling_run_id = str(sibling.get("run_id") or "")
            if sibling_status in active_sibling_statuses or (sibling_status == "retry_backoff" and sibling_run_id > run_id):
                shadowed = True
                break
        if shadowed:
            worker["status"] = "superseded"
            worker["last_event_at"] = utc_now()
            worker["last_error"] = "Retry suppressed because another worker already owns this queue event."
            write_activity_log(
                config,
                {
                    "type": "worker_superseded",
                    "provider": worker.get("provider"),
                    "task_id": worker.get("task_id"),
                    "message": worker["last_error"],
                    "worker_run_id": worker.get("run_id"),
                },
            )
            changed = True
            continue
        request = request_for_worker(config, worker)
        if request is None:
            worker["status"] = "failed"
            worker["last_event_at"] = utc_now()
            write_activity_log(
                config,
                {
                    "type": "worker_failed",
                    "provider": worker.get("provider"),
                    "task_id": worker.get("task_id"),
                    "message": "Retry was due, but the original request could not be reconstructed.",
                    "worker_run_id": worker["run_id"],
                },
            )
            changed = True
            continue
        kind = _relaunch_kind(worker)
        relaunch = worker["relaunch"] if kind else {
            "activity_type": "worker_retried",
            "activity_message": f"Worker retry launched after backoff from {worker['run_id']}",
        }
        ok, outcome, _ = start_worker_for_request(
            config,
            state,
            provider_report,
            request,
            queue_event_id=worker.get("queue_event_id"),
            attempt_count=int(worker.get("attempt_count", 0)) + 1,
            event_id_for_log=worker.get("queue_event_id"),
            parent_run_id=worker["run_id"],
            # An inbox fallback does not take the place of its parent in an evidence review.
            due_retry_parent=None if kind == "fallback" else worker,
            retry_count=0 if kind else int(worker.get("retry_count", 0)),
            delivery_mode_override="file_inbox" if kind == "fallback" else None,
            activity_type=relaunch["activity_type"],
            activity_message=relaunch["activity_message"],
            intake_paused=intake_paused,
        )
        if ok:
            worker.pop("relaunch", None)
            worker["last_event_at"] = utc_now()
            if kind == "rotation":
                worker["status"] = "rotated"
                worker["rotation_redispatch_run_id"] = outcome
            elif kind == "fallback":
                worker["status"] = "fallback"
                worker["fallback_run_id"] = outcome
                upsert_worker_dispatch_pause(
                    state,
                    worker,
                    failure_kind=worker["last_error_kind"],
                    summary=worker["last_error_summary"],
                    raw_ref=worker["last_evidence_ref"],
                )
            else:
                worker["status"] = "retried"
                worker["superseded_by_run_id"] = outcome
        elif outcome == "dispatch_event_already_delivered":
            _follow_other_copy(config, worker, (
                f"{kind.capitalize()} skipped: this attempt already ended or was already followed." if kind
                else "Retry skipped: this attempt already ended or was already retried."
            ))
        elif not _open_request_of(config, worker) and _settle_by_reported_end(config, state, worker):
            pass  # Whatever refused it: a hand-off, for one, also takes the card out of this phase.
        else:
            # A full lane can be full of this very attempt, or closed for good, so a rotation or a fallback
            # does not wait for room there.
            lane_full = bool(kind) and outcome == "resource_admission:lane worker limit reached"
            if str(outcome or "").startswith("resource_admission:") and not lane_full:
                delay = max(1, int((config.get("supervisor") or {}).get("dispatch_defer_retry_seconds", 15)))
                worker["status"] = "retry_backoff"
                worker["next_retry_at"] = (
                    datetime.now(timezone.utc) + timedelta(seconds=delay)
                ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            elif kind == "fallback":
                worker.pop("relaunch")
                _settle_failed_worker(
                    config, state, provider_report, worker, relaunch["reason"], authorized=relaunch["authorized"],
                )
            elif kind == "rotation" and not str(outcome or "").startswith("dispatch_"):
                # The delivery itself failed: a bounded capacity pause, so that the lane does not spin on it.
                worker.pop("relaunch")
                pause_provider(
                    state, str(worker.get("agent_id") or worker.get("provider")), worker["last_error_summary"],
                    kind="capacity",
                    reset_seconds=max(1, int(_antigravity_rotation_for_worker(config, worker).get("cooldown_seconds", 900))),
                )
                worker["status"] = "failed"
                worker["last_event_at"] = utc_now()
                finalize_queue_event_record(config, state, worker, "failed", worker["last_error_summary"])
            else:
                worker.pop("relaunch", None)
                worker["status"] = "failed"
                worker["last_event_at"] = utc_now()
                worker["last_error"] = outcome
                # A started queue record would still reserve the task for the
                # old attempt when the dispatcher next looks for evidence work.
                if kind or outcome in ("dispatch_acceptance_review_changed", "dispatch_role_contract_changed",
                                       "dispatch_write_scope_changed", "dispatch_write_scope_missing",
                                       "dispatch_branch_changed", "dispatch_card_not_named",
                                       "acceptance_redispatch_deferred"):
                    finalize_queue_event_record(config, state, worker, "failed", outcome)
        changed = True
    return changed


def relaunch_due_workers(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any],
    *,
    intake_paused: Callable[[], bool] | None = None,
) -> bool:
    """Start what ``poll_workers`` left to follow an ended attempt, once that end is on file.

    ``intake_paused`` is asked before each start and again after its worktree I/O.
    """
    if runtime_state_lost(config, state):
        return False
    status = _load_dispatch_board(config)
    if status is None:
        return False
    unseen = _runs_without_exit(state)
    changed = retry_due_workers(
        config, state, provider_report, datetime.now(timezone.utc), intake_paused=intake_paused,
    )
    _mark_given_up(unseen, task_index_from_status(config, status))
    return changed


def _claude_resume_allowed_tools(approval: dict[str, Any] | None) -> list[str]:
    if not approval:
        return []
    candidates: list[str] = []
    for value in (
        approval.get("resume_override_rule"),
        approval.get("suggested_rule"),
        approval.get("tool_name"),
    ):
        if not isinstance(value, str):
            continue
        normalized = value.strip()
        if normalized and normalized not in candidates:
            candidates.append(normalized)
    return candidates


def _launch_metadata(config: dict[str, Any], worker: Mapping[str, Any]) -> dict[str, Any]:
    """What the attempt was launched with: its seat, role, card, candidate and workspace.

    The worker's own ``metadata`` is only what the adapter reported back. The
    request keeps the rest; an older one may lack fields, which follow from its
    reason and seat.
    """
    snapshot = worker.get("request_snapshot") if isinstance(worker.get("request_snapshot"), Mapping) else {}
    reported = worker.get("metadata") if isinstance(worker.get("metadata"), Mapping) else {}
    given = snapshot.get("metadata") if isinstance(snapshot.get("metadata"), Mapping) else {}
    metadata = {**reported, **{key: value for key, value in given.items() if value is not None}}
    for key in ("workspace_root", "task_branch", "workspace_git_dir", "workspace_registered_at"):
        metadata[key] = metadata.get(key) or worker.get(key)
    task_id = card_of_lease(worker)
    role = metadata.get("dispatch_role") or task_role_for_dispatch_reason(snapshot.get("reason"))
    if task_id and role:
        metadata.update(
            dispatch_role=role,
            dispatch_task_id=metadata.get("dispatch_task_id") or task_id,
            dispatch_agent=metadata.get("dispatch_agent") or display_name_for(config, _worker_seat(worker)),
        )
        for key in ("candidate_sha", "candidate_generation"):
            metadata.setdefault(f"dispatch_{key}", _task_given_to(worker).get(key) or "")
    return metadata


def resume_claude_worker(
    config: dict[str, Any],
    worker: dict[str, Any],
    provider_report: dict[str, Any],
    *,
    approval: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    session_id = worker.get("session_id") or worker.get("resume_token")
    if not session_id:
        return None
    provider_key = str(worker.get("provider") or "claude").strip() or "claude"
    provider = config.get("providers", {}).get(provider_key, config.get("providers", {}).get("claude", {}))
    runtime = provider.get("runtime", {})
    cli = command_exists(runtime.get("cli") or "claude")
    if not cli:
        return None
    resume_message = str(runtime.get("resume_continuation_message") or "Continue.")
    command = [
        runtime.get("cli") or cli,
        "--resume",
        str(session_id),
        "-p",
        resume_message,
        "--output-format",
        runtime.get("output_format", "stream-json"),
    ]
    if runtime.get("output_format", "stream-json") == "stream-json":
        command.append("--verbose")
    if runtime.get("include_hook_events", True):
        command.append("--include-hook-events")
    mcp_config = runtime.get("mcp_config")
    # A resume is a new process, so it takes the current version as a pair.
    approval_release = bind_approval_release(
        config, with_mcp=bool(mcp_config), task_id=worker.get("task_id"), agent_id=worker.get("agent_id"),
    )
    command.extend(approval_release["settings_args"])
    allowed_tools = (
        _claude_resume_allowed_tools(approval)
        if runtime.get("resume_use_allowed_tools_from_approval", True)
        else []
    )
    if allowed_tools:
        command.extend(["--allowedTools", *allowed_tools])
    provider_info = (provider_report or {}).get("providers", {}).get(provider_key, {})
    resume_permission_mode = runtime.get("resume_permission_mode_after_approval", "bypassPermissions")
    if worker.get("last_approval_id"):
        command.extend(["--permission-mode", resume_permission_mode])
    elif runtime.get("enable_auto_mode_if_supported", True) and provider_info.get("supports_auto_approve"):
        command.extend(["--permission-mode", runtime.get("auto_permission_mode", "auto")])
    else:
        command.extend(["--permission-mode", runtime.get("permission_mode", "acceptEdits")])
    if approval_release["mcp_config"]:
        command.extend(["--mcp-config", approval_release["mcp_config"]])
    permission_prompt_tool = runtime.get("permission_prompt_tool")
    if permission_prompt_tool:
        command.extend(["--permission-prompt-tool", str(permission_prompt_tool)])
    log_path = config_path(config, "state_file").parent / "logs" / f"{new_runtime_id(f'{provider_key}-resume')}.log"
    identity = _launch_metadata(config, worker)
    env = os.environ.copy()
    runtime_overrides = runtime_env_overrides(runtime)
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"):
        if runtime_overrides.get(key):
            Path(runtime_overrides[key]).mkdir(parents=True, exist_ok=True)
    env.update(runtime_overrides)
    env.update(
        {
            "ORCH_RUN_ID": worker["run_id"],
            "ORCH_TASK_ID": worker.get("task_id") or "",
            "ORCH_AGENT_ID": worker.get("agent_id") or "",
            "ORCH_SESSION_ID": str(session_id),
            APPROVAL_TOOL_ROOT_ENV: approval_release["tool_root"],
        }
    )
    for key in ("ORCH_EXECUTION", "ORCH_CLOUD_ENVIRONMENT_ID"):
        env.pop(key, None)
    if identity.get("execution") == "cloud_relay":
        # permission_broker keeps a relay from editing files here by this marker.
        env["ORCH_EXECUTION"] = "cloud_relay"
        env["ORCH_CLOUD_ENVIRONMENT_ID"] = str((runtime.get("cloud") or {}).get("environment_id") or "")
    apply_orchestrator_runtime_env(env, config, identity)
    worker_unit = apply_worker_unit_env(env, config, worker["run_id"], identity)
    process, _ = spawn_background_process(
        command,
        cwd=delivery_workspace_root(config, identity),
        log_path=log_path,
        env=env,
    )
    previous_logs = list(worker.get("previous_log_paths") or [])
    if worker.get("log_path"):
        previous_logs.append(worker["log_path"])
    worker["previous_log_paths"] = previous_logs
    worker["pid"] = background_process_pid(process)
    worker["worker_unit"] = worker_unit
    worker["status"] = "running"
    worker["deferred_action"] = None
    worker["last_event_at"] = utc_now()
    worker["log_path"] = str(log_path)
    worker["resume_count"] = int(worker.get("resume_count", 0)) + 1
    worker["last_resumed_session_id"] = str(session_id)
    worker["command"] = command
    worker.setdefault("metadata", {})["shell_command"] = shell_quote(command)
    worker["metadata"]["approval_tool_root"] = approval_release["tool_root"]
    worker["metadata"]["resume_permission_mode"] = resume_permission_mode if worker.get("last_approval_id") else None
    worker["metadata"]["resume_allowed_tools"] = allowed_tools
    return {
        "command": command,
        "log_path": str(log_path),
        "pid": background_process_pid(process),
        "allowed_tools": allowed_tools,
    }


def handle_worker_failure_signal(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any],
    worker: dict[str, Any],
    failure_signal: WorkerFailureSignal,
    *,
    current_mode: str,
    live: bool,
    before_refresh: bool = False,
) -> tuple[bool, bool]:
    """Apply a detected provider failure and report (handled, changed).

    ``before_refresh`` is as in ``poll_workers``.
    """
    failure_reason = failure_signal.reason
    failure = classify_worker_failure(config, worker, failure_reason)
    if live and failure.get("kind") not in {"auth", "quota_terminal", "capacity"}:
        return False, False

    prefix = "live worker failure" if live else "worker failure"
    transient = "" if live else f" transient={'yes' if failure.get('transient') else 'no'}"
    console_log(
        f"{prefix}: provider={worker.get('provider')} task={worker.get('task_id')} "
        f"kind={failure.get('label')}{transient} source={failure_signal.source} reason={failure_reason}",
        quiet=SUPERVISOR_LOG_QUIET,
    )
    if maybe_rotate_antigravity_lane(
        config,
        state,
        provider_report,
        worker,
        failure,
        failure_reason,
        authorized=failure_signal.provider_pause_authorized,
        before_refresh=before_refresh,
    ):
        return True, True

    transient_failure = is_transient_worker_failure(config, worker, failure_reason)
    retried_first = transient_failure and not (failure.get("kind") == "capacity" and current_mode == "coordination")
    if before_refresh and _reassignment_due(config, worker, terminal=not retried_first):
        if live:
            return False, False
        _leave_undecided(worker, failure_reason)
        return True, True

    if live:
        terminate_worker_pid(worker.get("pid"))

    authorized = failure_signal.provider_pause_authorized
    agent_id = str(worker.get("agent_id") or worker.get("provider") or "")
    if failure.get("kind") == "quota_terminal" and authorized and agent_id:
        _pause_worker_quota(config, state, worker, agent_id, failure_reason)
    if failure.get("kind") == "auth" and authorized and agent_id:
        pause_provider(
            state,
            agent_id,
            failure_reason,
            kind="auth",
            reset_seconds=None,
            identity=worker.get("identity"),
        )
    if failure.get("kind") == "capacity" and current_mode == "coordination":
        reset_seconds = int(
            worker_retry_settings(config, worker.get("provider")).get("capacity_pause_seconds", 300)
        )
        if agent_id and authorized:
            pause_provider(
                state,
                agent_id,
                failure_reason,
                kind="capacity",
                reset_seconds=reset_seconds,
            )
        finalize_terminal_worker_outcome(config, state, worker, failure_reason, provider_report=provider_report)
        return True, True

    if transient_failure:
        handled, changed = maybe_trigger_retry_or_fallback(
            config,
            state,
            provider_report,
            worker,
            failure_reason,
            allow_provider_pause=authorized,
        )
        if handled:
            return True, changed

    _settle_failed_worker(
        config, state, provider_report, worker, failure_reason, authorized=authorized, before_refresh=before_refresh,
    )
    return True, True


def _settle_failed_worker(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any],
    worker: dict[str, Any],
    failure_reason: str,
    *,
    authorized: bool,
    before_refresh: bool = False,
) -> None:
    """End an attempt nothing follows on its own lane."""
    if before_refresh and _reassignment_due(config, worker, terminal=True):
        _leave_undecided(worker, failure_reason)
        return
    agent_id = str(worker.get("agent_id") or worker.get("provider") or "")
    failure = classify_worker_failure(config, worker, failure_reason)
    if failure.get("kind") == "capacity" and authorized and agent_id:
        reset_seconds = int(
            worker_retry_settings(config, worker.get("provider")).get("capacity_pause_seconds", 300)
        )
        if reset_seconds > 0:
            pause_provider(state, agent_id, failure_reason, kind="capacity", reset_seconds=reset_seconds)

    reassigned_to = maybe_reassign_task_after_worker_failure(
        config,
        worker,
        failure_reason,
        terminal=True,
        state=state,
        provider_report=provider_report,
    )
    if reassigned_to:
        worker["status"] = "reassigned"
        worker["reassigned_to"] = reassigned_to
        worker["last_error"] = failure_reason
        worker["last_event_at"] = utc_now()
        finalize_queue_event_record(config, state, worker, "completed")
        return

    finalize_terminal_worker_outcome(config, state, worker, failure_reason, provider_report=provider_report)


def _failed_review_receipt_matches(worker: dict[str, Any], task: dict[str, Any]) -> bool:
    """The assessment itself leaves the task blocked. Only its own receipt settles this run."""
    metadata = (worker.get("request_snapshot") or {}).get("metadata") or {}
    request = (metadata.get("task") or {}).get("acceptance_review_request")
    resolved = task.get("acceptance_review_request")
    receipt = (task.get("worker_outcomes") or {}).get(worker.get("run_id"))
    return bool(
        is_failed_evidence_request(request) and is_failed_evidence_request(resolved)
        and request.get("task_id") == task.get("id") == worker.get("task_id")
        and request.get("request_id") and request.get("state") == "pending"
        and all(resolved.get(key) == value for key, value in request.items() if key != "state")
        and resolved.get("state") == "declined" and resolved.get("resolved_run_id") == worker.get("run_id")
        and isinstance(receipt, dict) and receipt.get("command") == "decline-acceptance-review"
        and receipt.get("outcome") == "advanced" and receipt.get("role") == "reviewer"
        and receipt.get("agent") == resolved.get("resolved_by") == request.get("reviewer")
        and all(request.get(k) and receipt.get(k) == request[k] == task.get(k)
                for k in ("candidate_sha", "candidate_generation"))
    )


def _account_for_result_file(worker: dict[str, Any], settled_as: str) -> None:
    """Remember which result file the supervisor settled together with this attempt.

    The board receipt decides the outcome, so the file adds nothing unless it
    reports a blocker or failure the receipt does not have. That one stays
    unaccounted for, and so does a file that changes later.
    """
    reported = worker_reported_outcome(worker)
    if reported and report_agrees(settled_as, reported):
        worker["consumed_report_id"] = outcome_id(str(worker.get("run_id") or ""), reported)


def _repair_receipt_matches(
    asked: Mapping[str, Any], task: Mapping[str, Any], receipt: Mapping[str, Any],
) -> bool:
    """The owner can end on the retained candidate, or advance to the one that archived this ruling."""
    repair = asked.get("engineering_continuation")
    if (not isinstance(repair, Mapping) or receipt.get("role") != "owner"
            or receipt.get("agent") != repair.get("owner") or repair.get("task_id") != task.get("id")):
        return False
    if receipt.get("command") == "handoff":
        return receipt.get("outcome") == "advanced" and any(
            entry.get("engineering_continuation") == repair
            and entry.get("next_candidate_generation") == receipt.get("candidate_generation")
            and entry.get("next_candidate_sha") == receipt.get("candidate_sha")
            for entry in task.get("acceptance_review_history", []) if isinstance(entry, dict)
        )
    return (receipt.get("command") in {"progress", "blocker", "system-block"}
            and task.get("engineering_continuation") == repair
            and all(receipt.get(k) == asked.get(k) == task.get(k) for k in ("candidate_generation", "candidate_sha")))


def _reported_end(worker: Mapping[str, Any], task: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The receipt that ends exactly this attempt, or None as long as the board has none."""
    settled = delivery_receipt(str(worker.get("run_id") or ""), worker, task)
    if settled is None:
        return None
    asked = ((worker.get("request_snapshot") or {}).get("metadata") or {}).get("task") or {}
    if "engineering_continuation" in asked:
        if not _repair_receipt_matches(asked, task, settled[1]):
            return None
    elif is_failed_evidence_request(asked.get("acceptance_review_request")) and not _failed_review_receipt_matches(
        worker, task
    ):
        return None
    return settled[1]  # It can be under the name of its reservation.


def _settle_by_reported_end(
    config: dict[str, Any],
    state: dict[str, Any],
    worker: dict[str, Any],
    task_map: dict[str, dict[str, Any]] | None = None,
) -> bool:
    """End an attempt with what it reported as its end, if it has, and say whether it did.

    That outranks a failure in its log and whatever was to follow it. The board is
    read here unless the caller has just done so.
    """
    if task_map is None:
        board = _load_dispatch_board(config)
        if board is None:
            return False
        task_map = task_index_from_status(config, board)
    receipt = _reported_end(worker, task_map.get(worker.get("task_id")))
    if receipt is None:
        return False
    _consume_receipt(config, state, worker, receipt, task_map, now=datetime.now(timezone.utc))
    return True


def _consume_receipt(
    config: dict[str, Any],
    state: dict[str, Any],
    worker: dict[str, Any],
    receipt: dict[str, Any],
    task_map: dict[str, dict[str, Any]],
    *,
    now: datetime,
) -> None:
    """Complete an attempt with an outcome it committed to the board."""
    if receipt["outcome"] == "progress":
        consume_progress_outcome(
            config, worker, receipt, now=now, state=state, task=task_map.get(worker.get("task_id")), task_map=task_map
        )
    else:
        consume_worker_result(
            worker, receipt, completed_at=now.isoformat().replace("+00:00", "Z"), workers=state.get("workers")
        )
    worker.pop("relaunch", None)
    for key in ("next_retry_at", "deferred_action", "deferred_tool_use"):
        if worker.get(key):
            worker[key] = None
    _account_for_result_file(worker, str(receipt["outcome"]))
    finalize_queue_event_record(config, state, worker, "completed")
    clear_lane_failure(state, worker.get("agent_id") or worker.get("provider"))
    write_activity_log(config, {"type": "worker_completed", "task_id": worker.get("task_id"),
                               "worker_run_id": worker["run_id"],
                               "message": "Consumed committed attempt outcome: " + receipt["command"],
                               "redispatch_after": worker.get("redispatch_after"),
                               "progress_streak": worker.get("progress_streak")})


def finalize_exited_worker(
    config: dict[str, Any],
    state: dict[str, Any],
    worker: dict[str, Any],
    *,
    current_mode: str,
    task_status: str,
    expected_completion_statuses: set[str],
    now: datetime,
    fresh_tasks: dict[str, Any] | None = None,
    provider_report: dict[str, Any] | None = None,
    before_refresh: bool = False,
) -> bool:
    """Consume the outcome of a dead worker that has no provider failure.

    ``before_refresh`` is as in ``poll_workers``.
    """
    if is_terminal_worker(worker) or worker.get("status") == "manual_pending":
        return False

    if fresh_tasks is None:
        fresh_tasks = task_index_from_status(config, load_status(config))
    fresh_task = fresh_tasks.get(worker.get("task_id")) or {}
    metadata = (worker.get("request_snapshot") or {}).get("metadata") or {}
    asked = metadata.get("task") or {}
    failed_review = is_failed_evidence_request(asked.get("acceptance_review_request")) and "engineering_continuation" not in asked
    requires_receipt = failed_review or bool(metadata.get("dispatch_role"))
    run_id = str(worker.get("run_id") or "")
    receipt = _reported_end(worker, fresh_task)
    if receipt is None and not failed_review:
        # It has exited, so what it reported on the way is its last word, if it is its own.
        receipt = (fresh_task.get("worker_outcomes") or {}).get(run_id)
        if receipt:
            closing = {**fresh_task, "worker_outcomes": {run_id: {**receipt, "final": True}}}
            if _reported_end(worker, closing) is None:
                receipt = None
    if receipt and receipt.get("outcome") in {"advanced", "blocked", "progress"}:
        _consume_receipt(config, state, worker, receipt, fresh_tasks, now=now)
        return True

    if current_mode in {"planning", "coordination"}:
        undelivered = undelivered_declared_outputs(worker)
        if undelivered:
            finalize_terminal_worker_outcome(
                config,
                state,
                worker,
                "Worker exited without producing its declared output: "
                + ", ".join(undelivered[:3]),
                provider_report=provider_report,
                before_refresh=before_refresh,
            )
            return True
        worker["status"] = "completed"
        worker["last_event_at"] = utc_now()
        write_activity_log(
            config,
            {
                "type": "worker_completed",
                "provider": worker.get("provider"),
                "task_id": worker.get("task_id"),
                "message": f"{current_mode.title()} worker exited cleanly.",
                "worker_run_id": worker["run_id"],
                "session_url": worker.get("session_url"),
            },
        )
        finalize_queue_event_record(config, state, worker, "completed")
    elif task_status in expected_completion_statuses and not requires_receipt:
        worker["status"] = "completed"
        worker["last_event_at"] = utc_now()
        write_activity_log(
            config,
            {
                "type": "worker_completed",
                "provider": worker.get("provider"),
                "task_id": worker.get("task_id"),
                "message": f"Background worker process exited after advancing the task to `{task_status}`.",
                "worker_run_id": worker["run_id"],
                "pr_url": worker.get("pr_url"),
                "session_url": worker.get("session_url"),
            },
        )
        _account_for_result_file(worker, "advanced")
        finalize_queue_event_record(config, state, worker, "completed")
    else:
        outcome = worker_reported_outcome(worker)
        if not failed_review and outcome and outcome.get("outcome") == "blocked" and apply_worker_reported_block(config, worker, outcome):
            consume_worker_result(
                worker, outcome, completed_at=now.isoformat().replace("+00:00", "Z"), workers=state.get("workers")
            )
            finalize_queue_event_record(config, state, worker, "completed")
            write_activity_log(
                config,
                {
                    "type": "worker_completed",
                    "provider": worker.get("provider"),
                    "task_id": worker.get("task_id"),
                    "message": "Supervisor persisted the worker's reported task blocker.",
                    "worker_run_id": worker["run_id"],
                },
            )
            return True
        if outcome and outcome.get("outcome") in {"advanced", "progress"} and not requires_receipt:
            if not consume_progress_outcome(
                config, worker, outcome, now=now, state=state, task=fresh_task, task_map=fresh_tasks
            ):
                return False
            finalize_queue_event_record(config, state, worker, "completed")
            write_activity_log(
                config,
                {
                    "type": "worker_progress_completed",
                    "provider": worker.get("provider"),
                    "task_id": worker.get("task_id"),
                    "message": "Worker reported progress; its completed attempt owns the redispatch cooldown.",
                    "worker_run_id": worker["run_id"],
                    "result_id": worker.get("consumed_result_id"),
                    "redispatch_after": worker.get("redispatch_after"),
                    "progress_streak": worker.get("progress_streak"),
                },
            )
            return True

        # The cached task snapshot can predate a worker's final status write.
        fresh_status = str(fresh_task.get("status") or "").lower()
        if not requires_receipt and fresh_status and fresh_status != task_status and fresh_status in expected_completion_statuses:
            worker["status"] = "completed"
            worker["last_event_at"] = utc_now()
            write_activity_log(
                config,
                {
                    "type": "worker_completed",
                    "provider": worker.get("provider"),
                    "task_id": worker.get("task_id"),
                    "message": (
                        f"Background worker process exited after advancing the task to `{fresh_status}` "
                        "(observed on fresh re-read; cached snapshot predated the worker's status write)."
                    ),
                    "worker_run_id": worker["run_id"],
                    "pr_url": worker.get("pr_url"),
                    "session_url": worker.get("session_url"),
                },
            )
            _account_for_result_file(worker, "advanced")
            finalize_queue_event_record(config, state, worker, "completed")
        else:
            finalize_terminal_worker_outcome(
                config,
                state,
                worker,
                PREMATURE_EXIT_REASON,
                allow_provider_pause=True,
                provider_report=provider_report,
                before_refresh=before_refresh,
            )
            if outcome and outcome["outcome"] == "failed":
                _account_for_result_file(worker, "failed")

    if worker.get("status") == "completed":
        clear_lane_failure(state, worker.get("agent_id") or worker.get("provider"))
    return True


def _resume_keeps_phase(
    config: dict[str, Any],
    request: DeliveryRequest,
    snapshot: Mapping[str, Any],
    task: dict[str, Any],
    task_map: dict[str, dict[str, Any]],
) -> bool:
    """Whether the card still asks for the job this attempt was given, on the same candidate and evidence.

    A process resumes with the access of its first launch. If the card has moved
    on, the same seat may be due again, but for a different job with other access.
    """
    decision = resolve_domain_dispatch_target(task, task_map, ReadyDispatchPolicy.from_config(config))
    if decision is None or not _same_dispatch_phase(request.reason, decision.reason.value):
        return False
    if any(
        (snapshot.get(key) or None) != (task.get(key) or None)
        for key in ("candidate_sha", "candidate_generation", "reviewed_sha", "merge_sha", "acceptance_review_request")
    ):
        return False
    if not same_engineering_assignment(task, snapshot):
        return False
    if "engineering_continuation" in task:
        return request.reason == DomainDispatchReason.OWNED_IN_PROGRESS.value and not request.metadata.get("dispatch_access")
    review_request = task.get("acceptance_review_request")
    if task.get("status") != "acceptance" and not is_failed_evidence_request(review_request):
        return True
    if task.get("mutates_canonical") is False and request.reason == DomainDispatchReason.ACCEPTANCE_READY.value:
        return True
    evidence, metadata = review_request_snapshot(task, review_request), request.metadata or {}
    if evidence is None or metadata.get("dispatch_access") != "evidence_only":
        return False
    if is_failed_evidence_request(evidence):
        return metadata.get("failed_evidence_snapshot") == evidence
    return metadata.get("dispatch_merge_sha") == evidence["merge_sha"]


def _launched_in_canonical_checkout(config: dict[str, Any], metadata: Mapping[str, Any]) -> bool:
    """Whether the launch itself was given the shared checkout, whatever its path leads to now.

    The launch recorded the path with every link resolved.
    """
    launched_in = str(metadata.get("workspace_root") or "").strip()
    return not launched_in or Path(launched_in).expanduser() == config_path(config, "status_file").parent.resolve()


def _launch_place_is_unknown(config: dict[str, Any], launched: Mapping[str, Any], snapshot: Mapping[str, Any]) -> bool:
    """Whether the launch was somewhere else than in the main checkout, or may have been, and does not say where.

    Everything that takes a workspace falls back to the main checkout if none is
    named. That is right where there are no worktrees, and nothing is left of
    one, and for a planning card. A mode alone does not make it one: a request can
    name any, and an older release went by the mode and not by the card.
    """
    if launched.get("workspace_root"):
        return False
    if launched.get("workspace_git_dir") or launched.get("task_branch"):
        return True
    has_worktrees = (config_path(config, "status_file").parent / ".git").exists() and _worker_worktrees_enabled(config)
    planned = str(launched.get("mode") or "").strip().lower() == "planning" and (
        "task_class" not in snapshot or _is_planning_card(snapshot)
    )
    return has_worktrees and not planned


def _launched_as_card_is_worked_on(
    config: dict[str, Any],
    launched: Mapping[str, Any],
    snapshot: Mapping[str, Any],
    task: Mapping[str, Any],
    role: str | None,
) -> bool:
    """Whether the launch was for the class the card has now, in the kind of workspace a dispatch of it gets.

    An older release took both from the mode the event named. Where the class is
    not on record, that mode is all that tells it.
    """
    planned = _is_planning_card(task)
    mode = str(launched.get("mode") or "execution").strip().lower()
    if "task_class" in snapshot:
        if _is_planning_card(snapshot) != planned:
            return False
    elif (mode == "planning") != planned or not planned and in_control_mode(launched):
        return False
    if not launched.get("workspace_root") or not _worker_worktrees_enabled(config):
        return True  # Without a place named, _launch_place_is_unknown has the say.
    shared = _launched_in_canonical_checkout(config, launched)
    if role == "reviewer":
        isolated = snapshot.get("candidate_sha") not in (None, "", "not_applicable")
        return not (shared and isolated)
    # An owner whose worktree could not be made was sent to the main checkout, but with the card's branch.
    return shared == planned or shared and bool(launched.get("task_branch"))


def _workspace_is_as_launched(config: dict[str, Any], metadata: Mapping[str, Any]) -> bool:
    """Whether the recorded workspace still is this repository's worktree there, on what the launch was given.

    That is the branch, or the locked candidate. A worktree can be moved and
    another one, a link, another repository or a plain directory put in its place,
    so neither the path nor the branch says whose work is in there; what Git
    registered at the launch does. The canonical
    checkout is shared and was never on the card's branch to begin with.
    """
    if _launched_in_canonical_checkout(config, metadata):
        return True
    workspace = delivery_workspace_root(config, dict(metadata))
    if workspace == config_path(config, "status_file").parent.resolve():
        return False
    if not is_registered_worktree(config_path(config, "status_file").parent.resolve(), Path(str(metadata["workspace_root"]))):
        return False
    here = _registration_of_workspace(config, workspace)
    if any(metadata.get(key) not in (None, "", found) for key, found in here.items()):
        return False  # Another worktree, on the same branch by now; what this launch wrote is not in it.
    launched_on = str(metadata.get("task_branch") or "").strip()
    if not launched_on:
        return not metadata.get("dispatch_task_id")  # Only a run without a card has a workspace without either.
    return launched_on == (_current_branch(workspace) or _current_commit(workspace))


def _directory_identity(path: Path) -> tuple[int, int, int] | None:
    """What is at ``path`` itself, not where a link there leads; None if there is nothing."""
    try:
        found = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return None
    return found.st_dev, found.st_ino, found.st_mode


def _workspace_is_as_provisioned(
    config: dict[str, Any], metadata: Mapping[str, Any], provisioned: tuple[int, int, int] | None,
) -> bool:
    """Whether a first dispatch or a retry still gets the workspace that was made for it.

    Only a repository has worktrees to compare with. Without one no isolated
    workspace can be provisioned here, so one that was named by someone else has
    to be the very same directory it was then.
    """
    if (config_path(config, "status_file").parent / ".git").exists():
        return _workspace_is_as_launched(config, metadata)
    return _directory_identity(Path(str(metadata["workspace_root"]))) == provisioned


def _worktree_registration(config: dict[str, Any], workspace: Path) -> str | None:
    """Git's own directory for this worktree, which stays when the worktree is moved or its branch changes."""
    repo_root = config_path(config, "status_file").parent.resolve()
    if workspace == repo_root or not (repo_root / ".git").exists():
        return None
    result = _git_capture(workspace, ["rev-parse", "--absolute-git-dir"])
    found = (result.stdout or "").strip()
    return str(Path(found).resolve()) if result.returncode == 0 and found else None


def _registration_of_workspace(config: dict[str, Any], workspace: Path) -> dict[str, Any]:
    """What a launch records to tell its worktree from any other one that may take its place."""
    registration = _worktree_registration(config, workspace)
    return {
        "workspace_git_dir": registration,
        "workspace_registered_at": worktree_registered_at(registration) if registration else None,
    }


def _is_same_workspace(config: dict[str, Any], one: Mapping[str, Any], other: Mapping[str, Any]) -> bool:
    """Whether two launches were given the same worktree, wherever it is now, or the same branch.

    The main checkout is shared: cards whose scopes are apart work there side by
    side, but not two that were both sent to one branch.
    """
    repo_root = config_path(config, "status_file").parent.resolve()
    if (repo_root / ".git").exists():
        branch = str(one.get("task_branch") or "").strip()
        if branch and branch == str(other.get("task_branch") or "").strip() and not re.fullmatch(r"[0-9a-f]{40,64}", branch):
            return True
        registration = one.get("workspace_git_dir")
        if registration and registration == other.get("workspace_git_dir"):
            return True
    workspace = delivery_workspace_root(config, dict(one))
    return workspace != repo_root and workspace == delivery_workspace_root(config, dict(other))


def _workspace_is_in_use(
    config: dict[str, Any],
    state: Mapping[str, Any],
    run_id: str | None,
    launched: Mapping[str, Any],
    task_map: Mapping[str, Mapping[str, Any]],
    *,
    beside_task_id: str | None = None,
) -> bool:
    """Whether another attempt, of any card, may still be at work in the worktree of this launch.

    With ``beside_task_id`` only a writer of another card counts; what the card's
    own attempts allow is judged by ``_same_task_delivery_conflict``.
    """
    disk_workers, _, disk_evidence = _load_disk_leases(
        config, required=beside_task_id is None or isinstance(state, RuntimeState) and state.on_disk
    )
    return any(
        other_id != run_id
        and not (beside_task_id and (beside_task_id in cards_of_lease(other) or _worker_is_read_only(other)))
        and (
            _worker_may_still_run(other)
            or _delivery_unaccounted(other_id, other, task_map.get(card_of_lease(other)))
        )
        and _is_same_workspace(config, launched, _launch_metadata(config, other))
        for records in (*_own_records(state, disk_workers, disk_evidence), disk_workers, disk_evidence)
        for other_id, other in records.items()
    )


def _awaited_approval_id(worker: Mapping[str, Any]) -> str:
    """The operation a suspended attempt stopped at; empty for a record that does not say."""
    return str(worker.get("deferred_action") or "").strip()


def _denied_since(worker: Mapping[str, Any], resolved: list[dict[str, Any]]) -> bool:
    """Whether the last decision is a denial this attempt has not had yet. That one stops it, whatever it waits for."""
    return (
        bool(resolved) and resolved[-1].get("decision") == "deny"
        and resolved[-1].get("approval_id") != worker.get("last_approval_id")
    )


def _awaited_request_is_lost(worker: Mapping[str, Any], resolved: list[dict[str, Any]]) -> bool:
    """Whether the queue has nothing on the operation this attempt waits for.

    That another one was allowed, before or since, is no answer to it.
    """
    awaited = _awaited_approval_id(worker)
    if not awaited:
        return not resolved and bool(worker.get("deferred_tool_use"))
    return awaited not in {str(item.get("approval_id") or "").strip() for item in resolved} and not _denied_since(worker, resolved)


def _decision_for_suspended(worker: Mapping[str, Any], resolved: list[dict[str, Any]]) -> dict[str, Any] | None:
    """What was decided about the operation this attempt waits for, or None while that cannot be told.

    That another operation was allowed says nothing about this one. A denial that
    came last ends the attempt, whichever operation it was about.
    """
    awaited = _awaited_approval_id(worker)
    if not awaited or _denied_since(worker, resolved):
        return resolved[-1]
    decisions = [item for item in resolved if str(item.get("approval_id") or "").strip() == awaited]
    return decisions[0] if len(decisions) == 1 else None


def _refusal_by_approvals(
    config: dict[str, Any], worker: Mapping[str, Any], lease: Mapping[str, Any] | None, approval_id: str,
) -> str | None:
    """Why this approval is no answer to what the suspended attempt waits for. Call with the approvals locked."""
    names = names_of_run(worker)
    try:
        approvals = _read_approvals(config, complete=True)
    except (OSError, ValueError):
        return "resource_admission:approval_state_unreadable"
    history = [item for item in approvals["history"] if item["worker_run_id"] in names]
    decisions = [item for item in approvals["history"] if item["approval_id"] == approval_id]
    awaited = {_awaited_approval_id(copy) for copy in (worker, lease or {})} - {""} or {
        history[-1]["approval_id"] if history else ""
    }
    if (
        # An open request that does not say whose it is could be this attempt's.
        any(
            item["worker_run_id"] in {"", *names} or item["approval_id"] in {"", approval_id}
            for item in approvals["pending"]
        )
        or not approval_id
        or awaited != {approval_id}
        or len(decisions) != 1
        or decisions[0].get("decision") != "allow"
        or decisions[0].get("status") == "pending"
        or decisions[0]["worker_run_id"] not in names
        or history[-1].get("decision") != "allow"
    ):
        return "resource_admission:approval_changed"  # The next poll reads the new decision.
    if decisions[0]["task_id"] not in ("", str(worker.get("task_id") or "")):
        return "approval_for_another_task"
    return None


def _open_request_of(config: dict[str, Any], worker: Mapping[str, Any]) -> str | None:
    """Why no other attempt may follow this one yet: it asked for something nobody has decided about.

    Following it would end it, and the answer would be for nobody. A request that
    does not name its run counts unless it is about another card. A queue that is
    gone, or has lost a section, does not say that there is none.
    """
    if not (config.get("paths") or {}).get("approval_queue"):
        return None
    try:
        pending = _read_approvals(config, complete=True)["pending"]
    except (OSError, ValueError):
        return "resource_admission:approval_state_unreadable"
    names = names_of_run(worker)
    return "resource_admission:approval_pending" if any(
        item["worker_run_id"] in names or not item["worker_run_id"] and item["task_id"] in ("", card_of_lease(worker))
        for item in pending
    ) else None


def _resume_refusal(
    config: dict[str, Any], state: dict[str, Any], worker: dict[str, Any], approval: Mapping[str, Any],
) -> str | None:
    """Why this approval may not start the suspended attempt again. Call with the board locked.

    ``state`` can be older than the file and the board. A ``resource_admission:``
    reason passes with time; any other one ends the attempt.
    """
    run_id, approval_id = str(worker.get("run_id") or ""), str(approval.get("approval_id") or "").strip()
    try:
        lease = _load_disk_leases(config, required=True)[0].get(run_id)
    except (OSError, ValueError):
        return "resource_admission:runtime_state_unreadable"
    if (
        lease is None
        or is_other_delivery(worker, lease)
        or not is_active_worker(lease)
        or lease.get("delivery_phase")
        or _worker_process_alive(lease)
        or lease.get("last_approval_id") == approval_id
        or int(lease.get("resume_count") or 0) != int(worker.get("resume_count") or 0)
    ):
        return "attempt_ended_elsewhere"
    with approval_repository(config).lock():
        refusal = _refusal_by_approvals(config, worker, lease, approval_id)
    if refusal:
        return refusal
    task_id = str(worker.get("task_id") or "")
    launched = _launch_metadata(config, worker)
    asked = worker.get("request_snapshot") if isinstance(worker.get("request_snapshot"), Mapping) else {}
    if len(cards_of_lease(worker)) > 1 or misnamed_card(
        asked.get("task_id", worker.get("task_id")), _task_given_to(worker), launched.get("handoff"),
        launched.get("dispatch_task_id"),
    ):
        return "dispatch_card_not_named"
    if _launch_place_is_unknown(config, launched, _task_given_to(worker)):
        return "resume_workspace_unknown"
    if not delivery_workspace_root(config, launched).is_dir():
        return "resume_workspace_missing"
    if not _workspace_is_as_launched(config, launched):
        return "resume_workspace_changed"
    if not task_id:
        return None
    status = _load_dispatch_board(config)
    if not status:
        return "resource_admission:board_unreadable"
    task_map = task_index_from_status(config, status)
    task, request = task_map.get(task_id), request_for_worker(config, worker)
    if task is None or request is None:
        return "dispatch_acceptance_review_changed"
    if delivery_receipt(run_id, lease, task) is not None:
        return "resource_admission:attempt_has_ended"  # The next poll closes it with what it reported.
    snapshot, role = _task_given_to(worker), task_role_for_dispatch_reason(request.reason)
    if not worker_matches_current_assignment(config, worker, task_map) or not task_is_dispatch_eligible_for_agent(
        task, display_name_for(config, _worker_seat(worker)), role
    ):
        return "dispatch_role_contract_changed"
    if _write_scope_drifted(snapshot, task) or _writability_changed(snapshot, task):
        return "dispatch_write_scope_changed"
    if not _launched_as_card_is_worked_on(config, launched, snapshot, task, role):
        return "dispatch_role_contract_changed"  # A planned card is worked on elsewhere than an implemented one.
    if role == "reviewer" and any(
        snapshot.get(key) != task.get(key) for key in ("candidate_sha", "candidate_generation")
    ):
        return "dispatch_candidate_changed"
    if not _resume_keeps_phase(config, request, snapshot, task, task_map):
        return "dispatch_acceptance_review_changed"
    if not _launched_in_canonical_checkout(config, launched):
        if role != "reviewer" and launched.get("task_branch"):
            # The card can have moved to another branch, and left this one and its worktree to someone else.
            now = replace(request, metadata={**(request.metadata or {}), "task": task})
            if _execution_branch(config_path(config, "status_file").parent.resolve(), now) != launched["task_branch"]:
                return "resume_workspace_changed"
    return _other_run_beside_resumed(config, state, worker)


def _other_run_beside_resumed(config: dict[str, Any], state: dict[str, Any], worker: dict[str, Any]) -> str | None:
    """Which other run keeps this suspended attempt of a card from going on, by the board and the runs on file."""
    run_id, task_id = str(worker.get("run_id") or ""), str(worker.get("task_id") or "")
    if not task_id:
        return None
    task_map = task_index_from_status(config, _load_dispatch_board(config) or {})
    task, request = task_map.get(task_id), request_for_worker(config, worker)
    if task is None or request is None:
        return "resource_admission:board_unreadable"
    launched, role = _launch_metadata(config, worker), task_role_for_dispatch_reason(request.reason)
    try:
        here = {**launched, "workspace_git_dir": _worktree_registration(config, delivery_workspace_root(config, launched))}
        if _workspace_is_in_use(config, state, run_id, here, task_map):
            return "resource_admission:workspace_in_use"
    except (OSError, ValueError):
        return "resource_admission:runtime_state_unreadable"
    lands = lands_on_a_branch(worker)  # It goes on as what it was launched for.
    is_read_only = not lands and _request_is_read_only(request, role)
    return _same_task_delivery_conflict(
        config, state, request, queue_event_id=None, parent_run_id=run_id, is_read_only=is_read_only,
        from_queue=False, task_map=task_map,
    ) or _task_write_scope_delivery_conflict(
        config, state, task_id, task, _task_given_to(worker), task_map, role=role, is_read_only=is_read_only,
        lands=lands, exclude_run_ids=frozenset({run_id}),
    )


def _resume_lane_is_paused(
    config: dict[str, Any], state: dict[str, Any], provider_report: dict[str, Any] | None, worker: Mapping[str, Any],
) -> bool:
    return is_agent_dispatch_paused(
        config, state, _worker_seat(worker), provider_report=provider_report or {"providers": {}},
    )


def _resume_approved_worker(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any],
    worker: dict[str, Any],
    approval: dict[str, Any],
    *,
    sync: Callable[[], None] | None = None,
) -> tuple[str | None, dict[str, Any] | None]:
    """Resume a suspended attempt under the same lock and lease rules as a delivery.

    Returns (refusal, resumed process). The lease is on disk before the process
    starts, so a transfer or another dispatcher cannot slip in between.
    """
    paths = (config.get("paths") or {}) if isinstance(config, dict) else {}
    if not paths.get("state_file"):  # Nothing is persisted, so there is no lease to check against.
        worker["last_approval_id"] = approval.get("approval_id")
        return None, resume_claude_worker(config, worker, provider_report, approval=approval)
    run_id = str(worker["run_id"])
    with _board_transaction(config):
        refusal = _resume_refusal(config, state, worker, approval)
        if refusal:
            return refusal, None
        before = {"status": worker.get("status"), "pid": worker.get("pid")}

        def lease_refusal() -> str | None:
            # Neither a decision nor a save takes the board lock, so either can have come since the checks.
            if sync is not None:
                sync()
            if _resume_lane_is_paused(config, state, provider_report, worker):
                return "resource_admission:provider_paused"
            return _refusal_by_approvals(config, worker, None, str(approval.get("approval_id") or "").strip()) or (
                _other_run_beside_resumed(config, state, worker)
            )

        reserved = {
            **worker, "agent_id": worker.get("agent_id") or normalize_agent_id(_worker_seat(worker)),
            "last_approval_id": approval.get("approval_id"), "status": "started", "delivery_phase": "delivering", "pid": None,
            "last_event_at": utc_now(),
        }
        if exit_cannot_be_seen(worker):
            reserved["given_up"] = True  # The new process says nothing about the one nobody saw stop.
        try:
            if not persist_worker_lease(
                config, state, run_id, reserved, refusal=lease_refusal, beside=approval_repository(config).lock(),
                save_fn=save_runtime_state,
            ):
                return "attempt_ended_elsewhere", None
        except LeaseRefused as exc:
            return exc.reason, None
        # This copy goes on from what is on file now; if the start fails halfway, it stays reserved in both.
        worker.clear()
        worker.update(reserved)
        with _launch_identity(worker.get("reservation_id")):
            resumed = resume_claude_worker(config, worker, provider_report, approval=approval)
        worker.pop("delivery_phase")
        if not resumed:
            worker.update(before, last_event_at=utc_now())
        persist_worker_lease(config, state, run_id, worker, save_fn=save_runtime_state)
    return None, resumed


def handle_worker_approval_state(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any],
    worker: dict[str, Any],
    *,
    pending: list[dict[str, Any]],
    resolved: list[dict[str, Any]],
    alive: bool,
    resume: bool = True,
    sync: Callable[[], None] | None = None,
) -> tuple[bool, bool]:
    """Advance approval state and report (stop_processing, changed).

    Without ``resume`` an exited session that may go on stays suspended, for
    ``resume_approved_workers``.
    """
    if pending:
        if not alive and not worker_supports_approval_resume(worker):
            worker["status"] = "failed"
            worker["deferred_action"] = None
            worker["deferred_tool_use"] = None
            worker["last_event_at"] = utc_now()
            worker["last_error"] = "Worker exited while waiting for approval."
            for approval in pending:
                approval_id = approval.get("recorded_approval_id") or approval.get("approval_id")
                if not approval_id:
                    continue
                try:
                    resolve_approval(
                        config,
                        approval_id,
                        decision="deny",
                        note="Auto-denied because the worker exited before approval could be applied.",
                        remember=False,
                    )
                except KeyError:
                    pass
            write_activity_log(
                config,
                {
                    "type": "worker_failed",
                    "provider": worker.get("provider"),
                    "task_id": worker.get("task_id"),
                    "message": worker["last_error"],
                    "worker_run_id": worker["run_id"],
                },
            )
            finalize_queue_event_record(config, state, worker, "failed", worker["last_error"])
            return True, True

        approval = pending[0]
        next_status = "waiting_approval" if alive else "suspended_approval"
        if worker.get("status") == next_status:
            if alive and _awaited_approval_id(worker) not in {str(item.get("approval_id") or "") for item in pending}:
                # The live session has had its answer to the last one and asks for the next.
                worker["deferred_action"] = approval.get("approval_id")
                if resolved:
                    worker["last_approval_id"] = resolved[-1].get("approval_id")
                worker["last_event_at"] = utc_now()
                return True, True
            return True, False
        # A live session moves on to its next operation. One that has exited still
        # stands at the one it was seen waiting for, whatever else is pending.
        awaited = _awaited_approval_id(worker) if worker.get("status") in {"waiting_approval", "suspended_approval"} else ""
        worker["status"] = next_status
        worker["deferred_action"] = approval.get("approval_id") if alive or not awaited else awaited
        if resolved and (alive or not awaited):
            # It went on after these, or it would not have come to ask for this one.
            worker["last_approval_id"] = resolved[-1].get("approval_id")
        worker["last_event_at"] = approval.get("created_at") or worker.get("last_event_at") or utc_now()
        write_activity_log(
            config,
            {
                "type": "worker_waiting_approval",
                "provider": worker.get("provider"),
                "task_id": worker.get("task_id"),
                "message": (
                    f"Worker suspended for approval {worker['deferred_action']}"
                    if next_status == "suspended_approval"
                    else f"Worker waiting on approval {worker['deferred_action']}"
                ),
                "worker_run_id": worker["run_id"],
                "approval_id": worker["deferred_action"],
            },
        )
        if worker.get("queue_event_id"):
            queue_status(state, worker["queue_event_id"])["status"] = "manual_pending"
        return True, True

    changed = False
    request_is_lost = _awaited_request_is_lost(worker, resolved)
    if worker.get("status") in {"waiting_approval", "suspended_approval"} and resolved and not (
        request_is_lost and worker_supports_approval_resume(worker)
    ):
        latest = resolved[-1] if alive or not worker_supports_approval_resume(worker) else _decision_for_suspended(worker, resolved)
        if latest is None:
            changed = worker.get("status") != "suspended_approval"
            worker["status"] = "suspended_approval"
            return True, changed
        if latest.get("approval_id") != worker.get("last_approval_id"):
            if latest.get("decision") == "allow" and not alive and worker_supports_approval_resume(worker):
                if not resume:
                    changed = worker.get("status") != "suspended_approval"
                    worker["status"] = "suspended_approval"
                    return True, changed
                # The suspended attempt released its slot. Other work may now
                # occupy it, so do not consume this approval until a resumed
                # process can be admitted. Its exact approval/task binding stays
                # intact while it waits; this does not authorize another action.
                admission_state = {
                    **state,
                    "workers": {run_id: item for run_id, item in state.get("workers", {}).items()
                                if run_id != worker.get("run_id")},
                }
                snapshot = worker.get("request_snapshot") or {}
                admission = resource_admission_decision(
                    config, admission_state, snapshot.get("metadata") or worker.get("metadata"),
                    agent_id=_worker_seat(worker),
                )
                if not admission.allowed or _resume_lane_is_paused(config, state, provider_report, worker):
                    changed = worker.get("status") != "suspended_approval"
                    worker["status"] = "suspended_approval"
                    return True, changed
                refusal, resumed = _resume_approved_worker(
                    config, state, provider_report, worker, latest, sync=sync,
                )
                if str(refusal or "").startswith("resource_admission:"):
                    changed = worker.get("status") != "suspended_approval"
                    worker["status"] = "suspended_approval"
                    return True, changed
                if refusal:
                    message = f"Approval {latest.get('approval_id')} came too late to resume this attempt: {refusal}"
                    _follow_other_copy(config, worker, message)
                    if is_terminal_worker(worker):
                        finalize_queue_event_record(config, state, worker, "completed", message)
                    write_activity_log(
                        config,
                        {
                            "type": "worker_superseded",
                            "provider": worker.get("provider"),
                            "task_id": worker.get("task_id"),
                            "message": message,
                            "worker_run_id": worker.get("run_id"),
                            "approval_id": latest.get("approval_id"),
                        },
                    )
                    return True, True
            worker["last_approval_id"] = latest.get("approval_id")
            # A live worker consumes the broker's approval itself. Launching a
            # second process can collide with its existing systemd unit and
            # replace the live worker's stdout path with a failed launch log.
            # Only an exited, resumable session needs a replacement process.
            if latest.get("decision") == "allow" and not alive and worker_supports_approval_resume(worker):
                write_activity_log(
                    config,
                    {
                        "type": "worker_resumed",
                        "provider": worker.get("provider"),
                        "task_id": worker.get("task_id"),
                        "message": f"Resumed worker after approval {latest.get('approval_id')}",
                        "worker_run_id": worker["run_id"],
                        "approval_id": latest.get("approval_id"),
                        "command": resumed.get("command") if resumed else None,
                        "log_path": resumed.get("log_path") if resumed else None,
                        "allowed_tools": resumed.get("allowed_tools") if resumed else None,
                    },
                )
                changed = True
                if resumed:
                    return True, True
            # The broker denies this tool operation, not the entire live CLI
            # session. Keep its record so cleanup cannot remove an in-use
            # worktree while the worker chooses an authorized alternative.
            if latest.get("decision") == "deny" and not alive:
                worker["status"] = "failed"
                worker["last_event_at"] = utc_now()
                reason = latest.get("note") or "Worker approval denied."
                write_activity_log(
                    config,
                    {
                        "type": "worker_failed",
                        "provider": worker.get("provider"),
                        "task_id": worker.get("task_id"),
                        "message": reason,
                        "worker_run_id": worker["run_id"],
                        "approval_id": latest.get("approval_id"),
                    },
                )
                finalize_queue_event_record(config, state, worker, "failed", reason)
                return True, True
        changed = True

    current_status = worker.get("status")
    if current_status not in {"waiting_approval", "suspended_approval"}:
        return False, changed
    if request_is_lost and worker_supports_approval_resume(worker):
        # The request was on file once, so a queue without it is a new or an older one, and nobody has decided about it.
        status = "waiting_approval" if alive else "suspended_approval"
        changed = changed or worker.get("status") != status
        worker["status"] = status
        if worker.get("lost_approval_logged"):
            return True, changed
        worker["lost_approval_logged"] = True
        awaited = _awaited_approval_id(worker) or "the operation it stopped at"
        write_activity_log(config, {
            "type": "worker_approval_missing", "provider": worker.get("provider"), "task_id": worker.get("task_id"),
            "worker_run_id": worker["run_id"], "approval_id": _awaited_approval_id(worker),
            "message": (
                f"The approval queue has no entry for {awaited}, which this attempt waits for. "
                "Restore the queue, or assign the card again to give the attempt up."
            ),
        })
        return True, True

    worker["deferred_action"] = None
    worker["deferred_tool_use"] = None
    if not resolved:
        worker["last_approval_id"] = None
    worker["last_event_at"] = utc_now()
    if alive:
        worker["status"] = "running"
    else:
        worker["status"] = "failed"
        worker["last_error"] = (
            "Approval state disappeared before the worker could resume."
            if current_status == "waiting_approval"
            else "Approval state disappeared before the suspended worker could resume."
        )
        write_activity_log(
            config,
            {
                "type": "worker_failed",
                "provider": worker.get("provider"),
                "task_id": worker.get("task_id"),
                "message": worker["last_error"],
                "worker_run_id": worker["run_id"],
            },
        )
        finalize_queue_event_record(config, state, worker, "failed", worker["last_error"])
    return False, True


def supersede_worker(
    config: dict[str, Any],
    state: dict[str, Any],
    worker: dict[str, Any],
    *,
    alive: bool,
    reason: str,
    console_reason: str,
) -> bool:
    """Supersede a worker unless its dispatch cooldown still protects it."""
    if alive and worker_in_dispatch_cooldown(
        worker,
        ready_dispatch_settings(config).get("dispatch_cooldown_seconds", 300),
    ):
        return False
    if alive:
        terminate_worker_pid(worker.get("pid"))
    worker["status"] = "superseded"
    worker["last_event_at"] = utc_now()
    worker["last_error"] = reason
    finalize_queue_event_record(config, state, worker, "completed", reason)
    write_activity_log(
        config,
        {
            "type": "worker_superseded",
            "provider": worker.get("provider"),
            "task_id": worker.get("task_id"),
            "message": reason,
            "worker_run_id": worker.get("run_id"),
        },
    )
    console_log(
        f"worker superseded{console_reason}: task={worker.get('task_id')} "
        f"provider={worker.get('provider')} run={worker.get('run_id')}",
        quiet=SUPERVISOR_LOG_QUIET,
    )
    return True


def _drop_worker_record(state: dict[str, Any], run_id: str) -> None:
    """Remove a worker the lifecycle no longer tracks, keeping what it still owes."""
    worker = state["workers"].pop(run_id, None)
    if isinstance(worker, dict):
        record_pruned_worker_evidence(state, run_id, worker)


def _settle_reaped_deliveries(state: dict[str, Any], task_map: dict[str, dict[str, Any]]) -> bool:
    """Close the books on finished or reaped deliveries whose outcome reached the board."""
    finished = {
        run_id: worker for run_id, worker in _dict_records(state.get("workers")).items() if is_terminal_worker(worker)
    }
    changed = False
    for run_id, record in [*finished.items(), *_pruned_worker_evidence(state).items()]:
        if not end_is_unknown(record):
            continue
        settled = delivery_receipt(run_id, record, task_map.get(card_of_lease(record)))
        if settled is not None:
            record.pop("delivery_phase", None)
            record["settled_by_run_id"] = settled[0]
            if run_id not in finished:
                record["status"] = "completed"
            changed = True
    return changed


def _find_delivered_process(
    config: dict[str, Any], lease_id: str, run_id: str | None, worker: Mapping[str, Any],
) -> dict[str, str] | None:
    """Find the root process of exactly this delivery.

    The run id its launch reported or the lease id stamped on it identifies the
    process. Its card, seat, role and board must not contradict the lease.
    """
    metadata = (worker.get("request_snapshot") or {}).get("metadata") or {}
    root = config_path(config, "status_file").parent.resolve()
    expected = {
        "ORCH_DISPATCH_TASK_ID": worker.get("task_id"),
        "ORCH_TASK_ID": worker.get("task_id"),
        "ORCH_DISPATCH_AGENT": metadata.get("dispatch_agent"),
        "ORCH_DISPATCH_ROLE": metadata.get("dispatch_role"),
    }
    matches: dict[int, dict[str, str]] = {}
    for entry in Path("/proc").glob("[0-9]*/environ"):
        try:
            pairs = (
                item.partition(b"=") for item in entry.read_bytes().split(b"\0")
                if item.startswith((b"ORCH_", b"AI_STATUS_ROOT="))
            )
            env = {os.fsdecode(key): os.fsdecode(value) for key, _, value in pairs}
        except OSError:
            continue  # Exited, or another user's process.
        if (
            env.get("ORCH_RUN_ID")
            and (env["ORCH_RUN_ID"] in {lease_id, run_id} or env.get(LAUNCH_LEASE_ENV) == lease_id)
            and all(not env.get(name) or not value or env[name] == value for name, value in expected.items())
            and all(
                not env.get(name) or Path(env[name]).resolve() == root
                for name in ("ORCH_STATUS_ROOT", "AI_STATUS_ROOT", "ORCH_CANONICAL_ROOT")
            )
        ):
            matches[int(entry.parent.name)] = env
    if len({env["ORCH_RUN_ID"] for env in matches.values()}) != 1:
        return None
    for pid, env in sorted(matches.items()):
        try:
            # Children inherit the environment; the root's parent does not have it.
            parent = int(Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rpartition(")")[2].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        if parent not in matches:
            return {**env, "pid": str(pid)}
    return None


def _delivery_resolved_elsewhere(
    config: dict[str, Any], state: dict[str, Any], lease_id: str, worker: dict[str, Any],
) -> bool:
    """Follow another copy of the state that already decided this write-ahead lease.

    The lease is on disk before the launch and stays there until someone decides
    it. That one also removed the launch record, so this copy would decide with
    less. Hold the runtime lock from here until the own decision is written.
    """
    if not (config.get("paths") or {}).get("state_file"):
        return False
    lease = _load_disk_leases(config, required=True)[0].get(lease_id)
    if lease is None:
        state["workers"].pop(lease_id, None)  # Replaced by the run it launched, which a save brings in.
        return True
    if lease.get("delivery_phase") == "delivering":
        return False
    worker.clear()
    worker.update(lease)
    return True


def _runtime_lock(config: dict[str, Any]) -> Any:
    return (
        runtime_state_lock(config_path(config, "state_file"))
        if (config.get("paths") or {}).get("state_file") else nullcontext()
    )


def _resolve_unknown_delivery(
    config: dict[str, Any], state: dict[str, Any], lease_id: str, worker: dict[str, Any], task: dict[str, Any],
) -> bool:
    """Decide a write-ahead lease whose launch result was never recorded.

    The launch either left a process, which is tracked again under its own run
    id, or committed an outcome. A missing PID is not evidence that it ended,
    and neither is an outcome of another attempt: without a sign of exactly this
    delivery the lease stays and keeps its scopes.
    """
    workers = state["workers"]
    # The record goes only after the decision is on disk, so read it first: whatever
    # is missing here because of another copy, that copy's decision shows below.
    launched = _load_launch_record(config, lease_id)
    if _delivery_resolved_elsewhere(config, state, lease_id, worker):
        return True
    if launched is None:
        # It names the run whose result is still to be checked; deciding without it would skip that.
        if worker.get("unreadable_launch_logged"):
            return False
        worker["unreadable_launch_logged"] = True
        write_activity_log(config, {
            "type": "worker_delivery_unknown", "task_id": worker.get("task_id"), "worker_run_id": lease_id,
            "message": (
                f"The launch result kept at {_launch_record_path(config, lease_id)} is unreadable. The card and its "
                "write_scopes stay reserved until it is repaired, or removed once nothing of that launch is left."
            ),
        })
        return True
    run_id = str(launched.get("run_id") or "") or None

    def unknown(finding: str) -> bool:
        if worker.get("unknown_delivery_logged"):
            return False
        worker["unknown_delivery_logged"] = True
        write_activity_log(config, {
            "type": "worker_delivery_unknown", "task_id": worker.get("task_id"), "worker_run_id": lease_id,
            "message": (
                f"{finding} The card and its write_scopes stay reserved. After confirming that nothing is running, its "
                f"owner releases it with ORCH_RUN_ID={lease_id} ai-status.sh blocker {worker.get('task_id')} <reason> "
                "<waiting-for>."
            ),
        })
        return True

    def track(record: dict[str, Any], message: str) -> bool:
        record = dict(record)
        has_traces = _run_name_has_traces(config, record["run_id"], worker, record)
        for key in (
            "delivery_phase", "unknown_delivery_logged", "unreadable_launch_logged", "name_has_traces", "reserved_at",
        ):
            record.pop(key, None)
        with _runtime_lock(config):
            if _delivery_resolved_elsewhere(config, state, lease_id, worker):
                return True
            try:
                open_worker_lease(
                    config, state, record["run_id"], record, replace_run_id=lease_id, name_has_traces=has_traces is not False,
                    save_fn=save_runtime_state,
                )
            except RunAlreadyKnown as exc:
                return unknown(f"What the launch left cannot be tracked: {exc}.")
        workers.pop(lease_id, None)
        workers[record["run_id"]] = record
        _drop_launch_record(config, lease_id)
        write_activity_log(config, {
            "type": "worker_delivery_recovered", "task_id": worker.get("task_id"), "worker_run_id": record["run_id"],
            "message": message,
        })
        return True

    recorded = recorded_run(state, run_id) if run_id else None
    if recorded is not None and recorded.get("reservation_id") == lease_id:
        return track(dict(recorded), f"Delivery {lease_id} had been recorded after all.")
    if recorded is not None or run_id and (
        run_name_is_taken(config, run_id, lease_id) or _run_name_has_traces(config, run_id, worker, launched) is not False
    ):
        # The launch gave its run the name of another one. Neither the record nor the receipts of that one are
        # about this delivery; what ends it is only what is recorded under the name of the reservation.
        if _worker_process_alive(launched):
            return unknown(f"Its launch reported {run_id}, which is another run's, and its process is still running.")
        run_id = None
    elif launched.get("pid") or launched.get("status") == "manual_pending":
        return track(launched, f"Recorded delivery {lease_id} from the launch result kept beside the state file.")
    found = _find_delivered_process(config, lease_id, run_id, worker)
    if found is not None:
        adopted = {**worker, "run_id": found["ORCH_RUN_ID"], "reservation_id": lease_id, "pid": int(found["pid"]),
                   "status": "running", "last_event_at": utc_now(), "worker_unit": found.get("ORCH_WORKER_UNIT") or None}
        if worker.get("adapter") == "codex":
            adopted.update(mode="codex", result_path=str(worker_result_path(config, adopted["run_id"])))
        return track(adopted, f"Tracking the running process of delivery {lease_id} again.")
    settled = delivery_receipt(lease_id, {**worker, "launched_run_id": run_id}, task)
    if settled is not None:
        receipt_id, receipt = settled
        # An operator closes the delivery under its lease id, but an earlier receipt
        # of the attempt itself can still tell which run id it had.
        launched_id = run_id or next(
            (key for key, item in _dict_records(task.get("worker_outcomes")).items() if item.get("lease_id") == lease_id),
            receipt_id,
        )
        # The receipt decides the outcome; a result file the attempt left behind
        # still has to agree with it before the delivery counts as consumed. The
        # file may also come later, so whoever checks then needs to know its path.
        result_path = Path(launched.get("result_path") or worker_result_path(config, launched_id))
        ended = {**worker, "launched_run_id": launched_id}
        if result_path.exists():
            ended["result_path"] = str(result_path)
        else:
            ended.update(expected_result_path=str(result_path), settled_outcome=str(receipt["outcome"]))
        for key in ("delivery_phase", "unknown_delivery_logged", "unreadable_launch_logged"):
            ended.pop(key, None)
        consume_worker_result(ended, receipt, completed_at=utc_now())
        _account_for_result_file(ended, str(receipt["outcome"]))
        # On disk first: until then the launch record is the only place that knows the run id,
        # and this lease has to stay open so that the next poll tries again.
        with _runtime_lock(config):
            if _delivery_resolved_elsewhere(config, state, lease_id, worker):
                return True
            persist_worker_lease(config, state, lease_id, ended, save_fn=save_runtime_state)
        worker.clear()
        worker.update(ended)
        retire_superseded_redispatches(workers, completed=worker)
        finalize_queue_event_record(config, state, worker, "completed")
        _drop_launch_record(config, lease_id)
        write_activity_log(config, {
            "type": "worker_completed", "task_id": worker.get("task_id"), "worker_run_id": lease_id,
            "message": f"Unrecorded delivery ended with the committed outcome of {receipt_id}: {receipt.get('command')}",
        })
        return True
    return unknown("The launch result was never recorded and no process or committed outcome was found.")


def _runs_without_exit(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        run_id: worker for run_id, worker in _dict_records(state.get("workers")).items() if exit_cannot_be_seen(worker)
    }


def _mark_given_up(unseen: dict[str, dict[str, Any]], task_map: dict[str, dict[str, Any]]) -> None:
    for run_id, worker in unseen.items():
        # Whatever ended or suspended it here saw no exit, and what the run reported on the way is no end either.
        if (is_terminal_worker(worker) or waits_for_decision(worker)) and not end_was_shown(run_id, worker, task_map.get(card_of_lease(worker))):
            worker["given_up"] = True


def _current_approvals(config: dict[str, Any]) -> tuple[dict[str, list[dict[str, Any]]], bool] | None:
    try:
        return read_approval_snapshot(config)
    except KeyError:
        # Embedded supervisors may supply the repository without a queue path.
        try:
            return load_approval_state(config), True
        except KeyError:
            return {"pending": [], "history": []}, True
    except (OSError, ValueError) as exc:
        console_log(f"approvals cannot be read, so no attempt is resumed or ended: {exc}", quiet=SUPERVISOR_LOG_QUIET)
        return None


def resume_approved_workers(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any],
    *,
    sync: Callable[[], None] | None = None,
) -> bool:
    """Go on with each exited session whose operation was allowed, once the exits ``poll_workers`` saw are on file.

    Checking its worktree can wait on Git, so the decision is read again for each
    one. This ends or continues admitted work, so a release lease does not hold it
    back; a pause of its lane does, and ``sync`` brings in one written meanwhile.
    """
    changed = False
    for worker in list(_dict_records(state.get("workers")).values()):
        if (
            not waits_for_decision(worker) or worker.get("delivery_phase")
            or not worker_supports_approval_resume(worker) or _worker_process_alive(worker)
        ):
            continue
        if runtime_state_lost(config, state):
            return changed
        snapshot = _current_approvals(config)
        if snapshot is None or not snapshot[1]:
            return changed
        pending, resolved = (_approvals_of_run(snapshot[0][name], worker) for name in ("pending", "history"))
        if pending or not resolved or _awaited_request_is_lost(worker, resolved):
            continue  # Nothing to go on with; the poll keeps or ends these.
        latest = _decision_for_suspended(worker, resolved)
        if latest is None or latest.get("decision") != "allow" or latest.get("approval_id") == worker.get("last_approval_id"):
            continue
        if sync is not None:
            sync()
        changed = handle_worker_approval_state(
            config, state, provider_report, worker, pending=pending, resolved=resolved, alive=False, sync=sync,
        )[1] or changed
    return changed


def poll_workers(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any] | None = None,
    *,
    save: Callable[[], None] | None = None,
    resume_approved: bool = True,
    before_refresh: bool = False,
) -> bool:
    """Settle what became of each attempt and put it on file, with ``save`` if given.

    Nothing is started before that, because every start can wait on Git. What is
    approved goes on afterwards, unless the caller sees to that itself; the rest is
    for ``relaunch_due_workers`` and ``process_queue``.

    With ``before_refresh`` no provider report is used or fetched, which can wait on
    a CLI. A failure that may move its card is only put on file as ended, and one
    that is still running and an inbox lane to be freed stay as they are, all for
    the next poll with a report.
    """
    changed = False
    if runtime_state_lost(config, state):
        return False  # What this copy remembers may be over; the save says why nothing moves.

    snapshot = _current_approvals(config)
    if snapshot is None:
        return False
    status = _load_dispatch_board(config)
    if status is None:
        return False  # Without the board nothing can be called finished, moved or stale.
    task_map = task_index_from_status(config, status)
    valid_queue_event_ids = set(state.get("queue", {}).get("events", {}))
    redispatch_statuses = redispatch_candidate_statuses(config)
    active_worker_statuses = set(ACTIVE_RUNTIME_STATUSES)
    stall_after = float(config.get("supervisor", {}).get("stall_after_seconds", 300))
    now = datetime.now(timezone.utc)
    if provider_report is None and not before_refresh:
        provider_report = load_provider_report(config)
    unseen = _runs_without_exit(state)
    changed = _settle_reaped_deliveries(state, task_map) or changed
    workers = state.setdefault("workers", {})
    complete_records(workers)
    worker_cpu_ticks = worker_process_tree_cpu_ticks(
        [int(worker["pid"]) for worker in workers.values() if str(worker.get("pid") or "").isdigit()]
    )
    for worker in state.get("workers", {}).values():
        if not isinstance(worker, dict) or not str(worker.get("pid") or "").isdigit():
            continue
        unit_usage = worker_unit_cpu_usage(worker)
        if unit_usage is not None:
            worker_cpu_ticks[int(worker["pid"])] = unit_usage
    for run_id, worker in list(workers.items()):
        previous_last_event_at = worker.get("last_event_at")
        task = task_map.get(worker.get("task_id"), {})
        # Finished attempts are immutable history. Their result was consumed
        # exactly once when they became terminal, so a later poll must not
        # reinterpret the same result file or refresh any timestamps.
        if is_terminal_worker(worker):
            continue
        if worker.get("delivery_phase") == "delivering":
            changed = _resolve_unknown_delivery(config, state, run_id, worker, task) or changed
            continue
        cached_status = str(task.get("status") or "").lower()
        update_from_log(config, worker)
        alive = _worker_process_alive(worker)
        approvals, intact = snapshot
        if not alive:
            # A final log record, board receipt or approval can arrive after
            # the poll began. Only an observation after exit can settle it.
            update_from_log(config, worker)
            latest = _current_approvals(config)
            board = _load_dispatch_board(config)
            if latest is None or board is None:
                continue
            approvals, intact = latest
            task_map = task_index_from_status(config, board)
            task = task_map.get(worker.get("task_id"), {})
            # A missing section cannot prove abandonment. Independent completion
            # receipts and unbound coordination jobs can still be processed.
            if not intact and (
                worker.get("queue_event_id") and worker["queue_event_id"] not in valid_queue_event_ids
                or (card_of_lease(worker) or worker_supports_approval_resume(worker))
                and delivery_receipt(run_id, worker, task) is None
            ):
                continue
            if intact and lease_is_orphaned(worker, valid_queue_event_ids, approvals["pending"], run_id=run_id):
                task_status = str(task_map.get(worker.get("task_id"), {}).get("status") or "").lower()
                _drop_worker_record(state, run_id)
                write_activity_log(
                    config,
                    {
                        "type": "worker_reaped",
                        "provider": worker.get("provider"),
                        "task_id": worker.get("task_id"),
                        "message": (
                            "Dropped orphaned worker after its queue event disappeared; open tasks will be redispatched."
                            if task_status in {"todo", "in_progress", "review", "blocked"}
                            else "Dropped orphaned worker after its queue event disappeared."
                        ),
                        "worker_run_id": worker.get("run_id"),
                    },
                )
                changed = True
                continue
            if _relaunch_kind(worker) == "undecided" and not before_refresh:
                worker.pop("relaunch")
                if worker.get("status") == "retry_backoff":
                    worker["status"] = "running"
                    worker.pop("next_retry_at", None)
                changed = True
        if not intact and worker.get("status") in {"waiting_approval", "suspended_approval"}:
            continue
        if (
            not alive and worker.get("status") not in {"manual_pending", "fallback"}
            and not _approvals_of_run(approvals["pending"], worker)
            and _settle_by_reported_end(config, state, worker, task_map)
        ):
            changed = True
            continue
        last_event_advanced = bool(
            previous_last_event_at
            and worker.get("last_event_at")
            and worker.get("last_event_at") > previous_last_event_at
        )
        previous_process_activity_at = worker.get("last_process_activity_at")
        process_activity_advanced, process_activity_persisted = observe_worker_process_activity(
            worker,
            worker_cpu_ticks.get(int(worker["pid"])) if str(worker.get("pid") or "").isdigit() else None,
            now,
        )
        if (
            process_activity_advanced
            and not last_event_advanced
            and worker.get("_agy_retry_noise_detected")
        ):
            # agy floods /proc CPU accounting with retry-loop noise while a turn is
            # stuck in a repeated error_message cycle (see
            # _agy_stream_productive_event_count). This poll's update_from_log call
            # found concrete evidence of that noise -- the log moved past the last
            # productive event and now ends in an error/retry loop -- so a
            # bare CPU tick increase must not renew the effective stall clock or the
            # stalled->running recovery below, or an ordinary retry keeps an
            # error-only loop looking alive forever. A quiet-but-live agy worker
            # outside such a loop (e.g. idle while a background test runs) keeps
            # its CPU-tick activity credit, same as any other adapter's quiet
            # child-command progress.
            if previous_process_activity_at is None:
                worker.pop("last_process_activity_at", None)
            else:
                worker["last_process_activity_at"] = previous_process_activity_at
            process_activity_advanced = False
            process_activity_persisted = False
        changed = process_activity_persisted or changed
        current_mode = worker_runtime_mode(worker)
        task_status = str(task.get("status") or "").lower()
        expected_completion_statuses = worker_expected_completion_statuses(config, worker, task)
        assignment_moved = (
            worker.get("queue_event_id")
            and current_mode == "execution"
            and not worker_matches_current_assignment(config, worker, task_map)
        )
        priority_escalation = (
            worker.get("queue_event_id")
            and current_mode == "execution"
            and worker.get("status") in active_worker_statuses
            and higher_priority_ready_task_exists(config, worker, task_map, state=state, active_statuses=active_worker_statuses)
        )
        supersede_reason = None
        console_reason = ""
        if assignment_moved and not (not alive and task_status in expected_completion_statuses):
            supersede_reason = "Worker superseded after task responsibility moved to another agent."
        elif priority_escalation:
            supersede_reason = "Worker superseded to prioritize higher-priority review work."
            console_reason = " for priority escalation"
        if supersede_reason:
            if worker.get("status") == "superseded":
                continue
            changed = supersede_worker(
                config,
                state,
                worker,
                alive=alive,
                reason=supersede_reason,
                console_reason=console_reason,
            ) or changed
            continue
        if (
            not alive
            and worker.get("queue_event_id")
            and worker.get("status") in {"fallback", "manual_pending", "retry_backoff", "stalled", "waiting_approval", "suspended_approval"}
            and not worker_matches_current_assignment(config, worker, task_map)
        ):
            _drop_worker_record(state, run_id)
            finalize_queue_event_record(
                config,
                state,
                worker,
                "completed",
                "Dropped stale worker after task ownership/review assignment moved to another agent.",
            )
            write_activity_log(
                config,
                {
                    "type": "worker_reaped",
                    "provider": worker.get("provider"),
                    "task_id": worker.get("task_id"),
                    "message": "Dropped stale worker after task responsibility moved to another agent.",
                    "worker_run_id": worker.get("run_id"),
                },
            )
            changed = True
            continue
        provider_info = (provider_report or {}).get("providers", {}).get(str(worker.get("provider") or ""), {})
        # Oscillation breaker: if the local CLI worker keeps transient-failing and
        # falling back to file_inbox while the health probe reports the provider
        # "recovered", the reap-drop-then-redispatch below spins forever (burning
        # quota, never completing). Cap the number of times we drop-and-redispatch
        # a given queue event; once capped, keep the file_inbox fallback in place so
        # the task can actually be delivered via the inbox path instead of looping.
        # Key on task_id (stable across redispatches) rather than queue_event_id,
        # which can be regenerated on each redispatch and would defeat the cap.
        _fallback_reap_key = str(worker.get("task_id") or worker.get("queue_event_id") or "")
        _fallback_reap_counts = _FALLBACK_REAP_COUNTS
        _fallback_reap_cap = int(
            (config.get("supervisor", {}) or {}).get("fallback_reap_redispatch_cap", 4)
        )
        _fallback_reap_seen = int(_fallback_reap_counts.get(_fallback_reap_key, 0)) if _fallback_reap_key else 0
        _fallback_reap_open = (
            not alive
            and worker.get("queue_event_id")
            and worker.get("status") == "manual_pending"
            and worker.get("mode") == "file_inbox"
            and worker_matches_current_assignment(config, worker, task_map)
            and task_status in redispatch_statuses
        )
        if _fallback_reap_open and before_refresh:
            continue
        _fallback_reap_eligible = (
            _fallback_reap_open
            and provider_info.get("auth_ready")
            and provider_info.get("local_cli_worker_supported")
        )
        if _fallback_reap_eligible and _fallback_reap_seen < _fallback_reap_cap:
            # This frees the lane for other cards. The payload stays valid: it may have
            # been read already, and nothing can take that back. So this card is not
            # dispatched again until the delivery's own outcome is on the board.
            message = (
                "Released the lane of an inbox fallback after provider auth recovered; the card is dispatched again "
                f"once ORCH_RUN_ID={worker.get('run_id')} has recorded an outcome."
            )
            if _fallback_reap_key:
                _fallback_reap_counts[_fallback_reap_key] = _fallback_reap_seen + 1
            _drop_worker_record(state, run_id)
            finalize_queue_event_record(
                config,
                state,
                worker,
                "completed",
                message,
            )
            write_activity_log(
                config,
                {
                    "type": "worker_reaped",
                    "provider": worker.get("provider"),
                    "task_id": worker.get("task_id"),
                    "message": message,
                    "worker_run_id": worker.get("run_id"),
                },
            )
            changed = True
            continue
        if _fallback_reap_eligible:
            # Capped: stop dropping the fallback. Let the file_inbox delivery stand so
            # the task can complete via the inbox path, and stop the redispatch
            # storm. Log once per worker so the condition is visible.
            if not worker.get("fallback_reap_capped_logged"):
                worker["fallback_reap_capped_logged"] = True
                write_activity_log(
                    config,
                    {
                        "type": "worker_reaped",
                        "provider": worker.get("provider"),
                        "task_id": worker.get("task_id"),
                        "message": (
                            f"Fallback reap/redispatch oscillation capped at {_fallback_reap_cap}; "
                            "keeping file_inbox delivery to break the loop."
                        ),
                        "worker_run_id": worker.get("run_id"),
                    },
                )
            continue
        pending = _approvals_of_run(approvals["pending"], worker)
        resolved = _approvals_of_run(approvals["history"], worker)
        stop_processing, approval_changed = handle_worker_approval_state(
            config,
            state,
            provider_report,
            worker,
            pending=pending,
            resolved=resolved,
            alive=alive,
            resume=False,
        )
        changed = approval_changed or changed
        if stop_processing:
            continue

        if alive:
            live_failure_signal = detect_worker_failure_signal(worker)
            if live_failure_signal:
                # One that has reported its end, maybe since the poll began, is only on its way out.
                board = _load_dispatch_board(config)
                if board is None or _reported_end(
                    worker, task_index_from_status(config, board).get(worker.get("task_id"))
                ):
                    live_failure_signal = None
            if live_failure_signal:
                handled, failure_changed = handle_worker_failure_signal(
                    config,
                    state,
                    provider_report,
                    worker,
                    live_failure_signal,
                    current_mode=current_mode,
                    live=True,
                    before_refresh=before_refresh,
                )
                changed = failure_changed or changed
                if handled:
                    continue
            if worker.get("status") == "stalled" and (last_event_advanced or process_activity_advanced):
                worker["status"] = "running"
                worker["last_event_at"] = worker.get("last_event_at") or utc_now()
                write_activity_log(
                    config,
                    {
                        "type": "worker_recovered",
                        "provider": worker.get("provider"),
                        "task_id": worker.get("task_id"),
                        "message": "Worker produced new output or local process activity after being marked stalled; status restored to running.",
                        "worker_run_id": worker["run_id"],
                    },
                )
                console_log(
                    f"worker recovered: task={worker.get('task_id')} provider={worker.get('provider')} run={worker.get('run_id')}",
                    quiet=SUPERVISOR_LOG_QUIET,
                )
                changed = True
                continue
            last_activity = worker_last_activity_at(worker)
            if last_activity:
                last_dt = datetime.fromisoformat(last_activity.replace("Z", "+00:00"))
                stalled_for_seconds = (now - last_dt).total_seconds()
                if (
                    worker.get("status") == "stalled" and stalled_for_seconds >= stall_after * 2
                    and not (before_refresh and _reassignment_due(config, worker, terminal=True))
                ):
                    terminate_worker_pid(worker.get("pid"))
                    if _settle_by_reported_end(config, state, worker):
                        changed = True
                        continue
                    reason = f"Worker remained stalled for {int(stalled_for_seconds)} seconds and was terminated for redispatch."
                    finalize_terminal_worker_outcome(config, state, worker, reason, provider_report=provider_report)
                    console_log(
                        f"worker terminated after extended stall: task={worker.get('task_id')} provider={worker.get('provider')} run={worker.get('run_id')}",
                        quiet=SUPERVISOR_LOG_QUIET,
                    )
                    changed = True
                    continue
                if (now - last_dt).total_seconds() >= stall_after and worker.get("status") != "stalled":
                    worker["status"] = "stalled"
                    write_activity_log(
                        config,
                        {
                            "type": "worker_stalled",
                            "provider": worker.get("provider"),
                            "task_id": worker.get("task_id"),
                            "message": f"Worker appears stalled after {int(stall_after)} seconds.",
                            "worker_run_id": worker["run_id"],
                        },
                    )
                    changed = True
            continue

        if worker.get("status") in {"retry_backoff", "fallback"}:
            continue

        failure_signal = detect_worker_failure_signal(worker)
        if failure_signal and worker.get("status") != "failed":
            handled, failure_changed = handle_worker_failure_signal(
                config,
                state,
                provider_report,
                worker,
                failure_signal,
                current_mode=current_mode,
                live=False,
                before_refresh=before_refresh,
            )
            changed = failure_changed or changed
            if handled:
                continue

        changed = finalize_exited_worker(
            config,
            state,
            worker,
            current_mode=current_mode,
            task_status=cached_status if task_status in expected_completion_statuses else task_status,
            expected_completion_statuses=expected_completion_statuses,
            now=now,
            fresh_tasks=task_map,
            provider_report=provider_report,
            before_refresh=before_refresh,
        ) or changed
    _mark_given_up(unseen, task_map)

    def put_on_file() -> None:
        if (
            isinstance(config, dict)
            and (config.get("paths") or {}).get("state_file")
            and config_path(config, "state_file").exists()
        ):
            with _board_transaction(config):
                if save is not None:
                    save()
                else:
                    save_runtime_state(config, state)

    if changed:
        put_on_file()
    if resume_approved and resume_approved_workers(config, state, provider_report):
        changed = True
        put_on_file()
    return changed


def reconcile_queue_records(config: dict[str, Any], state: dict[str, Any]) -> bool:
    changed = False
    queue_events = state.get("queue", {}).get("events", {})
    if not queue_events:
        return False
    active_statuses = {str(value) for value in ready_dispatch_settings(config).get("active_worker_statuses", [])}
    for event_id, record in queue_events.items():
        workers = [worker for worker in state.get("workers", {}).values() if worker.get("queue_event_id") == event_id]
        if not workers:
            continue
        if any(worker.get("status") in active_statuses for worker in workers):
            continue
        latest = max(reversed(workers), key=worker_event_time)
        next_status = "failed" if any(worker.get("status") == "failed" for worker in workers) else "completed"
        if record.get("status") != next_status:
            record["status"] = next_status
            record["processed_at"] = latest.get("last_event_at") or utc_now()
            if next_status == "failed" and latest.get("last_error"):
                record["error"] = latest.get("last_error")
            changed = True
    return changed



def worker_in_dispatch_cooldown(
    worker: dict[str, Any],
    cooldown_seconds: int,
    *,
    now: datetime | None = None,
) -> bool:
    """Return True if the worker is within the dispatch cooldown window.

    Cooldown only protects *running* workers — stalled / fallback / etc.
    workers must remain recoverable via the normal supersede paths.

    Returns False when:
      - cooldown_seconds <= 0 (feature disabled)
      - worker.status is not "running"
      - run_id has no parseable timestamp (synthetic fixtures, legacy records)
      - dispatched_at is older than cooldown_seconds
    """
    if cooldown_seconds <= 0:
        return False
    if worker.get("status") != "running":
        return False
    dispatched_at = parse_worker_dispatched_at(worker.get("run_id"))
    if dispatched_at is None:
        return False
    if now is None:
        now = datetime.now(timezone.utc)
    return (now - dispatched_at).total_seconds() < cooldown_seconds


def outstanding_delivery_indexes(config: dict[str, Any], state: dict[str, Any]) -> tuple[set[str], set[tuple[str, str]], set[str]]:
    agents: set[str] = set()
    task_agents: set[tuple[str, str]] = set()
    event_keys: set[str] = set()
    queue_records = state.get("queue", {}).get("events", {})
    active_statuses = {str(value) for value in ready_dispatch_settings(config).get("active_worker_statuses", [])}
    active_event_ids = active_worker_queue_event_ids(state, active_statuses)
    for event in load_event_queue(config):
        event_id = str(event.get("event_id") or "")
        if not event_id:
            continue
        if event_id in active_event_ids:
            continue
        record = queue_records.get(event_id, {})
        if record.get("status") in {"completed", "failed"}:
            continue
        event_key = str(event.get("event_key") or "")
        if event_key:
            event_keys.add(event_key)
        agent_id = str(event.get("target_agent") or "")
        task_id = str(event.get("task_id") or "")
        if agent_id:
            agents.add(agent_id)
        if task_id and agent_id:
            task_agents.add((task_id, agent_id))
    return agents, task_agents, event_keys


def outstanding_delivery_agent_counts(config: dict[str, Any], state: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    queue_records = state.get("queue", {}).get("events", {})
    active_statuses = {str(value) for value in ready_dispatch_settings(config).get("active_worker_statuses", [])}
    active_event_ids = active_worker_queue_event_ids(state, active_statuses)
    for event in load_event_queue(config):
        event_id = str(event.get("event_id") or "")
        if not event_id:
            continue
        if event_id in active_event_ids:
            continue
        record = queue_records.get(event_id, {})
        if record.get("status") in {"completed", "failed"}:
            continue
        agent_id = str(event.get("target_agent") or "")
        if agent_id:
            counts[agent_id] = counts.get(agent_id, 0) + 1
    return counts


def finalize_queue_event_record(config: dict[str, Any], state: dict[str, Any], worker: dict[str, Any], status: str, error: str | None = None) -> None:
    queue_event_id = worker.get("queue_event_id")
    if not queue_event_id:
        return
    active_statuses = {str(value) for value in ready_dispatch_settings(config).get("active_worker_statuses", [])}
    for item in state.get("workers", {}).values():
        if item.get("run_id") == worker.get("run_id"):
            continue
        if item.get("queue_event_id") == queue_event_id and item.get("status") in active_statuses:
            return
    record = queue_status(state, queue_event_id)
    record["status"] = status
    record["processed_at"] = utc_now()
    if error:
        record["error"] = error
    else:
        record.pop("error", None)



def prune_event_queue(config: dict[str, Any], state: dict[str, Any]) -> bool:
    task_map = task_index_from_status(config, load_status(config))
    active_statuses = {str(value) for value in ready_dispatch_settings(config).get("active_worker_statuses", [])}
    redispatch_statuses = redispatch_candidate_statuses(config)
    queue_events = state.setdefault("queue", {}).setdefault("events", {})
    referenced_event_ids = outstanding_queue_event_references(state)

    def prune_loaded_queue(
        events: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], bool]:
        if not events:
            return events, False
        kept: list[dict[str, Any]] = []
        kept_ids: set[str] = set()
        changed = False

        for event in events:
            event_id = event.get("event_id")
            if not event_id:
                changed = True
                continue

            record = queue_events.get(event_id, {})
            related_workers = [
                worker
                for worker in state.get("workers", {}).values()
                if worker.get("queue_event_id") == event_id
            ]
            has_active_worker = any(
                worker.get("status") in active_statuses
                for worker in related_workers
            )
            # "Still needed" is not the same as "a worker is still running".
            still_needed = has_active_worker or event_id in referenced_event_ids
            skip_message = stale_dispatch_skip_message(config, event, task_map)

            if skip_message and not still_needed:
                completed = queue_status(state, event_id)
                completed["status"] = "completed"
                completed["processed_at"] = completed.get("processed_at") or utc_now()
                completed["skip_reason"] = "stale_dispatch_event"
                changed = True
                continue

            if not related_workers and record.get("status") in {
                "started",
                "manual_pending",
                "retry_backoff",
                "stalled",
            }:
                record["status"] = "queued"
                record.pop("processed_at", None)
                record.pop("error", None)
                changed = True
                kept.append(event)
                kept_ids.add(event_id)
                continue

            current_task = task_map.get(str(event.get("task_id") or ""))
            current_status = (
                str(current_task.get("status") or "").lower()
                if current_task
                else ""
            )

            if (
                record.get("status") == "failed"
                and not still_needed
                and current_status in redispatch_statuses
            ):
                changed = True
                continue

            if (
                record.get("status") in {"completed", "failed"}
                and not still_needed
            ):
                changed = True
                continue

            kept.append(event)
            kept_ids.add(event_id)

        if changed:
            state["queue"]["events"] = {
                event_id: record
                for event_id, record in queue_events.items()
                if event_id in kept_ids
            }
        return kept, changed

    return queue_repository(config).update(prune_loaded_queue)


def agent_dispatch_loads(
    config: dict[str, Any],
    state: dict[str, Any],
    active_statuses: set[str],
) -> dict[str, list[int]]:
    loads: dict[str, list[int]] = {}

    for worker in state.get("workers", {}).values():
        if worker.get("status") not in active_statuses:
            continue
        reason = str((worker.get("request_snapshot") or {}).get("reason") or "")
        priority = dispatch_reason_priority(reason)
        if priority is None:
            continue
        agent_name = display_name_for(config, str(worker.get("agent_id") or ""))
        if not agent_name:
            continue
        loads.setdefault(agent_name, []).append(priority)

    queue_records = state.get("queue", {}).get("events", {})
    active_event_ids = active_worker_queue_event_ids(state, active_statuses)
    for event in load_event_queue(config):
        event_id = str(event.get("event_id") or "")
        if not event_id:
            continue
        if event_id in active_event_ids:
            continue
        record = queue_records.get(event_id, {})
        if record.get("status") in {"completed", "failed"}:
            continue
        reason = str(event.get("reason") or "")
        priority = dispatch_reason_priority(reason)
        if priority is None:
            continue
        agent_name = str(event.get("target_display_name") or display_name_for(config, str(event.get("target_agent") or "")))
        if not agent_name:
            continue
        loads.setdefault(agent_name, []).append(priority)

    return loads


def _ready_dispatch_must_wait(
    state: dict[str, Any],
    task_id: str,
    task: dict[str, Any],
    task_map: dict[str, dict[str, Any]],
    agent_name: str,
    busy_task_ids: set[str] | None = None,
) -> bool:
    """Share the timer across preemption, enqueue and delivery. At delivery
    original_task_available checks ownership without counting this event itself.
    """
    if busy_task_ids and task_id in busy_task_ids and (
            task.get("status") == "acceptance" or is_failed_evidence_request(task.get("acceptance_review_request"))):
        return True
    # Only hash tasks with an unexpired wait. New evidence can end it early.
    return redispatch_is_deferred(
        state.get("workers", {}), task_id, agent_name,
        current_fingerprint=lambda: material_task_fingerprint(task, task_map),
    )


def higher_priority_ready_task_exists(
    config: dict[str, Any],
    worker: dict[str, Any],
    task_map: dict[str, dict[str, Any]],
    *,
    state: dict[str, Any] | None = None,
    active_statuses: set[str] | None = None,
) -> bool:
    current_priority = dispatch_reason_priority((worker.get("request_snapshot") or {}).get("reason"))
    if current_priority is None:
        return False

    agent_id = normalize_agent_id(str(worker.get("agent_id") or worker.get("provider") or ""))
    agent_name = display_name_for(config, agent_id)
    current_task_id = str(worker.get("task_id") or "")
    settings = ready_dispatch_settings(config)
    policy = ReadyDispatchPolicy.from_config(config)
    active_task_agents: set[tuple[str, str]] = set()
    pending_task_agents: set[tuple[str, str]] = set()
    if state is not None:
        normalized_active_statuses = active_statuses or {
            str(value) for value in settings.get("active_worker_statuses", [])
        }
        active_agent_counts = active_worker_agent_counts(state, normalized_active_statuses)
        try:
            pending_agent_counts = outstanding_delivery_agent_counts(config, state)
            _pending_agents, pending_task_agents, _pending_event_keys = outstanding_delivery_indexes(config, state)
        except (KeyError, OSError):
            pending_agent_counts = {}
            pending_task_agents = set()
        lane_capacity = max_tasks_per_agent_for_lane(settings, agent_id)
        lane_load = active_agent_counts.get(agent_id, 0) + pending_agent_counts.get(agent_id, 0)
        if lane_load < lane_capacity:
            return False
        _active_agents, active_task_agents = active_worker_indexes(state, normalized_active_statuses)
        busy_task_ids = {task_id for task_id, _ in active_task_agents | pending_task_agents}

    for task_id, task in task_map.items():
        if task_id == current_task_id:
            continue
        if is_failed_evidence_request(task.get("acceptance_review_request")):
            # Evidence waits for normal capacity. Never evict an active worker.
            continue
        if (task_id, agent_id) in active_task_agents or (task_id, agent_id) in pending_task_agents:
            continue
        decision = _ready_dispatch_target(task, task_map, policy)
        if decision is None or decision.target_agent != agent_name:
            continue
        candidate_priority = dispatch_reason_priority(decision.reason.value)
        candidate_reason = decision.reason.value
        if candidate_priority is None or candidate_priority >= current_priority:
            continue
        if not task_is_dispatch_eligible_for_agent(task, agent_name):
            continue
        if state is not None:
            if _ready_dispatch_must_wait(state, task_id, task, task_map, agent_name, busy_task_ids):
                continue
            if task_waiting_on_chair_reassignment(state, task, reason=candidate_reason, target_agent=agent_name):
                continue
        return True

    return False


def worker_matches_current_assignment(
    config: dict[str, Any],
    worker: dict[str, Any],
    task_map: dict[str, dict[str, Any]],
) -> bool:
    task_id = str(worker.get("task_id") or "")
    task = task_map.get(task_id)
    if not task:
        return False
    agent_name = display_name_for(config, _worker_seat(worker))
    request = task.get("acceptance_review_request")
    snapshot = worker.get("request_snapshot") or {}
    given_task = (snapshot.get("metadata") or {}).get("task") or {}
    if not same_engineering_assignment(task, given_task):
        return False
    if "engineering_continuation" in task and snapshot.get("reason") != DomainDispatchReason.OWNED_IN_PROGRESS.value:
        return False
    queued = given_task.get("acceptance_review_request")
    if is_failed_evidence_request(queued):
        if _failed_review_receipt_matches(worker, task):
            return True
        if request != queued:
            return False
    elif is_failed_evidence_request(request) and worker.get("status") == "running":
        # Let the in-flight attempt exit and commit its own outcome. No new
        # delivery may overlap it, including a retry of this old request.
        return agent_name in (task.get("owner"), task.get("reviewer"))
    decision = resolve_domain_dispatch_target(task, task_map, ReadyDispatchPolicy.from_config(config))
    if decision is None or normalize_agent_id(decision.target_agent) not in _worker_seat_ids(config, worker):
        return False
    # The same seat can hold the other role after a reassignment; that is another dispatch.
    given = task_role_for_dispatch_reason((worker.get("request_snapshot") or {}).get("reason"))
    return given is None or given == task_role_for_dispatch_reason(decision.reason.value)


# Staleness is only defined for task-bound dispatch events: the check asks
# whether a task's current dispatch decision still matches the one that was
# queued. Coordination events (chair review, and anything else enqueued with
# task_id=None) have no such decision, so they must never be judged here —
# current_dispatch_event_key would return None for every one of them and mark
# them stale forever. Derive the set from the domain enum rather than repeating
# the literals: the hand-maintained set this replaces had already silently lost
# acceptance_ready_dispatch, and when it was dropped entirely every chair review
# event became "stale" and the control plane spun on chair_review_lost_queue_event.
TASK_DISPATCH_REASONS = frozenset(reason.value for reason in DomainDispatchReason)


def orphaned_queue_event_skip_message(
    event: dict[str, Any],
    task_map: dict[str, dict[str, Any]],
) -> str | None:
    """Retire a queued event whose task the board does not have.

    The staleness rules below only run for reasons in TASK_DISPATCH_REASONS,
    so an event queued by any other path -- a planning baton dispatch, for
    instance -- had no expiry at all. `reconcile_queue_records` does not reach
    it either: that one starts from the event's workers, and an event that
    never admitted a worker has none.

    `evt-20260913T145733Z-0f405329` was one. A planning-round dispatch to the
    Copilot lane, naming task `PLANNING-PHASE1-COPILOT`, which is a worker-run
    label rather than a board task. Its lane had no capacity, so it was
    deferred with `waiting_capacity` and re-queued on every tick, and it was
    still being retried four days later, long after that planning round ended
    and the supervisor had moved to execution mode.

    The grace period is the same concession made for dispatch pauses: an event
    is queued before the board file is rewritten, so a genuinely new task can
    be missing for a tick.
    """
    task_id = str(event.get("task_id") or "").strip()
    if not task_id or task_id in task_map:
        return None
    created_at = parse_runtime_timestamp(str(event.get("created_at") or ""))
    if created_at is None:
        return None
    age = (datetime.now(timezone.utc) - created_at).total_seconds()
    if age < ORPHANED_RECORD_GRACE_SECONDS:
        return None
    return (
        f"Skipped stale queued event for {task_id}: the board has no such task, "
        f"and the event has been waiting since {event.get('created_at')}."
    )


def stale_dispatch_skip_message(config: dict[str, Any], event: dict[str, Any], task_map: dict[str, dict[str, Any]]) -> str | None:
    reason = str(event.get("reason") or "")
    task_id = str(event.get("task_id") or "").strip()
    live_task = task_map.get(task_id) if task_id else None
    metadata = event.get("metadata")
    queued = metadata.get("task") if isinstance(metadata, dict) else None
    if queued is None:
        queued = event.get("task")
    watched = _legacy_task_wakeup(reason)
    misnamed = misnamed_card(
        event.get("task_id"), queued, metadata.get("handoff") if isinstance(metadata, dict) else None,
        required=watched or reason in TASK_DISPATCH_REASONS,
    )
    if misnamed:
        return f"Skipped queued wake event for {event.get('target_agent')} ({reason}): {misnamed}."
    if live_task is not None and str(live_task.get("status") or "").strip().lower() in CLOSED_TASK_STATUSES:
        return f"Skipped stale queued wake event for {task_id}: task is closed ({live_task.get('status')})."
    if reason not in TASK_DISPATCH_REASONS:
        if watched or wakeup_needs_seat(reason, metadata, live_task):
            if live_task is None and task_map:
                return f"Skipped stale queued wake event for {task_id}: task no longer exists on board."
            if live_task is not None and _legacy_wakeup_held(live_task, queued):
                return "A blocked task or evidence review cannot dispatch via a watcher event."
            if _legacy_wakeup_misrouted(config, reason, event.get("target_agent"), live_task):
                return f"Skipped stale queued wake event for {task_id}: its seat is no longer {event.get('target_agent')}."
            if live_task is not None and not isinstance(queued, Mapping):
                return f"Skipped stale queued wake event for {task_id}: missing or unrecognized task snapshot."
            if live_task is not None and wakeup_decision(
                config, event.get("target_agent"), live_task, task_map
            )[0] is None:
                return f"Skipped stale queued wake event for {task_id}: {event.get('target_agent')} may not work on it now."
        if live_task is not None and not _wakeup_without_scopes(reason, queued) and _write_scope_drifted(queued, live_task):
            return f"Skipped stale queued wake event for {task_id}: write_scopes changed after the wake-up was queued."
        if task_id and live_task is not None:
            is_ro = (
                (isinstance(metadata, Mapping) and (
                    in_control_mode(metadata) and not claims_write_scopes(queued)
                    or str(metadata.get("dispatch_role") or "").strip().lower() == "reviewer"
                    or metadata.get("dispatch_access") == "evidence_only"
                ))
                or live_task.get("mutates_canonical") is False
            )
            if not is_ro and isinstance(live_task.get("write_scopes"), list) and live_task["write_scopes"]:
                try:
                    if find_write_scope_conflicts({"tasks": list(task_map.values())}, task_id, live_task["write_scopes"]):
                        return f"Skipped stale queued wake event for {task_id}: write_scopes conflict with another open task."
                except SystemExit:
                    return f"Skipped stale queued wake event for {task_id}: invalid write_scopes."
        return orphaned_queue_event_skip_message(event, task_map)

    expected_key = current_dispatch_event_key(config, event, task_map)
    task_id = str(event.get("task_id") or "unknown task")
    if expected_key is None:
        return f"Skipped stale queued wake event for {task_id}: task is no longer eligible for {reason}."

    queued_key = str(event.get("event_key") or "")
    if queued_key and queued_key != expected_key:
        return f"Skipped stale queued wake event for {task_id}: task state changed after the wake-up was queued."

    return None


def chair_review_output_paths(config: dict[str, Any], agent_name: str) -> tuple[Path, Path]:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    slug = normalize_agent_id(agent_name) or "chair"
    review_dir = chair_review_dir(config)
    return review_dir / f"{stamp}-{slug}.md", review_dir / f"{stamp}-{slug}.json"


def dependency_ready_blocked_task_records(
    config: dict[str, Any],
    status: dict[str, Any] | None,
    *,
    limit: int | None = 8,
    include_held: bool = False,
) -> list[dict[str, Any]]:
    if not isinstance(status, dict):
        return []
    settings = ready_dispatch_settings(config)
    dependency_done_statuses = {str(value).lower() for value in settings.get("dependency_done_statuses", ["done"])}
    task_map = task_index_from_status(config, status)
    records: list[dict[str, Any]] = []
    for task in status.get("tasks", []) or []:
        if not isinstance(task, dict):
            continue
        task_id = str(task.get("id") or "").strip()
        if not task_id or str(task.get("status") or "").lower() != "blocked":
            continue
        if not dependencies_satisfied(task, task_map, dependency_done_statuses):
            continue
        action, helper_task_id = blocked_task_triage_action(status, task)
        if action == "wait_for_unblock_task" or (action == "wait_for_parent_resolution" and not include_held):
            continue
        records.append(
            {
                "task_id": task_id,
                "task": task,
                "owner": str(task.get("owner") or "").strip(),
                "reviewer": str(task.get("reviewer") or "").strip(),
                "kind": blocked_task_triage_kind(task),
                "action": action,
                "helper_task_id": helper_task_id,
                "next": brief_reason_text(task.get("next"), max_length=220),
                "candidate_ci_recovery": candidate_ci_recovery_context(status, task),
                "merged_acceptance_resume": merged_acceptance_resume_context(status, task),
            }
        )
    records.sort(key=lambda item: (
        item["action"] == "wait_for_parent_resolution",
        task_phase_priority(item["task"], task_map, dependency_done_statuses),
    ))
    return records[:limit]


def candidate_ci_recovery_context(status: dict[str, Any], task: dict[str, Any]) -> dict[str, Any] | None:
    """Structural eligibility for the explicit Chair CI-recovery resume.

    Only exposes the option; the Chair decides whether CI is the sole
    remaining blocker, and the Supervisor re-verifies GitHub at apply time.
    """
    if task.get("external_gate") or blocked_task_holds_delivery(task):
        return None
    identity = candidate_ci_recovery_identity(task)
    if identity is None:
        return None
    fingerprint, open_count = open_blocker_fingerprint(status.get("blockers"), str(task.get("id") or ""))
    # Narrow variant: exactly one open blocker. With 0 or 2+ the task has no
    # explicit CI-recovery route (blockers carry no typed kind to pick from).
    if open_count != 1:
        return None
    return {**identity, "blocker_fingerprint": fingerprint, "open_blockers": open_count}


def has_explicit_candidate_ci_resume(payload: dict[str, Any], record: dict[str, Any]) -> bool:
    """The Chair chose the explicit CI-recovery route for this task.

    Presence of the decision, not proof it is still valid: a stale decision
    (blocker set, generation, PR or dependencies changed since the Chair
    snapshot) is rejected at apply time and the task simply stays blocked.
    It must never fall back to a synthesized or required unblock helper.
    """
    return any(
        isinstance(action, dict)
        and action.get("task_id") == record.get("task_id")
        and action.get("action") == "resume_parent_task"
        and action.get("resume_basis") == CANDIDATE_CI_RECOVERED
        for action in payload.get("task_actions", []) or []
    )


def has_explicit_merged_acceptance_resume(payload: dict[str, Any], record: dict[str, Any]) -> bool:
    """The Chair chose the explicit merged-acceptance route for this task.

    Explicit intent only, like has_explicit_candidate_ci_resume: fresh
    eligibility is not re-checked here. A stale decision (second blocker,
    merge/CI/review drift, evidence already recorded) is rejected by the
    apply-time gateway with no residue and the task stays blocked; it must
    never fall back to a synthesized or required unblock helper.
    """
    return any(
        isinstance(action, dict)
        and action.get("task_id") == record.get("task_id")
        and action.get("action") == "resume_parent_task"
        and action.get("resume_basis") == MERGED_RUNTIME_ACCEPTANCE_READY
        for action in payload.get("task_actions", []) or []
    )


def has_explicit_parent_resume(payload: dict[str, Any], record: dict[str, Any]) -> bool:
    return has_explicit_candidate_ci_resume(payload, record) or has_explicit_merged_acceptance_resume(payload, record)


CHAIR_BLOCKED_TASK_WINDOW = 8
# Bounded admission past the window: at most this many recovery-ready records
# are appended per review. Any Chair action on one (resume, or a helper) takes
# it out of the dependency-ready set, so the next ones rotate in.
CHAIR_CI_RECOVERY_RESERVE = 2


def candidate_ci_recovery_ready(record: dict[str, Any]) -> bool:
    """Structurally explicit-positive: eligible recovery context (identity,
    retained handoff, exactly one open blocker) whose board CI evidence allows
    review of that exact candidate: a passing full check, or a passing quick
    check with the full check still to come. No free text is inspected."""
    recovery = record.get("candidate_ci_recovery")
    task = record.get("task") or {}
    return (
        isinstance(recovery, dict)
        and (
            task.get("ci_status") == "success"
            or (task.get("ci_status") == "queued" and task.get("quick_check_status") == "success")
        )
        and task.get("ci_sha") == recovery["candidate_sha"]
    )


# Exact protocol token a Chair/operator writes to request the explicit route.
# It only orders admission into the bounded reserve; eligibility and any
# resume still come from the structural R1-R4 checks, never from this text.
CANDIDATE_CI_RECOVERY_REQUEST_PATTERN = re.compile(r"(?<![\w-])resume_basis\s*=\s*candidate_ci_recovered(?![\w-])")


def candidate_ci_recovery_requested(record: dict[str, Any]) -> bool:
    task = record.get("task") or {}
    return bool(CANDIDATE_CI_RECOVERY_REQUEST_PATTERN.search(str(task.get("next") or "")))


def merged_acceptance_resume_ready(record: dict[str, Any]) -> bool:
    """Structurally explicit-positive: the record carries an eligible
    merged-acceptance context (reviewed, same-SHA green, merged, outstanding
    required keys, no live acceptance request or open helper, a verified blocker
    set, no external gate or release hold). No free text is inspected."""
    return isinstance(record.get("merged_acceptance_resume"), dict)


def chair_blocked_task_selection(
    config: dict[str, Any],
    status: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """The one bounded blocked-task list the Chair prompt, context validation,
    stale mixed-batch check and reassignment synthesis share.

    Every caller gets the same set from the same arguments: no path chooses
    its own held view, so whatever the prompt lists as an explicit route is
    exactly what validation, deferral and synthesis admit. Held records
    (wait_for_parent_resolution) are kept for tracking, sorted after
    actionable ones, and never require or synthesize an action.

    Keeps the held/phase-sorted window unchanged, then appends, in their
    original relative order, at most CHAIR_CI_RECOVERY_RESERVE out-of-window
    records that are ready for an explicit Supervisor resume (candidate CI
    recovery or merged acceptance), so a fixed window cannot starve them while
    the batch stays bounded. Ready CI records that are also explicitly
    requested take the reserve first, so earlier green records that
    legitimately stay blocked cannot hold it forever; the remaining slots
    alternate between CI-ready and merged-ready records so neither route can
    starve the other.

    A merged-ready record is admitted even when an older completed helper
    holds it at wait_for_parent_resolution: the merged gateway never resumes
    through that helper (and refuses an unfinished one), so only the explicit
    merged route is exposed, with the helper history left as it is.
    """
    records = dependency_ready_blocked_task_records(config, status, limit=None, include_held=True)
    window = records[:CHAIR_BLOCKED_TASK_WINDOW]
    beyond = list(enumerate(records))[CHAIR_BLOCKED_TASK_WINDOW:]
    ci_ready = [item for item in beyond if candidate_ci_recovery_ready(item[1])]
    merged_ready = [item for item in beyond if merged_acceptance_resume_ready(item[1])]
    prioritized = [item for item in ci_ready if candidate_ci_recovery_requested(item[1])]
    unrequested = [item for item in ci_ready if not candidate_ci_recovery_requested(item[1])]
    for position in range(max(len(unrequested), len(merged_ready))):
        prioritized += unrequested[position:position + 1] + merged_ready[position:position + 1]
    admitted = sorted(prioritized[:CHAIR_CI_RECOVERY_RESERVE], key=lambda item: item[0])
    return window + [record for _, record in admitted]


# A reasoned deferral must name exactly one task and say why, e.g.
# "HELD-UNBLOCK: needs original human triage; no nested helper permitted".
# The separator is an ASCII or full-width (U+FF1A) colon, as Chairs write in Chinese.
CHAIR_DEFERRAL_ENTRY_PATTERN = re.compile(r"\s*([A-Z][A-Z0-9]+(?:-[A-Z0-9]+)+)\s*[:：]\s*(\S.*?)\s*", re.DOTALL)
CHAIR_DEFERRAL_MIN_REASON_CHARS = 24
# A short milestone label such as "PD-4" (letters plus a one- or two-digit
# number) is not a task id; any other id-shaped token in a reason still names
# another task and disqualifies the deferral.
CHAIR_DEFERRAL_LABEL_PATTERN = re.compile(r"[A-Z]+-\d{1,2}")


def chair_unblock_recursion_guarded(
    config: dict[str, Any] | None,
    task: dict[str, Any],
    task_map: dict[str, dict[str, Any]],
) -> bool:
    """True when create_unblock_task can never materialize for this task: the
    recursion guard escalates a governance artifact (or a deep lineage)
    instead of generating a nested helper."""
    max_depth = int(chair_review_settings(config or {}).get("max_unblock_lineage_depth", 1))
    return is_governance_artifact(task) or governance_lineage_depth(task, task_map) >= max_depth


def chair_reasoned_deferral_task_ids(
    config: dict[str, Any] | None,
    payload: dict[str, Any],
    records: list[dict[str, Any]],
    status: dict[str, Any] | None,
) -> set[str]:
    """Selected blocked records the Chair explicitly and specifically deferred.

    Not a generic missing-action waiver. A blocked_by entry must be exactly
    "TASK-ID: reason" with a specific reason, for a listed record whose
    expected route is create_unblock_task and that has no action of its own,
    and the record must be either
    - a governance artifact the recursion guard would refuse a helper for, or
    - a record whose default helper the creator would refuse because its
      stable ID is already reserved (archived or still on the board), or
    - any other record, but only inside a mixed recovery batch: the same
      payload carries an explicit candidate CI recovery or merged-acceptance
      resume that matches a selected record's current context exactly.
    Such a deferral leaves the record untouched instead of rejecting the
    review or synthesizing a helper. Outside a mixed batch, ordinary records
    keep the existing helper route.
    """
    if not isinstance(status, dict):
        return set()
    task_map = task_index_from_status(config or {}, status)
    action_index = chair_task_action_index(payload)
    recovery_targets = {
        str(record.get("task_id") or "")
        for record in chair_blocked_task_selection(config or {}, status)
        if matching_explicit_parent_resume(payload, record)
    }
    guarded = {
        str(record.get("task_id") or ""): record
        for record in records
        if record.get("action") == "create_unblock_task"
        and str(record.get("task_id") or "") not in action_index
        and str(record.get("task_id") or "") not in recovery_targets
        and (
            recovery_targets
            or chair_unblock_recursion_guarded(config, record.get("task") or {}, task_map)
            or chair_unblock_helper_reserved(
                status, task_map, str(record.get("task_id") or ""), str(record.get("kind") or "")
            )
        )
    }
    return chair_deferral_entry_task_ids(payload) & set(guarded)


def chair_deferral_entry_task_ids(payload: dict[str, Any]) -> set[str]:
    """Task ids named by well-formed "TASK-ID: specific reason" (or full-width "TASK-ID：") blocked_by entries."""
    named: set[str] = set()
    for entry in payload.get("blocked_by") or []:
        match = CHAIR_DEFERRAL_ENTRY_PATTERN.fullmatch(entry) if isinstance(entry, str) else None
        if match is None:
            continue
        reason = match.group(2)
        names_other_task = any(
            not CHAIR_DEFERRAL_LABEL_PATTERN.fullmatch(token) for token in TASK_ID_MENTION_PATTERN.findall(reason)
        )
        if len(reason) < CHAIR_DEFERRAL_MIN_REASON_CHARS or names_other_task:
            continue
        named.add(match.group(1))
    return named


def stale_mixed_recovery_deferrals(
    config: dict[str, Any] | None,
    payload: dict[str, Any],
    status: dict[str, Any] | None,
) -> list[str]:
    """Deferred task ids of a mixed batch whose explicit recovery is stale.

    A mixed batch pairs an explicit candidate_ci_recovered or
    merged_runtime_acceptance_ready resume with reasoned deferrals. If any
    explicit resume no longer matches a selected record's current context
    (new blocker, fingerprint/generation/PR/merge/owner/reviewer/required-key
    drift, dependency not done...), the batch's premise is gone: the whole
    review is refused before any GitHub read or board write, and nothing is
    synthesized for its deferred records. Ordinary batches are unaffected.
    """
    if not isinstance(payload, dict) or not isinstance(status, dict):
        return []
    explicit = {
        str(action.get("task_id") or "")
        for action in payload.get("task_actions", []) or []
        if isinstance(action, dict)
        and action.get("action") == "resume_parent_task"
        and action.get("resume_basis") in {CANDIDATE_CI_RECOVERED, MERGED_RUNTIME_ACCEPTANCE_READY}
    }
    if not explicit:
        return []
    named = chair_deferral_entry_task_ids(payload)
    if not named:
        return []
    selection = chair_blocked_task_selection(config or {}, status)
    matched = {str(record.get("task_id") or "") for record in selection if matching_explicit_parent_resume(payload, record)}
    if explicit <= matched:
        return []
    selected = {str(record.get("task_id") or "") for record in selection}
    return sorted(named & selected)


def matching_candidate_ci_resume(payload: dict[str, Any], record: dict[str, Any]) -> bool:
    """The payload carries an explicit CI recovery for this record that matches
    its current recovery context exactly (apply still re-verifies everything)."""
    recovery = record.get("candidate_ci_recovery")
    if not isinstance(recovery, dict):
        return False
    return any(
        isinstance(action, dict)
        and action.get("task_id") == record.get("task_id")
        and action.get("action") == "resume_parent_task"
        and action.get("resume_basis") == CANDIDATE_CI_RECOVERED
        and all(action.get(key) == recovery[key] for key in
                ("candidate_sha", "candidate_generation", "pr_url", "blocker_fingerprint"))
        for action in payload.get("task_actions", []) or []
    )


def matching_merged_acceptance_resume(payload: dict[str, Any], record: dict[str, Any]) -> bool:
    """The payload carries an explicit merged-acceptance resume for this record
    whose full observed snapshot (the nine observation fields) matches its
    current merged context exactly; the gateway still re-reads under lock."""
    merged = record.get("merged_acceptance_resume")
    if not isinstance(merged, dict):
        return False
    return any(
        isinstance(action, dict)
        and action.get("task_id") == record.get("task_id")
        and action.get("action") == "resume_parent_task"
        and action.get("resume_basis") == MERGED_RUNTIME_ACCEPTANCE_READY
        and action.get("resume_status") == "acceptance"
        and all(key in MERGED_ACCEPTANCE_RESUME_ACTION_KEYS for key in action)
        and merged_acceptance_observation_matches(merged, action)
        for action in payload.get("task_actions", []) or []
    )


def matching_explicit_parent_resume(payload: dict[str, Any], record: dict[str, Any]) -> bool:
    return matching_candidate_ci_resume(payload, record) or matching_merged_acceptance_resume(payload, record)


def reassignment_followup_task_records(
    config: dict[str, Any],
    payload: dict[str, Any],
    status: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(status, dict):
        return []
    mentioned_task_ids: list[str] = []
    seen_task_ids: set[str] = set()
    for entry in [*(payload.get("blocked_by") or []), *(payload.get("recommended_focus") or [])]:
        if not isinstance(entry, str):
            continue
        for task_id in TASK_ID_MENTION_PATTERN.findall(entry):
            if task_id in seen_task_ids:
                continue
            seen_task_ids.add(task_id)
            mentioned_task_ids.append(task_id)
    if not mentioned_task_ids:
        return []
    ready_blocked = {
        str(item.get("task_id") or "").strip(): item
        for item in chair_blocked_task_selection(config, status)
        if str(item.get("task_id") or "").strip()
    }
    return [
        ready_blocked[task_id]
        for task_id in mentioned_task_ids
        if task_id in ready_blocked and str(ready_blocked[task_id].get("action") or "").strip() in {
            "create_unblock_task",
            "resume_parent_task",
        }
    ]


def _chair_review_summary_lines(
    config: dict[str, Any],
    approval_state: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any] | None = None,
    status: dict[str, Any] | None = None,
) -> tuple[list[str], list[str], list[str], list[str], list[str], list[str]]:
    approval_lines: list[str] = []
    for item in pending_approval_items(approval_state)[:6]:
        tool_input = item.get("tool_input") if isinstance(item.get("tool_input"), dict) else {}
        description = tool_input.get("description") or item.get("suggested_rule") or ""
        description_text = f" description={brief_reason_text(description, max_length=120)}" if description else ""
        approval_lines.append(
            f"- {item.get('approval_id')}: task={item.get('task_id') or '-'} tool={item.get('tool_name') or '-'} risk={item.get('risk_class') or '-'}{description_text}"
        )
    if not approval_lines:
        approval_lines.append("- none")

    failure_lines: list[str] = []
    for item in repeated_failure_records(state, status)[:6]:
        failure_lines.append(
            f"- {item.get('task_id')}: role={item.get('role')} agent={item.get('agent')} count={item.get('count')}/{item.get('threshold')} kind={item.get('last_failure_kind')}"
        )
    if not failure_lines:
        failure_lines.append("- none")

    provider_lines: list[str] = []
    report = provider_report if isinstance(provider_report, dict) else {}
    pauses = provider_pause_registry(state)
    for item in active_provider_pause_records(state)[:8]:
        resume = item.get("resume_at")
        resume_text = f" resume_at={resume}" if resume is not None else ""
        # Name every lane the pause takes out. Only the triggering lane used to
        # be reported, so when one account's 401 stopped both codex and codex2
        # the chair never learned codex was affected and kept routing work to it.
        entry = pauses.get(str(item.get("pause_scope") or ""))
        covered = lanes_covered_by_pause(config, report, entry) if isinstance(entry, dict) else []
        affects_text = f" affects={','.join(covered)}" if covered else ""
        provider_lines.append(
            f"- {item.get('agent_id')}: kind={item.get('kind')} paused_at={item.get('paused_at') or '-'}{resume_text}{affects_text} reason={brief_reason_text(item.get('reason'), max_length=180)}"
        )
    if not provider_lines:
        provider_lines.append("- none")

    dispatchable_provider_lines: list[str] = []
    for agent_id, agent in (config.get("agents", {}) or {}).items():
        display_name = task_agent_display_name(config, status, agent_id)
        normalized = normalize_agent_id(agent_id)
        if not display_name or display_name_is_legacy_alias(display_name):
            continue
        # Ask the dispatcher's own question. Anything else here is a second
        # opinion the chair cannot act on: this list is what it picks lanes from.
        if is_agent_dispatch_paused(config, state, normalized, provider_report=report):
            continue
        provider_info = provider_info_for_agent(config, report, normalized)
        adapter_info = (report.get("agent_adapters", {}) or {}).get(normalized, {})
        if provider_info.get("auth_ready") is False:
            continue
        if not agent_supports_auto_delivery(config, provider_report, agent_id):
            continue
        details = ["not_paused=true"]
        if provider_info.get("auth_ready") is not None:
            details.append(f"auth_ready={provider_info.get('auth_ready')}")
        supported = provider_info.get("local_cli_worker_supported")
        if supported is None:
            supported = adapter_info.get("can_auto_deliver")
        if supported is not None:
            details.append(f"auto_dispatch={supported}")
        model = provider_info.get("selected_model")
        if model:
            details.append(f"model={model}")
        dispatchable_provider_lines.append(f"- {normalized} ({display_name}): " + " ".join(details))
    if not dispatchable_provider_lines:
        dispatchable_provider_lines.append("- none")

    dispatch_pause_lines: list[str] = []
    for item in actionable_dispatch_pause_records(state, status):
        blocked_until = item.get("blocked_until") or "-"
        dispatch_pause_lines.append(
            f"- task={item.get('task_id')} provider={item.get('provider') or '-'} kind={item.get('failure_kind') or '-'} paused_at={item.get('paused_at') or '-'} blocked_until={blocked_until} summary={brief_reason_text(item.get('summary'), max_length=180)}"
        )
    if not dispatch_pause_lines:
        dispatch_pause_lines.append("- none")

    blocked_task_lines: list[str] = []
    for item in chair_blocked_task_selection(config, status):
        action_label = str(item.get("action") or "-")
        helper_label = str(item.get("helper_task_id") or "-")
        recovery = item.get("candidate_ci_recovery")
        recovery_label = (
            f" ci_recovery=eligible candidate_sha={recovery['candidate_sha']} candidate_generation={recovery['candidate_generation']} pr_url={recovery['pr_url']}"
            f" ci={item['task'].get('ci_status') or '-'} blocker_fingerprint={recovery['blocker_fingerprint']} open_blockers={recovery['open_blockers']}"
            if isinstance(recovery, dict) else ""
        )
        merged = item.get("merged_acceptance_resume")
        merged_acceptance_label = (
            f" merged_acceptance=eligible candidate_sha={merged['identity']['candidate_sha']}"
            f" candidate_generation={merged['identity']['candidate_generation']} merge_sha={merged['identity']['merge_sha']}"
            f" candidate_branch={merged['identity']['candidate_branch']} owner={merged['identity']['owner']}"
            f" reviewer={merged['identity']['reviewer']}"
            f" required_acceptance={'|'.join(merged['identity']['required_acceptance'])}"
            f" depends_on={'|'.join(merged['depends_on']) or '-'}"
            f" blocker_fingerprint={merged['blocker_fingerprint']} open_blockers={merged['open_blockers']}"
            if isinstance(merged, dict) else ""
        )
        blocked_task_lines.append(
            f"- {item.get('task_id')}: kind={item.get('kind')} action={action_label} helper={helper_label} owner={item.get('owner') or '-'} reviewer={item.get('reviewer') or '-'}{recovery_label}{merged_acceptance_label} next={item.get('next') or '-'}"
        )
    if not blocked_task_lines:
        blocked_task_lines.append("- none")

    return approval_lines, failure_lines, provider_lines, dispatchable_provider_lines, dispatch_pause_lines, blocked_task_lines


def build_chair_review_message(
    config: dict[str, Any],
    *,
    reason: str,
    markdown_path: Path,
    json_path: Path,
    approval_state: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any] | None = None,
    status: dict[str, Any] | None = None,
) -> str:
    (
        approval_lines,
        failure_lines,
        provider_lines,
        dispatchable_provider_lines,
        dispatch_pause_lines,
        blocked_task_lines,
    ) = _chair_review_summary_lines(
        config,
        approval_state,
        state,
        provider_report=provider_report,
        status=status,
    )
    machine_truth_lines: list[str] = []
    for label, key in (
        ("ai-status", "status_file"),
        ("runtime state", "state_file"),
        ("approval queue", "approval_queue"),
    ):
        try:
            path = config_path(config, key)
        except KeyError:
            continue
        if key == "state_file":
            # Point the chair at the bounded chair-scoped digest, not the full
            # state.json — the latter exceeds the 256 KB worker Read cap under
            # concurrent dispatch (fat per-worker request_snapshot/command/metadata
            # + seen_event_keys). See runtime_state.build_state_digest /
            # feedback_ai_status_handoff_bloat.
            path = path.parent / "state-digest.json"
            machine_truth_lines.append(
                f"- {label} (chair-scoped digest of state.json; tasks live in ai-status): `{path.resolve()}`"
            )
            continue
        machine_truth_lines.append(f"- {label}: `{path.resolve()}`")
    if not machine_truth_lines:
        machine_truth_lines.append("- configured machine-truth paths are unavailable in this test/config context")
    return (
        "你是本輪 chairman，角色是 operational reviewer，不是主線實作者。\n\n"
        "請閱讀 canonical machine truth；若本次 cwd 是 isolated worktree，不要讀 worktree 內的 stale state copy。\n"
        + "\n".join(machine_truth_lines)
        + "\n\n然後只做 operational 決策，不要改主線產品實作。\n\n"
        f"Chair review reason: `{reason}`\n\n"
        "你必須輸出兩個檔案：\n"
        f"- Markdown report: `{markdown_path.resolve()}`\n"
        f"- JSON decision: `{json_path.resolve()}`\n\n"
        "可直接參考 repo 內範本：\n"
        f"- Markdown template: `{CHAIRMAN_REPORT_TEMPLATE_PATH.resolve()}`\n"
        f"- JSON template: `{CHAIRMAN_JSON_TEMPLATE_PATH.resolve()}`\n\n"
        "JSON 必須完整符合以下 schema：\n"
        "{\n"
        '  "version": 1,\n'
        '  "decision": "operational_review",\n'
        '  "approval_ttl_minutes": 45,\n'
        '  "reason": "why",\n'
        '  "blocked_by": [],\n'
        '  "approval_actions": [],\n'
        '  "reassignment_actions": [\n'
        '    {"task_id": "TASK-ID", "role": "owner", "from": "OldAgent", "to": "NewAgent", "reason": "why"}\n'
        "  ],\n"
        '  "task_actions": [\n'
        '    {"task_id": "TASK-ID", "action": "dispatch_now", "reason": "why now"},\n'
        '    {"task_id": "BLOCKED-TASK-ID", "action": "create_unblock_task", "unblock_kind": "history_repair", "target_agent": "Codex", "reviewer": "Codex2", "reason": "why this repair route"},\n'
        '    {"task_id": "BLOCKED-PARENT-ID", "action": "resume_parent_task", "resume_status": "todo", "reason": "existing unblock child is done; owner can resume execution"}\n'
        "  ],\n"
        '  "provider_actions": [\n'
        '    {"agent": "AgentName", "action": "pause", "kind": "auth", "reason": "why"}\n'
        '  ],\n'
        '  "recommended_focus": []\n'
        "}\n\n"
        "硬規則：\n"
        "- `approval_ttl_minutes` 必須是整數。\n"
        "- reassignment_actions 必須使用 `role` 與 `reason`；不要用 `field` / `rationale`。\n"
        "- reviewer 改派只允許 `todo` / `in_progress` / `review` 狀態，用來維持 owner/reviewer 分離或處理 review 交接。\n"
        "- owner 改派只允許 `backlog` / `todo` / `in_progress`；改派會重開成 `todo` 重新派工。\n"
        "- `task_actions` 目前只允許 `dispatch_now` / `create_unblock_task` / `resume_parent_task`；不能繞過 dependency gate 或 commit gate。\n"
        "- `dispatch_now` 只能對 machine truth 已符合派工條件的非 blocked 任務觸發。\n"
        "- `create_unblock_task` 只能用在下方 Dependency-ready blocked tasks；它會建立 task-scoped unblock child task，不會直接把 parent 從 blocked 改成 todo/done。\n"
        "- `resume_parent_task` 一般只能用在已經有 completed unblock child 的 blocked parent；它會把 parent 轉回可派工狀態，讓 owner 繼續主線執行。\n"
        "- 唯一例外：摘要標示 `ci_recovery=eligible` 的 blocked task（僅限剛好一個 open blocker），若你實際確認唯一剩餘阻礙是原交審 candidate 的 CI 且已恢復，可明確輸出 `resume_parent_task` 並附 `resume_basis=candidate_ci_recovered`、`resume_status=in_progress`、摘要中的完整 `candidate_sha` / `candidate_generation` / `pr_url` / `blocker_fingerprint` 與具體 reason，不需新 helper。Supervisor 會重讀同 PR/head/branch 的 own-workflow CI 並比對 open blocker 集合，只沿原 handoff 恢復獨立 review；這不批准 Source、不適用仍有其他未解 blocker，普通 note 不會執行此動作。\n"
        "- 另一對等例外：摘要標示 `merged_acceptance=eligible` 的 blocked task（該行帶 `open_blockers=0` 或 `open_blockers=1`、已獨立 review、同 SHA own CI 成功、已 merge、仍有 outstanding required acceptance keys）。若 `open_blockers=1`，你必須實際確認那一個 open blocker 是唯一剩餘阻礙；若 `open_blockers=0`，代表這個已 merge 的任務目前沒有任何 open blocker（原 blocker 已 resolved 或原本就沒有），不需要、也不要去確認或捏造一個不存在的 blocker，`blocker_fingerprint` 在這種情況下就是既有的空集合 fingerprint，照樣原樣抄錄即可。兩種 open_blockers 值都可明確輸出 `resume_parent_task` 並附 `resume_basis=merged_runtime_acceptance_ready`、`resume_status=acceptance`、以及摘要中那一行完整的 `candidate_sha` / `candidate_generation` / `merge_sha` / `candidate_branch` / `owner` / `reviewer` / `required_acceptance`（字串陣列）/ `depends_on`（字串陣列，可為空）/ `blocker_fingerprint` 與具體 reason，不需新 helper、不要附 `pr_url`、`helper` 或 `open_blockers`。這九項必須原樣抄自同一行摘要，任何一項與 Supervisor 重讀的現況不符都會整個拒絕、零殘留，不會改用重讀到的新值。Supervisor 會在既有 taskboard lock 下重新核對這個完整快照，只讓原 owner/reviewer 繼續記錄 required acceptance；這不核准任何 acceptance key、不寫 evidence、不適用 `open_blockers` 為 2 或以上（仍有其他未解 blocker）或尚未 merge 的任務。\n"
        "- `wait_for_parent_resolution` 表示 helper 明確保留 blocked，或主任务又回報了更新的阻塞；舊 helper done 不能再次恢復派工。保留阻塞與 next，具體落實剩餘 routing/產品修復後由 Supervisor 明確 resume，不要重建同一 helper 或只重試 owner。若同一行另有 `merged_acceptance=eligible`，舊 helper 歷史照舊不動，唯一可選的是上述明確 merged acceptance resume（不建新 helper、不經舊 helper resume）；不選則保持原狀。\n"
        "- 理由延期（不建 helper、也不給該任務任何 action）只限下方摘要中預期 `action=create_unblock_task`、且本輪沒有自己 `task_actions` 的被選中 blocked task，並且必須符合下列其一：(1) governance artifact 或 lineage 深度已達上限、recursion guard 會拒絕替它建 child 的既有 helper/治理列；(2) 它預設的穩定 helper ID（`<TASK-ID>-UNBLOCK-<KIND>`）已保留在 board 上或 archive 裡；(3) 其他一般任務，只有在同一份 JSON 同時帶有一個與某個被選中任務現況完全吻合的明確 `resume_parent_task`（`resume_basis=candidate_ci_recovered` 或 `merged_runtime_acceptance_ready`）的 mixed batch 裡才可延期。此外的一般任務（包括看起來只差真人 operator、已有人追蹤或已在 blocked_by / recommended_focus 評論過的）都不構成豁免，仍須輸出 `create_unblock_task`。這不是「所有 blocked 列都可延期」，也不要為此新建 helper-of-helper、history 或 archive 任務。mixed batch 裡的明確 resume 只要與現況不符（stale 或 malformed），整批會在任何動作前被拒絕，其中的延期一併失效。\n"
        "- 延期項目寫在 `blocked_by`，每一項的精確格式是 `TASK-ID: 具體理由`（ASCII `:` 或全形 `：` 皆可）：字串開頭剛好一個被選中的任務 ID，冒號後的理由至少 24 個字元，且理由裡不得再出現任何其他像任務 ID 的 token（例如 `ORIGINAL-PARENT`、`RGP-002`、`H3-HOLD` 都會讓該項失效；`PD-4` 這種字母加一或兩位數字的里程碑標籤與一般自然語言敘述不受影響）。裸 ID（只寫 `\"HELD-UNBLOCK\"`、沒有冒號與理由）、理由太短、理由夾帶其他 ID 樣式 token、或不符上述資格的任務，引擎都不承認為延期，該任務仍算缺 action，`blocked_task_triage` 會整批拒絕。合法範例：`\"HELD-UNBLOCK：既有治理 helper，recursion guard 禁止再建 nested helper，維持原 blocker 與 owner/reviewer 不動。\"`\n"
        "- blocked task 若是 branch/commit/worktree/push 污染，`unblock_kind=history_repair`；若是 product/contract/canonical 決策缺口，`unblock_kind=planning_decision`；其他才用 `manual_unblock`。\n"
        "- 若 Chair review reason 是 `reassignment_triage`，且 `blocked_by` / `recommended_focus` 已明確指出某個 dependency-ready blocked task 的 unblock route，請直接輸出對應 `task_actions` (`create_unblock_task` 或 `resume_parent_task`)，不要只留在 `recommended_focus`。\n"
        "- 若 Chair review reason 是 `blocked_task_triage`，對摘要中的 actionable blocked task 採取 `create_unblock_task` 或 `resume_parent_task`；`wait_for_parent_resolution` 只供追蹤剩餘阻塞，不能把舊證據當成新修復。\n"
        "- `provider_actions` 目前只允許 `pause` / `clear_pause`，只針對 exact lane 生效；暫停原因必須具體；不要重複 pause 已在 Provider lane pauses 列出的 lane，除非你要改變其狀態。\n"
        "- 若 Chair review reason 是 `approval_triage`，Pending approvals 不可只評論；每一個 pending approval 都必須在 `approval_actions` 中明確 `allow` 或 `deny`，並寫具體 reason。\n"
        "- `approval_actions` 必須使用 `decision` 欄位，不要用 `action`；格式是 `{\"approval_id\":\"...\",\"decision\":\"allow|deny\",\"reason\":\"...\"}`。\n"
        "- `approval_triage` 只處理 approval；不要輸出 `provider_actions`。Provider 狀態放在 recommended_focus，等 `provider_health_triage` 再改 lane。\n"
        "- `recommended_focus` 只保留監看、待外部條件、或目前無法由 machine truth 直接執行的事項；已經能執行的 follow-up 一律寫進 action arrays。\n"
        "- `Agent`/subagent approval 只有在 prompt 明確是 read-only explore/review、無修改/無祕密/無破壞性操作時才可 allow；否則 deny，不要留空。\n"
        "- approval allow 只能放行 read-only、focused test、scoped validation，或 branch/upstream 清楚的普通 non-force `git push`。\n"
        "- `git push --force`、`--mirror`、`--delete`、`--all`、`--tags` 這類 broad push 一律不要 allow。\n"
        "- lane/provider id 必須精確判讀：`Claude`/`Claude2`、`Gemini`/`Gemini2`、`Codex`/`Codex2` 是不同帳號/額度 lane；不要因為 `claude` paused 就推論 `claude2` 也 paused，除非 machine truth 明確列出該 exact lane。\n"
        "- 若 provider/lane 顯示 auth、quota、capacity 或 repeated terminal degraded，不要把新工作派回該 lane；請優先用 reassignment_actions 把可改派的 owner/reviewer work 移到健康 lane。\n"
        "- 若任務 owner/reviewer 指到 `legacy alias`，那不是可執行 lane；請用 reassignment_actions 改到真實健康 lane。\n"
        "- 若資訊不足，保守輸出 blocked_by / recommended_focus，不要猜。\n\n"
        "Pending approvals:\n"
        + "\n".join(approval_lines)
        + "\n\nRepeated failure loops:\n"
        + "\n".join(failure_lines)
        + "\n\nProvider lane pauses / degraded lanes:\n"
        + "\n".join(provider_lines)
        + "\n\nDispatch-capable lanes (not paused; may still be busy):\n"
        + "\n".join(dispatchable_provider_lines)
        + "\n\nDispatch pauses requiring chair attention:\n"
        + "\n".join(dispatch_pause_lines)
        + "\n\nDependency-ready blocked tasks requiring chair repair:\n"
        + "\n".join(blocked_task_lines)
        + "\n"
    )


def chair_review_reason(
    state: dict[str, Any],
    approval_state: dict[str, Any],
    status: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
) -> str | None:
    if pending_approval_items(approval_state):
        return "approval_triage"
    if repeated_failure_records(state, status):
        return "reassignment_triage"
    if config is not None and dependency_ready_blocked_task_records(config, status, limit=1):
        return "blocked_task_triage"
    if active_provider_pause_records(state) or actionable_dispatch_pause_records(state, status, limit=1):
        # A pause is a standing condition, not an event. Returning the triage
        # unconditionally while any pause existed meant the 900s cooldown was
        # the only throttle: with four lanes quota-paused on 2026-09-21 the
        # chair ran provider_health_triage 88 times in a day, ~145s each with
        # the supervisor loop held for the duration, and every verdict carried
        # empty provider_actions because the pauses were accurate and nothing
        # had changed. The same digest that gates operational_review already
        # covers provider and dispatch pauses, failure streaks, approvals and
        # task routing, so an unchanged digest means an unchanged briefing; a
        # new or lifted pause changes it and brings the triage straight back,
        # and the idle floor still returns the chair once a day regardless.
        if operational_review_is_redundant(state, status, approval_state, config=config):
            return None
        return "provider_health_triage"
    if operational_review_is_redundant(state, status, approval_state, config=config):
        return None
    return "operational_review"


def operational_review_fingerprint(
    status: dict[str, Any] | None,
    approval_state: dict[str, Any],
    state: dict[str, Any],
) -> str:
    """A digest of the machine truth an operational review reports on.

    Only what the chair can act on: task status and routing, pending
    approvals, provider and dispatch pauses, failure streaks. Note what is
    absent -- heartbeats, disk and memory samples, every timestamp. Those move
    on their own each tick, and including any of them would make every
    fingerprint unique, which is indistinguishable from having none.
    """
    tasks = sorted(
        (
            str(task.get("id") or ""),
            str(task.get("status") or ""),
            str(task.get("owner") or ""),
            str(task.get("reviewer") or ""),
        )
        for task in ((status or {}).get("tasks") or [])
        if isinstance(task, dict)
    )
    payload = json.dumps(
        {
            "tasks": tasks,
            "approvals": sorted(
                str(item.get("id") or item.get("task_id") or "")
                for item in pending_approval_items(approval_state)
            ),
            "provider_pauses": sorted(str(key) for key in (state.get("provider_pauses") or {})),
            "dispatch_pauses": sorted(
                str(entry.get("task_id") or entry.get("agent") or entry)
                if isinstance(entry, dict)
                else str(entry)
                for entry in (state.get("dispatch_pauses") or [])
            ),
            "failure_streaks": sorted(
                (str(key), int(value.get("count", 0)) if isinstance(value, dict) else int(value or 0))
                for key, value in (state.get("failure_streaks") or {}).items()
            ),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def operational_review_is_redundant(
    state: dict[str, Any],
    status: dict[str, Any] | None,
    approval_state: dict[str, Any],
    *,
    config: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> bool:
    """Would this operational review re-derive the answer already on record?

    chair_review_reason ended in an unconditional `return "operational_review"`.
    The reason was therefore never None, the `if reason is None: return False`
    gate in queue_chair_review could not fire, and the only throttle left was
    the 900s cooldown -- which does not care whether there is anything to say.
    An idle fleet spent one provider lane every fifteen minutes re-deriving the
    same answer: on 2026-08-20, 91 reviews, every one of them with no actions
    and no blockers.

    Reviews that have something to report are untouched by this, and that is
    the distinction the fingerprint draws rather than any notion of "busy": on
    2026-08-22, with the release chain blocked, all 86 reviews carried actions
    or blockers and every one of them would still run.

    A floor keeps the chair looking on its own schedule even when nothing in
    the fingerprint moves, so that whatever the digest does not cover cannot
    silence it forever. Set idle_review_interval_seconds to 0 to remove it.
    """
    chair_state = state.setdefault("chair_review", {})
    previous = str(chair_state.get("last_operational_fingerprint") or "")
    if not previous:
        return False
    if previous != operational_review_fingerprint(status, approval_state, state):
        return False
    floor = float(chair_review_settings(config or {}).get("idle_review_interval_seconds", 86400) or 0)
    if floor <= 0:
        return True
    last_review = parse_runtime_timestamp(chair_state.get("last_operational_review_at"))
    if last_review is None:
        return False
    return ((now or datetime.now(timezone.utc)) - last_review).total_seconds() < floor


def choose_chair_reviewer(
    config: dict[str, Any],
    state: dict[str, Any],
    status: dict[str, Any],
    provider_report: dict[str, Any],
    *,
    allow_primary_work_fallback: bool = False,
) -> tuple[str, str] | None:
    settings = ready_dispatch_settings(config)
    active_statuses = {str(value) for value in settings.get("active_worker_statuses", [])}
    active_agents, _active_task_agents = active_worker_indexes(state, active_statuses)
    pending_agents, _pending_task_agents, _pending_event_keys = outstanding_delivery_indexes(config, state)
    active_agent_counts = active_worker_agent_counts(state, active_statuses)
    pending_agent_counts = outstanding_delivery_agent_counts(config, state)
    task_map = task_index_from_status(config, status)
    # Task-role failures still block redispatch of that assignment. They do not
    # establish provider incapacity: failed lifecycle writes must not disqualify
    # every lane capable of repairing them. Provider pauses/capability and lane
    # admission below remain authoritative for chair availability.
    candidates: list[tuple[str, str]] = []
    primary_work_candidates: list[tuple[str, str]] = []
    active_recovery_candidates: list[tuple[str, str]] = []
    for agent_id, agent in (config.get("agents", {}) or {}).items():
        configured_display_name = str(agent.get("display_name") or agent.get("name") or agent_id).strip()
        display_name = task_agent_display_name(config, status, agent_id)
        if not display_name or display_name_is_legacy_alias(display_name) or display_name_is_legacy_alias(configured_display_name):
            continue
        normalized = normalize_agent_id(agent_id)
        # A lane override of 0 is an operator ban. Resource admission applies it
        # to chair events too (they carry no control_role), so a banned lane
        # picked as chair never starts and its active_review blocks every later
        # chair review. Pi sat that way from 2026-10-04 to 2026-10-06.
        if max_tasks_per_agent_for_lane(settings, normalized) <= 0:
            continue
        if normalized in pending_agents:
            continue
        if normalized in active_agents:
            if not allow_primary_work_fallback:
                continue
            if is_agent_dispatch_paused(config, state, agent_id, provider_report=provider_report):
                continue
            if not agent_supports_auto_delivery(config, provider_report, agent_id):
                continue
            lane_capacity = max_tasks_per_agent_for_lane(settings, normalized)
            lane_load = active_agent_counts.get(normalized, 0) + pending_agent_counts.get(normalized, 0)
            if lane_load < lane_capacity:
                active_recovery_candidates.append((normalized, display_name))
            continue
        if is_agent_dispatch_paused(config, state, agent_id, provider_report=provider_report):
            continue
        if not agent_supports_auto_delivery(config, provider_report, agent_id):
            continue
        if agent_has_dispatchable_primary_work(config, status, display_name, task_map):
            if allow_primary_work_fallback:
                primary_work_candidates.append((normalized, display_name))
            continue
        candidates.append((normalized, display_name))
    if not candidates and allow_primary_work_fallback:
        candidates = primary_work_candidates or active_recovery_candidates
    if not candidates:
        return None
    rotation_index = int(state.setdefault("chair_review", {}).get("rotation_index", 0) or 0)
    rotation_index %= len(candidates)
    ordered = candidates[rotation_index:] + candidates[:rotation_index]
    chosen = ordered[0]
    state.setdefault("chair_review", {})["rotation_index"] = (rotation_index + 1) % len(candidates)
    return chosen


def queue_chair_review(
    config: dict[str, Any],
    state: dict[str, Any],
    status: dict[str, Any],
    provider_report: dict[str, Any],
) -> bool:
    settings = chair_review_settings(config)
    if not settings.get("enabled", True):
        return False
    chair_state = state.setdefault("chair_review", {})
    if chair_state.get("active_review"):
        return False
    approval_state = safe_load_approval_state(config)
    ready_blocked_tasks = dependency_ready_blocked_task_records(config, status, limit=1)
    reason = chair_review_reason(state, approval_state, status=status, config=config)
    if reason is None:
        return False
    needs_immediate_attention = chair_review_needs_immediate_attention(state, status, approval_state)
    immediate_attention = bool(needs_immediate_attention or ready_blocked_tasks)
    # A dependency-ready blocked task stays listed until the parent is actually
    # unblocked, which the chair's own repair action cannot do on its own. It
    # therefore raises urgency for reviewer-lane selection but must not bypass
    # the cooldown, or every tick re-queues the same blocked_task_triage.
    # One gate. Urgency is already defined as "information the chair has not
    # looked at yet", so a failing chair stops manufacturing its own bypass and
    # the ordinary cooldown governs retries without a parallel backoff field.
    bypass_cooldown = needs_immediate_attention
    now = datetime.now(timezone.utc)
    cooldown_until = parse_runtime_timestamp(chair_state.get("cooldown_until"))
    if not bypass_cooldown and cooldown_until is not None and cooldown_until > now:
        return False
    chosen = choose_chair_reviewer(
        config,
        state,
        status,
        provider_report,
        allow_primary_work_fallback=immediate_attention,
    )
    if chosen is None:
        blocked = chair_state.setdefault("blocked", {})
        signature = f"{reason}:{utc_now()[:13]}"
        if blocked.get("signature") == signature:
            return False
        blocked.update(
            {
                "reason": reason,
                "blocked_at": utc_now(),
                "signature": signature,
                "message": "No dispatch-capable chairman lane was available for immediate operational review.",
            }
        )
        write_activity_log(
            config,
            {
                "type": "chair_review_blocked",
                "message": "Chairman review could not be queued because no dispatch-capable lane was available.",
                "reason": reason,
            },
        )
        return True
    agent_id, display_name = chosen
    chair_state.pop("blocked", None)
    markdown_path, json_path = chair_review_output_paths(config, display_name)
    context_files = [config_path(config, "status_file"), config_path(config, "state_file"), config_path(config, "approval_queue")]
    if AI_GUIDE_PATH.exists():
        context_files.insert(0, AI_GUIDE_PATH)
    if CHAIRMAN_SKILL_PATH.exists():
        context_files.append(CHAIRMAN_SKILL_PATH)
    for item in pending_approval_items(approval_state):
        brief = ensure_task_brief(config, task_id=str(item.get("task_id") or ""), runtime_state=state)
        if brief is not None:
            context_files.append(brief)
    for item in repeated_failure_records(state, status):
        brief = ensure_task_brief(config, task_id=str(item.get("task_id") or ""), runtime_state=state)
        if brief is not None:
            context_files.append(brief)
    message = build_chair_review_message(
        config,
        reason=reason,
        markdown_path=markdown_path,
        json_path=json_path,
        approval_state=approval_state,
        state=state,
        provider_report=provider_report,
        status=status,
    )
    queue_payload = {
        "event_id": new_runtime_id("evt"),
        "created_at": utc_now(),
        "event_key": f"chair:{reason}:{display_name}:{json_path.name}",
        "task_id": None,
        "target_agent": agent_id,
        "target_display_name": display_name,
        "provider": agent_config_for(config, agent_id).get("provider", agent_id),
        "reason": f"chair_review:{reason}",
        "message": message,
        "context_files": [str(path.resolve()) for path in context_files if path.exists()],
        "target_files": [str(markdown_path.resolve()), str(json_path.resolve())],
        "metadata": {
            "mode": "coordination",
            "workspace_key": f"chair-{reason}",
            "chair_review": {
                "reason": reason,
                "markdown_path": str(markdown_path.resolve()),
                "json_path": str(json_path.resolve()),
            },
        },
    }
    enqueue_event(config, queue_payload)
    record = queue_event_record(state, queue_payload["event_id"])
    record["status"] = "queued"
    record["attempt_count"] = 0
    record["mode"] = "coordination"
    # An attempt is a look, whatever its outcome: this is the watermark that
    # keeps already-seen pauses and approvals from re-triggering forever.
    chair_state["last_attempt_at"] = utc_now()
    if reason in {"operational_review", "provider_health_triage"}:
        # Both reasons report on the same digest, so both stamp the watermark
        # that lets chair_review_reason skip an unchanged fleet.
        chair_state["last_operational_fingerprint"] = operational_review_fingerprint(
            status, approval_state, state
        )
        chair_state["last_operational_review_at"] = utc_now()
    chair_state["active_review"] = {
        "agent_id": agent_id,
        "agent": display_name,
        "reason": reason,
        "requested_at": utc_now(),
        "queue_event_id": queue_payload["event_id"],
        "markdown_path": str(markdown_path),
        "json_path": str(json_path),
        "target_files": list(queue_payload["target_files"]),
    }
    write_activity_log(
        config,
        {
            "type": "chair_review_queued",
            "target_agent": display_name,
            "message": f"Queued chairman review for {reason}.",
            "queue_event_id": queue_payload["event_id"],
        },
    )
    return True


def normalize_chair_review_payload_defaults(config: dict[str, Any], payload: Any) -> Any:
    return normalize_domain_review_defaults(payload, chair_review_settings(config))


def normalize_chair_review_payload_for_reason(
    payload: Any,
    *,
    reason: str | None,
    config: dict[str, Any] | None = None,
    status: dict[str, Any] | None = None,
) -> Any:
    if not isinstance(payload, dict):
        return payload
    normalized = dict(payload)
    if reason == "approval_triage" and normalized.get("provider_actions"):
        # Approval triage must not mutate provider state, but a noisy chairman
        # response should not block safe approval decisions from being applied.
        normalized["provider_actions"] = []
    return normalized


def validate_chair_review_context(
    payload: dict[str, Any],
    *,
    reason: str | None,
    approval_state: dict[str, Any],
    config: dict[str, Any] | None = None,
    status: dict[str, Any] | None = None,
) -> str | None:
    if reason == "approval_triage":
        if payload.get("provider_actions"):
            return "approval_triage must not emit provider_actions"
        pending_ids = [
            str(item.get("approval_id") or "").strip()
            for item in pending_approval_items(approval_state)
            if str(item.get("approval_id") or "").strip()
        ]
        if pending_ids:
            action_ids = {
                str(action.get("approval_id") or "").strip()
                for action in payload.get("approval_actions", []) or []
                if isinstance(action, dict)
                and action.get("decision") in {"allow", "deny"}
                and str(action.get("approval_id") or "").strip()
            }
            missing = [approval_id for approval_id in pending_ids if approval_id not in action_ids]
            if missing:
                return f"approval_triage must resolve pending approvals: {', '.join(missing[:6])}"
    if reason in {"blocked_task_triage", "reassignment_triage"} and config is not None:
        stale_deferrals = stale_mixed_recovery_deferrals(config, payload, status)
        if stale_deferrals:
            return (
                f"{reason} mixed recovery batch is stale; refusing it without deferring "
                + ", ".join(stale_deferrals[:6])
            )
    if reason == "blocked_task_triage" and config is not None:
        ready_blocked = chair_blocked_task_selection(config, status)
        if ready_blocked:
            action_index = chair_task_action_index(payload)
            deferred = chair_reasoned_deferral_task_ids(config, payload, ready_blocked, status)
            missing: list[str] = []
            for item in ready_blocked:
                task_id = str(item.get("task_id") or "").strip()
                expected_action = str(item.get("action") or "").strip()
                if not task_id or not expected_action or task_id in deferred:
                    continue
                # Held: listed for tracking or for its optional explicit merged
                # route; there is no wait_for_parent_resolution action to require.
                if expected_action == "wait_for_parent_resolution":
                    continue
                if expected_action not in action_index.get(task_id, set()) and not has_explicit_parent_resume(payload, item):
                    missing.append(f"{task_id}:{expected_action}")
            if missing:
                return "blocked_task_triage must resolve blocked tasks via " + ", ".join(missing[:6])
    if reason == "reassignment_triage" and config is not None:
        followup_records = reassignment_followup_task_records(config, payload, status)
        if followup_records:
            action_index = chair_task_action_index(payload)
            deferred = chair_reasoned_deferral_task_ids(config, payload, followup_records, status)
            missing: list[str] = []
            for item in followup_records:
                task_id = str(item.get("task_id") or "").strip()
                expected_action = str(item.get("action") or "").strip()
                if not task_id or not expected_action or task_id in deferred:
                    continue
                if expected_action not in action_index.get(task_id, set()) and not has_explicit_parent_resume(payload, item):
                    missing.append(f"{task_id}:{expected_action}")
            if missing:
                return "reassignment_triage must materialize follow-up task actions via " + ", ".join(missing[:6])
    return None


def _approval_is_routine_safe(approval: dict[str, Any]) -> bool:
    risk_class = str(approval.get("risk_class") or "")
    if risk_class in {"safe_read", "settings_allowed"}:
        return True
    tool_name = str(approval.get("tool_name") or "")
    tool_input = approval.get("tool_input") if isinstance(approval.get("tool_input"), dict) else {}
    if tool_name == "Agent":
        text = " ".join(
            str(tool_input.get(key) or "")
            for key in ("description", "prompt", "subagent_type")
        ).lower()
        safety_qualified_text = text
        for phrase in ("do not edit", "don't edit", "without editing", "no edits"):
            safety_qualified_text = safety_qualified_text.replace(phrase, "")
        read_only_terms = (
            "read",
            "review",
            "inspect",
            "explore",
            "analyze",
            "analyse",
            "report",
            "look for",
        )
        unsafe_terms = (
            "edit",
            "modify",
            "write",
            "delete",
            "remove",
            "commit",
            "push",
            "secret",
            "token",
            "credential",
            "password",
            "apply_patch",
            "run command",
            "execute",
        )
        return (
            bool(text)
            and any(term in text for term in read_only_terms)
            and not any(term in safety_qualified_text for term in unsafe_terms)
        )
    if tool_name != "Bash":
        return False
    command = str(tool_input.get("command") or tool_input.get("cmd") or "").strip()
    if not command:
        return False
    try:
        tokens = shlex.split(command)
    except ValueError:
        # Unbalanced quoting cannot be judged here; leave the request for a person
        # instead of failing every supervisor tick.
        return False
    if not tokens:
        return False
    if tokens[:2] == ["git", "push"]:
        disallowed = {"--force", "-f", "--force-with-lease", "--mirror", "--delete", "--all", "--tags", "--prune"}
        if any(token in disallowed for token in tokens[2:]):
            return False
        positionals = [token for token in tokens[2:] if not token.startswith("-")]
        return len(positionals) >= 2
    # The chairman is the escalation path for commands the classifier cannot
    # judge. Asking the classifier again — "would this have run unreviewed?" —
    # sends the escalation back to what escalated it, so every gap in the
    # pattern set became a permanent deadlock rather than a review. Bound the
    # chairman by what no reviewer may permit instead.
    try:
        from permission_broker import command_hard_boundary_reason
    except Exception:  # noqa: BLE001 - fall back to the conservative answer
        return False
    return command_hard_boundary_reason(command) is None


def apply_chair_approval_actions(config: dict[str, Any], payload: dict[str, Any]) -> bool:
    changed = False
    approval_state = safe_load_approval_state(config)
    pending_by_id = {
        str(item.get("approval_id") or ""): item
        for item in pending_approval_items(approval_state)
        if str(item.get("approval_id") or "")
    }
    for action in payload.get("approval_actions", []) or []:
        if not isinstance(action, dict):
            continue
        approval_id = str(action.get("approval_id") or "").strip()
        decision = str(action.get("decision") or "").strip()
        if not approval_id or decision not in {"allow", "deny"}:
            continue
        approval = pending_by_id.get(approval_id)
        if approval is None:
            continue
        note = str(action.get("reason") or payload.get("reason") or "").strip() or None
        remember = bool(action.get("remember", False))
        resolved_decision = decision
        if decision == "allow" and not _approval_is_routine_safe(approval):
            resolved_decision = "deny"
            note = note or "Denied by supervisor policy: approval exceeded chairman routine-allow scope."
        try:
            resolve_approval(
                config,
                approval_id,
                decision=resolved_decision,
                note=note,
                remember=remember if resolved_decision == "allow" else False,
            )
            changed = True
        except KeyError:
            continue
    return changed


def apply_chair_reassignment_action(
    config: dict[str, Any],
    state: dict[str, Any],
    action: dict[str, Any],
    provider_report: dict[str, Any],
) -> bool:
    task_id = str(action.get("task_id") or "").strip()
    role = str(action.get("role") or "").strip()
    from_agent = str(action.get("from") or "").strip()
    to_agent = str(action.get("to") or "").strip()
    reason = str(action.get("reason") or "").strip()

    # Every guard below used to be a bare `return False`. A chair decision that
    # named a task the board does not have was therefore accepted, recorded as
    # `last_decision`, and applied to nothing, in silence: no activity log, no
    # guard entry, no queue event. From the outside that is indistinguishable
    # from a supervisor that has stopped consuming decisions, and in September
    # 2026 it was read as exactly that for several hours while the real cause
    # was a chair copying worker-run labels out of `dispatch_pauses` into
    # `task_id`. A rejected action has to say why it was rejected.
    def reject(detail: str) -> bool:
        write_activity_log(
            config,
            {
                "type": "chair_reassignment_rejected",
                "task_id": task_id or None,
                "role": role or None,
                "from_agent": from_agent or None,
                "to_agent": to_agent or None,
                "message": f"Rejected chair reassignment: {detail}",
            },
        )
        return False

    if not task_id or role not in {"owner", "reviewer"} or not from_agent or not to_agent or not reason:
        return reject(
            "action is malformed; task_id/from/to/reason must be non-empty and "
            f"role must be owner or reviewer (got role={role!r})."
        )
    if to_agent not in known_agent_display_names(config):
        return reject(f"target agent {to_agent} is not a known agent display name.")
    if is_agent_dispatch_paused(config, state, to_agent, provider_report=provider_report):
        return reject(f"target agent {to_agent} is dispatch-paused, so it cannot take the work.")
    status = load_status(config)
    task = next((item for item in status.get("tasks", []) or [] if str(item.get("id") or "") == task_id), None)
    if task is None:
        archived = status.get("archived_task_ids", []) or []
        if isinstance(archived, list) and task_id in {str(item) for item in archived}:
            return reject(f"{task_id} is archived; an archived task cannot be reassigned.")
        return reject(
            f"{task_id} is not on the task board. Check that the id is a board task id "
            "and not a worker run label or a dispatch-pause record."
        )
    if not task_is_dispatch_eligible_for_agent(task, to_agent, role):
        return reject(f"{task_id} is not dispatch-eligible for {to_agent}.")
    current_owner = str(task.get("owner") or "").strip()
    current_reviewer = str(task.get("reviewer") or "").strip()
    if role == "owner" and to_agent == current_reviewer:
        return reject(f"{to_agent} already reviews {task_id}; owner and reviewer must differ.")
    if role == "reviewer" and to_agent == current_owner:
        return reject(f"{to_agent} already owns {task_id}; owner and reviewer must differ.")
    task_status = str(task.get("status") or "").lower()
    if role == "reviewer":
        if task_status not in {"todo", "in_progress", "review"}:
            return reject(
                f"reviewer reassignment needs {task_id} in todo/in_progress/review, but it is {task_status or 'unset'}."
            )
        if current_reviewer != from_agent:
            return reject(
                f"{task_id} reviewer is {current_reviewer or 'unset'}, not the {from_agent} the action hands off from."
            )
    else:
        if task_status not in {"backlog", "todo", "in_progress"}:
            return reject(
                f"owner reassignment needs {task_id} in backlog/todo/in_progress, but it is {task_status or 'unset'}."
            )
        if current_owner != from_agent:
            return reject(
                f"{task_id} owner is {current_owner or 'unset'}, not the {from_agent} the action hands off from."
            )
    message = brief_reason_text(
        f"Chairman reassigned {role} from {from_agent} to {to_agent}: {reason}",
        max_length=280,
    )
    result = run_task_board_command(
        config,
        "reassign",
        [
            task_id,
            to_agent if role == "owner" else current_owner,
            to_agent if role == "reviewer" else current_reviewer,
            message,
        ],
        environ={
            "AI_NAME": "Supervisor",
            "TASK_EXPECTED_OWNER": current_owner,
            "TASK_EXPECTED_REVIEWER": current_reviewer,
            "TASK_REASSIGN_REOPEN": "1" if role == "owner" else "0",
            "TASK_HANDOFF_FROM": from_agent,
            "TASK_HANDOFF_TO": to_agent,
        },
    )
    if not result.ok:
        write_activity_log(
            config,
            {
                "type": "chair_reassignment_failed",
                "task_id": task_id,
                "message": result.error,
            },
        )
        return False
    clear_failure_streak(state, task_id, role)
    remember_chair_reassignment_guard(
        config,
        state,
        task_id=task_id,
        role=role,
        from_agent=from_agent,
        to_agent=to_agent,
    )
    write_activity_log(
        config,
        {
            "type": "chair_reassignment_applied",
            "task_id": task_id,
            "message": message,
            "role": role,
            "from_agent": from_agent,
            "to_agent": to_agent,
        },
    )
    return True


def apply_chair_reassignment_actions(
    config: dict[str, Any],
    state: dict[str, Any],
    payload: dict[str, Any],
    provider_report: dict[str, Any],
) -> bool:
    changed = False
    actions = [
        action
        for action in payload.get("reassignment_actions", []) or []
        if isinstance(action, dict)
    ]
    actions.sort(
        key=lambda action: 0
        if action.get("role") == "reviewer"
        else 1
    )
    for action in actions:
        changed = apply_chair_reassignment_action(config, state, action, provider_report) or changed
    return changed


def chair_dispatch_action_reason(
    config: dict[str, Any],
    task: dict[str, Any],
    task_map: dict[str, dict[str, Any]],
) -> tuple[str, str] | None:
    decision = _ready_dispatch_target(task, task_map, ReadyDispatchPolicy.from_config(config))
    if decision is None:
        return None
    return decision.target_agent, decision.reason.value


def chair_unblock_task_id(parent_task_id: str, unblock_kind: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", unblock_kind).strip("-").upper() or "MANUAL"
    return f"{parent_task_id}-UNBLOCK-{slug}"


def completed_unblock_task_for_parent(
    status: dict[str, Any],
    parent_task_id: str,
    unblock_kind: str,
) -> dict[str, Any] | None:
    completed: list[dict[str, Any]] = []
    for task in status.get("tasks", []) or []:
        if not isinstance(task, dict):
            continue
        if str(task.get("helper_parent") or "") != parent_task_id:
            continue
        if str(task.get("task_class") or "").lower() != "unblock":
            continue
        if str(task.get("helper_kind") or "") != unblock_kind:
            continue
        if str(task.get("status") or "").lower() != "done":
            continue
        completed.append(task)
    if not completed:
        return None
    completed.sort(key=lambda item: str(item.get("last_update") or ""))
    return completed[-1]


def open_unblock_task_for_parent(status: dict[str, Any], parent_task_id: str, unblock_kind: str) -> dict[str, Any] | None:
    for task in status.get("tasks", []) or []:
        if not isinstance(task, dict):
            continue
        if str(task.get("helper_parent") or "") != parent_task_id:
            continue
        if str(task.get("task_class") or "").lower() != "unblock":
            continue
        if str(task.get("helper_kind") or "") != unblock_kind:
            continue
        if str(task.get("status") or "").lower() == "done":
            continue
        return task
    return None


def chair_unblock_helper_reserved(
    status: dict[str, Any],
    task_map: dict[str, dict[str, Any]],
    parent_task_id: str,
    unblock_kind: str,
) -> bool:
    """True when create_unblock_task cannot materialize this parent's helper of
    this kind: an open helper exists, or its stable ID is taken on the board or
    reserved by the archive. Completed helpers leave the live task map when
    archived; their stable IDs must remain reserved, otherwise each chair tick
    can resurrect the same work. Reservation alone never resolves the parent."""
    unblock_id = chair_unblock_task_id(parent_task_id, unblock_kind)
    archived_task_ids = status.get("archived_task_ids", []) or []
    if isinstance(archived_task_ids, dict):
        archived_ids = {str(task_id) for task_id, archived in archived_task_ids.items() if archived}
    elif isinstance(archived_task_ids, (list, tuple, set)):
        archived_ids = {str(task_id) for task_id in archived_task_ids}
    else:
        archived_ids = set()
    return (
        open_unblock_task_for_parent(status, parent_task_id, unblock_kind) is not None
        or task_map.get(unblock_id) is not None
        or unblock_id in archived_ids
    )


def blocked_task_triage_action(
    status: dict[str, Any],
    task: dict[str, Any],
) -> tuple[str, str | None]:
    if (task.get("external_gate") or blocked_task_holds_delivery(task)
            or is_failed_evidence_request(task.get("acceptance_review_request"))):
        return "wait_for_parent_resolution", None
    task_id = str(task.get("id") or "").strip()
    if not task_id:
        return "create_unblock_task", None
    unblock_kind = blocked_task_triage_kind(task)
    completed_helper = completed_unblock_task_for_parent(status, task_id, unblock_kind)
    if completed_helper is not None:
        if parent_resume_blocker(status, task, completed_helper):
            return "wait_for_parent_resolution", str(completed_helper.get("id") or "").strip() or None
        return "resume_parent_task", str(completed_helper.get("id") or "").strip() or None
    open_helper = open_unblock_task_for_parent(status, task_id, unblock_kind)
    if open_helper is not None:
        return "wait_for_unblock_task", str(open_helper.get("id") or "").strip() or None
    return "create_unblock_task", None


def chair_unblock_agent(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any],
    preferred: list[str],
    *,
    exclude: set[str],
) -> str | None:
    known = known_agent_display_names(config)
    seen: set[str] = set()
    all_agents = [
        str(agent.get("display_name") or agent.get("name") or agent_id).strip()
        for agent_id, agent in (config.get("agents", {}) or {}).items()
    ]
    for candidate in preferred + all_agents:
        display_name = display_name_for(config, str(candidate or ""))
        if not display_name or display_name in seen or display_name not in known:
            continue
        seen.add(display_name)
        if display_name in exclude or display_name_is_legacy_alias(display_name):
            continue
        if is_agent_dispatch_paused(config, state, display_name, provider_report=provider_report):
            continue
        return display_name
    return None


def unblock_task_acceptance(unblock_kind: str) -> list[str]:
    if unblock_kind == "history_repair":
        return [
            "Identify the exact branch/worktree/commit contamination that keeps the parent blocked",
            "Repair or document a non-destructive repair path without force-pushing shared history",
            "Produce task-scoped commit/push/PR evidence for any canonical change",
            "Update the parent task with the concrete unblocked next step",
        ]
    if unblock_kind == "planning_decision":
        return [
            "Resolve or route the missing product/contract decision through canonical planning artifacts",
            "Record the decision, scope cut, or explicit follow-up needed by the parent task",
            "Produce task-scoped commit/push/PR evidence for any canonical change",
            "Update the parent task with the concrete unblocked next step",
        ]
    return [
        "Diagnose why the dependency-ready parent remains blocked",
        "Make only the task-scoped change needed to unblock or document the remaining blocker",
        "Produce task-scoped commit/push/PR evidence for any canonical change",
        "Update the parent task with the concrete unblocked next step",
    ]


def escalate_governance_recursion_for_human(
    config: dict[str, Any],
    state: dict[str, Any] | None,
    parent: dict[str, Any],
    chair_reason: str,
) -> None:
    """Record that a blocked governance artifact needs human attention instead of
    auto-generating a deeper repair task.

    The supervisor used to dig the auto-repair lineage deeper (X-UNBLOCK-UNBLOCK).
    Now we stop, log, and surface the parent on a bounded escalation list so a human
    (or the dashboard) can clear it. We never generate more auto-work here."""
    parent_id = str(parent.get("id") or "").strip()
    write_activity_log(
        config,
        {
            "type": "governance_recursion_blocked",
            "task_id": parent_id,
            "message": (
                f"Refused to auto-generate an unblock task for governance artifact {parent_id} "
                f"(task_class={parent.get('task_class')!r}, helper_parent={parent.get('helper_parent')!r}); "
                f"needs human triage. Chair reason: {chair_reason}"
            ),
        },
    )
    if state is None or not parent_id:
        return
    registry = state.setdefault("governance_escalations", {})
    if not isinstance(registry, dict):
        registry = {}
        state["governance_escalations"] = registry
    registry[parent_id] = {
        "task_id": parent_id,
        "task_class": str(parent.get("task_class") or ""),
        "helper_parent": str(parent.get("helper_parent") or ""),
        "reason": brief_reason_text(chair_reason, max_length=280),
        "flagged_at": utc_now(),
    }
    # Keep the registry bounded — newest 50 escalations.
    if len(registry) > 50:
        for stale_key in sorted(
            registry,
            key=lambda key: str(registry.get(key, {}).get("flagged_at") or ""),
        )[: len(registry) - 50]:
            registry.pop(stale_key, None)


def create_chair_unblock_task(
    config: dict[str, Any],
    state: dict[str, Any],
    action: dict[str, Any],
    provider_report: dict[str, Any],
) -> bool:
    parent_id = str(action.get("task_id") or "").strip()
    chair_reason = str(action.get("reason") or "").strip()
    if not parent_id or not chair_reason:
        return False

    status = load_status(config)
    task_map = task_index_from_status(config, status)
    parent = task_map.get(parent_id)
    if parent is None or str(parent.get("status") or "").lower() != "blocked":
        return False
    if (parent.get("external_gate") or blocked_task_holds_delivery(parent)
            or is_failed_evidence_request(parent.get("acceptance_review_request"))):
        return False
    # Recursion base case: a blocked unblock/repair task or auto-generated helper
    # must NOT spawn another governance
    # child. Without this, a blocked `X-UNBLOCK` triages into `X-UNBLOCK-UNBLOCK`
    # and the pipeline self-reproduces. Escalate to a human instead of digging the
    # auto-repair lineage deeper.
    if chair_unblock_recursion_guarded(config, parent, task_map):
        escalate_governance_recursion_for_human(config, state, parent, chair_reason)
        return False
    dependency_done_statuses = {
        str(value).lower() for value in ready_dispatch_settings(config).get("dependency_done_statuses", ["done"])
    }
    if not dependencies_satisfied(parent, task_map, dependency_done_statuses):
        return False

    requested_kind = str(action.get("unblock_kind") or "").strip()
    unblock_kind = requested_kind if requested_kind else blocked_task_triage_kind(parent)
    if unblock_kind not in {"history_repair", "planning_decision", "manual_unblock"}:
        unblock_kind = blocked_task_triage_kind(parent)
    unblock_id = chair_unblock_task_id(parent_id, unblock_kind)
    if chair_unblock_helper_reserved(status, task_map, parent_id, unblock_kind):
        return False

    requested_owner = str(action.get("target_agent") or "").strip()
    requested_reviewer = str(action.get("reviewer") or "").strip()
    parent_owner = str(parent.get("owner") or "").strip()
    parent_reviewer = str(parent.get("reviewer") or "").strip()
    owner = chair_unblock_agent(
        config,
        state,
        provider_report,
        [requested_owner, parent_owner, "Codex", "Codex2", "Claude2", "Claude", "Gemini2", "Gemini", "Copilot"],
        exclude=set(),
    )
    if owner is None:
        return False
    reviewer = chair_unblock_agent(
        config,
        state,
        provider_report,
        [requested_reviewer, parent_reviewer, "Codex2", "Codex", "Claude2", "Claude", "Gemini2", "Gemini", "Copilot"],
        exclude={owner},
    )
    if reviewer is None:
        return False

    title_by_kind = {
        "history_repair": f"Repair unblock path for {parent_id} branch/commit history",
        "planning_decision": f"Resolve planning blocker for {parent_id}",
        "manual_unblock": f"Unblock {parent_id}",
    }
    summary_by_kind = {
        "history_repair": (
            f"Chairman generated unblock task for {parent_id}: repair branch/worktree/commit contamination "
            "without force-pushing shared history."
        ),
        "planning_decision": (
            f"Chairman generated unblock task for {parent_id}: resolve or route the missing product/contract decision."
        ),
        "manual_unblock": f"Chairman generated unblock task for {parent_id}: diagnose and clear the remaining blocker.",
    }
    metadata = {
        "task_class": "unblock",
        "auto_generated": True,
        "helper_parent": parent_id,
        "helper_kind": unblock_kind,
        "mutates_canonical": True,
        "auto_created_by": "chairman-blocked-task-triage",
    }
    result = run_task_board_command(
        config,
        "assign",
        [unblock_id, owner, reviewer],
        environ={
            "AI_NAME": "Codex",
            "TASK_PHASE": str(parent.get("phase") or "Blocked Task Unblock"),
            "TASK_TITLE": title_by_kind[unblock_kind],
            "TASK_SUMMARY_ZH": summary_by_kind[unblock_kind],
            "TASK_DEPENDS_ON": ",".join(str(dep) for dep in (parent.get("depends_on") or [])),
            "TASK_ARTIFACTS": f"support/unblock/{parent_id}/{unblock_id}.md",
            "TASK_ACCEPTANCE": ",".join(unblock_task_acceptance(unblock_kind)),
            "TASK_METADATA_JSON": json.dumps(metadata, ensure_ascii=False),
        },
    )
    if not result.ok:
        write_activity_log(
            config,
            {
                "type": "chair_unblock_task_create_failed",
                "task_id": parent_id,
                "unblock_task_id": unblock_id,
                "message": result.error,
            },
        )
        return False

    status = load_status(config)
    task_map = task_index_from_status(config, status)
    unblock_task = task_map.get(unblock_id)
    if unblock_task is not None:
        state.setdefault("watcher", {}).setdefault("task_snapshots", {})[
            unblock_id
        ] = snapshot_task(unblock_task, config.get("schema", {}))
        dispatch_plan = chair_dispatch_action_reason(config, unblock_task, task_map)
        if dispatch_plan is not None:
            target_agent, dispatch_reason = dispatch_plan
            active_statuses = {str(value) for value in ready_dispatch_settings(config).get("active_worker_statuses", [])}
            active_agent_counts = active_worker_agent_counts(state, active_statuses)
            pending_agent_counts = outstanding_delivery_agent_counts(config, state)
            lane_id = normalize_agent_id(target_agent)
            lane_capacity = max_tasks_per_agent_for_lane(ready_dispatch_settings(config), lane_id)
            lane_load = active_agent_counts.get(lane_id, 0) + pending_agent_counts.get(lane_id, 0)
            if lane_load < lane_capacity and not is_agent_dispatch_paused(config, state, target_agent, provider_report=provider_report):
                _pending_agents, _pending_task_agents, pending_event_keys = outstanding_delivery_indexes(config, state)
                event = build_dispatch_event(unblock_task, target_agent, dispatch_reason, task_map)
                if _enqueue_verified_dispatch_event(config, event, pending_event_keys=pending_event_keys):
                    state.setdefault("seen_event_keys", {})[event["key"]] = utc_now()

    write_activity_log(
        config,
        {
            "type": "chair_unblock_task_created",
            "task_id": parent_id,
            "unblock_task_id": unblock_id,
            "unblock_kind": unblock_kind,
            "owner": owner,
            "reviewer": reviewer,
            "message": f"Chairman created {unblock_id} for blocked parent {parent_id}: {chair_reason}",
        },
    )
    return True


def apply_chair_parent_resume_action(
    config: dict[str, Any],
    state: dict[str, Any],
    action: dict[str, Any],
) -> bool:
    task_id = str(action.get("task_id") or "").strip()
    chair_reason = str(action.get("reason") or "").strip()
    if not task_id or not chair_reason:
        return False

    status = load_status(config)
    task_map = task_index_from_status(config, status)
    parent = task_map.get(task_id)
    if parent is None or str(parent.get("status") or "").lower() != "blocked":
        return False
    if parent.get("external_gate") or blocked_task_holds_delivery(parent):
        return False

    dependency_done_statuses = {
        str(value).lower() for value in ready_dispatch_settings(config).get("dependency_done_statuses", ["done"])
    }
    if not dependencies_satisfied(parent, task_map, dependency_done_statuses):
        return False
    if "resume_basis" in action:
        if action.get("resume_basis") == CANDIDATE_CI_RECOVERED:
            return apply_chair_candidate_ci_resume_action(
                config, status, parent, action, chair_reason, dependency_done_statuses
            )
        if action.get("resume_basis") == MERGED_RUNTIME_ACCEPTANCE_READY:
            return apply_chair_merged_acceptance_resume_action(config, status, parent, action, chair_reason)
        return False

    unblock_kind = blocked_task_triage_kind(parent)
    completed_helper = completed_unblock_task_for_parent(status, task_id, unblock_kind)
    if is_failed_evidence_request(parent.get("acceptance_review_request")):
        return False
    if completed_helper is None:
        return False
    if parent_resume_blocker(status, parent, completed_helper):
        return False

    resume_status = str(action.get("resume_status") or "todo").strip().lower() or "todo"
    if resume_status not in {"backlog", "todo", "in_progress"}:
        return False

    helper_id = str(completed_helper.get("id") or "").strip()
    message = brief_reason_text(
        f"Chairman resumed after {helper_id}: {chair_reason}", max_length=280
    )
    result = run_task_board_command(
        config,
        "resume-blocked",
        [task_id, resume_status, message],
        environ={
            "AI_NAME": "Supervisor",
            "TASK_RESUME_HELPER_ID": helper_id,
        },
    )
    if not result.ok:
        write_activity_log(
            config,
            {
                "type": "chair_parent_resume_failed",
                "task_id": task_id,
                "helper_task_id": helper_id,
                "message": result.error,
            },
        )
        return False

    write_activity_log(
        config,
        {
            "type": "chair_parent_resume_applied",
            "task_id": task_id,
            "helper_task_id": helper_id,
            "resume_status": resume_status,
            "message": message,
        },
    )
    return True


def candidate_ci_recovery_observation_succeeded(observation: dict[str, Any]) -> tuple[bool, str]:
    """Stricter than candidate_ci_status, for explicit CI recovery only.

    candidate_ci_status accepts MERGED PRs and SKIPPED/NEUTRAL workflow runs;
    it also passes when no Actions run exists at all. Recovery needs an OPEN PR
    whose own workflow runs each completed with SUCCESS and produced at least
    one SUCCESS job row for this head. This restores review, not merge: the
    full check may still be outstanding.
    """
    if str(observation.get("state") or "").upper() != "OPEN":
        return False, ""
    ci_status, ci_url = candidate_ci_status(observation)
    if ci_status != "success":
        return False, ""
    try:
        checks, workflow_runs = latest_workflow_checks(observation)
    except (ValueError, TypeError):
        return False, ""
    if not workflow_runs:
        return False, ""
    rows = latest_check_runs(checks, separate_runs=True)
    for row in rows:
        if (
            str(row.get("status") or "").upper() != "COMPLETED"
            or str(row.get("conclusion") or "").upper() not in {"SUCCESS", "SKIPPED", "NEUTRAL"}
        ):
            return False, ""
    for run in workflow_runs:
        if str(run.get("status") or "").upper() != "COMPLETED" or str(run.get("conclusion") or "").upper() != "SUCCESS":
            return False, ""
        if not any(
            action_run_id(row) == run.get("id") and str(row.get("conclusion") or "").upper() == "SUCCESS"
            for row in rows
        ):
            return False, ""
    return True, ci_url


def apply_chair_candidate_ci_resume_action(
    config: dict[str, Any],
    status: dict[str, Any],
    parent: dict[str, Any],
    action: dict[str, Any],
    chair_reason: str,
    dependency_done_statuses: set[str],
) -> bool:
    """Explicit Chair decision: restore the original review route after CI recovered.

    All checks finish before any board write or activity-log entry, so a
    rejected decision leaves no partial-resume residue.
    """
    task_id = str(parent.get("id") or "")
    if action.get("resume_basis") != CANDIDATE_CI_RECOVERED or "helper_task_id" in action:
        return False
    if str(action.get("resume_status") or "in_progress").strip().lower() != "in_progress":
        return False
    identity = candidate_ci_recovery_identity(parent)
    if identity is None:
        return False
    # Bind the Chair's observation: the same candidate on the same PR it saw.
    if any(action.get(key) != identity[key] for key in ("candidate_sha", "candidate_generation", "pr_url")):
        return False
    fingerprint, open_count = open_blocker_fingerprint(status.get("blockers"), task_id)
    if open_count != 1 or action.get("blocker_fingerprint") != fingerprint:
        return False
    repo = infer_repo_slug(config, {})
    pr = bound_task_pr(parent, identity["candidate_branch"], identity["candidate_sha"])
    if not repo or not pr:
        return False
    try:
        observation = candidate_pr_observation(repo, int(pr["number"]))
        if (
            observation.get("url") != identity["pr_url"]
            or observation.get("headRefOid") != identity["candidate_sha"]
            or observation.get("headRefName") != identity["candidate_branch"]
        ):
            return False
        succeeded, ci_url = candidate_ci_recovery_observation_succeeded(observation)
        if not succeeded:
            return False
        checks = candidate_check_status(repo, observation)
    except (GitHubBusError, ValueError, TypeError):
        return False
    if checks["ci_status"] not in {"success", "queued"}:
        return False
    message = brief_reason_text(f"Chairman restored review after candidate CI recovered: {chair_reason}", max_length=280)
    # The board transaction re-checks identity, handoff and blocker set under its lock.
    result = run_task_board_command(
        config,
        "resume-blocked",
        [task_id, "in_progress", message],
        environ={
            "AI_NAME": "Supervisor",
            "TASK_RESUME_BASIS": CANDIDATE_CI_RECOVERED,
            "TASK_RESUME_CANDIDATE_IDENTITY_JSON": json.dumps(identity),
            "TASK_RESUME_BLOCKER_FINGERPRINT": fingerprint,
            "TASK_RESUME_CHAIR_PR_URL": str(action["pr_url"]),
            # Dependencies were checked before the GitHub read; the board
            # re-checks this exact list and its completion under its lock.
            "TASK_RESUME_DEPENDS_ON_JSON": json.dumps(list(parent.get("depends_on") or [])),
            "TASK_RESUME_DEPENDENCY_DONE_STATUSES": json.dumps(sorted(dependency_done_statuses)),
            "CANDIDATE_HEAD_SHA": identity["candidate_sha"],
            "CANDIDATE_BRANCH": identity["candidate_branch"],
            "CANDIDATE_CI_STATUS": checks["ci_status"],
            "CANDIDATE_QUICK_CHECK_STATUS": checks["quick"]["status"],
            "CANDIDATE_FULL_CHECK_STATUS": checks["full"]["status"],
            "CANDIDATE_FULL_CHECK_URL": checks["full"]["url"],
            "PR_URL": identity["pr_url"],
            "CI_RUN_URL": ci_url,
        },
    )
    if not result.ok:
        return False
    write_activity_log(
        config,
        {
            "type": "chair_parent_resume_applied",
            "task_id": task_id,
            "resume_basis": CANDIDATE_CI_RECOVERED,
            "candidate_sha": identity["candidate_sha"],
            "candidate_generation": identity["candidate_generation"],
            "resume_status": "review",
            "message": message,
        },
    )
    return True


def merged_acceptance_resume_context(
    status: dict[str, Any], task: dict[str, Any], *, verified_blockers: tuple[str, int] | None = None,
) -> dict[str, Any] | None:
    """Structural eligibility for the Supervisor merged-acceptance resume.

    Separate from candidate_ci_recovery_context: the candidate is already
    reviewed, green and merged, so nothing is re-observed on GitHub. The board
    re-checks this snapshot, outstanding evidence and dependencies under lock.
    """
    if task.get("external_gate") or blocked_task_holds_delivery(task):
        return None
    identity = merged_acceptance_resume_identity(task)
    if identity is None:
        return None
    # Mirror the board's locked refusals so the Chair is only shown real routes:
    # outstanding required keys, no live acceptance-review request, no open helper.
    if not set(identity["required_acceptance"]) - set(identity["recorded_acceptance"]):
        return None
    task_id = str(task.get("id") or "")
    if any(
        isinstance(row, dict) and row.get("task_class") == "unblock"
        and row.get("helper_parent") == task_id and row.get("status") != "done"
        for row in status.get("tasks", []) or []
    ):
        return None
    # A single-reason Chair action cannot clear other outstanding obligations.
    # A Supervisor verifying each row can submit the full digest and count.
    fingerprint, open_count = open_blocker_fingerprint(status.get("blockers"), task_id)
    if (open_count > 1 or verified_blockers is not None) and verified_blockers != (fingerprint, open_count):
        return None
    return {
        "identity": identity,
        "blocker_fingerprint": fingerprint,
        "depends_on": sorted(str(value) for value in task.get("depends_on") or []),
        # Display-only, mirroring candidate_ci_recovery_context's open_blockers:
        # lets the Chair prompt distinguish the zero-open row from the
        # one-open row without adding a field to the nine-key observed wire.
        "open_blockers": open_count,
    }


# Scalar identity fields the Chair must echo back exactly. branch/owner/reviewer
# join candidate_sha/candidate_generation/merge_sha so a reassignment or branch
# rename between the Chair's view and either gateway reread is caught the same
# way a stale candidate_sha would be; required_acceptance and depends_on are
# list-valued and compared separately below.
MERGED_ACCEPTANCE_OBSERVED_IDENTITY_KEYS = (
    "candidate_sha", "candidate_generation", "merge_sha", "candidate_branch", "owner", "reviewer",
)


def merged_acceptance_observation_matches(context: dict[str, Any], observed: dict[str, Any]) -> bool:
    identity = context["identity"]
    if any(observed.get(key) != identity[key] for key in MERGED_ACCEPTANCE_OBSERVED_IDENTITY_KEYS):
        return False
    if observed.get("blocker_fingerprint") != context["blocker_fingerprint"]:
        return False
    required = observed.get("required_acceptance")
    if not isinstance(required, list) or sorted(str(v) for v in required) != sorted(
        str(v) for v in identity["required_acceptance"]
    ):
        return False
    depends_on = observed.get("depends_on")
    if not isinstance(depends_on, list) or sorted(str(v) for v in depends_on) != context["depends_on"]:
        return False
    return True


MERGED_ACCEPTANCE_OBSERVATION_KEYS = (
    *MERGED_ACCEPTANCE_OBSERVED_IDENTITY_KEYS, "blocker_fingerprint", "required_acceptance", "depends_on",
)


def apply_chair_merged_acceptance_resume_action(
    config: dict[str, Any],
    status: dict[str, Any],
    parent: dict[str, Any],
    action: dict[str, Any],
    chair_reason: str,
) -> bool:
    """Explicit Chair decision bound to the one existing merged-acceptance gateway.

    Writes nothing itself: the Chair's observed snapshot (full merged
    identity, required_acceptance and depends_on, not just candidate_sha/
    generation/merge_sha) must match the current context here, and is handed
    to the gateway so its own re-read (and the board's locked re-check)
    cannot silently switch to a different branch/owner/reviewer/requiredkeys/
    depends_on tuple just because it reloaded fresh data.
    """
    if action.get("resume_basis") != MERGED_RUNTIME_ACCEPTANCE_READY or any(
        key not in MERGED_ACCEPTANCE_RESUME_ACTION_KEYS for key in action
    ):
        return False
    if action.get("resume_status") != "acceptance":
        return False
    context = merged_acceptance_resume_context(status, parent)
    if context is None or not merged_acceptance_observation_matches(context, action):
        return False
    observed = {key: action[key] for key in MERGED_ACCEPTANCE_OBSERVATION_KEYS}
    return apply_supervisor_merged_acceptance_resume(
        config, str(parent.get("id") or ""), chair_reason, chair_observation=observed
    )


def apply_supervisor_merged_acceptance_resume(
    config: dict[str, Any], task_id: str, reason: str, *, chair_observation: dict[str, Any] | None = None,
    verified_blockers: tuple[str, int] | None = None,
) -> bool:
    """Supervisor authority: return a blocked, already merged task to acceptance.

    Never invoked by a tick. The only Chair route is an explicit
    resume_parent_task with resume_basis=merged_runtime_acceptance_ready,
    whose observed snapshot (chair_observation) must still match this re-read.
    It only lets the original owner/reviewer record the remaining required
    evidence. A rejected resume leaves no board write and no Supervisor
    activity-log entry.
    """
    task_id = str(task_id or "").strip()
    reason = str(reason or "").strip()
    if not task_id or not reason:
        return False
    status = load_status(config)
    task_map = task_index_from_status(config, status)
    task = task_map.get(task_id)
    if task is None or str(task.get("status") or "").lower() != "blocked":
        return False
    dependency_done_statuses = {
        str(value).lower() for value in ready_dispatch_settings(config).get("dependency_done_statuses", ["done"])
    }
    if not dependencies_satisfied(task, task_map, dependency_done_statuses):
        return False
    if chair_observation is not None and verified_blockers is not None:
        return False
    context = merged_acceptance_resume_context(status, task, verified_blockers=verified_blockers)
    if context is None:
        return False
    if chair_observation is not None and not merged_acceptance_observation_matches(context, chair_observation):
        return False
    identity = context["identity"]
    message = brief_reason_text(f"Supervisor resumed merged acceptance: {reason}", max_length=280)
    result = run_task_board_command(
        config,
        "resume-blocked",
        [task_id, "acceptance", message],
        environ={
            "AI_NAME": "Supervisor",
            "TASK_RESUME_BASIS": MERGED_RUNTIME_ACCEPTANCE_READY,
            "TASK_RESUME_ACCEPTANCE_IDENTITY_JSON": json.dumps(identity),
            "TASK_RESUME_BLOCKER_FINGERPRINT": context["blocker_fingerprint"],
            "TASK_RESUME_OPEN_BLOCKER_COUNT": str(context["open_blockers"]),
            "TASK_RESUME_DEPENDS_ON_JSON": json.dumps(list(task.get("depends_on") or [])),
            "TASK_RESUME_DEPENDENCY_DONE_STATUSES": json.dumps(sorted(dependency_done_statuses)),
        },
    )
    if not result.ok:
        return False
    write_activity_log(
        config,
        {
            "type": "supervisor_merged_acceptance_resumed",
            "task_id": task_id,
            "resume_basis": MERGED_RUNTIME_ACCEPTANCE_READY,
            "candidate_sha": identity["candidate_sha"],
            "candidate_generation": identity["candidate_generation"],
            "merge_sha": identity["merge_sha"],
            "resume_status": "acceptance",
            "message": message,
        },
    )
    return True


def apply_chair_task_action(
    config: dict[str, Any],
    state: dict[str, Any],
    action: dict[str, Any],
    provider_report: dict[str, Any],
) -> bool:
    task_id = str(action.get("task_id") or "").strip()
    action_name = str(action.get("action") or "").strip()
    chair_reason = str(action.get("reason") or "").strip()
    requested_target = str(action.get("target_agent") or "").strip()
    if action_name == "resume_parent_task":
        return apply_chair_parent_resume_action(config, state, action)
    if action_name == "create_unblock_task":
        return create_chair_unblock_task(config, state, action, provider_report)
    if not task_id or action_name != "dispatch_now" or not chair_reason:
        return False

    status = load_status(config)
    task_map = task_index_from_status(config, status)
    task = task_map.get(task_id)
    if task is None:
        return False

    dispatch_plan = chair_dispatch_action_reason(config, task, task_map)
    if dispatch_plan is None:
        return False
    target_agent, dispatch_reason = dispatch_plan
    if requested_target and requested_target != target_agent:
        return False
    role = task_role_for_dispatch_reason(dispatch_reason)
    streak_key = failure_streak_key(task_id, role) if role else ""
    streak_record = failure_streak_registry(state).get(streak_key) if streak_key else None
    if task_waiting_on_chair_reassignment(state, task, reason=dispatch_reason, target_agent=target_agent):
        if not isinstance(streak_record, dict):
            return False
        # The chair has explicitly approved this dispatch action. Clear the
        # task-scoped guard that exists only to wait for that chair decision.
        streak_record["awaiting_chair"] = False
        streak_record["chair_cleared_at"] = utc_now()
        streak_record["chair_clear_reason"] = chair_reason

    agent_id = normalize_agent_id(target_agent)
    if agent_id not in (config.get("agents", {}) or {}):
        return False
    if is_agent_dispatch_paused(config, state, agent_id, provider_report=provider_report):
        return False

    _active_statuses = {str(value) for value in ready_dispatch_settings(config).get("active_worker_statuses", [])}
    _active_agents, active_task_agents = active_worker_indexes(state, _active_statuses)
    _pending_agents, pending_task_agents, pending_event_keys = outstanding_delivery_indexes(config, state)
    if (task_id, agent_id) in active_task_agents or (task_id, agent_id) in pending_task_agents:
        return False
    if pending_acceptance_review(task) and any(tid == task_id for tid, _ in active_task_agents | pending_task_agents):
        return False
    if not _failed_review_available(config, state, task, provider_report):
        return False
    if not task_is_dispatch_eligible_for_agent(task, target_agent):
        return False

    event = build_dispatch_event(task, target_agent, dispatch_reason, task_map)
    if not _enqueue_verified_dispatch_event(config, event, pending_event_keys=pending_event_keys):
        return False

    state.setdefault("seen_event_keys", {})[event["key"]] = utc_now()
    write_activity_log(
        config,
        {
            "type": "chair_task_action_applied",
            "task_id": task_id,
            "action": action_name,
            "dispatch_reason": dispatch_reason,
            "target_agent": target_agent,
            "message": f"Chairman triggered {dispatch_reason} for {task_id}: {chair_reason}",
        },
    )
    return True


def apply_chair_task_actions(
    config: dict[str, Any],
    state: dict[str, Any],
    payload: dict[str, Any],
    provider_report: dict[str, Any],
) -> bool:
    changed = False
    for action in payload.get("task_actions", []) or []:
        changed = apply_chair_task_action(config, state, action, provider_report) or changed
    return changed


def apply_chair_provider_action(
    config: dict[str, Any],
    state: dict[str, Any],
    action: dict[str, Any],
) -> bool:
    agent = str(action.get("agent") or "").strip()
    action_name = str(action.get("action") or "").strip()
    if not agent or action_name not in {"pause", "clear_pause"}:
        return False
    agent_id = normalize_agent_id(agent)
    if agent_id not in (config.get("agents", {}) or {}):
        return False
    reason = str(action.get("reason") or "").strip()
    if action_name == "pause":
        kind = str(action.get("kind") or "").strip()
        if kind not in {"auth", "quota", "capacity", "manual"} or not reason:
            return False
        if not chair_provider_pause_reason_is_actionable(kind, reason):
            write_activity_log(
                config,
                {
                    "type": "chair_provider_action_rejected",
                    "action": "pause",
                    "agent": display_name_for(config, agent_id),
                    "provider": agent_id,
                    "kind": kind,
                    "message": f"Rejected non-actionable chair pause reason: {reason}",
                },
            )
            return False
        reset_seconds = action.get("reset_seconds")
        existing = next(
            (
                entry
                for entry in provider_pause_registry(state).values()
                if isinstance(entry, dict) and entry.get("lane_id") == agent_id
            ),
            None,
        )
        if (
            isinstance(existing, dict)
            and reset_seconds is None
            and str(existing.get("kind") or "") == kind
            and str(existing.get("reason") or "") == reason
        ):
            return False
        if (
            isinstance(existing, dict)
            and reset_seconds is None
            and kind in {"quota", "capacity"}
            and str(existing.get("kind") or "") == kind
            and existing.get("resume_at") is not None
        ):
            existing["reason"] = reason
            write_activity_log(
                config,
                {
                    "type": "chair_provider_action_applied",
                    "action": "pause",
                    "agent": display_name_for(config, agent_id),
                    "provider": agent_id,
                    "kind": kind,
                    "message": (
                        f"Chairman updated {display_name_for(config, agent_id)} pause reason "
                        "while preserving existing resume_at."
                    ),
                },
            )
            return True
        pause_provider(state, agent_id, reason, kind=kind, reset_seconds=reset_seconds)
        write_activity_log(
            config,
            {
                "type": "chair_provider_action_applied",
                "action": "pause",
                "agent": display_name_for(config, agent_id),
                "provider": agent_id,
                "kind": kind,
                "message": f"Chairman paused {display_name_for(config, agent_id)}: {reason}",
            },
        )
        return True
    # A single clear targets every record for this lane. An earlier login
    # record must not hide a future reset on a different key.
    targets = [entry for key, entry in provider_pause_registry(state).items()
               if isinstance(entry, dict) and (key == agent_id or entry.get("lane_id") == agent_id)]
    for existing in targets:
        resume_at = existing.get("resume_at")
        if resume_at is not None and float(resume_at) > datetime.now(timezone.utc).timestamp():
            write_activity_log(
                config,
                {
                    "type": "chair_provider_action_rejected",
                    "action": "clear_pause",
                    "agent": display_name_for(config, agent_id),
                    "provider": agent_id,
                    "kind": existing.get("kind") or "unknown",
                    "message": (
                        f"Rejected premature clear_pause for {display_name_for(config, agent_id)}; "
                        "resume_at has not passed."
                    ),
                },
            )
            return False
        if str(existing.get("kind") or "") == "auth" and not reason:
            return False
    if targets:
        clear_provider_pause(state, agent_id)
        write_activity_log(
            config,
            {
                "type": "chair_provider_action_applied",
                "action": "clear_pause",
                "agent": display_name_for(config, agent_id),
                "provider": agent_id,
                "message": reason or f"Chairman cleared provider pause for {display_name_for(config, agent_id)}.",
            },
        )
        return True
    return False


def apply_chair_provider_actions(
    config: dict[str, Any],
    state: dict[str, Any],
    payload: dict[str, Any],
) -> bool:
    changed = False
    for action in payload.get("provider_actions", []) or []:
        changed = apply_chair_provider_action(config, state, action) or changed
    return changed


def _chair_review_active_worker(
    state: dict[str, Any],
    queue_event_id: str | None,
    active_statuses: set[str],
) -> dict[str, Any] | None:
    if not queue_event_id:
        return None
    for worker in state.get("workers", {}).values():
        if worker.get("queue_event_id") != queue_event_id:
            continue
        if str(worker.get("status") or "") in active_statuses:
            return worker
    return None


def refresh_chair_review_state(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any] | None,
) -> bool:
    """Follow up on the running chair review. Without a report its decision waits: it can move cards between lanes."""
    chair_state = state.setdefault("chair_review", {})
    active = chair_state.get("active_review")
    if not isinstance(active, dict):
        return False
    active_statuses = {str(value) for value in ready_dispatch_settings(config).get("active_worker_statuses", [])}
    queue_event_id = str(active.get("queue_event_id") or "")
    queue_events = state.get("queue", {}).get("events", {}) or {}
    record = queue_events.get(queue_event_id, {})
    active_worker = _chair_review_active_worker(state, queue_event_id, active_statuses)
    markdown_path = Path(str(active.get("markdown_path") or ""))
    json_path = Path(str(active.get("json_path") or ""))
    now = utc_now()

    current_pending_approvals = pending_approval_items(safe_load_approval_state(config))
    if str(active.get("reason") or "") != "approval_triage" and current_pending_approvals:
        message = "Chair review preempted because pending approvals require immediate approval_triage."
        if active_worker is not None:
            terminate_worker_pid(active_worker.get("pid"))
            active_worker["status"] = "superseded"
            active_worker["last_event_at"] = now
            active_worker["last_error"] = message
            finalize_queue_event_record(config, state, active_worker, "completed", message)
        chair_state["active_review"] = None
        chair_state["cooldown_until"] = None
        write_activity_log(
            config,
            {
                "type": "chair_review_preempted",
                "message": message,
                "target_agent": active.get("agent"),
                "queue_event_id": queue_event_id or None,
                "pending_approval_count": len(current_pending_approvals),
            },
        )
        return True

    def invalidate(reason: str, *, event_type: str = "chair_review_invalid_schema") -> bool:
        settings = chair_review_settings(config)
        streak = int(chair_state.get("failure_streak") or 0) + 1
        chair_state["failure_streak"] = streak
        chair_state["active_review"] = None
        # A failed review still consumed a cadence slot, and the watermark set at
        # dispatch already records that the chair looked. Setting the ordinary
        # cooldown here rather than clearing it is what governs retries: the
        # parallel backoff field this replaces existed only to compensate for an
        # urgency rule that could never be satisfied.
        retry_after = (
            datetime.now(timezone.utc)
            + timedelta(seconds=float(settings.get("cooldown_seconds", 900)))
        ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        chair_state["cooldown_until"] = retry_after
        write_activity_log(
            config,
            {
                "type": event_type,
                "message": reason,
                "target_agent": active.get("agent"),
                "queue_event_id": queue_event_id or None,
                "failure_streak": streak,
                "retry_after": retry_after,
            },
        )
        if streak >= int(settings.get("failure_streak_threshold", 2)):
            # Escalation signal. Nothing consumed the per-failure events, so a
            # chair stuck in a retry loop was indistinguishable from an idle one
            # in every dashboard and probe that watches this control plane.
            write_activity_log(
                config,
                {
                    "type": "chair_review_failure_streak",
                    "message": (
                        f"Chair review has failed {streak} consecutive times ({event_type}); "
                        f"backing off until {retry_after}."
                    ),
                    "target_agent": active.get("agent"),
                    "failure_streak": streak,
                    "retry_after": retry_after,
                },
            )
        return True

    if json_path.exists():
        if provider_report is None:
            return False
        # The decision packet is model output, so malformed JSON is an ordinary
        # bad review — the same thing `validate_chair_review_payload` already
        # reports — not a reason to take the supervisor down. Letting the
        # decoder escape here killed the process on startup, and because the
        # file is read again on every restart, systemd exhausted its restart
        # budget and the fleet stopped for nine hours.
        try:
            payload = load_json(json_path, default=None)
        except json.JSONDecodeError as exc:
            payload = None
            malformed_reason: str | None = f"decision packet is not valid JSON: {exc}"
        else:
            malformed_reason = None
        payload = normalize_chair_review_payload_defaults(config, payload)
        payload = normalize_chair_review_payload_for_reason(
            payload,
            reason=str(active.get("reason") or ""),
            config=config,
            status=load_status(config),
        )
        error = malformed_reason or validate_chair_review_payload(payload)
        if not error and isinstance(payload, dict):
            error = validate_chair_review_context(
                payload,
                reason=str(active.get("reason") or ""),
                approval_state=safe_load_approval_state(config),
                config=config,
                status=load_status(config),
            )
        missing_outputs = missing_declared_outputs(active.get("target_files") or [markdown_path, json_path])
        if missing_outputs:
            error = error or "declared output missing: " + ", ".join(missing_outputs)
        if error:
            if missing_outputs and active_worker is not None and pid_is_alive(active_worker.get("pid")):
                # The decision packet and the Markdown report are two separate
                # writes from one still-running worker; a real review has taken
                # 23+ seconds between them and still produced a valid pair
                # (claude2 121818, JSON 12:19:21.507 -> MD 12:19:44.868, applied
                # 12:19:58). Killing a genuinely alive worker on a fixed
                # JSON-mtime age punished it for not having finished yet. Its
                # own lifecycle -- stall/reap/TTL, pending-approval preemption
                # above -- is what decides whether it is actually stuck.
                # Only an incomplete pair waits: once both files exist, a
                # malformed or invalid packet is final and fails immediately.
                return False
            if active_worker is not None:
                terminate_worker_pid(active_worker.get("pid"))
                active_worker["status"] = "failed"
                active_worker["last_event_at"] = utc_now()
                active_worker["last_error"] = f"Chair review output invalid: {error}"
                finalize_queue_event_record(config, state, active_worker, "failed", active_worker["last_error"])
                write_activity_log(
                    config,
                    {
                        "type": "chair_review_invalid_worker_terminated",
                        "message": active_worker["last_error"],
                        "target_agent": active.get("agent"),
                        "worker_run_id": active_worker.get("run_id"),
                        "queue_event_id": queue_event_id or None,
                    },
                )
            return invalidate(f"Chair review output invalid for {active.get('agent')}: {error}")
        changed = False
        changed = apply_chair_approval_actions(config, payload) or changed
        changed = apply_chair_provider_actions(config, state, payload) or changed
        changed = apply_chair_reassignment_actions(config, state, payload, provider_report) or changed
        changed = apply_chair_task_actions(config, state, payload, provider_report) or changed
        chair_state["last_review_at"] = now
        chair_state["last_reviewer"] = active.get("agent")
        chair_state["last_reason"] = active.get("reason")
        chair_state["last_decision"] = payload
        chair_state["failure_streak"] = 0
        # Approvals bypass the cooldown as fresh signals, so a successful one must
        # neither extend nor clear it: extending let back-to-back approvals starve
        # an already-due blocked_task_triage, and clearing would drop a live failure backoff.
        if str(active.get("reason") or "") != "approval_triage":
            chair_state["cooldown_until"] = (
                datetime.now(timezone.utc) + timedelta(seconds=float(chair_review_settings(config).get("cooldown_seconds", 900)))
            ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        chair_state["active_review"] = None
        write_activity_log(
            config,
            {
                "type": "chair_review_applied",
                "message": f"Applied chairman review from {active.get('agent')} ({active.get('reason')}).",
                "target_agent": active.get("agent"),
                "queue_event_id": queue_event_id or None,
            },
        )
        return True or changed

    if active_worker is not None:
        return False
    if not queue_event_id or queue_event_id not in queue_events:
        return invalidate(
            f"Chair review from {active.get('agent')} lost its queue event before completion.",
            event_type="chair_review_lost_queue_event",
        )
    if record.get("status") not in {"completed", "failed"}:
        return False
    return invalidate(
        f"Chair review from {active.get('agent')} finished without producing the required JSON report.",
        event_type="chair_review_missing_output",
    )


_CARD_PRIORITY_RANKS: dict[str, int] = {
    "P0": 0,
    "P1": 1,
    "P2": 2,
    "P3": 3,
    "P4": 4,
}
_DEFAULT_CARD_PRIORITY_RANK = _CARD_PRIORITY_RANKS["P2"]


def _task_card_priority_rank(task: dict[str, Any]) -> int:
    raw = task.get("priority")
    if not isinstance(raw, str):
        return _DEFAULT_CARD_PRIORITY_RANK
    return _CARD_PRIORITY_RANKS.get(raw.strip().upper(), _DEFAULT_CARD_PRIORITY_RANK)


def _note_missing_write_scope(config: dict[str, Any], seen: dict[str, Any], task: Mapping[str, Any]) -> bool:
    """Say once per card version why a ready card is not being dispatched."""
    key = f"{task.get('id')}:write_scope_missing:{task.get('write_scope_version') or 0}"
    if key in seen:
        return False
    seen[key] = utc_now()
    write_activity_log(
        config,
        {
            "type": "dispatch_blocked_missing_write_scope",
            "task_id": task.get("id"),
            "target_agent": task.get("owner"),
            "message": (
                "Not dispatched: the card can write but declares no write_scopes, which landing would treat as "
                "every path. Assign write_scopes, or set mutates_canonical=false for a report."
            ),
        },
    )
    return True


def _note_unsettled_delivery(
    config: dict[str, Any], seen: dict[str, Any], task: Mapping[str, Any], run_id: str,
) -> bool:
    """Say once which delivery keeps a ready card waiting, and how to close it."""
    key = f"{task.get('id')}:delivery_unsettled:{run_id}"
    if key in seen:
        return False
    seen[key] = utc_now()
    write_activity_log(
        config,
        {
            "type": "dispatch_blocked_unsettled_delivery",
            "task_id": task.get("id"),
            "target_agent": task.get("owner"),
            "worker_run_id": run_id,
            "message": (
                f"Not dispatched: delivery {run_id} was handed out and nobody reported its end, so its reader may "
                f"still be writing; {settle_delivery_hint(run_id, '<task>')}."
            ),
        },
    )
    return True


def dispatch_ready_tasks(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any] | None = None,
) -> bool:
    settings = ready_dispatch_settings(config)
    if not settings.get("enabled", True):
        return False
    if disk_guard_dispatch_blocked(config, state):
        return note_dispatch_blocked_by_disk_guard(config, state, "ready_dispatcher")

    status = _load_dispatch_board(config)
    if status is None:
        return False
    schema = config.get("schema", {})
    tasks_path = schema.get("tasks_path", "tasks")
    task_id_field = schema.get("task_id_field", "id")
    owner_field = schema.get("assignee_field", "owner")
    reviewer_field = schema.get("reviewer_field", "reviewer")

    tasks = [task for task in status.get(tasks_path, []) if task.get(task_id_field)]
    task_map = {task.get(task_id_field): task for task in tasks}
    domain_policy = ReadyDispatchPolicy.from_config(config)
    active_statuses = set(ACTIVE_RUNTIME_STATUSES)
    max_dispatches_per_tick = max(1, int(settings.get("max_dispatches_per_tick", 4)))
    provider_report = load_provider_report(config) if provider_report is None else provider_report

    agent_ids = list(config.get("agents", {}).keys())
    dispatcher_state = state.setdefault("ready_dispatcher", {})
    start_cursor = 0
    if agent_ids:
        try:
            start_cursor = int(dispatcher_state.get("next_agent_cursor", 0)) % len(agent_ids)
        except (TypeError, ValueError):
            start_cursor = 0
    ordered_agent_ids = agent_ids[start_cursor:] + agent_ids[:start_cursor]
    active_agents, active_task_agents = active_worker_indexes(state, active_statuses)
    pending_agents, pending_task_agents, pending_event_keys = outstanding_delivery_indexes(config, state)
    active_agent_counts = active_worker_agent_counts(state, active_statuses)
    pending_agent_counts = outstanding_delivery_agent_counts(config, state)
    busy_task_ids = {task_id for task_id, _ in active_task_agents | pending_task_agents}
    agent_loads = agent_dispatch_loads(config, state, active_statuses)
    helper_settings = helper_claim_settings(config)
    seen = state.setdefault("seen_event_keys", {})
    unaccounted = _unaccounted_deliveries(*_own_records(state, {}, {}), {}, {}, task_map)
    changed = False
    dispatches = 0
    last_dispatched_agent_id: str | None = None

    def record_pending_dispatch(agent_id: str, target_agent: str, task_id: str, reason: str, event_key: str) -> None:
        seen[event_key] = utc_now()
        pending_event_keys.add(event_key)
        pending_agents.add(agent_id)
        pending_task_agents.add((task_id, agent_id))
        busy_task_ids.add(task_id)
        pending_agent_counts[agent_id] = pending_agent_counts.get(agent_id, 0) + 1
        priority = dispatch_reason_priority(reason)
        if priority is not None:
            agent_loads.setdefault(target_agent, []).append(priority)

    # Dispatch in rounds so one busy lane cannot consume the whole tick budget
    # before other eligible lanes get a chance to claim their next review/owner task.
    while dispatches < max_dispatches_per_tick:
        idle_agent_names: list[str] = []
        for agent_id in ordered_agent_ids:
            display_name = display_name_for(config, agent_id)
            lane_capacity = max_tasks_per_agent_for_lane(settings, agent_id)
            lane_load = active_agent_counts.get(agent_id, 0) + pending_agent_counts.get(agent_id, 0)
            if (
                display_name
                and lane_load < lane_capacity
                and not display_name_is_legacy_alias(display_name)
                and not is_agent_dispatch_paused(config, state, agent_id, provider_report=provider_report)
            ):
                idle_agent_names.append(display_name)

        round_progress = False
        for agent_id in ordered_agent_ids:
            if dispatches >= max_dispatches_per_tick:
                break
            lane_capacity = max_tasks_per_agent_for_lane(settings, agent_id)
            lane_load = active_agent_counts.get(agent_id, 0) + pending_agent_counts.get(agent_id, 0)
            if lane_load >= lane_capacity:
                continue
            if is_agent_dispatch_paused(config, state, agent_id, provider_report=provider_report):
                continue

            target_agent = display_name_for(config, agent_id)
            if not target_agent or display_name_is_legacy_alias(target_agent):
                continue
            candidates: list[tuple[int, int, int, dict[str, Any], str]] = []
            helper_claim_queued = False
            for index, task in enumerate(tasks):
                task_id = str(task.get(task_id_field) or "")
                if not task_id:
                    continue
                task_status = str(task.get("status") or "").lower()
                task_owner = task.get(owner_field)
                task_reviewer = task.get(reviewer_field)

                if (task_id, agent_id) in active_task_agents or (task_id, agent_id) in pending_task_agents:
                    continue
                if _ready_dispatch_must_wait(state, task_id, task, task_map, target_agent, busy_task_ids):
                    continue
                if task.get("non_dispatchable") or task.get("dispatch_hold_reason"):
                    continue
                if not task_is_dispatch_eligible_for_agent(task, target_agent):
                    continue
                if task_status in {"backlog", "todo", "in_progress"} and _write_scope_is_missing(task, task_map):
                    if task_owner == target_agent:
                        changed = _note_missing_write_scope(config, seen, task) or changed
                    continue
                if task_status in {"backlog", "todo", "in_progress"} and task.get("mutates_canonical") is not False:
                    # Queueing it would only occupy the lane until someone reports the old delivery.
                    held_by = _delivery_in_the_way(unaccounted, task_id, task, task_map)
                    if held_by:
                        if task_owner == target_agent:
                            changed = _note_unsettled_delivery(config, seen, task, held_by) or changed
                        continue

                normalized_task = {
                    **task,
                    "id": task_id,
                    "owner": task_owner,
                    "reviewer": task_reviewer,
                }
                decision = _ready_dispatch_target(
                    normalized_task,
                    task_map,
                    domain_policy,
                )
                if decision is not None and decision.target_agent != target_agent:
                    decision = None
                reason = decision.reason.value if decision is not None else None
                priority = dispatch_reason_priority(reason)

                if reason and task_waiting_on_chair_reassignment(state, task, reason=reason, target_agent=target_agent):
                    continue

                helper_claim_allowed_statuses = {str(v).lower() for v in helper_settings.get("task_statuses", ["backlog", "todo", "in_progress", "review"])}
                helper_claim_plan = None
                if (
                    task_status in helper_claim_allowed_statuses
                    and task_id not in busy_task_ids
                    and not task_waiting_on_chair_reassignment(state, task, reason=reason or "", target_agent=target_agent)
                ):
                    helper_claim_plan = proactive_claim_plan_for_idle_agent(
                        config,
                        task=task,
                        task_map=task_map,
                        idle_agent_name=target_agent,
                        idle_agent_names=idle_agent_names,
                        agent_loads=agent_loads,
                        helper_settings=helper_settings,
                        state=state,
                    )

                if helper_claim_plan:
                    helper_message = (
                        f"Availability-first reassignment: {helper_claim_plan['claim_agent']} claimed "
                        f"{task_id} while {helper_claim_plan['assigned_agent']} was unavailable or occupied."
                    )
                    if persist_task_reassignment(
                        config,
                        task_id=task_id,
                        new_owner=helper_claim_plan["new_owner"],
                        new_reviewer=helper_claim_plan["new_reviewer"],
                        message=helper_message,
                        handoff_to=helper_claim_plan["handoff_to"],
                        handoff_from=helper_claim_plan["handoff_from"],
                    ):
                        task[owner_field] = helper_claim_plan["new_owner"]
                        task[reviewer_field] = helper_claim_plan["new_reviewer"]
                        task["last_update"] = utc_now()
                        task["next"] = helper_message
                        # Anti-flap: record a reassignment guard so this task cannot be
                        # availability-stolen straight back off the lane it was just handed
                        # to. Without this, claude/claude2/codex/codex2 ping-pong the same
                        # task every tick, each cutting a fresh empty `{agent}/{task}` branch
                        # off the same base SHA — the duplicate-branch thrash + stranded work.
                        # The chair reassignment path already records this guard (see
                        # create_chair_unblock flow); the proactive path was the gap. The
                        # planner honours it at proactive_claim_plan_for_idle_agent's
                        # chair_reassignment_guard_active() check.
                        remember_chair_reassignment_guard(
                            config,
                            state,
                            task_id=task_id,
                            role=helper_claim_plan["claim_role"],
                            from_agent=helper_claim_plan["handoff_from"],
                            to_agent=helper_claim_plan["handoff_to"],
                        )
                        claim_reason = helper_claim_plan["reason"]
                        if (config.get("paths") or {}).get("status_file"):
                            _status_path = config_path(config, "status_file")
                            if _status_path.exists():
                                _live_after = task_index_from_status(config, load_status(config)).get(task_id)
                                if (
                                    _live_after is not None
                                    and _live_after.get(owner_field) == helper_claim_plan["new_owner"]
                                    and _live_after.get(reviewer_field) == helper_claim_plan["new_reviewer"]
                                    and _live_after.get("last_update")
                                ):
                                    task["last_update"] = _live_after["last_update"]
                        event = build_dispatch_event(task, target_agent, claim_reason, task_map)
                        if _enqueue_verified_dispatch_event(
                            config,
                            event,
                            pending_event_keys=pending_event_keys,
                            reassigned_fields={
                                owner_field: task[owner_field],
                                reviewer_field: task[reviewer_field],
                                "last_update": task["last_update"],
                            },
                        ):
                            record_pending_dispatch(agent_id, target_agent, task_id, claim_reason, event["key"])
                            changed = True
                            round_progress = True
                            helper_claim_queued = True
                            last_dispatched_agent_id = agent_id
                            dispatches += 1
                            write_activity_log(
                                config,
                                {
                                    "type": "task_proactive_rebalanced",
                                    "task_id": task_id,
                                    "message": helper_message,
                                    "from_owner": task_owner,
                                    "to_owner": helper_claim_plan["new_owner"],
                                    "from_reviewer": task_reviewer,
                                    "to_reviewer": helper_claim_plan["new_reviewer"],
                                    "claim_role": helper_claim_plan["claim_role"],
                                },
                            )
                            console_log(
                                f"availability-first claim: task={task_id} role={helper_claim_plan['claim_role']} to={target_agent}",
                                quiet=SUPERVISOR_LOG_QUIET,
                            )
                            break

                if reason is None or priority is None:
                    continue
                if not _failed_review_available(config, state, task, provider_report):
                    continue

                event = build_dispatch_event(task, target_agent, reason, task_map)
                if event["key"] in pending_event_keys:
                    continue
                candidates.append((priority, _task_card_priority_rank(task), index, task, reason))

            if helper_claim_queued:
                continue

            candidates.sort(key=lambda item: (item[0], item[1], item[2]))
            if not candidates:
                continue
            _priority, _card_priority, _index, task, reason = candidates[0]
            task_id = str(task.get(task_id_field) or "")
            event = build_dispatch_event(task, target_agent, reason, task_map)
            if _enqueue_verified_dispatch_event(config, event, pending_event_keys=pending_event_keys):
                record_pending_dispatch(agent_id, target_agent, task_id, reason, event["key"])
                changed = True
                round_progress = True
                last_dispatched_agent_id = agent_id
                dispatches += 1

        if not round_progress:
            break

    if agent_ids:
        if last_dispatched_agent_id is not None:
            dispatcher_state["next_agent_cursor"] = (agent_ids.index(last_dispatched_agent_id) + 1) % len(agent_ids)
        else:
            dispatcher_state["next_agent_cursor"] = start_cursor

    return changed


def _has_any_dispatchable_lane(
    config: dict[str, Any],
    state: dict[str, Any],
    provider_report: dict[str, Any] | None = None,
) -> bool:
    settings = ready_dispatch_settings(config)
    report = load_provider_report(config) if provider_report is None else provider_report
    for agent_id, agent in (config.get("agents", {}) or {}).items():
        configured_display_name = str(agent.get("display_name") or agent.get("name") or agent_id).strip()
        if not configured_display_name or display_name_is_legacy_alias(configured_display_name):
            continue
        normalized = normalize_agent_id(agent_id)
        if is_agent_dispatch_paused(config, state, normalized, provider_report=report):
            continue
        if not agent_supports_auto_delivery(config, report, normalized):
            continue
        if max_tasks_per_agent_for_lane(settings, normalized) <= 0:
            continue
        return True
    return False


def break_full_deadlock(
    config: dict[str, Any],
    state: dict[str, Any],
    status: dict[str, Any],
    provider_report: dict[str, Any] | None = None,
) -> bool:
    """Last-resort recovery when no worker occupies a slot and no runnable queue
    event remains (suspended approval bindings are retained, and an event held by a pause
    of its lane waits for this very recovery), backlog remains, and either
    - chairman review is blocked for lack of a dispatch-capable lane
    - provider pauses are present while no dispatch-capable lane is available.

    Forces a fresh recovery probe and clears auth pauses the probe now reports
    healthy. Login readiness does not establish quota recovery, so quota pauses
    remain. If nothing recovers, raises a loud operator-attention
    escalation instead of sitting silently at zero workers. Rate-limited by a
    cooldown so genuinely dead lanes are not thrashed."""
    settings = config.get("supervisor", {})
    if not settings.get("deadlock_breaker_enabled", True):
        return False
    recovery = state.get("deadlock_recovery", {})
    if recovery.get("operator_attention") and _has_any_dispatchable_lane(
        config, state, provider_report=provider_report
    ):
        recovery.pop("operator_attention")
        write_activity_log(config, {
            "type": "deadlock_recovered",
            "message": "A lane is dispatchable again; cleared stale all-lanes-paused attention.",
        })
        return True
    active_statuses = {str(v) for v in ready_dispatch_settings(config).get("active_worker_statuses", [])}
    active_agents, _ = active_worker_indexes(state, active_statuses & OCCUPIED_WORKER_STATUSES)
    if active_agents:
        return False
    queue_events = state.get("queue", {}).get("events", {})
    waiting_events = active_worker_queue_event_ids(state, {"suspended_approval"}) | {
        event_id for event_id, record in _dict_records(queue_events).items()
        if record.get("status") == "waiting_capacity" and record.get("blocked_reason") == "resource_admission:provider_paused"
    }
    if any(event_id not in waiting_events for event_id in queue_events):
        return False

    chair_blocked = bool(state.get("chair_review", {}).get("blocked"))
    if not chair_blocked:
        if not active_provider_pause_records(state):
            return False
        if _has_any_dispatchable_lane(config, state, provider_report=provider_report):
            return False

    if not _has_dispatchable_backlog(status):
        return False
    rec = state.setdefault("deadlock_recovery", {})
    cooldown = float(settings.get("deadlock_breaker_cooldown_seconds", 1800))
    last_attempt = parse_runtime_timestamp(rec.get("last_attempt_at"))
    now = datetime.now(timezone.utc)
    if last_attempt is not None and (now - last_attempt).total_seconds() < cooldown:
        return False
    rec["last_attempt_at"] = utc_now()
    if chair_blocked:
        console_log(
            "FULL DEADLOCK detected (0 occupied worker slots, no runnable queue event, chair review "
            "blocked, backlog pending) - forcing recovery probe",
            quiet=False,
        )
    else:
        console_log(
            "FULL DEADLOCK detected (0 occupied worker slots, no runnable queue event, paused lanes present, "
            "no chair review blocked marker, backlog pending) - forcing recovery probe",
            quiet=False,
        )
    fresh_report = _force_recovery_probe(config)
    paused = sorted(
        {
            str(entry.get("lane_id") or key)
            for key, entry in provider_pause_registry(state).items()
            if isinstance(entry, dict)
        }
    )
    recovered = [
        agent_id
        for agent_id in paused
        if any(
            isinstance(entry, dict)
            and str(entry.get("lane_id") or key) == agent_id
            and str(entry.get("kind") or "") == "auth"
            for key, entry in provider_pause_registry(state).items()
        )
        and _lane_probe_healthy(config, fresh_report, agent_id) is True
    ]
    for agent_id in recovered:
        clear_provider_pause(state, agent_id, auth_only=True)
    if recovered:
        rec.pop("operator_attention", None)
        console_log(f"deadlock breaker cleared lanes {recovered} via fresh healthy probe", quiet=False)
        write_activity_log(config, {
            "type": "deadlock_recovered",
            "message": f"Full-deadlock recovery cleared paused lanes {recovered} after a healthy probe.",
            "agents": recovered,
        })
        return True
    prior = rec.get("operator_attention") or {}
    rec["operator_attention"] = {
        "since": prior.get("since") or utc_now(),
        "reason": "All lanes paused and none auto-recoverable (probe unhealthy). "
                  "Manual fix needed: re-login auth lanes and/or restore quota.",
        "paused": paused,
    }
    console_log(
        "OPERATOR ATTENTION REQUIRED: full orchestrator deadlock and no lane is "
        f"auto-recoverable. Paused lanes: {paused}",
        quiet=False,
    )
    write_activity_log(config, {
        "type": "operator_attention_required",
        "message": "Full orchestrator deadlock: 0 workers, all lanes paused, none auto-recoverable.",
        "paused": paused,
    })
    return True


def trim_worker_history_with_evidence(state: dict[str, Any], max_entries: int) -> None:
    """Limit worker history without forgetting a live process or an unconsumed result."""
    before = dict(state.get("workers") or {})
    trim_worker_history(state, max_entries)
    retain_evicted_workers(state, before)


def supervisor_tick_ports() -> SupervisorTickPorts:
    return SupervisorTickPorts(
        utc_now=utc_now,
        current_pid=os.getpid,
        notify=_sd_notify,
        load_runtime_state=load_runtime_state,
        save_runtime_state=save_runtime_state,
        refresh_control_plane_summary=refresh_control_plane_summary,
        load_status=load_status,
        load_provider_report=load_provider_report,
        safe_load_approval_state=safe_load_approval_state,
        ensure_candidate_lifecycle_migration=ensure_candidate_lifecycle_migration,
        write_supervisor_pid=write_supervisor_pid,
        write_activity_log=write_activity_log,
        console_log=console_log,
        desired_focus_mode=desired_focus_mode_from_status,
        update_mode_metadata=update_supervisor_mode_metadata,
        reap_finished_children=reap_finished_children,
        maintain_disk_guard=maintain_disk_guard,
        expire_provider_pauses=expire_provider_pauses,
        prune_stale_approvals=prune_stale_approvals,
        run_scan=run_scan,
        poll_workers=poll_workers,
        resume_approved_workers=resume_approved_workers,
        relaunch_due_workers=relaunch_due_workers,
        cleanup_inactive_worker_worktrees=cleanup_inactive_worker_worktrees,
        reconcile_queue_records=reconcile_queue_records,
        prune_event_queue=prune_event_queue,
        prune_completed_dispatch_pauses=prune_completed_dispatch_pauses,
        prune_unmatched_provider_pauses=prune_unmatched_provider_pauses,
        prune_failure_streaks=prune_failure_streaks,
        refresh_chair_review_state=refresh_chair_review_state,
        ensure_planning_baton_dispatch=ensure_planning_baton_dispatch,
        queue_chair_review=queue_chair_review,
        break_full_deadlock=break_full_deadlock,
        dispatch_ready_tasks=dispatch_ready_tasks,
        process_queue=process_queue,
        sync_github_bus=sync_github_bus,
        trim_worker_history=trim_worker_history_with_evidence,
        trim_seen_events=trim_seen_events,
        log_runtime_summary=log_runtime_summary,
    )


class SupervisorTickFailureLimit(Exception):
    """Raised when consecutive ticks fail and the loop should stop deliberately."""


def _record_tick_failure(
    config: dict[str, Any], exc: BaseException, *, consecutive: int, limit: int
) -> None:
    """Log a failed tick loudly enough to diagnose without stopping the fleet."""
    detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    console_log(
        f"supervisor tick failed ({consecutive}/{limit}): {type(exc).__name__}: {exc}",
        quiet=False,
    )
    console_log(detail.rstrip(), quiet=False)
    try:
        write_activity_log(
            config,
            {
                "type": "supervisor_tick_failed",
                "message": f"{type(exc).__name__}: {exc}",
                "consecutive_failures": consecutive,
                "failure_limit": limit,
                "traceback": detail[-4000:],
            },
        )
    except Exception:  # noqa: BLE001 - logging the failure must not mask it
        pass


def run_once(
    config: dict[str, Any],
    *,
    watch: bool,
    replay: bool = False,
    quiet: bool = False,
    verbose: bool = False,
    once: bool = False,
    manage_pid_file: bool = True,
) -> bool:
    result = SupervisorTickRunner(supervisor_tick_ports()).run(
        config,
        SupervisorTickOptions(
            watch=watch,
            replay=replay,
            quiet=quiet,
            verbose=verbose,
            once=once,
            manage_pid_file=manage_pid_file,
        ),
    )
    return result.changed


def main() -> int:
    global SUPERVISOR_LOG_QUIET
    args = parse_args()
    SUPERVISOR_LOG_QUIET = args.quiet
    config = load_config(args.config)
    manage_pid_file = not args.once
    if manage_pid_file:
        terminate_older_supervisors(config)
        atexit.register(clear_supervisor_pid, config)
        install_supervisor_signal_handlers()
        write_supervisor_pid(config)
    poll_interval = args.poll_interval or float(config.get("supervisor", {}).get("poll_interval_seconds", 2.0))
    console_log(
        f"starting supervisor pid={os.getpid()} poll_interval={poll_interval:.1f}s config={args.config}",
        quiet=args.quiet,
    )
    # A tick touches every subsystem and reads files written by models, workers
    # and other tools. Letting one unexpected exception leave this loop made the
    # fleet's availability equal to the least robust line on that path: a single
    # malformed decision packet stopped dispatch for nine hours, because the file
    # was re-read on each restart until systemd gave up retrying.
    #
    # Contain a failed tick and keep going, but do not spin in the dark: if
    # nothing has succeeded for `tick_failure_limit` ticks in a row, stop on
    # purpose with a reason, which is diagnosable in a way a crash loop is not.
    failure_limit = max(
        1, int(config.get("supervisor", {}).get("tick_failure_limit", 10))
    )
    consecutive_failures = 0

    def guarded_tick(**kwargs: Any) -> None:
        nonlocal consecutive_failures
        try:
            run_once(config, **kwargs)
        except (SupervisorShutdown, KeyboardInterrupt):
            raise
        except Exception as exc:  # noqa: BLE001 - one bad tick must not stop the fleet
            consecutive_failures += 1
            _record_tick_failure(
                config, exc, consecutive=consecutive_failures, limit=failure_limit
            )
            if consecutive_failures >= failure_limit:
                raise SupervisorTickFailureLimit(
                    f"{consecutive_failures} consecutive supervisor ticks failed; "
                    f"last error: {type(exc).__name__}: {exc}"
                ) from exc
        else:
            consecutive_failures = 0

    try:
        guarded_tick(
            watch=not args.no_watch,
            replay=args.replay,
            quiet=args.quiet,
            verbose=args.verbose,
            once=args.once,
            manage_pid_file=manage_pid_file,
        )
        if args.once:
            return 0
        while True:
            time.sleep(poll_interval)
            guarded_tick(
                watch=not args.no_watch,
                replay=False,
                quiet=args.quiet,
                verbose=args.verbose,
                once=False,
                manage_pid_file=True,
            )
    except SupervisorShutdown as exc:
        console_log(f"stopping supervisor after {exc.reason}", quiet=args.quiet)
        suspend_supervisor_signal_handlers()
        mark_supervisor_stopped(config, reason=exc.reason, signum=exc.signum, terminate_workers=True)
        return 128 + exc.signum
    except SupervisorTickFailureLimit as exc:
        console_log(f"stopping supervisor: {exc}", quiet=False)
        try:
            write_activity_log(
                config,
                {"type": "supervisor_tick_failure_limit", "message": str(exc)},
            )
        except Exception:  # noqa: BLE001
            pass
        return 1
    finally:
        if manage_pid_file:
            clear_supervisor_pid(config)


if __name__ == "__main__":
    raise SystemExit(main())
