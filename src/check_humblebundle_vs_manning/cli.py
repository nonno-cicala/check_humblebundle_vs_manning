"""
check_humblebundle_vs_manning

Compares the title list of a Humble Bundle book bundle against the books in
your logged-in Manning account, and prints which ones you already own vs.
which new books the bundle would add.

Setup (once):
    uv sync                      # installs playwright (or: pip install playwright)
    uv run playwright install chromium

Usage:
    uv run check-humblebundle-vs-manning <bundle-url>
    python check_humblebundle_vs_manning.py <bundle-url>   (repo root, no install)

Example:
    uv run check-humblebundle-vs-manning https://www.humblebundle.com/books/\
ultimate-ai-agents-and-applications-manning-books-bookbundle

Flow:
    1. A Chromium window opens. The script scrapes the Humble bundle titles.
    2. It navigates to your Manning account. Log in manually in that window
       (first run only -- the session is saved in ./browser-profile).
    3. It scrapes your Manning library. If scraping fails, you can paste your
       library titles into my_library.txt (one per line) and re-run.
    4. It prints: OWNED / WOULD ADD. Unowned titles show the bundle tier
       and price that includes them (when the bundle has tiers), and are
       tagged [POSSIBLE] when they only match the fuzzy threshold.

browser-profile/ and my_library.txt are created in the current working
directory. Config: edit the constants below if URLs change.
"""

import difflib
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

# ------------------------- config -----------------------------------------

# Manning account area. /dashboard redirects to the SSO login page
# (login.manning.com) when logged out and shows your account when logged in.
# (The old /myaccount URL now 404s.)
MANNING_LOGIN_URL = "https://www.manning.com/dashboard"

PROFILE_DIR = Path.cwd() / "browser-profile"
FALLBACK_FILE = Path.cwd() / "my_library.txt"

# How close two titles must be to count as the same book (0-1). The check
# runs twice -- fuzzy (MATCH_THRESHOLD) and strict (STRICT_THRESHOLD).
# Titles owned under the fuzzy threshold but not the strict one are tagged
# [POSSIBLE] in the output (likely false negatives).
MATCH_THRESHOLD = 0.82
STRICT_THRESHOLD = 1.0

# Tier buttons on Humble bundle pages are labelled like "13 items for 18,60 €"
TIER_LABEL_RE = re.compile(r"^(\d+)\s*items?\s+for\s+(.+)$", re.IGNORECASE)

# ------------------------- helpers ----------------------------------------

