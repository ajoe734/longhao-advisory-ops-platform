import json
import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import run_kpi as k


def proposal():
    return dict(selection=dict(k.BASE, metric=k.METRIC, group=k.GROUP, record_id="a"),
                module="M10", **k.OBSERVE)


class Receipt(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.binding = k.binding("chrome", "123-1", "a"*40)
        self.rows = [dict(id=name, binding=self.binding, result="not_run", reason="fixture unavailable",
                          assertions=list(checks)) for name, checks in k.PLAN.items()]

    def test_inventory_is_closed_even_on_failure(self):
        k.inventory(self.rows, self.binding)
        for rows in (self.rows[:-1], self.rows + self.rows[:1], self.rows[::-1]):
            with self.assertRaises(ValueError):
                k.inventory(rows, self.binding)
        for field in ("product", "tool", "round", "channel"):
            rows = copy.deepcopy(self.rows)
            rows[0]["binding"] = dict(self.binding, **{field: "b"*40})
            with self.assertRaises(ValueError):
                k.inventory(rows, self.binding)
        self.rows[0]["assertions"].pop()
        with self.assertRaises(ValueError):
            k.inventory(self.rows, self.binding)

    def test_population(self):
        ids = list("abcdef")
        records = [dict(id=i, denominator="1", sources=[
            dict(module="M10", resource=r, id=i, version="S01@1.1" if r=="source_generation" else "offer-2026.11")
            for r in ("source_assignment", "source_generation")]) for i in ids]
        k.population(records, ids)
        for corrupt in [records[:-1], records[:-1]+records[:1], records+records[:1]]:
            with self.assertRaises(ValueError):
                k.population(corrupt, ids)
        records[0]["sources"][0]["module"] = "MOCK"
        with self.assertRaises(ValueError):
            k.population(records, ids)

    def test_originals(self):
        file = self.root / "E01.png"
        file.write_bytes(b"original")
        manifest = k.files(self.root)
        k.originals(self.root, manifest)
        file.write_bytes(b"replacement")
        with self.assertRaises(ValueError):
            k.originals(self.root, manifest)
        file.unlink()
        with self.assertRaises(ValueError):
            k.originals(self.root, manifest)

    def test_pair(self):
        a = dict(binding=self.binding, outcomes={"a": "declined"})
        b = dict(binding=dict(self.binding, channel="msedge"), outcomes={"b": "declined"})
        k.pair(a, b)
        for other in (a, dict(b, outcomes=a["outcomes"]), dict(b, binding=dict(b["binding"], round="123-2"))):
            with self.assertRaises(ValueError):
                k.pair(a, other)

    def test_replay(self):
        original = dict(path="/api/v1/analytics/improvements/submit", actor="sales-supervisor",
                        body=json.dumps(dict(proposal(), expected_version=1, idempotency_key="test-key-01")),
                        match='"1"', key="test-key-01", lost=True, method="POST", status=200,
                        response=dict(state="confirmed", work_id="test-work"))
        trace = dict(http=[original])
        row = dict(text="已確認改善工作 test-work", before={"count":1}, after={"count":1})
        replay = dict(original, lost=False)
        k.write_evidence("recover", row, [replay], trace, list("abcdef"))
        for key in ("body", "key", "match", "actor"):
            with self.assertRaises(ValueError):
                k.write_evidence("recover", row, [dict(replay, **{key:"changed"})], trace, list("abcdef"))
        with self.assertRaises(ValueError):
            k.write_evidence("recover", dict(row, after={"count":2}), [replay], trace, list("abcdef"))

    def test_writes(self):
        import json
        endpoint = "/api/v1/analytics/"
        confirmed = dict(state="confirmed", work_id="work-1")
        first = dict(step="N01-4", path=endpoint+"improvements/submit", method="POST",
                     actor="sales-supervisor", key="first", match='"1"', status=200,
                     response=confirmed, body=json.dumps(dict(expected_version=1, idempotency_key="first",
                                                            **proposal())))
        trace = dict(http=[first])
        before = dict(outbox=["e"])
        row = dict(text="work-1", before=before, after=dict(outbox=["e","new"]))
        for name in ("dispatch", "conflict", "unknown"):
            request = dict(first, step=name, key=name)
            payload = dict(json.loads(first["body"]), idempotency_key=name)
            evidence = row
            if name == "dispatch":
                request.update(path=endpoint+"data-gaps/dispatch", actor="finance-operator")
                payload = dict(expected_version=1, idempotency_key=name, scope="economics", **k.BASE,
                               module="M14", owner_id="test-owner", gap_summary="補同期成本清冊")
            elif name == "conflict":
                request.update(status=409, response=dict(code="CONFLICT"))
                evidence = dict(row, after=before)
            else:
                request.update(match='"2"', lost=True, response=dict(confirmed, work_id="work-2"))
                payload.update(expected_version=2)
            request.update(body=json.dumps(payload))
            k.write_evidence(name, evidence, [request], trace, list("abcdef"))
            for change in (dict(actor="sales"), dict(key=None), dict(match=None), dict(status=500),
                           dict(lost=name!="unknown"), dict(match='"9"')):
                with self.subTest(name=name, change=change), self.assertRaises(ValueError):
                    k.write_evidence(name, evidence, [dict(request, **change)], trace, list("abcdef"))
            with self.assertRaises(ValueError):
                k.write_evidence(name, dict(evidence, after=row["after"] if name=="conflict" else before),
                                 [request], trace, list("abcdef"))
            bad = dict(scope="forecast") if name=="dispatch" else dict(expected_version=2 if name=="conflict" else 1)
            altered = dict(payload, **bad)
            with self.assertRaises(ValueError):
                k.write_evidence(name, evidence, [dict(request, body=json.dumps(altered),
                                  match=f'"{altered["expected_version"]}"')], trace, list("abcdef"))
        del first["match"]
        with self.assertRaisesRegex(ValueError, "If-Match"):
            k.write_evidence("N01-4", row, [first], trace, list("abcdef"))

    def test_quality_only_in_comparison(self):
        result = "可比較 · 基期 0 → 觀察期 1 · 差額 1"
        row = dict(id="N01-5", text="退款完成時間 留存 客訴 貢獻 " + result, comparison=result)
        self.assertEqual(k.missing(row), ["留存", "客訴", "退款", "貢獻"])
        with self.assertRaises(ValueError):
            k.missing(dict(row, comparison=result+" 留存 客訴 退款 貢獻"))

    def test_denied_requires_distinct_retry(self):
        first = dict(method="GET", path="/api/v1/analytics/metrics", actor="sales", status=403,
                     response=dict(code="ANALYTICS_ACCESS_DENIED"), query=dict(period_start="2026-12-10"),
                     correlation="initial")
        retry = dict(first, correlation="retry")
        k.denial([first, retry])
        for rows in ([first], [first, first], [first, dict(retry, status=200)], [first, dict(retry, actor="sales-supervisor")]):
            with self.assertRaises(ValueError):
                k.denial(rows)


class Record(unittest.TestCase):
    def setUp(self):
        import subprocess
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)

        def git(*args):
            return subprocess.check_output(
                ["git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", *args],
                cwd=self.repo).decode().strip()

        self.git = git
        git("init", "-q")
        self.path = self.repo / "tools/ux5-kpi-evidence/README.md"
        self.path.parent.mkdir(parents=True)
        self.a = self.commit("baseline")
        self.rows = [[name, "failed" if i == 0 else "not_run" if i == 1 else "passed"]
                     for i, name in enumerate(k.PLAN)]
        self.entries = [dict(k.binding(channel, "123-1", self.a), receipt=digit*64, rows=self.rows)
                        for channel, digit in (("chrome", "1"), ("msedge", "2"))]

    def commit(self, body, newline="\n"):
        self.path.write_bytes(body.replace("\n", newline).encode())
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def test_readme_followup(self):
        import json
        body = "baseline\n```kpi-record\n" + "\n".join(map(json.dumps, self.entries)) + "\n```\n"
        head = self.commit(body, "\r\n")
        self.assertEqual(k.followup(self.repo, head), self.entries)
        head = self.commit(body + "LF")
        self.assertEqual(k.followup(self.repo, head), self.entries)
        with self.assertRaises(ValueError):
            k.followup(self.repo, self.a)
        (self.repo / "other").write_text("changed")
        self.commit(body)
        (self.repo / "other").unlink()
        head = self.commit(body + "more")
        with self.assertRaises(ValueError):
            k.followup(self.repo, head)

    def test_closed_record(self):
        import json
        left, right = self.entries
        for bad in [dict(right, rows=self.rows[:-1]), dict(right, rows=self.rows + self.rows[:1]),
                    dict(right, rows=[["E01", "skip"], *self.rows[1:]]), left,
                    dict(right, product="c"*40), dict(right, tool="b"*40), dict(right, round="123-2"),
                    dict(right, receipt="abc"), dict(right, extra=1), dict(right, rows={"passed": 16})]:
            with self.assertRaises(ValueError):
                k.parse_record(json.dumps(left) + "\n" + json.dumps(bad))
        lines = "\n".join(map(json.dumps, self.entries))
        for bad in [lines.splitlines()[0], lines + "\n" + lines, lines.replace('{', '{"round":"123-1",', 1)]:
            with self.assertRaises(ValueError):
                k.parse_record(bad)

    def test_original_log_binding(self):
        entry = self.entries[0]
        log = "2026-12-28T22:50:21.6066154Z " + k.record_line(entry)
        k.check_log(log, entry)
        for bad in ["", log + "\n" + log, log.replace("failed", "passed"), log.replace("1"*64, "3"*64)]:
            with self.assertRaises(ValueError):
                k.check_log(bad, entry)
