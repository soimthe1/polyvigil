FROM python:3.11-slim-bookworm

# --- Microsoft ODBC driver for SQL Server -----------------------------------
# Added ONLY for the optional agent-tools endpoints (api/routers/agent_tools.py,
# gated behind config.yaml's agent_tools.enabled - see shared/config.py's
# AgentToolsConfig). Every other endpoint in this image reads Postgres only
# and never needed this. Mirrors engine/Dockerfile's install exactly (same
# driver version, since both images talk to the same SQL Server target) but
# skips engine's sentence_transformers model bake step - that's Qdrant-only,
# unrelated to this image.
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl gnupg2 apt-transport-https ca-certificates \
    && mkdir -p /usr/share/keyrings \
    && curl -sSL https://packages.microsoft.com/keys/microsoft.asc \
        | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg \
    && echo "deb [arch=amd64,arm64,armhf signed-by=/usr/share/keyrings/microsoft-prod.gpg] https://packages.microsoft.com/debian/12/prod bookworm main" \
        > /etc/apt/sources.list.d/mssql-release.list \
    && apt-get update \
    && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql17 unixodbc-dev gcc \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY api/requirements.txt ./api/requirements.txt
RUN pip install --no-cache-dir -r api/requirements.txt

COPY shared ./shared
COPY api ./api

# Only what agent_tools.py needs from engine/ - NOT the whole package, so
# this image doesn't pick up qdrant_client.py/influx.py or their heavier
# dependencies (sentence_transformers etc.), which stay engine-only. engine/
# itself has no __init__.py (same as in engine/Dockerfile) - Python 3's
# implicit namespace packages resolve engine.connectors.mssql fine as long
# as the connectors/ and collectors/ subpackages (which DO have __init__.py)
# are present under it.
COPY engine/connectors/__init__.py engine/connectors/mssql.py ./engine/connectors/
COPY engine/collectors/__init__.py engine/collectors/pain_points_immediate.py ./engine/collectors/
# Fleet: the Test button runs the same probes as the engine (engine/telemetry), and the probe
# runner shares the finding helpers (engine/analyzers/common.py).
COPY engine/telemetry ./engine/telemetry
COPY engine/analyzers/__init__.py engine/analyzers/common.py ./engine/analyzers/

# Alembic migrations (see shared/db.py's init_db(), which runs these
# automatically on every startup) - alembic.ini's %(here)s must resolve
# next to migrations/, so both are copied to /app alongside shared/.
COPY alembic.ini ./alembic.ini
COPY migrations ./migrations

ENV PYTHONPATH=/app
ENV PYTHONUNBUFFERED=1

EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
