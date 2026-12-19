# PDR — Agentic Document Triage & ERP Reconciliation Pipeline

> **Tipo:** Product & Engineering Design Requirements (PDR)  
> **Projeto:** `agentic-doc-triage` (MVP v1.0)  
> **Autor:** João Pedro Araújo Bonfim  
> **Última atualização:** 2026-12-18  
> **Status:** Aprovado — Pronto para implementação (Marco 1)

---

## 1. Resumo Executivo & Posicionamento

### 1.1 O que vamos construir
Um **pipeline de triagem documental, cruzamento determinístico e validação fiscal/contratual para ERPs** construído em **Python 3.12+ (`uv`) e FastAPI**.

O sistema recebe **PDFs reais de fornecedores B2B** (Notas Fiscais e Pedidos de Compra/Romaneios com layouts variados), **planilhas de referência (CSV/XLSX)** (cadastro de fornecedores/contratos e catálogo opcional de SKUs) e **dicas opcionais de mapeamento do analista** (ex.: `qty_column_hint="Qtd. Cx"`), e executa um fluxo com fronteira rígida entre IA e código determinístico:

1. **Extração (LLM):** o modelo lê o PDF e produz JSON tipado (Pydantic), nunca decidindo compliance nem fazendo cruzamentos.
2. **Normalização, Cruzamento e Validação (100% Python determinístico):** formata datas/CNPJs, cruza fornecedor e SKUs contra CSV/XLSX, valida CNPJ (módulo 11), aritmética de itens/total, teto contratual e duplicidade.
3. **Self-Correction controlada (`max_retries = 1`):** dispara estritamente em divergências reais de extração/aritmética ou campo obrigatório ausente, re-inspecionando o PDF original.
4. **Revisão Humana (HITL):** exceções vão para uma fila em SQLite operada via **mini-UI Web leve (FastAPI + Jinja2 + HTMX)** com re-validação determinística pós-edição.
5. **Exportação ERP (CSV/XLSX):** gera planilha padronizada no formato **1 linha por item** apenas com documentos elegíveis, acompanhada de trilha de auditoria e resumo operacional do lote.

### 1.2 Tese Central
> *"LLMs são excelentes para extrair dados de PDFs bagunçados e layouts variáveis, mas péssimos como autoridade final para cruzamento de bases e compliance financeiro. Arquitetura confiável de IA desenha uma fronteira rígida entre onde termina o LLM e onde começa o código determinístico."*

### 1.3 Origem Real do Problema
Em operações B2B reais, é comum validar esse fluxo primeiro usando agentes no ChatGPT/Copilot corporativo (subir 1 PDF + planilha auxiliar + dica de coluna → gerar planilha ERP). Essa abordagem prova valor rápido, mas quebra ao escalar por ser manual (1-a-1), sujeita a alucinações silenciosas no cruzamento entre arquivos, sem bloqueio de duplicidade e sem auditoria. Este projeto mostra como **produtizar** exatamente essa dor em engenharia de software testável.

---

## 2. Problema, Custo Assimétrico, Personas & KPIs

### 2.1 Custo Assimétrico do Erro (Princípio de Produto)
- **Falso Negativo (nota boa enviada para revisão humana):** custa ~1–2 minutos de um analista na fila HITL.
- **Falso Positivo (nota duplicada, com CNPJ inválido, soma errada, SKU sem de-para ou acima do teto sendo auto-aprovada):** gera pagamento indevido, corrompe o ERP e cria retrabalho contábil.

Portanto, a regra de ouro do produto é **zero tolerância a falsas auto-aprovações (`false_auto_approve_rate == 0.0%`)**.

### 2.2 Personas
| Persona | Papel | Principal Necessidade |
|---|---|---|
| **Analista de Back-office / Financeiro** | Operador & Revisor HITL | Subir PDFs + planilhas de referência em lote ou pela web, revisar apenas exceções com alertas claros lado a lado com o texto do PDF e baixar o CSV/XLSX pronto para o ERP. |
| **Líder de Operações / Controller** | Gestor | Garantir trilha de auditoria completa (quem aprovou, o que alterou, justificativa de override), bloqueio automático de duplicidades e visibilidade de taxa de auto-aprovação, latência e custo de LLM. |

