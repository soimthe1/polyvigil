"""
One function per finding type. Each returns plain-language EN/AR text built
from the actual numbers - this is the guaranteed baseline narrative. The LLM
layer (generator.py) may polish this further, but the app always has this to
fall back on.
"""
from __future__ import annotations


def blocking_chain(**kw):
    n = kw["blocked_count"]
    max_wait_s = kw["max_wait_seconds"]
    return dict(
        title_en="Sessions are being blocked",
        title_ar="جلسات محجوبة (blocking) حاليًا",
        description_en=(
            f"{n} session(s) are currently blocked, the longest waiting {max_wait_s:.0f} seconds. "
            "This means users or jobs are stuck waiting for another process to release a lock."
        ),
        description_ar=(
            f"يوجد حاليًا {n} جلسة محجوبة، أطولها ينتظر منذ {max_wait_s:.0f} ثانية. "
            "هذا يعني أن مستخدمين أو مهام عالقة بانتظار تحرير قفل (lock) من عملية أخرى."
        ),
        recommendation_en=(
            "Identify the head blocker and the statement it's running. Short term: consider "
            "killing it if safe. Longer term: shorten the transaction, add a suitable index, or "
            "enable READ_COMMITTED_SNAPSHOT to reduce reader/writer contention."
        ),
        recommendation_ar=(
            "حدد العملية المُسبِّبة الرئيسية للحجب والاستعلام الذي تنفذه. على المدى القصير: يمكن "
            "إنهاؤها إذا كان ذلك آمنًا. على المدى الطويل: قلّص مدة المعاملة، أضف فهرسًا مناسبًا، أو "
            "فعّل READ_COMMITTED_SNAPSHOT لتقليل التعارض بين القراءة والكتابة."
        ),
    )


def missing_index(**kw):
    table = kw["table_name"]
    db = kw["database_name"]
    impact = kw["impact_score"]
    return dict(
        title_en=f"High-impact missing index on {table}",
        title_ar=f"فهرس مفقود عالي الأثر على {table}",
        description_en=(
            f"SQL Server estimates a significant performance gain (impact score ~{impact:,.0f}) "
            f"from an index that does not exist yet on table '{table}' in database '{db}'."
        ),
        description_ar=(
            f"يقدّر SQL Server تحسّنًا كبيرًا في الأداء (درجة الأثر ~{impact:,.0f}) من فهرس غير "
            f"موجود حاليًا على الجدول '{table}' في قاعدة البيانات '{db}'."
        ),
        recommendation_en=(
            "Review the suggested columns, confirm it doesn't overlap an existing index, and "
            "test the write-cost impact in a non-production environment before creating it."
        ),
        recommendation_ar=(
            "راجع الأعمدة المقترحة، تأكد أنها لا تتداخل مع فهرس موجود، واختبر تأثيرها على تكلفة "
            "الكتابة في بيئة غير إنتاجية قبل إنشائها."
        ),
    )


def index_fragmentation(**kw):
    table = kw["table_name"]
    index = kw["index_name"]
    pct = kw["fragmentation_pct"]
    return dict(
        title_en=f"Index fragmentation on {table}.{index}",
        title_ar=f"تجزّؤ (fragmentation) في الفهرس {table}.{index}",
        description_en=(
            f"Index '{index}' on table '{table}' is {pct:.0f}% fragmented, which degrades range "
            "scan and read-ahead performance."
        ),
        description_ar=(
            f"الفهرس '{index}' على الجدول '{table}' تجزّأ بنسبة {pct:.0f}%، ما يقلل من أداء "
            "الفحص النطاقي (range scan) والقراءة المسبقة."
        ),
        recommendation_en=(
            "REORGANIZE if fragmentation is under ~30%, REBUILD above that. Schedule this in a "
            "regular maintenance window rather than ad hoc, and check the fill factor."
        ),
        recommendation_ar=(
            "استخدم REORGANIZE إذا كانت النسبة أقل من ~30%، وREBUILD إذا كانت أعلى. جدول ذلك "
            "ضمن نافذة صيانة دورية بدلًا من التنفيذ العشوائي، وراجع نسبة التعبئة (fill factor)."
        ),
    )


def stale_statistics(**kw):
    table = kw["table_name"]
    days = kw["days_since_update"]
    mods = kw["modification_count"]
    return dict(
        title_en=f"Outdated statistics on {table}",
        title_ar=f"إحصائيات قديمة على الجدول {table}",
        description_en=(
            f"Statistics on '{table}' were last updated {days:.0f} day(s) ago with "
            f"{mods:,.0f} row modifications since. Stale statistics lead the optimizer to pick "
            "bad execution plans."
        ),
        description_ar=(
            f"آخر تحديث لإحصائيات الجدول '{table}' كان قبل {days:.0f} يومًا، مع {mods:,.0f} "
            "تعديل على الصفوف منذ ذلك الحين. الإحصائيات القديمة تجعل المحسّن يختار خططًا تنفيذية سيئة."
        ),
        recommendation_en="Run UPDATE STATISTICS, or verify auto-update statistics is enabled and firing on this table.",
        recommendation_ar="نفّذ UPDATE STATISTICS، أو تأكد أن خيار التحديث التلقائي للإحصائيات مفعّل ويعمل على هذا الجدول.",
    )


def disk_free_low(**kw):
    vol = kw["volume"]
    pct = kw["pct_free"]
    return dict(
        title_en=f"Low disk space on {vol}",
        title_ar=f"مساحة تخزين منخفضة على {vol}",
        description_en=f"Volume '{vol}' has only {pct:.1f}% free space remaining.",
        description_ar=f"المساحة المتبقية على القرص '{vol}' هي {pct:.1f}% فقط.",
        recommendation_en=(
            "Free up space or extend the volume now. Check for oversized log files, unused "
            "backups on the same drive, or a runaway tempdb."
        ),
        recommendation_ar=(
            "حرّر مساحة أو وسّع القرص فورًا. تحقق من ملفات سجل ضخمة، نسخ احتياطية غير ضرورية على "
            "نفس القرص، أو نمو غير طبيعي في tempdb."
        ),
    )


def failed_job(**kw):
    job = kw["job_name"]
    return dict(
        title_en=f"SQL Agent job failed: {job}",
        title_ar=f"فشل تنفيذ مهمة SQL Agent: {job}",
        description_en=f"The job '{job}' failed on its most recent run.",
        description_ar=f"فشلت مهمة '{job}' في آخر تنفيذ لها.",
        recommendation_en="Check the job history/step output for the error, and confirm downstream processes that depend on it were not impacted.",
        recommendation_ar="راجع سجل المهمة وناتج الخطوة لمعرفة الخطأ، وتأكد من عدم تأثر العمليات التي تعتمد عليها.",
    )


