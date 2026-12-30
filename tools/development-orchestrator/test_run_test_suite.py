from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import github_bus

SCRIPT = Path(__file__).resolve().parent / "bin" / "run_test_suite.py"


class RunTestSuiteTests(unittest.TestCase):
    """What shares the tests out must never pass a run in which one of them failed or is missing."""

    def run_suite(self, files: dict[str, str]) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory(prefix="suite-") as tmp:
            for name, body in files.items():
                path = Path(tmp) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(body, encoding="utf-8")
            return subprocess.run(
                [sys.executable, "-B", str(SCRIPT), "--root", tmp, "--jobs", "3"],
                capture_output=True, text=True, timeout=120,
            )

    @staticmethod
    def module(*bodies: str) -> str:
        return "import os, unittest\n\nclass T(unittest.TestCase):\n" + "".join(
            f"    def test_{number}(self):\n        {body}\n" for number, body in enumerate(bodies)
        )

    def test_every_test_runs_once_including_those_of_packages(self) -> None:
        done = self.run_suite({
            "test_many.py": self.module(*["pass"] * 20),
            "package/__init__.py": "",
            "package/tests/__init__.py": "",
            "package/tests/test_inner.py": self.module("pass", "pass"),
            "helper.py": "raise RuntimeError('is no test module')\n",
        })
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertRegex(done.stderr, r"(?m)^Ran 22 tests in ")
        self.assertRegex(done.stderr, r"(?m)^OK \(skipped=0\)$")

    def test_one_failure_fails_the_run_and_is_shown(self) -> None:
        for body in ("self.fail('broken here')", "raise RuntimeError('broken here')"):
            with self.subTest(body=body):
                done = self.run_suite({"test_a.py": self.module(*["pass"] * 9, body), "test_b.py": self.module("pass")})
                self.assertEqual(done.returncode, 1)
                self.assertIn("broken here", done.stderr)
                self.assertTrue(done.stderr.strip().endswith("FAILED (skipped=0)"))

    def test_tests_that_never_ran_fail_the_run(self) -> None:
        for name, files in {
            "skipped": {"test_a.py": self.module("self.skipTest('no tool')")},
            "same count, wrong IDs": {"test_a.py": self.module("pass", "self.fail()") +
                "    def run(self, result): return unittest.TestCase.run(T('test_0'), result)\n"},
            "process ended": {"test_a.py": self.module("os._exit(0)", "pass"), "test_b.py": self.module("pass")},
            "cannot be imported": {"test_a.py": "import no_such_module\n", "test_b.py": self.module("pass")},
            "nothing found": {"other.py": ""},
        }.items():
            with self.subTest(name):
                self.assertNotEqual(self.run_suite(files).returncode, 0)

    def test_the_scripts_beside_it_do_not_replace_a_module(self) -> None:
        # bin/health.py is a script; a test that imports health means the one of its own tree.
        done = self.run_suite({"health.py": "MINE = 1\n", "test_a.py": "import health\n" + self.module("health.MINE")})
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_pre_merge_check_uses_it(self) -> None:
        def git(*args: str) -> str:
            return subprocess.run(
                ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *args],
                cwd=root, check=True, capture_output=True, text=True,
            ).stdout.strip()

        for body, expected in (("pass", True), ("self.fail('broken here')", False)):
            with self.subTest(body=body), tempfile.TemporaryDirectory(prefix="premerge-suite-") as tmp:
                root = Path(tmp)
                tools = root / "tools" / "development-orchestrator"
                (tools / "bin").mkdir(parents=True)
                (tools / "bin" / SCRIPT.name).write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
                (tools / "test_a.py").write_text(self.module(body), encoding="utf-8")
                git("init", "-q", "-b", "dev")
                git("add", "-A")
                git("commit", "-q", "-m", "base")
                allowed, detail = github_bus.integrates_cleanly_with_dev(
                    {"paths": {"status_file": str(root / "status.json")}}, git("rev-parse", "HEAD"), integration_ref="dev"
                )
                self.assertEqual(allowed, expected, detail)
                self.assertRegex(detail, r"^Ran 1 tests in " if expected else "broken here|FAILED")


if __name__ == "__main__":
    unittest.main()
