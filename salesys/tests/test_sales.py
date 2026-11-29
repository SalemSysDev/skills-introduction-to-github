from decimal import Decimal

import pytest

from app.extensions import db
from app.models import CashTransaction, Product, Sale, StockMovement
from app.services import BusinessError, DuplicateRequestError, ValidationError
from app.services import cash_service, sales_service
from app.services import report_service as rs

D = Decimal


def open_shift(w, user=None, opening="100.00"):
    return cash_service.open_shift(w["register"].id, user or w["cashier"], D(opening), w["admin"])


def test_cash_sale_updates_stock_cash_and_records_seller(world):
    w = world
    shift = open_shift(w)
    sale = sales_service.create_sale(w["cashier"], {
        "items": [{"product_id": w["p1"].id, "quantity": 2}, {"product_id": w["p2"].id, "quantity": 3}],
        "payment_method": "cash", "discount_type": "amount", "discount_value": "1.00"})
    assert sale.subtotal == D("23.45") and sale.discount_amount == D("1.00") and sale.total == D("22.45")
    assert sale.cost_total == D("14.10")
    assert sale.user_id == w["cashier"].id and sale.employee_id == w["e1"].id
    assert sale.invoice_no.startswith("INV-")
    assert db.session.get(Product, w["p1"].id).quantity == 98
    assert db.session.get(Product, w["p2"].id).quantity == 7
    assert cash_service.shift_totals(shift)["expected"] == D("122.45")
    assert db.session.query(StockMovement).filter_by(reference_type="sale", reference_id=sale.id).count() == 2


def test_client_supplied_totals_are_ignored(world):
    w = world
    open_shift(w)
    sale = sales_service.create_sale(w["cashier"], {
        "items": [{"product_id": w["p1"].id, "quantity": 1}], "payment_method": "cash",
        "total": "0.01", "subtotal": "0.01"})
    assert sale.total == D("10.00")


def test_cash_sale_requires_open_shift(world):
    with pytest.raises(BusinessError):
        sales_service.create_sale(world["cashier"], {"items": [{"product_id": world["p1"].id, "quantity": 1}],
                                                     "payment_method": "cash"})
    assert db.session.query(Sale).count() == 0
    assert db.session.get(Product, world["p1"].id).quantity == 100  # تم التراجع عن المعاملة


def test_card_sale_does_not_touch_cash(world):
    shift = open_shift(world)
    sales_service.create_sale(world["cashier"], {"items": [{"product_id": world["p1"].id, "quantity": 1}],
                                                 "payment_method": "card"})
    assert cash_service.shift_totals(shift)["expected"] == D("100.00")


def test_credit_sale_not_counted_as_cash_until_collected(world):
    w = world
    shift = open_shift(w)
    sale = sales_service.create_sale(w["cashier"], {"items": [{"product_id": w["p1"].id, "quantity": 5}],
                                                    "payment_method": "credit", "customer_id": w["cust"].id,
                                                    "paid_now": "20.00"})
    assert sale.total == D("50.00") and sale.paid_amount == D("20.00") and sale.due_amount == D("30.00")
    assert cash_service.shift_totals(shift)["expected"] == D("120.00")  # الدفعة المقدمة فقط
    with pytest.raises(BusinessError):  # الموظف لا يملك صلاحية التحصيل
        sales_service.collect_payment(sale.id, D("10"), "cash", w["cashier"])
    mshift = cash_service.open_shift(_second_register(w).id, w["manager"], D("0"), w["admin"])
    sales_service.collect_payment(sale.id, D("30.00"), "cash", w["manager"])
    assert sale.due_amount == D("0.00") and sale.paid_amount == D("50.00")
    assert cash_service.shift_totals(mshift)["expected"] == D("30.00")
    with pytest.raises(ValidationError):  # لا يمكن تحصيل أكثر من المتبقي
        sales_service.collect_payment(sale.id, D("0.01"), "cash", w["manager"])


def _second_register(w):
    return cash_service.save_register("صندوق 2", None, True, w["admin"])


def test_credit_sale_requires_customer_and_respects_limit(world):
    w = world
    with pytest.raises(ValidationError):
        sales_service.create_sale(w["cashier"], {"items": [{"product_id": w["p1"].id, "quantity": 1}],
                                                 "payment_method": "credit"})
    w["cust"].credit_limit = D("25.00")
    db.session.commit()
    sales_service.create_sale(w["cashier"], {"items": [{"product_id": w["p1"].id, "quantity": 2}],
                                             "payment_method": "credit", "customer_id": w["cust"].id})
    with pytest.raises(BusinessError):
        sales_service.create_sale(w["cashier"], {"items": [{"product_id": w["p1"].id, "quantity": 1}],
                                                 "payment_method": "credit", "customer_id": w["cust"].id})


