# Brand & Diagram Style Guide — Agentic Document Triage

Guia de identidade visual extraído diretamente de [templates/base.html](../templates/base.html) para manter **diagramas de arquitetura, fluxogramas, SVGs, slides e ilustrações técnicas** 100% consistentes com a interface da aplicação.

---

## 1. Direção Estética

**Estilo:** *Industrial Swiss / Brutalist Back-Office Editorial*

- **Visual limpo, técnico e auditável:** transmite precisão financeira e determinismo, sem aparência "genérica de SaaS roxo/gradiente".
- **Alto contraste e geometria rígida:** caixas retangulares com cantos retos (`border-radius: 0px`), bordas bem definidas (`1.5px` a `2px`), fundo papel quente no modo claro (`#F2F0E8`) e grafite fosco no modo escuro (`#121211`).
- **Zero ornamentos desnecessários:** sem gradientes, sem *glassmorphism*, sem *drop-shadows* borrados e sem ícones 3D.
- **Sinalização por cor estritamente semântica:** quase toda a composição é monocromática (papel + tinta); **verde** indica conformidade/aprovação/ERP e **vermelho** indica exceção HITL, alerta determinístico ou bloqueio de compliance.

---

## 2. Paleta de Cores (Light & Dark Mode)

| Token CSS | Light Mode (Padrão) | Dark Mode | Uso em Diagramas |
| :--- | :--- | :--- | :--- |
| `--bg` | `#F2F0E8` | `#121211` | Canvas / fundo geral do diagrama |
| `--surface` | `#F9F8F3` | `#1A1A18` | Fundo de nós padrão, cards e containers |
| `--surface-alt` | `#EAE7DC` | `#22221F` | Cabeçalhos de grupo/subgraph, zonas secundárias, blocos de texto |
| `--ink` | `#141413` | `#F2F0E8` | Texto principal, rótulos de nós e títulos |
| `--muted` | `#6C6960` | `#9D9A90` | Subtítulos, anotações, metadados, labels de arestas |
| `--border` | `#141413` | `#F2F0E8` | Bordas principais (`2px`), setas principais e divisórias fortes |
| `--border-soft` | `#C9C5B8` | `#3A3832` | Bordas secundárias (`1px–1.5px`), grades, subgrupos discretos |
| `--green` | `#0E7A4B` | `#38C182` | Borda e texto de nós aprovados, conformidade OK e lote ERP |
| `--green-bg` | `#E7F4EE` | `#102A1E` | Preenchimento de nós `AUTO_APPROVED`, `HUMAN_APPROVED` e `ERPBatch` |
| `--red` | `#D11A2A` | `#F04757` | Borda e texto de alertas críticos, fila HITL e bloqueios (`REJECTED`) |
| `--red-bg` | `#FBE9EB` | `#2D1418` | Preenchimento de nós de exceção, `NEEDS_HUMAN_REVIEW` e hard blocks |
| `--btn-primary-bg` | `#141413` | `#F2F0E8` | Fundo de nós invertidos (ponto de entrada, etapa ativa ou destaque) |
| `--btn-primary-fg` | `#F9F8F3` | `#121211` | Texto sobre nós invertidos |

---

## 3. Semântica Visual para Diagramas de Arquitetura

Para reforçar a tese central do projeto (*fronteira rígida entre onde termina o LLM e onde começa o código determinístico*), siga este mapeamento visual em todos os diagramas:

| Papel no Sistema | Preenchimento (Light / Dark) | Borda | Estilo da Borda |
| :--- | :--- | :--- | :--- |
| **Entrada / Trigger** (PDFs, Planilhas, CLI, API) | `#141413` / `#F2F0E8` (invertido) | `--border` | Sólida `2px` |
| **Camada Determinística (Python)** (`ingest`, `normalize`, `reconcile`, `validate`, `store`) | `#F9F8F3` / `#1A1A18` (`--surface`) | `--border` | Sólida `2px` |
| **Camada Não-Determinística (LLM)** (`extract`, `self_correct`) | `#EAE7DC` / `#22221F` (`--surface-alt`) | `--border` | **Tracejada `2px` (`stroke-dasharray: 6 4`)** |
| **Aprovado / Saída ERP** (`AUTO_APPROVED`, `HUMAN_APPROVED`, `ERPBatch`) | `#E7F4EE` / `#102A1E` (`--green-bg`) | `--green` | Sólida `2px` |
| **Exceção HITL / Revisão** (`NEEDS_HUMAN_REVIEW`, alertas críticos) | `#FBE9EB` / `#2D1418` (`--red-bg`) | `--red` | Sólida `1.5px` |
| **Hard Compliance Block** (`REJECTED`, `INVALID_CNPJ`, `DUPLICATE_DOCUMENT`) | `#FBE9EB` / `#2D1418` (`--red-bg`) | `--red` | Sólida `2px` (ou dupla) |
| **Fronteira LLM ↔ Determinístico** (linha divisória no diagrama) | — | `--red` ou `--border` | Tracejada `2px` com label `HARD BOUNDARY` |

