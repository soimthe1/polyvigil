"""Redis / Valkey DBA checks, benchmarked against SQL Server: security (passwordless default user,
dangerous commands), persistence and backups (no persistence, stale snapshot, no replica), memory policy
(no limit, eviction policy that cannot evict), big keys, key patterns that never expire, and query
analysis from the slow log (the real slow commands, keys reduced to patterns) plus per-command totals.

Pure functions over data the probe read; each finding carries a ready-to-run redis-cli command."""
from __future__ import annotations

import re
import time

from engine.telemetry.probes import issue

SAMPLE_KEYS = 1000              # keys sampled per check for the pattern inventory
BIG_KEY_BYTES = 10 * 1024 ** 2
BIG_KEY_ITEMS = 100_000
SLOW_MS = 10
_ID = re.compile(r"^(\d+|[0-9a-f]{8,}|[0-9a-f-]{32,36})$", re.I)
_LEN_CMD = {"hash": "HLEN", "list": "LLEN", "set": "SCARD", "zset": "ZCARD", "stream": "XLEN"}


def pattern(key: str) -> str:
    """session:123 -> session:*, cache:product:9f8e... -> cache:product:*"""
    parts = re.split(r"([:._/|-])", key)
    return "".join("*" if i % 2 == 0 and _ID.match(p) else p for i, p in enumerate(parts))


def _arg(a: str) -> str:
    if a in ("0", "-1", "WITHSCORES", "LIMIT", "COUNT", "MATCH", "EX", "PX", "NX", "XX") or a.upper() == a and a.isalpha():
        return a
    return "?" if len(a) > 24 or a.lstrip("-").isdigit() else a


def shape(args: list[str]) -> str:
    """A slow-log command with its key reduced to a pattern and values blanked."""
    if not args:
        return ""
    cmd = args[0].upper()
    if cmd in ("EVAL", "EVALSHA", "FCALL", "FCALL_RO"):
        return f"{cmd} <script> {' '.join(pattern(a) for a in args[3:4])}".strip()
    out = [cmd] + ([pattern(args[1])] if len(args) > 1 else []) + [_arg(a) for a in args[2:6]]
    return " ".join(out) + (" ..." if len(args) > 6 else "")


_ADVICE = {
    "keys": ("warning", "KEYS scans every key", "KEYS يفحص كل المفاتيح",
             "KEYS blocks the whole server while it walks the keyspace. Use SCAN with MATCH and COUNT, or keep an index set of the keys you need.",
             "KEYS يوقف الخادم كله أثناء مرور كل المفاتيح. استخدم SCAN مع MATCH وCOUNT أو احتفظ بمجموعة فهرسة للمفاتيح المطلوبة."),
    "whole_collection": ("warning", "Reads a whole collection", "يقرأ مجموعة كاملة",
                         "Returns every element of a big key in one call and blocks other clients meanwhile. Page with HSCAN/SSCAN/ZSCAN or a bounded range (LRANGE key 0 99).",
                         "يعيد كل عناصر مفتاح كبير في استدعاء واحد ويوقف العملاء الآخرين. قسّم القراءة عبر HSCAN/SSCAN/ZSCAN أو نطاق محدود (LRANGE key 0 99)."),
    "flush": ("warning", "Flushes data", "يمسح البيانات",
              "FLUSHALL / FLUSHDB delete everything and block while doing it. Disable them for applications (ACL -flushall -flushdb).",
              "FLUSHALL وFLUSHDB تحذفان كل شيء وتوقفان الخادم أثناء ذلك. عطّلهما للتطبيقات (ACL -flushall -flushdb)."),
    "big_delete": ("info", "Deletes a big key in place", "يحذف مفتاحًا كبيرًا مباشرة",
                   "DEL frees a big key on the main thread. UNLINK frees it in the background.",
                   "DEL يحرر المفتاح الكبير على الخيط الرئيسي. UNLINK يحرره في الخلفية."),
    "script": ("info", "Long-running script", "برنامج نصي طويل",
               "A Lua script or function blocks every other client while it runs. Keep scripts small or split the work.",
               "البرنامج النصي أو الدالة يوقف كل العملاء أثناء التشغيل. اجعل البرامج صغيرة أو قسّم العمل."),
    "set_algebra": ("info", "Set operation on big sets", "عملية مجموعات على مجموعات كبيرة",
                    "Union / intersection cost grows with the set sizes. Precompute, or run it on a replica.",
                    "تكلفة الاتحاد والتقاطع تزيد بحجم المجموعات. احسبها مسبقًا أو شغّلها على نسخة ثانوية."),
    "sort": ("info", "SORT", "SORT", "SORT is O(N log N) on the server. Keep the data in a sorted set instead.",
             "SORT تكلفته O(N log N) على الخادم. احتفظ بالبيانات في مجموعة مرتبة بدلًا منه."),
    "slow": ("warning", "Slow command", "أمر بطيء", f"Took over {SLOW_MS} ms; Redis runs one command at a time, so every client waited.",
             f"استغرق أكثر من {SLOW_MS} ms؛ Redis ينفذ أمرًا واحدًا كل مرة فانتظر كل العملاء."),
}


