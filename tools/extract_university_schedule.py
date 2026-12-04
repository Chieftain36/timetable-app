"""Extract the six-column SDU PDF format to private review files.
Run with SCHEDULE_PDF and optional SCHEDULE_OUTPUT. Requires pdfplumber and pypdf.
No import occurs here; output remains under ignored test-results by default.
"""
import pdfplumber,re,json,collections,bisect,os,hashlib
from pypdf import PdfReader
from pathlib import Path
source=Path(os.environ['SCHEDULE_PDF']);out=Path(os.environ.get('SCHEDULE_OUTPUT','test-results/schedule-import'));out.mkdir(parents=True,exist_ok=True);data=[[] for _ in range(6)];anchors=[];pages=[]
with pdfplumber.open(source) as doc:
 bounds=[(c[0],c[2]) for c in doc.pages[0].find_tables()[0].rows[0].cells[1:7]]
 for pi,page in enumerate(doc.pages):
  pages.append(page.extract_text())
  left=page.crop((42.4,40,90.3,756))
  for w in left.extract_words():
   if re.fullmatch(r'\d\d:30',w['text']):anchors.append((pi*800+w['top'],w['text']))
  for day,(x0,x1) in enumerate(bounds):
   crop=page.crop((x0+.4,75.3 if pi==0 else 40,x1-.4,756))
   words=crop.extract_words(x_tolerance=1,y_tolerance=3,extra_attrs=['fontname'])
   lines=[]
   for w in sorted(words,key=lambda w:(w['top'],w['x0'])):
    line=next((l for l in lines[-4:] if abs(l[0]-w['top'])<3),None)
    if line is None:lines.append([w['top'],[w]])
    else:line[1].append(w)
   for y,ws in sorted(lines):data[day].append((pi*800+y,sorted(ws,key=lambda w:w['x0']),pi+1))
records=[]
course_pattern = r'\b([A-Z]{3})\s*(\d{3})\b'
section_pattern = r'\[\s*([0-9A-Z]+)\s*-\s*([NPL])\s*\]'
for day,lines in enumerate(data,1):
 text='';offsets=[];bold=set()
 for y,words,page in lines:
  offsets.append((len(text),y,page))
  for index,word in enumerate(words):
   if index:text+=' '
   if 'Bold' in word['fontname']:bold.add(len(text))
   text+=word['text']
  text+='\n'
 (out/f'day-{day}.txt').write_text(text,encoding='utf-8')
 matches=[match for match in re.finditer(course_pattern,text) if match.start() in bold and match.start(2) in bold]
 for i,m in enumerate(matches):
  block=text[m.start():matches[i+1].start() if i+1<len(matches) else len(text)].strip()
  loc=offsets[max(0,bisect.bisect_right([v[0] for v in offsets],m.start())-1)]
  hour=next((a[1] for a in reversed(anchors) if a[0]<=loc[1]+3),None)
  records.append({'course_code':m[1]+m[2],'day':day,'time':hour,'page':loc[2],'text':block})
(out/'parsed-v2.json').write_text(json.dumps({'records':records,'pages':pages},ensure_ascii=False,indent=2),encoding='utf-8')

import json,re,collections
from pathlib import Path
p=out/'parsed-v2.json';records=json.loads(p.read_text(encoding='utf-8'))['records']
issues=collections.Counter();teachers=collections.Counter();rooms=collections.Counter();courses={};meetings=[]
for ix,r in enumerate(records):
 text=' '.join(r['text'].split());first=re.search(section_pattern,text)
 header=text[:first.start()] if first else text
 title=re.sub(r'^[A-Z]{3}\s*\d{3}\s*','',header);title=re.split(r'\(\d\s*\+\s*\d\s*\+\s*\d\)',title)[0].strip()
 courses.setdefault(r['course_code'],[]).append(title)
 sect=list(re.finditer(section_pattern,text));colon=text.find(':',sect[-1].end()) if sect else -1
 roomtext=text[colon+1:] if colon>=0 else ''
 roomplain=re.sub(r'\([^)]*\)',' ',roomtext)
 roomplain=re.sub(r',\s+p\s+(?=I\s*\d)', ', ', roomplain)
 room_pattern = r'\b(?:VR|SH|SL|H|I)\s*\d+(?:\s*,\s*I\s*\d+)?\b|\b[D-I]\d{2,3}\b'
 locs=re.findall(room_pattern,roomplain)
 if not locs:
  module=re.search(r'\(Virtual Room (\d+)\)\s*VR Module\s+\1\b',roomtext)
  if module:locs=[f'VR {module[1]}']
 locs=list(dict.fromkeys(re.sub(r'\s+',' ',s).strip() for s in locs))
 people=[]
 for j,s in enumerate(sect):
  end=sect[j+1].start() if j+1<len(sect) else colon if colon>=0 else len(text)
  name=text[s.end():end].strip(' ,:');name=re.split(r'\b(?:Main building|Virtual building|Sports complex)\b',name)[0].strip(' ,:')
  name=re.sub(r',?\s*(?:Doctor of Science|Candidate of Science|PhD)\b','',name).strip(' ,')
  if not name:issues['missing_teacher']+=1
  if len(name)>100 or '[' in name or ')' in name:issues['uncertain_teacher']+=1
  if name:teachers[name]+=1
  people.append({'section':s[1]+'-'+s[2],'instructor':name})
 for room in locs:rooms[room]+=1
 if not sect:issues['course_without_section']+=1
 if not locs:issues['missing_room']+=1
 if len(locs)!=len(sect) and not(len(locs)==1 and len(sect)>0):issues['ambiguous_room_assignment']+=1
 meetings.append({**r,'title':title,'participants':people,'rooms':locs,'room_text':roomtext,'unambiguous_rooms':len(locs)==len(sect) or len(locs)==1})
assert not (issues.keys() - {'ambiguous_room_assignment'}), 'Extraction needs review: '+str(dict(issues))
# Independently compare every section marker using a different PDF engine.
reader=PdfReader(str(source))
independent_text=' '.join(' '.join(page.extract_text() for page in reader.pages).split())
source_markers=collections.Counter(code+'-'+kind for code,kind in re.findall(section_pattern,independent_text))
parsed_markers=collections.Counter(p['section'] for r in meetings for p in r['participants'])
assert source_markers==parsed_markers, f'Source markers differ: missing {source_markers-parsed_markers} and extra {parsed_markers-source_markers}.'
source_courses={a+b for a,b in re.findall(r'\b([A-Z]{3})\s*(\d{3})\b',independent_text)}
assert courses.keys() <= source_courses, 'A parsed course code was not found in the source.'
assert all(r['time'] for r in meetings), 'Missing start time'
term=re.search(r'\b\d{4}-\d{4}\s+\d+\s+term\b',independent_text)
assert term, 'Missing source term'
(out/'normalized-v3.json').write_text(json.dumps({'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'term':term[0],'courses':{k:collections.Counter(v).most_common(1)[0][0] for k,v in courses.items()},'instructors':list(teachers),'rooms':list(rooms),'meetings':meetings,'issues':issues},ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'pages':len(pages),'courses':len(courses),'instructors':len(teachers),'room_labels':len(rooms),'source_blocks':len(meetings),'section_meetings':sum(parsed_markers.values()),'independent_marker_check':True}))
