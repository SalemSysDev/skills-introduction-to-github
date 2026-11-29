"""تصدير التقارير والفواتير وكشوف الرواتب إلى PDF وExcel مع دعم العربية."""
import io
import os
from datetime import date, datetime
from decimal import Decimal

import arabic_reshaper
from bidi.algorithm import get_display
from flask import current_app
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..utils.money import q2
from . import settings_service as settings

_FONTS_READY = False
FONT, FONT_BOLD = "ArabicFont", "ArabicFont-Bold"
PRIMARY = colors.HexColor("#1f4e79")
LIGHT = colors.HexColor("#eef3f8")


def _register_fonts():
    global _FONTS_READY
    if _FONTS_READY:
        return
    font_dir = current_app.config["FONT_DIR"]
    candidates = [(os.path.join(font_dir, "DejaVuSans.ttf"), os.path.join(font_dir, "DejaVuSans-Bold.ttf")),
                  ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                   "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")]
    for regular, bold in candidates:
        if os.path.exists(regular):
            pdfmetrics.registerFont(TTFont(FONT, regular))
            pdfmetrics.registerFont(TTFont(FONT_BOLD, bold if os.path.exists(bold) else regular))
            _FONTS_READY = True
            return
    raise RuntimeError("لم يتم العثور على خط يدعم العربية لتوليد PDF")


def ar(text):
    """تشكيل النص العربي وترتيبه للعرض الصحيح في PDF."""
    if text is None:
        return ""
    text = str(text)
    return get_display(arabic_reshaper.reshape(text))


def fmt_value(value, kind="text"):
    if value is None or value == "":
        return ""
    if kind == "money":
        return f"{q2(value):,.2f}"
    if kind == "percent":
        return f"{q2(value)}%"
    if kind == "int":
        return f"{int(value):,}"
    if kind == "datetime" and isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, Decimal):
        return f"{q2(value):,.2f}"
    return str(value)


def _styles():
    _register_fonts()
    return {
        "title": ParagraphStyle("t", fontName=FONT_BOLD, fontSize=15, alignment=TA_CENTER, textColor=PRIMARY, leading=22),
        "sub": ParagraphStyle("s", fontName=FONT, fontSize=9.5, alignment=TA_CENTER, textColor=colors.grey, leading=14),
        "right": ParagraphStyle("r", fontName=FONT, fontSize=9.5, alignment=TA_RIGHT, leading=14),
        "bold_right": ParagraphStyle("br", fontName=FONT_BOLD, fontSize=10.5, alignment=TA_RIGHT, leading=15),
        "cell": ParagraphStyle("c", fontName=FONT, fontSize=8, alignment=TA_CENTER, leading=10),
        "cell_bold": ParagraphStyle("cb", fontName=FONT_BOLD, fontSize=8, alignment=TA_CENTER, leading=10,
                                    textColor=colors.white),
    }


def _header(st, title, subtitle=None):
    company = settings.get("company_name")
    parts = [Paragraph(ar(company), st["title"])]
    info = " | ".join(x for x in [settings.get("company_address"), settings.get("company_phone")] if x)
    if info:
        parts.append(Paragraph(ar(info), st["sub"]))
    parts += [Spacer(1, 4 * mm), Paragraph(ar(title), st["title"])]
    if subtitle:
        parts.append(Paragraph(ar(subtitle), st["sub"]))
    parts.append(Spacer(1, 5 * mm))
    return parts


def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont(FONT, 7.5)
    canvas.setFillColor(colors.grey)
    canvas.drawString(15 * mm, 8 * mm, f"{datetime.now():%Y-%m-%d %H:%M}")
    canvas.drawRightString(doc.pagesize[0] - 15 * mm, 8 * mm, ar(f"صفحة {doc.page}"))
    canvas.restoreState()


def _fit_columns(data, total_width, base_size=8, min_size=5.5):
    """توزيع عرض الأعمدة حسب طول المحتوى، وتصغير الخط عند الحاجة لمنع التداخل."""
    ncols = len(data[0])
    pad = 6
    need = []
    for i in range(ncols):
        widest = max((pdfmetrics.stringWidth(str(row[i]), FONT_BOLD if r == 0 else FONT, base_size)
                      for r, row in enumerate(data)), default=10)
        need.append(widest + pad)
    total_need = sum(need)
    if total_need <= total_width:
        extra = (total_width - total_need) / ncols
        return [n + extra for n in need], [base_size] * ncols
    # توزيع نسبي مع حد أدنى، ثم تصغير خط الأعمدة التي لا تزال أضيق من محتواها
    widths = [max(total_width * n / total_need, 28) for n in need]
    scale = total_width / sum(widths)
    widths = [w * scale for w in widths]
    sizes = [max(min_size, min(base_size, base_size * (w - pad) / (n - pad))) if n > w else base_size
             for w, n in zip(widths, need)]
    return widths, sizes