def high_cpu(**kw):
    pct = kw["cpu_pct"]
    return dict(
        title_en="Sustained high CPU usage",
        title_ar="استخدام مرتفع ومستمر للمعالج",
        description_en=f"SQL Server CPU usage is running at approximately {pct:.0f}%.",
        description_ar=f"استخدام المعالج لخدمة SQL Server يبلغ تقريبًا {pct:.0f}%.",
        recommendation_en="Identify the top CPU-consuming queries (see Query Analysis) before adding hardware - a handful of queries are usually responsible.",
        recommendation_ar="حدّد الاستعلامات الأكثر استهلاكًا للمعالج (راجع تحليل الاستعلامات) قبل التفكير بترقية العتاد - عادةً عدد قليل من الاستعلامات هو السبب.",
    )


def low_page_life_expectancy(**kw):
    seconds = kw["ple_seconds"]
    return dict(
        title_en="Low Page Life Expectancy (memory pressure)",
        title_ar="انخفاض في Page Life Expectancy (ضغط على الذاكرة)",
        description_en=(
            f"Page Life Expectancy is {seconds:.0f} seconds, meaning data pages are being pushed "
            "out of memory quickly - a sign of memory pressure."
        ),
        description_ar=(
            f"قيمة Page Life Expectancy هي {seconds:.0f} ثانية، ما يعني أن صفحات البيانات تُطرد "
            "من الذاكرة بسرعة - وهذا مؤشر على ضغط في الذاكرة."
        ),
        recommendation_en="Look for memory-hungry queries and missing indexes causing large scans; consider whether max server memory is set correctly.",
        recommendation_ar="ابحث عن استعلامات كثيفة الاستهلاك للذاكرة وفهارس مفقودة تسبب فحوصات كبيرة؛ وتأكد من ضبط قيمة max server memory بشكل صحيح.",
    )


def disk_growth_projection(**kw):
    vol = kw["volume"]
    days = kw["days_to_full"]
    return dict(
        title_en=f"Projected disk exhaustion on {vol}",
        title_ar=f"توقع امتلاء القرص {vol}",
        description_en=(
            f"At the current growth rate, volume '{vol}' is projected to run out of space in "
            f"approximately {days:.0f} days if nothing changes."
        ),
        description_ar=(
            f"وفقًا لمعدل النمو الحالي، من المتوقع أن يمتلئ القرص '{vol}' خلال حوالي "
            f"{days:.0f} يومًا إذا لم يتغير شيء."
        ),
        recommendation_en="Plan a storage expansion or a data archival/cleanup task now, well ahead of the projected date.",
        recommendation_ar="خطط لتوسعة التخزين أو مهمة أرشفة/تنظيف للبيانات الآن، قبل الموعد المتوقع بوقت كافٍ.",
    )


def fragmentation_trend(**kw):
    pct_increase = kw["pct_increase"]
    return dict(
        title_en="Index fragmentation is trending upward",
        title_ar="تجزّؤ الفهارس في تزايد مستمر",
        description_en=(
            f"Average fragmentation across monitored indexes has increased by about "
            f"{pct_increase:.0f}% over the trend window, suggesting there is no regular "
            "maintenance job in place."
        ),
        description_ar=(
            f"ازداد متوسط تجزّؤ الفهارس المراقبة بنسبة {pct_increase:.0f}% تقريبًا خلال فترة "
            "المراقبة، ما يشير إلى غياب مهمة صيانة دورية."
        ),
        recommendation_en="Schedule a regular index maintenance job (Ola Hallengren's scripts are a solid, well-tested option) before this degrades query performance broadly.",
        recommendation_ar="جدول مهمة صيانة دورية للفهارس (سكربتات Ola Hallengren خيار موثوق ومجرّب) قبل أن يؤثر ذلك على أداء الاستعلامات بشكل عام.",
    )


def adhoc_plan_churn(**kw):
    single_use_pct = kw["single_use_pct"]
    return dict(
        title_en="Plan cache churn from ad-hoc queries",
        title_ar="تقلب ذاكرة الخطط بسبب الاستعلامات العشوائية",
        description_en=(
            f"About {single_use_pct:.0f}% of cached plans are used only once, which wastes "
            "memory and CPU on compilation. This tends to worsen as data volume grows."
        ),
        description_ar=(
            f"حوالي {single_use_pct:.0f}% من الخطط المخزنة تُستخدم مرة واحدة فقط، ما يهدر الذاكرة "
            "والمعالج على التجميع (compilation). هذا الوضع يزداد سوءًا مع نمو حجم البيانات."
        ),
        recommendation_en="Enable 'optimize for ad hoc workloads', and encourage parameterized queries/stored procedures in the application layer.",
        recommendation_ar="فعّل خيار 'optimize for ad hoc workloads'، وشجّع استخدام استعلامات معلمة (parameterized) أو إجراءات مخزّنة في طبقة التطبيق.",
    )


def unused_index_debt(**kw):
    n = kw["unused_count"]
    return dict(
        title_en="Growing unused-index maintenance debt",
        title_ar="تراكم أعباء صيانة على فهارس غير مستخدمة",
        description_en=(
            f"{n} index(es) show heavy write activity but almost no reads. Each one adds cost "
            "to every INSERT/UPDATE/DELETE without helping any query."
        ),
        description_ar=(
            f"يوجد {n} فهرس(فهارس) بنشاط كتابة عالٍ وقراءة شبه معدومة. كل واحد منها يضيف تكلفة "
            "على كل عملية INSERT/UPDATE/DELETE دون أن يفيد أي استعلام."
        ),
        recommendation_en="Confirm with a longer usage-stats history (avoid dropping right after a service restart), then drop or consolidate.",
        recommendation_ar="تأكد بمراجعة سجل استخدام أطول (تجنب الحذف مباشرة بعد إعادة تشغيل الخدمة)، ثم احذف الفهرس أو ادمجه.",
    )


