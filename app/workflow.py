"""Six-stage document triage orchestrator with bounded self-correction and HITL review."""

from __future__ import annotations

import time
from collections.abc import Mapping, Set as AbstractSet
from datetime import date
from pathlib import Path
from typing import Any

from app.extractor import DocumentExtractor
from app.normalizer import normalize_cnpj, normalize_invoice
from app.pdf_loader import load_pdf
from app.reconciler import reconcile_invoice
from app.schemas import (
    DocumentInput,
    ExtractedInvoice,
    HumanReviewPayload,
    IssueSeverity,
    MappingHints,
    ReferenceSKU,
    ReferenceVendor,
    RoutingDecision,
    StepTrace,
    TriageResult,
    ValidationIssue,
)
from app.validator import HARD_BLOCK_CODES, validate_invoice


def _elapsed_ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000.0, 2)


def _route(
    issues: list[ValidationIssue],
    retries_used: int = 0,
) -> tuple[RoutingDecision, str, str]:
    """Route strictly on deterministic compliance evidence (never LLM self-confidence)."""
    hard_blocks = [i for i in issues if i.code in HARD_BLOCK_CODES]
    if hard_blocks:
        codes = ", ".join(sorted({i.code for i in hard_blocks}))
        return (
            RoutingDecision.REJECTED,
            "rejected",
            f"Automatically rejected due to hard compliance block(s): {codes}.",
        )

    critical_issues = [i for i in issues if i.severity == IssueSeverity.CRITICAL]
    if critical_issues:
        codes = ", ".join(sorted({i.code for i in critical_issues}))
        retry_note = f" after {retries_used} self-correction retry" if retries_used else ""
        return (
            RoutingDecision.NEEDS_HUMAN_REVIEW,
            "pending",
            f"Routed to HITL review{retry_note} due to critical issue(s): {codes}.",
        )

    retry_note = f" (resolved after {retries_used} self-correction retry)" if retries_used else ""
    return (
        RoutingDecision.AUTO_APPROVED,
        "not_required",
        f"Auto-approved: all deterministic fiscal, arithmetic, and reference checks passed{retry_note}.",
    )


def _resolve_duplicate_doc_id(
    extracted: ExtractedInvoice,
    file_hash: str,
    doc_id: str,
    store: Any | None,
    existing_keys: AbstractSet[tuple[str, str]] | Mapping[tuple[str, str], str] | None,
    existing_hashes: AbstractSet[str] | Mapping[str, str] | None,
) -> str | None:
    if store is not None and hasattr(store, "find_duplicate"):
        dup_id = store.find_duplicate(
            vendor_cnpj=extracted.vendor_cnpj,
            invoice_number=extracted.invoice_number,
            file_hash=file_hash,
            exclude_doc_id=doc_id,
        )
        if dup_id:
            return str(dup_id)

    if file_hash and isinstance(existing_hashes, Mapping) and file_hash in existing_hashes:
        return str(existing_hashes[file_hash])

    if (
        extracted.vendor_cnpj
        and extracted.invoice_number
        and isinstance(existing_keys, Mapping)
    ):
        target = (normalize_cnpj(extracted.vendor_cnpj), extracted.invoice_number.strip())
        if target in existing_keys:
            return str(existing_keys[target])
        for (raw_cnpj, raw_inv), existing_id in existing_keys.items():
            if (normalize_cnpj(raw_cnpj), raw_inv.strip()) == target:
                return str(existing_id)

    return None


