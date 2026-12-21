from datetime import datetime, timezone
from stat import S_IMODE

import jwt
import pytest
from starlette.requests import Request

from local_auth_key import load_or_create_key
from routers.auth import TOKEN_ISSUER, issue_token, jwt_secret, secure_cookie


def request_at(host, scheme="http"):
    return Request({
        "type": "http",
        "scheme": scheme,
        "server": (host, 8000),
        "client": ("127.0.0.1", 50000),
        "path": "/",
        "headers": [],
    })


@pytest.mark.parametrize(("host", "scheme", "secure"), [
    ("localhost", "http", False),
    ("127.0.0.1", "http", False),
    ("::1", "http", False),
    ("localhost", "https", True),
    ("customers.example.test", "http", True),
    ("customers.example.test", "https", True),
])
def test_secure_cookie_policy(host, scheme, secure):
    # HTTP Host 문법에 따라 IPv6 주소를 대괄호로 감싼다.
    if ":" in host:
        host = f"[{host}]"
    assert secure_cookie(request_at(host, scheme)) is secure


@pytest.mark.parametrize(("secret", "expected"), [
    ("a" * 31, None),
    ("a" * 32, "a" * 32),
    ("가" * 10, None),
    ("가" * 11, "가" * 11),
])
def test_jwt_secret_checks_utf8_byte_length(monkeypatch, secret, expected):
    monkeypatch.setenv("CUSTOMER_MANAGER_JWT_SECRET", secret)
    assert jwt_secret(request_at("127.0.0.1")) == expected


def test_token_contains_employee_id_and_sixty_minute_expiration():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    secret = "test-only-jwt-secret-for-unit-tests"
    token = issue_token(12, secret, now)
    claims = jwt.decode(token, secret, algorithms=["HS256"], issuer=TOKEN_ISSUER,
                        options={"verify_exp": False})
    assert claims["sub"] == "12"
    assert claims["iat"] == int(now.timestamp())
    assert claims["exp"] == int(now.timestamp()) + 3600


def test_local_key_is_stored_privately_and_reused(tmp_path):
    path = tmp_path / ".jwt-secret"
    secret = load_or_create_key(path)
    assert len(secret.encode("utf-8")) >= 32
    assert path.read_text(encoding="utf-8") == secret
    assert S_IMODE(path.stat().st_mode) == 0o600
    assert load_or_create_key(path) == secret
