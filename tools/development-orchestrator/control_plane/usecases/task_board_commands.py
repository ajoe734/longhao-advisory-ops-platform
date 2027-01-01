from __future__ import annotations

import hashlib
import importlib.util
import os
import sys
import threading
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Iterator, Mapping

from control_plane.infra.task_board_repo import TaskBoardUnreadable, read_task_board, task_board_transaction
from control_plane.infra.review_source import task_is_dispatch_eligible_for_agent
from control_plane.usecases.acceptance_collection_transfer import (
    OwnerTransfer,
    UnsettledTransfer,
    approvals_of_candidate,
    delivery_is_merged,
    finish_interrupted_transfer,
    recoverable_commit,
)
from control_plane.usecases.write_scope_transfer import (
    DELIVERY_FINAL_ENV,
    PENDING_AUDIT_SIDECAR_NAME,
    TRANSFER_PAYLOAD_ENV,
    TRANSFER_WRITE_SCOPE_COMMAND,
    append_transfer_audit_log,
    clear_pending_transfer_audit_sidecar,
    close_superseded_run,
    execute_write_scope_transfer,
    guard_run_lease,
    guard_task_board_post_mutation,
    guard_task_board_pre_mutation,
    locked_transfer_commit_guards,
    reconcile_pending_transfer_audits,
    receipts_awaiting_settlement,
    reservation_on_file,
    transfer_committed_on_disk,
    transfer_id_in_audit_log,
    write_pending_transfer_audit_sidecar,
)


TaskBoardHandler = Callable[[dict[str, Any], list[str]], Any]


@dataclass(frozen=True)
class TaskBoardCommandRuntime:
    status_file: Path
    load_state: Callable[[], dict[str, Any]]
    save_state: Callable[[dict[str, Any]], None]
    sync_all: Callable[[dict[str, Any]], None]
    read_only_commands: Mapping[str, TaskBoardHandler]
    mutation_commands: Mapping[str, TaskBoardHandler]
    append_log: Callable[[dict[str, Any]], None] | None = None


@dataclass(frozen=True)
class TaskBoardCommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""
    payload: Any = None

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def error(self) -> str:
        return self.stderr.strip() or self.stdout.strip() or "unknown error"


