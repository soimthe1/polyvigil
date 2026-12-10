"""MongoDB DBA checks, benchmarked against what SQL Server gets: security, resilience (replica set, oplog
window, write concern), configuration (version support, feature compatibility, profiler), per-collection
capacity and index health (unused, redundant, missing - with the CREATE INDEX equivalent), and query
analysis from the profiler (system.profile) or, when it is off, from operations seen running.

Every finding carries a ready-to-run mongosh command. Pure functions take data the probe already read,
so they are testable without a server; the `read_*` helpers do the reading."""
from __future__ import annotations

import datetime as dt
import json
import re

from engine.telemetry.probes import issue

MAX_COLLECTIONS = 60            # inventory rows (biggest first)
SCAN_DOCS = 10_000              # collections this big that are scanned whole need an index
EXAMINE_RATIO = 100             # documents read per document returned: index not selective enough
SLOW_MS = 1000
BIG_SKIP = 10_000
RECLAIM_MIN_BYTES = 256 * 1024 ** 2
UNUSED_MIN_DAYS = 7             # index usage counters restart with the server; judge only after a week
OPLOG_WARN_H, OPLOG_CRIT_H = 24, 8
# End of support (MongoDB lifecycle). ponytail: static table, update when MongoDB publishes new dates.
EOL = {"4.2": "2023-04-30", "4.4": "2024-02-29", "5.0": "2024-10-31", "6.0": "2025-07-31", "7.0": "2027-08-31"}
_SYSTEM_DBS = {"admin", "local", "config"}


def _q(name: str) -> str:
    """mongosh-safe collection accessor."""
    return f'db.getCollection("{name}")'


# ------------------------------------------------------------------ security / resilience / configuration

def security(opts: dict, users: list[dict] | None) -> list[dict]:
    """opts = getCmdLineOpts().parsed. users = admin usersInfo (None when the monitor may not read it)."""
    out = []
    sec, net = opts.get("security") or {}, opts.get("net") or {}
    auth_on = sec.get("authorization") == "enabled" or bool(sec.get("keyFile")) or bool(sec.get("clusterAuthMode") == "x509")
    exposed = net.get("bindIpAll") or "0.0.0.0" in str(net.get("bindIp", "")) or "::" in str(net.get("bindIp", ""))
    if not auth_on:
        out.append(issue(
            "no_auth", "critical" if exposed else "warning", "Access control is off", "التحكم في الوصول متوقف",
            ("Anyone who can reach the port can read, change or delete every database"
             + (" - and the server listens on every network interface. Open MongoDB servers are the most common target of ransom wipes." if exposed else ".")),
            ("أي شخص يصل إلى المنفذ يمكنه قراءة كل قواعد البيانات أو تغييرها أو حذفها"
             + (" - والخادم يستمع على كل واجهات الشبكة. خوادم MongoDB المفتوحة هي الهدف الأشهر لهجمات الفدية." if exposed else ".")),
            "Create an admin user, then turn on authorization and restart; give applications their own least-privilege users.",
            "أنشئ مستخدمًا إداريًا ثم فعّل authorization وأعد التشغيل؛ وامنح التطبيقات مستخدمين بأقل الصلاحيات.",
            fix=('use admin\ndb.createUser({user: "dbaAdmin", pwd: passwordPrompt(), roles: ["root"]})\n'
                 '// mongod.conf, then restart (replica sets also need security.keyFile on every member):\n'
                 '// security:\n//   authorization: enabled'),
            area="security"))
    if users:
        roots = [u["user"] for u in users if any(r.get("role") in ("root", "__system") for r in u.get("roles", []))]
        if len(roots) > 2:
            out.append(issue("many_superusers", "info", f"{len(roots)} users have full control (root)",
                             f"{len(roots)} مستخدمين لديهم تحكم كامل (root)",
                             "root users: " + ", ".join(roots[:15]) + ". Every one is a way to destroy all data.",
                             "مستخدمو root: " + "، ".join(roots[:15]) + ". كل واحد منهم طريق لتدمير كل البيانات.",
                             "Keep two break-glass admins; give everyone else roles scoped to their databases.",
                             "احتفظ بمسؤولَين للطوارئ؛ وامنح الباقين أدوارًا محصورة بقواعدهم.",
                             fix="use admin\n" + "\n".join(f'db.revokeRolesFromUser("{u}", ["root"])  // then grant scoped roles'
                                                           for u in roots[2:15]),
                             horizon="1_3_months", area="security", value=len(roots)))
    return out


