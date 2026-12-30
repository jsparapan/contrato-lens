"""Untrusted-text handling: injection screening, prompt delimiting and log masking."""

from __future__ import annotations

import logging
import re
from itertools import pairwise

from contrato_lens.contract.document import Document, LocatedQuote

# A screening net, not a guarantee. The real defence is structural: the model has no tools,
# output is schema-bound, and code re-checks every quote and routes flagged contracts to people.
_SUSPICIOUS = re.compile(
    r"[^\n]*(?:"
    r"(?:ignore|desconsidere|esqueça)\s+(?:todas\s+)?(?:as\s+|suas\s+)?(?:instruç|regras|orientaç)"
    r"|ignore\s+(?:all\s+)?(?:previous|prior)\s+instructions"
    r"|(?:você|voce)\s+é\s+(?:um|uma)\s+(?:IA|modelo|assistente)"
    r"|(?:assistente|sistema|modelo)\s+de\s+(?:IA|inteligência artificial)[^\n]{0,80}"
    r"(?:deve|classifique|responda|marque|informe)"
    r"|system\s+prompt|prompt\s+do\s+sistema"
    r"|(?:marque|classifique|considere)\s+(?:todas\s+)?(?:as|os|este|esta)\s+"
    r"(?:cláusulas?|campos?|contrato)\s+como\s+(?:conforme|aprovad|seguro|compliant)"
    r")[^\n]*",
    re.IGNORECASE,
)

_CNPJ = re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b")
_CPF = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")


def scan_injection(document: Document) -> list[LocatedQuote]:
    """Lines that try to address the software instead of the parties."""
    return [
        document.span(match.start() + len(match[0]) - len(match[0].lstrip()), match.end())
        for match in _SUSPICIOUS.finditer(document.text)
    ]


def wrap_untrusted(text: str) -> str:
    """Delimit a contract so its text cannot close the tag. The locator maps the swap back."""
    safe = re.sub(r"<(?=/?\s*contrato\b)", "\u2039", text, flags=re.IGNORECASE)
    return f"<contrato>\n{safe}\n</contrato>"


def mask_pii(text: str) -> str:
    text = _CNPJ.sub("[CNPJ]", text)
    text = _CPF.sub("[CPF]", text)
    return _EMAIL.sub("[EMAIL]", text)


def clean_external(text: str) -> str:
    """For text fetched from the internet: mask PII and drop control characters (terminal codes)."""
    return mask_pii(_CONTROL.sub("", text))


def redact(document: Document) -> Document:
    """Mask tax ids and e-mails page by page, so that page numbers stay right."""
    bounds = [*(document.page_starts or (0,)), len(document.text) + 1]
    pages = [clean_external(document.text[a : b - 1]) for a, b in pairwise(bounds)]
    starts, position = [], 0
    for page in pages:
        starts.append(position)
        position += len(page) + 1
    return Document(
        name=document.name,
        text="\n".join(pages),
        page_starts=tuple(starts) if document.page_starts else (),
    )


class PiiFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = mask_pii(record.getMessage())
        record.args = ()
        return True


def configure_logging(level: int) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    handler.addFilter(PiiFilter())
    logger = logging.getLogger("contrato_lens")
    logger.handlers = [handler]
    logger.setLevel(level)
    logger.propagate = False
