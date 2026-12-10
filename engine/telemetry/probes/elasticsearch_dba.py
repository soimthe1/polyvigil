"""Elasticsearch / OpenSearch DBA checks, benchmarked against SQL Server: security, backups (snapshot
repositories, policies, age), resilience (single node, replicas that cannot be placed), shard sizing
(too many tiny shards, oversized shards, shards per node), lifecycle (dated indices nothing deletes),
mapping explosion, read-only indices after a full disk, JVM settings, and query analysis (per-index
search time + searches sampled while running, with DSL advice). Each finding carries a ready-to-run
request in Kibana Dev Tools / curl form."""
from __future__ import annotations

import datetime as dt
import json
import re

from engine.telemetry.probes import issue

TINY_SHARD_BYTES = 1024 ** 3          # under 1 GB: shard overhead dominates
BIG_SHARD_BYTES = 50 * 1024 ** 3      # over 50 GB: slow recovery and relocation
SHARDS_PER_NODE_WARN = 600            # cluster.max_shards_per_node defaults to 1000
SNAPSHOT_MAX_AGE_H = 26
SLOW_INDEX_MS = 100
_DATED = re.compile(r"(19|20)\d{2}[.\-_]?(0[1-9]|1[0-2])([.\-_]?\d{2})?")


def _dev(method: str, path: str, body: dict | None = None) -> str:
    """A request as typed in Kibana Dev Tools (copy-paste ready)."""
    return f"{method} {path}" + (f"\n{json.dumps(body, indent=2)}" if body is not None else "")


OS = "opensearch"


def _ism_delete_policy(name: str, patterns: list[str], age: str, rollover: dict | None = None) -> dict:
    """OpenSearch ISM: hot (optional rollover) -> delete after `age`; ism_template attaches it to new indices."""
    return {"policy": {"description": f"delete after {age}", "default_state": "hot", "states": [
        {"name": "hot", "actions": [{"rollover": rollover}] if rollover else [],
         "transitions": [{"state_name": "delete", "conditions": {"min_index_age": age}}]},
        {"name": "delete", "actions": [{"delete": {}}], "transitions": []}],
        "ism_template": [{"index_patterns": patterns, "priority": 100}]}}


def _sm_policy(repo: str) -> str:
    return _dev("POST", "/_plugins/_sm/policies/daily", {
        "creation": {"schedule": {"cron": {"expression": "30 1 * * *", "timezone": "UTC"}}},
        "deletion": {"schedule": {"cron": {"expression": "0 3 * * *", "timezone": "UTC"}},
                     "condition": {"max_age": "30d", "min_count": 5, "max_count": 50}},
        "snapshot_config": {"repository": repo, "indices": "*"}})


def _slm_policy(repo: str) -> str:
    return _dev("PUT", "/_slm/policy/daily", {"schedule": "0 30 1 * * ?", "name": "<daily-{now/d}>",
                                              "repository": repo, "config": {"indices": ["*"]},
                                              "retention": {"expire_after": "30d", "min_count": 5, "max_count": 50}})


def group_name(index: str) -> str:
    """logs-2026.11.03 -> logs-*: dated series count as one."""
    return re.sub(r"[.\-_]?(19|20)\d{2}([.\-_]?\d{2}){0,2}.*$", "-*", index) if _DATED.search(index) else index


def _user(indices: list[dict]) -> list[dict]:
    return [i for i in indices if not i["index"].startswith(".")]


# ------------------------------------------------------------------ security / resilience

