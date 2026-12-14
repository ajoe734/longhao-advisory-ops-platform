"""Offline test suite for UX4-UAT-F20-FOCUS-DEV's forensics/receipt tooling.

Run with:

    python3 tools/ux4-f20-focus/test_runner.py

No network, browser, server, git fetch, npm install or Windows desktop is
required - everything here either exercises pure logic directly or mocks the
one subprocess boundary (``run_windows._git``) that would otherwise need a
real git history. Per the task's offline-test acceptance requirement, this
file covers: a wrong version/relationship (錯版), a missing object (缺物件),
a missing evidence file such as a screenshot (缺圖), a tampered digest
(摘要竄改), a run that never executed on Windows (未執行), and a failed run
that still keeps its evidence and a valid, inspectable receipt (失敗留件).
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

import inspect_receipt as ir  # noqa: E402
import run_windows as rw  # noqa: E402


def fake_git_table(table, default=(0, "", "")):
    """Build a `_git` stand-in from {(args...): (code, stdout, stderr)}."""
    def fake(_repo, *args):
        return table.get(tuple(args), default)
    return fake


class VerifyBindingOnRealRepo(unittest.TestCase):
    """Positive control: the fixed PR #117 pair must verify against this
    repository's actual git history, when that history is available."""

    def test_fixed_pair_passes_against_real_history(self):
        try:
            result = rw.verify_binding(REPO_ROOT)
        except rw.BindingError as exc:
            self.skipTest(f"real git history for origin/dev unavailable in this environment: {exc}")
        self.assertEqual(result["merge_sha"], rw.MERGE_SHA)
        self.assertEqual(result["candidate_sha"], rw.CANDIDATE_SHA)
        self.assertTrue(result["subject"].startswith(rw.SUBJECT_PREFIX))
        self.assertTrue(result["subject"].endswith(f" (#{rw.FIXED_PR})"))


class VerifyBindingRejectsWrongVersion(unittest.TestCase):
    """錯版: a merge/candidate pair that doesn't actually match PR #117 must
    be rejected, never silently accepted or skipped."""

    def test_rejects_identical_merge_and_candidate(self):
        with self.assertRaises(rw.BindingError):
            rw.verify_binding(REPO_ROOT, merge_sha=rw.MERGE_SHA, candidate_sha=rw.MERGE_SHA)

    def test_rejects_malformed_sha(self):
        with self.assertRaises(rw.BindingError):
            rw.verify_binding(REPO_ROOT, merge_sha="not-a-sha", candidate_sha=rw.CANDIDATE_SHA)

    def test_rejects_wrong_subject(self):
        table = {
            ("cat-file", "-e", rw.MERGE_SHA): (0, "", ""),
            ("cat-file", "-e", rw.CANDIDATE_SHA): (0, "", ""),
            ("merge-base", "--is-ancestor", rw.MERGE_SHA, "origin/dev"): (0, "", ""),
            ("merge-base", "--is-ancestor", rw.CANDIDATE_SHA, "origin/dev"): (1, "", ""),
            ("log", "-1", "--format=%s", rw.MERGE_SHA): (0, "fix(SOME-OTHER-CARD): unrelated change (#999)", ""),
        }
        with patch.object(rw, "_git", fake_git_table(table)):
            with self.assertRaises(rw.BindingError):
                rw.verify_binding(REPO_ROOT)

    def test_rejects_candidate_that_is_already_merged(self):
        # If the "candidate" is itself reachable on origin/dev it cannot be the
        # pre-merge branch head this card is supposed to bind to.
        table = {
            ("cat-file", "-e", rw.MERGE_SHA): (0, "", ""),
            ("cat-file", "-e", rw.CANDIDATE_SHA): (0, "", ""),
            ("merge-base", "--is-ancestor", rw.MERGE_SHA, "origin/dev"): (0, "", ""),
            ("merge-base", "--is-ancestor", rw.CANDIDATE_SHA, "origin/dev"): (0, "", ""),
        }
        with patch.object(rw, "_git", fake_git_table(table)):
            with self.assertRaises(rw.BindingError):
                rw.verify_binding(REPO_ROOT)

    def test_rejects_artifact_path_mismatch(self):
        table = {
            ("cat-file", "-e", rw.MERGE_SHA): (0, "", ""),
            ("cat-file", "-e", rw.CANDIDATE_SHA): (0, "", ""),
            ("merge-base", "--is-ancestor", rw.MERGE_SHA, "origin/dev"): (0, "", ""),
            ("merge-base", "--is-ancestor", rw.CANDIDATE_SHA, "origin/dev"): (1, "", ""),
            ("log", "-1", "--format=%s", rw.MERGE_SHA): (0, f"{rw.SUBJECT_PREFIX}: x (#{rw.FIXED_PR})", ""),
            ("log", "-1", "--format=%P", rw.MERGE_SHA): (0, "deadbeef" * 5, ""),
            ("merge-base", rw.CANDIDATE_SHA, rw.MERGE_SHA): (0, "c0ffee42" * 5, ""),
            ("merge-base", "--is-ancestor", "c0ffee42" * 5, "origin/dev"): (0, "", ""),
            ("diff", "--exit-code", rw.CANDIDATE_SHA, rw.MERGE_SHA, "--", rw.ARTIFACT_PATHS[0]): (1, "", ""),
        }
        with patch.object(rw, "_git", fake_git_table(table)):
            with self.assertRaises(rw.BindingError):
                rw.verify_binding(REPO_ROOT)


