#!/usr/bin/env python3
"""Acceptance tests for reclaiming worker scratch space.

/tmp filled three development hosts because nothing in the supervisor owned
it. The cases that matter are the ways a sweep does damage: deleting what a
live process, an active run or a registered worktree still uses, or deleting
commits that exist nowhere else.
"""
from __future__ import annotations

import fcntl
import getpass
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
        for path in (self.root, self.repo, self.proc):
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

    def sweep(self, *, hours: float = 30.0, state=None, documents=(), apply=True, **settings):
        self.offset = hours * 3600.0
        self.config["supervisor"]["scratch_cleanup"].update(settings)
        sweep = scratch.Sweep(
            scratch.scratch_cleanup_settings(self.config),
            repo_root=self.repo, state=state or {}, documents=documents, apply=apply, proc=self.proc,
        )
        report = sweep.run()
        self.assertEqual(report["errors"], [])
        return report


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
        child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], cwd=path, stdin=subprocess.PIPE)
        self.addCleanup(child.wait)
        self.addCleanup(child.stdin.close)
        self.proc = Path("/proc")
        self.assertEqual(self.sweep(hours=999)["kept"], {"in_use": 1})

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
        started: list[subprocess.Popen] = []
        real = subprocess.Popen

        def launch(*args, **kwargs):
            started.append(real(*args, **kwargs))
            return started[-1]

        state: dict = {}
        with mock.patch.object(scratch.subprocess, "Popen", side_effect=launch):
            scratch.maintain_scratch_cleanup(self.config, state)
        report_dir = self.repo / ".orchestrator/scratch-cleanup"
        self.assertEqual(started[0].wait(timeout=60), 0, (report_dir / "stderr.log").read_text())
        self.assertFalse(old.exists())
        self.assertTrue(scratch.maintain_scratch_cleanup(self.config, state))
        self.assertEqual(state["disk_guard"]["scratch_cleanup"]["last_report"]["removed"], 1)
        self.assertFalse(scratch.maintain_scratch_cleanup(self.config, state))
        self.assertIn("scratch_cleanup", (self.repo / "ai-activity-log.jsonl").read_text())
        self.assertIn("round-1", next(report_dir.glob("[0-9]*.jsonl")).read_text())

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
        with mock.patch.object(sys, "argv", argv), mock.patch.object(
            cli.os, "nice", return_value=0
        ), mock.patch.object(scratch.Sweep, "inspect", failing_inspect), redirect_stdout(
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


if __name__ == "__main__":
    unittest.main()
