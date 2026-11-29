from datetime import timedelta
from urllib.parse import urlparse

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from ..extensions import db
from ..models import User, utcnow_local
from ..services import audit

bp = Blueprint("auth", __name__)

MAX_FAILED = 5
LOCK_MINUTES = 15


def _safe_next(target):
    if not target:
        return None
    parsed = urlparse(target)
    if parsed.netloc or parsed.scheme or not target.startswith("/"):
        return None
    return target


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        user = db.session.query(User).filter_by(username=username).first()
        if user and not user.can_access_locked():
            flash("تم قفل الحساب مؤقتاً بسبب محاولات دخول فاشلة متكررة. حاول لاحقاً.", "danger")
            return render_template("auth/login.html", username=username), 429
        if user is None or not user.check_password(password) or not user.is_active:
            if user is not None:
                user.failed_logins = (user.failed_logins or 0) + 1
                if user.failed_logins >= MAX_FAILED:
                    user.locked_until = utcnow_local() + timedelta(minutes=LOCK_MINUTES)
                    user.failed_logins = 0
                audit.log("login_failed", "user", user.id, f"محاولة دخول فاشلة لـ {username}", user=user)
                db.session.commit()
            flash("اسم المستخدم أو كلمة المرور غير صحيحة، أو الحساب موقوف.", "danger")
            return render_template("auth/login.html", username=username), 401
        user.failed_logins = 0
        user.locked_until = None
        user.last_login_at = utcnow_local()
        session.clear()
        login_user(user, remember=bool(request.form.get("remember")))
        session.permanent = True
        audit.log("login", "user", user.id, f"تسجيل دخول {user.username}", user=user, commit=True)
        return redirect(_safe_next(request.args.get("next")) or url_for("dashboard.index"))
    return render_template("auth/login.html")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    audit.log("logout", "user", current_user.id, f"تسجيل خروج {current_user.username}", commit=True)
    logout_user()
    session.clear()
    flash("تم تسجيل الخروج بنجاح.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        current = request.form.get("current_password") or ""
        new = request.form.get("new_password") or ""
        confirm = request.form.get("confirm_password") or ""
        if not current_user.check_password(current):
            flash("كلمة المرور الحالية غير صحيحة.", "danger")
        elif new != confirm:
            flash("كلمتا المرور غير متطابقتين.", "danger")
        else:
            try:
                current_user.set_password(new)
                audit.log("user.update", "user", current_user.id, "تغيير كلمة المرور")
                db.session.commit()
                flash("تم تغيير كلمة المرور بنجاح.", "success")
                return redirect(url_for("auth.profile"))
            except ValueError as e:
                flash(str(e), "danger")
    return render_template("auth/profile.html")
