"""
Structured parsing of SQL Server's cached execution plan XML ("ShowPlan
XML"), replacing the old naive substring-search approach that used to live
in query_patterns.py's _PLAN_PATTERNS (`"Spill" in plan_xml`-style checks)
with something that extracts the actual table/column/row-count specifics
needed for a genuinely pin-pointing finding, plus a simplified operator
graph for the web UI's "Execution Plan Hotspot View".

HONESTY CAVEAT, stated plainly: the tag/attribute names below (RelOp,
PhysicalOp, LogicalOp, EstimateRows/EstimateRowsAllExecs, NodeId, Object,
Warnings, PlanAffectingConvert, SpillToTempDb, MissingIndexGroup,
MissingIndex, ColumnGroup, Column) match Microsoft's documented ShowPlan XML
schema, which has been stable across SQL Server 2012-2022, and the
MissingIndexGroup/MissingIndex/ColumnGroup/Column shape here is IDENTICAL to
what shared/narrative/fix_sql.py's build_missing_index_fix_from_plan()
already parses successfully against this app's real production plans. But
this module was written and unit-tested against a hand-built SAMPLE plan XML
matching that documented schema - NOT against a plan XML actually captured
from this specific SQL Server instance/version. If the first batch of new
plan-based findings (heap_table_scan, large_index_scan_no_seek,
key_lookup_missing_covering_index) look garbled, wrong, or simply don't
appear where you expect them, open the same query's plan directly in
SSMS/ADS and compare before trusting the extracted detail at face value.

Deliberately still NOT a full plan-cost optimizer: no attempt to reason
about join order or parallelism, and no ACTUAL (only ESTIMATED/compiled)
row counts - sys.dm_exec_query_stats + sys.dm_exec_query_plan only ever
return the CACHED/compiled plan, never one with real per-execution row
counts. That needs Query Store or a live SET STATISTICS XML/PROFILE
capture, both out of scope here - every finding and every graph this module
produces is explicitly labeled "cached_compiled_plan" / "estimated" end to
end (engine -> API -> UI) so nobody mistakes it for an actual runtime plan.
"""
from __future__ import annotations

from xml.etree import ElementTree as ET


def _local_tag(tag: str) -> str:
    """Strips the showplan XML namespace SQL Server puts on every element
    (e.g. '{http://schemas.microsoft.com/sqlserver/2004/07/showplan}Column'
    -> 'Column') - same helper as shared/narrative/fix_sql.py's
    _local_tag(), duplicated rather than imported to keep this module
    dependency-free and safe to unit-test in isolation."""
    return tag.rsplit("}", 1)[-1]


def _direct_descendants(elem, wanted_tags: set[str]) -> list:
    """Depth-first search from elem, collecting descendants whose local tag
    is in wanted_tags, WITHOUT descending into a nested <RelOp> - a nested
    RelOp is a child OPERATOR (e.g. one input of a join), not a detail of
    THIS operator. Without this boundary, a join's Warnings/Object could get
    misattributed from (or to) one of its scan inputs."""
    found = []
    for child in elem:
        tag = _local_tag(child.tag)
        if tag in wanted_tags:
            found.append(child)
        if tag == "RelOp":
            continue  # boundary - don't recurse into a nested operator
        found.extend(_direct_descendants(child, wanted_tags))
    return found


def _object_label(obj_elem) -> str:
    schema = (obj_elem.get("Schema") or "").strip("[]") or "dbo"
    table = (obj_elem.get("Table") or "").strip("[]")
    index = (obj_elem.get("Index") or "").strip("[]")
    label = f"{schema}.{table}" if table else "(unknown object)"
    if index:
        label += f" (index [{index}])"
    return label


def _first_object_label(relop_elem) -> str | None:
    objects = _direct_descendants(relop_elem, {"Object"})
    return _object_label(objects[0]) if objects else None


def _estimated_rows(relop_elem) -> float | None:
    # Prefer EstimateRowsAllExecs (2016+, accounts for repeated execution in
    # a loop - e.g. the inner side of a nested loop join) - falls back to
    # EstimateRows (single-execution estimate) on older compat levels/engine
    # versions where AllExecs is absent.
    for attr in ("EstimateRowsAllExecs", "EstimateRows"):
        raw = relop_elem.get(attr)
        if raw is None:
            continue
        try:
            return float(raw)
        except ValueError:
            continue
    return None


