"""
Deterministic (regex / substring) anti-pattern detection over the SQL TEXT
of an observed statement, plus - via plan_analysis.py - structured detection
over its cached execution PLAN. Deliberately NOT a full T-SQL parser (see
README): these checks catch common, high-value, LOW-FALSE-POSITIVE cases,
biased toward precision over recall per an explicit product requirement
("I need this knob to be very accurate, tight, highly precise, pin
pointing"). A pattern that would need real
parsing to apply safely (e.g. flagging every UPDATE-FROM-JOIN without a
WHERE, or every DISTINCT next to a JOIN) is deliberately left OUT rather
than approximated into a noisy heuristic.

Scope reminder: this only ever runs against SQL that
was ACTUALLY CAPTURED running (QuerySample rows, sourced from
sys.dm_exec_query_stats - see engine/collectors/query_stats.py). It never
crawls sys.procedures/sys.views/sys.objects looking for code that might run
- that would be a fundamentally different (and much noisier) feature. If a
stored procedure, view, function, or ad-hoc statement never executes, it
never reaches this file at all - by design.
"""
from __future__ import annotations

import re

from . import plan_analysis

_PATTERNS = {
    "select_star": re.compile(r"SELECT\s+\*\s+FROM", re.IGNORECASE),
    "nolock_hint": re.compile(r"WITH\s*\(\s*NOLOCK\s*\)|READUNCOMMITTED", re.IGNORECASE),
    "cursor_rbar": re.compile(r"DECLARE\s+\w+\s+CURSOR", re.IGNORECASE),
    "scalar_udf_in_predicate": re.compile(r"WHERE[^;]*\bdbo\.\w+\s*\(", re.IGNORECASE),
    "non_sargable_predicate": re.compile(
        r"WHERE[^;]*\b(CONVERT|CAST|SUBSTRING|ISNULL|COALESCE|LTRIM|RTRIM|UPPER|LOWER)\s*\(\s*\w+\s*[,)]",
        re.IGNORECASE,
    ),
    # A leading '%' in a LIKE pattern can never use a standard b-tree index
    # seek (the engine has to scan every row and test the pattern) - unlike
    # non_sargable_predicate above, this needs no extra parsing to be
    # confident about: a literal LIKE 'N%...' is unambiguous in the captured
    # SQL text itself.
    "leading_wildcard_like": re.compile(r"LIKE\s+N?'%", re.IGNORECASE),
    # INSERT INTO table VALUES (...) with no explicit column list - exactly
    # the SELECT * problem in reverse: silently inserts into the wrong
    # column, or breaks outright, the moment the table's shape changes.
    "insert_without_column_list": re.compile(r"INSERT\s+INTO\s+[^\s(]+\s+VALUES\s*\(", re.IGNORECASE),
}

# These need the ShowPlan XML, not just the SQL text - the "schema-aware"
# half of the analysis, where the optimizer itself tells us when a query's
# predicates don't line up well with the schema/indexes. See
# plan_analysis.py for real ElementTree parsing (replacing the old
# substring-search version of this file).
_SCAN_ROW_THRESHOLD_DEFAULT = 50_000
_LOOKUP_ROW_THRESHOLD_DEFAULT = 10_000

# UPDATE ... SET ... with nothing after it (no WHERE, no FROM/JOIN scoping
# the rows via a join condition) - a genuine, unambiguous "this touches
# EVERY row in the table" pattern, not a heuristic. Deliberately does NOT
# flag UPDATE ... FROM ... JOIN ... (even without WHERE) - that form IS
# scoped by the join, and deciding whether that join is "selective enough"
# needs real parsing/schema knowledge this file doesn't have; better to
# under-flag than produce a noisy false positive on valid code, per the
# accuracy requirement above.
_UPDATE_STMT_RE = re.compile(r"\bUPDATE\s+[^\s;()]+\s+SET\b(?P<tail>.*?)(;|$)", re.IGNORECASE | re.DOTALL)
_DELETE_STMT_RE = re.compile(r"\bDELETE\s+FROM\s+[^\s;()]+(?P<tail>.*?)(;|$)", re.IGNORECASE | re.DOTALL)
_HAS_FILTER_OR_JOIN_RE = re.compile(r"\b(WHERE|FROM|JOIN)\b", re.IGNORECASE)


def _is_full_table_update(sql_text: str) -> bool:
    m = _UPDATE_STMT_RE.search(sql_text)
    if not m:
        return False
    return not _HAS_FILTER_OR_JOIN_RE.search(m.group("tail"))


def _is_full_table_delete(sql_text: str) -> bool:
    m = _DELETE_STMT_RE.search(sql_text)
    if not m:
        return False
    return not _HAS_FILTER_OR_JOIN_RE.search(m.group("tail"))


def detect(
    sql_text: str,
    plan_xml: str | None,
    *,
    scan_row_threshold: int = _SCAN_ROW_THRESHOLD_DEFAULT,
    lookup_row_threshold: int = _LOOKUP_ROW_THRESHOLD_DEFAULT,
) -> list[dict]:
    """Returns a list of {"key", "detail_en", "detail_ar", "node_id"} dicts -
    detail_en/ar are "" and node_id is None for plain text-pattern matches
    (there's no single plan operator to point at), populated for anything
    plan_analysis.py found."""
    text = sql_text or ""
    matched = [
        {"key": key, "detail_en": "", "detail_ar": "", "node_id": None}
        for key, pattern in _PATTERNS.items()
        if pattern.search(text)
    ]
    if _is_full_table_update(text):
        matched.append({"key": "full_table_update_no_where", "detail_en": "", "detail_ar": "", "node_id": None})
    if _is_full_table_delete(text):
        matched.append({"key": "full_table_delete_no_where", "detail_en": "", "detail_ar": "", "node_id": None})

    matched.extend(plan_analysis.parse(plan_xml, scan_row_threshold=scan_row_threshold, lookup_row_threshold=lookup_row_threshold))
    return matched