class EnsureObjectRejectsMissing(unittest.TestCase):
    """缺物件: a missing git object must fail closed, even after an attempted
    fetch, instead of being skipped."""

    def test_ensure_object_raises_when_fetch_also_fails(self):
        table = {
            ("cat-file", "-e", "missingsha"): (1, "", "not found"),
            ("fetch", "--quiet", "origin", "missingsha"): (1, "", "could not find remote ref"),
        }
        with patch.object(rw, "_git", fake_git_table(table)):
            with self.assertRaises(rw.BindingError):
                rw.ensure_object(REPO_ROOT, "missingsha")

    def test_ensure_object_recovers_after_successful_fetch(self):
        calls = {"cat_file": 0}

        def fake(_repo, *args):
            if args[:2] == ("cat-file", "-e"):
                calls["cat_file"] += 1
                return (0, "", "") if calls["cat_file"] > 1 else (1, "", "")
            if args[0] == "fetch":
                return (0, "", "")
            return (0, "", "")

        with patch.object(rw, "_git", fake):
            self.assertTrue(rw.ensure_object(REPO_ROOT, "somesha"))

    def test_verify_binding_propagates_missing_object_failure(self):
        table = {("cat-file", "-e", rw.MERGE_SHA): (1, "", "missing"),
                 ("fetch", "--quiet", "origin", rw.MERGE_SHA): (1, "", "no such ref")}
        with patch.object(rw, "_git", fake_git_table(table)):
            with self.assertRaises(rw.BindingError):
                rw.verify_binding(REPO_ROOT)


class ReceiptFixtures:
    FIXED_PRODUCT = {
        "merge_sha": ir.FIXED_MERGE_SHA, "candidate_sha": ir.FIXED_CANDIDATE_SHA, "uat_pr": ir.FIXED_PR,
        "merge_parent": "deadbeef" * 5, "common_ancestor": "c0ffee42" * 5, "tree": "abc123" * 6 + "ab",
        "subject": f"fix(UX4-UAT-F20-FOCUS): x (#{ir.FIXED_PR})",
    }

    @staticmethod
    def base_receipt(**overrides):
        receipt = {
            "schema": ir.RECEIPT_SCHEMA, "tool_version": "1.0.0", "tool_sha": "deadbeef" * 5,
            "product": dict(ReceiptFixtures.FIXED_PRODUCT), "environment": {"system": "Windows"},
            "started_utc": "2026-01-01T00:00:00+00:00", "ended_utc": "2026-01-01T00:05:00+00:00",
            "stage": "receipt", "outcome": "passed", "windows_executed": True,
            "checks": {"focus.query_original_200": True}, "files": {}, "acceptance": "pending",
        }
        receipt.update(overrides)
        return receipt

    @staticmethod
    def write(evidence_dir, receipt, extra_files=None):
        evidence_dir = Path(evidence_dir)
        evidence_dir.mkdir(parents=True, exist_ok=True)
        files = dict(receipt.get("files", {}))
        if extra_files is None:
            extra_files = {"summary.txt": "synthetic fixture for inspect_receipt tests\n"}
        for name, content in extra_files.items():
            path = evidence_dir / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
            files[name] = ir.sha256_file(path)
        receipt = dict(receipt, files=files)
        (evidence_dir / "receipt.json").write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")
        return receipt


