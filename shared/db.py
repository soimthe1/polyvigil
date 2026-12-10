import logging
import os
import time
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from shared.config import load_config

logger = logging.getLogger(__name__)

_engine = None
_SessionLocal = None

# Postgres is an external dependency now (not a bundled container we
# control the startup order of), so a slow-starting or momentarily-restarting
# instance shouldn't take the whole app down on the very first connection
# attempt - retry with backoff before giving up for real.
_STARTUP_MAX_RETRIES = 10
_STARTUP_RETRY_SECONDS = 3

# Arbitrary fixed 64-bit key for a Postgres SESSION-level advisory lock (see
# _run_alembic_upgrade()'s docstring) - just needs to be a constant unique to
# "this app's schema migrations" so it never collides with some other
# unrelated advisory lock a different feature might take later. Not a config
# value on purpose - every process must agree on the exact same number.
_MIGRATION_LOCK_KEY = 72_991_004_411


def get_engine():
    global _engine
    if _engine is None:
        cfg = load_config()
        _engine = create_engine(cfg.storage.postgres.sqlalchemy_url, pool_pre_ping=True)
    return _engine


def get_session_factory():
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(bind=get_engine(), autoflush=False, autocommit=False)
    return _SessionLocal


def init_db():
    """Brings the schema up to date by running every pending Alembic
    migration (see migrations/versions/) - replaces the old v1 approach of
    `Base.metadata.create_all()`, which could create missing tables but
    never ALTER an existing one (the recurring "run scripts/schema_sync.sql
    by hand against production" pain point). shared/models.py stays the single source of schema truth;
    every change to it now goes through `alembic revision --autogenerate`
    instead of a hand-written SQL script.

    Called at startup by BOTH api/main.py AND engine/scheduler.py's
    build_scheduler() - `alembic` is therefore a dependency of BOTH
    api/requirements.txt and engine/requirements.txt (not api-only). The import in
    _run_alembic_upgrade() below is still lazy, just no longer because one
    side never needs it - it's simply not worth paying Alembic's import
    cost for the code paths that never call init_db() at all (session_scope()
    callers, one-off scripts, etc).

    Because BOTH processes normally start around the same moment
    (scripts/dev.ps1 start, or `docker compose up -d`
    bringing up both containers together), _run_alembic_upgrade() below
    wraps the actual migration in a Postgres advisory lock so the two
    can't race each other - see that function's docstring for the exact
    failure mode this fixes (confirmed in practice: a `DuplicateColumn`
    error from one process losing a race to add the same column the other
    had just added).

    ONE-TIME step required before the first deploy of this Alembic-enabled
    code against an already-existing database (e.g. a production database
    that predates Alembic, already has every table, and is only missing
    columns added since): run, once, from a shell with this app's Python
    environment and APP_ENV set for that environment's config:
        alembic stamp 85b1d08e3794
    This tells Alembic "the database is already at this baseline schema"
    without re-running CREATE TABLE on tables that already exist. Skip this
    step entirely for a brand-new/empty database - `alembic upgrade head`
    below then just runs every migration from scratch, in order, including
    the baseline. Do NOT run scripts/schema_sync.sql for the plan_graph
    column anymore if you're picking this up before doing so - the second
    migration in migrations/versions/ adds it for you.

    Retries with backoff on startup - see _STARTUP_MAX_RETRIES comment
    above (an external, unmanaged Postgres instance may still be starting
    up, and Alembic's own connection attempt fails the same way
    create_all()'s did)."""
    last_exc: Exception | None = None
    for attempt in range(1, _STARTUP_MAX_RETRIES + 1):
        try:
            _run_alembic_upgrade()
            if attempt > 1:
                logger.info("Connected to Postgres after %d attempt(s)", attempt)
            return
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt < _STARTUP_MAX_RETRIES:
                logger.warning(
                    "Postgres not reachable yet (attempt %d/%d): %s - retrying in %ds",
                    attempt, _STARTUP_MAX_RETRIES, exc, _STARTUP_RETRY_SECONDS,
                )
                time.sleep(_STARTUP_RETRY_SECONDS)

    logger.error("Could not connect to Postgres after %d attempts - giving up", _STARTUP_MAX_RETRIES)
    raise last_exc


def _run_alembic_upgrade() -> None:
    """Runs the equivalent of `alembic upgrade head` from the repo root,
    programmatically instead of shelling out. alembic.ini lives at the repo
    root next to shared/ (and, inside the api/engine images, at
    /app/alembic.ini next to /app/shared - see api/Dockerfile and
    engine/Dockerfile) - locate it relative to this file rather than
    assuming a working directory, since init_db() may run with a different
    cwd depending on how uvicorn/the engine process was launched.

    The actual database URL is never read from alembic.ini (it's left
    blank there on purpose - no secrets in the image/repo); migrations/
    env.py builds it from shared/config.py's load_config(), same as
    get_engine() above.

    Wrapped in a Postgres SESSION-level advisory lock
    (pg_advisory_lock/pg_advisory_unlock) because engine and api both call
    init_db() at their own startup, normally at close to the same moment -
    without this, two processes can both read "current revision" before
    either commits, both decide the same migration is pending, and race to
    run it: whichever's ALTER TABLE loses the resulting table-lock wait
    wakes up to find the OTHER process's schema change already applied to
    the catalog, and fails with e.g. `psycopg2.errors.DuplicateColumn` even
    though nothing is actually wrong - confirmed happening in practice, not
    theoretical. An advisory lock
    held for the duration of the whole upgrade forces the second process to
    wait until the first fully finishes (commit included), so by the time
    it acquires the lock and re-reads "current revision" itself, Alembic
    correctly sees head already reached and does nothing - no error, no
    retry needed. Advisory locks are tied to the session/connection that
    took them, so a process that dies mid-migration releases it
    automatically - this can't deadlock a future startup."""
    from alembic import command
    from alembic.config import Config

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = Config(os.path.join(repo_root, "alembic.ini"))

    lock_conn = get_engine().connect()
    try:
        lock_conn.execute(text("SELECT pg_advisory_lock(:key)"), {"key": _MIGRATION_LOCK_KEY})
        command.upgrade(cfg, "head")
    finally:
        # Best-effort unlock on the same connection that took the lock -
        # if this fails (e.g. connection already broken), closing the
        # connection right after still releases it, since advisory locks
        # are session-scoped.
        try:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _MIGRATION_LOCK_KEY})
        except Exception:  # noqa: BLE001
            pass
        lock_conn.close()


@contextmanager
def session_scope():
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
