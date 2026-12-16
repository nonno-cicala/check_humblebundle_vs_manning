import json

import pytest

import check_humblebundle_vs_manning.cli as cli
from check_humblebundle_vs_manning.cli import (
    MANNING,
    NEW_EDITION,
    OTHER,
    OWNED,
    PACKT,
    POSSIBLE,
    UNKNOWN,
    ZENVA,
    base_title,
    build_publisher_map,
    bundle_publisher_from_text,
    check_ownership,
    extract_item_publishers,
    group_added,
    library_match_levels,
    loose_base_title,
    match_level,
    normalize,
    publisher_class,
    publisher_needs,
    read_library_file,
)


def test_normalize_keeps_language_characters():
    assert normalize("C++ in Depth") == "c++ in depth"
    assert normalize("C# in Depth") == "c# in depth"
    assert match_level("C++ in Depth", "C# in Depth") != OWNED


def test_normalize_strips_punctuation_and_edition_suffixes():
    assert normalize("Fluent Python, 2nd Edition!") == "fluent python 2 edition"
    assert normalize("Fluent Python, 2 Edition") == "fluent python 2 edition"


def test_base_title_drops_subtitle():
    assert base_title("Learning Python: The Fine Art of Programming") == "learning python"


def test_loose_base_title_drops_dash_joined_subtitle():
    title = "Ubuntu Server Mastery - Real-World Linux Admin Skills"
    assert loose_base_title(title) == "ubuntu server mastery"
    assert loose_base_title("Docker Deep Dive – Zero to Docker") == "docker deep dive"
    assert base_title(title) == "ubuntu server mastery real world linux admin skills"


def test_loose_base_title_keeps_hyphenated_words():
    assert loose_base_title("Real-World Functional Programming with Examples in F# and C#") \
        == "real world functional programming with examples in f# and c#"


def test_dash_joined_subtitle_match_is_possible_only():
    owned = "Ubuntu Server Mastery - Real-World Linux Admin Skills"
    assert match_level(owned, "Ubuntu Server Mastery") == POSSIBLE
    assert match_level("Ubuntu Server Mastery", owned) == POSSIBLE
    assert library_match_levels(["Ubuntu Server Mastery"], [owned]) == {
        "Ubuntu Server Mastery": POSSIBLE}


def test_dash_joined_subtitle_never_owned_for_distinct_books():
    for a, b in (("Python - The Complete Guide", "Python - Data Analysis Basics"),
                 ("Machine Learning - Volume 1", "Machine Learning - Volume 2")):
        assert match_level(a, b) == POSSIBLE


def test_dash_joined_edition_is_owned():
    assert match_level("Mastering Kubernetes - Fourth Edition",
                       "Mastering Kubernetes") == OWNED


def test_match_level_exact_and_base():
    assert match_level("Fluent Python", "Fluent Python") == OWNED
    assert match_level("Fluent Python: 2nd Edition", "Fluent Python") == OWNED
    assert match_level("FLUENT PYTHON", "fluent python") == OWNED


def test_match_level_subtitle_missing_on_one_side_is_owned():
    assert match_level("Deep Learning: A Practitioner's Approach",
                       "Deep Learning") == OWNED
    assert match_level("Deep Learning: with Python", "Deep Learning with Python") == OWNED


def test_match_level_different_subtitles_are_possible_only():
    assert match_level("Python: The Complete Guide",
                       "Python: Data Analysis Basics") == POSSIBLE


def test_match_level_rejects_related_but_distinct_titles():
    assert match_level("Deep Learning", "Deep Learning with TensorFlow") is None
    assert match_level("Machine Learning", "Machine Learning Recipes") is None


def test_match_level_threshold_boundary():
    assert match_level("Deep Learning", "Deep Learming") == POSSIBLE


def test_match_level_containment_is_possible_only():
    assert match_level("Deep Learning", "Deep Learning 2") == POSSIBLE


def test_match_level_containment_measures_container():
    humble = "Machine Learning Complete Course with Scikit-Learn"
    manning = "Machine Learning Complete: Course with Scikit-Learn TensorFlow"
    assert match_level(humble, manning) == POSSIBLE


def test_match_level_imprint_parenthetical():
    assert normalize("Coding with AI (Morgan)") == "coding with ai"
    assert match_level("Coding with AI", "Coding with AI (Morgan)") == OWNED
    assert match_level("Coding with AI (Morgan)", "Coding with AI") == OWNED


