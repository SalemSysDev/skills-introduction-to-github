"""نظام إدارة المبيعات والموظفين والحسابات المالية."""
import logging
import os
import uuid
from datetime import date, datetime

from flask import Flask, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf.csrf import CSRFError

from config import config_by_name

from .extensions import csrf, db, login_manager


def create_app(config_name=None):
    config_name = config_name or os.getenv("FLASK_ENV_NAME", os.getenv("APP_ENV", "development"))
    app = Flask(__name__)
    app.config.from_object(config_by_name.get(config_name, config_by_name["development"]))

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    from . import models  # noqa: F401  تسجيل النماذج

    @login_manager.user_loader
    def load_user(user_id):
        from .models import User
        user = db.session.get(User, int(user_id))
        return user if user and user.is_active else None

    _register_blueprints(app)
    _register_template_helpers(app)
    _register_error_handlers(app)

    from .cli import register_cli
    register_cli(app)

    if not app.debug and not app.testing:
        logging.basicConfig(level=logging.INFO)
    return app


def _register_blueprints(app):
    from .views import (admin, attendance, auth, cash, customers, dashboard, employees, expenses,
                        payroll, products, reports, sales)
    for bp in (auth.bp, dashboard.bp, products.bp, sales.bp, customers.bp, employees.bp, attendance.bp,
               payroll.bp, cash.bp, expenses.bp, reports.bp, admin.bp):
        app.register_blueprint(bp)


def _register_template_helpers(app):
    from .models.cash import BALANCE_STATUS_LABELS
    from .models.hr import ATTENDANCE_STATUSES, EMPLOYEE_STATUSES, SALARY_STATUSES
    from .models.sales import PAYMENT_METHODS
    from .services import settings_service
    from .services.export_service import fmt_value
    from .utils.money import fmt_money

    @app.template_filter("money")
    def money_filter(value):
        return fmt_money(value)

    @app.template_filter("dt")
    def dt_filter(value, fmt="%Y-%m-%d %H:%M"):
        if not value:
            return "—"
        if isinstance(value, datetime):
            return value.strftime(fmt)
        if isinstance(value, date):
            return value.strftime("%Y-%m-%d")
        return value

    @app.template_filter("fmtv")
    def fmtv_filter(value, kind="text"):
        return fmt_value(value, kind)

    @app.template_filter("minutes")
    def minutes_filter(m):
        m = int(m or 0)
        return f"{m // 60}س {m % 60}د" if m >= 60 else f"{m} د"

    @app.context_processor
    def inject():
        from .services.cash_service import get_open_shift_for_user
        ctx = {
            "settings": settings_service.get,
            "today": date.today(),
            "now": datetime.now(),
            "PAYMENT_METHODS": PAYMENT_METHODS,
            "ATTENDANCE_STATUSES": ATTENDANCE_STATUSES,
            "EMPLOYEE_STATUSES": EMPLOYEE_STATUSES,
            "SALARY_STATUSES": SALARY_STATUSES,
            "BALANCE_STATUS_LABELS": BALANCE_STATUS_LABELS,
            "form_token": lambda: uuid.uuid4().hex,
        }
        if current_user.is_authenticated:
            ctx["my_open_shift"] = get_open_shift_for_user(current_user)
            if current_user.has_perm("products.manage", "inventory.adjust"):
                from .models import Product
                ctx["low_stock_count"] = db.session.query(Product.id).filter(
                    Product.is_active.is_(True), Product.quantity <= Product.min_stock).count()
        return ctx


def _register_error_handlers(app):
    def _wants_json():
        return request.is_json or request.path.startswith("/api") or "/api/" in request.path

    @app.errorhandler(403)
    def forbidden(e):
        if _wants_json():
            return jsonify({"ok": False, "error": "ليست لديك صلاحية لهذه العملية"}), 403
        return render_template("errors/error.html", code=403,
                               message="ليست لديك صلاحية للوصول إلى هذه الصفحة."), 403

    @app.errorhandler(404)
    def not_found(e):
        if _wants_json():
            return jsonify({"ok": False, "error": "غير موجود"}), 404
        return render_template("errors/error.html", code=404, message="الصفحة المطلوبة غير موجودة."), 404

    @app.errorhandler(CSRFError)
    def csrf_error(e):
        if _wants_json():
            return jsonify({"ok": False, "error": "انتهت صلاحية الجلسة، أعد تحميل الصفحة"}), 400
        flash("انتهت صلاحية النموذج. يرجى إعادة المحاولة.", "warning")
        return redirect(request.referrer or url_for("dashboard.index"))

    @app.errorhandler(500)
    def server_error(e):
        db.session.rollback()
        if _wants_json():
            return jsonify({"ok": False, "error": "حدث خطأ غير متوقع"}), 500
        return render_template("errors/error.html", code=500,
                               message="حدث خطأ غير متوقع. تم تسجيل الخطأ، يرجى المحاولة لاحقاً."), 500
