"""
check_humblebundle_vs_manning

Compares the title list of a Humble Bundle book or course bundle against
what you own -- on Manning, Packt and/or Zenva, depending on which publishers
the bundle contains -- and prints which ones you already own vs. which new
titles the bundle would add.

Setup (once):
    uv sync                      # installs playwright (or: pip install playwright)
    uv run playwright install chromium

Usage:
    uv run check-humblebundle-vs-manning <bundle-url>
    python run_check_humblebundle_vs_manning.py <bundle-url>   (repo root, no install)

    --dump-titles FILE   also write the bundle and library titles to FILE
                         (JSON), e.g. to build title-matching tests

Example:
    uv run check-humblebundle-vs-manning https://www.humblebundle.com/books/\
ultimate-ai-agents-and-applications-manning-books-bookbundle
    uv run check-humblebundle-vs-manning https://www.humblebundle.com/software/\
level-up-your-linux-skills-software
    uv run check-humblebundle-vs-manning https://www.humblebundle.com/software/\
the-ultimate-linux-programming-bundle-software

Flow:
    1. A Chromium window opens. The script scrapes the Humble bundle titles
       and detects each title's publisher (Manning, Packt or Zenva) from the
       data embedded in the bundle page.
    2. Manning titles are checked against your Manning account; Packt titles
       against your Packt subscription library (subscription.packtpub.com);
       Zenva courses against your Zenva Academy purchased courses. Packt and
       Zenva run in separately launched browsers because Cloudflare rejects
       the ones Playwright starts itself. Log in manually in the window on
       the first run -- sessions are saved in ./browser-profile (Manning),
       ./browser-profile-packt (Packt) and ./browser-profile-zenva (Zenva)
       so later runs need no login.
    3. It prints: OWNED / WOULD ADD. Unowned titles show the bundle tier and
       price that includes them, and are tagged [POSSIBLE] when they only
       match the fuzzy threshold. Titles whose publisher library could not be
       loaded are listed under UNVERIFIED.

The browser-profile*/ directories and the fallback files my_library.txt
(Manning), my_packt_library.txt (Packt) and my_zenva_library.txt (Zenva) live
in the current working directory.
Config: edit the constants below.
"""

import argparse
import contextlib
import difflib
import json
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import NamedTuple

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

# ------------------------- config -----------------------------------------

# Manning account area. /dashboard redirects to the SSO login page
# (login.manning.com) when logged out and shows your account when logged in.
MANNING_LOGIN_URL = "https://www.manning.com/dashboard"

# Packt subscription: the page listing the titles/content you own.
PACKT_OWNED_URL = "https://subscription.packtpub.com/owned"

# The owned page loads its list from this entitlement API. Fetching it
# directly is more reliable than clicking through the page's pagination,
# which the site itself renders incorrectly (items skipped, duplicates in
# the reported count).
PACKT_OWNED_API = ("https://subscription.packtpub.com/api/entitlements/users/me/owned"
                   "?sort=createdAt%3Adesc&search=&limit={limit}&offset={offset}")

# Zenva Academy: every course and redeemed bundle you own. Logged out, it
# redirects to the sign-up form, so the user is sent to the login form instead.
ZENVA_PURCHASED_URL = "https://academy.zenva.com/purchased-courses/"
ZENVA_LOGIN_URL = "https://academy.zenva.com/wp-login.php"

PROFILE_DIR = Path.cwd() / "browser-profile"
# Packt and Zenva use their own profiles: their checks run in separately
# launched browsers (see _cdp_page), which cannot share the Manning profile.
PACKT_PROFILE_DIR = Path.cwd() / "browser-profile-packt"
ZENVA_PROFILE_DIR = Path.cwd() / "browser-profile-zenva"
FALLBACK_FILE = Path.cwd() / "my_library.txt"             # Manning titles
PACKT_FALLBACK_FILE = Path.cwd() / "my_packt_library.txt"  # Packt titles
ZENVA_FALLBACK_FILE = Path.cwd() / "my_zenva_library.txt"  # Zenva courses

# How similar two titles must be (0-1) to be reported as a possible match,
# tagged [POSSIBLE] in the output. Only exact matches (see _same_work) count
# as owned; this threshold never makes a title owned.
MATCH_THRESHOLD = 0.82

# Tier buttons on Humble bundle pages are labelled like "13 items for 18,60 €"
TIER_LABEL_RE = re.compile(r"^(\d+)\s*items?\s+for\s+(.+)$", re.IGNORECASE)

# Publisher routing: each bundle title is checked against the library of its
# publisher. UNKNOWN (detection failed) is checked against every loaded
# library. A publisher's class is the lowercase name searched for in it.
MANNING = "manning"
PACKT = "packt"
ZENVA = "zenva"
OTHER = "other"
UNKNOWN = "unknown"

# Publishers whose library can be checked, in report order, with the name
# shown for each.
LIBRARY_NAMES = {MANNING: "Manning", PACKT: "Packt", ZENVA: "Zenva"}

# Manual fallback file for each library, and the page to copy titles from.
FALLBACKS = {
    MANNING: (FALLBACK_FILE, MANNING_LOGIN_URL),
    PACKT: (PACKT_FALLBACK_FILE, PACKT_OWNED_URL),
    ZENVA: (ZENVA_FALLBACK_FILE, ZENVA_PURCHASED_URL),
}