def query_antipattern(**kw):
    title = kw["pattern_title"]
    fix_en = kw["fix_en"]
    fix_ar = kw["fix_ar"]
    query_preview = kw["query_preview"]
    extra_en = kw.get("extra_detail_en") or ""
    extra_ar = kw.get("extra_detail_ar") or ""
    return dict(
        title_en=f"Query anti-pattern: {title}",
        title_ar=f"نمط سلبي في الاستعلام: {title}",
        description_en=(
            f"Detected in a query starting with: \u201c{query_preview}\u2026\u201d"
            + (f" {extra_en}" if extra_en else "")
        ),
        description_ar=(
            f"تم اكتشافه في استعلام يبدأ بـ: \u201c{query_preview}\u2026\u201d"
            + (f" {extra_ar}" if extra_ar else "")
        ),
        recommendation_en=fix_en,
        recommendation_ar=fix_ar,
    )


def query_adhoc_storm(**kw):
    n = kw["distinct_variant_count"]
    execs = kw["total_executions"]
    cpu_ms = kw["total_cpu_ms"]
    preview = kw["query_preview"]
    return dict(
        title_en=f"{n} un-parameterized query variants sharing one shape",
        title_ar=f"{n} صيغة غير مُعامَلة (unparameterized) لنفس نمط الاستعلام",
        description_en=(
            f"{n} distinct queries, differing only by literal values (not parameters), share the "
            f"same underlying shape - starting with: \u201c{preview}\u2026\u201d. Together they "
            f"account for {execs:,.0f} executions and {cpu_ms:,.0f} ms of total CPU time, but each "
            "variant gets its own cached plan and its own small execution-count row, so none of them "
            "individually ranks high enough to surface in a normal top-query list - only in aggregate "
            "is the real cost visible."
        ),
        description_ar=(
            f"يوجد {n} استعلامًا مختلفًا يتشارك نفس البنية ولا يختلف إلا بالقيم الحرفية (وليس "
            f"بمعاملات/parameters) - يبدأ بـ: \u201c{preview}\u2026\u201d. مجتمعة، تمثل هذه "
            f"الاستعلامات {execs:,.0f} تنفيذ و {cpu_ms:,.0f} مللي ثانية من إجمالي وقت المعالج، لكن كل "
            "صيغة تحصل على خطة تنفيذ مخبأة (cached plan) خاصة بها وعدد تنفيذ صغير خاص بها، لذا لا "
            "تظهر أي منها منفردة ضمن قائمة أعلى الاستعلامات الاعتيادية - التكلفة الحقيقية تظهر فقط "
            "عند تجميعها."
        ),
        recommendation_en=(
            "Parameterize this query - use sp_executesql with real parameters, a stored procedure, "
            "or enable 'Forced Parameterization' at the database level if the source can't be "
            "changed. This collapses all these variants into ONE cached plan, reused across "
            "executions instead of recompiled/re-cached per literal value, and lets normal "
            "query-stats ranking see its true aggregate cost."
        ),
        recommendation_ar=(
            "استخدم معاملات (parameters) لهذا الاستعلام - عبر sp_executesql بمعاملات حقيقية، أو "
            "إجراء مخزّن (stored procedure)، أو فعّل خيار 'Forced Parameterization' على مستوى قاعدة "
            "البيانات إذا تعذّر تعديل المصدر. هذا يدمج كل هذه الصيغ في خطة تنفيذ واحدة مخبأة تُعاد "
            "استخدامها بدل إعادة الترجمة/التخزين المؤقت لكل قيمة حرفية على حدة، ويسمح لترتيب إحصاءات "
            "الاستعلامات الاعتيادي برؤية تكلفتها الإجمالية الحقيقية."
        ),
    )


def query_plan_instability(**kw):
    lo = kw["min_duration_ms"]
    hi = kw["max_duration_ms"]
    ratio = kw["ratio"]
    n = kw["sample_count"]
    preview = kw["query_preview"]
    return dict(
        title_en="Highly inconsistent performance for the same query",
        title_ar="أداء غير مستقر بشدة لنفس الاستعلام",
        description_en=(
            f"The same query - starting with: \u201c{preview}\u2026\u201d - ran anywhere from "
            f"{lo:,.0f} ms to {hi:,.0f} ms per execution across {n} separate captures ({ratio:.1f}x "
            "variance). That spread is too large to be normal load variance alone - it usually means "
            "the cached execution plan isn't a good fit for every parameter value this query is "
            "called with."
        ),
        description_ar=(
            f"نفس الاستعلام - يبدأ بـ: \u201c{preview}\u2026\u201d - استغرق ما بين {lo:,.0f} و "
            f"{hi:,.0f} مللي ثانية لكل تنفيذ عبر {n} قراءة منفصلة (تباين {ratio:.1f}x). هذا التفاوت "
            "أكبر من أن يُفسَّر بتغيّر الحمل الطبيعي وحده - وغالبًا يعني أن خطة التنفيذ المخبأة لا "
            "تناسب كل قيم المعاملات التي يُستدعى بها هذا الاستعلام."
        ),
        recommendation_en=(
            "This is the classic signature of parameter sniffing: SQL Server compiled a plan "
            "optimized for one parameter value and reused it for others where it performs badly. "
            "Check sys.dm_exec_query_stats for this query's min/max/last execution times, consider "
            "OPTION (RECOMPILE) on this statement if it runs infrequently, or OPTIMIZE FOR a "
            "representative parameter value if it runs often - a full rewrite is only needed if "
            "recompiling doesn't help."
        ),
        recommendation_ar=(
            "هذا هو النمط الكلاسيكي لـ parameter sniffing: قام SQL Server بتجميع خطة مُحسّنة لقيمة "
            "معامل واحدة وأعاد استخدامها مع قيم أخرى تؤدي فيها بشكل سيئ. راجع sys.dm_exec_query_stats "
            "لمعرفة أقل/أعلى/آخر وقت تنفيذ لهذا الاستعلام، وفكّر في استخدام OPTION (RECOMPILE) على "
            "هذا الاستعلام إذا كان يُنفَّذ بشكل غير متكرر، أو OPTIMIZE FOR بقيمة معامل تمثيلية إذا "
            "كان يُنفَّذ كثيرًا - إعادة الكتابة الكاملة لا تلزم إلا إذا لم تُجدِ إعادة الترجمة نفعًا."
        ),
    )


# --- Tier 1/2 additions -----------------------------------------------------

