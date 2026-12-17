"""UC-21-F capabilities through the existing test-only router and real command path."""
from test_ux5_vendor_http import Case, Http, catalog, http  # noqa: F401


def test_initial_http_actions(http):
    view = http.read()
    assert (view["status"], view["version"]) == ("new", 0)
    assert view["allowed_actions"] == ["submit"]
    assert http.read(who="checker")["allowed_actions"] == []
    assert view == http.case.view()


if __name__ == "__main__":
    # Pipe the built admin's requests through TestClient without a listening socket.
    import json
    import sys
    from pathlib import Path
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as tmp:
        case = Case(catalog.__wrapped__(Path(tmp)))
        api = Http(case)
        print(json.dumps({"id": str(case.uid), "actors": [
            {"key": key, "actor_id": str(actor.actor_id), "actor_type": actor.actor_type,
             "label": key, "group": "合成", "roles": sorted(actor.roles), "authorization": key}
            for key, actor in api.auth._principals.items()
        ]}))
        with api.client:
            for line in sys.stdin:
                request = json.loads(line)
                reply = api.client.request(**request)
                print(json.dumps({"status": reply.status_code, "headers": dict(reply.headers), "body": reply.text}))
        assert not case.provider.external_actions
