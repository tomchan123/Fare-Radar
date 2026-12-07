from app.airports import search_airports
from app.domain import AIRPORTS


def test_lookup_prioritises_code_city_and_combined_place_names():
    assert search_airports("  Mel ")[0].code == "MEL"
    assert search_airports("Melbourne")[0].code == "MEL"
    assert search_airports("London Heathrow")[0].code == "LHR"
    assert search_airports("hong kong")[0].city == "Hong Kong"


def test_lookup_is_accent_insensitive_and_only_returns_watch_airports():
    assert search_airports("Zürich") == search_airports("Zurich")
    common = search_airports("airport")
    assert len(common) == 8
    assert all(row.code in AIRPORTS for row in common)
    assert not search_airports("a")
    assert not search_airports("xxxxxxxxx")
