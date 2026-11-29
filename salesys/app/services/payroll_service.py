"""الرواتب والمكافآت والخصومات والسلف.

صافي الراتب = الراتب الأساسي + البدلات + المكافآت
              - خصومات الغياب - خصومات التأخير - الخصومات الأخرى - السلف
"""
from decimal import Decimal

from sqlalchemy import func

from ..extensions import db
from ..models import (Advance, AdvanceRepayment, Bonus, Employee, Salary, SalaryDeduction,
                      SalaryPayment, utcnow_local)
from ..utils.money import ZERO, q2
from . import BusinessError, ValidationError, audit, check_token, lock, transactional
from . import attendance_service, cash_service
from . import settings_service as settings


# ---------- قواعد الحساب (دوال نقية قابلة للاختبار) ----------

def daily_rate(basic):
    days = settings.get("working_days_per_month") or 26
    return Decimal(basic) / Decimal(days)


def hourly_rate(basic):
    return daily_rate(basic) / Decimal(str(attendance_service.work_hours_per_day()))


def absence_deduction(basic, unexcused, excused, leave):
    mode = settings.get("absence_deduction_mode")
    days = unexcused
    if settings.get("deduct_excused_absence"):
        days += excused
    if settings.get("deduct_leave"):
        days += leave
    if mode == "none" or days == 0:
        return ZERO
    if mode == "fixed":
        return q2(settings.get("absence_fixed_amount") * days)
    return q2(daily_rate(basic) * days * settings.get("absence_multiplier"))


def late_deduction(basic, late_minutes, late_count):
    mode = settings.get("late_deduction_mode")
    value = settings.get("late_deduction_value")
    if mode == "none" or late_minutes == 0:
        return ZERO
    if mode == "salary_rate":
        return q2(hourly_rate(basic) * Decimal(late_minutes) / Decimal(60) * settings.get("late_multiplier"))
    if mode == "fixed_per_hour":
        return q2(value * Decimal(late_minutes) / Decimal(60))
    if mode == "per_minute":
        return q2(value * late_minutes)
    if mode == "fixed_per_occurrence":
        return q2(value * late_count)
    return ZERO


def _period_bounds(year, month):
    return attendance_service.month_range(year, month)


def _period_items(model, date_col, employee_id, year, month, salary_id=None):
    start, end = _period_bounds(year, month)
    q = db.session.query(model).filter(model.employee_id == employee_id, model.status == "active",
                                       date_col.between(start, end))
    if salary_id:
        q = q.filter((model.salary_id.is_(None)) | (model.salary_id == salary_id))
    else:
        q = q.filter(model.salary_id.is_(None))
    return q.all()


def calculate(employee, year, month, salary=None):
    """يحسب مكونات الراتب كاملة بدون حفظ."""
    sid = salary.id if salary else None
    att = attendance_service.monthly_summary(employee.id, year, month)
    basic = q2(employee.basic_salary)
    bonuses_rows = _period_items(Bonus, Bonus.bonus_date, employee.id, year, month, sid)
    deductions_rows = _period_items(SalaryDeduction, SalaryDeduction.deduction_date, employee.id, year, month, sid)
    allowances = q2(employee.allowances + sum((b.amount for b in bonuses_rows if b.bonus_type == "allowance"), ZERO))
    bonuses = q2(sum((b.amount for b in bonuses_rows if b.bonus_type == "bonus"), ZERO))
    other = q2(sum((d.amount for d in deductions_rows), ZERO))
    absence = absence_deduction(basic, att["absent_unexcused"], att["absent_excused"], att["leave"])
    late = late_deduction(basic, att["late_minutes"], att["late_count"])

    _, end = _period_bounds(year, month)
    advance_plan = []
    for adv in (db.session.query(Advance).filter(Advance.employee_id == employee.id, Advance.status == "active",
                                                 Advance.advance_date <= end).order_by(Advance.id).all()):
        pending_elsewhere = db.session.query(func.coalesce(func.sum(AdvanceRepayment.amount), 0)).filter(
            AdvanceRepayment.advance_id == adv.id, AdvanceRepayment.status == "pending",
            AdvanceRepayment.salary_id != (sid or 0)).scalar()
        available = q2(adv.amount - adv.repaid_amount - q2(pending_elsewhere))
        amt = min(q2(adv.monthly_installment), available)
        if amt > 0:
            advance_plan.append((adv, amt))

    gross = q2(basic + allowances + bonuses)
    before_adv = q2(gross - absence - late - other)
    # لا نخصم من السلف أكثر من المتبقي من الراتب؛ يُرحَّل الباقي للشهور التالية
    room = max(before_adv, ZERO)
    final_plan = []
    for adv, amt in advance_plan:
        take = min(amt, room)
        if take > 0:
            final_plan.append((adv, take))
            room -= take
    advances_total = q2(sum((a for _, a in final_plan), ZERO))
    net = q2(before_adv - advances_total)
    notes = None
    if net < 0:
        notes = f"الخصومات تجاوزت المستحقات بمبلغ {-net}؛ تم تصفير الصافي"
        net = ZERO
    return {
        "basic_salary": basic, "allowances": allowances, "bonuses": bonuses,
        "absence_deduction": absence, "late_deduction": late, "other_deductions": other,
        "advances_deduction": advances_total, "net_salary": net, "notes": notes,
        "working_days": att["scheduled_workdays"], "present_days": att["present_days"],
        "absent_unexcused_days": att["absent_unexcused"], "absent_excused_days": att["absent_excused"],
        "leave_days": att["leave"], "late_count": att["late_count"], "late_minutes": att["late_minutes"],
        "_bonuses": bonuses_rows, "_deductions": deductions_rows, "_advances": final_plan,
    }


