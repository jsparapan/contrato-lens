"""Reading numbers and dates the way Brazilian contracts write them."""

from __future__ import annotations

import re
from datetime import date

_MONTHS = {
    name: number
    for number, name in enumerate(
        [
            "janeiro",
            "fevereiro",
            "março",
            "abril",
            "maio",
            "junho",
            "julho",
            "agosto",
            "setembro",
            "outubro",
            "novembro",
            "dezembro",
        ],
        start=1,
    )
}
_UNITS = {
    "um": 1,
    "uma": 1,
    "dois": 2,
    "duas": 2,
    "três": 3,
    "quatro": 4,
    "cinco": 5,
    "seis": 6,
    "sete": 7,
    "oito": 8,
    "nove": 9,
}
_TEENS = {
    "dez": 10,
    "onze": 11,
    "doze": 12,
    "treze": 13,
    "quatorze": 14,
    "catorze": 14,
    "quinze": 15,
    "dezesseis": 16,
    "dezessete": 17,
    "dezoito": 18,
    "dezenove": 19,
}
_TENS = {
    "vinte": 20,
    "trinta": 30,
    "quarenta": 40,
    "cinquenta": 50,
    "sessenta": 60,
    "setenta": 70,
    "oitenta": 80,
    "noventa": 90,
}
_WORD_NUMBER = re.compile(
    rf"\b(?:(?P<tens>{'|'.join(_TENS)})(?:\s+e\s+(?P<unit>{'|'.join(_UNITS)}))?"
    rf"|(?P<teen>{'|'.join(_TEENS)})|(?P<single>{'|'.join(_UNITS)}))\b",
    re.IGNORECASE,
)
_DIGITS = re.compile(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?")
_NUMERIC_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_LONG_DATE = re.compile(
    rf"\b(\d{{1,2}})[ºo°]?\s+de\s+({'|'.join(_MONTHS)})\s+de\s+(\d{{4}})\b", re.I
)


def numbers_in(text: str) -> set[float]:
    """Every number in digits (1.234,56) or in words (up to noventa e nove), dates excluded."""
    for pattern in (_NUMERIC_DATE, _ISO_DATE, _LONG_DATE):
        text = pattern.sub(" ", text)
    found = {float(m.replace(".", "").replace(",", ".")) for m in _DIGITS.findall(text)}
    for match in _WORD_NUMBER.finditer(text):
        words = {k: v.lower() for k, v in match.groupdict().items() if v}
        if "tens" in words:
            found.add(float(_TENS[words["tens"]] + _UNITS.get(words.get("unit", ""), 0)))
        elif "teen" in words:
            found.add(float(_TEENS[words["teen"]]))
        else:
            found.add(float(_UNITS[words["single"]]))
    return found


def numbers_before(text: str, unit: str) -> set[float]:
    """Numbers that qualify a unit: `2 (dois) anos` gives {2.0} for unit `anos?`."""
    amount = r"[\w.,]+(?:\s+e\s+\w+)?(?:\s*\([^)]*\))?"
    matches = re.finditer(rf"({amount})\s+(?:{unit})\b", text, re.IGNORECASE)
    return set().union(*(numbers_in(m[1]) for m in matches))


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def dates_in(text: str) -> set[date]:
    candidates = [
        *(_safe_date(int(y), int(m), int(d)) for d, m, y in _NUMERIC_DATE.findall(text)),
        *(_safe_date(int(y), int(m), int(d)) for y, m, d in _ISO_DATE.findall(text)),
        *(
            _safe_date(int(y), _MONTHS[month.lower()], int(d))
            for d, month, y in _LONG_DATE.findall(text)
        ),
    ]
    return {d for d in candidates if d}


def parse_iso(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def months_between(start: date, end: date) -> float:
    """Months covered by a term, tolerating both inclusive and exclusive end dates."""
    return (end.year - start.year) * 12 + (end.month - start.month) + (end.day - start.day) / 30


def format_brl(value: float) -> str:
    return f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
