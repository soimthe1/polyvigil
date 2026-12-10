"""PostgreSQL DBA checks, benchmarked against what SQL Server gets: security (superusers, trust lines, md5,
TLS), resilience (standby, archiving / point-in-time recovery, replication slots), configuration (version
support, autovacuum, pg_stat_statements, checkpoints, pooling), maintenance (transaction ID wraparound,
dead rows, stale statistics, autovacuum switched off per table), schema and index health (missing primary
keys, duplicate / unused / invalid indexes, foreign keys without an index, sequences near their limit)
and query analysis from pg_stat_statements with CREATE INDEX suggestions.

Every finding carries ready-to-run SQL with its caveats as SQL comments. Pure functions take rows the
probe (postgres.py) already read, so they are testable without a server."""
from __future__ import annotations

import datetime as dt
import re

from engine.telemetry.probes import issue
from engine.telemetry.probes.mongodb_dba import query_issue  # noqa: F401 - same row shape, re-exported for the probe

TAG = "/* polyvigil-monitor */"   # leads every statement the monitor runs; those rows are left out of Query analysis
SETTINGS = ("max_connections", "superuser_reserved_connections", "ssl", "password_encryption", "archive_mode",
            "archive_command", "archive_library", "autovacuum", "shared_preload_libraries", "work_mem", "max_wal_size", "idle_in_transaction_session_timeout")
# End of community support (PostgreSQL versioning policy). ponytail: static table, add a line per new major.
EOL = {11: "2023-11-09", 12: "2024-11-14", 13: "2025-11-13", 14: "2026-11-12", 15: "2027-11-11", 16: "2028-11-09",
       17: "2029-11-08"}
XID_WARN, XID_CRIT, XID_LIMIT = 1.0e9, 1.5e9, 2 ** 31
DEAD_MIN, DEAD_RATIO = 10_000, 0.2
STALE_MIN = 10_000
UNUSED_MIN_DAYS = 7               # usage counters restart; judge only after a week of statistics
SLOT_CRIT_BYTES = 1024 ** 3
SEQ_WARN, SEQ_CRIT = 75, 90
SCAN_ROWS, SCAN_AVG_ROWS, SCAN_TABLE_ROWS = 1_000_000, 10_000, 10_000   # "read mostly by whole-table scans"
SLOW_MS, DISK_BLOCKS_PER_CALL, CHATTY_CALLS, BIG_OFFSET = 1000, 1000, 1000, 10_000
BLOCK = 8192                      # ponytail: default block size; a server built with another block_size reports bytes off by that factor
_RESERVED = {"user", "order", "group", "table", "select", "where", "from", "limit", "offset", "check", "default",
             "primary", "references", "column", "constraint", "index", "end", "all", "desc", "asc", "to", "and", "or"}


def ident(name: str) -> str:
    """SQL identifier: bare when that is safe, quoted otherwise."""
    if re.fullmatch(r"[a-z_][a-z0-9_]*", name or "") and name not in _RESERVED:
        return name
    return '"' + (name or "").replace('"', '""') + '"'


def qname(schema: str, name: str) -> str:
    return f"{ident(schema)}.{ident(name)}"


def _in_db(db: str) -> str:
    return f'-- in database "{db}":\n'


def _by_db(items: list, line) -> str:
    """Fix lines grouped under a comment naming the database to connect to."""
    out, current = [], None
    for it in items:
        if it["db"] != current:
            current = it["db"]
            out.append(_in_db(current).rstrip())
        out.append(line(it))
    return "\n".join(out)


def _names(items: list, fmt, n: int = 12) -> str:
    return ", ".join(fmt(i) for i in items[:n]) + (f" (+{len(items) - n} more)" if len(items) > n else "")


# ------------------------------------------------------------------ security

def security(settings: dict, roles: list[dict], hba: list[dict] | None, authid: list[dict] | None,
             sessions: dict[str, int]) -> list[dict]:
    """roles = pg_roles; hba = pg_hba_file_rules and authid = pg_authid (None when not readable: superuser only);
    sessions = open connections per user name."""
    out = []
    if settings.get("ssl") == "off":
        out.append(issue("ssl_off", "warning", "Connections are not encrypted", "الاتصالات غير مشفرة",
                         "TLS is off: every query and every row it returns crosses the network in clear text, readable by anyone on the path.",
                         "TLS متوقف: كل استعلام وكل صف يعيده يعبر الشبكة نصًا واضحًا يقرؤه أي أحد على المسار.",
                         "Install a certificate, turn ssl on and make remote pg_hba.conf lines hostssl.",
                         "ثبّت شهادة وفعّل ssl واجعل أسطر pg_hba.conf البعيدة من نوع hostssl.",
                         fix="-- put server.crt and server.key (owner postgres, mode 0600) in the data directory, then:\n"
                             "ALTER SYSTEM SET ssl = on;\nSELECT pg_reload_conf();\n"
                             "-- pg_hba.conf: change remote 'host' lines to 'hostssl', then SELECT pg_reload_conf();",
                         area="security"))
    md5_users = [r["rolname"] for r in authid or [] if r.get("md5")]
    if settings.get("password_encryption") == "md5" or md5_users:
        out.append(issue("password_md5", "warning", "Passwords use md5", "كلمات المرور تستخدم md5",
                         "md5 password hashes can be replayed and cracked quickly; PostgreSQL deprecates them."
                         + (f" Roles still stored as md5: {', '.join(md5_users[:15])}." if md5_users else ""),
                         "بصمات md5 لكلمات المرور يمكن إعادة استخدامها وكسرها بسرعة؛ وPostgreSQL يوقف دعمها."
                         + (f" أدوار ما زالت بـ md5: {'، '.join(md5_users[:15])}." if md5_users else ""),
                         "Switch to scram-sha-256, then have each role set its password again.",
                         "انتقل إلى scram-sha-256 ثم اجعل كل دور يعيد تعيين كلمة مروره.",
                         fix="ALTER SYSTEM SET password_encryption = 'scram-sha-256';\nSELECT pg_reload_conf();\n"
                             "-- each role sets its password again (stored as scram from now on):\n"
                             + "\n".join(f"ALTER ROLE {ident(u)} PASSWORD '<new-password>';" for u in (md5_users or ["<role>"])[:15])
                             + "\n-- then in pg_hba.conf replace 'md5' with 'scram-sha-256' and SELECT pg_reload_conf();",
                         horizon="1_3_months", area="security"))
    trust = [h for h in hba or [] if h.get("auth_method") == "trust"]
    remote = [h for h in trust if str(h.get("type", "")).startswith("host") and h.get("address") not in ("127.0.0.1", "::1", "samehost")]
    if trust:
        lines = _names(trust, lambda h: f"line {h['line_number']} ({h['type']} {','.join(h.get('database') or [])} "
                                        f"{h.get('address') or 'socket'})")
        out.append(issue("hba_trust", "critical" if remote else "info",
                         "Connections without a password are allowed (trust)", "اتصالات بلا كلمة مرور مسموحة (trust)",
                         f"pg_hba.conf {lines}. Anyone who can open such a connection becomes any user, superuser included"
                         + (" - and some lines accept other machines." if remote else " - limited to this machine."),
                         f"pg_hba.conf {lines}. من يفتح اتصالًا كهذا يصبح أي مستخدم بما فيه المستخدم الخارق"
                         + (" - وبعض الأسطر تقبل أجهزة أخرى." if remote else " - على هذا الجهاز فقط."),
                         "Use scram-sha-256 (or peer for local socket administration).",
                         "استخدم scram-sha-256 (أو peer للإدارة المحلية عبر المقبس).",
                         fix="-- pg_hba.conf: on each line listed, replace 'trust' with 'scram-sha-256' (local socket lines may use 'peer'), e.g.\n"
                             "-- host  all  all  <app-subnet>  scram-sha-256\nSELECT pg_reload_conf();\n"
                             "SELECT line_number, type, database, user_name, address, auth_method FROM pg_hba_file_rules;  -- check",
                         area="security"))
    clear = [h for h in hba or [] if h.get("auth_method") == "password"]
    if clear:
        out.append(issue("hba_cleartext", "warning", "Passwords are sent in clear text", "كلمات المرور تُرسل نصًا واضحًا",
                         "pg_hba.conf " + _names(clear, lambda h: f"line {h['line_number']}") + " uses method 'password'.",
                         "pg_hba.conf " + _names(clear, lambda h: f"السطر {h['line_number']}") + " يستخدم الطريقة 'password'.",
                         "Use scram-sha-256.", "استخدم scram-sha-256.",
                         fix="-- pg_hba.conf: replace 'password' with 'scram-sha-256' on those lines, then:\nSELECT pg_reload_conf();",
                         area="security"))
    supers = [r["rolname"] for r in roles if r.get("rolsuper") and r.get("rolcanlogin") and r["rolname"] != "postgres"]
    if supers:
        used = [f"{u} ({sessions[u]} open)" for u in supers if sessions.get(u)]
        out.append(issue("extra_superusers", "warning", f"{len(supers)} login role(s) besides postgres are superusers",
                         f"{len(supers)} دور دخول غير postgres بصلاحية المستخدم الخارق",
                         f"Superusers: {', '.join(supers[:15])}." + (f" Connected now: {', '.join(used)}." if used else "")
                         + " A superuser skips every permission check: one leaked application password exposes the whole server, "
                           "files and operating-system commands included.",
                         f"المستخدمون الخارقون: {'، '.join(supers[:15])}." + (f" متصلون الآن: {'، '.join(used)}." if used else "")
                         + " المستخدم الخارق يتجاوز كل فحص صلاحيات: تسرب كلمة مرور تطبيق واحد يكشف الخادم كله بما فيه الملفات وأوامر النظام.",
                         "Remove SUPERUSER and grant only what the application needs.",
                         "أزل SUPERUSER وامنح فقط ما يحتاجه التطبيق.",
                         fix="\n".join(f"ALTER ROLE {ident(u)} NOSUPERUSER;" for u in supers[:15])
                             + "\n-- then grant what the application really uses, per database, e.g.:\n"
                               "-- GRANT CONNECT ON DATABASE <db> TO <role>;\n-- GRANT USAGE ON SCHEMA public TO <role>;\n"
                               "-- GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO <role>;\n"
                               "-- GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO <role>;",
                         area="security", value=len(supers)))
    nopass = [r["rolname"] for r in authid or [] if r.get("no_password")]
    if nopass:
        out.append(issue("login_without_password", "info", f"{len(nopass)} login role(s) have no password",
                         f"{len(nopass)} دور دخول بلا كلمة مرور",
                         f"{', '.join(nopass[:15])}. They can sign in only where pg_hba.conf allows trust, peer or certificates - "
                         "check that this is intended.",
                         f"{'، '.join(nopass[:15])}. لا يمكنها الدخول إلا حيث يسمح pg_hba.conf بـ trust أو peer أو الشهادات - تحقق أن هذا مقصود.",
                         "Set a password or remove LOGIN from roles nobody signs in with.",
                         "عيّن كلمة مرور أو أزل LOGIN من الأدوار التي لا يدخل بها أحد.",
                         fix="\n".join(f"ALTER ROLE {ident(u)} NOLOGIN;  -- or: ALTER ROLE {ident(u)} PASSWORD '<new-password>';" for u in nopass[:15]),
                         horizon="1_3_months", area="security"))
    return out


