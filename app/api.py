"""FastAPI REST API and Jinja2/HTMX HITL Web Review UI."""

from __future__ import annotations

import os
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from app.exporter import export_erp_csv, export_erp_xlsx
from app.extractor import DocumentExtractor, build_extractor
from app.pdf_loader import load_pdf
from app.reconciler import load_reference_catalog, load_reference_vendors
from app.schemas import (
    BatchDispatchPayload,
    DocumentInput,
    ERPBatch,
    HumanReviewPayload,
    MappingHints,
    MetricsSummary,
    ReferenceSKU,
    ReferenceVendor,
    RoutingDecision,
    TriageResult,
)
from app.store import TriageStore
from app.workflow import DocumentTriageAgent, review_decision

load_dotenv()

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_VENDORS_PATH = ROOT_DIR / "data" / "reference_vendors.csv"
DEFAULT_CATALOG_PATH = ROOT_DIR / "data" / "reference_catalog.xlsx"
TEMPLATES_DIR = ROOT_DIR / "templates"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


def _load_uploaded_reference(
    upload: UploadFile | None,
    raw_bytes: bytes | None,
    loader: Any,
    fallback: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if upload is None or not upload.filename or not raw_bytes:
        return fallback

    suffix = Path(upload.filename).suffix.lower()
    if suffix not in (".csv", ".xlsx"):
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported reference sheet format '{suffix}'. Expected .csv or .xlsx.",
        )
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(raw_bytes)
        tmp_path = Path(tmp.name)
    try:
        return loader(tmp_path)
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Failed to parse reference sheet '{upload.filename}': {exc}",
        ) from exc
    finally:
        tmp_path.unlink(missing_ok=True)


def _build_mapping_hints(
    qty_column_hint: str | None = None,
    pack_size_column_hint: str | None = None,
    price_column_hint: str | None = None,
    sku_column_hint: str | None = None,
    qty_unit_hint: str | None = None,
    notes: str = "",
) -> MappingHints | None:
    clean_qty = (qty_column_hint or "").strip() or None
    clean_pack = (pack_size_column_hint or "").strip() or None
    clean_price = (price_column_hint or "").strip() or None
    clean_sku = (sku_column_hint or "").strip() or None
    clean_unit = (qty_unit_hint or "").strip().lower() or None
    if clean_unit not in ("unit", "box"):
        clean_unit = None
    clean_notes = (notes or "").strip()

    if not any((clean_qty, clean_pack, clean_price, clean_sku, clean_unit, clean_notes)):
        return None
    return MappingHints(
        qty_column_hint=clean_qty,
        pack_size_column_hint=clean_pack,
        price_column_hint=clean_price,
        sku_column_hint=clean_sku,
        qty_unit_hint=clean_unit,  # type: ignore[arg-type]
        notes=clean_notes,
    )


def _format_fallback_text(record: TriageResult) -> str:
    ext = record.extracted
    lines = [
        f"--- {ext.document_type} ({record.filename}) ---",
        f"FORNECEDOR: {ext.vendor_name or 'N/A'}",
        f"CNPJ: {ext.vendor_cnpj or 'N/A'}",
        f"NUMERO: {ext.invoice_number or 'N/A'}",
        f"DATA DE EMISSAO: {ext.issue_date or 'N/A'}",
        f"CENTRO DE CUSTO: {ext.cost_center or 'N/A'}",
        "",
        "ITENS EXTRAIDOS:",
    ]
    if ext.line_items:
        for idx, item in enumerate(ext.line_items, start=1):
            lines.append(
                f"  {idx:02d} | {item.sku or '-'} | {item.description} "
                f"| Qtd: {item.quantity} | Unit: R$ {item.unit_price:,.2f} "
                f"| Sub: R$ {item.subtotal:,.2f}"
            )
    else:
        lines.append("  (nenhum item extraido)")
    total_str = f"R$ {ext.total_amount:,.2f}" if ext.total_amount is not None else "N/A"
    lines.append("")
    lines.append(f"VALOR TOTAL: {total_str}")
    return "\n".join(lines)


