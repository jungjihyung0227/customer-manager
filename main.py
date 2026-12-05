from contextlib import asynccontextmanager

from fastapi import FastAPI

from database import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Customer Manager", lifespan=lifespan)


@app.get("/")
def root() -> dict[str, str]:
    return {"service": "Customer Manager", "status": "ok"}
