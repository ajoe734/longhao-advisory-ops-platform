"""Rebuild from the pinned commit and exercise the actual candidate outside the live tree."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from refund_candidate import BASE, check, git, rebuild


def test_isolated_replay_and_payment_scope(tmp_path):
    root = tmp_path / "candidate"
    candidate = rebuild(root)
    assert candidate != git(root, "rev-parse", BASE + "^{tree}").decode().strip()
    assert git(root, "rev-parse", "HEAD").decode().strip() == BASE
    git(root, "diff", "--cached", "--check")
    with pytest.raises(FileExistsError):
        rebuild(root)
    check(root, "tests/modules/aml_cft/test_ux5_refund_payment_scope.py")
    check(root, "tests/modules/refund/test_refund_intent.py", "-k", "bound_intent")
    assert git(root, "write-tree").decode().strip() == candidate
