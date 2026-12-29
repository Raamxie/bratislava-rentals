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

    if re.search(r"\bgar[sz][oó]n|štúdio|studio", full, re.IGNORECASE):
        return "excluded", None
    # A single room in a shared flat ("room only", "izba len") is not
    # a flat of its own, even if the house has several beds.
    if re.search(r"\broom only\b|\bizba\s+(?:len|iba)\b", full, re.IGNORECASE):
        return "excluded", None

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
