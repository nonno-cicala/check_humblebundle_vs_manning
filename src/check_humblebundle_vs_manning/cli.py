"""
check_humblebundle_vs_manning

Compares the title list of a Humble Bundle book bundle against the books you
own -- on Manning and/or Packt, depending on which publisher the bundle
contains -- and prints which ones you already own vs. which new titles the
bundle would add.

Setup (once):
    uv sync                      # installs playwright (or: pip install playwright)
    uv run playwright install chromium

Usage:
    uv run check-humblebundle-vs-manning <bundle-url>
    python run_check_humblebundle_vs_manning.py <bundle-url>   (repo root, no install)

Example:
    uv run check-humblebundle-vs-manning https://www.humblebundle.com/books/\
ultimate-ai-agents-and-applications-manning-books-bookbundle
    uv run check-humblebundle-vs-manning https://www.humblebundle.com/software/\
level-up-your-linux-skills-software

Flow:
    1. A Chromium window opens. The script scrapes the Humble bundle titles
       and detects each title's publisher (Manning or Packt) from the data
       embedded in the bundle page.
    2. Manning titles are checked against your Manning account; Packt titles
       against your Packt subscription library (subscription.packtpub.com),
       which runs in a separately launched browser because Cloudflare rejects
       the ones Playwright starts itself. Log in manually in the window on
       the first run -- sessions are saved in ./browser-profile (Manning)
       and ./browser-profile-packt (Packt) so later runs need no login.
    3. It prints: OWNED / WOULD ADD. Unowned titles show the bundle tier and
       price that includes them, and are tagged [POSSIBLE] when they only
       match the fuzzy threshold. Titles whose publisher library could not be
       loaded are listed under UNVERIFIED.

browser-profile/, browser-profile-packt/, my_library.txt (Manning) and
my_packt_library.txt (Packt) are created in the current working directory.
Config: edit the constants below.
"""

import difflib
import json
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

# ------------------------- config -----------------------------------------

# Manning account area. /dashboard redirects to the SSO login page
# (login.manning.com) when logged out and shows your account when logged in.
MANNING_LOGIN_URL = "https://www.manning.com/dashboard"

# Packt subscription: the page listing the titles/content you own.
PACKT_OWNED_URL = "https://subscription.packtpub.com/owned"

PROFILE_DIR = Path.cwd() / "browser-profile"
# Packt uses its own profile: its check runs in a separately launched browser
# (see scrape_packt_library), which cannot share the Manning profile.
PACKT_PROFILE_DIR = Path.cwd() / "browser-profile-packt"
FALLBACK_FILE = Path.cwd() / "my_library.txt"             # Manning titles
PACKT_FALLBACK_FILE = Path.cwd() / "my_packt_library.txt"  # Packt titles

# How close two titles must be to count as the same book (0-1). The check
# runs twice -- fuzzy (MATCH_THRESHOLD) and strict (STRICT_THRESHOLD).
# Titles owned under the fuzzy threshold but not the strict one are tagged
# [POSSIBLE] in the output (likely false negatives).
MATCH_THRESHOLD = 0.82
STRICT_THRESHOLD = 1.0

# Tier buttons on Humble bundle pages are labelled like "13 items for 18,60 €"
TIER_LABEL_RE = re.compile(r"^(\d+)\s*items?\s+for\s+(.+)$", re.IGNORECASE)

# Publisher routing: each bundle title is checked against the library of its
# publisher. UNKNOWN (detection failed) is checked against both libraries.
MANNING = "manning"
PACKT = "packt"
OTHER = "other"
UNKNOWN = "unknown"

# Cloudflare interstitial markers; subscription.packtpub.com challenges
# automated browsers, and the check may loop.
CLOUDFLARE_MARKERS = (
    "just a moment", "attention required", "security verification",
    "verifying you are human", "checking your browser",
)
CLOUDFLARE_TITLE_MARKERS = ("verifica", "quasi")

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