def resilience(rs: dict | None, oplog_window_h: float | None, default_wc: dict | None) -> list[dict]:
    """rs = replSetGetStatus (None = standalone)."""
    out = []
    if rs is None:
        return [issue("standalone", "warning", "No replica set: one server, no failover", "لا توجد مجموعة نسخ: خادم واحد بلا تجاوز للأعطال",
                      "If this server or its disk fails the data is offline until restored from backup, and there is no oplog "
                      "for point-in-time recovery or zero-downtime upgrades.",
                      "عند تعطل الخادم أو قرصه تتوقف البيانات حتى الاستعادة من نسخة احتياطية، ولا يوجد oplog للاستعادة إلى لحظة "
                      "محددة أو للترقية دون توقف.",
                      "Run it as a 3-member replica set (two can be small; one may be in another site).",
                      "شغّله كمجموعة نسخ من 3 أعضاء (اثنان يمكن أن يكونا صغيرين؛ وأحدهما في موقع آخر).",
                      fix='// mongod.conf on each of 3 servers:\n// replication:\n//   replSetName: rs0\n'
                          'rs.initiate({_id: "rs0", members: [{_id: 0, host: "db1:27017"}, {_id: 1, host: "db2:27017"}, {_id: 2, host: "db3:27017"}]})',
                      area="resilience")]
    members = rs.get("members", [])
    voting = [m for m in members if m.get("stateStr") != "ARBITER"]
    if len(members) == 1:
        out.append(issue("single_member", "warning", "Replica set has only one member", "مجموعة النسخ بعضو واحد فقط",
                         "There is an oplog, but no second copy: a failed server or disk means downtime and data loss since the last backup.",
                         "يوجد oplog لكن لا نسخة ثانية: تعطل الخادم أو القرص يعني توقفًا وفقدان البيانات منذ آخر نسخة احتياطية.",
                         "Add two members so the set can elect a new primary on its own.",
                         "أضف عضوين لتتمكن المجموعة من انتخاب أساسي جديد تلقائيًا.",
                         fix='rs.add("db2:27017")\nrs.add("db3:27017")', area="resilience"))
    if any(m.get("stateStr") == "ARBITER" for m in members) and len(voting) <= 2:
        out.append(issue("arbiter", "info", "Replica set relies on an arbiter", "مجموعة النسخ تعتمد على حَكَم",
                         "With one data member down, majority writes stall and the remaining copy is the only one.",
                         "عند توقف عضو بيانات تتعطل كتابات الأغلبية وتبقى نسخة واحدة فقط.",
                         "Replace the arbiter with a data-bearing secondary.", "استبدل الحَكَم بعضو ثانوي يحمل البيانات.",
                         fix='rs.add("db3:27017")\nrs.remove("<arbiter-host>:27017")', horizon="1_3_months", area="resilience"))
    if oplog_window_h is not None and oplog_window_h < OPLOG_WARN_H:
        out.append(issue("oplog_window", "critical" if oplog_window_h < OPLOG_CRIT_H else "warning",
                         f"Oplog covers only {oplog_window_h:.1f} hours", f"سجل oplog يغطي {oplog_window_h:.1f} ساعة فقط",
                         "A secondary offline longer than this needs a full resync, and point-in-time restore cannot reach further back.",
                         "العضو الثانوي الذي يغيب أطول من ذلك يحتاج إلى مزامنة كاملة، والاستعادة إلى لحظة محددة لا تتجاوز هذه المدة.",
                         "Grow the oplog so it holds at least 24-72 hours of writes.",
                         "كبّر oplog ليتسع لكتابات 24-72 ساعة على الأقل.",
                         fix="// size in MB, run on every member (no restart needed):\ndb.adminCommand({replSetResizeOplog: 1, size: 51200})",
                         area="resilience", value=round(oplog_window_h, 1)))
    w = ((default_wc or {}).get("defaultWriteConcern") or {}).get("w")
    if w is not None and w != "majority" and len(voting) > 1:
        out.append(issue("write_concern", "info", f"Default write concern is w:{w}", f"مستوى تأكيد الكتابة الافتراضي w:{w}",
                         "Writes are confirmed before a majority has them: on failover, acknowledged writes can be rolled back.",
                         "تُؤكَّد الكتابات قبل وصولها إلى الأغلبية: عند تجاوز العطل قد تُلغى كتابات مؤكدة.",
                         "Use majority as the cluster-wide default.", "استخدم majority افتراضيًا على مستوى العنقود.",
                         fix='db.adminCommand({setDefaultRWConcern: 1, defaultWriteConcern: {w: "majority"}})',
                         horizon="1_3_months", area="resilience"))
    return out


