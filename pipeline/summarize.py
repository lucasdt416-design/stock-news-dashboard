"""Short story summaries: from a free AI model (Gemini, then Groq) when it can be checked, keyword templates otherwise.

See summarize_items for how the free quota is spent and how summaries are checked against the source.
"""

import datetime
import json
import logging
import os
import re
import socket
import time
import urllib.error
import urllib.request
from contextlib import closing
from typing import Any, Dict, List, Optional, Tuple

from pipeline.normalize import clean_text, extract_headline_subject

logger = logging.getLogger(__name__)


def extract_headline_topic(headline: str, subject: str = "") -> str:
    """Extract a clean, concise topic phrase from a news headline for dynamic summaries."""
    import re
    h = clean_text(headline)
    # Strip common wire prefixes
    h = re.sub(r"^(Market Chatter|Report|Exclusive|Update|Breaking|Analysis|Opinion|Preview|Brief):\s*", "", h, flags=re.IGNORECASE)
    h = re.sub(r"^([A-Z]{1,5}|[A-Za-z\s]+)\s*[-—:]\s*", "", h)
    # Strip quotes
    h = h.strip("'\"“”")
    # If headline mentions subject, clean up phrasing
    if subject and subject.lower() in h.lower():
        # Keep as is or normalize
        pass
    if len(h) > 85:
        # Cut at word boundary
        cut = h[:85].rsplit(" ", 1)[0]
        h = f"{cut}..."
    return h.strip()


