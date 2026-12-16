import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

import database
from main import app
from models import Employee
from routers import auth

SECRET = "test-key-used-only-for-authentication-tests"
SIGNUP = {
    "name": "김테스트",
    "email": "s2-auth-test@example.test",
    "department": "개발",
    "password": "test-password-123",
}
LOGIN = {"email": SIGNUP["email"], "password": SIGNUP["password"]}


@pytest.fixture
def sessions(tmp_path, monkeypatch):
    copy = tmp_path / "customer.db"
    source_uri = database.DB_PATH.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(source_uri, uri=True)) as source:
        with closing(sqlite3.connect(copy)) as target:
            source.backup(target)
    engine = create_engine(URL.create("sqlite", database=str(copy)))
    event.listen(engine, "connect", database.configure_sqlite_connection)
    session_factory = sessionmaker(bind=engine)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "SessionLocal", session_factory)
    monkeypatch.setattr(auth, "SessionLocal", session_factory)
    monkeypatch.setenv("CUSTOMER_MANAGER_JWT_SECRET", SECRET)
    try:
        database.init_db()
        yield session_factory
    finally:
        engine.dispose()


def client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1")


def test_signup_login_protected_pages_and_logout(sessions):
    async def flow():
        async with client() as browser:
            signup = await browser.post("/auth/signup", data=SIGNUP)
            assert signup.status_code == 303
            assert signup.headers["location"].endswith("/auth/login")
            assert database.approve_customer_access(SIGNUP["email"])

            login = await browser.post("/auth/login", data=LOGIN)
            assert login.status_code == 303
            assert login.headers["location"].endswith("/customers")
            cookie = login.headers["set-cookie"].lower()
            assert all(value in cookie for value in ("httponly", "samesite=lax", "path=/"))
            assert "max-age" not in cookie
            token = browser.cookies[auth.COOKIE_NAME]
            claims = jwt.decode(token, SECRET, algorithms=["HS256"], issuer=auth.TOKEN_ISSUER)
            assert claims["exp"] - claims["iat"] == 3600

            for path in ("/customers", "/dashboard", "/", "/auth/login", "/auth/signup"):
                page = await browser.get(path, headers={"Accept": "text/html"})
                assert page.status_code == 200
                assert "김테스트님 안녕하세요" in page.text
                assert "로그아웃" in page.text

            home = await browser.get("/")
            assert "<h1>김테스트님 안녕하세요</h1>" in home.text
            assert "고객 목록 바로가기" in home.text
            assert 'href="http://127.0.0.1/" aria-current="page">홈</a>' in home.text

            async with client() as other_browser:
                page = await other_browser.get("/customers", headers={"Cookie": f"{auth.COOKIE_NAME}={token}"})
                assert page.status_code == 200

            logout = await browser.post("/auth/logout", follow_redirects=True)
            assert logout.url.path == "/auth/login"
            assert "max-age=0" in logout.history[0].headers["set-cookie"].lower()
            assert auth.COOKIE_NAME not in browser.cookies
            assert "김테스트님 안녕하세요" not in logout.text
            assert (await browser.get("/customers")).status_code == 401

    asyncio.run(flow())
    with sessions() as session:
        employee = session.scalar(select(Employee).where(Employee.email == SIGNUP["email"]))
        assert bcrypt.checkpw(SIGNUP["password"].encode(), employee.password_hash.encode())


def test_duplicate_signup_and_login_failures(sessions):
    async def flow():
        async with client() as browser:
            assert (await browser.post("/auth/signup", data=SIGNUP)).status_code == 303
            duplicate = await browser.post("/auth/signup", data=SIGNUP | {"email": SIGNUP["email"].upper()})
            assert duplicate.status_code == 409
            assert "이미 가입된 이메일입니다." in duplicate.text

            wrong = await browser.post("/auth/login", data=LOGIN | {"password": "wrong-password"})
            missing = await browser.post("/auth/login", data=LOGIN | {"email": "missing-auth@example.test"})
            assert wrong.status_code == missing.status_code == 401
            assert wrong.text == missing.text
            assert "이메일 또는 비밀번호가 올바르지 않습니다." in wrong.text
            assert "wrong-password" not in wrong.text
            assert "set-cookie" not in wrong.headers and "set-cookie" not in missing.headers

    asyncio.run(flow())


