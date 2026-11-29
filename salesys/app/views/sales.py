from flask import (Blueprint, Response, abort, current_app, flash, jsonify, redirect, render_template,
                   request, url_for)
from flask_login import current_user, login_required
from sqlalchemy import or_

from ..extensions import db
from ..utils.helpers import paginate
from ..models import Customer, Sale, User
from ..services import export_service, sales_service
from ..services import settings_service as settings
from ..utils.decorators import json_error, permission_required, run
from ..utils.validation import ValidationError, day_bounds, parse_date_arg, req_money, req_str

bp = Blueprint("sales", __name__, url_prefix="/sales")


def _get_sale_or_403(sale_id):
    sale = db.get_or_404(Sale, sale_id)
    if not sales_service.can_view_sale(current_user, sale):
        abort(403)
    return sale


@bp.route("/pos")
@login_required
@permission_required("sales.create")
def pos():
    edit_sale = None
    if request.args.get("edit"):
        if not current_user.has_perm("sales.edit"):
            abort(403)
        edit_sale = db.get_or_404(Sale, request.args.get("edit", type=int))
        if edit_sale.status != "completed":
            flash("لا يمكن تعديل فاتورة ملغاة", "warning")
            return redirect(url_for("sales.view", sale_id=edit_sale.id))
    customers = db.session.query(Customer).filter_by(is_active=True).order_by(Customer.name).all()
    return render_template("sales/pos.html", customers=customers, edit_sale=edit_sale,
                           tax_rate=settings.get("tax_rate"),
                           max_discount=None if current_user.has_perm("sales.discount_unlimited")
                           else settings.get("max_discount_percent"))


@bp.route("/api/create", methods=["POST"])
@login_required
@permission_required("sales.create")
def api_create():
    """إنشاء/تعديل فاتورة من شاشة نقطة البيع. جميع المبالغ يُعاد حسابها في الخادم."""
    payload = request.get_json(silent=True) or {}
    data = {
        "items": payload.get("items") or [],
        "payment_method": payload.get("payment_method"),
        "discount_type": payload.get("discount_type") or "amount",
        "discount_value": payload.get("discount_value") or 0,
        "customer_id": payload.get("customer_id") or None,
        "paid_now": payload.get("paid_now") or 0,
        "notes": payload.get("notes"),
        "request_token": payload.get("request_token"),
    }
    try:
        if payload.get("edit_sale_id"):
            reason = (payload.get("edit_reason") or "").strip()
            if len(reason) < 3:
                raise ValidationError("يجب توضيح سبب تعديل الفاتورة")
            sale = sales_service.edit_sale(int(payload["edit_sale_id"]), current_user, data, reason)
        else:
            sale = sales_service.create_sale(current_user, data)
    except ValidationError as e:
        return json_error(str(e))
    except (TypeError, ValueError):
        return json_error("بيانات الفاتورة غير صالحة")
    return jsonify({"ok": True, "sale_id": sale.id, "invoice_no": sale.invoice_no, "total": str(sale.total),
                    "print_url": url_for("sales.print_invoice", sale_id=sale.id),
                    "view_url": url_for("sales.view", sale_id=sale.id)})


@bp.route("/api/quote", methods=["POST"])
@login_required
@permission_required("sales.create")
def api_quote():
    """معاينة المجاميع محسوبة في الخادم (للعرض فقط)."""
    payload = request.get_json(silent=True) or {}
    try:
        from ..models import Product
        items = sales_service.normalize_items(payload.get("items"))
        lines = []
        for it in items:
            p = db.session.get(Product, it["product_id"])
            if p is None:
                raise ValidationError("منتج غير موجود")
            lines.append((it["quantity"], it["unit_price"] if it["unit_price"] is not None else p.sale_price))
        t = sales_service.compute_totals(lines, payload.get("discount_type") or "amount",
                                         payload.get("discount_value") or 0, settings.get("tax_rate"))
    except ValidationError as e:
        return json_error(str(e))
    except (TypeError, ValueError):
        return json_error("بيانات غير صالحة")
    return jsonify({"ok": True, **{k: str(v) for k, v in t.items()}})


