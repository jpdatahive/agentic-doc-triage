"""Pluggable document extractors: zero-cost Offline/Cassette and OpenAI-compatible LLM."""

from __future__ import annotations

import json
import os
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from openai import OpenAI

from app.schemas import DocumentInput, ExtractedInvoice, LineItem, MappingHints, ValidationIssue

load_dotenv()

# Approximate USD per 1M tokens (input, output) for common cloud providers.
# Local Ollama models default to (0.0, 0.0).
_MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.0-flash": (0.10, 0.40),
    "llama-3.3-70b-versatile": (0.59, 0.79),
}

_SYSTEM_PROMPT = """You are a strict B2B document data extractor for an ERP pipeline.
Extract structured invoice or purchase-order fields from the provided document text.

CRITICAL RULES:
1. Return ONLY a valid JSON object matching the exact schema below — no prose, no markdown fences.
2. NEVER fabricate, guess, or "fix" numbers, totals, subtotals, dates, or CNPJs.
3. Copy values faithfully as printed in the source document, even if line items do not add up to the total.
4. If a field is absent or unreadable in the document, set it to null (or [] for line_items).
5. Preserve Brazilian dates or convert only if unambiguous; keep raw CNPJ digits/formatting as printed.

JSON schema:
{
  "document_type": "NF-e | NFS-e | Pedido de Compra",
  "invoice_number": "string or null",
  "vendor_name": "string or null",
  "vendor_cnpj": "string or null",
  "issue_date": "string or null",
  "currency": "BRL",
  "cost_center": "string or null",
  "total_amount": number or null,
  "extractor_notes": "string",
  "line_items": [
    {
      "sku": "string or null",
      "description": "string",
      "quantity": number,
      "unit_of_measure": "string or null",
      "units_per_pack": number or null,
      "unit_price": number,
      "subtotal": number
    }
  ]
}
"""


def _parse_number(raw: str) -> float:
    """Parse numeric strings in either 1,500.00 or 1.500,00 format."""
    cleaned = re.sub(r"[^\d.,-]", "", raw.strip())
    if not cleaned:
        raise ValueError(f"Cannot parse empty number from '{raw}'")
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        parts = cleaned.split(",")
        if len(parts[-1]) == 2:
            cleaned = cleaned.replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    return float(cleaned)


def _strip_json_fences(raw_content: str) -> str:
    """Defensively strip <think> blocks, markdown fences, and prose from LLM JSON output."""
    text = re.sub(r"<think>[\s\S]*?</think>", "", raw_content, flags=re.IGNORECASE).strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
    if fence_match:
        text = fence_match.group(1).strip()

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


def _estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    model_lower = model.lower()
    for key, (in_rate, out_rate) in _MODEL_PRICING_PER_1M.items():
        if key in model_lower:
            cost = (prompt_tokens / 1_000_000) * in_rate + (
                completion_tokens / 1_000_000
            ) * out_rate
            return round(cost, 6)
    return 0.0


class DocumentExtractor(ABC):
    """Abstract interface for structured document extraction."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Identifier of the active extraction provider."""

    @abstractmethod
    def extract(
        self,
        doc: DocumentInput,
        previous: ExtractedInvoice | None = None,
        feedback: list[ValidationIssue] | None = None,
    ) -> ExtractedInvoice:
        """Extract structured invoice data from a ``DocumentInput``."""


