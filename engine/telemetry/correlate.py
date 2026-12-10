"""Root-cause groups for the non-SQL engines (SQL Server has engine/analyzers/correlation.py).
Deterministic rules decide what belongs together; the AI only rewords the narrative, never invents a
group. Two kinds:
  - estate: one cause behind findings on several databases (a host's clock, open access everywhere,
    nothing encrypted, no backups) -> server_name "estate"
  - per database: findings on one database that are one problem (bad queries driving load, one copy and
    no backup, memory with no ceiling, tiny inserts piling up parts) -> server_name = the database
Stored in finding_correlations; replaced on every run like the SQL Server groups."""
from __future__ import annotations

import datetime as dt
import logging
from collections import defaultdict

from shared.models import Finding, FindingCorrelation, Node

logger = logging.getLogger(__name__)

ESTATE = "estate"
OPEN_ACCESS = ("no_password", "no_auth", "no_security", "no_api_key", "auth_disabled", "empty_password", "hba_trust",
               "login_without_password")
NO_BACKUP = ("no_snapshot_repo", "no_snapshots", "stale_snapshot", "no_recent_backup", "no_persistence", "no_snapshot_policy",
             "binlog_off", "no_wal_archive", "archive_failing")
ONE_COPY = ("no_replica", "single_member", "standalone", "single_node", "no_replication", "single_replica", "no_standby")
QUERY_KEYS = ("missing_index", "missing_skip_index", "query_patterns", "keys_command", "slow_index_searches", "plan_instability",
              "work_mem_spill")
LOAD_METRICS = ("cpu_pct", "collection_scans_per_sec", "examined_per_sec", "selected_rows_per_sec", "queued_ops",
                "running_queries", "slow_queries_per_sec", "slowest_query_ms", "blocked",
                "search_avg_ms", "latency_ms", "net_out_per_sec")


def _key(f: Finding) -> str:
    """'mongodb:missing_index:shop.orders' -> 'missing_index'; 'redis:metric:cpu_pct' -> 'metric:cpu_pct'."""
    parts = f.finding_key.split(":")
    if len(parts) > 1 and parts[1] in ("metric", "anomaly_high", "forecast"):
        return ":".join(parts[1:3])
    return parts[1] if len(parts) > 1 else parts[0]


def _has(fs: list[Finding], *keys: str) -> list[Finding]:
    return [f for f in fs if _key(f) in keys or any(_key(f).startswith(k + ":") for k in keys)]


def _worst(fs: list[Finding]) -> str:
    return min((f.severity for f in fs), key=lambda s: {"critical": 0, "warning": 1}.get(s, 2))


def _names(fs: list[Finding]) -> list[str]:
    return sorted({f.server_name for f in fs})


def estate_groups(findings: list[Finding], host_of: dict[str, str]) -> list[dict]:
    out = []
    clock = _has(findings, "clock_skew")
    by_host: dict[str, list[Finding]] = defaultdict(list)
    for f in clock:
        by_host[host_of.get(f.server_name, "?")].append(f)
    for host, fs in by_host.items():
        if len({f.server_name for f in fs}) >= 2:
            names = _names(fs)
            out.append(dict(rule_key=f"host_clock:{host}", findings=fs,
                            title_en=f"One wrong clock on host {host}, not {len(names)} separate problems",
                            title_ar=f"ساعة خاطئة واحدة على الخادم {host}، لا {len(names)} مشكلات منفصلة",
                            narrative_en=f"{', '.join(names)} all run on {host} and all report the same clock drift. Fix NTP on that host once "
                                         "and every one of these findings clears.",
                            narrative_ar=f"{'، '.join(names)} تعمل كلها على {host} وتبلّغ الانحراف نفسه في الساعة. أصلح NTP على ذلك الخادم "
                                         "مرة واحدة وستزول كل هذه النتائج."))
    open_ = _has(findings, *OPEN_ACCESS)
    if len({f.server_name for f in open_}) >= 2:
        names = _names(open_)
        out.append(dict(rule_key="estate_open_access", findings=open_,
                        title_en=f"{len(names)} databases accept anyone without a password",
                        title_ar=f"{len(names)} قواعد بيانات تقبل أي شخص دون كلمة مرور",
                        narrative_en=f"Access control is off on {', '.join(names)}. This is a pattern, not an accident: a "
                                     "hardening baseline (authentication on by default in every deployment template) fixes "
                                     "today's servers and the next ones.",
                        narrative_ar=f"التحكم في الوصول متوقف في {'، '.join(names)}. هذا نمط وليس صدفة: خط أساس للتحصين "
                                     "(المصادقة مفعّلة افتراضيًا في كل قالب نشر) يصلح الخوادم الحالية والقادمة."))
    plain = _has(findings, "unencrypted")
    if len({f.server_name for f in plain}) >= 3:
        names = _names(plain)
        out.append(dict(rule_key="estate_unencrypted", findings=plain,
                        title_en=f"{len(names)} databases are reached without encryption",
                        title_ar=f"{len(names)} قواعد بيانات يُتصل بها دون تشفير",
                        narrative_en="Credentials and data cross the network in clear text for most of the estate. One internal "
                                     "certificate authority and a TLS-on deployment default solves it everywhere (GDPR Art. 32).",
                        narrative_ar="تعبر بيانات الدخول والبيانات الشبكة نصًا صريحًا في معظم البيئة. جهة شهادات داخلية واحدة "
                                     "وتفعيل TLS افتراضيًا في النشر يحلان ذلك في كل مكان (GDPR المادة 32)."))
    nobackup = _has(findings, *NO_BACKUP)
    if len({f.server_name for f in nobackup}) >= 2:
        names = _names(nobackup)
        out.append(dict(rule_key="estate_no_backup", findings=nobackup,
                        title_en=f"{len(names)} databases have no current backup",
                        title_ar=f"{len(names)} قواعد بيانات بلا نسخة احتياطية حديثة",
                        narrative_en=f"{', '.join(names)} have no snapshot, no schedule, or nothing written to disk. A shared "
                                     "backup target (an S3/MinIO bucket with versioning) and one daily schedule per engine "
                                     "closes the gap across the estate.",
                        narrative_ar=f"{'، '.join(names)} بلا لقطة أو جدولة أو كتابة إلى القرص. هدف نسخ مشترك (حاوية S3/MinIO "
                                     "مع الإصدارات) وجدولة يومية لكل محرك يسد الثغرة في البيئة كلها."))
    return out


