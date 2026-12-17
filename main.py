import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from backend.core.config import BASE_DIR
from backend.db.seed import seed_db
from backend.routers import admin, auth, doctors, queue, stream, tokens
from backend.services.event_bus import event_bus

FRONTEND_DIR = BASE_DIR / "frontend"
STATIC_DIR = FRONTEND_DIR / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    seed_db()
    event_bus.bind_loop(asyncio.get_running_loop())
    yield


app = FastAPI(
    title="MediQ Enterprise OPD API",
    description="Real-Time Clinic & Multi-Specialty Hospital OPD Queue Management Platform",
    version="2.0.0",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

app.include_router(auth.router)
app.include_router(doctors.router)
app.include_router(tokens.router)
app.include_router(queue.router)
app.include_router(stream.router)
app.include_router(admin.router)


def _serve_page(filename: str):
    path: Path = FRONTEND_DIR / filename
    if path.exists():
        return FileResponse(path)
    return HTMLResponse(
        content=f"<h2>MediQ Backend Running</h2><p>Frontend page <b>{filename}</b> not built yet. "
        f"Test all live endpoints at <a href='/docs'>/docs</a>.</p>",
        status_code=200,
    )


@app.get("/health", tags=["System"])
def health_check():
    return {"status": "ok", "service": "MediQ Enterprise"}


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    sw_path: Path = STATIC_DIR / "sw.js"
    if sw_path.exists():
        return FileResponse(
            sw_path,
            media_type="application/javascript",
            headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
        )
    return Response(status_code=404)


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    icon_path: Path = STATIC_DIR / "icons" / "icon-192.png"
    if icon_path.exists():
        return FileResponse(icon_path, media_type="image/png")
    return Response(status_code=404)


@app.get("/", include_in_schema=False)
def root_redirect():
    return RedirectResponse(url="/login")


@app.get("/login", include_in_schema=False)
def login_page():
    return _serve_page("login.html")


@app.get("/book", include_in_schema=False)
def book_page():
    return _serve_page("book.html")


@app.get("/kiosk", include_in_schema=False)
def kiosk_page():
    return _serve_page("kiosk.html")


@app.get("/reception", include_in_schema=False)
def reception_page():
    return _serve_page("reception.html")


@app.get("/doctor", include_in_schema=False)
def doctor_page():
    return _serve_page("doctor.html")


@app.get("/display", include_in_schema=False)
def display_page():
    return _serve_page("display.html")


@app.get("/admin", include_in_schema=False)
def admin_page():
    return _serve_page("admin.html")