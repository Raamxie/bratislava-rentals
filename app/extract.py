"""Slovak-text heuristics.

The nehnutelnosti.sk search results expose price/area/rooms/photo in
JSON-LD, but layout (2+1 vs 2+kk), furnished status, utilities, district
and availability date only appear in the free-text title/description.
These helpers extract what they can and return None/unknown when unsure
rather than guessing.
"""

from __future__ import annotations

import re
from datetime import date

DISTRICTS: tuple[str, ...] = (
    "Podunajské Biskupice",
    "Devínska Nová Ves",
    "Staré Mesto",
    "Nové Mesto",
    "Karlova Ves",
    "Dúbravka",
    "Rača",
    "Petržalka",
    "Ružinov",
    "Lamač",
    "Vajnory",
    "Jarovce",
    "Rusovce",
    "Devín",
    "Čunovo",
    "Záhorská Bystrica",
    "Most pri Bratislave",
)

_MONTHS_SK: dict[str, int] = {
    "januára": 1, "január": 1, "jan": 1,
    "februára": 2, "február": 2, "feb": 2,
    "marca": 3, "marec": 3, "mar": 3,
    "apríla": 4, "apríl": 4, "apr": 4,
    "mája": 5, "máj": 5,
    "júna": 6, "jún": 6,
    "júla": 7, "júl": 7,
    "augusta": 8, "august": 8, "aug": 8,
    "septembra": 9, "september": 9, "sep": 9,
    "oktobra": 10, "október": 10, "okt": 10,
    "novembra": 11, "november": 11, "nov": 11,
    "decembra": 12, "december": 12, "dec": 12,
}

# Plus only: a slash would match floor numbers ("6/6", "8/16") and
# date ranges ("2-4/2027"), which are far more common than "2/1" layouts.
_LAYOUT_RE = re.compile(r"(\d)\s*\+\s*(kk|\d)", re.IGNORECASE)
# "2kk" / "3 kk" / "1KK" written without the plus sign.
_KK_RE = re.compile(r"\b(\d)\s*kk\b", re.IGNORECASE)
_IMMEDIATE_RE = re.compile(
    r"\b(?:ihneď|okamžite|ihned|okamzite)\b",
    re.IGNORECASE,
)
# "Hľadám byt / izbu / garzónku ..." and English equivalents — offers
# *looking for tenants* ("hľadáme nájomníkov") do not match.
_SEEKER_RE = re.compile(
    r"\b(h[ľl]ad[áa]m|h[ľl]ad[áa]me|looking\s+for|searching\s+for)\b"
    r"[^.\n]{0,40}?"
    r"\b(byt|izb[uy]|izba|garz[óo]n|pren[áa]jom|najom|flat|apartment|room|studio)\b",
    re.IGNORECASE,
)


def is_seeker_post(text: str) -> bool:
    """True for "I'm looking for a flat" ads — not offers."""

    return bool(_SEEKER_RE.search(text or ""))


# Towns outside Bratislava proper: suburbs on the bazos 25 km radius
# (humkreis=25) and in the BL region, plus other Slovak towns and the
# cross-border neighbours. Bratislava's own administrative districts
# (DISTRICTS) are NOT here. Used for the city gate only — a mention in
# free text is rescued by strong Bratislava evidence (see
# is_foreign_location), because e.g. a Podunajské Biskupice flat can
# be titled "...smer Rovinka".
NON_BRATISLAVA_TOWNS: tuple[str, ...] = (
    "Nové Mesto nad Váhom",
    "Banská Bystrica",
    "Spišská Nová Ves",
    "Ivanka pri Dunaji",
    "Dunajská Streda",
    "Dolný Kubín",
    "Košice",
    "Žilina",
    "Nitra",
    "Trnava",
    "Prešov",
    "Poprad",
    "Trenčín",
    "Piešťany",
    "Komárno",
    "Levice",
    "Šaľa",
    "Nové Zámky",
    "Brezno",
    "Zvolen",
    "Hlohovec",
    "Čadca",
    "Michalovce",
    "Humenné",
    "Kežmarok",
    "Levoča",
    "Bardejov",
    "Lučenec",
    "Púchov",
    "Partizánske",
    "Ružomberok",
    "Prievidza",
    "Topoľčany",
    "Bytča",
    "Senec",
    "Pezinok",
    "Stupava",
    "Malacky",
    "Miloslavov",
    "Rovinka",
    "Vinosady",
    "Šenkvice",
    "Galanta",
    "Bernolákovo",
    "Šamorín",
    "Dunajská Lužná",
    "Kittsee",
    "Győr",
    "Györ",
    "Wiedeň",
    "Budapešť",
)


