"""
A small curated knowledge base of T-SQL anti-patterns, embedded once into
Qdrant, and searched at analysis time so a flagged query gets a plain-language
explanation + fix template instead of a raw DMV warning code.

This is deliberately a *retrieval* step, not a general LLM call: fast,
deterministic-ish, and works fully offline once the embedding model has been
baked into the image at build time.
"""
from __future__ import annotations

import logging

from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels
from sentence_transformers import SentenceTransformer

from shared.config import QdrantConfig

logger = logging.getLogger(__name__)

_embedder: SentenceTransformer | None = None
_client: QdrantClient | None = None

# id, pattern description (used as the embedding text), plain-language fix (en/ar)
KNOWLEDGE_BASE = [
    {
        "key": "select_star",
        "pattern": "query uses SELECT * instead of an explicit column list",
        "fix_en": "List only the columns the application actually needs. SELECT * pulls extra "
                  "columns over the network, defeats covering indexes, and breaks silently when "
                  "the table changes shape.",
        "fix_ar": "اذكر فقط الأعمدة التي يحتاجها التطبيق فعليًا. استخدام SELECT * ينقل أعمدة زائدة "
                  "عبر الشبكة، ويمنع الاستفادة من الفهارس التغطوية، ويسبب أعطالًا صامتة عند تغيّر شكل الجدول.",
    },
    {
        "key": "nolock_hint",
        "pattern": "query uses the NOLOCK / READUNCOMMITTED hint",
        "fix_en": "NOLOCK allows dirty, duplicate, or missing reads. If the goal is reducing "
                  "blocking, switch the database to READ_COMMITTED_SNAPSHOT instead - it gives "
                  "consistent reads without the correctness risk.",
        "fix_ar": "يسمح NOLOCK بقراءات غير متسقة أو مكررة أو مفقودة. إذا كان الهدف تقليل الحجب "
                  "(blocking)، فعّل خيار READ_COMMITTED_SNAPSHOT بدلاً من ذلك للحصول على قراءات "
                  "متّسقة دون هذه المخاطر.",
    },
    {
        "key": "scalar_udf_in_predicate",
        "pattern": "a scalar user-defined function is called inside a WHERE or JOIN predicate",
        "fix_en": "Scalar UDFs in predicates usually force a row-by-row scan and block index "
                  "seeks. Inline the logic, use a computed persisted column with an index on it, "
                  "or rewrite as an inline table-valued function.",
        "fix_ar": "استخدام دالة قياسية (scalar UDF) داخل شرط WHERE أو JOIN غالبًا يجبر المحرك على "
                  "فحص كل صف ويمنع استخدام الفهرس. أدرج المنطق مباشرة، أو استخدم عمودًا محسوبًا "
                  "دائمًا (persisted) مع فهرس عليه، أو أعد كتابتها كدالة جدولية inline.",
    },
    {
        "key": "non_sargable_predicate",
        "pattern": "a function or calculation is applied to a column inside WHERE, making the "
                   "predicate non-SARGable so the optimizer cannot seek an index",
        "fix_en": "Rewrite the predicate so the column is bare on one side (e.g. compare a date "
                  "range instead of wrapping the column in a function). This lets the optimizer "
                  "seek instead of scan.",
        "fix_ar": "أعد صياغة الشرط بحيث يكون العمود بدون تعديل في أحد جانبي المقارنة (مثلاً استخدم "
                  "نطاق تاريخ بدل تطبيق دالة على العمود). هذا يسمح للمحسّن باستخدام seek بدل scan.",
    },
    {
        "key": "implicit_conversion",
        "pattern": "the execution plan shows an implicit data type conversion between a filtered "
                   "or joined column and its comparison value",
        "fix_en": "The column's data type does not match the literal/parameter or the other side "
                  "of the join. Fix the parameter type in the application, or align the column "
                  "types - implicit conversions silently disable index seeks.",
        "fix_ar": "نوع بيانات العمود لا يطابق القيمة المقارنة أو الطرف الآخر من الـ JOIN. صحّح نوع "
                  "المعامل (parameter) في التطبيق أو وحّد أنواع الأعمدة - التحويل الضمني يعطّل "
                  "استخدام الفهرس دون تحذير واضح.",
    },
    {
        "key": "missing_index",
        "pattern": "SQL Server's missing index DMVs report a high-impact index that would "
                   "significantly reduce the cost of this query",
        "fix_en": "Review the suggested index columns (equality columns first, then inequality, "
                  "then included columns), check it doesn't duplicate an existing index, and "
                  "test its write-cost impact before creating it in production.",
        "fix_ar": "راجع أعمدة الفهرس المقترح (أعمدة المساواة أولاً، ثم عدم المساواة، ثم الأعمدة "
                  "المضمّنة)، تأكد أنه لا يكرر فهرسًا موجودًا، واختبر أثره على تكلفة الكتابة قبل "
                  "إنشائه في بيئة الإنتاج.",
    },
    {
        "key": "tempdb_spill",
        "pattern": "the execution plan spills a sort or hash operation to tempdb because the "
                   "memory grant was insufficient",
        "fix_en": "Usually caused by stale statistics leading to a bad memory grant estimate, or "
                  "genuinely large intermediate result sets. Update statistics first; if it "
                  "persists, consider reducing the row set earlier in the query or batching it.",
        "fix_ar": "غالبًا سببه إحصائيات قديمة أدت إلى تقدير خاطئ لحجم الذاكرة المخصصة، أو نتائج "
                  "وسيطة كبيرة فعليًا. حدّث الإحصائيات أولاً، وإن استمرت المشكلة ففكر في تقليل عدد "
                  "الصفوف مبكرًا في الاستعلام أو تقسيمه إلى دفعات.",
    },
    {
        "key": "cursor_rbar",
        "pattern": "the code uses a T-SQL cursor or WHILE loop to process rows one at a time "
                   "(row-by-agonizing-row) instead of a set-based operation",
        "fix_en": "Rewrite as a single set-based UPDATE/INSERT/SELECT wherever possible. Cursors "
                  "are appropriate only for genuinely sequential, small administrative tasks.",
        "fix_ar": "أعد الكتابة كعملية UPDATE/INSERT/SELECT واحدة تعتمد على المجموعات (set-based) "
                  "كلما أمكن. الـ cursor مناسب فقط للمهام الإدارية الصغيرة المتسلسلة فعليًا.",
    },
    {
        "key": "unused_duplicate_index",
        "pattern": "an index has very high writes but near-zero reads, or overlaps heavily with "
                   "another index on the same table",
        "fix_en": "Every unused or duplicate index still costs a write on every INSERT/UPDATE/"
                  "DELETE. Confirm with a full usage-stats history, then drop or consolidate it.",
        "fix_ar": "أي فهرس غير مستخدم أو مكرر ما زال يُكلّف كتابة إضافية عند كل عملية INSERT/UPDATE/"
                  "DELETE. تأكد بمراجعة سجل استخدام كامل، ثم احذفه أو ادمجه مع فهرس آخر.",
    },
    # --- v2 "microscopic" query analysis additions ---
    {
        "key": "leading_wildcard_like",
        "pattern": "a LIKE predicate starts with a leading % wildcard",
        "fix_en": "A leading wildcard (LIKE '%value') can never use a standard b-tree index seek - "
                  "SQL Server has to scan every row and test the pattern. If this is a search-box "
                  "feature, consider Full-Text Search, a trigram/computed-column index, or reversing "
                  "the string logic (e.g. a REVERSE()-based computed column) if searching by suffix "
                  "is genuinely required.",
        "fix_ar": "لا يمكن لبادئة % في بداية شرط LIKE استخدام seek في فهرس b-tree عادي - يضطر "
                  "SQL Server لفحص كل صف واختبار النمط. إذا كانت هذه ميزة بحث، فكّر في Full-Text "
                  "Search أو فهرس trigram/عمود محسوب، أو إعادة صياغة المنطق (مثل عمود محسوب باستخدام "
                  "REVERSE()) إذا كان البحث باللاحقة مطلوبًا فعليًا.",
    },
    {
        "key": "insert_without_column_list",
        "pattern": "an INSERT statement omits the explicit column list",
        "fix_en": "List the target columns explicitly: INSERT INTO table (col1, col2, ...) VALUES "
                  "(...). Without it, this statement silently breaks or inserts into the wrong "
                  "column the next time the table's column order changes.",
        "fix_ar": "اذكر الأعمدة المستهدفة صراحة: INSERT INTO table (col1, col2, ...) VALUES (...). "
                  "بدون ذلك، سينكسر هذا الاستعلام بصمت أو يُدرج في العمود الخاطئ عند تغيّر ترتيب "
                  "أعمدة الجدول مستقبلاً.",
    },
    {
        "key": "full_table_update_no_where",
        "pattern": "an UPDATE statement has no WHERE clause and no FROM/JOIN scoping, so it "
                   "unconditionally rewrites every row in the table",
        "fix_en": "This UPDATE has no WHERE clause (and isn't scoped by a JOIN), so it updates "
                  "EVERY row in the table every time it runs. Confirm this is genuinely intentional "
                  "(a full-table maintenance operation) - if not, add the missing WHERE condition. "
                  "Even when intentional, consider batching (UPDATE TOP (n) ... in a loop) on a large "
                  "table to reduce lock duration and transaction log growth.",
        "fix_ar": "لا يحتوي هذا الاستعلام UPDATE على شرط WHERE (ولا يخضع لتقييد عبر JOIN)، لذا فهو "
                  "يحدّث كل صف في الجدول في كل مرة يُنفَّذ فيها. تأكد أن هذا مقصود فعلاً (عملية صيانة "
                  "شاملة) - وإن لم يكن كذلك، أضف شرط WHERE المفقود. حتى عند التعمّد، فكّر في التقسيم "
                  "على دفعات (UPDATE TOP (n) ضمن حلقة) على جدول كبير لتقليل مدة القفل ونمو سجل "
                  "المعاملات.",
    },
    {
        "key": "full_table_delete_no_where",
        "pattern": "a DELETE FROM statement has no WHERE clause and no JOIN scoping, so it "
                   "unconditionally removes every row in the table",
        "fix_en": "This DELETE has no WHERE clause (and isn't scoped by a JOIN), so it removes EVERY "
                  "row in the table every time it runs. Confirm this is genuinely intentional - if "
                  "you meant to empty the table entirely and don't need the delete to be rolled back "
                  "row-by-row, TRUNCATE TABLE is far cheaper; if only some rows should go, add the "
                  "missing WHERE condition before this runs again.",
        "fix_ar": "لا يحتوي هذا الاستعلام DELETE على شرط WHERE (ولا يخضع لتقييد عبر JOIN)، لذا فهو "
                  "يحذف كل صف في الجدول في كل مرة يُنفَّذ فيها. تأكد أن هذا مقصود فعلاً - إذا كان "
                  "الهدف إفراغ الجدول بالكامل ولا تحتاج إلى تراجع صف بصف، فإن TRUNCATE TABLE أرخص "
                  "بكثير؛ وإذا كان يجب حذف بعض الصفوف فقط، أضف شرط WHERE المفقود قبل التنفيذ التالي.",
    },
    {
        "key": "heap_table_scan",
        "pattern": "the execution plan performs a full Table Scan, meaning the table is a heap "
                   "with no clustered index",
        "fix_en": "This table has no clustered index (a 'heap'), so any scan reads the whole table "
                  "with no order to exploit. Adding an appropriate clustered index (typically on the "
                  "primary key or the most common range/order-by column) usually turns this into a "
                  "much cheaper seek or ordered scan, and also fixes fragmentation/forwarded-record "
                  "issues heaps are prone to under updates.",
        "fix_ar": "هذا الجدول بدون فهرس مجمّع (heap)، لذا فإن أي مسح يقرأ الجدول بالكامل دون أي "
                  "ترتيب يمكن الاستفادة منه. إضافة فهرس مجمّع مناسب (عادة على المفتاح الأساسي أو "
                  "العمود الأكثر استخدامًا في النطاق/الترتيب) يحوّل هذا عادة إلى seek أو مسح مرتّب "
                  "أرخص بكثير، ويحل أيضًا مشاكل التجزئة (fragmentation) والسجلات المُحوَّلة "
                  "(forwarded records) التي تعاني منها الـ heaps مع التحديثات.",
    },
    {
        "key": "large_index_scan_no_seek",
        "pattern": "the execution plan scans a large portion of an index instead of seeking, "
                   "despite the table having a usable index",
        "fix_en": "The optimizer had to scan a large range of this index instead of seeking directly "
                  "to the needed rows - usually because the query's filter columns aren't the "
                  "index's leading key columns, or a function/implicit conversion is applied to the "
                  "filtered column (see the implicit_conversion / non_sargable_predicate findings for "
                  "this same query, if present). Review the WHERE clause against this index's key "
                  "column order, or consider a more specific covering index for this query's actual "
                  "filter/select columns.",
        "fix_ar": "اضطر المحسّن لمسح جزء كبير من هذا الفهرس بدلاً من الوصول مباشرة (seek) إلى الصفوف "
                  "المطلوبة - غالبًا لأن أعمدة الفلترة في الاستعلام ليست أعمدة المفتاح الرئيسية "
                  "للفهرس، أو بسبب تطبيق دالة/تحويل ضمني على العمود المُفلتَر (راجع نتائج "
                  "implicit_conversion / non_sargable_predicate لنفس هذا الاستعلام إن وُجدت). راجع "
                  "شرط WHERE مقارنةً بترتيب أعمدة مفتاح هذا الفهرس، أو فكّر في فهرس تغطوي أكثر "
                  "تحديدًا لأعمدة الفلترة/التحديد الفعلية لهذا الاستعلام.",
    },
    {
        "key": "key_lookup_missing_covering_index",
        "pattern": "the execution plan performs a key or RID lookup for every row matched by a "
                   "non-clustered index, because that index doesn't cover all the columns the "
                   "query needs",
        "fix_en": "SQL Server found a useful non-clustered index for the filter, but had to look up "
                  "each matching row individually (in the clustered index or heap) to get the rest of "
                  "the columns this query selects. Add the missing columns to the existing index's "
                  "INCLUDE list (a 'covering index') so the lookup step is eliminated entirely - "
                  "check the query's full SELECT/WHERE/JOIN column list against what the index "
                  "already includes before creating a new one.",
        "fix_ar": "وجد SQL Server فهرسًا غير مجمّع مفيدًا للفلترة، لكنه اضطر للبحث عن كل صف مطابق "
                  "بشكل منفصل (في الفهرس المجمّع أو الـ heap) للحصول على بقية الأعمدة التي يحددها "
                  "هذا الاستعلام. أضف الأعمدة المفقودة إلى قائمة INCLUDE في الفهرس الحالي (فهرس "
                  "تغطوي) لإزالة خطوة البحث بالكامل - راجع كل أعمدة SELECT/WHERE/JOIN في الاستعلام "
                  "مقابل ما يتضمنه الفهرس الحالي فعلاً قبل إنشاء فهرس جديد.",
    },
]