def database_unusable_state(**kw):
    db = kw["database_name"]
    state = kw["state"]
    return dict(
        title_en=f"Database '{db}' is {state}",
        title_ar=f"قاعدة البيانات '{db}' في حالة {state}",
        description_en=(
            f"Database '{db}' is currently in the '{state}' state, meaning it cannot serve "
            "queries at all right now. This is as serious as SQL Server problems get."
        ),
        description_ar=(
            f"قاعدة البيانات '{db}' حاليًا في حالة '{state}'، ما يعني أنها لا تستطيع خدمة أي "
            "استعلامات في الوقت الحالي. هذا من أخطر الأعطال الممكنة في SQL Server."
        ),
        recommendation_en=(
            "Check the SQL Server error log immediately for the root cause. Depending on the "
            "state this may need restoring from backup, running emergency-mode repair, or "
            "resolving a storage/permissions failure that took the database offline."
        ),
        recommendation_ar=(
            "راجع سجل أخطاء SQL Server فورًا لمعرفة السبب الجذري. حسب الحالة، قد يتطلب الأمر "
            "الاستعادة من نسخة احتياطية، أو تنفيذ إصلاح في وضع الطوارئ (emergency mode)، أو "
            "معالجة عطل في التخزين أو الصلاحيات أدى إلى تعطّل قاعدة البيانات."
        ),
    )


def tempdb_file_count(**kw):
    file_count = kw["file_count"]
    cpu_count = kw["cpu_count"]
    recommended = kw["recommended"]
    return dict(
        title_en="TempDB has too few data files for this server's CPU count",
        title_ar="عدد ملفات TempDB أقل من المطلوب بالنسبة لعدد أنوية المعالج",
        description_en=(
            f"TempDB currently has {file_count} data file(s), but this server has {cpu_count} "
            f"CPU cores. Microsoft's general guidance recommends around {recommended} equally-"
            "sized data files to reduce allocation contention under concurrent load."
        ),
        description_ar=(
            f"يحتوي TempDB حاليًا على {file_count} ملف(ملفات) بيانات، بينما يمتلك هذا الخادم "
            f"{cpu_count} نواة معالج. توصي إرشادات Microsoft العامة بحوالي {recommended} ملفًا "
            "متساوي الحجم لتقليل التنافس على التخصيص (allocation contention) تحت الحمل المتزامن."
        ),
        recommendation_en=(
            f"Add data files to TempDB (via ALTER DATABASE tempdb ADD FILE) until you have "
            f"around {recommended} equally-sized files, ideally sized and grown together to "
            "avoid uneven allocation (the well-known 'proportional fill' issue)."
        ),
        recommendation_ar=(
            f"أضف ملفات بيانات إلى TempDB (باستخدام ALTER DATABASE tempdb ADD FILE) حتى تصل إلى "
            f"حوالي {recommended} ملفًا متساوي الحجم، ويُفضّل ضبط حجمها ونموها معًا لتجنّب مشكلة "
            "التخصيص غير المتساوي (proportional fill) المعروفة."
        ),
    )


def long_running_transaction(**kw):
    duration = kw["duration_seconds"]
    db = kw["database_name"]
    return dict(
        title_en=f"Long-running open transaction in '{db}'",
        title_ar=f"معاملة مفتوحة طويلة الأمد في '{db}'",
        description_en=(
            f"A transaction in database '{db}' has been open for {duration:.0f} seconds. Even "
            "without blocking anyone yet, a long-open transaction holds locks and prevents the "
            "transaction log from truncating, which can grow the log unexpectedly."
        ),
        description_ar=(
            f"توجد معاملة مفتوحة في قاعدة البيانات '{db}' منذ {duration:.0f} ثانية. حتى لو لم "
            "تكن تحجب أي عملية أخرى حاليًا، فإن استمرارها مفتوحة يبقي الأقفال (locks) قائمة "
            "ويمنع تقليص سجل المعاملات (log truncation)، ما قد يؤدي إلى نمو غير متوقع في السجل."
        ),
        recommendation_en=(
            "Identify the session and the application/job that opened this transaction, and "
            "confirm whether it's genuinely still working or stuck waiting on something "
            "external (e.g. an application-side hang holding the transaction open)."
        ),
        recommendation_ar=(
            "حدد الجلسة والتطبيق أو المهمة التي فتحت هذه المعاملة، وتأكد ما إذا كانت تعمل فعليًا "
            "أم عالقة بانتظار أمر خارجي (مثل تعليق في التطبيق يُبقي المعاملة مفتوحة)."
        ),
    )


def io_latency_high(**kw):
    db = kw["database_name"]
    file_name = kw["file_name"]
    latency_ms = kw["latency_ms"]
    io_type = kw["io_type"]
    return dict(
        title_en=f"High {io_type} latency on {db}",
        title_ar=f"زمن استجابة {io_type} مرتفع على {db}",
        description_en=(
            f"The data/log file '{file_name}' for database '{db}' is averaging {latency_ms:.0f}ms "
            f"{io_type} latency. Anything consistently above ~20ms is worth investigating; above "
            "100ms indicates a real storage bottleneck."
        ),
        description_ar=(
            f"الملف '{file_name}' الخاص بقاعدة البيانات '{db}' يسجّل متوسط زمن استجابة {io_type} "
            f"يبلغ {latency_ms:.0f} مللي ثانية. أي قيمة أعلى من ~20 مللي ثانية بشكل مستمر تستحق "
            "التحقيق؛ وأي قيمة أعلى من 100 مللي ثانية تشير إلى اختناق حقيقي في التخزين."
        ),
        recommendation_en=(
            "Check the underlying storage's health and current load (shared SAN/disk "
            "contention is the most common cause). If the storage itself is healthy, review "
            "whether queries hitting this file can be reduced (better indexing, less scanning)."
        ),
        recommendation_ar=(
            "تحقق من سلامة وحمل نظام التخزين الأساسي (التنافس على SAN أو قرص مشترك هو السبب "
            "الأكثر شيوعًا). إذا كان التخزين سليمًا، راجع إمكانية تقليل الاستعلامات التي تصل إلى "
            "هذا الملف (فهرسة أفضل، تقليل الفحص الكامل للجداول)."
        ),
    )


