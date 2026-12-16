from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse

from database import init_db
from models import Employee
from routers import auth, customers, dashboard


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_dotenv(Path(__file__).resolve().with_name(".env"), override=False)
    init_db()
    yield


app = FastAPI(title="Customer Manager", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(customers.router)
app.include_router(dashboard.router)
app.add_exception_handler(auth.CustomerAccessDenied, auth.customer_access_denied)


@app.middleware("http")
async def renew_auth_cookie(request: Request, call_next):
    response = await call_next(request)
    token = getattr(request.state, "renewed_token", None)
    already_set = any(
        cookie.startswith(f"{auth.COOKIE_NAME}=") for cookie in response.headers.getlist("set-cookie")
    )
    if token and response.status_code < 400 and not already_set:
        auth.set_token_cookie(request, response, token)
    return response


@app.get("/", response_class=HTMLResponse)
def root(request: Request, employee: Employee | None = Depends(auth.current_employee)):
    return auth.render_page(request, "home.html", employee)


@app.get("/health")
def health() -> dict[str, str]:
    return {"service": "Customer Manager", "status": "ok"}