def configuration(version: str, fcv: str | None, profiled_dbs: dict[str, int], today: dt.date | None = None) -> list[dict]:
    out, today = [], today or dt.date.today()
    major = ".".join(version.split(".")[:2])
    end = EOL.get(major)
    if end and today > dt.date.fromisoformat(end):
        out.append(issue("eol_version", "warning", f"MongoDB {major} is out of support", f"إصدار MongoDB {major} خارج الدعم",
                         f"Security fixes for {major} ended on {end}. Known vulnerabilities stay open.",
                         f"انتهت إصلاحات الأمان لـ {major} في {end}. الثغرات المعروفة تبقى مفتوحة.",
                         "Plan the upgrade one major version at a time (rolling, secondaries first).",
                         "خطط للترقية إصدارًا رئيسيًا واحدًا كل مرة (تدريجيًا، الثانويات أولًا).",
                         fix="// rolling upgrade: upgrade each secondary, then rs.stepDown() on the primary and upgrade it,\n"
                             "// then raise the compatibility version:\ndb.adminCommand({setFeatureCompatibilityVersion: \"<new>\", confirm: true})",
                         horizon="1_3_months", area="configuration"))
    if fcv and fcv != major:
        out.append(issue("fcv_behind", "info", f"Feature compatibility is {fcv}, server is {major}",
                         f"توافق الميزات {fcv} بينما الخادم {major}",
                         "An upgrade was not finished: newer features and some performance improvements stay off.",
                         "لم تكتمل ترقية: الميزات الأحدث وبعض تحسينات الأداء تبقى متوقفة.",
                         "Once the upgrade is confirmed stable, raise it.", "بعد التأكد من استقرار الترقية، ارفعه.",
                         fix=f'db.adminCommand({{setFeatureCompatibilityVersion: "{major}", confirm: true}})',
                         horizon="1_3_months", area="configuration"))
    user_dbs = {d: lvl for d, lvl in profiled_dbs.items() if d not in _SYSTEM_DBS}
    if user_dbs and not any(user_dbs.values()):
        names = sorted(user_dbs)[:10]
        out.append(issue("profiler_off", "info", "Slow operations are not recorded", "العمليات البطيئة لا تُسجَّل",
                         "The profiler is off, so Query analysis only sees operations running at the moment of each check.",
                         "أداة التحليل متوقفة، لذا يرى تحليل الاستعلامات العمليات الجارية لحظة كل فحص فقط.",
                         "Record operations slower than 100 ms (small overhead; the log is capped at 1 MB per database).",
                         "سجّل العمليات الأبطأ من 100 ms (عبء صغير؛ السجل محدود بـ 1 MB لكل قاعدة).",
                         fix="\n".join(f'db.getSiblingDB("{d}").setProfilingLevel(1, {{slowms: 100}})' for d in names),
                         horizon="1_3_months", area="configuration"))
    return out


def oplog_window_hours(first: dt.datetime | None, last: dt.datetime | None) -> float | None:
    return round((last - first).total_seconds() / 3600, 1) if first and last and last > first else None


# ------------------------------------------------------------------ collections and indexes

def _prefix_of(a: dict, b: dict) -> bool:
    ka, kb = list(a.items()), list(b.items())
    return len(ka) < len(kb) and kb[:len(ka)] == ka


