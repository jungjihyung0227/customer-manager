import re
import socket
from threading import Thread
from time import monotonic

import bcrypt
import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import database
import main
from models import Customer, Employee
from routers import auth

EMAIL = "browser-user@example.test"
PASSWORD = "browser-test-password"
CUSTOMER_NAME = "브라우저 검증 고객"
OTHER_CUSTOMER = "검색에서 제외할 고객"
TIMESTAMP = "2026-01-01 00:00:00"


@pytest.fixture
def live_server(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'browser.db'}")
    event.listen(engine, "connect", database.configure_sqlite_connection)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(auth, "SessionLocal", sessions)
    monkeypatch.setattr(main, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("CUSTOMER_MANAGER_JWT_SECRET", "test-only-browser-signing-secret")
    try:
        database.init_db()
        with sessions.begin() as session:
            session.add(Employee(
                employee_name="브라우저 직원", email=EMAIL, department="검증", hired_at=TIMESTAMP,
                password_hash=bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt()).decode(),
                customer_access_approved=True,
            ))
            session.add(Customer(customer_name=OTHER_CUSTOMER, created_at=TIMESTAMP))

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            config = uvicorn.Config(main.app, host="127.0.0.1", port=port, lifespan="on",
                                    ws="none", log_level="warning", timeout_graceful_shutdown=5)
            server = uvicorn.Server(config)
            thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                deadline = monotonic() + 10
                while not server.started and thread.is_alive() and monotonic() < deadline:
                    thread.join(timeout=0.02)
                assert server.started, "UI 테스트용 Uvicorn 서버가 시작되지 않았습니다."
                yield f"http://127.0.0.1:{port}"
            finally:
                server.should_exit = True
                thread.join(timeout=10)
                assert not thread.is_alive(), "UI 테스트용 Uvicorn 서버가 종료되지 않았습니다."
    finally:
        engine.dispose()


@pytest.mark.browser
def test_employee_logs_in_registers_and_searches_for_customer_then_logs_out(live_server):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        try:
            page = browser.new_page(base_url=live_server)
            page.goto("/auth/login")
            page.get_by_label("이메일").fill(EMAIL)
            page.get_by_label("비밀번호").fill(PASSWORD)
            page.get_by_role("button", name="로그인").click()
            expect(page.get_by_role("heading", name="고객 관리")).to_be_visible()
            expect(page.get_by_text("브라우저 직원님 안녕하세요")).to_be_visible()
            expect(page.get_by_role("link", name=OTHER_CUSTOMER)).to_be_visible()

            page.get_by_role("link", name="고객 등록").click()
            page.get_by_label("이름", exact=True).fill(CUSTOMER_NAME)
            page.get_by_label("이메일").fill("browser-customer@example.test")
            page.get_by_role("button", name="저장").click()
            expect(page.get_by_role("link", name=CUSTOMER_NAME)).to_be_visible()

            search = page.get_by_label("이름 또는 이메일")
            search.fill("BROWSER-CUSTOMER")
            page.get_by_role("button", name="검색").click()
            expect(page).to_have_url(re.compile(r"/customers\?q=BROWSER-CUSTOMER(?:&|$)"))
            expect(page.get_by_role("link", name=CUSTOMER_NAME)).to_be_visible()
            expect(page.get_by_role("link", name=OTHER_CUSTOMER)).to_have_count(0)
            page.reload()
            expect(search).to_have_value("BROWSER-CUSTOMER")

            page.get_by_role("button", name="로그아웃").click()
            expect(page).to_have_url(f"{live_server}/auth/login")
            expect(page.get_by_role("heading", name="로그인", exact=True)).to_be_visible()
            response = page.goto("/customers")
            assert response is not None and response.status == 401
            expect(page.get_by_role("link", name="로그인 화면으로")).to_be_visible()
        finally:
            browser.close()
