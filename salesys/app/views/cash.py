from flask import Blueprint, Response, abort, current_app, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..utils.helpers import paginate
from ..models import CashRegister, CashTransaction, Shift, User
from ..services import cash_service, export_service
from ..utils.decorators import permission_required, run
from ..utils.validation import day_bounds, parse_date_arg, req_int, req_money, req_str

bp = Blueprint("cash", __name__, url_prefix="/cash")


def _can_view_shift(shift):
    return current_user.has_perm("cash.view_all", "cash.manage") or shift.user_id == current_user.id


@bp.route("/")
@login_required
@permission_required("cash.operate", "cash.view_all", "cash.manage")
def index():
    my_shift = cash_service.get_open_shift_for_user(current_user)
    my_totals = cash_service.shift_totals(my_shift) if my_shift else None
    open_shifts = []
    if current_user.has_perm("cash.view_all", "cash.manage"):
        for s in db.session.query(Shift).filter_by(status="open").order_by(Shift.id).all():
            open_shifts.append((s, cash_service.shift_totals(s)))
    registers = db.session.query(CashRegister).filter_by(is_active=True).order_by(CashRegister.name).all()
    busy = {s.register_id for s in db.session.query(Shift).filter_by(status="open")}
    users = db.session.query(User).filter_by(active=True).order_by(User.full_name).all() \
        if current_user.has_perm("cash.manage") else []
    return render_template("cash/index.html", my_shift=my_shift, my_totals=my_totals, open_shifts=open_shifts,
                           registers=registers, busy=busy, users=users)


@bp.route("/open", methods=["POST"])
@login_required
@permission_required("cash.operate", "cash.manage")
def open_shift():
    f = request.form
    responsible = current_user
    if f.get("user_id") and int(f.get("user_id")) != current_user.id:
        if not current_user.has_perm("cash.manage"):
            abort(403)
        responsible = db.get_or_404(User, int(f["user_id"]))
    shift, _ = run(lambda: cash_service.open_shift(req_int(f, "register_id", "الصندوق"), responsible,
                                                   req_money(f, "opening_balance", "الرصيد الافتتاحي"), current_user),
                   "تم فتح الوردية بنجاح")
    return redirect(url_for("cash.shift", shift_id=shift.id) if shift else url_for("cash.index"))


@bp.route("/shift/<int:shift_id>")
@login_required
def shift(shift_id):
    s = db.get_or_404(Shift, shift_id)
    if not _can_view_shift(s):
        abort(403)
    totals = cash_service.shift_totals(s)
    reversed_ids = {t.reversal_of_id for t in s.transactions if t.reversal_of_id}
    return render_template("cash/shift.html", s=s, totals=totals, breakdown=cash_service.shift_breakdown(s),
                           reversed_ids=reversed_ids)


@bp.route("/shift/<int:shift_id>/pdf")
@login_required
def shift_pdf(shift_id):
    s = db.get_or_404(Shift, shift_id)
    if not _can_view_shift(s):
        abort(403)
    data = export_service.shift_pdf(s, cash_service.shift_totals(s), cash_service.shift_breakdown(s))
    return Response(data, mimetype="application/pdf", headers={"Content-Disposition": f"inline; filename=shift-{s.id}.pdf"})


@bp.route("/shift/<int:shift_id>/close", methods=["POST"])
@login_required
@permission_required("cash.operate", "cash.manage")
def close(shift_id):
    s = db.get_or_404(Shift, shift_id)
    if s.user_id != current_user.id and not current_user.has_perm("cash.manage"):
        abort(403)
    res, _ = run(lambda: cash_service.close_shift(shift_id, req_money(request.form, "actual_balance", "الرصيد الفعلي"),
                                                  current_user, request.form.get("notes")))
    if res:
        from flask import flash
        level = {"balanced": "success", "shortage": "danger", "surplus": "warning"}[res.balance_status]
        msg = f"تم إغلاق الوردية. حالة الصندوق: {res.balance_status_label}"
        if res.shortage:
            msg += f" — العجز: {res.shortage}"
        if res.surplus:
            msg += f" — الفائض: {res.surplus}"
        flash(msg, level)
    return redirect(url_for("cash.shift", shift_id=shift_id))


@bp.route("/shift/<int:shift_id>/movement", methods=["POST"])
@login_required
@permission_required("cash.manage")
def movement(shift_id):
    f = request.form
    direction = "in" if f.get("direction") == "in" else "out"
    run(lambda: cash_service.manual_movement(shift_id, direction, req_money(f, "amount", "المبلغ", allow_zero=False),
                                             current_user, req_str(f, "description", "السبب"), f.get("request_token")),
        "تم تسجيل الحركة")
    return redirect(url_for("cash.shift", shift_id=shift_id))


@bp.route("/txn/<int:txn_id>/reverse", methods=["POST"])
@login_required
@permission_required("cash.manage")
def reverse(txn_id):
    txn = db.get_or_404(CashTransaction, txn_id)
    run(lambda: cash_service.reverse_manual(txn_id, current_user, request.form.get("reason", "").strip()),
        "تم تسجيل القيد العكسي")
    return redirect(url_for("cash.shift", shift_id=txn.shift_id))


@bp.route("/shifts")
@login_required
@permission_required("cash.operate", "cash.view_all", "cash.manage")
def shifts():
    q = db.session.query(Shift)
    if not current_user.has_perm("cash.view_all", "cash.manage"):
        q = q.filter(Shift.user_id == current_user.id)
    elif request.args.get("user"):
        q = q.filter(Shift.user_id == request.args.get("user", type=int))
    if request.args.get("register"):
        q = q.filter(Shift.register_id == request.args.get("register", type=int))
    if request.args.get("balance"):
        q = q.filter(Shift.balance_status == request.args["balance"])
    d_from, d_to = parse_date_arg(request.args.get("from")), parse_date_arg(request.args.get("to"))
    if d_from or d_to:
        start, end = day_bounds(d_from or d_to, d_to or d_from)
        q = q.filter(Shift.opened_at.between(start, end))
    page = paginate(q.order_by(Shift.id.desc()), per_page=current_app.config["ITEMS_PER_PAGE"])
    return render_template("cash/shifts.html", page=page,
                           registers=db.session.query(CashRegister).order_by(CashRegister.name).all(),
                           users=db.session.query(User).order_by(User.full_name).all())


@bp.route("/registers", methods=["GET", "POST"])
@login_required
@permission_required("cash.manage")
def registers():
    if request.method == "POST":
        f = request.form
        run(lambda: cash_service.save_register(req_str(f, "name", "اسم الصندوق", 64),
                                               req_str(f, "location", "الموقع", 128, False),
                                               f.get("is_active", "1") in ("1", "on"), current_user,
                                               f.get("id", type=int)), "تم حفظ الصندوق")
        return redirect(url_for("cash.registers"))
    return render_template("cash/registers.html", registers=db.session.query(CashRegister).order_by(CashRegister.id).all())
