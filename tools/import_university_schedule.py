"""Explicit local import of reviewed PDF extraction; no university data in source control.
Input JSON is produced by the extraction pass. Page text and a PDF hash are stored.
DATABASE_URL supplies access and SCHEDULE_TARGET_DB selects the intended database.
"""
import argparse,asyncio,hashlib,json,os,re,uuid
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
 return 'Virtual' if name.startswith('VR') else 'Sports' if name.startswith(('SH','SL')) else name[0]


async def restore_source_snapshots(connection, digest, data, import_id):
 records=await connection.fetch('''
  SELECT id,source_text,source_block,source_placement->>'participant_index' AS participant_index
  FROM university_meetings
  WHERE import_id=$1 AND NOT COALESCE(source_placement ? 'source_document', false)
 ''',import_id)
 originals = {
  uid(f"{digest}:meeting:{row['source_block']}:{row['participant_index']}") if row['participant_index'] is not None
  else row['id']: row for row in records
 }
 restored=[]
 for block,meeting in enumerate(data['meetings']):
  for index,participant in enumerate(meeting['participants']):
   identifier=uid(f'{digest}:meeting:{block}:{index}')
   original = originals.get(identifier)
   if not original or original['source_text']!=meeting['text']:
    raise SystemExit('The original extraction does not match the imported source records.')
   room=meeting['rooms'][index] if len(meeting['rooms'])==len(meeting['participants']) else meeting['rooms'][0]
   snapshot = source_placement(data,meeting,participant,room)
   if original['participant_index'] is not None:
    snapshot['participant_index'] = index
   restored.append((original['id'],json.dumps(snapshot,ensure_ascii=False)))
 if len(restored)!=len(originals):
  raise SystemExit('The full original extraction is required to restore snapshots.')
 await connection.executemany("""
  UPDATE university_meetings SET source_placement=$2::jsonb
  WHERE id=$1 AND (source_placement->>'origin') IS DISTINCT FROM 'import'
 """,restored)


async def resolve_catalog(c, data, preserve_course_names):
 courseids={}
 for code,name in data['courses'].items():
  row=await c.fetchval('SELECT id FROM courses WHERE code=$1',code)
  if row is None:row=await c.fetchval('INSERT INTO courses(code,name) VALUES($1,$2) RETURNING id',code,name)
  if not preserve_course_names:
   await c.execute('UPDATE courses SET name=$1 WHERE id=$2 AND name IS DISTINCT FROM $1',name,row)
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
 return courseids, teacherids, roomids


async def resolve_slot(c, meeting, active):
 start=time.fromisoformat(meeting['time'])
 end=(datetime.combine(datetime(2000,1,1),start)+timedelta(minutes=50)).time()
 day=meeting['day']
 sid=await c.fetchval('SELECT id FROM time_slots WHERE day_of_week=$1 AND start_time=$2 AND end_time=$3',day,start,end)
 if sid is None:
  sid=await c.fetchval('INSERT INTO time_slots(day_of_week,start_time,end_time,is_active) VALUES($1,$2,$3,$4) RETURNING id',day,start,end,active)
 return sid