class DocumentTriageAgent:
    """Orchestrates ingest -> extract -> normalize -> reconcile/validate -> self_correct -> route -> persist."""

    def __init__(
        self,
        extractor: DocumentExtractor,
        vendors: dict[str, ReferenceVendor],
        catalog: dict[str, ReferenceSKU] | None = None,
        max_retries: int = 1,
        store: Any | None = None,
        reference_date: date | None = None,
    ) -> None:
        if not 0 <= max_retries <= 2:
            raise ValueError("max_retries must be between 0 and 2.")
        self.extractor = extractor
        self.vendors = vendors
        self.catalog = catalog
        self.max_retries = max_retries
        self.store = store
        self.reference_date = reference_date

    def _normalize_and_reconcile(
        self,
        extracted: ExtractedInvoice,
        mapping_hints: MappingHints | None,
        traces: list[StepTrace],
    ) -> tuple[ExtractedInvoice, ReferenceVendor | None, bool]:
        t0 = time.perf_counter()
        prelim_vendor = (
            self.vendors.get(normalize_cnpj(extracted.vendor_cnpj))
            if extracted.vendor_cnpj
            else None
        )
        normalized = normalize_invoice(
            extracted,
            vendor_ref=prelim_vendor,
            catalog=self.catalog,
            mapping_hints=mapping_hints,
        )
        traces.append(
            StepTrace(
                node="normalize",
                status="ok",
                latency_ms=_elapsed_ms(t0),
                detail=(
                    f"date={normalized.issue_date or 'None'}, "
                    f"cnpj={normalized.vendor_cnpj or 'None'}, "
                    f"cc={normalized.cost_center or 'None'}"
                ),
            )
        )

        rec = reconcile_invoice(normalized, vendors=self.vendors, catalog=self.catalog)
        # Re-run packaging normalization if catalog enriched units_per_pack on any line item
        final_extracted = normalize_invoice(
            rec.extracted,
            vendor_ref=rec.vendor,
            catalog=self.catalog,
            mapping_hints=mapping_hints,
        )
        return final_extracted, rec.vendor, rec.catalog_checked

    def triage(
        self,
        doc: DocumentInput,
        existing_keys: AbstractSet[tuple[str, str]] | Mapping[tuple[str, str], str] | None = None,
        existing_hashes: AbstractSet[str] | Mapping[str, str] | None = None,
    ) -> TriageResult:
        """Run the full triage workflow on an ingested ``DocumentInput``."""
        pipeline_start = time.perf_counter()
        traces: list[StepTrace] = []
        total_cost = 0.0

        # Stage 1: ingest
        t_ingest = time.perf_counter()
        traces.append(
            StepTrace(
                node="ingest",
                status="ok",
                latency_ms=_elapsed_ms(t_ingest),
                detail=f"filename={doc.filename}, chars={len(doc.raw_text)}",
            )
        )

        # Stage 2: extract
        t_extract = time.perf_counter()
        extracted = self.extractor.extract(doc)
        total_cost += extracted.estimated_cost_usd
        traces.append(
            StepTrace(
                node="extract",
                status="ok",
                latency_ms=_elapsed_ms(t_extract),
                detail=(
                    f"provider={self.extractor.provider_name}, "
                    f"items={len(extracted.line_items)}, total={extracted.total_amount}"
                ),
            )
        )

        # Stage 3 & 4: normalize -> reconcile & validate
        retries_used = 0
        duplicate_of_doc_id: str | None = None
        while True:
            extracted, vendor_ref, catalog_checked = self._normalize_and_reconcile(
                extracted,
                mapping_hints=doc.mapping_hints,
                traces=traces,
            )

            t_val = time.perf_counter()
            duplicate_of_doc_id = _resolve_duplicate_doc_id(
                extracted=extracted,
                file_hash=doc.file_hash,
                doc_id=doc.doc_id,
                store=self.store,
                existing_keys=existing_keys,
                existing_hashes=existing_hashes,
            )
            issues = validate_invoice(
                extracted,
                vendor_ref=vendor_ref,
                existing_keys=existing_keys,
                file_hash=doc.file_hash,
                existing_hashes=existing_hashes,
                reference_date=self.reference_date,
                catalog_checked=catalog_checked,
                duplicate_of_doc_id=duplicate_of_doc_id,
            )
            traces.append(
                StepTrace(
                    node="reconcile_and_validate",
                    status="ok" if not issues else "flagged",
                    latency_ms=_elapsed_ms(t_val),
                    detail=(
                        "0 issues"
                        if not issues
                        else f"{len(issues)} issue(s): {', '.join(i.code for i in issues)}"
                    ),
                )
            )

            # Stage 5: conditional bounded self_correct
            has_hard_block = any(i.code in HARD_BLOCK_CODES for i in issues)
            recoverable_issues = [i for i in issues if i.recoverable]

            if (
                retries_used < self.max_retries
                and recoverable_issues
                and not has_hard_block
            ):
                retries_used += 1
                t_retry = time.perf_counter()
                extracted = self.extractor.extract(
                    doc,
                    previous=extracted,
                    feedback=recoverable_issues,
                )
                total_cost += extracted.estimated_cost_usd
                traces.append(
                    StepTrace(
                        node="self_correct",
                        status="retry",
                        latency_ms=_elapsed_ms(t_retry),
                        detail=(
                            f"retry={retries_used}, targeted_issues="
                            f"{', '.join(i.code for i in recoverable_issues)}"
                        ),
                    )
                )
                continue
            break

        # Stage 6: hitl_router
        t_route = time.perf_counter()
        decision, human_status, decision_reason = _route(issues, retries_used=retries_used)
        traces.append(
            StepTrace(
                node="hitl_router",
                status="ok" if decision == RoutingDecision.AUTO_APPROVED else "flagged",
                latency_ms=_elapsed_ms(t_route),
                detail=f"decision={decision.value}, human_status={human_status}",
            )
        )

        result = TriageResult(
            doc_id=doc.doc_id,
            filename=doc.filename,
            file_hash=doc.file_hash,
            decision=decision,
            extracted=extracted,
            issues=issues,
            retries_used=retries_used,
            reconciled_vendor=vendor_ref,
            duplicate_of_doc_id=duplicate_of_doc_id,
            decision_reason=decision_reason,
            provider_used=self.extractor.provider_name,
            total_latency_ms=_elapsed_ms(pipeline_start),
            estimated_cost_usd=round(total_cost, 6),
            traces=traces,
            human_status=human_status,  # type: ignore[arg-type]
        )

        # Optional Stage 7: persist
        if self.store is not None and hasattr(self.store, "save"):
            t_persist = time.perf_counter()
            self.store.save(result)
            result.traces.append(
                StepTrace(
                    node="persist",
                    status="ok",
                    latency_ms=_elapsed_ms(t_persist),
                    detail=f"saved doc_id={result.doc_id}",
                )
            )
            result.total_latency_ms = _elapsed_ms(pipeline_start)
            self.store.save(result)

        return result

    def triage_pdf(
        self,
        path_or_bytes: Path | str | bytes,
        filename: str | None = None,
        mapping_hints: MappingHints | None = None,
        source_channel: str = "batch_upload",
        existing_keys: AbstractSet[tuple[str, str]] | Mapping[tuple[str, str], str] | None = None,
        existing_hashes: AbstractSet[str] | Mapping[str, str] | None = None,
    ) -> TriageResult:
        """Load a PDF file or bytes with pdfplumber and run the full triage workflow."""
        raw_text, file_hash = load_pdf(path_or_bytes)
        resolved_name = filename or (
            Path(path_or_bytes).name if isinstance(path_or_bytes, (str, Path)) else "upload.pdf"
        )
        doc = DocumentInput(
            filename=resolved_name,
            file_hash=file_hash,
            raw_text=raw_text,
            source_channel=source_channel,
            mapping_hints=mapping_hints,
        )
        return self.triage(
            doc,
            existing_keys=existing_keys,
            existing_hashes=existing_hashes,
        )


