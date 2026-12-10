"""MySQL DBA checks, benchmarked against what SQL Server gets: security (accounts without a password,
superusers reachable from anywhere, transport encryption), resilience (binary log, replicas, durability),
configuration (version support, sql_mode, buffer pool, connection ceiling, character set), table and
index health (no primary key, MyISAM, redundant / unused indexes, reclaimable space) and query analysis
from performance_schema statement digests, with the CREATE INDEX to run for full scans.

Every finding carries ready-to-run SQL. Pure functions take data the probe already read, so they are
testable without a server (`python -m engine.telemetry.probes.mysql_dba`)."""
from __future__ import annotations

import datetime as dt
import re

from engine.telemetry.probes import issue

MAX_TABLES = 60                 # inventory rows (biggest first)
SCAN_ROWS = 10_000              # tables this big read whole need an index
EXAMINE_RATIO = 100             # rows read per row returned: index not selective enough
SLOW_MS = 1000
BIG_OFFSET = 1000
RECLAIM_MIN_BYTES = 256 * 1024 ** 2
UNUSED_MIN_DAYS = 7             # index usage counters restart with the server; judge only after a week
# End of support (Oracle lifetime support policy). ponytail: static table, update when Oracle publishes new dates.
EOL = {"5.5": "2018-12-31", "5.6": "2021-02-28", "5.7": "2023-10-31", "8.0": "2026-04-30", "8.4": "2032-04-30"}


def _q(name: str) -> str:
    """schema.table -> `schema`.`table`."""
    return ".".join(f"`{p.replace('`', '``')}`" for p in name.split(".", 1))


def _acct(u: dict) -> str:
    return f"'{u['user']}'@'{u['host']}'"


# ------------------------------------------------------------------ security

def security(users: list[dict] | None, variables: dict) -> list[dict]:
    """users = [{user, host, empty_password, all_privileges, locked}] from mysql.user (None = not readable)."""
    out = []
    live = [u for u in users or [] if not u.get("locked") and not u["user"].startswith("mysql.")]
    empty = [u for u in live if u.get("empty_password")]
    if empty:
        remote = [u for u in empty if u["host"] not in ("localhost", "127.0.0.1", "::1")]
        names = ", ".join(_acct(u) for u in empty[:15])
        out.append(issue(
            "empty_password", "critical" if remote else "warning", f"{len(empty)} account(s) have no password",
            f"{len(empty)} حساب بلا كلمة مرور",
            f"Accounts: {names}. Anyone who knows the user name signs in" + (" - from any host." if remote else "."),
            f"الحسابات: {names}. أي شخص يعرف اسم المستخدم يمكنه الدخول" + (" - من أي جهاز." if remote else "."),
            "Set a strong password on each (or lock the account if nothing uses it).",
            "عيّن كلمة مرور قوية لكل حساب (أو اقفل الحساب إن لم يكن مستخدمًا).",
            fix="\n".join(f"ALTER USER {_acct(u)} IDENTIFIED BY '<new-strong-password>';  -- or: ALTER USER {_acct(u)} ACCOUNT LOCK;"
                          for u in empty[:20]),
            area="security", value=len(empty)))
    wide = [u for u in live if u.get("all_privileges") and u["host"] == "%"]
    if wide:
        names = ", ".join(_acct(u) for u in wide[:15])
        out.append(issue(
            "superuser_any_host", "warning", f"{len(wide)} superuser account(s) reachable from any host",
            f"{len(wide)} حساب بصلاحيات كاملة يمكن الوصول إليه من أي جهاز",
            f"Accounts with every global privilege and host '%': {names}. A leaked password gives full control of the server "
            "(read every table, drop databases, shut it down) from anywhere on the network.",
            f"حسابات تملك كل الصلاحيات العامة والمضيف '%': {names}. تسرّب كلمة المرور يمنح تحكمًا كاملًا بالخادم "
            "(قراءة كل الجداول وحذف القواعد وإيقافه) من أي مكان في الشبكة.",
            "Limit administrators to the admin host; give applications only the rights they use on their own schema.",
            "اقصر حسابات الإدارة على جهاز الإدارة؛ وامنح التطبيقات الصلاحيات التي تستخدمها فقط على قاعدتها.",
            fix="\n".join(f"-- {_acct(u)}: application account -> scoped rights\n"
                          f"REVOKE ALL PRIVILEGES, GRANT OPTION FROM {_acct(u)};\n"
                          f"GRANT SELECT, INSERT, UPDATE, DELETE ON `<app_schema>`.* TO {_acct(u)};\n"
                          f"-- administrator -> one host only:\n-- RENAME USER {_acct(u)} TO '{u['user']}'@'<admin-host>';"
                          for u in wide[:10]),
            horizon="now", area="security", value=len(wide)))
    no_tls = not variables.get("ssl_cert") and str(variables.get("have_ssl", "")).upper() in ("", "DISABLED", "NO")
    if no_tls:
        out.append(issue("no_tls", "warning", "TLS is not configured", "التشفير TLS غير مُعد",
                         "The server has no certificate: passwords and data cross the network in clear text.",
                         "لا توجد شهادة على الخادم: كلمات المرور والبيانات تعبر الشبكة نصًا واضحًا.",
                         "Install a certificate and require encrypted connections.", "ثبّت شهادة واشترط الاتصالات المشفرة.",
                         fix="-- my.cnf [mysqld], then restart (8.0.16+ can reload with ALTER INSTANCE RELOAD TLS):\n"
                             "-- ssl_ca=/etc/mysql/ca.pem\n-- ssl_cert=/etc/mysql/server-cert.pem\n-- ssl_key=/etc/mysql/server-key.pem\n"
                             "SET PERSIST require_secure_transport = ON;",
                         area="security"))
    elif str(variables.get("require_secure_transport", "")).upper() in ("OFF", "0"):
        out.append(issue("tls_optional", "info", "Unencrypted connections are allowed", "الاتصالات غير المشفرة مسموحة",
                         "TLS is available but clients may still connect without it, so some traffic can travel in clear text.",
                         "التشفير متاح لكن يمكن للعملاء الاتصال دونه، فقد تمر بعض البيانات نصًا واضحًا.",
                         "Require TLS once every client connects with it (check performance_schema.status_by_thread / Ssl_cipher).",
                         "اشترط التشفير بعد التأكد من أن كل العملاء يتصلون به.",
                         fix="-- clients still connecting without TLS:\nSELECT t.PROCESSLIST_USER, t.PROCESSLIST_HOST FROM performance_schema.threads t\n"
                             "JOIN performance_schema.status_by_thread s USING (THREAD_ID)\nWHERE s.VARIABLE_NAME = 'Ssl_cipher' AND s.VARIABLE_VALUE = '';\n"
                             "SET PERSIST require_secure_transport = ON;",
                         horizon="1_3_months", area="security"))
    return out


