"""Release checks for role boundaries, invalid input and serialized writes."""
import asyncio
import re
from uuid import UUID, uuid4

import pytest

from auth import create_access_token
from main import app
from models import CurrentUser
from test_planning import anyio_backend, live_planning  # noqa: F401


PERSONAL_READS = {
    '/schedules', '/planning/status', '/planning/timetable',
    '/planning/notifications', '/insights/export',
}
INSTRUCTOR_READS = {
    '/instructors/me/availability', '/instructors/{instructor_id}/availability',
    '/instructors/{instructor_id}/workload', '/planning/change-requests',
    '/planning/change-options/{schedule_id}',
}
INSTRUCTOR_WRITES = {
    ('POST', '/instructors/me/availability'), ('PUT', '/instructors/me/availability'),
    ('POST', '/instructors/{instructor_id}/availability'), ('PUT', '/instructors/{instructor_id}/availability'),
    ('POST', '/planning/change-requests'),
}


@pytest.mark.anyio
async def test_api_role_boundaries_cover_registered_operations(live_planning):
    d = live_planning
    api = d['api']
    for path, operations in app.openapi()['paths'].items():
        if not path.startswith('/api/v1/') or path == '/api/v1/auth/login':
            continue
        path = path.removeprefix('/api/v1')
        target = re.sub(r'\{([^}]+)\}', lambda match: '1' if match[1] == 'version_id' else str(UUID(int=50)), path)
        for operation in operations:
            method = operation.upper()
            if method in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE'):
                for role in ('student', 'teacher'):
                    permitted = (method == 'GET' and path in PERSONAL_READS
                                 or (method, path) == ('PUT', '/planning/notifications/{notification_id}/read')
                                 or role == 'teacher' and (method == 'GET' and path in INSTRUCTOR_READS
                                                           or (method, path) in INSTRUCTOR_WRITES))
                    if not permitted:
                        await api(target, method, {} if method != 'GET' else None, role=role, expected=403)
    assert await api('/planning/timetable?source=draft', role='student') == []
    assert await api('/planning/timetable?source=draft', role='teacher') == []
    other = '/instructors/' + d['teachers'][1]['id']
    own = await api('/instructors/me/availability', role='teacher')
    await api(other + '/availability', role='teacher', expected=403)
    await api(other + '/availability', 'PUT', {'entries': own['entries']}, role='teacher', expected=403)
    await api(other + '/workload', role='teacher', expected=403)
    await d['c'].execute('ALTER TABLE timetable_notifications DROP COLUMN event_key')
    await api('/planning/change-requests', role='student', expected=403)
    await api('/planning/change-requests', role='teacher', expected=503)


@pytest.fixture
async def published_pair(live_planning):
    d = live_planning
    api = d['api']
    await api('/planning/course-rules/' + d['courses'][1]['id'], 'PUT', {'room_type': 'practical'})
    rows = []
    for index in range(2):
        rows.append(await api('/schedules', 'POST', {
            'course_id': d['courses'][index]['id'], 'group_id': d['groups'][index]['id'],
            'instructor_id': d['teachers'][index]['id'], 'room_id': d['rooms'][0]['id'],
            'time_slot_id': d['slots'][index]['id'],
        }, expected=201))
    first = await api('/planning/publish', 'POST', {'confirm': True})
    return d, rows, first


@pytest.mark.anyio
async def test_request_ownership_and_text_validation(published_pair):
    d, rows, _ = published_pair
    api = d['api']
    endpoint = '/planning/change-requests'
    payload = {'schedule_id': rows[0]['id'], 'time_slot_id': d['slots'][2]['id'],
               'room_id': d['rooms'][0]['id'], 'reason': 'Synthetic request'}
    await api(endpoint, 'POST', payload, role='other', expected=404)
    await api('/planning/change-options/' + rows[0]['id'], role='other', expected=404)
    await api(endpoint, 'POST', {**payload, 'schedule_id': str(uuid4())}, role='teacher', expected=404)
    await api(endpoint, 'POST', {**payload, 'room_id': str(uuid4())}, role='teacher', expected=422)
    for reason in ('  ', 'a' * 601, 'text\x00text'):
        await api(endpoint, 'POST', {**payload, 'reason': reason}, role='teacher', expected=422)
    request = await api(endpoint, 'POST', {**payload, 'reason': 'Перенос\nC++ & Math'}, role='teacher', expected=201)
    assert await api(endpoint, role='other') == []
    path = endpoint + '/' + request['id']
    await api(path, 'PUT', {'decision': 'approved'}, role='teacher', expected=403)
    await api(path, 'PUT', {'decision': 'approved'}, role='other', expected=403)
    await api(path, 'PUT', {'decision': 'rejected', 'note': 'text\x00text'}, expected=422)
    assert (await api(endpoint))[0]['status'] == 'pending'