### 2.3 Métricas de Sucesso (KPIs)
| Categoria | Métrica | Meta (v1.0) | Onde é Medida |
|---|---|---:|---|
| **Segurança (Gate Crítico)** | `false_auto_approve_rate` | **0.0%** | CI Regression Gate + Live Eval |
| **Roteamento** | `routing_accuracy` | **>= 95%** | CI Regression Gate + Live Eval |
| **Extração** | `field_accuracy` (CNPJ, Total, Itens) | **>= 95%** | Live LLM Eval |
| **Operacional** | `auto_approve_rate` & `duplicates_blocked` | Rastreados | `/metrics` + resumo do lote CLI |
| **Custo & Latência** | `avg_latency_ms` & `cost_per_1k_docs_usd` | Rastreados | Live LLM Eval + `/metrics` |

---

## 3. Escopo da v1.0 vs. Fora de Escopo

### 3.1 Dentro do Escopo (MVP v1.0 — ~1–2 semanas)
- Gerenciamento de dependências moderno com **`uv`** (`pyproject.toml` + `uv.lock`).
- Gerador reproduzível de **PDFs sintéticos realistas** (`scripts/generate_sample_pdfs.py` com `fpdf2`) com layouts variados por fornecedor e CNPJs válidos (módulo 11) — zero uso de documentos reais/confidenciais.
- Ingestão de PDFs reais (`pdfplumber`) + hash `sha256` + `MappingHints` opcionais.
- Cliente LLM enxuto **OpenAI-compatible** (sem LangChain e sem `litellm`), com **Ollama local** como padrão e suporte via `.env` para **Google Gemini (free tier), Groq e OpenRouter**.
- Normalização determinística + cruzamento determinístico em Python (Fornecedores/Contratos obrigatório + Catálogo de SKUs opcional em CSV/XLSX) + motor de validação com bloqueio de duplicidade.
- `self_correct` limitado (`max_retries = 1`) apenas para falhas reais de extração/aritmética.
- Persistência em **SQLite** com trilha de auditoria (`StepTrace`), fila HITL, re-validação pós-edição humana e exportação **CSV/XLSX (1 linha por item)**.
- **CLI em lote** com resumo operacional + **API REST FastAPI** + **mini-UI Web HITL (Jinja2 + HTMX, 2 telas)**.
- **Evals em 2 níveis** (CI gratuito com cassettes + Live LLM Eval sob demanda) + **GitHub Actions** + **Dockerfile**.

### 3.2 Fora do Escopo na v1.0 (Evolução Planejada)
| Item Fora da v1.0 | Motivo do Corte | Evolução (v1.1 / Produção) |
|---|---|---|
| OCR / Visão multimodal para PDFs escaneados (imagem) | Evitar dependências binárias pesadas e latência alta no MVP. | Adicionar fallback OCR/Vision LLM no `pdf_loader.py` quando texto extraído for vazio. |
| Autenticação / RBAC corporativo | Fora do foco de demonstração técnica individual. | OAuth2/JWT + alçada de aprovação por perfil. |
| PostgreSQL distribuído & filas assíncronas | SQLite zera fricção de setup local e CI. | Migrar para PostgreSQL + fila assíncrona (SQS/Celery) para alto volume. |
| Servidor MCP (`stdio`) | Não pertence ao fluxo core de back-office ERP; evitamos buzzword fora de lugar. | Adicionar na v1.1 para consultas de métricas/fila HITL via clientes desktop. |

---

## 4. Arquitetura & ADRs

### 4.1 Fluxo do Pipeline

