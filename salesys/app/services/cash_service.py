"""إدارة الصندوق والورديات والعجز والفائض.

المعادلات:
    الرصيد المتوقع = الرصيد الافتتاحي + المقبوضات النقدية - المدفوعات النقدية
    العجز  = الرصيد المتوقع - الرصيد الفعلي (إذا كان موجباً)
    الفائض = الرصيد الفعلي - الرصيد المتوقع (إذا كان موجباً)

الحركات النقدية لا تُعدّل ولا تُحذف؛ أي تصحيح يتم بقيد عكسي موثّق.
"""
from sqlalchemy import case, func

from ..extensions import db
from ..models import CashRegister, CashTransaction, Shift, utcnow_local
from ..utils.money import ZERO, q2
from . import BusinessError, ValidationError, audit, check_token, lock, transactional
from . import settings_service as settings


def get_open_shift_for_user(user):
    if user is None:
        return None
    return (db.session.query(Shift)
            .filter(Shift.user_id == user.id, Shift.status == "open")
            .order_by(Shift.id.desc()).first())


def shift_totals(shift):
    """يحسب المقبوضات والمدفوعات والرصيد المتوقع من الحركات الفعلية."""
    row = db.session.query(
        func.coalesce(func.sum(case((CashTransaction.direction == "in", CashTransaction.amount), else_=0)), 0),
        func.coalesce(func.sum(case((CashTransaction.direction == "out", CashTransaction.amount), else_=0)), 0),
    ).filter(CashTransaction.shift_id == shift.id).one()
    total_in, total_out = q2(row[0]), q2(row[1])
    expected = q2(shift.opening_balance + total_in - total_out)
    return {"total_in": total_in, "total_out": total_out, "expected": expected,
            "opening": q2(shift.opening_balance)}


def shift_breakdown(shift):
    """تفصيل الحركات حسب النوع والاتجاه."""
    rows = (db.session.query(CashTransaction.txn_type, CashTransaction.direction,
                             func.count(CashTransaction.id), func.sum(CashTransaction.amount))
            .filter(CashTransaction.shift_id == shift.id)
            .group_by(CashTransaction.txn_type, CashTransaction.direction).all())
    from ..models.cash import CASH_TXN_TYPES
    return [{"type": t, "label": CASH_TXN_TYPES.get(t, t), "direction": d, "count": c, "amount": q2(a)}
            for t, d, c, a in rows]


def evaluate_balance(expected, actual, tolerance=None):
    """يُرجع (العجز، الفائض، الحالة) وفق المعادلات المعتمدة."""
    expected, actual = q2(expected), q2(actual)
    tolerance = q2(settings.get("cash_tolerance") if tolerance is None else tolerance)
    diff = q2(expected - actual)
    shortage = diff if diff > 0 else ZERO
    surplus = -diff if diff < 0 else ZERO
    if abs(diff) <= tolerance:
        status = "balanced"
    elif shortage > 0:
        status = "shortage"
    else:
        status = "surplus"
    return q2(shortage), q2(surplus), status


@transactional
def open_shift(register_id, responsible_user, opening_balance, opened_by):
    register = lock(CashRegister, register_id)
    if register is None or not register.is_active:
        raise ValidationError("الصندوق غير موجود أو غير مفعّل")
    opening_balance = q2(opening_balance)
    if opening_balance < 0:
        raise ValidationError("الرصيد الافتتاحي لا يمكن أن يكون سالباً")
    if db.session.query(Shift.id).filter(Shift.register_id == register.id, Shift.status == "open").first():
        raise BusinessError(f"توجد وردية مفتوحة بالفعل على «{register.name}». يجب إغلاقها أولاً.")
    if get_open_shift_for_user(responsible_user):
        raise BusinessError(f"لدى {responsible_user.full_name} وردية مفتوحة بالفعل.")
    shift = Shift(register_id=register.id, user_id=responsible_user.id, opened_by_id=opened_by.id,
                  opening_balance=opening_balance, status="open", open_lock=register.id,
                  opened_at=utcnow_local())
    db.session.add(shift)
    db.session.flush()
    audit.log("shift.open", "shift", shift.id,
              f"فتح وردية على {register.name} برصيد افتتاحي {opening_balance}",
              {"register": register.name, "responsible": responsible_user.username,
               "opening_balance": opening_balance}, user=opened_by)
    return shift