def _match_levels(na: str, nb: str, ba: str, bb: str) -> tuple[bool, bool]:
    """Return (fuzzy_match, strict_match) for already-normalized title parts."""
    if na == nb or ba == bb:
        return True, True
    if len(ba) >= 8 and len(bb) >= 8:
        for contained, container in ((ba, nb), (bb, na)):
            if contained in container and len(contained) >= 0.8 * len(container):
                return True, True
    ratio = difflib.SequenceMatcher(None, na, nb).ratio()
    base_ratio = difflib.SequenceMatcher(None, ba, bb).ratio()
    fuzzy = ratio >= MATCH_THRESHOLD or base_ratio >= MATCH_THRESHOLD
    strict = ratio >= STRICT_THRESHOLD or base_ratio >= STRICT_THRESHOLD
    return fuzzy, strict


def diff_bundle_both_thresholds(humble_titles: list[str],
                                library_titles: list[str]) -> tuple[list[str], list[str]]:
    """Return (owned_by_fuzzy, owned_by_strict) in one normalized-library pass."""
    libs = [(normalize(lib), base_title(lib)) for lib in library_titles]
    exact = {n for n, _ in libs} | {b for _, b in libs}
    owned_fuzzy: list[str] = []
    owned_strict: list[str] = []
    for title in humble_titles:
        na, ba = normalize(title), base_title(title)
        fuzzy = strict = na in exact or ba in exact
        for nb, bb in libs:
            if strict:
                break
            fuzzy_hit, strict_hit = _match_levels(na, nb, ba, bb)
            if strict_hit:
                fuzzy = True
                strict = True
                break
            if fuzzy_hit:
                fuzzy = True
        if fuzzy:
            owned_fuzzy.append(title)
        if strict:
            owned_strict.append(title)
    return owned_fuzzy, owned_strict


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
    """Classify a publisher name as MANNING, PACKT, OTHER, or UNKNOWN."""
    low = (raw or "").strip().lower()
    if not low:
        return UNKNOWN
    if "manning" in low:
        return MANNING
    if "packt" in low:
        return PACKT
    return OTHER


def bundle_publisher_from_text(text: str) -> str:
    """'Manning'/'Packt'/'' from a single text (bundle title, URL slug, ...)."""
    low = text.lower()
    if "manning" in low:
        return "Manning"
    if "packt" in low:
        return "Packt"
    return ""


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
                    publisher_map: dict[str, str]) -> tuple[bool, bool]:
    """Return (needs_manning, needs_packt) only for positive publisher hits."""
    classes = {publisher_class(publisher_map.get(t, "")) for t in humble_titles}
    return MANNING in classes, PACKT in classes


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
    print(f"[1/3] Loading Humble bundle page: {bundle_url}")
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


# ------------------------- Manning library --------------------------------

def scrape_manning_library(page) -> list[str] | None:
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
            return None
        try:
            if sys.stdin.readline() == "":  # EOF: no way to wait for the user
                print("    no interactive stdin available -- cannot wait for login")
                return None
        except EOFError:
            print("    no interactive stdin available -- cannot wait for login")
            return None
        page.wait_for_timeout(2000)
        page.goto(MANNING_LOGIN_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)
        if ("login" in page.url.lower() or "signin" in page.url.lower()
                or page.query_selector("input[type='password']")):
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


# ------------------------- Packt library ----------------------------------

def _wait_for_enter() -> bool:
    """Wait for the user to press Enter; False when stdin is not interactive."""
    if not sys.stdin.isatty():
        return False
    try:
        return sys.stdin.readline() != ""
    except EOFError:
        return False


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


def _launch_packt_browser(pw):
    """Launch a clean Chromium and connect over the DevTools protocol (CDP).

    Cloudflare's challenge on subscription.packtpub.com rejects the browsers
    Playwright launches itself -- its automation flags are detected and the
    check loops -- but passes a browser launched without them and attached
    via CDP. --no-sandbox mirrors what Playwright passes for its own
    browsers (the browser sandbox is unavailable in locked-down environments);
    launching without it would crash the browser and dump core here.
    Returns (process, browser); the caller must terminate the process.
    """
    exe = pw.chromium.executable_path
    port = _free_port()
    args = [exe, f"--remote-debugging-port={port}",
            f"--user-data-dir={PACKT_PROFILE_DIR}",
            "--disable-blink-features=AutomationControlled",
            "--no-first-run", "--no-default-browser-check", "--no-sandbox"]
    stderr_log = PACKT_PROFILE_DIR.with_suffix(".stderr.log")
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
            f"Chromium did not start for the Packt check "
            f"(exit code {exit_code}); stderr log: {stderr_log}") from exc