def advise(args: list[str], ms: float | None = None) -> list[dict]:
    if not args:
        return []
    cmd, rest = args[0].upper(), [a.upper() for a in args[1:]]
    keys = []
    if cmd == "KEYS":
        keys.append("keys")
    if cmd in ("HGETALL", "SMEMBERS", "HKEYS", "HVALS") or \
            (cmd in ("LRANGE", "ZRANGE", "ZREVRANGE") and len(rest) >= 3 and rest[1] == "0" and rest[2] == "-1"):
        keys.append("whole_collection")
    if cmd in ("FLUSHALL", "FLUSHDB"):
        keys.append("flush")
    if cmd == "DEL" and ms and ms >= SLOW_MS:
        keys.append("big_delete")
    if cmd in ("EVAL", "EVALSHA", "FCALL", "FCALL_RO") and ms and ms >= SLOW_MS:
        keys.append("script")
    if cmd in ("SUNION", "SINTER", "SDIFF", "SUNIONSTORE", "SINTERSTORE", "ZUNIONSTORE", "ZINTERSTORE"):
        keys.append("set_algebra")
    if cmd == "SORT":
        keys.append("sort")
    if ms and ms >= SLOW_MS:
        keys.append("slow")
    return [{"key": k, "severity": _ADVICE[k][0], "title": {"en": _ADVICE[k][1], "ar": _ADVICE[k][2]},
             "fix": {"en": _ADVICE[k][3], "ar": _ADVICE[k][4]}} for k in dict.fromkeys(keys)]


def slowlog_rows(entries: list[dict]) -> list[dict]:
    """SLOWLOG entries -> Query analysis rows grouped by shape."""
    rows: dict[str, dict] = {}
    for e in entries:
        cmd = e.get("command") or b""
        args = (cmd.decode(errors="replace") if isinstance(cmd, bytes) else str(cmd)).split()
        if not args or args[0].upper() in ("SLOWLOG", "INFO", "CONFIG", "SCAN", "MEMORY", "TYPE", "TTL", "ACL"):
            continue
        ms = (e.get("duration") or 0) / 1000
        key = shape(args)
        r = rows.setdefault(key, {"text": key, "runs": 0, "failed": 0, "avg_ms": None, "max_ms": None, "memory_bytes": None,
                                  "at": None, "advice": [], "keys": []})
        r["runs"] += 1
        r["avg_ms"] = round(ms if r["avg_ms"] is None else (r["avg_ms"] * (r["runs"] - 1) + ms) / r["runs"], 1)
        r["max_ms"] = round(max(r["max_ms"] or 0, ms), 1)
        r["at"] = max(r["at"] or "", time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(e.get("start_time") or 0)))
        for a in advise(args, ms):
            if a["key"] not in {x["key"] for x in r["advice"]}:
                r["advice"].append(a)
        if len(args) > 1 and args[0].upper() != "KEYS" and not any(c in args[1] for c in "*?[")                 and args[1] not in r["keys"] and len(r["keys"]) < 5:
            r["keys"].append(args[1])
    return sorted(rows.values(), key=lambda r: -((r["avg_ms"] or 0) * r["runs"]))


