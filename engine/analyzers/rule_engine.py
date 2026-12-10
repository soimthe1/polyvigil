from __future__ import annotations

import datetime as dt
import logging

from shared.config import AppConfig
from shared.db import session_scope
from shared.models import Snapshot

from engine.collectors import pain_points_immediate
from engine.connectors import influx
from shared.narrative import generator
from shared.narrative.fix_sql import build_fix_sql

from . import health_summary, correlation
from .common import auto_resolve_stale, upsert_finding

logger = logging.getLogger(__name__)

CATEGORY = "immediate"


def run(app_cfg: AppConfig) -> None:
    sql_cfg = app_cfg.sql_server
    th = app_cfg.thresholds
    raw = pain_points_immediate.collect_raw(sql_cfg)
    active_keys: set[str] = set()

    # Feed the trend engine: record the average fragmentation seen this cycle
    # so it can fit a trend line later without an extra DMV round trip.
    # Always write a point, even when nothing is fragmented above the
    # threshold (0.0) - SQL_FRAGMENTATION's own WHERE clause already filters
    # to just the significant indexes (>10%, >500 pages), so an empty list
    # here is a real "nothing meaningfully fragmented right now" 0% reading,
    # not missing data. Writing only when non-empty (the old behavior) is
    # why the "Index Fragmentation" trend chart could go a full rule-engine
    # cycle (15 min by default) or longer with no point at all on a healthy
    # server, which reads as "this panel doesn't work" rather than "all good".
    avg_frag = (
        sum(r["avg_fragmentation_in_percent"] for r in raw["fragmentation"]) / len(raw["fragmentation"])
        if raw["fragmentation"]
        else 0.0
    )
    influx.write_metrics(app_cfg.storage.influxdb, "sql_fragmentation_avg", {"server": sql_cfg.name}, {"avg_pct": avg_frag})

    with session_scope() as db:
        snapshot_row = db.get(Snapshot, sql_cfg.name)
        snapshot_data = snapshot_row.data if snapshot_row else {}

        # --- blocking ---------------------------------------------------
        if raw["blocking"]:
            max_wait_ms = max((r["wait_time"] or 0) for r in raw["blocking"])
            max_wait_s = max_wait_ms / 1000.0
            if max_wait_s >= th.blocking_duration_seconds:
                key = "blocking_chain"
                active_keys.add(key)
                _write(db, app_cfg, key, "warning" if max_wait_s < 120 else "critical",
                       blocked_count=len(raw["blocking"]), max_wait_seconds=max_wait_s,
                       raw_data={"sessions": raw["blocking"][:20]})

        # --- missing indexes ---------------------------------------------
        for row in raw["missing_indexes"][:5]:
            if not row.get("impact_score"):
                continue
            key = f"missing_index:{row['database_name']}.{row['table_name']}"
            active_keys.add(key)
            _write(db, app_cfg, "missing_index", "warning", finding_key=key,
                   table_name=row["table_name"], database_name=row["database_name"],
                   impact_score=row["impact_score"], raw_data=row)

        # --- fragmentation --------------------------------------------------
        for row in raw["fragmentation"]:
            pct = row["avg_fragmentation_in_percent"]
            if pct < th.fragmentation_warning_pct:
                continue
            key = f"fragmentation:{row['database_name']}.{row['table_name']}.{row['index_name']}"
            active_keys.add(key)
            severity = "critical" if pct >= th.fragmentation_critical_pct else "warning"
            _write(db, app_cfg, "index_fragmentation", severity, finding_key=key,
                   table_name=row["table_name"], index_name=row["index_name"],
                   database_name=row["database_name"], fragmentation_pct=pct, raw_data=row)

        # --- stale statistics ------------------------------------------------
        now = dt.datetime.utcnow()
        for row in raw["stale_stats"]:
            last_updated = row.get("last_updated")
            if not last_updated:
                continue
            days = (now - last_updated).total_seconds() / 86400.0
            if days < th.stats_stale_days or not row.get("modification_counter"):
                continue
            key = f"stale_stats:{row['database_name']}.{row['table_name']}.{row['stats_name']}"
            active_keys.add(key)
            _write(db, app_cfg, "stale_statistics", "warning", finding_key=key,
                   table_name=row["table_name"], database_name=row["database_name"],
                   days_since_update=days, modification_count=row["modification_counter"], raw_data=row)

        # --- disk free --------------------------------------------------------
        for row in raw["disk_free"]:
            pct = row.get("pct_free")
            if pct is None:
                continue
            if pct >= th.disk_free_warning_pct:
                continue
            key = f"disk_free_low:{row['volume_mount_point']}"
            active_keys.add(key)
            severity = "critical" if pct < th.disk_free_critical_pct else "warning"
            _write(db, app_cfg, "disk_free_low", severity, finding_key=key,
                   volume=row["volume_mount_point"], pct_free=pct, raw_data=row)

        # --- failed jobs --------------------------------------------------
        for row in raw["failed_jobs"][:10]:
            key = f"failed_job:{row['job_name']}:{row['run_date']}:{row['run_time']}"
            active_keys.add(key)
            _write(db, app_cfg, "failed_job", "warning", finding_key=key,
                   job_name=row["job_name"], raw_data=row)

        # --- CPU / memory pressure, from the latest current-state snapshot ---
        counters = snapshot_data.get("counters", {})
        sys_info = snapshot_data.get("sys_info", {})
        ple = counters.get("Page life expectancy")
        if ple is not None and ple < th.page_life_expectancy_min_seconds:
            key = "low_page_life_expectancy"
            active_keys.add(key)
            _write(db, app_cfg, key, "warning", ple_seconds=ple, raw_data={"ple": ple})

        # ================= Tier 1/2 additions =================

        # --- database unusable state --------------------------------------
        for row in raw["database_state"]:
            key = f"database_unusable_state:{row['database_name']}"
            active_keys.add(key)
            _write(db, app_cfg, "database_unusable_state", "critical", finding_key=key,
                   database_name=row["database_name"], state=row["state_desc"], raw_data=row)

        # --- tempdb file count vs CPU cores -------------------------------
        cpu_count = sys_info.get("cpu_count")
        if raw["tempdb_file_count"] and cpu_count:
            file_count = raw["tempdb_file_count"][0]["file_count"]
            sample_physical_name = raw["tempdb_file_count"][0].get("sample_physical_name")
            recommended = min(cpu_count, 8)
            if file_count < recommended:
                key = "tempdb_file_count"
                active_keys.add(key)
                _write(db, app_cfg, key, "warning",
                       file_count=file_count, cpu_count=cpu_count, recommended=recommended,
                       sample_physical_name=sample_physical_name,
                       raw_data={"file_count": file_count, "cpu_count": cpu_count, "sample_physical_name": sample_physical_name})

        # --- long-running open transactions -------------------------------
        for row in raw["long_running_transactions"]:
            duration = row["duration_seconds"] or 0
            if duration < th.long_running_transaction_warning_seconds:
                continue
            key = f"long_running_transaction:{row['session_id']}"
            active_keys.add(key)
            severity = "critical" if duration >= th.long_running_transaction_critical_seconds else "warning"
            _write(db, app_cfg, "long_running_transaction", severity, finding_key=key,
                   duration_seconds=duration, database_name=row.get("database_name") or "unknown", raw_data=row)

        # --- real CPU utilization % ----------------------------------------
        cpu_util = snapshot_data.get("cpu_utilization", {})
        cpu_pct = cpu_util.get("SQLProcessUtilization")
        if cpu_pct is not None and cpu_pct >= th.cpu_high_pct:
            key = "high_cpu"
            active_keys.add(key)
            severity = "critical" if cpu_pct >= min(th.cpu_high_pct + 10, 98) else "warning"
            _write(db, app_cfg, key, severity, cpu_pct=cpu_pct, raw_data=cpu_util)

        # --- IO latency ------------------------------------------------------
        for row in snapshot_data.get("io_latency", []):
            db_name = row.get("database_name") or "unknown"
            file_name = row.get("physical_name") or "unknown"
            for io_type, stall_key, count_key in (("read", "io_stall_read_ms", "num_of_reads"),
                                                    ("write", "io_stall_write_ms", "num_of_writes")):
                count = row.get(count_key) or 0
                if count <= 0:
                    continue
                latency_ms = (row.get(stall_key) or 0) / count
                if latency_ms < th.io_latency_warning_ms:
                    continue
                key = f"io_latency_high:{db_name}:{file_name}:{io_type}"
                active_keys.add(key)
                severity = "critical" if latency_ms >= th.io_latency_critical_ms else "warning"
                _write(db, app_cfg, "io_latency_high", severity, finding_key=key,
                       database_name=db_name, file_name=file_name, latency_ms=latency_ms, io_type=io_type,
                       raw_data=row)

        # --- configuration sanity checks ------------------------------------
        config_by_name = {r["name"]: r for r in raw["config_settings"]}
        maxdop_row = config_by_name.get("max degree of parallelism")
        if maxdop_row and maxdop_row["value_in_use"] == 0 and cpu_count and cpu_count >= 4:
            key = "maxdop_not_configured"
            active_keys.add(key)
            _write(db, app_cfg, key, "warning", cpu_count=cpu_count, raw_data=maxdop_row)

        cost_row = config_by_name.get("cost threshold for parallelism")
        if cost_row and cost_row["value_in_use"] <= 5:
            key = "cost_threshold_default"
            active_keys.add(key)
            _write(db, app_cfg, key, "warning", current_value=cost_row["value_in_use"], raw_data=cost_row)

        mem_row = config_by_name.get("max server memory (MB)")
        physical_memory_mb = (sys_info.get("physical_memory_kb") or 0) / 1024.0
        if mem_row and mem_row["value_in_use"] > 2_000_000 and physical_memory_mb:  # default is ~2147483647 MB
            key = "max_server_memory_unbounded"
            active_keys.add(key)
            _write(db, app_cfg, key, "warning", physical_memory_mb=physical_memory_mb, raw_data=mem_row)

        # --- transaction log health (per-database) --------------------------
        for row in raw["log_health"]:
            db_name = row["database_name"]
            vlf_count = row.get("vlf_count")
            if vlf_count is not None and vlf_count >= th.vlf_count_warning:
                key = f"log_vlf_high:{db_name}"
                active_keys.add(key)
                severity = "critical" if vlf_count >= th.vlf_count_critical else "warning"
                _write(db, app_cfg, "log_vlf_high", severity, finding_key=key,
                       database_name=db_name, vlf_count=vlf_count, raw_data=row)

            log_used_pct = row.get("log_used_percent")
            if log_used_pct is not None and log_used_pct >= th.log_used_pct_warning:
                key = f"log_used_high:{db_name}"
                active_keys.add(key)
                severity = "critical" if log_used_pct >= th.log_used_pct_critical else "warning"
                _write(db, app_cfg, "log_used_high", severity, finding_key=key,
                       database_name=db_name, log_used_percent=log_used_pct, raw_data=row)

        # --- deadlocks (aggregate, not per-event) ---------------------------
        cutoff = now - dt.timedelta(minutes=th.deadlock_lookback_minutes)
        recent_deadlocks = [r for r in raw["deadlocks"] if r.get("event_time") and r["event_time"] >= cutoff]
        if recent_deadlocks:
            key = "deadlocks_detected"
            active_keys.add(key)
            severity = "critical" if len(recent_deadlocks) > 2 else "warning"
            _write(db, app_cfg, key, severity,
                   count=len(recent_deadlocks), lookback_minutes=th.deadlock_lookback_minutes,
                   raw_data={"events": [str(r["event_time"]) for r in recent_deadlocks[:10]]})

        # --- backup staleness -------------------------------------------------
        for row in raw["backup_status"]:
            db_name = row["database_name"]

            last_full = row.get("last_full_backup")
            days_since_full = (now - last_full).total_seconds() / 86400.0 if last_full else 999.0
            if days_since_full >= th.backup_full_stale_days:
                key = f"backup_full_stale:{db_name}"
                active_keys.add(key)
                _write(db, app_cfg, "backup_full_stale", "critical", finding_key=key,
                       database_name=db_name, days_since_backup=days_since_full, raw_data=row)

            recovery_model = (row.get("recovery_model_desc") or "").upper()
            if recovery_model in ("FULL", "BULK_LOGGED"):
                last_log = row.get("last_log_backup")
                hours_since_log = (now - last_log).total_seconds() / 3600.0 if last_log else 9999.0
                if hours_since_log >= th.backup_log_stale_hours:
                    key = f"backup_log_stale:{db_name}"
                    active_keys.add(key)
                    _write(db, app_cfg, "backup_log_stale", "warning", finding_key=key,
                           database_name=db_name, hours_since_backup=hours_since_log, raw_data=row)

        resolved = auto_resolve_stale(db, server_name=sql_cfg.name, category=CATEGORY, active_keys=active_keys)
        if resolved:
            logger.info("Auto-resolved %d '%s' findings for %s", resolved, CATEGORY, sql_cfg.name)

        # This session has autoflush disabled, so everything written above
        # (new findings, severity updates, auto-resolves) is still only
        # PENDING in this transaction - a query run right now wouldn't see
        # any of it yet, only what was already committed before this run
        # started. Flush explicitly so the health verdict below is computed
        # from the true current state, not a stale pre-this-run snapshot.
        db.flush()

        # Recompute the plain-language overall verdict from whatever findings
        # exist right now (across ALL categories, not just this run's).
        health_summary.compute_and_store(app_cfg, db)

        # Same idea, one level more specific: group related findings and
        # explain the likely shared root cause, instead of leaving the DBA
        # to spot the connection across separate cards themselves.
        correlation.run(app_cfg, db)


