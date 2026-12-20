"""Offline tests only. Never browser evidence or an acceptance decision."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import verify as v


class HistoryTests(unittest.TestCase):
    def test_real_pr118_and_original_refusal(self):
        pins = v.verify_binding()
        code = v.git(v.ROOT, "show", pins["merge"] + ":tests/e2e/ux4_uat/windows/product_binding.py")
        namespace = {}
        exec(code, namespace)
        with self.assertRaisesRegex(ValueError, "wrong squash or PR number"):
            namespace["Binding"](pins["candidate"], pins["merge"], 118).verify(v.ROOT, pins["candidate"])

    def test_export(self):
        with tempfile.TemporaryDirectory() as work:
            self.assertEqual(v.export_product(Path(work) / "product"), 1192)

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
