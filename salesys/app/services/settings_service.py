"""إعدادات النظام القابلة للتعديل من الواجهة، مع قيم افتراضية آمنة."""
from flask import g, has_app_context

from ..extensions import db
from ..models import SystemSetting
from ..utils.money import to_decimal

# key: (default, type, label, group, choices)
DEFAULTS = {
    "company_name": ("مؤسسة النجاح التجارية", "str", "اسم المنشأة", "عام", None),
    "company_phone": ("", "str", "هاتف المنشأة", "عام", None),
    "company_address": ("", "str", "عنوان المنشأة", "عام", None),
    "company_tax_no": ("", "str", "الرقم الضريبي", "عام", None),
    "currency": ("ر.س", "str", "رمز العملة", "عام", None),
    "invoice_footer": ("شكراً لتعاملكم معنا", "str", "تذييل الفاتورة", "عام", None),

    "tax_rate": ("0", "decimal", "نسبة الضريبة على المبيعات %", "المبيعات", None),
    "max_discount_percent": ("10", "decimal", "أقصى نسبة خصم للموظف بدون صلاحية خاصة %", "المبيعات", None),
    "allow_negative_stock": ("0", "bool", "السماح بالبيع عند نفاد المخزون", "المبيعات", None),
    "require_shift_for_cash": ("1", "bool", "اشتراط وردية مفتوحة لتسجيل المقبوضات النقدية", "المبيعات", None),
    "employee_sales_days_limit": ("0", "int", "مهلة تعديل/إلغاء الفاتورة بالأيام (0 = بلا حد)", "المبيعات", None),

    "cash_tolerance": ("0", "decimal", "هامش التسامح عند جرد الصندوق", "الصندوق", None),

    "work_start": ("08:00", "str", "بداية الدوام", "الحضور والخصومات", None),
    "work_end": ("16:00", "str", "نهاية الدوام", "الحضور والخصومات", None),
    "late_grace_minutes": ("15", "int", "فترة السماح للتأخير (دقيقة)", "الحضور والخصومات", None),
    "weekend_days": ("4", "str", "أيام العطلة الأسبوعية (0=الإثنين ... 4=الجمعة، 5=السبت، 6=الأحد) مفصولة بفواصل", "الحضور والخصومات", None),
    "working_days_per_month": ("26", "int", "عدد أيام العمل الشهرية لحساب الأجر اليومي", "الحضور والخصومات", None),

    "absence_deduction_mode": ("daily_rate", "str", "طريقة خصم الغياب", "الحضور والخصومات",
                               {"none": "بدون خصم", "daily_rate": "أجر يومي × معامل", "fixed": "مبلغ ثابت لكل يوم"}),
    "absence_multiplier": ("1", "decimal", "معامل خصم يوم الغياب (مع الأجر اليومي)", "الحضور والخصومات", None),
    "absence_fixed_amount": ("0", "decimal", "مبلغ الخصم الثابت لكل يوم غياب", "الحضور والخصومات", None),
    "deduct_excused_absence": ("0", "bool", "خصم الغياب بعذر", "الحضور والخصومات", None),
    "deduct_leave": ("0", "bool", "خصم أيام الإجازة (إجازة غير مدفوعة)", "الحضور والخصومات", None),

    "late_deduction_mode": ("salary_rate", "str", "طريقة خصم التأخير", "الحضور والخصومات",
                            {"none": "بدون خصم", "salary_rate": "حسب أجر الساعة الفعلي",
                             "fixed_per_hour": "مبلغ ثابت لكل ساعة تأخير",
                             "per_minute": "مبلغ ثابت لكل دقيقة",
                             "fixed_per_occurrence": "مبلغ ثابت لكل مرة تأخير"}),
    "late_deduction_value": ("0", "decimal", "قيمة خصم التأخير (حسب الطريقة المختارة)", "الحضور والخصومات", None),
    "late_multiplier": ("1", "decimal", "معامل خصم التأخير (مع أجر الساعة)", "الحضور والخصومات", None),
}


def _cast(value, value_type):
    if value_type == "int":
        return int(value)
    if value_type == "decimal":
        return to_decimal(value, default="0")
    if value_type == "bool":
        return str(value) in ("1", "true", "True", "on", "yes")
    return value


def _cache():
    if has_app_context():
        if not hasattr(g, "_settings_cache"):
            g._settings_cache = {s.key: s.value for s in db.session.query(SystemSetting).all()}
        return g._settings_cache
    return {}


def get(key):
    default, value_type, *_ = DEFAULTS[key]
    raw = _cache().get(key)
    try:
        return _cast(raw if raw is not None else default, value_type)
    except (ValueError, TypeError):
        return _cast(default, value_type)


def all_values():
    return {k: get(k) for k in DEFAULTS}


def set_many(values: dict, user=None):
    """يحفظ قيم الإعدادات بعد التحقق من صحتها. يُستدعى داخل معاملة."""
    from ..utils.validation import ValidationError
    changed = {}
    for key, raw in values.items():
        if key not in DEFAULTS:
            continue
        default, value_type, label, _group, choices = DEFAULTS[key]
        raw = "" if raw is None else str(raw).strip()
        if value_type == "bool":
            raw = "1" if raw in ("1", "on", "true") else "0"
        try:
            cast = _cast(raw if raw != "" else default, value_type)
        except (ValueError, TypeError):
            raise ValidationError(f"قيمة غير صالحة للإعداد «{label}»")
        if value_type in ("int", "decimal") and cast < 0:
            raise ValidationError(f"قيمة «{label}» يجب ألا تكون سالبة")
        if choices and raw not in choices:
            raise ValidationError(f"قيمة غير مسموحة للإعداد «{label}»")
        if key in ("work_start", "work_end"):
            from datetime import time
            try:
                time.fromisoformat(raw)
            except ValueError:
                raise ValidationError(f"صيغة الوقت في «{label}» يجب أن تكون HH:MM")
        if key == "weekend_days" and raw:
            try:
                days = [int(x) for x in raw.split(",") if x.strip()]
                assert all(0 <= d <= 6 for d in days)
            except (ValueError, AssertionError):
                raise ValidationError("أيام العطلة يجب أن تكون أرقاماً من 0 إلى 6 مفصولة بفواصل")
        if key == "working_days_per_month" and not (1 <= cast <= 31):
            raise ValidationError("عدد أيام العمل الشهرية يجب أن يكون بين 1 و31")
        if key in ("tax_rate", "max_discount_percent") and cast > 100:
            raise ValidationError(f"«{label}» يجب ألا تتجاوز 100")
        setting = db.session.get(SystemSetting, key)
        if setting is None:
            setting = SystemSetting(key=key, value_type=value_type)
            db.session.add(setting)
        if setting.value != raw:
            changed[key] = {"old": setting.value, "new": raw}
        setting.value = raw
        setting.updated_by_id = getattr(user, "id", None)
    if has_app_context() and hasattr(g, "_settings_cache"):
        del g._settings_cache
    return changed


def weekend_days():
    raw = get("weekend_days") or ""
    out = set()
    for x in str(raw).split(","):
        x = x.strip()
        if x.isdigit():
            out.add(int(x))
    return out
