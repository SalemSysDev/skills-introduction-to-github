from datetime import date, timedelta

from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user, login_required
from sqlalchemy import func

from ..extensions import db
from ..models import Attendance, Employee, Sale, Salary, Shift
from ..services import attendance_service, inventory_service, report_service as rs
from ..utils.decorators import permission_required
from ..utils.money import q2

bp = Blueprint("dashboard", __name__)


@bp.route("/")
@login_required
def index():
    if current_user.has_perm("dashboard.admin"):
        return admin_dashboard()
    if current_user.has_perm("dashboard.manager"):
        return manager_dashboard()
    return employee_dashboard()


def _attendance_today():
    today = date.today()
    active = db.session.query(Employee).filter_by(status="active").count()
    rows = dict(db.session.query(Attendance.status, func.count(Attendance.id))
                .filter(Attendance.work_date == today).group_by(Attendance.status).all())
    present = rows.get("present", 0) + rows.get("late", 0)
    absent = rows.get("absent_excused", 0) + rows.get("absent_unexcused", 0)
    return {"active": active, "present": present, "late": rows.get("late", 0), "absent": absent,
            "leave": rows.get("leave", 0),
            "not_recorded": max(active - sum(rows.values()), 0)}


def admin_dashboard():
    today = date.today()
    month_start, year_start = today.replace(day=1), today.replace(month=1, day=1)
    k_today = rs.sales_kpis(today, today)
    k_month = rs.sales_kpis(month_start, today)
    k_year = rs.sales_kpis(year_start, today)
    pl_month = rs.profit_and_loss(month_start, today)
    cash_month = rs.cash_receipts(month_start, today)
    cash_today = rs.cash_receipts(today, today)
    payroll = rs.payroll_totals(month_start, today, include_draft=True)
    ss_month = rs.shortage_surplus(month_start, today)
    inv_cost, inv_retail = inventory_service.inventory_value()
    total_due = q2(db.session.query(func.coalesce(func.sum(Sale.due_amount), 0))
                   .filter(Sale.status == "completed").scalar())
    open_shifts = db.session.query(Shift).filter_by(status="open").all()
    compare = rs.compare_periods(month_start, today)
    return render_template(
        "dashboard/admin.html", k_today=k_today, k_month=k_month, k_year=k_year, pl=pl_month,
        cash_month=cash_month, cash_today=cash_today, payroll=payroll, ss=ss_month,
        inv_cost=inv_cost, inv_retail=inv_retail, total_due=total_due, att=_attendance_today(),
        employees_count=db.session.query(Employee).filter(Employee.status != "resigned").count(),
        open_shifts=open_shifts, low_stock=inventory_service.low_stock_products(8),
        top=rs.top_products(month_start, today, 5), compare=compare,
        recent_sales=db.session.query(Sale).order_by(Sale.id.desc()).limit(8).all())


def manager_dashboard():
    today = date.today()
    month_start = today.replace(day=1)
    return render_template(
        "dashboard/manager.html", k_today=rs.sales_kpis(today, today),
        k_month=rs.sales_kpis(month_start, today), att=_attendance_today(),
        by_employee=rs.report_sales_by_employee(month_start, today).rows,
        top=rs.top_products(month_start, today, 5), compare=rs.compare_periods(month_start, today),
        low_stock=inventory_service.low_stock_products(8),
        open_shifts=db.session.query(Shift).filter_by(status="open").all()
        if current_user.has_perm("cash.view_all") else None,
        recent_sales=db.session.query(Sale).order_by(Sale.id.desc()).limit(8).all())


def employee_dashboard():
    today = date.today()
    month_start = today.replace(day=1)
    emp = current_user.employee
    att_today = attendance_service.today_record(emp.id) if emp else None
    summary = attendance_service.monthly_summary(emp.id, today.year, today.month) if emp else None
    last_salary = None
    if emp and current_user.has_perm("payroll.view_own"):
        last_salary = (db.session.query(Salary).filter(Salary.employee_id == emp.id, Salary.status != "draft")
                       .order_by(Salary.period_year.desc(), Salary.period_month.desc()).first())
    return render_template(
        "dashboard/employee.html", k_today=rs.sales_kpis(today, today, current_user.id),
        k_month=rs.sales_kpis(month_start, today, current_user.id), att_today=att_today, summary=summary,
        last_salary=last_salary,
        my_sales=db.session.query(Sale).filter_by(user_id=current_user.id).order_by(Sale.id.desc()).limit(10).all())


@bp.route("/dashboard/api/sales-chart")
@login_required
@permission_required("dashboard.admin", "dashboard.manager", "sales.view_own")
def sales_chart():
    """بيانات الرسم البياني: آخر N يوم مقارنة بالفترة السابقة."""
    try:
        days = min(max(int(request.args.get("days", 30)), 7), 365)
    except ValueError:
        days = 30
    today = date.today()
    start = today - timedelta(days=days - 1)
    user_id = None if current_user.has_perm("dashboard.admin", "dashboard.manager") else current_user.id
    cur = {r["date"]: r for r in rs._daily_sales(start, today, user_id)}
    prev_start = start - timedelta(days=days)
    prev = {r["date"]: r for r in rs._daily_sales(prev_start, start - timedelta(days=1), user_id)}
    labels, totals, profits, previous = [], [], [], []
    for i in range(days):
        d = start + timedelta(days=i)
        pd = prev_start + timedelta(days=i)
        labels.append(d.strftime("%m-%d"))
        totals.append(float(cur.get(d, {}).get("total", 0)))
        profits.append(float(cur.get(d, {}).get("profit", 0)))
        previous.append(float(prev.get(pd, {}).get("total", 0)))
    k = rs.sales_kpis(start, today, user_id)
    return jsonify({"labels": labels, "totals": totals, "profits": profits, "previous": previous,
                    "payment": {"نقدي": float(k["cash"]), "بطاقة": float(k["card"]), "آجل": float(k["credit"])}})


@bp.route("/dashboard/api/monthly-chart")
@login_required
@permission_required("dashboard.admin")
def monthly_chart():
    today = date.today()
    labels, sales, expenses, profit = [], [], [], []
    y, m = today.year, today.month
    months = []
    for _ in range(12):
        months.append((y, m))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    for y, m in reversed(months):
        from ..utils.helpers import month_bounds
        a, b = month_bounds(y, m)
        pl = rs.profit_and_loss(a, b)
        labels.append(f"{rs.ARABIC_MONTHS[m - 1]} {y}")
        sales.append(float(pl["sales"]["total"]))
        expenses.append(float(pl["expenses"] + pl["salaries"]))
        profit.append(float(pl["net_profit"]))
    return jsonify({"labels": labels, "sales": sales, "expenses": expenses, "profit": profit})
