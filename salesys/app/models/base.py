from datetime import datetime

from ..extensions import db

MONEY = db.Numeric(14, 2)


def utcnow_local():
    """الوقت المحلي للخادم (يُضبط عبر TZ في بيئة التشغيل)."""
    return datetime.now().replace(microsecond=0)


class TimestampMixin:
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow_local)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow_local, onupdate=utcnow_local)
