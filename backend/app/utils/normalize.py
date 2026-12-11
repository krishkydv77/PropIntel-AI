"""Address / currency / unit / vocabulary normalization used by ingestion, matching and conflict detection."""
import re
import unicodedata
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from rapidfuzz import fuzz

_SUFFIX = {"street": "st", "str": "st", "road": "rd", "avenue": "ave", "av": "ave", "apartment": "apt", "apartments": "apt",
           "flat": "apt", "floor": "fl", "boulevard": "blvd", "lane": "ln", "drive": "dr", "tower": "twr", "towers": "twr",
           "building": "bldg", "sector": "sec", "number": "no", "nagar": "nagar", "residency": "residency", "cross": "cross"}
_ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9", "x": "10"}
_ROMAN_CONTEXT = {"phase", "sector", "block", "stage", "unit", "tower", "wing"}


def clean_text(value) -> str:
    if value is None:
        return ""
    v = unicodedata.normalize("NFKC", str(value)).lower().strip()
    v = re.sub(r"[^a-z0-9 ]+", " ", v)
    return re.sub(r"\s+", " ", v).strip()


def canonical_address(address) -> str:
    words = clean_text(address).split()
    out = []
    for i, w in enumerate(words):
        if w in _ROMAN and i > 0 and words[i - 1] in _ROMAN_CONTEXT:
            out.append(_ROMAN[w])
        else:
            out.append(_SUFFIX.get(w, w))
    return " ".join(out)


def number_tokens(canon: str) -> frozenset:
    return frozenset(re.findall(r"\d+", canon))


def address_similarity(a, b) -> float:
    ca, cb = canonical_address(a), canonical_address(b)
    if not ca or not cb:
        return 0.0
    return fuzz.token_set_ratio(ca, cb) / 100.0


def property_key(address, city="") -> str:
    return f"{canonical_address(address)}|{clean_text(city)}"[:300]


# ---- currency -----------------------------------------------------------------------------------------------
_CURRENCY_SYMBOLS = {"₹": "INR", "rs": "INR", "inr": "INR", "$": "USD", "usd": "USD", "€": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP", "aed": "AED"}
FX_TO_INR = {"INR": 1.0, "USD": 83.0, "EUR": 90.0, "GBP": 105.0, "AED": 22.6}  # static, configurable reference table


def parse_money(value, default_currency="INR"):
    """'₹25,000' / 'Rs. 25k' / 'INR 1,20,000' / '1.2 lakh' / '25000/-' / 25000 -> (Decimal, currency). Raises ValueError if not numeric."""
    if value is None or (isinstance(value, float) and value != value):
        raise ValueError("empty")
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value)), default_currency
    s = str(value).strip().lower()
    cur = default_currency
    for sym in ("₹", "$", "€", "£"):
        if sym in s:
            cur = _CURRENCY_SYMBOLS[sym]
            s = s.replace(sym, " ")
    m = re.search(r"(?<![a-z])(rs|inr|usd|eur|gbp|aed)\b\.?", s)
    if m:
        cur = _CURRENCY_SYMBOLS[m.group(1)]
        s = s[:m.start()] + " " + s[m.end():]
    s = re.sub(r"(per month|/month|/mo|pm|p\.m\.)\s*$", "", s.strip()).replace(",", "").replace("/-", "").strip(" .-:")
    mult = Decimal(1)
    m = re.search(r"\s*(k|lakhs|lakh|lacs|lac|cr|crore|mn|m)$", s)
    if m:
        mult = {"k": Decimal(1000), "lakh": Decimal(100000), "lakhs": Decimal(100000), "lac": Decimal(100000), "lacs": Decimal(100000),
                "cr": Decimal(10000000), "crore": Decimal(10000000), "m": Decimal(1000000), "mn": Decimal(1000000)}[m.group(1)]
        s = s[: m.start()].strip()
    try:
        return Decimal(s) * mult, cur
    except InvalidOperation as e:
        raise ValueError(f"not a valid amount: {value!r}") from e


def to_base_currency(amount: Decimal, currency: str, base="INR") -> Decimal:
    if currency == base:
        return amount
    return (amount * Decimal(str(FX_TO_INR[currency])) / Decimal(str(FX_TO_INR[base]))).quantize(Decimal("0.01"))


# ---- area ---------------------------------------------------------------------------------------------------
_AREA_FACTORS = {"sqft": 1.0, "sq ft": 1.0, "sft": 1.0, "square feet": 1.0, "sqm": 10.7639, "sq m": 10.7639, "m2": 10.7639,
                 "sq yd": 9.0, "sqyd": 9.0, "gaj": 9.0, "acre": 43560.0, "sqmt": 10.7639}


def parse_area_sqft(value, unit_hint: str | None = None) -> float:
    if value is None or (isinstance(value, float) and value != value):
        raise ValueError("empty")
    if isinstance(value, (int, float)):
        num, unit = float(value), (unit_hint or "sqft")
    else:
        s = str(value).lower().replace(",", "").replace(".", ".").strip()
        m = re.match(r"^([0-9]*\.?[0-9]+)\s*([a-z. ²2]*)$", s)
        if not m:
            raise ValueError(f"not a valid area: {value!r}")
        num, unit = float(m.group(1)), (m.group(2).strip(" .") or unit_hint or "sqft")
        unit = unit.replace("sq.", "sq").replace("²", "2").replace("sq. ft", "sq ft")
    factor = _AREA_FACTORS.get(unit.replace(".", "").strip())
    if factor is None:
        raise ValueError(f"unknown area unit {unit!r}")
    return round(num * factor, 2)


# ---- vocabularies / owners / dates ---------------------------------------------------------------------------
_OCC = {"occupied": "occupied", "leased": "occupied", "let": "occupied", "rented": "occupied", "vacant": "vacant",
        "empty": "vacant", "available": "vacant", "unoccupied": "vacant", "partial": "partially_occupied",
        "partially occupied": "partially_occupied"}
_TYPE = {"apartment": "apartment", "flat": "apartment", "condo": "apartment", "villa": "villa", "house": "villa",
         "office": "office", "commercial": "commercial", "warehouse": "warehouse", "industrial": "industrial",
         "residential": "residential", "retail": "retail", "shop": "retail", "land": "land", "plot": "land"}


def normalize_occupancy(v):
    k = clean_text(v)
    return _OCC.get(k, k or None)


def normalize_type(v):
    k = clean_text(v)
    return _TYPE.get(k, k or None)


def normalize_owner(v) -> str:
    s = clean_text(v)
    for a, b in (("pvt", "private"), ("ltd", "limited"), ("llp", "llp"), ("co", "company"), ("inc", "incorporated")):
        s = re.sub(rf"\b{a}\b", b, s)
    return re.sub(r"\s+", " ", s).strip()


def parse_datetime(v) -> datetime | None:
    """Returns naive UTC datetime or None for empty. Raises ValueError for non-empty unparseable input."""
    if v is None or (isinstance(v, float) and v != v) or str(v).strip() in ("", "nan", "NaT", "None"):
        return None
    if isinstance(v, datetime):
        dt = v
    else:
        s = str(v).strip()
        dt = None
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            for f in ("%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y", "%d %B %Y", "%B %d, %Y", "%d %b %Y", "%Y/%m/%d", "%b %d, %Y"):
                try:
                    dt = datetime.strptime(s, f)
                    break
                except ValueError:
                    continue
        if dt is None:
            raise ValueError(f"not a valid date: {v!r}")
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt
