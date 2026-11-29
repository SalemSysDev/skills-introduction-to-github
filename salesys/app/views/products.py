from flask import Blueprint, current_app, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from ..extensions import db
from ..utils.helpers import paginate
from ..models import Category, Product, StockMovement
from ..models.inventory import MOVEMENT_TYPES
from ..services import inventory_service
from ..utils.decorators import permission_required, run
from ..utils.validation import req_int, req_money, req_str

bp = Blueprint("products", __name__, url_prefix="/products")


def _product_form():
    f = request.form
    cat = req_int(f, "category_id", "التصنيف", required=False)
    return {
        "sku": req_str(f, "sku", "رمز المنتج", 32),
        "barcode": req_str(f, "barcode", "الباركود", 64, required=False),
        "name": req_str(f, "name", "اسم المنتج", 128),
        "category_id": cat,
        "unit": req_str(f, "unit", "الوحدة", 16, required=False) or "قطعة",
        "cost_price": req_money(f, "cost_price", "سعر الشراء"),
        "sale_price": req_money(f, "sale_price", "سعر البيع"),
        "min_stock": req_int(f, "min_stock", "حد إعادة الطلب", required=False, min_value=0, default=0),
        "is_active": f.get("is_active", "1") in ("1", "on"),
    }


@bp.route("/")
@login_required
@permission_required("products.view")
def index():
    q = db.session.query(Product)
    search = (request.args.get("q") or "").strip()
    if search:
        like = f"%{search}%"
        q = q.filter(or_(Product.name.ilike(like), Product.sku.ilike(like), Product.barcode.ilike(like)))
    if request.args.get("category"):
        q = q.filter(Product.category_id == request.args.get("category", type=int))
    status = request.args.get("status", "active")
    if status == "active":
        q = q.filter(Product.is_active.is_(True))
    elif status == "inactive":
        q = q.filter(Product.is_active.is_(False))
    elif status == "low":
        q = q.filter(Product.is_active.is_(True), Product.quantity <= Product.min_stock)
    sort = request.args.get("sort", "name")
    order = {"name": Product.name, "qty": Product.quantity, "price": Product.sale_price.desc(),
             "sku": Product.sku}.get(sort, Product.name)
    page = paginate(q.order_by(order), per_page=current_app.config["ITEMS_PER_PAGE"])
    cost, retail = inventory_service.inventory_value()
    return render_template("products/index.html", page=page, categories=db.session.query(Category).order_by(Category.name).all(),
                           inv_cost=cost, inv_retail=retail, movement_types=MOVEMENT_TYPES,
                           low_count=len(inventory_service.low_stock_products()))


@bp.route("/save", methods=["POST"])
@login_required
@permission_required("products.manage")
def save():
    pid = request.form.get("id", type=int)

    def action():
        data = _product_form()
        if pid:
            return inventory_service.update_product(pid, data, current_user)
        opening = req_int(request.form, "opening_qty", "الكمية الافتتاحية", required=False, min_value=0, default=0)
        return inventory_service.create_product(data, opening, current_user)
    run(action, "تم حفظ المنتج بنجاح")
    return redirect(request.referrer or url_for("products.index"))


@bp.route("/<int:pid>/delete", methods=["POST"])
@login_required
@permission_required("products.manage")
def delete(pid):
    result, _ = run(lambda: inventory_service.delete_product(pid, current_user))
    if result == "deleted":
        from flask import flash
        flash("تم حذف المنتج نهائياً", "success")
    elif result == "deactivated":
        from flask import flash
        flash("المنتج مرتبط بمبيعات أو لديه رصيد، لذلك تم إيقافه بدلاً من حذفه للحفاظ على السجلات", "warning")
    return redirect(url_for("products.index"))


@bp.route("/<int:pid>/adjust", methods=["POST"])
@login_required
@permission_required("inventory.adjust")
def adjust(pid):
    def action():
        f = request.form
        mtype = f.get("movement_type")
        qty = req_int(f, "quantity", "الكمية", min_value=0)
        cost = req_money(f, "unit_cost", "تكلفة الوحدة", required=False) if f.get("unit_cost") else None
        return inventory_service.adjust_stock(pid, mtype, qty, current_user, cost,
                                              req_str(f, "note", "الملاحظة", required=False))
    run(action, "تم تسجيل حركة المخزون")
    return redirect(request.referrer or url_for("products.index"))


@bp.route("/<int:pid>")
@login_required
@permission_required("products.view")
def detail(pid):
    p = db.get_or_404(Product, pid)
    moves = (db.session.query(StockMovement).filter_by(product_id=p.id).order_by(StockMovement.id.desc())
             .limit(100).all()) if current_user.has_perm("inventory.view_movements", "inventory.adjust") else []
    return render_template("products/detail.html", p=p, moves=moves, movement_types=MOVEMENT_TYPES,
                           categories=db.session.query(Category).order_by(Category.name).all())


@bp.route("/movements")
@login_required
@permission_required("inventory.view_movements", "inventory.adjust")
def movements():
    from ..utils.helpers import date_range_from_args
    from ..utils.validation import day_bounds
    d_from, d_to = date_range_from_args()
    start, end = day_bounds(d_from, d_to)
    q = db.session.query(StockMovement).filter(StockMovement.created_at.between(start, end))
    if request.args.get("type"):
        q = q.filter(StockMovement.movement_type == request.args["type"])
    if request.args.get("product"):
        q = q.filter(StockMovement.product_id == request.args.get("product", type=int))
    page = paginate(q.order_by(StockMovement.id.desc()), per_page=50)
    return render_template("products/movements.html", page=page, d_from=d_from, d_to=d_to,
                           movement_types=MOVEMENT_TYPES)


@bp.route("/categories", methods=["GET", "POST"])
@login_required
@permission_required("products.manage")
def categories():
    if request.method == "POST":
        run(lambda: inventory_service.save_category(
            req_str(request.form, "name", "اسم التصنيف", 64),
            req_str(request.form, "description", "الوصف", required=False),
            current_user, request.form.get("id", type=int)), "تم حفظ التصنيف")
        return redirect(url_for("products.categories"))
    cats = db.session.query(Category).order_by(Category.name).all()
    return render_template("products/categories.html", categories=cats)


@bp.route("/api/search")
@login_required
@permission_required("sales.create", "products.view")
def api_search():
    term = (request.args.get("q") or "").strip()
    q = db.session.query(Product).filter(Product.is_active.is_(True))
    if term:
        like = f"%{term}%"
        exact = db.session.query(Product).filter(Product.is_active.is_(True),
                                                 or_(Product.barcode == term, Product.sku == term)).first()
        if exact:
            return jsonify([_p_json(exact)])
        q = q.filter(or_(Product.name.ilike(like), Product.sku.ilike(like), Product.barcode.ilike(like)))
    return jsonify([_p_json(p) for p in q.order_by(Product.name).limit(20).all()])


def _p_json(p):
    return {"id": p.id, "sku": p.sku, "name": p.name, "price": str(p.sale_price), "qty": p.quantity,
            "unit": p.unit, "low": p.is_low_stock}