class InspectReceiptRejectsWrongVersion(unittest.TestCase):
    """錯版 at the receipt layer: a receipt bound to a different PR/SHA pair
    must be rejected under the default strict check."""

    def test_rejects_non_fixed_pr(self, tmp_path=None):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            receipt = ReceiptFixtures.base_receipt(product={**ReceiptFixtures.FIXED_PRODUCT, "uat_pr": 999})
            ReceiptFixtures.write(tmp, receipt)
            with self.assertRaises(ir.ReceiptError):
                ir.verify_receipt(tmp)

    def test_rejects_wrong_merge_sha(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            receipt = ReceiptFixtures.base_receipt(
                product={**ReceiptFixtures.FIXED_PRODUCT, "merge_sha": "f" * 40})
            ReceiptFixtures.write(tmp, receipt)
            with self.assertRaises(ir.ReceiptError):
                ir.verify_receipt(tmp)

    def test_allow_other_pr_flag_permits_a_non_fixed_binding(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            receipt = ReceiptFixtures.base_receipt(
                product={"merge_sha": "a" * 40, "candidate_sha": "b" * 40, "uat_pr": 1,
                         "merge_parent": "c" * 40, "common_ancestor": "d" * 40, "tree": "e" * 40,
                         "subject": "fix(OTHER): x (#1)"})
            ReceiptFixtures.write(tmp, receipt)
            verified = ir.verify_receipt(tmp, strict_fixed_pr=False)
            self.assertEqual(verified["product"]["uat_pr"], 1)


class InspectReceiptRejectsMissingEvidence(unittest.TestCase):
    """缺圖/缺物件: any file the receipt claims exists (a screenshot, a log,
    the event stream, ...) must actually be present on disk."""

    def test_rejects_missing_screenshot(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            receipt = ReceiptFixtures.base_receipt(files={"01-queue-loaded.png": "0" * 64})
            Path(tmp).mkdir(parents=True, exist_ok=True)
            (Path(tmp) / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
            with self.assertRaises(ir.ReceiptError) as ctx:
                ir.verify_receipt(tmp)
            self.assertIn("missing evidence file", str(ctx.exception))

    def test_rejects_receipt_with_no_files_at_all(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            receipt = ReceiptFixtures.base_receipt(files={})
            Path(tmp).mkdir(parents=True, exist_ok=True)
            (Path(tmp) / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
            with self.assertRaises(ir.ReceiptError):
                ir.verify_receipt(tmp)


class InspectReceiptRejectsTamperedDigest(unittest.TestCase):
    """摘要竄改: if an evidence file's bytes change after the receipt recorded
    its digest, verification must fail rather than trust the file name."""

    def test_rejects_modified_file_after_the_fact(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            receipt = ReceiptFixtures.base_receipt()
            ReceiptFixtures.write(tmp, receipt, extra_files={"events.jsonl": '{"type": "done"}\n'})
            (Path(tmp) / "events.jsonl").write_bytes(b'{"type": "tampered"}\n')
            with self.assertRaises(ir.ReceiptError) as ctx:
                ir.verify_receipt(tmp)
            self.assertIn("digest mismatch", str(ctx.exception))

    def test_rejects_wrong_digest_hardcoded_in_receipt(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp).mkdir(parents=True, exist_ok=True)
            (Path(tmp) / "build.log").write_bytes(b"npm run build\n")
            receipt = ReceiptFixtures.base_receipt(files={"build.log": "0" * 64})
            (Path(tmp) / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
            with self.assertRaises(ir.ReceiptError):
                ir.verify_receipt(tmp)


class InspectReceiptPreservesNotExecutedState(unittest.TestCase):
    """未執行: a run that never happened on Windows must stay clearly marked
    as such and must never be read as a passed or failed forensics attempt."""

    def test_accepts_honest_not_executed_receipt(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            receipt = ReceiptFixtures.base_receipt(outcome="not_executed", windows_executed=False, checks={})
            ReceiptFixtures.write(tmp, receipt)
            verified = ir.verify_receipt(tmp)
            self.assertEqual(verified["outcome"], "not_executed")
            self.assertFalse(verified["windows_executed"])

    def test_rejects_unexecuted_run_claiming_passed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            receipt = ReceiptFixtures.base_receipt(outcome="passed", windows_executed=False)
            ReceiptFixtures.write(tmp, receipt)
            with self.assertRaises(ir.ReceiptError):
                ir.verify_receipt(tmp)

    def test_rejects_executed_run_claiming_not_executed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            receipt = ReceiptFixtures.base_receipt(outcome="not_executed", windows_executed=True)
            ReceiptFixtures.write(tmp, receipt)
            with self.assertRaises(ir.ReceiptError):
                ir.verify_receipt(tmp)

    def test_rejects_self_declared_acceptance(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            receipt = ReceiptFixtures.base_receipt(acceptance="accepted")
            ReceiptFixtures.write(tmp, receipt)
            with self.assertRaises(ir.ReceiptError):
                ir.verify_receipt(tmp)


class FailedRunPreservesEvidence(unittest.TestCase):
    """失敗留件: a failed run keeps its evidence directory and still produces
    a receipt that inspect_receipt can read - failure is not data loss."""

    def test_failed_outcome_with_evidence_is_still_inspectable(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            receipt = ReceiptFixtures.base_receipt(outcome="failed", stage="build", checks={})
            ReceiptFixtures.write(tmp, receipt, extra_files={"failure.txt": "stage=build\nnpm run build failed\n"})
            verified = ir.verify_receipt(tmp)
            self.assertEqual(verified["outcome"], "failed")
            self.assertIn("failure.txt", verified["files"])

    def test_run_windows_write_receipt_keeps_evidence_on_failure(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            evidence_dir = Path(tmp)
            (evidence_dir / "build.log").write_text("npm ERR! something broke\n", encoding="utf-8")
            (evidence_dir / "failure.txt").write_text("stage=build\nboom\n", encoding="utf-8")
            binding = dict(ReceiptFixtures.FIXED_PRODUCT)
            with patch.object(rw, "tool_revision", return_value="deadbeef" * 5):
                receipt = rw.write_receipt(evidence_dir, binding=binding, started_utc=rw.now(), stage="build",
                                           outcome="failed", windows_executed=True, checks={})
            self.assertEqual(receipt["outcome"], "failed")
            self.assertIn("build.log", receipt["files"])
            self.assertIn("failure.txt", receipt["files"])
            verified = ir.verify_receipt(evidence_dir, strict_fixed_pr=True)
            self.assertEqual(verified["outcome"], "failed")

    def test_digest_evidence_files_excludes_the_product_export(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            evidence_dir = Path(tmp)
            (evidence_dir / "build.log").write_text("ok\n", encoding="utf-8")
            export_dir = evidence_dir / "export" / "apps" / "admin"
            export_dir.mkdir(parents=True)
            (export_dir / "package.json").write_text("{}", encoding="utf-8")
            files = rw.digest_evidence_files(evidence_dir)
            self.assertIn("build.log", files)
            self.assertFalse(any(name.startswith("export") for name in files))


class ExportProductRefusesUnsafeDestination(unittest.TestCase):
    def test_refuses_non_empty_destination_without_touching_git(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            (dest / "leftover.txt").write_text("from a previous run\n", encoding="utf-8")
            with self.assertRaises(rw.ToolFailure):
                rw.export_product(REPO_ROOT, rw.MERGE_SHA, dest)


class InspectReceiptCli(unittest.TestCase):
    def test_main_returns_nonzero_for_a_missing_receipt(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(ir.main([tmp]), 1)

    def test_main_returns_zero_for_a_valid_receipt(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            receipt = ReceiptFixtures.base_receipt()
            ReceiptFixtures.write(tmp, receipt)
            self.assertEqual(ir.main([tmp]), 0)


if __name__ == "__main__":
    unittest.main()
