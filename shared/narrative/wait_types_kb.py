"""
A small curated set of the most common, well-documented SQL Server wait
types (matching well-known DBA references like Paul Randal's and Glenn
Berry's wait-stats guides). This is the guaranteed fallback - always
available even with the LLM off - for the wait types people actually see
day to day. Anything not in here gets a generic baseline and leans more on
the LLM (see wait_types.py router), since there are literally hundreds of
documented SQL Server wait types and hand-writing all of them isn't
practical for v1.
"""
from __future__ import annotations

WAIT_TYPE_KB: dict[str, dict[str, str]] = {
    "PAGEIOLATCH_SH": {
        "explanation_en": "Waiting to read a data page from disk into memory (shared access, e.g. for a SELECT).",
        "explanation_ar": "انتظار قراءة صفحة بيانات من القرص إلى الذاكرة (وصول مشترك، مثل عملية SELECT).",
        "guidance_en": "High values usually point to slow storage or a buffer pool that's too small for the workload - not normally something you fix in the query itself.",
        "guidance_ar": "القيم المرتفعة عادةً تشير إلى تخزين بطيء أو ذاكرة تخزين مؤقت (buffer pool) صغيرة جدًا لحجم العمل - غالبًا لا يتم إصلاحها من داخل الاستعلام نفسه.",
    },
    "PAGEIOLATCH_EX": {
        "explanation_en": "Same as PAGEIOLATCH_SH but for exclusive access (e.g. while modifying a page).",
        "explanation_ar": "مثل PAGEIOLATCH_SH لكن للوصول الحصري (مثلاً أثناء تعديل صفحة).",
        "guidance_en": "High values point to the same storage/memory pressure causes as PAGEIOLATCH_SH.",
        "guidance_ar": "القيم المرتفعة تشير إلى نفس أسباب ضغط التخزين/الذاكرة الخاصة بـ PAGEIOLATCH_SH.",
    },
    "PAGELATCH_EX": {
        "explanation_en": "Waiting for exclusive access to a page already in memory (not disk I/O) - common on tempdb allocation pages under heavy concurrent load.",
        "explanation_ar": "انتظار وصول حصري لصفحة موجودة بالفعل في الذاكرة (وليس إدخال/إخراج القرص) - شائع على صفحات تخصيص tempdb تحت حمل تزامني عالٍ.",
        "guidance_en": "If this is high and concentrated on tempdb, adding more tempdb data files (see our tempdb file count finding) is the standard fix.",
        "guidance_ar": "إذا كانت مرتفعة ومركزة على tempdb، فإن إضافة المزيد من ملفات بيانات tempdb (راجع نتيجة عدد ملفات tempdb) هو الحل المعتاد.",
    },
    "PAGELATCH_SH": {
        "explanation_en": "Same as PAGELATCH_EX but for shared (read) access to an in-memory page.",
        "explanation_ar": "مثل PAGELATCH_EX لكن للوصول المشترك (القراءة) لصفحة في الذاكرة.",
        "guidance_en": "Usually less concerning than the exclusive version; investigate if consistently high.",
        "guidance_ar": "عادةً أقل إثارة للقلق من النسخة الحصرية؛ يستحق التحقيق إذا كانت مرتفعة باستمرار.",
    },
    "WRITELOG": {
        "explanation_en": "Waiting for a transaction log write to be confirmed on disk.",
        "explanation_ar": "انتظار تأكيد كتابة سجل المعاملات على القرص.",
        "guidance_en": "High values usually mean the storage holding the transaction log is too slow, or too many small transactions are committing individually.",
        "guidance_ar": "القيم المرتفعة عادةً تعني أن التخزين الذي يحمل سجل المعاملات بطيء جدًا، أو أن هناك عددًا كبيرًا من المعاملات الصغيرة يتم تأكيدها بشكل فردي.",
    },
    "CXPACKET": {
        "explanation_en": "A parallel query's threads waiting on each other to synchronize.",
        "explanation_ar": "خيوط تنفيذ استعلام متوازٍ تنتظر بعضها البعض للتزامن.",
        "guidance_en": "Some CXPACKET is normal for genuinely large queries. Consistently high values often mean MAXDOP or cost threshold for parallelism need tuning.",
        "guidance_ar": "بعض CXPACKET أمر طبيعي للاستعلامات الكبيرة فعليًا. القيم المرتفعة باستمرار غالبًا تعني أن MAXDOP أو cost threshold for parallelism بحاجة إلى ضبط.",
    },
    "CXCONSUMER": {
        "explanation_en": "Similar to CXPACKET - a parallel query thread waiting for work from another thread. Considered slightly less concerning than CXPACKET.",
        "explanation_ar": "مشابه لـ CXPACKET - خيط تنفيذ في استعلام متوازٍ ينتظر عملًا من خيط آخر. يُعتبر أقل إثارة للقلق قليلًا من CXPACKET.",
        "guidance_en": "Same tuning direction as CXPACKET - check MAXDOP and cost threshold for parallelism if consistently high.",
        "guidance_ar": "نفس اتجاه الضبط الخاص بـ CXPACKET - راجع MAXDOP و cost threshold for parallelism إذا كانت مرتفعة باستمرار.",
    },
    "LATCH_EX": {
        "explanation_en": "Waiting for exclusive access to an internal in-memory structure (not a user-visible lock).",
        "explanation_ar": "انتظار وصول حصري لبنية داخلية في الذاكرة (ليست قفلًا مرئيًا للمستخدم).",
        "guidance_en": "Often tempdb or internal-structure contention under concurrent load - investigate alongside PAGELATCH waits.",
        "guidance_ar": "غالبًا ما يكون تنافسًا على tempdb أو بنية داخلية تحت حمل تزامني - يستحق التحقيق جنبًا إلى جنب مع انتظارات PAGELATCH.",
    },
    "LATCH_SH": {
        "explanation_en": "Same as LATCH_EX but for shared access.",
        "explanation_ar": "مثل LATCH_EX لكن للوصول المشترك.",
        "guidance_en": "Usually less concerning than LATCH_EX; investigate if consistently high.",
        "guidance_ar": "عادةً أقل إثارة للقلق من LATCH_EX؛ يستحق التحقيق إذا كانت مرتفعة باستمرار.",
    },
    "SOS_SCHEDULER_YIELD": {
        "explanation_en": "A query voluntarily yielded the CPU to let another task run, and is waiting its turn again.",
        "explanation_ar": "استعلام تنازل طوعًا عن المعالج للسماح لمهمة أخرى بالعمل، وهو الآن ينتظر دوره مرة أخرى.",
        "guidance_en": "High values usually indicate genuine CPU pressure - check the CPU utilization stat above.",
        "guidance_ar": "القيم المرتفعة عادةً تشير إلى ضغط حقيقي على المعالج - راجع مؤشر استخدام المعالج أعلاه.",
    },
    "THREADPOOL": {
        "explanation_en": "Waiting for a worker thread to become available - SQL Server has run out of free worker threads.",
        "explanation_ar": "انتظار توفر خيط عامل (worker thread) - نفدت خيوط SQL Server العاملة المتاحة.",
        "guidance_en": "Any sustained value here is a real problem - usually means max worker threads is too low or there's a blocking chain tying up workers.",
        "guidance_ar": "أي قيمة مستمرة هنا هي مشكلة حقيقية - عادةً تعني أن max worker threads منخفض جدًا أو أن هناك سلسلة حجب تُشغل الخيوط العاملة.",
    },
    "RESOURCE_SEMAPHORE": {
        "explanation_en": "A query is waiting for memory to be granted before it can start executing.",
        "explanation_ar": "استعلام ينتظر منح ذاكرة قبل أن يتمكن من بدء التنفيذ.",
        "guidance_en": "Points to memory pressure - often from queries requesting large memory grants (big sorts/hashes) competing for a limited pool.",
        "guidance_ar": "يشير إلى ضغط في الذاكرة - غالبًا من استعلامات تطلب مساحات ذاكرة كبيرة (فرز أو تجزئة ضخمة) تتنافس على مساحة محدودة.",
    },
    "ASYNC_NETWORK_IO": {
        "explanation_en": "SQL Server is waiting for the client application to consume (read) results it already sent.",
        "explanation_ar": "SQL Server ينتظر أن يستهلك (يقرأ) تطبيق العميل النتائج التي أرسلها بالفعل.",
        "guidance_en": "Usually a client-side issue - the application is processing rows too slowly (e.g. row-by-row processing) - not a server-side problem to fix.",
        "guidance_ar": "غالبًا ما تكون المشكلة من جانب العميل - التطبيق يعالج الصفوف ببطء شديد (مثل المعالجة صفًا صفًا) - وليست مشكلة يتم إصلاحها من جانب الخادم.",
    },
    "LCK_M_X": {
        "explanation_en": "Waiting to acquire an exclusive lock, blocked by another session.",
        "explanation_ar": "انتظار الحصول على قفل حصري، محجوب بواسطة جلسة أخرى.",
        "guidance_en": "This is genuine blocking - check the Findings page for an active blocking-chain finding.",
        "guidance_ar": "هذا حجب حقيقي - راجع صفحة النتائج بحثًا عن نتيجة حجب نشطة (blocking chain).",
    },
    "LCK_M_S": {
        "explanation_en": "Waiting to acquire a shared (read) lock, blocked by another session holding an incompatible lock.",
        "explanation_ar": "انتظار الحصول على قفل مشترك (للقراءة)، محجوب بجلسة أخرى تحمل قفلًا غير متوافق.",
        "guidance_en": "Genuine blocking - check the Findings page for an active blocking-chain finding.",
        "guidance_ar": "حجب حقيقي - راجع صفحة النتائج بحثًا عن نتيجة حجب نشطة (blocking chain).",
    },
    "MEMORY_ALLOCATION_EXT": {
        "explanation_en": "Internal wait while SQL Server allocates memory for its own use.",
        "explanation_ar": "انتظار داخلي أثناء تخصيص SQL Server للذاكرة لاستخدامه الخاص.",
        "guidance_en": "Usually trivial and brief. Only worth investigating if it's consistently one of the very top waits.",
        "guidance_ar": "عادةً بسيط وقصير. يستحق التحقيق فقط إذا كان باستمرار من أعلى الانتظارات فعليًا.",
    },
    "OLEDB": {
        "explanation_en": "Waiting on a call through an OLE DB provider - typically a linked server or a distributed/remote query.",
        "explanation_ar": "انتظار استدعاء عبر مزوّد OLE DB - عادةً خادم مرتبط (linked server) أو استعلام موزّع/عن بُعد.",
        "guidance_en": "If unexpectedly high, find out what's calling a linked server - it's often unintentional and worth removing or optimizing.",
        "guidance_ar": "إذا كانت مرتفعة بشكل غير متوقع، حدد ما الذي يستدعي خادمًا مرتبطًا - غالبًا يكون ذلك غير مقصود ويستحق الإزالة أو التحسين.",
    },
    "IO_COMPLETION": {
        "explanation_en": "Waiting on a non-data-page disk I/O to complete (e.g. reading from a backup file).",
        "explanation_ar": "انتظار اكتمال عملية إدخال/إخراج على القرص لا تخص صفحة بيانات (مثل القراءة من ملف نسخة احتياطية).",
        "guidance_en": "Usually tied to backup/restore or bulk operations - check what maintenance jobs might be running.",
        "guidance_ar": "عادةً مرتبط بعمليات النسخ الاحتياطي/الاستعادة أو العمليات الجماعية - تحقق من مهام الصيانة التي قد تكون قيد التشغيل.",
    },
    "PREEMPTIVE_OS_AUTHENTICATIONOPS": {
        "explanation_en": "SQL Server waiting on the Windows OS to complete an authentication operation (e.g. Active Directory / Kerberos).",
        "explanation_ar": "SQL Server ينتظر نظام تشغيل Windows لإتمام عملية مصادقة (مثل Active Directory أو Kerberos).",
        "guidance_en": "High values can point to slow domain controller response times, not a SQL Server problem itself.",
        "guidance_ar": "القيم المرتفعة قد تشير إلى بطء استجابة وحدة تحكم النطاق (domain controller)، وليست مشكلة في SQL Server نفسه.",
    },
    "PREEMPTIVE_OS_QUERYREGISTRY": {
        "explanation_en": "SQL Server waiting on a Windows registry read.",
        "explanation_ar": "SQL Server ينتظر قراءة من سجل Windows (registry).",
        "guidance_en": "Usually trivial and brief - rarely worth investigating unless persistently at the top.",
        "guidance_ar": "عادةً بسيط وقصير - نادرًا ما يستحق التحقيق إلا إذا كان باستمرار في المقدمة.",
    },
    "PREEMPTIVE_XE_GETTARGETSTATE": {
        "explanation_en": "Internal wait related to Extended Events session state.",
        "explanation_ar": "انتظار داخلي متعلق بحالة جلسة Extended Events.",
        "guidance_en": "Almost always trivial and safe to ignore.",
        "guidance_ar": "يكاد يكون دائمًا بسيطًا وآمنًا للتجاهل.",
    },
}