def test_cross_origin_login_is_rejected(sessions):
    async def flow():
        async with client() as browser:
            assert (await browser.post("/auth/signup", data=SIGNUP)).status_code == 303
            response = await browser.post(
                "/auth/login", data=LOGIN, headers={"Origin": "https://other.example.test"}
            )
            assert response.status_code == 403
            assert auth.COOKIE_NAME not in browser.cookies

    asyncio.run(flow())


def test_loopback_login_reuses_local_key_without_environment(sessions, tmp_path, monkeypatch):
    key_path = tmp_path / ".jwt-secret"
    monkeypatch.delenv("CUSTOMER_MANAGER_JWT_SECRET")
    monkeypatch.setattr(auth, "KEY_PATH", key_path)

    async def flow():
        async with client() as browser:
            assert (await browser.post("/auth/signup", data=SIGNUP)).status_code == 303
            assert database.approve_customer_access(SIGNUP["email"])
            assert not key_path.exists()
            assert (await browser.post("/auth/login", data=LOGIN)).status_code == 303
            token = browser.cookies[auth.COOKIE_NAME]
            assert key_path.stat().st_mode & 0o777 == 0o600

        async with client() as browser:
            browser.cookies.set(auth.COOKIE_NAME, token, domain="127.0.0.1")
            assert (await browser.get("/customers")).status_code == 200

        remote = ASGITransport(app=app, client=("192.0.2.1", 1234))
        async with AsyncClient(transport=remote, base_url="http://127.0.0.1") as browser:
            assert (await browser.post("/auth/login", data=LOGIN)).status_code == 503

    asyncio.run(flow())


def test_inactive_employee_cannot_use_existing_token(sessions):
    async def flow():
        async with client() as browser:
            assert (await browser.post("/auth/signup", data=SIGNUP)).status_code == 303
            assert database.approve_customer_access(SIGNUP["email"])
            assert (await browser.post("/auth/login", data=LOGIN)).status_code == 303

            with sessions() as session:
                employee = session.scalar(select(Employee).where(Employee.email == SIGNUP["email"]))
                employee.is_active = 0
                session.commit()

            for path in ("/customers", "/dashboard"):
                response = await browser.get(path, headers={"Accept": "application/json"})
                assert response.status_code == 401
                assert "set-cookie" not in response.headers
            response = await browser.post("/auth/login", data=LOGIN)
            assert response.status_code == 401
            assert auth.LOGIN_ERROR in response.text

    asyncio.run(flow())


def test_protected_pages_reject_missing_invalid_and_expired_tokens(sessions):
    now = datetime.now(timezone.utc)
    expired = jwt.encode(
        {"sub": "1", "iss": auth.TOKEN_ISSUER, "iat": now - timedelta(hours=2),
         "exp": now - timedelta(hours=1)},
        SECRET,
        algorithm="HS256",
    )

    async def flow():
        async with client() as browser:
            for path in ("/customers", "/dashboard"):
                assert (await browser.get(path)).status_code == 401
                for token in ("invalid", expired):
                    response = await browser.get(path, headers={"Cookie": f"{auth.COOKIE_NAME}={token}"})
                    assert response.status_code == 401

    asyncio.run(flow())


def test_expired_token_redirects_browser_and_returns_api_401(sessions):
    expired_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    expired = auth.issue_token(1, SECRET, expired_at - auth.TOKEN_LIFETIME)

    async def flow():
        async with client() as browser:
            browser.cookies.set(auth.COOKIE_NAME, expired, domain="127.0.0.1")
            api_response = await browser.get("/customers", headers={"Accept": "application/json"})
            assert api_response.status_code == 401
            assert api_response.json() == {"detail": "로그인이 필요합니다."}
            assert "set-cookie" not in api_response.headers

            page = await browser.get(
                "/customers", headers={"Accept": "text/html"}, follow_redirects=True
            )
            assert page.history[0].status_code == 303
            assert "max-age=0" in page.history[0].headers["set-cookie"].lower()
            assert page.status_code == 200
            assert page.url.path == "/auth/login"
            assert "세션이 만료되었습니다" in page.text
            assert auth.COOKIE_NAME not in browser.cookies

    asyncio.run(flow())


