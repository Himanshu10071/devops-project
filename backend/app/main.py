import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from secrets import compare_digest

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.middleware.cors import CORSMiddleware
from prometheus_fastapi_instrumentator import Instrumentator
from sqlalchemy import text
from sqlalchemy.orm import Session

from .config import settings
from .db import SessionLocal, get_db
from .demo_sessions import cleanup_expired
from .routers import checkins, dashboard, demo, members, plans, trainers

def prune_demo_records():
    with SessionLocal() as db:
        cleanup_expired(db)


async def demo_cleanup_loop():
    while True:
        try:
            await asyncio.to_thread(prune_demo_records)
        except Exception:
            logging.getLogger(__name__).exception("Guest demo cleanup failed")
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(_app):
    if not settings.demo_enabled and settings.demo_ip_secret is None:
        yield
        return
    task = asyncio.create_task(demo_cleanup_loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(
    lifespan=lifespan,
    title=settings.app_name,
    version=settings.app_version,
    description="Gym management API: members, membership plans, trainers and attendance.",
)
app.add_middleware(
    CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"]
)
Instrumentator(excluded_handlers=["/metrics", "/health", "/ready"]).instrument(app).expose(
    app, endpoint="/metrics", include_in_schema=False
)


app.include_router(demo.router)


@app.middleware("http")
async def prevent_demo_caching(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/demo/"):
        response.headers["Cache-Control"] = "no-store"
    return response


staff_login = HTTPBasic(auto_error=False, realm="IronPulse")


def require_staff(request: Request, credentials: HTTPBasicCredentials | None = Depends(staff_login)):
    if settings.staff_password is None and not settings.demo_enabled:  # Local staff experience
        return
    if request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        raise HTTPException(status_code=403, detail="Use the IronPulse site")
    password = settings.staff_password.get_secret_value() if settings.staff_password else ""
    if not (
        password and credentials and credentials.username == "staff"
        and compare_digest(credentials.password.encode(), password.encode())
    ):
        raise HTTPException(
            status_code=401, detail="Staff login required",
            headers={"WWW-Authenticate": 'Basic realm="IronPulse"'},
        )


for router in (plans.router, trainers.router, members.router, checkins.router, dashboard.router):
    app.include_router(router, dependencies=[Depends(require_staff)])


@app.get("/", tags=["system"])
def root():
    return {"service": settings.app_name, "version": settings.app_version, "docs": "/docs"}


@app.get("/health", tags=["system"])
def health():
    """Liveness: the process is up. Deliberately does not touch the database."""
    return {"status": "UP"}


@app.get("/ready", tags=["system"])
def ready(db: Session = Depends(get_db)):
    """Readiness: the database is reachable and migrations have created the schema."""
    try:
        db.execute(text("SELECT 1 FROM members LIMIT 1"))
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database not ready") from exc
    return {"status": "READY"}
