from ..extensions import db
from .base import MONEY, TimestampMixin, utcnow_local

MOVEMENT_TYPES = {
    "opening": "رصيد افتتاحي",
    "purchase": "إدخال (شراء)",
    "stock_in": "إدخال",
    "stock_out": "إخراج",
    "damage": "تالف",
    "adjustment": "تسوية جرد",
    "sale": "بيع",
    "sale_return": "إرجاع بيع (إلغاء فاتورة)",
}


class Category(db.Model):
    __tablename__ = "categories"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(64), unique=True, nullable=False)
    description = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_local)

    products = db.relationship("Product", back_populates="category")


class Product(TimestampMixin, db.Model):
    __tablename__ = "products"

    id = db.Column(db.Integer, primary_key=True)
    sku = db.Column(db.String(32), unique=True, nullable=False)
    barcode = db.Column(db.String(64), unique=True)
    name = db.Column(db.String(128), nullable=False, index=True)
    category_id = db.Column(db.Integer, db.ForeignKey("categories.id", ondelete="SET NULL"))
    unit = db.Column(db.String(16), nullable=False, default="قطعة")
    cost_price = db.Column(MONEY, nullable=False, default=0)
    sale_price = db.Column(MONEY, nullable=False, default=0)
    quantity = db.Column(db.Integer, nullable=False, default=0)
    min_stock = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    category = db.relationship("Category", back_populates="products")

    __table_args__ = (
        db.CheckConstraint("cost_price >= 0", name="ck_product_cost_nonneg"),
        db.CheckConstraint("sale_price >= 0", name="ck_product_price_nonneg"),
    )

    @property
    def is_low_stock(self):
        return self.quantity <= self.min_stock

    @property
    def stock_value(self):
        return self.cost_price * self.quantity


class StockMovement(db.Model):
    __tablename__ = "stock_movements"

    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id", ondelete="RESTRICT"), nullable=False, index=True)
    movement_type = db.Column(db.String(16), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)  # موجب للإدخال وسالب للإخراج
    balance_after = db.Column(db.Integer, nullable=False)
    unit_cost = db.Column(MONEY, nullable=False, default=0)
    reference_type = db.Column(db.String(32))
    reference_id = db.Column(db.Integer)
    note = db.Column(db.String(255))
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_local, index=True)

    product = db.relationship("Product")
    user = db.relationship("User")

    @property
    def type_label(self):
        return MOVEMENT_TYPES.get(self.movement_type, self.movement_type)
