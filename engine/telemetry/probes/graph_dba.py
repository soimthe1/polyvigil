"""DBA checks for graph databases (Neo4j, Memgraph): security, durability, replication, index health and
coverage, memory configuration, and a Cypher query advisor for the queries seen running at each check.
Fix commands are Cypher (or config lines) ready to run. Session-level functions take an open session."""
from __future__ import annotations

import re

from engine.telemetry.probes import issue, parse_size

BIG_LABEL = 10_000  # nodes: a label this big should have at least one index


def _conf_size(text: str) -> str:
    """'2.00GiB' (as SHOW SETTINGS prints it) -> '2048m' (as neo4j.conf takes it)."""
    b = parse_size(text)
    return f"{int(b / 1024 ** 2)}m" if b else str(text)

# ---------------------------------------------------------------- Cypher advisor
_ADVICE = {
    "no_label": ("warning", "Scans every node", "يفحص كل العُقد",
                 "A MATCH on a node without a label reads the whole graph. Add the label, e.g. MATCH (n:Person {id: $id}).",
                 "MATCH على عقدة بلا تصنيف يقرأ الرسم كله. أضف التصنيف، مثل MATCH (n:Person {id: $id})."),
    "cartesian": ("warning", "Cartesian product", "ضرب ديكارتي",
                  "Two comma-separated patterns with nothing connecting them produce every combination. Connect them "
                  "with a relationship, or split the query.",
                  "نمطان مفصولان بفاصلة بلا رابط يُنتجان كل التوليفات. اربطهما بعلاقة أو قسّم الاستعلام."),
    "unbounded_path": ("warning", "Unbounded path length", "طول مسار غير محدود",
                       "A variable-length pattern without an upper bound ([*] or [*2..]) can walk the whole graph. Give it a "
                       "maximum, e.g. [*1..4].",
                       "النمط متغير الطول بلا حد أعلى ([*] أو [*2..]) قد يجوب الرسم كله. ضع له حدًا، مثل [*1..4]."),
    "literals": ("info", "Values written into the query", "قيم مكتوبة داخل الاستعلام",
                 "Literal values instead of $parameters make every call a new query to plan and cache. Pass values as "
                 "parameters.",
                 "القيم الحرفية بدل $parameters تجعل كل استدعاء استعلامًا جديدًا للتخطيط والتخزين. مرّر القيم كمعاملات."),
    "unindexed": ("warning", "Looks up a property without an index", "يبحث في خاصية بلا فهرس",
                  "The query finds nodes by a label and property that have no index, so it scans every node with that label.",
                  "يجد الاستعلام العقد عبر تصنيف وخاصية بلا فهرس، فيفحص كل العقد بهذا التصنيف."),
    "slow": ("info", "Long-running", "طويل التنفيذ",
             "Profile it (PROFILE <query>) to see which step reads the most rows.",
             "حلّله (PROFILE <query>) لمعرفة الخطوة التي تقرأ أكثر الصفوف."),
}
_LOOKUP = re.compile(r"\((\w*):(\w+)\s*\{\s*(\w+)\s*:")              # (n:Label {prop: ...})
_WHERE = re.compile(r"\((\w+):(\w+)[^)]*\).*?\bwhere\b.*?\b\1\.(\w+)\s*(=|in\b|starts with)", re.I | re.S)


