"""Source, publication and restore regressions using disposable PostgreSQL."""
from uuid import UUID

import pytest

from test_planning import anyio_backend, live_planning  # noqa: F401
from test_university_data import source_fixture


@pytest.mark.anyio
async def test_pdf_placement_ignores_live_catalog_edits(live_planning):
    d = live_planning
    await source_fixture(d)
    api = d['api']
    before = await api('/university/catalog')
    await api('/courses/' + d['courses'][0]['id'], 'PATCH', {'name': 'Renamed Course'})
    await api('/instructors/' + d['teachers'][0]['id'], 'PATCH', {'full_name': 'New Name'})
    await d['c'].execute("UPDATE time_slots SET start_time='07:45' WHERE id=$1", UUID(d['slots'][0]['id']))
    after = await api('/university/catalog')
    assert before['meetings'] == after['meetings']
    assert not after['snapshot_needs_verification']
    response = await d['client'].get('/api/v1/insights/export?source=university&format=xlsx')
    from test_sprint7 import parse_export
    exported = str(parse_export(response))
    assert 'Synthetic Teacher' in exported and 'Renamed Course' not in exported and '07:45' not in exported


@pytest.mark.anyio
async def test_physical_rooms_share_bookings_with_composite(live_planning):
    d = live_planning
    c, api = d['c'], d['api']
    composite = await c.fetchval("INSERT INTO rooms(name,building,capacity,room_type,is_imported) VALUES('D101, D102','D',25,'practical',true) RETURNING id")
    await c.execute("SELECT university_link_composite_rooms()")
    await c.execute("UPDATE rooms SET features=ARRAY['computer-lab'] WHERE id=$1", composite)
    data = dict(course_id=d['courses'][0]['id'], group_id=d['groups'][0]['id'],
                instructor_id=d['teachers'][0]['id'], time_slot_id=d['slots'][0]['id'])
    await api('/schedules', 'POST', {**data, 'room_id': str(composite)}, expected=201)
    physical = d['rooms'][0]['id']
    await api('/planning/course-rules/' + d['courses'][1]['id'], 'PUT', {'room_type': 'practical'})
    conflict = await api('/schedules', 'POST', {**data, 'room_id': physical, 'course_id': d['courses'][1]['id'],
                         'group_id': d['groups'][1]['id'], 'instructor_id': d['teachers'][1]['id']}, expected=409)
    assert 'room' in conflict['detail'].lower()
    result = await api('/insights/rooms/' + physical + '/availability')
    assert next(slot for slot in result['slots'] if slot['id'] == data['time_slot_id'])['status'] == 'occupied'
    combo = await api('/insights/rooms/' + str(composite) + '/availability')
    assert [room['name'] for room in combo['room']['components']] == ['D101', 'D102']
    await c.execute('UPDATE rooms SET is_active=false WHERE id=$1', UUID(physical))
    combo = await api('/insights/rooms/' + str(composite) + '/availability')
    assert not combo['room']['bookable'] and combo['totals']['unavailable_slots'] > 0
    assert combo['totals']['occupied_slots'] == 1


@pytest.mark.anyio
async def test_manual_move_delete_and_noop_rebuild_notifications(live_planning):
    d = live_planning
    api = d['api']
    await api('/planning/generate', 'POST', {'replace_existing': True}, expected=201)
    await api('/planning/publish', 'POST', {'confirm': True})
    await api('/planning/generate', 'POST', {'replace_existing': True}, expected=201)
    await api('/planning/publish', 'POST', {'confirm': True})
    assert await api('/planning/notifications', role='student') == []
    rows = await api('/planning/timetable')
    original = next(row for row in rows if row['group_id'] == d['groups'][0]['id'])
    peer = next(row for row in rows if row['group_id'] == original['group_id'] and row['id'] != original['id'])
    occupied = {row['time_slot_id'] for row in rows}
    target = next(slot for slot in d['slots'] if slot['id'] not in occupied)
    await api('/schedules/' + original['id'], 'PATCH', {'time_slot_id': target['id']})
    await api('/schedules/' + peer['id'], 'DELETE')
    assert await api('/planning/notifications', role='student') == []
    await api('/planning/publish', 'POST', {'confirm': True})
    for role in ('teacher', 'student'):
        notices = await api('/planning/notifications', role=role)
        assert {row['details']['kind'] for row in notices} == {'moved', 'removed'}
    assert await d['c'].fetchval('SELECT count(*) FROM timetable_notifications WHERE request_id IS NULL') == 4
    assert await api('/planning/notifications', role='unlinked') == []


@pytest.mark.anyio
async def test_restore_requires_fresh_preview_after_time_edit(live_planning):
    d = live_planning
    api = d['api']
    await api('/planning/generate', 'POST', {'replace_existing': True}, expected=201)
    version = await api('/planning/versions', 'POST', {}, expected=201)
    path = f"/planning/versions/{version['id']}"
    saved = await api(path)
    slot = UUID(saved[0]['time_slot_id'])
    await d['c'].execute("UPDATE time_slots SET start_time=start_time-interval '5 minutes' WHERE id=$1", slot)
    preview = await api(path + '/restore-preview')
    assert not preview['errors'] and preview['warnings']
    assert preview['warnings'][0]['before']['start_time'] != preview['warnings'][0]['after']['start_time']
    await api(path + '/restore', 'POST', {'confirm': True}, expected=409)
    await d['c'].execute("UPDATE time_slots SET start_time=start_time-interval '1 minute' WHERE id=$1", slot)
    payload = {'confirm': True, 'preview_token': preview['preview_token']}
    await api(path + '/restore', 'POST', payload, expected=409)
    fresh = await api(path + '/restore-preview')
    assert (await api(path + '/restore', 'POST', {**payload, 'preview_token': fresh['preview_token']}))['restored_count'] == len(saved)
    assert await api(path) == saved
