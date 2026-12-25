"""Offline only. The exported product test uses ASGI TestClient, never a listening server."""
from contextlib import redirect_stdout
from copy import deepcopy
from functools import cache
import io
import json
import struct
import zlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import inspect_receipt as check
import run_windows as runner


def exercise_product():
    from fastapi.testclient import TestClient
    from longhao_platform.synthetic_seed import Seeder
    from longhao_platform.synthetic_world import existing_world

    app, seed, audit = runner.build_fixture()
    with TestClient(app) as client:
        health = client.get("/health/ready")
        check.require(health.status_code == 200 and health.json()["provider_mode"] == "synthetic" and
                      health.json()["loaded_modules"] == 14 and health.json()["environment"] == "test", "not ready")
        s = Seeder(client, existing_world(app.state.runtime))
        for name, action, version, state in (
            ("recoverable", "query_original", 2, "succeeded"),
            ("move", "query_original", 1, "unknown"),
            ("target", "query_original", 1, "unknown"),
            ("target", "handoff", 2, "unknown"),
        ):
            path = runner.QUEUE + "/" + seed[name]
            current = s.call(runner.ROLE, "GET", path + "?kind=delivery")
            check.require(current.etag == f'"{version}"', "wrong precondition")
            body = {"action": action}
            if action == "handoff":
                body.update(reason="provider_confirmation_required")
            response = s.call(runner.ROLE, "POST", path + "/actions?kind=delivery",
                              body, etag=current.etag, expect=(200,))
            check.require(response.body["state"] == state, "wrong action result")
            if name == "target" and version == 1:
                observation = response.body["last_lookup"]
            if action == "handoff":
                check.require(response.body["last_lookup"] == observation, "lookup lost")
                s.call(runner.ROLE, "POST", path + "/actions?kind=delivery",
                       body, etag=response.etag, expect=(409,))
    final = audit()
    check.require(final["ids"] == seed["ids"][:-1] and final["sends"] == seed["sends"] == 13
                  and final["lookups"] == [seed[n] for n in ("recoverable", "move", "target")]
                  and final["cases"]["target"]["role"] == "delivery_operator"
                  and [a for a, _ in final["cases"]["target"]["timeline"]] == ["query_original", "handoff"]
                  and final["failures"] == 0, "wrong final audit")


class ProductTests(unittest.TestCase):
    def test_fixed_history(self):
        self.assertEqual(check.verify_binding(), check.PRODUCT)

    def test_rejects_wrong_pr_commits_parent_or_tree(self):
        for key in check.PRODUCT:
            with self.subTest(key=key), self.assertRaises(ValueError):
                check.verify_binding(product=dict(check.PRODUCT, **{key: 120 if key == "pr" else "a" * 40}))

    def test_missing_object_is_offline_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            subprocess.run(["git", "init", "-q", temp], check=True)
            # Install only the real squash commit. C is absent and must not be fetched.
            raw = subprocess.check_output(["git", "cat-file", "commit", check.PRODUCT["merge"]], cwd=check.ROOT)
            subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--stdin"],
                           cwd=temp, input=raw, stdout=subprocess.DEVNULL, check=True)
            with self.assertRaisesRegex(ValueError, "missing"):
                check.verify_binding(Path(temp))

    def test_real_export_and_synthetic_provider(self):
        with tempfile.TemporaryDirectory() as temp:
            product = Path(temp) / "product"
            self.assertEqual(runner.export_product(product), 1192)
            self.assertFalse((product / "tools/ux4-f20-focus").exists())
            with self.assertRaises(FileExistsError):
                runner.export_product(product)
            subprocess.run([sys.executable, "-B", "-c", "from test_runner import exercise_product; exercise_product()"],
                           cwd=product, env=runner.fixture_env(product), timeout=300, check=True)


@cache
def sample_png(width):
    # A blank test image exercises PNG container checks, never visual review.
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, 900, 8, 0, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(bytes(900 * (width + 1)))) + chunk(b"IEND", b""))


