from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from ..extensions import db
from ..models import Advance, Bonus, Employee, Salary, SalaryDeduction
from ..services import export_service, payroll_service
from ..utils.decorators import permission_required, run
from ..utils.helpers import period_from_args
from ..utils.validation import req_choice, req_date, req_int, req_money, req_str

bp = Blueprint("payroll", __name__, url_prefix="/payroll")


def _can_view_salary(salary):
    if current_user.has_perm("payroll.view"):
        return True
    return (current_user.has_perm("payroll.view_own") and current_user.employee_id == salary.employee_id
            and salary.status != "draft")


@bp.route("/")
@login_required
@permission_required("payroll.view")
def index():
    year, month = period_from_args()
    salaries = (db.session.query(Salary).join(Employee).filter(Salary.period_year == year, Salary.period_month == month)
                .order_by(Employee.emp_no).all())
    totals = {k: sum((getattr(s, k) for s in salaries), 0) for k in
              ("basic_salary", "allowances", "bonuses", "absence_deduction", "late_deduction",
               "other_deductions", "advances_deduction", "net_salary", "paid_amount")}
    totals["remaining"] = totals["net_salary"] - totals["paid_amount"]
    return render_template("payroll/index.html", year=year, month=month, salaries=salaries, totals=totals)


@bp.route("/generate", methods=["POST"])
@login_required
@permission_required("payroll.manage")
def generate():
    f = request.form
    res, _ = run(lambda: payroll_service.generate(req_int(f, "year", "السنة"), req_int(f, "month", "الشهر"),
                                                   current_user))
    if res:
        flash(f"تم إعداد الرواتب: جديد {res['created']}، أعيد حسابه {res['updated']}، معتمد مسبقاً (لم يتغير) {res['skipped']}",
              "success")
    return redirect(url_for("payroll.index", year=f.get("year"), month=f.get("month")))


@bp.route("/<int:sid>")
@login_required
def view(sid):
    s = db.get_or_404(Salary, sid)
    if not _can_view_salary(s):
        abort(403)
    bonuses = db.session.query(Bonus).filter_by(salary_id=s.id).all()
    deductions = db.session.query(SalaryDeduction).filter_by(salary_id=s.id).all()
    from ..models import AdvanceRepayment
    reps = db.session.query(AdvanceRepayment).filter_by(salary_id=s.id).all()
    return render_template("payroll/view.html", s=s, bonuses=bonuses, deductions=deductions, reps=reps)


@bp.route("/<int:sid>/pdf")
@login_required
def pdf(sid):
    s = db.get_or_404(Salary, sid)
    if not _can_view_salary(s):
        abort(403)
    return Response(export_service.payslip_pdf(s), mimetype="application/pdf",
                    headers={"Content-Disposition": f"inline; filename=payslip-{s.employee.emp_no}-{s.period_label.replace('/', '-')}.pdf"})


@bp.route("/<int:sid>/approve", methods=["POST"])
@login_required
@permission_required("payroll.manage")
def approve(sid):
    run(lambda: payroll_service.approve(sid, current_user), "تم اعتماد الراتب وترحيل أقساط السلف")
    return redirect(request.referrer or url_for("payroll.view", sid=sid))


@bp.route("/approve-all", methods=["POST"])
@login_required
@permission_required("payroll.manage")
def approve_all():
    year, month = req_int(request.form, "year", "السنة"), req_int(request.form, "month", "الشهر")
    ids = [s.id for s in db.session.query(Salary).filter_by(period_year=year, period_month=month, status="draft")]
    ok = 0
    for sid in ids:
        _, err = run(lambda sid=sid: payroll_service.approve(sid, current_user))
        ok += 0 if err else 1
    flash(f"تم اعتماد {ok} كشف راتب", "success")
    return redirect(url_for("payroll.index", year=year, month=month))


@bp.route("/<int:sid>/unapprove", methods=["POST"])
@login_required
@permission_required("payroll.manage")
def unapprove(sid):
    run(lambda: payroll_service.unapprove(sid, current_user, request.form.get("reason", "").strip()),
        "تم إلغاء الاعتماد وإرجاع الكشف إلى مسودة")
    return redirect(url_for("payroll.view", sid=sid))