# Cloudflare interstitial markers; subscription.packtpub.com and
# academy.zenva.com challenge automated browsers, and the check may loop.
CLOUDFLARE_MARKERS = (
    "just a moment", "attention required", "security verification",
    "verifying you are human", "checking your browser",
)
CLOUDFLARE_TITLE_MARKERS = ("verifica", "quasi")

# ------------------------- helpers ----------------------------------------

def normalize(title: str) -> str:
    """Lowercase, strip punctuation/editions/extra words that vary by store."""
    # drop short trailing parentheticals: store/imprint labels like "(Morgan)"
    # or "(2nd Edition)" on Manning titles and "[Video]" on Packt titles are
    # missing from Humble card alts
    return _canonical(_strip_trailing_parentheticals(title.lower().strip()))


def _canonical(t: str) -> str:
    """Drop punctuation (keeping C++/C#), write edition markers as
    "N edition" and collapse whitespace."""
    t = re.sub(r"[^a-z0-9+# ]+", " ", t)
    t = re.sub(r"\b(\d+)(st|nd|rd|th) edition\b", r"\1 edition", t)
    t = re.sub(r"\b(" + "|".join(SPOKEN_ORDINALS) + r") edition\b",
               lambda m: str(SPOKEN_ORDINALS[m.group(1)]) + " edition", t)
    return re.sub(r"\s+", " ", t).strip()


SPOKEN_ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
    "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
    "eleventh": 11, "twelfth": 12,
}

# An edition marker as _canonical() writes it ("2 edition", "2024 edition").
_EDITION = re.compile(r"\b(\d+) edition\b")


def _strip_trailing_parentheticals(t: str) -> str:
    """Remove trailing (...) or [...] groups of at most 2 words, e.g. imprint
    labels like "Coding with AI (Morgan)" or Packt's format label
    "Ubuntu Server Mastery - Real-World Linux Admin Skills [Video]". Longer
    parentheticals are real subtitle material ("Real-World Functional
    Programming (with examples in F# and C#)") and are kept."""
    while True:
        m = re.search(r"^(.*)(?:\(([^()]+)\)|\[([^\[\]]+)\])\s*$", t)
        if not m or len((m.group(2) or m.group(3)).split()) > 2:
            return t.strip()
        t = m.group(1)


def _edition(title: str) -> int | None:
    """Edition number the title states, including in a trailing
    "(2nd Edition)" that normalize() drops; None when it states none."""
    m = _EDITION.search(_canonical(title.lower()))
    return int(m.group(1)) if m else None


def _without_edition(t: str) -> str:
    return re.sub(r"\s+", " ", _EDITION.sub(" ", t)).strip()


def base_title(title: str) -> str:
    """Part before the first colon, minus edition markers -- stores often
    truncate subtitles and label editions differently ("Second Edition" vs
    "2nd Edition" vs plain). The edition number is compared separately."""
    return _without_edition(normalize(title.split(":")[0]))


def _subtitle(title: str) -> str:
    """Part after the first colon, minus edition markers; "" if none."""
    _, colon, rest = title.partition(":")
    return _without_edition(normalize(rest)) if colon else ""


# " - ", " \u2013 " or " \u2014 " between a title and its subtitle; hyphenated words
# ("Real-World") have no surrounding spaces and are left alone.
_DASH_SUBTITLE = re.compile(r"\s+[-\u2013\u2014]\s+")


def loose_base_title(title: str) -> str:
    """base_title that also drops a dash-joined subtitle, as in Packt's
    "Ubuntu Server Mastery - Real-World Linux Admin Skills". A dash is too
    ambiguous to trust for a strict match ("Python - The Complete Guide" vs
    "Python - Data Analysis Basics", "... - Volume 1" vs "... - Volume 2"),
    so this key only ever yields a fuzzy match."""
    return base_title(_DASH_SUBTITLE.split(title, maxsplit=1)[0])


class _TitleKeys(NamedTuple):
    """Comparison keys for one title, computed once per title."""
    norm: str             # whole title, normalized -- fuzzy similarity
    base: str             # base_title
    subtitle: str         # _subtitle
    loose: str            # loose_base_title -- fuzzy matches only
    edition: int | None   # _edition


def _title_keys(title: str) -> _TitleKeys:
    return _TitleKeys(normalize(title), base_title(title), _subtitle(title),
                      loose_base_title(title), _edition(title))


def _library_key(title: str) -> tuple[str, int | None]:
    """De-duplication key for library titles. normalize() drops a trailing
    "(2nd Edition)", so the edition is kept alongside it -- owning two
    editions must not collapse into one."""
    return normalize(title), _edition(title)


# How a bundle title matches a library title, strongest first.
OWNED = "owned"              # same book and edition
NEW_EDITION = "new edition"  # close match, but the titles state different editions
POSSIBLE = "possible"        # close match; check manually
MATCH_LEVELS = (OWNED, NEW_EDITION, POSSIBLE)