def _town_pattern(towns: tuple[str, ...]) -> str:
    parts = []
    for town in towns:
        pattern = re.escape(town).replace(r"\ ", r"\s+")
        parts.append(rf"{pattern}\w*")
    return rf"\b(?:{'|'.join(parts)})\b"


_NON_BRATISLAVA_RE = re.compile(_town_pattern(NON_BRATISLAVA_TOWNS), re.IGNORECASE)


def is_bratislava_city(city: str | None) -> bool:
    """True when a structured location value is Bratislava or one of
    its administrative districts (Jarovce, Rusovce, Devín, ...)."""

    if not city or not str(city).strip():
        return False
    cleaned = re.sub(r"^Reality\s+", "", str(city).strip(), flags=re.IGNORECASE)
    first = re.split(r"[-–]", cleaned)[0].strip().lower()
    if first == "bratislava":
        return True
    for district in DISTRICTS:
        stem = district[:-1] if len(district) > 3 else district
        if first == district.lower() or first.startswith(stem.lower()):
            return True
    return False


def _has_bratislava_evidence(title: str, full: str) -> bool:
    """Strong Bratislava location evidence in free text.

    A bare "Bratislava" in the description is not enough (suburb ads
    often say "25 km od Bratislavy"); require a district name, a
    "Bratislava – <district>" form, a "v Bratislave" location phrase,
    or a bare Bratislava word in the title itself.
    """

    if re.search(r"\bBratislava\b", title or "", re.IGNORECASE):
        return True
    if re.search(r"\bBratislav\w*\s*[-–]", full, re.IGNORECASE):
        return True
    if re.search(r"\bv\s+Bratislav\w*\b", full, re.IGNORECASE):
        return True
    for district in DISTRICTS:
        stem = re.escape(district[:-1]) if len(district) > 3 else re.escape(district)
        if re.search(rf"\b{stem}\w*", full, re.IGNORECASE):
            return True
    return False


def is_foreign_location(
    title: str,
    description: str = "",
    *,
    city: str | None = None,
) -> bool:
    """True when the listing is for a town other than Bratislava.

    A structured ``city`` (bazos location element, reality address,
    Marketplace geocode) wins over free text. Without one, a foreign
    town mentioned in title/description counts unless strong
    Bratislava evidence rescues it. No foreign town mentioned at all
    means "unknown location", which is kept.
    """

    if city and str(city).strip():
        return not is_bratislava_city(city)
    full = f"{title or ''}\n{description or ''}"
    if not _NON_BRATISLAVA_RE.search(full):
        return False
    return not _has_bratislava_evidence(title or "", full)


