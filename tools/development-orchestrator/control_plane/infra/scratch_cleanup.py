"""Reclaim the scratch space workers leave behind in the shared temp directory.

Workers and their test runs copy whole checkouts into /tmp and exit without
removing them. The disk guard only knows about registered worktrees and files
under `.orchestrator/`, so nothing here owned that space, and it was patched
with per-machine cron scripts that lived outside the repository.

Two mechanisms, both driven by `supervisor.scratch_cleanup` in the config:

1. Each worker launch gets its own TMPDIR, `<root>/orch-<digest of run id>`.
   Whatever honours TMPDIR (pytest, mktemp, tempfile, node) lands there, and
   the directory is reclaimed once the run is over.
2. Workers also write literal `/tmp/<name>` paths, which TMPDIR cannot
   redirect. A periodic sweep removes those once they are idle and unused.

The sweep walks hundreds of thousands of files, which takes far longer than a
supervisor tick may. It therefore runs as a child process
(bin/scratch-cleanup.py) and the supervisor only starts it and reads its report.
"""
from __future__ import annotations

import errno
import fcntl
import fnmatch
import getpass
import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable

from common import canonical_workspace_root, config_path, parse_iso_utc, utc_now, write_activity_log
from control_plane.domain.worker_lifecycle import ACTIVE_WORKER_STATUSES

RUN_DIR_PREFIX = "orch-"
RUN_DIR_PATTERN = re.compile(r"orch-[0-9a-f]{10}")

SSHD_NAMES = frozenset({"sshd", "sshd-session"})
SSH_SERVICE_CGROUPS = frozenset({"/system.slice/ssh.service", "/system.slice/sshd.service"})
UNIX_SOCKET_COLUMNS = ["Num", "RefCount", "Protocol", "Flags", "Type", "St", "Inode", "Path"]

_PG_VERSION_RE = re.compile(r"^[0-9]+(\.[0-9]+)?$")
_PG_DATA_TOP_DIRS: frozenset[str] = frozenset({
    "base",
    "global",
    "log",
    "pg_clog",
    "pg_commit_ts",
    "pg_dynshmem",
    "pg_log",
    "pg_logical",
    "pg_multixact",
    "pg_notify",
    "pg_replslot",
    "pg_serial",
    "pg_snapshots",
    "pg_stat",
    "pg_stat_tmp",
    "pg_subtrans",
    "pg_tblspc",
    "pg_twophase",
    "pg_wal",
    "pg_xact",
    "pg_xlog",
})
_PG_DATA_TOP_FILES: frozenset[str] = frozenset({
    "PG_VERSION",
    "pg_hba.conf",
    "pg_ident.conf",
    "postgresql.conf",
    "postgresql.auto.conf",
    "postmaster.pid",
    "postmaster.opts",
    "current_logfiles",
    "backup_label",
    "backup_label.old",
    "backup_manifest",
    "tablespace_map",
    "tablespace_map.old",
    "standby.signal",
    "recovery.signal",
    "recovery.conf",
    "recovery.done",
    "log",
    "pg.log",
    "postgres.log",
    "server.log",
    ".handle_pids.json",
    ".handle_pids.json.lock",
})
_PG_SOCKET_LOCK_RE = re.compile(r"^\.s\.PGSQL\.[0-9]+\.lock$")
_PG_SOCKET_RE = re.compile(r"^\.s\.PGSQL\.[0-9]+$")
_PG_OID_RE = re.compile(r"^[0-9]+$")
_PG_REL_FILE_RE = re.compile(r"^(?:t[0-9]+_)?[0-9]+(?:_(?:fsm|vm|init))?(?:\.[0-9]+)?$")
_PG_INTERNAL_INIT_RE = re.compile(r"^pg_internal\.init(?:\.[0-9]+)?$")
_PG_TMP_FILE_RE = re.compile(r"^pgsql_tmp[0-9]+\.[0-9]+$")
_PG_HEX_FILE_RE = re.compile(r"^[0-9A-F]{4,16}$")
_PG_WAL_SEG_RE = re.compile(r"^[0-9A-F]{24}(?:\.partial)?$")
_PG_WAL_BACKUP_RE = re.compile(r"^[0-9A-F]{24}\.[0-9A-F]{8}\.backup$")
_PG_WAL_HISTORY_RE = re.compile(r"^[0-9A-F]{8}\.history$")
_PG_WAL_TMP_RE = re.compile(r"^xlogtemp\.[0-9]+$")
_PG_WAL_ARCHIVE_STATUS_RE = re.compile(
    r"^(?:[0-9A-F]{24}(?:\.partial)?|[0-9A-F]{24}\.[0-9A-F]{8}\.backup|[0-9A-F]{8}\.history)\.(?:ready|done)$"
)
_PG_WAL_SUMMARY_RE = re.compile(r"^[0-9A-F]{40}\.summary$")
_PG_STAT_FILE_RE = re.compile(r"^(?:pgstat\.stat|pgstat\.tmp|global\.stat|db_[0-9]+\.stat)$")
_PG_DYNSHMEM_FILE_RE = re.compile(r"^mmap\.[0-9]+$")
_PG_SNAPSHOT_FILE_RE = re.compile(r"^[0-9A-F]+-[0-9A-F]+-[0-9]+$")
_PG_LOGICAL_MAPPING_RE = re.compile(r"^map-[0-9A-F]+-[0-9A-F]+$")
_PG_LOGICAL_SNAPSHOT_RE = re.compile(r"^[0-9A-F]+-[0-9A-F]+\.snap$")
_PG_REPLSLOT_NAME_RE = re.compile(r"^[a-z0-9_]+$")
_PG_LOG_FILE_RE = re.compile(
    r"^postgresql-(?:"
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:_[0-9]{6})?"
    r"|[0-9]{8}(?:_[0-9]{6})?"
    r"|(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)"
    r"|[0-9]{2}"
    r")\.(?:log|csv)$"
)

_OPEN_PATH_TOKEN_RE = re.compile(
    r"[^\s\"'`:,;=\(\)\[\]\{\}<>\\\x00!?*|\u3000-\u303f\uff00-\uffef\u2018-\u201f\u2026]+"
)
_OPEN_QUOTED_SPAN_RE = re.compile(r'"([^"\r\n]+)"|\'([^\'\r\n]+)\'|`([^`\r\n]+)`')
_PAIRED_OPEN_PATH_WRAPPERS: tuple[tuple[str, str], ...] = (
    ("**", "**"),
    ("*", "*"),
    ("~~", "~~"),
    ("~", "~"),
    ("__", "__"),
    ("_", "_"),
    ("`", "`"),
    ('"', '"'),
    ("'", "'"),
)


def _expand_open_path_candidates(raw: str) -> list[str]:
    """Expand a candidate token by unwrapping only paired Markdown/quote wrappers."""
    out: list[str] = []
    seen: set[str] = set()

    def _add(val: str) -> None:
        if val and val not in seen:
            seen.add(val)
            out.append(val)

    cur = raw.strip()
    while cur:
        _add(cur)
        no_dot = cur.rstrip(".")
        _add(no_dot)
        next_cur = no_dot
        for open_tok, close_tok in _PAIRED_OPEN_PATH_WRAPPERS:
            if (
                len(next_cur) > len(open_tok) + len(close_tok)
                and next_cur.startswith(open_tok)
                and next_cur.endswith(close_tok)
            ):
                inner = next_cur[len(open_tok):-len(close_tok)].strip()
                if inner:
                    next_cur = inner
                    break
        if next_cur == cur:
            break
        cur = next_cur
    return out


def _is_allowed_pg_entry(rel_parts: tuple[str, ...], mode: int) -> bool:
    if not rel_parts or stat.S_ISLNK(mode):
        return False
    if len(rel_parts) == 1:
        name = rel_parts[0]
        if stat.S_ISDIR(mode):
            return name in _PG_DATA_TOP_DIRS
        if stat.S_ISREG(mode):
            return name in _PG_DATA_TOP_FILES or bool(_PG_SOCKET_LOCK_RE.fullmatch(name))
        if stat.S_ISSOCK(mode):
            return bool(_PG_SOCKET_RE.fullmatch(name))
        return False
    is_dir = stat.S_ISDIR(mode)
    is_reg = stat.S_ISREG(mode)
    if not (is_dir or is_reg):
        return False
    top = rel_parts[0]
    depth = len(rel_parts)
    if top == "base":
        p1 = rel_parts[1]
        if depth == 2:
            return is_dir and (bool(_PG_OID_RE.fullmatch(p1)) or p1 == "pgsql_tmp")
        if depth == 3:
            p2 = rel_parts[2]
            if not is_reg:
                return False
            if p1 == "pgsql_tmp":
                return bool(_PG_TMP_FILE_RE.fullmatch(p2))
            if _PG_OID_RE.fullmatch(p1):
                return (
                    p2 in {"PG_VERSION", "pg_filenode.map", "pg_filenode.map.tmp"}
                    or bool(_PG_INTERNAL_INIT_RE.fullmatch(p2))
                    or bool(_PG_REL_FILE_RE.fullmatch(p2))
                )
        return False
    if top == "global":
        if depth == 2 and is_reg:
            p1 = rel_parts[1]
            return (
                p1 in {"pg_control", "pg_filenode.map", "pg_filenode.map.tmp"}
                or bool(_PG_INTERNAL_INIT_RE.fullmatch(p1))
                or bool(_PG_REL_FILE_RE.fullmatch(p1))
            )
        return False
    if top in {"pg_wal", "pg_xlog"}:
        p1 = rel_parts[1]
        if depth == 2:
            if is_dir:
                return p1 in {"archive_status", "summaries"}
            return bool(
                _PG_WAL_SEG_RE.fullmatch(p1)
                or _PG_WAL_BACKUP_RE.fullmatch(p1)
                or _PG_WAL_HISTORY_RE.fullmatch(p1)
                or _PG_WAL_TMP_RE.fullmatch(p1)
            )
        if depth == 3 and is_reg:
            p2 = rel_parts[2]
            if p1 == "archive_status":
                return bool(_PG_WAL_ARCHIVE_STATUS_RE.fullmatch(p2))
            if p1 == "summaries":
                return bool(_PG_WAL_SUMMARY_RE.fullmatch(p2))
        return False
    if top in {"pg_xact", "pg_clog", "pg_subtrans", "pg_commit_ts", "pg_serial", "pg_notify", "pg_twophase"}:
        return depth == 2 and is_reg and bool(_PG_HEX_FILE_RE.fullmatch(rel_parts[1]))
    if top == "pg_multixact":
        p1 = rel_parts[1]
        if depth == 2:
            return is_dir and p1 in {"members", "offsets"}
        if depth == 3:
            return is_reg and p1 in {"members", "offsets"} and bool(_PG_HEX_FILE_RE.fullmatch(rel_parts[2]))
        return False
    if top == "pg_logical":
        p1 = rel_parts[1]
        if depth == 2:
            if is_dir:
                return p1 in {"mappings", "snapshots"}
            return p1 in {"replorigin_checkpoint", "replorigin_checkpoint.tmp"}
        if depth == 3 and is_reg:
            p2 = rel_parts[2]
            if p1 == "mappings":
                return bool(_PG_LOGICAL_MAPPING_RE.fullmatch(p2))
            if p1 == "snapshots":
                return bool(_PG_LOGICAL_SNAPSHOT_RE.fullmatch(p2))
        return False
    if top in {"pg_stat", "pg_stat_tmp"}:
        return depth == 2 and is_reg and bool(_PG_STAT_FILE_RE.fullmatch(rel_parts[1]))
    if top == "pg_dynshmem":
        return depth == 2 and is_reg and bool(_PG_DYNSHMEM_FILE_RE.fullmatch(rel_parts[1]))
    if top == "pg_snapshots":
        return depth == 2 and is_reg and bool(_PG_SNAPSHOT_FILE_RE.fullmatch(rel_parts[1]))
    if top == "pg_replslot":
        p1 = rel_parts[1]
        if depth == 2:
            return is_dir and bool(_PG_REPLSLOT_NAME_RE.fullmatch(p1))
        if depth == 3:
            return is_reg and bool(_PG_REPLSLOT_NAME_RE.fullmatch(p1)) and rel_parts[2] in {"state", "state.tmp"}
        return False
    if top in {"log", "pg_log"}:
        return depth == 2 and is_reg and bool(_PG_LOG_FILE_RE.fullmatch(rel_parts[1]))
    return False

