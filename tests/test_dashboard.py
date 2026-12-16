import asyncio
import csv
import json
import re
import sqlite3
from datetime import datetime, timezone
from io import BytesIO, StringIO
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from httpx import ASGITransport, AsyncClient
from openai import APITimeoutError
from httpx import Request as HTTPRequest
from openpyxl import load_workbook
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4, landscape
from sqlalchemy import create_engine, event, insert
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

import dashboard_insights
import dashboard_questions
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
    monkeypatch.setattr(dashboard_questions, "DB_PATH", Path(engine.url.database))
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


def get_dashboard(employee_id=None, path="/dashboard", question=None):
    async def request_page():
        async with dashboard_client(employee_id) as browser:
            if question is not None:
                return await browser.post(path, data={"question": question})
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


def test_insight_uses_dashboard_snapshot_without_additional_queries(sales_dashboard_db, monkeypatch):
    sdk = MagicMock()
    create = sdk.return_value.__enter__.return_value.chat.completions.create
    create.return_value = SimpleNamespace(choices=[
        SimpleNamespace(message=SimpleNamespace(content='{"action":"review_customers"}'))
    ])
    monkeypatch.setattr(dashboard_insights, "OpenAI", sdk)
    statements = []

    @event.listens_for(sales_dashboard_db, "before_cursor_execute")
    def track_statement(connection, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    async def check():
        async with dashboard_client(1) as browser:
            monkeypatch.delenv("OPENAI_API_KEY", raising=False)
            normal = await browser.get("/dashboard")
            assert normal.status_code == 200
            assert 'id="ai-insight"' not in normal.text
            baseline = statements.copy()
            statements.clear()

            monkeypatch.setenv("OPENAI_API_KEY", "test-key")
            with_insight = await browser.get("/dashboard")
            assert with_insight.status_code == 200
            assert statements == baseline
            assert 'aria-labelledby="ai-insight-title" hidden' in with_insight.text
            sdk.assert_not_called()
            snapshot = re.search(r'data-snapshot="([^"]+)"', with_insight.text)[1]
            statements.clear()

            response = await browser.post("/dashboard/insight", json={"snapshot": snapshot})
            assert response.status_code == 200
            assert statements == []
            assert response.json()["summary"] == (
                "전체 매출은 12,001원이고 주문은 4건입니다. "
                "현재 집계에는 전주 대비 변화와 상위 고객의 매출 비중이 포함되어 있지 않습니다. "
                "고객별 주문 금액을 비교해 매출이 특정 고객에 집중되는지 점검해 보세요."
            )
            assert json.loads(create.call_args.kwargs["messages"][1]["content"]) == {
                "customer_count": 2, "order_count": 4, "revenue": 12001, "average_order": 3000,
            }

    asyncio.run(check())


def test_insight_hides_on_timeout_invalid_model_output_or_wrong_session(sales_dashboard_db, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    sdk = MagicMock()
    create = sdk.return_value.__enter__.return_value.chat.completions.create
    monkeypatch.setattr(dashboard_insights, "OpenAI", sdk)

    async def check():
        async with dashboard_client(1) as browser, dashboard_client(2) as other:
            page = await browser.get("/dashboard")
            snapshot = re.search(r'data-snapshot="([^"]+)"', page.text)[1]
            payload = {"snapshot": snapshot}
            assert (await other.post("/dashboard/insight", json=payload)).status_code == 204
            sdk.assert_not_called()

            create.side_effect = APITimeoutError(request=HTTPRequest("POST", "https://api.openai.com"))
            assert (await browser.post("/dashboard/insight", json=payload)).status_code == 204
            create.side_effect = None
            create.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                content='{"action":"review_customers","summary":"성장률 999%"}'
            ))])
            rejected = await browser.post("/dashboard/insight", json=payload)
            assert rejected.status_code == 204
            assert not rejected.content
            assert "총 매출" in page.text and "월별 매출" in page.text

    asyncio.run(check())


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


