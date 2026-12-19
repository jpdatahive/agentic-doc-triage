"""Batch CLI for document triage, SQLite persistence, and ERP CSV/XLSX export."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from dotenv import load_dotenv

from app.exporter import export_erp_csv, export_erp_xlsx
from app.extractor import build_extractor
from app.reconciler import load_reference_catalog, load_reference_vendors
from app.schemas import MappingHints, TriageResult
from app.store import TriageStore
from app.workflow import DocumentTriageAgent

load_dotenv()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description=(
            "Run batch PDF document triage with deterministic reconciliation, "
            "SQLite audit persistence, duplicate blocking, and ERP CSV/XLSX export."
        ),
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=Path("data/sample_pdfs"),
        help="Directory containing input PDF files (default: data/sample_pdfs).",
    )
    parser.add_argument(
        "--vendors",
        type=Path,
        default=Path("data/reference_vendors.csv"),
        help="Path to vendor master reference sheet (.csv or .xlsx).",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=Path("data/reference_catalog.xlsx"),
        help="Optional path to SKU catalog reference sheet (.csv or .xlsx).",
    )
    parser.add_argument(
        "--no-catalog",
        action="store_true",
        help="Disable SKU catalog cross-referencing.",
    )
    parser.add_argument(
        "--qty-col",
        type=str,
        default=None,
        help="Optional analyst mapping hint for the quantity column header (e.g. 'Qtd. Cx').",
    )
    parser.add_argument(
        "--pack-col",
        type=str,
        default=None,
        help="Optional analyst mapping hint for the units-per-pack column header (e.g. 'Un/Cx').",
    )
    parser.add_argument(
        "--provider",
        type=str,
        choices=("auto", "offline", "llm"),
        default="auto",
        help="Extraction provider: auto | offline | llm (default: auto).",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=1,
        help="Max bounded self-correction retries (0..2, default: 1).",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=Path(os.getenv("TRIAGE_DB_PATH", "triage.db")),
        help="SQLite database path (default: TRIAGE_DB_PATH or triage.db).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("outputs"),
        help="Directory where erp_export.csv and erp_export.xlsx will be written.",
    )
    return parser


def run_batch(
    input_dir: Path,
    vendors_path: Path,
    catalog_path: Path | None,
    db_path: Path,
    output_dir: Path,
    qty_col: str | None = None,
    pack_col: str | None = None,
    provider: str = "auto",
    max_retries: int = 1,
) -> tuple[list[TriageResult], Path, Path]:
    """Execute batch triage over all PDFs in ``input_dir`` and export ERP files."""
    if not input_dir.exists():
        raise FileNotFoundError(f"Input directory not found: {input_dir}")

    pdf_files = sorted(input_dir.glob("*.pdf"))
    vendors = load_reference_vendors(vendors_path)
    catalog = (
        load_reference_catalog(catalog_path)
        if catalog_path is not None and catalog_path.exists()
        else None
    )

    store = TriageStore(db_path)
    extractor = build_extractor(provider=provider)
    agent = DocumentTriageAgent(
        extractor=extractor,
        vendors=vendors,
        catalog=catalog,
        max_retries=max_retries,
        store=store,
    )

    hints = (
        MappingHints(qty_column_hint=qty_col, pack_size_column_hint=pack_col)
        if (qty_col or pack_col)
        else None
    )

    batch_results: list[TriageResult] = []
    for pdf_path in pdf_files:
        result = agent.triage_pdf(
            pdf_path,
            filename=pdf_path.name,
            mapping_hints=hints,
            source_channel="batch_cli",
        )
        batch_results.append(result)

    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / "erp_export.csv"
    xlsx_path = output_dir / "erp_export.xlsx"

    all_records = list(reversed(store.list_all()))
    csv_path.write_text(export_erp_csv(all_records), encoding="utf-8")
    xlsx_path.write_bytes(export_erp_xlsx(all_records))

    return batch_results, csv_path, xlsx_path


def _print_summary(
    batch_results: list[TriageResult],
    store: TriageStore,
    csv_path: Path,
    xlsx_path: Path,
) -> None:
    print("\n=== Batch Document Triage Results ===")
    for res in batch_results:
        issue_codes = ", ".join(i.code for i in res.issues) if res.issues else "none"
        dup_info = f" (dup_of={res.duplicate_of_doc_id})" if res.duplicate_of_doc_id else ""
        print(
            f"  - {res.filename:<42} | {res.decision.value:<18} "
            f"| retries={res.retries_used} | issues={issue_codes}{dup_info}"
        )

    metrics = store.metrics()
    print("\n=== Operational Summary ===")
    print(f"  Total processed     : {metrics.total_processed}")
    print(f"  Auto-approved       : {metrics.auto_approved} ({metrics.auto_approve_rate * 100:.1f}%)")
    print(f"  HITL queue (pending): {metrics.pending_review}")
    print(f"  Rejected            : {metrics.rejected}")
    print(f"  Duplicates blocked  : {metrics.duplicates_blocked}")
    print(f"  Avg latency (ms)    : {metrics.avg_latency_ms:.2f}")
    print(f"  Total LLM cost (USD): ${metrics.total_cost_usd:.6f}")
    print(f"\n  ERP CSV exported    : {csv_path}")
    print(f"  ERP XLSX exported   : {xlsx_path}\n")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    catalog_path = None if args.no_catalog else args.catalog
    batch_results, csv_path, xlsx_path = run_batch(
        input_dir=args.input_dir,
        vendors_path=args.vendors,
        catalog_path=catalog_path,
        db_path=args.db,
        output_dir=args.output_dir,
        qty_col=args.qty_col,
        pack_col=args.pack_col,
        provider=args.provider,
        max_retries=args.max_retries,
    )
    store = TriageStore(args.db)
    _print_summary(batch_results, store, csv_path, xlsx_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