def is_single_room_offer(title: str, description: str = "") -> bool:
    """True when the rental object is a single room, not a whole flat.

    Keyed on offer language: accusative "izbu/izbovku" as the rental
    object, a room as the title's head noun ("Prenájom nepriechodnej
    izby...", "Izba nepriechodna na prenajom"), "iba/len izba",
    "room only", spolubývanie, or "izba pre jednu osobu". A whole
    flat that merely *mentions* a nepriechodná bedroom, a living
    room ("obývaciu izbu"), or a disposition ("Dve nepriechodné
    izby") is not a single-room offer. Per-person pricing alone is
    NOT a signal: whole flats are sometimes quoted per person.
    """

    title = title or ""
    full = f"{title}\n{description or ''}"
    if re.search(r"\bspolubýv\w*", full, re.IGNORECASE):
        return True
    if re.search(
        r"\biba\s+izb\w*|\blen\s+izb\w*|\bizb\w*\s+(?:iba|len)\b",
        full,
        re.IGNORECASE,
    ):
        return True
    if re.search(
        r"\broom\s+only\b|\bsingle\s+room\b|\bonly\s+one\s+room\b"
        r"|\broom\s+for\s+rent\b|\brent(?:ing)?\s+a\s+room\b",
        full,
        re.IGNORECASE,
    ):
        return True
    if re.search(
        r"\bizb\w*\s+pre\s+jednu?\s+osobu\b|\bizb\w*\s+na\s+jednu\s+osobu\b",
        full,
        re.IGNORECASE,
    ):
        return True
    # Offer verb + singular room noun anywhere, e.g. "Prenajíma sa izba
    # v 3-izbovom byte" or "Prenájom izby". The singular-only form
    # keeps "3-izbový byt" / "izbami" (plural disposition) out.
    if re.search(
        r"(?:pren[áa]j\w*\s+sa|na\s+pren[áa]jom|pren[áa]jom|pon[úu]kame?\s+na\s+pren[áa]jom)"
        r"\s+(?:jednej\s+|jednu\s+|jedna\s+)?"
        r"(?:nepriechodn\w*\s+|priechodn\w*\s+)?izb[ayu]\b",
        full,
        re.IGNORECASE,
    ):
        return True
    # A nepriechodná izba as the offering, in a line that opens with it
    # or immediately follows an offer verb — but not a singular bedroom
    # mentioned inside a whole flat's disposition ("nepriechodná izba
    # 15 m²", "...dve nepriechodné izby. Cena prenájmu: ..."). Only
    # text *before* the match counts as an offer verb; a price phrase
    # after the mention must not rescue/exclude a whole flat.
    # Singular adjective forms only: "izby" is ambiguous (genitive
    # singular "nepriechodnej izby" vs. nominative plural
    # "nepriechodné izby"), so a bare \bnepriechodn\w*\s+izb[ayu]\b
    # would exclude whole flats whose bullet disposition opens a
    # line with "nepriechodne izby."
    for match in re.finditer(
        r"\bnepriechodn[áaúu]?\s+izb[au]\b|\bnepriechodnej\s+izby\b"
        r"|\bizb[au]\s+nepriechodn[áaúu]?",
        full,
        re.IGNORECASE,
    ):
        line_prefix = full[full.rfind("\n", 0, match.start()) + 1 : match.start()]
        prefix = full[max(0, match.start() - 25) : match.start()]
        if not line_prefix.strip(" \t-–—•▪*") or re.search(
            r"pren[áa]j|pon[úu]k", prefix, re.IGNORECASE
        ):
            return True
    # Room as the title's head noun, e.g. "Prenájom nepriechodnej izby",
    # "Izba nepriechodna na prenajom", "Nepriechodná izba na prenájom",
    # "Jedna izba ...". Start-anchored so a whole-flat title that merely
    # mentions a nepriechodná izba is not excluded.
    if re.search(
        r"^\s*izb[ayu]\b"
        r"|^\s*(?:pren[áa]jom|na\s+pren[áa]jom|pon[úu]kam|pon[úu]kame)\s+"
        r"(?:jednej\s+)?(?:nepriechodn\w*\s+|priechodn\w*\s+)?izb[ayu]\b"
        r"|^\s*(?:nepriechodn\w*|priechodn\w*)\s+izb[ayu]\b"
        r"|^\s*(?:jedna|jednu)\s+izb[ayu]\b",
        title,
        re.IGNORECASE,
    ):
        return True
    # Accusative "izbu/izbovku" as the rental object. "obývaciu izbu"
    # (living room) and "samostatnú izbu" (a bedroom in a whole flat's
    # disposition) are not offers, and a bare "izbu" with no offer
    # context is ambiguous — require an offer verb nearby or a title hit.
    for match in re.finditer(r"\b(izbu|izbovku)\b", full, re.IGNORECASE):
        prefix = full[: match.start()]
        if re.search(r"(?:obývaci\w*|obývack\w*|samostatn\w*)\s*$", prefix, re.IGNORECASE):
            continue
        if match.start() < len(title) or re.search(
            r"pon[úu]k|pren[áa]j|na\s+pren[áa]jom|hľad[áa]|izb\w*\s+v\b",
            prefix[-45:],
            re.IGNORECASE,
        ):
            return True
    return False


