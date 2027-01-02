"""Offline tests of the receipt: binding, inventory, digests and counterexamples. No browser is started."""
from contextlib import redirect_stdout
from functools import cache
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

import run_subscription as runner

FOLDER = "layout-" + runner.PRODUCT
REPO = Path(os.getenv("PRODUCT_ROOT", runner.HERE.parents[1]))


def node(command):
    return json.loads(subprocess.run(["node", runner.DRIVER, command], stdout=subprocess.PIPE, check=True).stdout)


PLAN = node("plan")


@cache
def raster(width, height, seed):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    pixels = seed.to_bytes(4, "big").rjust(width * 3 + 1, b"\0") + bytes((width * 3 + 1) * (height - 1))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(pixels, 1)) + chunk(b"IEND", b""))


real_png = runner.png


@cache
def checked(data, width, height):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "image.png"
        path.write_bytes(data)
        try:
            real_png(path, width, height)
        except (ValueError, struct.error, zlib.error) as exc:
            return exc
    return None


def cached_png(path, width, height):
    """The same check as the runner, once for each distinct image."""
    if (fault := checked(path.read_bytes(), width, height)) is not None:
        raise fault


def observation(want, state, width, height):
    """What the page would report if it showed exactly what the plan asks for."""
    controls = {}
    def put(key, **more):
        kind, name = key.split(":", 1)
        controls.setdefault(key, dict(kind=kind, name=name, enabled=True, checked=None, value=None)).update(more)
    for key, value in want["controls"].items():
        if value != "absent":
            put(key, enabled=value)
    for key, value in want["values"].items():
        put(key, value=value)
    for key in want["checked"]:
        put(key, checked=True)
    text = " ".join(want["texts"])
    return dict(texts=[dict(text=t, exposed=True) for t in want["texts"]], text=text, page=text, controls=list(controls.values()),
                blocking=want.get("blocking", []), route=state["route"], role=state["as"], language="zh-TW", lang="zh-Hant",
                zone="Asia/Taipei", viewport=[width, height, 1], width=[width, width])


def tap(marks=("", "")):
    """The shape Node 22 prints for this file, including its skip directive."""
    lines = ["TAP version 13"]
    for number, ((width, height), mark) in enumerate(zip(runner.SIZES, marks), 1):
        name = runner.CASE.format(width, height)
        word = "not ok" if mark == "fail" else "ok"
        lines += ["# Subtest: " + name, f"{word} {number} - {name}" + (" # SKIP needs hosted Chrome" if mark == "skip" else ""), "  ---", "  duration_ms: 1.5"]
        if mark == "fail":
            lines += ["  error: |-", "    the drawer must not scroll sideways"]
        lines += ["  ..."]
        # A failing case still prints what it had measured until then.
        done = dict(skip=0, fail=6).get(mark, 13)
        lines += [f"# {image} {width}x{height} page {width}/{width}" for image in runner.IMAGES[:done]]
    return "\n".join([*lines, "1..2", "# tests 2", "# suites 0", f"# pass {marks.count('')}", f"# fail {marks.count('fail')}", "# cancelled 0",
                      f"# skipped {marks.count('skip')}", "# todo 0", "# duration_ms 9", ""])


