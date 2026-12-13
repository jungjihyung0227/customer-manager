import asyncio
import re
from datetime import datetime, timedelta, timezone
from html import unescape
from time import perf_counter

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, event, insert, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

import database
from main import app
from models import Customer, Employee, HiddenCustomer, Order, Product
from routers import auth

SECRET = "test-key-used-only-for-customer-list-tests"
CREATED_AT = "2026-01-01 09:00:00"


@pytest.fixture
def customer_db(tmp_path, monkeypatch):
    engine = create_engine(URL.create("sqlite", database=str(tmp_path / "customers.db")))
    event.listen(engine, "connect", database.configure_sqlite_connection)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "SessionLocal", sessions)
    monkeypatch.setattr(auth, "SessionLocal", sessions)
    monkeypatch.setenv("CUSTOMER_MANAGER_JWT_SECRET", SECRET)
    try:
        database.init_db()
        with sessions.begin() as session:
            session.add(Employee(
                employee_id=1, employee_name="테스트 직원", email="list@example.test",
                department="개발", hired_at=CREATED_AT, password_hash=auth.DUMMY_HASH.decode("ascii"),
                customer_access_approved=True,
            ))
            session.execute(insert(Customer), [
                {"customer_id": number, "customer_name": f"고객 {number:05d}", "created_at": CREATED_AT}
                for number in range(1, 10_001)
            ])
        yield engine
    finally:
        engine.dispose()


def authenticated_client():
    token = auth.issue_token(1, SECRET, datetime.now(timezone.utc))
    return AsyncClient(
        transport=ASGITransport(app=app), base_url="http://127.0.0.1",
        cookies={auth.COOKIE_NAME: token},
    )


def test_customer_authentication_precedes_parameter_validation(customer_db):
    expired_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    token = auth.issue_token(1, SECRET, expired_at - auth.TOKEN_LIFETIME)

    async def flow():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            for path in ("/customers?page=0",):
                denied = await client.get(path, headers={"Accept": "application/json"})
                assert denied.status_code == 401
                assert denied.json() == {"detail": auth.LOGIN_REQUIRED}
                expired = await client.get(path, headers={
                    "Accept": "text/html", "Cookie": f"{auth.COOKIE_NAME}={token}",
                })
                assert expired.status_code == 303
                assert expired.headers["location"].endswith("/auth/login?expired=1")

        async with authenticated_client() as client:
            assert (await client.get("/customers?page=0")).status_code == 422

    asyncio.run(flow())


def test_customer_list_database_pagination_under_one_second(customer_db):
    limits = []

    @event.listens_for(customer_db, "before_cursor_execute")
    def capture_customer_page(connection, cursor, statement, parameters, context, executemany):
        if "LIMIT" in statement and "OFFSET" in statement:
            limits.append(parameters)

    async def check_pages():
        async with authenticated_client() as client:
            for page, first, last in ((1, 1, 20), (500, 9981, 10_000)):
                started = perf_counter()
                response = await client.get("/customers", params={"page": page})
                elapsed = perf_counter() - started
                assert elapsed < 1.0
                assert response.status_code == 200
                assert "총 10,000명" in response.text
                assert f"{page} / 500 페이지" in response.text
                assert response.text.count('<th scope="row">') == 20
                first_position = response.text.index(f"고객 {first:05d}")
                last_position = response.text.index(f"고객 {last:05d}")
                assert first_position < last_position
                print(f"[통과] 10,000명 · {page}/500페이지 · 20명 · {elapsed:.3f}초")

    asyncio.run(check_pages())
    assert limits == [(20, 0), (20, 9980)]


def test_hidden_customers_excluded_from_rows_and_total(customer_db):
    with customer_db.begin() as connection:
        connection.execute(insert(HiddenCustomer), [{"customer_id": 1}, {"customer_id": 10_000}])

    async def check_pages():
        async with authenticated_client() as client:
            first = await client.get("/customers")
            assert first.status_code == 200
            assert "총 9,998명" in first.text
            assert "고객 00001" not in first.text
            assert "고객 00002" in first.text
            assert "고객 00021" in first.text
            last = await client.get("/customers", params={"page": 501})
            assert last.status_code == 200
            assert "500 / 500 페이지" in last.text
            assert last.text.count('<th scope="row">') == 18
            assert "고객 10000" not in last.text

    asyncio.run(check_pages())


