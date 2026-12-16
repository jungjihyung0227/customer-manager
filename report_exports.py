import csv
from collections.abc import Sequence
from io import BytesIO, StringIO
from pathlib import Path
from threading import Lock

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

MAX_REPORT_ROWS = 10_000
HEADERS = ("월", "매출(원)")
FONT_NAME = "NanumGothic"
FONT_PATH = Path(__file__).resolve().parent / "assets" / "fonts" / "NanumGothic-Regular.ttf"
PDF_LOCK = Lock()


def render_csv(rows: Sequence[tuple[str, int]]) -> bytes:
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(HEADERS)
    writer.writerows(rows)
    return output.getvalue().encode("utf-8-sig")


def render_xlsx(rows: Sequence[tuple[str, int]], total: int) -> bytes:
    output = BytesIO()
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "월별 매출"
    sheet.freeze_panes = "A2"
    sheet.column_dimensions["A"].width = 16
    sheet.column_dimensions["B"].width = 22
    sheet.append(HEADERS)
    for row in rows:
        sheet.append(row)
    sheet.append(("합계", total))
    for cell in sheet["B"][1:]:
        cell.number_format = "#,##0"
    for row in (sheet[1], sheet[sheet.max_row]):
        for cell in row:
            cell.font = Font(bold=True, color="123F58")
            cell.fill = PatternFill("solid", fgColor="E7F6FF")
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def render_pdf(rows: Sequence[tuple[str, int]], total: int) -> bytes:
    output = BytesIO()
    document = SimpleDocTemplate(
        output, pagesize=landscape(A4), title="월별 매출 리포트",
        leftMargin=42, rightMargin=42, topMargin=36, bottomMargin=36,
    )
    title_style = ParagraphStyle(
        "ReportTitle", fontName=FONT_NAME, fontSize=18, leading=24,
        textColor=colors.HexColor("#102F46"), spaceAfter=14,
    )
    table_rows = [HEADERS, *((month, f"{revenue:,}") for month, revenue in rows), ("합계", f"{total:,}")]
    table = Table(table_rows, colWidths=[250, 400], repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), FONT_NAME),
        ("FONTSIZE", (0, 0), (-1, -1), 11),
        ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#102F46")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E7F6FF")),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#E7F6FF")),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("LINEBELOW", (0, 0), (-1, -1), .35, colors.HexColor("#CDE3EF")),
    ]))
    with PDF_LOCK:
        if FONT_NAME not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(FONT_NAME, str(FONT_PATH)))
        document.build([Paragraph("월별 매출 리포트", title_style), table])
    return output.getvalue()
