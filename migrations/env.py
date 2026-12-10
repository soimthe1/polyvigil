"""
Alembic environment script - wires migrations into THIS app's existing
config/secret machinery instead of duplicating it. Deliberately does NOT
read a connection string from alembic.ini (see that file's comment) - the
one and only place that knows how to build the real Postgres URL (APP_ENV
-> config.yaml/config.prod.yaml -> storage.postgres -> resolve_secret() for
the password) stays shared/config.py + shared/db.py, exactly as it already
did for every other part of this app. This file just asks shared/db.py for
the same engine everything else uses.

target_metadata is shared/models.py's Base.metadata - the SAME SQLAlchemy
models every collector/analyzer/API route already imports. Every future
schema change goes through: (1) edit shared/models.py, (2) `alembic revision
--autogenerate -m "..."`, (3) review the generated script, (4) it applies
itself automatically the next time the API container starts (see
shared/db.py's init_db()) - no more hand-written scripts/schema_sync.sql-
style catch-up scripts, and no more manually running SQL against production.
"""
import logging
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.engine import Connection

from alembic import context

from shared.models import Base

config = context.config

# Only when run as the alembic CLI. Inside the api/engine (shared/db.py init_db) logging is already
# configured, and fileConfig would reset it to WARNING and silence every existing logger.
if config.config_file_name is not None and not logging.getLogger().handlers:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _get_url() -> str:
    # ALEMBIC_DATABASE_URL is an escape hatch for local testing (e.g.
    # generating/reviewing a migration against a scratch SQLite/Postgres
    # instance) WITHOUT touching real production config - never set this in
    # the actual deployed environment. Normal operation (dev AND production)
    # always falls through to the real app config below, so a migration
    # generated or applied without this override is exactly what runs
    # against the real database.
    import os
    override = os.environ.get("ALEMBIC_DATABASE_URL")
    if override:
        return override

    from shared.config import load_config
    return load_config().storage.postgres.sqlalchemy_url


def run_migrations_offline() -> None:
    """Emits SQL to stdout without a live DB connection - not used by this
    app's normal flow (init_db() always runs online), kept only because
    it's a harmless, standard part of the Alembic template and costs
    nothing to leave in for anyone who wants to preview raw SQL."""
    context.configure(
        url=_get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def _do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    from sqlalchemy import create_engine

    connectable = create_engine(_get_url(), poolclass=pool.NullPool)
    with connectable.connect() as connection:
        _do_run_migrations(connection)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
