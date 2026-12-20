"""Static HTML generator for the StockPulse site.

Renders one page per view from the database: index (front page), news (feed), calendar,
economic, company, and analytics. Pages share SHARED_CSS, NAVIGATION_LAYOUT_HTML, and
SHARED_MOBILE_JS. Design rules are in docs/redesign-plan.md.
"""

import base64
import glob
from collections import Counter
import hashlib
import json
import logging
import os
import re
import shutil
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote
import yaml
from jinja2 import Template
from markupsafe import Markup, escape
from pipeline.earnings_recap import attach_reactions
from pipeline.moves import build_deck
from pipeline.normalize import clean_text
from pipeline.portfolio_page import brief_data, build_portfolio_template, portfolio_data, portfolio_scripts
from pipeline.prices import write_price_files
from pipeline.quick import QUICK_CSS, QUICK_JS, build_compare_template, quick_data, write_quick_data
from pipeline.persist import (
    get_all_news_items,
    get_chart_data,
    get_economic_indicators,
    get_forthcoming_calendar,
    get_news_stats,
    get_recent_pipeline_runs,
    get_top_priority_items,
)

logger = logging.getLogger(__name__)

# Chart.js is served from the site itself, so charts still draw where a CDN is blocked and no
# outside host sees who opens a chart page. The file is copied into site/ on each render.
CHART_JS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor", "chart-4.4.7.umd.min.js")
CHART_JS_URL = "vendor/chart-4.4.7.umd.min.js"
SERVICE_WORKER_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sw.js")
ICONS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")
with open(CHART_JS_FILE, "rb") as _chart_js:
    CHART_JS_INTEGRITY = "sha384-" + base64.b64encode(hashlib.sha384(_chart_js.read()).digest()).decode("ascii")
CHART_JS_TAG_ATTRS = f'"{CHART_JS_URL}" integrity="{CHART_JS_INTEGRITY}" crossorigin="anonymous"'
SAFE_URL_PATTERN = re.compile(r"https?://[^\s\x00-\x1f\x7f\"'<>`]+", re.IGNORECASE)
# Code blocks only: a <script type="application/json"> holds data, which the browser never runs.
INLINE_SCRIPT_PATTERN = re.compile(r"<script(?![^>]*\b(?:src|type)=)[^>]*>(.*?)</script>", re.DOTALL)
INLINE_STYLE_PATTERN = re.compile(r"<style[^>]*>(.*?)</style>", re.DOTALL)


def format_human_headline(item: Dict[str, Any]) -> str:
    """Produce a clean human-readable executive title for any news or filing item."""
    raw = clean_text(item.get("headline", "") or "")
    co_name = item.get("company_name") or item.get("ticker", "")
    form = (item.get("form_or_type") or "").upper().strip()
    category = item.get("category", "")
    llm = item.get("llm_summary", "") or ""

    is_raw_edgar = (
        raw.startswith("SEC Form")
        or raw.startswith("FORM ")
        or ".htm" in raw.lower()
        or ".xml" in raw.lower()
        or "STATEMENT OF CHANGES" in raw
        or "xsl144" in raw.lower()
        or "primary_doc" in raw.lower()
    )

    if not is_raw_edgar:
        return raw

    if form == "8-K":
        if "financial results" in llm.lower() or "earnings" in llm.lower():
            return f"{co_name} Discloses Quarterly Financial Results"
        return f"{co_name} Discloses Material Corporate Event"
    elif form == "10-Q":
        return f"{co_name} Files Quarterly Financial Report (10-Q)"
    elif form == "10-K":
        return f"{co_name} Files Annual Financial Report (10-K)"
    elif form == "4":
        return f"{co_name} Reports Executive & Director Insider Transaction"
    elif form == "144":
        return f"{co_name} Files Notice of Proposed Securities Sale (Rule 144)"
    elif form in ("DEF 14A", "DEFA14A"):
        return f"{co_name} Files Definitive Proxy Statement"
    elif form in ("13F-HR", "13F"):
        return f"{co_name} Discloses Institutional Investment Holdings (13F)"
    elif form in ("SC 13G", "SC 13G/A", "SC 13D"):
        return f"{co_name} Discloses Beneficial Ownership Stake"
    elif category == "Earnings & Financials":
        return f"{co_name} Files Periodic Financial Disclosure"
    elif category == "Insider Transactions":
        return f"{co_name} Reports Insider Securities Transaction"
    elif category == "Regulation & Policy / Litigation":
        return f"{co_name} Discloses Regulatory & Governance Filing"
    else:
        return f"{co_name} Files Official Regulatory Filing ({form})"


# ==============================================================================
# SECTOR DIRECTORY & CATEGORIZATION SYSTEM
# ==============================================================================
SECTOR_METADATA = {
    "Technology": {
        "icon": "",
        "description": "Semiconductors, Cloud Software, AI & Consumer Tech",
        "symbols": ["NVDA", "AMD", "INTC", "AAPL", "MSFT", "GOOGL", "META", "TSLA"],
    },
    "Finance": {
        "icon": "",
        "description": "Global Banking & Investment Management",
        "symbols": ["JPM", "BAC", "GS"],
    },
    "Healthcare": {
        "icon": "",
        "description": "Pharmaceuticals, Biotechnology & Managed Care",
        "symbols": ["JNJ", "PFE", "ABBV", "UNH"],
    },
    "Energy": {
        "icon": "",
        "description": "Integrated Oil, Natural Gas & Energy Infrastructure",
        "symbols": ["XOM", "CVX"],
    },
    "Industrials": {
        "icon": "",
        "description": "Heavy Machinery & Industrial Equipment",
        "symbols": ["CAT"],
    },
    "Aerospace": {
        "icon": "",
        "description": "Commercial Aviation & Defense Propulsion",
        "symbols": ["BA", "GE"],
    },
    "Retail": {
        "icon": "",
        "description": "Retail Chains, Wholesale & E-Commerce",
        "symbols": ["WMT", "COST", "HD", "AMZN"],
    },
    "Consumer Staples": {
        "icon": "",
        "description": "Household Products, Beverages, Dining & Media",
        "symbols": ["PG", "KO", "MCD", "DIS"],
    },
    "Telecom": {
        "icon": "",
        "description": "Broadband, 5G Wireless & Telecom Infrastructure",
        "symbols": ["VZ"],
    },
    "Utilities": {
        "icon": "",
        "description": "Clean Power Generation & Electric Grid Utilities",
        "symbols": ["NEE"],
    },
    "Materials": {
        "icon": "",
        "description": "Chemicals, Metals, Mining & Packaging",
        "symbols": [],
    },
    "Real Estate": {
        "icon": "",
        "description": "Property Owners & Real Estate Investment Trusts",
        "symbols": [],
    },
    "Consumer Goods": {
        "icon": "",
        "description": "Cars, Clothing, Leisure & Homebuilders",
        "symbols": [],
    },
    "Other": {
        "icon": "",
        "description": "Companies not yet sorted into a sector",
        "symbols": [],
    },
}

# Sector names written by scripts/add_companies.py start with one of these, so they never
# depend on the keyword guesses below.
SECTOR_PREFIXES = (
    ("materials", "Materials"),
    ("real_estate", "Real Estate"),
    ("consumer_goods", "Consumer Goods"),
    ("healthcare", "Healthcare"),
    ("financial", "Finance"),
    ("tech_hardware", "Technology"),
    ("utilities", "Utilities"),
    ("telecommunications", "Telecom"),
    ("industrials", "Industrials"),
    ("other", "Other"),
)


def get_company_macro_sector(symbol: str, sector_str: str = "") -> str:
    """Classify any stock symbol or sector string into one of the macro sectors."""
    sym = (symbol or "").upper().strip()
    for sec_name, meta in SECTOR_METADATA.items():
        if sym in meta["symbols"]:
            return sec_name
    sec = (sector_str or "").lower()
    for prefix, sector in SECTOR_PREFIXES:
        if sec.startswith(prefix):
            return sector
    if any(k in sec for k in ["semi", "software", "search", "social", "cloud", "tech"]):
        return "Technology"
    if any(k in sec for k in ["bank", "financ"]):
        return "Finance"
    if any(k in sec for k in ["health", "pharma", "managed_care"]):
        return "Healthcare"
    if any(k in sec for k in ["oil", "gas", "energy"]):
        return "Energy"
    if any(k in sec for k in ["industr", "machin"]):
        return "Industrials"
    if any(k in sec for k in ["aero", "defen"]):
        return "Aerospace"
    if any(k in sec for k in ["retail", "ecom", "home_improvement"]):
        return "Retail"
    if any(k in sec for k in ["staple", "bever", "restaur", "entertain"]):
        return "Consumer Staples"
    if any(k in sec for k in ["tele"]):
        return "Telecom"
    if any(k in sec for k in ["util"]):
        return "Utilities"
    return "Other"


# ==============================================================================
# SHARED BASE CSS & ORGANIC RESPONSIVE DESIGN SYSTEM
# ==============================================================================
SHARED_CSS = """
    /* Neutral greys with one blue for links and focus. White by default, black when asked.
       Green and red only ever mean up and down. */
    :root {
      color-scheme: light;
      --bg-base: #ffffff;
      --bg-surface: #ffffff;
      --bg-surface-elevated: #f5f5f7;
      --bg-surface-glass: var(--bg-surface);
      --bg-surface-highlight: #e8e8ed;
      --bg-hover: #f5f5f7;
      --border-subtle: #e8e8ed;
      --border-card: #d2d2d7;
      --text-primary: #1d1d1f;
      --text-secondary: #424245;
      --text-muted: #6e6e73;
      --accent: #0066cc;
      --accent-soft: #e8f1fb;
      --on-accent: #ffffff;
      --pos: #1a7f37;
      --pos-soft: #e3f3e7;
      --neg: #d70015;
      --neg-soft: #fbe6e7;
      --warn: #8a5a00;
      --warn-soft: #f7efdc;
      --scrim: rgba(18, 20, 26, 0.45);
      /* Chart series, validated for colour-blind separation on this surface. No greens or reds. */
      --series-1: #1f6fb2;
      --series-2: #be4a86;
      --series-3: #8f7312;
      --series-4: #00899f;
      --series-5: #bc5a1e;
      --series-6: #7a4fbf;
      --series-other: #aeaeb2;
      /* The watchlist map: three strengths each way, with a grey middle. Ink is chosen per step. */
      --heat-u1: #d9f2e0; --heat-u1-ink: #0d3b1c;
      --heat-u2: #8fd6a4; --heat-u2-ink: #0d3b1c;
      --heat-u3: #1a7f37; --heat-u3-ink: #ffffff;
      --heat-n: #e8e8ed; --heat-n-ink: #1d1d1f;
      --heat-d1: #fce0de; --heat-d1-ink: #5c0f0a;
      --heat-d2: #f4a19b; --heat-d2-ink: #4a0b07;
      --heat-d3: #c81e1e; --heat-d3-ink: #ffffff;
      --shadow-dropdown: 0 12px 32px rgba(18, 20, 26, 0.14);
      --shadow-modal: 0 12px 32px rgba(18, 20, 26, 0.2);

      /* Older names kept so existing components inherit the new palette. */
      --border-glass: var(--border-card);
      --border-accent: var(--accent);
      --accent-blue: var(--accent);
      --accent-blue-soft: var(--accent-soft);
      --accent-indigo: var(--accent);
      --accent-purple: var(--accent);
      --accent-cyan: var(--accent);
      --accent-emerald: var(--pos);
      --accent-rose: var(--neg);
      --accent-amber: var(--warn);
      --accent-orange-dark: var(--warn);
      --accent-orange-main: var(--warn);

      /* The device's own font: San Francisco on Apple, Segoe UI on Windows, Roboto on Android. */
      --font-display: var(--font-sans);
      --font-sans: -apple-system, BlinkMacSystemFont, 'SF Pro Text', 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
      --font-serif: var(--font-sans);
      --font-mono: var(--font-sans);

      --radius-xs: 4px;
      --radius-sm: 6px;
      --radius-md: 8px;
      --radius-lg: 10px;
      --radius-xl: 12px;
      --radius-2xl: 14px;
      --radius-full: 999px;

      --shadow-sm: none;
      --shadow-card: none;
      --shadow-hover: none;
      --shadow-float: none;

      --transition-fast: 0.12s ease-out;
      --transition-normal: 0.18s ease-out;
    }

    :root[data-theme="dark"] {
      color-scheme: dark;
      --bg-base: #000000;
      --bg-surface: #000000;
      --bg-surface-elevated: #1c1c1e;
      --bg-surface-highlight: #2c2c2e;
      --bg-hover: #1c1c1e;
      --border-subtle: #2c2c2e;
      --border-card: #3a3a3c;
      --text-primary: #f5f5f7;
      --text-secondary: #c7c7cc;
      --text-muted: #98989d;
      --accent: #2997ff;
      --accent-soft: #0f2740;
      --on-accent: #000000;
      --pos: #30d158;
      --pos-soft: #0d2a16;
      --neg: #ff453a;
      --neg-soft: #331210;
      --warn: #ffd60a;
      --warn-soft: #2e2806;
      --scrim: rgba(0, 0, 0, 0.6);
      --series-1: #3f92d0;
      --series-2: #d05f94;
      --series-3: #b28b28;
      --series-4: #16a2ae;
      --series-5: #d9642b;
      --series-6: #9b78d0;
      --series-other: #636366;
      --heat-u1: #10331c; --heat-u1-ink: #d9f2e0;
      --heat-u2: #17572b; --heat-u2-ink: #ffffff;
      --heat-u3: #1e7f38; --heat-u3-ink: #ffffff;
      --heat-n: #2c2c2e; --heat-n-ink: #f5f5f7;
      --heat-d1: #3a1614; --heat-d1-ink: #fce0de;
      --heat-d2: #7a1f19; --heat-d2-ink: #ffffff;
      --heat-d3: #c9302a; --heat-d3-ink: #ffffff;
      --shadow-dropdown: 0 12px 32px rgba(0, 0, 0, 0.55);
      --shadow-modal: 0 12px 32px rgba(0, 0, 0, 0.65);
    }

    button, input, select, textarea {
      font: inherit;
    }

    h1, h2, h3 {
      font-family: var(--font-sans);
      font-weight: 600;
      letter-spacing: -0.015em;
    }

    * {
      box-sizing: border-box;
      margin: 0;
      padding: 0;
    }

    /* Hidden means hidden, even for elements whose own rule sets a display. */
    [hidden] { display: none !important; }

    html {
      scroll-behavior: smooth;
      -webkit-text-size-adjust: 100%;
    }

    body {
      background-color: var(--bg-base);
      background-attachment: fixed;
      color: var(--text-primary);
      font-family: var(--font-sans);
      font-feature-settings: 'tnum' 1;
      min-height: 100vh;
      line-height: 1.55;
      overflow-x: hidden;
      width: 100%;
    }

    /* Core Shared Layout: Sticky Sidebar on Desktop, Zero Leftover Margin on Main */
    .app-layout {
      display: flex;
      min-height: 100vh;
      width: 100%;
      position: relative;
    }

    .app-sidebar {
      width: 216px;
      min-width: 216px;
      max-width: 216px;
      flex-shrink: 0;
      background: var(--bg-base);
      border-right: 1px solid var(--border-subtle);
      display: flex;
      flex-direction: column;
      position: sticky;
      top: 0;
      height: 100vh;
      overflow-y: auto;
      padding: 2rem 1.5rem 1.5rem;
      z-index: 100;
      transition: transform var(--transition-normal);
    }

    .app-main {
      flex: 1 1 0%;
      min-width: 0;
      width: 100%;
      max-width: 1180px;
      padding: 3rem 4rem 6rem;
      margin: 0;
      box-sizing: border-box;
    }

    :focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }

    /* Mobile Sticky Header & Bottom Navigation Bar */
    .mobile-top-header {
      display: none;
      position: sticky;
      top: 0;
      left: 0;
      right: 0;
      z-index: 950;
      background: var(--bg-base);
      border-bottom: 1px solid var(--border-subtle);
      padding: 0.5rem 0.5rem 0.5rem 1rem;
      align-items: center;
      justify-content: space-between;
    }

    .mobile-header-right {
      display: flex;
      align-items: center;
      gap: 0.5rem;
    }

    .mobile-action-btn, .mobile-hamburger-btn {
      width: 44px;
      height: 44px;
      min-width: 44px;
      background: transparent;
      border: none;
      color: var(--text-primary);
      display: inline-flex;
      align-items: center;
      justify-content: center;
      cursor: pointer;
      padding: 0;
      touch-action: manipulation;
    }

    .mobile-action-btn:hover, .mobile-hamburger-btn:hover {
      color: var(--accent);
    }

    .mobile-drawer-backdrop {
      display: none;
      position: fixed;
      top: 0;
      left: 0;
      right: 0;
      bottom: 0;
      background: var(--scrim);
      z-index: 1050;
      opacity: 0;
      transition: opacity var(--transition-normal);
    }

    .mobile-drawer-backdrop.active {
      display: block;
      opacity: 1;
    }

    /* Native Phone Bottom Navigation Dock (5 Tabs) */
    .mobile-bottom-nav {
      display: none;
      position: fixed;
      bottom: 0;
      left: 0;
      right: 0;
      z-index: 1000;
      background: var(--bg-base);
      border-top: 1px solid var(--border-card);
      padding: 0 0.25rem env(safe-area-inset-bottom);
      justify-content: space-around;
      align-items: stretch;
    }

    .mobile-tab-link {
      display: flex;
      align-items: center;
      justify-content: center;
      color: var(--text-muted);
      text-decoration: none;
      font-size: 0.8rem;
      font-weight: 500;
      flex: 1;
      text-align: center;
      min-height: 48px;
      touch-action: manipulation;
      border-top: 2px solid transparent;
      margin-top: -1px;
    }

    .mobile-tab-link.active {
      color: var(--text-primary);
      border-top-color: var(--text-primary);
    }

    .sidebar-close-btn {
      display: none;
      background: transparent;
      border: none;
      font-size: 1.4rem;
      color: var(--text-muted);
      cursor: pointer;
      padding: 0.25rem 0.5rem;
      line-height: 1;
    }
    /* Responsive Viewports */
    @media (max-width: 1024px) {
      .app-layout {
        display: block !important;
        width: 100% !important;
      }

      .mobile-top-header {
        display: flex !important;
      }

      .mobile-bottom-nav {
        display: flex !important;
      }

      .sidebar-close-btn {
        display: block !important;
      }

      .app-sidebar {
        position: fixed !important;
        top: 0 !important;
        bottom: 0 !important;
        left: 0 !important;
        height: 100vh !important;
        width: 280px !important;
        max-width: 280px !important;
        z-index: 1100 !important;
        transform: translateX(-100%) !important;
      }

      .app-sidebar.mobile-open {
        transform: translateX(0) !important;
        background: var(--bg-surface) !important;
        box-shadow: var(--shadow-modal) !important;
      }

      .app-main {
        margin: 0 !important;
        width: 100% !important;
        max-width: 100% !important;
        padding: 1.75rem 1rem calc(5.5rem + env(safe-area-inset-bottom)) 1rem !important;
        box-sizing: border-box !important;
      }

    }

    /* Dedicated Phone Viewports (<= 640px and <= 480px / 375px - 414px) */
    @media (max-width: 640px) {
      .app-main {
        padding: 0.85rem 0.85rem calc(5.5rem + env(safe-area-inset-bottom)) 0.85rem !important;
      }

    }

    /* Sidebar Brand (Logo and Title Only - No Tagline) */
    .sidebar-brand {
      display: block;
      text-decoration: none;
      color: inherit;
    }

    .brand-title {
      font-family: var(--font-display);
      font-size: 1.5rem;
      font-weight: 700;
      letter-spacing: -0.01em;
      color: var(--text-primary);
      line-height: 1;
    }

    .sidebar-nav {
      display: flex;
      flex-direction: column;
      gap: 0.1rem;
      flex: 1;
    }

    .nav-link {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      padding: 0.42rem 0;
      color: var(--text-secondary);
      text-decoration: none;
      font-size: 0.92rem;
      font-weight: 400;
    }

    .nav-link:hover {
      color: var(--text-primary);
    }

    .nav-link.active {
      color: var(--text-primary);
      font-weight: 600;
    }

    .sidebar-footer {
      margin-top: auto;
      padding-top: 1.5rem;
      font-size: 0.74rem;
      line-height: 1.55;
      color: var(--text-muted);
    }

    .sidebar-status-alert { color: var(--neg); font-weight: 600; }

    .theme-toggle {
      background: none;
      border: none;
      padding: 0;
      margin-top: 0.5rem;
      min-height: 24px;
      font: inherit;
      color: var(--text-muted);
      cursor: pointer;
      text-decoration: underline;
      text-decoration-color: var(--border-card);
      text-underline-offset: 3px;
    }

    .theme-toggle:hover { color: var(--text-primary); }

    .sidebar-about { display: block; width: fit-content; margin-top: 0.35rem; min-height: 24px; line-height: 24px; color: var(--text-muted);
                     text-decoration: underline; text-decoration-color: var(--border-card); text-underline-offset: 3px; }
    .sidebar-about:hover, .sidebar-about.active { color: var(--text-primary); }

    .catalyst-ticker, .ticker-badge {
      white-space: nowrap !important;
      word-break: keep-all !important;
      overflow-wrap: normal !important;
      display: inline-block;
    }

    /* Global Search & Command Bar (⌘K) with Bulletproof Overflow Containment */
    .search-wrapper {
      position: relative;
      width: 100%;
      margin: 0 0 3rem;
      z-index: 50;
    }

    .search-wrapper:has(.search-dropdown.active) { z-index: 300; }

    .search-box {
      display: flex;
      align-items: center;
      gap: 0.85rem;
      height: 66px;
      padding: 0 1.35rem;
      background: var(--bg-surface);
      border: 2px solid var(--border-card);
      border-radius: 18px;
      cursor: text;
    }

    .search-box:hover { border-color: var(--text-muted); }
    .search-box:focus-within { border-color: var(--accent); }

    .search-icon-wrap { display: flex; color: var(--text-muted); flex-shrink: 0; }
    .search-box:focus-within .search-icon-wrap { color: var(--accent); }

    .search-input {
      flex: 1;
      min-width: 0;
      border: none;
      outline: none;
      background: transparent;
      font-size: 1.15rem;
      font-weight: 500;
      color: var(--text-primary);
    }

    .search-input::placeholder { color: var(--text-muted); font-weight: 400; }

    .search-shortcut {
      font-size: 0.74rem;
      font-weight: 600;
      color: var(--text-muted);
      border: 1px solid var(--border-card);
      border-radius: 6px;
      padding: 0.15rem 0.4rem;
      flex-shrink: 0;
    }

    .search-dropdown {
      position: absolute;
      top: calc(100% + 6px);
      left: 0;
      right: 0;
      background: var(--bg-surface);
      border: 1px solid var(--border-card);
      box-shadow: var(--shadow-dropdown);
      padding: 0.5rem 1rem 1rem;
      z-index: 100;
      display: none;
      max-height: 440px;
      overflow-x: hidden;
      overflow-y: auto;
    }

    .search-dropdown.active { display: block; }

    .dropdown-section-title {
      font-size: 0.74rem;
      color: var(--text-muted);
      margin: 0.85rem 0 0.15rem;
    }

    .dropdown-tabs-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      column-gap: 2rem;
    }

    .dropdown-tab-card {
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      gap: 0.75rem;
      padding: 0.65rem 0;
      border-bottom: 1px solid var(--border-subtle);
      color: inherit;
      text-decoration: none;
    }

    .dropdown-tab-card:hover .dropdown-tab-title { color: var(--accent); }
    .dropdown-tab-title { font-size: 0.92rem; }
    .dropdown-tab-sub { font-size: 0.76rem; color: var(--text-muted); white-space: nowrap; }

    .search-result-item {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 1rem;
      padding: 0.6rem 0;
      border-bottom: 1px solid var(--border-subtle);
      color: inherit;
      text-decoration: none;
    }

    .search-result-item:hover .search-result-title { color: var(--accent); }
    .search-result-left { display: flex; align-items: baseline; gap: 0.75rem; min-width: 0; flex: 1; }
    .search-result-icon { display: none; }
    .search-result-info { min-width: 0; }
    .search-result-title { font-size: 0.92rem; overflow-wrap: anywhere; }
    .search-result-sub { font-size: 0.76rem; color: var(--text-muted); overflow-wrap: anywhere; }
    .search-result-item .action-link { color: var(--text-muted); white-space: nowrap; }

    .search-no-results { padding: 1.25rem 0 0.5rem; }
    .no-results-icon { display: none; }
    .no-results-title { font-size: 0.95rem; margin-bottom: 0.3rem; }
    .no-results-sub { font-size: 0.82rem; color: var(--text-muted); }

    .quick-lookup-card { padding: 0.75rem 0; border-bottom: 1px solid var(--border-card); }
    .quick-lookup-header { display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: 0.5rem; margin-bottom: 0.4rem; }
    .quick-lookup-title-group { display: flex; align-items: baseline; flex-wrap: wrap; gap: 0.5rem; min-width: 0; }
    .quick-lookup-badge, .quick-lookup-meta, .quick-lookup-range { font-size: 0.76rem; color: var(--text-muted); }
    .quick-lookup-price-strip { display: flex; align-items: baseline; flex-wrap: wrap; gap: 0.75rem; margin: 0.35rem 0; }
    .quick-lookup-price-val { font-family: var(--font-mono); font-size: 1.1rem; }
    .quick-lookup-change { font-family: var(--font-mono); font-size: 0.85rem; }
    .quick-lookup-change.pos { color: var(--pos); }
    .quick-lookup-change.neg { color: var(--neg); }
    .quick-lookup-change.neu { color: var(--text-muted); }
    .quick-lookup-headlines-title { font-size: 0.76rem; color: var(--text-muted); margin-top: 0.6rem; }
    .quick-lookup-news-item { display: block; padding: 0.45rem 0; border-bottom: 1px solid var(--border-subtle); color: inherit; text-decoration: none; }
    .quick-lookup-news-item:hover .quick-lookup-news-headline { color: var(--accent); }
    .quick-lookup-news-headline { font-size: 0.9rem; overflow-wrap: anywhere; }
    .quick-lookup-news-meta { display: flex; gap: 0.4rem; font-size: 0.74rem; color: var(--text-muted); }
    .quick-lookup-action-bar { display: flex; justify-content: space-between; flex-wrap: wrap; gap: 0.5rem; font-size: 0.76rem; padding-top: 0.6rem; }

    .table-container { width: 100%; overflow-x: auto; }

    /* Shared page header */
    .page-header { margin-bottom: 2.25rem; max-width: 46rem; }
    .page-title { font-size: clamp(2.3rem, 5vw, 3.4rem); font-weight: 700; line-height: 1.04; letter-spacing: -0.035em; margin-bottom: 0.6rem; }
    .app-main { animation: page-in 0.32s cubic-bezier(0.2, 0.7, 0.2, 1) both; }
    @keyframes page-in { from { opacity: 0; transform: translateY(8px); } to { opacity: 1; transform: none; } }
    @media (prefers-reduced-motion: reduce) { .app-main { animation: none; } }
    .page-standfirst { font-family: var(--font-serif); font-size: 1.15rem; line-height: 1.45; color: var(--text-secondary); }

    /* Feed */
    .feed-toolbar { margin-bottom: 0.25rem; }
    .feed-search { width: 100%; border: none; border-bottom: 1px solid var(--text-primary); background: transparent; color: var(--text-primary); font-size: 1rem; padding: 0.7rem 0; outline: none; }
    .feed-search::placeholder { color: var(--text-muted); }
    .feed-toolbar-row { display: flex; flex-wrap: wrap; align-items: center; gap: 0.25rem 1.25rem; padding-top: 0.5rem; }
    .feed-sort { display: flex; gap: 1rem; }
    .feed-sort-btn, .feed-clear, .feed-group-toggle { background: none; border: none; padding: 0; min-height: 36px; font-size: 0.84rem; color: var(--text-muted); cursor: pointer; }
    .feed-sort-btn:hover, .feed-clear:hover, .feed-group-toggle:hover { color: var(--text-primary); }
    .feed-sort-btn.active { color: var(--text-primary); font-weight: 600; }
    .feed-count { font-size: 0.84rem; color: var(--text-muted); }
    .feed-clear, .feed-group-toggle { color: var(--accent); }

    .controls-panel { background: none; border: none; padding: 0; margin: 0 0 1.75rem; box-shadow: none; }
    details > summary { list-style: none; }
    details > summary::-webkit-details-marker { display: none; }
    .feed-filters-toggle::after, .feed-details summary .feed-meta::after { content: ' +'; color: var(--text-muted); }
    details[open] > .feed-filters-toggle::after, .feed-details[open] summary .feed-meta::after { content: ' \\2212'; }
    .feed-filters-toggle { display: inline-flex; white-space: pre; align-items: center; min-height: 36px; font-size: 0.84rem; color: var(--text-secondary); cursor: pointer; }
    .feed-filters-toggle:hover { color: var(--text-primary); }
    .controls-panel[open] { padding-bottom: 0.75rem; border-bottom: 1px solid var(--border-subtle); }

    .filter-row { display: grid; grid-template-columns: 6rem minmax(0, 1fr); gap: 0.75rem; align-items: baseline; padding: 0.4rem 0; margin: 0; }
    .filter-label { font-size: 0.8rem; color: var(--text-muted); text-transform: none; letter-spacing: 0; font-weight: 400; margin: 0; }
    .filter-options, .feed-sector-bar { display: flex; flex-wrap: wrap; gap: 0 1rem; overflow: visible; padding: 0; margin: 0; }
    .filter-btn { background: none; border: none; padding: 0; min-height: 32px; font-size: 0.84rem; font-weight: 400; color: var(--text-secondary); cursor: pointer; border-radius: 0; display: inline-flex; align-items: baseline; gap: 0.3rem; }
    .filter-btn:hover { color: var(--text-primary); background: none; }
    .filter-btn.active { color: var(--text-primary); font-weight: 600; background: none; text-decoration: underline; text-underline-offset: 4px; text-decoration-thickness: 1px; }
    /* A row of choices that is always on show: the kind of story on the feed, the sector on Companies. */
    .kind-bar { display: flex; flex-wrap: wrap; gap: 0 1.25rem; padding: 0.45rem 0 0; }
    .kind-bar .filter-btn { flex: none; min-height: 36px; font-size: 0.9rem; }
    .kind-bar .pill-count { display: inline-block; }
    .kind-bar .filter-btn[hidden] { display: none; }
    .company-tools { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 1.25rem; padding-top: 0.25rem; }
    .company-tools .econ-note { padding: 0; margin: 0; }
    .sort-label { font-size: 0.84rem; color: var(--text-muted); }
    .pill-count { font-family: var(--font-mono); font-size: 0.7rem; color: var(--text-muted); background: none; padding: 0; font-weight: 400; }

    .feed-ticker-picker-wrap { position: relative; display: inline-block; max-width: 100%; }
    .feed-ticker-picker-btn { background: none; border: none; padding: 0; min-height: 32px; font-size: 0.84rem; color: var(--text-primary); cursor: pointer; }
    .feed-ticker-dropdown-menu { display: none; position: absolute; top: 100%; left: 0; width: 22rem; max-width: calc(100vw - 8.5rem); background: var(--bg-surface); border: 1px solid var(--border-card); box-shadow: var(--shadow-dropdown); z-index: 200; }
    .feed-ticker-dropdown-menu.active { display: block; }
    .feed-ticker-dropdown-search input { width: 100%; border: none; border-bottom: 1px solid var(--border-card); background: transparent; color: var(--text-primary); padding: 0.6rem 0.75rem; font-size: 0.86rem; outline: none; }
    .feed-ticker-dropdown-list { max-height: 300px; overflow-y: auto; }
    .feed-ticker-item { display: flex; justify-content: space-between; align-items: baseline; gap: 0.75rem; padding: 0.45rem 0.75rem; font-size: 0.84rem; cursor: pointer; }
    .feed-ticker-item:hover, .feed-ticker-item.active { background: var(--bg-hover); }
    .feed-dropdown-sec-header { padding: 0.6rem 0.75rem 0.15rem; font-size: 0.74rem; color: var(--text-muted); }

    .feed-group { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0.25rem 0.75rem; padding: 2.25rem 0 0.5rem; border-bottom: 1px solid var(--text-primary); }
    .feed-group:first-child { padding-top: 0.5rem; }
    .feed-group-title { font-size: 1.3rem; }
    .feed-group-note { font-size: 0.8rem; color: var(--text-muted); }
    .feed-group-toggle { margin-left: auto; }

    .news-row { display: grid; grid-template-columns: 2.5rem 3.75rem minmax(0, 1fr) 3.5rem; gap: 0.75rem; align-items: baseline; padding: 0.8rem 0; border-bottom: 1px solid var(--border-subtle); }
    .feed-score { font-family: var(--font-mono); font-size: 0.8rem; color: var(--text-muted); cursor: help; }
    .news-row.is-high .feed-score { color: var(--text-primary); }
    .feed-headline { font-family: var(--font-serif); font-size: 1.08rem; font-weight: 400; line-height: 1.3; letter-spacing: 0; overflow-wrap: anywhere; }
    .news-row.is-high .feed-headline { font-weight: 500; }
    .feed-headline a { color: inherit; text-decoration: none; }
    .feed-headline a:hover { color: var(--accent); }
    .feed-takeaway { font-size: 0.9rem; line-height: 1.5; color: var(--text-secondary); margin-top: 0.25rem; max-width: 40rem; overflow-wrap: anywhere; }
    .feed-details summary { cursor: pointer; margin-top: 0.15rem; min-height: 24px; }
    .feed-details summary:hover .feed-meta { color: var(--text-primary); }
    .feed-meta { font-size: 0.76rem; color: var(--text-muted); overflow-wrap: anywhere; }
    .feed-details-body { padding: 0.35rem 0 0.5rem; font-size: 0.86rem; line-height: 1.5; color: var(--text-secondary); max-width: 40rem; overflow-wrap: anywhere; }
    .feed-details-body > .feed-takeaway { margin-top: 0; margin-bottom: 0.35rem; }
    .feed-detail-label { font-size: 0.76rem; color: var(--text-muted); margin-top: 0.6rem; }
    .feed-refs { list-style: none; }
    .feed-refs li { padding: 0.1rem 0; }
    .feed-breakdown { font-size: 0.82rem; color: var(--text-secondary); }
    .date-cell { font-family: var(--font-mono); font-size: 0.74rem; color: var(--text-muted); text-align: right; white-space: nowrap; }

    @media (max-width: 620px) {
      .news-row { grid-template-columns: 2.25rem minmax(0, 1fr) auto; gap: 0.15rem 0.5rem; }
      .news-row .feed-body { grid-column: 1 / -1; grid-row: 2; }
      .filter-row { grid-template-columns: minmax(0, 1fr); gap: 0.1rem; padding: 0.55rem 0; }
      .filter-options, .feed-sector-bar { gap: 0 1.1rem; }
      .filter-btn, .feed-ticker-picker-btn { min-height: 40px; }
      /* On a phone the row scrolls sideways inside itself, so it stays one line. */
      .kind-bar { flex-wrap: nowrap; overflow-x: auto; white-space: nowrap; scrollbar-width: none; }
      .kind-bar::-webkit-scrollbar { display: none; }
      .kind-bar .filter-btn { min-height: 44px; }
      .feed-ticker-dropdown-menu { max-width: calc(100vw - 2rem); }
      .feed-details summary { min-height: 32px; }
    }


    /* Economy */
    .econ-ledger { border-top: 1px solid var(--text-primary); margin-bottom: 3.5rem; }
    .economic-card { display: grid; grid-template-columns: minmax(0, 1fr) 11rem 9rem; gap: 0.25rem 2rem; align-items: center; padding: 1.1rem 0; border-bottom: 1px solid var(--border-subtle); }
    .economic-series-name { font-size: 1.2rem; line-height: 1.25; }
    .econ-sub { font-size: 0.76rem; color: var(--text-muted); margin-top: 0.15rem; overflow-wrap: anywhere; }
    .sparkline-wrapper { position: relative; cursor: crosshair; }
    .sparkline-svg { display: block; width: 100%; height: auto; overflow: visible; }
    .sparkline-labels { display: flex; justify-content: space-between; gap: 0.5rem; white-space: nowrap; margin-top: 0.25rem; font-family: var(--font-mono); font-size: 0.66rem; color: var(--text-muted); }
    .sparkline-tooltip { display: none; position: absolute; transform: translate(-50%, -130%); padding: 0.15rem 0.4rem; background: var(--text-primary); color: var(--bg-base); font-family: var(--font-mono); font-size: 0.68rem; white-space: nowrap; pointer-events: none; z-index: 5; }
    .econ-figure { text-align: right; }
    .economic-val { font-family: var(--font-mono); font-size: 1.3rem; font-weight: 500; letter-spacing: -0.02em; white-space: nowrap; }
    .econ-change { font-family: var(--font-mono); font-size: 0.74rem; color: var(--text-secondary); margin-top: 0.15rem; }
    .econ-details { grid-column: 1 / -1; }
    .econ-holdings { display: flex; flex-wrap: wrap; gap: 0.1rem 0.8rem; }

    .econ-select { max-width: 100%; min-height: 32px; background: transparent; color: var(--text-primary); border: none; border-bottom: 1px solid var(--border-card); font-size: 0.84rem; padding: 0.2rem 0; }
    .econ-section { margin-bottom: 3.5rem; }
    .econ-note { font-size: 0.82rem; color: var(--text-muted); padding: 0.6rem 0 0.25rem; }
    .econ-source { font-size: 0.78rem; color: var(--text-muted); margin-top: 0.6rem; }

    table.econ-matrix { width: 100%; min-width: 0; border-collapse: collapse; font-size: 0.84rem; }
    .econ-matrix th, .econ-matrix td { padding: 0.42rem 0.5rem 0.42rem 0; border-bottom: 1px solid var(--border-subtle); text-align: left; font-size: inherit; font-weight: 400; text-transform: none; letter-spacing: 0; color: inherit; vertical-align: baseline; white-space: normal; background: none; }
    .econ-matrix thead th { font-size: 0.76rem; color: var(--text-muted); border-bottom: 1px solid var(--border-card); }
    .econ-matrix .mx-col { width: 3.25rem; padding-right: 0; text-align: center; }
    .econ-matrix .matrix-sector th { padding-top: 1.1rem; font-size: 0.76rem; color: var(--text-muted); border-bottom: 1px solid var(--border-card); }
    .mx-name { color: var(--text-secondary); margin-left: 0.5rem; }
    .econ-matrix .mx-factors { font-size: 0.78rem; color: var(--text-muted); padding-left: 1rem; }
    .mx-dot { display: inline-block; width: 8px; height: 8px; background: var(--text-primary); vertical-align: baseline; }

    .econ-schedule { list-style: none; }
    .econ-release { display: grid; grid-template-columns: 6rem minmax(0, 1fr); gap: 0.75rem; align-items: baseline; padding: 0.8rem 0; border-bottom: 1px solid var(--border-subtle); }
    .econ-release .cal-when { display: flex; flex-direction: column; gap: 0; }
    .econ-release .cal-date { font-family: var(--font-mono); font-size: 0.82rem; }
    .econ-release .cal-relative { font-size: 0.74rem; color: var(--text-muted); }
    .econ-release .cal-headline { font-size: 1.08rem; font-weight: 400; line-height: 1.3; letter-spacing: 0; overflow-wrap: anywhere; }
    .econ-release .cal-details { font-size: 0.82rem; line-height: 1.45; color: var(--text-muted); margin-top: 0.15rem; overflow-wrap: anywhere; }
    .econ-release.is-passed .cal-headline, .econ-release.is-passed .cal-date { color: var(--text-muted); }

    @media (max-width: 860px) {
      .economic-card { grid-template-columns: minmax(0, 1fr) 9.5rem 9.5rem; gap: 0.25rem 1.25rem; }
      .econ-matrix .mx-factors { display: none; }
      .econ-matrix .mx-col { width: 2.6rem; }
    }

    @media (max-width: 620px) {
      .economic-card { grid-template-columns: minmax(0, 1fr) auto; }
      .economic-card .sparkline-wrapper { grid-column: 1 / -1; grid-row: 2; margin: 0.5rem 0 0.25rem; }
      .mx-name { display: none; }
    }

    /* Companies */
    .company-directory-browser { margin-bottom: 3rem; }
    .company-directory-browser .econ-note { padding-bottom: 0; }
    .company-browser-grid { columns: 2; column-gap: 3rem; margin-top: 0.75rem; }
    .company-browser-sector { break-inside: avoid; padding-bottom: 1.25rem; }
    /* One sector on its own fills both columns, with its name across the top. */
    .company-browser-grid.is-one-sector .company-browser-sector { break-inside: auto; }
    .company-browser-grid.is-one-sector .company-browser-sector-name { column-span: all; margin-bottom: 0.25rem; }
    .company-browser-grid.is-one-sector .company-browser-card { break-inside: avoid; }
    .company-none { font-size: 0.92rem; color: var(--text-muted); padding: 1rem 0; }
    .company-browser-sector-name { font-size: 0.98rem; padding-bottom: 0.35rem; border-bottom: 1px solid var(--text-primary); }
    .company-browser-card { display: flex; justify-content: space-between; align-items: baseline; gap: 0.75rem; width: 100%; background: none; border: none; border-bottom: 1px solid var(--border-subtle); padding: 0.5rem 0; text-align: left; color: inherit; cursor: pointer; }
    .company-browser-card:hover .company-browser-card-name { color: var(--accent); }
    .company-browser-card.active .company-browser-card-name { font-weight: 600; }
    .company-browser-card-left { display: grid; grid-template-columns: 3.5rem minmax(0, 1fr); gap: 0.5rem; align-items: baseline; min-width: 0; }
    .company-browser-card-info { display: flex; flex-direction: column; min-width: 0; }
    .company-browser-card-name { font-size: 0.88rem; overflow-wrap: anywhere; }
    .company-browser-card-sec { font-size: 0.74rem; color: var(--text-muted); }
    .company-browser-card-stats { display: flex; flex-direction: column; align-items: flex-end; flex-shrink: 0; }
    .company-browser-card-alpha { font-family: var(--font-mono); font-size: 0.8rem; }
    .company-browser-card-stories { font-size: 0.72rem; color: var(--text-muted); white-space: nowrap; }

    .company-profile-container { border-top: 1px solid var(--text-primary); padding-top: 2rem; }
    .company-hero-symbol { font-family: var(--font-mono); font-size: 0.8rem; color: var(--text-muted); margin-bottom: 0.4rem; }
    .company-hero-name { font-size: clamp(1.9rem, 4vw, 2.6rem); line-height: 1.1; letter-spacing: -0.02em; margin-bottom: 0.6rem; }
    .company-notes-card { font-family: var(--font-serif); font-size: 1.1rem; line-height: 1.45; color: var(--text-secondary); max-width: 44rem; margin-bottom: 0.75rem; }
    .company-links { display: flex; flex-wrap: wrap; gap: 0.2rem 1.25rem; font-size: 0.8rem; color: var(--text-muted); }
    .company-links a { color: var(--accent); text-decoration: none; }
    .company-links a:hover { text-decoration: underline; text-underline-offset: 3px; }

    .company-kpi-ribbon { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 1.5rem; margin: 1.75rem 0 3rem; padding-top: 0.75rem; border-top: 1px solid var(--border-card); }
    .company-kpi-title { font-size: 0.76rem; color: var(--text-muted); }
    .company-kpi-val { font-family: var(--font-mono); font-size: 1.35rem; letter-spacing: -0.02em; margin: 0.1rem 0; }
    .company-kpi-sub { font-size: 0.74rem; line-height: 1.4; color: var(--text-muted); }

    .comparative-perf-card { margin-bottom: 3rem; }
    .perf-kpi-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 1.5rem; margin: 1rem 0 1.5rem; }
    .perf-kpi-box { min-width: 0; }
    .perf-kpi-label { font-size: 0.76rem; color: var(--text-muted); }
    .perf-kpi-val { font-family: var(--font-mono); font-size: 1.2rem; letter-spacing: -0.02em; }
    .perf-kpi-sub { font-size: 0.74rem; line-height: 1.4; color: var(--text-muted); overflow-wrap: anywhere; }
    .perf-chart-box { position: relative; height: 280px; width: 100%; }
    .perf-table-wrap { margin-top: 1.25rem; overflow-x: auto; }
    table.perf-table { width: 100%; min-width: 0; border-collapse: collapse; font-size: 0.84rem; }
    table.perf-table th, table.perf-table td { padding: 0.5rem 0.75rem 0.5rem 0; border-bottom: 1px solid var(--border-subtle); text-align: left; font-size: inherit; font-weight: 400; text-transform: none; letter-spacing: 0; white-space: nowrap; background: none; vertical-align: baseline; }
    table.perf-table th { font-size: 0.76rem; color: var(--text-muted); border-bottom-color: var(--border-card); }
    table.perf-table td:nth-child(n+3), table.perf-table th:nth-child(n+3) { text-align: right; padding-right: 0; padding-left: 0.75rem; }
    .perf-row-target td { font-weight: 600; }
    .perf-num { font-family: var(--font-mono); }

    .company-grid-layout { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); gap: 3.5rem; align-items: start; }
    .company-feed-tools { padding: 0.5rem 0 0.25rem; }
    .company-feed-tools .feed-search { border-bottom-color: var(--border-card); font-size: 0.9rem; padding: 0.45rem 0; }
    .company-news-item { display: grid; grid-template-columns: 2.5rem minmax(0, 1fr) 3.25rem; gap: 0.75rem; align-items: baseline; padding: 0.8rem 0; border-bottom: 1px solid var(--border-subtle); }
    .company-news-item.is-high .feed-score { color: var(--text-primary); }
    .company-news-item.is-high .feed-headline { font-weight: 500; }
    .company-side-deck { display: flex; flex-direction: column; gap: 2.5rem; }
    .company-side-sub { display: block; font-size: 0.74rem; color: var(--text-muted); }
    .company-side-note { font-size: 0.8rem; line-height: 1.5; color: var(--text-muted); padding-top: 0.6rem; overflow-wrap: anywhere; }
    .company-names { font-size: 0.86rem; line-height: 1.6; overflow-wrap: anywhere; }
    .company-outside { color: var(--text-secondary); }
    .company-sep { color: var(--text-muted); }

    @media (max-width: 860px) {
      .company-browser-grid { columns: 1; }
      .company-grid-layout { grid-template-columns: minmax(0, 1fr); gap: 2.75rem; }
      .company-kpi-ribbon, .perf-kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1.25rem; }
      .perf-chart-box { height: 240px; }
      table.perf-table { font-size: 0.78rem; }
      table.perf-table td, table.perf-table th { white-space: normal; }
      table.perf-table td:nth-child(2), table.perf-table th:nth-child(2), table.perf-table td:nth-child(3), table.perf-table th:nth-child(3) { display: none; }
    }

    /* Analytics */
    .analytics-stat-row { margin-top: 0; }
    .analytics-grid { display: grid; grid-template-columns: minmax(0, 1fr); gap: 3rem; margin-bottom: 3.5rem; }
    .analytics-donut-layout { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 3fr); gap: 2.5rem; align-items: center; }
    .analytics-card { margin: 0; min-width: 0; background: none; border: none; padding: 0; }
    .chart-canvas-container { position: relative; height: 300px; width: 100%; margin-top: 0.75rem; }
    .chart-canvas-donut { height: 300px; margin-top: 0; }
    .category-legend-list { margin-top: 0.75rem; }
    .category-stat-row { display: flex; justify-content: space-between; align-items: baseline; gap: 0.75rem; padding: 0.4rem 0; border-bottom: 1px solid var(--border-subtle); font-size: 0.84rem; }
    .cat-stat-left { display: flex; align-items: baseline; gap: 0.5rem; min-width: 0; }
    .category-legend-dot { width: 8px; height: 8px; flex-shrink: 0; }
    .cat-stat-name { overflow-wrap: anywhere; }
    .category-stat-row.is-folded { padding-left: calc(8px + 0.5rem); font-size: 0.8rem; color: var(--text-secondary); }
    .cat-stat-right { display: flex; gap: 0.75rem; flex-shrink: 0; font-family: var(--font-mono); font-size: 0.78rem; }
    .cat-stat-pct { width: 2.5rem; text-align: right; color: var(--text-muted); }
    .analytics-perf-tools { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 0.25rem 2rem; }
    .analytics-perf-picker { display: flex; align-items: baseline; gap: 0.6rem; min-width: 0; max-width: 100%; }
    .analytics-perf-picker .comparative-select { flex: 1 1 auto; min-width: 0; width: 100%; text-overflow: ellipsis; }
    .health-section { margin: 3.5rem 0 0; background: none; border: none; padding: 0; box-shadow: none; }
    .health-status { font-family: var(--font-serif); font-size: 1.1rem; line-height: 1.45; padding-top: 0.75rem; overflow-wrap: anywhere; }
    .health-status.is-alert { color: var(--neg); }
    .health-grid { grid-template-columns: repeat(5, minmax(0, 1fr)); margin-bottom: 0; }

    @media (max-width: 860px) {
      .analytics-grid { gap: 2.75rem; }
      .analytics-donut-layout { grid-template-columns: minmax(0, 1fr); gap: 0.75rem; }
      .chart-canvas-container { height: 260px; }
      .chart-canvas-donut { height: 220px; }
      .health-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    }

    /* Home: front page */
    .fp-masthead { margin-bottom: 2rem; max-width: 46rem; }
    .fp-dateline { font-size: 0.8rem; color: var(--text-muted); margin-bottom: 0.9rem; }
    .fp-title { font-size: clamp(2.3rem, 5vw, 3.5rem); line-height: 1.05; letter-spacing: -0.022em; margin-bottom: 0.9rem; }
    .fp-standfirst { font-family: var(--font-serif); font-size: 1.2rem; line-height: 1.45; color: var(--text-secondary); }

    .fp-grid { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); gap: 4rem; margin-bottom: 4rem; }
    .fp-kicker { font-size: 0.8rem; color: var(--accent); font-weight: 500; margin-bottom: 0.5rem; }
    .fp-lead-title { font-size: clamp(1.6rem, 3vw, 2.15rem); line-height: 1.15; margin-bottom: 0.7rem; }
    .fp-lead-title a { color: inherit; text-decoration: none; }
    .fp-lead-title a:hover, .fp-row-title:hover { color: var(--accent); }
    .fp-lead-summary { font-size: 1.02rem; line-height: 1.6; color: var(--text-secondary); margin-bottom: 0.8rem; max-width: 38rem; }
    .fp-meta { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0.3rem 1rem; font-size: 0.78rem; color: var(--text-muted); padding-bottom: 1.5rem; }

    .fp-list { list-style: none; border-top: 1px solid var(--text-primary); }
    .fp-row { display: grid; grid-template-columns: 3.75rem minmax(0, 1fr) auto; gap: 0.75rem; align-items: baseline; padding: 0.8rem 0; border-bottom: 1px solid var(--border-subtle); }
    .fp-row-title { font-family: var(--font-serif); font-size: 1.1rem; line-height: 1.3; color: inherit; text-decoration: none; }
    .fp-score { font-family: var(--font-mono); font-size: 0.8rem; color: var(--text-muted); cursor: help; }
    /* Replaces inline styles, which the Content-Security-Policy forbids. */
    .sidebar-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 2.25rem; }
    .action-small { font-size: 0.75rem; }
    .dropdown-section-title.is-spaced { margin-top: 0.6rem; }
    .tone-up { color: var(--pos); }
    .tone-down { color: var(--neg); }
    .tone-flat { color: var(--text-muted); }
    .tone-strong { font-weight: 700; }
    .lookup-note { font-size: 0.8rem; line-height: 1.4; color: var(--text-muted); }
    .lookup-body { padding: 0.25rem 0; }
    .lookup-gap { margin-top: 0.25rem; }
    .lookup-hint { margin-top: 0.35rem; font-size: 0.72rem; }
    .lookup-small { font-size: 0.72rem; }
    .lookup-name { margin-left: 0.4rem; font-size: 0.88rem; font-weight: 700; color: var(--text-primary); }
    .lookup-from { margin-left: 0.3rem; font-size: 0.72rem; color: var(--text-muted); }
    .lookup-badge-gap { margin-left: 0.35rem; }
    .lookup-source { font-weight: 600; color: var(--text-secondary); }
    .lookup-read { margin-left: auto; font-weight: 700; color: var(--accent); }

    /* Small list styles shared by the economy and company pages. */
    .fp-more { display: inline-block; margin-top: 0.9rem; font-size: 0.88rem; font-weight: 600; color: var(--accent); text-decoration: none; }
    .fp-more:hover { text-decoration: underline; text-underline-offset: 3px; }
    .fp-empty { color: var(--text-muted); font-size: 0.92rem; padding: 0.5rem 0; }
    /* Skip link: the first thing a keyboard reaches, shown only when it has focus. */
    .skip-link { position: absolute; left: 0.75rem; top: -3rem; z-index: 1000; padding: 0.6rem 1rem; border-radius: var(--radius-md); background: var(--text-primary); color: var(--bg-base); font-weight: 600; text-decoration: none; }
    .skip-link:focus { top: 0.75rem; }
    #main:focus { outline: none; }
    .fp-heading { font-size: 1.15rem; padding-bottom: 0.5rem; border-bottom: 1px solid var(--border-card); }
    .fp-side-list { list-style: none; }
    .fp-event, .fp-indicator { padding: 0.6rem 0; border-bottom: 1px solid var(--border-subtle); font-size: 0.86rem; }
    .fp-event { display: grid; grid-template-columns: 3.5rem minmax(0, 1fr); gap: 0.5rem; align-items: baseline; }
    .fp-event-date { font-size: 0.76rem; color: var(--text-muted); }
    .fp-indicator { display: flex; justify-content: space-between; align-items: baseline; gap: 1rem; color: var(--text-secondary); }
    .fp-indicator-value { font-size: 0.82rem; color: var(--text-primary); white-space: nowrap; }

    /* Home: search bar orbited by the watchlist, beside the same sidebar as every other page. */
    .page-home .app-main { max-width: none; padding: 0 !important; }

    @media (max-width: 1024px) {
      .page-home .mobile-top-header { background: transparent; border: 0; position: absolute; width: 100%; }
    }

    .orbit-hero {
      position: relative;
      display: flex;
      flex-direction: column;
      align-items: center;
      min-height: 100vh;
      min-height: 100svh;
      overflow-x: clip;
    }

    .orbit-dust {
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      pointer-events: none;
      z-index: 0;
    }

    .hero-copy {
      position: relative;
      z-index: 60;
      text-align: center;
      padding: clamp(4.25rem, 10vh, 6.5rem) 1rem 0;
      pointer-events: none;
    }

    .hero-headline {
      font-family: var(--font-display);
      font-weight: 700;
      font-size: clamp(1.25rem, 2.5vw, 2.1rem);
      line-height: 1.15;
      letter-spacing: 0;
      margin-top: 0.55rem;
    }

    .hero-orbit-stage {
      position: relative;
      flex: 1;
      width: 100%;
      min-height: 480px;
      cursor: grab;
      touch-action: pan-y;
    }

    .hero-orbit-stage.is-dragging { cursor: grabbing; }

    .hero-orbit-stage .search-wrapper {
      position: absolute;
      top: 36%;
      left: 50%;
      width: min(620px, calc(100% - 2rem));
      margin: 0;
      transform: translate(-50%, calc(-50% - var(--bar-lift, 0px)));
      transition: transform 0.28s ease-out;
      cursor: auto;
    }

    .hero-orbit-stage .search-dropdown { max-height: min(40vh, 340px); }

    .orbit-ring {
      list-style: none;
      position: absolute;
      inset: 0;
      pointer-events: none;
    }

    .orbit-slot {
      position: absolute;
      top: 0;
      left: 0;
      pointer-events: auto;
      will-change: transform, opacity;
    }

    .orbit-slot[hidden] { display: none; }

    .orbit-chip {
      display: block;
      width: 156px;
      padding: 0.6rem 0.8rem 0.65rem;
      color: var(--text-primary);
      text-decoration: none;
      background: var(--bg-surface-elevated);
      border: 1px solid var(--border-card);
      border-radius: 14px;
      user-select: none;
      -webkit-user-drag: none;
    }

    .orbit-chip:hover { border-color: var(--accent); }
    .orbit-chip:focus-visible { outline-offset: 3px; border-color: var(--accent); }

    .orbit-ticker { display: block; font-size: 1.45rem; font-weight: 700; line-height: 1.1; letter-spacing: -0.01em; }
    .orbit-name { display: block; font-size: 0.74rem; color: var(--text-secondary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .orbit-fact { display: flex; align-items: center; gap: 0.35rem; margin-top: 0.3rem; font-size: 0.74rem; color: var(--text-muted); white-space: nowrap; }
    .orbit-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--text-muted); flex-shrink: 0; }
    .orbit-dot.is-high { background: var(--accent); }

    .orbit-browse {
      position: absolute;
      left: 50%;
      bottom: 1.1rem;
      transform: translateX(-50%);
      z-index: 70;
      color: var(--accent);
      font-weight: 600;
      font-size: 0.95rem;
      white-space: nowrap;
      text-underline-offset: 3px;
      padding: 0.4rem 0.6rem;
    }

    /* The default until the script proves motion is welcome: a plain grid of the same links. */
    .orbit-static.hero-orbit-stage { flex: none; min-height: 0; cursor: auto; touch-action: auto; padding: 1.75rem 1rem 0; }
    .orbit-static .search-wrapper { position: relative; top: auto; left: auto; transform: none; width: 100%; max-width: 620px; margin: 0 auto 1.75rem; }
    .orbit-static .orbit-ring {
      position: static;
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
      gap: 0.75rem;
      max-width: 1000px;
      margin: 0 auto;
      pointer-events: auto;
    }
    .orbit-static .orbit-slot { position: static; will-change: auto; }
    .orbit-static .orbit-slot.is-dim { opacity: 0.3; }
    .orbit-static .orbit-chip { width: auto; }
    .orbit-hero:has(.orbit-static) { min-height: 0; }
    .orbit-hero:has(.orbit-static) .orbit-browse { position: static; transform: none; display: block; text-align: center; margin: 1.25rem 0 0; }
    .orbit-hero:has(.orbit-static) .orbit-dust { display: none; }

    @media (max-width: 640px) {
      .hero-copy { padding-top: 3.75rem; }
      .search-box { height: 58px; padding: 0 1rem; }
      .search-shortcut { display: none; }
      .dropdown-tabs-grid { grid-template-columns: minmax(0, 1fr); }
      .orbit-chip { width: 110px; padding: 0.4rem 0.55rem 0.45rem; border-radius: 12px; }
      .orbit-ticker { font-size: 1.1rem; }
      .orbit-name, .orbit-fact { font-size: 0.66rem; }
      .orbit-browse { bottom: calc(3.6rem + env(safe-area-inset-bottom)); }
    }

    .home-below {
      max-width: 1180px;
      margin: 0 auto;
      padding: 3rem 2rem 4rem;
    }

    .home-doors {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 1rem;
      margin-bottom: 3.5rem;
    }

    .door {
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 1.5rem;
      min-height: 164px;
      padding: 1.35rem 1.4rem;
      background: var(--bg-surface);
      border: 1px solid var(--border-card);
      border-radius: 16px;
      color: inherit;
      text-decoration: none;
    }

    .door:hover { border-color: var(--accent); }
    .door:hover .door-title { color: var(--accent); }
    .door-title { font-size: 1.55rem; font-weight: 700; letter-spacing: -0.015em; line-height: 1.1; }
    .door-line { font-size: 0.95rem; line-height: 1.4; color: var(--text-secondary); overflow-wrap: anywhere; }

    .home-heading { font-size: 1.3rem; font-weight: 700; margin-bottom: 0.75rem; }
    .home-heading-row { display: flex; justify-content: space-between; align-items: baseline; gap: 1rem; }

    .home-stories { margin-bottom: 3.5rem; }
    .top-list { list-style: none; border-top: 1px solid var(--border-card); }

    .top-row {
      display: grid;
      grid-template-columns: 3rem 4.5rem minmax(0, 1fr) auto;
      gap: 0.75rem;
      align-items: baseline;
      padding: 0.95rem 0;
      border-bottom: 1px solid var(--border-subtle);
    }

    .top-ticker { font-weight: 700; color: var(--text-primary); text-decoration: none; }
    .top-ticker:hover, .top-title:hover { color: var(--accent); }
    .top-title { font-size: 1.05rem; font-weight: 500; color: var(--text-primary); text-decoration: none; overflow-wrap: anywhere; }
    .top-date { font-size: 0.82rem; color: var(--text-muted); white-space: nowrap; }
    .home-more { display: inline-block; margin-top: 0.9rem; color: var(--accent); font-weight: 600; text-underline-offset: 3px; }
    .home-empty { color: var(--text-muted); padding: 1rem 0; }

    .recent-list { list-style: none; display: flex; flex-wrap: wrap; gap: 0.6rem; }
    .recent-list a { display: flex; align-items: baseline; gap: 0.55rem; padding: 0.55rem 0.8rem; background: var(--bg-surface); border: 1px solid var(--border-card); border-radius: 12px; color: inherit; text-decoration: none; }
    .recent-list a:hover { border-color: var(--accent); }
    .recent-ticker { font-weight: 700; }
    .recent-name, .recent-when { font-size: 0.8rem; color: var(--text-muted); }
    .home-clear { background: none; border: 0; color: var(--text-muted); text-decoration: underline; text-underline-offset: 3px; cursor: pointer; font-size: 0.85rem; min-height: 24px; }

    @media (max-width: 1024px) {
      .home-doors { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    }

    @media (max-width: 640px) {
      .home-below { padding: 2rem 1rem calc(5rem + env(safe-area-inset-bottom)); }
      .home-doors { gap: 0.65rem; }
      .door { min-height: 128px; padding: 1rem; gap: 0.9rem; }
      .door-title { font-size: 1.2rem; }
      .door-line { font-size: 0.85rem; }
      .top-row { grid-template-columns: 2.4rem 3.6rem minmax(0, 1fr); }
      .top-date { display: none; }
    }

    /* Recently Viewed Companies Quick Access Deck */
    .recently-viewed-section {
      margin-bottom: 2.75rem;
      width: 100%;
      position: relative;
      z-index: 1;
    }

    /* Ticker & Form Badges */
    .ticker-badge {
      font-family: var(--font-mono);
      font-weight: 500;
      font-size: 0.8rem;
      color: var(--text-primary);
      text-decoration: none;
      letter-spacing: 0.01em;
    }

    a.ticker-badge:hover { color: var(--accent); }

    /* Action Link */
    .action-link {
      color: var(--accent-blue);
      text-decoration: none;
      font-weight: 600;
      font-size: 0.85rem;
      display: inline-flex;
      align-items: center;
      gap: 0.25rem;
      transition: all var(--transition-fast);
      white-space: nowrap;
    }

    .action-link:hover {
      color: var(--accent);
      transform: translateX(2px);
    }

    /* Table Styles */



    tr.news-row:hover td {
      background: var(--bg-surface);
    }

    /* Restraint: type, spacing and rules do the structuring. No boxes around content, no shadows
       on anything that isn't floating, no decoration. Later rules here deliberately win. */
    @media (prefers-reduced-motion: no-preference) {
      @view-transition { navigation: auto; }
      a, button { transition: opacity 0.16s ease-out; }
    }

    body { font-size: 1rem; -webkit-font-smoothing: antialiased; }
    main a:hover { opacity: 0.62; }
    main a:active, .nav-link:active, .mobile-tab-link:active, button:active { opacity: 0.45; }

    .app-sidebar { padding: 1.75rem 1.5rem; }
    .nav-link { padding: 0.4rem 0; font-size: 0.95rem; color: var(--text-muted); }
    .nav-link:hover { color: var(--text-primary); }
    .nav-link.active { color: var(--text-primary); font-weight: 600; }
    .brand-title { font-size: 1.15rem; font-weight: 600; letter-spacing: -0.015em; }
    .orbit-dust { display: none; }
    .hero-headline { font-size: clamp(3.25rem, 8vw, 6.5rem); font-weight: 600; line-height: 1; letter-spacing: -0.03em; margin-top: 0; }
    .hero-sub { margin-top: 0.9rem; font-size: clamp(1.1rem, 2vw, 1.6rem); line-height: 1.35; letter-spacing: -0.01em; color: var(--text-muted); }
    .hero-portfolio { display: inline-block; position: relative; z-index: 70; margin-top: 0.9rem; padding: 0.3rem 0; color: var(--accent); font-size: 1rem; text-decoration: none; }
    .hero-portfolio:hover { text-decoration: underline; }
    .sidebar-footer { font-size: 0.78rem; }
    .theme-toggle { text-decoration: none; color: var(--text-muted); font-size: 0.78rem; }
    .mobile-tab-link { font-size: 0.76rem; border-top: 0; margin-top: 0; }
    .mobile-tab-link.active { font-weight: 600; }
    .mobile-bottom-nav { border-top-color: var(--border-subtle); }

    /* Search */
    .search-box { height: 60px; background: var(--bg-surface-elevated); border: 1px solid transparent; border-radius: 16px; }
    .search-box:hover { border-color: transparent; }
    .search-box:focus-within { background: var(--bg-base); border-color: var(--text-primary); }
    .search-input { font-size: 1.08rem; font-weight: 400; }
    .search-shortcut { border: 0; font-weight: 500; padding: 0; }
    .search-dropdown { border-radius: 16px; border-color: var(--border-subtle); padding: 0.5rem 1.25rem 1rem; }

    /* Home: the ring is type floating in space, not a set of cards */
    .hero-orbit-stage .search-wrapper { width: min(560px, calc(100% - 2rem)); }
    .orbit-chip { background: none; border: 0; border-radius: 10px; padding: 0.35rem 0.5rem; text-align: center; }
    .orbit-ticker { font-size: 1.7rem; font-weight: 600; letter-spacing: -0.02em; }
    .orbit-name { font-size: 0.76rem; color: var(--text-muted); }
    .orbit-fact { justify-content: center; font-size: 0.76rem; margin-top: 0.15rem; }
    .orbit-dot { width: 6px; height: 6px; background: var(--border-card); }
    .orbit-dot.is-high { background: var(--accent); }
    .orbit-browse, .home-more, .fp-more { color: var(--accent); font-weight: 400; font-size: 1rem; text-decoration: none; }
    .orbit-spark { display: block; width: 66%; height: 20px; margin: 0.2rem auto 0.05rem; overflow: visible; }
    .orbit-spark polyline { fill: none; stroke-width: 1.75; stroke-linejoin: round; stroke-linecap: round; vector-effect: non-scaling-stroke; }
    .orbit-spark.is-up polyline { stroke: var(--pos); }
    .orbit-spark.is-down polyline { stroke: var(--neg); }
    .orbit-move { display: block; font-size: 0.86rem; font-weight: 600; white-space: nowrap; }
    .orbit-note { position: absolute; left: 0; right: 0; bottom: 3.4rem; z-index: 70; text-align: center; font-size: 0.8rem; color: var(--text-muted); pointer-events: none; }
    .orbit-static .orbit-spark { margin-left: 0; }
    .orbit-hero:has(.orbit-static) .orbit-note { position: static; margin-top: 1.5rem; }
    .orbit-static .orbit-ring { gap: 1.25rem 0.5rem; }
    .orbit-static .orbit-chip { text-align: left; }
    .orbit-static .orbit-fact { justify-content: flex-start; }

    .home-heat { max-width: 1180px; margin: 0 auto; padding: 5rem 1.5rem 0; }
    .heat-heading { font-size: clamp(2rem, 4.5vw, 3.25rem); font-weight: 600; line-height: 1.08; letter-spacing: -0.025em; }
    .heat-sub { margin-top: 0.5rem; font-size: 1.1rem; color: var(--text-muted); }
    .heat-grid { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 2px; margin-top: 1.75rem; list-style: none; border-radius: 16px; overflow: hidden; }
    .heat-tile { display: flex; flex-direction: column; justify-content: space-between; gap: 1.25rem; height: 100%; padding: 0.9rem 1rem; text-decoration: none; }
    .heat-ticker { font-size: 1.2rem; font-weight: 600; letter-spacing: -0.015em; }
    .heat-move { font-size: 0.95rem; font-weight: 500; }
    .heat-u1 { background: var(--heat-u1); color: var(--heat-u1-ink); }
    .heat-u2 { background: var(--heat-u2); color: var(--heat-u2-ink); }
    .heat-u3 { background: var(--heat-u3); color: var(--heat-u3-ink); }
    .heat-n { background: var(--heat-n); color: var(--heat-n-ink); }
    .heat-d1 { background: var(--heat-d1); color: var(--heat-d1-ink); }
    .heat-d2 { background: var(--heat-d2); color: var(--heat-d2-ink); }
    .heat-d3 { background: var(--heat-d3); color: var(--heat-d3-ink); }

    .home-below { max-width: 52rem; padding: 5rem 1.5rem 7rem; }
    .home-heading { font-size: 0.95rem; font-weight: 600; color: var(--text-muted); letter-spacing: 0; margin-bottom: 0.25rem; }
    .home-stories { margin-bottom: 5rem; }
    .top-list { border-top: 0; }
    .top-row { grid-template-columns: 4.5rem minmax(0, 1fr) auto; gap: 0.5rem; padding: 0.85rem 0; }
    .top-row:last-child { border-bottom: 0; }
    .top-ticker { font-size: 0.86rem; font-weight: 600; color: var(--text-muted); }
    .top-title { font-size: 1.1rem; font-weight: 500; line-height: 1.35; letter-spacing: -0.005em; }
    .top-date { font-size: 0.84rem; }
    .top-row.is-lead { grid-template-columns: minmax(0, 1fr) auto; padding: 1rem 0 2rem; }
    .top-row.is-lead .top-body { grid-column: 1 / -1; grid-row: 2; }
    .top-row.is-lead .top-title { font-size: clamp(1.75rem, 4vw, 2.6rem); font-weight: 600; line-height: 1.1; letter-spacing: -0.024em; }
    .top-summary { margin-top: 0.25rem; max-width: 38rem; font-size: 0.95rem; line-height: 1.5; color: var(--text-secondary); }
    .top-row.is-lead .top-summary { margin-top: 0.8rem; font-size: 1.1rem; }

    .home-doors { display: block; margin-bottom: 4rem; border-top: 1px solid var(--border-card); }
    .door { flex-direction: row; align-items: baseline; gap: 1.5rem; min-height: 0; padding: 1.15rem 0; background: none; border: 0; border-bottom: 1px solid var(--border-subtle); border-radius: 0; }
    .door:hover .door-title { color: inherit; }
    .door-title { font-size: 1.3rem; font-weight: 600; flex: none; width: 10rem; }
    .door-line { font-size: 1rem; color: var(--text-muted); }

    .recent-list { gap: 0.4rem 1.75rem; }
    .recent-list a { padding: 0.25rem 0; background: none; border: 0; border-radius: 0; }
    .home-clear { text-decoration: none; }

    /* Feed: edited like a front page, dense below the fold */
    .page-feed .app-main { max-width: 60rem; }
    .page-feed .page-header { margin-bottom: 1.75rem; }
    .feed-search { background: var(--bg-surface-elevated); border: 1px solid transparent; border-radius: 12px; padding: 0.7rem 1rem; }
    .feed-search:focus { background: var(--bg-base); border-color: var(--text-primary); }
    .company-feed-tools .feed-search { border: 1px solid transparent; padding: 0.55rem 0.9rem; }
    .feed-sort-btn.active { color: var(--text-primary); }
    .feed-group { padding: 3rem 0 0.4rem; border-bottom: 1px solid var(--border-card); justify-content: space-between; }
    .feed-group-title { font-size: 0.95rem; font-weight: 600; letter-spacing: 0; }
    .feed-group-note { font-size: 0.84rem; }
    .news-row { grid-template-columns: 4rem minmax(0, 1fr) 3.5rem; gap: 0.5rem; padding: 0.7rem 0; }
    .ticker-badge { font-weight: 600; color: var(--text-muted); }
    .feed-headline, .news-row.is-high .feed-headline { font-size: 1.04rem; font-weight: 500; line-height: 1.35; letter-spacing: -0.005em; }
    .news-row[hidden] { display: none; }
    .feed-summary { margin-top: 0.3rem; max-width: 44rem; font-size: 0.95rem; line-height: 1.5; color: var(--text-secondary); overflow-wrap: anywhere; }
    .fig { font-weight: 600; color: var(--text-primary); }
    .feed-meta { font-size: 0.78rem; }
    .feed-details summary .feed-meta::after { content: ' · More'; }
    .feed-details[open] summary .feed-meta::after { content: ' · Less'; }
    .date-cell { font-size: 0.8rem; }
    .news-row.is-lead { grid-template-columns: minmax(0, 1fr) auto; padding: 1.25rem 0 1.75rem; }
    .news-row.is-lead .feed-body { grid-column: 1 / -1; grid-row: 2; }
    .news-row.is-lead .feed-headline { font-size: clamp(1.3rem, 2.4vw, 1.65rem); font-weight: 600; line-height: 1.2; letter-spacing: -0.015em; }
    .news-row.is-lead .feed-summary { margin-top: 0.6rem; font-size: 1.06rem; }
    .news-row.is-lead .feed-details { margin-top: 0.35rem; }
    .feed-toolbar-top { display: flex; align-items: center; gap: 1.25rem; }
    .feed-toolbar-top .feed-search { flex: 1; min-width: 0; }
    .feed-toolbar-top .feed-sort { flex: none; }
    .feed-sort-btn { font-size: 0.9rem; }
    .feed-filter-line { margin-top: 0.35rem; font-size: 0.84rem; color: var(--text-muted); }
    .feed-filter-line[hidden] { display: none; }
    .feed-clear { margin-left: 0.5rem; }
    .feed-new { margin-right: 0.5rem; color: var(--accent); font-size: 0.72rem; font-weight: 600; letter-spacing: 0.02em; vertical-align: 0.12em; }
    .news-row.is-opinion .feed-headline { font-weight: 400; color: var(--text-secondary); }
    /* Filings can run to a page; three lines say what it is, and the link has the rest. */
    .news-row:not(.is-lead) .feed-summary { display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
    .feed-also { margin-top: 0.3rem; }
    @media (max-width: 620px) {
      .feed-toolbar-top { flex-wrap: wrap; gap: 0.25rem 1.25rem; }
      .feed-toolbar-top .feed-search { flex-basis: 100%; }
    }
    .feed-also summary { display: inline-flex; align-items: center; min-height: 32px; font-size: 0.84rem; color: var(--accent); cursor: pointer; list-style: none; }
    .feed-also summary::-webkit-details-marker { display: none; }
    .feed-also summary::after { content: ' +'; white-space: pre; }
    .feed-also[open] summary::after { content: ' \\2212'; }
    .feed-also-list { list-style: none; margin: 0.15rem 0 0.4rem; padding: 0 0 0 0.9rem; border-left: 1px solid var(--border-card); }
    .feed-also-list li { padding: 0.3rem 0; font-size: 0.92rem; line-height: 1.4; overflow-wrap: anywhere; }
    .feed-also-list a { color: var(--text-primary); text-decoration: none; }
    .feed-also-list a:hover { color: var(--accent); }
    .feed-also-meta { display: block; font-size: 0.76rem; color: var(--text-muted); }
    .feed-more { display: block; margin-top: 0.9rem; min-height: 36px; background: none; border: 0; color: var(--accent); font-size: 0.95rem; cursor: pointer; }

    /* Companies */
    .company-news-item { grid-template-columns: minmax(0, 1fr) 3.25rem; }
    .company-profile-container, .company-browser-sector-name, .econ-ledger, .fp-list { border-color: var(--border-card); }
    .company-hero-symbol { font-weight: 500; }
    .company-hero-name { font-size: clamp(2.2rem, 5vw, 3.5rem); font-weight: 600; letter-spacing: -0.028em; }
    .company-price { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0.2rem 0.7rem; margin-bottom: 1rem; }
    .company-price-val { font-size: clamp(1.75rem, 3.5vw, 2.5rem); font-weight: 500; letter-spacing: -0.02em; }
    .company-price-move { font-size: 1.25rem; font-weight: 600; }
    .company-price-span { font-size: 0.95rem; color: var(--text-muted); }
    .company-links a { color: var(--accent); }
    .company-kpi-val, .perf-kpi-val { font-weight: 500; }
    .fp-heading { font-weight: 600; font-size: 1.25rem; border-bottom-color: var(--border-subtle); }


    /* Economy */
    .economic-series-name { font-weight: 600; letter-spacing: -0.015em; }
    .economic-val { font-size: 1.6rem; font-weight: 500; }
    .mx-dot { width: 9px; height: 9px; border-radius: 50%; background: var(--accent); }
    .econ-select { background: var(--bg-surface-elevated); border: 0; border-radius: 8px; padding: 0.35rem 0.6rem; }
    .sparkline-tooltip { border-radius: 6px; padding: 0.2rem 0.5rem; }

    @media (min-width: 641px) and (max-width: 1024px) {
      .heat-grid { grid-template-columns: repeat(5, minmax(0, 1fr)); }
    }

    @media (max-width: 640px) {
      .home-below { padding: 3.5rem 1.15rem calc(6rem + env(safe-area-inset-bottom)); }
      .orbit-chip { width: 112px; padding: 0.2rem 0.25rem; }
      .orbit-ticker { font-size: 1.3rem; }
      .orbit-name { display: none; }
      .orbit-spark { display: none; }
      .orbit-static .orbit-spark { display: block; height: 20px; }
      .orbit-move { font-size: 0.74rem; }
      .orbit-note { bottom: calc(5.4rem + env(safe-area-inset-bottom)); font-size: 0.72rem; }
      .home-heat { padding: 3.5rem 1.15rem 0; }
      .heat-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); border-radius: 12px; }
      .heat-tile { padding: 0.65rem 0.7rem; gap: 0.75rem; }
      .heat-ticker { font-size: 1.02rem; }
      .heat-move { font-size: 0.82rem; }
      .orbit-fact { font-size: 0.68rem; margin-top: 0; }
      .orbit-static .orbit-name { display: block; }
      .search-box { height: 54px; }
      .top-row { grid-template-columns: 3.6rem minmax(0, 1fr); }
      .door { flex-direction: column; gap: 0.15rem; padding: 0.95rem 0; }
      .door-title { width: auto; font-size: 1.15rem; }
      .door-line { font-size: 0.92rem; }
      .news-row { grid-template-columns: minmax(0, 1fr) auto; gap: 0.1rem 0.5rem; }
      .news-row .feed-body { grid-column: 1 / -1; grid-row: 2; }
    }

    /* ---- Calendar agenda ---- */
    .agenda-filters { margin: 0 0 1.5rem; gap: 0.4rem 1.1rem; }
    .agenda-key { display: inline-block; width: 0.55rem; height: 0.55rem; margin-right: 0.4rem; border-radius: 50%; vertical-align: 0.05rem; }
    .agenda-key.is-earnings, .agenda-event.is-earnings { --event: var(--series-1); }
    .agenda-key.is-dividend, .agenda-event.is-dividend { --event: var(--series-2); }
    .agenda-key.is-sec, .agenda-event.is-sec { --event: var(--series-3); }
    .agenda-key.is-conference, .agenda-event.is-conference { --event: var(--series-4); }
    .agenda-key { background: var(--event); }
    .agenda { max-width: 52rem; }
    .agenda-section { margin-bottom: 2.25rem; }
    .agenda-section[hidden], .agenda-day[hidden], .agenda-event[hidden] { display: none; }
    .agenda-heading { font-size: 1.2rem; font-weight: 600; color: var(--text-primary); padding-bottom: 0.6rem; border-bottom: 1px solid var(--border-subtle); }
    .agenda-day { display: grid; grid-template-columns: 4.25rem minmax(0, 1fr); gap: 1.25rem; padding: 1rem 0; border-bottom: 1px solid var(--border-subtle); }
    .agenda-date { display: flex; flex-direction: column; align-items: center; margin: 0; line-height: 1.1; color: var(--text-primary); }
    .agenda-wd, .agenda-mo { font-size: 0.74rem; font-weight: 600; letter-spacing: 0.04em; text-transform: uppercase; color: var(--text-muted); }
    .agenda-dn { font-size: 1.9rem; font-weight: 600; letter-spacing: -0.02em; font-variant-numeric: tabular-nums; }
    .agenda-day.is-today .agenda-wd, .agenda-day.is-today .agenda-dn { color: var(--accent); }
    .agenda-events { list-style: none; margin: 0; padding: 0; display: grid; gap: 0.9rem; }
    .agenda-event { display: flex; align-items: flex-start; justify-content: space-between; gap: 1rem; padding-left: 0.85rem; border-left: 3px solid var(--event); }
    .agenda-main { min-width: 0; }
    .agenda-title { margin: 0; font-size: 1.05rem; font-weight: 600; color: var(--text-primary); }
    .agenda-est { margin-left: 0.3rem; font-size: 0.78rem; font-weight: 500; color: var(--text-muted); }
    .agenda-co { margin: 0.1rem 0 0; font-size: 0.92rem; color: var(--text-secondary); }
    .agenda-co a { color: var(--text-primary); text-decoration: none; }
    .agenda-co a:hover { text-decoration: underline; text-underline-offset: 2px; }
    .agenda-source a, .econ-source a, .econ-release .cal-details a { color: var(--accent); text-decoration: none; }
    .agenda-source a:hover, .econ-source a:hover, .econ-release .cal-details a:hover { text-decoration: underline; }
    .agenda-source { margin: 0.25rem 0 0; font-size: 0.8rem; color: var(--text-muted); overflow-wrap: anywhere; }
    .agenda-add { flex: none; border: 1px solid var(--border-subtle); border-radius: var(--radius-full); padding: 0.35rem 0.85rem; min-height: 32px; font: inherit; font-size: 0.8rem; background: none; color: var(--text-secondary); cursor: pointer; }
    .agenda-add:hover { color: var(--text-primary); border-color: var(--text-muted); }
    .agenda-add:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
    @media (max-width: 640px) {
      .agenda-day { grid-template-columns: 3rem minmax(0, 1fr); gap: 0.85rem; }
      .agenda-dn { font-size: 1.5rem; }
      .agenda-event { flex-direction: column; gap: 0.5rem; }
    }

    /* ---- Company page ---- */
    .company-glance { margin: 0.35rem 0 0.75rem; font-size: 0.95rem; color: var(--text-secondary); }
    .company-results { margin: 2rem 0 3rem; }
    .company-results-period { margin: 0.2rem 0 1rem; font-size: 0.86rem; color: var(--text-muted); }
    .company-results-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr)); gap: 1.25rem 2rem; margin: 0; }
    .company-result dt { font-size: 0.84rem; color: var(--text-secondary); }
    .company-result-value { margin: 0.15rem 0 0; font-size: 1.75rem; font-weight: 600; letter-spacing: -0.01em; color: var(--text-primary); font-variant-numeric: tabular-nums; }
    .company-result-change { margin: 0.1rem 0 0; font-size: 0.9rem; color: var(--text-secondary); }
    @media (max-width: 640px) {
      .company-results-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0.75rem; }
      .company-result dt { font-size: 0.74rem; }
      .company-result-value { font-size: 1.1rem; }
      .company-result-change { font-size: 0.78rem; }
      .company-tabs { gap: 1.1rem; }
    }
    .company-tabs { margin: 0.25rem 0 0.75rem; }
    .company-tab:disabled { opacity: 0.4; cursor: default; }
    .tab-count { margin-left: 0.2rem; font-size: 0.8rem; font-weight: 400; color: var(--text-muted); }
    .company-rollup { margin: 0.25rem 0 1rem; font-size: 1rem; line-height: 1.5; color: var(--text-primary); max-width: 40rem; }
    .company-rollup-since { color: var(--text-muted); font-size: 0.86rem; }
    .company-news-item[hidden] { display: none; }

    /* ---- Companies: one search, Yours, Worth a look, then every sector folded ---- */
    .dir-search { margin: 0 0 0.5rem; }
    .dir-search-box { width: 100%; box-sizing: border-box; min-height: 52px; padding: 0 1.1rem; border: 1px solid var(--border-card); border-radius: var(--radius-lg); background: var(--bg-base); color: var(--text-primary); font: inherit; font-size: 1.1rem; }
    .dir-search-box::placeholder { color: var(--text-muted); }
    .dir-search-box:focus-visible { outline: none; border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
    .dir-block { margin-top: 2.5rem; }
    .dir-head { display: flex; align-items: baseline; justify-content: space-between; gap: 1rem; padding-bottom: 0.6rem; border-bottom: 1px solid var(--text-primary); }
    .dir-label { margin: 0; font-size: 0.78rem; font-weight: 650; letter-spacing: 0.06em; text-transform: uppercase; color: var(--text-primary); }
    .dir-head-link { font-size: 0.88rem; color: var(--accent); text-decoration: none; }
    .dir-head-link:hover { text-decoration: underline; }
    .dir-note { margin: 0.6rem 0 0; font-size: 0.84rem; color: var(--text-muted); }
    .dir-note:empty { display: none; }
    .dir-mine { display: grid; grid-template-columns: repeat(auto-fill, minmax(13rem, 1fr)); gap: 0 2rem; margin-top: 0.25rem; }
    .dir-mine-row { display: grid; gap: 0.1rem; padding: 0.85rem 0; border-bottom: 1px solid var(--border-subtle); color: var(--text-primary); text-decoration: none; transition: color var(--transition-fast); }
    .dir-mine-row:hover .dir-mine-sym { color: var(--accent); }
    .dir-mine-top { display: flex; align-items: baseline; justify-content: space-between; gap: 0.5rem; }
    .dir-mine-sym { font-size: 1.15rem; font-weight: 650; letter-spacing: -0.01em; }
    .dir-mine-tag { font-size: 0.74rem; color: var(--text-muted); }
    .dir-mine-name { font-size: 0.88rem; color: var(--text-secondary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .dir-mine-stats { display: flex; gap: 0.9rem; font-size: 0.82rem; color: var(--text-muted); font-variant-numeric: tabular-nums; }
    .dir-mine-stats .tone-up { color: var(--pos); } .dir-mine-stats .tone-down { color: var(--neg); }
    #followingSection.is-searching { display: none; }
    .dir-cols { display: grid; grid-template-columns: repeat(auto-fit, minmax(15rem, 1fr)); gap: 0 2.5rem; }
    .dir-col-title { margin: 1rem 0 0.25rem; font-size: 0.95rem; font-weight: 600; color: var(--text-primary); }
    .dir-rank { list-style: none; margin: 0; padding: 0; counter-reset: rank; }
    .dir-rank li { counter-increment: rank; border-bottom: 1px solid var(--border-subtle); }
    .dir-rank a { display: grid; grid-template-columns: 1.4rem 3.6rem minmax(0, 1fr) auto; align-items: baseline; gap: 0.5rem; padding: 0.55rem 0; color: var(--text-primary); text-decoration: none; font-size: 0.92rem; }
    .dir-rank a::before { content: counter(rank); color: var(--text-muted); font-variant-numeric: tabular-nums; font-size: 0.82rem; }
    .dir-rank a:hover .dir-rank-sym { color: var(--accent); }
    .dir-rank-sym { font-weight: 650; }
    .dir-rank-name { color: var(--text-secondary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .dir-rank-fig { font-variant-numeric: tabular-nums; color: var(--text-muted); white-space: nowrap; }
    .dir-rank-fig.tone-up { color: var(--pos); } .dir-rank-fig.tone-down { color: var(--neg); }
    .dir-sort { display: inline-flex; align-items: center; gap: 0.5rem; font-size: 0.85rem; color: var(--text-muted); }
    .dir-sort select { min-height: 32px; padding: 0 0.5rem; border: 1px solid var(--border-card); border-radius: var(--radius-sm); background: var(--bg-base); color: var(--text-primary); font: inherit; font-size: 0.85rem; }
    .dir-sector.company-browser-sector { margin: 0; padding: 0; border: none; border-bottom: 1px solid var(--border-subtle); background: none; }
    .dir-sector-head { display: grid; grid-template-columns: minmax(8rem, 1.3fr) 7rem 6rem minmax(9rem, 1.4fr) 1rem; align-items: center; gap: 1rem; padding: 1rem 0; cursor: pointer; list-style: none; }
    .dir-sector-head::-webkit-details-marker { display: none; }
    .dir-sector-head::after { content: ""; width: 0.5rem; height: 0.5rem; justify-self: end; border-right: 1.5px solid var(--text-muted); border-bottom: 1.5px solid var(--text-muted); transform: rotate(45deg) translate(-2px, -2px); transition: transform var(--transition-normal); }
    .dir-sector[open] > .dir-sector-head::after { transform: rotate(-135deg) translate(-2px, -2px); }
    .dir-sector-head:hover .dir-sector-name { color: var(--accent); }
    .dir-sector-head:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
    .dir-sector-name { font-size: 1.15rem; font-weight: 600; letter-spacing: -0.01em; color: var(--text-primary); }
    .dir-sector-count, .dir-sector-stories { font-size: 0.88rem; color: var(--text-muted); font-variant-numeric: tabular-nums; white-space: nowrap; }
    .dir-sector-n { color: var(--text-primary); font-weight: 600; }
    .dir-sector-split { display: grid; grid-template-columns: minmax(3rem, 6rem) auto; align-items: center; gap: 0.6rem; }
    .dir-split-bar { width: 100%; height: 6px; border-radius: 3px; overflow: hidden; }
    .dir-split-up { fill: var(--pos); }
    .dir-split-down { fill: var(--neg); opacity: 0.55; }
    .dir-split-words { font-size: 0.8rem; color: var(--text-muted); white-space: nowrap; font-variant-numeric: tabular-nums; }
    .dir-sector-body { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 2.5rem; padding: 0 0 1.25rem; }
    .dir-sector[open] .dir-sector-body { animation: dir-open 0.24s cubic-bezier(0.2, 0.7, 0.2, 1); }
    @keyframes dir-open { from { opacity: 0; transform: translateY(-4px); } to { opacity: 1; transform: none; } }
    @media (prefers-reduced-motion: reduce) { .dir-sector[open] .dir-sector-body { animation: none; } .dir-sector-head::after { transition: none; } }
    @media (max-width: 760px) {
      .dir-sector-head { grid-template-columns: minmax(0, 1fr) auto 1rem; gap: 0.2rem 0.75rem; }
      .dir-sector-stories { display: none; }
      .dir-sector-split { grid-column: 1 / 3; grid-row: 2; }
      .dir-sector-head::after { grid-column: 3; grid-row: 1; }
      .dir-sector-body { grid-template-columns: minmax(0, 1fr); }
      .dir-mine { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 1.25rem; }
    }

    /* ---- Following list at the top ---- */
    .following-strip { display: flex; align-items: center; gap: 0.5rem 0.75rem; flex-wrap: wrap; margin: 0 0 1.25rem; }
    .following-label { font-size: 0.84rem; font-weight: 600; color: var(--text-primary); }
    .following-chips { display: flex; flex-wrap: wrap; gap: 0.4rem; }
    .following-chip { border: 1px solid var(--border-subtle); border-radius: var(--radius-full); padding: 0.3rem 0.8rem; min-height: 34px; font: inherit; font-size: 0.86rem; font-weight: 600; background: none; color: var(--text-primary); cursor: pointer; }
    .following-chip:hover { border-color: var(--text-muted); }
    .following-chip.active { background: var(--text-primary); border-color: var(--text-primary); color: var(--bg-base); }
    .following-chip:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
    a.following-chip { display: inline-flex; align-items: center; text-decoration: none; }
    .company-back { display: inline-block; margin: 0 0 1.25rem; font-size: 0.9rem; color: var(--accent); text-decoration: none; }
    .company-back::before { content: "‹ "; }
    .company-back:hover { text-decoration: underline; }
    .company-missing { margin: 0 0 1.5rem; padding: 0.75rem 0; border-top: 1px solid var(--border-subtle); border-bottom: 1px solid var(--border-subtle); color: var(--text-secondary); }
    a.company-browser-card { text-decoration: none; }
    .following-edit { font-size: 0.84rem; color: var(--text-secondary); }
    .settings-following .settings-group-name::after { content: ""; }

    /* ---- Trending, suggestions, new since last visit ---- */
    .home-trending { max-width: 72rem; margin: 0 auto 3.5rem; padding: 0 clamp(1rem, 4vw, 4.5rem); }
    .trend-list { list-style: none; margin: 1rem 0 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(15rem, 1fr)); gap: 0 2.5rem; }
    .trend-item { display: grid; grid-template-columns: minmax(0, 1fr) auto; grid-template-rows: auto auto; gap: 0.1rem 1rem; align-items: center; padding: 0.9rem 0; border-bottom: 1px solid var(--border-subtle); }
    .trend-name { display: flex; align-items: baseline; gap: 0.55rem; min-width: 0; text-decoration: none; color: var(--text-primary); }
    .trend-name:hover .trend-company { text-decoration: underline; text-underline-offset: 2px; }
    .trend-ticker { font-weight: 600; }
    .trend-company { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text-secondary); font-size: 0.92rem; }
    .trend-reason { grid-column: 1; font-size: 0.82rem; color: var(--text-muted); }
    .trend-item .follow-btn { grid-column: 2; grid-row: 1 / span 2; }
    .follow-suggest-why { display: block; font-size: 0.8rem; color: var(--text-muted); }
    .follow-suggest-name { white-space: normal; }
    .new-badge { display: inline-block; margin-right: 0.45rem; padding: 0.05rem 0.45rem; border-radius: var(--radius-full); background: var(--accent); color: var(--on-accent); font-size: 0.7rem; font-weight: 600; vertical-align: 0.15em; }
    .new-badge[hidden] { display: none; }

    /* ---- Home tabs, above the welcome like Reels ---- */
    .orbit-hero .hero-tabs { position: relative; z-index: 70; margin: 3rem 0 0; border-bottom: none; gap: 1.5rem; }
    .orbit-hero .hero-tabs .view-tab { min-height: 40px; padding: 0.35rem 0.1rem; font-size: 1rem; }
    .orbit-hero .hero-tabs + .hero-copy { padding-top: clamp(1.75rem, 6vh, 3.75rem); }
    .hero-since { margin: 0.5rem 0 0; font-size: 0.92rem; color: var(--text-secondary); pointer-events: auto; }
    .hero-since a { color: var(--accent); text-decoration: none; }
    @media (max-width: 1024px) {
      .orbit-hero .hero-tabs { margin-top: 4.25rem; }
      .orbit-hero .hero-tabs + .hero-copy { padding-top: 1.25rem; }
    }

    /* ---- Following ---- */
    .view-tabs { display: flex; justify-content: center; gap: 1.75rem; margin: 0.5rem 0 1.75rem; border-bottom: 1px solid var(--border-subtle); }
    .view-tabs-left { justify-content: flex-start; margin: 0 0 1rem; }
    .view-tab { background: none; border: none; border-bottom: 2px solid transparent; margin-bottom: -1px; padding: 0.55rem 0; min-height: 44px; font: inherit; font-size: 0.98rem; color: var(--text-muted); cursor: pointer; }
    .view-tab:hover { color: var(--text-primary); }
    .view-tab.active { color: var(--text-primary); font-weight: 600; border-bottom-color: var(--text-primary); }
    .view-tab:focus-visible, .follow-btn:focus-visible, .link-btn:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
    .follow-btn { flex: none; border: none; border-radius: var(--radius-full); padding: 0.4rem 1rem; min-height: 32px; font: inherit; font-size: 0.86rem; font-weight: 600; background: var(--accent); color: var(--on-accent); cursor: pointer; transition: background var(--transition-fast), color var(--transition-fast); }
    .follow-btn[aria-pressed="true"] { background: var(--bg-hover); color: var(--text-primary); }
    .company-hero-title-row { display: flex; align-items: center; gap: 1rem; flex-wrap: wrap; }
    .follow-footer { margin-top: 0.75rem; font-size: 0.84rem; color: var(--text-muted); }
    .follow-footer a { color: var(--text-secondary); }
    .link-btn { background: none; border: none; padding: 0; font: inherit; color: var(--text-secondary); text-decoration: underline; text-underline-offset: 2px; cursor: pointer; }
    .link-btn:hover, .follow-footer a:hover { color: var(--text-primary); }
    .follow-reason { margin-top: 0.3rem; font-size: 0.78rem; color: var(--text-muted); }
    .follow-suggest { list-style: none; margin: 0.75rem 0 1rem; padding: 0; }
    .follow-suggest-title { margin-top: 2rem; font-size: 0.95rem; font-weight: 600; color: var(--text-primary); }
    .follow-suggest li { display: flex; align-items: center; justify-content: space-between; gap: 1rem; padding: 0.6rem 0; border-bottom: 1px solid var(--border-subtle); }
    .follow-suggest-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text-primary); }
    .company-browser-card.is-followed .company-browser-card-sec::after { content: " · Following"; color: var(--accent); }
    .setup-banner { position: fixed; z-index: 400; left: 50%; bottom: 1.25rem; transform: translateX(-50%); width: min(36rem, calc(100% - 2rem)); display: flex; align-items: center; flex-wrap: wrap; gap: 0.6rem 1rem; padding: 0.9rem 1rem; border-radius: var(--radius-lg); background: var(--bg-surface-elevated); border: 1px solid var(--border-subtle); box-shadow: var(--shadow-dropdown); color: var(--text-primary); font-size: 0.92rem; }
    .setup-banner p { flex: 1 1 100%; margin: 0; }
    @media (max-width: 1024px) { .setup-banner { bottom: calc(4.5rem + env(safe-area-inset-bottom, 0px)); } }
    .picker { max-width: 46rem; margin: 0 auto 2.5rem; padding: 0 1rem; text-align: center; }
    .picker-title { font-size: 1.6rem; font-weight: 600; letter-spacing: -0.01em; color: var(--text-primary); }
    .picker-sub { margin: 0.4rem 0 1.25rem; color: var(--text-secondary); }
    .picker-chips { display: flex; flex-wrap: wrap; gap: 0.5rem; }
    .picker .picker-chips { justify-content: center; }
    .chip { border: 1px solid var(--border-subtle); border-radius: var(--radius-full); padding: 0.45rem 0.95rem; min-height: 40px; font: inherit; font-size: 0.92rem; background: none; color: var(--text-primary); cursor: pointer; transition: background var(--transition-fast), color var(--transition-fast), border-color var(--transition-fast); }
    .chip:hover { border-color: var(--text-muted); }
    .chip[aria-pressed="true"] { background: var(--text-primary); border-color: var(--text-primary); color: var(--bg-base); }
    .chip-count { margin-left: 0.25rem; opacity: 0.6; font-size: 0.82rem; }
    .chip:focus-visible, .type-toggle:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
    .picker-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 0.5rem 1.25rem; margin-top: 1.5rem; }
    .picker-more { font-size: 0.9rem; color: var(--text-secondary); }
    .setup-yes:disabled { opacity: 0.4; cursor: default; }
    .settings-section { max-width: 44rem; padding: 1.75rem 0; border-top: 1px solid var(--border-subtle); }
    .settings-heading { font-size: 1.15rem; font-weight: 600; color: var(--text-primary); margin-bottom: 0.4rem; }
    .settings-note { margin: 0 0 1rem; font-size: 0.9rem; color: var(--text-secondary); max-width: 36rem; }
    .settings-subheading { margin: 1.5rem 0 0.1rem; font-size: 0.82rem; font-weight: 600; color: var(--text-muted); }
    .settings-group[hidden], .settings-group li[hidden] { display: none; }
    .settings-group { border-bottom: 1px solid var(--border-subtle); }
    .settings-group-head { display: flex; align-items: baseline; justify-content: space-between; gap: 1rem; padding: 0.9rem 0; min-height: 44px; cursor: pointer; list-style: none; }
    .settings-group-head::-webkit-details-marker { display: none; }
    .settings-group-name { font-weight: 600; color: var(--text-primary); }
    .settings-group-name::after { content: " +"; color: var(--text-muted); font-weight: 400; }
    .settings-group[open] .settings-group-name::after { content: " –"; }
    .settings-group-meta { font-size: 0.84rem; color: var(--text-muted); }
    .settings-group .follow-suggest { margin: 0 0 0.75rem; }
    .settings-group .follow-suggest li:last-child { border-bottom: none; }
    .settings-co { display: flex; align-items: baseline; gap: 0.6rem; text-decoration: none; color: var(--text-primary); }
    .settings-co:hover .settings-co-name { text-decoration: underline; text-underline-offset: 2px; }
    .settings-co-ticker { flex: none; width: 3.4rem; font-size: 0.78rem; font-weight: 600; letter-spacing: 0.02em; color: var(--text-muted); }
    .settings-co-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .settings-via { margin-left: auto; font-size: 0.8rem; color: var(--text-muted); }
    .settings-via[hidden] { display: none; }
    .settings-learned { margin: 0.75rem 0 1rem; color: var(--text-primary); max-width: 40rem; }
    .settings-learned:empty { display: none; }
    .settings-toggles { list-style: none; margin: 0; padding: 0; }
    .type-toggle { display: flex; width: 100%; align-items: center; justify-content: space-between; gap: 1rem; padding: 0.8rem 0; border: none; border-bottom: 1px solid var(--border-subtle); background: none; font: inherit; text-align: left; color: var(--text-primary); cursor: pointer; }
    .type-toggle-text { display: flex; flex-direction: column; }
    .type-toggle-count { font-size: 0.8rem; color: var(--text-muted); }
    .switch { position: relative; flex: none; width: 2.6rem; height: 1.55rem; border-radius: var(--radius-full); background: var(--bg-hover); transition: background var(--transition-fast); }
    .switch::after { content: ""; position: absolute; top: 0.18rem; left: 0.18rem; width: 1.19rem; height: 1.19rem; border-radius: 50%; background: var(--bg-base); border: 1px solid var(--border-subtle); transition: transform var(--transition-fast); }
    .type-toggle[aria-pressed="true"] .switch { background: var(--accent); }
    .type-toggle[aria-pressed="true"] .switch::after { transform: translateX(1.05rem); border-color: transparent; }
    .settings-actions { display: flex; flex-wrap: wrap; gap: 0.5rem 1.25rem; align-items: center; }
    .setup-yes { border: none; border-radius: var(--radius-full); padding: 0.45rem 1.1rem; min-height: 36px; font: inherit; font-weight: 600; background: var(--accent); color: var(--on-accent); cursor: pointer; }
    .setup-no { background: none; border: none; min-height: 36px; font: inherit; color: var(--text-secondary); cursor: pointer; }
    /* ---- Presentation polish: brand mark, nav, buttons, page rhythm. Later rules win. ---- */
    .sidebar-brand { display: inline-flex; align-items: center; gap: 0.55rem; }
    .brand-mark { width: 26px; height: 26px; flex: none; }
    .brand-mark rect { fill: var(--text-primary); }
    .brand-mark path { fill: none; stroke: var(--bg-base); stroke-width: 2.4; stroke-linecap: round; stroke-linejoin: round; }
    .app-main { margin: 0 auto; }
    .sidebar-nav { gap: 0.15rem; margin-top: 0.5rem; }
    .nav-link { padding: 0.45rem 0.7rem; margin: 0 -0.7rem; border-radius: 8px; }
    .nav-link:hover { background: var(--bg-hover); }
    .nav-link.active { background: var(--bg-surface-elevated); }
    .nav-link-main { font-size: 1rem; color: var(--text-secondary); }
    .nav-group-label { margin: 1.5rem 0 0.35rem; font-size: 0.72rem; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--text-muted); }
    .nav-link-minor { padding-top: 0.3rem; padding-bottom: 0.3rem; font-size: 0.88rem; }
    .follow-btn { background: transparent; color: var(--text-primary); box-shadow: inset 0 0 0 1px var(--border-card); font-weight: 500; }
    .follow-btn:hover { box-shadow: inset 0 0 0 1px var(--text-primary); }
    .follow-btn[aria-pressed="true"] { background: var(--text-primary); color: var(--bg-base); box-shadow: none; }

    /* Home: a headline that says what the site does, and a map that reads as one block */
    .hero-headline { max-width: 15ch; margin-left: auto; margin-right: auto; font-size: clamp(2.5rem, 5.6vw, 4.75rem); line-height: 1.02; letter-spacing: -0.035em; text-wrap: balance; }
    .hero-sub { max-width: 34rem; margin-left: auto; margin-right: auto; font-size: clamp(1.05rem, 1.6vw, 1.3rem); text-wrap: balance; }
    .home-heat { padding-bottom: 4.5rem; }
    .heat-grid { grid-template-columns: repeat(auto-fill, minmax(104px, 1fr)); gap: 4px; border-radius: 0; overflow: visible; }
    .heat-tile { border-radius: 8px; gap: 0.9rem; padding: 0.75rem 0.85rem; transition: transform 0.12s ease-out; }
    .heat-tile:hover { opacity: 1 !important; transform: translateY(-1px); box-shadow: 0 0 0 2px var(--text-primary); }
    .heat-ticker { font-size: 1.05rem; }
    .heat-move { font-size: 0.86rem; font-variant-numeric: tabular-nums; }
    .heat-folded .heat-mid { display: none; }
    .heat-more-row { grid-column: 1 / -1; display: none; }
    .heat-folded .heat-more-row { display: block; }
    .heat-more { width: 100%; padding: 0.7rem 1rem; border: 1px dashed var(--border-card); border-radius: 8px; background: transparent; color: var(--text-secondary); font: inherit; font-size: 0.95rem; cursor: pointer; }
    .heat-more:hover { color: var(--text-primary); border-color: var(--text-primary); }
    .home-trending { max-width: 1180px; padding: 0 1.5rem; margin-bottom: 1rem; }
    .home-trending .trend-list { grid-template-columns: repeat(auto-fill, minmax(18rem, 1fr)); }
    @media (min-width: 641px) and (max-width: 1024px) {
      .heat-grid { grid-template-columns: repeat(auto-fill, minmax(96px, 1fr)); }
    }
    @media (max-width: 640px) {
      .heat-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 3px; border-radius: 0; }
      .heat-tile { border-radius: 6px; padding: 0.55rem 0.5rem; gap: 0.5rem; }
      .heat-ticker { font-size: 0.92rem; }
      .heat-move { font-size: 0.76rem; }
      .home-trending { padding: 0 1.15rem; }
      .home-heat { padding-bottom: 3rem; }
    }
"""

# ==============================================================================
# RESPONSIVE NAVIGATION MACROS (SIDEBAR + MOBILE HEADER + MOBILE BOTTOM NAV)
# ==============================================================================
NAVIGATION_LAYOUT_HTML = """
<a class="skip-link" href="#main">Skip to the page</a>
<div class="mobile-top-header">
  <a href="index.html" class="sidebar-brand"><svg class="brand-mark" viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="8"/><path d="M6 19h6l3-9 3 13 2-4h6"/></svg><span class="brand-title">StockPulse</span></a>
  <div class="mobile-header-right">
    <button class="mobile-action-btn" data-click="focusMobileSearch" aria-label="Search">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
    </button>
    <button class="mobile-hamburger-btn" data-click="toggleMobileNav" aria-label="Toggle navigation drawer">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><line x1="3" y1="8" x2="21" y2="8"/><line x1="3" y1="16" x2="21" y2="16"/></svg>
    </button>
  </div>
</div>

<div class="mobile-drawer-backdrop" id="mobileBackdrop" data-click="closeMobileNav"></div>

<aside class="app-sidebar" id="appSidebar">
  <div class="sidebar-head">
    <a href="index.html" class="sidebar-brand"><svg class="brand-mark" viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="8"/><path d="M6 19h6l3-9 3 13 2-4h6"/></svg><span class="brand-title">StockPulse</span></a>
    <button class="sidebar-close-btn" data-click="closeMobileNav" aria-label="Close navigation">&times;</button>
  </div>

  <nav class="sidebar-nav" aria-label="Pages">
    <a href="index.html" class="nav-link nav-link-main {% if active_page == 'home' %}active{% endif %}" data-click="closeMobileNav"><span class="nav-text">Home</span></a>
    <a href="portfolio.html" class="nav-link nav-link-main {% if active_page == 'portfolio' %}active{% endif %}" data-click="closeMobileNav"><span class="nav-text">Portfolio</span></a>
    <a href="moves.html" class="nav-link nav-link-main {% if active_page == 'moves' %}active{% endif %}" data-click="closeMobileNav"><span class="nav-text">Moves</span></a>
    <a href="company.html" class="nav-link nav-link-main {% if active_page == 'company' %}active{% endif %}" data-click="closeMobileNav"><span class="nav-text">Companies</span></a>
    <a href="news.html" class="nav-link nav-link-main {% if active_page == 'news' %}active{% endif %}" data-click="closeMobileNav"><span class="nav-text">Feed</span></a>
    <p class="nav-group-label">More</p>
    <a href="calendar.html" class="nav-link nav-link-minor {% if active_page == 'calendar' %}active{% endif %}" data-click="closeMobileNav"><span class="nav-text">Calendar</span></a>
    <a href="economic.html" class="nav-link nav-link-minor {% if active_page == 'economic' %}active{% endif %}" data-click="closeMobileNav"><span class="nav-text">Economy</span></a>
    <a href="analytics.html" class="nav-link nav-link-minor {% if active_page == 'analytics' %}active{% endif %}" data-click="closeMobileNav"><span class="nav-text">Analytics</span></a>
    <a href="settings.html" class="nav-link nav-link-minor nav-link-feed {% if active_page == 'settings' %}active{% endif %}" data-click="closeMobileNav"><span class="nav-text">Your feed</span></a>
  </nav>

  <div class="sidebar-footer">
    {% if not latest_run %}
    <div>No updates yet</div>
    {% elif latest_run.status != 'HEALTHY' %}
    <div class="sidebar-status-alert">Last update had problems</div>
    {% endif %}
    <div>Updated <time datetime="{{ generated_iso }}" data-local-time>{{ generated_at }} UTC</time></div>
    <button class="theme-toggle" id="themeToggle" type="button" data-click="cycleTheme">Dark mode</button>
    <a class="sidebar-about{% if active_page == 'about' %} active{% endif %}" href="about.html" data-click="closeMobileNav">About</a>
  </div>
</aside>

<nav class="mobile-bottom-nav" aria-label="Pages">
  <a href="index.html" class="mobile-tab-link {% if active_page == 'home' %}active{% endif %}">Home</a>
  <a href="portfolio.html" class="mobile-tab-link {% if active_page == 'portfolio' %}active{% endif %}">Portfolio</a>
  <a href="moves.html" class="mobile-tab-link {% if active_page == 'moves' %}active{% endif %}">Moves</a>
  <a href="company.html" class="mobile-tab-link {% if active_page == 'company' %}active{% endif %}">Companies</a>
  <a href="news.html" class="mobile-tab-link {% if active_page == 'news' %}active{% endif %}">Feed</a>
</nav>
"""

THEME_BOOT_JS = "try{var t=localStorage.getItem('stockpulse_theme');if(t==='light'||t==='dark')document.documentElement.dataset.theme=t;}catch(e){}"

# JavaScript for Mobile Drawer, Unified Search & Header Actions
SHARED_MOBILE_JS = """
// The Content-Security-Policy bans inline handlers, so elements name an action and this table
// runs it. Only what's listed here can be triggered from markup.
const PAGE_ACTIONS = {
  click: {
    clearFeedFilters: () => clearFeedFilters(),
    clearRecentlyViewed: () => clearRecentlyViewed(),
    copySetupLink: el => copySetupLink(el),
    acceptSetupLink: () => acceptSetupLink(),
    dismissSetupLink: () => dismissSetupLink(),
    closeMobileNav: () => closeMobileNav(),
    cycleTheme: () => cycleTheme(),
    showMoreMoves: () => showMoreMoves(),
    filterCalendar: el => filterCalendar(el.dataset.val, el),
    addToCalendar: el => addToCalendar(el),
    setCompanyTab: el => setCompanyTab(el),
    showAllCompanyStories: el => showAllCompanyStories(el),
    filterEconomicBySector: el => filterEconomicBySector(el.dataset.sector, el),
    focusMobileSearch: () => focusMobileSearch(),
    selectFeedTicker: el => selectFeedTicker(el.dataset.ticker),
    setCategoryFilter: el => setCategoryFilter(el.dataset.val, el),
    setFeedKind: el => setFeedKind(el.dataset.kind, el),
    setFeedSectorFilter: el => setFeedSectorFilter(el.dataset.sector, el),
    setSourceFilter: el => setSourceFilter(el.dataset.val, el),
    sortRows: el => sortRows(el.dataset.sort),
    toggleFeedTickerDropdown: () => toggleFeedTickerDropdown(),
    toggleFollow: el => toggleFollow(el.dataset.ticker),
    toggleLearning: () => toggleLearning(),
    forgetReading: () => forgetReading(),
    toggleSector: el => toggleSector(el.dataset.sectorToggle),
    toggleStoryType: el => toggleStoryType(el.dataset.typeToggle),
    resetFeed: () => resetFeed(),
    pickSector: el => pickSector(el),
    finishPicker: () => finishPicker(),
    unfoldHeat: el => { el.closest('.heat-grid')?.classList.remove('heat-folded'); },
    skipPicker: () => skipPicker(),
    setView: el => setView(el.dataset.view),
    toggleMobileNav: () => toggleMobileNav(),
  },
  input: {
    filterCompanyStrip: el => filterCompanyStrip(el.value),
    filterFeedTickerDropdown: el => filterFeedTickerDropdown(el.value),
    filterItems: () => filterItems(),
    filterSettingsCompanies: el => filterSettingsCompanies(el.value),
    searchCompanyFeed: el => searchCompanyFeed(el.dataset.ticker),
  },
  change: {
    filterEconomicByTicker: el => filterEconomicByTicker(el.value),
    renderComparativePerformanceChart: el => renderComparativePerformanceChart(el.value),
    sortCompanies: el => sortCompanies(el.value),
  },
};

Object.keys(PAGE_ACTIONS).forEach(type => {
  document.addEventListener(type, event => {
    const el = event.target.closest && event.target.closest(`[data-${type}]`);
    if (!el) return;
    const action = PAGE_ACTIONS[type][el.dataset[type]];
    if (typeof action === 'function') action(el, event);
  });
});

// Everything inserted through innerHTML goes through these two.
function escapeHtml(value) {
  return String(value === null || value === undefined ? '' : value).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
}

function safeHref(value) {
  const url = String(value || '');
  return /^https?:\\/\\//i.test(url) ? escapeHtml(url) : '#';
}

// Same rule as figures() on the server: money and percentages in bold, after escaping.
const FIGURES = /(?:US)?[$€£]\\s?\\d(?:[\\d,.]*\\d)?(?:\\s?(?:million|billion|trillion|bn)\\b)?|[+\\-−]?\\d[\\d,.]*\\s?(?:%|percent\\b)|\\b\\d[\\d,.]*\\s(?:million|billion|trillion)\\b/gi;
function figuresHtml(text) {
  return escapeHtml(text).replace(FIGURES, m => `<strong class="fig">${m}</strong>`);
}

// Canvas charts can't read CSS variables, so resolve them to real colors first.
function cssColor(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

// Canvas charts can't inherit the page font either.
const CHART_FONT = "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif";

// The collector's labels are written for analysts; these say the same thing plainly.
const ASSESSMENT_WORDS = {
  'Strong Outperformance vs Peers': 'Well ahead of peers',
  'Moderate Outperformance': 'Slightly ahead of peers',
  'In-Line with Competitors': 'In line with peers',
  'Moderate Underperformance': 'Slightly behind peers',
  'Lagging Peer Group': 'Well behind peers',
};

function plainAssessment(label) {
  return ASSESSMENT_WORDS[label] || label;
}

// "2026-09-01" or "09-01" becomes "Sep 1".
function shortDay(value) {
  const m = /(\\d{2})-(\\d{2})$/.exec(String(value || ''));
  if (!m) return String(value || '');
  return new Date(2000, Number(m[1]) - 1, Number(m[2])).toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
}

function currentTheme() {
  return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
}

function labelThemeToggle() {
  const btn = document.getElementById('themeToggle');
  if (btn) btn.textContent = currentTheme() === 'light' ? 'Dark mode' : 'Light mode';
}

function cycleTheme() {
  const next = currentTheme() === 'light' ? 'dark' : 'light';
  if (next === 'light') delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = next;
  try {
    localStorage.setItem('stockpulse_theme', next);
  } catch (e) { /* storage may be blocked; the choice just won't persist */ }
  labelThemeToggle();
  document.dispatchEvent(new Event('themechange'));
}

document.addEventListener('DOMContentLoaded', labelThemeToggle);

function toggleMobileNav() {
  const sidebar = document.getElementById('appSidebar');
  const backdrop = document.getElementById('mobileBackdrop');
  if (sidebar && backdrop) {
    const isOpen = sidebar.classList.contains('mobile-open');
    if (isOpen) {
      closeMobileNav();
    } else {
      sidebar.classList.add('mobile-open');
      backdrop.classList.add('active');
      document.body.style.overflow = 'hidden';
    }
  }
}

function closeMobileNav() {
  const sidebar = document.getElementById('appSidebar');
  const backdrop = document.getElementById('mobileBackdrop');
  if (sidebar) sidebar.classList.remove('mobile-open');
  if (backdrop) backdrop.classList.remove('active');
  document.body.style.overflow = '';
}

function focusMobileSearch() {
  const input = document.getElementById('globalSearchInput') || document.getElementById('companyStripFilter') || document.getElementById('searchInput');
  if (input) {
    input.scrollIntoView({ behavior: 'smooth', block: 'center' });
    setTimeout(() => {
      input.focus();
      if (typeof openSearchDropdown === 'function') openSearchDropdown();
    }, 200);
  } else {
    window.location.href = 'index.html#globalSearchBox';
  }
}

// ⌘K / Ctrl+K opens the command palette (pipeline/quick_ui.js), on every page.
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    closeMobileNav();
    if (typeof closeSearchDropdown === 'function') closeSearchDropdown();
  }
});

// ---- Dates that stay right between updates -------------------------------------------------
// The site is built once a day, so "Today", "In 3 days" and things that are over are worked out
// again here, from the reader's own clock. The words match _relative_day in render.py.
function todayKey() {
  const t = new Date();
  return `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, '0')}-${String(t.getDate()).padStart(2, '0')}`;
}

function daysFromToday(iso) {
  const [y, m, d] = String(iso || '').slice(0, 10).split('-').map(Number);
  if (!y || !m || !d) return NaN;
  const t = new Date();
  return Math.round((Date.UTC(y, m - 1, d) - Date.UTC(t.getFullYear(), t.getMonth(), t.getDate())) / 86400000);
}

function relativeDay(iso) {
  const days = daysFromToday(iso);
  if (Number.isNaN(days)) return '';
  if (days === 0) return 'Today';
  if (days === 1) return 'Tomorrow';
  if (days === -1) return 'Yesterday';
  if (days > 1 && days < 14) return `In ${days} days`;
  if (days >= 14) return days < 60 ? `In ${Math.round(days / 7)} weeks` : `In about ${Math.round(days / 30)} months`;
  return `${-days} days ago`;
}

function refreshDates() {
  document.querySelectorAll('[data-rel-date]').forEach(el => {
    const text = relativeDay(el.dataset.relDate);
    if (text) el.textContent = 'relLower' in el.dataset ? text.toLowerCase() : text;
  });
  // A dated item is over once its day has ended where the reader is.
  document.querySelectorAll('[data-until]').forEach(el => { if (daysFromToday(el.dataset.until) < 0) el.hidden = true; });
  document.querySelectorAll('time[data-local-time]').forEach(el => {
    const when = new Date(el.getAttribute('datetime'));
    if (Number.isNaN(when.getTime())) return;
    el.textContent = when.toLocaleString(undefined, { month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' });
    el.title = 'Your local time';
  });
}
document.addEventListener('DOMContentLoaded', refreshDates);

// ---- Learning from what you read ------------------------------------------------------------
// Which stories someone opens and which company pages they visit stay in this browser
// (localStorage), for 90 days at most. They only reorder For you and suggest companies to
// follow: nothing is sent anywhere, the setup link doesn't carry them, Everything ignores them,
// and Your feed can switch this off or forget it all.
const READING_KEY = 'stockpulse_reading';
const READING_MAX = 400;
const READING_DAYS = 90;
const READING_HALF_LIFE_DAYS = 30;
const READING_MIN_EVENTS = 3;

function readReading() {
  let raw = {};
  try { raw = JSON.parse(localStorage.getItem(READING_KEY) || '{}') || {}; } catch (e) { raw = {}; }
  const cutoff = Date.now() / 1000 - READING_DAYS * 86400;
  const events = (Array.isArray(raw.events) ? raw.events : [])
    .filter(e => Array.isArray(e) && Number.isFinite(e[0]) && e[0] > cutoff && KNOWN_SYMBOLS.has(e[1])
      && (e[2] === 'page' || Object.prototype.hasOwnProperty.call(STORY_TYPES, e[2])))
    .map(e => [e[0], e[1], e[2]])
    .slice(-READING_MAX);
  return { on: raw.on !== false, events };
}

let readingMemory = null;
function readingState() {
  if (!readingMemory) readingMemory = readReading();
  return readingMemory;
}

function writeReading(state) {
  readingMemory = { on: state.on !== false, events: state.events.slice(-READING_MAX) };
  try { localStorage.setItem(READING_KEY, JSON.stringify(readingMemory)); } catch (e) { /* blocked storage: this page only */ }
  document.dispatchEvent(new Event('readingchange'));
}

// kind is a story type (news, results, ...) or 'page' for a visit to the company's page.
function noteRead(symbol, kind) {
  const state = readingState();
  const sym = String(symbol || '').toUpperCase();
  if (!state.on || !KNOWN_SYMBOLS.has(sym)) return;
  if (kind !== 'page' && !Object.prototype.hasOwnProperty.call(STORY_TYPES, kind)) return;
  const now = Math.floor(Date.now() / 1000);
  const last = state.events[state.events.length - 1];
  if (last && last[1] === sym && last[2] === kind && now - last[0] < 600) return;  // a reload or double click
  writeReading({ on: true, events: [...state.events, [now, sym, kind]] });
}

function toggleLearning() {
  const state = readingState();
  writeReading({ on: !state.on, events: state.events });
}

function forgetReadingNow() {
  writeReading({ on: readingState().on, events: [] });
}

function forgetReading() {
  if (window.confirm('Forget every story and company page this browser has noted?')) forgetReadingNow();
}

// Recent reads count more: each one's weight halves every 30 days. A company page counts half.
function readingInterests() {
  const state = readingState();
  const tickers = new Map();
  const types = new Map();
  const counts = new Map();
  if (!state.on || state.events.length < READING_MIN_EVENTS) return { tickers, types, counts, active: false };
  const now = Date.now() / 1000;
  state.events.forEach(([t, sym, kind]) => {
    const weight = Math.pow(0.5, (now - t) / (READING_HALF_LIFE_DAYS * 86400)) * (kind === 'page' ? 0.5 : 1);
    tickers.set(sym, (tickers.get(sym) || 0) + weight);
    counts.set(sym, (counts.get(sym) || 0) + 1);
    if (kind !== 'page') types.set(kind, (types.get(kind) || 0) + weight);
  });
  return { tickers, types, counts, active: true };
}

// A function that says how far up a story moves in For you, and whether it moved for its company.
// At most 1.5 for the company read most and 0.5 for the kind of story read most, against
// importance scores that run from 0 to 10, so reading nudges the order rather than replacing it.
function readingRanker() {
  const { tickers, types, counts, active } = readingInterests();
  if (!active) return () => ({ boost: 0, often: false });
  const topTicker = Math.max(...tickers.values());
  const typeTotal = [...types.values()].reduce((a, b) => a + b, 0);
  const topType = typeTotal ? Math.max(...types.values()) : 0;
  return (ticker, type) => {
    const t = tickers.get(ticker) || 0;
    const boost = 1.5 * (t / topTicker) + (topType ? 0.5 * ((types.get(type) || 0) / topType) : 0);
    return { boost, often: (counts.get(ticker) || 0) >= READING_MIN_EVENTS && t >= topTicker / 3 };
  };
}

// The followed reason, plus a note when reading moved the story up.
function forYouReason(ticker, related, often) {
  const reason = followReason(ticker, related);
  return reason && often ? `${reason} · you often read ${ticker}` : reason;
}

// Companies read about but not followed, most read first.
function readButNotFollowed(follows, limit) {
  const { counts, active } = readingInterests();
  if (!active) return [];
  return [...counts.entries()]
    .filter(([sym, n]) => n >= READING_MIN_EVENTS && !follows.has(sym))
    .sort((a, b) => b[1] - a[1])
    .slice(0, limit)
    .map(([symbol, n]) => ({ symbol, reason: `You’ve read about ${symbol} ${n} times` }));
}

function readingSummary() {
  const state = readingState();
  const { tickers, types } = readingInterests();
  const top = [...tickers.entries()].sort((a, b) => b[1] - a[1]).slice(0, 3).map(([sym]) => sym);
  const kinds = [...types.entries()].sort((a, b) => b[1] - a[1]).slice(0, 2).map(([k]) => STORY_TYPES[k].toLowerCase());
  const noted = plural(state.events.length, 'story or page', 'stories and pages');
  if (!state.on) return { status: 'Off', detail: state.events.length ? `Paused. ${noted} from before are kept but not used.` : 'Off. Nothing is noted.' };
  if (!top.length) {
    return { status: `On · ${noted} noted`, detail: `Open a few stories and For you will start to lean toward them. It needs ${READING_MIN_EVENTS} to begin.` };
  }
  const names = top.length > 1 ? `${top.slice(0, -1).join(', ')} and ${top[top.length - 1]}` : top[0];
  return {
    status: `On · ${noted} noted in the last ${READING_DAYS} days`,
    detail: `You read most about ${names}${kinds.length ? `, mostly ${kinds.join(', then ')}` : ''}. Stories like these move up in For you.`,
  };
}

// Opening a story's link, in this tab or a new one, counts as reading it.
function noteStoryClick(e) {
  const link = e.target.closest && e.target.closest('a[href^="http"]');
  const story = link && link.closest('[data-ticker][data-source][data-category]');
  if (story) noteRead(story.dataset.ticker, storyType(story.dataset.source, story.dataset.category));
}
document.addEventListener('click', noteStoryClick, true);
document.addEventListener('auxclick', noteStoryClick, true);
window.addEventListener('storage', e => {
  if (e.key !== READING_KEY) return;
  readingMemory = null;
  document.dispatchEvent(new Event('readingchange'));
});

// ---- Following ------------------------------------------------------------------------------
// What someone follows (companies and whole sectors), which story types they hide from For you,
// and the view they last chose live in this browser only (localStorage). Nothing is sent anywhere.
// A setup link carries them to another device.
const KNOWN_SYMBOLS = new Set({{ watchlist_companies|map(attribute='symbol')|list|tojson }});
const COMPANY_SECTOR = {{ company_sectors|tojson }};
const KNOWN_SECTORS = new Set(Object.values(COMPANY_SECTOR));
const COMPANY_NAMES = {{ company_names|tojson }};

// Each company has its own page (company-nvda.html). Anything not on the watchlist goes to the
// directory, which says so, rather than to a page that doesn't exist.
function companyHref(symbol) {
  const sym = String(symbol || '').toUpperCase();
  return KNOWN_SYMBOLS.has(sym)
    ? 'company-' + sym.toLowerCase().replace(/[^a-z0-9-]/g, '-') + '.html'
    : 'company.html?ticker=' + encodeURIComponent(sym);
}
const STORY_TYPES = {{ story_type_labels|tojson }};
const FOLLOW_KEY = 'stockpulse_follow';

// Which of the five kinds a story is, from where it came from and what it's about.
function storyType(source, category) {
  if (category === 'Insider Transactions') return 'insider';
  if (category === 'Earnings & Financials') return 'results';
  if (source === 'sec_edgar') return 'filings';
  if (source === 'company_ir') return 'releases';
  return 'news';
}

function cleanList(value, allowed, upper) {
  if (!Array.isArray(value)) return [];
  return [...new Set(value.map(v => (upper ? String(v).toUpperCase() : String(v))).filter(v => allowed(v)))];
}

let storedAnything = false;
function readFollowState() {
  let raw = {};
  storedAnything = false;
  try {
    const text = localStorage.getItem(FOLLOW_KEY);
    storedAnything = text !== null;
    raw = JSON.parse(text || '{}') || {};
  } catch (e) { raw = {}; }
  return {
    symbols: cleanList(raw.symbols, v => KNOWN_SYMBOLS.has(v), true),
    sectors: cleanList(raw.sectors, v => KNOWN_SECTORS.has(v), false),
    hide: cleanList(raw.hide, v => Object.prototype.hasOwnProperty.call(STORY_TYPES, v), false),
    view: raw.view === 'foryou' || raw.view === 'all' ? raw.view : '',
    onboarded: raw.onboarded === true,
  };
}

function writeFollowState(state) {
  const clean = { symbols: state.symbols, sectors: state.sectors, hide: state.hide, view: state.view, onboarded: state.onboarded };
  try {
    localStorage.setItem(FOLLOW_KEY, JSON.stringify(clean));
    storedAnything = true;
  } catch (e) { /* storage may be blocked; the choices then last for this page only */ }
  followMemory = clean;
  document.dispatchEvent(new Event('followchange'));
}

let followMemory = null;
function followState() {
  if (!followMemory) followMemory = readFollowState();
  return followMemory;
}

function followsAnything() {
  const state = followState();
  return state.symbols.length > 0 || state.sectors.length > 0;
}

// Companies followed directly, plus every company in a followed sector.
function followedSet() {
  const state = followState();
  const set = new Set(state.symbols);
  Object.keys(COMPANY_SECTOR).forEach(sym => { if (state.sectors.includes(COMPANY_SECTOR[sym])) set.add(sym); });
  return set;
}

function hiddenTypes() {
  return new Set(followState().hide);
}

// In words, why a story is in For you; '' if it doesn't belong there.
function followReason(ticker, related) {
  const state = followState();
  if (state.symbols.includes(ticker)) return `You follow ${ticker}`;
  if (state.sectors.includes(COMPANY_SECTOR[ticker])) return `In ${COMPANY_SECTOR[ticker]}, which you follow`;
  const follows = followedSet();
  const linked = (related || []).filter(t => t !== ticker && follows.has(t));
  return linked.length ? `Mentions ${linked.slice(0, 2).join(' and ')}, which you follow` : '';
}

// With nothing followed there is nothing "for you" yet, so everything shows.
function currentView() {
  const state = followState();
  if (state.view) return state.view;
  return followsAnything() ? 'foryou' : 'all';
}

function updateFollowState(change) {
  writeFollowState({ ...followState(), onboarded: true, ...change });
}

function setView(view) {
  if (view === 'foryou' || view === 'all') updateFollowState({ view });
}

function toggleIn(list, value) {
  return list.includes(value) ? list.filter(v => v !== value) : [...list, value];
}

function toggleFollow(symbol) {
  const sym = String(symbol || '').toUpperCase();
  if (KNOWN_SYMBOLS.has(sym)) updateFollowState({ symbols: toggleIn(followState().symbols, sym) });
}

function toggleSector(sector) {
  if (KNOWN_SECTORS.has(sector)) updateFollowState({ sectors: toggleIn(followState().sectors, sector) });
}

function toggleStoryType(type) {
  if (Object.prototype.hasOwnProperty.call(STORY_TYPES, type)) updateFollowState({ hide: toggleIn(followState().hide, type) });
}

function resetFeed() {
  if (!window.confirm('Unfollow everything, forget what you read and reset your feed settings?')) return;
  try { localStorage.removeItem(FOLLOW_KEY); } catch (e) { /* nothing stored */ }
  followMemory = null;
  forgetReadingNow();
  document.dispatchEvent(new Event('followchange'));
}

function plural(n, one, many) {
  return `${n} ${n === 1 ? one : many}`;
}

function followSummary() {
  const state = followState();
  const parts = [];
  if (state.symbols.length) parts.push(plural(state.symbols.length, 'company', 'companies'));
  if (state.sectors.length) parts.push(plural(state.sectors.length, 'sector', 'sectors'));
  return parts.length ? `Following ${parts.join(' and ')}` : 'Not following anything yet';
}

function syncFollowUi() {
  const state = followState();
  const direct = new Set(state.symbols);
  document.querySelectorAll('.follow-btn[data-ticker]').forEach(btn => {
    const on = direct.has(btn.dataset.ticker);
    btn.setAttribute('aria-pressed', String(on));
    btn.textContent = on ? 'Following' : 'Follow';
  });
  const follows = followedSet();
  document.querySelectorAll('[data-follow-mark]').forEach(el => {
    el.classList.toggle('is-followed', follows.has(el.dataset.followMark));
  });
  document.querySelectorAll('[data-sector-toggle]').forEach(btn => {
    btn.setAttribute('aria-pressed', String(state.sectors.includes(btn.dataset.sectorToggle)));
  });
  document.querySelectorAll('[data-type-toggle]').forEach(btn => {
    btn.setAttribute('aria-pressed', String(!state.hide.includes(btn.dataset.typeToggle)));
  });
  const view = currentView();
  document.querySelectorAll('.view-tab[data-view]').forEach(tab => {
    const on = tab.dataset.view === view;
    tab.classList.toggle('active', on);
    tab.setAttribute('aria-selected', String(on));
  });
  document.querySelectorAll('[data-follow-count]').forEach(el => { el.textContent = followSummary(); });
}

function setupLinkUrl() {
  const state = followState();
  const base = new URL('index.html', window.location.href);
  const parts = ['follow=' + state.symbols.map(encodeURIComponent).join(',')];
  if (state.sectors.length) parts.push('sectors=' + state.sectors.map(encodeURIComponent).join(','));
  if (state.hide.length) parts.push('hide=' + state.hide.join(','));
  base.hash = parts.join('&');
  return base.href;
}

function copySetupLink(btn) {
  const url = setupLinkUrl();
  const done = text => {
    if (!btn) return;
    const before = btn.dataset.label || btn.textContent;
    btn.dataset.label = before;
    btn.textContent = text;
    setTimeout(() => { btn.textContent = before; }, 2400);
  };
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(url).then(() => done('Link copied'), () => window.prompt('Copy this link:', url));
  } else {
    window.prompt('Copy this link:', url);
  }
}

// A setup link (index.html#follow=NVDA,AAPL&sectors=Energy&hide=insider) asks before it replaces anything.
let pendingSetup = null;
function readSetupLink() {
  const hash = window.location.hash || '';
  if (!/^#follow=[A-Za-z0-9.,%&=-]*$/.test(hash)) return null;
  const fields = {};
  hash.slice(1).split('&').forEach(pair => {
    const at = pair.indexOf('=');
    if (at > 0) {
      try { fields[pair.slice(0, at)] = decodeURIComponent(pair.slice(at + 1)).split(','); } catch (e) { /* bad escape */ }
    }
  });
  return {
    symbols: cleanList((fields.follow || []).map(v => v.trim()), v => KNOWN_SYMBOLS.has(v), true),
    sectors: cleanList(fields.sectors || [], v => KNOWN_SECTORS.has(v), false),
    hide: cleanList(fields.hide || [], v => Object.prototype.hasOwnProperty.call(STORY_TYPES, v), false),
  };
}

function clearSetupHash() {
  try {
    history.replaceState(null, '', window.location.pathname + window.location.search);
  } catch (e) { window.location.hash = ''; }
}

function acceptSetupLink() {
  if (pendingSetup) {
    const any = pendingSetup.symbols.length || pendingSetup.sectors.length;
    writeFollowState({ ...pendingSetup, view: any ? 'foryou' : 'all', onboarded: true });
  }
  dismissSetupLink();
}

function dismissSetupLink() {
  pendingSetup = null;
  document.getElementById('setupLinkBanner')?.remove();
  clearSetupHash();
}

function sameList(a, b) {
  return a.length === b.length && a.every(v => b.includes(v));
}

function offerSetupLink() {
  const setup = readSetupLink();
  if (!setup) return;
  const current = followState();
  if (sameList(setup.symbols, current.symbols) && sameList(setup.sectors, current.sectors) && sameList(setup.hide, current.hide)) {
    clearSetupHash();
    return;
  }
  pendingSetup = setup;
  const main = document.querySelector('.app-main');
  if (!main) return;
  const what = [];
  if (setup.symbols.length) what.push(setup.symbols.join(', '));
  if (setup.sectors.length) what.push(`the ${setup.sectors.join(', ')} ${setup.sectors.length === 1 ? 'sector' : 'sectors'}`);
  const bar = document.createElement('div');
  bar.className = 'setup-banner';
  bar.id = 'setupLinkBanner';
  bar.setAttribute('role', 'region');
  bar.setAttribute('aria-label', 'Use a setup link');
  const text = document.createElement('p');
  text.textContent = what.length
    ? `Use this setup? It follows ${what.join(' and ')}${followsAnything() ? ', and replaces what you follow now' : ''}.`
    : 'This setup link follows nothing.';
  const yes = document.createElement('button');
  yes.type = 'button';
  yes.className = 'setup-yes';
  yes.dataset.click = 'acceptSetupLink';
  yes.textContent = 'Use it';
  const no = document.createElement('button');
  no.type = 'button';
  no.className = 'setup-no';
  no.dataset.click = 'dismissSetupLink';
  no.textContent = 'No thanks';
  bar.append(text, yes, no);
  main.prepend(bar);
}

// Moves followed entries to the top of their list, keeping the original order otherwise.
function followedFirst(list, itemSelector, symbolOf) {
  if (!list) return;
  const follows = followedSet();
  const items = [...list.querySelectorAll(':scope > ' + itemSelector)];
  items.forEach((el, i) => { if (!el.dataset.order) el.dataset.order = String(i); });
  items
    .sort((a, b) => (Number(follows.has(symbolOf(b))) - Number(follows.has(symbolOf(a)))) || (Number(a.dataset.order) - Number(b.dataset.order)))
    .forEach(el => list.append(el));
}

document.addEventListener('followchange', syncFollowUi);
document.addEventListener('DOMContentLoaded', () => { syncFollowUi(); offerSetupLink(); });
// Another tab changed the follows: pick that up here too.
window.addEventListener('storage', e => {
  if (e.key !== FOLLOW_KEY) return;
  followMemory = null;
  document.dispatchEvent(new Event('followchange'));
});
"""


# The command palette, keyboard shortcuts, Send to and the Home digest (pipeline/quick.py) are on every page.
SHARED_CSS += QUICK_CSS
SHARED_MOBILE_JS += QUICK_JS

# Your portfolio (site/portfolio.html) is put together in pipeline/portfolio_page.py from these shared pieces.
PORTFOLIO_TEMPLATE = build_portfolio_template(SHARED_CSS, NAVIGATION_LAYOUT_HTML, SHARED_MOBILE_JS, THEME_BOOT_JS)
COMPARE_TEMPLATE = build_compare_template(SHARED_CSS, NAVIGATION_LAYOUT_HTML, SHARED_MOBILE_JS, THEME_BOOT_JS)


# ==============================================================================
# 1. HOME / OVERVIEW TEMPLATE (site/index.html)
# ==============================================================================
INDEX_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0">
  <meta name="description" content="Search your watchlist and see the top stories, upcoming events and the economy.">
  <title>StockPulse: keeping you informed</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%231d1d1f'/%3E%3Cpath d='M6 19h6l3-9 3 13 2-4h6' fill='none' stroke='%23ffffff' stroke-width='2'/%3E%3C/svg%3E">
  <link rel="manifest" href="/manifest.webmanifest">
  <link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">
  <meta name="theme-color" content="#1d1d1f">
  <script>""" + THEME_BOOT_JS + """</script>
  <style>
""" + SHARED_CSS + """
  </style>
</head>
<body class="page-home">
  <div class="app-layout">
    """ + NAVIGATION_LAYOUT_HTML + """

    <main class="app-main" id="main" tabindex="-1">
      <section class="orbit-hero" id="orbitHero" aria-label="Search your watchlist">
        <canvas class="orbit-dust" id="orbitDust" aria-hidden="true"></canvas>

        <div class="view-tabs hero-tabs" role="tablist" aria-label="Which stories to show">
          <button class="view-tab" id="viewTabForYou" role="tab" type="button" data-view="foryou" data-click="setView" aria-selected="false">For you</button>
          <button class="view-tab active" id="viewTabAll" role="tab" type="button" data-view="all" data-click="setView" aria-selected="true">Everything</button>
        </div>

        <div class="hero-copy">
          <h1 class="hero-headline">Follow companies through what they publish.</h1>
          <p class="hero-sub" id="heroSub" data-default="Filings, results and news for {{ watchlist_companies|length }} large US companies, every figure checked against its source.">Filings, results and news for {{ watchlist_companies|length }} large US companies, every figure checked against its source.</p>
          <p class="hero-since" id="heroSince" hidden></p>
          <a class="hero-portfolio" href="portfolio.html">Your portfolio: see what you’re invested in</a>
        </div>

        <div class="hero-orbit-stage orbit-static" id="heroOrbitStage">
          <div class="search-wrapper" id="heroSearchWrapper">
            <div class="search-box" id="globalSearchBox">
              <span class="search-icon-wrap">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
              </span>
              <input type="text" id="globalSearchInput" class="search-input" aria-label="Search companies, stories and tickers" placeholder="Search a company or ticker" autocomplete="off" spellcheck="false">
              <span class="search-shortcut">⌘K</span>
            </div>

            <div class="search-dropdown" id="searchDropdown">
              <div id="defaultDropdownContent">
                <div class="dropdown-tabs-grid">
                  <a href="news.html" class="dropdown-tab-card"><span class="dropdown-tab-title">Feed</span><span class="dropdown-tab-sub">{{ stats.total }} stories</span></a>
                  <a href="calendar.html" class="dropdown-tab-card"><span class="dropdown-tab-title">Calendar</span><span class="dropdown-tab-sub">{{ calendar_events|length }} events</span></a>
                  <a href="economic.html" class="dropdown-tab-card"><span class="dropdown-tab-title">Economy</span><span class="dropdown-tab-sub">{{ economic_indicators|length }} indicators</span></a>
                  <a href="company.html" class="dropdown-tab-card"><span class="dropdown-tab-title">Companies</span><span class="dropdown-tab-sub">{{ watchlist_companies|length }} on the watchlist</span></a>
                </div>
              </div>
              <div id="liveSearchResults" hidden></div>
            </div>
          </div>

          <ul class="orbit-ring" id="orbitRing" aria-label="Companies with the biggest stories">
            {% for co in orbit_companies %}
            <li class="orbit-slot" data-symbol="{{ co.symbol }}" data-name="{{ co.name }}"{% if loop.index > 12 %} hidden{% endif %}>
              <a class="orbit-chip" href="{{ company_url(co.symbol) }}" draggable="false">
                <span class="orbit-ticker">{{ co.symbol }}</span>
                <span class="orbit-name">{{ co.name }}</span>
                {% if co.move_pct is not none %}
                <svg class="orbit-spark {{ 'is-up' if co.move_pct >= 0 else 'is-down' }}" viewBox="0 0 100 28" preserveAspectRatio="none" aria-hidden="true"><polyline points="{{ co.spark }}"/></svg>
                <span class="orbit-move {{ 'tone-up' if co.move_pct >= 0 else 'tone-down' }}">{{ "%+.1f"|format(co.move_pct) }}%</span>
                {% else %}
                <span class="orbit-fact">{% if co.top_score is not none %}<span class="orbit-dot{% if co.top_score >= 7 %} is-high{% endif %}" title="Top story score {{ co.top_score }}"></span>{% if co.new_count %}{{ co.new_count }} new {{ 'story' if co.new_count == 1 else 'stories' }}{% else %}Top story {{ co.top_score }}{% endif %}{% else %}No stories yet{% endif %}</span>
                {% endif %}
              </a>
            </li>
            {% endfor %}
          </ul>
        </div>

        {% if watchlist_moves %}<p class="orbit-note">Price change over the last 3 months</p>{% endif %}
        <a class="orbit-browse" href="company.html">Browse all {{ watchlist_companies|length }} companies</a>
      </section>

      <section class="picker" id="welcomePicker" aria-labelledby="pickerTitle" hidden>
        <h2 class="picker-title" id="pickerTitle">What do you care about?</h2>
        <p class="picker-sub">Pick a few sectors and their stories gather under For you. You can change this any time.</p>
        <div class="picker-chips">
          {% for sec in sector_directory %}
          <button class="chip" type="button" data-click="pickSector" data-sector="{{ sec.name }}" aria-pressed="false">{{ sec.name }} <span class="chip-count">{{ sec.count }}</span></button>
          {% endfor %}
        </div>
        <div class="picker-actions">
          <button class="setup-yes" type="button" id="pickerDone" data-click="finishPicker" disabled>Show my stories</button>
          <button class="setup-no" type="button" data-click="skipPicker">Show me everything</button>
          <a class="picker-more" href="settings.html">Pick companies instead</a>
        </div>
      </section>


      {% if watchlist_moves %}
      {% set risers = watchlist_moves|selectattr('move_pct', 'gt', 0)|list|length %}
      {% set fallers = watchlist_moves|selectattr('move_pct', 'lt', 0)|list|length %}
      <section class="home-heat" aria-labelledby="homeHeatHeading">
        <h2 class="heat-heading" id="homeHeatHeading">{{ risers }} up, {{ fallers }} down</h2>
        <p class="heat-sub">Your watchlist over the last 3 months, best to worst.</p>
        {# A long watchlist shows its 20 best and 20 worst, and the rest on request. #}
        {% set heat_n = watchlist_moves|length %}
        {% set heat_fold = heat_n > HEAT_FOLD_OVER %}
        <ul class="heat-grid{% if heat_fold %} heat-folded{% endif %}">
          {% for co in watchlist_moves %}
          {% if heat_fold and loop.index0 == HEAT_FOLD_KEEP %}
          <li class="heat-more-row"><button class="heat-more" type="button" data-click="unfoldHeat">Show the other {{ heat_n - 2 * HEAT_FOLD_KEEP }}</button></li>
          {% endif %}
          <li data-symbol="{{ co.symbol }}" data-move="{{ co.move_pct }}"{% if heat_fold and HEAT_FOLD_KEEP <= loop.index0 < heat_n - HEAT_FOLD_KEEP %} class="heat-mid"{% endif %}><a class="heat-tile {{ heat_class(co.move_pct) }}" href="{{ company_url(co.symbol) }}" title="{{ co.name }}"><span class="heat-ticker">{{ co.symbol }}</span><span class="heat-move">{{ "%+.1f"|format(co.move_pct) }}%</span></a></li>
          {% endfor %}
        </ul>
      </section>
      {% endif %}

      {% if trending %}
      <section class="home-trending" aria-labelledby="homeTrendingHeading">
        <h2 class="home-heading" id="homeTrendingHeading">Trending this week</h2>
        <ul class="trend-list">
          {% for t in trending %}
          <li class="trend-item" data-symbol="{{ t.symbol }}">
            <a class="trend-name" href="{{ company_url(t.symbol) }}"><span class="trend-ticker">{{ t.symbol }}</span><span class="trend-company">{{ t.name }}</span></a>
            <span class="trend-reason">{{ t.reason }}</span>
            <button class="follow-btn" type="button" data-click="toggleFollow" data-ticker="{{ t.symbol }}" aria-pressed="false">Follow</button>
          </li>
          {% endfor %}
        </ul>
      </section>
      {% endif %}

      <div class="home-below">
        <section class="home-stories" aria-labelledby="homeStoriesHeading">
          <h2 class="home-heading" id="homeStoriesHeading">Top stories</h2>
          <div id="topForYou" hidden></div>
          <div id="topEverything">
          {% if priority_items %}
          <ol class="top-list">
            {% for it in priority_items[:5] %}
            <li class="top-row{% if loop.first %} is-lead{% endif %}" data-created="{{ it.created_at or '' }}" data-ticker="{{ it.ticker }}" data-source="{{ it.source }}" data-category="{{ it.category }}">
              <a class="top-ticker" href="{{ company_url(it.ticker) }}">{{ it.ticker }}</a>
              <div class="top-body">
                <span class="new-badge" hidden>New</span><a class="top-title" href="{{ safe_url(it.url, 'news.html') }}" target="_blank" rel="noopener noreferrer">{{ it.clean_headline }}</a>
                {% if it.story_text %}<p class="top-summary">{{ figures(it.story_text) }}</p>{% endif %}{% if it.ai_summary %}<p class="feed-takeaway">{{ figures(it.ai_summary) }}</p>{% endif %}
              </div>
              <span class="top-date">{{ short_date(it.published_date) }}</span>
            </li>
            {% endfor %}
          </ol>
          {% else %}
          <p class="home-empty">No stories yet. They appear here after the next pipeline run.</p>
          {% endif %}
          </div>
          <a class="home-more" id="homeMoreLink" href="news.html">All {{ stats.total }} stories</a>
          <p class="follow-footer"><span data-follow-count></span> · <a href="settings.html">Edit</a> · <button class="link-btn" type="button" data-click="copySetupLink">Copy setup link</button></p>
        </section>

        <nav class="home-doors" aria-label="Sections">
          <a class="door" href="news.html">
            <span class="door-title">News</span>
            <span class="door-line">{{ stats.high_priority_count }} to read first, out of {{ stats.total }} stories</span>
          </a>
          <a class="door" href="calendar.html">
            <span class="door-title">Calendar</span>
            <span class="door-line">{% if next_earnings %}Next earnings: {{ next_earnings.ticker }}, {{ short_date(next_earnings.event_date) }}{% elif calendar_events %}Next: {{ calendar_events[0].ticker }}, {{ short_date(calendar_events[0].event_date) }}{% else %}Nothing scheduled{% endif %}</span>
          </a>
          <a class="door" href="economic.html">
            <span class="door-title">Economy</span>
            <span class="door-line">{% if economic_indicators %}{{ economic_indicators[0].name }}: {{ economic_indicators[0].formatted_value.split(' (')[0] }}{% else %}No indicators available{% endif %}</span>
          </a>
          <a class="door" href="company.html">
            <span class="door-title">All companies</span>
            <span class="door-line">{{ watchlist_companies|length }} on the watchlist, {{ orbit_companies|selectattr('top_score', 'ne', none)|list|length }} with stories</span>
          </a>
        </nav>


        <section id="recentlyViewedSection" aria-labelledby="homeRecentHeading" hidden>
          <div class="home-heading-row">
            <h2 class="home-heading" id="homeRecentHeading">Recently viewed</h2>
            <button class="home-clear" id="clearRecentlyViewedBtn" type="button" data-click="clearRecentlyViewed">Clear</button>
          </div>
          <ul class="recent-list" id="recentlyViewedGrid"></ul>
        </section>
      </div>
    </main>
  </div>

  <script>
    """ + SHARED_MOBILE_JS + """

    // Home carries each company's few most important recent stories, not the whole archive;
    // the feed and the company pages have the rest.
    const HOME_DATA = {{ home_data_json|safe }};
    const allItems = HOME_DATA.items;
    const storyArrivals = HOME_DATA.arrivals;
    const watchlistCompanies = HOME_DATA.companies;
    const calendarEvents = {{ calendar_events|tojson|safe }};
    const econIndicators = {{ economic_indicators|tojson|safe }};

    // Recently viewed comes from localStorage, so anything not on the watchlist is thrown away.
    function readRecentlyViewed() {
      let stored = [];
      try {
        stored = JSON.parse(localStorage.getItem('stockpulse_recently_viewed') || '[]');
      } catch (e) {
        return [];
      }
      if (!Array.isArray(stored)) return [];
      const known = new Set((watchlistCompanies || []).map(c => c.symbol));
      const seen = new Set();
      const clean = [];
      stored.forEach(item => {
        const symbol = String(item && typeof item === 'object' ? item.symbol : item).toUpperCase();
        if (!known.has(symbol) || seen.has(symbol)) return;
        seen.add(symbol);
        const visitedAt = item && Number.isFinite(item.visitedAt) ? item.visitedAt : null;
        clean.push({ symbol, visitedAt });
      });
      return clean;
    }

    function renderRecentlyViewed() {
      const section = document.getElementById('recentlyViewedSection');
      const grid = document.getElementById('recentlyViewedGrid');
      if (!grid || !section) return;

      const stored = readRecentlyViewed();
      if (stored.length === 0) {
        section.hidden = true;
        grid.innerHTML = '';
        return;
      }

      const companies = {};
      (watchlistCompanies || []).forEach(c => { companies[c.symbol] = c; });

      section.hidden = false;
      grid.innerHTML = stored.slice(0, 8).map(item => {
        let when = '';
        if (item.visitedAt) {
          const diffSec = Math.floor((Date.now() - item.visitedAt) / 1000);
          if (diffSec < 60) when = 'Just now';
          else if (diffSec < 3600) when = `${Math.floor(diffSec / 60)}m ago`;
          else if (diffSec < 86400) when = `${Math.floor(diffSec / 3600)}h ago`;
          else when = `${Math.floor(diffSec / 86400)}d ago`;
        }
        return `
          <li>
            <a href="${companyHref(item.symbol)}">
              <span class="recent-ticker">${escapeHtml(item.symbol)}</span>
              <span class="recent-name">${escapeHtml(companies[item.symbol].name)}</span>
              <span class="recent-when">${escapeHtml(when)}</span>
            </a>
          </li>`;
      }).join('');
    }

    function clearRecentlyViewed() {
      try {
        localStorage.removeItem('stockpulse_recently_viewed');
      } catch (e) { /* storage may be blocked */ }
      renderRecentlyViewed();
      orbit.refresh();
    }

    // ---- For you / Everything on the home page ----
    // Most important first, nudged toward what this browser has seen you read.
    function storiesFor(follows, limit) {
      const hidden = hiddenTypes();
      const rank = readingRanker();
      return (allItems || [])
        .filter(it => follows.has(it.ticker) || (it.related_tickers_list || []).some(t => follows.has(t)))
        .filter(it => !hidden.has(storyType(it.source, it.category)))
        .map(it => ({ ...it, read: rank(it.ticker, storyType(it.source, it.category)) }))
        .sort((a, b) => ((b.score + b.read.boost) - (a.score + a.read.boost)) || String(b.published_date).localeCompare(String(a.published_date)))
        .slice(0, limit);
    }

    function topRowHtml(it, i, follows) {
      const reason = forYouReason(it.ticker, it.related_tickers_list, it.read && it.read.often);
      return `
        <li class="top-row${i === 0 ? ' is-lead' : ''}" data-created="${escapeHtml(it.created_at || '')}" data-ticker="${escapeHtml(it.ticker)}" data-source="${escapeHtml(it.source)}" data-category="${escapeHtml(it.category)}">
          <a class="top-ticker" href="${companyHref(it.ticker)}">${escapeHtml(it.ticker)}</a>
          <div class="top-body">
            <span class="new-badge" hidden>New</span><a class="top-title" href="${safeHref(it.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(it.clean_headline || it.headline)}</a>
            ${it.story_text ? `<p class="top-summary">${figuresHtml(it.story_text)}</p>` : ''}
            ${it.ai_summary ? `<p class="feed-takeaway">${figuresHtml(it.ai_summary)}</p>` : ''}
            ${reason ? `<p class="follow-reason">${escapeHtml(reason)}</p>` : ''}
          </div>
          <span class="top-date">${escapeHtml(shortDay(it.published_date))}</span>
        </li>`;
    }

    const TRENDING = {{ trending|tojson }};
    const COMPANY_BY_SYMBOL = {};
    (watchlistCompanies || []).forEach(c => { COMPANY_BY_SYMBOL[c.symbol] = c; });

    // Watchlist companies linked to what's followed, with the link in words.
    function relatedTo(follows) {
      const found = new Map();
      const add = (sym, why) => { if (KNOWN_SYMBOLS.has(sym) && !follows.has(sym) && !found.has(sym)) found.set(sym, why); };
      followState().symbols.forEach(src => {
        const co = COMPANY_BY_SYMBOL[src] || {};
        (co.key_suppliers || []).forEach(sym => add(String(sym).toUpperCase(), `Supplies ${src}`));
        (co.key_customers || []).forEach(sym => add(String(sym).toUpperCase(), `Customer of ${src}`));
        (co.competitors || []).forEach(sym => add(String(sym).toUpperCase(), `Competes with ${src}`));
      });
      return [...found.entries()].map(([symbol, reason]) => ({ symbol, reason }));
    }

    // Suggestions in order: linked to what you follow, trending this week, then the busiest.
    function suggestionsFor(follows, count) {
      const picks = [];
      const seen = new Set();
      const add = (symbol, reason) => {
        if (picks.length >= count || seen.has(symbol) || follows.has(symbol) || !COMPANY_BY_SYMBOL[symbol]) return;
        seen.add(symbol);
        picks.push({ symbol, reason });
      };
      // Companies you keep reading come first, then at most half from links, one per kind of link
      // first, so the list isn't four of the same.
      readButNotFollowed(follows, Math.ceil(count / 2)).forEach(p => add(p.symbol, p.reason));
      const related = relatedTo(follows);
      const byReason = new Map();
      related.forEach(r => { if (!byReason.has(r.reason)) byReason.set(r.reason, []); byReason.get(r.reason).push(r); });
      const linkCap = Math.min(count, picks.length + Math.ceil(count / 2));
      let round = 0;
      while (picks.length < linkCap && [...byReason.values()].some(list => list.length > round)) {
        byReason.forEach(list => { if (picks.length < linkCap && list[round]) add(list[round].symbol, list[round].reason); });
        round += 1;
      }
      TRENDING.forEach(t => add(t.symbol, `Trending · ${t.reason}`));
      [...watchlistCompanies].filter(c => c.story_count > 0).sort((a, b) => b.story_count - a.story_count)
        .forEach(c => add(c.symbol, `${c.story_count} stories`));
      return picks;
    }

    function suggestionsHtml(follows) {
      const picks = suggestionsFor(follows, followsAnything() ? 4 : 8);
      if (!picks.length) return '';
      const intro = followsAnything()
        ? '<h3 class="follow-suggest-title">Suggested for you</h3>'
        : '<p class="home-empty">Follow a few companies and their stories gather here, most important first.</p>';
      return `
        ${intro}
        <ul class="follow-suggest">
          ${picks.map(p => `<li><span class="follow-suggest-name"><span class="ticker-badge">${escapeHtml(p.symbol)}</span> ${escapeHtml(COMPANY_BY_SYMBOL[p.symbol].name)}<span class="follow-suggest-why">${escapeHtml(p.reason)}</span></span><button class="follow-btn" type="button" data-click="toggleFollow" data-ticker="${escapeHtml(p.symbol)}" aria-pressed="false">Follow</button></li>`).join('')}
        </ul>
        <a class="home-more" href="settings.html">Choose companies and sectors</a>`;
    }

    // ---- Since your last visit ----
    // The previous visit is kept for this whole browsing session, so the count doesn't vanish on reload.
    let previousVisit = '';
    function readPreviousVisit() {
      const now = new Date().toISOString().slice(0, 19).replace('T', ' ');
      try {
        let prev = sessionStorage.getItem('stockpulse_prev_visit');
        if (prev === null) {
          prev = localStorage.getItem('stockpulse_last_visit') || '';
          sessionStorage.setItem('stockpulse_prev_visit', prev);
        }
        localStorage.setItem('stockpulse_last_visit', now);
        previousVisit = /^\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2}$/.test(prev) ? prev : '';
      } catch (e) { previousVisit = ''; }
    }

    function isNew(created) {
      return Boolean(previousVisit && created && created > previousVisit);
    }

    function renderSince(forYou, follows) {
      const line = document.getElementById('heroSince');
      document.querySelectorAll('.top-row[data-created]').forEach(row => {
        const badge = row.querySelector('.new-badge');
        if (badge) badge.hidden = !isNew(row.dataset.created);
      });
      if (!line) return;
      if (!previousVisit) { line.hidden = true; return; }
      const fresh = (storyArrivals || []).filter(([created, tickers]) => isNew(created)
        && (!forYou || tickers.some(t => follows.has(t))));
      const when = new Date(previousVisit.replace(' ', 'T') + 'Z').toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
      line.hidden = false;
      line.textContent = fresh.length
        ? `${plural(fresh.length, 'new story', 'new stories')}${forYou ? ' about what you follow' : ''} since your last visit on ${when}.`
        : `Nothing new${forYou ? ' about what you follow' : ''} since your last visit on ${when}.`;
    }

    function renderHeroLine(forYou) {
      const sub = document.getElementById('heroSub');
      if (!sub) return;
      sub.textContent = forYou
        ? (followsAnything() ? `${followSummary()}. Here’s what matters to you.` : 'Follow a few companies and this becomes yours.')
        : sub.dataset.default;
    }

    function renderHomeView() {
      const view = currentView();
      renderHeroLine(view === 'foryou');
      const follows = followedSet();
      const forYou = view === 'foryou';
      const mine = document.getElementById('topForYou');
      const everything = document.getElementById('topEverything');
      const heading = document.getElementById('homeStoriesHeading');
      const more = document.getElementById('homeMoreLink');
      if (!mine || !everything) return;

      everything.hidden = forYou;
      mine.hidden = !forYou;
      if (heading) heading.textContent = forYou ? 'Top stories for you' : 'Top stories';
      if (more) more.hidden = forYou && !followsAnything();
      if (forYou) {
        if (!followsAnything()) {
          mine.innerHTML = suggestionsHtml(follows);
        } else {
          const rows = storiesFor(follows, 5);
          mine.innerHTML = (rows.length
            ? `<ol class="top-list">${rows.map((it, i) => topRowHtml(it, i, follows)).join('')}</ol>`
            : '<p class="home-empty">No stories yet about the companies you follow.</p>')
            + suggestionsHtml(follows);
          if (!rows.length && hiddenTypes().size) {
            mine.insertAdjacentHTML('afterbegin', '<p class="follow-reason">Some story types are hidden in <a href="settings.html">Your feed</a>.</p>');
          }
        }
      }

      // The 3-month grid narrows to followed companies too.
      const tiles = [...document.querySelectorAll('.heat-grid li[data-symbol]')];
      const narrow = forYou && follows.size > 0;
      const heatGrid = document.querySelector('.heat-grid');
      if (heatGrid && narrow) heatGrid.classList.remove('heat-folded');
      let up = 0;
      let down = 0;
      tiles.forEach(li => {
        const show = !narrow || follows.has(li.dataset.symbol);
        li.hidden = !show;
        const move = parseFloat(li.dataset.move);
        if (show && move > 0) up += 1;
        if (show && move < 0) down += 1;
      });
      const heatHeading = document.getElementById('homeHeatHeading');
      if (heatHeading && tiles.length) heatHeading.textContent = `${up} up, ${down} down`;
      document.querySelectorAll('.trend-item').forEach(li => { li.classList.toggle('is-followed', follows.has(li.dataset.symbol)); });
      renderSince(forYou, follows);
      const heatSub = document.querySelector('.heat-sub');
      if (heatSub) heatSub.textContent = narrow ? 'The companies you follow over the last 3 months, best to worst.' : 'Your watchlist over the last 3 months, best to worst.';
      syncFollowUi();
    }

    // ---- First visit: a short, skippable "what do you care about?" ----
    const pickedSectors = new Set();

    function pickSector(btn) {
      const sector = btn.dataset.sector;
      if (!KNOWN_SECTORS.has(sector)) return;
      if (pickedSectors.has(sector)) pickedSectors.delete(sector);
      else pickedSectors.add(sector);
      btn.setAttribute('aria-pressed', String(pickedSectors.has(sector)));
      const done = document.getElementById('pickerDone');
      if (done) {
        done.disabled = pickedSectors.size === 0;
        done.textContent = pickedSectors.size ? `Show my stories (${plural(pickedSectors.size, 'sector', 'sectors')})` : 'Show my stories';
      }
    }

    function closePicker() {
      const picker = document.getElementById('welcomePicker');
      if (picker) picker.hidden = true;
    }

    function finishPicker() {
      const sectors = [...new Set([...followState().sectors, ...pickedSectors])];
      updateFollowState({ sectors, view: 'foryou' });
      closePicker();
      document.getElementById('homeStoriesHeading')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }

    function skipPicker() {
      updateFollowState({ view: 'all' });
      closePicker();
    }

    // Only for someone who has never chosen anything, and only if their browser can remember the answer.
    function offerPicker() {
      const picker = document.getElementById('welcomePicker');
      if (!picker) return;
      let canStore = false;
      try {
        localStorage.setItem('stockpulse_probe', '1');
        localStorage.removeItem('stockpulse_probe');
        canStore = true;
      } catch (e) { canStore = false; }
      followState();
      picker.hidden = !(canStore && !storedAnything && !readSetupLink());
    }

    document.addEventListener('followchange', () => { renderHomeView(); if (typeof orbit !== 'undefined') orbit.refresh(); });
    document.addEventListener('DOMContentLoaded', () => { readPreviousVisit(); offerPicker(); renderHomeView(); });

    // A ring of real company links orbiting the search bar. The chips are ordinary links in an
    // ordinary list: this script only positions them, and without it they stay a static grid.
    const orbit = (function createOrbit() {
      const stage = document.getElementById('heroOrbitStage');
      const hero = document.getElementById('orbitHero');
      const ring = document.getElementById('orbitRing');
      const canvas = document.getElementById('orbitDust');
      const dropdown = document.getElementById('searchDropdown');
      const bar = document.getElementById('globalSearchBox');
      const input = document.getElementById('globalSearchInput');
      const TWO_PI = Math.PI * 2;
      const AUTO_SPEED = 0.11;
      const all = [...ring.querySelectorAll('.orbit-slot')].map(el => ({
        el,
        symbol: el.dataset.symbol,
        name: (el.dataset.name || '').toLowerCase(),
        angle: 0,
        target: 0,
        dim: 0,
        blur: -1,
      }));
      const bySymbol = new Map(all.map(c => [c.symbol, c]));

      let visible = [];
      let matches = [];
      let query = '';
      let live = false;
      let running = false;
      let rotation = 0;
      let rotationTarget = null;
      let velocity = 0;
      let lastFrame = 0;
      let hovered = false;
      let ringFocused = false;
      let searchFocused = false;
      let onScreen = true;
      let ringShift = 0;
      let drag = null;
      let suppressClick = false;
      let barLifted = false;
      const geo = { width: 0, cx: 0, cy: 0, radius: 0, sinTilt: 0, cosTilt: 1, focal: 1, barW: 0, barH: 0, chipW: 0, chipH: 0 };
      const dust = { ctx: null, list: [], w: 0, h: 0, px: 0, py: 0, tx: 0, ty: 0, color: '', strength: 1 };

      function slotCount() {
        return stage.clientWidth < 640 ? 6 : (stage.clientWidth < 1025 ? 10 : 12);
      }

      // Followed companies join the ring first, then recently viewed ones, then the biggest stories.
      function chooseVisible() {
        const count = slotCount();
        const chosen = [];
        const add = c => { if (c && !chosen.includes(c) && chosen.length < count) chosen.push(c); };
        matches.forEach(add);
        followState().symbols.forEach(sym => add(bySymbol.get(sym)));
        followedSet().forEach(sym => add(bySymbol.get(sym)));
        readRecentlyViewed().slice(0, 4).forEach(item => add(bySymbol.get(item.symbol)));
        all.forEach(add);
        all.forEach(c => { c.el.hidden = !chosen.includes(c); });
        return chosen;
      }

      // Matches take the front slots, spreading out left and right from the centre.
      function assignSlots() {
        const previous = visible;
        visible = chooseVisible();
        const n = visible.length;
        if (!n) return;
        const ordered = [...visible];
        const order = [];
        for (let i = 0; i < n; i += 1) order.push(i % 2 ? (i + 1) / 2 : (n - i / 2) % n);
        const slots = new Array(n);
        ordered.forEach((chip, i) => { slots[i] = order[i]; });
        ordered.forEach((chip, i) => {
          chip.target = (slots[i] * TWO_PI) / n;
          if (!previous.includes(chip)) chip.angle = chip.target + Math.PI;
          chip.dim = query && !matches.includes(chip) ? 1 : 0;
          chip.el.classList.toggle('is-dim', chip.dim === 1);
        });
      }

      function measure() {
        const stageBox = stage.getBoundingClientRect();
        const barBox = bar.getBoundingClientRect();
        const narrow = stageBox.width < 640;
        geo.width = stageBox.width;
        geo.cx = stageBox.width / 2;
        geo.cy = barBox.top - stageBox.top + barBox.height / 2 + ringShift;
        geo.barW = barBox.width;
        geo.barH = barBox.height;
        geo.radius = narrow ? Math.max(100, stageBox.width / 2 - 62) : Math.min(stageBox.width * 0.4, 600);
        // A phone-width bar spans the whole ring, so a shallow tilt would flatten the chips into
        // one row under it. Tipping it further keeps a visible front and back.
        const tilt = (narrow ? 58 : 17) * Math.PI / 180;
        geo.sinTilt = Math.sin(tilt);
        geo.cosTilt = Math.cos(tilt);
        geo.focal = geo.radius * 3.4;
        const sample = visible[0] && visible[0].el.firstElementChild;
        geo.chipW = sample ? sample.offsetWidth : 150;
        geo.chipH = sample ? sample.offsetHeight : 72;
      }

      function smoothstep(a, b, v) {
        const t = Math.min(1, Math.max(0, (v - a) / (b - a)));
        return t * t * (3 - 2 * t);
      }

      function place(chip) {
        const theta = chip.angle + rotation;
        const sin = Math.sin(theta);
        const cos = Math.cos(theta);
        const near = (cos + 1) / 2;
        const depth = geo.radius * cos * geo.cosTilt;
        const perspective = geo.focal / (geo.focal - depth);
        const scale = 0.55 + 0.7 * near;
        const x = geo.radius * sin * perspective;
        let y = geo.radius * cos * geo.sinTilt * perspective;

        // Front chips never cross the bar: anything overlapping it sideways slides out from
        // behind and below it before it comes forward in z-order.
        const halfW = geo.chipW * scale / 2;
        const halfH = geo.chipH * scale / 2;
        const clearY = geo.barH / 2 + halfH + 12;
        let front = cos > 0;
        if (Math.abs(x) < geo.barW / 2 + halfW + 8) {
          const blend = smoothstep(-0.45, -0.02, cos);
          y = y + Math.max(0, clearY - y) * blend;
          front = y >= clearY - 0.5;
        }

        const ease = chip.dim ? 0.2 : 1;
        const opacity = (0.42 + 0.58 * Math.min(1, near * 1.5)) * ease;
        const blur = near < 0.45 ? Math.round((0.45 - near) * 8) / 2 : 0;
        const el = chip.el;
        el.style.transform = `translate3d(${(geo.cx + x - geo.chipW / 2).toFixed(1)}px, ${(geo.cy + y - geo.chipH / 2).toFixed(1)}px, 0) scale(${scale.toFixed(3)})`;
        el.style.opacity = opacity.toFixed(3);
        el.style.zIndex = front ? String(100 + Math.round(near * 100)) : String(1 + Math.round(near * 40));
        if (blur !== chip.blur) {
          el.style.filter = blur ? `blur(${blur}px)` : 'none';
          chip.blur = blur;
        }
      }

      function shortest(from, to) {
        let d = (to - from) % TWO_PI;
        if (d > Math.PI) d -= TWO_PI;
        if (d < -Math.PI) d += TWO_PI;
        return d;
      }

      function frontOf(chip) {
        rotationTarget = rotation + shortest(rotation, -chip.target);
      }

      function step(now) {
        if (!running) return;
        const dt = Math.min(0.05, (now - lastFrame) / 1000 || 0.016);
        lastFrame = now;

        const paused = hovered || ringFocused || searchFocused;
        if (drag) {
          velocity *= Math.exp(-dt * 12);
        } else if (rotationTarget !== null) {
          const gap = rotationTarget - rotation;
          rotation += gap * (1 - Math.exp(-dt * 5));
          velocity = 0;
        } else {
          rotation += velocity * dt;
          velocity *= Math.exp(-dt * 1.8);
          if (!paused) rotation += AUTO_SPEED * dt;
        }

        const settle = 1 - Math.exp(-dt * 6);
        visible.forEach(chip => { chip.angle += shortest(chip.angle, chip.target) * settle; });

        // An open results panel pushes the ring down, so what swung to the front stays in view.
        let wantShift = 0;
        if (dropdown.classList.contains('active')) {
          const frontY = geo.radius * geo.sinTilt * (geo.focal / (geo.focal - geo.radius * geo.cosTilt));
          wantShift = Math.max(0, geo.barH / 2 + dropdown.offsetHeight + 6 + geo.chipH * 0.625 + 12 - frontY);
        }
        ringShift += (wantShift - ringShift) * (1 - Math.exp(-dt * 7));
        geo.cy = bar.getBoundingClientRect().top - stage.getBoundingClientRect().top + geo.barH / 2 + ringShift;
        updateLift();

        visible.forEach(place);
        drawDust(dt, paused && !drag && rotationTarget === null ? velocity : velocity + AUTO_SPEED);
        requestAnimationFrame(step);
      }

      // An open results panel needs the room, so the bar rises to just under the headline.
      function updateLift() {
        const open = dropdown.classList.contains('active');
        if (open === barLifted) return;
        barLifted = open;
        if (!open) {
          stage.style.removeProperty('--bar-lift');
          return;
        }
        const rest = stage.getBoundingClientRect().top + stage.clientHeight * 0.36;
        const roof = hero.querySelector('.hero-copy').getBoundingClientRect().bottom + geo.barH / 2 + 18;
        stage.style.setProperty('--bar-lift', `${Math.max(0, rest - roof)}px`);
      }

      function setUpDust() {
        dust.ctx = canvas.getContext('2d');
        if (!dust.ctx) return false;
        const count = hero.clientWidth < 640 ? 40 : 120;
        dust.list = Array.from({ length: count }, () => {
          const depth = 0.25 + Math.random() * 0.75;
          return {
            x: Math.random(),
            y: Math.random(),
            depth,
            size: 0.5 + depth * 1.1,
            alpha: 0.1 + depth * 0.32,
          };
        });
        sizeDust();
        return true;
      }

      function sizeDust() {
        const ratio = Math.min(window.devicePixelRatio || 1, 2);
        dust.w = hero.clientWidth;
        dust.h = hero.clientHeight;
        canvas.width = Math.round(dust.w * ratio);
        canvas.height = Math.round(dust.h * ratio);
        dust.ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
        dust.color = getComputedStyle(document.documentElement).getPropertyValue('--text-primary').trim();
        dust.strength = 0;
      }

      function drawDust(dt, spin) {
        if (!dust.strength) return;
        const ctx = dust.ctx;
        ctx.clearRect(0, 0, dust.w, dust.h);
        dust.px += (dust.tx - dust.px) * (1 - Math.exp(-dt * 3));
        dust.py += (dust.ty - dust.py) * (1 - Math.exp(-dt * 3));
        ctx.fillStyle = dust.color;
        dust.list.forEach(p => {
          p.x = (p.x + spin * dt * 0.05 * p.depth + 1) % 1;
          p.y = (p.y + dt * 0.002 * p.depth) % 1;
          const x = ((p.x * dust.w + dust.px * 26 * p.depth) % dust.w + dust.w) % dust.w;
          const y = ((p.y * dust.h + dust.py * 18 * p.depth) % dust.h + dust.h) % dust.h;
          ctx.globalAlpha = p.alpha * dust.strength;
          ctx.beginPath();
          ctx.arc(x, y, p.size, 0, TWO_PI);
          ctx.fill();
        });
        ctx.globalAlpha = 1;
      }

      function start() {
        if (running || !live || !onScreen || document.hidden) return;
        running = true;
        lastFrame = performance.now();
        requestAnimationFrame(step);
      }

      function stop() {
        running = false;
      }

      function bindPointer() {
        stage.addEventListener('pointerdown', e => {
          if (e.button !== 0 || e.target.closest('.search-wrapper')) return;
          drag = { id: e.pointerId, x: e.clientX, moved: 0, time: e.timeStamp };
          rotationTarget = null;
        });
        stage.addEventListener('pointermove', e => {
          if (!drag || e.pointerId !== drag.id) return;
          const dx = e.clientX - drag.x;
          drag.x = e.clientX;
          drag.moved += Math.abs(dx);
          if (drag.moved > 6) {
            stage.classList.add('is-dragging');
            if (!stage.hasPointerCapture(e.pointerId)) stage.setPointerCapture(e.pointerId);
          }
          const delta = dx / geo.radius;
          rotation += delta;
          const elapsed = Math.max(1, e.timeStamp - drag.time) / 1000;
          velocity = velocity * 0.7 + (delta / elapsed) * 0.3;
          drag.time = e.timeStamp;
        });
        const release = e => {
          if (!drag || e.pointerId !== drag.id) return;
          suppressClick = drag.moved > 6;
          drag = null;
          stage.classList.remove('is-dragging');
          velocity = Math.max(-5, Math.min(5, velocity));
        };
        stage.addEventListener('pointerup', release);
        // pointercancel means the browser took over for a vertical scroll, which is what we want.
        stage.addEventListener('pointercancel', release);
        // A drag that ends on a chip is a spin, not a click.
        ring.addEventListener('click', e => {
          if (suppressClick) e.preventDefault();
          suppressClick = false;
        });
        ring.addEventListener('dragstart', e => e.preventDefault());
        ring.addEventListener('pointerover', e => { if (e.pointerType === 'mouse' && e.target.closest('.orbit-slot')) hovered = true; });
        ring.addEventListener('pointerout', e => { if (e.target.closest('.orbit-slot')) hovered = false; });
        hero.addEventListener('pointermove', e => {
          dust.tx = (e.clientX / window.innerWidth) * 2 - 1;
          dust.ty = (e.clientY / window.innerHeight) * 2 - 1;
        }, { passive: true });
      }

      function bindKeyboard() {
        ring.addEventListener('focusin', e => {
          ringFocused = true;
          const chip = all.find(c => c.el.contains(e.target));
          if (chip) frontOf(chip);
        });
        ring.addEventListener('focusout', e => {
          if (ring.contains(e.relatedTarget)) return;
          ringFocused = false;
          if (!query) rotationTarget = null;
        });
        ring.addEventListener('keydown', e => {
          if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
          const index = visible.findIndex(c => c.el.contains(document.activeElement));
          if (index < 0) return;
          e.preventDefault();
          const bySlot = [...visible].sort((a, b) => a.target - b.target);
          const at = bySlot.indexOf(visible[index]);
          const next = bySlot[(at + (e.key === 'ArrowRight' ? -1 : 1) + bySlot.length) % bySlot.length];
          next.el.querySelector('a').focus({ preventScroll: true });
        });
        input.addEventListener('focus', () => { searchFocused = true; });
        input.addEventListener('blur', () => { searchFocused = false; });
      }

      function search(raw) {
        query = (raw || '').trim().toLowerCase();
        matches = query
          ? all.filter(c => c.symbol.toLowerCase().includes(query) || c.name.includes(query))
              .sort((a, b) => Number(b.symbol.toLowerCase().startsWith(query)) - Number(a.symbol.toLowerCase().startsWith(query)))
          : [];
        assignSlots();
        if (live) {
          measure();
          if (query) rotationTarget = rotation + shortest(rotation, 0);
          else if (!ringFocused) rotationTarget = null;
        }
      }

      function refresh() {
        assignSlots();
        if (live) measure();
      }

      function init() {
        visible = chooseVisible();
        assignSlots();
        const calm = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        if (calm || !window.CSS || !CSS.supports('transform', 'translate3d(0, 0, 0)')) return;

        try {
          stage.classList.remove('orbit-static');
          if (!setUpDust()) throw new Error('canvas unavailable');
          measure();
          visible.forEach(chip => { chip.angle = chip.target; place(chip); });
          live = true;
          bindPointer();
          bindKeyboard();
          window.addEventListener('resize', () => {
            sizeDust();
            assignSlots();
            measure();
          });
          document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); else start(); });
          document.addEventListener('themechange', sizeDust);
          if (window.IntersectionObserver) {
            new IntersectionObserver(entries => {
              onScreen = entries[0].isIntersecting;
              if (onScreen) start(); else stop();
            }).observe(hero);
          }
          start();
        } catch (err) {
          // Anything unsupported falls back to the plain grid, which works without any of this.
          live = false;
          stop();
          stage.classList.add('orbit-static');
          all.forEach(c => { c.el.removeAttribute('style'); });
        }
      }

      return { init, search, refresh };
    })();

    // Enter opens the first thing the dropdown is offering.
    function openFirstSearchResult() {
      const first = document.querySelector('#liveSearchResults a.search-result-item');
      if (first) window.location.href = first.getAttribute('href');
    }

    function openSearchDropdown() {
      const dropdown = document.getElementById('searchDropdown');
      if (dropdown) dropdown.classList.add('active');
      const val = (document.getElementById('globalSearchInput')?.value || '').trim();
      const def = document.getElementById('defaultDropdownContent');
      const res = document.getElementById('liveSearchResults');
      if (!val) {
        if (def) def.style.display = 'block';
        if (res) res.style.display = 'none';
      } else {
        if (def) def.style.display = 'none';
        if (res) { res.hidden = false; res.style.display = 'block'; }
      }
    }

    function closeSearchDropdown() {
      const dropdown = document.getElementById('searchDropdown');
      if (dropdown) dropdown.classList.remove('active');
    }

    let lookupAbortController = null;
    let lookupDebounceTimer = null;

    function handleSearchType(rawVal) {
      const dropdown = document.getElementById('searchDropdown');
      if (dropdown) dropdown.classList.add('active');
      const val = (rawVal || '').toLowerCase().trim();
      const rawUpper = (rawVal || '').toUpperCase().trim();
      const defaultContent = document.getElementById('defaultDropdownContent');
      const liveResults = document.getElementById('liveSearchResults');

      if (!val) {
        if (defaultContent) defaultContent.style.display = 'block';
        if (liveResults) {
          liveResults.style.display = 'none';
          liveResults.innerHTML = '';
        }
        if (lookupDebounceTimer) clearTimeout(lookupDebounceTimer);
        if (lookupAbortController) lookupAbortController.abort();
        return;
      }

      if (defaultContent) defaultContent.style.display = 'none';
      if (liveResults) { liveResults.hidden = false; liveResults.style.display = 'block'; }
      // 1. Match Companies & Tickers
      const matchedCompanies = watchlistCompanies.filter(c => 
        (c.symbol || '').toLowerCase().includes(val) ||
        (c.name || '').toLowerCase().includes(val) ||
        (c.sector || '').toLowerCase().includes(val)
      );

      // 2. Match News & Disclosures
      const matchedNews = allItems.filter(it =>
        (it.clean_headline || '').toLowerCase().includes(val) ||
        (it.ticker || '').toLowerCase().includes(val) ||
        (it.form_or_type || '').toLowerCase().includes(val) ||
        (it.category || '').toLowerCase().includes(val) ||
        (it.story_text || '').toLowerCase().includes(val)
      );

      // 3. Match Calendar Events
      const matchedCal = calendarEvents.filter(ev =>
        (ev.headline || '').toLowerCase().includes(val) ||
        (ev.ticker || '').toLowerCase().includes(val) ||
        (ev.event_type || '').toLowerCase().includes(val)
      );

      // 4. Match Economic Indicators
      const matchedEcon = econIndicators.filter(ind =>
        (ind.name || '').toLowerCase().includes(val) ||
        (ind.series_id || '').toLowerCase().includes(val) ||
        String(ind.relevant_tickers || '').toLowerCase().includes(val) ||
        (ind.category || '').toLowerCase().includes(val)
      );

      // Check if input directly matches a curated watchlist holding
      const isExactWatchlist = watchlistCompanies.some(c => 
        (c.symbol || '').toUpperCase() === rawUpper || 
        (c.name || '').toLowerCase() === val
      );
      const isSearchTermEligible = val.length >= 2 && /^[a-zA-Z0-9\\s.\\-]{2,40}$/.test(rawVal.trim());
      const isOutsideWatchlist = isSearchTermEligible && !isExactWatchlist && (matchedCompanies.length === 0);

      const totalMatches = matchedCompanies.length + matchedNews.length + matchedCal.length + matchedEcon.length;

      if (!liveResults) return;

      let html = '';

      // If user typed a ticker or company name outside the 30-company watchlist, insert a live Quick Lookup container at top
      if (isOutsideWatchlist) {
        html += `
          <div id="quickLookupCard" class="quick-lookup-card loading">
            <div class="quick-lookup-header">
              <div class="quick-lookup-title-group" id="quickLookupTitleGroup">
                <span class="ticker-badge" id="quickLookupBadge">${escapeHtml(rawUpper)}</span>
                <span class="quick-lookup-badge">Outside your watchlist</span>
              </div>
              <span class="quick-lookup-meta" id="quickLookupStatus">Checking Finnhub</span>
            </div>
            <div id="quickLookupBody" class="lookup-note lookup-body">
              Fetching the latest price and headlines for <strong>${escapeHtml(rawVal.trim())}</strong>...
            </div>
          </div>
        `;
        triggerLiveQuickLookup(rawVal.trim(), totalMatches);
      }

      if (totalMatches === 0 && !isOutsideWatchlist) {
        liveResults.innerHTML = `
          <div class="search-no-results">
            <div class="no-results-icon"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg></div>
            <div class="no-results-title">No matches. Try something less specific.</div>
            <div class="no-results-sub">Try searching by company ticker (e.g. <em>NVDA</em>, <em>AAPL</em>, <em>NFLX</em>, <em>PLTR</em>), company name (<em>Netflix</em>, <em>Spotify</em>), or form type (<em>8-K</em>).</div>
          </div>
        `;
        return;
      }

      html += '<div class="search-results-list">';

      // Render Company matches
      if (matchedCompanies.length > 0) {
        html += '<div class="dropdown-section-title">Companies</div>';
        matchedCompanies.slice(0, 3).forEach(c => {
          html += `
            <a href="${companyHref(c.symbol)}" class="search-result-item">
              <div class="search-result-left">
                <span class="ticker-badge ticker-${escapeHtml(c.symbol)}">${escapeHtml(c.symbol)}</span>
                <div class="search-result-info">
                  <div class="search-result-title">${escapeHtml(c.name)}</div>
                  <div class="search-result-sub">${escapeHtml(c.macro_sector || '')}</div>
                </div>
              </div>
              <span class="action-link action-small">Open</span>
            </a>
          `;
        });
      }

      // Render Calendar matches
      if (matchedCal.length > 0) {
        html += '<div class="dropdown-section-title is-spaced">Calendar</div>';
        matchedCal.slice(0, 2).forEach(ev => {
          html += `
            <a href="calendar.html" class="search-result-item">
              <div class="search-result-left">
                <span class="ticker-badge ticker-${escapeHtml(ev.ticker)}">${escapeHtml(ev.ticker)}</span>
                <div class="search-result-info">
                  <div class="search-result-title">${escapeHtml(ev.headline)}</div>
                  <div class="search-result-sub">${escapeHtml(ev.display_date)} &bull; ${escapeHtml(ev.event_type)}</div>
                </div>
              </div>
              <span class="action-link action-small">Open</span>
            </a>
          `;
        });
      }

      // Render economy matches
      if (matchedEcon.length > 0) {
        html += '<div class="dropdown-section-title is-spaced">Economy</div>';
        matchedEcon.slice(0, 2).forEach(ind => {
          html += `
            <a href="economic.html" class="search-result-item">
              <div class="search-result-left">
                <div class="search-result-icon"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="12" y1="20" x2="12" y2="10"/><line x1="18" y1="20" x2="18" y2="4"/><line x1="6" y1="20" x2="6" y2="16"/></svg></div>
                <div class="search-result-info">
                  <div class="search-result-title">${escapeHtml(ind.name)}: ${escapeHtml(ind.formatted_value)}</div>
                  <div class="search-result-sub">${escapeHtml(ind.category)}</div>
                </div>
              </div>
              <span class="action-link action-small">Open</span>
            </a>
          `;
        });
      }

      // Render News matches
      if (matchedNews.length > 0) {
        html += '<div class="dropdown-section-title is-spaced">Stories</div>';
        matchedNews.slice(0, 4).forEach(it => {
          html += `
            <a href="news.html?q=${encodeURIComponent(val)}" class="search-result-item">
              <div class="search-result-left">
                <span class="ticker-badge ticker-${escapeHtml(it.ticker)}">${escapeHtml(it.ticker)}</span>
                <div class="search-result-info">
                  <div class="search-result-title">${escapeHtml(it.clean_headline)}</div>
                  <div class="search-result-sub">${escapeHtml(it.category)} &bull; ${escapeHtml(it.published_date)} &bull; Score: ${escapeHtml(it.score)}</div>
                </div>
              </div>
              <span class="action-link action-small">Open</span>
            </a>
          `;
        });
      }

      html += '</div>';
      liveResults.innerHTML = html;
    }

    function triggerLiveQuickLookup(query, totalMatches) {
      if (lookupDebounceTimer) clearTimeout(lookupDebounceTimer);
      if (lookupAbortController) lookupAbortController.abort();
      lookupAbortController = new AbortController();

      lookupDebounceTimer = setTimeout(async () => {
        const card = document.getElementById('quickLookupCard');
        const headerGroup = document.getElementById('quickLookupTitleGroup');
        const status = document.getElementById('quickLookupStatus');
        const body = document.getElementById('quickLookupBody');
        if (!card || !body) return;

        try {
          const res = await fetch(`/api/lookup?ticker=${encodeURIComponent(query)}`, {
            signal: lookupAbortController.signal,
          });

          const contentType = res.headers.get('content-type') || '';
          if (!contentType.includes('application/json')) {
            card.classList.remove('loading');
            if (status) status.innerHTML = '<span class="tone-flat">Endpoint Pending</span>';
            body.innerHTML = `
              <div class="lookup-note">
                Live quick-lookup endpoint for "<strong>${escapeHtml(query)}</strong>" is currently offline or pending Cloudflare deployment.
                <div class="lookup-hint">Run local dev server or configure FINNHUB_API_KEY on Cloudflare Pages.</div>
              </div>
            `;
            return;
          }

          if (!res.ok) {
            const errData = await res.json().catch(() => ({}));
            if (totalMatches > 0) {
              card.style.display = 'none';
              return;
            }
            card.classList.remove('loading');
            if (status) status.innerHTML = '<span class="tone-flat">Unlisted Ticker</span>';
            body.innerHTML = `
              <div class="lookup-note">
                ${errData.message || errData.error ? escapeHtml(errData.message || errData.error) : `No live quote or news found on Finnhub for "<strong>${escapeHtml(query)}</strong>".`}
                <div class="lookup-hint">Try checking the company or ticker spelling or searching for general keywords.</div>
              </div>
            `;
            return;
          }

          const data = await res.json();
          if (!data || !data.found) {
            if (totalMatches > 0) {
              card.style.display = 'none';
              return;
            }
            card.classList.remove('loading');
            if (status) status.innerHTML = '<span class="tone-flat">No Data</span>';
            body.innerHTML = `
              <div class="lookup-note">
                ${data.message ? escapeHtml(data.message) : `No quote or news records found for <strong>${escapeHtml(query)}</strong>.`}
              </div>
            `;
            return;
          }

          card.classList.remove('loading');
          if (headerGroup && data.symbol) {
            const coName = data.company_name ? `<span class="lookup-name">${escapeHtml(data.company_name)}</span>` : '';
            const resFrom = data.resolved_from ? `<span class="lookup-from">(resolved from "${escapeHtml(data.resolved_from)}")</span>` : '';
            headerGroup.innerHTML = `
              <span class="ticker-badge ticker-${escapeHtml(data.symbol)}">${escapeHtml(data.symbol)}</span>
              ${coName}
              ${resFrom}
              <span class="quick-lookup-badge lookup-badge-gap">Outside your watchlist</span>
            `;
          }

          if (status) {
            const timeStr = data.queried_at ? new Date(data.queried_at).toLocaleTimeString([], {hour: '2-digit', minute:'2-digit'}) : 'Live';
            status.innerHTML = `As of ${escapeHtml(timeStr)}`;
          }

          let bodyHtml = '';

          if (data.price) {
            const chg = Number(data.price.change) || 0;
            const chgPct = Number(data.price.change_pct) || 0;
            const cls = chg > 0 ? 'pos' : (chg < 0 ? 'neg' : 'neu');
            const sign = chg > 0 ? '▲ +' : (chg < 0 ? '▼ ' : '');
            const signPct = chgPct > 0 ? '+' : '';

            bodyHtml += `
              <div class="quick-lookup-price-strip">
                <div class="quick-lookup-price-val">$${Number(data.price.current).toFixed(2)}</div>
                <div class="quick-lookup-change ${cls}">
                  ${sign}$${Math.abs(chg).toFixed(2)} (${signPct}${chgPct.toFixed(2)}%)
                </div>
                <div class="quick-lookup-range">
                  Range: $${Number(data.price.low).toFixed(2)} - $${Number(data.price.high).toFixed(2)} &bull; Prev: $${Number(data.price.prev_close).toFixed(2)}
                </div>
              </div>
            `;
          }

          if (data.headlines && data.headlines.length > 0) {
            bodyHtml += `
              <div class="quick-lookup-headlines-title">Recent headlines</div>
              <div class="quick-lookup-headlines-list">
                ${data.headlines.map(h => `
                  <a href="${safeHref(h.url)}" target="_blank" rel="noopener noreferrer" class="quick-lookup-news-item">
                    <div class="quick-lookup-news-headline">${escapeHtml(h.headline)}</div>
                    <div class="quick-lookup-news-meta">
                      <span class="lookup-source">${escapeHtml(h.source)}</span>
                      ${h.time_ago ? `<span>&bull;</span><span>${escapeHtml(h.time_ago)}</span>` : ''}
                      <span class="lookup-read">Read</span>
                    </div>
                  </a>
                `).join('')}
              </div>
            `;
          } else {
            bodyHtml += `
              <div class="lookup-note lookup-gap">No news headlines published in the past 7 days.</div>
            `;
          }

          bodyHtml += `
            <div class="quick-lookup-action-bar">
              <span class="tone-flat">Quote from Finnhub</span>
              <a href="news.html?q=${encodeURIComponent(data.symbol)}" class="action-link action-small">Search the feed</a>
            </div>
          `;

          body.innerHTML = bodyHtml;
        } catch (err) {
          if (err.name === 'AbortError') return;
          if (totalMatches > 0) {
            card.style.display = 'none';
            return;
          }
          card.classList.remove('loading');
          if (status) status.innerHTML = '<span class="tone-flat">Lookup Error</span>';
          body.innerHTML = `
            <div class="lookup-note">
              Unable to query live quick-lookup. <span class="lookup-small">(Endpoint active on Cloudflare Pages deployment)</span>
            </div>
          `;
        }
      }, 350);
    }

    // Close search dropdown on click outside
    document.addEventListener('click', (e) => {
      const searchWrap = document.querySelector('.search-wrapper');
      if (searchWrap && !searchWrap.contains(e.target)) {
        closeSearchDropdown();
      }
    });

    // Close search dropdown on Escape key
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        closeSearchDropdown();
      }
    });

    function initHomePage() {
      renderRecentlyViewed();
      orbit.init();
      const searchInput = document.getElementById('globalSearchInput');
      if (searchInput) {
        searchInput.addEventListener('focus', openSearchDropdown);
        searchInput.addEventListener('input', (e) => {
          handleSearchType(e.target.value);
          orbit.search(e.target.value);
        });
        searchInput.addEventListener('keydown', (e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            openFirstSearchResult();
          }
        });
      }
    }

    window.addEventListener('focus', renderRecentlyViewed);

    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', initHomePage);
    } else {
      initHomePage();
    }
  </script>
</body>
</html>
"""

# ==============================================================================
# 1B. DEDICATED ANALYTICS & TRENDS TEMPLATE (site/analytics.html)
# ==============================================================================
ANALYTICS_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0">
  <meta name="description" content="Coverage by company and category, peer performance, and pipeline health.">
  <title>StockPulse — Analytics</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' fill='%231b1a17'/%3E%3Cpath d='M6 19h6l3-9 3 13 2-4h6' fill='none' stroke='%23f6f4ee' stroke-width='2'/%3E%3C/svg%3E">
  <link rel="manifest" href="/manifest.webmanifest">
  <link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">
  <meta name="theme-color" content="#1d1d1f">
  <script src="""+CHART_JS_TAG_ATTRS+"""></script>
  <script>""" + THEME_BOOT_JS + """</script>
  <style>
""" + SHARED_CSS + """
  </style>
</head>
<body>
  <div class="app-layout">
    """ + NAVIGATION_LAYOUT_HTML + """

    <main class="app-main" id="main" tabindex="-1">
      <header class="page-header">
        <h1 class="page-title">Analytics</h1>
        <p class="page-standfirst">What we've collected, how a stock compares with its peers, and whether updates are running.</p>
      </header>

      <dl class="company-kpi-ribbon analytics-stat-row">
        <div class="company-kpi-card">
          <dt class="company-kpi-title">Stories</dt>
          <dd class="company-kpi-val">{{ stats.total }}</dd>
          <dd class="company-kpi-sub">Scored and stored</dd>
        </div>
        <div class="company-kpi-card">
          <dt class="company-kpi-title">To read first</dt>
          <dd class="company-kpi-val">{{ stats.high_priority_count }}</dd>
          <dd class="company-kpi-sub">{{ ((stats.high_priority_count / stats.total * 100) if stats.total else 0)|round(1) }}% of stories</dd>
        </div>
        <div class="company-kpi-card">
          <dt class="company-kpi-title">Companies</dt>
          <dd class="company-kpi-val">{{ watchlist_companies|length }}</dd>
          <dd class="company-kpi-sub">On the watchlist</dd>
        </div>
        <div class="company-kpi-card">
          <dt class="company-kpi-title">Categories</dt>
          <dd class="company-kpi-val">{{ stats.by_category|length }}</dd>
          <dd class="company-kpi-sub">In use across stories</dd>
        </div>
      </dl>

      <div class="analytics-grid">
        <figure class="analytics-card">
          <h2 class="fp-heading">Stories per day</h2>
          <figcaption class="econ-note">The five most-covered companies, over the last 14 days with stories.</figcaption>
          <div class="chart-canvas-container">
            <canvas id="timelineChart" role="img" aria-label="Line chart of stories per day for the five most-covered companies."></canvas>
          </div>
        </figure>

        <figure class="analytics-card">
          <h2 class="fp-heading">Stories by category</h2>
          <figcaption class="econ-note">Share of all {{ stats.total }} stories, across {{ stats.by_category|length }} categories.</figcaption>
          <div class="analytics-donut-layout">
            <div class="chart-canvas-container chart-canvas-donut">
              <canvas id="categoryChart" role="img" aria-label="Donut chart of stories by category. The list beside it has every figure."></canvas>
            </div>
            <div class="category-legend-list" id="categoryLegendList"></div>
          </div>
        </figure>
      </div>

      <section class="comparative-perf-card" aria-labelledby="analyticsPerfHeading">
        <h2 class="fp-heading" id="analyticsPerfHeading">3 months against peers and the S&amp;P 500</h2>
        <div class="analytics-perf-tools">
          <p class="econ-note">Percent change since the start of the 3 months, against up to three competitors and the S&amp;P 500.</p>
          <label class="analytics-perf-picker"><span class="filter-label">Company</span>
            <select id="perfCompanySelect" class="econ-select comparative-select" data-change="renderComparativePerformanceChart">
              {% for sec in sector_directory %}
              <optgroup label="{{ sec.name }}">
                {% for co in sec.companies %}
                <option value="{{ co.symbol }}">{{ co.symbol }} · {{ co.name }}</option>
                {% endfor %}
              </optgroup>
              {% endfor %}
            </select>
          </label>
        </div>
        <div class="perf-kpi-grid" id="perfKpiGrid"></div>
        <div class="perf-chart-box" id="perfChartContainer">
          <canvas id="comparativeChartCanvas" role="img" aria-label="Line chart of the selected company, its peers, and the S&amp;P 500. The table below has the figures."></canvas>
        </div>
        <div class="perf-table-wrap" id="perfTableContainer">
          <table class="perf-table" id="perfBreakdownTable"></table>
        </div>
      </section>

      <section class="health-section" id="health" aria-labelledby="analyticsHealthHeading">
        <h2 class="fp-heading" id="analyticsHealthHeading">Data status</h2>
        {% if latest_run %}
        <p class="health-status{% if latest_run.status != 'HEALTHY' %} is-alert{% endif %}">Last update: {{ latest_run.status|lower }}. {{ latest_run.health_message }}</p>
        <p class="econ-note">Updated {{ latest_run.run_timestamp|replace('T', ' ') }}. A typical update brings in {{ latest_run.moving_avg_raw|round|int }} items.</p>
        {% else %}
        <p class="health-status">No pipeline runs recorded yet.</p>
        {% endif %}
        <dl class="company-kpi-ribbon health-grid">
          <div class="company-kpi-card">
            <dt class="company-kpi-title">SEC filings</dt>
            <dd class="company-kpi-val">{{ latest_run.edgar_count if latest_run else '&mdash;'|safe }}</dd>
          </div>
          <div class="company-kpi-card">
            <dt class="company-kpi-title">Company releases</dt>
            <dd class="company-kpi-val">{{ latest_run.company_ir_count if latest_run else '&mdash;'|safe }}</dd>
          </div>
          <div class="company-kpi-card">
            <dt class="company-kpi-title">News stories</dt>
            <dd class="company-kpi-val">{{ latest_run.news_media_count if latest_run else '&mdash;'|safe }}</dd>
          </div>
          <div class="company-kpi-card">
            <dt class="company-kpi-title">After removing duplicates</dt>
            <dd class="company-kpi-val">{{ latest_run.total_unique if latest_run else '&mdash;'|safe }}</dd>
          </div>
          <div class="company-kpi-card">
            <dt class="company-kpi-title">To read first</dt>
            <dd class="company-kpi-val">{{ latest_run.high_impact_count if latest_run else '&mdash;'|safe }}</dd>
          </div>
        </dl>
      </section>
    </main>
  </div>

  <script>
    """ + SHARED_MOBILE_JS + """

    // =========================================================================
    // CHART.JS RICH VISUALIZATIONS WITH PER-TICKER BREAKDOWN & LEADER CALLOUTS
    // =========================================================================
    const rawChartData = {{ chart_data_json|safe }};

    function initCharts() {
      if (typeof Chart === 'undefined') return;

      const isPhone = window.innerWidth <= 480;
      const isNarrow = window.innerWidth <= 768;

      // 1. Per-Ticker Timeline Line Chart with Interactive Legend
      const ctxTimeline = document.getElementById('timelineChart')?.getContext('2d');
      if (ctxTimeline && rawChartData && rawChartData.timeline_dates && rawChartData.timeline_series) {
        const linePalette = ['--series-1', '--series-2', '--series-3', '--series-4', '--series-5', '--series-6'].map(cssColor);

        const sortedTickers = Object.keys(rawChartData.timeline_series).sort((a, b) => {
          const sumA = (rawChartData.timeline_series[a] || []).reduce((s, v) => s + v, 0);
          const sumB = (rawChartData.timeline_series[b] || []).reduce((s, v) => s + v, 0);
          return sumB - sumA;
        });

        const displayTickers = sortedTickers.slice(0, 5);

        const datasets = displayTickers.map((ticker, idx) => {
          const stroke = linePalette[idx];
          return {
            label: ticker,
            data: rawChartData.timeline_series[ticker] || [],
            backgroundColor: stroke,
            borderWidth: 0,
            borderRadius: 2,
            barPercentage: 0.7,
            categoryPercentage: 0.85,
          };
        });

        new Chart(ctxTimeline, {
          type: 'bar',
          data: {
            labels: rawChartData.timeline_dates.map(shortDay),
            datasets: datasets
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: {
              mode: 'index',
              intersect: false,
            },
            plugins: {
              legend: {
                display: true,
                position: 'top',
                align: isPhone ? 'center' : 'end',
                labels: {
                  boxWidth: 8,
                  boxHeight: 8,
                  usePointStyle: true,
                  pointStyle: 'circle',
                  font: { family: CHART_FONT, size: isPhone ? 10 : 11 },
                  color: cssColor('--text-secondary'),
                  padding: isPhone ? 6 : (isNarrow ? 8 : 14)
                }
              },
              tooltip: {
                backgroundColor: cssColor('--text-primary'),
                titleColor: cssColor('--bg-base'),
                bodyColor: cssColor('--bg-base'),
                titleFont: { family: CHART_FONT, size: 11, weight: '500' },
                bodyFont: { family: CHART_FONT, size: 11 },
                padding: 10,
                cornerRadius: 8,
                displayColors: true,
                boxWidth: 8,
                boxHeight: 8,
                usePointStyle: true
              }
            },
            scales: {
              x: {
                stacked: true,
                grid: { display: false, drawBorder: false },
                ticks: { 
                  font: { family: CHART_FONT, size: isPhone ? 8.5 : (isNarrow ? 9 : 10) }, 
                  color: cssColor('--text-muted'),
                  maxTicksLimit: isPhone ? 4 : (isNarrow ? 5 : 8),
                  autoSkip: true,
                  maxRotation: 0
                }
              },
              y: {
                stacked: true,
                beginAtZero: true,
                grid: { color: cssColor('--border-subtle'), drawBorder: false },
                ticks: { 
                  precision: 0, 
                  font: { family: CHART_FONT, size: isPhone ? 8.5 : (isNarrow ? 9 : 10) }, 
                  color: cssColor('--text-muted'), 
                  maxTicksLimit: isPhone ? 4 : 6,
                  stepSize: 1 
                }
              }
            }
          }
        });
      }

      // 2. Category Breakdown Donut Chart with Leader Line Callouts (All 10 Categories)
      const ctxCat = document.getElementById('categoryChart')?.getContext('2d');
      const catLabels = (rawChartData && (rawChartData.categories || rawChartData.category_labels)) || [];
      const catCounts = (rawChartData && rawChartData.category_counts) || [];

      if (ctxCat && catLabels.length > 0) {
        // Color follows the category, not its rank. The six usually largest categories get the six
        // series colors, arranged so neighbouring slices stay apart for color-blind readers; the
        // rest fold into one "Other" slice, and the list beside it still names each of them.
        const categoryColors = {
          'Company Announcement': '--series-2',
          'Earnings & Financials': '--series-1',
          'Product Launches & Technology': '--series-3',
          'Guidance & Commentary': '--series-6',
          'Insider Transactions': '--series-5',
          'Capital Structure & Offerings': '--series-4',
        };
        const folded = [];
        const sliceLabels = [];
        const sliceCounts = [];
        catLabels.forEach((label, idx) => {
          if (categoryColors[label]) { sliceLabels.push(label); sliceCounts.push(catCounts[idx] || 0); }
          else folded.push({ label, count: catCounts[idx] || 0 });
        });
        const otherCount = folded.reduce((a, f) => a + f.count, 0);
        if (otherCount > 0) { sliceLabels.push('Other'); sliceCounts.push(otherCount); }
        const sliceColors = sliceLabels.map(label => cssColor(categoryColors[label] || '--series-other'));

        const totalCount = catCounts.reduce((a, b) => a + b, 0) || 1;

        const donutCalloutPlugin = {
          id: 'donutCallouts',
          afterDraw(chart) {
            if (chart.width < 250) return;
            const { ctx } = chart;
            const meta = chart.getDatasetMeta(0);
            if (!meta || !meta.data) return;

            ctx.save();
            meta.data.forEach((element, i) => {
              const { x, y, startAngle, endAngle, outerRadius } = element;
              const midAngle = startAngle + (endAngle - startAngle) / 2;
              const val = chart.data.datasets[0].data[i];
              const pct = Math.round((val / totalCount) * 100);
              if (pct < 3) return;

              const cos = Math.cos(midAngle);
              const sin = Math.sin(midAngle);
              const isRight = cos >= 0;

              const r1 = outerRadius + 3;
              const r2 = outerRadius + 11;
              const sx = x + cos * r1;
              const sy = y + sin * r1;
              const ex = x + cos * r2;
              const ey = y + sin * r2;

              const horizLen = 10;
              let endHorizontalX = ex + (isRight ? horizLen : -horizLen);
              if (isRight) {
                endHorizontalX = Math.min(chart.width - 34, Math.max(ex + 4, endHorizontalX));
              } else {
                endHorizontalX = Math.max(34, Math.min(ex - 4, endHorizontalX));
              }

              ctx.beginPath();
              ctx.moveTo(sx, sy);
              ctx.lineTo(ex, ey);
              ctx.lineTo(endHorizontalX, ey);
              ctx.strokeStyle = cssColor('--text-muted');
              ctx.lineWidth = 1;
              ctx.stroke();

              ctx.textAlign = isRight ? 'left' : 'right';
              ctx.textBaseline = 'middle';
              ctx.font = `11px ${CHART_FONT}`;
              ctx.fillStyle = cssColor('--text-primary');
              ctx.fillText(`${pct}%`, endHorizontalX + (isRight ? 3 : -3), ey);
            });
            ctx.restore();
          }
        };

        new Chart(ctxCat, {
          type: 'doughnut',
          data: {
            labels: sliceLabels,
            datasets: [{
              data: sliceCounts,
              backgroundColor: sliceColors,
              borderWidth: 2,
              borderColor: cssColor('--bg-base'),
              hoverOffset: 4
            }]
          },
          plugins: [donutCalloutPlugin],
          options: {
            responsive: true,
            maintainAspectRatio: false,
            layout: {
              padding: { top: 15, bottom: 15, left: isPhone ? 15 : 45, right: isPhone ? 15 : 45 }
            },
            cutout: '64%',
            plugins: {
              legend: { display: false },
              tooltip: {
                backgroundColor: cssColor('--text-primary'),
                titleColor: cssColor('--bg-base'),
                bodyColor: cssColor('--bg-base'),
                titleFont: { family: CHART_FONT, size: 11, weight: '500' },
                bodyFont: { family: CHART_FONT, size: 11 },
                padding: 8,
                cornerRadius: 8,
                callbacks: {
                  label: function(context) {
                    const val = context.parsed || 0;
                    const pct = ((val / totalCount) * 100).toFixed(1);
                    return ` ${context.label}: ${val} items (${pct}%)`;
                  }
                }
              }
            }
          }
        });

        const legList = document.getElementById('categoryLegendList');
        if (legList) {
          const row = (label, count, color, sub) => {
            const pct = Math.round((count / totalCount) * 100);
            return `
              <div class="category-stat-row${sub ? ' is-folded' : ''}" title="${escapeHtml(label)}: ${count} (${pct}%)">
                <div class="cat-stat-left">
                  ${sub ? '' : `<span class="category-legend-dot" data-color="${escapeHtml(color)}"></span>`}
                  <span class="cat-stat-name">${escapeHtml(label)}</span>
                </div>
                <div class="cat-stat-right">
                  <span class="cat-stat-count">${count}</span>
                  <span class="cat-stat-pct">${pct}%</span>
                </div>
              </div>
            `;
          };
          let legHtml = '';
          sliceLabels.forEach((label, idx) => {
            legHtml += row(label, sliceCounts[idx], sliceColors[idx], false);
            if (label === 'Other') folded.forEach(f => { legHtml += row(f.label, f.count, '', true); });
          });
          legList.innerHTML = legHtml;
          legList.querySelectorAll('[data-color]').forEach(dot => { dot.style.background = dot.dataset.color; });
        }
      }
    }

    // =========================================================================
    // 3-MONTH COMPARATIVE STOCK PERFORMANCE VS COMPETITORS & S&P 500
    // =========================================================================
    // Each price series is sent once and the page puts the companies back together: written out per
    // company, the S&P 500 and every peer were repeated in each company that names them.
    const perfData = (raw => {
      if (!raw || !raw.series) return raw;
      const s = raw.series, companies = {};
      Object.entries(raw.companies || {}).forEach(([sym, c]) => {
        companies[sym] = Object.assign({}, c, {
          target: s[c.target], benchmark: s[c.benchmark],
          competitors: (c.competitors || []).map(x => s[x]).filter(Boolean),
        });
      });
      return Object.assign({}, raw, { companies });
    })({{ performance_data_json|safe }});
    let comparativeChartInstance = null;

    function renderComparativePerformanceChart(symbol) {
      if (!perfData || !perfData.companies) return;
      const coData = perfData.companies[symbol];
      if (!coData) return;

      const isPhone = window.innerWidth <= 480;
      const isNarrow = window.innerWidth <= 768;

      const kpiGrid = document.getElementById('perfKpiGrid');
      const table = document.getElementById('perfBreakdownTable');
      const canvas = document.getElementById('comparativeChartCanvas');
      if (!canvas) return;

      const target = coData.target;
      const comps = coData.competitors || [];
      const spy = coData.benchmark;

      const targetColor = cssColor('--text-primary');
      const compColors = [cssColor('--series-1'), cssColor('--series-2'), cssColor('--series-3')];
      const spyColor = cssColor('--text-muted');

      // 1. Populate KPI Ribbon
      if (kpiGrid && target) {
        const tgtPct = target.total_pct_change;

        const alphaPeers = coData.alpha_vs_peers;

        const spyPct = spy ? spy.total_pct_change : 0;
        const avgPeerPct = coData.avg_competitor_pct;

        kpiGrid.innerHTML = `
          <div class="perf-kpi-box">
            <div class="perf-kpi-label">${escapeHtml(symbol)} over 3 months</div>
            <div class="perf-kpi-val ${tgtPct >= 0 ? 'tone-up' : 'tone-down'}">${tgtPct >= 0 ? '+' : ''}${tgtPct.toFixed(2)}%</div>
            <div class="perf-kpi-sub">Latest: $${target.latest_price.toFixed(2)}</div>
          </div>
          <div class="perf-kpi-box">
            <div class="perf-kpi-label">Peers on average</div>
            <div class="perf-kpi-val ${avgPeerPct >= 0 ? 'tone-up' : 'tone-down'}\">${avgPeerPct >= 0 ? '+' : ''}${avgPeerPct.toFixed(2)}%</div>
            <div class="perf-kpi-sub">${escapeHtml(comps.map(c => c.symbol).join(', ') || 'None')}</div>
          </div>
          <div class="perf-kpi-box">
            <div class="perf-kpi-label">S&P 500 (SPY)</div>
            <div class="perf-kpi-val ${spyPct >= 0 ? 'tone-up' : 'tone-down'}\">${spyPct >= 0 ? '+' : ''}${spyPct.toFixed(2)}%</div>
            <div class="perf-kpi-sub">The wider market</div>
          </div>
          <div class="perf-kpi-box">
            <div class="perf-kpi-label">Compared with peers</div>
            <div class="perf-kpi-val ${alphaPeers >= 0 ? 'tone-up' : 'tone-down'}">${alphaPeers >= 0 ? '+' : ''}${alphaPeers.toFixed(2)}%</div>
            <div class="perf-kpi-sub tone-strong ${coData.assessment_type === 'positive' ? 'tone-up' : (coData.assessment_type === 'negative' ? 'tone-down' : 'tone-flat')}">${escapeHtml(plainAssessment(coData.assessment))}</div>
          </div>
        `;
      }

      // 2. Populate Table
      if (table && target) {
        let rowsHtml = `
          <thead>
            <tr>
              <th>Name</th>
              <th>Role</th>
              <th>Start</th>
              <th>Latest</th>
              <th>Change</th>
              <th>Against ${escapeHtml(symbol)}</th>
            </tr>
          </thead>
          <tbody>
            <tr class="perf-row-target">
              <td><span class="ticker-badge ticker-${escapeHtml(symbol)}">${escapeHtml(symbol)}</span> ${escapeHtml(coData.name)}</td>
              <td>This company</td>
              <td class="perf-num">$${target.base_price.toFixed(2)}</td>
              <td class="perf-num">$${target.latest_price.toFixed(2)}</td>
              <td class="perf-num ${target.total_pct_change >= 0 ? 'tone-up' : 'tone-down'}\">${target.total_pct_change >= 0 ? '+' : ''}${target.total_pct_change.toFixed(2)}%</td>
              <td class="perf-num">&mdash;</td>
            </tr>
        `;

        comps.forEach((c, idx) => {
          const delta = (c.total_pct_change - target.total_pct_change).toFixed(2);
          rowsHtml += `
            <tr>
              <td><a href="${companyHref(c.symbol)}" class="ticker-badge action-small">${escapeHtml(c.symbol)}</a></td>
              <td>Peer</td>
              <td class="perf-num">$${c.base_price.toFixed(2)}</td>
              <td class="perf-num">$${c.latest_price.toFixed(2)}</td>
              <td class="perf-num ${c.total_pct_change >= 0 ? 'tone-up' : 'tone-down'}\">${c.total_pct_change >= 0 ? '+' : ''}${c.total_pct_change.toFixed(2)}%</td>
              <td class="perf-num ${delta >= 0 ? 'tone-up' : 'tone-down'}\">${delta >= 0 ? '+' : ''}${delta}%</td>
            </tr>
          `;
        });

        if (spy) {
          const spyDelta = (spy.total_pct_change - target.total_pct_change).toFixed(2);
          rowsHtml += `
            <tr>
              <td><span class="ticker-badge">SPY</span> S&amp;P 500 ETF</td>
              <td>Benchmark</td>
              <td class="perf-num">$${spy.base_price.toFixed(2)}</td>
              <td class="perf-num">$${spy.latest_price.toFixed(2)}</td>
              <td class="perf-num ${spy.total_pct_change >= 0 ? 'tone-up' : 'tone-down'}\">${spy.total_pct_change >= 0 ? '+' : ''}${spy.total_pct_change.toFixed(2)}%</td>
              <td class="perf-num ${spyDelta >= 0 ? 'tone-up' : 'tone-down'}\">${spyDelta >= 0 ? '+' : ''}${spyDelta}%</td>
            </tr>
          `;
        }

        rowsHtml += `</tbody>`;
        table.innerHTML = rowsHtml;
      }

      // 3. Render Chart.js
      if (comparativeChartInstance) {
        comparativeChartInstance.destroy();
      }

      if (!target || !target.series) return;
      const labels = target.series.map(pt => shortDay(pt.date));

      const datasets = [
        {
          label: symbol,
          data: target.series.map(pt => pt.pct_change),
          borderColor: targetColor,
          borderWidth: 2.5,
          fill: false,
          tension: 0.15,
          pointRadius: 0,
          pointHoverRadius: 5,
        }
      ];

      comps.forEach((c, idx) => {
        const color = compColors[idx % compColors.length];
        datasets.push({
          label: c.symbol,
          data: c.series.map(pt => pt.pct_change),
          borderColor: color,
          borderWidth: 1.5,
          fill: false,
          tension: 0.15,
          pointRadius: 0,
          pointHoverRadius: 4,
        });
      });

      if (spy && spy.series) {
        datasets.push({
          label: 'S&P 500 (SPY)',
          data: spy.series.map(pt => pt.pct_change),
          borderColor: spyColor,
          borderWidth: isPhone ? 1.5 : 2,
          borderDash: [5, 5],
          fill: false,
          tension: 0.25,
          pointRadius: 0,
          pointHoverRadius: 4,
        });
      }

      comparativeChartInstance = new Chart(canvas, {
        type: 'line',
        data: { labels, datasets },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          interaction: { mode: 'index', intersect: false },
          plugins: {
            legend: {
              display: true,
              position: 'top',
              align: isPhone ? 'center' : 'end',
              labels: {
                boxWidth: isPhone ? 10 : 14,
                boxHeight: 3,
                font: { family: CHART_FONT, size: isPhone ? 10 : 11 },
                color: cssColor('--text-secondary'),
                padding: isPhone ? 6 : 10
              }
            },
            tooltip: {
              backgroundColor: cssColor('--text-primary'),
              titleColor: cssColor('--bg-base'),
              bodyColor: cssColor('--bg-base'),
              titleFont: { family: CHART_FONT, size: 12, weight: '500' },
              bodyFont: { family: CHART_FONT, size: 11 },
              padding: 10,
              cornerRadius: 8,
              callbacks: {
                label: function(context) {
                  return `${context.dataset.label}: ${context.parsed.y >= 0 ? '+' : ''}${context.parsed.y.toFixed(2)}%`;
                }
              }
            }
          },
          scales: {
            x: {
              grid: { display: false },
              ticks: {
                maxTicksLimit: isPhone ? 4 : (isNarrow ? 5 : 8),
                font: { family: CHART_FONT, size: isPhone ? 8.5 : 10 },
                color: cssColor('--text-muted'),
                maxRotation: 0
              }
            },
            y: {
              grid: { color: cssColor('--border-subtle') },
              ticks: {
                callback: function(val) { return (val >= 0 ? '+' : '') + val + '%'; },
                font: { family: CHART_FONT, size: isPhone ? 8.5 : 10 },
                color: cssColor('--text-muted'),
                maxTicksLimit: isPhone ? 4 : 6
              }
            }
          }
        }
      });
    }

    function initAnalyticsPage() {
      initCharts();
      renderComparativePerformanceChart('NVDA');
    }

    function redrawAnalyticsCharts() {
      if (typeof Chart === 'undefined') return;
      Object.values(Chart.instances).forEach(chart => chart.destroy());
      comparativeChartInstance = null;
      initCharts();
      renderComparativePerformanceChart(document.getElementById('perfCompanySelect')?.value || 'NVDA');
    }

    document.addEventListener('themechange', redrawAnalyticsCharts);

    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', initAnalyticsPage);
    } else {
      initAnalyticsPage();
    }
  </script>
</body>
</html>
"""

# ==============================================================================
# 2. INTELLIGENCE FEED TEMPLATE (site/news.html)
# ==============================================================================
NEWS_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0">
  <meta name="description" content="Every story on your watchlist, ranked by importance, with filters and summaries.">
  <title>StockPulse — The feed</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%231d1d1f'/%3E%3Cpath d='M6 19h6l3-9 3 13 2-4h6' fill='none' stroke='%23ffffff' stroke-width='2'/%3E%3C/svg%3E">
  <link rel="manifest" href="/manifest.webmanifest">
  <link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">
  <meta name="theme-color" content="#1d1d1f">
  <script>""" + THEME_BOOT_JS + """</script>
  <style>
""" + SHARED_CSS + """
  </style>
</head>
<body class="page-feed">
  <div class="app-layout">
    """ + NAVIGATION_LAYOUT_HTML + """

    <main class="app-main" id="main" tabindex="-1">
      <header class="page-header">
        <h1 class="page-title">The feed</h1>
        <p class="page-standfirst" id="feedLine">{{ feed_items|length }} {{ 'story' if feed_items|length == 1 else 'stories' }} from the last {{ feed_days }} days. The few worth reading first, then everything else grouped by company.</p>
      </header>

      <div class="view-tabs view-tabs-left" role="tablist" aria-label="Which stories to show">
        <button class="view-tab" role="tab" type="button" data-view="foryou" data-click="setView" aria-selected="false">For you</button>
        <button class="view-tab active" role="tab" type="button" data-view="all" data-click="setView" aria-selected="true">Everything</button>
      </div>
      <p class="follow-footer" id="feedFollowLine" hidden><span data-follow-count></span> · <a href="settings.html">Edit</a> · <button class="link-btn" type="button" data-click="copySetupLink">Copy setup link</button></p>

      <div class="feed-toolbar">
        <div class="feed-toolbar-top">
          <input type="search" id="searchInput" class="feed-search" aria-label="Search the feed" placeholder="Search a company, ticker or topic" data-input="filterItems">
          <div class="feed-sort" role="group" aria-label="Order">
            <button class="feed-sort-btn active" id="sortScoreBtn" type="button" data-click="sortRows" data-sort="score" aria-pressed="true">Important</button>
            <button class="feed-sort-btn" id="sortDateBtn" type="button" data-click="sortRows" data-sort="date" aria-pressed="false">Newest</button>
          </div>
        </div>
        <div class="kind-bar" id="feedKinds" role="group" aria-label="Kind of story">
          <button class="filter-btn active" type="button" data-kind="ALL" data-click="setFeedKind">All</button>
          {% for key, label in [('results', 'Results'), ('news', 'News'), ('releases', 'Press releases'), ('insider', 'Insider trades'), ('filings', 'Other filings')] %}
          <button class="filter-btn" type="button" data-kind="{{ key }}" data-click="setFeedKind">{{ label }} <span class="pill-count" data-kind-count="{{ key }}"></span></button>
          {% endfor %}
        </div>
        <p class="feed-filter-line" id="feedFilterLine" aria-live="polite" hidden><span id="feedResultCount"></span> <button class="feed-clear" id="feedClearFilters" type="button" data-click="clearFeedFilters">Show everything</button></p>
      </div>

      <div class="feed-list" id="newsBody">
        {% for item in feed_first %}
        <article class="news-row{% if item.score >= 7.0 %} is-high{% if loop.index <= 3 %} is-lead{% endif %}{% endif %}"
            data-score="{{ item.score }}"
            data-date="{{ item.published_date }}"
            data-ticker="{{ item.ticker }}"
            data-tickers="{{ item.ticker }}{% if item.related_tickers_list %},{{ item.related_tickers_list|join(',') }}{% endif %}"
            data-sector="{{ item.macro_sector }}"
            data-source="{{ item.source }}"
            data-category="{{ item.category }}">
          <a href="{{ company_url(item.ticker) }}" class="ticker-badge" title="{{ item.company_name }}">{{ item.ticker }}</a>
          <div class="feed-body">
            <h3 class="feed-headline"><a href="{{ safe_url(item.url, '#') }}" target="_blank" rel="noopener noreferrer">{{ item.clean_headline }}</a></h3>
            {% if item.story_text %}<p class="feed-summary">{{ figures(item.story_text) }}</p>{% endif %}{% if item.ai_summary %}<p class="feed-takeaway">{{ figures(item.ai_summary) }}</p>{% endif %}
            <p class="follow-reason" hidden></p>
            <details class="feed-details">
              <summary><span class="feed-meta">{% if item.is_opinion %}Opinion · {% endif %}{{ item.kind_label or item.category }} · {{ source_line(item) }}</span></summary>
              <div class="feed-details-body">
                {% if item.cross_references_list %}
                <p class="feed-detail-label">Also relevant to {{ item.cross_references_list|length }} {{ 'company' if item.cross_references_list|length == 1 else 'companies' }}</p>
                <ul class="feed-refs">
                  {% for ref in item.cross_references_list %}
                  <li><a href="{{ company_url(ref.related_ticker) }}" class="ticker-badge">{{ ref.related_ticker }}</a> {{ ref.impact_note }}</li>
                  {% endfor %}
                </ul>
                {% endif %}
                {% if item.score_breakdown %}<p class="feed-detail-label">How it scored: {{ item.score }}</p><p class="feed-breakdown">{{ plain_breakdown(item.score_breakdown) }}</p>{% endif %}
                <a href="{{ safe_url(item.url, '#') }}" target="_blank" rel="noopener noreferrer" class="home-more">{% if item.source == 'sec_edgar' %}Read the filing{% elif item.source == 'company_ir' %}Read the release{% else %}Read the article{% endif %}</a>
              </div>
            </details>
          </div>
          <span class="date-cell">{{ short_date(item.published_date) }}</span>
        </article>
        {% endfor %}
        <p class="home-empty" id="feedEmpty" hidden>No stories match.</p>
      </div>
    </main>
  </div>

  <script type="application/json" id="feedData">{{ feed_json|safe }}</script>
  <script>
    """ + SHARED_MOBILE_JS + """

    // The feed's stories arrive as data, and only the rows on screen are built, so the page stays
    // quick however many companies there are. The rows the server wrote are what shows without JavaScript.
    let FEED = [];
    try { FEED = JSON.parse(document.getElementById('feedData')?.textContent || '[]'); } catch (e) { FEED = []; }
    FEED.forEach(it => {
      it.tickers = [it.ticker, ...(it.related || [])];
      it.search = [it.ticker, it.company, it.sector, it.category, it.source_label, it.form, it.headline,
        it.text, ...(it.refs || []).map(r => r.join(' '))].join(' ').toLowerCase();
    });

    let currentTicker = 'ALL';
    let currentKind = 'ALL';
    let currentOrder = 'score';
    // How many extra rows each list shows after "Show more".
    const extraRows = new Map();
    const MORE_STEP = 50;
    const UNBANDED_FIRST = 60;
    // Read first: the few stories that matter most, one per company so a busy name can't fill it.
    const FIRST_MAX = 8;
    const FIRST_MIN_SCORE = 7;
    // Everything else, one row per company, a page of companies at a time.
    const COMPANY_PAGE = 30;
    const COMPANY_STEP = 30;

    // ---- What's new since the last visit ----
    // The same record Home keeps, so opening either page first counts the same visit.
    let previousVisit = '';
    (function readPreviousVisit() {
      const now = new Date().toISOString().slice(0, 19).replace('T', ' ');
      try {
        let prev = sessionStorage.getItem('stockpulse_prev_visit');
        if (prev === null) {
          prev = localStorage.getItem('stockpulse_last_visit') || '';
          sessionStorage.setItem('stockpulse_prev_visit', prev);
        }
        localStorage.setItem('stockpulse_last_visit', now);
        previousVisit = /^\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2}$/.test(prev) ? prev : '';
      } catch (e) { previousVisit = ''; }
    })();
    function isNew(it) {
      return Boolean(previousVisit && it.created && it.created > previousVisit);
    }

    // The kind of story: the same five kinds Your feed uses, always on show above the list.
    function setFeedKind(kind, btn) {
      currentKind = kind === 'ALL' || Object.prototype.hasOwnProperty.call(STORY_TYPES, kind) ? kind : 'ALL';
      document.querySelectorAll('#feedKinds .filter-btn').forEach(b => {
        const on = b.dataset.kind === currentKind;
        b.classList.toggle('active', on);
        b.setAttribute('aria-pressed', String(on));
      });
      filterItems();
    }

    // How many stories of each kind the feed holds, beside each choice.
    function showKindCounts() {
      const counts = {};
      FEED.forEach(it => { const kind = storyType(it.source, it.category); counts[kind] = (counts[kind] || 0) + 1; });
      document.querySelectorAll('[data-kind-count]').forEach(el => {
        const count = counts[el.dataset.kindCount] || 0;
        el.textContent = String(count);
        // A kind with nothing in it right now isn't offered.
        el.closest('.filter-btn').hidden = count === 0;
      });
    }
    document.addEventListener('DOMContentLoaded', showKindCounts);

    function setTickerFilter(ticker) {
      currentTicker = ticker;
      filterItems();
    }

    function filtersActive() {
      const q = (document.getElementById('searchInput')?.value || '').trim();
      return Boolean(q) || currentTicker !== 'ALL' || currentKind !== 'ALL';
    }

    function clearFeedFilters() {
      const box = document.getElementById('searchInput');
      if (box) box.value = '';
      currentTicker = 'ALL';
      setFeedKind('ALL');
    }

    // Any change to what's shown starts the list from the top again.
    function filterItems() {
      extraRows.clear();
      renderFeed();
    }

    function matchingStories() {
      const q = (document.getElementById('searchInput')?.value || '').toLowerCase().trim();
      const forYou = currentView() === 'foryou';
      const hidden = hiddenTypes();
      const follows = followedSet();
      const list = FEED.filter(it =>
        (currentTicker === 'ALL' || it.tickers.includes(currentTicker))
        && (currentKind === 'ALL' || storyType(it.source, it.category) === currentKind)
        && (!q || it.search.includes(q))
        && (!forYou || (it.tickers.some(t => follows.has(t)) && !hidden.has(storyType(it.source, it.category)))));
      // For you leans toward what this browser has seen you read; Everything never does.
      const rank = forYou ? readingRanker() : () => ({ boost: 0, often: false });
      list.forEach(it => { it.read = rank(it.ticker, storyType(it.source, it.category)); });
      const byScore = (a, b) => ((b.score + b.read.boost) - (a.score + a.read.boost)) || b.date.localeCompare(a.date);
      const byDate = (a, b) => b.date.localeCompare(a.date) || (b.score - a.score);
      return list.sort(currentOrder === 'score' ? byScore : byDate);
    }

    function dayLabel(key) {
      const parts = key.split('-').map(Number);
      return new Date(parts[0], parts[1] - 1, parts[2]).toLocaleDateString('en-US', { weekday: 'long', month: 'short', day: 'numeric' });
    }

    function readLabel(it) {
      return it.source === 'sec_edgar' ? 'Read the filing' : (it.source === 'company_ir' ? 'Read the release' : 'Read the article');
    }

    function metaText(it) {
      return [it.opinion ? 'Opinion' : '', it.label || it.category, it.via].filter(Boolean).join(' · ');
    }

    // The same markup the server writes for a row, plus the other stories about the same company
    // folded underneath when the list is grouped.
    function feedRowHtml(it, lead, forYou, also) {
      const reason = forYou ? forYouReason(it.ticker, it.tickers, it.read && it.read.often) : '';
      const refs = it.refs || [];
      const others = also || [];
      const name = it.company ? it.company.replace(/,?\\s+(?:and\\s+)?(?:Inc|Incorporated|Corporation|Corp|Co|Company|plc|Ltd)\\.?$/i, '').replace(/^The\\s+/, '') : it.ticker;
      return `
        <article class="news-row${it.score >= 7 ? ' is-high' : ''}${lead ? ' is-lead' : ''}${it.opinion ? ' is-opinion' : ''}" data-match="1" data-score="${escapeHtml(it.score)}" data-date="${escapeHtml(it.date)}" data-ticker="${escapeHtml(it.ticker)}" data-tickers="${escapeHtml(it.tickers.join(','))}" data-sector="${escapeHtml(it.sector)}" data-source="${escapeHtml(it.source)}" data-category="${escapeHtml(it.category)}">
          <a href="${companyHref(it.ticker)}" class="ticker-badge" title="${escapeHtml(it.company)}">${escapeHtml(it.ticker)}</a>
          <div class="feed-body">
            <h3 class="feed-headline">${isNew(it) ? '<span class="feed-new">New</span>' : ''}<a href="${safeHref(it.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(it.headline)}</a></h3>
            ${it.text ? `<p class="feed-summary">${figuresHtml(it.text)}</p>` : ''}${it.ai ? `<p class="feed-takeaway">${figuresHtml(it.ai)}</p>` : ''}
            <p class="follow-reason"${reason ? '' : ' hidden'}>${escapeHtml(reason)}</p>
            <details class="feed-details">
              <summary><span class="feed-meta">${escapeHtml(metaText(it))}</span></summary>
              <div class="feed-details-body">
                ${refs.length ? `<p class="feed-detail-label">Also relevant to ${plural(refs.length, 'company', 'companies')}</p>
                <ul class="feed-refs">${refs.map(([t, note]) => `<li><a href="${companyHref(t)}" class="ticker-badge">${escapeHtml(t)}</a> ${escapeHtml(note)}</li>`).join('')}</ul>` : ''}
                ${it.breakdown ? `<p class="feed-detail-label">How it scored: ${escapeHtml(it.score)}</p><p class="feed-breakdown">${escapeHtml(it.breakdown)}</p>` : ''}
                <a href="${safeHref(it.url)}" target="_blank" rel="noopener noreferrer" class="home-more">${readLabel(it)}</a>
              </div>
            </details>
            ${others.length ? `<details class="feed-also">
              <summary>${others.length} more about ${escapeHtml(name)}${others.some(isNew) ? `, ${others.filter(isNew).length} new` : ''}</summary>
              <ul class="feed-also-list">${others.map(o => `<li>${isNew(o) ? '<span class="feed-new">New</span>' : ''}<a href="${safeHref(o.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(o.headline)}</a> <span class="feed-also-meta">${escapeHtml([o.opinion ? 'Opinion' : '', o.via, shortDay(o.date)].filter(Boolean).join(' · '))}</span></li>`).join('')}</ul>
            </details>` : ''}
          </div>
          <span class="date-cell">${escapeHtml(shortDay(it.date))}</span>
        </article>`;
    }

    function groupHtml(key, label, note) {
      return `<div class="feed-group" data-key="${escapeHtml(key)}"><h2 class="feed-group-title">${escapeHtml(label)}</h2><span class="feed-group-note">${escapeHtml(note)}</span></div>`;
    }

    function moreHtml(key, hiddenCount, step, noun) {
      return `<button class="feed-more" type="button" data-key="${escapeHtml(key)}" aria-expanded="false">Show ${Math.min(hiddenCount, step)} more${noun ? ' ' + noun : ''}</button>`;
    }

    // The few stories worth reading first: the most important, one per company.
    function pickFirst(stories) {
      const first = [];
      const used = new Set();
      stories.forEach(it => {
        if (first.length >= FIRST_MAX || it.score < FIRST_MIN_SCORE || used.has(it.ticker)) return;
        used.add(it.ticker);
        first.push(it);
      });
      return first;
    }

    // One group per company, in the order of its most important story.
    function byCompany(stories) {
      const groups = new Map();
      stories.forEach(it => {
        if (!groups.has(it.ticker)) groups.set(it.ticker, []);
        groups.get(it.ticker).push(it);
      });
      return [...groups.values()];
    }

    function renderLine(stories, first) {
      const line = document.getElementById('feedLine');
      if (!line) return;
      const fresh = stories.filter(isNew).length;
      const total = `${plural(FEED.length, 'story', 'stories')} from the last {{ feed_days }} days`;
      if (fresh) {
        const firstNew = first.filter(isNew).length;
        line.textContent = `${plural(fresh, 'new story', 'new stories')} since you were last here${firstNew ? `, ${firstNew} worth reading first` : ''}. ${total}.`;
      } else if (previousVisit) {
        line.textContent = `Nothing new since you were last here. ${total}.`;
      } else {
        line.textContent = `${total}. The few worth reading first, then everything else grouped by company.`;
      }
    }

    // Edited (by importance, nothing filtered): Read first, then one row per company.
    // Otherwise the matches in order, a page at a time.
    function renderFeed() {
      const body = document.getElementById('newsBody');
      const empty = document.getElementById('feedEmpty');
      if (!body || !empty) return;
      const forYou = currentView() === 'foryou';
      const line = document.getElementById('feedFollowLine');
      if (line) line.hidden = !forYou;

      const stories = matchingStories();
      const active = filtersActive();
      const edited = currentOrder === 'score' && !active;
      let html = '';

      if (edited) {
        const first = pickFirst(stories);
        renderLine(stories, first);
        if (first.length) {
          html += groupHtml('first', 'Read first', `${first.length} of ${plural(stories.length, 'story', 'stories')}, one per company`);
          first.forEach((it, i) => { html += feedRowHtml(it, i === 0, forYou); });
        }
        const rest = stories.filter(it => !first.includes(it));
        const groups = byCompany(rest);
        const show = Math.min(groups.length, COMPANY_PAGE + (extraRows.get('companies') || 0));
        if (groups.length) {
          html += groupHtml('companies', 'Everything else', `${plural(rest.length, 'story', 'stories')} from ${plural(groups.length, 'company', 'companies')}`);
          groups.slice(0, show).forEach(g => { html += feedRowHtml(g[0], false, forYou, g.slice(1)); });
          if (groups.length > show) html += moreHtml('companies', groups.length - show, COMPANY_STEP, 'companies');
        }
      } else {
        renderLine(stories, []);
        let budget = UNBANDED_FIRST + (extraRows.get('all') || 0);
        let lastDay = '';
        stories.slice(0, budget).forEach(it => {
          if (currentOrder === 'date' && it.date !== lastDay) {
            lastDay = it.date;
            html += groupHtml(it.date, dayLabel(it.date), plural(stories.filter(s => s.date === it.date).length, 'story', 'stories'));
          }
          html += feedRowHtml(it, false, forYou);
        });
        if (stories.length > budget) html += moreHtml('all', stories.length - budget, MORE_STEP, '');
      }

      body.innerHTML = html;
      body.append(empty);

      const countEl = document.getElementById('feedResultCount');
      if (countEl) countEl.textContent = `${stories.length} of ${plural(FEED.length, 'story', 'stories')}${currentTicker !== 'ALL' ? ` about ${currentTicker}` : ''}`;
      const filterLine = document.getElementById('feedFilterLine');
      if (filterLine) filterLine.hidden = !active;
      empty.hidden = stories.length !== 0;
      empty.innerHTML = forYou && !followsAnything()
        ? 'You aren’t following anything yet. Pick companies or sectors in <a href="settings.html">Your feed</a>, or switch to Everything.'
        : (forYou && hiddenTypes().size
          ? 'No stories match. Some story types are hidden in <a href="settings.html">Your feed</a>.'
          : 'No stories match.');
    }

    document.getElementById('newsBody')?.addEventListener('click', e => {
      const btn = e.target.closest('.feed-more');
      if (!btn) return;
      const key = btn.dataset.key;
      extraRows.set(key, (extraRows.get(key) || 0) + (key === 'companies' ? COMPANY_STEP : MORE_STEP));
      renderFeed();
      document.querySelector(`.feed-more[data-key="${CSS.escape(key)}"]`)?.focus({ preventScroll: true });
    });

    function sortRows(criterion) {
      currentOrder = criterion === 'date' ? 'date' : 'score';
      [['sortScoreBtn', 'score'], ['sortDateBtn', 'date']].forEach(([id, order]) => {
        const btn = document.getElementById(id);
        if (!btn) return;
        btn.classList.toggle('active', currentOrder === order);
        btn.setAttribute('aria-pressed', String(currentOrder === order));
      });
      filterItems();
    }

    // URL parameter auto-filter (?ticker=NVDA or ?q=keyword)
    window.addEventListener('DOMContentLoaded', () => {
      const params = new URLSearchParams(window.location.search);
      const urlTicker = params.get('ticker');
      const urlQ = params.get('q');

      // Only a company on the watchlist can filter; anything else from the URL is ignored.
      if (urlTicker && KNOWN_SYMBOLS.has(urlTicker.toUpperCase())) {
        currentTicker = urlTicker.toUpperCase();
      }
      if (urlQ) {
        const searchBox = document.getElementById('searchInput');
        if (searchBox) {
          searchBox.value = urlQ;
        }
      }
      sortRows('score');
    });

    document.addEventListener('followchange', () => filterItems());
  </script>
</body>
</html>
"""

# ==============================================================================
# 3. FORTHCOMING CORPORATE CALENDAR TEMPLATE (site/calendar.html)
# ==============================================================================
CALENDAR_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0">
  <meta name="description" content="Upcoming earnings calls, dividends, conferences, and SEC deadlines for your watchlist.">
  <title>StockPulse — Calendar</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%231d1d1f'/%3E%3Cpath d='M6 19h6l3-9 3 13 2-4h6' fill='none' stroke='%23ffffff' stroke-width='2'/%3E%3C/svg%3E">
  <link rel="manifest" href="/manifest.webmanifest">
  <link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">
  <meta name="theme-color" content="#1d1d1f">
  <script>""" + THEME_BOOT_JS + """</script>
  <style>
""" + SHARED_CSS + """
  </style>
</head>
<body>
  <div class="app-layout">
    """ + NAVIGATION_LAYOUT_HTML + """

    <main class="app-main" id="main" tabindex="-1">
      <header class="page-header">
        <h1 class="page-title">Calendar</h1>
        <p class="page-standfirst">
          {% if agenda.first %}<span id="calendarSummary">{{ agenda.count }} {{ 'date' if agenda.count == 1 else 'dates' }} ahead. Next: {{ agenda.first.company }} {{ agenda.first.title|lower }}, {{ agenda.first.relative|lower }}.</span>
          {% else %}Nothing scheduled yet.{% endif %}
        </p>
      </header>

      <div class="view-tabs view-tabs-left" role="tablist" aria-label="Which events to show">
        <button class="view-tab" role="tab" type="button" data-view="foryou" data-click="setView" aria-selected="false">For you</button>
        <button class="view-tab active" role="tab" type="button" data-view="all" data-click="setView" aria-selected="true">Everything</button>
      </div>

      <div class="agenda-filters filter-options" role="group" aria-label="Kind of event">
        <button class="filter-btn active agenda-filter" type="button" data-val="ALL" data-click="filterCalendar">All</button>
        <button class="filter-btn agenda-filter" type="button" data-val="earnings" data-click="filterCalendar"><i class="agenda-key is-earnings"></i>Earnings</button>
        <button class="filter-btn agenda-filter" type="button" data-val="dividend" data-click="filterCalendar"><i class="agenda-key is-dividend"></i>Dividends</button>
        <button class="filter-btn agenda-filter" type="button" data-val="sec" data-click="filterCalendar"><i class="agenda-key is-sec"></i>Report deadlines</button>
        <button class="filter-btn agenda-filter" type="button" data-val="conference" data-click="filterCalendar"><i class="agenda-key is-conference"></i>Conferences</button>
      </div>

      <div id="calendarGrid" class="agenda">
        {% for section in agenda.sections %}
        <section class="agenda-section"{% if section.week %} data-week="{{ section.week }}"{% endif %}>
          <h2 class="agenda-heading">{{ section.label }}</h2>
          {% for day in section.days %}
          <div class="agenda-day{% if day.is_today %} is-today{% endif %}" data-date="{{ day.date }}">
            <p class="agenda-date" aria-label="{{ day.weekday }} {{ day.month }} {{ day.day }}"><span class="agenda-wd">{{ day.weekday }}</span><span class="agenda-dn">{{ day.day }}</span><span class="agenda-mo">{{ day.month }}</span></p>
            <ul class="agenda-events">
              {% for ev in day.events %}
              <li class="agenda-event is-{{ ev.type }}" id="{{ ev.id }}" data-type="{{ ev.type }}" data-ticker="{{ ev.ticker }}" data-date="{{ ev.date }}" data-what="{{ ev.company }} {{ ev.title|lower }}">
                <div class="agenda-main">
                  <p class="agenda-title">{{ ev.title }}{% if ev.estimated %} <span class="agenda-est">estimated</span>{% endif %}</p>
                  <p class="agenda-co"><a href="{{ company_url(ev.ticker) }}">{{ ev.company }}</a> · {{ ev.ticker }} · <span data-rel-date="{{ ev.date }}">{{ ev.relative }}</span></p>
                  <p class="agenda-source">{% if ev.estimated %}Worked out from SEC filing deadlines, not announced by the company.{% else %}From “{{ ev.headline }}”{% endif %}{% if ev.url and ev.url.startswith('http') %} <a href="{{ safe_url(ev.url) }}" target="_blank" rel="noopener noreferrer">{% if ev.estimated %}SEC filings{% else %}Source{% endif %}</a>{% endif %}</p>
                  <p class="follow-reason" hidden></p>
                </div>
                <button class="agenda-add" type="button" data-click="addToCalendar" data-ics-title="{{ ev.company }} {{ ev.title|lower }}{% if ev.estimated %} (estimated){% endif %}" data-ics-date="{{ ev.date }}" data-ics-url="{{ safe_url(ev.url, '') }}" data-ics-id="{{ ev.id }}-{{ ev.ticker }}">Add to calendar</button>
              </li>
              {% endfor %}
            </ul>
          </div>
          {% endfor %}
        </section>
        {% endfor %}
        <p class="home-empty" id="calendarEmpty"{% if agenda.count %} hidden{% endif %}>{% if agenda.count %}No events match.{% else %}No upcoming events. They appear here after the next pipeline run.{% endif %}</p>
      </div>
    </main>
  </div>

  <script>
    """ + SHARED_MOBILE_JS + """

    let calendarType = 'ALL';

    function filterCalendar(type, btn) {
      calendarType = type;
      document.querySelectorAll('.agenda-filter').forEach(b => b.classList.toggle('active', b === btn));
      applyCalendar();
    }

    // For you narrows to followed companies; the kind chips narrow by type. Empty days and sections fold away.
    function applyCalendar() {
      const forYou = currentView() === 'foryou';
      const follows = followedSet();
      const today = todayKey();
      let shown = 0;
      document.querySelectorAll('.agenda-event').forEach(ev => {
        const typeOk = calendarType === 'ALL' || ev.dataset.type === calendarType;
        const followOk = !forYou || follows.has(ev.dataset.ticker);
        const ahead = (ev.dataset.date || '') >= today;  // the page may be a day or two old
        ev.hidden = !(typeOk && followOk && ahead);
        if (!ev.hidden) shown += 1;
        const why = ev.querySelector('.follow-reason');
        if (why) {
          why.textContent = forYou ? followReason(ev.dataset.ticker, []) : '';
          why.hidden = !why.textContent;
        }
      });
      document.querySelectorAll('.agenda-day').forEach(day => { day.hidden = !day.querySelector('.agenda-event:not([hidden])'); });
      document.querySelectorAll('.agenda-section').forEach(sec => { sec.hidden = !sec.querySelector('.agenda-day:not([hidden])'); });
      document.querySelectorAll('.agenda-day').forEach(day => day.classList.toggle('is-today', day.dataset.date === today));
      document.querySelectorAll('.agenda-section[data-week]').forEach(sec => {
        const weeks = Math.round((daysFromToday(sec.dataset.week) + (new Date().getDay() + 6) % 7) / 7);
        const heading = sec.querySelector('.agenda-heading');
        if (heading && weeks === 0) heading.textContent = 'This week';
        if (heading && weeks === 1) heading.textContent = 'Next week';
      });
      const ahead = [...document.querySelectorAll('.agenda-event')].filter(ev => (ev.dataset.date || '') >= today);
      const summary = document.getElementById('calendarSummary');
      if (summary) {
        summary.textContent = ahead.length
          ? `${ahead.length} ${ahead.length === 1 ? 'date' : 'dates'} ahead. Next: ${ahead[0].dataset.what}, ${relativeDay(ahead[0].dataset.date).toLowerCase()}.`
          : 'Nothing scheduled yet.';
      }
      const empty = document.getElementById('calendarEmpty');
      if (empty && document.querySelector('.agenda-event')) {
        empty.hidden = shown > 0;
        empty.innerHTML = forYou && !followsAnything()
          ? 'You aren’t following anything yet. Pick companies or sectors in <a href="settings.html">Your feed</a>, or switch to Everything.'
          : (forYou ? 'Nothing scheduled for what you follow yet. Everything has every date.' : 'No events match.');
      }
    }

    // An all-day event file the phone or computer calendar opens. Built here, so nothing is uploaded.
    function icsText(value) {
      return String(value || '').replace(/[\\\\;,]/g, m => '\\\\' + m).replace(/[\\r\\n]+/g, ' ');
    }

    function addToCalendar(btn) {
      const iso = btn.dataset.icsDate || '';
      if (!/^\\d{4}-\\d{2}-\\d{2}$/.test(iso)) return;
      const start = iso.replace(/-/g, '');
      const next = new Date(iso + 'T00:00:00Z');
      next.setUTCDate(next.getUTCDate() + 1);
      const end = next.toISOString().slice(0, 10).replace(/-/g, '');
      const stamp = new Date().toISOString().replace(/[-:]/g, '').replace(/\\.\\d{3}/, '');
      const lines = [
        'BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//StockPulse//Calendar//EN', 'BEGIN:VEVENT',
        `UID:${icsText(btn.dataset.icsId)}-${start}@stockpulse`, `DTSTAMP:${stamp}`,
        `DTSTART;VALUE=DATE:${start}`, `DTEND;VALUE=DATE:${end}`, `SUMMARY:${icsText(btn.dataset.icsTitle)}`,
      ];
      if (/^https?:\\/\\//i.test(btn.dataset.icsUrl || '')) lines.push(`URL:${icsText(btn.dataset.icsUrl)}`);
      lines.push('END:VEVENT', 'END:VCALENDAR');
      const blob = new Blob([lines.join('\\r\\n') + '\\r\\n'], { type: 'text/calendar' });
      const link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = `${(btn.dataset.icsTitle || 'event').replace(/[^A-Za-z0-9]+/g, '-').replace(/^-|-$/g, '').toLowerCase()}.ics`;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      btn.textContent = 'Added';
      setTimeout(() => { btn.textContent = 'Add to calendar'; }, 2400);
    }

    document.addEventListener('followchange', applyCalendar);
    document.addEventListener('DOMContentLoaded', applyCalendar);
  </script>
</body>
</html>
"""

# ==============================================================================
# 3b. MOVES (site/moves.html): one card per company, biggest days explained
# ==============================================================================
MOVES_CSS = """
    .page-moves .app-main { max-width: 44rem; }
    .moves-deck { display: flex; flex-direction: column; }
    .move-card { padding: 2rem 0 2.25rem; border-bottom: 1px solid var(--border-subtle); scroll-snap-align: start; }
    .move-lead { padding-top: 0; }
    .move-eyebrow { font-size: 0.82rem; color: var(--text-muted); margin-bottom: 0.4rem; }
    .move-lead-title { font-size: clamp(2rem, 6vw, 2.8rem); line-height: 1.08; letter-spacing: -0.02em; font-weight: 600; margin-bottom: 0.75rem; }
    .move-lead-line { font-family: var(--font-serif); font-size: 1.12rem; line-height: 1.5; color: var(--text-secondary); margin-bottom: 0.35rem; }
    .move-lead .view-tabs { margin-top: 1.25rem; }
    .move-standout-label { margin-top: 1.25rem; }
    .move-standouts { list-style: none; padding: 0; margin: 0; }
    .move-standouts a { display: grid; grid-template-columns: 4rem minmax(0, 1fr) auto; gap: 0.75rem; align-items: baseline;
                        padding: 0.55rem 0; border-top: 1px solid var(--border-subtle); text-decoration: none; color: var(--text-primary); }
    .move-standout-sym { font-weight: 600; }
    .move-standout-name { color: var(--text-muted); font-size: 0.9rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .move-standouts .tone-up, .move-standouts .tone-down { font-variant-numeric: tabular-nums; font-weight: 600; }
    .move-hint { font-size: 0.82rem; color: var(--text-muted); margin-top: 1rem; }
    .move-head { display: flex; justify-content: space-between; align-items: baseline; gap: 1rem; margin-bottom: 0.6rem; }
    .move-name { display: flex; align-items: baseline; gap: 0.6rem; min-width: 0; text-decoration: none; color: var(--text-primary); }
    .move-sym { font-size: 1.5rem; font-weight: 600; letter-spacing: -0.01em; }
    .move-co { color: var(--text-muted); font-size: 0.92rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .move-price { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0.15rem 0.7rem; }
    .move-last { font-size: clamp(1.9rem, 6vw, 2.4rem); font-weight: 500; letter-spacing: -0.02em; font-variant-numeric: tabular-nums; }
    .move-day { font-size: 1.15rem; font-weight: 600; font-variant-numeric: tabular-nums; }
    .move-when { font-size: 0.88rem; color: var(--text-muted); }
    .move-context { font-size: 0.92rem; color: var(--text-secondary); margin-top: 0.2rem; font-variant-numeric: tabular-nums; }
    .move-chart { margin: 1.1rem 0 0.4rem; }
    .move-chart svg { display: block; width: 100%; height: auto; overflow: visible; }
    .move-chart .zero { stroke: var(--border-subtle); stroke-width: 1; }
    .move-chart .market { fill: none; stroke: var(--text-muted); stroke-width: 1.25; stroke-dasharray: 3 3; vector-effect: non-scaling-stroke; }
    .move-chart .stock { fill: none; stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; vector-effect: non-scaling-stroke; }
    .move-chart .stock.is-up { stroke: var(--pos); }
    .move-chart .stock.is-down { stroke: var(--neg); }
    .move-chart .dot circle { fill: var(--text-primary); stroke: var(--bg-base); stroke-width: 2; }
    .move-chart .dot text { fill: var(--bg-base); font-size: 8px; font-weight: 700; text-anchor: middle; dominant-baseline: central; font-family: var(--font-sans); }
    .move-legend { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 0.25rem 1rem; font-size: 0.78rem; color: var(--text-muted); }
    .move-legend .key-market::before { content: ""; display: inline-block; width: 1rem; border-top: 1.5px dashed var(--text-muted); margin-right: 0.35rem; vertical-align: middle; }
    .move-days { list-style: none; margin: 1.1rem 0 0; padding: 0; }
    .move-days > li { display: grid; grid-template-columns: 1.5rem minmax(0, 1fr); gap: 0.7rem; padding: 0.75rem 0; border-top: 1px solid var(--border-subtle); }
    .move-n { display: inline-flex; align-items: center; justify-content: center; width: 1.25rem; height: 1.25rem; border-radius: 50%;
              background: var(--text-primary); color: var(--bg-base); font-size: 0.72rem; font-weight: 700; margin-top: 0.1rem; }
    .move-day-line { font-variant-numeric: tabular-nums; }
    .move-day-line strong { font-weight: 600; }
    .move-size { color: var(--text-muted); }
    .move-why { font-size: 0.9rem; color: var(--text-secondary); margin-top: 0.15rem; font-variant-numeric: tabular-nums; }
    .move-stories { list-style: none; padding: 0; margin: 0.35rem 0 0; }
    .move-stories li { font-size: 0.9rem; line-height: 1.4; margin-top: 0.25rem; }
    .move-stories a { color: var(--text-primary); text-decoration: none; }
    .move-stories a:hover { text-decoration: underline; }
    .move-kind { color: var(--text-muted); font-size: 0.8rem; margin-right: 0.35rem; }
    .move-none { font-size: 0.85rem; color: var(--text-muted); margin-top: 0.25rem; }
    .move-next { font-size: 0.9rem; color: var(--text-secondary); margin-top: 0.9rem; }
    .move-quiet { font-size: 0.9rem; color: var(--text-muted); margin-top: 1rem; }
    .move-card.is-folded { display: none; }
    .moves-more { margin: 1.5rem 0 0; padding: 0.6rem 1.2rem; border-radius: var(--radius-full); box-shadow: inset 0 0 0 1px var(--border-card); color: var(--text-primary); font-weight: 500; }
    .moves-more:hover { box-shadow: inset 0 0 0 1px var(--text-primary); }
    @media (min-width: 1200px) {
      .page-moves .app-main { max-width: 76rem; }
      .move-lead { max-width: 44rem; }
      .move-card[data-ticker] { display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr); gap: 0 3rem; align-items: start; }
      .move-card[data-ticker].is-folded { display: none; }
      .move-side .move-days { margin-top: 0.35rem; }
      .move-side .move-days > li:first-child { border-top: 0; padding-top: 0.35rem; }
      .move-side .move-quiet { margin-top: 0.5rem; }
    }
    @media (max-width: 1024px) {
      html:has(body.page-moves) { scroll-snap-type: y proximity; scroll-padding-top: 3.5rem; }
      .move-card { min-height: calc(100svh - 7.5rem); }
      .move-lead { min-height: calc(100svh - 9rem); display: flex; flex-direction: column; justify-content: center; }
    }
"""

MOVES_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0">
  <meta name="description" content="Each company's price over three months, its biggest days, and what was published on them.">
  <title>StockPulse — Moves</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%231d1d1f'/%3E%3Cpath d='M6 19h6l3-9 3 13 2-4h6' fill='none' stroke='%23ffffff' stroke-width='2'/%3E%3C/svg%3E">
  <link rel="manifest" href="/manifest.webmanifest">
  <link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">
  <meta name="theme-color" content="#1d1d1f">
  <script>""" + THEME_BOOT_JS + """</script>
  <style>
""" + SHARED_CSS + MOVES_CSS + """
  </style>
</head>
<body class="page-moves">
  <div class="app-layout">
    """ + NAVIGATION_LAYOUT_HTML + """

    <main class="app-main" id="main" tabindex="-1">
      <div class="moves-deck" id="movesDeck">
        {% set lead = moves.lead %}
        <section class="move-card move-lead" aria-label="The market">
          {% if lead %}
          <h1 class="move-eyebrow">Moves · {{ short_date(lead.date) }} close</h1>
          <p class="move-lead-title">S&amp;P 500 <span class="{{ 'tone-up' if lead.market_day >= 0 else 'tone-down' }}">{{ pct(lead.market_day) }}</span></p>
          <p class="move-lead-line" id="movesCount">{{ lead.up }} of {{ lead.count }} companies rose and {{ lead.down }} fell.</p>
          <p class="move-lead-line" id="movesExtremes">{% if lead.best %}Biggest rise {{ lead.best.symbol }} {{ pct(lead.best.day) }}{% endif %}{% if lead.worst %} · biggest fall {{ lead.worst.symbol }} {{ pct(lead.worst.day) }}{% endif %}.</p>
          <p class="move-eyebrow move-standout-label">Stood out from the market</p>
          <ol class="move-standouts" id="movesStandouts">
            {% for c in moves.cards[:5] %}{% if c.day is not none %}<li><a href="#move-{{ c.symbol }}"><span class="move-standout-sym">{{ c.symbol }}</span><span class="move-standout-name">{{ c.name }}</span><span class="{{ 'tone-up' if c.day >= 0 else 'tone-down' }}">{{ pct(c.day) }}</span></a></li>{% endif %}{% endfor %}
          </ol>
          <div class="view-tabs view-tabs-left" role="tablist" aria-label="Which companies to show">
            <button class="view-tab" role="tab" type="button" data-view="foryou" data-click="setView" aria-selected="false">For you</button>
            <button class="view-tab active" role="tab" type="button" data-view="all" data-click="setView" aria-selected="true">Everything</button>
          </div>
          <p class="move-hint">One company per card, the ones that stood out from the market most first. Each card marks its biggest days and what was published on them.</p>
          <p class="move-hint" id="movesEmpty" hidden></p>
          {% else %}
          <h1 class="move-eyebrow">Moves</h1>
          <p class="move-lead-title">No prices yet</p>
          <p class="move-lead-line">Prices are read on each update, and the last one couldn’t get them.</p>
          {% endif %}
        </section>

        {% for c in moves.cards %}
        <article class="move-card" id="move-{{ c.symbol }}" data-ticker="{{ c.symbol }}" data-name="{{ c.name }}" data-day="{{ c.day if c.day is not none else '' }}" aria-label="{{ c.symbol }}">
          <div class="move-main">
          <header class="move-head">
            <a class="move-name" href="{{ company_url(c.symbol) }}"><span class="move-sym">{{ c.symbol }}</span><span class="move-co">{{ c.name }}</span></a>
            <button class="follow-btn" type="button" data-click="toggleFollow" data-ticker="{{ c.symbol }}" aria-pressed="false">Follow</button>
          </header>
          <p class="move-price"><span class="move-last">${{ "%.2f"|format(c.price) }}</span>{% if c.day is not none %} <span class="move-day {{ 'tone-up' if c.day >= 0 else 'tone-down' }}">{{ pct(c.day) }}</span>{% endif %} <span class="move-when">{{ short_date(c.date) }} close{% if c.market_day is not none %} · S&amp;P 500 {{ pct(c.market_day) }}{% endif %}</span></p>
          <p class="move-context">3 months {{ pct(c.three_months) }}{% if c.market_three_months is not none %} · S&amp;P 500 {{ pct(c.market_three_months) }}{% endif %} · a usual day moves {{ "%.1f"|format(c.typical) }}%</p>
          <figure class="move-chart">
            <svg viewBox="0 0 320 120" preserveAspectRatio="none" role="img" aria-label="{{ c.symbol }} {{ 'rose' if c.three_months >= 0 else 'fell' }} {{ '%.1f'|format(c.three_months|abs) }}% over three months{% if c.market_three_months is not none %}; the S&amp;P 500 {{ 'rose' if c.market_three_months >= 0 else 'fell' }} {{ '%.1f'|format(c.market_three_months|abs) }}%{% endif %}.">
              <line class="zero" x1="0" x2="320" y1="{{ c.chart.zero }}" y2="{{ c.chart.zero }}"></line>
              {% if c.chart.market %}<path class="market" d="{{ c.chart.market }}"></path>{% endif %}
              <path class="stock {{ 'is-up' if c.three_months >= 0 else 'is-down' }}" d="{{ c.chart.stock }}"></path>
              {% for d in c.chart.dots %}<g class="dot"><circle cx="{{ d.x }}" cy="{{ d.y }}" r="6"></circle><text x="{{ d.x }}" y="{{ d.y }}">{{ d.n }}</text></g>{% endfor %}
            </svg>
            <figcaption class="move-legend"><span>{{ short_date(c.chart.first) }}</span><span><span class="key-market">S&amp;P 500</span></span><span>{{ short_date(c.chart.last) }}</span></figcaption>
          </figure>
          </div>
          <div class="move-side">
          {% if c.days %}
          <ol class="move-days" aria-label="Biggest days">
            {% for d in c.days %}
            <li>
              <span class="move-n" aria-hidden="true">{{ d.n }}</span>
              <div>
                <p class="move-day-line"><strong>{{ short_date(d.date) }}</strong> <span class="{{ 'tone-up' if d.move >= 0 else 'tone-down' }}">{{ pct(d.move) }}</span>{% if c.typical > 0 %} <span class="move-size">· {{ (d.move|abs / c.typical)|round|int }}× a usual day</span>{% endif %}</p>
                <p class="move-why">{% if d.verdict == 'market' %}With the market: S&amp;P 500 {{ pct(d.market) }}{% elif d.verdict == 'peers' %}With its peers: {{ d.peer_names|join(', ') }} {{ pct(d.peers) }} on average{% if d.market is not none %}, S&amp;P 500 {{ pct(d.market) }}{% endif %}{% else %}Its own move{% if d.market is not none %}: S&amp;P 500 {{ pct(d.market) }}{% endif %}{% if d.peers is not none %}, peers {{ pct(d.peers) }}{% endif %}{% endif %}</p>
                {% if d.stories %}
                <ul class="move-stories">
                  {% for s in d.stories %}
                  <li><span class="move-kind">{{ {'results': 'Results', 'filing': 'Filing', 'release': 'Press release'}.get(s.kind, s.source or 'News') }}{% if s.date != d.date %}, day before{% endif %}</span><a href="{{ safe_url(s.url, '#') }}" target="_blank" rel="noopener noreferrer">{{ s.headline }}</a></li>
                  {% endfor %}
                </ul>
                {% else %}
                <p class="move-none">No stories saved from that day or the day before.</p>
                {% endif %}
              </div>
            </li>
            {% endfor %}
          </ol>
          {% else %}
          <p class="move-quiet">No day moved more than {{ "%.1f"|format([2.0, c.typical * 2.5]|max) }}% in three months.</p>
          {% endif %}
          {% if c.next %}<p class="move-next" data-until="{{ c.next.event_date }}">Next: {{ event_kind(c.next.event_type or '') }}, {{ short_date(c.next.event_date) }} · <span data-rel-date="{{ c.next.event_date }}">{{ relative_day(c.next.event_date) }}</span></p>{% endif %}
          </div>
        </article>
        {% endfor %}
      </div>
      <button class="feed-more moves-more" id="movesMore" type="button" data-click="showMoreMoves" hidden></button>
    </main>
  </div>

  <script>
    """ + SHARED_MOBILE_JS + """

    // Cards past the first MOVES_PAGE are folded until asked for, so the page isn't a 100-card scroll.
    const MOVES_PAGE = 12;
    let movesLimit = MOVES_PAGE;
    function foldMoves(shown) {
      shown.forEach((card, i) => card.classList.toggle('is-folded', i >= movesLimit));
      const more = document.getElementById('movesMore');
      if (!more) return;
      const left = Math.max(0, shown.length - movesLimit);
      more.hidden = left === 0;
      more.textContent = `Show ${Math.min(left, MOVES_PAGE)} more of ${left} ${left === 1 ? 'company' : 'companies'}`;
    }
    function showMoreMoves() {
      movesLimit += MOVES_PAGE;
      applyMoves();
    }
    // A link to a folded card unfolds everything up to it.
    function unfoldTo(hash) {
      const card = hash && hash.startsWith('#move-') ? document.getElementById(hash.slice(1)) : null;
      if (!card || !card.classList.contains('is-folded')) return;
      const shown = [...document.querySelectorAll('.move-card[data-ticker]:not([hidden])')];
      movesLimit = Math.max(movesLimit, shown.indexOf(card) + 1);
      foldMoves(shown);
      card.scrollIntoView({ block: 'start' });
    }
    window.addEventListener('hashchange', () => unfoldTo(window.location.hash));
    document.addEventListener('click', e => {
      const a = e.target.closest('a[href^="#move-"]');
      if (a) setTimeout(() => unfoldTo(a.getAttribute('href')), 0);
    });

    // For you shows followed companies; the lead card counts what is shown.
    function applyMoves() {
      const forYou = currentView() === 'foryou';
      const follows = followedSet();
      const shown = [];
      document.querySelectorAll('.move-card[data-ticker]').forEach(card => {
        const on = !forYou || follows.has(card.dataset.ticker);
        card.hidden = !on;
        if (on) shown.push(card);
      });
      foldMoves(shown);
      const moved = shown.filter(c => c.dataset.day !== '').map(c => ({ sym: c.dataset.ticker, day: parseFloat(c.dataset.day) }));
      const count = document.getElementById('movesCount');
      const extremes = document.getElementById('movesExtremes');
      const empty = document.getElementById('movesEmpty');
      if (count) {
        const up = moved.filter(m => m.day > 0).length;
        const down = moved.filter(m => m.day < 0).length;
        count.textContent = forYou
          ? `${up} of the ${moved.length} ${moved.length === 1 ? 'company' : 'companies'} you follow rose and ${down} fell.`
          : `${up} of ${moved.length} companies rose and ${down} fell.`;
      }
      if (extremes) {
        const sorted = moved.slice().sort((a, b) => b.day - a.day);
        const fmt = v => `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(1)}%`;
        extremes.hidden = sorted.length < 2;
        if (sorted.length >= 2) extremes.textContent = `Biggest rise ${sorted[0].sym} ${fmt(sorted[0].day)} · biggest fall ${sorted[sorted.length - 1].sym} ${fmt(sorted[sorted.length - 1].day)}.`;
      }
      const standouts = document.getElementById('movesStandouts');
      if (standouts) {
        const fmt = v => `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(1)}%`;
        standouts.innerHTML = shown.filter(c => c.dataset.day !== '').slice(0, 5).map(c => {
          const day = parseFloat(c.dataset.day);
          return `<li><a href="#move-${escapeHtml(c.dataset.ticker)}"><span class="move-standout-sym">${escapeHtml(c.dataset.ticker)}</span>`
            + `<span class="move-standout-name">${escapeHtml(c.dataset.name || '')}</span>`
            + `<span class="${day >= 0 ? 'tone-up' : 'tone-down'}">${fmt(day)}</span></a></li>`;
        }).join('');
      }
      if (empty) {
        empty.hidden = !(forYou && shown.length === 0);
        empty.innerHTML = 'You aren’t following anything yet. Follow companies on their cards, or pick them in <a href="settings.html">Your feed</a>.';
      }
    }

    // j and k step through the cards, as in a reader.
    document.addEventListener('keydown', e => {
      if (e.target.closest('input, textarea, select') || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key !== 'j' && e.key !== 'k') return;
      const cards = [...document.querySelectorAll('.move-card:not([hidden])')];
      const top = cards.findIndex(c => c.getBoundingClientRect().top > 8);
      const at = top === -1 ? cards.length : top;
      const next = e.key === 'j' ? cards[at] : cards[Math.max(0, at - 2)];
      if (next) next.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' });
    });

    document.addEventListener('followchange', applyMoves);
    document.addEventListener('DOMContentLoaded', () => { applyMoves(); unfoldTo(window.location.hash); });
  </script>
</body>
</html>
"""

# ==============================================================================
# 3c. ABOUT (site/about.html): why the site exists, privacy, sources, not advice
# ==============================================================================
ABOUT_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0">
  <meta name="description" content="Why StockPulse exists, what it does and doesn't collect, and where its numbers come from.">
  <title>StockPulse — About</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%231d1d1f'/%3E%3Cpath d='M6 19h6l3-9 3 13 2-4h6' fill='none' stroke='%23ffffff' stroke-width='2'/%3E%3C/svg%3E">
  <link rel="manifest" href="/manifest.webmanifest">
  <link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">
  <meta name="theme-color" content="#1d1d1f">
  <script>""" + THEME_BOOT_JS + """</script>
  <style>
""" + SHARED_CSS + """
    .page-about .app-main { max-width: 44rem; }
    .about-section { margin-top: 2.5rem; }
    .about-section h2 { font-size: 1.25rem; font-weight: 600; letter-spacing: -0.01em; margin-bottom: 0.6rem; }
    .about-section p, .about-section li { font-size: 1rem; line-height: 1.6; color: var(--text-secondary); }
    .about-section p + p { margin-top: 0.75rem; }
    .about-section ul { margin: 0.6rem 0 0; padding-left: 1.15rem; }
    .about-section li + li { margin-top: 0.45rem; }
    .about-section strong { color: var(--text-primary); font-weight: 600; }
    .about-section a { color: var(--accent); text-decoration: none; }
    .about-section a:hover { text-decoration: underline; }
  </style>
</head>
<body class="page-about">
  <div class="app-layout">
    """ + NAVIGATION_LAYOUT_HTML + """

    <main class="app-main" id="main" tabindex="-1">
      <header class="page-header">
        <h1 class="page-title">About</h1>
        <p class="page-standfirst">StockPulse is a free place to follow companies through what they actually publish: their filings, results and announcements, and the news about them.</p>
      </header>

      <section class="about-section" aria-labelledby="aboutWhy">
        <h2 id="aboutWhy">Why it exists</h2>
        <p>Most of what you need to understand a company is already public. Every filing goes to the SEC, every company posts its own announcements, and government agencies publish the economy's numbers. It's just scattered, slow to read and easy to miss.</p>
        <p>We think that knowledge should be easy for anyone to use, not only people with expensive terminals. So this site gathers it in one calm place, checks the numbers against where they came from, and gives it away. There are no ads and no paywall, and you never need an account.</p>
      </section>

      <section class="about-section" aria-labelledby="aboutAdvice">
        <h2 id="aboutAdvice">Not investment advice</h2>
        <p>Everything here is for information only. It isn't advice to buy, sell or hold anything, and nothing on the site is a recommendation. Prices and figures can be late or wrong, so check the original before relying on anything; every story links to its source.</p>
        <p>When <a href="moves.html">Moves</a> lists what was published on a company's big day, it means only that it was published then. It doesn't claim the story caused the move.</p>
      </section>

      <section class="about-section" aria-labelledby="aboutPrivacy">
        <h2 id="aboutPrivacy">Your privacy</h2>
        <p><strong>We don't collect anything about you unless you sign in.</strong> There are no analytics or tracking and no ads, and you never need an account. Without one there are no cookies either.</p>
        <ul>
          <li><strong>Your choices stay in this browser.</strong> The companies you follow, what you've read (if learning is on in <a href="settings.html">Your feed</a>), your theme, the companies you viewed recently, the page you were last on (so Home can take you back), the tab you last opened on a company page and where you last used Send to are kept only on this device. They're never sent to us or anyone else. You can clear them in Your feed with “Forget what I read” or “Start over”.</li>
          <li><strong>The setup link</strong> carries only the companies and sectors you follow, and only goes where you send it.</li>
          <li><strong>Send to</strong> builds its text in your browser from one file that is the same for everyone. It goes only to the app you pick: your clipboard, your email app, the share sheet or a file. Nothing passes through us.</li>
          <li><strong>A few services see what any website involves.</strong> Cloudflare hosts the site, so like any host it receives your IP address and the pages you open. Everything else, the chart library included, is served from the site itself.</li>
          <li><strong>Your portfolio stays in this browser too.</strong> The stocks you hold, how many shares, what you paid and when are kept only on this device, along with the prices fetched for them and the day you last marked the Briefing read, and are never sent to us. The Briefing’s stories come from one file that is the same for everyone, and are matched to your holdings in your browser. “Remove everything” on <a href="portfolio.html">Your portfolio</a> clears them. The trades you log for Returns, and whether you chose to keep this browser in step with an account, are kept here the same way. The morning recap is worked out in your browser from those prices too, and only the day you last opened it is kept; if you share it as a picture or text, it shows percentages and tickers, never dollar amounts. To price a stock we don't list, its ticker (not how much you hold) is sent to our own server, which asks Yahoo Finance for its prices and Finnhub for its sector. That does show our server which tickers were asked about, though not by whom: it keeps no record, and your IP address is held briefly in memory only to stop overuse.</li>
          <li><strong>If you sign in with Google</strong>, which is optional, we keep your Google account's ID, email address and name, and the portfolio you save: your holdings and the trades you log, so you can see them on any device. Nobody else can see them. Google tells us only who you are, not anything else in your Google account. Signing in sets one cookie that keeps you signed in for 30 days; we store only a scrambled form of it. If you turn on the calendar link, we keep a scrambled form of its secret too; anyone with the link can see which stocks you hold (not how many or what you paid), and making a new link or turning it off stops the old one at once. “Sign out” ends your session, and “Delete my account” on <a href="portfolio.html">Your portfolio</a> erases everything we hold about you at once, the calendar link included; Cloudflare’s database backups can keep a copy for up to 30 days after that, and nobody looks at them.</li>
          <li><strong>If you turn on phone or browser alerts</strong>, which are optional and need no account, we keep the alert address your browser gives us for that device, the keys that let us encrypt alerts to it, and the tickers you hold or watch (not how many or what you paid). Alerts reach your device through your browser’s own push service: Google for Chrome and Android, Apple for Safari and iPhone, Mozilla for Firefox or Microsoft for Edge on Windows. They carry only what happened, like “NVDA beat earnings estimates”. This browser remembers the tickers it last sent, so it only sends them again when they change. “Turn off” on <a href="portfolio.html">Your portfolio</a> deletes all of it at once, and we delete it ourselves when the push service says the device has gone.</li>
          <li><strong>If you open “Your daily article”</strong>, which needs you to be signed in, the tickers saved to your account (not how many or what you paid) and StockPulse’s own recent stories and price moves about them are sent to Anthropic, whose AI, Claude, writes a short article for you. Anthropic handles them under its commercial terms, which don’t allow it to train its models on them. We keep today’s article, under a scrambled form of your Google account ID, for two days so opening it again doesn’t write a new one, and deleting your account clears it at once.</li>
          <li><strong>If you ask a question under “Ask about your stocks”</strong>, which needs you to be signed in, your question, the tickers saved to your account (not how many or what you paid) and StockPulse’s own recent stories about them are sent to Anthropic, whose AI, Claude, writes the answer. Anthropic handles them under its commercial terms, which don’t allow it to train its models on them. We don’t keep your questions or the answers, only how many questions were asked today, kept under a scrambled form of your Google account ID for two days so the daily limit of 2 holds even if you delete your account and sign up again. A question that isn’t about stocks gets a short notice from the site; it may still be sent to Claude once, only to check whether it’s about stocks, and Claude’s reply to that check is never shown.</li>
          <li><strong>Looking up a ticker that isn't listed</strong> sends what you typed, and nothing about you, to Finnhub to find it. Your IP address is held briefly in memory to stop the lookup being overused, and isn't stored.</li>
        </ul>
      </section>

      <section class="about-section" aria-labelledby="aboutSources">
        <h2 id="aboutSources">Where the numbers come from</h2>
        <ul>
          <li><strong>Filings, results figures, insider trades and company names:</strong> the SEC's EDGAR system.</li>
          <li><strong>Press releases:</strong> each company's own newsroom feed.</li>
          <li><strong>News, earnings dates and ticker lookups:</strong> Finnhub.</li>
          <li><strong>Stock prices and dividends:</strong> Yahoo Finance.</li>
          <li><strong>Economy figures:</strong> FRED, from the Federal Reserve Bank of St. Louis. Release dates come from the Federal Reserve, the Bureau of Labor Statistics and the Energy Information Administration.</li>
          <li><strong>Short summaries on some stories:</strong> written by Google's Gemini. A summary is thrown out if it contains a number the original doesn't.</li>
        </ul>
        <p>Headlines and articles belong to their publishers; we show the headline and link to the original.</p>
      </section>

      <section class="about-section" aria-labelledby="aboutHonest">
        <h2 id="aboutHonest">How it stays honest</h2>
        <p>A figure appears only if it was read from its source. When a source can't be reached, the site keeps the last real reading with its date, or shows nothing. It never fills a gap with a guess. Everything updates every morning, US Eastern time.</p>
      </section>
    </main>
  </div>

  <script>
    """ + SHARED_MOBILE_JS + """
  </script>
</body>
</html>
"""

# ==============================================================================
# 4. MACROECONOMIC INTELLIGENCE TEMPLATE (site/economic.html)
# ==============================================================================
ECONOMIC_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0">
  <meta name="description" content="Economic indicators and the watchlist holdings each one touches.">
  <title>StockPulse — Economy</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%231d1d1f'/%3E%3Cpath d='M6 19h6l3-9 3 13 2-4h6' fill='none' stroke='%23ffffff' stroke-width='2'/%3E%3C/svg%3E">
  <link rel="manifest" href="/manifest.webmanifest">
  <link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">
  <meta name="theme-color" content="#1d1d1f">
  <script>""" + THEME_BOOT_JS + """</script>
  <style>
""" + SHARED_CSS + """
  </style>
</head>
<body>
  <div class="app-layout">
    """ + NAVIGATION_LAYOUT_HTML + """

    <main class="app-main" id="main" tabindex="-1">
      <header class="page-header">
        <h1 class="page-title">Economy</h1>
        <p class="page-standfirst">{{ economic_indicators|length }} indicators, and the companies each one affects.</p>
      </header>

      <details class="controls-panel" id="econFilters">
        <summary class="feed-filters-toggle">Filters</summary>
        <div class="filter-row">
          <span class="filter-label">Sector</span>
          <div class="feed-sector-bar">
            <button class="filter-btn active econ-sec-btn" type="button" data-sector="ALL" data-click="filterEconomicBySector">All</button>
            {% for sec in sector_directory %}
            <button class="filter-btn econ-sec-btn" type="button" data-sector="{{ sec.name }}" data-click="filterEconomicBySector">{{ sec.name }}</button>
            {% endfor %}
          </div>
        </div>
        <div class="filter-row">
          <label class="filter-label" for="econTickerSelect">Company</label>
          <select class="econ-select" id="econTickerSelect" data-change="filterEconomicByTicker">
            <option value="ALL">All companies</option>
            {% for sec in sector_directory %}
            <optgroup label="{{ sec.name }}" data-sector="{{ sec.name }}">
              {% for co in sec.companies %}
              <option value="{{ co.symbol }}">{{ co.symbol }} · {{ co.name }}</option>
              {% endfor %}
            </optgroup>
            {% endfor %}
          </select>
        </div>
      </details>

      <div class="econ-ledger" id="economicCardsGrid">
        {% for ind in economic_indicators %}
        <article class="economic-card" data-indicator-id="{{ ind.indicator_id }}" data-relevant-tickers="{{ ind.relevant_tickers }}">
          <div class="econ-name">
            <h2 class="economic-series-name">{{ ind.name }}</h2>
            <p class="econ-sub">{{ ind.category }} · As of {{ ind.as_of or short_date(ind.observation_date) }}</p>
          </div>
          <div class="sparkline-wrapper" id="sparkline-{{ ind.indicator_id }}" data-history='{{ ind.history_json|default("[]") }}' data-unit="{{ ind.unit }}">
            <svg class="sparkline-svg" id="svg-{{ ind.indicator_id }}" viewBox="0 0 280 60" aria-hidden="true"></svg>
            <div class="sparkline-labels">
              <span class="spark-start"></span>
              <span class="spark-end"></span>
            </div>
          </div>
          <div class="econ-figure">
            <div class="economic-val">{{ ind.formatted_value.split(' (')[0] }}</div>
            {% if ' (' in ind.formatted_value %}<div class="econ-sub">({{ ind.formatted_value.split(' (', 1)[1] }}</div>{% endif %}
            {% if ind.change_text %}<div class="econ-change">{% if ind.change_direction == 'up' %}▲ {% elif ind.change_direction == 'down' %}▼ {% endif %}{{ ind.change_text }}</div>{% endif %}
          </div>
          <details class="feed-details econ-details">
            <summary><span class="feed-meta">Why it matters, and the {{ ind.tickers_list|length }} companies it affects</span></summary>
            <div class="feed-details-body">
              {% if ind.ai_synthesis %}
              <p class="feed-detail-label">Why it matters</p>
              <p class="feed-takeaway">{{ ind.ai_synthesis }}</p>
              {% endif %}
              {% if ind.context_note %}<p class="feed-detail-label">What it measures</p><p>{{ ind.context_note }}</p>{% endif %}
              <p class="feed-detail-label">Companies</p>
              <p class="econ-holdings">{% for sym in ind.tickers_list %}<a href="{{ company_url(sym) }}" class="ticker-badge">{{ sym }}</a> {% endfor %}</p>
              <p class="econ-source">From <a href="{{ safe_url(ind.source_url) }}" target="_blank" rel="noopener noreferrer">FRED, Federal Reserve Bank of St. Louis ↗</a></p>
            </div>
          </details>
        </article>
        {% else %}
        <p class="econ-note">No figures yet. They’re read from FRED on each update, and the last one couldn’t reach it.</p>
        {% endfor %}
      </div>

      {% set short_names = {'interest_rates': 'Rates', 'treasury_10y': '10Y', 'inflation': 'CPI', 'crude_oil': 'Oil', 'unemployment': 'Jobs'} %}
      <section class="econ-section" aria-labelledby="econMatrixHeading">
        <h2 class="fp-heading" id="econMatrixHeading">Who feels what</h2>
        <p class="econ-note">A dot means that indicator affects the company.</p>
        <div class="table-container">
          <table class="econ-matrix">
            <thead>
              <tr>
                <th scope="col">Company</th>
                {% for ind in economic_indicators %}
                <th scope="col" class="mx-col" title="{{ ind.name }}">{{ short_names.get(ind.indicator_id, ind.name) }}</th>
                {% endfor %}
                <th scope="col" class="mx-factors">Other factors</th>
              </tr>
            </thead>
            <tbody id="matrixTableBody">
              {% for sec in sector_directory %}
              <tr class="matrix-sector" data-sector="{{ sec.name }}"><th scope="rowgroup" colspan="{{ economic_indicators|length + 2 }}">{{ sec.name }}</th></tr>
              {% for co in sec.companies %}
              <tr class="matrix-row" data-ticker="{{ co.symbol }}" data-sector="{{ co.macro_sector }}">
                <th scope="row"><a href="{{ company_url(co.symbol) }}" class="ticker-badge" title="{{ co.name }}">{{ co.symbol }}</a> <span class="mx-name">{{ co.name }}</span></th>
                {% for ind in economic_indicators %}
                <td class="mx-col">{% if co.symbol in ind.tickers_list %}<span class="mx-dot" role="img" aria-label="{{ co.symbol }} is sensitive to {{ ind.name }}"></span>{% endif %}</td>
                {% endfor %}
                <td class="mx-factors">{{ (co.macro_sensitivities or [])|join(', ')|replace('_', ' ') }}</td>
              </tr>
              {% endfor %}
              {% endfor %}
            </tbody>
          </table>
        </div>
      </section>

      <section class="econ-section" aria-labelledby="econScheduleHeading">
        <h2 class="fp-heading" id="econScheduleHeading">Coming up</h2>
        <p class="econ-note">The next date of each release, from the official calendars.</p>
        <ul class="econ-schedule">
          {% for ev in economic_schedule %}
          <li class="econ-release" data-kind="{{ ev.event_id }}" data-at="{{ ev.at }}"{% if ev.later %} hidden{% endif %}>
            <span class="cal-when"><span class="cal-date">{{ short_date(ev.date) }}</span><span class="cal-relative" data-rel-date="{{ ev.date }}">{{ ev.timing }}</span></span>
            <div>
              <h3 class="cal-headline">{{ ev.title }}</h3>
              <p class="cal-details">{{ ev.time_text }} · {{ ev.about }} <a href="{{ safe_url(ev.source_url) }}" target="_blank" rel="noopener noreferrer">{{ ev.authority }} ↗</a></p>
            </div>
          </li>
          {% endfor %}
          <li class="econ-note" id="econNoReleases"{% if economic_schedule %} hidden{% endif %}>No dates to show. The official calendars couldn’t be read on the last update.</li>
        </ul>
      </section>
    </main>
  </div>

  <script>
    """ + SHARED_MOBILE_JS + """

    // The page can be a day or two old: drop releases that are out and show the next of each kind.
    function showNextReleases() {
      const seen = new Set();
      const now = Date.now();
      document.querySelectorAll('.econ-release[data-kind]').forEach(li => {
        const over = Date.parse(li.dataset.at) <= now;
        li.hidden = over || seen.has(li.dataset.kind);
        if (!li.hidden) seen.add(li.dataset.kind);
      });
      const none = document.getElementById('econNoReleases');
      if (none) none.hidden = seen.size > 0;
    }
    document.addEventListener('DOMContentLoaded', showNextReleases);

    let currentEconSector = 'ALL';
    let currentEconTicker = 'ALL';

    function renderEconSparklines() {
      const wrappers = document.querySelectorAll('.sparkline-wrapper');
      wrappers.forEach(wrap => {
        const svg = wrap.querySelector('.sparkline-svg');
        const rawHist = wrap.getAttribute('data-history');
        const unit = wrap.getAttribute('data-unit') || '';
        let history = [];
        try {
          history = JSON.parse(rawHist || '[]');
        } catch (e) {
          history = [];
        }
        if (!history || history.length < 2) return;

        const width = 280;
        const height = 60;
        const padX = 8;
        const padY = 8;

        const values = history.map(d => d.value);
        let minVal = Math.min(...values);
        let maxVal = Math.max(...values);
        if (minVal === maxVal) {
          minVal -= 1;
          maxVal += 1;
        }
        const range = maxVal - minVal;

        const points = history.map((pt, i) => {
          const x = padX + (i / (history.length - 1)) * (width - 2 * padX);
          const y = height - padY - ((pt.value - minVal) / range) * (height - 2 * padY);
          return { x, y, date: pt.date, value: pt.value };
        });

        const pathD = points.map((p, i) => (i === 0 ? `M ${p.x.toFixed(1)} ${p.y.toFixed(1)}` : `L ${p.x.toFixed(1)} ${p.y.toFixed(1)}`)).join(' ');
        const lastPt = points[points.length - 1];

        svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
        svg.innerHTML = `
          <path d="${pathD}" fill="none" stroke="var(--accent)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
          <circle cx="${lastPt.x.toFixed(1)}" cy="${lastPt.y.toFixed(1)}" r="4" fill="var(--accent)" />
          <circle class="hover-dot" cx="0" cy="0" r="4.5" fill="var(--accent)" display="none" />
        `;

        // Update labels
        const startLabel = wrap.querySelector('.spark-start');
        const endLabel = wrap.querySelector('.spark-end');
        if (startLabel) startLabel.textContent = `${new Date(history[0].date.substring(0, 7) + '-15').toLocaleDateString('en-US', { month: 'short', year: 'numeric' })}: ${history[0].value}${unit.includes('%') ? '%' : ''}`;
        if (endLabel) endLabel.textContent = `${history[history.length - 1].value}${unit.includes('%') ? '%' : ''}`;

        // Create tooltip
        let tooltip = wrap.querySelector('.sparkline-tooltip');
        if (!tooltip) {
          tooltip = document.createElement('div');
          tooltip.className = 'sparkline-tooltip';
          wrap.appendChild(tooltip);
        }

        const hoverDot = svg.querySelector('.hover-dot');

        wrap.addEventListener('mousemove', (e) => {
          const rect = svg.getBoundingClientRect();
          const mouseX = e.clientX - rect.left;
          const pct = Math.max(0, Math.min(1, mouseX / rect.width));
          const idx = Math.min(history.length - 1, Math.max(0, Math.round(pct * (history.length - 1))));
          const activePt = points[idx];

          if (hoverDot) {
            hoverDot.setAttribute('cx', activePt.x.toFixed(1));
            hoverDot.setAttribute('cy', activePt.y.toFixed(1));
            hoverDot.style.display = 'block';
          }

          tooltip.style.display = 'block';
          tooltip.style.left = `${(activePt.x / width) * 100}%`;
          tooltip.style.top = `${(activePt.y / height) * 100}%`;
          tooltip.textContent = `${activePt.date}: ${activePt.value}${unit.includes('%') ? '%' : (unit.includes('$') ? ' ' + unit : '')}`;
        });

        wrap.addEventListener('mouseleave', () => {
          if (hoverDot) hoverDot.style.display = 'none';
          if (tooltip) tooltip.style.display = 'none';
        });
      });
    }

    function filterEconomicBySector(sector, btn) {
      currentEconSector = sector;
      document.querySelectorAll('.econ-sec-btn').forEach(b => b.classList.remove('active'));
      if (btn) btn.classList.add('active');

      // The company list only offers companies in the chosen sector.
      const select = document.getElementById('econTickerSelect');
      if (select) {
        select.querySelectorAll('optgroup').forEach(group => {
          const inSector = sector === 'ALL' || group.dataset.sector === sector;
          group.hidden = !inSector;
          group.disabled = !inSector;
        });
        const chosen = select.options[select.selectedIndex];
        if (chosen && chosen.parentElement.disabled) {
          select.value = 'ALL';
          currentEconTicker = 'ALL';
        }
      }

      applyEconomicFilters();
    }

    function filterEconomicByTicker(ticker) {
      currentEconTicker = ticker;
      applyEconomicFilters();
    }

    function applyEconomicFilters() {
      document.querySelectorAll('.economic-card').forEach(card => {
        const relevant = (card.getAttribute('data-relevant-tickers') || '').split(',').map(v => v.trim());
        card.hidden = currentEconTicker !== 'ALL' && !relevant.includes(currentEconTicker);
      });

      document.querySelectorAll('.matrix-row').forEach(row => {
        const secMatch = currentEconSector === 'ALL' || row.getAttribute('data-sector') === currentEconSector;
        const tickMatch = currentEconTicker === 'ALL' || row.getAttribute('data-ticker') === currentEconTicker;
        row.hidden = !(secMatch && tickMatch);
      });

      document.querySelectorAll('.matrix-sector').forEach(head => {
        const visible = Array.from(document.querySelectorAll('.matrix-row')).some(row => !row.hidden && row.getAttribute('data-sector') === head.dataset.sector);
        head.hidden = !visible;
      });
    }

    document.addEventListener('DOMContentLoaded', () => {
      renderEconSparklines();
    });
  </script>
</body>
</html>
"""

# ==============================================================================
# 5. PER-COMPANY DEEP-DIVE TEMPLATE (site/company.html)
# ==============================================================================
SETTINGS_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0">
  <meta name="description" content="Choose the companies, sectors and kinds of story that show under For you.">
  <title>StockPulse — Your feed</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%231d1d1f'/%3E%3Cpath d='M6 19h6l3-9 3 13 2-4h6' fill='none' stroke='%23ffffff' stroke-width='2'/%3E%3C/svg%3E">
  <link rel="manifest" href="/manifest.webmanifest">
  <link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">
  <meta name="theme-color" content="#1d1d1f">
  <script>""" + THEME_BOOT_JS + """</script>
  <style>
""" + SHARED_CSS + """
  </style>
</head>
<body class="page-settings">
  <div class="app-layout">
    """ + NAVIGATION_LAYOUT_HTML + """

    <main class="app-main" id="main" tabindex="-1">
      <header class="page-header">
        <h1 class="page-title">Your feed</h1>
        <p class="page-standfirst">Choose what shows under For you. <span data-follow-count></span>.</p>
      </header>

      <section class="settings-section" aria-labelledby="settingsViewHeading">
        <h2 class="settings-heading" id="settingsViewHeading">Start on</h2>
        <div class="view-tabs view-tabs-left" role="tablist" aria-label="Which tab Home and the Feed open on">
          <button class="view-tab" role="tab" type="button" data-view="foryou" data-click="setView" aria-selected="false">For you</button>
          <button class="view-tab" role="tab" type="button" data-view="all" data-click="setView" aria-selected="false">Everything</button>
        </div>
      </section>

      <section class="settings-section" aria-labelledby="settingsSectorHeading">
        <h2 class="settings-heading" id="settingsSectorHeading">Sectors</h2>
        <p class="settings-note">Following a sector follows every company in it, including ones added later.</p>
        <div class="picker-chips">
          {% for sec in sector_directory %}
          <button class="chip" type="button" data-click="toggleSector" data-sector-toggle="{{ sec.name }}" aria-pressed="false">{{ sec.name }} <span class="chip-count">{{ sec.count }}</span></button>
          {% endfor %}
        </div>
      </section>

      <section class="settings-section" aria-labelledby="settingsCompanyHeading">
        <h2 class="settings-heading" id="settingsCompanyHeading">Companies</h2>
        <input type="text" class="feed-search" id="settingsCompanyFilter" aria-label="Find a company" placeholder="Find a company or ticker" data-input="filterSettingsCompanies">
        <details class="settings-group settings-following" id="settingsFollowing" open hidden>
          <summary class="settings-group-head"><span class="settings-group-name">Following</span><span class="settings-group-meta" id="settingsFollowingMeta"></span></summary>
          <ul class="follow-suggest" id="settingsFollowingList"></ul>
        </details>
        {% for sec in sector_directory %}
        <details class="settings-group" data-sector-group="{{ sec.name }}">
          <summary class="settings-group-head"><span class="settings-group-name">{{ sec.name }}</span><span class="settings-group-meta" data-group-meta>{{ sec.count }} {{ 'company' if sec.count == 1 else 'companies' }}</span></summary>
          <ul class="follow-suggest">
            {% for co in sec.companies %}
            <li data-filter-text="{{ co.symbol|lower }} {{ co.name|lower }} {{ sec.name|lower }}" data-follow-mark="{{ co.symbol }}">
              <a class="follow-suggest-name settings-co" href="{{ company_url(co.symbol) }}"><span class="settings-co-ticker">{{ co.symbol }}</span><span class="settings-co-name">{{ co.name }}</span></a>
              <span class="settings-via">In a sector you follow</span>
              <button class="follow-btn" type="button" data-click="toggleFollow" data-ticker="{{ co.symbol }}" aria-pressed="false">Follow</button>
            </li>
            {% endfor %}
          </ul>
        </details>
        {% endfor %}
        <p class="home-empty" id="settingsCompanyEmpty" hidden>No company matches.</p>
      </section>

      <section class="settings-section" aria-labelledby="settingsTypeHeading">
        <h2 class="settings-heading" id="settingsTypeHeading">Kinds of story in For you</h2>
        <p class="settings-note">Everything always shows every story.</p>
        <ul class="settings-toggles">
          {% for key, label in story_type_labels.items() %}
          <li>
            <button class="type-toggle" type="button" data-click="toggleStoryType" data-type-toggle="{{ key }}" aria-pressed="true">
              <span class="type-toggle-text"><span class="type-toggle-label">{{ label }}</span><span class="type-toggle-count">{{ story_type_counts[key] }} {{ 'story' if story_type_counts[key] == 1 else 'stories' }} right now</span></span>
              <span class="switch" aria-hidden="true"></span>
            </button>
          </li>
          {% endfor %}
        </ul>
      </section>

      <section class="settings-section" aria-labelledby="settingsLearnHeading">
        <h2 class="settings-heading" id="settingsLearnHeading">What you read</h2>
        <p class="settings-note">When you open a story or a company page, this browser notes the company and the kind of story. For you then puts more like them first, and Home suggests companies you keep reading. It never adds companies you don’t follow to For you, never changes Everything, and isn’t sent anywhere or put in the setup link.</p>
        <ul class="settings-toggles">
          <li>
            <button class="type-toggle" type="button" id="learningToggle" data-click="toggleLearning" aria-pressed="true">
              <span class="type-toggle-text"><span class="type-toggle-label">Learn from what I read</span><span class="type-toggle-count" id="learningStatus"></span></span>
              <span class="switch" aria-hidden="true"></span>
            </button>
          </li>
        </ul>
        <p class="settings-learned" id="learningDetail" aria-live="polite"></p>
        <div class="settings-actions">
          <button class="setup-no" type="button" id="forgetReadingBtn" data-click="forgetReading">Forget what I read</button>
        </div>
      </section>

      <section class="settings-section" aria-labelledby="settingsDeviceHeading">
        <h2 class="settings-heading" id="settingsDeviceHeading">Saved in this browser</h2>
        <p class="settings-note">Your choices stay on this device. Nothing is sent anywhere, so a different phone, a private window or clearing site data starts fresh. To use them somewhere else, open this link there.</p>
        <div class="settings-actions">
          <button class="setup-yes" type="button" data-click="copySetupLink">Copy setup link</button>
          <button class="setup-no" type="button" data-click="resetFeed">Start over</button>
        </div>
      </section>
    </main>
  </div>

  <script>
    """ + SHARED_MOBILE_JS + """

    // Searching opens the sectors with a match and closes the rest; clearing the box folds them again.
    function filterSettingsCompanies(value) {
      const q = String(value || '').toLowerCase().trim();
      let shown = 0;
      const following = document.getElementById('settingsFollowing');
      if (following) following.hidden = Boolean(q) || !following.querySelector('li');
      document.querySelectorAll('.settings-group:not(#settingsFollowing)').forEach(group => {
        let any = false;
        group.querySelectorAll('li[data-filter-text]').forEach(li => {
          const match = !q || li.dataset.filterText.includes(q);
          li.hidden = !match;
          if (match) { any = true; shown += 1; }
        });
        group.hidden = !any;
        group.open = Boolean(q) && any;
      });
      const empty = document.getElementById('settingsCompanyEmpty');
      if (empty) empty.hidden = shown > 0;
    }

    // A company followed through its sector says so, and its own button stays available.
    // Each folded sector says how many of its companies are followed.
    function markSectorFollows() {
      const state = followState();
      const sectors = new Set(state.sectors);
      const direct = new Set(state.symbols);
      document.querySelectorAll('.settings-group:not(#settingsFollowing)').forEach(group => {
        const rows = [...group.querySelectorAll('li[data-follow-mark]')];
        const whole = sectors.has(group.dataset.sectorGroup);
        rows.forEach(li => {
          const via = li.querySelector('.settings-via');
          if (via) via.hidden = !whole || direct.has(li.dataset.followMark);
        });
        const n = rows.filter(li => direct.has(li.dataset.followMark)).length;
        const meta = group.querySelector('[data-group-meta]');
        if (meta) {
          meta.textContent = whole
            ? 'Following the whole sector'
            : `${plural(rows.length, 'company', 'companies')}${n ? `, following ${n}` : ''}`;
        }
      });
    }

    // The companies followed one by one, gathered at the top; each sector also lists them first.
    function renderSettingsFollowing() {
      const state = followState();
      const group = document.getElementById('settingsFollowing');
      const list = document.getElementById('settingsFollowingList');
      if (!group || !list) return;
      const rows = state.symbols
        .map(sym => document.querySelector(`.settings-group:not(#settingsFollowing) li[data-follow-mark="${CSS.escape(sym)}"]`))
        .filter(Boolean)
        .map(li => {
          const copy = li.cloneNode(true);
          copy.querySelector('.settings-via')?.remove();
          return copy;
        });
      list.replaceChildren(...rows);
      group.hidden = rows.length === 0 || Boolean(document.getElementById('settingsCompanyFilter')?.value.trim());
      const meta = document.getElementById('settingsFollowingMeta');
      if (meta) meta.textContent = plural(rows.length, 'company', 'companies');
      document.querySelectorAll('.settings-group:not(#settingsFollowing) .follow-suggest').forEach(ul => {
        followedFirst(ul, 'li', el => el.dataset.followMark);
      });
      syncFollowUi();
    }

    function renderLearning() {
      const summary = readingSummary();
      const toggle = document.getElementById('learningToggle');
      if (toggle) toggle.setAttribute('aria-pressed', String(readingState().on));
      const status = document.getElementById('learningStatus');
      if (status) status.textContent = summary.status;
      const detail = document.getElementById('learningDetail');
      if (detail) detail.textContent = summary.detail;
      const forget = document.getElementById('forgetReadingBtn');
      if (forget) forget.disabled = readingState().events.length === 0;
    }
    document.addEventListener('readingchange', renderLearning);
    document.addEventListener('DOMContentLoaded', renderLearning);
    document.addEventListener('followchange', () => { markSectorFollows(); renderSettingsFollowing(); });
    document.addEventListener('DOMContentLoaded', () => { markSectorFollows(); renderSettingsFollowing(); });
  </script>
</body>
</html>
"""


COMPANY_SHARED_JS = """
    // The Following strip: one chip per followed company, in watchlist order, each a link to its page.
    function renderFollowingStrip(current) {
      const follows = followedSet();
      const mine = [...KNOWN_SYMBOLS].filter(sym => follows.has(sym));
      const strip = document.getElementById('followingStrip');
      const chips = document.getElementById('followingChips');
      if (strip && chips) {
        chips.replaceChildren(...mine.map(sym => {
          const chip = document.createElement('a');
          chip.className = 'following-chip' + (sym === current ? ' active' : '');
          chip.href = companyHref(sym);
          chip.textContent = sym;
          chip.title = COMPANY_NAMES[sym] || sym;
          if (sym === current) chip.setAttribute('aria-current', 'page');
          return chip;
        }));
        strip.hidden = mine.length === 0;
      }
      return mine;
    }
"""

COMPANY_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0">
  <meta name="description" content="Your watchlist by sector, with a file on each company: performance, stories, events, and relationships.">
  <title>StockPulse — Companies</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%231d1d1f'/%3E%3Cpath d='M6 19h6l3-9 3 13 2-4h6' fill='none' stroke='%23ffffff' stroke-width='2'/%3E%3C/svg%3E">
  <link rel="manifest" href="/manifest.webmanifest">
  <link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">
  <meta name="theme-color" content="#1d1d1f">
  <script>""" + THEME_BOOT_JS + """</script>
  <style>
""" + SHARED_CSS + """
  </style>
</head>
<body>
  <div class="app-layout">
    """ + NAVIGATION_LAYOUT_HTML + """

    <main class="app-main" id="main" tabindex="-1">
      <header class="page-header">
        <h1 class="page-title">Companies</h1>
        <p class="page-standfirst">{{ watchlist_companies|length }} large US companies, by sector. Start with yours, or search.</p>
        <p class="company-missing" id="companyMissing" role="status" hidden></p>
      </header>

      <div class="dir-search">
        <input type="search" class="dir-search-box" id="companyStripFilter" aria-label="Find a company" placeholder="Find a ticker, company or sector" autocomplete="off" spellcheck="false" data-input="filterCompanyStrip">
      </div>

      <section class="dir-block" id="followingSection" aria-labelledby="dirMineHeading" hidden>
        <div class="dir-head">
          <h2 class="dir-label" id="dirMineHeading">Yours</h2>
          <a class="dir-head-link" href="settings.html">Edit</a>
        </div>
        <p class="dir-note" id="dirMineNote"></p>
        <div class="dir-mine" id="followingCards"></div>
      </section>

      {% if trending or standouts.ahead or standouts.behind %}
      <section class="dir-block dir-week" id="dirWeek" aria-labelledby="dirWeekHeading">
        <div class="dir-head"><h2 class="dir-label" id="dirWeekHeading">Worth a look</h2></div>
        <div class="dir-cols">
          {% if trending %}
          <div class="dir-col">
            <h3 class="dir-col-title">Most in the news this week</h3>
            <ol class="dir-rank">
              {% for t in trending[:5] %}
              <li><a href="{{ company_url(t.symbol) }}"><span class="dir-rank-sym">{{ t.symbol }}</span><span class="dir-rank-name">{{ t.name }}</span><span class="dir-rank-fig">{{ t.reason.split(' · ')[0]|replace(' this week', '') }}</span></a></li>
              {% endfor %}
            </ol>
          </div>
          {% endif %}
          {% if standouts.ahead %}
          <div class="dir-col">
            <h3 class="dir-col-title">Furthest ahead of the S&amp;P 500</h3>
            <ol class="dir-rank">
              {% for c in standouts.ahead %}
              <li><a href="{{ company_url(c.symbol) }}"><span class="dir-rank-sym">{{ c.symbol }}</span><span class="dir-rank-name">{{ c.name }}</span><span class="dir-rank-fig tone-up">+{{ '%.1f'|format(c.ahead) }}%</span></a></li>
              {% endfor %}
            </ol>
          </div>
          {% endif %}
          {% if standouts.behind %}
          <div class="dir-col">
            <h3 class="dir-col-title">Furthest behind it</h3>
            <ol class="dir-rank">
              {% for c in standouts.behind %}
              <li><a href="{{ company_url(c.symbol) }}"><span class="dir-rank-sym">{{ c.symbol }}</span><span class="dir-rank-name">{{ c.name }}</span><span class="dir-rank-fig tone-down">−{{ '%.1f'|format(-c.ahead) }}%</span></a></li>
              {% endfor %}
            </ol>
          </div>
          {% endif %}
        </div>
        {% if standouts.ahead or standouts.behind %}<p class="dir-note">Ahead or behind: the stock’s change over 3 months minus the S&amp;P 500’s.</p>{% endif %}
      </section>
      {% endif %}

      <section class="dir-block company-directory-browser" id="companyDirectory" aria-labelledby="dirAllHeading">
        <div class="dir-head">
          <h2 class="dir-label" id="dirAllHeading">All companies</h2>
          <label class="dir-sort">Order
            <select id="companySort" data-change="sortCompanies">
              <option value="listed">Watchlist</option>
              <option value="name">A to Z</option>
              <option value="stories">Most stories</option>
              {% if performance_data %}<option value="ahead">Furthest ahead</option>{% endif %}
            </select>
          </label>
        </div>
        <p class="company-none" id="companyNone" role="status" hidden>No company matches that.</p>
        <div class="company-strip" id="companyStripContainer">
          {% for sec in sector_directory %}
          <details class="dir-sector company-browser-sector" data-sector="{{ sec.name }}">
            <summary class="dir-sector-head">
              <span class="dir-sector-name">{{ sec.name }}</span>
              <span class="dir-sector-count"><span class="dir-sector-n">{{ sec.count }}</span> {% if sec.count == 1 %}company{% else %}companies{% endif %}</span>
              <span class="dir-sector-stories">{{ sec.stories }} {% if sec.stories == 1 %}story{% else %}stories{% endif %}</span>
              {% if sec.measured %}
              <span class="dir-sector-split" title="{{ sec.ahead }} ahead of the S&amp;P 500 over 3 months, {{ sec.behind }} behind">
                <svg class="dir-split-bar" viewBox="0 0 100 6" preserveAspectRatio="none" aria-hidden="true"><rect class="dir-split-down" x="0" y="0" width="100" height="6"/><rect class="dir-split-up" x="0" y="0" width="{{ (100 * sec.ahead / sec.measured)|round(1) }}" height="6"/></svg>
                <span class="dir-split-words">{{ sec.ahead }} ahead · {{ sec.behind }} behind</span>
              </span>
              {% endif %}
            </summary>
            <div class="dir-sector-body">
            {% for co in sec.companies %}
            <a class="company-browser-card company-strip-pill" href="{{ company_url(co.symbol) }}"
                    data-ticker="{{ co.symbol }}"
                    data-stories="{{ co.story_count }}"
                    data-ahead="{% if performance_data and co.symbol in (performance_data.companies or {}) %}{{ co.alpha_vs_spy }}{% endif %}"
                    data-name="{{ co.name|lower }}"
                    data-sector="{{ co.macro_sector|lower }} {{ co.sector|replace('_', ' ')|lower }}"
                    data-follow-mark="{{ co.symbol }}">
              <span class="company-browser-card-left">
                <span class="ticker-badge">{{ co.symbol }}</span>
                <span class="company-browser-card-info">
                  <span class="company-browser-card-name">{{ co.name }}</span>
                  <span class="company-browser-card-sec">{{ co.sector|replace('_', ' ')|title }}</span>
                </span>
              </span>
              <span class="company-browser-card-stats">
                {% if performance_data and co.symbol in (performance_data.companies or {}) %}
                <span class="company-browser-card-alpha {% if co.alpha_vs_spy > 0 %}tone-up{% elif co.alpha_vs_spy < 0 %}tone-down{% else %}tone-flat{% endif %}">{% if co.alpha_vs_spy > 0 %}+{% endif %}{{ co.alpha_vs_spy }}%</span>
                {% endif %}
                <span class="company-browser-card-stories">{{ co.story_count }} {% if co.story_count == 1 %}story{% else %}stories{% endif %}</span>
              </span>
            </a>
            {% endfor %}
            </div>
          </details>
          {% endfor %}
        </div>
      </section>

    </main>
  </div>

  <script>
    """ + SHARED_MOBILE_JS + COMPANY_SHARED_JS + """
    let companyOrder = 'listed';
    const openBeforeSearch = new Set();

    // Which companies show: the ones matching the search box. While searching, every sector with a
    // match opens and the rest step aside; clearing the box puts the sectors back as they were.
    function applyCompanyView() {
      const q = (document.getElementById('companyStripFilter')?.value || '').toLowerCase().trim();
      document.querySelectorAll('#companyStripContainer .company-strip-pill').forEach(pill => {
        const haystack = [pill.dataset.ticker, pill.dataset.name, pill.dataset.sector].join(' ').toLowerCase();
        pill.hidden = Boolean(q) && !haystack.includes(q);
      });
      let shown = 0;
      document.querySelectorAll('#companyStripContainer .dir-sector').forEach(group => {
        const sectorHit = Boolean(q) && group.dataset.sector.toLowerCase().includes(q);
        if (sectorHit) group.querySelectorAll('.company-strip-pill').forEach(p => { p.hidden = false; });
        const any = Boolean(group.querySelector('.company-strip-pill:not([hidden])'));
        group.hidden = Boolean(q) && !any;
        if (q) group.open = any;
        else group.open = openBeforeSearch.has(group.dataset.sector);
        if (!group.hidden) shown += 1;
      });
      document.getElementById('followingSection')?.classList.toggle('is-searching', Boolean(q));
      document.getElementById('dirWeek')?.toggleAttribute('hidden', Boolean(q));
      const none = document.getElementById('companyNone');
      if (none) none.hidden = shown > 0;
    }

    function filterCompanyStrip(rawVal) {
      const searching = Boolean((rawVal || '').trim());
      if (searching && !applyCompanyView.searching) {
        openBeforeSearch.clear();
        document.querySelectorAll('#companyStripContainer .dir-sector[open]').forEach(g => openBeforeSearch.add(g.dataset.sector));
      }
      applyCompanyView.searching = searching;
      applyCompanyView();
    }

    // The order inside each sector. Followed companies still come first.
    function sortCompanies(order) {
      const number = (el, key) => { const v = parseFloat(el.dataset[key]); return Number.isFinite(v) ? v : -Infinity; };
      const orders = {
        listed: (a, b) => Number(a.dataset.listed) - Number(b.dataset.listed),
        name: (a, b) => a.dataset.name.localeCompare(b.dataset.name),
        stories: (a, b) => number(b, 'stories') - number(a, 'stories') || Number(a.dataset.listed) - Number(b.dataset.listed),
        ahead: (a, b) => number(b, 'ahead') - number(a, 'ahead') || Number(a.dataset.listed) - Number(b.dataset.listed),
      };
      companyOrder = Object.prototype.hasOwnProperty.call(orders, order) ? order : 'listed';
      const select = document.getElementById('companySort');
      if (select) select.value = companyOrder;
      document.querySelectorAll('#companyStripContainer .dir-sector-body').forEach(body => {
        const cards = [...body.querySelectorAll(':scope > .company-strip-pill')];
        // The watchlist's own order is remembered the first time, so it can be put back.
        cards.forEach((el, i) => { if (!el.dataset.listed) el.dataset.listed = el.dataset.order || String(i); });
        cards.sort(orders[companyOrder]).forEach((el, i) => { el.dataset.order = String(i); body.append(el); });
      });
      renderFollowingCompanies();
    }

    // Tickers held on Your portfolio, read from this browser. Only which companies, never amounts.
    function heldCompanies() {
      try {
        const raw = JSON.parse(localStorage.getItem('stockpulse_portfolio') || 'null');
        const list = raw && Array.isArray(raw.holdings) ? raw.holdings : [];
        return new Set(list.map(h => String(h && h.t || '')).filter(t => KNOWN_SYMBOLS.has(t)));
      } catch (e) { return new Set(); }
    }

    // "Yours": everything followed or held, once, as compact rows at the top. The full directory
    // below keeps them first inside their own sector.
    function renderFollowingCompanies() {
      const follows = followedSet();
      const held = heldCompanies();
      const mine = [...KNOWN_SYMBOLS].filter(sym => follows.has(sym) || held.has(sym));
      const cards = new Map([...document.querySelectorAll('#companyStripContainer .company-strip-pill')].map(c => [c.dataset.ticker, c]));
      const section = document.getElementById('followingSection');
      const holder = document.getElementById('followingCards');
      if (section && holder) {
        holder.replaceChildren(...mine.filter(sym => cards.has(sym)).map(sym => {
          const card = cards.get(sym);
          const row = document.createElement('a');
          row.className = 'dir-mine-row';
          row.href = card.getAttribute('href');
          const top = document.createElement('span');
          top.className = 'dir-mine-top';
          const ticker = document.createElement('span');
          ticker.className = 'dir-mine-sym';
          ticker.textContent = sym;
          const tag = document.createElement('span');
          tag.className = 'dir-mine-tag';
          tag.textContent = held.has(sym) ? 'You own' : 'Following';
          top.append(ticker, tag);
          const name = document.createElement('span');
          name.className = 'dir-mine-name';
          name.textContent = COMPANY_NAMES[sym] || sym;
          const stats = document.createElement('span');
          stats.className = 'dir-mine-stats';
          const ahead = parseFloat(card.dataset.ahead);
          if (Number.isFinite(ahead)) {
            const fig = document.createElement('span');
            fig.className = ahead > 0 ? 'tone-up' : ahead < 0 ? 'tone-down' : 'tone-flat';
            fig.textContent = `${ahead > 0 ? '+' : ahead < 0 ? '−' : ''}${Math.abs(ahead).toFixed(1)}% vs S&P`;
            stats.append(fig);
          }
          const count = Number(card.dataset.stories) || 0;
          const stories = document.createElement('span');
          stories.textContent = plural(count, 'story', 'stories');
          stats.append(stories);
          row.append(top, name, stats);
          return row;
        }));
        section.hidden = mine.length === 0;
        const note = document.getElementById('dirMineNote');
        if (note) {
          note.textContent = held.size && follows.size
            ? 'Companies you follow and the ones on Your portfolio.'
            : held.size ? 'The companies on Your portfolio.' : 'Companies you follow.';
        }
      }
      document.querySelectorAll('#companyStripContainer .dir-sector-body').forEach(body => {
        followedFirst(body, '.company-strip-pill', el => el.dataset.ticker);
      });
      applyCompanyView();
    }

    document.addEventListener('followchange', renderFollowingCompanies);
    document.addEventListener('DOMContentLoaded', renderFollowingCompanies);

    // Old links (company.html?ticker=NVDA) go to the company's own page. Anything else from the
    // URL, hostile or just unknown, is only ever shown as text.
    (function openRequestedCompany() {
      const requested = new URLSearchParams(window.location.search).get('ticker');
      if (!requested) return;
      const sym = /^[A-Za-z0-9.\\-]{1,10}$/.test(requested) ? requested.toUpperCase() : '';
      if (sym && KNOWN_SYMBOLS.has(sym)) {
        window.location.replace(companyHref(sym));
        return;
      }
      const note = document.getElementById('companyMissing');
      if (note) {
        note.textContent = sym
          ? `${sym} isn’t on the watchlist yet. Search for it on Home to see its latest price and headlines.`
          : 'That company isn’t on the watchlist.';
        note.hidden = false;
      }
    })();
  </script>
</body>
</html>
"""


# One page per company (site/company-<ticker>.html), so a visitor downloads only the company they open.
COMPANY_PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0">
  <meta name="description" content="{{ co.name }} ({{ co.symbol }}): its latest results, news, filings, insider trades and price.">
  <title>{{ co.name }} ({{ co.symbol }}) — StockPulse</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%231d1d1f'/%3E%3Cpath d='M6 19h6l3-9 3 13 2-4h6' fill='none' stroke='%23ffffff' stroke-width='2'/%3E%3C/svg%3E">
  <link rel="manifest" href="/manifest.webmanifest">
  <link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">
  <meta name="theme-color" content="#1d1d1f">
  <script src="""+CHART_JS_TAG_ATTRS+"""></script>
  <script>""" + THEME_BOOT_JS + """</script>
  <style>
""" + SHARED_CSS + """
  </style>
</head>
<body>
  <div class="app-layout">
    """ + NAVIGATION_LAYOUT_HTML + """

    <main class="app-main" id="main" tabindex="-1">
      <nav class="following-strip" id="followingStrip" aria-label="Companies you follow" hidden>
        <span class="following-label">Following</span>
        <div class="following-chips" id="followingChips"></div>
        <a class="following-edit" href="settings.html">Edit</a>
      </nav>
      <a class="company-back" href="company.html">All companies</a>

    <article class="company-profile-container" id="profile-{{ co.symbol }}" data-ticker="{{ co.symbol }}">
      <header class="company-hero-box">
        <p class="company-hero-symbol">{{ co.symbol }} · {{ co.sector|replace('_', ' ')|title }}</p>
        <div class="company-hero-title-row">
          <h1 class="company-hero-name">{{ co.name }}</h1>
          <button class="follow-btn" type="button" data-click="toggleFollow" data-ticker="{{ co.symbol }}" aria-pressed="false">Follow</button>
        </div>
        {% set price = ((performance_data or {}).get('companies') or {}).get(co.symbol, {}).get('target', {}).get('latest_price') %}
        {% if co.move_pct is not none and price is number %}
        <p class="company-price"><span class="company-price-val">${{ "%.2f"|format(price) }}</span> <span class="company-price-move {{ 'tone-up' if co.move_pct >= 0 else 'tone-down' }}">{{ "%+.2f"|format(co.move_pct) }}%</span> <span class="company-price-span">over 3 months</span></p>
        {% endif %}
        {% if co.notes %}<p class="company-notes-card">{{ co.notes }}</p>{% endif %}
        <p class="company-links">
          {% if co.cik %}<a href="https://www.sec.gov/edgar/browse/?CIK={{ co.cik|urlencode }}" target="_blank" rel="noopener noreferrer">SEC filings ↗</a>{% endif %}
          {% if co.newsroom_url %}<a href="{{ safe_url(co.newsroom_url) }}" target="_blank" rel="noopener noreferrer">Newsroom ↗</a>{% elif co.ir_page_url %}<a href="{{ safe_url(co.ir_page_url) }}" target="_blank" rel="noopener noreferrer">Investor site ↗</a>{% endif %}
          <span>Regulators: {{ (co.regulators or ['SEC'])|join(', ')|replace('_', ' ') }}</span>
        </p>

        {% set week_count = co_news|selectattr('published_date', 'ge', week_ago)|list|length %}
        <p class="company-glance">{% if week_count %}{{ week_count }} new {{ 'story' if week_count == 1 else 'stories' }} this week{% else %}No new stories this week{% endif %}{% if co_events %}<span data-until="{{ co_events[0].event_date }}"> · Next: {{ event_kind(co_events[0].event_type or '') }}, {{ short_date(co_events[0].event_date) }}</span>{% endif %}</p>
      </header>

      {% set results = latest_results(co.symbol, co_news) %}
      {% if results %}
      <section class="company-results" aria-labelledby="results-{{ co.symbol }}">
        <h2 class="fp-heading" id="results-{{ co.symbol }}">Latest results</h2>
        <p class="company-results-period">{{ results.period }} · from the {{ results.form }} filed {{ short_date(results.filed) }}{% if results.compared %} · changes are against a year earlier{% endif %}</p>
        <dl class="company-results-grid">
          {% for f in results.figures %}
          <div class="company-result">
            <dt>{{ f.label }}</dt>
            <dd class="company-result-value">{{ f.value }}</dd>
            {% if f.change %}<dd class="company-result-change {{ f.tone }}">{{ f.change }}</dd>{% endif %}
          </div>
          {% endfor %}
        </dl>
      </section>
      {% endif %}


      <div class="company-grid-layout">
        <section class="company-card-deck" aria-label="Stories">
          <h2 class="fp-heading">Stories</h2>
          {% set tabs = namespace(news=0, filings=0, insider=0) %}
          {% for it in co_news %}
            {% if it.category == 'Insider Transactions' %}{% set tabs.insider = tabs.insider + 1 %}{% elif it.source == 'sec_edgar' %}{% set tabs.filings = tabs.filings + 1 %}{% else %}{% set tabs.news = tabs.news + 1 %}{% endif %}
          {% endfor %}
          {% set first_tab = 'news' if tabs.news else ('filings' if tabs.filings else ('insider' if tabs.insider else 'news')) %}
          {% if co_news %}
          <div class="company-tabs view-tabs view-tabs-left" role="tablist" aria-label="{{ co.symbol }} stories">
            {% for key, label, n in [('news', 'News', tabs.news), ('filings', 'Filings', tabs.filings), ('insider', 'Insider trades', tabs.insider)] %}
            <button class="view-tab company-tab{% if key == first_tab %} active{% endif %}" role="tab" type="button" data-click="setCompanyTab" data-ticker="{{ co.symbol }}" data-tab="{{ key }}" aria-selected="{{ 'true' if key == first_tab else 'false' }}"{% if not n %} disabled{% endif %}>{{ label }} <span class="tab-count">{{ n }}</span></button>
            {% endfor %}
          </div>
          {% set rollup = insider_rollup(co.symbol, co_news) %}
          {% if rollup %}<p class="company-rollup" data-tab-only="insider"{% if first_tab != 'insider' %} hidden{% endif %}>{{ rollup.sentence }} <span class="company-rollup-since">Filings since {{ short_date(rollup.since) }}.</span></p>{% endif %}
          <input type="text" class="feed-search company-feed-search-input" id="search-{{ co.symbol }}" data-ticker="{{ co.symbol }}" aria-label="Search {{ co.symbol }} stories" placeholder="Search {{ co.symbol }} stories" data-input="searchCompanyFeed">

            {% for it in co_news %}
            <article class="company-news-item{% if it.score >= 7.0 %} is-high{% endif %}" data-ticker="{{ it.ticker }}" data-category="{{ it.category }}" data-source="{{ it.source }}" data-tab="{{ 'insider' if it.category == 'Insider Transactions' else ('filings' if it.source == 'sec_edgar' else 'news') }}">
              <div class="feed-body">
                <h4 class="feed-headline"><a href="{{ safe_url(it.url, '#') }}" target="_blank" rel="noopener noreferrer">{{ it.clean_headline }}</a></h4>
                {% if it.story_text %}<p class="feed-summary">{{ figures(it.story_text) }}</p>{% endif %}
                <details class="feed-details">
                  <summary><span class="feed-meta">{{ it.category }} · {{ source_line(it) }}</span></summary>
                  <div class="feed-details-body">
                    {% if it.cross_references_list %}
                    <p class="feed-detail-label">Also relevant to {{ it.cross_references_list|length }} {{ 'company' if it.cross_references_list|length == 1 else 'companies' }}</p>
                    <ul class="feed-refs">
                      {% for ref in it.cross_references_list %}
                      <li>{% if ref.related_ticker in watchlist_symbols %}<a href="{{ company_url(ref.related_ticker) }}" class="ticker-badge">{{ ref.related_ticker }}</a>{% else %}<span class="company-outside">{{ ref.related_ticker }}</span>{% endif %} {{ ref.impact_note }}</li>
                      {% endfor %}
                    </ul>
                    {% endif %}
                    {% if it.score_breakdown %}<p class="feed-detail-label">How it scored: {{ it.score }}</p><p class="feed-breakdown">{{ plain_breakdown(it.score_breakdown) }}</p>{% endif %}
                    <a href="{{ safe_url(it.url, '#') }}" target="_blank" rel="noopener noreferrer" class="home-more">{% if it.source == 'sec_edgar' %}Read the filing{% elif it.source == 'company_ir' %}Read the release{% else %}Read the article{% endif %}</a>
                  </div>
                </details>
              </div>
              <span class="date-cell">{{ short_date(it.published_date) }}</span>
            </article>
            {% endfor %}
            <button class="feed-more company-more" type="button" data-click="showAllCompanyStories" data-ticker="{{ co.symbol }}" hidden>Show all</button>
            <p class="fp-empty company-feed-empty" hidden>No stories match.</p>
          {% else %}
            <p class="home-empty">No stories recorded for {{ co.symbol }} in this period.</p>
          {% endif %}
        </section>

        <aside class="company-side-deck">
          <section class="company-side-box">
            <h2 class="fp-heading">Coming up</h2>
            {% if co_events %}
            <ul class="fp-side-list">
              {% for ev in co_events %}
              <li class="fp-event" data-until="{{ ev.event_date }}">
                <span class="fp-event-date">{{ short_date(ev.event_date) }}</span>
                <span class="fp-event-text">{{ event_kind(ev.event_type or '') }}<span class="company-side-sub"><span data-rel-date="{{ ev.event_date }}">{{ relative_day(ev.event_date) }}</span> · from “{{ ev.headline }}”</span></span>
              </li>
              {% endfor %}
            </ul>
            {% else %}
            <p class="home-empty">Nothing scheduled.</p>
            {% endif %}
          </section>

          {% set co_inds = [] %}
          {% for ind in economic_indicators %}{% if ind.tickers_list and co.symbol in ind.tickers_list %}{% set _ = co_inds.append(ind) %}{% endif %}{% endfor %}
          {% if co_inds or co.macro_sensitivities %}
          <section class="company-side-box">
            <h2 class="fp-heading">What in the economy affects it</h2>
            <ul class="fp-side-list">
              {% for ind in economic_indicators %}
              {% if ind.tickers_list and co.symbol in ind.tickers_list %}
              <li class="fp-indicator" title="{{ ind.context_note }}">
                <span>{{ ind.name }}</span>
                <span class="fp-indicator-value">{{ ind.formatted_value.split(' (')[0] }}</span>
              </li>
              {% endif %}
              {% endfor %}
            </ul>
            {% if co.macro_sensitivities %}<p class="company-side-note">Also watching: {{ co.macro_sensitivities|join(', ')|replace('_', ' ') }}</p>{% endif %}
          </section>
          {% endif %}

          {% if co.key_customers or co.key_suppliers or co.competitors %}
          <section class="company-side-box">
            <h2 class="fp-heading">Customers, suppliers and competitors</h2>
            {% for label, names in [('Customers', co.key_customers), ('Suppliers', co.key_suppliers), ('Competitors', co.competitors)] %}
            {% if names %}
            <p class="feed-detail-label">{{ label }}</p>
            <p class="company-names">{% for name in names %}{% if name in watchlist_symbols %}<a href="{{ company_url(name) }}" class="ticker-badge">{{ name }}</a>{% else %}<span class="company-outside">{{ name }}</span>{% endif %}{% if not loop.last %}<span class="company-sep">, </span>{% endif %}{% endfor %}</p>
            {% endif %}
            {% endfor %}
          </section>
          {% endif %}
        </aside>
      </div>

      {% if has_perf %}
      <section class="comparative-perf-card" id="compPerfCard-{{ co.symbol }}" aria-label="Three-month performance">
        <h2 class="fp-heading">3 months against peers and the S&amp;P 500</h2>
        <p class="econ-note">Is {{ co.symbol }}'s move normal or unusual? Percent change since the start of the 3 months.</p>
        <div class="perf-kpi-grid" id="compPerfKpi-{{ co.symbol }}"></div>
        <div class="perf-chart-box"><canvas id="compPerfCanvas-{{ co.symbol }}" role="img" aria-label="Line chart of {{ co.symbol }}, its peers, and the S&amp;P 500. The table below has the figures."></canvas></div>
        <div class="perf-table-wrap">
          <table class="perf-table" id="compPerfTable-{{ co.symbol }}"></table>
        </div>
      </section>
      {% endif %}
    </article>
    </main>
  </div>

  <script type="application/json" id="companyPerf">{{ company_perf_json|safe }}</script>
  <script>
    """ + SHARED_MOBILE_JS + COMPANY_SHARED_JS + """

    // The price data sits in a data block, so every company page runs exactly the same script
    // and one Content-Security-Policy covers them all.
    let perfData = {};
    try { perfData = JSON.parse(document.getElementById('companyPerf')?.textContent || '{}'); } catch (e) { perfData = {}; }
    const companyChartInstances = {};
    const currentCompany = document.querySelector('.company-profile-container')?.dataset.ticker || '';

    function trackRecentlyViewedCompany(ticker) {
      if (!ticker) return;
      try {
        const sym = ticker.toUpperCase().trim();
        let stored = JSON.parse(localStorage.getItem('stockpulse_recently_viewed') || '[]');
        if (!Array.isArray(stored)) stored = [];
        stored = stored.filter(item => {
          const s = typeof item === 'string' ? item : item.symbol;
          return s && s.toUpperCase() !== sym;
        });
        stored.unshift({
          symbol: sym,
          visitedAt: Date.now()
        });
        localStorage.setItem('stockpulse_recently_viewed', JSON.stringify(stored.slice(0, 8)));
      } catch (e) {
        console.error('Failed to track recently viewed company:', e);
      }
    }

    function renderCompanyComparativeChart(symbol) {
      if (!perfData || !perfData.companies) return;
      const coData = perfData.companies[symbol];
      if (!coData) return;

      const isPhone = window.innerWidth <= 480;
      const isNarrow = window.innerWidth <= 768;

      const kpiGrid = document.getElementById('compPerfKpi-' + symbol);
      const table = document.getElementById('compPerfTable-' + symbol);
      const canvas = document.getElementById('compPerfCanvas-' + symbol);
      if (!canvas) return;

      const target = coData.target;
      const comps = coData.competitors || [];
      const spy = coData.benchmark;

      const targetColor = cssColor('--text-primary');
      const compColors = [cssColor('--series-1'), cssColor('--series-2'), cssColor('--series-3')];
      const spyColor = cssColor('--text-muted');

      // 1. KPI Ribbon
      if (kpiGrid && target) {
        const tgtPct = target.total_pct_change;

        const alphaPeers = coData.alpha_vs_peers;

        const spyPct = spy ? spy.total_pct_change : 0;
        const avgPeerPct = coData.avg_competitor_pct;

        kpiGrid.innerHTML = `
          <div class="perf-kpi-box">
            <div class="perf-kpi-label">${escapeHtml(symbol)} over 3 months</div>
            <div class="perf-kpi-val ${tgtPct >= 0 ? 'tone-up' : 'tone-down'}">${tgtPct >= 0 ? '+' : ''}${tgtPct.toFixed(2)}%</div>
            <div class="perf-kpi-sub">Latest: $${target.latest_price.toFixed(2)}</div>
          </div>
          <div class="perf-kpi-box">
            <div class="perf-kpi-label">Peers on average</div>
            <div class="perf-kpi-val ${avgPeerPct >= 0 ? 'tone-up' : 'tone-down'}\">${avgPeerPct >= 0 ? '+' : ''}${avgPeerPct.toFixed(2)}%</div>
            <div class="perf-kpi-sub">${escapeHtml(comps.map(c => c.symbol).join(', ') || 'None')}</div>
          </div>
          <div class="perf-kpi-box">
            <div class="perf-kpi-label">S&P 500 (SPY)</div>
            <div class="perf-kpi-val ${spyPct >= 0 ? 'tone-up' : 'tone-down'}\">${spyPct >= 0 ? '+' : ''}${spyPct.toFixed(2)}%</div>
            <div class="perf-kpi-sub">The wider market</div>
          </div>
          <div class="perf-kpi-box">
            <div class="perf-kpi-label">Compared with peers</div>
            <div class="perf-kpi-val ${alphaPeers >= 0 ? 'tone-up' : 'tone-down'}">${alphaPeers >= 0 ? '+' : ''}${alphaPeers.toFixed(2)}%</div>
            <div class="perf-kpi-sub tone-strong ${coData.assessment_type === 'positive' ? 'tone-up' : (coData.assessment_type === 'negative' ? 'tone-down' : 'tone-flat')}">${escapeHtml(plainAssessment(coData.assessment))}</div>
          </div>
        `;
      }

      // 2. Peer Table
      if (table && target) {
        let rowsHtml = `
          <thead>
            <tr>
              <th>Name</th>
              <th>Role</th>
              <th>Start</th>
              <th>Latest</th>
              <th>Change</th>
              <th>Against ${escapeHtml(symbol)}</th>
            </tr>
          </thead>
          <tbody>
            <tr class="perf-row-target">
              <td><span class="ticker-badge ticker-${escapeHtml(symbol)}">${escapeHtml(symbol)}</span> ${escapeHtml(coData.name)}</td>
              <td>This company</td>
              <td class="perf-num">$${target.base_price.toFixed(2)}</td>
              <td class="perf-num">$${target.latest_price.toFixed(2)}</td>
              <td class="perf-num ${target.total_pct_change >= 0 ? 'tone-up' : 'tone-down'}\">${target.total_pct_change >= 0 ? '+' : ''}${target.total_pct_change.toFixed(2)}%</td>
              <td class="perf-num">&mdash;</td>
            </tr>
        `;

        comps.forEach((c, idx) => {
          const delta = (c.total_pct_change - target.total_pct_change).toFixed(2);
          rowsHtml += `
            <tr>
              <td>${KNOWN_SYMBOLS.has(c.symbol) ? `<a href="${companyHref(c.symbol)}" class="ticker-badge">${escapeHtml(c.symbol)}</a>` : `<span class="ticker-badge">${escapeHtml(c.symbol)}</span>`}</td>
              <td>Peer</td>
              <td class="perf-num">$${c.base_price.toFixed(2)}</td>
              <td class="perf-num">$${c.latest_price.toFixed(2)}</td>
              <td class="perf-num ${c.total_pct_change >= 0 ? 'tone-up' : 'tone-down'}\">${c.total_pct_change >= 0 ? '+' : ''}${c.total_pct_change.toFixed(2)}%</td>
              <td class="perf-num ${delta >= 0 ? 'tone-up' : 'tone-down'}\">${delta >= 0 ? '+' : ''}${delta}%</td>
            </tr>
          `;
        });

        if (spy) {
          const spyDelta = (spy.total_pct_change - target.total_pct_change).toFixed(2);
          rowsHtml += `
            <tr>
              <td><span class="ticker-badge">SPY</span> S&amp;P 500 ETF</td>
              <td>Benchmark</td>
              <td class="perf-num">$${spy.base_price.toFixed(2)}</td>
              <td class="perf-num">$${spy.latest_price.toFixed(2)}</td>
              <td class="perf-num ${spy.total_pct_change >= 0 ? 'tone-up' : 'tone-down'}\">${spy.total_pct_change >= 0 ? '+' : ''}${spy.total_pct_change.toFixed(2)}%</td>
              <td class="perf-num ${spyDelta >= 0 ? 'tone-up' : 'tone-down'}\">${spyDelta >= 0 ? '+' : ''}${spyDelta}%</td>
            </tr>
          `;
        }

        rowsHtml += `</tbody>`;
        table.innerHTML = rowsHtml;
      }

      // 3. Render Chart
      if (companyChartInstances[symbol]) {
        companyChartInstances[symbol].destroy();
      }

      if (!target || !target.series) return;
      const labels = target.series.map(pt => shortDay(pt.date));

      const datasets = [
        {
          label: symbol,
          data: target.series.map(pt => pt.pct_change),
          borderColor: targetColor,
          borderWidth: 2.5,
          fill: false,
          tension: 0.15,
          pointRadius: 0,
          pointHoverRadius: 5,
        }
      ];

      comps.forEach((c, idx) => {
        const color = compColors[idx % compColors.length];
        datasets.push({
          label: c.symbol,
          data: c.series.map(pt => pt.pct_change),
          borderColor: color,
          borderWidth: 1.5,
          fill: false,
          tension: 0.15,
          pointRadius: 0,
          pointHoverRadius: 4,
        });
      });

      if (spy && spy.series) {
        datasets.push({
          label: 'S&P 500 (SPY)',
          data: spy.series.map(pt => pt.pct_change),
          borderColor: spyColor,
          borderWidth: isPhone ? 1.5 : 2,
          borderDash: [5, 5],
          fill: false,
          tension: 0.25,
          pointRadius: 0,
          pointHoverRadius: 4,
        });
      }

      companyChartInstances[symbol] = new Chart(canvas, {
        type: 'line',
        data: { labels, datasets },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          interaction: { mode: 'index', intersect: false },
          plugins: {
            legend: {
              display: true,
              position: 'top',
              align: isPhone ? 'center' : 'end',
              labels: {
                boxWidth: isPhone ? 10 : 14,
                boxHeight: 3,
                font: { family: CHART_FONT, size: isPhone ? 10 : 11 },
                color: cssColor('--text-secondary'),
                padding: isPhone ? 8 : 12
              }
            },
            tooltip: {
              backgroundColor: cssColor('--text-primary'),
              titleColor: cssColor('--bg-base'),
              bodyColor: cssColor('--bg-base'),
              titleFont: { family: CHART_FONT, size: 12, weight: '500' },
              bodyFont: { family: CHART_FONT, size: 11 },
              padding: 10,
              cornerRadius: 8,
              callbacks: {
                label: function(context) {
                  return `${context.dataset.label}: ${context.parsed.y >= 0 ? '+' : ''}${context.parsed.y.toFixed(2)}%`;
                }
              }
            }
          },
          scales: {
            x: {
              grid: { display: false },
              ticks: {
                maxTicksLimit: isPhone ? 4 : (isNarrow ? 5 : 8),
                font: { family: CHART_FONT, size: isPhone ? 8.5 : 10 },
                color: cssColor('--text-muted'),
                maxRotation: 0
              }
            },
            y: {
              grid: { color: cssColor('--border-subtle') },
              ticks: {
                callback: function(val) { return (val >= 0 ? '+' : '') + val + '%'; },
                font: { family: CHART_FONT, size: isPhone ? 8.5 : 10 },
                color: cssColor('--text-muted'),
                maxTicksLimit: isPhone ? 4 : 6
              }
            }
          }
        }
      });
    }

    // Each tab shows its 5 most important stories until "Show all" is pressed; a search shows every match.
    const COMPANY_TAB_LIMIT = 5;

    function applyCompanyFeedFilter(container) {
      const ticker = container.dataset.ticker;
      const tab = container.dataset.tab || container.querySelector('.company-tab.active')?.dataset.tab || 'news';
      const input = document.getElementById('search-' + ticker);
      const query = (input ? input.value : '').toLowerCase().trim();
      const expanded = container.dataset.expanded === tab;
      let matched = 0;
      let shown = 0;
      container.querySelectorAll('.company-news-item').forEach(row => {
        const match = row.dataset.tab === tab && (!query || (row.textContent || '').toLowerCase().includes(query));
        if (match) matched += 1;
        const show = match && (query || expanded || matched <= COMPANY_TAB_LIMIT);
        row.hidden = !show;
        if (show) shown += 1;
      });
      container.querySelectorAll('[data-tab-only]').forEach(el => { el.hidden = el.dataset.tabOnly !== tab; });
      const more = container.querySelector('.company-more');
      if (more) {
        more.hidden = Boolean(query) || matched <= COMPANY_TAB_LIMIT;
        more.textContent = expanded ? 'Show fewer' : `Show all ${matched}`;
        more.setAttribute('aria-expanded', String(expanded));
      }
      const empty = container.querySelector('.company-feed-empty');
      if (empty) empty.hidden = shown !== 0;
    }

    function setCompanyTab(btn) {
      const container = document.getElementById('profile-' + btn.dataset.ticker);
      if (!container || btn.disabled) return;
      container.dataset.tab = btn.dataset.tab;
      delete container.dataset.expanded;
      container.querySelectorAll('.company-tab').forEach(t => {
        const on = t === btn;
        t.classList.toggle('active', on);
        t.setAttribute('aria-selected', String(on));
      });
      applyCompanyFeedFilter(container);
    }

    function showAllCompanyStories(btn) {
      const container = document.getElementById('profile-' + btn.dataset.ticker);
      if (!container) return;
      const tab = container.dataset.tab || container.querySelector('.company-tab.active')?.dataset.tab;
      if (container.dataset.expanded === tab) delete container.dataset.expanded;
      else container.dataset.expanded = tab;
      applyCompanyFeedFilter(container);
    }

    function searchCompanyFeed(ticker) {
      const container = document.getElementById('profile-' + ticker);
      if (container) applyCompanyFeedFilter(container);
    }

    document.addEventListener('DOMContentLoaded', () => {
      document.querySelectorAll('.company-profile-container').forEach(applyCompanyFeedFilter);
      renderFollowingStrip(currentCompany);
      if (KNOWN_SYMBOLS.has(currentCompany)) {
        trackRecentlyViewedCompany(currentCompany);
        noteRead(currentCompany, 'page');
      }
      renderCompanyComparativeChart(currentCompany);
    });
    document.addEventListener('followchange', () => renderFollowingStrip(currentCompany));
    document.addEventListener('themechange', () => renderCompanyComparativeChart(currentCompany));
  </script>
</body>
</html>
"""


# ==============================================================================
# MASTER RENDER ENGINE
# ==============================================================================
def _short_date(value: Optional[str]) -> str:
    """Turn '2026-11-04' into 'Nov 4'. Anything unparseable is returned unchanged."""
    try:
        parsed = datetime.strptime(str(value), "%Y-%m-%d")
    except ValueError:
        return str(value or "")
    return f"{parsed.strftime('%b')} {parsed.day}"


def _event_kind(event_type: str) -> str:
    """Short label for a calendar event type, matching the page's filter groups."""
    if "Earnings" in event_type:
        return "Earnings call"
    if "Dividend" in event_type:
        return "Dividend"
    if "SEC" in event_type or "Statutory" in event_type:
        return "SEC deadline"
    return "Conference"


def _calendar_view(events: List[Dict[str, Any]], today: Optional[date] = None) -> Dict[str, Any]:
    """Lay calendar events out for the timeline strip and the week-by-week agenda."""
    today = today or date.today()
    dated = []
    for index, event in enumerate(events):
        try:
            when = date.fromisoformat(str(event.get("event_date")))
        except ValueError:
            continue
        dated.append((when, dict(event, kind=_event_kind(event.get("event_type") or ""), anchor=f"event-{index}")))
    if not dated:
        return {"marks": [], "months": [], "weeks": [], "today_pos": 0}

    start = min(today, dated[0][0])
    end = max(start + timedelta(days=28), max(when for when, _ in dated))
    span = max((end - start).days, 1)

    def position(when: date) -> float:
        return round((when - start).days / span * 100, 2)

    months = []
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        # Skip a month label that would collide with the "Today" label.
        if cursor >= start and position(cursor) - position(today) > 7:
            months.append({"label": cursor.strftime("%b"), "pos": position(cursor)})
        cursor = date(cursor.year + cursor.month // 12, cursor.month % 12 + 1, 1)

    marks = []
    lanes: Dict[date, int] = {}
    weeks: Dict[date, Dict[str, Any]] = {}
    this_monday = today - timedelta(days=today.weekday())
    for when, event in dated:
        lane = lanes.get(when, 0)
        lanes[when] = lane + 1
        marks.append({
            "pos": position(when),
            "lane": min(lane, 3),
            "anchor": event["anchor"],
            "ticker": event.get("ticker"),
            "kind": event["kind"],
            "event_type": event.get("event_type"),
            "estimated": event.get("source_type") == "ESTIMATED_RULE",
            "date": _short_date(event.get("event_date")),
        })
        monday = when - timedelta(days=when.weekday())
        if monday == this_monday:
            label = "This week"
        elif monday == this_monday + timedelta(days=7):
            label = "Next week"
        elif monday < this_monday:
            label = "Past"
        else:
            label = f"Week of {_short_date(monday.isoformat())}"
        weeks.setdefault(monday, {"label": label, "events": []})["events"].append(event)

    return {"marks": marks, "months": months, "weeks": [weeks[k] for k in sorted(weeks)], "today_pos": position(today)}


EVENT_TYPES = {
    # key: (filter group, title)
    "earnings": "Earnings call",
    "dividend": "Dividend date",
    "sec": "Quarterly report due",
    "conference": "Investor conference",
}


def _event_type_key(event_type: str) -> str:
    if "Earnings" in event_type:
        return "earnings"
    if "Dividend" in event_type:
        return "dividend"
    if "SEC" in event_type or "Statutory" in event_type:
        return "sec"
    return "conference"


# The scorer's notes ("Source: +3 (Material SEC Filing)") in the words a reader would use.
BREAKDOWN_WORDS = {
    "Routine SEC Filing": "a routine SEC filing", "Material SEC Filing": "an SEC filing about results, a deal or leadership",
    "Capital SEC Filing": "an SEC filing about raising or returning money", "SEC Filing": "an SEC filing",
    "Material Company Announcement": "the company's own announcement of results, a deal or leadership",
    "Company Announcement": "the company's own announcement", "News Media / Press": "a news report on results, a deal or leadership",
    "News Media": "a news report", "Press": "a news report", "Named": "names the company in the headline",
    "Not named": "doesn't name the company", "List or roundup": "a stock-picking list or market roundup",
    "Question or price take": "opinion: a question or a view on the price, not a report",
    "Market research advert": "a market-research advert",
}


def _plain_breakdown(text: str) -> str:
    """"Base: 8 (Earnings & Financials) | Source: +1 (News Media / Press) | … => Score: 10.0" as
    "Earnings & Financials 8 · a news report on results, a deal or leadership +1 · …"."""
    parts = []
    for part in re.split(r"\s*\|\s*|\s*·\s*", re.sub(r"\s*=>.*$", "", text or "")):
        m = re.match(r"\s*([^:]+):\s*([+-]?[\d.]+)\s*(?:\((.*)\))?\s*$", part)
        if not m:
            continue
        label, value, note = m.group(1).strip(), m.group(2), (m.group(3) or "").strip()
        number = value.replace("-", "−")
        if label == "Base":
            parts.append(f"{note or 'Story'} {number}")
        elif label == "Recency":
            age = re.sub(r"\s*\([+-]?[\d.]+\)$", "", note).replace("h old", " hours old").replace("-72", " to 72")
            parts.append(f"{age} {number}")
        elif label == "Duplicate":
            parts.append(f"repeats another story {number}")
        else:
            parts.append(f"{BREAKDOWN_WORDS.get(note, note or label.lower())} {number}")
    return " · ".join(parts)


OUTLET_NAMES = {"SeekingAlpha": "Seeking Alpha", "MarketWatch": "MarketWatch", "Fintel": "Fintel"}


def _source_line(item: Dict[str, Any]) -> str:
    """Where a story is from, as a reader would say it: "SEC filing · Form 4", "Press release", "Yahoo"."""
    source = item.get("source") or ""
    form = str(item.get("form_or_type") or item.get("form") or "").strip()
    if source == "sec_edgar":
        if re.fullmatch(r"\d+", form):
            form = f"Form {form}"
        elif form.upper().startswith("SCHEDULE "):
            form = "Schedule " + form[9:]
        return f"SEC filing · {form}" if form else "SEC filing"
    if source == "company_ir":
        return "Press release"
    if form and form.upper() not in ("NEWS MEDIA", "PRESS_RELEASE"):
        return OUTLET_NAMES.get(form, form)
    return item.get("source_label") or "News"


def _pct(value: Any) -> str:
    """+2.8% / −9.3% / 0.0%, with a real minus sign."""
    try:
        v = round(float(value), 1)
    except (TypeError, ValueError):
        return ""
    return f"{'+' if v > 0 else '−' if v < 0 else ''}{abs(v):.1f}%"


def _relative_day(when: date, today: date) -> str:
    days = (when - today).days
    if days == 0:
        return "Today"
    if days == 1:
        return "Tomorrow"
    if 1 < days < 14:
        return f"In {days} days"
    if days >= 14:
        # Halves round up, as Math.round does in the browser (Python's round() goes to even).
        weeks = int(days / 7 + 0.5)
        return f"In {weeks} weeks" if days < 60 else f"In about {int(days / 30 + 0.5)} months"
    if days == -1:
        return "Yesterday"
    return f"{-days} days ago"


def _relative_day_text(value: Any, today: Optional[date] = None) -> str:
    """_relative_day for a stored date string; the page works it out again in the browser."""
    try:
        return _relative_day(date.fromisoformat(str(value)[:10]), today or date.today())
    except ValueError:
        return ""


def _calendar_agenda(events: List[Dict[str, Any]], names: Dict[str, str], today: Optional[date] = None) -> Dict[str, Any]:
    """Upcoming events as an agenda: sections (This week, Next week, then by month) of days of events."""
    today = today or date.today()
    this_monday = today - timedelta(days=today.weekday())
    sections: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    count = 0
    first = None
    for index, event in enumerate(sorted(events, key=lambda e: str(e.get("event_date")))):
        try:
            when = date.fromisoformat(str(event.get("event_date")))
        except ValueError:
            continue
        if when < today:
            continue
        key = _event_type_key(event.get("event_type") or "")
        ticker = event.get("ticker") or ""
        entry = {
            "id": f"event-{index}",
            "type": key,
            "title": EVENT_TYPES[key],
            "ticker": ticker,
            "company": names.get(ticker) or event.get("company_name") or ticker,
            "estimated": event.get("source_type") == "ESTIMATED_RULE",
            "headline": event.get("headline") or "",
            "url": event.get("source_url") or "",
            "date": when.isoformat(),
            "relative": _relative_day(when, today),
        }
        monday = when - timedelta(days=when.weekday())
        week = ""
        if monday == this_monday:
            label, week = "This week", monday.isoformat()
        elif monday == this_monday + timedelta(days=7):
            label, week = "Next week", monday.isoformat()
        elif when.month == today.month and when.year == today.year:
            label = f"Later in {when.strftime('%B')}"
        else:
            label = when.strftime("%B") if when.year == today.year else when.strftime("%B %Y")
        if label not in sections:
            sections[label] = {"label": label, "week": week, "days": {}}
            order.append(label)
        days = sections[label]["days"]
        if when not in days:
            days[when] = {
                "date": when.isoformat(),
                "weekday": when.strftime("%a"),
                "day": when.day,
                "month": when.strftime("%b"),
                "is_today": when == today,
                "events": [],
            }
        days[when]["events"].append(entry)
        count += 1
        first = first or entry
    return {
        "count": count,
        "first": first,
        "sections": [{"label": sections[k]["label"], "week": sections[k]["week"], "days": [sections[k]["days"][d] for d in sorted(sections[k]["days"])]} for k in order],
    }


FEED_DAYS = 30
# Home's 3-month map: past this many companies it shows the best and worst few, and the rest on request.
HEAT_FOLD_OVER = 60
HEAT_FOLD_KEEP = 20
HOME_STORIES_PER_COMPANY = 6
HOME_ITEM_FIELDS = ("ticker", "related_tickers_list", "source", "category", "score", "published_date", "created_at",
                    "url", "clean_headline", "story_text", "ai_summary", "form_or_type")


def _home_data(items: List[Dict[str, Any]], companies: List[Dict[str, Any]], today: Optional[date] = None) -> Dict[str, Any]:
    """What Home's script needs, and no more: each company's few most important recent stories,
    when each recent story arrived (for "since your last visit"), and how companies relate.

    Everyone downloads the same data, so which companies a visitor follows never leaves the browser."""
    recent = _feed_window(items, today)
    known = {c["symbol"] for c in companies}
    picked: Dict[str, Dict[str, Any]] = {}
    for sym, stories in _stories_by_company(recent).items():
        if sym not in known:
            continue
        ranked = sorted(stories, key=lambda it: (it.get("score") or 0, str(it.get("published_date") or "")), reverse=True)
        for it in ranked[:HOME_STORIES_PER_COMPANY]:
            picked.setdefault(it.get("item_uid") or id(it), it)
    home_items = [{k: it.get(k) for k in HOME_ITEM_FIELDS} for it in recent if (it.get("item_uid") or id(it)) in picked]
    arrivals = [[str(it.get("created_at") or ""), [it.get("ticker")] + [t for t in it.get("related_tickers_list") or [] if t]]
                for it in recent if it.get("created_at")]

    def linked(values):
        return [str(v).upper() for v in values or [] if str(v).upper() in known]

    slim_companies = [{
        "symbol": c["symbol"], "name": c["name"], "sector": c.get("sector", ""), "macro_sector": c.get("macro_sector", ""), "story_count": c.get("story_count", 0),
        "key_customers": linked(c.get("key_customers")), "key_suppliers": linked(c.get("key_suppliers")),
        "competitors": linked(c.get("competitors")),
    } for c in companies]
    return {"items": home_items, "arrivals": arrivals, "companies": slim_companies}


FEED_FIRST = 40


def _feed_window(items: List[Dict[str, Any]], today: Optional[date] = None) -> List[Dict[str, Any]]:
    """The stories from the last FEED_DAYS days, most important first.

    The days count back from the newest story rather than from today, so a pause in collection
    leaves the last month on show instead of an empty feed."""
    today = (today or date.today()).isoformat()
    dates = [d for d in (str(it.get("published_date") or "")[:10] for it in items)
             if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) and d <= today]
    if not dates:
        return []
    newest = datetime.strptime(max(dates), "%Y-%m-%d").date()
    since = (newest - timedelta(days=FEED_DAYS)).isoformat()
    window = [it for it in items if since <= str(it.get("published_date") or "")[:10] <= today]
    return sorted(window, key=lambda it: (it.get("score") or 0, str(it.get("published_date") or "")), reverse=True)


# What a reader calls each kind of story. News services' articles fall in the catch-all category,
# which reads as if the company announced them, so they're called news instead.
def _mark_story(it: Dict[str, Any]) -> Dict[str, Any]:
    """Flag opinion pieces and name the kind of story plainly, for the feed's rows."""
    breakdown = it.get("score_breakdown") or ""
    it["is_opinion"] = "Opinion:" in breakdown or "Stock picks:" in breakdown
    is_news = it.get("source") in ("news_media", "finnhub")
    it["kind_label"] = "News" if is_news and it.get("category") == "Company Announcement" else (it.get("category") or "")
    return it


def _feed_record(it: Dict[str, Any]) -> Dict[str, Any]:
    """One story as the feed's script needs it."""
    refs = [[r.get("related_ticker"), r.get("impact_note") or ""] for r in it.get("cross_references_list") or []
            if r.get("related_ticker")]
    return {
        "ticker": it.get("ticker") or "", "company": it.get("company_name") or "", "sector": it.get("macro_sector") or "",
        "category": it.get("category") or "", "source": it.get("source") or "", "source_label": it.get("source_label") or "",
        "form": it.get("form_or_type") or "", "via": _source_line(it), "score": it.get("score") or 0, "date": str(it.get("published_date") or ""),
        "url": it.get("url") or "", "headline": it.get("clean_headline") or it.get("headline") or "",
        "text": it.get("story_text") or "", "ai": it.get("ai_summary") or "",
        "related": [t for t in it.get("related_tickers_list") or [] if t and t != it.get("ticker")],
        "refs": refs, "breakdown": _plain_breakdown(it.get("score_breakdown") or ""),
        "created": str(it.get("created_at") or "")[:19], "opinion": bool(it.get("is_opinion")),
        "label": it.get("kind_label") or "",
    }


def _trending(items: List[Dict[str, Any]], companies: List[Dict[str, Any]], today: Optional[date] = None, limit: int = 8) -> List[Dict[str, Any]]:
    """Companies with the most important news in the last 7 days, each with the real reasons why."""
    today = today or date.today()
    since = (today - timedelta(days=7)).isoformat()
    by_symbol = {c["symbol"]: c for c in companies}
    scores: Dict[str, Dict[str, Any]] = {}
    for it in items:
        sym = it.get("ticker")
        if sym not in by_symbol or str(it.get("published_date") or "") < since:
            continue
        entry = scores.setdefault(sym, {"weight": 0.0, "count": 0, "results": None})
        entry["weight"] += float(it.get("score") or 0)
        entry["count"] += 1
        if it.get("category") == "Earnings & Financials" and not entry["results"]:
            entry["results"] = it.get("published_date")
    ranked = sorted((s for s in scores.items() if s[1]["count"] >= 2), key=lambda kv: kv[1]["weight"], reverse=True)
    out = []
    for sym, entry in ranked[:limit]:
        co = by_symbol[sym]
        reasons = [f"{entry['count']} stories this week"]
        if entry["results"]:
            reasons.append(f"Results out {_short_date(entry['results'])}")
        move = co.get("move_pct")
        if move is not None and abs(move) >= 10:
            reasons.append(f"{move:+.0f}% in 3 months")
        out.append({"symbol": sym, "name": co.get("name") or sym, "reason": " · ".join(reasons)})
    return out


def _standouts(sectors: List[Dict[str, Any]], measured: Dict[str, Any], limit: int = 5) -> Dict[str, List[Dict[str, Any]]]:
    """The companies furthest ahead of and behind the S&P 500 over three months, for Companies."""
    cos = [c for s in sectors for c in s["companies"] if c["symbol"] in measured]
    ranked = sorted(cos, key=lambda c: c["alpha_vs_spy"], reverse=True)
    pick = lambda rows: [{"symbol": c["symbol"], "name": c["name"], "ahead": c["alpha_vs_spy"]} for c in rows]  # noqa: E731
    return {"ahead": pick([c for c in ranked if c["alpha_vs_spy"] > 0][:limit]),
            "behind": pick([c for c in reversed(ranked) if c["alpha_vs_spy"] < 0][:limit])}


def _economic_schedule(events: List[Dict[str, Any]], today: Optional[date] = None) -> List[Dict[str, Any]]:
    """Sort releases by date and work out timing now, since the stored labels can be stale."""
    today = today or date.today()
    rows = []
    for event in events:
        row = dict(event, timing="")
        try:
            row["timing"] = _relative_day(date.fromisoformat(str(event.get("date"))), today)
        except ValueError:
            pass
        rows.append(row)
    return sorted(rows, key=lambda r: str(r.get("date")))


def _orbit_companies(
    items: List[Dict[str, Any]], companies: List[Dict[str, Any]], today: Optional[date] = None
) -> List[Dict[str, Any]]:
    """Watchlist companies for the Home ring, biggest recent story first; no stories go last.

    "New" means published in the last 7 days, the same window the live lookup uses for news.
    """
    today = today or date.today()
    top_scores: Dict[str, float] = {}
    new_counts: Dict[str, int] = {}
    for item in items:
        ticker, score = item.get("ticker"), item.get("score")
        if not ticker or score is None:
            continue
        top_scores[ticker] = max(score, top_scores.get(ticker, score))
        try:
            age = (today - date.fromisoformat(str(item.get("published_date"))[:10])).days
        except ValueError:
            continue
        if 0 <= age <= 7:
            new_counts[ticker] = new_counts.get(ticker, 0) + 1
    ranked = [
        {
            "symbol": co.get("symbol", ""),
            "name": co.get("name", ""),
            "top_score": top_scores.get(co.get("symbol")),
            "new_count": new_counts.get(co.get("symbol"), 0),
            "move_pct": co.get("move_pct"),
            "spark": co.get("spark", ""),
        }
        for co in companies
    ]
    ranked.sort(key=lambda co: (co["top_score"] is None, -(co["top_score"] or 0), -co["new_count"], co["symbol"]))
    return ranked


def _sparkline_points(series: Any, width: int = 100, height: int = 28, samples: int = 24) -> str:
    """SVG polyline points for a price series, thinned out so 30 chips stay small in the page."""
    closes = [pt["close"] for pt in series or []
              if isinstance(pt, dict) and isinstance(pt.get("close"), (int, float))]
    if len(closes) < 2:
        return ""
    step = max(1, (len(closes) - 1) / (samples - 1))
    picked = [closes[round(i * step)] for i in range(int((len(closes) - 1) / step) + 1)]
    if picked[-1] != closes[-1]:
        picked.append(closes[-1])
    low, high = min(picked), max(picked)
    spread = (high - low) or 1
    last = len(picked) - 1
    return " ".join(f"{i * width / last:.1f},{height - (v - low) / spread * height:.1f}" for i, v in enumerate(picked))


def _heat_class(pct: float) -> str:
    """The map's colour step. Under 2% either way reads as flat."""
    size = abs(pct)
    if size < 2:
        return "heat-n"
    level = 1 if size < 8 else (2 if size < 16 else 3)
    return f"heat-{'u' if pct > 0 else 'd'}{level}"


RESULT_PERIOD = re.compile(r"^(Quarter|Year) ended ([A-Z][a-z]{2} \d{1,2}, \d{4}): (.+?)\.(?: Changes are against.*)?$")
RESULT_PART = re.compile(
    r"^(revenue|net income|net loss|diluted earnings per share) (-?\$[\d,.]+(?: (?:billion|million))?)(?:, (.+))?$"
)
RESULT_LABELS = {
    "revenue": "Revenue",
    "net income": "Net income",
    "net loss": "Net loss",
    "diluted earnings per share": "Earnings per share",
}
INSIDER_TRADE = re.compile(
    r"\b(sold|bought) ([\d,]+) shares at (?:an average of )?\$[\d,.]+, about \$([\d,.]+)( million| billion)?"
)


def _latest_results(symbol: str, items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Revenue, profit and EPS from the company's newest 10-Q or 10-K, as the filing reader wrote them.

    Returns None when there is no such filing, or its sentence isn't in the expected shape, so the
    page shows nothing rather than a guess.
    """
    reports = [
        it for it in items
        if it.get("ticker") == symbol
        and it.get("source") == "sec_edgar"
        and str(it.get("form_or_type") or "").upper().split("/")[0] in ("10-Q", "10-K")
        and RESULT_PERIOD.match(clean_text(it.get("summary") or ""))
    ]
    if not reports:
        return None
    report = max(reports, key=lambda it: str(it.get("published_date") or ""))
    m = RESULT_PERIOD.match(clean_text(report.get("summary") or ""))
    figures = []
    for part in m.group(3).split("; "):
        pm = RESULT_PART.match(part.strip())
        if not pm:
            continue
        change = pm.group(3) or ""
        tone = "tone-up" if change.startswith("up") else ("tone-down" if change.startswith("down") else "")
        figures.append({"label": RESULT_LABELS[pm.group(1)], "value": pm.group(2), "change": change, "tone": tone})
    if not figures:
        return None
    return {
        "period": f"{m.group(1)} ended {m.group(2)}",
        "form": str(report.get("form_or_type") or ""),
        "filed": report.get("published_date") or "",
        "url": report.get("url") or "",
        "figures": figures,
        "compared": any(f["change"] for f in figures),
    }


def _money_words(value: float) -> str:
    if value >= 1e9:
        return f"${value / 1e9:,.1f} billion"
    if value >= 1e6:
        return f"${value / 1e6:,.1f} million"
    return f"${value:,.0f}"


def _insider_rollup(symbol: str, items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """One line for a company's insider trades, added up from the Form 4 sentences on the page."""
    insider = [it for it in items if it.get("ticker") == symbol and it.get("category") == "Insider Transactions"]
    if not insider:
        return None
    totals = {"sold": [0, 0.0, 0], "bought": [0, 0.0, 0]}  # trades, value, pre-arranged
    for it in insider:
        text = clean_text(it.get("summary") or "")
        m = INSIDER_TRADE.search(text)
        if not m:
            continue
        unit = {" million": 1e6, " billion": 1e9}.get(m.group(4) or "", 1)
        entry = totals[m.group(1)]
        entry[0] += 1
        entry[1] += float(m.group(3).replace(",", "")) * unit
        entry[2] += "pre-arranged trading plan" in text
    since = min(str(it.get("published_date") or "") for it in insider)
    parts = []
    for verb in ("sold", "bought"):
        n, value, planned = totals[verb]
        if not n:
            continue
        line = f"{verb} about {_money_words(value)} in {n} {'trade' if n == 1 else 'trades'}"
        if planned == n:
            line += ", all pre-arranged" if n > 1 else ", pre-arranged"
        elif planned:
            line += f", {planned} of them pre-arranged"
        parts.append(line)
    if not parts:
        sentence = f"{len(insider)} insider {'filing' if len(insider) == 1 else 'filings'}, none an open-market trade."
    else:
        sentence = "Insiders " + ", and ".join(parts) + "."
        if not totals["bought"][0]:
            sentence += " No open-market purchases."
    return {"sentence": sentence, "since": since, "count": len(insider)}


# The five kinds of story someone can hide from For you. storyType() in the shared script sorts
# stories the same way as _story_type here.
STORY_TYPES = {
    "news": "News articles",
    "releases": "Company press releases",
    "results": "Results and reports",
    "insider": "Insider trades",
    "filings": "Other SEC filings",
}


def _story_type(item: Dict[str, Any]) -> str:
    category = item.get("category") or ""
    source = item.get("source") or ""
    if category == "Insider Transactions":
        return "insider"
    if category == "Earnings & Financials":
        return "results"
    if source == "sec_edgar":
        return "filings"
    if source == "company_ir":
        return "releases"
    return "news"


SEC_BOILERPLATE = "Official SEC submission"
FIGURE_PATTERN = re.compile(
    r"(?:US)?[$€£]\s?\d(?:[\d,.]*\d)?(?:\s?(?:million|billion|trillion|bn)\b)?"
    r"|[+\-−]?\d[\d,.]*\s?(?:%|percent\b)"
    r"|\b\d[\d,.]*\s(?:million|billion|trillion)\b",
    re.IGNORECASE,
)


def _story_text(item: Dict[str, Any]) -> str:
    """What the source itself said, which is where the real numbers are.

    SEC items only carry a filing reference, so they get nothing rather than filler. Sources cut
    long text off; a trailing fragment is dropped unless it has a figure in it.
    """
    text = clean_text(item.get("summary", "") or "")
    if not text or text.startswith(SEC_BOILERPLATE):
        return ""
    text = re.sub(r"(?<=[a-z%)])\.(?=[A-Z])", ". ", text)
    text = re.sub(r"^Key Takeaways\s*", "", text)
    if text.endswith(("...", "…")):
        body = text.rstrip(".… ")
        ends = [m.end() for m in re.finditer(r"[.!?][\"”’]?\s", body)]
        if ends and ends[-1] >= 60 and not re.search(r"\d", body[ends[-1]:]):
            return body[:ends[-1]].strip()
        return body + "…"
    return text


def _ai_summary(item: Dict[str, Any]) -> str:
    """Gemini's summary, only when it passed the number check (keyword templates are never shown)."""
    if not str(item.get("summary_origin") or "").startswith("ai:"):
        return ""
    return clean_text(item.get("llm_summary", "") or "")


def _figures_html(text: str) -> Markup:
    """Escape the text, then pick out money and percentages so they can be scanned."""
    return Markup(FIGURE_PATTERN.sub(lambda m: f'<strong class="fig">{m.group(0)}</strong>', str(escape(text or ""))))


def _next_earnings(events: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The first earnings event in an already date-sorted calendar, if any."""
    for event in events:
        if "earning" in f"{event.get('event_type', '')} {event.get('headline', '')}".lower():
            return event
    return None


def _compact_performance(perf: Dict[str, Any]) -> Dict[str, Any]:
    """The price bundles with each series once, by symbol; the Analytics page rebuilds the rest."""
    companies = perf.get("companies") or {}
    if not companies:
        return perf
    series: Dict[str, Any] = {}

    def ref(hist: Any) -> Optional[str]:
        if not isinstance(hist, dict) or not hist.get("symbol"):
            return None
        sym = str(hist["symbol"])
        if sym not in series:
            series[sym] = dict(hist, series=[{k: v for k, v in pt.items() if k != "timestamp"}
                                             for pt in hist.get("series") or []])
        return sym

    out = {}
    for sym, bundle in companies.items():
        out[sym] = dict(bundle, target=ref(bundle.get("target")), benchmark=ref(bundle.get("benchmark")),
                        competitors=[r for r in (ref(c) for c in bundle.get("competitors") or []) if r])
    return {k: v for k, v in perf.items() if k not in ("companies", "benchmark")} | {"companies": out, "series": series}


def _script_json(value: Any) -> str:
    """Serialize for a <script> block: no scraped text can end the block or open an HTML comment in it."""
    return (
        json.dumps(value)
        .replace("</", "<\\/")
        .replace("<!--", "\\u003c!--")
        .replace("<script", "\\u003cscript")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _safe_url(value: Any, fallback: str = "#") -> str:
    """Only absolute http(s) links reach an href, so a javascript: link in the data goes nowhere."""
    text = str(value or "").strip()
    return text if SAFE_URL_PATTERN.fullmatch(text) else fallback


# The styles and the script every page shares go in two files under /assets/, named after a hash of
# what's in them. Each page then carries only its own part, and a browser that has opened one page
# already has the rest: one download of about 200 KB instead of one with every page.
ASSETS_DIR = "assets"
EMPTY_STYLE_PATTERN = re.compile(r"\n?[ \t]*<style>\s*</style>")


def _asset_url(stem: str, ext: str, text: str) -> str:
    """/assets/<stem>.<hash>.<ext>: a new name whenever the contents change, so it can be cached for good."""
    return f"/{ASSETS_DIR}/{stem}.{hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]}.{ext}"


def _asset_attrs(url: str, text: str) -> str:
    """The address plus Subresource Integrity, so the browser runs the file only if it's exactly this text."""
    digest = base64.b64encode(hashlib.sha384(text.encode("utf-8")).digest()).decode("ascii")
    return f'"{url}" integrity="sha384-{digest}" crossorigin="anonymous"'


def _use_shared_files(html: str, css: str, css_url: str, js: str, js_url: str) -> str:
    """A rendered page with the shared styles and script swapped for links to the shared files.

    Each swap happens only where the page has the shared text exactly once, in its usual place;
    otherwise the page keeps it inline, so a page can only ever get lighter, never broken."""
    marker = "<style>\n" + css
    if css and html.count(marker) == 1:
        html = html.replace(marker, f'<link rel="stylesheet" href={_asset_attrs(css_url, css)}>\n  <style>\n', 1)
        html = EMPTY_STYLE_PATTERN.sub("", html, count=1)
    if js and html.count(js) == 1:
        at = html.index(js)
        start = html.rfind("<script>", 0, at)
        if start != -1 and not html[start + len("<script>"):at].strip():
            html = (html[:start] + f'<script src={_asset_attrs(js_url, js)}></script>\n  <script>'
                    + html[start + len("<script>"):at] + html[at + len(js):])
    return html


EMPTY_SCRIPT_PATTERN = re.compile(r"\n?[ \t]*<script>\s*</script>")


def _move_script_to_file(html: str, code: str, url: str) -> str:
    """A page with one long run of its own code (already inside a <script> block) loaded from url instead.

    The block is closed before the code and opened again after it, so everything still runs in the
    same order. Nothing changes unless the code is in the page exactly once."""
    if not code or html.count(code) != 1:
        return html
    html = html.replace(code, f'\n  </script>\n  <script src={_asset_attrs(url, code)}></script>\n  <script>\n', 1)
    return EMPTY_SCRIPT_PATTERN.sub("", html)


def _write_shared_files(site_dir: str, css: str, js: str) -> Tuple[str, str]:
    """Writes the shared stylesheet and script to site/assets/, clearing older versions. Returns their URLs."""
    folder = os.path.join(site_dir, ASSETS_DIR)
    os.makedirs(folder, exist_ok=True)
    for stale in glob.glob(os.path.join(folder, "*.css")) + glob.glob(os.path.join(folder, "*.js")):
        os.remove(stale)
    urls = []
    for stem, ext, text in (("site", "css", css), ("app", "js", js)):
        url = _asset_url(stem, ext, text)
        with open(os.path.join(site_dir, url.lstrip("/")), "w", encoding="utf-8") as f:
            f.write(text)
        urls.append(url)
    return urls[0], urls[1]


def _inline_hashes(html: str) -> Dict[str, List[str]]:
    """SHA-256 source expressions for each inline script and style block in a rendered page."""
    def digest(block: str) -> str:
        return "'sha256-" + base64.b64encode(hashlib.sha256(block.encode("utf-8")).digest()).decode("ascii") + "'"

    return {
        "script": sorted({digest(b) for b in INLINE_SCRIPT_PATTERN.findall(html)}),
        "style": sorted({digest(b) for b in INLINE_STYLE_PATTERN.findall(html)}),
    }


def _content_security_policy(html: str) -> str:
    """The policy for one rendered page. Inline code runs only if it matches this exact render."""
    hashes = _inline_hashes(html)
    script_sources = list(hashes["script"])
    # Chart.js and the shared script are files on this site; 'self' lets them load.
    if CHART_JS_URL in html or f'<script src="/{ASSETS_DIR}/' in html:
        script_sources.append("'self'")
    style_sources = list(hashes["style"])
    if f'<link rel="stylesheet" href="/{ASSETS_DIR}/' in html:
        style_sources.append("'self'")
    return "; ".join([
        "default-src 'none'",
        "script-src " + " ".join(script_sources),
        "style-src " + " ".join(style_sources),
        "img-src 'self' data:",
        "connect-src 'self'",
        # The web app manifest and the alerts service worker (/sw.js), both from this site only.
        "manifest-src 'self'",
        "worker-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    ])


TICKER_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,9}$")


def _company_slug(symbol: str) -> str:
    """company-<slug>.html: lower case, with anything but letters, digits and hyphens made a hyphen."""
    return re.sub(r"[^a-z0-9-]", "-", symbol.lower())


def _company_url_for(known: set):
    """company_url() for templates: a company's own page, or the directory for anything else."""
    def company_url(symbol: Any) -> str:
        sym = str(symbol or "").upper().strip()
        if sym in known:
            return f"company-{_company_slug(sym)}.html"
        return "company.html?ticker=" + quote(sym, safe="")
    return company_url


def _valid_watchlist(companies: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Companies with a usable ticker and name, each once. A bad entry is skipped with a warning
    rather than breaking the whole site."""
    seen_symbols, seen_slugs, kept = set(), set(), []
    for co in companies or []:
        sym = str((co or {}).get("symbol") or "").upper().strip()
        if not TICKER_PATTERN.match(sym) or not (co or {}).get("name"):
            logger.warning("Skipping watchlist entry without a valid symbol and name: %r", co)
            continue
        if sym in seen_symbols or _company_slug(sym) in seen_slugs:
            logger.warning("Skipping duplicate watchlist entry for %s", sym)
            continue
        seen_symbols.add(sym)
        seen_slugs.add(_company_slug(sym))
        kept.append(dict(co, symbol=sym, sector=str(co.get("sector") or "")))
    return kept


def _stories_by_company(items: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Each company's own stories and the ones that mention it, in feed order, built in one pass."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for it in items:
        own = it.get("ticker")
        if own:
            out.setdefault(own, []).append(it)
        for rel in it.get("related_tickers_list") or []:
            if rel and rel != own:
                out.setdefault(rel, []).append(it)
    return out


def _headers_file(policies: Dict[str, str], pattern_policies: Optional[Dict[str, str]] = None) -> str:
    """Cloudflare Pages _headers: shared headers for everything, plus each page's own CSP.

    pattern_policies covers many pages with one rule (/company-*), which keeps the file far below
    Cloudflare's 100-rule limit however many companies there are."""
    lines = [
        "# Generated by pipeline/render.py. The hashes change on every render, so do not edit by hand.",
        "/*",
        "  X-Content-Type-Options: nosniff",
        "  X-Frame-Options: DENY",
        "  Referrer-Policy: strict-origin-when-cross-origin",
        "  Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        "",
    ]
    for fname, policy in policies.items():
        stem = fname[: -len(".html")]
        # Pages serves /news.html at /news, and index.html at /.
        paths = ["/", "/index", "/index.html"] if stem == "index" else [f"/{stem}", f"/{fname}"]
        for path in paths:
            lines += [path, f"  Content-Security-Policy: {policy}", ""]
    for pattern, policy in (pattern_policies or {}).items():
        lines += [pattern, f"  Content-Security-Policy: {policy}", ""]
    # The service worker is checked for a new version on every visit, so a fix reaches everyone.
    # The shared files are named after what's in them, so they never change and can be kept for a year.
    lines += [f"/{ASSETS_DIR}/*", "  Cache-Control: public, max-age=31536000, immutable", ""]
    lines += ["/sw.js", "  Cache-Control: no-cache", "",
              "/manifest.webmanifest", "  Content-Type: application/manifest+json; charset=utf-8", ""]
    return "\n".join(lines)


WEB_APP_MANIFEST = {
    "name": "StockPulse",
    "short_name": "StockPulse",
    "description": "Your stocks, what moved them and what's coming up.",
    "id": "/portfolio.html",
    "start_url": "/portfolio.html",
    "scope": "/",
    "display": "standalone",
    "background_color": "#1d1d1f",
    "theme_color": "#1d1d1f",
    "icons": [
        {"src": "/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        {"src": "/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
    ],
}


def _write_app_files(site_dir: str) -> None:
    """What makes the site installable on a phone: the manifest, its icons and the service worker
    that shows alerts (pipeline/portfolio_alerts.js turns them on)."""
    os.makedirs(os.path.join(site_dir, "icons"), exist_ok=True)
    for name in sorted(os.listdir(ICONS_DIR)):
        if name.endswith(".png"):
            shutil.copyfile(os.path.join(ICONS_DIR, name), os.path.join(site_dir, "icons", name))
    shutil.copyfile(SERVICE_WORKER_FILE, os.path.join(site_dir, "sw.js"))
    with open(os.path.join(site_dir, "manifest.webmanifest"), "w", encoding="utf-8") as f:
        json.dump(WEB_APP_MANIFEST, f, indent=2)


def render_dashboard(
    output_path: Optional[str] = None,
    db_path: Optional[str] = None,
    performance_data: Optional[Dict[str, Any]] = None,
    watchlist_path: Optional[str] = None,
    recent_results: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Render all 5 static HTML pages (Overview, Feed, Calendar, Macro, Company Detail) to disk."""
    if output_path is None:
        site_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "site")
        os.makedirs(site_dir, exist_ok=True)
        primary_output = os.path.join(site_dir, "index.html")
    else:
        primary_output = output_path
        site_dir = os.path.dirname(output_path)
        os.makedirs(site_dir, exist_ok=True)
    os.makedirs(os.path.join(site_dir, "vendor"), exist_ok=True)
    shutil.copyfile(CHART_JS_FILE, os.path.join(site_dir, CHART_JS_URL))
    _write_app_files(site_dir)

    # 1. Fetch data from SQLite
    raw_items = get_all_news_items(limit=None, db_path=db_path)
    priority_items = get_top_priority_items(limit=6, db_path=db_path)
    stats = get_news_stats(db_path=db_path)
    chart_data = get_chart_data(db_path=db_path)
    economic_indicators = get_economic_indicators(db_path=db_path)

    try:
        from pipeline.economic import get_upcoming_economic_events
        upcoming_economic_events = get_upcoming_economic_events(db_path=db_path)
    except Exception as e:
        logger.warning("Could not get upcoming economic events: %s", e)
        upcoming_economic_events = []

    calendar_events = get_forthcoming_calendar(limit=30, db_path=db_path)
    recent_runs = get_recent_pipeline_runs(limit=5, db_path=db_path)
    latest_run = recent_runs[0] if recent_runs else None
    generated = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    now_str = generated.strftime("%b %d, %Y %H:%M")

    # 3. Load watchlist and build sector directory
    watchlist_path = watchlist_path or os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "watchlist.yaml")
    raw_watchlist_companies: List[Dict[str, Any]] = []
    if os.path.exists(watchlist_path):
        with open(watchlist_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
            raw_watchlist_companies = _valid_watchlist(cfg.get("tickers", []))

    # A story takes its company's sector; only a company we don't list falls back to a guess.
    sector_by_symbol = {co["symbol"]: get_company_macro_sector(co["symbol"], co.get("sector", "")) for co in raw_watchlist_companies}

    def story_sector(item: Dict[str, Any]) -> str:
        return sector_by_symbol.get(item.get("ticker", "")) or get_company_macro_sector(item.get("ticker", ""), item.get("category", ""))

    # 2. Enrich items with human-readable headlines & macro sectors
    items = []
    for it in raw_items:
        it_copy = dict(it)
        it_copy["clean_headline"] = format_human_headline(it_copy)
        it_copy["story_text"], it_copy["ai_summary"] = _story_text(it_copy), _ai_summary(it_copy)
        it_copy["macro_sector"] = story_sector(it_copy)
        items.append(it_copy)

    enriched_priority = []
    for it in priority_items:
        it_copy = dict(it)
        it_copy["clean_headline"] = format_human_headline(it_copy)
        it_copy["story_text"], it_copy["ai_summary"] = _story_text(it_copy), _ai_summary(it_copy)
        it_copy["macro_sector"] = story_sector(it_copy)
        enriched_priority.append(it_copy)

    # 4. Comparative stock performance data
    if performance_data is None:
        try:
            from collectors.stock_prices import collect_comparative_performance
            performance_data = collect_comparative_performance(watchlist_path=watchlist_path)
        except Exception as e:
            logger.warning("Could not collect comparative performance data: %s", e)
            performance_data = {}

    perf_companies = (performance_data or {}).get("companies", {})
    ticker_counts = stats.get("by_ticker", {})

    enriched_watchlist: List[Dict[str, Any]] = []
    sector_directory_map: Dict[str, List[Dict[str, Any]]] = {sec: [] for sec in SECTOR_METADATA}

    for co in raw_watchlist_companies:
        co_copy = dict(co)
        sym = co_copy.get("symbol", "")
        macro_sec = get_company_macro_sector(sym, co_copy.get("sector", ""))
        co_copy["macro_sector"] = macro_sec
        co_copy["sector_icon"] = SECTOR_METADATA.get(macro_sec, {}).get("icon", "")
        co_copy["story_count"] = ticker_counts.get(sym, 0)

        # Performance snippet
        co_perf = perf_companies.get(sym, {})
        co_copy["perf_total_pct"] = co_perf.get("target", {}).get("total_pct_change", 0.0)
        # Unlike the 0.0 above, None means no price data, so nothing gets drawn as if it were flat.
        move = co_perf.get("target", {}).get("total_pct_change")
        spark = _sparkline_points(co_perf.get("target", {}).get("series"))
        has_move = isinstance(move, (int, float)) and bool(spark)
        co_copy["move_pct"] = move if has_move else None
        co_copy["spark"] = spark if has_move else ""
        co_copy["alpha_vs_spy"] = co_perf.get("alpha_vs_spy", 0.0)
        co_copy["alpha_vs_peers"] = co_perf.get("alpha_vs_peers", 0.0)
        co_copy["assessment"] = co_perf.get("assessment", "In-Line")
        co_copy["assessment_type"] = co_perf.get("assessment_type", "neutral")

        enriched_watchlist.append(co_copy)
        if macro_sec not in sector_directory_map:
            sector_directory_map[macro_sec] = []
        sector_directory_map[macro_sec].append(co_copy)

    sector_directory = []
    for sec_name, meta in SECTOR_METADATA.items():
        cos = sector_directory_map.get(sec_name, [])
        if cos:
            measured = [c["alpha_vs_spy"] for c in cos if c["symbol"] in perf_companies]
            sector_directory.append({
                "name": sec_name,
                "icon": meta["icon"],
                "description": meta["description"],
                "count": len(cos),
                "companies": cos,
                "stories": sum(c.get("story_count") or 0 for c in cos),
                "ahead": sum(1 for a in measured if a > 0),
                "behind": sum(1 for a in measured if a < 0),
                "measured": len(measured),
            })

    feed_items = _feed_window(items)
    for it in feed_items:
        _mark_story(it)
    moves_deck = build_deck(performance_data, items, enriched_watchlist,
                            get_forthcoming_calendar(limit=1000, db_path=db_path))
    common_context = {
        "short_date": _short_date,
        "source_line": _source_line,
        "pct": _pct,
        "moves": moves_deck,
        "plain_breakdown": _plain_breakdown,
        "relative_day": _relative_day_text,
        "safe_url": _safe_url,
        "economic_schedule": _economic_schedule(upcoming_economic_events),
        "event_kind": _event_kind,
        "calendar_view": _calendar_view(calendar_events),
        "agenda": _calendar_agenda(calendar_events, {c["symbol"]: c["name"] for c in enriched_watchlist}),
        "orbit_companies": _orbit_companies(items, enriched_watchlist),
        "trending": _trending(items, enriched_watchlist),
        "standouts": _standouts(sector_directory, perf_companies),
        "home_data_json": _script_json(_home_data(items, enriched_watchlist)),
        "feed_items": feed_items,
        "feed_first": feed_items[:FEED_FIRST],
        "feed_json": _script_json([_feed_record(it) for it in feed_items]),
        "feed_days": FEED_DAYS,
        "feed_counts": Counter(t for it in feed_items for t in {it.get("ticker"), *(it.get("related_tickers_list") or [])} if t),
        "feed_categories": Counter(it.get("category") or "Other" for it in feed_items).most_common(),
        "next_earnings": _next_earnings(calendar_events),
        "heat_class": _heat_class,
        "HEAT_FOLD_OVER": HEAT_FOLD_OVER,
        "HEAT_FOLD_KEEP": HEAT_FOLD_KEEP,
        "figures": _figures_html,
        "watchlist_moves": sorted(
            (c for c in enriched_watchlist if c["move_pct"] is not None),
            key=lambda c: c["move_pct"],
            reverse=True,
        ),
        "items": items,
        "priority_items": enriched_priority,
        "stats": stats,
        "chart_data_json": _script_json(chart_data),
        "economic_indicators": economic_indicators,
        "upcoming_economic_events": upcoming_economic_events,
        "calendar_events": calendar_events,
        "recent_runs": recent_runs,
        "latest_run": latest_run,
        "generated_at": now_str,
        "generated_iso": generated.strftime("%Y-%m-%dT%H:%MZ"),
        "watchlist_companies": enriched_watchlist,
        "sector_directory": sector_directory,
        "company_sectors": {c["symbol"]: c["macro_sector"] for c in enriched_watchlist},
        "company_names": {c["symbol"]: c["name"] for c in enriched_watchlist},
        "watchlist_symbols": {c["symbol"] for c in enriched_watchlist},
        "company_url": _company_url_for({c["symbol"] for c in enriched_watchlist}),
        "latest_results": _latest_results,
        "insider_rollup": _insider_rollup,
        "week_ago": (date.today() - timedelta(days=7)).isoformat(),
        "story_type_labels": STORY_TYPES,
        "story_type_counts": {k: sum(1 for it in items if _story_type(it) == k) for k in STORY_TYPES},
        "sector_directory_json": _script_json([
            {
                "name": s["name"],
                "icon": s["icon"],
                "count": s["count"],
                "companies": [
                    {
                        "symbol": c["symbol"],
                        "name": c["name"],
                        "sector": c["sector"],
                        "macro_sector": c["macro_sector"],
                        "story_count": c["story_count"],
                        "alpha_vs_spy": c["alpha_vs_spy"],
                        "perf_total_pct": c["perf_total_pct"],
                    } for c in s["companies"]
                ]
            } for s in sector_directory
        ]),
        "portfolio_json": _script_json(portfolio_data(enriched_watchlist, list(SECTOR_METADATA))),
        "performance_data": performance_data,
        "performance_data_json": _script_json(_compact_performance(performance_data or {})),
    }

    # 4. Render and save all 9 pages
    pages = [
        ("index.html", INDEX_TEMPLATE, "home"),
        ("news.html", NEWS_TEMPLATE, "news"),
        ("moves.html", MOVES_TEMPLATE, "moves"),
        ("calendar.html", CALENDAR_TEMPLATE, "calendar"),
        ("economic.html", ECONOMIC_TEMPLATE, "economic"),
        ("company.html", COMPANY_TEMPLATE, "company"),
        ("analytics.html", ANALYTICS_TEMPLATE, "analytics"),
        ("settings.html", SETTINGS_TEMPLATE, "settings"),
        ("portfolio.html", PORTFOLIO_TEMPLATE, "portfolio"),
        ("about.html", ABOUT_TEMPLATE, "about"),
        ("compare.html", COMPARE_TEMPLATE, "company"),
    ]

    # The styles and script every page shares, rendered once and written as two cached files.
    shared_js = Template(SHARED_MOBILE_JS, autoescape=True).render(**common_context)
    css_url, js_url = _write_shared_files(site_dir, SHARED_CSS, shared_js)

    # The portfolio page's own code is the biggest single script, and the page people open every day
    # once it's on their home screen, so it gets a cached file of its own too.
    pf_code = portfolio_scripts()
    pf_url = _asset_url("portfolio", "js", pf_code)
    with open(os.path.join(site_dir, pf_url.lstrip("/")), "w", encoding="utf-8") as f:
        f.write(pf_code)

    def finish(html: str) -> str:
        return _move_script_to_file(_use_shared_files(html, SHARED_CSS, css_url, shared_js, js_url), pf_code, pf_url)

    policies: Dict[str, str] = {}
    for fname, tmpl_str, active_page in pages:
        tmpl = Template(tmpl_str, autoescape=True)
        ctx = dict(common_context)
        ctx["active_page"] = active_page
        rendered = finish(tmpl.render(**ctx))
        policies[fname] = _content_security_policy(rendered)

        out_file = os.path.join(site_dir, fname)
        with open(out_file, "w", encoding="utf-8") as f:
            f.write(rendered)
        logger.info("Rendered page: %s", out_file)

    # One page per company. They share one script and one stylesheet, so one policy covers them all.
    for stale in glob.glob(os.path.join(site_dir, "company-*.html")):
        os.remove(stale)
    stories = _stories_by_company(items)
    page_tmpl = Template(COMPANY_PAGE_TEMPLATE, autoescape=True)
    company_policies = set()
    for co in enriched_watchlist:
        sym = co["symbol"]
        ctx = dict(common_context, active_page="company", co=co, co_news=stories.get(sym, []),
                   co_events=[ev for ev in calendar_events if ev.get("ticker") == sym])
        co_perf = perf_companies.get(sym)
        ctx["company_perf_json"] = _script_json({"companies": {sym: co_perf}} if co_perf else {})
        ctx["has_perf"] = bool(co_perf and (co_perf.get("target") or {}).get("series"))
        rendered = finish(page_tmpl.render(**ctx))
        company_policies.add(_content_security_policy(rendered))
        with open(os.path.join(site_dir, f"company-{_company_slug(sym)}.html"), "w", encoding="utf-8") as f:
            f.write(rendered)
    if len(company_policies) > 1:
        raise RuntimeError("Company pages ran different scripts, so one policy can't cover them")
    pattern_policies = {"/company-*": company_policies.pop()} if company_policies else {}
    logger.info("Rendered %d company pages", len(enriched_watchlist))

    with open(os.path.join(site_dir, "_headers"), "w", encoding="utf-8") as f:
        f.write(_headers_file(policies, pattern_policies))

    # The portfolio Briefing's stories, dates and big days: one file, the same for everyone.
    os.makedirs(os.path.join(site_dir, "data"), exist_ok=True)
    with open(os.path.join(site_dir, "data", "brief.json"), "w", encoding="utf-8") as f:
        json.dump(brief_data(feed_items, get_forthcoming_calendar(limit=1000, db_path=db_path), moves_deck,
                             generated.strftime("%Y-%m-%d"), today=generated.date(),
                             results=attach_reactions(recent_results or [], performance_data),
                             names={c["symbol"]: c["name"] for c in enriched_watchlist}),
                  f, separators=(",", ":"))

    # Each company's price, results, dates and top stories, for Send to, Compare and the Home digest.
    write_quick_data(site_dir, quick_data(enriched_watchlist, stories,
                                          get_forthcoming_calendar(limit=1000, db_path=db_path), perf_companies,
                                          _latest_results, _event_kind, _safe_url))

    # Long price history for the portfolio page, as static files read from the database.
    logger.info("Wrote price history for %d tickers", write_price_files(site_dir, db_path))

    return primary_output
