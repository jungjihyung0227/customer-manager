import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

import bcrypt
import jwt
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import SessionLocal
from local_auth_key import KEY_PATH, load_or_create_key
from models import Employee

router = APIRouter(prefix="/auth", tags=["인증"])
templates = Jinja2Templates(directory=Path(__file__).resolve().parents[1] / "templates")
COOKIE_NAME = "customer_manager_token"
TOKEN_LIFETIME = timedelta(minutes=60)
RENEWAL_WINDOW = timedelta(minutes=5)
TOKEN_ISSUER = "customer-manager"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
EXPIRED_MESSAGE = "세션이 만료되었습니다"
LOGIN_REQUIRED = "로그인이 필요합니다."
APPROVAL_REQUIRED = "고객 및 매출 데이터는 관리자 승인 후 이용할 수 있습니다."
LOGIN_ERROR = "이메일 또는 비밀번호가 올바르지 않습니다."
DUPLICATE_EMAIL = "이미 가입된 이메일입니다."
DUMMY_HASH = bcrypt.hashpw(b"dummy-password", bcrypt.gensalt())


def get_session():
    with SessionLocal() as session:
        yield session


def jwt_secret(request: Request):
    secret = os.environ.get("CUSTOMER_MANAGER_JWT_SECRET")
    if secret is None:
        server = request.scope.get("server")
        if (
            not server or server[0] not in LOOPBACK_HOSTS
            or not request.client or request.client.host not in LOOPBACK_HOSTS
            or request.url.hostname not in LOOPBACK_HOSTS
        ):
            return None
        try:
            secret = load_or_create_key(KEY_PATH)
        except (OSError, UnicodeError):
            return None
    return secret if len(secret.encode("utf-8")) >= 32 else None


def issue_token(employee_id: int, secret: str, now: datetime) -> str:
    return jwt.encode(
        {"sub": str(employee_id), "iss": TOKEN_ISSUER, "iat": now, "exp": now + TOKEN_LIFETIME},
        secret,
        algorithm="HS256",
    )


def current_employee(request: Request, session: Session = Depends(get_session)) -> Employee | None:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    secret = jwt_secret(request)
    if not secret:
        return None
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            issuer=TOKEN_ISSUER,
            options={"require": ["sub", "exp", "iat", "iss"]},
        )
        employee_id = int(claims["sub"])
    except jwt.ExpiredSignatureError:
        request.state.token_expired = True
        return None
    except (jwt.InvalidTokenError, ValueError):
        return None

    employee = session.get(Employee, employee_id)
    if employee and employee.is_active and employee.password_hash:
        now = datetime.now(timezone.utc)
        remaining = int(claims["exp"]) - now.timestamp()
        if remaining <= 0:
            request.state.token_expired = True
            return None
        if remaining <= RENEWAL_WINDOW.total_seconds():
            request.state.renewed_token = issue_token(employee.employee_id, secret, now)
        return employee
    return None


def protected_page(request: Request, employee: Employee | None, *, heading: str):
    if employee:
        return render_page(request, "page.html", employee, heading=heading)

    accept = request.headers.get("accept", "")
    media_types = {part.split(";", 1)[0].strip().lower() for part in accept.split(",")}
    headers = {"Cache-Control": "no-store", "Vary": "Accept"}
    if "application/json" in media_types:
        return JSONResponse({"detail": LOGIN_REQUIRED}, status_code=401, headers=headers)
    if "text/html" in media_types and getattr(request.state, "token_expired", False):
        login_url = request.url_for("login_page").include_query_params(expired=1)
        response = RedirectResponse(login_url, status_code=303, headers=headers)
        clear_token_cookie(request, response)
        return response

    response = render_page(request, "page.html", heading=heading, status_code=401, error=LOGIN_REQUIRED)
    response.headers["Vary"] = "Accept"
    return response


def render_page(request, name, employee=None, *, status_code=200, **context):
    return templates.TemplateResponse(
        request=request,
        name=name,
        context={"employee": employee, **context},
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


class CustomerAccessDenied(Exception):
    def __init__(self, response: Response):
        self.response = response


async def customer_access_denied(request: Request, error: CustomerAccessDenied) -> Response:
    return error.response


def require_customer_access(
    request: Request, employee: Employee | None = Depends(current_employee),
) -> Employee:
    if employee is None:
        raise CustomerAccessDenied(protected_page(request, employee, heading="고객 관리"))
    if not employee.customer_access_approved:
        if "application/json" in request.headers.get("accept", "").lower():
            raise HTTPException(403, APPROVAL_REQUIRED, headers={"Cache-Control": "no-store"})
        raise CustomerAccessDenied(render_page(
            request, "page.html", employee, heading="고객 관리",
            status_code=403, error=APPROVAL_REQUIRED,
        ))
    return employee


ApprovedEmployee = Annotated[Employee, Depends(require_customer_access)]


def check_form_origin(request: Request):
    origin = request.headers.get("origin")
    if request.headers.get("sec-fetch-site") == "cross-site" or (
        origin is not None and origin != str(request.base_url).rstrip("/")
    ):
        raise HTTPException(403, "다른 사이트에서 제출한 요청입니다.")


@router.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request, employee: Employee | None = Depends(current_employee)):
    return render_page(request, "signup.html", employee)


