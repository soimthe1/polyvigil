import logging
import time
from datetime import datetime, timezone

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.blocking import BlockingScheduler

from shared import runtime_settings
from shared.config import AppConfig, load_config
from shared.db import init_db, session_scope
from shared.models import AppSetting

from engine.analyzers import alert_dispatcher, query_analyzer, retention, rule_engine, trend_engine, weekly_report
from engine.collectors import current_state, pain_points_immediate, query_stats
from engine.telemetry import runner as telemetry
from engine.telemetry import intelligence

logger = logging.getLogger(__name__)

# APScheduler's "interval" trigger, by default, does NOT fire on job
# creation - the first run only happens after a FULL interval has elapsed
# from scheduler.start(). For query_analyzer's default 30-minute interval,
# that means every fresh engine start (dev restart or a real deploy) has a
# 30-minute dead period before the first finding/plan analysis shows up
# anywhere, which reads as "is this broken?" far more often than it reads
# as "working as designed". _immediate_and_then(seconds) fixes that: pass
# it as a job's trigger kwargs to make THIS job run once immediately (at
# add_job time) and then settle into the normal interval from there -
# nothing about the interval itself changes, findings just don't sit
# invisible for a full cycle after every startup.
def _immediate_and_then(seconds: int) -> dict:
    return {"trigger": "interval", "seconds": seconds, "next_run_time": datetime.now(timezone.utc)}


def _guarded(name: str, fn, *args) -> None:
    """Runs a job and logs+swallows exceptions so one bad cycle doesn't kill
    the scheduler thread. Each run is recorded for the System health page."""
    started = time.monotonic()
    at = datetime.now(timezone.utc).replace(tzinfo=None)
    error = None
    try:
        # A SQL Server node saved in the console replaces config.yaml's target in place.
        runtime_settings.refresh_sql(load_config().sql_server)
        logger.info("Running job: %s", name)
        fn(*args)
        logger.info("Finished job: %s", name)
    except Exception as exc:
        logger.exception("Job '%s' failed", name)
        error = str(exc).splitlines()[0][:300] if str(exc) else type(exc).__name__
    _record_run(name, at, round((time.monotonic() - started) * 1000), error)


def _record_run(name: str, at: datetime, duration_ms: int, error: str | None) -> None:
    """One row per job (app_settings "job.<name>"), so parallel jobs never overwrite each other."""
    try:
        with session_scope() as db:
            row = db.get(AppSetting, f"job.{name}")
            prev = row.value if row else {}
            value = {
                "last_run": at.isoformat(), "duration_ms": duration_ms, "ok": error is None, "error": error,
                "last_ok": at.isoformat() if error is None else prev.get("last_ok"),
                "runs": (prev.get("runs") or 0) + 1, "failures": (prev.get("failures") or 0) + (error is not None),
            }
            if row:
                row.value = value
            else:
                db.add(AppSetting(key=f"job.{name}", value=value, updated_by="engine"))
    except Exception:  # noqa: BLE001 - bookkeeping must never break a job
        logger.debug("Could not record run of %s", name, exc_info=True)


def build_scheduler(app_cfg: AppConfig) -> BlockingScheduler:
    init_db()
    # misfire_grace_time: APScheduler's default (1 s) silently SKIPS a run that starts a little late
    # because the pool is busy with a long SQL Server cycle; run it late instead, once (coalesce).
    # Telemetry gets its own executor so slow deep-analysis jobs can never starve the fleet checks.
    scheduler = BlockingScheduler(
        timezone="UTC",
        executors={"default": ThreadPoolExecutor(10), "telemetry": ThreadPoolExecutor(1)},
        job_defaults={"misfire_grace_time": 60, "coalesce": True},
    )

    # Every job below runs once immediately on startup (see
    # _immediate_and_then()'s docstring), then settles into its configured
    # interval - added in this exact order (collectors, THEN the analyzers
    # that read what they collect, THEN retention/alerting) so that when
    # everything fires at once on a fresh start, the analyzers' first
    # immediate run has at least a chance of seeing this cycle's freshly
    # collected data rather than racing it - not a hard guarantee (APScheduler's
    # default executor runs jobs in a thread pool, so exact ordering isn't
    # strict), but harmless either way: an analyzer job finding nothing yet
    # on its very first run just catches up on its next tick, same as it
    # always could before this change.
    scheduler.add_job(
        lambda: _guarded("collect_current_state", current_state.collect, app_cfg),
        id="collect_current_state",
        **_immediate_and_then(app_cfg.collection.current_state_interval_seconds),
    )
    scheduler.add_job(
        lambda: _guarded("collect_query_stats", query_stats.collect, app_cfg),
        id="collect_query_stats",
        **_immediate_and_then(app_cfg.collection.query_stats_interval_seconds),
    )
    scheduler.add_job(
        lambda: _guarded("rule_engine", rule_engine.run, app_cfg),
        id="rule_engine",
        **_immediate_and_then(app_cfg.analysis.rule_engine_interval_seconds),
    )
    scheduler.add_job(
        lambda: _guarded("trend_engine", trend_engine.run, app_cfg),
        id="trend_engine",
        **_immediate_and_then(app_cfg.analysis.trend_engine_interval_seconds),
    )
    scheduler.add_job(
        lambda: _guarded("query_analyzer", query_analyzer.run, app_cfg),
        id="query_analyzer",
        **_immediate_and_then(app_cfg.analysis.query_analyzer_interval_seconds),
    )
    scheduler.add_job(
        lambda: _guarded("retention", retention.run, app_cfg),
        id="retention",
        **_immediate_and_then(app_cfg.maintenance.interval_seconds),
    )

    # Independent of the analysis jobs above on purpose - runs on its own
    # schedule and just queries whatever's currently open+unalerted across
    # ALL categories, regardless of which job wrote it. A no-op (returns
    # immediately) whenever alerts.enabled or alerts.channels.email is false,
    # so leaving this job registered costs nothing when the feature is off.
    scheduler.add_job(
        lambda: _guarded("alert_dispatcher", alert_dispatcher.run, app_cfg),
        id="alert_dispatcher",
        **_immediate_and_then(app_cfg.alerts.check_interval_seconds),
    )
    # Plain telemetry for the other database nodes added in the console. Each node has its own
    # interval; this tick only picks the ones that are due, so it can run often and stay cheap.
    scheduler.add_job(
        lambda: _guarded("telemetry", telemetry.run, app_cfg),
        id="telemetry",
        executor="telemetry",
        max_instances=1,
        coalesce=True,
        **_immediate_and_then(15),
    )
    # The AI-DBA layer over every added database: forecasts, anomalies, stability, transport security
    # and a written assessment (engine/telemetry/intelligence.py). History-based, so every 15 minutes is plenty.
    scheduler.add_job(
        lambda: _guarded("node_intelligence", intelligence.run, app_cfg),
        id="node_intelligence",
        max_instances=1,
        coalesce=True,
        **_immediate_and_then(900),
    )
    # Weekly estate report by e-mail: a no-op unless reports.email_enabled (and recipients) are set.
    scheduler.add_job(
        lambda: _guarded("weekly_report", weekly_report.run, app_cfg),
        id="weekly_report",
        trigger="cron",
        day_of_week=app_cfg.reports.weekday,
        hour=app_cfg.reports.hour,
        minute=0,
        coalesce=True,
        misfire_grace_time=3600,
    )
    return scheduler