class OfflineExtractor(DocumentExtractor):
    """Zero-cost deterministic extractor with optional recorded LLM cassette playback.

    Never fabricates financial figures or masks arithmetic discrepancies,
    even when invoked during a ``self_correct`` retry.
    """

    def __init__(
        self,
        cassettes_dir: Path | str | None = None,
        cassettes: dict[str, Any] | None = None,
    ) -> None:
        self._cassettes_dir = Path(cassettes_dir) if cassettes_dir else None
        self._cassettes = cassettes or {}

    @property
    def provider_name(self) -> str:
        return "offline"

    def _load_cassette(
        self,
        doc: DocumentInput,
        attempt: int,
    ) -> ExtractedInvoice | None:
        keys = [doc.filename, Path(doc.filename).stem, doc.doc_id]
        raw_entry: Any = None
        for key in keys:
            if key in self._cassettes:
                raw_entry = self._cassettes[key]
                break

        if raw_entry is None and self._cassettes_dir and self._cassettes_dir.exists():
            for stem in (Path(doc.filename).stem, doc.doc_id):
                candidate = self._cassettes_dir / f"{stem}.json"
                if candidate.exists():
                    raw_entry = json.loads(candidate.read_text(encoding="utf-8"))
                    break

        if raw_entry is None:
            return None

        if isinstance(raw_entry, list):
            if not raw_entry:
                return None
            payload = raw_entry[min(attempt, len(raw_entry) - 1)]
        else:
            payload = raw_entry

        return ExtractedInvoice.model_validate(payload)

    def _find_col(
        self,
        headers: list[str],
        hint: str | None,
        fallbacks: tuple[str, ...],
    ) -> int | None:
        normalized_headers = [h.strip().lower() for h in headers]
        if hint:
            hint_lower = hint.strip().lower()
            for idx, h in enumerate(normalized_headers):
                if hint_lower == h or hint_lower in h:
                    return idx

        for token in fallbacks:
            for idx, h in enumerate(normalized_headers):
                if token in h:
                    return idx
        return None

    def _parse_tables(
        self,
        raw_text: str,
        mapping_hints: MappingHints | None,
    ) -> list[LineItem]:
        items: list[LineItem] = []
        blocks = re.findall(r"\[TABLE\]\s*([\s\S]*?)\s*\[/TABLE\]", raw_text)
        for block in blocks:
            rows = [line.strip() for line in block.splitlines() if line.strip()]
            if len(rows) < 2:
                continue
            headers = [cell.strip() for cell in rows[0].split("|")]

            sku_idx = self._find_col(
                headers,
                mapping_hints.sku_column_hint if mapping_hints else None,
                ("sku", "cod", "código", "codigo"),
            )
            desc_idx = self._find_col(headers, None, ("descricao", "descrição", "produto", "item"))
            qty_idx = self._find_col(
                headers,
                mapping_hints.qty_column_hint if mapping_hints else None,
                ("qtd", "quant", "qty"),
            )
            pack_idx = self._find_col(
                headers,
                mapping_hints.pack_size_column_hint if mapping_hints else None,
                ("un/cx", "itens/cx", "emb", "pack"),
            )
            price_idx = self._find_col(
                headers,
                mapping_hints.price_column_hint if mapping_hints else None,
                ("valor unit", "preco unit", "preço unit", "preco un", "unit"),
            )
            sub_idx = self._find_col(headers, None, ("subtotal", "total item", "total"))

            if qty_idx is None or price_idx is None or sub_idx is None:
                continue

            qty_header_lower = headers[qty_idx].lower()
            inferred_uom: str | None = None
            if mapping_hints and mapping_hints.qty_unit_hint == "box":
                inferred_uom = "CX"
            elif mapping_hints and mapping_hints.qty_unit_hint == "unit":
                inferred_uom = "UN"
            elif "cx" in qty_header_lower or "caixa" in qty_header_lower:
                inferred_uom = "CX"
            elif "un" in qty_header_lower:
                inferred_uom = "UN"

            for data_row in rows[1:]:
                cells = [c.strip() for c in data_row.split("|")]
                needed_max = max(idx for idx in (qty_idx, price_idx, sub_idx) if idx is not None)
                if len(cells) <= needed_max:
                    continue
                try:
                    qty_val = _parse_number(cells[qty_idx])
                    price_val = _parse_number(cells[price_idx])
                    sub_val = _parse_number(cells[sub_idx])
                except ValueError:
                    continue
                if qty_val <= 0:
                    continue

                pack_val: float | None = None
                if pack_idx is not None and pack_idx < len(cells) and cells[pack_idx]:
                    try:
                        parsed_pack = _parse_number(cells[pack_idx])
                        if parsed_pack > 0:
                            pack_val = parsed_pack
                    except ValueError:
                        pack_val = None

                sku_val = cells[sku_idx] if sku_idx is not None and sku_idx < len(cells) else None
                desc_val = (
                    cells[desc_idx]
                    if desc_idx is not None and desc_idx < len(cells) and cells[desc_idx]
                    else (sku_val or "Item")
                )

                items.append(
                    LineItem(
                        sku=sku_val or None,
                        description=desc_val,
                        quantity=qty_val,
                        unit_of_measure=inferred_uom,
                        units_per_pack=pack_val,
                        unit_price=price_val,
                        subtotal=sub_val,
                    )
                )
        return items

    def _parse_service_bullets(self, raw_text: str) -> list[LineItem]:
        items: list[LineItem] = []
        pattern = re.compile(
            r"-\s*\[(?P<sku>[^\]]+)\]\s*(?P<desc>[^|]+)\|\s*Qtd:\s*(?P<qty>[\d.,]+)\s*"
            r"\|\s*Unit:\s*R\$\s*(?P<unit>[\d.,]+)\s*\|\s*Subtotal:\s*R\$\s*(?P<sub>[\d.,]+)",
            flags=re.IGNORECASE,
        )
        for match in pattern.finditer(raw_text):
            qty = _parse_number(match.group("qty"))
            if qty <= 0:
                continue
            items.append(
                LineItem(
                    sku=match.group("sku").strip(),
                    description=match.group("desc").strip(),
                    quantity=qty,
                    unit_price=_parse_number(match.group("unit")),
                    subtotal=_parse_number(match.group("sub")),
                )
            )
        return items

    def extract(
        self,
        doc: DocumentInput,
        previous: ExtractedInvoice | None = None,
        feedback: list[ValidationIssue] | None = None,
    ) -> ExtractedInvoice:
        attempt = 1 if previous is not None else 0
        cassette_result = self._load_cassette(doc, attempt=attempt)
        if cassette_result is not None:
            return cassette_result

        text = doc.raw_text or ""
        if not text.strip():
            return ExtractedInvoice(extractor_notes="Empty document text; no fields extracted.")

        # Document type
        doc_type = "NF-e"
        if re.search(r"PEDIDO DE COMPRA|ROMANEIO", text, flags=re.IGNORECASE):
            doc_type = "Pedido de Compra"
        elif re.search(r"NFS-e|ORDEM DE SERVICO", text, flags=re.IGNORECASE):
            doc_type = "NFS-e"

        def _extract_field(pattern: str) -> str | None:
            match = re.search(pattern, text, flags=re.IGNORECASE)
            if not match:
                return None
            val = match.group(1).strip()
            return val if val and val.upper() != "N/A" else None

        vendor_name = _extract_field(r"(?:Fornecedor|Prestador|Razao Social):\s*([^\n|]+)")
        vendor_cnpj = _extract_field(r"CNPJ:\s*([0-9./-]+)")
        invoice_number = _extract_field(
            r"(?:Numero do Documento|Numero NFS-e|Pedido N\.?):\s*([^\n|]+)"
        )
        issue_date = _extract_field(r"(?:Data de Emissao|Emissao):\s*([^\n|]+)")
        cost_center = _extract_field(r"(?:Centro de Custo|CC):\s*([^\n|]+)")

        total_amount: float | None = None
        total_match = re.search(
            r"(?:VALOR TOTAL(?: DOS SERVICOS| DO PEDIDO)?|TOTAL DO PEDIDO):\s*R\$\s*([\d.,-]+)",
            text,
            flags=re.IGNORECASE,
        )
        if total_match:
            try:
                total_amount = _parse_number(total_match.group(1))
            except ValueError:
                total_amount = None

        items = self._parse_tables(text, doc.mapping_hints)
        if not items:
            items = self._parse_service_bullets(text)

        return ExtractedInvoice(
            document_type=doc_type,
            invoice_number=invoice_number,
            vendor_name=vendor_name,
            vendor_cnpj=vendor_cnpj,
            issue_date=issue_date,
            currency="BRL",
            line_items=items,
            total_amount=total_amount,
            cost_center=cost_center,
            extractor_notes="Extracted deterministically by OfflineExtractor.",
        )


