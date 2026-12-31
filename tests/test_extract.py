from datetime import date

from app import extract


def test_explicit_2_plus_1_is_primary():
    assert extract.classify_layout("2+1 byt v Ružinove", "") == ("primary", "2+1")


def test_explicit_2_plus_kk_is_fallback():
    assert extract.classify_layout("Zariadený 2+kk byt", "") == ("fallback", "2+kk")


def test_1_plus_1_is_excluded():
    assert extract.classify_layout("1+1 byt", "")[0] == "excluded"


def test_three_rooms_from_count_is_primary():
    assert extract.classify_layout("Byt na prenájom", "", rooms=3) == ("primary", None)


def test_two_rooms_inferred_from_category_is_fallback():
    cls, _ = extract.classify_layout("Byt na prenájom", "", category="2 izbový byt")
    assert cls == "fallback"


def test_one_and_a_half_room_flat_is_fallback_not_five():
    assert extract.classify_layout("1,5-izbový byt v Petržalke", "") == ("fallback", "1,5-izb")


def test_two_kk_in_description_is_fallback():
    cls, raw = extract.classify_layout("Byt", "Ide o 2KK byt v Petržalke", rooms=2)
    assert (cls, raw) == ("fallback", "2+kk")


def test_garsonka_is_excluded():
    assert extract.classify_layout("Zariadená garzónka", "")[0] == "excluded"


def test_prefixed_garsonka_forms_are_excluded():
    # The \b anchor missed "dvojgarzónka"; a rooms=2/category hint must
    # not rescue a garsonka either.
    for title in (
        "dvojgarzónka", "dvojgarsonka", "Dvojgarsónka (47,99 m²)",
        "2-garsónka byt", "mini garzonka",
    ):
        assert extract.classify_layout(title, "")[0] == "excluded", title
    assert extract.classify_layout(
        "Prenajmem dvojgarzonku 30m2", "", category="2 izbovy byt"
    )[0] == "excluded"
    assert extract.classify_layout(
        "Zariadená garsónka", "garsonka 19m2"
    )[0] == "excluded"


def test_single_room_offers_are_excluded():
    for title, desc in (
        ("Prenájom nepriechodnej izby s balkónom pri Cityaréne", ""),
        ("Izba nepriechodna na prenajom", ""),
        ("t", "Prenájom nepriechodnej izby s balkónom"),
        ("t", "iba izba 350 € na osobu"),
        ("t", "Prenajíma sa izba v 3-izbovom byte"),
        ("Podnajom", "Izba pre jednu osobu v 4-izbovom byte. Nájomné 400 € na osobu"),
    ):
        assert extract.classify_layout(title, desc)[0] == "excluded", (title, desc)


def test_whole_flats_mentioning_nepriechodna_are_kept():
    # A non-through bedroom inside a whole flat is not a single room.
    assert extract.classify_layout(
        "2-izbový byt",
        "Dve nepriechodné izby, samostatná kuchyňa, balkón. Cena 350 € na osobu",
    )[0] == "fallback"
    assert extract.classify_layout(
        "2+1 byt v Ružinove",
        "Byt má nepriechodnú izbu 15 m² a obývačku 28 m².",
    )[0] == "primary"
    # Per-person pricing alone does not make a whole flat a room offer.
    assert extract.classify_layout(
        "2-izbový byt na prenájom – Bratislava, Petržalka",
        "Byt vhodný pre maximálne 4 osoby. Dispozícia: dve nepriechodné izby. "
        "Cena prenájmu: 350 € na osobu",
    )[0] == "fallback"
    # Plural "nepriechodne izby." opening a bullet line is a whole-flat
    # disposition, not a single room (real stored Rača listing).
    assert extract.classify_layout(
        "NA PRENÁJOM – 2-IZBOVÝ BYT S BALKÓNOM- KARPATSKÉ NÁMESTIE",
        "Ponúkame na prenájom 2-izbový byt v BA- Rača.\n* 2-izbový byt\n"
        "* nepriechodne izby.\nCena prenájmu: 790 € / mesiac",
    )[0] == "fallback"


