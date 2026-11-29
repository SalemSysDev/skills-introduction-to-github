from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from ..extensions import db
from .base import TimestampMixin, utcnow_local

role_permissions = db.Table(
    "role_permissions",
    db.Column("role_id", db.Integer, db.ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    db.Column("permission_id", db.Integer, db.ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True),
)


class Permission(db.Model):
    __tablename__ = "permissions"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(64), unique=True, nullable=False)
    name = db.Column(db.String(128), nullable=False)
    group_name = db.Column(db.String(64), nullable=False)


class Role(db.Model):
    __tablename__ = "roles"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(32), unique=True, nullable=False)
    name = db.Column(db.String(64), nullable=False)
    description = db.Column(db.String(255))
    is_super = db.Column(db.Boolean, nullable=False, default=False)
    is_system = db.Column(db.Boolean, nullable=False, default=False)

    permissions = db.relationship("Permission", secondary=role_permissions, lazy="selectin")

    def permission_codes(self):
        return {p.code for p in self.permissions}


class User(UserMixin, TimestampMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    full_name = db.Column(db.String(128), nullable=False)
    email = db.Column(db.String(128))
    role_id = db.Column(db.Integer, db.ForeignKey("roles.id", ondelete="RESTRICT"), nullable=False)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id", ondelete="SET NULL"), unique=True)
    active = db.Column(db.Boolean, nullable=False, default=True)
    last_login_at = db.Column(db.DateTime)
    failed_logins = db.Column(db.Integer, nullable=False, default=0)
    locked_until = db.Column(db.DateTime)

    role = db.relationship("Role", lazy="joined")
    employee = db.relationship("Employee", back_populates="user", foreign_keys=[employee_id])

    @property
    def is_active(self):
        return bool(self.active)

    @property
    def is_super(self):
        return bool(self.role and self.role.is_super)

    def set_password(self, password):
        if not password or len(password) < 6:
            raise ValueError("كلمة المرور يجب ألا تقل عن 6 أحرف")
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password or "")

    def has_perm(self, *codes):
        """يتحقق من امتلاك المستخدم لأي صلاحية من الصلاحيات المذكورة."""
        if not self.is_active or not self.role:
            return False
        if self.role.is_super:
            return True
        owned = self._perm_cache()
        return any(c in owned for c in codes)

    def _perm_cache(self):
        cache = getattr(self, "_perms", None)
        if cache is None:
            cache = self.role.permission_codes()
            self._perms = cache
        return cache

    def can_access_locked(self):
        return not self.locked_until or self.locked_until < utcnow_local()
