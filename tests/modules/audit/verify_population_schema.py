"""Execute the proposal only in a fresh synthetic PostgreSQL cluster. No DSN input."""
from __future__ import annotations

import argparse
import os
import re
import shlex
import subprocess
import tempfile
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DB = ROOT / "database"
UX4 = DB / "proposals/ux-v4/audit/001_audit_plan.sql"
PROPOSAL = DB / "proposals/ux-v5/audit/population-lock.sql"
SCHEMA = [*sorted((DB / "migrations").glob("*.sql")), UX4, PROPOSAL]


def binaries() -> Path | None:
    paths = [Path("/usr/lib/postgresql/16/bin")]
    bundled = find_spec("pgserver")
    if bundled and bundled.origin:
        paths.append(Path(bundled.origin).parent / "pginstall/bin")
    paths.extend(sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True))
    for path in paths:
        if (path / "postgres").is_file():
            version = subprocess.check_output([path / "postgres", "--version"], text=True)
            if int(version.split()[2].split(".")[0]) >= 16:
                return path
    return None


def execute(bindir: Path, cases: str, *, standalone: bool) -> None:
    # No inherited libpq settings, configured DB, external host or reusable data.
    env = {key: val for key, val in os.environ.items() if not key.startswith("PG")}
    env["LC_ALL"] = "C"
    parts = [path.read_text(encoding="utf-8") for path in SCHEMA] + [cases]
    with tempfile.TemporaryDirectory(prefix="ux5-audit-") as tmp:
        data = Path(tmp) / "data"

        def run(program, *args, script=None):
            result = subprocess.run(
                [bindir / program, *args], env=env, input=script, capture_output=True, text=True, check=False,
            )
            errors = [line for line in result.stderr.splitlines() if re.search(r"\b(ERROR|FATAL|PANIC):", line)]
            if result.returncode or errors:
                detail = "\n".join(errors) or result.stderr[-1000:]
                raise RuntimeError(f"{program} failed ({result.returncode})\n{detail}")
            return result.stderr

        run("initdb", "-D", data, "-A", "trust", "-U", "postgres", "-E", "UTF8", "--no-locale")
        if standalone:
            # -j delimits commands by a semicolon and an empty line. Preserve
            # SQL comments, dollar bodies and transaction boundaries in each file.
            script = "\n\n".join("\n".join(line for line in part.splitlines() if line.strip())
                                  for part in parts) + "\n\n"
            notices = run("postgres", "--single", "-j", "-D", data, "-c", "log_min_messages=notice",
                          "-c", "shared_memory_type=mmap", "-c", "dynamic_shared_memory_type=mmap",
                          "postgres", script=script)
        else:
            # Hosted runner only. An owner-only directory and Unix socket, no TCP.
            run("pg_ctl", "-D", data, "-l", Path(tmp) / "server.log", "-w", "start",
                "-o", f"-h '' -k {shlex.quote(tmp)}")
            try:
                notices = run("psql", "-X", "-q", "-v", "ON_ERROR_STOP=on", "-h", tmp, "-U", "postgres",
                              "-d", "postgres", script="\n".join(parts))
            finally:
                run("pg_ctl", "-D", data, "-m", "fast", "-w", "stop")

    expected = cases.count("SELECT pg_temp.verify(") + cases.count("SELECT pg_temp.reject(")
    passed = re.findall(r"NOTICE:\s+AUDIT-PASS: (.+)", notices)
    if not expected or len(passed) != expected:
        raise AssertionError(f"observed {len(passed)} of {expected} checks")
    print("\n".join(passed))
    version = subprocess.check_output([bindir / "postgres", "--version"], text=True).strip()
    print(f"{version}: {expected} checks passed. Runtime RLS {'NOT RUN (standalone)' if standalone else 'checked'}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--standalone", action="store_true", help="offline engine only, no runtime RLS")
    mode.add_argument("--ephemeral", action="store_true", help="disposable normal PG on an authorized runner")
    args = parser.parse_args()
    pg = binaries()
    if pg is None:
        raise SystemExit("NOT RUN: PostgreSQL 16+ binaries required")
    from tests.modules.audit.test_ux5_population_schema import cases

    execute(pg, cases(rls=args.ephemeral), standalone=args.standalone)