def create_app(
    db_path: Path | str | None = None,
    vendors_path: Path | str | None = None,
    catalog_path: Path | str | None = None,
    provider: str | None = None,
    extractor: DocumentExtractor | None = None,
    reference_date: date | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    resolved_db = Path(db_path) if db_path is not None else Path(os.getenv("TRIAGE_DB_PATH", "triage.db"))
    resolved_vendors = Path(vendors_path) if vendors_path is not None else DEFAULT_VENDORS_PATH
    resolved_catalog = Path(catalog_path) if catalog_path is not None else DEFAULT_CATALOG_PATH

    store = TriageStore(resolved_db)
    default_vendors: dict[str, ReferenceVendor] = load_reference_vendors(resolved_vendors)
    default_catalog: dict[str, ReferenceSKU] | None = (
        load_reference_catalog(resolved_catalog) if resolved_catalog.exists() else None
    )
    active_extractor = extractor or build_extractor(provider or os.getenv("EXTRACTOR_PROVIDER", "auto"))

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    raw_texts: dict[str, str] = {}
    pdf_blobs: dict[str, bytes] = {}

    api = FastAPI(
        title="Agentic Document Triage & ERP Reconciliation API",
        version="1.0.0",
        description=(
            "Production-oriented document triage, deterministic cross-referencing, "
            "compliance validation, HITL review queue, and ERP CSV/XLSX export."
        ),
    )
    api.state.store = store
    api.state.vendors = default_vendors
    api.state.catalog = default_catalog
    api.state.extractor = active_extractor
    api.state.raw_texts = raw_texts
    api.state.pdf_blobs = pdf_blobs

    def _run_upload_triage(
        pdf_filename: str,
        pdf_bytes: bytes,
        vendors: dict[str, ReferenceVendor],
        catalog: dict[str, ReferenceSKU] | None,
        hints: MappingHints | None,
        source_channel: str,
    ) -> TriageResult:
        if len(pdf_bytes) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=422,
                detail=f"PDF exceeds maximum size limit of {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.",
            )
        if not pdf_filename.lower().endswith(".pdf") and not pdf_bytes.lstrip().startswith(b"%PDF"):
            raise HTTPException(
                status_code=422,
                detail="Uploaded file must be a valid PDF document.",
            )
        try:
            raw_text, file_hash = load_pdf(pdf_bytes)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        doc = DocumentInput(
            filename=pdf_filename,
            file_hash=file_hash,
            raw_text=raw_text,
            source_channel=source_channel,
            mapping_hints=hints,
        )
        agent = DocumentTriageAgent(
            extractor=active_extractor,
            vendors=vendors,
            catalog=catalog,
            max_retries=1,
            store=store,
            reference_date=reference_date,
        )
        try:
            result = agent.triage(doc)
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        raw_texts[result.doc_id] = raw_text
        pdf_blobs[result.doc_id] = pdf_bytes
        return result

    # ------------------------------------------------------------------
    # REST API Endpoints
    # ------------------------------------------------------------------

    @api.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "provider": active_extractor.provider_name}

    @api.post("/triage/upload", response_model=TriageResult)
    async def triage_upload(
        file: UploadFile = File(...),
        vendors_file: UploadFile | None = File(None),
        catalog_file: UploadFile | None = File(None),
        qty_column_hint: str | None = Form(None),
        pack_size_column_hint: str | None = Form(None),
        price_column_hint: str | None = Form(None),
        sku_column_hint: str | None = Form(None),
        qty_unit_hint: str | None = Form(None),
        notes: str = Form(""),
    ) -> TriageResult:
        pdf_bytes = await file.read()
        vendors_bytes = await vendors_file.read() if vendors_file is not None else None
        catalog_bytes = await catalog_file.read() if catalog_file is not None else None

        vendors = _load_uploaded_reference(
            vendors_file, vendors_bytes, load_reference_vendors, default_vendors
        )
        assert vendors is not None
        catalog = _load_uploaded_reference(
            catalog_file, catalog_bytes, load_reference_catalog, default_catalog
        )
        hints = _build_mapping_hints(
            qty_column_hint=qty_column_hint,
            pack_size_column_hint=pack_size_column_hint,
            price_column_hint=price_column_hint,
            sku_column_hint=sku_column_hint,
            qty_unit_hint=qty_unit_hint,
            notes=notes,
        )
        return _run_upload_triage(
            pdf_filename=file.filename or "upload.pdf",
            pdf_bytes=pdf_bytes,
            vendors=vendors,
            catalog=catalog,
            hints=hints,
            source_channel="api_upload",
        )

    @api.post("/triage", response_model=TriageResult)
    def triage_json(doc: DocumentInput) -> TriageResult:
        agent = DocumentTriageAgent(
            extractor=active_extractor,
            vendors=default_vendors,
            catalog=default_catalog,
            max_retries=1,
            store=store,
            reference_date=reference_date,
        )
        result = agent.triage(doc)
        raw_texts[result.doc_id] = doc.raw_text
        return result

    @api.get("/records", response_model=list[TriageResult])
    def list_records() -> list[TriageResult]:
        return store.list_all()

    @api.get("/records/{doc_id}/pdf", include_in_schema=False)
    def get_record_pdf(doc_id: str) -> Response:
        blob = pdf_blobs.get(doc_id)
        if blob is None:
            raise HTTPException(status_code=404, detail="PDF preview not available for this record.")
        return Response(
            content=blob,
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="{doc_id}.pdf"'},
        )

    @api.get("/review-queue", response_model=list[TriageResult])
    def list_review_queue() -> list[TriageResult]:
        return store.list_review_queue()

    @api.post("/review-queue/{doc_id}/decision", response_model=TriageResult)
    def submit_review_decision(doc_id: str, payload: HumanReviewPayload) -> TriageResult:
        record = store.get(doc_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"Document '{doc_id}' not found.")

        target_inv = (
            payload.corrected_invoice_number
            if payload.corrected_invoice_number is not None
            else record.extracted.invoice_number
        )
        existing_dup_id = store.find_duplicate(
            vendor_cnpj=record.extracted.vendor_cnpj,
            invoice_number=target_inv,
            file_hash=record.file_hash,
            exclude_doc_id=doc_id,
        )

        try:
            updated = review_decision(
                record,
                payload,
                vendors=default_vendors,
                catalog=default_catalog,
                existing_duplicate_id=existing_dup_id,
                reference_date=reference_date,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        return store.update_record(updated)

    @api.get("/export/erp.csv")
    def download_erp_csv() -> Response:
        records = list(reversed(store.list_all()))
        csv_body = export_erp_csv(records)
        return Response(
            content=csv_body,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="erp_export.csv"'},
        )

    @api.get("/export/erp.xlsx")
    def download_erp_xlsx() -> Response:
        records = list(reversed(store.list_all()))
        xlsx_bytes = export_erp_xlsx(records)
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="erp_export.xlsx"'},
        )

    @api.get("/metrics", response_model=MetricsSummary)
    def get_metrics() -> MetricsSummary:
        return store.metrics()

    @api.get("/batches", response_model=list[ERPBatch])
    def list_batches() -> list[ERPBatch]:
        return store.list_batches()

    @api.post("/batches/dispatch", response_model=ERPBatch)
    def dispatch_batch(payload: BatchDispatchPayload) -> ERPBatch:
        try:
            return store.dispatch_erp_batch(
                dispatched_by=payload.dispatched_by,
                notes=payload.notes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @api.get("/batches/{batch_id}/erp.csv")
    def download_batch_erp_csv(batch_id: str) -> Response:
        batch = store.get_batch(batch_id)
        if batch is None:
            raise HTTPException(status_code=404, detail=f"Batch '{batch_id}' not found.")
        records = store.get_batch_records(batch_id)
        return Response(
            content=export_erp_csv(records),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{batch_id}.csv"'},
        )

    @api.get("/batches/{batch_id}/erp.xlsx")
    def download_batch_erp_xlsx(batch_id: str) -> Response:
        batch = store.get_batch(batch_id)
        if batch is None:
            raise HTTPException(status_code=404, detail=f"Batch '{batch_id}' not found.")
        records = store.get_batch_records(batch_id)
        return Response(
            content=export_erp_xlsx(records),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{batch_id}.xlsx"'},
        )

    # ------------------------------------------------------------------
    # Mini-UI Web Routes (Jinja2 + HTMX)
    # ------------------------------------------------------------------

    def _build_queue_context(
        step: str | None = None,
        tab: str | None = None,
        history_filter: str = "exported",
        flash_message: str = "",
        error_message: str = "",
    ) -> dict[str, Any]:
        metrics = store.metrics()
        pending_records = store.list_review_queue()
        ready_records = store.list_ready_for_erp()
        exported_records = store.list_exported()
        rejected_records = store.list_rejected()
        all_records = store.list_all()
        batches = store.list_batches()

        # Resolve active step (supporting legacy ?tab= query param for compatibility)
        resolved_step = step
        resolved_filter = history_filter
        if not resolved_step and tab:
            if tab == "pending":
                resolved_step = "review"
            elif tab == "ready":
                resolved_step = "dispatch"
            elif tab in ("exported", "rejected", "all"):
                resolved_step = "history"
                resolved_filter = tab

        if resolved_step not in ("upload", "review", "dispatch", "history"):
            if metrics.total_processed == 0:
                resolved_step = "upload"
            elif pending_records:
                resolved_step = "review"
            elif ready_records:
                resolved_step = "dispatch"
            else:
                resolved_step = "history"

        if resolved_filter not in ("batches", "exported", "rejected", "all"):
            resolved_filter = "batches"

        if resolved_step == "review":
            shown_records = pending_records
        elif resolved_step == "dispatch":
            shown_records = ready_records
        elif resolved_step == "history":
            if resolved_filter == "rejected":
                shown_records = rejected_records
            elif resolved_filter == "all":
                shown_records = all_records
            else:
                shown_records = exported_records
        else:
            shown_records = []

        ready_total_brl = round(
            sum(r.extracted.total_amount or 0.0 for r in ready_records),
            2,
        )
        ready_items_count = sum(
            max(1, len(r.extracted.line_items)) for r in ready_records
        )
        return {
            "provider": active_extractor.provider_name,
            "metrics": metrics,
            "records": shown_records,
            "active_step": resolved_step,
            "history_filter": resolved_filter,
            "pending_count": len(pending_records),
            "ready_count": len(ready_records),
            "ready_items_count": ready_items_count,
            "exported_count": len(exported_records),
            "rejected_count": len(rejected_records),
            "all_count": len(all_records),
            "batches_count": len(batches),
            "ready_total_brl": ready_total_brl,
            "batches": batches,
            "flash_message": flash_message,
            "error_message": error_message,
        }

    @api.get("/", response_class=HTMLResponse, include_in_schema=False)
    @api.get("/ui/queue", response_class=HTMLResponse, include_in_schema=False)
    def ui_queue(
        request: Request,
        step: str | None = None,
        tab: str | None = None,
        filter: str = "batches",
        msg: str = "",
    ) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request,
            name="queue.html",
            context=_build_queue_context(
                step=step,
                tab=tab,
                history_filter=filter,
                flash_message=msg,
            ),
        )

    @api.post("/ui/upload", response_class=HTMLResponse, include_in_schema=False)
    async def ui_upload(
        request: Request,
        files: list[UploadFile] = File(...),
        vendors_file: UploadFile | None = File(None),
        catalog_file: UploadFile | None = File(None),
        qty_column_hint: str | None = Form(None),
        pack_size_column_hint: str | None = Form(None),
        qty_unit_hint: str | None = Form(None),
    ) -> Response:
        try:
            vendors_bytes = await vendors_file.read() if vendors_file is not None else None
            catalog_bytes = await catalog_file.read() if catalog_file is not None else None

            vendors = _load_uploaded_reference(
                vendors_file, vendors_bytes, load_reference_vendors, default_vendors
            )
            assert vendors is not None
            catalog = _load_uploaded_reference(
                catalog_file, catalog_bytes, load_reference_catalog, default_catalog
            )
            hints = _build_mapping_hints(
                qty_column_hint=qty_column_hint,
                pack_size_column_hint=pack_size_column_hint,
                qty_unit_hint=qty_unit_hint,
            )

            valid_uploads = [f for f in files if f and f.filename]
            if not valid_uploads:
                raise HTTPException(status_code=422, detail="Selecione ao menos um arquivo PDF.")

            results: list[TriageResult] = []
            for upload in valid_uploads:
                pdf_bytes = await upload.read()
                results.append(
                    _run_upload_triage(
                        pdf_filename=upload.filename or "upload.pdf",
                        pdf_bytes=pdf_bytes,
                        vendors=vendors,
                        catalog=catalog,
                        hints=hints,
                        source_channel="web_ui",
                    )
                )
        except HTTPException as exc:
            return templates.TemplateResponse(
                request=request,
                name="queue.html",
                status_code=exc.status_code,
                context=_build_queue_context(step="upload", error_message=str(exc.detail)),
            )

        if len(results) == 1 and results[0].decision == RoutingDecision.NEEDS_HUMAN_REVIEW:
            return RedirectResponse(url=f"/ui/review/{results[0].doc_id}", status_code=303)

        auto_n = sum(1 for r in results if r.decision == RoutingDecision.AUTO_APPROVED)
        hitl_n = sum(1 for r in results if r.decision == RoutingDecision.NEEDS_HUMAN_REVIEW)
        rej_n = sum(1 for r in results if r.decision == RoutingDecision.REJECTED)
        target_step = "review" if hitl_n > 0 else ("dispatch" if auto_n > 0 else "history")
        summary_msg = (
            f"{len(results)} PDF(s) processado(s): {auto_n} pronto(s) p/ ERP, "
            f"{hitl_n} pendente(s) HITL, {rej_n} rejeitado(s)"
        )
        return RedirectResponse(
            url=f"/ui/queue?step={target_step}&msg={summary_msg}",
            status_code=303,
        )

    @api.post("/ui/batches/dispatch", response_class=HTMLResponse, include_in_schema=False)
    def ui_dispatch_batch(
        request: Request,
        dispatched_by: str = Form(...),
        notes: str = Form(""),
    ) -> Response:
        try:
            batch = store.dispatch_erp_batch(dispatched_by=dispatched_by, notes=notes)
        except ValueError as exc:
            return templates.TemplateResponse(
                request=request,
                name="queue.html",
                status_code=422,
                context=_build_queue_context(step="dispatch", error_message=str(exc)),
            )
        return RedirectResponse(
            url=(
                f"/ui/queue?step=history&msg=Lote+{batch.batch_id}+enviado+ao+ERP+"
                f"({batch.doc_count}+docs,+R$+{batch.total_amount_brl:.2f})"
            ),
            status_code=303,
        )

    @api.get("/ui/review/{doc_id}", response_class=HTMLResponse, include_in_schema=False)
    def ui_review(request: Request, doc_id: str) -> HTMLResponse:
        record = store.get(doc_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"Document '{doc_id}' not found.")

        source_text = raw_texts.get(doc_id) or _format_fallback_text(record)
        items_sum = round(sum(item.subtotal for item in record.extracted.line_items), 2)
        base_ctx = _build_queue_context(step="review")
        return templates.TemplateResponse(
            request=request,
            name="review.html",
            context={
                **base_ctx,
                "record": record,
                "source_text": source_text,
                "items_sum": items_sum,
                "has_pdf_preview": doc_id in pdf_blobs,
                "error_message": "",
            },
        )

    @api.post("/ui/review/{doc_id}/decision", response_class=HTMLResponse, include_in_schema=False)
    async def ui_review_decision(request: Request, doc_id: str) -> Response:
        record = store.get(doc_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"Document '{doc_id}' not found.")

        form = await request.form()
        action = str(form.get("action") or "approve")
        reviewer = str(form.get("reviewer") or "").strip()
        notes = str(form.get("notes") or "").strip()

        raw_total = str(form.get("corrected_total") or "").strip()
        corrected_total: float | None = None
        if raw_total:
            try:
                corrected_total = float(raw_total.replace(",", "."))
            except ValueError:
                corrected_total = None

        corrected_cc = str(form.get("corrected_cost_center") or "").strip() or None
        corrected_inv = str(form.get("corrected_invoice_number") or "").strip() or None

        corrected_skus: dict[int, str] = {}
        for key, val in form.items():
            if key.startswith("sku_"):
                try:
                    idx = int(key.split("_", 1)[1])
                except ValueError:
                    continue
                val_str = str(val).strip()
                if val_str:
                    corrected_skus[idx] = val_str

        try:
            payload = HumanReviewPayload(
                action=action,  # type: ignore[arg-type]
                reviewer=reviewer,
                notes=notes,
                corrected_total=corrected_total,
                corrected_cost_center=corrected_cc,
                corrected_invoice_number=corrected_inv,
                corrected_item_skus=corrected_skus or None,
            )
            existing_dup_id = store.find_duplicate(
                vendor_cnpj=record.extracted.vendor_cnpj,
                invoice_number=corrected_inv or record.extracted.invoice_number,
                file_hash=record.file_hash,
                exclude_doc_id=doc_id,
            )
            updated = review_decision(
                record,
                payload,
                vendors=default_vendors,
                catalog=default_catalog,
                existing_duplicate_id=existing_dup_id,
                reference_date=reference_date,
            )
            store.update_record(updated)
        except Exception as exc:
            source_text = raw_texts.get(doc_id) or _format_fallback_text(record)
            items_sum = round(sum(item.subtotal for item in record.extracted.line_items), 2)
            base_ctx = _build_queue_context(step="review")
            return templates.TemplateResponse(
                request=request,
                name="review.html",
                status_code=422,
                context={
                    **base_ctx,
                    "record": record,
                    "source_text": source_text,
                    "items_sum": items_sum,
                    "has_pdf_preview": doc_id in pdf_blobs,
                    "error_message": str(exc),
                },
            )

        remaining_pending = store.list_review_queue()
        if remaining_pending:
            return RedirectResponse(
                url=f"/ui/review/{remaining_pending[0].doc_id}",
                status_code=303,
            )

        ready_now = store.list_ready_for_erp()
        next_step = "dispatch" if ready_now else "history"
        return RedirectResponse(
            url=f"/ui/queue?step={next_step}&msg=Revisao+concluida+({action})+para+{record.filename}",
            status_code=303,
        )

    return api


app = create_app()
