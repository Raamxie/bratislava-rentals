import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from fb_capture_item import (  # noqa: E402
    find_nodes_by_id,
    find_string_matches,
    parse_embedded_json_objects,
    parse_json_bodies,
)


def test_parse_json_bodies_skips_bad_lines():
    objects = parse_json_bodies(['{"a": 1}\nnot json\n{"b": 2}', "", '{"c": 3}'])
    assert objects == [{"a": 1}, {"b": 2}, {"c": 3}]


def test_find_nodes_by_id_matches_str_and_int():
    node = {"data": [{"id": 123, "location": {"city": "Trnava"}}, {"id": "999"}]}
    assert find_nodes_by_id(node, "123") == [
        {"id": 123, "location": {"city": "Trnava"}}
    ]
    assert find_nodes_by_id(node, "456") == []


def test_find_string_matches_reports_paths():
    node = {"location": {"reverse_geocode": {"city": "Trnava", "state": "TA"}},
            "title": "Byt, Vladimíra Clementisa"}
    hits = find_string_matches(node)
    assert ("$.location.reverse_geocode.city", "Trnava") in hits
    assert ("$.title", "Byt, Vladimíra Clementisa") in hits
    assert len(hits) == 2


def test_parse_embedded_json_objects():
    html = ('<html><body><script type="application/json">{"id": "1"}</script>'
            '<script type="application/json">broken</script></body></html>')
    assert parse_embedded_json_objects(html) == [{"id": "1"}]
