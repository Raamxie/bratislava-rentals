from app.dedupe import (
    dedupe_listings,
    drop_duplicates_against,
    normalize_title,
    prune_stored_duplicates,
)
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


def test_same_unitedclassifieds_id_across_nehnutelnosti_and_reality():
    # Both sites share one catalogue: the same Ju… id is the same ad
    # even when a parser drifts on price/area/title.
    neh = make("nehnutelnosti", "JulrF6hBMFJ", "Prenájom 2-izbový byt, Karlova Ves", 680, 38)
    reality = make("reality", "JulrF6hBMFJ", "Prenájom 2-izbový byt, Karlova Ves", 690, 40)
    assert dedupe_listings([neh, reality]) == [neh]
    assert drop_duplicates_against([reality], [neh]) == []


def test_same_id_on_other_source_pairs_is_not_a_duplicate():
    # The shared-id rule is only for the nehnutelnosti/reality pair;
    # bazos ids are unrelated (see pipeline: same bare id, other source).
    bazos = make("bazos", "123", "2-izbový byt v Ružinove", 700, 50)
    reality = make("reality", "123", "3-izbový byt v Petržalke", 700, 50)
    assert len(dedupe_listings([bazos, reality])) == 2


def test_shared_photo_at_same_price_is_a_duplicate():
    # Same Facebook photo, different post ids and signed query strings.
    photo = "938590083_30117973824462733_4241287774285650256_n.jpg"
    a = Listing(id="111", source="facebook_group", title="2-izbový byt v Karlovej Vsi",
                url="https://example.test/111", price=640, area=54,
                image_url=f"https://scontent.fbts8-1.fna.fbcdn.net/v/t39.30808-6/{photo}?oh=AAA&oe=111")
    b = Listing(id="222", source="facebook_group", title="2-izbový byt v Karlovej Vsi",
                url="https://example.test/222", price=640, area=54,
                image_url=f"https://scontent.fbts7-1.fna.fbcdn.net/v/t39.30808-6/{photo}?oh=BBB&oe=222")
    assert dedupe_listings([a, b]) == [a]
    assert drop_duplicates_against([b], [a]) == []


def test_placeholder_photo_is_not_an_identity():
    # Distinct bazos flats all carry the empty.gif placeholder.
    a = make("bazos", "1", "2-izbový byt v Senci", 760)
    b = make("bazos", "2", "2 a 1/2-izbový byt na Sadovej ulici", 990)
    a.image_url = b.image_url = "https://www.bazos.sk/obrazky/empty.gif"
    assert len(dedupe_listings([a, b])) == 2


def test_identical_title_area_relaxed_only_with_same_total_price():
    # Same flat: bazos counts the loggia (55 m²), reality usable area (50 m²).
    bazos = make("bazos", "198224519", "Exkluzívne| Klimatizovaný 2i byt s loggiou pri Kuchajde", 560, 55)
    reality = make("reality", "Ju_F0UdnjRw", "Exkluzívne| Klimatizovaný 2i byt s loggiou pri Kuchajde", 560, 50)
    bazos.total_price = reality.total_price = 800
    assert dedupe_listings([bazos, reality]) == [bazos]
    # Without the all-in price corroboration the area gap still blocks it.
    bazos.total_price = reality.total_price = None
    assert len(dedupe_listings([bazos, reality])) == 2


def test_strict_mode_keeps_generic_marketplace_titles():
    # Templated Marketplace titles + same price, but different flats.
    a = make("facebook_marketplace", "1", "1 spálňa 1 kúpeľňa Byt/obytný dom", 550)
    b = make("facebook_marketplace", "2", "1 spálňa 1 kúpeľňa Byt/obytný dom", 550)
    a.image_url = "https://scontent.fbts7-1.fna.fbcdn.net/v/t39.84726-6/896897566_1371767618182796_3248448939939924480_n.jpg?oh=AAA"
    b.image_url = "https://scontent.fbts7-1.fna.fbcdn.net/v/t39.84726-6/796944480_1840638044038658_1882767828133300237_n.jpg?oh=BBB"
    assert len(dedupe_listings([a, b], strict=True)) == 2
    assert drop_duplicates_against([b], [a], strict=True) == [b]
    # Same post cross-posted to another group: corroborated by district.
    stored = make("facebook_group", "111", "🏡 Hľadáme spoľahlivých nájomníkov do nášho 2-izbového bytu v Karlovej Vsi", 640, 54)
    stored.district = "Karlova Ves"
    duplicate = make("facebook_group", "222", "🏡 Hľadáme spoľahlivých nájomníkov do nášho 2-izbového bytu v Karlovej Vsi", 640, 54)
    duplicate.district = "Karlova Ves"
    assert drop_duplicates_against([duplicate], [stored], strict=True) == []


