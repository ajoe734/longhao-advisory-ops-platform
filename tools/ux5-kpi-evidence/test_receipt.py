import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import run_kpi as k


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
                        body='{"expected_version":1,"idempotency_key":"test-key-01"}',
                        match='"1"', key="test-key-01", lost=True, method="POST", status=200,
                        response=dict(state="confirmed", work_id="test-work"))
        trace = dict(http=[original])
        row = dict(text="已確認改善工作 test-work", before={"count":1}, after={"count":1})
        replay = dict(original, lost=False)
        k.write_evidence("recover", row, [replay], trace)
        for key in ("body", "key", "match", "actor"):
            with self.assertRaises(ValueError):
                k.write_evidence("recover", row, [dict(replay, **{key:"changed"})], trace)
        with self.assertRaises(ValueError):
            k.write_evidence("recover", dict(row, after={"count":2}), [replay], trace)

    def test_denied_requires_distinct_retry(self):
        first = dict(method="GET", path="/api/v1/analytics/metrics", actor="sales", status=403,
                     response=dict(code="ANALYTICS_ACCESS_DENIED"), query=dict(period_start="2026-12-10"),
                     correlation="initial")
        retry = dict(first, correlation="retry")
        k.denial([first, retry])
        for rows in ([first], [first, first], [first, dict(retry, status=200)], [first, dict(retry, actor="sales-supervisor")]):
            with self.assertRaises(ValueError):
                k.denial(rows)
