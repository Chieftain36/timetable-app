"""Sprint 4–5: versioned publications, owned views and safe draft generation.

Schema is installed explicitly (schema.sql for new DBs, migrations/004_planning.sql
for upgrades). Importing or starting the app never performs migrations.
"""
import json
import os
from collections import defaultdict
from datetime import date, timedelta, time
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator
from starlette.concurrency import run_in_threadpool

from auth import get_current_user, require_roles
from database import DbConnection, missing_columns, require_schema
from models import CurrentUser, ExplicitConfirmation, ScheduleDraft, ScheduleRead, ScheduleGenerationRequest, UserRole
from scheduler import SchedulingError, SchedulingTimeout, _duration, _slots_overlap, detect_schedule_conflicts, generate_schedule_matrix, schedule_quality
from timetable_assistant import AssistantUnavailable, explain_plan

router = APIRouter(prefix='/api/v1/planning', tags=['Planning'])
Admin = Annotated[CurrentUser, Depends(require_roles([UserRole.ADMIN]))]
User = Annotated[CurrentUser, Depends(get_current_user)]


class Preferences(BaseModel):
    model_config = ConfigDict(extra='forbid')
    avoid_early: bool = False
    earliest_preferred: time = time(9)
    minimize_gaps: bool = True
    balance_days: bool = True
    max_classes_per_day: int = Field(default=4, strict=True, ge=1, le=14)
    early_weight: int = Field(default=2, strict=True, ge=0, le=10)
    gap_weight: int = Field(default=3, strict=True, ge=0, le=10)
    balance_weight: int = Field(default=1, strict=True, ge=0, le=10)
    daily_weight: int = Field(default=2, strict=True, ge=0, le=10)


class Term(BaseModel):
    model_config = ConfigDict(extra='forbid')
    start: date | None = None
    end: date | None = None

    @model_validator(mode='after')
    def ordered(self):
        if self.start and self.end and self.end < self.start:
            raise ValueError('End date must not precede start date')
        return self


class RoomRule(BaseModel):
    model_config = ConfigDict(extra='forbid')
    room_type: Literal['lecture', 'practical']
    required_features: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode='after')
    def valid_features(self):
        self.required_features = clean_features(self.required_features)
        return self


class GroupImpact(BaseModel):
    model_config = ConfigDict(extra='forbid')
    group_id: UUID
    student_count: int | None = Field(default=None, ge=5, le=50, strict=True)
    is_active: bool | None = None


class DraftImpact(BaseModel):
    model_config = ConfigDict(extra='forbid')
    group: GroupImpact | None = None
    rules: dict[UUID, RoomRule | None] = Field(default_factory=dict)


class StudentLink(BaseModel):
    model_config = ConfigDict(extra='forbid')
    group_id: UUID


class LockWrite(BaseModel):
    model_config = ConfigDict(extra='forbid')
    locked: bool


class PublishWrite(BaseModel):
    model_config = ConfigDict(extra='forbid')
    confirm: ExplicitConfirmation
    preview_token: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')


class PlanningGenerationRequest(ScheduleGenerationRequest):
    append_missing: bool = False

    @model_validator(mode='after')
    def validate_append_source(self):
        if self.append_missing and (self.replace_existing or self.assignments is not None):
            raise ValueError('Adding missing classes requires saved teaching loads and preservation of the draft')
        return self


class AssistantRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    generation: PlanningGenerationRequest
    question: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ''


