"""Exercise ci.yml's actual UX5 commands offline, without starting any listener."""
from pathlib import Path
import subprocess

import yaml

import receipt


CI = yaml.load((receipt.ROOT / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
SUITE = "tests/e2e/ux5_uat"


def test_one_candidate_job_without_path_routing():
    # No change classifier: tool-only, product-only and mixed PRs share one execution.
    assert CI["on"]["pull_request"] == ""
    jobs = CI["jobs"]
    entries = [key for key, job in jobs.items() for step in job["steps"]
               for _ in range(step.get("run", "").count(f"{SUITE}/test_runner.py"))]
    assert entries == ["ux5-uat"]
    job = jobs["ux5-uat"]
    assert not {"if", "needs", "strategy", "continue-on-error"}.intersection(job)
    assert job["env"]["UX5_SHA"] == "${{ github.event.pull_request.head.sha || github.sha }}"
    checkouts = [step for step in job["steps"] if step.get("uses", "").startswith("actions/checkout@")]
    checkout, = checkouts
    assert checkout["with"]["ref"] == "${{ env.UX5_SHA }}"
    assert checkout["with"]["persist-credentials"] == "false"