---

## 4. Tipografia & Micro-estilo

### Fontes Oficiais
- **Display (Títulos, cabeçalhos de painel, nomes de estágio, KPIs):**
  `'Big Shoulders Display', 'Arial Narrow', Impact, sans-serif`
  - Pesos: `700` / `800`
  - Sempre em `UPPERCASE`, `letter-spacing: 0.03em` a `0.04em`, `line-height: 1.0–1.1`.
- **Mono (Corpo, rótulos de nós, campos técnicos, códigos de issue, setas):**
  `'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace`
  - Pesos: `400` (corpo/detalhe), `600`–`700` (badges, títulos internos, botões).

### Convenções Editoriais da Marca
- **Numeração com zero à esquerda:** `01`, `02`, `03` (ex.: `01 // INGEST`, `02 // EXTRACT`).
- **Separador de seção:** barra dupla `//` (ex.: `PASSO 02 // REVISAR EXCEÇÕES HITL`).
- **Tags/estados entre colchetes:** `[ OK ]`, `[ ALERTA CRÍTICO ]`, `[ MODO ESCURO ]`, `[ 1 RETRY ]`.
- **Setas tipográficas:** `→` e `↗` em vez de emojis.
- **Códigos de domínio em `UPPER_SNAKE_CASE`:** `AUTO_APPROVED`, `NEEDS_HUMAN_REVIEW`, `EXCEEDS_CONTRACT_CEILING`, `DUPLICATE_DOCUMENT`.

---

## 5. Geometria, Espaçamento & Conectores

- **Raio de borda (`border-radius`):**
  - `0px` para nós, subgraphs, containers, painéis e caixas de alerta.
  - `2px–3px` exclusivamente para *badges* pequenos de status.
- **Espessura de linha:**
  - Containers principais / alertas críticos: `2px`
  - Divisórias internas / conectores principais: `1.5px`
  - Grades auxiliares / badges: `1px`
- **Conectores (setas):**
  - Prefira linhas **ortogonais (90°)** ou retas curtas. Evite curvas orgânicas exageradas.
  - Fluxo principal: linha sólida `--border` (`1.5px–2px`).
  - Loop de `self_correct` / retry condicional: linha tracejada `--red` ou `--muted` com rótulo explícito (`recoverable=True & retries < 1`).
- **Margens e respiro:** padding interno generoso (`14px–20px` nos containers, `24px–32px` de margem externa no canvas).

---

## 6. Snippets Prontos para Diagramas

### 6.1 Mermaid — Light Mode (Padrão para README / Docs)

```mermaid
%%{init: {
  "theme": "base",
  "flowchart": { "curve": "linear", "nodeSpacing": 40, "rankSpacing": 50 },
  "themeVariables": {
    "background": "#F2F0E8",
    "fontFamily": "JetBrains Mono, ui-monospace, monospace",
    "fontSize": "12px",
    "primaryColor": "#F9F8F3",
    "primaryTextColor": "#141413",
    "primaryBorderColor": "#141413",
    "lineColor": "#141413",
    "secondaryColor": "#EAE7DC",
    "tertiaryColor": "#F2F0E8",
    "clusterBkg": "#EAE7DC",
    "clusterBorder": "#141413",
    "edgeLabelBackground": "#F2F0E8"
  }
}}%%
flowchart LR
    classDef primary fill:#141413,stroke:#141413,stroke-width:2px,color:#F9F8F3
    classDef det fill:#F9F8F3,stroke:#141413,stroke-width:2px,color:#141413
    classDef llm fill:#EAE7DC,stroke:#141413,stroke-width:2px,stroke-dasharray:6 4,color:#141413
    classDef ok fill:#E7F4EE,stroke:#0E7A4B,stroke-width:2px,color:#0E7A4B
    classDef alert fill:#FBE9EB,stroke:#D11A2A,stroke-width:2px,color:#D11A2A

    IN["01 // PDFs + PLANILHAS"]:::primary
    EXT["02 // LLM EXTRACT<br/>(Não-determinístico)"]:::llm
    DET["03 // NORMALIZE &amp; VALIDATE<br/>(100% Determinístico)"]:::det
    OK["AUTO_APPROVED<br/>→ ERP BATCH"]:::ok
    HITL["NEEDS_HUMAN_REVIEW /<br/>REJECTED"]:::alert

    IN --> EXT --> DET
    DET -->|"0 issues críticos"| OK
    DET -->|"issues / hard block"| HITL
```

