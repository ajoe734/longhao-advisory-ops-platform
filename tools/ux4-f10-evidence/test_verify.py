"""Offline tests only. Never browser evidence or an acceptance decision."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import verify as v


# Execute the same synthetic seed as capture in two fresh processes. No server or Edge.
API_PROBE = """
with TestClient(app) as client:
    path = "/api/v1/subscriptions/applications"
    identities = client.get("/internal/platform/dev-identities").json()["items"]
    def auth(role):
        return {"Authorization": next(i["authorization"] for i in identities if i["key"] == role)}
    headers = auth("member-a")
    match = "/api/v1/member/portfolio-matching"
    etag = client.get(match, headers=headers).headers["etag"]
    choice = client.post(match + "/selection", headers={**headers, "If-Match": etag,
                         "Idempotency-Key": "probe-selection"},
                         json={"action": "select", "portfolio_refs": ["model-a", "model-b"]})
    assert choice.status_code == 200
    handoff = choice.json()["handoff_id"]
    corrected = contract if sys.argv[1] == "upgrade" else None
    for n, (value, status) in enumerate((("bad-contract", 422), ("still-invalid", 422),
            ("12345678-1234-4234-8234-123456789abc", 404), (corrected, 201))):
        response = client.post(path, headers={**headers, "Idempotency-Key": f"probe-submit-{n}"},
                               json={"plan_id": "model_signal", "handoff_id": handoff,
                                     "preceding_contract_id": value})
        assert response.status_code == status, (n, response.status_code)
        body = response.json()
        if status == 422:
            assert body["detail"][0]["loc"] == ["body", "preceding_contract_id"]
        if status == 404:
            assert body["code"] == "preceding_contract_unavailable"
    assert body["state"] == "draft" and body["preceding_contract_id"] == corrected
    assert body["handoff_id"] == handoff and body["fixed_total"]["amount"] == "2400.00"
    for role, expected in zip(("member-a", "sales", "member-b", "contract-operator"), (200, 403, 404, 200)):
        assert client.get(path + "/" + body["application_id"], headers=auth(role)).status_code == expected
"""


class HistoryTests(unittest.TestCase):
    def test_real_pr118_and_original_refusal(self):
        pins = v.verify_binding()
        code = v.git(v.ROOT, "show", pins["merge"] + ":tests/e2e/ux4_uat/windows/product_binding.py")
        namespace = {}
        exec(code, namespace)
        with self.assertRaisesRegex(ValueError, "wrong squash or PR number"):
            namespace["Binding"](pins["candidate"], pins["merge"], 118).verify(v.ROOT, pins["candidate"])

    def test_export_and_subscription_fixture(self):
        with tempfile.TemporaryDirectory() as work:
            product = Path(work) / "product"
            self.assertEqual(v.export_product(product), 1192)
            fixture = subprocess.check_output([
                "node", "--input-type=module", "-e",
                'import {fixture} from "./capture.mjs"; process.stdout.write(fixture)',
            ], cwd=v.HERE, text=True)
            for correction in ("blank", "upgrade"):
                with self.subTest(correction=correction):
                    subprocess.run([sys.executable, "-E", "-X", "utf8", "-B", "-c",
                                    fixture + API_PROBE, correction], cwd=product, check=True, timeout=180)

    def test_isolated_squash(self):
        with tempfile.TemporaryDirectory() as work:
            repo = Path(work)

            def git(*args):
                return v.git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                             "-c", "commit.gpgsign=false", *args)

            def commit(subject):
                git("add", ".")
                git("commit", "-qm", subject)
                return git("rev-parse", "HEAD")

            git("init", "-q")
            for name in v.CHANGES:
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("before")
            b = commit("base")
            for name in v.CHANGES:
                (repo / name).write_text("reviewed")
            c = commit("review")
            (repo / sorted(v.CHANGES)[0]).write_text("other candidate")
            wrong = commit("other")
            git("switch", "--detach", b)
            (repo / "intervening").write_text("separate PR")
            p = commit("dev moved")
            git("restore", "--source", c, "--", *v.CHANGES)
            m = commit("fix(admin): synthetic (#118)")
            git("update-ref", "refs/remotes/origin/dev", m)
            pins = dict(pr=118, candidate=c, merge=m, parent=p, base=b,
                        candidate_tree=git("rev-parse", c + "^{tree}"), tree=git("rev-parse", m + "^{tree}"))
            v.check_history(repo, pins)
            with self.assertRaisesRegex(ValueError, "wrong PR"):
                v.check_history(repo, dict(pins, pr=119))
            with self.assertRaisesRegex(ValueError, "wrong squash parent"):
                v.check_history(repo, dict(pins, parent=b))
            with self.assertRaisesRegex(ValueError, "wrong candidate base"):
                v.check_history(repo, dict(pins, base=p))
            with self.assertRaisesRegex(ValueError, "delta"):
                v.check_history(repo, dict(pins, candidate=wrong, candidate_tree=git("rev-parse", wrong + "^{tree}")))
            git("switch", "--detach", p)
            git("restore", "--source", c, "--", *v.CHANGES)
            (repo / "extra").write_text("unreviewed")
            extra = commit("fix(admin): synthetic (#118)")
            git("update-ref", "refs/remotes/origin/dev", extra)
            with self.assertRaisesRegex(ValueError, "delta"):
                v.check_history(repo, dict(pins, merge=extra, tree=git("rev-parse", extra + "^{tree}")))


if __name__ == "__main__":
    unittest.main()