```mermaid
flowchart LR
    A["Inputs<br/>PDF(s) + Reference Sheets (CSV/XLSX)<br/>+ Optional MappingHints"] --> B["1. ingest<br/>pdfplumber + sha256"]
    B --> C["2. extract<br/>OpenAI-Compatible LLM (Ollama/Gemini/Groq)<br/>or Offline/Cassette Extractor"]
    C --> D["3. normalize<br/>100% Deterministic<br/>(Dates, CNPJ, Strings, Default Cost Center)"]
    D --> E["4. reconcile & validate<br/>100% Deterministic<br/>(Vendors + Optional SKUs, CNPJ Mod-11,<br/>Arithmetic, Ceiling, Duplicates)"]
    E -->|"Arithmetic / Missing Required Field<br/>and retries < max_retries (1)"| F["5. self_correct<br/>Targeted LLM Re-inspection<br/>of Source PDF"]
    F --> D
    E -->|"Clean & Reconciled"| G["AUTO_APPROVED<br/>Eligible for ERP CSV/XLSX"]
    E -->|"Missing Vendor/SKU Match,<br/>Over Ceiling or Unresolved Issue"| H["NEEDS_HUMAN_REVIEW<br/>SQLite HITL Queue"]
    E -->|"INVALID_CNPJ or<br/>DUPLICATE_DOCUMENT"| I["REJECTED<br/>Automatic Block"]
    G --> J["6. persist<br/>SQLite Audit Trail & Batch Summary"]
    H --> J
    I --> J
    H -->|"Analyst Review + Re-validation<br/>(FastAPI + HTMX UI)"| K{"Human Decision"}
    K -->|"Approve (with Override Notes if needed)"| L["HUMAN_APPROVED<br/>Eligible for ERP CSV/XLSX"]
    K -->|"Reject"| I
    L --> J
```

### 4.2 Estrutura de Diretórios

```text
agentic-doc-triage/
├── docs/
│   ├── PDR.md                      # Este documento (especificação de produto e engenharia)
│   └── TODO.md                     # Checklist local de execução por marcos (ignorado no Git)
├── app/
│   ├── __init__.py
│   ├── schemas.py                  # Contratos Pydantic v2
│   ├── pdf_loader.py               # Leitura de PDFs reais (pdfplumber) + sha256
│   ├── normalizer.py               # Normalização 100% determinística
│   ├── reconciler.py               # Carga e cruzamento CSV/XLSX (Fornecedores + SKUs)
│   ├── validator.py                # Regras fiscais, aritméticas, contratuais e duplicidade
│   ├── extractor.py                # Interface DocumentExtractor + OfflineExtractor + LLMExtractor
│   ├── workflow.py                 # Orquestrador DocumentTriageAgent (6 estágios + HITL router)
│   ├── store.py                    # SQLite (auditoria, idempotência, fila HITL, métricas)
│   ├── exporter.py                 # Exportação ERP CSV e XLSX (1 linha por item)
│   ├── cli.py                      # Execução em lote + resumo operacional
│   └── api.py                      # FastAPI REST + rotas HTML da mini-UI HITL
├── templates/                      # Jinja2 + HTMX (base.html, queue.html, review.html)
├── scripts/
│   └── generate_sample_pdfs.py     # Gerador reproduzível de PDFs sintéticos variados (fpdf2)
├── data/
│   ├── reference_vendors.csv       # Base de fornecedores/contratos (CNPJs mod-11 válidos)
│   ├── reference_catalog.xlsx      # Catálogo opcional de SKUs (de-para ERP)
│   └── sample_pdfs/                # PDFs sintéticos gerados pelo script
├── evals/
│   ├── golden_dataset.json         # Casos esperados + métricas alvo
│   ├── cassettes/                  # Saídas reais gravadas de LLMs (incluindo falhas/alucinações)
│   ├── run_ci_evals.py             # Nível 1: CI Gate (custo zero, false_auto_approve == 0%)
│   └── run_live_evals.py           # Nível 2: Benchmark real com Ollama / Gemini / Groq
├── tests/                          # Testes unitários e de integração (Pytest + TestClient)
├── pyproject.toml                  # Dependências e configuração Pytest (uv)
├── uv.lock                         # Lockfile determinístico
├── .env.example                    # Configuração de provedores (Ollama padrão + cloud)
├── Dockerfile
├── docker-compose.yml
└── README.md                       # Documentação pública em inglês
```

