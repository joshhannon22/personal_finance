from __future__ import annotations

import pytest

from fin.normalize import merchant_key, normalize_merchant


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("TST* EXAMPLE BISTRO       NEW YORK NY", "Example Bistro"),
        ("EXAMPLE BISTRO NEW YORK NY", "Example Bistro"),
        ("STARBUCKS STORE 01234 NEW YORK NY", "Starbucks"),
        ("SQ *EXAMPLE COFFEE BROOKLYN NY", "Example Coffee"),
        ("PAYPAL *EXAMPLESHOP", "Exampleshop"),
        ("AplPay EXAMPLE OUTFITTERS", "Example Outfitters"),
        ("AMAZON.COM          AMZN.COM/BILL WA", "Amazon.Com"),
        ("EXAMPLE GROCER #0042", "Example Grocer"),
        ("UBER   *TRIP            HELP.UBER.COM CA", "Uber"),
        (None, None),
        ("", None),
    ],
)
def test_normalize(raw: str | None, expected: str | None) -> None:
    assert normalize_merchant(raw) == expected


def test_key() -> None:
    assert merchant_key("TST* Example-Bistro #12") == merchant_key("EXAMPLE BISTRO")
