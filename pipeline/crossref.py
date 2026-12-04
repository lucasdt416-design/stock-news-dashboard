"""Supplier / Customer Cross-Reference Intelligence Engine (Category #12).

Cross-references disclosures and news items across watchlist supply chains:
- Accurately assigns CUSTOMER vs. SUPPLIER roles relative to the item's focal company:
  - On NVDA's disclosures: MSFT, GOOGL, AMZN, META, TSLA are tagged as CUSTOMERS.
  - On AMZN / MSFT disclosures: NVDA is tagged as a SUPPLIER.
  - Third-party suppliers (e.g., TSM, ASML, Spirit AeroSystems) are tagged as SUPPLIERS.
- Tags items with related_tickers, structured relationship metadata, and UI badge summaries.
- Allows filtering by a ticker to surface direct disclosures and critical supply-chain intelligence.
"""

import logging
import re
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger(__name__)

# Common non-company stopwords to avoid false-positive supply chain matches
GENERIC_STOPWORDS = {
    "retail", "enterprise", "government", "governments", "consumers",
    "corporations", "utilities", "industrial", "hospitals", "hospital",
    "commercial", "creators", "advertisers", "developers", "fleet",
    "global", "prime", "moviegoers", "visitors", "borrowers", "depositors"
}


TICKER_LIKE = re.compile(r"[A-Z][A-Z0-9.\-]{0,5}")
NAME_WORDS = re.compile(
    r"(?<![\w.])(?:Inc|Incorporated|Corporation|Corp|Co|Company|Platforms|Holdings|Group|plc|Ltd|LLC|PBC|N\.V|S\.A|L\.P)\.?(?![\w])"
    r"|^The\s+", re.IGNORECASE)


def mentions(text: str, spelling: str) -> bool:
    """Whether text names this company. Tickers must appear in capitals ("LOW", not "low");
    names match in any case."""
    spelling = spelling.strip()
    if not spelling:
        return False
    if TICKER_LIKE.fullmatch(spelling):
        return bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(spelling)}(?![A-Za-z0-9])", text))
    return bool(re.search(rf"\b{re.escape(spelling)}\b", text, re.IGNORECASE))


def short_name(name: str) -> str:
    """"Micron Technology, Inc." -> "Micron Technology"."""
    name = re.sub(r"\s*,\s*(?=,|$)", "", NAME_WORDS.sub("", name))
    name = re.sub(r"\.com\b", "", name)
    return re.sub(r"\s{2,}", " ", name).strip(" ,&")


def build_supply_chain_index(watchlist: List[Dict[str, Any]], aliases: Optional[Dict[str, List[str]]] = None) -> Dict[str, Any]:
    """Build lookup indexes for customers, suppliers, and other spellings of the companies named."""
    customers_by_ticker: Dict[str, List[str]] = {}
    suppliers_by_ticker: Dict[str, List[str]] = {}
    ticker_to_name: Dict[str, str] = {}
    name_to_ticker: Dict[str, str] = {}

    for co in watchlist:
        sym = co.get("symbol", "")
        name = co.get("name", "")
        ticker_to_name[sym] = name

        clean_name = short_name(name)
        if clean_name:
            name_to_ticker[clean_name.lower()] = sym
        name_to_ticker[sym.lower()] = sym

        customers_by_ticker[sym] = [
            str(c).strip() for c in co.get("key_customers", [])
            if str(c).strip().lower() not in GENERIC_STOPWORDS and len(str(c).strip()) >= 2
        ]
        suppliers_by_ticker[sym] = [
            str(s).strip() for s in co.get("key_suppliers", [])
            if str(s).strip().lower() not in GENERIC_STOPWORDS and len(str(s).strip()) >= 2
        ]

    return {
        "customers_by_ticker": customers_by_ticker,
        "suppliers_by_ticker": suppliers_by_ticker,
        "ticker_to_name": ticker_to_name,
        "clean_names": {sym: short_name(name) for sym, name in ticker_to_name.items()},
        "name_to_ticker": name_to_ticker,
        "watchlist": watchlist,
        "aliases": {str(k): [str(a) for a in (v or [])] for k, v in (aliases or {}).items()},
    }


