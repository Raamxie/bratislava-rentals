from app.dedupe import dedupe_listings, normalize_title
from app.models import Listing


def make(source: str, id_: str, title: str, price: float, area: float | None = None) -> Listing:
    return Listing(id=id_, source=source, title=title, url=f"https://example.test/{id_}", price=price, area=area)


def test_normalize_title_strips_diacritics():
    assert normalize_title("Prenájom 3-izbového bytu – Karlova Ves!") == "prenajom 3 izboveho bytu karlova ves"


def test_same_flat_on_both_sites_dedupes_keeping_first():
    neh = make("nehnutelnosti", "JuCFYbiEQZn", "Na prenájom 3-izbový byt s loggiou – Devínsky Dvor", 850, 80)
    baz = make("bazos", "198797199", "Na prenájom 3-izbový byt s loggiou – Devínsky Dvor", 850, 80)
    assert dedupe_listings([neh, baz]) == [neh]
    assert dedupe_listings([baz, neh]) == [baz]


def test_different_price_is_not_a_duplicate():
    a = make("nehnutelnosti", "a1", "2+1 byt v Ružinove", 900, 65)
    b = make("bazos", "b1", "2+1 byt v Ružinove", 950, 65)
    assert len(dedupe_listings([a, b])) == 2


def test_different_area_is_not_a_duplicate():
    a = make("nehnutelnosti", "a1", "3-izbový byt s loggiou", 850, 80)
    b = make("bazos", "b1", "3-izbový byt s loggiou", 850, 55)
    assert len(dedupe_listings([a, b])) == 2


def test_same_key_dedupes():
    a = make("bazos", "123", "2-izbový byt", 700, 50)
    b = make("bazos", "123", "2-izbový byt (duplikát)", 700, 50)
    assert dedupe_listings([a, b]) == [a]
