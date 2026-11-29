"""مركز التقارير والإحصائيات. كل تقرير يُرجع كائن Report موحّد يُعرض كـ HTML
أو يُصدَّر إلى PDF/Excel بنفس البيانات."""
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import case, func

from ..extensions import db
from ..models import (Attendance, CashTransaction, Employee, Expense, Product, Salary,
                      Sale, SaleItem, Shift, User)
from ..models.cash import CASH_TXN_TYPES
from ..utils.money import ZERO, q2
from ..utils.validation import day_bounds

ARABIC_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس",
                 "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]


@dataclass
class Col:
    key: str
    label: str
    kind: str = "text"  # text | money | int | percent | date | datetime


@dataclass
class Report:
    key: str
    title: str
    period_label: str
    columns: list
    rows: list
    totals: dict = None
    summary: list = field(default_factory=list)  # [(label, value, kind)]
    chart: dict = None  # {"type","labels","datasets":[{"label","data"}]}
    notes: str = None


def _sum(rows, *keys):
    out = {}
    for k in keys:
        total = sum((r.get(k) or 0 for r in rows), Decimal(0) if rows and isinstance(rows[0].get(k), Decimal) else 0)
        out[k] = q2(total) if isinstance(total, Decimal) else total
    return out


def period_label(d_from, d_to):
    return f"من {d_from:%Y-%m-%d} إلى {d_to:%Y-%m-%d}"


def completed_sales_q(d_from, d_to):
    start, end = day_bounds(d_from, d_to)
    return db.session.query(Sale).filter(Sale.status == "completed", Sale.sale_date.between(start, end))


# ---------------- مؤشرات مالية أساسية ----------------

def sales_kpis(d_from, d_to, user_id=None):
    start, end = day_bounds(d_from, d_to)
    q = db.session.query(
        func.count(Sale.id), func.coalesce(func.sum(Sale.total), 0), func.coalesce(func.sum(Sale.tax_amount), 0),
        func.coalesce(func.sum(Sale.cost_total), 0), func.coalesce(func.sum(Sale.discount_amount), 0),
        func.coalesce(func.sum(case((Sale.payment_method == "cash", Sale.total), else_=0)), 0),
        func.coalesce(func.sum(case((Sale.payment_method == "card", Sale.total), else_=0)), 0),
        func.coalesce(func.sum(case((Sale.payment_method == "credit", Sale.total), else_=0)), 0),
        func.coalesce(func.sum(Sale.due_amount), 0),
    ).filter(Sale.status == "completed", Sale.sale_date.between(start, end))
    if user_id:
        q = q.filter(Sale.user_id == user_id)
    count, total, tax, cost, disc, cash, card, credit, due = q.one()
    total, tax, cost = q2(total), q2(tax), q2(cost)
    revenue = q2(total - tax)
    return {"count": count, "total": total, "tax": tax, "revenue": revenue, "cost": cost,
            "gross_profit": q2(revenue - cost), "discount": q2(disc), "cash": q2(cash), "card": q2(card),
            "credit": q2(credit), "due": q2(due),
            "avg": q2(total / count) if count else ZERO}


def cash_receipts(d_from, d_to):
    """صافي المقبوضات النقدية الفعلية من المبيعات والتحصيلات (بعد القيود العكسية)."""
    start, end = day_bounds(d_from, d_to)
    rows = dict(db.session.query(CashTransaction.txn_type, func.sum(CashTransaction.amount))
                .filter(CashTransaction.created_at.between(start, end))
                .group_by(CashTransaction.txn_type).all())
    inflow = q2(rows.get("sale", 0)) + q2(rows.get("customer_payment", 0))
    reversals = q2(rows.get("sale_refund", 0)) + q2(rows.get("customer_payment_reversal", 0))
    return q2(inflow - reversals)


def expenses_total(d_from, d_to):
    return q2(db.session.query(func.coalesce(func.sum(Expense.amount), 0)).filter(
        Expense.status == "active", Expense.expense_date.between(d_from, d_to)).scalar())


