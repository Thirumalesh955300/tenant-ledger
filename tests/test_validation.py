from datetime import date

import pytest

from app.validation import Invalid, format_amount, parse_amount, parse_row

TODAY = date(2026, 12, 29)
GOOD = {"external_id": "x1", "type": "deposit", "client_ref": "C-1",
        "amount": "10.50", "currency": "INR", "effective_date": "2026-12-29"}


def test_amounts_are_exact_integers():
    assert parse_amount("0.29", "USD") == 29
    assert parse_amount("10.5", "INR") == 1050
    assert format_amount(-5, "USD") == "-0.05"
    assert format_amount(500, "JPY") == "500"


@pytest.mark.parametrize("change", [
    {"amount": "-1"}, {"amount": "0"}, {"amount": 10.5}, {"amount": "1.005"},
    {"amount": "1e9"}, {"amount": "NaN"}, {"amount": None},
    {"currency": "XXX"}, {"currency": ["INR"]}, {"type": "gift"},
    {"effective_date": "2026-12-30"}, {"effective_date": "2026-02-30"},
    {"client_ref": "=cmd"}, {"client_ref": "Ravi Kumar"}, {"external_id": ""},
    {"type": "transfer"}, {"type": "transfer", "to_client_ref": "C-1"},
    {"amout": "5"},
])
def test_bad_rows_are_rejected(change):
    with pytest.raises(Invalid):
        parse_row({**GOOD, **change}, TODAY)


def test_good_row():
    assert parse_row(GOOD, TODAY).amount == 1050