def test_foreign_location_detection():
    # Suburb in the title, no Bratislava evidence -> foreign.
    assert extract.is_foreign_location("PRIESTRANNÝ 3 izbový byt Senec Sokolská", "")
    assert extract.is_foreign_location("3-Izbový byt na prenájom Pezinok 82m2", "")
    assert extract.is_foreign_location("2-izbový byt", "", city="Stupava")
    # Bratislava districts are Bratislava.
    assert not extract.is_foreign_location("2-izbový byt", "", city="Jarovce")
    assert not extract.is_foreign_location("2-izbový byt", "", city="Bratislava")
    # A Podunajské Biskupice flat titled "...smer Rovinka" is rescued
    # by Bratislava/district evidence in the description.
    assert not extract.is_foreign_location(
        "PRENÁJOM 2-IZBOVÉHO BYTU V NOVOSTAVBE SMER ROVINKA",
        "byt na Perličkovej ulici v Bratislave – Podunajských Biskupiciach",
    )
    # A Senec ad mentioning Bratislava only as a distance reference is
    # still foreign.
    assert extract.is_foreign_location(
        "3 izbový byt Senec",
        "Byt v centre Senca. Senec leží 25 km od hlavného mesta Bratislava.",
    )
    # No foreign town mentioned at all: unknown location, kept.
    assert not extract.is_foreign_location("2+1 byt v Ružinove", "Krásny byt.")


def test_one_and_a_half_dot_decimal_is_fallback():
    assert extract.classify_layout("1.5 izbový byt v Petržalke", "") == ("fallback", "1,5-izb")
    assert extract.classify_layout("1,5 izbový byt", "")[0] == "fallback"
    assert extract.classify_layout("1,5-izbová", "")[0] == "fallback"
    assert extract.classify_layout("1½-izbový byt", "")[0] == "fallback"


def test_two_and_a_half_is_primary():
    assert extract.classify_layout("2,5-izbový byt", "")[0] == "primary"


def test_two_room_casual_names_are_fallback():
    for title in (
        "2-izbový byt", "2 izbová", "2-izbová", "dvojizbový byt",
        "dvojizbová", "dvojizbovy", "2 izby", "Byt s dvoma izbami",
        "2 rooms flat", "two-bedroom apartment", "2-bedroom",
    ):
        assert extract.classify_layout(title, "")[0] == "fallback", title


def test_three_room_casual_names_are_primary():
    for title in (
        "3-izbový byt", "trojizbový", "3 izby", "Byt s troma izbami",
        "3 bedroom apartment", "three-bedroom flat", "Počet izieb: 3",
    ):
        assert extract.classify_layout(title, "")[0] == "primary", title


def test_four_and_five_room_casual_names_are_primary():
    for title in (
        "4-izbový byt", "štvor-izbový", "štylizbový", "4 izby",
        "five bedroom apartment", "5-izbový byt", "päťizbový byt",
    ):
        assert extract.classify_layout(title, "")[0] == "primary", title


def test_one_room_casual_names_are_excluded():
    for title in (
        "1-izbový byt", "jednoizbová", "one bedroom flat", "1 bedroom",
        "garsonka", "garzonka", "Zariadená garsónka", "studio flat",
    ):
        assert extract.classify_layout(title, "")[0] == "excluded", title


def test_kk_without_plus():
    assert extract.classify_layout("2kk byt v Ružinove", "") == ("fallback", "2+kk")
    assert extract.classify_layout("3 kk byt", "")[0] == "primary"
    assert extract.classify_layout("1kk byt", "")[0] == "excluded"


def test_slash_floor_numbers_are_not_layouts():
    # "6/6" is a floor, not a 6+6 layout; likewise date ranges.
    assert extract.classify_layout("2-izbový byt, poschodie 6/6", "") == ("fallback", "2 rooms")
    assert extract.classify_layout("Byt voľný 2-4/2027", "")[0] == "unknown"


def test_czech_pokojovy_forms():
    assert extract.classify_layout("dvoupokojový byt", "")[0] == "fallback"
    assert extract.classify_layout("třipokojový byt", "")[0] == "primary"
    assert extract.classify_layout("jednopokojový byt", "")[0] == "excluded"


def test_singular_room_mention_is_not_flat_size():
    # "jedna izba s posteľou" inside a 3-room flat's disposition.
    desc = "DISPOZÍCIA: obývačka 29 m², izba 15 m², izba 11 m². Jedna izba s posteľou."
    assert extract.classify_layout("Na prenájom 3 izbový byt", desc)[0] == "primary"
    assert extract.classify_layout("Byt na prenájom", "Byt s dvoma izbami")[0] == "fallback"


