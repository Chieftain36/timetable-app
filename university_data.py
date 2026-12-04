"""Read the complete source schedule without inventing student group membership."""
from collections import defaultdict
from uuid import UUID
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict
import planning
from database import DbConnection, missing_columns, require_schema
from scheduler import _duration

router = APIRouter(prefix='/api/v1/university', tags=['University source data'])

UNIVERSITY_SCHEMA = {
    'university_imports': ('id', 'source_name', 'term', 'summary', 'imported_at'),
    'university_sections': ('id', 'import_id', 'course_id', 'code'),
    'university_meetings': ('id', 'import_id', 'section_id', 'instructor_id', 'room_id',
                            'time_slot_id', 'source_block', 'source_page', 'source_placement'),
    'university_section_groups': ('section_id', 'group_id'),
    'teaching_loads': ('id', 'group_id', 'instructor_id', 'is_active'),
    'courses': ('id', 'code', 'name'),
    'student_groups': ('id', 'name', 'academic_year', 'student_count', 'is_active'),
    'instructors': ('id', 'user_id', 'full_name'),
    'users': ('id', 'email'),
    'rooms': ('id', 'name', 'building', 'capacity', 'room_type'),
    'time_slots': ('id', 'day_of_week', 'start_time', 'end_time'),
}


async def ensure_ready(connection):
    await require_schema(connection, UNIVERSITY_SCHEMA, 'University data', 'Check migrations 007, 008 and 011.')


async def latest(c):
    await ensure_ready(c)
    row = await c.fetchrow('SELECT * FROM university_imports ORDER BY imported_at DESC LIMIT 1')
    if not row:
        raise HTTPException(404, 'No imported university document.')
    return row


async def attach_section_codes(connection, rows):
    """Resolve visible lesson labels from verified section-to-cohort links."""
    unresolved = [row for row in rows if not row.get('section_code')]
    if not unresolved or await missing_columns(connection, {
        'university_section_groups': ('section_id', 'group_id'),
        'university_sections': ('id', 'course_id', 'code'),
        'university_meetings': ('section_id', 'instructor_id', 'source_placement'),
    }):
        return rows

    groups = {UUID(str(row['group_id'])) for row in unresolved}
    courses = {UUID(str(row['course_id'])) for row in unresolved}
    meetings = defaultdict(list)
    for row in await connection.fetch('''
        SELECT l.group_id, s.course_id, s.code, m.instructor_id,
               (m.source_placement->>'day_of_week')::integer AS weekday,
               m.source_placement->>'start_time' AS start_time,
               m.source_placement->>'room_name' AS room_name
        FROM university_section_groups l
        JOIN university_sections s ON s.id=l.section_id
        JOIN university_meetings m ON m.section_id=s.id
        WHERE l.group_id=ANY($1::uuid[]) AND s.course_id=ANY($2::uuid[])
    ''', list(groups), list(courses)):
        meetings[str(row['group_id']), str(row['course_id'])].append(row)
    if not meetings:
        return rows

    assignments = defaultdict(set)
    for row in await connection.fetch('''
        SELECT l.group_id, l.course_id, l.instructor_id, s.code
        FROM teaching_loads l JOIN university_sections s ON s.id=(to_jsonb(l)->>'source_section_id')::uuid
        WHERE l.is_active AND l.group_id=ANY($1::uuid[]) AND l.course_id=ANY($2::uuid[])
    ''', list(groups), list(courses)):
        assignments[str(row['group_id']), str(row['course_id']), str(row['instructor_id'])].add(row['code'])

    for row in unresolved:
        group, course, instructor = (str(row[key]) for key in ('group_id', 'course_id', 'instructor_id'))
        candidates = meetings[group, course]
        assigned = assignments[group, course, instructor] & {item['code'] for item in candidates}
        if assigned:
            candidates = [item for item in candidates if item['code'] in assigned]
        taught = [item for item in candidates if str(item['instructor_id']) == instructor]
        time_matches = [item for item in (taught or candidates) if item['weekday'] == row['day_of_week']
                        and str(item['start_time'])[:5] == str(row['start_time'])[:5]]
        room_matches = [item for item in time_matches if item['room_name'] == row['room_name']]
        codes = {item['code'] for item in (room_matches or time_matches or taught)}
        if len(assigned) == 1:
            codes = assigned
        if len(codes) == 1:
            row['section_code'] = next(iter(codes))
    return rows


async def source_terms(connection):
    imported = await latest(connection)
    return [row['term'] for row in await connection.fetch(
        """SELECT DISTINCT COALESCE(source_placement->>'source_term', $2) AS term
           FROM university_meetings WHERE import_id=$1 ORDER BY term DESC""",
        imported['id'], imported['term'],
    )]


