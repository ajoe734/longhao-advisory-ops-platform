"""Synthetic offline receipt mutations. None of these fixtures count as product evidence."""
from copy import deepcopy
import io
from contextlib import redirect_stdout
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

import run_catalog as run


def png(width=1440, height=900):
    def chunk(key, body):
        return struct.pack(">I", len(body)) + key + body + struct.pack(">I", zlib.crc32(key + body))
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) +
            chunk(b"IDAT", zlib.compress(bytes((width + 1) * height))) + chunk(b"IEND", b""))


def tap(titles):
    return "\n".join(["TAP version 13", *[f"ok {i} - {title}" for i, title in enumerate(titles, 1)],
                      f"1..{len(titles)}", f"# tests {len(titles)}", f"# pass {len(titles)}", "# fail 0", "# skipped 0",
                      "# cancelled 0", "# todo 0", ""])


def requests(name):
    path = run.ROOT + "/00000000-0000-4000-8000-000000000001"
    calls = [dict(method="GET", role="product", path=run.ROOT, status=200)]
    if name == "access":
        calls = [dict(method="GET", role="outsider", path=run.ROOT, status=403),
                 dict(method="GET", role="unscoped", path=run.ROOT, status=200),
                 dict(method="GET", role="unscoped", path=path + "/service-impact?expected_version=4", status=403)]
    for i, (role, action, status) in enumerate(run.WRITES[name]):
        body = {}
        response = dict(id=path.split("/")[-1], version=4, description_version="description-v1b",
                        reviews=[dict(id="original", action="compliance_approved")])
        route = action
        if action not in ("sync-checks", "description-revisions", "resumes", "resume-risk-confirmations"):
            body["action"] = action
            route = "reviews"
        if route == "sync-checks":
            response.update(sync_check=dict(result="accepted" if i == 5 else "unknown", reason=None if i == 5 else "no_receipt"),
                            customer_visible=i == 5)
        if name == "change" and status == 409:
            response = dict(code="catalog_source_changed")
        if name in ("material", "pending") and action == "compliance_approved":
            body["treatment_plan"] = dict(existing_services="manual_review", pending_applications="reassess",
                                          contract_basis_ref="contract", notification_plan_ref="notice")
            if name == "pending":
                body.update(resumed_service_refs=[], excluded_service_refs=[dict(service_ref=run.SERVICE,
                                                                                reason="pending_individual_review")])
        if action == "pause":
            body["pause_scope"] = dict(new_subscriptions="pause", existing_services="manual_review")
        if route == "resume-risk-confirmations":
            response["listing_state"] = "paused"
        if route == "resumes":
            body["resumed_service_refs"] = [run.SERVICE]
            response["resume_summary"] = dict(resume_scope=dict(replay_stale_signals=False),
                                               resumed_service_refs=[run.SERVICE],
                                               non_resumable_services=[dict(service_ref=run.ENDED, reason="contract_terminated")])
        calls.append(dict(method="POST", role=role, path=path + "/" + route, status=status, body=body,
                          key=f"request-{i}", version='"4"', response=response))
    if name == "approval":
        _, submit, refusal, research, approve, first, last = calls
        reviews = [dict(id="submission", role="product_operator", action="product_verified"),
                   dict(id="research", role="research_supervisor", action="research_verified"),
                   dict(id="original", role="compliance_reviewer", action="compliance_approved")]
        submit.update(version='"1"')
        submit["response"].update(version=2, reviews=reviews[:1], listing_state="pending_research",
                                  allowed_actions=["request_changes", "pause"])
        refusal.update(version='"2"', response=dict(code="forbidden"))
        research.update(version='"2"')
        research["response"].update(version=3, reviews=reviews[:2], listing_state="pending_compliance")
        approve.update(version='"3"')
        approve["response"].update(listing_state="approved", reviews=reviews)
        reload = dict(method="GET", role="product", path=run.ROOT, status=200, response=dict(items=[submit["response"]]))
        preview = dict(method="GET", role="product", path=path + "/service-impact?expected_version=2", status=200,
                       response=dict(status="known", pending_deliveries=dict(count=0)))
        authorized = dict(method="GET", role="compliance", path=run.ROOT, status=200,
                          response=dict(items=[dict(research["response"], allowed_actions=["compliance_approved"])]))
        calls = [calls[0], submit, reload, preview, refusal, research, authorized, approve, first, last]
    if name in ("change", "evidence"):
        calls[0]["response"] = dict(items=[dict(snapshot_version=1, listing_state="quarantined")])
        calls[-1]["response"]["snapshot_version"] = 2
        calls.append(dict(method="GET", role="product", path=run.ROOT, status=200,
                          response=dict(items=[dict(snapshot_version=1), dict(snapshot_version=2)])))
    return calls