# ------------------------------------------------------------------ resilience

def resilience(settings: dict, standby: bool, replicas: list[dict], slots: list[dict], archiver: dict | None) -> list[dict]:
    out = []
    if not standby and not replicas:
        out.append(issue("no_standby", "warning", "No standby server: one copy, no failover", "لا يوجد خادم احتياطي: نسخة واحدة بلا تجاوز للأعطال",
                         "Nothing replicates from this server. If it or its disk fails, the data is offline until restored from backup.",
                         "لا شيء ينسخ من هذا الخادم. عند تعطله أو تعطل قرصه تتوقف البيانات حتى الاستعادة من نسخة احتياطية.",
                         "Add a streaming-replication standby (ideally in another rack or site).",
                         "أضف خادمًا احتياطيًا بالنسخ المتدفق (يفضل في خزانة أو موقع آخر).",
                         fix="-- on this server:\nCREATE ROLE replicator WITH REPLICATION LOGIN PASSWORD '<strong-password>';\n"
                             "-- pg_hba.conf: hostssl  replication  replicator  <standby-address>/32  scram-sha-256\nSELECT pg_reload_conf();\n"
                             "-- on the standby host, into an empty data directory (shell):\n"
                             "-- pg_basebackup -h <primary-host> -U replicator -D <data-dir> -R -X stream -C -S standby1 -P\n"
                             "-- then start PostgreSQL there; SELECT * FROM pg_stat_replication; here shows it streaming.",
                         area="resilience"))
    for r in replicas:
        if r.get("state") != "streaming":
            name = r.get("application_name") or r.get("addr") or "?"
            out.append(issue(f"replica_not_streaming:{name}", "warning", f"Standby {name} is not streaming", f"الخادم الاحتياطي {name} لا ينسخ بانتظام",
                             f"State: {r.get('state')}. It is catching up or stuck and falls further behind.",
                             f"الحالة: {r.get('state')}. إنه يلحق أو متوقف ويتأخر أكثر.",
                             "Check the standby's log and network.", "افحص سجل الخادم الاحتياطي والشبكة.",
                             fix="SELECT application_name, client_addr, state, sent_lsn, replay_lsn, replay_lag FROM pg_stat_replication;",
                             area="resilience"))
    if not standby:
        if settings.get("archive_mode", "off") == "off":
            out.append(issue("no_wal_archive", "warning", "No WAL archiving: no point-in-time recovery", "لا أرشفة لـ WAL: لا استعادة إلى لحظة محددة",
                             "Only full backups can be restored: everything written since the last one is lost, and a bad "
                             "DELETE cannot be undone to the minute before it.",
                             "لا يمكن استعادة سوى النسخ الكاملة: يضيع كل ما كُتب بعد آخر نسخة، ولا يمكن التراجع عن DELETE خاطئ إلى الدقيقة السابقة له.",
                             "Archive WAL continuously (pgBackRest, Barman, WAL-G, or archive_command to safe storage).",
                             "أرشف WAL باستمرار (pgBackRest أو Barman أو WAL-G أو archive_command إلى تخزين آمن).",
                             fix="ALTER SYSTEM SET archive_mode = on;     -- needs a restart\n"
                                 "ALTER SYSTEM SET archive_command = 'test ! -f <archive-dir>/%f && cp %p <archive-dir>/%f';\n"
                                 "-- (or the command your backup tool documents, e.g. pgbackrest --stanza=<name> archive-push %p)\n"
                                 "-- restart PostgreSQL, then check: SELECT * FROM pg_stat_archiver;",
                             area="resilience"))
        elif not settings.get("archive_command") and not settings.get("archive_library"):
            out.append(issue("archive_command_empty", "warning", "Archiving is on but nothing archives", "الأرشفة مفعّلة لكن لا شيء يؤرشف",
                             "archive_mode is on with an empty archive_command: WAL files pile up in pg_wal and are never saved.",
                             "archive_mode مفعّل وarchive_command فارغ: تتراكم ملفات WAL في pg_wal ولا تُحفظ أبدًا.",
                             "Set the archive command of your backup tool.", "عيّن أمر الأرشفة الخاص بأداة النسخ الاحتياطي.",
                             fix="ALTER SYSTEM SET archive_command = 'test ! -f <archive-dir>/%f && cp %p <archive-dir>/%f';\nSELECT pg_reload_conf();",
                             area="resilience"))
        a = archiver or {}
        failed, ok = a.get("last_failed_time"), a.get("last_archived_time")
        if (a.get("failed_count") or 0) and failed and (not ok or failed > ok):
            out.append(issue("archive_failing", "critical", "WAL archiving is failing", "أرشفة WAL تفشل",
                             f"Last failure {failed:%Y-%m-%d %H:%M} on {a.get('last_failed_wal')}; {a['failed_count']} failures in total. "
                             "Unarchived WAL stays in pg_wal until the disk fills, and point-in-time recovery has a gap.",
                             f"آخر فشل {failed:%Y-%m-%d %H:%M} على {a.get('last_failed_wal')}؛ {a['failed_count']} حالات فشل إجمالًا. "
                             "يبقى WAL غير المؤرشف في pg_wal حتى يمتلئ القرص، وتصبح في الاستعادة إلى لحظة فجوة.",
                             "Read the archive_command error in the server log and fix the target (space, permissions, network).",
                             "اقرأ خطأ archive_command في سجل الخادم وأصلح الوجهة (المساحة والصلاحيات والشبكة).",
                             fix="SHOW archive_command;\nSELECT * FROM pg_stat_archiver;\n-- the exact error is in the PostgreSQL log ('archive command failed')",
                             area="resilience"))
    for s in slots:
        if s.get("active"):
            continue
        retained = s.get("retained") or 0
        lost = s.get("wal_status") == "lost"
        out.append(issue(f"slot_inactive:{s['slot_name']}", "critical" if retained >= SLOT_CRIT_BYTES or lost else "warning",
                         f"Replication slot {s['slot_name']} is not in use", f"خانة النسخ {s['slot_name']} غير مستخدمة",
                         (f"Nobody reads this {s.get('slot_type')} slot, but it keeps {retained / 1024 ** 3:.2f} GiB of WAL on disk and "
                          "keeps growing until the disk fills and the server stops." if not lost else
                          "Its WAL was already removed (wal_status lost): the consumer can never resume from it."),
                         (f"لا أحد يقرأ هذه الخانة من نوع {s.get('slot_type')}، لكنها تحتجز {retained / 1024 ** 3:.2f} GiB من WAL على القرص "
                          "وتكبر حتى يمتلئ القرص ويتوقف الخادم." if not lost else
                          "أُزيل WAL الخاص بها (wal_status lost): لن يستطيع المستهلك الاستئناف منها أبدًا."),
                         "Drop it if its consumer (standby, CDC tool) is gone; that consumer then needs a fresh copy. "
                         "Set max_slot_wal_keep_size as a safety limit.",
                         "احذفها إن كان مستهلكها (خادم احتياطي أو أداة التقاط تغييرات) قد زال؛ ويحتاج حينها نسخة جديدة. "
                         "واضبط max_slot_wal_keep_size كحد أمان.",
                         fix=f"SELECT pg_drop_replication_slot('{s['slot_name']}');  -- only if its consumer will not come back\n"
                             "ALTER SYSTEM SET max_slot_wal_keep_size = '50GB';  -- cap WAL any slot may hold\nSELECT pg_reload_conf();",
                         area="capacity", value=round(retained)))
    return out