async def timetable(c, filters=None):
    imported=await latest(c)
    source_term = getattr(filters, 'source_term', None)
    rows=[dict(r) for r in await c.fetch('''SELECT m.id,m.section_id AS group_id,m.section_id,
      s.course_id,m.instructor_id,m.room_id,m.time_slot_id,i.imported_at AS created_at,false AS is_locked,
      c.code AS course_code,c.name AS course_name,s.code AS section_code,
      c.code||' ['||s.code||']' AS group_name,NULL::integer AS student_count,
      r.name AS room_name,r.building AS room_building,u.email AS instructor_email,
      p.full_name AS instructor_name,t.day_of_week,t.start_time,t.end_time,m.source_page,m.source_block,
      i.source_name AS source_document,i.term AS source_term,m.source_page AS source_original_page,
      m.source_placement,
      COALESCE((SELECT array_agg(g.group_id::text) FROM university_section_groups g
                JOIN student_groups sg ON sg.id=g.group_id AND sg.is_active
                WHERE g.section_id=s.id),'{}') AS mapped_group_ids
      FROM university_meetings m JOIN university_imports i ON i.id=m.import_id
      JOIN university_sections s ON s.id=m.section_id JOIN courses c ON c.id=s.course_id
      JOIN instructors p ON p.id=m.instructor_id JOIN users u ON u.id=p.user_id
      JOIN rooms r ON r.id=m.room_id JOIN time_slots t ON t.id=m.time_slot_id
      WHERE m.import_id=$1 AND ($2::text IS NULL OR COALESCE(m.source_placement->>'source_term',i.term)=$2)
      ORDER BY t.day_of_week,t.start_time,c.code,s.code''',imported['id'],source_term)]
    if source_term is not None and not rows:
        raise HTTPException(422, 'Choose a semester from the imported timetable.')
    for row in rows:
        snapshot = planning.decode(row.pop('source_placement')) or {}
        row.update(snapshot)
        row['group_name'] = f"{row['course_code']} [{row['section_code']}]"
    rows.sort(key=lambda row: (row['day_of_week'], str(row['start_time']), row['course_code'], row['section_code']))
    if filters:
        for field in ['room_id','instructor_id','course_id']:
            value=getattr(filters,field,None)
            if value:rows=[r for r in rows if str(r[field])==str(value)]
        if getattr(filters,'group_id',None):rows=[r for r in rows if str(filters.group_id) in r['mapped_group_ids']]
        if getattr(filters,'q',None):rows=[r for r in rows if filters.q.casefold() in ' '.join(str(r.get(f,'')) for f in ['course_code','course_name','instructor_name','section_code','room_name']).casefold()]
    return rows


SHARED_MEETINGS = """
    SELECT section_id, source_block, time_slot_id, room_id
    FROM university_meetings
    WHERE {scope}
    GROUP BY section_id, source_block, time_slot_id, room_id
    HAVING count(DISTINCT instructor_id)>1
"""


@router.get('/catalog')
async def catalog(_:planning.Admin,connection:DbConnection):
    source=await latest(connection)
    summary=planning.decode(source['summary'])
    sections=[dict(r) for r in await connection.fetch('''SELECT s.id,s.code,s.course_id,c.code AS course_code,c.name AS course_name,
      count(DISTINCT m.id) AS sessions_per_week,array_agg(DISTINCT m.instructor_id::text) AS instructor_ids,
      array_agg(DISTINCT p.full_name) AS instructor_names,
      COALESCE((SELECT array_agg(g.group_id::text) FROM university_section_groups g WHERE g.section_id=s.id),'{}') AS group_ids
      FROM university_sections s JOIN courses c ON c.id=s.course_id
      JOIN university_meetings m ON m.section_id=s.id JOIN instructors p ON p.id=m.instructor_id
      WHERE s.import_id=$1 GROUP BY s.id,c.id ORDER BY c.code,s.code''',source['id'])]
    teachers = await connection.fetch("""
        SELECT m.section_id, m.instructor_id, count(*) AS sessions,
               sum(extract(epoch FROM (t.end_time-t.start_time)))/60 AS minutes
        FROM university_meetings m JOIN time_slots t ON t.id=m.time_slot_id
        WHERE m.import_id=$1 GROUP BY m.section_id, m.instructor_id
        ORDER BY m.section_id, m.instructor_id
    """, source['id'])
    by_section = {section['id']: section for section in sections}
    for section in sections:
        section['teachers'] = []
        section['loads'] = []
        section['shared_meetings'] = 0
    for teacher in teachers:
        by_section[teacher['section_id']]['teachers'].append(dict(teacher))
    for shared in await connection.fetch(SHARED_MEETINGS.format(scope='import_id=$1'), source['id']):
        by_section[shared['section_id']]['shared_meetings'] += 1
    for load in await connection.fetch("""
        SELECT l.id, l.instructor_id, l.group_id, l.is_active, g.name AS group_name, g.academic_year,
               s.id AS section_id
        FROM teaching_loads l JOIN university_sections s ON s.id=(to_jsonb(l)->>'source_section_id')::uuid
        JOIN student_groups g ON g.id=l.group_id WHERE s.import_id=$1
        ORDER BY g.name, g.academic_year, l.instructor_id
    """, source['id']):
        by_section[load['section_id']]['loads'].append(dict(load))
    meetings = await timetable(connection)
    return {'source_name':source['source_name'],'term':source['term'],'summary':summary,'sections':sections,
            'snapshot_needs_verification': any(row.get('origin') != 'import' for row in meetings),
            'meetings':meetings,'groups':[dict(r) for r in await connection.fetch('SELECT id,name,academic_year,student_count FROM student_groups WHERE is_active ORDER BY name,academic_year')],
            'rooms':[dict(r) for r in await connection.fetch('SELECT id,name,building,capacity,room_type FROM rooms WHERE id IN (SELECT room_id FROM university_meetings WHERE import_id=$1) ORDER BY name',source['id'])]}