def commandstat_rows(info: dict, top: int = 10) -> list[dict]:
    """INFO commandstats -> heaviest commands by total time since start (all calls, not only slow ones)."""
    rows = []
    for k, v in info.items():
        if not k.startswith("cmdstat_") or not isinstance(v, dict):
            continue
        cmd = k[8:].upper().replace("|", " ")
        if cmd.split()[0] in ("INFO", "SLOWLOG", "CONFIG", "PING", "SCAN", "MEMORY", "TYPE", "TTL", "ACL", "CLIENT", "HELLO", "AUTH"):
            continue
        rows.append({"text": f"{cmd} (all calls since start)", "runs": int(v.get("calls", 0)),
                     "failed": int(v.get("failed_calls", 0)) + int(v.get("rejected_calls", 0)),
                     "avg_ms": round(float(v.get("usec_per_call", 0)) / 1000, 3), "max_ms": None, "memory_bytes": None,
                     "at": None, "total_ms": round(float(v.get("usec", 0)) / 1000, 1),
                     "advice": advise([cmd.split()[0]], None)})
    return sorted(rows, key=lambda r: -r["total_ms"])[:top]


# ------------------------------------------------------------------ inventory

def pattern_rows(samples: list[dict], dbsize: int, used_memory: int) -> list[dict]:
    """Sampled keys -> one row per key pattern: estimated keys and memory, share with an expiry, biggest key."""
    if not samples:
        return []
    groups: dict[str, dict] = {}
    for s in samples:
        g = groups.setdefault(s["pattern"], {"name": s["pattern"], "type": s["type"], "sampled": 0, "bytes": 0, "ttl": 0,
                                             "biggest_key": None, "biggest_bytes": 0})
        g["sampled"] += 1
        g["bytes"] += s.get("bytes") or 0
        g["ttl"] += 1 if (s.get("ttl") or -1) > 0 else 0
        if (s.get("bytes") or 0) > g["biggest_bytes"]:
            g["biggest_key"], g["biggest_bytes"] = s["key"], s.get("bytes") or 0
    scale = max(dbsize, len(samples)) / len(samples)
    rows = []
    for g in groups.values():
        est_keys = round(g["sampled"] * scale)
        est_bytes = round(g["bytes"] * scale) if g["sampled"] > 1 else g["bytes"]
        rows.append({"name": g["name"], "type": g["type"], "keys": est_keys, "size_bytes": est_bytes,
                     "memory_pct": round(100 * est_bytes / used_memory, 1) if used_memory else None,
                     "with_ttl_pct": round(100 * g["ttl"] / g["sampled"], 1), "biggest_key": g["biggest_key"],
                     "biggest_bytes": g["biggest_bytes"]})
    return sorted(rows, key=lambda r: -(r["size_bytes"] or 0))[:40]


# ------------------------------------------------------------------ checks

def security(acl: list[str] | None, config: dict, info: dict, has_password: bool) -> list[dict]:
    out = []
    default = next((r for r in acl or [] if r.startswith("user default ")), None)
    open_default = (default is not None and " on " in f" {default} " and "nopass" in default) or \
                   (default is None and not has_password and not config.get("requirepass"))
    bind = str(config.get("bind", ""))
    exposed = config.get("protected-mode") == "no" or "*" in bind or "0.0.0.0" in bind
    if open_default:
        out.append(issue("no_password", "critical" if exposed else "warning", "No password: the default user is open",
                         "لا كلمة مرور: المستخدم الافتراضي مفتوح",
                         "Anyone who reaches the port can read and delete every key"
                         + (", and protected mode is off. Open Redis servers are routinely wiped or used to plant files on the host." if exposed else "."),
                         "أي شخص يصل إلى المنفذ يمكنه قراءة كل المفاتيح وحذفها"
                         + ("، والوضع المحمي متوقف. خوادم Redis المفتوحة تُمسح أو تُستخدم لزرع ملفات على الخادم." if exposed else "."),
                         "Give the default user a password (or turn it off) and create one ACL user per application.",
                         "امنح المستخدم الافتراضي كلمة مرور (أو عطّله) وأنشئ مستخدم ACL لكل تطبيق.",
                         fix="redis-cli ACL SETUSER default on '>LONG-RANDOM-SECRET'\n"
                             "redis-cli ACL SETUSER app on '>APP-SECRET' '~*' '+@all' '-@dangerous'\n"
                             "redis-cli CONFIG REWRITE   # keep it after a restart (or ACL SAVE with an aclfile)",
                         area="security"))
    users = [r for r in acl or [] if r.startswith("user ") and " on " in f" {r} "]
    risky = [r.split()[1] for r in users if ("+@all" in r or "allcommands" in r) and "-@dangerous" not in r]
    if len(risky) > 1 or (risky and not open_default):
        out.append(issue("dangerous_commands", "info", "Users can run FLUSHALL, CONFIG and DEBUG",
                         "مستخدمون يمكنهم تشغيل FLUSHALL وCONFIG وDEBUG",
                         "These users have every command: " + ", ".join(risky[:10]) + ". One mistake or leaked password erases the data or rewrites the config.",
                         "لدى هؤلاء المستخدمين كل الأوامر: " + "، ".join(risky[:10]) + ". خطأ واحد أو كلمة مرور مسربة تمحو البيانات أو تغيّر الإعدادات.",
                         "Keep one admin; remove the dangerous category from application users.",
                         "احتفظ بمسؤول واحد؛ وأزل فئة الأوامر الخطرة من مستخدمي التطبيقات.",
                         fix="\n".join(f"redis-cli ACL SETUSER {u} '-@dangerous'" for u in risky[:10] if u != "default"),
                         horizon="1_3_months", area="security"))
    return out


