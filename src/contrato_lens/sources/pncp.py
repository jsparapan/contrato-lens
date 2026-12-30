"""Public contracts from the Portal Nacional de Contratações Públicas (PNCP).

Response models keep only what the tool uses. The supplier's name and tax id, the publishing
user and every unlisted key are dropped at validation, before anything is shown or stored.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter
from pydantic.alias_generators import to_camel

from contrato_lens.contract.document import Document, DocumentError, from_bytes
from contrato_lens.contract.security import clean_external, redact
from contrato_lens.errors import ErrorCategory
from contrato_lens.sources.http import Fetched, PublicHttp, source_error

SOURCE = "Portal Nacional de Contratações Públicas (PNCP)"
SEARCH_URL = "https://pncp.gov.br/api/consulta/v1/contratos"
RECORD_URL = "https://pncp.gov.br/api/pncp/v1/orgaos"
PAGE_SIZE = 20
MAX_DAYS = 31
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
_CONTROL = re.compile(r"(\d{14})-2-(\d{6})/(\d{4})")

CleanText = Annotated[str, Field(max_length=20_000), AfterValidator(clean_external)]


class _Record(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")


class Agency(_Record):
    razao_social: CleanText


class PublicContract(_Record):
    control: Annotated[str, Field(alias="numeroControlePNCP", pattern=rf"^{_CONTROL.pattern}$")]
    objeto_contrato: CleanText | None = None
    orgao_entidade: Agency
    # PJ company, PF natural person, PE foreigner.
    tipo_pessoa: str | None = None


class _Page(_Record):
    data: list[PublicContract]
    total_registros: int
    total_paginas: int


class PublicDocument(_Record):
    sequencial_documento: Annotated[int, Field(ge=1)]
    tipo_documento_nome: str | None = None


class SearchResult(BaseModel):
    contracts: list[PublicContract]
    total: int
    pages: int
    hidden_individuals: int


_PAGE = TypeAdapter(_Page)
_CONTRACT = TypeAdapter(PublicContract)
_DOCUMENTS = TypeAdapter(list[PublicDocument])
_EMPTY_PAGE: dict[str, Any] = {"data": [], "totalRegistros": 0, "totalPaginas": 0}


def search(http: PublicHttp, first: date, last: date, page: int = 1) -> Fetched[SearchResult]:
    """Contracts by publication date. Contracts with natural persons are counted, not shown."""
    if not 0 <= (last - first).days < MAX_DAYS or page < 1:
        raise source_error(
            ErrorCategory.VALIDATION,
            "invalid_period",
            f"Informe datas em ordem, com no máximo {MAX_DAYS} dias.",
        )
    params = {
        "dataInicial": first.strftime("%Y%m%d"),
        "dataFinal": last.strftime("%Y%m%d"),
        "pagina": page,
        "tamanhoPagina": PAGE_SIZE,
    }
    fetched = http.get_json(SOURCE, SEARCH_URL, params, _PAGE, empty=_EMPTY_PAGE)
    companies = [c for c in fetched.value.data if c.tipo_pessoa == "PJ"]
    result = SearchResult(
        contracts=companies,
        total=fetched.value.total_registros,
        pages=fetched.value.total_paginas,
        hidden_individuals=len(fetched.value.data) - len(companies),
    )
    return Fetched(result, fetched.provenance)


def _record_url(control: str) -> str:
    match = _CONTROL.fullmatch(control)
    if match is None:
        raise source_error(
            ErrorCategory.VALIDATION,
            "invalid_control",
            "Número de controle inválido. Formato: 14 dígitos-2-6 dígitos/ano.",
        )
    agency, sequence, year = match.groups()
    return f"{RECORD_URL}/{agency}/contratos/{year}/{int(sequence)}"


def contract(http: PublicHttp, control: str) -> Fetched[PublicContract]:
    fetched = http.get_json(SOURCE, _record_url(control), {}, _CONTRACT)
    if fetched.value.tipo_pessoa != "PJ":
        raise source_error(
            ErrorCategory.BUSINESS,
            "natural_person",
            "O contratado não é uma empresa. O contrato não é importado, para não tratar dados "
            "pessoais sem necessidade.",
        )
    return fetched


def documents(http: PublicHttp, control: str) -> Fetched[list[PublicDocument]]:
    url = f"{_record_url(control)}/arquivos"
    return http.get_json(SOURCE, url, {}, _DOCUMENTS, empty=[])


def document_url(control: str, sequence: int) -> str:
    """Built from validated numbers. The `url` field in the response is never followed."""
    return f"{_record_url(control)}/arquivos/{int(sequence)}"


def download(http: PublicHttp, control: str, sequence: int) -> bytes:
    return http.get_bytes(SOURCE, document_url(control, sequence), MAX_DOCUMENT_BYTES)


def import_contract(http: PublicHttp, control: str) -> Fetched[Document]:
    """The published PDF as a reviewable document, with tax ids and e-mails masked."""
    record = contract(http, control)
    available = documents(http, control).value
    if not available:
        raise DocumentError("O PNCP não lista nenhum documento para este contrato.")
    chosen = next((d for d in available if d.tipo_documento_nome == "Contrato"), available[0])
    data = download(http, control, chosen.sequencial_documento)
    if not data.startswith(b"%PDF-"):
        raise DocumentError("O documento publicado no PNCP não é um PDF.")
    name = f"PNCP {control.replace('/', '-')}.pdf"
    return Fetched(redact(from_bytes(name, data)), record.provenance)