def generate_fallback_summary(item: Dict[str, Any]) -> str:
    """Generate a specific, contextual plain-English 'why it matters' takeaway based on headline, category, and company details."""
    ticker = item.get("ticker", "").upper()
    company_name = item.get("company_name", ticker)
    category = item.get("category", "")
    form = (item.get("form_or_type") or "").upper().strip()
    headline = clean_text(item.get("headline", ""))
    summary = clean_text(item.get("summary", ""))
    full_lower = f"{headline} {summary}".lower()

    # Extract true focal subject (e.g. XPeng (XPEV) vs Tesla, or ABC News vs Disney)
    subject = item.get("subject_name")
    if not subject or subject == ticker:
        subject = extract_headline_subject(
            headline=headline,
            summary=summary,
            default_ticker=ticker,
            default_company=company_name,
        )

    # 1. Specifically surface legitimate subsidiary and press pool connection for DIS / media items
    if (ticker == "DIS" or "disney" in company_name.lower()) and any(
        kw in full_lower for kw in ("white house", "press pool", "cnn", "politico", "ms now", "msnbc", "press credentials")
    ):
        return "Involves Disney subsidiary ABC News and broadcast television pool operations amid White House credentialing disputes and media regulatory scrutiny."

    # 2. Energy / LNG / Gas Portfolio Expansion (e.g. Chevron in Argentina & Mediterranean)
    if any(kw in full_lower for kw in ("lng", "liquefied natural gas", "natural gas", "gas portfolio", "argentina", "mediterranean")):
        locs = []
        if "argentina" in full_lower:
            locs.append("Argentina")
        if "mediterranean" in full_lower:
            locs.append("the Mediterranean")
        if locs:
            loc_str = " and ".join(locs)
            return f"Strategic energy infrastructure initiative expanding {subject}'s natural gas and LNG assets across {loc_str}."
        return f"Strategic energy infrastructure initiative expanding {subject}'s global LNG export and gas portfolio footprint."

    # 3. Patent & Intellectual Property Litigation
    if any(kw in full_lower for kw in ("patent infringement", "patent fight", "patent dispute", "interdigital", "licensing dispute")):
        return f"Intellectual property litigation regarding patent licensing claims and potential financial liability for {subject}."

    # 4. Comparative investment articles (e.g., "A: A Better Bet Than B")
    if "better bet than" in headline.lower() or " vs " in headline.lower() or " vs. " in headline.lower() or "which media stock" in headline.lower():
        topic = extract_headline_topic(headline, subject)
        return f"Comparative investment analysis ({topic}) evaluating {subject}'s valuation, risk profile, and market outlook."

    # 5. Aerospace & Aviation Safety (e.g. Boeing, FAA)
    if any(kw in full_lower for kw in ("faa", "grounding", "aircraft delivery", "jetliner", "safety directive")):
        return f"Commercial aerospace regulatory review monitoring fleet safety compliance and delivery schedules for {subject}."

    # 6. Category-Specific Contextual Fallbacks with Headline Integration
    if category == "Regulation & Policy / Litigation":
        if "8-K" in form:
            return f"Material SEC Form 8-K disclosure detailing immediate legal or regulatory events for {subject} outside routine reporting cycles."
        if any(kw in full_lower for kw in ("antitrust", "ftc", "doj", "monopoly", "cma", "investigation")):
            return f"Antitrust regulatory scrutiny assessing market competition, platform compliance, and potential legal remedies for {subject}."
        if any(kw in full_lower for kw in ("lawsuit", "sued by", "sues", "court", "judge", "class action")):
            topic = extract_headline_topic(headline, subject)
            return f"Legal dispute and court proceedings regarding {topic}, impacting operational compliance for {subject}."
        topic = extract_headline_topic(headline, subject)
        return f"Regulatory or policy development regarding {topic}, affecting operational compliance and market posture for {subject}."

    if category == "Product Launches & Technology":
        if any(kw in full_lower for kw in ("ai", "artificial intelligence", "copilot", "supercomputer", "blackwell", "chip", "processor")):
            return f"Advanced computing and AI platform release advancing {subject}'s technology roadmap and competitive positioning."
        if any(kw in full_lower for kw in ("clinical trial", "phase 3", "fda approval", "drug", "therapy")):
            return f"Clinical biopharmaceutical milestone evaluating treatment efficacy and regulatory review for {subject}."
        topic = extract_headline_topic(headline, subject)
        return f"Commercial product milestone expanding {subject}'s market reach: {topic}."

    if category == "Capital Structure & Offerings":
        if any(kw in full_lower for kw in ("dividend", "yield")):
            return f"Capital return update announcing dividend payouts and shareholder distribution policy for {subject}."
        if any(kw in full_lower for kw in ("repurchase", "buyback")):
            return f"Share repurchase program signaling balance sheet liquidity and capital allocation priorities for {subject}."
        if any(kw in full_lower for kw in ("notes", "debt offering", "credit agreement", "senior notes")):
            return f"Capital markets financing providing debt structure optimization and balance sheet flexibility for {subject}."
        topic = extract_headline_topic(headline, subject)
        return f"Capital structure update detailing financing and securities issuance for {subject}: {topic}."

    if category == "Earnings & Financials":
        if "10-k" in form or "10-k" in headline.lower():
            return f"Annual SEC Form 10-K filing providing {subject}'s full-year audited financial statements, revenue mix, and risk factors."
        if "10-q" in form or "10-q" in headline.lower():
            return f"Quarterly SEC Form 10-Q filing detailing {subject}'s balance sheet strength, operating cash flow, and segment margins."
        if any(kw in full_lower for kw in ("beats", "beat", "surges", "profit jumps")):
            return f"Quarterly earnings release reporting stronger-than-expected revenue and earnings performance for {subject}."
        if any(kw in full_lower for kw in ("misses", "miss", "plunges", "slumps")):
            return f"Quarterly earnings report reflecting revenue or margin contraction relative to consensus expectations for {subject}."
        if "preview" in headline.lower() or "outlook" in headline.lower():
            return f"Financial outlook and analyst consensus preview assessing forward earnings expectations for {subject}."
        topic = extract_headline_topic(headline, subject)
        return f"Financial performance disclosure detailing quarterly operating results for {subject} ({topic})."

    if category == "Leadership & Governance":
        if any(kw in full_lower for kw in ("ceo", "chief executive")):
            return f"Executive leadership transition appointing chief executive leadership to guide strategic direction at {subject}."
        if any(kw in full_lower for kw in ("cfo", "chief financial")):
            return f"Executive management update appointing chief financial leadership to oversee capital allocation at {subject}."
        if any(kw in full_lower for kw in ("board", "director", "proxy", "def 14a")):
            return f"Corporate governance disclosure regarding board oversight, director elections, or shareholder proxy votes for {subject}."
        topic = extract_headline_topic(headline, subject)
        return f"Governance update detailing executive appointments or organizational restructuring for {subject}: {topic}."

    if category == "Insider Transactions":
        if "144" in form or "144" in headline:
            return f"Notice of proposed securities sale by an insider or affiliate of {subject} under SEC Rule 144."
        if "4" in form or "beneficial ownership" in summary:
            return f"Routine insider transaction disclosure documenting executive/director share positioning for {subject}."
        return f"Insider disclosure tracking changes in executive or director share ownership for {subject}."

    if category == "Institutional Ownership":
        return f"Institutional holding update disclosing major institutional fund positioning or ownership changes in {subject}."

    if category == "M&A & Strategic Deals":
        if any(kw in full_lower for kw in ("acquire", "acquisition", "buyout", "takeover")):
            return f"Strategic acquisition agreement expanding {subject}'s commercial footprint and operational scale."
        if any(kw in full_lower for kw in ("partner", "partnership", "joint venture")):
            return f"Commercial partnership agreement uniting technical and distribution capabilities to accelerate {subject}'s growth."
        topic = extract_headline_topic(headline, subject)
        return f"Strategic transaction disclosure regarding corporate deals or partnership agreements for {subject}: {topic}."

    if "8-K" in form:
        topic = extract_headline_topic(headline, subject)
        return f"Material SEC Form 8-K disclosure reporting unscheduled corporate developments for {subject}: {topic}."

    # General Press / News Media / Company IR fallback incorporating specific topic
    topic = extract_headline_topic(headline, subject)
    if topic:
        return f"Market coverage examining {topic}, analyzing operational implications and sector demand for {subject}."
    return f"Official company announcement detailing current business updates and strategic initiatives for {subject}."


