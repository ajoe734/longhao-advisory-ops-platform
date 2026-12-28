from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import uuid
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import AbstractSet, Any, Iterator, Mapping, Sequence

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None

from common import hold_jsonl_lock
from control_plane.domain.handoff_context import validate_next_text
from control_plane.domain.worker_lifecycle import (
    TERMINAL_WORKER_STATUSES,
    is_active_worker,
    outcome_id,
    worker_reported_outcome,
)
from control_plane.infra.approval_repo import ApprovalRepository
from control_plane.infra.worktree_maintenance import _pid_is_alive, active_worker_workspace_roots
from control_plane.usecases.chair_review_policy import pending_approval_items


TRANSFER_WRITE_SCOPE_COMMAND = "transfer-write-scope"
TRANSFER_PAYLOAD_ENV = "WRITE_SCOPE_TRANSFER_JSON"
PENDING_AUDIT_SIDECAR_NAME = ".write-scope-transfer-pending-audit.json"

CLOSED_TASK_STATUSES = frozenset({"done", "superseded"})
ALLOWED_SOURCE_STATUSES = frozenset({"backlog", "todo", "blocked", "acceptance"})
ALLOWED_TARGET_STATUSES = frozenset({"backlog", "todo", "blocked", "in_progress"})
NON_WRITABLE_TASK_CLASSES = frozenset({"report", "verification", "audit", "analysis"})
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
_REPO_DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "config" / "project.config.json"


def _iso_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _is_valid_full_sha(value: str) -> bool:
    return bool(_FULL_SHA_RE.fullmatch(value))


def _assert_task_can_hold_write_scopes(task: Mapping[str, Any], *, context: str) -> None:
    tid = str(task.get("id") or "<unknown>").strip()
    mutates = task.get("mutates_canonical")
    task_class = str(task.get("task_class") or "").strip().lower()
    if mutates is False or task_class in NON_WRITABLE_TASK_CLASSES:
        raise SystemExit(
            f"Cannot assign or transfer write_scopes to non-writable task {tid} "
            f"(context={context}, mutates_canonical={mutates!r}, task_class={task_class!r})"
        )


def normalize_write_scope(raw: Any) -> str:
    """Validate and normalize a declared write_scope path without losing dir semantics."""
    if not isinstance(raw, str):
        raise SystemExit(f"Invalid write_scope (expected string): {raw!r}")
    if not raw or raw != raw.strip():
        raise SystemExit(f"Invalid write_scope (empty or surrounding whitespace): {raw!r}")
    if "\x00" in raw or "\\" in raw:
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