@bp.route("/<int:sid>/pay", methods=["POST"])
@login_required
@permission_required("payroll.pay")
def pay(sid):
    f = request.form
    run(lambda: payroll_service.pay(sid, req_money(f, "amount", "المبلغ", allow_zero=False), f.get("method", "cash"),
                                    current_user, req_str(f, "note", "ملاحظة", 255, False), f.get("request_token")),
        "تم تسجيل صرف الراتب")
    return redirect(url_for("payroll.view", sid=sid))


@bp.route("/my")
@login_required
@permission_required("payroll.view_own")
def my():
    emp = current_user.employee
    if emp is None:
        abort(404)
    salaries = (db.session.query(Salary).filter(Salary.employee_id == emp.id, Salary.status != "draft")
                .order_by(Salary.period_year.desc(), Salary.period_month.desc()).all())
    advances = db.session.query(Advance).filter_by(employee_id=emp.id).order_by(Advance.id.desc()).all()
    return render_template("payroll/my.html", emp=emp, salaries=salaries, advances=advances)


# ---------------- المكافآت والخصومات والسلف ----------------

@bp.route("/adjustments")
@login_required
@permission_required("payroll.adjustments", "payroll.view")
def adjustments():
    tab = request.args.get("tab", "bonuses")
    employees = db.session.query(Employee).filter(Employee.status != "resigned").order_by(Employee.full_name).all()
    emp_filter = request.args.get("employee", type=int)

    def q(model):
        qq = db.session.query(model)
        if emp_filter:
            qq = qq.filter(model.employee_id == emp_filter)
        return qq.order_by(model.id.desc()).limit(200).all()
    adv_total = db.session.query(func.coalesce(func.sum(Advance.amount - Advance.repaid_amount), 0)).filter(
        Advance.status == "active").scalar()
    return render_template("payroll/adjustments.html", tab=tab, employees=employees, emp_filter=emp_filter,
                           bonuses=q(Bonus), deductions=q(SalaryDeduction), advances=q(Advance), adv_total=adv_total)


@bp.route("/bonus", methods=["POST"])
@login_required
@permission_required("payroll.adjustments")
def add_bonus():
    f = request.form
    run(lambda: payroll_service.add_bonus(req_int(f, "employee_id", "الموظف"),
                                          req_choice(f, "bonus_type", "النوع", ("bonus", "allowance")),
                                          req_money(f, "amount", "المبلغ", allow_zero=False),
                                          req_date(f, "date", "التاريخ"), req_str(f, "reason", "السبب"), current_user),
        "تمت إضافة البند")
    return redirect(request.referrer or url_for("payroll.adjustments"))


@bp.route("/deduction", methods=["POST"])
@login_required
@permission_required("payroll.adjustments")
def add_deduction():
    f = request.form
    run(lambda: payroll_service.add_deduction(req_int(f, "employee_id", "الموظف"),
                                              req_money(f, "amount", "المبلغ", allow_zero=False),
                                              req_date(f, "date", "التاريخ"), req_str(f, "reason", "السبب"),
                                              current_user),
        "تمت إضافة الخصم")
    return redirect(request.referrer or url_for("payroll.adjustments", tab="deductions"))


@bp.route("/<kind>/<int:item_id>/cancel", methods=["POST"])
@login_required
@permission_required("payroll.adjustments")
def cancel_item(kind, item_id):
    if kind not in ("bonus", "deduction"):
        abort(404)
    run(lambda: payroll_service.cancel_item(kind, item_id, current_user, request.form.get("reason", "")),
        "تم إلغاء البند")
    return redirect(request.referrer or url_for("payroll.adjustments"))


@bp.route("/advance", methods=["POST"])
@login_required
@permission_required("payroll.adjustments")
def add_advance():
    f = request.form
    run(lambda: payroll_service.create_advance(
        req_int(f, "employee_id", "الموظف"), req_money(f, "amount", "مبلغ السلفة", allow_zero=False),
        req_money(f, "installment", "القسط الشهري", allow_zero=False), req_date(f, "date", "التاريخ"),
        req_str(f, "reason", "السبب", 255, False), f.get("method", "cash"), current_user, f.get("request_token")),
        "تم تسجيل السلفة")
    return redirect(url_for("payroll.adjustments", tab="advances"))


@bp.route("/advance/<int:aid>/cancel", methods=["POST"])
@login_required
@permission_required("payroll.adjustments")
def cancel_advance(aid):
    run(lambda: payroll_service.cancel_advance(aid, current_user, request.form.get("reason", "").strip()),
        "تم إلغاء السلفة")
    return redirect(url_for("payroll.adjustments", tab="advances"))
