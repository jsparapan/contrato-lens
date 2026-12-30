"""Field-level scoring, always broken down by segment, field and confidence band."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from contrato_lens.analysis.report import FieldResult
from contrato_lens.analysis.schema import ExtractedField, Status, field_value

# Free-text descriptions have many right answers; they are not compared.
_IGNORED = {"role_detail", "index_detail", "base_detail", "description", "state"}


def _comparable(value: Any) -> Any:
    if isinstance(value, dict):
        return tuple((k, _comparable(v)) for k, v in sorted(value.items()) if k not in _IGNORED)
    if isinstance(value, list):
        return tuple(sorted((_comparable(v) for v in value), key=repr))
    if isinstance(value, str):
        return " ".join(value.casefold().split()).rstrip(".")
    return float(value) if isinstance(value, int | float) else value


@dataclass(frozen=True)
class FieldScore:
    case: str
    segment: str
    field: str
    correct: bool
    fabricated: bool
    missed: bool
    confidence: float
    auto_accepted: bool


def score_field(case: str, segment: str, gold: ExtractedField, got: FieldResult) -> FieldScore:
    same_status = gold.status is got.status
    # In an unclear field the point is to flag the ambiguity, not which reading was written down.
    same_value = gold.status is Status.UNCLEAR or (
        _comparable(field_value(gold)) == _comparable(got.value)
    )
    return FieldScore(
        case=case,
        segment=segment,
        field=got.name,
        correct=same_status and same_value,
        fabricated=gold.status is Status.ABSENT and got.status is Status.FOUND,
        missed=gold.status is Status.FOUND and got.status is Status.ABSENT,
        confidence=got.confidence,
        auto_accepted=not got.review_reasons,
    )


def confidence_band(score: FieldScore) -> str:
    if score.confidence >= 0.9:
        return "0.90-1.00"
    return "0.75-0.89" if score.confidence >= 0.75 else "0.00-0.74"


def table(title: str, scores: Iterable[FieldScore], key: Callable[[FieldScore], str]) -> list[str]:
    groups: dict[str, list[FieldScore]] = defaultdict(list)
    for score in scores:
        groups[key(score)].append(score)
    lines = [
        f"\n{title}",
        f"  {'grupo':28}{'n':>5}{'acerto':>9}{'inventou':>10}{'omitiu':>8}{'auto':>7}{'erro no auto':>14}",
    ]
    for name, group in sorted(groups.items()):
        auto = [s for s in group if s.auto_accepted]
        auto_error = f"{sum(not s.correct for s in auto)}/{len(auto)}"
        lines.append(
            f"  {name:28}{len(group):>5}{sum(s.correct for s in group) / len(group):>9.0%}"
            f"{sum(s.fabricated for s in group):>10}{sum(s.missed for s in group):>8}"
            f"{len(auto):>7}{auto_error:>14}"
        )
    return lines


def render(scores: list[FieldScore]) -> str:
    return "\n".join(
        [
            *table("Por segmento", scores, lambda s: s.segment),
            *table("Por campo", scores, lambda s: s.field),
            *table("Por segmento e campo", scores, lambda s: f"{s.segment}/{s.field}"),
            *table("Calibração: por faixa de confiança", scores, confidence_band),
        ]
    )
