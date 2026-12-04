"""Sprint 7 reporting acceptance checks on isolated PostgreSQL schemas."""
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import pytest

from auth import create_access_token
from models import CurrentUser
from test_planning import live_planning, anyio_backend  # noqa: F401
from timetable_exports import export_pdf, export_xlsx


@pytest.mark.anyio
async def test_statistics_counts_filters_refresh_and_empty(live_planning):
    d = live_planning
    api = d['api']
    await api('/planning/generate', 'POST', {'replace_existing': True}, expected=201)
    initial = await api('/insights/statistics')
    assert initial['totals'] == {'sessions': 4, 'groups': 2, 'rooms': 2, 'instructors': 2, 'scheduled_minutes': 240}
    assert sum(day['sessions'] for day in initial['by_day']) == 4
    assert len(initial['by_room']) == 2
    assert len(initial['by_course']) == 2
    assert (await api('/insights/statistics?q=TEST0'))['totals']['sessions'] == 2
    await api('/insights/statistics', role='teacher', expected=403)
    await api('/insights/statistics', role='student', expected=403)
    await api('/planning/publish', 'POST', {'confirm': True})
    await d['c'].execute('DELETE FROM schedules')
    assert (await api('/insights/statistics'))['totals'] == {'sessions': 0, 'groups': 0, 'rooms': 0, 'instructors': 0, 'scheduled_minutes': 0}
    assert (await api('/insights/statistics?source=published'))['totals']['sessions'] == 4


@pytest.mark.anyio
async def test_workload_coordinator_and_update(live_planning):
    d = live_planning
    api = d['api']
    coordinator_id = uuid4()
    await d['c'].execute("INSERT INTO users(id,email,password_hash,role) VALUES($1,'coordinator@example.com','unused','coordinator')", coordinator_id)
    d['headers']['coordinator'] = {'Authorization': 'Bearer ' + create_access_token(CurrentUser(id=coordinator_id, email='coordinator@example.com', role='coordinator'))}
    empty = await api('/insights/workload', role='coordinator')
    assert len(empty['instructors']) == 2
    assert all(row['session_count'] == 0 and row['scheduled_minutes'] == 0 for row in empty['instructors'])
    await api('/planning/generate', 'POST', {'replace_existing': True}, expected=201)
    workload = await api('/insights/workload', role='coordinator')
    assert workload['source'] == 'draft'
    assert workload['totals']['sessions'] == 4
    assert all(row['session_count'] == 2 and row['scheduled_minutes'] == 120 for row in workload['instructors'])
    rows = await api('/planning/timetable')
    await api('/schedules/' + rows[0]['id'], 'DELETE')
    updated = await api('/insights/workload', role='coordinator')
    assert updated['totals']['sessions'] == 3
    assert sum(row['scheduled_minutes'] for row in updated['instructors']) == 180
    await api('/insights/workload', role='student', expected=403)
    await api('/insights/workload', role='teacher', expected=403)
    await api('/planning/timetable', role='coordinator', expected=403)
    await api('/insights/statistics', role='coordinator', expected=403)
    await api('/insights/export?format=xlsx', role='coordinator', expected=403)
    await api('/courses', 'POST', {'code': 'DENY', 'name': 'No permission'}, role='coordinator', expected=403)