def _same_work(a: _TitleKeys, b: _TitleKeys) -> bool:
    """Strict identity, editions aside: the same main title with the same
    subtitle, or with the subtitle missing on one side (stores often drop
    it). Two different subtitles are never trusted ("Python: The Complete
    Guide" vs "Python: Data Analysis Basics")."""
    if a.base == b.base and (a.subtitle == b.subtitle
                             or not a.subtitle or not b.subtitle):
        return True
    # same words with the colon elsewhere ("Deep Learning: with Python")
    return f"{a.base} {a.subtitle}".strip() == f"{b.base} {b.subtitle}".strip()


def _fuzzy_match(a: _TitleKeys, b: _TitleKeys) -> bool:
    if a.loose == b.loose:
        return True
    # one base title contained in the other title's full normalized form,
    # with coverage measured against the container that was actually matched
    if len(a.base) >= 8 and len(b.base) >= 8:
        for contained, container in ((a.base, b.norm), (b.base, a.norm)):
            if contained in container and len(contained) >= 0.8 * len(container):
                return True
    return (difflib.SequenceMatcher(None, a.norm, b.norm).ratio() >= MATCH_THRESHOLD
            or difflib.SequenceMatcher(None, a.base, b.base).ratio() >= MATCH_THRESHOLD)


def _match_level(a: _TitleKeys, b: _TitleKeys) -> str | None:
    editions_differ = (a.edition is not None and b.edition is not None
                       and a.edition != b.edition)
    same_work = _same_work(a, b)
    if same_work and not editions_differ:
        return OWNED
    if same_work or _fuzzy_match(a, b):
        return NEW_EDITION if editions_differ else POSSIBLE
    return None


def match_level(a: str, b: str) -> str | None:
    """How two titles match: OWNED, NEW_EDITION, POSSIBLE, or None."""
    return _match_level(_title_keys(a), _title_keys(b))


def strongest_level(levels) -> str | None:
    """Strongest of the given match levels, ignoring None."""
    return min((level for level in levels if level), key=MATCH_LEVELS.index,
               default=None)


def library_match_levels(humble_titles: list[str],
                         library_titles: list[str]) -> dict[str, str]:
    """Strongest match level of each bundle title against a library; titles
    that match nothing are left out."""
    libs = [_title_keys(lib) for lib in library_titles]
    levels: dict[str, str] = {}
    for title in humble_titles:
        k = _title_keys(title)
        found = set()
        for lib in libs:
            level = _match_level(k, lib)
            found.add(level)
            if level == OWNED:
                break
        best = strongest_level(found)
        if best:
            levels[title] = best
    return levels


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


# ------------------------- publisher detection ----------------------------

def publisher_class(raw: str) -> str:
    """Classify a publisher name as one of LIBRARY_NAMES, OTHER, or UNKNOWN."""
    low = (raw or "").strip().lower()
    if not low:
        return UNKNOWN
    return next((cls for cls in LIBRARY_NAMES if cls in low), OTHER)


def bundle_publisher_from_text(text: str) -> str:
    """'Manning'/'Packt'/'Zenva'/'' from a single text (bundle title, URL
    slug, ...)."""
    low = text.lower()
    return next((name for cls, name in LIBRARY_NAMES.items() if cls in low), "")


def detect_bundle_publisher(page, blob: str, bundle_url: str) -> str:
    """Bundle-level publisher guess ('' when nothing matches), used for
    titles the embedded per-item data does not cover."""
    texts = []
    m = re.search(r'"title":"([^"]{5,150})","bundleType"', blob)
    if m:
        texts.append(m.group(1))
    try:
        texts.append(page.title())
    except Exception:
        pass
    texts.append(bundle_url.rsplit("/", 1)[-1])
    for text in texts:
        hit = bundle_publisher_from_text(text)
        if hit:
            return hit
    return ""