### 4.3 Decisões Arquiteturais (ADRs)
- **ADR-01 — Cliente `OpenAI-compatible` enxuto em vez de LangChain ou `litellm`:** O projeto exige uma única extração estruturada + até 1 retry. Usar o SDK `openai` apontando para `LLM_BASE_URL` elimina camadas opacas e conflitos de dependências transitivas (inclusive em Python 3.14), facilita o parsing defensivo de JSON vindo de modelos locais menores e cobre nativamente **Ollama, LM Studio, Google Gemini (free tier), Groq e OpenRouter** apenas via `.env`.
- **ADR-02 — Cruzamento de planilhas e normalização 100% em Python:** Delegar joins entre PDF e planilhas auxiliares para o prompt do LLM gera erros silenciosos frequentes. O LLM atua estritamente como extrator do texto não estruturado; normalização e reconciliação são determinísticas e testáveis.
- **ADR-03 — Roteamento por evidência determinística (sem `confidence` autodeclarada):** LLMs são maus calibradores da própria confiança. Auto-aprovação exige 100% de aderência às regras determinísticas e reconciliação bem-sucedida, nunca um número arbitrário gerado pelo modelo.
- **ADR-04 — FastAPI + Jinja2/HTMX + SQLite + `uv`:** Entrega uma ferramenta operacional completa (API + UI de revisão HITL + batch CLI) sem complexidade de SPA/Node nem infraestrutura pesada, maximizando clareza e velocidade de entrega.

---

## 5. Contratos de Dados & Regras de Negócio

### 5.1 Regras Determinísticas de Validação (`app/validator.py`)
| Código | Regra | Severidade | `recoverable` | Efeito no Roteamento |
|---|---|---|:---:|---|
| `INVALID_CNPJ` | Formato/dígitos repetidos/módulo 11 inválido | `CRITICAL` | Não | **`REJECTED`** (bloqueio duro) |
| `DUPLICATE_DOCUMENT` | Mesmo `file_hash` OU `(vendor_cnpj, invoice_number)` já existente (não rejeitado) | `CRITICAL` | Não | **`REJECTED`** (bloqueio duro, registra `duplicate_of_doc_id` no `TriageResult` e na mensagem da issue) |
| `MISSING_*` | Campo obrigatório ausente (`invoice_number`, `vendor_name`, `vendor_cnpj`, `issue_date`, `total_amount`) | `CRITICAL` | Sim | Dispara `self_correct` (1x); se persistir → `NEEDS_HUMAN_REVIEW` |
| `LINE_ITEM_MATH_ERROR` | `abs(round(qty * unit_price, 2) - round(subtotal, 2)) > 0.02` | `CRITICAL` | Sim | Dispara `self_correct` (1x); se persistir → `NEEDS_HUMAN_REVIEW` |
| `TOTAL_MISMATCH` | `abs(round(sum(subtotals), 2) - round(total_amount, 2)) > 0.05` | `CRITICAL` | Sim | Dispara `self_correct` (1x); se persistir → `NEEDS_HUMAN_REVIEW` |
| `NON_POSITIVE_AMOUNT` | `total_amount <= 0` | `CRITICAL` | Não | `NEEDS_HUMAN_REVIEW` |
| `INVALID_DATE_FORMAT` | Data inválida mesmo após normalização determinística | `CRITICAL` | Não | `NEEDS_HUMAN_REVIEW` |
| `FUTURE_ISSUE_DATE` | `issue_date > reference_date` | `CRITICAL` | Não | `NEEDS_HUMAN_REVIEW` |
| `VENDOR_NOT_IN_REFERENCE` | CNPJ válido, mas ausente na planilha de fornecedores | `CRITICAL` | Não | `NEEDS_HUMAN_REVIEW` |
| `INACTIVE_CONTRACT` | Fornecedor na planilha com `status != "active"` | `CRITICAL` | Não | `NEEDS_HUMAN_REVIEW` |
| `EXCEEDS_CONTRACT_CEILING` | `total_amount > auto_approve_limit_brl` | `CRITICAL` | Não | `NEEDS_HUMAN_REVIEW` |
| `SKU_NOT_IN_CATALOG` | Catálogo de SKUs fornecido e item sem correspondência | `CRITICAL` | Não | `NEEDS_HUMAN_REVIEW` |

