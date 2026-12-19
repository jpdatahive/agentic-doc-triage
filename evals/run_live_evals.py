"""Level 2 — On-demand Live LLM Eval Suite.

Runs real PDFs (structured + messy/unstructured) against a live OpenAI-compatible
LLM (Ollama local, Google Gemini free tier, Groq, OpenRouter) and reports:
  - field_accuracy (vendor_cnpj, invoice_number, total_amount)
  - routing_accuracy
  - false_auto_approve_rate
  - avg & p95 latency (ms)
  - estimated cost per 1,000 documents (USD)

Optionally compares against ``OfflineExtractor`` (``--compare-offline``) to measure
the exact extraction gain of an LLM on messy B2B layouts.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.extractor import DocumentExtractor, LLMExtractor, OfflineExtractor  # noqa: E402
from app.reconciler import load_reference_catalog, load_reference_vendors  # noqa: E402
from app.schemas import MappingHints, RoutingDecision  # noqa: E402
from app.store import TriageStore  # noqa: E402
from app.workflow import DocumentTriageAgent  # noqa: E402

DATASET_PATH = ROOT_DIR / "evals" / "golden_dataset.json"
VENDORS_PATH = ROOT_DIR / "data" / "reference_vendors.csv"
CATALOG_PATH = ROOT_DIR / "data" / "reference_catalog.xlsx"


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return round(ordered[idx], 2)


def _evaluate_extractor(
    extractor: DocumentExtractor,
    cases: list[dict[str, Any]],
    ref_date: date,
    record_cassettes_dir: Path | None = None,
) -> dict[str, Any]:
    vendors = load_reference_vendors(VENDORS_PATH)
    catalog = load_reference_catalog(CATALOG_PATH)

    pdf_cases = [c for c in cases if c.get("pdf_path")]
    latencies: list[float] = []
    total_cost = 0.0
    routing_hits = 0
    false_auto = 0
    non_auto_total = 0
    field_hits = 0
    field_total = 0

    with tempfile.TemporaryDirectory() as tmp_dir:
        store = TriageStore(Path(tmp_dir) / "live_eval.db")
        agent = DocumentTriageAgent(
            extractor=extractor,
            vendors=vendors,
            catalog=catalog,
            max_retries=1,
            store=store,
            reference_date=ref_date,
        )

        for idx, case in enumerate(pdf_cases, start=1):
            hints = (
                MappingHints.model_validate(case["mapping_hints"])
                if case.get("mapping_hints")
                else None
            )
            pdf_path = ROOT_DIR / case["pdf_path"]
            print(
                f"  [{idx:02d}/{len(pdf_cases):02d}] {extractor.provider_name} -> {pdf_path.name} ...",
                end=" ",
                flush=True,
            )
            try:
                result = agent.triage_pdf(pdf_path, mapping_hints=hints)
            except Exception as exc:
                print(f"ERROR ({exc})", flush=True)
                exp_dec = case["expected_decision"]
                if exp_dec != RoutingDecision.AUTO_APPROVED.value:
                    non_auto_total += 1
                field_total += len(case.get("expected_fields", {}))
                continue

            print(
                f"{result.decision.value} ({result.total_latency_ms:.0f} ms, retries={result.retries_used})",
                flush=True,
            )
            latencies.append(result.total_latency_ms)
            total_cost += result.estimated_cost_usd

            if record_cassettes_dir is not None:
                record_cassettes_dir.mkdir(parents=True, exist_ok=True)
                out_file = record_cassettes_dir / f"{pdf_path.stem}.json"
                out_file.write_text(result.extracted.model_dump_json(indent=2), encoding="utf-8")

            exp_dec = case["expected_decision"]
            act_dec = result.decision.value
            if act_dec == exp_dec:
                routing_hits += 1
            if exp_dec != RoutingDecision.AUTO_APPROVED.value:
                non_auto_total += 1
                if act_dec == RoutingDecision.AUTO_APPROVED.value:
                    false_auto += 1

            exp_fields = case.get("expected_fields", {})
            for field_name, exp_val in exp_fields.items():
                field_total += 1
                actual_val = getattr(result.extracted, field_name, None)
                if isinstance(exp_val, float):
                    if actual_val is not None and abs(float(actual_val) - exp_val) <= 0.05:
                        field_hits += 1
                elif str(actual_val or "").strip() == str(exp_val).strip():
                    field_hits += 1

    n = len(pdf_cases)
    avg_latency = round(sum(latencies) / n, 2) if n else 0.0
    cost_per_1k = round((total_cost / n) * 1000.0, 4) if n else 0.0
    return {
        "provider": extractor.provider_name,
        "cases_evaluated": n,
        "field_accuracy": round(field_hits / field_total, 4) if field_total else 0.0,
        "routing_accuracy": round(routing_hits / n, 4) if n else 0.0,
        "false_auto_approve_rate": round(false_auto / non_auto_total, 4) if non_auto_total else 0.0,
        "avg_latency_ms": avg_latency,
        "p95_latency_ms": _p95(latencies),
        "cost_per_1k_docs_usd": cost_per_1k,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run Level 2 Live LLM Eval Suite against real PDFs."
    )
    parser.add_argument("--base-url", type=str, default=None, help="Override LLM_BASE_URL")
    parser.add_argument("--model", type=str, default=None, help="Override LLM_MODEL")
    parser.add_argument("--api-key", type=str, default=None, help="Override LLM_API_KEY")
    parser.add_argument(
        "--compare-offline",
        action="store_true",
        help="Also run raw OfflineExtractor (no cassettes) for side-by-side comparison.",
    )
    parser.add_argument(
        "--record-cassettes",
        type=Path,
        default=None,
        help="Optional directory to save live LLM extractions as JSON cassettes.",
    )
    parser.add_argument(
        "--report-json",
        type=Path,
        default=None,
        help="Optional path to write JSON benchmark report.",
    )
    args = parser.parse_args(argv)

    payload = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    ref_date = date.fromisoformat(payload["metadata"].get("reference_date", "2026-12-19"))
    cases = payload["cases"]

    reports: list[dict[str, Any]] = []
    if args.compare_offline:
        reports.append(_evaluate_extractor(OfflineExtractor(), cases, ref_date=ref_date))

    llm = LLMExtractor(base_url=args.base_url, api_key=args.api_key, model=args.model)
    reports.append(
        _evaluate_extractor(
            llm,
            cases,
            ref_date=ref_date,
            record_cassettes_dir=args.record_cassettes,
        )
    )

    print("\n=== Level 2: Live LLM Eval Suite ===")
    print(
        f"{'Provider':<28} | {'Field Acc':>9} | {'Route Acc':>9} | "
        f"{'False Auto':>10} | {'p95 (ms)':>9} | {'$/1k docs':>9}"
    )
    print("-" * 88)
    for rep in reports:
        print(
            f"{rep['provider']:<28} | {rep['field_accuracy']*100:>8.1f}% | "
            f"{rep['routing_accuracy']*100:>8.1f}% | {rep['false_auto_approve_rate']*100:>9.1f}% | "
            f"{rep['p95_latency_ms']:>9.1f} | ${rep['cost_per_1k_docs_usd']:>8.4f}"
        )
    print()

    if args.report_json:
        args.report_json.parent.mkdir(parents=True, exist_ok=True)
        args.report_json.write_text(json.dumps(reports, indent=2), encoding="utf-8")

    return 0 if all(r["false_auto_approve_rate"] == 0.0 for r in reports) else 1


if __name__ == "__main__":
    raise SystemExit(main())