# ------------------------------------------------------------------ resilience

def resilience(variables: dict, replica: dict | None, replicas: int) -> list[dict]:
    """replica = SHOW REPLICA STATUS row (None when this server is not a replica); replicas = connected replicas."""
    out = []
    log_bin = str(variables.get("log_bin", "")).upper() in ("ON", "1")
    if not log_bin:
        out.append(issue("binlog_off", "warning", "Binary log is off: no point-in-time recovery",
                         "السجل الثنائي متوقف: لا استعادة إلى لحظة محددة",
                         "Without the binary log, a restore can only return to the last full backup, and no replica can be attached.",
                         "دون السجل الثنائي لا تعود الاستعادة إلا إلى آخر نسخة كاملة، ولا يمكن ربط نسخة متماثلة.",
                         "Turn the binary log on (needs a restart) and keep at least 7 days.",
                         "فعّل السجل الثنائي (يتطلب إعادة تشغيل) واحتفظ بسبعة أيام على الأقل.",
                         fix="-- my.cnf [mysqld], then restart:\n-- log_bin = binlog\n-- server_id = <unique-number>\n"
                             "-- binlog_expire_logs_seconds = 604800",
                         area="resilience"))
    else:
        keep_s = variables.get("binlog_expire_logs_seconds")
        if keep_s in (None, "", "0") and variables.get("expire_logs_days") not in (None, ""):
            keep_s = float(variables["expire_logs_days"]) * 86400
        keep_d = float(keep_s or 0) / 86400
        if 0 < keep_d < 3:
            out.append(issue("binlog_retention", "info", f"Binary logs kept only {keep_d:.1f} days",
                             f"السجلات الثنائية تُحفظ {keep_d:.1f} يوم فقط",
                             "Point-in-time recovery cannot reach further back than the oldest binary log, and a replica offline longer must be rebuilt.",
                             "الاستعادة إلى لحظة محددة لا تتجاوز أقدم سجل ثنائي، والنسخة المتماثلة الغائبة أطول من ذلك يجب إعادة بنائها.",
                             "Keep at least 7 days (more than the interval between full backups).",
                             "احتفظ بسبعة أيام على الأقل (أكثر من المدة بين النسخ الكاملة).",
                             fix="SET PERSIST binlog_expire_logs_seconds = 604800;", horizon="1_3_months",
                             area="resilience", value=round(keep_d, 1)))
    if replica:
        io = str(replica.get("Replica_IO_Running") or replica.get("Slave_IO_Running") or "")
        sql = str(replica.get("Replica_SQL_Running") or replica.get("Slave_SQL_Running") or "")
        if io != "Yes" or sql != "Yes":
            err = (replica.get("Last_SQL_Error") or replica.get("Last_IO_Error") or replica.get("Last_Error") or "")[:300]
            out.append(issue("replication_stopped", "critical", "Replication is stopped", "النسخ المتماثل متوقف",
                             f"IO thread: {io or '?'}, SQL thread: {sql or '?'}. {err}".strip(),
                             f"خيط الاستقبال: {io or '?'}، خيط التطبيق: {sql or '?'}. {err}".strip(),
                             "Fix the reported error, then start replication; a failover to this replica now would lose data.",
                             "عالج الخطأ المذكور ثم شغّل النسخ؛ التحويل إلى هذه النسخة الآن يفقد بيانات.",
                             fix="SHOW REPLICA STATUS\\G  -- Last_IO_Error / Last_SQL_Error\nSTART REPLICA;", area="availability"))
    elif not replicas:
        out.append(issue("no_replica", "warning", "No replica: one server, no failover", "لا توجد نسخة متماثلة: خادم واحد بلا تجاوز للأعطال",
                         "If this server or its disk fails the data is offline until restored from backup.",
                         "عند تعطل الخادم أو قرصه تتوقف البيانات حتى الاستعادة من نسخة احتياطية.",
                         "Add a replica (GTID-based) on another host; InnoDB Cluster adds automatic failover.",
                         "أضف نسخة متماثلة (بنظام GTID) على خادم آخر؛ وInnoDB Cluster يضيف التحويل التلقائي.",
                         fix="-- on the source: SET PERSIST gtid_mode / enforce_gtid_consistency = ON (in steps), then on the replica:\n"
                             "CHANGE REPLICATION SOURCE TO SOURCE_HOST = '<source-host>', SOURCE_USER = '<repl-user>',\n"
                             "  SOURCE_PASSWORD = '<password>', SOURCE_AUTO_POSITION = 1, SOURCE_SSL = 1;\nSTART REPLICA;",
                         horizon="1_3_months", area="resilience"))
    lax = [f"{k} = {variables.get(k)}" for k, want in (("innodb_flush_log_at_trx_commit", "1"), ("sync_binlog", "1"))
           if variables.get(k) not in (None, "") and str(variables.get(k)) != want and (k != "sync_binlog" or log_bin)]
    if lax:
        out.append(issue("durability", "info", "Committed transactions can be lost on a crash", "قد تضيع معاملات مؤكدة عند الانهيار",
                         ", ".join(lax) + ": the last second of commits lives only in memory or the OS cache.",
                         ", ".join(lax) + ": آخر ثانية من المعاملات المؤكدة موجودة في الذاكرة فقط.",
                         "Use 1 for both unless the data is disposable (costs some write throughput on slow disks).",
                         "استخدم 1 للاثنين إلا إن كانت البيانات قابلة للفقد (يكلف بعض سرعة الكتابة على الأقراص البطيئة).",
                         fix="SET PERSIST innodb_flush_log_at_trx_commit = 1;\nSET PERSIST sync_binlog = 1;",
                         horizon="1_3_months", area="resilience"))
    return out