### 6.2 Mermaid — Dark Mode (Slides / Portfolios Escuros)

```mermaid
%%{init: {
  "theme": "base",
  "flowchart": { "curve": "linear", "nodeSpacing": 40, "rankSpacing": 50 },
  "themeVariables": {
    "background": "#121211",
    "fontFamily": "JetBrains Mono, ui-monospace, monospace",
    "fontSize": "12px",
    "primaryColor": "#1A1A18",
    "primaryTextColor": "#F2F0E8",
    "primaryBorderColor": "#F2F0E8",
    "lineColor": "#F2F0E8",
    "secondaryColor": "#22221F",
    "tertiaryColor": "#121211",
    "clusterBkg": "#22221F",
    "clusterBorder": "#F2F0E8",
    "edgeLabelBackground": "#121211"
  }
}}%%
flowchart LR
    classDef primary fill:#F2F0E8,stroke:#F2F0E8,stroke-width:2px,color:#121211
    classDef det fill:#1A1A18,stroke:#F2F0E8,stroke-width:2px,color:#F2F0E8
    classDef llm fill:#22221F,stroke:#F2F0E8,stroke-width:2px,stroke-dasharray:6 4,color:#F2F0E8
    classDef ok fill:#102A1E,stroke:#38C182,stroke-width:2px,color:#38C182
    classDef alert fill:#2D1418,stroke:#F04757,stroke-width:2px,color:#F04757

    IN["01 // PDFs + PLANILHAS"]:::primary
    EXT["02 // LLM EXTRACT<br/>(Não-determinístico)"]:::llm
    DET["03 // NORMALIZE &amp; VALIDATE<br/>(100% Determinístico)"]:::det
    OK["AUTO_APPROVED<br/>→ ERP BATCH"]:::ok
    HITL["NEEDS_HUMAN_REVIEW /<br/>REJECTED"]:::alert

    IN --> EXT --> DET
    DET -->|"0 issues críticos"| OK
    DET -->|"issues / hard block"| HITL
```

### 6.3 Prompt-Base para Gerar Diagramas (SVG, Excalidraw, Figma ou IA)

> Use o estilo **Industrial Swiss / Brutalist Editorial** do projeto *Agentic Document Triage*:
> - **Canvas:** `#F2F0E8` (Light) ou `#121211` (Dark).
> - **Superfícies:** `#F9F8F3` / `#EAE7DC` (Light) ou `#1A1A18` / `#22221F` (Dark).
> - **Texto e bordas:** `#141413` (Light) ou `#F2F0E8` (Dark), com texto secundário `#6C6960` / `#9D9A90`.
> - **Semântica estrita:** verde (`#0E7A4B` / `#E7F4EE` no Light; `#38C182` / `#102A1E` no Dark) apenas para aprovação/ERP; vermelho (`#D11A2A` / `#FBE9EB` no Light; `#F04757` / `#2D1418` no Dark) apenas para exceções HITL, alertas e hard blocks.
> - **Tipografia:** `Big Shoulders Display` (bold/extrabold, UPPERCASE) para cabeçalhos e `JetBrains Mono` para labels técnicos.
> - **Geometria:** cantos retos (`0px`), bordas `2px` sólidas para módulos determinísticos, bordas `2px` tracejadas para nós de LLM, conectores ortogonais, zero gradientes, zero sombras borradas e zero emojis.

---

## 7. Do's & Don'ts

| Fazer (Do) | Evitar (Don't) |
| :--- | :--- |
| Usar borda **tracejada** nos nós de LLM e **sólida** nos módulos determinísticos para explicitar a fronteira arquitetural. | Misturar azul/roxo/laranja/amarelo decorativos que não existem na paleta do projeto. |
| Usar `UPPERCASE` com numeração `01 //`, `02 //` nos cabeçalhos de estágio. | Usar cantos arredondados grandes (`12px+`), sombras suaves ou gradientes. |
| Reservar vermelho exclusivamente para alertas, exceções HITL e bloqueios; verde exclusivamente para aprovação e ERP. | Usar emojis no lugar de tags `[ OK ]`, `[ RETRY ]` ou setas `→`. |
| Manter labels curtos e técnicos, usando os nomes reais dos módulos/estados (`AUTO_APPROVED`, `INVALID_CNPJ`, `erp_batches`). | Encher os nós com parágrafos longos que quebram o grid monoespaçado. |
