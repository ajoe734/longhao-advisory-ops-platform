from __future__ import annotations

import errno
import gzip
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import threading
import unicodedata
import uuid
import zlib
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import AbstractSet, Any, Callable, Iterable, Iterator, Mapping, Sequence

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None

from branch_routing import route_task
from common import activity_log_archive_dir, deep_merge, hold_jsonl_lock, normalize_agent_id
from control_plane.domain.dispatch_policy import (
    CardNotNamed,
    card_of_lease,
    cards_named_in,
    cards_of_lease,
    claims_write_scopes,
    in_control_mode,
    is_failed_evidence_request,
    lands_on_a_branch,
    lease_occupies_card,
    review_allows_current_merge,
    task_given_to,
    task_given_to_run,
)
from control_plane.domain.handoff_context import validate_next_text
from control_plane.domain.worker_lifecycle import (
    TERMINAL_WORKER_STATUSES,
    is_active_worker,
    is_terminal_worker,
)
from control_plane.infra.approval_repo import ApprovalRepository
from control_plane.infra.runtime_repo import (
    delivery_is_unsettled,
    delivery_receipt,
    end_is_unknown,
    has_forgotten_runs,
    is_inbox_delivery,
    launch_record_path,
    name_is_shared,
    names_of_run,
    owner_is_unknown,
    read_state_document,
    receipt_is_ending,
    refuse_incomplete_state,
    worker_delivery_unverified,
    run_was_dropped,
    runtime_state_lock,
    state_file_existed,
    state_file_fault,
    worker_workspace_paths,
    worktrees_of_attempt,
)
from control_plane.infra.task_board_repo import card_id_problem, parse_single_object, refuse_ambiguous_cards
from control_plane.infra.worktree_maintenance import _pid_is_alive, active_worker_workspace_roots


TRANSFER_WRITE_SCOPE_COMMAND = "transfer-write-scope"
TRANSFER_PAYLOAD_ENV = "WRITE_SCOPE_TRANSFER_JSON"
# Set to 1 on ``progress`` to record it as the end of the delivery named by ORCH_RUN_ID.
DELIVERY_FINAL_ENV = "WORKER_DELIVERY_FINAL"
PENDING_AUDIT_SIDECAR_NAME = ".write-scope-transfer-pending-audit.json"

CLOSED_TASK_STATUSES = frozenset({"done", "superseded"})
ALLOWED_SOURCE_STATUSES = frozenset({"backlog", "todo", "blocked", "acceptance"})
ALLOWED_TARGET_STATUSES = frozenset({"backlog", "todo", "blocked", "in_progress"})
NON_WRITABLE_TASK_CLASSES = frozenset({"report", "verification", "audit", "analysis"})
WRITABLE_TASK_CLASSES = frozenset({"implementation", "documentation", "unblock", "release"})
PROTECTED_WRITE_SCOPE_FIELDS = frozenset({"write_scope_version", "write_scope_transfer_history"})
TERMINAL_APPROVAL_STATUSES = frozenset({"resolved", "approved", "denied", "expired", "cancelled", "timeout"})
PENDING_TASK_APPROVAL_FIELDS = (
    "pending_approval",
    "pending_review_decision",
    "approval_binding",
    "review_binding",
)
ALLOWED_PAYLOAD_KEYS = frozenset(
    {
        "scopes",
        "expected_source_version",
        "expected_target_version",
        "remaining_scopes",
        "transfer_id",
    }
)
_GLOB_CHARS = frozenset({"*", "?", "["})
_FULL_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_COMMIT_TASK_ID_LINE_RE = re.compile(r"^Task-ID:[ \t]*(.*)$", re.IGNORECASE | re.MULTILINE)
_COMMIT_AGENT_LINE_RE = re.compile(r"^LLM-Agent:[ \t]*(.*)$", re.IGNORECASE | re.MULTILINE)
_REPO_DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "config" / "project.config.json"
_RELAY_TOOL = Path(__file__).resolve().parents[2] / "bin" / "cloud_relay_tool.py"


def _iso_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _is_valid_full_sha(value: str) -> bool:
    return bool(_FULL_SHA_RE.fullmatch(value))


def _assert_task_can_hold_write_scopes(
    task: Mapping[str, Any],
    *,
    context: str,
    require_explicit: bool = False,
) -> None:
    tid = str(task.get("id") or "<unknown>").strip()
    has_mutates = "mutates_canonical" in task
    mutates = task.get("mutates_canonical")
    has_class = "task_class" in task
    raw_class = task.get("task_class")
    norm_class = raw_class.strip().lower() if isinstance(raw_class, str) else ""

    if require_explicit:
        # The board's own rule is "canonical unless false": older cards omit the key.
        # An explicit null, or a class nobody recognizes, is still unknown.
        if has_mutates and mutates is not True:
            raise SystemExit(
                f"Cannot assign or transfer write_scopes to non-writable task {tid} (unknown or false eligibility) "
                f"(context={context}, mutates_canonical={mutates!r}, task_class={raw_class!r})"
            )
        if norm_class not in WRITABLE_TASK_CLASSES:
            raise SystemExit(
                f"Cannot assign or transfer write_scopes to non-writable task {tid} (unknown or disallowed class) "
                f"(context={context}, mutates_canonical={mutates!r}, task_class={raw_class!r})"
            )
        return

    if has_mutates and mutates is not True:
        raise SystemExit(
            f"Cannot assign or transfer write_scopes to non-writable task {tid} (unknown or false eligibility) "
            f"(context={context}, mutates_canonical={mutates!r}, task_class={raw_class!r})"
        )
    if has_class and norm_class not in WRITABLE_TASK_CLASSES:
        raise SystemExit(
            f"Cannot assign or transfer write_scopes to non-writable task {tid} (unknown or disallowed class) "
            f"(context={context}, mutates_canonical={mutates!r}, task_class={raw_class!r})"
        )


def normalize_write_scope(raw: Any) -> str:
    """Validate and normalize a declared write_scope path without losing dir semantics."""
    if not isinstance(raw, str):
        raise SystemExit(f"Invalid write_scope (expected string): {raw!r}")
    return _normalized_scope(raw)


@lru_cache(maxsize=4096)
def _normalized_scope(raw: str) -> str:
    """Comparing the scopes of all cards asks for the same few paths many thousand times."""
    if not raw or raw != raw.strip():
        raise SystemExit(f"Invalid write_scope (empty or surrounding whitespace): {raw!r}")
    # Dispatch hands scopes on through JSONL files whose readers split at every Unicode line break.
    if "\\" in raw or any(unicodedata.category(char) in {"Cc", "Cs", "Zl", "Zp"} for char in raw):
        raise SystemExit(f"Invalid write_scope (forbidden character): {raw!r}")
    if raw.startswith("/"):
        raise SystemExit(f"Invalid write_scope (absolute path not allowed): {raw!r}")
    is_dir = raw.endswith("/")
    body = raw[:-1] if is_dir else raw
    if not body:
        raise SystemExit(f"Invalid write_scope (bare root path not allowed): {raw!r}")
    segments = body.split("/")
    for seg in segments:
        if seg == "":
            raise SystemExit(f"Invalid write_scope (empty path segment): {raw!r}")
        if seg in {".", ".."}:
            raise SystemExit(f"Invalid write_scope (dot segment not allowed): {raw!r}")
    normalized = "/".join(segments) + ("/" if is_dir else "")
    return normalized


def validate_write_scopes_list(
    raw: Any,
    *,
    allow_empty: bool = False,
    context: str = "write_scopes",
) -> list[str]:
    if not isinstance(raw, list):
        raise SystemExit(f"Invalid {context} (expected list)")
    if not allow_empty and not raw:
        raise SystemExit(f"Invalid {context} (must not be empty)")
    return [normalize_write_scope(item) for item in raw]


def _has_glob(text: str) -> bool:
    return any(ch in _GLOB_CHARS for ch in text)


@lru_cache(maxsize=4096)
def _scope_parts(scope: str) -> tuple[tuple[str, ...], bool, bool]:
    """Return (segments, is_dir, has_glob).

    A trailing ``/**`` without earlier glob characters is normalized to a
    directory scope so containment and overlap match ``cloud_relay_tool.in_scope``.
    """
    normalized = normalize_write_scope(scope)
    if normalized.endswith("/**") and not _has_glob(normalized[:-3]):
        prefix = normalized[:-3]
        segs = tuple(prefix.split("/")) if prefix else ()
        return segs, True, False
    is_dir = normalized.endswith("/")
    body = normalized[:-1] if is_dir else normalized
    segs = tuple(body.split("/"))
    return segs, is_dir, _has_glob(body)


def _static_prefix(segs: tuple[str, ...]) -> tuple[str, ...]:
    prefix: list[str] = []
    for seg in segs:
        if _has_glob(seg):
            break
        prefix.append(seg)
    return tuple(prefix)


def scope_contains(parent: str, child: str) -> bool:
    """Return True iff every path matched by ``child`` is also matched by ``parent``."""
    norm_parent = normalize_write_scope(parent)
    norm_child = normalize_write_scope(child)
    if norm_parent == norm_child:
        return True
    p_segs, p_dir, p_glob = _scope_parts(norm_parent)
    c_segs, c_dir, c_glob = _scope_parts(norm_child)
    if p_glob:
        return False
    if c_glob:
        c_static = _static_prefix(c_segs)
        return len(c_static) >= len(p_segs) and c_static[: len(p_segs)] == p_segs
    if c_segs[: len(p_segs)] != p_segs:
        return False
    if len(c_segs) > len(p_segs):
        return True
    return not (p_dir and not c_dir)


def scopes_overlap(left: str, right: str) -> bool:
    """Return True if ``left`` and ``right`` can match any common path (fail-closed for globs)."""
    norm_left = normalize_write_scope(left)
    norm_right = normalize_write_scope(right)
    if scope_contains(norm_left, norm_right) or scope_contains(norm_right, norm_left):
        return True
    l_segs, _l_dir, l_glob = _scope_parts(norm_left)
    r_segs, _r_dir, r_glob = _scope_parts(norm_right)
    if not l_glob and not r_glob:
        return l_segs == r_segs
    l_static = _static_prefix(l_segs)
    r_static = _static_prefix(r_segs)
    common = min(len(l_static), len(r_static))
    if l_static[:common] != r_static[:common]:
        return False
    # Glob wildcards in cloud_relay_tool.in_scope use fnmatch where '*' crosses '/'.
    # Treat overlapping static prefixes involving any wildcard as conflicting.
    return True


