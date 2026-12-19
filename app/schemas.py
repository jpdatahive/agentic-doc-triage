"""Pydantic v2 data contracts for the document triage pipeline."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


class RoutingDecision(str, Enum):
    """Deterministic routing outcome for a triaged document."""

    AUTO_APPROVED = "auto_approved"
    NEEDS_HUMAN_REVIEW = "needs_human_review"
    REJECTED = "rejected"


class IssueSeverity(str, Enum):
    """Severity level of a deterministic validation issue."""

    WARNING = "warning"
    CRITICAL = "critical"


class MappingHints(BaseModel):
    """Optional analyst-provided hints for vendor-specific PDF layouts."""

    qty_column_hint: str | None = None
    pack_size_column_hint: str | None = None
    price_column_hint: str | None = None
    sku_column_hint: str | None = None
    qty_unit_hint: Literal["unit", "box"] | None = None
    target_erp_unit: Literal["unit", "box"] | None = None
    notes: str = ""


class DocumentInput(BaseModel):
    """Normalized input payload entering the triage workflow."""

    doc_id: str = Field(default_factory=lambda: f"doc_{uuid4().hex[:12]}")
    filename: str = Field(min_length=1)
    file_hash: str = ""
    raw_text: str
    source_channel: str = "batch_upload"
    mapping_hints: MappingHints | None = None


class LineItem(BaseModel):
    """Single invoice or purchase-order line item."""

    sku: str | None = None
    description: str = Field(min_length=1)
    quantity: float = Field(gt=0)
    unit_of_measure: str | None = None
    units_per_pack: float | None = Field(default=None, gt=0)
    box_quantity: float | None = Field(default=None, gt=0)
    total_units: float | None = Field(default=None, gt=0)
    unit_price: float = Field(ge=0)
    subtotal: float = Field(ge=0)
    matched_catalog_sku: str | None = None


class ExtractedInvoice(BaseModel):
    """Structured document payload returned by an extractor."""

    document_type: str = "NF-e"
    invoice_number: str | None = None
    vendor_name: str | None = None
    vendor_cnpj: str | None = None
    issue_date: str | None = None
    currency: str = "BRL"
    line_items: list[LineItem] = Field(default_factory=list)
    total_amount: float | None = None
    cost_center: str | None = None
    extractor_notes: str = ""
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)

    @field_validator("document_type", mode="before")
    @classmethod
    def _default_document_type(cls, v: object) -> object:
        return "NF-e" if v is None or (isinstance(v, str) and not v.strip()) else v

    @field_validator("currency", mode="before")
    @classmethod
    def _default_currency(cls, v: object) -> object:
        return "BRL" if v is None or (isinstance(v, str) and not v.strip()) else v

    @field_validator("extractor_notes", mode="before")
    @classmethod
    def _default_extractor_notes(cls, v: object) -> object:
        return "" if v is None else v

    @field_validator("line_items", mode="before")
    @classmethod
    def _default_line_items(cls, v: object) -> object:
        return [] if v is None else v


class ReferenceVendor(BaseModel):
    """Vendor master record loaded from CSV/XLSX reference sheets."""

    vendor_cnpj: str = Field(min_length=1)
    vendor_name: str = Field(min_length=1)
    status: str = Field(min_length=1)
    auto_approve_limit_brl: float = Field(ge=0)
    default_cost_center: str | None = None


class ReferenceSKU(BaseModel):
    """ERP product/SKU catalog entry loaded from CSV/XLSX reference sheets."""

    sku: str = Field(min_length=1)
    description: str = ""
    unit: str = "UN"
    units_per_pack: float = Field(default=1.0, gt=0)
    category: str = ""


class ValidationIssue(BaseModel):
    """Single deterministic compliance, arithmetic, or reconciliation finding."""

    code: str = Field(min_length=1)
    severity: IssueSeverity
    field: str = Field(min_length=1)
    message: str = Field(min_length=1)
    recoverable: bool = False


class StepTrace(BaseModel):
    """Audit trail entry for a single pipeline stage."""

    node: str = Field(min_length=1)
    status: Literal["ok", "retry", "flagged", "error"]
    latency_ms: float = Field(ge=0.0)
    detail: str = ""
    timestamp: str = Field(default_factory=utc_now_iso)


class TriageResult(BaseModel):
    """Complete output of the triage pipeline for one document."""

    doc_id: str = Field(min_length=1)
    filename: str = Field(min_length=1)
    file_hash: str = ""
    decision: RoutingDecision
    extracted: ExtractedInvoice
    issues: list[ValidationIssue] = Field(default_factory=list)
    retries_used: int = Field(default=0, ge=0)
    reconciled_vendor: ReferenceVendor | None = None
    duplicate_of_doc_id: str | None = None
    decision_reason: str = Field(min_length=1)
    provider_used: str = Field(min_length=1)
    total_latency_ms: float = Field(default=0.0, ge=0.0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    traces: list[StepTrace] = Field(default_factory=list)
    human_status: Literal["not_required", "pending", "approved", "rejected"] = (
        "not_required"
    )
    human_reviewer: str | None = None
    human_notes: str | None = None
    erp_batch_id: str | None = None
    exported_at: str | None = None
    created_at: str = Field(default_factory=utc_now_iso)


class HumanReviewPayload(BaseModel):
    """Payload submitted by an analyst when reviewing a queued document."""

    action: Literal["approve", "reject"]
    reviewer: str = Field(min_length=2)
    notes: str = ""
    corrected_total: float | None = None
    corrected_cost_center: str | None = None
    corrected_invoice_number: str | None = None
    corrected_item_skus: dict[int, str] | None = None


class BatchDispatchPayload(BaseModel):
    """Payload to close and dispatch all ready-for-ERP records into a batch."""

    dispatched_by: str = Field(min_length=2)
    notes: str = ""


class ERPBatch(BaseModel):
    """Immutable audit record of a dispatched ERP export batch."""

    batch_id: str = Field(min_length=1)
    dispatched_by: str = Field(min_length=2)
    dispatched_at: str = Field(default_factory=utc_now_iso)
    notes: str = ""
    doc_ids: list[str] = Field(default_factory=list)
    doc_count: int = Field(default=0, ge=0)
    total_amount_brl: float = Field(default=0.0, ge=0.0)
    status: Literal["dispatched"] = "dispatched"


class MetricsSummary(BaseModel):
    """Aggregated operational and cost metrics across triaged documents."""

    total_processed: int = Field(default=0, ge=0)
    auto_approved: int = Field(default=0, ge=0)
    needs_human_review: int = Field(default=0, ge=0)
    rejected: int = Field(default=0, ge=0)
    duplicates_blocked: int = Field(default=0, ge=0)
    human_approved: int = Field(default=0, ge=0)
    pending_review: int = Field(default=0, ge=0)
    auto_approve_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    avg_latency_ms: float = Field(default=0.0, ge=0.0)
    total_cost_usd: float = Field(default=0.0, ge=0.0)