async def insert_records(c, data, digest, iid, *, supplement=None, page_offset=0, block_offset=0):
 courseids, teacherids, roomids=await resolve_catalog(c,data,preserve_course_names=bool(supplement))
 # Correct the two legacy demonstration aliases from the now-verified INF345 source.
 legacy_teacher=next((p['instructor'] for r in data['meetings'] if r['course_code']=='INF345' for p in r['participants'] if p['section']=='01-N'),None)
 if legacy_teacher and not supplement:
  await c.execute("UPDATE instructors SET full_name=$1 WHERE user_id IN (SELECT id FROM users WHERE email IN ('inf345-01-n@example.com','inf345-02-p@example.com'))",legacy_teacher)
 for block,r in enumerate(data['meetings']):
  sid=await resolve_slot(c,r,active=not supplement)
  assert r['unambiguous_rooms']
  for n,part in enumerate(r['participants']):
   section_id=uid(digest+':section:'+r['course_code']+':'+part['section']);cid=courseids[r['course_code']]
   await c.execute('INSERT INTO university_sections(id,import_id,course_id,code) VALUES($1,$2,$3,$4) ON CONFLICT DO NOTHING',section_id,iid,cid,part['section'])
   room=r['rooms'][n] if len(r['rooms'])==len(r['participants']) else r['rooms'][0]
   snapshot=source_placement(data,r,part,room)
   if supplement:
    snapshot.update(source_document=supplement['name'],source_term=supplement['term'],source_original_page=r['page'])
   await c.execute('INSERT INTO university_meetings(id,import_id,section_id,instructor_id,room_id,time_slot_id,source_page,source_block,source_text,source_placement) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10::jsonb)',uid(digest+':meeting:'+str(block)+':'+str(n)),iid,section_id,teacherids[part['instructor']],roomids[room],sid,page_offset+r['page'],block_offset+block,r['text'],json.dumps(snapshot,ensure_ascii=False))


async def run():
 source=Path(os.environ['SCHEDULE_PDF']);data=json.loads(Path(os.environ['SCHEDULE_JSON']).read_text(encoding='utf-8'));pages=json.loads(Path(os.environ['SCHEDULE_PAGES_JSON']).read_text(encoding='utf-8'))['pages']
 digest=hashlib.sha256(source.read_bytes()).hexdigest();iid=uid(digest)
 target=os.environ['SCHEDULE_TARGET_DB']
 if data['issues'] or any(not meeting['unambiguous_rooms'] for meeting in data['meetings']):
  raise SystemExit('Review ambiguous records before importing a full schedule.')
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
   await insert_records(c, data, digest, iid)
   await c.execute('SELECT university_link_composite_rooms()')
   actual=await c.fetchval('SELECT count(*) FROM university_meetings WHERE import_id=$1',iid);assert actual==summary['meetings']
  print(json.dumps(summary,ensure_ascii=False));print('Committed complete document import. Original personal timetable and existing student group links preserved.')
 finally:await c.close()
def selected_records(data, known_codes):
    meetings = [meeting for meeting in data['meetings'] if meeting['course_code'] not in known_codes]
    codes = {meeting['course_code'] for meeting in meetings}
    return {
        'meetings': meetings,
        'courses': {code: name for code, name in data['courses'].items() if code in codes},
        'instructors': sorted({p['instructor'] for meeting in meetings for p in meeting['participants']}),
        'rooms': sorted({room for meeting in meetings for room in meeting['rooms']}),
    }


def read_supplement(pdf, extraction_root):
    match = re.fullmatch(r'Schedule(\d+)(?:-\d+)?\.pdf', pdf.name, re.IGNORECASE)
    if not match:
        raise SystemExit(f'Use a numbered Schedule PDF: {pdf.name}')
    directory = extraction_root / pdf.stem
    data = json.loads((directory / 'normalized-v3.json').read_text(encoding='utf-8'))
    pages = json.loads((directory / 'parsed-v2.json').read_text(encoding='utf-8'))['pages']
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    if data.get('source_sha256') != digest or not data['meetings'] or any(
        not participant['instructor'] for meeting in data['meetings'] for participant in meeting['participants']
    ):
        raise SystemExit(f'{pdf.name} needs a verified full extraction including instructor names.')
    return {'name': pdf.name, 'rank': int(match[1]), 'sha256': digest, 'term': data['term']}, data, pages


def source_participants(data):
    for block, meeting in enumerate(data['meetings']):
        for index, participant in enumerate(meeting['participants']):
            yield block, index, meeting, participant


