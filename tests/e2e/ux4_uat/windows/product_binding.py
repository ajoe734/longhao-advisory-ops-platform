"""Verify the Supervisor-supplied UX4-UAT squash against trusted local Git history."""
from dataclasses import dataclass
import re
import subprocess

FIXES = ("1e747292efba216cf721cfa2e3774b90f780fa75", "ae1c3f6943bb42c2deda2138103c99c7c306d000")


def add_binding(parser, *, required=True):
    parser.add_argument("--candidate-sha", required=required, help="reviewed UX4-UAT head (tool checkout)")
    parser.add_argument("--product-sha", required=required, help="Supervisor-confirmed UX4-UAT squash on dev")
    parser.add_argument("--uat-pr", required=required, type=int, help="merged UX4-UAT PR number")


@dataclass(frozen=True)
class Binding:
    candidate_sha: str
    product_sha: str
    uat_pr: int

    def verify(self, root, tool_sha):
        def git(*args):
            return subprocess.check_output(
                ["git", "--no-replace-objects", *args], cwd=root, stderr=subprocess.DEVNULL
            ).decode("utf-8").strip()

        candidate, product = self.candidate_sha, self.product_sha
        if (not all(re.fullmatch("[0-9a-f]{40}", s) for s in (candidate, product))
                or candidate != tool_sha or product == candidate or self.uat_pr <= 0):
            raise ValueError("expected distinct reviewed tool and merged product revisions")
        history = git("rev-list", "--first-parent", "refs/remotes/origin/dev").splitlines()
        if product not in history or candidate in history:
            raise ValueError("expected dev squash and separate reviewed branch head")
        ancestors = history[history.index(product) + 1:]
        if not set(FIXES).issubset(ancestors):
            raise ValueError("missing #105 or #106 in merged history")
        subject = git("show", "-s", "--format=%s", product)
        if (git("show", "-s", "--format=%P", product) != ancestors[0]
                or not subject.startswith("UX4-UAT｜") or not subject.endswith(f" (#{self.uat_pr})")):
            raise ValueError("wrong squash or PR number")
        if (git("merge-base", candidate, ancestors[0]) != ancestors[0]
                or git("rev-parse", candidate + "^{tree}") != git("rev-parse", product + "^{tree}")):
            raise ValueError("merge does not match reviewed candidate and base")
