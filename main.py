from contextlib import asynccontextmanager
from fastapi import FastAPI

from backend.seed import seed_data
from backend.routers import auth, doctors, staff


@asynccontextmanager
async def lifespan(app: FastAPI):
    seed_data()
    yield


app = FastAPI(
    title="MediQ - OPD Queue & Token Management API",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(auth.router)
app.include_router(doctors.router)
app.include_router(staff.router)


@app.get("/", tags=["Health"])
def health_check():
    return {"status": "ok", "service": "MediQ", "phase": 1}