def sample_capture(folder, extents=([20, 0],)):
    """Synthetic files only, in a disposable directory. No Windows inference.

    One table extent per probed width, the last one also applies to the return."""
    ids = [f"00000000-0000-0000-0000-{i:012d}" for i in range(13)]
    move, target, recoverable = ids[-3:]
    seed = dict(ids=ids, target=target, move=move, recoverable=recoverable, sends=13, lookups=35,
                setup=dict(id=recoverable, action="query_original", status=200, correlation="setup"))
    audit = dict(ids=ids[:-1], sends=13, failures=0, lookups=[recoverable, move, target], cases={})
    browser = dict(node="v22.23.5", edge="140.0.0.1", platform="win32", channel="msedge", headed=True,
                   playwright="1.59.1", origin="http://127.0.0.1:54321", posted=[])
    report = dict(schema=check.SCHEMA, product=dict(check.PRODUCT), tool_sha=check.tool_revision(), stage="closed",
                  outcome="smoke_only", acceptance="pending", blobs=1192, windows_executed=True,
                  inner_scroll=check.INNER_OBSERVED if any(extents[-1]) else check.INNER_MISSING,
                  started="2026-01-01T00:00:00+00:00", exits=dict.fromkeys(check.STEPS, 0),
                  environment=dict(system="Windows", os_version="10", python="3.12.3", node=browser["node"], npm="10.0.0"))
    events = {}

    def event(name, key=None, **props):
        events[key or name] = dict(event=name, utc="2026-01-01T00:00:01.000Z", ms=len(events) + 1, **props)

    def state(name, kind, rows, uid=None, active="", **props):
        tag = {"search": "INPUT", "heading": "H2", "loading": "P"}.get(kind, "BUTTON")
        scroll = name.startswith("scroll-")
        width = check.WIDTHS[len(extents) - 1] if scroll else 1440
        extent = extents[-1] if scroll else extents[0]
        focus = dict(id=check.row_id(active) if active else "", tag=tag, kind=kind, visible=True, ring=True,
                     rect=[20, 30, 25, 35])
        event(name, focus=focus, filters=["delivery", "unknown"], query="", rows=rows, detail=uid,
              selected=check.row_id(uid) if uid in rows else None, inner=([3, 0] if scroll and any(extent) else [0, 0]) if rows else None,
              extent=extent if rows else None, viewport=[width, 900], outer=[0, 500], **props)
        if name in check.IMAGES:
            (folder / f"{name}.png").write_bytes(sample_png(width))

    state("queue", "other", ids)
    cases = ["recoverable", "move", "target", "target"]
    for label, case in zip(("vanish", "move", "lookup", "handoff"), cases):
        uid = seed[case]
        before = ids if label == "vanish" else ids[:-1]
        version = 2 if label in ("vanish", "handoff") else 1
        action = "handoff" if label == "handoff" else "query_original"
        request = dict(id=uid, action=action, keyHash=check.digest(label.encode()), etag=f'"{version}"')
        if label == "handoff":
            request.update(reason="provider_confirmation_required")
        browser["posted"].append(request)
        if label == "lookup":
            state("original-open", "row", before, active=uid)
        if label == "handoff":
            state("original-detail", "back", ids[:-1], target)
            state("original-close", "row", ids[:-1], active=target)
            state("second-open", "row", ids[:-1], active=target)
        state(label + "-enter", action, before, uid)
        keys = [{"key": k, "shift": k == "Tab", "from": "", "tag": "BUTTON", "trusted": True, "ms": i}
                for i, k in enumerate(("Enter", "Tab"))]
        state(label + "-shift", "row", before, uid, before[-1], keydowns=keys)
        event(label + "-post", id=uid, status=200, replayed="false")
        state(label + "-loading", "loading", [])
        if label == "move":
            state("move-again", "search", [])
        kind = {"vanish": "heading", "move": "search"}.get(label, "row")
        timeline = []
        if label in ("vanish", "handoff"):
            timeline.append(["query_original", "setup" if label == "vanish" else "lookup"])
        timeline.append([action, label])
        value = dict(id=uid, state="succeeded" if label == "vanish" else "unknown",
                     role="delivery_operator" if label == "handoff" else None,
                     lookup="lookup" if label == "handoff" else label, timeline=timeline)
        audit["cases"][case] = value
        state(label + "-ready", kind, ids[:-1], uid, target if kind == "row" else "",
              version=version + 1, observation=value["state"], displayed=True, listStatus=200, detailStatus=200, **value)
    state("second-detail", "back", ids[:-1], target)
    state("second-close", "row", ids[:-1], active=target)
    for width, extent in zip(check.WIDTHS, extents):
        event("layout", f"layout-{width}", width=width, extent=extent)
    state("scroll-open", "row", ids[:-1], active=target)
    state("scroll-detail", "back", ids[:-1], target)
    state("scroll-close", "row", ids[:-1], active=target)
    runner.save(folder / "seed.json", seed)
    runner.save(folder / "provider.json", audit)
    runner.save(folder / "browser.json", browser)
    write_events(folder, events)
    return report, events


