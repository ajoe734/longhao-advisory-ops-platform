"""DEV-9. Synthetic identities and isolated PostgreSQL only."""
from types import SimpleNamespace

import pytest

from modules.aml_cft import plugin


def test_production_requires_explicit_postgres(monkeypatch):
    monkeypatch.delenv("LONGHAO_M04_DATABASE_URL", raising=False)
    runtime = SimpleNamespace(config=SimpleNamespace(environment="production", synthetic_providers=False))
    with pytest.raises(RuntimeError, match="LONGHAO_M04_DATABASE_URL"):
        plugin.register(runtime)
