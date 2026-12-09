"""Relatórios em PDF do Plano de Educação."""

from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle


def gerar_relatorio(titulo, contexto, cabecalhos, linhas, larguras):
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, title=titulo, author="AVA PROLUC",
        leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm, bottomMargin=18 * mm,
    )
    estilos = getSampleStyleSheet()
    corpo = ParagraphStyle("CelulaPlano", parent=estilos["BodyText"], fontSize=9, leading=12)
    cabecalho = ParagraphStyle(
        "CabecalhoPlano", parent=corpo, fontName="Helvetica-Bold", textColor=colors.white,
    )

    def par(valor, estilo):
        return Paragraph(escape(str(valor)).replace("\n", "<br/>"), estilo)

    elementos = [par(titulo, estilos["Title"])]
    elementos.extend(par(item, estilos["BodyText"]) for item in contexto)
    elementos.append(Spacer(1, 5 * mm))
    tabela = [[par(item, cabecalho) for item in cabecalhos]]
    tabela.extend([par(valor, corpo) for valor in linha] for linha in linhas)
    if len(tabela) == 1:
        elementos.append(par("Nenhum registro encontrado para os filtros aplicados.", corpo))
    else:
        quadro = LongTable(tabela, colWidths=[doc.width * p for p in larguras], repeatRows=1, hAlign="LEFT")
        quadro.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17365D")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F2F5F8")]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        elementos.append(quadro)

    def rodape(canvas, documento):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#526171"))
        canvas.drawString(doc.leftMargin, 9 * mm, titulo)
        canvas.drawRightString(A4[0] - doc.rightMargin, 9 * mm, f"Página {documento.page}")
        canvas.restoreState()

    doc.build(elementos, onFirstPage=rodape, onLaterPages=rodape)
    return buffer.getvalue()