# --- AI summaries ---------------------------------------------------------------------------
#
# Two free providers, tried in order: Gemini (GEMINI_API_KEY), then Groq (GROQ_API_KEY) for whatever
# Gemini couldn't do. Free plans count every request, including retries and requests that time out
# on our side but still ran on theirs, so retries are few and every attempt is counted.
#
# Google retires model names (gemini-1.5-flash, then gemini-2.5-flash) and every request then fails
# with HTTP 404. So the Gemini model is chosen from the list Google says this key can use, once per run.

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
USER_AGENT = "StockPulse/1.0 (+https://github.com/lucasdt416-design/stock-news-dashboard)"

SOURCE_SNIPPET_CHARS = 1200
# Groq's free plan allows 8,000 tokens a minute, so it gets shorter extracts and smaller batches.
GROQ_SNIPPET_CHARS = 700
# Form 4 and Form 144 sentences are already exact; asking a model to restate them adds nothing.
SKIP_AI_FORMS = {"4", "4/A", "144", "144/A", "3", "5"}
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
# Only stories this recent are worth a request; older ones are history the feed has moved past.
DEFAULT_MAX_AGE_DAYS = 7
# Kept summaries outlive the news table's story cap, so a story is never sent twice.
SUMMARY_CACHE_DAYS = 180

PROMPT = (
    "You summarize company news for investors. For each item, write one or two plain sentences, "
    "at most 45 words in all: what happened, keeping the key figures (amounts, percentages, share "
    "counts, prices, dates) exactly as the text gives them, then, if it is clear from the text, why "
    "it matters to a shareholder.\n"
    "Rules: use only facts in that item's headline and text. Never add, round, convert or calculate "
    "a number. No hype words, no advice, no 'investors should'. If the text says nothing beyond the "
    "headline, return an empty string for that item.\n"
    "Return ONLY a JSON object mapping each item's id to its summary string.\n\n"
)


class GeminiStop(Exception):
    """A failure that will repeat for every batch (bad model, bad key, daily quota): stop asking."""


# Any provider can raise it; the old name stays because other modules and tests use it.
ProviderStop = GeminiStop


class BatchFailed(Exception):
    """This one request got no answer (timeout, overload). The next batch may still work."""


# Requests sent this run, by provider. Every attempt counts, because every attempt uses quota.
CALLS_THIS_RUN: Dict[str, int] = {}
_CALLS_SAVED: Dict[str, int] = {}
_STOPPED: Dict[str, str] = {}


def _count_call(provider: str) -> None:
    CALLS_THIS_RUN[provider] = CALLS_THIS_RUN.get(provider, 0) + 1


def ai_stopped(provider: str) -> bool:
    """True once a provider said no for the rest of the run (daily quota, bad key, unknown model)."""
    return provider in _STOPPED


def _stop(provider: str, reason: str) -> None:
    _STOPPED[provider] = reason
    logger.warning("Stopped asking %s this run: %s", provider, reason)


def _is_timeout(e: BaseException) -> bool:
    reason = getattr(e, "reason", e)
    return isinstance(e, (TimeoutError, socket.timeout)) or isinstance(reason, (TimeoutError, socket.timeout))


# --- Gemini ---------------------------------------------------------------------------------

# Used only if the model list can't be read. Google keeps this alias pointing at its current Flash-Lite.
FALLBACK_GEMINI_MODEL = "gemini-flash-lite-latest"


def _gemini_request(url: str, api_key: str, body: Optional[Dict[str, Any]] = None, timeout: int = 30) -> Dict[str, Any]:
    """The key goes in a header, so it never appears in a URL, a log line or an exception message."""
    if body is not None:
        _count_call("gemini")
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key, "User-Agent": USER_AGENT},
        method="POST" if body is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _google_error_info(e: urllib.error.HTTPError) -> Tuple[str, bool, Optional[float]]:
    """(Google's message, whether a per-day quota ran out, seconds Google asks us to wait)."""
    try:
        err = json.loads(e.read().decode("utf-8")).get("error", {})
    except Exception:
        return "", False, None
    message = (err.get("message") or "")[:300]
    quota_ids, retry_after = [], None
    for d in err.get("details") or []:
        for v in d.get("violations") or []:
            quota_ids.append(str(v.get("quotaId") or v.get("quotaMetric") or ""))
        delay = d.get("retryDelay")
        if isinstance(delay, str) and delay.endswith("s"):
            try:
                retry_after = float(delay[:-1])
            except ValueError:
                pass
    if quota_ids:
        message = f"{message} [quota: {', '.join(q for q in quota_ids if q)}]"
    per_day = any("perday" in q.lower().replace("_", "") for q in quota_ids) or "per day" in message.lower()
    return message, per_day, retry_after


