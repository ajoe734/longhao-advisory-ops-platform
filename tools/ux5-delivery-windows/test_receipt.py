"""Offline only. These records exercise the verifier, never the product."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import run_delivery as d

GREEN = dict(setup="passed", call="passed", teardown="passed")
RED = dict(setup="passed", call="failed", teardown="passed")


def probe_source():
    repo = d.HERE.parents[2] / "product"
    source = subprocess.check_output(["git", "show", d.PIN + ":" + d.M09 + "/ux5-delivery-subflow-behavior.md"],
                                     cwd=repo if (repo / ".git").exists() else d.HERE)
    return source.split(b"```python\n")[1].split(b"```")[0]


def broken(line, message, status=403, kind="AssertionError", raised=None, phase="call"):
    """The recorded shape of one red probe."""
    return dict(phases=RED if phase == "call" else dict(setup="failed", teardown="passed"),
                errors=[dict(phase=phase, type=kind, line=line, raised=raised or f"test_gaps.py:{line}",
                             message=message)],
                requests=[dict(method="GET", path="/api/v1/deliveries", status=status, line=line)])


def linux_round(directory, meta):
    """A complete synthetic Linux round in which every row is green."""
    def row(node, **extra):
        return dict(node=node, phases=GREEN, errors=[], requests=[], effects=[], lines=[1], pg=False,
                    duration=0.1, **extra)

    uc = [row(f"{d.M09}/test_ux5_delivery_subflow_behavior.py::test_uc08_{c.lower().replace('-', '_')}_x{v}")
          for c in d.CASES for v in (["[consent_withdrawn]", "[profile_changed]"] if c == "A-E02" else [""])]
    partial = next(r for r in uc if "_b_n01_" in r["node"])
    partial["keys"] = dict(delivered="a", unknown="b", failed="c")
    partial["effects"] = [dict(op=op, key=key) for key, ops in
                          [("a", ["send"]), ("b", ["send"] + ["lookup"] * 7), ("c", ["send"] * 6)] for op in ops]
    partial["requests"] = [dict(method="POST", path="/row/" + op, key=str(min(i, 4)), version='"4"',
                                status=403 if i < 2 else 202, replay="true" if i == 5 else None)
                           for i, op in enumerate(["reconciliation", "redrive"] + ["reconciliation"] * 2 +
                                                  ["redrive"] * 2)]
    restore = [row(f"probe.py::test_g18_x[{v}]") for v in ["original", "unknown", "wrong_key", "wrong_reference"]]
    for r in restore:
        r["effects"] = [dict(op=op, key="a") for op in ["send"] + ["lookup"] * (1 if "original" in r["node"] else 2)]
    groups = dict(M08=[row(f"{d.M08}/test_a.py::test_{i}") for i in range(240)],
                  M09=uc + [row(f"{d.M09}/test_a.py::test_{i}") for i in range(419 - len(uc))],
                  gaps=[row(f"::test_{g}_x") for g in d.GAPS], restore=restore)
    groups["M08"][0]["pg"] = groups["M09"][-1]["pg"] = True
    d.write(directory / "preflight.json", meta)
    for name, rows in groups.items():
        d.write(directory / (name + ".json"), dict(identity=meta, exit=0, collection=[], samples=rows))
    (directory / "test_gaps.py").write_bytes(probe_source())
    tap = "ok 1 - a\n# tests 59\n# pass 59\n# fail 0\n# skipped 0\n# todo 0\n# cancelled 0\n"
    jobs = {g: dict(exit=0, command=[g]) for g in d.GROUPS["linux"]}
    for group in jobs:
        body = "postgres (PostgreSQL) 16.9\n" if group == "pg16" else tap if group == "dom" else ""
        (directory / (group + ".log")).write_text(
            json.dumps(dict(identity=meta, group=group, command=[group])) + "\n" + body)
    seal(directory, meta, jobs)
    return jobs


def seal(directory, meta, jobs):
    d.write(directory / "receipt.json", dict(identity=meta, before=meta, after=meta, acceptance="not_run", jobs=jobs,
            report=d.linux_report(directory, meta, jobs), files=d.inventory(directory)))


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
        phases = GREEN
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
            rows[0].update(phases={**phases, "call": state}, errors=[dict(phase="call", type="AssertionError")])
            self.assertEqual(d.matrix(rows)[0]["status"], state)
        d.write(self.dir / "M09.json", dict(identity=self.meta, samples=rows + rows[:1], exit=0, collection=[]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            d.linux_report(self.dir, self.meta, {})
        with self.assertRaisesRegex(ValueError, "M09"):
            d.linux_report(self.dir, {**self.meta, "attempt": "3"}, {})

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
        probe = probe_source()
        self.assertEqual(hashlib.sha256(probe).hexdigest(), d.PROBE_SHA)
        compile(probe, "test_gaps.py", "exec")

    def test_only_an_assertion_in_the_test_counts_as_failed(self):
        self.assertEqual(d.outcome(broken(43, "x")), "failed")
        for row in [broken(43, "x", kind="KeyError"), broken(43, "x", phase="setup"), dict(phases=RED),
                    dict(phases=RED, errors=[])]:
            self.assertEqual(d.outcome(row), "error")
        node = "test_g1_x"
        self.assertEqual(d.matrix([dict(broken(43, "x", kind="KeyError"), node=node, duration=1)])[13]["status"], "error")

    def test_exception_position_is_recorded(self):
        def helper():
            raise RuntimeError("boom")

        try:
            helper()
        except RuntimeError as exc:
            frames, tb = [], exc.__traceback__
            while tb:
                frames.append(SimpleNamespace(path=tb.tb_frame.f_code.co_filename, lineno=tb.tb_lineno - 1))
                tb = tb.tb_next
            frames.append(SimpleNamespace(path="/elsewhere/seed.py", lineno=8))
            call = SimpleNamespace(excinfo=SimpleNamespace(typename="RuntimeError", value=exc, traceback=frames))
        d.samples["n"] = dict(errors=[])
        self.addCleanup(d.samples.clear)
        self.addCleanup(d.collection.clear)
        d.pytest_exception_interact(SimpleNamespace(nodeid="n", path=__file__), call, SimpleNamespace(when="call"))
        d.pytest_exception_interact(SimpleNamespace(nodeid="other"), call, SimpleNamespace())
        error, = d.samples["n"]["errors"]
        self.assertEqual((error["phase"], error["type"], error["raised"], error["line"]),
                         ("call", "RuntimeError", "seed.py:9", frames[-2].lineno + 1))
        self.assertEqual(d.collection[0]["phase"], "collect")

    def test_probe_attribution_needs_the_exact_signature(self):
        lines = probe_source().decode().splitlines()
        for name, (line, text, status, category, owner, reason) in d.PROBES.items():
            self.assertTrue(lines[line - 1].strip().startswith("assert "), name)
            good = dict(broken(line, text, status), node="::test_x")
            row = dict(id=name, status="failed", nodes=["::test_x"])
            self.assertEqual(d.probe_item(row, [good])["category"], category)
            self.assertTrue(owner and reason)
            for bad in [broken(line + 1, text, status), broken(line, "other", status), broken(line, text, 500),
                        broken(line, text, status, raised="synthetic_seed.py:9"), broken(line, "", status),
                        dict(broken(line, text, status), requests=[]),
                        broken(line, text, status, kind="KeyError"), broken(line, text, status, phase="setup")]:
                bad["node"] = "::test_x"
                red = d.probe_item(dict(row, status=d.outcome(bad)), [bad])
                self.assertEqual((red["category"], red["result"] == "passed"), (d.UNKNOWN, False))
        self.assertEqual(d.probe_item(dict(id="G1", status="not_run", nodes=[]), [])["category"], d.UNKNOWN)

    def test_ui_attribution_needs_facts_of_the_same_round(self):
        def facts(content=1122, left=0, **change):
            return [dict(name=n, complete=c, errors=[], client=1122, content=1391 if n == "long" else content,
                         left=269 if n == "long" else left, reason=c, query=c, **change)
                    for c in (False, True) for n in d.SAMPLES]

        def tap(name, line, error, kind="TimeoutError"):
            file = "delivery" if name == "delivery" else "delivery-monitor-layout"
            body = f"not ok 1 - {name}\n  ---\n  location: 'C:\\\\{file}.mjs:1:1'\n  error: '{error}'\n"
            if kind == "AssertionError":
                body = (f"# AssertionError [ERR_ASSERTION]: page text\n#     at wait (C:\\{file}.mjs:43:10)\n"
                        f"#     at async <anonymous> (C:\\{file}.mjs:{line}:1) {{\n" + body)
            else:
                body += f"  name: '{kind}'\n  stack: |-\n    T (C:\\{file}.mjs:{line}:16)\n"
            entry, = d.tap_items("x", body + "  ...\n1..1\n")
            return entry

        scroll, find = "page.waitForFunction: Timeout 1ms", "locator.waitFor: Timeout 1ms"
        title = "Edge 1440×900 {} keeps labels readable, scroll local"
        script = tap("delivery", 64, "test failed", "AssertionError")
        short, long = tap(title.format("short"), 124, scroll), tap(title.format("long"), 161, find)
        self.assertEqual([script["result"], script["at"], short["result"], long["at"]],
                         ["failed", "delivery.mjs:64", "error", "delivery-monitor-layout.mjs:161"])
        for entry in [script, short, long]:
            self.assertEqual(d.attribute(entry, facts())["category"], d.MISSING)
            for bad in [[], facts()[:5], facts() + facts()[:1], facts()[:5] + facts()[:1],
                        [dict(f, errors=["closed"]) for f in facts()]]:
                self.assertEqual(d.attribute(entry, bad)["category"], d.UNKNOWN)
        self.assertEqual(d.attribute(short, facts(content=1200))["category"], d.PRODUCT)
        self.assertEqual(d.attribute(short, facts(content=1200, left=40))["category"], d.UNKNOWN)
        inert = [dict(f, reason=False, query=False) for f in facts()]
        for entry in [script, long]:
            self.assertEqual(d.attribute(entry, inert)["category"], d.UNKNOWN)
        for entry in [tap("delivery", 71, "test failed", "AssertionError"), tap(title.format("short"), 120, scroll),
                      tap(title.format("other"), 124, scroll), tap(title.format("long"), 161, find, "TypeError")]:
            self.assertEqual(d.attribute(entry, facts())["category"], d.UNKNOWN)
            self.assertNotEqual(d.attribute(entry, facts())["result"], "passed")

    def test_red_group_without_a_red_row_is_listed(self):
        jobs = dict(gaps=dict(exit=2), M09=dict(exit=None), dom=dict(exit=0))
        rows = d.job_items(self.dir, jobs, [d.item("G18", "failed")])[1:]
        self.assertEqual([(r["id"], r["result"], r["category"]) for r in rows],
                         [("gaps", "error", d.UNKNOWN), ("M09", "not_run", d.TOOL)])
        self.assertEqual(len(d.job_items(self.dir, jobs, [d.item("G1", "failed")])), 2)

    def judge(self, lanes=("linux",)):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = d.judge(lambda lane: self.dir, [{**self.meta, "lane": lane} for lane in lanes])
        return code, out.getvalue(), err.getvalue()

    def test_whole_round_green_red_and_untrusted(self):
        jobs = linux_round(self.dir, self.meta)
        self.assertEqual(self.judge()[0], 0)
        self.assertEqual(self.judge(["linux", "chrome"])[0], 2)

        # Every red row is listed, not only the first group that stops.
        data = d.read(self.dir / "gaps.json")
        data["exit"] = jobs["gaps"]["exit"] = 1
        for i, name in [(0, "G1"), (9, "G8")]:
            line, text, status = d.PROBES[name][:3]
            data["samples"][i].update(broken(line, text, status))
        data["samples"][4].update(broken(9, "boom", kind="KeyError"))
        d.write(self.dir / "gaps.json", data)
        restore = d.read(self.dir / "restore.json")
        restore["samples"][1]["effects"].append(dict(op="send", key="a"))
        d.write(self.dir / "restore.json", restore)
        seal(self.dir, self.meta, jobs)
        code, out, err = self.judge()
        self.assertEqual(code, 1)
        for text in ["| G1 | failed | test_gaps.py:43 (test line 43, call) |", d.PRODUCT, d.MISSING,
                     "| G4B | error |", d.UNKNOWN]:
            self.assertIn(text, out)
        for text in ["gaps: exit 1", "G8: failed", "G4B: error", "restore order"]:
            self.assertIn(text, err)

        # A receipt may not hide or relabel a red row, and a stopped collector is never trusted.
        receipt = d.read(self.dir / "receipt.json")
        at = next(i for i, row in enumerate(receipt["report"]["items"]) if row["id"] == "G1")
        for change in [lambda r: r["report"]["items"].pop(at), lambda r: r["report"]["items"][at].update(result="passed"),
                       lambda r: r["report"]["items"][at].update(category=d.TOOL), lambda r: r.update(error="stopped")]:
            copy = json.loads(json.dumps(receipt))
            change(copy)
            d.write(self.dir / "receipt.json", copy)
            self.assertEqual(self.judge()[0], 2)

    def test_missing_group_and_early_stop(self):
        jobs = linux_round(self.dir, self.meta)
        for name in ["M08.json", "M08.log"]:
            (self.dir / name).unlink()
        del jobs["M08"]
        seal(self.dir, self.meta, jobs)
        code, _, err = self.judge()
        self.assertEqual(code, 1)
        self.assertIn("M08: not run", err)

    def test_collector_failure_still_writes_a_receipt(self):
        d.write(self.dir / "preflight.json", self.meta)
        with patch.object(d, "checkout", return_value=self.meta), \
                patch.object(d, "run_groups", side_effect=RuntimeError("stopped")), self.assertRaises(RuntimeError):
            d.collect(self.dir, self.meta)
        receipt = d.read(self.dir / "receipt.json")
        self.assertIn("stopped", receipt["error"])
        self.assertIn("preflight.json", receipt["files"])
        self.assertEqual(self.judge()[0], 2)


def windows_round(directory, meta):
    """The recorded shape of a red browser lane. The pictures are checked by test_delivery.mjs."""
    red = "not ok 1 - {}\n  ---\n  error: 'x'\n  name: 'TimeoutError'\n  ...\n"
    rows = [dict(name=("S08.1-" if i < 4 else "S08.2-") + s, status="passed") for i, s in enumerate(d.SCREENS)]
    samples = [dict(name=n, complete=c, errors=[], client=1122, content=1391, left=269, reason=c, query=c)
               for c in (False, True) for n in d.SAMPLES]
    d.write(directory / "browser.json", dict(identity=meta, rows=rows, samples=samples))
    jobs = {g: dict(exit=int(g != "browser"), command=[g]) for g in d.GROUPS[meta["lane"]]}
    for group, count in [("delivery", 1), ("layout", 3)]:
        if group in jobs:
            (directory / (group + ".log")).write_text("{}\n" + "".join(red.format(i) for i in range(count)) +
                f"# tests {count}\n# pass 0\n# fail {count}\n# cancelled 0\n# skipped 0\n# todo 0\n", encoding="utf8")
    d.write(directory / "receipt.json", dict(identity=meta, jobs=jobs, report=d.windows_report(directory, meta, jobs)))


class ReadmeOnly(unittest.TestCase):
    """The follow-up commit may skip only on an intact record of its own ancestor."""

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.base = self.commit({d.README: "# first\n", "tools/ux5-delivery-windows/run_delivery.py": "1\n"})
        self.blocks = self.records(self.base)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@t.invalid",
                                        "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args],
                                       text=True, stderr=subprocess.DEVNULL).strip()

    def commit(self, files):
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf8")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "x")
        return self.git("rev-parse", "HEAD")

    def records(self, tool, run="99", attempt="1"):
        blocks = {}
        for lane in d.LANES:
            directory = self.root / f"{tool[:7]}-{run}-{attempt}-{lane}"
            directory.mkdir()
            meta = d.identity(tool, run, attempt, lane)
            if lane != "linux":
                windows_round(directory, meta)
                with patch.object(d, "verify", return_value=([], ["delivery: exit 1"])):
                    blocks[lane] = d.record(directory, meta)
                continue
            jobs = linux_round(directory, meta)
            data = d.read(directory / "gaps.json")
            data["exit"] = jobs["gaps"]["exit"] = 1
            for index, name in [(0, "G1"), (9, "G8")]:
                data["samples"][index].update(broken(*d.PROBES[name][:3]))
            d.write(directory / "gaps.json", data)
            seal(directory, meta, jobs)
            blocks[lane] = d.record(directory, meta)
            self.linux = directory, meta, jobs
        return blocks

    def decide(self, text, event="pull_request", **files):
        head = self.commit({d.README: text, **files})
        return d.skip_decision(self.repo, head, event)

    def readme(self, **change):
        return "# B\n\n" + "\n\n".join({**self.blocks, **change}.values()) + "\n"

    def edit(self, lane, *changes, resign=True):
        """Edit one record. Resigned edits repair the digest, so only the content rules can object."""
        block = self.blocks[lane]
        for old, new in changes:
            self.assertIn(old, block)
            block = block.replace(old, new)
        if resign:
            old = block.split()[3]
            block = block.replace(old, d.record_digest(lane, d.read_tables(lane, block)))
        return self.readme(**{lane: block})

    def test_skip_keeps_every_red_row_visible(self):
        decision = self.decide(self.readme())
        self.assertTrue(decision["skip"], decision["reason"])
        summary = d.skip_summary(decision)
        for text in ["略過不算通過", self.base, "`99`／`1`", "`G1` failed", "`G8` failed", "layout:0", "collect 退出碼 `1`",
                     *(r["receipt"] for r in decision["record"]["lanes"].values())]:
            self.assertIn(text, summary)

    def test_other_changes_and_events_collect_again(self):
        good = self.readme()
        self.assertTrue(self.decide(good)["skip"])
        for event in ["workflow_dispatch", "push", ""]:
            self.assertIn("always collects", self.decide(good, event)["reason"])
        for name in ["tools/ux5-delivery-windows/run_delivery.py", ".github/workflows/ux5-delivery-windows.yml", "other.md"]:
            self.git("reset", "-q", "--hard", self.base)
            decision = self.decide(good, **{name: "2\n"})
            self.assertFalse(decision["skip"])
            self.assertIn(name, decision["reason"])

    def test_history_must_be_complete_and_contain_the_recorded_commit(self):
        head = self.commit({d.README: self.readme()})
        self.assertFalse(d.skip_decision(self.repo, self.base, "pull_request")["skip"])
        self.assertFalse(d.skip_decision(self.repo, "HEAD", "pull_request")["skip"])
        shallow = self.root / "shallow"
        subprocess.check_call(["git", "clone", "-q", "--depth", "1", self.repo.as_uri(), shallow], stderr=subprocess.DEVNULL)
        self.assertIn("shallow", d.skip_decision(shallow, head, "pull_request")["reason"])
        # Same files as the recorded commit, on a branch that does not contain it.
        self.git("checkout", "-q", "--orphan", "other", self.base)
        self.assertIn("not an ancestor", self.decide(self.readme())["reason"])
        self.blocks = self.records("c" * 40)
        self.assertIn("cat-file", self.decide(self.readme())["reason"])

    def test_missing_mixed_or_untrusted_records(self):
        other = self.records(self.base, run="98")
        linux, chrome, edge = (self.blocks[lane] for lane in d.LANES)
        for text in ["", "# B\n", linux + "\n" + chrome, self.readme() + linux, self.readme(chrome=linux),
                     self.readme(chrome=other["chrome"]), self.readme(chrome=chrome.replace("-->", "", 1))]:
            decision = self.decide(text)
            self.assertFalse(decision["skip"])
        directory, meta, jobs = self.linux
        with patch.object(d, "verify", side_effect=ValueError("artifact digest")):
            block = d.record(directory, meta)
        self.assertIn("UNTRUSTED ValueError: artifact digest", block)
        self.assertIn("not trusted", self.decide(self.readme(linux=block))["reason"])

    def test_edited_records_are_refused(self):
        g8 = "| `G8` | failed |"
        for old, new in [(g8, "| `G8` | passed |"), ("| run | `99` |", "| run | `100` |"), (self.base, "d" * 40),
                         ("test_gaps.py:202", "test_gaps.py:203"), ("| 1122 | 269 |", "| 1391 | 0 |")]:
            lane = "chrome" if "1122" in old else "linux"
            self.assertIn("record digest", self.decide(self.edit(lane, (old, new), resign=False))["reason"], old)
        gaps = "| `gaps` | 1 | 11 | 11 | 9 | 2 | 0 | 0 | 0 |"
        for lane, changes, reason in [
                ("linux", [(g8, "| `G8` | passed |")], "hides a red row"),
                ("linux", [(g8, "| `G8` | passed |"), ("| `G1` | failed |", "| `G1` | passed |")], "no red row"),
                ("linux", [(gaps, gaps.replace("| 1 |", "| 0 |"))], "exited 0"),
                ("linux", [(gaps, gaps.replace("| 9 | 2 |", "| 11 | 0 |"))], "hides a red count"),
                ("linux", [(gaps, gaps.replace("| 9 | 2 |", "| 9 | 1 |"))], "counts"),
                ("linux", [("| collect 退出碼 | `1` |", "| collect 退出碼 | `0` |")], "exit code disagrees"),
                ("linux", [("| collect 退出碼 | `1` |", "| collect 退出碼 | `2` |")], "not trusted"),
                ("linux", [("| `G5` | passed | - | - | - |\n", "")], "missing items"),
                ("linux", [("| `G5` | passed |", "| `G5` | skipped-ok |")], "item rows"),
                ("linux", [("| attempt | `1` |\n", "")], "fields"),
                ("linux", [(d.PIN, "d" * 40)], "product SHA"),
                ("linux", [("| run | `99` |", "| run | `100` |")], "different runs"),
                ("chrome", [("| `browser:S08.1-" + d.SCREENS[0], "| `browser:S08.1-其他")], "missing states"),
                ("msedge", [("| `layout` | 1 |", "| `layout` | not_run |"), ("| `layout:0` | error |", "| `layout:0` | passed |")],
                 "hides a red row")]:
            decision = self.decide(self.edit(lane, *changes))
            self.assertFalse(decision["skip"], changes)
            self.assertIn(reason, decision["reason"], changes)

    def test_record_shows_counts_and_measurements(self):
        linux, chrome, edge = (self.blocks[lane] for lane in d.LANES)
        for text in ["| `M08` | 0 | 240 | 240 | 240 | 0 | 0 | 0 | 0 |", "| `M08:pg` | 0 | 1 | 1 | 1 | 0 | 0 | 0 | 0 |",
                     "| `dom` | 0 | 59 | 59 | 59 | 0 | 0 | 0 | 0 |", "| `pg16` | 0 | - |", "| collect 退出碼 | `1` |",
                     "| `G1` | failed | test_gaps.py:43 (test line 43, call) | " + d.MISSING + " | UX5-RESEARCH |"]:
            self.assertIn(text, linux)
        for text in ["| `layout` | 1 | 3 | 3 | 0 | 0 | 3 | 0 | 0 |", "| `browser` | 0 | 8 | 8 | 8 | 0 | 0 | 0 | 0 |",
                     "| `long` | 補齊 | 1391 | 1122 | 269 | 有 | 有 |"]:
            self.assertIn(text, edge)
        self.assertIn(hashlib.sha256((self.linux[0] / "receipt.json").read_bytes()).hexdigest(), linux)
        self.assertNotIn("layout", chrome)

    def test_check_skip_command(self):
        decision = self.decide(self.readme())
        for skip in [True, False]:
            files = {k: self.root / f"{k}-{skip}" for k in ["GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"]}
            env = {**{k: str(v) for k, v in files.items()}, "TOOL_SHA": decision["head"], "GITHUB_EVENT_NAME": "pull_request"}
            with patch.dict(d.os.environ, env), contextlib.redirect_stdout(io.StringIO()), \
                    patch.object(d, "skip_decision", return_value=decision if skip else dict(skip=False, reason="x")):
                self.assertEqual(d.main("check-skip"), 0)
            self.assertEqual(files["GITHUB_OUTPUT"].read_text(), f"skip={str(skip).lower()}\n")
            self.assertEqual(files["GITHUB_STEP_SUMMARY"].exists(), skip)

    def test_collect_prints_the_record_and_keeps_the_exit_code(self):
        directory, meta, jobs = self.linux
        work = self.root / "work"
        work.mkdir()
        directory.rename(work / "evidence")
        summary = self.root / "summary"
        env = dict(TOOL_SHA=meta["tool"], GITHUB_RUN_ID="99", GITHUB_RUN_ATTEMPT="1", LANE="linux",
                   GITHUB_STEP_SUMMARY=str(summary))
        def stop(folder, _):
            d.write(folder / "receipt.json", {**d.read(folder / "receipt.json"), "error": "stopped"})
            raise RuntimeError("stopped")

        out = io.StringIO()
        for effect, expected in [(None, 1), (stop, 2)]:
            with patch.dict(d.os.environ, env), patch.object(d, "collect", side_effect=effect), \
                    patch.object(d.Path, "resolve", lambda path: work / "evidence" if str(path) == "evidence" else path), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(d.main("collect"), expected)
        self.assertIn(self.blocks["linux"], out.getvalue())
        self.assertIn("UNTRUSTED ValueError: collector stopped: stopped", out.getvalue())
        self.assertIn("````markdown\n" + self.blocks["linux"], summary.read_text(encoding="utf8"))
