"""Validation of the local Pantheon Decision Event bridge."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import re
from typing import Any, Callable

from longhao_platform.types import PlatformError, Principal
from modules.pantheon_intake.domain import canonical_hash

from .member_portfolio import MemberPortfolioBinding, MemberPortfolioLookup
from .source_authority import AuthorityEvent, EventKey, SourceAuthority, SourceCondition, Verification


@dataclass(frozen=True)
class PortfolioSource:
    tenant_id: str
    integration_actor_id: str
    kind: str
    portfolio_ref: str
    agent_ref: str
    owner_ref: str
    pool_ref: str | None
    research_actor_ids: frozenset[str] = frozenset()
    member_binding: MemberPortfolioBinding | None = None

    def reference(self) -> dict[str, Any]:
        reference = {
            "kind": self.kind, "portfolio_ref": self.portfolio_ref, "agent_ref": self.agent_ref,
            "owner_ref": self.owner_ref, "pool_ref": self.pool_ref,
        }
        if self.member_binding is not None:
            reference["agent_ref_version"] = self.member_binding.approved_agent_version
        return reference

    def visible_to(self, principal: Principal) -> bool:
        return self.tenant_id == str(principal.tenant_id) and (
            self.kind == "model" or str(principal.actor_id) in self.research_actor_ids
        )


class MemberSourceQuarantined(PlatformError):
    def __init__(self, code: str, detail: str, *, source_time: datetime | None = None,
                 source_version: int | None = None) -> None:
        super().__init__(409, code, detail)
        # The authority's own timestamp for the condition (e.g. when a
        # binding's validity window actually ended), not the receive time.
        self.source_time = source_time
        self.source_version = source_version


class SourceAuthorityUnknown(PlatformError):
    """No real Pantheon/M02 source-authority query exists yet (adapter gap).

    Any lookup or evidence adapter may raise an arbitrary exception to mean
    "cannot currently confirm". An existing case records that retryable
    result without losing the original receipt.
    """

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(503, code, detail, retryable=True)


class DecisionIntake:
    def __init__(
        self, model_sources: list[PortfolioSource],
        evidence_exists: Callable[[PortfolioSource, dict[str, str]], bool],
        member_lookup: MemberPortfolioLookup,
        member_integration_actor: str,
        member_research_grants: dict[tuple[str, str], frozenset[str]],
        *, source_authority: SourceAuthority, bound_research_team: frozenset[str] = frozenset(),
    ) -> None:
        self.source_authority = source_authority
        self._sources = {(source.tenant_id, source.portfolio_ref): source for source in model_sources}
        self._evidence_exists = evidence_exists
        self._member_lookup = member_lookup
        self._member_integration_actor = member_integration_actor
        self._member_research_grants = member_research_grants
        self._bound_research_team = bound_research_team

    @staticmethod
    def verify_payload_hash(event: dict[str, Any]) -> None:
        material = {key: value for key, value in event.items() if key != "payload_sha256"}
        if canonical_hash(material) != event["payload_sha256"]:
            raise PlatformError(422, "DECISION_HASH_MISMATCH", "事件內容與提供的 SHA-256 不符。")

    def verify_source(self, tenant: str, actor: str, event: dict[str, Any], now: datetime) -> PortfolioSource:
        claimed = event["portfolio"]
        if claimed["kind"] == "member" and actor == self._member_integration_actor:
            return self._verify_member(tenant, actor, claimed, datetime.fromisoformat(event["decided_at"]), now)
        source = self._sources.get((tenant, claimed["portfolio_ref"]))
        if not source or actor != source.integration_actor_id or claimed != source.reference():
            raise PlatformError(403, "DECISION_SOURCE_SCOPE", "Portfolio、Agent 或所有權與已驗證來源不符。")
        return source

    def _verify_member(
        self, tenant: str, actor: str, claimed: dict[str, Any], decided_at: datetime, now: datetime,
    ) -> PortfolioSource:
        portfolio_ref = claimed["portfolio_ref"]
        try:
            binding = self._member_lookup.lookup(tenant, portfolio_ref)
        except Exception as exc:
            # The authority adapter could not answer at all (e.g. a timeout);
            # that is a different, retryable condition from a confirmed answer.
            raise SourceAuthorityUnknown("DECISION_SOURCE_QUERY_UNKNOWN", "會員來源目前無法查核，請稍後重試。") from exc
        if binding is None:
            raise MemberSourceQuarantined("DECISION_MEMBER_BINDING_MISSING", "查無會員投組的可信歸屬，事件已隔離。")
        if (
            (binding.tenant_id, binding.member_portfolio_ref) != (tenant, portfolio_ref)
            or (binding.customer_id, binding.approved_agent_ref, binding.approved_agent_version)
            != (claimed["owner_ref"], claimed["agent_ref"], claimed.get("agent_ref_version"))
            or claimed["pool_ref"] is not None
        ):
            raise MemberSourceQuarantined("DECISION_MEMBER_BINDING_MISMATCH", "會員／Agent 歸屬或版本不符，事件已隔離。")
        if not binding.usable_at(decided_at, now):
            # A validity window that has simply elapsed since it was granted
            # is a distinct terminal condition from one explicitly suspended
            # or revoked (still DECISION_MEMBER_BINDING_INACTIVE), and keeps
            # the authority's own effective_until as the real source time.
            if (
                binding.authorization_active and binding.entitlement_active
                and min(binding.authorization_version, binding.profile_version, binding.entitlement_version) > 0
                and binding.effective_from <= decided_at
                and binding.effective_until is not None and now >= binding.effective_until
            ):
                raise MemberSourceQuarantined(
                    "DECISION_MEMBER_BINDING_EXPIRED", "會員授權或投組權益已逾有效期間，事件已隔離。",
                    source_time=binding.effective_until, source_version=binding.entitlement_version,
                )
            raise MemberSourceQuarantined(
                "DECISION_MEMBER_BINDING_INACTIVE", "會員授權或權益在所需時點無效，事件已隔離。",
                source_time=binding.revoked_at, source_version=(
                    binding.authorization_version if binding.revoked_at or not binding.authorization_active
                    else binding.entitlement_version
                ),
            )
        return PortfolioSource(
            tenant, actor, "member", portfolio_ref, binding.approved_agent_ref, binding.customer_id, None,
            self._grants(binding), binding,
        )

    def _grants(self, binding: MemberPortfolioBinding | None) -> frozenset[str]:
        if binding is None:
            return frozenset()
        # A per-portfolio restriction, including an empty set, takes precedence.
        default = self._bound_research_team if binding.source_snapshot_id else frozenset()
        return self._member_research_grants.get((binding.tenant_id, binding.member_portfolio_ref), default)

    def verify_current_member(self, source: PortfolioSource, event: dict[str, Any], now: datetime) -> None:
        if source.member_binding is None:
            return
        try:
            current = self._verify_member(
                source.tenant_id, source.integration_actor_id, event["portfolio"],
                datetime.fromisoformat(event["decided_at"]), now,
            )
        except MemberSourceQuarantined as exc:
            raise PlatformError(409, "DECISION_MEMBER_BINDING_CHANGED", "目前會員來源綁定無法驗證，交接暫停。") from exc
        if current.member_binding != source.member_binding:
            raise PlatformError(409, "DECISION_MEMBER_BINDING_CHANGED", "會員授權、Profile 或權益版本已變更，請重新確認來源。")

    def source_notice(
        self, source: PortfolioSource, event: dict[str, Any], now: datetime,
    ) -> MemberSourceQuarantined | None:
        """The source's own dated expiry or withdrawal of exactly this event version."""
        key = EventKey(source.tenant_id, **source.reference(), event_id=event["event_id"],
                       event_version=event["event_version"])
        try:
            notice = self.source_authority.condition(key)
        except Exception as exc:
            raise SourceAuthorityUnknown("DECISION_SOURCE_QUERY_UNKNOWN", "無法查核來源狀態，請續查原案。") from exc
        if notice is not None:
            if (not isinstance(notice, SourceCondition) or notice.key != key
                    or notice.state not in {"expired", "withdrawn"} or type(notice.version) is not int or notice.version < 1
                    or not isinstance(notice.source_time, datetime) or notice.source_time.utcoffset() is None
                    or notice.source_time > now):
                raise SourceAuthorityUnknown("DECISION_SOURCE_RESPONSE_INVALID", "無法核對來源狀態回執。")
            expired = notice.state == "expired"
            return MemberSourceQuarantined(
                "DECISION_SOURCE_EXPIRED" if expired else "DECISION_SOURCE_WITHDRAWN",
                "決策來源已過期。" if expired else "決策來源已撤銷。",
                source_time=notice.source_time, source_version=notice.version,
            )
        return None

    def check_current_source(
        self, source: PortfolioSource, event: dict[str, Any], now: datetime,
    ) -> MemberSourceQuarantined | None:
        """An empty active-binding response cannot identify the cause of loss."""
        notice = self.source_notice(source, event, now)
        if notice is not None:
            return notice
        if source.kind == "model":
            current = self._sources.get((source.tenant_id, source.portfolio_ref))
            if current != source:
                return MemberSourceQuarantined("DECISION_SOURCE_WITHDRAWN", "原始來源登錄已移除或變更。")
            return None
        try:
            current = self._verify_member(
                source.tenant_id, source.integration_actor_id, event["portfolio"],
                datetime.fromisoformat(event["decided_at"]), now,
            )
        except MemberSourceQuarantined as exc:
            binding = source.member_binding
            if (exc.code == "DECISION_MEMBER_BINDING_MISSING" and binding
                    and binding.effective_until and binding.effective_until <= now):
                return MemberSourceQuarantined(
                    "DECISION_MEMBER_BINDING_EXPIRED", "原會員來源已過期。", source_time=binding.effective_until,
                    source_version=binding.entitlement_version,
                )
            return exc
        if current.member_binding != source.member_binding:
            return MemberSourceQuarantined("DECISION_MEMBER_BINDING_CHANGED", "會員授權、Profile 或權益版本已變更，請重新確認來源。")
        return None

    def query_conflict_source(
        self, source: PortfolioSource, event: dict[str, Any], now: datetime,
    ) -> Verification:
        """Query exactly the original source and claimed revision, never a sibling."""
        if event["portfolio"] != source.reference():
            return Verification("identity_mismatch", "DECISION_SOURCE_SCOPE")
        key = EventKey(source.tenant_id, **source.reference(), event_id=event["event_id"],
                       event_version=event["event_version"])
        try:
            verified = self.verify_source(source.tenant_id, source.integration_actor_id, event, now)
            self.verify_payload_hash(event)
            self.validate_new(verified, event, now)
        except SourceAuthorityUnknown:
            raise
        except PlatformError as exc:
            if exc.code == "DECISION_EVIDENCE_INVALID":
                return Verification("evidence_invalid", exc.code)
            if exc.status in {403, 409}:
                return Verification("identity_mismatch", exc.code)
            return Verification("content_invalid", exc.code)
        try:
            answer = self.source_authority.lookup(key)
        except Exception as exc:
            raise SourceAuthorityUnknown("DECISION_SOURCE_QUERY_UNKNOWN", "權威事件查詢未完成，請續查原案。") from exc
        if answer is None:
            return Verification("not_found", "DECISION_SOURCE_NOT_FOUND")
        if (not isinstance(answer, AuthorityEvent) or answer.key != key
                or not isinstance(answer.payload_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", answer.payload_sha256)
                or not isinstance(answer.source_time, datetime) or answer.source_time.utcoffset() is None
                or answer.source_time > now):
            raise SourceAuthorityUnknown("DECISION_SOURCE_RESPONSE_INVALID", "來源回執身分、摘要或時點無法核對。")
        if answer.payload_sha256 != event["payload_sha256"]:
            return Verification("digest_mismatch", "DECISION_SOURCE_DIGEST_MISMATCH", answer)
        return Verification("confirmed", "DECISION_SOURCE_CONFIRMED", answer)

    def authorize_research(
        self, source: PortfolioSource, event: dict, now: datetime,
        actor_id: str, assignee_id: str, *, decision_case_id: str | None = None,
    ) -> None:
        grants = self._grants(source.member_binding)
        if (source.kind != "member" or not source.member_binding or not source.owner_ref
                or source.reference() != event["portfolio"] or not event["evidence"]
                or not {actor_id, assignee_id} <= (grants & source.research_actor_ids)):
            raise PlatformError(403, "DECISION_RESEARCH_DENIED", "會員研究授權不足。")
        self.verify_payload_hash(event)
        self.verify_current_member(source, event, now)
        self.verify_evidence(source, event, decision_case_id=decision_case_id)

    def verify_evidence(
        self,
        source: PortfolioSource,
        event: dict[str, Any],
        *,
        decision_case_id: str | None = None,
    ) -> None:
        refs = event["evidence"]
        if not refs:
            raise PlatformError(
                422,
                "DECISION_EVIDENCE_INVALID",
                _evidence_error_detail(
                    "決策未提供可核驗的證據（asset_id）", [], source, event,
                    decision_case_id=decision_case_id,
                ),
            )
        seen: set[str] = set()
        duplicate_ids: list[str] = []
        for ref in refs:
            asset_id = ref["asset_id"]
            if asset_id in seen:
                if asset_id not in duplicate_ids:
                    duplicate_ids.append(asset_id)
            else:
                seen.add(asset_id)
        if duplicate_ids:
            raise PlatformError(
                422,
                "DECISION_EVIDENCE_INVALID",
                _evidence_error_detail(
                    "證據重複（asset_id）", duplicate_ids, source, event,
                    decision_case_id=decision_case_id,
                ),
            )
        invalid_ids: list[str] = []
        for ref in refs:
            try:
                exists = self._evidence_exists(source, ref)
            except Exception as exc:
                raise SourceAuthorityUnknown("DECISION_SOURCE_QUERY_UNKNOWN", "證據來源目前無法查核，請稍後重試。") from exc
            if not exists:
                invalid_ids.append(ref["asset_id"])
        if invalid_ids:
            raise PlatformError(
                422,
                "DECISION_EVIDENCE_INVALID",
                _evidence_error_detail(
                    "證據缺失、雜湊不符或超出 Portfolio 範圍（asset_id）", invalid_ids, source, event,
                    decision_case_id=decision_case_id,
                ),
            )

    def evidence_states(self, source: PortfolioSource, event: dict[str, Any]) -> list[dict[str, str]]:
        """Each attachment as it can be read now, for display. ``verify_evidence`` decides."""
        states = []
        for ref in event["evidence"]:
            try:
                state = "available" if self._evidence_exists(source, ref) else "missing"
            except Exception:
                state = "unknown"
            states.append({**ref, "state": state})
        return states

    @staticmethod
    def content_anomalies(source: PortfolioSource, event: dict[str, Any], received_at: datetime) -> set[str]:
        """What the received content shows by itself, without asking the source."""
        return {name for name, found in (
            ("entity_mismatch", event["portfolio"] != source.reference()),
            ("time_reversed", not _times_in_order(source, event, received_at)),
            ("missing_field", not event["rationale"].strip() or not event["evidence"]),
        ) if found}

    def validate_new(
        self, source: PortfolioSource, event: dict[str, Any], received_at: datetime,
    ) -> list[dict[str, Any]]:
        if not _times_in_order(source, event, received_at):
            raise PlatformError(422, "DECISION_TIME_ORDER", "請核對資料、決策、模型執行、研究及接收時點。")
        if not event["rationale"].strip():
            raise PlatformError(422, "DECISION_RATIONALE_REQUIRED", "請提供決策理由。")
        changes = _holding_changes(event)
        self.verify_evidence(source, event)
        return changes


def _times_in_order(source: PortfolioSource, event: dict[str, Any], received_at: datetime) -> bool:
    data_at = datetime.fromisoformat(event["data_at"])
    decided_at = datetime.fromisoformat(event["decided_at"])
    executed_at = datetime.fromisoformat(event["executed_at"]) if event["executed_at"] else None
    research_at = datetime.fromisoformat(event["research_at"]) if event["research_at"] else None
    return (
        data_at <= decided_at <= received_at
        and (executed_at is None or source.kind == "model" and decided_at <= executed_at <= received_at)
        and (research_at is None or data_at <= research_at <= received_at)
    )


_PROBLEM_DETAIL_MAX_LENGTH = 2000


def _evidence_error_detail(
    reason: str,
    asset_ids: list[str],
    source: PortfolioSource,
    event: dict[str, Any],
    *,
    decision_case_id: str | None = None,
) -> str:
    ref_parts = [
        *( [f"decision_case_id={decision_case_id}"] if decision_case_id else [] ),
        f"event_id={event['event_id']}",
        f"event_version={event['event_version']}",
        f"portfolio_ref={source.portfolio_ref}",
    ]
    suffix = (
        f"；來源時間：data_at={event['data_at']}、decided_at={event['decided_at']}"
        f"；引用決策：{'、'.join(ref_parts)}。"
    )
    prefix = f"{reason}："
    if not asset_ids:
        detail = f"{prefix}（未提供證據）{suffix}"
        return detail[:_PROBLEM_DETAIL_MAX_LENGTH]
    joined = "、".join(asset_ids)
    detail = f"{prefix}{joined}{suffix}"
    if len(detail) <= _PROBLEM_DETAIL_MAX_LENGTH:
        return detail
    ellipsis = f" ...（共 {len(asset_ids)} 筆）"
    budget = _PROBLEM_DETAIL_MAX_LENGTH - len(prefix) - len(ellipsis) - len(suffix)
    kept: list[str] = []
    used = 0
    for asset_id in asset_ids:
        addition = len(asset_id) if not kept else len(asset_id) + 1
        if used + addition > budget:
            break
        kept.append(asset_id)
        used += addition
    if kept:
        head = "、".join(kept)
        return f"{prefix}{head}{ellipsis}{suffix}"
    return f"{prefix}{asset_ids[0][:max(budget, 0)]}{ellipsis}{suffix}"[:_PROBLEM_DETAIL_MAX_LENGTH]


def _instrument_key(instrument: dict[str, str]) -> tuple[str, str]:
    return instrument["market"], instrument["instrument_code"]


def _snapshot_weights(rows: list[dict[str, Any]]) -> dict[tuple[str, str], Decimal]:
    weights: dict[tuple[str, str], Decimal] = {}
    for row in rows:
        key = _instrument_key(row["instrument"])
        weight = Decimal(row["weight_pct"])
        if key in weights or not 0 <= weight <= 100:
            raise PlatformError(422, "DECISION_HOLDINGS_INVALID", "持倉標的需唯一，權重需介於 0 與 100%。")
        weights[key] = weight
    if sum(weights.values()) > 100:
        raise PlatformError(422, "DECISION_HOLDINGS_INVALID", "持倉總權重超過 100%。")
    return weights


def _holding_changes(event: dict[str, Any]) -> list[dict[str, Any]]:
    before, after = (_snapshot_weights(event[field]) for field in ("before", "after"))
    primary = _instrument_key(event["instrument"])
    zero = Decimal(0)
    old, new = before.get(primary, zero), after.get(primary, zero)
    changed = [
        (key, before.get(key, zero), after.get(key, zero))
        for key in sorted(before.keys() | after.keys())
        if before.get(key, zero) != after.get(key, zero)
    ]
    direction_matches = {
        "entry": old == 0 < new,
        "exit": new == 0 < old,
        "increase": 0 < old < new,
        "decrease": 0 < new < old,
        "rebalance": old != new and len(changed) >= 2,
    }
    if not direction_matches[event["decision_type"]]:
        raise PlatformError(422, "DECISION_DIRECTION_MISMATCH", "決策方向需與主要標的持倉差異相符。")
    return [
        {
            "instrument": {"market": key[0], "instrument_code": key[1]},
            "before_pct": format(old_weight, "f"), "after_pct": format(new_weight, "f"),
            "delta_pct": format(new_weight - old_weight, "f"),
        }
        for key, old_weight, new_weight in changed
    ]