def security(open_without_auth: bool, flavor: str = "elasticsearch") -> list[dict]:
    if not open_without_auth:
        return []
    fix = ("# opensearch.yml on every node, then a rolling restart (certificates first: see the security plugin docs):\n"
           "plugins.security.disabled: false\nplugins.security.ssl.http.enabled: true\n"
           "# monitoring user (built-in role readall_and_monitor):\n"
           + _dev("PUT", "/_plugins/_security/api/internalusers/polyvigil",
                  {"password": "<secret>", "opendistro_security_roles": ["readall_and_monitor"]})) if flavor == OS else (
        "# elasticsearch.yml on every node, then a rolling restart:\nxpack.security.enabled: true\n"
        "xpack.security.transport.ssl.enabled: true\nxpack.security.http.ssl.enabled: true\n"
        "# then: bin/elasticsearch-reset-password -u elastic\n"
        "# monitoring user (monitor privilege):\n"
        + _dev("POST", "/_security/user/polyvigil", {"password": "<secret>", "roles": ["monitoring_user"]}))
    return [issue("no_security", "critical", "Security is off: no sign-in required", "الأمان متوقف: لا يلزم تسجيل الدخول",
                  "Anyone who reaches port 9200 can read every index, delete them, or change cluster settings.",
                  "أي شخص يصل إلى المنفذ 9200 يمكنه قراءة كل الفهارس أو حذفها أو تغيير إعدادات العنقود.",
                  "Turn security on (TLS + users), give applications least-privilege roles, then enter the monitoring user here.",
                  "فعّل الأمان (TLS ومستخدمين) وامنح التطبيقات أدوارًا بأقل الصلاحيات، ثم أدخل مستخدم المراقبة هنا.",
                  fix=fix, area="security")]


def snapshots(repos: dict | None, policies: dict | None, last_success: dt.datetime | None, now: dt.datetime,
              flavor: str = "elasticsearch") -> list[dict]:
    policy = _sm_policy if flavor == OS else _slm_policy
    if repos is None:
        return []  # not allowed to read: say nothing rather than guess
    if not repos:
        return [issue("no_snapshot_repo", "warning", "No snapshot repository: nothing is backed up", "لا يوجد مستودع لقطات: لا نسخ احتياطي",
                      "Replicas protect against a failed node, not against deleted indices, bad mappings or a lost cluster.",
                      "النسخ المتماثلة تحمي من تعطل عقدة، لا من حذف الفهارس أو أخطاء الربط أو فقدان العنقود.",
                      "Register a repository (shared filesystem or S3/MinIO) and a daily snapshot policy.",
                      "سجّل مستودعًا (نظام ملفات مشترك أو S3/MinIO) وسياسة لقطات يومية.",
                      fix=f"# {flavor}.yml: path.repo: [\"/mnt/backups\"]  (or the S3 repository with MinIO)\n"
                          + _dev("PUT", "/_snapshot/backups", {"type": "fs", "settings": {"location": "/mnt/backups"}}) + "\n\n"
                          + policy("backups"),
                      area="resilience")]
    out = []
    repo = next(iter(repos))
    if policies is not None and not policies:
        out.append(issue("no_snapshot_policy", "warning", "Snapshots are not scheduled", "اللقطات غير مجدولة",
                         f"Repository {repo} exists but no snapshot lifecycle policy takes snapshots automatically.",
                         f"المستودع {repo} موجود لكن لا توجد سياسة تأخذ اللقطات تلقائيًا.",
                         "Add a daily policy with retention.", "أضف سياسة يومية مع مدة احتفاظ.",
                         fix=policy(repo),
                         area="resilience"))
    if last_success is None or (now - last_success).total_seconds() > SNAPSHOT_MAX_AGE_H * 3600:
        age = f"{(now - last_success).total_seconds() / 3600:.0f} hours ago" if last_success else "never"
        out.append(issue("stale_snapshot", "warning", f"Last successful snapshot: {age}", f"آخر لقطة ناجحة: {age}",
                         "A restore would lose everything written since then.", "الاستعادة ستفقد كل ما كُتب منذ ذلك الحين.",
                         "Take one now and check the policy's last failure.", "خذ لقطة الآن وافحص آخر فشل للسياسة.",
                         fix=_dev("PUT", f"/_snapshot/{repo}/manual-{now:%Y.%m.%d}?wait_for_completion=false") + "\n\n" + _dev("GET", "/_plugins/_sm/policies/daily/_explain" if flavor == OS else "/_slm/stats"),
                         area="resilience"))
    return out


