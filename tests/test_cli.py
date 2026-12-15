import pytest

import check_humblebundle_vs_manning.cli as cli
from check_humblebundle_vs_manning.cli import (
    MANNING,
    MATCH_THRESHOLD,
    OTHER,
    PACKT,
    STRICT_THRESHOLD,
    UNKNOWN,
    base_title,
    build_publisher_map,
    bundle_publisher_from_text,
    check_ownership,
    diff_bundle,
    diff_bundle_both_thresholds,
    extract_item_publishers,
    group_added,
    normalize,
    publisher_class,
    publisher_needs,
    read_library_file,
    titles_match,
)


def test_normalize_keeps_language_characters():
    assert normalize("C++ in Depth") == "c++ in depth"
    assert normalize("C# in Depth") == "c# in depth"
    assert not titles_match("C++ in Depth", "C# in Depth", STRICT_THRESHOLD)


def test_normalize_strips_punctuation_and_edition_suffixes():
    assert normalize("Fluent Python, 2nd Edition!") == "fluent python 2 edition"
    assert normalize("Fluent Python, 2 Edition") == "fluent python 2 edition"


def test_base_title_drops_subtitle():
    assert base_title("Learning Python: The Fine Art of Programming") == "learning python"


def test_titles_match_exact_and_base():
    assert titles_match("Fluent Python", "Fluent Python")
    assert titles_match("Fluent Python: 2nd Edition", "Fluent Python")
    assert titles_match("FLUENT PYTHON", "fluent python")


def test_titles_match_rejects_related_but_distinct_titles():
    assert not titles_match("Deep Learning", "Deep Learning with TensorFlow")
    assert not titles_match("Machine Learning", "Machine Learning Recipes")


def test_titles_match_threshold_boundary():
    assert titles_match("Deep Learning", "Deep Learming", MATCH_THRESHOLD)
    assert not titles_match("Deep Learning", "Deep Learming", STRICT_THRESHOLD)


def test_titles_match_substring_coverage():
    assert titles_match("Deep Learning", "Deep Learning 2", STRICT_THRESHOLD)


def test_titles_match_substring_coverage_measures_container():
    humble = "Machine Learning Complete Course with Scikit-Learn"
    manning = "Machine Learning Complete: Course with Scikit-Learn TensorFlow"
    assert titles_match(humble, manning, STRICT_THRESHOLD)


def test_titles_match_imprint_parenthetical():
    assert normalize("Coding with AI (Morgan)") == "coding with ai"
    assert titles_match("Coding with AI", "Coding with AI (Morgan)",
                        STRICT_THRESHOLD)
    assert titles_match("Coding with AI (Morgan)", "Coding with AI",
                        STRICT_THRESHOLD)


def test_titles_match_spoken_vs_written_ordinals():
    assert titles_match("AI Agents in Action, Second Edition",
                        "AI Agents in Action, 2nd Edition", STRICT_THRESHOLD)
    assert titles_match("AI Agents in Action, Second Edition",
                        "AI Agents in Action", STRICT_THRESHOLD)
    assert titles_match("AI Agents in Action",
                        "AI Agents in Action, Second Edition", STRICT_THRESHOLD)
    assert titles_match("Fluent Python, Third Edition", "Fluent Python 3rd Ed")


def test_diff_bundle_fuzzy_vs_strict():
    bundle = ["Deep Learning", "Learning From Data"]
    library = ["Deep Learming"]
    owned_fuzzy, added_fuzzy = diff_bundle(bundle, library, MATCH_THRESHOLD)
    owned_strict, added_strict = diff_bundle(bundle, library, STRICT_THRESHOLD)
    assert owned_fuzzy == ["Deep Learning"]
    assert added_fuzzy == ["Learning From Data"]
    assert owned_strict == []
    assert added_strict == bundle


def test_diff_bundle_empty_library():
    owned, added = diff_bundle(["A", "B"], [], MATCH_THRESHOLD)
    assert owned == []
    assert added == ["A", "B"]


def test_read_library_file(tmp_path):
    path = tmp_path / "my_library.txt"
    path.write_text("Deep Learning\n\n  Fluent Python  \n\n", encoding="utf-8")
    assert read_library_file(path) == ["Deep Learning", "Fluent Python"]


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
    assert publisher_class("Titan Books") == OTHER
    assert publisher_class("") == UNKNOWN
    assert publisher_class("   ") == UNKNOWN


