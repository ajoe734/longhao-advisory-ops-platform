"""Windows forensics runner for UX4-UAT-F20-FOCUS (PR #117), dev tooling card
UX4-UAT-F20-FOCUS-DEV.

This script never substitutes for the original card's acceptance. It:

  1. verifies, offline, that a fixed merge commit (``M``) and a fixed
     pre-merge candidate commit (``C``) for PR #117 are what they claim to
     be, refusing to continue on a missing git object or a wrong version;
  2. exports the product at ``M`` with ``git archive`` into an isolated
     directory and builds the admin app there, never importing whatever is
     currently checked out on ``dev``;
  3. boots the real backend (``PlatformRuntime`` / ``create_app``) from that
     export with the official M09 synthetic channel-send provider forced to
     time out, and seeds a multi-row delivery/unknown queue through the
     product's own synthetic seeding API (no ad hoc fixture rows);
  4. drives ``browser.mjs`` against the live admin app to capture the Enter
     + Shift+Tab focus-forensics protocol for query_original and handoff;
  5. writes a receipt (``receipt.json`` + per-file digests) that always
     keeps ``acceptance: "pending"`` - this tool's exit code 0 is a smoke
     result, not UX4-UAT-F20-FOCUS's ``operational_acceptance_sha`` or
     ``ux_v4_acceptance_report``.

On any failure the evidence directory and receipt are still written with
``outcome: "failed"`` so a reviewer can inspect exactly how far the run got;
nothing is deleted on failure.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import platform
import re
import socket
import subprocess
import sys
import tarfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inspect_receipt import RECEIPT_SCHEMA, sha256_file  # noqa: E402

TOOL_VERSION = "1.0.0"
FIXED_PR = 117
MERGE_SHA = "023a7f0279880436335ec121d4e6e81297397553"
CANDIDATE_SHA = "40673a961a5fb30d9df5776b551086196196a374"
SUBJECT_PREFIX = "fix(UX4-UAT-F20-FOCUS)"
ARTIFACT_PATHS = (
    "apps/admin/src/features/recovery/RecoveryWorkbench.tsx",
    "apps/admin/tests/recovery-return-focus.mjs",
)
SHA_RE = re.compile(r"[0-9a-f]{40}")
HERE = Path(__file__).resolve().parent


class BindingError(RuntimeError):
    """The fixed PR #117 product/candidate relationship could not be verified."""


class ToolFailure(RuntimeError):
    """A later stage (export, build, seed, browser) failed after binding passed."""


class PreflightError(RuntimeError):
    """A prerequisite (Windows desktop, git, node) for a real run is missing."""


def now():
    return datetime.now(timezone.utc).isoformat()


