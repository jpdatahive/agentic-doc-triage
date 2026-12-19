"""Level 1 — Zero-cost CI Regression Gate.

Evaluates deterministic normalization, cross-referencing, compliance validation,
routing policy, and recorded LLM cassettes against ``evals/golden_dataset.json``.

Exit codes:
  0 — Gate passed (false_auto_approve_rate == 0.0 and routing_accuracy >= 0.95)
  1 — Gate failed
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.extractor import OfflineExtractor  # noqa: E402
from app.reconciler import load_reference_catalog, load_reference_vendors  # noqa: E402
from app.schemas import DocumentInput, MappingHints, RoutingDecision  # noqa: E402
from app.store import TriageStore  # noqa: E402
from app.workflow import DocumentTriageAgent  # noqa: E402

DATASET_PATH = ROOT_DIR / "evals" / "golden_dataset.json"
CASSETTES_DIR = ROOT_DIR / "evals" / "cassettes"
VENDORS_PATH = ROOT_DIR / "data" / "reference_vendors.csv"
CATALOG_PATH = ROOT_DIR / "data" / "reference_catalog.xlsx"


def run_ci_evals(dataset_path: Path = DATASET_PATH) -> tuple[dict[str, Any], int]:
    payload = json.loads(dataset_path.read_text(encoding="utf-8"))
    meta = payload.get("metadata", {})
    thresholds = meta.get("thresholds", {})
    max_false_auto = float(thresholds.get("max_false_auto_approve_rate", 0.0))
    min_routing_acc = float(thresholds.get("min_routing_accuracy", 0.95))
    ref_date = date.fromisoformat(meta.get("reference_date", "2026-12-19"))

    vendors = load_reference_vendors(VENDORS_PATH)
    catalog = load_reference_catalog(CATALOG_PATH)
    extractor = OfflineExtractor(cassettes_dir=CASSETTES_DIR)

    with tempfile.TemporaryDirectory() as tmp_dir:
        store = TriageStore(Path(tmp_dir) / "ci_eval.db")
        agent = DocumentTriageAgent(
            extractor=extractor,
            vendors=vendors,
            catalog=catalog,
            max_retries=1,
            store=store,
            reference_date=ref_date,
        )

        cases = payload["cases"]
        total = len(cases)
        routing_hits = 0
        issue_hits = 0
        false_auto_approvals = 0
        non_auto_total = 0
        details: list[dict[str, Any]] = []

        for case in cases:
            hints = (
                MappingHints.model_validate(case["mapping_hints"])
                if case.get("mapping_hints")
                else None
            )
            if case.get("pdf_path"):
                pdf_full = ROOT_DIR / case["pdf_path"]
                result = agent.triage_pdf(pdf_full, mapping_hints=hints)
            else:
                doc = DocumentInput(
                    doc_id=case.get("doc_id", case["id"]),
                    filename=case["filename"],
                    raw_text=case.get("raw_text", ""),
                    mapping_hints=hints,
                )
                result = agent.triage(doc)

            expected_decision = case["expected_decision"]
            actual_decision = result.decision.value
            expected_issues = set(case.get("expected_issues", []))
            actual_issues = {i.code for i in result.issues}

            decision_ok = actual_decision == expected_decision
            issues_ok = expected_issues.issubset(actual_issues)
            retries_ok = (
                result.retries_used == case["expected_retries"]
                if "expected_retries" in case
                else True
            )

            if decision_ok:
                routing_hits += 1
            if issues_ok:
                issue_hits += 1

            is_false_auto = (
                expected_decision != RoutingDecision.AUTO_APPROVED.value
                and actual_decision == RoutingDecision.AUTO_APPROVED.value
            )
            if expected_decision != RoutingDecision.AUTO_APPROVED.value:
                non_auto_total += 1
            if is_false_auto:
                false_auto_approvals += 1

            details.append(
                {
                    "id": case["id"],
                    "expected": expected_decision,
                    "actual": actual_decision,
                    "decision_ok": decision_ok,
                    "issues_ok": issues_ok,
                    "retries_ok": retries_ok,
                    "false_auto": is_false_auto,
                    "actual_issues": sorted(actual_issues),
                }
            )

    routing_accuracy = routing_hits / total if total else 0.0
    issue_recall = issue_hits / total if total else 0.0
    false_auto_rate = false_auto_approvals / non_auto_total if non_auto_total else 0.0

    passed = (
        false_auto_rate <= max_false_auto
        and routing_accuracy >= min_routing_acc
        and all(d["issues_ok"] and d["retries_ok"] for d in details)
    )

    summary = {
        "total_cases": total,
        "routing_accuracy": round(routing_accuracy, 4),
        "issue_recall": round(issue_recall, 4),
        "false_auto_approvals": false_auto_approvals,
        "false_auto_approve_rate": round(false_auto_rate, 4),
        "passed": passed,
        "details": details,
    }
    return summary, (0 if passed else 1)


def main() -> int:
    summary, exit_code = run_ci_evals()
    print("\n=== Level 1: CI Regression Gate (Zero-Cost + Recorded Cassettes) ===")
    for item in summary["details"]:
        status = "PASS" if (item["decision_ok"] and item["issues_ok"] and item["retries_ok"]) else "FAIL"
        fa_flag = " [FALSE AUTO-APPROVE!]" if item["false_auto"] else ""
        print(
            f"  [{status}] {item['id']:<40} | exp={item['expected']:<18} "
            f"| got={item['actual']:<18} | issues={','.join(item['actual_issues']) or 'none'}{fa_flag}"
        )

    print("\n=== Gate Summary ===")
    print(f"  Total cases             : {summary['total_cases']}")
    print(f"  Routing accuracy        : {summary['routing_accuracy'] * 100:.1f}% (min 95.0%)")
    print(f"  Expected issue recall   : {summary['issue_recall'] * 100:.1f}%")
    print(
        f"  False auto-approve rate : {summary['false_auto_approve_rate'] * 100:.1f}% "
        f"(max 0.0% — {summary['false_auto_approvals']} false positives)"
    )
    print(f"  CI GATE STATUS          : {'PASSED' if summary['passed'] else 'FAILED'}\n")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