def _write(db, app_cfg: AppConfig, template_key: str, severity: str, finding_key: str | None = None,
           raw_data: dict | None = None, **template_kwargs) -> None:
    sql_cfg = app_cfg.sql_server
    finding_key = finding_key or template_key
    baseline = generator.render_baseline(template_key, **template_kwargs)
    texts, source = generator.enhance(app_cfg.llm, template_key, baseline, context=template_kwargs)
    fix_sql = build_fix_sql(template_key, raw_data, **template_kwargs)

    metric_value = None
    metric_unit = None
    for candidate_key, unit in (
        ("max_wait_seconds", "s"), ("impact_score", "score"), ("fragmentation_pct", "%"),
        ("days_since_update", "days"), ("pct_free", "%"), ("ple_seconds", "s"),
        ("duration_seconds", "s"), ("cpu_pct", "%"), ("latency_ms", "ms"),
        ("vlf_count", "VLFs"), ("log_used_percent", "%"), ("count", "events"),
        ("days_since_backup", "days"), ("hours_since_backup", "hours"), ("file_count", "files"),
    ):
        if candidate_key in template_kwargs:
            metric_value = template_kwargs[candidate_key]
            metric_unit = unit
            break

    upsert_finding(
        db,
        server_name=sql_cfg.name,
        category=CATEGORY,
        severity=severity,
        finding_key=finding_key,
        title_en=baseline["title_en"],
        title_ar=baseline["title_ar"],
        description_en=texts["description_en"],
        description_ar=texts["description_ar"],
        recommendation_en=texts["recommendation_en"],
        recommendation_ar=texts["recommendation_ar"],
        metric_value=metric_value,
        metric_unit=metric_unit,
        raw_data=raw_data,
        fix_sql=fix_sql,
        narrative_source=source,
    )
