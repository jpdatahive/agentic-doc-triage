"""Integration tests for FastAPI REST endpoints and HITL Web UI (Milestone 5)."""

from __future__ import annotations

import csv
import io
from datetime import date
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.api import create_app

ROOT_DIR = Path(__file__).resolve().parent.parent
SAMPLE_PDFS_DIR = ROOT_DIR / "data" / "sample_pdfs"


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    app = create_app(
        db_path=tmp_path / "api_test.db",
        provider="offline",
        reference_date=date(2026, 12, 19),
    )
    return TestClient(app)


def test_health_and_empty_metrics(client: TestClient) -> None:
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "provider": "offline"}

    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    assert metrics.json()["total_processed"] == 0


def test_upload_real_pdf_and_block_duplicate(client: TestClient) -> None:
    pdf_01 = (SAMPLE_PDFS_DIR / "01_nf_limpa_padrao.pdf").read_bytes()
    res_1 = client.post(
        "/triage/upload",
        files={"file": ("01_nf_limpa_padrao.pdf", pdf_01, "application/pdf")},
    )
    assert res_1.status_code == 200
    body_1 = res_1.json()
    assert body_1["decision"] == "auto_approved"
    orig_id = body_1["doc_id"]

    # Duplicate PDF (09) shares (vendor_cnpj, invoice_number)
    pdf_09 = (SAMPLE_PDFS_DIR / "09_nf_duplicada.pdf").read_bytes()
    res_dup = client.post(
        "/triage/upload",
        files={"file": ("09_nf_duplicada.pdf", pdf_09, "application/pdf")},
    )
    assert res_dup.status_code == 200
    body_dup = res_dup.json()
    assert body_dup["decision"] == "rejected"
    assert body_dup["duplicate_of_doc_id"] == orig_id

    metrics = client.get("/metrics").json()
    assert metrics["total_processed"] == 2
    assert metrics["auto_approved"] == 1
    assert metrics["rejected"] == 1
    assert metrics["duplicates_blocked"] == 1


def test_upload_rejects_invalid_pdf_with_422(client: TestClient) -> None:
    res = client.post(
        "/triage/upload",
        files={"file": ("notes.txt", b"plain text not a pdf", "text/plain")},
    )
    assert res.status_code == 422


def test_hitl_approval_updates_csv_and_xlsx_exports(client: TestClient) -> None:
    # Upload ceiling-breach PDF -> goes to HITL review queue
    pdf_05 = (SAMPLE_PDFS_DIR / "05_nf_acima_teto.pdf").read_bytes()
    upload = client.post(
        "/triage/upload",
        files={"file": ("05_nf_acima_teto.pdf", pdf_05, "application/pdf")},
    )
    assert upload.status_code == 200
    doc_id = upload.json()["doc_id"]
    assert upload.json()["decision"] == "needs_human_review"

    queue = client.get("/review-queue").json()
    assert [r["doc_id"] for r in queue] == [doc_id]

    # Before approval, ERP CSV has 0 data rows
    csv_before = list(csv.DictReader(io.StringIO(client.get("/export/erp.csv").text)))
    assert len(csv_before) == 0

    # Override without sufficient notes -> 422
    bad_override = client.post(
        f"/review-queue/{doc_id}/decision",
        json={"action": "approve", "reviewer": "Ana Silva", "notes": "ok"},
    )
    assert bad_override.status_code == 422

    # Valid override -> approved and immediately included in CSV and XLSX exports
    approved = client.post(
        f"/review-queue/{doc_id}/decision",
        json={
            "action": "approve",
            "reviewer": "Ana Silva",
            "notes": "Aprovado pela diretoria de TI no chamado #512.",
        },
    )
    assert approved.status_code == 200
    assert approved.json()["human_status"] == "approved"
    assert client.get("/review-queue").json() == []

    csv_after = list(csv.DictReader(io.StringIO(client.get("/export/erp.csv").text)))
    assert len(csv_after) == 2
    assert csv_after[0]["approval_mode"] == "human_approved"
    assert csv_after[0]["reviewer"] == "Ana Silva"

    xlsx_res = client.get("/export/erp.xlsx")
    assert xlsx_res.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_res.content), read_only=True)
    ws = wb.active
    assert ws is not None
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    assert len(rows) == 3  # header + 2 items


def test_review_decision_404_and_hard_block_422(client: TestClient) -> None:
    not_found = client.post(
        "/review-queue/does_not_exist/decision",
        json={"action": "approve", "reviewer": "Ana Silva", "notes": "Valid notes"},
    )
    assert not_found.status_code == 404

    # Invalid CNPJ hard block cannot be approved
    pdf_04 = (SAMPLE_PDFS_DIR / "04_nf_cnpj_invalido.pdf").read_bytes()
    bad_id = client.post(
        "/triage/upload",
        files={"file": ("04_nf_cnpj_invalido.pdf", pdf_04, "application/pdf")},
    ).json()["doc_id"]

    blocked = client.post(
        f"/review-queue/{bad_id}/decision",
        json={
            "action": "approve",
            "reviewer": "Ana Silva",
            "notes": "Tentativa de aprovar CNPJ invalido.",
        },
    )
    assert blocked.status_code == 422