def resilience(info: dict, config: dict, ttl_share: float | None, now: float | None = None) -> list[dict]:
    out, now = [], now or time.time()
    save, aof = str(config.get("save", "")).strip(), config.get("appendonly") == "yes" or info.get("aof_enabled") == 1
    datastore = ttl_share is not None and ttl_share < 50   # most keys never expire: this is data, not a cache
    if not save and not aof:
        out.append(issue("no_persistence", "warning" if datastore else "info", "Nothing is written to disk",
                         "لا شيء يُكتب إلى القرص",
                         "Snapshots and the append-only file are both off: a restart or crash starts empty."
                         + (" Most keys never expire, so this looks like data, not a cache." if datastore else ""),
                         "اللقطات وملف الإلحاق متوقفان: إعادة التشغيل أو التعطل تبدأ فارغة."
                         + (" معظم المفاتيح لا تنتهي، فهي بيانات لا تخزين مؤقت." if datastore else ""),
                         "Turn on the append-only file (fsync every second) and keep hourly snapshots for backups.",
                         "فعّل ملف الإلحاق (مزامنة كل ثانية) واحتفظ بلقطات كل ساعة للنسخ الاحتياطي.",
                         fix="redis-cli CONFIG SET appendonly yes\nredis-cli CONFIG SET appendfsync everysec\n"
                             "redis-cli CONFIG SET save '3600 1 300 100'\nredis-cli CONFIG REWRITE",
                         area="resilience"))
    last = info.get("rdb_last_save_time")
    changes = info.get("rdb_changes_since_last_save") or 0
    if save and last and changes and now - last > 24 * 3600:
        days = (now - last) / 86400
        out.append(issue("stale_snapshot", "warning", f"Last snapshot is {days:.0f} days old", f"آخر لقطة عمرها {days:.0f} يوم",
                         f"{changes:,} changes since then are only in memory.", f"{changes:,} تغييرًا منذ ذلك الحين في الذاكرة فقط.",
                         "Take one now, then find out why the schedule did not run (disk space, fork failures).",
                         "خذ لقطة الآن ثم ابحث عن سبب عدم تشغيل الجدولة (مساحة القرص، فشل fork).",
                         fix="redis-cli BGSAVE\nredis-cli INFO persistence | grep -E 'rdb_last_bgsave_status|rdb_last_save_time'",
                         area="resilience", value=round(days, 1)))
    if info.get("role") == "master" and not info.get("connected_slaves") and info.get("redis_mode") != "cluster":
        out.append(issue("no_replica", "warning" if datastore else "info", "No replica: one copy of the data",
                         "لا نسخة ثانوية: نسخة واحدة من البيانات",
                         "If this server fails, clients stop and the data comes back only from the last snapshot.",
                         "عند تعطل هذا الخادم يتوقف العملاء ولا تعود البيانات إلا من آخر لقطة.",
                         "Add a replica (and Sentinel for automatic failover).", "أضف نسخة ثانوية (وSentinel للتحويل التلقائي).",
                         fix="# on the new replica server:\nredis-cli REPLICAOF <this-host> <port>\n"
                             "# then Sentinel (3 instances): sentinel monitor mymaster <this-host> <port> 2",
                         horizon="1_3_months", area="resilience"))
    if aof and config.get("appendfsync") == "no":
        out.append(issue("aof_fsync_no", "info", "Append-only file is never forced to disk", "ملف الإلحاق لا يُفرض على القرص",
                         "appendfsync no leaves flushing to the OS: a power loss can lose ~30 s of writes.",
                         "appendfsync no يترك المزامنة لنظام التشغيل: انقطاع الكهرباء قد يفقد نحو 30 ثانية من الكتابات.",
                         "Use everysec (at most one second lost).", "استخدم everysec (ثانية واحدة كحد أقصى).",
                         fix="redis-cli CONFIG SET appendfsync everysec\nredis-cli CONFIG REWRITE",
                         horizon="1_3_months", area="resilience"))
    return out