### 5.2 Política de `self_correct`
- `max_retries = 1` por padrão (configurável até 2).
- Só dispara quando há pelo menos 1 issue com `recoverable=True` e **nenhum** bloqueio duro (`INVALID_CNPJ` / `DUPLICATE_DOCUMENT`).
  - Se uma issue `recoverable=True` coexistir com uma regra de alçada/negócio (ex.: `TOTAL_MISMATCH` + `EXCEEDS_CONTRACT_CEILING`), o `self_correct` dispara normalmente, pois corrigir o valor extraído pode resolver o estouro de teto.
  - Por segurança (zero tolerância a falsos positivos), `INVALID_CNPJ` permanece como bloqueio duro (`recoverable=False`) na v1.0, mesmo que originado por erro de leitura do modelo.
- Envia ao LLM o texto original do PDF + extração anterior + feedback específico da divergência (proibindo explicitamente fabricar valores).
- Se a 2ª passagem corrigir a leitura e o documento passar em **100% das regras determinísticas**, é elegível para `AUTO_APPROVED` com `retries_used = 1` registrado na trilha de auditoria (`StepTrace`). Caso qualquer erro persista → `NEEDS_HUMAN_REVIEW`.

### 5.3 Política de Revisão Humana e Re-validação (HITL)
Quando um analista edita campos (ex.: `total_amount`, `cost_center`, `invoice_number`, `sku`) e submete `action="approve"`:
1. O sistema executa novamente a **normalização + reconciliação + validação determinística** sobre o registro editado.
2. **Bloqueios duros (`INVALID_CNPJ`, `DUPLICATE_DOCUMENT`)** continuam impedindo aprovação (retorna HTTP `422` com motivo claro na API/UI).
3. **Exceções de regra de negócio/alçada** (ex.: `EXCEEDS_CONTRACT_CEILING`, `INACTIVE_CONTRACT`, `VENDOR_NOT_IN_REFERENCE`, `SKU_NOT_IN_CATALOG`) podem receber **override explícito do analista**, desde que `notes` (justificativa) esteja preenchido (`min_length=5`). O override fica gravado na auditoria.

### 5.4 Contrato de Exportação ERP (`CSV` e `XLSX`)
- **Elegibilidade:** apenas registros com `decision == "auto_approved"` ou `human_status == "approved"`.
- **Granularidade:** **1 linha por item (`LineItem`)**, refletindo o padrão real de importação de pedidos/notas em ERPs. Caso um documento aprovado (via override humano) não possua `line_items`, o exportador gera 1 linha sintética de resumo (`item_index=1`, `quantity=1`, `unit_price=doc_total_amount`, `item_subtotal=doc_total_amount`) para nunca omitir silenciosamente um registro aprovado.
- **Colunas padronizadas:**
  `doc_id, invoice_number, document_type, vendor_name, vendor_cnpj, issue_date, cost_center, currency, item_index, sku_extracted, sku_erp, item_description, quantity, unit_price, item_subtotal, doc_total_amount, approval_mode, reviewer`

### 5.5 Políticas de Ingestão & Edge Cases
- **PDF vazio ou escaneado (sem texto extraível):** `pdfplumber` retorna texto vazio sem derrubar o pipeline; o documento segue normalmente para validação, dispara `MISSING_*` e cai em `NEEDS_HUMAN_REVIEW`.
- **Arquivo inválido / corrompido ou acima do limite:** `POST /triage/upload` valida extensão/conteúdo PDF e limite de tamanho (padrão `10 MB`), retornando HTTP `422` em caso de falha.
- **Planilhas de referência opcionais no upload:** se o usuário não enviar CSV/XLSX em `POST /triage/upload`, a API utiliza como fallback as bases padrão configuradas no servidor (`data/reference_vendors.csv` e, quando presente, `data/reference_catalog.xlsx`).

---

## 6. Massa de Dados Sintética (`scripts/generate_sample_pdfs.py`)

