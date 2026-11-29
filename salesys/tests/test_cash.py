from decimal import Decimal

import pytest

from app.extensions import db
from app.models import CashTransaction
from app.services import BusinessError, cash_service, expense_service

D = Decimal


def test_evaluate_balance_formulas(app):
    assert cash_service.evaluate_balance(D("1000"), D("1000"), 0) == (D("0.00"), D("0.00"), "balanced")
    assert cash_service.evaluate_balance(D("1000"), D("950.50"), 0) == (D("49.50"), D("0.00"), "shortage")
    assert cash_service.evaluate_balance(D("1000"), D("1020"), 0) == (D("0.00"), D("20.00"), "surplus")
    # ضمن هامش التسامح: متوازن مع تسجيل الفرق
    assert cash_service.evaluate_balance(D("1000"), D("999"), D("1")) == (D("1.00"), D("0.00"), "balanced")


def test_full_shift_cycle(world):
    w = world
    shift = cash_service.open_shift(w["register"].id, w["cashier"], D("200.00"), w["admin"])
    with pytest.raises(BusinessError):  # صندوق واحد = وردية مفتوحة واحدة
        cash_service.open_shift(w["register"].id, w["cashier2"], D("0"), w["admin"])
    from app.services import sales_service
    sales_service.create_sale(w["cashier"], {"items": [{"product_id": w["p1"].id, "quantity": 10}], "payment_method": "cash"})
    expense_service.create_expense("ضيافة", D("15.25"), shift.opened_at.date(), "قهوة", "cash", w["cashier"])
    cash_service.manual_movement(shift.id, "out", D("50.00"), w["admin"], "إيداع بنكي")
    cash_service.manual_movement(shift.id, "in", D("20.00"), w["admin"], "فكة")
    t = cash_service.shift_totals(shift)
    assert t["total_in"] == D("120.00") and t["total_out"] == D("65.25")
    assert t["expected"] == D("254.75")  # 200 + 120 - 65.25
    closed = cash_service.close_shift(shift.id, D("250.00"), w["cashier"], "جرد")
    assert closed.status == "closed" and closed.shortage == D("4.75") and closed.surplus == D("0.00")
    assert closed.balance_status == "shortage"
    with pytest.raises(BusinessError):
        cash_service.close_shift(shift.id, D("250.00"), w["cashier"])
    # بعد الإغلاق يمكن فتح وردية جديدة على نفس الصندوق
    cash_service.open_shift(w["register"].id, w["cashier2"], D("0"), w["admin"])


def test_cannot_withdraw_more_than_available(world):
    w = world
    shift = cash_service.open_shift(w["register"].id, w["admin"], D("30.00"), w["admin"])
    with pytest.raises(BusinessError):
        cash_service.manual_movement(shift.id, "out", D("30.01"), w["admin"], "سحب")
    with pytest.raises(BusinessError):
        expense_service.create_expense("أخرى", D("31"), shift.opened_at.date(), "x", "cash", w["admin"])


def test_expense_cancel_creates_reversal_not_delete(world):
    w = world
    shift = cash_service.open_shift(w["register"].id, w["admin"], D("100"), w["admin"])
    exp = expense_service.create_expense("صيانة", D("40"), shift.opened_at.date(), "إصلاح", "cash", w["admin"])
    expense_service.cancel_expense(exp.id, w["admin"], "خطأ إدخال")
    assert db.session.query(CashTransaction).count() == 2
    assert cash_service.shift_totals(shift)["expected"] == D("100.00")
    with pytest.raises(BusinessError):
        expense_service.cancel_expense(exp.id, w["admin"], "مرة أخرى")


def test_manual_reversal_only_once(world):
    w = world
    shift = cash_service.open_shift(w["register"].id, w["admin"], D("0"), w["admin"])
    txn = cash_service.manual_movement(shift.id, "in", D("10"), w["admin"], "إيداع")
    cash_service.reverse_manual(txn.id, w["admin"], "خطأ")
    with pytest.raises(BusinessError):
        cash_service.reverse_manual(txn.id, w["admin"], "خطأ")
    assert cash_service.shift_totals(shift)["expected"] == D("0.00")
