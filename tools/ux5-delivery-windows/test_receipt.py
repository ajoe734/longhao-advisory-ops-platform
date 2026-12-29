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
import textwrap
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


REQUEST = re.compile(r"(\S+) (\S+) (\S+)(?: key=(\S+))?(?: if=(\d+))? (\d{3})(?: replayed=(\w+))?"
                     r"(?: ([A-Za-z][\w-]*))?(?: ([^\s[]+)@(\d+)(?:/([^/\s]+)/([^/\s]+))?)?(?: \[(.*)\])?")


def full(text):
    """The IDs behind the numbers of STEPS."""
    return re.sub(r":(\d+)", lambda m: uid(int(m[1])), text)


def exchanges(case):
    """The requests, effects and facts that STEPS describes, as the observer records them."""
    kind = case.partition("[")[0]
    text = re.sub(r"\n +(?=:)", " ", d.STEPS.get(case) or d.STEPS[kind])
    requests, effects, facts = [], [], {}

    def add(target, **entry):
        target.append(dict(entry, seq=len(requests + effects)))

    def fields(**found):
        return {k: int(v) if k == "version" else full(v) for k, v in found.items() if v not in (None, "-")}
    # Seeding introduces every record first, so each keeps the number it has in STEPS.
    for n in range(1, 1 if kind == "g18" else 1 + max(map(int, re.findall(r":(\d+)", text)), default=1)):
        add(requests, actor="cms-operator", method="GET", path="/api/v1/seed/" + uid(n), query={}, status=200,
            key=None, version=None, replay=None, response={}, line=1)
    for line in text.strip().splitlines():
        at, rest = line.split(None, 1)
        if at in d.FACTS.get(kind, []):
            facts[at] = list(map(full, rest.split()))
            continue
        if re.match(r"(send|lookup)", rest):
            ops, key = rest.split()
            for op, other, count in re.findall(r"(\w+)(~?)(?:\*(\d+))?(?:,|$)", ops):
                for _ in range(int(count or 1)):
                    add(effects, op=op, key=full(key), line=int(at), thread="other" if other else "test")
            continue
        actor, method, target, key, match, status, replay, result, record, version, customer, publication, items = REQUEST.fullmatch(rest).groups()
        path, _, query = full(target).partition("?")
        response = fields(**{"code" if int(status) >= 400 else "state": result}, id=record, version=version,
                             customer_id=customer, publication_id=publication)
        if items is not None:
            response["items"] = [fields(**re.fullmatch(
                r"(?P<id>\S+)=(?P<state>\S+)@(?P<version>\S+)/(?P<customer_id>\S+)/(?P<publication_id>\S+)", i).groupdict())
                for i in items.split()]
        add(requests, actor=None if actor == "-" else actor, method=method, path="/api/v1" + path,
            query=dict(q.split("=") for q in query.split("&")) if query else {}, status=int(status), key=key and full(key),
            version=match and f'"{match}"', replay=replay, response=response, line=int(at))
    return dict(requests=requests, effects=effects, **({"facts": facts} if facts else {}))


STAGE = re.compile(r"(?:(setup|teardown) )?(\S+) (\w+)(~?)(?:#(\d+))?=(.*?)(?: \*(\d+))?")


def follow(row):
    """The traffic that TRAFFIC describes for this test, as the observer records it. For a watched case, that of its effects."""
    known, calls = d.expected_traffic().get(row["node"]), []
    test = row["node"].partition("::")[2].partition("[")[0]
    for line in known.either[0] if known else []:
        port, key, steps = line.split(" ", 2)
        for step in steps.split(", "):
            phase, at, op, other, process, answer, times = STAGE.fullmatch(step).groups()
            calls += [dict(port=port, op=op, key=full(key), answer=None if answer == "-" else answer, phase=phase or "call",
                           at=at if ":" in at else f"{test}:{at}", process=int(process or 0), thread="other" if other else "test")
                      for _ in range(int(times or 1))]
    if row["effects"]:
        # TRAFFIC has one line for each original, the effects have them as they came. Each line belongs to the key that
        # went out in the same way at the same lines of the test. The probes have no lines there, but the same calls.
        ways, lines = {}, {}
        for call in calls:
            lines.setdefault(call["key"], []).append(call)
        for effect in row["effects"]:
            ways.setdefault(effect["key"], []).append((effect["op"], effect["thread"], f"{test}:{effect['line']}"))
        free = list(lines.values())
        for key, way in ways.items():
            # A line that names a helper of the test does not say from where the test called it.
            fits = [line for line in free if len(line) == len(way) and all(
                (c["op"], c["thread"]) == one[:2] and (c["at"] == one[2] or not c["at"].startswith(test + ":")) for c, one in zip(line, way))]
            mine = next(iter(fits), None)
            if mine:
                free.remove(mine)
            ways[key] = iter(mine or [dict(port="M09", op=op, answer="rejected" if op == "send" else "unknown", phase="call", at=None, process=0,
                                           thread=thread) for op, thread, _ in way])
        calls = [dict(next(ways[e["key"]]), key=e["key"]) for e in row["effects"]]
    children = max([int(bool(known and known.spawns)), *(c["process"] for c in calls)])
    row.update(traffic=calls, children=dict(spawned=children, watched=children))
    return row


def changed(good, change, renumber=True):
    """A copy with one change. Counted anew, so that only what is recorded can object and not its number."""
    row = copy.deepcopy(good)
    change(row)
    if renumber:
        for n, event in enumerate(sorted((row["requests"] or []) + (row["effects"] or []), key=lambda e: e["seq"])):
            event["seq"] = n
    return row


def case_row(source, name, meta, variant="", prefix="::"):
    """A finished case of the pinned tests."""
    node = f"{prefix}{name}{variant}"
    case, body = d.case_of(node), functions(source)[name]
    row = dict(node=node, identity=meta, phases=GREEN, errors=[], pg=False, duration=0.1,
               lines=list(range(body.lineno, body.end_lineno + 1)))
    return follow(dict(row, **exchanges(case)))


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


def stop(file, line, message, kind="TimeoutError"):
    """What node prints above and below the row of a test that stopped there. A script that crashed says it above."""
    if kind == "AssertionError":
        return (f"# AssertionError [ERR_ASSERTION]: {message}\n#     at wait (C:\\{file}.mjs:43:10)\n"
                f"#     at async <anonymous> (C:\\{file}.mjs:{line}:1) {{\n", "  ---\n  error: 'test failed'\n  ...\n")
    return "", (f"  ---\n  location: 'C:\\\\{file}.mjs:1:1'\n  error: '{message}'\n  name: '{kind}'\n  stack: |-\n"
                f"    T (C:\\{file}.mjs:{line}:16)\n  ...\n")


def tap(names, red=(), aside=(), plain=True):
    """A whole TAP stream as node prints it, with diagnostics below the green rows too unless plain."""
    rows = []
    for i, name in enumerate(names, 1):
        above, below = red[name] if name in red else ("", "" if plain else "  ---\n  duration_ms: 1\n  type: 'test'\n  ...\n")
        rows.append(f"{above}# Subtest: {name}\n{'not ' if name in red else ''}ok {i} - {name}{' # SKIP later' if name in aside else ''}\n{below}")
    return "TAP version 13\n" + "".join(rows) + (
        f"1..{len(names)}\n# tests {len(names)}\n# pass {len(names) - len(red) - len(aside)}\n# fail {len(red)}\n"
        f"# cancelled 0\n# skipped {len(aside)}\n# todo 0\n")


DOM = [f"dom case {i}" for i in range(59)]
TAPS = dict(delivery=[r"tests\\delivery.mjs"],
            layout=[f"Edge 1440×900 {n} keeps labels readable, scroll local and restores row focus" for n in d.SAMPLES[:3]])
STOPS = dict(delivery=[stop("delivery", 64, "page text", "AssertionError")],
             layout=[stop("delivery-monitor-layout", line, call + ": Timeout 30000ms exceeded.") for line, call in
                     [(124, "page.waitForFunction"), (124, "page.waitForFunction"), (161, "locator.waitFor")]])
# The tests that ask outside are listed in TRAFFIC. The names of the other M08, M09 and DOM cases are not in this
# repository's tools. The rounds below use made-up names for those, so their digests replace the pinned ones.
UC = [r["node"] for r in uc_rows({})]


