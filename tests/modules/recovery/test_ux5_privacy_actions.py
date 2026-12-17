"""UC-21-E capabilities through DEV-5's isolated router and the real command store."""
from test_ux5_privacy_http import http  # noqa: F401
from test_ux5_privacy_requests import catalog  # noqa: F401


def snapshot(api):
    # Include denial audits as well as successful writes and all receipt reads.
    return api.s.record(), api.s.store.audits(), api.s.store.outbox(), tuple(api.s.source.calls)


def read(api, who, *, suffix="", status=200):
    before = snapshot(api)
    response = api.get(who, suffix)
    assert snapshot(api) == before
    assert response.status_code == status, response.text
    if not suffix and status == 200:
        assert response.headers["etag"] == f'"{before[0].version}"'
        assert response.json()["version"] == before[0].version
    return response.json()


def actions(api, who, *expected):
    view = read(api, who)
    assert view["allowed_actions"] == list(expected)
    return view


def test_incomplete_intake_exposes_only_scoped_refresh(http):
    original = http.s.source.original
    http.s.change(verified_subject_id=None, scope_evidence=None)
    http.act("owner", "receive")
    view = actions(http, "owner", "refresh")
    assert view["missing"] == ["identity", "scope"]
    actions(http, "maker")
    actions(http, "checker")
    http.s.source.original = original
    actions(http, "maker")  # The aggregate still needs an explicit refresh.
    http.act("owner", "refresh")
    assert actions(http, "maker", "assess")["received_at"] == view["received_at"]