@pytest.mark.parametrize(("minutes_left", "renewed"), [(4, True), (6, False)])
def test_sliding_expiration(sessions, minutes_left, renewed):
    async def flow():
        async with client() as browser:
            assert (await browser.post("/auth/signup", data=SIGNUP)).status_code == 303
            assert database.approve_customer_access(SIGNUP["email"])
            assert (await browser.post("/auth/login", data=LOGIN)).status_code == 303
            claims = jwt.decode(browser.cookies[auth.COOKIE_NAME], SECRET, algorithms=["HS256"])
            expires_at = datetime.now(timezone.utc) + timedelta(minutes=minutes_left)
            token = auth.issue_token(int(claims["sub"]), SECRET, expires_at - auth.TOKEN_LIFETIME)

        async with client() as browser:
            browser.cookies.set(auth.COOKIE_NAME, token, domain="127.0.0.1")
            page = await browser.get("/customers", headers={"Accept": "text/html"})
            assert page.status_code == 200
            assert ("set-cookie" in page.headers) is renewed
            if renewed:
                new_token = browser.cookies[auth.COOKIE_NAME]
                new_claims = jwt.decode(new_token, SECRET, algorithms=["HS256"])
                assert new_claims["sub"] == claims["sub"]
                assert new_claims["exp"] - new_claims["iat"] == 3600
                assert new_claims["exp"] > expires_at.timestamp()
                assert (await browser.get("/dashboard")).status_code == 200

    asyncio.run(flow())


def test_https_home_renewal_sets_secure_noncacheable_cookie(sessions):
    async def flow():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://customer.example.test") as browser:
            assert (await browser.post("/auth/signup", data=SIGNUP)).status_code == 303
            login = await browser.post("/auth/login", data=LOGIN)
            assert login.status_code == 303
            assert login.headers["cache-control"] == "no-store"
            assert "secure" in login.headers["set-cookie"].lower()
            claims = jwt.decode(browser.cookies[auth.COOKIE_NAME], SECRET, algorithms=["HS256"])
            issued_at = datetime.now(timezone.utc) - timedelta(minutes=56)
            token = auth.issue_token(int(claims["sub"]), SECRET, issued_at)
            browser.cookies.set(auth.COOKIE_NAME, token, domain="customer.example.test")

            health = await browser.get("/health")
            assert health.json() == {"service": "Customer Manager", "status": "ok"}
            assert "set-cookie" not in health.headers

            response = await browser.get("/")
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/html")
            assert response.headers["cache-control"] == "no-store"
            assert "secure" in response.headers["set-cookie"].lower()

    asyncio.run(flow())


def test_employee_column_migration_preserves_legacy_rows(tmp_path, monkeypatch):
    engine = create_engine(URL.create("sqlite", database=str(tmp_path / "legacy.db")))
    monkeypatch.setattr(database, "engine", engine)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE employees (employee_id INTEGER PRIMARY KEY, employee_name TEXT NOT NULL)"
            )
            connection.exec_driver_sql("INSERT INTO employees VALUES (1, '기존 직원')")
        database.init_db()
        database.init_db()
        with engine.connect() as connection:
            row = connection.exec_driver_sql("SELECT * FROM employees").one()
            assert tuple(row) == (1, "기존 직원", None, None)
    finally:
        engine.dispose()


def test_initialized_database_can_start_while_another_connection_holds_write_lock(
    tmp_path, monkeypatch
):
    path = tmp_path / "locked.db"
    engine = create_engine(URL.create("sqlite", database=str(path)), connect_args={"timeout": 0})
    monkeypatch.setattr(database, "engine", engine)
    try:
        database.init_db()
        with closing(sqlite3.connect(path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            database.init_db()
    finally:
        engine.dispose()
