"""Index adjustment computed from published monthly rates. No model takes part in the numbers.

Convention: the months of a cycle start at the month the cycle begins, so a term starting in
March 2025 with a yearly adjustment uses March 2025 to February 2026. Contracts may choose
other reference months, which is why the months are always part of the result.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Self

from pydantic import BaseModel, Field, field_validator, model_validator

from contrato_lens.analysis.report import Report
from contrato_lens.analysis.schema import (
    AdjustmentField,
    AdjustmentIndex,
    Currency,
    PriceField,
    TermField,
)
from contrato_lens.contract.ptbr import parse_iso
from contrato_lens.sources import bcb
from contrato_lens.sources.http import Provenance, PublicHttp

CONVENTION = (
    "Convenção usada: cada ciclo acumula os meses a partir do mês em que começa, aplica as taxas "
    "em cadeia e arredonda o valor para centavos. O contrato pode definir outros meses de "
    "referência, piso zero ou outra base: confira a cláusula."
)
_CENT = Decimal("0.01")


class AdjustmentRequest(BaseModel):
    index: AdjustmentIndex
    amount: Decimal = Field(gt=0, le=Decimal("1e13"), allow_inf_nan=False)
    start: date
    end: date
    periodicity_months: int = Field(ge=1, le=120)

    @field_validator("index")
    @classmethod
    def _published(cls, value: AdjustmentIndex) -> AdjustmentIndex:
        if value not in bcb.SERIES:
            raise ValueError("só IPCA, IGP-M e INPC são consultados")
        return value

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if not date(1995, 1, 1) <= self.start < self.end <= date(2100, 1, 1):
            raise ValueError("o término precisa ser depois do início, entre 1995 e 2100")
        return self


class MonthRate(BaseModel):
    month: date
    # None: not published by the source.
    percent: Decimal | None


class Cycle(BaseModel):
    effective: date
    months: list[MonthRate]
    accumulated_percent: Decimal | None
    amount_before: Decimal | None
    amount_after: Decimal | None

    @property
    def missing(self) -> list[date]:
        return [m.month for m in self.months if m.percent is None]


class AdjustmentResult(BaseModel):
    request: AdjustmentRequest
    cycles: list[Cycle]
    # None when the term holds no full cycle, so nothing was fetched.
    provenance: Provenance | None
    convention: str = CONVENTION


class Suggestion(BaseModel):
    """Inputs read from a report. A person can change any of them before the calculation."""

    index: AdjustmentIndex | None
    amount: Decimal | None
    amount_label: str
    start: date | None
    end: date | None
    periodicity_months: int | None
    missing: list[str]


def add_months(day: date, months: int) -> date:
    year, month0 = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month0 + 1, min(day.day, calendar.monthrange(year, month0 + 1)[1]))


def _effective_dates(request: AdjustmentRequest) -> list[date]:
    """End of every full cycle in the term, the one that closes with the term included."""
    dates: list[date] = []
    while True:
        effective = add_months(request.start, request.periodicity_months * (len(dates) + 1))
        if effective > request.end + timedelta(days=1):
            return dates
        dates.append(effective)


def compute(request: AdjustmentRequest, rates: dict[date, Decimal]) -> list[Cycle]:
    cycles: list[Cycle] = []
    amount: Decimal | None = request.amount
    for effective in _effective_dates(request):
        first = add_months(effective.replace(day=1), -request.periodicity_months)
        wanted = [add_months(first, i) for i in range(request.periodicity_months)]
        months = [MonthRate(month=m, percent=rates.get(m)) for m in wanted]
        factor = Decimal(1)
        for item in months:
            factor *= 1 + (item.percent or Decimal(0)) / 100
        complete = all(item.percent is not None for item in months)
        after = (
            (amount * factor).quantize(_CENT, ROUND_HALF_UP)
            if complete and amount is not None
            else None
        )
        cycles.append(
            Cycle(
                effective=effective,
                months=months,
                accumulated_percent=((factor - 1) * 100).quantize(Decimal("0.0001"), ROUND_HALF_UP)
                if complete
                else None,
                amount_before=amount,
                amount_after=after,
            )
        )
        # Later cycles build on this value. Without it, they have no amount either.
        amount = after
    return cycles


def calculate(http: PublicHttp, request: AdjustmentRequest) -> AdjustmentResult:
    dates = _effective_dates(request)
    if not dates:
        return AdjustmentResult(request=request, cycles=[], provenance=None)
    last = add_months(dates[-1].replace(day=1), -1)
    fetched = bcb.monthly_rates(http, request.index, request.start, last)
    return AdjustmentResult(
        request=request, cycles=compute(request, fetched.value), provenance=fetched.provenance
    )


def suggest(report: Report) -> Suggestion:
    adjustment = report.field("adjustment").to_extracted()
    term = report.field("term").to_extracted()
    price = report.field("price").to_extracted()
    assert isinstance(adjustment, AdjustmentField)
    assert isinstance(term, TermField)
    assert isinstance(price, PriceField)

    start = parse_iso(term.start_date or "")
    end = parse_iso(term.end_date or "")
    if start and not end and term.duration_months and 0 < term.duration_months <= 1200:
        end = add_months(start, term.duration_months) - timedelta(days=1)

    amount, label = price.total_amount, "valor total"
    if price.installments:
        recurring = max(price.installments, key=lambda item: item.quantity)
        amount, label = recurring.unit_amount, recurring.description
    if price.currency is not Currency.BRL:
        amount = None

    index = adjustment.index if adjustment.index in bcb.SERIES else None
    values = {
        "índice publicado (IPCA, IGP-M ou INPC)": index,
        "valor em reais": amount,
        "início": start,
        "término": end,
        "periodicidade": adjustment.periodicity_months,
    }
    return Suggestion(
        index=index,
        amount=None if amount is None else Decimal(str(amount)),
        amount_label=label,
        start=start,
        end=end,
        periodicity_months=adjustment.periodicity_months,
        missing=[name for name, value in values.items() if not value],
    )