# "voľný od 1. 2. 2027" / "nástup od 15. 1. 2027" / "od 01.02.2027"
_DATE_RE = re.compile(
    r"(?:voľn[ýa]\s+od|nástup\s+(?:je\s+)?od|možn[ýy]\s+nástup\s+od|"
    r"od\s+(?=\d{1,2}\s*\.))\s*(\d{1,2})\s*\.?\s*(\d{1,2})\s*\.?\s*(20\d{2})",
    re.IGNORECASE,
)
_MONTH_NAME_RE = re.compile(
    r"(?:voľný\s+od|nástup\s+(?:je\s+)?od|od\s+)(janu[áa]ra?|febru[áa]ra?|"
    r"marca?|apr[íi]la?|m[áa]ja?|j[úu]na?|j[úu]la?|augusta?|septembra?|"
    r"okt[óo]bra?|novembra?|decembra?)",
    re.IGNORECASE,
)


def parse_sk_number(text: str) -> float | None:
    """Parse Slovak numbers: '657,4' -> 657.4, '1 000' -> 1000, '1.000' -> 1000."""

    text = text.strip().replace("\xa0", " ").replace(" ", "")
    if not text:
        return None
    try:
        if "," in text:
            text = text.replace(".", "").replace(",", ".")
        elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", text):
            text = text.replace(".", "")
        return float(text)
    except ValueError:
        return None


def _lower_with_ascii(text: str) -> str:
    return text.lower()


def classify_layout(
    title: str,
    description: str,
    rooms: int | None = None,
    category: str | None = None,
) -> tuple[str, str | None]:
    """Return (layout_class, layout_raw).

    Classes: primary (2+1, 3+1, 3+kk, or >=3 rooms), fallback (2+kk,
    2 rooms, 1,5-izb), excluded (1+1, 1+kk, garsonka, 1 room),
    unknown (kept, flagged). Recognises casual Slovak names such as
    "1,5-izbový", "1.5 izbový", "dvojizbová", "štvor-izbový",
    "s dvoma izbami", plus English ("two-bedroom") and Czech
    ("dvoupokojový") forms.
    """

    name_text = title or ""
    full = f"{name_text}\n{description or ''}"

    # Exclusions first: a garsonka (including prefixed forms such as
    # "dvojgarzónka" / "2-garsónka") or a single-room offer must not be
    # rescued by a room-count or X+Y mention in the same text. The
    # garsonka match is unanchored so prefixed forms are caught.
    if is_single_room_offer(name_text, description):
        return "excluded", None
    if re.search(r"gar[sz][oó]n", full, re.IGNORECASE) or re.search(
        r"\bštúdio\b|\bstudio\b", full, re.IGNORECASE
    ):
        return "excluded", None

    match = _LAYOUT_RE.search(name_text) or _LAYOUT_RE.search(full)
    if match:
        first, second = int(match.group(1)), match.group(2).lower()
        raw = f"{first}+{second}"
        if first == 1:
            return "excluded", raw
        if first == 2 and second == "kk":
            return "fallback", raw
        return "primary", raw

    match = _KK_RE.search(name_text) or _KK_RE.search(full)
    if match:
        first = int(match.group(1))
        if first == 1:
            return "excluded", "1+kk"
        if first == 2:
            return "fallback", "2+kk"
        return "primary", f"{first}+kk"

    inferred = rooms
    if inferred is None:
        inferred = _infer_rooms_from_text(full, category)
    if inferred is not None:
        if inferred >= 3:
            return "primary", None
        if inferred > 2:
            # e.g. 2,5-izbový: more than two rooms, treat as primary.
            return "primary", f"{inferred:g}".replace(".", ",") + "-izb"
        if inferred == 2:
            # A plain two-room flat (1+1 or 2+kk style): two rooms, one of
            # which doubles as living space. Fallback, per the agreed plan.
            return "fallback", "2 rooms"
        if inferred > 1:
            return "fallback", f"{inferred:g}".replace(".", ",") + "-izb"
        if inferred <= 1:
            return "excluded", None
    return "unknown", None


