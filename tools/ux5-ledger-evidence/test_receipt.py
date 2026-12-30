import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import yaml

from run_ledger import HERE, PRODUCT, SUITES, binding, digest, index, junit, seal, verify, verify_cases, write


def check_collection(product):
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=product, text=True).strip()
    if head != PRODUCT:
        raise ValueError("collection checkout")
    output = subprocess.check_output(
        [sys.executable, "-B", "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
         "--rootdir=.", *(f"tests/modules/{name}.py" for name in SUITES)],
        cwd=product, text=True, env=dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                                        PYTHONPATH=os.pathsep.join(["apps/api/src", "."]),
                                        LONGHAO_DECISION_SQLITE_PATH=":memory:"))
    groups = {}
    for line in output.splitlines():
        if line.startswith("tests/modules/") and ".py::" in line:
            name, case = line.removeprefix("tests/modules/").split(".py::", 1)
            groups.setdefault(name, []).append(case)
    verify_cases(groups)
    print("Verified pytest collection", head, {key: len(value) for key, value in groups.items()})


class Workflow(unittest.TestCase):
    def test_pinned_product_and_same_repo_trigger(self):
        self.assertEqual(PRODUCT, "42933338a2adff7d7d14cc52aeb3ff2252daabf8")
        path = ".github/workflows/ux5-ledger-evidence.yml"
        raw = (HERE.parents[1] / path).read_text(encoding="utf8")
        workflow = yaml.load(raw, Loader=yaml.BaseLoader)
        self.assertEqual(workflow["on"], {
            "workflow_dispatch": "",
            "pull_request": {"branches": ["dev"], "paths": [path, "tools/ux5-ledger-evidence/**"]},
        })
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        self.assertNotIn("secrets", raw.lower())
        job = workflow["jobs"]["collect"]
        self.assertEqual(job["if"], "github.repository == 'ajoe734/longhao-advisory-ops-platform' && "
                         "(github.event_name != 'pull_request' || github.event.pull_request.head.repo.full_name == github.repository)")
        self.assertEqual(job["strategy"]["fail-fast"], "false")
        self.assertEqual(job["strategy"]["max-parallel"], "1")
        self.assertEqual(job["strategy"]["matrix"]["include"], [
            {"lane": "pg", "os": "ubuntu-24.04"}, {"lane": "edge", "os": "windows-latest"}])
        self.assertEqual(job["env"]["TOOL_SHA"], "${{ github.event.pull_request.head.sha || github.sha }}")
        actions = [s for s in job["steps"] if "uses" in s]
        for step in actions:
            self.assertRegex(step["uses"], r"^actions/[a-z-]+@[a-f0-9]{40}$")
        checkouts = [s["with"] for s in actions if s["uses"].startswith("actions/checkout@")]
        self.assertEqual([(c["path"], c["ref"], c["persist-credentials"]) for c in checkouts],
                         [("tool", "${{ env.TOOL_SHA }}", "false"), ("product", PRODUCT, "false")])
        run = "${{ github.run_id }}-${{ github.run_attempt }}"
        self.assertIn("python -B tool/tools/ux5-ledger-evidence/run_ledger.py capture evidence "
                      "${{ matrix.lane }} ${{ env.TOOL_SHA }} " + run, [s.get("run") for s in job["steps"]])
        upload, = [s for s in actions if s["uses"].startswith("actions/upload-artifact@")]
        self.assertEqual(upload["if"], "always()")
        self.assertEqual(upload["with"]["name"], "ledger-${{ matrix.lane }}-${{ env.TOOL_SHA }}-" + run)
        node = (HERE / "test_ledger.mjs").read_text(encoding="utf8")
        self.assertEqual(re.findall(r'product_sha: "([a-f0-9]{40})"', node), [PRODUCT])
        readme = (HERE / "README.md").read_text(encoding="utf8")
        self.assertEqual(re.findall(r"^M=(.*)$", readme, re.MULTILINE), [PRODUCT])

    def test_suite_inventory(self):
        self.assertEqual(sum(n for n, _ in SUITES.values()), 173)
        self.assertEqual(SUITES["finance_control/test_ux5_payment_collection"],
                         (31, "eefe4dac595496835ea479626f6834762aa37a6857d475c259618cf57716d6cd"))


