# Agentic Document Triage & ERP Reconciliation Pipeline

> *"LLMs are great at extracting messy, unstructured PDFs, but terrible as the final authority for data reconciliation and financial compliance. Reliable AI architecture draws a hard boundary between where the LLM ends and where deterministic code begins."*

A production-oriented document triage, cross-referencing, and fiscal/contractual validation pipeline for ERP ingestion.

### Why This Project Exists

In real backoffice operations, analysts frequently receive supplier PDFs (invoices, purchase orders, packing lists) with inconsistent layouts and column names, and need to cross-reference them against internal spreadsheets (vendor master data, SKU catalogs, contract ceilings) to produce a standardized ERP-ready spreadsheet.

Running this 1-by-1 in corporate ChatGPT/Copilot works to validate the workflow, but breaks down at scale: manual uploads, silent cross-referencing hallucinations, duplicate invoices, and zero auditability. This project **productizes that workflow** in Python/FastAPI:
- **The LLM only extracts** unstructured PDF content (optionally guided by per-vendor analyst hints such as `qty_column_hint`).
- **Deterministic Python handles normalization, cross-referencing (CSV/XLSX lookups), duplicate detection, and compliance validation** — never inside the LLM prompt.
- **Bounded self-correction** retries strictly on real extraction discrepancies (e.g., line-item vs. total arithmetic mismatch).
- **A lightweight HITL Web UI** lets analysts review and fix only the flagged exceptions before exporting a standardized **ERP-ready CSV/XLSX**.

> **Status:** Repository initialized — MVP v1.0 under active development.

## Architecture

```mermaid
flowchart LR
    A["Inputs<br/>PDF(s) + Optional Reference Sheet (CSV/XLSX)<br/>+ Optional Mapping Hints"] --> B["1. ingest<br/>PDF Extraction (pdfplumber / pypdf)"]
    B --> C["2. extract<br/>OpenAI-Compatible LLM (Ollama/Gemini/Groq)<br/>or Offline Fixture Extractor"]
    C --> D["3. normalize<br/>100% Deterministic<br/>(Dates, CNPJ, Strings)"]
    D --> E["4. reconcile & validate<br/>100% Deterministic<br/>(CSV/XLSX Cross-Ref, CNPJ Mod-11,<br/>Arithmetic, Contract Ceiling, Duplicates)"]
    E -->|"Extraction/Arithmetic Discrepancy<br/>and retries < max_retries"| F["5. self_correct<br/>Targeted LLM Re-inspection<br/>of Source PDF"]
    F --> D
    E -->|"Clean, Reconciled<br/>& Zero Retries"| G["AUTO_APPROVED<br/>Eligible for ERP CSV/XLSX"]
    E -->|"Missing Reference Match,<br/>Over Ceiling or Unresolved Issue"| H["NEEDS_HUMAN_REVIEW<br/>SQLite HITL Queue"]
    E -->|"INVALID_CNPJ or<br/>DUPLICATE_DOCUMENT"| I["REJECTED<br/>Automatic Block"]
    G --> J["6. persist<br/>SQLite Audit Trail & Batch Summary"]
    H --> J
    I --> J
    H -->|"Analyst Review<br/>(FastAPI + HTMX UI)"| K["Corrected & Approved / Rejected<br/>with Reviewer Audit Trail"]
    K --> G
```

## Core Capabilities (v1.0 Scope)