def topology(nodes: int, data_nodes: int, indices: list[dict]) -> list[dict]:
    out = []
    if data_nodes <= 1:
        unplaceable = [i["index"] for i in _user(indices) if int(i.get("rep") or 0) > 0]
        out.append(issue("single_node", "info", "Single data node: no copy of any shard", "عقدة بيانات واحدة: لا نسخة لأي جزء",
                         "If this node or its disk fails, every index is unavailable until restored from a snapshot.",
                         "عند تعطل هذه العقدة أو قرصها تصبح كل الفهارس غير متاحة حتى الاستعادة من لقطة.",
                         "Add two more nodes for a resilient cluster; until then keep snapshots current.",
                         "أضف عقدتين لعنقود مرن؛ وحتى ذلك الحين حافظ على حداثة اللقطات.", horizon="1_3_months", area="resilience"))
        if unplaceable:
            out.append(issue("replicas_single_node", "warning", f"{len(unplaceable)} index(es) ask for replicas that cannot be placed",
                             f"{len(unplaceable)} فهرس يطلب نسخًا لا يمكن وضعها",
                             "On one node a replica can never be assigned, so the cluster stays yellow and real problems hide behind it: "
                             + ", ".join(unplaceable[:10]) + (" ..." if len(unplaceable) > 10 else "") + ".",
                             "في عقدة واحدة لا يمكن إسناد النسخة أبدًا، فيبقى العنقود أصفر وتختبئ خلفه مشكلات حقيقية: "
                             + "، ".join(unplaceable[:10]) + (" ..." if len(unplaceable) > 10 else "") + ".",
                             "Set replicas to 0 while there is one node (and in the index templates), or add a node.",
                             "اضبط النسخ على 0 ما دامت هناك عقدة واحدة (وفي قوالب الفهارس) أو أضف عقدة.",
                             fix=_dev("PUT", "/" + ",".join(sorted({re.sub(r'\d{4}.*$', '*', n) for n in unplaceable})[:10]) + "/_settings",
                                      {"index": {"number_of_replicas": 0}}),
                             area="resilience", value=len(unplaceable)))
    return out


# ------------------------------------------------------------------ capacity

def shards(indices: list[dict], shard_rows: list[dict], data_nodes: int, flavor: str = "elasticsearch") -> list[dict]:
    out = []
    user = _user(indices)
    tiny = [i for i in user if _DATED.search(i["index"]) and int(i.get("pri") or 1) and (int(i.get("pri.store.size") or 0) / int(i.get("pri") or 1)) < TINY_SHARD_BYTES]
    if len(tiny) >= 20:
        groups = sorted({re.sub(r"[.\-_]?(19|20)\d{2}.*$", "", i["index"]) or i["index"] for i in tiny})
        out.append(issue("tiny_shards", "info", f"{len(tiny)} indices with tiny shards", f"{len(tiny)} فهرسًا بأجزاء صغيرة جدًا",
                         f"Average primary shard under 1 GB in {len(tiny)} indices (e.g. {', '.join(i['index'] for i in tiny[:3])}). "
                         "Every shard costs heap and file handles whatever its size.",
                         f"متوسط الجزء الأساسي أقل من 1 GB في {len(tiny)} فهرسًا. كل جزء يستهلك ذاكرة وملفات مهما كان حجمه.",
                         "Roll over by size (30-50 GB) instead of by day, or shrink/merge old indices.",
                         "اعتمد التدوير حسب الحجم (30-50 GB) بدلًا من اليوم، أو صغّر الفهارس القديمة وادمجها.",
                         fix="\n\n".join(
                             _dev("PUT", f"/_plugins/_ism/policies/{g}-size", _ism_delete_policy(
                                 f"{g}-size", [f"{g}-*"], "90d", {"min_primary_shard_size": "40gb", "min_index_age": "30d"}))
                             if flavor == OS else
                             _dev("PUT", f"/_ilm/policy/{g}-size", {"policy": {"phases": {
                                 "hot": {"actions": {"rollover": {"max_primary_shard_size": "40gb", "max_age": "30d"}}},
                                 "delete": {"min_age": "90d", "actions": {"delete": {}}}}}}) for g in groups[:2]),
                         horizon="3_6_months", area="capacity", value=len(tiny)))
    big = [s for s in shard_rows if s.get("prirep") == "p" and int(s.get("store") or 0) >= BIG_SHARD_BYTES]
    if big:
        out.append(issue("big_shards", "warning", f"{len(big)} shard(s) over 50 GB", f"{len(big)} جزء أكبر من 50 GB",
                         "; ".join(f"{s['index']} shard {s['shard']}: {int(s['store']) / 1024 ** 3:.0f} GB" for s in big[:8])
                         + ". Recovery after a node failure and rebalancing take hours.",
                         "؛ ".join(f"{s['index']} جزء {s['shard']}: {int(s['store']) / 1024 ** 3:.0f} GB" for s in big[:8])
                         + ". الاستعادة بعد تعطل عقدة وإعادة التوزيع تستغرق ساعات.",
                         "Split the index (more primary shards) or roll over to a new one by size.",
                         "قسّم الفهرس (أجزاء أساسية أكثر) أو انتقل إلى فهرس جديد حسب الحجم.",
                         fix=_dev("POST", f"/{big[0]['index']}/_split/{big[0]['index']}-split", {"settings": {"index.number_of_shards": 4}})
                         + "\n# the source must be read-only first: PUT /<index>/_settings {\"index.blocks.write\": true}",
                         horizon="1_3_months", area="capacity", value=len(big)))
    total = sum(int(i.get("pri") or 0) * (1 + int(i.get("rep") or 0)) for i in indices)
    per_node = total / max(data_nodes, 1)
    if per_node >= SHARDS_PER_NODE_WARN:
        out.append(issue("shards_per_node", "warning", f"{per_node:.0f} shards per node", f"{per_node:.0f} جزءًا لكل عقدة",
                         "At 1000 per node (cluster.max_shards_per_node) new indices fail to create.",
                         "عند 1000 لكل عقدة (cluster.max_shards_per_node) يفشل إنشاء فهارس جديدة.",
                         "Delete or merge old indices; roll over by size.", "احذف الفهارس القديمة أو ادمجها؛ واعتمد التدوير حسب الحجم.",
                         fix=_dev("GET", "/_cat/indices?v&s=pri.store.size&h=index,pri,rep,pri.store.size"),
                         horizon="1_3_months", area="capacity", value=round(per_node)))
    return out