def _google_error(e: urllib.error.HTTPError) -> str:
    """Google's own explanation, e.g. 'models/gemini-2.5-flash is not found for API version v1beta'."""
    return _google_error_info(e)[0]


def _model_rank(name: str) -> Optional[tuple]:
    """Stable Flash-Lite first, then stable Flash, newest first; None for anything else.

    Flash-Lite comes first because the free plan allows it many times more requests a day than
    Flash (about 500 against 20 in late 2026), and one-to-two-sentence summaries don't need more.
    """
    short = name.split("/")[-1]
    if short == "gemini-flash-lite-latest":
        return (4, 0.0)
    if short == "gemini-flash-latest":
        return (2, 0.0)
    m = re.fullmatch(r"gemini-(\d+(?:\.\d+)?)-flash(-lite)?(?:-\d{3})?", short)
    if not m:
        return None
    return (3 if m.group(2) else 1, float(m.group(1)))


def choose_gemini_model(api_key: str) -> str:
    """GEMINI_MODEL if set; otherwise the newest stable Flash-Lite (or Flash) model this key can call."""
    configured = os.environ.get("GEMINI_MODEL", "").strip()
    if configured:
        return configured
    try:
        data = _gemini_request(f"{GEMINI_BASE}/models?pageSize=1000", api_key, timeout=20)
    except urllib.error.HTTPError as e:
        raise GeminiStop(f"listing models failed: HTTP {e.code} {_google_error(e)}".strip())
    except Exception as e:
        logger.warning("Could not list Gemini models (%s); trying %s.", e, FALLBACK_GEMINI_MODEL)
        return FALLBACK_GEMINI_MODEL
    usable = []
    for m in data.get("models", []):
        rank = _model_rank(m.get("name", ""))
        if rank and "generateContent" in m.get("supportedGenerationMethods", []):
            usable.append((rank, m["name"].split("/")[-1]))
    if not usable:
        raise GeminiStop("this key can't use any Gemini Flash model")
    return max(usable)[1]


_MODEL_BY_KEY: Dict[tuple, str] = {}


def _cached_model(api_key: str) -> str:
    """choose_gemini_model, asked once per run however many callers need it."""
    key = (api_key, os.environ.get("GEMINI_MODEL", "").strip())
    if key not in _MODEL_BY_KEY:
        _MODEL_BY_KEY[key] = choose_gemini_model(api_key)
    return _MODEL_BY_KEY[key]


def numbers_in(text: str) -> set:
    return {n.replace(",", "").rstrip(".") for n in NUMBER.findall(text or "")}


def grounded(summary: str, source: str) -> bool:
    """True when every number in the summary also appears in what the model was given."""
    return numbers_in(summary) <= numbers_in(source)


def _source_text(it: Dict[str, Any], snippet_chars: int = SOURCE_SNIPPET_CHARS) -> str:
    return " ".join(str(it.get(k) or "") for k in ("company_name", "form_or_type", "published_date", "headline")) + " " + (it.get("summary") or "")[:snippet_chars]


def _payload(batch: List[Dict[str, Any]], snippet_chars: int) -> List[Dict[str, Any]]:
    return [{
        "id": it.get("item_uid"),
        "company": it.get("company_name"),
        "form": it.get("form_or_type"),
        "date": it.get("published_date"),
        "headline": it.get("headline"),
        "text": (it.get("summary") or "")[:snippet_chars],
    } for it in batch]


def _checked(text_out: str, batch: List[Dict[str, Any]], snippet_chars: int, who: str) -> Dict[str, str]:
    """Parse the model's JSON and keep only summaries whose numbers all appear in what it was sent."""
    by_id = {it.get("item_uid"): it for it in batch}
    try:
        text_out = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text_out or "").strip())
        results = json.loads(text_out)
    except (TypeError, json.JSONDecodeError) as e:
        logger.warning("%s answer wasn't the JSON asked for (%s).", who, e)
        return {}
    if not isinstance(results, dict):
        return {}
    kept, dropped = {}, 0
    for uid, summary in results.items():
        if uid not in by_id or not isinstance(summary, str):
            continue
        summary = clean_text(summary)
        if not summary:
            continue
        if grounded(summary, _source_text(by_id[uid], snippet_chars)):
            kept[uid] = summary
        else:
            dropped += 1
    if dropped:
        logger.info("Dropped %d %s summaries with a number that isn't in the source.", dropped, who)
    return kept