def memory_config(info: dict, config: dict, ttl_share: float | None) -> list[dict]:
    out = []
    maxmem = int(info.get("maxmemory") or 0)
    policy = config.get("maxmemory-policy") or info.get("maxmemory_policy")
    total = info.get("total_system_memory") or 0
    if not maxmem:
        suggest = f"{int(total * 0.75 / 1024 ** 2)}mb" if total else "<75% of RAM>"
        out.append(issue("no_maxmemory", "warning", "No memory limit set", "لا يوجد حد للذاكرة",
                         "Redis grows until the machine runs out of RAM; the operating system then kills it (all data in memory lost).",
                         "يكبر Redis حتى تنفد ذاكرة الجهاز؛ ثم يقتله نظام التشغيل (وتضيع كل البيانات في الذاكرة).",
                         "Set maxmemory below the machine's RAM, leaving room for snapshots (fork) and the OS.",
                         "اضبط maxmemory أقل من ذاكرة الجهاز مع ترك مساحة للقطات (fork) ونظام التشغيل.",
                         fix=f"redis-cli CONFIG SET maxmemory {suggest}\nredis-cli CONFIG SET maxmemory-policy "
                             f"{'allkeys-lru' if (ttl_share or 0) >= 50 else 'noeviction'}\nredis-cli CONFIG REWRITE",
                         area="configuration"))
    elif policy and policy.startswith("volatile-") and ttl_share is not None and ttl_share < 10:
        out.append(issue("policy_cannot_evict", "warning", f"Eviction policy {policy} has almost nothing to evict",
                         f"سياسة الإخلاء {policy} لا تجد ما تخليه تقريبًا",
                         f"Only {ttl_share:.0f}% of keys have an expiry, so when memory fills writes start failing (OOM errors).",
                         f"لدى {ttl_share:.0f}% فقط من المفاتيح مدة صلاحية، فعند امتلاء الذاكرة تبدأ الكتابات بالفشل (أخطاء OOM).",
                         "Use allkeys-lru for a cache, or add expiries to the keys that may be dropped.",
                         "استخدم allkeys-lru للتخزين المؤقت أو أضف مدة صلاحية للمفاتيح القابلة للحذف.",
                         fix="redis-cli CONFIG SET maxmemory-policy allkeys-lru\nredis-cli CONFIG REWRITE", area="configuration"))
    fork_ms = (info.get("latest_fork_usec") or 0) / 1000
    if fork_ms >= 500:
        out.append(issue("slow_fork", "info", f"Snapshots freeze Redis for {fork_ms:.0f} ms", f"اللقطات توقف Redis لمدة {fork_ms:.0f} ms",
                         "Each snapshot or AOF rewrite starts with a fork that pauses all clients.",
                         "كل لقطة أو إعادة كتابة AOF تبدأ بعملية fork توقف كل العملاء.",
                         "Disable transparent huge pages on the host and keep the dataset per instance smaller.",
                         "عطّل الصفحات الضخمة الشفافة على الخادم وقلّل حجم البيانات لكل نسخة.",
                         fix="echo never | sudo tee /sys/kernel/mm/transparent_hugepage/enabled",
                         horizon="1_3_months", area="performance", value=round(fork_ms)))
    return out