class TaskBoardCommandExecutor:
    """Canonical transaction boundary for every task-board command."""

    def __init__(self, runtime: TaskBoardCommandRuntime) -> None:
        self.runtime = runtime

    def execute(self, command: str, args: list[str]) -> int:
        self.execute_with_result(command, args)
        return 0

    def execute_with_result(self, command: str, args: list[str]) -> Any:
        handler = self.runtime.read_only_commands.get(command)
        if handler is not None:
            # The repository replaces the JSON atomically; readers need no writable lock.
            return handler(self.runtime.load_state(), args)

        handler = self.runtime.mutation_commands.get(command)
        builtin_transfer = handler is None and command == TRANSFER_WRITE_SCOPE_COMMAND
        if handler is None and not builtin_transfer:
            raise SystemExit(f"Unknown command: {command}")

        with _plain_identity(), task_board_transaction(self.runtime.status_file):
            try:
                # The loader below takes the last of two equal keys. Which one is current cannot
                # be told, and saving, or settling an audit by it, would make the choice final.
                read_task_board(self.runtime.status_file)
            except TaskBoardUnreadable as exc:
                raise SystemExit(str(exc)) from exc
            state = self.runtime.load_state()
            if (self.runtime.status_file.resolve().parent / PENDING_AUDIT_SIDECAR_NAME).exists():
                reconcile_pending_transfer_audits(self.runtime.status_file, state)
            if self.runtime.append_log is not None:
                finish_interrupted_transfer(self.runtime.status_file, state, self.runtime.append_log)
            state_before = deepcopy(state)
            self._guard_worker_command(state, command, args)
            only_closes_run = guard_run_lease(state, command, args, status_file=self.runtime.status_file)
            guard_task_board_pre_mutation(
                state,
                command,
                args,
                status_file=self.runtime.status_file,
            )
            transfer_log_entry: dict[str, Any] | None = None
            if builtin_transfer:
                result, transfer_log_entry = execute_write_scope_transfer(
                    state,
                    args,
                    status_file=self.runtime.status_file,
                )
            else:
                handler_globals = getattr(handler, "__globals__", None)
                orig_append_log = (
                    handler_globals.get("append_log")
                    if isinstance(handler_globals, dict) and callable(handler_globals.get("append_log"))
                    else None
                )
                buffered_logs: list[Any] = []
                if orig_append_log is not None:
                    handler_globals["append_log"] = buffered_logs.append
                try:
                    if only_closes_run:
                        result = None
                        buffered_logs.append(close_superseded_run(state, args))
                    else:
                        result = handler(state, args)
                    guard_task_board_post_mutation(state_before, state, command, args)
                finally:
                    if orig_append_log is not None:
                        handler_globals["append_log"] = orig_append_log
                if orig_append_log is not None:
                    for entry in buffered_logs:
                        orig_append_log(entry)
            self._record_worker_outcome(state, command, args, status_file=self.runtime.status_file)
            owner_transfer = getattr(state, "owner_transfer", None)
            if transfer_log_entry is not None:
                self._commit_transfer(state_before, state, transfer_log_entry)
            elif owner_transfer is not None:
                self._commit_owner_transfer(state_before, state, owner_transfer)
            else:
                try:
                    self.runtime.sync_all(state)
                except Exception:
                    self.runtime.save_state(state_before)
                    raise
        return result

    def _stage_sync(self, state: dict[str, Any]) -> dict[str, Any] | None:
        """Bring everything up to date except the board; return the board to save, or None if it cannot be held back."""
        sync_globals = getattr(self.runtime.sync_all, "__globals__", None)
        if not isinstance(sync_globals, dict) or sync_globals.get("save_state") is not self.runtime.save_state:
            return None
        staged_states: list[dict[str, Any]] = []
        original_save = sync_globals["save_state"]
        sync_globals["save_state"] = lambda payload: staged_states.append(deepcopy(payload))
        try:
            self.runtime.sync_all(state)
        finally:
            sync_globals["save_state"] = original_save
        return staged_states[-1] if staged_states else deepcopy(state)

    def _commit_owner_transfer(
        self, state_before: dict[str, Any], state: dict[str, Any], transfer: OwnerTransfer,
    ) -> None:
        """Save the transfer and its log entry together, or neither, while its last check still holds."""
        try:
            staged = self._stage_sync(state)
            with transfer.commit_guard(), recoverable_commit(self.runtime.status_file, transfer.log_entry):
                if staged is None:
                    self.runtime.sync_all(state)
                else:
                    self.runtime.save_state(staged)
                transfer.append_log()
        except UnsettledTransfer:
            raise
        except BaseException:
            # The summaries may name the new owner already. The next command writes them again in any case.
            try:
                self._stage_sync(state_before)
            except Exception:
                pass
            raise

    def _commit_transfer(
        self,
        state_before: dict[str, Any],
        state: dict[str, Any],
        transfer_log_entry: dict[str, Any],
    ) -> None:
        source_id = str(transfer_log_entry.get("source_task_id") or "")
        target_id = str(transfer_log_entry.get("target_task_id") or "")
        transfer_id = str(transfer_log_entry.get("transfer_id") or "")
        split_observations = transfer_log_entry.pop("_split_observations", None)
        final_state = self._stage_sync(state)
        if final_state is None:
            with locked_transfer_commit_guards(
                self.runtime.status_file,
                source_id,
                target_id,
                state_before,
                state_after=state,
                transfer_log_entry=transfer_log_entry,
                split_observations=split_observations,
            ):
                write_pending_transfer_audit_sidecar(self.runtime.status_file, transfer_log_entry)
                try:
                    self.runtime.sync_all(state)
                except Exception:
                    try:
                        self.runtime.save_state(state_before)
                    except Exception:
                        pass
                    else:
                        if transfer_committed_on_disk(self.runtime.status_file, transfer_id) is False:
                            clear_pending_transfer_audit_sidecar(self.runtime.status_file, transfer_id)
                    raise
                try:
                    append_transfer_audit_log(self.runtime.status_file, transfer_log_entry)
                except Exception:
                    if transfer_id and transfer_id_in_audit_log(self.runtime.status_file, transfer_id):
                        clear_pending_transfer_audit_sidecar(self.runtime.status_file, transfer_id)
                    else:
                        try:
                            self.runtime.save_state(state_before)
                        except Exception:
                            pass
                        else:
                            if transfer_committed_on_disk(self.runtime.status_file, transfer_id) is False:
                                clear_pending_transfer_audit_sidecar(self.runtime.status_file, transfer_id)
                    raise
                clear_pending_transfer_audit_sidecar(self.runtime.status_file, transfer_id)
            return

        with locked_transfer_commit_guards(
            self.runtime.status_file,
            source_id,
            target_id,
            state_before,
            state_after=final_state,
            transfer_log_entry=transfer_log_entry,
            split_observations=split_observations,
        ):
            # Persist the recovery sidecar BEFORE replacing ai-status.json so an
            # abrupt os._exit / crash between board commit and audit append can
            # be reconciled idempotently on the next command.
            write_pending_transfer_audit_sidecar(self.runtime.status_file, transfer_log_entry)
            try:
                self.runtime.save_state(final_state)
            except Exception:
                # Only drop the recovery sidecar if we can prove the board did
                # NOT commit on disk (a late OSError may fire after os.replace).
                if transfer_committed_on_disk(self.runtime.status_file, transfer_id) is False:
                    clear_pending_transfer_audit_sidecar(self.runtime.status_file, transfer_id)
                raise
            try:
                append_transfer_audit_log(self.runtime.status_file, transfer_log_entry)
            except Exception:
                if transfer_id and transfer_id_in_audit_log(self.runtime.status_file, transfer_id):
                    # Audit entry is already durable on disk (e.g. post-close OSError):
                    # keep the committed board state consistent with the log.
                    clear_pending_transfer_audit_sidecar(self.runtime.status_file, transfer_id)
                else:
                    try:
                        self.runtime.save_state(state_before)
                    except Exception:
                        # Rollback failed; keep the recovery sidecar for reconciliation.
                        pass
                    else:
                        if transfer_committed_on_disk(self.runtime.status_file, transfer_id) is False:
                            clear_pending_transfer_audit_sidecar(self.runtime.status_file, transfer_id)
                raise
            clear_pending_transfer_audit_sidecar(self.runtime.status_file, transfer_id)

    @staticmethod
    def _guard_worker_command(state: dict[str, Any], command: str, args: list[str]) -> None:
        role = os.environ.get("ORCH_DISPATCH_ROLE", "")
        if role not in {"owner", "reviewer"} or not os.environ.get("ORCH_RUN_ID"):
            return
        task_id = os.environ.get("ORCH_DISPATCH_TASK_ID", "")
        if command not in {"start", "progress", "note", "handoff", "approve", "reopen", "blocker", "system-block", "record-acceptance", "request-acceptance-review", "decline-acceptance-review"}:
            raise SystemExit("Dispatched workers must use their assigned task lifecycle commands")
        if not args or args[0] != task_id:
            raise SystemExit("Dispatched worker cannot mutate a different task")
        task = next((t for t in state.get("tasks", []) if t.get("id") == task_id), {})
        agent = os.environ.get("ORCH_DISPATCH_AGENT", "")
        if task.get(role) != agent or not task_is_dispatch_eligible_for_agent(
            task, agent, role, reopening=command == "reopen",
        ):
            raise SystemExit("Worker assignment changed; discard stale attempt")
        # Match command_reopen, before it can append a resolution log or clear the frozen candidate and
        # its evidence. The name alone does not say who asks: an owner's run can use the reviewer's.
        merged_reopen = command == "reopen" and delivery_is_merged(task)
        if command in {"request-acceptance-review", "decline-acceptance-review"} or merged_reopen:
            if os.environ.get("AI_NAME", "") != agent:
                raise SystemExit("Acceptance review command actor must match the dispatched agent")
            if command == "decline-acceptance-review" and role != "reviewer":
                raise SystemExit("Only a reviewer dispatch can decline acceptance review")
            if merged_reopen and role != "reviewer":
                raise SystemExit("Only a reviewer dispatch can reopen acceptance review or a merged delivery")
        if command == "system-block":
            actor_env = os.environ.get("AI_NAME", "")
            producer_env = os.environ.get("AI_STATUS_PRODUCER", "")
            if actor_env != agent and not (
                actor_env == "Supervisor" and producer_env == "worker_result_recovery"
            ):
                raise SystemExit(
                    "System block actor must match the dispatched agent or Supervisor worker recovery"
                )
        if role == "reviewer":
            for key in ("candidate_sha", "candidate_generation"):
                if str(task.get(key) or "") != os.environ.get(f"ORCH_DISPATCH_{key.upper()}", ""):
                    raise SystemExit("Review candidate changed; discard stale attempt")
        elif role == "owner":
            if str(task.get("candidate_generation") or "") != os.environ.get("ORCH_DISPATCH_CANDIDATE_GENERATION", ""):
                raise SystemExit("Engineering generation changed; discard stale attempt")

    @staticmethod
    def _record_worker_outcome(
        state: dict[str, Any], command: str, args: list[str], *, status_file: Path | None = None,
    ) -> None:
        # Store evidence with the canonical transaction, never infer success from
        # the activity log (which may survive a rolled-back command).
        outcomes = {"handoff": "advanced", "approve": "advanced", "reopen": "advanced",
                    "request-acceptance-review": "progress", "decline-acceptance-review": "advanced",
                    "progress": "progress", "blocker": "blocked", "system-block": "blocked"}
        run_id = os.environ.get("ORCH_RUN_ID", "").strip()
        if not run_id or command not in outcomes or not args:
            return
        task = next((t for t in state.get("tasks", []) if t.get("id") == args[0]), None)
        if task is None:
            return
        receipts = task.setdefault("worker_outcomes", {})
        previous = receipts.get(run_id) or {}
        agent = os.environ.get("ORCH_DISPATCH_AGENT") or os.environ.get("AI_NAME", "")
        final = (
            # The last word of a delivery, also on a closed card, which accepts no other ending.
            command == "progress" and os.environ.get(DELIVERY_FINAL_ENV, "").strip() == "1"
            # A reviewer who sends the card back is done; an owner who reopens it is about to start.
            or command == "reopen" and agent == task.get("reviewer") != task.get("owner")
        )
        # Reopening can be the first step of the work; what the run ends with replaces it.
        if previous.get("outcome") == "advanced" and not (
            previous.get("command") == "reopen" and (final or outcomes[command] != "progress")
        ):
            return
        receipts[run_id] = {"outcome": outcomes[command], "command": command,
                            "agent": agent,
                            "role": os.environ.get("ORCH_DISPATCH_ROLE", ""),
                            "candidate_sha": task.get("candidate_sha"),
                            "candidate_generation": task.get("candidate_generation"),
                            "summary": str(args[-1]), "at": task.get("last_update")}
        if final:
            receipts[run_id]["final"] = True
        lease_id = os.environ.get("ORCH_DISPATCH_LEASE_ID", "").strip() or (
            reservation_on_file(run_id, status_file=status_file) if status_file is not None else ""
        )
        if lease_id:
            # Names the delivery even if the supervisor never recorded this run id, or has dropped its record since.
            receipts[run_id]["lease_id"] = lease_id
        # A long external wait must not evict the only same-generation
        # approval needed to verify an integrated development dependency.
        if len(receipts) > 32:
            # A transfer needs the approval of the reviewer it was submitted to as well,
            # also after the seat moved or while a blocker holds the merged task.
            keep_ids = {run_id} | approvals_of_candidate(task)
            req = task.get("acceptance_review_request")
            if isinstance(req, dict) and req.get("system_block_run_id"):
                keep_ids.add(str(req["system_block_run_id"]))
            if status_file is not None:
                # Until the supervisor has settled a delivery, its receipt is all that says it ended.
                keep_ids |= receipts_awaiting_settlement(task, status_file=status_file)
            while len(receipts) > 32:
                evict = next((key for key in receipts if key not in keep_ids), None)
                if evict is None:
                    break
                receipts.pop(evict)


