import json
from datetime import date

from flask import Blueprint, abort, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import Attendance, Employee
from ..services import attendance_service
from ..utils.decorators import permission_required, run
from ..utils.helpers import period_from_args
from ..utils.validation import parse_date_arg, req_date, req_int, req_str, req_time

bp = Blueprint("attendance", __name__, url_prefix="/attendance")


@bp.route("/check-in", methods=["POST"])
@login_required
@permission_required("attendance.self")
def check_in():
    run(lambda: attendance_service.check_in(current_user), "تم تسجيل حضورك بنجاح")
    return redirect(request.referrer or url_for("dashboard.index"))


@bp.route("/check-out", methods=["POST"])
@login_required
@permission_required("attendance.self")
def check_out():
    run(lambda: attendance_service.check_out(current_user), "تم تسجيل انصرافك بنجاح")
    return redirect(request.referrer or url_for("dashboard.index"))


@bp.route("/my")
@login_required
@permission_required("attendance.self")
def my():
    emp = current_user.employee
    if emp is None:
        abort(404)
    year, month = period_from_args()
    return render_template("attendance/monthly.html", emp=emp, year=year, month=month,
                           summary=attendance_service.monthly_summary(emp.id, year, month), self_view=True,
                           today_rec=attendance_service.today_record(emp.id))


@bp.route("/")
@login_required
@permission_required("attendance.view", "attendance.manage")
def index():
    day = parse_date_arg(request.args.get("date"), date.today())
    employees = db.session.query(Employee).filter(Employee.status != "resigned").order_by(Employee.emp_no).all()
    records = {a.employee_id: a for a in db.session.query(Attendance).filter_by(work_date=day).all()}
    counts = {}
    for a in records.values():
        counts[a.status] = counts.get(a.status, 0) + 1
    return render_template("attendance/index.html", day=day, employees=employees, records=records, counts=counts,
                           is_workday=attendance_service.is_workday(day))


@bp.route("/save", methods=["POST"])
@login_required
@permission_required("attendance.manage")
def save():
    f = request.form

    def action():
        return attendance_service.save_manual(
            req_int(f, "employee_id", "الموظف"), req_date(f, "work_date", "التاريخ"), f.get("status"),
            req_time(f, "check_in", "وقت الحضور"), req_time(f, "check_out", "وقت الانصراف"),
            req_str(f, "notes", "ملاحظات", 255, False), current_user, req_str(f, "reason", "سبب التعديل", 255, False))
    run(action, "تم حفظ سجل الحضور")
    return redirect(request.referrer or url_for("attendance.index"))


@bp.route("/mark-absent", methods=["POST"])
@login_required
@permission_required("attendance.manage")
def mark_absent():
    count, _ = run(lambda: attendance_service.mark_absentees(req_date(request.form, "date", "التاريخ"), current_user))
    if count is not None:
        from flask import flash
        flash(f"تم تسجيل الغياب لـ {count} موظف", "success")
    return redirect(request.referrer or url_for("attendance.index"))


@bp.route("/employee/<int:emp_id>")
@login_required
@permission_required("attendance.view", "attendance.manage")
def monthly(emp_id):
    emp = db.get_or_404(Employee, emp_id)
    year, month = period_from_args()
    return render_template("attendance/monthly.html", emp=emp, year=year, month=month,
                           summary=attendance_service.monthly_summary(emp.id, year, month), self_view=False)


@bp.route("/<int:att_id>/history")
@login_required
@permission_required("attendance.view", "attendance.manage")
def history(att_id):
    att = db.get_or_404(Attendance, att_id)
    rows = []
    for h in att.history:
        rows.append({"h": h, "old": json.loads(h.old_values or "{}"), "new": json.loads(h.new_values or "{}")})
    return render_template("attendance/history.html", att=att, rows=rows)