@bp.route("/")
@login_required
@permission_required("sales.view_all", "sales.view_own")
def index():
    q = db.session.query(Sale)
    if not current_user.has_perm("sales.view_all"):
        q = q.filter(Sale.user_id == current_user.id)
    elif request.args.get("user"):
        q = q.filter(Sale.user_id == request.args.get("user", type=int))
    term = (request.args.get("q") or "").strip()
    if term:
        q = q.outerjoin(Customer).filter(or_(Sale.invoice_no.ilike(f"%{term}%"), Customer.name.ilike(f"%{term}%")))
    d_from, d_to = parse_date_arg(request.args.get("from")), parse_date_arg(request.args.get("to"))
    if d_from or d_to:
        start, end = day_bounds(d_from or d_to, d_to or d_from)
        q = q.filter(Sale.sale_date.between(start, end))
    if request.args.get("status"):
        q = q.filter(Sale.status == request.args["status"])
    if request.args.get("payment"):
        q = q.filter(Sale.payment_method == request.args["payment"])
    if request.args.get("due") == "1":
        q = q.filter(Sale.due_amount > 0, Sale.status == "completed")
    sort = request.args.get("sort", "new")
    order = {"new": Sale.id.desc(), "old": Sale.id.asc(), "total": Sale.total.desc()}.get(sort, Sale.id.desc())
    from sqlalchemy import func
    totals = q.filter(Sale.status == "completed").with_entities(
        func.count(Sale.id), func.coalesce(func.sum(Sale.total), 0), func.coalesce(func.sum(Sale.due_amount), 0)).one()
    page = paginate(q.order_by(order), per_page=current_app.config["ITEMS_PER_PAGE"])
    users = db.session.query(User).order_by(User.full_name).all() if current_user.has_perm("sales.view_all") else []
    return render_template("sales/index.html", page=page, users=users, totals=totals)


@bp.route("/<int:sale_id>")
@login_required
def view(sale_id):
    sale = _get_sale_or_403(sale_id)
    replaced_by = db.session.query(Sale).filter_by(replaces_id=sale.id).first()
    return render_template("sales/view.html", sale=sale, replaced_by=replaced_by)


@bp.route("/<int:sale_id>/print")
@login_required
def print_invoice(sale_id):
    sale = _get_sale_or_403(sale_id)
    return render_template("sales/print.html", sale=sale)


@bp.route("/<int:sale_id>/pdf")
@login_required
def pdf(sale_id):
    sale = _get_sale_or_403(sale_id)
    data = export_service.invoice_pdf(sale)
    return Response(data, mimetype="application/pdf",
                    headers={"Content-Disposition": f"inline; filename={sale.invoice_no}.pdf"})


@bp.route("/<int:sale_id>/cancel", methods=["POST"])
@login_required
@permission_required("sales.cancel")
def cancel(sale_id):
    run(lambda: sales_service.cancel_sale(sale_id, current_user, request.form.get("reason", "")),
        "تم إلغاء الفاتورة وإرجاع الكميات للمخزون وتسجيل القيود العكسية")
    return redirect(url_for("sales.view", sale_id=sale_id))


@bp.route("/<int:sale_id>/collect", methods=["POST"])
@login_required
@permission_required("customers.collect")
def collect(sale_id):
    def action():
        amount = req_money(request.form, "amount", "المبلغ", allow_zero=False)
        return sales_service.collect_payment(sale_id, amount, request.form.get("method", "cash"), current_user,
                                             req_str(request.form, "note", "ملاحظة", required=False),
                                             request.form.get("request_token"))
    run(action, "تم تسجيل التحصيل بنجاح")
    return redirect(url_for("sales.view", sale_id=sale_id))
