from datetime import datetime
from decimal import Decimal

import pytest

from app.utils.normalize import (address_similarity, canonical_address, normalize_occupancy, normalize_owner, normalize_type, number_tokens, parse_area_sqft,
                                 parse_datetime, parse_money, property_key)


@pytest.mark.parametrize("raw,amount,cur", [("₹25,000", 25000, "INR"), ("Rs. 45k", 45000, "INR"), ("INR 1,20,000", 120000, "INR"), ("1.2 lakh", 120000, "INR"), ("25000/-", 25000, "INR"),
                                            ("$1,200", 1200, "USD"), ("₹ 1.5 cr", 15000000, "INR"), ("12000 per month", 12000, "INR"), (25000, 25000, "INR"), ("EUR 900", 900, "EUR")])
def test_parse_money(raw, amount, cur):
    a, c = parse_money(raw)
    assert a == Decimal(amount) and c == cur


@pytest.mark.parametrize("bad", ["abc", "", "12abc", "--"])
def test_parse_money_rejects_garbage(bad):
    with pytest.raises(ValueError):
        parse_money(bad)


def test_parse_area_units():
    assert parse_area_sqft("1,080 sqft") == 1080 and parse_area_sqft("100 sqm") == 1076.39 and parse_area_sqft("10 sq yd") == 90 and parse_area_sqft(900) == 900
    assert parse_area_sqft("12 gaj") == 108
    for bad in ("big", "-5", "10 parsecs"):
        with pytest.raises(ValueError):
            parse_area_sqft(bad)


def test_address_canonicalization_and_similarity():
    assert canonical_address("12 Main Street, Apartment 4") == "12 main st apt 4" == canonical_address("12 MAIN ST. APT 4")
    assert canonical_address("8 Industrial Area Phase II") == canonical_address("8 Industrial Area Phase 2")
    assert address_similarity("12 Main Street Apt 4", "12 Main St Apartment 4") == 1.0
    assert 0.85 <= address_similarity("14 Mango Street Phase 3", "14 Mango Streat Phase 3") < 0.95
    assert number_tokens(canonical_address("12 Main St Apt 4")) != number_tokens(canonical_address("12 Main St Apt 5"))
    assert property_key("12 Main St", "Jaipur ") == property_key("12 MAIN STREET", "jaipur")


def test_vocabularies_and_owner_normalization():
    assert normalize_occupancy("Leased") == "occupied" and normalize_occupancy("EMPTY") == "vacant" and normalize_type("Flat") == "apartment"
    assert normalize_owner("Tech Park Pvt. Ltd.") == normalize_owner("tech park private limited")


@pytest.mark.parametrize("raw,expected", [("2026-12-01", datetime(2026, 12, 1)), ("01 October 2026", datetime(2026, 10, 1)), ("30/09/2027", datetime(2027, 9, 30)), ("2026-12-01T10:00:00Z", datetime(2026, 12, 1, 10)),
                                          ("", None), (None, None)])
def test_parse_datetime(raw, expected):
    assert parse_datetime(raw) == expected


def test_parse_datetime_rejects_invalid():
    with pytest.raises(ValueError):
        parse_datetime("32/13/2026")