def test_match_level_packt_video_label():
    # Packt's owned API titles video courses "... [Video]"; Humble omits it
    humble = "Ubuntu Server Mastery - Real-World Linux Admin Skills"
    assert normalize(humble + " [Video]") == normalize(humble)
    assert match_level(humble, humble + " [Video]") == OWNED
    assert match_level("Debian Server Mastery - Hands-On Linux Administration",
                       humble + " [Video]") is None


def test_match_level_spoken_vs_written_ordinals():
    assert match_level("AI Agents in Action, Second Edition",
                       "AI Agents in Action, 2nd Edition") == OWNED
    assert match_level("AI Agents in Action, Second Edition",
                       "AI Agents in Action") == OWNED
    assert match_level("AI Agents in Action",
                       "AI Agents in Action, Second Edition") == OWNED
    assert match_level("Fluent Python, Third Edition", "Fluent Python 3rd Ed") == POSSIBLE


@pytest.mark.parametrize("a, b", [
    ("Fluent Python, 2nd Edition", "Fluent Python, Third Edition"),
    ("Mastering Python - Second Edition", "Mastering Python - Third Edition"),
    ("Python Machine Learning (2nd Edition)", "Python Machine Learning (3rd Edition)"),
    ("Python Crash Course, 2023 Edition", "Python Crash Course, 2024 Edition"),
])
def test_match_level_different_editions_are_new_edition(a, b):
    assert match_level(a, b) == NEW_EDITION
    assert match_level(b, a) == NEW_EDITION


def test_match_level_edition_stated_on_one_side_is_owned():
    assert match_level("Grokking Algorithms",
                       "Grokking Algorithms, Second Edition") == OWNED


def test_library_match_levels_keeps_strongest_level():
    bundle = ["Deep Learning", "Fluent Python, 3rd Edition", "Learning From Data"]
    library = ["Deep Learming", "Deep Learning 2", "Deep Learning",
               "Fluent Pithon", "Fluent Python, 2nd Edition"]
    assert library_match_levels(bundle, library) == {
        "Deep Learning": OWNED,
        "Fluent Python, 3rd Edition": NEW_EDITION,
    }


def test_library_match_levels_empty_library():
    assert library_match_levels(["A", "B"], []) == {}


def test_read_library_file(tmp_path):
    path = tmp_path / "my_library.txt"
    path.write_text("Deep Learning\n\n  Fluent Python  \n\n", encoding="utf-8")
    assert read_library_file(path) == ["Deep Learning", "Fluent Python"]


def test_packt_api_titles_prefers_display_title_and_skips_junk():
    payload = {"data": [
        {"simplifiedProduct": {"title": "Ubuntu Server Mastery - Real-World "
                                        "Linux Admin Skills [Video]"},
         "productName": "Ubuntu Server Mastery - Real-World Linux Admin Skills"},
        {"productName": "Fallback Name"},
        {"simplifiedProduct": {}},
        "junk",
    ]}
    assert cli._packt_api_titles(payload) == [
        "Ubuntu Server Mastery - Real-World Linux Admin Skills [Video]",
        "Fallback Name",
    ]


def test_fetch_packt_owned_titles_via_api_pages_and_dedupes(monkeypatch):
    monkeypatch.setattr(cli, "PACKT_API_PAGE_SIZE", 3)

    class FakePage:
        def __init__(self):
            self.calls = []

        def evaluate(self, js, url):
            self.calls.append(url)
            if "offset=0" in url:
                return {"count": 4, "data": [
                    {"productName": "A"}, {"productName": "A"},
                    {"productName": "B"}]}
            return {"count": 4, "data": [{"productName": "C"}]}

    page = FakePage()
    assert cli._fetch_packt_owned_titles_via_api(page) == (["A", "B", "C"], True)
    assert len(page.calls) == 2


def test_fetch_packt_owned_titles_via_api_handles_server_page_cap():
    class FakePage:  # asked for 100 per page, the server sends at most 20
        def evaluate(self, js, url):
            offset = int(url.split("offset=")[1])
            return {"count": 50, "data": [{"productName": f"Book {i}"}
                                          for i in range(offset, min(offset + 20, 50))]}

    titles, complete = cli._fetch_packt_owned_titles_via_api(FakePage())
    assert titles == [f"Book {i}" for i in range(50)]
    assert complete


