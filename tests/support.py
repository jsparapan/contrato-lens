"""Helpers shared by tests: recorded public data, a scripted server and a minimal PDF."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2

from contrato_lens.sources.http import PublicHttp

RECORDED = Path(__file__).parent / "recorded"
CONTROL = "99999999000199-2-000001/2025"


def recorded(name: str) -> Any:
    return json.loads((RECORDED / name).read_text(encoding="utf-8"))["body"]


class Server:
    """Replays answers in order; the last one repeats. Records requests and waits."""

    def __init__(self, *answers: Any, cache: Path | None = None) -> None:
        self.answers = list(answers)
        self.requests: list[httpx2.Request] = []
        self.waits: list[float] = []
        self.time = datetime(2026, 12, 30, tzinfo=UTC)
        self.http = PublicHttp(
            cache,
            transport=httpx2.MockTransport(self._answer),
            sleep=self.waits.append,
            now=lambda: self.time,
        )

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        if not isinstance(answer, httpx2.Response):
            answer = httpx2.Response(200, json=answer)
        # A preloaded body cannot be streamed, and the client only streams.
        body = b"" if "content-encoding" in answer.headers else answer.content
        stream = httpx2.ByteStream(body)
        return httpx2.Response(answer.status_code, headers=answer.headers, stream=stream)


def pncp_server(pdf: bytes, **contract: Any) -> Server:
    record = {**recorded("pncp_contract.json"), **contract}
    return Server(record, recorded("pncp_documents.json"), httpx2.Response(200, content=pdf))


def make_pdf(*pages: str) -> bytes:
    """A minimal valid PDF with one line of text per page."""
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET"
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents {5 + 2 * i} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>"
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out
