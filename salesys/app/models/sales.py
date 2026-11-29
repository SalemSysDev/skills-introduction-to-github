from ..extensions import db
from .base import MONEY, TimestampMixin, utcnow_local

PAYMENT_METHODS = {"cash": "نقدي", "card": "بطاقة", "credit": "آجل"}
SALE_STATUSES = {"completed": "مكتملة", "cancelled": "ملغاة"}


class Customer(TimestampMixin, db.Model):
    __tablename__ = "customers"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(128), nullable=False, index=True)
    phone = db.Column(db.String(32), index=True)
    address = db.Column(db.String(255))
    credit_limit = db.Column(MONEY, nullable=False, default=0)  # 0 = بلا حد
    notes = db.Column(db.String(255))
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class Sale(TimestampMixin, db.Model):
    __tablename__ = "sales"

    id = db.Column(db.Integer, primary_key=True)
    invoice_no = db.Column(db.String(32), unique=True, nullable=False)
    sale_date = db.Column(db.DateTime, nullable=False, default=utcnow_local, index=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id", ondelete="RESTRICT"), index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id", ondelete="SET NULL"), index=True)
    shift_id = db.Column(db.Integer, db.ForeignKey("shifts.id", ondelete="SET NULL"), index=True)
    payment_method = db.Column(db.String(16), nullable=False)

    subtotal = db.Column(MONEY, nullable=False, default=0)
    discount_type = db.Column(db.String(8), nullable=False, default="amount")  # amount | percent
    discount_value = db.Column(MONEY, nullable=False, default=0)
    discount_amount = db.Column(MONEY, nullable=False, default=0)
    tax_rate = db.Column(db.Numeric(5, 2), nullable=False, default=0)
    tax_amount = db.Column(MONEY, nullable=False, default=0)
    total = db.Column(MONEY, nullable=False, default=0)
    cost_total = db.Column(MONEY, nullable=False, default=0)
    paid_amount = db.Column(MONEY, nullable=False, default=0)
    due_amount = db.Column(MONEY, nullable=False, default=0)

    status = db.Column(db.String(16), nullable=False, default="completed", index=True)
    notes = db.Column(db.String(255))
    request_token = db.Column(db.String(64), unique=True)
    cancelled_at = db.Column(db.DateTime)
    cancelled_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    cancel_reason = db.Column(db.String(255))
    replaces_id = db.Column(db.Integer, db.ForeignKey("sales.id", ondelete="SET NULL"))

    items = db.relationship("SaleItem", back_populates="sale", cascade="all, delete-orphan",
                            order_by="SaleItem.id")
    customer = db.relationship("Customer")
    user = db.relationship("User", foreign_keys=[user_id])
    employee = db.relationship("Employee")
    cancelled_by = db.relationship("User", foreign_keys=[cancelled_by_id])
    replaces = db.relationship("Sale", remote_side=[id], foreign_keys=[replaces_id])
    payments = db.relationship("CustomerPayment", back_populates="sale", order_by="CustomerPayment.id")

    __table_args__ = (
        db.CheckConstraint("total >= 0", name="ck_sale_total_nonneg"),
        db.CheckConstraint("due_amount >= 0", name="ck_sale_due_nonneg"),
        db.CheckConstraint("paid_amount >= 0", name="ck_sale_paid_nonneg"),
    )

    @property
    def payment_label(self):
        return PAYMENT_METHODS.get(self.payment_method, self.payment_method)

    @property
    def status_label(self):
        return SALE_STATUSES.get(self.status, self.status)

    @property
    def profit(self):
        # الربح = صافي المبيعات قبل الضريبة - التكلفة
        return self.total - self.tax_amount - self.cost_total


class SaleItem(db.Model):
    __tablename__ = "sale_items"

    id = db.Column(db.Integer, primary_key=True)
    sale_id = db.Column(db.Integer, db.ForeignKey("sales.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id", ondelete="RESTRICT"), nullable=False, index=True)
    product_name = db.Column(db.String(128), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    unit_price = db.Column(MONEY, nullable=False)
    unit_cost = db.Column(MONEY, nullable=False, default=0)
    line_total = db.Column(MONEY, nullable=False)

    sale = db.relationship("Sale", back_populates="items")
    product = db.relationship("Product")

    __table_args__ = (
        db.CheckConstraint("quantity > 0", name="ck_sale_item_qty_pos"),
        db.CheckConstraint("unit_price >= 0", name="ck_sale_item_price_nonneg"),
    )


class CustomerPayment(db.Model):
    """تحصيل مبالغ الفواتير الآجلة."""
    __tablename__ = "customer_payments"

    id = db.Column(db.Integer, primary_key=True)
    sale_id = db.Column(db.Integer, db.ForeignKey("sales.id", ondelete="RESTRICT"), nullable=False, index=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount = db.Column(MONEY, nullable=False)
    method = db.Column(db.String(16), nullable=False, default="cash")  # cash | card
    shift_id = db.Column(db.Integer, db.ForeignKey("shifts.id", ondelete="SET NULL"))
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    status = db.Column(db.String(16), nullable=False, default="active")  # active | reversed
    note = db.Column(db.String(255))
    request_token = db.Column(db.String(64), unique=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_local, index=True)

    sale = db.relationship("Sale", back_populates="payments")
    customer = db.relationship("Customer")
    user = db.relationship("User")

    __table_args__ = (db.CheckConstraint("amount > 0", name="ck_customer_payment_pos"),)
