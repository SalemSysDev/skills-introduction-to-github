from ..extensions import db
from .base import MONEY, TimestampMixin, utcnow_local

EMPLOYEE_STATUSES = {"active": "نشط", "suspended": "موقوف", "resigned": "مستقيل"}

ATTENDANCE_STATUSES = {
    "present": "حاضر",
    "late": "متأخر",
    "absent_excused": "غائب بعذر",
    "absent_unexcused": "غائب بدون عذر",
    "leave": "إجازة",
}

SALARY_STATUSES = {
    "draft": "مسودة",
    "approved": "معتمد",
    "partial": "مدفوع جزئياً",
    "paid": "مدفوع بالكامل",
    "cancelled": "ملغي",
}


class Employee(TimestampMixin, db.Model):
    __tablename__ = "employees"

    id = db.Column(db.Integer, primary_key=True)
    emp_no = db.Column(db.String(32), unique=True, nullable=False)
    full_name = db.Column(db.String(128), nullable=False)
    phone = db.Column(db.String(32))
    national_id = db.Column(db.String(32))
    job_title = db.Column(db.String(64), nullable=False)
    hire_date = db.Column(db.Date, nullable=False)
    basic_salary = db.Column(MONEY, nullable=False, default=0)
    allowances = db.Column(MONEY, nullable=False, default=0)  # بدلات شهرية ثابتة
    status = db.Column(db.String(16), nullable=False, default="active", index=True)
    notes = db.Column(db.Text)

    user = db.relationship("User", back_populates="employee", uselist=False,
                           foreign_keys="User.employee_id")

    __table_args__ = (
        db.CheckConstraint("basic_salary >= 0", name="ck_employee_salary_nonneg"),
        db.CheckConstraint("allowances >= 0", name="ck_employee_allowances_nonneg"),
    )

    @property
    def status_label(self):
        return EMPLOYEE_STATUSES.get(self.status, self.status)


class Attendance(TimestampMixin, db.Model):
    __tablename__ = "attendance"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id", ondelete="CASCADE"), nullable=False)
    work_date = db.Column(db.Date, nullable=False, index=True)
    status = db.Column(db.String(24), nullable=False, default="present")
    check_in = db.Column(db.DateTime)
    check_out = db.Column(db.DateTime)
    late_minutes = db.Column(db.Integer, nullable=False, default=0)
    worked_minutes = db.Column(db.Integer, nullable=False, default=0)
    notes = db.Column(db.String(255))
    source = db.Column(db.String(16), nullable=False, default="manual")  # self | manual
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))

    employee = db.relationship("Employee")
    history = db.relationship("AttendanceHistory", back_populates="attendance",
                              order_by="AttendanceHistory.id.desc()", cascade="all, delete-orphan")

    __table_args__ = (
        db.UniqueConstraint("employee_id", "work_date", name="uq_attendance_employee_day"),
        db.CheckConstraint("late_minutes >= 0", name="ck_att_late_nonneg"),
    )

    @property
    def status_label(self):
        return ATTENDANCE_STATUSES.get(self.status, self.status)


class AttendanceHistory(db.Model):
    """سجل تعديلات الحضور (لا يُحذف)."""
    __tablename__ = "attendance_history"

    id = db.Column(db.Integer, primary_key=True)
    attendance_id = db.Column(db.Integer, db.ForeignKey("attendance.id", ondelete="CASCADE"), nullable=False)
    changed_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    changed_at = db.Column(db.DateTime, nullable=False, default=utcnow_local)
    old_values = db.Column(db.Text)
    new_values = db.Column(db.Text)
    reason = db.Column(db.String(255), nullable=False)

    attendance = db.relationship("Attendance", back_populates="history")
    changed_by = db.relationship("User")


class Salary(TimestampMixin, db.Model):
    """كشف راتب شهري لموظف."""
    __tablename__ = "salaries"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False)
    period_year = db.Column(db.Integer, nullable=False)
    period_month = db.Column(db.Integer, nullable=False)

    basic_salary = db.Column(MONEY, nullable=False, default=0)
    allowances = db.Column(MONEY, nullable=False, default=0)
    bonuses = db.Column(MONEY, nullable=False, default=0)
    absence_deduction = db.Column(MONEY, nullable=False, default=0)
    late_deduction = db.Column(MONEY, nullable=False, default=0)
    other_deductions = db.Column(MONEY, nullable=False, default=0)
    advances_deduction = db.Column(MONEY, nullable=False, default=0)
    net_salary = db.Column(MONEY, nullable=False, default=0)
    paid_amount = db.Column(MONEY, nullable=False, default=0)

    working_days = db.Column(db.Integer, nullable=False, default=0)
    present_days = db.Column(db.Integer, nullable=False, default=0)
    absent_unexcused_days = db.Column(db.Integer, nullable=False, default=0)
    absent_excused_days = db.Column(db.Integer, nullable=False, default=0)
    leave_days = db.Column(db.Integer, nullable=False, default=0)
    late_count = db.Column(db.Integer, nullable=False, default=0)
    late_minutes = db.Column(db.Integer, nullable=False, default=0)

    status = db.Column(db.String(16), nullable=False, default="draft", index=True)
    notes = db.Column(db.String(255))
    generated_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    approved_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    approved_at = db.Column(db.DateTime)

    employee = db.relationship("Employee")
    approved_by = db.relationship("User", foreign_keys=[approved_by_id])
    payments = db.relationship("SalaryPayment", back_populates="salary", order_by="SalaryPayment.id")

    __table_args__ = (
        db.UniqueConstraint("employee_id", "period_year", "period_month", name="uq_salary_period"),
        db.CheckConstraint("period_month BETWEEN 1 AND 12", name="ck_salary_month"),
        db.CheckConstraint("paid_amount >= 0", name="ck_salary_paid_nonneg"),
    )

    @property
    def gross(self):
        return self.basic_salary + self.allowances + self.bonuses

    @property
    def total_deductions(self):
        return self.absence_deduction + self.late_deduction + self.other_deductions + self.advances_deduction

    @property
    def remaining(self):
        return self.net_salary - self.paid_amount

    @property
    def status_label(self):
        return SALARY_STATUSES.get(self.status, self.status)

    @property
    def period_label(self):
        return f"{self.period_year}/{self.period_month:02d}"