def test_json_triage_and_html_ui_routes(client: TestClient) -> None:
    # POST /triage JSON endpoint
    res = client.post(
        "/triage",
        json={
            "filename": "manual_sku.pdf",
            "raw_text": (
                "DOCUMENTO FISCAL - NF-e\n"
                "Fornecedor: Beta Embalagens e Logistica S.A.\n"
                "CNPJ: 23.456.789/0001-95\n"
                "Numero do Documento: NF-JSON-01\n"
                "Data de Emissao: 20/11/2026\n"
                "[TABLE]\n"
                "SKU | Descricao | Qtd | Valor Unit. | Subtotal\n"
                "SKU-9999 | Item Novo | 2 | 100.00 | 200.00\n"
                "[/TABLE]\n"
                "VALOR TOTAL: R$ 200.00\n"
            ),
        },
    )
    assert res.status_code == 200
    doc_id = res.json()["doc_id"]
    assert res.json()["decision"] == "needs_human_review"

    # Queue UI
    queue_html = client.get("/ui/queue")
    assert queue_html.status_code == 200
    assert "AGENTIC DOC TRIAGE" in queue_html.text
    assert "manual_sku.pdf" in queue_html.text
    assert "SKU_NOT_IN_CATALOG" in queue_html.text

    # Review UI
    review_html = client.get(f"/ui/review/{doc_id}")
    assert review_html.status_code == 200
    assert "01 EVIDÊNCIA" in review_html.text
    assert "02 DIAGNÓSTICO E DECISÃO HITL" in review_html.text
    assert "NF-JSON-01" in review_html.text

    # Submit SKU fix & approve via HTML form
    submit = client.post(
        f"/ui/review/{doc_id}/decision",
        data={
            "action": "approve",
            "reviewer": "Joao Pedro",
            "notes": "SKU mapeado para EMB-101.",
            "corrected_total": "200.00",
            "corrected_cost_center": "CC-LOG-200",
            "corrected_invoice_number": "NF-JSON-01",
            "sku_0": "EMB-101",
        },
        follow_redirects=False,
    )
    assert submit.status_code == 303

    records = client.get("/records").json()
    assert records[0]["human_status"] == "approved"
    assert records[0]["extracted"]["line_items"][0]["matched_catalog_sku"] == "EMB-101"


def test_multi_upload_and_erp_batch_dispatch_endpoints(client: TestClient) -> None:
    # Dispatching with nothing ready returns 422
    empty_dispatch = client.post(
        "/batches/dispatch",
        json={"dispatched_by": "Joao Pedro"},
    )
    assert empty_dispatch.status_code == 422

    # Multi-PDF upload via HTML UI route (2 clean PDFs + 1 invalid CNPJ)
    pdf_01 = (SAMPLE_PDFS_DIR / "01_nf_limpa_padrao.pdf").read_bytes()
    pdf_02 = (SAMPLE_PDFS_DIR / "02_pedido_coluna_custom.pdf").read_bytes()
    pdf_04 = (SAMPLE_PDFS_DIR / "04_nf_cnpj_invalido.pdf").read_bytes()

    multi_res = client.post(
        "/ui/upload",
        files=[
            ("files", ("01_nf_limpa_padrao.pdf", pdf_01, "application/pdf")),
            ("files", ("02_pedido_coluna_custom.pdf", pdf_02, "application/pdf")),
            ("files", ("04_nf_cnpj_invalido.pdf", pdf_04, "application/pdf")),
        ],
        data={"qty_column_hint": "Qtd. Cx"},
        follow_redirects=False,
    )
    assert multi_res.status_code == 303

    # Ready tab shows 2 ready docs and dispatch button
    ready_html = client.get("/ui/queue?tab=ready")
    assert ready_html.status_code == 200
    assert "FECHAR E ENVIAR LOTE (2 DOCS)" in ready_html.text

    # Dispatch batch via REST API
    dispatched = client.post(
        "/batches/dispatch",
        json={"dispatched_by": "Joao Pedro", "notes": "Fechamento diario"},
    )
    assert dispatched.status_code == 200
    batch = dispatched.json()
    batch_id = batch["batch_id"]
    assert batch["doc_count"] == 2
    assert batch["total_amount_brl"] == pytest.approx(5550.0)

    # Immutable batch CSV & XLSX downloads
    csv_res = client.get(f"/batches/{batch_id}/erp.csv")
    assert csv_res.status_code == 200
    rows = list(csv.DictReader(io.StringIO(csv_res.text)))
    assert len(rows) == 4  # 2 items per doc

    xlsx_res = client.get(f"/batches/{batch_id}/erp.xlsx")
    assert xlsx_res.status_code == 200
    assert len(xlsx_res.content) > 0

    # Non-existent batch returns 404
    assert client.get("/batches/BATCH-99999999-999/erp.csv").status_code == 404

    # Exported tab & history section display the closed batch
    exported_html = client.get("/ui/queue?tab=exported")
    assert exported_html.status_code == 200
    assert batch_id in exported_html.text
    assert "04 HISTÓRICO DE LOTES ENVIADOS AO ERP (1)" in exported_html.text
