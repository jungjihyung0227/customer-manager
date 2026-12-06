from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from database import init_db
from models import Employee
from routers import auth, customers, dashboard


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Customer Manager", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(customers.router)
app.include_router(dashboard.router)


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


@app.get("/")
def root(request: Request, employee: Employee | None = Depends(auth.current_employee)):
    if "text/html" in request.headers.get("accept", ""):
        response = auth.render_page(request, "page.html", employee, heading="Customer Manager")
        response.headers["Vary"] = "Accept"
        return response
    return JSONResponse({"service": "Customer Manager", "status": "ok"}, headers={"Vary": "Accept"})