def summarize_batch_with_gemini(
    batch: List[Dict[str, Any]],
    api_key: str,
    timeout: int = 90,
    max_retries: int = 2,
    model: Optional[str] = None,
    snippet_chars: int = SOURCE_SNIPPET_CHARS,
) -> Dict[str, str]:
    """One request for a batch. Returns {item_uid: summary} for the summaries that pass the number check.

    Raises GeminiStop when retrying can't help (unknown model, rejected key, daily quota used up) and
    BatchFailed when this request got no answer. A timeout is not retried: Google may well have run
    the request and counted it, and a second try would count again.
    """
    if not api_key or not batch:
        return {}
    model = model or os.environ.get("GEMINI_MODEL", "").strip() or FALLBACK_GEMINI_MODEL
    body = {
        "contents": [{"parts": [{"text": PROMPT + json.dumps(_payload(batch, snippet_chars), ensure_ascii=False)}]}],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }
    url = f"{GEMINI_BASE}/models/{model}:generateContent"

    data = None
    for attempt in range(max_retries):
        last = attempt == max_retries - 1
        try:
            data = _gemini_request(url, api_key, body, timeout=timeout)
            break
        except urllib.error.HTTPError as e:
            detail, per_day, retry_after = _google_error_info(e)
            if e.code == 429 and (per_day or last):
                raise GeminiStop(f"HTTP 429 from {model}: {detail}".strip())
            if e.code in (400, 401, 403, 404):
                raise GeminiStop(f"HTTP {e.code} from {model}: {detail}".strip())
            if e.code in (429, 500, 502, 503, 504) and not last:
                wait = min(retry_after or 15.0, 60.0)
                logger.warning("Gemini returned HTTP %s; one retry in %.0fs. %s", e.code, wait, detail)
                time.sleep(wait)
                continue
            raise BatchFailed(f"HTTP {e.code} {detail}".strip())
        except Exception as e:
            if _is_timeout(e):
                raise BatchFailed("timed out")
            if isinstance(e, urllib.error.URLError) and not last:
                time.sleep(5.0)
                continue
            raise BatchFailed(str(getattr(e, "reason", e)))
    if data is None:
        raise BatchFailed("no answer")

    try:
        text_out = data["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as e:
        logger.warning("Gemini answer had no text (%s).", e)
        return {}
    return _checked(text_out, batch, snippet_chars, "Gemini")


# --- Groq (free fallback) -------------------------------------------------------------------

def _groq_error(e: urllib.error.HTTPError) -> Tuple[str, Optional[float]]:
    """(Groq's message, seconds it asks us to wait)."""
    retry_after = None
    try:
        retry_after = float(e.headers.get("retry-after")) if e.headers and e.headers.get("retry-after") else None
    except (TypeError, ValueError):
        pass
    try:
        err = json.loads(e.read().decode("utf-8")).get("error", {})
        message = f"{err.get('code') or ''} {err.get('message') or ''}".strip()[:300]
    except Exception:
        message = ""
    return message, retry_after


def summarize_batch_with_groq(
    batch: List[Dict[str, Any]],
    api_key: str,
    model: Optional[str] = None,
    timeout: int = 90,
    max_retries: int = 2,
    snippet_chars: int = GROQ_SNIPPET_CHARS,
    usage: Optional[Dict[str, int]] = None,
) -> Dict[str, str]:
    """Same contract as summarize_batch_with_gemini, through Groq's OpenAI-style API.

    `usage`, if given, receives the tokens Groq says the request used, so the caller can pace
    itself under the per-minute token limit.
    """
    if not api_key or not batch:
        return {}
    model = model or os.environ.get("GROQ_MODEL", "").strip() or DEFAULT_GROQ_MODEL
    body: Dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": PROMPT.strip()},
            {"role": "user", "content": json.dumps(_payload(batch, snippet_chars), ensure_ascii=False)},
        ],
        "temperature": 0.1,
        "max_completion_tokens": 2500,
        "response_format": {"type": "json_object"},
    }
    if "gpt-oss" in model:
        body["reasoning_effort"] = "low"  # thinking tokens count against the free token limits
    req_body = json.dumps(body).encode("utf-8")

    data = None
    for attempt in range(max_retries):
        last = attempt == max_retries - 1
        _count_call("groq")
        req = urllib.request.Request(
            GROQ_URL, data=req_body, method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}", "User-Agent": USER_AGENT},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            detail, retry_after = _groq_error(e)
            if e.code == 429 and ("per day" in detail.lower() or last):
                raise GeminiStop(f"HTTP 429 from Groq {model}: {detail}".strip())
            if e.code in (401, 403, 404) or (e.code == 400 and "json_validate_failed" not in detail):
                raise GeminiStop(f"HTTP {e.code} from Groq {model}: {detail}".strip())
            if e.code in (429, 500, 502, 503) and not last:
                wait = min(retry_after or 20.0, 60.0)
                logger.warning("Groq returned HTTP %s; one retry in %.0fs. %s", e.code, wait, detail)
                time.sleep(wait)
                continue
            raise BatchFailed(f"HTTP {e.code} {detail}".strip())
        except Exception as e:
            if _is_timeout(e):
                raise BatchFailed("timed out")
            if isinstance(e, urllib.error.URLError) and not last:
                time.sleep(5.0)
                continue
            raise BatchFailed(str(getattr(e, "reason", e)))
    if data is None:
        raise BatchFailed("no answer")

    if usage is not None:
        usage["tokens"] = int((data.get("usage") or {}).get("total_tokens") or 0)
    try:
        text_out = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        logger.warning("Groq answer had no text (%s).", e)
        return {}
    return _checked(text_out, batch, snippet_chars, "Groq")