class Receipt(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(patch.object(runner, "png", cached_png))
        self.meta = runner.identity(runner.PRODUCT, "a" * 40, "42", "1")
        self.driver = dict(meta=self.meta, layout_exit=0, states_exit=0, builds=["b" * 64] * 3, error="")
        self.write("run", self.meta)
        self.write("driver", self.driver)
        self.write("browser", dict(meta=self.meta, os="win32", channel="chrome", executable="chrome.exe", version="143.0.7499.170"))
        (self.root / "layout.tap").write_text(tap(), encoding="utf-8")
        (self.root / FOLDER).mkdir()
        seed = 0
        for width, height in runner.SIZES:
            for image in runner.IMAGES:
                seed += 1
                (self.root / FOLDER / f"{image}-{width}.png").write_bytes(raster(width, height, seed))
        self.traces = {}
        for width, height in runner.SIZES:
            for name, state in PLAN.items():
                key = f"{name}-{width}"
                shots = []
                for want in state["shots"]:
                    seed += 1
                    file = f"{key}-{want['name']}.png"
                    (self.root / file).write_bytes(raster(width, height, seed))
                    shots.append(dict(name=want["name"], file=file, sha256=runner.digest(self.root / file),
                                      **observation(want, state, width, height)))
                self.traces[key] = dict(id=name, size=f"{width}x{height}", meta=self.meta, steps=state["steps"], errors=[],
                                        toolErrors=[], mismatch="", shots=shots, calls=state["calls"])
                self.write(key, self.traces[key])
        self.console = self.seal()

    def write(self, name, data):
        (self.root / (name + ".json")).write_bytes(runner.encoded(data))

    def seal(self):
        raw, page = runner.package(self.root, self.meta)
        (self.root / "report.md").write_bytes(page)
        (self.root / "receipt.json").write_bytes(raw)
        return sha256(raw).hexdigest()

    def verify(self, expected=None, meta=None):
        with redirect_stdout(io.StringIO()):
            return runner.verify(self.root, meta or self.meta, expected or self.console)

    def rejected(self, pattern):
        """Neither the sealed receipt nor a freshly sealed one may accept the changed evidence."""
        with self.assertRaises(ValueError):
            self.verify()
        receipt = self.verify(self.seal())
        self.assertEqual((receipt["tool_check"], receipt["product_verdict"]), ("failed", "not_judged"))
        self.assertEqual(runner.verdict(receipt), 2)
        self.assertRegex(" ".join(receipt["errors"]), pattern)
        return receipt

    def test_complete_evidence_lists_13_layout_images_and_13_states_per_size(self):
        receipt = self.verify()
        self.assertEqual((receipt["tool_check"], receipt["product_verdict"], receipt["errors"]), ("passed", "passed", []))
        self.assertEqual(receipt["counts"], dict(layout=dict(passed=2, failed=0, not_run=0, tool_error=0),
                                                 states=dict(passed=26, failed=0, not_run=0, tool_error=0)))
        images = [image for row in receipt["layout"] for image in row["images"]]
        self.assertEqual([len(row["images"]) for row in receipt["layout"]], [13, 13])
        self.assertEqual(len({image["sha256"] for image in images}), 26)
        self.assertTrue(all(receipt["files"][image["file"]] == image["sha256"] for image in images))
        self.assertEqual(receipt["meta"], self.meta)
        for size in ("1440x900", "1280x800"):
            rows = [row for row in receipt["states"] if row["size"] == size]
            self.assertEqual([row["id"] for row in rows], list(PLAN))
            for row in rows:
                self.assertTrue(row["checks"] and all(row["checks"].values()))
                self.assertIn(row["key"] + ".json", receipt["files"])
                self.assertTrue(row["shots"])
                for shot in row["shots"]:
                    self.assertEqual(shot["sha256"], receipt["files"][shot["file"]])

    # ---- mixed versions
    def test_product_is_fixed_and_every_sha_is_complete(self):
        old_product = "23ea2716f75d9005f353707b8cdbd6fbc7df1f28"
        for product, tool, run, attempt in ((old_product, "a" * 40, "42", "1"), ("b" * 40, "a" * 40, "42", "1"),
                                            (runner.PRODUCT[:12], "a" * 40, "42", "1"),
                                            (runner.PRODUCT, "HEAD", "42", "1"), (runner.PRODUCT, runner.PRODUCT, "42", "1"),
                                            (runner.PRODUCT, "a" * 40, "0", "1"), (runner.PRODUCT, "a" * 40, "42", "")):
            with self.assertRaises(ValueError):
                runner.identity(product, tool, run, attempt)

    def test_evidence_of_another_product_tool_run_or_attempt(self):
        for key, value in dict(product="c" * 40, tool="c" * 40, run="43", attempt="2").items():
            other = {**self.meta, key: value}
            with self.subTest(key), self.assertRaisesRegex(ValueError, "mismatch"):
                self.verify(meta=other)
            for name, data in (("driver", self.driver), ("browser", runner.read(self.root / "browser.json")), ("denied-1280", self.traces["denied-1280"])):
                with self.subTest(key + " in " + name):
                    self.write(name, {**data, "meta": other})
                    with self.assertRaisesRegex(ValueError, "binding|target"):
                        self.seal()
                    self.write(name, data)

    def test_images_in_a_folder_of_another_product(self):
        old_folder = "layout-23ea2716f75d9005f353707b8cdbd6fbc7df1f28"
        (self.root / FOLDER).rename(self.root / old_folder)
        with self.assertRaisesRegex(ValueError, "file type"):
            self.seal()
        (self.root / old_folder).rename(self.root / ("layout-" + "c" * 40))
        with self.assertRaisesRegex(ValueError, "file type"):
            self.seal()

    def test_a_rebuild_between_the_two_collections(self):
        self.write("driver", {**self.driver, "builds": ["b" * 64, "b" * 64, "c" * 64]})
        self.rejected("不是同一份建置")

    def test_another_browser_or_system(self):
        browser = runner.read(self.root / "browser.json")
        for change in (dict(executable="msedge.exe"), dict(os="linux"), dict(channel="msedge"), dict(version="143")):
            self.write("browser", {**browser, **change})
            with self.subTest(change), self.assertRaisesRegex(ValueError, "browser target"):
                self.seal()

    # ---- missing, duplicate and damaged images
    def test_a_missing_image(self):
        for name in (FOLDER + "/S04.2-denied-1280.png", "denied-1440-denied.png", "denied-1280-denied.png"):
            data = (self.root / name).read_bytes()
            (self.root / name).unlink()
            with self.subTest(name):
                self.rejected("缺圖 " + re.escape(name))
            (self.root / name).write_bytes(data)
            self.console = self.seal()

    def test_a_duplicate_image(self):
        first = (self.root / FOLDER / "S04.1-1440.png").read_bytes()
        for name in (FOLDER + "/S04.3-1440.png", "refund-1440-timeline.png"):
            data = (self.root / name).read_bytes()
            (self.root / name).write_bytes(first)
            with self.subTest(name):
                self.rejected("重複圖")
            (self.root / name).write_bytes(data)
            self.console = self.seal()

    def test_two_states_cannot_claim_one_layout_image(self):
        for width, height in runner.SIZES:
            with self.subTest(size=f"{width}x{height}"):
                shared = f"{FOLDER}/S04.2-denied-{width}.png"
                denied_key = f"denied-{width}"
                denied_orig = json.loads(json.dumps(self.traces[denied_key]))
                denied_file = denied_orig["shots"][0]["file"]
                denied_bytes = (self.root / denied_file).read_bytes()
                (self.root / denied_file).unlink()
                denied_mod = json.loads(json.dumps(denied_orig))
                denied_mod["shots"][0].update(file=shared, sha256=runner.digest(self.root / shared))
                self.write(denied_key, denied_mod)
                self.console = self.seal()
                good = self.verify()
                self.assertEqual((good["tool_check"], good["product_verdict"], runner.verdict(good)), ("passed", "passed", 0))

                undecided_key = f"undecided-{width}"
                undecided_orig = json.loads(json.dumps(self.traces[undecided_key]))
                undecided_file = undecided_orig["shots"][0]["file"]
                undecided_bytes = (self.root / undecided_file).read_bytes()
                (self.root / undecided_file).unlink()
                undecided_mod = json.loads(json.dumps(undecided_orig))
                undecided_mod["shots"][0].update(file=shared, sha256=runner.digest(self.root / shared))
                self.write(undecided_key, undecided_mod)
                receipt = self.rejected("圖名")
                by_key = {row["key"]: row for row in receipt["states"]}
                self.assertEqual(by_key[denied_key]["status"], "passed")
                self.assertEqual(by_key[undecided_key]["status"], "tool_error")

                # Restore for next size.
                (self.root / denied_file).write_bytes(denied_bytes)
                self.write(denied_key, denied_orig)
                (self.root / undecided_file).write_bytes(undecided_bytes)
                self.write(undecided_key, undecided_orig)
                self.console = self.seal()

    def test_a_state_cannot_use_the_smaller_layout_image(self):
        trace = self.traces["denied-1440"]
        (self.root / trace["shots"][0]["file"]).unlink()
        small = FOLDER + "/S04.2-denied-1280.png"
        trace["shots"][0].update(file=small, sha256=runner.digest(self.root / small))
        self.write("denied-1440", trace)
        self.rejected("圖名")

    def test_a_digest_that_does_not_match(self):
        (self.root / "denied-1440-denied.png").write_bytes(raster(1440, 900, 9999))
        self.rejected("摘要不符 denied-1440-denied.png")

    def test_wrong_size_and_damaged_png(self):
        path = self.root / FOLDER / "S04.1-1440.png"
        good = path.read_bytes()
        for bad in (raster(1280, 800, 8888), good[:-1], good[:60] + b"bad" + good[63:], b"", b"\x89PNG\r\n\x1a\n"):
            path.write_bytes(bad)
            with self.subTest(len(bad)):
                self.rejected("PNG")

    def test_an_unbound_image_or_file(self):
        (self.root / "extra-shot.png").write_bytes(raster(1440, 900, 7777))
        self.rejected("未綁定截圖")
        (self.root / "extra-shot.png").unlink()
        (self.root / "notes.txt").write_text("PASS")
        with self.assertRaisesRegex(ValueError, "unexpected file"):
            self.seal()

    # ---- the product's own test
    def layout(self, marks, code):
        (self.root / "layout.tap").write_text(tap(marks), encoding="utf-8")
        self.write("driver", {**self.driver, "layout_exit": code})
        return self.verify(self.seal())

    def test_a_skip_is_never_a_pass(self):
        for image in (self.root / FOLDER).glob("*-1280.png"):
            image.unlink()
        receipt = self.layout(("", "skip"), 0)
        self.assertEqual([row["status"] for row in receipt["layout"]], ["passed", "not_run"])
        self.assertEqual((receipt["tool_check"], receipt["product_verdict"]), ("passed", "incomplete"))
        self.assertEqual(runner.verdict(receipt), 1)

    def test_a_product_failure_is_kept_apart_from_the_tool(self):
        for image in list((self.root / FOLDER).glob("S04.3*-1280.png")):
            image.unlink()
        receipt = self.layout(("", "fail"), 1)
        self.assertEqual((receipt["tool_check"], receipt["product_verdict"]), ("passed", "failed"))
        self.assertEqual(receipt["layout"][1]["reason"], "the drawer must not scroll sideways")
        self.assertEqual([image["fault"] is None for image in receipt["layout"][1]["images"]].count(False), 7)

    def test_tap_that_disagrees_with_the_exit_code_or_its_own_counts(self):
        whole = tap()
        for text, code in ((whole, 1), (tap(("", "fail")), 0), ("", 0), (whole.replace("# pass 2", "# pass 1"), 0),
                           (whole.replace("1..2", "1..1"), 0), (whole.replace("ok 2 - ", "ok 2 - other "), 0),
                           (whole.replace("# S04.3 1440x900 page 1440/1440\n", ""), 0),
                           (whole.replace("# S04.3 1440x900 page 1440/1440", "# S04.3 1440x900 page 1600/1440"), 0)):
            (self.root / "layout.tap").write_text(text, encoding="utf-8")
            self.write("driver", {**self.driver, "layout_exit": code})
            with self.subTest(text[-90:], code=code):
                receipt = self.verify(self.seal())
                self.assertEqual((receipt["tool_check"], receipt["product_verdict"]), ("failed", "not_judged"))

    def test_the_layout_tap_is_required(self):
        (self.root / "layout.tap").unlink()
        self.rejected("TAP")

    # ---- states
    def test_a_state_without_an_observation_is_not_run(self):
        (self.root / "refund-1440.json").unlink()
        (self.root / "refund-1440-timeline.png").unlink()
        receipt = self.verify(self.seal())
        self.assertEqual(receipt["product_verdict"], "incomplete")
        self.assertEqual(runner.verdict(receipt), 1)
        self.assertEqual(receipt["counts"]["states"]["passed"], 25)
        self.assertEqual([(row["id"], row["reason"]) for row in receipt["states"] if row["status"] == "not_run"], [("refund", "沒有此狀態的觀察")])

    def test_a_failed_state_keeps_its_steps_and_cannot_be_edited_to_pass(self):
        trace = self.traces["denied-1440"]
        trace["shots"][0]["controls"] = []
        self.write("denied-1440", trace)
        console = self.seal()
        receipt = self.verify(console)
        self.assertEqual((receipt["tool_check"], receipt["product_verdict"]), ("passed", "failed"))
        self.assertIn("重現 S04.2 無權限", (self.root / "report.md").read_text(encoding="utf-8"))
        row = next(row for row in receipt["states"] if row["id"] == "denied")
        self.assertEqual((row["status"], row["steps"]), ("failed", PLAN["denied"]["steps"]))
        row.update(status="passed", reason="")
        self.write("receipt", receipt)
        with self.assertRaisesRegex(ValueError, "receipt differs"):
            self.verify(runner.digest(self.root / "receipt.json"))

    def test_missing_assertion_steps_or_http_cannot_pass(self):
        trace = self.traces["denied-1280"]
        self.assertEqual(trace["calls"][-1]["status"], 200)
        self.assertTrue(trace["calls"][-1]["path"].endswith("/company-acceptance"))
        for change in (dict(steps=[]), dict(calls=trace["calls"][:-1]), dict(calls=[]),
                       dict(calls=[trace["calls"][0], {**trace["calls"][1], "response": None}]),
                       dict(shots=[{**trace["shots"][0], "texts": []}])):
            with self.subTest(change=list(change)):
                self.write("denied-1280", {**trace, **change})
                receipt = self.verify(self.seal())
                self.assertEqual(runner.verdict(receipt), 1)
                self.assertEqual([row["key"] for row in receipt["states"] if row["status"] == "failed"], ["denied-1280"])
        self.write("denied-1280", trace)
        receipt = self.verify(self.seal())
        receipt["states"][-1]["checks"].popitem()
        self.write("receipt", receipt)
        with self.assertRaisesRegex(ValueError, "receipt differs"):
            self.verify(runner.digest(self.root / "receipt.json"))

    def test_capacity_rejects_affirmative_promise_in_none_and_later_and_retains_originals(self):
        promises = {
            "none": "公司可提供您申辦的服務，服務自約定條件完成後開始。",
            "later": "公司可提供您申辦的服務，服務自 2099年2月1日 上午9:00（臺北） 起。",
        }
        for width, height in runner.SIZES:
            key = f"capacity-{width}"
            original = json.loads(json.dumps(self.traces[key]))
            for shot_name, promise in promises.items():
                for mode in ("both", "text_only"):
                    with self.subTest(size=f"{width}x{height}", shot=shot_name, mode=mode):
                        trace = json.loads(json.dumps(original))
                        shot = next(item for item in trace["shots"] if item["name"] == shot_name)
                        shot["text"] += " " + promise
                        if mode == "both":
                            shot["page"] += " " + promise
                        self.write(key, trace)
                        receipt = self.verify(self.seal())
                        self.assertEqual((receipt["tool_check"], receipt["product_verdict"]), ("passed", "failed"))
                        self.assertEqual(runner.verdict(receipt), 1)
                        self.assertEqual([row["key"] for row in receipt["states"] if row["status"] == "failed"], [key])
                        self.assertEqual(receipt["counts"]["states"]["passed"], 25)
                        self.assertEqual(receipt["counts"]["layout"]["passed"], 2)
                        self.assertIn(key + ".json", receipt["files"])
                        for saved_shot in trace["shots"]:
                            self.assertIn(saved_shot["file"], receipt["files"])
                        self.assertIn(f"重現 S04.2 暫無合格容量 {width}x{height}", (self.root / "report.md").read_text(encoding="utf-8"))
            self.write(key, original)
            restored = self.verify(self.seal())
            self.assertEqual((restored["tool_check"], restored["product_verdict"]), ("passed", "passed"))
            self.assertEqual(runner.verdict(restored), 0)

    def test_capacity_rejects_post_side_effect_and_broken_consented(self):
        for width, height in runner.SIZES:
            key = f"capacity-{width}"
            original = json.loads(json.dumps(self.traces[key]))
            with self.subTest(size=f"{width}x{height}", case="post"):
                trace = json.loads(json.dumps(original))
                trace["calls"].append(dict(method="POST", path="/api/v1/applications/00000000-0000-4000-8000-000000000001/company-acceptance", status=200))
                self.write(key, trace)
                receipt = self.verify(self.seal())
                self.assertEqual((receipt["tool_check"], receipt["product_verdict"]), ("passed", "failed"))
                self.assertEqual(runner.verdict(receipt), 1)
                self.assertIn("沒有送出命令", next(row for row in receipt["states"] if row["key"] == key)["reason"])
            for case, mutate in (
                ("disabled_button", lambda s: next(c for c in s["controls"] if c["kind"] == "button" and c["name"] == "確認承接").update(enabled=False)),
                ("empty_consent", lambda s: next(c for c in s["controls"] if c["kind"] == "text" and c["name"].startswith("客戶同意新起始的證據 ID")).update(value="")),
                ("wrong_consent", lambda s: next(c for c in s["controls"] if c["kind"] == "text" and c["name"].startswith("客戶同意新起始的證據 ID")).update(value="bad-id")),
                ("blocked_leaked", lambda s: s.update(text=s["text"] + " " + runner.CAPACITY_BLOCKED, page=s["page"] + " " + runner.CAPACITY_BLOCKED)),
                ("unexposed_notice", lambda s: s["texts"][0].update(exposed=False)),
            ):
                with self.subTest(size=f"{width}x{height}", case=case):
                    trace = json.loads(json.dumps(original))
                    consented = next(item for item in trace["shots"] if item["name"] == "consented")
                    mutate(consented)
                    self.write(key, trace)
                    receipt = self.verify(self.seal())
                    self.assertEqual((receipt["tool_check"], receipt["product_verdict"]), ("passed", "failed"))
                    self.assertEqual(runner.verdict(receipt), 1)
                    self.assertEqual([row["key"] for row in receipt["states"] if row["status"] == "failed"], [key])
            self.write(key, original)
            self.console = self.seal()

    def test_python_evaluator_rejects_deleted_capacity_assertions_even_if_js_passes(self):
        good_rows = runner.evaluate(self.traces, self.meta)
        # (a) Deleted capacity assertion check while JS reports passed.
        missing_check = json.loads(json.dumps(good_rows))
        cap_row = next(row for row in missing_check if row["key"] == "capacity-1440")
        cap_row["checks"].pop("none：沒有「公司可提供您申辦的服務」")
        with patch.object(runner.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(missing_check).encode())):
            with self.assertRaisesRegex(ValueError, "capacity affirmative promise"):
                runner.evaluate(self.traces, self.meta)
        # (b) Underlying trace contains affirmative promise in none/later while JS claims passed.
        for shot_name in ("none", "later"):
            traces = json.loads(json.dumps(self.traces))
            shot = next(item for item in traces["capacity-1440"]["shots"] if item["name"] == shot_name)
            shot["text"] += " 公司可提供您申辦的服務"
            shot["page"] += " 公司可提供您申辦的服務"
            with patch.object(runner.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(good_rows).encode())):
                with self.assertRaisesRegex(ValueError, "capacity affirmative promise"):
                    runner.evaluate(traces, self.meta)
        # (c) Underlying trace contains a POST call while JS claims passed.
        traces = json.loads(json.dumps(self.traces))
        traces["capacity-1440"]["calls"].append(dict(method="POST", path="/api/v1/x", status=200))
        with patch.object(runner.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(good_rows).encode())):
            with self.assertRaisesRegex(ValueError, "unexpected write command"):
                runner.evaluate(traces, self.meta)

    def test_capacity_preview_mismatch_and_extra_promise_rejected_even_when_texts_untouched(self):
        extra = "服務自 2099年3月1日 上午9:00（臺北） 起。"
        good_rows = runner.evaluate(self.traces, self.meta)
        for width, height in runner.SIZES:
            key = f"capacity-{width}"
            original = json.loads(json.dumps(self.traces[key]))
            for shot_name in ("none", "later"):
                for mode, mutate in (
                    ("replace_both", lambda s: s.update(
                        text=s["text"].replace(runner.CAPACITY_BLOCKED, extra),
                        page=s["page"].replace(runner.CAPACITY_BLOCKED, extra),
                    )),
                    ("append_both", lambda s: s.update(
                        text=s["text"] + " " + extra,
                        page=s["page"] + " " + extra,
                    )),
                ):
                    with self.subTest(size=f"{width}x{height}", shot=shot_name, mode=mode):
                        trace = json.loads(json.dumps(original))
                        shot = next(item for item in trace["shots"] if item["name"] == shot_name)
                        mutate(shot)
                        self.write(key, trace)
                        receipt = self.verify(self.seal())
                        self.assertEqual((receipt["tool_check"], receipt["product_verdict"]), ("passed", "failed"))
                        self.assertEqual(runner.verdict(receipt), 1)
                        self.assertEqual([row["key"] for row in receipt["states"] if row["status"] == "failed"], [key])
                        tampered = {**self.traces, key: trace}
                        with patch.object(runner.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(good_rows).encode())):
                            with self.assertRaises(ValueError):
                                runner.evaluate(tampered, self.meta)
            for mode, mutate in (
                ("replace_date_both", lambda s: s.update(
                    text=s["text"].replace("2099年2月1日", "2099年3月1日"),
                    page=s["page"].replace("2099年2月1日", "2099年3月1日"),
                )),
                ("append_extra_text", lambda s: s.update(text=s["text"] + " " + extra)),
                ("append_extra_page", lambda s: s.update(page=s["page"] + " " + extra)),
                ("append_generic_promise", lambda s: s.update(
                    text=s["text"] + " 服務自約定條件完成後開始。",
                    page=s["page"] + " 服務自約定條件完成後開始。",
                )),
            ):
                with self.subTest(size=f"{width}x{height}", shot="consented", mode=mode):
                    trace = json.loads(json.dumps(original))
                    consented = next(item for item in trace["shots"] if item["name"] == "consented")
                    mutate(consented)
                    self.write(key, trace)
                    receipt = self.verify(self.seal())
                    self.assertEqual((receipt["tool_check"], receipt["product_verdict"]), ("passed", "failed"))
                    self.assertEqual(runner.verdict(receipt), 1)
                    self.assertEqual([row["key"] for row in receipt["states"] if row["status"] == "failed"], [key])
                    tampered = {**self.traces, key: trace}
                    with patch.object(runner.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(good_rows).encode())):
                        with self.assertRaises(ValueError):
                            runner.evaluate(tampered, self.meta)
            self.write(key, original)
            self.console = self.seal()

    def test_capacity_check_passed_rejects_every_deleted_assertion_and_raw_mutation(self):
        good_rows = {row["key"]: row for row in runner.evaluate(self.traces, self.meta)}
        good_list = list(good_rows.values())
        for width, height in runner.SIZES:
            key = f"capacity-{width}"
            row = good_rows[key]
            trace = self.traces[key]
            self.assertEqual(len(row["checks"]), 49)
            runner.check_capacity_passed(row, trace)
            # Exhaustively delete each single assertion key (mirrors line 422).
            for check_key in list(row["checks"]):
                with self.subTest(size=f"{width}x{height}", dropped=check_key):
                    mutated_row = json.loads(json.dumps(row))
                    mutated_row["checks"].pop(check_key)
                    with self.assertRaises(ValueError):
                        runner.check_capacity_passed(mutated_row, trace)
                    mutated_rows = [mutated_row if item["key"] == key else item for item in good_list]
                    with patch.object(runner.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(mutated_rows).encode())):
                        with self.assertRaises(ValueError):
                            runner.evaluate(self.traces, self.meta)
            # Raw trace mutations while JS claims passed.
            raw_mutations = [
                ("none_radio_unchecked", lambda t: next(c for c in t["shots"][0]["controls"] if c["kind"] == "radio" and c["name"] == runner.CAPACITY_NONE_LABEL).update(checked=False)),
                ("later_radio_unchecked", lambda t: next(c for c in t["shots"][1]["controls"] if c["kind"] == "radio" and c["name"] == runner.CAPACITY_LATER_LABEL).update(checked=False)),
                ("consented_radio_unchecked", lambda t: next(c for c in t["shots"][2]["controls"] if c["kind"] == "radio" and c["name"] == runner.CAPACITY_LATER_LABEL).update(checked=False)),
                ("return_radio_disabled", lambda t: next(c for c in t["shots"][0]["controls"] if c["kind"] == "radio" and c["name"] == "退回補正").update(enabled=False)),
                ("reject_radio_disabled", lambda t: next(c for c in t["shots"][0]["controls"] if c["kind"] == "radio" and c["name"] == "不承接").update(enabled=False)),
                ("none_warning_removed", lambda t: t["shots"][0].update(text=t["shots"][0]["text"].replace(runner.CAPACITY_NONE_WARNING, ""))),
                ("none_label_removed", lambda t: t["shots"][0].update(page=t["shots"][0]["page"].replace(runner.CAPACITY_NONE_LABEL, ""))),
                ("later_label_unexposed", lambda t: next(x for x in t["shots"][1]["texts"] if x["text"] == runner.CAPACITY_LATER_LABEL).update(exposed=False)),
                ("consented_label_removed", lambda t: t["shots"][2].update(text=t["shots"][2]["text"].replace(runner.CAPACITY_CONSENT_LABEL, ""))),
                ("bad_viewport", lambda t: t["shots"][0].update(viewport=[999, height, 1])),
                ("bad_language", lambda t: t["shots"][1].update(language="en-US")),
                ("bad_role", lambda t: t["shots"][2].update(role="contract-operator")),
                ("bad_route", lambda t: t["shots"][0].update(route="/contracts/x")),
                ("horizontal_scroll", lambda t: t["shots"][1].update(width=[width + 10, width])),
                ("steps_tampered", lambda t: t["steps"].pop()),
                ("page_error", lambda t: t["errors"].append("TypeError")),
                ("extra_api", lambda t: t["calls"].append(dict(method="GET", path="/api/v1/extra", status=200, response={}))),
            ]
            for label, mutate in raw_mutations:
                with self.subTest(size=f"{width}x{height}", raw=label):
                    mutated_trace = json.loads(json.dumps(trace))
                    mutate(mutated_trace)
                    with self.assertRaises(ValueError):
                        runner.check_capacity_passed(row, mutated_trace)
                    with patch.object(runner.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(good_list).encode())):
                        with self.assertRaises(ValueError):
                            runner.evaluate({**self.traces, key: mutated_trace}, self.meta)

    def test_shot_binding_missing_invalid_cross_size_and_cross_state_rejected(self):
        for width, height in runner.SIZES:
            other_width = 1280 if width == 1440 else 1440
            key = f"capacity-{width}"
            original = json.loads(json.dumps(self.traces[key]))
            for label, mutate in (
                ("del_file", lambda s: s.pop("file")),
                ("del_sha256", lambda s: s.pop("sha256")),
                ("bad_sha256", lambda s: s.update(sha256="not-a-digest")),
                ("other_size_file", lambda s: s.update(file=f"capacity-{other_width}-none.png")),
                ("other_state_file", lambda s: s.update(file=f"denied-{width}-denied.png")),
            ):
                with self.subTest(size=f"{width}x{height}", case=label):
                    trace = json.loads(json.dumps(original))
                    mutate(trace["shots"][0])
                    self.write(key, trace)
                    self.rejected("圖名|缺圖名|無效摘要")
            self.write(key, original)
            self.console = self.seal()

            # Positive checks: same-size layout image and same-state dedup still pass.
            denied_key = f"denied-{width}"
            denied_orig = json.loads(json.dumps(self.traces[denied_key]))
            denied_file = denied_orig["shots"][0]["file"]
            denied_bytes = (self.root / denied_file).read_bytes()
            shared = f"{FOLDER}/S04.2-denied-{width}.png"
            (self.root / denied_file).unlink()
            denied_mod = json.loads(json.dumps(denied_orig))
            denied_mod["shots"][0].update(file=shared, sha256=runner.digest(self.root / shared))
            self.write(denied_key, denied_mod)

            undecided_key = f"undecided-{width}"
            undecided_orig = json.loads(json.dumps(self.traces[undecided_key]))
            undecided_file = undecided_orig["shots"][1]["file"]
            undecided_bytes = (self.root / undecided_file).read_bytes()
            (self.root / undecided_file).unlink()
            undecided_mod = json.loads(json.dumps(undecided_orig))
            undecided_mod["shots"][1].update(file=undecided_orig["shots"][0]["file"], sha256=undecided_orig["shots"][0]["sha256"])
            self.write(undecided_key, undecided_mod)

            receipt = self.verify(self.seal())
            self.assertEqual((receipt["tool_check"], receipt["product_verdict"], runner.verdict(receipt)), ("passed", "passed", 0))

            # Restore for next iteration.
            (self.root / denied_file).write_bytes(denied_bytes)
            self.write(denied_key, denied_orig)
            (self.root / undecided_file).write_bytes(undecided_bytes)
            self.write(undecided_key, undecided_orig)
            self.console = self.seal()

    def test_semantic_layout_and_dedup_compatibility_and_capacity_independence(self):
        good_rows = runner.evaluate(self.traces, self.meta)
        for width, height in runner.SIZES:
            key = f"capacity-{width}"
            original = json.loads(json.dumps(self.traces[key]))
            shot_files = [s["file"] for s in original["shots"]]
            shot_bytes = {f: (self.root / f).read_bytes() for f in shot_files}
            termination = f"{FOLDER}/S04.3-termination-{width}.png"
            term_sha = runner.digest(self.root / termination)
            denied_layout = f"{FOLDER}/S04.2-denied-{width}.png"
            denied_sha = runner.digest(self.root / denied_layout)
            s042_layout = f"{FOLDER}/S04.2-{width}.png"
            s042_sha = runner.digest(self.root / s042_layout)

            def restore():
                for f, data in shot_bytes.items():
                    (self.root / f).write_bytes(data)
                self.write(key, original)
                self.console = self.seal()

            def assert_rejected_both_and_independent(trace, target_file_to_remove, pattern):
                if target_file_to_remove is not None:
                    (self.root / target_file_to_remove).unlink(missing_ok=True)
                self.write(key, trace)
                # (1) Formal runner.evaluate() must reject as tool_error.
                ev_rows = runner.evaluate({**self.traces, key: trace}, self.meta)
                cap_row = next(r for r in ev_rows if r["key"] == key)
                self.assertEqual(cap_row["status"], "tool_error")
                # (2) Formal runner.summarize() / verify() must reject.
                receipt = self.rejected(pattern)
                self.assertEqual(next(r for r in receipt["states"] if r["key"] == key)["status"], "tool_error")
                # (3) Python independent check must reject even if JS subprocess claims passed.
                with patch.object(runner.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(good_rows).encode())):
                    with self.assertRaises(ValueError):
                        runner.evaluate({**self.traces, key: trace}, self.meta)
                restore()

            # Codex2 #800 Round-2 Repro #1: consented -> S04.3-termination-{w}.png
            with self.subTest(size=f"{width}x{height}", case="repro1_termination"):
                t = json.loads(json.dumps(original))
                t["shots"][2].update(file=termination, sha256=term_sha)
                assert_rejected_both_and_independent(t, shot_files[2], "圖名")

            # Codex2 #800 Round-2 Repro #2: consented -> none file & sha256
            with self.subTest(size=f"{width}x{height}", case="repro2_consented_uses_none"):
                t = json.loads(json.dumps(original))
                t["shots"][2].update(file=t["shots"][0]["file"], sha256=t["shots"][0]["sha256"])
                assert_rejected_both_and_independent(t, shot_files[2], "不相容共圖")

            # Mutual reuse: later -> none, consented -> later
            for src_idx, dst_idx, label in ((0, 1, "later_uses_none"), (1, 2, "consented_uses_later")):
                with self.subTest(size=f"{width}x{height}", case=label):
                    t = json.loads(json.dumps(original))
                    t["shots"][dst_idx].update(file=t["shots"][src_idx]["file"], sha256=t["shots"][src_idx]["sha256"])
                    assert_rejected_both_and_independent(t, shot_files[dst_idx], "不相容共圖")

            # Wrong layout image for none/later
            for idx, layout_file, layout_sha, label in (
                (0, denied_layout, denied_sha, "none_uses_denied_layout"),
                (1, s042_layout, s042_sha, "later_uses_s042_layout"),
            ):
                with self.subTest(size=f"{width}x{height}", case=label):
                    t = json.loads(json.dumps(original))
                    t["shots"][idx].update(file=layout_file, sha256=layout_sha)
                    assert_rejected_both_and_independent(t, shot_files[idx], "圖名")

            # Duplicate PNG bytes under consented's own filename
            with self.subTest(size=f"{width}x{height}", case="consented_duplicate_bytes_of_none"):
                t = json.loads(json.dumps(original))
                (self.root / shot_files[2]).write_bytes(shot_bytes[shot_files[0]])
                t["shots"][2]["sha256"] = runner.digest(self.root / shot_files[0])
                assert_rejected_both_and_independent(t, None, "重複圖")

            # Cross-phase reuse in changed and consent must be rejected.
            for state_id, src_idx, dst_idx in (("changed", 0, 2), ("consent", 0, 2)):
                with self.subTest(size=f"{width}x{height}", case=f"{state_id}_cross_phase"):
                    s_key = f"{state_id}-{width}"
                    s_orig = json.loads(json.dumps(self.traces[s_key]))
                    dst_file = s_orig["shots"][dst_idx]["file"]
                    dst_bytes = (self.root / dst_file).read_bytes()
                    (self.root / dst_file).unlink()
                    s_mod = json.loads(json.dumps(s_orig))
                    s_mod["shots"][dst_idx].update(file=s_mod["shots"][src_idx]["file"], sha256=s_mod["shots"][src_idx]["sha256"])
                    self.write(s_key, s_mod)
                    self.rejected("不相容共圖")
                    (self.root / dst_file).write_bytes(dst_bytes)
                    self.write(s_key, s_orig)
                    self.console = self.seal()

            # Positive checks: denied layout share, undecided choices->reason, changed kept->conflict.
            denied_key = f"denied-{width}"
            denied_orig = json.loads(json.dumps(self.traces[denied_key]))
            denied_file = denied_orig["shots"][0]["file"]
            denied_bytes = (self.root / denied_file).read_bytes()
            (self.root / denied_file).unlink()
            denied_mod = json.loads(json.dumps(denied_orig))
            denied_mod["shots"][0].update(file=denied_layout, sha256=denied_sha)
            self.write(denied_key, denied_mod)

            saved_states = [(denied_key, denied_orig, denied_file, denied_bytes)]
            for state_id, src_idx, dst_idx in (("undecided", 0, 1), ("changed", 0, 1)):
                s_key = f"{state_id}-{width}"
                s_orig = json.loads(json.dumps(self.traces[s_key]))
                dst_file = s_orig["shots"][dst_idx]["file"]
                dst_bytes = (self.root / dst_file).read_bytes()
                (self.root / dst_file).unlink()
                s_mod = json.loads(json.dumps(s_orig))
                s_mod["shots"][dst_idx].update(file=s_mod["shots"][src_idx]["file"], sha256=s_mod["shots"][src_idx]["sha256"])
                self.write(s_key, s_mod)
                saved_states.append((s_key, s_orig, dst_file, dst_bytes))

            ok = self.verify(self.seal())
            self.assertEqual((ok["tool_check"], ok["product_verdict"], runner.verdict(ok)), ("passed", "passed", 0))
            for s_key, s_orig, dst_file, dst_bytes in saved_states:
                (self.root / dst_file).write_bytes(dst_bytes)
                self.write(s_key, s_orig)
            self.console = self.seal()

            # Tampered JS row["shots"] while trace stays untouched must be caught:
            # capacity by check_capacity_passed (ValueError), non-capacity by summarize (tool_error).
            tampered_rows = json.loads(json.dumps(good_rows))
            next(r for r in tampered_rows if r["key"] == key)["shots"][2]["file"] = termination
            with patch.object(runner.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(tampered_rows).encode())):
                with self.assertRaisesRegex(ValueError, "capacity shot binding mismatch"):
                    runner.summarize(self.root, self.meta)
            tampered_other = json.loads(json.dumps(good_rows))
            next(r for r in tampered_other if r["key"] == f"denied-{width}")["shots"][0]["file"] = termination
            with patch.object(runner.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(tampered_other).encode())):
                receipt = runner.summarize(self.root, self.meta)
                self.assertEqual((receipt["tool_check"], receipt["product_verdict"]), ("failed", "not_judged"))
                self.assertEqual(runner.verdict(receipt), 2)
                self.assertRegex(" ".join(receipt["errors"]), "截圖清單與觀察不符")

    def test_capacity_cross_size_mixed_run_and_tampered_receipt_rejected(self):
        self.write("capacity-1280", self.traces["capacity-1440"])
        with self.assertRaisesRegex(ValueError, "state binding"):
            self.seal()
        old_product = "23ea2716f75d9005f353707b8cdbd6fbc7df1f28"
        for key, value in (("product", old_product), ("run", "99"), ("attempt", "2")):
            self.write("capacity-1280", {**self.traces["capacity-1280"], "meta": {**self.meta, key: value}})
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "state binding"):
                self.seal()
        self.write("capacity-1280", self.traces["capacity-1280"])
        receipt = self.verify(self.seal())
        cap = next(row for row in receipt["states"] if row["key"] == "capacity-1280")
        cap["checks"].pop("none：沒有「公司可提供您申辦的服務」")
        self.write("receipt", receipt)
        with self.assertRaisesRegex(ValueError, "receipt differs"):
            self.verify(runner.digest(self.root / "receipt.json"))
        # Edit a failed capacity row to passed in receipt.json.
        bad_trace = json.loads(json.dumps(self.traces["capacity-1280"]))
        none_shot = next(item for item in bad_trace["shots"] if item["name"] == "none")
        none_shot["text"] += " 公司可提供您申辦的服務"
        none_shot["page"] += " 公司可提供您申辦的服務"
        self.write("capacity-1280", bad_trace)
        failed_receipt = self.verify(self.seal())
        cap_failed = next(row for row in failed_receipt["states"] if row["key"] == "capacity-1280")
        self.assertEqual(cap_failed["status"], "failed")
        cap_failed.update(status="passed", reason="")
        self.write("receipt", failed_receipt)
        with self.assertRaisesRegex(ValueError, "receipt differs"):
            self.verify(runner.digest(self.root / "receipt.json"))

    def test_state_size_cannot_be_swapped(self):
        self.write("denied-1280", self.traces["denied-1440"])
        with self.assertRaisesRegex(ValueError, "state binding"):
            self.seal()

    def test_timeout_retains_failed_state_and_later_observations(self):
        key = "denied-1440"
        trace = self.traces[key]
        image = self.root / trace["shots"][0]["file"]
        image.rename(self.root / (key + "-failure.png"))
        self.write(key, {**trace, "shots": [], "steps": trace["steps"][:-1], "mismatch": trace["steps"][-2]})
        receipt = self.verify(self.seal())
        self.assertEqual(runner.verdict(receipt), 1)
        denied = next(row for row in receipt["states"] if row["key"] == key)
        self.assertEqual(denied["failure"], key + "-failure.png")
        self.assertIn("轉授權角色接手", denied["reason"])
        self.assertEqual(receipt["counts"]["states"]["passed"], 25)
        self.assertIn("parallel-1280.json", receipt["files"])
        self.assertIn("layout.tap", receipt["files"])

    def test_a_crash_of_the_tool_is_not_a_product_failure(self):
        self.write("driver", {**self.driver, "states_exit": 1})
        self.rejected("補拍程式")
        self.write("driver", {**self.driver, "error": "ValueError: product dirty"})
        self.rejected("product dirty")

    def test_receipt_report_and_console_digest(self):
        with self.assertRaisesRegex(ValueError, "console"):
            self.verify("0" * 64)
        (self.root / "report.md").write_text("PASS")
        with self.assertRaisesRegex(ValueError, "report"):
            self.verify()
        (self.root / "run.json").write_text('{"run": "42", "run": "42"}')
        with self.assertRaisesRegex(ValueError, "duplicate JSON"):
            self.verify()

    def test_all_commands_return_strict_exit_codes(self):
        def run(command):
            arguments = [command, "--tool-sha", "a" * 40, "--run", "42", "--attempt", "1", "--output", str(self.root), "--sha256", self.console]
            with patch.object(sys, "argv", ["run_subscription.py", *arguments]), redirect_stdout(io.StringIO()):
                return runner.main()
        def check(expected):
            with patch.object(runner, "collect", side_effect=lambda root, meta: runner.verify(root, meta, self.console)):
                self.assertEqual([run(command) for command in ("collect", "verify", "verdict")], [expected] * 3)

        check(0)
        # The historical S04.2 failure must fail even as the only defect.
        denied = self.traces["denied-1440"]
        denied["shots"][0]["controls"] = []
        self.write("denied-1440", denied)
        self.console = self.seal()
        self.assertEqual(self.verify()["counts"]["states"]["failed"], 1)
        check(1)
        (self.root / "denied-1440.json").unlink()
        (self.root / "denied-1440-denied.png").unlink()
        self.console = self.seal()
        self.assertEqual(self.verify()["product_verdict"], "incomplete")
        check(1)
        (self.root / FOLDER / "S04.1-1440.png").unlink()
        self.console = self.seal()
        check(2)


