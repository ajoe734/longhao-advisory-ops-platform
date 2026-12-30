"""Restart state for the synthetic HTTP composition. No provider credentials or executable serialization."""
from __future__ import annotations

from contextlib import closing, contextmanager
from copy import copy
from dataclasses import asdict
from datetime import datetime
import json
import sqlite3

from longhao_platform.types import PlatformError


def _encode(service):
    def period(key):
        return [*key, service.activations[key]]

    return json.dumps({
        "version": 2,
        "bindings": [[asdict(row) for row in (*service.replaced.get(key, ()), current)]
                     for key, current in service.records.items()],
        "requests": list(service.requests.items()),
        "handoffs": list(service.handoffs.items()),
        "periods": [period(key) for key in service.activations],
        "current": [[*key, row["command"][0]] for key, row in service.sync.items()],
        "retries": list(service.sync_retries.items()),
        "consumed": sorted(service.consumed_non_execution),
    }, default=datetime.isoformat, allow_nan=False, separators=(",", ":"))


def _restore(service, payload, tenant):
    from .service import Selection

    data = json.loads(payload)
    if data["version"] not in (1, 2):
        raise ValueError("Unknown subscription checkpoint format")

    def binding(row):
        if row["tenant_id"] != tenant:
            raise ValueError("Wrong subscription tenant")
        return Selection(**{**row, "selections": tuple(row["selections"]), "portfolios": tuple(row["portfolios"])})

    def scope(key):
        return key[0], key[1], tuple(key[2])

    records, replaced, activations = {}, {}, {}
    for history in data["bindings"]:
        *old, current = map(binding, history)
        key = tenant, current.application_id
        records[key] = current
        if old:
            replaced[key] = tuple(old)
    for owner, app, rights, row in data["periods"]:
        row["command"] = tuple(map(tuple, row["command"]))
        for name, value in row.items():
            if name.endswith("_at") and value is not None:
                row[name] = datetime.fromisoformat(value)
        activations[owner, app, tuple(rights)] = row
    service.records, service.replaced = records, replaced
    service.requests = {tuple(key): (tuple(fp), app) for key, (fp, app) in data["requests"]}
    service.handoffs = {tuple(key): app for key, app in data["handoffs"]}
    service.activations = activations
    service.sync = {(key[0], key[1]): activations[scope(key)] for key in data["current"]}
    # A v1 reservation still prevents another send, but cannot prove payload equality.
    if data["version"] == 1:
        service.sync_retries = {tuple(key): (scope(value), None) for key, value in data["retries"]}
    else:
        service.sync_retries = {tuple(key): (scope(value), digest) for key, (value, digest) in data["retries"]}
    service.consumed_non_execution = set(map(tuple, data["consumed"]))


class Checkpoint:
    """Serialize binding updates. Commit the send reservation before crossing the provider boundary."""

    def __init__(self, path, tenant, service):
        self.path, self.tenant = path, tenant
        self.db = None
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS subscriptions (tenant TEXT PRIMARY KEY, revision INTEGER, payload TEXT)")
            db.execute("INSERT OR IGNORE INTO subscriptions VALUES (?, 0, ?)", (tenant, _encode(service)))
            self._load(db, service)

    def _load(self, db, service):
        self.revision, self.payload = db.execute(
            "SELECT revision, payload FROM subscriptions WHERE tenant=?", (self.tenant,)
        ).fetchone()
        _restore(service, self.payload, self.tenant)

    def snapshot(self, service):
        """Read one committed tenant revision without touching an in-flight writer."""
        reader = copy(service)
        reader._checkpoint = None
        with closing(sqlite3.connect(self.path)) as db:
            payload, = db.execute(
                "SELECT payload FROM subscriptions WHERE tenant=?", (self.tenant,)
            ).fetchone()
        _restore(reader, payload, self.tenant)
        return reader

    def save(self, service):
        payload = _encode(service)
        if payload == self.payload:
            return
        changed = self.db.execute(
            "UPDATE subscriptions SET payload=?, revision=revision+1 WHERE tenant=? AND revision=?",
            (payload, self.tenant, self.revision),
        )
        if changed.rowcount != 1:
            raise PlatformError(409, "subscription_state_changed", "申辦狀態已更新，請重新查詢。")
        self.db.commit()
        self.revision += 1
        self.payload = payload

    @contextmanager
    def transaction(self, service):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN IMMEDIATE")
            self._load(db, service)
            self.db = db
            try:
                yield
                self.save(service)
            except BaseException:
                db.rollback()
                self._load(db, service)
                raise
            finally:
                self.db = None