# ------------------------------------------------------------------ configuration

def configuration(version_num: int, settings: dict, has_pgss: bool, checkpoints: dict | None,
                  today: dt.date | None = None) -> list[dict]:
    out, today = [], today or dt.date.today()
    major = version_num // 10000
    end = EOL.get(major)
    if end and today > dt.date.fromisoformat(end):
        out.append(issue("eol_version", "warning", f"PostgreSQL {major} is out of support", f"إصدار PostgreSQL {major} خارج الدعم",
                         f"Community fixes for {major} ended on {end}: security and data-corruption bugs found since stay open.",
                         f"انتهت إصلاحات المجتمع لـ {major} في {end}: ثغرات الأمان وأخطاء تلف البيانات المكتشفة بعده تبقى مفتوحة.",
                         "Plan a major upgrade (pg_upgrade --link, or logical replication for near-zero downtime).",
                         "خطط لترقية رئيسية (pg_upgrade --link أو النسخ المنطقي لتوقف شبه معدوم).",
                         fix="-- shell, both versions installed, server stopped; dry run first:\n"
                             "-- pg_upgrade -b <old-bindir> -B <new-bindir> -d <old-datadir> -D <new-datadir> --link --check\n"
                             "-- after the upgrade: vacuumdb --all --analyze-in-stages",
                         horizon="1_3_months", area="configuration"))
    if settings.get("autovacuum") == "off":
        out.append(issue("autovacuum_off", "critical", "Autovacuum is off for the whole server", "التنظيف التلقائي متوقف على مستوى الخادم",
                         "Dead rows are never cleaned, tables and indexes keep growing, statistics go stale and transaction IDs "
                         "head for wraparound, which forces the server to stop accepting writes.",
                         "لا تُنظف الصفوف الميتة، فتكبر الجداول والفهارس وتتقادم الإحصاءات وتقترب معرفات المعاملات من الالتفاف الذي يوقف الكتابة.",
                         "Turn it back on.", "أعد تفعيله.",
                         fix="ALTER SYSTEM SET autovacuum = on;\nSELECT pg_reload_conf();", area="configuration"))
    if not has_pgss:
        loaded = "pg_stat_statements" in (settings.get("shared_preload_libraries") or "")
        libs = ", ".join(x for x in [(settings.get("shared_preload_libraries") or "").strip(), "pg_stat_statements"] if x)
        out.append(issue("pg_stat_statements_missing", "info", "Query statistics are not collected", "إحصاءات الاستعلامات لا تُجمع",
                         "pg_stat_statements is " + ("loaded but the extension is not created" if loaded else "not installed")
                         + ", so Query analysis only sees statements running at the moment of each check.",
                         "pg_stat_statements " + ("محمّل لكن الامتداد غير منشأ" if loaded else "غير مثبت")
                         + "، لذا يرى تحليل الاستعلامات فقط ما يجري لحظة كل فحص.",
                         "Load the module (restart) and create the extension; overhead is a few percent.",
                         "حمّل الوحدة (إعادة تشغيل) وأنشئ الامتداد؛ العبء بضعة بالمئة.",
                         fix=("" if loaded else f"ALTER SYSTEM SET shared_preload_libraries = '{libs}';  -- keeps the libraries already listed\n"
                                                "-- restart PostgreSQL, then in the database the monitor connects to:\n")
                             + "CREATE EXTENSION IF NOT EXISTS pg_stat_statements;\n"
                               "GRANT pg_monitor TO <monitor-role>;  -- lets the monitor read every statement's text",
                         horizon="1_3_months", area="configuration"))
    try:
        max_conn = int(settings.get("max_connections") or 0)
    except ValueError:
        max_conn = 0
    if max_conn > 500:
        out.append(issue("max_connections_high", "info", f"max_connections is {max_conn}", f"max_connections = {max_conn}",
                         "Every connection is a process with its own memory; hundreds of them at once compete for CPU and locks "
                         "and work_mem multiplies by each.",
                         "كل اتصال عملية لها ذاكرتها؛ مئات منها معًا تتنافس على المعالج والأقفال ويتضاعف work_mem بعددها.",
                         "Put a connection pooler (PgBouncer, transaction mode) in front and lower max_connections.",
                         "ضع مجمع اتصالات (PgBouncer بوضع المعاملة) في الأمام وخفّض max_connections.",
                         fix="-- after the applications connect through PgBouncer:\nALTER SYSTEM SET max_connections = 200;  -- needs a restart",
                         horizon="1_3_months", area="configuration", value=max_conn))
    cp = checkpoints or {}
    timed, req = cp.get("timed") or 0, cp.get("req") or 0
    if req >= 10 and req > timed:
        out.append(issue("checkpoints_forced", "info", "Most checkpoints are forced by WAL volume", "معظم نقاط التحقق تفرضها كمية WAL",
                         f"{req:.0f} requested vs {timed:.0f} on schedule: max_wal_size ({settings.get('max_wal_size')} MB) fills before "
                         "checkpoint_timeout, so the server flushes in bursts that slow writes and add full-page images.",
                         f"{req:.0f} مطلوبة مقابل {timed:.0f} مجدولة: يمتلئ max_wal_size ({settings.get('max_wal_size')} MB) قبل "
                         "checkpoint_timeout فيكتب الخادم دفعات تبطئ الكتابة وتضخم WAL.",
                         "Raise max_wal_size so checkpoints come from the timer.", "ارفع max_wal_size لتأتي نقاط التحقق من المؤقت.",
                         fix="ALTER SYSTEM SET max_wal_size = '8GB';  -- needs that much free space in pg_wal at peak\nSELECT pg_reload_conf();",
                         horizon="1_3_months", area="performance"))
    return out


def idle_in_transaction(sessions: list[dict], settings: dict, limit_s: int = 300) -> list[dict]:
    """sessions: idle-in-transaction rows (pid, usename, application_name, age_s, query)."""
    old = [s for s in sessions if (s.get("age_s") or 0) >= limit_s]
    if not old:
        return []
    top = max(old, key=lambda s: s["age_s"])
    return [issue("idle_in_transaction", "critical" if top["age_s"] >= 3600 else "warning",
                  f"{len(old)} session(s) idle inside an open transaction", f"{len(old)} جلسة خاملة داخل معاملة مفتوحة",
                  f"Oldest: pid {top['pid']} ({top.get('usename')}, {top.get('application_name') or 'no app name'}) idle for "
                  f"{top['age_s'] / 60:.0f} min after: {(top.get('query') or '')[:200]}. It holds its locks and stops VACUUM from "
                  "cleaning any row changed since it began.",
                  f"الأقدم: pid {top['pid']} ({top.get('usename')}، {top.get('application_name') or 'بلا اسم تطبيق'}) خامل منذ "
                  f"{top['age_s'] / 60:.0f} دقيقة بعد: {(top.get('query') or '')[:200]}. يحتفظ بأقفاله ويمنع VACUUM من تنظيف أي صف تغير منذ بدايته.",
                  "End them, fix the application path that forgets COMMIT, and set a timeout as a safety net.",
                  "أنهها وأصلح مسار التطبيق الذي ينسى COMMIT وعيّن مهلة كشبكة أمان.",
                  fix="\n".join(f"SELECT pg_terminate_backend({s['pid']});  -- {s.get('usename')}, idle {s['age_s'] / 60:.0f} min" for s in old[:20])
                      + ("\nALTER SYSTEM SET idle_in_transaction_session_timeout = '10min';\nSELECT pg_reload_conf();"
                         if settings.get("idle_in_transaction_session_timeout") in (None, "0") else ""),
                  area="availability", value=round(top["age_s"]))]


