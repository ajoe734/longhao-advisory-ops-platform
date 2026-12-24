"""Observe the existing per-directory audit invocation without changing PG fixtures."""
from tests.modules.audit.persistence_receipt import PersistenceReceipt


def pytest_configure(config):
    config.pluginmanager.register(PersistenceReceipt(config))