def test_fetch_packt_owned_titles_via_api_without_count_reads_to_empty_page():
    class FakePage:
        def evaluate(self, js, url):
            if "offset=0" in url:
                return {"data": [{"productName": "A"}, {"productName": "B"}]}
            return {"data": []}

    assert cli._fetch_packt_owned_titles_via_api(FakePage()) == (["A", "B"], True)


def test_fetch_packt_owned_titles_via_api_flags_shortfall():
    class FakePage:
        def evaluate(self, js, url):
            if "offset=0" in url:
                return {"count": 10, "data": [{"productName": "A"}]}
            return {"count": 10, "data": []}

    assert cli._fetch_packt_owned_titles_via_api(FakePage()) == (["A"], False)


def test_fetch_packt_owned_titles_via_api_shortfall_counts_items_not_titles():
    class FakePage:  # one item has no usable title, but nothing is missing
        def evaluate(self, js, url):
            return {"count": 2, "data": [{"productName": "A"}, {"productName": ""}]}

    assert cli._fetch_packt_owned_titles_via_api(FakePage()) == (["A"], True)


def test_fetch_packt_owned_titles_via_api_returns_none_when_evaluate_raises():
    class FakePage:
        def evaluate(self, js, url):
            raise cli.PlaywrightError("Execution context was destroyed")

    assert cli._fetch_packt_owned_titles_via_api(FakePage()) is None


def test_merge_titles_adds_only_missing_titles():
    assert cli._merge_titles(["Fluent Python", "Deep Learning"],
                             ["FLUENT PYTHON", "Grokking Algorithms"]) == [
        "Fluent Python", "Deep Learning", "Grokking Algorithms"]


def test_merge_titles_keeps_other_parenthesized_edition():
    assert cli._merge_titles(["Python Machine Learning (2nd Edition)"],
                             ["Python Machine Learning (3rd Edition)"]) == [
        "Python Machine Learning (2nd Edition)",
        "Python Machine Learning (3rd Edition)"]


def test_fetch_packt_owned_titles_via_api_keeps_parenthesized_editions():
    owned = ["Python Machine Learning (2nd Edition)",
             "Python Machine Learning (3rd Edition)"]

    class FakePage:
        def evaluate(self, js, url):
            return {"count": 2, "data": [{"productName": t} for t in owned]}

    assert cli._fetch_packt_owned_titles_via_api(FakePage()) == (owned, True)
    assert library_match_levels(["Python Machine Learning, 3rd Edition"],
                                owned) == {
        "Python Machine Learning, 3rd Edition": OWNED}


def test_fetch_packt_owned_titles_via_api_returns_none_on_error():
    class FakePage:
        def evaluate(self, js, url):
            return {"error": "HTTP 401"}

    assert cli._fetch_packt_owned_titles_via_api(FakePage()) is None


def test_group_added_orders_by_tier_and_keeps_ungrouped():
    cheap = "13 items for 18,60 €"
    full = "35 items for 55,79 €"
    tiers = [(13, cheap), (35, full)]
    tier_map = {"B": full, "A": cheap}
    grouped, ungrouped = group_added(["A", "B", "C"], tier_map, tiers)
    assert list(grouped) == [cheap, full]
    assert grouped[cheap] == ["A"]
    assert grouped[full] == ["B"]
    assert ungrouped == ["C"]


def test_publisher_class():
    assert publisher_class("Manning") == MANNING
    assert publisher_class("Manning Publications") == MANNING
    assert publisher_class("Packt") == PACKT
    assert publisher_class("Packt Publishing") == PACKT
    assert publisher_class("Zenva") == ZENVA
    assert publisher_class("Titan Books") == OTHER
    assert publisher_class("") == UNKNOWN
    assert publisher_class("   ") == UNKNOWN


def test_bundle_publisher_from_text():
    assert bundle_publisher_from_text(
        "Ultimate AI Agents and Applications Bundle by Manning") == "Manning"
    assert bundle_publisher_from_text("Level Up Your Linux Skills") == ""
    assert bundle_publisher_from_text("some-packt-books-bundle") == "Packt"
    assert bundle_publisher_from_text(
        "Humble Software Bundle: Learn Python with Zenva") == "Zenva"