def test_bundle_publisher_from_text():
    assert bundle_publisher_from_text(
        "Ultimate AI Agents and Applications Bundle by Manning") == "Manning"
    assert bundle_publisher_from_text("Level Up Your Linux Skills") == ""
    assert bundle_publisher_from_text("some-packt-books-bundle") == "Packt"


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
        ["A", "B", "C"], pm, ["A", "Z"], ["B"])
    assert owned == [("A", "Manning"), ("B", "Packt")]
    assert added == []
    assert unverifiable == [("C", "Titan Books")]
    assert possible == set()


def test_check_ownership_unknown_publisher_checked_against_both():
    pm = {"A": ""}
    owned, _, _, _ = check_ownership(["A"], pm, ["A"], [])
    assert owned == [("A", "Manning")]
    owned, _, _, _ = check_ownership(["A"], pm, [], ["A"])
    assert owned == [("A", "Packt")]
    owned, added, _, _ = check_ownership(["A"], pm, [], [])
    assert owned == []
    assert added == [("A", "?")]


def test_check_ownership_unavailable_library_is_unverifiable():
    pm = {"A": "Packt", "B": "Manning"}
    owned, added, unverifiable, _ = check_ownership(["A", "B"], pm, None, None)
    assert owned == []
    assert added == []
    assert unverifiable == [("A", "Packt library unavailable"),
                            ("B", "Manning library unavailable")]


def test_check_ownership_partial_availability():
    pm = {"A": "Manning", "B": "Packt", "C": ""}
    owned, added, unverifiable, _ = check_ownership(["A", "B", "C"], pm, ["A"], None)
    assert owned == [("A", "Manning")]
    assert added == [("C", "?")]
    assert unverifiable == [("B", "Packt library unavailable")]


def test_check_ownership_fuzzy_match_is_possible():
    pm = {"Deep Learning": "Manning"}
    owned, added, _, possible = check_ownership(
        ["Deep Learning"], pm, ["Deep Learming"], [])
    assert owned == []
    assert added == [("Deep Learning", "Manning")]
    assert possible == {"Deep Learning"}


def test_check_ownership_empty_library_is_available():
    pm = {"A": "Manning"}
    owned, added, unverifiable, _ = check_ownership(["A"], pm, [], None)
    assert owned == []
    assert added == [("A", "Manning")]
    assert unverifiable == []


def test_publisher_needs_ignores_unknown_publisher():
    pm = {"A": "Manning", "B": ""}
    assert publisher_needs(["A", "B"], pm) == (True, False)
    pm = {"A": "Packt", "B": ""}
    assert publisher_needs(["A", "B"], pm) == (False, True)
    assert publisher_needs(["A"], {"A": ""}) == (False, False)


def test_diff_bundle_both_thresholds_matches_split_thresholds():
    bundle = ["Deep Learning", "Learning From Data"]
    library = ["Deep Learming"]

    assert diff_bundle_both_thresholds(bundle, library) == (
        diff_bundle(bundle, library, MATCH_THRESHOLD)[0],
        diff_bundle(bundle, library, STRICT_THRESHOLD)[0],
    )


def test_diff_bundle_both_thresholds_strict_substring_match():
    owned_fuzzy, owned_strict = diff_bundle_both_thresholds(
        ["Deep Learning"], ["Deep Learning 2"])
    assert owned_fuzzy == ["Deep Learning"]
    assert owned_strict == ["Deep Learning"]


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


def test_launch_packt_browser_terminates_process_when_cdp_connect_fails(monkeypatch,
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

    monkeypatch.setattr(cli, "PACKT_PROFILE_DIR",
                        tmp_path / "browser-profile-packt")
    monkeypatch.setattr(cli, "_free_port", lambda start=9333, tries=10: 9999)
    monkeypatch.setattr(cli, "_cdp_port_ready", lambda port: True)
    monkeypatch.setattr(cli.subprocess, "Popen", fake_popen)

    with pytest.raises(RuntimeError, match="Chromium did not start"):
        cli._launch_packt_browser(FakePW())

    assert proc is not None
    assert proc.terminated
