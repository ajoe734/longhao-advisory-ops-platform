#!/usr/bin/env python3
"""Regression tests for DEV-FIX-6AB09F75249C24E2 pre-merge scratch isolation.

Ensures:
1. An open SSH login does not stop the sweep, but only when root's own sshd
   processes vouch for it. Any other unreadable process still fails closed.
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
import getpass
import importlib.util
import io
import json
import os
import socket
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

    def _ssh_login(self, comm="sshd", *, session=None, parent=None, listener=None, sockets=""):
        """A fake login: root's listener 776, root's [priv] 800, the user's half 900."""
        uid = os.getuid()
        scope = f"/user.slice/user-{uid}.slice/session-958.scope"
        spec = {
            "776": dict(name="sshd", ppid=1, uid=0, cgroup="/system.slice/ssh.service",
                        cmd="sshd: /usr/sbin/sshd -D [listener]"),
            "800": dict(name=comm, ppid=776, uid=0, cgroup=scope, cmd=f"{comm}: alice [priv]"),
            "900": dict(name=comm, ppid=800, uid=uid, cgroup=scope, cmd=f"{comm}: alice@notty"),
        }
        for pid, change in (("776", listener), ("800", parent), ("900", session)):
            spec[pid].update(change or {})
        for pid, row in spec.items():
            entry = self.proc / pid
            (entry / "fd").mkdir(parents=True)
            (entry / "cmdline").write_bytes(row["cmd"].encode() + b"\0")
            uids = "\t".join(str(value) for value in row.get("uids", [row["uid"]] * 4))
            (entry / "status").write_text(
                f"Name:\t{row['name']}\nState:\t{row.get('state', 'S (sleeping)')}\n"
                f"PPid:\t{row['ppid']}\nUid:\t{uids}\n",
                encoding="utf-8",
            )
            (entry / "cgroup").write_text(f"0::{row['cgroup']}\n", encoding="utf-8")
        if sockets is not None:
            (self.proc / "net").mkdir()
            (self.proc / "net" / "unix").write_text(
                "Num       RefCount Protocol Flags    Type St Inode Path\n" + sockets, encoding="utf-8"
            )
        return {pid: row["uid"] for pid, row in spec.items()}

    def _sweep_with_login(self, owners, *, denied=("900",), owner_override=None, provider=None):
        """Sweep while `denied` refuse inspection and /proc shows `owners`."""
        owners = {**owners, **(owner_override or {})}
        real_iterdir, real_lstat = Path.iterdir, Path.lstat
        proc = self.proc

        class Owned:
            def __init__(self, wrapped, uid):
                self._wrapped, self.st_uid = wrapped, uid

            def __getattr__(self, name):
                return getattr(self._wrapped, name)

        def iterdir(path):
            if path.name == "fd" and path.parent.parent == proc and path.parent.name in denied:
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            return real_iterdir(path)

        def lstat(path, *args, **kwargs):
            info = real_lstat(path, *args, **kwargs)
            return Owned(info, owners[path.name]) if path.parent == proc and path.name in owners else info

        with mock.patch.object(Path, "iterdir", iterdir), mock.patch.object(Path, "lstat", lstat):
            return self._sweep(hours=999, proc_entry_provider=provider)

    def _reset_proc(self) -> None:
        scratch.Sweep._remove(self.proc)
        self.proc.mkdir()

    def test_an_open_ssh_login_does_not_stop_the_sweep(self) -> None:
        for comm in ("sshd", "sshd-session"):
            with self.subTest(comm=comm):
                litter = self._entry(f"litter-{comm}")
                report, sw = self._sweep_with_login(self._ssh_login(comm))
                self.assertEqual((report["removed"], report["kept"], report["errors"]), (1, {}, []))
                self.assertFalse(sw._busy_unreadable)
                self.assertFalse(litter.exists())
                self._reset_proc()

    def test_anything_short_of_a_verified_ssh_login_still_stops_the_sweep(self) -> None:
        uid = os.getuid()
        other = "/user.slice/user-{0}.slice/session-7.scope".format(uid)
        cases = {
            "child of the login, e.g. internal-sftp": dict(session={"ppid": 901}),
            "parent belongs to the user": dict(owner_override={"800": uid}),
            "parent has one non-root uid": dict(parent={"uids": [0, uid, 0, 0]}),
            "listener has one non-root uid": dict(listener={"uids": [0, 0, uid, 0]}),
            "session has one foreign uid": dict(session={"uids": [uid, uid, uid, uid + 1]}),
            "listener is another root program": dict(listener={"name": "cron"}),
            "parent is another root program": dict(parent={"name": "sudo", "cmd": "sudo -u alice x"}),
            "parent is init": dict(session={"ppid": 1}),
            "parent has exited": dict(parent={"state": "Z (zombie)"}),
            "parent may have exited": dict(parent={"state": ""}),
            "listener has exited": dict(listener={"state": "X (dead)"}),
            "listener may have exited": dict(listener={"state": ""}),
            "session may have exited": dict(session={"state": ""}),
            "parent in another session": dict(parent={"cgroup": other}),
            "listener belongs to the user": dict(owner_override={"776": uid}),
            "listener outside the ssh service": dict(listener={"cgroup": "/user.slice/x.scope"}),
            "listener not started by init": dict(listener={"ppid": 4242}),
            "process outside a login session": dict(
                session={"cgroup": f"/user.slice/user-{uid}.slice/user@{uid}.service/app.slice/a.service"}),
            "another program": dict(session={"name": "python3", "cmd": "python3: alice@notty"}),
            "another title": dict(session={"cmd": "/usr/bin/python3"}),
            "title names a run directory": dict(session={"cmd": "sshd: orch-0123456789"}),
            "bound sockets cannot be listed": dict(sockets=None),
        }
        for label, change in cases.items():
            with self.subTest(label):
                override = change.pop("owner_override", None)
                litter = self._entry("litter")
                report, sw = self._sweep_with_login(self._ssh_login(**change), owner_override=override)
                self.assertEqual((report["removed"], report["kept"]), (0, {"in_use": 1}))
                self.assertTrue(sw._busy_unreadable)
                self.assertTrue(litter.exists())
                scratch.Sweep._remove(litter)
                self._reset_proc()

    def test_a_login_whose_title_names_the_root_still_stops_the_sweep(self) -> None:
        self._short_root()
        self._entry("litter")
        report, sw = self._sweep_with_login(self._ssh_login(session={"cmd": f"sshd: {self.root}/x"}))
        self.assertEqual((report["removed"], report["kept"]), (0, {"in_use": 1}))
        self.assertTrue(sw._busy_unreadable)

    def test_an_unreadable_process_beside_a_login_still_stops_the_sweep(self) -> None:
        litter = self._entry("litter")
        owners = self._ssh_login()
        stranger = self.proc / "901"
        (stranger / "fd").mkdir(parents=True)
        uid = os.getuid()
        (stranger / "cmdline").write_bytes(b"sshd: alice@internal-sftp\0")
        (stranger / "status").write_text(
            f"Name:\tsshd\nState:\tS (sleeping)\nPPid:\t900\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n",
            encoding="utf-8",
        )
        (stranger / "cgroup").write_text((self.proc / "900" / "cgroup").read_text(), encoding="utf-8")
        report, sw = self._sweep_with_login(owners, denied=("900", "901"))
        self.assertEqual((report["removed"], report["kept"]), (0, {"in_use": 1}))
        self.assertEqual({row["pid"] for row in sw.unreadable_procs}, {"901"})
        self.assertTrue(litter.exists())

    def test_sockets_bound_by_a_login_keep_their_directory(self) -> None:
        agent, litter = self._entry("forwarded-Ab12"), self._entry("litter")
        line = "0000000000000000: 00000002 00000000 00010000 0001 01 4242 {0}\n"
        sockets = line.format(f"{agent}/agent.900") + line.format("@abstract") + line.format("/run/x.sock")
        report, _ = self._sweep_with_login(self._ssh_login(sockets=sockets))
        self.assertEqual((report["removed"], report["kept"]), (1, {"in_use": 1}))
        self.assertTrue(agent.exists())
        self.assertFalse(litter.exists())

    def _bind(self, address: str, *, cwd: Path | None = None) -> str:
        """Bind a real socket for the rest of the test; the kernel's line for it."""
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(listener.close)
        before = os.getcwd()
        os.chdir(cwd or before)
        try:
            listener.bind(address)
        finally:
            os.chdir(before)
        table = Path("/proc/net/unix").read_text(encoding="utf-8", errors="surrogateescape")
        return next(line for line in table.splitlines() if line.endswith(f" {address}")) + "\n"

    def _short_root(self) -> None:
        """A root that fits a socket address and, unlike a worker's TMPDIR, has no `orch-`."""
        base = TemporaryDirectory(dir="/tmp", prefix="premerge-")
        self.addCleanup(base.cleanup)
        self.root = Path(base.name).resolve() / "scratch"
        self.root.mkdir()
        self.config["supervisor"]["scratch_cleanup"]["root"] = str(self.root)

    def test_a_bound_socket_keeps_its_directory_however_its_path_is_spelled(self) -> None:
        spellings = {
            "plain": "{root}/active/s",
            "double slash": "{root}//active/s",
            "dot": "{root}/./active/s",
            "dot dot": "{root}/active/../active/s",
            "symlink": "{root}/../alias/active/s",
            "relative": "s",
            "looks abstract": "@s",
        }
        for label, spelling in spellings.items():
            with self.subTest(label):
                self._short_root()
                self._reset_proc()
                (self.root.parent / "alias").symlink_to(self.root)
                address = spelling.format(root=self.root)
                active, litter = self._entry("active"), self._entry("litter")
                owners = self._ssh_login(sockets=self._bind(address, cwd=active))
                report, sw = self._sweep_with_login(owners)
                self.assertEqual((report["removed"], report["kept"]), (1, {"in_use": 1}))
                self.assertFalse(sw._busy_unreadable)
                self.assertTrue(active.exists())
                self.assertFalse(litter.exists())

    def test_a_bound_socket_keeps_a_directory_renamed_since(self) -> None:
        self._short_root()
        line = self._bind(f"{self._entry('before')}/s")
        (self.root / "before").rename(self.root / "after")
        litter = self._entry("litter")
        report, _ = self._sweep_with_login(self._ssh_login(sockets=line))
        self.assertEqual((report["removed"], report["kept"]), (1, {"in_use": 1}))
        self.assertTrue((self.root / "after").exists())
        self.assertFalse(litter.exists())

    def test_a_bound_socket_keeps_its_pytest_run(self) -> None:
        base = f"pytest-of-{getpass.getuser()}"
        for unlinked in (False, True):
            with self.subTest(unlinked=unlinked):
                self._short_root()
                self._reset_proc()
                runs = [self._entry(f"{base}/pytest-{number}") for number in range(1, 6)]
                line = self._bind(f"{runs[0]}/s")
                if unlinked:  # Only the kernel's list still names the run.
                    (runs[0] / "s").unlink()
                report, sw = self._sweep_with_login(self._ssh_login(sockets=line))
                self.assertEqual((report["removed"], report["kept"]), (1, {"in_use": 1}))
                self.assertEqual([entry["name"] for entry in sw.entries], [f"{base}/pytest-2"])
                self.assertEqual([run.exists() for run in runs], [True, False, True, True, True])

    def test_a_login_that_stops_checking_out_mid_sweep_keeps_everything(self) -> None:
        """Spoil each read of the login's identity in turn, up to the last before removal."""
        real_read = Path.read_text
        watched = [(pid, entry) for pid in ("900", "800", "776") for entry in ("status", "cgroup")]
        reads: list[tuple[str, str]] = []

        def run(spoil_at: int | None, spoil) -> tuple[dict, scratch.Sweep]:
            reads.clear()

            def read_text(path, *args, **kwargs):
                key = (path.parent.name, path.name)
                if path.parent.parent != self.proc or key not in watched:
                    return real_read(path, *args, **kwargs)
                reads.append(key)
                text = real_read(path, *args, **kwargs)
                return spoil(path, text) if len(reads) - 1 == spoil_at else text

            scratch.Sweep._remove(self.root)
            self._entry("litter")
            with mock.patch.object(Path, "read_text", read_text):
                # Only the login is inspected, so every read of its ancestors is evidence.
                return self._sweep_with_login(owners, provider=lambda proc: [proc / "900"])

        def refuse(path, _text):
            raise PermissionError(errno.EACCES, "Permission denied", str(path))

        def vanish(path, _text):
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", str(path))

        def change(path, text):
            return text.replace("sshd", "cron") if path.name == "status" else "0::/other.scope\n"

        # A process that cannot be inspected may show root as its owner in /proc.
        owners = {**self._ssh_login(), "900": 0}
        report, _ = run(None, None)
        self.assertEqual(report["removed"], 1)
        self.assertEqual(set(reads), set(watched))
        for index in range(len(reads)):
            for spoil in (refuse, vanish, change):
                with self.subTest(read=index, spoil=spoil.__name__):
                    report, sw = run(index, spoil)
                    self.assertEqual((report["removed"], report["kept"]), (0, {"in_use": 1}))
                    self.assertTrue(sw._busy_unreadable)
                    self.assertEqual({row["pid"] for row in sw.unreadable_procs}, {"900"})

    def test_an_ancestor_seen_exiting_keeps_everything(self) -> None:
        """The ancestor turns zombie as it is read; only then is its child adopted by init."""
        real_read = Path.read_text
        for ancestor, child in (("800", "900"), ("776", "800")):
            for exit_at in (0, 1, 2, 3):
                with self.subTest(ancestor=ancestor, read=exit_at):
                    self._reset_proc()
                    owners = {**self._ssh_login(), "900": 0}
                    litter = self._entry("litter")
                    exiting, adopted = self.proc / ancestor / "status", self.proc / child / "status"
                    reads = 0

                    def read_text(path, *args, **kwargs):
                        nonlocal reads
                        if path == exiting:
                            if reads == exit_at:
                                text = real_read(path).replace("S (sleeping)", "Z (zombie)")
                                path.write_text(text, encoding="utf-8")
                                text = real_read(adopted).replace(f"PPid:\t{ancestor}", "PPid:\t1")
                                adopted.write_text(text, encoding="utf-8")
                            reads += 1
                        return real_read(path, *args, **kwargs)

                    with mock.patch.object(Path, "read_text", read_text):
                        report, sw = self._sweep_with_login(owners, provider=lambda proc: [proc / "900"])
                    self.assertGreater(reads, exit_at)
                    self.assertEqual((report["removed"], report["kept"]), (0, {"in_use": 1}))
                    self.assertTrue(sw._busy_unreadable)
                    scratch.Sweep._remove(litter)

    def test_a_login_is_judged_by_the_title_it_has_now(self) -> None:
        """The title changes after a scan has read it but before that scan is refused."""
        self._short_root()
        real_read = Path.read_bytes
        refused = PermissionError(errno.EACCES, "Permission denied")
        titles = {
            "names the root": (f"sshd: {self.root}/active/file\0".encode(), False),
            "empty": (b"", False),
            "refused": (refused, False),
            "another login title": (b"sshd: alice@pts/3\0", True),
        }
        for label, (title, removable) in titles.items():
            for change_at in (0, 1):
                with self.subTest(label, scan=change_at):
                    self._reset_proc()
                    owners = {**self._ssh_login(), "900": 0}
                    active = self._entry("active")
                    scans = 0

                    def read_bytes(path):
                        nonlocal scans
                        if path == self.proc / "900" / "environ":
                            scans += 1
                        if path == self.proc / "900" / "cmdline" and scans > change_at:
                            if title is refused:
                                raise refused
                            return title
                        return real_read(path)

                    with mock.patch.object(Path, "read_bytes", read_bytes):
                        report, sw = self._sweep_with_login(owners)
                    self.assertGreater(scans, change_at)
                    self.assertEqual(
                        (report["removed"], report["kept"]), (1, {}) if removable else (0, {"in_use": 1})
                    )
                    self.assertEqual(sw._busy_unreadable, not removable)
                    self.assertEqual(active.exists(), not removable)
                    if active.exists():
                        scratch.Sweep._remove(active)

    def test_a_title_that_was_unusable_when_scanned_is_not_excused_later(self) -> None:
        self._short_root()
        real_read = Path.read_bytes
        refused = PermissionError(errno.EACCES, "Permission denied")
        for first in (f"sshd: {self.root}/gone/file\0".encode(), b"", refused):
            with self.subTest(first=first):
                self._reset_proc()
                owners = self._ssh_login()
                litter = self._entry("litter")
                scanned = False

                def read_bytes(path):
                    nonlocal scanned
                    if path == self.proc / "900" / "environ":
                        scanned = True
                    if path != self.proc / "900" / "cmdline" or scanned:
                        return real_read(path)
                    if first is refused:
                        raise refused
                    return first

                with mock.patch.object(Path, "read_bytes", read_bytes):
                    report, sw = self._sweep_with_login(owners)
                self.assertEqual((report["removed"], report["kept"]), (0, {"in_use": 1}))
                self.assertTrue(sw._busy_unreadable)
                scratch.Sweep._remove(litter)

    def test_a_socket_list_without_its_header_keeps_everything(self) -> None:
        real_read = Path.read_text
        line = "0000000000000000: 00000002 00000000 00010000 0001 01 4242 /run/x.sock\n"
        for table in ("", "\n", line):
            for lost_at in (0, 1):
                with self.subTest(table=table, read=lost_at):
                    self._reset_proc()
                    owners = self._ssh_login()
                    litter = self._entry("litter")
                    reads = 0

                    def read_text(path, *args, **kwargs):
                        nonlocal reads
                        if path != self.proc / "net" / "unix":
                            return real_read(path, *args, **kwargs)
                        reads += 1
                        return table if reads > lost_at else real_read(path, *args, **kwargs)

                    with mock.patch.object(Path, "read_text", read_text):
                        report, sw = self._sweep_with_login(owners)
                    self.assertGreater(reads, lost_at)
                    self.assertEqual((report["removed"], report["kept"]), (0, {"in_use": 1}))
                    self.assertEqual([row["entry"] for row in sw.unreadable_procs], ["net/unix"])
                    scratch.Sweep._remove(litter)

    def test_a_login_that_ends_mid_sweep_stops_it_only_while_its_process_lives(self) -> None:
        real_read = Path.read_text
        for gone, expected in (("900", (1, {}, [])), ("800", (0, {"in_use": 1}, []))):
            with self.subTest(gone=gone):
                self._reset_proc()
                scratch.Sweep._remove(self.root)
                litter = self._entry("litter")
                owners = self._ssh_login()
                tables = []

                def read_text(path, *args, **kwargs):
                    # Read once every process has been judged; the second is the last before removal.
                    if path == self.proc / "net" / "unix":
                        tables.append(path)
                        if len(tables) == 2:
                            scratch.Sweep._remove(self.proc / gone)
                    return real_read(path, *args, **kwargs)

                with mock.patch.object(Path, "read_text", read_text):
                    report, sw = self._sweep_with_login(owners)
                self.assertEqual((report["removed"], report["kept"], report["errors"]), expected)
                self.assertEqual(len(tables), 2)
                self.assertEqual(sw._busy_unreadable, gone == "800")
                self.assertEqual(litter.exists(), gone == "800")

    def test_a_socket_bound_between_the_two_checks_keeps_its_directory(self) -> None:
        self._short_root()
        active, litter = self._entry("active"), self._entry("litter")
        owners = self._ssh_login()
        real_inspect = scratch.Sweep.inspect
        table = self.proc / "net" / "unix"

        def inspect(sweep, path, cutoff):
            found = real_inspect(sweep, path, cutoff)
            if path == active and not (active / "s").exists():
                with table.open("a", encoding="utf-8") as handle:
                    handle.write(self._bind("s", cwd=active))
            return found

        with mock.patch.object(scratch.Sweep, "inspect", inspect):
            report, _ = self._sweep_with_login(owners)
        self.assertEqual((report["removed"], report["kept"]), (1, {"in_use": 1}))
        self.assertTrue(active.exists())
        self.assertFalse(litter.exists())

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

        flag_cases = (
            ("--proc", ["--proc", "/tmp/fake-proc"]),
            ("--proc", ["--proc=/tmp/fake-proc"]),
            ("--proc-dir", ["--proc-dir", "/tmp/fake-proc"]),
            ("--proc-dir", ["--proc-dir=/tmp/fake-proc"]),
            ("--ignore-unreadable", ["--ignore-unreadable"]),
            ("--ignore-unreadable", ["--ignore-unreadable=1"]),
            ("--skip-proc", ["--skip-proc"]),
            ("--skip-proc", ["--skip-proc=1"]),
        )
        for bad_flag, flag_args in flag_cases:
            with self.subTest(flag=bad_flag, args=flag_args):
                res = subprocess.run(
                    [
                        sys.executable,
                        str(scratch.LAUNCHER),
                        "--settings", json.dumps(settings),
                        "--repo-root", str(self.repo),
                        "--state-file", str(state_file),
                        "--status-file", str(status_file),
                        *flag_args,
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=30,
                )
                self.assertEqual(res.returncode, 2)
                self.assertIn("unrecognized arguments", res.stderr)
                self.assertIn(bad_flag, res.stderr)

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
        nd_pid, nd_stop = _spawn_non_dumpable_child(self.repo / ".git/HEAD")
        try:
            probe_records = scratch.Sweep.probe_unreadable_procs(Path("/proc"))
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
        finally:
            _stop_forked_child(nd_pid, nd_stop)
        self.assertTrue(any(r["pid"] == str(nd_pid) for r in probe_records))
        self.assertEqual(res.returncode, 0, res.stderr)
        report = json.loads((report_dir / "last-report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["removed"], 0)
        self.assertEqual(report["kept"], {"in_use": 1})
        self.assertTrue(victim.exists())

        # In-process unfiltered real /proc sweep must match its own observation, not a prior probe.
        victim_self = self._entry("host-self-consistent-victim")
        scratch.Sweep._remove(victim)
        rep, sw = self._sweep(
            hours=999,
            proc=Path("/proc"),
            state_file=state_file,
            status_file=status_file,
        )
        if sw._busy_unreadable:
            self.assertGreaterEqual(len(sw.unreadable_procs), 1)
            self.assertEqual(rep["removed"], 0)
            self.assertEqual(rep["kept"], {"in_use": 1})
            self.assertTrue(victim_self.exists())
        else:
            self.assertEqual(sw.unreadable_procs, ())
            self.assertEqual(rep["removed"], 1)
            self.assertFalse(victim_self.exists())

    def test_proc_unreadable_transitions_between_probe_and_sweep_and_mid_sweep(self) -> None:
        orch_dir = self.repo / ".orchestrator"
        orch_dir.mkdir(exist_ok=True)
        state_file = orch_dir / "state.json"
        status_file = self.repo / "ai-status.json"
        state_file.write_text("{}", encoding="utf-8")
        status_file.write_text("{}", encoding="utf-8")
        control = self._spawn_idle_child()
        real_iterdir = Path.iterdir

        # Sub-case A: readable at probe time -> unreadable at sweep time.
        target_a = self._entry("transition-r2u")
        visible_a = [control.pid]

        def _iterdir_a(path_self: Path):
            if path_self == Path("/proc"):
                return iter([Path("/proc") / str(p) for p in visible_a])
            return real_iterdir(path_self)

        with mock.patch.object(Path, "iterdir", _iterdir_a):
            probe_a = scratch.Sweep.probe_unreadable_procs(Path("/proc"))
            self.assertEqual(probe_a, ())
            nd_a, stop_a = _spawn_non_dumpable_child(self.repo / ".git/HEAD")
            visible_a.append(nd_a)
            try:
                rep_a, sw_a = self._sweep(
                    hours=999,
                    proc=Path("/proc"),
                    state_file=state_file,
                    status_file=status_file,
                )
            finally:
                _stop_forked_child(nd_a, stop_a)
        self.assertTrue(sw_a._busy_unreadable)
        self.assertTrue(any(r["pid"] == str(nd_a) for r in sw_a.unreadable_procs))
        self.assertEqual(rep_a["removed"], 0)
        self.assertEqual(rep_a["kept"], {"in_use": 1})
        self.assertTrue(target_a.exists())
        scratch.Sweep._remove(target_a)

        # Sub-case B: unreadable at probe time -> readable at sweep time.
        target_b = self._entry("transition-u2r")
        nd_b, stop_b = _spawn_non_dumpable_child(self.repo / ".git/HEAD")
        visible_b = [control.pid, nd_b]

        def _iterdir_b(path_self: Path):
            if path_self == Path("/proc"):
                return iter([Path("/proc") / str(p) for p in visible_b])
            return real_iterdir(path_self)

        try:
            with mock.patch.object(Path, "iterdir", _iterdir_b):
                probe_b = scratch.Sweep.probe_unreadable_procs(Path("/proc"))
                self.assertTrue(any(r["pid"] == str(nd_b) for r in probe_b))
                _stop_forked_child(nd_b, stop_b)
                nd_b = -1
                visible_b[:] = [control.pid]
                rep_b, sw_b = self._sweep(
                    hours=999,
                    proc=Path("/proc"),
                    state_file=state_file,
                    status_file=status_file,
                )
        finally:
            if nd_b != -1:
                _stop_forked_child(nd_b, stop_b)
        self.assertFalse(sw_b._busy_unreadable)
        self.assertEqual(sw_b.unreadable_procs, ())
        self.assertEqual(rep_b["removed"], 1)
        self.assertFalse(target_b.exists())

        # Sub-case C: readable on initial busy() -> unreadable on pre-delete busy(refresh=True).
        target_c = self._entry("transition-mid-r2u")
        state_c = {"calls": 0, "nd": None}

        def _iterdir_c(path_self: Path):
            if path_self == Path("/proc"):
                state_c["calls"] += 1
                if state_c["calls"] == 2 and state_c["nd"] is None:
                    state_c["nd"] = _spawn_non_dumpable_child(self.repo / ".git/HEAD")
                pids = [control.pid]
                if state_c["nd"] is not None:
                    pids.append(state_c["nd"][0])
                return iter([Path("/proc") / str(p) for p in pids])
            return real_iterdir(path_self)

        try:
            with mock.patch.object(Path, "iterdir", _iterdir_c):
                rep_c, sw_c = self._sweep(
                    hours=999,
                    proc=Path("/proc"),
                    state_file=state_file,
                    status_file=status_file,
                )
        finally:
            if state_c["nd"] is not None:
                _stop_forked_child(*state_c["nd"])
                nd_mid_pid = state_c["nd"][0]
            else:
                nd_mid_pid = None
        self.assertIsNotNone(nd_mid_pid)
        self.assertGreaterEqual(state_c["calls"], 2)
        self.assertTrue(sw_c._busy_unreadable)
        self.assertTrue(any(r["pid"] == str(nd_mid_pid) for r in sw_c.unreadable_procs))
        self.assertEqual(rep_c["removed"], 0)
        self.assertEqual(rep_c["kept"], {"in_use": 1})
        self.assertTrue(target_c.exists())

    def test_pg_cleanup_without_postmaster_pid_is_isolated_from_unrelated_host_pid_999999(self) -> None:
        orch_dir = self.repo / ".orchestrator"
        orch_dir.mkdir(exist_ok=True)
        state_file = orch_dir / "state.json"
        status_file = self.repo / "ai-status.json"
        status_file.write_text("{}", encoding="utf-8")
        control = self._spawn_idle_child()

        def _make_ended_pg(run_id: str, *, with_postmaster_pid: int | None = None) -> tuple[Path, Path, dict]:
            run_dir = scratch.run_scratch_dir(self.root, run_id)
            run_dir.mkdir(parents=True, mode=0o700)
            repo_dir = run_dir / "repo"
            _git(self.repo, "clone", "-q", str(self.repo), str(repo_dir))
            (repo_dir / "unsaved.txt").write_text("keep\n", encoding="utf-8")
            pg_dir = run_dir / "m05-a" / "data"
            for sub in ("global", "base/5"):
                (pg_dir / sub).mkdir(parents=True)
            (pg_dir / "PG_VERSION").write_text("16\n", encoding="utf-8")
            if with_postmaster_pid is not None:
                (pg_dir / "postmaster.pid").write_text(
                    f"{with_postmaster_pid}\n{pg_dir}\n1700000000\n5432\n/tmp\n",
                    encoding="utf-8",
                )
            run_state = {"workers": {run_id: {"status": "completed"}}}
            return run_dir, pg_dir, run_state

        real_exists = Path.exists

        def _fake_exists(path_self: Path) -> bool:
            if path_self == Path("/proc/999999"):
                return True
            return real_exists(path_self)

        run_no_pm, pg_no_pm, state_no_pm = _make_ended_pg("r2-no-pm")
        state_file.write_text(json.dumps(state_no_pm), encoding="utf-8")
        with mock.patch.object(Path, "exists", _fake_exists):
            rep_no_pm, sw_no_pm = self._sweep(
                hours=7,
                state=state_no_pm,
                proc=Path("/proc"),
                proc_entry_provider=lambda root: [root / str(control.pid)],
                state_file=state_file,
                status_file=status_file,
            )
        self.assertEqual(rep_no_pm["removed"], 1)
        self.assertEqual(rep_no_pm["kept"], {"unsaved_git": 1})
        self.assertFalse(sw_no_pm._busy_unreadable)
        self.assertFalse(pg_no_pm.exists())
        scratch.Sweep._remove(run_no_pm)

        run_pm, pg_pm, state_pm = _make_ended_pg("r2-with-pm", with_postmaster_pid=999999)
        state_file.write_text(json.dumps(state_pm), encoding="utf-8")
        with mock.patch.object(Path, "exists", _fake_exists):
            rep_pm, sw_pm = self._sweep(
                hours=7,
                state=state_pm,
                proc=Path("/proc"),
                proc_entry_provider=lambda root: [root / str(control.pid)],
                state_file=state_file,
                status_file=status_file,
            )
        self.assertEqual(rep_pm["removed"], 0)
        self.assertEqual(rep_pm["kept"], {"unsaved_git": 1})
        self.assertFalse(sw_pm._busy_unreadable)
        self.assertTrue(pg_pm.exists())


if __name__ == "__main__":
    unittest.main()
