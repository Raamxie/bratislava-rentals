from app.dedupe import dedupe_listings, drop_duplicates_against, normalize_title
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


def test_truncated_bazos_card_title_dedupes():
    # Real cross-post: the bazos card title is cut off mid-word, so the
    # full SequenceMatcher ratio (~0.71) falls below the 0.90 gate, but
    # the short title is a long prefix of the nehnutelnosti title.
    neh = make(
        "nehnutelnosti", "Ju7vaTtkKsX",
        "Okamžite voľný !!!! BYT na Krátkodobý nájom zatiaľ na 1 Mesiac!!!! "
        "Príde vám návšteve? Najlacnejšie riešenie!!!!", 740, 60,
    )
    baz = make(
        "bazos", "198944665",
        "Okamžite voľný   BYT na Krátkodobý nájom zatiaľ na 1 Mes", 740, 60,
    )
    assert dedupe_listings([neh, baz]) == [neh]
    assert dedupe_listings([baz, neh]) == [baz]


def test_short_prefix_alone_is_not_a_duplicate():
    a = make("nehnutelnosti", "a1", "2+1 byt v Ružinove", 900, 65)
    b = make("bazos", "b1", "2+1 byt v Ružinove pri Starom Meste", 900, 65)
    assert len(dedupe_listings([a, b])) == 2


def test_drop_duplicates_against_stored_listing():
    stored = make("nehnutelnosti", "Ju7vaTtkKsX",
                  "Okamžite voľný BYT na Krátkodobý nájom zatiaľ na 1 Mesiac "
                  "Príde vám návšteve? Najlacnejšie riešenie", 740, 60)
    duplicate = make("bazos", "198944665",
                     "Okamžite voľný BYT na Krátkodobý nájom zatiaľ na 1 Mes",
                     740, 60)
    same_key_refresh = make("nehnutelnosti", "Ju7vaTtkKsX",
                            "Okamžite voľný BYT na Krátkodobý nájom", 740, 60)
    different_flat = make("bazos", "999", "Prenájom 3-izbový byt", 740, 60)
    assert drop_duplicates_against(
        [duplicate, same_key_refresh, different_flat], [stored]
    ) == [same_key_refresh, different_flat]
    assert drop_duplicates_against([duplicate], []) == [duplicate]