# --- Budget and cache -----------------------------------------------------------------------

def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def _utc_day() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


def _usage_today(db_path: Optional[str]) -> Dict[str, int]:
    """Requests already sent today (UTC) by earlier runs, so a manual run can't overspend the day."""
    if not db_path:
        return {}
    try:
        from pipeline.db import get_db_connection, init_db
        init_db(db_path)
        with closing(get_db_connection(db_path)) as conn:
            rows = conn.execute("SELECT provider, calls FROM ai_usage WHERE day = ?", (_utc_day(),)).fetchall()
        return {r["provider"]: int(r["calls"]) for r in rows}
    except Exception as e:
        logger.debug("No AI usage record: %s", e)
        return {}


def save_ai_usage(db_path: Optional[str]) -> None:
    """Add this run's not-yet-recorded requests to today's count."""
    if not db_path:
        return
    pending = {p: n - _CALLS_SAVED.get(p, 0) for p, n in CALLS_THIS_RUN.items() if n > _CALLS_SAVED.get(p, 0)}
    if not pending:
        return
    try:
        from pipeline.db import get_db_connection, init_db
        init_db(db_path)
        with closing(get_db_connection(db_path)) as conn:
            for provider, n in pending.items():
                conn.execute(
                    "INSERT INTO ai_usage (day, provider, calls) VALUES (?, ?, ?) "
                    "ON CONFLICT(day, provider) DO UPDATE SET calls = calls + excluded.calls",
                    (_utc_day(), provider, n),
                )
            conn.execute("DELETE FROM ai_usage WHERE day < ?", ((datetime.date.today() - datetime.timedelta(days=60)).isoformat(),))
            conn.commit()
        _CALLS_SAVED.update({p: CALLS_THIS_RUN[p] for p in pending})
    except Exception as e:
        logger.warning("Could not record AI usage: %s", e)


def _cached_ai_summaries(db_path: Optional[str]) -> Dict[str, tuple]:
    """Summaries written on earlier runs, so each story is only ever sent once.

    Read from ai_summaries, which keeps them for SUMMARY_CACHE_DAYS whatever the news table's story
    cap drops, and from news_items for summaries written before that table existed.
    """
    try:
        from pipeline.db import get_db_connection, init_db
        init_db(db_path)
        conn = get_db_connection(db_path)
        try:
            rows = conn.execute(
                "SELECT item_uid, llm_summary, summary_origin FROM news_items WHERE summary_origin LIKE 'ai:%'"
            ).fetchall()
            kept = conn.execute("SELECT item_uid, summary, origin FROM ai_summaries").fetchall()
        finally:
            conn.close()
        out = {r["item_uid"]: (r["llm_summary"], r["summary_origin"]) for r in rows}
        out.update({r["item_uid"]: (r["summary"], r["origin"]) for r in kept})
        return out
    except Exception as e:
        logger.debug("No cached summaries: %s", e)
        return {}


def _save_ai_summaries(db_path: Optional[str], written: List[Dict[str, Any]]) -> None:
    if not db_path:
        return
    try:
        from pipeline.db import get_db_connection, init_db
        init_db(db_path)
        cutoff = (datetime.date.today() - datetime.timedelta(days=SUMMARY_CACHE_DAYS)).isoformat()
        with closing(get_db_connection(db_path)) as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO ai_summaries (item_uid, summary, origin, created_day) VALUES (?, ?, ?, ?)",
                [(it["item_uid"], it["llm_summary"], it["summary_origin"], _utc_day()) for it in written],
            )
            conn.execute("DELETE FROM ai_summaries WHERE created_day < ?", (cutoff,))
            conn.commit()
    except Exception as e:
        logger.warning("Could not keep AI summaries for later runs: %s", e)


