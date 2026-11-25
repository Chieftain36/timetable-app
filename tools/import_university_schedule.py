"""Explicit local import of reviewed PDF extraction; no university data in source control.
Input JSON is produced by the extraction pass. Page text and a PDF hash are stored.
DATABASE_URL supplies access and SCHEDULE_TARGET_DB selects the intended database.
"""
import asyncio,hashlib,json,os,uuid
from datetime import datetime, time, timedelta
from pathlib import Path
import asyncpg
from models import CourseCreate
NS=uuid.UUID('3927e454-470a-42ee-9c49-c45b4cc0eb4c')
def uid(value):return uuid.uuid5(NS,value)


def source_placement(data, meeting, participant, room):
 start=time.fromisoformat(meeting['time'])
 end=(datetime.combine(datetime(2000,1,1),start)+timedelta(minutes=50)).time()
 return {'course_code':meeting['course_code'],'course_name':data['courses'][meeting['course_code']],
         'section_code':participant['section'],'instructor_name':participant['instructor'],
         'room_name':room,'room_building':room_building(room),'day_of_week':meeting['day'],
         'start_time':start.isoformat(),'end_time':end.isoformat(),'origin':'import'}


def room_building(name):
 return 'Virtual' if name.startswith('VR') else 'Sports' if name.startswith('SH') else name[0]


async def restore_source_snapshots(connection, digest, data, import_id):
 records=await connection.fetch('SELECT id,source_text FROM university_meetings WHERE import_id=$1',import_id)
 originals={row['id']:row['source_text'] for row in records}
 restored=[]
 for block,meeting in enumerate(data['meetings']):
  for index,participant in enumerate(meeting['participants']):
   identifier=uid(f'{digest}:meeting:{block}:{index}')
   if originals.get(identifier)!=meeting['text']:
    raise SystemExit('The original extraction does not match the imported source records.')
   room=meeting['rooms'][index] if len(meeting['rooms'])==len(meeting['participants']) else meeting['rooms'][0]
   restored.append((identifier,json.dumps(source_placement(data,meeting,participant,room),ensure_ascii=False)))
 if len(restored)!=len(originals):
  raise SystemExit('The full original extraction is required to restore snapshots.')
 await connection.executemany("""
  UPDATE university_meetings SET source_placement=$2::jsonb
  WHERE id=$1 AND (source_placement->>'origin') IS DISTINCT FROM 'import'
 """,restored)


