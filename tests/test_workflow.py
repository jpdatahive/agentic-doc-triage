"""Unit & integration tests for PDF ingestion, extractors, and workflow (Milestone 3)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from fpdf import FPDF

from app.extractor import LLMExtractor, OfflineExtractor, build_extractor
from app.pdf_loader import load_pdf
from app.reconciler import load_reference_catalog, load_reference_vendors
from app.schemas import (
    DocumentInput,
    HumanReviewPayload,
    MappingHints,
    RoutingDecision,
)
from app.workflow import DocumentTriageAgent, review_decision

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
SAMPLE_PDFS_DIR = DATA_DIR / "sample_pdfs"
REF_DATE = date(2026, 12, 19)


@pytest.fixture(scope="module")
def reference_data():
    vendors = load_reference_vendors(DATA_DIR / "reference_vendors.csv")
    catalog = load_reference_catalog(DATA_DIR / "reference_catalog.xlsx")
    return vendors, catalog


def _make_agent(reference_data, extractor=None, max_retries: int = 1) -> DocumentTriageAgent:
    vendors, catalog = reference_data
    return DocumentTriageAgent(
        extractor=extractor or OfflineExtractor(),
        vendors=vendors,
        catalog=catalog,
        max_retries=max_retries,
        reference_date=REF_DATE,
    )


class TestPDFLoader:
    def test_load_pdf_extracts_text_tables_and_sha256(self) -> None:
        text, file_hash = load_pdf(SAMPLE_PDFS_DIR / "01_nf_limpa_padrao.pdf")
        assert "NF-2026-0001" in text
        assert "[TABLE]" in text
        assert len(file_hash) == 64

        # Loading from raw bytes produces identical hash
        raw_bytes = (SAMPLE_PDFS_DIR / "01_nf_limpa_padrao.pdf").read_bytes()
        _, bytes_hash = load_pdf(raw_bytes)
        assert bytes_hash == file_hash

    def test_load_pdf_rejects_corrupted_or_non_pdf(self) -> None:
        with pytest.raises(ValueError, match="Invalid PDF"):
            load_pdf(b"not a pdf file at all")

        with pytest.raises(ValueError, match="Failed to parse PDF"):
            load_pdf(b"%PDF-1.7\ncorrupted garbage bytes")

    def test_load_pdf_blank_scanned_returns_empty_and_routes_hitl(self, reference_data) -> None:
        pdf = FPDF()
        pdf.add_page()
        blank_bytes = bytes(pdf.output())

        text, file_hash = load_pdf(blank_bytes)
        assert text == ""
        assert len(file_hash) == 64

        agent = _make_agent(reference_data)
        result = agent.triage_pdf(blank_bytes, filename="scanned_empty.pdf")
        assert result.decision == RoutingDecision.NEEDS_HUMAN_REVIEW
        assert any(i.code.startswith("MISSING_") for i in result.issues)


class TestWorkflowHappyPaths:
    def test_clean_pdf_normalizes_date_and_cost_center_with_zero_retries(self, reference_data) -> None:
        agent = _make_agent(reference_data)
        result = agent.triage_pdf(SAMPLE_PDFS_DIR / "01_nf_limpa_padrao.pdf")

        assert result.decision == RoutingDecision.AUTO_APPROVED
        assert result.human_status == "not_required"
        assert result.retries_used == 0
        assert result.issues == []
        assert result.extracted.issue_date == "2026-11-15"
        assert result.extracted.cost_center == "CC-OPS-100"
        assert result.reconciled_vendor is not None
        assert result.reconciled_vendor.vendor_cnpj == "12345678000195"

        # Verify StepTrace ordering and non-negative latencies
        trace_nodes = [t.node for t in result.traces]
        assert trace_nodes == [
            "ingest",
            "extract",
            "normalize",
            "reconcile_and_validate",
            "hitl_router",
        ]
        assert all(t.latency_ms >= 0.0 for t in result.traces)

    def test_po_with_custom_qty_column_and_mapping_hints(self, reference_data) -> None:
        agent = _make_agent(reference_data)
        hints = MappingHints(qty_column_hint="Qtd. Cx", sku_column_hint="Cod. Item")
        result = agent.triage_pdf(
            SAMPLE_PDFS_DIR / "02_pedido_coluna_custom.pdf",
            mapping_hints=hints,
        )

        assert result.decision == RoutingDecision.AUTO_APPROVED
        assert result.retries_used == 0
        assert len(result.extracted.line_items) == 2
        assert result.extracted.line_items[0].matched_catalog_sku == "EMB-101"
        assert result.extracted.line_items[0].quantity == 50.0

    def test_packaging_orders_units_and_boxes_auto_approved(self, reference_data) -> None:
        agent = _make_agent(reference_data)

        # PDF 11: Qtd. Un + Un/Cx -> box_quantity computed deterministically
        res_11 = agent.triage_pdf(
            SAMPLE_PDFS_DIR / "11_pedido_unidades_e_itens_por_caixa.pdf",
            mapping_hints=MappingHints(
                qty_column_hint="Qtd. Un",
                pack_size_column_hint="Un/Cx",
                qty_unit_hint="unit",
                target_erp_unit="box",
            ),
        )
        assert res_11.decision == RoutingDecision.AUTO_APPROVED
        assert res_11.extracted.line_items[0].box_quantity == 10.0
        assert res_11.extracted.line_items[1].box_quantity == 10.0

        # PDF 12: Qtd. Cx + Itens/Cx with per-unit price -> total_units * unit_price == subtotal
        res_12 = agent.triage_pdf(
            SAMPLE_PDFS_DIR / "12_pedido_caixas_e_itens_por_caixa.pdf",
            mapping_hints=MappingHints(
                qty_column_hint="Qtd. Cx",
                pack_size_column_hint="Itens/Cx",
                qty_unit_hint="box",
                target_erp_unit="unit",
            ),
        )
        assert res_12.decision == RoutingDecision.AUTO_APPROVED
        assert res_12.extracted.line_items[0].total_units == 80.0
        assert res_12.extracted.line_items[1].total_units == 200.0


class TestWorkflowGuardrailsAndSelfCorrection:
    def test_total_mismatch_never_fabricates_values_and_routes_hitl(self, reference_data) -> None:
        agent = _make_agent(reference_data, max_retries=1)
        result = agent.triage_pdf(SAMPLE_PDFS_DIR / "03_nf_soma_divergente.pdf")

        assert result.decision == RoutingDecision.NEEDS_HUMAN_REVIEW
        assert result.human_status == "pending"
        assert result.retries_used == 1
        assert [i.code for i in result.issues] == ["TOTAL_MISMATCH"]
        assert "self_correct" in [t.node for t in result.traces]
        assert result.extracted.total_amount == 1520.0  # Never fabricated to 1270.0

    def test_self_correct_recovers_when_cassette_fixes_misread_total(self, reference_data) -> None:
        # Attempt 0 simulates an LLM misreading total_amount; attempt 1 re-reads true value
        cassettes = {
            "recovery_case.pdf": [
                {
                    "document_type": "NF-e",
                    "invoice_number": "NF-2026-9001",
                    "vendor_name": "Alpha Suprimentos Industriais Ltda",
                    "vendor_cnpj": "12.345.678/0001-95",
                    "issue_date": "15/11/2026",
                    "total_amount": 999.0,  # misread on first pass
                    "line_items": [
                        {
                            "sku": "SUP-001",
                            "description": "Luva Nitrilica",
                            "quantity": 10,
                            "unit_price": 85.0,
                            "subtotal": 850.0,
                        }
                    ],
                },
                {
                    "document_type": "NF-e",
                    "invoice_number": "NF-2026-9001",
                    "vendor_name": "Alpha Suprimentos Industriais Ltda",
                    "vendor_cnpj": "12.345.678/0001-95",
                    "issue_date": "15/11/2026",
                    "total_amount": 850.0,  # corrected on re-inspection
                    "line_items": [
                        {
                            "sku": "SUP-001",
                            "description": "Luva Nitrilica",
                            "quantity": 10,
                            "unit_price": 85.0,
                            "subtotal": 850.0,
                        }
                    ],
                },
            ]
        }
        agent = _make_agent(reference_data, extractor=OfflineExtractor(cassettes=cassettes))
        doc = DocumentInput(filename="recovery_case.pdf", raw_text="synthetic")
        result = agent.triage(doc)

        assert result.decision == RoutingDecision.AUTO_APPROVED
        assert result.retries_used == 1
        assert "self_correct" in [t.node for t in result.traces]

    def test_invalid_cnpj_and_duplicate_reject_without_retry(self, reference_data) -> None:
        agent = _make_agent(reference_data, max_retries=1)

        # Invalid CNPJ -> REJECTED with 0 retries
        res_cnpj = agent.triage_pdf(SAMPLE_PDFS_DIR / "04_nf_cnpj_invalido.pdf")
        assert res_cnpj.decision == RoutingDecision.REJECTED
        assert res_cnpj.human_status == "rejected"
        assert res_cnpj.retries_used == 0
        assert [i.code for i in res_cnpj.issues] == ["INVALID_CNPJ"]

        # Duplicate of 01_nf_limpa_padrao.pdf -> REJECTED with 0 retries and duplicate_of_doc_id
        res_orig = agent.triage_pdf(SAMPLE_PDFS_DIR / "01_nf_limpa_padrao.pdf")
        existing_keys = {
            (res_orig.extracted.vendor_cnpj or "", res_orig.extracted.invoice_number or ""): res_orig.doc_id
        }
        res_dup = agent.triage_pdf(
            SAMPLE_PDFS_DIR / "09_nf_duplicada.pdf",
            existing_keys=existing_keys,
        )
        assert res_dup.decision == RoutingDecision.REJECTED
        assert res_dup.retries_used == 0
        assert res_dup.duplicate_of_doc_id == res_orig.doc_id
        assert [i.code for i in res_dup.issues] == ["DUPLICATE_DOCUMENT"]

    @pytest.mark.parametrize(
        ("filename", "expected_code"),
        [
            ("05_nf_acima_teto.pdf", "EXCEEDS_CONTRACT_CEILING"),
            ("06_nf_contrato_suspenso.pdf", "INACTIVE_CONTRACT"),
            ("07_nf_fornecedor_desconhecido.pdf", "VENDOR_NOT_IN_REFERENCE"),
            ("08_nf_sku_sem_match.pdf", "SKU_NOT_IN_CATALOG"),
            ("10_nf_data_futura_valor_invalido.pdf", "FUTURE_ISSUE_DATE"),
        ],
    )
    def test_remaining_exception_pdfs_route_to_hitl(
        self, reference_data, filename: str, expected_code: str
    ) -> None:
        agent = _make_agent(reference_data)
        result = agent.triage_pdf(SAMPLE_PDFS_DIR / filename)
        assert result.decision == RoutingDecision.NEEDS_HUMAN_REVIEW
        assert expected_code in {i.code for i in result.issues}


class TestLLMExtractorAndReviewDecision:
    def test_llm_extractor_strips_markdown_fences_and_tracks_tokens(self) -> None:
        fake_response = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content=(
                            "Here is the JSON:\n```json\n"
                            '{"document_type": "NF-e", "invoice_number": "NF-1", '
                            '"vendor_name": "Alpha", "vendor_cnpj": "12345678000195", '
                            '"issue_date": "2026-11-15", "total_amount": 100.0, "line_items": []}\n'
                            "```"
                        )
                    )
                )
            ],
            usage=SimpleNamespace(prompt_tokens=500, completion_tokens=100),
        )
        fake_client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(create=lambda **kwargs: fake_response)
            )
        )
        extractor = LLMExtractor(model="gpt-4o-mini", client=fake_client)
        doc = DocumentInput(filename="test.pdf", raw_text="NF-1")
        extracted = extractor.extract(doc)

        assert extracted.invoice_number == "NF-1"
        assert extracted.prompt_tokens == 500
        assert extracted.completion_tokens == 100
        assert extracted.estimated_cost_usd > 0.0
        assert build_extractor("offline").provider_name == "offline"

    def test_review_decision_revalidates_overrides_and_enforces_hard_blocks(
        self, reference_data
    ) -> None:
        vendors, catalog = reference_data
        agent = _make_agent(reference_data)

        # 1. Fixing unmatched SKU makes document clean and approved without override notes
        sku_rec = agent.triage_pdf(SAMPLE_PDFS_DIR / "08_nf_sku_sem_match.pdf")
        approved_sku = review_decision(
            sku_rec,
            HumanReviewPayload(
                action="approve",
                reviewer="Ana Silva",
                corrected_item_skus={1: "EMB-102"},
            ),
            vendors=vendors,
            catalog=catalog,
            reference_date=REF_DATE,
        )
        assert approved_sku.human_status == "approved"
        assert approved_sku.issues == []
        assert approved_sku.extracted.line_items[1].matched_catalog_sku == "EMB-102"

        # 2. Ceiling override requires notes >= 5 chars
        ceiling_rec = agent.triage_pdf(SAMPLE_PDFS_DIR / "05_nf_acima_teto.pdf")
        with pytest.raises(ValueError, match="at least 5 characters"):
            review_decision(
                ceiling_rec,
                HumanReviewPayload(action="approve", reviewer="Ana Silva", notes="ok"),
                vendors=vendors,
                catalog=catalog,
                reference_date=REF_DATE,
            )
        overridden = review_decision(
            ceiling_rec,
            HumanReviewPayload(
                action="approve",
                reviewer="Ana Silva",
                notes="Aprovado pela diretoria de TI conforme chamado #441.",
            ),
            vendors=vendors,
            catalog=catalog,
            reference_date=REF_DATE,
        )
        assert overridden.human_status == "approved"
        assert overridden.human_reviewer == "Ana Silva"

        # 3. Hard block (INVALID_CNPJ) cannot be approved even with notes
        bad_cnpj = agent.triage_pdf(SAMPLE_PDFS_DIR / "04_nf_cnpj_invalido.pdf")
        with pytest.raises(ValueError, match="hard compliance block"):
            review_decision(
                bad_cnpj,
                HumanReviewPayload(
                    action="approve",
                    reviewer="Ana Silva",
                    notes="Tentativa de override indevido.",
                ),
                vendors=vendors,
                catalog=catalog,
                reference_date=REF_DATE,
            )

        # 4. Reject action transitions decision to REJECTED
        rejected = review_decision(
            ceiling_rec,
            HumanReviewPayload(
                action="reject",
                reviewer="Ana Silva",
                notes="Sem orcamento aprovado no trimestre.",
            ),
            vendors=vendors,
            catalog=catalog,
            reference_date=REF_DATE,
        )
        assert rejected.decision == RoutingDecision.REJECTED
        assert rejected.human_status == "rejected"