class Checkout(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(folder.name)
        self.meta = {}
        for name in ("product", "tool"):
            Path(name, "tools/ux5-subscription-windows").mkdir(parents=True)
            Path(name, "tools/ux5-subscription-windows/file.txt").write_text(name)
            for command in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", name]):
                subprocess.run(["git", "-C", name, *command], check=True)
            self.meta[name] = subprocess.check_output(["git", "-C", name, "rev-parse", "HEAD"], text=True).strip()
        self.enterContext(patch.object(runner, "HERE", Path("tool/tools/ux5-subscription-windows").resolve()))

    def test_only_two_clean_checkouts_of_the_bound_versions(self):
        runner.checkouts(self.meta)
        with self.assertRaisesRegex(ValueError, "product checkout"):
            runner.checkouts({**self.meta, "product": "c" * 40})
        for name in ("product", "tool"):
            for path in (Path(name, "new.txt"), Path(name, "tools/ux5-subscription-windows/file.txt")):
                before = path.read_bytes() if path.exists() else None
                path.write_text("changed")
                with self.subTest(str(path)), self.assertRaisesRegex(ValueError, name + " dirty"):
                    runner.checkouts(self.meta)
                path.unlink() if before is None else path.write_bytes(before)
        runner.checkouts(self.meta)


class Contract(unittest.TestCase):
    def test_workflow_pins_both_checkouts_and_runs_strict_commands_even_on_failure(self):
        import yaml
        workflow = runner.HERE.parents[1] / ".github/workflows/ux5-subscription-windows.yml"
        job = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["subscription"]
        self.assertEqual(runner.PRODUCT, "72ec973a42b4e3a4f9af4533e1ce490bb896a286")
        old_product = "23ea2716f75d9005f353707b8cdbd6fbc7df1f28"
        self.assertNotIn(old_product, workflow.read_text(encoding="utf-8"))
        self.assertNotIn(old_product, (runner.HERE / "run_subscription.py").read_text(encoding="utf-8"))
        self.assertNotIn(old_product, (runner.HERE / "subscription.mjs").read_text(encoding="utf-8"))
        self.assertEqual(job["env"]["PRODUCT_SHA"], runner.PRODUCT)
        self.assertEqual(job["env"]["TOOL_SHA"], "${{ github.event.pull_request.head.sha || github.sha }}")
        steps = job["steps"]
        self.assertEqual({s["with"]["path"]: s["with"]["ref"] for s in steps if s.get("uses", "").startswith("actions/checkout@")},
                         {"tool": "${{ env.TOOL_SHA }}", "product": "${{ env.PRODUCT_SHA }}"})
        archive, = [s for s in steps if s.get("uses", "").startswith("actions/upload-artifact@")]
        self.assertEqual(archive["if"], "always()")
        self.assertIn("evidence/", archive["with"]["path"])
        commands = [s for s in steps if "run_subscription.py " in s.get("run", "")]
        self.assertEqual(len(commands), 3)
        self.assertLess(steps.index(archive), steps.index(commands[-1]))
        for step, cmd in zip(commands, ["collect", "verify", "verdict"], strict=True):
            script = step["run"]
            self.assertIn("set -euo pipefail", script)
            self.assertNotIn("continue-on-error", step)
            self.assertIn("run_subscription.py " + cmd + " ", script)
            self.assertIn('--product-sha "$PRODUCT_SHA" --tool-sha "$TOOL_SHA"', script)
            self.assertIn('--run "$GITHUB_RUN_ID" --attempt "$GITHUB_RUN_ATTEMPT"', script)
            flags = ["product-sha", "tool-sha", "run", "attempt"]
            if cmd != "collect":
                self.assertIn("always()", step["if"])
                flags.append("sha256")
            self.assertEqual(re.findall(r" --([a-z0-9-]+)", script), flags)

    def test_every_synthetic_answer_fits_the_product_openapi(self):
        import yaml
        from jsonschema import Draft202012Validator
        api = yaml.load((REPO / "api/openapi.yaml").read_text(encoding="utf-8"), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
        answers = node("answers")
        self.assertGreater(len(answers), 20)
        for name, value in answers:
            validator = Draft202012Validator({"$ref": "#/components/schemas/" + name, "components": api["components"]})
            self.assertEqual([error.message for error in validator.iter_errors(value)], [], name)
            self.assertTrue(list(validator.iter_errors({**value, "invented": 1})), name + " has to refuse an unknown field")

    def test_the_product_test_still_writes_the_expected_13_images(self):
        source = (REPO / runner.LAYOUT_TEST).read_text(encoding="utf-8")
        names = [name for call in re.findall(r"await check\([\w.]+, (.+?)\);", source) for name in re.findall(r'"([^"]+)"', call)]
        self.assertEqual(sorted(names), sorted(runner.IMAGES))

    def test_js_and_python_shot_compatibility_maps_match(self):
        js_layout = {
            (state_id, shot["name"]): tuple(shot["layout"])
            for state_id, state in PLAN.items()
            for shot in state["shots"]
            if shot["layout"]
        }
        self.assertEqual(js_layout, runner.SHOT_LAYOUT_IMAGES)
        for images in runner.SHOT_LAYOUT_IMAGES.values():
            for image in images:
                self.assertIn(image, runner.IMAGES)
        js_groups = {
            (state_id, shot_name): group
            for state_id, state in PLAN.items()
            for shot_name, group in state["shotGroups"].items()
        }
        self.assertEqual(js_groups, runner.SHOT_GROUP_BY_NAME)
        self.assertEqual(len(runner.SHOT_DEDUP_GROUPS["capacity"]), 3)
        for shot_name in ("none", "later", "consented"):
            self.assertNotIn(("capacity", shot_name), runner.SHOT_LAYOUT_IMAGES)


if __name__ == "__main__":
    unittest.main()
