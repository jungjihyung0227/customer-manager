import asyncio
from http import HTTPStatus

from httpx import ASGITransport, AsyncClient

from main import app


def test_home_returns_ok():
    async def request_home():
        # ASGITransport로 홈 응답을 검사하고 DB 초기화는 생략한다.
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.get("/")

    response = asyncio.run(request_home())
    assert response.status_code == HTTPStatus.OK
    assert response.json() == {"service": "Customer Manager", "status": "ok"}