class GroupLink(BaseModel):
    model_config = ConfigDict(extra='forbid')
    group_id:UUID

@router.put('/sections/{section_id}/group')
async def map_group(section_id:UUID,payload:GroupLink,_:planning.Admin,connection:DbConnection):
    await ensure_ready(connection)
    if not await connection.fetchval('SELECT 1 FROM university_sections WHERE id=$1',section_id):raise HTTPException(404,'Section not found')
    if not await connection.fetchval('SELECT 1 FROM student_groups WHERE id=$1 AND is_active',payload.group_id):raise HTTPException(422,'Choose an active student group')
    await connection.execute('INSERT INTO university_section_groups(section_id,group_id) VALUES($1,$2) ON CONFLICT DO NOTHING',section_id,payload.group_id)
    return {'section_id':section_id,'group_id':payload.group_id}

async def require_load_sources(connection):
    await require_schema(connection, {'teaching_loads': ('source_section_id',)}, 'Section teaching loads',
                         'Apply migrations/010_section_load_sources.sql to a backed-up database.')


@router.delete('/sections/{section_id}/group/{group_id}', status_code=204)
async def unlink_group(section_id: UUID, group_id: UUID, _: planning.Admin, connection: DbConnection):
    await ensure_ready(connection)
    await require_load_sources(connection)
    await connection.execute('DELETE FROM teaching_loads WHERE source_section_id=$1 AND group_id=$2', section_id, group_id)
    await connection.execute('DELETE FROM university_section_groups WHERE section_id=$1 AND group_id=$2', section_id, group_id)


class SectionLoad(GroupLink):
    instructor_id: UUID | None = None

@router.post('/sections/{section_id}/teaching-load', status_code=201)
async def section_load(section_id:UUID,payload:SectionLoad,_:planning.Admin,connection:DbConnection):
    await ensure_ready(connection)
    await planning.ensure_ready(connection)
    await require_load_sources(connection)
    section=await connection.fetchrow('SELECT * FROM university_sections WHERE id=$1',section_id)
    if not section:raise HTTPException(404,'Section not found')
    if await connection.fetchrow(SHARED_MEETINGS.format(scope='section_id=$1') + ' LIMIT 1', section_id):
        raise HTTPException(422, 'This section contains a shared class with multiple instructors in the same room. Review it before importing loads.')
    entries = await connection.fetch('''
        SELECT m.instructor_id,t.start_time,t.end_time FROM university_meetings m
        JOIN time_slots t ON t.id=m.time_slot_id
        WHERE m.section_id=$1 AND ($2::uuid IS NULL OR m.instructor_id=$2)
        ORDER BY m.instructor_id,m.id
    ''', section_id, payload.instructor_id)
    if not entries:raise HTTPException(422,'Choose a teacher assigned to this section in the document')
    if not await connection.fetchval('SELECT 1 FROM student_groups WHERE id=$1 AND is_active',payload.group_id):raise HTTPException(422,'Choose an active real student group')
    from models import TeachingLoadCreate
    from main import save_teaching_load
    teacher_durations = defaultdict(list)
    for entry in entries:
        teacher_durations[entry['instructor_id']].append(_duration(entry))
    mode = 'lecture' if section['code'].endswith('-N') else 'lab' if section['code'].endswith('-L') else 'practice'
    results = []
    for instructor_id, durations in teacher_durations.items():
        minutes = durations[0]
        if not minutes.is_integer() or len(set(durations)) != 1 or len(durations) > 14:
            raise HTTPException(422, 'Review the duration and frequency for each instructor in this section.')
        existing = await connection.fetchrow(
            'SELECT * FROM teaching_loads WHERE source_section_id=$1 AND group_id=$2 AND instructor_id=$3',
            section_id, payload.group_id, instructor_id,
        )
        if existing and payload.instructor_id is None:
            # Bulk retry can fill in a missing instructor without duplicating the others.
            if not existing['is_active']:
                raise HTTPException(409, 'An existing source load is inactive. Enable or remove it before adding the section.')
            results.append(dict(existing))
            continue
        model = TeachingLoadCreate(course_id=section['course_id'],group_id=payload.group_id,
            instructor_id=instructor_id,sessions_per_week=len(durations),session_minutes=int(minutes),delivery_mode=mode)
        results.append(await save_teaching_load(connection, model, section_id))
    await connection.execute('INSERT INTO university_section_groups(section_id,group_id) VALUES($1,$2) ON CONFLICT DO NOTHING',section_id,payload.group_id)
    return results[0] if payload.instructor_id else {'loads': results}