async def run():
 source=Path(os.environ['SCHEDULE_PDF']);data=json.loads(Path(os.environ['SCHEDULE_JSON']).read_text(encoding='utf-8'));pages=json.loads(Path(os.environ['SCHEDULE_PAGES_JSON']).read_text(encoding='utf-8'))['pages']
 digest=hashlib.sha256(source.read_bytes()).hexdigest();iid=uid(digest)
 target=os.environ['SCHEDULE_TARGET_DB']
 for code,name in data['courses'].items():
  CourseCreate(code=code,name=name)
 c=await asyncpg.connect(os.environ['DATABASE_URL'])
 try:
  if await c.fetchval('SELECT current_database()') != target:
   raise SystemExit('DATABASE_URL does not point to SCHEDULE_TARGET_DB.')
  summary={'pages':len(pages),'courses':len(data['courses']),'instructors':len(data['instructors']),'rooms':len(data['rooms']),'sections':len({(r['course_code'],s['section']) for r in data['meetings'] for s in r['participants']}),'meetings':sum(len(r['participants']) for r in data['meetings']),'source_blocks':len(data['meetings']),'student_groups_provided':False,'room_capacities_provided':False}
  async with c.transaction():
   await c.execute('SELECT pg_advisory_xact_lock(20261005)')
   existing=await c.fetchval('SELECT id FROM university_imports WHERE source_sha256=$1',digest)
   if existing:
    await restore_source_snapshots(c,digest,data,existing)
    await c.execute('SELECT university_link_composite_rooms()')
    print('Original PDF placements verified; no duplicate rows created.')
    return
   await c.execute('INSERT INTO university_imports(id,source_name,source_sha256,term,page_count,pages,summary) VALUES($1,$2,$3,$4,$5,$6::jsonb,$7::jsonb)',iid,source.name,digest,os.environ.get('SCHEDULE_TERM','2026-2027 1 term'),len(pages),json.dumps(pages,ensure_ascii=False),json.dumps(summary))
   courseids={}
   for code,name in data['courses'].items():
    row=await c.fetchval('SELECT id FROM courses WHERE code=$1',code)
    if row:await c.execute('UPDATE courses SET name=$1 WHERE id=$2',name,row)
    else:row=await c.fetchval('INSERT INTO courses(code,name) VALUES($1,$2) RETURNING id',code,name)
    courseids[code]=row
   teacherids={}
   for name in data['instructors']:
    row=await c.fetchval('SELECT id FROM instructors WHERE full_name=$1 ORDER BY id LIMIT 1',name)
    if row is None:
     user_id=uid('teacher-user:'+name);email='source-'+user_id.hex+'@example.com'
     await c.execute("INSERT INTO users(id,email,password_hash,role) VALUES($1,$2,'!imported-profile-no-login','instructor') ON CONFLICT(id) DO NOTHING",user_id,email)
     row=await c.fetchval("INSERT INTO instructors(user_id,department,full_name) VALUES($1,'Imported schedule',$2) RETURNING id",user_id,name)
    teacherids[name]=row
   roomids={}
   for name in data['rooms']:
    row=await c.fetchval('SELECT id FROM rooms WHERE name=$1 ORDER BY id LIMIT 1',name)
    if row is None:row=await c.fetchval('INSERT INTO rooms(name,building,capacity,is_imported) VALUES($1,$2,NULL,true) RETURNING id',name,room_building(name))
    else:await c.execute('UPDATE rooms SET is_imported=true WHERE id=$1 AND NOT is_imported',row)
    roomids[name]=row
   # Correct the two legacy demonstration aliases from the now-verified INF345 source.
   legacy_teacher=next((p['instructor'] for r in data['meetings'] if r['course_code']=='INF345' for p in r['participants'] if p['section']=='01-N'),None)
   if legacy_teacher:
    await c.execute("UPDATE instructors SET full_name=$1 WHERE user_id IN (SELECT id FROM users WHERE email IN ('inf345-01-n@example.com','inf345-02-p@example.com'))",legacy_teacher)
   for block,r in enumerate(data['meetings']):
    start=r['time'];assert start,'Missing source time'
    hour,minute=map(int,start.split(':'));end=f'{hour+((minute+50)//60):02d}:{(minute+50)%60:02d}'
    sid=await c.fetchval('SELECT id FROM time_slots WHERE day_of_week=$1 AND start_time=$2::time AND end_time=$3::time',r['day'],time.fromisoformat(start),time.fromisoformat(end))
    if sid is None:sid=await c.fetchval('INSERT INTO time_slots(day_of_week,start_time,end_time) VALUES($1,$2::time,$3::time) RETURNING id',r['day'],time.fromisoformat(start),time.fromisoformat(end))
    assert r['unambiguous_rooms']
    for n,part in enumerate(r['participants']):
     section_id=uid(digest+':section:'+r['course_code']+':'+part['section']);cid=courseids[r['course_code']]
     await c.execute('INSERT INTO university_sections(id,import_id,course_id,code) VALUES($1,$2,$3,$4) ON CONFLICT DO NOTHING',section_id,iid,cid,part['section'])
     room=r['rooms'][n] if len(r['rooms'])==len(r['participants']) else r['rooms'][0]
     await c.execute('INSERT INTO university_meetings(id,import_id,section_id,instructor_id,room_id,time_slot_id,source_page,source_block,source_text,source_placement) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10::jsonb)',uid(digest+':meeting:'+str(block)+':'+str(n)),iid,section_id,teacherids[part['instructor']],roomids[room],sid,r['page'],block,r['text'],json.dumps(source_placement(data,r,part,room),ensure_ascii=False))
   await c.execute('SELECT university_link_composite_rooms()')
   actual=await c.fetchval('SELECT count(*) FROM university_meetings WHERE import_id=$1',iid);assert actual==summary['meetings']
  print(json.dumps(summary,ensure_ascii=False));print('Committed complete document import. Original personal timetable and existing student group links preserved.')
 finally:await c.close()
if __name__=='__main__':asyncio.run(run())