class Bonus(db.Model):
    """مكافآت وبدلات متغيرة."""
    __tablename__ = "bonuses"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    salary_id = db.Column(db.Integer, db.ForeignKey("salaries.id", ondelete="SET NULL"))
    bonus_type = db.Column(db.String(16), nullable=False, default="bonus")  # bonus | allowance
    amount = db.Column(MONEY, nullable=False)
    bonus_date = db.Column(db.Date, nullable=False)
    reason = db.Column(db.String(255), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="active")  # active | cancelled
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_local)

    employee = db.relationship("Employee")

    __table_args__ = (db.CheckConstraint("amount > 0", name="ck_bonus_amount_pos"),)


class SalaryDeduction(db.Model):
    """الخصومات الإدارية."""
    __tablename__ = "salary_deductions"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    salary_id = db.Column(db.Integer, db.ForeignKey("salaries.id", ondelete="SET NULL"))
    deduction_type = db.Column(db.String(32), nullable=False, default="administrative")
    amount = db.Column(MONEY, nullable=False)
    deduction_date = db.Column(db.Date, nullable=False)
    reason = db.Column(db.String(255), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="active")
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_local)

    employee = db.relationship("Employee")

    __table_args__ = (db.CheckConstraint("amount > 0", name="ck_deduction_amount_pos"),)


class Advance(db.Model):
    """السلف المالية وتقسيطها على الرواتب."""
    __tablename__ = "advances"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount = db.Column(MONEY, nullable=False)
    monthly_installment = db.Column(MONEY, nullable=False)
    repaid_amount = db.Column(MONEY, nullable=False, default=0)
    advance_date = db.Column(db.Date, nullable=False)
    reason = db.Column(db.String(255))
    status = db.Column(db.String(16), nullable=False, default="active")  # active | settled | cancelled
    payment_method = db.Column(db.String(16), nullable=False, default="cash")  # cash | bank
    shift_id = db.Column(db.Integer, db.ForeignKey("shifts.id", ondelete="SET NULL"))
    request_token = db.Column(db.String(64), unique=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_local)

    employee = db.relationship("Employee")
    repayments = db.relationship("AdvanceRepayment", back_populates="advance")

    __table_args__ = (
        db.CheckConstraint("amount > 0", name="ck_advance_amount_pos"),
        db.CheckConstraint("monthly_installment > 0", name="ck_advance_inst_pos"),
        db.CheckConstraint("repaid_amount >= 0 AND repaid_amount <= amount", name="ck_advance_repaid"),
    )

    @property
    def remaining(self):
        return self.amount - self.repaid_amount


class AdvanceRepayment(db.Model):
    __tablename__ = "advance_repayments"

    id = db.Column(db.Integer, primary_key=True)
    advance_id = db.Column(db.Integer, db.ForeignKey("advances.id", ondelete="RESTRICT"), nullable=False)
    salary_id = db.Column(db.Integer, db.ForeignKey("salaries.id", ondelete="CASCADE"), nullable=False)
    amount = db.Column(MONEY, nullable=False)
    status = db.Column(db.String(16), nullable=False, default="pending")  # pending | posted | cancelled

    advance = db.relationship("Advance", back_populates="repayments")
    salary = db.relationship("Salary")

    __table_args__ = (db.UniqueConstraint("advance_id", "salary_id", name="uq_advance_salary"),)


class SalaryPayment(db.Model):
    __tablename__ = "salary_payments"

    id = db.Column(db.Integer, primary_key=True)
    salary_id = db.Column(db.Integer, db.ForeignKey("salaries.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount = db.Column(MONEY, nullable=False)
    method = db.Column(db.String(16), nullable=False, default="cash")  # cash | bank
    shift_id = db.Column(db.Integer, db.ForeignKey("shifts.id", ondelete="SET NULL"))
    paid_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    paid_at = db.Column(db.DateTime, nullable=False, default=utcnow_local)
    note = db.Column(db.String(255))
    request_token = db.Column(db.String(64), unique=True)

    salary = db.relationship("Salary", back_populates="payments")
    paid_by = db.relationship("User")

    __table_args__ = (db.CheckConstraint("amount > 0", name="ck_salary_payment_pos"),)
