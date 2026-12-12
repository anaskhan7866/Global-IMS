"""Daily core box dispatches: companies, entries, optional extras, image and Excel export."""

import datetime
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import func, select

from app.models import Company, DailyCoreBoxDispatch
from tests import factories as f

PNG_BYTES = b'\x89PNG\r\n\x1a\n' + b'\x00\x00\x00\rIHDR' + b'\x00' * 32


def png(name='gatepass.png', data=PNG_BYTES):
    return {'attachment': (name, data, 'image/png')}


@pytest.fixture
def company(db):
    f.item(db, 'GI Core Box Std', stock='50')
    return f.company(db, 'Precision Auto Ltd')


def dispatches(db, **filters):
    db.rollback()
    stmt = select(DailyCoreBoxDispatch)
    for key, value in filters.items():
        stmt = stmt.where(getattr(DailyCoreBoxDispatch, key) == value)
    return list(db.scalars(stmt.order_by(DailyCoreBoxDispatch.id)))


def test_list_page(web, company):
    page = web.get('/daily-core-box/').text
    for text in ('Daily Core Box Dispatches', 'Add Company', 'Record Daily Core Box Taken', 'Precision Auto Ltd'):
        assert text in page


def test_add_company_and_duplicate(web, db, company):
    page = web.post('/daily-core-box/', {'action': 'add_company', 'company_name': 'Apex Foundry Corp'}, follow=True)
    assert page.status_code == 200
    assert 'Apex Foundry Corp' in page.text and 'added successfully' in page.text
    assert db.scalars(select(Company).where(Company.name == 'Apex Foundry Corp')).first()
    dup = web.post('/daily-core-box/', {'action': 'add_company', 'company_name': 'apex foundry corp'}, follow=True)
    assert 'already exists' in dup.text


def test_add_entry_existing_and_new_company(web, db, company):
    res = web.post('/daily-core-box/', {'action': 'add_entry', 'company_name': 'Precision Auto Ltd',
                                        'box_type': 'GI Core Box Std', 'quantity': '25', 'dispatch_date': '2026-10-28'},
                   follow=True)
    assert 'Successfully recorded 25 boxes for Precision Auto Ltd' in res.text
    entry = dispatches(db, company_id=company.id)[0]
    assert entry.quantity == 25 and entry.item is not None  # linked to the catalog item

    web.post('/daily-core-box/', {'action': 'add_entry', 'company_name': 'Brand New Castings',
                                  'box_type': 'Heavy Core Box 10kg', 'quantity': '40', 'dispatch_date': '2026-10-28'})
    new_company = db.scalars(select(Company).where(Company.name == 'Brand New Castings')).one()
    assert dispatches(db, company_id=new_company.id, quantity=40)


def test_add_entry_invalid_quantity(web, company):
    res = web.post('/daily-core-box/', {'action': 'add_entry', 'company_name': 'Precision Auto Ltd',
                                        'box_type': 'GI Core Box Std', 'quantity': '-5'}, follow=True)
    assert 'Quantity must be a positive number greater than 0' in res.text


def test_company_detail_top_card(web, db, company):
    f.dispatch(db, company, 'GI Core Box Std', 30, day=datetime.date(2026, 10, 27))
    f.dispatch(db, company, 'Heavy Core Box', 45, day=datetime.date(2026, 10, 28))
    page = web.get(f'/daily-core-box/company/{company.id}/').text
    for text in ('75', 'Total Core Box Taken', 'GI Core Box Std', 'Heavy Core Box', '30 Boxes', '45 Boxes',
                 '27 Oct 2026', '28 Oct 2026'):
        assert text in page