def names_of(module, count, pg):
    listed = {node: known.pg for node, known in d.expected_traffic().items() if node.startswith(module + "/") and node not in UC}
    free = count - len(listed)
    return {f"{module}/test_a.py::test_{i}": i < pg - sum(listed.values()) for i in range(free)} | listed


OTHER = dict(M08=names_of(d.M08, 240, 55), M09=names_of(d.M09, 419 - len(UC), 162))
for group, nodes in [("M08", [*OTHER["M08"]]), ("M08:pg", [n for n, pg in OTHER["M08"].items() if pg]), ("M09", UC + [*OTHER["M09"]]),
                     ("M09:pg", [n for n, pg in OTHER["M09"].items() if pg]), ("dom", DOM)]:
    d.FIXED[group] = (len(nodes), d.digest_of(nodes))


def linux_round(directory, meta):
    """A complete synthetic Linux round in which every row is green."""
    def plain(name):
        return [follow(dict(node=node, identity=meta, phases=GREEN, errors=[], requests=None, effects=None, lines=[],
                            pg=pg, duration=0.1)) for node, pg in OTHER[name].items()]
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
            good, red = tap(names), tap(names, {names[-1]: stop("x", 1, "x")})
            d.check_tap(group, good, 0)
            d.check_tap(group, red, 1)
            last = f"ok {len(names)} - {names[-1]}\n"
            for text, code in [("", 0), (good * 2, 0), (good, 1), (red, 0), (good.replace(last, ""), 0),
                               (good.replace(last, last * 2), 0), (good.replace(names[-1], "other"), 0),
                               (good.replace(last, last.replace("\n", " # SKIP later\n")), 0),
                               (good[:good.index("1..")], 0), (red.replace("# cancelled 0", "# cancelled 1"), 1),
                               (good.replace("# skipped 0\n", ""), 0), (good.replace("# fail 0", "# fail 1"), 0),
                               (good.replace(f"1..{len(names)}", f"1..{len(names) + 1}"), 0), (good.replace("# pass", "# passed"), 0)]:
                with self.assertRaises(ValueError, msg=text):
                    d.check_tap(group, text, code)

    def test_a_row_that_did_not_run_is_never_green(self):
        """First, middle and last, with diagnostics below every row, below none, or below some."""
        for group, names in dict(TAPS, dom=DOM).items():
            whole = tap(names, plain=False)
            below = "  ---\n  duration_ms: 1\n  type: 'test'\n  ...\n"
            for form in (whole, tap(names), whole.replace(below, "", 1), whole.replace(below, "", max(1, len(names) // 2))):
                self.assertEqual([i["result"] for i in d.tap_items(group, form)], ["passed"] * len(names))
                for at in {0, len(names) // 2, len(names) - 1}:
                    row = f"\nok {at + 1} - {names[at]}\n"
                    for word, field in [("SKIP", "skipped"), ("TODO", "todo"), ("skip later", "skipped")]:
                        aside = (form.replace(row, f"{row[:-1]} # {word}\n").replace(f"# {field} 0", f"# {field} 1")
                                 .replace(f"# pass {len(names)}", f"# pass {len(names) - 1}"))
                        d.check_tap(group, aside, 0)
                        self.assertEqual([i["result"] for i in d.tap_items(group, aside)],
                                         ["skipped" if n == at else "passed" for n in range(len(names))])
                        log(self.dir, self.meta, group, aside)
                        n = d.tally(self.dir, group, {})
                        self.assertEqual([n.get(k, 0) for k in d.COUNTS], [len(names)] + [len(names) - 1] * 2 + [0, 0, 1, 0])

    def test_a_skipped_row_keeps_the_round_from_passing(self):
        jobs = linux_round(self.dir, self.meta)
        for aside in (DOM[:1], DOM[1:2], DOM[30:31], DOM[-1:], DOM):
            for plain in (True, False):
                log(self.dir, self.meta, "dom", tap(DOM, aside=aside, plain=plain))
                seal(self.dir, self.meta, jobs)
                code, out, err = self.judge()
                self.assertEqual((code, out.count("| skipped |")), (1, len(aside)), err)
                self.assertIn(f"| dom:{aside[0]} | skipped |", out)
        for lane, group in [("chrome", "delivery"), ("msedge", "layout")]:
            meta = {**self.meta, "lane": lane}
            log(self.dir, meta, group, tap(TAPS[group], aside=TAPS[group][:1]))
            self.assertEqual(d.windows_report(self.dir, meta, {})["items"][-len(TAPS[group])]["result"], "skipped")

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

    def test_what_the_product_asks_is_seen_in_every_process(self):
        """The observer itself, on small stand-ins that call the outside with the expressions of the pinned product."""
        files = {"workers/tasks/publication/tasks.py": """
                class OutboxPublisher:
                    def __init__(self, publisher):
                        self.publisher = publisher

                    def _deliver(self, event):
                        try:
                            self.publisher.publish(event)
                        except TimeoutError:
                            pass
                        lookup_fn = getattr(self.publisher, "lookup", None)
                        if lookup_fn(event["event_id"]) == "confirmed_not_sent":
                            self.publisher.publish(event)
                """, "workers/tasks/legendflow_delivery/tasks.py": """
                class OutboxPublisher:
                    def __init__(self, publisher):
                        self.publisher = publisher

                    def _deliver(self, event):
                        if self.publisher.publish(event) != "accepted":
                            self.publisher.lookup(event["event_id"])
                """, "modules/legendflow_delivery/service.py": """
                class LegendflowDeliveryService:
                    def __init__(self, channel_send):
                        self.channel_send = channel_send

                    def _lookup(self, key):
                        return self.channel_send.lookup("legendflow", key)

                    def process_job(self, key):
                        self.channel_send.send("legendflow", "to", key, "digest")
                        return self._lookup(key)
                """, "tests/test_x.py": """
                import json, multiprocessing, os, sys
                from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
                from pathlib import Path
                from types import SimpleNamespace
                from unittest.mock import Mock
                import run_delivery as d
                from modules.legendflow_delivery.service import LegendflowDeliveryService as Delivery
                from workers.tasks.legendflow_delivery.tasks import OutboxPublisher as Status
                from workers.tasks.publication.tasks import OutboxPublisher as Publication

                class Port:
                    def send(self, channel, destination, idempotency_key, digest):
                        return SimpleNamespace(outcome="accepted", idempotency_key="other")

                    def lookup(self, channel, idempotency_key):
                        return SimpleNamespace(outcome="unknown", idempotency_key=idempotency_key)

                class Bus:
                    def publish(self, envelope):
                        raise TimeoutError

                    def lookup(self, event_id):
                        return "confirmed_not_sent"

                def in_a_child():
                    Delivery(Port()).process_job("child")

                def test_x():
                    Publication(Bus()).__class__  # nothing is asked yet
                    try:
                        Publication(Bus())._deliver({"event_id": "raises"})
                    except TimeoutError:
                        pass
                    Publication(Mock(**{"publish.return_value": "accepted", "lookup.return_value": "x"}))._deliver({"event_id": "mock"})
                    wrapped = Port()
                    wrapped.send, wrapped.lookup = Mock(wraps=wrapped.send), lambda *args: Port.lookup(wrapped, *args)
                    with ThreadPoolExecutor(1) as pool:
                        pool.submit(Delivery(wrapped).process_job, "thread").result()
                    Status(SimpleNamespace(publish=lambda envelope: "no", lookup=print))._deliver({"event_id": "status"})
                    # What a test does to its own fake is not what the product asks.
                    Port().send("legendflow", "to", "own", "digest")
                    wrapped.lookup("legendflow", "own")
                    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
                        pool.submit(in_a_child).result()

                if __name__ == "__main__":
                    sys.modules["test_x"] = sys.modules["__main__"]
                    directory = Path(os.environ["TRAFFIC"])
                    os.environ.pop("PYTEST_CURRENT_TEST", None)
                    d.watch_child()
                    os.environ["PYTEST_CURRENT_TEST"] = "tests/test_x.py::test_x (call)"
                    test_x()
                    rows = {f"tests/test_x.py::{name}": {} for name in ("test_x", "test_y")}
                    d.merge_traffic(directory, rows)
                    print("ROWS" + json.dumps(rows))
                """}
        for name, text in files.items():
            path = self.dir / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(text), encoding="utf8")
            # Whole packages, or an installed product would come first.
            for parent in list(path.relative_to(self.dir).parents)[:-1]:
                (self.dir / parent / "__init__.py").touch()
        for name in ("child", "traffic"):
            (self.dir / name).mkdir()
        (self.dir / "child/sitecustomize.py").write_text(d.CHILD, encoding="utf8")
        paths = os.pathsep.join(map(str, [d.HERE, self.dir, self.dir / "tests", self.dir / "child"]))
        done = subprocess.run([sys.executable, "-B", self.dir / "tests/test_x.py"], capture_output=True, text=True,
                              env=dict(os.environ, PYTHONPATH=paths, TRAFFIC=str(self.dir / "traffic")))
        self.assertEqual(done.returncode, 0, done.stderr)
        rows = json.loads(done.stdout.partition("ROWS")[2])
        seen, silent = rows.values()
        self.assertEqual(silent, dict(traffic=[], children=dict(spawned=0, watched=0)))
        calls = [(c["port"], c["op"], c["key"], c["answer"], c["thread"], c["process"]) for c in seen["traffic"]]
        self.assertEqual(calls, [
            ("M08", "publish", "raises", None, "test", 0), ("M08", "lookup", "raises", "confirmed_not_sent", "test", 0),
            ("M08", "republish", "raises", None, "test", 0), ("M08", "publish", "mock", "accepted", "test", 0),
            ("M08", "lookup", "mock", "x", "test", 0), ("M09", "send", "thread", "accepted for another key", "other", 0),
            ("M09", "lookup", "thread", "unknown", "other", 0), ("M09-status", "publish", "status", "no", "test", 0),
            # A question to something without Python code is still counted, though neither its key nor its answer is known.
            ("M09-status", "lookup", None, None, "test", 0),
            ("M09", "send", "child", "accepted for another key", "test", 1), ("M09", "lookup", "child", "unknown", "test", 1)])
        self.assertEqual({c["at"].partition(":")[0] for c in seen["traffic"]}, {"test_x", "in_a_child"})
        self.assertEqual({c["phase"] for c in seen["traffic"]}, {"call"})
        self.assertEqual(seen["children"], dict(spawned=1, watched=1))

    def test_recovery_traffic_of_every_test_is_needed(self):
        """Missing, additional, misdirected and blind sends in the PostgreSQL and recovery tests, not only in B-N01 and G18."""
        jobs = linux_round(self.dir, self.meta)
        rows = {name: d.read(self.dir / (name + ".json"))["samples"] for name in ("M08", "M09")}
        recovery = "test_ux5_postgres_recovery.py::"
        takeover = recovery + "test_pg16_outbox_takeover_and_timeout_lookup_first_and_confirmed_resend"
        restart = "test_ux5_persistent_composition.py::test_http_lookup_timeout_allows_same_command_after_restart"
        crash = "test_ux5_persistent_composition.py::test_send_raises_timeout_preserves_lookup_only_recovery"
        process = recovery + "test_unknown_outcome_after_restart_looks_up_the_original_record_before_resending"

        def first(row, op):
            return next(i for i, c in enumerate(row["traffic"]) if c["op"] == op)

        def again(op, like, answer="accepted"):
            return lambda r: r["traffic"].append(dict(r["traffic"][first(r, like)], op=op, answer=answer))
        cases = [("M08", takeover, change, reason) for change, reason in [
            (lambda r: r.update(traffic=None), "not observed"), (lambda r: r.update(traffic=[]), "expected"),
            (lambda r: r["traffic"].pop(first(r, "publish")), "expected"), (lambda r: r["traffic"].pop(), "expected"),
            (again("publish", "publish"), "published twice"), (again("republish", "publish"), "without a confirmation"),
            (lambda r: r["traffic"].insert(first(r, "republish"), r["traffic"].pop(first(r, "republish") - 1)), "without a confirmation"),
            (lambda r: r["traffic"][first(r, "republish") - 1].update(answer="not_found"), "without a confirmation"),
            (lambda r: r["traffic"][first(r, "republish")].update(key=r["traffic"][0]["key"]), "without a confirmation"),
            (lambda r: r["traffic"][first(r, "lookup")].update(key=uid(99)), "expected"), (again("lookup", "lookup"), "expected"),
            (lambda r: r["traffic"][0].update(port="M09-status"), "expected"), (lambda r: r["traffic"][0].update(key=None), "traffic"),
            (lambda r: r["traffic"][0].update(op="send"), "traffic"), (lambda r: r["traffic"][0].update(thread="other"), "expected"),
            (lambda r: r.update(pg=False), "another test")]]
        for node in (restart, crash, process):
            cases += [("M09", node, change, reason) for change, reason in [
                (lambda r: r.update(traffic=None), "not observed"), (again("send", "send"), "sent again without a refusal"),
                (lambda r: r["traffic"].pop(), "expected"), (again("lookup", "lookup"), "expected"),
                (lambda r: r["traffic"][-1].update(key=r["traffic"][-1]["key"].replace("legendflow", "email")), "expected"),
                (lambda r: r["traffic"][-1].update(answer="unknown"), "expected")]]
        # Two processes, of which one was never watched.
        cases += [("M09", process, change, reason) for change, reason in [
            (lambda r: r["children"].update(watched=r["children"]["spawned"] - 1), "process not observed"),
            (lambda r: r.update(children=dict(spawned=0, watched=0)), "traffic"), (lambda r: r.update(children=None), "not observed")]]
        # A test that asks nothing is a recorded zero, and not the same as one that nobody watched.
        silent = recovery + "test_pg16_restored_attempt_without_phase_cannot_send[retry-1]"
        silent = silent if any(silent in r["node"] for r in rows["M08"]) else "test_a.py::test_3"
        cases += [("M08", silent, lambda r: r.update(traffic=None), "not observed"),
                  ("M08", silent, lambda r: r["traffic"].append(dict(port="M08", op="publish", key=uid(1), answer="accepted", phase="call",
                                                                     at="x:1", process=0, thread="test")), "expected")]
        for name, node, change, reason in cases:
            good = next(r for r in rows[name] if r["node"].endswith(node))
            self.assertIsNone(d.step_problem(good), node)
            self.assertIn(reason, d.step_problem(changed(good, change)))
        # All the way: the row, the exit code and the report, in which None and 0 stay apart.
        node = next(r["node"] for r in rows["M08"] if r["node"].endswith(takeover))
        for change, unobserved in [(lambda r: r.update(traffic=None), 1), (again("publish", "publish"), 0)]:
            save(self.dir, self.meta, jobs, "M08", [changed(r, change) if r["node"] == node else r for r in rows["M08"]])
            seal(self.dir, self.meta, jobs)
            code, out, err = self.judge()
            self.assertEqual(code, 1, err)
            self.assertIn(f"| M08:pg:{node} | error |", out)
            report = d.read(self.dir / "receipt.json")["report"]["traffic"]
            self.assertEqual([report["groups"][g]["unobserved"] for g in ("M08", "M08:pg", "M09")], [unobserved] * 2 + [0])
            shown = next(r for r in report["rows"] if r["node"] == node)
            self.assertEqual((shown["counts"] is None, shown["stages"] is None), (unobserved == 1,) * 2)

    def test_the_table_of_traffic_names_each_test_once(self):
        known = d.expected_traffic()
        watched = {r["node"] for r in gap_rows({}) + restore_rows({})}
        self.assertTrue(all(node.startswith((d.M08 + "/", d.M09 + "/")) or node in watched for node in known))
        # G4A alone sends nothing.
        self.assertEqual({d.case_of(node) for node in watched - known.keys()}, {"g4a"})
        # Only where workers compete, or a random ID picks the message, can there be more than one outcome.
        picked = {"test_job_taken_over_before_processing_does_not_stop_the_batch", "test_only_failed_notice_redriven_for_former_recipient",
                  "test_job_taken_over_during_the_send_keeps_the_new_holders_result"}
        self.assertEqual({re.split("::|\\[", node)[1] for node, t in known.items() if len(t.either) > 1} - d.RACES, picked)
        for name in ("M08", "M08:pg", "M09", "M09:pg"):
            asked = d.expected_sums(name)
            self.assertTrue(all(least <= most for least, most in asked))
        self.assertEqual(d.expected_sums("M08")[4:8], [(0, 0)] * 4)
        self.assertEqual(d.expected_sums("M09")[1:4], [(0, 0)] * 3)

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
        for good in uc_rows(self.meta) + gap_rows(self.meta) + restore_rows(self.meta):
            case = d.case_of(good["node"])
            self.assertIsNone(d.step_problem(good), case)
            steps = [r for r in good["requests"] if "/seed/" not in r["path"]]
            changes = [lambda r: r.update(effects=None), lambda r: r.update(requests=None), lambda r: r.pop("node"),
                       lambda r: r["effects"].append(dict(op="send", key="z", line=1, seq=999, thread="other"))]
            if steps:
                changes.append(lambda r: r.update(requests=[]))
            for i in range(len(good["effects"])):
                changes += [lambda r, n=i: r["effects"].pop(n), lambda r, n=i: r["effects"].append(dict(r["effects"][n], seq=999))]
                changes += [lambda r, n=i, c=c: r["effects"][n].update(c) for c in (dict(key=""), dict(key="z"), dict(line=1))]
                changes += [lambda r, n=i, k=k, flip=flip: r["effects"][n].update({k: flip[r["effects"][n][k]]}) for k, flip in
                            [("op", dict(send="lookup", lookup="send")), ("thread", dict(test="other", other="test"))]]
            for request in steps:
                at = good["requests"].index(request)
                changes += [lambda r, at=at: r["requests"].pop(at)]
                changes += [lambda r, at=at, c=c: r["requests"][at].update(c) for c in
                            [dict(status=599), dict(actor="platform-admin"), dict(line=1), dict(path="/api/v1/deliveries/x")]]
                if request["query"]:
                    changes.append(lambda r, at=at: r["requests"][at].update(query={}))
                # Every command has its key. Those on a version name it, and each answer says whether it was a replay.
                changes += [lambda r, at=at, f=f: r["requests"][at].update({f: None}) for f in ("key", "version", "replay") if request[f]]
                if request["replay"]:
                    changes.append(lambda r, at=at: r["requests"][at].update(replay=dict(true="false", false="true")[r["requests"][at]["replay"]]))
                changes += [lambda r, at=at, f=f: r["requests"][at]["response"].pop(f) for f in request["response"]]
                for n in range(len(request["response"].get("items", []))):
                    changes += [lambda r, at=at, n=n, f=f: r["requests"][at]["response"]["items"][n].update({f: "x"})
                                for f in request["response"]["items"][n]]
            for change in changes:
                self.assertIsNotNone(d.step_problem(changed(good, change)), case)
            # The numbers themselves: a count of its own for everything, in the order in which it was written.
            events = good["requests"] + good["effects"]
            for one, other in zip(events, events[1:]):
                if "/seed/" in one.get("path", ""):
                    continue

                def swap(r, a=one["seq"], b=other["seq"]):
                    for e in r["requests"] + r["effects"]:
                        e["seq"] = {a: b, b: a}.get(e["seq"], e["seq"])
                self.assertIsNotNone(d.step_problem(changed(good, swap, renumber=False)), case)
            self.assertIsNotNone(d.step_problem(changed(good, lambda r: r["effects" if r["effects"] else "requests"][-1].update(seq=0), False)))
        # The filter itself: G2 asks for the seeded customer, G6 gets nothing but its publication.
        rows = {d.case_of(r["node"]): r for r in gap_rows(self.meta)}
        rows["g2"]["requests"][-1]["query"]["customer_id"] = uid(2)
        rows["g6"]["requests"][-1]["response"]["items"][0]["publication_id"] = uid(3)
        for case in ("g2", "g6"):
            self.assertIsNotNone(d.step_problem(rows[case]))

    def test_no_case_can_lose_all_its_keys_versions_or_replays(self):
        for good in uc_rows(self.meta) + gap_rows(self.meta):
            for field in ("key", "version", "replay"):
                if any(r[field] for r in good["requests"]):
                    self.assertIsNotNone(d.step_problem(changed(good, lambda r: [x.update({field: None}) for x in r["requests"]])),
                                         d.case_of(good["node"]) + " " + field)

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
        delivered, unknown, failed = (good["facts"][role][0] for role in ("delivered", "unknown", "failed"))
        sends = {key: [i for i, e in enumerate(good["effects"]) if (e["op"], e["key"]) == ("send", key)] for key in (delivered, unknown, failed)}
        self.assertEqual([len(found) for found in sends.values()], [1, 1, 6])
        last = sends[failed][-1]
        self.assertEqual((good["effects"][last]["line"], [e["thread"] for e in good["effects"] if e["line"] in (590, 603)]), (634, ["other"] * 2))

        def request(line, **change):
            return lambda r: r["requests"][at[line]].update(change)

        def exchange(field, *places):
            def change(r):
                one, other = (functools.reduce(lambda v, k: v[k], place, r) for place in places)
                one[field], other[field] = other[field], one[field]
            return change

        def item(line, n):
            return ("requests", at[line], "response", "items", n)

        def commands(change):
            return lambda r: [change(x) for x in r["requests"] if x["path"].endswith(("/reconciliation", "/redrive"))]
        for change in [
                commands(lambda x: x.update(version='"999"')), commands(lambda x: x.update(key="one")),
                lambda r: r["requests"].pop(at[570]), request(570, status=200),
                request(571, status=202), request(590, version='"5"'), request(603, version='"6"'), request(603, version=None),
                request(603, key=good["requests"][at[590]]["key"]), request(624, version='"2"'), request(627, version='"999"'),
                request(627, key="other"), request(627, replay="false"), request(624, replay="true"),
                request(627, response=dict(state="accepted", id="x")), request(627, response=dict(state="accepted", digest="x")),
                request(590, response=dict(state="unknown", id=uid(5), version=6)),
                request(590, response=dict(state="unknown", id=uid(7), version=7)),
                request(590, path=f"/api/v1/deliveries/{uid(3)}/reconciliation"), request(624, path=f"/api/v1/dead-letters/{uid(5)}/redrive"),
                # The failed one waits for its redrive while the delivered one is sent again, and the other mixtures of keys.
                exchange("key", ("effects", sends[delivered][0]), ("effects", last)),
                exchange("key", ("effects", sends[unknown][0]), ("effects", last)),
                lambda r: r["effects"][last].update(key=delivered), lambda r: r["effects"][last].update(key=unknown),
                lambda r: r["effects"].append(dict(r["effects"][last], seq=r["requests"][at[627]]["seq"] - 0.5, line=627)),
                # The states of two originals, at each reading of the list.
                *[exchange("state", item(line, a), item(line, b)) for line in (552, 554, 642) for a, b in [(0, 1), (0, 2)]],
                exchange("state", item(554, 1), item(554, 2)), exchange("id", item(642, 0), item(642, 1)),
                exchange("version", item(642, 0), item(642, 1)), exchange("customer_id", item(642, 0), item(642, 2)),
                lambda r: r["requests"][at[642]]["response"]["items"].pop(),
                lambda r: r["requests"][at[642]]["response"]["items"][1].update(id=uid(99)),
                # The lookup comes before the answer that rests on it.
                exchange("seq", ("effects", last - 1), ("requests", at[603])), exchange("seq", ("effects", last), ("requests", at[624])),
                *[lambda r, role=role: r["facts"].pop(role) for role in good["facts"]], lambda r: r.pop("facts"),
                lambda r: r["facts"].update(original=r["facts"]["unknown"]), lambda r: r["facts"].clear(),
                lambda r: r["facts"].update(delivered=r["facts"]["failed"], failed=r["facts"]["delivered"])]:
            self.assertIsNotNone(d.step_problem(changed(good, change)))

    def test_every_key_version_and_owner_is_compared_whole(self):
        """The third review: a key that differs only behind its IDs, a bare version, and an answer about another member."""
        good = next(r for r in uc_rows(self.meta) if "_b_n01_" in r["node"])
        at = {r["line"]: i for i, r in enumerate(good["requests"])}
        listed = good["requests"][at[554]]["response"]["items"]
        delivered, failed = (next(i for i in listed if i["id"] == good["facts"][role][1]) for role in ("delivered", "failed"))

        def email(key):
            self.assertTrue(key.endswith(":legendflow"))
            return key.removesuffix("legendflow") + "email"

        def key_of(role):
            return lambda r: r["facts"][role].__setitem__(0, email(r["facts"][role][0]))
        cases = [(good, key_of(role), role + " :") for role in ("delivered", "unknown", "failed")]
        cases += [(row, key_of("original"), "original :") for row in restore_rows(self.meta)]
        # In every place where the key goes out, also on the threads of the two reconciliations.
        for row in [good, *restore_rows(self.meta)]:
            cases += [(row, lambda r, n=n: r["effects"][n].update(key=email(r["effects"][n]["key"])), "step|replay") for n in range(len(row["effects"]))]
        self.assertEqual([e["thread"] for e in good["effects"] if e["line"] in (590, 603)], ["other"] * 2)
        # Every command on a version, whether accepted, refused or a replay.
        versioned = [r["line"] for r in good["requests"] if r["version"]]
        self.assertEqual(versioned, [571, 583, 590, 603, 624, 627])
        for line in versioned:
            number = good["requests"][at[line]]["version"].strip('"')
            for value in (number, f"W/\"{number}\"", f"'{number}'", f"\"{number}", f"\"0{number}\"", f"\" {number}\"", "*", f"\"{number}\"\""):
                cases.append((good, lambda r, n=at[line], value=value: r["requests"][n].update(version=value), "step|replay"))
        for line in (590, 603):
            for change in (dict(customer_id=delivered["customer_id"]), dict(publication_id=failed["id"]), dict(id=failed["id"]),
                           dict(customer_id=failed["customer_id"]), dict(publication_id=delivered["customer_id"])):
                cases.append((good, lambda r, n=at[line], change=change: r["requests"][n]["response"].update(change), "step|replay"))
            cases += [(good, lambda r, n=at[line], f=f: r["requests"][n]["response"].pop(f), "step|replay") for f in ("customer_id", "publication_id")]
        cases += [(good, lambda r, n=at[line]: r["requests"][n]["response"].update(code="other"), "step|replay") for line in (570, 571, 583)]
        cases += [(good, lambda r, n=at[line]: r["requests"][n]["response"].update(state="unknown"), "step|replay") for line in (571, 624, 627)]
        for row, change, reason in cases:
            self.assertIsNone(d.step_problem(row))
            self.assertRegex(d.step_problem(changed(row, change)), reason)
        jobs = linux_round(self.dir, self.meta)
        for name, part, change, case in [("M09", "_b_n01_", key_of("unknown"), "B-N01"), ("restore", "[wrong_key]", key_of("original"), "G18"),
                                         ("M09", "_b_n01_", lambda r: r["requests"][at[603]].update(version="7"), "B-N01")]:
            rows = d.read(self.dir / (name + ".json"))["samples"]
            good_rows = copy.deepcopy(rows)
            change(next(r for r in rows if part in r["node"]))
            save(self.dir, self.meta, jobs, name, rows)
            seal(self.dir, self.meta, jobs)
            code, out, err = self.judge()
            self.assertEqual(code, 1, err)
            self.assertRegex(out, rf"\| (UX5-UC-08-)?{case} \| error \|")
            save(self.dir, self.meta, jobs, name, good_rows)

    def test_the_originals_of_a_test_are_read_from_it(self):
        def member(n):
            return SimpleNamespace(id=f"id-{n}", provider_idempotency_key=f"key-{n}")
        names = dict(messages={n: member(n) for n in "abc"}, key_a="key-a", key_b="key-b", key_c="key-c")
        roles = dict(delivered=["key-a", "id-a"], unknown=["key-b", "id-b"], failed=["key-c", "id-c"])
        self.assertEqual(d.originals(names), roles)
        found = d.originals(dict(names, failed_job=SimpleNamespace(id="job")))
        self.assertEqual((found, list(found)), (dict(roles, job=["job"]), d.FACTS["B-N01"]))
        self.assertEqual(d.originals(dict(original=member("a"), key="key-a", ref="r")), dict(original=["key-a", "id-a"]))
        self.assertIsNone(d.originals(dict(key="key-a")))
        self.assertIsNone(d.originals(dict(original=member("a"))))

    def test_restore_looks_up_before_it_sends(self):
        rows = restore_rows(self.meta)
        self.assertEqual([[(e["line"], e["op"]) for e in r["effects"]] for r in rows],
                         [[(45, "send"), (62, "lookup")]] + [[(45, "send"), (62, "lookup"), (71, "lookup")]] * 3)

        def swap(field):
            def change(r):
                first, second = r["effects"][:2]
                first[field], second[field] = second[field], first[field]
            return change
        for good in rows:
            self.assertIsNone(d.step_problem(good))
            for change in [lambda r: r["effects"].reverse(), swap("seq"), swap("op"), swap("line"), lambda r: r["effects"].pop(),
                           lambda r: r["effects"][1].update(key="b"), lambda r: [e.update(key="b") for e in r["effects"]],
                           lambda r: r["effects"][1].update(seq=0), lambda r: r["effects"].append(dict(r["effects"][0], seq=9)),
                           lambda r: r["requests"].append(dict(seq=9)), lambda r: r.pop("facts"),
                           *[lambda r, n=n, value=value: r["facts"]["original"].__setitem__(n, value) for n in (0, 1) for value in (None, "", "x")],
                           lambda r: r["effects"][1].update(thread=None)]:
                self.assertIsNotNone(d.step_problem(changed(good, change, renumber=False)))

    def test_swapped_originals_keep_the_round_from_passing(self):
        jobs = linux_round(self.dir, self.meta)
        good = {name: d.read(self.dir / (name + ".json"))["samples"] for name in ("M09", "restore")}

        def row(rows, part):
            return next(r for r in rows if part in r["node"])

        def keys(rows):
            effects = row(rows, "_b_n01_")["effects"]
            effects[0]["key"], effects[-1]["key"] = effects[-1]["key"], effects[0]["key"]

        def states(rows):
            first, second = row(rows, "_b_n01_")["requests"][-1]["response"]["items"][:2]
            first["state"], second["state"] = second["state"], first["state"]

        def bare(part):
            return lambda rows: [r.update(version=None, key=None, replay=None) for r in row(rows, part)["requests"]]

        def order(rows):
            first, second = row(rows, "[original]")["effects"]
            first["seq"], second["seq"] = second["seq"], first["seq"]
        for name, change, case in [("M09", keys, "B-N01"), ("M09", states, "B-N01"), ("M09", bare("_b_e01_"), "B-E01"),
                                   ("M09", bare("_c_n01_"), "C-N01"), ("restore", order, "G18")]:
            rows = copy.deepcopy(good[name])
            change(rows)
            save(self.dir, self.meta, jobs, name, rows)
            seal(self.dir, self.meta, jobs)
            code, out, err = self.judge()
            self.assertEqual(code, 1, err)
            self.assertRegex(out, rf"\| (UX5-UC-08-)?{case} \| error \|")
            save(self.dir, self.meta, jobs, name, good[name])

    def test_probes_are_listed_at_the_cases_they_check(self):
        gaps = {case: gaps for case, (_, _, gaps) in d.COVERAGE.items()}
        self.assertEqual((gaps["A-E02"], gaps["B-E01"], gaps["B-N01"]), ([], ["g4b", "g4c"], ["g3", "g4c", "g18"]))
        self.assertEqual({g for listed in gaps.values() for g in listed}, {*d.GAPS, "g18"})
        states = {state for listed, _, _ in d.COVERAGE.values() for state in listed}
        self.assertEqual(len(states), 8)
        self.assertTrue(states <= {name.partition("-")[2] for name in d.BROWSER})

    def test_browser_rows_are_those_of_the_collector(self):
        code = "import(process.argv[1]).then(m => console.log(JSON.stringify(m.names.map(n => [n, m.specs[n].missing?.owner ?? null]))))"
        out = subprocess.check_output(["node", "-e", code, (d.HERE / "delivery.mjs").as_uri()], text=True, encoding="utf8")
        self.assertEqual(json.loads(out), [[name, d.NO_ENTRY.get(name)] for name in d.BROWSER])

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
            above, below = stop("delivery" if name == "delivery" else "delivery-monitor-layout", line, error, kind)
            entry, = d.tap_items("x", f"{above}not ok 1 - {name}\n{below}1..1\n")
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
                     "| G4B | error |", d.UNKNOWN, "| G18 | error |  | ValueError: order of the record |"]:
            self.assertIn(text, out)
        self.assertIn("| G8 | failed |", out)
        self.assertEqual(err, "")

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

    def test_only_postgres_16_is_evidence(self):
        """Another server is no red row beside the others. Its M08 and M09 are those of another round."""
        jobs = linux_round(self.dir, self.meta)
        for version in ["postgres (PostgreSQL) 17.2\n", "postgres (PostgreSQL) 15.16.1\n", "PostgreSQL) 16.9\n", ""]:
            log(self.dir, self.meta, "pg16", version)
            seal(self.dir, self.meta, jobs)
            code, _, err = self.judge()
            self.assertEqual((code, err), (2, "linux: UNTRUSTED ValueError: pg16: another version\n"))

    def test_the_rows_alone_say_whether_a_lane_passed(self):
        """Whatever else ends a group red has a row of its own, so the exit code needs no second list."""
        green = linux_round(self.dir, self.meta)
        texts = {p.name: p.read_bytes() for p in self.dir.iterdir()}

        def collection():
            data = d.read(self.dir / "restore.json")
            data.update(exit=2, samples=[], collection=[dict(type="ImportError", message="x", raised="conftest.py:1")])
            jobs["restore"]["exit"] = 2
            d.write(self.dir / "restore.json", data)
            log(self.dir, self.meta, "restore", "")

        def killed():
            jobs["gaps"]["exit"] = -9
            (self.dir / "gaps.json").unlink()

        def pg():
            jobs["pg16"]["exit"] = None
            for name in ("M08", "M09"):
                del jobs[name]
                for end in (".json", ".log"):
                    (self.dir / (name + end)).unlink()
        for change, rows in [(collection, ["restore:collect | error", "G18 | not_run"]), (killed, ["G1 | not_run", "G9 | not_run"]),
                             (pg, ["pg16 | not_run", "UX5-UC-08-A-E02 | not_run"])]:
            for name, text in texts.items():
                (self.dir / name).write_bytes(text)
            jobs = copy.deepcopy(green)
            change()
            seal(self.dir, self.meta, jobs)
            code, out, err = self.judge()
            self.assertEqual((code, err), (1, ""))
            for row in rows:
                self.assertIn(f"| linux | {row} |", out)
            self.assertIn("| collect 退出碼 | `1` |", d.record(self.dir, self.meta))
            with self.assertRaises(ValueError):
                block = d.record(self.dir, self.meta)
                d.read_record("linux", block.split()[3], block)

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
        code, out, err = self.judge()
        self.assertEqual(code, 1, err)
        self.assertIn("| pg16 | not_run |", out)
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

    def test_a_reader_that_stops_once_leaves_no_record(self):
        """The collector reads its originals once, so no second reading can cover for the first or contradict it."""
        meta = {**self.meta, "lane": "chrome"}
        kept = self.dir.parent / (self.dir.name + ".kept")
        kept.mkdir()
        self.addCleanup(shutil.rmtree, kept)
        jobs = windows_round(kept, meta)
        red = json.dumps(dict(red=list(d.NO_ENTRY)), ensure_ascii=False)
        good, stopped = SimpleNamespace(returncode=1, stdout=red, stderr=""), SimpleNamespace(returncode=2, stdout="", stderr="reader stopped")

        def replay(directory, _, running):
            for path in kept.iterdir():
                if path.name not in ("receipt.json", "preflight.json"):
                    shutil.copyfile(path, directory / path.name)
            running.update(copy.deepcopy(jobs))
        for answers, expected in [([good], 1), ([stopped, good, good], 2), ([OSError("no node"), good, good], 2)]:
            for path in self.dir.iterdir():
                path.unlink()
            d.write(self.dir / "preflight.json", meta)
            with patch.object(d.subprocess, "run", side_effect=answers) as run:
                code, out = self.collect(meta, checkout=lambda meta: meta, run_groups=replay)
            summary = Path(str(self.dir) + ".summary")
            self.assertEqual((code, run.call_count), (expected, 1))
            self.assertEqual("<!-- evidence chrome" in out, expected == 1)
            self.assertEqual((self.dir / "collect-error.json").exists(), expected == 2)
            if expected == 2:
                self.assertIn("收證中斷", summary.read_text(encoding="utf8"))
                self.assertNotIn("<!-- evidence", summary.read_text(encoding="utf8"))
                with patch.object(d.subprocess, "run", return_value=good):
                    self.assertEqual(self.judge(["chrome"])[0], 2)
                continue
            # The control: a trusted round with red rows can be copied, and the copy says the same.
            block = re.search(r"<!-- evidence chrome (\w+) -->.*?<!-- /evidence chrome -->", out, re.S)
            self.assertEqual(d.read_record("chrome", block[1], block[0])["exit"], "1")
            summary.unlink()

    def test_the_browser_reader_must_name_its_red_rows(self):
        meta = {**self.meta, "lane": "chrome"}
        windows_round(self.dir, meta)
        red = ["S08.1-權益不符-檢查時點", "S08.2-修訂待簽", "S08.2-舊連結權益不足"]
        for code, out, trusted in [(1, json.dumps(dict(red=red)), True), (1, "", False), (1, "{}", False), (2, "", False),
                                   (0, json.dumps(dict(red=red)), False), (1, json.dumps(dict(red=red[:1])), False),
                                   (0, json.dumps(dict(red=[])), False), (-9, json.dumps(dict(red=red)), False)]:
            with patch.object(d.subprocess, "run", return_value=SimpleNamespace(returncode=code, stdout=out, stderr="")):
                if trusted:
                    self.assertEqual([i["id"] for i in d.verify(self.dir, meta) if i["result"] == "not_run"], ["browser:" + n for n in red])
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
        self.assertEqual(re.findall(r"\| browser:(\S*) \| not_run \|", out), list(d.NO_ENTRY))
        shots = record["rows"][0]["shots"]
        self.assertEqual([s.get("same") for s in shots], [None, shots[0]["file"], None])
        unmarked, copied = copy.deepcopy(record), copy.deepcopy(record)
        del unmarked["rows"][0]["shots"][1]["same"]
        copied["rows"][0]["shots"][2].update(digest=shots[0]["digest"], same=shots[0]["file"])
        self.assertIn("its earlier picture", judge(unmarked)[2])
        # The collector has to have ended by itself, with the list that the reader finds again.
        ended = json.dumps(dict(red=list(d.NO_ENTRY)), ensure_ascii=False)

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
            return self.judge(["chrome"])

        def lost(data, jobs):
            del jobs["browser"]
            data["rows"][0]["identity"]["run"] = "8"
            data["rows"][0]["shots"][0]["digest"] = "0" * 64
        self.assertEqual(end()[0], 1)
        self.assertEqual(end(ended + "\n")[0], 1)
        for body in ["", '{"red":[]}', "Error: collector stopped", ended + "\nError: collector stopped", "Error: x\n" + ended, ended * 2,
                     ended.replace("修訂待簽", "撤回完成"), json.dumps(dict(red=list(d.NO_ENTRY)[:2])), '["red"]', "null"]:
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
    rows = [dict(name=n, status="not_run", missing=dict(looked=["檢查時點"], owner=d.NO_ENTRY[n], reason="沒有入口")) if n in d.NO_ENTRY else dict(name=n, status="passed") for n in d.BROWSER]
    samples = [dict(name=n, complete=c, errors=[], client=1122, content=1391 if n == "long" else 1122,
                    left=40 if n == "long" else 0, reason=c, query=c) for c in (False, True) for n in d.SAMPLES]
    d.write(directory / "browser.json", record or dict(identity=meta, rows=rows, samples=samples))
    jobs = {g: dict(exit=1, command=[g]) for g in d.GROUPS[meta["lane"]]}
    log(directory, meta, "browser", json.dumps(dict(red=[r["name"] for r in (record or dict(rows=rows))["rows"] if r["status"] != "passed"])))
    for group, names in TAPS.items():
        if group in jobs:
            log(directory, meta, group, tap(names, dict(zip(names, STOPS[group]))))
    d.write(directory / "preflight.json", meta)
    d.write(directory / "receipt.json", dict(identity=meta, before=meta, after=meta, acceptance="not_run", jobs=jobs,
            report=d.windows_report(directory, meta, jobs), files=d.inventory(directory)))
    return jobs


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
                blocks[lane] = d.record(directory, meta)
                continue
            jobs = linux_round(directory, meta)
            rows = d.read(directory / "gaps.json")["samples"]
            for index, name in [(0, "G1"), (9, "G8")]:
                rows[index].update(broken(*d.PROBES[name][:3]))
            save(directory, meta, jobs, "gaps", rows)
            seal(directory, meta, jobs)
            d.verify(directory, meta)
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
        # Nothing can be copied from originals that cannot be read.
        tool, run, attempt, _ = (self.base, "97", "1", self.records(self.base, run="97"))
        root = self.root / "evidence"
        root.mkdir()
        for lane in d.LANES:
            (self.root / f"{tool[:7]}-{run}-{attempt}-{lane}").rename(root / lane)
        out, err = io.StringIO(), io.StringIO()
        with patch.object(d, "verify", side_effect=ValueError("artifact digest")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(d.main("record", tool, run, attempt, root), 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("UNTRUSTED ValueError: artifact digest", err.getvalue())

    def test_edited_records_are_refused(self):
        g8 = "| `G8` | failed |"
        for old, new in [(g8, "| `G8` | passed |"), ("| run | `99` |", "| run | `100` |"), (self.base, "d" * 40),
                         ("test_gaps.py:202", "test_gaps.py:203"), ("| 1391 | 1122 | 40 | 有 |", "| 1122 | 1122 | 0 | 有 |")]:
            lane = "chrome" if "1122" in old else "linux"
            self.assertIn("record digest", self.decide(self.edit(lane, (old, new), resign=False))["reason"], old)
        gaps = "| `gaps` | 1 | 11 | 11 | 9 | 2 | 0 | 0 | 0 |"
        pg8, pg9 = "| `M08:pg` | 0 | 55 | 55 | 55 | 0 | 0 | 0 | 0 |", "| `M09:pg` | 0 | 162 | 162 | 162 | 0 | 0 | 0 | 0 |"
        dom, sample = "| `dom` | 0 | 59 | 59 | 59 | 0 | 0 | 0 | 0 |", "| `short` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |\n"
        delivery, layout = "| `delivery` | 1 | 1 | 1 | 0 | 1 | 0 | 0 | 0 |", "| `layout` | 1 | 3 | 3 | 0 | 0 | 3 | 0 | 0 |"
        browser, borne = "| `browser` | 1 | 12 | 9 | 9 | 0 | 0 | 0 | 3 |", "is not borne by its facts"
        script = f"delivery.mjs` | failed | delivery.mjs:64 | {d.MISSING} | UX5-DELIVERY 更新既有測試樣本 |"
        still = f"focus` | error | delivery-monitor-layout.mjs:124 | {d.MISSING} | UX5-DELIVERY 更新既有測試樣本 |"
        for lane, changes, reason in [
                ("linux", [(g8, "| `G8` | passed |")], "disagree with its rows"),
                ("linux", [(g8, "| `G8` | passed |"), ("| `G1` | failed |", "| `G1` | passed |")], "disagree with its rows"),
                ("linux", [(gaps, gaps.replace("| 1 |", "| 0 |"))], "exited 0"),
                # The examples of the second review: how many ran, how the group ended, and what the widths bear.
                ("linux", [(gaps, gaps.replace("| 11 | 11 |", "| 11 | 5 |"))], "gaps ran another number"),
                ("linux", [(gaps, gaps.replace("| 11 | 11 |", "| 11 | 10 |"))], "gaps ran another number"),
                ("linux", [(pg9, pg9.replace("| 162 | 162 | 162 |", "| 162 | 161 | 162 |"))], "M09:pg ran another number"),
                ("linux", [(dom, dom.replace("| 59 | 59 | 59 |", "| 59 | 58 | 59 |"))], "dom ran another number"),
                ("linux", [(gaps, gaps.replace("| 1 |", "| 2 |"))], "gaps exit code"),
                ("linux", [("| `M08` | 0 |", "| `M08` | 1 |"), ("| `M08:pg` | 0 |", "| `M08:pg` | 1 |")], "no red row"),
                ("linux", [(dom, "| `dom` | 1 | 59 | 58 | 58 | 0 | 0 | 1 | 0 |")], "dom has no red row"),
                ("linux", [("| `pg16` | 0 |", "| `pg16` | 1 |")], "pg16 counts"),
                ("chrome", [(delivery, delivery.replace("| 1 | 1 | 1 |", "| 1 | 1 | 0 |"))], "delivery ran another number"),
                ("chrome", [(browser, browser.replace("| 1 |", "| 2 |"))], "browser exit code"),
                ("chrome", [(browser, browser.replace("| 1 |", "| 0 |"))], "browser exited 0"),
                ("chrome", [(browser, browser.replace("| 12 | 9 |", "| 12 | 8 |"))], "browser ran another number"),
                ("chrome", [(browser, browser.replace("| 12 | 9 |", "| 12 | 12 |"))], "browser ran another number"),
                *[("msedge", [(layout, layout.replace("| 3 | 3 |", f"| 3 | {n} |"))], "layout ran another number") for n in (0, 2)],
                ("msedge", [(layout, layout.replace("| 1 |", "| 2 |"))], "layout exit code"),
                ("msedge", [(layout, layout.replace("| 1 |", "| 0 |"))], "layout exited 0"),
                *[("msedge", [(sample, sample.replace("| 1122 | 1122 | 0 |", sizes))], borne) for sizes in
                  ("| 1391 | 1122 | 40 |", "| 1391 | 1122 | 0 |", "| - | 1122 | 0 |")],
                *[("msedge", [(sample, sample.replace("| 1122 | 1122 | 0 |", sizes))], "scrolled further") for sizes in
                  ("| 1122 | 1122 | 40 |", "| 1000 | 1122 | 0 |")],
                ("msedge", [(still, still.replace(d.MISSING, d.PRODUCT))], borne),
                ("msedge", [(still, still.replace("更新既有測試樣本", "其他"))], borne),
                ("msedge", [(still, still.replace(":124", ":120"))], borne), ("msedge", [(still, still.replace(":124", ":161"),),
                            (sample, sample.replace("無 | 無", "有 | 有"))], borne),
                ("chrome", [(script, script.replace(":64", ":71"))], borne),
                ("chrome", [(script, script.replace(d.MISSING, d.TOOL))], borne),
                ("chrome", [("| `browser:S08.1-全部成功` | passed | - | - |", f"| `browser:S08.1-全部成功` | passed | - | {d.MISSING} |")],
                 "passed with a cause"),
                *[("chrome", [("| `browser:S08.2-舊連結權益不足` | not_run | - | " + d.MISSING + " | UX5-DELIVERY |",
                               "| `browser:S08.2-舊連結權益不足` | not_run | " + rest)], borne) for rest in
                  (f"- | {d.MISSING} | x |", f"- | {d.PRODUCT} | UX5-DELIVERY |")],
                ("chrome", [("| `browser:S08.2-舊連結權益不足` | not_run | - |", "| `browser:S08.2-舊連結權益不足` | not_run | x |")], "did not stop at x"),
                ("linux", [("test_gaps.py:202 (test line 202, call)", "test_gaps.py:203 (test line 203, call)")], borne),
                ("linux", [(d.PRODUCT, d.MISSING)], borne), ("linux", [("| UX5-RESEARCH |", "| UX5-DELIVERY |")], borne),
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
                # Free text can neither explain a red round nor stand beside a green one.
                ("linux", [("| collect 退出碼 | `1` |", "| collect 退出碼 | `1` |\n| 其他問題 | `PG16` |")], "fields"),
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
                ("chrome", [("| `delivery.mjs` | 原樣 | 1122 | 1122 | 0 | 無 | 無 |", "| `delivery.mjs` | 原樣 | 1122 | 1122 | 0 | 有 | 有 |")],
                 borne),
                ("msedge", [(still, "focus` | passed | - | - | - |")], "disagree with its rows")]:
            decision = self.decide(self.edit(lane, *changes))
            self.assertFalse(decision["skip"], changes)
            self.assertIn(reason, decision["reason"], changes)
        # Less than the rule gives is no contradiction. A table that does scroll bears another cause, with its own words.
        unknown = still.replace(d.MISSING, d.UNKNOWN).replace("UX5-DELIVERY 更新既有測試樣本", "-")
        self.assertTrue(self.decide(self.edit("msedge", (still, unknown)))["skip"])
        wide = sample.replace("| 1122 | 1122 | 0 |", "| 1391 | 1122 | 0 |")
        first = f"UAT 未提供 keeps labels readable, scroll local and restores row {still}"
        decision = self.decide(self.edit("msedge", (still, unknown), (sample, wide), (first.replace(still, unknown), first)))
        self.assertTrue(decision["skip"], decision["reason"])

    def test_each_count_is_that_of_a_row(self):
        """The third review: not only how many are red, but which result each group counts, and what A-E02 and G18 make of theirs."""
        def group(name, code, *counts):
            whole = d.FIXED[name][0]
            old = f"| `{name}` | 0 | {whole} | {whole} | {whole} | 0 | 0 | 0 | 0 |"
            failed, error, skipped, waiting = counts
            passed = whole - sum(counts)
            ran = whole - skipped - waiting
            return old, f"| `{name}` | {code} | {whole} | {ran} | {passed} | {failed} | {error} | {skipped} | {waiting} |"

        def row(name, result, at):
            old = f"| `{name}` | passed | - | - | - |"
            return old, f"| `{name}` | {result} | {at} | {d.UNKNOWN} | - |"

        def added(name, result, at):
            last = "| `G18` | passed | - | - | - |"
            return last, f"{last}\n| `{name}` | {result} | {at} | {d.UNKNOWN} | - |"
        stop, setup, node = "test_x.py:7 (test line 7, call)", "conftest.py:7 (test line None, setup)", "test_a.py::test_x"
        m08, m09, pg = f"M08:{d.M08}/{node}", f"M09:{d.M09}/{node}", f"M09:pg:{d.M09}/{node}"
        ae02, module = "UX5-UC-08-A-E02", ("| `M09:pg` | 0 | 162 |", "| `M09:pg` | 1 | 162 |")
        disagree, joint = "counts disagree with its rows", "counts do not give the result"
        for changes, reason in [
                # The examples of the review.
                ([group("restore", 0, 0, 0, 1, 0), row("G18", "failed", "-")], joint),
                ([group("dom", 0, 0, 0, 1, 0), added("dom:x", "failed", "x.mjs:7")], disagree),
                ([group("M08", 0, 0, 0, 1, 0), added(m08, "failed", stop)], disagree),
                # G18 joins four runs, A-E02 two. An error comes first, then a failure, then a skip.
                ([group("restore", 1, 1, 0, 0, 0), row("G18", "failed", stop)], None),
                ([group("restore", 1, 4, 0, 0, 0), row("G18", "failed", stop)], None),
                ([group("restore", 1, 1, 1, 1, 0), row("G18", "error", setup)], None),
                ([group("restore", 1, 1, 0, 2, 0), row("G18", "failed", stop)], None),
                ([group("restore", 0, 0, 0, 2, 0), row("G18", "skipped", "-")], None),
                ([group("restore", 1, 1, 1, 0, 0), row("G18", "failed", stop)], joint),
                ([group("restore", 1, 1, 0, 0, 0), row("G18", "error", setup)], joint),
                ([group("restore", 1, 1, 0, 0, 0), row("G18", "skipped", "-")], joint),
                ([group("restore", 1, 0, 1, 0, 0), row("G18", "failed", stop)], joint),
                ([group("restore", 0, 0, 0, 1, 0), row("G18", "not_run", "-")], joint),
                ([group("restore", 1, 1, 0, 0, 0)], joint), ([row("G18", "failed", stop)], joint),
                ([group("restore", 1, 0, 0, 1, 0), row("G18", "skipped", "-")], "no red row"),
                ([group("restore", 0, 1, 0, 0, 0), row("G18", "failed", stop)], "exited 0"),
                ([group("restore", 0, 0, 0, 0, 1), row("G18", "not_run", "-")], "exited 0"),
                ([group("M09", 1, 2, 0, 0, 0), module, row(ae02, "failed", stop)], None),
                ([group("M09", 1, 1, 1, 0, 0), module, row(ae02, "error", stop)], None),
                ([group("M09", 1, 1, 1, 0, 0), module, row(ae02, "failed", stop)], joint),
                ([group("M09", 1, 3, 0, 0, 0), module, row(ae02, "failed", stop)], disagree),
                ([group("M09", 1, 2, 0, 0, 0), module, row(ae02, "failed", stop), added(m09, "failed", stop)], None),
                ([group("M09", 1, 1, 0, 1, 0), module, row(ae02, "skipped", "-"), added(m09, "failed", stop)], None),
                ([group("M09", 1, 1, 0, 1, 0), module, row(ae02, "failed", stop), added(m09, "skipped", "-")], None),
                ([group("M09", 1, 1, 0, 0, 0), module, row(ae02, "failed", stop), added(m09, "failed", stop)], joint),
                ([group("M09", 1, 1, 1, 0, 0), module, row("UX5-UC-08-A-N01", "failed", stop), added(m09, "failed", stop)], disagree),
                # A PG case is one of both groups, and any other case is one of the module only.
                ([group("M09", 1, 1, 0, 0, 0), group("M09:pg", 1, 1, 0, 0, 0), added(pg, "failed", stop)], None),
                ([group("M09", 1, 1, 0, 0, 0), group("M09:pg", 1, 1, 0, 0, 0), added(m09, "failed", stop)], disagree),
                ([group("M09", 1, 1, 0, 0, 0), module, added(pg, "failed", stop)], disagree),
                ([group("M09", 1, 0, 1, 0, 0), group("M09:pg", 1, 1, 0, 0, 0), added(pg, "error", setup)], "exceeds its module"),
                ([group("M08", 1, 1, 0, 0, 0), ("| `M08:pg` | 0 | 55 |", "| `M08:pg` | 1 | 55 |"), added(m08, "failed", stop)], None),
                ([group("dom", 1, 1, 0, 1, 0), added("dom:x", "failed", "x.mjs:7"), added("dom:y", "skipped", "-")], None),
                ([group("dom", 1, 1, 0, 1, 0), added("dom:x", "failed", "x.mjs:7"), added("dom:y", "failed", "x.mjs:7")], disagree),
                ([group("dom", 1, 1, 0, 0, 0), added("dom:x", "error", "x.mjs:7")], disagree),
                # Where it stopped has to be a place in which that result can come about.
                *[([group("restore", 1, 1, 0, 0, 0), row("G18", "failed", at)], "did not stop at") for at in ("-", setup, "x", "test_x.py:7")],
                *[([group("restore", 1, 0, 1, 0, 0), row("G18", "error", at)], "did not stop at") for at in ("-", "x")],
                ([group("restore", 0, 0, 0, 1, 0), row("G18", "skipped", stop)], "did not stop at"),
                ([group("dom", 1, 1, 0, 0, 0), added("dom:x", "failed", stop)], "did not stop at")]:
            decision = self.decide(self.edit("linux", *changes))
            self.assertEqual(decision["skip"], reason is None, (changes, decision["reason"]))
            self.assertIn(reason or "", decision["reason"], changes)

    def test_the_traffic_of_a_record_is_that_of_the_pinned_tests(self):
        lines = {cells[1].strip(" `"): cells for cells in (line.split("|") for line in self.blocks["linux"].partition("| 送查 |")[2].splitlines()[2:])
                 if len(cells) > 3}
        self.assertEqual(list(lines), ["M08", "M08:pg", "M09", "M09:pg"])
        self.assertTrue(self.decide(self.readme())["skip"])
        for name, cells in lines.items():
            old = "|".join(cells)
            for n in range(2, len(cells) - 1):
                for value in (str(int(cells[n]) + 1000), "-", *(["0"] if int(cells[n]) else [])):
                    new = "|".join([*cells[:n], f" {value} ", *cells[n + 1:]])
                    decision = self.decide(self.edit("linux", (old, new)))
                    # More spawned processes than tests that spawn some is no contradiction.
                    if decision["skip"]:
                        self.assertEqual((n, value != "0", name), (len(cells) - 2, True, name.partition(":")[0]))
                    else:
                        self.assertIn("linux: ", decision["reason"])
            self.assertFalse(self.decide(self.edit("linux", (old + "\n", "")))["skip"])

    def test_record_shows_counts_and_measurements(self):
        linux, chrome, edge = (self.blocks[lane] for lane in d.LANES)
        for text in ["| `M08` | 0 | 240 | 240 | 240 | 0 | 0 | 0 | 0 |", "| `M08:pg` | 0 | 55 | 55 | 55 | 0 | 0 | 0 | 0 |",
                     "| `dom` | 0 | 59 | 59 | 59 | 0 | 0 | 0 | 0 |", "| `pg16` | 0 | - |", "| collect 退出碼 | `1` |",
                     "| `G1` | failed | test_gaps.py:43 (test line 43, call) | " + d.MISSING + " | UX5-RESEARCH |"]:
            self.assertIn(text, linux)
        for text in ["| `layout` | 1 | 3 | 3 | 0 | 0 | 3 | 0 | 0 |", "| `browser` | 1 | 12 | 9 | 9 | 0 | 0 | 0 | 3 |",
                     "| `browser:S08.2-舊連結權益不足` | not_run | - | " + d.MISSING + " | UX5-DELIVERY |",
                     "| `long` | 補齊 | 1391 | 1122 | 40 | 有 | 有 |"]:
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