def _git(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    return result.returncode, result.stdout, result.stderr


def ensure_object(repo, sha):
    """Refuse to continue on a missing object instead of silently skipping it."""
    code, _, _ = _git(repo, "cat-file", "-e", sha)
    if code == 0:
        return True
    code, _, err = _git(repo, "fetch", "--quiet", "origin", sha)
    if code != 0:
        raise BindingError(
            f"missing git object {sha}; fetch from origin failed ({err.strip()}). "
            "Refusing to continue without trustworthy history."
        )
    code, _, _ = _git(repo, "cat-file", "-e", sha)
    if code != 0:
        raise BindingError(f"missing git object {sha} even after fetching from origin")
    return True


def verify_binding(repo, merge_sha=MERGE_SHA, candidate_sha=CANDIDATE_SHA, uat_pr=FIXED_PR,
                    artifact_paths=ARTIFACT_PATHS):
    """Verify the fixed PR #117 merge/candidate relationship. Never skips a check.

    1. both commits exist (or are fetched) - never silently skipped for a missing object
    2. merge_sha is reachable on origin/dev (it was actually merged)
    3. candidate_sha is NOT reachable on origin/dev (it is the pre-squash branch head)
    4. merge_sha's subject names this exact PR
    5. merge_sha is a single-parent squash commit
    6. candidate_sha and merge_sha share a common ancestor that is itself on origin/dev
       (same lineage, not a coincidental/forged commit)
    7. candidate_sha and merge_sha agree on every artifact path this PR touched
       (same final content for the files that matter, even though squash-merge
       means their full trees generally differ)
    """
    if not (SHA_RE.fullmatch(merge_sha) and SHA_RE.fullmatch(candidate_sha)):
        raise BindingError("merge_sha and candidate_sha must be 40-hex commit ids")
    if merge_sha == candidate_sha:
        raise BindingError("merge_sha and candidate_sha must be distinct; wrong version")

    ensure_object(repo, merge_sha)
    ensure_object(repo, candidate_sha)

    code, _, _ = _git(repo, "merge-base", "--is-ancestor", merge_sha, "origin/dev")
    if code != 0:
        raise BindingError(f"{merge_sha} is not reachable on origin/dev; wrong merge version")

    code, _, _ = _git(repo, "merge-base", "--is-ancestor", candidate_sha, "origin/dev")
    if code == 0:
        raise BindingError(f"{candidate_sha} is already on origin/dev; expected a pre-merge candidate head")

    code, subject, _ = _git(repo, "log", "-1", "--format=%s", merge_sha)
    subject = subject.strip()
    if not (subject.startswith(SUBJECT_PREFIX) and subject.endswith(f" (#{uat_pr})")):
        raise BindingError(f"merge commit subject does not match PR #{uat_pr}: {subject!r}")

    code, parents, _ = _git(repo, "log", "-1", "--format=%P", merge_sha)
    parents = parents.split()
    if len(parents) != 1:
        raise BindingError(f"expected a single-parent squash commit for {merge_sha}, found {len(parents)} parents")
    merge_parent = parents[0]

    code, common_ancestor, _ = _git(repo, "merge-base", candidate_sha, merge_sha)
    common_ancestor = common_ancestor.strip()
    if not common_ancestor:
        raise BindingError("candidate and merge commit share no common ancestor")
    code, _, _ = _git(repo, "merge-base", "--is-ancestor", common_ancestor, "origin/dev")
    if code != 0:
        raise BindingError("candidate and merge commit's common ancestor is not reachable on origin/dev")

    for path in artifact_paths:
        code, _, _ = _git(repo, "diff", "--exit-code", candidate_sha, merge_sha, "--", path)
        if code != 0:
            raise BindingError(f"candidate and merge commit disagree on {path}; wrong candidate for this merge")

    code, tree, _ = _git(repo, "rev-parse", f"{merge_sha}^{{tree}}")
    return {
        "merge_sha": merge_sha, "candidate_sha": candidate_sha, "uat_pr": uat_pr,
        "merge_parent": merge_parent, "common_ancestor": common_ancestor,
        "tree": tree.strip(), "subject": subject,
    }


def tool_revision():
    """This tool's own commit, so the receipt records tool version separately
    from the product version it verified - never the other way around."""
    code, sha, _ = _git(HERE, "rev-parse", "HEAD")
    if code != 0:
        return "unknown"
    code, dirty, _ = _git(HERE, "status", "--porcelain", "--", str(HERE))
    sha = sha.strip()
    return f"{sha}-dirty" if code == 0 and dirty.strip() else sha


def export_product(repo, merge_sha, dest_dir):
    """Export the product at ``merge_sha`` only. Never falls through to a
    working-tree copy, so the export cannot accidentally pick up dev's
    current (different) state of these files."""
    dest_dir = Path(dest_dir)
    if dest_dir.exists() and any(dest_dir.iterdir()):
        raise ToolFailure(f"export destination is not empty: {dest_dir}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    archive = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", merge_sha], capture_output=True)
    if archive.returncode != 0:
        raise ToolFailure(f"git archive failed for {merge_sha}: {archive.stderr.decode(errors='replace')}")
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as archive_file:
        archive_file.extractall(dest_dir, filter="data")
    marker = dest_dir / "apps" / "admin" / "package.json"
    if not marker.is_file():
        raise ToolFailure(f"export of {merge_sha} is missing {marker.relative_to(dest_dir)}")
    return dest_dir