@pytest.mark.anyio
async def test_room_occupied_free_empty_and_overlap(live_planning):
    d = live_planning
    api = d['api']
    await api('/planning/generate', 'POST', {'replace_existing': True}, expected=201)
    rows = await api('/planning/timetable')
    row = next(r for r in rows if r['room_id'] == d['rooms'][0]['id'])
    path = '/insights/rooms/' + row['room_id'] + '/availability'
    availability = await api(path)
    assert availability['totals']['sessions'] == 2
    assert availability['totals']['occupied_slots'] == 2
    assert availability['totals']['free_slots'] == len(d['slots']) - 2
    assert any(slot['sessions'] and slot['status'] == 'occupied' for slot in availability['slots'])
    empty = await api('/insights/rooms/' + d['rooms'][1]['id'] + '/availability')
    assert empty['totals']['occupied_slots'] == 0
    assert empty['totals']['free_slots'] == len(d['slots'])
    free = await api('/insights/rooms/availability?status=free')
    occupied = await api('/insights/rooms/availability?status=occupied')
    assert len(free['rooms'][d['rooms'][1]['id']]) == len(d['slots'])
    assert d['rooms'][1]['id'] not in occupied['rooms']
    assert len(occupied['rooms'][row['room_id']]) == 2
    await api('/insights/rooms/availability?status=free', role='student', expected=403)
    await api('/insights/rooms/' + str(uuid4()) + '/availability', expected=404)
    await api(path, role='teacher', expected=403)
    await api(path, role='student', expected=403)
    await api('/planning/publish', 'POST', {'confirm': True})
    # Saved publication time is immutable while the active time-slot definition moves.
    await d['c'].execute("UPDATE time_slots SET start_time=start_time+interval '15 minutes' WHERE id=$1", row['time_slot_id'])
    published = await api(path + '?source=published')
    shifted = next(slot for slot in published['slots'] if slot['id'] == row['time_slot_id'] and slot['configured'])
    assert shifted['status'] == 'occupied'
    assert any(session['id'] == row['id'] for session in shifted['sessions'])


def parse_export(response):
    assert response.status_code == 200, response.text
    assert response.headers['cache-control'] == 'no-store'
    with ZipFile(BytesIO(response.content)) as package:
        sheet = ET.fromstring(package.read('xl/worksheets/sheet1.xml'))
        ns = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        assert sheet.findall('.//s:f', ns) == []
        return [[cell.find('s:is/s:t', ns).text or '' for cell in row.findall('s:c', ns)] for row in sheet.findall('s:sheetData/s:row', ns)]


@pytest.mark.anyio
async def test_export_pdf_excel_ownership_current_view_and_empty(live_planning):
    d = live_planning
    api = d['api']
    await api('/planning/generate', 'POST', {'replace_existing': True}, expected=201)
    await api('/planning/publish', 'POST', {'confirm': True})
    client = d['client']
    response = await client.get('/api/v1/insights/export?format=xlsx', headers=d['headers']['student'])
    data = parse_export(response)
    assert len(data[3:]) == 2
    assert all(row[3] == 'TEST0' and row[5].startswith('GR-0') for row in data[3:])
    filtered = await client.get('/api/v1/insights/export?format=xlsx&q=TEST1', headers=d['headers']['student'])
    filtered_rows = parse_export(filtered)
    assert filtered_rows[-1] == ['No classes in this timetable view.']
    assert 'Published' in filtered_rows[1][0]
    own = await api('/planning/timetable', role='teacher')
    day = own[0]['day_of_week']
    day_response = await client.get(f'/api/v1/insights/export?format=xlsx&source=draft&day_of_week={day}', headers=d['headers']['teacher'])
    exported = parse_export(day_response)[3:]
    assert len(exported) == sum(row['day_of_week'] == day for row in own)
    assert all(row[6] == 'teacher@example.com' for row in exported)
    pdf = await client.get('/api/v1/insights/export?format=pdf', headers=d['headers']['student'])
    assert pdf.status_code == 200 and pdf.content.startswith(b'%PDF-')
    assert pdf.headers['content-type'] == 'application/pdf'
    assert 'attachment;' in pdf.headers['content-disposition']
    await client.get('/api/v1/insights/export?format=xlsx', headers={})
    await api('/insights/export?format=csv', expected=422)
    await api('/insights/export?visible_days=0,8', expected=422)


def test_export_text_safety_unicode_and_multipage():
    row = dict(day_of_week=1,start_time='08:30:00',end_time='09:20:00',course_code='=SUM(1,2)',
               course_name='Қазақ тілі и право <script>',group_name='@group',instructor_email='teacher@example.com',room_name='D101',is_locked=True)
    with ZipFile(BytesIO(export_xlsx([row], 'Timetable', 'Published'))) as package:
        xml = package.read('xl/worksheets/sheet1.xml').decode()
        assert '=SUM(1,2)' in xml and 't="inlineStr"' in xml and '<f>' not in xml
        assert '&lt;script&gt;' in xml
    pdf = export_pdf([row] * 100, 'University timetable', 'Published · 100 classes')
    assert pdf.startswith(b'%PDF-')
    assert len(pdf) > 10000