def lifecycle(indices: list[dict], managed: dict[str, bool] | None, flavor: str = "elasticsearch") -> list[dict]:
    if managed is None:
        return []
    dated = [i["index"] for i in _user(indices) if _DATED.search(i["index"]) and not managed.get(i["index"])]
    if len(dated) < 5:
        return []
    prefixes = sorted({re.sub(r"[.\-_]?(19|20)\d{2}.*$", "", n) for n in dated})
    return [issue("no_lifecycle", "info", f"{len(dated)} dated indices that nothing deletes", f"{len(dated)} فهرسًا مؤرخًا لا يحذفه شيء",
                  "Indices named by date (" + ", ".join(p + "-*" for p in prefixes[:5]) + ") have no lifecycle policy: disk use only grows.",
                  "فهارس مسماة بالتاريخ (" + "، ".join(p + "-*" for p in prefixes[:5]) + ") بلا سياسة دورة حياة: استخدام القرص يزيد فقط.",
                  "Attach a lifecycle policy (delete after the retention you need, e.g. 30 days for GDPR-minimal logs).",
                  "أرفق سياسة دورة حياة (حذف بعد مدة الاحتفاظ المطلوبة، مثل 30 يومًا للسجلات).",
                  fix=(_dev("PUT", "/_plugins/_ism/policies/delete-30d", _ism_delete_policy("delete-30d", [p + "-*" for p in prefixes[:3]], "30d"))
                       + "\n\n" + "\n\n".join(_dev("POST", f"/_plugins/_ism/add/{p}-*", {"policy_id": "delete-30d"}) for p in prefixes[:3]))
                  if flavor == OS else
                  (_dev("PUT", "/_ilm/policy/delete-30d", {"policy": {"phases": {"delete": {"min_age": "30d", "actions": {"delete": {}}}}}})
                   + "\n\n" + "\n\n".join(_dev("PUT", f"/{p}-*/_settings", {"index.lifecycle.name": "delete-30d"}) for p in prefixes[:3])),
                  horizon="1_3_months", area="capacity", value=len(dated))]