# ------------------------------------------------------------------ maintenance: wraparound, vacuum, statistics

def wraparound(dbs: list[dict], tables: list[dict]) -> list[dict]:
    """dbs: [{datname, xid_age}]; tables: per-table xid_age with db/schema/name."""
    worst = max(dbs, key=lambda d: d.get("xid_age") or 0, default=None)
    age = (worst or {}).get("xid_age") or 0
    if age < XID_WARN:
        return []
    old_dbs = [d for d in dbs if (d.get("xid_age") or 0) >= XID_WARN]
    old_tables = sorted([t for t in tables if (t.get("xid_age") or 0) >= XID_WARN / 2], key=lambda t: -t["xid_age"])[:15]
    fix = _by_db(old_tables, lambda t: f"VACUUM (FREEZE, VERBOSE) {qname(t['schema'], t['name'])};") if old_tables else \
        "\n".join(f'-- in database "{d["datname"]}":\nVACUUM (FREEZE, VERBOSE);' for d in old_dbs)
    return [issue("xid_wraparound", "critical" if age >= XID_CRIT else "warning",
                  f"Transaction IDs at {100 * age / XID_LIMIT:.0f}% of wraparound", f"معرفات المعاملات عند {100 * age / XID_LIMIT:.0f}% من الالتفاف",
                  f"Oldest unfrozen transaction in {worst['datname']} is {age / 1e9:.2f} billion transactions old. Near 2.1 billion "
                  "PostgreSQL stops accepting writes to protect the data until a manual VACUUM finishes - a full outage.",
                  f"أقدم معاملة غير مجمدة في {worst['datname']} عمرها {age / 1e9:.2f} مليار معاملة. قرب 2.1 مليار يتوقف PostgreSQL "
                  "عن قبول الكتابة لحماية البيانات حتى ينتهي VACUUM يدوي - توقف كامل.",
                  "Freeze the oldest tables now, then find what blocks autovacuum (long transactions, idle-in-transaction "
                  "sessions, abandoned replication slots or prepared transactions).",
                  "جمّد الجداول الأقدم الآن، ثم ابحث عما يعيق التنظيف التلقائي (معاملات طويلة أو جلسات خاملة داخل معاملة أو خانات نسخ "
                  "مهجورة أو معاملات محضرة).",
                  fix=fix + "\n-- freeze runs online but reads the whole table; check blockers:\n"
                            "SELECT gid, prepared FROM pg_prepared_xacts;\nSELECT slot_name, active, xmin, catalog_xmin FROM pg_replication_slots;",
                  area="availability", value=round(100 * age / XID_LIMIT, 1))]


def table_issues(tables: list[dict]) -> list[dict]:
    """tables: [{db, schema, name, live, dead, mods, reloptions, has_pk, ...}]."""
    out = []
    off = [t for t in tables if re.search(r"autovacuum_enabled=(false|off|no|0)\b", t.get("reloptions") or "", re.I)]
    if off:
        out.append(issue("autovacuum_disabled_tables", "warning", f"Autovacuum switched off on {len(off)} table(s)",
                         f"التنظيف التلقائي متوقف على {len(off)} جدول",
                         _names(off, lambda t: f"{t['db']}.{t['schema']}.{t['name']} ({t.get('dead') or 0:,.0f} dead rows)")
                         + ". Dead rows pile up, the table and its indexes bloat, and its transaction IDs are never frozen.",
                         _names(off, lambda t: f"{t['db']}.{t['schema']}.{t['name']} ({t.get('dead') or 0:,.0f} صف ميت)")
                         + ". تتراكم الصفوف الميتة ويتضخم الجدول وفهارسه ولا تُجمد معرفات معاملاته أبدًا.",
                         "Turn it back on and clean once now; tune per-table thresholds instead of switching it off.",
                         "أعد تفعيله ونظّف مرة الآن؛ واضبط حدود الجدول بدل إيقافه.",
                         fix=_by_db(off, lambda t: f"ALTER TABLE {qname(t['schema'], t['name'])} RESET (autovacuum_enabled);\n"
                                                   f"VACUUM (ANALYZE, VERBOSE) {qname(t['schema'], t['name'])};"),
                         area="configuration", value=len(off)))
    dead = sorted([t for t in tables if (t.get("dead") or 0) >= DEAD_MIN
                   and t["dead"] / max((t.get("live") or 0) + t["dead"], 1) >= DEAD_RATIO], key=lambda t: -t["dead"])
    if dead:
        top = dead[0]
        share = 100 * top["dead"] / max(top["live"] + top["dead"], 1)
        out.append(issue("dead_rows", "critical" if share >= 50 else "warning", f"{len(dead)} table(s) full of dead rows",
                         f"{len(dead)} جدول مليء بالصفوف الميتة",
                         _names(dead, lambda t: f"{t['db']}.{t['schema']}.{t['name']}: {100 * t['dead'] / max(t['live'] + t['dead'], 1):.0f}% dead")
                         + ". Old row versions from updates and deletes are still on disk: scans read them, the cache holds them, the table bloats.",
                         _names(dead, lambda t: f"{t['db']}.{t['schema']}.{t['name']}: {100 * t['dead'] / max(t['live'] + t['dead'], 1):.0f}% ميتة")
                         + ". نسخ الصفوف القديمة من التحديث والحذف ما زالت على القرص: يقرؤها المسح وتشغل الذاكرة ويتضخم الجدول.",
                         "VACUUM them now; if it keeps coming back, make autovacuum run sooner on these tables, and look for long "
                         "transactions that hold it back.",
                         "نفّذ VACUUM الآن؛ وإن تكرر فاجعل التنظيف التلقائي أبكر على هذه الجداول وابحث عن معاملات طويلة تعيقه.",
                         fix=_by_db(dead[:20], lambda t: f"VACUUM (ANALYZE, VERBOSE) {qname(t['schema'], t['name'])};")
                             + "\n-- if it returns: ALTER TABLE <table> SET (autovacuum_vacuum_scale_factor = 0.02);\n"
                               "-- VACUUM does not shrink the file; to give space back use pg_repack (online) or VACUUM FULL (locks the table).",
                         area="performance", value=round(share, 1)))
    stale = sorted([t for t in tables if (t.get("live") or 0) >= STALE_MIN and (t.get("mods") or 0) >= max(0.2 * t["live"], STALE_MIN)],
                   key=lambda t: -t["mods"])
    if stale:
        out.append(issue("stale_statistics", "info", f"Statistics out of date on {len(stale)} table(s)", f"إحصاءات قديمة على {len(stale)} جدول",
                         _names(stale, lambda t: f"{t['db']}.{t['schema']}.{t['name']} ({t['mods']:,.0f} rows changed since ANALYZE)")
                         + ". The planner estimates from old numbers and can pick a bad plan.",
                         _names(stale, lambda t: f"{t['db']}.{t['schema']}.{t['name']} ({t['mods']:,.0f} صف تغير منذ ANALYZE)")
                         + ". يقدّر المخطط من أرقام قديمة وقد يختار خطة سيئة.",
                         "Run ANALYZE.", "نفّذ ANALYZE.",
                         fix=_by_db(stale[:20], lambda t: f"ANALYZE VERBOSE {qname(t['schema'], t['name'])};"),
                         area="performance", value=len(stale)))
    nopk = [t for t in tables if not t.get("has_pk") and (t.get("live") or 0) > 0]
    if nopk:
        out.append(issue("no_primary_key", "info", f"{len(nopk)} table(s) without a primary key", f"{len(nopk)} جدول بلا مفتاح أساسي",
                         _names(nopk, lambda t: f"{t['db']}.{t['schema']}.{t['name']}")
                         + ". Rows cannot be addressed reliably, duplicates creep in, and logical replication refuses their "
                           "UPDATE and DELETE.",
                         _names(nopk, lambda t: f"{t['db']}.{t['schema']}.{t['name']}")
                         + ". لا يمكن تحديد الصفوف بثقة وتتسلل التكرارات، والنسخ المنطقي يرفض تحديثها وحذفها.",
                         "Add a primary key on the natural key, or an identity column.",
                         "أضف مفتاحًا أساسيًا على المفتاح الطبيعي أو عمود هوية.",
                         fix="-- adding a key rewrites or scans the table under lock: quiet window\n"
                             + _by_db(nopk[:20], lambda t: f"ALTER TABLE {qname(t['schema'], t['name'])} ADD PRIMARY KEY (<unique-not-null-column>);"
                                                           f"  -- or: ADD COLUMN row_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY"),
                         horizon="3_6_months", area="configuration", value=len(nopk)))
    return out


