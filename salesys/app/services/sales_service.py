"""منطق المبيعات والفواتير.

قواعد أساسية:
- جميع المبالغ تُحسب هنا من أسعار قاعدة البيانات؛ القيم القادمة من المتصفح لا يُعتمد عليها.
- البيع النقدي يُسجَّل كمقبوضات في وردية الصندوق المفتوحة للبائع.
- البيع بالبطاقة لا يدخل الصندوق النقدي.
- البيع الآجل لا يُحتسب ضمن المقبوضات النقدية إلا عند تحصيله (أو الدفعة المقدمة النقدية فقط).
- الإلغاء لا يحذف الفاتورة: تتحول حالتها إلى «ملغاة» مع قيود عكسية للمخزون والنقدية.
- التعديل = إلغاء موثّق للفاتورة الأصلية + فاتورة بديلة مرتبطة بها.
"""
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func

from ..extensions import db
from ..models import Customer, CustomerPayment, Product, Sale, SaleItem, utcnow_local
from ..utils.money import ZERO, q2
from . import BusinessError, ValidationError, audit, check_token, lock, transactional
from . import cash_service, inventory_service
from . import settings_service as settings


def normalize_items(raw_items):
    """دمج البنود المكررة والتحقق من الكميات. raw_items: [{product_id, quantity, unit_price?}]"""
    merged = {}
    for it in raw_items or []:
        try:
            pid = int(it.get("product_id"))
            qty = int(str(it.get("quantity")).strip())
        except (TypeError, ValueError):
            raise ValidationError("بيانات بنود الفاتورة غير صالحة")
        if qty <= 0:
            raise ValidationError("الكمية يجب أن تكون أكبر من صفر")
        if qty > 100000:
            raise ValidationError("الكمية كبيرة بشكل غير منطقي")
        price = it.get("unit_price")
        price = None if price in (None, "") else q2(price)
        if price is not None and price < 0:
            raise ValidationError("سعر الوحدة لا يمكن أن يكون سالباً")
        key = (pid, price)
        merged[key] = merged.get(key, 0) + qty
    if not merged:
        raise ValidationError("يجب إضافة منتج واحد على الأقل إلى الفاتورة")
    return [{"product_id": pid, "quantity": qty, "unit_price": price} for (pid, price), qty in merged.items()]


def compute_totals(lines, discount_type, discount_value, tax_rate):
    """lines: [(qty, unit_price)] -> dict بالمجاميع. دالة نقية قابلة للاختبار."""
    subtotal = q2(sum((q2(Decimal(qty) * price) for qty, price in lines), ZERO))
    discount_value = q2(discount_value or 0)
    if discount_value < 0:
        raise ValidationError("قيمة الخصم لا يمكن أن تكون سالبة")
    if discount_type == "percent":
        if discount_value > 100:
            raise ValidationError("نسبة الخصم لا يمكن أن تتجاوز 100%")
        discount_amount = q2(subtotal * discount_value / Decimal(100))
    elif discount_type == "amount":
        discount_amount = discount_value
    else:
        raise ValidationError("نوع الخصم غير صالح")
    if discount_amount > subtotal:
        raise ValidationError("قيمة الخصم أكبر من إجمالي الفاتورة")
    taxable = q2(subtotal - discount_amount)
    tax_rate = q2(tax_rate or 0)
    tax_amount = q2(taxable * tax_rate / Decimal(100))
    total = q2(taxable + tax_amount)
    return {"subtotal": subtotal, "discount_amount": discount_amount, "taxable": taxable,
            "tax_rate": tax_rate, "tax_amount": tax_amount, "total": total}


def customer_balance(customer_id):
    val = db.session.query(func.coalesce(func.sum(Sale.due_amount), 0)).filter(
        Sale.customer_id == customer_id, Sale.status == "completed").scalar()
    return q2(val)


