from datetime import time
from uuid import UUID, uuid4

import pytest

from scheduler import SchedulingError, SchedulingTimeout, generate_schedule_matrix
from test_planning import anyio_backend, live_planning  # noqa: F401
from test_university_data import source_fixture


def test_search_revisits_a_placement_even_with_equal_candidate_counts():
    group = {'id': 'g', 'student_count': 10}
    teachers = [{'id': teacher} for teacher in 'abc']
    slots = [{'id': str(hour), 'day_of_week': 1, 'start_time': time(hour), 'end_time': time(hour+1)}
             for hour in (8, 9, 10)]
    requirements = [{'course_id': key, 'group_id': 'g', 'instructor_id': key, 'session_minutes': 60}
                    for key in 'abc']
    blocked = [{'instructor_id': key, 'time_slot_id': slot, 'status': 'unavailable'}
               for key, slot in [('a','10'),('b','9'),('c','9')]]
    args = ([group], requirements, teachers, [{'id': 'r', 'capacity': 25}], slots)
    result = generate_schedule_matrix(*args, availability=blocked)
    assert next(row for row in result if row['course_id']=='a')['time_slot_id'] == '9'
    assert len({row['time_slot_id'] for row in result}) == 3
    with pytest.raises(SchedulingTimeout):
        generate_schedule_matrix(*args, availability=blocked, generation_preferences={'_max_seconds': 0})
    with pytest.raises(SchedulingError) as exc:
        generate_schedule_matrix(*args, availability=[*blocked,
            {'instructor_id': 'c','time_slot_id': '10','status': 'unavailable'},
            {'instructor_id': 'b','time_slot_id': '10','status': 'unavailable'}])
    assert not isinstance(exc.value, SchedulingTimeout)


@pytest.mark.anyio
async def test_conflict_check_publish_and_preview_share_exact_issues(live_planning):
    d = live_planning
    api = d['api']
    await api('/planning/generate', 'POST', {'replace_existing': True}, expected=201)
    group, course = (d[key][0]['id'] for key in ('groups','courses'))
    before = await api('/planning/timetable')
    changes = {course: {'room_type': 'lecture'}}
    impact = await api('/planning/draft-impact', 'POST', {'group': {'group_id': group, 'student_count': 40}, 'rules': changes})
    affected = {row['id'] for row in before if row['group_id']==group}
    assert {row['id'] for row in impact['classes']} == affected
    assert {issue['type'] for issue in impact['conflicts']} == {'room_rule_violation','room_capacity_violation'}
    assert (await api('/schedules/conflicts'))['conflicts'] == []
    # A batch containing an invalid course must roll back an earlier valid rule.
    old_rules = await api('/planning/course-rules')
    await api('/planning/course-rules', 'PUT', {**changes,str(uuid4()): {'room_type': 'lecture'}}, expected=404)
    assert await api('/planning/course-rules') == old_rules
    await api('/student-groups/'+group, 'PATCH', {'student_count': 40})
    await api('/planning/course-rules', 'PUT', changes)
    checked = await api('/schedules/conflicts')
    rejected = await api('/planning/publish', 'POST', {'confirm':True}, expected=409)
    assert checked['conflicts'] == rejected['detail']['conflicts'] == impact['conflicts']


@pytest.mark.anyio
async def test_preflight_names_unmatched_lock_and_legacy_uses_same_path(live_planning):
    d = live_planning
    api = d['api']
    course = await api('/courses','POST',{'code':'FIXED','name':'Fixed class'},expected=201)
    locked = await api('/schedules','POST',{'course_id':course['id'],'room_id':d['rooms'][2]['id'],
                        'group_id':d['groups'][0]['id'],'instructor_id':d['teachers'][0]['id'],
                        'time_slot_id':d['slots'][0]['id']},expected=201)
    await api('/planning/locks/'+locked['id'],'PUT',{'locked':True})
    status = await api('/planning/status')
    check = await api('/planning/generate/check','POST',{'replace_existing':True})
    assert check['classes'][0]['course_code']=='FIXED'
    assert check['conflicts'][0]['schedule_ids']==[locked['id']]
    assert (await api('/planning/status'))['versions']==status['versions']
    refused = await api('/schedules/generate','POST',{'replace_existing':True},expected=409)
    assert refused['detail']['conflicts']==check['conflicts']
    saved = await api('/schedules/generate','POST',{},expected=201)
    assert saved['draft_version']==(await api('/planning/status'))['versions'][0]['id']
    assert all(row['time_slot_id']!=locked['time_slot_id'] for row in saved['entries']
               if any(row[key]==locked[key] for key in ('group_id','instructor_id','room_id')))


