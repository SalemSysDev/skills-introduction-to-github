from ..extensions import db
from ..models import Expense, utcnow_local
from ..utils.money import q2
from . import BusinessError, ValidationError, audit, check_token, lock, transactional
from . import cash_service


@transactional
def create_expense(category, amount, expense_date, description, method, user, request_token=None):
    amount = q2(amount)
    if amount <= 0:
        raise ValidationError("مبلغ المصروف يجب أن يكون أكبر من صفر")
    if not category or not description:
        raise ValidationError("التصنيف والوصف مطلوبان")
    if method not in ("cash", "bank"):
        raise ValidationError("طريقة الدفع غير صالحة")
    token = check_token(Expense, request_token)
    shift = None
    if method == "cash":
        shift = cash_service.get_open_shift_for_user(user)
        if shift is None:
            raise BusinessError("المصروف النقدي يتطلب وردية صندوق مفتوحة باسمك")
    exp = Expense(category=category, amount=amount, expense_date=expense_date, description=description,
                  payment_method=method, shift_id=shift.id if shift else None, user_id=user.id,
                  request_token=token, created_at=utcnow_local())
    db.session.add(exp)
    db.session.flush()
    if shift:
        cash_service.record(shift, "expense", "out", amount, user, reference_type="expense",
                            reference_id=exp.id, description=f"{category}: {description}", check_balance=True)
    audit.log("expense.create", "expense", exp.id, f"مصروف {amount} - {category}: {description}", user=user)
    return exp


@transactional
def cancel_expense(expense_id, user, reason):
    exp = lock(Expense, expense_id)
    if exp is None:
        raise ValidationError("المصروف غير موجود")
    if exp.status != "active":
        raise BusinessError("المصروف ملغى مسبقاً")
    if not reason:
        raise ValidationError("سبب الإلغاء مطلوب")
    if exp.payment_method == "cash":
        cash_service.reverse_reference("expense", exp.id, user, f"إلغاء مصروف: {reason}",
                                       reversal_type="expense_reversal")
    exp.status = "cancelled"
    exp.cancelled_at = utcnow_local()
    exp.cancelled_by_id = user.id
    exp.cancel_reason = reason[:255]
    audit.log("expense.cancel", "expense", exp.id, f"إلغاء مصروف {exp.amount}: {reason}", user=user)
    return exp