def mappings(field_counts: dict[str, tuple[int, int]]) -> list[dict]:
    """field_counts: index -> (fields, limit)."""
    near = [(n, f, lim) for n, (f, lim) in field_counts.items() if lim and f >= 0.8 * lim]
    if not near:
        return []
    n, f, lim = max(near, key=lambda x: x[1] / x[2])
    return [issue("mapping_explosion", "warning", f"{len(near)} index mapping(s) near the field limit", f"{len(near)} ربط فهرس قرب حد الحقول",
                  "; ".join(f"{a}: {b} of {c} fields" for a, b, c in near[:8])
                  + ". At the limit new documents with new fields are rejected; big mappings slow the whole cluster state.",
                  "؛ ".join(f"{a}: {b} من {c} حقلًا" for a, b, c in near[:8])
                  + ". عند الحد تُرفض المستندات ذات الحقول الجديدة؛ والربط الكبير يبطئ حالة العنقود كلها.",
                  "Stop dynamic fields from user data (dynamic: false, or the flattened type for free-form attributes).",
                  "أوقف الحقول الديناميكية من بيانات المستخدم (dynamic: false أو نوع flattened للسمات الحرة).",
                  fix=_dev("PUT", f"/{n}/_mapping", {"dynamic": False}) + "\n# new index: map free-form attributes as one field:\n"
                      + _dev("PUT", f"/{n}-v2", {"mappings": {"properties": {"attributes": {"type": "flattened"}}}}),
                  horizon="1_3_months", area="configuration", value=len(near))]


def read_only(settings: dict) -> list[dict]:
    blocked = [n for n, s in settings.items()
               if str(((s.get("settings") or {}).get("index") or {}).get("blocks", {}).get("read_only_allow_delete")) == "true"]
    if not blocked:
        return []
    return [issue("read_only_indices", "critical", f"{len(blocked)} index(es) are read-only after a full disk",
                  f"{len(blocked)} فهرس للقراءة فقط بعد امتلاء القرص",
                  "The disk reached the flood-stage watermark; writes to " + ", ".join(blocked[:10]) + " are refused.",
                  "بلغ القرص حد الفيضان؛ الكتابة إلى " + "، ".join(blocked[:10]) + " مرفوضة.",
                  "Free disk space first, then remove the block (newer versions remove it by themselves once space is back).",
                  "حرّر مساحة القرص أولًا ثم أزل القفل (الإصدارات الأحدث تزيله تلقائيًا عند عودة المساحة).",
                  fix=_dev("PUT", "/" + ",".join(blocked[:20]) + "/_settings", {"index.blocks.read_only_allow_delete": None}),
                  area="availability", value=len(blocked))]


def jvm(nodes_info: dict, version: str, flavor: str = "elasticsearch") -> list[dict]:
    out = []
    for name, n in (nodes_info.get("nodes") or {}).items():
        heap = ((n.get("jvm") or {}).get("mem") or {}).get("heap_max_in_bytes") or 0
        if heap > 31 * 1024 ** 3:
            out.append(issue("heap_over_31g", "info", "Heap over 31 GB loses compressed pointers", "ذاكرة heap فوق 31 GB تفقد المؤشرات المضغوطة",
                             f"Node {n.get('name', name)} has {heap / 1024 ** 3:.0f} GB heap: above ~31 GB the JVM uses 64-bit pointers and the extra memory buys almost nothing.",
                             f"العقدة {n.get('name', name)} لديها {heap / 1024 ** 3:.0f} GB: فوق ~31 GB يستخدم JVM مؤشرات 64-بت فلا تفيد الذاكرة الإضافية تقريبًا.",
                             "Set -Xms/-Xmx to 30g and leave the rest to the filesystem cache.", "اضبط -Xms/-Xmx على 30g واترك الباقي لذاكرة الملفات.",
                             fix="# config/jvm.options.d/heap.options\n-Xms30g\n-Xmx30g", horizon="1_3_months", area="configuration"))
            break
    if (nodes_info.get("nodes") or {}) and not any(((n.get("process") or {}).get("mlockall")) for n in nodes_info["nodes"].values()):
        out.append(issue("no_memory_lock", "info", "Heap is not locked in memory", "ذاكرة heap غير مقفلة",
                         "If the host swaps, garbage collection pauses grow from milliseconds to seconds.",
                         "إذا استخدم الخادم التبديل، تطول توقفات جمع المهملات من أجزاء ثانية إلى ثوانٍ.",
                         "Disable swap on the host, or set bootstrap.memory_lock: true (with the memlock limit raised).",
                         "عطّل التبديل على الخادم أو اضبط bootstrap.memory_lock: true (مع رفع حد memlock).",
                         fix=f"sudo swapoff -a   # and remove swap from /etc/fstab\n# or {flavor}.yml: bootstrap.memory_lock: true",
                         horizon="3_6_months", area="configuration"))
    major = int((version or "0").split(".")[0] or 0)
    minor = int((version or "0.0").split(".")[1] or 0) if "." in (version or "") else 0
    if flavor == OS:
        if major and major < 2:
            out.append(issue("eol_version", "warning", f"OpenSearch {version} is out of support", f"OpenSearch {version} خارج الدعم",
                             "The 1.x line no longer gets security fixes.", "الإصدار 1.x لم يعد يتلقى إصلاحات أمان.",
                             "Upgrade to the current 2.x (rolling, with a snapshot first).", "رقِّ إلى 2.x الحالي (تدريجيًا مع لقطة أولًا).",
                             fix=_dev("GET", "/_cat/nodes?v&h=name,version"), horizon="1_3_months", area="configuration"))
    elif major and (major < 7 or (major == 7 and minor < 17)):
        out.append(issue("eol_version", "warning", f"Version {version} is out of support", f"الإصدار {version} خارج الدعم",
                         "Security fixes stopped for this line. Known vulnerabilities stay open.",
                         "توقفت إصلاحات الأمان لهذا الإصدار. الثغرات المعروفة تبقى مفتوحة.",
                         "Upgrade to 7.17 first, then to the current 8.x (rolling, with a snapshot before each step).",
                         "رقِّ إلى 7.17 أولًا ثم إلى 8.x الحالي (تدريجيًا مع لقطة قبل كل خطوة).",
                         fix=_dev("GET", "/_migration/deprecations"), horizon="1_3_months", area="configuration"))
    return out


