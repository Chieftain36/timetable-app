"""Full-document integration using synthetic data in a disposable schema only."""
import json
from uuid import UUID, uuid4

import pytest

from test_planning import live_planning, anyio_backend  # noqa: F401
from test_sprint7 import parse_export


async def source_fixture(d):
    c = d['c']
    source, sections = uuid4(), [uuid4(), uuid4()]
    await c.execute("INSERT INTO university_imports(id,source_name,source_sha256,term,page_count,pages,summary) VALUES($1,'Synthetic.pdf','synthetic','Test term',2,'[\"Page one\",\"Page two\"]',$2::jsonb)", source, json.dumps({'pages': 2, 'sections': 2, 'meetings': 2}))
    await c.execute("UPDATE instructors SET full_name='Synthetic Teacher' WHERE id=$1", UUID(d['teachers'][0]['id']))
    for index, section in enumerate(sections):
        await c.execute("INSERT INTO university_sections(id,import_id,course_id,code) VALUES($1,$2,$3,$4)", section, source, UUID(d['courses'][0]['id']), f'{index+1:02}-N')
        await c.execute("INSERT INTO university_meetings(id,import_id,section_id,instructor_id,room_id,time_slot_id,source_page,source_block,source_text) VALUES($1,$2,$3,$4,$5,$6,1,0,'Synthetic shared class')", uuid4(), source, section, UUID(d['teachers'][0]['id']), UUID(d['rooms'][0]['id']), UUID(d['slots'][0]['id']))
    return sections


@pytest.mark.anyio
async def test_source_totals_names_links_and_shared_workload(live_planning):
    d = live_planning
    sections = await source_fixture(d)
    api = d['api']
    catalog = await api('/university/catalog')
    assert len(catalog['sections']) == len(catalog['meetings']) == 2
    assert len(catalog['rooms']) == 1
    assert catalog['meetings'][0]['instructor_name'] == 'Synthetic Teacher'
    stats = await api('/insights/statistics?source=university')
    assert stats['totals']['sessions'] == stats['totals']['sections'] == 2
    assert stats['totals']['groups'] is None  # Never invent student cohorts.
    assert stats['totals']['linked_sections'] == 0
    workload = await api('/insights/workload?source=university')
    assert workload['totals'] == {'instructors': 1, 'sessions': 1, 'scheduled_minutes': 60}
    assert workload['instructors'][0]['group_count'] == 2
    await api(f'/university/sections/{sections[0]}/group', 'PUT', {'group_id': d['groups'][0]['id']})
    linked = await api('/insights/statistics?source=university&group_id='+d['groups'][0]['id'])
    assert linked['totals']['sessions'] == linked['totals']['groups'] == 1
    assert linked['totals']['linked_sections'] == 1
    for role in ['teacher', 'student']:
        await api('/university/catalog', role=role, expected=403)
        await api(f'/university/sections/{sections[0]}/group', 'PUT', {'group_id': d['groups'][0]['id']}, role=role, expected=403)
    instructor = await api('/planning/timetable?source_term=Test%20term', role='teacher')
    assert len(instructor) == 2 and {row['section_code'] for row in instructor} == {'01-N', '02-N'}
    assert all(row['is_imported'] and row['instructor_id'] == d['teachers'][0]['id'] for row in instructor)
    assert await api('/planning/timetable?instructor_id='+d['teachers'][0]['id'], role='other') == []
    await api('/planning/timetable?source_term=Unknown', role='teacher', expected=422)
    # No source-data import modifies any working draft or personal publication.
    assert await api('/planning/timetable') == []


