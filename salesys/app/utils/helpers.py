import calendar
from datetime import date, timedelta

from flask import request

from .validation import parse_date_arg


def date_range_from_args(default="month"):
    today = date.today()
    preset = request.args.get("preset")
    if preset == "today":
        return today, today
    if preset == "yesterday":
        y = today - timedelta(days=1)
        return y, y
    if preset == "week":
        return today - timedelta(days=today.weekday()), today
    if preset == "month":
        return today.replace(day=1), today
    if preset == "last_month":
        last = today.replace(day=1) - timedelta(days=1)
        return last.replace(day=1), last
    if preset == "year":
        return today.replace(month=1, day=1), today
    if default == "today":
        d_from = d_to = today
    elif default == "year":
        d_from, d_to = today.replace(month=1, day=1), today
    else:
        d_from, d_to = today.replace(day=1), today
    d_from = parse_date_arg(request.args.get("from"), d_from)
    d_to = parse_date_arg(request.args.get("to"), d_to)
    if d_from > d_to:
        d_from, d_to = d_to, d_from
    return d_from, d_to


def month_bounds(year, month):
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def period_from_args():
    today = date.today()
    try:
        year = int(request.args.get("year", today.year))
        month = int(request.args.get("month", today.month))
        if not (1 <= month <= 12 and 2000 <= year <= 2100):
            raise ValueError
    except ValueError:
        year, month = today.year, today.month
    return year, month


def paginate(query, per_page=25):
    """ترقيم الصفحات لاستعلامات Query مع حماية من أرقام الصفحات غير الصالحة."""
    page = max(request.args.get("page", 1, type=int) or 1, 1)
    return query.paginate(page=page, per_page=per_page, error_out=False)