# ------------------------------------------------------------------ queries

_ADVICE = {
    "leading_wildcard": ("warning", "Leading wildcard", "حرف بدل في البداية",
                         "A pattern starting with * or ? walks every term in the index. Use an ngram/edge_ngram field, or the wildcard field type.",
                         "النمط الذي يبدأ بـ * أو ? يمر على كل المصطلحات. استخدم حقل ngram/edge_ngram أو نوع حقل wildcard."),
    "regexp": ("warning", "Regular expression query", "استعلام تعبير نمطي",
               "regexp queries scan many terms. Index the part you search for as its own keyword field.",
               "استعلامات regexp تفحص مصطلحات كثيرة. افهرس الجزء المطلوب كحقل keyword مستقل."),
    "script": ("warning", "Script in a query", "برنامج نصي في الاستعلام",
               "A script runs for every candidate document. Compute the value at index time and filter on it (range query).",
               "البرنامج النصي يُنفذ لكل مستند مرشح. احسب القيمة عند الفهرسة ورشّح عليها (استعلام range)."),
    "deep_paging": ("warning", "Deep paging", "ترقيم عميق",
                    "from + size makes every shard collect and sort all preceding hits. Use search_after with a point in time.",
                    "from + size يجعل كل جزء يجمع ويرتب كل النتائج السابقة. استخدم search_after مع point in time."),
    "big_terms_agg": ("warning", "Very large terms aggregation", "تجميع terms كبير جدًا",
                      "Thousands of buckets cost heap on every shard. Use a composite aggregation and page through it.",
                      "آلاف الحاويات تستهلك الذاكرة في كل جزء. استخدم تجميع composite مع الترقيم."),
    "big_size": ("info", "Large result size", "حجم نتائج كبير",
                 "Returning thousands of hits per request is heavy. Page, or use scroll / point in time for exports.",
                 "إعادة آلاف النتائج في طلب واحد ثقيلة. استخدم الترقيم أو scroll / point in time للتصدير."),
    "all_fields": ("info", "Searches every field", "يبحث في كل الحقول",
                   "query_string without fields searches all fields. Name the fields (or a copy_to field).",
                   "query_string دون تحديد الحقول يبحث في كل الحقول. حدد الحقول (أو حقل copy_to)."),
    "slow": ("warning", "Slow search", "بحث بطيء", "Took over a second. Profile it: add \"profile\": true to the request.",
             "استغرق أكثر من ثانية. حلّله بإضافة \"profile\": true إلى الطلب."),
}