def _get_embedder() -> SentenceTransformer:
    global _embedder
    if _embedder is None:
        # Small, well-known model - bake it into the image at build time
        # (see engine/Dockerfile) so no internet is needed at runtime.
        _embedder = SentenceTransformer("all-MiniLM-L6-v2")
    return _embedder


def _get_client(cfg: QdrantConfig) -> QdrantClient:
    global _client
    if _client is None:
        _client = QdrantClient(url=cfg.url)
    return _client


def ensure_seeded(cfg: QdrantConfig) -> None:
    if not cfg.enabled:
        return
    try:
        client = _get_client(cfg)
        collections = [c.name for c in client.get_collections().collections]
        if cfg.collection in collections:
            return

        embedder = _get_embedder()
        vectors = embedder.encode([item["pattern"] for item in KNOWLEDGE_BASE])

        client.recreate_collection(
            collection_name=cfg.collection,
            vectors_config=qmodels.VectorParams(size=len(vectors[0]), distance=qmodels.Distance.COSINE),
        )
        client.upsert(
            collection_name=cfg.collection,
            points=[
                qmodels.PointStruct(id=i, vector=vectors[i].tolist(), payload=KNOWLEDGE_BASE[i])
                for i in range(len(KNOWLEDGE_BASE))
            ],
        )
        logger.info("Seeded Qdrant collection '%s' with %d anti-patterns", cfg.collection, len(KNOWLEDGE_BASE))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Qdrant seeding skipped/failed: %s", exc)


def search_similar(cfg: QdrantConfig, text: str, top_k: int = 2) -> list[dict]:
    if not cfg.enabled:
        return []
    try:
        embedder = _get_embedder()
        vector = embedder.encode([text])[0].tolist()
        client = _get_client(cfg)
        hits = client.search(collection_name=cfg.collection, query_vector=vector, limit=top_k)
        return [{**hit.payload, "score": hit.score} for hit in hits]
    except Exception as exc:  # noqa: BLE001
        logger.warning("Qdrant search failed: %s", exc)
        return []