@router.post("/signup", response_class=HTMLResponse, dependencies=[Depends(check_form_origin)])
def signup(
    request: Request,
    name: str = Form(),
    email: str = Form(),
    department: str = Form(),
    password: str = Form(),
    session: Session = Depends(get_session),
    employee: Employee | None = Depends(current_employee),
):
    name, department, email = name.strip(), department.strip(), email.strip().lower()
    if not name or not department or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        return render_page(request, "signup.html", employee, status_code=400,
                           error="이름, 부서와 올바른 이메일을 입력해 주세요.")
    password_bytes = password.encode("utf-8")
    if len(password) < 8 or len(password_bytes) > 72:
        return render_page(request, "signup.html", employee, status_code=400,
                           error="비밀번호는 8자 이상, UTF-8 기준 72바이트 이하여야 합니다.")

    existing_id = session.scalar(
        select(Employee.employee_id).where(func.lower(Employee.email) == email).limit(1)
    )
    if existing_id is not None:
        return render_page(request, "signup.html", employee, status_code=409, error=DUPLICATE_EMAIL)

    session.add(Employee(
        employee_name=name,
        email=email,
        department=department,
        hired_at=datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d %H:%M:%S"),
        password_hash=bcrypt.hashpw(password_bytes, bcrypt.gensalt()).decode("ascii"),
    ))
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        if session.scalar(select(Employee.employee_id).where(Employee.email == email)) is None:
            raise
        return render_page(request, "signup.html", employee, status_code=409, error=DUPLICATE_EMAIL)
    return RedirectResponse(request.url_for("login_page"), status_code=303)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, expired: bool = False, employee: Employee | None = Depends(current_employee)):
    return render_page(request, "login.html", employee, error=EXPIRED_MESSAGE if expired else None)


@router.post("/login", response_class=HTMLResponse, dependencies=[Depends(check_form_origin)])
def login(
    request: Request,
    email: str = Form(),
    password: str = Form(),
    session: Session = Depends(get_session),
    current: Employee | None = Depends(current_employee),
):
    employee = session.scalar(select(Employee).where(Employee.email == email.strip().lower()))
    stored_hash = employee.password_hash if employee and employee.is_active else None
    password_bytes = password.encode("utf-8")
    password_matches = len(password_bytes) <= 72 and bcrypt.checkpw(
        password_bytes, stored_hash.encode("ascii") if stored_hash else DUMMY_HASH
    )
    if not stored_hash or not password_matches:
        return render_page(request, "login.html", current, status_code=401, error=LOGIN_ERROR)

    secret = jwt_secret(request)
    if not secret:
        raise HTTPException(503, "인증 서버 설정을 확인해 주세요.")
    token = issue_token(employee.employee_id, secret, datetime.now(timezone.utc))
    next_page = "customers_page" if employee.customer_access_approved else "root"
    response = RedirectResponse(request.url_for(next_page), status_code=303)
    set_token_cookie(request, response, token)
    return response


def set_token_cookie(request: Request, response, token: str):
    # JWT 만료 뒤에도 브라우저에 만료 안내를 보낼 수 있도록 브라우저 세션 쿠키로 둔다.
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        COOKIE_NAME,
        token,
        httponly=True,
        secure=secure_cookie(request),
        samesite="lax",
        path="/",
    )


def clear_token_cookie(request: Request, response):
    response.headers["Cache-Control"] = "no-store"
    response.delete_cookie(
        COOKIE_NAME, path="/", httponly=True, secure=secure_cookie(request), samesite="lax"
    )


def secure_cookie(request: Request) -> bool:
    return request.url.scheme == "https" or request.url.hostname not in LOOPBACK_HOSTS


@router.post("/logout", dependencies=[Depends(check_form_origin)])
def logout(request: Request):
    response = RedirectResponse(request.url_for("login_page"), status_code=303)
    clear_token_cookie(request, response)
    return response