def normalize(title: str) -> str:
    """Lowercase, strip punctuation/editions/extra words that vary by store."""
    t = title.lower().strip()
    t = re.sub(r"[^a-z0-9 ]+", " ", t)          # drop punctuation
    t = re.sub(r"\b(\d+)(st|nd|rd|th) edition\b", r"\1 edition", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def base_title(title: str) -> str:
    """Part before the first colon -- stores often truncate subtitles."""
    return normalize(title.split(":")[0])


def titles_match(a: str, b: str, threshold: float | None = None) -> bool:
    na, nb = normalize(a), normalize(b)
    ba, bb = base_title(a), base_title(b)
    if na == nb or ba == bb:
        return True
    # substring check (one title contains the other)
    if len(ba) >= 8 and len(bb) >= 8 and (ba in nb or bb in na):
        return True
    ratio = difflib.SequenceMatcher(None, na, nb).ratio()
    base_ratio = difflib.SequenceMatcher(None, ba, bb).ratio()
    t = MATCH_THRESHOLD if threshold is None else threshold
    return ratio >= t or base_ratio >= 0.9


def diff_bundle(humble_titles: list[str], manning_titles: list[str],
                threshold: float) -> tuple[list[str], list[str]]:
    owned, added = [], []
    for title in humble_titles:
        if any(titles_match(title, lib, threshold) for lib in manning_titles):
            owned.append(title)
        else:
            added.append(title)
    return owned, added


def scrape_humble_bundle(page, bundle_url: str):
    """Pull the bundle's titles, its price tiers, and map each title to the
    cheapest tier that includes it.

    Returns (titles, tiers, tier_map); tiers is a list of
    (item count, label, price) and tier_map maps title -> (label, price).
    Bundles without tiers yield empty tiers/tier_map.
    """
    print(f"[1/3] Loading Humble bundle page: {bundle_url}")
    page.goto(bundle_url, wait_until="domcontentloaded")
    page.wait_for_timeout(5000)  # let JS-rendered bundle widgets appear

    titles: list[str] = []

    # Current Humble markup: each bundle item is a card whose cover image
    # carries the exact title in its alt attribute.
    titles = page.eval_on_selector_all(
        "[data-testid='bundle-item-card'] img[alt]",
        "els => els.map(el => (el.getAttribute('alt') || '').trim())"
        ".filter(Boolean)",
    )
    if titles:
        print(f"    found {len(titles)} items (bundle-item-card)")

    if not titles:
        # Legacy markup, plus fallbacks
        selectors = [
            "li.product_description_item",
            "ul.bundle_items li",
            "[class*='product_title']",
        ]
        for sel in selectors:
            items = page.query_selector_all(sel)
            for el in items:
                # prefer a dedicated title node inside the item
                node = el.query_selector(
                    ".product_description_item_title, .product_title, h4, h3, strong"
                ) or el
                text = (node.inner_text() or "").strip()
                if text and len(text) > 5:
                    titles.append(text)
            if titles:
                print(f"    matched selector: {sel}")
                break

    # de-dup, keep order
    seen, unique = set(), []
    for t in titles:
        key = normalize(t)
        if key not in seen:
            seen.add(key)
            unique.append(t)

    return scrape_tiers(page, unique)


def scrape_tiers(page, base_titles: list[str]):
    """Detect the bundle's price tiers, click through them, and map each
    title to the cheapest tier that includes it.

    Tier buttons are labelled like "13 items for 18,60 €"; selecting one
    filters the item list to that tier's contents. Clicking through all
    tiers (cheapest first) lets each title be assigned to the smallest
    tier containing it. Bundles without such buttons have no tiers, and
    are returned as-is. The largest tier's view is adopted as the
    authoritative full title list (it includes everything in the smaller
    tiers). Returns (titles, tiers, tier_map).
    """
    candidates = []
    for btn in page.query_selector_all("button[aria-label]"):
        label = (btn.get_attribute("aria-label") or "").replace("\xa0", " ").strip()
        m = TIER_LABEL_RE.match(label)
        if m:
            candidates.append((int(m.group(1)), label, m.group(2).strip(), btn))

    seen_counts: set[int] = set()
    tiers = []
    for count, label, price, btn in sorted(candidates, key=lambda c: c[0]):
        if count not in seen_counts:
            seen_counts.add(count)
            tiers.append((count, label, price, btn))

    if not tiers:
        return base_titles, [], {}

    print("    tiers: " + " | ".join(label for _, label, _, _ in tiers))

    titles = base_titles
    tier_map: dict[str, tuple[str, str]] = {}
    max_count = tiers[-1][0]
    for count, label, price, btn in tiers:
        try:
            btn.click(timeout=5000)
        except Exception:
            try:
                btn.evaluate("el => el.click()")
            except Exception:
                print(f"    (tier '{label}' not clickable -- skipped)")
                continue
        page.wait_for_timeout(1500)
        shown = page.eval_on_selector_all(
            "[data-testid='bundle-item-card'] img[alt]",
            "els => els.map(el => (el.getAttribute('alt') || '').trim())"
            ".filter(Boolean)",
        )
        if count == max_count and len(shown) >= len(titles):
            titles = shown
        for t in shown:
            tier_map.setdefault(t, (label, price))

    return titles, [(c, l, p) for c, l, p, _ in tiers], tier_map


def scrape_manning_library(page) -> list[str]:
    """Pull your product titles from the logged-in Manning dashboard."""
    print("[2/3] Loading Manning account (log in if prompted)...")
    page.goto(MANNING_LOGIN_URL, wait_until="domcontentloaded")
    page.wait_for_timeout(2000)  # let the SSO redirect settle

    needs_login = (
        "login" in page.url.lower()
        or "signin" in page.url.lower()
        or page.query_selector("input[type='password']")
    )
    if needs_login:
        print("    >>> Please log in manually in the browser window <<<")
        print("    >>> Then press Enter here to continue. <<<")
        sys.stdin.readline()  # wait for user
        page.wait_for_timeout(2000)
        if page.query_selector("input[type='password']"):
            print("    WARNING: still on the login page -- you may not be "
                  "signed in. Library scraping will likely fail.")
            return []

    page.wait_for_timeout(2000)

    # Your library is the product list on the dashboard: each product is a
    # tr.license-row and the clean title is in the data-sort attribute of
    # the first cell.
    titles: list[str] = page.eval_on_selector_all(
        "tr.license-row td.product-title-column",
        "els => els.map(el => (el.getAttribute('data-sort') || '').trim())"
        ".filter(Boolean)",
    )
    if titles:
        print(f"    found {len(titles)} products on the dashboard")
        return titles

    # Fallback if the markup changed: first line of the title cell.
    return page.eval_on_selector_all(
        "tr.license-row .product-title-column",
        "els => els.map(el => (el.innerText || '').trim()"
        ".split('\\n')[0]).filter(Boolean)",
    )


def main() -> None:
    prog = Path(sys.argv[0]).name
    if len(sys.argv) < 2:
        print(f"Usage: {prog} <bundle-url>")
        print("Example:")
        print(f"  {prog} https://www.humblebundle.com/books/<bundle-slug>")
        sys.exit(1)

    bundle_url = sys.argv[1]
    if not bundle_url.startswith(("http://", "https://")):
        print(f"'{bundle_url}' does not look like a URL "
              "(expected http:// or https://).")
        sys.exit(1)

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=False,
        )
        page = ctx.new_page()

        humble_titles, tiers, tier_map = scrape_humble_bundle(page, bundle_url)
        manning_titles = scrape_manning_library(page)
        ctx.close()

    # Fallback: manual library list
    if not manning_titles:
        print()
        print("Could not scrape Manning library automatically.")
        if FALLBACK_FILE.exists():
            manning_titles = [
                l.strip() for l in FALLBACK_FILE.read_text().splitlines()
                if l.strip()
            ]
            print(f"Using {FALLBACK_FILE} ({len(manning_titles)} titles)")
        else:
            print("1) Visit manning.com, open your library/books page.")
            print(f"2) Save each title (one per line) into {FALLBACK_FILE}")
            print("3) Re-run this script.")
            sys.exit(1)

    if not humble_titles:
        print("Could not scrape Humble titles -- the page layout may have "
              "changed. Inspect the page and update the selectors in "
              "scrape_humble_bundle().")
        sys.exit(1)

    # ------------------------- diff ----------------------------------------
    # Run twice: fuzzy (MATCH_THRESHOLD) and strict (STRICT_THRESHOLD).
    # Titles the fuzzy pass counts as owned but the strict pass misses are
    # tagged [POSSIBLE] -- likely false negatives worth checking manually.
    owned_fuzzy, _ = diff_bundle(humble_titles, manning_titles, MATCH_THRESHOLD)
    owned_strict, added_strict = diff_bundle(
        humble_titles, manning_titles, STRICT_THRESHOLD)
    possible_titles = {t for t in added_strict if t in set(owned_fuzzy)}

    print()
    print("=" * 60)
    print(f"Humble bundle: {len(humble_titles)} titles | "
          f"Your Manning library: {len(manning_titles)} titles")
    print(f"Thresholds: fuzzy {MATCH_THRESHOLD} / strict {STRICT_THRESHOLD}")
    print("=" * 60)

    print(f"\nALREADY OWNED ({len(owned_strict)}):")
    for t in owned_strict:
        print(f"  [x] {t}")

    print(f"\nWOULD ADD ({len(added_strict)}):")
    # Group by tier, cheapest tier first
    grouped: dict[str, list[str]] = {}
    ungrouped: list[str] = []
    for t in added_strict:
        tier = tier_map.get(t)
        if tier:
            grouped.setdefault(tier[0], []).append(t)
        else:
            ungrouped.append(t)

    for _, label, _ in tiers:
        if label in grouped:
            print(f"  {label}:")
            for t in grouped[label]:
                tag = " [POSSIBLE]" if t in possible_titles else ""
                print(f"    [ ] {t}{tag}")
    for t in ungrouped:
        tag = " [POSSIBLE]" if t in possible_titles else ""
        print(f"  [ ] {t}{tag}")

    print()
    if possible_titles:
        print(f"Tip: [POSSIBLE] = matched the fuzzy threshold ({MATCH_THRESHOLD}) "
              f"but not {STRICT_THRESHOLD}; you may already own it.")


if __name__ == "__main__":
    main()