def test_dashboard_question_sends_actual_schema_and_renders_sql_and_result(sales_dashboard_db, monkeypatch):
    with sales_dashboard_db.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE runtime_example (test_id INTEGER, test_date TEXT)")
    sql = '/* DB 조회 */ select count(*) AS "고객 수" FROM customers;'
    raw = "결과:\n```json\n" + json.dumps({"sql": sql, "explanation": "등록 고객 수를 조회합니다."}) + "\n```"
    sdk = MagicMock()
    create = sdk.return_value.__enter__.return_value.chat.completions.create
    create.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=raw))])
    monkeypatch.setattr(dashboard_questions, "OpenAI", sdk)
    question = "신규 고객수 알려줘"
    response = get_dashboard(1, "/dashboard/ask", question)
    assert response.status_code == 200
    assert "등록 고객 수를 조회합니다." in response.text
    assert "select count(*)" in response.text
    assert "<td>3</td>" in response.text
    request = create.call_args.kwargs
    assert request["model"] == "gpt-5.4-mini"
    assert request["response_format"] == {"type": "json_object"}
    assert request["messages"][1] == {"role": "user", "content": question}
    system = request["messages"][0]
    assert system["role"] == "system"
    payload = json.loads(system["content"].split("실제 SQLite 스키마(JSON)\n", 1)[1])
    with sales_dashboard_db.connect() as connection:
        expected = {
            name: {column[1] for column in connection.exec_driver_sql(
                "SELECT * FROM pragma_table_xinfo(?)", (name,)
            )}
            for name, in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")
        }
    actual = {table["table"]: {column["name"] for column in table["columns"]} for table in payload}
    assert actual == expected
    assert {"ordered_at", "quantity", "unit_price_at_order"} <= actual["orders"]
    assert "created_at" in actual["customers"]


def test_dashboard_question_displays_and_logs_the_underlying_error(dashboard_db, monkeypatch, caplog):
    sdk = MagicMock()
    create = sdk.return_value.__enter__.return_value.chat.completions.create
    create.return_value = SimpleNamespace(choices=[
        SimpleNamespace(message=SimpleNamespace(content="모델 원문: JSON 아닌 텍스트"))
    ])
    monkeypatch.setattr(dashboard_questions, "OpenAI", sdk)
    parse_error = get_dashboard(1, "/dashboard/ask", "고객 수")
    assert parse_error.status_code == 502
    assert "ValueError: OpenAI 응답에서" in parse_error.text
    assert "모델 원문: JSON 아닌 텍스트" in caplog.text

    create.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content='{"sql":"SELECT absent_column FROM customers","explanation":"고객 수를 조회합니다."}'
    ))])
    missing = get_dashboard(1, "/dashboard/ask", "고객 수")
    assert missing.status_code == 502
    assert "OperationalError: no such column: absent_column" in missing.text
    assert "OperationalError: no such column: absent_column" in caplog.text
    assert "SELECT absent_column FROM customers" in missing.text


def test_dashboard_question_requires_approval_before_calling_openai(dashboard_db, monkeypatch):
    sdk = MagicMock()
    monkeypatch.setattr(dashboard_questions, "OpenAI", sdk)
    assert get_dashboard(path="/dashboard/ask", question="고객 수").status_code == 401
    assert get_dashboard(2, "/dashboard/ask", "고객 수").status_code == 403
    sdk.assert_not_called()


@pytest.mark.parametrize("model_plan", [
    {"sql": None, "explanation": "탈퇴 기록이 없습니다.", "alternative": None},
    {"sql": 'SELECT count(*) FROM customers WHERE withdrawn_at IS NOT NULL', "explanation": "탈퇴 고객 수"},
    {"sql": 'SELECT count(*) FROM hidden_customers', "explanation": "탈퇴 고객 수"},
])
def test_withdrawal_question_offers_hidden_customer_count_without_executing_sql(
    dashboard_db, monkeypatch, model_plan,
):
    sdk = MagicMock()
    create = sdk.return_value.__enter__.return_value.chat.completions.create
    create.return_value = SimpleNamespace(choices=[
        SimpleNamespace(message=SimpleNamespace(content=json.dumps(model_plan)))
    ])
    monkeypatch.setattr(dashboard_questions, "OpenAI", sdk)
    execution = MagicMock()
    monkeypatch.setattr(dashboard, "execute_select", execution)

    response = get_dashboard(1, "/dashboard/ask", "탈퇴 고객 수")
    assert response.status_code == 200
    assert "이 데이터로는 답할 수 없습니다." in response.text
    assert "혹시 숨김 처리된 고객 수를 보여드릴까요?" in response.text
    assert "<h3>생성된 SQL</h3>" not in response.text
    assert "<h3>조회 결과</h3>" not in response.text
    create.assert_called_once()
    execution.assert_not_called()


