"""UC-12-C-E03. Exercise the periods submitted by the CRM desk to M14."""
from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from longhao_platform import synthetic_seed
from qa.test_ux_v4_finance import earned_refund_window
from tests.modules.ownership_pool.test_ux5_attribution_subflow_behavior import desk


@pytest.mark.parametrize(("day", "refund_end", "calendar_start", "calendar_end"), [
    ("2024-02-29", "2024-03-28", "2024-02-01", "2024-03-01"),
    ("2025-02-28", "2025-03-28", "2025-02-01", "2025-03-01"),
    ("2026-12-31", "2027-01-28", "2026-12-01", "2027-01-01"),
    ("2027-01-01", "2027-01-29", "2027-01-01", "2027-02-01"),
    ("2027-04-30", "2027-05-28", "2027-04-01", "2027-05-01"),
])
def test_interrupted_refund_close_restores_the_next_calendar_run(desk, day, refund_end, calendar_start, calendar_end):
    desk.now = datetime.fromisoformat(day).replace(tzinfo=UTC)
    original = synthetic_seed._month
    # Interrupt evidence collection after each real revenue run, before approval.
    with patch.object(desk, "asset", side_effect=InterruptedError("review interrupted")):
        with pytest.raises(InterruptedError, match="review interrupted"), earned_refund_window():
            desk.month_close({})
        assert synthetic_seed._month is original
        first, = desk.read("finance-operator", "/finance/revenue-runs")["items"]
        assert (first["period_start"], first["period_end"]) == (day, refund_end)

        with pytest.raises(InterruptedError, match="review interrupted"):
            desk.month_close({})
    runs = desk.read("finance-operator", "/finance/revenue-runs")["items"]
    following, = [row for row in runs if row["id"] != first["id"]]
    assert (following["period_start"], following["period_end"]) == (calendar_start, calendar_end)
