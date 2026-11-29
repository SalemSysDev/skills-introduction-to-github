from datetime import date

from flask import Blueprint, current_app, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from ..extensions import db
from ..utils.helpers import paginate
from ..models import Expense
from ..models.cash import EXPENSE_CATEGORIES
from ..services import expense_service
from ..utils.decorators import permission_required, run
from ..utils.helpers import date_range_from_args
from ..utils.validation import req_date, req_money, req_str

bp = Blueprint("expenses", __name__, url_prefix="/expenses")


@bp.route("/")
@login_required
@permission_required("expenses.view", "expenses.manage")
def index():
    d_from, d_to = date_range_from_args()
    q = db.session.query(Expense).filter(Expense.expense_date.between(d_from, d_to))
    if request.args.get("category"):
        q = q.filter(Expense.category == request.args["category"])
    if request.args.get("status"):
        q = q.filter(Expense.status == request.args["status"])
    total = q.filter(Expense.status == "active").with_entities(func.coalesce(func.sum(Expense.amount), 0)).scalar()
    by_cat = (q.filter(Expense.status == "active").with_entities(Expense.category, func.sum(Expense.amount))
              .group_by(Expense.category).all())
    page = paginate(q.order_by(Expense.expense_date.desc(), Expense.id.desc()),
                       per_page=current_app.config["ITEMS_PER_PAGE"])
    return render_template("expenses/index.html", page=page, d_from=d_from, d_to=d_to, total=total, by_cat=by_cat,
                           categories=EXPENSE_CATEGORIES)


@bp.route("/create", methods=["POST"])
@login_required
@permission_required("expenses.manage")
def create():
    f = request.form
    run(lambda: expense_service.create_expense(
        req_str(f, "category", "التصنيف", 64), req_money(f, "amount", "المبلغ", allow_zero=False),
        req_date(f, "expense_date", "التاريخ", required=False, default=date.today()),
        req_str(f, "description", "الوصف"), f.get("payment_method", "cash"), current_user, f.get("request_token")),
        "تم تسجيل المصروف")
    return redirect(url_for("expenses.index"))


@bp.route("/<int:eid>/cancel", methods=["POST"])
@login_required
@permission_required("expenses.manage")
def cancel(eid):
    run(lambda: expense_service.cancel_expense(eid, current_user, request.form.get("reason", "").strip()),
        "تم إلغاء المصروف وتسجيل القيد العكسي")
    return redirect(url_for("expenses.index"))
