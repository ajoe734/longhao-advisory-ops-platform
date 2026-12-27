import asyncio
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

import run_audit as audit


def image(width):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, 900, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes((width*3 + 1)*900))) + chunk(b"IEND", b""))


class FixtureLoop(unittest.TestCase):
    def test_windows_loop_scoped_to_fixture(self):
        class Config:
            def get_loop_factory(self):
                return asyncio.new_event_loop

        config = Config()
        with audit.fixture_loop(Config, "linux"):
            self.assertIs(config.get_loop_factory(), asyncio.new_event_loop)
        with self.assertRaisesRegex(RuntimeError, "shutdown"):
            with audit.fixture_loop(Config, "win32"):
                self.assertIs(config.get_loop_factory(), asyncio.SelectorEventLoop)
                raise RuntimeError("shutdown")
        self.assertIs(config.get_loop_factory(), asyncio.new_event_loop)


class Receipt(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.tool = "a"*40
        self.binding = dict(product=audit.PRODUCT, tool=self.tool, channel="chrome", run_id="123-1",
                            tenant_id=audit.TENANT)
        self.origin = "http://127.0.0.1:12345"
        scope = dict(period_start="2026-01-01", period_end="2026-01-02", scopes=[{"aggregate_type": "example"}])
        self.world = dict(binding=self.binding.copy(), scope=scope, plans={}, originals=[
            dict(id=k, outcome=v) for k, v in zip(["one", "two", "three"], ["success", "failed", "denied"])])
        self.checks = []
        for width in audit.WIDTHS:
            shots = []
            data = image(width)
            for i, text in enumerate(["S20.1：計畫待核定"] + audit.manifest()[audit.PILOT] + ["S20.1：樣本已鎖"]):
                file = f"{audit.PILOT}-{width}-{i}.png"
                (self.folder / file).write_bytes(data)
                shots.append(dict(visible=True, viewport=[width, 900], actual=text, expected=text, file=file,
                                  sha256=hashlib.sha256(data).hexdigest(), box=dict(x=20, y=20, width=400, height=30)))
            title = f"合成抽樣 123-1 {width}"
            plan_id = str(width)
            self.world["plans"][plan_id] = dict(title=title, tenant_id=audit.TENANT, lead_id=audit.LEAD,
                reviewer_id=audit.REVIEWER, approval=dict(actor_id=audit.REVIEWER),
                version=7, state="evidence_ready", sample_lock=dict(lock_version=7),
                population_gaps=[dict(id="first", missing_outcomes=["failed"])],
                samples=[dict(id="s"+r["id"], source=r) for r in self.world["originals"]],
                evidence_pack=dict(sample_ids=["sone","stwo","sthree"]))
            lead = "internal-auditor"
            steps = [dict(action="create", status=201, actor=lead, expected_version=0, version=1),
                     dict(action="approve", status=200, actor="audit-reviewer", expected_version=1, version=2),
                     dict(action="initial", status=200, actor=lead, ids=["one"]),
                     dict(action="reject", status=409, actor=lead, expected_version=2, source_id="one",
                          message=audit.GAP, code="AUDIT_POPULATION_OUTCOME_GAP"),
                     dict(action="unchanged", status=200, actor=lead, version=2, samples=[], evidence_pack=None),
                     dict(action="record-gap", status=201, actor=lead, expected_version=2, version=3,
                          gap_id="first", missing=["failed"]),
                     dict(action="basis", status=200, actor=lead, version=3, gap_id="first")]
            body = dict(**scope, title=title, kind="annual", reviewer_id=audit.REVIEWER, legal_entity="L",
                        sampling_method="S", resources="R", schedule="T", exclusion_reason="N")
            api = self.origin + "/api/v1/audit/plans"
            base = api + "/" + plan_id
            writes = [dict(key="k1", url=api, body=json.dumps(body), status=201),
                      dict(key="k2", url=base+"/approval", body='{"note":"合成核定"}', status=200, match='"1"'),
                      dict(key="k3", url=base+"/samples", body=json.dumps(dict(source_event_id="one",
                           collection_minutes=10, selection_reason="合成選樣")), status=409, match='"2"'),
                      dict(key="k4", url=base+"/population-gaps", body='{"note":"請補足失敗及拒絕事件"}',
                           status=201, match='"2"')]
            ids = ["one", "two", "three"]
            steps.append(dict(action="supplement", status=200, actor=lead, ids=ids))
            for i, source in enumerate(ids):
                steps.append(dict(action="sample", status=201, actor=lead, sample_id="s"+source,
                                  expected_version=i+3, version=i+4))
                writes.append(dict(key="s"+source, url=base+"/samples", status=201, match=f'"{i+3}"',
                                   body=json.dumps(dict(source_event_id=source))))
            steps.extend([dict(action="recovered-lock", actor=lead, status=200, version=7, expected_version=6),
                          dict(action="retained", actor=lead, status=200, version=7, gap_id="first")])
            writes.append(dict(key="lock", url=base+"/evidence-pack", status=200, match='"6"',
                               body=json.dumps(dict(note="合成缺口已補足"))))
            for write in writes:
                write["method"] = "POST"
            self.checks.append(dict(width=width, plan_id=plan_id, height=900, id=audit.PILOT, brand="Google Chrome",
                                    version="123.0", locale="zh-TW", timezone="Asia/Taipei", shots=shots,
                                    steps=steps, writes=writes, result="passed"))

    def verify(self):
        world = json.dumps(self.world).encode()
        (self.folder / "audit-world.json").write_bytes(world)
        data = json.dumps(dict(binding=self.binding, checks=self.checks, origin=self.origin, platform="linux",
                               headed=False, os_version="6", world_sha256=hashlib.sha256(world).hexdigest())).encode()
        (self.folder / "receipt.json").write_bytes(data)
        trace, world, brand = audit.read_bound(self.folder, "chrome", "123-1", self.tool,
                                                hashlib.sha256(data).hexdigest())
        for check in trace["checks"]:
            audit.verify_check(self.folder, trace, world, brand, check)

    def test_manifest_table(self):
        doc = (audit.HERE / "README.md").read_text(encoding="utf8")
        self.assertEqual(list(audit.parse_manifest(doc + "\n|S20.3 備註|結果|\n")), audit.ROWS)
        line = next(line for line in doc.splitlines() if line.startswith("|UC-20-A-N01|"))
        for replacement in ["", line + "\n" + line]:
            with self.assertRaises(ValueError):
                audit.parse_manifest(doc.replace(line, replacement))

    def test_positive(self):
        self.verify()

    def test_invalid(self):
        check = self.checks[0]
        for row, key, bad in [(self.binding, "tool", "b"*40), (self.binding, "product", self.tool),
                              (self.binding, "run_id", "123-2"), (check, "steps", check["steps"][:-1]),
                              (check, "shots", []), (check["shots"][0], "actual", "other"),
                              (check["shots"][0], "sha256", "0"*64), (check["shots"][0]["box"], "y", 899),
                              (check["writes"][2], "match", '"3"'), (check["writes"][2], "status", 200)]:
            with self.subTest(key=key):
                old, row[key] = row[key], bad
                with self.assertRaises(ValueError):
                    self.verify()
                row[key] = old

    def test_matrix(self):
        checks = []
        targets = audit.manifest()
        for width in audit.WIDTHS:
            for i, phase in enumerate(audit.PHASES):
                texts = {text for row, phases in zip(audit.ROWS, audit.SOURCES) if phases == [i]
                         for text in targets[row]}
                texts.update([["S20.1：計畫待核定"], [], ["S20.3：待改善／待複查","S20.3：逾期／退回"],
                              ["S20.3：已結案後再發","再發關聯前次缺失"]][i])
                checks.append(dict(width=width, id=phase, result="passed",
                                   shots=[dict(expected=t, file=f"{phase}-{width}-{t}") for t in texts]))
        rows = audit.results(checks)
        trace = dict(rows=rows, checks=checks)
        audit.coverage(trace)
        # A recurrence must be captured on the closed plan, never the returned one.
        normal, field = checks[-1], checks[-2]
        recurrence = next(s for s in normal["shots"] if s["expected"] == "S20.3：已結案後再發")
        normal["shots"].remove(recurrence)
        field["shots"].append(recurrence)
        with self.assertRaises(ValueError):
            audit.coverage(dict(checks=checks, rows=audit.results(checks)))
        normal["shots"].append(field["shots"].pop())
        trace["rows"] = rows = audit.results(checks)
        for invalid in [rows[:-1], rows+[rows[0]], rows[:-1]+[rows[0]], [dict(rows[0], result="not_run")]+rows[1:]]:
            with self.assertRaises(ValueError):
                audit.coverage(dict(trace, rows=invalid))
        checks[-1].update(result="failed", active="UC-20-B-N01", stage="original")
        outcome = {row["id"]:row for row in audit.results(checks)}
        self.assertEqual(outcome["UC-20-A-N01"]["result"], "passed")
        self.assertEqual(outcome["UC-20-B-N01"]["result"], "failed")
        self.assertEqual(outcome["UC-20-C-N01"]["result"], "not_run")
        self.assertIn("original", outcome["UC-20-C-N01"]["reason"])
        checks[-1]["result"] = "passed"
        checks[-1]["shots"].pop()
        with self.assertRaises(ValueError):
            audit.coverage(dict(trace, rows=audit.results(checks)))

    def test_return_readback_actor(self):
        for action, actor, other in [("returned", "audit-reviewer", "internal-auditor"),
                                     ("reload", "internal-auditor", "audit-reviewer")]:
            step = dict(action=action, actor=actor, status=200)
            audit.verify_read(step, action)
            with self.assertRaises(ValueError):
                audit.verify_read(dict(step, actor=other), action)

    def test_replay(self):
        request = dict(url="http://127.0.0.1:12345/workpapers", body='{"title":"合成"}', key="original", match='"4"')
        lost = dict(request, failure="net::ERR_FAILED", upstream_status=201)
        retry = dict(request, status=201)
        audit.verify_replay(lost, retry)
        for key in request:
            with self.assertRaises(ValueError):
                audit.verify_replay(lost, dict(retry, **{key:"changed"}))

    def test_missing_shot(self):
        self.checks[0]["shots"].pop()
        with self.assertRaises(ValueError):
            self.verify()


    def test_cross_run_and_command_mutations(self):
        check = self.checks[1]
        for row, key, bad in [(check, "plan_id", "unrelated"), (check, "version", ""),
                              (self.world["binding"], "run_id", "other"),
                              (self.world["plans"]["1440"], "samples", []),
                              (check["writes"][1], "body", '{"note":"unrelated"}'),
                              (check["writes"][2], "url", self.origin + "/wrong"),
                              (check["steps"][-1], "gap_id", "lost"), (check["steps"][5], "missing", []), (check["steps"][6], "gap_id", "different"),
                              (check["steps"][3], "code", "AUDIT_POPULATION_INSUFFICIENT"),
                              (check["steps"][1], "actor", "internal-auditor")]:
            with self.subTest(key=key):
                old, row[key] = row[key], bad
                with self.assertRaises(ValueError):
                    self.verify()
                row[key] = old

    def test_wrong_width(self):
        with self.assertRaises(ValueError):
            audit.png(image(1440), 1280)
