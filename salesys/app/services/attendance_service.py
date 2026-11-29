"""الحضور والانصراف والغياب والتأخير."""
import calendar
import json
from datetime import date, datetime, time, timedelta

from ..extensions import db
from ..models import Attendance, AttendanceHistory, Employee, utcnow_local
from . import BusinessError, ValidationError, audit, transactional
from . import settings_service as settings

ABSENT_STATUSES = {"absent_excused", "absent_unexcused", "leave"}


def work_times():
    start = time.fromisoformat(settings.get("work_start"))
    end = time.fromisoformat(settings.get("work_end"))
    return start, end


def work_hours_per_day():
    start, end = work_times()
    minutes = (datetime.combine(date.today(), end) - datetime.combine(date.today(), start)).seconds // 60
    return max(minutes, 60) / 60


def compute_late_minutes(check_in: datetime):
    """التأخير يُحتسب من بداية الدوام إذا تجاوز فترة السماح."""
    start, _ = work_times()
    scheduled = datetime.combine(check_in.date(), start)
    minutes = int((check_in - scheduled).total_seconds() // 60)
    if minutes > settings.get("late_grace_minutes"):
        return minutes
    return 0


def compute_worked_minutes(check_in, check_out):
    if check_in and check_out and check_out > check_in:
        return int((check_out - check_in).total_seconds() // 60)
    return 0


def _snapshot(att):
    return {"status": att.status,
            "check_in": att.check_in.isoformat() if att.check_in else None,
            "check_out": att.check_out.isoformat() if att.check_out else None,
            "late_minutes": att.late_minutes, "notes": att.notes}


def today_record(employee_id, day=None):
    day = day or date.today()
    return db.session.query(Attendance).filter_by(employee_id=employee_id, work_date=day).first()


@transactional
def check_in(user):
    emp = user.employee
    if emp is None:
        raise BusinessError("حسابك غير مرتبط بملف موظف")
    if emp.status != "active":
        raise BusinessError("حالة الموظف لا تسمح بتسجيل الحضور")
    now = utcnow_local()
    att = today_record(emp.id, now.date())
    if att and att.check_in:
        raise BusinessError("تم تسجيل حضورك اليوم مسبقاً")
    if att and att.status in ABSENT_STATUSES:
        raise BusinessError("مسجل لك اليوم غياب/إجازة. راجع المدير لتعديل السجل.")
    late = compute_late_minutes(now)
    if att is None:
        att = Attendance(employee_id=emp.id, work_date=now.date(), source="self", created_by_id=user.id)
        db.session.add(att)
    att.check_in = now
    att.late_minutes = late
    att.status = "late" if late else "present"
    db.session.flush()
    audit.log("attendance.check_in", "attendance", att.id,
              f"حضور {emp.full_name} الساعة {now:%H:%M}" + (f" (تأخير {late} دقيقة)" if late else ""), user=user)
    return att


@transactional
def check_out(user):
    emp = user.employee
    if emp is None:
        raise BusinessError("حسابك غير مرتبط بملف موظف")
    now = utcnow_local()
    att = today_record(emp.id, now.date())
    if att is None or att.check_in is None:
        raise BusinessError("لم يتم تسجيل حضورك اليوم")
    if att.check_out:
        raise BusinessError("تم تسجيل انصرافك اليوم مسبقاً")
    att.check_out = now
    att.worked_minutes = compute_worked_minutes(att.check_in, now)
    audit.log("attendance.check_out", "attendance", att.id, f"انصراف {emp.full_name} الساعة {now:%H:%M}", user=user)
    return att


@transactional
def save_manual(employee_id, work_date, status, in_time, out_time, notes, user, reason=None):
    """إضافة أو تعديل سجل حضور من المدير مع حفظ سجل التعديلات."""
    from ..models.hr import ATTENDANCE_STATUSES
    emp = db.session.get(Employee, employee_id)
    if emp is None:
        raise ValidationError("الموظف غير موجود")
    if status not in ATTENDANCE_STATUSES:
        raise ValidationError("حالة الحضور غير صالحة")
    if work_date > date.today():
        raise ValidationError("لا يمكن تسجيل حضور لتاريخ مستقبلي")
    if work_date < emp.hire_date:
        raise ValidationError("التاريخ يسبق تاريخ تعيين الموظف")

    check_in_dt = check_out_dt = None
    late = worked = 0
    if status in ("present", "late"):
        if in_time is None:
            raise ValidationError("وقت الحضور مطلوب لحالة الحضور/التأخير")
        check_in_dt = datetime.combine(work_date, in_time)
        if out_time:
            check_out_dt = datetime.combine(work_date, out_time)
            if check_out_dt <= check_in_dt:
                raise ValidationError("وقت الانصراف يجب أن يكون بعد وقت الحضور")
        late = compute_late_minutes(check_in_dt)
        status = "late" if late else "present"
        worked = compute_worked_minutes(check_in_dt, check_out_dt)

    _ensure_period_open(emp.id, work_date)
    att = today_record(emp.id, work_date)
    is_new = att is None
    if is_new:
        att = Attendance(employee_id=emp.id, work_date=work_date, source="manual", created_by_id=user.id)
        db.session.add(att)
        old = None
    else:
        if not reason or len(reason.strip()) < 3:
            raise ValidationError("يجب توضيح سبب تعديل سجل الحضور")
        old = _snapshot(att)
    att.status, att.check_in, att.check_out = status, check_in_dt, check_out_dt
    att.late_minutes, att.worked_minutes = late, worked
    att.notes = (notes or "")[:255] or None
    db.session.flush()
    new = _snapshot(att)
    if not is_new:
        if old == new:
            raise BusinessError("لم يتم تغيير أي بيانات")
        db.session.add(AttendanceHistory(attendance_id=att.id, changed_by_id=user.id, changed_at=utcnow_local(),
                                         old_values=json.dumps(old, ensure_ascii=False),
                                         new_values=json.dumps(new, ensure_ascii=False), reason=reason.strip()[:255]))
    audit.log("attendance.manual" if is_new else "attendance.update", "attendance", att.id,
              f"{'تسجيل' if is_new else 'تعديل'} حضور {emp.full_name} ليوم {work_date}: {att.status_label}",
              {"old": old, "new": new, "reason": reason}, user=user)
    _recalc_draft_salary(emp.id, work_date, user)
    return att


def _ensure_period_open(employee_id, day):
    from ..models import Salary
    sal = db.session.query(Salary).filter_by(employee_id=employee_id, period_year=day.year,
                                             period_month=day.month).first()
    if sal and sal.status not in ("draft", "cancelled"):
        raise BusinessError("راتب هذا الشهر معتمد؛ لا يمكن تعديل الحضور إلا بعد إلغاء الاعتماد")


def _recalc_draft_salary(employee_id, day, user):
    from . import payroll_service
    payroll_service.recalc_draft_if_exists(employee_id, day.year, day.month, user)


def is_workday(day):
    return day.weekday() not in settings.weekend_days()


@transactional
def mark_absentees(day, user):
    """تسجيل غياب بدون عذر لكل موظف نشط لم يُسجَّل له أي سجل في يوم عمل."""
    if day > date.today():
        raise ValidationError("لا يمكن تسجيل غياب لتاريخ مستقبلي")
    if not is_workday(day):
        raise BusinessError("هذا اليوم عطلة أسبوعية حسب الإعدادات")
    existing = {a.employee_id for a in db.session.query(Attendance.employee_id).filter_by(work_date=day)}
    count = 0
    for emp in db.session.query(Employee).filter_by(status="active").all():
        if emp.id in existing or emp.hire_date > day:
            continue
        _ensure_period_open(emp.id, day)
        db.session.add(Attendance(employee_id=emp.id, work_date=day, status="absent_unexcused",
                                  source="manual", created_by_id=user.id, notes="تسجيل غياب تلقائي"))
        count += 1
        _recalc_draft_salary(emp.id, day, user)
    audit.log("attendance.mark_absent", "attendance", None, f"تسجيل غياب {count} موظف ليوم {day}", user=user)
    return count


def month_range(year, month):
    last = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last)


def monthly_summary(employee_id, year, month):
    start, end = month_range(year, month)
    records = (db.session.query(Attendance)
               .filter(Attendance.employee_id == employee_id, Attendance.work_date.between(start, end))
               .order_by(Attendance.work_date).all())
    s = {"present_days": 0, "late_count": 0, "late_minutes": 0, "absent_unexcused": 0,
         "absent_excused": 0, "leave": 0, "worked_minutes": 0, "records": records}
    for r in records:
        if r.status in ("present", "late"):
            s["present_days"] += 1
            s["worked_minutes"] += r.worked_minutes or 0
            if r.late_minutes:
                s["late_count"] += 1
                s["late_minutes"] += r.late_minutes
        elif r.status == "absent_unexcused":
            s["absent_unexcused"] += 1
        elif r.status == "absent_excused":
            s["absent_excused"] += 1
        elif r.status == "leave":
            s["leave"] += 1
    workdays = 0
    d = start
    today = date.today()
    while d <= end and d <= today:
        if is_workday(d):
            workdays += 1
        d += timedelta(days=1)
    s["scheduled_workdays"] = workdays
    s["unrecorded_days"] = max(workdays - len([r for r in records if is_workday(r.work_date)]), 0)
    return s