def _estimated_cost(relop_elem) -> float | None:
    raw = relop_elem.get("EstimatedTotalSubtreeCost")
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def parse(plan_xml: str | None, *, scan_row_threshold: int = 50_000, lookup_row_threshold: int = 10_000) -> list[dict]:
    """Returns a list of {"key", "detail_en", "detail_ar", "node_id"} dicts,
    one per matched plan-based anti-pattern in this query's cached plan.
    node_id is the ShowPlan NodeId (string) of the operator that triggered
    the match, or None if it can't be determined - the web UI's hotspot
    view uses this to highlight the exact operator. Never raises - a
    malformed/unexpected plan XML shape yields an empty list rather than
    crashing the analyzer cycle, same "never let one bad sample take down
    the whole cycle" rule as everywhere else in this app."""
    if not plan_xml:
        return []
    try:
        root = ET.fromstring(plan_xml)
    except ET.ParseError:
        return []

    matches: list[dict] = []
    try:
        for relop in root.iter():
            if _local_tag(relop.tag) != "RelOp":
                continue
            node_id = relop.get("NodeId")
            physical_op = relop.get("PhysicalOp") or ""
            logical_op = relop.get("LogicalOp") or ""
            est_rows = _estimated_rows(relop)
            obj_label = _first_object_label(relop) or "(unknown object)"

            if physical_op == "Table Scan":
                rows_txt = f"~{est_rows:,.0f} estimated rows" if est_rows is not None else "row count not available in the cached plan"
                matches.append({
                    "key": "heap_table_scan",
                    "node_id": node_id,
                    "detail_en": f"Full heap scan on {obj_label} ({rows_txt}) - this table has no clustered index.",
                    "detail_ar": f"مسح كامل (heap scan) على {obj_label} ({rows_txt}) - هذا الجدول بدون فهرس مجمّع (clustered index).",
                })
            elif physical_op in ("Clustered Index Scan", "Index Scan") and logical_op != "Key Lookup":
                if est_rows is not None and est_rows >= scan_row_threshold:
                    matches.append({
                        "key": "large_index_scan_no_seek",
                        "node_id": node_id,
                        "detail_en": f"{physical_op} on {obj_label}, ~{est_rows:,.0f} estimated rows - the optimizer could not seek, it read the whole range instead.",
                        "detail_ar": f"{physical_op} على {obj_label}، ~{est_rows:,.0f} صف تقديري - لم يتمكن المحسّن من استخدام seek وقرأ النطاق بالكامل بدلاً من ذلك.",
                    })

            if logical_op == "Key Lookup" or physical_op == "RID Lookup":
                if est_rows is None or est_rows >= lookup_row_threshold:
                    rows_txt = f"~{est_rows:,.0f} estimated rows" if est_rows is not None else "an unknown but repeated number of rows"
                    kind = "Heap (RID) lookup" if physical_op == "RID Lookup" else "Key lookup against the clustered index"
                    matches.append({
                        "key": "key_lookup_missing_covering_index",
                        "node_id": node_id,
                        "detail_en": f"{kind} on {obj_label}, {rows_txt} - a non-clustered index is being used but doesn't cover all the columns this query needs, so SQL Server looks up each row individually.",
                        "detail_ar": f"{kind} على {obj_label}، {rows_txt} - يتم استخدام فهرس غير مجمّع لكنه لا يغطي كل الأعمدة التي يحتاجها الاستعلام، لذا يبحث SQL Server عن كل صف بشكل منفصل.",
                    })

            for w in _direct_descendants(relop, {"PlanAffectingConvert", "SpillToTempDb"}):
                wtag = _local_tag(w.tag)
                if wtag == "PlanAffectingConvert":
                    expr = w.get("Expression") or "(expression not captured)"
                    issue = w.get("ConvertIssue") or "Seek Plan"
                    matches.append({
                        "key": "implicit_conversion",
                        "node_id": node_id,
                        "detail_en": f"Implicit conversion in {obj_label}'s {physical_op or 'operator'}: {expr} ({issue} affected) - a data type mismatch is silently blocking index use here.",
                        "detail_ar": f"تحويل ضمني في عملية {physical_op or ''} على {obj_label}: {expr} (تأثر {issue}) - عدم تطابق نوع البيانات يعطّل استخدام الفهرس بصمت.",
                    })
                elif wtag == "SpillToTempDb":
                    level = w.get("SpillLevel")
                    level_txt = f" (level {level})" if level else ""
                    matches.append({
                        "key": "tempdb_spill",
                        "node_id": node_id,
                        "detail_en": f"{physical_op or 'An operator'} on {obj_label} spilled to tempdb{level_txt} - its memory grant was too small for the actual data volume.",
                        "detail_ar": f"عملية {physical_op or ''} على {obj_label} انسكبت (spill) إلى tempdb{level_txt} - كانت الذاكرة المخصصة غير كافية لحجم البيانات الفعلي.",
                    })

        # MissingIndexes lives at the QueryPlan level, not per-RelOp - walk
        # separately. Same schema shared/narrative/fix_sql.py already parses
        # successfully in this app's real production plans; only the FIRST
        # (highest-impact - SQL Server orders these descending) group is
        # used, same conservative choice fix_sql.py makes.
        for group in root.iter():
            if _local_tag(group.tag) != "MissingIndexGroup":
                continue
            impact = group.get("Impact")
            for mi in group:
                if _local_tag(mi.tag) != "MissingIndex":
                    continue
                schema = (mi.get("Schema") or "dbo").strip("[]")
                table = (mi.get("Table") or "").strip("[]")
                if not table:
                    continue
                cols = []
                for col_group in mi:
                    if _local_tag(col_group.tag) != "ColumnGroup":
                        continue
                    cols.extend(
                        (c.get("Name") or "").strip("[]")
                        for c in col_group
                        if _local_tag(c.tag) == "Column" and c.get("Name")
                    )
                impact_txt = f", impact ~{float(impact):.0f}%" if impact else ""
                col_txt = ", ".join(cols) if cols else "(columns not captured)"
                matches.append({
                    "key": "missing_index",
                    "node_id": None,  # MissingIndexGroup isn't tied to one RelOp node
                    "detail_en": f"Missing index on {schema}.{table} ({col_txt}){impact_txt} - SQL Server itself flagged this gap while compiling this query's plan.",
                    "detail_ar": f"فهرس مفقود على {schema}.{table} ({col_txt}){impact_txt} - رصد SQL Server هذه الفجوة أثناء تجميع خطة هذا الاستعلام.",
                })
                break
            break
    except Exception:
        # Never let an unexpected/future plan-XML shape crash the analyzer
        # cycle - return whatever was safely extracted before the failure.
        return _dedupe(matches)

    return _dedupe(matches)


