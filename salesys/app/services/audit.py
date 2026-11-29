import json
from datetime import date, datetime
from decimal import Decimal

from flask import has_request_context, request
from flask_login import current_user

from ..extensions import db
from ..models import AuditLog


def _default(o):
    if isinstance(o, Decimal):
        return str(o)
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    return str(o)


def log(action, entity_type=None, entity_id=None, description=None, details=None, user=None, commit=False):
    """يضيف سجل تدقيق ضمن المعاملة الحالية."""
    if user is None and has_request_context():
        try:
            user = current_user if current_user.is_authenticated else None
        except Exception:  # pragma: no cover
            user = None
    entry = AuditLog(
        user_id=getattr(user, "id", None),
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        description=(description or "")[:500] or None,
        details=json.dumps(details, ensure_ascii=False, default=_default) if details else None,
        ip_address=(request.headers.get("X-Forwarded-For", request.remote_addr) or "")[:64]
        if has_request_context() else None,
    )
    db.session.add(entry)
    if commit:
        db.session.commit()
    return entry


ACTION_LABELS = {
    "login": "تسجيل دخول",
    "login_failed": "محاولة دخول فاشلة",
    "logout": "تسجيل خروج",
    "sale.create": "إنشاء فاتورة",
    "sale.cancel": "إلغاء فاتورة",
    "sale.edit": "تعديل فاتورة",
    "sale.payment": "تحصيل دفعة",
    "product.create": "إضافة منتج",
    "product.update": "تعديل منتج",
    "product.deactivate": "إيقاف منتج",
    "product.delete": "حذف منتج",
    "stock.adjust": "حركة مخزون",
    "category.save": "حفظ تصنيف",
    "employee.create": "إضافة موظف",
    "employee.update": "تعديل موظف",
    "attendance.check_in": "تسجيل حضور",
    "attendance.check_out": "تسجيل انصراف",
    "attendance.manual": "تسجيل حضور يدوي",
    "attendance.update": "تعديل سجل حضور",
    "attendance.mark_absent": "تسجيل غياب جماعي",
    "payroll.generate": "إعداد الرواتب",
    "payroll.approve": "اعتماد راتب",
    "payroll.unapprove": "إلغاء اعتماد راتب",
    "payroll.pay": "صرف راتب",
    "bonus.create": "إضافة مكافأة/بدل",
    "bonus.cancel": "إلغاء مكافأة/بدل",
    "deduction.create": "إضافة خصم",
    "deduction.cancel": "إلغاء خصم",
    "advance.create": "صرف سلفة",
    "advance.cancel": "إلغاء سلفة",
    "shift.open": "فتح وردية",
    "shift.close": "إغلاق وردية",
    "cash.deposit": "إيداع نقدي",
    "cash.withdrawal": "سحب نقدي",
    "cash.reversal": "قيد عكسي",
    "register.save": "حفظ صندوق",
    "expense.create": "تسجيل مصروف",
    "expense.cancel": "إلغاء مصروف",
    "customer.save": "حفظ عميل",
    "user.create": "إنشاء مستخدم",
    "user.update": "تعديل مستخدم",
    "role.update": "تعديل صلاحيات دور",
    "role.create": "إنشاء دور",
    "settings.update": "تعديل الإعدادات",
    "report.export": "تصدير تقرير",
}