# Owned by something else: the desktop, the login session, an agent CLI's live
# session store, or the worktree maintenance in this package.
DEFAULT_EXCLUDE: tuple[str, ...] = (
    ".*",
    "*.lock",
    "claude-[0-9]*",
    "claude-*-cwd",
    "node-compile-cache*",
    "vscode-*",
    "code-*",
    "tmux-*",
    "ssh-*",
    "systemd-private-*",
    "snap-private-tmp",
    "*-worktree-archive",
    "*-worker-worktrees",
)

DEFAULTS: dict[str, Any] = {
    "interval_seconds": 3600.0,
    "run_dirs": True,
    "run_dir_idle_hours": 6.0,
    "idle_hours": 24.0,
    "protected_idle_hours": 72.0,
    "pytest_idle_hours": 24.0,
    "pytest_keep_runs": 3,
    "max_runtime_seconds": 1800.0,
    "log_retention_days": 14.0,
    "archive_min_free_bytes": 64 * 1024 * 1024,
}

CLOSED_TASK_STATUSES: frozenset[str] = frozenset({"done"})
CLOSED_HANDOFF_STATUSES: frozenset[str] = frozenset({"done"})
CLOSED_BLOCKER_STATUSES: frozenset[str] = frozenset({"resolved", "done"})
ARCHIVE_DIR_NAME = "unsaved-git-archives"
_GIT_ENV_STRIP: tuple[str, ...] = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
)

LAUNCHER = Path(__file__).resolve().parents[2] / "bin" / "scratch-cleanup.py"


def scratch_cleanup_settings(config: dict[str, Any]) -> dict[str, Any]:
    supervisor = config.get("supervisor") if isinstance(config.get("supervisor"), dict) else {}
    raw = supervisor.get("scratch_cleanup")
    settings = dict(raw) if isinstance(raw, dict) else {}
    # Opt-in like the disk guard: a unit-test config must never sweep the
    # host's real temp directory.
    settings.setdefault("enabled", bool(raw))
    for key, value in DEFAULTS.items():
        settings.setdefault(key, value)
    settings.setdefault("root", tempfile.gettempdir())
    settings["exclude"] = [*DEFAULT_EXCLUDE, *[str(item) for item in settings.get("exclude") or []]]
    return settings


# --- per-run TMPDIR --------------------------------------------------------


def run_scratch_dir(root: str | Path, run_id: str) -> Path:
    """Short on purpose: unix socket paths below it are capped at 108 bytes."""
    digest = hashlib.sha256(str(run_id).encode("utf-8")).hexdigest()[:10]
    return Path(root) / f"{RUN_DIR_PREFIX}{digest}"


def apply_run_scratch_env(env: dict[str, str], config: dict[str, Any], run_id: str) -> Path | None:
    """Point the worker's temp variables at a directory owned by its run."""
    settings = scratch_cleanup_settings(config)
    if not settings["enabled"] or not settings["run_dirs"]:
        return None
    path = run_scratch_dir(settings["root"], run_id)
    try:
        path.mkdir(mode=0o700, exist_ok=True)
        info = path.lstat()
    except OSError:
        return None  # A worker with the shared temp directory beats no worker.
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        return None  # Someone else pre-created the name in a world-writable root.
    for key in ("TMPDIR", "TMP", "TEMP"):
        env[key] = str(path)
    return path


# --- supervisor side -------------------------------------------------------


def _report_dir(config: dict[str, Any]) -> Path:
    return config_path(config, "state_file").parent / "scratch-cleanup"


def maintain_scratch_cleanup(config: dict[str, Any], state: dict[str, Any]) -> bool:
    """Collect a finished sweep's report and start the next one when it is due.

    Never raises: housekeeping must not take down a tick.
    """
    settings = scratch_cleanup_settings(config)
    if not settings["enabled"]:
        return False
    guard = state.setdefault("disk_guard", {})
    # Kept inside disk_guard because the tick carries that record across its
    # state reload; a new top-level key would be dropped there.
    record = guard.setdefault("scratch_cleanup", {})
    try:
        changed = _collect_report(config, record)
        started = parse_iso_utc(record.get("last_started_at"))
        due = started is None or (
            datetime.now(timezone.utc) - started
        ).total_seconds() >= max(60.0, float(settings["interval_seconds"]))
        if not due:
            return changed
        record["last_started_at"] = utc_now()
        _start_sweep(config, settings)
        record.pop("last_error", None)
        return True
    except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        record["last_started_at"] = record.get("last_started_at") or utc_now()
        record["last_error"] = f"{type(exc).__name__}: {exc}"[:240]
        return True


def _collect_report(config: dict[str, Any], record: dict[str, Any]) -> bool:
    path = _report_dir(config) / "last-report.json"
    try:
        stamp = path.stat().st_mtime_ns
    except FileNotFoundError:
        return False
    if record.get("report_stamp") == stamp:
        return False
    record["report_stamp"] = stamp
    report = json.loads(path.read_text(encoding="utf-8"))
    record["last_report"] = report
    if report.get("removed") or report.get("errors"):
        write_activity_log(
            config,
            {
                "type": "scratch_cleanup",
                "message": (
                    f"Reclaimed {report.get('removed')} leftover scratch entr(ies), "
                    f"{int(report.get('bytes') or 0) / (1024 ** 3):.1f} GB"
                ),
                "removed": report.get("removed"),
                "archived": report.get("archived", 0),
                "bytes": report.get("bytes"),
                "kept": report.get("kept"),
                "errors": report.get("errors"),
                "truncated": report.get("truncated"),
            },
        )
    return True


def _sweep_lock_held(report_dir: Path) -> bool:
    lock_path = report_dir / "sweep.lock"
    try:
        with lock_path.open("a+", encoding="utf-8") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(handle, fcntl.LOCK_UN)
    except OSError:
        return False
    return False


def _start_sweep(config: dict[str, Any], settings: dict[str, Any]) -> None:
    state_file = config_path(config, "state_file")
    report_dir = _report_dir(config)
    report_dir.mkdir(parents=True, exist_ok=True)
    if _sweep_lock_held(report_dir):
        return
    env = dict(os.environ)
    for key in ("NOTIFY_SOCKET", "WATCHDOG_USEC", "WATCHDOG_PID"):
        env.pop(key, None)
    with (report_dir / "stderr.log").open("w", encoding="utf-8") as stderr:
        # The tick's reap_finished_children collects the exit status.
        subprocess.Popen(
            [
                sys.executable,
                str(LAUNCHER),
                "--settings", json.dumps(settings),
                "--repo-root", str(canonical_workspace_root(config)),
                "--state-file", str(state_file),
                "--status-file", str(config_path(config, "status_file")),
                "--report-dir", str(report_dir),
                "--apply",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stderr,
            env=env,
            start_new_session=True,
        )


# --- sweep (child process) -------------------------------------------------


def partition_status_documents(status_text: str) -> tuple[list[str], list[str]]:
    """Split board status JSON into (open_documents, other_documents).

    References from open tasks, open handoffs (not done and not tied to a done
    task) and open blockers never expire; references from closed items and
    other top-level metadata keep the normal protected_idle_hours window.
    """
    data = json.loads(status_text)
    if not isinstance(data, dict):
        raise ValueError("status file root must be a JSON object")
    open_docs: list[str] = []
    other_docs: list[str] = []
    done_task_ids: set[str] = set()

    tasks = data.get("tasks")
    if isinstance(tasks, list):
        for task in tasks:
            serialized = json.dumps(task, ensure_ascii=False)
            if (
                isinstance(task, dict)
                and str(task.get("status") or "").strip().lower() in CLOSED_TASK_STATUSES
            ):
                other_docs.append(serialized)
                task_id = task.get("id")
                if task_id is not None:
                    done_task_ids.add(str(task_id))
            else:
                open_docs.append(serialized)
    elif tasks is not None:
        open_docs.append(json.dumps(tasks, ensure_ascii=False))

    handoffs = data.get("handoffs")
    if isinstance(handoffs, list):
        for handoff in handoffs:
            serialized = json.dumps(handoff, ensure_ascii=False)
            if isinstance(handoff, dict):
                status = str(handoff.get("status") or "").strip().lower()
                task_id = handoff.get("task_id")
                if status in CLOSED_HANDOFF_STATUSES or (
                    task_id is not None and str(task_id) in done_task_ids
                ):
                    other_docs.append(serialized)
                else:
                    open_docs.append(serialized)
            else:
                open_docs.append(serialized)
    elif handoffs is not None:
        open_docs.append(json.dumps(handoffs, ensure_ascii=False))

    blockers = data.get("blockers")
    if isinstance(blockers, list):
        for blocker in blockers:
            serialized = json.dumps(blocker, ensure_ascii=False)
            if (
                isinstance(blocker, dict)
                and str(blocker.get("status") or "").strip().lower() in CLOSED_BLOCKER_STATUSES
            ):
                other_docs.append(serialized)
            else:
                open_docs.append(serialized)
    elif blockers is not None:
        open_docs.append(json.dumps(blockers, ensure_ascii=False))

    rest = {k: v for k, v in data.items() if k not in {"tasks", "handoffs", "blockers"}}
    if rest:
        other_docs.append(json.dumps(rest, ensure_ascii=False))
    return open_docs, other_docs


def _clean_git_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in _GIT_ENV_STRIP}


def _run_git(checkout: Path, *args: str, timeout: float = 120.0) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "--no-optional-locks", "-c", "core.quotepath=false", "-C", str(checkout), *args],
        capture_output=True,
        check=False,
        timeout=timeout,
        env=_clean_git_env(),
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _hash_path_tree(root: Path, rel_posix: str) -> list[Any]:
    target = root / rel_posix
    if not os.path.lexists(target):
        return [["missing", rel_posix]]
    info = target.lstat()
    if stat.S_ISLNK(info.st_mode):
        return [["symlink", rel_posix, os.readlink(target)]]
    if stat.S_ISREG(info.st_mode):
        return [["file", rel_posix, _sha256_file(target), info.st_mode & 0o777]]
    if not stat.S_ISDIR(info.st_mode):
        return [["other", rel_posix, stat.S_IFMT(info.st_mode)]]
    records: list[Any] = [["dir", rel_posix]]
    with os.scandir(target) as it:
        children = sorted(it, key=lambda entry: entry.name)
    for child in children:
        child_rel = f"{rel_posix.rstrip('/')}/{child.name}" if rel_posix else child.name
        records.extend(_hash_path_tree(root, child_rel))
    return records


def _untracked_manifest(checkout: Path) -> list[Any]:
    res = _run_git(checkout, "ls-files", "--others", "--exclude-standard", "-z")
    if res.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {res.stderr.decode('utf-8', 'replace').strip()[:160]}")
    raw_items = [os.fsdecode(part) for part in res.stdout.split(b"\x00") if part]
    manifest: list[Any] = []
    for rel in sorted(raw_items):
        manifest.extend(_hash_path_tree(checkout, rel))
    return manifest