def _build_sale(user, data, replaces=None):
    payment_method = data.get("payment_method")
    if payment_method not in ("cash", "card", "credit"):
        raise ValidationError("طريقة الدفع غير صالحة")
    items = normalize_items(data.get("items"))

    customer = None
    if data.get("customer_id"):
        customer = db.session.get(Customer, int(data["customer_id"]))
        if customer is None or not customer.is_active:
            raise ValidationError("العميل غير موجود أو غير نشط")

    # قفل المنتجات بترتيب ثابت لتجنب الاختناق بين المعاملات المتزامنة
    product_ids = sorted({it["product_id"] for it in items})
    products = {p.id: p for p in db.session.execute(
        db.select(Product).where(Product.id.in_(product_ids)).order_by(Product.id)
        .with_for_update().execution_options(populate_existing=True)).scalars()}
    allow_negative = settings.get("allow_negative_stock")

    needed = {}
    for it in items:
        needed[it["product_id"]] = needed.get(it["product_id"], 0) + it["quantity"]
    for pid, qty in needed.items():
        p = products.get(pid)
        if p is None or not p.is_active:
            raise ValidationError("أحد المنتجات غير موجود أو موقوف")
        if not allow_negative and p.quantity < qty:
            raise BusinessError(f"الكمية المتوفرة من «{p.name}» هي {p.quantity} فقط")

    lines, list_value = [], ZERO
    for it in items:
        p = products[it["product_id"]]
        price = it["unit_price"] if it["unit_price"] is not None else q2(p.sale_price)
        lines.append((it["quantity"], price))
        list_value += q2(Decimal(it["quantity"]) * p.sale_price)

    totals = compute_totals(lines, data.get("discount_type", "amount"),
                            data.get("discount_value", 0), settings.get("tax_rate"))

    # حد الخصم: يشمل خصم الفاتورة + أي تخفيض في سعر الوحدة عن سعر البيع المعتمد
    if not user.has_perm("sales.discount_unlimited") and list_value > 0:
        effective_discount = list_value - (totals["subtotal"] - totals["discount_amount"])
        max_pct = settings.get("max_discount_percent")
        if effective_discount > 0 and effective_discount * 100 / list_value > max_pct:
            raise BusinessError(f"إجمالي الخصم يتجاوز الحد المسموح لك ({max_pct}%)")

    total = totals["total"]
    paid_now = ZERO
    if payment_method == "credit":
        if not user.has_perm("sales.credit"):
            raise BusinessError("ليست لديك صلاحية البيع الآجل")
        if customer is None:
            raise ValidationError("البيع الآجل يتطلب اختيار العميل")
        paid_now = q2(data.get("paid_now") or 0)
        if paid_now < 0 or paid_now > total:
            raise ValidationError("الدفعة المقدمة يجب أن تكون بين صفر وإجمالي الفاتورة")
        due = q2(total - paid_now)
        if customer.credit_limit and customer.credit_limit > 0:
            current = customer_balance(customer.id)
            if replaces is not None and replaces.customer_id == customer.id:
                current = q2(current - replaces.due_amount)
            if current + due > customer.credit_limit:
                raise BusinessError(f"تجاوز حد الائتمان للعميل ({customer.credit_limit}). الرصيد الحالي {current}")
    else:
        paid_now = total
        due = ZERO

    cash_part = paid_now if payment_method in ("cash", "credit") else ZERO
    shift = cash_service.get_open_shift_for_user(user)
    if cash_part > 0 and shift is None and settings.get("require_shift_for_cash"):
        raise BusinessError("لا توجد وردية صندوق مفتوحة باسمك. افتح وردية قبل تسجيل مبيعات نقدية.")

    token = check_token(Sale, data.get("request_token"))
    now = utcnow_local()
    sale = Sale(invoice_no=f"TMP-{token or now.timestamp()}"[:32], sale_date=now,
                customer_id=customer.id if customer else None, user_id=user.id,
                employee_id=user.employee_id, shift_id=shift.id if shift else None,
                payment_method=payment_method, subtotal=totals["subtotal"],
                discount_type=data.get("discount_type", "amount"), discount_value=q2(data.get("discount_value") or 0),
                discount_amount=totals["discount_amount"], tax_rate=totals["tax_rate"],
                tax_amount=totals["tax_amount"], total=total, paid_amount=paid_now, due_amount=due,
                status="completed", notes=(data.get("notes") or "")[:255] or None, request_token=token,
                replaces_id=replaces.id if replaces else None)
    db.session.add(sale)
    db.session.flush()
    sale.invoice_no = f"INV-{now:%Y}-{sale.id:06d}"

    cost_total = ZERO
    for it, (qty, price) in zip(items, lines):
        p = products[it["product_id"]]
        line_total = q2(Decimal(qty) * price)
        cost_total += q2(Decimal(qty) * p.cost_price)
        db.session.add(SaleItem(sale_id=sale.id, product_id=p.id, product_name=p.name, quantity=qty,
                                unit_price=price, unit_cost=q2(p.cost_price), line_total=line_total))
        inventory_service.add_movement(p, "sale", -qty, user, reference_type="sale", reference_id=sale.id,
                                       note=sale.invoice_no, allow_negative=allow_negative)
    sale.cost_total = q2(cost_total)

    if cash_part > 0 and shift is not None:
        cash_service.record(shift, "sale", "in", cash_part, user, reference_type="sale",
                            reference_id=sale.id, description=f"فاتورة {sale.invoice_no}")
    return sale


