"""
Builds a concrete, copy-pasteable T-SQL fix for a set of finding types
where we have complete, structured data and there's a genuinely standard
action to take - never LLM-generated (see the fix_sql column comment in
shared/models.py for why). Returns None for anything else; the UI simply
shows no fix block in that case rather than fabricating one.

Not every case here is "zero ambiguity" the way the original handful
(fragmentation, stale stats, missing index, sp_configure settings) were -
tempdb_file_count and log_vlf_high involve a well-established, documented
remediation pattern that still has real judgment calls in it (sizing,
timing, whether a log backup is needed first). Those are called out with
inline SQL comments rather than left out entirely - per an explicit product
decision to be as helpful as possible while making the caveats visible IN
the script itself, not just in prose above it. The UI's existing "review
before running in production" note (shared by every fix block) still
applies to all of these equally.

One simplification worth knowing: schema is assumed to be 'dbo' throughout
for the DMV-sourced fixes (our current DMV queries don't capture schema
name) - overwhelmingly the common case, but worth a glance before running
on a non-dbo object. The plan-XML-sourced missing-index fix below is the
exception - it reads the real schema straight out of the execution plan.
"""
from __future__ import annotations

import re
from xml.etree import ElementTree as ET


def build_fix_sql(finding_key: str, raw_data: dict | None, **kwargs) -> str | None:
    raw_data = raw_data or {}

    if finding_key == "index_fragmentation":
        db = kwargs.get("database_name")
        table = kwargs.get("table_name")
        index = kwargs.get("index_name")
        pct = kwargs.get("fragmentation_pct", 0)
        if not (db and table and index):
            return None
        action = "REORGANIZE" if pct < 30 else "REBUILD"
        return f"USE [{db}];\nGO\nALTER INDEX [{index}] ON [dbo].[{table}] {action};"

    if finding_key == "stale_statistics":
        db = kwargs.get("database_name")
        table = kwargs.get("table_name")
        if not (db and table):
            return None
        return f"USE [{db}];\nGO\nUPDATE STATISTICS [dbo].[{table}];"

    if finding_key == "maxdop_not_configured":
        cpu_count = kwargs.get("cpu_count")
        if not cpu_count:
            return None
        # Starting-point heuristic, not gospel: half the cores (capped at 8)
        # leaves room for multiple concurrent parallel queries rather than
        # letting one query claim every core - the narrative text already
        # notes this should be tuned further from here, not treated as final.
        recommended = max(1, min(cpu_count // 2, 8))
        return f"EXEC sp_configure 'max degree of parallelism', {recommended};\nRECONFIGURE;"

    if finding_key == "cost_threshold_default":
        return "EXEC sp_configure 'cost threshold for parallelism', 50;\nRECONFIGURE;"

    if finding_key == "max_server_memory_unbounded":
        physical_mb = kwargs.get("physical_memory_mb")
        if not physical_mb:
            return None
        reserve = 4096 if physical_mb <= 32768 else 8192
        recommended = int(physical_mb - reserve)
        if recommended <= 0:
            return None
        return f"EXEC sp_configure 'max server memory (MB)', {recommended};\nRECONFIGURE;"

    if finding_key == "missing_index":
        db = kwargs.get("database_name")
        table = kwargs.get("table_name")
        equality = raw_data.get("equality_columns")
        inequality = raw_data.get("inequality_columns")
        included = raw_data.get("included_columns")
        if not (db and table and (equality or inequality)):
            return None
        key_columns = ", ".join(p for p in (equality, inequality) if p)
        include_clause = f" INCLUDE ({included})" if included else ""
        return (
            f"USE [{db}];\nGO\n"
            f"CREATE INDEX [IX_{table}_Suggested] ON [dbo].[{table}] ({key_columns}){include_clause};"
        )

    if finding_key == "tempdb_file_count":
        file_count = kwargs.get("file_count")
        recommended = kwargs.get("recommended")
        sample_path = kwargs.get("sample_physical_name") or raw_data.get("sample_physical_name")
        if not (file_count and recommended and sample_path and recommended > file_count):
            return None
        to_add = recommended - file_count
        separator = "\\" if "\\" in sample_path else "/"
        folder = sample_path.rsplit(separator, 1)[0]
        lines = [
            "-- Adds tempdb data files to match the recommended count (roughly one per",
            "-- CPU core, capped at 8) - multiple equally-sized files reduce allocation",
            "-- page contention under concurrent load. Verify the file names/path below",
            "-- don't collide with existing tempdb files first (tempdb.sys.database_files),",
            "-- and match SIZE/FILEGROWTH to your existing files rather than the 512MB",
            "-- placeholder here if they're sized differently.",
            "USE [master];",
            "GO",
        ]
        for i in range(file_count + 1, file_count + 1 + to_add):
            lines.append(
                f"ALTER DATABASE tempdb ADD FILE (NAME = N'tempdev{i}', "
                f"FILENAME = N'{folder}{separator}tempdb_mssql_{i}.ndf', SIZE = 512MB, FILEGROWTH = 512MB);"
            )
        lines.append("GO")
        return "\n".join(lines)

    if finding_key == "log_vlf_high":
        db = kwargs.get("database_name")
        logical_name = raw_data.get("log_logical_name")
        current_size_mb = raw_data.get("log_size_mb")
        if not (db and logical_name and current_size_mb):
            return None
        target_size_mb = max(int(current_size_mb), 1024)
        return (
            f"-- High VLF (virtual log file) count on [{db}] - the standard fix is to shrink\n"
            f"-- the log to reclaim the excess VLFs, then grow it back in ONE step (many small\n"
            f"-- auto-growth increments are what caused this in the first place). Run during a\n"
            f"-- low-activity window - this briefly affects logging on this database.\n"
            f"USE [{db}];\nGO\n"
            f"-- If this database's recovery model is FULL or BULK_LOGGED, the log likely can't\n"
            f"-- be shrunk until it's backed up first - uncomment and fill in a real path:\n"
            f"-- BACKUP LOG [{db}] TO DISK = N'<path>\\{db}_log.trn';\n"
            f"DBCC SHRINKFILE(N'{logical_name}', 1);\n"
            f"ALTER DATABASE [{db}] MODIFY FILE (NAME = N'{logical_name}', SIZE = {target_size_mb}MB);"
        )

    if finding_key == "orphaned_db_user":
        db = kwargs.get("database_name")
        user = kwargs.get("user_name")
        has_matching_login = raw_data.get("has_matching_login")
        # Only safe when a server login with the EXACT SAME NAME already
        # exists - that's the specific, common case (login dropped and
        # recreated, or a restore/migration from another server) where
        # remapping is unambiguous. If no same-named login exists, deciding
        # whether to create one or drop the user instead is a real judgment
        # call - no fix_sql for that case.
        if not (db and user and has_matching_login):
            return None
        return (
            f"-- '{user}' is a database user whose SID no longer matches any server login, but a\n"
            f"-- login named '{user}' currently exists - remapping does not change this user's\n"
            f"-- permissions, only which login it points to.\n"
            f"USE [{db}];\nGO\n"
            f"ALTER USER [{user}] WITH LOGIN = [{user}];"
        )

    if finding_key == "duplicate_index_debt":
        db = kwargs.get("database_name")
        resolved_groups = raw_data.get("resolved_groups")
        if not (db and resolved_groups):
            return None
        lines = [
            "-- Each pair below has IDENTICAL key columns on the same table - functionally",
            "-- redundant, every write pays for both with no extra read benefit from the second.",
            "-- DISABLE (not DROP) first since it's reversible - confirm no plan regressions over",
            "-- a real workload cycle, then DROP INDEX once you're confident.",
            f"USE [{db}];",
            "GO",
        ]
        for g in resolved_groups:
            lines.append(
                f"ALTER INDEX [{g['disable_index']}] ON [dbo].[{g['table_name']}] DISABLE; "
                f"-- duplicate of [{g['keep_index']}] - {g['disable_reads']:.0f} reads vs "
                f"{g['keep_reads']:.0f} reads"
            )
        return "\n".join(lines)

    if finding_key == "untrusted_constraint_debt":
        db = kwargs.get("database_name")
        constraints = raw_data.get("constraints")
        if not (db and constraints):
            return None
        lines = [
            "-- Re-validates each constraint below so SQL Server can trust it again for plan",
            "-- simplification. This runs a full scan of the table to check EVERY existing row -",
            "-- if any row actually violates the constraint, this will FAIL LOUDLY (that's useful:",
            "-- it means there's real bad data to deal with first, not just a formality to clear).",
            "-- Time this for a low-activity window on larger tables.",
            f"USE [{db}];",
            "GO",
        ]
        for c in constraints:
            # Same ALTER TABLE ... WITH CHECK CHECK CONSTRAINT syntax re-validates
            # both FK and CHECK constraints - "CHECK CONSTRAINT" here is the fixed
            # T-SQL keyword, not related to the constraint_type value.
            lines.append(
                f"ALTER TABLE [dbo].[{c['table_name']}] WITH CHECK CHECK CONSTRAINT [{c['constraint_name']}];"
            )
        return "\n".join(lines)

    if finding_key == "unindexed_foreign_key_debt":
        db = kwargs.get("database_name")
        foreign_keys = raw_data.get("foreign_keys")
        if not (db and foreign_keys):
            return None
        lines = [
            "-- Adds a supporting index on each foreign key's referencing (child-side) columns -",
            "-- without one, SQL Server scans the whole child table on every parent-side update/",
            "-- delete to check for dependents. Standard, low-risk addition, though it's still",
            "-- worth checking how many indexes these tables already carry if they're write-heavy.",
            f"USE [{db}];",
            "GO",
        ]
        for fk in foreign_keys:
            table = fk["table_name"]
            cols = fk["columns"]
            col_list = ", ".join(f"[{c}]" for c in cols)
            index_name = f"IX_{table}_{'_'.join(cols)}"
            lines.append(
                f"CREATE INDEX [{index_name}] ON [dbo].[{table}] ({col_list}); "
                f"-- supports FK [{fk['fk_name']}]"
            )
        return "\n".join(lines)

    return None


def _local_tag(tag: str) -> str:
    """Strips the showplan XML namespace SQL Server always adds to every
    element (e.g. '{http://schemas.microsoft.com/sqlserver/2004/07/showplan}
    Column' -> 'Column'), so matching below doesn't need that namespace URI
    spelled out everywhere."""
    return tag.rsplit("}", 1)[-1]


def build_missing_index_fix_from_plan(plan_xml: str | None) -> str | None:
    """Query Analysis's own missing-index detection (engine/analyzers/
    query_patterns.py) only checks whether <MissingIndexes> is PRESENT in
    the plan - this actually parses it into the same kind of ready-to-run
    CREATE INDEX statement build_fix_sql()'s DMV-based "missing_index" case
    produces above, just sourced from THIS query's own cached execution
    plan instead of a separate DMV round-trip. Only the first (highest-
    impact - SQL Server orders these by descending impact) missing index
    group is used, as one conservative starting point."""
    if not plan_xml:
        return None
    try:
        root = ET.fromstring(plan_xml)
    except ET.ParseError:
        return None

    for group in root.iter():
        if _local_tag(group.tag) != "MissingIndexGroup":
            continue
        for missing_index in group:
            if _local_tag(missing_index.tag) != "MissingIndex":
                continue
            database = (missing_index.get("Database") or "").strip("[]")
            schema = (missing_index.get("Schema") or "dbo").strip("[]")
            table = (missing_index.get("Table") or "").strip("[]")
            if not (database and table):
                continue

            equality, inequality, include = [], [], []
            for col_group in missing_index:
                if _local_tag(col_group.tag) != "ColumnGroup":
                    continue
                usage = col_group.get("Usage")
                names = [
                    (c.get("Name") or "").strip("[]")
                    for c in col_group
                    if _local_tag(c.tag) == "Column" and c.get("Name")
                ]
                if usage == "EQUALITY":
                    equality += names
                elif usage == "INEQUALITY":
                    inequality += names
                elif usage == "INCLUDE":
                    include += names

            if not (equality or inequality):
                continue
            key_columns = ", ".join(f"[{c}]" for c in equality + inequality)
            include_clause = f" INCLUDE ({', '.join(f'[{c}]' for c in include)})" if include else ""
            return (
                f"-- Derived from this query's cached execution plan - confirm an equivalent\n"
                f"-- index doesn't already exist before running (the plan reflects whatever\n"
                f"-- indexes existed when it was compiled, which may be stale).\n"
                f"USE [{database}];\nGO\n"
                f"CREATE INDEX [IX_{table}_Suggested] ON [{schema}].[{table}] ({key_columns}){include_clause};"
            )
    return None


_NOLOCK_PATTERN = re.compile(r"\s*WITH\s*\(\s*NOLOCK\s*\)|\bREADUNCOMMITTED\b", re.IGNORECASE)


def build_nolock_removal_fix(sql_text: str | None) -> str | None:
    """Mechanical, zero-ambiguity text rewrite: strips the NOLOCK hint /
    READUNCOMMITTED isolation level from the query text. Unlike every other
    fix in this file, running this doesn't change the DATABASE - it
    produces the corrected query TEXT to verify and then redeploy into
    whatever application, report, or job generated the original query.
    Still presented through the same fix-block UI (copy button, review
    note) since that's the fastest way to get a corrected query in front of
    whoever owns that code."""
    if not sql_text:
        return None
    fixed = _NOLOCK_PATTERN.sub("", sql_text)
    if fixed.strip() == sql_text.strip():
        return None  # matched by query_patterns.py's broader detection regex, but nothing literal to strip here
    return (
        "-- Suggested rewrite: NOLOCK / READUNCOMMITTED removed.\n"
        "-- This changes read consistency (no more dirty/duplicate/missing reads) - if\n"
        "-- the original hint was there to reduce blocking, consider turning on\n"
        "-- READ_COMMITTED_SNAPSHOT at the database level instead. This is query TEXT to\n"
        "-- verify and redeploy into the application/report/job it came from - running it\n"
        "-- here only lets you compare behavior, it does not change anything in the\n"
        "-- database by itself.\n"
        f"{fixed.strip()}"
    )