def _grid(data, col_widths=None, header=True, total_row=False, font_sizes=None):
    t = Table(data, colWidths=col_widths, repeatRows=1 if header else 0)
    style = [
        ("FONTNAME", (0, 0), (-1, -1), FONT),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#b8c4d0")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]),
    ]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), PRIMARY), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                  ("FONTNAME", (0, 0), (-1, 0), FONT_BOLD)]
    if total_row:
        style += [("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#d6e4f0")),
                  ("FONTNAME", (0, -1), (-1, -1), FONT_BOLD)]
    for i, size in enumerate(font_sizes or []):
        if size != 8:
            style.append(("FONTSIZE", (i, 0), (i, -1), size))
    t.setStyle(TableStyle(style))
    return t


def _kv_table(pairs, width):
    """جدول (بيان: قيمة) من اليمين لليسار."""
    data = [[ar(fmt_value(v, k)), ar(label)] for label, v, k in pairs]
    t = Table(data, colWidths=[width * 0.4, width * 0.6])
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), FONT), ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#b8c4d0")),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"), ("ALIGN", (0, 0), (0, -1), "CENTER"),
        ("BACKGROUND", (1, 0), (1, -1), LIGHT),
    ]))
    return t


def report_pdf(report):
    st = _styles()
    buf = io.BytesIO()
    wide = len(report.columns) > 6
    pagesize = landscape(A4) if wide else A4
    doc = SimpleDocTemplate(buf, pagesize=pagesize, rightMargin=12 * mm, leftMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=14 * mm, title=report.title)
    story = _header(st, report.title, report.period_label)
    cols = list(reversed(report.columns))  # الأعمدة من اليمين لليسار
    data = [[ar(c.label) for c in cols]]
    for row in report.rows:
        data.append([ar(fmt_value(row.get(c.key), c.kind)) for c in cols])
    if report.totals:
        tot = []
        for c in cols:
            if c.key in report.totals:
                tot.append(ar(fmt_value(report.totals[c.key], c.kind)))
            else:
                tot.append("")
        tot[-1] = ar("الإجمالي") if cols[-1].key not in report.totals else tot[-1]
        data.append(tot)
    if len(data) == 1:
        data.append([""] * (len(cols) - 1) + [ar("لا توجد بيانات للفترة المحددة")])
    width = pagesize[0] - 24 * mm
    widths, sizes = _fit_columns(data, width)
    story.append(_grid(data, widths, total_row=bool(report.totals), font_sizes=sizes))
    if report.summary:
        story += [Spacer(1, 6 * mm), Paragraph(ar("ملخص"), st["bold_right"]), Spacer(1, 2 * mm),
                  _kv_table(report.summary, min(width, 120 * mm))]
    if report.notes:
        story += [Spacer(1, 4 * mm), Paragraph(ar(report.notes), st["right"])]
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()


