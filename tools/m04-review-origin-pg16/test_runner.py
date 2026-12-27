"""Offline regression tests for tools/m04-review-origin-pg16/run.py and its workflow.

Never starts PostgreSQL and never requires psycopg. Tests cover:
- Complete valid receipt passing
- Wrong candidate/checkout SHA, dirty scoped tree, tampered proposal file fingerprints
- Wrong PostgreSQL major version (PG15/PG17/PG18) and non-empty pre-run DB
- Mixed run_id, run_attempt, or candidate_sha across top-level and stage records
- Missing, duplicate, reordered, or failed stages; fatal field; baseline count mismatch
- Missing 4 PERFORM assertions (RO-23..RO-26, leaving only 49 SELECT assertions) or duplicate RO IDs
- Fresh-connection swapped chain, missing legacy unknown, or tenant leak
- C1..C4 missing advisory-lock wait observation, wrong SQLSTATE, or persisted cycle
- Missing, unreadable, empty, tampered, or traversal log/receipt files
- Runner real failure exit code propagation with preserved commands.log and receipt.json
- Static contract agreement with 003_review_origin_test.sql, 001..003 baseline tests, workflow, and doc
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import run as runner  # noqa: E402

WORKFLOW = REPO_ROOT / ".github/workflows/m04-review-origin-pg16.yml"
DOC = REPO_ROOT / runner.PROPOSAL_DOC
SHA_A = "a" * 40
SHA_B = "b" * 40
RUN_ID = "52099999999"
ATTEMPT = "1"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fake_sha(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


def _make_valid_receipt(repo_root: Path, sha: str = SHA_A, run_id: str = RUN_ID, attempt: str = ATTEMPT) -> tuple[dict, bytes]:
    log_bytes = b"[2026-12-27T00:00:00.000000Z] RUN PASS synthetic test log\n"
    proposal_hashes = {rel: _sha256_bytes((repo_root / rel).read_bytes()) for rel in runner.PROPOSAL_FILES}

    stage_details = {
        "preflight": {
            "checkout_sha": sha,
            "scoped_dirty": "",
            "proposal_files": proposal_hashes,
            "server_version_num": 160015,
            "version": "PostgreSQL 16.15 (Debian 16.15-1.pgdg120+1)",
            "disposable_empty_before_run": True,
        },
        "migrations_and_seed": {
            "migrations": [
                {
                    "path": f"database/migrations/{name}",
                    "sha256": _fake_sha(name),
                    "status": "passed",
                }
                for name in runner.EXPECTED_MIGRATIONS
            ],
            "seed": {"path": runner.SEED_FILE, "sha256": _fake_sha(runner.SEED_FILE), "status": "passed"},
        },
        "baseline_before_proposal": {
            "tests": [
                {
                    "path": rel,
                    "sha256": _fake_sha(f"before:{rel}"),
                    "assertion_count": count,
                    "expected_count": count,
                    "status": "passed",
                }
                for rel, count in runner.BASELINE_TESTS
            ]
        },
        "apply_proposal": {
            "path": runner.PROPOSAL_SQL,
            "sha256": proposal_hashes[runner.PROPOSAL_SQL],
            "status": "passed",
        },
        "baseline_after_proposal": {
            "tests": [
                {
                    "path": rel,
                    "sha256": _fake_sha(f"after:{rel}"),
                    "assertion_count": count,
                    "expected_count": count,
                    "status": "passed",
                }
                for rel, count in runner.BASELINE_TESTS
            ]
        },
        "proposal_contract_tests": {
            "path": runner.PROPOSAL_TEST_SQL,
            "sha256": proposal_hashes[runner.PROPOSAL_TEST_SQL],
            "assertion_count": len(runner.EXPECTED_RO_IDS),
            "passed_ids": sorted(runner.EXPECTED_RO_IDS),
            "ro23_26_scope": "sql_simulation_only",
        },
        "fresh_connection_lineage_and_isolation": {
            "fresh_connection": True,
            "role": "longhao_m04",
            "isolation_level": "read committed",
            "pay_a_root": runner._ro(101),
            "pay_a_depth": 3,
            "pay_b_root": runner._ro(201),
            "pay_b_depth": 1,
            "exact_edge_count": 6,
            "edges": [
                [runner._ro(101), None],
                [runner._ro(102), runner._ro(101)],
                [runner._ro(103), runner._ro(102)],
                [runner._ro(104), runner._ro(103)],
                [runner._ro(201), None],
                [runner._ro(202), runner._ro(201)],
            ],
            "legacy_unknown": True,
            "t2_visible_count": 0,
            "empty_tenant_visible_count": 0,
        },
        "concurrency_races_c1_c4": {
            "cases": {
                "C1": {
                    "passed": True,
                    "isolation_levels": ["repeatable read", "repeatable read"],
                    "t1_sqlstate": "25000",
                    "t2_sqlstate": "25000",
                    "edges": [],
                },
                "C2": {
                    "passed": True,
                    "isolation_levels": ["read committed", "read committed"],
                    "advisory_lock_wait_observed": True,
                    "t2_sqlstate": "23514",
                    "t2_message_matched": True,
                    "t2_committed": False,
                    "edges": [[runner._ro(1201), runner._ro(1202)]],
                },
                "C3": {
                    "passed": True,
                    "isolation_levels": ["read committed", "read committed"],
                    "advisory_lock_wait_observed": True,
                    "t2_sqlstate": None,
                    "t2_committed": True,
                    "edges": [
                        [runner._ro(1301), None],
                        [runner._ro(1302), runner._ro(1301)],
                        [runner._ro(1303), runner._ro(1302)],
                    ],
                },
                "C4": {
                    "passed": True,
                    "isolation_levels": ["read committed", "serializable"],
                    "t2_sqlstate": "25000",
                    "edges": [[runner._ro(1401), runner._ro(1402)]],
                },
            }
        },
    }

    stages = [
        {
            "name": name,
            "run_id": run_id,
            "run_attempt": attempt,
            "candidate_sha": sha,
            "command": f"stage:{name}",
            "status": "passed",
            "exit_code": 0,
            "started_at": "2026-12-27T00:00:00.000000Z",
            "finished_at": "2026-12-27T00:00:01.000000Z",
            "details": stage_details[name],
            "error": None,
        }
        for name in runner.REQUIRED_STAGES
    ]

    receipt = {
        "schema": runner.SCHEMA_VERSION,
        "task_id": runner.TASK_ID,
        "mode": runner.MODE,
        "candidate_sha": sha,
        "checkout_sha": sha,
        "scoped_dirty": "",
        "run_id": run_id,
        "run_attempt": attempt,
        "dsn_env": "LONGHAO_TEST_DATABASE_URL",
        "proposal_files": proposal_hashes,
        "postgres": {
            "server_version_num": 160015,
            "version": "PostgreSQL 16.15 (Debian 16.15-1.pgdg120+1)",
            "disposable_empty_before_run": True,
        },
        "command": ["python", "tools/m04-review-origin-pg16/run.py", "run"],
        "started_at": "2026-12-27T00:00:00.000000Z",
        "finished_at": "2026-12-27T00:00:10.000000Z",
        "stages": stages,
        "status": "passed",
        "exit_code": 0,
        "fatal": None,
        "log_file": runner.LOG_FILENAME,
        "log_sha256": _sha256_bytes(log_bytes),
    }
    return receipt, log_bytes


class VerifyReceiptTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out_dir = Path(tmp.name)
        self.receipt, self.log_bytes = _make_valid_receipt(REPO_ROOT)

    def _run_verify(self, *, write: bool = True, sha: str = SHA_A, run_id: str = RUN_ID, attempt: str = ATTEMPT) -> tuple[int, str]:
        if write:
            (self.out_dir / runner.LOG_FILENAME).write_bytes(self.log_bytes)
            (self.out_dir / runner.RECEIPT_FILENAME).write_text(json.dumps(self.receipt), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = runner.main(
                [
                    "verify",
                    "--evidence-dir",
                    str(self.out_dir),
                    "--expected-sha",
                    sha,
                    "--run-id",
                    run_id,
                    "--attempt",
                    attempt,
                    "--repo-root",
                    str(REPO_ROOT),
                ]
            )
        return code, buf.getvalue()

    def _rejects(self, substring: str, **kwargs) -> None:
        code, output = self._run_verify(**kwargs)
        self.assertNotEqual(code, 0, output)
        self.assertIn(substring, output)

    def _stage(self, name: str) -> dict:
        return next(s for s in self.receipt["stages"] if s["name"] == name)

    def test_complete_valid_receipt_passes(self) -> None:
        code, output = self._run_verify()
        self.assertEqual(code, 0, output)
        self.assertIn("PASS", output)
        self.assertIn("ro_assertions=53", output)

    # Wrong version / fingerprints / PG version
    def test_wrong_candidate_or_checkout_sha_rejected(self) -> None:
        self.receipt["candidate_sha"] = SHA_B
        self._rejects("candidate_sha")
        self.receipt["candidate_sha"] = SHA_A
        self.receipt["checkout_sha"] = SHA_B
        self._rejects("checkout_sha")

    def test_dirty_scoped_tree_rejected(self) -> None:
        self.receipt["scoped_dirty"] = " M database/proposals/M04/003_review_origin.sql"
        self._rejects("scoped_dirty")

    def test_tampered_proposal_fingerprints_rejected(self) -> None:
        for rel in runner.PROPOSAL_FILES:
            with self.subTest(file=rel):
                self.receipt, self.log_bytes = _make_valid_receipt(REPO_ROOT)
                self.receipt["proposal_files"][rel] = "0" * 64
                self._rejects(f"proposal_files[{rel}]")

    def test_missing_proposal_fingerprint_rejected(self) -> None:
        del self.receipt["proposal_files"][runner.PROPOSAL_DOC]
        self._rejects("proposal_files: expected exact keys")

    def test_wrong_postgres_major_version_rejected(self) -> None:
        for ver_num, ver_str in (
            (150010, "PostgreSQL 15.10"),
            (170002, "PostgreSQL 17.2"),
            (180001, "PostgreSQL 18.1"),
        ):
            with self.subTest(version=ver_str):
                self.receipt["postgres"]["server_version_num"] = ver_num
                self.receipt["postgres"]["version"] = ver_str
                self._rejects("postgres.server_version_num")

    def test_non_empty_pre_run_db_rejected(self) -> None:
        self.receipt["postgres"]["disposable_empty_before_run"] = False
        self._rejects("disposable_empty_before_run")

    # Mixed run / attempt / SHA
    def test_mixed_run_id_and_attempt_rejected(self) -> None:
        self.receipt["run_id"] = "999999"
        self._rejects("run_id")
        self.receipt["run_id"] = RUN_ID
        self.receipt["run_attempt"] = "2"
        self._rejects("run_attempt")

    def test_stage_from_other_run_attempt_or_sha_rejected(self) -> None:
        self._stage("concurrency_races_c1_c4")["run_id"] = "other-run"
        self._rejects("stage concurrency_races_c1_c4: run_id mismatch")
        self._stage("concurrency_races_c1_c4")["run_id"] = RUN_ID
        self._stage("concurrency_races_c1_c4")["run_attempt"] = "2"
        self._rejects("stage concurrency_races_c1_c4: run_attempt mismatch")
        self._stage("concurrency_races_c1_c4")["run_attempt"] = ATTEMPT
        self._stage("concurrency_races_c1_c4")["candidate_sha"] = SHA_B
        self._rejects("stage concurrency_races_c1_c4: candidate_sha mismatch")

    # Stage failures / missing / duplicate / reordered
    def test_each_missing_stage_rejected(self) -> None:
        for name in runner.REQUIRED_STAGES:
            with self.subTest(missing=name):
                self.receipt, self.log_bytes = _make_valid_receipt(REPO_ROOT)
                self.receipt["stages"] = [s for s in self.receipt["stages"] if s["name"] != name]
                self._rejects("missing=")

    def test_duplicate_or_reordered_stage_rejected(self) -> None:
        self.receipt["stages"].append(dict(self.receipt["stages"][0]))
        self._rejects("duplicates=")
        self.receipt, self.log_bytes = _make_valid_receipt(REPO_ROOT)
        self.receipt["stages"][1], self.receipt["stages"][2] = self.receipt["stages"][2], self.receipt["stages"][1]
        self._rejects("expected exact order")

    def test_failed_stage_or_fatal_rejected_even_if_status_passed(self) -> None:
        self._stage("apply_proposal")["status"] = "failed"
        self._rejects("stage apply_proposal: status is 'failed'")
        self._stage("apply_proposal")["status"] = "passed"
        self._stage("apply_proposal")["exit_code"] = 3
        self._rejects("stage apply_proposal: exit_code is 3")
        self._stage("apply_proposal")["exit_code"] = 0
        self.receipt["fatal"] = "boom"
        self._rejects("fatal:")

    def test_baseline_assertion_count_mismatch_rejected(self) -> None:
        self._stage("baseline_after_proposal")["details"]["tests"][0]["assertion_count"] = 51
        self._rejects("expected 52 assertions")

    def test_missing_four_perform_assertions_rejected(self) -> None:
        details = self._stage("proposal_contract_tests")["details"]
        only_select = [rid for rid in details["passed_ids"] if rid not in ("RO-23", "RO-24", "RO-25", "RO-26")]
        self.assertEqual(len(only_select), 49)
        details["passed_ids"] = only_select
        details["assertion_count"] = 49
        self._rejects("expected exact 53 distinct RO IDs")

    def test_duplicate_ro_assertion_id_rejected(self) -> None:
        details = self._stage("proposal_contract_tests")["details"]
        details["passed_ids"][-1] = details["passed_ids"][0]
        self._rejects("expected exact 53 distinct RO IDs")

    def test_fresh_connection_swapped_chain_or_tenant_leak_rejected(self) -> None:
        details = self._stage("fresh_connection_lineage_and_isolation")["details"]
        details["pay_a_root"] = runner._ro(201)
        self._rejects("pay_a_root")
        details["pay_a_root"] = runner._ro(101)
        details["t2_visible_count"] = 1
        self._rejects("t2_visible_count")
        details["t2_visible_count"] = 0
        details["legacy_unknown"] = False
        self._rejects("legacy_unknown")

    def test_concurrency_missing_advisory_lock_wait_or_wrong_sqlstate_rejected(self) -> None:
        cases = self._stage("concurrency_races_c1_c4")["details"]["cases"]
        cases["C2"]["advisory_lock_wait_observed"] = False
        self._rejects("C2 must observe advisory lock wait")
        cases["C2"]["advisory_lock_wait_observed"] = True
        cases["C3"]["advisory_lock_wait_observed"] = False
        self._rejects("C3 must observe advisory lock wait")
        cases["C3"]["advisory_lock_wait_observed"] = True
        cases["C1"]["t2_sqlstate"] = "23514"
        self._rejects("C1 must reject both with 25000")
        cases["C1"]["t2_sqlstate"] = "25000"
        cases["C4"]["edges"] = [[runner._ro(1401), runner._ro(1402)], [runner._ro(1402), runner._ro(1401)]]
        self._rejects("C4 must reject 25000 and keep 1401->1402")

    # Missing / tampered evidence files
    def test_missing_or_malformed_receipt_rejected(self) -> None:
        self._rejects("receipt: cannot read", write=False)
        (self.out_dir / runner.RECEIPT_FILENAME).write_text("{bad json", encoding="utf-8")
        self._rejects("receipt: cannot read", write=False)

    def test_missing_empty_tampered_or_traversal_log_rejected(self) -> None:
        (self.out_dir / runner.RECEIPT_FILENAME).write_text(json.dumps(self.receipt), encoding="utf-8")
        self._rejects("log_file: missing", write=False)

        self.log_bytes = b""
        self.receipt["log_sha256"] = _sha256_bytes(b"")
        self._rejects("commands.log is empty")

        self.receipt, self.log_bytes = _make_valid_receipt(REPO_ROOT)
        (self.out_dir / runner.LOG_FILENAME).write_bytes(b"tampered\n")
        (self.out_dir / runner.RECEIPT_FILENAME).write_text(json.dumps(self.receipt), encoding="utf-8")
        self._rejects("log_sha256:", write=False)

        self.receipt, self.log_bytes = _make_valid_receipt(REPO_ROOT)
        self.receipt["log_file"] = "../commands.log"
        self._rejects("log_file: expected")


class RunnerFailurePropagationTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out_dir = Path(tmp.name) / "evidence"
        self.head_sha = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"], text=True
        ).strip()

    def test_wrong_expected_sha_exits_nonzero_and_preserves_evidence(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = runner.main(
                [
                    "run",
                    "--expected-sha",
                    SHA_B,
                    "--run-id",
                    RUN_ID,
                    "--attempt",
                    ATTEMPT,
                    "--out-dir",
                    str(self.out_dir),
                    "--repo-root",
                    str(REPO_ROOT),
                ]
            )
        self.assertNotEqual(code, 0)
        receipt = json.loads((self.out_dir / runner.RECEIPT_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["exit_code"], code)
        self.assertIn("checkout SHA mismatch", receipt["fatal"])
        self.assertEqual(receipt["stages"][0]["name"], "preflight")
        self.assertEqual(receipt["stages"][0]["status"], "failed")
        log_text = (self.out_dir / runner.LOG_FILENAME).read_text(encoding="utf-8")
        self.assertIn("RUN FAIL", log_text)
        verify_buf = io.StringIO()
        with contextlib.redirect_stdout(verify_buf):
            vcode = runner.main(
                [
                    "verify",
                    "--evidence-dir",
                    str(self.out_dir),
                    "--expected-sha",
                    SHA_B,
                    "--run-id",
                    RUN_ID,
                    "--attempt",
                    ATTEMPT,
                    "--repo-root",
                    str(REPO_ROOT),
                ]
            )
        self.assertNotEqual(vcode, 0)

    def test_missing_dsn_env_exits_nonzero_and_preserves_log(self) -> None:
        # Use a clean temp git repo so this passes even while the working tree has uncommitted edits.
        with tempfile.TemporaryDirectory() as git_tmp:
            repo = Path(git_tmp)
            for rel in runner.PROPOSAL_FILES:
                dest = repo / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes((REPO_ROOT / rel).read_bytes())
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "fixture"], check=True)
            sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

            env = {k: v for k, v in os.environ.items() if k != "MISSING_TEST_DSN_VAR"}
            buf = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(buf):
                code = runner.main(
                    [
                        "run",
                        "--dsn-env",
                        "MISSING_TEST_DSN_VAR",
                        "--expected-sha",
                        sha,
                        "--run-id",
                        RUN_ID,
                        "--attempt",
                        ATTEMPT,
                        "--out-dir",
                        str(self.out_dir),
                        "--repo-root",
                        str(repo),
                    ]
                )
            self.assertNotEqual(code, 0)
            receipt = json.loads((self.out_dir / runner.RECEIPT_FILENAME).read_text(encoding="utf-8"))
            self.assertEqual(receipt["status"], "failed")
            self.assertIn("MISSING_TEST_DSN_VAR", receipt["fatal"])
            self.assertEqual(len(receipt["stages"]), 1)
            self.assertEqual(receipt["stages"][0]["status"], "failed")
            self.assertTrue((self.out_dir / runner.LOG_FILENAME).read_text(encoding="utf-8").strip())

    def test_mid_pipeline_stage_failure_preserves_partial_receipt_and_fails_verify(self) -> None:
        buf = io.StringIO()
        with (
            mock.patch.object(
                runner,
                "_stage_preflight",
                return_value=("postgresql://fake-never-connected", {"server_version_num": 160015}),
            ),
            mock.patch.object(
                runner,
                "_stage_migrations_and_seed",
                return_value={"migrations": [], "seed": {}},
            ),
            mock.patch.object(
                runner,
                "_stage_baseline",
                side_effect=runner.StageError("simulated SQL failure in 001_invariants.sql", exit_code=4),
            ),
            contextlib.redirect_stdout(buf),
        ):
            code = runner.main(
                [
                    "run",
                    "--expected-sha",
                    self.head_sha,
                    "--run-id",
                    RUN_ID,
                    "--attempt",
                    ATTEMPT,
                    "--out-dir",
                    str(self.out_dir),
                    "--repo-root",
                    str(REPO_ROOT),
                ]
            )
        self.assertEqual(code, 4)
        receipt = json.loads((self.out_dir / runner.RECEIPT_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["exit_code"], 4)
        self.assertEqual(
            [s["name"] for s in receipt["stages"]],
            ["preflight", "migrations_and_seed", "baseline_before_proposal"],
        )
        self.assertEqual(receipt["stages"][2]["status"], "failed")
        self.assertEqual(receipt["stages"][2]["exit_code"], 4)
        log_text = (self.out_dir / runner.LOG_FILENAME).read_text(encoding="utf-8")
        self.assertIn("simulated SQL failure", log_text)
        self.assertNotIn("fake-never-connected", log_text)
        self.assertNotIn("fake-never-connected", json.dumps(receipt))

        verify_buf = io.StringIO()
        with contextlib.redirect_stdout(verify_buf):
            vcode = runner.main(
                [
                    "verify",
                    "--evidence-dir",
                    str(self.out_dir),
                    "--expected-sha",
                    self.head_sha,
                    "--run-id",
                    RUN_ID,
                    "--attempt",
                    ATTEMPT,
                    "--repo-root",
                    str(REPO_ROOT),
                ]
            )
        self.assertNotEqual(vcode, 0)
        self.assertIn("missing=", verify_buf.getvalue())


class StaticContractAgreementTest(unittest.TestCase):
    def test_expected_ro_ids_match_proposal_sql_49_select_plus_4_perform(self) -> None:
        text = (REPO_ROOT / runner.PROPOSAL_TEST_SQL).read_text(encoding="utf-8")
        matches = re.findall(
            r"(SELECT|PERFORM)\s+pg_temp\.(?:assert_true|expect_error)\(\s*'(RO-\d+[a-z]?) ",
            text,
        )
        found_ids = [label for _, label in matches]
        self.assertEqual(len(found_ids), 53)
        self.assertEqual(len(set(found_ids)), 53)
        self.assertEqual(sum(op == "SELECT" for op, _ in matches), 49)
        self.assertEqual(sum(op == "PERFORM" for op, _ in matches), 4)
        self.assertEqual(set(found_ids), set(runner.EXPECTED_RO_IDS))

    def test_baseline_counts_match_formal_sql_tests(self) -> None:
        for rel, expected in runner.BASELINE_TESTS:
            with self.subTest(file=rel):
                text = (REPO_ROOT / rel).read_text(encoding="utf-8")
                count = len(re.findall(r"SELECT pg_temp\.(?:assert_true|expect_error)\(", text))
                self.assertEqual(count, expected)

    def test_workflow_security_and_runner_invocation(self) -> None:
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("contents: read", text)
        self.assertIn("persist-credentials: false", text)
        self.assertIn("github.event.pull_request.head.repo.full_name == github.repository", text)
        self.assertIn("image: postgres:16", text)
        self.assertNotIn("secrets.", text)
        uses = re.findall(r"uses:\s*([^\s#]+)", text)
        self.assertGreaterEqual(len(uses), 3)
        for ref in uses:
            self.assertRegex(ref, r"^[^@]+@[0-9a-f]{40}$", f"action not pinned to full SHA: {ref}")
        self.assertIn("tools/m04-review-origin-pg16/test_runner.py", text)
        self.assertIn("tools/m04-review-origin-pg16/run.py run", text)
        self.assertIn("tools/m04-review-origin-pg16/run.py verify", text)
        self.assertIn("if: ${{ always()", text)

    def test_doc_references_runner_without_duplicate_inline_scripts(self) -> None:
        text = DOC.read_text(encoding="utf-8")
        self.assertIn("tools/m04-review-origin-pg16/run.py", text)
        self.assertIn(".github/workflows/m04-review-origin-pg16.yml", text)
        self.assertNotIn("python3 - <<'PY'", text)
        self.assertNotIn('for f in database/migrations/[0-9][0-9][0-9][0-9]_*.sql', text)


if __name__ == "__main__":
    unittest.main()
