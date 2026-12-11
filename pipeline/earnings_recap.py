"""How a stock reacted to its earnings report, from the daily closes the pipeline already has.

A company reporting before the open (or during the day) is judged on that day's close against the
day before; one reporting after the close is judged on the next trading day. When the time of day
isn't known, or that day hasn't traded yet, no reaction is given rather than a guess.
"""

from typing import Any, Dict, List, Optional

from pipeline.moves import _closes, _returns


def _reaction_day(dates: List[str], report_day: str, hour: str) -> Optional[str]:
    if hour in ("bmo", "dmh"):
        return report_day if report_day in dates else None
    if hour == "amc":
        later = [d for d in dates if d > report_day]
        return later[0] if later else None
    return None


def attach_reactions(results: List[Dict[str, Any]], performance: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Each result with "re": {"d", "m", "mk"} (the reaction day, the stock's move and the S&P 500's,
    in percent) when the closes show it, else without one."""
    performance = performance or {}
    spy = _returns(_closes(performance.get("benchmark")))
    companies = performance.get("companies") or {}
    out = []
    for r in results:
        item = dict(r)
        closes = _closes((companies.get(r["t"]) or {}).get("target"))
        rets = _returns(closes)
        day = _reaction_day([d for d, _ in closes], r["d"], r.get("hr") or "")
        if day and day in rets:
            item["re"] = {"d": day, "m": round(rets[day], 1),
                          "mk": round(spy[day], 1) if day in spy else None}
        out.append(item)
    return out
