# Agentic Document Triage & ERP Validation Pipeline

> *"LLMs are great at handling messy, unstructured text, but terrible as the final authority for financial compliance. Reliable AI architecture draws a hard boundary between where the LLM ends and where deterministic code begins."*

An agentic document triage and fiscal/contractual validation pipeline for ERP ingestion. It ingests unstructured business documents (invoices, service orders, receipts from OCR/text), extracts typed structured fields, enforces financial and contract rules **100% deterministically**, performs bounded self-correction strictly on recoverable issues, routes ambiguous or critical cases to an auditable **Human-in-the-Loop (HITL)** queue, and exports a standardized **ERP-ready CSV**.

The system also exposes its deterministic compliance tools via a **Model Context Protocol (MCP)** server (JSON-RPC 2.0 over `stdio`) and is guarded in CI by an **Eval Regression Gate** enforcing zero false auto-approvals (`false_auto_approve_rate == 0.0%`).

> **Status:** Repository initialized — MVP v1.0 under active development.

## Architecture

```mermaid
flowchart LR
    A[DocumentInput<br/>Text / OCR] --> B[1. extract<br/>OpenAI or Deterministic]
    B --> C[2. validate<br/>100% Deterministic]
    C -->|issue.recoverable == True<br/>and retries < max_retries| D[3. self_correct<br/>Feedback-guided retry]
    D --> C
    C -->|No recoverable issues<br/>or retry limit reached| E[4. hitl_router<br/>Routing Policy]
    E -->|Clean + Confidence >= 0.80| F[AUTO_APPROVED<br/>Eligible for ERP CSV]
    E -->|Critical or Confidence < 0.80| G[NEEDS_HUMAN_REVIEW<br/>SQLite HITL Queue]
    E -->|INVALID_CNPJ| H[REJECTED<br/>Automatic Block]
    F --> I[5. persist<br/>SQLite Audit Trail]
    G --> I
    H --> I
    G -->|Human Review| J[Approved / Rejected<br/>with Reviewer Audit Trail]
    J --> F
    M[MCP Server<br/>JSON-RPC 2.0 stdio] -.-> C
    M -.-> I
```

## Core Capabilities (v1.0 Scope)

- **Pluggable Extraction (`DeterministicExtractor` & `OpenAIExtractor`):** Offline zero-cost extractor for deterministic local runs and CI, alongside an LLM extractor using structured JSON outputs when `OPENAI_API_KEY` is provided.
- **100% Deterministic Validation Engine:** Modulo-11 CNPJ check digits, line-item and total arithmetic checks, non-positive amount guardrails, ISO date and future-date checks, and ERP vendor contract validation (status and auto-approve ceiling).
- **Bounded Self-Correction with Anti-Hallucination Guardrails:** Automatically normalizes recoverable issues (e.g., `DD/MM/YYYY` → `YYYY-MM-DD`, default cost-center enrichment) without ever fabricating financial amounts or overriding real discrepancies.
- **SQLite Audit Trail & HITL Queue:** Persists step-by-step execution traces (`StepTrace`), manages pending human reviews with audited corrections, and exports eligible records to an ERP-ready CSV.
- **FastAPI REST API & Batch CLI:** Interactive OpenAPI docs (`/docs`), triage endpoints, HITL review endpoints, metrics summary, and a batch CLI runner.
- **MCP Server (JSON-RPC 2.0 over `stdio`):** Exposes deterministic compliance and triage inspection tools for external AI agents.
- **Eval Regression Gate in CI:** Golden dataset harness enforcing `false_auto_approve_rate == 0.0%`, `routing_accuracy >= 95%`, and `field_accuracy >= 95%`.

## Tech Stack

- **Language:** Python 3.12+
- **Schemas & Validation:** Pydantic v2
- **API:** FastAPI + Uvicorn
- **Storage:** SQLite (`sqlite3`)
- **Agent Protocol:** MCP (JSON-RPC 2.0 over `stdio`)
- **Testing & CI:** Pytest, HTTPX / FastAPI `TestClient`, Docker, GitHub Actions

## Roadmap

- [x] **Milestone 1 (Setup):** Repository initialization, dependencies, environment template, and license
- [ ] **Milestone 1 (Contracts):** Pydantic schemas (`app/schemas.py`) and sample ERP contracts (`data/contracts.json`)
- [ ] **Milestone 2:** Deterministic validation engine (`app/validator.py`) + unit tests
- [ ] **Milestone 3:** Pluggable extractors (`app/extractor.py`) and 5-stage `StateGraph` workflow (`app/workflow.py`) + tests
- [ ] **Milestone 4:** SQLite store, HITL queue, ERP CSV export (`app/store.py`), sample documents, and batch CLI (`app/cli.py`)
- [ ] **Milestone 5:** FastAPI REST API (`app/api.py`), MCP server (`app/mcp_server.py`), Docker, and integration tests
- [ ] **Milestone 6:** Golden dataset, Eval Regression Gate (`evals/`), and GitHub Actions CI

## License

MIT — see [LICENSE](LICENSE).
