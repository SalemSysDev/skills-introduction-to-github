"""اختبارات حساب الرواتب والحضور والخصومات والسلف."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest

from app.extensions import db
from app.models import Advance, Attendance, AttendanceHistory, Salary
from app.services import (BusinessError, ValidationError, attendance_service, cash_service, payroll_service,
                          settings_service)

D = Decimal


def last_month():
    d = date.today().replace(day=1) - timedelta(days=1)
    return d.year, d.month


def att(emp, day, status, tin=None):
    db.session.add(Attendance(employee_id=emp.id, work_date=day, status=status,
                              check_in=datetime.combine(day, tin) if tin else None,
                              late_minutes=attendance_service.compute_late_minutes(datetime.combine(day, tin)) if tin else 0))
    db.session.commit()


def test_late_minutes_respect_grace_period(app):
    d = date.today()
    assert attendance_service.compute_late_minutes(datetime.combine(d, time(8, 15))) == 0   # ضمن السماح
    assert attendance_service.compute_late_minutes(datetime.combine(d, time(8, 16))) == 16  # من بداية الدوام
    assert attendance_service.compute_late_minutes(datetime.combine(d, time(7, 50))) == 0


def test_salary_formula_with_all_components(world):
    """
    الأساسي 2600، بدل ثابت 400، بدل متغير 100، مكافأة 250
    أيام العمل الشهرية 26 → الأجر اليومي 100، الدوام 8 ساعات → أجر الساعة 12.5
    غياب بدون عذر 2 يوم → 200 ، غياب بعذر يوم (غير مخصوم افتراضياً)
    تأخير 30 + 60 دقيقة = 90 دقيقة → 1.5 ساعة × 12.5 = 18.75
    خصم إداري 50 ، سلفة 1000 بقسط 300
    الصافي = 2600 + 500 + 250 - 200 - 18.75 - 50 - 300 = 2781.25
    """
    w = world
    y, m = last_month()
    e = w["e1"]
    base = date(y, m, 1)
    att(e, base, "absent_unexcused")
    att(e, base + timedelta(days=1), "absent_unexcused")
    att(e, base + timedelta(days=2), "absent_excused")
    att(e, base + timedelta(days=3), "late", time(8, 30))
    att(e, base + timedelta(days=4), "late", time(9, 0))
    payroll_service.add_bonus(e.id, "allowance", D("100"), base, "بدل نقل إضافي", w["admin"])
    payroll_service.add_bonus(e.id, "bonus", D("250"), base, "تميز", w["admin"])
    payroll_service.add_deduction(e.id, D("50"), base, "مخالفة", w["admin"])
    payroll_service.create_advance(e.id, D("1000"), D("300"), base, "ظرف", "bank", w["admin"])

    payroll_service.generate(y, m, w["admin"])
    s = db.session.query(Salary).filter_by(employee_id=e.id, period_year=y, period_month=m).one()
    assert s.basic_salary == D("2600.00") and s.allowances == D("500.00") and s.bonuses == D("250.00")
    assert s.absence_deduction == D("200.00")
    assert s.late_deduction == D("18.75")
    assert s.other_deductions == D("50.00")
    assert s.advances_deduction == D("300.00")
    assert s.net_salary == D("2781.25")
    assert s.net_salary == s.gross - s.total_deductions

    # الاعتماد يرحّل قسط السلفة
    payroll_service.approve(s.id, w["admin"])
    adv = db.session.query(Advance).filter_by(employee_id=e.id).one()
    assert adv.repaid_amount == D("300.00") and adv.remaining == D("700.00")
    # لا يمكن تعديل الحضور أو إضافة بنود لشهر معتمد
    with pytest.raises(BusinessError):
        payroll_service.add_bonus(e.id, "bonus", D("10"), base, "x", w["admin"])
    with pytest.raises(BusinessError):
        attendance_service.save_manual(e.id, base, "present", time(8, 0), None, None, w["admin"], "تصحيح")
    # إعادة التوليد لا تغيّر الكشف المعتمد
    assert payroll_service.generate(y, m, w["admin"])["skipped"] >= 1


def test_deduction_rules_are_configurable(world):
    w = world
    y, m = last_month()
    e = w["e2"]  # أساسي 3000
    base = date(y, m, 1)
    att(e, base, "absent_unexcused")
    att(e, base + timedelta(days=1), "late", time(8, 20))
    att(e, base + timedelta(days=2), "late", time(8, 40))
    settings_service.set_many({"absence_deduction_mode": "fixed", "absence_fixed_amount": "75",
                               "late_deduction_mode": "fixed_per_occurrence", "late_deduction_value": "10"}, w["admin"])
    db.session.commit()
    payroll_service.generate(y, m, w["admin"])
    s = db.session.query(Salary).filter_by(employee_id=e.id).one()
    assert s.absence_deduction == D("75.00") and s.late_deduction == D("20.00")
    settings_service.set_many({"absence_deduction_mode": "daily_rate", "absence_multiplier": "2",
                               "late_deduction_mode": "per_minute", "late_deduction_value": "0.5"}, w["admin"])
    db.session.commit()
    payroll_service.generate(y, m, w["admin"])
    db.session.refresh(s)
    assert s.absence_deduction == D("230.77")  # 3000/26*2 = 230.769...
    assert s.late_deduction == D("30.00")      # (20+40) × 0.5
    settings_service.set_many({"deduct_excused_absence": "1", "late_deduction_mode": "none"}, w["admin"])
    att(e, base + timedelta(days=3), "absent_excused")
    db.session.commit()
    payroll_service.generate(y, m, w["admin"])
    db.session.refresh(s)
    assert s.absence_deduction == D("461.54") and s.late_deduction == D("0.00")


def test_net_salary_never_negative_and_advance_carries_over(world):
    w = world
    y, m = last_month()
    e = w["e2"]
    base = date(y, m, 1)
    payroll_service.add_deduction(e.id, D("2900"), base, "تلفيات", w["admin"])
    payroll_service.create_advance(e.id, D("500"), D("500"), base, None, "bank", w["admin"])
    payroll_service.generate(y, m, w["admin"])
    s = db.session.query(Salary).filter_by(employee_id=e.id).one()
    assert s.advances_deduction == D("100.00")  # المتاح بعد الخصومات فقط
    assert s.net_salary == D("0.00")


def test_salary_payment_partial_full_and_overpay_guard(world):
    w = world
    y, m = last_month()
    payroll_service.generate(y, m, w["admin"], [w["e2"].id])
    s = db.session.query(Salary).filter_by(employee_id=w["e2"].id).one()
    with pytest.raises(BusinessError):  # لا صرف قبل الاعتماد
        payroll_service.pay(s.id, D("100"), "bank", w["admin"])
    payroll_service.approve(s.id, w["admin"])
    shift = cash_service.open_shift(w["register"].id, w["admin"], D("5000"), w["admin"])
    payroll_service.pay(s.id, D("1000"), "cash", w["admin"], request_token="pay-1")
    assert s.status == "partial" and s.remaining == D("2000.00")
    assert cash_service.shift_totals(shift)["expected"] == D("4000.00")
    from app.services import DuplicateRequestError
    with pytest.raises(DuplicateRequestError):
        payroll_service.pay(s.id, D("1000"), "cash", w["admin"], request_token="pay-1")
    with pytest.raises(ValidationError):
        payroll_service.pay(s.id, D("2000.01"), "bank", w["admin"])
    payroll_service.pay(s.id, D("2000"), "bank", w["admin"])
    assert s.status == "paid" and s.remaining == D("0.00")
    with pytest.raises(BusinessError):
        payroll_service.unapprove(s.id, w["admin"], "خطأ")


def test_unapprove_restores_advance(world):
    w = world
    y, m = last_month()
    e = w["e1"]
    payroll_service.create_advance(e.id, D("600"), D("200"), date(y, m, 1), None, "bank", w["admin"])
    payroll_service.generate(y, m, w["admin"], [e.id])
    s = db.session.query(Salary).filter_by(employee_id=e.id).one()
    payroll_service.approve(s.id, w["admin"])
    adv = db.session.query(Advance).one()
    assert adv.repaid_amount == D("200.00")
    payroll_service.unapprove(s.id, w["admin"], "تصحيح حضور")
    assert adv.repaid_amount == D("0.00") and s.status == "draft"
    with pytest.raises(BusinessError):  # بدأ استقطاعها (قسط معلّق على مسودة)
        payroll_service.cancel_advance(adv.id, w["admin"], "إلغاء")


def test_attendance_edit_keeps_history_and_requires_reason(world):
    w = world
    day = date.today() - timedelta(days=1)
    a = attendance_service.save_manual(w["e1"].id, day, "present", time(8, 0), time(16, 0), None, w["admin"])
    assert a.status == "present" and a.worked_minutes == 480
    with pytest.raises(ValidationError):
        attendance_service.save_manual(w["e1"].id, day, "present", time(8, 45), time(16, 0), None, w["admin"])
    a = attendance_service.save_manual(w["e1"].id, day, "present", time(8, 45), time(16, 0), None, w["admin"],
                                       "نسي البصمة")
    assert a.status == "late" and a.late_minutes == 45  # الحالة تُحسب تلقائياً
    h = db.session.query(AttendanceHistory).filter_by(attendance_id=a.id).one()
    assert "08:00" in h.old_values and "08:45" in h.new_values and h.reason == "نسي البصمة"
    with pytest.raises(ValidationError):
        attendance_service.save_manual(w["e1"].id, date.today() + timedelta(days=1), "present", time(8, 0), None,
                                       None, w["admin"])


def test_self_check_in_once_per_day(world):
    w = world
    a = attendance_service.check_in(w["cashier"])
    assert a.check_in is not None and a.source == "self"
    with pytest.raises(BusinessError):
        attendance_service.check_in(w["cashier"])
    attendance_service.check_out(w["cashier"])
    with pytest.raises(BusinessError):
        attendance_service.check_out(w["cashier"])
    with pytest.raises(BusinessError):  # المدير ليس له ملف موظف
        attendance_service.check_in(w["admin"])