def _infer_rooms_from_text(text: str, category: str | None) -> float | None:
    haystack = f"{text}\n{category or ''}"
    # Decimal forms first ("1,5-izbový", "1.5 izbový", "1½-izb", "2,5-izbový"):
    # otherwise the trailing "5" would match a five-room pattern.
    if re.search(r"\b1\s*½\s*[-–]?\s*(?:izb|pokoj)", haystack, re.IGNORECASE):
        return 1.5
    match = re.search(r"\b(\d)\s*[.,]\s*5\s*[-–]?\s*(?:izb|pokoj)", haystack, re.IGNORECASE)
    if match:
        return int(match.group(1)) + 0.5
    if re.search(r"\bjeden\s+a\s+pol\b", haystack, re.IGNORECASE):
        return 1.5

    # Word-number stems, hyphen/space tolerant and diacritic tolerant:
    # "dvojizbový", "dvoj-izbová", "dvojizbovy", "trojizbový", "štvor-izbový",
    # "štylizbový", "päťizbový", "jednoizbová", Czech "dvoupokojový".
    word_forms: list[tuple[str, float]] = [
        (r"p[äaěe][ťt]i?\s*[-–]?\s*izb", 5),
        (r"[čc]ty[řr]\s*[-–]?\s*(?:izb|pokoj)", 4),
        (r"[šs]tv[oó]r\s*[-–]?\s*(?:izb|pokoj)", 4),
        (r"[šs]tyr\s*[-–]?\s*(?:izb|pokoj)", 4),
        (r"[šs]tyl\s*[-–]?\s*izb", 4),
        (r"troj\s*[-–]?\s*(?:izb|pokoj)", 3),
        (r"t[řr]i\s*[-–]?\s*pokoj", 3),
        (r"dvoj\s*[-–]?\s*(?:izb|pokoj)", 2),
        (r"dvou\s*[-–]?\s*(?:izb|pokoj)", 2),
        (r"jedno?\s*[-–]?\s*(?:izb|pokoj)", 1),
    ]
    for pattern, value in word_forms:
        if re.search(pattern, haystack, re.IGNORECASE):
            return value

    # Plural only ("s dvoma izbami" / "tri izby"): singular mentions such
    # as "jedna izba s posteľou" describe one room inside a larger flat,
    # not the flat's size.
    spoken: list[tuple[str, float]] = [
        (r"\bpiat[ie]\w*\s+(?:izbami|izby|izbám)", 5),
        (r"\b[šs]t[yi]r\w*\s+(?:izbami|izby|izbám)", 4),
        (r"\b(tri|tromi|troma|troch)\s+(?:izbami|izby|izbám)", 3),
        (r"\b(dve|dvoma|dvoch)\s+(?:izbami|izby|izbám)", 2),
        (r"\bjedn[ai]\w*\s+(?:izbami|izby|izbám)", 1),
    ]
    for pattern, value in spoken:
        if re.search(pattern, haystack, re.IGNORECASE):
            return value

    # English: "two-bedroom", "3 bedroom apartment", "2 rooms", "1 bed".
    english_words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
    for word, value in english_words.items():
        if re.search(rf"\b{word}\s*[-–]?\s*(?:bedrooms?|beds?|rooms?)\b", haystack, re.IGNORECASE):
            return float(value)

    # Reverse order: "počet izieb: 3" / "izieb: 2".
    match = re.search(r"\b(?:izb\w*|izieb|pokoj\w*)\s*[:=]\s*(\d)", haystack, re.IGNORECASE)
    if match:
        return float(int(match.group(1)))

    for number, value in ((6, 6.0), (5, 5.0), (4, 4.0), (3, 3.0), (2, 2.0), (1, 1.0)):
        # "3-izbový", "3 izbový", "3 izby", "3 izieb", "3-pokojový",
        # "3i byt", "3 iz byt", "3 rooms", "3-bed flat".
        if re.search(
            rf"\b{number}\s*[-–]?\s*(?:izb\w*|pokoj\w*|iz\b|i\b|rooms?|beds?)",
            haystack,
            re.IGNORECASE,
        ):
            return value
    return None


