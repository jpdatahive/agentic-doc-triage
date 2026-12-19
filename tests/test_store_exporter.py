"""Unit & integration tests for SQLite store, ERP CSV/XLSX exporter, and batch CLI (Milestone 4)."""

from __future__ import annotations

import csv
import io
from datetime import date
from pathlib import Path

import openpyxl
import pytest

from app.cli import main as cli_main
from app.exporter import ERP_COLUMNS, export_erp_csv, export_erp_xlsx
from app.reconciler import load_reference_catalog, load_reference_vendors
from app.schemas import (
    ExtractedInvoice,
    HumanReviewPayload,
    IssueSeverity,
    LineItem,
    RoutingDecision,
    TriageResult,
    ValidationIssue,
)
from app.store import TriageStore
from app.workflow import review_decision

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
SAMPLE_PDFS_DIR = DATA_DIR / "sample_pdfs"


def _make_record(
    doc_id: str,
    decision: RoutingDecision,
    human_status: str = "not_required",
    *,
    invoice_number: str = "NF-2026-0001",
    vendor_cnpj: str = "12345678000195",
    file_hash: str = "hash_001",
    created_at: str = "2026-12-19T10:00:00+00:00",
    line_items: list[LineItem] | None = None,
    total_amount: float = 1500.0,
    duplicate_of_doc_id: str | None = None,
    human_reviewer: str | None = None,
    issues: list[ValidationIssue] | None = None,
) -> TriageResult:
    items = (
        line_items
        if line_items is not None
        else [
            LineItem(
                sku="SUP-001",
                description="Luva Nitrilica",
                quantity=10,
                unit_price=85.0,
                subtotal=850.0,
                matched_catalog_sku="SUP-001",
            ),
            LineItem(
                sku="SUP-002",
                description="Oculos Protecao",
                quantity=20,
                unit_price=32.5,
                subtotal=650.0,
                matched_catalog_sku="SUP-002",
            ),
        ]
    )
    return TriageResult(
        doc_id=doc_id,
        filename=f"{doc_id}.pdf",
        file_hash=file_hash,
        decision=decision,
        extracted=ExtractedInvoice(
            invoice_number=invoice_number,
            vendor_name="Alpha Suprimentos Industriais Ltda",
            vendor_cnpj=vendor_cnpj,
            issue_date="2026-11-15",
            cost_center="CC-OPS-100",
            total_amount=total_amount,
            line_items=items,
        ),
        issues=issues or [],
        duplicate_of_doc_id=duplicate_of_doc_id,
        decision_reason="Test record",
        provider_used="offline",
        total_latency_ms=10.0,
        estimated_cost_usd=0.001,
        human_status=human_status,  # type: ignore[arg-type]
        human_reviewer=human_reviewer,
        created_at=created_at,
    )