async def reconcile_original(c, base, extraction_root, legacy_path):
    """Reassign old joined blocks using the verified order of every PDF participant."""
    digest, iid = base['source_sha256'], base['id']
    original_path = extraction_root / Path(base['source_name']).stem / 'normalized-v3.json'
    data = json.loads(original_path.read_text(encoding='utf-8'))
    legacy = json.loads(legacy_path.read_text(encoding='utf-8'))
    if data.get('source_sha256') != digest or data['issues']:
        raise SystemExit('The original PDF needs a verified extraction before reconciliation.')
    if await c.fetchval('SELECT count(*) FROM university_meetings WHERE import_id=$1', iid) != sum(
        len(meeting['participants']) for meeting in legacy['meetings']
    ):
        raise SystemExit('The imported original has changed since its legacy extraction.')
    await restore_source_snapshots(c,digest,legacy,iid)
    for code, title in data['courses'].items():
        CourseCreate(code=code, name=title)
    courseids, _, roomids = await resolve_catalog(c,dict(data,instructors=[]),preserve_course_names=True)
    updates = []
    sections = {}
    for old, new in zip(source_participants(legacy), source_participants(data), strict=True):
        old_block, old_index, old_meeting, old_participant = old
        block, index, meeting, participant = new
        if old_participant != participant or old_meeting['day'] != meeting['day']:
            raise SystemExit('The corrected extraction changed participant order. Review the original before applying changes.')
        course = meeting['course_code']
        key = (course, participant['section'])
        if key not in sections:
            identifier = uid(f'{digest}:section:{key[0]}:{key[1]}')
            await c.execute('INSERT INTO university_sections(id,import_id,course_id,code) VALUES($1,$2,$3,$4) ON CONFLICT DO NOTHING',
                            identifier, iid, courseids[course], key[1])
            sections[key] = identifier
        room = meeting['rooms'][index] if len(meeting['rooms']) == len(meeting['participants']) else meeting['rooms'][0]
        slot = await resolve_slot(c, meeting, active=False)
        placement = dict(source_placement(data,meeting,participant,room),participant_index=index)
        updates.append((uid(f'{digest}:meeting:{old_block}:{old_index}'), sections[key], roomids[room],
                        slot, meeting['page'], block, meeting['text'], json.dumps(placement,ensure_ascii=False)))
    await c.executemany("""
        UPDATE university_meetings SET section_id=$2,room_id=$3,time_slot_id=$4,
            source_page=$5,source_block=$6,source_text=$7,source_placement=$8::jsonb WHERE id=$1
    """, updates)
    if await c.fetchval("""
        SELECT EXISTS(SELECT 1 FROM university_sections s WHERE s.import_id=$1
          AND NOT EXISTS(SELECT 1 FROM university_meetings m WHERE m.section_id=s.id)
          AND (EXISTS(SELECT 1 FROM university_section_groups g WHERE g.section_id=s.id)
            OR EXISTS(SELECT 1 FROM teaching_loads l WHERE l.source_section_id=s.id)))
    """, iid):
        raise SystemExit('Reconciliation would leave a linked section without meetings.')
    print(f'Original reconciled: {len(data["courses"])} courses and {len(updates)} meetings.')