O script gera 10 PDFs realistas em `data/sample_pdfs/` com layouts distintos entre fornecedores (tabelas com cabeçalhos variados, formato de pedido com coluna `"Qtd. Cx"`, formato de ordem de serviço sem grade), garantindo zero uso de dados confidenciais:
1. `01_nf_limpa_padrao.pdf` — NF limpa, data `DD/MM/YYYY`, sem `cost_center` (resolvido deterministicamente) → `AUTO_APPROVED`.
2. `02_pedido_coluna_custom.pdf` — Pedido com coluna `"Qtd. Cx"` (testa `MappingHints`) e SKUs no catálogo → `AUTO_APPROVED`.
3. `03_nf_soma_divergente.pdf` — Soma dos itens não bate com o total (`TOTAL_MISMATCH`) → `NEEDS_HUMAN_REVIEW`.
4. `04_nf_cnpj_invalido.pdf` — Dígito verificador de CNPJ inválido (`INVALID_CNPJ`) → `REJECTED`.
5. `05_nf_acima_teto.pdf` — Valor acima do teto do contrato (`EXCEEDS_CONTRACT_CEILING`) → `NEEDS_HUMAN_REVIEW`.
6. `06_nf_contrato_suspenso.pdf` — Fornecedor suspenso na base (`INACTIVE_CONTRACT`) → `NEEDS_HUMAN_REVIEW`.
7. `07_nf_fornecedor_desconhecido.pdf` — CNPJ válido ausente em `reference_vendors.csv` (`VENDOR_NOT_IN_REFERENCE`) → `NEEDS_HUMAN_REVIEW`.
8. `08_nf_sku_sem_match.pdf` — Item ausente em `reference_catalog.xlsx` (`SKU_NOT_IN_CATALOG`) → `NEEDS_HUMAN_REVIEW`.
9. `09_nf_duplicada.pdf` — Mesmo `(vendor_cnpj, invoice_number)` da `01_nf_limpa_padrao.pdf` (`DUPLICATE_DOCUMENT`) → `REJECTED`.
10. `10_nf_data_futura_valor_invalido.pdf` — Data de emissão futura / valor não positivo (`FUTURE_ISSUE_DATE` / `NON_POSITIVE_AMOUNT`) → `NEEDS_HUMAN_REVIEW`.

---

## 7. Mini-UI Web HITL & Endpoints FastAPI

- **API REST (`/docs`):** `GET /health`, `POST /triage/upload` (`multipart/form-data`: PDF + CSV/XLSX opcional + `mapping_hints`), `POST /triage`, `GET /records`, `GET /review-queue`, `POST /review-queue/{doc_id}/decision`, `GET /export/erp.csv`, `GET /export/erp.xlsx`, `GET /metrics`.
- **Mini-UI Web (Jinja2 + HTMX):**
  - `GET /` (`/ui/queue`): cards de métricas do lote, formulário de upload (PDF + planilha de referência + dica de coluna), botões de download CSV/XLSX e tabela da fila HITL.
  - `GET /ui/review/{doc_id}`: tela lado a lado — texto extraído do PDF à esquerda; campos extraídos + badges vermelhos das issues + formulário de correção/justificativa + botões **Aprovar** / **Rejeitar** à direita.

---

## 8. Estratégia de Evals em Dois Níveis & CI

1. **Nível 1 — CI Regression Gate (`evals/run_ci_evals.py`, custo zero, roda em todo PR/push):**
   - Executa reconciliação, validação, roteamento e **cassettes de saídas reais de LLM** (incluindo alucinações e erros reais gravados) no GitHub Actions com `uv`.
   - Falha o build (`exit 1`) se `false_auto_approve_rate > 0.0` ou `routing_accuracy < 0.95`.
2. **Nível 2 — Live LLM Eval Suite (`evals/run_live_evals.py`, sob demanda):**
   - Executa os PDFs reais contra modelo real (ex.: **Ollama local** e/ou **Gemini Flash free tier**), gerando tabela comparativa reproduzível (`field_accuracy`, `routing_accuracy`, `false_auto_approve_rate`, latência p95 e custo estimado por 1.000 documentos) para publicação no `README.md`.

---

## 9. Plano de Execução
O detalhamento operacional passo a passo dos 6 marcos está em `docs/TODO.md`, seguindo a regra de concluir e testar 1 marco por vez.