def flight_blob(page) -> str:
    """Reconstruct the Next.js flight-data blob embedded in the page's
    scripts; the bundle's per-item publisher data lives there."""
    chunks = page.eval_on_selector_all(
        "script", "els => els.map(e => e.textContent || '')")
    blob = ""
    for text in chunks:
        for m in re.finditer(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', text):
            try:
                blob += json.loads(m.group(1))
            except json.JSONDecodeError:
                blob += m.group(1)
    return blob


def _json_arrays(blob: str, key: str):
    """Yield the JSON arrays that follow `key` in the flight blob."""
    for m in re.finditer(re.escape(key) + r"\s*:\s*\[", blob):
        start = m.end() - 1
        depth = 0
        i = start
        in_str = False
        esc = False
        while i < len(blob):
            c = blob[i]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
            else:
                if c == '"':
                    in_str = True
                elif c in "[{":
                    depth += 1
                elif c in "]}":
                    depth -= 1
                    if depth <= 0:
                        try:
                            arr = json.loads(blob[start:i + 1])
                        except json.JSONDecodeError:
                            break
                        if isinstance(arr, list):
                            yield arr
                        break
            i += 1


def extract_item_publishers(blob: str) -> dict[str, str]:
    """Map bundle item title -> publisher name, from the embedded bundle
    JSON (the tiers' bundleItems)."""
    out: dict[str, str] = {}
    for arr in _json_arrays(blob, '"bundleItems"'):
        for item in arr:
            if not isinstance(item, dict):
                continue
            title = (item.get("title") or "").strip()
            pubs = item.get("publishers") or []
            names = [p.get("name", "").strip() for p in pubs
                     if isinstance(p, dict) and p.get("name")]
            if title and names:
                out[title] = names[0]
    return out


def build_publisher_map(titles: list[str], item_publishers: dict[str, str],
                        bundle_publisher: str) -> dict[str, str]:
    """Map each bundle title to its publisher name ('' when unknown)."""
    norm_lookup = {normalize(t): p for t, p in item_publishers.items()}
    result: dict[str, str] = {}
    for t in titles:
        raw = (item_publishers.get(t)
               or norm_lookup.get(normalize(t))
               or bundle_publisher
               or "")
        result[t] = raw
    return result


def publisher_needs(humble_titles: list[str],
                    publisher_map: dict[str, str]) -> set[str]:
    """Libraries (LIBRARY_NAMES keys) the bundle needs, from positive
    publisher hits only: an UNKNOWN publisher loads no library."""
    classes = {publisher_class(publisher_map.get(t, "")) for t in humble_titles}
    return classes & LIBRARY_NAMES.keys()


# ------------------------- bundle scraping --------------------------------

def scrape_humble_bundle(page, bundle_url: str):
    """Pull the bundle's titles, its price tiers, each title's publisher,
    and the cheapest tier that includes each title.

    Returns (titles, tiers, tier_map, publisher_map); tiers is a list of
    (item count, label) and tier_map maps title -> tier label (the label
    includes the price, e.g. "13 items for 18,60 €"). Bundles without tiers
    yield empty tiers/tier_map. publisher_map maps each title to its
    publisher name ('' when the publisher could not be detected).
    """
    print(f"Loading Humble bundle page: {bundle_url}")
    page.goto(bundle_url, wait_until="domcontentloaded")
    page.wait_for_timeout(5000)  # let JS-rendered bundle widgets appear

    # Per-item publisher data lives in the page's embedded bundle JSON.
    blob = flight_blob(page)
    item_publishers = extract_item_publishers(blob)
    bundle_publisher = detect_bundle_publisher(page, blob, bundle_url)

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

    final_titles, tiers, tier_map = scrape_tiers(page, unique)
    publisher_map = build_publisher_map(final_titles, item_publishers,
                                        bundle_publisher)
    detected = sum(1 for p in publisher_map.values() if p)
    print(f"    publishers detected: {detected}/{len(final_titles)} titles")
    return final_titles, tiers, tier_map, publisher_map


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


# ------------------------- manual sign-in ---------------------------------

def _wait_for_enter() -> bool:
    """Wait for the user to press Enter; False when stdin is not interactive."""
    if not sys.stdin.isatty():
        return False
    try:
        return sys.stdin.readline() != ""
    except EOFError:
        return False


def _on_login_page(page) -> bool:
    url = page.url.lower()
    return ("login" in url or "signin" in url
            or page.query_selector("input[type='password']") is not None)


# ------------------------- Manning library --------------------------------

def scrape_manning_library(page) -> list[str] | None:
    """Pull your product titles from the logged-in Manning dashboard."""
    print("Loading Manning account (log in if prompted)...")
    page.goto(MANNING_LOGIN_URL, wait_until="domcontentloaded")
    page.wait_for_timeout(2000)  # let the SSO redirect settle

    if _on_login_page(page):
        print("    >>> Please log in manually in the browser window <<<")
        print("    >>> Then press Enter here to continue. <<<")
        if not _wait_for_enter():
            print("    no interactive stdin available -- cannot wait for login")
            return None
        page.wait_for_timeout(2000)
        page.goto(MANNING_LOGIN_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)
        if _on_login_page(page):
            print("    WARNING: still on the login page -- you may not be "
                  "signed in. Library scraping will likely fail.")
            return None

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


# ------------------- separately launched browser (Packt, Zenva) ------------

def _wait_past_cloudflare(page, timeout_s: int) -> bool:
    """Poll until the Cloudflare interstitial is gone."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            title = page.title().lower()
        except Exception:
            title = ""
        try:
            body_head = (page.inner_text("body") or "")[:200].lower()
        except Exception:
            body_head = ""
        title_hit = any(k in title for k in (*CLOUDFLARE_MARKERS,
                                             *CLOUDFLARE_TITLE_MARKERS))
        body_hit = any(k in body_head for k in CLOUDFLARE_MARKERS)
        if not title_hit and not body_hit:
            return True
        try:
            page.wait_for_timeout(3000)
        except Exception:
            time.sleep(3)
    return False


def _free_port(start: int = 9333, tries: int = 10) -> int:
    """First localhost port in the range that is not in use."""
    for port in range(start, start + tries):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"no free CDP port in {start}-{start + tries - 1}")


def _cdp_port_ready(port: int) -> bool:
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/json/version", timeout=2) as r:
            json.loads(r.read())
            return True
    except Exception:
        return False


def _launch_cdp_browser(pw, profile_dir: Path):
    """Launch a clean Chromium and connect over the DevTools protocol (CDP).

    Cloudflare's challenge on subscription.packtpub.com and academy.zenva.com
    rejects the browsers Playwright launches itself -- its automation flags
    are detected and the check loops -- but passes a browser launched without
    them and attached via CDP. --no-sandbox mirrors what Playwright passes for
    its own browsers (the browser sandbox is unavailable in locked-down
    environments); launching without it would crash the browser and dump
    core here. Returns (process, browser); the caller must terminate the
    process.
    """
    exe = pw.chromium.executable_path
    port = _free_port()
    args = [exe, f"--remote-debugging-port={port}",
            f"--user-data-dir={profile_dir}",
            "--disable-blink-features=AutomationControlled",
            "--no-first-run", "--no-default-browser-check", "--no-sandbox"]
    stderr_log = profile_dir.with_suffix(".stderr.log")
    proc = None
    exit_code = None
    try:
        with stderr_log.open("wb") as log_file:
            proc = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                                    stderr=log_file)
            deadline = time.time() + 20
            while time.time() < deadline:
                exit_code = proc.poll()
                if exit_code is not None:
                    raise TimeoutError("Chromium exited before CDP became ready")
                if _cdp_port_ready(port):
                    browser = pw.chromium.connect_over_cdp(
                        f"http://127.0.0.1:{port}")
                    return proc, browser
                time.sleep(0.5)
            raise TimeoutError("Chromium did not expose a CDP endpoint")
    except Exception as exc:
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                exit_code = proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                exit_code = proc.poll()
                try:
                    proc.kill()
                except Exception:
                    pass
            except Exception:
                exit_code = proc.poll()
        raise RuntimeError(
            f"Chromium did not start (exit code {exit_code}); "
            f"stderr log: {stderr_log}") from exc


@contextlib.contextmanager
def _cdp_page(pw, profile_dir: Path):
    """A page in a cleanly-launched browser (see _launch_cdp_browser) whose
    session is kept in profile_dir; the browser is shut down on exit."""
    proc, browser = _launch_cdp_browser(pw, profile_dir)
    try:
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()
        yield ctx.new_page()
    finally:
        try:
            browser.close()
        except Exception:
            pass
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def _open_signed_in(page, site: str, url: str,
                    login_url: str | None = None) -> bool:
    """Open url past the Cloudflare check, first asking the user to log in
    when the site redirects to its login page. login_url, if given, is shown
    for that instead of wherever the site redirected. False when the page
    could not be opened signed in."""
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_timeout(3000)
    if not _wait_past_cloudflare(page, 60):
        print(f"    WARNING: Cloudflare is blocking the {site} page.")
        return False
    if not _on_login_page(page):
        return True

    if login_url:
        page.goto(login_url, wait_until="domcontentloaded")
    print("    >>> Please log in manually in the browser window <<<")
    print("    >>> Then press Enter here to continue. <<<")
    if not _wait_for_enter():
        print("    no interactive stdin available -- cannot wait for login")
        return False
    page.wait_for_timeout(2000)
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_timeout(3000)
    if not _wait_past_cloudflare(page, 60):
        print(f"    WARNING: Cloudflare is blocking the {site} page.")
        return False
    if _on_login_page(page):
        print(f"    WARNING: still on the login page -- {site} library "
              "scraping will likely fail.")
        return False
    return True


# ------------------------- Packt library ----------------------------------

def scrape_packt_library(pw) -> list[str] | None:
    """Pull the titles you own from the Packt subscription site.

    Runs in a cleanly-launched browser over CDP (see _launch_cdp_browser)
    so the Cloudflare check passes; the session is saved in
    browser-profile-packt so later runs need no login.
    """
    print("Loading Packt subscription library (log in if prompted)...")
    with _cdp_page(pw, PACKT_PROFILE_DIR) as page:
        if not _open_signed_in(page, "Packt", PACKT_OWNED_URL):
            return None
        try:
            page.wait_for_selector(".product-card .product-title", timeout=15000)
        except Exception:
            pass
        result = _fetch_packt_owned_titles_via_api(page)
        if result is None:
            print("    WARNING: falling back to scraping the owned page -- its "
                  "pagination can skip items, so the list may be incomplete")
            return _scrape_packt_owned_titles(page)
        titles, complete = result
        if complete:
            return titles
        # keep what the API returned and add whatever the page shows
        print("    scraping the owned page as well to fill in missing titles")
        return _merge_titles(titles, _scrape_packt_owned_titles(page) or [])


def _packt_total_pages(page) -> int | None:
    """Total page count from the pagination controls, or None when unknown."""
    btn = page.query_selector("button[aria-label^='Go to page']")
    if btn:
        size = btn.get_attribute("aria-setsize")
        if size and size.isdigit():
            return int(size)
    return None


def _packt_page_titles(page) -> list[str]:
    titles = page.eval_on_selector_all(
        ".product-card .product-title",
        "els => els.map(el => (el.innerText || '').trim()).filter(Boolean)")
    return titles


_PACKT_API_FETCH_JS = """async (url) => {
    try {
        const r = await fetch(url, {headers: {Accept: 'application/json'}});
        if (!r.ok) return {error: 'HTTP ' + r.status};
        return await r.json();
    } catch (e) {
        return {error: String(e)};
    }
}"""

PACKT_API_PAGE_SIZE = 100
PACKT_API_MAX_ITEMS = 5000


def _packt_api_titles(payload: dict) -> list[str]:
    """Titles from one owned-API payload, preferring the display title."""
    out: list[str] = []
    for item in payload.get("data") or []:
        if not isinstance(item, dict):
            continue
        product = item.get("simplifiedProduct") or {}
        title = (product.get("title") or item.get("productName") or "").strip()
        if title:
            out.append(title)
    return out


def _fetch_packt_owned_titles_via_api(page) -> tuple[list[str], bool] | None:
    """Fetch every owned title through the site's entitlement API (same
    origin, so the session cookies apply), paging by offset until the API
    returns an empty page or the item count it reports. Returns (titles,
    complete), where complete is False when the API returned fewer items
    than it reported, or None on failure so the caller can fall back to DOM
    scraping."""
    titles: list[str] = []
    offset = 0
    total: int | None = None
    complete = False
    while offset <= PACKT_API_MAX_ITEMS:
        url = PACKT_OWNED_API.format(limit=PACKT_API_PAGE_SIZE, offset=offset)
        try:
            payload = page.evaluate(_PACKT_API_FETCH_JS, url)
        except PlaywrightError as exc:  # e.g. the page navigated mid-request
            print(f"    WARNING: owned-library API request failed ({exc})")
            return None
        if not isinstance(payload, dict) or payload.get("error"):
            print(f"    WARNING: owned-library API request failed "
                  f"({payload.get('error') if isinstance(payload, dict) else payload})")
            return None
        if total is None and isinstance(payload.get("count"), int):
            total = payload["count"]
        items = payload.get("data") or []
        titles.extend(_packt_api_titles(payload))
        # advance by what was returned: the server may cap the page size
        # below the requested limit
        offset += len(items)
        if total is not None and offset >= total:
            complete = True
            break
        if not items:
            complete = total is None
            break

    if not titles:
        return None

    if not complete:
        reported = total if total is not None else "more"
        print(f"    WARNING: the API reported {reported} owned items but "
              f"returned {offset} -- some titles may be missing")

    seen, unique = set(), []
    dupes = 0
    for t in titles:
        key = _library_key(t)
        if key in seen:
            dupes += 1
        else:
            seen.add(key)
            unique.append(t)
    if dupes:
        print(f"    note: collapsed {dupes} duplicate entries the site returned")
    print(f"    found {len(unique)} owned titles on Packt")
    return unique, complete


def _merge_titles(titles: list[str], extra: list[str]) -> list[str]:
    """titles plus the entries of extra that are not already in it."""
    seen = {_library_key(t) for t in titles}
    added = [t for t in extra if _library_key(t) not in seen]
    print(f"    the owned page added {len(added)} titles the API did not return")
    return titles + added


def _wait_for_next_page(page, before: list[str], timeout: float = 15) -> bool:
    """Wait until the owned list shows a new, non-empty page.

    Clicking through pages can momentarily empty the list while the next page
    loads, so an empty list is not accepted as "the page changed".
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            page.wait_for_timeout(500)
            chunk = _packt_page_titles(page)
        except Exception:
            time.sleep(0.5)
            continue
        if chunk and chunk != before:
            return True
    return False