def build_admin(export_dir, log_path):
    admin_dir = Path(export_dir) / "apps" / "admin"
    npm = "npm.cmd" if os.name == "nt" else "npm"
    with open(log_path, "wb") as log:
        for args in (["install"], ["run", "build"]):
            result = subprocess.run([npm, *args], cwd=admin_dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            log.write(f"$ npm {' '.join(args)}\n".encode())
            log.write(result.stdout)
            log.write(b"\n")
            if result.returncode != 0:
                raise ToolFailure(f"npm {' '.join(args)} failed (exit {result.returncode}); see {log_path.name}")
    dist = admin_dir / "dist" / "index.html"
    if not dist.is_file():
        raise ToolFailure(f"build did not produce {dist.relative_to(export_dir)}")
    return admin_dir / "dist"


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


SEED_CHILD_TEMPLATE = '''
"""Child process: boot the exported product, force M09 timeouts, seed a
multi-row delivery/unknown recovery queue through the official synthetic
provider and API, then serve it. Spawned by run_windows.py only - never run
this file directly."""
import json
import os
import sys

os.environ["LONGHAO_ADMIN_ROOT"] = {admin_root!r}
os.environ.setdefault("LONGHAO_ENV", "test")
os.environ.setdefault("LONGHAO_SYNTHETIC_PROVIDERS", "true")

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from longhao_platform.synthetic_seed import Seeder, publish_research, seed_app
from modules.legendflow_delivery.ports import SendOutcome


def main():
    runtime = PlatformRuntime.bootstrap()
    app = create_app(runtime)
    world = existing_world(runtime)
    world.service("M09", "channel_send").send = lambda *_: SendOutcome("timeout")
    summary = seed_app(app, runtime)
    if summary["failures"]:
        raise RuntimeError("synthetic fixture failed to load: " + repr(summary["failures"]))

    from fastapi.testclient import TestClient
    with TestClient(app) as client:
        seeder = Seeder(client, world)
        for index in range({rows}):
            publish_research(seeder, instrument=str(9000 + index), title="合成F20取證研究 " + str(index + 1))
        page = seeder.call("delivery-operator", "GET",
                            "/operations/recovery?kind=delivery&state=unknown&limit=200")
    print(json.dumps({{"ready": True, "seeded_ids": [row["id"] for row in page.body["items"]]}}), flush=True)

    import uvicorn
    config = uvicorn.Config(app, host="127.0.0.1", port={port}, log_config=None)
    uvicorn.Server(config).run()


if __name__ == "__main__":
    main()
'''


@contextmanager
def serve_exported_product(export_dir, dist_dir, rows, port):
    """Serve the product exported at the fixed merge SHA in a child process
    whose PYTHONPATH points only at that export - the parent process (and
    whatever dev checkout it runs from) is never imported into the server."""
    api_src = Path(export_dir) / "apps" / "api" / "src"
    script = Path(export_dir) / "_seed_and_serve.py"
    script.write_text(SEED_CHILD_TEMPLATE.format(admin_root=str(dist_dir), rows=rows, port=port), encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(api_src)
    child = subprocess.Popen(
        [sys.executable, str(script)], cwd=export_dir, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        ready_line = child.stdout.readline()
        if not ready_line:
            raise ToolFailure("server process exited before announcing readiness")
        ready = json.loads(ready_line)
        if not ready.get("ready"):
            raise ToolFailure(f"server process did not report ready: {ready_line!r}")
        yield f"http://127.0.0.1:{port}", ready.get("seeded_ids", [])
    finally:
        child.terminate()
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()


def environment_versions():
    def version(*args):
        try:
            return subprocess.run(args, capture_output=True, text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None

    return {
        "system": platform.system(), "release": platform.release(), "machine": platform.machine(),
        "python": sys.version.split()[0], "node": version("node", "--version"),
        "npm": version("npm.cmd" if os.name == "nt" else "npm", "--version"),
        "hostname": socket.gethostname(),
    }


def is_windows_desktop():
    return sys.platform == "win32" and platform.system() == "Windows"


def preflight(require_windows=True):
    if require_windows and not is_windows_desktop():
        raise PreflightError("Windows desktop required for a real forensics run")
    if not all(_which(name) for name in ("git", "node")):
        raise PreflightError("Git and Node are required")


def _which(name):
    import shutil
    return shutil.which(name) or shutil.which(name + ".cmd" if os.name == "nt" else name)


def digest_evidence_files(evidence_dir):
    """Digest only the forensics evidence, not the throwaway product export
    (which can contain a full node_modules tree) sitting beside it."""
    evidence_dir = Path(evidence_dir)
    files = {}
    for path in sorted(evidence_dir.rglob("*")):
        if not path.is_file() or path.name == "receipt.json":
            continue
        relative = path.relative_to(evidence_dir)
        if relative.parts[0] == "export":
            continue
        files[str(relative)] = sha256_file(path)
    return files


def write_receipt(evidence_dir, *, binding, started_utc, stage, outcome, windows_executed, checks, rows_seeded=None):
    evidence_dir = Path(evidence_dir)
    receipt = {
        "schema": RECEIPT_SCHEMA,
        "tool_version": TOOL_VERSION,
        "tool_sha": tool_revision(),
        "product": binding,
        "environment": environment_versions(),
        "started_utc": started_utc,
        "ended_utc": now(),
        "stage": stage,
        "outcome": outcome,
        "windows_executed": windows_executed,
        "rows_seeded": rows_seeded,
        "checks": checks,
        "files": digest_evidence_files(evidence_dir),
        "acceptance": "pending",
    }
    path = evidence_dir / "receipt.json"
    path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    return receipt


def new_evidence_dir(out_root):
    stamp = now().replace(":", "").replace("-", "").replace(".", "")
    evidence_dir = Path(out_root) / f"f20-focus-{stamp}"
    evidence_dir.mkdir(parents=True, exist_ok=False)
    return evidence_dir


def run(args):
    started_utc = now()
    evidence_dir = new_evidence_dir(args.out)
    stage = "binding"
    windows_executed = is_windows_desktop()
    binding = {"merge_sha": args.merge_sha, "candidate_sha": args.candidate_sha, "uat_pr": FIXED_PR,
               "merge_parent": None, "common_ancestor": None, "tree": None, "subject": None}

    def finish(outcome, checks, rows_seeded=None):
        # A non-Windows invocation can only ever record "not_executed": it must
        # never masquerade as a real passed/failed forensics attempt.
        final_outcome = outcome if windows_executed else "not_executed"
        return write_receipt(evidence_dir, binding=binding, started_utc=started_utc, stage=stage,
                             outcome=final_outcome, windows_executed=windows_executed, checks=checks,
                             rows_seeded=rows_seeded)

    try:
        preflight(require_windows=not args.allow_non_windows)
        binding = verify_binding(args.repo, args.merge_sha, args.candidate_sha)

        stage = "export"
        export_dir = export_product(args.repo, binding["merge_sha"], evidence_dir / "export")

        stage = "build"
        build_admin(export_dir, evidence_dir / "build.log")
        dist_dir = export_dir / "apps" / "admin" / "dist"

        stage = "serve"
        port = free_port()
        with serve_exported_product(export_dir, dist_dir, args.rows, port) as (base_url, seeded_ids):
            stage = "browser"
            browser_log = evidence_dir / "browser.log"
            result = subprocess.run(
                ["node", str(HERE / "browser.mjs"), "--base-url", base_url, "--out", str(evidence_dir),
                 "--rows", str(len(seeded_ids)), "--admin-dir", str(export_dir / "apps" / "admin")],
                capture_output=True, text=True,
            )
            browser_log.write_text(result.stdout + result.stderr, encoding="utf-8")
            if result.returncode != 0:
                raise ToolFailure(f"browser.mjs exited {result.returncode}; see browser.log")

        checks_path = evidence_dir / "browser.json"
        checks = json.loads(checks_path.read_text(encoding="utf-8"))["checks"] if checks_path.is_file() else {}
        stage = "receipt"
        receipt = finish("passed", checks, rows_seeded=len(seeded_ids))
        print(f"{receipt['outcome'].upper()} (smoke only, acceptance pending): {evidence_dir}")
        return 0
    except Exception as exc:  # noqa: BLE001 - always preserve evidence on any failure
        (evidence_dir / "failure.txt").write_text(f"stage={stage}\n{exc}\n", encoding="utf-8")
        receipt = finish("failed", {})
        print(f"{receipt['outcome'].upper()} at stage={stage}: {exc}\nEvidence kept at: {evidence_dir}",
              file=sys.stderr)
        return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", default=Path(__file__).resolve().parents[2], help="repo root containing .git")
    parser.add_argument("--merge-sha", default=MERGE_SHA)
    parser.add_argument("--candidate-sha", default=CANDIDATE_SHA)
    parser.add_argument("--out", default=str(Path.cwd() / "evidence"), help="directory to create a new evidence run under")
    parser.add_argument("--rows", type=int, default=12, help="synthetic delivery/unknown rows to seed")
    parser.add_argument("--allow-non-windows", action="store_true",
                        help="skip the Windows-desktop preflight check (offline/dev testing only; "
                             "a run started this way must still be reported as not acceptance evidence)")
    args = parser.parse_args(argv)
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