def review_decision(
    record: TriageResult,
    payload: HumanReviewPayload,
    vendors: dict[str, ReferenceVendor],
    catalog: dict[str, ReferenceSKU] | None = None,
    existing_duplicate_id: str | None = None,
    reference_date: date | None = None,
) -> TriageResult:
    """Apply an analyst's HITL review decision with deterministic re-validation.

    - ``action == "reject"`` transitions ``decision`` to ``REJECTED`` and ``human_status="rejected"``.
    - ``action == "approve"`` applies field corrections, re-normalizes, re-reconciles,
      and re-validates deterministically:
      * Hard blocks (``INVALID_CNPJ``, ``DUPLICATE_DOCUMENT``) cannot be overridden (raises ``ValueError``).
      * Remaining business/ceiling issues require explicit override justification (``len(notes) >= 5``).
    """
    t0 = time.perf_counter()
    traces = list(record.traces)

    if payload.action == "reject":
        traces.append(
            StepTrace(
                node="human_review",
                status="flagged",
                latency_ms=_elapsed_ms(t0),
                detail=f"rejected by {payload.reviewer}",
            )
        )
        reason = f"Rejected by reviewer {payload.reviewer}."
        if payload.notes.strip():
            reason = f"{reason} Notes: {payload.notes.strip()}"
        return record.model_copy(
            update={
                "decision": RoutingDecision.REJECTED,
                "human_status": "rejected",
                "human_reviewer": payload.reviewer,
                "human_notes": payload.notes.strip() or None,
                "decision_reason": reason,
                "traces": traces,
            }
        )

    # Apply analyst field corrections
    extracted_updates: dict[str, Any] = {}
    if payload.corrected_total is not None:
        extracted_updates["total_amount"] = payload.corrected_total
    if payload.corrected_cost_center is not None:
        extracted_updates["cost_center"] = payload.corrected_cost_center
    if payload.corrected_invoice_number is not None:
        extracted_updates["invoice_number"] = payload.corrected_invoice_number

    updated_items = list(record.extracted.line_items)
    if payload.corrected_item_skus:
        for idx, new_sku in payload.corrected_item_skus.items():
            if 0 <= idx < len(updated_items):
                updated_items[idx] = updated_items[idx].model_copy(
                    update={"sku": new_sku.strip().upper(), "matched_catalog_sku": None}
                )
        extracted_updates["line_items"] = updated_items

    edited = record.extracted.model_copy(update=extracted_updates)

    # Re-normalize, re-reconcile, and re-validate deterministically
    prelim_vendor = (
        vendors.get(normalize_cnpj(edited.vendor_cnpj)) if edited.vendor_cnpj else None
    )
    normalized = normalize_invoice(edited, vendor_ref=prelim_vendor, catalog=catalog)
    rec = reconcile_invoice(normalized, vendors=vendors, catalog=catalog)
    final_extracted = normalize_invoice(rec.extracted, vendor_ref=rec.vendor, catalog=catalog)

    dup_id = existing_duplicate_id or record.duplicate_of_doc_id
    revalidated_issues = validate_invoice(
        final_extracted,
        vendor_ref=rec.vendor,
        reference_date=reference_date,
        catalog_checked=rec.catalog_checked,
        duplicate_of_doc_id=dup_id,
    )

    hard_blocks = [i for i in revalidated_issues if i.code in HARD_BLOCK_CODES]
    if hard_blocks:
        codes = ", ".join(sorted({i.code for i in hard_blocks}))
        raise ValueError(
            f"Cannot approve document with hard compliance block(s): {codes}."
        )

    remaining_critical = [
        i for i in revalidated_issues if i.severity == IssueSeverity.CRITICAL
    ]
    notes_clean = payload.notes.strip()
    if remaining_critical and len(notes_clean) < 5:
        codes = ", ".join(sorted({i.code for i in remaining_critical}))
        raise ValueError(
            f"Override justification notes (at least 5 characters) are required to "
            f"approve with active issue(s): {codes}."
        )

    override_note = (
        f" (override for: {', '.join(sorted({i.code for i in remaining_critical}))})"
        if remaining_critical
        else " (all deterministic checks clean after corrections)"
    )
    traces.append(
        StepTrace(
            node="human_review",
            status="ok",
            latency_ms=_elapsed_ms(t0),
            detail=f"approved by {payload.reviewer}{override_note}",
        )
    )

    return record.model_copy(
        update={
            "extracted": final_extracted,
            "reconciled_vendor": rec.vendor,
            "issues": revalidated_issues,
            "human_status": "approved",
            "human_reviewer": payload.reviewer,
            "human_notes": notes_clean or None,
            "decision_reason": f"Approved by reviewer {payload.reviewer}{override_note}.",
            "traces": traces,
        }
    )