def _apply(salary, calc, user):
    for k, v in calc.items():
        if not k.startswith("_"):
            setattr(salary, k, v)
    salary.generated_by_id = user.id
    db.session.flush()
    # ربط المكافآت والخصومات بهذا الكشف
    for row in calc["_bonuses"] + calc["_deductions"]:
        row.salary_id = salary.id
    # استبدال أقساط السلف المعلّقة لهذا الكشف
    db.session.query(AdvanceRepayment).filter_by(salary_id=salary.id, status="pending").delete()
    for adv, amt in calc["_advances"]:
        db.session.add(AdvanceRepayment(advance_id=adv.id, salary_id=salary.id, amount=amt, status="pending"))
    if salary.paid_amount > salary.net_salary:
        raise BusinessError("المبلغ المدفوع يتجاوز صافي الراتب بعد إعادة الحساب")


def _validate_period(year, month):
    if not (1 <= month <= 12) or not (2000 <= year <= 2100):
        raise ValidationError("الفترة غير صالحة")


@transactional
def generate(year, month, user, employee_ids=None):
    """إعداد/إعادة حساب كشوف الرواتب (المسودات فقط) للفترة."""
    _validate_period(year, month)
    start, end = _period_bounds(year, month)
    q = db.session.query(Employee).filter(Employee.hire_date <= end)
    if employee_ids:
        q = q.filter(Employee.id.in_(employee_ids))
    else:
        q = q.filter(Employee.status != "resigned")
    created = updated = skipped = 0
    for emp in q.order_by(Employee.id).all():
        salary = db.session.query(Salary).filter_by(employee_id=emp.id, period_year=year,
                                                    period_month=month).first()
        if salary and salary.status != "draft":
            skipped += 1
            continue
        if salary is None:
            salary = Salary(employee_id=emp.id, period_year=year, period_month=month, status="draft")
            db.session.add(salary)
            db.session.flush()
            created += 1
        else:
            updated += 1
        _apply(salary, calculate(emp, year, month, salary), user)
    audit.log("payroll.generate", "salary", None, f"إعداد رواتب {year}/{month:02d}: جديد {created}، "
              f"محدّث {updated}، معتمد سابقاً {skipped}", user=user)
    return {"created": created, "updated": updated, "skipped": skipped}


def recalc_draft_if_exists(employee_id, year, month, user):
    salary = db.session.query(Salary).filter_by(employee_id=employee_id, period_year=year,
                                                period_month=month).first()
    if salary and salary.status == "draft":
        _apply(salary, calculate(salary.employee, year, month, salary), user)


def _ensure_period_not_locked(employee_id, day):
    salary = db.session.query(Salary).filter_by(employee_id=employee_id, period_year=day.year,
                                                period_month=day.month).first()
    if salary and salary.status not in ("draft", "cancelled"):
        raise BusinessError(f"راتب {day.year}/{day.month:02d} لهذا الموظف معتمد؛ لا يمكن إضافة/تعديل بنود عليه")