@pytest.mark.anyio
async def test_two_teachers_per_section_independent_origins_and_unlink(live_planning):
    d = live_planning
    section, other = await source_fixture(d)
    group = d['groups'][1]['id']
    api = d['api']
    source_id = await d['c'].fetchval('SELECT import_id FROM university_sections WHERE id=$1',section)
    for index in (1,2):
        await d['c'].execute("""
            INSERT INTO university_meetings(id,import_id,section_id,instructor_id,room_id,time_slot_id,source_page,source_block,source_text)
            VALUES($1,$2,$3,$4,$5,$6,1,$7,'Additional teacher')
        """,uuid4(),source_id,section,UUID(d['teachers'][1]['id']),UUID(d['rooms'][0]['id']),UUID(d['slots'][index]['id']),index)
    path = f'/university/sections/{section}'
    await api(path+'/teaching-load','POST',{'group_id':group},role='teacher',expected=403)
    # Reject one of the instructors and ensure that none of the group or load changes commit.
    second_teacher = UUID(d['teachers'][1]['id'])
    await d['c'].execute('UPDATE instructors SET is_active=false WHERE id=$1', second_teacher)
    await api(path+'/teaching-load','POST',{'group_id':group},expected=409)
    assert not await d['c'].fetchval('SELECT 1 FROM teaching_loads WHERE source_section_id=$1',section)
    assert not await d['c'].fetchval('SELECT 1 FROM university_section_groups WHERE section_id=$1',section)
    await d['c'].execute('UPDATE instructors SET is_active=true WHERE id=$1', second_teacher)
    bulk = await api(path+'/teaching-load','POST',{'group_id':group},expected=201)
    assert sorted(row['sessions_per_week'] for row in bulk['loads'])==[1,2]
    assert {row['source_section_id'] for row in bulk['loads']}=={str(section)}
    retry = await api(path+'/teaching-load','POST',{'group_id':group},expected=201)
    assert {row['id'] for row in retry['loads']}=={row['id'] for row in bulk['loads']}
    separate = await api(f'/university/sections/{other}/teaching-load','POST',
                         {'group_id':group,'instructor_id':d['teachers'][0]['id']},expected=201)
    assert separate['source_section_id']==str(other)
    entry = next(row for row in (await api('/university/catalog'))['sections'] if row['id']==str(section))
    assert sorted((teacher['sessions'],teacher['minutes']) for teacher in entry['teachers'])==[(1,60),(2,120)]
    generated = await api('/planning/generate','POST',{'append_missing':True},expected=201)
    assert generated['generated_count']==8
    await api(path+'/group/'+group,'DELETE',expected=204)
    loads = await api('/teaching-loads')
    assert not any(row['source_section_id']==str(section) for row in loads)
    assert any(row['id']==separate['id'] for row in loads)
    entry = next(row for row in (await api('/university/catalog'))['sections'] if row['id']==str(section))
    assert entry['group_ids']==[] and entry['loads']==[]


@pytest.mark.anyio
async def test_shared_class_is_flagged_instead_of_becoming_two_classes(live_planning):
    d = live_planning
    section, _ = await source_fixture(d)
    await d['c'].execute("""
        INSERT INTO university_meetings(id,import_id,section_id,instructor_id,room_id,time_slot_id,source_page,source_block,source_text)
        SELECT $1,import_id,section_id,$2,room_id,time_slot_id,source_page,source_block,source_text
        FROM university_meetings WHERE section_id=$3
    """,uuid4(),UUID(d['teachers'][1]['id']),section)
    api = d['api']
    entry = next(row for row in (await api('/university/catalog'))['sections'] if row['id']==str(section))
    assert entry['shared_meetings']==1 and len(entry['teachers'])==2
    await api(f'/university/sections/{section}/teaching-load', 'POST',
              {'group_id':d['groups'][1]['id']},expected=422)
    assert not await d['c'].fetchval('SELECT 1 FROM teaching_loads WHERE source_section_id=$1',section)