# ------------------------------------------------------------------ indexes, foreign keys, sequences

def _covers(index_cols: list[str], cols: list[str]) -> bool:
    """An index serves these columns when they are its leading columns (any order among them)."""
    return len(index_cols) >= len(cols) and set(index_cols[:len(cols)]) == set(cols)


def _ix_name(table: str, cols: list[str]) -> str:
    return re.sub(r"\W", "_", f"ix_{table}_{'_'.join(cols)}")[:63]


def index_issues(indexes: list[dict], fks: list[dict], stats_days: dict[str, float]) -> list[dict]:
    """indexes: [{db, schema, table_name, name, relid, scans, bytes, is_unique, is_primary, valid, constraint_backed,
    indkey, indclass, pred, exprs, columns, definition}]; fks: [{db, schema, table_name, name, relid, parent, columns}];
    stats_days: days of usage statistics per database."""
    out = []
    invalid = [i for i in indexes if not i.get("valid")]
    if invalid:
        out.append(issue("invalid_indexes", "warning", f"{len(invalid)} invalid index(es)", f"{len(invalid)} فهرس غير صالح",
                         _names(invalid, lambda i: f"{i['db']}.{i['schema']}.{i['name']}")
                         + ". Usually a CREATE INDEX CONCURRENTLY that failed: queries never use it, yet every write still updates it.",
                         _names(invalid, lambda i: f"{i['db']}.{i['schema']}.{i['name']}")
                         + ". غالبًا CREATE INDEX CONCURRENTLY فشل: لا تستخدمه الاستعلامات ومع ذلك تحدّثه كل كتابة.",
                         "Rebuild it (or drop it if it is not wanted).", "أعد بناءه (أو احذفه إن لم يكن مطلوبًا).",
                         fix="-- CONCURRENTLY cannot run inside a transaction block\n"
                             + _by_db(invalid, lambda i: f"REINDEX INDEX CONCURRENTLY {qname(i['schema'], i['name'])};"),
                         area="performance", value=len(invalid)))
    groups: dict[tuple, list[dict]] = {}
    for i in indexes:
        if i.get("valid"):
            groups.setdefault((i["db"], i["relid"], i["indkey"], i["indclass"], i["pred"], i["exprs"]), []).append(i)
    dupes = []
    for same in groups.values():
        if len(same) < 2:
            continue
        keep = min(same, key=lambda i: (not i.get("constraint_backed"), not i.get("is_primary"), not i.get("is_unique"),
                                        -(i.get("scans") or 0), i["name"]))
        dupes += [(i, keep) for i in same if i is not keep and not i.get("constraint_backed")]
    if dupes:
        out.append(issue("duplicate_indexes", "warning", f"{len(dupes)} duplicate index(es)", f"{len(dupes)} فهرس مكرر",
                         "Same table, same columns, same condition: "
                         + _names(dupes, lambda p: f"{p[0]['db']}.{p[0]['schema']}.{p[0]['name']} = {p[1]['name']}")
                         + f". They waste {sum(p[0].get('bytes') or 0 for p in dupes) / 1024 ** 2:,.0f} MB and slow every write for nothing.",
                         "الجدول نفسه والأعمدة نفسها والشرط نفسه: "
                         + _names(dupes, lambda p: f"{p[0]['db']}.{p[0]['schema']}.{p[0]['name']} = {p[1]['name']}")
                         + f". تهدر {sum(p[0].get('bytes') or 0 for p in dupes) / 1024 ** 2:,.0f} MB وتبطئ كل كتابة دون فائدة.",
                         "Drop the copies; the remaining index serves the same queries.",
                         "احذف النسخ؛ الفهرس الباقي يخدم الاستعلامات نفسها.",
                         fix="-- DROP INDEX CONCURRENTLY cannot run inside a transaction block\n"
                             + _by_db([dict(p[0], keep=p[1]["name"]) for p in dupes],
                                      lambda i: f"DROP INDEX CONCURRENTLY {qname(i['schema'], i['name'])};  -- same as {i['keep']}"),
                         horizon="3_6_months", area="performance", value=len(dupes)))
    dup_names = {(p[0]["db"], p[0]["name"]) for p in dupes}
    fk_cols = {(f["db"], f["relid"]): [] for f in fks}
    for f in fks:
        fk_cols[(f["db"], f["relid"])].append(f["columns"])
    unused = [i for i in indexes
              if i.get("valid") and not (i.get("scans") or 0) and not i.get("is_unique") and not i.get("is_primary")
              and not i.get("constraint_backed") and (i["db"], i["name"]) not in dup_names
              and stats_days.get(i["db"], 0) >= UNUSED_MIN_DAYS
              and not any(_covers(i["columns"], c) for c in fk_cols.get((i["db"], i["relid"]), []))]
    if unused:
        unused.sort(key=lambda i: -(i.get("bytes") or 0))
        out.append(issue("unused_indexes", "info", f"{len(unused)} index(es) never used", f"{len(unused)} فهرس لم يُستخدم قط",
                         f"No query used these in {UNUSED_MIN_DAYS}+ days of statistics: "
                         + _names(unused, lambda i: f"{i['db']}.{i['schema']}.{i['name']} ({(i.get('bytes') or 0) / 1024 ** 2:,.0f} MB)")
                         + ". Each one slows every insert and update. On a primary with standbys, check the standbys use none of them.",
                         f"لم يستخدمها أي استعلام خلال {UNUSED_MIN_DAYS}+ أيام من الإحصاءات: "
                         + _names(unused, lambda i: f"{i['db']}.{i['schema']}.{i['name']} ({(i.get('bytes') or 0) / 1024 ** 2:,.0f} MB)")
                         + ". كل واحد يبطئ كل إدراج وتحديث. على خادم أساسي له نسخ احتياطية تحقق أنها لا تستخدمها.",
                         "Drop them after a full business cycle (month-end, reports); the CREATE statement is kept in the script to undo.",
                         "احذفها بعد دورة عمل كاملة (نهاية الشهر والتقارير)؛ أمر الإنشاء محفوظ في السكربت للتراجع.",
                         fix="-- DROP INDEX CONCURRENTLY cannot run inside a transaction block\n"
                             + _by_db(unused[:20], lambda i: f"DROP INDEX CONCURRENTLY {qname(i['schema'], i['name'])};  -- undo: {i['definition']};"),
                         horizon="3_6_months", area="performance", value=len(unused)))
    by_table: dict[tuple, list[list[str]]] = {}
    for i in indexes:
        by_table.setdefault((i["db"], i["relid"]), []).append(i["columns"])
    bare = [f for f in fks if not any(_covers(cols, f["columns"]) for cols in by_table.get((f["db"], f["relid"]), []))]
    if bare:
        out.append(issue("fk_without_index", "warning", f"{len(bare)} foreign key(s) without an index", f"{len(bare)} مفتاح أجنبي بلا فهرس",
                         _names(bare, lambda f: f"{f['db']}.{f['schema']}.{f['table_name']}({', '.join(f['columns'])}) -> {f['parent']}")
                         + ". Every delete or key update on the parent scans the whole child table under lock, and joins on the key scan too.",
                         _names(bare, lambda f: f"{f['db']}.{f['schema']}.{f['table_name']}({', '.join(f['columns'])}) -> {f['parent']}")
                         + ". كل حذف أو تحديث مفتاح في الجدول الأب يمسح الجدول الابن كاملًا تحت القفل، والربط على المفتاح يمسح أيضًا.",
                         "Index the referencing columns.", "افهرس الأعمدة المرجعية.",
                         fix="-- CONCURRENTLY does not block writes but cannot run inside a transaction block\n"
                             + _by_db(bare[:20], lambda f: f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {ident(_ix_name(f['table_name'], f['columns']))} "
                                                           f"ON {qname(f['schema'], f['table_name'])} ({', '.join(ident(c) for c in f['columns'])});"),
                         area="performance", value=len(bare)))
    return out


