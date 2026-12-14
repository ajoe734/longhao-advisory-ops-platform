"""Real Git objects and ZIP export, without a product process or network."""
from contextlib import redirect_stdout
from dataclasses import replace
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import inspect_receipt as inspector
import product_binding
from product_binding import Binding
import run_windows as runner


class ProductTests(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
            cwd=self.root, stdin=subprocess.DEVNULL).decode().strip()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q")
        empty = self.git("write-tree")
        first = self.git("commit-tree", empty, "-m", "fix #106")
        base = self.git("commit-tree", empty, "-p", first, "-m", "fix #105")
        self.enterContext(patch.object(product_binding, "FIXES", (base, first)))
        (self.root / "marker").write_text("reviewed")
        self.tools = self.root / "tools"
        self.tools.mkdir()
        for name in inspector.FILES:
            shutil.copyfile(inspector.HERE / name, self.tools / name)
        self.git("add", "marker", "tools")
        tree = self.git("write-tree")
        self.head = self.git("commit-tree", tree, "-p", base, "-m", "candidate")
        self.git("update-ref", "HEAD", self.head)
        self.subject = "UX4-UAT｜recheck (#123)"
        self.merge = self.git("commit-tree", tree, "-p", base, "-m", self.subject)
        self.bound = Binding(self.head, self.merge, 123)
        self.dev = "refs/remotes/origin/dev"
        later = self.git("commit-tree", empty, "-p", self.merge, "-m", "later (#124)")
        self.git("update-ref", self.dev, later)

    def test_same_tree_squash_even_after_dev_moves(self):
        self.bound.verify(self.root, self.head)
        repo = self.root / "export"
        repo.mkdir()
        report = dict(target=self.merge, commands={})
        with patch.object(runner, "ROOT", self.root):
            runner.export_product(repo, runner.environment(), report, self.root / "receipt.json")
        self.assertEqual(report["commands"], {"product": 0, "archive": 0})
        self.assertEqual(report["product_sha"], self.merge)
        self.assertEqual((repo / "marker").read_text(), "reviewed")

    def test_both_entrypoints_reject_wrong_pr_before_capture_or_read(self):
        self.enterContext(patch.object(inspector, "ROOT", self.root))
        self.enterContext(patch.object(inspector, "HERE", self.tools))
        self.enterContext(patch.object(runner, "ROOT", self.root))
        self.assertEqual(inspector.tool_revision(), self.head)
        args = ["--candidate-sha", self.head, "--product-sha", self.merge, "--uat-pr", "124"]
        output = Path(self.enterContext(tempfile.TemporaryDirectory())) / "evidence"
        log = io.StringIO()
        with patch.object(runner, "preflight"), patch.object(runner, "capture") as capture, \
                patch.object(sys, "argv", ["run_windows", "--output", str(output), *args]), redirect_stdout(log):
            self.assertEqual(runner.main(), 1)
            capture.assert_not_called()
        with patch.object(sys, "argv", ["inspect_receipt", str(output), "--sha256", "0" * 64, *args]), \
                redirect_stdout(log):
            self.assertEqual(inspector.main(), 1)
        self.assertEqual(log.getvalue().count("wrong squash or PR number"), 2)
        (self.tools / "product_binding.py").write_text("# changed")
        with self.assertRaisesRegex(ValueError, "uncommitted tool"):
            inspector.tool_revision()

    def test_wrong_revision_pr_checkout_or_missing_fix(self):
        for changes in (dict(product_sha=self.head), dict(product_sha=self.merge[:12]),
                        dict(product_sha="HEAD"), dict(uat_pr=124), dict(candidate_sha=self.merge),
                        dict(product_sha=self.git("rev-parse", self.dev), uat_pr=124)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(self.bound, **changes).verify(self.root, self.head)
        with self.assertRaises(ValueError):
            self.bound.verify(self.root, self.merge)
        for index in (0, 1):
            fixes = list(product_binding.FIXES)
            fixes[index] = "0" * 40
            with patch.object(product_binding, "FIXES", fixes), self.assertRaisesRegex(ValueError, "missing"):
                self.bound.verify(self.root, self.head)

    def test_off_dev_same_tree_unreviewed_content_and_unrelated_base(self):
        base, _ = product_binding.FIXES
        tree = self.git("write-tree")
        other = self.git("commit-tree", tree, "-p", base, "-m", "other", "-m", self.subject)
        with self.assertRaisesRegex(ValueError, "dev squash"):
            replace(self.bound, product_sha=other).verify(self.root, self.head)
        for content, parent in ((self.git("rev-parse", base + "^{tree}"), base), (tree, other)):
            bad = self.git("commit-tree", content, "-p", parent, "-m", self.subject)
            self.git("update-ref", self.dev, bad)
            with self.assertRaisesRegex(ValueError, "candidate and base"):
                replace(self.bound, product_sha=bad).verify(self.root, self.head)
