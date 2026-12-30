"""Contracts between the model and the deterministic code.

Everything the model returns is described here. Two rules shape these types:

* The model must always have an honest way out: `status` says absent/unclear, nullable
  values stay null, and enums carry `other` (with a detail field) and `unclear`.
* Every property is required and at most 16 may be nullable. Providers differ in how much of
  JSON Schema they enforce, and 16 union types is the lowest limit found so far. Enums use an
  explicit `not_stated` member instead of null to stay under it.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class LooseEnum(StrEnum):
    """Not every provider enforces enum capitalisation."""

    @classmethod
    def _missing_(cls, value: object) -> LooseEnum | None:
        text = str(value).casefold()
        return next((member for member in cls if member.value.casefold() == text), None)


class Status(LooseEnum):
    FOUND = "found"
    ABSENT = "absent"
    UNCLEAR = "unclear"


class PartyRole(LooseEnum):
    CUSTOMER = "customer"
    SUPPLIER = "supplier"
    LANDLORD = "landlord"
    TENANT = "tenant"
    OTHER = "other"
    UNCLEAR = "unclear"


class Currency(LooseEnum):
    BRL = "BRL"
    USD = "USD"
    EUR = "EUR"
    OTHER = "other"
    NOT_STATED = "not_stated"


class AdjustmentIndex(LooseEnum):
    IPCA = "IPCA"
    IGPM = "IGP-M"
    INPC = "INPC"
    FIXED = "fixed_rate"
    OTHER = "other"
    UNCLEAR = "unclear"
    NOT_STATED = "not_stated"


class WhoMayTerminate(LooseEnum):
    BOTH = "both"
    CUSTOMER_ONLY = "customer_only"
    SUPPLIER_ONLY = "supplier_only"
    UNCLEAR = "unclear"
    NOT_STATED = "not_stated"


class PenaltyBase(LooseEnum):
    TOTAL = "total_value"
    REMAINING = "remaining_value"
    MONTHLY = "monthly_value"
    OTHER = "other"
    UNCLEAR = "unclear"
    NOT_STATED = "not_stated"


class DisputeForum(LooseEnum):
    COURT = "court"
    ARBITRATION = "arbitration"
    OTHER = "other"
    UNCLEAR = "unclear"
    NOT_STATED = "not_stated"


class YesNo(LooseEnum):
    YES = "yes"
    NO = "no"
    UNCLEAR = "unclear"
    NOT_STATED = "not_stated"


class ModelOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExtractedField(ModelOutput):
    status: Status
    evidence: list[str]
    unclear_reason: str
    confidence: float = Field(ge=0, le=1)


class Party(ModelOutput):
    name: str
    role: PartyRole
    role_detail: str | None
    tax_id: str | None


class PartiesField(ExtractedField):
    items: list[Party]


class TermField(ExtractedField):
    start_date: str | None
    end_date: str | None
    duration_months: int | None
    auto_renewal: YesNo


class Installment(ModelOutput):
    description: str
    quantity: int
    unit_amount: float


class PriceField(ExtractedField):
    currency: Currency
    total_amount: float | None
    installments: list[Installment]


class AdjustmentField(ExtractedField):
    index: AdjustmentIndex
    index_detail: str | None
    periodicity_months: int | None


class TerminationField(ExtractedField):
    convenience: WhoMayTerminate
    notice_days: int | None


class PenaltyField(ExtractedField):
    percent: float | None
    base: PenaltyBase
    base_detail: str | None


class JurisdictionField(ExtractedField):
    forum: DisputeForum
    city: str | None
    state: str | None


class DataProtectionField(ExtractedField):
    roles_defined: YesNo
    incident_notice_hours: int | None


class ContractExtraction(ModelOutput):
    parties: PartiesField
    term: TermField
    price: PriceField
    adjustment: AdjustmentField
    termination: TerminationField
    penalty: PenaltyField
    jurisdiction: JurisdictionField
    data_protection: DataProtectionField


FIELD_NAMES: tuple[str, ...] = tuple(ContractExtraction.model_fields)
FIELD_LABELS: dict[str, str] = {
    "parties": "Partes",
    "term": "Vigência",
    "price": "Valor",
    "adjustment": "Reajuste",
    "termination": "Rescisão",
    "penalty": "Multa",
    "jurisdiction": "Foro",
    "data_protection": "Proteção de dados",
}
# What people read in place of enum values.
VALUE_LABELS: dict[str, str] = {
    "found": "encontrado",
    "absent": "ausente",
    "unclear": "ambíguo",
    "other": "outro",
    "not_stated": "não informado",
    "customer": "contratante",
    "supplier": "contratada",
    "landlord": "locadora",
    "tenant": "locatária",
    "fixed_rate": "percentual fixo",
    "both": "ambas as partes",
    "customer_only": "só o contratante",
    "supplier_only": "só a contratada",
    "total_value": "valor total",
    "remaining_value": "valor remanescente",
    "monthly_value": "valor mensal",
    "court": "Judiciário",
    "arbitration": "arbitragem",
    "yes": "sim",
    "no": "não",
}
META_KEYS = frozenset(ExtractedField.model_fields)


def field_value(field: ExtractedField) -> dict[str, Any]:
    """The typed content of a field, without status, evidence and confidence."""
    return {k: v for k, v in field.model_dump(mode="json").items() if k not in META_KEYS}


def is_empty_value(field: ExtractedField) -> bool:
    return all(v in (None, [], "not_stated") for v in field_value(field).values())


def uncertain_enums(field: ExtractedField) -> list[str]:
    """Names of properties the model answered with `other` or `unclear`."""
    found = [k for k, v in field_value(field).items() if v in ("other", "unclear")]
    if isinstance(field, PartiesField):
        found += [
            f"items[{i}].role"
            for i, party in enumerate(field.items)
            if party.role in (PartyRole.OTHER, PartyRole.UNCLEAR)
        ]
    return found


class RuleVerdict(LooseEnum):
    COMPLIANT = "compliant"
    DEVIATION = "deviation"
    NOT_ADDRESSED = "not_addressed"
    UNCLEAR = "unclear"


class RuleAssessment(ModelOutput):
    rule_id: str
    evidence: list[str]
    explanation: str
    verdict: RuleVerdict
    confidence: float = Field(ge=0, le=1)


class PlaybookAnalysis(ModelOutput):
    assessments: list[RuleAssessment]


class ReviewVerdict(LooseEnum):
    CONFIRMED = "confirmed"
    DISPUTED = "disputed"
    UNCLEAR = "unclear"


class ClaimReview(ModelOutput):
    claim_id: str
    evidence: list[str]
    reason: str
    verdict: ReviewVerdict


class MissedIssue(ModelOutput):
    topic: str
    evidence: list[str]
    reason: str


class SecondReview(ModelOutput):
    reviews: list[ClaimReview]
    missed: list[MissedIssue]
