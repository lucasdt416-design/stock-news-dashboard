import hashlib
import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from pipeline.db import get_db_connection, init_db

logger = logging.getLogger(__name__)


def save_news_items(
    items: List[Dict[str, Any]], db_path: Optional[str] = None
) -> Tuple[int, int]:
    """Save a list of scored and deduplicated news items into SQLite database.

    Returns:
        tuple (new_inserted_count, total_processed_count)
    """
    if not items:
        return (0, 0)

    init_db(db_path)
    conn = get_db_connection(db_path)
    new_count = 0

    with conn:
        for it in items:
            item_uid = it.get("item_uid")
            if not item_uid:
                raw_key = f"{it.get('ticker')}:{it.get('url') or it.get('headline')}"
                item_uid = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:16]

            rel_tickers = it.get("related_tickers", [])
            rel_tickers_str = ",".join(rel_tickers) if isinstance(rel_tickers, list) else str(rel_tickers or "")
            cross_refs = it.get("cross_references", [])
            cross_refs_str = json.dumps(cross_refs) if isinstance(cross_refs, list) else str(cross_refs or "")
            cross_ref_summary = it.get("cross_ref_summary", "")

            cursor = conn.execute(
                """
                INSERT INTO news_items (
                    item_uid,
                    ticker,
                    company_name,
                    source,
                    source_label,
                    source_type,
                    headline,
                    summary,
                    url,
                    published_date,
                    published_time,
                    form_or_type,
                    raw_id,
                    category,
                    score,
                    score_breakdown,
                    llm_summary,
                    related_tickers,
                    cross_references,
                    cross_ref_summary,
                    summary_origin
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(item_uid) DO UPDATE SET
                    category = excluded.category,
                    score = excluded.score,
                    score_breakdown = excluded.score_breakdown,
                    llm_summary = excluded.llm_summary,
                    headline = excluded.headline,
                    summary = excluded.summary,
                    related_tickers = excluded.related_tickers,
                    cross_references = excluded.cross_references,
                    cross_ref_summary = excluded.cross_ref_summary,
                    summary_origin = excluded.summary_origin
                """,
                (
                    item_uid,
                    it.get("ticker"),
                    it.get("company_name"),
                    it.get("source"),
                    it.get("source_label", it.get("source")),
                    it.get("source_type", "news"),
                    it.get("headline"),
                    it.get("summary"),
                    it.get("url"),
                    it.get("published_date"),
                    it.get("published_time"),
                    it.get("form_or_type"),
                    it.get("raw_id"),
                    it.get("category"),
                    float(it.get("score", 0.0)),
                    it.get("score_breakdown"),
                    it.get("llm_summary"),
                    rel_tickers_str,
                    cross_refs_str,
                    cross_ref_summary,
                    it.get("summary_origin"),
                ),
            )
            if cursor.rowcount > 0:
                new_count += 1

    conn.close()
    return (new_count, len(items))


def rescore_database_items(db_path: Optional[str] = None, **kwargs) -> int:
    """Re-compute scores and breakdowns for all existing records in SQLite database."""
    from pipeline.normalize import shared_sentences, strip_sentences
    from pipeline.score import score_item

    init_db(db_path)
    conn = get_db_connection(db_path)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM news_items").fetchall()]
    updated_count = 0
    # Teasers pasted under many stories come out first, and those stories are sorted again,
    # because the teaser was often the only thing that made them look like a lawsuit or a deal.
    teasers = shared_sentences(rows)

    with conn:
        for it in rows:
            if teasers and it.get("source") in ("news_media", "finnhub"):
                cleaned = strip_sentences(it.get("summary") or "", teasers)
                if cleaned != (it.get("summary") or ""):
                    it["summary"] = cleaned
                    it["category"] = None
            scored = score_item(it)
            conn.execute(
                """
                UPDATE news_items
                SET score = ?, score_breakdown = ?, category = ?, summary = ?
                WHERE item_uid = ?
                """,
                (
                    scored["score"],
                    scored["score_breakdown"],
                    scored["category"],
                    scored.get("summary") or "",
                    scored["item_uid"],
                ),
            )
            updated_count += 1

    conn.close()
    return updated_count


