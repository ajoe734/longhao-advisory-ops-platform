#!/usr/bin/env python3
"""Acceptance tests for reclaiming worker scratch space.

/tmp filled three development hosts because nothing in the supervisor owned
it. The cases that matter are the ways a sweep does damage: deleting what a
live process, an active run or a registered worktree still uses, or deleting
commits that exist nowhere else.
"""
from __future__ import annotations

import ctypes
import fcntl
import errno
import getpass
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from common import apply_worker_unit_env
from control_plane.infra import scratch_cleanup as scratch

GIT_ENV = {
    **{key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, env=GIT_ENV)


class ScratchCase(unittest.TestCase):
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
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "seed")
        # Entries are created now; the clock moves instead, because a ctime
        # cannot be set back and the sweep honours ctime.
        self.offset = 0.0
        real = time.time
        patcher = mock.patch.object(scratch.time, "time", lambda: real() + self.offset)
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

    def entry(self, name: str) -> Path:
        path = self.root / name
        path.mkdir(parents=True)
        (path / "file").write_text("x" * 128, encoding="utf-8")
        return path

    def sweep(
        self,
        *,
        hours: float = 30.0,
        state=None,
        documents=(),
        open_documents=(),
        apply=True,
        expect_errors: bool = False,
        proc_entry_provider=None,
        **settings,
    ):
        self.offset = hours * 3600.0
        self.config["supervisor"]["scratch_cleanup"].update(settings)
        sweep = scratch.Sweep(
            scratch.scratch_cleanup_settings(self.config),
            repo_root=self.repo,
            state=state or {},
            documents=documents,
            open_documents=open_documents,
            apply=apply,
            proc=self.proc,
            report_dir=self.report_dir,
            _proc_entry_provider=proc_entry_provider,
        )
        report = sweep.run()
        self._last_sweep = sweep
        if not expect_errors:
            self.assertEqual(report["errors"], [])
        return report

    def spawn_idle_control_child(self) -> subprocess.Popen:
        child = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stdin.read()"],
            cwd=str(self.repo.parent),
            stdin=subprocess.PIPE,
        )

        def _cleanup_child() -> None:
            if child.stdin is not None and not child.stdin.closed:
                child.stdin.close()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=10)

        self.addCleanup(_cleanup_child)
        return child

    def spawn_non_dumpable_control_child(self, target: Path | None = None):
        held_target = target if target is not None else self.repo / ".git/HEAD"
        r_ready, w_ready = os.pipe()
        r_stop, w_stop = os.pipe()
        pid = os.fork()
        if pid == 0:
            try:
                os.close(r_ready)
                os.close(w_stop)
                held = os.open(str(held_target), os.O_RDONLY)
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
            except OSError:
                pass
            try:
                os.close(w_stop)
            except OSError:
                pass
            os.waitpid(pid, 0)
            raise AssertionError(f"prctl(PR_SET_DUMPABLE, 0) failed: {msg!r}")

        stopped = False

        def _stop() -> None:
            nonlocal stopped
            if stopped:
                return
            stopped = True
            try:
                os.write(w_stop, b"x")
            except OSError:
                pass
            try:
                os.close(w_stop)
            except OSError:
                pass
            os.waitpid(pid, 0)

        self.addCleanup(_stop)
        return pid, _stop

    @staticmethod
    def controlled_real_proc_provider(pids_fn):
        def _provider(proc_root: Path) -> list[Path]:
            return [proc_root / str(pid) for pid in pids_fn()]

        return _provider

    def run_cli_in_controlled_proc(
        self,
        argv: list[str],
        *,
        proc_entry_provider,
    ) -> tuple[int, str, str]:
        spec = importlib.util.spec_from_file_location("scratch_cleanup_cli_controlled", scratch.LAUNCHER)
        assert spec is not None and spec.loader is not None
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        real_sweep = scratch.Sweep

        class _ControlledSweep(real_sweep):
            def __init__(self, *args, **kwargs):
                kwargs.setdefault("_proc_entry_provider", proc_entry_provider)
                super().__init__(*args, **kwargs)

        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with (
            mock.patch.object(sys, "argv", argv),
            mock.patch.object(cli.os, "nice", return_value=0),
            mock.patch.object(cli, "Sweep", _ControlledSweep),
            redirect_stdout(stdout_buf),
            redirect_stderr(stderr_buf),
        ):
            exit_code = cli.main()
        return exit_code, stdout_buf.getvalue(), stderr_buf.getvalue()