def key_issues(patterns: list[dict], big: list[dict]) -> list[dict]:
    out = []
    heavy = [b for b in big if (b.get("bytes") or 0) >= BIG_KEY_BYTES or (b.get("items") or 0) >= BIG_KEY_ITEMS]
    if heavy:
        out.append(issue("big_keys", "warning", f"{len(heavy)} very big key(s)", f"{len(heavy)} مفتاح كبير جدًا",
                         "; ".join(f"{b['key']} ({b['type']}, {b.get('items') or 0:,} items, {(b.get('bytes') or 0) / 1024 ** 2:.1f} MB)" for b in heavy[:8])
                         + ". Reading or deleting them blocks every client; in a cluster they overload one shard.",
                         "؛ ".join(f"{b['key']} ({b['type']}، {b.get('items') or 0:,} عنصر، {(b.get('bytes') or 0) / 1024 ** 2:.1f} MB)" for b in heavy[:8])
                         + ". قراءتها أو حذفها توقف كل العملاء؛ وفي العنقود تُثقل جزءًا واحدًا.",
                         "Split them into smaller keys (bucket by id or date), read them in pages, delete them with UNLINK.",
                         "قسّمها إلى مفاتيح أصغر (حسب المعرّف أو التاريخ) واقرأها على دفعات واحذفها عبر UNLINK.",
                         fix="\n".join(f"redis-cli --scan --pattern '{b['key']}' | head -1   # then read in pages:\n"
                                       f"redis-cli {'HSCAN' if b['type'] == 'hash' else 'SSCAN' if b['type'] == 'set' else 'ZSCAN' if b['type'] == 'zset' else 'LRANGE'} "
                                       f"{b['key']} {'0 99' if b['type'] == 'list' else '0 COUNT 500'}" for b in heavy[:5]),
                         horizon="1_3_months", area="performance", value=len(heavy)))
    forever = [p for p in patterns if (p.get("memory_pct") or 0) >= 20 and p.get("with_ttl_pct") == 0]
    if forever:
        out.append(issue("no_expiry_patterns", "info", "Large key groups never expire", "مجموعات مفاتيح كبيرة لا تنتهي أبدًا",
                         "; ".join(f"{p['name']}: about {p['keys']:,} keys, {p['memory_pct']:.0f}% of memory, none with an expiry" for p in forever[:6])
                         + ". If these are sessions or cache entries they will only grow.",
                         "؛ ".join(f"{p['name']}: نحو {p['keys']:,} مفتاح، {p['memory_pct']:.0f}% من الذاكرة، بلا مدة صلاحية" for p in forever[:6])
                         + ". إن كانت جلسات أو تخزينًا مؤقتًا فستكبر فقط.",
                         "Give them an expiry when they are written (SET key value EX seconds), or confirm they are permanent data.",
                         "حدد لها مدة صلاحية عند الكتابة (SET key value EX seconds) أو تأكد أنها بيانات دائمة.",
                         fix="# in the application: SET <key> <value> EX 86400\n# existing keys, in batches:\n"
                             + "\n".join(f"redis-cli --scan --pattern '{p['name']}' | xargs -n 500 -I{{}} redis-cli EXPIRE {{}} 86400"
                                         for p in forever[:3]),
                         horizon="1_3_months", area="capacity", value=len(forever)))
    return out


def query_issues(rows: list[dict], stats: list[dict]) -> list[dict]:
    out = []
    keys_calls = sum(r["runs"] for r in stats if r["text"].startswith("KEYS "))
    if keys_calls:
        out.append(issue("keys_command", "warning", f"Applications ran KEYS {keys_calls:,} times", f"شغّلت التطبيقات KEYS {keys_calls:,} مرة",
                         "KEYS walks every key and blocks the server while it does; latency for every client spikes as the dataset grows.",
                         "KEYS يمر على كل المفاتيح ويوقف الخادم أثناء ذلك؛ ويرتفع زمن الاستجابة لكل العملاء مع نمو البيانات.",
                         "Replace it with SCAN in the application, then block it for application users.",
                         "استبدله بـ SCAN في التطبيق ثم امنعه عن مستخدمي التطبيقات.",
                         fix="# application: SCAN 0 MATCH 'session:*' COUNT 1000 (repeat with the returned cursor)\n"
                             "redis-cli ACL SETUSER <app-user> '-keys'",
                         horizon="query_analysis", area="queries", value=keys_calls))
    flagged = [r for r in rows if any(a["severity"] == "warning" for a in r["advice"])]
    if flagged:
        top = flagged[0]
        out.append(issue("query_patterns", "warning", f"{len(flagged)} slow command shape(s) have problem patterns",
                         f"{len(flagged)} من أشكال الأوامر البطيئة بها أنماط مشكلة",
                         f"Heaviest: {top['text'][:200]} - {top['avg_ms']:.0f} ms average over {top['runs']} runs - "
                         + ", ".join(a["title"]["en"] for a in top["advice"]),
                         f"الأثقل: {top['text'][:200]} - متوسط {top['avg_ms']:.0f} ms في {top['runs']} تنفيذ - "
                         + "، ".join(a["title"]["ar"] for a in top["advice"]),
                         top["advice"][0]["fix"]["en"], top["advice"][0]["fix"]["ar"], horizon="query_analysis", area="queries",
                         value=len(flagged)))
    return out


