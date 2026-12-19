"""100% deterministic normalization for extracted invoice data.

Runs outside the LLM loop: strips strings, normalizes CNPJs and dates,
populates default cost centers from active reference vendors, and computes
deterministic box/unit packaging quantities.
"""

from __future__ import annotations

import re
from datetime import date

from app.schemas import (
    ExtractedInvoice,
    LineItem,
    MappingHints,
    ReferenceSKU,
    ReferenceVendor,
)

_BR_DATE_RE = re.compile(r"^(\d{2})[/.-](\d{2})[/.-](\d{4})$")
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")

_BOX_UNITS = {"CX", "CAIXA", "CAIXAS", "BOX", "BOXES", "FD", "FARDO", "FARDOS", "PCT", "PACOTE"}
_SINGLE_UNITS = {"UN", "UNID", "UNIDADE", "UNIDADES", "UNIT", "UNITS", "PC", "PCA", "RESMA"}


def normalize_cnpj(cnpj: str) -> str:
    """Strip all non-digit characters from a CNPJ string."""
    return re.sub(r"\D", "", cnpj or "")


def normalize_date(value: str) -> str:
    """Normalize DD/MM/YYYY (or DD-MM-YYYY / DD.MM.YYYY) to YYYY-MM-DD.

    If the input is already a valid ISO date, it is returned normalized.
    If the input is invalid or represents a non-existent calendar date
    (e.g. 30/02/2025 or 2025-02-30), the stripped original string is preserved
    so downstream validation flags ``INVALID_DATE_FORMAT``.
    """
    cleaned = value.strip()
    if not cleaned:
        return cleaned

    iso_match = _ISO_DATE_RE.match(cleaned)
    if iso_match:
        year, month, day = map(int, iso_match.groups())
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return cleaned

    br_match = _BR_DATE_RE.match(cleaned)
    if br_match:
        day, month, year = map(int, br_match.groups())
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return cleaned

    return cleaned


def _clean_optional_str(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _normalize_line_item(
    item: LineItem,
    catalog: dict[str, ReferenceSKU] | None = None,
    mapping_hints: MappingHints | None = None,
) -> LineItem:
    sku = _clean_optional_str(item.sku)
    if sku is not None:
        sku = sku.upper()

    matched_sku = _clean_optional_str(item.matched_catalog_sku)
    if matched_sku is not None:
        matched_sku = matched_sku.upper()

    uom = _clean_optional_str(item.unit_of_measure)
    if uom is not None:
        uom = uom.upper()

    units_per_pack = item.units_per_pack
    catalog_entry: ReferenceSKU | None = None
    if catalog:
        lookup_key = matched_sku or sku
        if lookup_key and lookup_key in catalog:
            catalog_entry = catalog[lookup_key]
            if units_per_pack is None and catalog_entry.units_per_pack > 1:
                units_per_pack = catalog_entry.units_per_pack
            if uom is None:
                uom = catalog_entry.unit.strip().upper()

    # Determine whether item.quantity is expressed in boxes or individual units.
    qty_mode: str | None = None
    if mapping_hints and mapping_hints.qty_unit_hint:
        qty_mode = mapping_hints.qty_unit_hint
    elif uom in _BOX_UNITS:
        qty_mode = "box"
    elif uom in _SINGLE_UNITS:
        qty_mode = "unit"

    box_quantity = item.box_quantity
    total_units = item.total_units

    if units_per_pack is not None and units_per_pack > 0:
        if qty_mode == "box":
            if box_quantity is None:
                box_quantity = round(item.quantity, 4)
            if total_units is None:
                total_units = round(box_quantity * units_per_pack, 4)
        elif qty_mode == "unit":
            if total_units is None:
                total_units = round(item.quantity, 4)
            if box_quantity is None:
                box_quantity = round(total_units / units_per_pack, 4)

    return item.model_copy(
        update={
            "sku": sku,
            "description": item.description.strip(),
            "unit_of_measure": uom,
            "units_per_pack": units_per_pack,
            "box_quantity": box_quantity,
            "total_units": total_units,
            "matched_catalog_sku": matched_sku,
        }
    )


def normalize_invoice(
    extracted: ExtractedInvoice,
    vendor_ref: ReferenceVendor | None = None,
    catalog: dict[str, ReferenceSKU] | None = None,
    mapping_hints: MappingHints | None = None,
) -> ExtractedInvoice:
    """Return a deterministically normalized copy of ``ExtractedInvoice``.

    - Trims string fields and converts blank strings to ``None`` where optional.
    - Normalizes ``vendor_cnpj`` to digits only.
    - Normalizes ``issue_date`` from ``DD/MM/YYYY`` to ``YYYY-MM-DD``.
    - Uppercases ``currency`` (defaulting to ``BRL``).
    - Fills ``cost_center`` with ``vendor_ref.default_cost_center`` when absent
      and the reference vendor has ``status == "active"``.
    - Computes ``box_quantity`` and ``total_units`` on line items deterministically
      when packaging metadata (``units_per_pack``, unit of measure, or hints) is present.
    """
    raw_cnpj = _clean_optional_str(extracted.vendor_cnpj)
    normalized_cnpj = normalize_cnpj(raw_cnpj) if raw_cnpj is not None else None
    if normalized_cnpj == "":
        normalized_cnpj = None

    raw_date = _clean_optional_str(extracted.issue_date)
    normalized_date = normalize_date(raw_date) if raw_date is not None else None

    cost_center = _clean_optional_str(extracted.cost_center)
    if (
        cost_center is None
        and vendor_ref is not None
        and vendor_ref.status.strip().lower() == "active"
        and vendor_ref.default_cost_center
    ):
        cost_center = vendor_ref.default_cost_center.strip() or None

    currency = (_clean_optional_str(extracted.currency) or "BRL").upper()
    document_type = _clean_optional_str(extracted.document_type) or "NF-e"

    normalized_items = [
        _normalize_line_item(item, catalog=catalog, mapping_hints=mapping_hints)
        for item in extracted.line_items
    ]

    return extracted.model_copy(
        update={
            "document_type": document_type,
            "invoice_number": _clean_optional_str(extracted.invoice_number),
            "vendor_name": _clean_optional_str(extracted.vendor_name),
            "vendor_cnpj": normalized_cnpj,
            "issue_date": normalized_date,
            "currency": currency,
            "cost_center": cost_center,
            "extractor_notes": extracted.extractor_notes.strip(),
            "line_items": normalized_items,
        }
    )
