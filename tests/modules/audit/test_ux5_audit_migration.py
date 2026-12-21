"""UC-20 numbered migrations only. Offline checks never claim runtime RLS."""
import os
import re
import subprocess

import pytest

from database.tools.verify_database import ROOT, numbered_migrations
from tests.modules.audit.verify_population_schema import binaries


@pytest.fixture
def offline(tmp_path):
    pg = binaries()
    if not pg:
        pytest.skip("PostgreSQL 16+ required for offline migration checks")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env["LC_ALL"] = "C"
    data = tmp_path / "data"
    subprocess.run([pg / "initdb", "-D", data, "-U", "postgres", "-A", "trust",
                    "--no-locale", "-E", "UTF8"], check=True, env=env, capture_output=True)

    def execute(*parts, refusal=None):
        # Separate complete files by blank lines, retaining transaction boundaries.
        script = "\n\n".join("\n".join(line for line in part.splitlines() if line.strip())
                              for part in parts) + "\n\n"
        result = subprocess.run(
            [pg / "postgres", "--single", "-j", "-D", data, "-c", "log_min_messages=notice",
             "-c", "shared_memory_type=mmap", "-c", "dynamic_shared_memory_type=mmap", "postgres"],
            input=script, text=True, check=True, capture_output=True, env=env,
        )
        errors = [line for line in result.stderr.splitlines() if re.search(r"\b(ERROR|FATAL|PANIC):", line)]
        if refusal:
            assert len(errors) == 1 and refusal in errors[0], errors
        else:
            assert not errors, errors
        return result.stderr

    return execute


def test_numbered_install_supports_repository(offline):
    # PostgresRepository.transaction resolves these relations before any handler runs.
    offline(*(path.read_text() for path in numbered_migrations()), """
        SET ROLE longhao_m14;
        SELECT 'internal_audit.plan'::regclass, 'internal_audit.scope'::regclass,
               'internal_audit.sample'::regclass, 'internal_audit.record'::regclass,
               'internal_audit.population'::regclass, 'internal_audit.selection'::regclass,
               'internal_audit.sample_capture'::regclass, 'internal_audit.sample_lock'::regclass;
    """)
