# check-humblebundle-vs-manning

Compares the title list of a Humble Bundle book bundle against the books in
your Manning account, and prints which ones you already own and which new
titles the bundle would add -- including the bundle tier and price that
includes each unowned title.

Requires Python 3.10+ (CI tests the 3.10 floor and the pinned 3.14 dev
version).

## Setup

```sh
uv sync
uv run playwright install chromium
```

Or without uv: `pip install playwright` then `playwright install chromium`
(the wheel does not ship browsers, so the install step is always required).

## Usage

```sh
uv run check-humblebundle-vs-manning <bundle-url>
```

Or, from the repo root without installing:

```sh
python run_check_humblebundle_vs_manning.py <bundle-url>
```

Example:

```sh
uv run check-humblebundle-vs-manning https://www.humblebundle.com/books/ultimate-ai-agents-and-applications-manning-books-bookbundle
```

A Chromium window opens: the script scrapes the bundle, then your Manning
account. On the first run, log in manually in that window -- the session is
saved in `browser-profile/` so later runs need no login. Run from the
directory that holds `browser-profile/` to reuse it.

## Output

- `ALREADY OWNED` -- bundle titles already in your Manning library.
- `WOULD ADD` -- bundle titles you don't own, grouped by the tier and price
  that includes them (e.g. `35 items for 55,79 €:`). Bundles without tiers
  list them flat.
- `[POSSIBLE]` -- the title matched the fuzzy threshold but not the strict
  one; you may already own it. Check manually.

The comparison runs twice: fuzzy (`MATCH_THRESHOLD = 0.82`) and strict
(`STRICT_THRESHOLD = 1.0`).

## Fallback

If Manning scraping fails, put your library titles (one per line) into
`my_library.txt` and re-run.

## Configuration

Edit the constants at the top of `src/check_humblebundle_vs_manning/cli.py`:
`MANNING_LOGIN_URL`, `MATCH_THRESHOLD`, `STRICT_THRESHOLD`.
