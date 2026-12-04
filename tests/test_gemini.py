"""Gemini: a model that exists, the key kept out of URLs, no invented numbers, and no wasted quota."""

import io
import json
import urllib.error
from unittest import mock

from pipeline import summarize as sm
from pipeline.persist import save_news_items
from pipeline.render import _ai_summary

KEY = "test-key-not-real"


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def info(self):
        return {}


def answer(obj):
    return FakeResponse(json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(obj)}]}}]}).encode())


def http_error(code, message="nope"):
    return urllib.error.HTTPError("u", code, "err", {}, io.BytesIO(json.dumps({"error": {"message": message}}).encode()))


def story(uid, summary="Nxera to receive US$100 million upfront and up to US$1.37 billion in milestones.", score=8.0, form="news"):
    return {"item_uid": uid, "ticker": "ABBV", "company_name": "AbbVie", "headline": "AbbVie licenses Nxera drug",
            "summary": summary, "score": score, "published_date": "2026-11-05", "form_or_type": form,
            "source": "news_media", "source_label": "News", "source_type": "news", "url": "https://x.test/" + uid}


def test_newest_stable_flash_lite_model_is_chosen():
    models = {"models": [
        {"name": "models/gemini-2.0-flash", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-3.0-flash", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-3.5-flash-preview-05-20", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-3.5-flash-lite", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-3.5-flash-image", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
    ]}
    with mock.patch.dict("os.environ", {"GEMINI_MODEL": ""}), \
         mock.patch("urllib.request.urlopen", return_value=FakeResponse(json.dumps(models).encode())):
        assert sm.choose_gemini_model(KEY) == "gemini-3.5-flash-lite"


def test_configured_model_wins_without_a_request():
    with mock.patch.dict("os.environ", {"GEMINI_MODEL": "gemini-x-flash"}), mock.patch("urllib.request.urlopen") as op:
        assert sm.choose_gemini_model(KEY) == "gemini-x-flash"
        op.assert_not_called()


def test_key_travels_in_a_header_never_the_url():
    seen = []

    def capture(req, timeout=0):
        seen.append(req)
        return answer({"a": "Nxera gets US$100 million upfront."})

    with mock.patch("urllib.request.urlopen", side_effect=capture):
        sm.summarize_batch_with_gemini([story("a")], KEY, model="gemini-test-flash")
    assert KEY not in seen[0].full_url
    assert seen[0].get_header("X-goog-api-key") == KEY


def test_summary_with_a_number_not_in_the_source_is_dropped():
    reply = {"a": "Nxera receives US$100 million upfront, up to US$1.37 billion later.",
             "b": "Nxera receives US$150 million upfront."}
    with mock.patch("urllib.request.urlopen", return_value=answer(reply)):
        kept = sm.summarize_batch_with_gemini([story("a"), story("b")], KEY, model="m")
    assert kept == {"a": reply["a"]}


def test_grounding_ignores_thousands_separators():
    assert sm.grounded("Sold 2,399 shares", "sold 2399 shares at $325.75")
    assert not sm.grounded("Sold 2,400 shares", "sold 2399 shares")


def test_a_retired_model_stops_the_run_after_one_request():
    calls = []

    def fail(req, timeout=0):
        calls.append(req)
        raise http_error(404, "models/gemini-2.5-flash is not found for API version v1beta")

    items = [story(str(i)) for i in range(60)]
    with mock.patch.dict("os.environ", {"GEMINI_MODEL": "gemini-2.5-flash"}), \
         mock.patch("urllib.request.urlopen", side_effect=fail), mock.patch("time.sleep"):
        out = sm.summarize_items(items, api_key=KEY)
    assert len(calls) == 1
    assert all(it["summary_origin"] == "template" and it["llm_summary"] for it in out)


def test_insider_forms_and_bare_filings_are_not_sent():
    items = [story("f4", form="4"), story("sec", summary="Official SEC submission (8-K). Accession: 1"), story("n")]
    sent = []

    def capture(req, timeout=0):
        sent.append(json.loads(req.data)["contents"][0]["parts"][0]["text"])
        return answer({"n": "Nxera gets US$100 million upfront."})

    with mock.patch.dict("os.environ", {"GEMINI_MODEL": "m"}), mock.patch("urllib.request.urlopen", side_effect=capture):
        out = sm.summarize_items(items, api_key=KEY)
    assert len(sent) == 1 and '"f4"' not in sent[0] and '"sec"' not in sent[0]
    assert {it["item_uid"]: it["summary_origin"] for it in out} == {"f4": "template", "sec": "template", "n": "ai:m"}


def test_stories_summarized_on_an_earlier_run_are_not_sent_again(tmp_path):
    db = str(tmp_path / "t.db")
    first = [story("a")]
    with mock.patch.dict("os.environ", {"GEMINI_MODEL": "m"}), \
         mock.patch("urllib.request.urlopen", return_value=answer({"a": "Nxera gets US$100 million upfront."})):
        sm.summarize_items(first, api_key=KEY, db_path=db)
    save_news_items(first, db_path=db)

    again = [story("a")]
    with mock.patch.dict("os.environ", {"GEMINI_MODEL": "m"}), mock.patch("urllib.request.urlopen") as op:
        sm.summarize_items(again, api_key=KEY, db_path=db)
        op.assert_not_called()
    assert again[0]["llm_summary"] == "Nxera gets US$100 million upfront."
    assert again[0]["summary_origin"] == "ai:m"


def test_per_run_cap_spends_quota_on_the_highest_scores_first():
    items = [story(f"s{i}", score=i) for i in range(10)]
    sent = []

    def capture(req, timeout=0):
        sent.append(req.data.decode())
        return answer({})

    with mock.patch.dict("os.environ", {"GEMINI_MODEL": "m", "GEMINI_MAX_BATCHES": "1"}), \
         mock.patch("urllib.request.urlopen", side_effect=capture):
        sm.summarize_items(items, api_key=KEY, batch_size=3)
    assert len(sent) == 1
    assert '\\"s9\\"' in sent[0] or '"s9"' in sent[0]
    assert '"s0"' not in sent[0] and '\\"s0\\"' not in sent[0]


def test_site_only_shows_checked_ai_summaries():
    assert _ai_summary({"llm_summary": "Nxera gets US$100 million.", "summary_origin": "ai:m"}) == "Nxera gets US$100 million."
    assert _ai_summary({"llm_summary": "Antitrust regulatory scrutiny.", "summary_origin": "template"}) == ""
    assert _ai_summary({"llm_summary": "Antitrust regulatory scrutiny."}) == ""


def test_bold_figures_leave_sentence_punctuation_outside():
    from pipeline.render import _figures_html
    html = str(_figures_html("EPS $5.06, up from $1.82. Sales rose 12 percent."))
    assert '<strong class="fig">$5.06</strong>,' in html
    assert '<strong class="fig">$1.82</strong>.' in html
    assert '<strong class="fig">12 percent</strong>' in html


def test_economy_line_uses_the_header_key_and_drops_invented_numbers():
    from pipeline.economic import generate_economic_synthesis
    seen = []

    def reply(req, timeout=0):
        seen.append(req)
        return answer_text("Rates at 4.25% could lift borrowing costs 30% for NVDA.")

    def answer_text(t):
        return FakeResponse(json.dumps({"candidates": [{"content": {"parts": [{"text": t}]}}]}).encode())

    with mock.patch.dict("os.environ", {"GEMINI_MODEL": "m-econ"}), mock.patch("urllib.request.urlopen", side_effect=reply):
        line = generate_economic_synthesis("interest_rates", "Fed funds rate", "4.25%", "up", 0.25, ["NVDA"], api_key=KEY)
    assert KEY not in seen[0].full_url
    assert "30%" not in line  # 30 was not in the prompt, so the plain fallback is used


def test_merges_do_not_spend_the_gemini_quota():
    """Every merge to main runs the pipeline; on 2026-11-06 eight runs used up the free daily quota."""
    from pathlib import Path
    text = Path(".github/workflows/daily-run.yml").read_text(encoding="utf-8")
    assert "GEMINI_API_KEY: \"${{ github.event_name != 'push' && secrets.GEMINI_API_KEY || '' }}\"" in text
    assert text.count("secrets.GEMINI_API_KEY") == 1


# --- Spending the free quotas well, and the Groq fallback ----------------------------------------

def groq_answer(obj, tokens=3000):
    return FakeResponse(json.dumps({"choices": [{"message": {"content": json.dumps(obj)}}],
                                    "usage": {"total_tokens": tokens}}).encode())


def per_day_429():
    body = {"error": {"message": "You exceeded your current quota", "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
         "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}
    return urllib.error.HTTPError("u", 429, "err", {}, io.BytesIO(json.dumps(body).encode()))


def test_groq_takes_over_when_gemini_runs_out_for_the_day():
    gemini_calls, groq_reqs = [], []

    def route(req, timeout=0):
        if "groq.com" in req.full_url:
            groq_reqs.append(req)
            ids = [p["id"] for p in json.loads(json.loads(req.data)["messages"][1]["content"])]
            return groq_answer({i: "Nxera gets US$100 million upfront." for i in ids})
        gemini_calls.append(req)
        raise per_day_429()

    items = [story(f"s{i}") for i in range(4)]
    with mock.patch.dict("os.environ", {"GEMINI_MODEL": "m", "GROQ_API_KEY": "groq-test", "GROQ_MODEL": ""}), \
         mock.patch("urllib.request.urlopen", side_effect=route), mock.patch("time.sleep"):
        out = sm.summarize_items(items, api_key=KEY)
    assert len(gemini_calls) == 1  # a per-day 429 is not retried
    assert len(groq_reqs) == 1  # four stories, one request
    assert "groq-test" not in groq_reqs[0].full_url
    assert groq_reqs[0].get_header("Authorization") == "Bearer groq-test"
    assert json.loads(groq_reqs[0].data)["reasoning_effort"] == "low"
    assert {it["summary_origin"] for it in out} == {"ai:openai/gpt-oss-120b"}


def test_groq_numbers_are_checked_too():
    reply = {"a": "Nxera receives US$100 million upfront.", "b": "Nxera receives US$150 million upfront."}
    with mock.patch("urllib.request.urlopen", return_value=groq_answer(reply)):
        kept = sm.summarize_batch_with_groq([story("a"), story("b")], "k", model="m")
    assert kept == {"a": reply["a"]}


def test_a_timeout_is_not_retried_and_two_in_a_row_hand_over():
    calls = []

    def slow(req, timeout=0):
        calls.append(req)
        raise TimeoutError("The read operation timed out")

    items = [story(f"s{i}") for i in range(10)]
    with mock.patch.dict("os.environ", {"GEMINI_MODEL": "m", "GROQ_API_KEY": ""}), \
         mock.patch("urllib.request.urlopen", side_effect=slow), mock.patch("time.sleep"):
        sm.summarize_items(items, api_key=KEY, batch_size=2)
    assert len(calls) == 2
    assert sm.ai_stopped("gemini")


def test_overload_gets_one_retry_only():
    calls = []

    def busy(req, timeout=0):
        calls.append(req)
        raise http_error(503, "high demand")

    with mock.patch("urllib.request.urlopen", side_effect=busy), mock.patch("time.sleep"):
        try:
            sm.summarize_batch_with_gemini([story("a")], KEY, model="m")
        except sm.BatchFailed:
            pass
    assert len(calls) == 2


def test_the_daily_cap_holds_across_runs(tmp_path):
    db = str(tmp_path / "t.db")
    calls = []

    def empty(req, timeout=0):
        calls.append(req)
        return answer({})

    env = {"GEMINI_MODEL": "m", "GROQ_API_KEY": "", "GEMINI_MAX_CALLS_PER_DAY": "3"}
    with mock.patch.dict("os.environ", env), mock.patch("urllib.request.urlopen", side_effect=empty), mock.patch("time.sleep"):
        sm.summarize_items([story(f"a{i}") for i in range(2)], api_key=KEY, batch_size=1, db_path=db)
        sm.summarize_items([story(f"b{i}") for i in range(5)], api_key=KEY, batch_size=1, db_path=db)
    assert len(calls) == 3


def test_kept_summaries_outlive_the_story_cap(tmp_path):
    """The news table keeps a fixed number of stories; a pruned story that comes back isn't new."""
    import sqlite3
    db = str(tmp_path / "t.db")
    with mock.patch.dict("os.environ", {"GEMINI_MODEL": "m", "GROQ_API_KEY": ""}), \
         mock.patch("urllib.request.urlopen", return_value=answer({"a": "Nxera gets US$100 million upfront."})):
        sm.summarize_items([story("a")], api_key=KEY, db_path=db)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM news_items").fetchone()[0] == 0  # never saved, as if pruned
    again = [story("a")]
    with mock.patch.dict("os.environ", {"GEMINI_MODEL": "m"}), mock.patch("urllib.request.urlopen") as op:
        sm.summarize_items(again, api_key=KEY, db_path=db)
        op.assert_not_called()
    assert again[0]["summary_origin"] == "ai:m"


def test_biggest_companies_go_first_at_equal_score(tmp_path):
    wl = tmp_path / "w.yaml"
    wl.write_text("tickers:\n" + "".join(f"  - symbol: T{i}\n" for i in range(300)))
    small, big = story("small", score=6.0), story("big", score=6.0)
    small["ticker"], big["ticker"] = "T250", "T3"
    real_news_on_small = story("real", score=9.0)
    real_news_on_small["ticker"] = "T280"
    sent = []

    def capture(req, timeout=0):
        sent.append([p["id"] for p in json.loads(json.loads(req.data)["contents"][0]["parts"][0]["text"][len(sm.PROMPT):])])
        return answer({})

    with mock.patch.dict("os.environ", {"GEMINI_MODEL": "m", "GROQ_API_KEY": ""}), \
         mock.patch("urllib.request.urlopen", side_effect=capture), mock.patch("time.sleep"):
        sm.summarize_items([small, big, real_news_on_small], api_key=KEY, batch_size=1, watchlist_path=str(wl))
    assert [s[0] for s in sent] == ["real", "big", "small"]


def test_pinned_tickers_get_the_lift():
    assert sm._priority({"ticker": "zzz", "score": 5}, {}, {"ZZZ"})[0] == 6.5
    assert sm._priority({"ticker": "zzz", "score": 5}, {}, set())[0] == 5.0


def test_only_recent_stories_are_sent():
    new, old = story("new"), story("old")
    new["published_date"], old["published_date"] = "2026-12-04", "2026-11-20"
    sent = []

    def capture(req, timeout=0):
        sent.append(req.data.decode())
        return answer({})

    with mock.patch.dict("os.environ", {"GEMINI_MODEL": "m", "GROQ_API_KEY": ""}), \
         mock.patch("urllib.request.urlopen", side_effect=capture):
        out = sm.summarize_items([new, old], api_key=KEY)
    assert len(sent) == 1 and "new" in sent[0] and '\\"old\\"' not in sent[0]
    assert out[1]["summary_origin"] == "template"


def test_merges_do_not_spend_the_groq_quota_either():
    from pathlib import Path
    text = Path(".github/workflows/daily-run.yml").read_text(encoding="utf-8")
    assert "GROQ_API_KEY: \"${{ github.event_name != 'push' && secrets.GROQ_API_KEY || '' }}\"" in text
    assert text.count("secrets.GROQ_API_KEY") == 1
