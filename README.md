# check-humblebundle-vs-manning

Compares the title list of a Humble Bundle book or course bundle against what
you own -- on **Manning**, **Packt** and/or **Zenva**, depending on which
publishers the bundle contains -- and prints which ones you already own and
which new titles the bundle would add, including the bundle tier and price
that includes each unowned title.

The package name and `check-humblebundle-vs-manning` command name are
historical Manning-only names; the tool itself checks Manning, Packt and
Zenva libraries.

The script detects each bundle title's publisher from the data embedded in
the Humble bundle page, then checks the right site: Manning titles against
your Manning account, Packt titles against your Packt subscription library
(https://subscription.packtpub.com/owned), Zenva courses against your Zenva
Academy purchased courses (https://academy.zenva.com/purchased-courses/).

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
uv run check-humblebundle-vs-manning https://www.humblebundle.com/software/the-ultimate-linux-programming-bundle-software
```

A Chromium window opens: the script scrapes the bundle, then your Manning
account, Packt subscription library and/or Zenva purchased courses (only the
sites the bundle needs). On the first run, log in manually in that window --
the session is saved in `browser-profile/` (Manning), `browser-profile-packt/`
(Packt) and `browser-profile-zenva/` (Zenva) so later runs need no login. Run
from the directory that holds those folders to reuse them.

## Output

- `ALREADY OWNED` -- bundle titles already in your Manning/Packt/Zenva
  library. When several libraries are in play, each line is tagged with the
  site it was found on (`[Manning]` / `[Packt]` / `[Zenva]`).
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
  not Manning, Packt or Zenva (e.g. `Titan Books`), whose publisher could not
  be detected, or whose library could not be loaded.

A title counts as owned only on an exact match, after ignoring case,
punctuation and short imprint or format labels like `(Morgan)` or `[Video]`. One side may also leave
out the subtitle after a colon or the edition. Two titles with different
subtitles or different editions are never counted as owned: they are tagged
`[POSSIBLE]` or `[POSSIBLE NEW EDITION]` instead.

## Fallback

If a library cannot be scraped automatically, put its titles (one per line)
into the fallback file and re-run:

- `my_library.txt` -- Manning titles (used when the Manning scrape fails).
- `my_packt_library.txt` -- Packt titles (used when the Packt scrape fails).
- `my_zenva_library.txt` -- Zenva course titles (used when the Zenva scrape
  fails).

**Packt, Zenva and Cloudflare:** subscription.packtpub.com and
academy.zenva.com sit behind a Cloudflare check that loops for the browsers
Playwright launches itself. Their checks therefore run in separately launched
browsers (connected over the DevTools protocol, sessions kept in
`browser-profile-packt/` and `browser-profile-zenva/`), which pass the check;
log in once and later runs reuse the session. On Zenva the window opens the
login form (`wp-login.php`), because the site itself sends logged-out
visitors to its sign-up form. If a check ever fails, open
https://subscription.packtpub.com/owned or
https://academy.zenva.com/purchased-courses/ in your normal browser, copy the
titles into `my_packt_library.txt` or `my_zenva_library.txt` (one per line),
and re-run.

## Configuration

Edit the constants at the top of `src/check_humblebundle_vs_manning/cli.py`:
`MANNING_LOGIN_URL`, `PACKT_OWNED_URL`, `ZENVA_PURCHASED_URL`,
`MATCH_THRESHOLD`.
