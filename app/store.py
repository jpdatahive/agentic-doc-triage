"""SQLite persistence layer for audit trail, idempotency, HITL queue, and metrics."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.normalizer import normalize_cnpj
from app.schemas import MetricsSummary, RoutingDecision, TriageResult


class TriageStore:
    """SQLite-backed store focused strictly on persistence and queries."""

    def __init__(self, db_path: Path | str = "triage.db") -> None:
        self.db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS triage_records (
                    doc_id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    file_hash TEXT NOT NULL,
                    vendor_cnpj TEXT,
                    invoice_number TEXT,
                    decision TEXT NOT NULL,
                    human_status TEXT NOT NULL,
                    human_reviewer TEXT,
                    human_notes TEXT,
                    total_latency_ms REAL NOT NULL,
                    estimated_cost_usd REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_triage_vendor_invoice
                ON triage_records (vendor_cnpj, invoice_number)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_triage_file_hash
                ON triage_records (file_hash)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_triage_human_status_created
                ON triage_records (human_status, created_at)
                """
            )

    def save(self, result: TriageResult) -> None:
        """Insert or replace a ``TriageResult`` record."""
        vendor_cnpj = (
            normalize_cnpj(result.extracted.vendor_cnpj)
            if result.extracted.vendor_cnpj
            else None
        )
        invoice_number = (
            result.extracted.invoice_number.strip()
            if result.extracted.invoice_number
            else None
        )
        payload_json = result.model_dump_json()

        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO triage_records (
                    doc_id,
                    filename,
                    file_hash,
                    vendor_cnpj,
                    invoice_number,
                    decision,
                    human_status,
                    human_reviewer,
                    human_notes,
                    total_latency_ms,
                    estimated_cost_usd,
                    created_at,
                    payload_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.doc_id,
                    result.filename,
                    result.file_hash,
                    vendor_cnpj,
                    invoice_number,
                    result.decision.value,
                    result.human_status,
                    result.human_reviewer,
                    result.human_notes,
                    result.total_latency_ms,
                    result.estimated_cost_usd,
                    result.created_at,
                    payload_json,
                ),
            )

    def get(self, doc_id: str) -> TriageResult | None:
        """Fetch a single ``TriageResult`` by ``doc_id``."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM triage_records WHERE doc_id = ?",
                (doc_id,),
            ).fetchone()
        if row is None:
            return None
        return TriageResult.model_validate_json(row["payload_json"])

    def list_all(self) -> list[TriageResult]:
        """List all persisted records from newest to oldest."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT payload_json
                FROM triage_records
                ORDER BY created_at DESC, rowid DESC
                """
            ).fetchall()
        return [TriageResult.model_validate_json(r["payload_json"]) for r in rows]

    def list_review_queue(self) -> list[TriageResult]:
        """List pending HITL records in FIFO order (oldest first)."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT payload_json
                FROM triage_records
                WHERE human_status = 'pending'
                ORDER BY created_at ASC, rowid ASC
                """
            ).fetchall()
        return [TriageResult.model_validate_json(r["payload_json"]) for r in rows]

    def find_duplicate(
        self,
        vendor_cnpj: str | None,
        invoice_number: str | None,
        file_hash: str | None,
        exclude_doc_id: str | None = None,
    ) -> str | None:
        """Find the earliest non-rejected record matching file_hash or (vendor_cnpj, invoice_number)."""
        norm_cnpj = normalize_cnpj(vendor_cnpj) if vendor_cnpj else ""
        norm_inv = invoice_number.strip() if invoice_number else ""
        norm_hash = (file_hash or "").strip()

        conditions: list[str] = []
        params: list[str] = []

        if norm_hash:
            conditions.append("file_hash = ?")
            params.append(norm_hash)
        if norm_cnpj and norm_inv:
            conditions.append("(vendor_cnpj = ? AND invoice_number = ?)")
            params.extend([norm_cnpj, norm_inv])

        if not conditions:
            return None

        where_clauses = [f"({' OR '.join(conditions)})", "decision != 'rejected'"]
        if exclude_doc_id:
            where_clauses.append("doc_id != ?")
            params.append(exclude_doc_id)

        sql = (
            "SELECT doc_id FROM triage_records "
            f"WHERE {' AND '.join(where_clauses)} "
            "ORDER BY created_at ASC, rowid ASC "
            "LIMIT 1"
        )
        with self._connect() as conn:
            row = conn.execute(sql, params).fetchone()
        return str(row["doc_id"]) if row is not None else None

    def update_record(self, result: TriageResult) -> TriageResult:
        """Update an existing persisted record (raises ``KeyError`` if not found)."""
        existing = self.get(result.doc_id)
        if existing is None:
            raise KeyError(f"Record '{result.doc_id}' not found.")
        self.save(result)
        return result

    def metrics(self) -> MetricsSummary:
        """Compute operational, routing, latency, and cost metrics across all records."""
        records = self.list_all()
        total = len(records)
        if total == 0:
            return MetricsSummary()

        auto_approved = sum(
            1 for r in records if r.decision == RoutingDecision.AUTO_APPROVED
        )
        needs_human = sum(
            1 for r in records if r.decision == RoutingDecision.NEEDS_HUMAN_REVIEW
        )
        rejected = sum(1 for r in records if r.decision == RoutingDecision.REJECTED)
        duplicates_blocked = sum(
            1
            for r in records
            if r.duplicate_of_doc_id is not None
            or any(i.code == "DUPLICATE_DOCUMENT" for i in r.issues)
        )
        human_approved = sum(1 for r in records if r.human_status == "approved")
        pending_review = sum(1 for r in records if r.human_status == "pending")
        avg_latency = round(sum(r.total_latency_ms for r in records) / total, 2)
        total_cost = round(sum(r.estimated_cost_usd for r in records), 6)
        auto_rate = round(auto_approved / total, 4)

        return MetricsSummary(
            total_processed=total,
            auto_approved=auto_approved,
            needs_human_review=needs_human,
            rejected=rejected,
            duplicates_blocked=duplicates_blocked,
            human_approved=human_approved,
            pending_review=pending_review,
            auto_approve_rate=auto_rate,
            avg_latency_ms=avg_latency,
            total_cost_usd=total_cost,
        )
