"""Monthly price indices from the Banco Central do Brasil time series system (SGS).

Only a series code and two dates are sent. Docs: https://dadosabertos.bcb.gov.br
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, Field, PlainSerializer, TypeAdapter

from contrato_lens.analysis.schema import AdjustmentIndex
from contrato_lens.errors import ErrorCategory, SourceError
from contrato_lens.sources.http import Fetched, PublicHttp, source_error

SOURCE = "Banco Central do Brasil (SGS)"
SERIES = {AdjustmentIndex.IPCA: 433, AdjustmentIndex.IGPM: 189, AdjustmentIndex.INPC: 188}
CACHE_TTL = timedelta(hours=24)
# The API refuses longer ranges.
MAX_YEARS = 10


def _parse_day(value: object) -> object:
    return datetime.strptime(value, "%d/%m/%Y").date() if isinstance(value, str) else value


class MonthlyRate(BaseModel):
    """Percent change in one month, as published: 0.42 means 0,42%."""

    month: Annotated[
        date,
        BeforeValidator(_parse_day),
        PlainSerializer(lambda d: d.strftime("%d/%m/%Y"), when_used="json"),
        Field(alias="data"),
    ]
    percent: Annotated[Decimal, Field(alias="valor", gt=-50, lt=100, allow_inf_nan=False)]


_RATES = TypeAdapter(list[MonthlyRate])


def monthly_rates(
    http: PublicHttp, index: AdjustmentIndex, first: date, last: date
) -> Fetched[dict[date, Decimal]]:
    """Published rates by month (day 1). Months not yet published are simply not in the dict."""
    if index not in SERIES:
        raise source_error(
            ErrorCategory.BUSINESS, "unsupported_index", f"Índice {index} não é consultado aqui."
        )
    first, last = first.replace(day=1), last.replace(day=1)
    if last < first or last.year - first.year >= MAX_YEARS:
        raise source_error(
            ErrorCategory.VALIDATION,
            "invalid_period",
            f"O período precisa estar em ordem e ter menos de {MAX_YEARS} anos.",
        )
    url = f"https://api.bcb.gov.br/dados/serie/bcdata.sgs.{SERIES[index]}/dados"
    params = {
        "formato": "json",
        "dataInicial": first.strftime("%d/%m/%Y"),
        "dataFinal": last.strftime("%d/%m/%Y"),
    }
    # SGS answers 404 when the series has no value in the range, such as future months.
    fetched = http.get_json(SOURCE, url, params, _RATES, ttl=CACHE_TTL, empty=[], empty_on_404=True)
    rates = {point.month: point.percent for point in fetched.value}
    unexpected = any(m.day != 1 or not first <= m <= last for m in rates)
    if unexpected or len(rates) != len(fetched.value):
        raise SourceError(
            ErrorCategory.VALIDATION,
            "malformed",
            f"{SOURCE} devolveu meses repetidos ou fora do período.",
            is_retryable=False,
        )
    return Fetched(rates, fetched.provenance)
