from datetime import date

from flask import Blueprint, current_app, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_

from ..extensions import db
from ..utils.helpers import paginate
from ..models import Advance, Bonus, Employee, Salary, SalaryDeduction, Sale
from ..services import attendance_service, audit, transactional
from ..services import report_service as rs
from ..utils.decorators import permission_required, run
from ..utils.helpers import date_range_from_args
from ..utils.validation import ValidationError, req_choice, req_date, req_money, req_str

bp = Blueprint("employees", __name__, url_prefix="/employees")


@bp.route("/")
@login_required
@permission_required("employees.view", "employees.manage")
def index():
    q = db.session.query(Employee)
    term = (request.args.get("q") or "").strip()
    if term:
        q = q.filter(or_(Employee.full_name.ilike(f"%{term}%"), Employee.emp_no.ilike(f"%{term}%"),
                         Employee.phone.ilike(f"%{term}%")))
    status = request.args.get("status")
    if status:
        q = q.filter(Employee.status == status)
    page = paginate(q.order_by(Employee.emp_no), per_page=current_app.config["ITEMS_PER_PAGE"])
    stats = dict(db.session.query(Employee.status, func.count(Employee.id)).group_by(Employee.status).all())
    return render_template("employees/index.html", page=page, stats=stats,
                           show_salary=current_user.has_perm("payroll.view", "employees.manage"))


@transactional
def _save_employee(form, user, emp_id=None):
    data = {
        "emp_no": req_str(form, "emp_no", "الرقم الوظيفي", 32),
        "full_name": req_str(form, "full_name", "الاسم", 128),
        "phone": req_str(form, "phone", "الهاتف", 32, False),
        "national_id": req_str(form, "national_id", "رقم الهوية", 32, False),
        "job_title": req_str(form, "job_title", "الوظيفة", 64),
        "hire_date": req_date(form, "hire_date", "تاريخ التعيين"),
        "basic_salary": req_money(form, "basic_salary", "الراتب الأساسي"),
        "allowances": req_money(form, "allowances", "البدلات الثابتة", required=False),
        "status": req_choice(form, "status", "الحالة", ("active", "suspended", "resigned"), default="active"),
        "notes": req_str(form, "notes", "ملاحظات", 2000, False),
    }
    if data["hire_date"] > date.today():
        raise ValidationError("تاريخ التعيين لا يمكن أن يكون في المستقبل")
    if emp_id:
        emp = db.session.get(Employee, emp_id)
        if emp is None:
            raise ValidationError("الموظف غير موجود")
        before = {k: getattr(emp, k) for k in data}
        for k, v in data.items():
            setattr(emp, k, v)
        changes = {k: {"old": before[k], "new": v} for k, v in data.items() if before[k] != v}
        # إيقاف حساب المستخدم تلقائياً عند الاستقالة أو الإيقاف
        if emp.user and data["status"] != "active" and emp.user.active:
            emp.user.active = False
            changes["user_account"] = "تم إيقاف حساب الدخول"
        audit.log("employee.update", "employee", emp.id, f"تعديل بيانات {emp.full_name}", changes, user=user)
    else:
        if db.session.query(Employee.id).filter_by(emp_no=data["emp_no"]).first():
            raise ValidationError("الرقم الوظيفي مستخدم مسبقاً")
        emp = Employee(**data)
        db.session.add(emp)
        db.session.flush()
        audit.log("employee.create", "employee", emp.id, f"إضافة الموظف {emp.full_name}", data, user=user)
    return emp


@bp.route("/save", methods=["POST"])
@login_required
@permission_required("employees.manage")
def save():
    emp, _ = run(lambda: _save_employee(request.form, current_user, request.form.get("id", type=int)),
                 "تم حفظ بيانات الموظف")
    if emp:
        return redirect(url_for("employees.detail", emp_id=emp.id))
    return redirect(request.referrer or url_for("employees.index"))


@bp.route("/<int:emp_id>")
@login_required
@permission_required("employees.view", "employees.manage")
def detail(emp_id):
    emp = db.get_or_404(Employee, emp_id)
    d_from, d_to = date_range_from_args()
    today = date.today()
    can_pay = current_user.has_perm("payroll.view")
    sales_q = db.session.query(Sale).filter(Sale.employee_id == emp.id)
    sales_kpis = rs.sales_kpis(d_from, d_to, emp.user.id) if emp.user else None
    att = attendance_service.monthly_summary(emp.id, today.year, today.month)
    ctx = dict(emp=emp, d_from=d_from, d_to=d_to, sales_kpis=sales_kpis,
               recent_sales=sales_q.order_by(Sale.id.desc()).limit(20).all(), att=att, can_pay=can_pay)
    if can_pay:
        ctx.update(
            salaries=db.session.query(Salary).filter_by(employee_id=emp.id)
            .order_by(Salary.period_year.desc(), Salary.period_month.desc()).all(),
            bonuses=db.session.query(Bonus).filter_by(employee_id=emp.id).order_by(Bonus.id.desc()).all(),
            deductions=db.session.query(SalaryDeduction).filter_by(employee_id=emp.id)
            .order_by(SalaryDeduction.id.desc()).all(),
            advances=db.session.query(Advance).filter_by(employee_id=emp.id).order_by(Advance.id.desc()).all())
    return render_template("employees/detail.html", **ctx)
