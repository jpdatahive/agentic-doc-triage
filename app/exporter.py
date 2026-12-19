"""Standardized ERP exporter (CSV and XLSX, 1 row per line item)."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from app.schemas import RoutingDecision, TriageResult

ERP_COLUMNS: tuple[str, ...] = (
    "doc_id",
    "invoice_number",
    "document_type",
    "vendor_name",
    "vendor_cnpj",
    "issue_date",
    "cost_center",
    "currency",
    "item_index",
    "sku_extracted",
    "sku_erp",
    "item_description",
    "quantity",
    "unit_price",
    "item_subtotal",
    "doc_total_amount",
    "approval_mode",
    "reviewer",
)


def is_erp_eligible(record: TriageResult) -> bool:
    """Return True if a record is eligible for ERP export."""
    return (
        record.decision == RoutingDecision.AUTO_APPROVED
        or record.human_status == "approved"
    )


def build_erp_rows(records: Iterable[TriageResult]) -> list[dict[str, Any]]:
    """Expand eligible ``TriageResult`` records into 1-row-per-LineItem ERP dicts."""
    rows: list[dict[str, Any]] = []

    for record in records:
        if not is_erp_eligible(record):
            continue

        ext = record.extracted
        approval_mode = (
            "auto"
            if record.decision == RoutingDecision.AUTO_APPROVED
            else "human_approved"
        )
        reviewer = record.human_reviewer or ""
        doc_total = round(ext.total_amount, 2) if ext.total_amount is not None else 0.0

        base = {
            "doc_id": record.doc_id,
            "invoice_number": ext.invoice_number or "",
            "document_type": ext.document_type or "",
            "vendor_name": ext.vendor_name or "",
            "vendor_cnpj": ext.vendor_cnpj or "",
            "issue_date": ext.issue_date or "",
            "cost_center": ext.cost_center or "",
            "currency": ext.currency or "BRL",
            "doc_total_amount": doc_total,
            "approval_mode": approval_mode,
            "reviewer": reviewer,
        }

        if ext.line_items:
            for idx, item in enumerate(ext.line_items, start=1):
                rows.append(
                    {
                        **base,
                        "item_index": idx,
                        "sku_extracted": item.sku or "",
                        "sku_erp": item.matched_catalog_sku or "",
                        "item_description": item.description,
                        "quantity": item.quantity,
                        "unit_price": round(item.unit_price, 2),
                        "item_subtotal": round(item.subtotal, 2),
                    }
                )
        else:
            # Fallback: 1 synthetic summary row so an approved doc is never silently dropped
            summary_desc = (
                f"{ext.document_type} {ext.invoice_number or record.doc_id} (summary)"
            ).strip()
            rows.append(
                {
                    **base,
                    "item_index": 1,
                    "sku_extracted": "",
                    "sku_erp": "",
                    "item_description": summary_desc,
                    "quantity": 1,
                    "unit_price": doc_total,
                    "item_subtotal": doc_total,
                }
            )

    return rows


def export_erp_csv(records: Iterable[TriageResult]) -> str:
    """Render eligible records into a standardized ERP CSV string."""
    rows = build_erp_rows(records)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(ERP_COLUMNS), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def export_erp_xlsx(records: Iterable[TriageResult]) -> bytes:
    """Render eligible records into a standardized ERP XLSX workbook (bytes)."""
    rows = build_erp_rows(records)
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "erp_export"

    ws.append(list(ERP_COLUMNS))
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    for cell in ws[1]:
        cell.font = header_font
        cell.fill = header_fill

    for row in rows:
        ws.append([row[col] for col in ERP_COLUMNS])

    ws.freeze_panes = "A2"

    buffer = io.BytesIO()
    wb.save(buffer)
    wb.close()
    return buffer.getvalue()
