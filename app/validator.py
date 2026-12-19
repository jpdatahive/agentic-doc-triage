"""100% deterministic fiscal, arithmetic, contractual, and idempotency validation."""

from __future__ import annotations

import re
from collections.abc import Mapping, Set as AbstractSet
from datetime import date

from app.normalizer import normalize_cnpj
from app.schemas import (
    ExtractedInvoice,
    IssueSeverity,
    ReferenceVendor,
    ValidationIssue,
)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

LINE_ITEM_TOLERANCE = 0.02
TOTAL_TOLERANCE = 0.05

HARD_BLOCK_CODES: frozenset[str] = frozenset({"INVALID_CNPJ", "DUPLICATE_DOCUMENT"})


def is_valid_cnpj(cnpj: str) -> bool:
    """Validate a Brazilian CNPJ using length, repetition, and Modulo-11 check digits."""
    digits = normalize_cnpj(cnpj)
    if len(digits) != 14 or len(set(digits)) == 1:
        return False

    weights_first = (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
    remainder_1 = sum(int(d) * w for d, w in zip(digits[:12], weights_first)) % 11
    digit_1 = 0 if remainder_1 < 2 else 11 - remainder_1

    weights_second = (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
    remainder_2 = sum(int(d) * w for d, w in zip(digits[:13], weights_second)) % 11
    digit_2 = 0 if remainder_2 < 2 else 11 - remainder_2

    return digits[12:] == f"{digit_1}{digit_2}"


def _lookup_duplicate_key(
    cnpj_digits: str,
    invoice_number: str,
    existing_keys: AbstractSet[tuple[str, str]] | Mapping[tuple[str, str], str] | None,
) -> tuple[bool, str | None]:
    if not existing_keys:
        return False, None

    target_key = (cnpj_digits, invoice_number.strip())
    if isinstance(existing_keys, Mapping):
        if target_key in existing_keys:
            return True, existing_keys[target_key]
        for (raw_cnpj, raw_inv), doc_id in existing_keys.items():
            if (normalize_cnpj(raw_cnpj), raw_inv.strip()) == target_key:
                return True, doc_id
        return False, None

    if target_key in existing_keys:
        return True, None
    for raw_cnpj, raw_inv in existing_keys:
        if (normalize_cnpj(raw_cnpj), raw_inv.strip()) == target_key:
            return True, None
    return False, None


def _lookup_duplicate_hash(
    file_hash: str | None,
    existing_hashes: AbstractSet[str] | Mapping[str, str] | None,
) -> tuple[bool, str | None]:
    if not file_hash or not existing_hashes:
        return False, None
    if isinstance(existing_hashes, Mapping):
        if file_hash in existing_hashes:
            return True, existing_hashes[file_hash]
        return False, None
    return (file_hash in existing_hashes), None


def validate_invoice(
    extracted: ExtractedInvoice,
    vendor_ref: ReferenceVendor | None,
    existing_keys: AbstractSet[tuple[str, str]] | Mapping[tuple[str, str], str] | None = None,
    file_hash: str | None = None,
    existing_hashes: AbstractSet[str] | Mapping[str, str] | None = None,
    reference_date: date | None = None,
    *,
    catalog_checked: bool = False,
    duplicate_of_doc_id: str | None = None,
) -> list[ValidationIssue]:
    """Run all deterministic compliance, arithmetic, contractual, and duplicate checks."""
    issues: list[ValidationIssue] = []

    # 1. Required fields (recoverable=True so self_correct can re-inspect the PDF)
    if not (extracted.invoice_number and extracted.invoice_number.strip()):
        issues.append(
            ValidationIssue(
                code="MISSING_INVOICE_NUMBER",
                severity=IssueSeverity.CRITICAL,
                field="invoice_number",
                message="Invoice or purchase-order number is missing.",
                recoverable=True,
            )
        )

    if not (extracted.vendor_name and extracted.vendor_name.strip()):
        issues.append(
            ValidationIssue(
                code="MISSING_VENDOR_NAME",
                severity=IssueSeverity.CRITICAL,
                field="vendor_name",
                message="Vendor name is missing.",
                recoverable=True,
            )
        )

    if not (extracted.vendor_cnpj and extracted.vendor_cnpj.strip()):
        issues.append(
            ValidationIssue(
                code="MISSING_VENDOR_CNPJ",
                severity=IssueSeverity.CRITICAL,
                field="vendor_cnpj",
                message="Vendor CNPJ is missing.",
                recoverable=True,
            )
        )

    if not (extracted.issue_date and extracted.issue_date.strip()):
        issues.append(
            ValidationIssue(
                code="MISSING_ISSUE_DATE",
                severity=IssueSeverity.CRITICAL,
                field="issue_date",
                message="Issue date is missing.",
                recoverable=True,
            )
        )

    if extracted.total_amount is None:
        issues.append(
            ValidationIssue(
                code="MISSING_TOTAL_AMOUNT",
                severity=IssueSeverity.CRITICAL,
                field="total_amount",
                message="Total document amount is missing.",
                recoverable=True,
            )
        )

    # 2. Non-positive amount guardrail
    if extracted.total_amount is not None and extracted.total_amount <= 0:
        issues.append(
            ValidationIssue(
                code="NON_POSITIVE_AMOUNT",
                severity=IssueSeverity.CRITICAL,
                field="total_amount",
                message=f"Total amount must be positive (got {extracted.total_amount:.2f}).",
                recoverable=False,
            )
        )

    # 3. Date format (YYYY-MM-DD) and future-date check
    if extracted.issue_date and extracted.issue_date.strip():
        raw_date = extracted.issue_date.strip()
        parsed_date: date | None = None
        if _ISO_DATE_RE.match(raw_date):
            try:
                parsed_date = date.fromisoformat(raw_date)
            except ValueError:
                parsed_date = None

        if parsed_date is None:
            issues.append(
                ValidationIssue(
                    code="INVALID_DATE_FORMAT",
                    severity=IssueSeverity.CRITICAL,
                    field="issue_date",
                    message=f"Issue date '{raw_date}' is not a valid YYYY-MM-DD date.",
                    recoverable=False,
                )
            )
        else:
            ref_date = reference_date or date.today()
            if parsed_date > ref_date:
                issues.append(
                    ValidationIssue(
                        code="FUTURE_ISSUE_DATE",
                        severity=IssueSeverity.CRITICAL,
                        field="issue_date",
                        message=(
                            f"Issue date '{parsed_date.isoformat()}' is in the future "
                            f"(reference date: {ref_date.isoformat()})."
                        ),
                        recoverable=False,
                    )
                )

    # 4. CNPJ Modulo-11 validation
    cnpj_valid = False
    cnpj_digits = ""
    if extracted.vendor_cnpj and extracted.vendor_cnpj.strip():
        cnpj_digits = normalize_cnpj(extracted.vendor_cnpj)
        cnpj_valid = is_valid_cnpj(cnpj_digits)
        if not cnpj_valid:
            issues.append(
                ValidationIssue(
                    code="INVALID_CNPJ",
                    severity=IssueSeverity.CRITICAL,
                    field="vendor_cnpj",
                    message=f"Vendor CNPJ '{extracted.vendor_cnpj}' failed Modulo-11 validation.",
                    recoverable=False,
                )
            )

    # 5. Idempotency / duplicate document check
    dup_detected = False
    dup_ref_id: str | None = duplicate_of_doc_id
    dup_field = "invoice_number"
    dup_reason = "already registered"

    if duplicate_of_doc_id:
        dup_detected = True
    else:
        hash_dup, hash_doc_id = _lookup_duplicate_hash(file_hash, existing_hashes)
        if hash_dup:
            dup_detected = True
            dup_ref_id = hash_doc_id
            dup_field = "file_hash"
            dup_reason = "identical file hash already processed"
        elif cnpj_digits and extracted.invoice_number and extracted.invoice_number.strip():
            key_dup, key_doc_id = _lookup_duplicate_key(
                cnpj_digits, extracted.invoice_number, existing_keys
            )
            if key_dup:
                dup_detected = True
                dup_ref_id = key_doc_id
                dup_field = "invoice_number"
                dup_reason = (
                    f"duplicate (vendor_cnpj={cnpj_digits}, "
                    f"invoice_number={extracted.invoice_number.strip()})"
                )

    if dup_detected:
        ref_suffix = f" (original doc_id: {dup_ref_id})" if dup_ref_id else ""
        issues.append(
            ValidationIssue(
                code="DUPLICATE_DOCUMENT",
                severity=IssueSeverity.CRITICAL,
                field=dup_field,
                message=f"Duplicate document blocked: {dup_reason}{ref_suffix}.",
                recoverable=False,
            )
        )

    # 6. Line-item arithmetic validation (supports unit-priced box orders when packaging is normalized)
    for idx, item in enumerate(extracted.line_items):
        rounded_sub = round(item.subtotal, 2)
        direct_expected = round(item.quantity * item.unit_price, 2)
        direct_ok = abs(direct_expected - rounded_sub) <= LINE_ITEM_TOLERANCE

        packaging_ok = False
        if not direct_ok and item.total_units is not None and item.box_quantity is not None:
            units_expected = round(item.total_units * item.unit_price, 2)
            boxes_expected = round(item.box_quantity * item.unit_price, 2)
            packaging_ok = (
                abs(units_expected - rounded_sub) <= LINE_ITEM_TOLERANCE
                or abs(boxes_expected - rounded_sub) <= LINE_ITEM_TOLERANCE
            )

        if not direct_ok and not packaging_ok:
            issues.append(
                ValidationIssue(
                    code="LINE_ITEM_MATH_ERROR",
                    severity=IssueSeverity.CRITICAL,
                    field=f"line_items[{idx}].subtotal",
                    message=(
                        f"Line item {idx} ('{item.description}') arithmetic mismatch: "
                        f"qty={item.quantity} * unit_price={item.unit_price:.2f} "
                        f"!= subtotal={item.subtotal:.2f}."
                    ),
                    recoverable=True,
                )
            )

    # 7. Invoice total vs. sum of line-item subtotals
    if extracted.line_items and extracted.total_amount is not None:
        items_sum = round(sum(item.subtotal for item in extracted.line_items), 2)
        total_rounded = round(extracted.total_amount, 2)
        if abs(items_sum - total_rounded) > TOTAL_TOLERANCE:
            issues.append(
                ValidationIssue(
                    code="TOTAL_MISMATCH",
                    severity=IssueSeverity.CRITICAL,
                    field="total_amount",
                    message=(
                        f"Line items sum ({items_sum:.2f}) does not match "
                        f"document total ({total_rounded:.2f})."
                    ),
                    recoverable=True,
                )
            )

    # 8. Reference vendor & contractual checks (only if CNPJ is valid)
    if cnpj_valid:
        if vendor_ref is None:
            issues.append(
                ValidationIssue(
                    code="VENDOR_NOT_IN_REFERENCE",
                    severity=IssueSeverity.CRITICAL,
                    field="vendor_cnpj",
                    message=f"Vendor CNPJ '{cnpj_digits}' was not found in reference vendor master.",
                    recoverable=False,
                )
            )
        else:
            if vendor_ref.status.strip().lower() != "active":
                issues.append(
                    ValidationIssue(
                        code="INACTIVE_CONTRACT",
                        severity=IssueSeverity.CRITICAL,
                        field="vendor_cnpj",
                        message=(
                            f"Vendor '{vendor_ref.vendor_name}' contract status is "
                            f"'{vendor_ref.status}' (expected 'active')."
                        ),
                        recoverable=False,
                    )
                )
            if (
                extracted.total_amount is not None
                and extracted.total_amount > vendor_ref.auto_approve_limit_brl
            ):
                issues.append(
                    ValidationIssue(
                        code="EXCEEDS_CONTRACT_CEILING",
                        severity=IssueSeverity.CRITICAL,
                        field="total_amount",
                        message=(
                            f"Total amount ({extracted.total_amount:.2f}) exceeds "
                            f"vendor auto-approve limit ({vendor_ref.auto_approve_limit_brl:.2f})."
                        ),
                        recoverable=False,
                    )
                )

    # 9. SKU catalog check (when catalog was provided)
    if catalog_checked:
        for idx, item in enumerate(extracted.line_items):
            if item.matched_catalog_sku is None:
                sku_label = item.sku or "<missing>"
                issues.append(
                    ValidationIssue(
                        code="SKU_NOT_IN_CATALOG",
                        severity=IssueSeverity.CRITICAL,
                        field=f"line_items[{idx}].sku",
                        message=(
                            f"Line item {idx} SKU '{sku_label}' ('{item.description}') "
                            f"was not found in reference SKU catalog."
                        ),
                        recoverable=False,
                    )
                )

    return issues
