"""M09 synthetic confirmations, necessary notices, entitlement and list boundaries."""
from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest

from conftest import (
    ENTITLEMENT_A1, MEMBER_A, MEMBER_B, NOW, PUBLICATION_X, REPORT_VERSION_X, TENANT,
    dispatch, seed_publication, send_receipt, set_entitlement,
)
from modules.legendflow_delivery.domain import ForbiddenError, ValidationError, wire_time
from modules.legendflow_delivery.ports import SendOutcome
from test_contract_worker_http import _envelope
from workers.tasks.legendflow_delivery.consumer import M09EventConsumer
from workers.tasks.legendflow_delivery.tasks import DispatchWorker


def confirm(env, message):
    return send_receipt(env, {
        "event_id": str(uuid4()), "provider_message_ref": message.provider_message_ref,
        "delivery_id": message.id, "provider_status": "delivered",
        "provider_occurred_at": wire_time(env["clock"]()), "provider_receipt_asset_id": str(uuid4()),
    }, idempotency_key=str(uuid4()), nonce=str(uuid4()))


def decision(kind, notify=True):
    payload = {"publication_id": PUBLICATION_X}
    if kind == "withdrawn":
        payload.update(withdrawal_record_id=str(uuid4()), effective_at=wire_time(NOW), notify_recipients=notify)
    else:
        payload.update(replacement_publication_id=str(uuid4()), replacement_report_version_id=str(uuid4()))
    return _envelope("publication." + kind, "publication", PUBLICATION_X, payload)


@pytest.mark.parametrize("kind", ["withdrawn", "corrected"])
@pytest.mark.parametrize("late", [False, True])
def test_original_and_necessary_notice_have_separate_receipts(m09, operator, member_a, kind, late):
    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    repo, service = m09["repository"], m09["service"]
    worker = DispatchWorker(service)
    assert worker.run_once("initial", TENANT).accepted == 1
    original, = repo.snapshot().deliveries.values()
    if not late:
        confirm(m09, original)
    set_entitlement(m09, state="terminated")
    consumer = M09EventConsumer(repo, service)
    event = decision(kind)
    assert consumer.consume(event).status == "applied"
    assert consumer.consume(event).status == "duplicate"
    if late:
        confirm(m09, original)
    notice, = [m for m in repo.snapshot().deliveries.values() if m.is_notice]
    assert notice.replaces_delivery_id == original.id
    assert notice.rendered_sha256 != original.rendered_sha256
    port = m09["channel_send"]
    port.send = Mock(wraps=port.send)
    port.queue(notice.provider_idempotency_key, SendOutcome("timeout"))
    assert worker.run_once("notice", TENANT).unknown == 1
    port.seed_accepted(notice.provider_idempotency_key, "notice-ref")
    m09["clock"].advance(60)
    assert worker.run_once("lookup", TENANT).accepted == 1
    port.send.assert_called_once()
    confirm(m09, repo.snapshot().deliveries[TENANT, notice.id])
    rows = service.list_deliveries(operator, publication_id=PUBLICATION_X, customer_id=MEMBER_A).data["items"]
    assert [r["purpose"] for r in rows] == [kind + "_notice", "service"]
    assert {r["report_version_id"] for r in rows} == {REPORT_VERSION_X}
    assert {r["state"] for r in rows} == {"delivered"}
    assert len({r["receipts"][0]["id"] for r in rows}) == 2
    assert not service.get_member_feed(member_a).data["items"]
    assert not service.list_deliveries(operator, customer_id=MEMBER_B).data["items"]
    assert not service.list_deliveries(operator, publication_id=str(uuid4())).data["items"]
    with pytest.raises(ForbiddenError):
        service.list_deliveries(member_a, customer_id=MEMBER_A)
    with pytest.raises(ValidationError):
        service.list_deliveries(operator, publication_id="bad")


