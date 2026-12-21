"""BUS-20-03. Query the current signer's exact M07 version through the mounted API."""
from datetime import timedelta

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from qa.test_ux_v4_people import (
    SIGNER, change_work, frozen_report, iso, people, signing_ready, work,
)

WORK = "/api/v1/people/work-items"
SUPERVISOR = "research-supervisor"


def query(seed, version, actor=SIGNER, *, status=200):
    response = seed.client.get(WORK, params={"report_version_id": version},
                               headers={"Authorization": PERSONAS_BY_KEY[actor].authorization})
    assert response.status_code == status, response.text
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()
    if status != 200:
        assert "signing_qualification" not in body and "items" not in body
        return body["code"]
    assert set(body) == {"items", "policy", "signing_qualification"}
    assert body["items"] == []
    return body["signing_qualification"]


def test_only_own_verified_credential_for_the_requested_version(people):
    _, seed = people
    version, content, etag = frozen_report(seed)
    frozen_report(seed, instrument="0050", title="另一份合成報告")
    expiry = seed.now + timedelta(days=5)
    signing_ready(seed, content["credential_id"], credential_until=expiry)
    assigned = change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)
    assert assigned.body["expires_at"] != iso(expiry)
    assert "signing_qualification" not in assigned.body
    assert len(seed.call(SIGNER, "GET", "/people/work-items").body["items"]) == 2
    assert "signing_qualification" not in work(seed, SIGNER, version)
    assert query(seed, version) == {
        "tenant_id": seed.world.tenant_id, "actor_id": seed.actor(SIGNER),
        "report_version_id": version, "report_revision": int(etag.strip('"')),
        "qualified": True, "blocking_reason": None,
        "credential_id": content["credential_id"], "valid_until": iso(expiry),
        "service_scope": {"role": "analyst_signer", "purpose": "analyst_report",
                          "classification": "research_confidential", "resource_id": version},
    }
