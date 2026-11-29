from flask import Blueprint, current_app, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_

from ..extensions import db
from ..utils.helpers import paginate
from ..models import Customer, CustomerPayment, Sale
from ..services import sales_service
from ..utils.decorators import permission_required, run
from ..utils.validation import req_money, req_str

bp = Blueprint("customers", __name__, url_prefix="/customers")


@bp.route("/")
@login_required
@permission_required("customers.view", "customers.manage")
def index():
    balance = (db.session.query(Sale.customer_id, func.sum(Sale.due_amount).label("due"))
               .filter(Sale.status == "completed").group_by(Sale.customer_id).subquery())
    q = db.session.query(Customer, func.coalesce(balance.c.due, 0)).outerjoin(balance, balance.c.customer_id == Customer.id)
    term = (request.args.get("q") or "").strip()
    if term:
        q = q.filter(or_(Customer.name.ilike(f"%{term}%"), Customer.phone.ilike(f"%{term}%")))
    if request.args.get("due") == "1":
        q = q.filter(balance.c.due > 0)
    page = paginate(q.order_by(Customer.name), per_page=current_app.config["ITEMS_PER_PAGE"])
    return render_template("customers/index.html", page=page)


@bp.route("/save", methods=["POST"])
@login_required
@permission_required("customers.manage")
def save():
    def action():
        f = request.form
        data = {"name": req_str(f, "name", "اسم العميل", 128), "phone": req_str(f, "phone", "الهاتف", 32, False),
                "address": req_str(f, "address", "العنوان", 255, False),
                "credit_limit": req_money(f, "credit_limit", "حد الائتمان", required=False),
                "notes": req_str(f, "notes", "ملاحظات", 255, False),
                "is_active": f.get("is_active", "1") in ("1", "on")}
        return sales_service.save_customer(data, current_user, f.get("id", type=int))
    run(action, "تم حفظ بيانات العميل")
    return redirect(request.referrer or url_for("customers.index"))


@bp.route("/<int:cid>")
@login_required
@permission_required("customers.view", "customers.manage")
def detail(cid):
    c = db.get_or_404(Customer, cid)
    sales = db.session.query(Sale).filter_by(customer_id=c.id).order_by(Sale.id.desc()).all()
    payments = db.session.query(CustomerPayment).filter_by(customer_id=c.id).order_by(CustomerPayment.id.desc()).all()
    return render_template("customers/detail.html", c=c, sales=sales, payments=payments,
                           balance=sales_service.customer_balance(c.id))