@pytest.mark.anyio
async def test_weekly_sections_use_verified_links_and_are_frozen_at_publication(live_planning):
    d = live_planning
    first, second = await source_fixture(d)
    api = d['api']
    group = d['groups'][0]['id']
    await api('/schedules', 'POST', {
        'course_id': d['courses'][0]['id'], 'group_id': group, 'instructor_id': d['teachers'][0]['id'],
        'room_id': d['rooms'][0]['id'], 'time_slot_id': d['slots'][0]['id'],
    }, expected=201)
    assert not (await api('/planning/timetable'))[0].get('section_code')
    await api(f'/university/sections/{first}/group', 'PUT', {'group_id': group})
    assert (await api('/planning/timetable?q=01-N'))[0]['section_code'] == '01-N'
    await api(f'/university/sections/{second}/group', 'PUT', {'group_id': group})
    assert not (await api('/planning/timetable'))[0].get('section_code')
    await api(f'/university/sections/{second}/group/{group}', 'DELETE', expected=204)
    await api('/planning/publish', 'POST', {'confirm': True})
    await api(f'/university/sections/{first}/group/{group}', 'DELETE', expected=204)
    assert (await api('/planning/timetable', role='student'))[0]['section_code'] == '01-N'
    assert await api('/planning/timetable', role='unlinked') == []
    response = await d['client'].get('/api/v1/insights/export?format=xlsx&q=01-N', headers=d['headers']['student'])
    rows = parse_export(response)
    assert rows[2][5] == 'Group / section' and rows[3][5] == '01-N'


@pytest.mark.anyio
async def test_source_selection_into_existing_generator_and_private_exports(live_planning):
    d = live_planning
    sections = await source_fixture(d)
    api = d['api']
    payload = {'group_id': d['groups'][1]['id'], 'instructor_id': d['teachers'][0]['id']}
    load = await api(f'/university/sections/{sections[0]}/teaching-load', 'POST', payload, expected=201)
    assert load['sessions_per_week'] == 1 and load['session_minutes'] == 60
    assert load['course_id'] == d['courses'][0]['id']
    assert any(row['id'] == load['id'] for row in await api('/teaching-loads'))
    await api(f'/university/sections/{sections[0]}/teaching-load', 'POST', payload, expected=409)
    payload['instructor_id'] = d['teachers'][1]['id']
    await api(f'/university/sections/{sections[1]}/teaching-load', 'POST', payload, expected=422)
    # An unrelated locked class in the working draft must not block the imported load.
    other = await api('/courses', 'POST', {'code': 'LOCKED', 'name': 'Existing class'}, expected=201)
    locked = await api('/schedules', 'POST', {
        'course_id': other['id'], 'group_id': d['groups'][0]['id'],
        'instructor_id': d['teachers'][0]['id'], 'room_id': d['rooms'][2]['id'],
        'time_slot_id': d['slots'][0]['id'],
    }, expected=201)
    await api('/planning/locks/'+locked['id'], 'PUT', {'locked': True})
    generated = await api('/planning/generate', 'POST', {'append_missing': True}, expected=201)
    assert generated['generated_count'] == 5
    draft = await api('/planning/timetable')
    assert any(row['id'] == locked['id'] and row['is_locked'] for row in draft)
    assert any(row['course_id'] == load['course_id'] and row['group_id'] == load['group_id'] and row['instructor_id'] == load['instructor_id'] for row in draft)
    assert (await api('/planning/generate', 'POST', {'append_missing': True}, expected=201))['generated_count'] == 0
    client = d['client']
    export = await client.get('/api/v1/insights/export?source=university&format=xlsx', headers=d['headers']['admin'])
    rows = parse_export(export)
    assert rows[2][5] == 'Section' and len(rows[3:]) == 2
    # A student cannot use the reporting source to download the university catalog.
    own = await client.get('/api/v1/insights/export?source=university&format=xlsx', headers=d['headers']['student'])
    assert parse_export(own)[-1] == ['No classes in this timetable view.']
    assert await api('/planning/timetable', role='student') == []
    await api('/planning/student-links/'+str(d['ids']['student']), 'PUT', {'group_id': load['group_id']})
    await api('/planning/publish', 'POST', {'confirm': True})
    student_rows = await api('/planning/timetable', role='student')
    instructor_rows = await api('/planning/timetable', role='teacher')
    assert all(row['group_id'] == load['group_id'] for row in student_rows)
    assert any(row['course_id'] == load['course_id'] for row in student_rows)
    assert {row['id'] for row in student_rows if row['course_id'] == load['course_id']} <= {row['id'] for row in instructor_rows}


@pytest.mark.anyio
async def test_unknown_capacity_remains_unknown_and_safe(live_planning):
    d = live_planning
    await source_fixture(d)
    await d['c'].execute('UPDATE rooms SET room_type=NULL,capacity=NULL WHERE id=$1', UUID(d['rooms'][0]['id']))
    rooms = await d['api']('/rooms')
    assert next(r for r in rooms if r['id'] == d['rooms'][0]['id'])['capacity'] is None
    # A source room cannot be used for a live class until capacity is configured.
    await d['api']('/schedules', 'POST', {k: d[v][0]['id'] for k, v in [('course_id','courses'),('group_id','groups'),('instructor_id','teachers'),('room_id','rooms'),('time_slot_id','slots')]}, expected=409)
    await d['api']('/planning/generate', 'POST', {'replace_existing': True}, expected=422)
    assert await d['api']('/planning/timetable') == []