def _git_snapshot(checkout: Path, *, expected_root: Path | None = None) -> dict[str, Any]:
    git_dir_res = _run_git(checkout, "rev-parse", "--absolute-git-dir")
    if git_dir_res.returncode != 0:
        raise RuntimeError(
            f"cannot resolve git dir: {git_dir_res.stderr.decode('utf-8', 'replace').strip()[:160]}"
        )
    git_dir = Path(os.fsdecode(git_dir_res.stdout.rstrip(b"\n"))).resolve(strict=False)
    if expected_root is not None:
        resolved_root = expected_root.resolve(strict=False)
        if git_dir != resolved_root and resolved_root not in git_dir.parents:
            raise RuntimeError(f"restored git dir escapes verification root: {git_dir}")
    if (git_dir / "objects" / "info" / "alternates").exists():
        raise RuntimeError("repository uses git alternates")

    head_res = _run_git(checkout, "rev-parse", "--verify", "--quiet", "HEAD")
    head = head_res.stdout.decode("utf-8", "replace").strip() if head_res.returncode == 0 else None
    sym_res = _run_git(checkout, "symbolic-ref", "--quiet", "HEAD")
    symbolic_head = sym_res.stdout.decode("utf-8", "replace").strip() if sym_res.returncode == 0 else None
    if head is None and symbolic_head is None:
        raise RuntimeError("unreadable or corrupt HEAD")

    refs_res = _run_git(checkout, "for-each-ref", "--format=%(refname) %(objectname)")
    if refs_res.returncode != 0:
        raise RuntimeError(
            f"git for-each-ref failed: {refs_res.stderr.decode('utf-8', 'replace').strip()[:160]}"
        )
    refs = sorted(line for line in refs_res.stdout.decode("utf-8", "replace").splitlines() if line)

    local_args = ("rev-list", "HEAD", "--branches", "--not", "--remotes") if head else (
        "rev-list", "--branches", "--not", "--remotes"
    )
    local_res = _run_git(checkout, *local_args)
    if local_res.returncode != 0:
        raise RuntimeError(
            f"git rev-list failed: {local_res.stderr.decode('utf-8', 'replace').strip()[:160]}"
        )
    local_commits = [line.strip() for line in local_res.stdout.decode("utf-8", "replace").splitlines() if line.strip()]

    stash_res = _run_git(checkout, "stash", "list", "--format=%gd:%H:%P")
    if stash_res.returncode != 0:
        raise RuntimeError(
            f"git stash list failed: {stash_res.stderr.decode('utf-8', 'replace').strip()[:160]}"
        )
    stashes = [line.strip() for line in stash_res.stdout.decode("utf-8", "replace").splitlines() if line.strip()]

    commits_to_verify: list[str] = []
    if head is not None:
        commits_to_verify.append(head)
    commits_to_verify.extend(local_commits)
    for line in stashes:
        parts = line.split(":", 2)
        if len(parts) != 3 or not parts[1]:
            raise RuntimeError(f"malformed stash entry: {line[:120]}")
        stash_ref, stash_sha, parents = parts
        commits_to_verify.append(stash_sha)
        tree_res = _run_git(checkout, "rev-parse", "--verify", f"{stash_ref}^{{tree}}")
        if tree_res.returncode != 0:
            raise RuntimeError(f"missing stash tree for {stash_ref}")
        parent_shas = [p for p in parents.split() if p]
        if len(parent_shas) >= 3:
            untracked_tree_res = _run_git(checkout, "rev-parse", "--verify", f"{parent_shas[2]}^{{tree}}")
            if untracked_tree_res.returncode != 0:
                raise RuntimeError(f"missing untracked stash tree for {stash_ref}")

    for sha in dict.fromkeys(commits_to_verify):
        cat_res = _run_git(checkout, "cat-file", "-t", sha)
        if cat_res.returncode != 0 or cat_res.stdout.decode("utf-8", "replace").strip() != "commit":
            raise RuntimeError(f"missing or invalid commit object {sha}")

    staged_res = _run_git(checkout, "diff", "--cached", "--no-ext-diff", "--binary", "--full-index")
    if staged_res.returncode != 0:
        raise RuntimeError(
            f"git diff --cached failed: {staged_res.stderr.decode('utf-8', 'replace').strip()[:160]}"
        )
    unstaged_res = _run_git(checkout, "diff", "--no-ext-diff", "--binary", "--full-index")
    if unstaged_res.returncode != 0:
        raise RuntimeError(
            f"git diff failed: {unstaged_res.stderr.decode('utf-8', 'replace').strip()[:160]}"
        )
    status_res = _run_git(checkout, "status", "--porcelain=v1", "-z", "-uall")
    if status_res.returncode != 0:
        raise RuntimeError(
            f"git status failed: {status_res.stderr.decode('utf-8', 'replace').strip()[:160]}"
        )

    return {
        "head": head,
        "symbolic_head": symbolic_head,
        "refs": refs,
        "local_commits": local_commits,
        "stashes": stashes,
        "staged_diff_sha256": hashlib.sha256(staged_res.stdout).hexdigest(),
        "unstaged_diff_sha256": hashlib.sha256(unstaged_res.stdout).hexdigest(),
        "status_sha256": hashlib.sha256(status_res.stdout).hexdigest(),
        "untracked_manifest": _untracked_manifest(checkout),
    }


def _estimate_tree_bytes(roots: Iterable[Path]) -> int:
    total = 0
    for root in roots:
        stack = [root]
        while stack:
            current = stack.pop()
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode):
                continue
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
                continue
            if not stat.S_ISDIR(info.st_mode):
                continue
            with os.scandir(current) as it:
                for child in it:
                    cinfo = child.stat(follow_symlinks=False)
                    if stat.S_ISLNK(cinfo.st_mode):
                        continue
                    if stat.S_ISREG(cinfo.st_mode):
                        total += cinfo.st_size
                    elif stat.S_ISDIR(cinfo.st_mode):
                        stack.append(Path(child.path))
    return total


def _write_repo_tarball(checkout: Path, archive_path: Path) -> str:
    base_dev = checkout.lstat().st_dev
    entries: list[tuple[Path, str]] = []
    stack = [checkout]
    while stack:
        current = stack.pop()
        with os.scandir(current) as it:
            children = sorted(it, key=lambda item: item.name)
        for child in children:
            cpath = Path(child.path)
            cinfo = child.stat(follow_symlinks=False)
            if cinfo.st_dev != base_dev:
                raise RuntimeError(f"entry crosses mount boundary: {cpath}")
            if not (stat.S_ISDIR(cinfo.st_mode) or stat.S_ISREG(cinfo.st_mode) or stat.S_ISLNK(cinfo.st_mode)):
                raise RuntimeError(f"unsupported special file: {cpath}")
            rel = PurePosixPath(*cpath.relative_to(checkout).parts).as_posix()
            entries.append((cpath, rel))
            if stat.S_ISDIR(cinfo.st_mode):
                stack.append(cpath)
    entries.sort(key=lambda item: item[1])
    with tarfile.open(archive_path, mode="w:gz") as tar:
        for entry_path, rel_posix in entries:
            tar.add(entry_path, arcname=rel_posix, recursive=False)
    return _sha256_file(archive_path)


def _safe_rel_posix(raw: str) -> PurePosixPath:
    if raw == ".":
        return PurePosixPath(".")
    parsed = PurePosixPath(raw)
    if not raw or parsed.is_absolute() or ".." in parsed.parts:
        raise RuntimeError(f"unsafe relative path in archive manifest: {raw!r}")
    return parsed


def _validate_tar_members(members: list[tarfile.TarInfo]) -> None:
    symlink_paths: set[PurePosixPath] = set()
    for member in members:
        raw_name = member.name
        if raw_name in ("", "."):
            raise RuntimeError(f"unsafe archive member name: {raw_name!r}")
        parsed = PurePosixPath(raw_name)
        if parsed.is_absolute() or ".." in parsed.parts:
            raise RuntimeError(f"unsafe archive member path: {raw_name!r}")
        if not (member.isdir() or member.isreg() or member.issym() or member.islnk()):
            raise RuntimeError(f"unsupported archive member type: {raw_name!r}")
        if member.islnk():
            link_parsed = PurePosixPath(member.linkname)
            if not member.linkname or link_parsed.is_absolute() or ".." in link_parsed.parts:
                raise RuntimeError(f"unsafe hardlink target in archive: {member.linkname!r}")
        if member.issym():
            symlink_paths.add(parsed)
    for member in members:
        parsed = PurePosixPath(member.name)
        for parent in parsed.parents:
            if parent in symlink_paths:
                raise RuntimeError(f"archive member traverses symlink parent: {member.name!r}")