def maxdop_not_configured(**kw):
    cpu_count = kw["cpu_count"]
    return dict(
        title_en="Max Degree of Parallelism (MAXDOP) is left at the default",
        title_ar="إعداد MAXDOP لا يزال على القيمة الافتراضية",
        description_en=(
            f"MAXDOP is set to 0 (unlimited) on a server with {cpu_count} CPU cores. Left at "
            "the default, a single query can use every core, starving everything else running "
            "at the same time."
        ),
        description_ar=(
            f"إعداد MAXDOP مضبوط على 0 (بلا حد) على خادم يحتوي على {cpu_count} نواة معالج. "
            "بترك القيمة الافتراضية، يمكن لاستعلام واحد استخدام جميع الأنوية، ما يحرم بقية "
            "العمليات التي تعمل في نفس الوقت من الموارد."
        ),
        recommendation_en=(
            "Set MAXDOP following Microsoft's guidance for the core count (commonly 4-8 for "
            "most OLTP workloads on this size of server): "
            "EXEC sp_configure 'max degree of parallelism', 4; RECONFIGURE;"
        ),
        recommendation_ar=(
            "اضبط MAXDOP وفق إرشادات Microsoft بحسب عدد الأنوية (عادة بين 4-8 لمعظم أحمال OLTP "
            "على خادم بهذا الحجم): "
            "EXEC sp_configure 'max degree of parallelism', 4; RECONFIGURE;"
        ),
    )


def cost_threshold_default(**kw):
    current_value = kw["current_value"]
    return dict(
        title_en="Cost Threshold for Parallelism is at the old default",
        title_ar="إعداد Cost Threshold for Parallelism لا يزال على القيمة الافتراضية القديمة",
        description_en=(
            f"Cost threshold for parallelism is set to {current_value:.0f}, the original "
            "SQL Server default from over 20 years ago. On modern hardware this causes many "
            "small, cheap queries to go parallel unnecessarily."
        ),
        description_ar=(
            f"إعداد cost threshold for parallelism مضبوط على {current_value:.0f}، وهي القيمة "
            "الافتراضية الأصلية لـ SQL Server منذ أكثر من 20 عامًا. على الأجهزة الحديثة، يتسبب "
            "هذا في تفعيل التوازي (parallelism) لاستعلامات صغيرة وغير مكلفة دون داعٍ."
        ),
        recommendation_en=(
            "Raise it to a more modern starting point (commonly 25-50, then tune from there): "
            "EXEC sp_configure 'cost threshold for parallelism', 50; RECONFIGURE;"
        ),
        recommendation_ar=(
            "ارفع القيمة إلى نقطة بداية أحدث (عادة بين 25-50، ثم عدّل بحسب الحاجة): "
            "EXEC sp_configure 'cost threshold for parallelism', 50; RECONFIGURE;"
        ),
    )


def max_server_memory_unbounded(**kw):
    physical_memory_mb = kw["physical_memory_mb"]
    return dict(
        title_en="Max Server Memory is unbounded",
        title_ar="إعداد Max Server Memory غير محدود",
        description_en=(
            "SQL Server's max server memory is left at its default (effectively unlimited), "
            f"on a server with {physical_memory_mb:,.0f}MB of physical memory. SQL Server will "
            "keep consuming memory and can starve the OS and other processes."
        ),
        description_ar=(
            "إعداد max server memory لخدمة SQL Server مضبوط على القيمة الافتراضية (غير محدود "
            f"فعليًا)، على خادم يحتوي على {physical_memory_mb:,.0f} ميغابايت من الذاكرة "
            "الفعلية. سيستمر SQL Server في استهلاك الذاكرة وقد يحرم نظام التشغيل والعمليات "
            "الأخرى منها."
        ),
        recommendation_en=(
            "Set an explicit cap, typically leaving 4-8GB (more on larger servers) for the OS: "
            "EXEC sp_configure 'max server memory (MB)', <value>; RECONFIGURE;"
        ),
        recommendation_ar=(
            "اضبط حدًا صريحًا، بترك عادةً 4-8 غيغابايت (أكثر على الخوادم الأكبر) لنظام التشغيل: "
            "EXEC sp_configure 'max server memory (MB)', <value>; RECONFIGURE;"
        ),
    )


def log_vlf_high(**kw):
    db = kw["database_name"]
    vlf_count = kw["vlf_count"]
    return dict(
        title_en=f"High VLF count on '{db}'",
        title_ar=f"عدد مرتفع من VLF في '{db}'",
        description_en=(
            f"Database '{db}' has {vlf_count:,.0f} virtual log files (VLFs), usually caused by "
            "many small autogrow events over time. A very high VLF count slows down backups, "
            "restores, and crash recovery."
        ),
        description_ar=(
            f"تحتوي قاعدة البيانات '{db}' على {vlf_count:,.0f} ملف سجل افتراضي (VLF)، وعادة ما "
            "يكون سبب ذلك تكرار أحداث النمو التلقائي الصغيرة (autogrow) بمرور الوقت. العدد "
            "المرتفع جدًا من VLF يبطئ النسخ الاحتياطي، والاستعادة، والتعافي بعد الأعطال."
        ),
        recommendation_en=(
            "Shrink the log file once (during a maintenance window) and regrow it in a few "
            "large fixed-size steps instead of relying on repeated small autogrowths going "
            "forward - this rebuilds the VLFs with a much healthier count."
        ),
        recommendation_ar=(
            "قلّص ملف السجل مرة واحدة (خلال نافذة صيانة) ثم أعد تكبيره على دفعات كبيرة وثابتة "
            "الحجم بدلاً من الاعتماد على نمو تلقائي صغير متكرر مستقبلاً - هذا يعيد بناء VLF بعدد "
            "أكثر صحة."
        ),
    )


def log_used_high(**kw):
    db = kw["database_name"]
    pct = kw["log_used_percent"]
    return dict(
        title_en=f"Transaction log nearly full on '{db}'",
        title_ar=f"سجل المعاملات على وشك الامتلاء في '{db}'",
        description_en=(
            f"The transaction log for '{db}' is {pct:.0f}% used. If it fills completely, all "
            "writes to this database will stop until space is freed."
        ),
        description_ar=(
            f"سجل المعاملات لقاعدة البيانات '{db}' مستخدم بنسبة {pct:.0f}%. في حال امتلائه "
            "بالكامل، ستتوقف جميع عمليات الكتابة على هذه القاعدة حتى يتم تحرير مساحة."
        ),
        recommendation_en=(
            "If the recovery model is FULL, take a log backup now to truncate it. If log "
            "backups are already running on schedule, investigate what's preventing "
            "truncation (e.g. an open transaction, or replication/AG holding the log)."
        ),
        recommendation_ar=(
            "إذا كان نموذج الاسترداد FULL، خذ نسخة احتياطية للسجل الآن لتقليصه. إذا كانت النسخ "
            "الاحتياطية للسجل تعمل بالفعل حسب الجدول، تحقق مما يمنع التقليص (مثل معاملة مفتوحة، "
            "أو تكرار/AG يُبقي السجل محجوزًا)."
        ),
    )


