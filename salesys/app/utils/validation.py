"""دوال تحقق موحّدة للمدخلات القادمة من النماذج."""
from datetime import date, datetime, time
from decimal import Decimal

from .money import q2, to_decimal


class ValidationError(Exception):
    """خطأ في صحة المدخلات أو قاعدة عمل؛ رسالته تُعرض للمستخدم."""


class BusinessError(ValidationError):
    pass


def req_str(form, name, label, max_len=255, required=True):
    value = (form.get(name) or "").strip()
    if required and not value:
        raise ValidationError(f"حقل «{label}» مطلوب")
    if len(value) > max_len:
        raise ValidationError(f"حقل «{label}» يجب ألا يتجاوز {max_len} حرفاً")
    return value or None


def req_money(form, name, label, required=True, min_value="0", allow_zero=True, max_value=None):
    raw = form.get(name)
    if raw is None or str(raw).strip() == "":
        if required:
            raise ValidationError(f"حقل «{label}» مطلوب")
        return q2("0")
    try:
        value = to_decimal(raw)
    except ValueError:
        raise ValidationError(f"قيمة «{label}» غير صالحة")
    if value != q2(value):
        raise ValidationError(f"«{label}» يقبل خانتين عشريتين كحد أقصى")
    if min_value is not None and value < Decimal(min_value):
        raise ValidationError(f"قيمة «{label}» يجب ألا تقل عن {min_value}")
    if not allow_zero and value == 0:
        raise ValidationError(f"قيمة «{label}» يجب أن تكون أكبر من صفر")
    if max_value is not None and value > Decimal(max_value):
        raise ValidationError(f"قيمة «{label}» تتجاوز الحد المسموح")
    return q2(value)


def req_int(form, name, label, required=True, min_value=None, max_value=None, default=None):
    raw = form.get(name)
    if raw is None or str(raw).strip() == "":
        if required:
            raise ValidationError(f"حقل «{label}» مطلوب")
        return default
    try:
        value = int(str(raw).strip().translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")))
    except ValueError:
        raise ValidationError(f"قيمة «{label}» يجب أن تكون عدداً صحيحاً")
    if min_value is not None and value < min_value:
        raise ValidationError(f"قيمة «{label}» يجب ألا تقل عن {min_value}")
    if max_value is not None and value > max_value:
        raise ValidationError(f"قيمة «{label}» يجب ألا تزيد عن {max_value}")
    return value


def req_date(form, name, label, required=True, default=None):
    raw = (form.get(name) or "").strip()
    if not raw:
        if required:
            raise ValidationError(f"حقل «{label}» مطلوب")
        return default
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ValidationError(f"تاريخ «{label}» غير صالح")


def req_time(form, name, label, required=False):
    raw = (form.get(name) or "").strip()
    if not raw:
        if required:
            raise ValidationError(f"حقل «{label}» مطلوب")
        return None
    try:
        return time.fromisoformat(raw[:5])
    except ValueError:
        raise ValidationError(f"وقت «{label}» غير صالح")


def req_choice(form, name, label, choices, required=True, default=None):
    value = (form.get(name) or "").strip()
    if not value:
        if required and default is None:
            raise ValidationError(f"حقل «{label}» مطلوب")
        return default
    if value not in choices:
        raise ValidationError(f"قيمة «{label}» غير مسموحة")
    return value


def parse_date_arg(value, default=None):
    if not value:
        return default
    try:
        return date.fromisoformat(value)
    except ValueError:
        return default


def day_bounds(d_from: date, d_to: date):
    """حدود الفترة كتواريخ وأوقات لاستخدامها في الاستعلامات."""
    return datetime.combine(d_from, time.min), datetime.combine(d_to, time.max)