@transactional
def approve(salary_id, user):
    salary = lock(Salary, salary_id)
    if salary is None:
        raise ValidationError("كشف الراتب غير موجود")
    if salary.status != "draft":
        raise BusinessError("يمكن اعتماد المسودات فقط")
    # إعادة الحساب لحظة الاعتماد لضمان أحدث البيانات
    _apply(salary, calculate(salary.employee, salary.period_year, salary.period_month, salary), user)
    for rep in db.session.query(AdvanceRepayment).filter_by(salary_id=salary.id, status="pending").all():
        adv = lock(Advance, rep.advance_id)
        if rep.amount > adv.remaining:
            raise BusinessError("قسط السلفة يتجاوز المتبقي منها")
        adv.repaid_amount = q2(adv.repaid_amount + rep.amount)
        if adv.remaining <= 0:
            adv.status = "settled"
        rep.status = "posted"
    salary.status = "approved" if salary.net_salary > 0 else "paid"
    salary.approved_by_id = user.id
    salary.approved_at = utcnow_local()
    audit.log("payroll.approve", "salary", salary.id,
              f"اعتماد راتب {salary.employee.full_name} لشهر {salary.period_label}: صافي {salary.net_salary}",
              {"net": salary.net_salary}, user=user)
    return salary


@transactional
def unapprove(salary_id, user, reason):
    salary = lock(Salary, salary_id)
    if salary is None:
        raise ValidationError("كشف الراتب غير موجود")
    if salary.status not in ("approved", "paid") or salary.paid_amount > 0:
        raise BusinessError("لا يمكن إلغاء اعتماد راتب تم صرف مبالغ منه")
    if not reason:
        raise ValidationError("سبب إلغاء الاعتماد مطلوب")
    for rep in db.session.query(AdvanceRepayment).filter_by(salary_id=salary.id, status="posted").all():
        adv = lock(Advance, rep.advance_id)
        adv.repaid_amount = q2(adv.repaid_amount - rep.amount)
        if adv.status == "settled":
            adv.status = "active"
        rep.status = "pending"
    salary.status = "draft"
    salary.approved_by_id = None
    salary.approved_at = None
    audit.log("payroll.unapprove", "salary", salary.id, f"إلغاء اعتماد راتب {salary.employee.full_name} "
              f"لشهر {salary.period_label}: {reason}", user=user)
    return salary


@transactional
def pay(salary_id, amount, method, user, note=None, request_token=None):
    salary = lock(Salary, salary_id)
    if salary is None:
        raise ValidationError("كشف الراتب غير موجود")
    if salary.status not in ("approved", "partial"):
        raise BusinessError("يجب اعتماد الراتب قبل صرفه")
    amount = q2(amount)
    if amount <= 0:
        raise ValidationError("المبلغ يجب أن يكون أكبر من صفر")
    if amount > salary.remaining:
        raise ValidationError(f"المبلغ يتجاوز المتبقي من الراتب ({salary.remaining})")
    if method not in ("cash", "bank"):
        raise ValidationError("طريقة الصرف غير صالحة")
    token = check_token(SalaryPayment, request_token)
    shift = None
    if method == "cash":
        shift = cash_service.get_open_shift_for_user(user)
        if shift is None:
            raise BusinessError("الصرف النقدي يتطلب وردية صندوق مفتوحة باسمك")
    payment = SalaryPayment(salary_id=salary.id, amount=amount, method=method,
                            shift_id=shift.id if shift else None, paid_by_id=user.id, note=note,
                            request_token=token, paid_at=utcnow_local())
    db.session.add(payment)
    db.session.flush()
    if shift:
        cash_service.record(shift, "salary_payment", "out", amount, user, reference_type="salary_payment",
                            reference_id=payment.id, check_balance=True,
                            description=f"راتب {salary.employee.full_name} {salary.period_label}")
    salary.paid_amount = q2(salary.paid_amount + amount)
    salary.status = "paid" if salary.remaining <= 0 else "partial"
    audit.log("payroll.pay", "salary", salary.id, f"صرف {amount} من راتب {salary.employee.full_name} "
              f"({salary.period_label})", {"amount": amount, "method": method}, user=user)
    return payment


# ---------- المكافآت والخصومات والسلف ----------

@transactional
def add_bonus(employee_id, bonus_type, amount, bonus_date, reason, user):
    emp = db.session.get(Employee, employee_id)
    if emp is None:
        raise ValidationError("الموظف غير موجود")
    if bonus_type not in ("bonus", "allowance"):
        raise ValidationError("نوع غير صالح")
    if q2(amount) <= 0:
        raise ValidationError("المبلغ يجب أن يكون أكبر من صفر")
    if not reason:
        raise ValidationError("السبب مطلوب")
    _ensure_period_not_locked(emp.id, bonus_date)
    b = Bonus(employee_id=emp.id, bonus_type=bonus_type, amount=q2(amount), bonus_date=bonus_date,
              reason=reason, created_by_id=user.id, created_at=utcnow_local())
    db.session.add(b)
    db.session.flush()
    recalc_draft_if_exists(emp.id, bonus_date.year, bonus_date.month, user)
    audit.log("bonus.create", "bonus", b.id, f"{'مكافأة' if bonus_type == 'bonus' else 'بدل'} {b.amount} "
              f"لـ {emp.full_name}: {reason}", user=user)
    return b