def test_extract_item_publishers():
    blob = ('pre "bundleItems":['
            '{"title":"Deep Learning","publishers":[{"name":"Manning"}]},'
            '{"title":"Linux Basics","publishers":[{"name":"Packt"}]}] post')
    assert extract_item_publishers(blob) == {
        "Deep Learning": "Manning",
        "Linux Basics": "Packt",
    }


def test_extract_item_publishers_ignores_items_without_publisher():
    blob = '"bundleItems":[{"title":"A"},{"title":"B","publishers":[]}]'
    assert extract_item_publishers(blob) == {}


def test_build_publisher_map_prefers_item_then_bundle_level():
    items = {"Deep Learning": "Manning"}
    pm = build_publisher_map(["Deep Learning", "Other Book"], items, "Packt")
    assert pm["Deep Learning"] == "Manning"
    assert pm["Other Book"] == "Packt"
    pm2 = build_publisher_map(["X"], {}, "")
    assert pm2["X"] == ""


def test_check_ownership_routes_to_right_library():
    pm = {"A": "Manning", "B": "Packt", "C": "Titan Books"}
    owned, added, unverifiable, possible = check_ownership(
        ["A", "B", "C"], pm, {MANNING: ["A", "Z"], PACKT: ["B"]})
    assert owned == [("A", "Manning"), ("B", "Packt")]
    assert added == []
    assert unverifiable == [("C", "Titan Books")]
    assert possible == {}


def test_check_ownership_routes_zenva_courses_to_zenva_library():
    pm = {"Intro to SQL and Databases with MySQL": "Zenva",
          "Learn Rust Programming for Beginners": "Zenva",
          "Deep Learning": "Manning"}
    owned, added, unverifiable, _ = check_ownership(
        list(pm), pm,
        {ZENVA: ["Intro to SQL and Databases with MySQL", "Deep Learning"]})
    assert owned == [("Intro to SQL and Databases with MySQL", "Zenva")]
    assert added == [("Learn Rust Programming for Beginners", "Zenva")]
    # a Manning title is never checked against the Zenva library
    assert unverifiable == [("Deep Learning", "Manning library unavailable")]


def test_check_ownership_zenva_dash_variants_are_owned():
    title = "Intermediate SQL - Create and Alter Databases"
    owned, _, _, _ = check_ownership(
        [title], {title: "Zenva"},
        {ZENVA: ["Intermediate SQL \u2013 Create and Alter Databases"]})
    assert owned == [(title, "Zenva")]


def test_check_ownership_unknown_publisher_checked_against_both():
    pm = {"A": ""}
    owned, _, _, _ = check_ownership(["A"], pm, {MANNING: ["A"], PACKT: []})
    assert owned == [("A", "Manning")]
    owned, _, _, _ = check_ownership(["A"], pm, {MANNING: [], PACKT: ["A"]})
    assert owned == [("A", "Packt")]
    owned, _, _, _ = check_ownership(["A"], pm, {PACKT: [], ZENVA: ["A"]})
    assert owned == [("A", "Zenva")]
    owned, added, _, _ = check_ownership(["A"], pm, {MANNING: [], PACKT: []})
    assert owned == []
    assert added == [("A", "?")]


def test_check_ownership_unavailable_library_is_unverifiable():
    pm = {"A": "Packt", "B": "Manning"}
    owned, added, unverifiable, _ = check_ownership(
        ["A", "B", "C"], {**pm, "C": "Zenva"},
        {MANNING: None, PACKT: None, ZENVA: None})
    assert owned == []
    assert added == []
    assert unverifiable == [("A", "Packt library unavailable"),
                            ("B", "Manning library unavailable"),
                            ("C", "Zenva library unavailable")]
    # a library with no entry is unavailable too
    _, _, unverifiable, _ = check_ownership(["A", "C"], {"A": "Packt", "C": ""}, {})
    assert unverifiable == [("A", "Packt library unavailable"),
                            ("C", "publisher unknown")]


def test_check_ownership_partial_availability():
    pm = {"A": "Manning", "B": "Packt", "C": ""}
    owned, added, unverifiable, _ = check_ownership(
        ["A", "B", "C"], pm, {MANNING: ["A"], PACKT: None})
    assert owned == [("A", "Manning")]
    assert added == [("C", "?")]
    assert unverifiable == [("B", "Packt library unavailable")]