def test_company_detail_add_edit_delete_entry(web, db, company):
    url = f'/daily-core-box/company/{company.id}/'
    assert web.post(url, {'action': 'add_entry', 'box_type': 'Pattern Core Box', 'quantity': '60',
                          'dispatch_date': '2026-10-28'}, follow=True).status_code == 200
    entry = dispatches(db, box_type='Pattern Core Box')[0]
    assert entry.quantity == 60
    entry_id = entry.id

    web.post(url, {'action': 'edit_entry', 'entry_id': str(entry_id), 'box_type': 'Pattern Core Box Updated',
                   'quantity': '85', 'dispatch_date': '2026-10-28'})
    edited = dispatches(db, id=entry_id)[0]
    assert (edited.quantity, edited.box_type) == (85, 'Pattern Core Box Updated')

    web.post(url, {'action': 'delete_entry', 'entry_id': str(entry_id)})
    assert dispatches(db, id=entry_id) == []


def test_entries_of_another_company_cannot_be_touched(web, db, company):
    other = f.company(db, 'Other Co')
    theirs = f.dispatch(db, other, 'X', 3).id
    url = f'/daily-core-box/company/{company.id}/'
    assert web.post(url, {'action': 'delete_entry', 'entry_id': theirs}).status_code == 404
    assert web.post(url, {'action': 'edit_entry', 'entry_id': theirs, 'box_type': 'Y', 'quantity': '1'}).status_code == 404
    assert dispatches(db, id=theirs)


def test_core_box_type_dropdown(web, db, company):
    for url in ('/daily-core-box/', f'/daily-core-box/company/{company.id}/'):
        page = web.get(url).text
        for text in ('Type of Core Box', 'BQ without Lid', 'NQ with Lid', 'HQ with Lid', 'Trunk (Peti)'):
            assert text in page
    web.post(f'/daily-core-box/company/{company.id}/', {'action': 'add_entry', 'box_type': 'HQ with Lid',
                                                        'quantity': '35', 'dispatch_date': '2026-10-28'})
    assert dispatches(db, company_id=company.id, box_type='HQ with Lid', quantity=35)


def test_edit_and_delete_company(web, db, company):
    url = f'/daily-core-box/company/{company.id}/'
    f.company(db, 'Taken Name')
    assert 'already exists' in web.post(url, {'action': 'edit_company', 'company_name': 'taken name'}, follow=True).text
    web.post(url, {'action': 'edit_company', 'company_name': 'Renamed Ltd'})
    db.rollback()
    assert db.get(Company, company.id).name == 'Renamed Ltd'

    f.dispatch(db, company, 'X', 2)
    company_id = company.id
    web.post('/daily-core-box/', {'action': 'delete_company', 'company_id': company_id})
    db.rollback()
    assert db.get(Company, company_id) is None
    assert dispatches(db, company_id=company_id) == []  # dispatches go with the company


# ---------------------------------------------------------------------------
# Optional extras, image and export
# ---------------------------------------------------------------------------
@pytest.fixture
def khetan(db):
    return f.company(db, 'Khetan Drilling')


def test_entry_with_all_optional_fields(web, anon, db, khetan):
    res = web.post('/daily-core-box/', {'action': 'add_entry', 'company_name': 'Khetan Drilling', 'box_type': 'NQ with Lid',
                                        'quantity': '12', 'dispatch_date': '2026-11-01', 'gate_pass_number': ' GP-77 ',
                                        'vehicle_number': 'mh40 ab 1234', 'location_to': 'Chandrapur Site 2'}, files=png())
    assert res.status_code == 303
    d = dispatches(db, company_id=khetan.id)[0]
    assert (d.gate_pass_number, d.vehicle_number, d.location_to) == ('GP-77', 'MH40 AB 1234', 'Chandrapur Site 2')
    assert d.has_attachment and d.attachment_content_type == 'image/png'
    assert bytes(d.attachment_data) == PNG_BYTES

    img = web.get(f'/daily-core-box/entry/{d.id}/image/')
    assert img.status_code == 200
    assert img.headers['content-type'] == 'image/png'
    assert img.content == PNG_BYTES

    anon_res = anon.get(f'/daily-core-box/entry/{d.id}/image/', follow_redirects=False)
    assert anon_res.status_code == 303 and anon_res.headers['location'].startswith('/login/')