def sequence_issues(seqs: list[dict]) -> list[dict]:
    near = sorted([dict(s, pct=100 * s["last"] / s["max"]) for s in seqs
                   if s.get("last") is not None and s.get("max") and (s.get("increment_by") or 1) > 0
                   and 100 * s["last"] / s["max"] >= SEQ_WARN], key=lambda s: -s["pct"])
    if not near:
        return []
    top = near[0]
    return [issue("sequence_near_max", "critical" if top["pct"] >= SEQ_CRIT else "warning",
                  f"{len(near)} sequence(s) near their maximum", f"{len(near)} تسلسل قرب حده الأقصى",
                  _names(near, lambda s: f"{s['db']}.{s['schema']}.{s['name']} at {s['pct']:.0f}% of {s['max']:,.0f}")
                  + ". When one runs out, every insert into its table fails.",
                  _names(near, lambda s: f"{s['db']}.{s['schema']}.{s['name']} عند {s['pct']:.0f}% من {s['max']:,.0f}")
                  + ". عندما ينفد يفشل كل إدراج في جدوله.",
                  "Move the sequence and its column to bigint before it runs out.",
                  "حوّل التسلسل وعموده إلى bigint قبل أن ينفد.",
                  fix=_by_db(near[:20], lambda s: f"ALTER SEQUENCE {qname(s['schema'], s['name'])} AS bigint MAXVALUE 9223372036854775807;")
                      + "\n-- and the column that uses it (rewrites the table under lock; quiet window):\n"
                        "-- ALTER TABLE <table> ALTER COLUMN <column> TYPE bigint;",
                  horizon="1_3_months", area="capacity", value=round(top["pct"], 1))]


# ------------------------------------------------------------------ queries

_ADVICE = {
    "seq_scan": ("warning", "Reads the whole table", "يقرأ الجدول كاملًا",
                 "The table it filters is read mostly by sequential scans and no index starts with these columns. Create the suggested index.",
                 "الجدول الذي يرشّحه يُقرأ غالبًا بالمسح الكامل ولا يبدأ أي فهرس بهذه الأعمدة. أنشئ الفهرس المقترح."),
    "select_star": ("info", "SELECT *", "SELECT *",
                    "Reads and sends every column, and stops index-only scans. Name the columns the code uses.",
                    "يقرأ ويرسل كل الأعمدة ويمنع المسح من الفهرس وحده. سمِّ الأعمدة التي يستخدمها الكود."),
    "leading_wildcard": ("warning", "LIKE starting with %", "LIKE يبدأ بـ %",
                         "A pattern that starts with % cannot use a b-tree index and checks every row. Use a pg_trgm GIN index or full-text search.",
                         "النمط الذي يبدأ بـ % لا يستخدم فهرس b-tree ويفحص كل صف. استخدم فهرس GIN مع pg_trgm أو البحث النصي."),
    "like_param": ("info", "Pattern match on a parameter", "مطابقة نمط على معامل",
                   "If callers pass patterns starting with %, no b-tree index helps. A pg_trgm GIN index serves any pattern.",
                   "إن مرر المستدعون أنماطًا تبدأ بـ % فلن يفيد فهرس b-tree. فهرس GIN مع pg_trgm يخدم أي نمط."),
    "function_on_column": ("warning", "Function or cast on a filtered column", "دالة أو تحويل على عمود الشرط",
                           "lower(col) = ... or col::date = ... cannot use a plain index on col. Index the expression, or compare the bare column.",
                           "lower(col) = ... أو col::date = ... لا يستخدم فهرسًا عاديًا على العمود. افهرس التعبير أو قارن العمود مباشرة."),
    "big_offset": ("warning", "Large OFFSET", "OFFSET كبير",
                   "OFFSET reads and throws away every skipped row. Page by key instead: WHERE id > last_seen_id ORDER BY id LIMIT n.",
                   "OFFSET يقرأ كل الصفوف المتخطاة ثم يرميها. رقّم بالمفتاح: WHERE id > last_seen_id ORDER BY id LIMIT n."),
    "offset_paging": ("info", "OFFSET paging", "ترقيم بـ OFFSET",
                      "Deep pages read and throw away every skipped row. Page by key: WHERE id > last_seen_id ORDER BY id LIMIT n.",
                      "الصفحات العميقة تقرأ كل الصفوف المتخطاة ثم ترميها. رقّم بالمفتاح: WHERE id > last_seen_id ORDER BY id LIMIT n."),
    "not_in_subquery": ("warning", "NOT IN (SELECT ...)", "NOT IN (SELECT ...)",
                        "Cannot become an anti-join and returns nothing if the subquery yields a NULL. Use NOT EXISTS.",
                        "لا يتحول إلى ربط عكسي ولا يعيد شيئًا إن أعاد الاستعلام الفرعي NULL. استخدم NOT EXISTS."),
    "temp_spill": ("warning", "Spills to disk", "يكتب إلى القرص",
                   "Sorts or hashes did not fit in work_mem and wrote temporary files. Index the ORDER BY, filter earlier, or raise work_mem for this role.",
                   "لم يتسع الترتيب أو التجزئة في work_mem فكتب ملفات مؤقتة. افهرس ORDER BY أو رشّح أبكر أو ارفع work_mem لهذا الدور."),
    "disk_reads": ("warning", "Reads a lot from disk", "يقرأ كثيرًا من القرص",
                   "Each run reads many pages that were not in memory. Usually a missing index or a working set bigger than shared_buffers.",
                   "كل تنفيذ يقرأ صفحات كثيرة لم تكن في الذاكرة. غالبًا فهرس ناقص أو بيانات نشطة أكبر من shared_buffers."),
    "chatty": ("info", "Many tiny calls", "استدعاءات صغيرة كثيرة",
               "Thousands of one-row lookups: often a loop in the application (N+1). Fetch them in one query (WHERE id = ANY($1) or a join).",
               "آلاف عمليات البحث عن صف واحد: غالبًا حلقة في التطبيق (N+1). اجلبها في استعلام واحد (WHERE id = ANY($1) أو ربط)."),
    "slow": ("warning", "Slow", "بطيء", "Takes over a second on average. Check the plan: EXPLAIN (ANALYZE, BUFFERS) <query>.",
             "يستغرق أكثر من ثانية في المتوسط. افحص الخطة: EXPLAIN (ANALYZE, BUFFERS) <query>."),
}

_CATALOG = re.compile(r"\b(pg_catalog|information_schema|pg_stat_\w+|pg_statio_\w+|pg_settings|pg_database|pg_roles|pg_authid|"
                      r"pg_class|pg_index|pg_namespace|pg_attribute|pg_constraint|pg_extension|pg_replication_slots|pg_hba_file_rules|"
                      r"pg_sequences|pg_proc|pg_type|pg_locks|pg_tables|pg_indexes|pg_views|pg_settings)\b", re.I)
_UTILITY = re.compile(r"^\s*(SET|SHOW|RESET|BEGIN|START|COMMIT|ROLLBACK|END|ABORT|DISCARD|DEALLOCATE|SAVEPOINT|RELEASE|LISTEN|"
                      r"UNLISTEN|NOTIFY|VACUUM|ANALYZE|CHECKPOINT|EXPLAIN|CREATE|ALTER|DROP|GRANT|REVOKE|TRUNCATE|REINDEX)\b", re.I)
_WHERE_FN = re.compile(r"\b(lower|upper|trim|btrim|date|date_trunc|to_char|cast|coalesce|substr|substring|left|right|abs|round)"
                       r"\s*\(\s*(?:\w+\.)?\"?[a-z_]\w*\"?\s*[,)]|(?:\w+\.)?\"?[a-z_]\w*\"?::\w+\s*(=|<|>|IN\b)", re.I)
_OFFSET = re.compile(r"\bOFFSET\s+(\$\d+|\d+)", re.I)
_COND = re.compile(r'(?<![\w.("$])(?:"?\w+"?\.)?"?([a-z_]\w*)"?\s*(<=|>=|=|<|>|\bIN\b|\bBETWEEN\b|\bIS\b)', re.I)
_END_WHERE = re.compile(r"\b(GROUP\s+BY|ORDER\s+BY|LIMIT|OFFSET|RETURNING|FOR\s+UPDATE|FOR\s+SHARE|HAVING|WINDOW)\b", re.I)


def is_app_query(text: str) -> bool:
    t = (text or "").lstrip()
    return bool(t) and not t.startswith(TAG) and not _UTILITY.match(t) and not _CATALOG.search(t)


def _where(text: str) -> str:
    m = re.search(r"\bWHERE\b(.*)", text, re.I | re.S)
    if not m:
        return ""
    end = _END_WHERE.search(m.group(1))
    return m.group(1)[:end.start()] if end else m.group(1)


