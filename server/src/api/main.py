"""
auralis/src/api/main.py
─────────────────────────
FastAPI application entry-point for Auralis.

Routes
------
  POST /auth/token            → issue JWT (public, no auth required)
  POST /chat                  → chat handler          (requires: sales_rep | admin)
  WS   /ws/chat               → realtime chat stream  (requires: sales_rep | admin)
  GET  /session/{id}          → session facts handler (requires: admin)
  GET  /analytics/dashboard   → aggregated analytics  (requires: admin)
  GET  /health                → {status: ok, version: ...}

Auto-generated OpenAPI docs (Feature 14)
-----------------------------------------
  /docs        → Swagger UI  (includes Authorize button for Bearer JWT)
  /redoc       → ReDoc
  /openapi.json → raw schema
"""

from __future__ import annotations

import os
import shutil
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse

# pyrefly: ignore [missing-import]
from prometheus_fastapi_instrumentator import Instrumentator
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from src.analytics.tracker import init_analytics_db
from src.api.auth import User, init_users_db, require_roles, seed_admin, seed_demo_user
from src.api.routes.analytics import router as analytics_router
from src.api.routes.auth import router as auth_router
from src.api.routes.chat import router as chat_router
from src.api.routes.kb import router as kb_router
from src.api.schemas import HealthResponse
from src.api.security import SecurityMiddleware
from src.memory.db import init_db
from src.utils.limiter import limiter
from src.utils.logger import get_logger

# ─── Logging Setup ────────────────────────────────────────────────────────────

logger = get_logger("auralis.api")


# ─── Lifespan (Startup / Shutdown) ────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    """No schema, seed, index restore, or other persistent operation at startup."""
    yield

# ─── FastAPI App ──────────────────────────────────────────────────────────────

app = FastAPI(
    title="Auralis AI Sales Agent API",
    description=(
        "Production inference API for Auralis.\n\n"
        "## Authentication\n\n"
        "All endpoints except `GET /health` and `POST /auth/token` require a "
        "valid **Bearer JWT**.\n\n"
        "1. Call `POST /auth/token` with your email and password.\n"
        "2. Copy the `access_token` from the response.\n"
        "3. Click the **Authorize 🔒** button in Swagger UI and paste the token.\n\n"
        "## Roles\n\n"
        "| Role | Permitted endpoints |\n"
        "|------|---------------------|\n"
        "| `admin` | All endpoints |\n"
        "| `sales_rep` | `POST /chat` |\n"
        "| `viewer` | `GET /health` only |\n\n"
        "## Features implemented\n\n"
        "- Zero-shot sales objection classification (Feature 2)\n"
        "- Buyer persona detection (Feature 3)\n"
        "- Sentiment analysis with tone routing (Feature 4)\n"
        "- Strategy-aware, citation-honest response generation (Features 5, 11)\n"
        "- Human handoff escalation (Feature 7)\n"
        "- Decision explainability audit trail (Feature 9)\n"
        "- Cross-session PostgreSQL memory (Feature 10)\n"
        "- Role-based response generation (Feature 13)\n"
        "- Auto-generated OpenAPI documentation (Feature 14)\n"
    ),
    version="1.0.0",
    lifespan=lifespan,
    # Feature 14: interactive API documentation
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # Pydantic errors can contain the submitted password or conversation text.
    errors = [{key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})


# ─── CORS ─────────────────────────────────────────────────────────────────────

allowed_origins_env = os.getenv("ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:4000,http://localhost:5173")
origins = [origin.strip() for origin in allowed_origins_env.split(",") if origin.strip()]
if "*" in origins:
    raise RuntimeError("Wildcard CORS origins are not allowed")

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

# ─── Structured logging middleware ────────────────────────────────────────────


@app.middleware("http")
async def logging_middleware(request: Request, call_next):
    start = time.perf_counter()
    try:
        response = await call_next(request)
        latency = (time.perf_counter() - start) * 1000
        matched_route = request.scope.get("route")
        safe_path = getattr(matched_route, "path", "<unmatched>")
        logger.info(
            "http_request",
            method=request.method,
            path=safe_path,
            status_code=response.status_code,
            latency_ms=round(latency, 2),
        )
        return response
    except Exception as e:
        logger.error("unhandled_exception", path="<request>")
        raise


# ─── Prometheus instrumentation and authenticated metrics ─────────────────────────

Instrumentator().instrument(app)
app.add_middleware(SecurityMiddleware)


@app.get("/metrics", include_in_schema=False)
async def metrics(current_user: User = require_roles("admin")) -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


# ─── Health Check ─────────────────────────────────────────────────────────────


@app.get("/", tags=["Observability"])
@app.head("/", tags=["Observability"])
async def root_probe() -> dict[str, str]:
    return {"status": "ok", "service": "Auralis API"}


@app.get(
    "/health",
    response_model=HealthResponse,
    tags=["Observability"],
    summary="Liveness / readiness probe for container orchestrators.",
    description=(
        "Returns `{status: ok}` when the API process is running. "
        "No authentication required. "
        "Kubernetes liveness probes and uptime monitors should call this endpoint."
    ),
)
async def health() -> dict[str, str]:
    return {"status": "ok", "version": "1.0.0"}


# ─── Routers ──────────────────────────────────────────────────────────────────

# Public — no auth required on POST /auth/token itself
app.include_router(auth_router)

# Protected — role guards are declared per-endpoint in the route handlers
app.include_router(chat_router, tags=["Conversation & Memory"])
app.include_router(kb_router, prefix="/kb", tags=["Knowledge Base"])
app.include_router(analytics_router)


# ─── OpenAPI: inject BearerAuth security scheme ───────────────────────────────
# This makes the Authorize 🔒 button appear in Swagger UI so testers can
# paste a JWT without manually setting the header. (Feature 14)


def _custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    schema.setdefault("components", {}).setdefault("securitySchemes", {})
    schema["components"]["securitySchemes"]["BearerAuth"] = {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT",
        "description": "Paste the access_token returned by POST /auth/token.",
    }
    app.openapi_schema = schema
    return schema


app.openapi = _custom_openapi  # type: ignore[method-assign]


# ─── Dev server entrypoint ────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("src.api.main:app", host="127.0.0.1", port=8001, ws_max_size=16384)