def test_check_ownership_fuzzy_match_is_possible():
    pm = {"Deep Learning": "Manning"}
    owned, added, _, possible = check_ownership(
        ["Deep Learning"], pm, {MANNING: ["Deep Learming"], PACKT: []})
    assert owned == []
    assert added == [("Deep Learning", "Manning")]
    assert possible == {"Deep Learning": POSSIBLE}


def test_check_ownership_other_edition_is_new_edition():
    title = "Fluent Python, 3rd Edition"
    owned, added, _, possible = check_ownership(
        [title], {title: ""},
        {MANNING: ["Fluent Pithon"], PACKT: ["Fluent Python, 2nd Edition"]})
    assert owned == []
    assert added == [(title, "?")]
    assert possible == {title: NEW_EDITION}


def test_dump_titles_writes_compared_titles(tmp_path):
    path = tmp_path / "titles.json"
    cli._dump_titles(path, "https://example.com/b", ["A", "B"], {"A": "Manning"},
                     {MANNING: ["Lib Ä"], PACKT: None})
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "bundle_url": "https://example.com/b",
        "bundle": [{"title": "A", "publisher": "Manning"},
                   {"title": "B", "publisher": ""}],
        "manning_library": ["Lib Ä"],
        "packt_library": None,
        "zenva_library": None,
    }


def test_dump_titles_unwritable_path_warns_instead_of_raising(tmp_path, capsys):
    path = tmp_path / "missing-dir" / "titles.json"
    cli._dump_titles(path, "https://example.com/b", ["A"], {}, {})
    assert not path.exists()
    assert "WARNING: could not write titles" in capsys.readouterr().out


def test_check_ownership_empty_library_is_available():
    pm = {"A": "Manning"}
    owned, added, unverifiable, _ = check_ownership(
        ["A"], pm, {MANNING: [], PACKT: None})
    assert owned == []
    assert added == [("A", "Manning")]
    assert unverifiable == []


def test_publisher_needs_ignores_unknown_publisher():
    pm = {"A": "Manning", "B": ""}
    assert publisher_needs(["A", "B"], pm) == {MANNING}
    pm = {"A": "Packt", "B": ""}
    assert publisher_needs(["A", "B"], pm) == {PACKT}
    pm = {"A": "Zenva", "B": "Titan Books"}
    assert publisher_needs(["A", "B"], pm) == {ZENVA}
    assert publisher_needs(["A"], {"A": ""}) == set()


def test_free_port_raises_when_range_is_full(monkeypatch):
    class BusySocket:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def bind(self, addr):
            raise OSError("port in use")

    monkeypatch.setattr(cli.socket, "socket", lambda: BusySocket())
    with pytest.raises(RuntimeError, match="no free CDP port"):
        cli._free_port(start=9333, tries=2)


def test_wait_past_cloudflare_ignores_short_localized_marker_in_body():
    class Page:
        def title(self):
            return "My library"

        def inner_text(self, selector):
            return "Deep Learning quasi-real-world examples"

    assert cli._wait_past_cloudflare(Page(), 1)


def test_wait_past_cloudflare_survives_transient_title_error():
    class Page:
        def title(self):
            raise RuntimeError("execution context was destroyed")

        def inner_text(self, selector):
            return "Deep Learning 2nd edition"

    assert cli._wait_past_cloudflare(Page(), 1)


def test_launch_cdp_browser_terminates_process_when_cdp_connect_fails(monkeypatch,
                                                                     tmp_path):
    class FakeProc:
        def __init__(self):
            self.terminated = False
            self.killed = False

        def poll(self):
            return 0 if self.terminated else None

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            return 0

        def kill(self):
            self.killed = True

    proc = None

    def fake_popen(*args, **kwargs):
        nonlocal proc
        proc = FakeProc()
        return proc

    class FakeChromium:
        executable_path = "chromium"

        def connect_over_cdp(self, url):
            raise RuntimeError("bad cdp handshake")

    class FakePW:
        chromium = FakeChromium()

    monkeypatch.setattr(cli, "_free_port", lambda start=9333, tries=10: 9999)
    monkeypatch.setattr(cli, "_cdp_port_ready", lambda port: True)
    monkeypatch.setattr(cli.subprocess, "Popen", fake_popen)

    with pytest.raises(RuntimeError, match="Chromium did not start"):
        cli._launch_cdp_browser(FakePW(), tmp_path / "browser-profile-packt")

    assert proc is not None
    assert proc.terminated