def _months_in_range(d_from, d_to):
    out, y, m = [], d_from.year, d_from.month
    while (y, m) <= (d_to.year, d_to.month):
        out.append((y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def _salary_period_filter(d_from, d_to):
    keys = [y * 100 + m for y, m in _months_in_range(d_from, d_to)]
    return (Salary.period_year * 100 + Salary.period_month).in_(keys)


def payroll_totals(d_from, d_to, include_draft=False):
    statuses = ["approved", "partial", "paid"] + (["draft"] if include_draft else [])
    row = db.session.query(
        func.coalesce(func.sum(Salary.net_salary), 0),
        func.coalesce(func.sum(Salary.paid_amount), 0),
        func.coalesce(func.sum(Salary.absence_deduction + Salary.late_deduction + Salary.other_deductions), 0),
        func.coalesce(func.sum(Salary.advances_deduction), 0),
        func.coalesce(func.sum(Salary.basic_salary + Salary.allowances + Salary.bonuses), 0),
    ).filter(Salary.status.in_(statuses), _salary_period_filter(d_from, d_to)).one()
    return {"net": q2(row[0]), "paid": q2(row[1]), "deductions": q2(row[2]), "advances": q2(row[3]),
            "gross": q2(row[4])}


def shortage_surplus(d_from, d_to):
    start, end = day_bounds(d_from, d_to)
    row = db.session.query(func.coalesce(func.sum(Shift.shortage), 0), func.coalesce(func.sum(Shift.surplus), 0),
                           func.count(Shift.id)).filter(
        Shift.status == "closed", Shift.closed_at.between(start, end)).one()
    return {"shortage": q2(row[0]), "surplus": q2(row[1]), "count": row[2]}


def profit_and_loss(d_from, d_to):
    s = sales_kpis(d_from, d_to)
    exp = expenses_total(d_from, d_to)
    pay = payroll_totals(d_from, d_to)
    cash = shortage_surplus(d_from, d_to)
    # تكلفة الرواتب = إجمالي المستحقات قبل السلف (السلف ليست مصروفاً بل استرداد لمبلغ مدفوع مسبقاً)
    salary_cost = q2(pay["net"] + pay["advances"])
    net = q2(s["gross_profit"] - exp - salary_cost - cash["shortage"] + cash["surplus"])
    return {"sales": s, "expenses": exp, "salaries": salary_cost, "shortage": cash["shortage"],
            "surplus": cash["surplus"], "net_profit": net}


# ---------------- التقارير ----------------

def _daily_sales(d_from, d_to, user_id=None):
    start, end = day_bounds(d_from, d_to)
    day = func.date(Sale.sale_date)
    q = db.session.query(day, func.count(Sale.id), func.sum(Sale.total), func.sum(Sale.tax_amount),
                         func.sum(Sale.cost_total), func.sum(Sale.discount_amount),
                         func.sum(case((Sale.payment_method == "cash", Sale.total), else_=0)),
                         func.sum(case((Sale.payment_method == "card", Sale.total), else_=0)),
                         func.sum(case((Sale.payment_method == "credit", Sale.total), else_=0)),
                         ).filter(Sale.status == "completed", Sale.sale_date.between(start, end))
    if user_id:
        q = q.filter(Sale.user_id == user_id)
    out = []
    for d, cnt, total, tax, cost, disc, cash, card, credit in q.group_by(day).order_by(day).all():
        d = d if isinstance(d, date) else date.fromisoformat(str(d)[:10])
        total, tax, cost = q2(total), q2(tax), q2(cost)
        out.append({"date": d, "count": cnt, "total": total, "discount": q2(disc), "tax": tax,
                    "cash": q2(cash), "card": q2(card), "credit": q2(credit),
                    "cost": cost, "profit": q2(total - tax - cost)})
    return out


SALES_COLS = [Col("count", "عدد الفواتير", "int"), Col("total", "إجمالي المبيعات", "money"),
              Col("discount", "الخصومات", "money"), Col("tax", "الضريبة", "money"),
              Col("cash", "نقدي", "money"), Col("card", "بطاقة", "money"), Col("credit", "آجل", "money"),
              Col("cost", "التكلفة", "money"), Col("profit", "مجمل الربح", "money")]
SALES_SUM_KEYS = ("count", "total", "discount", "tax", "cash", "card", "credit", "cost", "profit")


def _rollup(daily, keyfunc, labelfunc):
    groups = OrderedDict()
    for r in daily:
        k = keyfunc(r["date"])
        g = groups.setdefault(k, {"period": labelfunc(r["date"]), **{s: (0 if s == "count" else ZERO) for s in SALES_SUM_KEYS}})
        for s in SALES_SUM_KEYS:
            g[s] += r[s]
    return list(groups.values())


def _sales_chart(rows, label_key):
    return {"type": "bar", "labels": [str(r[label_key]) for r in rows],
            "datasets": [{"label": "المبيعات", "data": [float(r["total"]) for r in rows]},
                         {"label": "مجمل الربح", "data": [float(r["profit"]) for r in rows]}]}


def report_sales_daily(d_from, d_to, **_):
    rows = _daily_sales(d_from, d_to)
    return Report("sales_daily", "تقرير المبيعات اليومية", period_label(d_from, d_to),
                  [Col("date", "التاريخ", "date")] + SALES_COLS, rows, _sum(rows, *SALES_SUM_KEYS),
                  chart=_sales_chart(rows, "date"))


def report_sales_monthly(d_from, d_to, **_):
    rows = _rollup(_daily_sales(d_from, d_to), lambda d: (d.year, d.month),
                   lambda d: f"{ARABIC_MONTHS[d.month - 1]} {d.year}")
    return Report("sales_monthly", "تقرير المبيعات الشهرية", period_label(d_from, d_to),
                  [Col("period", "الشهر")] + SALES_COLS, rows, _sum(rows, *SALES_SUM_KEYS),
                  chart=_sales_chart(rows, "period"))


def report_sales_yearly(d_from, d_to, **_):
    rows = _rollup(_daily_sales(d_from, d_to), lambda d: d.year, lambda d: str(d.year))
    return Report("sales_yearly", "تقرير المبيعات السنوية", period_label(d_from, d_to),
                  [Col("period", "السنة")] + SALES_COLS, rows, _sum(rows, *SALES_SUM_KEYS),
                  chart=_sales_chart(rows, "period"))


def _sales_by_user(d_from, d_to):
    start, end = day_bounds(d_from, d_to)
    q = (db.session.query(User.id, User.full_name, func.count(Sale.id),
                          func.coalesce(func.sum(case((Sale.status == "completed", Sale.total), else_=0)), 0),
                          func.coalesce(func.sum(case((Sale.status == "completed", Sale.total - Sale.tax_amount - Sale.cost_total), else_=0)), 0),
                          func.coalesce(func.sum(case((Sale.status == "cancelled", 1), else_=0)), 0),
                          func.coalesce(func.sum(case((Sale.status == "completed", Sale.discount_amount), else_=0)), 0))
         .join(Sale, Sale.user_id == User.id)
         .filter(Sale.sale_date.between(start, end))
         .group_by(User.id, User.full_name))
    out = []
    for uid, name, cnt, total, profit, cancelled, disc in q.all():
        completed = cnt - int(cancelled)
        out.append({"user_id": uid, "name": name, "count": completed, "cancelled": int(cancelled),
                    "total": q2(total), "discount": q2(disc), "profit": q2(profit),
                    "avg": q2(Decimal(total) / completed) if completed else ZERO})
    out.sort(key=lambda r: r["total"], reverse=True)
    return out


def report_sales_by_employee(d_from, d_to, **_):
    rows = _sales_by_user(d_from, d_to)
    grand = sum((r["total"] for r in rows), ZERO)
    for r in rows:
        r["share"] = q2(r["total"] * 100 / grand) if grand else ZERO
    cols = [Col("name", "الموظف"), Col("count", "عدد الفواتير", "int"), Col("total", "إجمالي المبيعات", "money"),
            Col("avg", "متوسط الفاتورة", "money"), Col("discount", "الخصومات", "money"),
            Col("profit", "مجمل الربح", "money"), Col("cancelled", "فواتير ملغاة", "int"),
            Col("share", "الحصة %", "percent")]
    return Report("sales_by_employee", "تقرير مبيعات الموظفين", period_label(d_from, d_to), cols, rows,
                  _sum(rows, "count", "total", "discount", "profit", "cancelled"),
                  chart={"type": "bar", "labels": [r["name"] for r in rows],
                         "datasets": [{"label": "المبيعات", "data": [float(r["total"]) for r in rows]}]})


def report_profit_loss(d_from, d_to, **_):
    pl = profit_and_loss(d_from, d_to)
    s = pl["sales"]
    rows = [
        {"item": "إجمالي المبيعات (شامل الضريبة)", "amount": s["total"]},
        {"item": "(-) ضريبة المبيعات", "amount": -s["tax"]},
        {"item": "= صافي الإيرادات", "amount": s["revenue"]},
        {"item": "(-) تكلفة البضاعة المباعة", "amount": -s["cost"]},
        {"item": "= مجمل الربح", "amount": s["gross_profit"]},
        {"item": "(-) المصروفات التشغيلية", "amount": -pl["expenses"]},
        {"item": "(-) الرواتب المعتمدة", "amount": -pl["salaries"]},
        {"item": "(-) العجز النقدي", "amount": -pl["shortage"]},
        {"item": "(+) الفائض النقدي", "amount": pl["surplus"]},
        {"item": "= صافي الربح / الخسارة", "amount": pl["net_profit"]},
    ]
    summary = [("عدد الفواتير", s["count"], "int"), ("إجمالي الخصومات الممنوحة", s["discount"], "money"),
               ("مبيعات آجلة غير محصلة", s["due"], "money"),
               ("هامش مجمل الربح", q2(s["gross_profit"] * 100 / s["revenue"]) if s["revenue"] else ZERO, "percent")]
    return Report("profit_loss", "تقرير الأرباح والخسائر", period_label(d_from, d_to),
                  [Col("item", "البند"), Col("amount", "المبلغ", "money")], rows, None, summary,
                  notes="الرواتب تُحتسب للأشهر الواقعة ضمن الفترة وبحالة معتمد/مدفوع.")


def report_expenses(d_from, d_to, **_):
    exps = (db.session.query(Expense).filter(Expense.expense_date.between(d_from, d_to))
            .order_by(Expense.expense_date, Expense.id).all())
    rows = [{"date": e.expense_date, "category": e.category, "description": e.description,
             "method": "نقدي" if e.payment_method == "cash" else "بنكي",
             "user": e.user.full_name if e.user else "", "status": "ملغى" if e.status != "active" else "معتمد",
             "amount": e.amount if e.status == "active" else ZERO} for e in exps]
    by_cat = defaultdict(lambda: ZERO)
    for r in rows:
        by_cat[r["category"]] += r["amount"]
    cols = [Col("date", "التاريخ", "date"), Col("category", "التصنيف"), Col("description", "الوصف"),
            Col("method", "طريقة الدفع"), Col("user", "المسجل"), Col("status", "الحالة"), Col("amount", "المبلغ", "money")]
    summary = [(f"إجمالي {k}", q2(v), "money") for k, v in sorted(by_cat.items(), key=lambda x: -x[1])]
    return Report("expenses", "تقرير المصروفات", period_label(d_from, d_to), cols, rows, _sum(rows, "amount"),
                  summary, chart={"type": "doughnut", "labels": list(by_cat.keys()),
                                  "datasets": [{"label": "المصروفات", "data": [float(v) for v in by_cat.values()]}]})


def report_payroll(d_from, d_to, **_):
    sal = (db.session.query(Salary).join(Employee).filter(_salary_period_filter(d_from, d_to),
                                                          Salary.status != "cancelled")
           .order_by(Salary.period_year, Salary.period_month, Employee.full_name).all())
    rows = [{"period": s.period_label, "emp_no": s.employee.emp_no, "name": s.employee.full_name,
             "basic": s.basic_salary, "allowances": s.allowances, "bonuses": s.bonuses,
             "absence": s.absence_deduction, "late": s.late_deduction, "other": s.other_deductions,
             "advances": s.advances_deduction, "net": s.net_salary, "paid": s.paid_amount,
             "remaining": s.remaining, "status": s.status_label} for s in sal]
    cols = [Col("period", "الشهر"), Col("emp_no", "الرقم الوظيفي"), Col("name", "الموظف"),
            Col("basic", "الأساسي", "money"), Col("allowances", "البدلات", "money"), Col("bonuses", "المكافآت", "money"),
            Col("absence", "خصم الغياب", "money"), Col("late", "خصم التأخير", "money"),
            Col("other", "خصومات أخرى", "money"), Col("advances", "السلف", "money"), Col("net", "الصافي", "money"),
            Col("paid", "المدفوع", "money"), Col("remaining", "المتبقي", "money"), Col("status", "الحالة")]
    return Report("payroll", "تقرير الرواتب", period_label(d_from, d_to), cols, rows,
                  _sum(rows, "basic", "allowances", "bonuses", "absence", "late", "other", "advances", "net",
                       "paid", "remaining"))


def report_attendance(d_from, d_to, **_):
    q = (db.session.query(Employee.id, Employee.emp_no, Employee.full_name,
                          func.sum(case((Attendance.status.in_(["present", "late"]), 1), else_=0)),
                          func.sum(case((Attendance.late_minutes > 0, 1), else_=0)),
                          func.coalesce(func.sum(Attendance.late_minutes), 0),
                          func.sum(case((Attendance.status == "absent_excused", 1), else_=0)),
                          func.sum(case((Attendance.status == "absent_unexcused", 1), else_=0)),
                          func.sum(case((Attendance.status == "leave", 1), else_=0)),
                          func.coalesce(func.sum(Attendance.worked_minutes), 0))
         .join(Attendance, Attendance.employee_id == Employee.id)
         .filter(Attendance.work_date.between(d_from, d_to))
         .group_by(Employee.id, Employee.emp_no, Employee.full_name).order_by(Employee.full_name))
    rows = []
    for _id, no, name, present, late_cnt, late_min, exc, unexc, leave, worked in q.all():
        rows.append({"emp_no": no, "name": name, "present": int(present or 0), "late_count": int(late_cnt or 0),
                     "late_minutes": int(late_min or 0), "absent_excused": int(exc or 0),
                     "absent_unexcused": int(unexc or 0), "leave": int(leave or 0),
                     "worked_hours": round(int(worked or 0) / 60, 1)})
    cols = [Col("emp_no", "الرقم الوظيفي"), Col("name", "الموظف"), Col("present", "أيام الحضور", "int"),
            Col("late_count", "مرات التأخير", "int"), Col("late_minutes", "دقائق التأخير", "int"),
            Col("absent_excused", "غياب بعذر", "int"), Col("absent_unexcused", "غياب بدون عذر", "int"),
            Col("leave", "إجازات", "int"), Col("worked_hours", "ساعات العمل")]
    return Report("attendance", "تقرير الحضور والغياب والتأخير", period_label(d_from, d_to), cols, rows,
                  _sum(rows, "present", "late_count", "late_minutes", "absent_excused", "absent_unexcused", "leave"))


def report_deductions(d_from, d_to, **_):
    sal = (db.session.query(Salary).join(Employee).filter(_salary_period_filter(d_from, d_to),
                                                          Salary.status != "cancelled")
           .order_by(Salary.period_year, Salary.period_month, Employee.full_name).all())
    rows = []
    for s in sal:
        total = s.absence_deduction + s.late_deduction + s.other_deductions + s.advances_deduction
        if total == 0:
            continue
        rows.append({"period": s.period_label, "name": s.employee.full_name,
                     "absent_days": s.absent_unexcused_days, "absence": s.absence_deduction,
                     "late_minutes": s.late_minutes, "late": s.late_deduction, "other": s.other_deductions,
                     "advances": s.advances_deduction, "total": q2(total), "status": s.status_label})
    cols = [Col("period", "الشهر"), Col("name", "الموظف"), Col("absent_days", "أيام الغياب", "int"),
            Col("absence", "خصم الغياب", "money"), Col("late_minutes", "دقائق التأخير", "int"),
            Col("late", "خصم التأخير", "money"), Col("other", "خصومات إدارية", "money"),
            Col("advances", "أقساط السلف", "money"), Col("total", "الإجمالي", "money"), Col("status", "حالة الكشف")]
    return Report("deductions", "تقرير الخصومات", period_label(d_from, d_to), cols, rows,
                  _sum(rows, "absent_days", "absence", "late_minutes", "late", "other", "advances", "total"))


def report_cash_shortage(d_from, d_to, **_):
    start, end = day_bounds(d_from, d_to)
    shifts = (db.session.query(Shift).filter(Shift.status == "closed", Shift.closed_at.between(start, end))
              .order_by(Shift.closed_at).all())
    rows = [{"id": s.id, "register": s.register.name, "user": s.user.full_name, "opened": s.opened_at,
             "closed": s.closed_at, "opening": s.opening_balance, "in": s.total_in, "out": s.total_out,
             "expected": s.expected_balance, "actual": s.actual_balance, "shortage": s.shortage,
             "surplus": s.surplus, "status": s.balance_status_label} for s in shifts]
    cols = [Col("id", "رقم الوردية", "int"), Col("register", "الصندوق"), Col("user", "المسؤول"),
            Col("opened", "الفتح", "datetime"), Col("closed", "الإغلاق", "datetime"),
            Col("opening", "الافتتاحي", "money"), Col("in", "المقبوضات", "money"), Col("out", "المدفوعات", "money"),
            Col("expected", "المتوقع", "money"), Col("actual", "الفعلي", "money"), Col("shortage", "العجز", "money"),
            Col("surplus", "الفائض", "money"), Col("status", "الحالة")]
    t = _sum(rows, "in", "out", "shortage", "surplus")
    by_user = defaultdict(lambda: [ZERO, ZERO])
    for r in rows:
        by_user[r["user"]][0] += r["shortage"]
        by_user[r["user"]][1] += r["surplus"]
    summary = [(f"{u}: عجز / فائض", f"{q2(a):,.2f} / {q2(b):,.2f}", "text") for u, (a, b) in by_user.items()]
    return Report("cash_shortage", "تقرير العجز والفائض", period_label(d_from, d_to), cols, rows, t, summary)


def report_cash_movements(d_from, d_to, **_):
    start, end = day_bounds(d_from, d_to)
    txns = (db.session.query(CashTransaction).filter(CashTransaction.created_at.between(start, end))
            .order_by(CashTransaction.id).all())
    rows = [{"id": t.id, "time": t.created_at, "register": t.register.name, "shift": t.shift_id,
             "type": t.type_label, "description": t.description or "",
             "in": t.amount if t.direction == "in" else ZERO, "out": t.amount if t.direction == "out" else ZERO,
             "user": t.user.full_name if t.user else ""} for t in txns]
    cols = [Col("id", "#", "int"), Col("time", "الوقت", "datetime"), Col("register", "الصندوق"),
            Col("shift", "الوردية", "int"), Col("type", "نوع الحركة"), Col("description", "البيان"),
            Col("in", "وارد", "money"), Col("out", "منصرف", "money"), Col("user", "المستخدم")]
    totals = _sum(rows, "in", "out")
    by_type = defaultdict(lambda: ZERO)
    for t in txns:
        by_type[CASH_TXN_TYPES.get(t.txn_type, t.txn_type)] += t.signed_amount
    summary = [(k, q2(v), "money") for k, v in by_type.items()]
    summary.append(("صافي الحركة", q2(totals["in"] - totals["out"]) if rows else ZERO, "money"))
    return Report("cash_movements", "تقرير حركة الصندوق", period_label(d_from, d_to), cols, rows, totals, summary)


def top_products(d_from, d_to, limit=10):
    start, end = day_bounds(d_from, d_to)
    q = (db.session.query(SaleItem.product_id, SaleItem.product_name, func.sum(SaleItem.quantity),
                          func.sum(SaleItem.line_total), func.sum(SaleItem.unit_cost * SaleItem.quantity))
         .join(Sale).filter(Sale.status == "completed", Sale.sale_date.between(start, end))
         .group_by(SaleItem.product_id, SaleItem.product_name)
         .order_by(func.sum(SaleItem.quantity).desc()))
    if limit:
        q = q.limit(limit)
    return [{"product_id": pid, "name": name, "qty": int(qty), "revenue": q2(rev), "cost": q2(cost),
             "profit": q2(q2(rev) - q2(cost))} for pid, name, qty, rev, cost in q.all()]


def report_top_products(d_from, d_to, **_):
    rows = top_products(d_from, d_to, limit=50)
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    cols = [Col("rank", "الترتيب", "int"), Col("name", "المنتج"), Col("qty", "الكمية المباعة", "int"),
            Col("revenue", "قيمة المبيعات", "money"), Col("cost", "التكلفة", "money"), Col("profit", "الربح", "money")]
    return Report("top_products", "تقرير المنتجات الأكثر مبيعاً", period_label(d_from, d_to), cols, rows,
                  _sum(rows, "qty", "revenue", "cost", "profit"),
                  chart={"type": "bar", "labels": [r["name"] for r in rows[:10]],
                         "datasets": [{"label": "الكمية", "data": [r["qty"] for r in rows[:10]]}]},
                  notes="قيمة المبيعات قبل خصم الفاتورة والضريبة.")


def report_employee_comparison(d_from, d_to, **_):
    sales = {r["user_id"]: r for r in _sales_by_user(d_from, d_to)}
    att = {}
    for emp_id, present, late, absent in (db.session.query(
            Attendance.employee_id,
            func.sum(case((Attendance.status.in_(["present", "late"]), 1), else_=0)),
            func.sum(case((Attendance.late_minutes > 0, 1), else_=0)),
            func.sum(case((Attendance.status == "absent_unexcused", 1), else_=0)))
            .filter(Attendance.work_date.between(d_from, d_to)).group_by(Attendance.employee_id).all()):
        att[emp_id] = (int(present or 0), int(late or 0), int(absent or 0))
    start, end = day_bounds(d_from, d_to)
    short = dict(db.session.query(Shift.user_id, func.sum(Shift.shortage)).filter(
        Shift.status == "closed", Shift.closed_at.between(start, end)).group_by(Shift.user_id).all())
    rows = []
    for u in db.session.query(User).filter(User.employee_id.isnot(None)).all():
        s = sales.get(u.id, {})
        p, l, a = att.get(u.employee_id, (0, 0, 0))
        rows.append({"name": u.full_name, "count": s.get("count", 0), "total": s.get("total", ZERO),
                     "avg": s.get("avg", ZERO), "profit": s.get("profit", ZERO), "present": p, "late": l,
                     "absent": a, "shortage": q2(short.get(u.id) or 0)})
    rows.sort(key=lambda r: r["total"], reverse=True)
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    cols = [Col("rank", "الترتيب", "int"), Col("name", "الموظف"), Col("count", "الفواتير", "int"),
            Col("total", "المبيعات", "money"), Col("avg", "متوسط الفاتورة", "money"), Col("profit", "مجمل الربح", "money"),
            Col("present", "أيام الحضور", "int"), Col("late", "مرات التأخير", "int"),
            Col("absent", "غياب بدون عذر", "int"), Col("shortage", "عجز الصندوق", "money")]
    return Report("employee_comparison", "مقارنة أداء الموظفين", period_label(d_from, d_to), cols, rows,
                  _sum(rows, "count", "total", "profit", "shortage"),
                  chart={"type": "bar", "labels": [r["name"] for r in rows],
                         "datasets": [{"label": "المبيعات", "data": [float(r["total"]) for r in rows]},
                                      {"label": "مجمل الربح", "data": [float(r["profit"]) for r in rows]}]})


def report_inventory(d_from=None, d_to=None, **_):
    products = db.session.query(Product).filter(Product.is_active.is_(True)).order_by(Product.name).all()
    rows = [{"sku": p.sku, "name": p.name, "category": p.category.name if p.category else "",
             "qty": p.quantity, "min": p.min_stock, "cost": p.cost_price, "price": p.sale_price,
             "value": q2(p.cost_price * max(p.quantity, 0)), "retail": q2(p.sale_price * max(p.quantity, 0)),
             "state": "منخفض" if p.is_low_stock else "متوفر"} for p in products]
    cols = [Col("sku", "الرمز"), Col("name", "المنتج"), Col("category", "التصنيف"), Col("qty", "الكمية", "int"),
            Col("min", "حد الطلب", "int"), Col("cost", "سعر الشراء", "money"), Col("price", "سعر البيع", "money"),
            Col("value", "قيمة المخزون (تكلفة)", "money"), Col("retail", "القيمة البيعية", "money"),
            Col("state", "الحالة")]
    t = _sum(rows, "qty", "value", "retail")
    return Report("inventory", "تقرير المخزون وقيمته", f"حتى تاريخ {date.today():%Y-%m-%d}", cols, rows, t,
                  [("عدد المنتجات منخفضة المخزون", sum(1 for r in rows if r["state"] == "منخفض"), "int"),
                   ("الربح المتوقع من المخزون", q2(t["retail"] - t["value"]) if rows else ZERO, "money")])


REPORTS = OrderedDict([
    ("sales_daily", ("تقرير المبيعات اليومية", "reports.sales", "bi-calendar-day", report_sales_daily)),
    ("sales_monthly", ("تقرير المبيعات الشهرية", "reports.sales", "bi-calendar-month", report_sales_monthly)),
    ("sales_yearly", ("تقرير المبيعات السنوية", "reports.sales", "bi-calendar3", report_sales_yearly)),
    ("sales_by_employee", ("مبيعات كل موظف", "reports.sales", "bi-person-badge", report_sales_by_employee)),
    ("top_products", ("المنتجات الأكثر مبيعاً", "reports.sales", "bi-trophy", report_top_products)),
    ("employee_comparison", ("مقارنة أداء الموظفين", "reports.sales", "bi-bar-chart-steps", report_employee_comparison)),
    ("profit_loss", ("الأرباح والخسائر", "reports.financial", "bi-graph-up-arrow", report_profit_loss)),
    ("expenses", ("تقرير المصروفات", "reports.financial", "bi-receipt", report_expenses)),
    ("payroll", ("تقرير الرواتب", "reports.hr", "bi-wallet2", report_payroll)),
    ("attendance", ("الغياب والتأخير", "reports.hr", "bi-clock-history", report_attendance)),
    ("deductions", ("تقرير الخصومات", "reports.hr", "bi-dash-circle", report_deductions)),
    ("cash_shortage", ("العجز والفائض", "reports.cash", "bi-exclamation-diamond", report_cash_shortage)),
    ("cash_movements", ("حركة الصندوق", "reports.cash", "bi-cash-stack", report_cash_movements)),
    ("inventory", ("المخزون وقيمته", "reports.inventory", "bi-box-seam", report_inventory)),
])


def build(key, d_from, d_to):
    title, perm, icon, fn = REPORTS[key]
    return fn(d_from, d_to)


def compare_periods(cur_from, cur_to):
    """مقارنة الفترة الحالية بالفترة السابقة المماثلة في الطول."""
    length = (cur_to - cur_from).days + 1
    prev_to = cur_from - timedelta(days=1)
    prev_from = prev_to - timedelta(days=length - 1)
    cur, prev = sales_kpis(cur_from, cur_to), sales_kpis(prev_from, prev_to)

    def change(a, b):
        if not b:
            return None
        return q2((Decimal(a) - Decimal(b)) * 100 / Decimal(b))
    return {"current": cur, "previous": prev, "prev_from": prev_from, "prev_to": prev_to,
            "total_change": change(cur["total"], prev["total"]),
            "count_change": change(cur["count"], prev["count"]),
            "profit_change": change(cur["gross_profit"], prev["gross_profit"])}
