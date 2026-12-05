from contextlib import asynccontextmanager

from fastapi import FastAPI

from database import init_db
from routers import auth, customers, dashboard


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Customer Manager", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(customers.router)
app.include_router(dashboard.router)


@app.get("/")
def root() -> dict[str, str]:
    return {"service": "Customer Manager", "status": "ok"}