class FakeSitePage:
    """Minimal page for the sign-in flow: logged out, every page redirects
    to the sign-up form, as academy.zenva.com does."""
    REGISTER = "https://academy.zenva.com/wp-login.php?action=register"

    def __init__(self):
        self.logged_in = False
        self.visited = []
        self.url = "about:blank"

    def goto(self, url, wait_until=None):
        self.visited.append(url)
        login_form = url.startswith(cli.ZENVA_LOGIN_URL)
        self.url = url if self.logged_in or login_form else self.REGISTER

    def wait_for_timeout(self, ms):
        pass

    def title(self):
        return "Zenva Academy"

    def inner_text(self, selector):
        return ""

    def query_selector(self, selector):
        return None if self.logged_in else object()


def test_open_signed_in_shows_login_form_instead_of_redirect(monkeypatch):
    page = FakeSitePage()

    def log_in():
        page.logged_in = True
        return True

    monkeypatch.setattr(cli, "_wait_for_enter", log_in)
    assert cli._open_signed_in(page, "Zenva", cli.ZENVA_PURCHASED_URL,
                               cli.ZENVA_LOGIN_URL)
    assert page.visited == [cli.ZENVA_PURCHASED_URL, cli.ZENVA_LOGIN_URL,
                            cli.ZENVA_PURCHASED_URL]


def test_open_signed_in_gives_up_without_interactive_stdin(monkeypatch):
    monkeypatch.setattr(cli, "_wait_for_enter", lambda: False)
    page = FakeSitePage()
    assert not cli._open_signed_in(page, "Zenva", cli.ZENVA_PURCHASED_URL,
                                   cli.ZENVA_LOGIN_URL)


def test_open_signed_in_skips_login_when_already_signed_in():
    page = FakeSitePage()
    page.logged_in = True
    assert cli._open_signed_in(page, "Zenva", cli.ZENVA_PURCHASED_URL,
                               cli.ZENVA_LOGIN_URL)
    assert page.visited == [cli.ZENVA_PURCHASED_URL]


@pytest.mark.parametrize("logs_in, expected", [
    (True, ["Grokking Algorithms"]),
    (False, None),
])
def test_scrape_manning_library_waits_for_manual_login(monkeypatch, logs_in,
                                                       expected):
    class Page:
        url = "https://login.manning.com/login"

        def goto(self, url, wait_until=None):
            pass

        def wait_for_timeout(self, ms):
            pass

        def query_selector(self, selector):
            return None

        def eval_on_selector_all(self, selector, js):
            return ["Grokking Algorithms"]

    page = Page()

    def wait_for_enter():
        if logs_in:
            page.url = cli.MANNING_LOGIN_URL  # the dashboard, once signed in
        return logs_in

    monkeypatch.setattr(cli, "_wait_for_enter", wait_for_enter)
    assert cli.scrape_manning_library(page) == expected


@pytest.mark.parametrize("list_present, expected", [
    (True, ["Intro to SQL and Databases with MySQL",
            "Humble Bundle – Learn Python Development 2025 – Tier 3"]),
    (False, None),
])
def test_scrape_zenva_library_reads_course_cards(monkeypatch, list_present,
                                                 expected):
    class Page:
        def wait_for_selector(self, selector, state=None, timeout=None):
            assert selector == cli.ZENVA_COURSE_LIST
            if not list_present:
                raise cli.PlaywrightError("Timeout 15000ms exceeded")

        def eval_on_selector_all(self, selector, js):
            assert selector == cli.ZENVA_COURSE_TITLES
            return expected

    @cli.contextlib.contextmanager
    def fake_cdp_page(pw, profile_dir):
        assert profile_dir == cli.ZENVA_PROFILE_DIR
        yield Page()

    monkeypatch.setattr(cli, "_cdp_page", fake_cdp_page)
    monkeypatch.setattr(cli, "_open_signed_in", lambda *args: True)
    assert cli.scrape_zenva_library(pw=None) == expected
