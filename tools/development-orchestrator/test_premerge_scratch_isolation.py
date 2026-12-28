#!/usr/bin/env python3
"""Regression tests for DEV-FIX-6AB09F75249C24E2 pre-merge scratch isolation.

Ensures:
1. Unreadable same-user sshd/sshd-session processes are NEVER exempted by name,
   title, cgroup, or ancestry — Sweep must keep failing closed.
2. Five-way falsifiable controls distinguish valid board references, readable
   live processes, exited processes, unreadable processes, and pre-delete
   state/status mutations.
3. Missing or malformed board status/state files cause the CLI to refuse cleanup.
4. No production CLI flag or environment variable bypasses /proc protection.
5. Read-only diagnostic probe_unreadable_procs() never reads environ bytes.
6. Host /proc probe output matches unmodified CLI subprocess behavior.
"""
from __future__ import annotations

import ctypes
import errno
import importlib.util
import io
import json
import os
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from control_plane.infra import scratch_cleanup as scratch

GIT_ENV = {
    **{key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, env=GIT_ENV)


def _spawn_non_dumpable_child(target: Path) -> tuple[int, int]:
    r_ready, w_ready = os.pipe()
    r_stop, w_stop = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(r_ready)
            os.close(w_stop)
            held = os.open(str(target), os.O_RDONLY)
            rc = ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE = 0
            os.write(w_ready, f"{held}:{rc}\n".encode("ascii"))
            os.read(r_stop, 1)
            os.close(held)
            os._exit(0)
        except BaseException:
            os._exit(2)
    os.close(w_ready)
    os.close(r_stop)
    msg = os.read(r_ready, 64).decode("ascii").strip()
    os.close(r_ready)
    if not msg.endswith(":0"):
        try:
            os.write(w_stop, b"x")
        finally:
            os.close(w_stop)
            os.waitpid(pid, 0)
        raise AssertionError(f"prctl(PR_SET_DUMPABLE, 0) failed: {msg!r}")
    return pid, w_stop


def _stop_forked_child(pid: int, w_stop: int) -> None:
    try:
        os.write(w_stop, b"x")
    except OSError:
        pass
    try:
        os.close(w_stop)
    except OSError:
        pass
    os.waitpid(pid, 0)


class PremergeScratchIsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name).resolve()
        self.root = base / "scratch"
        self.repo = base / "repo"
        self.proc = base / "proc"
        self.report_dir = base / "report"
        for path in (self.root, self.repo, self.proc, self.report_dir):
            path.mkdir()
        _git(self.repo, "init", "-q", "-b", "main")
        _git(self.repo, "commit", "-q", "--allow-empty", "-m", "seed")
        self.offset = 0.0
        real_time = time.time
        patcher = mock.patch.object(scratch.time, "time", lambda: real_time() + self.offset)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = {
            "paths": {
                "state_file": str(self.repo / ".orchestrator/state.json"),
                "status_file": str(self.repo / "ai-status.json"),
                "activity_log": str(self.repo / "ai-activity-log.jsonl"),
            },
            "supervisor": {"scratch_cleanup": {"root": str(self.root)}},
        }

    def _entry(self, name: str) -> Path:
        path = self.root / name
        path.mkdir(parents=True)
        (path / "file").write_text("x" * 64, encoding="utf-8")
        return path

    def _spawn_idle_child(self, cwd: Path | None = None) -> subprocess.Popen:
        child = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stdin.read()"],
            cwd=str(cwd or self.repo.parent),
            stdin=subprocess.PIPE,
        )

        def _cleanup() -> None:
            if child.stdin is not None and not child.stdin.closed:
                child.stdin.close()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=10)

        self.addCleanup(_cleanup)
        return child

    def _sweep(
        self,
        *,
        hours: float = 30.0,
        state=None,
        open_documents=(),
        documents=(),
        apply: bool = True,
        proc: Path | None = None,
        proc_entry_provider=None,
        state_file: Path | None = None,
        status_file: Path | None = None,
    ) -> tuple[dict, scratch.Sweep]:
        self.offset = hours * 3600.0
        sw = scratch.Sweep(
            scratch.scratch_cleanup_settings(self.config),
            repo_root=self.repo,
            state=state or {},
            open_documents=open_documents,
            documents=documents,
            apply=apply,
            proc=self.proc if proc is None else proc,
            report_dir=self.report_dir,
            state_file=state_file,
            status_file=status_file,
            _proc_entry_provider=proc_entry_provider,
        )
        return sw.run(), sw

    def test_sshd_session_with_unreadable_proc_is_never_exempted_even_with_valid_ancestry_and_cgroup(self) -> None:
        uid = os.getuid()
        real_iterdir = Path.iterdir
        real_lstat = Path.lstat

        class _RootStat:
            def __init__(self, wrapped):
                self._wrapped = wrapped
                self.st_uid = 0

            def __getattr__(self, name):
                return getattr(self._wrapped, name)

        for comm, title in (
            ("sshd", "sshd: alice@notty"),
            ("sshd", "sshd: alice@pts/0"),
            ("sshd-session", "sshd-session: alice@notty"),
            ("sshd-session", "sshd-session: alice@pts/3"),
        ):
            with self.subTest(comm=comm, title=title):
                target = self._entry(f"sshd-target-{comm}-{abs(hash(title)) % 10000}")
                grandparent = self.proc / "776"
                parent = self.proc / "2874895"
                session = self.proc / "2874980"
                for d in (grandparent, parent, session / "fd"):
                    d.mkdir(parents=True, exist_ok=True)
                (grandparent / "cmdline").write_bytes(b"sshd: /usr/sbin/sshd -D [listener]\x00")
                (grandparent / "status").write_text(
                    f"Name:\t{comm}\nState:\tS (sleeping)\nPPid:\t1\nUid:\t0\t0\t0\t0\n",
                    encoding="utf-8",
                )
                (grandparent / "cgroup").write_text("0::/system.slice/ssh.service\n", encoding="utf-8")
                (parent / "cmdline").write_bytes(f"{comm}: alice [priv]\x00".encode("utf-8"))
                (parent / "status").write_text(
                    f"Name:\t{comm}\nState:\tS (sleeping)\nPPid:\t776\nUid:\t0\t0\t0\t0\n",
                    encoding="utf-8",
                )
                (parent / "cgroup").write_text(
                    f"0::/user.slice/user-{uid}.slice/session-958.scope\n", encoding="utf-8"
                )
                (session / "cmdline").write_bytes(title.encode("utf-8") + b"\x00")
                (session / "status").write_text(
                    f"Name:\t{comm}\nState:\tS (sleeping)\nPPid:\t2874895\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n",
                    encoding="utf-8",
                )
                (session / "cgroup").write_text(
                    f"0::/user.slice/user-{uid}.slice/session-958.scope\n", encoding="utf-8"
                )

                def _fake_iterdir(path_self: Path):
                    if path_self == session / "fd":
                        raise PermissionError(errno.EACCES, "Permission denied", str(path_self))
                    return real_iterdir(path_self)

                def _fake_lstat(path_self: Path, *args, **kwargs):
                    st = real_lstat(path_self, *args, **kwargs)
                    if path_self in (grandparent, parent):
                        return _RootStat(st)
                    return st

                with (
                    mock.patch.object(Path, "iterdir", _fake_iterdir),
                    mock.patch.object(Path, "lstat", _fake_lstat),
                ):
                    report, sw = self._sweep(hours=999)

                self.assertEqual(report["removed"], 0)
                self.assertEqual(report["errors"], [])
                self.assertEqual(report["kept"], {"in_use": 1})
                self.assertTrue(sw._busy_unreadable)
                self.assertTrue(
                    any(r["pid"] == "2874980" and r["entry"] == "fd" for r in sw.unreadable_procs)
                )
                self.assertTrue(target.exists())
                for d in (session, parent, grandparent):
                    scratch.Sweep._remove(d)
                scratch.Sweep._remove(target)

    def test_falsifiable_controls_board_readable_exited_unreadable_and_pre_delete_mutation(self) -> None:
        orch_dir = self.repo / ".orchestrator"
        orch_dir.mkdir(exist_ok=True)
        state_file = orch_dir / "state.json"
        status_file = self.repo / "ai-status.json"
        control = self._spawn_idle_child()

        # 1. Valid board + live readable real process: open kept, closed reclaimed.
        open_entry = self._entry("ctrl-open")
        closed_entry = self._entry("ctrl-closed")
        state_file.write_text("{}", encoding="utf-8")
        status_file.write_text(
            json.dumps(
                {
                    "tasks": [
                        {"id": "OPEN-1", "status": "in_progress", "next": f"keep {open_entry}"},
                        {"id": "DONE-1", "status": "done", "next": f"drop {closed_entry}"},
                    ]
                }
            ),
            encoding="utf-8",
        )
        open_docs, other_docs = scratch.partition_status_documents(status_file.read_text(encoding="utf-8"))
        rep_board, sw_board = self._sweep(
            hours=999,
            open_documents=open_docs,
            documents=other_docs,
            proc=Path("/proc"),
            proc_entry_provider=lambda root: [root / str(control.pid)],
            state_file=state_file,
            status_file=status_file,
        )
        self.assertEqual(rep_board["removed"], 1)
        self.assertEqual(rep_board["kept"], {"open_task": 1})
        self.assertFalse(sw_board._busy_unreadable)
        self.assertTrue(open_entry.exists())
        self.assertFalse(closed_entry.exists())
        scratch.Sweep._remove(open_entry)

        # 2. Live readable real child holding cwd -> in_use (readable); after exit -> reclaimed.
        held_cwd = self._entry("ctrl-cwd")
        holder = self._spawn_idle_child(cwd=held_cwd)
        status_file.write_text("{}", encoding="utf-8")
        rep_live, sw_live = self._sweep(
            hours=999,
            proc=Path("/proc"),
            proc_entry_provider=lambda root: [root / str(control.pid), root / str(holder.pid)],
            state_file=state_file,
            status_file=status_file,
        )
        self.assertEqual(rep_live["removed"], 0)
        self.assertEqual(rep_live["kept"], {"in_use": 1})
        self.assertFalse(sw_live._busy_unreadable)
        self.assertTrue(held_cwd.exists())
        assert holder.stdin is not None
        holder.stdin.close()
        self.assertEqual(holder.wait(timeout=10), 0)
        rep_exited, sw_exited = self._sweep(
            hours=999,
            proc=Path("/proc"),
            proc_entry_provider=lambda root: [root / str(control.pid), root / str(holder.pid)],
            state_file=state_file,
            status_file=status_file,
        )
        self.assertEqual(rep_exited["removed"], 1)
        self.assertFalse(sw_exited._busy_unreadable)
        self.assertFalse(held_cwd.exists())

        # 3. Live real unreadable (PR_SET_DUMPABLE=0) child -> fail closed; after exit -> reclaimed.
        held_nd = self._entry("ctrl-nondump")
        nd_pid, nd_stop = _spawn_non_dumpable_child(held_nd / "file")
        try:
            rep_nd, sw_nd = self._sweep(
                hours=999,
                proc=Path("/proc"),
                proc_entry_provider=lambda root: [root / str(control.pid), root / str(nd_pid)],
                state_file=state_file,
                status_file=status_file,
            )
            self.assertEqual(rep_nd["removed"], 0)
            self.assertEqual(rep_nd["kept"], {"in_use": 1})
            self.assertTrue(sw_nd._busy_unreadable)
            self.assertTrue(any(r["pid"] == str(nd_pid) for r in sw_nd.unreadable_procs))
            self.assertTrue(held_nd.exists())
        finally:
            _stop_forked_child(nd_pid, nd_stop)
        rep_nd_after, sw_nd_after = self._sweep(
            hours=999,
            proc=Path("/proc"),
            proc_entry_provider=lambda root: [root / str(control.pid), root / str(nd_pid)],
            state_file=state_file,
            status_file=status_file,
        )
        self.assertEqual(rep_nd_after["removed"], 1)
        self.assertFalse(sw_nd_after._busy_unreadable)
        self.assertFalse(held_nd.exists())

        # 4. Pre-delete mutations: open ref added, run marked active, status file corrupted.
        run_path = scratch.apply_run_scratch_env({}, self.config, "run-mutate")
        assert run_path is not None
        (run_path / "artifact.txt").write_text("keep", encoding="utf-8")
        real_inspect = scratch.Sweep.inspect

        for mutation, expected_kept in (
            ("add_open_ref", "open_task"),
            ("mark_active_run", "active_run"),
            ("corrupt_status", "unreadable"),
        ):
            with self.subTest(mutation=mutation):
                state_file.write_text("{}", encoding="utf-8")
                status_file.write_text("{}", encoding="utf-8")
                mutated = False

                def _mutate_inspect(sweep_self, path: Path, cutoff: float):
                    nonlocal mutated
                    res = real_inspect(sweep_self, path, cutoff)
                    if not mutated and path == run_path:
                        mutated = True
                        if mutation == "add_open_ref":
                            status_file.write_text(
                                json.dumps(
                                    {"tasks": [{"id": "LATE", "status": "in_progress", "next": str(run_path)}]}
                                ),
                                encoding="utf-8",
                            )
                        elif mutation == "mark_active_run":
                            state_file.write_text(
                                json.dumps({"workers": {"run-mutate": {"status": "running"}}}),
                                encoding="utf-8",
                            )
                        else:
                            status_file.write_text("{corrupt-json", encoding="utf-8")
                    return res

                with mock.patch.object(scratch.Sweep, "inspect", _mutate_inspect):
                    rep_mut, _sw_mut = self._sweep(
                        hours=999,
                        proc=Path("/proc"),
                        proc_entry_provider=lambda root: [root / str(control.pid)],
                        state_file=state_file,
                        status_file=status_file,
                    )
                self.assertEqual(rep_mut["removed"], 0)
                self.assertEqual(rep_mut["kept"], {expected_kept: 1})
                self.assertTrue((run_path / "artifact.txt").exists())
        scratch.Sweep._remove(run_path)

        # 5. Unsaved git commit is kept within protected_idle_hours.
        state_file.write_text("{}", encoding="utf-8")
        status_file.write_text("{}", encoding="utf-8")
        unsaved = self.root / "ctrl-unsaved-git"
        _git(self.repo, "clone", "-q", str(self.repo), str(unsaved))
        _git(unsaved, "commit", "-q", "--allow-empty", "-m", "local only commit")
        rep_git, _sw_git = self._sweep(
            hours=30,
            proc=Path("/proc"),
            proc_entry_provider=lambda root: [root / str(control.pid)],
            state_file=state_file,
            status_file=status_file,
        )
        self.assertEqual(rep_git["removed"], 0)
        self.assertEqual(rep_git["kept"], {"unsaved_git": 1})
        self.assertTrue(unsaved.exists())

    def test_missing_or_malformed_status_and_state_files_refuse_cleanup_via_cli(self) -> None:
        victim = self._entry("must-survive")
        settings = dict(
            scratch.scratch_cleanup_settings(self.config),
            idle_hours=0,
            protected_idle_hours=0,
        )
        orch_dir = self.repo / ".orchestrator"
        orch_dir.mkdir(exist_ok=True)
        state_file = orch_dir / "state.json"
        status_file = self.repo / "ai-status.json"

        cases = (
            ("missing_status", "{}", None),
            ("malformed_status", "{}", "{not-json"),
            ("non_object_status", "{}", "[]"),
            ("missing_state", None, "{}"),
            ("malformed_state", "{not-json", "{}"),
            ("non_object_state", "[]", "{}"),
        )
        for label, state_content, status_content in cases:
            with self.subTest(case=label):
                report_dir = self.repo / f".orchestrator/report-{label}"
                if state_content is None:
                    state_file.unlink(missing_ok=True)
                else:
                    state_file.write_text(state_content, encoding="utf-8")
                if status_content is None:
                    status_file.unlink(missing_ok=True)
                else:
                    status_file.write_text(status_content, encoding="utf-8")
                res = subprocess.run(
                    [
                        sys.executable,
                        str(scratch.LAUNCHER),
                        "--settings", json.dumps(settings),
                        "--repo-root", str(self.repo),
                        "--state-file", str(state_file),
                        "--status-file", str(status_file),
                        "--report-dir", str(report_dir),
                        "--apply",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=30,
                )
                self.assertEqual(res.returncode, 1, f"{label}: expected failure, got {res.returncode}")
                report = json.loads((report_dir / "last-report.json").read_text(encoding="utf-8"))
                self.assertEqual(report["removed"], 0)
                self.assertGreaterEqual(report["error_count"], 1)
                self.assertTrue(victim.exists())

    def test_no_cli_flag_or_env_var_bypass_for_proc_protection(self) -> None:
        settings = dict(
            scratch.scratch_cleanup_settings(self.config),
            idle_hours=0,
            protected_idle_hours=0,
        )
        orch_dir = self.repo / ".orchestrator"
        orch_dir.mkdir(exist_ok=True)
        state_file = orch_dir / "state.json"
        status_file = self.repo / "ai-status.json"
        state_file.write_text("{}", encoding="utf-8")
        status_file.write_text("{}", encoding="utf-8")

        for bad_flag in ("--proc", "--proc-dir", "--ignore-unreadable", "--skip-proc"):
            with self.subTest(flag=bad_flag):
                res = subprocess.run(
                    [
                        sys.executable,
                        str(scratch.LAUNCHER),
                        "--settings", json.dumps(settings),
                        "--repo-root", str(self.repo),
                        "--state-file", str(state_file),
                        "--status-file", str(status_file),
                        bad_flag,
                        "/tmp/fake-proc",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=30,
                )
                self.assertEqual(res.returncode, 2)

        spec = importlib.util.spec_from_file_location("scratch_cleanup_cli_env_check", scratch.LAUNCHER)
        assert spec is not None and spec.loader is not None
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        observed: list[tuple[Path, object]] = []
        real_sweep = scratch.Sweep

        class _SpySweep(real_sweep):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                observed.append((self.proc, self._proc_entry_provider))

        env_overrides = {
            "SCRATCH_CLEANUP_PROC": str(self.proc),
            "SCRATCH_CLEANUP_IGNORE_UNREADABLE": "1",
            "SCRATCH_CLEANUP_SKIP_PROC": "1",
            "ORCH_SCRATCH_PROC": str(self.proc),
        }
        argv = [
            str(scratch.LAUNCHER),
            "--settings", json.dumps(settings),
            "--repo-root", str(self.repo),
            "--state-file", str(state_file),
            "--status-file", str(status_file),
        ]
        with (
            mock.patch.dict(os.environ, env_overrides, clear=False),
            mock.patch.object(sys, "argv", argv),
            mock.patch.object(cli.os, "nice", return_value=0),
            mock.patch.object(cli, "Sweep", _SpySweep),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            rc = cli.main()
        self.assertEqual(rc, 0)
        self.assertEqual(observed, [(Path("/proc"), None)])

    def test_probe_unreadable_procs_never_reads_environ_bytes(self) -> None:
        uid = os.getuid()
        fake_pid = self.proc / "4242"
        (fake_pid / "fd").mkdir(parents=True)
        (fake_pid / "cmdline").write_bytes(b"python3\x00app.py\x00")
        (fake_pid / "status").write_text(
            f"Name:\tpython3\nState:\tS (sleeping)\nPPid:\t1\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n",
            encoding="utf-8",
        )
        env_path = fake_pid / "environ"
        maps_path = fake_pid / "maps"
        env_path.write_bytes(b"SECRET_TOKEN=must-never-be-read\x00")
        maps_path.write_bytes(b"7f000000-7f001000 r--p 00000000 00:00 0\n")

        real_open = open
        real_read_bytes = Path.read_bytes

        class _NoReadFile:
            def __init__(self, inner, path: Path) -> None:
                self._inner = inner
                self._path = path

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return self._inner.__exit__(*exc)

            def read(self, *args, **kwargs):
                raise AssertionError(f"probe_unreadable_procs must not read bytes from {self._path}")

            def readline(self, *args, **kwargs):
                raise AssertionError(f"probe_unreadable_procs must not read lines from {self._path}")

        def _guarded_open(file, *args, **kwargs):
            handle = real_open(file, *args, **kwargs)
            p = Path(os.fspath(file))
            if p in (env_path, maps_path):
                return _NoReadFile(handle, p)
            return handle

        def _guarded_read_bytes(path_self: Path, *args, **kwargs):
            if path_self in (env_path, maps_path):
                raise AssertionError(f"probe_unreadable_procs must not call read_bytes on {path_self}")
            return real_read_bytes(path_self, *args, **kwargs)

        with (
            mock.patch("builtins.open", _guarded_open),
            mock.patch.object(Path, "read_bytes", _guarded_read_bytes),
        ):
            result = scratch.Sweep.probe_unreadable_procs(self.proc, uid=uid)
        self.assertIsInstance(result, tuple)
        self.assertNotIn("SECRET_TOKEN", json.dumps(result))

    def test_real_host_proc_diagnostic_probe_matches_actual_cli_subprocess_behavior(self) -> None:
        victim = self._entry("host-probe-victim")
        orch_dir = self.repo / ".orchestrator"
        orch_dir.mkdir(exist_ok=True)
        state_file = orch_dir / "state.json"
        status_file = self.repo / "ai-status.json"
        report_dir = orch_dir / "probe-report"
        state_file.write_text("{}", encoding="utf-8")
        status_file.write_text("{}", encoding="utf-8")
        settings = dict(
            scratch.scratch_cleanup_settings(self.config),
            idle_hours=0,
            protected_idle_hours=0,
        )
        host_unreadable = scratch.Sweep.probe_unreadable_procs(Path("/proc"))
        res = subprocess.run(
            [
                sys.executable,
                str(scratch.LAUNCHER),
                "--settings", json.dumps(settings),
                "--repo-root", str(self.repo),
                "--state-file", str(state_file),
                "--status-file", str(status_file),
                "--report-dir", str(report_dir),
                "--apply",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        report = json.loads((report_dir / "last-report.json").read_text(encoding="utf-8"))
        if host_unreadable:
            self.assertEqual(report["removed"], 0)
            self.assertEqual(report["kept"], {"in_use": 1})
            self.assertTrue(victim.exists())
        else:
            self.assertEqual(report["removed"], 1)
            self.assertFalse(victim.exists())


if __name__ == "__main__":
    unittest.main()
