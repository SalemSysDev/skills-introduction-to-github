"""اختبارات الصلاحيات والأمان عبر واجهة HTTP."""
from datetime import date, timedelta
from decimal import Decimal

from app.extensions import db
from app.models import AuditLog, Salary, Sale
from app.services import cash_service, payroll_service, sales_service

from .conftest import login

D = Decimal


def test_login_required_and_bad_password(client, world):
    assert client.get("/").status_code == 302
    assert login(client, "cashier", "wrong").status_code == 401
    assert db.session.query(AuditLog).filter_by(action="login_failed").count() == 1
    assert login(client, "cashier").status_code == 302


def test_account_lockout_after_failed_attempts(client, world):
    for _ in range(5):
        login(client, "cashier", "wrong")
    assert login(client, "cashier").status_code == 429  # مقفل حتى مع كلمة المرور الصحيحة


def test_employee_cannot_access_admin_areas(client, world):
    login(client, "cashier")
    for url in ["/admin/users", "/admin/roles", "/admin/settings", "/admin/audit", "/payroll/", "/employees/",
                "/reports/profit_loss", "/reports/payroll", "/expenses/", "/cash/registers", "/payroll/adjustments"]:
        assert client.get(url).status_code == 403, url
    assert client.get("/sales/pos").status_code == 200


def test_employee_cannot_see_other_salaries_or_sales(client, world):
    w = world
    y, m = (date.today().replace(day=1) - timedelta(days=1)).year, (date.today().replace(day=1) - timedelta(days=1)).month
    payroll_service.generate(y, m, w["admin"])
    other = db.session.query(Salary).filter_by(employee_id=w["e2"].id).one()
    mine = db.session.query(Salary).filter_by(employee_id=w["e1"].id).one()
    payroll_service.approve(other.id, w["admin"])
    login(client, "cashier")
    assert client.get(f"/payroll/{other.id}").status_code == 403
    assert client.get(f"/payroll/{other.id}/pdf").status_code == 403
    assert client.get(f"/payroll/{mine.id}").status_code == 403  # المسودة غير مرئية للموظف
    payroll_service.approve(mine.id, w["admin"])
    assert client.get(f"/payroll/{mine.id}").status_code == 200

    cash_service.open_shift(w["register"].id, w["cashier2"], D("0"), w["admin"])
    sale = sales_service.create_sale(w["cashier2"], {"items": [{"product_id": w["p1"].id, "quantity": 1}],
                                                     "payment_method": "cash"})
    assert client.get(f"/sales/{sale.id}").status_code == 403
    assert client.get(f"/sales/{sale.id}/pdf").status_code == 403
    body = client.get("/sales/").get_data(as_text=True)
    assert sale.invoice_no not in body


def test_employee_cannot_cancel_or_edit_sales(client, world):
    w = world
    cash_service.open_shift(w["register"].id, w["cashier"], D("0"), w["admin"])
    sale = sales_service.create_sale(w["cashier"], {"items": [{"product_id": w["p1"].id, "quantity": 1}],
                                                    "payment_method": "cash"})
    login(client, "cashier")
    assert client.post(f"/sales/{sale.id}/cancel", data={"reason": "test"}).status_code == 403
    assert client.get(f"/sales/pos?edit={sale.id}").status_code == 403
    r = client.post("/sales/api/create", json={"edit_sale_id": sale.id, "edit_reason": "x y z",
                                               "items": [{"product_id": w["p1"].id, "quantity": 2}],
                                               "payment_method": "cash"})
    assert r.status_code == 400 and r.get_json()["ok"] is False
    assert db.session.get(Sale, sale.id).status == "completed"


def test_pos_api_creates_sale_and_rejects_duplicates(client, world):
    w = world
    cash_service.open_shift(w["register"].id, w["cashier"], D("0"), w["admin"])
    login(client, "cashier")
    payload = {"items": [{"product_id": w["p2"].id, "quantity": 2}], "payment_method": "cash", "request_token": "abc123"}
    r = client.post("/sales/api/create", json=payload)
    assert r.status_code == 200 and r.get_json()["total"] == "2.30"
    r2 = client.post("/sales/api/create", json=payload)
    assert r2.status_code == 400 and "مسبقاً" in r2.get_json()["error"]


def test_manager_role_permissions(client, world):
    login(client, "manager")
    assert client.get("/reports/sales_daily").status_code == 200
    assert client.get("/reports/profit_loss").status_code == 403
    assert client.get("/payroll/").status_code == 403
    assert client.get("/employees/").status_code == 200
    assert client.get("/admin/users").status_code == 403


def test_admin_can_edit_role_permissions(client, world):
    from app.models import Role
    login(client, "admin")
    role = db.session.query(Role).filter_by(code="sales_manager").one()
    codes = sorted(role.permission_codes() | {"cash.view_all"})
    r = client.post("/admin/roles", data={"id": role.id, "name": role.name, "permissions": codes})
    assert r.status_code == 302
    db.session.expire_all()
    assert "cash.view_all" in db.session.query(Role).filter_by(code="sales_manager").one().permission_codes()


def test_csrf_protection_enabled_in_production_config():
    from app import create_app
    app = create_app("production")
    assert app.config.get("WTF_CSRF_ENABLED", True) is True


def test_all_reports_render_and_export(client, world):
    from app.services.report_service import REPORTS
    w = world
    cash_service.open_shift(w["register"].id, w["cashier"], D("10"), w["admin"])
    sales_service.create_sale(w["cashier"], {"items": [{"product_id": w["p1"].id, "quantity": 2}], "payment_method": "cash"})
    login(client, "admin")
    for key in REPORTS:
        assert client.get(f"/reports/{key}?preset=month").status_code == 200, key
        pdf = client.get(f"/reports/{key}/export.pdf?preset=month")
        assert pdf.status_code == 200 and pdf.data[:4] == b"%PDF", key
        xl = client.get(f"/reports/{key}/export.xlsx?preset=month")
        assert xl.status_code == 200 and xl.data[:2] == b"PK", key