def detect_furnished(title: str, description: str) -> bool | None:
    full = f"{title}\n{description or ''}"
    if re.search(r"\bnezariaden|bez\s+zariadenia|nezariaden[ýé]", full, re.IGNORECASE):
        return False
    if re.search(r"\bzariaden", full, re.IGNORECASE):
        return True
    return None


def detect_district(title: str, description: str) -> str | None:
    full = f"{title}\n{description or ''}"
    # Prefer an explicit "Bratislava-<District>" form.
    match = re.search(r"Bratislava\s*[-–]\s*([A-ZÁ-Ž][\wÁ-Ž\- ]*?)(?:,|\s+okres|\s*$)", full)
    if match:
        candidate = match.group(1).strip()
        for district in DISTRICTS:
            if candidate.lower().startswith(district.lower().split()[0].lower()):
                return district
        return candidate
    for district in DISTRICTS:
        # Match the stem too: "Petržalka" also appears as "Petržalke",
        # "Ružinov" as "Ružinove", etc.
        stem = re.escape(district[:-1]) if len(district) > 3 else re.escape(district)
        if re.search(rf"\b{stem}\w*", full, re.IGNORECASE):
            return district
    return None


def detect_availability(
    title: str,
    description: str,
    today: date | None = None,
) -> tuple[str | None, bool, bool]:
    """Return (available_from ISO date or None, immediately, unknown).

    'Unknown' is True when no availability signal was found at all.
    """

    today = today or date.today()
    full = f"{title}\n{description or ''}"
    if _IMMEDIATE_RE.search(full):
        return None, True, False
    match = _DATE_RE.search(full)
    if match:
        day, month, year = (int(match.group(i)) for i in (1, 2, 3))
        try:
            return date(year, month, day).isoformat(), False, False
        except ValueError:
            pass
    match = _MONTH_NAME_RE.search(full)
    if match:
        month = _MONTHS_SK.get(match.group(1).lower().rstrip("."), None)
        if month is not None:
            year = today.year if month >= today.month else today.year + 1
            return date(year, month, 1).isoformat(), False, False
    return None, False, True


