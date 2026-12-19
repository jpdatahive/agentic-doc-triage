"""Unit tests for the deterministic compliance & arithmetic validation engine (Milestone 2)."""

from __future__ import annotations

from datetime import date

import pytest

from app.normalizer import normalize_invoice
from app.schemas import (
    ExtractedInvoice,
    IssueSeverity,
    LineItem,
    MappingHints,
    ReferenceVendor,
)
from app.validator import is_valid_cnpj, validate_invoice

REF_DATE = date(2026, 12, 19)


def _active_vendor(limit: float = 10000.0) -> ReferenceVendor:
    return ReferenceVendor(
        vendor_cnpj="12345678000195",
        vendor_name="Alpha Suprimentos Industriais Ltda",
        status="active",
        auto_approve_limit_brl=limit,
        default_cost_center="CC-OPS-100",
    )


def _clean_invoice(**overrides: object) -> ExtractedInvoice:
    base = dict(
        invoice_number="NF-2026-0001",
        vendor_name="Alpha Suprimentos Industriais Ltda",
        vendor_cnpj="12345678000195",
        issue_date="2026-11-15",
        cost_center="CC-OPS-100",
        total_amount=1500.0,
        line_items=[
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
        ],
    )
    base.update(overrides)
    return ExtractedInvoice(**base)


class TestCNPJValidation:
    @pytest.mark.parametrize(
        "cnpj",
        [
            "12.345.678/0001-95",
            "12345678000195",
            "23.456.789/0001-95",
            "34.567.890/0001-30",
            "56.789.012/0001-00",
        ],
    )
    def test_valid_cnpjs(self, cnpj: str) -> None:
        assert is_valid_cnpj(cnpj) is True

    @pytest.mark.parametrize(
        "cnpj",
        [
            "12.345.678/0001-99",  # wrong check digit
            "11.111.111/1111-11",  # repeated sequence
            "00.000.000/0000-00",  # all zeros
            "1234567800019",       # 13 digits
            "123456780001950",     # 15 digits
            "",
        ],
    )
    def test_invalid_cnpjs(self, cnpj: str) -> None:
        assert is_valid_cnpj(cnpj) is False