@pytest.mark.anyio
async def test_catalog_edge_cases_preserve_valid_records(live_planning):
    d = live_planning
    api = d['api']
    existing = d['courses'][0]
    room = d['rooms'][0]
    for name in ('', '   ', 'A' * 201, 'Math < extra >', 'Text\x00text', '()&'):
        await api('/courses', 'POST', {'code': 'EDGE', 'name': name}, expected=422)
        await api(f"/courses/{existing['id']}", 'PATCH', {'name': name}, expected=422)
    course = await api('/courses', 'POST', {'code': ' edge ', 'name': 'C++ & алгебра (B1)'}, expected=201)
    assert course['code'] == 'EDGE' and course['name'] == 'C++ & алгебра (B1)'
    await api('/courses', 'POST', {'code': ' test0 ', 'name': 'Another course'}, expected=400)
    await api('/courses', 'POST', {'code': '--', 'name': 'Valid title'}, expected=422)
    await api(f"/courses/{course['id']}", 'PATCH', {'code': 'test0'}, expected=400)
    await api(f"/instructors/{d['teachers'][0]['id']}", 'PATCH', {'full_name': 'Name\x00Name'}, expected=422)

    for capacity in (0, -1, None, '20', 71):
        await api('/rooms', 'POST', {'name': 'D103', 'building': 'D', 'capacity': capacity}, expected=422)
        await api(f"/rooms/{room['id']}", 'PATCH', {'capacity': capacity}, expected=422)
    await api('/rooms', 'POST', {'name': 'd101', 'building': 'd', 'capacity': 25}, expected=400)
    await api(f"/rooms/{d['rooms'][1]['id']}", 'PATCH', {'name': 'D101'}, expected=400)

    missing = str(uuid4())
    await api('/courses/' + missing, 'PATCH', {'name': 'Valid title'}, expected=404)
    await api('/rooms/' + missing, 'DELETE', expected=404)
    await api('/courses/not-a-uuid', 'DELETE', expected=422)
    await api('/planning/versions/999999/restore', 'POST', {'confirm': True}, expected=404)
    for invalid in (False, 1, 'true'):
        await api('/planning/publish', 'POST', {'confirm': invalid}, expected=422)
        await api('/planning/versions/1/restore', 'POST', {'confirm': invalid}, expected=422)
    courses = await api('/courses')
    rooms = await api('/rooms')
    assert next(row for row in courses if row['id'] == existing['id']) == existing
    assert next(row for row in rooms if row['id'] == room['id']) == room


@pytest.mark.anyio
async def test_conflicting_approvals_and_repeat_publication(published_pair):
    d, rows, first = published_pair
    api = d['api']
    client = d['client']
    peer = await api('/users', 'POST', {
        'email': 'other-admin@example.com', 'password': 'synthetic-only-password', 'role': 'admin',
    }, expected=201)
    token = create_access_token(CurrentUser(id=UUID(peer['id']), email=peer['email'], role='admin'))
    admins = [d['headers']['admin'], {'Authorization': 'Bearer ' + token}]

    requests = []
    for lesson, role in zip(rows, ('teacher', 'other')):
        requests.append(await api('/planning/change-requests', 'POST', {
            'schedule_id': lesson['id'], 'time_slot_id': d['slots'][2]['id'],
            'room_id': d['rooms'][0]['id'], 'reason': 'Move to an available slot',
        }, role=role, expected=201))
    approvals = await asyncio.gather(*(
        client.put('/api/v1/planning/change-requests/' + req['id'], json={'decision': 'approved'}, headers=admin)
        for req, admin in zip(requests, admins)
    ))
    assert sorted(response.status_code for response in approvals) == [200, 409]
    assert 'Room already has a class' in next(response for response in approvals if response.status_code == 409).json()['detail']
    recorded = await api('/planning/change-requests')
    assert sorted(row['status'] for row in recorded) == ['approved', 'pending']
    draft = await api('/planning/timetable')
    assert sum(row['time_slot_id'] == d['slots'][2]['id'] for row in draft) == 1

    publishes = await asyncio.gather(*(
        client.post('/api/v1/planning/publish', json={'confirm': True}, headers=admin) for admin in admins
    ))
    assert all(response.status_code == 200 for response in publishes)
    publication = publishes[0].json()
    assert publishes[1].json() == publication and publication['version'] > first['version']
    assert len([row for row in await api('/planning/versions') if row['kind'] == 'published']) == 2
    winner = next(index for index, response in enumerate(approvals) if response.status_code == 200)
    assert len(await api('/planning/notifications', role=('teacher', 'other')[winner])) == 1
    new_term = {'start': '2026-09-01', 'end': '2026-12-31'}
    await api('/planning/term', 'PUT', new_term)
    assert (await api('/planning/publish', 'POST', {'confirm': True}))['version'] > publication['version']
