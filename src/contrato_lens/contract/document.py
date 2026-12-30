"""Contract text with exact locations, and the quote locator that underpins provenance."""

from __future__ import annotations

import bisect
import hashlib
import io
import re
import time
import unicodedata
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import PurePath

from pydantic import BaseModel
from pypdf import PdfReader

MAX_CHARS = 400_000
MAX_PDF_PAGES = 200
MAX_PDF_SECONDS = 60.0
MIN_QUOTE_CHARS = 12

# One-to-one replacements only, so that offsets survive normalisation.
_EQUIVALENT = str.maketrans(
    {
        "\u201c": '"',
        "\u201d": '"',
        "\u2018": "'",
        "\u2019": "'",
        "\u2013": "-",
        "\u2014": "-",
        "\u2039": "<",
    }
)
_HEADING = re.compile(
    r"^[#*\s]*(CL[ÁA]USULA\s+[^\n]{1,100}"
    # A number alone when the rest of the line is a sentence, not a title.
    r"|\d{1,2}(?:(?:\.\d{1,2})+|[.)])(?=\s)(?:[ \t]+[^\n]{1,60}$)?)",
    re.IGNORECASE | re.MULTILINE,
)


class DocumentError(ValueError):
    """The file cannot be turned into reviewable text. The message is safe for users."""


class LocatedQuote(BaseModel):
    text: str
    start: int
    end: int
    line: int
    page: int | None
    clause: str | None
    occurrences: int


def _normalise(text: str) -> tuple[str, list[int]]:
    """Collapse whitespace and typographic variants; map each kept char to its offset."""
    chars: list[str] = []
    offsets: list[int] = []
    for offset, char in enumerate(text.translate(_EQUIVALENT)):
        if char.isspace():
            if chars and chars[-1] == " ":
                continue
            char = " "
        chars.append(char)
        offsets.append(offset)
    return "".join(chars), offsets


@dataclass(frozen=True)
class Document:
    name: str
    text: str
    page_starts: tuple[int, ...] = field(default=())

    @cached_property
    def doc_id(self) -> str:
        """Stable and valid as an item id in batch APIs ([a-zA-Z0-9_-]{1,64})."""
        ascii_name = unicodedata.normalize("NFKD", PurePath(self.name).stem)
        slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_name.encode("ascii", "ignore").decode())
        digest = hashlib.sha256(f"{self.name}\0{self.text}".encode()).hexdigest()[:12]
        return f"{slug.strip('-')[:40] or 'contrato'}-{digest}"

    @cached_property
    def _normalised(self) -> tuple[str, list[int]]:
        return _normalise(self.text)

    @cached_property
    def _line_starts(self) -> list[int]:
        return [0, *(m.end() for m in re.finditer("\n", self.text))]

    @cached_property
    def _headings(self) -> list[tuple[int, str]]:
        return [(m.start(1), m.group(1).strip(" *#")) for m in _HEADING.finditer(self.text)]

    def span(self, start: int, end: int, occurrences: int = 1) -> LocatedQuote:
        heading = bisect.bisect_right(self._headings, start, key=lambda h: h[0]) - 1
        return LocatedQuote(
            text=self.text[start:end],
            start=start,
            end=end,
            line=bisect.bisect_right(self._line_starts, start),
            page=bisect.bisect_right(self.page_starts, start) if self.page_starts else None,
            clause=self._headings[heading][1] if heading >= 0 else None,
            occurrences=occurrences,
        )

    def locate(self, quote: str) -> LocatedQuote | None:
        """Find a quote verbatim, tolerating only whitespace and typographic differences."""
        needle = _normalise(quote)[0].strip()
        if not needle:
            return None
        haystack, offsets = self._normalised
        position = haystack.find(needle)
        if position < 0:
            return None
        end = offsets[position + len(needle) - 1] + 1
        return self.span(offsets[position], end, haystack.count(needle))


def from_text(name: str, text: str) -> Document:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        raise DocumentError("O contrato está vazio.")
    if len(text) > MAX_CHARS:
        raise DocumentError(
            f"O contrato tem {len(text)} caracteres; o limite é {MAX_CHARS}. "
            "O texto não é truncado: divida o documento."
        )
    return Document(name=name, text=text)


def _pdf_pages(data: bytes) -> list[str]:
    """Text per page. The limits apply while reading, not after a hostile file is fully parsed."""
    reader = PdfReader(io.BytesIO(data))
    if len(reader.pages) > MAX_PDF_PAGES:
        raise DocumentError(f"O PDF tem mais de {MAX_PDF_PAGES} páginas.")
    deadline = time.monotonic() + MAX_PDF_SECONDS
    pages: list[str] = []
    size = 0
    for page in reader.pages:
        pages.append(page.extract_text() or "")
        size += len(pages[-1]) + 1
        if size > MAX_CHARS:
            raise DocumentError(f"O PDF tem mais de {MAX_CHARS} caracteres de texto.")
        if time.monotonic() > deadline:
            raise DocumentError("O PDF demorou demais para ser lido.")
    return pages


def _from_pdf(name: str, data: bytes) -> Document:
    try:
        pages = _pdf_pages(data)
    except DocumentError:
        raise
    except Exception as exc:  # Malformed files escape pypdf as almost any exception type.
        raise DocumentError("Não foi possível ler o PDF (corrompido ou protegido).") from exc
    if not any(page.strip() for page in pages):
        raise DocumentError("O PDF não tem camada de texto. Faça OCR antes de enviar.")
    starts: list[int] = []
    position = 0
    for page in pages:
        starts.append(position)
        position += len(page) + 1
    # Not from_text: its newline rewriting would shift the page starts.
    text = "\n".join(page.replace("\r", "\n") for page in pages)
    return Document(name=name, text=text, page_starts=tuple(starts))


def from_bytes(name: str, data: bytes) -> Document:
    suffix = PurePath(name).suffix.lower()
    if suffix == ".pdf":
        return _from_pdf(name, data)
    if suffix not in {".txt", ".md"}:
        raise DocumentError("Formato não aceito. Envie .txt, .md ou .pdf com texto.")
    try:
        return from_text(name, data.decode("utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise DocumentError("O arquivo de texto precisa estar em UTF-8.") from exc