@transactional
def add_deduction(employee_id, amount, deduction_date, reason, user, deduction_type="administrative"):
    emp = db.session.get(Employee, employee_id)
    if emp is None:
        raise ValidationError("الموظف غير موجود")
    if q2(amount) <= 0:
        raise ValidationError("المبلغ يجب أن يكون أكبر من صفر")
    if not reason:
        raise ValidationError("السبب مطلوب")
    _ensure_period_not_locked(emp.id, deduction_date)
    d = SalaryDeduction(employee_id=emp.id, amount=q2(amount), deduction_date=deduction_date, reason=reason,
                        deduction_type=deduction_type, created_by_id=user.id, created_at=utcnow_local())
    db.session.add(d)
    db.session.flush()
    recalc_draft_if_exists(emp.id, deduction_date.year, deduction_date.month, user)
    audit.log("deduction.create", "salary_deduction", d.id, f"خصم {d.amount} من {emp.full_name}: {reason}", user=user)
    return d


@transactional
def cancel_item(model_name, item_id, user, reason):
    model = {"bonus": Bonus, "deduction": SalaryDeduction}[model_name]
    item = lock(model, item_id)
    if item is None or item.status != "active":
        raise ValidationError("البند غير موجود أو ملغى")
    day = item.bonus_date if model is Bonus else item.deduction_date
    _ensure_period_not_locked(item.employee_id, day)
    item.status = "cancelled"
    item.salary_id = None
    db.session.flush()
    recalc_draft_if_exists(item.employee_id, day.year, day.month, user)
    audit.log(f"{model_name}.cancel", model_name, item.id, f"إلغاء بند بقيمة {item.amount}: {reason}", user=user)
    return item


@transactional
def create_advance(employee_id, amount, installment, advance_date, reason, method, user, request_token=None):
    emp = db.session.get(Employee, employee_id)
    if emp is None or emp.status != "active":
        raise ValidationError("الموظف غير موجود أو غير نشط")
    amount, installment = q2(amount), q2(installment)
    if amount <= 0 or installment <= 0:
        raise ValidationError("مبلغ السلفة والقسط الشهري يجب أن يكونا أكبر من صفر")
    if installment > amount:
        raise ValidationError("القسط الشهري لا يمكن أن يتجاوز مبلغ السلفة")
    if method not in ("cash", "bank"):
        raise ValidationError("طريقة الصرف غير صالحة")
    token = check_token(Advance, request_token)
    shift = None
    if method == "cash":
        shift = cash_service.get_open_shift_for_user(user)
        if shift is None:
            raise BusinessError("صرف السلفة نقداً يتطلب وردية صندوق مفتوحة باسمك")
    adv = Advance(employee_id=emp.id, amount=amount, monthly_installment=installment, advance_date=advance_date,
                  reason=reason, payment_method=method, shift_id=shift.id if shift else None,
                  request_token=token, created_by_id=user.id, created_at=utcnow_local())
    db.session.add(adv)
    db.session.flush()
    if shift:
        cash_service.record(shift, "advance", "out", amount, user, reference_type="advance", reference_id=adv.id,
                            description=f"سلفة {emp.full_name}", check_balance=True)
    recalc_draft_if_exists(emp.id, advance_date.year, advance_date.month, user)
    audit.log("advance.create", "advance", adv.id, f"سلفة {amount} لـ {emp.full_name}", user=user)
    return adv


@transactional
def cancel_advance(advance_id, user, reason):
    adv = lock(Advance, advance_id)
    if adv is None or adv.status != "active":
        raise ValidationError("السلفة غير موجودة أو غير نشطة")
    if adv.repaid_amount > 0 or db.session.query(AdvanceRepayment.id).filter(
            AdvanceRepayment.advance_id == adv.id, AdvanceRepayment.status != "cancelled").first():
        raise BusinessError("لا يمكن إلغاء سلفة بدأ استقطاع أقساطها في كشوف الرواتب")
    if not reason:
        raise ValidationError("سبب الإلغاء مطلوب")
    if adv.payment_method == "cash":
        cash_service.reverse_reference("advance", adv.id, user, f"إلغاء سلفة: {reason}",
                                       reversal_type="advance_reversal")
    adv.status = "cancelled"
    audit.log("advance.cancel", "advance", adv.id, f"إلغاء سلفة {adv.amount}: {reason}", user=user)
    return adv