def index_issues(collections: list[dict], uptime_s: float | None) -> list[dict]:
    """collections: [{name, indexes: [{name, key, ops, unique, ttl}], docs, storage_bytes, free_bytes, ...}]."""
    out, redundant, unused, reclaim, too_many = [], [], [], [], []
    judged = (uptime_s or 0) >= UNUSED_MIN_DAYS * 86400
    for c in collections:
        idx = c.get("indexes") or []
        for a in idx:
            if a["name"] == "_id_" or a.get("unique") or a.get("ttl"):
                continue
            wider = next((b for b in idx if b is not a and _prefix_of(a["key"], b["key"])), None)
            if wider:
                redundant.append((c["name"], a["name"], wider["name"]))
            elif judged and not a.get("ops"):
                unused.append((c["name"], a["name"]))
        if len(idx) > 15:
            too_many.append((c["name"], len(idx)))
        free, storage = c.get("free_bytes") or 0, c.get("storage_bytes") or 0
        if free >= RECLAIM_MIN_BYTES and storage and free / storage >= 0.5:
            reclaim.append((c["name"], free))
    if redundant:
        out.append(issue("redundant_indexes", "warning", f"{len(redundant)} redundant index(es)", f"{len(redundant)} فهرس زائد",
                         "Covered by a wider index with the same leading keys: " + "; ".join(f"{n}.{a} (inside {b})" for n, a, b in redundant[:10])
                         + ". Each one slows every write and takes cache memory for nothing.",
                         "يغطيها فهرس أوسع بنفس المفاتيح الأولى: " + "؛ ".join(f"{n}.{a} (ضمن {b})" for n, a, b in redundant[:10])
                         + ". كل واحد يبطئ كل كتابة ويستهلك ذاكرة دون فائدة.",
                         "Drop them; queries use the wider index instead. Hide first if you want a safe trial.",
                         "احذفها؛ تستخدم الاستعلامات الفهرس الأوسع. أخفها أولًا إن أردت تجربة آمنة.",
                         fix="\n".join(f'db.getSiblingDB("{n.split(".", 1)[0]}").getCollection("{n.split(".", 1)[1]}").hideIndex("{a}")  '
                                       f'// after a week without regressions: .dropIndex("{a}")' for n, a, _ in redundant[:20]),
                         horizon="3_6_months", area="performance", value=len(redundant)))
    if unused:
        out.append(issue("unused_indexes", "info", f"{len(unused)} index(es) never used", f"{len(unused)} فهرس لم يُستخدم قط",
                         f"No query used these since the server started ({UNUSED_MIN_DAYS}+ days): "
                         + ", ".join(f"{n}.{a}" for n, a in unused[:15]) + ".",
                         f"لم يستخدمها أي استعلام منذ بدء الخادم ({UNUSED_MIN_DAYS}+ أيام): " + "، ".join(f"{n}.{a}" for n, a in unused[:15]) + ".",
                         "Hide them for a business cycle (month-end, reports), then drop.",
                         "أخفها طوال دورة عمل (نهاية الشهر والتقارير) ثم احذفها.",
                         fix="\n".join(f'db.getSiblingDB("{n.split(".", 1)[0]}").getCollection("{n.split(".", 1)[1]}").hideIndex("{a}")'
                                       for n, a in unused[:20]),
                         horizon="3_6_months", area="performance", value=len(unused)))
    if too_many:
        out.append(issue("too_many_indexes", "info", "Collections with more than 15 indexes", "مجموعات بأكثر من 15 فهرسًا",
                         "; ".join(f"{n}: {k}" for n, k in too_many[:10]) + ". Writes update every index.",
                         "؛ ".join(f"{n}: {k}" for n, k in too_many[:10]) + ". كل كتابة تحدّث كل الفهارس.",
                         "Merge indexes into compound ones that serve several queries (equality, sort, range order).",
                         "ادمج الفهارس في فهارس مركبة تخدم عدة استعلامات (مساواة ثم ترتيب ثم نطاق).",
                         horizon="3_6_months", area="performance", value=len(too_many)))
    if reclaim:
        out.append(issue("reclaimable_space", "info", f"{len(reclaim)} collection(s) hold mostly empty space",
                         f"{len(reclaim)} مجموعة معظمها مساحة فارغة",
                         "; ".join(f"{n}: {b / 1024 ** 3:.1f} GiB free inside the file" for n, b in reclaim[:10])
                         + ". Space from deleted documents is reused by new ones but not returned to the disk.",
                         "؛ ".join(f"{n}: {b / 1024 ** 3:.1f} GiB فارغة داخل الملف" for n, b in reclaim[:10])
                         + ". المساحة المحذوفة تُعاد للمستندات الجديدة لكن لا تُرد إلى القرص.",
                         "Run compact in a quiet window (on secondaries first in a replica set).",
                         "شغّل compact في وقت هادئ (على الثانويات أولًا في مجموعة النسخ).",
                         fix="\n".join(f'db.getSiblingDB("{n.split(".", 1)[0]}").runCommand({{compact: "{n.split(".", 1)[1]}"}})' for n, _ in reclaim[:20]),
                         horizon="3_6_months", area="capacity", value=len(reclaim)))
    return out


# ------------------------------------------------------------------ queries

_JS = re.compile(r'"\$(where|function|accumulator)"')


def _flatten(filt: dict) -> list[tuple[str, object]]:
    out = []
    for k, v in (filt or {}).items():
        if k == "$and" and isinstance(v, list):
            for part in v:
                out += _flatten(part)
        elif not k.startswith("$"):
            out.append((k, v))
    return out


def suggest_index(filt: dict, sort: dict | None) -> dict | None:
    """Equality, Sort, Range: the compound index MongoDB recommends for this filter and sort."""
    eq, rng = [], []
    for field, value in _flatten(filt):
        if isinstance(value, dict) and any(str(op).startswith("$") for op in value):
            ops = set(value)
            if ops & {"$eq", "$in"}:
                eq.append(field)
            elif ops & {"$gt", "$gte", "$lt", "$lte"}:
                rng.append(field)
            elif "$regex" in ops and str(value["$regex"]).startswith("^"):
                rng.append(field)
        elif not isinstance(value, (dict, list)) and not hasattr(value, "pattern"):
            eq.append(field)
        elif hasattr(value, "pattern") and str(value.pattern).startswith("^"):
            rng.append(field)
    key: dict[str, int] = {f: 1 for f in eq}
    for f, d in (sort or {}).items():
        key.setdefault(f, 1 if d in (1, "1", "asc") else -1)
    for f in rng:
        key.setdefault(f, 1)
    return key or None