def report_excel(report):
    wb = Workbook()
    ws = wb.active
    ws.title = report.key[:30]
    ws.sheet_view.rightToLeft = True
    head_fill = PatternFill("solid", fgColor="1F4E79")
    total_fill = PatternFill("solid", fgColor="D6E4F0")
    thin = Side(style="thin", color="B8C4D0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    ncols = len(report.columns)

    ws.cell(row=1, column=1, value=settings.get("company_name")).font = Font(bold=True, size=14, color="1F4E79")
    ws.cell(row=2, column=1, value=report.title).font = Font(bold=True, size=13)
    ws.cell(row=3, column=1, value=report.period_label).font = Font(italic=True, color="666666")
    for r in (1, 2, 3):
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=max(ncols, 1))
        ws.cell(row=r, column=1).alignment = Alignment(horizontal="center")

    hr = 5
    for i, c in enumerate(report.columns, 1):
        cell = ws.cell(row=hr, column=i, value=c.label)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
        ws.column_dimensions[get_column_letter(i)].width = max(12, min(40, len(c.label) + 6))

    def put(row_idx, col_idx, col, value):
        if isinstance(value, Decimal):
            value = float(q2(value)) if col.kind != "text" else str(value)
        cell = ws.cell(row=row_idx, column=col_idx, value=value)
        if col.kind == "money":
            cell.number_format = "#,##0.00"
        elif col.kind == "date":
            cell.number_format = "yyyy-mm-dd"
        elif col.kind == "datetime":
            cell.number_format = "yyyy-mm-dd hh:mm"
        elif col.kind == "percent" and value is not None:
            cell.number_format = '0.00"%"'
        cell.border = border
        return cell

    r = hr + 1
    for row in report.rows:
        for i, c in enumerate(report.columns, 1):
            put(r, i, c, row.get(c.key))
        r += 1
    if report.totals:
        for i, c in enumerate(report.columns, 1):
            cell = put(r, i, c, report.totals.get(c.key, "الإجمالي" if i == 1 else None))
            cell.font = Font(bold=True)
            cell.fill = total_fill
        r += 1
    if report.summary:
        r += 1
        ws.cell(row=r, column=1, value="ملخص").font = Font(bold=True)
        for label, value, kind in report.summary:
            r += 1
            ws.cell(row=r, column=1, value=label)
            v = float(q2(value)) if isinstance(value, Decimal) else value
            cell = ws.cell(row=r, column=2, value=v)
            if kind == "money":
                cell.number_format = "#,##0.00"
    ws.freeze_panes = ws.cell(row=hr + 1, column=1)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def invoice_pdf(sale):
    st = _styles()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, rightMargin=15 * mm, leftMargin=15 * mm,
                            topMargin=12 * mm, bottomMargin=14 * mm, title=sale.invoice_no)
    currency = settings.get("currency")
    title = "فاتورة ضريبية مبسطة" if sale.tax_amount > 0 else "فاتورة مبيعات"
    if sale.status == "cancelled":
        title += " (ملغاة)"
    story = _header(st, title)
    if settings.get("company_tax_no"):
        story.insert(2, Paragraph(ar(f"الرقم الضريبي: {settings.get('company_tax_no')}"), st["sub"]))
    width = A4[0] - 30 * mm
    info = [
        ("رقم الفاتورة", sale.invoice_no, "text"),
        ("التاريخ", sale.sale_date.strftime("%Y-%m-%d %H:%M"), "text"),
        ("البائع", sale.user.full_name, "text"),
        ("العميل", sale.customer.name if sale.customer else "عميل نقدي", "text"),
        ("طريقة الدفع", sale.payment_label, "text"),
    ]
    story += [_kv_table(info, width * 0.6), Spacer(1, 5 * mm)]
    data = [[ar(x) for x in ("الإجمالي", "سعر الوحدة", "الكمية", "المنتج", "#")]]
    for i, it in enumerate(sale.items, 1):
        data.append([fmt_value(it.line_total, "money"), fmt_value(it.unit_price, "money"), str(it.quantity),
                     ar(it.product_name), str(i)])
    story.append(_grid(data, [width * 0.18, width * 0.18, width * 0.12, width * 0.44, width * 0.08]))
    story.append(Spacer(1, 5 * mm))
    totals = [("المجموع", sale.subtotal, "money")]
    if sale.discount_amount:
        lbl = f"الخصم ({q2(sale.discount_value)}%)" if sale.discount_type == "percent" else "الخصم"
        totals.append((lbl, sale.discount_amount, "money"))
    if sale.tax_amount:
        totals.append((f"الضريبة ({q2(sale.tax_rate)}%)", sale.tax_amount, "money"))
    totals.append((f"الصافي ({currency})", sale.total, "money"))
    if sale.payment_method == "credit":
        totals += [("المدفوع", sale.paid_amount, "money"), ("المتبقي", sale.due_amount, "money")]
    story.append(_kv_table(totals, width * 0.5))
    if sale.status == "cancelled":
        story += [Spacer(1, 4 * mm), Paragraph(ar(f"سبب الإلغاء: {sale.cancel_reason}"), st["bold_right"])]
    story += [Spacer(1, 8 * mm), Paragraph(ar(settings.get("invoice_footer")), st["sub"])]
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()