def node_groups(name: str, fs: list[Finding]) -> list[dict]:
    out = []
    queries = _has(fs, *QUERY_KEYS)
    load = [f for f in fs if _key(f).split(":", 1)[-1] in LOAD_METRICS and _key(f).split(":", 1)[0] in ("metric", "anomaly_high")]
    if queries and load:
        out.append(dict(rule_key="queries_drive_load", findings=load + queries,
                        title_en=f"{name}: inefficient queries are driving the load",
                        title_ar=f"{name}: استعلامات غير فعالة تقود الحمل",
                        narrative_en="High load or latency shows up together with query shapes that read far more than they "
                                     "return. Fix the queries (indexes, filters) before adding hardware - the load usually drops with them.",
                        narrative_ar="يظهر الحمل أو زمن الاستجابة المرتفع مع أشكال استعلامات تقرأ أكثر بكثير مما تعيد. أصلح "
                                     "الاستعلامات (الفهارس والشروط) قبل إضافة عتاد - فالحمل ينخفض معها عادة."))
    one, nob = _has(fs, *ONE_COPY), _has(fs, *NO_BACKUP)
    if one and nob:
        out.append(dict(rule_key="single_copy_no_backup", findings=one + nob,
                        title_en=f"{name}: one copy of the data and no current backup",
                        title_ar=f"{name}: نسخة واحدة من البيانات ولا نسخة احتياطية حديثة",
                        narrative_en="There is no replica to fail over to and nothing recent to restore from: a lost disk means "
                                     "lost data. Take a backup today; add a replica next.",
                        narrative_ar="لا توجد نسخة للتحول إليها ولا نسخة حديثة للاستعادة منها: فقدان القرص يعني فقدان البيانات. "
                                     "خذ نسخة احتياطية اليوم ثم أضف نسخة متماثلة."))
    mem = _has(fs, "no_maxmemory")
    grow = _has(fs, "big_keys", "no_expiry_patterns", "metric:memory_used_pct", "forecast:memory_used_pct")
    if mem and grow:
        out.append(dict(rule_key="memory_no_ceiling", findings=mem + grow,
                        title_en=f"{name}: memory has no ceiling and keeps growing",
                        title_ar=f"{name}: الذاكرة بلا سقف وتستمر في النمو",
                        narrative_en="No memory limit, plus keys that never expire or grow very large: when the host runs out, "
                                     "the operating system kills the server. Set the limit first, then add expiries.",
                        narrative_ar="لا حد للذاكرة، مع مفاتيح لا تنتهي أو تكبر جدًا: عند نفاد ذاكرة الخادم يقتل النظام الخدمة. "
                                     "اضبط الحد أولًا ثم أضف مدد الصلاحية."))
    ins = _has(fs, "small_inserts")
    parts = _has(fs, "metric:max_parts_per_partition", "metric:delayed_inserts", "metric:rejected_inserts_per_sec", "tiny_shards")
    if ins and parts:
        out.append(dict(rule_key="small_writes_fragment", findings=ins + parts,
                        title_en=f"{name}: tiny writes are piling up parts",
                        title_ar=f"{name}: الكتابات الصغيرة تكدّس الأجزاء",
                        narrative_en="Frequent tiny inserts create parts faster than merges combine them; delays and rejections "
                                     "follow. Batching on the client (or async inserts) fixes both findings.",
                        narrative_ar="الإدراجات الصغيرة المتكررة تنشئ أجزاء أسرع مما يدمجها الخادم؛ ويتبعها التأخير والرفض. "
                                     "الجمع لدى العميل (أو الإدراج غير المتزامن) يصلح النتيجتين."))
    yellow = _has(fs, "replicas_single_node")
    unassigned = _has(fs, "metric:unassigned_shards", "cluster_yellow")
    if yellow and unassigned:
        out.append(dict(rule_key="yellow_by_design", findings=yellow + unassigned,
                        title_en=f"{name}: yellow status comes from replicas one node cannot hold",
                        title_ar=f"{name}: الحالة الصفراء سببها نسخ لا تتسع لها عقدة واحدة",
                        narrative_en="The unassigned shards are replicas of indices on a single-node cluster. Set replicas to 0 "
                                     "(or add a node) and the cluster turns green - so a real yellow later is not hidden.",
                        narrative_ar="الأجزاء غير المسندة هي نسخ لفهارس في عنقود من عقدة واحدة. اضبط النسخ على 0 (أو أضف عقدة) "
                                     "فيصبح العنقود أخضر - كي لا تختبئ حالة صفراء حقيقية لاحقًا."))
    return out


