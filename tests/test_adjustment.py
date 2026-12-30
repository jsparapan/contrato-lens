from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import httpx2
import pytest
from pydantic import ValidationError
from support import Server, recorded

from contrato_lens import adjustment
from contrato_lens.adjustment import AdjustmentRequest, compute
from contrato_lens.analysis.schema import AdjustmentIndex

YEAR = AdjustmentRequest(
    index=AdjustmentIndex.IPCA,
    amount=Decimal("10000"),
    start=date(2025, 3, 1),
    end=date(2026, 2, 28),
    periodicity_months=12,
)


def test_accumulated_index_and_adjusted_value() -> None:
    server = Server(recorded("bcb_ipca.json"))
    [cycle] = adjustment.calculate(server.http, YEAR).cycles
    assert cycle.effective == date(2026, 3, 1)
    assert cycle.months[0].month == date(2025, 3, 1) and len(cycle.months) == 12
    assert cycle.accumulated_percent == Decimal("3.8125")
    assert cycle.amount_after == Decimal("10381.25")


def test_missing_month_stops_the_value_from_there_on() -> None:
    request = YEAR.model_copy(update={"end": date(2026, 8, 31), "periodicity_months": 6})
    rates = {date(2025, m, 1): Decimal(1) for m in range(3, 9)}
    rates |= {date(2026, m, 1): Decimal(1) for m in range(3, 9)}
    first, second, third = compute(request, rates)
    assert first.amount_after == Decimal("10615.20")
    assert second.amount_after is None and len(second.missing) == 6
    assert third.accumulated_percent is not None
    assert third.amount_before is None and third.amount_after is None


def test_short_term_fetches_nothing() -> None:
    server = Server(httpx2.Response(500))
    request = YEAR.model_copy(update={"end": date(2025, 12, 31)})
    assert adjustment.calculate(server.http, request).cycles == [] and not server.requests


@pytest.mark.parametrize(
    "change", [{"index": "other"}, {"amount": "-1"}, {"amount": "NaN"}, {"end": date(2025, 1, 1)}]
)
def test_invalid_calculation_inputs(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AdjustmentRequest.model_validate({**YEAR.model_dump(), **change})