# ------------------------------------------------------------------ configuration

def configuration(version: str, variables: dict, status: dict, data_bytes: float, tables: list[dict],
                  today: dt.date | None = None) -> list[dict]:
    out, today = [], today or dt.date.today()
    major = ".".join(re.findall(r"\d+", version)[:2])
    end = EOL.get(major)
    if end and today > dt.date.fromisoformat(end) and "mariadb" not in version.lower():
        out.append(issue("eol_version", "warning", f"MySQL {major} is out of support", f"إصدار MySQL {major} خارج الدعم",
                         f"Security fixes for {major} ended on {end}. Known vulnerabilities stay open.",
                         f"انتهت إصلاحات الأمان لـ {major} في {end}. الثغرات المعروفة تبقى مفتوحة.",
                         "Upgrade to the 8.4 LTS release (run the upgrade checker first, upgrade replicas before the source).",
                         "رقِّ إلى الإصدار 8.4 طويل الدعم (شغّل مدقق الترقية أولًا ورقِّ النسخ المتماثلة قبل المصدر).",
                         fix="-- MySQL Shell, against this server:\n-- util.checkForServerUpgrade('<user>@<host>:3306', {targetVersion: '8.4'})\n"
                             "-- then in-place: stop, install 8.4 binaries, start (the data dictionary upgrades itself)",
                         horizon="1_3_months", area="configuration"))
    mode = str(variables.get("sql_mode", "")).upper()
    if variables.get("sql_mode") is not None and "STRICT_TRANS_TABLES" not in mode and "STRICT_ALL_TABLES" not in mode:
        out.append(issue("sql_mode_not_strict", "warning", "Strict SQL mode is off", "الوضع الصارم في SQL متوقف",
                         "Bad values are silently truncated or turned into zero/empty instead of rejected: data is corrupted quietly.",
                         "القيم الخاطئة تُقص أو تتحول إلى صفر أو فراغ بصمت بدل رفضها: تتلف البيانات دون إنذار.",
                         "Turn strict mode on after testing the application against it.", "فعّل الوضع الصارم بعد اختبار التطبيق عليه.",
                         fix="SET PERSIST sql_mode = 'ONLY_FULL_GROUP_BY,STRICT_TRANS_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,"
                             "ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';  -- new sessions only",
                         horizon="1_3_months", area="configuration"))
    pool = float(variables.get("innodb_buffer_pool_size") or 0)
    if pool and data_bytes >= 1024 ** 3 and pool < 0.5 * data_bytes:
        out.append(issue("buffer_pool_small", "warning",
                         f"Buffer pool holds {pool / 1024 ** 3:.1f} GiB of {data_bytes / 1024 ** 3:.1f} GiB data",
                         f"ذاكرة المخزن المؤقت {pool / 1024 ** 3:.1f} GiB من أصل {data_bytes / 1024 ** 3:.1f} GiB بيانات",
                         "The InnoDB buffer pool is the server's working memory; when the hot data does not fit, reads go to disk.",
                         "ذاكرة InnoDB المؤقتة هي ذاكرة عمل الخادم؛ عندما لا تتسع البيانات النشطة تذهب القراءات إلى القرص.",
                         "On a dedicated server give it 60-75% of RAM (it can be resized online).",
                         "على خادم مخصص امنحها 60-75% من الذاكرة (يمكن تغييرها دون إيقاف).",
                         fix="SET PERSIST innodb_buffer_pool_size = <bytes>;  -- e.g. 0.7 x RAM; resizes online in chunks",
                         horizon="1_3_months", area="performance", value=round(pool / 1024 ** 3, 1)))
    max_conn, peak = float(variables.get("max_connections") or 0), float(status.get("Max_used_connections") or 0)
    if max_conn and peak / max_conn >= 0.85:
        out.append(issue("connections_peak", "critical" if peak >= max_conn else "warning",
                         f"Connections peaked at {peak:.0f} of {max_conn:.0f}", f"بلغت الاتصالات ذروة {peak:.0f} من {max_conn:.0f}",
                         "At the limit new clients get 'Too many connections'. Usually a pool without a ceiling or connections left open.",
                         "عند الحد يحصل العملاء الجدد على 'Too many connections'. السبب عادة مجمع بلا حد أو اتصالات تُترك مفتوحة.",
                         "Cap the application pools; raise max_connections only if memory allows (each connection has its own buffers).",
                         "ضع حدًا لمجمعات التطبيق؛ وارفع max_connections فقط إن سمحت الذاكرة (لكل اتصال ذاكرته).",
                         fix="SELECT USER, HOST, COUNT(*) FROM information_schema.PROCESSLIST GROUP BY USER, HOST ORDER BY 3 DESC;\n"
                             f"SET PERSIST max_connections = {int(max_conn * 1.5)};  -- after checking memory",
                         area="capacity", value=round(100 * peak / max_conn, 1)))
    latin = [t["name"] for t in tables if str(t.get("collation") or "").startswith("latin1")]
    if latin or str(variables.get("character_set_server", "")).startswith("latin1"):
        out.append(issue("latin1", "info", f"latin1 character set in use ({len(latin)} table(s))", f"ترميز latin1 مستخدم ({len(latin)} جدول)",
                         "latin1 cannot store Arabic, most other scripts or emoji: such text is turned into '?' or rejected. "
                         + ("Tables: " + ", ".join(latin[:10]) + "." if latin else "Server default is latin1."),
                         "لا يخزن latin1 العربية ومعظم اللغات الأخرى والرموز التعبيرية: تتحول إلى '?' أو تُرفض. "
                         + ("الجداول: " + "، ".join(latin[:10]) + "." if latin else "الترميز الافتراضي للخادم latin1."),
                         "Convert to utf8mb4 (rewrites each table: run in a quiet window, check index length limits).",
                         "حوّل إلى utf8mb4 (يعيد كتابة كل جدول: نفّذه في وقت هادئ وتحقق من حدود طول الفهارس).",
                         fix="\n".join([f"ALTER TABLE {_q(n)} CONVERT TO CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;" for n in latin[:20]]
                                       + ["SET PERSIST character_set_server = 'utf8mb4';"]),
                         horizon="3_6_months", area="configuration", value=len(latin)))
    if str(variables.get("performance_schema", "ON")).upper() in ("OFF", "0"):
        out.append(issue("performance_schema_off", "info", "Query statistics are not collected", "إحصاءات الاستعلامات لا تُجمع",
                         "performance_schema is off, so Query analysis only sees statements running at the moment of each check.",
                         "performance_schema متوقف، لذا يرى تحليل الاستعلامات العبارات الجارية لحظة كل فحص فقط.",
                         "Turn it on (needs a restart; overhead is a few percent).", "فعّله (يتطلب إعادة تشغيل؛ العبء بضعة في المئة).",
                         fix="-- my.cnf [mysqld], then restart:\n-- performance_schema = ON", horizon="1_3_months", area="configuration"))
    return out


