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
