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
    python run_check_humblebundle_vs_manning.py <bundle-url>   (repo root, no install)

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
    # drop short trailing parentheticals: store/imprint labels like "(Morgan)"
    # or "(2nd Edition)" decorate Manning titles but not Humble card alts
    t = _strip_trailing_parentheticals(t)
    t = re.sub(r"[^a-z0-9+# ]+", " ", t)        # drop punctuation, keep C++/C#
    t = re.sub(r"\b(\d+)(st|nd|rd|th) edition\b", r"\1 edition", t)
    t = re.sub(r"\b(" + "|".join(SPOKEN_ORDINALS) + r") edition\b",
               lambda m: str(SPOKEN_ORDINALS[m.group(1)]) + " edition", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


SPOKEN_ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
    "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
    "eleventh": 11, "twelfth": 12,
}


def _strip_trailing_parentheticals(t: str) -> str:
    """Remove trailing (...) groups of at most 2 words, e.g. imprint labels
    like "Coding with AI (Morgan)". Longer parentheticals are real subtitle
    material ("Real-World Functional Programming (with examples in F# and C#)")
    and are kept."""
    while True:
        m = re.search(r"^(.*)\(([^()]+)\)\s*$", t)
        if not m or len(m.group(2).split()) > 2:
            return t.strip()
        t = m.group(1)


def base_title(title: str) -> str:
    """Part before the first colon, minus edition markers -- stores often
    truncate subtitles and label editions differently ("Second Edition" vs
    "2nd Edition" vs plain)."""
    t = normalize(title.split(":")[0])
    return re.sub(r"\s+\d+ edition$", "", t).strip()


def titles_match(a: str, b: str, threshold: float | None = None) -> bool:
    return _titles_match(normalize(a), normalize(b), base_title(a), base_title(b),
                         threshold)


def _titles_match(na: str, nb: str, ba: str, bb: str,
                  threshold: float | None) -> bool:
    if na == nb or ba == bb:
        return True
    # substring check: one base title contained in the other title's full
    # normalized form, with coverage measured against the container that was
    # actually matched
    if len(ba) >= 8 and len(bb) >= 8:
        for contained, container in ((ba, nb), (bb, na)):
            if contained in container and len(contained) >= 0.8 * len(container):
                return True
    t = MATCH_THRESHOLD if threshold is None else threshold
    if t >= 1.0:
        return False  # exact equality was already checked above
    ratio = difflib.SequenceMatcher(None, na, nb).ratio()
    base_ratio = difflib.SequenceMatcher(None, ba, bb).ratio()
    return ratio >= t or base_ratio >= t


def diff_bundle(humble_titles: list[str], manning_titles: list[str],
                threshold: float) -> tuple[list[str], list[str]]:
    libs = [(normalize(lib), base_title(lib)) for lib in manning_titles]
    exact = {n for n, _ in libs} | {b for _, b in libs}
    owned, added = [], []
    for title in humble_titles:
        na, ba = normalize(title), base_title(title)
        if (na in exact or ba in exact
                or any(_titles_match(na, nb, ba, bb, threshold) for nb, bb in libs)):
            owned.append(title)
        else:
            added.append(title)
    return owned, added


def read_library_file(path: Path) -> list[str]:
    """Non-empty stripped lines of the manual library fallback file."""
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def group_added(added: list[str], tier_map: dict[str, str],
                tiers: list[tuple[int, str]]) -> tuple[dict[str, list[str]], list[str]]:
    """Split unowned titles into per-tier lists (tier order preserved) plus
    titles with no known tier."""
    grouped: dict[str, list[str]] = {}
    ungrouped: list[str] = []
    for t in added:
        tier = tier_map.get(t)
        if tier:
            grouped.setdefault(tier, []).append(t)
        else:
            ungrouped.append(t)
    ordered = {label: grouped[label] for label in (l for _, l in tiers)
               if label in grouped}
    ordered.update({k: v for k, v in grouped.items() if k not in ordered})
    return ordered, ungrouped


