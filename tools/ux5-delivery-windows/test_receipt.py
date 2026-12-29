"""Offline only. These records exercise the verifier, never the product."""
import ast
import contextlib
import copy
import functools
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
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


PINNED = dict(d.FIXED)


@functools.cache
def pinned(name):
    """A file of the pinned product, from the git objects."""
    repo = d.HERE.parents[2] / "product"
    path = d.COPIED.get(name, d.M09 + "/ux5-delivery-subflow-behavior.md")
    source = subprocess.check_output(["git", "show", f"{d.PIN}:{path}"], cwd=repo if (repo / ".git").exists() else d.HERE)
    return source if name in d.COPIED else source.split(b"```python\n")[1].split(b"```")[0]


@functools.cache
def functions(name):
    return {n.name: n for n in ast.parse(pinned(name)).body if isinstance(n, ast.FunctionDef)}


def uid(n):
    return f"00000000-0000-4000-8000-{n:012d}"


def exchanges(case):
    """The requests and effects that STEPS describes, as the observer records them."""
    text = d.STEPS[case]
    requests, effects, seq = [], [], 0

    def add(target, **entry):
        nonlocal seq
        target.append(dict(entry, seq=seq))
        seq += 1
    # Seeding introduces every record first, so each keeps the number it has in STEPS.
    for n in range(1, max(map(int, re.findall(r":(\d+)", text)), default=1) + 1):
        add(requests, actor="cms-operator", method="GET", path="/api/v1/seed/" + uid(n), query={}, status=200,
            key=None, version=None, replay=None, response={}, line=1)
    for line in text.strip().splitlines():
        at, *rest = line.split(None, 1)
        if re.match(r"(send|lookup)\*", rest[0]):
            for op, count in re.findall(r"(\w+)\*(\d+)", rest[0]):
                for _ in range(int(count)):
                    add(effects, op=op, key="a", line=int(at), thread="test")
            continue
        actor, method, path, status, result, items = re.fullmatch(
            r"(\S+) (\S+) (\S+) (\d+)(?: ([\w-]+))?(?: \[(.*)\])?", rest[0]).groups()
        path, _, query = re.sub(r":(\d+)", lambda m: uid(int(m[1])), path).partition("?")
        query = dict(q.split("=") for q in query.split("&")) if query else {}
        response = {"code" if int(status) >= 400 else "state": result} if result else {}
        if items is not None:
            response["items"] = [dict({"publication_id": query.get("publication_id")}, state=i) for i in items.split()]
        add(requests, actor=None if actor == "-" else actor, method=method, path="/api/v1" + path, query=query,
            status=int(status), key="k", version=None, replay=None, response=response, line=int(at))
    if case == "B-N01":
        recovery(requests, effects)
    return dict(requests=requests, effects=effects)


FACTS = dict(delivered="a", unknown="b", failed="c", original=uid(21), version=6, job=uid(22), job_version=1)


def recovery(requests, effects):
    """The keys, versions and originals that STEPS cannot tell."""
    for e, key in zip(effects, "bbbbb" + "a" + "b" + "ccccc" + "bbc"):
        e["key"] = key
    # Sends and lookups of one line are recorded in the order they happen.
    turns = [("send", k) for k in "abc"] + [t for _ in range(4) for t in (("lookup", "b"), ("send", "c"))] + [("lookup", "b")]
    for e, (op, key) in zip(effects, turns):
        e.update(op=op, key=key)
    for r, (version, middle) in zip([r for r in requests if r["path"].endswith("/deliveries") and r["status"] == 200],
                                    [(5, "unknown"), (6, "unknown"), (8, "accepted")]):
        r["response"]["items"] = [dict(id=uid(20), version=5, state="accepted" if version == 5 else "delivered"),
                                  dict(id=uid(21), version=version, state=middle),
                                  dict(id=uid(23), version=9 if version < 8 else 11, state="failed" if version < 8 else "accepted")]
    lookups = [r for r in requests if r["path"].endswith("/reconciliation")]
    for r, key, version, reply in zip(lookups, ("denied", "first", "second"), (6, 6, 7), (None, 7, 8)):
        r.update(key=key, version=f'"{version}"')
        if reply:
            r["replay"] = "false"
            r["response"].update(id=uid(21), version=reply)
    for r, key, replay in zip([r for r in requests if r["path"].endswith("/redrive")], ("refused", "redrive", "redrive"),
                              (None, "false", "true")):
        r.update(key=key, version='"1"', replay=replay)


def case_row(source, name, meta, variant="", prefix="::"):
    """A finished case of the pinned tests."""
    node = f"{prefix}{name}{variant}"
    case, body = d.case_of(node), functions(source)[name]
    row = dict(node=node, identity=meta, phases=GREEN, errors=[], pg=False, duration=0.1,
               lines=list(range(body.lineno, body.end_lineno + 1)))
    if case.startswith("g18"):
        return dict(row, requests=[], effects=[dict(op=op, key="a", line=1, seq=i, thread="test") for i, op in
                                               enumerate(["send"] + ["lookup"] * (1 if "original" in case else 2))])
    return dict(row, **exchanges(case), **({"facts": dict(FACTS)} if case == "B-N01" else {}))


def uc_rows(meta):
    prefix = d.COPIED["test_uc08.py"] + "::"
    return [case_row("test_uc08.py", n, meta, v, prefix) for n in functions("test_uc08.py") if n.startswith("test_uc08_")
            for v in (["[consent_withdrawn]", "[profile_changed]"] if "_a_e02_" in n else [""])]


def gap_rows(meta):
    return [case_row("test_gaps.py", n, meta) for n in functions("test_gaps.py") if n.startswith("test_g")]


def restore_rows(meta):
    name, = (n for n in functions("test_g18.py") if n.startswith("test_g18_"))
    return [case_row("test_g18.py", name, meta, f"[{v}]", d.COPIED["test_g18.py"] + "::")
            for v in ["original", "unknown", "wrong_key", "wrong_reference"]]


def broken(line, message, status=403, kind="AssertionError", raised=None, phase="call", own=True):
    """The recorded shape of one red probe. The exchanges stay those of the row."""
    return dict(phases=RED if phase == "call" else dict(setup="failed", teardown="passed"),
                errors=[dict(phase=phase, type=kind, line=line, raised=raised or f"test_gaps.py:{line}",
                             message=message, own=own)])