def advise(text: str, calls: float | None = None, mean_ms: float | None = None, rows: float | None = None,
           blks_read: float | None = None, temp_blks: float | None = None) -> list[dict]:
    keys = []
    where = _where(text)
    if re.search(r"\bSELECT\s+(DISTINCT\s+)?(\w+\.)?\*\s+FROM\b", text, re.I):
        keys.append("select_star")
    if re.search(r"\bI?LIKE\s+(E?'%|'%)", text, re.I):
        keys.append("leading_wildcard")
    elif re.search(r"\bI?LIKE\s+\$\d+", text, re.I):
        keys.append("like_param")
    if where and _WHERE_FN.search(where):
        keys.append("function_on_column")
    off = _OFFSET.search(text)
    if off:
        keys.append("big_offset" if off.group(1).isdigit() and int(off.group(1)) >= BIG_OFFSET else "offset_paging")
    if re.search(r"\bNOT\s+IN\s*\(\s*SELECT\b", text, re.I):
        keys.append("not_in_subquery")
    if temp_blks:
        keys.append("temp_spill")
    if calls and blks_read and blks_read / calls >= DISK_BLOCKS_PER_CALL:
        keys.append("disk_reads")
    if re.match(r"\s*SELECT\b", text, re.I) and calls and calls >= CHATTY_CALLS and mean_ms is not None and mean_ms < 1 and (rows or 0) / calls <= 1:
        keys.append("chatty")
    if (mean_ms or 0) >= SLOW_MS:
        keys.append("slow")
    return [_advice(k) for k in dict.fromkeys(keys)]


def _advice(k: str) -> dict:
    a = _ADVICE[k]
    return {"key": k, "severity": a[0], "title": {"en": a[1], "ar": a[2]}, "fix": {"en": a[3], "ar": a[4]}}


def single_table(text: str) -> tuple[str | None, str | None, list[str], list[str]]:
    """(schema, table, equality columns, range columns) for a statement on one table; (None, None, [], []) otherwise.
    ponytail: regex reading of normalized SQL; joins, subqueries and CTEs are skipped rather than parsed."""
    t = " ".join(text.split())
    if re.search(r"\b(JOIN|UNION|INTERSECT|EXCEPT|WITH)\b", t, re.I) or len(re.findall(r"\bSELECT\b", t, re.I)) > 1:
        return None, None, [], []
    m = re.match(r"\s*UPDATE\s+(?:ONLY\s+)?([\w.\"]+)", t, re.I) or \
        re.search(r"\bFROM\s+(?:ONLY\s+)?([\w.\"]+)(?:\s+(?:AS\s+)?\w+)?\s*(?:WHERE\b|GROUP\b|ORDER\b|LIMIT\b|OFFSET\b|RETURNING\b|FOR\b|$)", t, re.I)
    where = _where(t)
    if not m or not where:  # "FROM a, b" already fails the FROM pattern
        return None, None, [], []
    parts = [p.strip('"') for p in m.group(1).split(".")]
    schema, table = (parts[0], parts[1]) if len(parts) == 2 else (None, parts[-1])
    eq, rng = [], []
    for col, op in _COND.findall(re.sub(r"\bNOT\s+\w+", " ", where, flags=re.I)):
        col = col.lower()
        if col in ("and", "or", "not", "null", "true", "false"):
            continue
        (rng if op.upper() in ("<", ">", "<=", ">=", "BETWEEN") else eq).append(col)
    return schema, table, list(dict.fromkeys(eq)), list(dict.fromkeys(rng))


def query_rows(statements: list[dict], tables: list[dict], indexes: list[dict]) -> tuple[list[dict], dict[str, dict]]:
    """pg_stat_statements rows (db, query, calls, total_ms, mean_ms, max_ms, rows, blks_read, temp_blks) -> Query
    analysis rows (heaviest first) + missing-index suggestions per table, for tables read mostly by whole-table scans."""
    grouped: dict[tuple, dict] = {}
    for s in statements:
        if not is_app_query(s.get("query") or ""):
            continue
        g = grouped.setdefault((s.get("db"), s["query"]), {"db": s.get("db"), "query": s["query"], "calls": 0, "total_ms": 0.0,
                                                           "max_ms": 0.0, "rows": 0, "blks_read": 0, "temp_blks": 0})
        for k in ("calls", "total_ms", "rows", "blks_read", "temp_blks"):
            g[k] += s.get(k) or 0
        g["max_ms"] = max(g["max_ms"], s.get("max_ms") or 0)
    scanned = {}
    for t in tables:
        if (t.get("seq_tup_read") or 0) >= SCAN_ROWS and (t.get("live") or 0) >= SCAN_TABLE_ROWS \
                and t["seq_tup_read"] / max(t.get("seq_scan") or 0, 1) >= SCAN_AVG_ROWS:
            scanned.setdefault((t["db"], t["name"].lower()), []).append(t)
    idx_cols: dict[tuple, list[list[str]]] = {}
    for i in indexes:
        idx_cols.setdefault((i["db"], i["relid"]), []).append(i["columns"])
    rows, suggestions = [], {}
    for g in sorted(grouped.values(), key=lambda g: -g["total_ms"]):
        calls = g["calls"] or 1
        mean = g["total_ms"] / calls
        r = {"text": g["query"][:4000], "db": g["db"], "runs": int(g["calls"]), "failed": 0, "avg_ms": round(mean, 2),
             "max_ms": round(g["max_ms"], 1), "total_ms": round(g["total_ms"], 1), "memory_bytes": None, "at": None,
             "returned": int(g["rows"]), "disk_reads": int(g["blks_read"]), "temp_bytes": int(g["temp_blks"] * BLOCK),
             "advice": advise(g["query"], g["calls"], mean, g["rows"], g["blks_read"], g["temp_blks"]), "sampled": False}
        schema, table, eq, rng = single_table(g["query"])
        cands = scanned.get((g["db"], (table or "").lower()), [])
        t = next((c for c in cands if schema is None or c["schema"] == schema), None) if table else None
        if t:
            cols = set(t.get("columns") or [])
            key = [c for c in eq if c in cols] + [c for c in rng if c in cols][:1]
            if key and not any(ix[:len(key)] == key or ix[:1] == key[:1] for ix in idx_cols.get((t["db"], t["relid"]), [])):
                r["advice"].insert(0, _advice("seq_scan"))
                r["index"] = key
                r["index_cmd"] = f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {ident(_ix_name(t['name'], key))} ON {qname(t['schema'], t['name'])} " \
                                 f"({', '.join(ident(c) for c in key)});"
                picked = suggestions.setdefault(f"{t['db']}.{t['schema']}.{t['name']}", {"table": t, "picks": []})["picks"]
                same = next((p for p in picked if p["key"][:len(key)] == key or key[:len(p["key"])] == p["key"]), None)
                if same:
                    if len(key) > len(same["key"]):
                        same["key"] = key
                    same["shapes"].append(r["text"])
                elif len(picked) < 3:
                    picked.append({"key": key, "shapes": [r["text"]], "runs": r["runs"], "avg_ms": r["avg_ms"]})
        rows.append(r)
    return rows, suggestions


def missing_index_issues(suggestions: dict[str, dict]) -> list[dict]:
    out = []
    for name, s in suggestions.items():
        t, picks = s["table"], s["picks"]
        top = picks[0]
        heavy = (t.get("live") or 0) >= 100_000 or top["avg_ms"] >= 100
        one_line = lambda q: " ".join(q.split())[:240]  # noqa: E731
        lines = "\n".join(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {ident(_ix_name(t['name'], p['key']))} ON {qname(t['schema'], t['name'])} "
                          f"({', '.join(ident(c) for c in p['key'])});  -- serves: {one_line(p['shapes'][0])[:120]}" for p in picks)
        out.append(issue(
            f"missing_index:{name}", "warning" if heavy else "info", f"{len(picks)} missing index(es) on {name}", f"{len(picks)} فهرس ناقص على {name}",
            f"{t['name']} ({t.get('live') or 0:,.0f} rows) was read {t.get('seq_scan') or 0:,.0f} times by whole-table scans "
            f"({t.get('seq_tup_read') or 0:,.0f} rows read). Heaviest statement: {one_line(top['shapes'][0])} - ran {top['runs']:,}x, "
            f"{top['avg_ms']:.0f} ms average.",
            f"قُرئ {t['name']} ({t.get('live') or 0:,.0f} صف) {t.get('seq_scan') or 0:,.0f} مرة بالمسح الكامل "
            f"({t.get('seq_tup_read') or 0:,.0f} صف مقروء). أثقل استعلام: {one_line(top['shapes'][0])} - نُفّذ {top['runs']:,} مرة "
            f"بمتوسط {top['avg_ms']:.0f} ms.",
            "Create these indexes (equality columns first, then one range column). Confirm with EXPLAIN that the plan uses them.",
            "أنشئ هذه الفهارس (أعمدة المساواة أولًا ثم عمود نطاق واحد). تأكد عبر EXPLAIN أن الخطة تستخدمها.",
            fix=_in_db(t["db"]) + "-- CONCURRENTLY does not block writes but cannot run inside a transaction block; quiet window\n"
                + lines + f"\nANALYZE {qname(t['schema'], t['name'])};",
            horizon="query_analysis", area="queries", value=top["avg_ms"]))
    return out