def _hydrate_news_row(r: sqlite3.Row) -> Dict[str, Any]:
    """Helper to hydrate database row into Python dict with parsed JSON fields."""
    d = dict(r)
    rel_str = d.get("related_tickers") or ""
    d["related_tickers_list"] = [t.strip() for t in rel_str.split(",") if t.strip()]
    raw_refs = d.get("cross_references") or ""
    try:
        d["cross_references_list"] = json.loads(raw_refs) if raw_refs.startswith("[") else []
    except Exception:
        d["cross_references_list"] = []
    return d


def get_all_news_items(
    ticker: Optional[str] = None,
    source: Optional[str] = None,
    category: Optional[str] = None,
    order_by: str = "score",
    limit: Optional[int] = None,
    db_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Retrieve news items sorted by score or publication date."""
    init_db(db_path)
    conn = get_db_connection(db_path)

    query = "SELECT * FROM news_items"
    conditions = []
    params: List[Any] = []

    if ticker:
        conditions.append("ticker = ?")
        params.append(ticker.upper())

    if source:
        conditions.append("source = ?")
        params.append(source.lower())

    if category:
        conditions.append("category = ?")
        params.append(category)

    if conditions:
        query += " WHERE " + " AND ".join(conditions)

    if order_by == "date":
        query += " ORDER BY published_date DESC, score DESC, id DESC"
    else:
        # Default order by score (highest impact first) then recency
        query += " ORDER BY score DESC, published_date DESC, id DESC"

    if limit is not None:
        query += " LIMIT ?"
        params.append(limit)

    cursor = conn.execute(query, params)
    rows = [_hydrate_news_row(row) for row in cursor.fetchall()]
    conn.close()
    return rows


def get_top_priority_items(
    limit: int = 8, min_score: Optional[float] = None, db_path: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Retrieve top highest-impact priority items (5-10 items)."""
    init_db(db_path)
    conn = get_db_connection(db_path)

    query = "SELECT * FROM news_items"
    params: List[Any] = []

    if min_score is not None:
        query += " WHERE score >= ?"
        params.append(min_score)

    query += " ORDER BY score DESC, published_date DESC, id DESC LIMIT ?"
    params.append(limit)

    cursor = conn.execute(query, params)
    rows = [_hydrate_news_row(row) for row in cursor.fetchall()]
    conn.close()
    return rows


def get_news_stats(db_path: Optional[str] = None) -> Dict[str, Any]:
    """Retrieve summary counts for tickers, sources, categories, and priority metrics."""
    init_db(db_path)
    conn = get_db_connection(db_path)

    total_cursor = conn.execute("SELECT COUNT(*) AS total FROM news_items")
    total = total_cursor.fetchone()["total"]

    high_priority_cursor = conn.execute(
        "SELECT COUNT(*) AS count FROM news_items WHERE score >= 7.0"
    )
    high_priority_count = high_priority_cursor.fetchone()["count"]

    avg_score_cursor = conn.execute("SELECT AVG(score) AS avg_score FROM news_items")
    avg_score_raw = avg_score_cursor.fetchone()["avg_score"]
    avg_score = round(avg_score_raw, 1) if avg_score_raw is not None else 0.0

    ticker_cursor = conn.execute(
        "SELECT ticker, COUNT(*) AS count FROM news_items GROUP BY ticker ORDER BY count DESC"
    )
    by_ticker = {row["ticker"]: row["count"] for row in ticker_cursor.fetchall()}

    source_cursor = conn.execute(
        "SELECT source_label, COUNT(*) AS count FROM news_items GROUP BY source_label ORDER BY count DESC"
    )
    by_source = {row["source_label"]: row["count"] for row in source_cursor.fetchall()}

    category_cursor = conn.execute(
        "SELECT category, COUNT(*) AS count FROM news_items GROUP BY category ORDER BY count DESC"
    )
    by_category = {row["category"]: row["count"] for row in category_cursor.fetchall() if row["category"]}

    latest_cursor = conn.execute(
        "SELECT MAX(published_date) AS latest_date FROM news_items"
    )
    latest_date = latest_cursor.fetchone()["latest_date"]

    conn.close()
    return {
        "total": total,
        "high_priority_count": high_priority_count,
        "avg_score": avg_score,
        "by_ticker": by_ticker,
        "by_source": by_source,
        "by_category": by_category,
        "latest_date": latest_date,
    }


def get_chart_data(db_path: Optional[str] = None) -> Dict[str, Any]:
    """Retrieve aggregated data series for Chart.js rendering."""
    init_db(db_path)
    conn = get_db_connection(db_path)

    # 1. Category Breakdown
    cat_cursor = conn.execute(
        """
        SELECT category, COUNT(*) AS count
        FROM news_items
        WHERE category IS NOT NULL AND category != ''
        GROUP BY category
        ORDER BY count DESC
        """
    )
    cat_rows = cat_cursor.fetchall()
    categories = [r["category"] for r in cat_rows]
    category_counts = [r["count"] for r in cat_rows]

    # 2. Timeline Frequency per Ticker
    time_cursor = conn.execute(
        """
        SELECT published_date, ticker, COUNT(*) AS count
        FROM news_items
        WHERE published_date IS NOT NULL AND published_date != ''
        GROUP BY published_date, ticker
        ORDER BY published_date ASC
        """
    )
    time_rows = time_cursor.fetchall()

    # Collect unique sorted dates (take last 14 most recent active dates)
    all_dates_set = sorted(list({r["published_date"] for r in time_rows}))
    recent_dates = all_dates_set[-14:] if len(all_dates_set) > 14 else all_dates_set

    # Priority order for watchlist tickers
    preferred_order = [
        "NVDA", "AAPL", "MSFT", "GOOGL", "AMZN", "META", "TSLA",
        "JPM", "JNJ", "XOM", "WMT", "DIS", "KO", "PFE", "BA"
    ]
    ticker_cursor = conn.execute(
        "SELECT DISTINCT ticker FROM news_items"
    )
    found_tickers = {r["ticker"] for r in ticker_cursor.fetchall()}
    tickers_list = [t for t in preferred_order if t in found_tickers] + sorted(
        list(found_tickers - set(preferred_order))
    )

    ticker_date_map: Dict[str, Dict[str, int]] = {
        t: {d: 0 for d in recent_dates} for t in tickers_list
    }

    for r in time_rows:
        d = r["published_date"]
        t = r["ticker"]
        if d in recent_dates and t in ticker_date_map:
            ticker_date_map[t][d] = r["count"]

    timeline_series = {
        t: [ticker_date_map[t].get(d, 0) for d in recent_dates]
        for t in tickers_list
    }

    # Short date label (MM/DD)
    date_labels = [d[5:] if len(d) >= 10 else d for d in recent_dates]

    conn.close()
    return {
        "categories": categories,
        "category_counts": category_counts,
        "timeline_dates": date_labels,
        "timeline_series": timeline_series,
    }


def get_recent_pipeline_runs(limit: int = 5, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Retrieve recent pipeline run telemetry reports from SQLite."""
    conn = get_db_connection(db_path)
    try:
        # Check if table exists
        check = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='pipeline_runs'"
        ).fetchone()
        if not check:
            conn.close()
            return []

        cursor = conn.execute("PRAGMA table_info(pipeline_runs)")
        cols = [r["name"] for r in cursor.fetchall()]
        has_news = "news_media_count" in cols
        select_cols = (
            "id, run_timestamp, edgar_count, company_ir_count, "
            + ("news_media_count, " if has_news else "0 AS news_media_count, ")
            + "total_raw, total_unique, high_impact_count, status, health_message, moving_avg_raw"
        )
        cursor = conn.execute(
            f"SELECT {select_cols} FROM pipeline_runs ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows
    except Exception as e:
        logger.warning("Could not fetch pipeline runs: %s", e)
        conn.close()
        return []


def get_latest_pipeline_run(db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Retrieve the most recent pipeline run telemetry report."""
    runs = get_recent_pipeline_runs(limit=1, db_path=db_path)
    return runs[0] if runs else None


def get_forthcoming_calendar(
    limit: int = 24, db_path: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Retrieve forthcoming corporate calendar events sorted by soonest date first."""
    conn = get_db_connection(db_path)
    try:
        check = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='calendar_events'"
        ).fetchone()
        if not check:
            conn.close()
            return []

        cursor = conn.execute(
            """
            SELECT id, ticker, company_name, event_type, source_type, event_date,
                   display_date, relative_badge, headline, details, source_url
            FROM calendar_events
            ORDER BY event_date ASC, ticker ASC
            LIMIT ?
            """,
            (limit,),
        )
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows
    except Exception as e:
        logger.warning("Could not fetch calendar events: %s", e)
        conn.close()
        return []


def get_economic_indicators(
    db_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Retrieve macroeconomic indicators with relevant watchlist ticker mappings from SQLite."""
    conn = get_db_connection(db_path)
    try:
        check = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='economic_indicators'"
        ).fetchone()
        if not check:
            conn.close()
            return []

        # Check if history_json / ai_synthesis columns exist
        cols = [col[1] for col in conn.execute("PRAGMA table_info(economic_indicators)").fetchall()]
        has_history = "history_json" in cols
        has_synthesis = "ai_synthesis" in cols

        select_cols = (
            "indicator_id, name, series_id, category, current_value, "
            "formatted_value, unit, previous_value, change_value, "
            "change_direction, observation_date, updated_at, "
            "context_note, relevant_tickers"
        )
        if has_history:
            select_cols += ", history_json"
        if has_synthesis:
            select_cols += ", ai_synthesis"
        if "source_url" not in cols:
            conn.close()
            return []  # stored before figures were read from FRED: placeholders, not readings
        select_cols += ", source_url, as_of, change_text"

        cursor = conn.execute(
            f"""
            SELECT {select_cols}
            FROM economic_indicators
            WHERE source_url IS NOT NULL AND source_url != ''
            ORDER BY 
                CASE indicator_id
                    WHEN 'interest_rates' THEN 1
                    WHEN 'treasury_10y' THEN 2
                    WHEN 'inflation' THEN 3
                    WHEN 'crude_oil' THEN 4
                    WHEN 'unemployment' THEN 5
                    ELSE 6
                END
            """
        )
        rows = []
        for r in cursor.fetchall():
            d = dict(r)
            raw_tickers = d.get("relevant_tickers") or ""
            d["tickers_list"] = [t.strip() for t in raw_tickers.split(",") if t.strip()]
            raw_hist = d.get("history_json") or ""
            try:
                d["history"] = json.loads(raw_hist) if raw_hist.startswith("[") else []
            except Exception:
                d["history"] = []
            rows.append(d)
        conn.close()
        return rows
    except Exception as e:
        logger.warning("Could not fetch economic indicators: %s", e)
        conn.close()
        return []


# The database keeps about this many stories per company, newest first (10-Qs and 10-Ks are always
# kept). It was a flat 1,000 when the watchlist was the S&P 100; a flat number would leave a
# 300-company site with a third as much history per company.
ITEMS_PER_COMPANY = 10
MIN_ITEM_CAP = 1000


def item_cap(company_count: int) -> int:
    """How many stories to keep for a watchlist of this size."""
    return max(MIN_ITEM_CAP, ITEMS_PER_COMPANY * max(0, int(company_count or 0)))


def prune_news_items(
    max_age_days: int = 90,
    max_total_items: int = 1000,
    max_items: Optional[int] = None,
    db_path: Optional[str] = None,
    reference_date: Optional[datetime] = None,
    **kwargs,
) -> Dict[str, Any]:
    """Archive / prune news items older than ~90 days and enforce a hard safety cap of 1,000 items.

    This implements build-plan.md's recommendation to keep database size optimal
    and performant across CI/CD caching runs. The `pipeline_runs` health table is
    intentionally untouched and preserved indefinitely.

    Args:
        max_age_days: Delete items with published_date older than this number of days (default 90).
        max_total_items: Hard safety cap on total news items retained (default 1,000).
        db_path: Optional path to SQLite database.
        reference_date: Optional reference datetime for cutoff calculation (defaults to current UTC).

    Returns:
        Dictionary with initial_count, cutoff_date, deleted_by_age, deleted_by_cap, total_deleted, remaining_count.
    """
    if max_items is not None:
        max_total_items = max_items

    init_db(db_path)
    conn = get_db_connection(db_path)

    ref_dt = reference_date or datetime.now(timezone.utc)
    cutoff_str = (ref_dt - timedelta(days=max_age_days)).strftime("%Y-%m-%d")

    initial_count = 0
    deleted_by_age = 0
    deleted_by_cap = 0
    deleted_filings = 0

    with conn:
        # 1. Get starting item count
        cursor = conn.execute("SELECT count(*) FROM news_items")
        initial_count = cursor.fetchone()[0]

        # 2. Step A: Prune items older than 90 days (exempting latest statutory 10-Q/10-K filings)
        del_cursor = conn.execute(
            """
            DELETE FROM news_items
            WHERE (form_or_type IS NULL OR form_or_type NOT IN ('10-Q', '10-K', '10-Q/A', '10-K/A'))
              AND (
                  (published_date IS NOT NULL AND published_date != '' AND published_date < ?)
                  OR ((published_date IS NULL OR published_date = '') AND created_at < ?)
              )
            """,
            (cutoff_str, cutoff_str),
        )
        deleted_by_age = del_cursor.rowcount

        # Also prune legacy filings table if present
        try:
            filings_check = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='filings'"
            ).fetchone()
            if filings_check:
                f_cursor = conn.execute(
                    """
                    DELETE FROM filings
                    WHERE (filing_date IS NOT NULL AND filing_date != '' AND filing_date < ?)
                       OR ((filing_date IS NULL OR filing_date = '') AND created_at < ?)
                    """,
                    (cutoff_str, cutoff_str),
                )
                deleted_filings = f_cursor.rowcount
        except Exception as e:
            logger.debug("Legacy filings table cleanup skipped: %s", e)

        # 3. Step B: Enforce hard safety cap of max_total_items (e.g. 1000), preserving statutory filings
        cursor = conn.execute("SELECT count(*) FROM news_items")
        count_after_age = cursor.fetchone()[0]

        if count_after_age > max_total_items:
            cap_cursor = conn.execute(
                """
                DELETE FROM news_items
                WHERE id NOT IN (
                    SELECT id FROM (
                        SELECT id FROM news_items
                        WHERE form_or_type IN ('10-Q', '10-K', '10-Q/A', '10-K/A')
                        UNION
                        SELECT id FROM (
                            SELECT id FROM news_items
                            ORDER BY published_date DESC, created_at DESC, id DESC
                            LIMIT ?
                        )
                    )
                )
                """,
                (max_total_items,),
            )
            deleted_by_cap = cap_cursor.rowcount

        # 4. Final remaining count
        cursor = conn.execute("SELECT count(*) FROM news_items")
        final_count = cursor.fetchone()[0]

    conn.close()

    total_deleted = deleted_by_age + deleted_by_cap
    logger.info(
        "Database pruning complete: %d items removed (%d by >%dd age cutoff [%s], %d by %d-item cap). %d remaining in news_items.",
        total_deleted,
        deleted_by_age,
        max_age_days,
        cutoff_str,
        deleted_by_cap,
        max_total_items,
        final_count,
    )

    return {
        "initial_count": initial_count,
        "cutoff_date": cutoff_str,
        "deleted_by_age": deleted_by_age,
        "deleted_by_cap": deleted_by_cap,
        "deleted_filings": deleted_filings,
        "total_deleted": total_deleted,
        "remaining_count": final_count,
    }