def deadlocks_detected(**kw):
    count = kw["count"]
    lookback_minutes = kw["lookback_minutes"]
    return dict(
        title_en=f"{count} deadlock(s) detected recently",
        title_ar=f"تم رصد {count} حالة توقف تام (deadlock) مؤخرًا",
        description_en=(
            f"{count} deadlock(s) occurred in the last {lookback_minutes} minutes. A deadlock "
            "means SQL Server had to kill one session's transaction to let another proceed."
        ),
        description_ar=(
            f"حدثت {count} حالة توقف تام (deadlock) خلال آخر {lookback_minutes} دقيقة. حالة "
            "الـ deadlock تعني أن SQL Server اضطر لإنهاء معاملة إحدى الجلسات للسماح للأخرى "
            "بالمتابعة."
        ),
        recommendation_en=(
            "Open the system_health Extended Events session in SSMS (or run a targeted XE "
            "session) to view the full deadlock graph and identify the two competing queries, "
            "then align their access order or add a supporting index to break the cycle."
        ),
        recommendation_ar=(
            "افتح جلسة system_health من Extended Events في SSMS (أو شغّل جلسة XE مخصصة) لعرض "
            "الرسم البياني الكامل للـ deadlock وتحديد الاستعلامين المتنافسين، ثم وحّد ترتيب "
            "وصولهما للبيانات أو أضف فهرسًا داعمًا لكسر هذه الحلقة."
        ),
    )


def backup_full_stale(**kw):
    db = kw["database_name"]
    days = kw["days_since_backup"]
    return dict(
        title_en=f"No recent full backup for '{db}'",
        title_ar=f"لا توجد نسخة احتياطية كاملة حديثة لـ '{db}'",
        description_en=(
            f"The last full backup of '{db}' was {days:.1f} day(s) ago (or none was found). "
            "This directly determines how much data you could lose in a disaster."
        ),
        description_ar=(
            f"آخر نسخة احتياطية كاملة لقاعدة البيانات '{db}' كانت قبل {days:.1f} يومًا (أو لم "
            "يتم العثور على أي نسخة). هذا يحدد مباشرة حجم البيانات التي قد تُفقد في حال وقوع "
            "كارثة."
        ),
        recommendation_en=(
            "Confirm the backup job for this database is actually scheduled and succeeding - "
            "check msdb job history for failures, and take a full backup now if none exists."
        ),
        recommendation_ar=(
            "تأكد أن مهمة النسخ الاحتياطي لهذه القاعدة مجدولة فعليًا وتنجح - راجع سجل مهام "
            "msdb بحثًا عن أي فشل، وخذ نسخة احتياطية كاملة الآن إذا لم توجد أي نسخة."
        ),
    )


def orphaned_db_user(**kw):
    db = kw["database_name"]
    user = kw["user_name"]
    has_matching_login = kw["has_matching_login"]
    return dict(
        title_en=f"Orphaned database user '{user}' in '{db}'",
        title_ar=f"مستخدم قاعدة بيانات معزول '{user}' في '{db}'",
        description_en=(
            f"Database user '{user}' in '{db}' doesn't match any current server login by SID - "
            "typically left behind after a login was dropped and recreated, or after this "
            "database was restored/migrated from another server. Until fixed, this user can't "
            "actually log in even though it looks like it should be able to."
        ),
        description_ar=(
            f"مستخدم قاعدة البيانات '{user}' في '{db}' لا يتطابق مع أي تسجيل دخول (login) حالي "
            "على مستوى الخادم من خلال SID - وهذا يحدث عادة بعد حذف تسجيل دخول وإعادة إنشائه، أو "
            "بعد استعادة/ترحيل هذه القاعدة من خادم آخر. وإلى أن يتم إصلاح ذلك، لا يستطيع هذا "
            "المستخدم تسجيل الدخول فعليًا حتى لو بدا أنه يجب أن يكون قادرًا على ذلك."
        ),
        recommendation_en=(
            f"A server login named '{user}' currently exists - remap the user to it (see the fix below)."
            if has_matching_login
            else "No server login with this exact name exists - either create one and remap this user to it, or drop the user if it's no longer needed."
        ),
        recommendation_ar=(
            f"يوجد حاليًا تسجيل دخول على مستوى الخادم باسم '{user}' - أعد ربط المستخدم به (راجع الإصلاح أدناه)."
            if has_matching_login
            else "لا يوجد تسجيل دخول بهذا الاسم بالضبط على مستوى الخادم - أنشئ واحدًا وأعد الربط، أو احذف المستخدم إذا لم يكن مطلوبًا بعد الآن."
        ),
    )


def duplicate_index_debt(**kw):
    total = kw["total_count"]
    resolved = kw["resolved_count"]
    ambiguous = kw["ambiguous_count"]
    db = kw["database_name"]
    tail = (
        f" {ambiguous} of them {'is' if ambiguous == 1 else 'are'} tied on usage and "
        f"{'needs' if ambiguous == 1 else 'need'} a manual look."
        if ambiguous
        else ""
    )
    tail_ar = (
        f" {ambiguous} منها متقاربة في الاستخدام وتحتاج مراجعة يدوية."
        if ambiguous
        else ""
    )
    return dict(
        title_en=f"{total} duplicate index group(s) in '{db}'",
        title_ar=f"{total} مجموعة فهارس مكررة في '{db}'",
        description_en=(
            f"{total} group(s) of indexes in '{db}' share the exact same key columns on the same "
            f"table - each one adds identical write overhead with no additional read benefit "
            f"over the other. {resolved} of these have a clear usage difference and a "
            f"ready-to-run fix below.{tail}"
        ),
        description_ar=(
            f"يوجد في '{db}' {total} مجموعة فهارس تتشارك تمامًا نفس أعمدة المفتاح على نفس "
            f"الجدول - كل واحدة منها تضيف عبء كتابة مماثل دون أي فائدة إضافية في القراءة عن "
            f"الأخرى. لدى {resolved} منها فرق واضح في الاستخدام وإصلاح جاهز للتنفيذ أدناه.{tail_ar}"
        ),
        recommendation_en=(
            "Review each group - if unsure, confirm which index application code/query plans "
            "actually reference - then disable (not drop) the redundant one first and watch for "
            "a full workload cycle before dropping it for good."
        ),
        recommendation_ar=(
            "راجع كل مجموعة - وإذا لم تكن متأكدًا، تحقق من الفهرس الذي يستخدمه فعليًا كود "
            "التطبيق أو خطط الاستعلامات - ثم عطّل (لا تحذف) الفهرس الزائد أولًا وراقب دورة عمل "
            "كاملة قبل حذفه بشكل نهائي."
        ),
    )