def advise_cypher(text: str, indexed: set[tuple[str, str]], ms: float | None = None) -> list[dict]:
    t = " ".join(text.split())
    low = t.lower()
    if not low.startswith(("match", "optional match", "with", "unwind", "call {", "merge")):
        return []  # admin / schema commands
    keys = []
    if re.search(r"\bmatch\s*\(\s*\w*\s*(\{[^}]*\})?\s*\)", low) and not re.search(r"\bmatch\s*\(\s*\w+\s*\)\s*-", low):
        keys.append("no_label")
    if re.search(r"\bmatch\s*\([^)]*\)\s*,\s*\(", low):
        keys.append("cartesian")
    if re.search(r"\[[^\]]*\*\s*(\d*\s*\.\.\s*)?\]", t) and not re.search(r"\*\s*\d*\s*\.\.\s*\d+", t) or re.search(r"\[[^\]]*\*\s*\]", t):
        keys.append("unbounded_path")
    if re.search(r"(=|:)\s*'[^']*'|(=|:)\s*\"[^\"]*\"|(=|:)\s*\d{3,}", t) and "$" not in t:
        keys.append("literals")
    looked = {(m.group(2), m.group(3)) for m in _LOOKUP.finditer(t)} | {(m.group(2), m.group(3)) for m in _WHERE.finditer(t)}
    if indexed is not None and any(pair not in indexed for pair in looked):
        keys.append("unindexed")
    if ms and ms > 1000:
        keys.append("slow")
    return [{"key": k, "severity": _ADVICE[k][0], "title": {"en": _ADVICE[k][1], "ar": _ADVICE[k][2]},
             "fix": {"en": _ADVICE[k][3], "ar": _ADVICE[k][4]}} for k in dict.fromkeys(keys)]


def live_queries(rows: list[dict], indexed: set[tuple[str, str]]) -> list[dict]:
    """Queries seen running at this check (not ours), with advice. The runner merges them over time."""
    out = []
    for r in rows:
        text = (r.get("query") or "").strip()
        if not text or text.upper().startswith(("SHOW ", "CALL DBMS.", "CALL DB.LABELS")) or "SHOW TRANSACTIONS" in text.upper():
            continue
        out.append({"text": text[:600], "ms": r.get("ms"), "advice": advise_cypher(text, indexed, r.get("ms"))})
    return out