def run(db, now: dt.datetime | None = None) -> int:
    """Rebuild every non-SQL correlation group from the open node findings. Returns the number stored."""
    now = now or dt.datetime.utcnow()
    nodes = {n.name: n for n in db.query(Node).filter(Node.kind != "sqlserver").all()}
    findings = db.query(Finding).filter(Finding.server_name.in_(list(nodes) or [""]), Finding.status == "open").all()
    groups: list[tuple[str, dict]] = [(ESTATE, g) for g in estate_groups(findings, {n: x.host for n, x in nodes.items()})]
    by_node: dict[str, list[Finding]] = defaultdict(list)
    for f in findings:
        by_node[f.server_name].append(f)
    for name, fs in by_node.items():
        groups += [(name, g) for g in node_groups(name, fs)]
    old = db.query(FindingCorrelation).filter(FindingCorrelation.server_name.in_([ESTATE, *nodes]))
    # An unchanged group keeps its AI wording: the model is asked once per new group, not every 15 minutes.
    worded = {(c.server_name, c.rule_key, tuple(sorted(c.related_finding_ids or []))): c
              for c in old.all() if c.narrative_source == "llm"}
    old.delete(synchronize_session=False)
    for server, g in groups:
        ids = [f.id for f in g["findings"]]
        prev = worded.get((server, g["rule_key"], tuple(sorted(ids))))
        if prev:
            texts, source = (prev.narrative_en, prev.narrative_ar), "llm"
        else:
            texts, source = _reword(server, g)
        db.add(FindingCorrelation(server_name=server, rule_key=g["rule_key"], severity=_worst(g["findings"]),
                                  title_en=g["title_en"], title_ar=g["title_ar"],
                                  narrative_en=texts[0], narrative_ar=texts[1],
                                  related_finding_ids=ids, narrative_source=source, generated_at=now))
    return len(groups)


def _reword(server: str, g: dict) -> tuple[tuple[str, str], str]:
    """Same path as the SQL Server groups (generator.enhance): template baseline, the AI may only reword it.
    Any failure or AI off -> the template, unchanged."""
    template = (g["narrative_en"], g["narrative_ar"])
    try:
        from shared.config import load_config
        from shared.narrative import generator

        llm = load_config().llm
        if not llm.enabled:
            return template, "template"
        baseline = {"description_en": g["narrative_en"], "description_ar": g["narrative_ar"],
                    "recommendation_en": "", "recommendation_ar": ""}
        texts, source = generator.enhance(llm, f"correlation:{g['rule_key']}", baseline, context={
            "database": server, "related_titles_en": [f.title_en for f in g["findings"]]})
        return (f"{texts['description_en']} {texts['recommendation_en']}".strip(),
                f"{texts['description_ar']} {texts['recommendation_ar']}".strip()), source
    except Exception as exc:  # noqa: BLE001 - wording must never cost the groups themselves
        logger.warning("root-cause wording fell back to the template: %s", exc)
        return template, "template"