def clean_features(values):
    import re
    if any(not isinstance(value, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,49}', value) for value in values):
        raise ValueError('Use lowercase feature tags, for example computer-lab or chemical-lab')
    return sorted(set(values))


def decode(value):
    return json.loads(value) if isinstance(value, str) else value


PLANNING_SCHEMA = {
    'planning_settings': ('id', 'preferences', 'term_start', 'term_end'),
    'course_room_rules': ('course_id', 'room_type', 'required_features'),
    'student_group_links': ('user_id', 'group_id'),
    'timetable_versions': ('id', 'kind', 'entries', 'preferences', 'created_by', 'created_at', 'valid_from', 'valid_until'),
    'schedules': ('id', 'is_locked', 'course_id', 'group_id', 'instructor_id', 'room_id', 'time_slot_id', 'created_at'),
    'student_groups': ('id', 'name', 'student_count', 'is_active'),
    'courses': ('id', 'code', 'name', 'is_active', 'max_hours'),
    'rooms': ('id', 'name', 'building', 'capacity', 'room_type', 'features', 'is_active'),
    'room_components': ('composite_id', 'room_id'),
    'instructors': ('id', 'user_id', 'is_active', 'max_hours', 'max_weekly_minutes'),
    'time_slots': ('id', 'day_of_week', 'start_time', 'end_time', 'is_active'),
    'teaching_loads': ('course_id', 'group_id', 'instructor_id', 'session_minutes', 'sessions_per_week', 'delivery_mode', 'is_active'),
    'instructor_availability': ('instructor_id', 'time_slot_id', 'status'),
}


async def ensure_ready(c):
    await require_schema(c, PLANNING_SCHEMA, 'Timetable planning', 'Check schema.sql and migrations/004_planning.sql.')
    if not await c.fetchval('SELECT EXISTS(SELECT 1 FROM planning_settings WHERE id=1)'):
        raise HTTPException(503, 'Timetable planning settings are missing. Check migrations/004_planning.sql.')


async def settings(c):
    await ensure_ready(c)
    row = await c.fetchrow('SELECT * FROM planning_settings WHERE id=1')
    if row is None:
        raise HTTPException(503, 'Timetable planning settings are missing. Check migrations/004_planning.sql.')
    try:
        return Preferences.model_validate(decode(row['preferences'])), Term(start=row['term_start'], end=row['term_end'])
    except (ValidationError, ValueError):
        raise HTTPException(503, 'Timetable planning settings are invalid. Review the stored preferences and teaching period.') from None


async def all_draft(c):
    from main import SCHEDULE_SELECT
    from university_data import attach_section_codes
    rows = [dict(row) for row in await c.fetch(SCHEDULE_SELECT + ' ORDER BY t.day_of_week,t.start_time,r.name')]
    return await attach_section_codes(c, rows)


async def latest_publication(c):
    return await c.fetchrow("SELECT * FROM timetable_versions WHERE kind='published' ORDER BY id DESC LIMIT 1")


IMPORTED_PERSONAL_GROUPS = frozenset({
    'SDU-Student Nurdaulet 2026-2027',
    'Personal roster: Nurzhan 2026-2027',
    'Personal roster: Adil 2026-2027',
})
IMPORTED_DEMO_TERM = '2026-2027 1 term'


async def instructor_import_terms(connection, instructor_id):
    if not instructor_id or await missing_columns(connection, {
        'university_imports': ('id', 'term', 'imported_at'),
        'university_meetings': ('import_id', 'instructor_id', 'source_placement'),
    }):
        return []
    terms = await connection.fetch("""
        SELECT DISTINCT COALESCE(m.source_placement->>'source_term', i.term) AS term
        FROM university_meetings m JOIN university_imports i ON i.id=m.import_id
        WHERE i.id=(SELECT id FROM university_imports ORDER BY imported_at DESC LIMIT 1)
          AND m.instructor_id=$1
        ORDER BY term DESC
    """, instructor_id)
    return [row['term'] for row in terms]


async def read_timetable(c, user, source='draft', week_start=None, group_id=None,
                         room_id=None, instructor_id=None, course_id=None, q=None, source_term=None):
    await ensure_ready(c)
    if user.role == UserRole.COORDINATOR:
        raise HTTPException(403, 'Coordinators can access workload summaries only')
    # Choose owner scope BEFORE loading/filtering an immutable publication.
    owner_group = owner_instructor = student_group_name = None
    if user.role == UserRole.STUDENT:
        linked = await c.fetchrow('SELECT g.id,g.name,g.student_count FROM student_group_links l JOIN student_groups g ON g.id=l.group_id WHERE l.user_id=$1', user.id)
        if not linked:
            return []
        owner_group, student_group_name = linked['id'], linked['name']
    elif user.role == UserRole.INSTRUCTOR:
        owner_instructor = await c.fetchval('SELECT id FROM instructors WHERE user_id=$1 AND is_active', user.id)
        if not owner_instructor:
            return []
    valid_from = valid_until = None
    if student_group_name in IMPORTED_PERSONAL_GROUPS:
        from types import SimpleNamespace
        from university_data import timetable
        rows = jsonable_encoder(await timetable(c, SimpleNamespace(source_term=IMPORTED_DEMO_TERM, group_id=owner_group)))
        rows = [{**{key: value for key, value in row.items() if key in ScheduleRead.model_fields},
                 'group_id': str(owner_group), 'group_name': student_group_name, 'student_count': linked['student_count'],
                 'is_imported': True}
                for row in rows]
    elif user.role == UserRole.ADMIN and source == 'draft':
        rows = jsonable_encoder(await all_draft(c))
        _, term = await settings(c)
        valid_from, valid_until = term.start, term.end
    else:
        publication = await latest_publication(c)
        rows = decode(publication['entries']) if publication else []
        if publication:
            valid_from, valid_until = publication['valid_from'], publication['valid_until']
        if owner_group:
            rows = [row for row in rows if row['group_id'] == str(owner_group)]
        if owner_instructor:
            rows = [row for row in rows if row['instructor_id'] == str(owner_instructor)]
        from university_data import attach_section_codes
        await attach_section_codes(c, rows)
        imported_terms = await instructor_import_terms(c, owner_instructor) if owner_instructor else []
        if owner_instructor and source_term and source_term not in imported_terms:
            raise HTTPException(422, 'Choose a semester from your university timetable.')
        imported_term = (source_term or imported_terms[0]) if imported_terms else None
        if imported_term:
            from collections import Counter
            from types import SimpleNamespace
            from university_data import timetable

            if imported_term != imported_terms[0]:
                rows = []
            placements = Counter((row['course_code'], row.get('section_code')) for row in rows)
            imported = await timetable(c, SimpleNamespace(source_term=imported_term, instructor_id=owner_instructor))
            for row in jsonable_encoder(imported):
                section = row['course_code'], row['section_code']
                if placements[section]:
                    placements[section] -= 1
                    continue
                rows.append({**{key: value for key, value in row.items() if key in ScheduleRead.model_fields},
                             'student_count': 0, 'is_imported': True})
            rows.sort(key=lambda row: (row['day_of_week'], row['start_time'], row['course_code']))
    # Names are profile labels, separate from authorization email. Older snapshots
    # remain valid and use the current verified profile name when available.
    profiles = {str(r['id']): r for r in await c.fetch(
        "SELECT i.id,NULLIF(to_jsonb(i)->>'full_name','') AS full_name,u.email FROM instructors i JOIN users u ON u.id=i.user_id"
    )}
    for row in rows:
        profile = profiles.get(str(row['instructor_id']))
        if profile:
            row['instructor_name'] = row.get('instructor_name') or profile['full_name']
            row['instructor_email'] = profile['email']
    if week_start:
        monday = week_start - timedelta(days=week_start.weekday())
        rows = [row for row in rows if row.get('is_imported') or (not valid_from or monday + timedelta(days=row['day_of_week']-1) >= valid_from)
                and (not valid_until or monday + timedelta(days=row['day_of_week']-1) <= valid_until)]
    for field, value in [('group_id', group_id), ('instructor_id', instructor_id), ('course_id', course_id), ('room_id', room_id)]:
        if value:
            rows = [row for row in rows if row[field] == str(value)]
    if q:
        rows = [row for row in rows if q.casefold() in ' '.join(str(row.get(k, '')) for k in
                ['course_code', 'course_name', 'group_name', 'section_code', 'instructor_email', 'instructor_name', 'room_name']).casefold()]
    return rows


def room_rule_issue(room, rule, modes):
    if rule and (room.get('room_type') != rule['room_type'] or
                 not set(rule['required_features']).issubset(room.get('features', []))):
        return 'Room does not match the course type or required laboratory features'
    if not rule:
        allowed = {'lecture' if mode == 'lecture' else 'practical' for mode in modes}
        if allowed and room.get('room_type') not in allowed:
            return 'Room type does not match the teaching assignment delivery mode'


async def room_rule_check(c, data, room):
    rule = await c.fetchrow('SELECT * FROM course_room_rules WHERE course_id = $1', data.course_id)
    modes = set()
    if not rule:
        loads = await c.fetch('SELECT * FROM teaching_loads WHERE course_id = $1', data.course_id)
        modes = {row['delivery_mode'] for row in loads if row['is_active']
                 and row['group_id'] == data.group_id and row['instructor_id'] == data.instructor_id}
    message = room_rule_issue(room, rule, modes)
    if message:
        raise HTTPException(409, message)


RESOURCE_TABLES = {'course_id': 'courses', 'room_id': 'rooms', 'instructor_id': 'instructors',
                   'group_id': 'student_groups', 'time_slot_id': 'time_slots'}
ASSIGNMENT_FIELDS = ('course_id', 'group_id', 'instructor_id')


async def room_component_map(connection):
    components = defaultdict(set)
    for row in await connection.fetch('SELECT composite_id,room_id FROM room_components'):
        components[row['composite_id']].add(row['room_id'])
    return components


def room_resources(room_id, components):
    return {room_id, *components.get(room_id, ())}


async def draft_resources(connection):
    tables = {name: {row['id']: dict(row) for row in await connection.fetch('SELECT * FROM '+name)}
              for name in RESOURCE_TABLES.values()}
    rooms = tables['rooms']
    for key, children in (await room_component_map(connection)).items():
        rooms[key]['resource_ids'] = room_resources(key, {key: children})
        rooms[key]['is_active'] = rooms[key]['is_active'] and all(rooms[child]['is_active'] for child in children)
    return tables


def assignment_key(row):
    return tuple(row[field] for field in ASSIGNMENT_FIELDS)


def check_draft(raw, tables, rules, loads, availability, *, require_nonempty=True):
    """Apply the same hard checks to preview, publication and generated drafts."""
    if not raw and require_nonempty:
        return [{'type': 'draft_empty', 'schedule_ids': [], 'detail': 'The draft is empty. Add or generate classes first.'}]
    problems, timed = [], []
    teacher_minutes, course_minutes = defaultdict(float), defaultdict(float)
    modes, unavailable = defaultdict(set), defaultdict(list)
    for load in loads:
        if load['is_active']:
            modes[assignment_key(load)].add(load['delivery_mode'])
    for record in availability:
        if record['status'] == 'unavailable' and record['time_slot_id'] in tables['time_slots']:
            unavailable[record['instructor_id']].append(tables['time_slots'][record['time_slot_id']])

    def issue(row, kind, text):
        problems.append({'type': kind, 'schedule_ids': [str(row['id'])], 'detail': text})

    for row in raw:
        resources = {field: tables[table].get(row[field]) for field, table in RESOURCE_TABLES.items()}
        if any(resource is None for resource in resources.values()):
            issue(row, 'missing_resource', 'A required course, room, instructor, group or time slot is missing')
            continue
        room, group, slot = (resources[field] for field in ('room_id', 'group_id', 'time_slot_id'))
        if not all(resource['is_active'] for resource in resources.values()) or slot['day_of_week'] > 6:
            issue(row, 'inactive_resource', 'Course, room, instructor, group and time slot must be active; Sundays are not allowed')
        message = room_rule_issue(room, rules.get(row['course_id']), modes[assignment_key(row)])
        if message:
            issue(row, 'room_rule_violation', message)
        if room['capacity'] is None:
            issue(row, 'unknown_room_capacity', 'Configure room capacity before scheduling')
        if any(_slots_overlap(slot, block) for block in unavailable[row['instructor_id']]):
            issue(row, 'instructor_unavailable', 'The instructor is unavailable in this time slot')
        timed.append({**dict(row), 'room_resource_ids': room.get('resource_ids', {row['room_id']}),
                      'day_of_week': slot['day_of_week'], 'start_time': slot['start_time'],
                      'end_time': slot['end_time'], 'room_capacity': room['capacity'], 'student_count': group['student_count']})
        teacher_minutes[row['instructor_id']] += _duration(slot)
        course_minutes[(row['course_id'], row['group_id'])] += _duration(slot)
    problems.extend(detect_schedule_conflicts(timed))
    for row in timed:
        instructor = tables['instructors'][row['instructor_id']]
        limit = instructor['max_weekly_minutes'] or instructor['max_hours'] * 60
        if teacher_minutes[row['instructor_id']] > limit:
            issue(row, 'instructor_workload', 'The instructor workload limit has been exceeded')
        if course_minutes[(row['course_id'], row['group_id'])] > tables['courses'][row['course_id']]['max_hours'] * 60:
            issue(row, 'curriculum_workload', 'The course and group curriculum limit has been exceeded')
    return sorted(problems, key=lambda issue: (issue['schedule_ids'], issue['type']))


async def draft_conflicts(connection, raw=None, impact=None):
    if raw is None:
        raw = await connection.fetch('SELECT * FROM schedules')
    tables = await draft_resources(connection)
    rules = {row['course_id']: dict(row) for row in await connection.fetch('SELECT * FROM course_room_rules')}
    loads = await connection.fetch('SELECT * FROM teaching_loads')
    availability = await connection.fetch('SELECT * FROM instructor_availability')
    if impact:
        if impact.group:
            group = tables['student_groups'].get(impact.group.group_id)
            if group is None:
                raise HTTPException(404, 'Student group not found')
            group.update(impact.group.model_dump(exclude={'group_id'}, exclude_none=True))
        for course_id, rule in impact.rules.items():
            if rule is None:
                rules.pop(course_id, None)
            else:
                rules[course_id] = rule.model_dump()
    return check_draft(raw, tables, rules, loads, availability, require_nonempty=impact is None)


async def validate_all(c, raw):
    problems = await draft_conflicts(c, raw)
    if problems:
        raise HTTPException(409, detail={'message': 'Draft validation failed; nothing was published or replaced.', 'conflicts': problems})


@router.post('/draft-impact')
async def preview_draft_impact(payload: DraftImpact, _: Admin, connection: DbConnection):
    await ensure_ready(connection)
    if payload.group is None and not payload.rules:
        return {'conflicts': [], 'classes': []}
    raw = [dict(row) for row in await connection.fetch('SELECT * FROM schedules')]
    scope = {str(row['id']) for row in raw if
             (payload.group and row['group_id'] == payload.group.group_id) or row['course_id'] in payload.rules}
    conflicts = [issue for issue in await draft_conflicts(connection, raw, payload)
                 if scope.intersection(issue['schedule_ids'])]
    affected = {identifier for issue in conflicts for identifier in issue['schedule_ids']}
    return {'conflicts': conflicts, 'classes': [row for row in await all_draft(connection) if str(row['id']) in affected]}


@router.get('/settings')
async def get_settings(_: Admin, connection: DbConnection):
    prefs, _ = await settings(connection)
    return prefs


@router.put('/settings')
async def put_settings(payload: Preferences, _: Admin, connection: DbConnection):
    await ensure_ready(connection)
    await connection.execute('UPDATE planning_settings SET preferences=$1::jsonb WHERE id=1', payload.model_dump_json())
    return payload


@router.get('/term')
async def get_term(_: Admin, connection: DbConnection):
    _, term = await settings(connection)
    return term


@router.put('/term')
async def put_term(payload: Term, _: Admin, connection: DbConnection):
    await ensure_ready(connection)
    await connection.execute('UPDATE planning_settings SET term_start=$1,term_end=$2 WHERE id=1', payload.start, payload.end)
    return payload


@router.get('/course-rules')
async def get_rules(_: Admin, connection: DbConnection):
    await ensure_ready(connection)
    return [dict(row) for row in await connection.fetch("SELECT c.id AS course_id,c.code,c.name,r.room_type,COALESCE(r.required_features,'{}'::text[]) AS required_features FROM courses c LEFT JOIN course_room_rules r ON r.course_id=c.id ORDER BY c.code")]


@router.put('/course-rules/{course_id}')
async def put_rule(course_id: UUID, payload: RoomRule, _: Admin, connection: DbConnection):
    await ensure_ready(connection)
    await write_rule(connection, course_id, payload)
    return payload


async def write_rule(connection, course_id, payload):
    if not await connection.fetchval('SELECT 1 FROM courses WHERE id=$1', course_id):
        raise HTTPException(404, 'Course not found')
    if payload is None:
        await connection.execute('DELETE FROM course_room_rules WHERE course_id=$1', course_id)
        return
    await connection.execute('INSERT INTO course_room_rules(course_id,room_type,required_features) VALUES($1,$2,$3) ON CONFLICT(course_id) DO UPDATE SET room_type=EXCLUDED.room_type,required_features=EXCLUDED.required_features', course_id, payload.room_type, payload.required_features)


@router.put('/course-rules')
async def save_room_rules(changes: dict[UUID, RoomRule | None], _: Admin, connection: DbConnection):
    await ensure_ready(connection)
    for course_id, rule in changes.items():
        await write_rule(connection, course_id, rule)
    return {'saved_count': len(changes)}


@router.get('/student-links')
async def get_links(_: Admin, connection: DbConnection):
    await ensure_ready(connection)
    return [dict(row) for row in await connection.fetch("SELECT u.id AS user_id,u.email,l.group_id,g.name AS group_name FROM users u LEFT JOIN student_group_links l ON l.user_id=u.id LEFT JOIN student_groups g ON g.id=l.group_id WHERE u.role='student' ORDER BY u.email")]


@router.delete('/course-rules/{course_id}', status_code=204)
async def clear_rule(course_id: UUID, _: Admin, connection: DbConnection):
    await ensure_ready(connection)
    await connection.execute('DELETE FROM course_room_rules WHERE course_id=$1', course_id)


@router.put('/student-links/{user_id}')
async def put_link(user_id: UUID, payload: StudentLink, _: Admin, connection: DbConnection):
    await ensure_ready(connection)
    if not await connection.fetchval("SELECT 1 FROM users WHERE id=$1 AND role='student'", user_id):
        raise HTTPException(404, 'Student account not found')
    if not await connection.fetchval('SELECT 1 FROM student_groups WHERE id=$1 AND is_active', payload.group_id):
        raise HTTPException(409, 'Choose an active group')
    await connection.execute('INSERT INTO student_group_links(user_id,group_id) VALUES($1,$2) ON CONFLICT(user_id) DO UPDATE SET group_id=EXCLUDED.group_id', user_id, payload.group_id)
    return payload


@router.delete('/student-links/{user_id}', status_code=204)
async def unlink(user_id: UUID, _: Admin, connection: DbConnection):
    await ensure_ready(connection)
    await connection.execute('DELETE FROM student_group_links WHERE user_id=$1', user_id)


@router.get('/status')
async def get_status(user: User, connection: DbConnection):
    await ensure_ready(connection)
    published = await latest_publication(connection)
    result = {'published_version': published['id'] if published else None,
              'published_at': published['created_at'] if published else None,
              'valid_from': published['valid_from'] if published else None,
              'valid_until': published['valid_until'] if published else None}
    if os.getenv('TIMETABLE_DEMO') == '1':
        result['demo_assessments'] = True
    result['time_windows'] = [dict(row) for row in await connection.fetch(
        'SELECT DISTINCT start_time, end_time FROM time_slots WHERE is_active ORDER BY start_time, end_time'
    )]
    if user.role == UserRole.STUDENT:
        result['group_name'] = await connection.fetchval('SELECT g.name FROM student_groups g JOIN student_group_links l ON l.group_id=g.id WHERE l.user_id=$1', user.id)
        if result['group_name'] in IMPORTED_PERSONAL_GROUPS:
            result['imported_demo_schedule'] = True
    elif user.role == UserRole.INSTRUCTOR:
        profile_id = await connection.fetchval('SELECT id FROM instructors WHERE user_id=$1 AND is_active', user.id)
        result['instructor_import_terms'] = await instructor_import_terms(connection, profile_id)
    if user.role == UserRole.ADMIN:
        result.update(draft_count=await connection.fetchval('SELECT count(*) FROM schedules'),
                      locked_count=await connection.fetchval('SELECT count(*) FROM schedules WHERE is_locked'))
        result['versions'] = [dict(row) for row in await connection.fetch('SELECT id,kind,created_at,jsonb_array_length(entries) AS class_count FROM timetable_versions ORDER BY id DESC LIMIT 12')]
    return result


@router.get('/timetable', response_model=list[ScheduleRead])
async def timetable(user: User, connection: DbConnection,
                    source: Literal['draft', 'published'] = 'draft', week_start: date | None = None,
                    group_id: UUID | None = None, room_id: UUID | None = None,
                    instructor_id: UUID | None = None, course_id: UUID | None = None,
                    q: str | None = Query(default=None, max_length=100),
                    source_term: str | None = Query(default=None, min_length=1, max_length=80)):
    return await read_timetable(connection, user, source, week_start, group_id, room_id, instructor_id, course_id, q, source_term)


@router.put('/locks/{schedule_id}')
async def set_lock(schedule_id: UUID, payload: LockWrite, _: Admin, connection: DbConnection):
    await ensure_ready(connection)
    row = await connection.fetchrow('UPDATE schedules SET is_locked=$2 WHERE id=$1 RETURNING id,is_locked', schedule_id, payload.locked)
    if not row:
        raise HTTPException(404, 'Class not found')
    return dict(row)


def publication_token(previous, rows, prefs, term):
    payload = {
        'version': previous['id'] if previous else None,
        'draft': sorted(rows, key=lambda row: row['id']),
        'preferences': prefs.model_dump(mode='json'),
        'term': term.model_dump(mode='json'),
    }
    return sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


@router.get('/publication-preview')
async def preview_publication(_: Admin, connection: DbConnection):
    from sprint6 import publication_changes

    await ensure_ready(connection)
    async with connection.transaction(isolation='repeatable_read', readonly=True):
        previous = await latest_publication(connection)
        rows = jsonable_encoder(await all_draft(connection))
        prefs, term = await settings(connection)
        problems = await draft_conflicts(connection)
    fields = ('course_code', 'course_name', 'group_name', 'section_code',
              'instructor_name', 'day_of_week', 'start_time', 'end_time', 'room_name')
    changes = []
    for kind, before, after in publication_changes(decode(previous['entries']) if previous else [], rows):
        changes.append({
            'kind': kind,
            'before': {field: before.get(field) for field in fields} if before else None,
            'after': {field: after.get(field) for field in fields} if after else None,
        })
    affected = {item for issue in problems for item in issue['schedule_ids']}
    return {
        'preview_token': publication_token(previous, rows, prefs, term),
        'previous_version': previous['id'] if previous else None,
        'draft_count': len(rows),
        'changes': changes,
        'conflicts': problems,
        'classes': [row for row in rows if row['id'] in affected],
        'previous_period': {'start': previous['valid_from'], 'end': previous['valid_until']} if previous else None,
        'period': term,
    }


@router.post('/publish')
async def publish(payload: PublishWrite, user: Admin, connection: DbConnection):
    from sprint6 import notify_publication

    await ensure_ready(connection)
    previous = await latest_publication(connection)
    raw = await connection.fetch('SELECT * FROM schedules')
    await validate_all(connection, raw)
    prefs, term = await settings(connection)
    rows = await all_draft(connection)
    entries = jsonable_encoder(rows)
    if payload.preview_token and payload.preview_token != publication_token(previous, entries, prefs, term):
        raise HTTPException(409, detail={
            'code': 'publication_preview_changed',
            'message': 'The draft changed. Review the updated preview before publishing.',
        })
    # The shared write lock makes a retried publication see the version just committed by the first writer.
    if (previous and previous['valid_from'] == term.start and previous['valid_until'] == term.end
            and decode(previous['preferences']) == prefs.model_dump(mode='json')
            and {row['id']: row for row in decode(previous['entries'])} == {row['id']: row for row in entries}):
        return {'version': previous['id'], 'published_count': len(rows)}
    version = await connection.fetchval("INSERT INTO timetable_versions(kind,created_by,entries,preferences,valid_from,valid_until) VALUES('published',$1,$2::jsonb,$3::jsonb,$4,$5) RETURNING id", user.id, json.dumps(entries), prefs.model_dump_json(), term.start, term.end)
    await notify_publication(connection, previous, version, rows)
    return {'version': version, 'published_count': len(rows)}


def prepare_generation(payload, tables, rules, saved_loads, existing):
    retained = [row for row in existing if row.get('is_locked', False) or not payload.replace_existing]
    requirements = ([dict(row) for row in saved_loads if row['is_active']]
                    if payload.assignments is None else [row.model_dump() for row in payload.assignments])
    if not requirements:
        raise HTTPException(422, 'Add at least one active teaching load or assignment before generation.')
    if sum(item['sessions_per_week'] for item in requirements) > 2000 or len(tables['time_slots']) > 2000:
        raise HTTPException(422, 'The generator supports at most 2000 requested classes and 2000 time slots per run.')

    pending = {}
    for item in requirements:
        course = tables['courses'].get(item['course_id'])
        if not course or not course['is_active']:
            raise HTTPException(409, 'An assigned course is missing or inactive.')
        rule = rules.get(item['course_id'])
        mode = item.get('delivery_mode', 'lecture')
        room_type = rule['room_type'] if rule else ('lecture' if mode == 'lecture' else 'practical')
        features = tuple(sorted(rule['required_features'])) if rule else ()
        key = (*assignment_key(item), item['session_minutes'], room_type, features)
        if key in pending:
            if payload.assignments is not None:
                raise HTTPException(422, 'Duplicate assignments are not allowed.')
            # Different source sections can share the same scheduling constraints.
            pending[key]['sessions_per_week'] += item['sessions_per_week']
        else:
            pending[key] = {**item, 'required_room_type': room_type, 'required_features': features,
                            'course_max_hours': course['max_hours']}

    slots = tables['time_slots']
    timed = [{**row, 'room_resource_ids': tables['rooms'][row['room_id']].get('resource_ids', {row['room_id']}),
              **{field: slots[row['time_slot_id']][field]
                        for field in ('day_of_week', 'start_time', 'end_time')}} for row in retained]
    unmatched = []
    if payload.replace_existing or payload.append_missing:
        by_assignment = defaultdict(list)
        for item in sorted(pending.values(), key=lambda item: item['session_minutes'] is None):
            by_assignment[assignment_key(item)].append(item)
        for row in timed:
            room = tables['rooms'][row['room_id']]
            for item in by_assignment[assignment_key(row)]:
                if not item['sessions_per_week']:
                    continue
                if item['session_minutes'] is not None and _duration(row) != item['session_minutes']:
                    continue
                if room_rule_issue(room, {'room_type': item['required_room_type'],
                                         'required_features': item['required_features']}, ()):
                    continue
                item['sessions_per_week'] -= 1
                break
            else:
                if payload.replace_existing:
                    unmatched.append({'type': 'locked_assignment_mismatch', 'schedule_ids': [str(row['id'])],
                                      'detail': 'Locked class has no matching remaining assignment by group, instructor, duration and room rules.'})
    return timed, [item for item in pending.values() if item['sessions_per_week']], unmatched


@router.get('/generation-readiness')
async def generation_readiness(group_id: UUID, _: Admin, connection: DbConnection):
    await ensure_ready(connection)
    tables = await draft_resources(connection)
    group = tables['student_groups'].get(group_id)
    if group is None:
        raise HTTPException(404, 'Student group not found')
    loads = [dict(row) for row in await connection.fetch(
        'SELECT * FROM teaching_loads WHERE group_id=$1 AND is_active', group_id
    )]
    linked_sections = None
    if not await missing_columns(connection, {
        'university_section_groups': ('group_id', 'section_id'),
        'university_sections': ('id', 'code', 'course_id'),
    }):
        linked_sections = await connection.fetch("""
            SELECT s.id, s.code AS section_code, c.code AS course_code
            FROM university_section_groups l JOIN university_sections s ON s.id=l.section_id
            JOIN courses c ON c.id=s.course_id WHERE l.group_id=$1 ORDER BY c.code,s.code
        """, group_id)
    assigned_sections = {row.get('source_section_id') for row in loads}
    rooms = [row for row in tables['rooms'].values()
             if row['is_active'] and row['capacity'] is not None and row['room_type']]
    slots = [row for row in tables['time_slots'].values() if row['is_active'] and row['day_of_week'] <= 6]
    rules = {row['course_id']: row for row in await connection.fetch('SELECT * FROM course_room_rules')}
    blocked = defaultdict(list)
    for row in await connection.fetch("SELECT instructor_id,time_slot_id FROM instructor_availability WHERE status='unavailable'"):
        slot = tables['time_slots'].get(row['time_slot_id'])
        if slot:
            blocked[row['instructor_id']].append(slot)
    issues = []
    if not group['is_active']:
        issues.append({'view': 'groups', 'message': 'Activate this group before scheduling.'})
    if not loads:
        issues.append({'view': 'loads', 'message': 'Add a teaching assignment for this group.'})
    if not any(room['capacity'] >= group['student_count'] for room in rooms):
        issues.append({'view': 'rooms', 'message': f"Configure a room with at least {group['student_count']} seats."})
    if not slots:
        issues.append({'view': 'slots', 'message': 'Add an active teaching time slot.'})
    for load in loads:
        course = tables['courses'].get(load['course_id'])
        instructor = tables['instructors'].get(load['instructor_id'])
        name = course['code'] if course else 'Teaching assignment'
        if not course or not course['is_active']:
            issues.append({'view': 'courses', 'message': f'{name} needs an active course.'})
        if not instructor or not instructor['is_active']:
            issues.append({'view': 'instructors', 'message': f'{name} needs an active instructor.'})
        rule = rules.get(load['course_id'])
        if not any(room['capacity'] >= group['student_count'] and not room_rule_issue(room, rule, {load['delivery_mode']})
                   for room in rooms):
            issues.append({'view': 'rooms', 'message': f'{name} has no room that fits its type, equipment and group size.'})
        duration = load['session_minutes']
        same_duration = [slot for slot in slots if _duration(slot) == duration]
        if not same_duration:
            issues.append({'view': 'slots', 'message': f'{name} needs an active {duration}-minute slot.'})
        elif all(any(_slots_overlap(slot, unavailable) for unavailable in blocked[load['instructor_id']])
                 for slot in same_duration):
            issues.append({'view': 'loads', 'message': f'{name} has no {duration}-minute slot when its instructor is available.'})
    return {
        'linked_sections': len(linked_sections) if linked_sections is not None else None,
        'linked_without_source_load': [dict(row) for row in linked_sections or [] if row['id'] not in assigned_sections],
        'active_assignments': len(loads),
        'requested_classes': sum(load['sessions_per_week'] for load in loads),
        'rooms_with_capacity': sum(room['capacity'] >= group['student_count'] for room in rooms),
        'issues': list({(item['view'], item['message']): item for item in issues}.values()),
    }


async def generation_context(connection, payload):
    tables = await draft_resources(connection)
    availability = await connection.fetch('SELECT * FROM instructor_availability')
    rules = {row['course_id']: dict(row) for row in await connection.fetch('SELECT * FROM course_room_rules')}
    loads = await connection.fetch('SELECT * FROM teaching_loads')
    existing = [dict(row) for row in await connection.fetch('SELECT * FROM schedules ORDER BY id')]
    kept, pending, problems = prepare_generation(payload, tables, rules, loads, existing)
    problems.extend(check_draft(kept, tables, rules, loads, availability, require_nonempty=False))
    return tables, availability, kept, pending, problems


async def solve_generation(tables, availability, keep, pending, prefs, max_seconds):
    if not pending:
        return []
    return await run_in_threadpool(generate_schedule_matrix,
        tables['student_groups'].values(), pending, tables['instructors'].values(),
        tables['rooms'].values(), tables['time_slots'].values(), keep, availability,
        {**prefs.model_dump(mode='json'), '_max_seconds': max_seconds})


@router.post('/generate/check')
async def preflight_generation(payload: PlanningGenerationRequest, _: Admin, connection: DbConnection):
    await ensure_ready(connection)
    _, _, keep, pending, problems = await generation_context(connection, payload)
    affected = {identifier for issue in problems for identifier in issue['schedule_ids']}
    return {'conflicts': problems, 'classes': [row for row in await all_draft(connection) if str(row['id']) in affected],
            'retained_count': len(keep), 'pending_count': sum(item['sessions_per_week'] for item in pending)}


@router.post('/assistant')
async def scheduling_assistant(payload: AssistantRequest, _: Admin, connection: DbConnection):
    await ensure_ready(connection)
    generation = payload.generation
    facts = {
        'mode': ('rebuild' if generation.replace_existing
                 else 'add_missing' if generation.append_missing else 'add_all'),
        'assignment_source': 'saved teaching loads' if generation.assignments is None else 'manual assignments',
        'retained_count': None, 'pending_count': None, 'issues': [],
        'issue_categories': [],
    }
    private_values = []
    try:
        async with connection.transaction(isolation='repeatable_read', readonly=True):
            tables, availability, keep, pending, problems = await generation_context(connection, generation)
            private_values = [row.get('full_name') for row in tables['instructors'].values()]
            prefs, term = await settings(connection)
    except HTTPException as error:
        if error.status_code not in (409, 422):
            raise
        facts.update(status='setup_required', issues=[str(error.detail)],
                     issue_categories=['setup_configuration'])
    else:
        facts.update(
            retained_count=len(keep), pending_count=sum(row['sessions_per_week'] for row in pending),
            preferences={key: value for key, value in prefs.model_dump(mode='json').items()
                         if not key.endswith('_weight')},
            teaching_period=term.model_dump(mode='json'),
        )
        if problems:
            facts.update(status='blocked', issues=list(dict.fromkeys(item['detail'] for item in problems))[:6],
                         issue_categories=sorted({item['type'] for item in problems}))
        elif not pending:
            facts.update(status='up_to_date')
        else:
            try:
                await solve_generation(tables, availability, keep, pending, prefs, max_seconds=2)
            except SchedulingTimeout:
                facts.update(status='inconclusive', issue_categories=['solver_time_limit'])
            except SchedulingError as error:
                facts.update(status='infeasible',
                             issues=list(dict.fromkeys(row['reason'] for row in error.unscheduled))[:6],
                             issue_categories=['no_valid_placement'])
            else:
                facts.update(status='feasible')
    if payload.question:
        try:
            answer = await explain_plan(payload.question, facts, private_values=private_values)
        except AssistantUnavailable as error:
            raise HTTPException(503, detail=str(error)) from None
        answer_source = 'gemini'
    else:
        answer, answer_source = None, 'solver'
    return {**facts, 'answer': answer, 'answer_source': answer_source}


@router.post('/generate', status_code=201)
async def generate(payload: PlanningGenerationRequest, user: Admin, connection: DbConnection):
    await ensure_ready(connection)
    async with connection.transaction():
        tables, availability, keep, pending, problems = await generation_context(connection, payload)
        if problems:
            raise HTTPException(409, detail={'code': 'retained_classes_block_generation',
                'message': 'Retained classes block generation. Review the affected classes before retrying.',
                'conflicts': problems})
        prefs, term = await settings(connection)
        try:
            generated = await solve_generation(tables, availability, keep, pending, prefs, max_seconds=10)
        except SchedulingTimeout as error:
            raise HTTPException(503, detail=jsonable_encoder({'code': 'generation_timeout',
                'message': 'Generation reached its 10 second time limit before finding or ruling out a schedule.',
                'unscheduled': error.unscheduled})) from None
        except SchedulingError as error:
            raise HTTPException(422, detail=jsonable_encoder({'code': 'generation_infeasible',
                'message': 'No complete placement satisfies the current hard rules.', 'unscheduled': error.unscheduled})) from None
        if payload.replace_existing:
            await connection.execute('DELETE FROM schedules WHERE NOT is_locked')
        for row in generated:
            await connection.execute('INSERT INTO schedules(course_id,room_id,instructor_id,group_id,time_slot_id) VALUES($1,$2,$3,$4,$5)', *(row[k] for k in ScheduleDraft.model_fields))
        # Validate retained AND generated rows in the final draft, not against
        # unlocked old rows that replacement has deliberately removed.
        await validate_all(connection, await connection.fetch('SELECT * FROM schedules'))
        rows = await all_draft(connection)
        quality = schedule_quality(rows, prefs.model_dump(mode='json'))
        version = await connection.fetchval("INSERT INTO timetable_versions(kind,created_by,entries,preferences,valid_from,valid_until) VALUES('draft',$1,$2::jsonb,$3::jsonb,$4,$5) RETURNING id", user.id, json.dumps(jsonable_encoder(rows)), prefs.model_dump_json(), term.start, term.end)
        return {'generated_count': len(generated), 'retained_count': len(keep), 'draft_version': version,
                'entries': generated, 'quality': quality, 'hard_conflicts': 0,
                'log': ['Validated hard constraints (0 conflicts)', f'Placed {len(generated)} classes; retained {len(keep)} locked/existing classes', 'Saved draft; official publication unchanged']}
