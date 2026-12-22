"""Start a loopback-only synthetic Workbench fixture for the browser test."""
from __future__ import annotations

import sys
from datetime import datetime, timezone

import uvicorn
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import Seeder, iso, seed_app
from longhao_platform.synthetic_world import existing_world
from modules.legendflow_delivery.ports import SendOutcome


def main() -> None:
    runtime = PlatformRuntime.bootstrap()
    app = create_app(runtime)
    world = existing_world(runtime)
    world.service("M09", "channel_send").send = lambda *_: SendOutcome("timeout")
    summary = seed_app(app, runtime)
    if summary["failures"]:
        raise RuntimeError("Synthetic fixture could not load")
    with TestClient(app) as client:
        seeder = Seeder(client, world)
        for number in range(12):
            receipt = seeder.call("member-a", "POST", "/service-cases", {
                "intake_channel": "web", "category": "billing", "subject": f"合成瀏覽器驗收案件 {number + 1}",
                "description": "合成客服驗收資料", "priority": "normal",
            })
            route = f"/service-cases/{receipt.body['id']}"
            assigned = seeder.call("service-supervisor", "POST", f"{route}/assignment", {
                "assignee_id": seeder.actor("service-agent"), "reason_code": "synthetic_browser_test",
            }, etag=receipt.etag)
            notice = seeder.asset(f"Synthetic workbench customer notice {number}")
            contact = seeder.call("service-agent", "POST", f"{route}/interactions", {
                "channel": "phone", "direction": "outbound", "occurred_at": iso(datetime.now(timezone.utc)),
                "recording_consent_evidence_id": seeder.asset(f"Synthetic call consent {number}").asset_id,
                "content_asset_id": notice.asset_id, "summary": "合成回覆完成",
            }, etag=assigned.etag)
            seeder.service("M13", "contact_evidence").attest(
                world.tenant_id, receipt.body["id"], contact.body["id"], notice.asset_id, "notified",
            )
            # The interaction response's ETag is the interaction's own version, not the
            # case's -- refetch the case to resolve it with its real current version.
            current = seeder.call("service-agent", "GET", route)
            seeder.call("service-agent", "POST", f"{route}/resolution", {
                "resolution_code": "answered", "resolution_summary": "合成回覆完成",
                "customer_notice_evidence_id": notice.asset_id,
            }, etag=current.etag)

    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_config=None)


if __name__ == "__main__":
    main()