from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from collections import OrderedDict, deque

from shared import ai_providers
from shared.config import LlmConfig

from . import templates

logger = logging.getLogger(__name__)


def _complete(prompt: str) -> str:
    """One prompt to the `ai.default` profile; returns the reply with reasoning removed.
    Raises on any failure - callers fall back to the template. A failed CONNECTION (not a slow or
    bad answer) is retried once: flaky links to the model server should not reach the user."""
    try:
        return _complete_once(prompt)
    except ai_providers.AIError as exc:
        if not re.search(r"urlopen error|10060|10061|timed out|refused|reset", str(exc), re.I) or "read timed out" in str(exc).lower():
            raise
        logger.info("AI connection failed, retrying once: %s", exc)
        return _complete_once(prompt)


def _complete_once(prompt: str) -> str:
    cfg = ai_providers.profile("default")
    if cfg["provider"] == "openai":
        # Qwen's prompt-level soft switch, honoured by the chat template even when a gateway
        # drops chat_template_kwargs. Gateways have always been called with temperature 0.3.
        if cfg["suppress_thinking"]:
            prompt = f"{prompt}\n\n/no_think"
        return ai_providers.chat([{"role": "user", "content": prompt}], temperature=0.3)
    return ai_providers.chat([{"role": "user", "content": prompt}])


_PROMPT = """You are a senior SQL Server DBA writing an internal advisory. You are given a \
baseline finding with real numbers already computed. Rewrite it in both English and Arabic, \
WITHOUT inventing any numbers, object names, or facts that are not already present below.

- DESCRIPTION: keep it understandable to a non-DBA reader too (a manager should follow it) - \
2-3 sentences, plain language, using the real numbers given.
- RECOMMENDATION: this is for the DBA who will actually act on it, so it must be genuinely \
actionable, not generic advice. Reference the actual object/table/index/query names and \
numbers given in the context. Where the context supports it, include a concrete T-SQL \
statement or exact command (e.g. a real REBUILD/REORGANIZE statement with the real index \
name, a real UPDATE STATISTICS statement, the real command to inspect a specific wait type). \
If the context doesn't give enough specifics for exact T-SQL, give the precise next \
diagnostic step (e.g. exactly which DMV/column to check next) rather than vague guidance like \
"consider adding an index" or "review your indexing strategy."

Finding type: {finding_key}
Baseline description (English): {desc_en}
Baseline description (Arabic): {desc_ar}
Baseline recommendation (English): {reco_en}
Baseline recommendation (Arabic): {reco_ar}
Context data: {context}

Respond with ONLY a JSON object, no markdown fences, no extra text, in this exact shape:
{{"description_en": "...", "description_ar": "...", "recommendation_en": "...", "recommendation_ar": "..."}}
"""


def render_baseline(finding_key: str, **kwargs) -> dict:
    """Looks up the template function for this finding key and renders it."""
    fn = getattr(templates, finding_key, None)
    if fn is None:
        raise KeyError(f"No narrative template registered for finding_key='{finding_key}'")
    return fn(**kwargs)


_THINK_BLOCK_RE = re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.IGNORECASE | re.DOTALL)


def _strip_reasoning(raw: str) -> str:
    """Reasoning-enabled models (DeepSeek-R1, QwQ, Qwen3 in 'thinking' mode,
    and similar) generate a visible chain-of-thought block before the real
    answer. Some APIs return that separately (e.g. a dedicated
    `message.reasoning`/`reasoning_content` field), but plenty don't -
    notably Ollama's /api/generate for a thinking-capable model, with no
    `think` param passed, just inlines it as <think>...</think> ahead of
    the actual answer in the SAME text this module treats as the full
    completion. Left unstripped, this breaks _extract_json() (the leading
    <think> block isn't valid JSON) and, for Ask AI, would show the raw
    internal reasoning trace to the user instead of a clean answer. Called
    on every raw completion before it's used for anything, regardless of
    provider - harmless no-op if there's no <think> block present."""
    return _THINK_BLOCK_RE.sub("", raw).strip()