def test_insufficient_stock_is_rejected_atomically(world):
    w = world
    open_shift(w)
    with pytest.raises(BusinessError):
        sales_service.create_sale(w["cashier"], {"items": [{"product_id": w["p1"].id, "quantity": 1},
                                                           {"product_id": w["p2"].id, "quantity": 11}],
                                                 "payment_method": "cash"})
    assert db.session.get(Product, w["p1"].id).quantity == 100
    assert db.session.query(CashTransaction).count() == 0


def test_duplicate_request_token_prevents_double_sale(world):
    w = world
    open_shift(w)
    data = {"items": [{"product_id": w["p1"].id, "quantity": 1}], "payment_method": "cash", "request_token": "tok-1"}
    sales_service.create_sale(w["cashier"], data)
    with pytest.raises(DuplicateRequestError):
        sales_service.create_sale(w["cashier"], data)
    assert db.session.query(Sale).count() == 1
    assert db.session.get(Product, w["p1"].id).quantity == 99


def test_employee_discount_limit(world):
    w = world
    open_shift(w)
    with pytest.raises(BusinessError):
        sales_service.create_sale(w["cashier"], {"items": [{"product_id": w["p1"].id, "quantity": 1}],
                                                 "payment_method": "cash", "discount_type": "percent",
                                                 "discount_value": "11"})
    with pytest.raises(BusinessError):  # تخفيض سعر الوحدة يُحتسب ضمن الخصم
        sales_service.create_sale(w["cashier"], {"items": [{"product_id": w["p1"].id, "quantity": 1, "unit_price": "8.00"}],
                                                 "payment_method": "cash"})
    s = sales_service.create_sale(w["cashier"], {"items": [{"product_id": w["p1"].id, "quantity": 1}],
                                                 "payment_method": "cash", "discount_type": "percent",
                                                 "discount_value": "10"})
    assert s.total == D("9.00")


def test_cancel_sale_reverses_stock_and_cash_and_keeps_record(world):
    w = world
    shift = open_shift(w)
    sale = sales_service.create_sale(w["cashier"], {"items": [{"product_id": w["p1"].id, "quantity": 3}],
                                                    "payment_method": "cash"})
    with pytest.raises(BusinessError):  # الموظف لا يستطيع الإلغاء
        sales_service.cancel_sale(sale.id, w["cashier"], "خطأ")
    sales_service.cancel_sale(sale.id, w["manager"], "طلب العميل")
    assert db.session.get(Sale, sale.id).status == "cancelled"  # لم تُحذف
    assert db.session.get(Product, w["p1"].id).quantity == 100
    totals = cash_service.shift_totals(shift)
    assert totals["total_in"] == D("30.00") and totals["total_out"] == D("30.00")
    assert totals["expected"] == D("100.00")
    with pytest.raises(BusinessError):
        sales_service.cancel_sale(sale.id, w["manager"], "مرة أخرى")
    # المبيعات الملغاة لا تدخل في التقارير
    k = rs.sales_kpis(sale.sale_date.date(), sale.sale_date.date())
    assert k["count"] == 0 and k["total"] == 0


def test_cancel_after_shift_closed_requires_open_shift_for_refund(world):
    w = world
    shift = open_shift(w)
    sale = sales_service.create_sale(w["cashier"], {"items": [{"product_id": w["p1"].id, "quantity": 1}],
                                                    "payment_method": "cash"})
    cash_service.close_shift(shift.id, D("110.00"), w["cashier"])
    with pytest.raises(BusinessError):
        sales_service.cancel_sale(sale.id, w["manager"], "مرتجع")
    mshift = cash_service.open_shift(w["register"].id, w["manager"], D("50"), w["admin"])
    sales_service.cancel_sale(sale.id, w["manager"], "مرتجع")
    assert cash_service.shift_totals(mshift)["expected"] == D("40.00")
    assert db.session.get(type(shift), shift.id).expected_balance == D("110.00")  # الوردية المغلقة لا تتغير


def test_edit_sale_creates_linked_replacement(world):
    w = world
    open_shift(w, w["manager"])
    sale = sales_service.create_sale(w["manager"], {"items": [{"product_id": w["p1"].id, "quantity": 2}],
                                                    "payment_method": "cash"})
    new = sales_service.edit_sale(sale.id, w["manager"], {"items": [{"product_id": w["p1"].id, "quantity": 5}],
                                                         "payment_method": "cash"}, "تصحيح الكمية")
    assert new.replaces_id == sale.id and sale.status == "cancelled"
    assert new.total == D("50.00")
    assert db.session.get(Product, w["p1"].id).quantity == 95