def duplicate_stored_object_debt(**kw):
    db = kw["database_name"]
    n = kw["group_count"]
    return dict(
        title_en=f"{n} duplicate stored procedure/function group(s) in '{db}'",
        title_ar=f"{n} مجموعة إجراءات/دوال مخزّنة مكررة في '{db}'",
        description_en=(
            f"{n} group(s) of stored procedures/functions in '{db}' have identical bodies "
            "(ignoring whitespace and comments) - likely copy-pasted rather than shared through "
            "a common object, which means a future bug fix applied to one copy can silently "
            "miss the other(s)."
        ),
        description_ar=(
            f"يوجد في '{db}' {n} مجموعة إجراءات/دوال مخزّنة تحتوي على نص مطابق تمامًا (بصرف "
            "النظر عن المسافات والتعليقات) - وهذا يشير غالبًا إلى نسخ ولصق بدلاً من مشاركة عبر "
            "عنصر واحد مشترك، ما يعني أن أي إصلاح مستقبلي يُطبَّق على نسخة واحدة قد لا يصل "
            "للنسخ الأخرى دون أن يلاحظ أحد ذلك."
        ),
        recommendation_en=(
            "Confirm every copy is still actually called from somewhere before consolidating "
            "into one shared object and updating callers - dropping blindly can break whichever "
            "caller wasn't checked."
        ),
        recommendation_ar=(
            "تأكد أن كل نسخة لا تزال مستخدَمة فعليًا من مكان ما قبل دمجها في عنصر واحد مشترك "
            "وتحديث المستدعين لها - فالحذف دون تحقق قد يعطّل أي مستدعٍ لم تتم مراجعته."
        ),
    )


def unused_procedure_debt(**kw):
    db = kw["database_name"]
    n = kw["unused_count"]
    uptime_days = kw["uptime_days"]
    return dict(
        title_en=f"{n} stored procedure(s) not executed since last restart in '{db}'",
        title_ar=f"{n} إجراء(ات) مخزّنة لم تُنفَّذ منذ آخر إعادة تشغيل في '{db}'",
        description_en=(
            f"{n} stored procedure(s) in '{db}' have not executed even once in the "
            f"{uptime_days:.0f} day(s) since this server last started. This doesn't prove "
            "they're dead code - a procedure tied to a quarterly or annual job would look "
            f"identical - but it's worth a look if {uptime_days:.0f} days is longer than a full "
            "business cycle for this database."
        ),
        description_ar=(
            f"يوجد في '{db}' {n} إجراء(ات) مخزّنة لم تُنفَّذ ولا مرة واحدة خلال "
            f"{uptime_days:.0f} يومًا منذ آخر بدء تشغيل لهذا الخادم. هذا لا يثبت أنها كود ميت - "
            "فإجراء مرتبط بمهمة ربع سنوية أو سنوية سيبدو مماثلاً - لكنه يستحق المراجعة إذا كانت "
            f"{uptime_days:.0f} يومًا أطول من دورة عمل كاملة لهذه القاعدة."
        ),
        recommendation_en=(
            "Cross-check against application code and scheduled jobs before dropping anything - "
            "a false positive here just means it runs less often than this server's current "
            "uptime, not that it's actually unused."
        ),
        recommendation_ar=(
            "راجع كود التطبيق والمهام المجدولة قبل حذف أي شيء - فالنتيجة الإيجابية الخاطئة هنا "
            "تعني فقط أنه ينفَّذ بوتيرة أقل من مدة تشغيل الخادم الحالية، لا أنه غير مستخدم فعليًا."
        ),
    )


def backup_log_stale(**kw):
    db = kw["database_name"]
    hours = kw["hours_since_backup"]
    return dict(
        title_en=f"Log backups behind schedule on '{db}'",
        title_ar=f"النسخ الاحتياطي للسجل متأخر عن الجدول في '{db}'",
        description_en=(
            f"'{db}' uses the FULL recovery model but its last log backup was {hours:.1f} "
            "hour(s) ago. This both risks data loss (larger recovery point gap) and lets the "
            "transaction log grow unchecked."
        ),
        description_ar=(
            f"تستخدم قاعدة البيانات '{db}' نموذج الاسترداد FULL، لكن آخر نسخة احتياطية للسجل "
            f"كانت قبل {hours:.1f} ساعة. هذا يزيد من خطر فقدان البيانات (فجوة أكبر في نقطة "
            "الاسترداد) ويسمح لسجل المعاملات بالنمو دون ضبط."
        ),
        recommendation_en=(
            "Confirm the log backup job's schedule matches your actual RPO requirement, and "
            "check msdb job history for recent failures on this database's log backup step."
        ),
        recommendation_ar=(
            "تأكد أن جدولة مهمة النسخ الاحتياطي للسجل تتوافق مع متطلبات نقطة الاسترداد (RPO) "
            "الفعلية لديكم، وراجع سجل مهام msdb بحثًا عن أي فشل حديث في خطوة نسخ السجل لهذه "
            "القاعدة."
        ),
    )


def heap_table_debt(**kw):
    db = kw["database_name"]
    n = kw["heap_count"]
    return dict(
        title_en=f"{n} heap table(s) with no clustered index in '{db}'",
        title_ar=f"{n} جدول(ات) بلا فهرس متجمّع (heap) في '{db}'",
        description_en=(
            f"{n} table(s) in '{db}' with at least 1,000 rows have no clustered "
            "index - SQL Server stores these as unordered heaps, so even a single-row lookup by a "
            "nonclustered index tends to fall back toward a full scan, and updates are more prone "
            "to forwarded-record overhead over time."
        ),
        description_ar=(
            f"يحتوي '{db}' على {n} جدول(ات) بها 1,000 صف أو أكثر بلا فهرس "
            "متجمّع (clustered index) - يخزّنها SQL Server كأكوام (heap) غير مرتّبة، لذا حتى "
            "البحث عن صف واحد عبر فهرس غير متجمّع يميل نحو مسح كامل، وتزيد التحديثات من عبء "
            "السجلات المُعاد توجيهها (forwarded records) مع مرور الوقت."
        ),
        recommendation_en=(
            "Choosing a clustering key needs to know each table's real access pattern (what it's "
            "most commonly filtered, joined, or sorted on) - there's no generic fix here, but "
            "these are the candidates worth reviewing first."
        ),
        recommendation_ar=(
            "اختيار مفتاح التجميع (clustering key) يتطلب معرفة نمط الوصول الفعلي لكل جدول (ما "
            "يُستخدم غالبًا للتصفية أو الربط أو الترتيب) - لا يوجد إصلاح عام هنا، لكن هذه أفضل "
            "المرشحين للمراجعة أولًا."
        ),
    )