def _scrape_packt_owned_titles(page) -> list[str] | None:
    """Collect owned titles from the Packt owned page, paginating through
    every page of the library."""
    titles: list[str] = []
    try:
        total_pages = _packt_total_pages(page)
    except Exception:
        total_pages = None
    safety_cap = 100
    cap = safety_cap if total_pages is None else max(1, total_pages)
    page_no = 1
    pages_done = 0
    while page_no <= cap:
        try:
            chunk = _packt_page_titles(page)
        except Exception:
            print("    WARNING: could not read Packt page titles -- stopping")
            if not titles:
                return None
            break
        titles.extend(chunk)
        pages_done += 1
        print(f"    page {page_no}: {len(chunk)} owned titles")
        if total_pages is not None and page_no >= total_pages:
            break
        try:
            nxt = page.query_selector("button[aria-label='Go to next page']")
            if nxt is None or nxt.is_disabled():
                break
        except Exception:
            print("    WARNING: could not inspect the next-page button -- "
                  "stopping at this page")
            break
        try:
            nxt.click(timeout=5000)
        except Exception:
            print("    WARNING: could not click the next-page button -- "
                  "stopping at this page")
            break
        if not _wait_for_next_page(page, chunk):
            print("    WARNING: the next page did not load -- stopping")
            break
        page_no += 1

    if total_pages is None and pages_done >= safety_cap:
        print(f"    WARNING: Packt page count was unknown and the {safety_cap}-"
              "page safety cap was reached -- owned titles after page "
              f"{pages_done} may be missing")

    seen, unique = set(), []
    for t in titles:
        key = _library_key(t)
        if key not in seen:
            seen.add(key)
            unique.append(t)
    print(f"    found {len(unique)} owned titles on Packt")
    return unique