- **Real PDF Ingestion & Analyst Mapping Hints:** Extracts text/tables from real PDFs (`pdfplumber` / `pypdf`) and accepts optional analyst context (e.g., `"quantity column is 'Qtd. Cx'"`) to handle vendor-specific layouts cleanly.
- **100% Deterministic Reconciliation & Validation Engine:** Cross-references extracted records against external CSV/XLSX reference sheets (vendor master data, SKUs, contracts) in pure Python — never delegating joins to the LLM. Enforces modulo-11 CNPJ check digits, line-item vs. total arithmetic, non-positive amount guardrails, contract auto-approve ceilings, and **idempotency / duplicate document detection** (`(cnpj, document_number)` and file hash).
- **Deterministic Normalization + Targeted Self-Correction:** Trivial formatting (`DD/MM/YYYY` → `YYYY-MM-DD`, CNPJ punctuation stripping) runs deterministically before validation. Bounded LLM self-correction (`max_retries <= 2`) triggers strictly on real extraction discrepancies (e.g., line-item sum does not match invoice total) by re-inspecting the source PDF with targeted feedback — never fabricating amounts.
- **Evidence-Based HITL Routing & Lightweight Web Review UI:** Auto-approval relies strictly on deterministic compliance signals (never trusting self-reported LLM confidence scores). Flagged exceptions enter a SQLite HITL queue served via a lightweight **FastAPI + Jinja2/HTMX Review UI**, where analysts inspect the source text, red validation alerts, edit fields, and approve or reject with a full audit trail.
- **Batch Processing, Audit Trail & ERP Export (CSV/XLSX):** Persists step-by-step execution traces (`StepTrace`), exports eligible records to standardized **CSV or XLSX** templates (**1 row per line item**) for ERP ingestion, and outputs a batch operational summary (auto-approve rate, HITL count, duplicates blocked, LLM token cost, and latency).
- **Provider-Agnostic LLM Extraction (No LangChain):** Lightweight OpenAI-compatible client (`LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`) supporting **local Ollama** by default and zero-code switching to **Google Gemini (free tier), Groq, or OpenRouter** via `.env`.
- **Two-Tier Evaluation Strategy:**
  - **CI Regression Gate (PR/Push, zero-cost):** Tests deterministic reconciliation, validation, routing policy, and recorded LLM output cassettes (including real failure modes) enforcing `false_auto_approve_rate == 0.0%`.
  - **Live LLM Eval Suite (on-demand / release):** Runs the golden PDF dataset against real LLM models (e.g., `gpt-4o-mini`), generating a reproducible benchmark report (field accuracy, routing accuracy, p95 latency, and cost per 1,000 documents).

## Tech Stack

- **Language & Packaging:** Python 3.12+, `uv` (`pyproject.toml` + `uv.lock`)
- **PDF & Spreadsheets:** `pdfplumber` / `pypdf`, `openpyxl` (CSV/XLSX reference sheets & ERP exports)
- **Schemas & Validation:** Pydantic v2
- **API & HITL Web UI:** FastAPI + Uvicorn + Jinja2 / HTMX
- **Storage:** SQLite (`sqlite3`)
- **Testing & CI:** Pytest, HTTPX / FastAPI `TestClient`, Docker, GitHub Actions

## Roadmap

### v1.0 — Realistic Production MVP
- [x] **Milestone 1 (Setup):** Repository initialization, dependencies, environment template, and license
- [ ] **Milestone 1 (Contracts & Fixtures):** Pydantic schemas (`app/schemas.py`), realistic synthetic PDFs, and sample CSV/XLSX reference sheets (`data/`)
- [ ] **Milestone 2:** Deterministic normalization, cross-referencing, duplicate detection, and compliance validation engine (`app/validator.py`, `app/reconciler.py`) + unit tests
- [ ] **Milestone 3:** PDF ingestion (`app/pdf_loader.py`), pluggable extractors with mapping hints (`app/extractor.py`), and bounded `self_correct` workflow (`app/workflow.py`) + tests
- [ ] **Milestone 4:** SQLite audit store, HITL queue, ERP CSV/XLSX export (`app/store.py`, `app/exporter.py`), and batch CLI (`app/cli.py`) with operational summary
- [ ] **Milestone 5:** FastAPI REST API + lightweight HITL Web Review UI (`app/api.py`, `templates/`), Docker, and integration tests
- [ ] **Milestone 6:** Two-tier evals (CI cassette regression gate enforcing `0.0%` false auto-approve + on-demand live LLM benchmark report in `evals/`) and GitHub Actions CI

### v1.1 — Optional Backlog
- [ ] OCR / multimodal vision fallback for scanned image-only PDFs
- [ ] MCP Server (JSON-RPC 2.0 over `stdio`) for querying batch metrics and HITL queues from AI desktop clients

## License

MIT — see [LICENSE](LICENSE).
