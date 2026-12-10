from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from shared.brand import brand
from shared.config import load_config
from shared.db import init_db

from api import audit, auth
from api.routers import agent_tools, ask, brand as brand_router, estate, nodes, report, system, users, settings, correlations, findings, health, meta, queries, state, wait_types

app_cfg = load_config()

app = FastAPI(title=f"{brand()['name']} API", version="1.0.0")

from shared import runtime_settings


@app.middleware("http")
async def apply_console_sql_target(request, call_next):
    # A SQL Server node saved in the console replaces config.yaml's target (checked every ~10 s).
    runtime_settings.refresh_sql(app_cfg.sql_server)
    return await call_next(request)


# Registered before CORS, so CORS wraps it and a 401 still carries the CORS headers.
app.middleware("http")(auth.auth_middleware)
# Registered after auth, so it wraps it and sees the signed-in user once the request is done.
app.middleware("http")(audit.audit_middleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=app_cfg.api.cors_origins or ["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(brand_router.router)
app.include_router(settings.router)
app.include_router(nodes.router)
app.include_router(estate.router)
app.include_router(report.router)
app.include_router(system.router)
app.include_router(users.router)
app.include_router(audit.router)

app.include_router(state.router)
app.include_router(findings.router)
app.include_router(queries.router)
app.include_router(meta.router)
app.include_router(health.router)
app.include_router(wait_types.router)
app.include_router(correlations.router)
app.include_router(ask.router)
# Off unless agent_tools.enabled is set in config.yaml (see shared/config.py's
# AgentToolsConfig) - importing the router is always safe either way, the
# feature gate lives inside _require_agent_tools_access() per-request.
app.include_router(agent_tools.router)


@app.on_event("startup")
def on_startup():
    init_db()


@app.get("/api/health")
def health():
    return {"status": "ok"}