def _popularity(watchlist_path: Optional[str]) -> Dict[str, int]:
    """Each ticker's place on the watchlist, which lists the biggest companies first."""
    if not watchlist_path:
        return {}
    try:
        import yaml
        with open(watchlist_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        return {str(t.get("symbol", "")).upper(): i for i, t in enumerate(cfg.get("tickers") or [])}
    except Exception as e:
        logger.debug("No watchlist order: %s", e)
        return {}


def _priority(it: Dict[str, Any], rank: Dict[str, int], pinned: set) -> tuple:
    """Order for the daily quota: the story's score, plus a lift for the companies most people look at.

    AI_PRIORITY_TICKERS (comma-separated) and the 25 largest companies get +1.5, the next 75 get +0.75,
    so a routine story on a giant goes ahead of a routine story on a small company, but not ahead of
    real news on it (scores run 0 to 10).
    """
    ticker = (it.get("ticker") or "").upper()
    place = rank.get(ticker, 10_000)
    lift = 1.5 if ticker in pinned or place < 25 else 0.75 if place < 100 else 0.0
    return (float(it.get("score") or 0) + lift, it.get("published_date") or "")


def _recent(todo: List[Dict[str, Any]], max_age_days: int) -> List[Dict[str, Any]]:
    """Stories published within max_age_days of the newest story this run."""
    dates = [str(it.get("published_date") or "")[:10] for it in todo]
    newest = max((d for d in dates if d), default="")
    if not newest or max_age_days <= 0:
        return todo
    try:
        cutoff = (datetime.date.fromisoformat(newest) - datetime.timedelta(days=max_age_days)).isoformat()
    except ValueError:
        return todo
    return [it for it, d in zip(todo, dates) if not d or d >= cutoff]


# --- Putting it together --------------------------------------------------------------------

def _providers(gemini_key: str, groq_key: str, batch_size: Optional[int], inter_batch_delay: float) -> List[Dict[str, Any]]:
    """The free providers that have a key, in the order they are asked, with their limits.

    Per-day caps sit below the free plans' limits (Gemini Flash-Lite about 500 requests a day,
    Groq gpt-oss-120b 1,000 requests and 200,000 tokens a day) to leave room for retries and the
    economy page; each can be changed with an environment variable.
    """
    out = []
    if gemini_key:
        out.append({
            "name": "gemini", "key": gemini_key,
            "batch_size": batch_size or _env_int("GEMINI_BATCH_SIZE", 20),
            "snippet": SOURCE_SNIPPET_CHARS,
            "per_run": _env_int("GEMINI_MAX_BATCHES", 30),
            "per_day": _env_int("GEMINI_MAX_CALLS_PER_DAY", 150),
            "delay": inter_batch_delay,
        })
    if groq_key:
        out.append({
            "name": "groq", "key": groq_key,
            "batch_size": _env_int("GROQ_BATCH_SIZE", 10),
            "snippet": GROQ_SNIPPET_CHARS,
            "per_run": _env_int("GROQ_MAX_BATCHES", 45),
            "per_day": _env_int("GROQ_MAX_CALLS_PER_DAY", 50),
            "tokens_per_minute": _env_int("GROQ_TOKENS_PER_MINUTE", 8000),
            "delay": 2.0,
        })
    return out


def _run_provider(p: Dict[str, Any], todo: List[Dict[str, Any]], used_today: int) -> List[Dict[str, Any]]:
    """Send `todo` (already in priority order) to one provider until it, its budget or the list runs out.

    Marks the stories it summarized and returns the ones it never got an answer for.
    """
    name = p["name"]
    allowed = min(p["per_run"], max(0, p["per_day"] - used_today))
    if allowed <= 0:
        logger.info("%s: today's %d requests are used; leaving it for tomorrow.", name, p["per_day"])
        return todo
    try:
        model = _cached_model(p["key"]) if name == "gemini" else (os.environ.get("GROQ_MODEL", "").strip() or DEFAULT_GROQ_MODEL)
    except GeminiStop as e:
        _stop(name, str(e))
        return todo

    size = max(1, p["batch_size"])
    batches = [todo[i: i + size] for i in range(0, len(todo), size)]
    logger.info("%s (%s): %d stories waiting; up to %d requests of %d this run.", name, model, len(todo), allowed, size)
    left: List[Dict[str, Any]] = []
    written = failures_in_a_row = 0
    start_calls = CALLS_THIS_RUN.get(name, 0)
    for n, batch in enumerate(batches):
        if ai_stopped(name) or CALLS_THIS_RUN.get(name, 0) - start_calls >= allowed:
            left.extend(it for b in batches[n:] for it in b)
            break
        usage: Dict[str, int] = {}
        try:
            if name == "gemini":
                results = summarize_batch_with_gemini(batch, p["key"], model=model, snippet_chars=p["snippet"])
            else:
                results = summarize_batch_with_groq(batch, p["key"], model=model, snippet_chars=p["snippet"], usage=usage)
            failures_in_a_row = 0
        except GeminiStop as e:
            _stop(name, str(e))
            left.extend(it for b in batches[n:] for it in b)
            break
        except BatchFailed as e:
            logger.warning("%s batch %d got no answer: %s", name, n + 1, e)
            left.extend(batch)
            failures_in_a_row += 1
            if failures_in_a_row >= 2:
                _stop(name, "two requests in a row got no answer")
                left.extend(it for b in batches[n + 1:] for it in b)
                break
            results = None
        except Exception as e:
            logger.warning("%s batch %d failed: %s", name, n + 1, e)
            left.extend(batch)
            results = None
        for it in batch if results is not None else []:
            if results.get(it.get("item_uid")):
                it["llm_summary"] = results[it["item_uid"]]
                it["summary_origin"] = f"ai:{model}"
                written += 1
        if n + 1 < len(batches):
            wait = p["delay"]
            if p.get("tokens_per_minute") and usage.get("tokens"):
                # Stay under the per-minute token limit, with 15% to spare.
                wait = max(wait, usage["tokens"] * 60.0 / (p["tokens_per_minute"] * 0.85))
            time.sleep(wait)
    logger.info("%s wrote %d checked summaries in %d requests.", name, written, CALLS_THIS_RUN.get(name, 0) - start_calls)
    return left


def summarize_items(
    items: List[Dict[str, Any]],
    api_key: Optional[str] = None,
    batch_size: Optional[int] = None,
    inter_batch_delay: float = 6.5,
    **kwargs,
) -> List[Dict[str, Any]]:
    """Attach a short summary to each item, from a free AI model where it can be trusted.

    - Stories summarized on an earlier run keep that summary (read from the database when `db_path`
      is passed), so the free quota goes on new stories only.
    - Only stories from the last AI_MAX_AGE_DAYS days (default 7) are sent.
    - They go in priority order: score, lifted for the biggest companies on the watchlist and any
      in AI_PRIORITY_TICKERS. Many stories go in each request.
    - Gemini is asked first; Groq (GROQ_API_KEY) takes whatever Gemini couldn't, e.g. once its
      daily quota is used. Each has a per-run and per-day request cap; the rest wait for the next run.
    - A summary is only kept if every number in it appears in the source text.
    - Anything without one gets the keyword fallback, marked "template" so the site doesn't show it.
    """
    db_path = kwargs.get("db_path")
    # Each pipeline run starts fresh: a provider that said no yesterday may say yes today.
    _STOPPED.clear()
    _CALLS_SAVED.update(CALLS_THIS_RUN)
    gemini_key = (api_key or os.environ.get("GEMINI_API_KEY", "")).strip()
    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    cached = _cached_ai_summaries(db_path) if db_path else {}
    for it in items:
        hit = cached.get(it.get("item_uid"))
        if hit and not it.get("llm_summary"):
            it["llm_summary"], it["summary_origin"] = hit
        elif it.get("llm_summary") and not it.get("summary_origin"):
            it["summary_origin"] = "given"

    todo = [
        it for it in items
        if not it.get("llm_summary")
        and (it.get("form_or_type") or "").upper() not in SKIP_AI_FORMS
        and len((it.get("summary") or "").strip()) >= 40
        and not (it.get("summary") or "").startswith("Official SEC submission")
    ]
    todo = _recent(todo, _env_int("AI_MAX_AGE_DAYS", DEFAULT_MAX_AGE_DAYS))
    rank = _popularity(kwargs.get("watchlist_path"))
    pinned = {t.strip().upper() for t in os.environ.get("AI_PRIORITY_TICKERS", "").split(",") if t.strip()}
    todo.sort(key=lambda it: _priority(it, rank, pinned), reverse=True)

    providers = _providers(gemini_key, groq_key, batch_size, inter_batch_delay)
    if todo and providers:
        used = _usage_today(db_path)
        waiting = len(todo)
        for p in providers:
            if not todo:
                break
            if ai_stopped(p["name"]):
                continue
            todo = _run_provider(p, todo, used.get(p["name"], 0))
        save_ai_usage(db_path)
        new = [it for it in items if str(it.get("summary_origin") or "").startswith("ai:") and it.get("item_uid") not in cached]
        _save_ai_summaries(db_path, new)
        logger.info(
            "AI summaries: %d new stories were waiting, %d written, %d left for the next run. Requests today: %s.",
            waiting, len(new), len(todo),
            ", ".join(f"{p['name']} {_usage_today(db_path).get(p['name'], CALLS_THIS_RUN.get(p['name'], 0))} of {p['per_day']}" for p in providers),
        )
    elif not providers:
        logger.info("No GEMINI_API_KEY or GROQ_API_KEY set; using keyword summaries, which the site doesn't display.")

    for it in items:
        if not it.get("llm_summary"):
            it["llm_summary"] = generate_fallback_summary(it)
            it["summary_origin"] = "template"
    return items