# ------------------------- Zenva library ----------------------------------

# Every purchased course is a WooCommerce product card in this list, all
# rendered at once (no pagination or lazy loading). A redeemed Humble bundle
# tier is a card too ("Learning Pathway"), next to the cards of its courses.
ZENVA_COURSE_LIST = "section.zva-purchased-courses"
ZENVA_COURSE_TITLES = (f"{ZENVA_COURSE_LIST} li.product "
                       ".woocommerce-loop-product__title")


def scrape_zenva_library(pw) -> list[str] | None:
    """Pull your course titles from Zenva Academy's purchased-courses page.

    Runs in a cleanly-launched browser over CDP (see _launch_cdp_browser)
    so the Cloudflare check passes; the session is saved in
    browser-profile-zenva so later runs need no login.
    """
    print("Loading Zenva purchased courses (log in if prompted)...")
    with _cdp_page(pw, ZENVA_PROFILE_DIR) as page:
        if not _open_signed_in(page, "Zenva", ZENVA_PURCHASED_URL,
                               ZENVA_LOGIN_URL):
            return None
        try:
            page.wait_for_selector(ZENVA_COURSE_LIST, state="attached",
                                   timeout=15000)
        except PlaywrightError:
            print("    WARNING: the purchased-courses list did not appear -- "
                  "the page layout may have changed")
            return None
        # textContent, not innerText: the page upper-cases titles with CSS
        titles = page.eval_on_selector_all(
            ZENVA_COURSE_TITLES,
            "els => els.map(el => (el.textContent || '').trim()).filter(Boolean)")
    print(f"    found {len(titles)} purchased titles on Zenva")
    return titles


