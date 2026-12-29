"""Row validation. Money is held as integer minor units, never as float."""
import re
from dataclasses import dataclass
from datetime import date

# currency -> (decimal places, amount in minor units that gets flagged as large)
CURRENCIES = {
    "INR": (2, 1_000_000_000),  # 1 crore
    "USD": (2, 100_000_000),
    "EUR": (2, 100_000_000),
    "GBP": (2, 100_000_000),
    "JPY": (0, 150_000_000),
}
TYPES = {"deposit", "withdrawal", "fee", "transfer"}
FIELDS = {"external_id", "type", "client_ref", "to_client_ref", "amount", "currency", "effective_date"}
# Starts alphanumeric (no spreadsheet formulas in exports), no spaces (discourages names).
REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
AMOUNT = re.compile(r"[0-9]{1,13}(\.[0-9]+)?")


class Invalid(ValueError):
    pass


@dataclass(frozen=True)
class Row:
    external_id: str
    type: str
    client_ref: str
    to_client_ref: str | None
    currency: str
    amount: int
    effective_date: str


def parse_amount(raw, currency: str) -> int:
    if not isinstance(raw, str) or not AMOUNT.fullmatch(raw):
        raise Invalid('amount must be a positive decimal string such as "10.50"')
    places = CURRENCIES[currency][0]
    whole, _, frac = raw.partition(".")
    if len(frac) > places:
        raise Invalid(f"{currency} allows at most {places} decimal places")
    minor = int(whole + frac.ljust(places, "0"))
    if minor <= 0:
        raise Invalid("amount must be greater than zero")
    return minor


def format_amount(minor: int, currency: str) -> str:
    places = CURRENCIES[currency][0]
    sign = "-" if minor < 0 else ""
    digits = str(abs(minor)).rjust(places + 1, "0")
    return sign + (f"{digits[:-places]}.{digits[-places:]}" if places else digits)


def _ref(data: dict, name: str) -> str:
    value = data.get(name)
    if not isinstance(value, str) or not REF.fullmatch(value):
        raise Invalid(f"{name} is missing or has invalid characters")
    return value


def parse_row(data, today: date) -> Row:
    if not isinstance(data, dict):
        raise Invalid("row must be an object")
    if set(data) - FIELDS:
        raise Invalid("row has unknown fields")
    kind, currency = data.get("type"), data.get("currency")
    if not isinstance(kind, str) or kind not in TYPES:
        raise Invalid("unknown or missing type")
    if not isinstance(currency, str) or currency not in CURRENCIES:
        raise Invalid("unknown or missing currency")

    client = _ref(data, "client_ref")
    target = None
    if kind == "transfer":
        target = _ref(data, "to_client_ref")
        if target == client:
            raise Invalid("cannot transfer to the same client")
    elif data.get("to_client_ref") not in (None, ""):
        raise Invalid("to_client_ref is only valid for transfers")

    raw_date = data.get("effective_date")
    if not isinstance(raw_date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
        raise Invalid("effective_date must be YYYY-MM-DD")
    try:
        day = date.fromisoformat(raw_date)
    except ValueError:
        raise Invalid("effective_date is not a real date") from None
    if day > today:
        raise Invalid("effective_date is in the future")
    if day.year < 1970:
        raise Invalid("effective_date is implausibly old")

    return Row(_ref(data, "external_id"), kind, client, target, currency,
               parse_amount(data.get("amount"), currency), raw_date)
