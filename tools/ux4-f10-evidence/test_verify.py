"""Offline tests only. Never browser evidence or an acceptance decision."""
import copy
import json
import struct
import zlib
from uuid import uuid4
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import verify as v


# Execute the same synthetic seed as capture in two fresh processes. No server or Edge.
API_PROBE = """
with TestClient(app) as client:
    path = "/api/v1/subscriptions/applications"
    identities = client.get("/internal/platform/dev-identities").json()["items"]
    def auth(role):
        return {"Authorization": next(i["authorization"] for i in identities if i["key"] == role)}
    headers = auth("member-a")
    match = "/api/v1/member/portfolio-matching"
    etag = client.get(match, headers=headers).headers["etag"]
    choice = client.post(match + "/selection", headers={**headers, "If-Match": etag,
                         "Idempotency-Key": "probe-selection"},
                         json={"action": "select", "portfolio_refs": ["model-a", "model-b"]})
    assert choice.status_code == 200
    handoff = choice.json()["handoff_id"]
    corrected = contract if sys.argv[1] == "upgrade" else None
    for n, (value, status) in enumerate((("bad-contract", 422), ("still-invalid", 422),
            ("12345678-1234-4234-8234-123456789abc", 404), (corrected, 201))):
        response = client.post(path, headers={**headers, "Idempotency-Key": f"probe-submit-{n}"},
                               json={"plan_id": "model_signal", "handoff_id": handoff,
                                     "preceding_contract_id": value})
        assert response.status_code == status, (n, response.status_code)
        body = response.json()
        if status == 422:
            assert body["detail"][0]["loc"] == ["body", "preceding_contract_id"]
        if status == 404:
            assert body["code"] == "preceding_contract_unavailable"
    assert body["state"] == "draft" and body["preceding_contract_id"] == corrected
    assert body["handoff_id"] == handoff and body["fixed_total"]["amount"] == "2400.00"
    for role, expected in zip(("member-a", "sales", "member-b", "contract-operator"), (200, 403, 404, 200)):
        assert client.get(path + "/" + body["application_id"], headers=auth(role)).status_code == expected
"""


class HistoryTests(unittest.TestCase):
    def test_real_pr118_and_original_refusal(self):
        pins = v.verify_binding()
        code = v.git(v.ROOT, "show", pins["merge"] + ":tests/e2e/ux4_uat/windows/product_binding.py")
        namespace = {}
        exec(code, namespace)
        with self.assertRaisesRegex(ValueError, "wrong squash or PR number"):
            namespace["Binding"](pins["candidate"], pins["merge"], 118).verify(v.ROOT, pins["candidate"])

    def test_export_and_subscription_fixture(self):
        with tempfile.TemporaryDirectory() as work:
            product = Path(work) / "product"
            self.assertEqual(v.export_product(product), 1192)
            fixture = subprocess.check_output([
                "node", "--input-type=module", "-e",
                'import {fixture} from "./capture.mjs"; process.stdout.write(fixture)',
            ], cwd=v.HERE, text=True)
            for correction in ("blank", "upgrade"):
                with self.subTest(correction=correction):
                    subprocess.run([sys.executable, "-E", "-X", "utf8", "-B", "-c",
                                    fixture + API_PROBE, correction], cwd=product, check=True, timeout=180)

    def test_isolated_squash(self):
        with tempfile.TemporaryDirectory() as work:
            repo = Path(work)

            def git(*args):
                return v.git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                             "-c", "commit.gpgsign=false", *args)

            def commit(subject):
                git("add", ".")
                git("commit", "-qm", subject)
                return git("rev-parse", "HEAD")

            git("init", "-q")
            for name in v.CHANGES:
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("before")
            b = commit("base")
            for name in v.CHANGES:
                (repo / name).write_text("reviewed")
            c = commit("review")
            (repo / sorted(v.CHANGES)[0]).write_text("other candidate")
            wrong = commit("other")
            git("switch", "--detach", b)
            (repo / "intervening").write_text("separate PR")
            p = commit("dev moved")
            git("restore", "--source", c, "--", *v.CHANGES)
            m = commit("fix(admin): synthetic (#118)")
            git("update-ref", "refs/remotes/origin/dev", m)
            pins = dict(pr=118, candidate=c, merge=m, parent=p, base=b,
                        candidate_tree=git("rev-parse", c + "^{tree}"), tree=git("rev-parse", m + "^{tree}"))
            v.check_history(repo, pins)
            with self.assertRaisesRegex(ValueError, "wrong PR"):
                v.check_history(repo, dict(pins, pr=119))
            with self.assertRaisesRegex(ValueError, "wrong squash parent"):
                v.check_history(repo, dict(pins, parent=b))
            with self.assertRaisesRegex(ValueError, "wrong candidate base"):
                v.check_history(repo, dict(pins, base=p))
            with self.assertRaisesRegex(ValueError, "delta"):
                v.check_history(repo, dict(pins, candidate=wrong, candidate_tree=git("rev-parse", wrong + "^{tree}")))
            git("switch", "--detach", p)
            git("restore", "--source", c, "--", *v.CHANGES)
            (repo / "extra").write_text("unreviewed")
            extra = commit("fix(admin): synthetic (#118)")
            git("update-ref", "refs/remotes/origin/dev", extra)
            with self.assertRaisesRegex(ValueError, "delta"):
                v.check_history(repo, dict(pins, merge=extra, tree=git("rev-parse", extra + "^{tree}")))


