from decimal import Decimal

import pytest

from app.services.sales_service import compute_totals
from app.utils.money import q2, to_decimal

D = Decimal


def test_to_decimal_never_uses_binary_float():
    assert to_decimal(0.1) + to_decimal(0.2) == D("0.3")
    assert to_decimal("1,234.50") == D("1234.50")
    assert to_decimal("١٢٣٫٥") == D("123.5")  # أرقام عربية
    with pytest.raises(ValueError):
        to_decimal("abc")
    with pytest.raises(ValueError):
        to_decimal("NaN")


def test_rounding_is_half_up():
    assert q2("2.345") == D("2.35")
    assert q2("2.344") == D("2.34")
    assert q2("1.005") == D("1.01")  # float(1.005) كان سيعطي 1.00


def test_totals_with_percent_discount_and_tax():
    t = compute_totals([(3, D("1.15")), (2, D("10.00"))], "percent", D("10"), D("15"))
    assert t["subtotal"] == D("23.45")
    assert t["discount_amount"] == D("2.35")  # 2.345 → 2.35
    assert t["taxable"] == D("21.10")
    assert t["tax_amount"] == D("3.17")      # 3.165 → 3.17
    assert t["total"] == D("24.27")


def test_discount_cannot_exceed_subtotal():
    from app.utils.validation import ValidationError
    with pytest.raises(ValidationError):
        compute_totals([(1, D("10"))], "amount", D("10.01"), 0)
    with pytest.raises(ValidationError):
        compute_totals([(1, D("10"))], "percent", D("101"), 0)
    with pytest.raises(ValidationError):
        compute_totals([(1, D("10"))], "amount", D("-1"), 0)