def scrape_humble_bundle(page, bundle_url: str):
    """Pull the bundle's titles, its price tiers, and map each title to the
    cheapest tier that includes it.

    Returns (titles, tiers, tier_map); tiers is a list of
    (item count, label) and tier_map maps title -> tier label (the label
    includes the price, e.g. "13 items for 18,60 €").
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
            candidates.append((int(m.group(1)), label, btn))

    seen_counts: set[int] = set()
    tiers = []
    for count, label, btn in sorted(candidates, key=lambda c: c[0]):
        if count not in seen_counts:
            seen_counts.add(count)
            tiers.append((count, label, btn))

    if not tiers:
        return base_titles, [], {}

    print("    tiers: " + " | ".join(label for _, label, _ in tiers))

    titles = base_titles
    tier_map: dict[str, str] = {}
    max_count = tiers[-1][0]
    for count, label, btn in tiers:
        try:
            # re-query so a re-render does not leave a stale ElementHandle;
            # compare with the same normalized label used to build tiers
            fresh = btn
            for cand in page.query_selector_all("button[aria-label]"):
                cand_label = (cand.get_attribute("aria-label") or "") \
                    .replace("\xa0", " ").strip()
                if cand_label == label:
                    fresh = cand
                    break
            fresh.click(timeout=5000)
        except Exception:
            try:
                btn.evaluate("el => el.click()")
            except Exception:
                print(f"    WARNING: tier '{label}' not clickable -- its titles "
                      "may be missing from the report")
                continue
        page.wait_for_timeout(1500)
        shown = page.eval_on_selector_all(
            "[data-testid='bundle-item-card'] img[alt]",
            "els => els.map(el => (el.getAttribute('alt') || '').trim())"
            ".filter(Boolean)",
        )
        if len(shown) != count:
            print(f"    WARNING: tier '{label}' shows {len(shown)} items but "
                  f"its button says {count} -- the click may not have "
                  "filtered the list; skipping tier attribution for it")
            continue
        if count == max_count and len(shown) >= len(titles):
            titles = shown
        for t in shown:
            tier_map.setdefault(t, label)

    return titles, [(c, l) for c, l, _ in tiers], tier_map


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
        if not sys.stdin.isatty():
            print("    no interactive stdin available -- cannot wait for login")
            return []
        try:
            if sys.stdin.readline() == "":  # EOF: no way to wait for the user
                print("    no interactive stdin available -- cannot wait for login")
                return []
        except EOFError:
            print("    no interactive stdin available -- cannot wait for login")
            return []
        page.wait_for_timeout(2000)
        page.goto(MANNING_LOGIN_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)
        if ("login" in page.url.lower() or "signin" in page.url.lower()
                or page.query_selector("input[type='password']")):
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

        humble_titles: list[str] = []
        tiers: list[tuple[int, str]] = []
        tier_map: dict[str, str] = {}
        manning_titles: list[str] = []
        try:
            try:
                humble_titles, tiers, tier_map = scrape_humble_bundle(page, bundle_url)
            except Exception as exc:
                print(f"WARNING: Humble bundle scrape failed ({exc})")
            try:
                manning_titles = scrape_manning_library(page)
            except Exception as exc:
                print(f"WARNING: Manning library scrape failed ({exc})")
        finally:
            ctx.close()

    # Fallback: manual library list
    if not manning_titles:
        print()
        print("Could not scrape Manning library automatically.")
        if FALLBACK_FILE.exists():
            manning_titles = read_library_file(FALLBACK_FILE)
            if not manning_titles:
                print(f"{FALLBACK_FILE} exists but contains no titles -- "
                      "add your library titles (one per line) and re-run.")
                sys.exit(1)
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
    owned_fuzzy_set = set(owned_fuzzy)
    possible_titles = {t for t in added_strict if t in owned_fuzzy_set}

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
    grouped, ungrouped = group_added(added_strict, tier_map, tiers)

    for label, group in grouped.items():
        print(f"  {label}:")
        for t in group:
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
