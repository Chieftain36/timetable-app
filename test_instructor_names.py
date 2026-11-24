import pytest
from test_planning import live_planning, anyio_backend

@pytest.mark.anyio
async def test_instructor_name_display_preserves_login_and_existing_publication(live_planning):
 d=live_planning;api=d['api'];teacher=d['teachers'][0]
 await api('/planning/generate','POST',{'replace_existing':True},expected=201)
 await api('/planning/publish','POST',{'confirm':True})
 updated=await api('/instructors/'+teacher['id'],'PATCH',{'full_name':'Example Teacher'})
 assert updated['full_name']=='Example Teacher' and updated['email']=='teacher@example.com'
 for role in ['admin','teacher','student']:
  rows=await api('/planning/timetable',role=role)
  own=[r for r in rows if r['instructor_id']==teacher['id']]
  assert own and all(r['instructor_name']=='Example Teacher' and r['instructor_email']=='teacher@example.com' for r in own)
 workload=await api('/insights/workload')
 assert next(r for r in workload['instructors'] if r['instructor_id']==teacher['id'])['name']=='Example Teacher'
 await api('/instructors/'+teacher['id'],'PATCH',{'full_name':'Unauthorized'},role='student',expected=403)
 result=await d['client'].get('/api/v1/insights/export?format=xlsx',headers=d['headers']['student'])
 from zipfile import ZipFile
 from io import BytesIO
 with ZipFile(BytesIO(result.content)) as z:assert 'Example Teacher' in z.read('xl/worksheets/sheet1.xml').decode()