def write_events(folder, events):
    (folder / "events.jsonl").write_bytes(b"".join(json.dumps(e).encode() + b"\n" for e in events.values()))


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.report, self.events = sample_capture(self.folder)
        self.sha = runner.seal(self.folder, self.report)

    def reject_resealed(self):
        checksum = runner.seal(self.folder, self.report)
        with self.assertRaises(ValueError):
            check.inspect(self.folder, checksum)

    def test_complete_sample_requires_independent_digest(self):
        self.assertEqual(check.inspect(self.folder, self.sha)["acceptance"], "pending")
        with self.assertRaisesRegex(ValueError, "independent"):
            check.inspect(self.folder, "a" * 64)
        with (self.folder / "receipt.json").open("ab") as file:
            file.write(b" ")
        with self.assertRaisesRegex(ValueError, "independent"):
            check.inspect(self.folder, self.sha)

    def test_wrong_binding_tool_environment_or_unexecuted(self):
        for data in (dict(product=dict(check.PRODUCT, parent="a" * 40)), dict(tool_sha="a" * 40),
                     dict(acceptance="accepted"), dict(windows_executed=False), dict(outcome="failed"),
                     dict(outcome="not_executed"), dict(exits={"browser": 1}),
                     dict(environment=dict(self.report["environment"], system="Linux"))):
            with self.subTest(field=list(data)):
                with patch.dict(self.report, data):
                    self.reject_resealed()

    def test_missing_image_even_if_omitted_from_manifest(self):
        (self.folder / "handoff-ready.png").unlink()
        self.reject_resealed()

    def test_digest_mismatch_and_corrupt_png(self):
        image = self.folder / "lookup-shift.png"
        image.write_bytes(image.read_bytes()[:-5])
        with self.assertRaisesRegex(ValueError, "digest"):
            check.inspect(self.folder, self.sha)
        self.reject_resealed()

    def test_modified_manifest(self):
        (self.folder / "manifest.sha256").write_text("unexpected")
        with self.assertRaisesRegex(ValueError, "manifest"):
            check.inspect(self.folder, self.sha)

    def test_lost_focus_wrong_order_or_scroll(self):
        for name, changes in [
            ("lookup-ready", {"focus": dict(self.events["lookup-ready"]["focus"], tag="BODY")}),
            ("handoff-ready", {"focus": dict(self.events["handoff-ready"]["focus"], visible=False)}),
            ("lookup-shift", {"keydowns": list(reversed(self.events["lookup-shift"]["keydowns"]))}),
            ("lookup-shift", {"ms": self.events["lookup-post"]["ms"] + 1}),
            ("lookup-shift", {"focus": dict(self.events["lookup-shift"]["focus"], id="")}),
            ("handoff-post", {"replayed": "true"}), ("handoff-post", {"status": 412}),
            ("move-again", {"rows": ["premature"]}), ("move-ready", {"focus": self.events["lookup-ready"]["focus"]}),
            ("vanish-ready", {"rows": self.events["queue"]["rows"]}), ("handoff-ready", {"lookup": "other"}),
            ("lookup-ready", {"displayed": False}), ("original-close", {"filters": ["", ""]}),
            ("scroll-detail", {"inner": [0, 0]}),
            ("scroll-close", {"inner": [0, 0]}), ("scroll-close", {"outer": [0, 100]}),
            ("original-close", {"focus": self.events["vanish-shift"]["focus"]}),
        ]:
            with self.subTest(name=name, field=list(changes)):
                altered = deepcopy(self.events)
                altered[name].update(changes)
                write_events(self.folder, altered)
                self.reject_resealed()

    def sample(self, extents):
        self.report, self.events = sample_capture(self.folder, extents)

    def reject_altered(self, reason, changes):
        """changes maps event keys to new fields, or to None to drop the event."""
        altered = deepcopy(self.events)
        for key, fields in changes.items():
            if fields is None:
                del altered[key]
            else:
                altered[key].update(fields)
        write_events(self.folder, altered)
        checksum = runner.seal(self.folder, self.report)
        with self.assertRaisesRegex(ValueError, reason):
            check.inspect(self.folder, checksum)
        self.assertEqual(check.main([str(self.folder), "--sha256", checksum]), 1)
        write_events(self.folder, self.events)

    def test_no_overflow_is_reported_as_missing_evidence(self):
        self.sample([[0, 0]] * 6)
        checksum = runner.seal(self.folder, self.report)
        report = check.inspect(self.folder, checksum)
        self.assertEqual((report["inner_scroll"], report["outcome"], report["acceptance"]),
                         ("evidence_missing", "smoke_only", "pending"))
        with redirect_stdout(io.StringIO()) as console:
            self.assertEqual(check.main([str(self.folder), "--sha256", checksum]), 0)
        self.assertIn("inner_scroll=evidence_missing", console.getvalue())
        self.assertIn("acceptance=pending", console.getvalue())

    def test_overflow_at_first_or_last_width_is_observed(self):
        for extents in ([[20, 0]], [[0, 0]] * 5 + [[20, 0]]):
            with self.subTest(widths=len(extents)):
                self.sample(extents)
                checksum = runner.seal(self.folder, self.report)
                self.assertEqual(check.inspect(self.folder, checksum)["inner_scroll"], "observed")

    def test_unmeasured_or_reordered_widths(self):
        self.sample([[0, 0]] * 6)
        for width in check.WIDTHS:
            with self.subTest(dropped=width):
                self.reject_altered("layout probes|unmeasured widths", {f"layout-{width}": None})
        self.reject_altered("layout probes", {f"layout-{w}": None for w in check.WIDTHS})
        self.reject_altered("layout probes", {"layout-390": {"width": 360}, "layout-360": {"width": 390}})
        self.reject_altered("layout probes", {"layout-360": {"width": 390}})
        self.reject_altered("layout probes", {"layout-800": {"extent": None}})
        # Overflow at an earlier width must end the probes there.
        self.reject_altered("layout probes", {"layout-480": {"extent": [20, 0]}})
        # Stopping early without overflow, with the viewport and images to match.
        self.sample([[0, 0]] * 5)
        self.reject_altered("unmeasured widths", {})

    def test_absent_or_forged_inner_scroll_label(self):
        for extents in ([[0, 0]] * 6, [[20, 0]]):
            self.sample(extents)
            actual = self.report.pop("inner_scroll")
            self.reject_altered("label", {})
            for label in {"observed", "evidence_missing", None, "", True} - {actual}:
                with self.subTest(actual=actual, label=label), patch.dict(self.report, inner_scroll=label):
                    self.reject_altered("label", {})

    def test_overflow_still_requires_inner_scroll_and_return(self):
        for extents in ([[20, 0]], [[0, 0]] * 5 + [[20, 0]]):
            self.sample(extents)
            stages = ("scroll-open", "scroll-detail", "scroll-close")
            with self.subTest(widths=len(extents)):
                self.reject_altered("no real inner scroll", {n: {"inner": [0, 0]} for n in stages})
                self.reject_altered("inner scroll not restored", {"scroll-close": {"inner": [4.5, 0]}})
                # Neither the label nor zeroed snapshots can hide a measured overflow.
                self.report["inner_scroll"] = check.INNER_MISSING
                self.reject_altered("no real inner scroll", {n: {"inner": [0, 0], "extent": [0, 0]} for n in stages})

    def test_missing_inner_scroll_keeps_other_return_checks(self):
        self.sample([[0, 0]] * 6)
        focus = self.events["scroll-close"]["focus"]
        rows = self.events["scroll-close"]["rows"]
        for name, fields, reason in [
            ("scroll-open", {"inner": [3, 0]}, "contradicts"), ("scroll-detail", {"inner": [0, 1]}, "contradicts"),
            ("scroll-close", {"extent": [20, 0]}, "contradicts"), ("original-open", {"extent": [20, 0]}, "contradicts"),
            ("scroll-close", {"inner": None}, "contradicts"),
            ("scroll-open", {"outer": [0, 0]}, "missing scroll"), ("scroll-close", {"outer": [0, 0]}, "missing scroll"),
            ("scroll-close", {"outer": [0, 501.5]}, "outer scroll"), ("scroll-close", {"outer": [2, 500]}, "outer scroll"),
            ("original-close", {"outer": [0, 100]}, "outer scroll"), ("second-close", {"outer": [0, 100]}, "outer scroll"),
            ("scroll-close", {"focus": dict(focus, visible=False)}, "focus"),
            ("scroll-close", {"focus": dict(focus, ring=False)}, "focus"),
            ("scroll-close", {"focus": dict(focus, tag="BODY")}, "focus"),
            ("scroll-close", {"focus": dict(focus, id=self.events["move-shift"]["selected"])}, "focus"),
            ("scroll-close", {"rows": rows[:-1]}, "wrong queue"), ("scroll-close", {"detail": rows[-1]}, "stale"),
            ("scroll-close", {"filters": ["", ""]}, "filters"), ("scroll-close", {"query": "x"}, "filters"),
            ("lookup-ready", {"state": "succeeded"}, "observation"), ("handoff-ready", {"lookup": "other"}, "observation"),
            ("handoff-post", {"replayed": "true"}, "wrong response"),
        ]:
            with self.subTest(name=name, fields=list(fields)):
                self.reject_altered(reason, {name: fields})

    def test_duplicate_post_and_resend(self):
        for file, key in (("browser.json", "posted"), ("provider.json", "sends")):
            path = self.folder / file
            original = path.read_bytes()
            item = check.read(path)
            if key == "posted":
                item[key].append(item[key][-1])
            else:
                item[key] += 1
            runner.save(path, item)
            self.reject_resealed()
            path.write_bytes(original)


