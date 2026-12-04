// Optional real HTTP + PostgreSQL acceptance test, launched by test_planning.py.
const {chromium}=require('./browser.cjs');const assert=require('assert');
(async()=>{const browser=await chromium.launch({headless:true});try{
 const base=process.env.PLANNING_TEST_BASE,headers=JSON.parse(process.env.PLANNING_TEST_HEADERS);
 async function open(role){const context=await browser.newContext({viewport:{width:1440,height:1000}});const page=await context.newPage();page.setDefaultTimeout(15000);const faults=[];page.on('pageerror',e=>faults.push(e.message));await page.goto(base);await page.locator('#login-email').fill(role+'@example.com');await page.locator('#login-password').fill(process.env.PLANNING_TEST_PASSWORD);await page.getByRole('button',{name:'Sign in',exact:true}).click();await page.locator('.campus-overview').waitFor();await page.locator('#navigation [data-view=timetable]').click();await page.locator('#plan-list').waitFor({state:'attached'});await page.locator('#home-classes>summary').click();if(role==='admin')await page.locator('#home-manage>summary').click();return {context,page,faults};}
 const admin=await open('admin');const page=admin.page;
 // Exercise real catalog writes through the UI before generation.
 await page.locator('#navigation [data-view=courses]').click();
 await page.locator('#entity-form [name=code]').fill('BROWSER');
 await page.locator('#entity-form [name=name]').fill('Browser acceptance course');
 const createdResponse=page.waitForResponse(r=>r.url().endsWith('/api/v1/courses')&&r.request().method()==='POST');
 await page.locator('#entity-form button').click();
 const created=await createdResponse;assert.equal(created.status(),201);const course=await created.json();
 await page.locator(`[data-edit-record="${course.id}"]`).click();
 await page.locator('#catalog-dialog [name=name]').fill('Updated browser course');
 await page.locator('#catalog-dialog [type=submit]').click();await page.locator('#catalog-dialog').waitFor({state:'detached'});
 assert((await page.locator('#content').innerText()).includes('Updated browser course'));
 await page.locator(`[data-delete-record="${course.id}"]`).click();
 await page.locator('#catalog-dialog [data-cancel]').click();await page.locator('#catalog-dialog').waitFor({state:'detached'});
 assert.equal(await page.locator(`[data-edit-record="${course.id}"]`).count(),1);
 await page.locator(`[data-delete-record="${course.id}"]`).click();await page.locator('#catalog-dialog [type=submit]').click();
 await page.locator('#catalog-dialog').waitFor({state:'detached'});assert.equal(await page.locator(`[data-edit-record="${course.id}"]`).count(),0);
 // Real manual create/edit/delete must refresh the new planning calendar.
 const data={};for(const key of ['courses','student-groups','instructors','rooms','time-slots']){
  const response=await page.request.get(base+'/api/v1/'+key,{headers:headers.admin});assert.equal(response.status(),200);data[key]=await response.json();
 }
 await page.locator('#navigation [data-view=timetable]').click();await page.locator('#add-manual-class').click();
 await page.locator('#schedule-editor [data-schedule-day]').selectOption('1');
 const course0=data.courses.find(r=>r.code==='TEST0'),group0=data['student-groups'].find(r=>r.code==='GR-0');
 const teacher0=data.instructors.find(r=>r.email==='teacher@example.com'),room0=data.rooms.find(r=>r.name==='D101');
 await page.locator('#schedule-editor [data-room-category]').selectOption('D block');
 const slots=data['time-slots'].filter(r=>r.day_of_week===1).sort((a,b)=>a.start_time.localeCompare(b.start_time));
 for(const [field,value] of Object.entries({course_id:course0.id,group_id:group0.id,instructor_id:teacher0.id,room_id:room0.id,time_slot_id:slots[0].id}))await page.locator(`#schedule-editor [name=${field}]`).selectOption(value);
 await page.locator('#schedule-editor [type=submit]').click();await page.locator('#schedule-editor').waitFor({state:'detached'});
 await page.locator('#plan-list [data-edit-schedule]').click();
 await page.locator('#schedule-editor [name=time_slot_id]').selectOption(slots[1].id);
 await page.locator('#schedule-editor [type=submit]').click();await page.locator('#schedule-editor').waitFor({state:'detached'});
 assert((await page.locator('#plan-list').innerText()).includes('09:00'));
 await page.locator('#plan-list [data-plan-delete]').click();await page.locator('#cancel-schedule-delete').click();
 assert.equal(await page.locator('#plan-list [data-plan-delete]').count(),1);
 await page.locator('#plan-list [data-plan-delete]').click();await page.locator('#confirm-schedule-delete').click();
 await page.locator('#plan-list [data-plan-delete]').waitFor({state:'detached'});
 await page.locator('#navigation [data-view=generate]').click();await page.locator('#plan-run').waitFor();
 page.once('dialog',d=>d.accept());await page.locator('#plan-run').click();await page.locator('#planning-notice').filter({hasText:'Quality score:'}).waitFor();
 await page.locator('#plan-review').click();await page.locator('#plan-list tbody tr').nth(3).waitFor();assert.equal(await page.locator('#plan-list tbody tr').count(),4);
 await page.locator('#plan-publish').click();await page.locator('#planning-publish-dialog [data-confirm]').click();await page.locator('#planning-publish-dialog').waitFor({state:'detached'});await page.locator('#planning-notice').filter({hasText:'published'}).waitFor();
 await page.screenshot({path:'/tmp/planning-live-admin.png',fullPage:true});assert.deepEqual(admin.faults,[]);
 for(const role of ['student','teacher']){const view=await open(role);assert.equal(await view.page.locator('#plan-list tbody tr').count(),2);assert(!(await view.page.locator('#plan-list').innerText()).includes('GR-1'));await view.page.setViewportSize({width:390,height:900});await view.page.waitForTimeout(450);assert(await view.page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await view.page.screenshot({path:`/tmp/planning-live-${role}.png`,fullPage:true});assert.deepEqual(view.faults,[]);await view.context.close();}
 const teacher=await open('teacher');
 await teacher.page.locator('.live-session[data-session-id]').first().click();
 await teacher.page.locator('[data-request-open]').click();
 const requestFields=teacher.page.locator('[data-request-fields]');
 const time=requestFields.locator('[name=time_slot_id]'),room=requestFields.locator('[name=room_id]');
 assert(await time.isDisabled());assert(await room.isDisabled());
 await requestFields.locator('[data-request-day]').selectOption({index:1});
 assert(await time.isEnabled());assert(await room.isDisabled());
 await time.selectOption({index:1});
 assert(await room.isEnabled());assert(!(await room.innerText()).includes('D102'));
 await requestFields.locator('[data-room-category]').selectOption('D block');
 await room.selectOption(room0.id);
 await requestFields.locator('[name=reason]').fill('Synthetic browser move request');
 await requestFields.getByRole('button',{name:'Send request'}).click();
 await requestFields.getByText('Request sent · Pending review').waitFor();
 assert.deepEqual(teacher.faults,[]);await teacher.context.close();
 await page.locator('#navigation [data-view=requests]').click();
 await page.locator('[data-request-filter]').selectOption('open');
 await page.locator('[data-request-priority=open]').getByText('Pending approval').waitFor();

 await page.locator('#navigation [data-view=insights]').click();
 await page.locator('[data-s7-source=draft]').click();
 assert.equal(await page.locator('[data-s7-filter=group_id]').count(),0);
 for (const [field,value] of Object.entries({course_id:course0.id,instructor_id:teacher0.id})) {
  const filter=page.locator(`[data-s7-filter="${field}"]`);
  await filter.click();
  await page.locator(`#s7-filter-${field} [data-s7-option="${value}"]`).click();
  await filter.locator('.s7-filter-value').waitFor();
 }
 await page.locator('[data-s7-export]').click();
 assert((await page.locator('#s7-export-dialog').innerText()).includes('2 displayed classes'));
 const exportResponse=page.waitForResponse(response=>response.url().includes('/insights/export?'));
 await page.locator('#s7-export-dialog [data-s7-export-format]').selectOption('xlsx');
 await page.locator('#s7-export-dialog [data-download]').click();
 const exported=await exportResponse;assert.equal(exported.status(),200);
 const filters=new URL(exported.url()).searchParams;
 for(const [field,value] of Object.entries({course_id:course0.id,instructor_id:teacher0.id}))assert.equal(filters.get(field),value);
 await page.locator('#s7-export-dialog [data-close]').click();

 const student=await open('student');
 const addedSlot=await page.request.post(base+'/api/v1/time-slots',{headers:headers.admin,data:{day_of_week:6,start_time:'12:00',end_time:'13:00'}});
 assert.equal(addedSlot.status(),201);
 const added=await page.request.post(base+'/api/v1/schedules',{headers:headers.admin,data:{course_id:course0.id,group_id:group0.id,instructor_id:teacher0.id,room_id:room0.id,time_slot_id:(await addedSlot.json()).id}});
 assert.equal(added.status(),201);
 const saturday=await added.json();
 await page.reload();await page.locator('.campus-overview').waitFor();
 await page.locator('#navigation [data-view=timetable]').click();
 await page.locator('[data-calendar-action=settings]').click();
 await page.locator('#show-saturday').uncheck();
 assert.equal(await page.locator('.cal-day-head').count(),5);
 assert.equal(await page.locator(`[data-edit-schedule="${saturday.id}"]`).count(),0);
 await page.locator('#timetable-export').click();
 const calendarRequest=page.waitForRequest(request=>request.url().includes('/insights/export?'));
 await page.locator('#s7-export-dialog [data-download]').click();
 assert.equal(new URL((await calendarRequest).url()).searchParams.get('visible_days'),'1,2,3,4,5');
 await page.locator('#s7-export-dialog [data-close]').click();
 await page.locator('#show-saturday').check();
 assert.equal(await page.locator('.cal-day-head').count(),6);
 await page.locator('#home-classes>summary').click();
 for(const width of [768,390]){
   await page.setViewportSize({width,height:900});
   const action=page.locator(`[data-edit-schedule="${saturday.id}"]`);
   assert(await action.isVisible());
   const bounds=await action.boundingBox();assert(bounds.x>=0&&bounds.x+bounds.width<=width);
 }
 const released=await page.request.post(base+'/api/v1/planning/publish',{headers:headers.admin,data:{confirm:true}});
 assert.equal(released.status(),200);
 await student.page.evaluate(()=>window.dispatchEvent(new Event('focus')));
 await student.page.locator('#notification-count').filter({hasText:'1'}).waitFor();
 await student.page.locator('#notification-toggle').click();
 await student.page.locator('#notification-panel').getByText('TEST0 added').waitFor();
 assert.deepEqual(student.faults,[]);await student.context.close();
 assert.deepEqual(admin.faults,[]);await admin.context.close();
 console.log('PASS live browser, API and PostgreSQL: login, CRUD, generation, publication, analytics export, Saturday visibility, mobile actions and refreshed notifications. Synthetic test data only.');
}finally{await browser.close();}})().catch(e=>{console.error(e);process.exitCode=1});