def test_optional_fields_can_be_omitted(web, db, khetan):
    web.post(f'/daily-core-box/company/{khetan.id}/', {'action': 'add_entry', 'box_type': 'BQ without Lid', 'quantity': '5'})
    d = dispatches(db, company_id=khetan.id)[0]
    assert (d.gate_pass_number, d.vehicle_number, d.location_to) == ('', '', '')
    assert not d.has_attachment
    assert web.get(f'/daily-core-box/entry/{d.id}/image/').status_code == 404


def test_non_image_upload_is_rejected(web, db, khetan):
    res = web.post(f'/daily-core-box/company/{khetan.id}/', {'action': 'add_entry', 'box_type': 'BQ without Lid', 'quantity': '5'},
                   files=png('evil.png', b'<svg onload=alert(1)></svg>'), follow=True)
    assert 'Attachment must be an image' in res.text
    assert dispatches(db) == []


def test_oversized_image_is_rejected(web, db, khetan):
    big = PNG_BYTES + b'\x00' * (5 * 1024 * 1024)
    res = web.post('/daily-core-box/', {'action': 'add_entry', 'company_name': 'Khetan Drilling', 'box_type': 'BQ without Lid',
                                        'quantity': '5'}, files=png('big.png', big), follow=True)
    assert 'smaller than 5 MB' in res.text
    assert dispatches(db) == []


def test_edit_keeps_then_removes_image(web, db, khetan):
    url = f'/daily-core-box/company/{khetan.id}/'
    web.post(url, {'action': 'add_entry', 'box_type': 'HQ with Lid', 'quantity': '3', 'gate_pass_number': 'GP-1'}, files=png())
    entry_id = dispatches(db, company_id=khetan.id)[0].id
    base = {'action': 'edit_entry', 'entry_id': entry_id, 'box_type': 'HQ with Lid', 'quantity': '4', 'dispatch_date': '2026-11-02'}

    web.post(url, {**base, 'gate_pass_number': 'GP-2', 'vehicle_number': 'cg04 x 9', 'location_to': 'Raipur'})
    d = dispatches(db, id=entry_id)[0]
    assert (d.gate_pass_number, d.vehicle_number, d.location_to) == ('GP-2', 'CG04 X 9', 'Raipur')
    assert d.has_attachment

    web.post(url, {**base, 'gate_pass_number': '', 'vehicle_number': '', 'location_to': '', 'remove_attachment': '1'})
    d = dispatches(db, id=entry_id)[0]
    assert (d.gate_pass_number, d.vehicle_number, d.location_to) == ('', '', '')
    assert not d.has_attachment and d.attachment_data is None


def test_pages_show_extra_fields(web, db, khetan):
    d = f.dispatch(db, khetan, 'NQ with Lid', 9, gate_pass_number='GP-555', vehicle_number='MH31 Z 1',
                   location_to='Nagpur Yard', attachment_data=PNG_BYTES, attachment_content_type='image/png',
                   attachment_name='x.png')
    page = web.get(f'/daily-core-box/company/{khetan.id}/').text
    for text in ('GP-555', 'MH31 Z 1', 'Nagpur Yard', f'/daily-core-box/entry/{d.id}/image/',
                 'enctype="multipart/form-data"', f'/daily-core-box/company/{khetan.id}/export/', 'Export Excel'):
        assert text in page
    listing = web.get('/daily-core-box/').text
    for text in ('name="gate_pass_number"', 'name="vehicle_number"', 'name="location_to"', 'name="attachment"'):
        assert text in listing
    assert 'Export Excel' not in listing