def test_explicit_plus_layout_overrides_room_count():
    assert extract.classify_layout("2+1 byt", "", rooms=2) == ("primary", "2+1")
    assert extract.classify_layout("1+kk byt", "", rooms=2)[0] == "excluded"


def test_furnished_detection():
    assert extract.detect_furnished("Zariadený byt", "") is True
    assert extract.detect_furnished("Kompletne zariadený 2-izbový byt", "") is True
    assert extract.detect_furnished("Nezariadený byt", "") is False
    assert extract.detect_furnished("Byt po rekonštrukcii", "") is None


def test_availability_immediate():
    assert extract.detect_availability("Byt voľný ihneď", "")[:2] == (None, True)


def test_availability_numeric_date():
    assert extract.detect_availability("", "Byt je voľný od 1. 2. 2027.") == (
        "2027-02-01",
        False,
        False,
    )


def test_availability_month_name():
    assert extract.detect_availability("", "Voľný od februára", today=date(2026, 12, 29))[0] == "2027-02-01"


def test_availability_unknown():
    assert extract.detect_availability("Byt", "Krásny byt.")[2] is True


def test_total_price_from_spolu():
    total, services = extract.detect_total_price(657.4, "Nájom je 657,4€ mesačne\n+energie a internet 192,6€ .\nSpolu 850€")
    assert total == 850
    assert services is None


def test_total_price_from_services_addon():
    total, services = extract.detect_total_price(700, "Nájom 700 € + služby 120 €")
    assert total == 820
    assert services == 120


def test_total_price_unknown_when_not_stated():
    assert extract.detect_total_price(700, "Krásny byt v Ružinove") == (None, None)


def test_total_price_thousands_with_space():
    assert extract.detect_total_price(850, "Spolu 1 100 € mesačne")[0] == 1100


def test_total_price_vratane_energii_before_keyword():
    assert extract.detect_total_price(980, "Cena prenájmu je 980 €/mesiac vrátane energií.")[0] == 980


def test_total_price_celkova_mesacna_cena():
    assert extract.detect_total_price(730, "Celková mesačná cena s parkovacím miestom a elektrinou: 810 €")[0] == 810


def test_services_amount_before_word():
    assert extract.detect_total_price(730, "Cena: 730 € nájom + 170 € energie mesačne") == (900, 170)


def test_services_zalohova_na_energie():
    assert extract.detect_total_price(550, "Nájomné 550 € + záloha na energie 300 €")[0] == 850


def test_availability_bare_ihned():
    assert extract.detect_availability("Byt je k dispozícii ihneď.", "")[:2] == (None, True)


def test_district_raca_genitive():
    assert extract.detect_district("Byt v Rači", "") == "Rača"


def test_district_from_bracket_form():
    assert extract.detect_district("Byt, Bratislava-Ružinov", "") == "Ružinov"


def test_district_from_text():
    assert extract.detect_district("Byt v Petržalke", "Krásny byt.") == "Petržalka"


def test_parse_sk_number():
    assert extract.parse_sk_number("657,4") == 657.4
    assert extract.parse_sk_number("1 000") == 1000
    assert extract.parse_sk_number("1.000") == 1000
    assert extract.parse_sk_number("850") == 850


def test_detect_area_from_vymera():
    assert extract.detect_area("Výmera: 79,48 m2") == 79.48
    assert extract.detect_area("Rozloha 52 m² vrátane balkóna") == 52


def test_detect_area_unknown():
    assert extract.detect_area("Krásny byt.") is None


def test_detect_price_prefers_rent_keyword():
    assert extract.detect_price_from_text("Depozit 900 €. Nájom: 850 € mesačne") == 850
    assert extract.detect_price_from_text("Cena: 700 € / mesiac + služby 150 €") == 700
    assert extract.detect_price_from_text("Zaujímavá ponuka, kontaktujte nás!") is None


def test_amenities():
    assert extract.detect_amenities("Byt s balkónom a výťahom, parkovanie vo dvore") == {
        "balcony": True,
        "elevator": True,
        "parking": True,
    }