@pytest.mark.anyio
async def test_imported_room_edit_and_catalog_title(live_planning):
    d = live_planning
    api = d['api']
    room_id = await d['c'].fetchval("INSERT INTO rooms(name,building,capacity,is_imported) VALUES('I 310, I 311','I',NULL,true) RETURNING id")
    updated = await api(f'/rooms/{room_id}', 'PATCH', {'name': 'I 310, I 311', 'room_type': 'lecture', 'capacity': 45})
    assert updated['name'] == 'I 310, I 311' and updated['capacity'] == 45 and updated['is_imported']
    await api(f'/rooms/{room_id}', 'PATCH', {'room_type': 'practical'}, expected=422)
    await api(f'/rooms/{room_id}', 'PATCH', {'name': 'A1'}, expected=422)
    await api('/rooms', 'POST', {'name': 'I 310, I 311', 'building': 'I', 'capacity': 20}, expected=422)
    title = "Design & Technology (Lab II)"
    result = await api('/courses/'+d['courses'][0]['id'], 'PATCH', {'name': title})
    assert result['name'] == title
    await api('/courses/'+d['courses'][0]['id'], 'PATCH', {'name': '<invalid>'}, expected=422)


@pytest.mark.anyio
async def test_incomplete_schemas_are_reported(live_planning):
    d = live_planning
    await d['c'].execute('DELETE FROM planning_settings WHERE id=1')
    assert 'settings are missing' in (await d['api']('/planning/settings', expected=503))['detail']
    await d['c'].execute('ALTER TABLE university_meetings DROP COLUMN source_page')
    assert 'university_meetings.source_page' in (await d['api']('/university/catalog', expected=503))['detail']


@pytest.mark.anyio
async def test_imported_semester_scopes_reports_and_export(live_planning):
    from urllib.parse import urlencode

    d = live_planning
    _, second = await source_fixture(d)
    semester = '2026-2027 1 term'
    await d['c'].execute(
        "UPDATE university_meetings SET source_placement=jsonb_build_object('source_term', $2::text), source_block=1 WHERE section_id=$1",
        second, semester,
    )
    api = d['api']
    params = urlencode({'source': 'university', 'source_term': semester})
    assert set(await api('/insights/source-terms')) == {'Test term', semester}
    assert (await api('/insights/statistics?source=university'))['totals']['sessions'] == 2
    stats = await api('/insights/statistics?' + params)
    assert stats['source_term'] == semester
    assert stats['totals']['sessions'] == 1
    workload = await api('/insights/workload?' + params)
    assert workload['totals'] == {'instructors': 1, 'sessions': 1, 'scheduled_minutes': 60}
    room = await api('/insights/rooms/' + d['rooms'][0]['id'] + '/availability?' + params)
    assert [row['section_id'] for row in room['sessions']] == [str(second)]
    report = await d['client'].get('/api/v1/insights/export?format=xlsx&' + params, headers=d['headers']['admin'])
    assert report.status_code == 200
    rows = parse_export(report)
    assert semester in rows[1][0]
    assert len(rows[3:]) == 1 and rows[3][5] == '02-N'
    await api('/insights/statistics?source=university&source_term=unknown', expected=422)


@pytest.mark.anyio
async def test_room_availability_keeps_all_meetings_in_an_archived_interval(live_planning):
    d = live_planning
    sections = await source_fixture(d)
    await d['c'].execute('UPDATE time_slots SET is_active=false WHERE id=$1', UUID(d['slots'][0]['id']))

    room = await d['api']('/insights/rooms/' + d['rooms'][0]['id'] + '/availability?source=university')
    archived = [slot for slot in room['slots'] if not slot['configured']]
    assert room['totals']['sessions'] == 2
    assert len(archived) == 1 and archived[0]['status'] == 'occupied'
    assert {row['section_id'] for row in archived[0]['sessions']} == {str(section) for section in sections}
