import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import assessment, auth, scheduler
from .db import Base, SessionLocal, engine
from .migrate import ensure_schema
from .routers import admin, assessment as assessment_router, attachments, auth as auth_router, labels, matrix, reports, requests, search, workflow

ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:3000,http://localhost:5173").split(",") if o.strip()]


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    ensure_schema(engine)  # add columns introduced after the database was created
    with SessionLocal() as db:
        auth.seed_demands(db)
        auth.seed_accounts(db)
        auth.seed_teams(db)
        assessment.recover(db)  # a run the last process was in the middle of goes back in the queue
    running = scheduler.start()
    yield
    if running is not None:
        running.shutdown(wait=False)


app = FastAPI(title="Assign me a SPOC", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def origin_guard(request: Request, call_next):
    """Cookie sessions: refuse state-changing requests that come from an unexpected origin
    (defence in depth on top of SameSite=Lax cookies)."""
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and auth.COOKIE_NAME in request.cookies:
        origin = request.headers.get("origin")
        if origin and origin not in ORIGINS:
            return JSONResponse({"detail": "Request blocked: unexpected origin."}, status_code=403)
    return await call_next(request)


app.include_router(auth_router.router)
app.include_router(requests.router)
app.include_router(workflow.router)
app.include_router(admin.router)
app.include_router(reports.router)
app.include_router(attachments.router)
app.include_router(assessment_router.router)
app.include_router(labels.router)
app.include_router(matrix.router)
app.include_router(search.router)