def advise(source: dict | str, ms: float | None = None) -> list[dict]:
    text = source if isinstance(source, str) else json.dumps(source)
    body = source if isinstance(source, dict) else {}
    keys = []
    if re.search(r'"(wildcard|prefix)"\s*:\s*\{[^}]*"(value|wildcard)?"?\s*:?\s*"[*?]', text) or \
            re.search(r'"wildcard"\s*:\s*\{\s*"[^"]+"\s*:\s*"[*?]', text) or re.search(r'"query_string"\s*:\s*\{[^}]*"query"\s*:\s*"[*?]', text):
        keys.append("leading_wildcard")
    if '"regexp"' in text:
        keys.append("regexp")
    if re.search(r'"script"\s*:\s*\{\s*"script"', text) or '"script_score"' in text:
        keys.append("script")
    if int(body.get("from") or 0) + int(body.get("size") or 10) > 5000:
        keys.append("deep_paging")
    if any(int(s) >= 1000 for s in re.findall(r'"terms"\s*:\s*\{[^}]*"size"\s*:\s*(\d+)', text)):
        keys.append("big_terms_agg")
    if int(body.get("size") or 0) >= 1000:
        keys.append("big_size")
    if re.search(r'"query_string"\s*:\s*\{(?![^}]*"(default_field|fields)")', text):
        keys.append("all_fields")
    if ms and ms >= 1000:
        keys.append("slow")
    return [{"key": k, "severity": _ADVICE[k][0], "title": {"en": _ADVICE[k][1], "ar": _ADVICE[k][2]},
             "fix": {"en": _ADVICE[k][3], "ar": _ADVICE[k][4]}} for k in dict.fromkeys(keys)]


_DESC = re.compile(r"indices\[(?P<idx>[^\]]*)\].*?source\[(?P<src>.*)\]\s*$", re.S)


def live_rows(tasks: dict) -> list[dict]:
    """GET _tasks?actions=*search&detailed -> sampled searches (index + query shape) with advice."""
    out = []
    for node in (tasks.get("nodes") or {}).values():
        for t in (node.get("tasks") or {}).values():
            if t.get("parent_task_id") or "search" not in t.get("action", ""):
                continue
            m = _DESC.search(t.get("description") or "")
            if not m:
                continue
            try:
                src = json.loads(m.group("src"))
            except ValueError:
                src = m.group("src")
            ms = (t.get("running_time_in_nanos") or 0) / 1e6
            text = f"search {m.group('idx')} {json.dumps(src, separators=(',', ':')) if isinstance(src, dict) else src}"[:600]
            out.append({"text": text, "ms": round(ms, 1), "advice": advise(src, ms)})
    return out


def index_rows(index_stats: dict) -> list[dict]:
    """Per index search totals since node start -> Query analysis rows (slow indices get advice)."""
    groups: dict[str, list[int]] = {}
    for name, s in (index_stats.get("indices") or {}).items():
        if name.startswith("."):
            continue
        srch = ((s.get("total") or {}).get("search") or {})
        g = groups.setdefault(group_name(name), [0, 0])
        g[0] += srch.get("query_total") or 0
        g[1] += srch.get("query_time_in_millis") or 0
    rows = []
    for name, (n, total_ms) in groups.items():
        if not n:
            continue
        avg = total_ms / n
        advice = []
        if avg >= SLOW_INDEX_MS:
            advice.append({"key": "slow_index", "severity": "warning", "title": {"en": "Slow searches on this index", "ar": "عمليات بحث بطيئة على هذا الفهرس"},
                           "fix": {"en": f"Searches here average {avg:.0f} ms. Enable the search slow log on it to see which ones, and check the sampled searches above.",
                                   "ar": f"متوسط البحث هنا {avg:.0f} ms. فعّل سجل البحث البطيء عليه لمعرفة الاستعلامات، وراجع العمليات المرصودة أعلاه."}})
        rows.append({"text": f"all searches on {name} (since start)", "runs": n, "failed": 0, "avg_ms": round(avg, 1),
                     "max_ms": None, "memory_bytes": None, "at": None, "advice": advice, "sampled": False})
    return sorted(rows, key=lambda r: -(r["avg_ms"] * r["runs"]))[:10]


