"""100% deterministic reference sheet loading and cross-referencing.

Loads vendor master data and SKU catalogs from CSV or XLSX spreadsheets and
performs pure-Python joins against extracted invoices without delegating any
cross-referencing to an LLM.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import openpyxl

from app.normalizer import normalize_cnpj
from app.schemas import ExtractedInvoice, ReferenceSKU, ReferenceVendor


@dataclass(frozen=True)
class ReconciliationResult:
    """Output of deterministic vendor and SKU reconciliation."""

    extracted: ExtractedInvoice
    vendor: ReferenceVendor | None = None
    unmatched_item_indices: list[int] = field(default_factory=list)
    catalog_checked: bool = False


def _read_tabular_rows(path: Path) -> list[dict[str, Any]]:
    """Read rows from a ``.csv`` or ``.xlsx`` file into a list of dicts."""
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Reference file not found: {file_path}")

    suffix = file_path.suffix.lower()
    if suffix == ".csv":
        with file_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames:
                return []
            rows: list[dict[str, Any]] = []
            for raw_row in reader:
                cleaned = {
                    (k.strip() if k else ""): (v.strip() if isinstance(v, str) else v)
                    for k, v in raw_row.items()
                    if k is not None
                }
                if any(val not in (None, "") for val in cleaned.values()):
                    rows.append(cleaned)
            return rows

    if suffix == ".xlsx":
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        try:
            ws = wb.active
            if ws is None:
                return []
            iterator = ws.iter_rows(values_only=True)
            header_row = next(iterator, None)
            if not header_row:
                return []
            headers = [str(cell).strip() if cell is not None else "" for cell in header_row]
            rows = []
            for values in iterator:
                row_dict = {
                    headers[i]: (
                        values[i].strip() if isinstance(values[i], str) else values[i]
                    )
                    for i in range(min(len(headers), len(values)))
                    if headers[i]
                }
                if any(val not in (None, "") for val in row_dict.values()):
                    rows.append(row_dict)
            return rows
        finally:
            wb.close()

    raise ValueError(f"Unsupported reference file format '{suffix}'. Expected .csv or .xlsx.")


def load_reference_vendors(path: Path | str) -> dict[str, ReferenceVendor]:
    """Load vendor master data from a CSV or XLSX file keyed by normalized CNPJ."""
    rows = _read_tabular_rows(Path(path))
    required = {"vendor_cnpj", "vendor_name", "status", "auto_approve_limit_brl"}
    if rows and not required.issubset(rows[0].keys()):
        missing = sorted(required - set(rows[0].keys()))
        raise ValueError(f"Missing required vendor columns: {', '.join(missing)}")

    vendors: dict[str, ReferenceVendor] = {}
    for row in rows:
        raw_cnpj = str(row.get("vendor_cnpj") or "").strip()
        cnpj_key = normalize_cnpj(raw_cnpj)
        if not cnpj_key:
            continue

        default_cc = row.get("default_cost_center")
        default_cc_str = str(default_cc).strip() if default_cc not in (None, "") else None

        vendor = ReferenceVendor(
            vendor_cnpj=cnpj_key,
            vendor_name=str(row["vendor_name"]).strip(),
            status=str(row["status"]).strip().lower(),
            auto_approve_limit_brl=float(row["auto_approve_limit_brl"]),
            default_cost_center=default_cc_str,
        )
        vendors[cnpj_key] = vendor

    return vendors


def load_reference_catalog(path: Path | str) -> dict[str, ReferenceSKU]:
    """Load SKU catalog entries from a CSV or XLSX file keyed by uppercase SKU."""
    rows = _read_tabular_rows(Path(path))
    if rows and "sku" not in rows[0]:
        raise ValueError("Missing required catalog column: sku")

    catalog: dict[str, ReferenceSKU] = {}
    for row in rows:
        raw_sku = row.get("sku")
        if raw_sku in (None, ""):
            continue
        sku_key = str(raw_sku).strip().upper()
        if not sku_key:
            continue

        raw_pack = row.get("units_per_pack")
        units_per_pack = float(raw_pack) if raw_pack not in (None, "") else 1.0

        entry = ReferenceSKU(
            sku=sku_key,
            description=str(row.get("description") or "").strip(),
            unit=str(row.get("unit") or "UN").strip().upper(),
            units_per_pack=units_per_pack,
            category=str(row.get("category") or "").strip(),
        )
        catalog[sku_key] = entry

    return catalog


def reconcile_invoice(
    extracted: ExtractedInvoice,
    vendors: dict[str, ReferenceVendor],
    catalog: dict[str, ReferenceSKU] | None = None,
) -> ReconciliationResult:
    """Deterministically join an extracted invoice against vendor and SKU references."""
    vendor_ref: ReferenceVendor | None = None
    if extracted.vendor_cnpj:
        cnpj_key = normalize_cnpj(extracted.vendor_cnpj)
        vendor_ref = vendors.get(cnpj_key)

    if catalog is None:
        return ReconciliationResult(
            extracted=extracted,
            vendor=vendor_ref,
            unmatched_item_indices=[],
            catalog_checked=False,
        )

    reconciled_items = []
    unmatched_indices: list[int] = []

    for idx, item in enumerate(extracted.line_items):
        candidate_sku = item.sku.strip().upper() if item.sku else None
        catalog_entry = catalog.get(candidate_sku) if candidate_sku else None

        if catalog_entry is not None:
            updates: dict[str, Any] = {"matched_catalog_sku": catalog_entry.sku}
            if item.units_per_pack is None and catalog_entry.units_per_pack > 1:
                updates["units_per_pack"] = catalog_entry.units_per_pack
            reconciled_items.append(item.model_copy(update=updates))
        else:
            unmatched_indices.append(idx)
            reconciled_items.append(item.model_copy(update={"matched_catalog_sku": None}))

    updated_extracted = extracted.model_copy(update={"line_items": reconciled_items})
    return ReconciliationResult(
        extracted=updated_extracted,
        vendor=vendor_ref,
        unmatched_item_indices=unmatched_indices,
        catalog_checked=True,
    )
