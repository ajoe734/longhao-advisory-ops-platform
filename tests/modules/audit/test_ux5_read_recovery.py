"""UC-20 workspace pagination and plan reads across synthetic staff changes."""

from qa.test_ux_v4_audit import (
    LEAD, OWNER, REVIEWER, checked, denied, get, plan_body, platform, post, schemas, source_event,
)


def test_workspace_cursor_and_plan_access_after_identity_change(platform, schemas):
    client, runtime = platform
    source = source_event(client)
    draft_ids = set()
    for kind in ("annual", "project"):
        body = plan_body(client, source, kind=kind)
        draft = checked(post(client, "/plans", body, LEAD), 201, schemas, "AuditPlanDetail")
        assert draft["state"] == "draft"
        draft_ids.add(draft["id"])
    assert len(draft_ids) == 2
    before_reads = runtime.store.outbox()
    changes = [event for event in before_reads if event.event_type == "audit.plan_changed"]
    assert len(changes) == 2
    assert {str(event.aggregate_id) for event in changes} == draft_ids

    def workspace(actor, **params):
        return checked(get(client, "/workspace", actor, limit=1, **params), 200, schemas, "AuditWorkspace")

    first = workspace(LEAD)
    first_plan, = first["plans"]
    assert first_plan["id"] in draft_ids
    cursor = first["next_cursor"]
    assert cursor
    path = f"/plans/{first_plan['id']}"

    # The platform admin has the auditor role but is not assigned to either draft.
    for actor, status, code in (
        ("platform-admin", 404, "AUDIT_PLAN_NOT_FOUND"),
        ("outside-tenant", 404, "AUDIT_PLAN_NOT_FOUND"),
        (OWNER, 403, "AUTHORIZATION_DENIED"),
    ):
        denied(get(client, "/workspace", actor, limit=1, cursor=cursor), 422, "AUDIT_CURSOR_INVALID")
        denied(get(client, path, actor), status, code)
        fresh = workspace(actor)
        assert fresh["plans"] == fresh["assignments"] == []
        assert fresh["next_cursor"] is None

    for actor, actions in ((REVIEWER, ["approve_audit_plan"]), (LEAD, ["revise_audit_plan"])):
        assert workspace(actor)["plans"] == first["plans"]
        detail = checked(get(client, path, actor), 200, schemas, "AuditPlanDetail")
        assert detail["id"] == first_plan["id"]
        assert detail["allowed_actions"] == actions

    second = workspace(LEAD, cursor=cursor)
    second_plan, = second["plans"]
    assert {first_plan["id"], second_plan["id"]} == draft_ids
    assert second["next_cursor"] is None
    assert runtime.store.outbox() == before_reads
