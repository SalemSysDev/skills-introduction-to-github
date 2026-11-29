import os
import sys
from datetime import date, timedelta
from decimal import Decimal

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app  # noqa: E402
from app.cli import seed_core  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import CashRegister, Category, Customer, Employee, Role, User  # noqa: E402
from app.permissions import ROLE_EMPLOYEE, ROLE_SALES_MANAGER, ROLE_SUPER_ADMIN  # noqa: E402
from app.services import inventory_service  # noqa: E402

D = Decimal


@pytest.fixture()
def app():
    app = create_app("testing")
    with app.app_context():
        db.drop_all()
        db.create_all()
        seed_core()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def _user(username, role_code, employee=None):
    role = db.session.query(Role).filter_by(code=role_code).one()
    u = User(username=username, full_name=username.title(), role_id=role.id,
             employee_id=employee.id if employee else None)
    u.set_password("secret123")
    db.session.add(u)
    db.session.commit()
    return u


@pytest.fixture()
def world(app):
    """بيانات أساسية: موظفون ومستخدمون بالأدوار الثلاثة ومنتجات وصندوق."""
    hire = date.today() - timedelta(days=365)
    e1 = Employee(emp_no="E1", full_name="كاشير 1", job_title="كاشير", hire_date=hire,
                  basic_salary=D("2600.00"), allowances=D("400.00"))
    e2 = Employee(emp_no="E2", full_name="كاشير 2", job_title="كاشير", hire_date=hire,
                  basic_salary=D("3000.00"), allowances=D("0"))
    em = Employee(emp_no="E3", full_name="مشرف", job_title="مشرف", hire_date=hire, basic_salary=D("5000"))
    db.session.add_all([e1, e2, em])
    db.session.commit()
    admin = _user("admin", ROLE_SUPER_ADMIN)
    manager = _user("manager", ROLE_SALES_MANAGER, em)
    cashier = _user("cashier", ROLE_EMPLOYEE, e1)
    cashier2 = _user("cashier2", ROLE_EMPLOYEE, e2)
    cat = Category(name="عام")
    db.session.add(cat)
    db.session.commit()
    p1 = inventory_service.create_product({"sku": "A1", "barcode": None, "name": "منتج أ", "category_id": cat.id,
                                           "unit": "قطعة", "cost_price": D("6.00"), "sale_price": D("10.00"),
                                           "min_stock": 5, "is_active": True}, 100, admin)
    p2 = inventory_service.create_product({"sku": "B1", "barcode": "999", "name": "منتج ب", "category_id": cat.id,
                                           "unit": "قطعة", "cost_price": D("0.70"), "sale_price": D("1.15"),
                                           "min_stock": 0, "is_active": True}, 10, admin)
    cust = Customer(name="عميل آجل", credit_limit=D("0"))
    db.session.add(cust)
    db.session.commit()
    register = db.session.query(CashRegister).first()
    return dict(admin=admin, manager=manager, cashier=cashier, cashier2=cashier2, e1=e1, e2=e2, em=em,
                p1=p1, p2=p2, cust=cust, register=register)


def login(client, username, password="secret123"):
    return client.post("/login", data={"username": username, "password": password})