def tap(names, red=()):
    """A whole TAP stream as node prints it."""
    rows = [f"{'not ' if n in red else ''}ok {i} - {n}\n" + ("  ---\n  error: 'x'\n  name: 'TimeoutError'\n  ...\n" if n in red else "")
            for i, n in enumerate(names, 1)]
    return "".join(rows) + (f"1..{len(names)}\n# tests {len(names)}\n# pass {len(names) - len(red)}\n# fail {len(red)}\n"
                            "# cancelled 0\n# skipped 0\n# todo 0\n")


DOM = [f"dom case {i}" for i in range(59)]
TAPS = dict(delivery=[r"tests\\delivery.mjs"],
            layout=[f"Edge 1440×900 {n} keeps labels readable, scroll local and restores row focus" for n in d.SAMPLES[:3]])
OTHER = {name: [f"{module}/test_a.py::test_{i}" for i in range(count)]
         for name, module, count in [("M08", d.M08, 240), ("M09", d.M09, 419 - 14)]}
PG = dict(M08=55, M09=162)
# The names of the other M08, M09 and DOM cases are not in this repository's tools. The
# rounds below use made-up names of the same number, so their digests replace the pinned ones.
UC = [r["node"] for r in uc_rows({})]
for group, nodes in [("M08", OTHER["M08"]), ("M08:pg", OTHER["M08"][:55]), ("M09", UC + OTHER["M09"]),
                     ("M09:pg", OTHER["M09"][:162]), ("dom", DOM)]:
    d.FIXED[group] = (len(nodes), d.digest_of(nodes))


def linux_round(directory, meta):
    """A complete synthetic Linux round in which every row is green."""
    def plain(name):
        return [dict(node=node, identity=meta, phases=GREEN, errors=[], requests=None, effects=None, lines=[],
                     pg=i < PG[name], duration=0.1) for i, node in enumerate(OTHER[name])]
    groups = dict(M08=plain("M08"), M09=uc_rows(meta) + plain("M09"), gaps=gap_rows(meta), restore=restore_rows(meta))
    d.write(directory / "preflight.json", meta)
    for name in d.SOURCES:
        (directory / name).write_bytes(pinned(name))
    jobs = {g: dict(exit=0, command=[g]) for g in d.GROUPS["linux"]}
    for name, rows in groups.items():
        save(directory, meta, jobs, name, rows)
    log(directory, meta, "pg16", "postgres (PostgreSQL) 16.9\n")
    log(directory, meta, "dom", tap(DOM))
    seal(directory, meta, jobs)
    return jobs


def log(directory, meta, group, body):
    (directory / (group + ".log")).write_text(json.dumps(dict(identity=meta, group=group, command=[group])) + "\n" + body,
                                              encoding="utf8", newline="\n")


