"""
Plain telemetry for non-SQL-Server databases: one probe per kind (engine/telemetry/probes/),
described in kinds.py (form fields, metrics with their meaning and thresholds), run by runner.py.

A probe is a function collect(conn) -> Probe result:
    conn    {"host", "port", "username", "password", "options"}
    returns {"version": str, "metrics": {key: number|str}, "issues": [Issue], "info": {...}}
and raises on "cannot reach / cannot sign in". Issue = {"key", "severity", "title_en", "title_ar",
"detail_en", "detail_ar", "rec_en", "rec_ar"} for conditions a plain threshold cannot express
(a red collection, a replica that stopped). Thresholds on numbers live in kinds.py.
"""
