"""أوامر سطر الأوامر: تهيئة قاعدة البيانات، إنشاء المدير، تعبئة بيانات تجريبية."""
import random
from datetime import date, datetime, time, timedelta

import click

from .extensions import db
from .permissions import DEFAULT_ROLES, PERMISSIONS, ROLE_EMPLOYEE, ROLE_SALES_MANAGER, ROLE_SUPER_ADMIN


def seed_core():
    """الصلاحيات والأدوار والصندوق الافتراضي (آمن للتكرار)."""
    from .models import CashRegister, Permission, Role
    perms = {p.code: p for p in db.session.query(Permission).all()}
    for code, name, group in PERMISSIONS:
        if code not in perms:
            perms[code] = Permission(code=code, name=name, group_name=group)
            db.session.add(perms[code])
        else:
            perms[code].name, perms[code].group_name = name, group
    db.session.flush()
    for code, spec in DEFAULT_ROLES.items():
        role = db.session.query(Role).filter_by(code=code).first()
        if role is None:
            role = Role(code=code, name=spec["name"], description=spec["description"],
                        is_super=spec["is_super"], is_system=True)
            role.permissions = [perms[c] for c in spec["permissions"]]
            db.session.add(role)
        elif role.is_super:
            role.permissions = list(perms.values())
    if not db.session.query(CashRegister).first():
        db.session.add(CashRegister(name="الصندوق الرئيسي", location="الفرع الرئيسي"))
    db.session.commit()


def create_admin_user(username, password, full_name="مدير النظام"):
    from .models import Role, User
    role = db.session.query(Role).filter_by(code=ROLE_SUPER_ADMIN).one()
    user = db.session.query(User).filter_by(username=username).first()
    if user is None:
        user = User(username=username, full_name=full_name, role_id=role.id)
        db.session.add(user)
    user.set_password(password)
    db.session.commit()
    return user


def register_cli(app):
    @app.cli.command("init-db")
    @click.option("--drop", is_flag=True, help="حذف الجداول الموجودة أولاً (يحذف جميع البيانات!)")
    def init_db(drop):
        """إنشاء الجداول وتهيئة الصلاحيات والأدوار."""
        if drop:
            click.confirm("سيتم حذف جميع البيانات. متابعة؟", abort=True)
            db.drop_all()
        db.create_all()
        seed_core()
        click.echo("تم إنشاء الجداول وتهيئة الصلاحيات والأدوار.")

    @app.cli.command("create-admin")
    @click.option("--username", prompt="اسم المستخدم", default="admin")
    @click.option("--password", prompt="كلمة المرور", hide_input=True, confirmation_prompt=True)
    @click.option("--name", default="مدير النظام")
    def create_admin(username, password, name):
        """إنشاء حساب مدير النظام أو إعادة تعيين كلمة مروره."""
        seed_core()
        create_admin_user(username, password, name)
        click.echo(f"تم إنشاء/تحديث المدير: {username}")

    @app.cli.command("seed-demo")
    @click.option("--days", default=45, help="عدد أيام البيانات التجريبية")
    def seed_demo(days):
        """تعبئة بيانات تجريبية واقعية لتجربة النظام (لا تستخدمه في بيئة الإنتاج)."""
        seed_demo_data(days)
        click.echo("تمت تعبئة البيانات التجريبية. حسابات الدخول: admin/admin123 ، manager/manager123 ، "
                   "cashier1/cashier123 ، cashier2/cashier123")