def test_no_notice_after_opt_out_or_unconfirmed_send(m09):
    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service = m09["service"]
    DispatchWorker(service).run_once("initial", TENANT)
    consumer = M09EventConsumer(service.repository, service)
    consumer.consume(decision("withdrawn", False))
    message, = service.repository.snapshot().deliveries.values()
    confirm(m09, message)
    assert len(service.repository.snapshot().deliveries) == 1


def test_resume_rechecks_live_report_before_sending(m09):
    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service = m09["service"]
    consumer = M09EventConsumer(service.repository, service)
    contract = str(uuid4())

    def change(state, seq):
        return consumer.consume(_envelope("entitlement.changed", "entitlement", ENTITLEMENT_A1, {
            "entitlement_id": ENTITLEMENT_A1, "contract_id": contract, "customer_id": MEMBER_A,
            "decision_id": str(uuid4()), "state": state, "valid_until": wire_time(NOW + timedelta(days=1)),
        }, sequence_no=seq, producer="M02", event_id=str(uuid4())))

    assert change("suspended", 1).status == "applied"
    worker = DispatchWorker(service)
    assert worker.run_once("held", TENANT).suppressed == 1
    service.publications.guard_report(TENANT, PUBLICATION_X, lambda *_: False)
    held, = service.repository.snapshot().jobs.values()
    assert change("active", 2).status == "applied"
    assert service.repository.snapshot().jobs[TENANT, held.id].version == held.version + 1
    assert worker.run_once("resumed", TENANT).suppressed == 1
    message, = service.repository.snapshot().deliveries.values()
    assert message.suppression_reason == "report_not_readable"
    assert message.attempt_count == 2


def test_history_needs_current_authority_for_actor_member_and_version(m09, operator, supervisor):
    from dataclasses import replace
    from modules.legendflow_delivery.ports import HistoryGrant

    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service = m09["service"]
    sales = replace(operator, roles=frozenset({"sales"}))
    with pytest.raises(ForbiddenError):
        service.list_deliveries(sales, customer_id=MEMBER_A)
    grant = HistoryGrant(tenant_id=TENANT, actor_id=sales.actor_id, role="sales", customer_id=MEMBER_A,
                         valid_until=NOW + timedelta(minutes=5), publications=((PUBLICATION_X, REPORT_VERSION_X, "adopted"),))
    service.history_authority = Mock(is_fake=True)
    service.history_authority.resolve.return_value = grant
    result, = service.list_deliveries(sales, customer_id=MEMBER_A).data["items"]
    assert result["adoption_status"] == "adopted" and result["allowed_actions"] == []
    assert not result["provider_message_ref"] and "receipts" not in result
    for denied in (replace(grant, actor_id=str(uuid4())), replace(grant, tenant_id=str(uuid4())),
                   replace(grant, customer_id=MEMBER_B), replace(grant, valid_until=NOW)):
        service.history_authority.resolve.return_value = denied
        with pytest.raises(ForbiddenError):
            service.list_deliveries(sales, customer_id=MEMBER_A)
    service.history_authority.resolve.return_value = replace(grant, publications=((PUBLICATION_X, str(uuid4()), "adopted"),))
    assert not service.list_deliveries(sales, customer_id=MEMBER_A).data["items"]
    service.history_authority.resolve.return_value = replace(grant, actor_id=supervisor.actor_id, role="delivery_supervisor",
                                                             customer_id=None, publications=(), all_publications=True)
    assert service.list_deliveries(supervisor).data["total_estimate"] == 1
    with pytest.raises(ForbiddenError):
        service.list_deliveries(sales)


