"""إدارة المنتجات والمخزون وحركاته."""
from ..extensions import db
from ..models import Category, Product, SaleItem, StockMovement, utcnow_local
from ..utils.money import q2
from . import BusinessError, ValidationError, audit, lock, transactional

IN_TYPES = {"purchase", "stock_in"}
OUT_TYPES = {"stock_out", "damage"}


def add_movement(product, movement_type, qty_change, user, unit_cost=None, reference_type=None,
                 reference_id=None, note=None, allow_negative=False):
    """يطبّق تغيير الكمية ويسجّل الحركة (داخلية: المنتج يجب أن يكون مقفلاً)."""
    if qty_change == 0:
        return None
    new_qty = product.quantity + qty_change
    if new_qty < 0 and not allow_negative:
        raise BusinessError(f"الكمية المتوفرة من «{product.name}» ({product.quantity}) غير كافية")
    product.quantity = new_qty
    mv = StockMovement(product_id=product.id, movement_type=movement_type, quantity=qty_change,
                       balance_after=new_qty, unit_cost=q2(unit_cost if unit_cost is not None else product.cost_price),
                       reference_type=reference_type, reference_id=reference_id,
                       note=(note or "")[:255] or None, user_id=getattr(user, "id", None),
                       created_at=utcnow_local())
    db.session.add(mv)
    return mv


def _validate_product_fields(data):
    if not data.get("name"):
        raise ValidationError("اسم المنتج مطلوب")
    if not data.get("sku"):
        raise ValidationError("رمز المنتج (SKU) مطلوب")
    if data["sale_price"] < data["cost_price"]:
        # تحذير منطقي: البيع بأقل من التكلفة غالباً خطأ إدخال
        raise ValidationError("سعر البيع أقل من سعر الشراء. يرجى المراجعة.")


@transactional
def create_product(data, opening_qty, user):
    _validate_product_fields(data)
    if opening_qty < 0:
        raise ValidationError("الكمية الافتتاحية لا يمكن أن تكون سالبة")
    p = Product(**data, quantity=0)
    db.session.add(p)
    db.session.flush()
    if opening_qty:
        add_movement(p, "opening", opening_qty, user, note="رصيد افتتاحي")
    audit.log("product.create", "product", p.id, f"إضافة المنتج {p.name}", {**data, "opening_qty": opening_qty}, user=user)
    return p


@transactional
def update_product(product_id, data, user):
    p = lock(Product, product_id)
    if p is None:
        raise ValidationError("المنتج غير موجود")
    _validate_product_fields(data)
    before = {k: getattr(p, k) for k in data}
    for k, v in data.items():
        setattr(p, k, v)
    changes = {k: {"old": before[k], "new": v} for k, v in data.items() if before[k] != v}
    audit.log("product.update", "product", p.id, f"تعديل المنتج {p.name}", changes, user=user)
    return p


@transactional
def delete_product(product_id, user):
    """حذف نهائي فقط إذا لم يكن للمنتج أي مبيعات؛ وإلا يتم إيقافه للحفاظ على السجل التاريخي."""
    p = lock(Product, product_id)
    if p is None:
        raise ValidationError("المنتج غير موجود")
    used = db.session.query(SaleItem.id).filter_by(product_id=p.id).first()
    if used or p.quantity != 0:
        p.is_active = False
        audit.log("product.deactivate", "product", p.id, f"إيقاف المنتج {p.name} (له سجل مبيعات أو رصيد)", user=user)
        return "deactivated"
    db.session.query(StockMovement).filter_by(product_id=p.id).delete()
    audit.log("product.delete", "product", p.id, f"حذف المنتج {p.name}", user=user)
    db.session.delete(p)
    return "deleted"


@transactional
def adjust_stock(product_id, movement_type, quantity, user, unit_cost=None, note=None):
    """إدخال أو إخراج أو تسوية جرد.

    - purchase/stock_in: إضافة كمية (يُحدَّث سعر التكلفة بالمتوسط المرجّح عند الشراء).
    - stock_out/damage: إخراج كمية.
    - adjustment: ضبط الرصيد على الكمية الفعلية بعد الجرد.
    """
    p = lock(Product, product_id)
    if p is None:
        raise ValidationError("المنتج غير موجود")
    if movement_type not in IN_TYPES | OUT_TYPES | {"adjustment"}:
        raise ValidationError("نوع الحركة غير صالح")
    if quantity is None or quantity < 0 or (movement_type != "adjustment" and quantity == 0):
        raise ValidationError("الكمية يجب أن تكون أكبر من صفر")
    if movement_type in ("damage", "stock_out", "adjustment") and not note:
        raise ValidationError("يجب كتابة سبب/ملاحظة لهذه الحركة")

    if movement_type in IN_TYPES:
        if movement_type == "purchase" and unit_cost is not None:
            unit_cost = q2(unit_cost)
            old_qty = max(p.quantity, 0)
            total_qty = old_qty + quantity
            if total_qty > 0:
                p.cost_price = q2((p.cost_price * old_qty + unit_cost * quantity) / total_qty)
        mv = add_movement(p, movement_type, quantity, user, unit_cost=unit_cost, note=note)
    elif movement_type in OUT_TYPES:
        mv = add_movement(p, movement_type, -quantity, user, note=note)
    else:
        diff = quantity - p.quantity
        if diff == 0:
            raise BusinessError("الكمية الفعلية مطابقة للرصيد المسجل، لا حاجة للتسوية")
        mv = add_movement(p, "adjustment", diff, user, note=note, allow_negative=True)
    audit.log("stock.adjust", "product", p.id, f"{mv.type_label}: {mv.quantity} من {p.name}",
              {"type": movement_type, "qty": mv.quantity, "balance": p.quantity, "note": note}, user=user)
    return mv


@transactional
def save_category(name, description, user, category_id=None):
    if not name:
        raise ValidationError("اسم التصنيف مطلوب")
    cat = db.session.get(Category, category_id) if category_id else Category()
    if cat is None:
        raise ValidationError("التصنيف غير موجود")
    cat.name, cat.description = name, description
    db.session.add(cat)
    db.session.flush()
    audit.log("category.save", "category", cat.id, f"حفظ التصنيف {name}", user=user)
    return cat


def inventory_value():
    from sqlalchemy import func
    cost, retail = db.session.query(
        func.coalesce(func.sum(Product.cost_price * Product.quantity), 0),
        func.coalesce(func.sum(Product.sale_price * Product.quantity), 0),
    ).filter(Product.is_active.is_(True), Product.quantity > 0).one()
    return q2(cost), q2(retail)


def low_stock_products(limit=None):
    q = (db.session.query(Product).filter(Product.is_active.is_(True), Product.quantity <= Product.min_stock)
         .order_by(Product.quantity))
    return q.limit(limit).all() if limit else q.all()
