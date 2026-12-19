"""SQLite persistence layer for audit trail, idempotency, HITL queue, and metrics."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.normalizer import normalize_cnpj
from app.schemas import ERPBatch, MetricsSummary, RoutingDecision, TriageResult, utc_now_iso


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
                    erp_batch_id TEXT,
                    total_latency_ms REAL NOT NULL,
                    estimated_cost_usd REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            # Safe migration for existing SQLite databases created before Marco 5.5
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(triage_records)").fetchall()
            }
            if "erp_batch_id" not in existing_cols:
                conn.execute("ALTER TABLE triage_records ADD COLUMN erp_batch_id TEXT")

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS erp_batches (
                    batch_id TEXT PRIMARY KEY,
                    dispatched_by TEXT NOT NULL,
                    dispatched_at TEXT NOT NULL,
                    notes TEXT NOT NULL,
                    doc_count INTEGER NOT NULL,
                    total_amount_brl REAL NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_triage_erp_batch
                ON triage_records (erp_batch_id)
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
                    erp_batch_id,
                    total_latency_ms,
                    estimated_cost_usd,
                    created_at,
                    payload_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    result.erp_batch_id,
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

    def list_ready_for_erp(self) -> list[TriageResult]:
        """List approved records that have not yet been dispatched to an ERP batch."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT payload_json
                FROM triage_records
                WHERE (decision = 'auto_approved' OR human_status = 'approved')
                  AND erp_batch_id IS NULL
                ORDER BY created_at ASC, rowid ASC
                """
            ).fetchall()
        return [TriageResult.model_validate_json(r["payload_json"]) for r in rows]

    def list_exported(self) -> list[TriageResult]:
        """List records already dispatched in a closed ERP batch (newest first)."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT payload_json
                FROM triage_records
                WHERE erp_batch_id IS NOT NULL
                ORDER BY created_at DESC, rowid DESC
                """
            ).fetchall()
        return [TriageResult.model_validate_json(r["payload_json"]) for r in rows]

    def list_rejected(self) -> list[TriageResult]:
        """List rejected records (newest first)."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT payload_json
                FROM triage_records
                WHERE decision = 'rejected'
                ORDER BY created_at DESC, rowid DESC
                """
            ).fetchall()
        return [TriageResult.model_validate_json(r["payload_json"]) for r in rows]

    def dispatch_erp_batch(self, dispatched_by: str, notes: str = "") -> ERPBatch:
        """Close all ready-for-ERP records into an immutable dispatched batch."""
        clean_actor = dispatched_by.strip()
        if len(clean_actor) < 2:
            raise ValueError("dispatched_by must have at least 2 characters.")

        ready = self.list_ready_for_erp()
        if not ready:
            raise ValueError("No approved documents ready for ERP dispatch.")

        dispatched_at = utc_now_iso()
        date_prefix = f"BATCH-{datetime.now(timezone.utc).strftime('%Y%m%d')}-"

        with self._connect() as conn:
            count_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM erp_batches WHERE batch_id LIKE ?",
                (f"{date_prefix}%",),
            ).fetchone()
            seq = int(count_row["cnt"]) + 1 if count_row else 1
            batch_id = f"{date_prefix}{seq:03d}"

            total_amount = round(
                sum(r.extracted.total_amount or 0.0 for r in ready),
                2,
            )
            batch = ERPBatch(
                batch_id=batch_id,
                dispatched_by=clean_actor,
                dispatched_at=dispatched_at,
                notes=notes.strip(),
                doc_ids=[r.doc_id for r in ready],
                doc_count=len(ready),
                total_amount_brl=total_amount,
                status="dispatched",
            )

            conn.execute(
                """
                INSERT INTO erp_batches (
                    batch_id,
                    dispatched_by,
                    dispatched_at,
                    notes,
                    doc_count,
                    total_amount_brl,
                    status,
                    payload_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch.batch_id,
                    batch.dispatched_by,
                    batch.dispatched_at,
                    batch.notes,
                    batch.doc_count,
                    batch.total_amount_brl,
                    batch.status,
                    batch.model_dump_json(),
                ),
            )

            for rec in ready:
                updated = rec.model_copy(
                    update={"erp_batch_id": batch_id, "exported_at": dispatched_at}
                )
                conn.execute(
                    """
                    UPDATE triage_records
                    SET erp_batch_id = ?, payload_json = ?
                    WHERE doc_id = ?
                    """,
                    (batch_id, updated.model_dump_json(), rec.doc_id),
                )

        return batch

    def list_batches(self) -> list[ERPBatch]:
        """List all dispatched ERP batches from newest to oldest."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT payload_json
                FROM erp_batches
                ORDER BY dispatched_at DESC, rowid DESC
                """
            ).fetchall()
        return [ERPBatch.model_validate_json(r["payload_json"]) for r in rows]

    def get_batch(self, batch_id: str) -> ERPBatch | None:
        """Fetch metadata for a single dispatched ERP batch."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM erp_batches WHERE batch_id = ?",
                (batch_id,),
            ).fetchone()
        if row is None:
            return None
        return ERPBatch.model_validate_json(row["payload_json"])

    def get_batch_records(self, batch_id: str) -> list[TriageResult]:
        """Fetch all records belonging to a specific dispatched ERP batch."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT payload_json
                FROM triage_records
                WHERE erp_batch_id = ?
                ORDER BY created_at ASC, rowid ASC
                """,
                (batch_id,),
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