def test_exact_link_check_distinguishes_repair_rights_and_withdrawal(m09, operator, member_b):
    from modules.legendflow_delivery.http import M09Controller

    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service = m09["service"]
    controller = M09Controller(service)
    row, = service.list_deliveries(operator).data["items"]
    service.report_access.sign = Mock(side_effect=AssertionError("staff must not mint tickets"))
    query = {"check_delivery_id": row["id"], "publication_id": PUBLICATION_X}

    def status():
        response = controller.handle("list_deliveries", operator, query=query)
        assert response.status == 200
        result, = response.body["items"]
        assert result["report_version_id"] == REPORT_VERSION_X and "download_url" not in result
        return result["link_status"]

    assert controller.handle("list_deliveries", member_b, query=query).status == 403
    assert status() == "readable"
    service.publications.guard_report(TENANT, PUBLICATION_X, lambda *_: False)
    assert status() == "unreadable"
    service.publications.guard_report(TENANT, PUBLICATION_X, lambda *_: True)
    assert status() == "readable"
    set_entitlement(m09, state="terminated")
    assert status() == "not_entitled"
    M09EventConsumer(service.repository, service).consume(decision("withdrawn"))
    assert status() == "withdrawn"
    service.report_access.sign.assert_not_called()
    audit = service.repository.snapshot().audit_events[-1]
    assert (audit.aggregate_id, audit.reason_code) == (row["id"], "withdrawn")


def test_only_failed_notice_redriven_for_former_recipient(m09, operator, supervisor):
    from modules.legendflow_delivery.domain import StaleVersionError
    from modules.legendflow_delivery.ports import RecipientSnapshot

    service = m09["service"]
    seed_publication(m09)
    recipients = []
    for member in [MEMBER_A, MEMBER_B]:
        right = str(uuid4())
        set_entitlement(m09, customer_id=member, entitlement_id=right)
        recipients.append(RecipientSnapshot(str(uuid4()), member, right, 1, "active_entitlement"))
    m09["recipients"].set(TENANT, PUBLICATION_X, recipients)
    dispatch(m09)
    worker = DispatchWorker(service)
    assert worker.run_once("original", TENANT).accepted == 2
    for message in service.repository.snapshot().deliveries.values():
        confirm(m09, message)
        set_entitlement(m09, customer_id=message.customer_id, entitlement_id=message.entitlement_id, state="terminated")
    consumer = M09EventConsumer(service.repository, service)
    event = decision("corrected")
    with pytest.raises(ValidationError):
        consumer.consume(dict(event, aggregate_id=str(uuid4())))
    assert len(service.repository.snapshot().deliveries) == 2
    consumer.consume(event)
    notices = {m.customer_id: m for m in service.repository.snapshot().deliveries.values() if m.is_notice}
    port = m09["channel_send"]
    port.send = Mock(wraps=port.send)
    failed_key = notices[MEMBER_A].provider_idempotency_key
    port.queue(failed_key, *[SendOutcome("rejected", error_code="temporary")] * 5)
    for _ in range(5):
        worker.run_once("notices", TENANT)
        m09["clock"].advance(60)
    snapshot = service.repository.snapshot()
    job = snapshot.jobs[TENANT, snapshot.job_by_message[TENANT, notices[MEMBER_A].id]]
    assert job.status == "dead_letter"
    body = {"approved_by": supervisor.actor_id, "expected_event_id": job.dead_letter_event_id,
            "revalidate_entitlement": True, "revalidate_content_expiry": True, "reason_code": "confirmed_failure"}

    def retry(actor, version):
        return service.redrive_delivery_event(actor, job.id, body, expected_version=version, idempotency_key="retry-notice")

    with pytest.raises(ForbiddenError):
        retry(operator, job.version)
    with pytest.raises(StaleVersionError):
        retry(supervisor, job.version + 1)
    assert retry(supervisor, job.version).status == 202
    assert retry(supervisor, job.version).idempotency_replayed
    assert worker.run_once("retry", TENANT).accepted == 1
    keys = [call.args[2] for call in port.send.call_args_list]
    assert keys.count(failed_key) == 6 and keys.count(notices[MEMBER_B].provider_idempotency_key) == 1
    assert len(keys) == 7
    assert all(m.status == "delivered" for m in service.repository.snapshot().deliveries.values() if not m.is_notice)


