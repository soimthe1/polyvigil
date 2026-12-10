"""
InfluxDB 3.x connector. Note this is a different product from InfluxDB 1.x/2.x
- different write protocol (line protocol over the v3 client, not the v2
write API), different query language (SQL via DataFusion, not Flux). If you
ever point this at a 1.x/2.x instance instead, this file needs to change
back to the influxdb-client library and Flux queries.

The InfluxConfig.bucket field is reused here to mean the v3 "database" name
(v3 has no separate bucket/org concept the way v2 Cloud does - org is
effectively unused for a self-hosted v3 Core/Enterprise instance).
"""
from __future__ import annotations

import logging

import pandas as pd
from influxdb_client_3 import InfluxDBClient3

from shared.config import InfluxConfig

logger = logging.getLogger(__name__)

_client: InfluxDBClient3 | None = None


def _get_client(cfg: InfluxConfig) -> InfluxDBClient3:
    global _client
    if _client is None:
        _client = InfluxDBClient3(host=cfg.url, token=cfg.token, database=cfg.bucket)
    return _client


def _sanitize_tag(value: str) -> str:
    """Tag values/keys/measurement names here are used for grouping and
    filtering, not exact display - so rather than fully implementing line
    protocol's escape rules (which get genuinely tricky for things like
    Windows volume GUID paths - \\\\?\\Volume{guid}\\ - with embedded
    backslashes, braces, and question marks), just replace anything
    special with '_'. Simpler and safer than chasing escaping edge cases."""
    s = str(value)
    for ch in ("\\", ",", " ", "=", '"', "{", "}", "?"):
        s = s.replace(ch, "_")
    return s


def _format_field_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return f"{value}i"
    return repr(float(value))


def _to_line_protocol(measurement: str, tags: dict, fields: dict) -> str | None:
    tag_str = "".join(f",{_sanitize_tag(k)}={_sanitize_tag(v)}" for k, v in tags.items() if v is not None)
    field_items = [(k, v) for k, v in fields.items() if v is not None]
    if not field_items:
        return None  # nothing real to write - caller skips rather than sending an empty point
    field_str = ",".join(f"{_sanitize_tag(k)}={_format_field_value(v)}" for k, v in field_items)
    return f"{_sanitize_tag(measurement)}{tag_str} {field_str}"


def write_metrics(cfg: InfluxConfig, measurement: str, tags: dict, fields: dict) -> None:
    """Writes one point. Never raises - a metrics-write failure should not
    take down the collection loop."""
    line = _to_line_protocol(measurement, tags, fields)
    if line is None:
        return  # all field values were None this cycle - nothing to write, not an error
    try:
        client = _get_client(cfg)
        client.write(record=line)
    except Exception as exc:  # noqa: BLE001
        logger.warning("InfluxDB write failed for measurement '%s' (line=%r): %s", measurement, line, exc)


def query_series(cfg: InfluxConfig, sql_query: str, group_by_tag: str | None = None) -> dict[str, list[dict]]:
    """Runs a SQL query (DataFusion dialect) and returns {group_key: [{time, value}, ...]}.
    Expects the query to select a `time` column and a `value`-bearing column
    named exactly 'value' (aliased in the query), plus group_by_tag's column
    if grouping is used. See trend_engine.py for example queries."""
    try:
        client = _get_client(cfg)
        table = client.query(query=sql_query, language="sql")
        df = table.to_pandas()

        grouped: dict[str, list[dict]] = {}
        for _, row in df.iterrows():
            key = str(row[group_by_tag]) if group_by_tag and group_by_tag in df.columns else ""
            ts = row["time"]
            ts = ts.to_pydatetime() if hasattr(ts, "to_pydatetime") else ts
            grouped.setdefault(key, []).append({"time": ts, "value": row["value"]})

        for series in grouped.values():
            series.sort(key=lambda r: r["time"])
        return grouped
    except Exception as exc:  # noqa: BLE001
        logger.warning("InfluxDB query failed: %s", exc)
        return {}