_MODULE_CACHE: dict[tuple[str, str], ModuleType] = {}
_MODULE_CACHE_LOCK = threading.Lock()
_ENVIRON_LOCK = threading.RLock()
TASK_BOARD_SCRIPT = Path(__file__).resolve().parents[2] / "bin" / "ai_status.py"


@contextmanager
def _temporary_environ(values: Mapping[str, str | None]) -> Iterator[None]:
    previous = {key: os.environ.get(key) for key in values}
    for key, value in values.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@contextmanager
def _plain_identity() -> Iterator[None]:
    """Who runs this command, without blanks around it, so that a check and what is recorded are about the same run."""
    given = {
        key: os.environ.get(key, "") for key in (
            "ORCH_RUN_ID", "ORCH_DISPATCH_LEASE_ID", "ORCH_DISPATCH_TASK_ID", "ORCH_DISPATCH_AGENT", "ORCH_DISPATCH_ROLE",
        )
    }
    with _temporary_environ({key: value.strip() for key, value in given.items() if value.strip() not in ("", value)}):
        yield


def _load_task_board_module(status_root: Path, script: Path) -> ModuleType:
    key = (str(status_root.resolve()), str(script.resolve()))
    with _MODULE_CACHE_LOCK:
        cached = _MODULE_CACHE.get(key)
        if cached is not None:
            return cached

        digest = hashlib.sha256("\0".join(key).encode("utf-8")).hexdigest()[:16]
        module_name = f"_drts_task_board_{digest}"
        spec = importlib.util.spec_from_file_location(module_name, script)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Unable to load task-board module at {script}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        try:
            with _ENVIRON_LOCK, _temporary_environ({"AI_STATUS_ROOT": str(status_root)}):
                spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(module_name, None)
            raise
        _MODULE_CACHE[key] = module
        return module


