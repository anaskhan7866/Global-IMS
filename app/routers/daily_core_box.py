"""
Daily core box: companies that take core boxes, date-wise dispatch entries with optional
gate pass / vehicle / destination / image, and a per-company Excel export.
"""

import io
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import case, distinct, func, select
from sqlalchemy.orm import Session, joinedload, undefer
from starlette.datastructures import FormData, UploadFile

from app import web
from app.core.database import get_db, localdate, localtime
from app.models import Company, Contact, ContactType, DailyCoreBoxDispatch, Item
from app.services.catalog import active_items, first, get_or_create_contact, iexact
from app.forms import clean_text, form_str, form_text, parse_iso_date, to_pk, to_quantity
from app.web import current_user, render

router = APIRouter(dependencies=[Depends(current_user)])

MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024  # 5 MB
PAGE_SIZE = 50


# ---------------------------------------------------------------------------
# Optional extras: gate pass / vehicle / location-to / image
# ---------------------------------------------------------------------------
def sniff_image_content_type(data: bytes):
    """Identify an image by its magic bytes (never trust the client-supplied type)."""
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return 'image/gif'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    if data[4:8] == b'ftyp' and data[8:12] in (b'heic', b'heix', b'hevc', b'heim', b'heis', b'mif1', b'msf1'):
        return 'image/heic'
    return None


def read_dispatch_extras(form: FormData):
    """Returns (fields, attachment_or_None, error_or_None); attachment is (bytes, content_type, filename)."""
    fields = {
        'gate_pass_number': (form_str(form, 'gate_pass_number') or '').strip()[:100],
        'vehicle_number': (form_str(form, 'vehicle_number') or '').strip().upper()[:50],
        'location_to': (form_str(form, 'location_to') or '').strip()[:255],
    }
    upload = form.get('attachment')
    if not isinstance(upload, UploadFile) or not upload.filename:
        return fields, None, None

    data = upload.file.read(MAX_ATTACHMENT_BYTES + 1)
    if len(data) > MAX_ATTACHMENT_BYTES:
        return fields, None, "Image is too large. Please attach an image smaller than 5 MB."
    if not data:
        return fields, None, None
    content_type = sniff_image_content_type(data)
    if not content_type:
        return fields, None, "Attachment must be an image (JPG, PNG, GIF, WEBP or HEIC)."
    filename = upload.filename.rsplit('/', 1)[-1].rsplit('\\', 1)[-1][:255]
    return fields, (data, content_type, filename), None


def apply_attachment(dispatch: DailyCoreBoxDispatch, attachment) -> None:
    dispatch.attachment_data, dispatch.attachment_content_type, dispatch.attachment_name = attachment


def clear_attachment(dispatch: DailyCoreBoxDispatch) -> None:
    dispatch.attachment_data = None
    dispatch.attachment_content_type = ''
    dispatch.attachment_name = ''


def save_dispatch(db: Session, company: Company, box_type: str, quantity: int, dispatch_date, extras, attachment):
    matched = first(db, select(Item).where(iexact(Item.name, box_type), Item.is_active.is_(True)).order_by(Item.name, Item.id))
    dispatch = DailyCoreBoxDispatch(company=company, box_type=box_type, item=matched, quantity=quantity,
                                    dispatch_date=dispatch_date, **extras)
    if attachment:
        apply_attachment(dispatch, attachment)
    db.add(dispatch)
    db.flush()
    return dispatch


def get_company_or_404(db: Session, pk: int) -> Company:
    pk = to_pk(pk)
    company = db.get(Company, pk) if pk else None
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found.")
    return company


# ---------------------------------------------------------------------------
# Company list
# ---------------------------------------------------------------------------
@router.get('/daily-core-box/', name='daily-core-box-list')
def company_list(request: Request, db: Session = Depends(get_db)):
    # First visit: seed companies from existing client contacts.
    if db.scalar(select(func.count(Company.id))) == 0:
        names = {c.strip() for c in db.scalars(select(Contact.company_name).where(Contact.type == ContactType.CLIENT)) if c and c.strip()}
        for name in sorted(names):
            if not first(db, select(Company).where(Company.name == name)):
                db.add(Company(name=name))
        db.commit()

    rows = db.execute(
        select(Company,
               func.coalesce(func.sum(DailyCoreBoxDispatch.quantity), 0),
               func.max(DailyCoreBoxDispatch.dispatch_date),
               func.count(DailyCoreBoxDispatch.id))
        .outerjoin(DailyCoreBoxDispatch, DailyCoreBoxDispatch.company_id == Company.id)
        .where(Company.is_active.is_(True))
        .group_by(Company.id)
        .order_by(Company.name)
    ).all()
    companies = []
    for company, total, last_date, count in rows:
        company.total_boxes = int(total or 0)
        company.last_dispatch_date = last_date
        company.dispatch_count = int(count or 0)
        companies.append(company)

    today = localdate()
    total, today_total = db.execute(select(
        func.sum(DailyCoreBoxDispatch.quantity),
        func.sum(case((DailyCoreBoxDispatch.dispatch_date == today, DailyCoreBoxDispatch.quantity), else_=0)),
    )).one()
    return render(request, 'daily_core_box/list.html', {
        'companies': companies,
        'total_all_core_boxes': int(total or 0),
        'today_core_boxes': int(today_total or 0),
        'total_companies_count': len(companies),
        'today': today,
        'box_items': active_items(db),
    })


