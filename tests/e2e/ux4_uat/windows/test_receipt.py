"""Offline tests. No product process, web listener, Playwright or installed Edge needed."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib
from uuid import uuid4

import inspect_receipt as check
import run_windows as runner


TOOL = "b" * 40
PRODUCT = "d" * 40
BOUND = check.Binding(TOOL, PRODUCT, 123)
ORIGIN = "http://127.0.0.1:49312"


def png_fixture():
    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))

    header = struct.pack(">IIBBBBB", 1440, 900, 8, 2, 0, 0, 0)
    pixels = zlib.compress((b"\0" + b"\x01\x02\x03" * 1440) * 900)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


PNG = png_fixture()


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.receipt = self.root / "receipt.json"
        self.browser = self.root / "browser.json"
        matrix_hash, self.cases = check.matrix()
        checks = {
            "WB-retry": {"fault": 503, "completed": 12},
            "WB-return": {"before": 871, "after": 872, "keys": ["Enter", "Enter"],
                          "focus": "original-row", "filter": "completed"},
            "WB-delivery": {"filter": "unknown_external_result", "target": "original-delivery"},
            "WB-denied": {"identity": "member-a", "status": 403},
        }
        self.evidence = dict(platform="win32", origin=ORIGIN, edge="145.0.100.32", channel="msedge",
                             ready=dict(environment="test", provider_mode="synthetic", loaded_modules=14),
                             viewport=[1440, 900], checks=checks, manual=[], outcome="finished", images={})
        for key in checks:
            self.add_image(key + ".png")
        coverage = {**dict.fromkeys(checks, "passed"), **dict.fromkeys(self.cases, "not_run")}
        self.run = dict(schema="UX4-UAT-Edge/2", uat_pr=123, target=PRODUCT, product_sha=PRODUCT, tool_sha=TOOL,
                        matrix_sha256=matrix_hash, origin=ORIGIN, mode="smoke", outcome="smoke_only", stage="closed",
                        system="Windows", windows="10.0.26100", node="v22.23.5", python="3.12.3",
                        edge=self.evidence["edge"], started_utc="2026-12-12T10:12:12Z", ended_utc="2026-12-12T10:14:12Z",
                        commands=dict.fromkeys(check.COMMANDS, 0), coverage=coverage,
                        acceptance="pending", visual_review_required=True)

    def add_image(self, name):
        (self.root / name).write_bytes(PNG)
        self.evidence["images"][name] = check.digest(PNG)

    def seal(self):
        runner.save(self.browser, self.evidence)
        self.run["browser_sha256"] = check.digest(self.browser.read_bytes())
        runner.save(self.receipt, self.run)
        return check.digest(self.receipt.read_bytes())

    def reject(self):
        # Rehash both manifests to exercise semantic checks independently of the outer digest.
        with self.assertRaises(ValueError):
            check.inspect(self.root, self.seal(), BOUND)

    def test_smoke_is_never_acceptance(self):
        result = check.inspect(self.root, self.seal(), BOUND)
        self.assertEqual(result, {"smoke_checks": 4, "manual_captures": 0, "not_run": 390,
                                  "visual_review_required": True, "acceptance": "pending"})
        for key, value in (("acceptance", "passed"), ("visual_review_required", False), ("outcome", "complete"),
                           ("stage", "preflight"), ("coverage", {}), ("ended_utc", self.run["started_utc"])):
            with self.subTest(key=key), patch.dict(self.run, {key: value}):
                self.reject()

    def test_product_tool_and_matrix_are_pinned_independently(self):
        for key, value in (("target", TOOL), ("product_sha", PRODUCT[:12]),
                           ("product_sha", "42e091fb0cf678e94d8e98531d78f3434486ccea"),
                           ("tool_sha", PRODUCT), ("tool_sha", "c" * 40), ("matrix_sha256", "f" * 64)):
            with self.subTest(key=key), patch.dict(self.run, {key: value}):
                self.reject()

    def test_old_or_other_run_cannot_supply_integrated_evidence(self):
        for change in (dict(schema="UX4-UAT-Edge/1"), dict(uat_pr=124),
                       dict(target=check.MATRIX_BASE, product_sha=check.MATRIX_BASE),
                       dict(target="e" * 40, product_sha="e" * 40)):
            with self.subTest(change=change), patch.dict(self.run, change):
                self.reject()

    def test_platform_and_loopback(self):
        for key, value in (("windows", ""), ("system", "Linux"), ("edge", "Chrome"), ("edge", "144.0.0.1")):
            with self.subTest(key=key), patch.dict(self.run, {key: value}):
                self.reject()
        for key, value in (("channel", "chrome"), ("platform", "linux"), ("viewport", [800, 600])):
            with self.subTest(key=key), patch.dict(self.evidence, {key: value}):
                self.reject()
        for key, value in (("provider_mode", "configured"), ("environment", "production"), ("loaded_modules", 13)):
            with self.subTest(key=key), patch.dict(self.evidence["ready"], {key: value}):
                self.reject()
        for url in ("https://prod.invalid", "http://localhost:8080", "http://0.0.0.0:8080", ORIGIN + "@prod.invalid",
                    "http://127.0.0.1:65536", "http://127.0.0.1:80", ORIGIN + "/admin", ORIGIN + "?x=1"):
            with self.subTest(url=url), patch.dict(self.evidence, origin=url), patch.dict(self.run, origin=url):
                self.reject()

    def test_missing_and_changed_evidence(self):
        expected = self.seal()
        self.receipt.write_bytes(self.receipt.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "receipt digest"):
            check.inspect(self.root, expected, BOUND)
        expected = self.seal()
        self.browser.write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "browser digest"):
            check.inspect(self.root, expected, BOUND)
        image = self.root / "WB-return.png"
        image.write_bytes(PNG + b"x")
        self.reject()
        image.write_bytes(b"")
        self.evidence["images"][image.name] = check.digest(b"")
        self.reject()
        image.unlink()
        del self.evidence["images"][image.name]
        self.reject()
        self.add_image(image.name)
        (self.root / "extra.txt").touch()
        self.reject()

    def test_missing_logs_and_duplicate_keys(self):
        expected = self.seal()
        self.browser.unlink()
        with self.assertRaises(ValueError):
            check.inspect(self.root, expected, BOUND)
        with self.assertRaises(ValueError):
            check.decode('{"browser":1,"browser":0}')

    def test_no_empty_skipped_or_failed_run(self):
        for value in (None, False, "0", 1, -1, 130):
            with self.subTest(value=value), patch.dict(self.run["commands"], browser=value):
                self.reject()
        for key, value in (("commands", {}), ("outcome", "interrupted"), ("outcome", "failed")):
            with self.subTest(key=key), patch.dict(self.run, {key: value}):
                self.reject()
        for key, value in (("checks", {}), ("outcome", "running"), ("outcome", "skipped")):
            with self.subTest(key=key), patch.dict(self.evidence, {key: value}):
                self.reject()
        for key, value in (("after", 920), ("keys", []), ("focus", "body")):
            with self.subTest(key=key), patch.dict(self.evidence["checks"]["WB-return"], {key: value}):
                self.reject()
        for key, value in (("WB-retry", "skipped"), ("UC-01.normal", "passed"), ("X6", "captured")):
            with self.subTest(key=key), patch.dict(self.run["coverage"], {key: value}):
                self.reject()
        del self.run["coverage"]["UC-21.nav-10"]
        self.reject()

    def manual_scenarios(self):
        before, after = "2026-12-09T15:59:59Z", "2026-12-09T16:00:00Z"
        self.evidence["scenarios"] = {
            "X6": dict(signature=str(uuid4()), version=str(uuid4())),
            "midnight": dict(dates=["2026-12-09", "2026-12-10", "2026-12-11"], approved=str(uuid4()),
                             payments=[dict(id=str(uuid4()), at=t) for t in (before, after, after)],
                             trials=[dict(id=str(uuid4()), cutoff=before, count=1, total="1142.86"),
                                     dict(id=str(uuid4()), cutoff=after, count=2, total="35428.57"),
                                     dict(id=str(uuid4()), cutoff="2026-12-10T00:00:00Z", count=3, total="104000")])}

    def test_replay_requires_same_round_observations_and_images(self):
        self.manual_scenarios()
        self.run["mode"] = "replay"
        plan = check.replay_plan(self.evidence["scenarios"])
        replay = self.evidence["replay"] = {}
        for key, observed in plan.items():
            replay[key] = dict(state="passed", observed=observed)
            self.add_image(key + ".png")
        self.reject()  # Missing supplemental finance screenshots.
        self.add_image("costs-start.png")
        for period in ("before", "after", "midnight"):
            self.add_image(period + "-snapshot.png")
            self.add_image(period + "-total.png")
        with patch.dict(self.evidence["scenarios"]["X6"], signature=str(uuid4())):
            self.reject()
        summary = check.inspect(self.root, self.seal(), BOUND)
        self.assertEqual((summary["replay_checks"], summary["not_run"], summary["acceptance"]), (16, 390, "pending"))
        for key, changes in (
                ("before", dict(total=0)), ("after", dict(start="2026-12-09")),
                ("midnight", dict(payments=plan["before"]["payments"] * 3)),
                ("costs", {"AI": 90, "資料": 150}), ("trial-1", dict(id=plan["trial-2"]["id"])),
                ("trial-2", dict(total="104000")), ("trial-3", dict(state="posted")), ("posted", dict(journals=0)),
                ("X6-disabled", dict(disabled=1)), ("X6-return", dict(sameRow=False)),
                ("X6-original", dict(timeout=False)), ("X6-denied", dict(rows=1)), ("X6-version", dict(status=200)),
                ("X6-compliance", dict(drill=1)), ("X6-reviewer", dict(original=False)),
                ("X6-history", dict(unchanged=False)), ("X6-history", dict(headers={}))):
            with self.subTest(key=key), patch.dict(replay[key]["observed"], changes):
                self.reject()
        with patch.dict(replay["X6-denied"], state="failed"):
            self.reject()
        with patch.dict(self.run, mode="manual"):
            self.reject()
        with patch.dict(replay, {}, clear=True):
            self.reject()
        (self.root / "posted.png").unlink()
        self.reject()

    def test_scenarios_cannot_grant_credit_or_mix_boundaries(self):
        self.manual_scenarios()
        self.reject()  # Smoke-only runs have no scenario data.
        self.run["mode"] = "manual"
        self.assertEqual(check.inspect(self.root, self.seal(), BOUND)["not_run"], 390)
        data = self.evidence["scenarios"]
        ledger = data["midnight"]
        with patch.dict(ledger["payments"][1], at=ledger["payments"][0]["at"]):
            self.reject()
        with patch.dict(ledger["trials"][0], count=3):
            self.reject()
        with patch.dict(data["X6"], signature=ledger["approved"]):
            self.reject()
        del self.evidence["scenarios"]
        self.reject()

    def test_manual_capture_fail_and_skip_are_distinct(self):
        self.manual_scenarios()
        self.run["mode"] = "manual"
        item = dict(id="X6", state="captured", focus="BUTTON", focusVisible=True, pageY=570, tableXY=[144, 0])
        self.evidence["manual"].append(item)
        self.add_image("manual-1.png")
        self.run["coverage"]["X6"] = "captured"
        result = check.inspect(self.root, self.seal(), BOUND)
        self.assertEqual(result["manual_captures"], 1)
        self.assertEqual(result["acceptance"], "pending")
        for state in ("passed", "failed", "skipped"):
            item["state"] = self.run["coverage"]["X6"] = state
            self.reject()
        self.evidence["manual"].append({**item, "state": "captured"})
        self.assertEqual(check.results(self.cases, self.evidence)["X6"], "skipped")
        item.update(id="UC-01.nav-index", state="captured")
        self.reject()


class RunnerTests(unittest.TestCase):
    def test_expanded_matrix_links_to_the_actual_tests_and_product(self):
        spec = check.decode((check.HERE / "coverage.json").read_bytes())
        _, cases = check.matrix()
        for source in spec["tests"].values():
            name, _, symbol = source.partition("::")
            code = (check.ROOT / name).read_text(encoding="utf-8")
            if symbol:
                self.assertIn(f"def {symbol}(", code)
        roles = (check.ROOT / "apps/api/src/longhao_platform/synthetic_identities.py").read_text()
        routes = {row["path"] for row in check.decode((check.ROOT / "apps/admin/src/registry.json").read_bytes())}
        routes.update(("/work", "/research/candidates/decision-inbox"))
        for i in range(1, 22):
            screen = cases[f"F{i:02}"]
            self.assertIn(screen["path"], routes)
            self.assertIn(f'_p("{screen["role"]}"', roles)
            prefix = f"UC-{i:02}."
            self.assertEqual({key[len(prefix):] for key in cases if key.startswith(prefix)},
                             {"entry", "normal", "exception", "return", "recovered", "nav-index"}
                             | {f"nav-{n:02}" for n in range(1, 11)})
        report = (check.ROOT / "qa/ux4-uat.md").read_text(encoding="utf-8")
        for name, row in spec["manual"]["kpi"].items():
            self.assertIn(f'|{name}|{row["role"]}|{row["t_status"]}|{row["t_rows"]}|', report)

    def test_isolated_environment(self):
        with patch.dict(os.environ, LONGHAO_ENV="production", LONGHAO_M10_STATE_PATH="old",
                        HTTPS_PROXY="ignored", NODE_OPTIONS="ignored", PYTHONPATH="old", PRIVATE_VALUE="ignored"):
            env = runner.environment()
            self.assertEqual(env["LONGHAO_ENV"], "test")
            self.assertEqual(env["LONGHAO_DECISION_SQLITE_PATH"], ":memory:")
            self.assertFalse({"LONGHAO_M10_STATE_PATH", "HTTPS_PROXY", "NODE_OPTIONS", "PYTHONPATH", "PRIVATE_VALUE"} & env.keys())

    def test_command_preserves_actual_nonzero_exit(self):
        with tempfile.TemporaryDirectory() as path:
            report = {"commands": {}}
            receipt = Path(path) / "receipt.json"
            with redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
                runner.run_command("build", [sys.executable, "-c", "raise SystemExit(37)"], path,
                                   runner.environment(), report, receipt)
            self.assertEqual(json.loads(receipt.read_bytes())["commands"]["build"], 37)

    def test_preflight_and_interruption_keep_partial_receipt(self):
        for exc, code, outcome in ((ValueError("prerequisite"), 1, "failed"), (KeyboardInterrupt(), 130, "interrupted")):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as path, \
                    patch.object(runner, "preflight", side_effect=exc), redirect_stdout(io.StringIO()):
                folder = Path(path) / "run"
                self.assertEqual(runner.collect(folder, "smoke", BOUND), code)
                raw = (folder / "receipt.json").read_bytes()
                report = json.loads(raw)
                self.assertEqual(report["outcome"], outcome)
                self.assertIsNone(report["commands"]["browser"])
                self.assertEqual(set(report["coverage"].values()), {"not_run"})
                with self.assertRaises(ValueError):
                    check.inspect(folder, check.digest(raw), BOUND)
                with self.assertRaises(FileExistsError):
                    runner.collect(folder, "smoke", BOUND)


if __name__ == "__main__":
    unittest.main()
