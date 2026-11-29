"""طبقة منطق الأعمال.

جميع الحسابات المالية تتم هنا (وليس في الواجهة). الدوال العامة المزخرفة بـ
``@transactional`` تنفّذ كل العملية داخل معاملة قاعدة بيانات واحدة: إما أن
تنجح بالكامل أو يتم التراجع عنها بالكامل.
"""
import functools
import uuid
from contextvars import ContextVar

from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..utils.validation import BusinessError, ValidationError  # noqa: F401

_tx_depth: ContextVar[int] = ContextVar("_tx_depth", default=0)


class DuplicateRequestError(BusinessError):
    """تكرار إرسال نفس العملية (مثلاً بالضغط مرتين على زر الحفظ)."""


def transactional(func):
    """ينفّذ الدالة داخل معاملة واحدة؛ الاستدعاءات المتداخلة تشارك المعاملة الخارجية."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        depth = _tx_depth.get()
        token = _tx_depth.set(depth + 1)
        try:
            result = func(*args, **kwargs)
            if depth == 0:
                db.session.commit()
            return result
        except IntegrityError as exc:
            if depth == 0:
                db.session.rollback()
            msg = str(exc.orig).lower() if exc.orig else str(exc).lower()
            if "request_token" in msg:
                raise DuplicateRequestError("تم تسجيل هذه العملية مسبقاً (طلب مكرر).") from exc
            raise BusinessError("تعذّر حفظ البيانات لتعارضها مع بيانات موجودة (قيمة مكررة أو مرتبطة).") from exc
        except Exception:
            if depth == 0:
                db.session.rollback()
            raise
        finally:
            _tx_depth.reset(token)

    return wrapper


def new_token():
    return uuid.uuid4().hex


def check_token(model, token):
    """فحص مسبق لرمز الطلب لمنع تكرار العمليات المالية."""
    if token:
        if len(token) > 64:
            raise ValidationError("رمز طلب غير صالح")
        exists = db.session.query(model.id).filter(model.request_token == token).first()
        if exists:
            raise DuplicateRequestError("تم تسجيل هذه العملية مسبقاً (طلب مكرر).")
    return token or None


def lock(model, obj_id):
    """جلب صف مع قفله للتعديل (SELECT ... FOR UPDATE) داخل المعاملة."""
    return db.session.execute(
        db.select(model).where(model.id == obj_id).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
