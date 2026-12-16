# check-humblebundle-vs-manning

Compares the title list of a Humble Bundle book bundle against the books you
own -- on **Manning** and/or **Packt**, depending on which publisher the
bundle contains -- and prints which ones you already own and which new titles
the bundle would add, including the bundle tier and price that includes each
unowned title.

The package name and `check-humblebundle-vs-manning` command name are
historical Manning-only names; the tool itself checks both Manning and Packt
libraries.

The script detects each bundle title's publisher from the data embedded in
the Humble bundle page, then checks the right site: Manning titles against
your Manning account, Packt titles against your Packt subscription library
(https://subscription.packtpub.com/owned).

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

Add `--dump-titles titles.json` to also save the bundle and library titles
that were compared, for example to turn a wrong match into a test case.

Examples:

```sh
uv run check-humblebundle-vs-manning https://www.humblebundle.com/books/ultimate-ai-agents-and-applications-manning-books-bookbundle
uv run check-humblebundle-vs-manning https://www.humblebundle.com/software/level-up-your-linux-skills-software
```

A Chromium window opens: the script scrapes the bundle, then your Manning
account and/or your Packt subscription library (only the sites the bundle
needs). On the first run, log in manually in that window -- the session is
saved in `browser-profile/` (Manning) and `browser-profile-packt/` (Packt)
so later runs need no login. Run from the directory that holds those folders
to reuse them.

## Output

- `ALREADY OWNED` -- bundle titles already in your Manning/Packt library.
  When both libraries are in play, each line is tagged with the site it was
  found on (`[Manning]` / `[Packt]`).
- `WOULD ADD` -- bundle titles you don't own, grouped by the tier and price
  that includes them (e.g. `35 items for 55,79 €:`). Bundles without tiers
  list them flat.
- `[POSSIBLE]` -- a title in your library is similar but not identical
  (similarity at least `MATCH_THRESHOLD`); you may already own it. Check
  manually.
- `[POSSIBLE NEW EDITION]` -- a similar title in your library states a
  different edition ("2nd Edition" vs "3rd Edition"): you probably own an
  earlier or later edition of the book.
- `UNVERIFIED` -- titles that could not be checked: from a publisher that is
  neither Manning nor Packt (e.g. `Titan Books`), whose publisher could not be
  detected, or whose library could not be loaded.

A title counts as owned only on an exact match, after ignoring case,
punctuation and short imprint labels like `(Morgan)`. One side may also leave
out the subtitle after a colon or the edition. Two titles with different
subtitles or different editions are never counted as owned: they are tagged
`[POSSIBLE]` or `[POSSIBLE NEW EDITION]` instead.

## Fallback

If a library cannot be scraped automatically, put its titles (one per line)
into the fallback file and re-run:

- `my_library.txt` -- Manning titles (used when the Manning scrape fails).
- `my_packt_library.txt` -- Packt titles (used when the Packt scrape fails).

**Packt and Cloudflare:** subscription.packtpub.com sits behind a Cloudflare
check that loops for the browsers Playwright launches itself. The Packt check
therefore runs in a separately launched browser (connected over the DevTools
protocol, session kept in `browser-profile-packt/`), which passes the check;
log in to Packt once and later runs reuse the session. If that ever fails,
open https://subscription.packtpub.com/owned in your normal browser, copy
your owned titles into `my_packt_library.txt` (one per line), and re-run.

## Configuration

Edit the constants at the top of `src/check_humblebundle_vs_manning/cli.py`:
`MANNING_LOGIN_URL`, `PACKT_OWNED_URL`, `MATCH_THRESHOLD`.