def _require_open(shift):
    if shift is None:
        raise BusinessError("لا توجد وردية صندوق مفتوحة. يرجى فتح وردية أولاً.")
    if shift.status != "open":
        raise BusinessError("الوردية مغلقة ولا يمكن تسجيل حركات عليها.")


def record(shift, txn_type, direction, amount, user, reference_type=None, reference_id=None,
           description=None, request_token=None, reversal_of_id=None, check_balance=False):
    """تسجيل حركة نقدية (داخلية: تُستدعى ضمن معاملة قائمة)."""
    _require_open(shift)
    amount = q2(amount)
    if amount <= 0:
        raise ValidationError("مبلغ الحركة النقدية يجب أن يكون أكبر من صفر")
    if direction not in ("in", "out"):
        raise ValidationError("اتجاه حركة غير صالح")
    if check_balance and direction == "out":
        available = shift_totals(shift)["expected"]
        if amount > available:
            raise BusinessError(f"الرصيد المتاح في الصندوق ({available}) لا يكفي لصرف {amount}")
    txn = CashTransaction(shift_id=shift.id, register_id=shift.register_id, txn_type=txn_type,
                          direction=direction, amount=amount, reference_type=reference_type,
                          reference_id=reference_id, description=(description or "")[:255] or None,
                          user_id=user.id, request_token=request_token, reversal_of_id=reversal_of_id,
                          created_at=utcnow_local())
    db.session.add(txn)
    db.session.flush()
    return txn


def resolve_reversal_shift(original_shift_id, user):
    """القيد العكسي يُسجّل في وردية الحركة الأصلية إن كانت مفتوحة، وإلا في وردية المستخدم الحالية."""
    original = db.session.get(Shift, original_shift_id) if original_shift_id else None
    if original is not None and original.status == "open":
        return original
    shift = get_open_shift_for_user(user)
    if shift is None:
        raise BusinessError("الوردية الأصلية مغلقة. يجب فتح وردية صندوق لتسجيل القيد العكسي (استرداد النقدية).")
    return shift


def reverse(txn, user, reason, reversal_type=None, check_balance=False):
    """قيد عكسي لحركة نقدية (داخلية)."""
    if txn.reversal_of_id is not None:
        raise BusinessError("لا يمكن عكس قيد عكسي")
    if db.session.query(CashTransaction.id).filter(CashTransaction.reversal_of_id == txn.id).first():
        raise BusinessError("تم عكس هذه الحركة مسبقاً")
    shift = resolve_reversal_shift(txn.shift_id, user)
    direction = "out" if txn.direction == "in" else "in"
    return record(shift, reversal_type or f"{txn.txn_type}_reversal", direction, txn.amount, user,
                  reference_type=txn.reference_type, reference_id=txn.reference_id,
                  description=f"قيد عكسي للحركة #{txn.id}: {reason}", reversal_of_id=txn.id,
                  check_balance=check_balance)


def reverse_reference(reference_type, reference_id, user, reason, reversal_type=None, txn_types=None):
    """عكس جميع الحركات النقدية المرتبطة بمرجع معيّن ولم تُعكس بعد."""
    reversed_ids = db.session.query(CashTransaction.reversal_of_id).filter(
        CashTransaction.reversal_of_id.isnot(None))
    q = db.session.query(CashTransaction).filter(
        CashTransaction.reference_type == reference_type,
        CashTransaction.reference_id == reference_id,
        CashTransaction.reversal_of_id.is_(None),
        CashTransaction.id.notin_(reversed_ids))
    if txn_types:
        q = q.filter(CashTransaction.txn_type.in_(txn_types))
    out = []
    for txn in q.order_by(CashTransaction.id).all():
        out.append(reverse(txn, user, reason, reversal_type=reversal_type))
    return out