# ---------------------------------------------------------------- Neo4j
def neo4j_checks(s, labels: dict[str, int]) -> tuple[list[dict], set[tuple[str, str]]]:
    """s: session on the default database. Returns (findings, indexed (label, property) pairs)."""
    out = []
    settings = {r["name"]: r["value"] for r in s.run(
        "SHOW SETTINGS YIELD name, value WHERE name IN ['dbms.security.auth_enabled', 'server.memory.heap.initial_size', "
        "'server.memory.heap.max_size', 'server.memory.pagecache.size', 'db.tx_log.rotation.retention_policy', "
        "'server.bolt.tls_level'] RETURN name, value")}
    if str(settings.get("dbms.security.auth_enabled")).lower() == "false":
        out.append(issue("auth_disabled", "critical", "Authentication is switched off", "المصادقة متوقفة",
                         "Anyone who reaches the Bolt port can read and change the whole graph.",
                         "أي شخص يصل إلى منفذ Bolt يمكنه قراءة الرسم كله وتغييره.",
                         "Turn authentication on and give each application its own user.", "فعّل المصادقة وامنح كل تطبيق مستخدمًا خاصًا.",
                         fix="# neo4j.conf, then restart\ndbms.security.auth_enabled=true", area="security"))
    heap_init, heap_max = settings.get("server.memory.heap.initial_size"), settings.get("server.memory.heap.max_size")
    if heap_max and heap_init != heap_max:
        out.append(issue("heap_not_fixed", "info", "Heap can resize at run time", "الذاكرة الديناميكية قابلة لتغيير الحجم",
                         f"Initial heap is {heap_init or 'not set'}, maximum {heap_max}. Growing the heap under load causes full garbage-collection pauses.",
                         f"الحجم الأولي {heap_init or 'غير مضبوط'} والأقصى {heap_max}. تكبير الذاكرة تحت الحمل يسبب توقفات لجمع المهملات.",
                         "Set the initial heap equal to the maximum (Neo4j's own recommendation).", "اجعل الحجم الأولي مساويًا للأقصى (توصية Neo4j).",
                         fix=f"# neo4j.conf, then restart\nserver.memory.heap.initial_size={_conf_size(heap_max)}\nserver.memory.heap.max_size={_conf_size(heap_max)}\n"
                             "# sizes for this machine: neo4j-admin server memory-recommendation",
                         horizon="3_6_months", area="configuration"))
    if not settings.get("server.memory.pagecache.size"):
        out.append(issue("pagecache_auto", "info", "Page cache is not sized", "ذاكرة الصفحات غير محددة الحجم",
                         "Without an explicit size Neo4j guesses; the graph store should fit in the page cache to avoid disk reads.",
                         "دون حجم صريح يُخمّن Neo4j؛ ينبغي أن يتسع مخزن الرسم في ذاكرة الصفحات لتجنب القراءة من القرص.",
                         "Size it to the store size plus growth.", "اضبطه بحجم المخزن مع هامش للنمو.",
                         fix="neo4j-admin server memory-recommendation   # then set server.memory.pagecache.size in neo4j.conf",
                         horizon="3_6_months", area="configuration"))
    retention = str(settings.get("db.tx_log.rotation.retention_policy") or "")
    if retention.lower() in ("true", "keep_all"):
        out.append(issue("txlog_keep_all", "warning", "Transaction logs are kept forever", "سجلات المعاملات محفوظة للأبد",
                         "db.tx_log.rotation.retention_policy keeps every log file, so the disk fills over time.",
                         "db.tx_log.rotation.retention_policy يحتفظ بكل ملفات السجل فيمتلئ القرص مع الوقت.",
                         "Keep a bounded window long enough for your backups.", "احتفظ بنافذة محددة تكفي للنسخ الاحتياطي.",
                         fix="# neo4j.conf\ndb.tx_log.rotation.retention_policy=2 days 2G", horizon="1_3_months", area="capacity"))
    try:
        users = [dict(r) for r in s.run("SHOW USERS")]
    except Exception:  # noqa: BLE001 - needs admin rights
        users = []
    if users and len(users) == 1 and users[0].get("user") == "neo4j":
        out.append(issue("shared_superuser", "info", "Everything uses the built-in neo4j account", "كل شيء يستخدم الحساب المدمج neo4j",
                         "Only the built-in administrator exists, so every application connects with full rights and actions cannot be told apart.",
                         "لا يوجد سوى المسؤول المدمج، فيتصل كل تطبيق بصلاحيات كاملة ولا يمكن تمييز الأفعال.",
                         "Create one user per application (and give read-only roles where the edition allows it).",
                         "أنشئ مستخدمًا لكل تطبيق (مع أدوار للقراءة فقط حيث يسمح الإصدار).",
                         fix="CREATE USER app_reader SET PASSWORD $password CHANGE NOT REQUIRED;\n// Enterprise: GRANT ROLE reader TO app_reader;",
                         horizon="3_6_months", area="security"))
    indexes = [dict(r) for r in s.run(
        "SHOW INDEXES YIELD name, type, state, labelsOrTypes, properties, readCount, owningConstraint "
        "RETURN name, type, state, labelsOrTypes, properties, readCount, owningConstraint")]
    indexed = {(lab, p) for i in indexes if i["state"] == "ONLINE" for lab in (i["labelsOrTypes"] or []) for p in (i["properties"] or [])[:1]}
    failed = [i for i in indexes if i["state"] == "FAILED"]
    if failed:
        out.append(issue("index_failed", "critical", f"{len(failed)} index(es) failed", f"فشل {len(failed)} فهرس",
                         "Failed: " + ", ".join(i["name"] for i in failed) + ". Queries that relied on them now scan.",
                         "الفهارس الفاشلة: " + "، ".join(i["name"] for i in failed) + ". الاستعلامات المعتمدة عليها تفحص الآن كل شيء.",
                         "Drop and recreate each one; check debug.log for the cause.", "احذف كل واحد وأعد إنشاءه؛ افحص debug.log لمعرفة السبب.",
                         fix="\n".join(f"DROP INDEX `{i['name']}`;  // then recreate it with its original definition" for i in failed),
                         area="performance"))
    unused = [i for i in indexes if i["type"] not in ("LOOKUP",) and not i.get("owningConstraint")
              and i["state"] == "ONLINE" and not i.get("readCount")]
    if unused:
        out.append(issue("index_unused", "info", f"{len(unused)} index(es) never read", f"{len(unused)} فهرس لم يُقرأ قط",
                         "Not used since statistics started: " + ", ".join(i["name"] for i in unused[:15]) + ". Every write still pays to maintain them.",
                         "غير مستخدمة منذ بدء الإحصاءات: " + "، ".join(i["name"] for i in unused[:15]) + ". كل كتابة تتحمل كلفة تحديثها.",
                         "Confirm over a full business cycle, then drop them.", "تأكد عبر دورة عمل كاملة ثم احذفها.",
                         fix="\n".join(f"DROP INDEX `{i['name']}`;" for i in unused[:15]), horizon="3_6_months", area="performance"))
    covered = {lab for lab, _ in indexed} | {lab for i in indexes if i["state"] == "ONLINE" for lab in (i["labelsOrTypes"] or [])}
    bare = [(lab, n) for lab, n in labels.items() if n >= BIG_LABEL and lab not in covered]
    if bare:
        out.append(issue("label_no_index", "warning", f"{len(bare)} large label(s) have no index", f"{len(bare)} تصنيف كبير بلا فهرس",
                         "; ".join(f"{lab}: {n:,} nodes" for lab, n in bare[:10]) + ". Any lookup by property scans all of them.",
                         "؛ ".join(f"{lab}: {n:,} عقدة" for lab, n in bare[:10]) + ". أي بحث بالخاصية يفحصها كلها.",
                         "Index the property your queries look these nodes up by (usually an id).",
                         "افهرس الخاصية التي تبحث بها الاستعلامات عن هذه العقد (غالبًا المعرّف).",
                         fix="\n".join(f"CREATE INDEX {lab.lower()}_lookup IF NOT EXISTS FOR (n:{lab}) ON (n.<property>);" for lab, _ in bare[:10]),
                         horizon="1_3_months", area="performance"))
    return out, indexed