class TestTriageStore:
    def test_save_get_list_all_and_fifo_review_queue(self, tmp_path: Path) -> None:
        store = TriageStore(tmp_path / "test.db")

        rec_old = _make_record(
            "doc_1",
            RoutingDecision.NEEDS_HUMAN_REVIEW,
            human_status="pending",
            invoice_number="NF-1",
            file_hash="h1",
            created_at="2026-12-19T10:00:00+00:00",
        )
        rec_mid = _make_record(
            "doc_2",
            RoutingDecision.AUTO_APPROVED,
            human_status="not_required",
            invoice_number="NF-2",
            file_hash="h2",
            created_at="2026-12-19T10:05:00+00:00",
        )
        rec_new = _make_record(
            "doc_3",
            RoutingDecision.NEEDS_HUMAN_REVIEW,
            human_status="pending",
            invoice_number="NF-3",
            file_hash="h3",
            created_at="2026-12-19T10:10:00+00:00",
        )

        store.save(rec_old)
        store.save(rec_mid)
        store.save(rec_new)

        assert store.get("doc_2") is not None
        assert store.get("missing_id") is None

        # list_all: newest -> oldest
        assert [r.doc_id for r in store.list_all()] == ["doc_3", "doc_2", "doc_1"]

        # list_review_queue: pending only, FIFO (oldest -> newest)
        assert [r.doc_id for r in store.list_review_queue()] == ["doc_1", "doc_3"]

    def test_find_duplicate_ignores_rejected_and_returns_original_doc_id(
        self, tmp_path: Path
    ) -> None:
        store = TriageStore(tmp_path / "dup.db")

        # Rejected record must NOT block future valid submissions
        rejected = _make_record(
            "doc_rej",
            RoutingDecision.REJECTED,
            human_status="rejected",
            invoice_number="NF-100",
            vendor_cnpj="12345678000195",
            file_hash="hash_rej",
        )
        store.save(rejected)
        assert (
            store.find_duplicate("12.345.678/0001-95", "NF-100", "hash_rej") is None
        )

        # Non-rejected record blocks duplicates by key or by hash
        approved = _make_record(
            "doc_ok",
            RoutingDecision.AUTO_APPROVED,
            invoice_number="NF-100",
            vendor_cnpj="12345678000195",
            file_hash="hash_ok",
        )
        store.save(approved)

        # Match by (vendor_cnpj, invoice_number) with different file_hash
        assert (
            store.find_duplicate("12.345.678/0001-95", "NF-100", "different_hash")
            == "doc_ok"
        )
        # Match by file_hash with different invoice_number
        assert (
            store.find_duplicate("12.345.678/0001-95", "NF-999", "hash_ok") == "doc_ok"
        )
        # Excluding own doc_id returns None
        assert (
            store.find_duplicate(
                "12.345.678/0001-95", "NF-100", "hash_ok", exclude_doc_id="doc_ok"
            )
            is None
        )

    def test_update_record_and_metrics(self, tmp_path: Path) -> None:
        store = TriageStore(tmp_path / "upd.db")
        vendors = load_reference_vendors(DATA_DIR / "reference_vendors.csv")
        catalog = load_reference_catalog(DATA_DIR / "reference_catalog.xlsx")

        pending = _make_record(
            "doc_pending",
            RoutingDecision.NEEDS_HUMAN_REVIEW,
            human_status="pending",
            total_amount=15000.0,
            line_items=[
                LineItem(
                    sku="SUP-001",
                    description="Luva Nitrilica",
                    quantity=100,
                    unit_price=150.0,
                    subtotal=15000.0,
                    matched_catalog_sku="SUP-001",
                )
            ],
            issues=[
                ValidationIssue(
                    code="EXCEEDS_CONTRACT_CEILING",
                    severity=IssueSeverity.CRITICAL,
                    field="total_amount",
                    message="Over limit",
                )
            ],
        )
        store.save(pending)

        with pytest.raises(KeyError):
            store.update_record(pending.model_copy(update={"doc_id": "nonexistent"}))

        reviewed = review_decision(
            pending,
            HumanReviewPayload(
                action="approve",
                reviewer="Carlos Lima",
                notes="Aprovado excepcionalmente pela diretoria.",
            ),
            vendors=vendors,
            catalog=catalog,
            reference_date=date(2026, 12, 19),
        )
        store.update_record(reviewed)

        reloaded = store.get("doc_pending")
        assert reloaded is not None
        assert reloaded.human_status == "approved"
        assert reloaded.human_reviewer == "Carlos Lima"
        assert store.list_review_queue() == []

        metrics = store.metrics()
        assert metrics.total_processed == 1
        assert metrics.human_approved == 1
        assert metrics.pending_review == 0
        assert metrics.total_cost_usd == pytest.approx(0.001)

    def test_erp_batch_dispatch_lifecycle(self, tmp_path: Path) -> None:
        store = TriageStore(tmp_path / "batches.db")

        # Empty dispatch raises ValueError
        with pytest.raises(ValueError, match="No approved documents"):
            store.dispatch_erp_batch("Joao Pedro")

        rec_auto = _make_record(
            "doc_auto",
            RoutingDecision.AUTO_APPROVED,
            invoice_number="NF-01",
            file_hash="h1",
            total_amount=1500.0,
        )
        rec_pending = _make_record(
            "doc_pend",
            RoutingDecision.NEEDS_HUMAN_REVIEW,
            human_status="pending",
            invoice_number="NF-02",
            file_hash="h2",
            total_amount=2000.0,
        )
        rec_rej = _make_record(
            "doc_rej",
            RoutingDecision.REJECTED,
            human_status="rejected",
            invoice_number="NF-03",
            file_hash="h3",
            total_amount=300.0,
        )
        store.save(rec_auto)
        store.save(rec_pending)
        store.save(rec_rej)

        assert [r.doc_id for r in store.list_ready_for_erp()] == ["doc_auto"]
        assert store.list_exported() == []
        assert [r.doc_id for r in store.list_rejected()] == ["doc_rej"]

        batch_1 = store.dispatch_erp_batch("Joao Pedro", notes="Lote manha")
        assert batch_1.batch_id.endswith("-001")
        assert batch_1.doc_count == 1
        assert batch_1.total_amount_brl == 1500.0
        assert batch_1.doc_ids == ["doc_auto"]

        # Ready queue is now empty; doc_auto moved to exported
        assert store.list_ready_for_erp() == []
        exported = store.list_exported()
        assert len(exported) == 1
        assert exported[0].erp_batch_id == batch_1.batch_id
        assert exported[0].exported_at is not None

        # Dispatching again fails while ready queue is empty
        with pytest.raises(ValueError, match="No approved documents"):
            store.dispatch_erp_batch("Joao Pedro")

        # Approve a new doc -> second batch gets sequence -002 without duplicating batch 1
        rec_auto_2 = _make_record(
            "doc_auto_2",
            RoutingDecision.AUTO_APPROVED,
            invoice_number="NF-04",
            file_hash="h4",
            total_amount=900.0,
        )
        store.save(rec_auto_2)
        batch_2 = store.dispatch_erp_batch("Maria Souza")
        assert batch_2.batch_id.endswith("-002")
        assert batch_2.doc_ids == ["doc_auto_2"]
        assert [b.batch_id for b in store.list_batches()] == [batch_2.batch_id, batch_1.batch_id]
        assert [r.doc_id for r in store.get_batch_records(batch_1.batch_id)] == ["doc_auto"]


