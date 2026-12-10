from contextlib import asynccontextmanager
from fastapi import FastAPI
from backend.database import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="MediQ OPD API", lifespan=lifespan)


@app.get("/")
def health_check():
    return {"status": "ok", "service": "MediQ"}