class TestValidationRules:
    def test_clean_invoice_has_zero_issues(self) -> None:
        issues = validate_invoice(
            _clean_invoice(),
            vendor_ref=_active_vendor(),
            reference_date=REF_DATE,
            catalog_checked=True,
        )
        assert issues == []

    def test_missing_required_fields_are_recoverable(self) -> None:
        empty = ExtractedInvoice()
        issues = validate_invoice(empty, vendor_ref=None, reference_date=REF_DATE)
        codes = {i.code for i in issues}
        assert codes == {
            "MISSING_INVOICE_NUMBER",
            "MISSING_VENDOR_NAME",
            "MISSING_VENDOR_CNPJ",
            "MISSING_ISSUE_DATE",
            "MISSING_TOTAL_AMOUNT",
        }
        assert all(i.severity == IssueSeverity.CRITICAL for i in issues)
        assert all(i.recoverable is True for i in issues)

    @pytest.mark.parametrize("amount", [0.0, -50.0])
    def test_non_positive_amount(self, amount: float) -> None:
        inv = _clean_invoice(total_amount=amount, line_items=[])
        issues = validate_invoice(inv, vendor_ref=_active_vendor(), reference_date=REF_DATE)
        assert [i.code for i in issues] == ["NON_POSITIVE_AMOUNT"]
        assert issues[0].recoverable is False

    @pytest.mark.parametrize("bad_date", ["2025-02-30", "15/11/2026", "2026-13-01", "invalid"])
    def test_invalid_date_format(self, bad_date: str) -> None:
        inv = _clean_invoice(issue_date=bad_date)
        issues = validate_invoice(inv, vendor_ref=_active_vendor(), reference_date=REF_DATE)
        assert [i.code for i in issues] == ["INVALID_DATE_FORMAT"]
        assert issues[0].recoverable is False

    def test_future_issue_date_boundary(self) -> None:
        # Equal to reference_date is allowed
        inv_today = _clean_invoice(issue_date="2026-12-19")
        assert validate_invoice(inv_today, vendor_ref=_active_vendor(), reference_date=REF_DATE) == []

        # One day in the future is flagged
        inv_future = _clean_invoice(issue_date="2026-12-20")
        issues = validate_invoice(inv_future, vendor_ref=_active_vendor(), reference_date=REF_DATE)
        assert [i.code for i in issues] == ["FUTURE_ISSUE_DATE"]
        assert issues[0].recoverable is False

    def test_invalid_cnpj_hard_block(self) -> None:
        inv = _clean_invoice(vendor_cnpj="12.345.678/0001-99")
        issues = validate_invoice(inv, vendor_ref=None, reference_date=REF_DATE)
        assert [i.code for i in issues] == ["INVALID_CNPJ"]
        assert issues[0].recoverable is False

    def test_duplicate_detection_by_key_and_hash(self) -> None:
        inv = _clean_invoice()

        # By (vendor_cnpj, invoice_number)
        issues_key = validate_invoice(
            inv,
            vendor_ref=_active_vendor(),
            existing_keys={("12.345.678/0001-95", "NF-2026-0001"): "doc_orig_01"},
            reference_date=REF_DATE,
        )
        assert [i.code for i in issues_key] == ["DUPLICATE_DOCUMENT"]
        assert "doc_orig_01" in issues_key[0].message
        assert issues_key[0].recoverable is False

        # By file_hash
        issues_hash = validate_invoice(
            inv,
            vendor_ref=_active_vendor(),
            file_hash="sha256_abc",
            existing_hashes={"sha256_abc": "doc_orig_02"},
            reference_date=REF_DATE,
        )
        assert [i.code for i in issues_hash] == ["DUPLICATE_DOCUMENT"]
        assert "doc_orig_02" in issues_hash[0].message

    def test_line_item_math_tolerance_boundary(self) -> None:
        # Difference == 0.02 passes
        inv_ok = _clean_invoice(
            total_amount=100.02,
            line_items=[
                LineItem(sku="SUP-001", description="Item", quantity=1, unit_price=100.0, subtotal=100.02)
            ],
        )
        assert validate_invoice(inv_ok, vendor_ref=_active_vendor(), reference_date=REF_DATE) == []

        # Difference == 0.03 fails with recoverable=True
        inv_bad = _clean_invoice(
            total_amount=100.03,
            line_items=[
                LineItem(sku="SUP-001", description="Item", quantity=1, unit_price=100.0, subtotal=100.03)
            ],
        )
        issues = validate_invoice(inv_bad, vendor_ref=_active_vendor(), reference_date=REF_DATE)
        assert [i.code for i in issues] == ["LINE_ITEM_MATH_ERROR"]
        assert issues[0].recoverable is True

    def test_line_item_math_supports_box_times_units_per_pack(self) -> None:
        # 8 boxes * 10 items/box = 80 units * R$ 28.00/unit = R$ 2240.00
        raw = _clean_invoice(
            total_amount=2240.0,
            line_items=[
                LineItem(
                    sku="ESC-501",
                    description="Papel Sulfite A4",
                    quantity=8,
                    units_per_pack=10,
                    unit_price=28.0,
                    subtotal=2240.0,
                    matched_catalog_sku="ESC-501",
                )
            ],
        )
        normalized = normalize_invoice(
            raw,
            vendor_ref=_active_vendor(),
            mapping_hints=MappingHints(qty_unit_hint="box"),
        )
        assert validate_invoice(normalized, vendor_ref=_active_vendor(), reference_date=REF_DATE) == []

        # Wrong subtotal still fails
        raw_bad = raw.model_copy(
            update={
                "total_amount": 2500.0,
                "line_items": [raw.line_items[0].model_copy(update={"subtotal": 2500.0})],
            }
        )
        norm_bad = normalize_invoice(
            raw_bad,
            vendor_ref=_active_vendor(),
            mapping_hints=MappingHints(qty_unit_hint="box"),
        )
        issues = validate_invoice(norm_bad, vendor_ref=_active_vendor(), reference_date=REF_DATE)
        assert [i.code for i in issues] == ["LINE_ITEM_MATH_ERROR"]

    def test_total_mismatch_tolerance_boundary(self) -> None:
        # Difference == 0.05 passes
        inv_ok = _clean_invoice(total_amount=1500.05)
        assert validate_invoice(inv_ok, vendor_ref=_active_vendor(), reference_date=REF_DATE) == []

        # Difference == 0.06 fails with recoverable=True
        inv_bad = _clean_invoice(total_amount=1500.06)
        issues = validate_invoice(inv_bad, vendor_ref=_active_vendor(), reference_date=REF_DATE)
        assert [i.code for i in issues] == ["TOTAL_MISMATCH"]
        assert issues[0].recoverable is True

    def test_vendor_not_in_reference(self) -> None:
        inv = _clean_invoice(vendor_cnpj="56789012000100")
        issues = validate_invoice(inv, vendor_ref=None, reference_date=REF_DATE)
        assert [i.code for i in issues] == ["VENDOR_NOT_IN_REFERENCE"]
        assert issues[0].recoverable is False

    def test_inactive_contract_and_contract_ceiling(self) -> None:
        suspended = _active_vendor(limit=1000.0).model_copy(update={"status": "suspended"})
        inv = _clean_invoice(total_amount=1500.0)
        issues = validate_invoice(inv, vendor_ref=suspended, reference_date=REF_DATE)
        assert {i.code for i in issues} == {"INACTIVE_CONTRACT", "EXCEEDS_CONTRACT_CEILING"}

        # Exact limit passes for active vendor
        exact_vendor = _active_vendor(limit=1500.0)
        assert validate_invoice(inv, vendor_ref=exact_vendor, reference_date=REF_DATE) == []

    def test_sku_not_in_catalog(self) -> None:
        inv = _clean_invoice(
            line_items=[
                LineItem(
                    sku="SKU-9999",
                    description="Item sem cadastro",
                    quantity=1,
                    unit_price=1500.0,
                    subtotal=1500.0,
                    matched_catalog_sku=None,
                )
            ]
        )
        # Ignored when catalog_checked=False
        assert (
            validate_invoice(inv, vendor_ref=_active_vendor(), reference_date=REF_DATE, catalog_checked=False)
            == []
        )
        # Flagged when catalog_checked=True
        issues = validate_invoice(
            inv, vendor_ref=_active_vendor(), reference_date=REF_DATE, catalog_checked=True
        )
        assert [i.code for i in issues] == ["SKU_NOT_IN_CATALOG"]
        assert issues[0].recoverable is False
