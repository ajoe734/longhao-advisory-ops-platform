"""UC-16 refund safeguards through the registered M14 and M04 HTTP routes."""
import pytest

from modules.aml_cft.domain import ActorContext as ReviewActor
from modules.finance_control.ports import RefundProviderResult
from tests.modules.refund.test_ux5_refund_subflow_behavior import CHECKER, MAKER, desk, harness  # noqa: F401


def refer(desk, decision=None):
    desk.call(MAKER, "POST", "/aml/payment-referrals", {"original_payment_id": desk.deal["payment_id"]})
    if decision:
        desk.harness.resolve_aml_case(desk.deal["application_id"], decision)


@pytest.mark.parametrize("decision,expected", [(None, "pending"), ("deny", "denied")])
def test_original_payment_must_clear_review_before_approval(desk, decision, expected):
    refund = desk.request(desk.deal, 1000)
    refer(desk, decision)
    review = desk.harness.service("M04", "service").refund_payment_eligibility(
        ReviewActor(desk.world.tenant_id, desk.harness.actor_id(CHECKER), frozenset({"finance_checker"})),
        desk.deal["payment_id"],
    )
    assert review.status == expected and not review.eligible
    response = desk.decide(refund)
    if response.status == 200:
        response = desk.pay_out(response, outcome=RefundProviderResult("confirmed", "synthetic-refund", desk.now))
    assert (review.status, response.status, desk.read(refund).body["state"], len(desk.provider.submit_calls)) == (
        expected, 409, "approval_pending", 0,
    )
