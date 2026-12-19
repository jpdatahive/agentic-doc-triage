"""Unit tests for deterministic normalization and CSV/XLSX reconciliation (Milestone 2)."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest

from app.normalizer import normalize_cnpj, normalize_date, normalize_invoice
from app.reconciler import (
    load_reference_catalog,
    load_reference_vendors,
    reconcile_invoice,
)
from app.schemas import ExtractedInvoice, LineItem, MappingHints, ReferenceVendor

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"


class TestNormalizer:
    def test_normalize_cnpj_strips_punctuation(self) -> None:
        assert normalize_cnpj("12.345.678/0001-95") == "12345678000195"
        assert normalize_cnpj("  23456789000195 ") == "23456789000195"
        assert normalize_cnpj("") == ""

    def test_normalize_date_converts_br_to_iso_and_preserves_invalid(self) -> None:
        assert normalize_date("15/11/2026") == "2026-11-15"
        assert normalize_date(" 01-02-2026 ") == "2026-02-01"
        assert normalize_date("2026-11-15") == "2026-11-15"
        # Non-existent calendar dates must be preserved for validator to flag
        assert normalize_date("30/02/2025") == "30/02/2025"
        assert normalize_date("2025-02-30") == "2025-02-30"
        assert normalize_date("not-a-date") == "not-a-date"

    def test_normalize_invoice_fills_default_cost_center_only_for_active_vendor(self) -> None:
        active_vendor = ReferenceVendor(
            vendor_cnpj="12345678000195",
            vendor_name="Alpha Suprimentos",
            status="active",
            auto_approve_limit_brl=10000.0,
            default_cost_center="CC-OPS-100",
        )
        suspended_vendor = ReferenceVendor(
            vendor_cnpj="45678901000175",
            vendor_name="Delta Manutencao",
            status="suspended",
            auto_approve_limit_brl=12000.0,
            default_cost_center="CC-FAC-400",
        )
        raw = ExtractedInvoice(
            invoice_number="  NF-2026-0001  ",
            vendor_name="  Alpha Suprimentos  ",
            vendor_cnpj="12.345.678/0001-95",
            issue_date="15/11/2026",
            currency=" brl ",
            cost_center="   ",
            total_amount=1500.0,
        )

        norm_active = normalize_invoice(raw, vendor_ref=active_vendor)
        assert norm_active.invoice_number == "NF-2026-0001"
        assert norm_active.vendor_name == "Alpha Suprimentos"
        assert norm_active.vendor_cnpj == "12345678000195"
        assert norm_active.issue_date == "2026-11-15"
        assert norm_active.currency == "BRL"
        assert norm_active.cost_center == "CC-OPS-100"

        norm_suspended = normalize_invoice(raw, vendor_ref=suspended_vendor)
        assert norm_suspended.cost_center is None

        with_explicit_cc = raw.model_copy(update={"cost_center": "CC-CUSTOM-999"})
        assert normalize_invoice(with_explicit_cc, vendor_ref=active_vendor).cost_center == "CC-CUSTOM-999"

    def test_normalize_invoice_computes_box_and_unit_quantities(self) -> None:
        # Case 1: Order in units with Un/Cx -> computes box_quantity = 120 / 12 = 10
        inv_units = ExtractedInvoice(
            invoice_number="PC-2026-0211",
            vendor_cnpj="61.234.567/0001-17",
            issue_date="28/11/2026",
            total_amount=2220.0,
            line_items=[
                LineItem(
                    sku="cop-401",
                    description="  Cafe Torrado 500g ",
                    quantity=120,
                    unit_of_measure="un",
                    units_per_pack=12,
                    unit_price=18.50,
                    subtotal=2220.0,
                )
            ],
        )
        norm_units = normalize_invoice(inv_units)
        item_u = norm_units.line_items[0]
        assert item_u.sku == "COP-401"
        assert item_u.total_units == 120.0
        assert item_u.box_quantity == 10.0

        # Case 2: Order in boxes with Itens/Cx -> computes total_units = 8 * 10 = 80
        inv_boxes = ExtractedInvoice(
            invoice_number="PC-2026-0212",
            vendor_cnpj="64.567.890/0001-09",
            issue_date="29/11/2026",
            total_amount=2240.0,
            line_items=[
                LineItem(
                    sku="ESC-501",
                    description="Papel Sulfite A4",
                    quantity=8,
                    units_per_pack=10,
                    unit_price=28.0,
                    subtotal=2240.0,
                )
            ],
        )
        hints = MappingHints(
            qty_column_hint="Qtd. Cx",
            pack_size_column_hint="Itens/Cx",
            qty_unit_hint="box",
            target_erp_unit="unit",
        )
        norm_boxes = normalize_invoice(inv_boxes, mapping_hints=hints)
        item_b = norm_boxes.line_items[0]
        assert item_b.box_quantity == 8.0
        assert item_b.total_units == 80.0


class TestReconciler:
    def test_load_reference_vendors_csv_and_xlsx(self, tmp_path: Path) -> None:
        vendors_csv = load_reference_vendors(DATA_DIR / "reference_vendors.csv")
        assert len(vendors_csv) == 12
        assert "12345678000195" in vendors_csv
        assert vendors_csv["12345678000195"].auto_approve_limit_brl == 10000.0
        assert vendors_csv["45678901000175"].status == "suspended"

        # Test XLSX loading as well
        xlsx_path = tmp_path / "vendors.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        assert ws is not None
        ws.append(["vendor_cnpj", "vendor_name", "status", "auto_approve_limit_brl", "default_cost_center"])
        ws.append(["12.345.678/0001-95", "Alpha Ltda", "ACTIVE", 15000.0, "CC-OPS-100"])
        wb.save(xlsx_path)

        vendors_xlsx = load_reference_vendors(xlsx_path)
        assert "12345678000195" in vendors_xlsx
        assert vendors_xlsx["12345678000195"].status == "active"
        assert vendors_xlsx["12345678000195"].default_cost_center == "CC-OPS-100"

    def test_load_reference_catalog_xlsx_and_csv(self, tmp_path: Path) -> None:
        catalog_xlsx = load_reference_catalog(DATA_DIR / "reference_catalog.xlsx")
        assert len(catalog_xlsx) == 36
        assert catalog_xlsx["COP-401"].units_per_pack == 12.0
        assert catalog_xlsx["ESC-501"].category == "Escritorio"

        # Minimal 3-column CSV catalog
        csv_path = tmp_path / "catalog.csv"
        csv_path.write_text("sku,description,unit\nsup-001,Luva Nitrilica,CX\n", encoding="utf-8")
        catalog_csv = load_reference_catalog(csv_path)
        assert "SUP-001" in catalog_csv
        assert catalog_csv["SUP-001"].units_per_pack == 1.0

    def test_load_reference_unsupported_extension_raises(self, tmp_path: Path) -> None:
        bad_file = tmp_path / "vendors.json"
        bad_file.write_text("{}", encoding="utf-8")
        with pytest.raises(ValueError, match="Unsupported reference file format"):
            load_reference_vendors(bad_file)

    def test_reconcile_invoice_vendor_and_sku_join(self) -> None:
        vendors = load_reference_vendors(DATA_DIR / "reference_vendors.csv")
        catalog = load_reference_catalog(DATA_DIR / "reference_catalog.xlsx")

        invoice = ExtractedInvoice(
            invoice_number="NF-2026-0008",
            vendor_name="Beta Embalagens",
            vendor_cnpj="23.456.789/0001-95",
            issue_date="2026-11-27",
            total_amount=870.0,
            line_items=[
                LineItem(sku="emb-101", description="Caixa Papelao", quantity=10, unit_price=42.0, subtotal=420.0),
                LineItem(sku="SKU-9999", description="Item Desconhecido", quantity=5, unit_price=90.0, subtotal=450.0),
            ],
        )

        rec = reconcile_invoice(invoice, vendors=vendors, catalog=catalog)
        assert rec.vendor is not None
        assert rec.vendor.vendor_cnpj == "23456789000195"
        assert rec.catalog_checked is True
        assert rec.extracted.line_items[0].matched_catalog_sku == "EMB-101"
        assert rec.extracted.line_items[0].units_per_pack == 25.0
        assert rec.extracted.line_items[1].matched_catalog_sku is None
        assert rec.unmatched_item_indices == [1]

        # Without catalog, catalog_checked stays False
        rec_no_cat = reconcile_invoice(invoice, vendors=vendors, catalog=None)
        assert rec_no_cat.catalog_checked is False
        assert rec_no_cat.unmatched_item_indices == []
