"""In-process transport for profile-review.test.mjs. No listener or external service.

The React App sends its real requests to the composed application. The named
actions only stand in for LegendFlow, the object store and the member's website.
"""
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests/modules/customer_identity_application"))

from modules.customer_identity_application.domain import MergeStatement  # noqa: E402
from test_ux5_profile_subflow_behavior import ADAPTER, INGRESS, Desk, _asset, auth, missing, post_callback, settle_aml_case  # noqa: E402


class Website(Desk):
    def __init__(self):
        super().__init__()
        self.sites = {}

    def submit(self, name, version=1, shares=None, lose_file=False, differs=None, **answers):
        """The customer submits the questionnaire. A lost file never arrived, and a differing one arrived changed."""
        site = self.sites.get(name)
        if site is None:
            phone = f"+{next(self.phones)}"
            site = self.arrive(phone=self.sites[shares].phone) if shares else self.signup(phone=phone)
            site.phone, self.sites[name] = phone, site
            version = 2 if shares else version
        self.questionnaire(site, **answers)
        changes = {}
        if lose_file:
            site.lost, changes = missing()
        site.sent = self.event(site, version, **changes)
        if differs == "answers":
            site.sent["answer_sha256"] = "c" * 64
        elif differs:
            site.sent["attachments"][0].update({"sha256": "c" * 64} if differs == "file" else {"size_bytes": 1})
        site.events = {**getattr(site, "events", {}), version: site.sent}
        return {**self.deliver(site.sent), "customer": site.customer, "rid": site.rid}

    def contradict(self, name, version):
        """The website repeats an earlier event with other content. Returns how that was answered."""
        event = {**self.sites[name].events[version], "answer_sha256": "d" * 64}
        return self.send(ADAPTER, INGRESS, event).status_code

    def resend(self, name):
        """The website repeats its last event, as after a repaired transfer."""
        return self.deliver(self.sites[name].sent)

    def restore(self, name):
        self.world.register_asset("合成原檔還原", asset_id=self.sites[name].lost, content="合成原檔")
        return {}

    def evidence(self, name):
        """What the website would hand over after the customer completed the identity check."""
        return _asset(self.client, self.sites[name].customer, "合成本人驗證", f"合成本人驗證 {name}")

    def sign_up_proof(self, name):
        """The stored proof the account was created with. It is all M01 had when it saw the shared phone."""
        self.world.register_asset("合成註冊驗證", asset_id=self.sites[name].proof, content="合成註冊驗證")
        return self.sites[name].proof

    def legacy_mixed_case(self, name):
        """Seed the invalid historical shape only. All recovery goes through the mounted routes."""
        site = self.sites[name]
        [case_id] = self.receipt(site.rid)["duplicate_review_case_ids"]
        asset = self.evidence(name)["asset_id"]
        state = self.repo.snapshot()
        case = state.merge_cases[self.tenant, case_id]
        case.evidence_asset_ids.append(asset)
        case.statements.append(MergeStatement("proposal", case.proposer_id, "舊提案", None,
                                              [site.proof, asset], datetime.now(timezone.utc)))
        case.version += 1
        self.repo.replace_for_test(state)
        return {"id": case_id, "asset": asset, "proof": site.proof}

    def link_account(self, target, source, actor="cms-operator"):
        response = self.send(actor, f"/customers/{self.sites[target].customer}/identity-links",
                             {"provider": "legendflow", "verified_proof_ref": self.sites[source].proof}, version=1)
        return {"status": response.status_code, "code": response.json().get("code")}

    def holds(self, actor, *roles):
        """One person with the given roles, for example both the proposing and the reviewing one."""
        issuer, marker = self.runtime.base_authenticator, auth(actor)["Authorization"]
        person = replace(issuer._principals[marker], roles=frozenset(roles))
        issuer._principals = {**issuer._principals, marker: person}
        return {}

    def member(self):
        member = self.onboard("member-a")
        self.sites["member"] = site = self.signup(subject="synthetic:member-a")
        assert site.customer == member["customer_id"]
        return member

    def screening(self, member):
        """An application that waits for the screening provider."""
        return self.onboard(member, stop_after="screening")

    def screened(self, screening, result):
        """The provider's signed callback, on the published route."""
        post_callback(self.seeder, screening, result)
        return {}

    def released(self, application):
        return settle_aml_case(self, application, "approve")

    def application(self, name):
        return self.apply(self.sites[name].customer).json()

    def send_back(self, application, fields):
        """The company returns the application because of the customer's own data."""
        return self.returned(application, fields).data

    def withdrawn(self, application):
        response = self.withdraw(application, self.read("cms-operator", f"/applications/{application}")["version"])
        assert response.status_code == 200, response.text
        return response.json()

    def rows(self, name):
        return len(getattr(self.repo.snapshot(), name))


desk = Website()
for line in sys.stdin:
    request = json.loads(line)
    if "act" in request:
        print(json.dumps({"body": getattr(desk, request["act"])(*request["args"], **request["named"])}), flush=True)
        continue
    response = desk.client.request(request["method"], request["path"], headers=request["headers"], content=request.get("body"))
    print(json.dumps({"status": response.status_code, "body": response.json(), "etag": response.headers.get("ETag")}), flush=True)