def test_excel_export_per_company(web, anon, db, khetan):
    other = f.company(db, 'Apex Mining')
    mine = f.dispatch(db, khetan, 'NQ with Lid', 10, day=datetime.date(2026, 11, 1), gate_pass_number='GP-9',
                      vehicle_number='MH40 A 1', location_to='Site 1', attachment_data=PNG_BYTES,
                      attachment_content_type='image/png', attachment_name='a.png')
    f.dispatch(db, khetan, 'HQ with Lid', 4, day=datetime.date(2026, 11, 3))
    f.dispatch(db, other, 'HQ with Lid', 7, day=datetime.date(2026, 11, 2))
    url = f'/daily-core-box/company/{khetan.id}/export/'

    res = web.get(url)
    assert res.status_code == 200
    assert res.headers['content-type'] == 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    assert 'attachment; filename="daily_core_box_Khetan_Drilling_' in res.headers['content-disposition']
    wb = load_workbook(io.BytesIO(res.content))
    assert wb.sheetnames == ['Dispatches', 'Summary']
    ws = wb['Dispatches']
    assert [c.value for c in ws[1]][:9] == ['S.No', 'Date', 'Company', 'Core Box Type', 'Quantity',
                                            'Gate Pass No.', 'Vehicle No.', 'Location To', 'Image']
    rows = [r for r in ws.iter_rows(min_row=2, values_only=True) if r and isinstance(r[0], int)]
    assert len(rows) == 2 and {r[2] for r in rows} == {'Khetan Drilling'}
    nq = next(r for r in rows if r[3] == 'NQ with Lid')
    assert nq[4:9] == (10, 'GP-9', 'MH40 A 1', 'Site 1', 'View Image')
    link = next(c for c in ws['I'] if c.value == 'View Image')
    assert link.hyperlink.target.endswith(f'/daily-core-box/entry/{mine.id}/image/')
    total = next(r for r in ws.iter_rows(min_row=2, values_only=True) if r and r[3] == 'TOTAL')
    assert total[4] == 14
    summary = list(wb['Summary'].iter_rows(min_row=2, values_only=True))
    assert {(r[1], r[2], r[3]) for r in summary} == {('NQ with Lid', 10, 1), ('HQ with Lid', 4, 1)}

    assert web.get('/daily-core-box/company/99999/export/').status_code == 404
    assert anon.get(url, follow_redirects=False).status_code == 303


def test_excel_export_neutralises_formulas(web, db):
    evil = f.company(db, '=HYPERLINK("http://evil.example","x")')
    f.dispatch(db, evil, '+SUM(1,1)', 1, gate_pass_number='@cmd', vehicle_number='-2+3', location_to='=1+1')
    wb = load_workbook(io.BytesIO(web.get(f'/daily-core-box/company/{evil.id}/export/').content))
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                assert cell.data_type != 'f', f'formula at {ws.title}!{cell.coordinate}'
                if isinstance(cell.value, str):
                    assert cell.value[:1] not in ('=', '+', '-', '@'), cell.coordinate


def test_attachment_response_is_locked_down(web, db, khetan):
    d = f.dispatch(db, khetan, 'NQ with Lid', 1, attachment_data=PNG_BYTES, attachment_content_type='image/png',
                   attachment_name='a.png')
    res = web.get(f'/daily-core-box/entry/{d.id}/image/')
    assert res.headers['x-content-type-options'] == 'nosniff'
    assert "default-src 'none'" in res.headers['content-security-policy']
    assert 'sandbox' in res.headers['content-security-policy']
    assert 'inline' in res.headers['content-disposition']
    assert 'attachment' in web.get(f'/daily-core-box/entry/{d.id}/image/?download=1').headers['content-disposition']


def test_detail_paginates_over_50_entries(web, db):
    busy = f.company(db, 'Busy Client')
    db.add_all([DailyCoreBoxDispatch(company_id=busy.id, box_type='NQ with Lid', quantity=2) for _ in range(55)])
    db.commit()
    url = f'/daily-core-box/company/{busy.id}/'
    p1 = web.get(url).context
    assert len(p1['dispatches']) == 50 and p1['total_core_boxes'] == 110 and p1['has_next']
    p2 = web.get(url, params={'page': 2}).context
    assert len(p2['dispatches']) == 5 and not p2['has_next']


def test_companies_seeded_from_client_contacts(web, db):
    f.contact(db, 'Client One', type='Client')
    f.contact(db, '  Client Two ', type='Client')
    f.contact(db, 'A Vendor')
    web.get('/daily-core-box/')
    db.rollback()
    assert set(db.scalars(select(Company.name))) == {'Client One', 'Client Two'}
    assert db.scalar(select(func.count(Company.id))) == 2
