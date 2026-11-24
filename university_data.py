"""Read the complete source schedule without inventing student group membership."""
from uuid import UUID
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
import planning
from database import DbConnection, require_schema

router = APIRouter(prefix='/api/v1/university', tags=['University source data'])

UNIVERSITY_SCHEMA = {
    'university_imports': ('id', 'source_name', 'term', 'summary', 'imported_at'),
    'university_sections': ('id', 'import_id', 'course_id', 'code'),
    'university_meetings': ('id', 'import_id', 'section_id', 'instructor_id', 'room_id',
                            'time_slot_id', 'source_block', 'source_page'),
    'university_section_groups': ('section_id', 'group_id'),
    'courses': ('id', 'code', 'name'),
    'student_groups': ('id', 'name', 'academic_year', 'student_count', 'is_active'),
    'instructors': ('id', 'user_id', 'full_name'),
    'users': ('id', 'email'),
    'rooms': ('id', 'name', 'building', 'capacity', 'room_type'),
    'time_slots': ('id', 'day_of_week', 'start_time', 'end_time'),
}


async def ensure_ready(connection):
    await require_schema(connection, UNIVERSITY_SCHEMA, 'University data', 'Check migrations/007_instructor_names.sql and 008_university_import.sql.')


async def latest(c):
    await ensure_ready(c)
    row = await c.fetchrow('SELECT * FROM university_imports ORDER BY imported_at DESC LIMIT 1')
    if not row:
        raise HTTPException(404, 'No imported university document.')
    return row

async def timetable(c, filters=None):
    imported=await latest(c)
    rows=[dict(r) for r in await c.fetch('''SELECT m.id,m.section_id AS group_id,m.section_id,
      s.course_id,m.instructor_id,m.room_id,m.time_slot_id,i.imported_at AS created_at,false AS is_locked,
      c.code AS course_code,c.name AS course_name,s.code AS section_code,
      c.code||' ['||s.code||']' AS group_name,NULL::integer AS student_count,
      r.name AS room_name,r.building AS room_building,u.email AS instructor_email,
      p.full_name AS instructor_name,t.day_of_week,t.start_time,t.end_time,m.source_page,m.source_block,
      COALESCE((SELECT array_agg(g.group_id::text) FROM university_section_groups g
                JOIN student_groups sg ON sg.id=g.group_id AND sg.is_active
                WHERE g.section_id=s.id),'{}') AS mapped_group_ids
      FROM university_meetings m JOIN university_imports i ON i.id=m.import_id
      JOIN university_sections s ON s.id=m.section_id JOIN courses c ON c.id=s.course_id
      JOIN instructors p ON p.id=m.instructor_id JOIN users u ON u.id=p.user_id
      JOIN rooms r ON r.id=m.room_id JOIN time_slots t ON t.id=m.time_slot_id
      WHERE m.import_id=$1 ORDER BY t.day_of_week,t.start_time,c.code,s.code''',imported['id'])]
    if filters:
        for field in ['room_id','instructor_id','course_id']:
            value=getattr(filters,field,None)
            if value:rows=[r for r in rows if str(r[field])==str(value)]
        if getattr(filters,'group_id',None):rows=[r for r in rows if str(filters.group_id) in r['mapped_group_ids']]
        if getattr(filters,'q',None):rows=[r for r in rows if filters.q.casefold() in ' '.join(str(r.get(f,'')) for f in ['course_code','course_name','instructor_name','section_code','room_name']).casefold()]
    return rows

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
    return {'source_name':source['source_name'],'term':source['term'],'summary':summary,'sections':sections,
            'meetings':await timetable(connection),'groups':[dict(r) for r in await connection.fetch('SELECT id,name,academic_year,student_count FROM student_groups WHERE is_active ORDER BY name,academic_year')],
            'rooms':[dict(r) for r in await connection.fetch('SELECT id,name,building,capacity,room_type FROM rooms WHERE id IN (SELECT room_id FROM university_meetings WHERE import_id=$1) ORDER BY name',source['id'])]}

class GroupLink(BaseModel):
    group_id:UUID

@router.put('/sections/{section_id}/group')
async def map_group(section_id:UUID,payload:GroupLink,_:planning.Admin,connection:DbConnection):
    await ensure_ready(connection)
    if not await connection.fetchval('SELECT 1 FROM university_sections WHERE id=$1',section_id):raise HTTPException(404,'Section not found')
    if not await connection.fetchval('SELECT 1 FROM student_groups WHERE id=$1 AND is_active',payload.group_id):raise HTTPException(422,'Choose an active student group')
    await connection.execute('INSERT INTO university_section_groups(section_id,group_id) VALUES($1,$2) ON CONFLICT DO NOTHING',section_id,payload.group_id)
    return {'section_id':section_id,'group_id':payload.group_id}

class SectionLoad(BaseModel):
    group_id: UUID
    instructor_id: UUID

@router.post('/sections/{section_id}/teaching-load', status_code=201)
async def section_load(section_id:UUID,payload:SectionLoad,user:planning.Admin,connection:DbConnection):
    await ensure_ready(connection)
    await planning.ensure_ready(connection)
    section=await connection.fetchrow('SELECT * FROM university_sections WHERE id=$1',section_id)
    if not section:raise HTTPException(404,'Section not found')
    entries=await connection.fetch('SELECT m.*,t.start_time,t.end_time FROM university_meetings m JOIN time_slots t ON t.id=m.time_slot_id WHERE m.section_id=$1 AND m.instructor_id=$2',section_id,payload.instructor_id)
    if not entries:raise HTTPException(422,'Choose a teacher assigned to this section in the document')
    if not await connection.fetchval('SELECT 1 FROM student_groups WHERE id=$1 AND is_active',payload.group_id):raise HTTPException(422,'Choose an active real student group')
    durations={(e['end_time'].hour*60+e['end_time'].minute)-(e['start_time'].hour*60+e['start_time'].minute) for e in entries}
    if len(durations)!=1 or len(entries)>14:raise HTTPException(422,'Review section duration and frequency before creating its teaching load')
    from models import TeachingLoadCreate
    from main import create_teaching_load
    model=TeachingLoadCreate(course_id=section['course_id'],group_id=payload.group_id,instructor_id=payload.instructor_id,sessions_per_week=len(entries),session_minutes=durations.pop(),delivery_mode='lecture' if section['code'].endswith('-N') else 'lab' if section['code'].endswith('-L') else 'practice')
    result=await create_teaching_load(model,user,connection)
    await connection.execute('INSERT INTO university_section_groups(section_id,group_id) VALUES($1,$2) ON CONFLICT DO NOTHING',section_id,payload.group_id)
    return result