def find_supply_chain_matches_for_item(
    item: Dict[str, Any],
    sc_index: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Scan a news item's headline and summary for customer/supplier connections across the watchlist."""
    item_ticker = item.get("ticker", "")
    headline = item.get("headline", "")
    summary = item.get("summary", "") or ""
    llm_summary = item.get("llm_summary", "") or ""
    full_text = f"{headline} {summary} {llm_summary}"

    matches: List[Dict[str, Any]] = []
    seen_links: Set[str] = set()

    customers_by_ticker = sc_index["customers_by_ticker"]
    suppliers_by_ticker = sc_index["suppliers_by_ticker"]
    ticker_to_name = sc_index["ticker_to_name"]
    clean_names = sc_index["clean_names"]

    # 1. Evaluate relationships with other watchlist companies
    for target_co in sc_index["watchlist"]:
        target_sym = target_co.get("symbol")
        if target_sym == item_ticker:
            continue

        target_name = ticker_to_name.get(target_sym, target_sym)
        target_clean_name = clean_names.get(target_sym, "")

        # A. Check if target_sym is a CUSTOMER of item_ticker
        is_customer = False
        for cust_entity in customers_by_ticker.get(item_ticker, []):
            if cust_entity.upper() == target_sym or (len(target_clean_name) >= 3 and target_clean_name.lower() in cust_entity.lower()):
                is_customer = True
                break
        if not is_customer:
            for supp_entity in suppliers_by_ticker.get(target_sym, []):
                if supp_entity.upper() == item_ticker:
                    is_customer = True
                    break

        # B. Or a SUPPLIER to item_ticker
        is_supplier = False
        if not is_customer:
            for supp_entity in suppliers_by_ticker.get(item_ticker, []):
                if supp_entity.upper() == target_sym or (len(target_clean_name) >= 3 and target_clean_name.lower() in supp_entity.lower()):
                    is_supplier = True
                    break
        if not is_customer and not is_supplier:
            for cust_entity in customers_by_ticker.get(target_sym, []):
                if cust_entity.upper() == item_ticker:
                    is_supplier = True
                    break

        # Most companies have no link to this one, so the text is searched only when there is one:
        # with hundreds of companies, searching every story for every name took minutes.
        if not (is_customer or is_supplier):
            continue
        # Target company must be explicitly named in full_text
        target_mentioned = mentions(full_text, target_sym) or (
            len(target_clean_name) >= 3 and mentions(full_text, target_clean_name))
        if not target_mentioned:
            continue

        if is_customer:
            link_key = f"{target_sym}|Customer"
            if link_key not in seen_links:
                seen_links.add(link_key)
                matches.append({
                    "related_ticker": target_sym,
                    "related_company": target_name,
                    "relation_type": "Customer",
                    "matched_entity": target_sym,
                    "impact_note": f"{target_sym} is a key customer of {item_ticker}",
                })
            continue

        if is_supplier:
            link_key = f"{target_sym}|Supplier"
            if link_key not in seen_links:
                seen_links.add(link_key)
                matches.append({
                    "related_ticker": target_sym,
                    "related_company": target_name,
                    "relation_type": "Supplier",
                    "matched_entity": target_sym,
                    "impact_note": f"{target_sym} is a key supplier to {item_ticker}",
                })

    # 2. Check for third-party non-watchlist suppliers explicitly mentioned in full_text
    # (e.g. TSM, ASML, Foxconn, Spirit AeroSystems)
    for supp_entity in suppliers_by_ticker.get(item_ticker, []):
        if supp_entity.upper() in sc_index["ticker_to_name"]:
            continue
        if any(mentions(full_text, spelling) for spelling in [supp_entity] + sc_index["aliases"].get(supp_entity, [])):
            link_key = f"{supp_entity}|Supplier"
            if link_key not in seen_links:
                seen_links.add(link_key)
                matches.append({
                    "related_ticker": supp_entity,
                    "related_company": supp_entity,
                    "relation_type": "Supplier",
                    "matched_entity": supp_entity,
                    "impact_note": f"{supp_entity} is a key supplier to {item_ticker}",
                })

    # 3. Check for third-party non-watchlist customers explicitly mentioned in full_text
    # (e.g. XPeng, Rivian, BYD, Supermicro, Oracle)
    for cust_entity in customers_by_ticker.get(item_ticker, []):
        if cust_entity.upper() in sc_index["ticker_to_name"]:
            continue
        if any(mentions(full_text, spelling) for spelling in [cust_entity] + sc_index["aliases"].get(cust_entity, [])):
            link_key = f"{cust_entity}|Customer"
            if link_key not in seen_links:
                seen_links.add(link_key)
                matches.append({
                    "related_ticker": cust_entity,
                    "related_company": cust_entity,
                    "relation_type": "Customer",
                    "matched_entity": cust_entity,
                    "impact_note": f"{cust_entity} is a key customer of {item_ticker}",
                })

    return matches


def apply_supply_chain_cross_references(
    items: List[Dict[str, Any]],
    watchlist: Optional[List[Dict[str, Any]]] = None,
    watchlist_path: Optional[str] = None,
    aliases: Optional[Dict[str, List[str]]] = None,
    **kwargs,
) -> List[Dict[str, Any]]:
    """Process news items, tagging each with properly labeled supply-chain cross-references."""
    if not items:
        return items

    if (watchlist is None or aliases is None) and watchlist_path:
        import yaml
        try:
            with open(watchlist_path, "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
                if watchlist is None:
                    watchlist = cfg.get("tickers", [])
                if aliases is None:
                    aliases = cfg.get("aliases") or {}
        except Exception as e:
            logger.warning("Could not load watchlist from %s: %s", watchlist_path, e)

    if not watchlist:
        return items

    sc_index = build_supply_chain_index(watchlist, aliases)
    cross_ref_count = 0

    for it in items:
        matches = find_supply_chain_matches_for_item(it, sc_index)
        if matches:
            cross_ref_count += len(matches)
            related_tickers = sorted(list(set(m["related_ticker"] for m in matches)))
            it["related_tickers"] = related_tickers
            it["cross_references"] = matches

            # Create clean human-readable summary badges
            badge_parts = []
            for m in matches:
                badge_parts.append(f"{m['relation_type']}: {m['related_ticker']}")
            it["cross_ref_summary"] = " · ".join(badge_parts)

            # If item is general company announcement or press release, tag category relevance
            if it.get("category") in ("Company Announcement", "Relevant World News"):
                it["category"] = "Supplier/Customer News"
        else:
            it["related_tickers"] = []
            it["cross_references"] = []
            it["cross_ref_summary"] = ""

    logger.info(
        "Cross-reference engine complete: %d supply-chain connections identified across %d items",
        cross_ref_count,
        len(items),
    )
    return items