def _blank(value):
    """Values out, structure in: the query's shape."""
    if isinstance(value, dict):
        return {k: _blank(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_blank(v) for v in value[:3]]
    return "?"


def _text(value) -> str:
    return json.dumps(value, default=str, separators=(", ", ": "))


def describe(op: str, ns: str, cmd: dict) -> tuple[str, dict, dict | None]:
    """(shape text, filter, sort) for one profiled operation."""
    if "pipeline" in cmd:
        stages = cmd.get("pipeline") or []
        first = stages[0].get("$match", {}) if stages and "$match" in stages[0] else {}
        sort = stages[1]["$sort"] if first and len(stages) > 1 and "$sort" in stages[1] else None  # later sorts see computed fields
        names = " > ".join(next(iter(s)) for s in stages[:6])
        return f"aggregate {ns} [{names}] match {_text(_blank(first))}", first, sort
    if op == "insert":
        return f"insert {ns}", {}, None
    if "q" in cmd:
        return f"{op} {ns} {_text(_blank(cmd.get('q') or {}))}", cmd.get("q") or {}, None
    filt = cmd.get("filter") or cmd.get("query") or {}
    text = f"{op} {ns} {_text(_blank(filt))}"
    if cmd.get("sort"):
        text += f" sort {_text(cmd['sort'])}"
    if cmd.get("skip"):
        text += " skip ?"
    return text, filt, cmd.get("sort")


_ADVICE = {
    "collscan": ("warning", "Reads the whole collection", "يقرأ المجموعة كاملة",
                 "No index serves this filter, so every document is read. Create the suggested index.",
                 "لا يوجد فهرس يخدم هذا الشرط فتُقرأ كل المستندات. أنشئ الفهرس المقترح."),
    "low_selectivity": ("warning", "Index not selective", "الفهرس غير انتقائي",
                        "Reads far more documents than it returns: the index's first field matches too much. Put the most selective equality field first, or add the filtered fields to the index.",
                        "يقرأ مستندات أكثر بكثير مما يعيد: الحقل الأول في الفهرس يطابق كثيرًا. ضع حقل المساواة الأكثر انتقائية أولًا أو أضف حقول الشرط إلى الفهرس."),
    "memory_sort": ("info", "Sorts in memory", "يرتب في الذاكرة",
                    "Results are sorted after reading. Add the sort fields to the index (equality, then sort, then range).",
                    "تُرتب النتائج بعد القراءة. أضف حقول الترتيب إلى الفهرس (مساواة ثم ترتيب ثم نطاق)."),
    "disk_spill": ("warning", "Spills to disk", "يكتب إلى القرص",
                   "The sort or group did not fit in memory and wrote temporary files. Filter earlier ($match first) or index the sort.",
                   "لم يتسع الترتيب أو التجميع في الذاكرة فكتب ملفات مؤقتة. رشّح أبكر ($match أولًا) أو افهرس الترتيب."),
    "regex": ("warning", "Unanchored regular expression", "تعبير نمطي غير مثبت",
              "A pattern not starting with ^ cannot use an index range and checks every key. Anchor it, or use a text/Atlas search index.",
              "النمط الذي لا يبدأ بـ ^ لا يستخدم نطاق الفهرس ويفحص كل مفتاح. ثبّته أو استخدم فهرس نص."),
    "big_skip": ("warning", "Large skip", "تخطٍّ كبير",
                 "skip still reads every skipped document. Page by range instead: {_id: {$gt: lastSeenId}} with limit.",
                 "التخطي يقرأ كل المستندات المتخطاة. استخدم الترقيم بالنطاق: {_id: {$gt: lastSeenId}} مع limit."),
    "javascript": ("warning", "Server-side JavaScript", "JavaScript على الخادم",
                   "$where / $function run JavaScript per document: slow and cannot use indexes. Rewrite with query operators or $expr.",
                   "‏$where و$function تشغّل JavaScript لكل مستند: بطيئة ولا تستخدم الفهارس. أعد كتابتها بعوامل الاستعلام أو $expr."),
    "negation": ("info", "Negation filter", "شرط نفي",
                 "$ne / $nin match most of the index, so it barely narrows the read. Filter on the values you want instead.",
                 "‏$ne و$nin تطابق معظم الفهرس فلا تضيّق القراءة. رشّح على القيم المطلوبة بدلًا من ذلك."),
    "slow": ("warning", "Slow", "بطيء", "Took over a second. Check the plan with .explain(\"executionStats\").",
             "استغرق أكثر من ثانية. افحص الخطة عبر .explain(\"executionStats\")."),
}


def advise(op_doc: dict) -> list[dict]:
    cmd = op_doc.get("command") or {}
    plan = op_doc.get("planSummary") or ""
    examined, returned = op_doc.get("docsExamined") or 0, op_doc.get("nreturned") or op_doc.get("nMatched") or 0
    raw = _text(cmd)
    keys = []
    if plan.startswith("COLLSCAN") and examined >= 1000:
        keys.append("collscan")
    elif "IXSCAN" in plan and examined >= 1000 and examined / max(returned, 1) >= EXAMINE_RATIO:
        keys.append("low_selectivity")
    if op_doc.get("hasSortStage"):
        keys.append("memory_sort")
    if op_doc.get("usedDisk"):
        keys.append("disk_spill")
    if re.search(r'"\$regex": "(?!\^)', raw) or re.search(r'"pattern": "(?!\^)', raw):
        keys.append("regex")
    if (cmd.get("skip") or 0) >= BIG_SKIP:
        keys.append("big_skip")
    if _JS.search(raw):
        keys.append("javascript")
    if '"$ne"' in raw or '"$nin"' in raw:
        keys.append("negation")
    if (op_doc.get("millis") or op_doc.get("ms") or 0) >= SLOW_MS:
        keys.append("slow")
    return [{"key": k, "severity": _ADVICE[k][0], "title": {"en": _ADVICE[k][1], "ar": _ADVICE[k][2]},
             "fix": {"en": _ADVICE[k][3], "ar": _ADVICE[k][4]}} for k in dict.fromkeys(keys)]


def _is_app_op(doc: dict) -> bool:
    cmd = doc.get("command") or {}
    ns = doc.get("ns") or ""
    if not ns or ns.split(".", 1)[0] in _SYSTEM_DBS or ".system." in ns or ns.endswith(".$cmd"):
        return False
    stages = cmd.get("pipeline") or []
    if stages and isinstance(stages[0], dict) and next(iter(stages[0]), "") in ("$collStats", "$indexStats", "$currentOp"):
        return False  # monitoring tools
    return doc.get("op") in ("query", "update", "remove", "getmore", "insert") or "aggregate" in cmd or "pipeline" in cmd


def profile_rows(docs: list[dict]) -> tuple[list[dict], dict[str, dict]]:
    """Profiler entries -> Query analysis rows grouped by shape (runs, avg/max ms, documents read per
    returned, plan, advice, suggested index) + the best index suggestion per collection."""
    rows: dict[str, dict] = {}
    for d in docs:
        if not _is_app_op(d):
            continue
        cmd = (d.get("originatingCommand") if d.get("op") == "getmore" else None) or d.get("command") or {}
        text, filt, sort = describe(d.get("op", "query"), d["ns"], cmd)
        r = rows.setdefault(text, {"text": text, "ns": d["ns"], "runs": 0, "failed": 0, "avg_ms": None, "max_ms": None,
                                   "memory_bytes": None, "at": None, "plan": d.get("planSummary"), "examined": 0,
                                   "returned": 0, "advice": [], "index": None})
        ms = float(d.get("millis") or 0)
        r["runs"] += 1
        r["avg_ms"] = ms if r["avg_ms"] is None else round((r["avg_ms"] * (r["runs"] - 1) + ms) / r["runs"], 1)
        r["max_ms"] = max(r["max_ms"] or 0, ms)
        r["examined"] += d.get("docsExamined") or 0
        r["returned"] += d.get("nreturned") or d.get("nMatched") or 0
        r["failed"] += 1 if d.get("errMsg") or d.get("ok") == 0 else 0
        ts = d.get("ts")
        r["at"] = max(r["at"] or "", ts.isoformat() if hasattr(ts, "isoformat") else str(ts or ""))
        for a in advise(d):
            if a["key"] not in {x["key"] for x in r["advice"]}:
                r["advice"].append(a)
        if any(a["key"] in ("collscan", "low_selectivity", "memory_sort") for a in r["advice"]) and not r["index"]:
            r["index"] = suggest_index(filt, sort)
            if r["index"]:
                db, coll = d["ns"].split(".", 1)
                r["index_cmd"] = f'db.getSiblingDB("{db}").getCollection("{coll}").createIndex({_text(r["index"]).replace(chr(34), "")})'
    out = sorted(rows.values(), key=lambda r: (-(r["avg_ms"] or 0) * r["runs"], -(r["max_ms"] or 0)))
    suggestions: dict[str, list[dict]] = {}
    for r in out:  # heaviest first
        if not r["index"]:
            continue
        picked = suggestions.setdefault(r["ns"], [])
        new = list(r["index"])  # field order decides; one index serves a sort either way (read backwards)
        same = next((p for p in picked if list(p["key"])[:len(new)] == new or new[:len(p["key"])] == list(p["key"])), None)
        if same:
            if len(new) > len(same["key"]):
                same["key"] = r["index"]
            same["shapes"].append(r["text"])
            continue
        if len(picked) < 3:
            picked.append({"key": r["index"], "shapes": [r["text"]], "runs": r["runs"], "avg_ms": r["avg_ms"],
                           "examined": r["examined"] // max(r["runs"], 1), "returned": r["returned"] // max(r["runs"], 1)})
    return out, suggestions


def live_rows(ops: list[dict]) -> list[dict]:
    """currentOp entries (profiler off) -> samples for the runner to merge over 24 h."""
    out = []
    for o in ops:
        doc = {"op": o.get("op"), "ns": o.get("ns"), "command": o.get("command") or {}, "planSummary": o.get("planSummary"),
               "millis": (o.get("microsecs_running") or 0) / 1000}
        if not _is_app_op(doc):
            continue
        text, _, _ = describe(doc["op"], doc["ns"], doc["command"])
        out.append({"text": text, "ms": round(doc["millis"], 1), "advice": advise(doc)})
    return out


def missing_index_issues(suggestions: dict[str, list[dict]], collections: dict[str, dict]) -> list[dict]:
    """One finding per collection whose heavy query shapes lack an index: the createIndex lines to run
    (equality, sort, range), up to three per collection, the heaviest first."""
    out = []
    for ns, picks in suggestions.items():
        db, coll = ns.split(".", 1)
        info = collections.get(ns) or {}
        existing = [list(i["key"]) for i in info.get("indexes") or []]
        todo = [p for p in picks if not any(k[:len(p["key"])] == list(p["key"]) for k in existing)]
        if not todo:
            continue  # indexes with these leading keys exist already
        top = todo[0]
        heavy = (info.get("docs") or 0) >= SCAN_DOCS or top["avg_ms"] >= 100
        lines = "\n".join(f'db.getSiblingDB("{db}").getCollection("{coll}").createIndex({_text(p["key"]).replace(chr(34), "")})'
                          f'  // serves: {p["shapes"][0][:120]}' for p in todo)
        out.append(issue(
            f"missing_index:{ns}", "warning" if heavy else "info",
            f"{len(todo)} missing index(es) on {ns}", f"{len(todo)} فهرس ناقص على {ns}",
            f"Heaviest query shape: {top['shapes'][0][:240]} - ran {top['runs']}x, {top['avg_ms']:.0f} ms average, reading about "
            f"{top['examined']:,} documents to return {top['returned']:,}.",
            f"أثقل شكل استعلام: {top['shapes'][0][:240]} - نُفّذ {top['runs']} مرة بمتوسط {top['avg_ms']:.0f} ms ويقرأ نحو "
            f"{top['examined']:,} مستندًا ليعيد {top['returned']:,}.",
            "Create these indexes (equality fields, then sort, then range). Build in a quiet window; on a replica set each builds on all members.",
            "أنشئ هذه الفهارس (حقول المساواة ثم الترتيب ثم النطاق). ابنها في وقت هادئ؛ في مجموعة النسخ يُبنى كل منها على كل الأعضاء.",
            fix=lines, horizon="query_analysis", area="queries", value=top["avg_ms"]))
    return out


def query_issue(rows: list[dict]) -> list[dict]:
    flagged = [r for r in rows if any(a["severity"] == "warning" for a in r["advice"])]
    if not flagged:
        return []
    top = flagged[0]
    return [issue("query_patterns", "warning", f"{len(flagged)} query shape(s) have problem patterns",
                  f"{len(flagged)} من أشكال الاستعلامات بها أنماط مشكلة",
                  "Heaviest: " + top["text"][:300] + " - " + ", ".join(a["title"]["en"] for a in top["advice"]),
                  "الأثقل: " + top["text"][:300] + " - " + "، ".join(a["title"]["ar"] for a in top["advice"]),
                  top["advice"][0]["fix"]["en"], top["advice"][0]["fix"]["ar"], horizon="query_analysis", area="queries",
                  value=len(flagged))]


# ------------------------------------------------------------------ reading (needs a live client)

def read_collections(client, db_names: list[str]) -> list[dict]:
    """Biggest collections first: size, storage, free space, indexes and their use, collection scans."""
    out = []
    for name in db_names:
        if name in _SYSTEM_DBS:
            continue
        db = client[name]
        try:
            colls = [c["name"] for c in db.list_collections(filter={"type": "collection"})
                     if not c["name"].startswith("system.")]
        except Exception:  # noqa: BLE001 - no listCollections right on this database
            continue
        for cname in colls:
            try:
                st = next(db[cname].aggregate([{"$collStats": {"storageStats": {}, "queryExecStats": {}}}]), {})
                idx = list(db[cname].aggregate([{"$indexStats": {}}]))
            except Exception:  # noqa: BLE001 - views, time series buckets, missing rights
                continue
            ss = st.get("storageStats") or {}
            qs = ((st.get("queryExecStats") or {}).get("collectionScans") or {})
            out.append({
                "name": f"{name}.{cname}", "docs": ss.get("count"), "size_bytes": ss.get("size"),
                "storage_bytes": ss.get("storageSize"), "index_bytes": ss.get("totalIndexSize"),
                "free_bytes": ss.get("freeStorageSize"), "avg_doc_bytes": ss.get("avgObjSize"),
                "index_count": ss.get("nindexes") or len(idx),
                "_collection_scans": int(qs.get("nonTailable") or qs.get("total") or 0) if qs else None,
                "indexes": [{"name": i["name"], "key": dict(i["key"]), "ops": int((i.get("accesses") or {}).get("ops") or 0),
                             "unique": bool((i.get("spec") or {}).get("unique")),
                             "ttl": "expireAfterSeconds" in (i.get("spec") or {})} for i in idx],
            })
    out.sort(key=lambda r: -(r["storage_bytes"] or 0))
    return out[:MAX_COLLECTIONS]


def read_profile(client, db_names: list[str], since_min: int = 60, limit: int = 400) -> tuple[list[dict], dict[str, int]]:
    """Profiler entries of the last hour per database + each database's profiling level."""
    docs, levels = [], {}
    since = dt.datetime.utcnow() - dt.timedelta(minutes=since_min)
    for name in db_names:
        if name in _SYSTEM_DBS:
            continue
        try:
            levels[name] = int(client[name].command("profile", -1).get("was", 0))
        except Exception:  # noqa: BLE001
            continue
        if levels[name]:
            try:
                docs += list(client[name]["system.profile"].find({"ts": {"$gte": since}}, {"execStats": 0, "locks": 0})
                             .sort("ts", -1).limit(limit))
            except Exception:  # noqa: BLE001 - no read right on system.profile
                pass
    return docs, levels


def _selftest():
    assert suggest_index({"status": "paid"}, {"total": -1}) == {"status": 1, "total": -1}
    assert suggest_index({"$and": [{"status": "new"}, {"total": {"$gt": 4}}]}, None) == {"status": 1, "total": 1}
    assert suggest_index({"email": {"$regex": "x.*"}}, None) is None
    assert [a["key"] for a in advise({"planSummary": "COLLSCAN", "docsExamined": 9000, "nreturned": 5, "hasSortStage": True,
                                      "command": {"skip": 20000}})] == ["collscan", "memory_sort", "big_skip"]
    colls = [{"name": "shop.orders", "indexes": [{"name": "_id_", "key": {"_id": 1}, "ops": 0},
                                                 {"name": "c_1", "key": {"c": 1}, "ops": 3},
                                                 {"name": "c_1_d_-1", "key": {"c": 1, "d": -1}, "ops": 0}]}]
    assert [i["key"] for i in index_issues(colls, 0)] == ["redundant_indexes"]
    assert resilience(None, None, None)[0]["key"] == "standalone"
    rows, sug = profile_rows([
        {"op": "query", "ns": "s.o", "millis": 200, "planSummary": "COLLSCAN", "docsExamined": 50000, "nreturned": 5,
         "hasSortStage": True, "command": {"find": "o", "filter": {"st": "a"}, "sort": {"t": -1}}},
        {"op": "update", "ns": "s.o", "millis": 150, "planSummary": "COLLSCAN", "docsExamined": 50000, "nMatched": 3,
         "command": {"q": {"st": "b", "t": {"$gt": 4}}}}])
    assert [p["key"] for p in sug["s.o"]] == [{"st": 1, "t": -1}], sug  # one index serves both
    fix = missing_index_issues(sug, {"s.o": {"docs": 50000, "indexes": [{"name": "_id_", "key": {"_id": 1}}]}})[0]["fix"]
    assert fix.startswith('db.getSiblingDB("s").getCollection("o").createIndex({st: 1, t: -1})'), fix
    assert not missing_index_issues(sug, {"s.o": {"indexes": [{"name": "x", "key": {"st": 1, "t": 1, "z": 1}}]}})
    print("mongodb_dba self-check ok")


if __name__ == "__main__":
    _selftest()