@transactional
def create_sale(user, data):
    if not user.has_perm("sales.create"):
        raise BusinessError("ليست لديك صلاحية تنفيذ عمليات البيع")
    sale = _build_sale(user, data)
    audit.log("sale.create", "sale", sale.id, f"فاتورة {sale.invoice_no} بقيمة {sale.total} ({sale.payment_label})",
              {"total": sale.total, "items": len(sale.items), "payment": sale.payment_method}, user=user)
    return sale


def _check_edit_window(sale, user):
    days = settings.get("employee_sales_days_limit")
    if days and not user.is_super and sale.sale_date < utcnow_local() - timedelta(days=days):
        raise BusinessError(f"انتهت المهلة المسموحة ({days} يوم) لتعديل/إلغاء هذه الفاتورة")


def _cancel(sale, user, reason):
    if sale.status != "completed":
        raise BusinessError("الفاتورة ملغاة مسبقاً")
    if not reason or len(reason.strip()) < 3:
        raise ValidationError("يجب توضيح سبب الإلغاء")
    _check_edit_window(sale, user)
    # 1) إرجاع الكميات للمخزون
    for item in sale.items:
        p = lock(Product, item.product_id)
        inventory_service.add_movement(p, "sale_return", item.quantity, user, unit_cost=item.unit_cost,
                                       reference_type="sale", reference_id=sale.id,
                                       note=f"إلغاء {sale.invoice_no}", allow_negative=True)
    # 2) قيود عكسية لكل نقدية دخلت الصندوق بسبب هذه الفاتورة
    cash_service.reverse_reference("sale", sale.id, user, f"إلغاء الفاتورة {sale.invoice_no}",
                                   reversal_type="sale_refund")
    for pay in sale.payments:
        if pay.status == "active":
            cash_service.reverse_reference("customer_payment", pay.id, user,
                                           f"إلغاء الفاتورة {sale.invoice_no}",
                                           reversal_type="customer_payment_reversal")
            pay.status = "reversed"
    sale.status = "cancelled"
    sale.cancelled_at = utcnow_local()
    sale.cancelled_by_id = user.id
    sale.cancel_reason = reason.strip()[:255]