def run_task_board_command(
    config: dict[str, Any],
    command: str,
    args: list[str] | tuple[str, ...] = (),
    *,
    environ: Mapping[str, str] | None = None,
) -> TaskBoardCommandResult:
    """Invoke the canonical task-board command path without a subprocess."""

    paths = config.get("paths", {})
    status_value = paths.get("status_file")
    if not status_value:
        return TaskBoardCommandResult(2, stderr="Missing paths.status_file")
    status_file = Path(str(status_value)).expanduser().resolve()
    status_root = status_file.parent
    script = TASK_BOARD_SCRIPT
    if not script.exists():
        return TaskBoardCommandResult(2, stderr=f"Status command module not found at {script}")

    command_env: dict[str, str | None] = {str(key): str(value) for key, value in (environ or {}).items()}
    for path_key, env_key in (
        ("state_file", "ORCH_STATE_FILE"),
        ("approval_queue", "ORCH_APPROVAL_QUEUE_FILE"),
        ("event_queue", "ORCH_EVENT_QUEUE_FILE"),
    ):
        raw_path = paths.get(path_key)
        configured_resolved: Path | None = None
        if raw_path:
            candidate = Path(str(raw_path)).expanduser()
            configured_resolved = candidate.resolve() if candidate.is_absolute() else (status_root / candidate).resolve()
        if env_key in command_env:
            override_raw = str(command_env.get(env_key) or "").strip()
            if override_raw and configured_resolved is not None:
                override_candidate = Path(override_raw).expanduser()
                override_resolved = (
                    override_candidate.resolve()
                    if override_candidate.is_absolute()
                    else (status_root / override_candidate).resolve()
                )
                if override_resolved != configured_resolved:
                    return TaskBoardCommandResult(
                        1,
                        stderr=(
                            f"Conflicting {env_key} ({override_resolved}) does not match "
                            f"configured paths.{path_key} ({configured_resolved})"
                        ),
                    )
            continue
        command_env[env_key] = str(configured_resolved) if configured_resolved is not None else None
    try:
        module = _load_task_board_module(status_root, script)
        with _ENVIRON_LOCK, _temporary_environ(command_env):
            payload = module.execute_command(command, list(map(str, args)))
        return TaskBoardCommandResult(0, payload=payload)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        message = str(exc.code) if exc.code and not isinstance(exc.code, int) else ""
        return TaskBoardCommandResult(code, stderr=message)
    except Exception as exc:
        return TaskBoardCommandResult(1, stderr=f"{type(exc).__name__}: {exc}")


def transfer_write_scope(
    config: dict[str, Any],
    *,
    source_task_id: str,
    target_task_id: str,
    scopes: list[str] | tuple[str, ...],
    expected_source_version: str,
    expected_target_version: str,
    reason: str,
    remaining_scopes: Mapping[str, list[str] | tuple[str, ...]] | None = None,
    transfer_id: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> TaskBoardCommandResult:
    """Invoke the atomic write_scope transfer strictly through run_task_board_command."""
    import json

    payload: dict[str, Any] = {
        "scopes": list(scopes),
        "expected_source_version": expected_source_version,
        "expected_target_version": expected_target_version,
    }
    if remaining_scopes is not None:
        payload["remaining_scopes"] = {k: list(v) for k, v in remaining_scopes.items()}
    if transfer_id is not None:
        payload["transfer_id"] = transfer_id
    command_env = {str(key): str(value) for key, value in (environ or {}).items()}
    command_env[TRANSFER_PAYLOAD_ENV] = json.dumps(payload, ensure_ascii=False)
    return run_task_board_command(
        config,
        TRANSFER_WRITE_SCOPE_COMMAND,
        [source_task_id, target_task_id, reason],
        environ=command_env,
    )