@router.post('/daily-core-box/')
def company_list_action(request: Request, form: FormData = Depends(web.checked_form), db: Session = Depends(get_db)):
    action = form_str(form, 'action')
    back = web.redirect_to('daily-core-box-list')

    if action == 'add_company':
        name = clean_text(form.get('company_name'), 255)
        if not name:
            web.error(request, "Company name cannot be empty.")
            return back
        existing = first(db, select(Company).where(iexact(Company.name, name)))
        if existing:
            if not existing.is_active:
                existing.is_active = True
                db.commit()
                web.success(request, f"Re-activated company '{existing.name}'.")
            else:
                web.error(request, f"Company '{name}' already exists.")
            return back
        company = Company(name=name)
        db.add(company)
        get_or_create_contact(db, name, ContactType.CLIENT)
        db.commit()
        web.success(request, f"Company '{company.name}' added successfully!")
        return back

    if action == 'add_entry':
        company_id = to_pk(form.get('company_id'))
        company_name = clean_text(form.get('company_name'), 255)
        box_type = clean_text(form_text(form, 'box_type', 'core_box_type'), 255) or 'Core Box'

        extras, attachment, extras_error = read_dispatch_extras(form)
        if extras_error:
            web.error(request, extras_error)
            return back
        if not company_id and not company_name:
            web.error(request, "Please provide or select a Company name.")
            return back
        try:
            quantity = to_quantity(form.get('quantity'))
        except ValueError:
            web.error(request, "Quantity must be a positive number greater than 0.")
            return back
        dispatch_date = parse_iso_date(form_str(form, 'dispatch_date'), default=localdate())

        company = db.get(Company, company_id) if company_id else None
        if not company and company_name:
            company = first(db, select(Company).where(iexact(Company.name, company_name)))
            if not company:
                company = Company(name=company_name)
                db.add(company)
                get_or_create_contact(db, company_name, ContactType.CLIENT)
        if not company:
            web.error(request, "Please provide or select a Company name.")
            return back

        save_dispatch(db, company, box_type, quantity, dispatch_date, extras, attachment)
        db.commit()
        web.success(request, f"Successfully recorded {quantity} boxes for {company.name} on {dispatch_date.strftime('%d %b %Y')}!")
        return back

    if action == 'delete_company':
        company_id = to_pk(form.get('company_id'))
        company = db.get(Company, company_id) if company_id else None
        if company:
            name = company.name
            db.delete(company)
            db.commit()
            web.success(request, f"Company '{name}' and its dispatches were successfully removed.")
        return back

    web.warning(request, "Unknown action requested.")
    return back


# ---------------------------------------------------------------------------
# Company detail
# ---------------------------------------------------------------------------
@router.get('/daily-core-box/company/{pk:int}/', name='daily-core-box-detail')
def company_detail(request: Request, pk: int, db: Session = Depends(get_db)):
    company = get_company_or_404(db, pk)
    page = to_pk(request.query_params.get('page')) or 1
    offset = (page - 1) * PAGE_SIZE

    rows = list(db.scalars(
        select(DailyCoreBoxDispatch).where(DailyCoreBoxDispatch.company_id == company.id)
        .options(joinedload(DailyCoreBoxDispatch.item))
        .order_by(DailyCoreBoxDispatch.dispatch_date.desc(), DailyCoreBoxDispatch.id.desc())
        .offset(offset).limit(PAGE_SIZE + 1)
    ))
    has_next = len(rows) > PAGE_SIZE
    dispatches = rows[:PAGE_SIZE]

    if page == 1 and not has_next:
        total_boxes = sum(d.quantity for d in dispatches)
        total_days = len({d.dispatch_date for d in dispatches})
        total_records = len(dispatches)
    else:
        total_boxes, total_days, total_records = db.execute(
            select(func.sum(DailyCoreBoxDispatch.quantity), func.count(distinct(DailyCoreBoxDispatch.dispatch_date)),
                   func.count(DailyCoreBoxDispatch.id))
            .where(DailyCoreBoxDispatch.company_id == company.id)
        ).one()

    return render(request, 'daily_core_box/detail.html', {
        'company': company,
        'dispatches': dispatches,
        'total_core_boxes': int(total_boxes or 0),
        'total_days': int(total_days or 0),
        'total_records': int(total_records or 0),
        'page_number': page,
        'has_prev': page > 1,
        'has_next': has_next,
        'prev_page': page - 1,
        'next_page': page + 1,
        'box_items': active_items(db),
        'today': localdate(),
    })