def save(directory, meta, jobs, name, rows):
    """One pytest group with the results its log prints."""
    red = any("failed" in r["phases"].values() for r in rows)
    jobs[name]["exit"] = int(red)
    d.write(directory / (name + ".json"), dict(identity=meta, exit=int(red), collection=[], samples=rows))
    words = [(r["node"], "FAILED" if r["phases"].get("call") == "failed" else "ERROR" if red and "failed" in r["phases"].values()
              else "SKIPPED (x)" if "skipped" in r["phases"].values() else "PASSED") for r in rows]
    log(directory, meta, name, "".join(f"{n} {w} [ 50%]\n" for n, w in words))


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
            log(self.dir, meta, group, "")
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
        rows = uc_rows(self.meta) + gap_rows(self.meta) + restore_rows(self.meta)
        self.assertEqual(len(d.matrix(rows)), 25)
        self.assertEqual({r["status"] for r in d.matrix(rows)}, {"passed"})
        for bad in [[], rows[1:], rows + rows[:1], rows[:-1], rows[:3] + rows[4:]]:
            self.assertIn("not_run", [r["status"] for r in d.matrix(bad)])
        for state in ["failed", "skipped"]:
            rows[0].update(phases={**GREEN, "call": state}, errors=broken(1, "x")["errors"])
            self.assertEqual(d.matrix(rows)[0]["status"], state)
        d.write(self.dir / "M09.json", dict(identity=self.meta, samples=rows + rows[:1], exit=0, collection=[]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            d.linux_report(self.dir, self.meta, {})
        with self.assertRaisesRegex(ValueError, "M09"):
            d.linux_report(self.dir, {**self.meta, "attempt": "3"}, {})

    def test_tap_needs_every_pinned_row_once(self):
        for group, names in TAPS.items():
            good, red = tap(names), tap(names, names[-1:])
            d.check_tap(group, good, 0)
            d.check_tap(group, red, 1)
            last = f"ok {len(names)} - {names[-1]}\n"
            for text, code in [("", 0), (good * 2, 0), (good, 1), (red, 0), (good.replace(last, ""), 0),
                               (good.replace(last, last * 2), 0), (good.replace(names[-1], "other"), 0),
                               (good.replace(last, last.replace("\n", " # SKIP later\n")), 0),
                               (good[:good.index("1..")], 0), (red.replace("# cancelled 0", "# cancelled 1"), 1),
                               (good.replace("# skipped 0\n", ""), 0), (good.replace("# fail 0", "# fail 1"), 0),
                               (good.replace("# pass", "# passed"), 0)]:
                with self.assertRaises(ValueError, msg=text):
                    d.check_tap(group, text, code)
            # An honest skip is whole, but never green.
            skipped = (good.replace(last, last.replace("\n", " # SKIP later\n")).replace("# skipped 0", "# skipped 1")
                       .replace(f"# pass {len(names)}", f"# pass {len(names) - 1}"))
            d.check_tap(group, skipped, 0)
            self.assertEqual(d.tap_items(group, skipped.replace("ok", "  ...\nok"))[-1]["result"], "skipped")

    def watch(self, function, port, client=None):
        """Run one function under the observer, as the pinned tests are."""
        class Client:
            def send(self, request):
                return SimpleNamespace(request=request, status_code=200, headers={}, content=b'{"state": "x", "secret": "s"}')

        row = dict(node="::test_g5_x", lines=[])
        modules = {"httpx": SimpleNamespace(), "httpx._client": SimpleNamespace(Client=Client)}
        with patch.dict(sys.modules, modules), d.observe(row, function.__code__, port, {"token": SimpleNamespace(key="sales")}):
            row["result"] = function(Client())
        function(Client())  # Afterwards nothing may be recorded any more.
        return row

    def test_sends_on_every_thread_are_counted(self):
        class Port:
            def send(self, channel, destination, idempotency_key, digest):
                return "sent"

            def lookup(self, channel, idempotency_key):
                return "found"

        def example(client):
            plain, wrapped = Port(), Port()
            wrapped.send, wrapped.lookup = Mock(wraps=wrapped.send), Mock(wraps=wrapped.lookup)
            plain.send("ch", "to", "direct", "x")
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(plain.send, "ch", "to", "worker", "x").result()
                pool.submit(wrapped.send, "ch", "to", "mock", "x").result()
                pool.submit(wrapped.lookup, "ch", idempotency_key="mock").result()
            # A Mock that answers by itself never reaches the port, and a reset forgets its calls.
            wrapped.lookup.return_value = "unknown"
            wrapped.lookup.reset_mock()
            wrapped.lookup("ch", "again")
            return wrapped.send.call_count, wrapped.lookup.call_count

        row = self.watch(example, Port)
        self.assertEqual(row["result"], (1, 1))
        self.assertEqual([(e["op"], e["key"], e["thread"]) for e in row["effects"]],
                         [("send", "direct", "test"), ("send", "worker", "other"), ("send", "mock", "other"),
                          ("lookup", "mock", "other"), ("lookup", "again", "test")])
        self.assertTrue(all(e["line"] in row["lines"] for e in row["effects"]))

        # Zero is a result of watching. A case nobody watched has none.
        self.assertEqual(self.watch(lambda client: None, Port)["effects"], [])
        report = d.linux_report(self.dir, self.meta, {})
        self.assertEqual(report["effects"], [])
        rows = gap_rows(self.meta)
        rows[0]["effects"] = None
        d.write(self.dir / "gaps.json", dict(identity=self.meta, samples=rows, exit=0, collection=[]))
        report = d.linux_report(self.dir, self.meta, {})
        counts = {e["case"]: e["counts"] for e in report["effects"]}
        self.assertEqual((counts["g1"], counts["g4a"]), (None, dict(send=0, lookup=0)))
        self.assertEqual(report["matrix"][13]["status"], "error")

    def test_requests_keep_only_named_fields(self):
        def example(client):
            url = SimpleNamespace(path="/api/v1/deliveries", query=b"state=failed&token=secret")
            client.send(SimpleNamespace(method="GET", url=url, headers={"authorization": "token", "if-match": '"4"'}))

        port = SimpleNamespace(send=lambda idempotency_key: None, lookup=lambda idempotency_key: None)
        request, = self.watch(example, port)["requests"]
        self.assertEqual((request["actor"], request["query"], request["version"]), ("sales", {"state": "failed"}, '"4"'))
        self.assertEqual({k: v for k, v in request["response"].items() if k != "digest"}, {"state": "x"})
        self.assertNotIn("secret", json.dumps(request))

    def test_every_step_of_every_case_is_needed(self):
        for good in uc_rows(self.meta) + gap_rows(self.meta):
            case = d.case_of(good["node"])
            self.assertIsNone(d.step_problem(good), case)
            watched = [r for r in good["requests"] if "/seed/" not in r["path"]]
            changes = [lambda r: r.update(requests=[]), lambda r: r.update(effects=None), lambda r: r.update(requests=None),
                       lambda r: r["effects"].append(dict(op="send", key="z", line=1, seq=999, thread="other"))]
            changes += [lambda r, n=i: r["effects"].pop(n) for i in range(len(good["effects"]))]
            for request in watched:
                at = good["requests"].index(request)
                changes += [lambda r, at=at: r["requests"].pop(at), lambda r, at=at: r["requests"][at].update(status=599),
                            lambda r, at=at: r["requests"][at].update(actor="platform-admin")]
                if request["query"]:
                    changes.append(lambda r, at=at: r["requests"][at].update(query={}))
            for change in changes:
                row = copy.deepcopy(good)
                change(row)
                self.assertIsNotNone(d.step_problem(row), case)
        # The filter itself: G2 asks for the seeded customer, G6 gets nothing but its publication.
        rows = {d.case_of(r["node"]): r for r in gap_rows(self.meta)}
        rows["g2"]["requests"][-1]["query"]["customer_id"] = uid(2)
        rows["g6"]["requests"][-1]["response"]["items"][0]["publication_id"] = uid(3)
        for case in ("g2", "g6"):
            self.assertIsNotNone(d.step_problem(rows[case]))

    def test_every_statement_of_a_passed_case_is_needed(self):
        source = pinned("test_uc08.py")
        good = next(r for r in uc_rows(self.meta) if "_c_n01_" in r["node"])
        spans = d.required_lines(source, good["node"].rsplit("::")[-1])
        self.assertGreater(len(spans), 50)
        self.assertIsNone(d.covered(spans, good["lines"]))
        for start, end in spans:
            self.assertEqual(d.covered(spans, set(good["lines"]) - set(range(start, end + 1))) is None, False)
        # Of an if one whole branch is enough, but one is needed.
        name = next(n for n in functions("test_uc08.py") if "_a_e02_" in n)
        spans, fork = d.required_lines(source, name), next(n for n in ast.walk(functions("test_uc08.py")[name]) if isinstance(n, ast.If))
        lines = set(range(1, 2000))
        first, second = (set(range(part[0].lineno, part[-1].end_lineno + 1)) for part in (fork.body, fork.orelse))
        self.assertIsNone(d.covered(spans, lines - first))
        self.assertIsNone(d.covered(spans, lines - second))
        self.assertIsNotNone(d.covered(spans, lines - first - second))

    def test_recovery_order_versions_and_replay(self):
        good = next(r for r in uc_rows(self.meta) if "_b_n01_" in r["node"])
        self.assertIsNone(d.step_problem(good))
        at = {(r["line"]): i for i, r in enumerate(good["requests"])}

        def request(line, **change):
            return lambda r: r["requests"][at[line]].update(change)

        def every_version(r):
            for x in r["requests"]:
                if x["path"].endswith(("/reconciliation", "/redrive")):
                    x["version"] = '"999"'
        for change in [
                every_version, lambda r: r["requests"].pop(at[570]), request(570, status=200),
                request(571, status=202), request(590, version='"5"'), request(603, version='"6"'), request(603, version=None),
                request(603, key="first"), request(624, version='"2"'), request(627, version='"999"'), request(627, key="other"),
                request(627, replay="false"), request(624, replay="true"), request(627, response=dict(state="accepted", id="x")),
                request(590, response=dict(state="unknown", id=uid(21), version=6)),
                request(590, response=dict(state="unknown", id=uid(23), version=7)),
                request(590, path="/api/v1/deliveries/" + uid(20) + "/reconciliation"),
                lambda r: r["requests"][at[642]]["response"]["items"].pop(),
                lambda r: r["requests"][at[642]]["response"]["items"][1].update(version=7),
                lambda r: r["requests"][at[642]]["response"]["items"][1].update(id=uid(99)),
                lambda r: r["requests"][at[554]]["response"]["items"][1].update(version=5),
                lambda r: r["effects"][0].update(key="b"), lambda r: r["effects"][3].update(key="a"),
                lambda r: r["effects"][-1].update(key="b"), lambda r: r["effects"][-1].update(key=""),
                lambda r: r["effects"][3].update(op="send"), lambda r: r.pop("facts")]:
            row = copy.deepcopy(good)
            change(row)
            self.assertIsNotNone(d.step_problem(row))

    def test_restore_looks_up_before_it_sends(self):
        for good in restore_rows(self.meta):
            self.assertIsNone(d.step_problem(good))
            for change in [lambda r: r["effects"].reverse(), lambda r: r["effects"].pop(), lambda r: r["effects"][1].update(key="b"),
                           lambda r: r["effects"].append(dict(r["effects"][0]))]:
                row = copy.deepcopy(good)
                change(row)
                self.assertIsNotNone(d.step_problem(row))

    def test_probes_are_listed_at_the_cases_they_check(self):
        gaps = {case: gaps for case, (_, _, gaps) in d.COVERAGE.items()}
        self.assertEqual((gaps["A-E02"], gaps["B-E01"], gaps["B-N01"]), ([], ["g4b", "g4c"], ["g3", "g4c", "g18"]))
        self.assertEqual({g for listed in gaps.values() for g in listed}, {*d.GAPS, "g18"})
        states = {state for listed, _, _ in d.COVERAGE.values() for state in listed}
        self.assertEqual(len(states), 8)
        self.assertTrue(states <= {name.partition("-")[2] for name in d.BROWSER})

    def test_browser_rows_are_those_of_the_collector(self):
        code = "import(process.argv[1]).then(m => console.log(JSON.stringify(m.names.map(n => [n, !!m.specs[n].missing]))))"
        out = subprocess.check_output(["node", "-e", code, (d.HERE / "delivery.mjs").as_uri()], text=True, encoding="utf8")
        self.assertEqual(json.loads(out), [[name, name in d.NO_ENTRY] for name in d.BROWSER])

    def test_pinned_sources(self):
        for name, digest in d.SOURCES.items():
            self.assertEqual(hashlib.sha256(pinned(name)).hexdigest(), digest)
            compile(pinned(name), name, "exec")
        # These names are in the pinned sources. The others are compared in the hosted round.
        for group, rows in [("gaps", gap_rows({})), ("restore", restore_rows({}))]:
            self.assertEqual((len(rows), d.digest_of(r["node"] for r in rows)), PINNED[group])
        for group, names in TAPS.items():
            self.assertEqual((len(names), d.digest_of(names)), PINNED[group])
        self.assertEqual({k: v[0] for k, v in PINNED.items()}, {k: v[0] for k, v in d.FIXED.items()})

    def test_only_an_assertion_in_the_test_counts_as_failed(self):
        self.assertEqual(d.outcome(broken(43, "x")), "failed")
        self.assertEqual(d.outcome(broken(43, "DID NOT RAISE <class 'ValueError'>", kind="Failed")), "failed")
        for row in [broken(43, "x", kind="KeyError"), broken(43, "x", phase="setup"), dict(phases=RED),
                    dict(phases=RED, errors=[]), broken(43, "NOT RUN", kind="Failed"),
                    broken(43, "x", raised="synthetic_seed.py:9", own=False)]:
            self.assertEqual(d.outcome(row), "error")
        row = gap_rows(self.meta)[0]
        row.update(broken(43, "x", kind="KeyError"))
        self.assertEqual(d.matrix([row])[13]["status"], "error")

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
        self.assertEqual((error["phase"], error["type"], error["raised"], error["line"], error["own"]),
                         ("call", "RuntimeError", "seed.py:9", frames[-2].lineno + 1, False))
        # Mock.assert_called_once and pytest.raises stop in their own files for a claim of the test.
        for path, own in [("/usr/lib/python3.12/unittest/mock.py", True), ("/site-packages/_pytest/raises.py", True),
                          (__file__, True), ("/product/qa/mock.py", False)]:
            frames[-1].path = path
            d.pytest_exception_interact(SimpleNamespace(nodeid="n", path=__file__), call, SimpleNamespace(when="call"))
            self.assertEqual(d.samples["n"]["errors"][-1]["own"], own, path)
        self.assertEqual(d.collection[0]["phase"], "collect")

    def test_probe_attribution_needs_the_exact_signature(self):
        lines = pinned("test_gaps.py").decode().splitlines()
        rows = {d.case_of(r["node"]).upper(): r for r in gap_rows(self.meta)}
        for name, (line, text, status, category, owner, reason) in d.PROBES.items():
            self.assertTrue(lines[line - 1].strip().startswith("assert "), name)
            node = rows[name]["node"]
            good = dict(rows[name], **broken(line, text))
            row = dict(id=name, status="failed", nodes=[node])
            self.assertEqual(good["requests"][-1]["status"], status)
            self.assertEqual(d.probe_item(row, [good])["category"], category)
            self.assertTrue(owner and reason)
            for bad in [broken(line + 1, text), broken(line, "other"), broken(line, text, raised="synthetic_seed.py:9"),
                        broken(line, ""), dict(broken(line, text), requests=[]),
                        dict(broken(line, text), requests=good["requests"][:-1] + [dict(good["requests"][-1], status=500)]),
                        broken(line, text, kind="KeyError"), broken(line, text, phase="setup")]:
                bad = {**good, **bad}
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
            for bad in [[], facts()[:7], facts() + facts()[:1], facts()[:7] + facts()[:1],
                        [dict(f, errors=["closed"]) for f in facts()]]:
                self.assertEqual(d.attribute(entry, bad)["category"], d.UNKNOWN)
        self.assertEqual(d.attribute(short, facts(content=1200))["category"], d.PRODUCT)
        self.assertEqual(d.attribute(short, facts(content=1200, left=40))["category"], d.UNKNOWN)
        inert = [dict(f, reason=False, query=False) for f in facts()]
        for entry in [script, long]:
            self.assertEqual(d.attribute(entry, inert)["category"], d.UNKNOWN)
        # Each test rests on its own sample. That of the layout says nothing about delivery.mjs.
        other = [dict(f, reason=True, query=True) if f["name"] == "delivery.mjs" else f for f in facts()]
        self.assertEqual((d.attribute(script, other)["category"], d.attribute(long, other)["category"]), (d.UNKNOWN, d.MISSING))
        self.assertIn("actor_id", d.attribute(script, facts())["reason"])
        self.assertNotIn("actor_id", d.attribute(long, facts())["reason"])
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
        rows = d.read(self.dir / "gaps.json")["samples"]
        for i, name in [(0, "G1"), (9, "G8")]:
            rows[i].update(broken(*d.PROBES[name][:3]))
        rows[4].update(broken(97, "boom", kind="KeyError"))
        save(self.dir, self.meta, jobs, "gaps", rows)
        rows = d.read(self.dir / "restore.json")["samples"]
        rows[1]["effects"].append(dict(rows[1]["effects"][0]))
        save(self.dir, self.meta, jobs, "restore", rows)
        seal(self.dir, self.meta, jobs)
        code, out, err = self.judge()
        self.assertEqual(code, 1, err)
        for text in ["| G1 | failed | test_gaps.py:43 (test line 43, call) |", d.PRODUCT, d.MISSING,
                     "| G4B | error |", d.UNKNOWN, "| G18 | error |  | ValueError: restore order |"]:
            self.assertIn(text, out)
        for text in ["gaps: exit 1", "G8: failed", "G4B: error", "G18: error"]:
            self.assertIn(text, err)

        # A receipt may not hide or relabel a red row, and a stopped collector is never trusted.
        receipt = d.read(self.dir / "receipt.json")
        at = next(i for i, row in enumerate(receipt["report"]["items"]) if row["id"] == "G1")
        for change in [lambda r: r["report"]["items"].pop(at), lambda r: r["report"]["items"][at].update(result="passed"),
                       lambda r: r["report"]["items"][at].update(category=d.TOOL), lambda r: r.update(error="stopped")]:
            changed = json.loads(json.dumps(receipt))
            change(changed)
            d.write(self.dir / "receipt.json", changed)
            self.assertEqual(self.judge()[0], 2)

    def test_each_row_belongs_to_this_round(self):
        """Every change is sealed again, so only the content of the originals can object."""
        jobs = linux_round(self.dir, self.meta)
        good = {name: d.read(self.dir / (name + ".json"))["samples"] for name in ("M08", "M09", "gaps", "restore")}
        other = d.identity("a" * 40, "98", "2", "linux")

        def index(name, part):
            return next(i for i, r in enumerate(good[name]) if part in r["node"])
        a_n01, b_n01, c_n01 = (index("M09", f"_{c}_n01_") for c in "abc")
        foreign = {"_a_n01_": a_n01, "_b_n01_": b_n01}
        cases = [("M09", lambda rows, at=at: rows[at].update(identity=other), "another round") for at in foreign.values()]
        cases += [
            ("M08", lambda rows: rows[7].pop("identity"), "another round"),
            ("M08", lambda rows: [r.update(pg=False) for r in rows[1:]], "M08:pg: other cases"),
            ("M08", lambda rows: rows[3].update(node=d.M08 + "/test_a.py::test_new"), "M08: other cases"),
            ("M09", lambda rows: rows[-1].update(pg=True), "M09:pg: other cases"),
            ("M09", lambda rows: rows.pop(), "M09: other cases"),
            ("gaps", lambda rows: rows[3].update(node="::test_g4a_other"), "gaps: other cases"),
            ("M09", lambda rows: rows[c_n01].update(lines=rows[c_n01]["lines"][:1]), "missing steps"),
            ("restore", lambda rows: rows[2].update(lines=[]), "missing steps")]
        for name, change, reason in cases:
            rows = copy.deepcopy(good[name])
            change(rows)
            save(self.dir, self.meta, jobs, name, rows)
            seal(self.dir, self.meta, jobs)
            code, _, err = self.judge()
            self.assertEqual(code, 2, reason)
            self.assertIn(reason, err)
            save(self.dir, self.meta, jobs, name, good[name])

        # C-N01 without its requests is no longer a passed case.
        rows = copy.deepcopy(good["M09"])
        rows[c_n01]["requests"] = []
        save(self.dir, self.meta, jobs, "M09", rows)
        seal(self.dir, self.meta, jobs)
        code, out, _ = self.judge()
        self.assertEqual(code, 1)
        self.assertIn("| UX5-UC-08-C-N01 | error |", out)
        save(self.dir, self.meta, jobs, "M09", good["M09"])

        # The printed results, the exit codes and the TAP rows have to agree with the rows.
        text = (self.dir / "M08.log").read_text(encoding="utf8")
        dom = tap(DOM)
        for name, body, reason in [
                ("M08", text.partition("\n")[2].replace("test_9 PASSED", "test_9 FAILED"), "log disagrees"),
                ("M08", text.partition("\n")[2].replace(d.M08 + "/test_a.py::test_9 PASSED [ 50%]\n", ""), "log disagrees"),
                ("dom", dom[dom.index("1.."):], "TAP plan"), ("dom", "ok 1 - dom case 0\n" * 59 + dom[dom.index("1.."):], "TAP rows"),
                ("dom", dom.replace("dom case 7\n", "dom case 8\n"), "other tests")]:
            log(self.dir, self.meta, name, body)
            seal(self.dir, self.meta, jobs)
            code, _, err = self.judge()
            self.assertEqual((code, reason in err), (2, True), (reason, err))
            log(self.dir, self.meta, name, dom if name == "dom" else text.partition("\n")[2])
        jobs["M08"]["exit"] = 1
        seal(self.dir, self.meta, jobs)
        self.assertIn("exit code", self.judge()[2])
        jobs["M08"]["exit"] = 0
        (self.dir / "test_uc08.py").write_bytes(b"changed")
        seal(self.dir, self.meta, jobs)
        self.assertIn("probe changed", self.judge()[2])
        (self.dir / "test_uc08.py").write_bytes(pinned("test_uc08.py"))
        seal(self.dir, self.meta, jobs)
        self.assertEqual(self.judge()[0], 0)

    def test_missing_group_and_early_stop(self):
        jobs = linux_round(self.dir, self.meta)
        for name in ["M08.json", "M08.log"]:
            (self.dir / name).unlink()
        del jobs["M08"]
        seal(self.dir, self.meta, jobs)
        # With PG16 the collector always starts M08. Only without it a round can lack both modules.
        code, _, err = self.judge()
        self.assertEqual((code, "UNTRUSTED ValueError: groups" in err), (2, True))
        jobs["pg16"]["exit"] = None
        jobs.pop("M09")
        seal(self.dir, self.meta, jobs)
        self.assertIn("M09: results without a job", self.judge()[2])
        for name in ["M09.json", "M09.log"]:
            (self.dir / name).unlink()
        seal(self.dir, self.meta, jobs)
        code, _, err = self.judge()
        self.assertEqual(code, 1, err)
        self.assertIn("M08: not run", err)
        # A group that ended with 0 or 1 has written its rows.
        (self.dir / "gaps.json").unlink()
        seal(self.dir, self.meta, jobs)
        self.assertIn("gaps: results missing", self.judge()[2])

    def test_collector_failure_still_writes_a_receipt(self):
        d.write(self.dir / "preflight.json", self.meta)
        with patch.object(d, "checkout", return_value=self.meta), \
                patch.object(d, "run_groups", side_effect=RuntimeError("stopped")), self.assertRaises(RuntimeError):
            d.collect(self.dir, self.meta)
        receipt = d.read(self.dir / "receipt.json")
        self.assertIn("stopped", receipt["error"])
        self.assertIn("preflight.json", receipt["files"])
        self.assertEqual(self.judge()[0], 2)

    def collect(self, meta, **replaced):
        """The command of the workflow in this directory, with parts of the collector replaced."""
        env = dict(TOOL_SHA=meta["tool"], GITHUB_RUN_ID=meta["run"], GITHUB_RUN_ATTEMPT=meta["attempt"], LANE=meta["lane"],
                   GITHUB_STEP_SUMMARY=str(self.dir.parent / (self.dir.name + ".summary")))
        self.addCleanup(Path(env["GITHUB_STEP_SUMMARY"]).unlink, missing_ok=True)
        out, err = io.StringIO(), io.StringIO()
        with patch.dict(d.os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                patch.object(d.Path, "resolve", lambda path: self.dir if str(path) == "evidence" else path), \
                patch.multiple(d, **replaced):
            return d.main("collect"), out.getvalue()

    def test_a_stopped_collector_never_borrows_a_receipt(self):
        meta = self.meta
        linux_round(self.dir, meta)
        self.assertEqual(self.judge()[0], 0)
        before = {p.name: p.read_bytes() for p in self.dir.iterdir()}
        code, out = self.collect(meta, checkout=lambda meta: meta)
        self.assertEqual((code, "evidence linux" in out), (2, False))
        self.assertIn("reused output", d.read(self.dir / "collect-error.json")["error"])
        # The originals stay as they were, and offline the directory is not trusted either.
        self.assertEqual({name: (self.dir / name).read_bytes() for name in before}, before)
        self.assertEqual(self.judge()[0], 2)
        self.assertEqual(self.collect(meta, checkout=lambda meta: meta)[0], 2)
        self.assertTrue((self.dir / "collect-error-2.json").exists())

    def test_every_early_stop_is_kept(self):
        def dirty(meta):
            raise ValueError("dirty product")

        def lost(directory):
            raise OSError("disk")

        def cancelled(*args):
            raise KeyboardInterrupt
        same = dict(checkout=lambda meta: meta)
        for replaced, files, reason in [
                (dict(checkout=dirty), True, "dirty product"), (same, False, "preflight.json"),
                (dict(same, run_groups=cancelled), True, "KeyboardInterrupt"), (dict(checkout=dirty, inventory=lost), True, "disk"),
                (dict(environment=lambda: dirty(None)), False, "dirty product")]:
            for path in self.dir.iterdir():
                path.unlink()
            if files:
                d.write(self.dir / "preflight.json", self.meta)
            code, out = self.collect(self.meta, **replaced)
            self.assertEqual((code, "evidence linux" in out), (2, False), reason)
            self.assertIn(reason, d.read(self.dir / "collect-error.json")["error"])
            self.assertEqual(self.judge()[0], 2)

    def test_the_browser_reader_must_name_its_red_rows(self):
        meta = {**self.meta, "lane": "chrome"}
        windows_round(self.dir, meta)
        red = ["S08.1-權益不符-檢查時點", "S08.2-修訂待簽", "S08.2-舊連結權益不足"]
        for code, out, trusted in [(1, json.dumps(dict(red=red)), True), (1, "", False), (1, "{}", False), (2, "", False),
                                   (0, json.dumps(dict(red=red)), False), (1, json.dumps(dict(red=red[:1])), False),
                                   (0, json.dumps(dict(red=[])), False), (-9, json.dumps(dict(red=red)), False)]:
            with patch.object(d.subprocess, "run", return_value=SimpleNamespace(returncode=code, stdout=out, stderr="")):
                if trusted:
                    self.assertIn("browser:S08.2-修訂待簽: not_run", d.verify(self.dir, meta)[1])
                else:
                    with self.assertRaisesRegex(ValueError, "browser evidence"):
                        d.verify(self.dir, meta)

    def test_pictures_are_judged_by_the_reader_itself(self):
        """Nothing replaced here: verify runs the reader on pictures the collector took of a page that repeats."""
        meta = {**self.meta, "lane": "chrome"}
        name = "a view that returns in a later phase"
        subprocess.run(["node", "--test", "--test-name-pattern=" + name, "test_delivery.mjs"], cwd=d.HERE, check=True,
                       stdout=subprocess.DEVNULL, env=dict(os.environ, ROUND=json.dumps(dict(dir=str(self.dir), identity=meta))))
        record = d.read(self.dir / "browser.json")

        def judge(data):
            for path in self.dir.glob("*.log"):
                path.unlink()
            windows_round(self.dir, meta, data)
            return self.judge(["chrome"])
        code, out, err = judge(record)
        self.assertEqual((code, "UNTRUSTED" in err), (1, False), err)
        self.assertEqual(re.findall("browser:(.*): not_run", err), d.NO_ENTRY)
        shots = record["rows"][0]["shots"]
        self.assertEqual([s.get("same") for s in shots], [None, shots[0]["file"], None])
        unmarked, copied = copy.deepcopy(record), copy.deepcopy(record)
        del unmarked["rows"][0]["shots"][1]["same"]
        copied["rows"][0]["shots"][2].update(digest=shots[0]["digest"], same=shots[0]["file"])
        self.assertIn("its earlier picture", judge(unmarked)[2])
        # The collector has to have ended by itself, with the list that the reader finds again.
        ended = json.dumps(dict(red=d.NO_ENTRY), ensure_ascii=False)

        def end(body=ended, code=1, change=lambda data, jobs: None):
            data = copy.deepcopy(record)
            for path in self.dir.glob("*.log"):
                path.unlink()
            windows_round(self.dir, meta, data)
            jobs = d.read(self.dir / "receipt.json")["jobs"]
            jobs["browser"]["exit"] = code
            log(self.dir, meta, "browser", body)
            change(data, jobs)
            d.write(self.dir / "browser.json", data)
            d.write(self.dir / "receipt.json", dict(identity=meta, before=meta, after=meta, acceptance="not_run", jobs=jobs,
                    report=d.windows_report(self.dir, meta, jobs), files=d.inventory(self.dir)))
            block = d.record(self.dir, meta)
            result = self.judge(["chrome"])
            if result[0] == 2:
                with self.assertRaisesRegex(ValueError, "not trusted"):
                    d.read_record("chrome", block.split()[3], block)
            return result

        def lost(data, jobs):
            del jobs["browser"]
            data["rows"][0]["identity"]["run"] = "8"
            data["rows"][0]["shots"][0]["digest"] = "0" * 64
        self.assertEqual(end()[0], 1)
        self.assertEqual(end(ended + "\n")[0], 1)
        for body in ["", '{"red":[]}', "Error: collector stopped", ended + "\nError: collector stopped", "Error: x\n" + ended, ended * 2,
                     ended.replace("修訂待簽", "撤回完成"), json.dumps(dict(red=d.NO_ENTRY[:2])), '["red"]', "null"]:
            code, _, err = end(body)
            self.assertEqual((code, "browser evidence" in err), (2, True), body)
        for code in (0, 2, None, -9, 3221225477):
            self.assertEqual(end(code=code)[0], 2, code)
        for change in (lost, lambda data, jobs: jobs.pop("browser"), lambda data, jobs: jobs.pop("delivery")):
            self.assertIn("UNTRUSTED ValueError: groups", end(change=change)[2])
        for name in ("browser.json", "browser.log"):
            judge(record)
            (self.dir / name).unlink()
            receipt = d.read(self.dir / "receipt.json")
            d.write(self.dir / "receipt.json", dict(receipt, files=d.inventory(self.dir),
                    report=d.windows_report(self.dir, meta, receipt["jobs"])))
            self.assertEqual(self.judge(["chrome"])[0], 2, name)

        shutil.copyfile(self.dir / shots[0]["file"], self.dir / shots[2]["file"])
        code, out, err = judge(copied)
        self.assertEqual(code, 2)
        self.assertIn("UNTRUSTED ValueError: browser evidence", err)
        self.assertIn("list has no 交付", err)


def windows_round(directory, meta, record=None):
    """The recorded shape of a red browser lane. Without a record its pictures are left to test_delivery.mjs."""
    gap = dict(looked=["檢查時點"], owner="UX5-DELIVERY", reason="沒有入口")
    rows = [dict(name=n, status="not_run", missing=gap) if n in d.NO_ENTRY else dict(name=n, status="passed") for n in d.BROWSER]
    samples = [dict(name=n, complete=c, errors=[], client=1122, content=1391, left=269, reason=c, query=c)
               for c in (False, True) for n in d.SAMPLES]
    d.write(directory / "browser.json", record or dict(identity=meta, rows=rows, samples=samples))
    jobs = {g: dict(exit=1, command=[g]) for g in d.GROUPS[meta["lane"]]}
    log(directory, meta, "browser", json.dumps(dict(red=[r["name"] for r in (record or dict(rows=rows))["rows"] if r["status"] != "passed"])))
    for group, names in TAPS.items():
        if group in jobs:
            log(directory, meta, group, tap(names, names))
    d.write(directory / "preflight.json", meta)
    d.write(directory / "receipt.json", dict(identity=meta, before=meta, after=meta, acceptance="not_run", jobs=jobs,
            report=d.windows_report(directory, meta, jobs), files=d.inventory(directory)))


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
            rows = d.read(directory / "gaps.json")["samples"]
            for index, name in [(0, "G1"), (9, "G8")]:
                rows[index].update(broken(*d.PROBES[name][:3]))
            save(directory, meta, jobs, "gaps", rows)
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
        for text in ["略過不算通過", self.base, "`99`／`1`", "`G1` failed", "`G8` failed", "layout:Edge", "collect 退出碼 `1`",
                     "`browser:S08.2-修訂待簽` not_run",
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
                         ("test_gaps.py:202", "test_gaps.py:203"), ("| 1122 | 269 | 有 |", "| 1391 | 0 | 有 |")]:
            lane = "chrome" if "1122" in old else "linux"
            self.assertIn("record digest", self.decide(self.edit(lane, (old, new), resign=False))["reason"], old)
        gaps = "| `gaps` | 1 | 11 | 11 | 9 | 2 | 0 | 0 | 0 |"
        pg8, pg9 = "| `M08:pg` | 0 | 55 | 55 | 55 | 0 | 0 | 0 | 0 |", "| `M09:pg` | 0 | 162 | 162 | 162 | 0 | 0 | 0 | 0 |"
        dom, sample = "| `dom` | 0 | 59 | 59 | 59 | 0 | 0 | 0 | 0 |", "| `short` | 原樣 | 1391 | 1122 | 269 | 無 | 無 |\n"
        for lane, changes, reason in [
                ("linux", [(g8, "| `G8` | passed |")], "disagree with its rows"),
                ("linux", [(g8, "| `G8` | passed |"), ("| `G1` | failed |", "| `G1` | passed |")], "disagree with its rows"),
                ("linux", [(gaps, gaps.replace("| 1 |", "| 0 |"))], "exited 0"),
                ("linux", [(gaps, gaps.replace("| 9 | 2 |", "| 11 | 0 |"))], "no red row"),
                ("linux", [(gaps, gaps.replace("| 9 | 2 |", "| 9 | 1 |"))], "counts"),
                ("linux", [(gaps, "| `gaps` | not_run | - | - | - | - | - | - | - |")], "exit code"),
                # The three examples of the first review, and their neighbours.
                ("linux", [(pg9, "| `M09:pg` | 0 | 1 | 0 | 0 | 0 | 0 | 1 | 0 |")], "other cases"),
                ("linux", [(pg9, "| `M09:pg` | 0 | 162 | 0 | 0 | 0 | 0 | 162 | 0 |")], "exceeds its module"),
                ("linux", [(pg8, "| `M08:pg` | 0 | - | - | - | - | - | - | - |")], "no counts"),
                ("linux", [(pg8, "| `M08:pg` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |")], "other cases"),
                ("linux", [(dom, "| `dom` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |")], "other cases"),
                ("linux", [(dom, "| `dom` | 0 | - | - | - | - | - | - | - |")], "no counts"),
                ("linux", [(dom, "| `dom` | 0 | 59 | 58 | 58 | 0 | 0 | 1 | 0 |")], "disagree with its rows"),
                ("linux", [("| `M08` | 0 | 240 | 240 | 240 |", "| `M08` | 0 | 239 | 239 | 239 |")], "other cases"),
                ("linux", [("| `G9` | passed | - | - | - |", "| `G9` | passed | - | - | - |\n| `new:1` | passed | - | - | - |")], "item rows"),
                ("linux", [("| collect 退出碼 | `1` |", "| collect 退出碼 | `0` |")], "exit code disagrees"),
                ("linux", [("| collect 退出碼 | `1` |", "| collect 退出碼 | `2` |")], "not trusted"),
                ("linux", [("| `G5` | passed | - | - | - |\n", "")], "missing items"),
                ("linux", [("| `G5` | passed |", "| `G5` | skipped-ok |")], "item rows"),
                ("linux", [("| attempt | `1` |\n", "")], "fields"),
                ("linux", [(d.PIN, "d" * 40)], "product SHA"),
                ("linux", [("| run | `99` |", "| run | `100` |")], "different runs"),
                ("chrome", [("| `browser:S08.1-全部成功`", "| `browser:S08.1-其他`")], "other states"),
                ("chrome", [("| `browser:S08.2-修訂待簽` |", "| `browser:S08.1-修訂待簽` |")], "other states"),
                ("chrome", [("| `browser:S08.2-修訂待簽` | not_run |", "| `browser:S08.2-修訂待簽` | passed |"),
                            ("| `browser` | 1 | 12 | 9 | 9 | 0 | 0 | 0 | 3 |", "| `browser` | 1 | 12 | 10 | 10 | 0 | 0 | 0 | 2 |")],
                 "without an entry"),
                ("chrome", [("| `browser` | 1 | 12 | 9 | 9 | 0 | 0 | 0 | 3 |", "| `browser` | 1 | 12 | 12 | 9 | 3 | 0 | 0 | 0 |")],
                 "disagree with its rows"),
                ("chrome", [(sample, "")], "samples"), ("chrome", [(sample, sample * 2)], "samples"),
                ("chrome", [("| `delivery.mjs` | 補齊 |", "| `delivery.mjs` | 原樣 |")], "samples"),
                ("chrome", [(sample, sample.replace("1122", "寬"))], "sample values"),
                ("msedge", [("long keeps labels readable", "wide keeps labels readable")], "other rows"),
                ("msedge", [("| `layout` | 1 |", "| `layout` | not_run |")], "exit code"),
                ("chrome", [("delivery.mjs` | error | - | 未分類 | - |", "delivery.mjs` | error | delivery.mjs:64 | " + d.MISSING + " | X |"),
                            ("| `delivery.mjs` | 原樣 | 1391 | 1122 | 269 | 無 | 無 |", "| `delivery.mjs` | 原樣 | 1391 | 1122 | 269 | 有 | 有 |")],
                 "not borne by its sample"),
                ("msedge", [("| error | - | 未分類 | - |", "| passed | - | - | - |")], "disagree with its rows")]:
            decision = self.decide(self.edit(lane, *changes))
            self.assertFalse(decision["skip"], changes)
            self.assertIn(reason, decision["reason"], changes)

    def test_record_shows_counts_and_measurements(self):
        linux, chrome, edge = (self.blocks[lane] for lane in d.LANES)
        for text in ["| `M08` | 0 | 240 | 240 | 240 | 0 | 0 | 0 | 0 |", "| `M08:pg` | 0 | 55 | 55 | 55 | 0 | 0 | 0 | 0 |",
                     "| `dom` | 0 | 59 | 59 | 59 | 0 | 0 | 0 | 0 |", "| `pg16` | 0 | - |", "| collect 退出碼 | `1` |",
                     "| `G1` | failed | test_gaps.py:43 (test line 43, call) | " + d.MISSING + " | UX5-RESEARCH |"]:
            self.assertIn(text, linux)
        for text in ["| `layout` | 1 | 3 | 3 | 0 | 0 | 3 | 0 | 0 |", "| `browser` | 1 | 12 | 9 | 9 | 0 | 0 | 0 | 3 |",
                     "| `browser:S08.2-舊連結權益不足` | not_run | - | " + d.MISSING + " | UX5-DELIVERY |",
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
        def stop(*_):
            raise RuntimeError("stopped")

        for effect, expected in [(None, 1), (stop, 2)]:
            out = io.StringIO()
            with patch.dict(d.os.environ, env), patch.object(d, "collect", side_effect=effect), \
                    patch.object(d.Path, "resolve", lambda path: work / "evidence" if str(path) == "evidence" else path), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(d.main("collect"), expected)
            self.assertEqual(self.blocks["linux"] in out.getvalue(), expected == 1)
        self.assertIn("````markdown\n" + self.blocks["linux"], summary.read_text(encoding="utf8"))