def detect_total_price(price: float | None, description: str) -> tuple[float | None, float | None]:
    """Return (total_price, services_amount) from text, or (None, None).

    Looks for 'spolu 850€' style totals and '+ služby 120€' style
    add-ons. Guarded so a stray number is not mistaken for a total.
    """

    if price is None:
        return None, None
    text = description or ""
    # Slovak amounts: 657,4 / 1 100 / 1.100 / 850
    amount = r"((?:\d{1,3}(?:[ .]\d{3})?|\d{2,4})(?:[.,]\d{1,2})?)"

    def _accept_total(raw: str) -> tuple[float, None] | None:
        total = parse_sk_number(raw)
        if total is not None and price <= total <= price * 1.6 and total <= 2500:
            return total, None
        return None

    total_match = re.search(
        rf"(?:spolu|celkom|celková\s+(?:mesačná\s+)?cena|mesačná\s+cena|"
        rf"vrátane\s+energií|vrátane\s+všetkého|vrátane\s+všetko|"
        rf"aj\s+s\s+energiami(?:\s+a\s+\w+)?)[^\d€]{{0,60}}?{amount}\s*€",
        text,
        re.IGNORECASE,
    )
    if not total_match:
        total_match = re.search(
            rf"{amount}\s*€\s*(?:spolu|celkom)", text, re.IGNORECASE
        )
    if not total_match:
        # "Cena prenájmu je 980 €/mesiac vrátane energií." (amount before keyword)
        total_match = re.search(
            rf"{amount}\s*€[^\n]{{0,30}}?vrátane\s+energií", text, re.IGNORECASE
        )
    if total_match:
        accepted = _accept_total(total_match.group(1))
        if accepted is not None:
            return accepted

    services_patterns = [
        # "+ energie a internet 192,6 €" / "+ záloha na energie 300 €"
        rf"(?:\+|plus)\s*(?:záloha\s+na\s+)?(?:služby|energie(?:\s+a\s+\w+)?|internet)[^\d€]{{0,25}}?{amount}\s*€",
        # "730 € nájom + 170 € energie" / "850 € + 235 € energie"
        rf"\+\s*{amount}\s*€\s*(?:energie|služby|záloha)",
    ]
    for pattern in services_patterns:
        services_match = re.search(pattern, text, re.IGNORECASE)
        if services_match:
            services = parse_sk_number(services_match.group(1))
            if services is not None and 0 < services <= price:
                return round(price + services, 2), services
    return None, None


def detect_area(description: str) -> float | None:
    """Extract usable area in m² from free text (bazos snippets, Facebook posts)."""

    text = description or ""
    for pattern in (
        r"(?:výmera|rozloha|plocha|úžitková\s+plocha)[^0-9]{0,25}?((?:\d{1,3}(?:[ .]\d{3})?|\d{2,4})(?:[.,]\d{1,2})?)\s*m[²2]",
        r"((?:\d{2,3})(?:[.,]\d{1,2})?)\s*m[²2]",
    ):
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            value = parse_sk_number(match.group(1))
            if value is not None and 15 <= value <= 300:
                return value
    return None


def detect_price_from_text(text: str, max_price: float = 1000.0) -> float | None:
    """Find a plausible monthly rent in free text (Facebook posts).

    Prefers an amount near a rent keyword (nájom/nájom/cena/prenájom),
    then any € amount in a plausible rent range. Returns None if unsure.
    """

    text = text or ""
    candidates: list[tuple[int, float]] = []
    for match in re.finditer(
        r"((?:\d{1,3}(?:[ .]\d{3})?|\d{2,4})(?:[.,]\d{1,2})?)\s*€",
        text,
    ):
        value = parse_sk_number(match.group(1))
        if value is not None and 150 <= value <= max_price:
            context = text[max(0, match.start() - 40): match.start()].lower()
            score = 2 if re.search(r"nájom|najom|cena|prenájom|prenajom|mesačne|mesacne", context) else 0
            candidates.append((score, value))
    if not candidates:
        return None
    candidates.sort(key=lambda item: -item[0])
    return candidates[0][1]


def detect_amenities(description: str) -> dict[str, bool]:
    text = description or ""
    # Stem matching: "balkón" -> "balkónom", "výťah" -> "výťahom", ...
    return {
        "balcony": bool(re.search(r"\b(balkón|lodž|teras|loggia)", text, re.IGNORECASE)),
        "elevator": bool(re.search(r"\b(výťah|vytah)", text, re.IGNORECASE)),
        "parking": bool(re.search(r"\b(parkov|garáž|garaz)", text, re.IGNORECASE)),
    }