@router.post('/daily-core-box/company/{pk:int}/')
def company_detail_action(request: Request, pk: int, form: FormData = Depends(web.checked_form),
                          db: Session = Depends(get_db)):
    company = get_company_or_404(db, pk)
    action = form_str(form, 'action')
    back = web.redirect_to('daily-core-box-detail', pk=company.id)

    def own_entry():
        entry_id = to_pk(form.get('entry_id'))
        dispatch = db.get(DailyCoreBoxDispatch, entry_id) if entry_id else None
        if dispatch is None or dispatch.company_id != company.id:
            raise HTTPException(status_code=404, detail="Dispatch entry not found.")
        return dispatch

    if action == 'add_entry':
        box_type = clean_text(form_text(form, 'box_type', 'core_box_type'), 255)
        if not box_type:
            web.error(request, "Please enter or select the Core Box Type.")
            return back
        extras, attachment, extras_error = read_dispatch_extras(form)
        if extras_error:
            web.error(request, extras_error)
            return back
        try:
            quantity = to_quantity(form.get('quantity'))
        except ValueError:
            web.error(request, "Quantity must be a positive number greater than 0.")
            return back
        dispatch_date = parse_iso_date(form_str(form, 'dispatch_date'), default=localdate())
        save_dispatch(db, company, box_type, quantity, dispatch_date, extras, attachment)
        db.commit()
        web.success(request, f"Recorded {quantity} boxes of '{box_type}' on {dispatch_date.strftime('%d %b %Y')}.")
        return back

    if action == 'edit_entry':
        dispatch = own_entry()
        box_type = clean_text(form.get('box_type'), 255)
        if not box_type:
            web.error(request, "Core box type cannot be empty.")
            return back
        extras, attachment, extras_error = read_dispatch_extras(form)
        if extras_error:
            web.error(request, extras_error)
            return back
        try:
            quantity = to_quantity(form.get('quantity'))
        except ValueError:
            web.error(request, "Quantity must be a positive number greater than 0.")
            return back
        dispatch_date = parse_iso_date(form_str(form, 'dispatch_date'), default=dispatch.dispatch_date)

        dispatch.box_type = box_type
        dispatch.quantity = quantity
        dispatch.dispatch_date = dispatch_date
        dispatch.item = first(db, select(Item).where(iexact(Item.name, box_type), Item.is_active.is_(True)).order_by(Item.name, Item.id))
        # Optional text fields: only touched when the form sends them (blank clears them).
        for field_name, value in extras.items():
            if field_name in form:
                setattr(dispatch, field_name, value)
        # Image: replace with a new upload, or remove when asked; otherwise keep it.
        if attachment:
            apply_attachment(dispatch, attachment)
        elif form_str(form, 'remove_attachment'):
            clear_attachment(dispatch)
        db.commit()
        web.success(request, f"Updated entry for {dispatch_date.strftime('%d %b %Y')}.")
        return back

    if action == 'delete_entry':
        db.delete(own_entry())
        db.commit()
        web.success(request, "Dispatch entry successfully removed.")
        return back

    if action == 'edit_company':
        new_name = clean_text(form.get('company_name'), 255)
        if not new_name:
            web.error(request, "Company name cannot be empty.")
            return back
        if first(db, select(Company.id).where(iexact(Company.name, new_name), Company.id != company.id)):
            web.error(request, f"Another company with name '{new_name}' already exists.")
            return back
        company.name = new_name
        db.commit()
        web.success(request, f"Company renamed to '{company.name}'.")
        return back

    web.warning(request, "Unknown action requested.")
    return back