@lru_cache(maxsize=1)
def _landing_in_scope() -> Callable[[str, str], bool]:
    """The rule relay landing applies to every changed file, from the tool that applies it."""
    spec = importlib.util.spec_from_file_location("_landing_cloud_relay_tool", _RELAY_TOOL)
    if spec is None or spec.loader is None:
        raise SystemExit(f"Cannot load the landing rule for write_scopes from {_RELAY_TOOL}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.in_scope


def task_scope_version(task: Mapping[str, Any]) -> str:
    """Compute a deterministic optimistic-concurrency version token for a task record."""
    encoded = json.dumps(task, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "v1:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _iter_validated_tasks(state: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw_tasks = state.get("tasks")
    if raw_tasks is None:
        return []
    if not isinstance(raw_tasks, list):
        raise SystemExit("Cannot check write_scopes: state.tasks must be a list")
    tasks: list[Mapping[str, Any]] = []
    for entry in raw_tasks:
        if not isinstance(entry, Mapping):
            raise SystemExit("Cannot check write_scopes: malformed task entry in state.tasks")
        tasks.append(entry)
    return tasks


def find_declared_write_scope_conflicts(
    state: Mapping[str, Any],
    task_id: str,
    candidate_scopes: Sequence[str],
    *,
    exclude_task_ids: AbstractSet[str] = frozenset(),
) -> list[tuple[str, str, str]]:
    """Return all (other_task_id, requested_scope, conflicting_scope) overlaps on open tasks."""
    normalized_candidates = [normalize_write_scope(scope) for scope in candidate_scopes]
    if not normalized_candidates:
        return []
    conflicts: list[tuple[str, str, str]] = []
    for other in _iter_validated_tasks(state):
        other_id = str(other.get("id") or "").strip()
        if other_id == task_id or other_id in exclude_task_ids:
            continue
        other_status = str(other.get("status") or "").strip().lower()
        if other_status in CLOSED_TASK_STATUSES:
            continue
        raw_other_scopes = other.get("write_scopes")
        if raw_other_scopes is None:
            continue
        other_scopes = validate_write_scopes_list(
            raw_other_scopes,
            allow_empty=True,
            context=f"{other_id or '<unknown>'}.write_scopes",
        )
        for req_scope in normalized_candidates:
            for other_scope in other_scopes:
                if scopes_overlap(req_scope, other_scope):
                    conflicts.append((other_id or "<unknown>", req_scope, other_scope))
    return conflicts


def find_new_or_expanded_retained_write_scope_conflicts(
    state_before: Mapping[str, Any],
    source_id: str,
    retained_scopes: Sequence[str],
    *,
    state_after: Mapping[str, Any] | None = None,
    exclude_task_ids: AbstractSet[str] = frozenset(),
) -> list[tuple[str, str, str]]:
    """Return open-task conflicts on ``retained_scopes`` that are new or expanded vs ``state_before``.

    An overlap between ``source_id`` and another open task that already existed
    in ``state_before`` and was not expanded by the transfer is not reported.
    """
    norm_source_id = str(source_id or "").strip()
    before_tasks = _iter_validated_tasks(state_before)
    source_matches = [
        task for task in before_tasks if str(task.get("id") or "").strip() == norm_source_id
    ]
    if not norm_source_id or not source_matches:
        raise SystemExit(
            f"Cannot verify retained write_scope conflicts: unknown source task {source_id!r} in pre-transfer state"
        )
    if len(source_matches) > 1:
        raise SystemExit(
            f"Cannot verify retained write_scope conflicts: duplicate task records for {norm_source_id!r} in pre-transfer state"
        )
    source_before = source_matches[0]
    source_before_status = str(source_before.get("status") or "").strip().lower()
    raw_source_before_scopes = source_before.get("write_scopes")
    if source_before_status in CLOSED_TASK_STATUSES or raw_source_before_scopes is None:
        source_before_scopes: list[str] = []
    else:
        source_before_scopes = validate_write_scopes_list(
            raw_source_before_scopes,
            allow_empty=True,
            context=f"{norm_source_id}.write_scopes",
        )

    target_board = state_before if state_after is None else state_after
    current_conflicts = find_declared_write_scope_conflicts(
        target_board,
        norm_source_id,
        retained_scopes,
        exclude_task_ids=exclude_task_ids,
    )
    if not current_conflicts:
        return []

    before_open_scopes_by_id: dict[str, list[str]] = {}
    seen_before_ids: set[str] = set()
    ambiguous_before_ids: set[str] = set()
    for task in before_tasks:
        tid = str(task.get("id") or "").strip()
        if not tid:
            continue
        if tid in seen_before_ids:
            ambiguous_before_ids.add(tid)
            before_open_scopes_by_id.pop(tid, None)
            continue
        seen_before_ids.add(tid)
        if tid == norm_source_id or tid in exclude_task_ids:
            continue
        status = str(task.get("status") or "").strip().lower()
        if status in CLOSED_TASK_STATUSES:
            continue
        raw_scopes = task.get("write_scopes")
        if raw_scopes is None:
            continue
        before_open_scopes_by_id[tid] = validate_write_scopes_list(
            raw_scopes,
            allow_empty=True,
            context=f"{tid}.write_scopes",
        )

    new_or_expanded: list[tuple[str, str, str]] = []
    for other_id, req_scope, held_scope in current_conflicts:
        if not other_id or other_id == "<unknown>" or other_id in ambiguous_before_ids:
            new_or_expanded.append((other_id, req_scope, held_scope))
            continue
        other_before_scopes = before_open_scopes_by_id.get(other_id, ())
        preexisting = any(
            scope_contains(src_before, req_scope)
            and scope_contains(other_before, held_scope)
            and scopes_overlap(src_before, other_before)
            for src_before in source_before_scopes
            for other_before in other_before_scopes
        )
        if not preexisting:
            new_or_expanded.append((other_id, req_scope, held_scope))
    return new_or_expanded


def _scope_intersection(transferred: str, other: str) -> str | None:
    """Return the effective intersection of a transferred scope and another scope, or None."""
    if not scopes_overlap(transferred, other):
        return None
    if scope_contains(other, transferred):
        return transferred
    if scope_contains(transferred, other):
        return other
    if _scope_parts(transferred)[2] and not _scope_parts(other)[2]:
        return other
    return transferred


def _parse_transfer_history(task: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Validate and normalize a task's formal write_scope_transfer_history entries."""
    tid = str(task.get("id") or "").strip()
    label = tid or "<unknown>"
    if "write_scope_transfer_history" not in task:
        return []
    raw_history = task["write_scope_transfer_history"]
    if not isinstance(raw_history, list):
        raise SystemExit(f"Malformed write_scope_transfer_history on {label}: expected list")
    if not raw_history:
        return []

    parsed: list[dict[str, Any]] = []
    seen_transfer_ids: set[str] = set()
    for idx, entry in enumerate(raw_history):
        ctx = f"{label}.write_scope_transfer_history[{idx}]"
        if not isinstance(entry, Mapping):
            raise SystemExit(f"Malformed {ctx}: expected mapping")
        direction = entry.get("direction")
        if not isinstance(direction, str) or direction not in {"in", "out"}:
            raise SystemExit(f"Malformed {ctx}: invalid direction {direction!r}")
        transfer_id = entry.get("transfer_id")
        if not isinstance(transfer_id, str) or not transfer_id.strip() or transfer_id != transfer_id.strip():
            raise SystemExit(f"Malformed {ctx}: invalid transfer_id {transfer_id!r}")
        if transfer_id in seen_transfer_ids:
            raise SystemExit(f"Malformed {ctx}: duplicate transfer_id {transfer_id!r}")
        seen_transfer_ids.add(transfer_id)
        source_task_id = entry.get("source_task_id")
        target_task_id = entry.get("target_task_id")
        if (
            not isinstance(source_task_id, str)
            or not source_task_id.strip()
            or source_task_id != source_task_id.strip()
        ):
            raise SystemExit(f"Malformed {ctx}: invalid source_task_id {source_task_id!r}")
        if (
            not isinstance(target_task_id, str)
            or not target_task_id.strip()
            or target_task_id != target_task_id.strip()
        ):
            raise SystemExit(f"Malformed {ctx}: invalid target_task_id {target_task_id!r}")
        if source_task_id == target_task_id:
            raise SystemExit(f"Malformed {ctx}: source_task_id and target_task_id must differ")
        if direction == "in" and (not tid or target_task_id != tid):
            raise SystemExit(f"Malformed {ctx}: target_task_id {target_task_id!r} does not match task {label}")
        if direction == "out" and (not tid or source_task_id != tid):
            raise SystemExit(f"Malformed {ctx}: source_task_id {source_task_id!r} does not match task {label}")

        entry_scopes = validate_write_scopes_list(
            entry.get("scopes"),
            allow_empty=False,
            context=f"{ctx}.scopes",
        )
        if len(set(entry_scopes)) != len(entry_scopes):
            raise SystemExit(f"Malformed {ctx}: duplicate scopes in transfer entry")
        for s_idx, left in enumerate(entry_scopes):
            for right in entry_scopes[s_idx + 1 :]:
                if scopes_overlap(left, right):
                    raise SystemExit(f"Malformed {ctx}: overlapping scopes in transfer entry: {left!r} and {right!r}")

        if "remaining_scopes" in entry:
            raw_remaining = entry["remaining_scopes"]
            if not isinstance(raw_remaining, Mapping):
                raise SystemExit(f"Malformed {ctx}: remaining_scopes must be a mapping")
        else:
            raw_remaining = {}

        remaining_map: dict[str, list[str]] = {}
        for raw_key, raw_vals in raw_remaining.items():
            norm_key = normalize_write_scope(raw_key)
            if norm_key in remaining_map:
                raise SystemExit(f"Malformed {ctx}: duplicate normalized key in remaining_scopes: {norm_key!r}")
            rem_list = validate_write_scopes_list(
                raw_vals,
                allow_empty=False,
                context=f"{ctx}.remaining_scopes[{norm_key}]",
            )
            if len(set(rem_list)) != len(rem_list):
                raise SystemExit(f"Malformed {ctx}: duplicate entries in remaining_scopes[{norm_key}]")
            for r_idx, left in enumerate(rem_list):
                for right in rem_list[r_idx + 1 :]:
                    if scopes_overlap(left, right):
                        raise SystemExit(
                            f"Malformed {ctx}: overlapping entries in remaining_scopes[{norm_key}]: "
                            f"{left!r} and {right!r}"
                        )
            if _scope_parts(norm_key)[2]:
                raise SystemExit(f"Malformed {ctx}: cannot split glob scope {norm_key!r} in remaining_scopes")
            overlapping_transferred = [t for t in entry_scopes if scopes_overlap(norm_key, t)]
            if not overlapping_transferred:
                raise SystemExit(
                    f"Malformed {ctx}: unused remaining_scopes key {norm_key!r} does not match transferred scopes"
                )
            if any(scope_contains(t, norm_key) for t in overlapping_transferred):
                raise SystemExit(
                    f"Malformed {ctx}: remaining_scopes specified for fully transferred scope {norm_key!r}"
                )
            if not all(scope_contains(norm_key, t) and not scope_contains(t, norm_key) for t in overlapping_transferred):
                raise SystemExit(
                    f"Malformed {ctx}: ambiguous partial overlap between remaining_scopes key {norm_key!r} "
                    f"and transferred scopes {overlapping_transferred!r}"
                )
            for rem_scope in rem_list:
                if not (scope_contains(norm_key, rem_scope) and not scope_contains(rem_scope, norm_key)):
                    raise SystemExit(
                        f"Malformed {ctx}: remaining scope {rem_scope!r} must be strictly inside {norm_key!r}"
                    )
                for req_scope in entry_scopes:
                    if scopes_overlap(rem_scope, req_scope):
                        raise SystemExit(
                            f"Malformed {ctx}: remaining scope {rem_scope!r} overlaps transferred scope {req_scope!r}"
                        )
            remaining_map[norm_key] = rem_list

        parsed.append(
            {
                "ctx": ctx,
                "transfer_id": transfer_id,
                "direction": direction,
                "source_task_id": source_task_id,
                "target_task_id": target_task_id,
                "scopes": entry_scopes,
                "remaining_scopes": remaining_map,
            }
        )
    return parsed


def _validate_open_transfer_history_consistency(
    open_histories: Mapping[str, list[dict[str, Any]]],
) -> None:
    """Reject contradictory or missing counterpart transfer records among open tasks."""
    by_transfer_id: dict[str, dict[str, tuple[str, dict[str, Any]]]] = {}
    for tid, entries in open_histories.items():
        for entry in entries:
            xfer_id = entry["transfer_id"]
            direction = entry["direction"]
            pair = by_transfer_id.setdefault(xfer_id, {})
            if direction in pair:
                other_tid, _ = pair[direction]
                raise SystemExit(
                    f"Malformed transfer history: duplicate {direction!r} entry for {xfer_id!r} "
                    f"on open tasks {other_tid!r} and {tid!r}"
                )
            pair[direction] = (tid, entry)

    for xfer_id, pair in by_transfer_id.items():
        has_out = "out" in pair
        has_in = "in" in pair
        if has_out and has_in:
            out_tid, out_entry = pair["out"]
            in_tid, in_entry = pair["in"]
            if (
                out_entry["source_task_id"] != in_entry["source_task_id"]
                or out_entry["target_task_id"] != in_entry["target_task_id"]
                or sorted(out_entry["scopes"]) != sorted(in_entry["scopes"])
                or set(out_entry["remaining_scopes"]) != set(in_entry["remaining_scopes"])
                or any(
                    sorted(out_entry["remaining_scopes"][k]) != sorted(in_entry["remaining_scopes"][k])
                    for k in out_entry["remaining_scopes"]
                )
            ):
                raise SystemExit(
                    f"Malformed transfer history: inconsistent records for {xfer_id!r} "
                    f"between {out_tid!r} and {in_tid!r}"
                )
        elif has_out:
            out_tid, out_entry = pair["out"]
            target_id = out_entry["target_task_id"]
            if target_id in open_histories:
                raise SystemExit(
                    f"Malformed transfer history: open target {target_id!r} missing 'in' record "
                    f"for {xfer_id!r} from {out_tid!r}"
                )
        elif has_in:
            in_tid, in_entry = pair["in"]
            source_id = in_entry["source_task_id"]
            if source_id in open_histories:
                raise SystemExit(
                    f"Malformed transfer history: open source {source_id!r} missing 'out' record "
                    f"for {xfer_id!r} to {in_tid!r}"
                )


def _replay_transfer_history(
    parsed_history: Sequence[Mapping[str, Any]],
) -> list[tuple[str, tuple[str, ...]]]:
    """Replay validated transfer history into (acquired_scope, excluded_scopes) slices.

    Each slice equals an incoming scope minus every subsequent outgoing transfer
    that overlapped it. Missing-split-evidence validation tracks ``intact_cover``
    independently so legal parent splits and sibling declared scopes neither
    raise false malformed-history errors nor lose exclusivity.
    """
    acquired: list[tuple[str, tuple[str, ...]]] = []
    intact_cover: list[str] = []
    for entry in parsed_history:
        entry_scopes = entry["scopes"]
        if entry["direction"] == "in":
            for scope in entry_scopes:
                item = (scope, ())
                if item not in acquired:
                    acquired.append(item)
                if scope not in intact_cover:
                    intact_cover.append(scope)
            continue

        remaining_map = entry["remaining_scopes"]
        ctx = entry["ctx"]

        next_intact: list[str] = []
        for covered in intact_cover:
            if any(scope_contains(out_s, covered) for out_s in entry_scopes):
                continue
            covering_rem_keys = [k for k in remaining_map if scope_contains(k, covered)]
            if covering_rem_keys:
                for rem_key in covering_rem_keys:
                    for rem_val in remaining_map[rem_key]:
                        if rem_val not in next_intact:
                            next_intact.append(rem_val)
                continue
            if any(scopes_overlap(covered, out_s) for out_s in entry_scopes):
                raise SystemExit(
                    f"Malformed {ctx}: outgoing split of {covered!r} missing remaining_scopes"
                )
            if covered not in next_intact:
                next_intact.append(covered)
        intact_cover = next_intact

        next_acquired: list[tuple[str, tuple[str, ...]]] = []
        for held, excluded in acquired:
            overlapping_out = [out_s for out_s in entry_scopes if scopes_overlap(held, out_s)]
            if not overlapping_out:
                item = (held, excluded)
                if item not in next_acquired:
                    next_acquired.append(item)
                continue
            if any(scope_contains(out_s, held) for out_s in overlapping_out):
                continue
            merged_excluded: list[str] = list(excluded)
            for out_s in overlapping_out:
                if any(scope_contains(ex, out_s) for ex in merged_excluded):
                    continue
                merged_excluded = [ex for ex in merged_excluded if not scope_contains(out_s, ex)]
                merged_excluded.append(out_s)
            item = (held, tuple(merged_excluded))
            if item not in next_acquired:
                next_acquired.append(item)
        acquired = next_acquired
    return acquired


def _slice_overlaps_scope(
    held_scope: str,
    excluded_scopes: Sequence[str],
    candidate_scope: str,
) -> bool:
    """Return True iff ``candidate_scope`` overlaps ``held_scope`` outside ``excluded_scopes``."""
    overlap = _scope_intersection(candidate_scope, held_scope)
    if overlap is None:
        return False
    return not any(scope_contains(ex, overlap) for ex in excluded_scopes)


def _held_transferred_write_scopes(
    task: Mapping[str, Any],
    current_scopes: Sequence[str],
    *,
    parsed_history: Sequence[Mapping[str, Any]] | None = None,
) -> list[tuple[str, tuple[str, ...]]]:
    """Replay a task's formal transfer history and intersect with its current write_scopes."""
    history = _parse_transfer_history(task) if parsed_history is None else parsed_history
    acquired = _replay_transfer_history(history)
    if not acquired or not current_scopes:
        return []
    held_now: list[tuple[str, tuple[str, ...]]] = []
    for t_scope, excluded in acquired:
        for cur_scope in current_scopes:
            effective = _scope_intersection(t_scope, cur_scope)
            if effective is None:
                continue
            if any(scope_contains(ex, effective) for ex in excluded):
                continue
            relevant_excluded = tuple(ex for ex in excluded if scopes_overlap(effective, ex))
            item = (effective, relevant_excluded)
            if item not in held_now:
                held_now.append(item)
    return held_now


def find_write_scope_conflicts(
    state: Mapping[str, Any],
    task_id: str,
    candidate_scopes: Sequence[str],
    *,
    exclude_task_ids: AbstractSet[str] = frozenset(),
) -> list[tuple[str, str, str]]:
    """Return dispatch-time overlaps against scopes held via formal transfer on open tasks.

    Declared write_scopes alone do not block dispatch; active/unsettled writers
    are serialized by runtime lease checks. Formally transferred scopes remain
    exclusive to the receiving open task until closed or transferred away.
    Malformed write_scopes or write_scope_transfer_history fail closed.
    """
    normalized_candidates = [normalize_write_scope(scope) for scope in candidate_scopes]
    if not normalized_candidates:
        return []

    open_histories: dict[str, list[dict[str, Any]]] = {}
    open_tasks: list[tuple[str, Mapping[str, Any], list[str], list[dict[str, Any]]]] = []
    for other in _iter_validated_tasks(state):
        other_id = str(other.get("id") or "").strip()
        if other_id in exclude_task_ids:
            continue
        other_status = str(other.get("status") or "").strip().lower()
        if other_status in CLOSED_TASK_STATUSES:
            continue
        if other_id and other_id in open_histories:
            raise SystemExit(f"Duplicate open task records found for {other_id}")
        parsed_history = _parse_transfer_history(other)
        if other_id:
            open_histories[other_id] = parsed_history
        if other_id == task_id:
            _replay_transfer_history(parsed_history)
            continue
        raw_other_scopes = other.get("write_scopes")
        if raw_other_scopes is None:
            other_scopes: list[str] = []
        else:
            other_scopes = validate_write_scopes_list(
                raw_other_scopes,
                allow_empty=True,
                context=f"{other_id or '<unknown>'}.write_scopes",
            )
        open_tasks.append((other_id or "<unknown>", other, other_scopes, parsed_history))

    _validate_open_transfer_history_consistency(open_histories)

    conflicts: list[tuple[str, str, str]] = []
    for other_id, other, other_scopes, parsed_history in open_tasks:
        held_transferred_scopes = _held_transferred_write_scopes(
            other,
            other_scopes,
            parsed_history=parsed_history,
        )
        for req_scope in normalized_candidates:
            for held_scope, excluded_scopes in held_transferred_scopes:
                if _slice_overlaps_scope(held_scope, excluded_scopes, req_scope):
                    conflict = (other_id, req_scope, held_scope)
                    if conflict not in conflicts:
                        conflicts.append(conflict)
    return conflicts


def _parse_bool_env_value(raw: str | None) -> bool | None:
    if raw is None:
        return None
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return None


def _effective_assign_write_profile(
    existing: Mapping[str, Any] | None,
    metadata: Mapping[str, Any],
    env: Mapping[str, str],
) -> dict[str, Any]:
    task_id = str((existing or {}).get("id") or metadata.get("id") or "").strip()
    profile: dict[str, Any] = {"id": task_id}
    if "mutates_canonical" in metadata:
        profile["mutates_canonical"] = metadata["mutates_canonical"]
    elif existing is not None and "mutates_canonical" in existing:
        profile["mutates_canonical"] = existing["mutates_canonical"]
    env_mutates = _parse_bool_env_value(env.get("TASK_MUTATES_CANONICAL"))
    if env_mutates is not None:
        profile["mutates_canonical"] = env_mutates

    if "task_class" in metadata:
        profile["task_class"] = metadata["task_class"]
    elif existing is not None and "task_class" in existing:
        profile["task_class"] = existing["task_class"]
    env_task_class = str(env.get("TASK_CLASS") or "").strip()
    if env_task_class:
        profile["task_class"] = env_task_class
    return profile


def guard_task_board_pre_mutation(
    state: Mapping[str, Any],
    command: str,
    args: Sequence[str],
    *,
    status_file: Path,
    environ: Mapping[str, str] | None = None,
) -> None:
    """Enforce write_scope invariants before executing non-transfer task-board mutations."""
    if not args:
        return
    env = os.environ if environ is None else environ
    if command == "assign":
        problem = card_id_problem(args[0])
        if problem:
            raise SystemExit(f"Cannot assign: {problem}")
    task_id = str(args[0]).strip()
    tasks = _iter_validated_tasks(state)
    existing = next(
        (t for t in tasks if str(t.get("id") or "").strip() == task_id),
        None,
    )

    if command in {"reopen", "start", "resume-blocked"}:
        if existing is not None:
            prev_status = str(existing.get("status") or "").strip().lower()
            raw_scopes = existing.get("write_scopes")
            if prev_status in CLOSED_TASK_STATUSES and raw_scopes:
                scopes = validate_write_scopes_list(
                    raw_scopes,
                    allow_empty=True,
                    context=f"{task_id}.write_scopes",
                )
                conflicts = find_declared_write_scope_conflicts(state, task_id, scopes)
                if conflicts:
                    detail = ", ".join(
                        f"{other_id} ({req} overlaps {held})"
                        for other_id, req, held in conflicts
                    )
                    raise SystemExit(
                        f"Cannot reactivate {task_id} from {prev_status} via {command}: "
                        f"write_scopes conflict with open task(s): {detail}. "
                        f"Transfer or resolve write_scopes first."
                    )
        return

    if command != "assign":
        return
    raw_meta = env.get("TASK_METADATA_JSON", "").strip()
    metadata: dict[str, Any] = {}
    if raw_meta:
        try:
            parsed = json.loads(raw_meta)
        except ValueError:
            return
        if not isinstance(parsed, dict):
            return
        metadata = parsed

    if "id" in metadata:
        raise SystemExit(
            f"Cannot modify task id via TASK_METADATA_JSON for {task_id}; "
            "renaming tasks would detach leases, history, and single-writer bindings."
        )

    protected_present = sorted(PROTECTED_WRITE_SCOPE_FIELDS.intersection(metadata))
    if protected_present:
        raise SystemExit(
            f"Cannot modify system-managed {', '.join(protected_present)} via assign"
        )

    effective_profile = _effective_assign_write_profile(existing, metadata, env)
    effective_profile["id"] = task_id

    if existing is not None and "status" in metadata:
        prev_status = str(existing.get("status") or "").strip().lower()
        target_status = str(metadata.get("status") or "").strip().lower()
        if prev_status in CLOSED_TASK_STATUSES and target_status and target_status not in CLOSED_TASK_STATUSES:
            raw_eff_scopes = metadata.get("write_scopes", existing.get("write_scopes"))
            if raw_eff_scopes:
                eff_scopes = validate_write_scopes_list(
                    raw_eff_scopes,
                    allow_empty=True,
                    context=f"{task_id}.write_scopes",
                )
                conflicts = find_declared_write_scope_conflicts(state, task_id, eff_scopes)
                if conflicts:
                    detail = ", ".join(
                        f"{other_id} ({req} overlaps {held})"
                        for other_id, req, held in conflicts
                    )
                    raise SystemExit(
                        f"Cannot reactivate {task_id} from {prev_status} to {target_status} via assign: "
                        f"write_scopes conflict with open task(s): {detail}."
                    )

    if "write_scopes" not in metadata:
        if existing is not None:
            existing_raw = existing.get("write_scopes")
            existing_scopes = (
                validate_write_scopes_list(
                    existing_raw,
                    allow_empty=True,
                    context=f"{task_id}.write_scopes",
                )
                if existing_raw is not None
                else []
            )
            if existing_scopes:
                _assert_task_can_hold_write_scopes(effective_profile, context="assign")
        return

    raw_candidate = metadata["write_scopes"]

    if existing is None:
        if raw_candidate is None:
            return
        candidate_scopes = validate_write_scopes_list(
            raw_candidate,
            allow_empty=True,
            context=f"{task_id}.write_scopes",
        )
        if candidate_scopes:
            _assert_task_can_hold_write_scopes(effective_profile, context="assign")
        conflicts = find_declared_write_scope_conflicts(state, task_id, candidate_scopes)
        if conflicts:
            detail = ", ".join(
                f"{other_id} ({req} overlaps {held})"
                for other_id, req, held in conflicts
            )
            raise SystemExit(
                f"Write scope conflict for {task_id}: {detail}. "
                f"Use {TRANSFER_WRITE_SCOPE_COMMAND} to transfer declared write_scopes atomically."
            )
        return

    existing_raw = existing.get("write_scopes")
    existing_scopes = (
        validate_write_scopes_list(
            existing_raw,
            allow_empty=True,
            context=f"{task_id}.write_scopes",
        )
        if existing_raw is not None
        else []
    )
    if raw_candidate is None:
        if existing_scopes:
            raise SystemExit(
                f"Cannot clear write_scopes on existing task {task_id} via assign; "
                f"use {TRANSFER_WRITE_SCOPE_COMMAND} instead."
            )
        return

    candidate_scopes = validate_write_scopes_list(
        raw_candidate,
        allow_empty=True,
        context=f"{task_id}.write_scopes",
    )
    if candidate_scopes:
        _assert_task_can_hold_write_scopes(effective_profile, context="assign")
    if candidate_scopes == existing_scopes:
        return

    actor = str(env.get("AI_NAME") or "").strip()
    if actor != "Supervisor" or env.get("ORCH_RUN_ID") or env.get("ORCH_DISPATCH_ROLE"):
        raise SystemExit(
            f"Only Supervisor can change write_scopes on existing task {task_id}; "
            f"use {TRANSFER_WRITE_SCOPE_COMMAND} for transfers."
        )
    if existing_scopes and not candidate_scopes:
        raise SystemExit(
            f"Cannot empty write_scopes on existing task {task_id} via assign; "
            f"use {TRANSFER_WRITE_SCOPE_COMMAND} instead."
        )
    removed = [
        old_scope
        for old_scope in existing_scopes
        if not any(scope_contains(new_scope, old_scope) for new_scope in candidate_scopes)
    ]
    if removed:
        raise SystemExit(
            f"Cannot remove or shrink write_scopes ({', '.join(removed)}) on {task_id} via assign; "
            f"use {TRANSFER_WRITE_SCOPE_COMMAND} instead."
        )
    conflicts = find_declared_write_scope_conflicts(state, task_id, candidate_scopes)
    if conflicts:
        detail = ", ".join(
            f"{other_id} ({req} overlaps {held})"
            for other_id, req, held in conflicts
        )
        raise SystemExit(
            f"Write scope conflict for {task_id}: {detail}. "
            f"Use {TRANSFER_WRITE_SCOPE_COMMAND} to transfer declared write_scopes atomically."
        )
    all_tasks_by_id = {
        str(t.get("id") or "").strip(): t
        for t in tasks
        if str(t.get("id") or "").strip()
    }
    old_owner_norm = normalize_agent_id(str(existing.get("owner") or ""))
    new_owner_norm = normalize_agent_id(str(args[1])) if len(args) >= 2 else ""
    owner_changed = (
        not old_owner_norm
        or (len(args) >= 2 and new_owner_norm != old_owner_norm)
        or (
            "owner" in metadata
            and normalize_agent_id(str(metadata.get("owner") or "")) != old_owner_norm
        )
    )
    exec_branch_changed = False
    if "execution_branch" in metadata:
        raw_new_eb = metadata.get("execution_branch")
        raw_old_eb = existing.get("execution_branch")
        if raw_new_eb is not None and not isinstance(raw_new_eb, str):
            exec_branch_changed = True
        else:
            exec_branch_changed = str(raw_new_eb or "").strip() != str(raw_old_eb or "").strip()
    post_assign_view = {**existing, **metadata, **effective_profile}
    allow_assign_retained = (
        not owner_changed
        and not exec_branch_changed
        and _retained_receiving_task_eligibility_error(task_id, existing) is None
        and _retained_receiving_task_eligibility_error(task_id, post_assign_view) is None
        and _find_blocking_board_handoff(state, {task_id}) is None
    )
    _guard_runtime_and_approvals(
        status_file,
        (task_id, task_id),
        {task_id: existing},
        env,
        all_tasks_by_id=all_tasks_by_id,
        protected_scopes=candidate_scopes,
        retained_unmerged_task_ids=frozenset({task_id}) if allow_assign_retained else frozenset(),
    )


def guard_assign_write_scopes(
    state: Mapping[str, Any],
    args: Sequence[str],
    environ: Mapping[str, str] | None = None,
    *,
    status_file: Path | None = None,
) -> None:
    """Backward-compatible wrapper around guard_task_board_pre_mutation for assign."""
    target_status_file = status_file if status_file is not None else Path("ai-status.json")
    guard_task_board_pre_mutation(
        state,
        "assign",
        args,
        status_file=target_status_file,
        environ=environ,
    )


def guard_task_board_post_mutation(
    state_before: Mapping[str, Any],
    state_after: Mapping[str, Any],
    command: str,
    args: Sequence[str],
) -> None:
    """Validate single-writer and version/history invariants after any non-transfer mutation."""
    del args
    if command == TRANSFER_WRITE_SCOPE_COMMAND:
        return
    try:
        refuse_ambiguous_cards(state_after)
    except ValueError as exc:
        raise SystemExit(f"Cannot save the board after {command}: {exc}") from exc

    before_by_id = {
        str(t.get("id") or "").strip(): t
        for t in _iter_validated_tasks(state_before)
        if str(t.get("id") or "").strip()
    }
    after_tasks = _iter_validated_tasks(state_after)
    after_by_id = {
        str(t.get("id") or "").strip(): t
        for t in after_tasks
        if str(t.get("id") or "").strip()
    }
    archived_ids = {
        str(x).strip()
        for x in (state_after.get("archived_task_ids") or [])
        if str(x).strip()
    }
    missing_ids = sorted((set(before_by_id) - set(after_by_id)) - archived_ids)
    if missing_ids:
        raise SystemExit(
            f"Cannot rename or drop existing task ID(s) ({', '.join(missing_ids)}) via {command}"
        )

    for after in after_tasks:
        tid = str(after.get("id") or "").strip()
        if not tid:
            continue
        before = before_by_id.get(tid)
        if before is None:
            continue

        prev_status = str(before.get("status") or "").strip().lower()
        curr_status = str(after.get("status") or "").strip().lower()
        if prev_status in CLOSED_TASK_STATUSES and curr_status not in CLOSED_TASK_STATUSES:
            raw_scopes = after.get("write_scopes")
            if raw_scopes:
                scopes = validate_write_scopes_list(
                    raw_scopes,
                    allow_empty=True,
                    context=f"{tid}.write_scopes",
                )
                conflicts = find_declared_write_scope_conflicts(state_after, tid, scopes)
                if conflicts:
                    detail = ", ".join(
                        f"{other_id} ({req} overlaps {held})"
                        for other_id, req, held in conflicts
                    )
                    raise SystemExit(
                        f"Cannot reactivate {tid} from {prev_status} to {curr_status}: "
                        f"write_scopes conflict with open task(s): {detail}. "
                        f"Transfer or resolve write_scopes first."
                    )

        before_hist = before.get("write_scope_transfer_history")
        after_hist = after.get("write_scope_transfer_history")
        if isinstance(before_hist, list) and before_hist:
            if (
                not isinstance(after_hist, list)
                or len(after_hist) < len(before_hist)
                or after_hist[: len(before_hist)] != before_hist
            ):
                raise SystemExit(
                    f"Cannot clear or truncate write_scope_transfer_history on {tid} via {command}"
                )

        before_ver = int(before.get("write_scope_version") or 0)
        after_ver = int(after.get("write_scope_version") or 0)
        if after_ver < before_ver:
            raise SystemExit(
                f"Cannot decrement write_scope_version on {tid} via {command}"
            )
        if before.get("write_scopes") != after.get("write_scopes") and isinstance(after, dict):
            after["write_scope_version"] = max(after_ver, before_ver) + 1


def _resolve_runtime_guard_paths(
    status_file: Path,
    env: Mapping[str, str],
) -> tuple[Path, Path, Path]:
    root = status_file.resolve().parent
    default_cfg_paths: dict[str, Any] = {}
    root_cfg_paths: dict[str, Any] = {}
    try:
        if _REPO_DEFAULT_CONFIG.exists():
            data = json.loads(_REPO_DEFAULT_CONFIG.read_text(encoding="utf-8"))
            section = data.get("paths") if isinstance(data, dict) else None
            if isinstance(section, dict):
                default_cfg_paths.update(section)
    except (OSError, ValueError):
        pass
    for path in (
        root / ".orchestrator" / "config.json",
        root / ".orchestrator" / "config.local.json",
    ):
        try:
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                section = data.get("paths") if isinstance(data, dict) else None
                if isinstance(section, dict):
                    root_cfg_paths.update(section)
        except (OSError, ValueError):
            continue

    def _norm(raw: str) -> Path:
        candidate = Path(raw).expanduser()
        return (candidate if candidate.is_absolute() else root / candidate).resolve()

    def resolve_path(env_key: str, cfg_key: str, default_name: str) -> Path:
        raw_root_cfg = root_cfg_paths.get(cfg_key)
        authoritative_path = (
            _norm(raw_root_cfg.strip())
            if isinstance(raw_root_cfg, str) and raw_root_cfg.strip()
            else None
        )
        if env_key in env:
            raw = str(env.get(env_key) or "").strip()
            if not raw:
                raise SystemExit(
                    f"Cannot verify runtime guard: {env_key} is explicitly empty"
                )
            env_path = _norm(raw)
            if authoritative_path is not None and env_path != authoritative_path:
                raise SystemExit(
                    f"Cannot verify runtime guard: {env_key} ({env_path}) conflicts with authoritative "
                    f"paths.{cfg_key} ({authoritative_path})"
                )
            return env_path
        if authoritative_path is not None:
            return authoritative_path
        raw_default = default_cfg_paths.get(cfg_key)
        if isinstance(raw_default, str) and raw_default.strip():
            return _norm(raw_default.strip())
        return (root / ".orchestrator" / default_name).resolve()

    return (
        resolve_path("ORCH_STATE_FILE", "state_file", "state.json"),
        resolve_path("ORCH_APPROVAL_QUEUE_FILE", "approval_queue", "approval-queue.json"),
        resolve_path("ORCH_EVENT_QUEUE_FILE", "event_queue", "event-queue.jsonl"),
    )


def _resolve_base_ref(
    repo_dir: Path,
    worker: Mapping[str, Any] | None,
    task_id: str,
) -> str:
    candidates: list[str] = []
    base_branch = str((worker or {}).get("base_branch") or "").strip()
    if base_branch:
        candidates.extend([f"origin/{base_branch}", base_branch])
    for ref in ("origin/dev", "dev"):
        if ref not in candidates:
            candidates.append(ref)

    for ref in candidates:
        try:
            probe = subprocess.run(
                ["git", "-C", str(repo_dir), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
                text=True,
                capture_output=True,
                check=False,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise SystemExit(
                f"Cannot verify base ref for {task_id} at {repo_dir}: {exc}"
            ) from exc
        if probe.returncode == 0:
            return ref
    raise SystemExit(
        f"Cannot prove base ref for worktree of {task_id} at {repo_dir}"
    )


def _verify_merge_sha_in_git(
    repo_dir: Path,
    merge_sha: str,
    base_ref: str,
    task_id: str,
) -> None:
    if not _is_valid_full_sha(merge_sha):
        raise SystemExit(f"Invalid merge_sha {merge_sha!r} on {task_id}")
    try:
        exists = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--verify", "--quiet", f"{merge_sha}^{{commit}}"],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(
            f"Cannot verify merge_sha {merge_sha} for {task_id} at {repo_dir}: {exc}"
        ) from exc
    if exists.returncode != 0:
        raise SystemExit(
            f"Cannot verify merge_sha {merge_sha} for {task_id}: commit not found at {repo_dir}"
        )
    try:
        ancestor = subprocess.run(
            ["git", "-C", str(repo_dir), "merge-base", "--is-ancestor", merge_sha, base_ref],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(
            f"Cannot verify merge_sha {merge_sha} ancestry for {task_id} at {repo_dir}: {exc}"
        ) from exc
    if ancestor.returncode != 0:
        raise SystemExit(
            f"Cannot verify merge_sha {merge_sha} for {task_id}: not an ancestor of {base_ref}"
        )


def _git_patch_id(repo_root: Path, base_sha: str, tip_sha: str) -> str:
    try:
        diff_proc = subprocess.run(
            ["git", "-C", str(repo_root), "diff", "--binary", base_sha, tip_sha],
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if diff_proc.returncode != 0 or not diff_proc.stdout:
        return ""
    try:
        pid_proc = subprocess.run(
            ["git", "-C", str(repo_root), "patch-id", "--stable"],
            input=diff_proc.stdout,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if pid_proc.returncode != 0:
        return ""
    first_line = pid_proc.stdout.decode("utf-8", errors="ignore").strip().splitlines()
    if not first_line:
        return ""
    return first_line[0].split()[0] if first_line[0].split() else ""


def _verify_candidate_and_merge_in_git(
    repo_dir: Path,
    candidate_sha: str,
    merge_sha: str,
    base_ref: str,
    task_id: str,
) -> None:
    _verify_merge_sha_in_git(repo_dir, merge_sha, base_ref, task_id)
    if not _is_valid_full_sha(candidate_sha):
        raise SystemExit(f"Invalid candidate_sha {candidate_sha!r} on {task_id}")
    try:
        cand_exists = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--verify", "--quiet", f"{candidate_sha}^{{commit}}"],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(
            f"Cannot verify candidate_sha {candidate_sha} for {task_id} at {repo_dir}: {exc}"
        ) from exc
    if cand_exists.returncode != 0:
        raise SystemExit(
            f"Cannot verify candidate_sha {candidate_sha} for {task_id}: commit not found at {repo_dir}"
        )
    if candidate_sha == merge_sha:
        return
    try:
        anc = subprocess.run(
            ["git", "-C", str(repo_dir), "merge-base", "--is-ancestor", candidate_sha, merge_sha],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(
            f"Cannot verify candidate_sha {candidate_sha} merge relationship for {task_id}: {exc}"
        ) from exc
    if anc.returncode == 0:
        return

    # Squash-merge proof: merge commit must have a parent, and either the trees
    # match or the stable patch-ids against the parent/merge-base match.
    try:
        parent_proc = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--verify", "--quiet", f"{merge_sha}^"],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(
            f"Cannot verify squash-merge parent for {merge_sha} on {task_id}: {exc}"
        ) from exc
    parent_sha = parent_proc.stdout.strip()
    if parent_proc.returncode == 0 and _is_valid_full_sha(parent_sha):
        cand_tree = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--verify", "--quiet", f"{candidate_sha}^{{tree}}"],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
        merge_tree = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--verify", "--quiet", f"{merge_sha}^{{tree}}"],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
        if (
            cand_tree.returncode == 0
            and merge_tree.returncode == 0
            and cand_tree.stdout.strip()
            and cand_tree.stdout.strip() == merge_tree.stdout.strip()
        ):
            return
        mb_proc = subprocess.run(
            ["git", "-C", str(repo_dir), "merge-base", candidate_sha, parent_sha],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
        if mb_proc.returncode == 0 and _is_valid_full_sha(mb_proc.stdout.strip()):
            cand_patch = _git_patch_id(repo_dir, mb_proc.stdout.strip(), candidate_sha)
            merge_patch = _git_patch_id(repo_dir, parent_sha, merge_sha)
            if cand_patch and merge_patch and cand_patch == merge_patch:
                return

    raise SystemExit(
        f"Cannot prove candidate_sha {candidate_sha} belongs to merge_sha {merge_sha} for {task_id}"
    )


def _verify_task_merged_candidate_attribution(
    task: Mapping[str, Any],
    repo_root: Path,
    *,
    require_git_if_repo: bool = True,
) -> None:
    tid = str(task.get("id") or "<unknown>").strip()
    tstatus = str(task.get("status") or "").strip().lower()
    candidate_sha = str(task.get("candidate_sha") or "").strip()
    merge_sha = str(task.get("merge_sha") or "").strip()
    review_handoff = task.get("candidate_review_handoff")

    if merge_sha and merge_sha != "not_applicable" and not _is_valid_full_sha(merge_sha):
        raise SystemExit(
            f"Cannot transfer write_scope: {tid} has invalid merge_sha {merge_sha!r}"
        )

    needs_attribution = (
        (tstatus == "acceptance" and task.get("mutates_canonical") is not False)
        or (bool(candidate_sha) and candidate_sha != "not_applicable")
        or (bool(merge_sha) and merge_sha != "not_applicable")
        or (isinstance(review_handoff, dict) and bool(review_handoff))
    )
    if not needs_attribution:
        return

    if not _is_valid_full_sha(candidate_sha):
        raise SystemExit(
            f"Cannot transfer write_scope: {tid} requires valid 40-hex candidate_sha for merged attribution (got {candidate_sha!r})"
        )
    if not _is_valid_full_sha(merge_sha):
        raise SystemExit(
            f"Cannot transfer write_scope: {tid} has unmerged candidate deliverable {candidate_sha}"
        )
    generation = str(task.get("candidate_generation") or "").strip()
    if not generation:
        raise SystemExit(
            f"Cannot transfer write_scope: {tid} is missing candidate_generation for merged attribution"
        )
    owner = str(task.get("owner") or "").strip()
    reviewer = str(task.get("reviewer") or "").strip()
    if not owner or not reviewer or owner == reviewer:
        raise SystemExit(
            f"Cannot transfer write_scope: {tid} requires distinct owner and reviewer for merged attribution"
        )
    if str(task.get("reviewed_sha") or "").strip() != candidate_sha:
        raise SystemExit(
            f"Cannot transfer write_scope: {tid} reviewed_sha does not match candidate_sha {candidate_sha}"
        )
    if str(task.get("ci_sha") or "").strip() != candidate_sha:
        raise SystemExit(
            f"Cannot transfer write_scope: {tid} ci_sha does not match candidate_sha {candidate_sha}"
        )
    if str(task.get("ci_status") or "").strip().lower() != "success":
        raise SystemExit(
            f"Cannot transfer write_scope: {tid} ci_status must be 'success' for merged attribution (got {task.get('ci_status')!r})"
        )
    request = task.get("acceptance_review_request")
    if request is not None:
        if is_failed_evidence_request(request):
            raise SystemExit(
                f"Cannot transfer write_scope: {tid} has a failed_evidence acceptance_review_request"
            )
        if isinstance(request, Mapping) and request.get("state") == "declined":
            req_tid = str(request.get("task_id") or "").strip()
            if req_tid and req_tid != tid:
                raise SystemExit(
                    f"Cannot transfer write_scope: {tid} acceptance_review_request.task_id mismatch"
                )
    if not review_allows_current_merge(task, allow_reviewer_seat_chain=True):
        raise SystemExit(
            f"Cannot transfer write_scope: {tid} current merge is rejected by review_allows_current_merge"
        )
    if isinstance(review_handoff, dict) and review_handoff:
        handoff_sha = str(review_handoff.get("candidate_sha") or "").strip()
        if handoff_sha and handoff_sha != candidate_sha:
            raise SystemExit(
                f"Cannot transfer write_scope: {tid} candidate_review_handoff.candidate_sha mismatch"
            )
        handoff_gen = str(review_handoff.get("candidate_generation") or "").strip()
        if handoff_gen and handoff_gen != generation:
            raise SystemExit(
                f"Cannot transfer write_scope: {tid} candidate_review_handoff.candidate_generation mismatch"
            )
    evidence = task.get("acceptance_evidence")
    if isinstance(evidence, dict):
        for ev_key in ("dev_deploy_sha", "operational_acceptance_sha"):
            if ev_key in evidence and str(evidence.get(ev_key) or "").strip() != merge_sha:
                raise SystemExit(
                    f"Cannot transfer write_scope: {tid} acceptance_evidence.{ev_key} does not match merge_sha {merge_sha}"
                )
    if require_git_if_repo and (repo_root / ".git").exists():
        base_ref = _resolve_base_ref(repo_root, None, tid)
        _verify_candidate_and_merge_in_git(repo_root, candidate_sha, merge_sha, base_ref, tid)


def _tip_covered_by_merged_candidate(
    repo_dir: Path,
    tip_ref: str,
    base_ref: str,
    task_id: str,
    task: Mapping[str, Any],
    *,
    target_label: str,
) -> bool:
    """Return True iff ``tip_ref`` is an ancestor of (or equal to) a verified merged candidate of ``task``."""
    merge_sha = str(task.get("merge_sha") or "").strip()
    if merge_sha and merge_sha != "not_applicable" and not _is_valid_full_sha(merge_sha):
        raise SystemExit(f"Invalid merge_sha {merge_sha!r} on {task_id}")
    candidate_sha = str(task.get("candidate_sha") or "").strip()
    if not (merge_sha and merge_sha != "not_applicable" and _is_valid_full_sha(candidate_sha)):
        return False

    _verify_task_merged_candidate_attribution(task, repo_dir, require_git_if_repo=False)
    _verify_candidate_and_merge_in_git(repo_dir, candidate_sha, merge_sha, base_ref, task_id)

    try:
        tip_proc = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--verify", "--quiet", f"{tip_ref}^{{commit}}"],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(
            f"Cannot inspect tip of {target_label} for {task_id}: {exc}"
        ) from exc
    tip_sha = tip_proc.stdout.strip()
    if tip_proc.returncode != 0 or not _is_valid_full_sha(tip_sha):
        raise SystemExit(
            f"Cannot inspect tip of {target_label} for {task_id}: "
            f"{(tip_proc.stderr or tip_proc.stdout).strip() or tip_sha!r}"
        )

    try:
        anc_proc = subprocess.run(
            ["git", "-C", str(repo_dir), "merge-base", "--is-ancestor", tip_sha, candidate_sha],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(
            f"Cannot verify ancestry of {target_label} ({tip_sha}) against candidate_sha {candidate_sha} for {task_id}: {exc}"
        ) from exc
    if anc_proc.returncode == 0:
        return True
    if anc_proc.returncode == 1:
        return False
    raise SystemExit(
        f"Cannot verify ancestry of {target_label} ({tip_sha}) against candidate_sha {candidate_sha} for {task_id}: "
        f"{(anc_proc.stderr or anc_proc.stdout).strip()}"
    )


def _expected_receiving_original_branch(task_id: str, task: Mapping[str, Any]) -> str | None:
    if "execution_branch" in task and task["execution_branch"] not in (None, "", "not_applicable"):
        raw = task["execution_branch"]
        if not isinstance(raw, str):
            return None
        branch = raw.strip()
        if not branch or branch in {"dev", "main", "master"}:
            return None
        return branch
    owner_slug = normalize_agent_id(str(task.get("owner") or ""))
    task_slug = task_id.strip().lower()
    if not owner_slug or not task_slug:
        return None
    return f"{owner_slug}/{task_slug}"


def _allowed_receiving_commit_agents(task: Mapping[str, Any]) -> set[str]:
    owner_norm = normalize_agent_id(str(task.get("owner") or ""))
    if not owner_norm:
        return set()
    allowed = {owner_norm}
    prev_owners = task.get("previous_owners")
    if prev_owners is not None:
        if not isinstance(prev_owners, list):
            return set()
        for entry in prev_owners:
            if not isinstance(entry, str) or not entry.strip():
                return set()
            norm = normalize_agent_id(entry)
            if not norm:
                return set()
            allowed.add(norm)
    return allowed


def _retained_receiving_task_eligibility_error(task_id: str, task: Mapping[str, Any]) -> str | None:
    del task_id
    status = str(task.get("status") or "").strip().lower()
    if status not in ALLOWED_TARGET_STATUSES:
        return f"receiving task status {status!r} is not eligible for retained unmerged work"
    if "mutates_canonical" in task and task.get("mutates_canonical") is not True:
        return f"receiving task is non-writable (mutates_canonical={task.get('mutates_canonical')!r})"
    if "task_class" in task:
        raw_class = task.get("task_class")
        norm_class = raw_class.strip().lower() if isinstance(raw_class, str) else ""
        if norm_class not in WRITABLE_TASK_CLASSES:
            return f"receiving task has non-writable task_class={raw_class!r}"
    for field in PENDING_TASK_APPROVAL_FIELDS:
        if task.get(field):
            return f"receiving task has pending approval field {field}"
    request = task.get("acceptance_review_request")
    if request is not None:
        if (
            not isinstance(request, Mapping)
            or is_failed_evidence_request(request)
            or request.get("state") not in {"declined", "reopened"}
        ):
            return "receiving task has an unresolved acceptance_review_request"
    for sha_field in ("candidate_sha", "merge_sha", "reviewed_sha", "ci_sha"):
        sha_val = str(task.get(sha_field) or "").strip()
        if sha_val and sha_val != "not_applicable":
            return "task already has candidate or merge state; post-candidate commits are not retained"
    if bool(task.get("candidate_review_handoff")):
        return "task already has candidate or merge state; post-candidate commits are not retained"
    return None


def _is_retained_receiving_task_eligible(task_id: str, task: Mapping[str, Any]) -> tuple[bool, str]:
    err = _retained_receiving_task_eligibility_error(task_id, task)
    return (err is None, err or "")


def _git_common_dir(repo_dir: Path) -> Path | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--git-common-dir"],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    out = proc.stdout.strip()
    if proc.returncode != 0 or not out:
        return None
    return (repo_dir / out).resolve()


def _verify_retained_receiving_work(
    repo_dir: Path,
    base_ref: str,
    task_id: str,
    task: Mapping[str, Any],
    *,
    repo_root: Path,
    branch: str | None = None,
    worktree_path: Path | None = None,
    worker: Mapping[str, Any] | None = None,
) -> tuple[bool, str]:
    """Verify that unmerged commits on a receiving card's original branch are safe to retain."""
    eligible, reason = _is_retained_receiving_task_eligible(task_id, task)
    if not eligible:
        return False, reason

    expected_branch = _expected_receiving_original_branch(task_id, task)
    if expected_branch is None:
        return False, "cannot determine original task branch"
    base_branch_name = base_ref.removeprefix("refs/remotes/origin/").removeprefix("origin/")
    if expected_branch == base_branch_name:
        return False, f"expected branch {expected_branch!r} must not be the base branch"

    if worker is not None:
        if str(worker.get("role") or "").strip().lower() == "reviewer":
            return False, "reviewer worker record cannot authorize retained receiving work"
        for key in ("task_branch", "branch"):
            raw_val = worker.get(key)
            if raw_val is not None:
                val = str(raw_val).strip()
                if val and val != expected_branch:
                    return (
                        False,
                        f"worker {key} {val!r} does not match expected original branch {expected_branch!r}",
                    )
        snap = worker.get("request_snapshot")
        snap_meta = snap.get("metadata") if isinstance(snap, Mapping) else None
        if isinstance(snap_meta, Mapping):
            if str(snap_meta.get("dispatch_role") or "").strip().lower() == "reviewer":
                return False, "reviewer dispatch snapshot cannot authorize retained receiving work"
            raw_snap_branch = snap_meta.get("task_branch")
            if raw_snap_branch is not None:
                snap_branch = str(raw_snap_branch).strip()
                if snap_branch and snap_branch != expected_branch:
                    return (
                        False,
                        f"worker snapshot task_branch {snap_branch!r} does not match expected original branch {expected_branch!r}",
                    )

    git_repo = repo_root if (repo_root / ".git").exists() else repo_dir

    def _resolve_commit(target_repo: Path, ref: str, label: str) -> tuple[str | None, str]:
        try:
            proc = subprocess.run(
                ["git", "--no-replace-objects", "-C", str(target_repo), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
                text=True,
                capture_output=True,
                check=False,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return None, f"cannot resolve {label}: {exc}"
        sha = proc.stdout.strip()
        if proc.returncode != 0 or not _is_valid_full_sha(sha):
            return None, f"missing or invalid {label} ({ref})"
        return sha, ""

    if worktree_path is not None:
        try:
            sym_proc = subprocess.run(
                ["git", "-C", str(worktree_path), "symbolic-ref", "--quiet", "--short", "HEAD"],
                text=True,
                capture_output=True,
                check=False,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"cannot inspect worktree HEAD branch: {exc}"
        current_branch = sym_proc.stdout.strip()
        if sym_proc.returncode != 0 or not current_branch:
            return False, f"worktree {worktree_path} is on detached HEAD instead of {expected_branch!r}"
        if current_branch != expected_branch:
            return (
                False,
                f"worktree {worktree_path} is on branch {current_branch!r}, expected {expected_branch!r}",
            )
        head_sha, err = _resolve_commit(worktree_path, "HEAD", f"worktree HEAD at {worktree_path}")
        if head_sha is None:
            return False, err
        if (repo_root / ".git").exists():
            wt_common = _git_common_dir(worktree_path)
            repo_common = _git_common_dir(repo_root)
            if wt_common is None or repo_common is None or wt_common != repo_common:
                return False, f"worktree {worktree_path} does not share git common dir with {repo_root}"
        local_sha, err = _resolve_commit(git_repo, f"refs/heads/{expected_branch}", f"local branch {expected_branch!r}")
        if local_sha is None:
            return False, err
        if head_sha != local_sha:
            return (
                False,
                f"worktree HEAD ({head_sha[:12]}) does not match local branch {expected_branch!r} ({local_sha[:12]})",
            )
    else:
        if branch is None or branch != expected_branch:
            return (
                False,
                f"branch {branch!r} does not match expected original branch {expected_branch!r}",
            )
        local_sha, err = _resolve_commit(git_repo, f"refs/heads/{expected_branch}", f"local branch {expected_branch!r}")
        if local_sha is None:
            return False, err

    try:
        br_proc = subprocess.run(
            ["git", "-C", str(git_repo), "for-each-ref", "--format=%(refname:short)", "refs/heads"],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"cannot enumerate local branches: {exc}"
    if br_proc.returncode != 0:
        return False, f"cannot enumerate local branches: {(br_proc.stderr or br_proc.stdout).strip()}"
    explicit_branches = _explicit_task_branches(task)
    for other_branch in (line.strip() for line in br_proc.stdout.splitlines() if line.strip()):
        if other_branch == expected_branch:
            continue
        if not _task_branch_matches(other_branch, task_id, explicit_branches):
            continue
        try:
            other_cnt = subprocess.run(
                ["git", "-C", str(git_repo), "rev-list", "--count", f"{base_ref}..refs/heads/{other_branch}"],
                text=True,
                capture_output=True,
                check=False,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"cannot inspect sibling branch {other_branch!r}: {exc}"
        if other_cnt.returncode != 0:
            return False, f"cannot inspect sibling branch {other_branch!r}: {(other_cnt.stderr or other_cnt.stdout).strip()}"
        try:
            other_ahead = int(other_cnt.stdout.strip())
        except ValueError:
            return False, f"cannot parse commit count for sibling branch {other_branch!r}"
        if other_ahead > 0:
            return (
                False,
                f"multiple unmerged task branches exist ({expected_branch!r} and {other_branch!r})",
            )

    remote_ref = f"refs/remotes/origin/{expected_branch}"
    remote_sha, err = _resolve_commit(git_repo, remote_ref, f"remote branch {remote_ref}")
    if remote_sha is None:
        return False, f"missing remote branch {remote_ref}"
    if local_sha != remote_sha:
        return (
            False,
            f"local branch {expected_branch!r} ({local_sha[:12]}) diverges from {remote_ref} ({remote_sha[:12]})",
        )

    for cfg_key, expected_val, label in (
        (f"branch.{expected_branch}.remote", "origin", "tracking remote"),
        (f"branch.{expected_branch}.merge", f"refs/heads/{expected_branch}", "tracking merge ref"),
    ):
        try:
            cfg_proc = subprocess.run(
                ["git", "-C", str(git_repo), "config", "--get", cfg_key],
                text=True,
                capture_output=True,
                check=False,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"cannot inspect {label} ({cfg_key}): {exc}"
        if cfg_proc.returncode == 1:
            continue
        if cfg_proc.returncode != 0:
            return False, f"cannot inspect {label} ({cfg_key}): {(cfg_proc.stderr or cfg_proc.stdout).strip()}"
        actual_val = cfg_proc.stdout.strip()
        if actual_val != expected_val:
            return False, f"conflicting {label} {actual_val!r} (expected {expected_val!r})"

    try:
        mb_proc = subprocess.run(
            ["git", "--no-replace-objects", "-C", str(git_repo), "merge-base", "--all", base_ref, local_sha],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"cannot compute merge-base with {base_ref}: {exc}"
    bases = [line.strip() for line in mb_proc.stdout.splitlines() if line.strip()]
    if mb_proc.returncode != 0 or len(bases) != 1 or not _is_valid_full_sha(bases[0]):
        return False, f"branch {expected_branch!r} has no unique valid merge-base with {base_ref} (found {len(bases)})"
    merge_base_sha = bases[0]

    allowed_agents = _allowed_receiving_commit_agents(task)
    if not allowed_agents:
        return False, "missing task owner for commit attribution"

    try:
        log_proc = subprocess.run(
            [
                "git",
                "--no-replace-objects",
                "-C",
                str(git_repo),
                "log",
                "-z",
                "--format=%H %P%x1f%B",
                f"{base_ref}..{local_sha}",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"cannot inspect commit attribution on {expected_branch!r}: {exc}"
    if log_proc.returncode != 0:
        return False, f"cannot inspect commit attribution on {expected_branch!r}: {(log_proc.stderr or log_proc.stdout).strip()}"

    entries = [entry.lstrip("\n") for entry in log_proc.stdout.split("\0") if entry.strip()]
    if not entries:
        return False, f"no commits found in {base_ref}..{local_sha}"

    for entry in entries:
        header, sep, message = entry.partition("\x1f")
        if not sep:
            return False, "malformed commit log entry while verifying attribution"
        parts = header.strip().split()
        if not parts or not _is_valid_full_sha(parts[0]):
            return False, "invalid commit sha while verifying attribution"
        commit_sha = parts[0]
        parents = parts[1:]
        if len(parents) == 0 or len(parents) > 2:
            return False, f"unsupported commit parent count ({len(parents)}) on {commit_sha[:12]}"

        _subject, _sep, body = message.partition("\n")
        found_tids = [m.strip() for m in _COMMIT_TASK_ID_LINE_RE.findall(body)]
        found_agents = [m.strip() for m in _COMMIT_AGENT_LINE_RE.findall(body)]
        has_valid_tid = bool(found_tids) and all(val == task_id for val in found_tids)
        has_valid_agent = bool(found_agents) and all(
            bool(normalize_agent_id(agent)) and normalize_agent_id(agent) in allowed_agents
            for agent in found_agents
        )
        has_valid_trailers = has_valid_tid and has_valid_agent

        if len(parents) == 2:
            second_parent = parents[1]
            if not _is_valid_full_sha(second_parent):
                return False, f"invalid merge parent on {commit_sha[:12]}"
            try:
                anc_proc = subprocess.run(
                    [
                        "git",
                        "--no-replace-objects",
                        "-C",
                        str(git_repo),
                        "merge-base",
                        "--is-ancestor",
                        second_parent,
                        base_ref,
                    ],
                    text=True,
                    capture_output=True,
                    check=False,
                    timeout=15,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                return False, f"cannot verify merge parent on {commit_sha[:12]}: {exc}"
            if anc_proc.returncode != 0:
                return False, f"merge commit {commit_sha[:12]} merges non-base branch {second_parent[:12]}"
            if not has_valid_trailers:
                try:
                    remerge = subprocess.run(
                        [
                            "git",
                            "--no-replace-objects",
                            "-C",
                            str(git_repo),
                            "show",
                            "--remerge-diff",
                            "--format=",
                            "--no-ext-diff",
                            "--no-textconv",
                            commit_sha,
                        ],
                        capture_output=True,
                        check=False,
                        timeout=15,
                    )
                except (OSError, subprocess.SubprocessError) as exc:
                    return False, f"cannot inspect merge commit {commit_sha[:12]}: {exc}"
                if remerge.returncode != 0 or remerge.stdout.strip() or remerge.stderr.strip():
                    return False, f"merge commit {commit_sha[:12]} lacks valid Task-ID/LLM-Agent attribution"
        else:
            if not has_valid_tid:
                return False, f"commit {commit_sha[:12]} lacks matching Task-ID trailer ({found_tids!r})"
            if not has_valid_agent:
                return False, f"commit {commit_sha[:12]} lacks authorized LLM-Agent trailer ({found_agents!r})"

    try:
        existing_scopes = validate_write_scopes_list(
            task.get("write_scopes"),
            allow_empty=False,
            context=f"{task_id}.write_scopes",
        )
    except SystemExit:
        return False, "receiving task has no existing write_scopes to verify retained diff"

    try:
        diff_proc = subprocess.run(
            [
                "git",
                "--no-replace-objects",
                "-C",
                str(git_repo),
                "diff",
                "--name-only",
                "--no-renames",
                "-z",
                merge_base_sha,
                local_sha,
            ],
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"cannot inspect retained diff: {exc}"
    if diff_proc.returncode != 0:
        err_text = os.fsdecode(diff_proc.stderr or diff_proc.stdout).strip()
        return False, f"cannot inspect retained diff: {err_text}"
    in_scope = _landing_in_scope()
    for raw_path in diff_proc.stdout.split(b"\0"):
        if not raw_path:
            continue
        rel_path = os.fsdecode(raw_path)
        if not any(in_scope(rel_path, scope) for scope in existing_scopes):
            return False, f"retained diff touches {rel_path!r} outside existing write_scopes"

    return True, ""


def _guard_ahead_commits(
    repo_dir: Path,
    *,
    tip_ref: str,
    ahead: int,
    base_ref: str,
    task_id: str,
    task: Mapping[str, Any],
    target_label: str,
    error_subject: str,
    repo_root: Path,
    allow_retained_unmerged: bool = False,
    branch: str | None = None,
    worktree_path: Path | None = None,
    worker: Mapping[str, Any] | None = None,
) -> None:
    if ahead <= 0:
        return
    if _tip_covered_by_merged_candidate(
        repo_dir,
        tip_ref,
        base_ref,
        task_id,
        task,
        target_label=target_label,
    ):
        return
    if allow_retained_unmerged:
        ok, detail = _verify_retained_receiving_work(
            repo_dir,
            base_ref,
            task_id,
            task,
            repo_root=repo_root,
            branch=branch,
            worktree_path=worktree_path,
            worker=worker,
        )
        if ok:
            return
        raise SystemExit(
            f"Unmerged local commits ({ahead}) exist {error_subject} (retained work not verified: {detail})"
        )
    raise SystemExit(
        f"Unmerged local commits ({ahead}) exist {error_subject}"
    )


def _is_provisioned_node_modules_link(worktree_path: Path, relative: str, repo_root: Path) -> bool:
    """A dependency link the supervisor put into the worktree, pointing at the same place in the canonical checkout.

    ``.gitignore`` lists ``node_modules/``, which matches directories but not
    links, so git reports it as untracked. The link holds no work of its own.
    """
    parts = relative.split("/")
    if parts[-1] != "node_modules" or not (len(parts) == 1 or len(parts) == 3 and parts[0] in {"apps", "packages"}):
        return False
    try:
        return os.readlink(worktree_path / relative) == str(repo_root / relative)
    except OSError:
        return False


def _check_worker_worktree_clean(
    worktree_path: Path,
    task_id: str,
    task: Mapping[str, Any],
    worker: Mapping[str, Any] | None = None,
    *,
    repo_root: Path,
    allow_retained_unmerged: bool = False,
) -> None:
    try:
        status_proc = subprocess.run(
            ["git", "-C", str(worktree_path), "status", "--porcelain", "-z", "--untracked-files=all"],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(
            f"Cannot verify worktree cleanliness for {task_id} at {worktree_path}: {exc}"
        ) from exc
    if status_proc.returncode != 0:
        raise SystemExit(
            f"Cannot verify worktree cleanliness for {task_id} at {worktree_path}: "
            f"{(status_proc.stderr or status_proc.stdout).strip()}"
        )
    if any(
        entry and not (
            entry.startswith("?? ")
            and _is_provisioned_node_modules_link(worktree_path, entry[3:], repo_root.resolve())
        )
        for entry in status_proc.stdout.split("\0")
    ):
        raise SystemExit(
            f"Unsaved uncommitted changes in worktree for {task_id} at {worktree_path}"
        )

    merge_sha = str(task.get("merge_sha") or "").strip()
    if merge_sha and merge_sha != "not_applicable" and not _is_valid_full_sha(merge_sha):
        raise SystemExit(f"Invalid merge_sha {merge_sha!r} on {task_id}")

    base_ref = _resolve_base_ref(worktree_path, worker, task_id)

    try:
        rev_list = subprocess.run(
            ["git", "-C", str(worktree_path), "rev-list", "--count", f"{base_ref}..HEAD"],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(
            f"Cannot verify unmerged local commits for {task_id} at {worktree_path}: {exc}"
        ) from exc
    if rev_list.returncode != 0:
        raise SystemExit(
            f"Cannot verify unmerged local commits for {task_id} at {worktree_path}: "
            f"{(rev_list.stderr or rev_list.stdout).strip()}"
        )
    try:
        ahead = int(rev_list.stdout.strip())
    except ValueError as exc:
        raise SystemExit(
            f"Cannot parse unmerged commit count for {task_id} at {worktree_path}: {rev_list.stdout!r}"
        ) from exc
    _guard_ahead_commits(
        worktree_path,
        tip_ref="HEAD",
        ahead=ahead,
        base_ref=base_ref,
        task_id=task_id,
        task=task,
        target_label=f"worktree {worktree_path}",
        error_subject=f"in worktree for {task_id} at {worktree_path}",
        repo_root=repo_root,
        allow_retained_unmerged=allow_retained_unmerged,
        worktree_path=worktree_path,
        worker=worker,
    )


def _check_worker_deliverable_consumed(
    run_id: str,
    worker: Mapping[str, Any],
    task_id: str,
) -> None:
    if worker_delivery_unverified(run_id, worker):
        raise SystemExit(
            f"Cannot transfer write_scope: {task_id} worker {worker.get('run_id') or run_id or '<unknown>'} "
            "has unconsumed or mismatched worker deliverable"
        )


def _task_id_text(value: Any, where: str) -> str:
    """An identifier as text. Anything else names nobody, and ``str()`` would make it look like another card."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise SystemExit(f"Cannot verify {where}: its identifier {value!r} must be text")
    return value.strip()


def _pending_handoff_key_matches(entry: Any, task_ids: AbstractSet[str]) -> bool:
    if isinstance(entry, str):
        text = entry.strip()
        if not text:
            return True
        body = text[len("handoff:"):] if text.startswith("handoff:") else text
        # The board may not have had this rule for ids when the key was written.
        if any(key.startswith(f"{task_id}|") for key in (text, body) for task_id in task_ids):
            return True
        if "|" in body:
            parts = body.split("|", 4)
            if len(parts) != 5 or not parts[0].strip():
                return True  # Malformed watch_events.handoff_key -> fail closed
            return parts[0].strip() in task_ids
        if body in task_ids:
            return True
        return True  # Unrecognized format -> fail closed
    if isinstance(entry, Mapping):
        tid = _task_id_text(entry.get("task_id"), "a pending handoff key")
        if not tid:
            return True
        return tid in task_ids
    return True  # Unknown entry shape -> fail closed


def _explicit_task_branches(task: Mapping[str, Any]) -> set[str]:
    named = {str(task.get(key) or "").strip() for key in ("execution_branch", "candidate_branch")}
    return named - {"", "not_applicable"}


def _task_branch_matches(branch: str, task_id: str, explicit_branches: AbstractSet[str]) -> bool:
    if branch and branch in explicit_branches:
        return True
    if not branch or branch in {"dev", "main", "master"}:
        return False  # Everyone's, unless the card itself was sent there.
    slug = task_id.lower()
    return branch.lower() == slug or branch.lower().endswith(f"/{slug}")


def _task_worktree_name_re(task_id: str) -> re.Pattern[str]:
    """Names the supervisor gives the worktrees of a card, for its owner and for reviews of a candidate."""
    slug = re.sub(r"[^a-z0-9._-]+", "-", task_id.lower()).strip("-")
    return re.compile(
        rf"^(?:[a-z0-9._-]+-)?{re.escape(slug)}(?:-[0-9a-f]{{12}})?"
        r"(?:-\d+|-(?:wt|rev)-\d{8}t\d{6}z-[0-9a-f]{8})?$"
    )


def _registered_worktrees(repo_root: Path) -> list[dict[str, str]]:
    if not (repo_root / ".git").exists():
        return []
    try:
        wt_proc = subprocess.run(
            ["git", "-C", str(repo_root), "worktree", "list", "--porcelain"],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Cannot enumerate registered git worktrees at {repo_root}: {exc}") from exc
    if wt_proc.returncode != 0:
        raise SystemExit(
            f"Cannot enumerate registered git worktrees at {repo_root}: {(wt_proc.stderr or wt_proc.stdout).strip()}"
        )

    registered_wts: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in wt_proc.stdout.splitlines():
        if not line.strip():
            if current:
                registered_wts.append(current)
                current = {}
            continue
        if line.startswith("worktree "):
            current["worktree"] = line[len("worktree "):].strip()
        elif line.startswith("branch "):
            ref = line[len("branch "):].strip()
            if ref.startswith("refs/heads/"):
                current["branch"] = ref[len("refs/heads/"):]
            else:
                current["branch"] = ref
    if current:
        registered_wts.append(current)
    return registered_wts


def registered_place(path: Path) -> Path:
    """``path`` with its directory resolved, but not what it may itself be a link to."""
    return path.parent.resolve() / path.name


def is_registered_worktree(repo_root: Path, path: Path) -> bool:
    """Whether what is at ``path`` is the worktree this repository registered there.

    A link, another repository or a plain directory can stand in its place while
    the worktree and whatever is unsaved in it are somewhere else. Git answers
    for whatever it finds, so ask it which repository, which registration, and
    where that one belongs.
    """
    def git_dirs(directory: Path) -> tuple[Path, Path, Path] | None:
        try:
            proc = subprocess.run(
                ["git", "-C", str(directory), "rev-parse", "--show-toplevel", "--absolute-git-dir", "--git-common-dir"],
                capture_output=True, check=False, timeout=15,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        lines = os.fsdecode(proc.stdout).splitlines()
        if proc.returncode != 0 or len(lines) != 3:
            return None
        return Path(lines[0]).resolve(), Path(lines[1]).resolve(), (directory / lines[2]).resolve()

    place = registered_place(path)
    if place.is_symlink() or not place.is_dir():
        return False
    found, ours = git_dirs(place), git_dirs(repo_root)
    if found is None or ours is None:
        return False
    toplevel, git_dir, common_dir = found
    if toplevel != place or common_dir != ours[2] or git_dir == common_dir:
        return False
    try:
        registered = (git_dir / "gitdir").read_text(encoding="utf-8").rstrip("\n")
    except (OSError, ValueError):
        return False
    return registered_place((git_dir / registered).parent) == place


def _current_places_of_worktrees(repo_root: Path, worker: Mapping[str, Any]) -> list[Path]:
    """Where the worktrees of this attempt are registered now; nothing for one that is not known or was removed."""
    if not (repo_root / ".git").exists():
        return []
    places: list[Path] = []
    for name in worktrees_of_attempt(worker):
        registration = Path(name)
        if not registration.is_dir():
            continue
        try:
            registered = (registration / "gitdir").read_text(encoding="utf-8").rstrip("\n")
        except (OSError, ValueError) as exc:
            raise SystemExit(f"Cannot tell where the worktree registered as {registration} is: {exc}") from exc
        places.append(registered_place((registration / registered).parent))
    return places


def _refuse_missing_registered_worktree(path: Path, task_id: str) -> None:
    """A merge accounts for its candidate, not for what else the worktree held or was given later."""
    raise SystemExit(
        f"Cannot verify disappeared worktree {path} for {task_id}: it is still registered, so nothing accounts for "
        "unsaved work in it. Restore it, or once nothing in it is needed run git worktree prune"
    )


def _check_shared_checkout_saved(repo_root: Path, task_id: str, branch: str, scopes: Sequence[str]) -> None:
    """The canonical checkout is on the card's branch, so unsaved files under ``scopes`` are the card's work.

    Everyone uses that checkout and the control plane keeps its own files there,
    so nothing outside the scopes says anything about the card.
    """
    try:
        status_proc = subprocess.run(
            ["git", "-C", str(repo_root), "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all"],
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Cannot verify unsaved files of {task_id} at {repo_root}: {exc}") from exc
    if status_proc.returncode != 0:
        raise SystemExit(
            f"Cannot verify unsaved files of {task_id} at {repo_root}: {os.fsdecode(status_proc.stderr).strip()}"
        )
    in_scope = _landing_in_scope()
    for entry in status_proc.stdout.split(b"\0"):
        path = os.fsdecode(entry[3:])
        # A repository inside this one is listed as a directory, whatever it holds.
        if path and any(
            in_scope(path, scope) or path.endswith("/") and _directory_meets_scope(path, scope) for scope in scopes
        ):
            raise SystemExit(
                f"Unsaved uncommitted changes for {task_id} in the canonical checkout {repo_root}, which is on its "
                f"branch {branch}: {path!r}"
            )


def _directory_meets_scope(directory: str, scope: str) -> bool:
    try:
        return scopes_overlap(directory, scope)
    except SystemExit:
        return True  # A name that is no valid scope could still hold the files of one.


def _guard_task_git_workspaces_and_branches(
    repo_root: Path,
    task_ids: tuple[str, str],
    tasks_by_id: Mapping[str, Mapping[str, Any]],
    active_roots: AbstractSet[str],
    *,
    retained_unmerged_task_ids: AbstractSet[str] = frozenset(),
) -> None:
    if not (repo_root / ".git").exists():
        return
    registered_wts = _registered_worktrees(repo_root)
    try:
        br_proc = subprocess.run(
            ["git", "-C", str(repo_root), "for-each-ref", "--format=%(refname:short)", "refs/heads"],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Cannot enumerate local git branches at {repo_root}: {exc}") from exc
    if br_proc.returncode != 0:
        raise SystemExit(
            f"Cannot enumerate local git branches at {repo_root}: {(br_proc.stderr or br_proc.stdout).strip()}"
        )
    local_branches = [line.strip() for line in br_proc.stdout.splitlines() if line.strip()]

    repo_resolved = repo_root.resolve()
    both_scopes = [
        scope
        for tid in dict.fromkeys(task_ids)
        for scope in validate_write_scopes_list(
            tasks_by_id[tid].get("write_scopes") or [], allow_empty=True, context=f"{tid}.write_scopes"
        )
    ]
    for tid in dict.fromkeys(task_ids):
        task = tasks_by_id[tid]
        allow_retained = tid in retained_unmerged_task_ids
        explicit_branches = _explicit_task_branches(task)
        wt_name_re = _task_worktree_name_re(tid)

        for wt in registered_wts:
            wt_raw = wt.get("worktree", "")
            if not wt_raw:
                continue
            wt_path = Path(wt_raw).expanduser()
            wt_resolved = wt_path.resolve()
            wt_branch = wt.get("branch", "")
            # By where it was registered: a link may lead here from the place of a worktree that is gone.
            if registered_place(wt_path) == repo_resolved:
                if _task_branch_matches(wt_branch, tid, explicit_branches):
                    _check_shared_checkout_saved(repo_root, tid, wt_branch, both_scopes)
                continue
            name_matches = bool(wt_name_re.fullmatch(wt_path.name.lower()))
            if not (_task_branch_matches(wt_branch, tid, explicit_branches) or name_matches):
                continue
            if str(wt_resolved) in active_roots:
                raise SystemExit(
                    f"Cannot transfer write_scope: registered worktree {wt_path} for {tid} is still held by an active worker"
                )
            _check_registered_worktree_saved(
                repo_root,
                wt_path,
                tid,
                task,
                allow_retained_unmerged=allow_retained,
            )

        for branch in local_branches:
            if not _task_branch_matches(branch, tid, explicit_branches):
                continue
            base_ref = _resolve_base_ref(repo_root, None, tid)
            try:
                rev_list = subprocess.run(
                    ["git", "-C", str(repo_root), "rev-list", "--count", f"{base_ref}..refs/heads/{branch}"],
                    text=True,
                    capture_output=True,
                    check=False,
                    timeout=15,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise SystemExit(
                    f"Cannot verify branch {branch} for {tid} at {repo_root}: {exc}"
                ) from exc
            if rev_list.returncode != 0:
                raise SystemExit(
                    f"Cannot verify branch {branch} for {tid} at {repo_root}: {(rev_list.stderr or rev_list.stdout).strip()}"
                )
            try:
                ahead = int(rev_list.stdout.strip())
            except ValueError as exc:
                raise SystemExit(
                    f"Cannot parse commit count on branch {branch} for {tid}: {rev_list.stdout!r}"
                ) from exc
            _guard_ahead_commits(
                repo_root,
                tip_ref=f"refs/heads/{branch}",
                ahead=ahead,
                base_ref=base_ref,
                task_id=tid,
                task=task,
                target_label=f"branch {branch}",
                error_subject=f"on branch {branch} for {tid}",
                repo_root=repo_root,
                allow_retained_unmerged=allow_retained,
                branch=branch,
            )


def _live_worker_pid(worker: Mapping[str, Any], label: str) -> int | None:
    """PID of the worker's process if it still runs, including one a stopped supervisor set aside."""
    for raw_pid in (worker.get("pid"), worker.get("stopped_pid")):
        if raw_pid is None:
            continue
        try:
            pid = int(raw_pid)
        except (TypeError, ValueError) as exc:
            raise SystemExit(f"Cannot verify worker PID for {label}: {raw_pid!r}") from exc
        if _pid_is_alive(pid):
            return pid
    return None


def _runs_as_process(run_id: str, record: Mapping[str, Any]) -> bool:
    """Whether this run is a process that still goes on; one with its number on an inbox says nothing about who has read that."""
    return _live_worker_pid(record, f"run {run_id}") is not None and not is_inbox_delivery(record)


def _delivery_still_open(run_id: str, worker: Mapping[str, Any], task: Mapping[str, Any] | None) -> bool:
    """A delivery no exit can end: without a known PID, only a committed receipt settles it."""
    return end_is_unknown(worker) and delivery_receipt(run_id, worker, task) is None


def settle_delivery_hint(run_id: str, task_id: str, *, given_up: bool = False) -> str:
    """How to say that a run is over; one that was ``given_up`` has no say about the card any more."""
    final = f"{DELIVERY_FINAL_ENV}=1 ORCH_RUN_ID={run_id} ai-status.sh progress {task_id} <reason>"
    return "once it is confirmed finished, the owner of the card records its outcome with " + (
        final if given_up else
        f"ORCH_RUN_ID={run_id} ai-status.sh blocker {task_id} <reason> <waiting-for>, or on a closed card {final}"
    )


def _launched_run_id(
    state_file: Path, runtime_state: Mapping[str, Any], lease_id: str, record: Mapping[str, Any],
) -> str | None:
    """The run id of a launch the state file has not taken over yet, if the launch left it and it says who is meant."""
    if record.get("delivery_phase") != "delivering":
        return None
    try:
        launched = read_state_document(launch_record_path(state_file, lease_id))
    except (OSError, ValueError):
        return None
    run_id = str((launched or {}).get("run_id") or "")
    if not run_id or launched.get("name_has_traces", False) is not False or name_is_shared(
        runtime_state, run_id, lease_id, record,
    ):
        return None  # Whoever goes by that name alone can be of an earlier run.
    return run_id


def _runs_on_file(runtime_state: Mapping[str, Any]) -> Iterator[tuple[str, Mapping[str, Any], bool]]:
    """Every run the runtime state has, with whether it is on file as a lease or as evidence."""
    maintenance = runtime_state.get("maintenance")
    pruned = maintenance.get("pruned_worker_evidence") if isinstance(maintenance, Mapping) else None
    for records, tracked in ((runtime_state.get("workers"), True), (pruned, False)):
        for run_id, record in (records.items() if isinstance(records, Mapping) else ()):
            if isinstance(record, Mapping):
                yield run_id, record, tracked


def _standing(
    run_id: str, record: Mapping[str, Any], tasks_by_id: Mapping[str, Mapping[str, Any]], *, tracked: bool,
) -> str:
    """"live" with a process, "open", "given up" or "ended".

    One that was given up holds nothing any more, but its end is still to be told.
    """
    if _runs_as_process(run_id, record):
        return "live"
    closed = not tracked or str(record.get("status") or "").strip().lower() in TERMINAL_WORKER_STATUSES
    if closed and not end_is_unknown(record) or (
        delivery_receipt(run_id, record, tasks_by_id.get(card_of_lease(record))) is not None
    ):
        return "ended"
    return "given up" if closed and not delivery_is_unsettled(record) else "open"


def _run_lease(
    state_file: Path, runtime_state: Mapping[str, Any], run_id: str, lease_id: str,
    tasks_by_id: Mapping[str, Mapping[str, Any]],
) -> tuple[str | None, str, Mapping[str, Any]]:
    """What the runtime state says of this run, with the name it is on file under; None without a record of it.

    A run goes by its own name, and until the launch is on file by that of the
    reservation. If an earlier run had the same name, only the reservation tells
    the two apart, so whoever does not name it is taken for the earlier one.
    """
    if run_was_dropped(runtime_state, run_id) and not any(
        record.get("name_used_before") and record.get("reservation_id") == run_id for _, record, _ in _runs_on_file(runtime_state)
    ):
        return "ended", run_id, {}
    standing, name, found = None, run_id, {}
    for key, record, tracked in _runs_on_file(runtime_state):
        reservation = str(record.get("reservation_id") or "")
        names = {
            key, record.get("run_id"), record.get("launched_run_id"), _launched_run_id(state_file, runtime_state, key, record),
        }
        if record.get("name_used_before"):
            names.add(reservation)
        if run_id not in names and (not lease_id or lease_id not in names):
            continue
        now = _standing(key, record, tasks_by_id, tracked=tracked)
        if reservation not in (run_id, lease_id) and (
            record.get("name_used_before") or lease_id and reservation and key != lease_id
        ):
            now = "ended"  # That was another delivery.
        if now == "live":
            return now, key, record
        if now == "ended" or standing is None:
            standing, name, found = now, key, record
    return standing, name, found


def reservation_on_file(run_id: str, *, status_file: Path, environ: Mapping[str, str] | None = None) -> str:
    """The reservation this run was started with, as the runtime state has it; empty if that does not say, or says two.

    A run that only gives its own name leaves nothing else that ties the two
    together once its record is gone.
    """
    state_file = _resolve_runtime_guard_paths(status_file, os.environ if environ is None else environ)[0]
    try:
        runtime_state = read_state_document(state_file) or {}
    except (OSError, ValueError):
        return ""
    found = {
        str(record.get("reservation_id") or (key if _is_open_reservation(runtime_state, key) else ""))
        for key, record, _ in _runs_on_file(runtime_state)
        if run_id in {key, *names_of_run(record), _launched_run_id(state_file, runtime_state, key, record)}
    } - {""}
    return found.pop() if len(found) == 1 else ""


def _is_open_reservation(runtime_state: Mapping[str, Any], lease_id: str) -> bool:
    """Whether the launch this was taken for is not on file yet under a name of its own."""
    return any(
        key == lease_id and tracked and record.get("delivery_phase") == "delivering"
        for key, record, tracked in _runs_on_file(runtime_state)
    )


def _has_made_way(parent: Mapping[str, Any]) -> bool:
    """Whether an attempt another one was started to follow can have been over by then."""
    return (
        _live_worker_pid(parent, f"run {parent.get('run_id')}") is None and not delivery_is_unsettled(parent)
        and str(parent.get("status") or "").strip().lower() not in {"waiting_approval", "suspended_approval"}
    )


def _others_on_card(
    runtime_state: Mapping[str, Any], run_id: str, lease: Mapping[str, Any], task_id: str,
    tasks_by_id: Mapping[str, Mapping[str, Any]],
) -> list[str]:
    """Other runs on file that keep this one from working on its card.

    No dispatch starts a second one, but an older release or a copy from
    elsewhere can have left two. Then the only one with a process goes on, and
    between two processes, or without any, nobody can tell whose the card is. An
    attempt this one was started to follow is over, even if the file is yet to say
    so, unless that says that it is still owed a report or a decision.
    """
    if not lease_occupies_card(lease):
        return []
    others = {
        key: _standing(key, record, tasks_by_id, tracked=tracked) for key, record, tracked in _runs_on_file(runtime_state)
        if key != run_id and task_id in _cards_of(record, f"the card of run {key}") and lease_occupies_card(record)
        and not (key == lease.get("parent_run_id") and _has_made_way(record))
    }
    going_on = {"live"} if _runs_as_process(run_id, lease) else {"live", "open"}
    return sorted(key for key, standing in others.items() if standing in going_on)


def receipts_awaiting_settlement(
    task: Mapping[str, Any], *, status_file: Path, environ: Mapping[str, str] | None = None,
) -> set[str]:
    """Receipts of ``task`` the runtime state has not taken over yet.

    Dropping one of those would make its ended run look open again, for good: the
    supervisor settles a delivery by its receipt.
    """
    receipts = task.get("worker_outcomes")
    if not isinstance(receipts, Mapping):
        return set()
    state_file = _resolve_runtime_guard_paths(status_file, os.environ if environ is None else environ)[0]
    try:
        runtime_state = read_state_document(state_file)
    except (OSError, ValueError):
        return {str(run_id) for run_id in receipts}  # Nobody can tell which ones are still needed.
    if (
        state_file_existed(state_file, status_file) if runtime_state is None
        else state_file_fault(state_file, runtime_state, status_file)
    ):
        return {str(run_id) for run_id in receipts}
    maintenance = (runtime_state or {}).get("maintenance")
    awaiting: set[str] = set()
    for records in (
        (runtime_state or {}).get("workers"),
        maintenance.get("pruned_worker_evidence") if isinstance(maintenance, Mapping) else None,
    ):
        for run_id, record in (records.items() if isinstance(records, Mapping) else ()):
            if not isinstance(record, Mapping) or not (
                delivery_is_unsettled(record)
                or str(record.get("status") or "").strip().lower() not in TERMINAL_WORKER_STATUSES
            ):
                continue
            settled = delivery_receipt(run_id, record, task)
            if settled is not None:
                awaiting.add(settled[0])
    return awaiting


def _lease_is_for_coordination(lease: Mapping[str, Any]) -> bool:
    """A chair or planning run looks after the board; without a card's scopes its lease is for no card in particular."""
    snapshot = lease.get("request_snapshot") if isinstance(lease.get("request_snapshot"), Mapping) else {}
    metadata = snapshot.get("metadata") if isinstance(snapshot.get("metadata"), Mapping) else {}
    if metadata.get("dispatch_role") in {"owner", "reviewer"} or claims_write_scopes(task_given_to(snapshot)):
        return False
    return in_control_mode(metadata, lease.get("role"))


def _lease_scopes_are_current(lease: Mapping[str, Any], card: Mapping[str, Any]) -> bool:
    """Whether the card still grants all it did when this lease was taken.

    Scopes only change while nobody holds the card, so a lease from before a
    change has ended, whatever became of its receipt and its record.
    """
    given = task_given_to(lease.get("request_snapshot")) or {}
    if (given.get("write_scope_version") or 0) != (card.get("write_scope_version") or 0):
        return False
    return all(scope in (card.get("write_scopes") or []) for scope in given.get("write_scopes") or [])


def guard_run_lease(
    state: Mapping[str, Any],
    command: str,
    args: Sequence[str],
    *,
    status_file: Path,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Refuse a run without a lease, on another card than its lease is for, or on scopes that moved since.

    Returns whether this command may only record that its run is over: the scopes
    moved, another run has the card as well, or the supervisor gave this one up
    without having seen it end, so the run has no say about the card, but its
    delivery still has to be settled.

    A run that has ended has no lease; its scopes may belong to someone else by
    now. Receipts and worker history are bounded, so finding no trace of a run
    says nothing in its favour: every dispatch puts its lease on disk before the
    new process can write to the board, and it stays there until the run ends.
    Only a process the supervisor still tracks keeps its lease past a receipt.
    Everything else, above all someone reading an old inbox payload, needs a new
    dispatch, which takes a new lease under a new run id.
    """
    env = os.environ if environ is None else environ
    run_id = str(env.get("ORCH_RUN_ID") or "").strip()
    if not run_id or (
        # Not the run itself: the supervisor records what a finished process left behind.
        command == "system-block"
        and env.get("AI_NAME") == "Supervisor"
        and env.get("AI_STATUS_PRODUCER") == "worker_result_recovery"
    ):
        return False
    lease_id = str(env.get("ORCH_DISPATCH_LEASE_ID") or "").strip()
    tasks_by_id = {
        str(task.get("id") or "").strip(): task
        for task in state.get("tasks") or [] if isinstance(task, Mapping)
    }
    reported = any(
        receipt_is_ending(receipt, reviewer=receipt.get("role") == "reviewer")
        for task in tasks_by_id.values()
        for key, receipt in (
            task["worker_outcomes"].items() if isinstance(task.get("worker_outcomes"), Mapping) else ()
        )
        if isinstance(receipt, Mapping)
        and (key == run_id or lease_id and lease_id in {key, receipt.get("lease_id")})
    )
    state_file = _resolve_runtime_guard_paths(status_file, env)[0]
    if not state_file.exists() and not state_file_existed(state_file, status_file):
        return False  # A board without a supervisor has no leases to protect.
    try:
        runtime_state = read_state_document(state_file)
        if runtime_state is None:
            raise ValueError(f"{state_file} is missing or empty")
        refuse_incomplete_state(state_file, runtime_state, status_file)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Cannot verify the lease of run {run_id}: {exc}") from exc
    standing, name, lease = _run_lease(state_file, runtime_state, run_id, lease_id, tasks_by_id)
    given_up = standing == "given up"
    if lease_id and name != lease_id and _is_open_reservation(runtime_state, lease_id):
        raise SystemExit(
            f"Run {run_id} is the name of an earlier run, so it does not say which of the two is meant. The delivery of this "
            f"reservation goes by ORCH_RUN_ID={lease_id}"
        )
    if standing == "ended" or (reported and standing != "live") or given_up and _lease_is_for_coordination(lease):
        raise SystemExit(
            f"Run {run_id} has already ended and holds no lease any more. Wait for a new dispatch; "
            "it comes with its own ORCH_RUN_ID" + (
                f", or with the name of an earlier run and ORCH_DISPATCH_LEASE_ID={lease['reservation_id']}"
                if lease.get("name_used_before") else ""
            )
        )
    if standing is None:
        raise SystemExit(
            f"Run {run_id} holds no lease: it ended long ago or was never dispatched. Wait for a new dispatch, "
            "or leave ORCH_RUN_ID out if this is not a dispatched run"
        )
    leased_ids = _cards_of(lease, f"the card of run {run_id}")
    if _lease_is_for_coordination(lease):
        return False
    if not leased_ids:
        raise SystemExit(f"Run {run_id} was dispatched without a card and cannot work on one")
    if len(leased_ids) > 1:
        raise SystemExit(f"Run {run_id} was dispatched for {' and '.join(leased_ids)}, so nobody can say which one it may work on")
    task_id = str(args[0]).strip() if args else ""
    if task_id not in leased_ids:
        raise SystemExit(
            f"Run {run_id} was dispatched for {leased_ids[0]} and cannot mutate a different task"
        )
    card = tasks_by_id.get(task_id)
    if card is None:
        if given_up or claims_write_scopes(task_given_to(lease.get("request_snapshot"))):
            raise SystemExit(f"Run {run_id} was dispatched for {task_id}, which is not on the board")
        return False
    others = _others_on_card(runtime_state, name, lease, task_id, tasks_by_id)
    if not given_up and not others and _lease_scopes_are_current(lease, card):
        return False
    if command != "progress" or str(env.get(DELIVERY_FINAL_ENV) or "").strip() != "1":
        if given_up:
            raise SystemExit(
                f"Run {run_id} was given up without having been seen to end and may not work on {task_id} any more. Wait "
                f"for a new dispatch; {settle_delivery_hint(run_id, task_id, given_up=True)}"
            )
        if others:
            raise SystemExit(
                f"Run {run_id} is not the only one on file that works on {task_id}: {', '.join(others)} may still do so "
                f"too. This one can only go on once they have ended; to report this one as over, set "
                f"{DELIVERY_FINAL_ENV}=1 ORCH_RUN_ID={run_id} for ai-status.sh progress {task_id} <reason>"
            )
        raise SystemExit(
            f"Run {run_id} was dispatched before the write_scopes of {task_id} changed and may not work on it any "
            f"more. Wait for a new dispatch; to report this one as over, set {DELIVERY_FINAL_ENV}=1 ORCH_RUN_ID={run_id} "
            f"for ai-status.sh progress {task_id} <reason>"
        )
    return True


def close_superseded_run(
    state: Mapping[str, Any], args: Sequence[str], *, environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Check the closing ``progress`` of a run whose scopes moved; returns its log entry and leaves the card alone.

    An ordinary ``progress`` would put the card back to work, drop its candidate
    and answer its handoffs. The receipt is all this run may still leave.
    """
    env = os.environ if environ is None else environ
    if len(args) < 2:
        raise SystemExit("Usage: progress <task-id> <message>")
    task_id, message = str(args[0]).strip(), args[1]
    validate_next_text(message)
    actor = str(env.get("AI_NAME") or "").strip()
    owner = next((task.get("owner") for task in _iter_validated_tasks(state) if task.get("id") == task_id), None)
    if not actor or owner != actor:
        raise SystemExit(f"Only the owner ({owner}) can close a run of {task_id}")
    return {
        "ts": _iso_now(), "agent": actor, "type": "delivery_closed", "task_id": task_id, "message": message,
        "worker_run_id": str(env.get("ORCH_RUN_ID") or "").strip(),
    }


def _check_registered_worktree_saved(
    repo_root: Path,
    path: Path,
    task_id: str,
    task: Mapping[str, Any],
    worker: Mapping[str, Any] | None = None,
    *,
    allow_retained_unmerged: bool = False,
) -> None:
    if not path.exists():
        _refuse_missing_registered_worktree(path, task_id)
    if not is_registered_worktree(repo_root, path):
        raise SystemExit(
            f"Cannot verify registered worktree {path} for {task_id}: something else is in its place, so nothing "
            "accounts for unsaved work in it. Put it back, or once nothing in it is needed remove what is there "
            "and run git worktree prune"
        )
    _check_worker_worktree_clean(
        path,
        task_id,
        task,
        worker=worker,
        repo_root=repo_root,
        allow_retained_unmerged=allow_retained_unmerged,
    )


def _check_worker_evidence_entry(
    run_id: str,
    worker: Mapping[str, Any],
    wtid: str,
    task: Mapping[str, Any],
    repo_root: Path,
    active_roots: AbstractSet[str],
    *,
    require_terminal: bool,
    allow_retained_unmerged: bool = False,
) -> None:
    if require_terminal:
        wstatus = str(worker.get("status") or "").strip().lower()
        if is_active_worker(worker) or wstatus not in TERMINAL_WORKER_STATUSES:
            raise SystemExit(
                f"Cannot transfer write_scope: {wtid} has active or unknown worker lease {run_id} (status={wstatus!r})"
            )
    pid = _live_worker_pid(worker, f"{wtid} lease {run_id}")
    if pid is not None:
        raise SystemExit(
            f"Cannot transfer write_scope: {wtid} worker {run_id} PID {pid} is still alive"
        )
    if _delivery_still_open(run_id, worker, task):
        raise SystemExit(
            f"Cannot transfer write_scope: {wtid} delivery {run_id} has no recorded end; "
            f"{settle_delivery_hint(run_id, wtid, given_up=not delivery_is_unsettled(worker))}"
        )
    _check_worker_deliverable_consumed(run_id, worker, wtid)
    named = worker_workspace_paths(worker)
    # Its worktree can have been moved, and another one made where it was.
    for now_at in _current_places_of_worktrees(repo_root, worker):
        if now_at in {registered_place(path.expanduser()) for path in named}:
            continue
        if str(now_at.resolve()) in active_roots:
            raise SystemExit(
                f"Cannot transfer write_scope: workspace {now_at} of {wtid} is still held by an active worker"
            )
        _check_registered_worktree_saved(
            repo_root,
            now_at,
            wtid,
            task,
            worker,
            allow_retained_unmerged=allow_retained_unmerged,
        )
    for wt_path in named:
        resolved_wt = str(wt_path.expanduser().resolve())
        if resolved_wt in active_roots:
            raise SystemExit(
                f"Cannot transfer write_scope: workspace {wt_path} for {wtid} is still held by an active worker"
            )
        if not wt_path.exists():
            if any(
                str(Path(entry.get("worktree", "")).resolve()) == resolved_wt for entry in _registered_worktrees(repo_root)
            ):
                _refuse_missing_registered_worktree(wt_path, wtid)
            merge_sha = str(task.get("merge_sha") or "").strip()
            if (
                merge_sha
                and merge_sha != "not_applicable"
                and _is_valid_full_sha(merge_sha)
                and (repo_root / ".git").exists()
            ):
                _verify_task_merged_candidate_attribution(task, repo_root, require_git_if_repo=True)
                continue
            raise SystemExit(
                f"Cannot verify disappeared worktree {wt_path} for {wtid}"
            )
        _check_worker_worktree_clean(
            wt_path,
            wtid,
            task,
            worker=worker,
            repo_root=repo_root,
            allow_retained_unmerged=allow_retained_unmerged,
        )


def _check_nobodys_results(
    run_id: str, worker: Mapping[str, Any], repo_root: Path, active_roots: AbstractSet[str],
) -> None:
    """What a run left behind that does not say which card it was for could be the work of either of these two."""
    if owner_is_unknown(worker):
        _check_worker_evidence_entry(
            run_id, worker, f"a card that run {run_id} does not name", {}, repo_root, active_roots, require_terminal=False,
        )


def _cards_of(record: Mapping[str, Any], where: str, *, names: Callable[[Mapping[str, Any]], list[str]] = cards_of_lease) -> list[str]:
    try:
        return names(record)
    except CardNotNamed as exc:
        raise SystemExit(f"Cannot verify {where}: {exc}") from exc


def _guard_third_party_activity(
    snap_task: Mapping[str, Any] | None,
    board_tasks: Sequence[Mapping[str, Any]],
    *,
    role: str = "",
    control_role: str = "",
    mode: str = "",
    dispatch_role: str = "",
    dispatch_access: str = "",
    reason: str = "",
    lands: bool = False,
    protected_scopes: Sequence[str],
    label: str,
) -> None:
    """Refuse if this run, or this event, may write what is about to move, or does not say where it ends.

    ``lands`` is for a run that lands work on a branch: neither its role nor what
    its card says of writing keeps it from that, only the scopes it was given.
    """
    controls = in_control_mode(
        {"control_role": str(control_role or "").strip().lower(), "mode": mode}, str(role or "").strip().lower()
    )
    norm_dispatch_role = str(dispatch_role or "").strip().lower()
    norm_access = str(dispatch_access or "").strip().lower()
    norm_reason = str(reason or "").strip().lower()

    if lands:
        snap_task = {**(snap_task or {}), "mutates_canonical": True}
        board_tasks = [t for t in board_tasks if t.get("mutates_canonical") is not False or t.get("write_scopes")]
    elif (
        controls and not claims_write_scopes(snap_task)
        or norm_dispatch_role == "reviewer"
        or norm_reason == "review_ready_dispatch"
        or norm_access == "evidence_only"
    ):
        return

    sources: list[Mapping[str, Any]] = []
    if isinstance(snap_task, Mapping):
        sources.append(snap_task)
    sources.extend(t for t in board_tasks if isinstance(t, Mapping))

    if sources and all(src.get("mutates_canonical") is False for src in sources):
        for src in sources:
            raw = src.get("write_scopes")
            if isinstance(raw, list) and raw:
                for s in validate_write_scopes_list(raw, allow_empty=True, context=f"{label}.write_scopes"):
                    for p in protected_scopes:
                        if scopes_overlap(s, p):
                            raise SystemExit(
                                f"Cannot transfer write_scope: {label} declares overlapping scope {s!r} vs {p!r}"
                            )
        return

    if not sources:
        raise SystemExit(
            f"Cannot transfer write_scope: {label} has unknown/unattributable write authority"
        )

    found_non_empty_scopes = False
    for src in sources:
        raw = src.get("write_scopes")
        if raw is None:
            raise SystemExit(
                f"Cannot transfer write_scope: {label} has missing/unrestricted write_scopes (unknown write authority)"
            )
        scopes = validate_write_scopes_list(raw, allow_empty=True, context=f"{label}.write_scopes")
        if not scopes:
            raise SystemExit(
                f"Cannot transfer write_scope: {label} has empty write_scopes (unrestricted/unknown write authority)"
            )
        found_non_empty_scopes = True
        for s in scopes:
            for p in protected_scopes:
                if scopes_overlap(s, p):
                    raise SystemExit(
                        f"Cannot transfer write_scope: {label} holds overlapping scope {s!r} vs {p!r}"
                    )

    if not found_non_empty_scopes:
        raise SystemExit(
            f"Cannot transfer write_scope: {label} has unknown write authority"
        )


def _guard_run_of_other_card(
    worker: Mapping[str, Any], board_tasks: Sequence[Mapping[str, Any]], *, protected_scopes: Sequence[str], label: str,
) -> None:
    snapshot = worker.get("request_snapshot") if isinstance(worker.get("request_snapshot"), Mapping) else {}
    metadata = snapshot.get("metadata") if isinstance(snapshot.get("metadata"), Mapping) else {}
    _guard_third_party_activity(
        task_given_to_run(worker),
        board_tasks,
        role=str(worker.get("role") or ""),
        control_role=str(metadata.get("control_role") or ""),
        mode=str(metadata.get("mode") or ""),
        dispatch_role=str(metadata.get("dispatch_role") or ""),
        dispatch_access=str(metadata.get("dispatch_access") or ""),
        reason=str(snapshot.get("reason") or ""),
        lands=lands_on_a_branch(worker),
        protected_scopes=protected_scopes,
        label=label,
    )


def _guard_runtime_and_approvals(
    status_file: Path,
    task_ids: tuple[str, str],
    tasks_by_id: Mapping[str, Mapping[str, Any]],
    env: Mapping[str, str],
    *,
    all_tasks_by_id: Mapping[str, Mapping[str, Any]] | None = None,
    protected_scopes: Sequence[str] | None = None,
    retained_unmerged_task_ids: AbstractSet[str] = frozenset(),
) -> None:
    id_set = set(task_ids)
    state_file, approval_file, event_queue_file = _resolve_runtime_guard_paths(status_file, env)

    if not state_file.exists():
        raise SystemExit(
            f"Cannot verify active worker leases before write_scope transfer: runtime state file is missing at {state_file}"
        )
    try:
        runtime_state = read_state_document(state_file)
    except (OSError, ValueError) as exc:
        raise SystemExit(
            f"Cannot verify active worker leases before write_scope transfer: {exc}"
        ) from exc
    if runtime_state is None:
        raise SystemExit(
            f"Cannot verify active worker leases before write_scope transfer: {state_file} is empty"
        )
    fault = state_file_fault(state_file, runtime_state, status_file)
    if fault:
        raise SystemExit(
            f"Cannot verify active worker leases before write_scope transfer: {state_file} {fault}; "
            "each section must be an object and the file the latest one written"
        )
    workers = runtime_state.get("workers")
    if not isinstance(workers, dict):
        raise SystemExit(
            "Cannot verify active worker leases before write_scope transfer: workers must be an object"
        )

    active_roots = active_worker_workspace_roots(runtime_state)
    repo_root = status_file.resolve().parent
    lookup_tasks = all_tasks_by_id if all_tasks_by_id is not None else tasks_by_id
    norm_protected = [normalize_write_scope(s) for s in (protected_scopes or ())]

    for run_id, worker in workers.items():
        if not isinstance(worker, dict):
            raise SystemExit(
                f"Cannot verify worker lease {run_id!r} before write_scope transfer: malformed record"
            )
        all_wtids = _cards_of(worker, f"the card of worker {run_id}")
        primary_wtid = next(iter(all_wtids), "")
        matched_ids = sorted(id_set.intersection(all_wtids))
        if matched_ids:
            for wtid in matched_ids:
                _check_worker_evidence_entry(
                    run_id,
                    worker,
                    wtid,
                    tasks_by_id[wtid],
                    repo_root,
                    active_roots,
                    require_terminal=True,
                    allow_retained_unmerged=(wtid in retained_unmerged_task_ids and len(all_wtids) == 1),
                )
            continue

        _check_nobodys_results(run_id, worker, repo_root, active_roots)
        # Third-party worker (even when its board card is already `done`/`superseded`):
        # reject if an active/unknown/alive worker holds overlapping OR unknown/unrestricted write_scopes.
        wstatus = str(worker.get("status") or "").strip().lower()
        board_task = lookup_tasks.get(primary_wtid)
        holds_scope = (
            is_active_worker(worker)
            or wstatus not in TERMINAL_WORKER_STATUSES
            or _live_worker_pid(worker, f"{primary_wtid or '<unknown>'} lease {run_id}") is not None
            or _delivery_still_open(run_id, worker, board_task)
        )
        if holds_scope and norm_protected:
            _guard_run_of_other_card(
                worker,
                [lookup_tasks[tid] for tid in all_wtids if tid in lookup_tasks],
                protected_scopes=norm_protected,
                label=f"active worker lease {run_id} for {primary_wtid or '<unknown>'} (status={wstatus!r})",
            )

    maintenance = runtime_state.get("maintenance")
    if isinstance(maintenance, dict) and "pruned_worker_evidence" in maintenance:
        pruned = maintenance.get("pruned_worker_evidence")
        if not isinstance(pruned, dict):
            raise SystemExit(
                "Cannot verify pruned worker evidence before write_scope transfer: must be an object"
            )
        for run_id, worker in pruned.items():
            if not isinstance(worker, dict):
                raise SystemExit(
                    f"Cannot verify pruned worker evidence {run_id!r}: malformed record"
                )
            all_wtids = _cards_of(worker, f"the card of worker {run_id}")
            primary_wtid = next(iter(all_wtids), "")
            matched_ids = sorted(id_set.intersection(all_wtids))
            if matched_ids:
                for wtid in matched_ids:
                    _check_worker_evidence_entry(
                        run_id,
                        worker,
                        wtid,
                        tasks_by_id[wtid],
                        repo_root,
                        active_roots,
                        require_terminal=False,
                        allow_retained_unmerged=(wtid in retained_unmerged_task_ids and len(all_wtids) == 1),
                    )
                continue

            _check_nobodys_results(run_id, worker, repo_root, active_roots)
            wstatus = str(worker.get("status") or "").strip().lower()
            holds_scope = (
                _live_worker_pid(worker, f"{primary_wtid or '<unknown>'} pruned lease {run_id}") is not None
                or _delivery_still_open(run_id, worker, lookup_tasks.get(primary_wtid))
            )
            if holds_scope and norm_protected:
                _guard_run_of_other_card(
                    worker,
                    [lookup_tasks[tid] for tid in all_wtids if tid in lookup_tasks],
                    protected_scopes=norm_protected,
                    label=f"pruned worker {run_id} for {primary_wtid or '<unknown>'} (status={wstatus!r})",
                )

    _guard_task_git_workspaces_and_branches(
        repo_root,
        task_ids,
        tasks_by_id,
        active_roots,
        retained_unmerged_task_ids=retained_unmerged_task_ids,
    )

    # Without the key no scan has recorded any; null is no answer.
    pending_handoff_keys = runtime_state.get("pending_handoff_keys", [])
    if not isinstance(pending_handoff_keys, list):
        raise SystemExit(
            "Cannot verify pending handoffs before write_scope transfer: pending_handoff_keys must be a list"
        )
    for entry in pending_handoff_keys:
        if _pending_handoff_key_matches(entry, id_set):
            raise SystemExit(
                f"Cannot transfer write_scope: pending handoff key {entry!r} references source or target task or has unknown format"
            )

    queue_section = runtime_state.get("queue")
    queue_events: dict[str, Any] = {}
    if queue_section is not None:
        if not isinstance(queue_section, dict):
            raise SystemExit(
                "Cannot verify runtime queue before write_scope transfer: queue must be an object"
            )
        raw_events = queue_section.get("events")
        if raw_events is not None:
            if not isinstance(raw_events, dict):
                raise SystemExit(
                    "Cannot verify runtime queue before write_scope transfer: queue.events must be an object"
                )
            queue_events = raw_events
            for event_id, record in queue_events.items():
                if not isinstance(record, dict):
                    raise SystemExit(
                        f"Cannot verify runtime queue event {event_id!r}: malformed record"
                    )
                rtid = _task_id_text(record.get("task_id"), f"runtime queue event {event_id!r}")
                rstatus = str(record.get("status") or "").strip().lower()
                if rstatus not in {"completed", "failed"}:
                    if rtid in id_set:
                        raise SystemExit(
                            f"Cannot transfer write_scope: {rtid} has pending queue event {event_id} (status={rstatus!r})"
                        )
                    if rtid and norm_protected:
                        board_matches = [lookup_tasks[rtid]] if rtid in lookup_tasks else []
                        _guard_third_party_activity(
                            None,
                            board_matches,
                            mode=str(record.get("mode") or ""),
                            protected_scopes=norm_protected,
                            label=f"pending queue event {event_id} for {rtid} (status={rstatus!r})",
                        )

    leases: dict[str, list[Mapping[str, Any]]] = {}
    pruned_records = maintenance.get("pruned_worker_evidence") if isinstance(maintenance, dict) else None
    for records in (workers, pruned_records or {}):
        for key, record in records.items():
            for name in {key, *names_of_run(record), _launched_run_id(state_file, runtime_state, key, record)} - {None}:
                leases.setdefault(str(name), []).append(record)

    if not approval_file.exists():
        raise SystemExit(
            f"Cannot verify pending approvals before write_scope transfer: approval queue file is missing at {approval_file}"
        )
    try:
        approval_state = parse_single_object(approval_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(
            f"Cannot verify pending approvals before write_scope transfer: {exc}"
        ) from exc
    raw_pending = approval_state.get("pending")
    if not isinstance(raw_pending, list):
        raise SystemExit(
            "Cannot verify pending approvals before write_scope transfer: pending must be a list"
        )
    for item in raw_pending:
        if not isinstance(item, dict):
            raise SystemExit(
                "Cannot verify pending approvals before write_scope transfer: malformed pending entry"
            )
        raw_status = item.get("status")
        norm_status = str(raw_status or "pending").strip().lower()
        item_task_id = _task_id_text(item.get("task_id"), "whose a pending approval is")
        worker_run_id = _task_id_text(item.get("worker_run_id"), "whose a pending approval is")
        worker_tids: set[str] = set()
        if worker_run_id:
            for record in leases.get(worker_run_id, ()):
                worker_tids.update(_cards_of(record, f"the card of worker {worker_run_id}"))
            # A card with a receipt of this run had it too, also after the run left the history.
            worker_tids |= {
                tid for tid, card in lookup_tasks.items()
                if isinstance(card.get("worker_outcomes"), Mapping) and any(
                    worker_run_id == key or isinstance(receipt, Mapping) and worker_run_id == receipt.get("lease_id")
                    for key, receipt in card["worker_outcomes"].items()
                )
            }
        worker_matched = sorted(worker_tids & id_set)
        claimed_ids = worker_tids | ({item_task_id} if item_task_id else set())
        if norm_status != "pending" and norm_status not in TERMINAL_APPROVAL_STATUSES:
            raise SystemExit(
                f"Cannot transfer write_scope: approval queue contains entry with unknown status {raw_status!r}"
            )
        # resolve_approval decides whatever is in this list, no matter what the entry says about itself.
        if item_task_id in id_set:
            raise SystemExit(
                f"Cannot transfer write_scope: {item_task_id} has a pending approval"
            )
        if worker_matched:
            raise SystemExit(
                f"Cannot transfer write_scope: {worker_matched[0]} has a pending approval via worker {worker_run_id}"
            )
        if worker_run_id and not worker_tids and (
            run_was_dropped(runtime_state, worker_run_id) or has_forgotten_runs(runtime_state)
        ):
            raise SystemExit(
                f"Cannot transfer write_scope: the pending approval {item.get('approval_id')!r} is of run {worker_run_id}, and "
                "nothing on file says any more which card that had; decide about it first"
            )
        if len(claimed_ids) != 1:
            raise SystemExit(
                "Cannot transfer write_scope: unattributable pending approval exists in approval queue "
                f"(worker {worker_run_id or '<none>'}, cards {', '.join(sorted(claimed_ids)) or '<none>'})"
            )

    if not event_queue_file.exists():
        raise SystemExit(
            f"Cannot verify event queue before write_scope transfer: event queue file is missing at {event_queue_file}"
        )
    try:
        lines = event_queue_file.read_text(encoding="utf-8").split("\n")
    except OSError as exc:
        raise SystemExit(
            f"Cannot verify event queue before write_scope transfer: {exc}"
        ) from exc
    for line_no, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            event = parse_single_object(stripped)
        except ValueError as exc:
            raise SystemExit(
                f"Cannot verify event queue before write_scope transfer: malformed JSON at line {line_no}: {exc}"
            ) from exc
        ev_task_ids = _cards_of(event, f"the card of queued event {event.get('event_id') or '<no-id>'}", names=cards_named_in)
        event_id = str(event.get("event_id") or "").strip()
        record = queue_events.get(event_id) if event_id else None
        rstatus = str(record.get("status") or "").strip().lower() if isinstance(record, dict) else ""
        if rstatus in {"completed", "failed"}:
            continue
        matched_etids = sorted(id_set.intersection(ev_task_ids))
        if matched_etids:
            raise SystemExit(
                f"Cannot transfer write_scope: {matched_etids[0]} has queued event {event_id or '<no-id>'} not yet terminal"
            )
        if norm_protected:
            ev_meta = event.get("metadata") if isinstance(event.get("metadata"), Mapping) else {}
            ev_snap_task = task_given_to(event)
            board_matches = [lookup_tasks[tid] for tid in ev_task_ids if tid in lookup_tasks]
            _guard_third_party_activity(
                ev_snap_task,
                board_matches,
                control_role=str(ev_meta.get("control_role") or ""),
                mode=str(ev_meta.get("mode") or ""),
                dispatch_role=str(ev_meta.get("dispatch_role") or ""),
                dispatch_access=str(ev_meta.get("dispatch_access") or ""),
                reason=str(event.get("reason") or ""),
                protected_scopes=norm_protected,
                label=f"queued event {event_id or '<no-id>'} for {next(iter(ev_task_ids), '<unknown>')}",
            )


def verify_transfer_single_writer_postconditions(
    state_before: Mapping[str, Any],
    state_after: Mapping[str, Any],
    source_id: str,
    target_id: str,
    transferred_scopes: Sequence[str],
    remaining_scopes_map: Mapping[str, Sequence[str]] | None = None,
) -> None:
    """Re-verify single-writer invariants on the post-transfer state right before commit."""
    tasks_by_id = {
        str(t.get("id") or "").strip(): t
        for t in _iter_validated_tasks(state_after)
        if str(t.get("id") or "").strip() in {source_id, target_id}
    }
    source = tasks_by_id.get(source_id)
    target = tasks_by_id.get(target_id)
    if source is None or target is None:
        raise SystemExit(
            f"Transfer post-condition failed: missing {source_id} or {target_id} in post-transfer state"
        )

    _assert_task_can_hold_write_scopes(source, context=f"transfer commit source {source_id}", require_explicit=True)
    _assert_task_can_hold_write_scopes(target, context=f"transfer commit target {target_id}", require_explicit=True)
    source_scopes = validate_write_scopes_list(
        source.get("write_scopes"),
        allow_empty=False,
        context=f"{source_id}.write_scopes",
    )
    target_scopes = validate_write_scopes_list(
        target.get("write_scopes"),
        allow_empty=False,
        context=f"{target_id}.write_scopes",
    )
    norm_transferred = validate_write_scopes_list(
        list(transferred_scopes),
        allow_empty=False,
        context="transferred_scopes",
    )

    for req_scope in norm_transferred:
        if not any(scope_contains(tgt_scope, req_scope) for tgt_scope in target_scopes):
            raise SystemExit(
                f"Transfer post-condition failed: target {target_id} does not cover {req_scope!r}"
            )

    for s_scope in source_scopes:
        for t_scope in target_scopes:
            if scopes_overlap(s_scope, t_scope):
                raise SystemExit(
                    f"Transfer post-condition failed: final authorization overlap between "
                    f"{source_id} ({s_scope!r}) and {target_id} ({t_scope!r})"
                )

    target_conflicts = find_declared_write_scope_conflicts(
        state_after,
        target_id,
        target_scopes,
        exclude_task_ids={target_id},
    )
    if target_conflicts:
        detail = ", ".join(
            f"{other_id} ({req} overlaps {held})"
            for other_id, req, held in target_conflicts
        )
        raise SystemExit(
            f"Transfer post-condition failed: single-writer violation for {target_id}: {detail}"
        )

    source_conflicts = find_new_or_expanded_retained_write_scope_conflicts(
        state_before,
        source_id,
        source_scopes,
        state_after=state_after,
        exclude_task_ids={source_id, target_id},
    )
    if source_conflicts:
        detail = ", ".join(
            f"{other_id} ({req} overlaps {held})"
            for other_id, req, held in source_conflicts
        )
        raise SystemExit(
            f"Transfer post-condition failed: single-writer violation for {source_id}: {detail}"
        )

    if remaining_scopes_map:
        for dir_key, rem_values in remaining_scopes_map.items():
            if not isinstance(rem_values, Sequence) or isinstance(rem_values, (str, bytes)):
                raise SystemExit(
                    f"Transfer post-condition failed: invalid remaining_scopes[{dir_key!r}]"
                )
            validate_write_scopes_list(
                list(rem_values),
                allow_empty=False,
                context=f"remaining_scopes[{dir_key}]",
            )


@contextmanager
def locked_transfer_commit_guards(
    status_file: Path,
    source_id: str,
    target_id: str,
    state: Mapping[str, Any],
    environ: Mapping[str, str] | None = None,
    *,
    state_after: Mapping[str, Any] | None = None,
    transfer_log_entry: Mapping[str, Any] | None = None,
    split_observations: Mapping[str, Sequence[str]] | None = None,
) -> Iterator[None]:
    """Acquire approval, runtime-state and event-queue locks and re-verify live runtime state before committing.

    All of them are held until the commit is through: a lease, a result or a
    handoff that is saved after the last check would otherwise go unseen. The
    order is the board, approvals, the runtime state, the event queue: pruning
    approvals reads the runtime state with their lock held, and saving the
    runtime state reads the event queue with that one held.
    """
    env = os.environ if environ is None else environ
    state_file, approval_file, event_queue_file = _resolve_runtime_guard_paths(status_file, env)
    all_tasks = {
        str(t.get("id") or "").strip(): t
        for t in _iter_validated_tasks(state)
        if str(t.get("id") or "").strip()
    }
    if state_after is not None:
        for t in _iter_validated_tasks(state_after):
            tid = str(t.get("id") or "").strip()
            if tid and tid not in all_tasks:
                all_tasks[tid] = t
    source = all_tasks.get(source_id)
    target = all_tasks.get(target_id)
    if source is None or target is None:
        raise SystemExit(f"Cannot verify transfer commit guards: missing {source_id} or {target_id}")

    raw_transferred = (
        transfer_log_entry.get("scopes")
        if isinstance(transfer_log_entry, Mapping)
        else None
    )
    if raw_transferred is None and state_after is not None:
        after_target = next(
            (
                t
                for t in _iter_validated_tasks(state_after)
                if str(t.get("id") or "").strip() == target_id
            ),
            None,
        )
        raw_transferred = after_target.get("write_scopes") if after_target is not None else []
    raw_remaining = (
        transfer_log_entry.get("remaining_scopes")
        if isinstance(transfer_log_entry, Mapping)
        else None
    )
    if raw_remaining is not None and not isinstance(raw_remaining, Mapping):
        raise SystemExit(
            "Transfer post-condition failed: remaining_scopes must be a mapping"
        )

    protected_scopes: list[str] = []
    if isinstance(raw_transferred, Sequence) and not isinstance(raw_transferred, (str, bytes)):
        protected_scopes.extend(validate_write_scopes_list(list(raw_transferred), allow_empty=True, context="transferred_scopes"))
    if isinstance(raw_remaining, Mapping):
        for dir_key, rem_values in raw_remaining.items():
            if isinstance(rem_values, Sequence) and not isinstance(rem_values, (str, bytes)):
                protected_scopes.extend(
                    validate_write_scopes_list(list(rem_values), allow_empty=True, context=f"remaining_scopes[{dir_key}]")
                )
    if state_after is not None:
        for tid in (source_id, target_id):
            after_task = next(
                (t for t in _iter_validated_tasks(state_after) if str(t.get("id") or "").strip() == tid),
                None,
            )
            if after_task is not None and after_task.get("write_scopes") is not None:
                protected_scopes.extend(
                    validate_write_scopes_list(after_task.get("write_scopes"), allow_empty=True, context=f"{tid}.write_scopes")
                )

    repo_root = status_file.resolve().parent
    # Without its directory there is no state to lock, and the check below says so.
    state_lock = runtime_state_lock(state_file) if state_file.parent.exists() else nullcontext()
    with ApprovalRepository(approval_file).lock(), state_lock, hold_jsonl_lock(event_queue_file):
        _guard_board_handoffs_and_deliverables(state, source, target, repo_root=repo_root)
        _guard_runtime_and_approvals(
            status_file,
            (source_id, target_id),
            {source_id: source, target_id: target},
            env,
            all_tasks_by_id=all_tasks,
            protected_scopes=list(dict.fromkeys(protected_scopes)),
            retained_unmerged_task_ids=frozenset({target_id}),
        )
        if state_after is not None:
            verify_transfer_single_writer_postconditions(
                state,
                state_after,
                source_id,
                target_id,
                raw_transferred,
                raw_remaining,
            )
        if raw_remaining:
            norm_transferred = validate_write_scopes_list(
                list(raw_transferred or ()),
                allow_empty=False,
                context="transferred_scopes",
            )
            for dir_key, rem_values in raw_remaining.items():
                norm_dir = normalize_write_scope(dir_key)
                rem_list = validate_write_scopes_list(
                    list(rem_values),
                    allow_empty=False,
                    context=f"remaining_scopes[{norm_dir}]",
                )
                transferred_in_dir = [t for t in norm_transferred if scopes_overlap(norm_dir, t)]
                observed_now = _verify_lossless_directory_split(
                    repo_root, norm_dir, transferred_in_dir, rem_list, _worker_commits(repo_root, (source, target)),
                )
                if split_observations is not None and norm_dir in split_observations:
                    expected_set = frozenset(split_observations[norm_dir])
                    if observed_now != expected_set:
                        added = sorted(observed_now - expected_set)
                        removed = sorted(expected_set - observed_now)
                        raise SystemExit(
                            f"Directory split {norm_dir!r} changed before commit "
                            f"(added={added[:5]}, removed={removed[:5]}); retry transfer."
                        )
        yield


def _find_blocking_board_handoff(
    state: Mapping[str, Any],
    id_set: AbstractSet[str],
) -> str | None:
    handoffs = state.get("handoffs")
    if handoffs is None:
        return None
    if not isinstance(handoffs, list):
        return "Cannot verify board handoffs: state.handoffs must be a list"
    for handoff in handoffs:
        if not isinstance(handoff, dict):
            return "Cannot verify board handoffs: malformed handoff entry"
        htid = _task_id_text(handoff.get("task_id"), "a board handoff")
        if str(handoff.get("status") or "").strip().lower() == "done":
            continue
        if not htid:
            return "Cannot verify board handoffs: a pending handoff does not name its card"
        if htid in id_set:
            return f"Cannot transfer write_scope: {htid} has a pending board handoff"
    return None


def _guard_board_handoffs_and_deliverables(
    state: Mapping[str, Any],
    source: Mapping[str, Any],
    target: Mapping[str, Any],
    *,
    repo_root: Path | None = None,
) -> None:
    source_id = str(source["id"]).strip()
    target_id = str(target["id"]).strip()
    blocking_handoff = _find_blocking_board_handoff(state, {source_id, target_id})
    if blocking_handoff is not None:
        raise SystemExit(blocking_handoff)

    source_status = str(source.get("status") or "").strip().lower()
    target_status = str(target.get("status") or "").strip().lower()
    if source_status not in ALLOWED_SOURCE_STATUSES:
        raise SystemExit(
            f"Cannot transfer write_scope from {source_id} in status {source_status!r}"
        )
    if target_status not in ALLOWED_TARGET_STATUSES:
        raise SystemExit(
            f"Cannot transfer write_scope to {target_id} in status {target_status!r}"
        )

    for task in (source, target):
        tid = str(task["id"])
        for field in PENDING_TASK_APPROVAL_FIELDS:
            if task.get(field):
                raise SystemExit(
                    f"Cannot transfer write_scope: {tid} has pending approval field {field}"
                )
        request = task.get("acceptance_review_request")
        if request is not None:
            if not isinstance(request, dict) or request.get("state") not in {"declined", "reopened"}:
                raise SystemExit(
                    f"Cannot transfer write_scope: {tid} has an unresolved acceptance_review_request"
                )
        _verify_task_merged_candidate_attribution(
            task,
            repo_root if repo_root is not None else Path("."),
            require_git_if_repo=repo_root is not None,
        )


def _raise_walk_error(exc: OSError) -> None:
    raise SystemExit(f"Cannot enumerate directory for lossless split: {exc}") from exc


def _git_listed_files(repo_root: Path, dir_scope: str, command: Sequence[str]) -> set[str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), *command], capture_output=True, check=False, timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Cannot enumerate git-tracked files for lossless split {dir_scope!r}: {exc}") from exc
    if proc.returncode != 0:
        err_text = (proc.stderr or proc.stdout or b"").decode("utf-8", errors="replace").strip()
        raise SystemExit(f"Cannot enumerate git-tracked files for lossless split {dir_scope!r}: {err_text}")
    files: set[str] = set()
    for raw_entry in proc.stdout.split(b"\x00"):
        try:
            files.add(raw_entry.decode("utf-8"))
        except UnicodeDecodeError as exc:
            raise SystemExit(
                f"Cannot decode git-tracked path for lossless split {dir_scope!r}: {raw_entry!r}"
            ) from exc
    return files - {""}


def _worker_commits(repo_root: Path, tasks: Sequence[Mapping[str, Any]]) -> list[str]:
    """The commits a worker of one of these cards can be started on.

    A dispatch takes the card's branch if there is one, here or on origin, and
    the integration branch otherwise. The main checkout is on whatever someone
    last needed there, so its files say little about what a worker will find.
    """
    if not (repo_root / ".git").exists():
        return []
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "for-each-ref", "--format=%(objectname) %(refname)",
             "refs/heads", "refs/remotes/origin"],
            text=True, capture_output=True, check=False, timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Cannot enumerate the branches workers start on at {repo_root}: {exc}") from exc
    if proc.returncode != 0:
        raise SystemExit(f"Cannot enumerate the branches workers start on at {repo_root}: {proc.stderr.strip()}")
    local: dict[str, str] = {}
    published: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        commit, _, ref = line.partition(" ")
        if ref.startswith("refs/heads/"):
            local[ref[len("refs/heads/"):]] = commit
        else:
            published[ref[len("refs/remotes/origin/"):]] = commit

    config: dict[str, Any] = {}
    for name in ("config.json", "config.local.json"):
        path = repo_root / ".orchestrator" / name
        try:
            config = deep_merge(config, json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            raise SystemExit(f"Cannot tell which branch workers start on from {path}: {exc}") from exc
    commits: list[str] = []
    for task in tasks:
        task_id = str(task.get("id") or "").strip()
        base = route_task(task_id, config=config).base_branch
        commits.append(published.get(base) or local.get(base) or "")
        explicit = _explicit_task_branches(task)
        commits.extend(
            commit
            for branches in (local, published)
            for branch, commit in branches.items()
            if _task_branch_matches(branch, task_id, explicit)
        )
    return [commit for commit in dict.fromkeys(commits) if commit]


def _verify_lossless_directory_split(
    repo_root: Path,
    dir_scope: str,
    transferred_in_dir: Sequence[str],
    remaining_in_dir: Sequence[str],
    worker_commits: Sequence[str],
) -> frozenset[str]:
    rel_dir = dir_scope[:-3] if dir_scope.endswith("/**") else dir_scope.rstrip("/")
    dir_path = repo_root / rel_dir
    if not dir_path.exists() or not dir_path.is_dir():
        raise SystemExit(
            f"Cannot prove lossless directory split for {dir_scope!r}: directory does not exist at {dir_path}"
        )

    existing_files: set[str] = set()
    try:
        for current_root, dir_names, file_names in os.walk(dir_path, onerror=_raise_walk_error):
            current_path = Path(current_root)
            # The walk does not enter a linked directory, so the link itself is what someone has to hold.
            links = [d for d in dir_names if (current_path / d).is_symlink()]
            dir_names[:] = [d for d in dir_names if d not in {".git", "__pycache__"} and d not in links]
            for fname in [*file_names, *links]:
                rel_path = (current_path / fname).relative_to(repo_root).as_posix()
                existing_files.add(rel_path)
    except OSError as exc:
        raise SystemExit(
            f"Cannot enumerate directory for lossless split {dir_scope!r}: {exc}"
        ) from exc

    if (repo_root / ".git").exists():
        existing_files |= _git_listed_files(repo_root, dir_scope, ["ls-files", "-z", "--", rel_dir])
        for commit in worker_commits:
            existing_files |= {
                path
                for path in _git_listed_files(
                    repo_root, dir_scope, ["ls-tree", "-r", "-z", "--name-only", "--full-tree", commit, "--", f"{rel_dir}/"]
                )
                if path.startswith(f"{rel_dir}/")
            }

    if not existing_files:
        raise SystemExit(
            f"Cannot prove lossless directory split for {dir_scope!r}: directory has no files to verify coverage"
        )

    # A file name can hold pattern characters. Landing reads those in a scope as a
    # pattern, so a scope that spells such a name out does not cover the file.
    in_scope = _landing_in_scope()
    partition = list(transferred_in_dir) + list(remaining_in_dir)
    uncovered = sorted(
        path for path in existing_files if not any(in_scope(path, scope) for scope in partition)
    )
    if uncovered:
        preview = ", ".join(uncovered[:10])
        raise SystemExit(
            f"Lossless directory split failed for {dir_scope!r}: uncovered file(s): {preview}. "
            "A name with *, ? or [ is only covered by a scope for a directory above it"
        )
    return frozenset(existing_files)


def _parse_transfer_payload(args: list[str], env: Mapping[str, str]) -> dict[str, Any]:
    env_raw = str(env.get(TRANSFER_PAYLOAD_ENV) or "").strip()
    arg_raw = args[3].strip() if len(args) == 4 else ""
    if env_raw and arg_raw and env_raw != arg_raw:
        raise SystemExit(
            f"Conflicting transfer payload supplied in both {TRANSFER_PAYLOAD_ENV} and positional argument"
        )
    raw = env_raw or arg_raw
    if not raw:
        raise SystemExit(
            f"Usage: {TRANSFER_WRITE_SCOPE_COMMAND} <source-task-id> <target-task-id> <reason> "
            f"[payload-json] (or set {TRANSFER_PAYLOAD_ENV})"
        )
    try:
        payload = parse_single_object(raw)
    except ValueError as exc:
        raise SystemExit(f"Invalid transfer payload JSON: {exc}") from exc
    extra_keys = sorted(set(payload.keys()) - ALLOWED_PAYLOAD_KEYS)
    if extra_keys:
        raise SystemExit(f"Unknown field(s) in transfer payload: {', '.join(extra_keys)}")
    return payload


def _lookup_unique_task(state: dict[str, Any], task_id: str) -> dict[str, Any]:
    matches = [t for t in _iter_validated_tasks(state) if str(t.get("id") or "").strip() == task_id]
    if not matches:
        raise SystemExit(f"Unknown task: {task_id}")
    if len(matches) > 1:
        raise SystemExit(f"Duplicate task records found for {task_id}")
    return matches[0]  # type: ignore[return-value]


def execute_write_scope_transfer(
    state: dict[str, Any],
    args: list[str],
    *,
    status_file: Path,
    environ: Mapping[str, str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Atomically transfer declared write_scopes from source to target in-memory.

    The caller (TaskBoardCommandExecutor) owns locking, staged sync/commit,
    rollback on failure, and post-sync audit log appending.
    """
    env = os.environ if environ is None else environ
    actor = str(env.get("AI_NAME") or "").strip()
    if actor != "Supervisor" or env.get("ORCH_RUN_ID") or env.get("ORCH_DISPATCH_ROLE"):
        raise SystemExit("Only Supervisor can execute write_scope transfers")
    if len(args) not in (3, 4):
        raise SystemExit(
            f"Usage: {TRANSFER_WRITE_SCOPE_COMMAND} <source-task-id> <target-task-id> <reason> "
            f"[payload-json] (or set {TRANSFER_PAYLOAD_ENV})"
        )
    source_id = str(args[0]).strip()
    target_id = str(args[1]).strip()
    reason = str(args[2])
    if not source_id or not target_id:
        raise SystemExit("Source and target task IDs must be non-empty")
    if source_id == target_id:
        raise SystemExit("Source and target task IDs must differ")
    if not reason.strip():
        raise SystemExit("Transfer reason must be non-empty")
    validate_next_text(reason)

    payload = _parse_transfer_payload(args, env)
    transferred_scopes = validate_write_scopes_list(
        payload.get("scopes"),
        allow_empty=False,
        context="transfer scopes",
    )
    if len(set(transferred_scopes)) != len(transferred_scopes):
        raise SystemExit("Transfer scopes must not contain duplicates")
    for idx, left in enumerate(transferred_scopes):
        for right in transferred_scopes[idx + 1 :]:
            if scopes_overlap(left, right):
                raise SystemExit(
                    f"Transfer scopes must not overlap each other: {left!r} and {right!r}"
                )

    expected_source_version = payload.get("expected_source_version")
    expected_target_version = payload.get("expected_target_version")
    if not isinstance(expected_source_version, str) or not expected_source_version.strip():
        raise SystemExit("Transfer requires non-empty expected_source_version")
    if not isinstance(expected_target_version, str) or not expected_target_version.strip():
        raise SystemExit("Transfer requires non-empty expected_target_version")

    transfer_id_raw = payload.get("transfer_id")
    if transfer_id_raw is not None:
        if not isinstance(transfer_id_raw, str) or not transfer_id_raw.strip() or transfer_id_raw != transfer_id_raw.strip():
            raise SystemExit("transfer_id must be a non-empty string without surrounding whitespace")
        transfer_id = transfer_id_raw
    else:
        transfer_id = uuid.uuid4().hex

    raw_remaining = payload.get("remaining_scopes")
    remaining_map: dict[str, list[str]] = {}
    if raw_remaining is not None:
        if not isinstance(raw_remaining, dict):
            raise SystemExit("remaining_scopes must be a JSON object mapping directory scope -> list of remaining paths")
        for raw_key, raw_values in raw_remaining.items():
            norm_key = normalize_write_scope(raw_key)
            if norm_key in remaining_map:
                raise SystemExit(f"Duplicate normalized key in remaining_scopes: {norm_key!r}")
            rem_list = validate_write_scopes_list(
                raw_values,
                allow_empty=False,
                context=f"remaining_scopes[{norm_key}]",
            )
            if len(set(rem_list)) != len(rem_list):
                raise SystemExit(f"remaining_scopes[{norm_key}] must not contain duplicates")
            for idx, left in enumerate(rem_list):
                for right in rem_list[idx + 1 :]:
                    if scopes_overlap(left, right):
                        raise SystemExit(
                            f"remaining_scopes[{norm_key}] entries must not overlap: {left!r} and {right!r}"
                        )
            remaining_map[norm_key] = rem_list

    source = _lookup_unique_task(state, source_id)
    target = _lookup_unique_task(state, target_id)

    source_version_before = task_scope_version(source)
    target_version_before = task_scope_version(target)
    if source_version_before != expected_source_version:
        raise SystemExit(
            f"{source_id} version mismatch: expected {expected_source_version}, current {source_version_before}"
        )
    if target_version_before != expected_target_version:
        raise SystemExit(
            f"{target_id} version mismatch: expected {expected_target_version}, current {target_version_before}"
        )

    for task in _iter_validated_tasks(state):
        tid = str(task.get("id") or "").strip()
        hist = task.get("write_scope_transfer_history")
        if hist is not None:
            if not isinstance(hist, list) or any(not isinstance(item, dict) for item in hist):
                if tid in {source_id, target_id}:
                    raise SystemExit(f"Malformed write_scope_transfer_history on {tid}")
                continue
            if transfer_id_raw is not None and any(item.get("transfer_id") == transfer_id for item in hist):
                raise SystemExit(f"Replay rejected: transfer_id {transfer_id!r} already recorded on {tid}")
    if transfer_id_raw is not None and _transfer_id_in_audit_log(status_file, transfer_id):
        raise SystemExit(f"Replay rejected: transfer_id {transfer_id!r} already exists in audit log")
    if transfer_id_raw is not None:
        archived_in = _transfer_id_archived_in(status_file, transfer_id)
        if archived_in is not None:
            raise SystemExit(f"Replay rejected: transfer_id {transfer_id!r} already exists in {archived_in}")
    if transfer_id_raw is not None and _transfer_id_in_sidecar(status_file, transfer_id):
        raise SystemExit(f"Replay rejected: transfer_id {transfer_id!r} is pending in recovery sidecar")

    _assert_task_can_hold_write_scopes(source, context=f"transfer source {source_id}", require_explicit=True)
    _assert_task_can_hold_write_scopes(target, context=f"transfer target {target_id}", require_explicit=True)
    _guard_board_handoffs_and_deliverables(state, source, target, repo_root=status_file.resolve().parent)

    source_scopes = validate_write_scopes_list(
        source.get("write_scopes"),
        allow_empty=False,
        context=f"{source_id}.write_scopes",
    )
    raw_target_scopes = target.get("write_scopes")
    if raw_target_scopes is None:
        target_scopes: list[str] = []
    else:
        target_scopes = validate_write_scopes_list(
            raw_target_scopes,
            allow_empty=True,
            context=f"{target_id}.write_scopes",
        )

    all_tasks_by_id = {
        str(t.get("id") or "").strip(): t
        for t in _iter_validated_tasks(state)
        if str(t.get("id") or "").strip()
    }
    protected_for_guard = list(
        dict.fromkeys(
            list(transferred_scopes)
            + [s for rem_vals in remaining_map.values() for s in rem_vals]
            + list(target_scopes)
            + list(source_scopes)
        )
    )
    _guard_runtime_and_approvals(
        status_file,
        (source_id, target_id),
        {source_id: source, target_id: target},
        env,
        all_tasks_by_id=all_tasks_by_id,
        protected_scopes=protected_for_guard,
        retained_unmerged_task_ids=frozenset({target_id}),
    )

    for req_scope in transferred_scopes:
        if not any(scope_contains(src_scope, req_scope) for src_scope in source_scopes):
            raise SystemExit(
                f"Source task {source_id} does not own requested scope {req_scope!r}"
            )

    repo_root = status_file.resolve().parent
    new_source_scopes: list[str] = []
    used_remaining_keys: set[str] = set()
    applied_remaining: dict[str, list[str]] = {}
    all_new_remaining: list[str] = []
    split_observations: dict[str, list[str]] = {}

    for src_scope in source_scopes:
        overlapping = [t for t in transferred_scopes if scopes_overlap(src_scope, t)]
        if not overlapping:
            if src_scope not in new_source_scopes:
                new_source_scopes.append(src_scope)
            continue

        if any(scope_contains(t, src_scope) for t in overlapping):
            if src_scope in remaining_map:
                raise SystemExit(
                    f"Cannot specify remaining_scopes for fully transferred scope {src_scope!r}"
                )
            continue

        if all(scope_contains(src_scope, t) and not scope_contains(t, src_scope) for t in overlapping):
            _segs, _is_dir, has_glob = _scope_parts(src_scope)
            if has_glob:
                raise SystemExit(
                    f"Cannot split glob scope {src_scope!r}; transfer the full scope instead"
                )
            if src_scope not in remaining_map:
                raise SystemExit(
                    f"Directory split of {src_scope!r} requires explicit remaining_scopes[{src_scope!r}]"
                )
            rem_list = remaining_map[src_scope]
            for rem_scope in rem_list:
                if not (scope_contains(src_scope, rem_scope) and not scope_contains(rem_scope, src_scope)):
                    raise SystemExit(
                        f"Remaining scope {rem_scope!r} must be strictly inside {src_scope!r}"
                    )
                for req_scope in transferred_scopes:
                    if scopes_overlap(rem_scope, req_scope):
                        raise SystemExit(
                            f"Remaining scope {rem_scope!r} overlaps transferred scope {req_scope!r}"
                        )
                if rem_scope not in new_source_scopes:
                    new_source_scopes.append(rem_scope)
                all_new_remaining.append(rem_scope)
            observed = _verify_lossless_directory_split(
                repo_root, src_scope, overlapping, rem_list, _worker_commits(repo_root, (source, target)),
            )
            split_observations[src_scope] = sorted(observed)
            used_remaining_keys.add(src_scope)
            applied_remaining[src_scope] = list(rem_list)
            continue

        raise SystemExit(
            f"Ambiguous or partial overlap between source scope {src_scope!r} and {overlapping!r}"
        )

    stray_remaining = sorted(set(remaining_map) - used_remaining_keys)
    if stray_remaining:
        raise SystemExit(
            f"Unused remaining_scopes key(s) not matching any split source directory: {', '.join(stray_remaining)}"
        )

    if not new_source_scopes:
        raise SystemExit(
            f"Cannot empty write_scopes on source task {source_id}: "
            "an empty write_scopes list is treated as unrestricted by relay landing."
        )

    new_target_scopes = list(target_scopes)
    for req_scope in transferred_scopes:
        if req_scope not in new_target_scopes:
            new_target_scopes.append(req_scope)

    # Check the FULL final authorization sets of source and target for any overlap.
    for s_scope in new_source_scopes:
        for t_scope in new_target_scopes:
            if scopes_overlap(s_scope, t_scope):
                raise SystemExit(
                    f"Post-condition failed: final authorization overlap between "
                    f"{source_id} ({s_scope!r}) overlaps target scope {t_scope!r} on {target_id}"
                )

    target_conflicts = find_declared_write_scope_conflicts(
        state,
        target_id,
        new_target_scopes,
        exclude_task_ids={source_id, target_id},
    )
    if target_conflicts:
        detail = ", ".join(
            f"{other_id} ({req} overlaps {held})"
            for other_id, req, held in target_conflicts
        )
        raise SystemExit(
            f"Cannot transfer write_scope to {target_id}: conflicts with open task(s): {detail}"
        )

    source_conflicts = find_new_or_expanded_retained_write_scope_conflicts(
        state,
        source_id,
        new_source_scopes,
        exclude_task_ids={source_id, target_id},
    )
    if source_conflicts:
        detail = ", ".join(
            f"{other_id} ({req} overlaps {held})"
            for other_id, req, held in source_conflicts
        )
        raise SystemExit(
            f"Cannot retain write_scopes on {source_id}: conflicts with open task(s): {detail}"
        )

    for src_scope in new_source_scopes:
        for req_scope in transferred_scopes:
            if scopes_overlap(src_scope, req_scope):
                raise SystemExit(
                    f"Post-condition failed: source retains overlapping scope {src_scope!r} vs {req_scope!r}"
                )
    for req_scope in transferred_scopes:
        if not any(scope_contains(tgt_scope, req_scope) for tgt_scope in new_target_scopes):
            raise SystemExit(
                f"Post-condition failed: target does not cover transferred scope {req_scope!r}"
            )

    timestamp = _iso_now()
    history_entry: dict[str, Any] = {
        "transfer_id": transfer_id,
        "at": timestamp,
        "by": actor,
        "source_task_id": source_id,
        "target_task_id": target_id,
        "scopes": list(transferred_scopes),
        "remaining_scopes": deepcopy(applied_remaining),
        "source_version_before": source_version_before,
        "target_version_before": target_version_before,
        "reason": reason,
    }

    source["write_scopes"] = new_source_scopes
    source["write_scope_version"] = int(source.get("write_scope_version") or 0) + 1
    source["last_update"] = timestamp
    src_history = source.setdefault("write_scope_transfer_history", [])
    src_history.append({**deepcopy(history_entry), "direction": "out"})

    target["write_scopes"] = new_target_scopes
    target["write_scope_version"] = int(target.get("write_scope_version") or 0) + 1
    target["last_update"] = timestamp
    tgt_history = target.setdefault("write_scope_transfer_history", [])
    tgt_history.append({**deepcopy(history_entry), "direction": "in"})

    source_version_after = task_scope_version(source)
    target_version_after = task_scope_version(target)

    receipt: dict[str, Any] = {
        "transfer_id": transfer_id,
        "at": timestamp,
        "by": actor,
        "source_task_id": source_id,
        "target_task_id": target_id,
        "scopes": list(transferred_scopes),
        "remaining_scopes": deepcopy(applied_remaining),
        "source_write_scopes": list(new_source_scopes),
        "target_write_scopes": list(new_target_scopes),
        "source_version_before": source_version_before,
        "target_version_before": target_version_before,
        "source_version_after": source_version_after,
        "target_version_after": target_version_after,
        "reason": reason,
    }
    log_entry: dict[str, Any] = {
        "ts": timestamp,
        "agent": actor,
        "type": "write_scope_transfer",
        "task_id": target_id,
        "source_task_id": source_id,
        "target_task_id": target_id,
        "transfer_id": transfer_id,
        "scopes": list(transferred_scopes),
        "remaining_scopes": deepcopy(applied_remaining),
        "source_version_before": source_version_before,
        "target_version_before": target_version_before,
        "source_version_after": source_version_after,
        "target_version_after": target_version_after,
        "message": reason,
    }
    if split_observations:
        log_entry["_split_observations"] = split_observations
    return receipt, log_entry


def _audit_log_path(status_file: Path) -> Path:
    return status_file.resolve().parent / "ai-activity-log.jsonl"


def _pending_audit_sidecar_path(status_file: Path) -> Path:
    return status_file.resolve().parent / PENDING_AUDIT_SIDECAR_NAME


@contextmanager
def _hold_log_lock(log_path: Path) -> Iterator[None]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = log_path.with_name(f".{log_path.name}.lock")
    handle = lock_path.open("a+", encoding="utf-8")
    try:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def _fsync_fd(fd: int) -> None:
    try:
        os.fsync(fd)
    except OSError as exc:
        if exc.errno != errno.EINVAL:
            raise


def _decode_json_objects_from_line(line: str) -> list[dict[str, Any]]:
    stripped = line.strip()
    if not stripped:
        return []
    try:
        item = json.loads(stripped)
        return [item] if isinstance(item, dict) else []
    except ValueError:
        pass
    decoder = json.JSONDecoder()
    items: list[dict[str, Any]] = []
    idx = 0
    while idx < len(stripped):
        start = stripped.find("{", idx)
        if start < 0:
            break
        try:
            obj, end = decoder.raw_decode(stripped, start)
        except ValueError:
            idx = start + 1
            continue
        if isinstance(obj, dict):
            items.append(obj)
        idx = end
    return items


def _transfer_id_in_sidecar(status_file: Path, transfer_id: str) -> bool:
    if not transfer_id:
        return False
    sidecar = _pending_audit_sidecar_path(status_file)
    if not sidecar.exists():
        return False
    try:
        loaded = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Cannot verify pending transfer audits at {sidecar}: {exc}") from exc
    if not isinstance(loaded, list):
        raise SystemExit(f"Cannot verify pending transfer audits at {sidecar}: expected a list")
    return any(
        isinstance(item, dict) and str(item.get("transfer_id") or "").strip() == transfer_id
        for item in loaded
    )


def transfer_committed_on_disk(status_file: Path, transfer_id: str) -> bool | None:
    """Inspect status_file directly to determine whether transfer_id committed on disk."""
    if not transfer_id:
        return False
    if not status_file.exists():
        return False
    try:
        data = parse_single_object(status_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    tasks = data.get("tasks")
    if not isinstance(tasks, list):
        return None
    for task in tasks:
        if not isinstance(task, Mapping):
            continue
        hist = task.get("write_scope_transfer_history")
        if isinstance(hist, list):
            for item in hist:
                if isinstance(item, Mapping) and str(item.get("transfer_id") or "").strip() == transfer_id:
                    return True
    return False


def _transfer_id_exists_in_log_unlocked(log_path: Path, transfer_id: str) -> bool:
    if not transfer_id or not log_path.exists():
        return False
    try:
        # A writer can die inside a multi-byte character; that must not hide the other records.
        # Only LF separates records: str.splitlines() would also cut inside a JSON string.
        lines = log_path.read_bytes().split(b"\n")
    except FileNotFoundError:
        return False
    for line in lines:
        for item in _decode_json_objects_from_line(line.decode("utf-8", errors="replace")):
            if (
                item.get("type") == "write_scope_transfer"
                and item.get("transfer_id") == transfer_id
            ):
                return True
    return False


def _transfer_id_in_audit_log(status_file: Path, transfer_id: str) -> bool:
    log_path = _audit_log_path(status_file)
    with _hold_log_lock(log_path):
        return _transfer_id_exists_in_log_unlocked(log_path, transfer_id)


def _records_mentioning(lines: Iterable[bytes], needle: bytes) -> Iterator[dict[str, Any]]:
    for line in lines:
        if needle in line:
            yield from _decode_json_objects_from_line(line.decode("utf-8", errors="replace"))


def _transfer_id_archived_in(status_file: Path, transfer_id: str) -> str | None:
    """Name the archive that already records transfer_id, or None.

    Retention moves done cards to ai-task-archive.jsonl and rotates the activity
    log into compressed segments. An archive that cannot be read may hold the
    id, so it refuses the transfer instead of passing for a clean search.
    """
    return _commit_archived_in(status_file, transfer_id) or _audit_archived_in(status_file, transfer_id)


def _archive_needle(transfer_id: str) -> bytes:
    # The task archive uses ensure_ascii=False, so an id appears in its plain JSON form.
    return json.dumps(transfer_id, ensure_ascii=False).encode("utf-8")


_LINE_SEPARATORS_IN_JSON = {ord(char): f"\\u{ord(char):04x}" for char in "\x85\u2028\u2029"}


def _jsonl_text(value: Any) -> str:
    """JSON on one line for every reader, including those that use str.splitlines().

    json.dumps escapes the control characters below U+0020 but leaves these three
    as they are. They can only occur inside strings, where the escape means the same.
    """
    return json.dumps(value, ensure_ascii=False).translate(_LINE_SEPARATORS_IN_JSON)


def _commit_archived_in(status_file: Path, transfer_id: str) -> str | None:
    """Name the task archive if a card in it carries this transfer in its history."""
    task_archive = status_file.resolve().parent / "ai-task-archive.jsonl"
    try:
        if not task_archive.exists():
            return None
        with task_archive.open("rb") as handle:
            for record in _records_mentioning(handle, _archive_needle(transfer_id)):
                history = record.get("write_scope_transfer_history")
                if isinstance(history, list) and any(
                    isinstance(item, Mapping) and item.get("transfer_id") == transfer_id for item in history
                ):
                    return task_archive.name
    except OSError as exc:
        raise SystemExit(f"Cannot verify transfer_id against archive {task_archive}: {exc}") from exc
    return None


def _audit_archived_in(status_file: Path, transfer_id: str) -> str | None:
    """Name the rotated activity-log segment that holds the audit record of this transfer."""
    log_path = _audit_log_path(status_file)
    source = activity_log_archive_dir(log_path)
    # Rotation runs under the log lock; holding it keeps the segment list stable.
    with _hold_log_lock(log_path):
        try:
            for source in sorted(source.glob(f"{log_path.stem}-*{log_path.suffix}.gz")):
                with gzip.open(source, "rb") as handle:
                    for record in _records_mentioning(handle, _jsonl_text(transfer_id).encode("utf-8")):
                        if record.get("type") == "write_scope_transfer" and record.get("transfer_id") == transfer_id:
                            return source.name
        except (OSError, EOFError, zlib.error) as exc:
            raise SystemExit(f"Cannot verify transfer_id against archive {source}: {exc}") from exc
    return None


def transfer_id_in_audit_log(status_file: Path, transfer_id: str) -> bool:
    """Public check whether a transfer_id has already been durably appended to the audit log."""
    return _transfer_id_in_audit_log(status_file, transfer_id)


def _audit_line(entry: Mapping[str, Any]) -> bytes:
    clean_entry = {k: v for k, v in entry.items() if not str(k).startswith("_")}
    return _jsonl_text(clean_entry).encode("utf-8")


def _is_json_object(raw: bytes) -> bool:
    try:
        return isinstance(json.loads(raw), dict)
    except ValueError:  # includes UnicodeDecodeError
        return False


def _without_torn_audit(line: bytes, audit_lines: Sequence[bytes]) -> bytes:
    """Remove the cut start of a pending audit record from one log line.

    Another writer may already have appended its own record right behind the cut;
    that record is returned whole. A line that is not ours is returned as is.
    """
    for audit in audit_lines:
        shared = 0
        for ours, found in zip(audit, line):
            if ours != found:
                break
            shared += 1
        # The next record can agree with the audit for a few bytes past the cut.
        for cut in range(shared, 0, -1):
            rest = line[cut:]
            if (cut == len(line) and cut < len(audit)) or _is_json_object(rest):
                return rest
    return line


def _repair_torn_audit_log(status_file: Path, entries: Sequence[Mapping[str, Any]]) -> None:
    """Drop audit records that a crash cut short; the sidecar still holds them in full.

    Every other line survives. One that is not ours but does not decode either
    gets replacement characters, which readers can skip instead of failing.
    """
    log_path = _audit_log_path(status_file)
    if not log_path.exists():
        return
    audit_lines = [_audit_line(entry) for entry in entries]
    with _hold_log_lock(log_path):
        original = log_path.read_bytes()
        repaired: list[bytes] = []
        for line in original.split(b"\n"):
            if line.strip() and not _is_json_object(line):
                line = _without_torn_audit(line, audit_lines)
                line = line.decode("utf-8", errors="replace").encode("utf-8")
                if not line:
                    continue
            repaired.append(line)
        content = b"\n".join(repaired)
        if content != original:
            _atomic_write_bytes(log_path, content, mode=log_path.stat().st_mode & 0o777)


def append_transfer_audit_log(status_file: Path, entry: Mapping[str, Any]) -> None:
    """Idempotently append a single transfer audit entry after commit succeeds."""
    log_path = _audit_log_path(status_file)
    transfer_id = str(entry.get("transfer_id") or "").strip()
    payload = _audit_line(entry) + b"\n"
    with _hold_log_lock(log_path):
        if transfer_id and _transfer_id_exists_in_log_unlocked(log_path, transfer_id):
            return
        fd = os.open(log_path, os.O_RDWR | os.O_CREAT, 0o644)
        orig_size = os.fstat(fd).st_size
        try:
            write_bytes = payload
            if orig_size > 0 and os.pread(fd, 1, orig_size - 1) != b"\n":
                write_bytes = b"\n" + payload
            os.lseek(fd, orig_size, os.SEEK_SET)
            written = 0
            while written < len(write_bytes):
                chunk = os.write(fd, write_bytes[written:])
                if chunk == 0:
                    raise OSError(f"short write while appending {log_path}")
                written += chunk
            _fsync_fd(fd)
        except BaseException:
            try:
                os.ftruncate(fd, orig_size)
                _fsync_fd(fd)
            except OSError:
                pass
            raise
        finally:
            os.close(fd)


def _atomic_write_sidecar(sidecar: Path, entries: list[dict[str, Any]]) -> None:
    if not entries:
        try:
            sidecar.unlink()
        except FileNotFoundError:
            pass
        return
    _atomic_write_bytes(sidecar, (json.dumps(entries, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), mode=0o600)


def _atomic_write_bytes(path: Path, data: bytes, *, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        try:
            written = 0
            while written < len(data):
                chunk = os.write(fd, data[written:])
                if chunk == 0:
                    raise OSError(f"short write while persisting {tmp}")
                written += chunk
            _fsync_fd(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def write_pending_transfer_audit_sidecar(status_file: Path, entry: Mapping[str, Any]) -> None:
    """Durably persist a recovery audit entry before committing the board mutation."""
    sidecar = _pending_audit_sidecar_path(status_file)
    existing: list[dict[str, Any]] = []
    if sidecar.exists():
        try:
            loaded = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SystemExit(f"Cannot keep pending transfer audits at {sidecar}: {exc}") from exc
        if not isinstance(loaded, list):
            raise SystemExit(f"Cannot keep pending transfer audits at {sidecar}: expected a list")
        existing = [item for item in loaded if isinstance(item, dict)]
    clean_entry = {k: v for k, v in entry.items() if not str(k).startswith("_")}
    transfer_id = str(clean_entry.get("transfer_id") or "").strip()
    if not any(str(item.get("transfer_id") or "").strip() == transfer_id for item in existing):
        existing.append(clean_entry)
    _atomic_write_sidecar(sidecar, existing)


def clear_pending_transfer_audit_sidecar(status_file: Path, transfer_id: str) -> None:
    """Remove a resolved transfer_id from the pre-commit recovery sidecar."""
    sidecar = _pending_audit_sidecar_path(status_file)
    if not sidecar.exists():
        return
    try:
        loaded = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(loaded, list):
        return
    remaining = [
        item
        for item in loaded
        if isinstance(item, dict) and str(item.get("transfer_id") or "").strip() != transfer_id
    ]
    _atomic_write_sidecar(sidecar, remaining)


def reconcile_pending_transfer_audits(status_file: Path, state: Mapping[str, Any]) -> int:
    """Flush any committed transfer audit entries recorded in the recovery sidecar.

    Retention may have moved the cards or the audit record into an archive since.
    An entry leaves the sidecar only once its audit record is found, or neither
    the board nor the task archive knows the transfer.
    """
    sidecar = _pending_audit_sidecar_path(status_file)
    if not sidecar.exists():
        return 0
    try:
        loaded = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    if not isinstance(loaded, list):
        return 0

    committed_ids: set[str] = set()
    for task in _iter_validated_tasks(state):
        hist = task.get("write_scope_transfer_history")
        if isinstance(hist, list):
            for item in hist:
                if isinstance(item, dict) and item.get("direction") == "out":
                    tid = str(item.get("transfer_id") or "").strip()
                    if tid:
                        committed_ids.add(tid)

    # A crash inside the append leaves a cut line that later readers cannot decode.
    _repair_torn_audit_log(status_file, [item for item in loaded if isinstance(item, dict)])

    flushed = 0
    remaining: list[dict[str, Any]] = []
    for item in loaded:
        if not isinstance(item, dict):
            continue
        tid = str(item.get("transfer_id") or "").strip()
        if not tid:
            continue
        try:
            # Records only move from the live log to a segment, so this order cannot miss one in between.
            if _transfer_id_in_audit_log(status_file, tid) or _audit_archived_in(status_file, tid):
                flushed += 1
                continue
            if tid not in committed_ids and _commit_archived_in(status_file, tid) is None:
                continue  # The board write was rolled back.
            append_transfer_audit_log(status_file, item)
            flushed += 1
        except (OSError, SystemExit):
            remaining.append(item)  # Unknown is not settled; the next command tries again.

    _atomic_write_sidecar(sidecar, remaining)
    return flushed
