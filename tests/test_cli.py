from check_humblebundle_vs_manning.cli import (
    MATCH_THRESHOLD,
    STRICT_THRESHOLD,
    base_title,
    diff_bundle,
    group_added,
    normalize,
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