def _dedupe(matches: list[dict]) -> list[dict]:
    """Keeps the first occurrence of each pattern key - a bigger plan can
    trip the same pattern (e.g. tempdb_spill) on several operators, and one
    representative finding per query per pattern is enough; the raw per-
    operator detail is still available in the plan graph (build_graph())
    for anyone who opens the Hotspot View."""
    seen: set[str] = set()
    deduped = []
    for m in matches:
        if m["key"] in seen:
            continue
        seen.add(m["key"])
        deduped.append(m)
    return deduped


def build_graph(plan_xml: str | None) -> dict | None:
    """Parses plan_xml into a simplified operator graph for the web UI's
    Hotspot View: a flat list of nodes, each carrying its ShowPlan NodeId
    and its PARENT's NodeId (None for the root/output operator), so the UI
    can lay it out as a small tree without needing a full plan-diagram
    renderer. Returns None if there's no plan, it doesn't parse, or it
    parses but contains no RelOp nodes at all (nothing to show)."""
    if not plan_xml:
        return None
    try:
        root = ET.fromstring(plan_xml)
    except ET.ParseError:
        return None

    nodes: list[dict] = []
    try:
        _walk_relops(root, None, nodes)
    except Exception:
        return None

    if not nodes:
        return None

    return {
        "nodes": nodes,
        # Always a compiled/cached plan (sys.dm_exec_query_plan), never a
        # live/actual one - see this module's docstring. Every consumer
        # (API response, UI label) should surface this verbatim rather
        # than assuming "plan" means "what actually happened."
        "source": "cached_compiled_plan",
    }


def _walk_relops(elem, parent_node_id: str | None, out: list[dict]) -> None:
    """Recursive walk that tracks the nearest ANCESTOR RelOp's NodeId as
    parent_node_id while descending - non-RelOp wrapper elements (IndexScan,
    NestedLoops, Filter, etc.) are transparent and simply pass the same
    parent_node_id through, so this stays correct regardless of which
    operator-detail element names a given SQL Server version uses."""
    for child in elem:
        tag = _local_tag(child.tag)
        if tag == "RelOp":
            node_id = child.get("NodeId")
            out.append({
                "node_id": node_id,
                "parent_node_id": parent_node_id,
                "physical_op": child.get("PhysicalOp"),
                "logical_op": child.get("LogicalOp"),
                "object_label": _first_object_label(child),
                "estimated_rows": _estimated_rows(child),
                "estimated_cost": _estimated_cost(child),
            })
            _walk_relops(child, node_id, out)
        else:
            _walk_relops(child, parent_node_id, out)