def seed_demo_data(days=45):
    from .models import (Attendance, CashRegister, Customer, Employee, Product, Role, Shift, User)
    from .services import attendance_service, cash_service, expense_service, inventory_service, payroll_service, sales_service
    from .services import settings_service
    from .models import base as model_base

    seed_core()
    rnd = random.Random(42)
    admin = create_admin_user("admin", "admin123")
    roles = {r.code: r for r in db.session.query(Role).all()}

    def emp(no, name, title, salary, allowances, phone):
        e = db.session.query(Employee).filter_by(emp_no=no).first()
        if e is None:
            e = Employee(emp_no=no, full_name=name, job_title=title, basic_salary=salary, allowances=allowances,
                         phone=phone, hire_date=date.today() - timedelta(days=400))
            db.session.add(e)
            db.session.flush()
        return e

    e_mgr = emp("E-001", "خالد عبدالله العتيبي", "مشرف مبيعات", 7000, 1000, "0500000001")
    e_c1 = emp("E-002", "سارة محمد القحطاني", "كاشير", 4500, 500, "0500000002")
    e_c2 = emp("E-003", "فهد سعد الدوسري", "كاشير", 4200, 500, "0500000003")
    e_st = emp("E-004", "نورة علي الشهري", "أمين مستودع", 5000, 600, "0500000004")

    def user(username, pw, name, role, employee):
        u = db.session.query(User).filter_by(username=username).first()
        if u is None:
            u = User(username=username, full_name=name, role_id=roles[role].id, employee_id=employee.id)
            u.set_password(pw)
            db.session.add(u)
        return u

    user("manager", "manager123", e_mgr.full_name, ROLE_SALES_MANAGER, e_mgr)
    c1 = user("cashier1", "cashier123", e_c1.full_name, ROLE_EMPLOYEE, e_c1)
    c2 = user("cashier2", "cashier123", e_c2.full_name, ROLE_EMPLOYEE, e_c2)
    db.session.commit()

    if db.session.query(Product).count() == 0:
        catalog = {
            "مواد غذائية": [("أرز بسمتي 5 كجم", 38, 49.5), ("زيت دوار الشمس 1.8 لتر", 17, 23), ("سكر 2 كجم", 7.5, 10),
                            ("معكرونة 500 جم", 2.4, 3.75), ("شاي 100 كيس", 11, 15.5)],
            "مشروبات": [("مياه معدنية 12 حبة", 9, 13), ("عصير برتقال 1 لتر", 4.5, 7), ("مشروب غازي 6 علب", 10, 14.5)],
            "منظفات": [("مسحوق غسيل 3 كجم", 22, 31), ("سائل جلي 1 لتر", 6, 9.25), ("مناديل 10 علب", 15, 21)],
            "ألبان": [("حليب طازج 2 لتر", 8.5, 11), ("لبن 1 لتر", 4, 5.5), ("جبن شرائح", 9, 13.75)],
        }
        i = 1
        for cat_name, items in catalog.items():
            cat = inventory_service.save_category(cat_name, None, admin)
            for name, cost, price in items:
                inventory_service.create_product({"sku": f"P{i:04d}", "barcode": f"628100000{i:04d}", "name": name,
                                                  "category_id": cat.id, "unit": "قطعة", "cost_price": sales_service.q2(cost),
                                                  "sale_price": sales_service.q2(price), "min_stock": 15,
                                                  "is_active": True}, rnd.randint(150, 400), admin)
                i += 1
    customers = db.session.query(Customer).all()
    if not customers:
        for name, phone in [("مؤسسة الريان", "0551111111"), ("بقالة الحي", "0552222222"), ("مطعم السنابل", "0553333333")]:
            customers.append(sales_service.save_customer({"name": name, "phone": phone, "credit_limit": 0}, admin))

    if db.session.query(Shift).count() > 0:
        return  # البيانات موجودة مسبقاً

    register = db.session.query(CashRegister).first()
    products = db.session.query(Product).all()
    settings_service.set_many({"tax_rate": "15", "company_phone": "011-0000000",
                               "company_address": "الرياض - شارع الملك فهد"}, admin)
    db.session.commit()

    # محاكاة الأيام الماضية بتثبيت «الوقت الحالي» داخل النماذج
    original_now = model_base.utcnow_local
    start_day = date.today() - timedelta(days=days)
    weekend = settings_service.weekend_days()
    try:
        for offset in range(days + 1):
            day = start_day + timedelta(days=offset)
            if day.weekday() in weekend:
                continue
            clock = {"t": datetime.combine(day, time(8, 0))}

            def fake_now():
                return clock["t"]
            _patch_now(fake_now)

            # الحضور
            for e in (e_mgr, e_c1, e_c2, e_st):
                r = rnd.random()
                if r < 0.05:
                    status, tin = "absent_unexcused", None
                elif r < 0.08:
                    status, tin = "absent_excused", None
                elif r < 0.2:
                    status, tin = "late", time(8, rnd.randint(20, 59))
                else:
                    status, tin = "present", time(7, rnd.randint(45, 59))
                if day == date.today():
                    continue
                db.session.add(Attendance(employee_id=e.id, work_date=day, status=status,
                                          check_in=datetime.combine(day, tin) if tin else None,
                                          check_out=datetime.combine(day, time(16, rnd.randint(0, 30))) if tin else None,
                                          late_minutes=attendance_service.compute_late_minutes(datetime.combine(day, tin)) if tin else 0,
                                          worked_minutes=480 if tin else 0, source="manual", created_by_id=admin.id))
                last = db.session.query(Attendance).order_by(Attendance.id.desc()).first()
                if last and last.status in ("present", "late"):
                    last.status = "late" if last.late_minutes else "present"
            db.session.commit()
            if day == date.today():
                break

            for cashier in (c1, c2):
                clock["t"] = datetime.combine(day, time(8, 5))
                shift = cash_service.open_shift(register.id if cashier is c1 else _second_register(admin).id,
                                                cashier, 500, admin)
                for _ in range(rnd.randint(4, 10)):
                    clock["t"] += timedelta(minutes=rnd.randint(10, 50))
                    method = rnd.choices(["cash", "card", "credit"], [6, 3, 1])[0]
                    items = [{"product_id": p.id, "quantity": rnd.randint(1, 4)} for p in rnd.sample(products, rnd.randint(1, 4))]
                    data = {"items": items, "payment_method": method, "discount_type": "amount",
                            "discount_value": rnd.choice([0, 0, 0, 2, 5])}
                    if method == "credit":
                        data["customer_id"] = rnd.choice(customers).id
                    try:
                        sales_service.create_sale(cashier, data)
                    except Exception:
                        db.session.rollback()
                if rnd.random() < 0.3:
                    clock["t"] += timedelta(minutes=5)
                    expense_service.create_expense("ضيافة", rnd.choice([15, 25, 40]), day, "مستلزمات ضيافة",
                                                   "cash", cashier)
                clock["t"] = datetime.combine(day, time(16, 10))
                expected = cash_service.shift_totals(shift)["expected"]
                diff = rnd.choice([0, 0, 0, 0, -5, -10, 3, 0])
                cash_service.close_shift(shift.id, expected + diff, cashier, "إغلاق نهاية اليوم")
    finally:
        _patch_now(original_now)

    # رواتب الشهر الماضي: إعداد واعتماد
    last_month = date.today().replace(day=1) - timedelta(days=1)
    payroll_service.add_bonus(e_c1.id, "bonus", 300, last_month, "تميز في المبيعات", admin)
    payroll_service.add_deduction(e_c2.id, 100, last_month, "مخالفة تعليمات العمل", admin)
    payroll_service.generate(last_month.year, last_month.month, admin)
    db.session.commit()


def _second_register(admin):
    from .models import CashRegister
    reg = db.session.query(CashRegister).filter_by(name="صندوق 2").first()
    if reg is None:
        from .services import cash_service
        reg = cash_service.save_register("صندوق 2", "الفرع الرئيسي", True, admin)
    return reg


def _patch_now(fn):
    """يستبدل دالة الوقت في جميع الوحدات التي استوردتها (للبيانات التجريبية فقط)."""
    import sys
    for name, mod in list(sys.modules.items()):
        if name.startswith("app.") and hasattr(mod, "utcnow_local"):
            setattr(mod, "utcnow_local", fn)