# ------------------------- ownership diff ---------------------------------

def check_ownership(humble_titles: list[str], publisher_map: dict[str, str],
                    libraries: dict[str, list[str] | None]):
    """Route each bundle title to its publisher's library and diff.

    libraries maps a publisher class (a LIBRARY_NAMES key) to your titles
    there, or to None (or no entry) when that library could not be loaded.
    Each title is checked against its publisher's library; titles with an
    unknown publisher are checked against every loaded library; titles from
    other publishers (or whose library could not be loaded) are reported as
    unverifiable.

    Returns (owned, added, unverifiable, possible):
      owned        -- list of (title, source), source the library name
                      ("Manning", "Packt", "Zenva") it was found in
      added        -- list of (title, checked), checked the library name, or
                      "?" for an unknown publisher
      unverifiable -- list of (title, note)
      possible     -- {title: NEW_EDITION or POSSIBLE} for added titles that
                      closely match a library title
    """
    loaded = [cls for cls in LIBRARY_NAMES if libraries.get(cls) is not None]

    def route(title: str) -> list[str]:
        """Loaded libraries the title is checked against."""
        cls = publisher_class(publisher_map.get(title, ""))
        return loaded if cls == UNKNOWN else [c for c in loaded if c == cls]

    routes = {t: route(t) for t in humble_titles}
    levels = {cls: library_match_levels(
                  [t for t in humble_titles if cls in routes[t]], libraries[cls])
              for cls in loaded}

    owned: list[tuple[str, str]] = []
    added: list[tuple[str, str]] = []
    unverifiable: list[tuple[str, str]] = []
    possible: dict[str, str] = {}

    for t in humble_titles:
        raw = publisher_map.get(t, "")
        cls = publisher_class(raw)
        if not routes[t]:
            if cls == OTHER:
                note = raw
            elif cls == UNKNOWN:  # and no library available
                note = "publisher unknown"
            else:
                note = f"{LIBRARY_NAMES[cls]} library unavailable"
            unverifiable.append((t, note))
            continue
        checks = [(c, levels[c].get(t)) for c in routes[t]]
        source = next((c for c, level in checks if level == OWNED), None)
        if source:
            owned.append((t, LIBRARY_NAMES[source]))
        else:
            added.append((t, "?" if cls == UNKNOWN else LIBRARY_NAMES[cls]))
            hint = strongest_level(level for _, level in checks)
            if hint:
                possible[t] = hint
    return owned, added, unverifiable, possible


def _load_fallback(path: Path, site: str, url: str) -> list[str] | None:
    """Load the manual library fallback file for a site, or None."""
    if not path.exists():
        print(f"Could not scrape the {site} library automatically.")
        print(f"1) Visit {url} and open your library/owned page.")
        print(f"2) Save each title (one per line) into {path}")
        print("3) Re-run this script.")
        return None
    titles = read_library_file(path)
    if not titles:
        print(f"{path} exists but contains no titles -- "
              f"add your {site} library titles (one per line) and re-run.")
        return None
    print(f"Using {path} ({len(titles)} {site} titles)")
    return titles


def _dump_titles(path: Path, bundle_url: str, humble_titles: list[str],
                 publisher_map: dict[str, str],
                 libraries: dict[str, list[str] | None]) -> None:
    """Write the titles that were compared to a JSON file, as material for
    title-matching regression tests."""
    data = {
        "bundle_url": bundle_url,
        "bundle": [{"title": t, "publisher": publisher_map.get(t, "")}
                   for t in humble_titles],
        **{f"{cls}_library": libraries.get(cls) for cls in LIBRARY_NAMES},
    }
    try:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    except OSError as exc:
        # runs after the scrape: never lose the ownership report over this
        print(f"WARNING: could not write titles to {path} ({exc})")
        return
    print(f"Titles written to {path}")


