"""Generate realistic synthetic B2B PDF fixtures for document triage.

Produces 12 synthetic PDFs in ``data/sample_pdfs/`` covering clean invoices,
vendor-specific column headers (mapping hints), packaging/unit-conversion
orders (boxes vs. units vs. items-per-box), arithmetic discrepancies,
invalid CNPJs, contract ceiling breaches, suspended/unknown vendors,
unmatched SKUs, duplicates, and future-date / non-positive-amount edge cases.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from fpdf import FPDF

ROOT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = ROOT_DIR / "data" / "sample_pdfs"
MESSY_OUTPUT_DIR = ROOT_DIR / "data" / "messy_pdfs"


@dataclass(frozen=True)
class SampleItem:
    sku: str
    description: str
    quantity: float
    unit_price: float
    subtotal: float
    units_per_pack: float | None = None


@dataclass(frozen=True)
class SampleDocumentSpec:
    filename: str
    layout: Literal[
        "nfe_standard",
        "po_custom_col",
        "service_order",
        "po_units_per_box",
        "po_boxes_times_pack",
    ]
    document_type: str
    invoice_number: str
    vendor_name: str
    vendor_cnpj: str
    issue_date: str
    cost_center: str | None
    items: list[SampleItem]
    total_amount: float
    notes: str = ""
    qty_header: str = "Qtd"
    pack_header: str = "Un/Cx"
    price_header: str = "Valor Unit."
    sku_header: str = "SKU"


SAMPLE_DOCS: list[SampleDocumentSpec] = [
    SampleDocumentSpec(
        filename="01_nf_limpa_padrao.pdf",
        layout="nfe_standard",
        document_type="NF-e",
        invoice_number="NF-2026-0001",
        vendor_name="Alpha Suprimentos Industriais Ltda",
        vendor_cnpj="12.345.678/0001-95",
        issue_date="15/11/2026",
        cost_center=None,
        items=[
            SampleItem("SUP-001", "Luva Nitrilica Industrial (Cx 100un)", 10, 85.00, 850.00),
            SampleItem("SUP-002", "Oculos de Protecao Incolor CA-11268", 20, 32.50, 650.00),
        ],
        total_amount=1500.00,
        notes="Entrega padrao no almoxarifado central. Pagamento 30 dias.",
    ),
    SampleDocumentSpec(
        filename="02_pedido_coluna_custom.pdf",
        layout="po_custom_col",
        document_type="Pedido de Compra",
        invoice_number="PC-2026-0142",
        vendor_name="Beta Embalagens e Logistica S.A.",
        vendor_cnpj="23.456.789/0001-95",
        issue_date="18/11/2026",
        cost_center="CC-LOG-200",
        items=[
            SampleItem("EMB-101", "Caixa Papelao Onda Dupla 40x30x25cm", 50, 42.00, 2100.00),
            SampleItem("EMB-102", "Filme Stretch 500mm x 25mic (Bobina)", 30, 65.00, 1950.00),
        ],
        total_amount=4050.00,
        notes="Romaneio com coluna de quantidade em caixas (Qtd. Cx).",
        qty_header="Qtd. Cx",
        price_header="Preco Unit.",
        sku_header="Cod. Item",
    ),
    SampleDocumentSpec(
        filename="03_nf_soma_divergente.pdf",
        layout="nfe_standard",
        document_type="NF-e",
        invoice_number="NF-2026-0003",
        vendor_name="Alpha Suprimentos Industriais Ltda",
        vendor_cnpj="12.345.678/0001-95",
        issue_date="20/11/2026",
        cost_center="CC-OPS-100",
        items=[
            SampleItem("SUP-001", "Luva Nitrilica Industrial (Cx 100un)", 10, 85.00, 850.00),
            SampleItem("SUP-003", "Fita Demarcacao de Solo 48mmx30m", 15, 28.00, 420.00),
        ],
        total_amount=1520.00,  # Intentional R$ 250.00 mismatch vs sum 1270.00
        notes="Inclui taxa avulsa nao discriminada nos itens.",
    ),
    SampleDocumentSpec(
        filename="04_nf_cnpj_invalido.pdf",
        layout="nfe_standard",
        document_type="NF-e",
        invoice_number="NF-2026-0004",
        vendor_name="Alpha Suprimentos Industriais Ltda",
        vendor_cnpj="12.345.678/0001-99",  # Invalid check digit (mod 11)
        issue_date="21/11/2026",
        cost_center="CC-OPS-100",
        items=[
            SampleItem("SUP-002", "Oculos de Protecao Incolor CA-11268", 10, 32.50, 325.00),
        ],
        total_amount=325.00,
        notes="Documento emitido com erro de digitacao no CNPJ do emissor.",
    ),
    SampleDocumentSpec(
        filename="05_nf_acima_teto.pdf",
        layout="nfe_standard",
        document_type="NF-e",
        invoice_number="NF-2026-0005",
        vendor_name="Gama Tecnologia Corporativa Ltda",
        vendor_cnpj="34.567.890/0001-30",
        issue_date="22/11/2026",
        cost_center="CC-TI-300",
        items=[
            SampleItem("TI-201", 'Notebook Corporativo 14" 16GB/512GB', 5, 5400.00, 27000.00),
            SampleItem("TI-202", 'Monitor LED 27" IPS Full HD', 4, 1250.00, 5000.00),
        ],
        total_amount=32000.00,  # Exceeds Gama ceiling of R$ 25,000.00
        notes="Renovacao de estacoes de trabalho - lote Q4.",
    ),
    SampleDocumentSpec(
        filename="06_nf_contrato_suspenso.pdf",
        layout="service_order",
        document_type="NFS-e",
        invoice_number="NFS-2026-0006",
        vendor_name="Delta Manutencao Predial Ltda",
        vendor_cnpj="45.678.901/0001-75",  # Status: suspended
        issue_date="25/11/2026",
        cost_center="CC-FAC-400",
        items=[
            SampleItem("FAC-301", "Manutencao Preventiva Sistema HVAC", 1, 3800.00, 3800.00),
        ],
        total_amount=3800.00,
        notes="Servico executado na unidade matriz - bloco B.",
    ),
    SampleDocumentSpec(
        filename="07_nf_fornecedor_desconhecido.pdf",
        layout="nfe_standard",
        document_type="NFS-e",
        invoice_number="NF-2026-0007",
        vendor_name="Omega Servicos Especializados Ltda",
        vendor_cnpj="56.789.012/0001-00",  # Valid mod-11 CNPJ, absent from reference_vendors.csv
        issue_date="26/11/2026",
        cost_center="CC-FAC-400",
        items=[
            SampleItem("FAC-302", "Inspecao Eletrica Quadro Geral", 1, 2400.00, 2400.00),
        ],
        total_amount=2400.00,
        notes="Fornecedor contratado em carater emergencial.",
    ),
    SampleDocumentSpec(
        filename="08_nf_sku_sem_match.pdf",
        layout="nfe_standard",
        document_type="NF-e",
        invoice_number="NF-2026-0008",
        vendor_name="Beta Embalagens e Logistica S.A.",
        vendor_cnpj="23.456.789/0001-95",
        issue_date="27/11/2026",
        cost_center="CC-LOG-200",
        items=[
            SampleItem("EMB-101", "Caixa Papelao Onda Dupla 40x30x25cm", 10, 42.00, 420.00),
            SampleItem("SKU-9999", "Etiqueta Termica Especial Sem Cadastro", 5, 90.00, 450.00),
        ],
        total_amount=870.00,
        notes="Contem item novo ainda nao cadastrado no catalogo ERP.",
    ),
    SampleDocumentSpec(
        filename="09_nf_duplicada.pdf",
        layout="nfe_standard",
        document_type="NF-e",
        invoice_number="NF-2026-0001",  # Duplicate of 01_nf_limpa_padrao.pdf
        vendor_name="Alpha Suprimentos Industriais Ltda",
        vendor_cnpj="12.345.678/0001-95",
        issue_date="15/11/2026",
        cost_center=None,
        items=[
            SampleItem("SUP-001", "Luva Nitrilica Industrial (Cx 100un)", 10, 85.00, 850.00),
            SampleItem("SUP-002", "Oculos de Protecao Incolor CA-11268", 20, 32.50, 650.00),
        ],
        total_amount=1500.00,
        notes="2a via reenviada pelo financeiro do fornecedor.",
    ),
    SampleDocumentSpec(
        filename="10_nf_data_futura_valor_invalido.pdf",
        layout="nfe_standard",
        document_type="NF-e",
        invoice_number="NF-2026-0010",
        vendor_name="Alpha Suprimentos Industriais Ltda",
        vendor_cnpj="12.345.678/0001-95",
        issue_date="15/06/2029",  # Future date
        cost_center="CC-OPS-100",
        items=[
            SampleItem("SUP-003", "Fita Demarcacao de Solo 48mmx30m", 1, 0.00, 0.00),
        ],
        total_amount=0.00,  # Non-positive total
        notes="Nota de demonstracao com data futura e valor zerado.",
    ),
    SampleDocumentSpec(
        filename="11_pedido_unidades_e_itens_por_caixa.pdf",
        layout="po_units_per_box",
        document_type="Pedido de Compra",
        invoice_number="PC-2026-0211",
        vendor_name="Epsilon Atacado de Alimentos e Copa Ltda",
        vendor_cnpj="61.234.567/0001-17",
        issue_date="28/11/2026",
        cost_center="CC-ADM-500",
        items=[
            SampleItem("COP-401", "Cafe Torrado e Moido Extra Forte 500g", 120, 18.50, 2220.00, units_per_pack=12),
            SampleItem("COP-402", "Agua Mineral Sem Gas 500ml", 240, 1.75, 420.00, units_per_pack=24),
        ],
        total_amount=2640.00,
        notes="Pedido informado em unidades totais com fator Un/Cx para calculo de caixas no ERP.",
        qty_header="Qtd. Un",
        pack_header="Un/Cx",
        price_header="Preco Unit.",
        sku_header="SKU",
    ),
    SampleDocumentSpec(
        filename="12_pedido_caixas_e_itens_por_caixa.pdf",
        layout="po_boxes_times_pack",
        document_type="Pedido de Compra",
        invoice_number="PC-2026-0212",
        vendor_name="Theta Papelaria e Suprimentos Corporativos Ltda",
        vendor_cnpj="64.567.890/0001-09",
        issue_date="29/11/2026",
        cost_center="CC-ADM-500",
        items=[
            SampleItem("ESC-501", "Papel Sulfite A4 75g (Resma 500fls)", 8, 28.00, 2240.00, units_per_pack=10),
            SampleItem("ESC-502", "Caneta Esferografica Azul 1.0mm", 4, 1.50, 300.00, units_per_pack=50),
        ],
        total_amount=2540.00,
        notes="Preco unitario por unidade; total de unidades = Qtd. Cx * Itens/Cx.",
        qty_header="Qtd. Cx",
        pack_header="Itens/Cx",
        price_header="Preco Un.",
        sku_header="Cod.",
    ),
]


def _fmt_money(value: float) -> str:
    return f"{value:,.2f}"


def _fmt_qty(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.2f}"


def _render_nfe_standard(pdf: FPDF, spec: SampleDocumentSpec) -> None:
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 10, f"DOCUMENTO FISCAL - {spec.document_type}", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, f"Fornecedor: {spec.vendor_name}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, f"CNPJ: {spec.vendor_cnpj}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, f"Numero do Documento: {spec.invoice_number}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, f"Data de Emissao: {spec.issue_date}", new_x="LMARGIN", new_y="NEXT")
    if spec.cost_center:
        pdf.cell(0, 6, f"Centro de Custo: {spec.cost_center}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, "Moeda: BRL", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)

    # Items table
    col_widths = [26, 86, 18, 28, 32]
    headers = [spec.sku_header, "Descricao", spec.qty_header, spec.price_header, "Subtotal"]
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_fill_color(235, 240, 245)
    for width, header in zip(col_widths, headers):
        pdf.cell(width, 8, header, border=1, fill=True)
    pdf.ln()

    pdf.set_font("Helvetica", "", 9)
    for item in spec.items:
        pdf.cell(col_widths[0], 8, item.sku, border=1)
        pdf.cell(col_widths[1], 8, item.description[:46], border=1)
        pdf.cell(col_widths[2], 8, _fmt_qty(item.quantity), border=1, align="R")
        pdf.cell(col_widths[3], 8, _fmt_money(item.unit_price), border=1, align="R")
        pdf.cell(col_widths[4], 8, _fmt_money(item.subtotal), border=1, align="R")
        pdf.ln()

    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 8, f"VALOR TOTAL: R$ {_fmt_money(spec.total_amount)}", new_x="LMARGIN", new_y="NEXT")
    if spec.notes:
        pdf.ln(3)
        pdf.set_font("Helvetica", "I", 9)
        pdf.multi_cell(0, 5, f"Observacoes: {spec.notes}")


def _render_po_custom_col(pdf: FPDF, spec: SampleDocumentSpec) -> None:
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 10, f"ROMANEIO / {spec.document_type.upper()}", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, f"Razao Social: {spec.vendor_name} | CNPJ: {spec.vendor_cnpj}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(
        0,
        6,
        f"Pedido N.: {spec.invoice_number} | Emissao: {spec.issue_date} | CC: {spec.cost_center or 'N/A'}",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(5)

    col_widths = [26, 84, 22, 28, 30]
    headers = [spec.sku_header, "Produto", spec.qty_header, spec.price_header, "Total Item"]
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_fill_color(240, 240, 240)
    for width, header in zip(col_widths, headers):
        pdf.cell(width, 8, header, border=1, fill=True)
    pdf.ln()

    pdf.set_font("Helvetica", "", 9)
    for item in spec.items:
        pdf.cell(col_widths[0], 8, item.sku, border=1)
        pdf.cell(col_widths[1], 8, item.description[:44], border=1)
        pdf.cell(col_widths[2], 8, _fmt_qty(item.quantity), border=1, align="R")
        pdf.cell(col_widths[3], 8, _fmt_money(item.unit_price), border=1, align="R")
        pdf.cell(col_widths[4], 8, _fmt_money(item.subtotal), border=1, align="R")
        pdf.ln()

    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 8, f"TOTAL DO PEDIDO: R$ {_fmt_money(spec.total_amount)}", new_x="LMARGIN", new_y="NEXT")
    if spec.notes:
        pdf.ln(3)
        pdf.set_font("Helvetica", "", 9)
        pdf.multi_cell(0, 5, f"Notas do Fornecedor: {spec.notes}")


def _render_service_order(pdf: FPDF, spec: SampleDocumentSpec) -> None:
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 10, f"ORDEM DE SERVICO / {spec.document_type}", new_x="LMARGIN", new_y="NEXT")
    pdf.line(10, pdf.get_y(), 200, pdf.get_y())
    pdf.ln(4)

    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, f"Prestador: {spec.vendor_name}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, f"CNPJ: {spec.vendor_cnpj}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, f"Numero NFS-e: {spec.invoice_number}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, f"Data de Emissao: {spec.issue_date}", new_x="LMARGIN", new_y="NEXT")
    if spec.cost_center:
        pdf.cell(0, 6, f"Centro de Custo: {spec.cost_center}", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)

    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(0, 7, "Discriminacao dos Servicos:", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    for item in spec.items:
        pdf.cell(
            0,
            6,
            f"- [{item.sku}] {item.description} | Qtd: {_fmt_qty(item.quantity)} | "
            f"Unit: R$ {_fmt_money(item.unit_price)} | Subtotal: R$ {_fmt_money(item.subtotal)}",
            new_x="LMARGIN",
            new_y="NEXT",
        )

    pdf.ln(5)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 8, f"VALOR TOTAL DOS SERVICOS: R$ {_fmt_money(spec.total_amount)}", new_x="LMARGIN", new_y="NEXT")
    if spec.notes:
        pdf.ln(3)
        pdf.set_font("Helvetica", "I", 9)
        pdf.multi_cell(0, 5, f"Observacoes: {spec.notes}")


def _render_po_with_pack_column(pdf: FPDF, spec: SampleDocumentSpec) -> None:
    title_suffix = (
        "UNIDADES x EMBALAGEM"
        if spec.layout == "po_units_per_box"
        else "CAIXAS x ITENS POR CAIXA"
    )
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 10, f"PEDIDO DE COMPRA - {title_suffix}", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, f"Fornecedor: {spec.vendor_name} | CNPJ: {spec.vendor_cnpj}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(
        0,
        6,
        f"Pedido N.: {spec.invoice_number} | Data de Emissao: {spec.issue_date} | CC: {spec.cost_center or 'N/A'}",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(5)

    col_widths = [22, 68, 22, 22, 26, 30]
    headers = [
        spec.sku_header,
        "Produto",
        spec.qty_header,
        spec.pack_header,
        spec.price_header,
        "Subtotal",
    ]
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_fill_color(235, 242, 248)
    for width, header in zip(col_widths, headers):
        pdf.cell(width, 8, header, border=1, fill=True)
    pdf.ln()

    pdf.set_font("Helvetica", "", 9)
    for item in spec.items:
        pack_str = _fmt_qty(item.units_per_pack or 1)
        pdf.cell(col_widths[0], 8, item.sku, border=1)
        pdf.cell(col_widths[1], 8, item.description[:36], border=1)
        pdf.cell(col_widths[2], 8, _fmt_qty(item.quantity), border=1, align="R")
        pdf.cell(col_widths[3], 8, pack_str, border=1, align="R")
        pdf.cell(col_widths[4], 8, _fmt_money(item.unit_price), border=1, align="R")
        pdf.cell(col_widths[5], 8, _fmt_money(item.subtotal), border=1, align="R")
        pdf.ln()

    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 8, f"VALOR TOTAL DO PEDIDO: R$ {_fmt_money(spec.total_amount)}", new_x="LMARGIN", new_y="NEXT")
    if spec.notes:
        pdf.ln(3)
        pdf.set_font("Helvetica", "I", 9)
        pdf.multi_cell(0, 5, f"Observacoes: {spec.notes}")


def generate_pdf(spec: SampleDocumentSpec, output_dir: Path = OUTPUT_DIR) -> Path:
    """Render a single synthetic PDF specification to disk."""
    output_dir.mkdir(parents=True, exist_ok=True)
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    if spec.layout == "nfe_standard":
        _render_nfe_standard(pdf, spec)
    elif spec.layout == "po_custom_col":
        _render_po_custom_col(pdf, spec)
    elif spec.layout == "service_order":
        _render_service_order(pdf, spec)
    elif spec.layout in ("po_units_per_box", "po_boxes_times_pack"):
        _render_po_with_pack_column(pdf, spec)
    else:
        raise ValueError(f"Unsupported layout: {spec.layout}")

    target_path = output_dir / spec.filename
    pdf.output(str(target_path))
    return target_path


def generate_all(output_dir: Path = OUTPUT_DIR) -> list[Path]:
    """Generate all structured synthetic PDFs and return their paths."""
    return [generate_pdf(spec, output_dir=output_dir) for spec in SAMPLE_DOCS]


def _save_raw_lines_pdf(target_path: Path, title: str, lines: list[str]) -> Path:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 9, title, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_font("Helvetica", "", 10)
    for line in lines:
        if line == "":
            pdf.ln(4)
        else:
            pdf.multi_cell(0, 6, line, new_x="LMARGIN", new_y="NEXT")
    pdf.output(str(target_path))
    return target_path


def generate_messy_pdfs(output_dir: Path = MESSY_OUTPUT_DIR) -> list[Path]:
    """Generate 4 unstructured/messy B2B PDFs designed to stress-test LLM vs. regex extraction."""
    specs: list[tuple[str, str, list[str]]] = [
        (
            "M01_multiplos_cnpjs_e_datas.pdf",
            "DANFE SIMPLIFICADO - FATURAMENTO B2B",
            [
                "DADOS DO TOMADOR / DESTINATARIO (CLIENTE):",
                "Empresa Compradora Exemplo S.A. - CNPJ: 99.888.777/0001-01",
                "Vencimento do Boleto: 20/12/2026 | Previsao de Entrega: 05/12/2026",
                "",
                "TRANSPORTADORA CONTRATADA:",
                "TransRapido Cargas Ltda - CNPJ: 88.777.666/0001-22 - Frete CIF",
                "",
                "EMITENTE / FORNECEDOR DA MERCADORIA:",
                "Zeta Distribuidora de Materiais Eletricos S.A.",
                "Inscricao CNPJ Emitente: 62.345.678/0001-63",
                "Documento Fiscal Nr. NF-ZETA-8821 emitido em 24/11/2026",
                "",
                "RELACAO DE MATERIAIS (SEM GRADE):",
                "ELE-701   Disjuntor DIN Bipolar 32A Curva C       20 UN   R$ 45,00    R$ 900,00",
                "ELE-702   Cabo Flexivel 2,5mm Preto (Rolo 100m)   10 RL   R$ 210,00   R$ 2.100,00",
                "",
                "Importancia Liquida Faturada: R$ 3.000,00 (Moeda Real Brasileiro)",
            ],
        ),
        (
            "M02_texto_corrido_sem_tabela.pdf",
            "NOTIFICACAO DE FATURAMENTO E COBRANCA",
            [
                "Prezado setor financeiro,",
                "",
                "Formalizamos por meio deste comunicado a cobranca referente ao fornecimento",
                "realizado pela Eta Quimica e Higienizacao Industrial Ltda, inscrita sob o",
                "cadastro nacional 63.456.789/0001-00, faturada em 18 de novembro de 2026",
                "sob a referencia fatura ETA-2026-410.",
                "",
                "Conforme pedido aprovado, foram entregues no almoxarifado:",
                "- 30 unidades do item LIM-601 (Detergente Neutro Industrial 5L) ao preco",
                "  unitario de R$ 40,00 cada, totalizando R$ 1.200,00;",
                "- 40 unidades do item LIM-602 (Alcool 70% Liquido 1L) a R$ 15,00 por",
                "  unidade, perfazendo R$ 600,00.",
                "",
                "O montante global devido nesta operacao e de R$ 1.800,00, apropriado",
                "no centro de custo CC-OPS-100, com vencimento para 30 dias.",
            ],
        ),
        (
            "M03_colunas_invertidas_sem_grade.pdf",
            "ROMANEIO DE DESPACHO // IOTA FERRAMENTAS",
            [
                "Emitido por: Iota Ferramentas e Abrasivos do Brasil Ltda (65.678.901/0001-82)",
                "Ref. Doc: ROM-9045   Data Emissao: 22/11/2026   Alocacao: CC-MAN-700",
                "",
                "Vlr. Tot.     Qtde   Un/Cx   Vlr. Un.   Ref.      Discriminacao do Material",
                "R$ 1.500,00   100    25      R$ 15,00   FER-801   Disco de Corte Inox 4.1/2\" x 1mm",
                "R$ 1.125,00   25     25      R$ 45,00   FAC-304   Lampada LED Tubular T8 18W 6500K",
                "",
                "Fechamento do Romaneio: R$ 2.625,00",
            ],
        ),
        (
            "M04_rodape_concorrente_soma_errada.pdf",
            "FATURA DE FORNECIMENTO E LOGISTICA",
            [
                "Fornecedor Emissor: Kappa Transportes e Paletizacao Ltda",
                "CNPJ do Emissor: 66.789.012/0001-55",
                "Fatura: FAT-KAPPA-309 | Data de Emissao: 26/11/2026 | Centro Custo: CC-LOG-200",
                "",
                "ITENS FATURADOS:",
                "1) EMB-103 - Pallet Plastico Padrao PBR 100x120cm | 20 un x R$ 220,00 = R$ 4.400,00",
                "2) EMB-105 - Plastico Bolha 1,30m x 100m          | 10 rl x R$ 160,00 = R$ 1.600,00",
                "",
                "RESUMO FINANCEIRO:",
                "Total dos Produtos (Bruto): R$ 6.000,00",
                "Desconto Comercial: R$ 0,00",
                "Taxa de Descarga / Seguro Avulso (nao discriminado nos itens): R$ 450,00",
                "VALOR LIQUIDO A PAGAR: R$ 6.450,00",
            ],
        ),
    ]
    return [
        _save_raw_lines_pdf(output_dir / filename, title, lines)
        for filename, title, lines in specs
    ]


if __name__ == "__main__":
    generated = generate_all()
    print(f"Generated {len(generated)} structured PDFs in {OUTPUT_DIR}:")
    for path in generated:
        print(f"  - {path.name}")
    messy = generate_messy_pdfs()
    print(f"\nGenerated {len(messy)} messy/unstructured PDFs in {MESSY_OUTPUT_DIR}:")
    for path in messy:
        print(f"  - {path.name}")