async def append_supplements(pdfs, extraction_root, legacy_extraction=None):
    documents = sorted((read_supplement(pdf, extraction_root) for pdf in pdfs), key=lambda item: item[0]['rank'])
    if len({document[0]['rank'] for document in documents}) != len(documents):
        raise SystemExit('Provide one PDF per schedule number.')
    base_digest = hashlib.sha256(Path(os.environ['SCHEDULE_PDF']).read_bytes()).hexdigest()
    target = os.environ['SCHEDULE_TARGET_DB']
    c = await asyncpg.connect(os.environ['DATABASE_URL'])
    try:
        if await c.fetchval('SELECT current_database()') != target:
            raise SystemExit('DATABASE_URL does not point to SCHEDULE_TARGET_DB.')
        async with c.transaction():
            await c.execute('SELECT pg_advisory_xact_lock(20261005)')
            base = await c.fetchrow('SELECT * FROM university_imports ORDER BY imported_at DESC LIMIT 1')
            if not base or base['source_sha256'] != base_digest:
                raise SystemExit('SCHEDULE_PDF must match the active original university import.')
            iid = base['id']
            summary, all_pages = json.loads(base['summary']), json.loads(base['pages'])
            reconciled = legacy_extraction and not summary.get('original_reconciled')
            if reconciled:
                await reconcile_original(c, base, extraction_root, legacy_extraction)
                summary['original_reconciled'] = True
            known = {row['code'] for row in await c.fetch('''
                SELECT DISTINCT COALESCE(m.source_placement->>'course_code', c.code) AS code
                FROM university_meetings m JOIN university_sections s ON s.id=m.section_id
                JOIN courses c ON c.id=s.course_id
                WHERE m.import_id=$1
            ''', iid)}
            supplements = summary.setdefault('supplements', [])
            saved_digests = {entry['sha256'] for entry in supplements}
            last_rank = max((entry['rank'] for entry in supplements), default=0)
            block_offset = await c.fetchval('SELECT COALESCE(max(source_block)+1,0) FROM university_meetings WHERE import_id=$1', iid)
            for source, data, pages in documents:
                if source['sha256'] in saved_digests:
                    print(f"{source['name']}: already imported.")
                    continue
                if source['rank'] <= last_rank:
                    raise SystemExit('A higher-priority supplement cannot be added after lower-priority files are committed.')
                selected = selected_records(data, known)
                ambiguous = {meeting['course_code'] for meeting in selected['meetings'] if not meeting['unambiguous_rooms']}
                if ambiguous:
                    raise SystemExit(f"{source['name']}: review room assignments for {', '.join(sorted(ambiguous))}.")
                for code, title in selected['courses'].items():
                    CourseCreate(code=code, name=title)
                await insert_records(c, selected, source['sha256'], iid, supplement=source,
                                     page_offset=len(all_pages), block_offset=block_offset)
                all_pages.extend(pages)
                known.update(selected['courses'])
                block_offset += len(selected['meetings'])
                last_rank = source['rank']
                entry = dict(source, pages=len(pages), courses=len(selected['courses']),
                             skipped_courses=len(data['courses']) - len(selected['courses']),
                             meetings=sum(len(meeting['participants']) for meeting in selected['meetings']))
                supplements.append(entry)
                print(json.dumps(entry, ensure_ascii=False))
            if not reconciled and len(supplements) == len(saved_digests):
                return
            await c.execute('SELECT university_link_composite_rooms()')
            totals = await c.fetchrow('''
                SELECT count(*) AS meetings, count(DISTINCT COALESCE(m.source_placement->>'course_code', c.code)) AS courses,
                       count(DISTINCT m.section_id) AS sections, count(DISTINCT m.room_id) AS rooms,
                       count(DISTINCT COALESCE(m.source_placement->>'instructor_name', i.full_name)) AS instructors,
                       count(DISTINCT m.source_block) AS source_blocks
                FROM university_meetings m JOIN university_sections s ON s.id=m.section_id
                JOIN courses c ON c.id=s.course_id JOIN instructors i ON i.id=m.instructor_id
                WHERE m.import_id=$1
            ''', iid)
            summary.update(dict(totals), pages=len(all_pages))
            await c.execute('UPDATE university_imports SET page_count=$2,pages=$3::jsonb,summary=$4::jsonb WHERE id=$1',
                            iid, len(all_pages), json.dumps(all_pages, ensure_ascii=False), json.dumps(summary, ensure_ascii=False))
        print(json.dumps({key: summary[key] for key in ('pages','courses','sections','instructors','rooms','meetings')}, ensure_ascii=False))
    finally:
        await c.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--append', nargs='+', type=Path, metavar='PDF')
    parser.add_argument('--extractions', type=Path, default=Path('test-results/schedule-supplements'))
    parser.add_argument('--reconcile-original', type=Path, metavar='LEGACY_JSON')
    args = parser.parse_args()
    if args.reconcile_original and not args.append:
        parser.error('--reconcile-original is used with --append.')
    asyncio.run(append_supplements(args.append, args.extractions, args.reconcile_original) if args.append else run())
