"""Earnings already reported: what's read from Finnhub, and how the stock reacted."""

import datetime

from collectors.earnings_calendar import collect_recent_results, parse_reported_results
from pipeline.earnings_recap import attach_reactions
from pipeline.portfolio_page import brief_data

TODAY = datetime.date(2026, 12, 11)


def raw(symbol, day, hour="amc", eps=1.5, eps_est=1.4, rev=10e9, rev_est=9.8e9, quarter=4, year=2026):
    return {"symbol": symbol, "date": day, "hour": hour, "epsActual": eps, "epsEstimate": eps_est,
            "revenueActual": rev, "revenueEstimate": rev_est, "quarter": quarter, "year": year}


def test_only_reported_results_for_followed_companies_in_the_window_are_kept():
    events = [
        raw("AAPL", "2026-12-09"),
        raw("AAPL", "2026-12-09"),                    # a repeat counts once
        raw("MSFT", "2026-12-10", eps=None),          # no actual figure yet: not reported
        raw("ZZZZ", "2026-12-10"),                    # not followed
        raw("NVDA", "2026-11-20"),                    # too old
        raw("NVDA", "2026-12-12"),                    # in the future
        raw("AMZN", "not a date"),
        raw("META", "2026-12-08", hour="weird", eps_est=None, rev="1", quarter=9, year=True),
        "junk",
    ]
    out = parse_reported_results(events, ["aapl", "MSFT", "NVDA", "AMZN", "META"], TODAY)
    assert [(r["t"], r["d"]) for r in out] == [("AAPL", "2026-12-09"), ("META", "2026-12-08")]
    assert out[0] == {"t": "AAPL", "d": "2026-12-09", "hr": "amc", "q": 4, "y": 2026,
                      "eps": 1.5, "epsEst": 1.4, "rev": 10e9, "revEst": 9.8e9}
    # What Finnhub doesn't give stays missing rather than being filled in.
    assert out[1]["hr"] == "" and out[1]["epsEst"] is None and out[1]["rev"] is None
    assert out[1]["q"] is None and out[1]["y"] is None


def test_no_key_means_no_request_and_no_results(monkeypatch):
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    asked = []
    assert collect_recent_results(["AAPL"], api_key="", today=TODAY, fetch=lambda a, b: asked.append(a) or []) == []
    assert asked == []


def test_one_request_covers_the_whole_window():
    asked = []

    def fetch(first, last):
        asked.append((first, last))
        return [raw("AAPL", "2026-12-09")]

    out = collect_recent_results(["AAPL"], api_key="k", today=TODAY, fetch=fetch)
    assert asked == [("2026-12-01", "2026-12-11")]
    assert [r["t"] for r in out] == ["AAPL"]


def series(points):
    return {"series": [{"date": d, "close": c} for d, c in points]}


PERF = {
    "benchmark": series([("2026-12-07", 100), ("2026-12-08", 101), ("2026-12-09", 100), ("2026-12-10", 102)]),
    "companies": {
        "AAPL": {"target": series([("2026-12-07", 200), ("2026-12-08", 210), ("2026-12-09", 210), ("2026-12-10", 199.5)])},
    },
}


def result(day, hour):
    return {"t": "AAPL", "d": day, "hr": hour, "q": 4, "y": 2026, "eps": 1, "epsEst": 1, "rev": None, "revEst": None}


def test_a_report_after_the_close_is_judged_on_the_next_trading_day():
    out = attach_reactions([result("2026-12-09", "amc")], PERF)
    assert out[0]["re"] == {"d": "2026-12-10", "m": -5.0, "mk": 2.0}


def test_a_report_before_the_open_is_judged_on_that_day():
    out = attach_reactions([result("2026-12-08", "bmo")], PERF)
    assert out[0]["re"] == {"d": "2026-12-08", "m": 5.0, "mk": 1.0}


def test_no_reaction_is_claimed_when_it_cant_be_known():
    out = attach_reactions([result("2026-12-10", "amc"),    # the next day hasn't traded yet
                            result("2026-12-09", ""),       # time of day unknown
                            dict(result("2026-12-08", "bmo"), t="MSFT")], PERF)   # no closes
    assert all("re" not in r for r in out)
    assert attach_reactions([result("2026-12-08", "bmo")], None)[0].get("re") is None


def test_the_brief_carries_recent_results_and_what_was_out_on_a_big_day():
    deck = {"cards": [{"symbol": "AAPL", "days": [
        {"date": "2026-12-10", "move": -5.0, "market": 2.0, "verdict": "own",
         "stories": [{"headline": "Apple results", "url": "https://example.com/a"}]},
        {"date": "2026-12-09", "move": 3.0, "market": 0.1, "verdict": "own",
         "stories": [{"headline": "Odd link", "url": "javascript:alert(1)"}]},
        {"date": "2026-12-08", "move": 3.0, "market": 0.1, "verdict": "own", "stories": []},
    ]}]}
    results = [result("2026-12-09", "amc"), result("2026-11-01", "amc")]
    brief = brief_data([], [], deck, "2026-12-11", today=TODAY, results=results)
    assert [r["d"] for r in brief["results"]] == ["2026-12-09"]
    days = {d["d"]: d for d in brief["days"]}
    assert days["2026-12-10"]["w"] == "Apple results" and days["2026-12-10"]["wu"] == "https://example.com/a"
    assert days["2026-12-09"]["w"] == "Odd link" and "wu" not in days["2026-12-09"]
    assert "w" not in days["2026-12-08"]
    assert brief_data([], [], None, "2026-12-11", today=TODAY)["results"] == []
