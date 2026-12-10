import datetime as dt
import decimal


def json_safe(value):
    """Recursively converts datetime/date/Decimal/bytes - whatever pyodbc
    hands back from SQL Server - into JSON-serializable equivalents, so raw
    DMV result rows can be stored directly in a Postgres JSON column without
    hand-picking which fields might be an unusual type."""
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value