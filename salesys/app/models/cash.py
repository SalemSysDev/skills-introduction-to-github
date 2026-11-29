from ..extensions import db
from .base import MONEY, utcnow_local

CASH_TXN_TYPES = {
    "sale": "مبيعات نقدية",
    "sale_refund": "استرداد مبيعات (إلغاء فاتورة)",
    "customer_payment": "تحصيل آجل",
    "customer_payment_reversal": "عكس تحصيل آجل",
    "expense": "مصروف",
    "expense_reversal": "عكس مصروف",
    "withdrawal": "سحب من الصندوق",
    "deposit": "إيداع في الصندوق",
    "salary_payment": "صرف راتب",
    "advance": "صرف سلفة",
    "advance_reversal": "عكس سلفة",
}

SHIFT_STATUS_LABELS = {"open": "مفتوحة", "closed": "مغلقة"}
BALANCE_STATUS_LABELS = {"balanced": "متوازن", "shortage": "يوجد عجز", "surplus": "يوجد فائض"}


class CashRegister(db.Model):
    __tablename__ = "cash_registers"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(64), unique=True, nullable=False)
    location = db.Column(db.String(128))
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_local)


class Shift(db.Model):
    """وردية صندوق: من الفتح حتى الجرد والإغلاق."""
    __tablename__ = "shifts"

    id = db.Column(db.Integer, primary_key=True)
    register_id = db.Column(db.Integer, db.ForeignKey("cash_registers.id", ondelete="RESTRICT"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    opened_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    opened_at = db.Column(db.DateTime, nullable=False, default=utcnow_local, index=True)
    opening_balance = db.Column(MONEY, nullable=False, default=0)
    status = db.Column(db.String(16), nullable=False, default="open", index=True)
    # يُملأ عند الإغلاق (لقطة ثابتة لا تتغير بعد الإغلاق)
    closed_at = db.Column(db.DateTime)
    closed_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    total_in = db.Column(MONEY)
    total_out = db.Column(MONEY)
    expected_balance = db.Column(MONEY)
    actual_balance = db.Column(MONEY)
    shortage = db.Column(MONEY)
    surplus = db.Column(MONEY)
    balance_status = db.Column(db.String(16))
    close_notes = db.Column(db.String(255))
    # قفل تفاؤلي يمنع فتح ورديتين لنفس الصندوق: يساوي register_id أثناء الفتح وNULL بعد الإغلاق
    open_lock = db.Column(db.Integer, unique=True)

    register = db.relationship("CashRegister")
    user = db.relationship("User", foreign_keys=[user_id])
    closed_by = db.relationship("User", foreign_keys=[closed_by_id])
    transactions = db.relationship("CashTransaction", back_populates="shift", order_by="CashTransaction.id")

    __table_args__ = (db.CheckConstraint("opening_balance >= 0", name="ck_shift_opening_nonneg"),)

    @property
    def status_label(self):
        return SHIFT_STATUS_LABELS.get(self.status, self.status)

    @property
    def balance_status_label(self):
        return BALANCE_STATUS_LABELS.get(self.balance_status or "", "—")


class CashTransaction(db.Model):
    """حركة نقدية على الصندوق. لا تُعدّل ولا تُحذف؛ التصحيح يتم بقيد عكسي."""
    __tablename__ = "cash_transactions"

    id = db.Column(db.Integer, primary_key=True)
    shift_id = db.Column(db.Integer, db.ForeignKey("shifts.id", ondelete="RESTRICT"), nullable=False, index=True)
    register_id = db.Column(db.Integer, db.ForeignKey("cash_registers.id", ondelete="RESTRICT"), nullable=False, index=True)
    txn_type = db.Column(db.String(32), nullable=False, index=True)
    direction = db.Column(db.String(3), nullable=False)  # in | out
    amount = db.Column(MONEY, nullable=False)
    reference_type = db.Column(db.String(32))
    reference_id = db.Column(db.Integer)
    description = db.Column(db.String(255))
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    reversal_of_id = db.Column(db.Integer, db.ForeignKey("cash_transactions.id", ondelete="RESTRICT"), unique=True)
    request_token = db.Column(db.String(64), unique=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_local, index=True)

    shift = db.relationship("Shift", back_populates="transactions")
    register = db.relationship("CashRegister")
    user = db.relationship("User")

    __table_args__ = (
        db.CheckConstraint("amount > 0", name="ck_cash_txn_amount_pos"),
        db.CheckConstraint("direction IN ('in','out')", name="ck_cash_txn_direction"),
    )

    @property
    def type_label(self):
        return CASH_TXN_TYPES.get(self.txn_type, self.txn_type)

    @property
    def signed_amount(self):
        return self.amount if self.direction == "in" else -self.amount


EXPENSE_CATEGORIES = ["إيجار", "كهرباء ومياه", "نقل وتوصيل", "صيانة", "قرطاسية ومستلزمات",
                      "ضيافة", "تسويق", "رسوم حكومية", "أخرى"]


class Expense(db.Model):
    __tablename__ = "expenses"

    id = db.Column(db.Integer, primary_key=True)
    category = db.Column(db.String(64), nullable=False, index=True)
    amount = db.Column(MONEY, nullable=False)
    expense_date = db.Column(db.Date, nullable=False, index=True)
    description = db.Column(db.String(255), nullable=False)
    payment_method = db.Column(db.String(16), nullable=False, default="cash")  # cash | bank
    shift_id = db.Column(db.Integer, db.ForeignKey("shifts.id", ondelete="SET NULL"))
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    status = db.Column(db.String(16), nullable=False, default="active")  # active | cancelled
    cancelled_at = db.Column(db.DateTime)
    cancelled_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    cancel_reason = db.Column(db.String(255))
    request_token = db.Column(db.String(64), unique=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_local)

    user = db.relationship("User", foreign_keys=[user_id])
    shift = db.relationship("Shift")

    __table_args__ = (db.CheckConstraint("amount > 0", name="ck_expense_amount_pos"),)
