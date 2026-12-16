import asyncio
import json
import re
from datetime import datetime, timezone
from time import perf_counter

import pytest
from httpx import ASGITransport, AsyncClient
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
