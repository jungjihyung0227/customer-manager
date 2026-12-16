import asyncio
import csv
import json
import re
from datetime import datetime, timezone
from io import BytesIO, StringIO
from time import perf_counter

import pytest
from httpx import ASGITransport, AsyncClient
from openpyxl import load_workbook
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4, landscape
from sqlalchemy import create_engine, event, insert
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

import database
from main import app
from models import Customer, Employee, HiddenCustomer, Order, Product
from routers import auth, dashboard

SECRET = "test-only-key-for-dashboard-reporting"
TIMESTAMP = "2025-01-01 00:00:00"


@pytest.fixture
def dashboard_db(tmp_path, monkeypatch):
    engine = create_engine(URL.create("sqlite", database=str(tmp_path / "dashboard.db")))
    event.listen(engine, "connect", database.configure_sqlite_connection)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(auth, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(dashboard, "current_month", lambda: "2026-01-01")
    monkeypatch.setenv("CUSTOMER_MANAGER_JWT_SECRET", SECRET)
    try:
        database.init_db()
        with engine.begin() as connection:
            connection.execute(insert(Employee), [
                {"employee_id": 1, "employee_name": "승인 직원", "email": "approved@example.test",
                 "department": "개발", "hired_at": TIMESTAMP, "password_hash": "test",
                 "customer_access_approved": True},
                {"employee_id": 2, "employee_name": "미승인 직원", "email": "pending@example.test",
                 "department": "개발", "hired_at": TIMESTAMP, "password_hash": "test",
                 "customer_access_approved": False},
            ])
        yield engine
    finally:
        engine.dispose()


def dashboard_client(employee_id=None):
    cookies = {}
    if employee_id is not None:
        cookies[auth.COOKIE_NAME] = auth.issue_token(employee_id, SECRET, datetime.now(timezone.utc))
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1", cookies=cookies)


def get_dashboard(employee_id=None, path="/dashboard"):
    async def request_page():
        async with dashboard_client(employee_id) as browser:
            return await browser.get(path)

    return asyncio.run(request_page())


def chart_data(response):
    match = re.search(r'<script type="application/json" id="monthly-revenue-data">(.*?)</script>', response.text)
    assert match
    return json.loads(match[1])


@pytest.fixture
def sales_dashboard_db(dashboard_db):
    with dashboard_db.begin() as connection:
        connection.execute(insert(Customer), [
            {"customer_id": number, "customer_name": f"고객 {number}", "created_at": TIMESTAMP}
            for number in (1, 2, 3)
        ])
        connection.execute(insert(HiddenCustomer), {"customer_id": 2})
        connection.execute(insert(Product), {
            "product_id": 1, "product_name": "검증 상품", "category": "검증",
            "unit_price": 9999, "created_at": TIMESTAMP,
        })
        connection.execute(insert(Order), [
            {"customer_id": customer, "product_id": 1, "employee_id": 1, "quantity": quantity,
             "unit_price_at_order": price, "status": status, "ordered_at": ordered_at}
            for customer, quantity, price, status, ordered_at in [
                (1, 2, 1000, "paid", "2025-02-01 00:00:00"),
                (1, 1, 3000, "completed", "2025-02-28 23:59:59"),
                (1, 1, 5000, "shipped", "2026-01-31 23:59:59"),
                (1, 1, 2001, "pending", "2025-01-31 23:59:59"),
                (1, 1, 11000, "cancelled", "2025-02-15 10:00:00"),
                (2, 1, 13000, "paid", "2025-02-15 10:00:00"),
            ]
        ])
    return dashboard_db


def test_dashboard_renders_database_totals_and_monthly_revenue(sales_dashboard_db):
    started = perf_counter()
    response = get_dashboard(1)
    assert perf_counter() - started < 1
    assert response.status_code == 200
    assert "매출 대시보드" in response.text
    assert "<dt>고객 수</dt><dd>2명</dd>" in response.text
    assert "<dt>주문 수</dt><dd>4건</dd>" in response.text
    assert "<dt>총 매출</dt><dd>12,001원</dd>" in response.text
    assert "<dt>평균 주문 금액</dt><dd>3,000원</dd>" in response.text
    assert "new Chart(canvas" in response.text
    assert 'integrity="sha384-' in response.text
    for file_format in ("csv", "xlsx", "pdf"):
        assert f'/dashboard/export/{file_format}"' in response.text
    months = chart_data(response)
    assert len(months) == 12
    assert months[0] == {"month": "2025-02", "revenue": 5000}
    assert months[-1] == {"month": "2026-01", "revenue": 5000}
    assert all(row["revenue"] == 0 for row in months[1:-1])


def test_dashboard_renders_zeroes_for_an_empty_database(dashboard_db):
    response = get_dashboard(1)
    assert response.status_code == 200
    assert "<dt>고객 수</dt><dd>0명</dd>" in response.text
    assert "<dt>주문 수</dt><dd>0건</dd>" in response.text
    assert "<dt>총 매출</dt><dd>0원</dd>" in response.text
    assert "<dt>평균 주문 금액</dt><dd>0원</dd>" in response.text
    months = chart_data(response)
    assert len(months) == 12
    assert all(row["revenue"] == 0 for row in months)


def test_dashboard_requires_approved_staff(dashboard_db):
    assert get_dashboard().status_code == 401
    rejected = get_dashboard(2)
    assert rejected.status_code == 403
    assert "월별 매출 표" not in rejected.text


def test_revenue_csv_download_has_utf8_bom_and_chart_values(sales_dashboard_db):
    response = get_dashboard(1, "/dashboard/export/csv")
    assert response.status_code == 200
    assert response.headers["content-disposition"] == 'attachment; filename="report_2026-01.csv"'
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.content.startswith(b"\xef\xbb\xbf")
    actual = list(csv.reader(StringIO(response.content.decode("utf-8-sig"))))
    expected = chart_data(get_dashboard(1))
    assert actual == [["월", "매출(원)"]] + [[row["month"], str(row["revenue"])] for row in expected]


def test_revenue_excel_download_stores_numeric_amounts_and_total(sales_dashboard_db):
    response = get_dashboard(1, "/dashboard/export/xlsx")
    assert response.status_code == 200
    assert response.headers["content-disposition"] == 'attachment; filename="report_2026-01.xlsx"'
    workbook = load_workbook(BytesIO(response.content), data_only=True)
    try:
        sheet = workbook["월별 매출"]
        expected_rows = [(row["month"], row["revenue"]) for row in chart_data(get_dashboard(1))]
        assert sheet["B1"].value == "매출(원)"
        assert all(cell.data_type == "n" for cell in sheet["B"][1:])
        assert list(sheet.values)[1:-1] == expected_rows
        assert sheet["B2"].value == 5000
        assert sheet["B3"].value == 0
        assert sheet["B13"].value == 5000
        assert sheet["A14"].value == "합계"
        assert sheet["B14"].value == 10_000
    finally:
        workbook.close()


def test_revenue_pdf_download_embeds_korean_font_in_landscape_a4(sales_dashboard_db):
    response = get_dashboard(1, "/dashboard/export/pdf")
    assert response.status_code == 200
    assert response.headers["content-disposition"] == 'attachment; filename="report_2026-01.pdf"'
    assert response.headers["content-type"] == "application/pdf"
    document = PdfReader(BytesIO(response.content))
    assert len(document.pages) == 1
    page = document.pages[0]
    assert (float(page.mediabox.width), float(page.mediabox.height)) == pytest.approx(landscape(A4))
    text = page.extract_text()
    for content in ("월별 매출 리포트", "매출(원)", "2025-02", "5,000", "합계", "10,000"):
        assert content in text
    for row in chart_data(get_dashboard(1)):
        assert re.search(rf'^{row["month"]}\s+{row["revenue"]:,}\s*$', text, re.MULTILINE)
    fonts = [font.get_object() for font in page["/Resources"]["/Font"].values()]
    assert any(
        "NanumGothic" in font.get("/BaseFont", "") and "/FontFile2" in font.get("/FontDescriptor", {})
        for font in fonts
    )


def test_revenue_exports_apply_row_limit_and_require_approval(sales_dashboard_db, monkeypatch):
    assert dashboard.MAX_REPORT_ROWS == 10_000
    monkeypatch.setattr(dashboard, "MAX_REPORT_ROWS", 2)
    for extension in ("csv", "xlsx", "pdf"):
        path = f"/dashboard/export/{extension}"
        assert get_dashboard(path=path).status_code == 401
        assert get_dashboard(2, path).status_code == 403

    csv_response = get_dashboard(1, "/dashboard/export/csv")
    csv_rows = list(csv.reader(StringIO(csv_response.content.decode("utf-8-sig"))))
    assert csv_rows == [["월", "매출(원)"], ["2025-02", "5000"], ["2025-03", "0"]]

    workbook = load_workbook(BytesIO(get_dashboard(1, "/dashboard/export/xlsx").content), data_only=True)
    assert list(workbook.active.values) == [("월", "매출(원)"), ("2025-02", 5000), ("2025-03", 0), ("합계", 5000)]
    workbook.close()

    pdf = PdfReader(BytesIO(get_dashboard(1, "/dashboard/export/pdf").content))
    text = pdf.pages[0].extract_text()
    assert "2025-02" in text and "2025-03" in text and "2025-04" not in text
