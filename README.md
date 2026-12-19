# Agentic Document Triage & ERP Reconciliation Pipeline

[![CI](https://github.com/jpdatahive/agentic-doc-triage/actions/workflows/ci.yml/badge.svg)](https://github.com/jpdatahive/agentic-doc-triage/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

> *"LLMs are great at extracting messy, unstructured PDFs, but terrible as the final authority for data reconciliation and financial compliance. Reliable AI architecture draws a hard boundary between where the LLM ends and where deterministic code begins."*

A production-oriented document triage, deterministic cross-referencing, HITL review, and ERP batch-dispatch pipeline built with **Python 3.12+ (`uv`)**, **FastAPI**, **Jinja2/HTMX**, and **SQLite**.

---

## Visual Walkthrough

### End-to-End Flow (Upload → HITL Review → ERP Batch Dispatch → Audit History & Dark Mode)

![End-to-end HITL Document Triage & ERP Dispatch workflow](docs/assets/workflow-demo.gif)

### Key Screens (Light & Dark Mode)

| Step 01 — Multi-PDF Upload (Light) | Step 02 — Deterministic HITL Queue (Light) |
| :---: | :---: |
| ![Step 01 Upload](docs/assets/01-upload.png) | ![Step 02 HITL Queue](docs/assets/02-hitl-queue.png) |

| Split-Screen HITL Review & Evidence | Step 03 — ERP Batch Dispatch (Dark) |
| :---: | :---: |
| ![Split-Screen HITL Review](docs/assets/03-hitl-review-split.png) | ![Step 03 ERP Batch Dispatch](docs/assets/04-erp-dispatch-dark.png) |

| History, KPIs & Immutable ERP Batch Exports (Dark) |
| :---: |
| ![History and Audit](docs/assets/05-history-audit-dark.png) |

---

## Why This Project Exists

In real B2B back-office operations, analysts receive supplier PDFs (invoices, purchase orders, packing lists, service orders) with inconsistent layouts, packaging units (boxes vs. units vs. items-per-box), and column names, and must reconcile them against internal spreadsheets (vendor master data, SKU catalogs, contract ceilings) before importing them into an ERP.

Running this 1-by-1 in ChatGPT/Copilot proves value quickly, but breaks down at scale: manual uploads, silent cross-referencing hallucinations, duplicate invoices, and zero auditability. This project **productizes that workflow**:
- **The LLM only extracts** unstructured PDF content (optionally guided by per-vendor `MappingHints`).
- **100% deterministic Python** handles normalization (dates, CNPJs, box↔unit packaging math), CSV/XLSX cross-referencing, Modulo-11 CNPJ validation, arithmetic guardrails, contract ceilings, and duplicate detection.
- **Bounded self-correction (`max_retries = 1`)** triggers strictly on recoverable extraction/arithmetic discrepancies — never fabricating amounts.
- **HITL Web Review UI (Light & Dark Mode)** lets analysts upload multiple PDFs at once, inspect source text side-by-side with deterministic red alerts, fix fields or submit justified overrides, and **dispatch closed ERP batches** (`BATCH-YYYYMMDD-NNN`) with immutable CSV/XLSX downloads.

---

## Quickstart (Zero API Key Required)

Run the full batch pipeline and launch the HITL Web UI in **2 commands**:

```bash
# 1. Install dependencies and run the batch CLI over all 12 sample PDFs
uv sync && uv run python -m app.cli --provider offline --qty-col "Qtd. Cx"

# 2. Launch the FastAPI REST API + HITL Web UI
uv run uvicorn app.api:app --reload
```

Open:
- **HITL Queue & ERP Batch UI:** http://127.0.0.1:8000/ui/queue
- **Interactive OpenAPI Docs:** http://127.0.0.1:8000/docs

### Switching to a Real LLM (Ollama Local, Gemini Free Tier, Groq, OpenRouter)

Copy `.env.example` to `.env` and uncomment your provider — zero code changes required:

```bash
cp .env.example .env
# Default in .env.example points to local Ollama (qwen2.5:7b)
uv run python -m app.cli --provider llm
```

### Docker

```bash
docker compose up --build
```

---

## Architecture

```mermaid
flowchart LR
    A["Inputs<br/>PDF(s) + Reference Sheets (CSV/XLSX)<br/>+ Optional MappingHints"] --> B["1. ingest<br/>pdfplumber + sha256"]
    B --> C["2. extract<br/>OpenAI-Compatible LLM (Ollama/Gemini/Groq)<br/>or Offline/Cassette Extractor"]
    C --> D["3. normalize<br/>100% Deterministic<br/>(Dates, CNPJ, Cost Center, Box/Unit Math)"]
    D --> E["4. reconcile & validate<br/>100% Deterministic<br/>(Vendors + SKUs, CNPJ Mod-11,<br/>Arithmetic, Ceiling, Duplicates)"]
    E -->|"Recoverable Discrepancy<br/>and retries < max_retries (1)"| F["5. self_correct<br/>Targeted LLM Re-inspection<br/>of Source PDF"]
    F --> D
    E -->|"Clean & Reconciled"| G["AUTO_APPROVED<br/>Ready for ERP Batch"]
    E -->|"Over Ceiling, Unknown Vendor/SKU<br/>or Unresolved Issue"| H["NEEDS_HUMAN_REVIEW<br/>SQLite HITL Queue"]
    E -->|"INVALID_CNPJ or<br/>DUPLICATE_DOCUMENT"| I["REJECTED<br/>Hard Compliance Block"]
    H -->|"Analyst Review + Re-validation<br/>(FastAPI + HTMX UI)"| K["HUMAN_APPROVED / REJECTED<br/>with Reviewer Audit Trail"]
    K --> G
    G --> L["ERP Batch Dispatch<br/>Immutable CSV/XLSX (1 row/item)<br/>+ Batch History"]
```

---

## Two-Tier Evaluation Results

### Level 1 — CI Regression Gate (`evals/run_ci_evals.py`, Zero-Cost)

Runs on every push/PR in GitHub Actions against `evals/golden_dataset.json` (16 cases: 12 structured PDFs, 2 messy unstructured PDFs via recorded LLM cassettes, 1 multi-attempt `self_correct` recovery cassette, and 1 LLM line-item arithmetic hallucination cassette):

| Metric | Target Gate | Measured Result | Status |
|---|---:|---:|:---:|
| **Golden Cases Evaluated** | >= 10 | **16** | PASS |
| **False Auto-Approve Rate** | **0.0%** (hard gate) | **0.0%** (0 false positives) | PASS |
| **Routing Accuracy** | >= 95.0% | **100.0%** (16/16) | PASS |
| **Expected Issue Recall** | 100.0% | **100.0%** (16/16) | PASS |

```bash
uv run pytest -v && uv run python evals/run_ci_evals.py
```

### Level 2 — Live LLM Eval Suite (`evals/run_live_evals.py`, On-Demand)

Benchmarks real PDFs (including the 4 unstructured/messy PDFs in `data/messy_pdfs/` with multiple CNPJs/dates, prose billing letters, borderless swapped columns, and competing footer totals) against your live LLM provider and optionally compares head-to-head against the regex baseline:

```bash
# Compare raw OfflineExtractor vs. configured LLM (.env)
uv run python evals/run_live_evals.py --compare-offline
```

---

## Architectural Trade-offs & ADRs

- **ADR-01 — Lean OpenAI-compatible SDK over LangChain / `litellm`:** A single structured extraction + up to 1 targeted retry does not justify heavy orchestration frameworks. Using the `openai` SDK with `LLM_BASE_URL` keeps dependencies minimal, avoids Python 3.14 transitive conflicts, enables defensive JSON fence stripping for smaller local models, and supports Ollama, Gemini, Groq, and OpenRouter via `.env`.
- **ADR-02 — 100% Deterministic Cross-Referencing & Packaging Math:** Delegating spreadsheet joins or box-to-unit conversions to an LLM prompt causes silent accounting errors. The LLM strictly extracts raw fields; Python owns normalization, joins, arithmetic, and compliance.
- **ADR-03 — Evidence-Based Routing (Zero Self-Reported LLM Confidence):** LLMs are poorly calibrated on their own confidence. Auto-approval requires passing 100% of deterministic checks — never a confidence float emitted by the model.
- **ADR-04 — Closed ERP Batches (`erp_batches`) in SQLite + Jinja2/HTMX:** Prevents re-exporting previously imported invoices into the ERP while delivering an auditable operational UI with zero frontend build toolchain.

---

## Tech Stack

- **Language & Packaging:** Python 3.12+, `uv` (`pyproject.toml` + `uv.lock`)
- **PDF & Spreadsheets:** `pdfplumber`, `openpyxl`, `fpdf2` (synthetic fixture generator)
- **Schemas & Validation:** Pydantic v2
- **API & HITL Web UI:** FastAPI + Uvicorn + Jinja2 / HTMX (Light & Dark mode)
- **Storage:** SQLite (`sqlite3`)
- **Testing & CI:** Pytest (72 tests), FastAPI `TestClient`, Docker, GitHub Actions

---

## Roadmap

### v1.0 — Production MVP (Completed)
- [x] **Milestone 1:** Repository setup (`uv`), Pydantic v2 contracts (`app/schemas.py`), 12-vendor CSV, 36-SKU XLSX catalog, and synthetic PDF generator (`data/sample_pdfs/` + `data/messy_pdfs/`)
- [x] **Milestone 2:** Deterministic normalization (dates, CNPJs, box↔unit math), CSV/XLSX reconciler, and Modulo-11 / arithmetic / contractual validation engine + unit tests
- [x] **Milestone 3:** Real PDF ingestion (`pdfplumber` + SHA-256), pluggable `OfflineExtractor` (with cassettes) & `LLMExtractor`, bounded `self_correct` workflow, and HITL re-validation + tests
- [x] **Milestone 4:** SQLite audit store, idempotency duplicate blocking, 1-row-per-item ERP CSV/XLSX exporter, and batch CLI with operational summary
- [x] **Milestone 5 & 5.5:** FastAPI REST API, HITL Web Review UI (split-screen + Light/Dark theme), multi-PDF upload, closed ERP batch dispatch lifecycle with history, Docker, and integration tests
- [x] **Milestone 6:** Two-tier evaluation harness (16-case zero-cost CI Regression Gate enforcing `0.0%` false auto-approve + Live LLM Eval Suite), GitHub Actions CI, and final documentation

### v1.1 — Optional Backlog
- [ ] OCR / multimodal vision fallback for scanned image-only PDFs
- [ ] MCP Server (JSON-RPC 2.0 over `stdio`) for querying batch metrics and HITL queues from AI desktop clients

## License

MIT — see [LICENSE](LICENSE).
