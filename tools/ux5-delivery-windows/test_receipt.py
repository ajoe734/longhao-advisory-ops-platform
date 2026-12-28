"""Offline only. These records exercise the verifier, never the product."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import run_delivery as d


class Integrity(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.meta = d.identity("a" * 40, "99", "2", "linux")

    def test_checkout_and_raw_files(self):
        meta = self.meta
        d.write(self.dir / "preflight.json", meta)
        receipt = dict(identity=meta, before=meta, after=meta, acceptance="not_run", jobs={})
        for group in d.GROUPS["linux"]:
            receipt["jobs"][group] = dict(exit=0, command=[group])
            (self.dir / (group + ".log")).write_text(json.dumps(dict(identity=meta, group=group, command=[group])))
        receipt["files"] = d.inventory(self.dir)
        for key, value in [("product", "b" * 40), ("tool", "b" * 40), ("run", "98"), ("attempt", "1"), ("lane", "chrome")]:
            d.write(self.dir / "receipt.json", {**receipt, "after": {**meta, key: value}})
            with self.assertRaisesRegex(ValueError, "checkout/run"):
                d.verify(self.dir, meta)
        d.write(self.dir / "receipt.json", receipt)
        (self.dir / "dom.log").write_text("other")
        with self.assertRaisesRegex(ValueError, "artifact digest"):
            d.verify(self.dir, meta)
        with self.assertRaises(ValueError):
            d.identity(d.PIN, "1", "1", "linux")
        with self.assertRaises(ValueError):
            d.identity("abcd", "1", "1", "linux")

    def test_missing_duplicate_failure_skip_and_empty(self):
        phases = dict(setup="passed", call="passed", teardown="passed")
        rows = [dict(node="test_uc08_" + case.lower().replace("-", "_") + "_sample" + str(i),
                     duration=0.1, phases=phases)
                for case in d.CASES for i in range(2 if case == "A-E02" else 1)]
        rows += [dict(node="test_" + gap + "_sample" + str(i), duration=0.1, phases=phases)
                 for gap in d.GAPS + ["g18"] for i in range(4 if gap == "g18" else 1)]
        self.assertEqual(len(d.matrix(rows)), 25)
        self.assertTrue(all(r["status"] == "passed" for r in d.matrix(rows)))
        for bad in [[], rows[1:], rows + rows[:1], rows[:-1], rows[:3] + rows[4:]]:
            self.assertIn("not_run", [r["status"] for r in d.matrix(bad)])
        for state in ["failed", "skipped"]:
            rows[0]["phases"] = {**phases, "call": state}
            self.assertEqual(d.matrix(rows)[0]["status"], state)
        d.write(self.dir / "M09.json", dict(identity=self.meta, samples=rows + rows[:1], exit=0))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            d.linux_report(self.dir, self.meta)
        with self.assertRaisesRegex(ValueError, "M09"):
            d.linux_report(self.dir, {**self.meta, "attempt": "3"})

    def test_tap_zero_skipped_and_failure(self):
        good = "# tests 3\n# pass 3\n# fail 0\n# skipped 0\n# todo 0\n# cancelled 0\n"
        d.validate_tap(good, 3)
        for text in ["", good * 2, good.replace("3", "0"), good.replace("fail 0", "fail 1"),
                     good.replace("skipped 0", "skipped 1"), good.replace("pass 3", "pass 2")]:
            with self.assertRaises(ValueError):
                d.validate_tap(text)

    def test_observe_original_through_mock_reset(self):
        def example():
            channel = SimpleNamespace(send=Mock(), lookup=Mock())
            channel.send("channel", "message", "original")
            channel.lookup("channel", "original")
            channel.lookup.reset_mock()
            channel.lookup("channel", "original")
            return channel

        row = dict(node="test_g18_sample[unknown]", lines=[], effects=[])
        old = sys.gettrace()
        try:
            sys.settrace(d.observer(row, example.__code__))
            result = example()
        finally:
            sys.settrace(old)
        self.assertEqual(result.send.call_count, 1)
        self.assertEqual(result.lookup.call_count, 1)
        d.check_effects(row)
        row["effects"][1]["key"] = "wrong"
        with self.assertRaises(ValueError):
            d.check_effects(row)

    def test_http_worker_lookups_are_counted(self):
        def test_uc08_b_n01_threaded():
            key_a, key_b, key_c = "a", "b", "c"
            port = SimpleNamespace(send=Mock(), lookup=Mock())
            port.send("ch", "message", key_b)
            for _ in range(5):
                port.lookup("ch", key_b)
            with ThreadPoolExecutor(max_workers=1) as pool:
                for _ in range(2):
                    pool.submit(port.lookup, "ch", key_b).result()
            return port.lookup.call_count

        row = dict(lines=[], effects=[])
        old = sys.gettrace()
        try:
            sys.settrace(d.observer(row, test_uc08_b_n01_threaded.__code__))
            actual = test_uc08_b_n01_threaded()
        finally:
            sys.settrace(old)
        self.assertEqual(actual, 7)
        self.assertEqual([e["op"] for e in row["effects"]], ["send"] + ["lookup"] * actual)
        self.assertEqual(row["keys"]["unknown"], "b")

    def test_recovery_order_and_replay(self):
        events = [dict(key=key, op=op) for key, ops in [
            ("success", ["send"]), ("unknown", ["send"] + ["lookup"] * 7), ("failed", ["send"] * 6)]
            for op in ops]
        requests = [dict(method="POST", version='"4"', path="/row/" + op, key=str(min(i, 4)),
                         status=403 if i < 2 else 202, replay="true" if i == 5 else None)
                    for i, op in enumerate(["reconciliation", "redrive"] + ["reconciliation"] * 2 + ["redrive"] * 2)]
        row = dict(node="test_uc08_b_n01_sample", requests=requests, effects=events,
                   keys=dict(delivered="success", unknown="unknown", failed="failed"))
        d.check_effects(row)
        for item, key, bad in [(requests[0], "status", 202), (requests[-1], "key", "wrong"),
                               (requests[3], "version", None), (events[2], "op", "send")]:
            saved = item[key]
            item[key] = bad
            with self.assertRaises(ValueError):
                d.check_effects(row)
            item[key] = saved

    def test_pinned_markdown_extraction(self):
        source = subprocess.check_output(["git", "show", d.PIN + ":" + d.M09 +
                                          "/ux5-delivery-subflow-behavior.md"],
                                         cwd=d.HERE.parents[2] / "product"
                                         if (d.HERE.parents[2] / "product/.git").exists() else d.HERE)
        probe = source.split(b"```python\n")[1].split(b"```")[0]
        self.assertEqual(hashlib.sha256(probe).hexdigest(), d.PROBE_SHA)
        compile(probe, "test_gaps.py", "exec")