def scrape_packt_library(pw) -> list[str] | None:
    """Pull the titles you own from the Packt subscription site.

    Runs in a cleanly-launched browser over CDP (see _launch_packt_browser)
    so the Cloudflare check passes; the session is saved in
    browser-profile-packt so later runs need no login.
    """
    print("[3/3] Loading Packt subscription library (log in if prompted)...")
    proc, browser = _launch_packt_browser(pw)
    try:
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()
        page = ctx.new_page()
        page.goto(PACKT_OWNED_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(3000)

        if not _wait_past_cloudflare(page, 60):
            print("    WARNING: Cloudflare is blocking the Packt page.")
            return None

        needs_login = (
            "login" in page.url.lower()
            or "signin" in page.url.lower()
            or page.query_selector("input[type='password']")
        )
        if needs_login:
            print("    >>> Please log in manually in the browser window <<<")
            print("    >>> Then press Enter here to continue. <<<")
            if not _wait_for_enter():
                print("    no interactive stdin available -- cannot wait "
                      "for login")
                return None
            page.wait_for_timeout(2000)
            page.goto(PACKT_OWNED_URL, wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
            if ("login" in page.url.lower() or "signin" in page.url.lower()
                    or page.query_selector("input[type='password']")):
                print("    WARNING: still on the login page -- Packt library "
                      "scraping will likely fail.")
                return None

        try:
            page.wait_for_selector(".product-card .product-title", timeout=15000)
        except Exception:
            pass
        return _scrape_packt_owned_titles(page)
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
        key = normalize(t)
        if key not in seen:
            seen.add(key)
            unique.append(t)
    print(f"    found {len(unique)} owned titles on Packt")
    return unique


# ------------------------- ownership diff ---------------------------------

def check_ownership(humble_titles: list[str], publisher_map: dict[str, str],
                    manning_titles: list[str] | None,
                    packt_titles: list[str] | None):
    """Route each bundle title to its publisher's library and diff.

    Manning and Packt titles are checked against their own library; titles
    with an unknown publisher are checked against both; titles from other
    publishers (or whose library could not be loaded) are reported as
    unverifiable.

    Returns (owned, added, unverifiable, possible):
      owned        -- list of (title, source), source in {"Manning", "Packt"}
      added        -- list of (title, checked), checked in {"Manning", "Packt", "?"}
      unverifiable -- list of (title, note)
      possible     -- set of titles that fuzzy-matched but not strict
    """
    manning_ok = manning_titles is not None
    packt_ok = packt_titles is not None

    manning_check = [t for t in humble_titles
                    if manning_ok
                    and publisher_class(publisher_map.get(t, "")) in (MANNING, UNKNOWN)]
    packt_check = [t for t in humble_titles
                   if packt_ok
                   and publisher_class(publisher_map.get(t, "")) in (PACKT, UNKNOWN)]

    m_owned_f, m_owned_s = diff_bundle_both_thresholds(manning_check,
                                                       manning_titles or [])
    p_owned_f, p_owned_s = diff_bundle_both_thresholds(packt_check,
                                                       packt_titles or [])
    m_owned_f, p_owned_f = set(m_owned_f), set(p_owned_f)
    m_owned_s, p_owned_s = set(m_owned_s), set(p_owned_s)

    owned: list[tuple[str, str]] = []
    added: list[tuple[str, str]] = []
    unverifiable: list[tuple[str, str]] = []
    possible: set[str] = set()

    for t in humble_titles:
        raw = publisher_map.get(t, "")
        cls = publisher_class(raw)
        can_manning = manning_ok and cls in (MANNING, UNKNOWN)
        can_packt = packt_ok and cls in (PACKT, UNKNOWN)
        if not can_manning and not can_packt:
            if cls == OTHER:
                note = raw
            elif cls == MANNING:
                note = "Manning library unavailable"
            elif cls == PACKT:
                note = "Packt library unavailable"
            else:  # UNKNOWN publisher and no library available
                note = "publisher unknown"
            unverifiable.append((t, note))
            continue
        checks = []
        if can_manning:
            checks.append(("Manning", t in m_owned_s, t in m_owned_f))
        if can_packt:
            checks.append(("Packt", t in p_owned_s, t in p_owned_f))
        source = next((name for name, strict, _ in checks if strict), None)
        if source:
            owned.append((t, source))
        else:
            checked = "?" if cls == UNKNOWN else ("Manning" if can_manning else "Packt")
            added.append((t, checked))
            if any(fuzzy for _, _, fuzzy in checks):
                possible.add(t)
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
        manning_titles: list[str] | None = None
        manning_needed = False
        packt_needed = False
        try:
            try:
                humble_titles, tiers, tier_map, publisher_map = \
                    scrape_humble_bundle(page, bundle_url)
            except Exception as exc:
                print(f"WARNING: Humble bundle scrape failed ({exc})")

            manning_needed, packt_needed = publisher_needs(
                humble_titles, publisher_map)

            if manning_needed:
                try:
                    manning_titles = scrape_manning_library(page)
                except Exception as exc:
                    print(f"WARNING: Manning library scrape failed ({exc})")
        finally:
            ctx.close()

        # Phase 2: Packt, in a cleanly-launched browser over CDP -- Cloudflare
        # rejects the browsers Playwright launches itself (see
        # _launch_packt_browser). Its session lives in browser-profile-packt/.
        packt_titles: list[str] | None = None
        if packt_needed:
            try:
                packt_titles = scrape_packt_library(pw)
            except Exception as exc:
                print(f"WARNING: Packt library scrape failed ({exc})")

    # Manual fallback files for libraries that could not be scraped
    if manning_needed and manning_titles is None:
        manning_titles = _load_fallback(FALLBACK_FILE, "Manning", MANNING_LOGIN_URL)
    if packt_needed and packt_titles is None:
        packt_titles = _load_fallback(PACKT_FALLBACK_FILE, "Packt", PACKT_OWNED_URL)

    if not humble_titles:
        print("Could not scrape Humble titles -- the page layout may have "
              "changed. Inspect the page and update the selectors in "
              "scrape_humble_bundle().")
        sys.exit(1)

    if (manning_needed or packt_needed) \
            and manning_titles is None and packt_titles is None:
        # No library data at all -- the fallback instructions were printed above
        sys.exit(1)

    # ------------------------- diff ----------------------------------------
    owned, added, unverifiable, possible = check_ownership(
        humble_titles, publisher_map, manning_titles, packt_titles)

    class_counts: dict[str, int] = {}
    for t in humble_titles:
        cls = publisher_class(publisher_map.get(t, ""))
        class_counts[cls] = class_counts.get(cls, 0) + 1

    print()
    print("=" * 60)
    parts = [f"Humble bundle: {len(humble_titles)} titles"]
    for cls, label in ((MANNING, "Manning"), (PACKT, "Packt"),
                       (OTHER, "Other"), (UNKNOWN, "Unknown")):
        if class_counts.get(cls):
            parts.append(f"{label}: {class_counts[cls]}")
    print(" | ".join(parts))
    lib_parts = []
    if manning_titles is not None:
        lib_parts.append(f"Your Manning library: {len(manning_titles)} titles")
    if packt_titles is not None:
        lib_parts.append(f"Your Packt library: {len(packt_titles)} titles")
    if lib_parts:
        print(" | ".join(lib_parts))
    print(f"Thresholds: fuzzy {MATCH_THRESHOLD} / strict {STRICT_THRESHOLD}")
    print("=" * 60)

    # Source tags are only shown when both libraries are in play; a
    # single-publisher bundle keeps the compact original format.
    show_tags = manning_titles is not None and packt_titles is not None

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
            poss = " [POSSIBLE]" if t in possible else ""
            print(f"    [ ] {t}{tag}{poss}")
    for t in ungrouped:
        tag = f"  [{tag_by_title[t]}]" if show_tags else ""
        poss = " [POSSIBLE]" if t in possible else ""
        print(f"  [ ] {t}{tag}{poss}")

    if unverifiable:
        print(f"\nUNVERIFIED ({len(unverifiable)}):")
        for t, note in unverifiable:
            print(f"  [ ] {t}  [{note}]")

    print()
    if possible:
        print(f"Tip: [POSSIBLE] = matched the fuzzy threshold ({MATCH_THRESHOLD}) "
              f"but not {STRICT_THRESHOLD}; you may already own it.")


if __name__ == "__main__":
    main()