@pytest.mark.parametrize("question", [
    "탈퇴 대신 숨김 고객 수를 보여줘",
    "탈퇴 고객 수가 아니라 숨김 고객 수를 보여줘",
])
def test_question_explicitly_choosing_hidden_customer_count_still_runs(
    sales_dashboard_db, monkeypatch, question,
):
    sdk = MagicMock()
    create = sdk.return_value.__enter__.return_value.chat.completions.create
    create.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content='{"sql":"SELECT COUNT(*) FROM hidden_customers","explanation":"숨김 고객 수를 조회합니다."}'
    ))])
    monkeypatch.setattr(dashboard_questions, "OpenAI", sdk)

    response = get_dashboard(1, "/dashboard/ask", question)
    assert response.status_code == 200
    assert "숨김 고객 수를 조회합니다." in response.text
    assert "<td>1</td>" in response.text
    assert dashboard_questions.UNANSWERABLE not in response.text


def test_unavailable_concept_displays_model_alternative_without_sql(dashboard_db, monkeypatch):
    sdk = MagicMock()
    create = sdk.return_value.__enter__.return_value.chat.completions.create
    create.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({
        "sql": None, "explanation": "방문 이력은 저장되지 않습니다.",
        "alternative": "혹시 주문한 고객 수를 물으신 건가요?",
    })))])
    monkeypatch.setattr(dashboard_questions, "OpenAI", sdk)
    execution = MagicMock()
    monkeypatch.setattr(dashboard, "execute_select", execution)

    response = get_dashboard(1, "/dashboard/ask", "지난달 매장 방문자 수")
    assert response.status_code == 200
    assert "이 데이터로는 답할 수 없습니다." in response.text
    assert "혹시 주문한 고객 수를 물으신 건가요?" in response.text
    assert "<h3>생성된 SQL</h3>" not in response.text
    execution.assert_not_called()


@pytest.mark.parametrize(("sql", "error"), [
    ("SELECT withdrawn_at FROM customers", "no such column"),
    ('SELECT "withdrawn_at" FROM customers', "no such column"),
    ("SELECT COUNT(*) FROM withdrawn_customers", "no such table"),
])
def test_schema_is_validated_before_running_select(dashboard_db, monkeypatch, sql, error):
    statements = []

    class RecordingConnection(sqlite3.Connection):
        def execute(self, statement, parameters=()):
            statements.append(statement)
            return super().execute(statement, parameters)

    def recording_connection(path):
        return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, factory=RecordingConnection)

    monkeypatch.setattr(dashboard_questions, "open_read_only", recording_connection)
    with pytest.raises(sqlite3.OperationalError, match=error):
        dashboard_questions.execute_select(sql)
    assert statements == [f"EXPLAIN QUERY PLAN {sql}"]


def test_read_only_sql_accepts_normalized_select_with_comments_and_ctes(dashboard_db):
    assert dashboard_questions.execute_select("select 1;")[1] == [(1,)]
    columns, rows, truncated = dashboard_questions.execute_select(
        " ; -- 설명\n /* 주석 */  with sample as (select 'a;b' as value) "
        'select value as "문자열" from sample; ; -- 끝'
    )
    assert columns == ["문자열"]
    assert rows == [("a;b",)]
    assert not truncated


@pytest.mark.parametrize("sql", [
    "/* 주석 */ update customers set customer_name = '테스트'",
    "WITH sample AS (SELECT 1) DELETE FROM customers",
    "SELECT 1; DROP TABLE customers",
    "SELECT password_hash FROM employees",
    "PRAGMA query_only = OFF",
])
def test_read_only_sql_rejects_mutation_and_credential_reads(dashboard_db, sql):
    with pytest.raises((ValueError, sqlite3.DatabaseError)):
        dashboard_questions.execute_select(sql)
    with dashboard_db.connect() as connection:
        assert connection.exec_driver_sql("SELECT COUNT(*) FROM customers").scalar_one() == 0