def payslip_pdf(salary):
    st = _styles()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, rightMargin=15 * mm, leftMargin=15 * mm,
                            topMargin=12 * mm, bottomMargin=14 * mm, title=f"payslip-{salary.id}")
    emp = salary.employee
    story = _header(st, "كشف راتب شهري", f"عن شهر {salary.period_label}")
    width = A4[0] - 30 * mm
    story += [_kv_table([("اسم الموظف", emp.full_name, "text"), ("الرقم الوظيفي", emp.emp_no, "text"),
                         ("الوظيفة", emp.job_title, "text"), ("حالة الكشف", salary.status_label, "text")], width * 0.7),
              Spacer(1, 5 * mm), Paragraph(ar("الاستحقاقات"), st["bold_right"]), Spacer(1, 2 * mm),
              _kv_table([("الراتب الأساسي", salary.basic_salary, "money"), ("البدلات", salary.allowances, "money"),
                         ("المكافآت", salary.bonuses, "money"), ("إجمالي الاستحقاقات", salary.gross, "money")], width * 0.7),
              Spacer(1, 4 * mm), Paragraph(ar("الاستقطاعات"), st["bold_right"]), Spacer(1, 2 * mm),
              _kv_table([(f"خصم الغياب ({salary.absent_unexcused_days} يوم)", salary.absence_deduction, "money"),
                         (f"خصم التأخير ({salary.late_minutes} دقيقة)", salary.late_deduction, "money"),
                         ("خصومات إدارية", salary.other_deductions, "money"),
                         ("أقساط السلف", salary.advances_deduction, "money"),
                         ("إجمالي الاستقطاعات", salary.total_deductions, "money")], width * 0.7),
              Spacer(1, 4 * mm),
              _kv_table([("صافي الراتب المستحق", salary.net_salary, "money"),
                         ("المبلغ المدفوع", salary.paid_amount, "money"),
                         ("المبلغ المتبقي", salary.remaining, "money")], width * 0.7),
              Spacer(1, 4 * mm), Paragraph(ar("ملخص الحضور"), st["bold_right"]), Spacer(1, 2 * mm),
              _kv_table([("أيام العمل المجدولة", salary.working_days, "int"), ("أيام الحضور", salary.present_days, "int"),
                         ("غياب بدون عذر", salary.absent_unexcused_days, "int"),
                         ("غياب بعذر", salary.absent_excused_days, "int"), ("إجازات", salary.leave_days, "int"),
                         ("مرات التأخير", salary.late_count, "int")], width * 0.7)]
    if salary.notes:
        story += [Spacer(1, 3 * mm), Paragraph(ar(salary.notes), st["right"])]
    story += [Spacer(1, 15 * mm), Paragraph(ar("توقيع الموظف: ....................      توقيع المحاسب: ...................."), st["right"])]
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()


def shift_pdf(shift, totals, breakdown):
    st = _styles()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, rightMargin=15 * mm, leftMargin=15 * mm,
                            topMargin=12 * mm, bottomMargin=14 * mm, title=f"shift-{shift.id}")
    width = A4[0] - 30 * mm
    story = _header(st, f"تقرير وردية الصندوق رقم {shift.id}", shift.register.name)
    pairs = [("المسؤول", shift.user.full_name, "text"), ("وقت الفتح", shift.opened_at.strftime("%Y-%m-%d %H:%M"), "text"),
             ("وقت الإغلاق", shift.closed_at.strftime("%Y-%m-%d %H:%M") if shift.closed_at else "مفتوحة", "text"),
             ("الرصيد الافتتاحي", totals["opening"], "money"), ("إجمالي المقبوضات", totals["total_in"], "money"),
             ("إجمالي المدفوعات", totals["total_out"], "money"), ("الرصيد المتوقع", totals["expected"], "money")]
    if shift.status == "closed":
        pairs += [("الرصيد الفعلي عند الجرد", shift.actual_balance, "money"), ("العجز", shift.shortage, "money"),
                  ("الفائض", shift.surplus, "money"), ("حالة الصندوق", shift.balance_status_label, "text")]
    story.append(_kv_table(pairs, width * 0.7))
    if breakdown:
        story += [Spacer(1, 5 * mm), Paragraph(ar("تفصيل الحركات"), st["bold_right"]), Spacer(1, 2 * mm)]
        data = [[ar("المبلغ"), ar("العدد"), ar("الاتجاه"), ar("النوع")]]
        for b in breakdown:
            data.append([fmt_value(b["amount"], "money"), str(b["count"]),
                         ar("وارد" if b["direction"] == "in" else "منصرف"), ar(b["label"])])
        story.append(_grid(data, [width * 0.25] * 4))
    story += [Spacer(1, 15 * mm), Paragraph(ar("توقيع أمين الصندوق: ....................      توقيع المشرف: ...................."), st["right"])]
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()
