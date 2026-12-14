"""Offline only. The exported product test uses ASGI TestClient, never a listening server."""
import json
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


if __name__ == "__main__":
    unittest.main()