class LLMExtractor(DocumentExtractor):
    """Lean OpenAI-compatible extractor (Ollama local, Gemini, Groq, OpenRouter)."""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        client: Any | None = None,
    ) -> None:
        self._base_url = base_url or os.getenv("LLM_BASE_URL", "http://localhost:11434/v1")
        self._api_key = api_key or os.getenv("LLM_API_KEY", "ollama")
        self._model = model or os.getenv("LLM_MODEL", "qwen2.5:7b")
        resolved_timeout = (
            timeout if timeout is not None else float(os.getenv("LLM_TIMEOUT_SECONDS", "30"))
        )
        self._client = client or OpenAI(
            base_url=self._base_url,
            api_key=self._api_key,
            timeout=resolved_timeout,
            max_retries=1,
        )

    @property
    def provider_name(self) -> str:
        return f"llm:{self._model}"

    def _build_user_prompt(
        self,
        doc: DocumentInput,
        previous: ExtractedInvoice | None,
        feedback: list[ValidationIssue] | None,
    ) -> str:
        sections = [f"Filename: {doc.filename}"]

        if doc.mapping_hints:
            hints_payload = doc.mapping_hints.model_dump(exclude_none=True)
            if hints_payload:
                sections.append(
                    "Analyst mapping hints (use these column/unit semantics):\n"
                    + json.dumps(hints_payload, ensure_ascii=False)
                )

        sections.append(f"Source document text:\n---\n{doc.raw_text}\n---")

        if previous is not None and feedback:
            issues_summary = "\n".join(
                f"- [{issue.code}] ({issue.field}): {issue.message}" for issue in feedback
            )
            sections.append(
                "RETRY INSTRUCTIONS — Your previous extraction failed deterministic validation:\n"
                f"{issues_summary}\n\n"
                f"Previous extraction JSON:\n{previous.model_dump_json()}\n\n"
                "Re-inspect the original document text carefully. Fix any misread digits, "
                "missed rows, or missing required fields ONLY if clearly present in the text. "
                "NEVER fabricate numbers or force line items to match the total if the source "
                "document itself is inconsistent."
            )

        return "\n\n".join(sections)

    def extract(
        self,
        doc: DocumentInput,
        previous: ExtractedInvoice | None = None,
        feedback: list[ValidationIssue] | None = None,
    ) -> ExtractedInvoice:
        user_prompt = self._build_user_prompt(doc, previous=previous, feedback=feedback)
        try:
            response = self._client.chat.completions.create(
                model=self._model,
                temperature=0,
                messages=[
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
            )
        except Exception as exc:
            raise RuntimeError(
                f"LLM provider '{self._model}' request failed: {exc}"
            ) from exc

        raw_content = response.choices[0].message.content or "{}"
        cleaned_json = _strip_json_fences(raw_content)
        try:
            extracted = ExtractedInvoice.model_validate_json(cleaned_json)
        except Exception as exc:
            raise RuntimeError(
                f"LLM provider '{self._model}' returned invalid JSON schema: {exc}"
            ) from exc

        usage = getattr(response, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        cost_usd = _estimate_cost_usd(self._model, prompt_tokens, completion_tokens)

        return extracted.model_copy(
            update={
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "estimated_cost_usd": cost_usd,
            }
        )


def build_extractor(
    provider: str = "auto",
    cassettes_dir: Path | str | None = None,
) -> DocumentExtractor:
    """Factory that builds the requested extractor provider."""
    selected = (provider or "auto").strip().lower()
    if selected == "auto":
        env_provider = os.getenv("EXTRACTOR_PROVIDER", "auto").strip().lower()
        if env_provider in ("offline", "llm"):
            selected = env_provider
        elif os.getenv("LLM_BASE_URL") and os.getenv("LLM_MODEL"):
            selected = "llm"
        else:
            selected = "offline"

    if selected == "offline":
        return OfflineExtractor(cassettes_dir=cassettes_dir)
    if selected == "llm":
        return LLMExtractor()

    raise ValueError(f"Unknown extractor provider '{provider}'. Expected 'auto', 'offline', or 'llm'.")
