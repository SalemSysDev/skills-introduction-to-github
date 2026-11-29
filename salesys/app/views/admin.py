import json
from collections import OrderedDict

from flask import Blueprint, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from ..extensions import db
from ..utils.helpers import paginate
from ..models import AuditLog, Employee, Permission, Role, User
from ..services import audit, settings_service, transactional
from ..services.audit import ACTION_LABELS
from ..utils.decorators import permission_required, run
from ..utils.validation import BusinessError, ValidationError, req_int, req_str

bp = Blueprint("admin", __name__, url_prefix="/admin")


# ---------------- المستخدمون ----------------

@bp.route("/users")
@login_required
@permission_required("users.manage")
def users():
    q = db.session.query(User)
    term = (request.args.get("q") or "").strip()
    if term:
        q = q.filter(or_(User.username.ilike(f"%{term}%"), User.full_name.ilike(f"%{term}%")))
    linked = {u.employee_id for u in db.session.query(User).filter(User.employee_id.isnot(None))}
    return render_template("admin/users.html", users=q.order_by(User.id).all(),
                           roles=db.session.query(Role).order_by(Role.id).all(),
                           employees=db.session.query(Employee).filter(Employee.status == "active").order_by(Employee.full_name).all(),
                           linked=linked)


@transactional
def _save_user(form, actor):
    uid = form.get("id", type=int)
    username = req_str(form, "username", "اسم المستخدم", 64)
    if not username.replace("_", "").replace(".", "").isalnum():
        raise ValidationError("اسم المستخدم يقبل الحروف والأرقام و(_ .) فقط")
    role = db.session.get(Role, req_int(form, "role_id", "الدور"))
    if role is None:
        raise ValidationError("الدور غير موجود")
    emp_id = req_int(form, "employee_id", "الموظف", required=False)
    password = form.get("password") or ""
    user = db.session.get(User, uid) if uid else User()
    if user is None:
        raise ValidationError("المستخدم غير موجود")
    active = form.get("active", "1") in ("1", "on")
    if user.id == actor.id and (not active or (user.role.is_super and not role.is_super)):
        raise BusinessError("لا يمكنك إيقاف حسابك أو إزالة صلاحية المدير عن نفسك")
    if role.is_super and not actor.is_super:
        raise BusinessError("فقط مدير النظام يمكنه منح دور مدير النظام")
    if emp_id:
        other = db.session.query(User).filter(User.employee_id == emp_id, User.id != (user.id or 0)).first()
        if other:
            raise ValidationError(f"الموظف مرتبط مسبقاً بالمستخدم {other.username}")
    user.username = username
    user.full_name = req_str(form, "full_name", "الاسم الكامل", 128)
    user.email = req_str(form, "email", "البريد الإلكتروني", 128, False)
    user.role_id = role.id
    user.employee_id = emp_id
    user.active = active
    if password or not uid:
        try:
            user.set_password(password)
        except ValueError as e:
            raise ValidationError(str(e))
    db.session.add(user)
    db.session.flush()
    audit.log("user.update" if uid else "user.create", "user", user.id,
              f"{'تعديل' if uid else 'إنشاء'} المستخدم {username} بدور {role.name}",
              {"role": role.code, "active": active, "password_changed": bool(password)}, user=actor)
    return user


@bp.route("/users/save", methods=["POST"])
@login_required
@permission_required("users.manage")
def save_user():
    run(lambda: _save_user(request.form, current_user), "تم حفظ المستخدم")
    return redirect(url_for("admin.users"))


# ---------------- الأدوار والصلاحيات ----------------

@bp.route("/roles", methods=["GET", "POST"])
@login_required
@permission_required("roles.manage")
def roles():
    if request.method == "POST":
        run(lambda: _save_role(request.form, current_user), "تم حفظ الصلاحيات")
        return redirect(url_for("admin.roles", role=request.form.get("id") or None))
    all_roles = db.session.query(Role).order_by(Role.id).all()
    selected = db.session.get(Role, request.args.get("role", type=int) or all_roles[0].id) if all_roles else None
    groups = OrderedDict()
    for p in db.session.query(Permission).order_by(Permission.id).all():
        groups.setdefault(p.group_name, []).append(p)
    return render_template("admin/roles.html", roles=all_roles, selected=selected, groups=groups,
                           owned=selected.permission_codes() if selected else set())


@transactional
def _save_role(form, actor):
    rid = form.get("id", type=int)
    if rid:
        role = db.session.get(Role, rid)
        if role is None:
            raise ValidationError("الدور غير موجود")
        if role.is_super:
            raise BusinessError("دور مدير النظام يملك جميع الصلاحيات ولا يمكن تقييده")
    else:
        code = req_str(form, "code", "رمز الدور", 32)
        if db.session.query(Role.id).filter_by(code=code).first():
            raise ValidationError("رمز الدور مستخدم مسبقاً")
        role = Role(code=code, is_super=False, is_system=False)
        db.session.add(role)
    role.name = req_str(form, "name", "اسم الدور", 64)
    role.description = req_str(form, "description", "الوصف", 255, False)
    codes = set(form.getlist("permissions"))
    old = role.permission_codes() if rid else set()
    role.permissions = db.session.query(Permission).filter(Permission.code.in_(codes)).all() if codes else []
    db.session.flush()
    audit.log("role.update" if rid else "role.create", "role", role.id, f"صلاحيات الدور {role.name}",
              {"added": sorted(codes - old), "removed": sorted(old - codes)}, user=actor)
    return role


# ---------------- الإعدادات ----------------

@bp.route("/settings", methods=["GET", "POST"])
@login_required
@permission_required("settings.manage")
def settings():
    if request.method == "POST":
        @transactional
        def save():
            values = {k: request.form.get(k, "0" if settings_service.DEFAULTS[k][1] == "bool" else None)
                      for k in settings_service.DEFAULTS}
            values = {k: v for k, v in values.items() if v is not None}
            changed = settings_service.set_many(values, current_user)
            if changed:
                audit.log("settings.update", "settings", None, f"تعديل {len(changed)} إعداد", changed, user=current_user)
            return changed
        run(save, "تم حفظ الإعدادات")
        return redirect(url_for("admin.settings"))
    groups = OrderedDict()
    for key, (default, vtype, label, group, choices) in settings_service.DEFAULTS.items():
        groups.setdefault(group, []).append({"key": key, "type": vtype, "label": label, "choices": choices,
                                             "value": settings_service.get(key)})
    return render_template("admin/settings.html", groups=groups)


# ---------------- سجل التدقيق ----------------

@bp.route("/audit")
@login_required
@permission_required("audit.view")
def audit_log():
    q = db.session.query(AuditLog)
    if request.args.get("user"):
        q = q.filter(AuditLog.user_id == request.args.get("user", type=int))
    if request.args.get("action"):
        q = q.filter(AuditLog.action == request.args["action"])
    term = (request.args.get("q") or "").strip()
    if term:
        q = q.filter(AuditLog.description.ilike(f"%{term}%"))
    from ..utils.validation import day_bounds, parse_date_arg
    d_from, d_to = parse_date_arg(request.args.get("from")), parse_date_arg(request.args.get("to"))
    if d_from or d_to:
        start, end = day_bounds(d_from or d_to, d_to or d_from)
        q = q.filter(AuditLog.created_at.between(start, end))
    page = paginate(q.order_by(AuditLog.id.desc()), per_page=50)
    return render_template("admin/audit.html", page=page, labels=ACTION_LABELS,
                           users=db.session.query(User).order_by(User.full_name).all(), json=json)