class RunTests(unittest.TestCase):
    def test_not_executed_preserves_new_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "unexecuted"
            with patch.object(runner, "capture") as capture:
                self.assertEqual(runner.collect(output, False), 1)
                capture.assert_not_called()
            raw = (output / "receipt.json").read_bytes()
            self.assertEqual(json.loads(raw)["outcome"], "not_executed")
            self.assertEqual(check.main([str(output), "--sha256", check.digest(raw)]), 1)
            with self.assertRaises(FileExistsError):
                runner.collect(output, False)
            self.assertEqual((output / "receipt.json").read_bytes(), raw)

    def test_partial_browser_failure_retains_files(self):
        def fail(product, output, report):
            report["stage"] = "browser"
            runner.save(output / "browser.json", {"edge": "test"})
            (output / "events.jsonl").write_bytes(b"{}\n")
            raise RuntimeError("test interruption")

        with tempfile.TemporaryDirectory() as temp, patch.object(runner.sys, "platform", "win32"), \
                patch.object(runner.platform, "system", return_value="Windows"), \
                patch.object(runner.shutil, "which", return_value="test"), \
                patch.object(runner, "export_product", return_value=1192), patch.object(runner, "capture", fail):
            output = Path(temp) / "partial"
            self.assertEqual(runner.collect(output, True), 1)
            receipt = check.read(output / "receipt.json")
            self.assertNotIn("inner_scroll", receipt)
            self.assertEqual((receipt["outcome"], receipt["stage"], receipt["acceptance"]),
                             ("failed", "browser", "pending"))
            manifest = (output / "manifest.sha256").read_bytes()
            self.assertEqual(check.digest(manifest), receipt["manifest_sha256"])
            for name in ("browser.json", "events.jsonl", "failure.txt"):
                self.assertIn(f"{check.digest((output / name).read_bytes())}  {name}".encode(), manifest)

    def test_collector_labels_receipt_from_events(self):
        for extents, status in (([[0, 0]] * 6, "evidence_missing"), ([[20, 0]], "observed")):
            def finish(product, output, report):
                sample, _ = sample_capture(output, extents)
                report.update({key: sample[key] for key in ("started", "environment", "exits")})

            with self.subTest(status=status), tempfile.TemporaryDirectory() as temp, \
                    patch.object(runner.sys, "platform", "win32"), \
                    patch.object(runner.platform, "system", return_value="Windows"), \
                    patch.object(runner.shutil, "which", return_value="test"), \
                    patch.object(runner, "export_product", return_value=1192), \
                    patch.object(runner, "capture", finish), redirect_stdout(io.StringIO()) as console:
                output = Path(temp) / "complete"
                self.assertEqual(runner.collect(output, True), 0)
                receipt = check.read(output / "receipt.json")
                self.assertEqual((receipt["inner_scroll"], receipt["acceptance"]), (status, "pending"))
                checksum = check.digest((output / "receipt.json").read_bytes())
                self.assertEqual(check.main([str(output), "--sha256", checksum]), 0)
                self.assertEqual(console.getvalue().count(f"inner_scroll={status}"), 2)


if __name__ == "__main__":
    unittest.main()
