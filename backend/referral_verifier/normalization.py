"""Conservative, explicit normalization for the synthetic prototype."""

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation


class UnrecognizedValue(ValueError):
    """A documented representation cannot be normalized safely."""


MEDICATION_ALIASES = {
    "acetaminophen": "acetaminophen", "paracetamol": "acetaminophen", "apap": "acetaminophen",
}
FREQUENCIES = {
    "qd": "daily", "once daily": "daily", "daily": "daily", "every day": "daily",
    "bid": "twice daily", "2 times daily": "twice daily", "twice daily": "twice daily",
    "tid": "three times daily", "3 times daily": "three times daily",
    "three times daily": "three times daily", "qid": "four times daily",
    "four times daily": "four times daily", "qhs": "nightly", "nightly": "nightly",
    "at bedtime": "nightly", "prn": "as needed", "as needed": "as needed",
    "once": "once",
}
ROUTES = {
    "po": "oral", "oral": "oral", "by mouth": "oral",
    "iv": "intravenous", "intravenous": "intravenous",
    "im": "intramuscular", "intramuscular": "intramuscular",
    "subcutaneous": "subcutaneous", "sq": "subcutaneous",
    "topical": "topical", "inhaled": "inhaled",
}
FORMULATIONS = {
    "tab": "tablet", "tabs": "tablet", "tablets": "tablet", "cap": "capsule",
    "caps": "capsule", "capsules": "capsule", "er": "extended release",
    "xr": "extended release", "ir": "immediate release",
    "extended release tablet": "extended release tablet",
}
TERMS = {
    "closed fracture of the left ankle": "closed left ankle fracture",
    "front wheeled walker": "front-wheeled walker",
    "rolling walker": "wheeled walker",
    "a gait belt": "gait belt",
    "on hold": "held", "stopped": "discontinued",
}
# Base units are mg, mL, L/min, and counts. Dimensions are kept distinct.
UNITS = {
    "kg": ("mass", Decimal("1000000")), "g": ("mass", Decimal("1000")),
    "mg": ("mass", Decimal("1")), "mcg": ("mass", Decimal("0.001")),
    "μg": ("mass", Decimal("0.001")), "ug": ("mass", Decimal("0.001")),
    "ml": ("volume", Decimal("1")), "l": ("volume", Decimal("1000")),
    "l/min": ("flow", Decimal("1")), "ml/min": ("flow", Decimal("0.001")),
    "tablet": ("tablet", Decimal("1")), "tablets": ("tablet", Decimal("1")),
    "unit": ("unit", Decimal("1")), "units": ("unit", Decimal("1")),
}
DATE_IN_TEXT = re.compile(
    r"(?<!\w)(?:\d{4}[-/]\d{2}[-/]\d{2}|\d{1,2}/\d{1,2}/\d{4}|"
    r"[a-z]{3,9}\.? \d{1,2},? \d{4}|\d{1,2} [a-z]{3,9}\.? \d{4})(?:(?!\w)|(?=T\d))",
    re.I,
)
_MONTHS = "january february march april may june july august september october november december".split()
MONTHS = {name: index for index, name in enumerate(_MONTHS, start=1)}
MONTHS.update({name[:3]: index for name, index in tuple(MONTHS.items())})
WORDS_TO_INT = {word: n for n, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split()
)}
NUMBER = r"(?<![\w.])[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?![\w.])"


def text_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split()).casefold()


def term_key(value: str) -> str:
    key = text_key(value).strip(" .")
    return TERMS.get(key, key)


def identifier_key(value: str) -> str:
    return re.sub(r"[\s-]+", "", text_key(value))


def medication_key(value: str) -> str:
    key = term_key(value)
    if key in MEDICATION_ALIASES:
        return MEDICATION_ALIASES[key]
    if re.fullmatch(r"[A-Z.]{2,5}", value.strip()) or not key:
        raise UnrecognizedValue("unknown medication abbreviation")
    return key


def normalize_frequency(value: str) -> str:
    key = text_key(value).replace(".", "")
    if key in FREQUENCIES:
        return FREQUENCIES[key]
    match = re.fullmatch(r"(?:q\s*([1-9]\d*)\s*h(?:rs?)?|every\s+([1-9]\d*)\s+hours?)", key)
    if match:
        return f"every {match[1] or match[2]} hours"
    raise UnrecognizedValue("unknown medication frequency")


def normalize_route(value: str) -> str:
    try:
        return ROUTES[text_key(value).replace(".", "")]
    except KeyError:
        raise UnrecognizedValue("unknown route") from None


def normalize_formulation(value: str) -> str:
    key = term_key(value).replace("-", " ")
    if key in FORMULATIONS:
        return FORMULATIONS[key]
    if re.fullmatch(r"[A-Z.]{2,5}", value.strip()):
        raise UnrecognizedValue("unknown formulation abbreviation")
    return key


def parse_date(value: str) -> date:
    text = text_key(value).strip(" .")
    try:
        if re.fullmatch(r"\d{4}[-/]\d{2}[-/]\d{2}", text):
            return date.fromisoformat(text.replace("/", "-"))
        match = re.fullmatch(r"([a-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})", text)
        if match:
            return date(int(match[3]), MONTHS[match[1]], int(match[2]))
        match = re.fullmatch(r"(\d{1,2})\s+([a-z]+)\.?\s+(\d{4})", text)
        if match:
            return date(int(match[3]), MONTHS[match[2]], int(match[1]))
        match = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", text)
        if match:
            first, second, year = map(int, match.groups())
            if first > 12 or second > 12 or first == second:
                month, day = (second, first) if first > 12 else (first, second)
                return date(year, month, day)
    except (ValueError, KeyError):
        pass
    raise UnrecognizedValue("unknown or ambiguous date")


def parse_decimal(value: str | int | Decimal) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise UnrecognizedValue("expected an exact decimal")
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise UnrecognizedValue("invalid decimal") from None
    if not amount.is_finite() or amount < 0 or abs(amount.adjusted()) > 24:
        raise UnrecognizedValue("invalid decimal amount")
    return amount


def unit_key(unit: str) -> tuple[str, Decimal]:
    try:
        return UNITS[text_key(unit)]
    except KeyError:
        raise UnrecognizedValue("unknown measurement unit") from None


def quantity_key(value: str | int | Decimal, unit: str) -> tuple[str, Decimal]:
    from decimal import localcontext

    dimension, scale = unit_key(unit)
    amount = parse_decimal(value)
    with localcontext() as context:
        context.prec = max(28, len(amount.as_tuple().digits) + len(scale.as_tuple().digits))
        return dimension, amount * scale


def count_value(value: str | int) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    key = text_key(str(value))
    if key in WORDS_TO_INT:
        return WORDS_TO_INT[key]
    if key.isdecimal():
        return int(key)
    raise UnrecognizedValue("unknown count")
