"""UX5-OPS W05. Synthetic, hosted PostgreSQL only. No caller-supplied database or dump."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path

from scripts.recovery_drill import DrillError, FORMAT_VERSION, SOURCES, _require, _verify_manifest

DUMP, CONTROLS = SOURCES["governance"]


def hosted() -> bool:
    return (os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and os.environ.get("GITHUB_JOB") == "contracts-and-documentation")


def _seal(folder: Path, dump: bytes, before: dict) -> dict:
    _require(dump.startswith(b"PGDMP"), "invalid_dump")
    files = {DUMP: dump, CONTROLS: json.dumps(before, sort_keys=True).encode()}
    trusted = {"format_version": FORMAT_VERSION,
               "sha256": {name: sha256(content).hexdigest() for name, content in files.items()}}
    for name, content in files.items():
        (folder / name).write_bytes(content)
    (folder / "manifest.json").write_text(json.dumps(trusted), encoding="utf-8")
    return trusted


def _verified_dump(folder: Path, trusted: dict) -> bytes:
    _verify_manifest(folder, trusted, "governance")
    # Feed these exact bytes to pg_restore rather than reopening an archive by name.
    for name in (CONTROLS, DUMP):
        try:
            content = (folder / name).read_bytes()
        except FileNotFoundError:
            raise DrillError(f"missing:{name}") from None
        _require(sha256(content).hexdigest() == trusted["sha256"][name], f"corrupt:{name}")
    return content
