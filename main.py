from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from backend.seed import seed_data
from backend.routers import auth, doctors, staff, tokens


@asynccontextmanager
async def lifespan(app: FastAPI):
    seed_data()
    yield


app = FastAPI(
    title="MediQ - OPD Queue & Token Management API",
    version="1.0.0",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory="frontend/static"), name="static")

app.include_router(auth.router)
app.include_router(doctors.router)
app.include_router(staff.router)
app.include_router(tokens.router)


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/login")


@app.get("/login", include_in_schema=False)
def login_page():
    return FileResponse("frontend/login.html")


@app.get("/book", include_in_schema=False)
def book_page():
    return FileResponse("frontend/book.html")