def test_facebook_vs_facebook_is_strict_even_without_strict_flag():
    # The pipeline prunes the whole store without strict=True, yet
    # templated Marketplace titles must still not collapse distinct
    # flats (different photos, no area/district/description evidence).
    a = make("facebook_marketplace", "1", "1 spálňa 1 kúpeľňa Byt/obytný dom", 550)
    b = make("facebook_marketplace", "2", "1 spálňa 1 kúpeľňa Byt/obytný dom", 550)
    a.image_url = "https://scontent.fbts7-1.fna.fbcdn.net/v/t39.84726-6/896897566_1371767618182796_3248448939939924480_n.jpg?oh=AAA"
    b.image_url = "https://scontent.fbts7-1.fna.fbcdn.net/v/t39.84726-6/796944480_1840638044038658_1882767828133300237_n.jpg?oh=BBB"
    assert len(dedupe_listings([a, b])) == 2
    assert drop_duplicates_against([b], [a]) == [b]
    # Corroborated by district (same address in the title): duplicate.
    a.district = b.district = "Dúbravka"
    assert drop_duplicates_against([b], [a]) == []


def test_strict_mode_corrobates_on_long_description():
    text = ("Dobrý deň, prenajmem svoj zariadený 3-izbový byt v centre Bratislavy. "
            "Byt je voľný ihneď. Bez realitky a provízie.")
    a = make("facebook_group", "111", text, 980)
    b = make("facebook_group", "222", text, 980)
    a.description = b.description = text
    assert drop_duplicates_against([b], [a], strict=True) == []


def test_topreality_numeric_and_slug_copies_dedupe_by_fields():
    # Fallback for stores written before slug canonicalization: the
    # legacy numeric copy and the Next.js slug copy of the same ad
    # still dedupe on price + title + area.
    title = "PRENÁJOM | Priestranný 2-izbový byt s balkónom – Fialová"
    legacy = make("topreality", "9445519", title, 800, 59)
    slug = make("topreality", "prenajom-priestranny-2-izbovy-byt-fialova", title, 800, 59)
    assert dedupe_listings([legacy, slug]) == [legacy]
    assert dedupe_listings([slug, legacy]) == [slug]


def test_topreality_copies_with_different_price_basis_do_not_dedupe_by_fields():
    # Legacy base price vs Next.js all-in price breaks the price gate;
    # this is why the slug id (same key), not field dedupe, is the
    # reliable identity across generations.
    title = "PRENÁJOM | Priestranný 2-izbový byt s balkónom – Fialová"
    legacy = make("topreality", "9445519", title, 800, 59)
    slug = make("topreality", "prenajom-priestranny-2-izbovy-byt-fialova", title, 990, 59)
    assert len(dedupe_listings([legacy, slug])) == 2


def test_same_key_refresh_is_kept_even_when_price_changed():
    stored = make("topreality", "prenajom-byt-fialova", "PRENÁJOM byt Fialová", 800, 59)
    refresh = make("topreality", "prenajom-byt-fialova", "PRENÁJOM byt Fialová", 990, 59)
    assert drop_duplicates_against([refresh], [stored]) == [refresh]


def test_prune_stored_duplicates_same_key_reports_no_dropped_keys():
    # After slug migration, two stored copies can share a key. The
    # earliest must be kept and the key must NOT be reported dropped,
    # or merge_listings would prune the surviving copy too.
    early = make("topreality", "prenajom-byt-fialova", "PRENÁJOM byt Fialová", 800, 59)
    late = make("topreality", "prenajom-byt-fialova", "PRENÁJOM byt Fialová", 800, 59)
    early.first_seen = "2027-01-02T08:41:36+00:00"
    late.first_seen = "2027-01-02T08:45:40+00:00"
    kept, dropped = prune_stored_duplicates([late, early])
    assert kept == [early]
    assert dropped == []


def test_prune_stored_duplicates_keeps_earliest_first_seen():
    early = make("nehnutelnosti", "JuD3vDEWOu3", "PRENÁJOM PEKNÉHO 2 IZBOVÉHO BYTU V NOVOSTAVBE RNDZ V RAČI", 700, 52)
    late = make("nehnutelnosti", "Ju_FnYPrnRY", "PRENÁJOM PEKNÉHO 2 IZBOVÉHO BYTU V NOVOSTAVBE RNDZ V RAČI", 700, 52)
    early.first_seen = late.first_seen = None
    early.first_seen = "2026-12-29T04:53:39+00:00"
    late.first_seen = "2026-12-29T17:59:55+00:00"
    kept, dropped = prune_stored_duplicates([late, early])
    assert kept == [early]
    assert dropped == ["nehnutelnosti:Ju_FnYPrnRY"]