class Ledger(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)
        self.ctx = binding("pg", "a"*40, "123-1")
        self.path = self.out / "junit.xml"
        self.suites = {"finance/test_db": (2, hashlib.sha256(b"one\ntwo").hexdigest())}
        self.xml = ('<testsuites><testsuite tests="2" skipped="0" errors="0" failures="0">'
                    '<testcase classname="tests.modules.finance.test_db" name="one"/>'
                    '<testcase classname="tests.modules.finance.test_db" name="two"/>'
                    '</testsuite></testsuites>')

    def test_cases(self):
        self.path.write_text(self.xml)
        self.assertEqual(junit(self.path, self.suites)["tests"], 2)
        for change in ('<skipped/>', '<failure/>', '<error/>'):
            self.path.write_text(self.xml.replace('/>', '>'+change+'</testcase>', 1))
            with self.assertRaises(ValueError):
                junit(self.path, self.suites)
        for old, new in [('two', 'one'), ('two', 'three'), ('tests="2"', 'tests="1"'),
                         ('skipped="0"', 'skipped="1"'), ('finance', 'other')]:
            self.path.write_text(self.xml.replace(old, new))
            with self.assertRaises(ValueError):
                junit(self.path, self.suites)
        self.path.write_text('<testsuites><testsuite/></testsuites>')
        with self.assertRaises(ValueError):
            junit(self.path, self.suites)

    def test_provenance(self):
        for tool in [PRODUCT, 'short']:
            with self.assertRaises(ValueError):
                binding("pg", tool, "123-1")
        write(self.out / "checkout.json", self.ctx)
        receipt = self.out / "receipt.json"
        record = dict(self.ctx, files=index(self.out), exit=0, integrity="complete", acceptance="incomplete", not_run=[])
        for field, wrong in [('product_sha', 'b'*40), ('tool_sha', 'c'*40), ('run', '123-2'), ('exit', 1),
                             ('integrity', 'failed'), ('acceptance', 'passed')]:
            write(receipt, {**record, field: wrong})
            with self.assertRaisesRegex(ValueError, "binding"):
                verify(self.out, self.ctx, digest(receipt))
        write(receipt, record)
        with self.assertRaisesRegex(ValueError, "receipt digest"):
            verify(self.out, self.ctx, "0"*64)
        write(self.out / "checkout.json", {})
        with self.assertRaisesRegex(ValueError, "file digest"):
            verify(self.out, self.ctx, digest(receipt))

    def test_rejected_capture_retains_originals(self):
        write(self.out / "checkout.json", self.ctx)
        (self.out / "commands.log").write_text("synthetic")
        (self.out / "postgres.txt").write_text("postgres (PostgreSQL) 16.3")
        self.path.write_text(self.xml.replace('/>', '><skipped/></testcase>', 1))
        for code, reason in [(0, "skip"), (1, "capture exited")]:
            with redirect_stdout(StringIO()) as log, self.assertRaisesRegex(ValueError, reason):
                seal(self.out, self.ctx, code)
            receipt = self.out / "receipt.json"
            record = json.loads(receipt.read_bytes())
            self.assertIn(digest(receipt), log.getvalue())
            self.assertEqual(record["files"], index(self.out))
            self.assertEqual(record["integrity"], "failed")
            with self.assertRaisesRegex(ValueError, "binding"):
                verify(self.out, self.ctx, digest(receipt), strict=False)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--collect"]:
        check_collection(sys.argv[2])
        sys.exit(0)
    unittest.main()