# ---------------------------------------------------------------- Memgraph
def memgraph_checks(s, labels: dict[str, int], storage_mode: str | None) -> tuple[list[dict], set[tuple[str, str]]]:
    out = []
    config = {r["name"]: r["current_value"] for r in s.run("SHOW CONFIG")}
    try:
        users = s.run("SHOW USERS").values()
    except Exception:  # noqa: BLE001 - auth module missing in some builds
        users = None
    if users == []:
        out.append(issue("auth_disabled", "warning", "No users: anyone can connect", "لا مستخدمين: أي شخص يمكنه الاتصال",
                         "Memgraph has no users defined, so authentication is off: anyone reaching the Bolt port can read and change the graph.",
                         "لا يوجد مستخدمون في Memgraph، فالمصادقة متوقفة: أي شخص يصل إلى منفذ Bolt يمكنه القراءة والتعديل.",
                         "Create an administrator, then one user per application; enter the new login here.",
                         "أنشئ مسؤولًا ثم مستخدمًا لكل تطبيق؛ وأدخل بيانات الدخول الجديدة هنا.",
                         fix="CREATE USER admin IDENTIFIED BY '<strong-password>';\n// after the first user exists, every connection must sign in",
                         area="security"))
    mode = (storage_mode or config.get("storage_mode") or "").upper()
    if mode == "IN_MEMORY_ANALYTICAL":
        out.append(issue("analytical_mode", "critical", "Analytical mode: changes are not crash-safe", "الوضع التحليلي: التغييرات غير آمنة عند التعطل",
                         "IN_MEMORY_ANALYTICAL writes no write-ahead log: everything since the last snapshot is lost if the process stops.",
                         "IN_MEMORY_ANALYTICAL لا يكتب سجلًا مسبقًا: يضيع كل شيء منذ آخر لقطة إذا توقفت العملية.",
                         "Switch back to transactional mode after bulk loading.", "ارجع إلى الوضع المعاملاتي بعد التحميل الجماعي.",
                         fix="STORAGE MODE IN_MEMORY_TRANSACTIONAL;", area="resilience"))
    if str(config.get("storage_wal_enabled", "true")).lower() == "false" and mode != "IN_MEMORY_ANALYTICAL":
        out.append(issue("wal_off", "critical", "Write-ahead log is off", "السجل المسبق متوقف",
                         "Without the WAL, every change since the last snapshot is lost on a crash.",
                         "دون السجل المسبق تضيع كل التغييرات منذ آخر لقطة عند التعطل.",
                         "Start Memgraph with --storage-wal-enabled=true.", "شغّل Memgraph مع --storage-wal-enabled=true.",
                         fix="--storage-wal-enabled=true", area="resilience"))
    interval = int(config.get("storage_snapshot_interval_sec") or 0)
    if interval == 0:
        out.append(issue("no_snapshots", "warning", "Periodic snapshots are off", "اللقطات الدورية متوقفة",
                         "Recovery has to replay the whole write-ahead log, and there is no point-in-time copy to restore from.",
                         "الاستعادة تعيد تشغيل السجل كله، ولا توجد نسخة لنقطة زمنية للاستعادة منها.",
                         "Take a snapshot every few minutes and keep several.", "خذ لقطة كل بضع دقائق واحتفظ بعدة لقطات.",
                         fix="--storage-snapshot-interval-sec=300 --storage-snapshot-retention-count=3", area="resilience"))
    try:
        replicas = [dict(r) for r in s.run("SHOW REPLICAS")]
    except Exception:  # noqa: BLE001
        replicas = []
    bad = [r for r in replicas if str(r.get("data_info") or r.get("state") or "").lower().find("invalid") >= 0
           or "behind" in str(r.get("data_info") or "").lower()]
    if bad:
        out.append(issue("replica_unhealthy", "warning", f"{len(bad)} replica(s) behind or invalid", f"{len(bad)} نسخة متأخرة أو غير صالحة",
                         "Replicas: " + ", ".join(str(r.get("name")) for r in bad) + ". A failover now would lose recent data.",
                         "النسخ: " + "، ".join(str(r.get("name")) for r in bad) + ". التحويل الآن يُفقد بيانات حديثة.",
                         "Check the network to the replica and its log; re-register it if it stays invalid.",
                         "افحص الشبكة إلى النسخة وسجلها؛ وأعد تسجيلها إن بقيت غير صالحة.", fix="SHOW REPLICAS;", area="resilience"))
    indexes = s.run("SHOW INDEX INFO").values()
    indexed = {(r[1], (r[2][0] if isinstance(r[2], list) else r[2])) for r in indexes if r[1] and r[2]}
    covered = {r[1] for r in indexes if r[1]}
    bare = [(lab, n) for lab, n in labels.items() if n >= BIG_LABEL and lab not in covered]
    if bare:
        out.append(issue("label_no_index", "warning", f"{len(bare)} large label(s) have no index", f"{len(bare)} تصنيف كبير بلا فهرس",
                         "; ".join(f"{lab}: {n:,} nodes" for lab, n in bare[:10]) + ". Lookups by property scan all of them.",
                         "؛ ".join(f"{lab}: {n:,} عقدة" for lab, n in bare[:10]) + ". البحث بالخاصية يفحصها كلها.",
                         "Create a label+property index on the property used for lookups.", "أنشئ فهرس تصنيف+خاصية على خاصية البحث.",
                         fix="\n".join(f"CREATE INDEX ON :{lab}(<property>);" for lab, _ in bare[:10]),
                         horizon="1_3_months", area="performance"))
    return out, indexed


def query_issue(rows: list[dict]) -> list[dict]:
    """One finding when sampled queries show problem patterns."""
    flagged = [r for r in rows if any(a["severity"] == "warning" for a in r["advice"])]
    if not flagged:
        return []
    top = flagged[0]
    return [issue("query_patterns", "warning", f"{len(flagged)} running query shape(s) have problem patterns",
                  f"{len(flagged)} من أشكال الاستعلامات الجارية بها أنماط مشكلة",
                  "Example: " + top["text"][:300] + " - " + ", ".join(a["title"]["en"] for a in top["advice"]),
                  "مثال: " + top["text"][:300] + " - " + "، ".join(a["title"]["ar"] for a in top["advice"]),
                  top["advice"][0]["fix"]["en"], top["advice"][0]["fix"]["ar"], horizon="query_analysis", area="queries")]