# Output tags for added titles that closely match a library title.
HINT_TAGS = {NEW_EDITION: " [POSSIBLE NEW EDITION]", POSSIBLE: " [POSSIBLE]"}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Check which titles of a Humble bundle you already own "
                    "on Manning, Packt and/or Zenva.",
        epilog="Example: %(prog)s https://www.humblebundle.com/books/<bundle-slug>")
    parser.add_argument("bundle_url", metavar="bundle-url")
    parser.add_argument(
        "--dump-titles", metavar="FILE", type=Path,
        help="also write the bundle and library titles to FILE as JSON")
    args = parser.parse_args()

    bundle_url = args.bundle_url
    if not bundle_url.startswith(("http://", "https://")):
        print(f"'{bundle_url}' does not look like a URL "
              "(expected http:// or https://).")
        sys.exit(1)

    with sync_playwright() as pw:
        # Phase 1: bundle + Manning, in the persistent-context browser whose
        # session is saved in browser-profile/.
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=False,
        )
        page = ctx.new_page()

        humble_titles: list[str] = []
        tiers: list[tuple[int, str]] = []
        tier_map: dict[str, str] = {}
        publisher_map: dict[str, str] = {}
        needed: set[str] = set()
        # publisher class -> library titles; None when it could not be loaded
        libraries: dict[str, list[str] | None] = {}
        try:
            try:
                humble_titles, tiers, tier_map, publisher_map = \
                    scrape_humble_bundle(page, bundle_url)
            except Exception as exc:
                print(f"WARNING: Humble bundle scrape failed ({exc})")

            needed = publisher_needs(humble_titles, publisher_map)

            if MANNING in needed:
                try:
                    libraries[MANNING] = scrape_manning_library(page)
                except Exception as exc:
                    print(f"WARNING: Manning library scrape failed ({exc})")
        finally:
            ctx.close()

        # Phase 2: Packt and Zenva, each in a cleanly-launched browser over
        # CDP -- Cloudflare rejects the browsers Playwright launches itself
        # (see _launch_cdp_browser). Their sessions live in
        # browser-profile-packt/ and browser-profile-zenva/.
        for cls, scrape in ((PACKT, scrape_packt_library),
                            (ZENVA, scrape_zenva_library)):
            if cls in needed:
                try:
                    libraries[cls] = scrape(pw)
                except Exception as exc:
                    print(f"WARNING: {LIBRARY_NAMES[cls]} library scrape "
                          f"failed ({exc})")

    # Manual fallback files for libraries that could not be scraped
    for cls in LIBRARY_NAMES:
        if cls in needed and libraries.get(cls) is None:
            path, url = FALLBACKS[cls]
            libraries[cls] = _load_fallback(path, LIBRARY_NAMES[cls], url)

    if not humble_titles:
        print("Could not scrape Humble titles -- the page layout may have "
              "changed. Inspect the page and update the selectors in "
              "scrape_humble_bundle().")
        sys.exit(1)

    if needed and all(libraries.get(cls) is None for cls in needed):
        # No library data at all -- the fallback instructions were printed above
        sys.exit(1)

    if args.dump_titles:
        _dump_titles(args.dump_titles, bundle_url, humble_titles, publisher_map,
                     libraries)

    # ------------------------- diff ----------------------------------------
    owned, added, unverifiable, possible = check_ownership(
        humble_titles, publisher_map, libraries)

    class_counts: dict[str, int] = {}
    for t in humble_titles:
        cls = publisher_class(publisher_map.get(t, ""))
        class_counts[cls] = class_counts.get(cls, 0) + 1

    print()
    print("=" * 60)
    parts = [f"Humble bundle: {len(humble_titles)} titles"]
    for cls, label in (*LIBRARY_NAMES.items(),
                       (OTHER, "Other"), (UNKNOWN, "Unknown")):
        if class_counts.get(cls):
            parts.append(f"{label}: {class_counts[cls]}")
    print(" | ".join(parts))
    loaded = {cls: libraries[cls] for cls in LIBRARY_NAMES
              if libraries.get(cls) is not None}
    lib_parts = [f"Your {LIBRARY_NAMES[cls]} library: {len(titles)} titles"
                 for cls, titles in loaded.items()]
    if lib_parts:
        print(" | ".join(lib_parts))
    print(f"Possible-match threshold: {MATCH_THRESHOLD}")
    print("=" * 60)

    # Source tags are only shown when several libraries are in play; a
    # single-publisher bundle keeps the compact original format.
    show_tags = len(loaded) > 1

    print(f"\nALREADY OWNED ({len(owned)}):")
    for t, source in owned:
        tag = f"  [{source}]" if show_tags else ""
        print(f"  [x] {t}{tag}")

    print(f"\nWOULD ADD ({len(added)}):")
    # Group by tier, cheapest tier first
    grouped, ungrouped = group_added([t for t, _ in added], tier_map, tiers)
    tag_by_title = {t: tag for t, tag in added}
    for label, group in grouped.items():
        print(f"  {label}:")
        for t in group:
            tag = f"  [{tag_by_title[t]}]" if show_tags else ""
            print(f"    [ ] {t}{tag}{HINT_TAGS.get(possible.get(t, ''), '')}")
    for t in ungrouped:
        tag = f"  [{tag_by_title[t]}]" if show_tags else ""
        print(f"  [ ] {t}{tag}{HINT_TAGS.get(possible.get(t, ''), '')}")

    if unverifiable:
        print(f"\nUNVERIFIED ({len(unverifiable)}):")
        for t, note in unverifiable:
            print(f"  [ ] {t}  [{note}]")

    print()
    hints = set(possible.values())
    if POSSIBLE in hints:
        print("Tip: [POSSIBLE] = a title in your library is similar but not "
              "identical; you may already own it.")
    if NEW_EDITION in hints:
        print("Tip: [POSSIBLE NEW EDITION] = you seem to own another edition "
              "of this book.")


if __name__ == "__main__":
    main()