# ---------------------------------------------------------------------------
# Attachment and Excel export
# ---------------------------------------------------------------------------
@router.get('/daily-core-box/entry/{pk:int}/image/', name='daily-core-box-attachment')
def dispatch_attachment(request: Request, pk: int, db: Session = Depends(get_db)):
    if to_pk(pk) is None:
        raise HTTPException(status_code=404)
    dispatch = db.scalars(
        select(DailyCoreBoxDispatch).where(DailyCoreBoxDispatch.id == pk).options(undefer(DailyCoreBoxDispatch.attachment_data))
    ).first()
    if dispatch is None or not dispatch.has_attachment or dispatch.attachment_data is None:
        raise HTTPException(status_code=404, detail="No image attached to this entry.")
    disposition = 'attachment' if request.query_params.get('download') else 'inline'
    safe_name = re.sub(r'[^A-Za-z0-9._-]+', '_', dispatch.attachment_name or f'dispatch_{dispatch.id}')
    return Response(bytes(dispatch.attachment_data), media_type=dispatch.attachment_content_type, headers={
        'Content-Disposition': f'{disposition}; filename="{safe_name}"',
        'X-Content-Type-Options': 'nosniff',
        'Content-Security-Policy': "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; sandbox",
        'Cache-Control': 'private, max-age=3600',
    })


def excel_safe(value):
    """
    Stop user-entered text from being run as a formula when the workbook is opened
    (spreadsheet formula injection): text starting with = + - @ tab or CR gets an apostrophe.
    """
    if isinstance(value, str) and value[:1] in ('=', '+', '-', '@', chr(9), chr(13)):
        return "'" + value
    return value


@router.get('/daily-core-box/company/{pk:int}/export/', name='daily-core-box-export')
def export_company(request: Request, pk: int, db: Session = Depends(get_db)):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    company = get_company_or_404(db, pk)
    dispatches = list(db.scalars(
        select(DailyCoreBoxDispatch).where(DailyCoreBoxDispatch.company_id == company.id)
        .order_by(DailyCoreBoxDispatch.dispatch_date.desc(), DailyCoreBoxDispatch.id.desc())
    ))

    wb = Workbook()
    header_font = Font(bold=True, color='FFFFFF')
    header_fill = PatternFill('solid', fgColor='0E7490')
    bold = Font(bold=True)

    def style_header(ws, headers):
        ws.append(headers)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(vertical='center')
        ws.freeze_panes = 'A2'

    def autosize(ws, widths):
        for idx, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(idx)].width = width

    ws = wb.active
    ws.title = 'Dispatches'
    style_header(ws, ['S.No', 'Date', 'Company', 'Core Box Type', 'Quantity',
                      'Gate Pass No.', 'Vehicle No.', 'Location To', 'Image', 'Recorded At'])
    total_qty = 0
    for idx, d in enumerate(dispatches, start=1):
        image_url = str(request.url_for('daily-core-box-attachment', pk=str(d.id))) if d.has_attachment else ''
        recorded = localtime(d.created_at)
        ws.append([
            idx, d.dispatch_date, excel_safe(company.name), excel_safe(d.box_type), d.quantity,
            excel_safe(d.gate_pass_number), excel_safe(d.vehicle_number), excel_safe(d.location_to),
            'View Image' if image_url else '', recorded.replace(tzinfo=None) if recorded else None,
        ])
        row = ws.max_row
        ws.cell(row=row, column=2).number_format = 'DD-MM-YYYY'
        ws.cell(row=row, column=10).number_format = 'DD-MM-YYYY HH:MM'
        if image_url:
            link = ws.cell(row=row, column=9)
            link.hyperlink = image_url
            link.font = Font(color='0563C1', underline='single')
        total_qty += d.quantity
    ws.append([])
    ws.append(['', '', '', 'TOTAL', total_qty])
    for cell in ws[ws.max_row]:
        cell.font = bold
    autosize(ws, [7, 12, 28, 22, 10, 16, 14, 26, 12, 17])

    summary = wb.create_sheet('Summary')
    style_header(summary, ['Company', 'Core Box Type', 'Total Quantity', 'Entries', 'First Date', 'Last Date'])
    grouped: dict[str, list] = {}
    for d in dispatches:
        g = grouped.setdefault(d.box_type, [0, 0, d.dispatch_date, d.dispatch_date])
        g[0] += d.quantity
        g[1] += 1
        g[2] = min(g[2], d.dispatch_date)
        g[3] = max(g[3], d.dispatch_date)
    for box_type in sorted(grouped):
        total, entries, first_date, last_date = grouped[box_type]
        summary.append([excel_safe(company.name), excel_safe(box_type), total, entries, first_date, last_date])
        summary.cell(row=summary.max_row, column=5).number_format = 'DD-MM-YYYY'
        summary.cell(row=summary.max_row, column=6).number_format = 'DD-MM-YYYY'
    autosize(summary, [28, 22, 15, 10, 12, 12])

    slug = re.sub(r'[^A-Za-z0-9]+', '_', company.name).strip('_') or f'company_{company.id}'
    filename = f"daily_core_box_{slug}_{localdate().strftime('%Y-%m-%d')}.xlsx"
    buffer = io.BytesIO()
    wb.save(buffer)
    return Response(buffer.getvalue(),
                    media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': f'attachment; filename="{filename}"'})