def _extract_json(text: str) -> dict:
    text = _strip_reasoning(text)
    text = re.sub(r"^```(json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()
    return json.loads(text)


# Rewordings already made, keyed by finding + its template text: an unchanged finding is never sent to
# the model again (analysers refresh every open finding each cycle - 300+ calls of ~35 s each made one
# SQL Server rule-engine run take over 3 hours). Failed attempts are remembered for a while too.
_ENHANCED: "OrderedDict[str, tuple[dict, str, float]]" = OrderedDict()
_ENHANCED_MAX = 5000
_FAILED_RETRY_S = 6 * 3600
# At most this many model calls per window; the rest keep their template text this cycle and are
# reworded on a later one (the cache fills up instead of one run waiting hours for the model).
_BUDGET_CALLS, _BUDGET_WINDOW_S = 30, 900
_calls: "deque[float]" = deque()
_lock = threading.Lock()


def _cache_key(finding_key: str, texts: dict) -> str:
    return hashlib.sha256(json.dumps([finding_key, texts], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _take_budget(now: float) -> bool:
    with _lock:
        while _calls and now - _calls[0] > _BUDGET_WINDOW_S:
            _calls.popleft()
        if len(_calls) >= _BUDGET_CALLS:
            return False
        _calls.append(now)
        return True


def enhance(llm_cfg: LlmConfig, finding_key: str, baseline: dict, context: dict) -> tuple[dict, str]:
    """Returns (final_texts, source) where source is 'llm' or 'template'.
    final_texts always has description_en/ar and recommendation_en/ar."""
    baseline_texts = {
        "description_en": baseline["description_en"],
        "description_ar": baseline["description_ar"],
        "recommendation_en": baseline["recommendation_en"],
        "recommendation_ar": baseline["recommendation_ar"],
    }

    if not llm_cfg.enabled:
        return baseline_texts, "template"

    key = _cache_key(finding_key, baseline_texts)
    now = time.monotonic()
    with _lock:
        hit = _ENHANCED.get(key)
    if hit and (hit[1] == "llm" or now - hit[2] < _FAILED_RETRY_S):
        return dict(hit[0]), hit[1]
    if not _take_budget(now):
        return baseline_texts, "template"
    texts, source = _enhance_uncached(llm_cfg, finding_key, baseline, baseline_texts, context)
    with _lock:
        _ENHANCED[key] = (texts, source, now)
        _ENHANCED.move_to_end(key)
        while len(_ENHANCED) > _ENHANCED_MAX:
            _ENHANCED.popitem(last=False)
    return texts, source


def _enhance_uncached(llm_cfg: LlmConfig, finding_key: str, baseline: dict, baseline_texts: dict,
                      context: dict) -> tuple[dict, str]:

    prompt = _PROMPT.format(
        finding_key=finding_key,
        desc_en=baseline["description_en"],
        desc_ar=baseline["description_ar"],
        reco_en=baseline["recommendation_en"],
        reco_ar=baseline["recommendation_ar"],
        context=json.dumps(context, default=str),
    )

    try:
        raw = _complete(prompt)
        parsed = _extract_json(raw)
        required = {"description_en", "description_ar", "recommendation_en", "recommendation_ar"}
        if not required.issubset(parsed.keys()) or any(not parsed[k] for k in required):
            raise ValueError("LLM response missing required fields")
        return parsed, "llm"
    except Exception as exc:  # noqa: BLE001
        logger.warning("LLM narrative enhancement failed for '%s', using template: %s", finding_key, exc)
        if llm_cfg.fallback_to_template_on_error:
            return baseline_texts, "template"
        raise


_TERM_EXPLAIN_PROMPT = """You are a senior SQL Server DBA explaining a technical term to someone who is \
not a DBA. Explain the SQL Server wait type "{term}" in plain language, in both English and Arabic.

- EXPLANATION: 1-2 sentences on what causes this wait - what SQL Server is actually waiting for.
- GUIDANCE: 1-2 sentences on whether a high value is normally a concern, and if so what it usually points to.

You may use your own general knowledge of SQL Server internals - this is a well-documented, publicly \
known technical term, not something you need external facts supplied for. If you are not confident what \
this specific wait type means, say so honestly rather than guessing.

{baseline_note}

Respond with ONLY a JSON object, no markdown fences, no extra text, in this exact shape:
{{"explanation_en": "...", "explanation_ar": "...", "guidance_en": "...", "guidance_ar": "..."}}
"""


def explain_wait_type(llm_cfg: LlmConfig, wait_type: str, baseline: dict | None) -> tuple[dict, str]:
    """Similar contract to enhance(), but for explaining a general technical
    term from the model's own knowledge rather than rewriting a
    fact-constrained finding baseline."""
    if baseline:
        baseline_note = (
            "For reference, here is a known-correct baseline explanation - refine it, don't contradict it:\n"
            f"EN: {baseline['explanation_en']} {baseline['guidance_en']}\n"
            f"AR: {baseline['explanation_ar']} {baseline['guidance_ar']}"
        )
    else:
        baseline_note = "No baseline is available for this one - use your own knowledge."

    fallback = baseline or {
        "explanation_en": f"'{wait_type}' is a SQL Server internal wait type. No built-in explanation is available for it yet.",
        "explanation_ar": f"'{wait_type}' هو نوع انتظار داخلي في SQL Server. لا يتوفر شرح مدمج له حتى الآن.",
        "guidance_en": "Search Microsoft's documentation or a SQL Server wait-stats reference for details.",
        "guidance_ar": "ابحث في توثيق Microsoft أو أحد مراجع إحصاءات الانتظار في SQL Server للتفاصيل.",
    }

    if not llm_cfg.enabled:
        return fallback, "template"

    prompt = _TERM_EXPLAIN_PROMPT.format(term=wait_type, baseline_note=baseline_note)
    try:
        raw = _complete(prompt)
        parsed = _extract_json(raw)
        required = {"explanation_en", "explanation_ar", "guidance_en", "guidance_ar"}
        if not required.issubset(parsed.keys()) or any(not parsed[k] for k in required):
            raise ValueError("LLM response missing required fields")
        return parsed, "llm"
    except Exception as exc:  # noqa: BLE001
        logger.warning("Wait-type explanation failed for '%s', using fallback: %s", wait_type, exc)
        if llm_cfg.fallback_to_template_on_error:
            return fallback, "template"
        raise


_ASK_PROMPT = """You are the AI assistant inside {app_name}, a monitoring console for a whole estate of databases of different types. The engines in this estate: {engines}. For whichever engine a question is about, answer as a senior DBA for that engine.

Rules:
- Facts about THIS estate (database names, numbers, states, findings, queries, versions) come ONLY from the data below. Never invent them. If the data does not contain what is needed, say what is missing and which page of the app shows it.
- You may use well-established general knowledge of these engines to explain what a number means, why something happens and how to fix or tune it, including exact commands or queries when they help.
- SCOPE: only these databases (health, performance, queries, capacity, security posture, findings, best practice), database administration in general, and how to use this app (its pages are listed in the data). If the question is about anything else (poems, sport, news, general chat, other software), do NOT answer it: reply with one sentence saying you can only help with the monitored databases and this app, and suggest one relevant question instead.
- "estate" lists every database; "focus" has full detail for the databases the question names; "sql_server" is the in-depth SQL Server analysis; "app" describes the console itself.

Data (JSON): {context}

Question: {question}

First decide whether the question is in SCOPE; if not, decline as instructed. Otherwise answer in {lang_name}, in plain language. Lead with the direct answer. Keep it short (2-6 sentences, or a short list when the question asks for several things). Name the database each fact belongs to. No preamble.
"""

_ASK_UNAVAILABLE_MESSAGES = {
    "en": "The AI assistant isn't reachable right now, so this can't be answered. Check Settings for its status, or try again shortly.",
    "ar": "المساعد الذكي غير متاح حاليًا، لذا لا يمكن الإجابة على هذا السؤال. تحقق من حالة الاتصال في الإعدادات، أو حاول مرة أخرى بعد قليل.",
}


_SCOPE_PROMPT = """A monitoring console's assistant may only help with: databases and data stores of any engine (this console monitors: {engines}), their administration, performance, queries, capacity, backups, security and monitoring, and how to use the console itself (its pages, users and roles, settings, AI). Greetings and thanks are fine too.

Databases in this console (a message naming one is in scope): {names}

Is this message within that scope? If unsure, answer YES. Reply with exactly one word: YES or NO.

Message: {question}"""

_OUT_OF_SCOPE = {
    "en": "I can only help with the monitored databases and this app - for example: \"Which database needs attention first?\" "
          "or \"How can I make my InfluxDB queries faster?\"",
    "ar": "يمكنني المساعدة فقط في قواعد البيانات المراقَبة وفي هذا التطبيق - مثلًا: \"أي قاعدة بيانات تحتاج اهتمامًا أولًا؟\" "
          "أو \"كيف أُسرّع استعلامات InfluxDB؟\"",
}


_SCOPE_WORDS = re.compile(
    r"\b(databases?|db|sql|t-?sql|query|queries|index(es)?|table|backup|restore|replica\w*|cluster|disk|storage|"
    r"bucket|collection|vector|graph|node|server|cpu|memory|latency|findings?|alerts?|metrics?|health|capacity|influx\w*|"
    r"qdrant|neo4j|memgraph|minio|s3|mongo\w*|redis|elastic\w*|clickhouse|postgres\w*|mssql|dashboard|page|"
    r"settings?|users?|roles?|login|sign.?in)\b|قاعدة|قواعد|استعلام|فهرس|نسخ|خادم|ذاكرة|تنبيه|ملاحظ|تخزين|إعداد|مستخدم",
    re.I)


def in_scope(question: str, names: list[str] | None = None, engines: str = "") -> bool:
    """Obvious cases by rule (names a monitored database or a database term); the rest by a separate
    one-word model check, because a long data-heavy prompt makes models ignore scope rules.
    On any failure it lets the question through (the answer prompt still carries the rule)."""
    q = question.lower()
    if _SCOPE_WORDS.search(question) or any(n and n.lower() in q for n in names or []):
        return True
    try:
        reply = _strip_reasoning(_complete(_SCOPE_PROMPT.format(question=question[:1000], names=", ".join(names or []) or "-", engines=engines or "-"))).strip().upper()
        return not reply.startswith("NO")
    except Exception:  # noqa: BLE001
        return True


def answer_question(llm_cfg: LlmConfig, question: str, context: dict, lang: str) -> tuple[str, str]:
    """Returns (answer_text, source) where source is 'llm' or 'unavailable'.
    Unlike everything else in this app, there's no deterministic template
    fallback here - an open-ended question genuinely needs the model. If
    it's unreachable, this says so honestly instead of faking an answer."""
    lang_name = "Arabic" if lang == "ar" else "English"
    fallback_message = _ASK_UNAVAILABLE_MESSAGES.get(lang, _ASK_UNAVAILABLE_MESSAGES["en"])

    if not llm_cfg.enabled:
        return fallback_message, "unavailable"

    engines = ", ".join(dict.fromkeys(d.get("engine", "") for d in context.get("estate", []) if d.get("engine")))
    if not in_scope(question, [d.get("name", "") for d in context.get("estate", [])], engines):
        return _OUT_OF_SCOPE.get(lang, _OUT_OF_SCOPE["en"]), "llm"
    prompt = _ASK_PROMPT.format(context=json.dumps(context, default=str), question=question, lang_name=lang_name,
                                app_name=(context.get("app") or {}).get("name", "this console"), engines=engines or "-")
    try:
        raw = _complete(prompt)
        answer = _strip_reasoning(raw)
        if not answer:
            raise ValueError("empty response")
        return answer, "llm"
    except Exception as exc:  # noqa: BLE001
        logger.warning("Ask-AI question failed: %s", exc)
        return fallback_message, "unavailable"


_EXPLAIN_QUERY_PROMPT = """You are a senior SQL Server DBA reviewing one specific query with a colleague \
who needs to understand what's actually wrong with it and how to fix it - not a generic lecture on SQL \
performance. Use ONLY the data given below - do not invent numbers, object names, or index/column names \
that aren't present in this data. If the data doesn't give you enough to point at a specific fix, say so \
honestly and suggest the precise next diagnostic step instead of guessing.

Structure your answer as:
1. One or two sentences on what this query is doing and whether its current cost profile (CPU, duration, \
reads, executions) is actually a problem or looks fine.
2. If there are flagged issues below, explain in plain language what each one means for THIS query specifically.
3. Concrete, prioritized next steps - referencing the real object/table/index names given, with an actual \
T-SQL statement where the data supports one.

Query SQL:
{sql_text}

Query stats and flagged issues (JSON): {context}

Answer in {lang_name}. Keep it focused and skimmable - short paragraphs or a short list, not a wall of text.
"""

_EXPLAIN_QUERY_UNAVAILABLE_MESSAGES = {
    "en": "The AI assistant isn't reachable right now, so this query can't be explained. Check Settings for its status, or try again shortly.",
    "ar": "المساعد الذكي غير متاح حاليًا، لذا لا يمكن شرح هذا الاستعلام. تحقق من حالة الاتصال في الإعدادات، أو حاول مرة أخرى بعد قليل.",
}


def explain_query(llm_cfg: LlmConfig, sql_text: str, context: dict, lang: str) -> tuple[str, str]:
    """On-demand "explain this query" action.
    Same contract as answer_question() - (answer_text, source), source is
    'llm' or 'unavailable' - and the same reasoning: a free-form explanation
    tying together this query's SQL, its stats, and its own flagged findings
    has no sensible deterministic template, so like Ask AI this is the second
    documented exception to "always template-first". Honest unavailability
    instead of a fabricated answer when the LLM can't be reached."""
    lang_name = "Arabic" if lang == "ar" else "English"
    fallback_message = _EXPLAIN_QUERY_UNAVAILABLE_MESSAGES.get(lang, _EXPLAIN_QUERY_UNAVAILABLE_MESSAGES["en"])

    if not llm_cfg.enabled:
        return fallback_message, "unavailable"

    prompt = _EXPLAIN_QUERY_PROMPT.format(
        sql_text=sql_text[:4000],
        context=json.dumps(context, default=str),
        lang_name=lang_name,
    )
    try:
        raw = _complete(prompt)
        answer = _strip_reasoning(raw)
        if not answer:
            raise ValueError("empty response")
        return answer, "llm"
    except Exception as exc:  # noqa: BLE001
        logger.warning("Explain-query failed: %s", exc)
        return fallback_message, "unavailable"