@pytest.mark.parametrize("role", ["sales", "delivery_supervisor"])
def test_history_authority_limits_each_page_and_exact_version(m09, operator, role):
    from dataclasses import replace
    from modules.legendflow_delivery.http import M09Controller
    from modules.legendflow_delivery.ports import HistoryGrant

    set_entitlement(m09)
    other = str(uuid4())
    for pub in (PUBLICATION_X, other):
        seed_publication(m09, publication_id=pub, recipient_id=str(uuid4()), report_version_id=str(uuid4()))
        dispatch(m09, pub)
    service = m09["service"]
    authority = service.history_authority = Mock(is_fake=True)
    actor = replace(operator, roles=frozenset({role}))
    versions = tuple((row.publication_id, row.rendered_asset_id, "unknown")
                     for row in service.repository.snapshot().deliveries.values())
    grant = HistoryGrant(tenant_id=TENANT, actor_id=actor.actor_id, role=role, customer_id=MEMBER_A,
                         valid_until=NOW + timedelta(minutes=1), publications=versions)
    authority.resolve.return_value = grant
    controller = M09Controller(service)
    query = {"customer_id": MEMBER_A, "limit": "1"}
    page = controller.handle("list_deliveries", actor, query=query)
    assert page.status == 200 and page.body["next_cursor"]
    first, = page.body["items"]
    if role == "sales":
        assert first["adoption_status"] == "unknown"
        assert first["report_version_id"] in {version for _, version, _ in versions}
    authority.resolve.return_value = replace(grant, publications=tuple(
        entry for entry in versions if entry[0] == first["publication_id"]))
    next_page = controller.handle("list_deliveries", actor, query=dict(query, cursor=page.body["next_cursor"]))
    assert next_page.status == 200 and not next_page.body["items"]
    authority.resolve.return_value = replace(grant, publications=())
    for params in (dict(query, cursor=page.body["next_cursor"]), query):
        empty = controller.handle("list_deliveries", actor, query=params)
        assert empty.status == 200 and empty.body["items"] == [] and empty.body["total_estimate"] == 0
    authority.resolve.return_value = replace(grant, publications=(), all_publications=True)
    wide = controller.handle("list_deliveries", actor, query=query)
    if role == "sales":
        assert wide.status == 403
    else:
        assert wide.status == 200 and wide.body["total_estimate"] == 2
    authority.resolve.return_value = replace(grant, all_publications=True)
    assert controller.handle("list_deliveries", actor, query=query).status == 403
    authority.resolve.return_value = None
    assert controller.handle("list_deliveries", actor, query=query).status == 403
    assert authority.resolve.call_count == 7


def test_link_check_does_not_probe_mismatched_scope(m09, operator):
    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service = m09["service"]
    row, = service.list_deliveries(operator).data["items"]
    service.publications.report_readable = Mock(wraps=service.publications.report_readable)
    for mismatch in ({"customer_id": MEMBER_B}, {"publication_id": str(uuid4())}):
        assert not service.list_deliveries(operator, check_delivery_id=row["id"], **mismatch).data["items"]
    service.publications.report_readable.assert_not_called()


def test_retained_history_detail_is_visible_only_to_former_recipient(m09, member_a, member_b):
    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service = m09["service"]
    assert DispatchWorker(service).run_once("send", TENANT).accepted == 1
    set_entitlement(m09, state="terminated")
    service.report_access.sign = Mock(side_effect=AssertionError("no historical ticket"))
    for actor in (member_a, member_b):
        with pytest.raises(ForbiddenError) as exc:
            service.request_member_report_access(actor, REPORT_VERSION_X)
        assert exc.value.status == 403 and exc.value.code == "report_access_not_entitled"
        assert ("紀錄仍保留" in exc.value.detail) == (actor == member_a)
    service.report_access.sign.assert_not_called()