# ------------------------------------------------------------------ tables and indexes

def _covers(short: list[str], long: list[str]) -> bool:
    return len(short) <= len(long) and long[:len(short)] == short


def table_issues(tables: list[dict], indexes: dict[str, list[dict]], unused: list[tuple[str, str]],
                 uptime_s: float | None) -> list[dict]:
    """tables: [{name, engine, rows, data_bytes, index_bytes, free_bytes, has_pk}];
    indexes: {table: [{name, cols, unique, type}]}; unused: [(table, index)] never read since start."""
    out = []
    no_pk = [t for t in tables if t.get("engine") == "InnoDB" and not t.get("has_pk")]
    if no_pk:
        out.append(issue("no_primary_key", "warning", f"{len(no_pk)} table(s) without a primary key", f"{len(no_pk)} جدول بلا مفتاح أساسي",
                         "Tables: " + ", ".join(t["name"] for t in no_pk[:15]) + ". InnoDB then clusters on a hidden row id: row-based "
                         "replication scans the whole table for every changed row (replicas fall behind), and Group Replication refuses them.",
                         "الجداول: " + "، ".join(t["name"] for t in no_pk[:15]) + ". يرتب InnoDB حينها على معرّف مخفي: النسخ المتماثل "
                         "يمسح الجدول كاملًا لكل صف متغير (فتتأخر النسخ)، وGroup Replication يرفضها.",
                         "Add a primary key. An invisible auto-increment column changes nothing for the application (8.0.23+).",
                         "أضف مفتاحًا أساسيًا. عمود ترقيم تلقائي مخفي لا يغير شيئًا للتطبيق (8.0.23+).",
                         fix="\n".join(f"ALTER TABLE {_q(t['name'])} ADD COLUMN row_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT INVISIBLE "
                                       "PRIMARY KEY FIRST;  -- rebuilds the table" for t in no_pk[:20]),
                         horizon="1_3_months", area="resilience", value=len(no_pk)))
    other = [t for t in tables if t.get("engine") in ("MyISAM", "Aria", "ARCHIVE", "CSV")]
    if other:
        out.append(issue("non_innodb", "warning", f"{len(other)} table(s) not on InnoDB", f"{len(other)} جدول لا يستخدم InnoDB",
                         "Tables: " + ", ".join(f"{t['name']} ({t['engine']})" for t in other[:15]) + ". No transactions, table-level "
                         "locks, and a crash can leave them corrupt; backups of them are not consistent.",
                         "الجداول: " + "، ".join(f"{t['name']} ({t['engine']})" for t in other[:15]) + ". لا معاملات، والقفل على "
                         "مستوى الجدول، والانهيار قد يتلفها؛ ونسخها الاحتياطية غير متسقة.",
                         "Convert them to InnoDB (rebuilds each table).", "حوّلها إلى InnoDB (يعيد بناء كل جدول).",
                         fix="\n".join(f"ALTER TABLE {_q(t['name'])} ENGINE = InnoDB;" for t in other[:20]),
                         horizon="1_3_months", area="resilience", value=len(other)))
    redundant = []
    for table, idx in indexes.items():
        btree = [i for i in idx if i.get("type", "BTREE") == "BTREE"]
        for a in btree:
            if a["name"] == "PRIMARY":
                continue
            for b in btree:
                if b is a or not _covers(a["cols"], b["cols"]):
                    continue
                if a["unique"] and (len(a["cols"]) < len(b["cols"]) or not b["unique"]):
                    continue  # a unique constraint is not redundant just because a wider index exists
                if a["cols"] == b["cols"] and (b["unique"] == a["unique"]) and b["name"] > a["name"]:
                    continue  # identical twins: flag only the later name, keep the first
                redundant.append((table, a["name"], b["name"]))
                break
    if redundant:
        out.append(issue("redundant_indexes", "warning", f"{len(redundant)} redundant index(es)", f"{len(redundant)} فهرس زائد",
                         "Same leading columns as another index: " + "; ".join(f"{t}.{a} (covered by {b})" for t, a, b in redundant[:10])
                         + ". Each one slows every write and takes buffer pool memory for nothing.",
                         "نفس الأعمدة الأولى لفهرس آخر: " + "؛ ".join(f"{t}.{a} (يغطيه {b})" for t, a, b in redundant[:10])
                         + ". كل واحد يبطئ كل كتابة ويستهلك ذاكرة دون فائدة.",
                         "Make them invisible first; drop after a business cycle without regressions.",
                         "اجعلها غير مرئية أولًا؛ واحذفها بعد دورة عمل دون تراجع في الأداء.",
                         fix="\n".join(f"ALTER TABLE {_q(t)} ALTER INDEX `{a}` INVISIBLE;  -- later: ALTER TABLE {_q(t)} DROP INDEX `{a}`;"
                                       for t, a, _ in redundant[:20]),
                         horizon="3_6_months", area="performance", value=len(redundant)))
    flagged = {(t, a) for t, a, _ in redundant}
    unused = [u for u in unused if u not in flagged]
    if unused and (uptime_s or 0) >= UNUSED_MIN_DAYS * 86400:
        out.append(issue("unused_indexes", "info", f"{len(unused)} index(es) never used", f"{len(unused)} فهرس لم يُستخدم قط",
                         f"No query read these since the server started ({(uptime_s or 0) / 86400:.0f} days): "
                         + ", ".join(f"{t}.{i}" for t, i in unused[:15]) + ".",
                         f"لم يقرأها أي استعلام منذ بدء الخادم ({(uptime_s or 0) / 86400:.0f} يومًا): "
                         + "، ".join(f"{t}.{i}" for t, i in unused[:15]) + ".",
                         "Make them invisible for a business cycle (month-end, reports), then drop.",
                         "اجعلها غير مرئية طوال دورة عمل (نهاية الشهر والتقارير) ثم احذفها.",
                         fix="\n".join(f"ALTER TABLE {_q(t)} ALTER INDEX `{i}` INVISIBLE;" for t, i in unused[:20]),
                         horizon="3_6_months", area="performance", value=len(unused)))
    reclaim = [t for t in tables if (t.get("free_bytes") or 0) >= RECLAIM_MIN_BYTES
               and (t["free_bytes"] or 0) >= 0.3 * ((t.get("data_bytes") or 0) + (t.get("index_bytes") or 0))]
    if reclaim:
        out.append(issue("reclaimable_space", "info", f"{len(reclaim)} table(s) hold a lot of empty space",
                         f"{len(reclaim)} جدول به مساحة فارغة كبيرة",
                         "; ".join(f"{t['name']}: {t['free_bytes'] / 1024 ** 3:.1f} GiB free inside the file" for t in reclaim[:10])
                         + ". Space from deleted rows is reused by new rows but not returned to the disk.",
                         "؛ ".join(f"{t['name']}: {t['free_bytes'] / 1024 ** 3:.1f} GiB فارغة داخل الملف" for t in reclaim[:10])
                         + ". مساحة الصفوف المحذوفة تُعاد للصفوف الجديدة لكن لا تُرد إلى القرص.",
                         "Rebuild them in a quiet window (online for InnoDB, needs free disk the size of the table).",
                         "أعد بناءها في وقت هادئ (دون إيقاف في InnoDB، ويحتاج مساحة قرص بحجم الجدول).",
                         fix="\n".join(f"OPTIMIZE TABLE {_q(t['name'])};  -- InnoDB: rebuild + analyze" for t in reclaim[:20]),
                         horizon="3_6_months", area="capacity", value=len(reclaim)))
    return out