class SweepTests(ScratchCase):
    def test_idle_entry_is_removed_and_reported(self) -> None:
        path = self.entry("round-1")
        loose = self.root / "notes.txt"
        loose.write_text("x", encoding="utf-8")
        report = self.sweep()
        self.assertFalse(path.exists() or loose.exists())
        self.assertEqual(report["removed"], 2)
        self.assertGreater(report["bytes"], 0)

    def test_recent_entry_is_kept(self) -> None:
        path = self.entry("round-1")
        self.assertEqual(self.sweep(hours=23)["kept"], {"recent": 1})
        self.assertTrue(path.exists())

    def test_old_mtimes_from_an_unpacked_archive_do_not_make_it_idle(self) -> None:
        path = self.entry("unpacked")
        for item in (path / "file", path):
            os.utime(item, (1, 1))
        self.assertEqual(self.sweep(hours=1)["kept"], {"recent": 1})

    def test_dry_run_reports_without_deleting(self) -> None:
        path = self.entry("round-1")
        report = self.sweep(apply=False)
        self.assertEqual((report["removed"], report["applied"]), (1, False))
        self.assertTrue(path.exists())

    def test_thresholds_come_from_the_config(self) -> None:
        path = self.entry("round-1")
        self.sweep(hours=30, idle_hours=48)
        self.assertTrue(path.exists())
        self.sweep(hours=30, idle_hours=24, exclude=["round-*"])
        self.assertTrue(path.exists())

    def test_excluded_names_and_special_files_are_kept(self) -> None:
        names = ("claude-1001", ".X11-unix", "tmux-1001", "repo-worktree-archive", "refresh.lock")
        paths = [self.entry(name) for name in names]
        fifo = self.root / "pipe"
        os.mkfifo(fifo)
        self.assertEqual(self.sweep(hours=999)["removed"], 0)
        self.assertTrue(all(path.exists() for path in [*paths, fifo]))

    def test_named_worker_copies_are_not_mistaken_for_the_cli_session_store(self) -> None:
        path = self.entry("claude-pax-sms-review")
        self.sweep()
        self.assertFalse(path.exists())

    def test_entries_used_by_a_process_are_kept(self) -> None:
        process = self.proc / "4242"
        (process / "fd").mkdir(parents=True)
        for name in ("by-cwd", "by fd", "by-argv", "by-env"):
            self.entry(name)
        (process / "cwd").symlink_to(self.root / "by-cwd")
        (process / "fd" / "3").symlink_to(self.root / "by fd" / "file")
        (process / "cmdline").write_bytes(b"node\0" + str(self.root / "by-argv/x.js").encode() + b"\0")
        (process / "environ").write_bytes(b"TMPDIR=" + str(self.root / "by-env").encode() + b"\0A=b\0")
        self.assertEqual(self.sweep(hours=999)["kept"], {"in_use": 4})

    def test_real_process_table_is_understood(self) -> None:
        path = self.entry("live")
        control = self.spawn_idle_control_child()
        child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], cwd=path, stdin=subprocess.PIPE)
        self.addCleanup(lambda: (child.stdin.close() if child.stdin and not child.stdin.closed else None, child.wait(timeout=10)))
        self.proc = Path("/proc")
        provider = self.controlled_real_proc_provider(lambda: [control.pid, child.pid])
        self.assertEqual(self.sweep(hours=999, proc_entry_provider=provider)["kept"], {"in_use": 1})
        self.assertFalse(self._last_sweep._busy_unreadable)
        self.assertTrue(path.exists())
        assert child.stdin is not None
        child.stdin.close()
        self.assertEqual(child.wait(timeout=10), 0)
        after = self.sweep(hours=999, proc_entry_provider=provider)
        self.assertEqual(after["removed"], 1)
        self.assertFalse(self._last_sweep._busy_unreadable)
        self.assertFalse(path.exists())

    def test_registered_worktree_is_kept_however_old(self) -> None:
        nested = self.root / "holder" / "tree"
        git(self.repo, "worktree", "add", "-q", "--detach", str(nested))
        self.assertEqual(self.sweep(hours=9999)["removed"], 0)
        self.assertTrue(nested.exists())

    def test_worktree_of_another_repository_is_kept(self) -> None:
        other = self.repo.parent / "other"
        git(self.repo, "clone", "-q", str(self.repo), str(other))
        git(other, "worktree", "add", "-q", "--detach", str(self.root / "tree"))
        self.assertEqual(self.sweep(hours=9999)["kept"], {"git_worktree": 1})

    def test_unreadable_worktree_list_stops_the_sweep(self) -> None:
        path = self.entry("round-1")
        (self.repo / ".git" / "HEAD").unlink()
        with self.assertRaises(RuntimeError):
            self.sweep()
        self.assertTrue(path.exists())

    def test_unsaved_git_work_gets_the_longer_period(self) -> None:
        clone = self.root / "clone"
        git(self.repo, "clone", "-q", str(self.repo), str(clone))
        dirty = self.root / "dirty"
        git(self.repo, "clone", "-q", str(self.repo), str(dirty))
        (dirty / "new.txt").write_text("x", encoding="utf-8")
        ahead = self.root / "ahead"
        git(self.repo, "clone", "-q", str(self.repo), str(ahead))
        git(ahead, "commit", "-q", "--allow-empty", "-m", "local only")
        self.assertEqual(self.sweep(hours=30)["kept"], {"unsaved_git": 2})
        self.assertFalse(clone.exists())
        self.assertEqual(self.sweep(hours=80)["removed"], 2)

    def test_path_mentioned_by_the_board_gets_the_longer_period(self) -> None:
        path = self.entry("evidence")
        note = json.dumps({"next": f"see {path}/file."})
        self.assertEqual(self.sweep(hours=30, documents=[note])["kept"], {"mentioned": 1})
        self.assertEqual(self.sweep(hours=80, documents=[note])["removed"], 1)

    def test_symlink_is_removed_without_touching_its_target(self) -> None:
        target = self.repo.parent / "target"
        target.mkdir()
        (target / "keep").write_text("x", encoding="utf-8")
        (self.root / "link").symlink_to(target)
        self.assertEqual(self.sweep()["removed"], 1)
        self.assertTrue((target / "keep").exists())

    def test_read_only_directories_are_removed(self) -> None:
        path = self.entry("modcache")
        path.chmod(0o500)
        self.sweep()
        self.assertFalse(path.exists())

    def test_an_entry_that_cannot_be_removed_does_not_stop_the_sweep(self) -> None:
        """A container leaves files of another account: the entry's own rmdir then fails."""
        stuck, later = self.entry("stuck"), self.entry("later")
        os.utime(stuck, (1, 1))  # The sweep starts with the oldest.
        real = os.rmdir

        def rmdir(path, *args, **kwargs):
            if os.fspath(path) == str(stuck):
                raise OSError(errno.ENOTEMPTY, "Directory not empty", str(stuck))
            return real(path, *args, **kwargs)

        with mock.patch.object(os, "rmdir", rmdir):
            report = self.sweep(expect_errors=True)
        self.assertEqual((report["removed"], report["kept"]), (1, {"failed": 1}))
        self.assertIn("not fully removed", report["errors"][0])
        self.assertEqual((stuck.exists(), later.exists()), (True, False))

    def test_newest_pytest_runs_are_kept(self) -> None:
        base = f"pytest-of-{getpass.getuser()}"
        for number in (1, 2, 9, 10, 11):
            self.entry(f"{base}/pytest-{number}")
        self.assertEqual(self.sweep(hours=30)["removed"], 2)
        left = sorted(path.name for path in (self.root / base).iterdir())
        self.assertEqual(left, ["pytest-10", "pytest-11", "pytest-9"])

    def test_run_out_of_time_is_reported(self) -> None:
        path = self.entry("round-1")
        self.assertTrue(self.sweep(max_runtime_seconds=0)["truncated"])
        self.assertTrue(path.exists())

    def test_root_that_holds_the_repository_or_home_is_refused(self) -> None:
        for root in ("/", str(self.repo.parent), str(self.repo), str(Path.home())):
            with self.subTest(root=root), self.assertRaises(RuntimeError):
                self.sweep(root=root)

    def test_path_mentioned_with_cjk_or_trailing_punctuation_is_protected(self) -> None:
        names = ("m08mut.FYOQ", "rev13.pQ3a", "cat13", "ux5dec10", "evidence")
        paths = [self.entry(name) for name in names]
        note = json.dumps(
            {
                "a": f"{self.root}/m08mut.FYOQ（295M）",
                "b": f"{self.root}/rev13.pQ3a。",
                "c": f"{self.root}/cat13，不在倉庫內。",
                "d": f"{self.root}/ux5dec10）",
                "e": f"see {self.root}/evidence.",
            },
            ensure_ascii=False,
        )
        report = self.sweep(hours=30, documents=[note])
        self.assertEqual(report["kept"], {"mentioned": 5})
        self.assertEqual(report["removed"], 0)
        self.assertTrue(all(path.exists() for path in paths))

    def test_registered_worktree_with_spaces_is_kept(self) -> None:
        nested = self.root / "my worktree" / "tree"
        git(self.repo, "worktree", "add", "-q", "--detach", str(nested))
        self.offset = 9999 * 3600.0
        sweep = scratch.Sweep(
            scratch.scratch_cleanup_settings(self.config),
            repo_root=self.repo,
            state={},
            apply=True,
            proc=self.proc,
        )
        self.assertIn("my worktree", sweep.busy())
        report = sweep.run()
        self.assertEqual(report["removed"], 0)
        self.assertTrue(nested.exists())

    def test_unsaved_git_detects_stashed_changes(self) -> None:
        stashed = self.root / "stashed"
        git(self.repo, "clone", "-q", str(self.repo), str(stashed))
        (stashed / "wip.txt").write_text("unsaved", encoding="utf-8")
        git(stashed, "stash", "push", "-u", "-m", "wip")
        report = self.sweep(hours=30)
        self.assertEqual(report["kept"], {"unsaved_git": 1})
        self.assertTrue(stashed.exists())

    def test_gitignored_files_do_not_mark_clean_clone_as_unsaved(self) -> None:
        ignored = self.root / "ignored_only"
        git(self.repo, "clone", "-q", str(self.repo), str(ignored))
        exclude = ignored / ".git" / "info" / "exclude"
        exclude.write_text("*.cache\n", encoding="utf-8")
        (ignored / "build.cache").write_text("x", encoding="utf-8")
        report = self.sweep(hours=30)
        self.assertEqual(report["removed"], 1)
        self.assertFalse(ignored.exists())

    def test_unsaved_git_and_linked_worktree_detected_at_depth_four_or_deeper(self) -> None:
        deep_unsaved = self.root / "top1" / "a" / "b" / "c" / "d"
        deep_unsaved.parent.mkdir(parents=True)
        git(self.repo, "clone", "-q", str(self.repo), str(deep_unsaved))
        git(deep_unsaved, "commit", "-q", "--allow-empty", "-m", "local only")

        other = self.repo.parent / "other_deep"
        git(self.repo, "clone", "-q", str(self.repo), str(other))
        deep_wt = self.root / "top2" / "a" / "b" / "c" / "d"
        deep_wt.parent.mkdir(parents=True)
        git(other, "worktree", "add", "-q", "--detach", str(deep_wt))

        report = self.sweep(hours=30)
        self.assertEqual(report["kept"], {"unsaved_git": 1, "git_worktree": 1})
        self.assertTrue((self.root / "top1").exists())
        self.assertTrue((self.root / "top2").exists())

    def test_pre_delete_busy_check_refreshes_within_30s_cache_window(self) -> None:
        self.entry("aaa-first")
        target = self.entry("zzz-target")
        self.offset = 30 * 3600.0
        sweep = scratch.Sweep(
            scratch.scratch_cleanup_settings(self.config),
            repo_root=self.repo,
            state={},
            apply=True,
            proc=self.proc,
        )
        # Warm the 30s busy() cache while target is not referenced by any process.
        self.assertNotIn("zzz-target", sweep.busy())
        process = self.proc / "9999"
        process.mkdir(parents=True)
        (process / "cwd").symlink_to(target)
        sweep.consider(target, "zzz-target", 24.0)
        self.assertTrue(target.exists())
        self.assertEqual(sweep.kept.get("in_use"), 1)

    def test_depth_zero_mountpoint_is_kept_without_deleting_contents(self) -> None:
        mounted = self.entry("mounted-vol")
        root_dev = self.root.lstat().st_dev
        mounted_dev = root_dev + 999
        real_lstat = Path.lstat
        real_scandir = os.scandir

        def fake_stat(info: os.stat_result) -> SimpleNamespace:
            return SimpleNamespace(
                st_dev=mounted_dev,
                st_mode=info.st_mode,
                st_uid=info.st_uid,
                st_mtime=info.st_mtime,
                st_ctime=info.st_ctime,
                st_blocks=info.st_blocks,
            )

        def is_in_mounted(p: Path) -> bool:
            return p == mounted or mounted in p.parents

        def wrapped_lstat(path_self: Path, *args, **kwargs):
            info = real_lstat(path_self, *args, **kwargs)
            return fake_stat(info) if is_in_mounted(path_self) else info

        class _EntryProxy:
            def __init__(self, entry: os.DirEntry) -> None:
                self._entry = entry
                self.name = entry.name
                self.path = entry.path

            def stat(self, *, follow_symlinks: bool = True):
                info = self._entry.stat(follow_symlinks=follow_symlinks)
                return fake_stat(info) if is_in_mounted(Path(self._entry.path)) else info

            def __getattr__(self, attr: str):
                return getattr(self._entry, attr)

        class _ScanProxy:
            def __init__(self, it) -> None:
                self._it = it

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self._it.close()

            def __iter__(self):
                for item in self._it:
                    yield _EntryProxy(item)

        def wrapped_scandir(path="."):
            return _ScanProxy(real_scandir(path))

        self.offset = 30 * 3600.0
        sweep = scratch.Sweep(
            scratch.scratch_cleanup_settings(self.config),
            repo_root=self.repo,
            state={},
            apply=True,
            proc=self.proc,
        )
        with mock.patch.object(Path, "lstat", wrapped_lstat), mock.patch.object(
            scratch.os, "scandir", wrapped_scandir
        ):
            report = sweep.run()
        self.assertEqual(report["kept"], {"mount": 1})
        self.assertEqual(report["removed"], 0)
        self.assertTrue((mounted / "file").exists())

    def test_same_device_bind_mount_from_mountinfo_is_kept(self) -> None:
        bind0 = self.entry("bind0")
        bind1 = self.entry("holder/bind1")
        bind_space = self.entry("bind space")
        self_proc = self.proc / "self"
        self_proc.mkdir(parents=True)
        lines = []
        for idx, target in enumerate((bind0, bind1, bind_space), start=100):
            escaped = str(target).replace(" ", r"\040")
            lines.append(f"{idx} 27 8:1 /src {escaped} rw,relatime - ext4 /dev/root rw\n")
        (self_proc / "mountinfo").write_text("".join(lines), encoding="utf-8")

        report = self.sweep(hours=999)
        self.assertEqual(report["kept"], {"mount": 3})
        self.assertEqual(report["removed"], 0)
        self.assertTrue((bind0 / "file").exists())
        self.assertTrue((bind1 / "file").exists())
        self.assertTrue((bind_space / "file").exists())

    def test_nested_symlink_inside_read_only_dir_does_not_touch_target(self) -> None:
        outside = self.repo.parent / "outside_target"
        outside.mkdir()
        (outside / "keep").write_text("safe", encoding="utf-8")
        d = self.entry("ro-with-link")
        sub = d / "sub"
        sub.mkdir()
        (sub / "link").symlink_to(outside)
        sub.chmod(0o500)
        d.chmod(0o500)
        self.sweep()
        self.assertFalse(d.exists())
        self.assertTrue((outside / "keep").exists())

    def test_other_user_owned_entry_is_skipped(self) -> None:
        foreign = self.entry("other-user")
        self.offset = 999 * 3600.0
        sweep = scratch.Sweep(
            scratch.scratch_cleanup_settings(self.config),
            repo_root=self.repo,
            state={},
            apply=True,
            proc=self.proc,
        )
        sweep.uid = os.getuid() + 1
        report = sweep.run()
        self.assertEqual(report["removed"], 0)
        self.assertTrue(foreign.exists())

    def test_open_task_referenced_path_never_expires_while_closed_task_expires(self) -> None:
        open_statuses = ("backlog", "todo", "in_progress", "review", "acceptance", "blocked")
        open_paths = {s: self.entry(f"open-{s}") for s in open_statuses}
        handoff_open = self.entry("open-handoff")
        blocker_open = self.entry("open-blocker")
        closed_task_path = self.entry("closed-task-only")
        closed_handoff_path = self.entry("closed-handoff-only")
        closed_blocker_path = self.entry("closed-blocker-only")
        done_task_pending_handoff = self.entry("done-task-handoff")

        status_payload = {
            "tasks": [
                *[{"id": f"T-{s}", "status": s, "next": f"see {p}"} for s, p in open_paths.items()],
                {"id": "T-done", "status": "done", "next": f"old {closed_task_path}"},
            ],
            "handoffs": [
                {"id": "H-open", "task_id": "T-in_progress", "status": "pending", "note": f"{handoff_open}"},
                {"id": "H-done", "task_id": "T-in_progress", "status": "done", "note": f"{closed_handoff_path}"},
                {"id": "H-done-task", "task_id": "T-done", "status": "pending", "note": f"{done_task_pending_handoff}"},
            ],
            "blockers": [
                {"id": "B-open", "status": "open", "note": f"{blocker_open}"},
                {"id": "B-res", "status": "resolved", "note": f"{closed_blocker_path}"},
            ],
        }
        open_docs, other_docs = scratch.partition_status_documents(json.dumps(status_payload, ensure_ascii=False))

        r30 = self.sweep(hours=30, documents=other_docs, open_documents=open_docs)
        self.assertEqual(r30["removed"], 0)
        self.assertEqual(r30["kept"], {"open_task": 8, "mentioned": 4})

        r9999 = self.sweep(hours=9999, documents=other_docs, open_documents=open_docs)
        self.assertEqual(r9999["removed"], 4)
        self.assertEqual(r9999["kept"], {"open_task": 8})
        for p in (*open_paths.values(), handoff_open, blocker_open):
            self.assertTrue(p.exists(), f"expected open-task path to survive: {p}")
        for p in (closed_task_path, closed_handoff_path, closed_blocker_path, done_task_pending_handoff):
            self.assertFalse(p.exists(), f"expected closed-only path to expire: {p}")

        # Clean up part-1 open-task directories before running the isolated CLI check.
        for p in (*open_paths.values(), handoff_open, blocker_open):
            scratch.Sweep._remove(p)

        # End-to-end via bin/scratch-cleanup.py CLI
        cli_open = self.entry("cli-open-ref")
        cli_closed = self.entry("cli-closed-ref")
        (self.repo / ".orchestrator").mkdir(exist_ok=True)
        (self.repo / ".orchestrator/state.json").write_text("{}", encoding="utf-8")
        (self.repo / "ai-status.json").write_text(
            json.dumps(
                {
                    "tasks": [
                        {"id": "OPEN-CLI", "status": "in_progress", "next": f"keep {cli_open}"},
                        {"id": "DONE-CLI", "status": "done", "next": f"old {cli_closed}"},
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        cli_report_dir = self.repo / ".orchestrator/scratch-cleanup"
        settings = dict(
            scratch.scratch_cleanup_settings(self.config),
            idle_hours=0,
            protected_idle_hours=0,
        )
        control = self.spawn_idle_control_child()
        cli_argv = [
            str(scratch.LAUNCHER),
            "--settings", json.dumps(settings),
            "--repo-root", str(self.repo),
            "--state-file", str(self.repo / ".orchestrator/state.json"),
            "--status-file", str(self.repo / "ai-status.json"),
            "--report-dir", str(cli_report_dir),
            "--apply",
        ]
        rc_ctrl, _stdout_ctrl, stderr_ctrl = self.run_cli_in_controlled_proc(
            cli_argv,
            proc_entry_provider=self.controlled_real_proc_provider(lambda: [control.pid]),
        )
        self.assertEqual(rc_ctrl, 0, stderr_ctrl)
        cli_report = json.loads((cli_report_dir / "last-report.json").read_text(encoding="utf-8"))
        self.assertEqual(cli_report["kept"].get("open_task"), 1)
        self.assertEqual(cli_report["removed"], 1)
        self.assertTrue(cli_open.exists())
        self.assertFalse(cli_closed.exists())
        scratch.Sweep._remove(cli_open)

        # Unmodified CLI subprocess against real host /proc
        cli_sub_open = self.entry("cli-sub-open-ref")
        cli_sub_closed = self.entry("cli-sub-closed-ref")
        (self.repo / "ai-status.json").write_text(
            json.dumps(
                {
                    "tasks": [
                        {"id": "OPEN-CLI-SUB", "status": "in_progress", "next": f"keep {cli_sub_open}"},
                        {"id": "DONE-CLI-SUB", "status": "done", "next": f"old {cli_sub_closed}"},
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        cli_sub_report_dir = self.repo / ".orchestrator/scratch-cleanup-sub"
        _nd_pid, stop_nd = self.spawn_non_dumpable_control_child()
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    str(scratch.LAUNCHER),
                    "--settings", json.dumps(settings),
                    "--repo-root", str(self.repo),
                    "--state-file", str(self.repo / ".orchestrator/state.json"),
                    "--status-file", str(self.repo / "ai-status.json"),
                    "--report-dir", str(cli_sub_report_dir),
                    "--apply",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
        finally:
            stop_nd()
        self.assertEqual(result.returncode, 0, result.stderr)
        sub_report = json.loads((cli_sub_report_dir / "last-report.json").read_text(encoding="utf-8"))
        self.assertEqual(sub_report["removed"], 0)
        self.assertEqual(sub_report["kept"], {"in_use": 2})
        self.assertTrue(cli_sub_open.exists())
        self.assertTrue(cli_sub_closed.exists())

    def test_expired_unsaved_git_is_archived_verified_and_restorable(self) -> None:
        (self.repo / "tracked.txt").write_text("line1\nline2\n", encoding="utf-8")
        (self.repo / "delete-me.txt").write_text("gone\n", encoding="utf-8")
        (self.repo / "partial.txt").write_text("base\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "base files")

        work = self.root / "full-unsaved"
        git(self.repo, "clone", "-q", str(self.repo), str(work))

        # Local-only commit on main + local-only branch commit.
        (work / "local-main.txt").write_text("main-local\n", encoding="utf-8")
        git(work, "add", "local-main.txt")
        git(work, "commit", "-q", "-m", "local main commit")
        git(work, "checkout", "-q", "-b", "feature/local-only")
        (work / "branch.txt").write_text("branch-local\n", encoding="utf-8")
        git(work, "add", "branch.txt")
        git(work, "commit", "-q", "-m", "local branch commit")
        git(work, "checkout", "-q", "main")

        # Two stashes including untracked file (-u).
        (work / "tracked.txt").write_text("stash-one\n", encoding="utf-8")
        git(work, "stash", "push", "-m", "stash-tracked")
        (work / "tracked.txt").write_text("stash-two\n", encoding="utf-8")
        (work / "stash-untracked.txt").write_text("stash-u-data\n", encoding="utf-8")
        git(work, "stash", "push", "-u", "-m", "stash-with-untracked")

        # Staged changes (new, modified, deleted) + unstaged changes + partially staged file.
        (work / "staged-new.txt").write_text("new-staged\n", encoding="utf-8")
        git(work, "add", "staged-new.txt")
        (work / "partial.txt").write_text("staged-version\n", encoding="utf-8")
        git(work, "add", "partial.txt")
        (work / "partial.txt").write_text("unstaged-version\n", encoding="utf-8")
        (work / "delete-me.txt").unlink()
        git(work, "rm", "-q", "delete-me.txt")
        (work / "tracked.txt").write_text("unstaged-edit\n", encoding="utf-8")

        # Untracked files: text, binary, nested dir, symlink, Unicode filename.
        (work / "untracked.txt").write_text("hello untracked\n", encoding="utf-8")
        (work / "untracked.bin").write_bytes(b"\x00\x01\xffbinary\xfe")
        (work / "sub" / "nested").mkdir(parents=True)
        (work / "sub" / "nested" / "note.txt").write_text("deep\n", encoding="utf-8")
        (work / "note-link").symlink_to("untracked.txt")
        (work / "中文報告.txt").write_text("內容\n", encoding="utf-8")

        def capture(repo: Path) -> dict[str, object]:
            def out(*args: str) -> bytes:
                return subprocess.run(
                    ["git", "-c", "core.quotepath=false", "-C", str(repo), *args],
                    check=True,
                    capture_output=True,
                    env=GIT_ENV,
                ).stdout

            return {
                "head": out("rev-parse", "HEAD"),
                "refs": out("for-each-ref", "--format=%(refname) %(objectname)"),
                "local_commits": out("log", "--oneline", "HEAD", "--branches", "--not", "--remotes"),
                "stash_list": out("stash", "list", "--format=%gd:%H:%P"),
                "stash0_patch": out("stash", "show", "-p", "--include-untracked", "stash@{0}"),
                "stash1_patch": out("stash", "show", "-p", "stash@{1}"),
                "staged": out("diff", "--cached", "--binary", "--full-index"),
                "unstaged": out("diff", "--binary", "--full-index"),
                "status": out("status", "--porcelain=v1", "-z", "-uall"),
            }

        before = capture(work)
        report = self.sweep(hours=80, apply=True)
        self.assertEqual(report["removed"], 1)
        self.assertEqual(report["archived"], 1)
        self.assertEqual(report["errors"], [])
        self.assertFalse(work.exists())

        entry = self._last_sweep.entries[0]
        archive_dir = Path(entry["archived_to"])
        self.assertTrue(archive_dir.is_dir())
        self.assertTrue(str(archive_dir).startswith(str(self.report_dir)))

        restore_dest = self.repo.parent / "restored-full"
        restored_repos = scratch.restore_git_archive(archive_dir, restore_dest)
        self.assertEqual(restored_repos, [restore_dest])
        after = capture(restore_dest)
        self.assertEqual(after, before)
        self.assertEqual((restore_dest / "untracked.txt").read_text(encoding="utf-8"), "hello untracked\n")
        self.assertEqual((restore_dest / "untracked.bin").read_bytes(), b"\x00\x01\xffbinary\xfe")
        self.assertEqual((restore_dest / "sub" / "nested" / "note.txt").read_text(encoding="utf-8"), "deep\n")
        self.assertEqual(os.readlink(restore_dest / "note-link"), "untracked.txt")
        self.assertEqual((restore_dest / "中文報告.txt").read_text(encoding="utf-8"), "內容\n")

    def test_expired_unborn_head_and_nested_unsaved_git_archive_and_restore(self) -> None:
        unborn = self.root / "unborn-repo"
        unborn.mkdir()
        git(unborn, "init", "-q", "-b", "main")
        (unborn / "staged.txt").write_text("first\n", encoding="utf-8")
        git(unborn, "add", "staged.txt")
        (unborn / "loose.txt").write_text("loose\n", encoding="utf-8")

        deep = self.root / "deep-top" / "a" / "b" / "c" / "d"
        deep.parent.mkdir(parents=True)
        git(self.repo, "clone", "-q", str(self.repo), str(deep))
        git(deep, "commit", "-q", "--allow-empty", "-m", "deep local commit")

        report = self.sweep(hours=80, apply=True)
        self.assertEqual(report["removed"], 2)
        self.assertEqual(report["archived"], 2)
        self.assertFalse(unborn.exists())
        self.assertFalse((self.root / "deep-top").exists())

        by_name = {item["name"]: Path(item["archived_to"]) for item in self._last_sweep.entries}
        r_unborn = self.repo.parent / "restored-unborn"
        scratch.restore_git_archive(by_name["unborn-repo"], r_unborn)
        self.assertEqual((r_unborn / "staged.txt").read_text(encoding="utf-8"), "first\n")
        self.assertEqual((r_unborn / "loose.txt").read_text(encoding="utf-8"), "loose\n")
        staged_diff = subprocess.run(
            ["git", "-C", str(r_unborn), "diff", "--cached", "--name-only"],
            check=True,
            capture_output=True,
            text=True,
            env=GIT_ENV,
        ).stdout.strip()
        self.assertEqual(staged_diff, "staged.txt")

        r_deep = self.repo.parent / "restored-deep"
        restored_paths = scratch.restore_git_archive(by_name["deep-top"], r_deep)
        self.assertEqual(restored_paths, [r_deep / "a" / "b" / "c" / "d"])
        log_out = subprocess.run(
            ["git", "-C", str(restored_paths[0]), "log", "--oneline", "-1"],
            check=True,
            capture_output=True,
            text=True,
            env=GIT_ENV,
        ).stdout
        self.assertIn("deep local commit", log_out)

    def test_dry_run_expired_unsaved_git_does_not_archive_or_delete(self) -> None:
        ahead = self.root / "dry-ahead"
        git(self.repo, "clone", "-q", str(self.repo), str(ahead))
        git(ahead, "commit", "-q", "--allow-empty", "-m", "local only")
        report = self.sweep(hours=80, apply=False)
        self.assertEqual(report["removed"], 1)
        self.assertEqual(report["archived"], 0)
        self.assertTrue(ahead.exists())
        self.assertTrue(self._last_sweep.entries[0].get("requires_git_archive"))
        self.assertEqual(list(self.report_dir.iterdir()), [])

    def test_archive_failure_keeps_original_and_reports_reason(self) -> None:
        def make_unsaved(name: str) -> Path:
            p = self.root / name
            git(self.repo, "clone", "-q", str(self.repo), str(p))
            (p / "keep.txt").write_text("precious\n", encoding="utf-8")
            return p

        def assert_no_temp_dirs() -> None:
            archive_root = self.report_dir / scratch.ARCHIVE_DIR_NAME
            if archive_root.exists():
                leftovers = [
                    item.name
                    for item in archive_root.iterdir()
                    if item.name.startswith((".staging-", ".verify-"))
                ]
                self.assertEqual(leftovers, [])

        # 1. report_dir=None
        p1 = make_unsaved("fail-no-report-dir")
        self.offset = 80 * 3600.0
        sw_no_dir = scratch.Sweep(
            scratch.scratch_cleanup_settings(self.config),
            repo_root=self.repo,
            state={},
            apply=True,
            proc=self.proc,
            report_dir=None,
        )
        r1 = sw_no_dir.run()
        self.assertTrue((p1 / "keep.txt").exists())
        self.assertEqual(r1["removed"], 0)
        self.assertEqual(r1["kept"], {"archive_failed": 1})
        self.assertGreaterEqual(r1["error_count"], 1)
        self.assertTrue(any("report_dir" in e for e in r1["errors"]))
        scratch.Sweep._remove(p1)

        # 2. insufficient disk space
        p2 = make_unsaved("fail-low-space")
        usage = SimpleNamespace(total=1000, used=999, free=1)
        with mock.patch.object(scratch.shutil, "disk_usage", return_value=usage):
            r2 = self.sweep(hours=80, apply=True, expect_errors=True)
        self.assertTrue((p2 / "keep.txt").exists())
        self.assertEqual(r2["removed"], 0)
        self.assertEqual(r2["kept"], {"archive_failed": 1})
        self.assertTrue(any("insufficient disk space" in e for e in r2["errors"]))
        assert_no_temp_dirs()
        scratch.Sweep._remove(p2)

        # 3. tarball write failure
        p3 = make_unsaved("fail-tarball")
        with mock.patch.object(scratch, "_write_repo_tarball", side_effect=OSError("disk full")):
            r3 = self.sweep(hours=80, apply=True, expect_errors=True)
        self.assertTrue((p3 / "keep.txt").exists())
        self.assertEqual(r3["removed"], 0)
        self.assertEqual(r3["kept"], {"archive_failed": 1})
        self.assertTrue(any("disk full" in e for e in r3["errors"]))
        assert_no_temp_dirs()
        scratch.Sweep._remove(p3)

        # 4. restoration verification mismatch
        p4 = make_unsaved("fail-verify")
        real_snapshot = scratch._git_snapshot

        def tampered_snapshot(checkout: Path, *, expected_root: Path | None = None):
            snap = real_snapshot(checkout, expected_root=expected_root)
            if expected_root is not None:
                snap["status_sha256"] = "0" * 64
            return snap

        with mock.patch.object(scratch, "_git_snapshot", side_effect=tampered_snapshot):
            r4 = self.sweep(hours=80, apply=True, expect_errors=True)
        self.assertTrue((p4 / "keep.txt").exists())
        self.assertEqual(r4["removed"], 0)
        self.assertEqual(r4["kept"], {"archive_failed": 1})
        self.assertTrue(any("verification mismatch" in e for e in r4["errors"]))
        assert_no_temp_dirs()
        scratch.Sweep._remove(p4)

        # 5. corrupt git HEAD
        p5 = make_unsaved("fail-corrupt-git")
        (p5 / ".git" / "HEAD").write_text("garbage\n", encoding="utf-8")
        r5 = self.sweep(hours=80, apply=True, expect_errors=True)
        self.assertTrue((p5 / "keep.txt").exists())
        self.assertEqual(r5["removed"], 0)
        self.assertEqual(r5["kept"], {"archive_failed": 1})
        self.assertGreaterEqual(r5["error_count"], 1)
        assert_no_temp_dirs()

    def test_late_write_or_commit_during_archive_keeps_original_and_discards_archive(self) -> None:
        archive_root = self.report_dir / scratch.ARCHIVE_DIR_NAME
        real_restore = scratch.restore_git_archive
        real_inspect = scratch.Sweep.inspect

        def assert_no_archive_leftovers() -> None:
            if archive_root.exists():
                self.assertEqual(list(archive_root.iterdir()), [])

        for scenario in ("untracked_file", "local_commit", "late_mount"):
            with self.subTest(scenario=scenario):
                w = self.root / f"resumed-{scenario}"
                git(self.repo, "clone", "-q", str(self.repo), str(w))
                (w / "old.txt").write_text("old\n", encoding="utf-8")
                archived_once = False

                def restore_hook(archive_dir: Path, dest: Path):
                    nonlocal archived_once
                    archived_once = True
                    if scenario == "untracked_file":
                        time.sleep(0.02)
                        (w / "late.txt").write_text("unsaved work\n", encoding="utf-8")
                    elif scenario == "local_commit":
                        time.sleep(0.02)
                        git(w, "commit", "-q", "--allow-empty", "-m", "commit made during archive")
                    return real_restore(archive_dir, dest)

                def inspect_hook(sweep_self, path: Path, cutoff: float):
                    newest, size, repos, mounted = real_inspect(sweep_self, path, cutoff)
                    if scenario == "late_mount" and archived_once and path == w:
                        return newest, size, repos, True
                    return newest, size, repos, mounted

                with mock.patch.object(
                    scratch, "restore_git_archive", side_effect=restore_hook
                ), mock.patch.object(scratch.Sweep, "inspect", inspect_hook):
                    report = self.sweep(hours=80, apply=True)

                self.assertTrue(w.exists(), f"expected source to be kept for {scenario}")
                self.assertTrue((w / "old.txt").exists())
                self.assertEqual(report["removed"], 0)
                self.assertEqual(report["archived"], 0)
                self.assertEqual(report["errors"], [])
                if scenario == "late_mount":
                    self.assertEqual(report["kept"], {"mount": 1})
                else:
                    self.assertEqual(report["kept"], {"recent": 1})
                if scenario == "untracked_file":
                    self.assertEqual((w / "late.txt").read_text(encoding="utf-8"), "unsaved work\n")
                elif scenario == "local_commit":
                    log_out = subprocess.run(
                        ["git", "-C", str(w), "log", "--oneline", "-1"],
                        check=True,
                        capture_output=True,
                        text=True,
                        env=GIT_ENV,
                    ).stdout
                    self.assertIn("commit made during archive", log_out)
                assert_no_archive_leftovers()
                scratch.Sweep._remove(w)

    def test_more_than_ten_archive_failures_record_every_reason_in_daily_log(self) -> None:
        expected_names = {f"alt-{i:02d}" for i in range(12)}
        repos: list[Path] = []
        for name in sorted(expected_names):
            w = self.root / name
            git(self.repo, "clone", "-q", "--shared", str(self.repo), str(w))
            (w / "dirty.txt").write_text("d\n", encoding="utf-8")
            repos.append(w)

        report = self.sweep(hours=80, apply=True, expect_errors=True)
        self.assertEqual(report["removed"], 0)
        self.assertEqual(report["archived"], 0)
        self.assertEqual(report["kept"], {"archive_failed": 12})
        self.assertEqual(report["error_count"], 12)
        self.assertEqual(len(report["errors"]), 10)
        for w in repos:
            self.assertTrue((w / "dirty.txt").exists())

        self.assertEqual(len(self._last_sweep.archive_failures), 12)
        self.assertEqual(
            {item["name"] for item in self._last_sweep.archive_failures},
            expected_names,
        )
        for item in self._last_sweep.archive_failures:
            self.assertIn("alternates", item["reason"])

        logs = list(self.report_dir.glob("[0-9]*.jsonl"))
        self.assertEqual(len(logs), 1, f"expected 1 daily jsonl log, got {logs}")
        log_entries = [
            json.loads(line)
            for line in logs[0].read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(len(log_entries), 12)
        self.assertEqual({entry["name"] for entry in log_entries}, expected_names)
        for entry in log_entries:
            self.assertEqual(entry["event"], "archive_failed")
            self.assertEqual(entry["kept"], "archive_failed")
            self.assertIn("alternates", entry["reason"])

        scratch.write_sweep_log(self.report_dir, self._last_sweep, 14.0)
        lines_after = [
            line
            for line in logs[0].read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(len(lines_after), 12)

    def test_busy_preserves_fullwidth_punctuation_and_unpaired_brackets_in_cmdline_and_environ(self) -> None:
        names = ("報告（終）", "x{a", "x(a", "x[a", "x<a")
        paths = {name: self.entry(name) for name in names}
        truncated_target = self.entry("m08mut.FYOQ")

        proc_cmd = self.proc / "5001"
        proc_cmd.mkdir()
        (proc_cmd / "cmdline").write_bytes(
            b"tool\0"
            + str(paths["報告（終）"]).encode("utf-8")
            + b"\0"
            + str(paths["x{a"]).encode("utf-8")
            + b"\0"
            + str(paths["x(a"]).encode("utf-8")
            + b"\0"
            + f"{truncated_target}（295M）".encode("utf-8")
            + b"\0"
        )
        proc_env = self.proc / "5002"
        proc_env.mkdir()
        (proc_env / "environ").write_bytes(
            b"A="
            + str(paths["x[a"]).encode("utf-8")
            + b"\0B="
            + str(paths["x<a"]).encode("utf-8")
            + b"\0"
        )

        report = self.sweep(hours=999)
        self.assertEqual(report["removed"], 0)
        self.assertEqual(report["kept"], {"in_use": 6})
        for p in (*paths.values(), truncated_target):
            self.assertTrue(p.exists())

        # Also check "報告（終）" and "x{a" when they appear ONLY in environ.
        (proc_cmd / "cmdline").unlink()
        (proc_env / "environ").write_bytes(
            b"FW="
            + str(paths["報告（終）"]).encode("utf-8")
            + b"\0BR="
            + str(paths["x{a"]).encode("utf-8")
            + b"\0"
        )
        report_env = self.sweep(hours=999)
        self.assertEqual(report_env["kept"], {"in_use": 2})
        self.assertTrue(paths["報告（終）"].exists())
        self.assertTrue(paths["x{a"].exists())

    def test_config_example_disables_scratch_cleanup_by_default(self) -> None:
        example_path = Path(__file__).resolve().parent / "config" / "config.example.json"
        example = json.loads(example_path.read_text(encoding="utf-8"))
        self.assertIs(example["supervisor"]["scratch_cleanup"]["enabled"], False)
        self.assertIs(scratch.scratch_cleanup_settings(example)["enabled"], False)
        state: dict = {}
        with mock.patch.object(scratch.subprocess, "Popen") as popen:
            self.assertFalse(scratch.maintain_scratch_cleanup(example, state))
        popen.assert_not_called()
        self.assertEqual(state, {})


class RunDirectoryTests(ScratchCase):
    def test_worker_env_points_at_a_private_directory(self) -> None:
        env = {"TMPDIR": "/elsewhere"}
        apply_worker_unit_env(env, self.config, "claude-1", {})
        path = Path(env["TMPDIR"])
        self.assertEqual(path.parent, self.root)
        self.assertEqual(path.stat().st_mode & 0o777, 0o700)
        self.assertEqual((env["TMP"], env["TEMP"]), (str(path), str(path)))
        self.assertLessEqual(len(path.name), 15)

    def test_env_is_untouched_when_disabled_or_unavailable(self) -> None:
        for change in ({"enabled": False}, {"enabled": True, "run_dirs": False},
                       {"run_dirs": True, "root": str(self.root / "missing")}):
            self.config["supervisor"]["scratch_cleanup"].update(change)
            env: dict[str, str] = {}
            self.assertIsNone(scratch.apply_run_scratch_env(env, self.config, "claude-1"))
            self.assertEqual(env, {})

    def test_a_planted_symlink_is_not_used(self) -> None:
        scratch.run_scratch_dir(self.root, "claude-1").symlink_to(self.repo)
        env: dict[str, str] = {}
        self.assertIsNone(scratch.apply_run_scratch_env(env, self.config, "claude-1"))
        self.assertEqual(env, {})

    def test_directory_outlives_the_run_only_by_the_grace_period(self) -> None:
        path = scratch.apply_run_scratch_env({}, self.config, "claude-1")
        running = {"workers": {"claude-1": {"status": "running"}}}
        ended = {"workers": {"claude-1": {"status": "completed"}}}
        self.assertEqual(self.sweep(hours=999, state=running)["kept"], {"active_run": 1})
        self.assertEqual(self.sweep(hours=5, state=ended)["kept"], {"recent": 1})
        self.assertEqual(self.sweep(hours=7, state=ended)["removed"], 1)
        self.assertFalse(path.exists())

    def test_other_user_owned_run_dir_is_not_used(self) -> None:
        path = scratch.run_scratch_dir(self.root, "claude-1")
        path.mkdir()
        env: dict[str, str] = {}
        with mock.patch.object(scratch.os, "getuid", return_value=path.lstat().st_uid + 1):
            self.assertIsNone(scratch.apply_run_scratch_env(env, self.config, "claude-1"))
        self.assertEqual(env, {})

    def test_paused_approval_and_restart_worker_statuses_protect_run_tmpdir(self) -> None:
        paused_statuses = (
            "waiting_approval",
            "suspended_approval",
            "manual_pending",
            "retry_backoff",
            "stalled",
            "fallback",
        )
        for status in paused_statuses:
            with self.subTest(status=status):
                run_id = f"run-{status}"
                path = scratch.apply_run_scratch_env({}, self.config, run_id)
                state = {"workers": {run_id: {"status": status}}}
                report = self.sweep(hours=999, state=state)
                self.assertEqual(report["kept"], {"active_run": 1})
                self.assertTrue(path.exists())
                path.rmdir()

        interrupted_id = "run-interrupted-live"
        interrupted_path = scratch.apply_run_scratch_env({}, self.config, interrupted_id)
        process = self.proc / "7777"
        process.mkdir(parents=True)
        (process / "environ").write_bytes(f"TMPDIR={interrupted_path}\0".encode("utf-8"))
        interrupted_state = {"workers": {interrupted_id: {"status": "interrupted"}}}
        self.assertEqual(self.sweep(hours=999, state=interrupted_state)["kept"], {"in_use": 1})
        self.assertTrue(interrupted_path.exists())
        (process / "environ").unlink()
        process.rmdir()
        interrupted_path.rmdir()

        handoff_id = "run-handoff"
        handoff_path = scratch.apply_run_scratch_env({}, self.config, handoff_id)
        completed_state = {"workers": {handoff_id: {"status": "completed"}}}
        note = json.dumps({"next": f"see {handoff_path}。"}, ensure_ascii=False)
        self.assertEqual(self.sweep(hours=30, state=completed_state, documents=[note])["kept"], {"mentioned": 1})
        self.assertTrue(handoff_path.exists())
        self.assertEqual(self.sweep(hours=80, state=completed_state, documents=[note])["removed"], 1)
        self.assertFalse(handoff_path.exists())

        unmentioned_id = "run-handoff-unmentioned"
        unmentioned_path = scratch.apply_run_scratch_env({}, self.config, unmentioned_id)
        unmentioned_state = {"workers": {unmentioned_id: {"status": "completed"}}}
        self.assertEqual(self.sweep(hours=7, state=unmentioned_state)["removed"], 1)
        self.assertFalse(unmentioned_path.exists())


class SupervisorTests(ScratchCase):
    def setUp(self) -> None:
        super().setUp()
        (self.repo / ".orchestrator").mkdir()
        (self.repo / ".orchestrator/state.json").write_text("{}", encoding="utf-8")
        (self.repo / "ai-status.json").write_text("{}", encoding="utf-8")

    def test_unconfigured_supervisor_never_sweeps(self) -> None:
        state: dict = {}
        with mock.patch.object(scratch.subprocess, "Popen") as popen:
            self.assertFalse(scratch.maintain_scratch_cleanup({"supervisor": {}}, state))
        popen.assert_not_called()
        self.assertEqual(state, {})

    def test_sweep_is_started_once_per_interval(self) -> None:
        state: dict = {}
        with mock.patch.object(scratch.subprocess, "Popen") as popen:
            self.assertTrue(scratch.maintain_scratch_cleanup(self.config, state))
            self.assertFalse(scratch.maintain_scratch_cleanup(self.config, state))
            self.assertEqual(popen.call_count, 1)
            state["disk_guard"]["scratch_cleanup"]["last_started_at"] = "2026-01-01T00:00:00Z"
            self.assertTrue(scratch.maintain_scratch_cleanup(self.config, state))
        self.assertEqual(popen.call_count, 2)

    def test_launch_failure_is_recorded_and_not_retried_every_tick(self) -> None:
        state: dict = {}
        with mock.patch.object(scratch.subprocess, "Popen", side_effect=OSError("no fork")) as popen:
            scratch.maintain_scratch_cleanup(self.config, state)
            scratch.maintain_scratch_cleanup(self.config, state)
        self.assertEqual(popen.call_count, 1)
        self.assertIn("no fork", state["disk_guard"]["scratch_cleanup"]["last_error"])

    def test_child_process_sweeps_and_the_next_tick_collects_its_report(self) -> None:
        old = self.entry("round-1")
        self.config["supervisor"]["scratch_cleanup"].update(idle_hours=0, protected_idle_hours=0)
        control = self.spawn_idle_control_child()

        # Phase A: controllable real /proc executes the exact argv built by _start_sweep.
        captured_cmds: list[list[str]] = []

        def capture_launch(cmd, *args, **kwargs):
            captured_cmds.append(list(cmd))
            return SimpleNamespace(pid=12345)

        state: dict = {}
        with mock.patch.object(scratch.subprocess, "Popen", side_effect=capture_launch):
            scratch.maintain_scratch_cleanup(self.config, state)
        self.assertEqual(len(captured_cmds), 1)
        report_dir = self.repo / ".orchestrator/scratch-cleanup"
        rc_a, _stdout_a, stderr_a = self.run_cli_in_controlled_proc(
            captured_cmds[0][1:],
            proc_entry_provider=self.controlled_real_proc_provider(lambda: [control.pid]),
        )
        self.assertEqual(rc_a, 0, stderr_a)
        self.assertFalse(old.exists())
        self.assertTrue(scratch.maintain_scratch_cleanup(self.config, state))
        self.assertEqual(state["disk_guard"]["scratch_cleanup"]["last_report"]["removed"], 1)
        self.assertFalse(scratch.maintain_scratch_cleanup(self.config, state))
        self.assertIn("scratch_cleanup", (self.repo / "ai-activity-log.jsonl").read_text())
        self.assertIn("round-1", next(report_dir.glob("[0-9]*.jsonl")).read_text())

        # Phase B: real unmodified subprocess.Popen child against real host /proc.
        old_sub = self.entry("round-1-sub")
        last_report_path = report_dir / "last-report.json"
        last_report_path.unlink(missing_ok=True)
        started: list[subprocess.Popen] = []
        real = subprocess.Popen

        def launch(*args, **kwargs):
            started.append(real(*args, **kwargs))
            return started[-1]

        state_sub: dict = {}
        _nd_pid, stop_nd = self.spawn_non_dumpable_control_child()
        try:
            with mock.patch.object(scratch.subprocess, "Popen", side_effect=launch):
                scratch.maintain_scratch_cleanup(self.config, state_sub)
            child_rc = started[0].wait(timeout=60)
        finally:
            stop_nd()
        self.assertEqual(child_rc, 0, (report_dir / "stderr.log").read_text())
        self.assertTrue(scratch.maintain_scratch_cleanup(self.config, state_sub))
        sub_report = state_sub["disk_guard"]["scratch_cleanup"]["last_report"]
        self.assertTrue(old_sub.exists())
        self.assertEqual(sub_report["removed"], 0)
        self.assertEqual(sub_report["kept"], {"in_use": 1})

    def test_overlapping_sweep_skips_spawn_and_preserves_stderr_log(self) -> None:
        report_dir = self.repo / ".orchestrator/scratch-cleanup"
        report_dir.mkdir(parents=True)
        stderr_log = report_dir / "stderr.log"
        stderr_log.write_text("first-run-diagnostic\n", encoding="utf-8")
        lock_file = report_dir / "sweep.lock"
        with lock_file.open("a+", encoding="utf-8") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            state: dict = {}
            with mock.patch.object(scratch.subprocess, "Popen") as popen:
                scratch.maintain_scratch_cleanup(self.config, state)
            popen.assert_not_called()
            self.assertEqual(stderr_log.read_text(encoding="utf-8"), "first-run-diagnostic\n")

    def test_overlapping_cli_invocation_exits_zero_without_deleting(self) -> None:
        old = self.entry("locked-test")
        report_dir = self.repo / ".orchestrator/scratch-cleanup"
        report_dir.mkdir(parents=True)
        settings = dict(scratch.scratch_cleanup_settings(self.config), idle_hours=0, protected_idle_hours=0)
        with (report_dir / "sweep.lock").open("a+", encoding="utf-8") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = subprocess.run(
                [
                    sys.executable,
                    str(scratch.LAUNCHER),
                    "--settings", json.dumps(settings),
                    "--repo-root", str(self.repo),
                    "--state-file", str(self.repo / ".orchestrator/state.json"),
                    "--status-file", str(self.repo / "ai-status.json"),
                    "--report-dir", str(report_dir),
                    "--apply",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(old.exists())

    def test_mid_sweep_exception_preserves_partial_audit_log_and_removed_count(self) -> None:
        first = self.entry("aaa-first")
        second = self.entry("zzz-second")
        os.utime(first, (1000, 1000))
        os.utime(second, (2000, 2000))
        report_dir = self.repo / ".orchestrator/scratch-cleanup"
        settings = dict(scratch.scratch_cleanup_settings(self.config), idle_hours=0, protected_idle_hours=0)
        spec = importlib.util.spec_from_file_location("scratch_cleanup_cli_test", scratch.LAUNCHER)
        cli = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(cli)

        real_inspect = scratch.Sweep.inspect

        def failing_inspect(sweep_self, path: Path, cutoff: float):
            if path == second:
                raise RuntimeError("git boom")
            return real_inspect(sweep_self, path, cutoff)

        argv = [
            str(scratch.LAUNCHER),
            "--settings", json.dumps(settings),
            "--repo-root", str(self.repo),
            "--state-file", str(self.repo / ".orchestrator/state.json"),
            "--status-file", str(self.repo / "ai-status.json"),
            "--report-dir", str(report_dir),
            "--apply",
        ]
        control = self.spawn_idle_control_child()
        provider = self.controlled_real_proc_provider(lambda: [control.pid])
        real_sweep = scratch.Sweep

        class _ControlledSweep(real_sweep):
            def __init__(self, *args, **kwargs):
                kwargs.setdefault("_proc_entry_provider", provider)
                super().__init__(*args, **kwargs)

        with mock.patch.object(sys, "argv", argv), mock.patch.object(
            cli.os, "nice", return_value=0
        ), mock.patch.object(cli, "Sweep", _ControlledSweep), mock.patch.object(
            scratch.Sweep, "inspect", failing_inspect
        ), redirect_stdout(
            io.StringIO()
        ), redirect_stderr(io.StringIO()):
            exit_code = cli.main()

        self.assertEqual(exit_code, 1)
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        last_report = json.loads((report_dir / "last-report.json").read_text(encoding="utf-8"))
        self.assertEqual(last_report["removed"], 1)
        self.assertGreater(last_report["bytes"], 0)
        self.assertTrue(any("git boom" in msg for msg in last_report["errors"]))
        logs = list(report_dir.glob("[0-9]*.jsonl"))
        self.assertTrue(logs, "expected audit jsonl log to be written before crash")
        log_entries = [json.loads(line) for line in logs[0].read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual([entry["name"] for entry in log_entries], ["aaa-first"])


class RunPgDataCleanupTests(ScratchCase):
    def _make_ended_run(self, run_id: str) -> tuple[Path, dict]:
        run_dir = scratch.run_scratch_dir(self.root, run_id)
        run_dir.mkdir(parents=True, mode=0o700)
        repo = run_dir / "repo"
        git(self.repo, "clone", "-q", str(self.repo), str(repo))
        (repo / "local.txt").write_text("local-commit-content\n", encoding="utf-8")
        git(repo, "add", "local.txt")
        git(repo, "commit", "-q", "-m", "local unsaved commit")
        (repo / "stash.txt").write_text("stashed-content\n", encoding="utf-8")
        git(repo, "stash", "push", "-u", "-m", "wip stash")
        (repo / "staged.txt").write_text("staged-content\n", encoding="utf-8")
        git(repo, "add", "staged.txt")
        (repo / "local.txt").write_text("unstaged-edit\n", encoding="utf-8")
        (repo / "untracked.txt").write_text("untracked-content\n", encoding="utf-8")
        (run_dir / "receipt.json").write_text('{"ok": true}\n', encoding="utf-8")
        (run_dir / "patch.diff").write_text("diff --git a/x b/x\n", encoding="utf-8")
        state = {"workers": {run_id: {"status": "completed"}}}
        return run_dir, state

    @staticmethod
    def _make_pg_dir(
        pg_dir: Path,
        *,
        payload_size: int = 8192,
        dead_pid: int | None = None,
    ) -> Path:
        (pg_dir / "global").mkdir(parents=True)
        (pg_dir / "base" / "5").mkdir(parents=True)
        (pg_dir / "PG_VERSION").write_text("16\n", encoding="utf-8")
        (pg_dir / "base" / "5" / "PG_VERSION").write_text("16\n", encoding="utf-8")
        (pg_dir / "base" / "5" / "1259").write_bytes(b"p" * payload_size)
        (pg_dir / "global" / "pg_control").write_bytes(b"g" * 1024)
        if dead_pid is not None:
            (pg_dir / "postmaster.pid").write_text(
                f"{dead_pid}\n{pg_dir}\n1700000000\n5432\n/tmp\n",
                encoding="utf-8",
            )
        return pg_dir

    @staticmethod
    def _tree_digest(root: Path, *, exclude: tuple[Path, ...] = ()) -> list:
        excluded = set(exclude)
        records: list = []

        def walk(current: Path) -> None:
            try:
                children = sorted(os.scandir(current), key=lambda e: e.name)
            except FileNotFoundError:
                return
            for child in children:
                cpath = Path(child.path)
                if cpath in excluded:
                    continue
                rel = cpath.relative_to(root).as_posix()
                info = child.stat(follow_symlinks=False)
                if os.path.islink(cpath):
                    records.append(("symlink", rel, os.readlink(cpath)))
                elif os.path.isdir(cpath):
                    records.append(("dir", rel, info.st_mode & 0o777))
                    walk(cpath)
                elif os.path.isfile(cpath):
                    records.append(("file", rel, info.st_mode & 0o777, scratch._sha256_file(cpath)))
                else:
                    records.append(("special", rel, info.st_mode))

        walk(root)
        return records

    def _git_state(self, repo: Path) -> dict[str, bytes]:
        def out(*args: str) -> bytes:
            return subprocess.run(
                ["git", "-c", "core.quotepath=false", "-C", str(repo), *args],
                check=True,
                capture_output=True,
                env=GIT_ENV,
            ).stdout

        return {
            "head": out("rev-parse", "HEAD"),
            "refs": out("for-each-ref", "--format=%(refname) %(objectname)"),
            "stashes": out("stash", "list", "--format=%gd:%H:%P"),
            "staged": out("diff", "--cached", "--binary", "--full-index"),
            "unstaged": out("diff", "--binary", "--full-index"),
            "status": out("status", "--porcelain=v1", "-z", "-uall"),
        }

    def test_ended_run_with_unsaved_git_removes_only_pg_dirs_preserving_other_files_byte_for_byte(self) -> None:
        run_dir, state = self._make_ended_run("run-pg-clean")
        pg1 = self._make_pg_dir(run_dir / "m05-abc" / "data", dead_pid=999999)
        (run_dir / "m05-abc" / "log").write_text("received smart shutdown request\n", encoding="utf-8")
        pg2 = self._make_pg_dir(run_dir / "pytest-of-u" / "pytest-0" / "test_a" / "data")

        before_tree = self._tree_digest(run_dir, exclude=(pg1, pg2))
        before_git = self._git_state(run_dir / "repo")

        report = self.sweep(hours=7, state=state, apply=True)
        self.assertEqual(report["removed"], 2)
        self.assertGreater(report["bytes"], 0)
        self.assertEqual(report["kept"], {"unsaved_git": 1})
        self.assertEqual(report["errors"], [])
        self.assertFalse(pg1.exists())
        self.assertFalse(pg2.exists())
        self.assertTrue(run_dir.exists())
        self.assertEqual(self._tree_digest(run_dir), before_tree)
        self.assertEqual(self._git_state(run_dir / "repo"), before_git)
        self.assertEqual(
            {item["kind"] for item in self._last_sweep.entries},
            {"pg_data_dir"},
        )
        self.assertEqual(
            {item["name"] for item in self._last_sweep.entries},
            {
                pg1.relative_to(self.root).as_posix(),
                pg2.relative_to(self.root).as_posix(),
            },
        )

    def test_negative_active_worker_keeps_pg_dir(self) -> None:
        run_dir, _ = self._make_ended_run("run-pg-active")
        pg = self._make_pg_dir(run_dir / "m05-a" / "data")
        for status in ("running", "waiting_approval", "suspended_approval", "manual_pending"):
            with self.subTest(status=status):
                state = {"workers": {"run-pg-active": {"status": status}}}
                report = self.sweep(hours=7, state=state, apply=True)
                self.assertEqual(report["removed"], 0)
                self.assertEqual(report["kept"], {"active_run": 1})
                self.assertTrue((pg / "PG_VERSION").exists())

    def test_negative_recent_run_dir_keeps_pg_dir(self) -> None:
        run_dir, state = self._make_ended_run("run-pg-recent")
        pg = self._make_pg_dir(run_dir / "m05-a" / "data")
        report = self.sweep(hours=5, state=state, apply=True)
        self.assertEqual(report["removed"], 0)
        self.assertEqual(report["kept"], {"recent": 1})
        self.assertTrue((pg / "PG_VERSION").exists())

    def test_negative_live_or_unreadable_postmaster_keeps_pg_dir(self) -> None:
        # (a) Fake /proc/<pid> matching postmaster.pid
        run_a, state_a = self._make_ended_run("run-pg-pm-fake")
        pg_a = self._make_pg_dir(run_a / "m05-a" / "data", dead_pid=424242)
        (self.proc / "424242").mkdir()
        report_a = self.sweep(hours=7, state=state_a, apply=True)
        self.assertEqual(report_a["removed"], 0)
        self.assertEqual(report_a["kept"], {"unsaved_git": 1})
        self.assertTrue((pg_a / "PG_VERSION").exists())
        (self.proc / "424242").rmdir()
        report_a_dead = self.sweep(hours=7, state=state_a, apply=True)
        self.assertEqual(report_a_dead["removed"], 1)
        self.assertEqual(report_a_dead["kept"], {"unsaved_git": 1})
        self.assertFalse(pg_a.exists())
        scratch.Sweep._remove(run_a)

        # (b) Corrupt / empty / symlink postmaster.pid (fail-closed)
        for case in ("garbage", "empty", "symlink"):
            with self.subTest(case=case):
                run_b, state_b = self._make_ended_run(f"run-pg-pm-{case}")
                pg_b = self._make_pg_dir(run_b / "m05-b" / "data")
                pid_file = pg_b / "postmaster.pid"
                if case == "garbage":
                    pid_file.write_text("not-a-pid\n", encoding="utf-8")
                elif case == "empty":
                    pid_file.write_text("", encoding="utf-8")
                else:
                    target = self.repo.parent / "pid-target"
                    target.write_text("999999\n", encoding="utf-8")
                    pid_file.symlink_to(target)
                report_b = self.sweep(hours=7, state=state_b, apply=True)
                self.assertEqual(report_b["removed"], 0)
                self.assertTrue((pg_b / "PG_VERSION").exists())
                scratch.Sweep._remove(run_b)

        # (c) Real live subprocess PID in postmaster.pid with real /proc
        run_c, state_c = self._make_ended_run("run-pg-pm-real")
        child = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stdin.read()"],
            stdin=subprocess.PIPE,
        )
        self.addCleanup(lambda: (child.stdin.close() if child.stdin and not child.stdin.closed else None, child.wait(timeout=10)))
        pg_c = self._make_pg_dir(run_c / "m05-c" / "data", dead_pid=child.pid)
        orig_proc = self.proc
        self.proc = Path("/proc")
        try:
            report_c = self.sweep(
                hours=7,
                state=state_c,
                apply=True,
                proc_entry_provider=self.controlled_real_proc_provider(lambda: [child.pid]),
            )
        finally:
            self.proc = orig_proc
        self.assertEqual(report_c["removed"], 0)
        self.assertEqual(report_c["kept"], {"unsaved_git": 1})
        self.assertFalse(self._last_sweep._busy_unreadable)
        self.assertTrue((pg_c / "PG_VERSION").exists())

    def test_negative_process_in_use_keeps_pg_dir(self) -> None:
        for mode in ("cwd", "fd", "cmdline", "environ"):
            with self.subTest(mode=mode):
                run_dir, state = self._make_ended_run(f"run-pg-busy-{mode}")
                pg = self._make_pg_dir(run_dir / "m05-a" / "data")
                proc_dir = self.proc / f"810{len(mode)}"
                (proc_dir / "fd").mkdir(parents=True)
                if mode == "cwd":
                    (proc_dir / "cwd").symlink_to(pg)
                elif mode == "fd":
                    (proc_dir / "fd" / "4").symlink_to(pg / "PG_VERSION")
                elif mode == "cmdline":
                    (proc_dir / "cmdline").write_bytes(b"postgres\0-D\0" + str(pg).encode() + b"\0")
                else:
                    (proc_dir / "environ").write_bytes(b"PGDATA=" + str(pg).encode() + b"\0")
                report = self.sweep(hours=7, state=state, apply=True)
                self.assertEqual(report["removed"], 0)
                self.assertEqual(report["kept"], {"in_use": 1})
                self.assertTrue((pg / "PG_VERSION").exists())
                scratch.Sweep._remove(proc_dir)
                scratch.Sweep._remove(run_dir)

    def test_negative_mountpoint_keeps_pg_dir(self) -> None:
        # (a) Bind mount on pg_dir and on a subdir inside pg_dir
        for rel_mount in ("", "pg_wal"):
            with self.subTest(rel_mount=rel_mount):
                run_dir, state = self._make_ended_run(f"run-pg-mnt-{rel_mount or 'root'}")
                pg = self._make_pg_dir(run_dir / "m05-a" / "data")
                mount_target = pg / rel_mount if rel_mount else pg
                mount_target.mkdir(exist_ok=True)
                self_proc = self.proc / "self"
                self_proc.mkdir(parents=True, exist_ok=True)
                (self_proc / "mountinfo").write_text(
                    f"200 27 8:1 /src {mount_target} rw,relatime - ext4 /dev/root rw\n",
                    encoding="utf-8",
                )
                report = self.sweep(hours=7, state=state, apply=True)
                self.assertEqual(report["removed"], 0)
                self.assertTrue((pg / "PG_VERSION").exists())
                (self_proc / "mountinfo").unlink()
                scratch.Sweep._remove(run_dir)

        # (b) Different st_dev inside pg_dir
        run_dir, state = self._make_ended_run("run-pg-mnt-dev")
        pg = self._make_pg_dir(run_dir / "m05-a" / "data")
        cross_file = pg / "base" / "5" / "1259"
        other_dev = self.root.lstat().st_dev + 777
        real_scandir = os.scandir

        class _EntryProxy:
            def __init__(self, entry: os.DirEntry) -> None:
                self._entry = entry
                self.name = entry.name
                self.path = entry.path

            def stat(self, *, follow_symlinks: bool = True):
                info = self._entry.stat(follow_symlinks=follow_symlinks)
                if Path(self._entry.path) == cross_file:
                    return SimpleNamespace(
                        st_dev=other_dev,
                        st_mode=info.st_mode,
                        st_uid=info.st_uid,
                        st_mtime=info.st_mtime,
                        st_ctime=info.st_ctime,
                        st_blocks=info.st_blocks,
                    )
                return info

            def __getattr__(self, attr: str):
                return getattr(self._entry, attr)

        class _ScanProxy:
            def __init__(self, it) -> None:
                self._it = it

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self._it.close()

            def __iter__(self):
                for item in self._it:
                    yield _EntryProxy(item)

        def wrapped_scandir(path="."):
            return _ScanProxy(real_scandir(path))

        with mock.patch.object(scratch.os, "scandir", wrapped_scandir):
            report = self.sweep(hours=7, state=state, apply=True)
        self.assertEqual(report["removed"], 0)
        self.assertTrue((pg / "PG_VERSION").exists())

    def test_negative_contains_git_keeps_pg_dir(self) -> None:
        run_dir, state = self._make_ended_run("run-pg-git")
        direct_git_dir = self._make_pg_dir(run_dir / "direct-git-dir" / "data")
        (direct_git_dir / ".git").mkdir()

        direct_git_file = self._make_pg_dir(run_dir / "direct-git-file" / "data")
        (direct_git_file / ".git").write_text("gitdir: ../repo/.git\n", encoding="utf-8")

        nested_git = self._make_pg_dir(run_dir / "nested-git" / "data")
        (nested_git / "sub" / ".git").mkdir(parents=True)

        inside_repo = self._make_pg_dir(run_dir / "repo" / "pgdata")

        report = self.sweep(hours=7, state=state, apply=True)
        self.assertEqual(report["removed"], 0)
        self.assertEqual(report["kept"], {"unsaved_git": 1})
        for pg in (direct_git_dir, direct_git_file, nested_git, inside_repo):
            self.assertTrue((pg / "PG_VERSION").exists(), f"expected {pg} to be kept")

    def test_negative_symlinks_keep_pg_dir_and_targets(self) -> None:
        run_dir, state = self._make_ended_run("run-pg-sym")
        outside_pg = self._make_pg_dir(self.repo.parent / "outside-pg")
        (run_dir / "link-outside").symlink_to(outside_pg)

        parent_link_target = self.repo.parent / "outside-parent"
        parent_pg = self._make_pg_dir(parent_link_target / "data")
        (run_dir / "parent-link").symlink_to(parent_link_target)

        real_sibling_pg = self._make_pg_dir(run_dir / "real-sibling" / "data")
        (run_dir / "link-inside").symlink_to(real_sibling_pg)

        sym_ver = self._make_pg_dir(run_dir / "sym-pg-ver" / "data")
        (sym_ver / "PG_VERSION").unlink()
        (sym_ver / "PG_VERSION").symlink_to(outside_pg / "PG_VERSION")

        sym_global = self._make_pg_dir(run_dir / "sym-global" / "data")
        shutil.rmtree(sym_global / "global")
        (sym_global / "global").symlink_to(outside_pg / "global")

        sym_base = self._make_pg_dir(run_dir / "sym-base" / "data")
        shutil.rmtree(sym_base / "base")
        (sym_base / "base").symlink_to(outside_pg / "base")

        report = self.sweep(hours=7, state=state, apply=True)
        # Only the genuine non-symlink sibling PG dir is deleted; every symlink and target is kept.
        self.assertEqual(report["removed"], 1)
        self.assertFalse(real_sibling_pg.exists())
        self.assertTrue((run_dir / "link-outside").is_symlink())
        self.assertTrue((outside_pg / "PG_VERSION").exists())
        self.assertTrue((run_dir / "parent-link").is_symlink())
        self.assertTrue((parent_pg / "PG_VERSION").exists())
        self.assertTrue((run_dir / "link-inside").is_symlink())
        for pg in (sym_ver, sym_global, sym_base):
            self.assertTrue(pg.exists(), f"expected {pg} to be kept")

    def test_negative_incomplete_pg_structure_keeps_dir(self) -> None:
        run_dir, state = self._make_ended_run("run-pg-incomplete")

        no_ver = self._make_pg_dir(run_dir / "no-ver" / "data")
        (no_ver / "PG_VERSION").unlink()

        no_global = self._make_pg_dir(run_dir / "no-global" / "data")
        shutil.rmtree(no_global / "global")

        no_base = self._make_pg_dir(run_dir / "no-base" / "data")
        shutil.rmtree(no_base / "base")

        ver_is_dir = self._make_pg_dir(run_dir / "ver-dir" / "data")
        (ver_is_dir / "PG_VERSION").unlink()
        (ver_is_dir / "PG_VERSION").mkdir()

        global_is_file = self._make_pg_dir(run_dir / "global-file" / "data")
        shutil.rmtree(global_is_file / "global")
        (global_is_file / "global").write_text("not a dir\n", encoding="utf-8")

        base_is_file = self._make_pg_dir(run_dir / "base-file" / "data")
        shutil.rmtree(base_is_file / "base")
        (base_is_file / "base").write_text("not a dir\n", encoding="utf-8")

        report = self.sweep(hours=7, state=state, apply=True)
        self.assertEqual(report["removed"], 0)
        self.assertEqual(report["kept"], {"unsaved_git": 1})
        for d in (no_ver, no_global, no_base, ver_is_dir, global_is_file, base_is_file):
            self.assertTrue(d.exists(), f"expected incomplete dir to be kept: {d}")

    def test_negative_open_task_mention_keeps_pg_dir(self) -> None:
        cases = ("pg_full", "parent_full", "run_full", "pg_rel")
        for case in cases:
            with self.subTest(case=case):
                run_dir, state = self._make_ended_run(f"run-pg-open-{case}")
                pg = self._make_pg_dir(run_dir / "m05-a" / "data")
                if case == "pg_full":
                    ref = str(pg)
                elif case == "parent_full":
                    ref = str(pg.parent)
                elif case == "run_full":
                    ref = str(run_dir)
                else:
                    ref = pg.relative_to(self.root).as_posix()
                open_doc = json.dumps({"id": "OPEN-1", "status": "in_progress", "next": f"check {ref}。"})
                report = self.sweep(hours=7, state=state, open_documents=[open_doc], apply=True)
                self.assertEqual(report["removed"], 0)
                self.assertTrue((pg / "PG_VERSION").exists())
                scratch.Sweep._remove(run_dir)

    def test_non_orch_dir_with_unsaved_git_and_pg_dir_is_not_partially_cleaned(self) -> None:
        other = self.root / "workcopy-with-pg"
        other.mkdir()
        git(self.repo, "clone", "-q", str(self.repo), str(other / "repo"))
        (other / "repo" / "wip.txt").write_text("unsaved\n", encoding="utf-8")
        pg = self._make_pg_dir(other / "m05-a" / "data")
        report = self.sweep(hours=30, apply=True)
        self.assertEqual(report["removed"], 0)
        self.assertEqual(report["kept"], {"unsaved_git": 1})
        self.assertTrue((pg / "PG_VERSION").exists())

    def test_dry_run_lists_pg_dir_and_reports_count_and_bytes_without_deleting(self) -> None:
        run_dir, state = self._make_ended_run("run-pg-dry")
        pg = self._make_pg_dir(run_dir / "m05-dry" / "data", payload_size=16384)
        before = self._tree_digest(run_dir)

        report = self.sweep(hours=7, state=state, apply=False)
        self.assertFalse(report["applied"])
        self.assertEqual(report["removed"], 1)
        self.assertGreater(report["bytes"], 0)
        self.assertEqual(report["kept"], {"unsaved_git": 1})
        self.assertEqual(self._tree_digest(run_dir), before)
        self.assertEqual(len(self._last_sweep.entries), 1)
        self.assertEqual(self._last_sweep.entries[0]["kind"], "pg_data_dir")
        self.assertEqual(
            self._last_sweep.entries[0]["name"],
            pg.relative_to(self.root).as_posix(),
        )
        self.assertGreater(self._last_sweep.entries[0]["bytes"], 0)

        # CLI dry-run (without --apply) in controlled real /proc
        (self.repo / ".orchestrator").mkdir(exist_ok=True)
        (self.repo / ".orchestrator/state.json").write_text(json.dumps(state), encoding="utf-8")
        (self.repo / "ai-status.json").write_text("{}", encoding="utf-8")
        settings = dict(
            scratch.scratch_cleanup_settings(self.config),
            run_dir_idle_hours=0,
            protected_idle_hours=720,
        )
        control = self.spawn_idle_control_child()
        cli_argv = [
            str(scratch.LAUNCHER),
            "--settings", json.dumps(settings),
            "--repo-root", str(self.repo),
            "--state-file", str(self.repo / ".orchestrator/state.json"),
            "--status-file", str(self.repo / "ai-status.json"),
        ]
        rc_ctrl, stdout_ctrl, stderr_ctrl = self.run_cli_in_controlled_proc(
            cli_argv,
            proc_entry_provider=self.controlled_real_proc_provider(lambda: [control.pid]),
        )
        self.assertEqual(rc_ctrl, 0, stderr_ctrl)
        lines = [json.loads(line) for line in stdout_ctrl.splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        entry_out, report_out = lines
        self.assertEqual(entry_out["kind"], "pg_data_dir")
        self.assertEqual(entry_out["name"], pg.relative_to(self.root).as_posix())
        self.assertGreater(entry_out["bytes"], 0)
        self.assertFalse(report_out["applied"])
        self.assertEqual(report_out["removed"], 1)
        self.assertGreater(report_out["bytes"], 0)
        self.assertTrue((pg / "PG_VERSION").exists())

        # Unmodified CLI dry-run subprocess against real host /proc
        _nd_pid, stop_nd = self.spawn_non_dumpable_control_child()
        try:
            cli = subprocess.run(
                [
                    sys.executable,
                    str(scratch.LAUNCHER),
                    "--settings", json.dumps(settings),
                    "--repo-root", str(self.repo),
                    "--state-file", str(self.repo / ".orchestrator/state.json"),
                    "--status-file", str(self.repo / "ai-status.json"),
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
        finally:
            stop_nd()
        self.assertEqual(cli.returncode, 0, cli.stderr)
        sub_lines = [json.loads(line) for line in cli.stdout.splitlines() if line.strip()]
        self.assertEqual(len(sub_lines), 1)
        self.assertFalse(sub_lines[0]["applied"])
        self.assertEqual(sub_lines[0]["removed"], 0)
        self.assertEqual(sub_lines[0]["kept"], {"in_use": 1})
        self.assertTrue((pg / "PG_VERSION").exists())

    def test_pre_delete_recheck_aborts_on_late_changes(self) -> None:
        scenarios = (
            "late_postmaster",
            "late_process",
            "late_git",
            "late_mount",
            "late_write",
            "late_symlink",
            "late_run_receipt_mtime",
            "late_run_external_file",
            "late_active_run_state_file",
            "late_open_task_status_file",
            "late_corrupt_state_file",
            "late_corrupt_status_file",
            "late_unreadable_same_user_fd",
            "late_unknown_nested_file",
            "late_open_task_dot_slash_status_file",
            "late_open_task_dot_slash_in_memory",
            "late_mmap",
            "late_unreadable_same_user_maps",
            "late_unreadable_mountinfo",
            "late_open_task_markdown_bold_status_file",
            "late_open_task_markdown_table_status_file",
            "late_open_task_markdown_ancestor_in_memory",
            "late_real_non_dumpable_fd",
        )
        real_eval = scratch.Sweep._evaluate_pg_dir
        real_readlink = os.readlink
        real_read_bytes = Path.read_bytes
        real_read_text = Path.read_text
        orch_dir = self.repo / ".orchestrator"
        state_file = orch_dir / "state.json"
        status_file = self.repo / "ai-status.json"

        for scenario in scenarios:
            with self.subTest(scenario=scenario):
                run_dir, state = self._make_ended_run(f"run-pg-race-{scenario}")
                pg = self._make_pg_dir(run_dir / "m05-race" / "data")
                backup = self.repo.parent / f"backup-{scenario}"
                proc_dir = self.proc / "9595"
                unreadable_fd = self.proc / "7171" / "fd" / "3"
                unreadable_maps = self.proc / "7171" / "maps"
                self_proc = self.proc / "self"
                mountinfo_file = self_proc / "mountinfo"
                fail_fd_readlink = False
                fail_maps_read = False
                fail_mountinfo_read = False
                in_memory_open_docs: list[str] = []
                before_unknown_tree = None
                orig_proc = self.proc
                forked_pid: int | None = None
                stop_w_fd: int | None = None
                observed_pids: list[int] = []
                proc_provider = None

                if scenario == "late_real_non_dumpable_fd":
                    self.proc = Path("/proc")
                    control = self.spawn_idle_control_child()
                    observed_pids.append(control.pid)
                    proc_provider = self.controlled_real_proc_provider(lambda: list(observed_pids))
                if scenario in ("late_active_run_state_file", "late_corrupt_state_file"):
                    orch_dir.mkdir(exist_ok=True)
                    state_file.write_text(json.dumps(state), encoding="utf-8")
                if scenario in (
                    "late_open_task_status_file",
                    "late_open_task_dot_slash_status_file",
                    "late_open_task_markdown_bold_status_file",
                    "late_open_task_markdown_table_status_file",
                    "late_corrupt_status_file",
                ):
                    status_file.write_text("{}", encoding="utf-8")

                def hooked_readlink(path, *args, **kwargs):
                    if fail_fd_readlink and Path(path) == unreadable_fd:
                        raise PermissionError(13, "Permission denied", str(path))
                    return real_readlink(path, *args, **kwargs)

                def hooked_read_bytes(path_self: Path, *args, **kwargs):
                    if fail_maps_read and path_self == unreadable_maps:
                        raise PermissionError(13, "Permission denied", str(path_self))
                    return real_read_bytes(path_self, *args, **kwargs)

                def hooked_read_text(path_self: Path, *args, **kwargs):
                    if fail_mountinfo_read and path_self == mountinfo_file:
                        raise PermissionError(13, "Permission denied", str(path_self))
                    return real_read_text(path_self, *args, **kwargs)

                def hooked_eval(
                    sweep_self,
                    pg_dir: Path,
                    r_dir: Path,
                    r_name: str,
                    r_dev: int,
                    cutoff: float,
                    *,
                    refresh_busy: bool,
                ):
                    nonlocal fail_fd_readlink, fail_maps_read, fail_mountinfo_read
                    nonlocal before_unknown_tree, forked_pid, stop_w_fd
                    result = real_eval(
                        sweep_self, pg_dir, r_dir, r_name, r_dev, cutoff, refresh_busy=refresh_busy
                    )
                    if not refresh_busy and result[0]:
                        if scenario == "late_postmaster":
                            proc_dir.mkdir(exist_ok=True)
                            (pg_dir / "postmaster.pid").write_text(f"9595\n{pg_dir}\n", encoding="utf-8")
                        elif scenario == "late_process":
                            proc_dir.mkdir(exist_ok=True)
                            (proc_dir / "cwd").symlink_to(pg_dir)
                        elif scenario == "late_git":
                            (pg_dir / ".git").mkdir()
                        elif scenario == "late_mount":
                            self_proc.mkdir(parents=True, exist_ok=True)
                            mountinfo_file.write_text(
                                f"201 27 8:1 /src {pg_dir} rw,relatime - ext4 /dev/root rw\n",
                                encoding="utf-8",
                            )
                        elif scenario == "late_write":
                            time.sleep(0.05)
                            (pg_dir / "postgresql.auto.conf").write_text("# late write\n", encoding="utf-8")
                        elif scenario == "late_symlink":
                            pg_dir.rename(backup)
                            pg_dir.symlink_to(backup)
                        elif scenario == "late_run_receipt_mtime":
                            now = scratch.time.time()
                            os.utime(r_dir / "receipt.json", (now, now))
                        elif scenario == "late_run_external_file":
                            time.sleep(0.05)
                            (r_dir / "late-note.txt").write_text("late external activity\n", encoding="utf-8")
                        elif scenario == "late_active_run_state_file":
                            active_state = {"workers": {f"run-pg-race-{scenario}": {"status": "running"}}}
                            state_file.write_text(json.dumps(active_state), encoding="utf-8")
                        elif scenario == "late_open_task_status_file":
                            open_status = {
                                "tasks": [
                                    {"id": "OPEN-LATE", "status": "in_progress", "next": f"check {pg_dir}"}
                                ]
                            }
                            status_file.write_text(json.dumps(open_status), encoding="utf-8")
                        elif scenario == "late_corrupt_state_file":
                            state_file.write_text("{corrupt", encoding="utf-8")
                        elif scenario == "late_corrupt_status_file":
                            status_file.write_text("{corrupt", encoding="utf-8")
                        elif scenario == "late_unreadable_same_user_fd":
                            unreadable_fd.parent.mkdir(parents=True, exist_ok=True)
                            unreadable_fd.symlink_to(pg_dir / "PG_VERSION")
                            fail_fd_readlink = True
                        elif scenario == "late_unknown_nested_file":
                            (pg_dir / "base" / "5" / "screen.tiff").write_bytes(b"II*\0")
                            before_unknown_tree = self._tree_digest(r_dir)
                        elif scenario == "late_open_task_dot_slash_status_file":
                            rel_pg = pg_dir.relative_to(self.root).as_posix()
                            open_status = {
                                "tasks": [
                                    {"id": "OPEN-LATE-REL", "status": "in_progress", "next": f"check ./{rel_pg}"}
                                ]
                            }
                            status_file.write_text(json.dumps(open_status), encoding="utf-8")
                        elif scenario == "late_open_task_dot_slash_in_memory":
                            rel_pg = pg_dir.relative_to(self.root).as_posix()
                            in_memory_open_docs.append(
                                json.dumps({"status": "in_progress", "next": f"check ./{rel_pg}"})
                            )
                        elif scenario == "late_open_task_markdown_bold_status_file":
                            rel_pg = pg_dir.relative_to(self.root).as_posix()
                            open_status = {
                                "tasks": [
                                    {"id": "OPEN-LATE-MD-BOLD", "status": "in_progress", "next": f"請保留 **./{rel_pg}**"}
                                ]
                            }
                            status_file.write_text(json.dumps(open_status, ensure_ascii=False), encoding="utf-8")
                        elif scenario == "late_open_task_markdown_table_status_file":
                            rel_pg = pg_dir.relative_to(self.root).as_posix()
                            open_status = {
                                "tasks": [
                                    {"id": "OPEN-LATE-MD-TBL", "status": "in_progress", "next": f"|PGDATA|./{rel_pg}|"}
                                ]
                            }
                            status_file.write_text(json.dumps(open_status, ensure_ascii=False), encoding="utf-8")
                        elif scenario == "late_open_task_markdown_ancestor_in_memory":
                            in_memory_open_docs.append(
                                json.dumps({"status": "in_progress", "next": f"**./{r_dir.name}**"})
                            )
                        elif scenario == "late_real_non_dumpable_fd":
                            import ctypes

                            r_ready, w_ready = os.pipe()
                            r_stop, w_stop = os.pipe()
                            child = os.fork()
                            if child == 0:
                                try:
                                    os.close(r_ready)
                                    os.close(w_stop)
                                    held = os.open(str(pg_dir / "PG_VERSION"), os.O_RDONLY)
                                    rc = ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)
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
                            forked_pid = child
                            stop_w_fd = w_stop
                            observed_pids.append(child)
                            if not msg.endswith(":0"):
                                raise AssertionError(f"prctl(PR_SET_DUMPABLE, 0) failed: {msg!r}")
                        elif scenario == "late_mmap":
                            proc_dir.mkdir(exist_ok=True)
                            (proc_dir / "fd").mkdir(exist_ok=True)
                            (proc_dir / "maps").write_text(
                                f"7f100000-7f102000 r--s 00000000 08:01 12345 {pg_dir / 'base' / '5' / '1259'}\n",
                                encoding="utf-8",
                            )
                        elif scenario == "late_unreadable_same_user_maps":
                            unreadable_maps.parent.mkdir(parents=True, exist_ok=True)
                            unreadable_maps.write_text("", encoding="utf-8")
                            fail_maps_read = True
                        elif scenario == "late_unreadable_mountinfo":
                            self_proc.mkdir(parents=True, exist_ok=True)
                            mountinfo_file.write_text("", encoding="utf-8")
                            fail_mountinfo_read = True
                    return result

                try:
                    with (
                        mock.patch.object(scratch.Sweep, "_evaluate_pg_dir", hooked_eval),
                        mock.patch.object(scratch.os, "readlink", hooked_readlink),
                        mock.patch.object(Path, "read_bytes", hooked_read_bytes),
                        mock.patch.object(Path, "read_text", hooked_read_text),
                    ):
                        report = self.sweep(
                            hours=7,
                            state=state,
                            open_documents=in_memory_open_docs,
                            apply=True,
                            proc_entry_provider=proc_provider,
                        )
                finally:
                    self.proc = orig_proc
                    if forked_pid is not None:
                        if stop_w_fd is not None:
                            try:
                                os.write(stop_w_fd, b"x")
                            except OSError:
                                pass
                            try:
                                os.close(stop_w_fd)
                            except OSError:
                                pass
                        os.waitpid(forked_pid, 0)

                self.assertEqual(report["removed"], 0, f"expected 0 removed for {scenario}")
                self.assertEqual(report["bytes"], 0)
                self.assertEqual(report["errors"], [])
                self.assertEqual(report["kept"], {"unsaved_git": 1})
                if scenario == "late_real_non_dumpable_fd":
                    self.assertIsNotNone(forked_pid)
                    self.assertTrue(self._last_sweep._busy_unreadable)
                    self.assertTrue(
                        any(r["pid"] == str(forked_pid) for r in self._last_sweep.unreadable_procs)
                    )
                if scenario == "late_symlink":
                    self.assertTrue(pg.is_symlink())
                    self.assertTrue((backup / "PG_VERSION").exists())
                    scratch.Sweep._remove(backup)
                else:
                    self.assertTrue((pg / "PG_VERSION").exists())
                if scenario == "late_unknown_nested_file":
                    self.assertEqual(self._tree_digest(run_dir), before_unknown_tree)
                if scenario == "late_write":
                    self.assertEqual(
                        (pg / "postgresql.auto.conf").read_text(encoding="utf-8"),
                        "# late write\n",
                    )
                if scenario == "late_run_external_file":
                    self.assertEqual(
                        (run_dir / "late-note.txt").read_text(encoding="utf-8"),
                        "late external activity\n",
                    )
                if proc_dir.exists():
                    scratch.Sweep._remove(proc_dir)
                if (self.proc / "7171").exists():
                    scratch.Sweep._remove(self.proc / "7171")
                if mountinfo_file.exists():
                    mountinfo_file.unlink()
                if state_file.exists():
                    state_file.unlink()
                if status_file.exists():
                    status_file.unlink()
                scratch.Sweep._remove(run_dir)

    def test_negative_evidence_and_unexpected_files_inside_pg_dir_keeps_pg_dir(self) -> None:
        # Exact Codex2 repro #1: receipt.json and patch.diff directly inside PG dir.
        run1, state1 = self._make_ended_run("run-pg-evidence-direct")
        pg1 = self._make_pg_dir(run1 / "m05-a" / "data")
        (pg1 / "receipt.json").write_text('{"ok": true}\n', encoding="utf-8")
        (pg1 / "patch.diff").write_text("diff --git a/x b/x\n", encoding="utf-8")
        before1 = self._tree_digest(run1)
        r1 = self.sweep(hours=7, state=state1, apply=True)
        self.assertEqual(r1["removed"], 0)
        self.assertEqual(r1["errors"], [])
        self.assertEqual(r1["kept"], {"unsaved_git": 1})
        self.assertTrue(pg1.exists())
        self.assertEqual(self._tree_digest(run1), before1)
        scratch.Sweep._remove(run1)

        # Top-level and nested evidence/unexpected entries must all be preserved.
        cases = (
            ("top-screenshot", "screenshot.png", b"png-bytes"),
            ("top-report", "report.md", b"# report\n"),
            ("top-notes", "notes.txt", b"notes\n"),
            ("top-evidence-dir", "evidence/proof.txt", b"proof\n"),
            ("nested-base-receipt", "base/receipt.json", b'{"r":1}\n'),
            ("nested-global-patch", "global/patch.diff", b"diff\n"),
            ("nested-base5-shot", "base/5/screenshot.png", b"shot"),
            ("nested-wal-html", "pg_wal/report.html", b"<html></html>"),
            ("nested-base-symlink", "base/sym-link", None),
        )
        outside = self.repo.parent / "nested-sym-target.bin"
        outside.write_bytes(b"keep-me")
        for label, rel, payload in cases:
            with self.subTest(case=label):
                run_c, state_c = self._make_ended_run(f"run-pg-ev-{label}")
                pg_c = self._make_pg_dir(run_c / "m05-a" / "data")
                target = pg_c / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                if payload is None:
                    target.symlink_to(outside)
                else:
                    target.write_bytes(payload)
                before_c = self._tree_digest(run_c)
                report_c = self.sweep(hours=7, state=state_c, apply=True)
                self.assertEqual(report_c["removed"], 0, f"expected keep for {label}")
                self.assertEqual(report_c["errors"], [])
                self.assertTrue(pg_c.exists())
                self.assertEqual(self._tree_digest(run_c), before_c)
                scratch.Sweep._remove(run_c)
        self.assertEqual(outside.read_bytes(), b"keep-me")

    def test_realistic_pgdata_with_pgserver_files_is_reclaimed_and_multiple_pg_dirs_handle_external_activity(self) -> None:
        # Realistic PGDATA (matching real pgserver/initdb output) is reclaimed cleanly.
        run_real, state_real = self._make_ended_run("run-pg-realistic")
        pg_real = self._make_pg_dir(run_real / "m05-real" / "data")
        for fname, content in (
            ("postgresql.conf", "# conf\n"),
            ("postgresql.auto.conf", "# auto\n"),
            ("pg_hba.conf", "local all all trust\n"),
            ("pg_ident.conf", ""),
            ("postmaster.opts", "/usr/bin/postgres\n"),
            ("log", "received smart shutdown request\n"),
            (".handle_pids.json", "[]"),
        ):
            (pg_real / fname).write_text(content, encoding="utf-8")
        (pg_real / "pg_wal").mkdir(exist_ok=True)
        (pg_real / "pg_wal" / "000000010000000000000001").write_bytes(b"w" * 512)
        (pg_real / "pg_stat").mkdir(exist_ok=True)
        (pg_real / "pg_stat" / "pgstat.stat").write_bytes(b"s" * 64)
        (pg_real / "base" / "5" / "1259_fsm").write_bytes(b"f" * 64)
        (pg_real / "global" / "pg_filenode.map").write_bytes(b"m" * 64)
        before_real_tree = self._tree_digest(run_real, exclude=(pg_real,))
        before_real_git = self._git_state(run_real / "repo")
        r_real = self.sweep(hours=7, state=state_real, apply=True)
        self.assertEqual(r_real["removed"], 1)
        self.assertEqual(r_real["errors"], [])
        self.assertFalse(pg_real.exists())
        self.assertEqual(self._tree_digest(run_real), before_real_tree)
        self.assertEqual(self._git_state(run_real / "repo"), before_real_git)
        scratch.Sweep._remove(run_real)

        # Multiple PG dirs sharing the same parent AND separate parents are all reclaimed.
        run_multi, state_multi = self._make_ended_run("run-pg-multi-shared")
        pg_a = self._make_pg_dir(run_multi / "shared" / "data-1")
        pg_b = self._make_pg_dir(run_multi / "shared" / "data-2")
        pg_c = self._make_pg_dir(run_multi / "separate" / "data-3")
        before_multi_tree = self._tree_digest(run_multi, exclude=(pg_a, pg_b, pg_c))
        r_multi = self.sweep(hours=7, state=state_multi, apply=True)
        self.assertEqual(r_multi["removed"], 3)
        self.assertEqual(r_multi["errors"], [])
        self.assertFalse(pg_a.exists() or pg_b.exists() or pg_c.exists())
        self.assertEqual(self._tree_digest(run_multi), before_multi_tree)
        scratch.Sweep._remove(run_multi)

        # External write to run_dir/receipt.json after deleting pg1 stops pg2 deletion.
        run_ext, state_ext = self._make_ended_run("run-pg-multi-ext")
        pg1 = self._make_pg_dir(run_ext / "a-first" / "data")
        pg2 = self._make_pg_dir(run_ext / "z-second" / "data")
        real_remove = scratch.Sweep._remove
        removed_targets: list[Path] = []

        def hooked_remove(path: Path) -> None:
            real_remove(path)
            removed_targets.append(path)
            if len(removed_targets) == 1:
                now = scratch.time.time()
                os.utime(run_ext / "receipt.json", (now, now))

        with mock.patch.object(scratch.Sweep, "_remove", staticmethod(hooked_remove)):
            r_ext = self.sweep(hours=7, state=state_ext, apply=True)
        self.assertEqual(r_ext["removed"], 1)
        self.assertEqual(r_ext["errors"], [])
        self.assertFalse(pg1.exists())
        self.assertTrue(pg2.exists())
        scratch.Sweep._remove(run_ext)

    def test_negative_unreadable_same_user_process_keeps_pg_dir(self) -> None:
        # Exact Codex2 repro #3: proc/7171/fd/3 -> pg/PG_VERSION raises PermissionError.
        run1, state1 = self._make_ended_run("run-pg-unreadable-fd3")
        pg1 = self._make_pg_dir(run1 / "m05-a" / "data")
        fd3 = self.proc / "7171" / "fd" / "3"
        fd3.parent.mkdir(parents=True)
        fd3.symlink_to(pg1 / "PG_VERSION")
        real_readlink = os.readlink

        def bad_readlink(path, *args, **kwargs):
            if Path(path) == fd3:
                raise PermissionError(13, "Permission denied", str(path))
            return real_readlink(path, *args, **kwargs)

        with mock.patch.object(scratch.os, "readlink", bad_readlink):
            r1 = self.sweep(hours=7, state=state1, apply=True)
        self.assertEqual(r1["removed"], 0)
        self.assertEqual(r1["errors"], [])
        self.assertTrue(pg1.exists())
        scratch.Sweep._remove(self.proc / "7171")
        scratch.Sweep._remove(run1)

        # Same-user live proc with unreadable fd directory (chmod 0o000) and environ (chmod 0o000).
        if os.geteuid() != 0:
            run2, state2 = self._make_ended_run("run-pg-unreadable-chmod-fd")
            pg2 = self._make_pg_dir(run2 / "m05-a" / "data")
            fd_dir = self.proc / "7172" / "fd"
            fd_dir.mkdir(parents=True)
            fd_dir.chmod(0o000)
            self.addCleanup(lambda p=fd_dir: p.chmod(0o700) if p.exists() else None)
            r2 = self.sweep(hours=7, state=state2, apply=True)
            fd_dir.chmod(0o700)
            self.assertEqual(r2["removed"], 0)
            self.assertEqual(r2["errors"], [])
            self.assertTrue(pg2.exists())
            scratch.Sweep._remove(self.proc / "7172")
            scratch.Sweep._remove(run2)

            run3, state3 = self._make_ended_run("run-pg-unreadable-chmod-env")
            pg3 = self._make_pg_dir(run3 / "m05-a" / "data")
            env_file = self.proc / "7173" / "environ"
            env_file.parent.mkdir(parents=True)
            env_file.write_bytes(b"PGDATA=/tmp/x\0")
            env_file.chmod(0o000)
            self.addCleanup(lambda p=env_file: p.chmod(0o600) if p.exists() else None)
            r3 = self.sweep(hours=7, state=state3, apply=True)
            env_file.chmod(0o600)
            self.assertEqual(r3["removed"], 0)
            self.assertEqual(r3["errors"], [])
            self.assertTrue(pg3.exists())
            scratch.Sweep._remove(self.proc / "7173")
            scratch.Sweep._remove(run3)

        # Real /proc positive test: verified non-dumpable session daemons do not block valid reclamation.
        run_real_proc, state_real_proc = self._make_ended_run("run-pg-real-proc-ok")
        pg_ok = self._make_pg_dir(run_real_proc / "m05-a" / "data")
        daemon_pids = scratch.Sweep.probe_verified_session_daemon_pids(Path("/proc"))
        control = self.spawn_idle_control_child()
        orig_proc = self.proc
        self.proc = Path("/proc")
        try:
            r_ok = self.sweep(
                hours=7,
                state=state_real_proc,
                apply=True,
                proc_entry_provider=self.controlled_real_proc_provider(
                    lambda: [control.pid, *daemon_pids]
                ),
            )
        finally:
            self.proc = orig_proc
        self.assertEqual(r_ok["removed"], 1)
        self.assertEqual(r_ok["errors"], [])
        self.assertFalse(self._last_sweep._busy_unreadable)
        self.assertFalse(pg_ok.exists())
        scratch.Sweep._remove(run_real_proc)

        # Unfiltered real host /proc check: match the sweep's own observation, never a prior probe.
        run_host, state_host = self._make_ended_run("run-pg-real-proc-host")
        pg_host = self._make_pg_dir(run_host / "m05-a" / "data")
        self.proc = Path("/proc")
        try:
            r_host = self.sweep(hours=7, state=state_host, apply=True)
        finally:
            self.proc = orig_proc
        self.assertEqual(r_host["errors"], [])
        if self._last_sweep._busy_unreadable:
            self.assertGreaterEqual(len(self._last_sweep.unreadable_procs), 1)
            self.assertEqual(r_host["removed"], 0)
            self.assertIn(r_host["kept"], ({"in_use": 1}, {"unsaved_git": 1}))
            self.assertTrue(pg_host.exists())
        else:
            self.assertEqual(self._last_sweep.unreadable_procs, ())
            self.assertEqual(r_host["removed"], 1)
            self.assertEqual(r_host["kept"], {"unsaved_git": 1})
            self.assertFalse(pg_host.exists())
        scratch.Sweep._remove(run_host)

    def test_cli_resolves_state_and_status_files_for_live_refresh(self) -> None:
        custom_state = self.repo.parent / "custom-state.json"
        custom_status = self.repo.parent / "custom-status.json"
        custom_state.write_text("{}", encoding="utf-8")
        custom_status.write_text("{}", encoding="utf-8")

        fake_argv = [
            str(scratch.LAUNCHER),
            "--state-file", str(custom_state),
            f"--status-file={custom_status}",
        ]
        with mock.patch.object(scratch.sys, "argv", fake_argv):
            resolved_state, resolved_status = scratch.Sweep._cli_file_paths()
        self.assertEqual(resolved_state, custom_state)
        self.assertEqual(resolved_status, custom_status)

        # End-to-end CLI --apply in controlled real /proc refreshes state/status files and reclaims valid PG dir.
        run_dir, state = self._make_ended_run("run-pg-cli-apply")
        pg = self._make_pg_dir(run_dir / "m05-cli" / "data")
        custom_state.write_text(json.dumps(state), encoding="utf-8")
        cli_report_dir = self.repo.parent / "cli-report"
        settings = dict(
            scratch.scratch_cleanup_settings(self.config),
            run_dir_idle_hours=0,
            protected_idle_hours=720,
        )
        control = self.spawn_idle_control_child()
        cli_argv = [
            str(scratch.LAUNCHER),
            "--settings", json.dumps(settings),
            "--repo-root", str(self.repo),
            "--state-file", str(custom_state),
            "--status-file", str(custom_status),
            "--report-dir", str(cli_report_dir),
            "--apply",
        ]
        rc_ctrl, _stdout_ctrl, stderr_ctrl = self.run_cli_in_controlled_proc(
            cli_argv,
            proc_entry_provider=self.controlled_real_proc_provider(lambda: [control.pid]),
        )
        self.assertEqual(rc_ctrl, 0, stderr_ctrl)
        report_out = json.loads((cli_report_dir / "last-report.json").read_text(encoding="utf-8"))
        self.assertTrue(report_out["applied"])
        self.assertEqual(report_out["removed"], 1)
        self.assertEqual(report_out["errors"], [])
        self.assertFalse(pg.exists())
        self.assertTrue((run_dir / "receipt.json").exists())
        self.assertTrue((run_dir / "patch.diff").exists())
        scratch.Sweep._remove(run_dir)

        # Unmodified CLI --apply subprocess against real host /proc.
        run_sub, state_sub = self._make_ended_run("run-pg-cli-apply-sub")
        pg_sub = self._make_pg_dir(run_sub / "m05-cli-sub" / "data")
        custom_state.write_text(json.dumps(state_sub), encoding="utf-8")
        cli_sub_report_dir = self.repo.parent / "cli-report-sub"
        _nd_pid, stop_nd = self.spawn_non_dumpable_control_child()
        try:
            cli = subprocess.run(
                [
                    sys.executable,
                    str(scratch.LAUNCHER),
                    "--settings", json.dumps(settings),
                    "--repo-root", str(self.repo),
                    "--state-file", str(custom_state),
                    "--status-file", str(custom_status),
                    "--report-dir", str(cli_sub_report_dir),
                    "--apply",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
        finally:
            stop_nd()
        self.assertEqual(cli.returncode, 0, cli.stderr)
        sub_report = json.loads((cli_sub_report_dir / "last-report.json").read_text(encoding="utf-8"))
        self.assertTrue(sub_report["applied"])
        self.assertEqual(sub_report["removed"], 0)
        self.assertEqual(sub_report["kept"], {"in_use": 1})
        self.assertTrue(pg_sub.exists())

    @staticmethod
    def _find_pg_bin_dir() -> Path | None:
        candidates: list[Path] = []
        bundled = importlib.util.find_spec("pgserver")
        if bundled and bundled.origin:
            candidates.append(Path(bundled.origin).parent / "pginstall" / "bin")
        which_initdb = shutil.which("initdb")
        if which_initdb:
            candidates.append(Path(which_initdb).resolve().parent)
        if Path("/usr/lib/postgresql").is_dir():
            candidates.extend(sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True))
        roots_to_search: list[Path] = list(Path(__file__).resolve().parents)
        common_dir_res = subprocess.run(
            ["git", "-C", str(Path(__file__).resolve().parent), "rev-parse", "--git-common-dir"],
            capture_output=True,
            text=True,
            check=False,
        )
        if common_dir_res.returncode == 0 and common_dir_res.stdout.strip():
            common_dir = Path(common_dir_res.stdout.strip())
            if not common_dir.is_absolute():
                common_dir = (Path(__file__).resolve().parent / common_dir).resolve()
            roots_to_search.append(common_dir.parent)
        for root in roots_to_search:
            venv_dir = root / ".venv"
            if venv_dir.is_dir():
                candidates.extend(sorted(venv_dir.glob("lib/python*/site-packages/pgserver/pginstall/bin")))
        for cand in candidates:
            if (cand / "initdb").is_file() and (cand / "postgres").is_file():
                return cand
        return None

    def test_full_tree_pg_allowlist_keeps_unknown_entries_byte_for_byte_and_allows_valid_variants(self) -> None:
        unknown_cases = (
            # Exact Codex2 round-2 repro
            ("base5-screen-tiff", "base/5/screen.tiff", "file", b"II*\0"),
            # Top level
            ("top-unknown-bin", "unknown.bin", "file", b"opaque"),
            ("top-extra-dir", "extra_dir/file", "file", b"nested"),
            ("top-fifo", "pipe", "fifo", None),
            # base/
            ("base-stray-file", "base/stray", "file", b"stray"),
            ("base-non-oid-dir", "base/non_oid/1259", "file", b"bad"),
            ("base5-foo", "base/5/foo", "file", b"foo"),
            ("base5-bak", "base/5/1259.bak", "file", b"bak"),
            ("base5-custom-suffix", "base/5/1259_custom", "file", b"custom"),
            ("base5-nested-dir", "base/5/nested_dir/1259", "file", b"deep"),
            ("base-pgsql-tmp-stray", "base/pgsql_tmp/stray.bin", "file", b"tmp"),
            ("base5-fifo", "base/5/fifo", "fifo", None),
            ("base5-symlink", "base/5/sym", "symlink", None),
            # global/
            ("global-custom-bin", "global/custom.bin", "file", b"gbin"),
            ("global-subdir", "global/subdir/1259", "file", b"gdir"),
            # pg_wal/
            ("pg-wal-notes", "pg_wal/notes", "file", b"walnotes"),
            ("pg-wal-bak", "pg_wal/000000010000000000000001.bak", "file", b"wbak"),
            ("pg-wal-short-hex", "pg_wal/deadbeef", "file", b"short"),
            ("pg-wal-archive-unknown", "pg_wal/archive_status/unknown.ready", "file", b"ar"),
            ("pg-wal-extra-dir", "pg_wal/extra_dir/x", "file", b"wx"),
            ("pg-wal-symlink", "pg_wal/sym", "symlink", None),
            # pg_xact/ and fixed subdirs
            ("pg-xact-readme", "pg_xact/readme", "file", b"readme"),
            ("pg-xact-txt", "pg_xact/0000.txt", "file", b"txt"),
            ("pg-xact-subdir", "pg_xact/sub/0000", "file", b"sub"),
            ("pg-subtrans-stray", "pg_subtrans/stray", "file", b"st"),
            ("pg-multixact-stray", "pg_multixact/stray", "file", b"mx"),
            ("pg-multixact-members-bad", "pg_multixact/members/bad", "file", b"mxb"),
            ("pg-logical-extra", "pg_logical/extra", "file", b"lg"),
            ("pg-stat-extra", "pg_stat/extra.dat", "file", b"stat"),
            ("pg-dynshmem-other", "pg_dynshmem/other", "file", b"dyn"),
            ("pg-tblspc-anything", "pg_tblspc/anything", "file", b"tb"),
            # Exact Codex2 round-3 repro #2 and unknown reports inside log/ / pg_log/
            ("log-reconciliation-report-csv", "log/postgresql-reconciliation-report.csv", "file", b"invoice,total\nfixture,123\n"),
            ("log-reconciliation-report-log", "log/postgresql-reconciliation-report.log", "file", b"report\n"),
            ("pg-log-reconciliation-report-csv", "pg_log/postgresql-reconciliation-report.csv", "file", b"invoice,total\nfixture,123\n"),
            ("log-audit-csv", "log/postgresql-audit.csv", "file", b"a,b\n1,2\n"),
            ("log-date-report-csv", "log/postgresql-2026-12-27-report.csv", "file", b"a,b\n1,2\n"),
            ("log-timestamp-json", "log/postgresql-2026-12-27_041530.json", "file", b"{}\n"),
        )
        outside = self.repo.parent / "allowlist-sym-target.bin"
        outside.write_bytes(b"safe-target")
        for label, rel, kind, payload in unknown_cases:
            with self.subTest(case=label):
                run_dir, state = self._make_ended_run(f"run-pg-al-{label}")
                pg = self._make_pg_dir(run_dir / "m05-a" / "data")
                target = pg / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                if kind == "file":
                    assert payload is not None
                    target.write_bytes(payload)
                elif kind == "fifo":
                    os.mkfifo(target)
                else:
                    target.symlink_to(outside)
                before = self._tree_digest(run_dir)
                report = self.sweep(hours=7, state=state, apply=True)
                self.assertEqual(report["removed"], 0, f"expected keep for {label}")
                self.assertEqual(report["bytes"], 0)
                self.assertEqual(report["errors"], [])
                self.assertEqual(report["kept"], {"unsaved_git": 1})
                self.assertEqual(self._tree_digest(run_dir), before)
                scratch.Sweep._remove(run_dir)
        self.assertEqual(outside.read_bytes(), b"safe-target")

        # Unreadable nested directory inside pg_dir must fail closed and keep the whole tree.
        if os.geteuid() != 0:
            run_u, state_u = self._make_ended_run("run-pg-al-unreadable")
            pg_u = self._make_pg_dir(run_u / "m05-a" / "data")
            locked = pg_u / "base" / "99"
            locked.mkdir(parents=True)
            (locked / "1259").write_bytes(b"keep")
            locked.chmod(0o000)
            self.addCleanup(lambda p=locked: p.chmod(0o700) if p.exists() else None)
            report_u = self.sweep(hours=7, state=state_u, apply=True, expect_errors=True)
            locked.chmod(0o700)
            self.assertEqual(report_u["removed"], 0)
            self.assertEqual(report_u["kept"], {"failed": 1})
            self.assertTrue(any("Permission denied" in err for err in report_u["errors"]))
            self.assertTrue((locked / "1259").exists())
            scratch.Sweep._remove(run_u)

            # Also verify _evaluate_pg_dir fails closed with errors=[] when a nested dir
            # becomes unreadable during evaluation (after inspect()).
            run_u2, state_u2 = self._make_ended_run("run-pg-al-unreadable-eval")
            pg_u2 = self._make_pg_dir(run_u2 / "m05-a" / "data")
            locked2 = pg_u2 / "base" / "99"
            locked2.mkdir(parents=True)
            (locked2 / "1259").write_bytes(b"keep2")
            before_u2 = self._tree_digest(run_u2)
            real_scandir = scratch.os.scandir
            real_eval = scratch.Sweep._evaluate_pg_dir
            in_eval = False

            def wrapped_eval(sweep_self, *args, **kwargs):
                nonlocal in_eval
                in_eval = True
                try:
                    return real_eval(sweep_self, *args, **kwargs)
                finally:
                    in_eval = False

            def wrapped_scandir(path="."):
                if in_eval and Path(path) == locked2:
                    raise PermissionError(errno.EACCES, "Permission denied", str(path))
                return real_scandir(path)

            with (
                mock.patch.object(scratch.Sweep, "_evaluate_pg_dir", wrapped_eval),
                mock.patch.object(scratch.os, "scandir", wrapped_scandir),
            ):
                report_u2 = self.sweep(hours=7, state=state_u2, apply=True)
            self.assertEqual(report_u2["removed"], 0)
            self.assertEqual(report_u2["errors"], [])
            self.assertEqual(report_u2["kept"], {"unsaved_git": 1})
            self.assertEqual(self._tree_digest(run_u2), before_u2)
            scratch.Sweep._remove(run_u2)

        # Valid PostgreSQL relation/WAL/fixed-subdir variants must be cleanly reclaimed.
        run_ok, state_ok = self._make_ended_run("run-pg-al-valid")
        pg_ok = self._make_pg_dir(run_ok / "m05-a" / "data")
        valid_files = (
            "base/5/1259_fsm",
            "base/5/1259_vm",
            "base/5/1259_init",
            "base/5/1259.1",
            "base/5/t3_16390",
            "base/5/pg_filenode.map",
            "base/5/pg_internal.init",
            "base/pgsql_tmp/pgsql_tmp1234.0",
            "global/1262_fsm",
            "global/1262_vm",
            "global/1262_init",
            "global/1262.1",
            "global/pg_filenode.map",
            "global/pg_internal.init",
            "pg_wal/000000010000000000000001",
            "pg_wal/000000010000000000000001.partial",
            "pg_wal/000000010000000000000001.00000028.backup",
            "pg_wal/00000002.history",
            "pg_wal/archive_status/000000010000000000000001.done",
            "pg_wal/archive_status/000000010000000000000001.ready",
            "pg_wal/summaries/0000000100000000000000010000000200000003.summary",
            "pg_xact/0000",
            "pg_subtrans/0000",
            "pg_multixact/members/0000",
            "pg_multixact/offsets/0000",
            "pg_logical/replorigin_checkpoint",
            "pg_stat/pgstat.stat",
            "pg_dynshmem/mmap.12345",
            "log/postgresql-2026-12-27_041530.log",
            "log/postgresql-2026-12-27_041530.csv",
            "log/postgresql-2026-12-27.log",
            "pg_log/postgresql-2026-12-27.csv",
            "log/postgresql-20261227_041530.log",
            "log/postgresql-Sun.log",
        )
        for rel in valid_files:
            fpath = pg_ok / rel
            fpath.parent.mkdir(parents=True, exist_ok=True)
            fpath.write_bytes(b"v")
        before_ok = self._tree_digest(run_ok, exclude=(pg_ok,))
        report_ok = self.sweep(hours=7, state=state_ok, apply=True)
        self.assertEqual(report_ok["removed"], 1)
        self.assertEqual(report_ok["errors"], [])
        self.assertFalse(pg_ok.exists())
        self.assertEqual(self._tree_digest(run_ok), before_ok)
        scratch.Sweep._remove(run_ok)

    def test_open_task_path_normalization_boundaries_and_non_matches(self) -> None:
        run_dir, state = self._make_ended_run("run-pg-check")
        pg = self._make_pg_dir(run_dir / "m05-a" / "data")
        rel_pg = pg.relative_to(self.root).as_posix()
        rel_parent = pg.parent.relative_to(self.root).as_posix()
        rel_run = run_dir.relative_to(self.root).as_posix()

        protected_refs = (
            # Exact Codex2 round-2 repro
            f"check ./{rel_pg}",
            f"./{rel_run}",
            f"./{rel_parent}",
            f"././{rel_run}//{pg.parent.name}/./{pg.name}/",
            f"{rel_pg}",
            f"{rel_parent}",
            f"{rel_run}",
            f"{pg}",
            f"{pg.parent}",
            f"{run_dir}",
            f"{pg}/PG_VERSION",
            f"{pg.parent}/sub/../{pg.name}",
            f"{self.root}/./{rel_pg}/",
            # Quotes and punctuation boundaries
            f'see "./{rel_pg}"',
            f"see './{rel_pg}'",
            f"see `./{rel_pg}`",
            f"(./{rel_pg})",
            f"[./{rel_pg}]",
            f"（./{rel_pg}）",
            f"./{rel_pg}。",
            f"./{rel_pg}，",
            f"./{rel_pg}.",
            f"./{rel_pg},",
            f"./{rel_pg};",
            f"./{rel_pg}!",
            f"path=./{rel_pg}",
            # Markdown bold, italic, strikethrough, underline, and table wrappers (Codex2 R3 #1)
            f"請保留 **./{rel_pg}**",
            f"|PGDATA|./{rel_pg}|",
            f"**./{rel_run}**",
            f"**./{rel_parent}**",
            f"*./{rel_pg}*",
            f"~~./{rel_pg}~~",
            f"__./{rel_pg}__",
            f"_./{rel_pg}_",
            f"| **./{rel_pg}** |",
            f"**{pg}**",
            f"|PGDATA|{pg}|",
        )
        status_file = self.repo / "ai-status.json"
        for text in protected_refs:
            with self.subTest(protected=text):
                doc = json.dumps({"status": "in_progress", "next": text}, ensure_ascii=False)
                report = self.sweep(hours=7, state=state, open_documents=[doc], apply=True)
                self.assertEqual(report["removed"], 0, f"expected protection for {text!r}")
                self.assertEqual(report["errors"], [])
                self.assertTrue((pg / "PG_VERSION").exists())
                # Also verify via ai-status.json status_file path.
                status_file.write_text(
                    json.dumps({"tasks": [{"id": "OPEN-MD", "status": "in_progress", "next": text}]}, ensure_ascii=False),
                    encoding="utf-8",
                )
                try:
                    report_sf = self.sweep(hours=7, state=state, apply=True)
                finally:
                    status_file.unlink(missing_ok=True)
                self.assertEqual(report_sf["removed"], 0, f"expected status_file protection for {text!r}")
                self.assertEqual(report_sf["errors"], [])
                self.assertTrue((pg / "PG_VERSION").exists())

        # Similar-prefix paths must NOT be mistaken for references to pg/run_dir.
        non_matching_refs = (
            f"./{rel_pg}2",
            f"./{rel_pg}-backup",
            f"./{rel_pg}.old",
            f"./{rel_pg}_",
            f"./{rel_run}/m05-ab/data",
            f"./{rel_run}-other/m05-a/data",
            f"{self.root}/{rel_run}-other/m05-a/data",
            f"prefix/{rel_pg}",
            f"./{rel_pg}/../../other/data",
            f"**./{rel_pg}2**",
            f"|PGDATA|./{rel_pg}-backup|",
            f"**./{rel_run}-other**",
            f"**prefix/./{rel_pg}**",
            f"|PGDATA|./{rel_run}/m05-ab/data|",
        )
        probe_sweep = scratch.Sweep(
            scratch.scratch_cleanup_settings(self.config),
            repo_root=self.repo,
            state=state,
            open_documents=[
                json.dumps({"status": "in_progress", "next": ref}) for ref in non_matching_refs
            ] + [json.dumps({"status": "in_progress", "next": f"{pg}2"})],
            apply=False,
            proc=self.proc,
            report_dir=self.report_dir,
        )
        self.assertFalse(probe_sweep._is_pg_dir_open_mentioned(pg, run_dir))

        for ref in non_matching_refs:
            with self.subTest(non_match=ref):
                pg_nm = run_dir / "m05-a" / "data"
                if not pg_nm.exists():
                    self._make_pg_dir(pg_nm)
                doc = json.dumps({"status": "in_progress", "next": f"unrelated {ref}"})
                report = self.sweep(hours=7, state=state, open_documents=[doc], apply=True)
                self.assertEqual(report["removed"], 1, f"expected reclaim despite similar prefix {ref!r}")
                self.assertEqual(report["errors"], [])
                self.assertFalse(pg_nm.exists())

    def test_proc_maps_busy_spaces_deleted_unreadable_and_exiting_process(self) -> None:
        # (a) Fake /proc/<pid>/maps (empty fd dir): normal, spaces, and spaces + (deleted)
        for label, sub in (
            ("plain", "m05-a"),
            ("spaces", "m05 with spaces"),
            ("spaces_deleted", "m05 deleted spaces"),
        ):
            with self.subTest(fake_maps=label):
                run_dir, state = self._make_ended_run(f"run-pg-maps-{label}")
                pg = self._make_pg_dir(run_dir / sub / "data")
                mapped = pg / "base" / "5" / "1259"
                suffix = " (deleted)" if label == "spaces_deleted" else ""
                pdir = self.proc / "7171"
                (pdir / "fd").mkdir(parents=True)
                (pdir / "maps").write_text(
                    f"7f100000-7f102000 r--s 00000000 08:01 12345 {mapped}{suffix}\n",
                    encoding="utf-8",
                )
                report = self.sweep(hours=7, state=state, apply=True)
                self.assertEqual(report["removed"], 0)
                self.assertEqual(report["errors"], [])
                self.assertEqual(report["kept"], {"in_use": 1})
                self.assertTrue((pg / "PG_VERSION").exists())
                scratch.Sweep._remove(pdir)
                scratch.Sweep._remove(run_dir)

        # (b) Real /proc live child process using libc.mmap and closing fd immediately
        run_real, state_real = self._make_ended_run("run-pg-maps-real")
        pg_real = self._make_pg_dir(run_real / "m05-a" / "data")
        target = pg_real / "base" / "5" / "1259"
        child_code = (
            "import ctypes, os, sys\n"
            "p = sys.stdin.readline().strip()\n"
            "libc = ctypes.CDLL('libc.so.6', use_errno=True)\n"
            "libc.mmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_long]\n"
            "libc.mmap.restype = ctypes.c_void_p\n"
            "fd = os.open(p, os.O_RDONLY)\n"
            "addr = libc.mmap(None, 8192, 1, 1, fd, 0)\n"
            "assert addr not in (None, 0, ctypes.c_void_p(-1).value), ctypes.get_errno()\n"
            "os.close(fd)\n"
            "assert ctypes.string_at(addr, 1) == b'p'\n"
            "print('READY', flush=True)\n"
            "sys.stdin.read()\n"
        )
        child = subprocess.Popen(
            [sys.executable, "-c", child_code],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        control = self.spawn_idle_control_child()
        maps_provider = self.controlled_real_proc_provider(lambda: [control.pid, child.pid])
        orig_proc = self.proc
        try:
            assert child.stdin is not None and child.stdout is not None
            child.stdin.write(f"{target}\n")
            child.stdin.flush()
            self.assertEqual(child.stdout.readline().strip(), "READY")
            # Confirm fd really is closed and only /proc/<pid>/maps holds the reference.
            fd_hits = [
                os.readlink(f)
                for f in (Path(f"/proc/{child.pid}/fd")).iterdir()
                if str(target) in os.readlink(f)
            ]
            self.assertEqual(fd_hits, [])
            self.proc = Path("/proc")
            report_live = self.sweep(
                hours=7, state=state_real, apply=True, proc_entry_provider=maps_provider
            )
            self.assertEqual(report_live["removed"], 0)
            self.assertEqual(report_live["errors"], [])
            self.assertEqual(report_live["kept"], {"in_use": 1})
            self.assertFalse(self._last_sweep._busy_unreadable)
            self.assertTrue((pg_real / "PG_VERSION").exists())
        finally:
            self.proc = orig_proc
            if child.stdin and not child.stdin.closed:
                child.stdin.close()
            if child.stdout and not child.stdout.closed:
                child.stdout.close()
            self.assertEqual(child.wait(timeout=10), 0)
        # Once the mapping process has exited, the PG dir is cleanly reclaimed.
        self.proc = Path("/proc")
        try:
            report_after = self.sweep(
                hours=7, state=state_real, apply=True, proc_entry_provider=maps_provider
            )
        finally:
            self.proc = orig_proc
        self.assertEqual(report_after["removed"], 1)
        self.assertEqual(report_after["errors"], [])
        self.assertFalse(self._last_sweep._busy_unreadable)
        self.assertFalse(pg_real.exists())
        scratch.Sweep._remove(run_real)

        # (c) Unreadable same-user /proc/<pid>/maps fails closed and keeps PG dir
        if os.geteuid() != 0:
            run_u, state_u = self._make_ended_run("run-pg-maps-unreadable")
            pg_u = self._make_pg_dir(run_u / "m05-a" / "data")
            maps_file = self.proc / "7174" / "maps"
            maps_file.parent.mkdir(parents=True)
            maps_file.write_text("", encoding="utf-8")
            maps_file.chmod(0o000)
            self.addCleanup(lambda p=maps_file: p.chmod(0o600) if p.exists() else None)
            report_u = self.sweep(hours=7, state=state_u, apply=True)
            maps_file.chmod(0o600)
            self.assertEqual(report_u["removed"], 0)
            self.assertEqual(report_u["errors"], [])
            self.assertEqual(report_u["kept"], {"in_use": 1})
            self.assertTrue((pg_u / "PG_VERSION").exists())
            scratch.Sweep._remove(self.proc / "7174")
            scratch.Sweep._remove(run_u)

        # (d) Process exiting during /proc/<pid>/maps read does not count as busy
        real_read_bytes = Path.read_bytes
        for exit_exc in (
            ProcessLookupError(errno.ESRCH, "No such process"),
            FileNotFoundError(errno.ENOENT, "No such file or directory"),
            "vanished_after_eacces",
        ):
            with self.subTest(exit_case=type(exit_exc).__name__ if isinstance(exit_exc, BaseException) else exit_exc):
                run_e, state_e = self._make_ended_run("run-pg-maps-exit")
                pg_e = self._make_pg_dir(run_e / "m05-a" / "data")
                exit_proc = self.proc / "7175"
                exit_maps = exit_proc / "maps"
                exit_proc.mkdir(parents=True)
                exit_maps.write_text("", encoding="utf-8")

                def exiting_read_bytes(path_self: Path, *args, **kwargs):
                    if path_self == exit_maps:
                        if exit_exc == "vanished_after_eacces":
                            shutil.rmtree(exit_proc, ignore_errors=True)
                            raise PermissionError(errno.EACCES, "Permission denied", str(path_self))
                        raise exit_exc
                    return real_read_bytes(path_self, *args, **kwargs)

                with mock.patch.object(Path, "read_bytes", exiting_read_bytes):
                    report_e = self.sweep(hours=7, state=state_e, apply=True)
                self.assertEqual(report_e["removed"], 1)
                self.assertEqual(report_e["errors"], [])
                self.assertFalse(pg_e.exists())
                if exit_proc.exists():
                    scratch.Sweep._remove(exit_proc)
                scratch.Sweep._remove(run_e)

    def test_real_initdb_started_and_stopped_pg_dir_is_reclaimed(self) -> None:
        pg_bin = self._find_pg_bin_dir()
        if pg_bin is None:
            self.skipTest("PostgreSQL binaries not available")
        env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
        env["LC_ALL"] = "C"

        run_dir, state = self._make_ended_run("run-pg-real-initdb")
        # 1. initdb + single-user mode DDL/DML/CHECKPOINT
        pg_single = run_dir / "m05-single" / "data"
        pg_single.parent.mkdir(parents=True)
        subprocess.run(
            [pg_bin / "initdb", "-D", pg_single, "-U", "postgres", "-A", "trust", "--no-locale", "-E", "UTF8"],
            check=True,
            env=env,
            capture_output=True,
        )
        subprocess.run(
            [
                pg_bin / "postgres", "--single", "-j", "-D", pg_single,
                "-c", "shared_memory_type=mmap", "-c", "dynamic_shared_memory_type=mmap",
                "postgres",
            ],
            input="CREATE TABLE t1(id int); INSERT INTO t1 VALUES (1); CHECKPOINT;\n\n",
            text=True,
            check=True,
            env=env,
            capture_output=True,
        )

        # 2. initdb + pg_ctl start (Unix socket only, no TCP) + psql DDL/DML/VACUUM/CHECKPOINT + stop
        pg_ctl_dir = run_dir / "m05-pgctl" / "data"
        pg_ctl_dir.parent.mkdir(parents=True)
        subprocess.run(
            [pg_bin / "initdb", "-D", pg_ctl_dir, "-U", "postgres", "-A", "trust", "--no-locale", "-E", "UTF8"],
            check=True,
            env=env,
            capture_output=True,
        )
        sock_dir = self.repo.parent / "pg-sock"
        sock_dir.mkdir()
        server_log = self.repo.parent / "pg-ctl-server.log"
        subprocess.run(
            [pg_bin / "pg_ctl", "-D", pg_ctl_dir, "-l", server_log, "-w", "start", "-o", f"-h '' -k {sock_dir}"],
            check=True,
            env=env,
            capture_output=True,
        )
        try:
            sql = (
                "CREATE TABLE t2(id serial primary key, v text);"
                "CREATE UNLOGGED TABLE t_u(id int);"
                "CREATE TEMP TABLE t_tmp(id int);"
                "INSERT INTO t2(v) SELECT repeat(chr(97), 200) FROM generate_series(1, 200);"
                "INSERT INTO t_u VALUES (1);"
                "INSERT INTO t_tmp VALUES (1);"
                "BEGIN; SAVEPOINT s1; INSERT INTO t2(v) VALUES (chr(98)); RELEASE SAVEPOINT s1; COMMIT;"
                "NOTIFY ch1, 'hello';"
                "VACUUM FULL t2;"
                "CHECKPOINT;"
            )
            subprocess.run(
                [pg_bin / "psql", "-X", "-q", "-h", str(sock_dir), "-U", "postgres", "-d", "postgres"],
                input=sql,
                text=True,
                check=True,
                env=env,
                capture_output=True,
            )
        finally:
            subprocess.run(
                [pg_bin / "pg_ctl", "-D", pg_ctl_dir, "-m", "fast", "-w", "stop"],
                check=True,
                env=env,
                capture_output=True,
            )

        before_tree = self._tree_digest(run_dir, exclude=(pg_single, pg_ctl_dir))
        before_git = self._git_state(run_dir / "repo")
        control = self.spawn_idle_control_child()
        initdb_provider = self.controlled_real_proc_provider(lambda: [control.pid])
        orig_proc = self.proc
        self.proc = Path("/proc")
        try:
            report = self.sweep(
                hours=7, state=state, apply=True, proc_entry_provider=initdb_provider
            )
        finally:
            self.proc = orig_proc
        self.assertEqual(report["removed"], 2)
        self.assertGreater(report["bytes"], 0)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["kept"], {"unsaved_git": 1})
        self.assertFalse(self._last_sweep._busy_unreadable)
        self.assertFalse(pg_single.exists())
        self.assertFalse(pg_ctl_dir.exists())
        self.assertEqual(self._tree_digest(run_dir), before_tree)
        self.assertEqual(self._git_state(run_dir / "repo"), before_git)

        # 3. Real initdb dir with an unknown nested file must be preserved byte-for-byte.
        pg_dirty = run_dir / "m05-dirty" / "data"
        pg_dirty.parent.mkdir(parents=True)
        subprocess.run(
            [pg_bin / "initdb", "-D", pg_dirty, "-U", "postgres", "-A", "trust", "--no-locale", "-E", "UTF8"],
            check=True,
            env=env,
            capture_output=True,
        )
        (pg_dirty / "base" / "5" / "screen.tiff").write_bytes(b"II*\0")
        before_dirty = self._tree_digest(run_dir)
        self.proc = Path("/proc")
        try:
            report_dirty = self.sweep(
                hours=7, state=state, apply=True, proc_entry_provider=initdb_provider
            )
        finally:
            self.proc = orig_proc
        self.assertEqual(report_dirty["removed"], 0)
        self.assertEqual(report_dirty["errors"], [])
        self.assertEqual(report_dirty["kept"], {"unsaved_git": 1})
        self.assertFalse(self._last_sweep._busy_unreadable)
        self.assertEqual(self._tree_digest(run_dir), before_dirty)

    def test_real_non_dumpable_same_user_fd_keeps_in_dry_run_and_apply_then_reclaims_after_exit(self) -> None:
        import ctypes

        def _spawn_holding_child(target: Path, *, spoof_comm: bytes | None = None):
            r_ready, w_ready = os.pipe()
            r_stop, w_stop = os.pipe()
            pid = os.fork()
            if pid == 0:
                try:
                    os.close(r_ready)
                    os.close(w_stop)
                    held = os.open(str(target), os.O_RDONLY)
                    libc = ctypes.CDLL(None)
                    if spoof_comm is not None:
                        libc.prctl(15, spoof_comm, 0, 0, 0)  # PR_SET_NAME
                    rc = libc.prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE = 0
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
            fd_str, rc_str = msg.split(":")
            return pid, int(fd_str), int(rc_str), w_stop

        def _stop_child(pid: int, w_stop: int) -> None:
            try:
                os.write(w_stop, b"x")
            except OSError:
                pass
            try:
                os.close(w_stop)
            except OSError:
                pass
            os.waitpid(pid, 0)

        # (a) Exact Codex2 R3 repro #3 + apply + reclaim after child exits
        control = self.spawn_idle_control_child()
        run_dir, state = self._make_ended_run("review-fd")
        pg = self._make_pg_dir(run_dir / "m05-a" / "data")
        orig_proc = self.proc
        self.proc = Path("/proc")
        pid, held_fd, prctl_rc, w_stop = _spawn_holding_child(pg / "PG_VERSION")
        fd_provider = self.controlled_real_proc_provider(lambda: [control.pid, pid])
        try:
            self.assertEqual(prctl_rc, 0)
            proc_dir = Path(f"/proc/{pid}")
            fd_dir = proc_dir / "fd"
            self.assertEqual(proc_dir.lstat().st_uid, os.getuid())
            if os.geteuid() != 0:
                self.assertEqual(fd_dir.lstat().st_uid, 0)
                with self.assertRaises(PermissionError) as ctx:
                    os.readlink(fd_dir / str(held_fd))
                self.assertEqual(ctx.exception.errno, errno.EACCES)
            dry_report = self.sweep(
                hours=7, state=state, apply=False, proc_entry_provider=fd_provider
            )
            self.assertEqual(dry_report["removed"], 0)
            self.assertEqual(dry_report["bytes"], 0)
            self.assertEqual(dry_report["errors"], [])
            self.assertEqual(dry_report["kept"], {"in_use": 1})
            self.assertTrue(self._last_sweep._busy_unreadable)
            self.assertTrue(any(r["pid"] == str(pid) for r in self._last_sweep.unreadable_procs))
            self.assertTrue(pg.exists())
            apply_report = self.sweep(
                hours=7, state=state, apply=True, proc_entry_provider=fd_provider
            )
            self.assertEqual(apply_report["removed"], 0)
            self.assertEqual(apply_report["bytes"], 0)
            self.assertEqual(apply_report["errors"], [])
            self.assertEqual(apply_report["kept"], {"in_use": 1})
            self.assertTrue(self._last_sweep._busy_unreadable)
            self.assertTrue(any(r["pid"] == str(pid) for r in self._last_sweep.unreadable_procs))
            self.assertTrue(pg.exists())
        finally:
            _stop_child(pid, w_stop)
            self.proc = orig_proc

        self.proc = Path("/proc")
        try:
            after_report = self.sweep(
                hours=7, state=state, apply=True, proc_entry_provider=fd_provider
            )
        finally:
            self.proc = orig_proc
        self.assertEqual(after_report["removed"], 1)
        self.assertGreater(after_report["bytes"], 0)
        self.assertEqual(after_report["errors"], [])
        self.assertEqual(after_report["kept"], {"unsaved_git": 1})
        self.assertFalse(self._last_sweep._busy_unreadable)
        self.assertFalse(pg.exists())
        scratch.Sweep._remove(run_dir)

        # (b) PR_SET_DUMPABLE=0 child spoofing PR_SET_NAME="gpg-agent" must still be kept.
        run_spoof, state_spoof = self._make_ended_run("review-fd-spoof")
        pg_spoof = self._make_pg_dir(run_spoof / "m05-a" / "data")
        self.proc = Path("/proc")
        pid_s, _held_s, rc_s, w_stop_s = _spawn_holding_child(
            pg_spoof / "PG_VERSION", spoof_comm=b"gpg-agent\0"
        )
        spoof_provider = self.controlled_real_proc_provider(lambda: [control.pid, pid_s])
        try:
            self.assertEqual(rc_s, 0)
            rep_spoof = self.sweep(
                hours=7, state=state_spoof, apply=False, proc_entry_provider=spoof_provider
            )
            self.assertEqual(rep_spoof["removed"], 0)
            self.assertEqual(rep_spoof["bytes"], 0)
            self.assertEqual(rep_spoof["errors"], [])
            self.assertEqual(rep_spoof["kept"], {"in_use": 1})
            self.assertTrue(self._last_sweep._busy_unreadable)
            self.assertTrue(any(r["pid"] == str(pid_s) for r in self._last_sweep.unreadable_procs))
            self.assertTrue(pg_spoof.exists())
        finally:
            _stop_child(pid_s, w_stop_s)
            self.proc = orig_proc
        scratch.Sweep._remove(run_spoof)

        # (c) Fake /proc: root-owned unreadable fd on non-postgres process must fail closed.
        run_root_fd, state_root_fd = self._make_ended_run("review-fd-root-subentry")
        pg_root_fd = self._make_pg_dir(run_root_fd / "m05-a" / "data")
        fake_pid = self.proc / "8282"
        fake_fd_dir = fake_pid / "fd"
        fake_fd_dir.mkdir(parents=True)
        (fake_pid / "cmdline").write_bytes(b"python3\x00worker.py\x00")
        (fake_pid / "status").write_text(
            f"Name:\tpython3\nState:\tS (sleeping)\nPPid:\t1\nUid:\t{os.getuid()}\t{os.getuid()}\t{os.getuid()}\t{os.getuid()}\n",
            encoding="utf-8",
        )
        real_iterdir = Path.iterdir
        real_lstat = Path.lstat

        class _RootStat:
            def __init__(self, wrapped):
                self._wrapped = wrapped
                self.st_uid = 0

            def __getattr__(self, name):
                return getattr(self._wrapped, name)

        def fake_iterdir_root(path_self: Path):
            if path_self == fake_fd_dir:
                raise PermissionError(errno.EACCES, "Permission denied", str(path_self))
            return real_iterdir(path_self)

        def fake_lstat_root(path_self: Path, *args, **kwargs):
            st = real_lstat(path_self, *args, **kwargs)
            if path_self == fake_fd_dir:
                return _RootStat(st)
            return st

        with (
            mock.patch.object(Path, "iterdir", fake_iterdir_root),
            mock.patch.object(Path, "lstat", fake_lstat_root),
        ):
            rep_root = self.sweep(hours=7, state=state_root_fd, apply=True)
        self.assertEqual(rep_root["removed"], 0)
        self.assertEqual(rep_root["errors"], [])
        self.assertEqual(rep_root["kept"], {"in_use": 1})
        self.assertTrue(pg_root_fd.exists())
        scratch.Sweep._remove(fake_pid)
        scratch.Sweep._remove(run_root_fd)

        # (d) Fake /proc: unreadable cmdline fails closed.
        if os.geteuid() != 0:
            run_cmd, state_cmd = self._make_ended_run("review-unreadable-cmd")
            pg_cmd = self._make_pg_dir(run_cmd / "m05-a" / "data")
            fake_cmd_pid = self.proc / "8283"
            fake_cmd_pid.mkdir(parents=True)
            cmd_file = fake_cmd_pid / "cmdline"
            cmd_file.write_bytes(b"python3\x00")
            cmd_file.chmod(0o000)
            self.addCleanup(lambda p=cmd_file: p.chmod(0o600) if p.exists() else None)
            rep_cmd = self.sweep(hours=7, state=state_cmd, apply=True)
            cmd_file.chmod(0o600)
            self.assertEqual(rep_cmd["removed"], 0)
            self.assertEqual(rep_cmd["errors"], [])
            self.assertEqual(rep_cmd["kept"], {"in_use": 1})
            self.assertTrue(pg_cmd.exists())
            scratch.Sweep._remove(fake_cmd_pid)
            scratch.Sweep._remove(run_cmd)

        # (e) Fake /proc: verified systemd --user gpg-agent passes; breaking any signal fails closed.
        uid = os.getuid()
        systemd_pid = self.proc / "9001"
        systemd_pid.mkdir(parents=True)
        (systemd_pid / "cmdline").write_bytes(b"/usr/lib/systemd/systemd\x00--user\x00")
        (systemd_pid / "status").write_text(
            f"Name:\tsystemd\nState:\tS (sleeping)\nPPid:\t1\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n",
            encoding="utf-8",
        )
        gpg_pid = self.proc / "9002"
        gpg_fd = gpg_pid / "fd"
        gpg_fd.mkdir(parents=True)
        (gpg_pid / "cmdline").write_bytes(b"/usr/bin/gpg-agent\x00--supervised\x00")
        (gpg_pid / "status").write_text(
            f"Name:\tgpg-agent\nState:\tS (sleeping)\nPPid:\t9001\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n",
            encoding="utf-8",
        )
        (gpg_pid / "cgroup").write_text(
            f"0::/user.slice/user-{uid}.slice/user@{uid}.service/app.slice/gpg-agent.service\n",
            encoding="utf-8",
        )

        def fake_iterdir_gpg(path_self: Path):
            if path_self == gpg_fd:
                raise PermissionError(errno.EACCES, "Permission denied", str(path_self))
            return real_iterdir(path_self)

        # All signals valid -> reclaimed
        run_gpg_ok, state_gpg_ok = self._make_ended_run("review-gpg-ok")
        pg_gpg_ok = self._make_pg_dir(run_gpg_ok / "m05-a" / "data")
        with mock.patch.object(Path, "iterdir", fake_iterdir_gpg):
            rep_gpg_ok = self.sweep(hours=7, state=state_gpg_ok, apply=True)
        self.assertEqual(rep_gpg_ok["removed"], 1)
        self.assertEqual(rep_gpg_ok["errors"], [])
        self.assertFalse(pg_gpg_ok.exists())
        scratch.Sweep._remove(run_gpg_ok)

        # Wrong cgroup -> fail closed
        (gpg_pid / "cgroup").write_text(
            f"0::/user.slice/user-{uid}.slice/user@{uid}.service/app.slice/other.service\n",
            encoding="utf-8",
        )
        run_gpg_cg, state_gpg_cg = self._make_ended_run("review-gpg-bad-cg")
        pg_gpg_cg = self._make_pg_dir(run_gpg_cg / "m05-a" / "data")
        with mock.patch.object(Path, "iterdir", fake_iterdir_gpg):
            rep_gpg_cg = self.sweep(hours=7, state=state_gpg_cg, apply=True)
        self.assertEqual(rep_gpg_cg["removed"], 0)
        self.assertEqual(rep_gpg_cg["kept"], {"in_use": 1})
        self.assertTrue(pg_gpg_cg.exists())
        scratch.Sweep._remove(run_gpg_cg)

        # Restore cgroup, break parent cmdline -> fail closed
        (gpg_pid / "cgroup").write_text(
            f"0::/user.slice/user-{uid}.slice/user@{uid}.service/app.slice/gpg-agent.service\n",
            encoding="utf-8",
        )
        (systemd_pid / "cmdline").write_bytes(b"/bin/bash\x00")
        run_gpg_pp, state_gpg_pp = self._make_ended_run("review-gpg-bad-parent")
        pg_gpg_pp = self._make_pg_dir(run_gpg_pp / "m05-a" / "data")
        with mock.patch.object(Path, "iterdir", fake_iterdir_gpg):
            rep_gpg_pp = self.sweep(hours=7, state=state_gpg_pp, apply=True)
        self.assertEqual(rep_gpg_pp["removed"], 0)
        self.assertEqual(rep_gpg_pp["kept"], {"in_use": 1})
        self.assertTrue(pg_gpg_pp.exists())
        scratch.Sweep._remove(run_gpg_pp)
        scratch.Sweep._remove(gpg_pid)
        scratch.Sweep._remove(systemd_pid)


if __name__ == "__main__":
    unittest.main()