def untrusted_constraint_debt(**kw):
    db = kw["database_name"]
    n = kw["constraint_count"]
    return dict(
        title_en=f"{n} untrusted constraint(s) in '{db}'",
        title_ar=f"{n} قيد(ود) غير موثوق(ة) في '{db}'",
        description_en=(
            f"{n} foreign key or check constraint(s) in '{db}' are marked NOT TRUSTED - meaning "
            "SQL Server can't rely on them when simplifying query plans, and their untrusted "
            "state usually means rows that violate the constraint may already be sitting in the "
            "table from before it was added (typically via WITH NOCHECK) or from a bulk load."
        ),
        description_ar=(
            f"يوجد في '{db}' {n} قيد(ود) مفتاح خارجي أو فحص (check) مُعلَّم كـ NOT TRUSTED - وهذا "
            "يعني أن SQL Server لا يمكنه الاعتماد عليها عند تبسيط خطط الاستعلامات، وحالة عدم "
            "الثقة هذه تعني عادةً أن صفوفًا مخالفة للقيد قد تكون موجودة أصلاً في الجدول من قبل "
            "إضافته (عادةً عبر WITH NOCHECK) أو من عملية تحميل مجمّع (bulk load)."
        ),
        recommendation_en=(
            "Re-validating with CHECK CHECK CONSTRAINT will fail loudly if any existing row "
            "actually violates it - which is useful information, not just a formality - and the "
            "full-table scan it runs to verify should be timed for a low-activity window."
        ),
        recommendation_ar=(
            "إعادة التحقق عبر CHECK CHECK CONSTRAINT ستفشل بوضوح إذا كان أي صف موجود يخالف القيد "
            "فعليًا - وهذه معلومة مفيدة لا مجرد إجراء شكلي - ويجب توقيت المسح الكامل للجدول الذي "
            "تنفّذه هذه العملية للتحقق في نافذة نشاط منخفض."
        ),
    )


def unindexed_foreign_key_debt(**kw):
    db = kw["database_name"]
    n = kw["fk_count"]
    return dict(
        title_en=f"{n} foreign key(s) with no supporting index in '{db}'",
        title_ar=f"{n} مفتاح(مفاتيح) خارجي(ة) بلا فهرس داعم في '{db}'",
        description_en=(
            f"{n} foreign key(s) in '{db}' have no index covering their referencing (child-side) "
            "columns. Without one, SQL Server has to scan the entire child table every time a row "
            "is updated or deleted on the parent side to check for dependents - a well-known cause "
            "of blocking that looks unrelated to the table actually being modified."
        ),
        description_ar=(
            f"يوجد في '{db}' {n} مفتاح(مفاتيح) خارجي(ة) بلا فهرس يغطي أعمدتها المرجعية (في "
            "الجدول التابع). بدون ذلك، يضطر SQL Server لمسح الجدول التابع بالكامل في كل مرة يتم "
            "فيها تحديث أو حذف صف في الجدول الأصل للتحقق من التبعيات - وهذا سبب معروف لحالات "
            "الحجب (blocking) التي تبدو غير مرتبطة بالجدول الذي يُعدَّل فعليًا."
        ),
        recommendation_en=(
            "Add an index on the referencing columns for each foreign key below - this is a "
            "standard, low-risk addition (an index, not a schema change), though it's still worth "
            "checking write-heavy tables for how many indexes they already carry first."
        ),
        recommendation_ar=(
            "أضف فهرسًا على الأعمدة المرجعية لكل مفتاح خارجي أدناه - هذه إضافة قياسية منخفضة "
            "الخطورة (فهرس، لا تعديل في المخطط)، مع ذلك يستحسن التحقق أولاً من عدد الفهارس "
            "الموجودة مسبقًا على الجداول كثيفة الكتابة."
        ),
    )


def sysadmin_membership_audit(**kw):
    n = kw["login_count"]
    names = kw["login_names"]
    sample = ", ".join(names[:10]) + ("..." if len(names) > 10 else "")
    return dict(
        title_en=f"{n} login(s) hold sysadmin membership",
        title_ar=f"{n} تسجيل(ات) دخول يمتلكون عضوية sysadmin",
        description_en=(
            f"{n} server login(s) currently hold full sysadmin membership: {sample}. A couple of "
            "dedicated DBA logins (plus 'sa') here is normal - this is a visibility report, not a "
            "judgment, but a long or unreviewed list is worth a periodic look since sysadmin grants "
            "unrestricted access to every database on the instance."
        ),
        description_ar=(
            f"يمتلك حاليًا {n} تسجيل(ات) دخول على مستوى الخادم عضوية sysadmin الكاملة: {sample}. "
            "وجود عدد قليل من تسجيلات دخول DBA مخصّصة (بالإضافة إلى 'sa') أمر طبيعي - هذا تقرير "
            "توضيحي لا حكم قطعي، لكن قائمة طويلة أو غير مُراجعة تستحق نظرة دورية لأن sysadmin يمنح "
            "وصولاً غير مقيّد لكل قاعدة بيانات على المثيل."
        ),
        recommendation_en=(
            "Review the list against who actually needs full instance-wide administrative access "
            "today - removing sysadmin from a login is a real judgment call with no safe generic "
            "script, so this is deliberately reported without a fix to run."
        ),
        recommendation_ar=(
            "راجع القائمة مقارنةً بمن يحتاج فعليًا إلى صلاحية إدارية كاملة على مستوى المثيل حاليًا "
            "- إزالة عضوية sysadmin من تسجيل دخول قرار حقيقي يتطلب تقديرًا ولا يوجد سكريبت عام آمن "
            "له، لذا يُعرض هذا التقرير عمدًا بدون إصلاح جاهز للتنفيذ."
        ),
    )