# ------------------------------------------------------------------ queries

_LIT = re.compile(r"'(?:[^'\\]|\\.|'')*'|\"(?:[^\"\\]|\\.|\"\")*\"|\b0x[0-9a-f]+\b|(?<![\w`])-?\d+(?:\.\d+)?\b", re.I)
_ID = r"(?:`?\w+`?\s*\.\s*)?`?([A-Za-z_][\w$]*)`?"
_WHERE = re.compile(r"\bWHERE\b(.*?)(?:\bGROUP\s+BY\b|\bORDER\s+BY\b|\bLIMIT\b|\bHAVING\b|\bFOR\s+UPDATE\b|$)", re.I | re.S)
_EQ = re.compile(_ID + r"\s*(?:=|\bIN\s*\()", re.I)
_RANGE = re.compile(_ID + r"\s*(?:>=|<=|>|<(?!>)|\bBETWEEN\b|\bLIKE\b)", re.I)
_LIKE_COL = re.compile(_ID + r"\s+LIKE\s+'%", re.I)
_FUNC = re.compile(r"\b(DATE|YEAR|MONTH|DAY|LOWER|UPPER|TRIM|SUBSTR(?:ING)?|LEFT|RIGHT|CAST|CONVERT|IFNULL|COALESCE|"
                   r"DATE_FORMAT|CONCAT|ABS|ROUND)\s*\(\s*" + _ID + r"\s*[,)]", re.I)
_TABLE = re.compile(r"^\s*(?:SELECT\b.*?\bFROM|DELETE\s+FROM|UPDATE)\s+((?:`?\w+`?\s*\.\s*)?`?\w+`?)", re.I | re.S)
_NOT_COL = {"AND", "OR", "NOT", "WHERE", "ON", "NULL", "IS", "EXISTS", "SELECT"}
_DML = re.compile(r"^\s*(\(\s*)?(SELECT|INSERT|UPDATE|DELETE|REPLACE|WITH|CALL)\b", re.I)   # DDL / admin statements are not query analysis
_SKIP = re.compile(r"^\s*(SELECT\s+@@|"
                   r"SELECT\s+`?(VERSION|UTC_TIMESTAMP|DATABASE|CONNECTION_ID|NOW)`?\s*\()|"
                   r"\b(information_schema|performance_schema|`?mysql`?\s*\.|`?sys`?\s*\.)", re.I)


def blank(sql: str) -> str:
    """Literals out, structure in: the statement's shape (no customer values on screen)."""
    return re.sub(r"\s+", " ", _LIT.sub("?", sql or "")).strip()


def is_app_statement(text: str) -> bool:
    return bool(text) and bool(_DML.match(text)) and not _SKIP.search(text)


def _cols(regex: re.Pattern, where: str) -> list[str]:
    return list(dict.fromkeys(c for c in regex.findall(where) if c.upper() not in _NOT_COL))


