"""Unit tests for Milestone 1: Pydantic schemas, reference sheets, and PDF fixtures."""

from __future__ import annotations

import csv
from pathlib import Path

import openpyxl
import pdfplumber
import pytest
from pydantic import ValidationError

from app.schemas import (
    DocumentInput,
    ExtractedInvoice,
    HumanReviewPayload,
    IssueSeverity,
    LineItem,
    MappingHints,
    MetricsSummary,
    ReferenceSKU,
    ReferenceVendor,
    RoutingDecision,
    StepTrace,
    TriageResult,
    ValidationIssue,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
SAMPLE_PDFS_DIR = DATA_DIR / "sample_pdfs"


def _is_valid_cnpj_mod11(cnpj: str) -> bool:
    digits = "".join(ch for ch in cnpj if ch.isdigit())
    if len(digits) != 14 or len(set(digits)) == 1:
        return False
    w1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    w2 = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    s1 = sum(int(d) * w for d, w in zip(digits[:12], w1)) % 11
    d1 = 0 if s1 < 2 else 11 - s1
    s2 = sum(int(d) * w for d, w in zip(digits[:13], w2)) % 11
    d2 = 0 if s2 < 2 else 11 - s2
    return digits[12:] == f"{d1}{d2}"


def test_triage_result_roundtrip_serialization() -> None:
    doc = DocumentInput(
        doc_id="doc_001",
        filename="01_nf_limpa_padrao.pdf",
        file_hash="abc123",
        raw_text="NF-2026-0001",
        mapping_hints=MappingHints(qty_column_hint="Qtd. Cx"),
    )
    item = LineItem(
        sku="SUP-001",
        description="Luva Nitrilica",
        quantity=10,
        unit_price=85.0,
        subtotal=850.0,
        matched_catalog_sku="SUP-001",
    )
    extracted = ExtractedInvoice(
        invoice_number="NF-2026-0001",
        vendor_name="Alpha Suprimentos Industriais Ltda",
        vendor_cnpj="12345678000195",
        issue_date="2026-11-15",
        line_items=[item],
        total_amount=850.0,
        cost_center="CC-OPS-100",
    )
    vendor = ReferenceVendor(
        vendor_cnpj="12345678000195",
        vendor_name="Alpha Suprimentos Industriais Ltda",
        status="active",
        auto_approve_limit_brl=10000.0,
        default_cost_center="CC-OPS-100",
    )
    trace = StepTrace(node="ingest", status="ok", latency_ms=12.5, detail="PDF loaded")
    result = TriageResult(
        doc_id=doc.doc_id,
        filename=doc.filename,
        file_hash=doc.file_hash,
        decision=RoutingDecision.AUTO_APPROVED,
        extracted=extracted,
        issues=[],
        retries_used=0,
        reconciled_vendor=vendor,
        decision_reason="All deterministic checks passed.",
        provider_used="offline",
        total_latency_ms=12.5,
        estimated_cost_usd=0.0,
        traces=[trace],
    )

    payload_json = result.model_dump_json()
    restored = TriageResult.model_validate_json(payload_json)
    assert restored.doc_id == "doc_001"
    assert restored.decision == RoutingDecision.AUTO_APPROVED
    assert restored.human_status == "not_required"
    assert restored.traces[0].timestamp.endswith("+00:00")


def test_schema_validation_constraints() -> None:
    with pytest.raises(ValidationError):
        LineItem(description="Zero qty", quantity=0, unit_price=10.0, subtotal=0.0)

    with pytest.raises(ValidationError):
        LineItem(description="Negative price", quantity=1, unit_price=-1.0, subtotal=0.0)

    with pytest.raises(ValidationError):
        HumanReviewPayload(action="approve", reviewer="A")

    issue = ValidationIssue(
        code="TOTAL_MISMATCH",
        severity=IssueSeverity.CRITICAL,
        field="total_amount",
        message="Sum mismatch",
        recoverable=True,
    )
    assert issue.recoverable is True

    metrics = MetricsSummary(total_processed=2, auto_approved=1, auto_approve_rate=0.5)
    assert metrics.auto_approve_rate == 0.5


def test_reference_vendors_csv_fixture() -> None:
    csv_path = DATA_DIR / "reference_vendors.csv"
    assert csv_path.exists()

    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    vendors = [ReferenceVendor.model_validate(row) for row in rows]
    assert len(vendors) == 12
    assert sum(1 for v in vendors if v.status == "active") == 9
    assert sum(1 for v in vendors if v.status == "suspended") == 2
    assert sum(1 for v in vendors if v.status == "inactive") == 1
    assert all(_is_valid_cnpj_mod11(v.vendor_cnpj) for v in vendors)
    assert all(v.default_cost_center for v in vendors)


def test_reference_catalog_xlsx_fixture() -> None:
    xlsx_path = DATA_DIR / "reference_catalog.xlsx"
    assert xlsx_path.exists()

    wb = openpyxl.load_workbook(xlsx_path, read_only=True)
    ws = wb.active
    assert ws is not None
    rows = list(ws.iter_rows(values_only=True))
    wb.close()

    headers = list(rows[0])
    assert headers == ["sku", "description", "unit", "units_per_pack", "category"]
    skus = [
        ReferenceSKU(
            sku=str(r[0]),
            description=str(r[1]),
            unit=str(r[2]),
            units_per_pack=float(r[3]),
            category=str(r[4] or ""),
        )
        for r in rows[1:]
        if r[0] is not None
    ]
    assert len(skus) == 36
    sku_codes = {item.sku for item in skus}
    assert {"SUP-001", "EMB-101", "TI-201", "FAC-301", "COP-401", "ESC-501", "LIM-601"}.issubset(sku_codes)
    assert "SKU-9999" not in sku_codes
    assert all(item.units_per_pack > 0 for item in skus)


def test_sample_pdfs_exist_and_are_readable() -> None:
    expected_files = [
        "01_nf_limpa_padrao.pdf",
        "02_pedido_coluna_custom.pdf",
        "03_nf_soma_divergente.pdf",
        "04_nf_cnpj_invalido.pdf",
        "05_nf_acima_teto.pdf",
        "06_nf_contrato_suspenso.pdf",
        "07_nf_fornecedor_desconhecido.pdf",
        "08_nf_sku_sem_match.pdf",
        "09_nf_duplicada.pdf",
        "10_nf_data_futura_valor_invalido.pdf",
        "11_pedido_unidades_e_itens_por_caixa.pdf",
        "12_pedido_caixas_e_itens_por_caixa.pdf",
    ]
    for filename in expected_files:
        pdf_path = SAMPLE_PDFS_DIR / filename
        assert pdf_path.exists(), f"Missing synthetic PDF: {filename}"
        with pdfplumber.open(pdf_path) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        assert text.strip(), f"Empty extracted text in {filename}"

    with pdfplumber.open(SAMPLE_PDFS_DIR / "02_pedido_coluna_custom.pdf") as pdf:
        po_text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert "Qtd. Cx" in po_text
    assert "PC-2026-0142" in po_text

    with pdfplumber.open(SAMPLE_PDFS_DIR / "11_pedido_unidades_e_itens_por_caixa.pdf") as pdf:
        pack_split_text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert "Qtd. Un" in pack_split_text
    assert "Un/Cx" in pack_split_text
    assert "PC-2026-0211" in pack_split_text

    with pdfplumber.open(SAMPLE_PDFS_DIR / "12_pedido_caixas_e_itens_por_caixa.pdf") as pdf:
        box_mult_text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert "Qtd. Cx" in box_mult_text
    assert "Itens/Cx" in box_mult_text
    assert "PC-2026-0212" in box_mult_text


def test_packaging_schema_fields() -> None:
    hints = MappingHints(
        qty_column_hint="Qtd. Cx",
        pack_size_column_hint="Itens/Cx",
        qty_unit_hint="box",
        target_erp_unit="unit",
    )
    assert hints.pack_size_column_hint == "Itens/Cx"

    item = LineItem(
        sku="ESC-501",
        description="Papel Sulfite A4",
        quantity=8,
        unit_of_measure="CX",
        units_per_pack=10,
        box_quantity=8,
        total_units=80,
        unit_price=28.0,
        subtotal=2240.0,
    )
    assert item.total_units == 80
    assert item.box_quantity == 8


def test_messy_pdfs_exist_and_are_readable() -> None:
    messy_dir = DATA_DIR / "messy_pdfs"
    expected_messy = [
        "M01_multiplos_cnpjs_e_datas.pdf",
        "M02_texto_corrido_sem_tabela.pdf",
        "M03_colunas_invertidas_sem_grade.pdf",
        "M04_rodape_concorrente_soma_errada.pdf",
    ]
    for filename in expected_messy:
        pdf_path = messy_dir / filename
        assert pdf_path.exists(), f"Missing messy PDF: {filename}"
        with pdfplumber.open(pdf_path) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        assert text.strip(), f"Empty extracted text in {filename}"
