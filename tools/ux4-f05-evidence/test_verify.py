"""Offline tests only. The simulated package is never browser evidence or an acceptance decision."""
import contextlib
import copy
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

import verify as v

TOOL = "1" * 40
RUN, ATTEMPT = "123456", "2"
CASE = "ee491bd8-031b-5ba1-8d22-f36e548c8c8b"
V1, V2 = "841f9164-481f-4f01-906b-75bbdc76ef6f", "4b29b9de-59f4-4c9e-aa99-210d4d0d2c72"
API = "/api/v1/review-cases/" + CASE


def png(width=1440, height=900, blank=False):
    def chunk(kind, block):
        return struct.pack(">I", len(block)) + kind + block + struct.pack(">I", zlib.crc32(kind + block))

    rows = b"".join(b"\0" + (b"\0" if blank else struct.pack(">H", y)[-1:]) * (width * 3) for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def revision(number):
    raw = v.INPUTS["input-baseline.md" if number == 1 else "input-revision.md"]
    return dict(id=(V1, V2)[number - 1], version=1, version_number=number, state="draft",
                change_summary=v.SUMMARY[number - 1], report_content_sha256=v.digest(raw),
                artifact=dict(id=f"artifact-{number}", sha256=v.digest(raw)),
                channel_texts=[dict(channel="legendflow", body=v.SIGNAL[number - 1])], reviews=[])


def workspace(*numbers):
    return dict(review_case_id=CASE, report=dict(current_version_id=(V1, V2)[numbers[0] - 1]),
                versions=[revision(number) for number in numbers])


def simulate():
    """Build the events of one complete capture, in the shape written by capture.mjs."""
    http, steps = [], []
    clock = iter(range(1, 1000))

    def request(method, path, status, **values):
        http.append(dict(seq=len(http) + 1, ms=next(clock), method=method, path=path, status=status,
                         actor="analyst", **values))

    def read(query, *numbers):
        request("GET", API + "/research-workbench" + query, 200, etag='"2"', response=json.dumps(workspace(*numbers)))

    def upload(file, number, status, etag, response, **values):
        body = dict(filename=file, content=v.INPUTS[file].decode(), signal_text=v.SIGNAL[0 if status == 409 else number],
                    change_summary=v.SUMMARY[number], **values)
        request("POST", API + "/research-versions", status, ifMatch='"4"' if number else '"2"', etag=etag,
                keyHash=v.digest(str(len(http)).encode()), body=json.dumps(body), response=json.dumps(response))

    def step(name, alerts=(), selected=None, preview="source", options=(), notices=(), digest=None):
        _, submits, file, summary, signal = v.STEPS[name]
        rect = dict(box=[400, 300, 200, 20], visible=True)
        form = None if summary is None else dict(
            legend=v.LEGEND.get(name, "基於 v1"), disabled=False, files=1 if file else 0, file=file,
            hex=v.INPUTS[file].hex() if file else None, summary=summary, signal=signal, input=rect,
            invalid="true" if name == "invalid" else None, described="r1" if name == "invalid" else None)
        steps.append(dict(step=name, ms=next(clock), requests=len(http), image=name + ".png",
                          trace=[["submit", "", True]] * submits, hash="#/reviews/" + CASE, viewport=v.VIEW,
                          foreground=True, actor="analyst", form=form, digest=digest, selected=selected, preview=preview,
                          options=[[value, ""] for value in options], notices=list(notices),
                          alerts=[dict(rect=rect, **alert) for alert in alerts]))

    first, second = (v.INPUTS[name].decode() for name in ("input-baseline.md", "input-revision.md"))
    on_v1 = dict(selected=V1, preview=first, options=[V1])
    refused = dict(code="RESEARCH_UNCHANGED", detail=v.UNCHANGED, correlation_id="c1")
    request("GET", "/health/ready", 200)
    request("GET", API + "/research-workbench", 200, etag='"2"',
            response=json.dumps(dict(review_case_id=CASE, report=None, versions=[])))
    step("open")
    upload("input-baseline.md", 0, 201, '"4"', workspace(1))
    read("", 1)
    step("baseline", **on_v1)
    step("selected", **on_v1)
    step("invalid", [dict(id="r1", text=v.FIELD_ERROR, field=True, resolved=True)], **on_v1)
    step("replaced", **on_v1)
    upload("input-valid.md", 1, 409, None, refused, base_version_id=V1)
    refusal = [dict(id=None, text=v.UNCHANGED + " · c1", field=False, resolved=False)]
    step("unchanged", refusal, **on_v1)
    step("edited", refusal, **on_v1)
    upload("input-revision.md", 1, 201, '"6"', workspace(2, 1), base_version_id=V1)
    read("", 2, 1)
    step("revision", selected=V2, preview=second, options=[V2, V1], notices=[v.CREATED])
    read("?version_id=" + V1, 2, 1)
    request("GET", API + "/research-artifacts/artifact-1", 200, sha256=v.digest(v.INPUTS["input-baseline.md"]))
    step("previous", selected=V1, preview=first, options=[V2, V1], digest=v.digest(first.encode()))
    read("?version_id=" + V2, 2, 1)
    request("GET", API + "/research-artifacts/artifact-2", 200, sha256=v.digest(v.INPUTS["input-revision.md"]))
    step("current", selected=V2, preview=second, options=[V2, V1], digest=v.digest(second.encode()))
    return dict(origin="http://127.0.0.1:5000", review_case=CASE, ready=v.READY.copy(), platform="Windows",
                http=http, steps=steps, downloads=[dict(version=V1, file="download-v1.md"),
                                                   dict(version=V2, file="download-v2.md")])


REGRESSION = "✔ a replacement file clears the field error\nℹ tests 1\nℹ suites 0\nℹ pass 1\nℹ fail 0\n" \
             "ℹ cancelled 0\nℹ skipped 0\nℹ todo 0\nℹ duration_ms 900.1\n"


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.png = png()

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.events = simulate()
        self.served = [[row["method"], row["path"], row["status"]] for row in self.events["http"]]
        self.report = dict(
            schema="UX4-F05/1", acceptance="pending", visual_review_required=True, original_task="UX4-UAT-F05-ENCODING",
            run_id=RUN, attempt=ATTEMPT, tool_sha=TOOL, product=v.PRODUCT.copy(), system="win32", windows="10.0.26100",
            windows_name="Windows Server 2025 Datacenter", node=v.NODE, npm="11.12.1", python="3.12.10",
            edge="159.0.1.2", playwright="1.59.1", channel="msedge", headless=False,
            started="2026-12-25T03:00:00.000Z", ended="2026-12-25T03:10:00.000Z", stage="closed", failed_at=None,
            error=None, review_case=CASE, versions=[V1, V2],
            commands=[dict(stage=stage, argv=argv, exit=0, log=f"log-{stage}.txt", env=["PATH"])
                      for stage, argv in v.COMMANDS.items()])
        for stage in v.COMMANDS:
            self.write(f"log-{stage}.txt", "ok\n")
        for stage in ("binding", "binding-after"):
            self.write(f"log-{stage}.txt", json.dumps(dict(tool=TOOL, product=v.PRODUCT)))
        self.write("log-node-version.txt", "v24.15.0\r\n")
        self.write("log-npm-version.txt", "11.12.1\r\n")
        self.write("log-python-version.txt", "3.12.10\r\n")
        self.write("log-regression.txt", REGRESSION)
        self.write("log-build.txt", "✓ built in 1.20s\n")
        self.write("installed.json", json.dumps(dict(packages={
            "node_modules/jsdom": dict(version="26.1.0"), "node_modules/playwright": dict(version="1.59.1")})))
        for name, raw in v.INPUTS.items():
            self.write(name, raw)
        self.write("download-v1.md", v.INPUTS["input-baseline.md"])
        self.write("download-v2.md", v.INPUTS["input-revision.md"])
        for step in v.STEPS:
            self.write(step + ".png", self.png)

    def write(self, name, data):
        (self.folder / name).write_bytes(data.encode() if isinstance(data, str) else data)

    def step(self, name):
        return next(row for row in self.events["steps"] if row["step"] == name)

    def posts(self):
        return [row for row in self.events["http"] if row["method"] == "POST"]

    def seal(self):
        """Recompute every digest, so a rejection never depends on a stale hash alone."""
        self.write("events.json", json.dumps(self.events))
        self.write("server-access.log", "".join(json.dumps(row) + "\n" for row in self.served))
        self.report["requests"] = [[row[key] for key in ("seq", "method", "path", "status")] for row in self.events["http"]]
        self.report["files"] = {path.name: v.digest(path.read_bytes()) for path in self.folder.iterdir()
                                if path.name != "receipt.json"}
        raw = json.dumps(self.report).encode()
        self.write("receipt.json", raw)
        return v.digest(raw)

    def run_check(self, checksum, tool=TOOL, run_id=RUN, attempt=ATTEMPT):
        """Run the real command line. Only the Git binding, tested below, is replaced."""
        out, err = io.StringIO(), io.StringIO()
        with patch.object(v, "bind", return_value=v.PRODUCT), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = v.main(["check", str(self.folder), "--sha256", checksum, "--tool-sha", tool,
                           "--run-id", run_id, "--attempt", attempt])
        return code, out.getvalue() + err.getvalue()

    def reject(self, message, checksum=None, **options):
        code, output = self.run_check(checksum or self.seal(), **options)
        self.assertNotEqual(code, 0)
        self.assertIn(message, output)

    def test_complete_package(self):
        code, output = self.run_check(self.seal())
        self.assertEqual(code, 0, output)
        for text in (CASE, V1, V2, "201, 409, 201", "acceptance pending"):
            self.assertIn(text, output)

    def test_missing_screenshot(self):
        (self.folder / "invalid.png").unlink()
        self.reject("missing or extra evidence")

    def test_unusable_screenshot(self):
        for raw, message in ((self.png[:-20], "PNG"), (png(blank=True), "blank screenshot"),
                             (png(1280), "wrong screenshot size"), (b"", "not a PNG")):
            with self.subTest(message=message):
                self.write("invalid.png", raw)
                self.reject(message)

    def test_wrong_revision_or_run(self):
        checksum = self.seal()
        self.reject("wrong tool", checksum, tool="2" * 40)
        self.reject("wrong run", checksum, run_id="1")
        self.reject("wrong run", checksum, attempt="1")
        self.report["product"] = dict(v.PRODUCT, merge="35c14c1d2a38e59d2cd08e549b6ef04e1e72f00d")
        self.reject("wrong product")

    def test_wrong_environment(self):
        for key, value, message in (("system", "linux", "not Windows"), ("headless", True, "not headed Edge"),
                                    ("channel", "chrome", "not headed Edge"), ("node", "22.23.5", "wrong Node"),
                                    ("acceptance", "passed", "wrong acceptance"), ("stage", "failed", "incomplete")):
            with self.subTest(key=key):
                previous, self.report[key] = self.report[key], value
                self.reject(message)
                self.report[key] = previous

    def test_zero_cases(self):
        self.write("log-regression.txt", REGRESSION.replace("tests 1", "tests 0").replace("pass 1", "pass 0"))
        self.reject("exactly one passing case")
        self.write("log-regression.txt", REGRESSION)
        self.events["steps"].clear()
        self.reject("Rejected")
        self.events["http"].clear()
        self.reject("wrong request sequence")

    def test_skipped(self):
        self.write("log-regression.txt", REGRESSION.replace("pass 1", "pass 0").replace("skipped 0", "skipped 1"))
        self.reject("exactly one passing case")
        self.write("log-regression.txt", REGRESSION)
        for name in v.STEPS:
            with self.subTest(step=name):
                steps = self.events["steps"]
                self.events["steps"] = [row for row in steps if row["step"] != name]
                self.reject("Rejected")
                self.events["steps"] = steps
        self.report["commands"] = [row for row in self.report["commands"] if row["stage"] != "build"]
        self.reject("missing, extra or reordered command")

    def test_failed_or_changed_command(self):
        rows = {row["stage"]: row for row in self.report["commands"]}
        for stage, key, value, message in (
                ("regression", "exit", 1, "did not exit 0"), ("build", "exit", None, "did not exit 0"),
                ("regression", "env", ["PATH", "NODE_OPTIONS"], "wrong environment"),
                ("regression", "argv", ["node", "--import", "x", "--test"], "wrong command")):
            with self.subTest(stage=stage, key=key):
                previous, rows[stage][key] = rows[stage][key], value
                self.reject(message)
                rows[stage][key] = previous
        self.write("installed.json", (self.folder / "installed.json").read_text().replace("26.1.0", "26.0.0"))
        self.reject("wrong jsdom version")

    def test_digest_mismatch(self):
        checksum = self.seal()
        self.reject("independent receipt SHA-256 mismatch", "0" * 64)
        self.reject("independent receipt SHA-256 mismatch", v.digest(b""))
        self.write("events.json", json.dumps(self.events) + " ")
        self.reject("digest mismatch: events.json", checksum)

    def test_downloads_must_match_recorded_versions(self):
        self.write("download-v1.md", v.INPUTS["input-revision.md"])
        self.reject("download-v1.md does not match")
        self.write("download-v1.md", v.INPUTS["input-baseline.md"])
        self.write("download-v2.md", v.INPUTS["input-revision.md"].replace(b"\r\n", b"\n"))
        self.reject("download-v2.md does not match")

    def insert_post(self, step, status):
        """Add one POST before a step ends, to both the browser's and the server's record."""
        row = copy.deepcopy(self.posts()[-1])
        end = self.step(step)
        row.update(status=status, keyHash=v.digest(b"extra"), ms=end["ms"] - 0.5)
        at = end["requests"]
        self.events["http"].insert(at, row)
        self.served.insert(at, [row["method"], row["path"], status])
        for seq, item in enumerate(self.events["http"], 1):
            item["seq"] = seq
        for item in self.events["steps"]:
            item["requests"] += item["ms"] >= end["ms"]

    def test_wrong_post_count(self):
        events, served = copy.deepcopy(self.events), self.served.copy()
        for step, status in (("invalid", 422), ("replaced", 201), ("unchanged", 409), ("revision", 201)):
            with self.subTest(step=step):
                self.events, self.served = copy.deepcopy(events), served.copy()
                self.insert_post(step, status)
                self.reject("wrong POST requests at " + step)

    def test_post_seen_only_by_the_server(self):
        self.served.insert(4, ["POST", API + "/research-versions", 422])
        self.reject("browser and server disagree on POST")

    def test_missing_post(self):
        row = self.posts()[1]
        row["method"] = "GET"
        self.served[row["seq"] - 1][0] = "GET"
        self.reject("wrong POST requests at unchanged")

    def test_wrong_status(self):
        row = self.posts()[1]
        row["status"] = self.served[row["seq"] - 1][2] = 201
        self.reject("wrong POST requests at unchanged: [201]")

    def test_moved_request_times(self):
        self.posts()[1]["ms"] = self.step("replaced")["ms"] - 0.5
        self.reject("request times do not match step")

    def test_field_error_and_kept_text(self):
        for step, part, key, value, message in (
                ("invalid", "alert", "text", "The encoded data was not valid for encoding utf-8", "wrong field message"),
                ("invalid", "alert", "id", "other", "wrong ARIA relation"),
                ("invalid", "alert", "resolved", False, "wrong ARIA relation"),
                ("invalid", "alert", "rect", dict(box=[400, 890, 200, 20], visible=True), "hidden message"),
                ("invalid", "form", "invalid", None, "wrong ARIA relation"),
                ("invalid", "form", "described", None, "wrong ARIA relation"),
                ("invalid", "form", "hex", "c3a9", "wrong selected file"),
                ("replaced", "form", "invalid", "true", "stale field error"),
                ("replaced", "form", "described", "r1", "stale field error"),
                ("replaced", "form", "summary", "", "text was not kept"),
                ("replaced", "form", "signal", v.SIGNAL[0], "text was not kept"),
                ("replaced", "form", "file", "input-invalid.md", "wrong selected file")):
            with self.subTest(step=step, key=key):
                row = self.step(step)
                target = row["alerts"][0] if part == "alert" else row["form"]
                previous, target[key] = target[key], value
                self.reject(message)
                target[key] = previous
        self.step("replaced")["alerts"] = self.step("invalid")["alerts"]
        self.reject("unexpected message at replaced")

    def test_invalid_file_must_be_submitted(self):
        self.step("invalid")["trace"] = []
        self.reject("wrong form submissions at invalid")
        self.step("invalid")["trace"] = [["submit", "", False]]
        self.reject("wrong form submissions at invalid")

    def test_previous_version_must_not_change(self):
        row = self.events["http"][-2]
        for key, value in (("state", "superseded"), ("change_summary", "改寫"), ("report_content_sha256", "0" * 64)):
            with self.subTest(key=key):
                previous = row["response"]
                body = json.loads(previous)
                body["versions"][1][key] = value
                row["response"] = json.dumps(body)
                self.reject("the previous version changed")
                row["response"] = previous
        self.step("previous")["digest"] = v.digest(v.INPUTS["input-revision.md"])
        self.reject("wrong digest shown at previous")
        self.step("previous")["preview"] = v.INPUTS["input-revision.md"].decode()
        self.reject("wrong preview at previous")

    def test_wrong_refusal(self):
        row = self.posts()[1]
        row["response"] = row["response"].replace("RESEARCH_UNCHANGED", "RESEARCH_VERSION_STALE")
        self.reject("wrong refusal")

    def test_refusal_must_be_shown(self):
        for step in ("unchanged", "edited"):
            with self.subTest(step=step):
                alert = self.step(step)["alerts"][0]
                previous, alert["text"] = alert["text"], v.FIELD_ERROR
                self.reject("does not show the refusal at " + step)
                alert["text"] = previous

    def test_receipt_claims_are_compared_with_events(self):
        self.report["versions"] = [V2, V1]
        self.reject("wrong receipt IDs")
        self.report["versions"] = [V1, V2]
        checksum = self.seal()
        self.report["requests"][0][3] = 500
        raw = json.dumps(self.report).encode()
        self.write("receipt.json", raw)
        self.assertNotEqual(checksum, v.digest(raw))
        self.reject("wrong receipt requests", v.digest(raw))


class BindingTests(unittest.TestCase):
    def test_pinned_product(self):
        v.check_history(v.ROOT, v.PRODUCT, v.PRODUCT["candidate"])

    def test_wrong_pins(self):
        for key, value, message in (
                ("candidate", v.PRODUCT["parent"], "not the pull request head"), ("pr", 118, "wrong pull request"),
                ("merge", "0" * 40, "not on dev"), ("parent", v.PRODUCT["candidate"], "wrong squash parent"),
                ("tree", "0" * 40, "wrong merge tree")):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, message):
                v.check_history(v.ROOT, dict(v.PRODUCT, **{key: value}), v.PRODUCT["candidate"])

    def test_candidate_with_other_content(self):
        with tempfile.TemporaryDirectory() as work:
            repo = Path(work)

            def git(*args):
                return v.git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                             "-c", "commit.gpgsign=false", *args)

            def commit(text, subject):
                (repo / "file").write_text(text)
                git("add", ".")
                git("commit", "-qm", subject)
                return git("rev-parse", "HEAD")

            git("init", "-q")
            parent = commit("before", "base")
            reviewed = commit("reviewed", "candidate")
            git("switch", "-q", "--detach", parent)
            other = commit("other", "other candidate")
            git("switch", "-q", "--detach", parent)
            merge = commit("reviewed", "squash (#119)")
            git("update-ref", "refs/remotes/origin/dev", merge)
            pins = dict(pr=119, merge=merge, parent=parent, tree=git("rev-parse", merge + "^{tree}"))
            v.check_history(repo, dict(pins, candidate=reviewed), reviewed)
            with self.assertRaisesRegex(ValueError, "does not merge to the product tree"):
                v.check_history(repo, dict(pins, candidate=other), other)

    def test_command_line_rejects_wrong_tool(self):
        for args in (["bind"], ["check", ".", "--sha256", "0" * 64, "--run-id", "1", "--attempt", "1"]):
            result = subprocess.run([sys.executable, "-B", v.HERE / "verify.py", *args, "--tool-sha", TOOL],
                                    capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 1)
            self.assertIn("wrong tool revision", result.stderr)


class CaptureTests(unittest.TestCase):
    def test_same_inputs_as_the_verifier(self):
        script = ('import {inputs, texts} from "./capture.mjs"; process.stdout.write(JSON.stringify([texts, '
                  'Object.fromEntries(Object.entries(inputs).map(([k, b]) => [k, b.toString("hex")]))]))')
        texts, inputs = json.loads(subprocess.check_output(["node", "--input-type=module", "-e", script], cwd=v.HERE))
        self.assertEqual(inputs, {name: raw.hex() for name, raw in v.INPUTS.items()})
        self.assertEqual([(texts[key]["summary"], texts[key]["signal"]) for key in ("baseline", "revision")],
                         list(zip(v.SUMMARY, v.SIGNAL)))

    def test_refuses_incomplete_arguments(self):
        result = subprocess.run(["node", "capture.mjs", "--tool-sha", TOOL], cwd=v.HERE, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"Capture unavailable", result.stderr)


if __name__ == "__main__":
    unittest.main()