def suggest_index(digest: str, sample: str = "") -> tuple[str, list[str]] | None:
    """(table, columns) for a single-table statement: equality columns, then one range column - or, when
    there is no range, the ORDER BY columns (so the index also gives the order). None for joins/subqueries."""
    if re.search(r"\bJOIN\b|\(\s*SELECT\b|\bUNION\b", digest, re.I):
        return None
    m = _TABLE.match(digest)
    if not m or re.match(r"\s*,", digest[m.end():]):
        return None
    table = re.sub(r"[`\s]", "", m.group(1))
    wm = _WHERE.search(digest)
    if not wm:
        return None
    eq = _cols(_EQ, wm.group(1))
    leading = {c.lower() for c in _LIKE_COL.findall(sample or "")}
    rng = [c for c in _cols(_RANGE, wm.group(1)) if c not in eq and c.lower() not in leading]
    order = []
    om = re.search(r"\bORDER\s+BY\s+(.*?)(?:\bLIMIT\b|$)", digest, re.I | re.S)
    if om and not rng:
        parts = [p.strip() for p in om.group(1).split(",")]
        if all(re.fullmatch(_ID + r"(\s+(ASC|DESC))?", p, re.I) for p in parts):
            order = [re.fullmatch(_ID + r"(\s+(ASC|DESC))?", p, re.I).group(1) for p in parts]
    cols = list(dict.fromkeys(eq + (rng[:1] or order[:2])))[:4]
    return (table, cols) if cols else None


_ADVICE = {
    "no_index": ("warning", "Reads the whole table", "يقرأ الجدول كاملًا",
                 "No index serves this filter, so every row is read. Create the suggested index.",
                 "لا يوجد فهرس يخدم هذا الشرط فتُقرأ كل الصفوف. أنشئ الفهرس المقترح."),
    "low_selectivity": ("warning", "Reads far more rows than it returns", "يقرأ صفوفًا أكثر بكثير مما يعيد",
                        "The index used matches too many rows. Put the most selective equality column first, or add the filtered and ORDER BY columns to the index.",
                        "الفهرس المستخدم يطابق صفوفًا كثيرة. ضع عمود المساواة الأكثر انتقائية أولًا أو أضف أعمدة الشرط والترتيب إلى الفهرس."),
    "tmp_disk": ("warning", "Temporary tables on disk", "جداول مؤقتة على القرص",
                 "GROUP BY / DISTINCT / UNION built a temporary table too big for memory. Index the grouping columns or filter earlier.",
                 "بنى GROUP BY أو DISTINCT أو UNION جدولًا مؤقتًا أكبر من الذاكرة. افهرس أعمدة التجميع أو رشّح أبكر."),
    "sort_merge": ("info", "Sorts spill to disk", "الترتيب يكتب إلى القرص",
                   "The sort did not fit in sort_buffer_size and merged temporary files. An index in ORDER BY order removes the sort.",
                   "لم يتسع الترتيب في sort_buffer_size فدمج ملفات مؤقتة. فهرس بترتيب ORDER BY يلغي الترتيب."),
    "select_star": ("info", "SELECT *", "SELECT *",
                    "Reads and sends every column, and no index can cover the query. Name only the columns you need.",
                    "يقرأ ويرسل كل الأعمدة ولا يمكن لأي فهرس تغطية الاستعلام. اختر الأعمدة المطلوبة فقط."),
    "leading_like": ("warning", "LIKE '%...' cannot use an index", "LIKE '%...' لا يستخدم الفهرس",
                     "A pattern starting with % checks every row. Anchor it ('abc%'), or use a FULLTEXT index.",
                     "النمط الذي يبدأ بـ % يفحص كل صف. ثبّت بدايته ('abc%') أو استخدم فهرس FULLTEXT."),
    "function_on_column": ("warning", "Function on a filtered column", "دالة على عمود في الشرط",
                           "WHERE f(column) = ... cannot use an index on the column. Rewrite as a range on the bare column "
                           "(e.g. created_at >= '2026-01-01' AND created_at < '2026-01-02'), or add a functional index (8.0.13+).",
                           "WHERE f(column) = ... لا يستخدم فهرس العمود. أعد الكتابة كنطاق على العمود نفسه "
                           "(مثل created_at >= '2026-01-01' AND created_at < '2026-01-02') أو أضف فهرسًا وظيفيًا (8.0.13+)."),
    "or_columns": ("info", "OR across different columns", "OR بين أعمدة مختلفة",
                   "One index cannot serve both sides; MySQL scans or merges indexes. Split into UNION ALL of two indexed queries.",
                   "فهرس واحد لا يخدم الطرفين؛ فيمسح MySQL الجدول أو يدمج الفهارس. قسّمه إلى UNION ALL لاستعلامين مفهرسين."),
    "big_offset": ("warning", "Large OFFSET", "إزاحة OFFSET كبيرة",
                   "OFFSET still reads every skipped row. Page by key instead: WHERE id > :last_seen ORDER BY id LIMIT n.",
                   "OFFSET يقرأ كل الصفوف المتخطاة. استخدم الترقيم بالمفتاح: WHERE id > :last_seen ORDER BY id LIMIT n."),
    "failing": ("warning", "Fails", "يفشل", "Some runs end with an error.", "بعض التنفيذات تنتهي بخطأ."),
    "slow": ("warning", "Slow", "بطيء", "Averages over a second. Check the plan with EXPLAIN ANALYZE.",
             "المتوسط أكثر من ثانية. افحص الخطة عبر EXPLAIN ANALYZE."),
}


def _advice(keys: list[str]) -> list[dict]:
    return [{"key": k, "severity": _ADVICE[k][0], "title": {"en": _ADVICE[k][1], "ar": _ADVICE[k][2]},
             "fix": {"en": _ADVICE[k][3], "ar": _ADVICE[k][4]}} for k in dict.fromkeys(keys)]


def text_advice(digest: str, sample: str = "") -> list[str]:
    """Advice readable from the statement text alone (digest = shape, sample = one run with its values)."""
    keys = []
    wm = _WHERE.search(digest)
    where = wm.group(1) if wm else ""
    if re.search(r"^\s*SELECT\s+(DISTINCT\s+)?\*", digest, re.I) or re.search(r"\.\s*\*\s+FROM", digest, re.I):
        keys.append("select_star")
    if _LIKE_COL.search(sample or "") or re.search(r"LIKE\s+'%", digest, re.I):
        keys.append("leading_like")
    if wm and _FUNC.search(where):
        keys.append("function_on_column")
    if wm and re.search(r"\bOR\b", where, re.I) and len(set(_cols(_EQ, where) + _cols(_RANGE, where))) > 1:
        keys.append("or_columns")
    off = re.search(r"\bOFFSET\s+(\d+)|\bLIMIT\s+(\d+)\s*,", sample or "", re.I)
    if off and int(off.group(1) or off.group(2)) >= BIG_OFFSET:
        keys.append("big_offset")
    return keys


