"""A later original cannot point backwards at an older signed publication."""
import pytest

from conftest import TENANT, create_series, version_body
from modules.publication.domain import ConflictError, ForbiddenError, StaleVersionError
from test_uat import REPORT_A, REPORT_B, SIGNATURE_A, SIGNATURE_B, _publish


def test_correction_chronology_and_command_isolation(m08, analyst, analyst_reviewer):
    service, repository = m08["service"], m08["repository"]
    ids = []
    for i, (report, signature) in enumerate(((REPORT_A, SIGNATURE_A), (REPORT_B, SIGNATURE_B))):
        series = create_series(service, analyst, f"chronology-series-{i}", strategy=f"momentum-core-v{i+1}").data
        version = service.create_recommendation_version(
            analyst, series["id"], version_body(report), expected_version=1, idempotency_key=f"chronology-version-{i}",
        ).data
        _publish(m08, series["id"], version["id"], report, signature)
        ids.append(repository.snapshot().publications_by_version[TENANT, version["id"]])
        m08["clock"].advance(60)

    def link(actor, original, replacement, report, key, version=1):
        return service.link_publication_correction(
            actor, original, {"replacement_publication_id": replacement,
                              "replacement_report_version_id": report, "reason_code": "material_correction"},
            expected_version=version, idempotency_key=key,
        )

    first, second = ids
    before = repository.snapshot()
    with pytest.raises(ForbiddenError):
        link(analyst, first, second, REPORT_B, "unauthorized-link")
    with pytest.raises(StaleVersionError):
        link(analyst_reviewer, first, second, REPORT_B, "stale-link", 2)
    with pytest.raises(ConflictError, match="newer"):
        link(analyst_reviewer, second, first, REPORT_A, "backwards-link")
    after = repository.snapshot()
    assert after.publications == before.publications and after.outbox == before.outbox
    linked = link(analyst_reviewer, first, second, REPORT_B, "forward-link")
    replay = link(analyst_reviewer, first, second, REPORT_B, "forward-link")
    assert replay.idempotency_replayed and replay.data == linked.data
    final = repository.snapshot()
    assert final.publications[TENANT, first].published_at == before.publications[TENANT, first].published_at
    assert len([event for event in final.outbox.values() if event.event_type == "publication.corrected"]) == 1
