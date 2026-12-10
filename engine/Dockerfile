FROM python:3.11-slim-bookworm

# --- Microsoft ODBC driver for SQL Server (needed to reach the listener) ---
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

# CPU-only torch, installed BEFORE requirements.txt on purpose. sentence-
# transformers depends on torch, and a plain `pip install torch` on Linux
# x86_64 pulls the default CUDA build plus ~2+ GB of nvidia-* wheels (cuDNN,
# cuBLAS, NCCL, triton...) that this app never uses - the embedder in
# engine/connectors/qdrant_client.py runs on CPU. With torch already
# satisfied here, the requirements install below skips all of that and the
# image (and the docker save .tar) drops from ~3 GB to ~1 GB. Needs internet
# access to download.pytorch.org on the BUILD machine only (nothing changes
# at runtime or on the air-gapped host). Keep this version compatible with
# sentence-transformers' torch requirement if that gets bumped.
RUN pip install --no-cache-dir torch==2.3.1 --index-url https://download.pytorch.org/whl/cpu

COPY engine/requirements.txt ./engine/requirements.txt
RUN pip install --no-cache-dir -r engine/requirements.txt

RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"

COPY shared ./shared
COPY engine ./engine

# Alembic migrations (see shared/db.py's init_db(), which engine also calls
# from engine/scheduler.py's build_scheduler() - alembic.ini's %(here)s
# must resolve next to migrations/, so both are copied to /app alongside
# shared/, same as api/Dockerfile does).
COPY alembic.ini ./alembic.ini
COPY migrations ./migrations

ENV PYTHONPATH=/app
ENV PYTHONUNBUFFERED=1

CMD ["python", "-m", "engine.main"]