TEST_ONLY = "offline-test-only"
TOOL = "1" * 40
START = "2026-12-20T10:00:00.000Z"


def synthetic_png():
    """Synthetic scanlines only. No browser or stored image fixture."""
    def chunk(name, block):
        return struct.pack(">I", len(block)) + name + block + struct.pack(">I", zlib.crc32(name + block))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1440, 900, 8, 2, 0, 0, 0))
            + chunk(b"tEXt", b"source\0offline-test-only") + chunk(b"IDAT", zlib.compress(bytes(4321 * 900)))
            + chunk(b"IEND", b""))


def simulated_case(name, index, run):
    contract, handoff, application = (str(uuid4()) for _ in range(3))
    events = []
    data = dict(origin=f"http://127.0.0.1:{5000 + index}", contract=contract, run=run, name=name,
                edge="159.0.1.2", platform="Windows", python="3.12.3", ready=v.READY.copy(),
                product=v.PRODUCT["merge"], events=events, state="captured")

    def emit(event, **values):
        events.append(dict(event=event, utc=START, ms=index * 100 + len(events), **values))

    def sample(value, trace="", focus="preceding", hint=None, busy=False, confirmed=True):
        lookup = hint == v.LOOKUP
        invalid = lookup or hint == v.FORMAT
        hint_id = "lookup-error" if lookup else "preceding-contract-error" if invalid else "" if hint else None
        field = "lookup" if lookup else "preceding"
        rect = dict(visible=True, box=[580, 410, 170, 23])
        return dict(value=value, focus=focus, foreground=True, actor="member-a", field=field,
                    trace=[[10 * len(events) + i, *pair.split("/")] for i, pair in enumerate(trace.split())],
                    hash="#/applications", viewport=[1440, 900], scroll=[0, 200], disabled=busy,
                    fieldRect=rect, focusRect=copy.deepcopy(rect) if focus == field else
                    dict(visible=True, box=[500, 680, 310, 32]), hint=hint, hintId=hint_id,
                    hintRect=dict(visible=True, box=[470, 450, 550, 70]) if hint else None,
                    invalid="true" if invalid else "false", described=hint_id if invalid else None,
                    handoff="模型選擇已確認 · " + handoff if confirmed else
                    None if lookup else "可選一個或多個合資格模型。")

    for step in ("empty-1", "empty-2"):
        emit(step, **sample("   ", "Tab/lookup focusin/open Enter/open submit/open focusin/lookup",
                            "lookup", v.LOOKUP, confirmed=False))
    emit("bad", **sample("bad-contract", "input/lookup input/preceding", confirmed=False))
    emit("selection", actor="member-a", status=200, path="/api/v1/member/portfolio-matching/selection",
         body=dict(action="select", portfolio_refs=["model-a", "model-b"]), ifMatch='"1"', handoff=handoff)
    correction = " " + contract + " " if name == "upgrade" else "   "
    for step, edit, value in (("bad", None, "bad-contract"), ("move", "edited", "still-invalid"),
                              ("unknown", "unknown", " " + v.UNKNOWN + " "), ("retry", "corrected", correction)):
        if edit:
            emit(edit, **sample(value, "select-all/preceding Backspace/preceding input/preceding"))
        preceding = value.strip() or None
        emit(step + "-request", busy=sample(value, "Enter/preceding submit/preceding", "body", busy=True),
             path=v.PATH, actor="member-a", keyHash=v.digest(uuid4().bytes),
             body=dict(plan_id="model_signal", handoff_id=handoff, preceding_contract_id=preceding))
        if step == "move":
            emit("moved", **sample(value, "focusin/lookup", "lookup", busy=True))
        if step in ("bad", "move"):
            emit(step + "-response", status=422, loc=["body", "preceding_contract_id"])
            if step == "bad":
                emit("invalid", **sample(value, "focusin/preceding", hint=v.FORMAT))
            else:
                emit("protected", **sample(value, focus="lookup", hint=v.FORMAT))
        elif step == "unknown":
            cid = str(uuid4())
            emit("unknown-response", status=404, code="preceding_contract_unavailable",
                 detail="找不到可升級的現有契約。", correlation=cid)
            emit("problem", **sample(value, focus="body", hint=f"操作失敗：preceding_contract_unavailable：找不到可升級的現有契約。（{cid}）"))
        else:
            emit("retry-response", status=201, id=application, state="draft", preceding=preceding,
                 handoff=handoff, plan="model_signal", total=dict(amount="2400.00", currency="TWD"))
    emit("draft", hash="#/applications/" + application, actor="member-a", draft=True, price=True,
         preceding=preceding, viewport=[1440, 900], foreground=True)
    for role, (status, code) in v.ROLES.items():
        emit(role, actor=role, selected=role, path=v.PATH + "/" + application, status=status,
             id=application if status == 200 else None, state="draft" if status == 200 else None,
             code=code, viewport=[1440, 900], foreground=True)
        if name != "desk":
            break
    return data


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.png = synthetic_png()

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        run = str(uuid4())
        self.report = dict(schema="UX4-F10/1", source=TEST_ONLY, stage="closed", run=run,
                           product=v.PRODUCT.copy(), blobs=1192, tool=TOOL, acceptance="pending",
                           visualReviewRequired=True, started=START, ended="2026-12-20T10:10:00.000Z",
                           system="win32", windows="10.0.12345", node="22.23.5", npm="10.9.9",
                           channel="msedge", headless=False, playwright="1.59.1", exits=dict.fromkeys(v.STAGES, 0))
        self.cases = {name: simulated_case(name, i, run) for i, name in enumerate(v.CASES)}
        for name in self.cases:
            for event in (*v.SHOTS, *(v.ROLES if name == "desk" else ["member-a"])):
                (self.folder / f"{name}-{event}.png").write_bytes(self.png)

    def seal(self):
        for name, case in self.cases.items():
            (self.folder / (name + ".json")).write_text(json.dumps(case), "utf-8")
        self.report["files"] = {p.name: v.digest(p.read_bytes()) for p in self.folder.iterdir()
                                if p.name != "receipt.json"}
        raw = json.dumps(self.report).encode()
        (self.folder / "receipt.json").write_bytes(raw)
        return v.digest(raw)

    def reject(self, checksum=None):
        with self.assertRaises(ValueError):
            v.verify_files(self.folder, checksum or self.seal(), TOOL, source=TEST_ONLY)

    def test_test_only_full_chain_never_operational(self):
        checksum = self.seal()
        self.assertIsNone(v.verify_files(self.folder, checksum, TOOL, source=TEST_ONLY))
        with self.assertRaises(ValueError):
            v.verify_files(self.folder, checksum, TOOL)
        self.reject("0" * 64)
        self.report["source"] = "windows-edge"
        with self.assertRaisesRegex(ValueError, "test-only screenshot"):
            v.verify_files(self.folder, self.seal(), TOOL)
        self.report["source"] = TEST_ONLY
        self.report["acceptance"] = "passed"
        self.reject()

    def test_closed_package_and_independent_hash(self):
        checksum = self.seal()
        image = self.folder / "blank-invalid.png"
        image.write_bytes(self.png[:-1])
        self.reject(checksum)
        self.reject()
        image.write_bytes(self.png)
        (self.folder / "desk.json").write_bytes(b"{}")
        self.reject(checksum)
        image.unlink()
        self.reject()
        image.write_bytes(self.png)
        (self.folder / "extra").write_bytes(b"extra")
        self.reject()

    def test_duplicate_fields_and_links(self):
        with self.assertRaises(ValueError):
            v.decode(b'{"state":"skipped","state":"captured"}')
        checksum = self.seal()
        image = self.folder / "desk-member-a.png"
        image.unlink()
        image.hardlink_to(self.folder / "blank-member-a.png")
        self.reject(checksum)

    def test_bad_environment_version_and_exit(self):
        for key, value in (("system", "linux"), ("channel", "chrome"), ("headless", True),
                           ("windows", ""), ("tool", v.PRODUCT["candidate"]), ("stage", "skipped"),
                           ("exits", {}), ("exits", dict(self.report["exits"], desk=False)),
                           ("exits", dict(self.report["exits"], upgrade=1)),
                           ("product", dict(v.PRODUCT, pr=117)), ("product", dict(v.PRODUCT, candidate="a" * 40)),
                           ("product", dict(v.PRODUCT, merge=v.PRODUCT["candidate"]))):
            with self.subTest(key=key, value=value):
                before = self.report[key]
                self.report[key] = value
                self.reject()
                self.report[key] = before
        for key, value in (("edge", ""), ("platform", "Linux"), ("origin", "https://example.invalid"),
                           ("ready", dict(v.READY, provider_mode="configured")), ("run", str(uuid4())),
                           ("events", []), ("state", "skipped"), ("name", "blank")):
            with self.subTest(key=key):
                before = self.cases["upgrade"][key]
                self.cases["upgrade"][key] = value
                self.reject()
                self.cases["upgrade"][key] = before

    def test_resealed_missing_repeated_and_mixed_cases(self):
        desk = self.cases.pop("desk")
        self.reject()
        self.cases["desk"] = desk
        self.cases["desk"]["contract"] = self.cases["blank"]["contract"]
        self.reject()
        for path in self.folder.iterdir():
            path.unlink()
        self.cases.clear()
        self.reject()

    def test_resealed_event_failures(self):
        events = self.cases["desk"]["events"]
        index = {row["event"]: i for i, row in enumerate(events)}
        for name, key, value in (
            ("empty-2", "hash", "#/applications/other"), ("empty-2", "trace", []),
            ("empty-1", "hintRect", dict(visible=True, box=[500, 882, 170, 22])),
            ("bad-request", "ms", 0), ("bad-response", "loc", ["body", "handoff_id"]),
            ("invalid", "focus", "body"), ("invalid", "fieldRect", dict(visible=False, box=[1, 2, 20, 20])),
            ("invalid", "value", ""), ("invalid", "disabled", True), ("invalid", "viewport", [1440, 899]),
            ("invalid", "hint", "[object Object]"), ("invalid", "hintRect", None),
            ("invalid", "described", None), ("edited", "trace", []), ("edited", "hint", v.FORMAT),
            ("moved", "disabled", False), ("protected", "focus", "preceding"),
            ("protected", "trace", [[150, "focusout", "lookup"]]),
            ("unknown-response", "status", 422), ("corrected", "hint", "stale 404"),
            ("retry-request", "body", events[index["bad-request"]]["body"]),
            ("retry-request", "keyHash", events[index["bad-request"]]["keyHash"]),
            ("retry-response", "status", 200), ("draft", "price", False),
            ("sales", "status", 200), ("member-b", "status", 403), ("contract-operator", "actor", "sales"),
        ):
            with self.subTest(name=name, key=key):
                row = events[index[name]]
                previous = row[key]
                row[key] = value
                self.reject()
                row[key] = previous
        a, b = index["moved"], index["move-response"]
        events[a], events[b] = events[b], events[a]
        self.reject()
        events.pop(a)
        self.reject()

    def test_capture_refuses_without_authorization(self):
        target = self.folder / "no-capture"
        result = subprocess.run(["node", v.HERE / "capture.mjs", "--tool-sha", TOOL, "--out", target],
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"Capture unavailable", result.stderr)
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
