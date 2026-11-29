from flask import Blueprint, Response, abort, render_template
from flask_login import current_user, login_required

from ..services import audit, export_service
from ..services import report_service as rs
from ..utils.decorators import permission_required
from ..utils.helpers import date_range_from_args

bp = Blueprint("reports", __name__, url_prefix="/reports")

REPORT_PERMS = ("reports.sales", "reports.financial", "reports.hr", "reports.inventory", "reports.cash")


@bp.route("/")
@login_required
@permission_required(*REPORT_PERMS)
def index():
    available = [(k, title, icon) for k, (title, perm, icon, _) in rs.REPORTS.items() if current_user.has_perm(perm)]
    return render_template("reports/index.html", available=available)


def _build(key):
    if key not in rs.REPORTS:
        abort(404)
    _title, perm, _icon, _fn = rs.REPORTS[key]
    if not current_user.has_perm(perm):
        abort(403)
    d_from, d_to = date_range_from_args()
    return rs.build(key, d_from, d_to), d_from, d_to


@bp.route("/<key>")
@login_required
@permission_required(*REPORT_PERMS)
def view(key):
    report, d_from, d_to = _build(key)
    return render_template("reports/view.html", report=report, d_from=d_from, d_to=d_to, key=key)


@bp.route("/<key>/export.<fmt>")
@login_required
@permission_required(*REPORT_PERMS)
def export(key, fmt):
    report, d_from, d_to = _build(key)
    fname = f"{key}_{d_from:%Y%m%d}_{d_to:%Y%m%d}"
    audit.log("report.export", "report", key, f"تصدير {report.title} ({fmt})", commit=True)
    if fmt == "pdf":
        return Response(export_service.report_pdf(report), mimetype="application/pdf",
                        headers={"Content-Disposition": f"attachment; filename={fname}.pdf"})
    if fmt == "xlsx":
        return Response(export_service.report_excel(report),
                        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f"attachment; filename={fname}.xlsx"})
    abort(404)
