"""Synthetic UC-21-D/E/F/G originals for the development world.

Every case, person, policy version and date here is invented. Duties map each action to one
fixed persona so separation of duties can be exercised; the rights matrix itself is still
pending approval. Evidence and receipts advance only with the case's committed history, so a
page refresh or a replay can never move a case forward.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
from threading import RLock
from typing import Any, Callable, Mapping
from uuid import UUID, uuid5

from longhao_platform.store import InMemoryAtomicStore
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.synthetic_world import SyntheticWorld
from longhao_platform.types import Principal, utc_now

from . import privacy, security_incident, vendor
from .cases import recorded
from .drill_ports import DrillAccess, DrillSource
from .privacy_ports import Original, Receipt as PrivacyReceipt, ScopeItem, SyntheticExpiredContract
from .security_incident_ports import Evidence, Impact, Notice, Receipt as IncidentReceipt
from .synthetic_drill import SyntheticDrills
from .vendor_ports import ExitReceipt, Terms, VendorScope

_NAMESPACE = UUID("2c1f3f52-0c53-5b0a-9a55-4be1c1c0c921")
POLICY = "SYNTHETIC-TBD-1"  # No approved policy exists. Every screen shows this version as pending.

_HANDLER = ("platform-admin", "platform_admin")
_REVIEWER = ("compliance-reviewer", "compliance_reviewer")
_SUPERVISOR = ("compliance-supervisor", "compliance_supervisor")
_OWNER = ("cms-operator", "cms_operator")
_CONTRACT = ("contract-operator", "contract_operator")
_CONTRACT_SUPERVISOR = ("contract-supervisor", "contract_supervisor")
_SERVICE = (("service-agent", "service_agent"), ("service-supervisor", "service_supervisor"))
_AUDITOR = ("internal-auditor", "internal_auditor")
_FINANCE = ("finance-checker", "finance_checker")

INCIDENT_DUTIES = {
    "view": (_HANDLER, _REVIEWER, _SUPERVISOR), "investigation": (_HANDLER, _REVIEWER, _SUPERVISOR),
    "assess": (_HANDLER,), "contain": (_HANDLER,), "preserve": (_HANDLER,), "approve": (_SUPERVISOR,),
    "verify": (_REVIEWER,), "lookup": (_REVIEWER,), "notice": (_SUPERVISOR, _SERVICE[1]),
}
PRIVACY_DUTIES = {
    "view": (_OWNER, _REVIEWER, _SUPERVISOR), "case_view": _SERVICE, "assess": (_REVIEWER,), "approve": (_SUPERVISOR,),
    **{action: (_OWNER,) for action in ("receive", "refresh", "process", "reply", "lookup")},
}
VENDOR_DUTIES = {
    "view": (_CONTRACT, _CONTRACT_SUPERVISOR, _REVIEWER, _SUPERVISOR), "eligible": (_CONTRACT, _CONTRACT_SUPERVISOR),
    "approve": (_CONTRACT_SUPERVISOR,),
    **{action: (_CONTRACT,) for action in ("submit", "begin_exit", "check_exit", "escalate")},
}
DRILL_DUTIES = {
    "view": (_HANDLER, _SUPERVISOR, _FINANCE, _AUDITOR), "request": (_HANDLER,), "run": (_HANDLER,),
    "approve": (_SUPERVISOR,), "return": (_SUPERVISOR,), "verify": (_FINANCE,),
}


def _id(*parts: object) -> UUID:
    return uuid5(_NAMESPACE, ":".join(map(str, parts)))


def _sha(*parts: object) -> str:
    return sha256(":".join(map(str, ("synthetic", *parts))).encode()).hexdigest()


def _person(duty: tuple[str, str]) -> UUID:
    return PERSONAS_BY_KEY[duty[0]].id


class Duties:
    """One named person per duty, checked again on every call against their current roles."""

    def __init__(self, roster: Mapping[str, tuple[tuple[str, str], ...]], known: Callable[[UUID], bool]) -> None:
        self.roster = roster
        self.known = known

    def allowed(self, actor: Principal, uid: UUID, action: str) -> bool:
        return (actor.tenant_id == TENANT and self.known(uid)
                and any(_person(duty) == actor.actor_id and duty[1] in actor.roles
                        for duty in self.roster.get(action, ())))


class SyntheticGovernance:
    """The incident, privacy and vendor source ports, plus their receipts."""

    def __init__(self, store: InMemoryAtomicStore, *, contract_until: datetime | None = None) -> None:
        if contract_until is not None and contract_until.utcoffset() is None:
            raise ValueError("synthetic retention requires an aware deadline")
        self.contract_until = contract_until
        self.store = store
        self.opened = utc_now()
        self._issued: dict[tuple, Any] = {}
        self._lock = RLock()
        self._incidents = {_id("incident", name): name for name in ("unknown_scope", "known_scope")}
        self._requests = {_id("privacy", name): name for name in ("correct", "delete", "access", "stop_use")}
        self._vendors = {_id("vendor", name): name for name in ("terms", "translation", "storage")}
        # Receipts belong to one provider each. Every domain asks for "lookup", so split them.
        self.incident_receipts = _Lookup(self._notice_receipt)
        self.privacy_receipts = _Lookup(self._privacy_receipt)
        self.vendor_receipts = _Lookup(self._exit_receipt)

    def _state(self, aggregate: str, uid: UUID) -> dict:
        row = self.store.aggregate(TENANT, aggregate, uid)
        return row.state if row else {}

    def _once(self, key: tuple, build: Callable[[], Any]) -> Any:
        """Issue one immutable original for this exact step, however often it is read."""
        with self._lock:
            if key not in self._issued:
                self._issued[key] = build()
            return self._issued[key]

    # ---- UC-21-D
    def _escalated(self) -> dict[UUID, dict]:
        found = {}
        for uid in recorded(self.store, TENANT, vendor.AGGREGATE):
            handed = self._state(vendor.AGGREGATE, uid).get("escalation")
            if handed:
                found[UUID(handed["incident_id"])] = handed
        return found

    def incidents(self, tenant_id: UUID) -> tuple[UUID, ...]:
        return (*self._incidents, *self._escalated()) if tenant_id == TENANT else ()

    def knows_incident(self, uid: UUID) -> bool:
        return uid in self._incidents or uid in self._escalated()

    def impact(self, tenant_id: UUID, uid: UUID) -> Impact | None:
        if tenant_id != TENANT or not self.knows_incident(uid):
            return None
        name = self._incidents.get(uid, "vendor_exit")
        handed = None if uid in self._incidents else self._escalated()[uid]
        detected = datetime.fromisoformat(handed["at"]) if handed else self.opened - timedelta(hours=3)
        known = Impact(
            TENANT, uid, 1, {"unknown_scope": "monitor", "known_scope": "staff"}.get(name, "vendor"), detected,
            _person(_HANDLER), "待核定（合成）", _id(uid, "investigation"),
            ("合成客服匯出工具",) if handed is None else ("合成供應商儲存區",), ("聯絡資料（合成）",), ("合成測試客戶群",), (),
            POLICY, _sha(uid, "repair"),
            tuple(Notice(_id(uid, "notice", index), _id(uid, "audience", index), _sha(uid, "notice", index),
                         detected + timedelta(days=7)) for index in range(2)), True,
        )
        if name == "known_scope":
            return known
        revisions = self._state(security_incident.AGGREGATE, uid).get("revisions", [])
        secured = {item["action"] for row in revisions for item in row["history"]}
        if {"contain", "preserve"} <= secured:
            # The investigation finds the missing group only after the first containment.
            return replace(known, revision=2)
        return replace(known, groups=(), unresolved=("groups",), policy_version=None, repair_sha256=None, notices=None)

    def evidence(self, tenant_id: UUID, uid: UUID, action: str, version: int) -> Evidence | None:
        facts = self.impact(tenant_id, uid)
        if facts is None:
            return None
        history = [item for row in self._state(security_incident.AGGREGATE, uid).get("revisions", [])
                   if row["digest"] == facts.digest for item in row["history"]]
        approval = next((item["evidence_id"] for item in reversed(history) if item["action"] == "approve"), None)
        # The first repair of the staff report fails, so the return and the second check can be seen.
        failed = (self._incidents.get(uid) == "known_scope"
                  and not any(item["action"] == "verify" for item in history))
        outcome = {"contain": "contained", "preserve": "preserved", "approve": "approved",
                   "verify": "failed" if failed else "passed"}[action]
        return self._once(("evidence", uid, action, version, facts.digest), lambda: Evidence(
            TENANT, uid, action, version, facts.digest, _person(INCIDENT_DUTIES[action][0]),
            _id(uid, action, version), utc_now(), outcome, True, True,
            UUID(approval) if action == "verify" and approval else None))

    def _notice_receipt(self, uid: UUID, operation: UUID) -> IncidentReceipt | None:
        facts = self.impact(TENANT, uid)
        notice = next((item for item in (facts.notices if facts else None) or ()
                       if item.operation_id == operation), None)
        history = [item for row in self._state(security_incident.AGGREGATE, uid).get("revisions", [])
                   for item in row["history"]]
        approval = next((item["evidence_id"] for item in reversed(history) if item["action"] == "approve"), None)
        checked = sum(item.get("operation_id") == str(operation) for item in history)
        if notice is None or approval is None or checked == 0:
            return None  # The provider has not confirmed anything yet, so the result stays unknown.
        outcome = "sent" if checked == 1 else "delivered"
        return self._once(("notice", operation, approval, outcome), lambda: IncidentReceipt(
            TENANT, uid, UUID(approval), facts.digest, operation, notice.audience_id, notice.content_sha256,
            utc_now(), outcome, _id(operation, outcome), True, True))

    # ---- UC-21-E
    def requests(self, tenant_id: UUID) -> tuple[UUID, ...]:
        if tenant_id != TENANT:
            return ()
        followup = self._expired_contract()
        return tuple(self._requests) + ((followup.request_id,) if followup else ())

    def _expired_contract(self) -> Original | None:
        # OPS-02 TBD. Preserve the answered request. Re-evaluate only the exact retained version.
        until = self.contract_until
        if until is None or utc_now() < until:
            return None
        parent = _id("privacy", "delete")
        state = self._state(privacy.AGGREGATE, parent)
        if state.get("status") != "responded":
            return None
        original = self.read(TENANT, parent)
        item = next(row for row in original.scope if row.category == "contract")
        prior = state["plans"][state["processed_revision"] - 1]["material"]["items"]
        if (item.retention != "retain" or not item.allowed
                or privacy._decision("delete", item) not in prior):
            return None
        uid = _id(parent, item.version_id, item.policy_version, until.isoformat())
        expired = SyntheticExpiredContract(
            item.category, item.purpose, item.version_id, True, "clear", POLICY,
            _id(uid, "expiry"), item.copy_ids, until,
        )
        return replace(original, request_id=uid, received_at=until, scope=(expired,),
                       scope_evidence=_id(parent, uid), reply_sha256=_sha(uid, "preview"))

    def read(self, tenant_id: UUID, uid: UUID) -> Original | None:
        kind = self._requests.get(uid)
        if tenant_id != TENANT:
            return None
        if kind is None:
            followup = self._expired_contract()
            return followup if followup and uid == followup.request_id else None

        def item(category: str, purpose: str = "service", retention: str = "clear", copies: int = 0) -> ScopeItem:
            return ScopeItem(category, purpose, _id(uid, category), True, retention, POLICY, _id(uid, category, "basis"),
                             tuple(_id(uid, category, "copy", index) for index in range(copies)))

        scope = {
            "correct": (item("contact"), item("advice", "evidence", "retain")),
            "delete": (item("contact", copies=1), item("contract", retention="retain"),
                       item("financial", retention="hold")),
            "access": (item("profile"),), "stop_use": (item("consent", "marketing", copies=1),),
        }[kind]
        state = self._state(privacy.AGGREGATE, uid)
        # The requester supplies the missing verification only after being asked for it.
        verified = kind != "correct" or bool(state)
        returned = sum(row["kind"] == "secure_reply" and row["status"] == "returned"
                       for row in state.get("operations", ()))
        subject = _id(uid, "subject")
        return Original(
            TENANT, uid, subject, "service_case" if kind == "stop_use" else "legendflow",
            self.opened - timedelta(hours=5 + list(self._requests).index(uid)), kind,
            subject if verified else None, _id(uid, "identity") if verified else None, _id(uid, "scope"), scope,
            _id(uid, "channel", returned), _sha(uid, "reply", returned),
            _sha(uid, "correction") if kind == "correct" else None,
        )

    def _privacy_receipt(self, uid: UUID, operation: UUID) -> PrivacyReceipt | None:
        operations = self._state(privacy.AGGREGATE, uid).get("operations", ())
        row = next((item for item in operations if item["operation_id"] == str(operation)), None)
        if row is None or (row["kind"] == "check_copy" and not row["observations"]):
            return None
        status = "confirmed"
        if row["kind"] == "secure_reply":
            first = sum(item["kind"] == "secure_reply" for item in operations) == 1
            status = "sent" if not row["observations"] else (
                "returned" if first and self._requests.get(uid) == "access" else "delivered")
        return self._once(("privacy", operation, status), lambda: PrivacyReceipt(
            TENANT, uid, operation, status, _id(operation, status), utc_now(),
            _id(operation, "version") if row["kind"] == "append_version" else None))

    # ---- UC-21-F
    def engagements(self, tenant_id: UUID) -> tuple[UUID, ...]:
        return tuple(self._vendors) if tenant_id == TENANT else ()

    def scope(self, tenant_id: UUID, uid: UUID) -> VendorScope | None:
        name = self._vendors.get(uid)
        if tenant_id != TENANT or name is None:
            return None
        purpose, data, access = {
            "terms": ("合成客服通話轉錄", ("通話紀錄（合成）",), ("客服唯讀帳號",)),
            "translation": ("合成研究報告翻譯", ("研究文件（合成）",), ("文件上傳帳號",)),
            "storage": ("合成文件儲存", ("契約影本（合成）", "聯絡資料（合成）"), ("儲存區存取金鑰",)),
        }[name]
        return VendorScope(TENANT, uid, _id(uid, "vendor"), _id(uid, "service"), 1, _id(uid, "contract"), purpose, data,
                           access, "1000.00", "TWD", True, self.opened + timedelta(days=30))

    def assessment(self, tenant_id: UUID, uid: UUID, digest: str) -> Terms | None:
        scope = self.scope(tenant_id, uid)
        if scope is None or scope.digest != digest:
            return None
        submitted = bool(self._state(vendor.AGGREGATE, uid))
        complete = self._vendors[uid] != "terms" or submitted
        return Terms(TENANT, uid, digest, _id(uid, "assessment", complete), _person(_REVIEWER),
                     True, True, True, True if complete else None, True)

    def _exit_receipt(self, uid: UUID, operation: UUID) -> ExitReceipt | None:
        state = self._state(vendor.AGGREGATE, uid)
        item = next((row for row in state.get("obligations", ()) if row["operation_id"] == str(operation)), None)
        if item is None:
            return None
        if item["kind"] == "access":
            outcome = "revoked"
        elif self._vendors[uid] == "storage" and not state.get("escalation"):
            outcome = "payment_stopped"  # Never proof of deletion. This vendor answers only after escalation.
        elif not item["observations"]:
            outcome = "pending"
        else:
            outcome = "deleted"
        proven = outcome in ("revoked", "deleted")
        return ExitReceipt(TENANT, uid, operation, item["digest"], item["kind"], item["item"], outcome,
                           _id(operation, outcome) if proven else None, utc_now())


class _Lookup:
    def __init__(self, read: Callable[[UUID, UUID], Any]) -> None:
        self._read = read

    def lookup(self, tenant_id: UUID, uid: UUID, operation_id: UUID) -> Any:
        return self._read(uid, operation_id) if tenant_id == TENANT else None


def drill_duties() -> Duties:
    # Each authorized person can open a new drill number.
    return Duties(DRILL_DUTIES, lambda uid: True)


def synthetic_ports(store: InMemoryAtomicStore, world: SyntheticWorld, *,
                    drills: tuple[DrillSource, DrillAccess] | None = None):
    from .composition import GovernancePorts

    source = SyntheticGovernance(store)
    drill_source, drill_access = (SyntheticDrills(world), drill_duties()) if drills is None else drills
    return GovernancePorts(
        incident_access=Duties(INCIDENT_DUTIES, source.knows_incident), incident_evidence=source,
        incident_receipts=source.incident_receipts,
        privacy_access=Duties(PRIVACY_DUTIES, lambda uid: uid in source.requests(TENANT)), privacy_originals=source,
        privacy_receipts=source.privacy_receipts,
        vendor_access=Duties(VENDOR_DUTIES, lambda uid: uid in source._vendors), vendor_scopes=source,
        vendor_assessments=source, vendor_receipts=source.vendor_receipts,
        drill_access=drill_access, drill_source=drill_source,
    )
