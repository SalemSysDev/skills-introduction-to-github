"""أدوات التعامل مع المبالغ المالية باستخدام Decimal حصراً."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


def to_decimal(value, default=None) -> Decimal:
    """يحوّل أي قيمة إلى Decimal بدون المرور عبر float."""
    if value is None or (isinstance(value, str) and value.strip() == ""):
        if default is None:
            raise ValueError("القيمة مطلوبة")
        return Decimal(default)
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):  # نتجنب أخطاء التمثيل الثنائي
        value = repr(value)
    try:
        text = str(value).strip().replace(",", "").replace("٫", ".")
        # دعم الأرقام العربية الهندية
        text = text.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
        result = Decimal(text)
    except (InvalidOperation, ValueError):
        raise ValueError(f"قيمة رقمية غير صالحة: {value}")
    if not result.is_finite():
        raise ValueError("قيمة رقمية غير صالحة")
    return result


def q2(value) -> Decimal:
    """تقريب لخانتين عشريتين بأسلوب التقريب المحاسبي المعتاد."""
    return to_decimal(value, default="0").quantize(CENT, rounding=ROUND_HALF_UP)


def money_sum(values) -> Decimal:
    total = ZERO
    for v in values:
        total += to_decimal(v, default="0")
    return q2(total)


def fmt_money(value) -> str:
    try:
        return f"{q2(value):,.2f}"
    except ValueError:
        return "0.00"