class Receipt(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.expected = run.identity("chrome", "12", "2", "a" * 40)
        self.meta = dict(self.expected, round="b" * 32)
        browser = dict(name="Google Chrome", executable="chrome.exe", version="138.1.2.3")
        for kind in ("layout", "supplement"):
            run.dump(self.root / (kind + "-browser.json"), dict(run=self.meta, actual=browser))
        def marker(kind):
            return f'# {kind} {browser["name"]} {browser["version"]} {self.meta["round"]}\n'

        (self.root / "catalog.tap").write_text(tap([run.LAYOUT]) + marker("layout") + "".join(
            f"# {run.PRODUCT} {label} 1440×900 zh-TW page/screen [[1440,1440]]\n" for label in run.MAIN), encoding="utf8")
        (self.root / "supplement.tap").write_text(tap(["catalog " + name for name in run.TEXT]) + marker("supplement"), encoding="utf8")
        pixel = png()
        for label in run.MAIN:
            (self.root / (label + ".png")).write_bytes(pixel)
        hashes = {p.name: run.digest(p) for p in self.root.glob("*.png")}
        layout = [c for c in requests("approval") if c["status"] == 200]
        run.dump(self.root / "layout-requests.json", dict(run=self.meta, calls=layout * 2, hashes=hashes))
        for name, text in run.TEXT.items():
            shots = []
            for label, phrases in text.items():
                path = self.root / (label + ".png")
                path.write_bytes(pixel)
                shots.append(dict(label=label, phrases=phrases, text="。".join(phrases), facts=[1440, 900, "zh-TW"],
                                  after=1, sha256=run.digest(path)))
            if name == "approval":
                for shot, after in zip(shots, [1, 3, 3, 4, 7, 9, 9, 10], strict=True):
                    shot["after"] = after
                shots[1]["controls"] = dict(row=["退回修正", "評估暫停影響"],
                                            review=["選擇退回修正", "選擇評估暫停影響"], approvals=0)
            run.dump(self.root / (name + ".json"), dict(run=self.meta, name=name, calls=requests(name),
                                                       shots=shots, status="passed", errors=[]))
        self.receipt = run.results(self.root, self.meta, dict(layout=0, supplement=0))
        (self.root / "report.md").write_text(run.report(self.root, self.receipt), encoding="utf8")
        self.console = self.seal()
        self.verify(self.console)

    def seal(self, receipt=None):
        # Recompute even the outer digest to exercise structural checks independently.
        path = self.root / "receipt.json"
        run.dump(path, dict(receipt or self.receipt, files=run.inventory(self.root)))
        return run.digest(path)

    def verify(self, console):
        with redirect_stdout(io.StringIO()):
            run.verify(self.root, self.expected, console)

    def collect_fixture(self, layout=0, supplement=0, *, success=False, checkout_error=None):
        # Replace the hosted process boundary only. Use the real collector, report and verifier.
        with (patch.object(run, "sys", platform="win32"),
              patch.object(run.uuid, "uuid4", return_value=run.uuid.UUID(self.meta["round"])),
              patch.object(run, "execute", side_effect=[layout, supplement]),
              patch.object(run, "checkouts", side_effect=checkout_error), redirect_stdout(io.StringIO())):
            if success:
                run.collect(self.root, self.expected)
            else:
                with self.assertRaises(ValueError):
                    run.collect(self.root, self.expected)
        receipt = run.read(self.root / "receipt.json")
        report = (self.root / "report.md").read_text(encoding="utf8")
        for row in receipt["rows"] + receipt["states"]:
            self.assertIn(f'|{row["id"]}|{row["status"]}|', report)
        return receipt, report

    def test_collect_after_last_layout_shot(self):
        path = self.root / "catalog.tap"
        text = path.read_text(encoding="utf8")
        path.write_text(text.replace("ok 1 - ", "not ok 1 - ").replace("# pass 1", "# pass 0")
                        .replace("# fail 0", "# fail 1") + "  location: catalog-layout.test.mjs:15:1\n"
                        "  error: |-\n    handoffs differ\n  stack: |-\n    at catalog-layout.test.mjs:334:10\n",
                        encoding="utf8")
        receipt, report = self.collect_fixture(layout=1)
        self.assertEqual([r["status"] for r in receipt["rows"]], ["failed"] * 9)
        self.assertIn("not ok 1", receipt["rows"][0]["reason"])
        self.assertIn("handoffs differ", report)
        self.assertIn("catalog-layout.test.mjs:334:10", report)

    def test_collect_shared_failures_and_report(self):
        receipt, report = self.collect_fixture(success=True)
        self.assertFalse(receipt["errors"])
        self.assertNotIn("首個失敗步驟", report)
        path = self.root / "report.md"
        path.write_text(report.replace("undefined/14", "14/14"), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "report mismatch"):
            self.verify(self.seal())
        receipt, _ = self.collect_fixture(checkout_error=ValueError("product dirty"))
        self.assertTrue(all(r["status"] == "failed" for r in receipt["rows"] + receipt["states"]))
        path = self.root / "layout-requests.json"
        requests = run.read(path)
        requests["calls"][0]["status"] = 500
        run.dump(path, requests)
        receipt, _ = self.collect_fixture()
        self.assertTrue(all(r["status"] == "failed" for r in receipt["rows"]))
        self.assertTrue(all(r["status"] == "passed" for r in receipt["states"]))

    def test_collect_layout_summary_skip_and_exit(self):
        path = self.root / "catalog.tap"
        text = path.read_text(encoding="utf8")
        for replacement, code in [(text.replace("# pass 1", "# pass 0"), 0),
                                  (text.replace(run.LAYOUT, run.LAYOUT + " # SKIP")
                                   .replace("# skipped 0", "# skipped 1").replace("# pass 1", "# pass 0"), 0),
                                  (text, 1)]:
            with self.subTest(tap=replacement.splitlines()[1], code=code):
                path.write_text(replacement, encoding="utf8")
                receipt, report = self.collect_fixture(layout=code)
                self.assertTrue(all(r["status"] == "failed" and r["reason"] for r in receipt["rows"]))
                self.assertIn("catalog.tap", report)

    def test_collect_layout_originals(self):
        receipt, _ = self.collect_fixture(success=True)
        self.assertTrue(all(r["status"] == "passed" for r in receipt["rows"] + receipt["states"]))
        path = self.root / "S02.2-limited.png"
        for missing in (False, True):
            with self.subTest(missing=missing):
                if missing:
                    path.unlink()
                else:
                    path.write_bytes(png(1440, 901))
                receipt, report = self.collect_fixture()
                self.assertEqual([r["id"] for r in receipt["rows"] if r["status"] == "failed"],
                                 ["UC-02-C-N01", "UC-02-C-E01"])
                self.assertIn("S02.2-limited", receipt["rows"][-2]["reason"])
                self.assertIn("重跑", report)

    def test_collect_supplement_tap_overrides_passed_json(self):
        path = self.root / "supplement.tap"
        text = path.read_text(encoding="utf8")
        path.write_text(text.replace("ok 7 - ", "not ok 7 - ").replace("# pass 10", "# pass 9")
                        .replace("# fail 0", "# fail 1"), encoding="utf8")
        receipt, report = self.collect_fixture(supplement=1)
        self.assertEqual([r["status"] for r in receipt["rows"]], ["passed"] * 6 + ["failed"] * 3)
        self.assertEqual(receipt["states"][3]["status"], "failed")
        self.assertIn("not ok 7 - catalog recovery", report)
        path.write_text(text.replace("# skipped 0", "# skipped 1"), encoding="utf8")
        receipt, _ = self.collect_fixture()
        self.assertTrue(all(r["status"] == "failed" for r in receipt["rows"] + receipt["states"]))

    def mutate(self, name, change):
        path = self.root / (name + ".json")
        original = path.read_bytes()
        try:
            data = run.read(path)
            change(data)
            run.dump(path, data)
            with self.assertRaises(ValueError):
                self.verify(self.seal())
        finally:
            path.write_bytes(original)
            self.seal()

    def test_matrix(self):
        self.assertEqual((len(self.receipt["rows"]), len(self.receipt["states"])), (9, 8))
        for key in ("rows", "states"):
            for mutation in ("missing", "duplicate", "failed", "invalid", "not_run", "no images"):
                with self.subTest(key=key, mutation=mutation):
                    data = deepcopy(self.receipt)
                    rows = data[key]
                    if mutation == "missing":
                        rows.pop()
                    elif mutation == "duplicate":
                        rows[-1] = rows[0]
                    elif mutation == "no images":
                        rows[0]["images"] = []
                    else:
                        rows[0]["status"] = mutation
                    with self.assertRaises(ValueError):
                        self.verify(self.seal(data))

    def test_wrong_candidate_and_splicing(self):
        for field, value in (("product", "c" * 40), ("tool", "d" * 40), ("run", "13"), ("attempt", "1"),
                             ("channel", "msedge"), ("round", "f" * 32)):
            other = deepcopy(self.receipt)
            other["run"][field] = value
            with self.assertRaises(ValueError):
                self.verify(self.seal(other))
            self.mutate("approval", lambda data: data["run"].update({field: value}))
        self.mutate("layout-browser", lambda data: data["run"].update(attempt="3"))
        self.mutate("supplement-browser", lambda data: data["actual"].update(version="139.0.1.1"))
        self.mutate("layout-requests", lambda data: data["run"].update(round="0" * 32))

    def test_console_and_image(self):
        with self.assertRaisesRegex(ValueError, "console"):
            self.verify("f" * 64)
        self.mutate("layout-requests", lambda data: data["hashes"].update({"S02.1-source.png": "b" * 64}))
        self.mutate("access", lambda data: data["shots"][0].update(sha256="a" * 64))
        path = self.root / "denied.png"
        path.write_bytes(png(1440, 901))
        with self.assertRaisesRegex(ValueError, "originals"):
            self.verify(self.console)
        with self.assertRaises(ValueError):
            self.verify(self.seal())

    def test_deleted_assertion_or_text(self):
        self.mutate("approval", lambda data: data["shots"][0]["phrases"].pop())
        self.mutate("approval", lambda data: data["shots"][0].update(text="待審"))
        self.mutate("recovery", lambda data: data["shots"].pop())
        self.mutate("change", lambda data: data["shots"][0].update(facts=[1440, 900, "en-US"]))

    def test_denial_lookup_and_resume(self):
        self.mutate("access", lambda data: data["calls"][-1].update(status=200))
        self.mutate("change", lambda data: data["calls"][-2]["response"].update(code="version_conflict"))
        for name in ("change", "evidence"):
            self.mutate(name, lambda data: data["calls"].pop())
        self.mutate("unavailable", lambda data: data["shots"][0].update(text="來源資料載入失敗，最後可靠時點 2026/12/19 下午4:30:00。不以零報酬或零持倉代替"))
        self.mutate("approval", lambda data: data["calls"][-1].update(version='"5"'))
        self.mutate("approval", lambda data: data["calls"][-1]["response"]["reviews"][0].update(id="recreated"))
        self.mutate("recovery", lambda data: data["calls"][-1]["response"]["resume_summary"].update(resumed_service_refs=[run.ENDED]))
        self.mutate("pending", lambda data: data["calls"][-1]["body"].update(excluded_service_refs=[]))

    def test_product_cannot_approve_from_either_entry(self):
        for scope, label in [("row", "核定此版本"), ("review", "選擇核定此版本")]:
            self.mutate("approval", lambda d: d["shots"][1]["controls"][scope].append(label))
        self.mutate("approval", lambda d: d["shots"][1]["controls"].update(approvals=1))
        self.mutate("approval", lambda d: d["shots"][1].update(text=d["shots"][1]["text"] + "選擇核定此版本"))
        self.mutate("approval", lambda d: d["shots"][1].pop("controls"))
        self.mutate("approval", lambda d: d["shots"][3].update(after=3))
        self.mutate("approval", lambda d: d["calls"][1]["response"]["allowed_actions"].append("compliance_approved"))
        self.mutate("approval", lambda d: d["calls"][2]["response"]["items"][0]["allowed_actions"].pop())
        self.mutate("approval", lambda d: d["calls"][3]["response"].update(status="unknown"))
        self.mutate("approval", lambda d: d["calls"][4].update(status=200))
        self.mutate("approval", lambda d: d["calls"][4]["response"].update(code="wrong_reason"))
        self.mutate("approval", lambda d: d["calls"][4].update(version='"1"'))
        self.mutate("approval", lambda d: d["calls"][6]["response"]["items"][0].update(allowed_actions=[]))
        self.mutate("approval", lambda d: d["calls"][7]["response"]["reviews"][-1].update(role="product_operator"))
        self.mutate("approval", lambda d: d["calls"][7].update(role="product"))

    def test_no_skipped_or_wrong_target(self):
        for key in ("catalog", "supplement"):
            path = self.root / (key + ".tap")
            original = path.read_text(encoding="utf8")
            for text in (original.replace(self.meta["round"], "e" * 32), original.replace("# skipped 0", "# skipped 1"), original.replace("ok 1 - ", "ok 1 - other ")):
                path.write_text(text, encoding="utf8")
                with self.assertRaises(ValueError):
                    self.verify(self.seal())
            path.write_text(original, encoding="utf8")

    def test_missing_data_and_failed_assertion(self):
        (self.root / "returned.json").unlink()
        run.dump(self.root / "evidence.json", dict(run=self.meta, name="evidence", status="failed", failure="step 2"))
        rows = run.results(self.root, self.meta, self.receipt["exit"])["rows"]
        self.assertEqual([r["status"] for r in rows[:3]], ["passed", "failed", "not_run"])
        self.assertIn("returned", rows[2]["reason"])
        self.assertEqual(rows[1]["reason"], "step 2")
        with self.assertRaises(ValueError):
            self.verify(self.seal(dict(self.receipt, rows=rows)))


if __name__ == "__main__":
    unittest.main()
