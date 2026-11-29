"""نماذج قاعدة البيانات (SQLAlchemy)."""
from .base import TimestampMixin, utcnow_local  # noqa: F401
from .system import AuditLog, SystemSetting  # noqa: F401
from .users import Permission, Role, User, role_permissions  # noqa: F401
from .hr import (  # noqa: F401
    Advance, AdvanceRepayment, Attendance, AttendanceHistory, Bonus,
    Employee, Salary, SalaryDeduction, SalaryPayment,
)
from .inventory import Category, Product, StockMovement  # noqa: F401
from .sales import Customer, CustomerPayment, Sale, SaleItem  # noqa: F401
from .cash import CashRegister, CashTransaction, Expense, Shift  # noqa: F401