def digest_rows(digests: list[dict]) -> list[dict]:
    """performance_schema digest rows -> Query analysis rows (totals since the digest was first seen) with
    advice; rows carry `_index` = (table, columns) when an index would serve a full scan."""
    out = []
    for d in digests:
        text = d.get("DIGEST_TEXT") or ""
        if not is_app_statement(text):
            continue
        runs = int(d.get("COUNT_STAR") or 0)
        if not runs:
            continue
        sample = d.get("QUERY_SAMPLE_TEXT") or ""
        examined, returned = int(d.get("SUM_ROWS_EXAMINED") or 0), int(d.get("SUM_ROWS_SENT") or 0)
        no_index, failed = int(d.get("SUM_NO_INDEX_USED") or 0), int(d.get("SUM_ERRORS") or 0)
        avg_ms, per_run = float(d.get("AVG_TIMER_WAIT") or 0) / 1e9, examined / runs
        keys = []
        if no_index and per_run >= 1000:
            keys.append("no_index")
        elif per_run >= 1000 and examined / max(returned, 1) >= EXAMINE_RATIO:
            keys.append("low_selectivity")
        if d.get("SUM_CREATED_TMP_DISK_TABLES"):
            keys.append("tmp_disk")
        if d.get("SUM_SORT_MERGE_PASSES"):
            keys.append("sort_merge")
        keys += text_advice(text, sample)
        if failed:
            keys.append("failing")
        if avg_ms >= SLOW_MS:
            keys.append("slow")
        plan = [f"no index in {no_index} of {runs} runs" if no_index else "",
                f"{int(d['SUM_CREATED_TMP_DISK_TABLES'])} temp tables on disk" if d.get("SUM_CREATED_TMP_DISK_TABLES") else "",
                f"{int(d['SUM_SORT_MERGE_PASSES'])} sort merge passes" if d.get("SUM_SORT_MERGE_PASSES") else ""]
        at = d.get("LAST_SEEN")
        row = {"text": text[:600], "schema": d.get("SCHEMA_NAME"), "runs": runs, "failed": failed, "avg_ms": round(avg_ms, 1),
               "max_ms": round(float(d.get("MAX_TIMER_WAIT") or 0) / 1e9, 1) if float(d.get("MAX_TIMER_WAIT") or 0) < 2 ** 63 else None, "memory_bytes": d.get("MAX_TOTAL_MEMORY") or None,
               "at": at.isoformat() if hasattr(at, "isoformat") else (str(at) if at else None),
               "examined": examined, "returned": returned, "plan": ", ".join(p for p in plan if p) or None,
               "index_cmd": None, "error": None, "advice": _advice(keys), "sampled": False}
        if {"no_index", "low_selectivity"} & set(keys):
            row["_index"] = suggest_index(text, sample)
        out.append(row)
    return sorted(out, key=lambda r: (-(r["avg_ms"] or 0) * r["runs"], -(r["max_ms"] or 0)))


def _index_sql(table: str, cols: list[str]) -> str:
    name = ("ix_" + "_".join(cols))[:64]
    return (f"ALTER TABLE {_q(table)} ADD INDEX `{name}` ({', '.join(f'`{c}`' for c in cols)}), "
            "ALGORITHM = INPLACE, LOCK = NONE;")


def missing_index_issues(rows: list[dict], columns: dict[str, dict[str, str]], indexes: dict[str, list[dict]],
                         table_rows: dict[str, int]) -> list[dict]:
    """rows from digest_rows (heaviest first). columns: {schema.table: {lower name: real name}} - an index is
    only suggested on columns that exist; skipped when an existing index already starts with them. One finding
    per table, up to three indexes, prefix-merged (a,b serves a)."""
    picks: dict[str, list[dict]] = {}
    for r in rows:
        sug = r.pop("_index", None)
        if not sug:
            continue
        table, cols = sug
        if "." not in table and r.get("schema"):
            table = f"{r['schema']}.{table}"
        real = columns.get(table) or {}
        cols = [real.get(c.lower()) for c in cols]
        if not cols or None in cols:
            continue
        existing = [[c.lower() for c in i["cols"]] for i in indexes.get(table) or []]
        if any(_covers([c.lower() for c in cols], e) for e in existing):
            continue
        r["index_cmd"] = _index_sql(table, cols)
        mine = picks.setdefault(table, [])
        same = next((p for p in mine if _covers(p["cols"], cols) or _covers(cols, p["cols"])), None)
        if same:
            if len(cols) > len(same["cols"]):
                same["cols"] = cols
            continue
        if len(mine) < 3:
            mine.append({"cols": cols, "row": r})
    out = []
    for table, mine in picks.items():
        top = mine[0]["row"]
        per = top["examined"] // max(top["runs"], 1)
        heavy = table_rows.get(table, 0) >= SCAN_ROWS or top["avg_ms"] >= 100
        out.append(issue(
            f"missing_index:{table}", "warning" if heavy else "info",
            f"{len(mine)} missing index(es) on {table}", f"{len(mine)} فهرس ناقص على {table}",
            f"Heaviest statement: {top['text'][:240]} - ran {top['runs']}x, {top['avg_ms']:.0f} ms average, reading about "
            f"{per:,} rows per run to return {top['returned'] // max(top['runs'], 1):,}.",
            f"أثقل عبارة: {top['text'][:240]} - نُفّذت {top['runs']} مرة بمتوسط {top['avg_ms']:.0f} ms وتقرأ نحو "
            f"{per:,} صفًا في كل تنفيذ لتعيد {top['returned'] // max(top['runs'], 1):,}.",
            "Create these indexes (equality columns first, then the range or ORDER BY column). Online DDL; "
            "on a replica set-up each replica builds it in turn.",
            "أنشئ هذه الفهارس (أعمدة المساواة أولًا ثم عمود النطاق أو الترتيب). البناء دون إيقاف؛ وكل نسخة متماثلة تبنيه بدورها.",
            fix="\n".join(f"{_index_sql(table, p['cols'])}  -- serves: {p['row']['text'][:120]}" for p in mine),
            horizon="query_analysis", area="queries", value=top["avg_ms"]))
    return out


