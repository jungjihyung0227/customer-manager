import asyncio
from http import HTTPStatus

from httpx import ASGITransport, AsyncClient

from main import app


def get(path):
    async def request_page():
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.get(path, headers={"Accept": "application/json"})

    return asyncio.run(request_page())


def test_home_renders_shared_navigation_and_login_prompt():
    response = get("/")
    assert response.status_code == HTTPStatus.OK
    assert response.headers["content-type"].startswith("text/html")
    assert 'href="http://testserver/" aria-current="page">홈</a>' in response.text
    assert 'href="http://testserver/customers">고객 목록</a>' in response.text
    assert "로그인해 주세요" in response.text


def test_health_returns_status_json():
    response = get("/health")
    assert response.status_code == HTTPStatus.OK
    assert response.json() == {"service": "Customer Manager", "status": "ok"}