def restore_git_archive(archive_dir: Path, destination: Path) -> list[Path]:
    """Restore an archive produced by Sweep into `destination` and return unsaved repo paths."""
    manifest = json.loads((archive_dir / "manifest.json").read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or not isinstance(manifest.get("archives"), list):
        raise RuntimeError("invalid archive manifest")
    destination.mkdir(parents=True, exist_ok=True)
    for item in manifest["archives"]:
        if not isinstance(item, dict):
            raise RuntimeError("invalid archive entry in manifest")
        rel_path = _safe_rel_posix(str(item["relative_path"]))
        archive_file = str(item["archive_file"])
        if PurePosixPath(archive_file).name != archive_file or not archive_file:
            raise RuntimeError(f"unsafe archive filename: {archive_file!r}")
        tarball = archive_dir / archive_file
        if not tarball.is_file():
            raise RuntimeError(f"missing archive tarball: {archive_file}")
        expected_sha = str(item["archive_sha256"])
        actual_sha = _sha256_file(tarball)
        if actual_sha != expected_sha:
            raise RuntimeError(f"archive sha256 mismatch for {archive_file}")
        target_dir = destination if rel_path == PurePosixPath(".") else destination / Path(*rel_path.parts)
        target_dir.mkdir(parents=True, exist_ok=True)
        with tarfile.open(tarball, mode="r:gz") as tar:
            members = tar.getmembers()
            _validate_tar_members(members)
            tar.extractall(path=target_dir, members=members, filter=tarfile.fully_trusted_filter)
    restored: list[Path] = []
    for repo_meta in manifest.get("unsaved_repos") or []:
        rel = _safe_rel_posix(str(repo_meta["relative_path"]))
        restored.append(destination if rel == PurePosixPath(".") else destination / Path(*rel.parts))
    return restored


def _unsafe_root(root: Path, protected: Iterable[Path]) -> str | None:
    """The sweep deletes top-level entries, so the root must be a temp directory."""
    if not root.is_absolute() or root == Path(root.anchor) or not root.is_dir():
        return f"scratch root is not a usable directory: {root}"
    for path in protected:
        resolved = path.resolve(strict=False)
        if resolved == root or root in resolved.parents or resolved in root.parents:
            return f"scratch root {root} overlaps {resolved}"
    return None


class Sweep:
    def __init__(
        self,
        settings: dict[str, Any],
        *,
        repo_root: Path,
        state: dict[str, Any],
        documents: Iterable[str] = (),
        open_documents: Iterable[str] = (),
        apply: bool = False,
        proc: Path = Path("/proc"),
        log_dir: Path | None = None,
        report_dir: Path | None = None,
        state_file: Path | None = None,
        status_file: Path | None = None,
        _proc_entry_provider: Callable[[Path], Iterable[Path]] | None = None,
    ) -> None:
        self.settings = settings
        self.root = Path(settings["root"]).resolve()
        raw_root_norm = posixpath.normpath(str(settings["root"]))
        aliases: list[str] = []
        for candidate in (str(self.root), raw_root_norm):
            if candidate.startswith("/") and candidate != "/" and candidate not in aliases:
                aliases.append(candidate)
        self._root_aliases: tuple[str, ...] = tuple(aliases)
        self._open_doc_paths_cache: dict[str, frozenset[PurePosixPath]] = {}
        self.repo_root = repo_root
        self.apply = apply
        self.proc = proc
        self._proc_entry_provider = _proc_entry_provider
        self.log_dir = log_dir
        self.report_dir = report_dir if report_dir is not None else log_dir
        self._state = state
        self._state_file: Path | None = state_file
        self._status_file: Path | None = status_file
        if self._state_file is None or self._status_file is None:
            cli_state, cli_status = self._cli_file_paths()
            if self._state_file is None:
                self._state_file = cli_state
            if self._status_file is None:
                self._status_file = cli_status
        if self._state_file is None:
            self._state_file = self._discover_state_file()
        if self._status_file is None:
            self._status_file = self._discover_status_file()
        self._logged_count = 0
        self._logged_failure_count = 0
        self._mounts: tuple[Path, ...] | None = None
        self.uid = os.getuid()
        self.deadline = time.monotonic() + float(settings["max_runtime_seconds"])
        self._raw_name = re.compile(
            re.escape(str(self.root)) + r"/([^/\s\"'`:,;\\\x00]+)"
        )
        self._name = re.compile(
            re.escape(str(self.root))
            + r"/([^/\s\"'`:,;(\[\{<)\]}>\\\x00*|\u3000-\u303f\uff00-\uffef\u2018-\u201f\u2026]+)"
        )
        self._run_name = re.compile(re.escape(str(self.root)) + r"/(pytest-of-[^/\s]+/pytest-\d+)")
        self._initial_open_documents: tuple[str, ...] = tuple(open_documents)
        self._open_documents_source: list[str] | None = (
            open_documents if isinstance(open_documents, list) else None
        )
        self._open_documents: tuple[str, ...] = self._initial_open_documents
        self.open_mentioned = {
            name
            for text in self._open_documents
            for name in (*self._extract_names(text), *self._run_name.findall(text))
        }
        self.mentioned = {
            name
            for text in documents
            for name in (*self._extract_names(text), *self._run_name.findall(text))
        }
        self.active_runs = self._active_runs_from_state(state)
        self._active_run_recheck_ctx: dict[str, Any] | None = None
        self._busy: tuple[float, set[str], bool, tuple[dict[str, Any], ...]] = (
            float("-inf"),
            set(),
            False,
            (),
        )
        self._busy_unreadable = False
        self._trusts_ssh_session = False
        self._unreadable_procs: tuple[dict[str, Any], ...] = ()
        self.entries: list[dict[str, Any]] = []
        self.kept: dict[str, int] = {}
        self.errors: list[str] = []
        self.archive_failures: list[dict[str, Any]] = []
        self.removed = 0
        self.archived = 0
        self.bytes = 0
        self.truncated = False

    @staticmethod
    def _cli_file_paths() -> tuple[Path | None, Path | None]:
        try:
            argv0 = Path(sys.argv[0]).resolve(strict=False)
        except (IndexError, OSError, ValueError):
            return None, None
        if argv0 != LAUNCHER.resolve(strict=False):
            return None, None
        state_file: Path | None = None
        status_file: Path | None = None
        cfg_file: Path | None = None
        args = sys.argv[1:]
        idx = 0
        while idx < len(args):
            arg = args[idx]
            value: str | None = None
            flag: str | None = None
            for candidate in ("--state-file", "--status-file", "--config"):
                if arg == candidate and idx + 1 < len(args):
                    flag = candidate
                    value = args[idx + 1]
                    idx += 1
                    break
                if arg.startswith(f"{candidate}="):
                    flag = candidate
                    value = arg.partition("=")[2]
                    break
            if flag == "--state-file" and value:
                state_file = Path(value)
            elif flag == "--status-file" and value:
                status_file = Path(value)
            elif flag == "--config" and value:
                cfg_file = Path(value)
            idx += 1
        if cfg_file is not None and (state_file is None or status_file is None):
            try:
                from common import load_config

                cfg = load_config(cfg_file)
                if state_file is None:
                    state_file = config_path(cfg, "state_file")
                if status_file is None:
                    status_file = config_path(cfg, "status_file")
            except (KeyError, OSError, TypeError, ValueError):
                pass
        return state_file, status_file

    def _discover_state_file(self) -> Path | None:
        candidates: list[Path] = []
        if self.report_dir is not None:
            candidates.append(self.report_dir.parent / "state.json")
        candidates.append(self.repo_root / ".orchestrator" / "state.json")
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        return None

    def _discover_status_file(self) -> Path | None:
        candidate = self.repo_root / "ai-status.json"
        if candidate.is_file():
            return candidate
        return None

    def _active_runs_from_state(self, state_obj: Any) -> set[str]:
        if not isinstance(state_obj, dict):
            raise ValueError("state root must be a JSON object")
        return {
            run_scratch_dir(self.root, run_id).name
            for run_id, worker in (state_obj.get("workers") or {}).items()
            if isinstance(worker, dict)
            and str(worker.get("status") or "").strip().lower() in ACTIVE_WORKER_STATUSES
        }

    def _refresh_protection(self) -> None:
        fresh_active: set[str] = set()
        if isinstance(self._state, dict):
            fresh_active |= self._active_runs_from_state(self._state)
        state_file = self._state_file if self._state_file is not None else self._discover_state_file()
        if state_file is not None:
            parsed_state = json.loads(state_file.read_text(encoding="utf-8"))
            if not isinstance(parsed_state, dict):
                raise ValueError("state file root must be a JSON object")
            fresh_active |= self._active_runs_from_state(parsed_state)

        fresh_open_docs: list[str] = list(self._initial_open_documents)
        if self._open_documents_source is not None:
            fresh_open_docs.extend(self._open_documents_source)
        status_file = self._status_file if self._status_file is not None else self._discover_status_file()
        if status_file is not None:
            open_docs, _ = partition_status_documents(status_file.read_text(encoding="utf-8"))
            fresh_open_docs.extend(open_docs)

        self.active_runs |= fresh_active
        self._open_documents = tuple(dict.fromkeys((*self._open_documents, *fresh_open_docs)))
        for text in fresh_open_docs:
            self.open_mentioned.update(self._extract_names(text))
            self.open_mentioned.update(self._run_name.findall(text))

    def _extract_names(self, text: str) -> set[str]:
        found: set[str] = set()
        for pattern in (self._raw_name, self._name):
            for token in pattern.findall(text):
                found.add(token)
                trimmed = token.rstrip(".")
                if trimmed:
                    found.add(trimmed)
        return found

    @staticmethod
    def _unescape_mount_path(raw: str) -> str:
        return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), raw)

    def _read_mounts(self, *, strict: bool = False) -> tuple[Path, ...]:
        mountinfo = self.proc / "self" / "mountinfo"
        try:
            text = mountinfo.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            if strict and self.proc == Path("/proc"):
                raise
            return ()
        except OSError:
            if strict:
                raise
            return ()
        prefix = f"{self.root}/"
        mounts: list[Path] = []
        for line in text.splitlines():
            parts = line.split()
            if len(parts) < 5:
                continue
            target = self._unescape_mount_path(parts[4])
            if target.startswith(prefix):
                mounts.append(Path(target))
        return tuple(mounts)

    def _is_mountpoint(self, path: Path) -> bool:
        if self._mounts is None:
            self._mounts = self._read_mounts()
        return path in self._mounts

    def _holds_mount(self, path: Path) -> bool:
        if self._mounts is None:
            self._mounts = self._read_mounts()
        return any(mp == path or path in mp.parents for mp in self._mounts)

    # -- evidence that something still needs an entry

    @staticmethod
    def _parse_proc_status(process: Path) -> dict[str, str] | None:
        try:
            text = (process / "status").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        parsed: dict[str, str] = {}
        for line in text.splitlines():
            key, sep, value = line.partition(":")
            if sep:
                parsed[key.strip()] = value.strip()
        return parsed

    @staticmethod
    def _proc_status_uids(status: dict[str, str] | None) -> tuple[int, ...]:
        if not status:
            return ()
        raw = status.get("Uid", "")
        uids: list[int] = []
        for token in raw.split():
            try:
                uids.append(int(token))
            except ValueError:
                return ()
        return tuple(uids)

    @staticmethod
    def _proc_is_dead_state(status: dict[str, str] | None) -> bool:
        if not status:
            return False
        state = status.get("State", "")
        return state.startswith(("Z", "X"))

    @staticmethod
    def _proc_is_live_state(status: dict[str, str] | None) -> bool:
        """Known to be running, sleeping or stopped. Not the negation of dead: it may be neither."""
        return (status or {}).get("State", "")[:1] in {"R", "S", "D", "T", "t"}

    @staticmethod
    def _proc_systemd_cgroup_path(process: Path) -> str | None:
        try:
            text = (process / "cgroup").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        for line in text.splitlines():
            parts = line.strip().split(":", 2)
            if len(parts) != 3:
                continue
            hierarchy_id, controllers, cgroup_path = parts
            if (hierarchy_id == "0" and controllers == "") or controllers == "name=systemd":
                return cgroup_path
        return None

    def _is_verified_systemd_user_manager(self, ppid: int) -> bool:
        if ppid <= 1:
            return False
        parent = self.proc / str(ppid)
        try:
            if parent.lstat().st_uid != self.uid:
                return False
            parent_status = self._parse_proc_status(parent)
            if not parent_status or parent_status.get("PPid") != "1":
                return False
            parent_uids = self._proc_status_uids(parent_status)
            if not parent_uids or not all(uid == self.uid for uid in parent_uids):
                return False
            raw_cmd = (parent / "cmdline").read_bytes()
        except OSError:
            return False
        argv = [part for part in raw_cmd.decode("utf-8", "replace").split("\x00") if part]
        return (
            len(argv) >= 2
            and argv[0] in {"/usr/lib/systemd/systemd", "/lib/systemd/systemd"}
            and "--user" in argv[1:]
        )

    def _is_verified_non_dumpable_session_daemon(
        self,
        process: Path,
        status: dict[str, str] | None,
        cmdline_bytes: bytes | None,
    ) -> bool:
        if not status or not cmdline_bytes:
            return False
        cmdline_text = cmdline_bytes.decode("utf-8", "replace")
        if RUN_DIR_PREFIX in cmdline_text or any(
            alias in cmdline_text for alias in self._root_aliases
        ):
            return False
        argv = [part for part in cmdline_text.split("\x00") if part]
        if not argv:
            return False
        uids = self._proc_status_uids(status)
        if not uids or not all(uid == self.uid for uid in uids):
            return False
        try:
            ppid = int(status.get("PPid", "0"))
        except ValueError:
            return False
        if not self._is_verified_systemd_user_manager(ppid):
            return False
        cgroup_path = self._proc_systemd_cgroup_path(process)
        user_service_marker = f"/user@{self.uid}.service/"
        if not cgroup_path or user_service_marker not in cgroup_path:
            return False
        comm = status.get("Name", "")
        if (
            comm == "(sd-pam)"
            and argv == ["(sd-pam)"]
            and cgroup_path.endswith(f"{user_service_marker}init.scope")
        ):
            return True
        if (
            comm == "gpg-agent"
            and argv[0]
            in {"/usr/bin/gpg-agent", "/usr/lib/gnupg/gpg-agent", "/usr/libexec/gpg-agent"}
            and cgroup_path.endswith("/gpg-agent.service")
        ):
            return True
        if (
            comm in {"ssh-agent", "gcr-ssh-agent"}
            and argv[0]
            in {
                "/usr/bin/ssh-agent",
                "/usr/libexec/gcr-ssh-agent",
                "/usr/lib/gcr-ssh-agent",
                "/usr/lib/openssh/ssh-agent",
            }
            and cgroup_path.endswith(("/ssh-agent.service", "/gcr-ssh-agent.service"))
        ):
            return True
        if (
            comm in {"gnome-keyring-d", "gnome-keyring-daemon"}
            and argv[0] == "/usr/bin/gnome-keyring-daemon"
            and cgroup_path.endswith("/gnome-keyring-daemon.service")
        ):
            return True
        if (
            comm in {"keyboxd", "dirmngr"}
            and argv[0]
            in {"/usr/lib/gnupg/keyboxd", "/usr/bin/dirmngr", "/usr/lib/gnupg/dirmngr"}
            and cgroup_path.endswith(("/keyboxd.service", "/dirmngr.service"))
        ):
            return True
        return False

    def _is_live_root_process(self, process: Path, status: dict[str, str] | None) -> bool:
        """Alive and owned by root in every uid, which no unprivileged process can arrange."""
        try:
            owner = process.lstat().st_uid
        except OSError:
            return False
        uids = self._proc_status_uids(status)
        return (
            owner == 0
            and len(uids) == 4
            and all(uid == 0 for uid in uids)
            and self._proc_is_live_state(status)
        )

    def _is_ssh_session_title(self, name: str, cmdline_bytes: bytes | None) -> bool:
        title = (cmdline_bytes or b"").decode("utf-8", "replace")
        return (
            title.startswith(f"{name}: ")
            and RUN_DIR_PREFIX not in title
            and not any(alias in title for alias in self._root_aliases)
        )

    def _is_verified_ssh_session(
        self,
        process: Path,
        status: dict[str, str] | None,
        cmdline_bytes: bytes | None,
    ) -> bool:
        """The unprivileged half of a login that the system SSH service forked.

        One is open whenever anybody is connected, and none can be read, so
        without this a single login stops every sweep.

        Its own name and title prove nothing: any process can set those. What
        decides is the parent. Only root's `sshd [priv]` can have this child, and
        only root's listener in ssh.service can have forked that parent. An orphan
        is adopted by init or `systemd --user`, never by sshd. Whatever runs in
        the login, internal-sftp included, is a child of this process, so it does
        not match and is still inspected or fails closed.

        Read child first: a process keeps its parent until that parent exits, so
        an ancestor seen alive afterwards is still the one the child named. One
        seen dead vouches for nothing. The title may change while the login is
        open, so both the scanned one in `cmdline_bytes` and the current one
        have to pass.

        A session holds sockets, pipes and /dev/null. Sockets it binds under the
        root, such as a forwarded agent, are kept by `_bound_socket_names` and
        `_holds_socket`.
        """
        if not status or not self._proc_is_live_state(status):
            return False
        name = status.get("Name", "")
        if name not in SSHD_NAMES or not self._is_ssh_session_title(name, cmdline_bytes):
            return False
        uids = self._proc_status_uids(status)
        if len(uids) != 4 or not all(uid == self.uid for uid in uids):
            return False
        session = re.fullmatch(
            rf"/user\.slice/user-{self.uid}\.slice/session-[0-9a-z]+\.scope",
            self._proc_systemd_cgroup_path(process) or "",
        )
        if session is None:
            return False
        parent = self.proc / status.get("PPid", "0")
        parent_status = self._parse_proc_status(parent)
        if (
            not self._is_live_root_process(parent, parent_status)
            or (parent_status or {}).get("Name") not in SSHD_NAMES
            or self._proc_systemd_cgroup_path(parent) != session.group(0)
        ):
            return False
        listener = self.proc / (parent_status or {}).get("PPid", "0")
        listener_status = self._parse_proc_status(listener)
        if not (
            self._is_live_root_process(listener, listener_status)
            and (listener_status or {}).get("Name") == "sshd"
            and (listener_status or {}).get("PPid") == "1"
            and self._proc_systemd_cgroup_path(listener) in SSH_SERVICE_CGROUPS
        ):
            return False
        try:
            return self._is_ssh_session_title(name, (process / "cmdline").read_bytes())
        except OSError:
            return False

    def _bound_socket_names(self) -> set[str]:
        """Entries and pytest runs in which the kernel lists a bound unix socket."""
        names: set[str] = set()
        text = (self.proc / "net" / "unix").read_text(encoding="utf-8", errors="surrogateescape")
        header, *lines = text.split("\n")
        if header.split() != UNIX_SOCKET_COLUMNS:
            # Even with no socket bound the kernel prints the header.
            raise OSError(errno.ENODATA, "no unix socket table")
        for line in lines:
            path = line.split(maxsplit=7)[7:]
            if path and path[0].startswith("/"):
                rel = self._normalize_scratch_rel_path(path[0])
                if rel is not None:
                    names.update(("/".join(rel.parts[:1]), "/".join(rel.parts[:2])))
        return names

    @staticmethod
    def _holds_socket(path: Path) -> bool:
        """Whether a socket file, live or stale, lies anywhere below `path`.

        The kernel lists a socket under the path it was bound with, which may be
        relative, lead through a symlink or predate a rename. It gives nothing to
        match such a path to a file, so while a login is taken on trust any
        socket file counts.
        """
        pending = [path] if stat.S_ISDIR(path.lstat().st_mode) else []
        while pending:
            try:
                children = list(os.scandir(pending.pop()))
            except FileNotFoundError:
                continue
            for child in children:
                try:
                    mode = child.stat(follow_symlinks=False).st_mode
                except FileNotFoundError:
                    continue
                if stat.S_ISSOCK(mode):
                    return True
                if stat.S_ISDIR(mode):
                    pending.append(Path(child.path))
        return False

    def _may_be_own_process(self, owner: int, status: dict[str, str] | None) -> bool:
        """False only for a process known to be another user's; without uids it may be ours."""
        uids = self._proc_status_uids(status)
        return owner == self.uid or not uids or self.uid in uids

    def _judge_proc_entry_error(
        self,
        process: Path,
        exc: OSError,
        status: dict[str, str] | None,
        cmdline_bytes: bytes | None,
    ) -> str:
        """What a refused read means: "gone", "daemon", "ssh_session" or "unknown".

        `status` and `cmdline_bytes` are what the caller read first. They alone
        never excuse a login: its current status and title have to pass as well.
        """
        if isinstance(exc, (FileNotFoundError, ProcessLookupError)) or getattr(
            exc, "errno", None
        ) in (errno.ENOENT, errno.ESRCH):
            return "gone"
        if not process.exists():
            return "gone"
        fresh_status = self._parse_proc_status(process)
        if self._proc_is_dead_state(fresh_status):
            return "gone"
        if self._is_verified_non_dumpable_session_daemon(process, fresh_status, cmdline_bytes):
            return "daemon"
        if (
            status
            and fresh_status
            and all(status.get(key) == fresh_status.get(key) for key in ("Name", "PPid", "Uid"))
            and self._is_verified_ssh_session(process, fresh_status, cmdline_bytes)
        ):
            return "ssh_session"
        return "unknown" if process.exists() else "gone"

    def _proc_entry_error_is_unknown(
        self,
        process: Path,
        exc: OSError,
        status: dict[str, str] | None,
        cmdline_bytes: bytes | None,
    ) -> bool:
        return self._judge_proc_entry_error(process, exc, status, cmdline_bytes) == "unknown"

    def _is_busy_or_unknown(self, name: str, *, refresh: bool = False) -> bool:
        names = self.busy(refresh=refresh)
        if self._busy_unreadable or name in names:
            return True
        # Walks the tree, so only for the check that directly precedes a removal.
        return refresh and self._trusts_ssh_session and self._holds_socket(self.root / name)

    @staticmethod
    def _parse_proc_maps_paths(maps_text: str) -> list[str]:
        paths: list[str] = []
        for line in maps_text.splitlines():
            parts = line.rstrip("\r\n").split(None, 5)
            if len(parts) < 6:
                continue
            pathname = parts[5]
            if not pathname.startswith("/"):
                continue
            paths.append(pathname.removesuffix(" (deleted)"))
        return paths

    def _normalize_scratch_rel_path(self, raw_path: str) -> PurePosixPath | None:
        if not raw_path or "\x00" in raw_path:
            return None
        if raw_path.startswith("/"):
            collapsed = re.sub(r"^/+", "/", raw_path)
            norm = posixpath.normpath(collapsed)
            for alias in self._root_aliases:
                prefix = f"{alias}/"
                if norm.startswith(prefix):
                    rel = norm[len(prefix):]
                    if rel and rel not in (".", "..") and not rel.startswith("../"):
                        return PurePosixPath(rel)
            return None
        norm = posixpath.normpath(raw_path)
        if not norm or norm in (".", "..") or norm.startswith("../") or norm.startswith("/"):
            return None
        return PurePosixPath(norm)

    def _extract_open_mentioned_paths(self, text: str) -> frozenset[PurePosixPath]:
        cached = self._open_doc_paths_cache.get(text)
        if cached is not None:
            return cached
        if RUN_DIR_PREFIX not in text:
            empty: frozenset[PurePosixPath] = frozenset()
            self._open_doc_paths_cache[text] = empty
            return empty
        chunks: list[str] = []
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError):
            chunks.append(text)
        else:
            stack: list[Any] = [parsed]
            while stack:
                item = stack.pop()
                if isinstance(item, str):
                    chunks.append(item)
                elif isinstance(item, dict):
                    stack.extend(item.keys())
                    stack.extend(item.values())
                elif isinstance(item, list):
                    stack.extend(item)
        ws_aliases = [alias for alias in self._root_aliases if any(ch.isspace() for ch in alias)]
        found: set[PurePosixPath] = set()
        for chunk in chunks:
            if RUN_DIR_PREFIX not in chunk:
                continue
            candidates: list[str] = []
            stripped = chunk.strip()
            if stripped:
                candidates.extend(_expand_open_path_candidates(stripped))
            for match in _OPEN_QUOTED_SPAN_RE.finditer(chunk):
                span = match.group(1) or match.group(2) or match.group(3)
                if span:
                    candidates.extend(_expand_open_path_candidates(span))
            for match in _OPEN_PATH_TOKEN_RE.finditer(chunk):
                candidates.extend(_expand_open_path_candidates(match.group(0)))
            for alias in ws_aliases:
                needle = f"{alias}/"
                if needle not in chunk:
                    continue
                for match in re.finditer(
                    re.escape(needle)
                    + r"[^\r\n\"'`:,;=\(\)\[\]\{\}<>\\\x00!?*|\u3000-\u303f\uff00-\uffef\u2018-\u201f\u2026]+",
                    chunk,
                ):
                    seg = match.group(0).strip()
                    candidates.extend(_expand_open_path_candidates(seg))
                    first_tok = seg.split()[0] if seg else ""
                    if first_tok and first_tok != seg:
                        candidates.extend(_expand_open_path_candidates(first_tok))
            for cand in candidates:
                if RUN_DIR_PREFIX not in cand:
                    continue
                rel = self._normalize_scratch_rel_path(cand)
                if rel is not None and rel.parts and RUN_DIR_PATTERN.fullmatch(rel.parts[0]):
                    found.add(rel)
        result = frozenset(found)
        self._open_doc_paths_cache[text] = result
        return result

    @property
    def unreadable_procs(self) -> tuple[dict[str, Any], ...]:
        """Safe diagnostic metadata for unreadable processes observed during busy()."""
        return self._unreadable_procs

    @staticmethod
    def _format_unreadable_proc_record(
        pid: str,
        entry: str,
        exc: OSError,
        status: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        return {
            "pid": pid,
            "entry": entry,
            "errno": exc.errno,
            "name": (status or {}).get("Name", ""),
        }

    def _iter_proc_entries(self) -> list[Path]:
        if self._proc_entry_provider is not None:
            return list(self._proc_entry_provider(self.proc))
        return list(self.proc.iterdir())

    @classmethod
    def probe_verified_session_daemon_pids(
        cls,
        proc: Path = Path("/proc"),
        *,
        uid: int | None = None,
        root_aliases: tuple[str, ...] = (),
    ) -> tuple[int, ...]:
        """Return live same-user PIDs matching Sweep's verified session daemon rules."""
        probe = cls.__new__(cls)
        probe.proc = proc
        probe.uid = os.getuid() if uid is None else uid
        probe._root_aliases = root_aliases
        own = str(os.getpid())
        matched: list[int] = []
        try:
            processes = list(proc.iterdir())
        except OSError:
            return ()
        for process in processes:
            if not process.name.isdigit() or process.name == own:
                continue
            try:
                proc_stat = process.lstat()
            except OSError:
                continue
            status = probe._parse_proc_status(process)
            if status is None or probe._proc_is_dead_state(status):
                continue
            same_user = (proc_stat.st_uid == probe.uid) or (
                probe.uid in probe._proc_status_uids(status)
            )
            if not same_user:
                continue
            try:
                cmdline_bytes = (process / "cmdline").read_bytes()
            except OSError:
                continue
            if probe._is_verified_non_dumpable_session_daemon(process, status, cmdline_bytes):
                matched.append(int(process.name))
        return tuple(sorted(matched))

    @classmethod
    def probe_unreadable_procs(
        cls,
        proc: Path = Path("/proc"),
        *,
        uid: int | None = None,
        root_aliases: tuple[str, ...] = (),
    ) -> tuple[dict[str, Any], ...]:
        """Read-only diagnostic probe for unknown unreadable same-user processes.

        Never reads any bytes from `environ` or `maps`: it only calls open(..., "rb")
        to observe kernel EACCES/permission errors and reuses Sweep's exact
        fail-closed classification rules.
        """
        probe = cls.__new__(cls)
        probe.proc = proc
        probe.uid = os.getuid() if uid is None else uid
        probe._root_aliases = root_aliases
        own = str(os.getpid())
        records: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()

        def _record(
            pid: str,
            entry: str,
            exc: OSError,
            status: dict[str, str] | None = None,
        ) -> None:
            key = (pid, entry)
            if key in seen:
                return
            seen.add(key)
            records.append(cls._format_unreadable_proc_record(pid, entry, exc, status))

        try:
            processes = list(proc.iterdir())
        except OSError as exc:
            _record("*", "iterdir", exc)
            return tuple(records)

        for process in processes:
            if not process.name.isdigit() or process.name == own:
                continue
            pid = process.name
            try:
                proc_stat = process.lstat()
            except (FileNotFoundError, ProcessLookupError):
                continue
            except OSError as exc:
                _record(pid, "lstat", exc)
                continue
            status = probe._parse_proc_status(process)
            if status is None and not process.exists():
                continue
            if probe._proc_is_dead_state(status):
                continue
            if not probe._may_be_own_process(proc_stat.st_uid, status):
                continue
            cmdline_bytes: bytes | None = None
            try:
                cmdline_bytes = (process / "cmdline").read_bytes()
            except OSError as exc:
                if probe._proc_entry_error_is_unknown(process, exc, status, cmdline_bytes):
                    _record(pid, "cmdline", exc, status)
            for entry_name in ("environ", "maps"):
                try:
                    with open(process / entry_name, "rb"):
                        pass
                except OSError as exc:
                    if probe._proc_entry_error_is_unknown(process, exc, status, cmdline_bytes):
                        _record(pid, entry_name, exc, status)
            links: list[tuple[str, Path]] = [("cwd", process / "cwd"), ("exe", process / "exe")]
            fd_dir = process / "fd"
            try:
                for fd_entry in fd_dir.iterdir():
                    links.append((f"fd/{fd_entry.name}", fd_entry))
            except OSError as exc:
                if probe._proc_entry_error_is_unknown(process, exc, status, cmdline_bytes):
                    _record(pid, "fd", exc, status)
            for link_label, link_path in links:
                try:
                    os.readlink(link_path)
                except OSError as exc:
                    if probe._proc_entry_error_is_unknown(process, exc, status, cmdline_bytes):
                        _record(pid, link_label, exc, status)
        return tuple(records)

    def busy(self, *, refresh: bool = False) -> set[str]:
        """Names under the root that a live process refers to, at most 30s old."""
        taken, names, cached_unreadable, cached_unreadable_procs = self._busy
        if not refresh and time.monotonic() - taken < 30.0:
            self._busy_unreadable = cached_unreadable
            self._unreadable_procs = cached_unreadable_procs
            return names
        names = set()
        unreadable = False
        unreadable_records: list[dict[str, Any]] = []
        seen_unreadable: set[tuple[str, str]] = set()
        # Logins excused from inspection, each with the first refusal it was excused for.
        ssh_sessions: dict[str, tuple[Path, str, OSError, dict[str, str] | None, bytes | None]] = {}

        def _record_unreadable(
            pid: str,
            entry: str,
            exc: OSError,
            status: dict[str, str] | None = None,
        ) -> None:
            nonlocal unreadable
            unreadable = True
            key = (pid, entry)
            if key in seen_unreadable:
                return
            seen_unreadable.add(key)
            unreadable_records.append(self._format_unreadable_proc_record(pid, entry, exc, status))

        def _judge(
            process: Path,
            entry: str,
            exc: OSError,
            status: dict[str, str] | None,
            cmdline_bytes: bytes | None,
        ) -> None:
            verdict = self._judge_proc_entry_error(process, exc, status, cmdline_bytes)
            if verdict == "unknown":
                _record_unreadable(process.name, entry, exc, status)
            elif verdict == "ssh_session":
                ssh_sessions.setdefault(process.name, (process, entry, exc, status, cmdline_bytes))

        own = str(os.getpid())
        root_prefix = f"{self.root}/"
        try:
            processes = self._iter_proc_entries()
        except OSError as exc:
            _record_unreadable("*", "iterdir", exc)
            processes = []
        for process in processes:
            if not process.name.isdigit() or process.name == own:
                continue
            pid = process.name
            try:
                proc_stat = process.lstat()
            except (FileNotFoundError, ProcessLookupError):
                continue
            except OSError as exc:
                _record_unreadable(pid, "lstat", exc)
                continue
            status = self._parse_proc_status(process)
            if status is None and not process.exists():
                continue
            if self._proc_is_dead_state(status):
                continue
            same_user = self._may_be_own_process(proc_stat.st_uid, status)
            texts: list[str] = []
            cmdline_bytes: bytes | None = None
            cmdline_target = process / "cmdline"
            try:
                cmdline_bytes = cmdline_target.read_bytes()
                texts.append(cmdline_bytes.decode("utf-8", "replace"))
            except OSError as exc:
                if same_user:
                    _judge(process, "cmdline", exc, status, cmdline_bytes)
            env_target = process / "environ"
            try:
                texts.append(env_target.read_bytes().decode("utf-8", "replace"))
            except OSError as exc:
                if same_user:
                    _judge(process, "environ", exc, status, cmdline_bytes)
            links = [process / "cwd", process / "exe"]
            fd_dir = process / "fd"
            try:
                links.extend(fd_dir.iterdir())
            except OSError as exc:
                if same_user:
                    _judge(process, "fd", exc, status, cmdline_bytes)
            for link in links:
                try:
                    target_path = os.readlink(link)
                except OSError as exc:
                    if same_user:
                        try:
                            rel_entry = link.relative_to(process).as_posix()
                        except ValueError:
                            rel_entry = link.name
                        _judge(process, rel_entry, exc, status, cmdline_bytes)
                    continue
                cleaned_target = target_path.removesuffix(" (deleted)")
                texts.append(cleaned_target)
                if cleaned_target.startswith(root_prefix):
                    # A real path, so unlike free text it may contain spaces.
                    names.add(cleaned_target[len(root_prefix):].split("/", 1)[0])
            maps_file = process / "maps"
            try:
                maps_text = maps_file.read_bytes().decode("utf-8", "replace")
            except OSError as exc:
                if same_user:
                    _judge(process, "maps", exc, status, cmdline_bytes)
            else:
                for mapped_path in self._parse_proc_maps_paths(maps_text):
                    texts.append(mapped_path)
                    if mapped_path.startswith(root_prefix):
                        names.add(mapped_path[len(root_prefix):].split("/", 1)[0])
            for text in texts:
                names.update(self._extract_names(text))
                names.update(self._run_name.findall(text))
        if ssh_sessions:
            # Their descriptors cannot be read, but the kernel lists what they bind.
            try:
                names |= self._bound_socket_names()
            except OSError as exc:
                _record_unreadable("*", "net/unix", exc)
        for excused in list(ssh_sessions.values()):
            # The excuse has to hold until the end, or everything it covered is unknown.
            _judge(*excused)
        names |= self._registered_worktrees()
        self._mounts = self._read_mounts()
        self._busy_unreadable = unreadable
        self._trusts_ssh_session = bool(ssh_sessions)
        self._unreadable_procs = tuple(unreadable_records)
        self._busy = (time.monotonic(), names, unreadable, self._unreadable_procs)
        return names

    def _registered_worktrees(self) -> set[str]:
        result = subprocess.run(
            ["git", "-C", str(self.repo_root), "worktree", "list", "--porcelain"],
            capture_output=True, text=True, check=False, timeout=60,
        )
        if result.returncode != 0:
            # Without the list a live worktree looks like litter. Stop.
            raise RuntimeError(f"cannot list worktrees: {result.stderr.strip()[:160]}")
        prefix = f"{self.root}/"
        found: set[str] = set()
        for line in result.stdout.splitlines():
            if not line.startswith("worktree "):
                continue
            wt = line[len("worktree "):]
            if wt.startswith(prefix):
                found.add(wt[len(prefix):].split("/", 1)[0])
        return found

    def inspect(self, path: Path, cutoff: float) -> tuple[float, int, list[Path], bool]:
        """(newest change, bytes, git entries, holds a mount), stopping at `cutoff`.

        Uses ctime as well as mtime: a freshly unpacked archive carries the
        old mtimes of its contents.
        """
        info = path.lstat()
        parent_dev = path.parent.lstat().st_dev
        newest = max(info.st_mtime, info.st_ctime)
        size = info.st_blocks * 512
        repos: list[Path] = []
        if info.st_dev != parent_dev or self._holds_mount(path):
            return newest, size, repos, True
        if not stat.S_ISDIR(info.st_mode):
            return newest, size, repos, False
        pending = [(path, 0)]
        while pending and newest <= cutoff:
            directory, depth = pending.pop()
            try:
                children = list(os.scandir(directory))
            except FileNotFoundError:
                continue
            for child in children:
                try:
                    child_info = child.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if child_info.st_dev != info.st_dev:
                    return newest, size, repos, True
                newest = max(newest, child_info.st_mtime, child_info.st_ctime)
                size += child_info.st_blocks * 512
                if child.name == ".git":
                    repos.append(Path(child.path))
                if stat.S_ISDIR(child_info.st_mode):
                    pending.append((Path(child.path), depth + 1))
        return newest, size, repos, False

    def linked_worktree(self, git_entry: Path, entry: Path) -> bool:
        """True when removing `entry` would break a worktree link that leaves it."""
        def outside(target: Path) -> bool:
            resolved = target.resolve(strict=False)
            return resolved.exists() and resolved != entry and entry not in resolved.parents

        try:
            if git_entry.is_file():
                text = git_entry.read_text(encoding="utf-8", errors="replace").strip()
                return text.startswith("gitdir:") and outside(
                    git_entry.parent / text.partition(":")[2].strip()
                )
            return any(
                outside(link.parent / link.read_text(encoding="utf-8", errors="replace").strip())
                for link in (git_entry / "worktrees").glob("*/gitdir")
            )
        except OSError:
            return True

    @staticmethod
    def unsaved_git(checkout: Path) -> bool:
        """Work that exists nowhere else, or a repository that cannot tell us."""
        for args in (
            ["status", "--porcelain"],
            ["log", "--oneline", "-1", "HEAD", "--branches", "--not", "--remotes"],
            ["stash", "list"],
        ):
            try:
                result = subprocess.run(
                    ["git", "--no-optional-locks", "-C", str(checkout), *args],
                    capture_output=True, text=True, errors="replace", check=False, timeout=120,
                )
            except (OSError, subprocess.SubprocessError):
                return True
            if result.returncode != 0 or result.stdout.strip():
                return True
        return False

    def _archive_unsaved_git(
        self,
        path: Path,
        name: str,
        unsaved_repos: list[Path],
    ) -> tuple[Path | None, str | None]:
        """Archive unsaved git repos under report_dir and verify full restoration."""
        if self.report_dir is None:
            return None, "archive failed: report_dir is not configured"
        archive_root = self.report_dir / ARCHIVE_DIR_NAME
        try:
            archive_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return None, f"archive failed: cannot create archive dir: {exc}"

        sorted_repos = sorted(
            dict.fromkeys(unsaved_repos),
            key=lambda repo: (len(repo.parts), str(repo)),
        )
        archive_roots: list[Path] = []
        for repo in sorted_repos:
            if any(existing == repo or existing in repo.parents for existing in archive_roots):
                continue
            archive_roots.append(repo)

        try:
            estimated_bytes = _estimate_tree_bytes(archive_roots)
            free_bytes = shutil.disk_usage(archive_root).free
        except OSError as exc:
            return None, f"archive failed: cannot inspect disk space: {exc}"
        required_bytes = estimated_bytes * 2 + int(self.settings["archive_min_free_bytes"])
        if free_bytes < required_bytes:
            return (
                None,
                f"insufficient disk space for archive (free={free_bytes}, required={required_bytes})",
            )

        staging: Path | None = None
        verify_dir: Path | None = None
        try:
            source_snapshots: dict[str, dict[str, Any]] = {}
            for repo in sorted_repos:
                rel_posix = "." if repo == path else PurePosixPath(*repo.relative_to(path).parts).as_posix()
                source_snapshots[rel_posix] = _git_snapshot(repo)

            staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=archive_root))
            archives_meta: list[dict[str, Any]] = []
            for idx, repo in enumerate(archive_roots):
                rel_posix = "." if repo == path else PurePosixPath(*repo.relative_to(path).parts).as_posix()
                archive_file = f"repo-{idx}.tar.gz"
                archive_sha = _write_repo_tarball(repo, staging / archive_file)
                archives_meta.append(
                    {
                        "index": idx,
                        "relative_path": rel_posix,
                        "archive_file": archive_file,
                        "archive_sha256": archive_sha,
                    }
                )

            unsaved_meta = [
                {
                    "relative_path": rel_posix,
                    "head": snap["head"],
                    "symbolic_head": snap["symbolic_head"],
                    "local_commits": snap["local_commits"],
                    "stashes": snap["stashes"],
                    "status_sha256": snap["status_sha256"],
                    "staged_diff_sha256": snap["staged_diff_sha256"],
                    "unstaged_diff_sha256": snap["unstaged_diff_sha256"],
                    "untracked_count": len(snap["untracked_manifest"]),
                }
                for rel_posix, snap in source_snapshots.items()
            ]
            manifest = {
                "source_name": name,
                "source_path": str(path),
                "archived_at": utc_now(),
                "archives": archives_meta,
                "unsaved_repos": unsaved_meta,
            }
            (staging / "manifest.json").write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            verify_dir = Path(tempfile.mkdtemp(prefix=".verify-", dir=archive_root))
            restore_git_archive(staging, verify_dir)
            for rel_posix, expected_snap in source_snapshots.items():
                restored_repo = (
                    verify_dir
                    if rel_posix == "."
                    else verify_dir / Path(*PurePosixPath(rel_posix).parts)
                )
                actual_snap = _git_snapshot(restored_repo, expected_root=verify_dir)
                diff_keys = sorted(
                    key
                    for key in expected_snap
                    if actual_snap.get(key) != expected_snap.get(key)
                )
                if diff_keys:
                    raise RuntimeError(
                        f"verification mismatch for {rel_posix}: {', '.join(diff_keys)}"
                    )

            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._-") or "entry"
            digest = hashlib.sha256(f"{name}:{time.time_ns()}".encode("utf-8")).hexdigest()[:12]
            final_dir = archive_root / f"{stamp}-{safe_name}-{digest}"
            os.replace(staging, final_dir)
            staging = None
            return final_dir, None
        except Exception as exc:
            if staging is not None and os.path.lexists(staging):
                self._remove(staging)
            return None, f"archive failed: {type(exc).__name__}: {exc}"
        finally:
            if verify_dir is not None and os.path.lexists(verify_dir):
                self._remove(verify_dir)

    # -- decisions

    def keep(self, reason: str) -> None:
        self.kept[reason] = self.kept.get(reason, 0) + 1

    def _record_archive_failure(self, name: str, reason: str) -> None:
        self.errors.append(f"{name}: {reason}")
        failure_entry: dict[str, Any] = {
            "event": "archive_failed",
            "name": name,
            "kept": "archive_failed",
            "reason": reason,
        }
        self.archive_failures.append(failure_entry)
        log_target = self.log_dir if self.log_dir is not None else self.report_dir
        if log_target is not None:
            try:
                log_target.mkdir(parents=True, exist_ok=True)
                _append_sweep_entries(log_target, [failure_entry], applied=self.apply)
                self._logged_failure_count = len(self.archive_failures)
            except OSError:
                pass

    # -- PostgreSQL data directories inside ended orch-* runs

    @staticmethod
    def _has_pg_data_structure(candidate: Path) -> bool:
        try:
            if not stat.S_ISDIR(candidate.lstat().st_mode):
                return False
            ver_path = candidate / "PG_VERSION"
            ver_info = ver_path.lstat()
            if not stat.S_ISREG(ver_info.st_mode) or ver_info.st_size > 32:
                return False
            if not _PG_VERSION_RE.fullmatch(ver_path.read_text(encoding="utf-8").strip()):
                return False
            if not stat.S_ISDIR((candidate / "global").lstat().st_mode):
                return False
            if not stat.S_ISDIR((candidate / "base").lstat().st_mode):
                return False
        except OSError:
            return False
        return True

    def _inspect_run_idle(
        self,
        run_dir: Path,
        limit_ns: int,
        *,
        own_mutated_parents: dict[Path, tuple[int, int]] | None = None,
    ) -> tuple[int, bool]:
        """Inspect entire `run_dir` for newest activity or mounts, failing closed on OSError."""
        info = run_dir.lstat()
        parent_dev = run_dir.parent.lstat().st_dev
        ignored = own_mutated_parents or {}
        if (info.st_mtime_ns, info.st_ctime_ns) != ignored.get(run_dir):
            newest_ns = max(info.st_mtime_ns, info.st_ctime_ns)
        else:
            newest_ns = 0
        if info.st_dev != parent_dev or self._holds_mount(run_dir):
            return newest_ns, True
        if not stat.S_ISDIR(info.st_mode):
            return newest_ns, False
        pending = [run_dir]
        while pending and newest_ns <= limit_ns:
            directory = pending.pop()
            with os.scandir(directory) as it:
                for child in it:
                    cinfo = child.stat(follow_symlinks=False)
                    if cinfo.st_dev != info.st_dev:
                        return newest_ns, True
                    cpath = Path(child.path)
                    if stat.S_ISDIR(cinfo.st_mode):
                        if (cinfo.st_mtime_ns, cinfo.st_ctime_ns) != ignored.get(cpath):
                            newest_ns = max(newest_ns, cinfo.st_mtime_ns, cinfo.st_ctime_ns)
                        pending.append(cpath)
                    else:
                        newest_ns = max(newest_ns, cinfo.st_mtime_ns, cinfo.st_ctime_ns)
        return newest_ns, False

    def _is_pg_dir_open_mentioned(self, pg_dir: Path, run_dir: Path) -> bool:
        if not self._open_documents:
            return False
        pg_rel = self._normalize_scratch_rel_path(str(pg_dir))
        run_rel = self._normalize_scratch_rel_path(str(run_dir))
        if pg_rel is None or run_rel is None:
            return True
        pg_parts = pg_rel.parts
        run_parts = run_rel.parts
        if len(pg_parts) < len(run_parts) or pg_parts[:len(run_parts)] != run_parts:
            return True
        for text in self._open_documents:
            for ref in self._extract_open_mentioned_paths(text):
                ref_parts = ref.parts
                ref_len = len(ref_parts)
                if len(run_parts) <= ref_len <= len(pg_parts):
                    if pg_parts[:ref_len] == ref_parts:
                        return True
                elif ref_len > len(pg_parts):
                    if ref_parts[:len(pg_parts)] == pg_parts:
                        return True
        return False

    def _pid_alive_or_unknown(self, pid: int) -> bool:
        if pid <= 0 or not self.proc.is_dir():
            return True
        if (self.proc / str(pid)).exists():
            return True
        if self.proc == Path("/proc"):
            try:
                os.kill(pid, 0)
                return True
            except ProcessLookupError:
                return False
            except PermissionError:
                return True
            except OSError:
                return True
        return False

    def _postmaster_alive_or_unknown(self, pg_dir: Path) -> bool:
        pid_file = pg_dir / "postmaster.pid"
        if not os.path.lexists(pid_file):
            return False
        try:
            pinfo = pid_file.lstat()
            if not stat.S_ISREG(pinfo.st_mode):
                return True
            lines = pid_file.read_text(encoding="utf-8").splitlines()
            if not lines:
                return True
            pid = abs(int(lines[0].strip()))
            if pid <= 0:
                return True
            return self._pid_alive_or_unknown(pid)
        except (OSError, ValueError):
            return True

    def _discover_pg_dirs(self, run_dir: Path, run_dev: int) -> list[Path]:
        if os.path.lexists(run_dir / ".git"):
            return []
        candidates: list[Path] = []
        pending = [run_dir]
        while pending:
            directory = pending.pop()
            try:
                with os.scandir(directory) as it:
                    children = list(it)
            except OSError:
                continue
            for child in children:
                try:
                    child_info = child.stat(follow_symlinks=False)
                except OSError:
                    continue
                if (
                    not stat.S_ISDIR(child_info.st_mode)
                    or child_info.st_uid != self.uid
                    or child_info.st_dev != run_dev
                ):
                    continue
                child_path = Path(child.path)
                if self._is_mountpoint(child_path):
                    continue
                if os.path.lexists(child_path / ".git"):
                    continue
                if self._has_pg_data_structure(child_path):
                    candidates.append(child_path)
                else:
                    pending.append(child_path)
        return sorted(candidates, key=str)

    def _evaluate_pg_dir(
        self,
        pg_dir: Path,
        run_dir: Path,
        run_name: str,
        run_dev: int,
        cutoff: float,
        *,
        refresh_busy: bool,
    ) -> tuple[bool, float, int, str | None]:
        try:
            if refresh_busy:
                self._refresh_protection()
            if not RUN_DIR_PATTERN.fullmatch(run_name) or run_name in self.active_runs:
                return False, 0.0, 0, "active_run"
            if pg_dir == run_dir:
                return False, 0.0, 0, "incomplete"
            rel_parts = pg_dir.relative_to(run_dir).parts
            cur = run_dir
            for part in (None, *rel_parts):
                if part is not None:
                    cur = cur / part
                cinfo = cur.lstat()
                if (
                    not stat.S_ISDIR(cinfo.st_mode)
                    or cinfo.st_uid != self.uid
                    or cinfo.st_dev != run_dev
                ):
                    return False, 0.0, 0, "mount" if cinfo.st_dev != run_dev else "symlink"
                if part is None or cur != pg_dir:
                    if os.path.lexists(cur / ".git"):
                        return False, 0.0, 0, "contains_git"
            resolved_run = run_dir.resolve(strict=True)
            resolved_pg = pg_dir.resolve(strict=True)
            if resolved_run not in resolved_pg.parents:
                return False, 0.0, 0, "symlink"
            if not self._has_pg_data_structure(pg_dir):
                return False, 0.0, 0, "incomplete"
            if self._is_pg_dir_open_mentioned(pg_dir, run_dir):
                return False, 0.0, 0, "open_task"
            if refresh_busy:
                self._mounts = self._read_mounts(strict=True)
            if self._holds_mount(run_dir) or self._holds_mount(pg_dir):
                return False, 0.0, 0, "mount"
            if refresh_busy:
                ctx = self._active_run_recheck_ctx
                idle_hours = (
                    float(ctx["idle_hours"])
                    if ctx is not None
                    else float(self.settings["run_dir_idle_hours"])
                )
                recheck_cutoff_ns = int((time.time() - idle_hours * 3600.0) * 1e9)
                cutoff_ns = int(cutoff * 1e9)
                initial_run_newest_ns = (
                    int(ctx["initial_run_newest_ns"]) if ctx is not None else cutoff_ns
                )
                own_mutated = ctx["own_mutated_parents"] if ctx is not None else None
                limit_ns = min(initial_run_newest_ns, cutoff_ns, recheck_cutoff_ns)
                run_newest_ns, run_mounted = self._inspect_run_idle(
                    run_dir, limit_ns, own_mutated_parents=own_mutated
                )
                if run_mounted:
                    return False, 0.0, 0, "mount"
                if (
                    run_newest_ns > initial_run_newest_ns
                    or run_newest_ns > cutoff_ns
                    or run_newest_ns > recheck_cutoff_ns
                ):
                    return False, 0.0, 0, "run_recent"
            pg_info = pg_dir.lstat()
            pg_newest = max(pg_info.st_mtime, pg_info.st_ctime)
            pg_size = pg_info.st_blocks * 512
            stack: list[tuple[Path, tuple[str, ...]]] = [(pg_dir, ())]
            while stack:
                directory, rel_parts = stack.pop()
                with os.scandir(directory) as it:
                    for child in it:
                        child_info = child.stat(follow_symlinks=False)
                        if child_info.st_dev != run_dev:
                            return False, pg_newest, pg_size, "mount"
                        if child_info.st_uid != self.uid:
                            return False, pg_newest, pg_size, "unowned"
                        if child.name == ".git":
                            return False, pg_newest, pg_size, "contains_git"
                        if stat.S_ISLNK(child_info.st_mode):
                            return False, pg_newest, pg_size, "symlink"
                        child_rel = (*rel_parts, child.name)
                        if not _is_allowed_pg_entry(child_rel, child_info.st_mode):
                            return False, pg_newest, pg_size, "unexpected_entry"
                        pg_newest = max(pg_newest, child_info.st_mtime, child_info.st_ctime)
                        pg_size += child_info.st_blocks * 512
                        if stat.S_ISDIR(child_info.st_mode):
                            stack.append((Path(child.path), child_rel))
            if pg_newest > cutoff:
                return False, pg_newest, pg_size, "recent"
            if self._postmaster_alive_or_unknown(pg_dir):
                return False, pg_newest, pg_size, "postmaster"
            if self._is_busy_or_unknown(run_name, refresh=refresh_busy):
                return False, pg_newest, pg_size, "in_use"
            if refresh_busy:
                self._mounts = self._read_mounts(strict=True)
                if self._holds_mount(run_dir) or self._holds_mount(pg_dir):
                    return False, pg_newest, pg_size, "mount"
            return True, pg_newest, pg_size, None
        except (OSError, ValueError, TypeError):
            return False, 0.0, 0, "unreadable"

    def _is_run_open_mentioned(self, run_name: str, *, include_descendants: bool) -> bool:
        if run_name in self.open_mentioned:
            return True
        if not self._open_documents or not RUN_DIR_PATTERN.fullmatch(run_name):
            return False
        for text in self._open_documents:
            for ref in self._extract_open_mentioned_paths(text):
                if not ref.parts or ref.parts[0] != run_name:
                    continue
                if include_descendants or len(ref.parts) == 1:
                    return True
        return False

    def _reclaim_run_pg_dirs(
        self,
        run_dir: Path,
        run_name: str,
        now: float,
        cutoff: float,
        *,
        idle_hours: float | None = None,
    ) -> None:
        try:
            self._refresh_protection()
        except (OSError, ValueError, TypeError):
            return
        if not RUN_DIR_PATTERN.fullmatch(run_name) or run_name in self.active_runs:
            return
        if self._is_run_open_mentioned(run_name, include_descendants=False):
            return
        try:
            run_info = run_dir.lstat()
            root_dev = self.root.lstat().st_dev
        except OSError:
            return
        if (
            not stat.S_ISDIR(run_info.st_mode)
            or run_info.st_uid != self.uid
            or run_info.st_dev != root_dev
            or self._holds_mount(run_dir)
        ):
            return
        effective_idle_hours = (
            float(self.settings["run_dir_idle_hours"])
            if idle_hours is None
            else float(idle_hours)
        )
        try:
            initial_run_newest_ns, run_mounted = self._inspect_run_idle(
                run_dir, int(cutoff * 1e9)
            )
        except OSError:
            return
        if run_mounted or initial_run_newest_ns > int(cutoff * 1e9):
            return
        own_mutated_parents: dict[Path, tuple[int, int]] = {}
        self._active_run_recheck_ctx = {
            "initial_run_newest_ns": initial_run_newest_ns,
            "idle_hours": effective_idle_hours,
            "own_mutated_parents": own_mutated_parents,
        }
        try:
            for pg_dir in self._discover_pg_dirs(run_dir, run_info.st_dev):
                if self._out_of_time():
                    return
                ok, initial_newest, _, _ = self._evaluate_pg_dir(
                    pg_dir, run_dir, run_name, run_info.st_dev, cutoff, refresh_busy=False
                )
                if not ok:
                    continue
                ok2, newest2, size2, reason2 = self._evaluate_pg_dir(
                    pg_dir, run_dir, run_name, run_info.st_dev, cutoff, refresh_busy=True
                )
                if not ok2 or newest2 > initial_newest or newest2 > cutoff:
                    if reason2 in {
                        "active_run",
                        "in_use",
                        "open_task",
                        "run_recent",
                        "mount",
                        "unreadable",
                    }:
                        return
                    continue
                rel_name = pg_dir.relative_to(self.root).as_posix()
                if self.apply:
                    self._remove(pg_dir)
                    if os.path.lexists(pg_dir):
                        self.errors.append(f"{rel_name}: not fully removed")
                        continue
                    try:
                        pinfo = pg_dir.parent.lstat()
                        own_mutated_parents[pg_dir.parent] = (
                            pinfo.st_mtime_ns,
                            pinfo.st_ctime_ns,
                        )
                    except OSError:
                        return
                self.removed += 1
                self.bytes += size2
                entry: dict[str, Any] = {
                    "name": rel_name,
                    "kind": "pg_data_dir",
                    "bytes": size2,
                    "idle_hours": round((now - newest2) / 3600, 1),
                }
                self.entries.append(entry)
                if self.log_dir is not None:
                    _append_sweep_entries(self.log_dir, [self.entries[-1]], applied=self.apply)
                    self._logged_count = len(self.entries)
        finally:
            self._active_run_recheck_ctx = None

    def consider(self, path: Path, name: str, idle_hours: float) -> None:
        """Remove `path` when nothing needs it. `name` is relative to the root."""
        now = time.time()
        if self._is_busy_or_unknown(name):
            return self.keep("in_use")
        cutoff = now - idle_hours * 3600.0
        newest, size, repos, mounted = self.inspect(path, cutoff)
        if newest > cutoff:
            return self.keep("recent")
        if mounted:
            return self.keep("mount")
        if any(self.linked_worktree(repo, path) for repo in repos):
            return self.keep("git_worktree")
        if self._is_run_open_mentioned(name, include_descendants=False):
            return self.keep("open_task")
        protected = newest > now - float(self.settings["protected_idle_hours"]) * 3600.0
        if protected and name in self.mentioned:
            return self.keep("mentioned")
        unsaved_repos = [repo.parent for repo in repos if self.unsaved_git(repo.parent)]
        if protected and unsaved_repos:
            if RUN_DIR_PATTERN.fullmatch(name) and name not in self.active_runs:
                self._reclaim_run_pg_dirs(path, name, now, cutoff, idle_hours=idle_hours)
            return self.keep("unsaved_git")
        try:
            self._refresh_protection()
        except (OSError, ValueError, TypeError):
            return self.keep("unreadable")
        if RUN_DIR_PATTERN.fullmatch(name) and name in self.active_runs:
            return self.keep("active_run")
        if self._is_run_open_mentioned(name, include_descendants=True):
            return self.keep("open_task")
        if self._is_busy_or_unknown(name, refresh=True):
            return self.keep("in_use")
        if self._holds_mount(path):
            return self.keep("mount")
        archived_to: Path | None = None
        if unsaved_repos and self.apply:
            archived_to, error = self._archive_unsaved_git(path, name, unsaved_repos)
            if error is not None or archived_to is None:
                self._record_archive_failure(name, error or "archive failed")
                return self.keep("archive_failed")
            try:
                try:
                    self._refresh_protection()
                except (OSError, ValueError, TypeError):
                    self._remove(archived_to)
                    return self.keep("unreadable")
                if RUN_DIR_PATTERN.fullmatch(name) and name in self.active_runs:
                    self._remove(archived_to)
                    return self.keep("active_run")
                if self._is_run_open_mentioned(name, include_descendants=True):
                    self._remove(archived_to)
                    return self.keep("open_task")
                if self._is_busy_or_unknown(name, refresh=True):
                    self._remove(archived_to)
                    return self.keep("in_use")
                if self._holds_mount(path):
                    self._remove(archived_to)
                    return self.keep("mount")
                # Re-inspect as the last step before removal so any write or mount
                # that occurred during archiving invalidates the archive snapshot.
                # Comparing against both `newest` and `cutoff` catches late writes
                # under both real wall clocks and simulated-clock tests.
                recheck_newest, _, _, recheck_mounted = self.inspect(path, newest)
                if recheck_mounted:
                    self._remove(archived_to)
                    return self.keep("mount")
                if recheck_newest > newest or recheck_newest > cutoff:
                    self._remove(archived_to)
                    return self.keep("recent")
            except BaseException:
                if os.path.lexists(archived_to):
                    self._remove(archived_to)
                raise
            self.archived += 1
        if self.apply:
            self._remove(path)
            if os.path.lexists(path):
                self.errors.append(f"{name}: not fully removed")
                return self.keep("failed")
        self.removed += 1
        self.bytes += size
        entry: dict[str, Any] = {
            "name": name,
            "bytes": size,
            "idle_hours": round((now - newest) / 3600, 1),
        }
        if archived_to is not None:
            entry["archived_to"] = str(archived_to)
        elif unsaved_repos and not self.apply:
            entry["requires_git_archive"] = True
        self.entries.append(entry)
        if self.log_dir is not None:
            _append_sweep_entries(self.log_dir, [self.entries[-1]], applied=self.apply)
            self._logged_count = len(self.entries)

    @staticmethod
    def _remove(path: Path) -> None:
        if path.is_symlink() or not path.is_dir():
            path.unlink(missing_ok=True)
            return

        def retry(function: Any, failed: str, exc: BaseException) -> None:
            # Module caches and pytest leave read-only directories behind.
            if isinstance(exc, FileNotFoundError):
                return
            try:
                for target in (os.path.dirname(failed), failed):
                    if (target == str(path) or target.startswith(f"{path}{os.sep}")) and not os.path.islink(target):
                        os.chmod(target, 0o700)
                if function in (os.unlink, os.rmdir):
                    function(failed)
                else:
                    shutil.rmtree(failed, ignore_errors=True)
            except OSError:
                pass  # Reported by the caller's existence check.

        # As text: rmtree hands its own argument back to `retry` unchanged.
        shutil.rmtree(str(path), onexc=retry)

    def _pytest_runs(self, base: Path) -> None:
        runs = sorted(
            (path for path in base.iterdir()
             if re.fullmatch(r"pytest-\d+", path.name) and path.is_dir() and not path.is_symlink()),
            key=lambda path: int(path.name.partition("-")[2]),
            reverse=True,
        )
        for path in runs[max(1, int(self.settings["pytest_keep_runs"])):]:
            if self._out_of_time():
                return
            self._guarded(path, f"{base.name}/{path.name}", float(self.settings["pytest_idle_hours"]))

    def _guarded(self, path: Path, name: str, idle_hours: float) -> None:
        try:
            self.consider(path, name, idle_hours)
        except FileNotFoundError:
            pass
        except OSError as exc:
            self.errors.append(f"{name}: {exc}")
            self.keep("failed")

    def _out_of_time(self) -> bool:
        if time.monotonic() >= self.deadline:
            self.truncated = True
        return self.truncated

    def run(self) -> dict[str, Any]:
        problem = _unsafe_root(self.root, [Path.home(), self.repo_root])
        if problem:
            raise RuntimeError(problem)
        # Oldest first, so a sweep that runs out of time still makes progress.
        root_dev = self.root.lstat().st_dev
        self._mounts = self._read_mounts()
        found: list[tuple[float, Path]] = []
        for child in os.scandir(self.root):
            try:
                info = child.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            if info.st_uid != self.uid or not (
                stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)
            ):
                continue
            found.append((info.st_mtime, Path(child.path)))
        pytest_base = f"pytest-of-{getpass.getuser()}"
        for _mtime, path in sorted(found):
            if self._out_of_time():
                break
            name = path.name
            if name == pytest_base:
                try:
                    base_info = path.lstat()
                except FileNotFoundError:
                    continue
                if (
                    stat.S_ISDIR(base_info.st_mode)
                    and base_info.st_dev == root_dev
                    and not self._is_mountpoint(path)
                ):
                    self._pytest_runs(path)
                continue
            if any(fnmatch.fnmatchcase(name, pattern) for pattern in self.settings["exclude"]):
                self.keep("excluded")
            elif RUN_DIR_PATTERN.fullmatch(name):
                if name in self.active_runs:
                    self.keep("active_run")
                else:
                    self._guarded(path, name, float(self.settings["run_dir_idle_hours"]))
            else:
                self._guarded(path, name, float(self.settings["idle_hours"]))
        return {
            "finished_at": utc_now(),
            "applied": self.apply,
            "removed": self.removed,
            "archived": self.archived,
            "bytes": self.bytes,
            "kept": self.kept,
            "truncated": self.truncated,
            "error_count": len(self.errors),
            "errors": self.errors[:10],
        }


def _append_sweep_entries(report_dir: Path, entries: Iterable[dict[str, Any]], *, applied: bool) -> None:
    log = report_dir / f"{datetime.now(timezone.utc):%Y%m%d}.jsonl"
    with log.open("a", encoding="utf-8") as handle:
        for entry in entries:
            handle.write(json.dumps({"ts": utc_now(), "applied": applied, **entry}, ensure_ascii=False) + "\n")


def write_sweep_log(report_dir: Path, sweep: Sweep, retention_days: float) -> None:
    """One JSON line per removed entry and archive failure for later audit."""
    pending = sweep.entries[sweep._logged_count:]
    if pending:
        _append_sweep_entries(report_dir, pending, applied=sweep.apply)
        sweep._logged_count = len(sweep.entries)
    pending_failures = sweep.archive_failures[sweep._logged_failure_count:]
    if pending_failures:
        _append_sweep_entries(report_dir, pending_failures, applied=sweep.apply)
        sweep._logged_failure_count = len(sweep.archive_failures)
    cutoff = time.time() - retention_days * 86400.0
    for old in report_dir.glob("[0-9]*.jsonl"):
        if old.stat().st_mtime < cutoff:
            old.unlink(missing_ok=True)