def work_mem_issue(rows: list[dict], settings: dict) -> list[dict]:
    spill = [r for r in rows if any(a["key"] == "temp_spill" for a in r["advice"])]
    if not spill:
        return []
    try:
        mb = int(settings.get("work_mem") or 4096) // 1024
    except ValueError:
        mb = 4
    top = max(spill, key=lambda r: r.get("temp_bytes") or 0)
    return [issue("work_mem_spill", "info", f"{len(spill)} statement(s) sort or hash on disk", f"{len(spill)} استعلام يرتب أو يجزّئ على القرص",
                  f"work_mem is {mb} MB. Largest: {' '.join(top['text'].split())[:200]} wrote {(top.get('temp_bytes') or 0) / 1024 ** 2:,.0f} MB "
                  "of temporary files in total.",
                  f"work_mem = {mb} MB. الأكبر: {' '.join(top['text'].split())[:200]} كتب {(top.get('temp_bytes') or 0) / 1024 ** 2:,.0f} MB "
                  "من الملفات المؤقتة إجمالًا.",
                  "First try an index that gives the ORDER BY; otherwise raise work_mem for the role that runs these.",
                  "جرّب أولًا فهرسًا يعطي ترتيب ORDER BY؛ وإلا فارفع work_mem للدور الذي ينفذها.",
                  fix="-- each sort or hash in each connection may use this much memory: raise per role, not server-wide\n"
                      f"ALTER ROLE <app-role> SET work_mem = '{max(mb * 4, 32)}MB';  -- applies to new sessions\n"
                      "-- log spills to see them: ALTER SYSTEM SET log_temp_files = '10MB'; SELECT pg_reload_conf();",
                  horizon="query_analysis", area="queries", value=len(spill))]


def _blank(text: str) -> str:
    """Values out, structure in: the statement's shape (live samples carry real values)."""
    text = re.sub(r"'(?:[^']|'')*'", "'?'", text or "")
    return re.sub(r"(?<![\w$])\d+(\.\d+)?\b", "?", text)


def live_rows(activity: list[dict]) -> list[dict]:
    """pg_stat_activity statements running >= 1 s -> samples for the runner to merge over 24 h."""
    return [{"text": " ".join(_blank(a["query"]).split())[:4000], "ms": round(a.get("ms") or 0, 1),
             "advice": advise(a["query"], mean_ms=a.get("ms"))}
            for a in activity if is_app_query(a.get("query") or "")]


def inventory(tables: list[dict], keep: int = 60) -> list[dict]:
    out = []
    for t in sorted(tables, key=lambda t: -((t.get("data_bytes") or 0) + (t.get("index_bytes") or 0)))[:keep]:
        scans = (t.get("seq_scan") or 0) + (t.get("idx_scan") or 0)
        out.append({"name": f"{t['db']}.{t['schema']}.{t['name']}", "rows": int(t.get("live") or 0),
                    "dead_pct": round(100 * (t.get("dead") or 0) / max((t.get("live") or 0) + (t.get("dead") or 0), 1), 1),
                    "data_bytes": t.get("data_bytes"), "index_bytes": t.get("index_bytes"),
                    "seq_scan_pct": round(100 * (t.get("seq_scan") or 0) / scans, 1) if scans else None,
                    "vacuum_age_s": round(t["vacuum_age_s"]) if t.get("vacuum_age_s") is not None else None,
                    "has_pk": "yes" if t.get("has_pk") else "no",
                    "_seq_scan": int(t.get("seq_scan") or 0), "_idx_scan": int(t.get("idx_scan") or 0)})
    return out


def _selftest():
    assert ident("orders") == "orders" and ident("Order") == '"Order"' and ident("user") == '"user"'
    assert single_table("SELECT * FROM orders WHERE email = $1") == (None, "orders", ["email"], [])
    assert single_table("SELECT id FROM public.orders o WHERE o.status = $1 AND total > $2 ORDER BY created_at LIMIT $3") == \
        ("public", "orders", ["status"], ["total"])
    assert single_table("SELECT id FROM orders WHERE lower(email) = $1")[2] == []
    assert single_table("SELECT * FROM a JOIN b ON a.id = b.a WHERE a.x = $1")[1] is None
    assert single_table("UPDATE orders SET total = $1 WHERE id = $2")[1:] == ("orders", ["id"], [])
    keys = [a["key"] for a in advise("SELECT * FROM t WHERE lower(name) = $1 AND x LIKE '%a' OFFSET 50000", temp_blks=10)]
    assert keys == ["select_star", "leading_wildcard", "function_on_column", "big_offset", "temp_spill"], keys
    assert [a["key"] for a in advise("SELECT email FROM c WHERE id = $1", 5000, 0.05, 5000)] == ["chatty"]
    assert not is_app_query(TAG + " SELECT 1") and not is_app_query("SELECT * FROM pg_stat_activity") and is_app_query("SELECT 1 FROM t")
    t = {"db": "shop", "schema": "public", "name": "orders", "relid": 1, "live": 200_000, "dead": 70_000, "mods": 0, "seq_scan": 50,
         "seq_tup_read": 10_000_000, "idx_scan": 5, "columns": ["id", "email", "status", "total"], "has_pk": True,
         "reloptions": "autovacuum_enabled=false", "xid_age": 1.2e9}
    ix = [dict(db="shop", schema="public", table_name="orders", relid=1, scans=3, bytes=1e6, is_unique=False, is_primary=False, valid=True,
               constraint_backed=False, indkey="3", indclass="1", pred="", exprs="", columns=["status"], definition="CREATE INDEX ix_status ..."),
          dict(db="shop", schema="public", table_name="orders", relid=1, scans=0, bytes=1e6, is_unique=False, is_primary=False, valid=True,
               constraint_backed=False, indkey="3", indclass="1", pred="", exprs="", columns=["status"], definition="CREATE INDEX ix_dup ..."),
          dict(db="shop", schema="public", table_name="orders", relid=1, scans=0, bytes=1e6, is_unique=False, is_primary=False, valid=True,
               constraint_backed=False, indkey="4", indclass="1", pred="", exprs="", columns=["total"], definition="CREATE INDEX ix_total ...")]
    ix[0]["name"], ix[1]["name"], ix[2]["name"] = "ix_status", "ix_status_dup", "ix_total"
    fk = [{"db": "shop", "schema": "public", "table_name": "orders", "name": "fk", "relid": 1, "parent": "customers", "columns": ["customer_id"]}]
    got = {i["key"]: i for i in index_issues(ix, fk, {"shop": 30})}
    assert set(got) == {"duplicate_indexes", "unused_indexes", "fk_without_index"}, set(got)
    assert "ix_status_dup" in got["duplicate_indexes"]["fix"] and "ix_total" in got["unused_indexes"]["fix"]
    assert "customer_id" in got["fk_without_index"]["fix"]
    assert "unused_indexes" not in {i["key"] for i in index_issues(ix, fk, {"shop": 1})}
    assert {i["key"] for i in table_issues([t])} == {"autovacuum_disabled_tables", "dead_rows"}
    assert wraparound([{"datname": "shop", "xid_age": 1.6e9}], [t])[0]["severity"] == "critical"
    rows, sug = query_rows([{"db": "shop", "query": "SELECT * FROM orders WHERE email = $1", "calls": 15, "total_ms": 1500, "max_ms": 200,
                             "rows": 15}, {"db": "shop", "query": "SELECT id FROM orders WHERE status = $1", "calls": 5, "total_ms": 10}], [t], ix)
    assert rows[0]["index"] == ["email"] and "index" not in rows[1], rows  # status already has an index
    assert missing_index_issues(sug)[0]["fix"].count("CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_orders_email ON public.orders (email);") == 1
    assert configuration(140000, {"autovacuum": "on"}, False, None, dt.date(2026, 12, 8))[0]["key"] == "eol_version"
    assert resilience({"archive_mode": "off"}, False, [], [{"slot_name": "s", "active": False, "retained": 2e9}], None)[2]["severity"] == "critical"
    assert sequence_issues([{"db": "d", "schema": "public", "name": "s", "last": 2.0e9, "max": 2147483647, "increment_by": 1}])[0]["severity"] == "critical"
    print("postgres_dba self-check ok")


if __name__ == "__main__":
    _selftest()