# ------------------------------------------------------------------ reading

def read_samples(client, slow_keys: list[str], count: int = SAMPLE_KEYS) -> tuple[list[dict], list[dict]]:
    """SCAN a sample of keys (type, ttl, memory) + measure the keys the slow log names (their item counts)."""
    keys, cursor = [], 0
    while len(keys) < count:
        cursor, batch = client.scan(cursor=cursor, count=500)
        keys += batch
        if not cursor:
            break
    keys = keys[:count]
    pipe = client.pipeline(transaction=False)
    for k in keys:
        pipe.type(k)
        pipe.ttl(k)
        pipe.memory_usage(k, samples=5)
    raw = pipe.execute(raise_on_error=False)
    samples = []
    for i, k in enumerate(keys):
        t, ttl, mem = raw[3 * i: 3 * i + 3]
        name = k.decode(errors="replace") if isinstance(k, bytes) else str(k)
        t = t.decode() if isinstance(t, bytes) else str(t)
        samples.append({"key": name, "pattern": pattern(name), "type": t,
                        "ttl": ttl if isinstance(ttl, int) else None, "bytes": mem if isinstance(mem, int) else None})
    big = []
    for name in dict.fromkeys(slow_keys):
        try:
            t = client.type(name)
            t = t.decode() if isinstance(t, bytes) else str(t)
            items = client.execute_command(_LEN_CMD[t], name) if t in _LEN_CMD else None
            if t != "none":
                big.append({"key": name, "type": t, "items": items, "bytes": client.memory_usage(name, samples=5)})
        except Exception:  # noqa: BLE001 - key gone, command renamed
            continue
    return samples, big


def _selftest():
    assert pattern("session:123") == "session:*" and pattern("cache:product:9f8e7d6c5b4a") == "cache:product:*"
    assert shape(["LRANGE", "queue:events", "0", "-1"]) == "LRANGE queue:events 0 -1"
    assert shape(["SET", "session:9", "x" * 300]) == "SET session:* ?"
    assert [a["key"] for a in advise(["ZRANGE", "lb", "0", "-1", "WITHSCORES"], 38)] == ["whole_collection", "slow"]
    assert [a["key"] for a in advise(["KEYS", "s*"])] == ["keys"]
    rows = slowlog_rows([{"command": b"HGETALL report:all", "duration": 248000, "start_time": 1},
                         {"command": b"HGETALL report:all", "duration": 200000, "start_time": 2}])
    assert rows[0]["runs"] == 2 and rows[0]["max_ms"] == 248.0 and rows[0]["keys"] == ["report:all"]
    assert security(["user default on nopass ~* &* +@all"], {"protected-mode": "no"}, {}, False)[0]["severity"] == "critical"
    assert not security(["user default on #abc ~* +@all -@dangerous"], {}, {}, True)
    assert [i["key"] for i in resilience({"role": "master", "connected_slaves": 0}, {"save": "", "appendonly": "no"}, 10)] == \
        ["no_persistence", "no_replica"]
    assert memory_config({"maxmemory": 100, "maxmemory_policy": "volatile-lru"}, {}, 5)[0]["key"] == "policy_cannot_evict"
    p = pattern_rows([{"key": f"s:{i}", "pattern": "s:*", "type": "string", "ttl": -1, "bytes": 100} for i in range(10)], 1000, 100_000)
    assert p[0]["keys"] == 1000 and p[0]["memory_pct"] == 100.0 and p[0]["with_ttl_pct"] == 0
    print("redis_dba self-check ok")


if __name__ == "__main__":
    _selftest()
