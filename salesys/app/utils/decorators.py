from functools import wraps

from flask import abort, flash, jsonify, redirect, request, url_for
from flask_login import current_user

from .validation import ValidationError


def permission_required(*codes):
    """يسمح بالوصول إذا امتلك المستخدم أياً من الصلاحيات المذكورة."""

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                return redirect(url_for("auth.login", next=request.full_path))
            if not current_user.has_perm(*codes):
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def wants_json():
    return request.is_json or request.accept_mimetypes.best == "application/json"


def run(action, success_message=None):
    """ينفّذ عملية من طبقة الخدمات ويحوّل أخطاء التحقق إلى رسائل للمستخدم.

    يُرجع (النتيجة، None) عند النجاح أو (None، رسالة الخطأ) عند الفشل.
    """
    try:
        result = action()
    except ValidationError as exc:
        if not wants_json():
            flash(str(exc), "danger")
        return None, str(exc)
    if success_message and not wants_json():
        flash(success_message, "success")
    return result, None


def json_error(message, status=400):
    return jsonify({"ok": False, "error": message}), status