def find_write_scope_conflicts(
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
    mutates = metadata.get("mutates_canonical", (existing or {}).get("mutates_canonical"))
    env_mutates = _parse_bool_env_value(env.get("TASK_MUTATES_CANONICAL"))
    if env_mutates is not None:
        mutates = env_mutates
    task_class = metadata.get("task_class", (existing or {}).get("task_class"))
    env_task_class = str(env.get("TASK_CLASS") or "").strip()
    if env_task_class:
        task_class = env_task_class
    return {
        "id": task_id,
        "mutates_canonical": mutates,
        "task_class": task_class,
    }


def guard_task_board_pre_mutation(
    state: Mapping[str, Any],
    command: str,
    args: Sequence[str],
    *,
    status_file: Path,
    environ: Mapping[str, str] | None = None,
) -> None:
    """Enforce write_scope invariants before executing non-transfer task-board mutations."""
    if command != "assign":
        return
    env = os.environ if environ is None else environ
    if not args:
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

    protected_present = sorted(PROTECTED_WRITE_SCOPE_FIELDS.intersection(metadata))
    if protected_present:
        raise SystemExit(
            f"Cannot modify system-managed {', '.join(protected_present)} via assign"
        )

    task_id = str(args[0]).strip()
    existing = next(
        (t for t in _iter_validated_tasks(state) if str(t.get("id") or "").strip() == task_id),
        None,
    )
    effective_profile = _effective_assign_write_profile(existing, metadata, env)
    effective_profile["id"] = task_id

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
            if existing_scopes and (
                "mutates_canonical" in metadata
                or "task_class" in metadata
                or env.get("TASK_MUTATES_CANONICAL") is not None
                or str(env.get("TASK_CLASS") or "").strip()
            ):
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
        conflicts = find_write_scope_conflicts(state, task_id, candidate_scopes)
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
    if candidate_scopes:
        _assert_task_can_hold_write_scopes(effective_profile, context="assign")
    conflicts = find_write_scope_conflicts(state, task_id, candidate_scopes)
    if conflicts:
        detail = ", ".join(
            f"{other_id} ({req} overlaps {held})"
            for other_id, req, held in conflicts
        )
        raise SystemExit(
            f"Write scope conflict for {task_id}: {detail}. "
            f"Use {TRANSFER_WRITE_SCOPE_COMMAND} to transfer declared write_scopes atomically."
        )
    _guard_runtime_and_approvals(
        status_file,
        (task_id, task_id),
        {task_id: existing},
        env,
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

    before_by_id = {
        str(t.get("id") or "").strip(): t
        for t in _iter_validated_tasks(state_before)
        if str(t.get("id") or "").strip()
    }
    for after in _iter_validated_tasks(state_after):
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
                conflicts = find_write_scope_conflicts(state_after, tid, scopes)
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
    cfg_paths: dict[str, Any] = {}
    config_candidates = (
        _REPO_DEFAULT_CONFIG,
        root / ".orchestrator" / "config.json",
        root / ".orchestrator" / "config.local.json",
    )
    for path in config_candidates:
        try:
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                section = data.get("paths") if isinstance(data, dict) else None
                if isinstance(section, dict):
                    cfg_paths.update(section)
        except (OSError, ValueError):
            continue

    def resolve_path(env_key: str, cfg_key: str, default_name: str) -> Path:
        if env_key in env:
            raw = str(env.get(env_key) or "").strip()
            if not raw:
                raise SystemExit(
                    f"Cannot verify runtime guard: {env_key} is explicitly empty"
                )
            candidate = Path(raw).expanduser()
            return (candidate if candidate.is_absolute() else root / candidate).resolve()
        raw = cfg_paths.get(cfg_key)
        if isinstance(raw, str) and raw.strip():
            candidate = Path(raw.strip()).expanduser()
            return (candidate if candidate.is_absolute() else root / candidate).resolve()
        return (root / ".orchestrator" / default_name).resolve()

    return (
        resolve_path("ORCH_STATE_FILE", "state_file", "state.json"),
        resolve_path("ORCH_APPROVAL_QUEUE_FILE", "approval_queue", "approval-queue.json"),
        resolve_path("ORCH_EVENT_QUEUE_FILE", "event_queue", "event-queue.jsonl"),
    )


def _worker_workspace_paths(worker: Mapping[str, Any]) -> list[Path]:
    raw_candidates: list[str] = []
    for key in ("workspace_root", "worktree_path", "worktree", "workspace", "cwd"):
        raw = str(worker.get(key) or "").strip()
        if raw:
            raw_candidates.append(raw)
    command = worker.get("command")
    if isinstance(command, list):
        for index, token in enumerate(command[:-1]):
            if token == "-C":
                raw = str(command[index + 1] or "").strip()
                if raw:
                    raw_candidates.append(raw)
    unique: list[Path] = []
    seen: set[str] = set()
    for raw in raw_candidates:
        path = Path(raw).expanduser()
        key = str(path.resolve())
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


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


def _check_worker_worktree_clean(
    worktree_path: Path,
    task_id: str,
    task: Mapping[str, Any],
    worker: Mapping[str, Any] | None = None,
) -> None:
    try:
        status_proc = subprocess.run(
            ["git", "-C", str(worktree_path), "status", "--porcelain"],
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
    if status_proc.stdout.strip():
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
    if ahead > 0:
        candidate_sha = str(task.get("candidate_sha") or "").strip()
        if merge_sha and merge_sha != "not_applicable" and _is_valid_full_sha(candidate_sha):
            _verify_merge_sha_in_git(worktree_path, merge_sha, base_ref, task_id)
            try:
                head_proc = subprocess.run(
                    ["git", "-C", str(worktree_path), "rev-parse", "HEAD"],
                    text=True,
                    capture_output=True,
                    check=False,
                    timeout=15,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise SystemExit(
                    f"Cannot verify HEAD for {task_id} at {worktree_path}: {exc}"
                ) from exc
            if head_proc.returncode == 0 and head_proc.stdout.strip() == candidate_sha:
                return
        raise SystemExit(
            f"Unmerged local commits ({ahead}) exist in worktree for {task_id} at {worktree_path}"
        )


def _check_worker_deliverable_consumed(
    run_id: str,
    worker: Mapping[str, Any],
    task_id: str,
) -> None:
    effective_run_id = str(worker.get("run_id") or run_id).strip()
    raw_result_path = str(worker.get("result_path") or "").strip()
    raw_log_path = str(worker.get("log_path") or "").strip()
    worker_dict = dict(worker)

    reported: dict[str, Any] | None = None
    if raw_result_path:
        result_path = Path(raw_result_path)
        if result_path.exists():
            try:
                json.loads(result_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise SystemExit(
                    f"Cannot transfer write_scope: {task_id} has unreadable or malformed worker deliverable at {raw_result_path}: {exc}"
                ) from exc
            reported = worker_reported_outcome(worker_dict)
            if reported is None:
                raise SystemExit(
                    f"Cannot transfer write_scope: {task_id} has unreadable or malformed worker deliverable at {raw_result_path}"
                )
    if reported is None and worker.get("mode") == "antigravity" and raw_log_path:
        log_path = Path(raw_log_path)
        if log_path.exists():
            try:
                with log_path.open("rb") as handle:
                    handle.read(1)
            except OSError as exc:
                raise SystemExit(
                    f"Cannot transfer write_scope: {task_id} has unreadable worker log at {raw_log_path}: {exc}"
                ) from exc
            reported = worker_reported_outcome({**worker_dict, "result_path": None})

    if reported is not None:
        if not effective_run_id:
            raise SystemExit(
                f"Cannot transfer write_scope: {task_id} worker deliverable has no run_id to verify consumption"
            )
        expected_id = outcome_id(effective_run_id, reported)
        if worker.get("consumed_result_id") != expected_id:
            raise SystemExit(
                f"Cannot transfer write_scope: {task_id} worker {effective_run_id} "
                "has unconsumed or mismatched worker deliverable"
            )


def _pending_handoff_key_matches(entry: Any, task_ids: AbstractSet[str]) -> bool:
    if isinstance(entry, str):
        text = entry.strip()
        if not text:
            return True
        body = text[len("handoff:"):] if text.startswith("handoff:") else text
        if "|" in body:
            parts = body.split("|")
            if len(parts) != 5 or not parts[0].strip():
                return True  # Malformed watch_events.handoff_key -> fail closed
            return parts[0].strip() in task_ids
        if body in task_ids:
            return True
        return True  # Unrecognized format -> fail closed
    if isinstance(entry, Mapping):
        tid = str(entry.get("task_id") or "").strip()
        if not tid:
            return True
        return tid in task_ids
    return True  # Unknown entry shape -> fail closed


def _guard_runtime_and_approvals(
    status_file: Path,
    task_ids: tuple[str, str],
    tasks_by_id: Mapping[str, Mapping[str, Any]],
    env: Mapping[str, str],
) -> None:
    id_set = set(task_ids)
    state_file, approval_file, event_queue_file = _resolve_runtime_guard_paths(status_file, env)

    if not state_file.exists():
        raise SystemExit(
            f"Cannot verify active worker leases before write_scope transfer: runtime state file is missing at {state_file}"
        )
    try:
        runtime_state = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(
            f"Cannot verify active worker leases before write_scope transfer: {exc}"
        ) from exc
    if not isinstance(runtime_state, dict):
        raise SystemExit(
            "Cannot verify active worker leases before write_scope transfer: expected JSON object"
        )
    workers = runtime_state.get("workers")
    if not isinstance(workers, dict):
        raise SystemExit(
            "Cannot verify active worker leases before write_scope transfer: workers must be an object"
        )

    active_roots = active_worker_workspace_roots(runtime_state)
    repo_root = status_file.resolve().parent

    for run_id, worker in workers.items():
        if not isinstance(worker, dict):
            raise SystemExit(
                f"Cannot verify worker lease {run_id!r} before write_scope transfer: malformed record"
            )
        wtid = str(worker.get("task_id") or "").strip()
        if wtid not in id_set:
            continue
        wstatus = str(worker.get("status") or "").strip().lower()
        if is_active_worker(worker) or wstatus not in TERMINAL_WORKER_STATUSES:
            raise SystemExit(
                f"Cannot transfer write_scope: {wtid} has active or unknown worker lease {run_id} (status={wstatus!r})"
            )
        raw_pid = worker.get("pid")
        if raw_pid is not None:
            try:
                pid = int(raw_pid)
            except (TypeError, ValueError) as exc:
                raise SystemExit(
                    f"Cannot verify worker PID for {wtid} lease {run_id}: {raw_pid!r}"
                ) from exc
            if _pid_is_alive(pid):
                raise SystemExit(
                    f"Cannot transfer write_scope: {wtid} worker {run_id} PID {pid} is still alive"
                )
        _check_worker_deliverable_consumed(run_id, worker, wtid)
        for wt_path in _worker_workspace_paths(worker):
            resolved_wt = str(wt_path.expanduser().resolve())
            if resolved_wt in active_roots:
                raise SystemExit(
                    f"Cannot transfer write_scope: workspace {wt_path} for {wtid} is still held by an active worker"
                )
            if not wt_path.exists():
                task = tasks_by_id[wtid]
                merge_sha = str(task.get("merge_sha") or "").strip()
                if (
                    merge_sha
                    and merge_sha != "not_applicable"
                    and _is_valid_full_sha(merge_sha)
                    and (repo_root / ".git").exists()
                ):
                    base_ref = _resolve_base_ref(repo_root, worker, wtid)
                    _verify_merge_sha_in_git(repo_root, merge_sha, base_ref, wtid)
                    continue
                raise SystemExit(
                    f"Cannot verify disappeared worktree {wt_path} for {wtid}"
                )
            _check_worker_worktree_clean(wt_path, wtid, tasks_by_id[wtid], worker=worker)

    pending_handoff_keys = runtime_state.get("pending_handoff_keys")
    if pending_handoff_keys is not None:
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
                rtid = str(record.get("task_id") or "").strip()
                rstatus = str(record.get("status") or "").strip().lower()
                if rtid in id_set and rstatus not in {"completed", "failed"}:
                    raise SystemExit(
                        f"Cannot transfer write_scope: {rtid} has pending queue event {event_id} (status={rstatus!r})"
                    )

    if not approval_file.exists():
        raise SystemExit(
            f"Cannot verify pending approvals before write_scope transfer: approval queue file is missing at {approval_file}"
        )
    try:
        approval_state = json.loads(approval_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(
            f"Cannot verify pending approvals before write_scope transfer: {exc}"
        ) from exc
    if not isinstance(approval_state, dict):
        raise SystemExit(
            "Cannot verify pending approvals before write_scope transfer: expected JSON object"
        )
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
        item_task_id = str(item.get("task_id") or "").strip()
        worker_run_id = str(item.get("worker_run_id") or "").strip()
        worker = workers.get(worker_run_id) if worker_run_id else None
        worker_task_id = str(worker.get("task_id") or "").strip() if isinstance(worker, dict) else ""
        is_relevant = (item_task_id in id_set) or (worker_task_id in id_set)
        is_unattributable = not item_task_id and (not worker_run_id or not isinstance(worker, dict))
        if norm_status == "pending" and not item.get("decision"):
            if item_task_id in id_set:
                raise SystemExit(
                    f"Cannot transfer write_scope: {item_task_id} has a pending approval"
                )
            if worker_task_id in id_set:
                raise SystemExit(
                    f"Cannot transfer write_scope: {worker_task_id} has a pending approval via worker {worker_run_id}"
                )
            if is_unattributable:
                raise SystemExit(
                    "Cannot transfer write_scope: unattributable pending approval exists in approval queue"
                )
        elif norm_status not in TERMINAL_APPROVAL_STATUSES:
            raise SystemExit(
                f"Cannot transfer write_scope: approval queue contains entry with unknown status {raw_status!r}"
            )

    # Also ensure compatibility with canonical pending_approval_items filter.
    for item in pending_approval_items(approval_state):
        item_task_id = str(item.get("task_id") or "").strip()
        worker_run_id = str(item.get("worker_run_id") or "").strip()
        if item_task_id in id_set:
            raise SystemExit(
                f"Cannot transfer write_scope: {item_task_id} has a pending approval"
            )
        worker = workers.get(worker_run_id) if worker_run_id else None
        worker_task_id = str(worker.get("task_id") or "").strip() if isinstance(worker, dict) else ""
        if worker_task_id in id_set:
            raise SystemExit(
                f"Cannot transfer write_scope: {worker_task_id} has a pending approval via worker {worker_run_id}"
            )
        if not item_task_id and (not worker_run_id or not isinstance(worker, dict)):
            raise SystemExit(
                "Cannot transfer write_scope: unattributable pending approval exists in approval queue"
            )

    if not event_queue_file.exists():
        raise SystemExit(
            f"Cannot verify event queue before write_scope transfer: event queue file is missing at {event_queue_file}"
        )
    try:
        lines = event_queue_file.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise SystemExit(
            f"Cannot verify event queue before write_scope transfer: {exc}"
        ) from exc
    for line_no, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            event = json.loads(stripped)
        except ValueError as exc:
            raise SystemExit(
                f"Cannot verify event queue before write_scope transfer: malformed JSON at line {line_no}"
            ) from exc
        if not isinstance(event, dict):
            raise SystemExit(
                f"Cannot verify event queue before write_scope transfer: expected object at line {line_no}"
            )
        etid = str(event.get("task_id") or "").strip()
        if etid not in id_set:
            continue
        event_id = str(event.get("event_id") or "").strip()
        record = queue_events.get(event_id) if event_id else None
        rstatus = str(record.get("status") or "").strip().lower() if isinstance(record, dict) else ""
        if rstatus not in {"completed", "failed"}:
            raise SystemExit(
                f"Cannot transfer write_scope: {etid} has queued event {event_id or '<no-id>'} not yet terminal"
            )


def verify_transfer_single_writer_postconditions(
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

    _assert_task_can_hold_write_scopes(target, context=f"transfer commit target {target_id}")
    validate_write_scopes_list(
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

    target_conflicts = find_write_scope_conflicts(
        state_after,
        target_id,
        norm_transferred,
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

    all_remaining: list[str] = []
    if remaining_scopes_map:
        for dir_key, rem_values in remaining_scopes_map.items():
            if not isinstance(rem_values, Sequence) or isinstance(rem_values, (str, bytes)):
                raise SystemExit(
                    f"Transfer post-condition failed: invalid remaining_scopes[{dir_key!r}]"
                )
            all_remaining.extend(
                validate_write_scopes_list(
                    list(rem_values),
                    allow_empty=False,
                    context=f"remaining_scopes[{dir_key}]",
                )
            )
    if all_remaining:
        source_conflicts = find_write_scope_conflicts(
            state_after,
            source_id,
            all_remaining,
            exclude_task_ids={source_id},
        )
        if source_conflicts:
            detail = ", ".join(
                f"{other_id} ({req} overlaps {held})"
                for other_id, req, held in source_conflicts
            )
            raise SystemExit(
                f"Transfer post-condition failed: remaining_scopes single-writer violation for {source_id}: {detail}"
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
) -> Iterator[None]:
    """Acquire approval/event-queue locks and re-verify live runtime state before committing."""
    env = os.environ if environ is None else environ
    _state_file, approval_file, event_queue_file = _resolve_runtime_guard_paths(status_file, env)
    tasks_by_id = {
        str(t.get("id") or "").strip(): t
        for t in _iter_validated_tasks(state)
        if str(t.get("id") or "").strip() in {source_id, target_id}
    }
    source = tasks_by_id.get(source_id)
    target = tasks_by_id.get(target_id)
    if source is None or target is None:
        raise SystemExit(f"Cannot verify transfer commit guards: missing {source_id} or {target_id}")
    with ApprovalRepository(approval_file).lock(), hold_jsonl_lock(event_queue_file):
        _guard_board_handoffs_and_deliverables(state, source, target)
        _guard_runtime_and_approvals(
            status_file,
            (source_id, target_id),
            {source_id: source, target_id: target},
            env,
        )
        if state_after is not None:
            raw_transferred = (
                transfer_log_entry.get("scopes")
                if isinstance(transfer_log_entry, Mapping)
                else None
            )
            if raw_transferred is None:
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
            verify_transfer_single_writer_postconditions(
                state_after,
                source_id,
                target_id,
                raw_transferred,
                raw_remaining,
            )
        yield


def _guard_board_handoffs_and_deliverables(
    state: Mapping[str, Any],
    source: Mapping[str, Any],
    target: Mapping[str, Any],
) -> None:
    source_id = str(source["id"])
    target_id = str(target["id"])
    id_set = {source_id, target_id}

    handoffs = state.get("handoffs")
    if handoffs is not None:
        if not isinstance(handoffs, list):
            raise SystemExit("Cannot verify board handoffs: state.handoffs must be a list")
        for handoff in handoffs:
            if not isinstance(handoff, dict):
                raise SystemExit("Cannot verify board handoffs: malformed handoff entry")
            htid = str(handoff.get("task_id") or "").strip()
            if htid in id_set and str(handoff.get("status") or "").strip().lower() != "done":
                raise SystemExit(
                    f"Cannot transfer write_scope: {htid} has a pending board handoff"
                )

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
        tstatus = str(task.get("status") or "").strip().lower()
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
        candidate_sha = str(task.get("candidate_sha") or "").strip()
        merge_sha = str(task.get("merge_sha") or "").strip()
        if merge_sha and merge_sha != "not_applicable" and not _is_valid_full_sha(merge_sha):
            raise SystemExit(
                f"Cannot transfer write_scope: {tid} has invalid merge_sha {merge_sha!r}"
            )
        has_merge = bool(merge_sha and merge_sha != "not_applicable" and _is_valid_full_sha(merge_sha))
        if candidate_sha and candidate_sha != "not_applicable" and not has_merge:
            raise SystemExit(
                f"Cannot transfer write_scope: {tid} has unmerged candidate deliverable {candidate_sha}"
            )
        review_handoff = task.get("candidate_review_handoff")
        if isinstance(review_handoff, dict) and review_handoff and not has_merge:
            raise SystemExit(
                f"Cannot transfer write_scope: {tid} has unmerged candidate_review_handoff"
            )
        if tstatus == "acceptance" and task.get("mutates_canonical") is not False and not has_merge:
            raise SystemExit(
                f"Cannot transfer write_scope: {tid} is in acceptance without recorded merge_sha"
            )


def _verify_lossless_directory_split(
    repo_root: Path,
    dir_scope: str,
    transferred_in_dir: Sequence[str],
    remaining_in_dir: Sequence[str],
) -> None:
    rel_dir = dir_scope[:-3] if dir_scope.endswith("/**") else dir_scope.rstrip("/")
    dir_path = repo_root / rel_dir
    if not dir_path.exists() or not dir_path.is_dir():
        raise SystemExit(
            f"Cannot prove lossless directory split for {dir_scope!r}: directory does not exist at {dir_path}"
        )

    existing_files: set[str] = set()
    for current_root, dir_names, file_names in os.walk(dir_path):
        dir_names[:] = [d for d in dir_names if d not in {".git", "__pycache__"}]
        current_path = Path(current_root)
        for fname in file_names:
            rel_path = (current_path / fname).relative_to(repo_root).as_posix()
            existing_files.add(rel_path)

    if (repo_root / ".git").exists():
        try:
            ls_proc = subprocess.run(
                ["git", "-C", str(repo_root), "ls-files", "--", rel_dir],
                text=True,
                capture_output=True,
                check=False,
                timeout=15,
            )
            if ls_proc.returncode == 0:
                for line in ls_proc.stdout.splitlines():
                    cleaned = line.strip()
                    if cleaned:
                        existing_files.add(cleaned)
        except (OSError, subprocess.SubprocessError):
            pass

    if not existing_files:
        raise SystemExit(
            f"Cannot prove lossless directory split for {dir_scope!r}: directory has no files to verify coverage"
        )

    partition = list(transferred_in_dir) + list(remaining_in_dir)
    uncovered = sorted(
        path for path in existing_files if not any(scope_contains(scope, path) for scope in partition)
    )
    if uncovered:
        preview = ", ".join(uncovered[:10])
        raise SystemExit(
            f"Lossless directory split failed for {dir_scope!r}: uncovered file(s): {preview}"
        )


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
        payload = json.loads(raw)
    except ValueError as exc:
        raise SystemExit(f"Invalid transfer payload JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise SystemExit("Transfer payload must decode to a JSON object")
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

    for task in (source, target):
        tid = str(task["id"])
        hist = task.get("write_scope_transfer_history")
        if hist is not None:
            if not isinstance(hist, list) or any(not isinstance(item, dict) for item in hist):
                raise SystemExit(f"Malformed write_scope_transfer_history on {tid}")
            if transfer_id_raw is not None and any(item.get("transfer_id") == transfer_id for item in hist):
                raise SystemExit(f"Replay rejected: transfer_id {transfer_id!r} already recorded on {tid}")
    if transfer_id_raw is not None and _transfer_id_in_audit_log(status_file, transfer_id):
        raise SystemExit(f"Replay rejected: transfer_id {transfer_id!r} already exists in audit log")

    _assert_task_can_hold_write_scopes(target, context=f"transfer target {target_id}")
    _guard_board_handoffs_and_deliverables(state, source, target)
    _guard_runtime_and_approvals(
        status_file,
        (source_id, target_id),
        {source_id: source, target_id: target},
        env,
    )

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
            _verify_lossless_directory_split(repo_root, src_scope, overlapping, rem_list)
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

    for rem_scope in all_new_remaining:
        for tgt_scope in new_target_scopes:
            if scopes_overlap(rem_scope, tgt_scope):
                raise SystemExit(
                    f"Cannot split directory: remaining scope {rem_scope!r} on {source_id} "
                    f"overlaps target scope {tgt_scope!r} on {target_id}"
                )

    for split_dir in applied_remaining:
        src_in_split = [s for s in new_source_scopes if scopes_overlap(s, split_dir)]
        tgt_in_split = [t for t in new_target_scopes if scopes_overlap(t, split_dir)]
        for s_scope in src_in_split:
            for t_scope in tgt_in_split:
                if scopes_overlap(s_scope, t_scope):
                    raise SystemExit(
                        f"Post-condition failed: split directory {split_dir!r} leaves overlapping "
                        f"scope {s_scope!r} on {source_id} and {t_scope!r} on {target_id}"
                    )

    target_conflicts = find_write_scope_conflicts(
        state,
        target_id,
        transferred_scopes,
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

    if all_new_remaining:
        source_conflicts = find_write_scope_conflicts(
            state,
            source_id,
            all_new_remaining,
            exclude_task_ids={source_id, target_id},
        )
        if source_conflicts:
            detail = ", ".join(
                f"{other_id} ({req} overlaps {held})"
                for other_id, req, held in source_conflicts
            )
            raise SystemExit(
                f"Cannot retain remaining_scopes on {source_id}: conflicts with open task(s): {detail}"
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


def _transfer_id_exists_in_log_unlocked(log_path: Path, transfer_id: str) -> bool:
    if not transfer_id or not log_path.exists():
        return False
    try:
        lines = log_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            item = json.loads(stripped)
        except ValueError:
            continue
        if (
            isinstance(item, dict)
            and item.get("type") == "write_scope_transfer"
            and item.get("transfer_id") == transfer_id
        ):
            return True
    return False


def _transfer_id_in_audit_log(status_file: Path, transfer_id: str) -> bool:
    log_path = _audit_log_path(status_file)
    with _hold_log_lock(log_path):
        return _transfer_id_exists_in_log_unlocked(log_path, transfer_id)


def append_transfer_audit_log(status_file: Path, entry: Mapping[str, Any]) -> None:
    """Idempotently append a single transfer audit entry after commit succeeds."""
    log_path = _audit_log_path(status_file)
    transfer_id = str(entry.get("transfer_id") or "").strip()
    payload = (json.dumps(dict(entry), ensure_ascii=False) + "\n").encode("utf-8")
    with _hold_log_lock(log_path):
        if transfer_id and _transfer_id_exists_in_log_unlocked(log_path, transfer_id):
            return
        fd = os.open(log_path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o644)
        try:
            written = 0
            while written < len(payload):
                chunk = os.write(fd, payload[written:])
                if chunk == 0:
                    raise OSError(f"short write while appending {log_path}")
                written += chunk
            try:
                os.fsync(fd)
            except OSError:
                pass
        finally:
            os.close(fd)


def write_pending_transfer_audit_sidecar(status_file: Path, entry: Mapping[str, Any]) -> None:
    """Persist an uncommitted audit entry if both audit append and board rollback fail."""
    sidecar = _pending_audit_sidecar_path(status_file)
    existing: list[dict[str, Any]] = []
    if sidecar.exists():
        try:
            loaded = json.loads(sidecar.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                existing = [item for item in loaded if isinstance(item, dict)]
        except (OSError, ValueError):
            existing = []
    transfer_id = str(entry.get("transfer_id") or "").strip()
    if not any(str(item.get("transfer_id") or "").strip() == transfer_id for item in existing):
        existing.append(dict(entry))
    tmp = sidecar.with_name(f"{sidecar.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(existing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, sidecar)


def reconcile_pending_transfer_audits(status_file: Path, state: Mapping[str, Any]) -> int:
    """Flush any committed transfer audit entries recorded in the recovery sidecar."""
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

    flushed = 0
    remaining: list[dict[str, Any]] = []
    for item in loaded:
        if not isinstance(item, dict):
            continue
        tid = str(item.get("transfer_id") or "").strip()
        if not tid or tid not in committed_ids:
            # Transfer was rolled back or entry is unattributable; drop safely.
            continue
        try:
            append_transfer_audit_log(status_file, item)
            flushed += 1
        except OSError:
            remaining.append(item)

    if remaining:
        tmp = sidecar.with_name(f"{sidecar.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(remaining, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, sidecar)
    else:
        try:
            sidecar.unlink()
        except FileNotFoundError:
            pass
    return flushed
