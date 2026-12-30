"""SQLite persistence: contracts, reports and an append-only log of human decisions."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from contrato_lens.analysis.decisions import Decision, apply_decision
from contrato_lens.analysis.playbook import Playbook
from contrato_lens.analysis.report import FieldResult, Report
from contrato_lens.contract.document import Document

_SCHEMA = """
CREATE TABLE IF NOT EXISTS contracts (
    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, name TEXT NOT NULL, text TEXT NOT NULL,
    page_starts TEXT NOT NULL, report TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY, contract_id TEXT NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    decided_at TEXT NOT NULL, target TEXT NOT NULL, action TEXT NOT NULL, reviewer TEXT NOT NULL,
    note TEXT NOT NULL, confidence REAL, audit_sample INTEGER NOT NULL, before TEXT NOT NULL,
    after TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path) -> None:
        self._path = path
        with self._connect() as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self._path, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            yield db
        finally:
            db.close()

    def add(self, document: Document, report: Report) -> str:
        contract_id = uuid.uuid4().hex
        with self._connect() as db:
            db.execute(
                "INSERT INTO contracts VALUES (?, ?, ?, ?, ?, ?)",
                (
                    contract_id,
                    _now(),
                    document.name,
                    document.text,
                    json.dumps(document.page_starts),
                    report.model_dump_json(),
                ),
            )
        return contract_id

    def list(self) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT id, created_at, name, report FROM contracts ORDER BY created_at DESC, rowid DESC"
            ).fetchall()
        items = []
        for row in rows:
            report = Report.model_validate_json(row["report"])
            items.append(
                {
                    "id": row["id"],
                    "created_at": row["created_at"],
                    "name": row["name"],
                    "findings": len(report.findings),
                    "pending": report.pending_targets(),
                }
            )
        return items

    def get(self, contract_id: str) -> tuple[Document, Report] | None:
        with self._connect() as db:
            return self._load(db, contract_id)

    @staticmethod
    def _load(db: sqlite3.Connection, contract_id: str) -> tuple[Document, Report] | None:
        row = db.execute("SELECT * FROM contracts WHERE id = ?", (contract_id,)).fetchone()
        if row is None:
            return None
        document = Document(row["name"], row["text"], tuple(json.loads(row["page_starts"])))
        return document, Report.model_validate_json(row["report"])

    def delete(self, contract_id: str) -> bool:
        with self._connect() as db:
            return db.execute("DELETE FROM contracts WHERE id = ?", (contract_id,)).rowcount > 0

    def decide(self, contract_id: str, decision: Decision, playbook: Playbook) -> Report | None:
        """Apply and log a decision. The write lock makes read-check-write atomic."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                loaded = self._load(db, contract_id)
                if loaded is None:
                    db.execute("ROLLBACK")
                    return None
                document, report = loaded
                item = report.reviewables().get(decision.target)
                before = item.model_dump_json() if item else ""
                apply_decision(report, decision, document, playbook)
                after = report.reviewables()[decision.target]
                db.execute(
                    "UPDATE contracts SET report = ? WHERE id = ?",
                    (report.model_dump_json(), contract_id),
                )
                db.execute(
                    "INSERT INTO decisions (contract_id, decided_at, target, action, reviewer, "
                    "note, confidence, audit_sample, before, after) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        contract_id,
                        _now(),
                        decision.target,
                        decision.action,
                        decision.reviewer,
                        decision.note,
                        after.confidence if isinstance(after, FieldResult) else None,
                        any(r.startswith("Amostra de auditoria") for r in after.review_reasons),
                        before,
                        after.model_dump_json(),
                    ),
                )
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
        return report

    def calibration(self) -> list[dict[str, Any]]:
        """Agreement between model and people per field and confidence band.

        Queued items are the hard ones, so `audit_sample` rows are reported apart: only they
        estimate the error rate of what is being auto-accepted.
        """
        with self._connect() as db:
            rows = db.execute(
                "SELECT target, audit_sample, "
                "CASE WHEN confidence >= 0.9 THEN '0.90-1.00' WHEN confidence >= 0.75 "
                "THEN '0.75-0.89' ELSE '0.00-0.74' END AS band, "
                "COUNT(*) AS decided, SUM(action = 'approve') AS approved "
                "FROM decisions WHERE target LIKE 'field:%' "
                "GROUP BY target, audit_sample, band ORDER BY target, audit_sample, band"
            ).fetchall()
        return [
            {
                "field": row["target"].removeprefix("field:"),
                "audit_sample": bool(row["audit_sample"]),
                "confidence_band": row["band"],
                "decided": row["decided"],
                "approved_unchanged": row["approved"],
            }
            for row in rows
        ]