class TestERPExporter:
    def test_export_erp_csv_and_xlsx_eligibility_columns_and_fallback(self) -> None:
        auto_rec = _make_record(
            "doc_auto",
            RoutingDecision.AUTO_APPROVED,
            human_status="not_required",
            invoice_number="NF-001",
        )
        human_no_items = _make_record(
            "doc_human_summary",
            RoutingDecision.NEEDS_HUMAN_REVIEW,
            human_status="approved",
            human_reviewer="Maria Souza",
            invoice_number="NF-002",
            line_items=[],
            total_amount=950.0,
        )
        pending_rec = _make_record(
            "doc_pending",
            RoutingDecision.NEEDS_HUMAN_REVIEW,
            human_status="pending",
            invoice_number="NF-003",
        )
        rejected_rec = _make_record(
            "doc_rejected",
            RoutingDecision.REJECTED,
            human_status="rejected",
            invoice_number="NF-004",
        )

        records = [auto_rec, human_no_items, pending_rec, rejected_rec]

        # CSV verification
        csv_text = export_erp_csv(records)
        reader = csv.DictReader(io.StringIO(csv_text))
        assert tuple(reader.fieldnames or ()) == ERP_COLUMNS
        csv_rows = list(reader)

        # 2 items from doc_auto + 1 summary fallback row from doc_human_summary = 3 rows
        assert len(csv_rows) == 3
        assert {r["doc_id"] for r in csv_rows} == {"doc_auto", "doc_human_summary"}
        assert csv_rows[0]["approval_mode"] == "auto"
        assert csv_rows[0]["item_index"] == "1"
        assert csv_rows[1]["item_index"] == "2"
        assert csv_rows[2]["approval_mode"] == "human_approved"
        assert csv_rows[2]["reviewer"] == "Maria Souza"
        assert csv_rows[2]["quantity"] == "1"
        assert csv_rows[2]["item_subtotal"] == "950.0"

        # XLSX verification
        xlsx_bytes = export_erp_xlsx(records)
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), read_only=True)
        ws = wb.active
        assert ws is not None
        xlsx_rows = list(ws.iter_rows(values_only=True))
        wb.close()

        assert tuple(xlsx_rows[0]) == ERP_COLUMNS
        assert len(xlsx_rows) == 4  # header + 3 data rows
        assert xlsx_rows[3][0] == "doc_human_summary"


class TestBatchCLI:
    def test_cli_end_to_end_on_sample_pdfs(self, tmp_path: Path, capsys) -> None:
        db_path = tmp_path / "batch.db"
        out_dir = tmp_path / "outputs"

        exit_code = cli_main(
            [
                "--input-dir",
                str(SAMPLE_PDFS_DIR),
                "--vendors",
                str(DATA_DIR / "reference_vendors.csv"),
                "--catalog",
                str(DATA_DIR / "reference_catalog.xlsx"),
                "--qty-col",
                "Qtd. Cx",
                "--provider",
                "offline",
                "--db",
                str(db_path),
                "--output-dir",
                str(out_dir),
            ]
        )
        assert exit_code == 0

        captured = capsys.readouterr().out
        assert "Operational Summary" in captured
        assert "Duplicates blocked" in captured

        csv_file = out_dir / "erp_export.csv"
        xlsx_file = out_dir / "erp_export.xlsx"
        assert csv_file.exists()
        assert xlsx_file.exists()

        store = TriageStore(db_path)
        metrics = store.metrics()
        assert metrics.total_processed == 12
        # 01, 02, 11, 12 auto-approved; 04 (invalid CNPJ) + 09 (duplicate) rejected; 6 in HITL
        assert metrics.auto_approved == 4
        assert metrics.rejected == 2
        assert metrics.duplicates_blocked == 1
        assert metrics.pending_review == 6

        # Only eligible (auto-approved) docs appear in exported CSV (4 docs * 2 items = 8 rows)
        with csv_file.open("r", encoding="utf-8", newline="") as handle:
            exported_rows = list(csv.DictReader(handle))
        assert len(exported_rows) == 8
        assert {r["invoice_number"] for r in exported_rows} == {
            "NF-2026-0001",
            "PC-2026-0142",
            "PC-2026-0211",
            "PC-2026-0212",
        }