def query_issue(rows: list[dict]) -> list[dict]:
    flagged = [r for r in rows if any(a["severity"] == "warning" and a["key"] not in ("no_index",) for a in r["advice"])]
    if not flagged:
        return []
    top = flagged[0]
    first = next(a for a in top["advice"] if a["severity"] == "warning" and a["key"] != "no_index")
    return [issue("query_patterns", "warning", f"{len(flagged)} statement shape(s) have problem patterns",
                  f"{len(flagged)} من أشكال العبارات بها أنماط مشكلة",
                  "Heaviest: " + top["text"][:300] + " - " + ", ".join(a["title"]["en"] for a in top["advice"]),
                  "الأثقل: " + top["text"][:300] + " - " + "، ".join(a["title"]["ar"] for a in top["advice"]),
                  first["fix"]["en"], first["fix"]["ar"], horizon="query_analysis", area="queries", value=len(flagged))]


def live_rows(processes: list[dict]) -> list[dict]:
    """PROCESSLIST rows running >= 1 s (not ours) -> samples for the runner to merge over 24 h."""
    out = []
    for p in processes:
        sql = p.get("INFO") or ""
        if not is_app_statement(sql):
            continue
        shape = blank(sql)[:600]
        out.append({"text": shape, "ms": float(p.get("TIME") or 0) * 1000, "advice": _advice(text_advice(shape, sql))})
    return out


def _selftest():
    assert suggest_index("SELECT * FROM `shop` . `orders` WHERE `email` = ?") == ("shop.orders", ["email"])
    assert suggest_index("SELECT `id` FROM `orders` WHERE STATUS = ? ORDER BY `created_at` LIMIT ? OFFSET ?") == ("orders", ["STATUS", "created_at"])
    assert suggest_index("SELECT * FROM `orders` WHERE `customer_id` = ? AND `created_at` > ?") == ("orders", ["customer_id", "created_at"])
    assert suggest_index("SELECT * FROM `orders` WHERE DATE ( `created_at` ) = ?") is None
    assert suggest_index("SELECT * FROM `a` JOIN `b` ON `a`.`x` = `b`.`x` WHERE `y` = ?") is None
    assert suggest_index("SELECT `id` FROM `orders` WHERE `email` LIKE ?", "SELECT id FROM orders WHERE email LIKE '%x1'") is None
    assert text_advice("SELECT * FROM `orders` WHERE DATE ( `created_at` ) = ?") == ["select_star", "function_on_column"]
    assert text_advice("SELECT `id` FROM `orders` WHERE `email` LIKE ?", "SELECT id FROM orders WHERE email LIKE '%x1'") == ["leading_like"]
    assert "big_offset" in text_advice("SELECT `id` FROM `t` LIMIT ? OFFSET ?", "SELECT id FROM t LIMIT 10 OFFSET 5000")
    assert blank("SELECT * FROM t WHERE a = 'x''y' AND b = 12.5 AND c3 = 7") == "SELECT * FROM t WHERE a = ? AND b = ? AND c3 = ?"
    assert not is_app_statement("SELECT * FROM performance_schema.events_statements_summary_by_digest")
    assert not is_app_statement("CREATE TABLE `t` ( `a` INTEGER )") and is_app_statement("UPDATE `t` SET `a` = ? WHERE `b` = ?")
    rows = digest_rows([
        {"DIGEST_TEXT": "SELECT * FROM `orders` WHERE `email` = ?", "SCHEMA_NAME": "shop", "COUNT_STAR": 30, "SUM_NO_INDEX_USED": 30,
         "SUM_ROWS_EXAMINED": 6_000_000, "SUM_ROWS_SENT": 300, "AVG_TIMER_WAIT": 120e9, "MAX_TIMER_WAIT": 300e9},
        {"DIGEST_TEXT": "SHOW GLOBAL STATUS", "COUNT_STAR": 9}])
    assert len(rows) == 1 and [a["key"] for a in rows[0]["advice"]] == ["no_index", "select_star"], rows
    cols = {"shop.orders": {"email": "email", "status": "status"}}
    idx = {"shop.orders": [{"name": "PRIMARY", "cols": ["id"], "unique": True}, {"name": "ix_status", "cols": ["status"], "unique": False},
                           {"name": "ix_status_dup", "cols": ["status"], "unique": False}]}
    found = missing_index_issues(rows, cols, idx, {"shop.orders": 200_000})
    assert found[0]["key"] == "missing_index:shop.orders" and "ADD INDEX `ix_email` (`email`)" in found[0]["fix"], found
    t = table_issues([{"name": "shop.audit_log", "engine": "InnoDB", "has_pk": False}], idx, [("shop.orders", "ix_total")], 10 * 86400)
    assert [i["key"] for i in t] == ["no_primary_key", "redundant_indexes", "unused_indexes"], t
    assert "ix_status_dup" in t[1]["fix"] and "`ix_status`" not in t[1]["fix"].split("--")[0]
    users = [{"user": "app", "host": "%", "empty_password": True, "all_privileges": True},
             {"user": "mysql.sys", "host": "localhost", "empty_password": True, "locked": True}]
    assert [i["key"] for i in security(users, {"ssl_cert": "x.pem", "require_secure_transport": "OFF"})] == \
        ["empty_password", "superuser_any_host", "tls_optional"]
    assert [i["key"] for i in resilience({"log_bin": "OFF"}, None, 0)] == ["binlog_off", "no_replica"]
    assert [i["key"] for i in configuration("8.0.36", {"sql_mode": ""}, {}, 0, [], dt.date(2026, 12, 8))] == ["eol_version", "sql_mode_not_strict"]
    assert not configuration("8.4.3", {}, {}, 0, [], dt.date(2026, 12, 8))
    print("mysql_dba self-check ok")


if __name__ == "__main__":
    _selftest()