def query_issues(live: list[dict], per_index: list[dict]) -> list[dict]:
    out = []
    slow = [r for r in per_index if r["advice"]]
    if slow:
        out.append(issue("slow_index_searches", "warning", f"Searches are slow on {len(slow)} index(es)",
                         f"عمليات البحث بطيئة على {len(slow)} فهرس",
                         "; ".join(f"{r['text'].split(' on ')[1].split(' (')[0]}: {r['avg_ms']:.0f} ms average over {r['runs']:,} searches" for r in slow[:5]) + ".",
                         "؛ ".join(f"{r['text'].split(' on ')[1].split(' (')[0]}: متوسط {r['avg_ms']:.0f} ms في {r['runs']:,} بحث" for r in slow[:5]) + ".",
                         "Turn on the search slow log for these indices to capture the exact queries.",
                         "فعّل سجل البحث البطيء لهذه الفهارس لالتقاط الاستعلامات بدقة.",
                         fix="\n\n".join(_dev("PUT", f"/{r['text'].split(' on ')[1].split(' (')[0]}/_settings",
                                              {"index.search.slowlog.threshold.query.warn": "1s", "index.search.slowlog.threshold.query.info": "200ms"})
                                         for r in slow[:3]),
                         horizon="query_analysis", area="queries", value=len(slow)))
    return out


def count_fields(mapping: dict) -> int:
    n = 0
    for v in (mapping or {}).values():
        if isinstance(v, dict):
            n += 1 + count_fields(v.get("properties") or {}) + count_fields(v.get("fields") or {})
    return n


def _selftest():
    assert [a["key"] for a in advise({"query": {"wildcard": {"email.keyword": "*example.com"}}})] == ["leading_wildcard"]
    assert [a["key"] for a in advise({"query": {"query_string": {"query": "*hipped"}}})] == ["leading_wildcard", "all_fields"]
    assert [a["key"] for a in advise({"from": 9990, "size": 10})] == ["deep_paging"]
    assert [a["key"] for a in advise({"size": 0, "aggs": {"c": {"terms": {"field": "x", "size": 10000}}}})] == ["big_terms_agg"]
    assert [a["key"] for a in advise({"query": {"bool": {"filter": {"script": {"script": "doc['t'].value > 4"}}}}})] == ["script"]
    assert not advise({"query": {"term": {"status": "paid"}}})
    idx = [{"index": f"logs-2026.11.{d:02d}", "pri": "1", "rep": "1", "pri.store.size": "34000"} for d in range(1, 31)]
    assert {i["key"] for i in topology(1, 1, idx)} == {"single_node", "replicas_single_node"}
    assert shards(idx, [], 1)[0]["key"] == "tiny_shards"
    assert not shards([{"index": f"orders{n}", "pri": "1", "rep": "0", "pri.store.size": "9"} for n in range(30)], [], 1)
    assert group_name("logs-2026.11.03") == "logs-*" and group_name("orders") == "orders"
    rows = index_rows({"indices": {f"logs-2026.11.{d:02d}": {"total": {"search": {"query_total": 10, "query_time_in_millis": 3000}}} for d in (1, 2)}})
    assert len(rows) == 1 and rows[0]["runs"] == 20 and rows[0]["avg_ms"] == 300.0 and rows[0]["advice"]
    assert lifecycle(idx, {})[0]["value"] == 30
    assert "_plugins/_ism" in lifecycle(idx, {}, OS)[0]["fix"] and "_ilm" not in lifecycle(idx, {}, OS)[0]["fix"]
    assert not jvm({}, "2.17.1", OS) and jvm({}, "1.3.19", OS)[0]["key"] == "eol_version"
    assert jvm({}, "7.10.2")[0]["key"] == "eol_version" and not jvm({}, "8.15.0")
    assert "_plugins/_sm" in snapshots({}, None, None, dt.datetime(2026, 1, 1), OS)[0]["fix"]
    assert "plugins.security" in security(True, OS)[0]["fix"] and "_plugins/_ism" in shards(idx, [], 1, OS)[0]["fix"]
    assert mappings({"products": (950, 1000)})[0]["key"] == "mapping_explosion"
    assert count_fields({"a": {"type": "text", "fields": {"keyword": {"type": "keyword"}}}, "b": {"properties": {"c": {"type": "long"}}}}) == 4
    print("elasticsearch_dba self-check ok")


if __name__ == "__main__":
    _selftest()