@transactional
def cancel_sale(sale_id, user, reason):
    if not user.has_perm("sales.cancel"):
        raise BusinessError("ليست لديك صلاحية إلغاء الفواتير")
    sale = lock(Sale, sale_id)
    if sale is None:
        raise ValidationError("الفاتورة غير موجودة")
    _cancel(sale, user, reason)
    audit.log("sale.cancel", "sale", sale.id, f"إلغاء الفاتورة {sale.invoice_no}: {reason}",
              {"total": sale.total, "reason": reason}, user=user)
    return sale


@transactional
def edit_sale(sale_id, user, data, reason):
    """تعديل فاتورة: إلغاء موثّق للأصلية وإصدار فاتورة بديلة في معاملة واحدة."""
    if not user.has_perm("sales.edit"):
        raise BusinessError("ليست لديك صلاحية تعديل الفواتير")
    original = lock(Sale, sale_id)
    if original is None:
        raise ValidationError("الفاتورة غير موجودة")
    _cancel(original, user, f"تعديل: {reason}")
    db.session.flush()
    new_sale = _build_sale(user, data, replaces=original)
    audit.log("sale.edit", "sale", new_sale.id,
              f"تعديل الفاتورة {original.invoice_no} ← {new_sale.invoice_no}: {reason}",
              {"old_total": original.total, "new_total": new_sale.total}, user=user)
    return new_sale


@transactional
def collect_payment(sale_id, amount, method, user, note=None, request_token=None):
    """تحصيل مبلغ من فاتورة آجلة. النقدي يدخل الصندوق، والبطاقة لا تدخله."""
    if not user.has_perm("customers.collect"):
        raise BusinessError("ليست لديك صلاحية التحصيل")
    sale = lock(Sale, sale_id)
    if sale is None or sale.status != "completed":
        raise ValidationError("الفاتورة غير موجودة أو ملغاة")
    if sale.customer_id is None:
        raise BusinessError("الفاتورة غير مرتبطة بعميل")
    amount = q2(amount)
    if amount <= 0:
        raise ValidationError("مبلغ التحصيل يجب أن يكون أكبر من صفر")
    if amount > sale.due_amount:
        raise ValidationError(f"المبلغ يتجاوز المتبقي على الفاتورة ({sale.due_amount})")
    if method not in ("cash", "card"):
        raise ValidationError("طريقة التحصيل غير صالحة")
    token = check_token(CustomerPayment, request_token)
    shift = None
    if method == "cash":
        shift = cash_service.get_open_shift_for_user(user)
        if shift is None:
            raise BusinessError("التحصيل النقدي يتطلب وردية صندوق مفتوحة باسمك")
    pay = CustomerPayment(sale_id=sale.id, customer_id=sale.customer_id, amount=amount, method=method,
                          shift_id=shift.id if shift else None, user_id=user.id, note=note,
                          request_token=token, created_at=utcnow_local())
    db.session.add(pay)
    db.session.flush()
    sale.paid_amount = q2(sale.paid_amount + amount)
    sale.due_amount = q2(sale.due_amount - amount)
    if shift is not None:
        cash_service.record(shift, "customer_payment", "in", amount, user, reference_type="customer_payment",
                            reference_id=pay.id, description=f"تحصيل من الفاتورة {sale.invoice_no}")
    audit.log("sale.payment", "sale", sale.id, f"تحصيل {amount} من الفاتورة {sale.invoice_no}",
              {"amount": amount, "method": method, "remaining": sale.due_amount}, user=user)
    return pay


@transactional
def save_customer(data, user, customer_id=None):
    if not data.get("name"):
        raise ValidationError("اسم العميل مطلوب")
    c = db.session.get(Customer, customer_id) if customer_id else Customer()
    if c is None:
        raise ValidationError("العميل غير موجود")
    for k, v in data.items():
        setattr(c, k, v)
    db.session.add(c)
    db.session.flush()
    audit.log("customer.save", "customer", c.id, f"حفظ العميل {c.name}", user=user)
    return c


def can_view_sale(user, sale):
    return user.has_perm("sales.view_all") or (user.has_perm("sales.view_own") and sale.user_id == user.id)