@transactional
def manual_movement(shift_id, direction, amount, user, description, request_token=None):
    """سحب أو إيداع يدوي في الصندوق."""
    shift = lock(Shift, shift_id)
    _require_open(shift)
    if not description:
        raise ValidationError("يجب كتابة سبب الحركة")
    check_token(CashTransaction, request_token)
    txn_type = "deposit" if direction == "in" else "withdrawal"
    txn = record(shift, txn_type, direction, amount, user, reference_type="manual",
                 description=description, request_token=request_token, check_balance=(direction == "out"))
    audit.log(f"cash.{txn_type}", "cash_transaction", txn.id,
              f"{'إيداع' if direction == 'in' else 'سحب'} {txn.amount} - {description}",
              {"shift_id": shift.id, "amount": txn.amount}, user=user)
    return txn


@transactional
def reverse_manual(txn_id, user, reason):
    txn = lock(CashTransaction, txn_id)
    if txn is None:
        raise ValidationError("الحركة غير موجودة")
    if txn.txn_type not in ("deposit", "withdrawal"):
        raise BusinessError("يمكن عكس حركات السحب والإيداع اليدوية فقط من هنا؛ "
                            "الحركات الأخرى تُعكس بإلغاء مستندها (الفاتورة، المصروف...).")
    if not reason:
        raise ValidationError("سبب القيد العكسي مطلوب")
    rev = reverse(txn, user, reason, reversal_type=f"{txn.txn_type}_reversal",
                  check_balance=(txn.direction == "in"))
    audit.log("cash.reversal", "cash_transaction", rev.id, f"عكس الحركة #{txn.id}: {reason}", user=user)
    return rev


@transactional
def close_shift(shift_id, actual_balance, user, notes=None):
    shift = lock(Shift, shift_id)
    if shift is None:
        raise ValidationError("الوردية غير موجودة")
    if shift.status != "open":
        raise BusinessError("الوردية مغلقة مسبقاً")
    actual = q2(actual_balance)
    if actual < 0:
        raise ValidationError("الرصيد الفعلي لا يمكن أن يكون سالباً")
    totals = shift_totals(shift)
    shortage, surplus, status = evaluate_balance(totals["expected"], actual)
    shift.total_in = totals["total_in"]
    shift.total_out = totals["total_out"]
    shift.expected_balance = totals["expected"]
    shift.actual_balance = actual
    shift.shortage = shortage
    shift.surplus = surplus
    shift.balance_status = status
    shift.closed_at = utcnow_local()
    shift.closed_by_id = user.id
    shift.close_notes = (notes or "")[:255] or None
    shift.status = "closed"
    shift.open_lock = None
    audit.log("shift.close", "shift", shift.id,
              f"إغلاق وردية: متوقع {totals['expected']} / فعلي {actual} / {shift.balance_status_label}",
              {"expected": totals["expected"], "actual": actual, "shortage": shortage, "surplus": surplus},
              user=user)
    return shift


@transactional
def save_register(name, location, is_active, user, register_id=None):
    if not name:
        raise ValidationError("اسم الصندوق مطلوب")
    if register_id:
        reg = db.session.get(CashRegister, register_id)
        if reg is None:
            raise ValidationError("الصندوق غير موجود")
        if not is_active and db.session.query(Shift.id).filter_by(register_id=reg.id, status="open").first():
            raise BusinessError("لا يمكن إيقاف صندوق عليه وردية مفتوحة")
    else:
        reg = CashRegister()
        db.session.add(reg)
    reg.name, reg.location, reg.is_active = name, location, is_active
    db.session.flush()
    audit.log("register.save", "cash_register", reg.id, f"حفظ الصندوق {name}", user=user)
    return reg