def test_customer_search_name_email_and_pagination(customer_db):
    with customer_db.begin() as connection:
        connection.execute(insert(HiddenCustomer), {"customer_id": 1})
        connection.execute(
            Customer.__table__.update().where(Customer.customer_id == 10_000)
            .values(customer_name="고객 10000 %_", email="Jeong@example.test")
        )

    async def check_search():
        async with authenticated_client() as client:
            first = await client.get("/customers", params={"q": " 고객 000 "})
            assert first.status_code == 200
            assert "총 98명" in first.text
            assert "1 / 5 페이지" in first.text
            assert "고객 00001" not in first.text
            assert "고객 00002" in first.text
            assert 'value="고객 000"' in first.text

            next_link = re.search(r'<a href="([^"]+)" rel="next">다음</a>', first.text)
            assert next_link is not None
            second = await client.get(unescape(next_link[1]))
            assert second.status_code == 200
            assert "2 / 5 페이지" in second.text
            assert "고객 00022" in second.text

            for query in ("EONG@EXAM", "%_"):
                match = await client.get("/customers", params={"q": query})
                assert match.status_code == 200
                assert "총 1명" in match.text
                assert "고객 10000 %_" in match.text

            empty = await client.get("/customers", params={"q": "검색어와 일치하는 고객 없음"})
            assert empty.status_code == 200
            assert "검색 결과가 없습니다." in empty.text

    asyncio.run(check_search())


def test_customer_search_matches_unicode_case_and_composed_characters(customer_db):
    with customer_db.begin() as connection:
        connection.execute(
            Customer.__table__.update().where(Customer.customer_id == 1)
            .values(customer_name="Élodie Straße", email="müller@example.test")
        )

    async def check_search():
        async with authenticated_client() as client:
            for query in ("E\u0301LOD", "STRASSE", "MU\u0308LLER@EXA"):
                response = await client.get("/customers", params={"q": query})
                assert response.status_code == 200
                assert "총 1명" in response.text
                assert "Élodie Straße" in response.text

    asyncio.run(check_search())


def test_customer_filters_and_name_search_persist_across_pages(customer_db):
    customers = Customer.__table__
    with customer_db.begin() as connection:
        connection.execute(
            customers.update().where(Customer.customer_id <= 45)
            .values(customer_name="이 민수", grade="VIP", address="서울특별시 강남구")
        )
        connection.execute(
            customers.update().where(Customer.customer_id == 2).values(customer_name="민수 이")
        )
        connection.execute(
            customers.update().where(Customer.customer_id == 44).values(grade="일반")
        )
        connection.execute(
            customers.update().where(Customer.customer_id == 45).values(address="부산광역시 해운대구")
        )
        connection.execute(insert(HiddenCustomer), {"customer_id": 1})

    async def check_filters():
        async with authenticated_client() as client:
            conditions = {"q": "민수 이", "grade": "VIP", "region": "서울특별시"}
            first = await client.get("/customers", params=conditions)
            assert first.status_code == 200
            assert "총 42명" in first.text
            assert "1 / 3 페이지" in first.text
            assert first.text.count('<th scope="row">') == 20
            assert '>민수 이' in first.text

            next_link = re.search(r'<a href="([^"]+)" rel="next">다음</a>', first.text)
            assert next_link is not None
            second = await client.get(unescape(next_link[1]))
            assert dict(second.request.url.params) == conditions | {"page": "2"}
            for result in (second, await client.get(second.request.url)):
                assert result.status_code == 200
                assert "2 / 3 페이지" in result.text
                assert '>이 민수' in result.text
                assert 'value="민수 이"' in result.text
                assert "<option selected>VIP</option>" in result.text
                assert "<option selected>서울특별시</option>" in result.text

            compact = await client.get("/customers", params=conditions | {"q": "이민수"})
            assert "총 42명" in compact.text
            assert '>민수 이' in compact.text
            empty = await client.get("/customers", params=conditions | {"region": "제주특별자치도"})
            assert empty.status_code == 200
            assert "검색 결과가 없습니다." in empty.text
            assert "<table" not in empty.text

            unfiltered = await client.get("/customers", params={"q": "", "grade": "", "region": ""})
            assert "총 9,999명" in unfiltered.text
            assert unfiltered.text.count('<th scope="row">') == 20

    asyncio.run(check_filters())


def test_region_options_follow_the_request_length_limit(customer_db):
    longest_region = "시" * 100
    too_long = "도" * 101
    with customer_db.begin() as connection:
        connection.execute(Customer.__table__.update().where(Customer.customer_id == 1)
                           .values(address=f"{longest_region} 테스트 주소"))
        connection.execute(Customer.__table__.update().where(Customer.customer_id == 2)
                           .values(address=f"{too_long} 테스트 주소"))

    async def flow():
        async with authenticated_client() as client:
            page = await client.get("/customers", params={"page": 500})
            assert f"<option>{longest_region}</option>" in page.text
            assert f"<option>{too_long}</option>" not in page.text
            filtered = await client.get("/customers", params={"region": longest_region})
            assert filtered.status_code == 200
            assert f"<option selected>{longest_region}</option>" in filtered.text
            assert "총 1명" in filtered.text
            assert "고객 00001" in filtered.text
            invalid = await client.get("/customers", params={"region": too_long})
            assert invalid.status_code == 422

    asyncio.run(flow())
