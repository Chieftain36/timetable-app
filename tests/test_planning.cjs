const {chromium}=require('./browser.cjs');
const fs=require('fs'),assert=require('assert');
const id=n=>'00000000-0000-0000-0000-'+String(n).padStart(12,'0');
(async()=>{
 const browser=await chromium.launch({headless:true});
 try{
 for(const role of ['admin','student','instructor']){
  const context=await browser.newContext(),page=await context.newPage();page.setDefaultTimeout(10000);
  const faults=[],requests=[],writes=[];page.on('pageerror',e=>faults.push(e.message));
  const monday=new Date();monday.setDate(monday.getDate()-(monday.getDay()+6)%7);const date=d=>d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
  const week=date(monday);
  let prefs={avoid_early:false,earliest_preferred:'09:00:00',minimize_gaps:true,balance_days:true,max_classes_per_day:4,early_weight:2,gap_weight:3,balance_weight:1,daily_weight:2};
  let status={published_version:1,published_at:'2026-11-01T12:00:00Z',group_name:'Group A',draft_count:2,locked_count:0,versions:[]};
  let failure=false,timetableFailure=false,blockedByLock=false;
  const rows=[0,1].map(n=>({id:id(10+n),course_id:id(20+n),group_id:id(30+n),instructor_id:id(40+n),room_id:id(50+n),time_slot_id:id(60+n),course_code:'CS'+n,course_name:'Course '+n,group_name:'Group '+(n?'B':'A'),room_name:n?'A1':'D101',instructor_email:n?'other@example.com':'teacher@example.com',day_of_week:1,start_time:'09:00:00',end_time:'10:00:00',is_locked:false}));
  const courses=rows.map(r=>({id:r.course_id,code:r.course_code,name:r.course_name,is_active:true}));
  const groups=rows.map(r=>({id:r.group_id,name:r.group_name,student_count:20,is_active:true}));
  const instructors=rows.map(r=>({id:r.instructor_id,email:r.instructor_email,is_active:true}));
  const slots=rows.map(r=>({id:r.time_slot_id,day_of_week:1,start_time:r.start_time,end_time:r.end_time,is_active:true}));
  const paths={};for(const p of ['timetable','settings','course-rules','status','student-links','term'])paths['/api/v1/planning/'+p]={get:{},put:{}};paths['/api/v1/planning/generate']={post:{}};paths['/api/v1/planning/publish']={post:{}};paths['/api/v1/instructors/me/availability']={get:{},put:{}};
  paths['/api/v1/planning/generate/check']={post:{}};
  await context.route('**/*',async route=>{
   const req=route.request(),url=new URL(req.url()),path=url.pathname;requests.push(path);
   const json=(data,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(data)});
   if(path==='/')return route.fulfill({contentType:'text/html',body:fs.readFileSync('index.html','utf8')});
   if(path==='/openapi.json')return json({paths});
   if(path==='/api/v1/planning/generate/check')return json({
    conflicts:blockedByLock?[{schedule_ids:[rows[0].id],detail:'Locked class has no matching assignment'}]:[],classes:rows
   });
   if(req.method()!=='GET')writes.push({path,body:req.postDataJSON()});
   if(path==='/api/v1/planning/timetable')return timetableFailure?json({detail:'Temporarily unavailable'},503):json(url.searchParams.get('week_start')!==week?[]:role==='admin'?rows:[rows[0]]);
   if(path==='/api/v1/planning/status')return json(status);
   if(path==='/api/v1/schedules/conflicts')return json({conflicts:[]});
   if(path==='/api/v1/planning/settings'){if(req.method()==='PUT')prefs=req.postDataJSON();return json(prefs);}
   if(path==='/api/v1/planning/term')return json({start:null,end:null});
   if(path==='/api/v1/planning/course-rules')return json(courses.map(c=>({course_id:c.id,code:c.code,name:c.name,room_type:'practical',required_features:[]})));
   if(path.startsWith('/api/v1/planning/course-rules/'))return json(req.postDataJSON());
   if(path==='/api/v1/planning/student-links')return json([{user_id:id(70),email:'student@example.com',group_id:groups[0].id}]);
   if(path.startsWith('/api/v1/planning/student-links/'))return json(req.postDataJSON());
   if(path.startsWith('/api/v1/planning/locks/')){rows.find(r=>r.id===path.split('/').pop()).is_locked=req.postDataJSON().locked;return json({});}
   if(path==='/api/v1/planning/publish'){status.published_version++;return json({version:status.published_version,published_count:2});}
   if(path==='/api/v1/planning/generate')return failure?json({detail:{message:'Infeasible schedule',unscheduled:[{reason:'No suitable room'}]}},422):json({generated_count:2,quality:{score:85},log:['Validated hard rules','Saved draft'],retained_count:0},201);
   if(path==='/api/v1/instructors/me/availability')return json({slots:[slots[0]],entries:[{time_slot_id:slots[0].id,status:'available'}],max_unavailable_slots:0,min_available_minutes:0});
   const catalog={'courses':courses,'student-groups':groups,'instructors':instructors,'time-slots':slots,'schedules':rows,'rooms':[],'users':[],'teaching-loads':[{id:id(80),is_active:true}]};
   return Object.hasOwn(catalog,path.split('/').pop())?json(catalog[path.split('/').pop()]):json({},404);
  });
  const token='mock.'+Buffer.from(JSON.stringify({sub:id(1),email:role+'@example.com',role,exp:Math.floor(Date.now()/1000)+3600})).toString('base64url')+'.mock';
  await context.addInitScript(token=>localStorage.setItem('university-timetable-token',token),token);
  await page.goto('http://app.test/');await page.locator('.campus-overview').waitFor();await page.locator('#navigation [data-view=timetable]').click();await page.locator('#plan-list').waitFor({state:'attached'});
  assert.equal(await page.locator('#home-filters').evaluate(el=>el.open),false);
  assert.equal(await page.locator('#home-classes').evaluate(el=>el.open),false);
  if(role==='admin'){assert.equal(await page.locator('#home-manage').evaluate(el=>el.open),false);assert.equal(await page.locator('#home-manage #plan-publish').count(),1);}
  assert.equal(await page.locator('.campus-widget-number').innerText(),role==='admin'?'2':'1');
  const metrics=await page.evaluate(()=>campusHomeMetrics([
   {id:'past',day_of_week:1,start_time:'08:00',end_time:'09:00'},
   {id:'ongoing',day_of_week:1,start_time:'09:00',end_time:'10:00'},
   {id:'future',day_of_week:2,start_time:'11:00',end_time:'12:00'}
  ],'2026-11-02',new Date('2026-11-02T09:30:00')));
  assert.equal(metrics.completed,1);assert.equal(metrics.today,2);assert.equal(metrics.next.row.id,'ongoing');assert.equal(metrics.total,3);
  assert.equal(await page.evaluate(()=>campusHomeMetrics([],'2026-11-02',new Date('2026-11-02T09:30:00')).next),undefined);
  // Fixed fixture clock exercises an ongoing class without depending on the day this test runs.
  await page.clock.setFixedTime(new Date(monday.getFullYear(),monday.getMonth(),monday.getDate(),9,30));
  await page.locator('#plan-refresh').click();await page.locator('#home-next-details').waitFor();
  assert((await page.locator('.campus-widget-next').innerText()).includes('In progress'));
  const widgetWrites=writes.length;await page.locator('#home-next-details').click();
  await page.locator('#planning-session-dialog').waitFor();await page.keyboard.press('Escape');
  await page.locator('#planning-session-dialog').waitFor({state:'detached'});
  assert(await page.locator('#home-next-details').evaluate(el=>el===document.activeElement));
  assert.equal(writes.length,widgetWrites);
  for(const width of [1440,768,390]){await page.setViewportSize({width,height:1000});for(const theme of ['light','dark']){await page.evaluate(t=>stage2aApplyTheme(t),theme);await page.waitForTimeout(400);assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`home ${role} ${width} ${theme}`);if(process.env.UX_SCREENSHOTS)await page.screenshot({path:`test-results/home-${role}-${width}-${theme}.png`,fullPage:true});}}
  await page.locator('#home-filters summary').click();
  await page.locator('#home-classes summary').click();
  // Mobile agenda uses the same authorized rows and preserves keyboard navigation.
  await page.setViewportSize({width:390,height:900});
  await page.locator('.campus-agenda').waitFor({state:'visible'});
  assert.equal(await page.locator('.campus-agenda-class').count(),role==='admin'?2:1);
  assert((await page.locator('.campus-agenda').innerText()).includes('09:00'));
  assert((await page.locator('.campus-agenda').innerText()).includes('D101'));
  const writesBeforeDetails=writes.length;
  await page.locator('.campus-details-button').first().click();
  await page.locator('#planning-session-dialog').waitFor({state:'visible'});
  assert((await page.locator('#planning-session-dialog').innerText()).includes('teacher@example.com'));
  await page.keyboard.press('Escape');
  await page.locator('#planning-session-dialog').waitFor({state:'detached'});
  assert(await page.locator('.campus-details-button').first().evaluate(el=>el===document.activeElement));
  if(role!=='admin')assert(!(await page.locator('.campus-agenda').innerText()).includes('other@example.com'));
  await page.locator('#plan-search').fill('Course 0');
  await page.locator('#plan-apply').click();
  assert.equal(await page.locator('.campus-agenda-class').count(),1);
  await page.locator('#plan-clear').click();
  await page.locator('#mobile-menu-toggle').click();
  assert.equal(await page.evaluate(()=>document.activeElement.id),'sidebar-brand-toggle');
  assert(await page.locator('#app-view .main').evaluate(el=>el.inert));
  await page.keyboard.press('Shift+Tab');
  assert(await page.evaluate(()=>document.activeElement===[...document.querySelectorAll('#navigation button:not(:disabled)')].at(-1)));
  await page.keyboard.press('Tab');
  assert.equal(await page.evaluate(()=>document.activeElement.id),'sidebar-brand-toggle');
  await page.keyboard.press('Escape');
  assert.equal(await page.evaluate(()=>document.activeElement.id),'mobile-menu-toggle');
  assert(!(await page.locator('#app-view .main').evaluate(el=>el.inert)));
  await page.locator('#mobile-menu-toggle').click();
  await page.setViewportSize({width:1440,height:1000});
  await page.waitForFunction(()=>!document.querySelector('#app-view .main').inert);
  assert(!(await page.locator('#app-view .main').evaluate(el=>el.inert)));
  assert(!(await page.locator('#app-view').evaluate(el=>el.classList.contains('utt-mobile-open'))));
  const sessionButton=page.locator('button.live-session').first();
  await sessionButton.focus();await page.keyboard.press('Enter');
  await page.locator('#planning-session-dialog').waitFor({state:'visible'});
  const detailText=await page.locator('#planning-session-dialog').innerText();
  for(const text of ['Course 0','Monday','09:00','10:00','Group A','D101','teacher@example.com'])assert(detailText.includes(text));
  if(role!=='admin'){assert(!detailText.includes('other@example.com'));assert(detailText.includes('Official publication'));}
  await page.getByRole('button',{name:'Close details',exact:true}).click();
  assert(await sessionButton.evaluate(el=>el===document.activeElement));
  assert.equal(writes.length,writesBeforeDetails,'Viewing class details must not write data');
  if(role==='admin'){
   assert.equal(await page.locator('#shell-page-actions button').count(),0);
   await page.locator('#home-manage>summary').click();
   await page.getByRole('heading',{name:'Review your draft before publishing'}).waitFor();
   assert.equal(await page.locator('.campus-workflow-steps li').count(),4);
   await page.locator('#workflow-prepare').click();
   assert(await page.locator('#workflow-preparation').evaluate(el=>el.open));
   assert(await page.locator('#workflow-preparation summary').evaluate(el=>el===document.activeElement));
   const setupStates=await page.evaluate(()=>{const saved=cachedData;cachedData={courses:[],groups:[],rooms:[],instructors:[],slots:[]};const empty=campusAdminWorkflow({draft_count:0});cachedData={};const unknown=campusAdminWorkflow({draft_count:0});cachedData=saved;return{empty,unknown};});
   assert(setupStates.empty.includes('Start with your campus data'));
   assert(setupStates.empty.includes('data-missing="true"'));
   assert(setupStates.unknown.includes('Not loaded'));
   await page.locator('#workflow-publish').click();
   await page.locator('#planning-publish-dialog [data-cancel]').click();
   assert(!writes.some(w=>w.path.endsWith('/publish')));
   const writesBeforeRetry=writes.length;
   timetableFailure=true;await page.locator('#plan-refresh').click();
   await page.getByRole('heading',{name:'Timetable could not be loaded'}).waitFor();
   timetableFailure=false;await page.locator('#plan-retry').click();
   await page.locator('#plan-list').waitFor({state:'attached'});
   assert.equal(writes.length,writesBeforeRetry,'Retrying a read must not write data');
   assert.equal(await page.locator('#plan-list tbody tr').count(),2);
   assert.equal(await page.locator('[data-plan-filter=group]').count(),0);
   const courseFilter=page.locator('[data-plan-filter=course]');
   const roomFilter=page.locator('[data-plan-filter=room]');
   const instructorFilter=page.locator('[data-plan-filter=instructor]');
   await courseFilter.selectOption(courses[0].id);
   await instructorFilter.selectOption({label:'teacher@example.com'});
   assert.equal(await page.locator('#plan-list tbody tr').count(),2);
   await page.locator('#plan-apply').click();
   assert.equal(await page.locator('#plan-list tbody tr').count(),1);
   assert.deepEqual(await roomFilter.locator('option').allTextContents(),['All rooms','D101']);
   assert.deepEqual(await instructorFilter.locator('option').allTextContents(),['All instructors','teacher@example.com']);
   await page.locator('[data-clear-plan-filter=course]').click();
   assert.equal(await page.locator('#plan-list tbody tr').count(),1);
   assert.equal(await page.locator('[data-clear-plan-filter=course]').count(),0);
   assert.equal(await page.locator('[data-clear-plan-filter=instructor]').count(),1);
   assert(await courseFilter.evaluate(el=>el===document.activeElement));
   await page.locator('[data-clear-plan-filter=instructor]').click();
   assert.equal(await page.locator('#plan-list tbody tr').count(),2);
   await page.locator('#home-filters [data-room-category]').selectOption('A block');
   assert.deepEqual(await roomFilter.locator('option:not([hidden])').allTextContents(),['All rooms','A1']);
   await roomFilter.selectOption({label:'A1'});
   assert.deepEqual(await courseFilter.locator('option').allTextContents(),['All courses','Course 1']);
   assert.deepEqual(await instructorFilter.locator('option').allTextContents(),['All instructors','other@example.com']);
   await page.locator('#plan-clear').click();
   await page.locator('#plan-search').fill('Course 1');
   assert.equal(await page.locator('#plan-list tbody tr').count(),2);
   await page.locator('#plan-search').press('Enter');
   assert.equal(await page.locator('#plan-list tbody tr').count(),1);
   await page.locator('#plan-clear').click();
   assert.equal(await page.locator('#plan-list tbody tr').count(),2);
   await page.locator('[data-calendar-action=next]').click();await page.getByText('No classes for this week',{exact:true}).waitFor();
   await page.locator('[data-calendar-action=prev]').click();await page.locator('[data-plan-lock]').first().waitFor();
   await page.locator('[data-plan-lock]').first().click();await page.getByRole('button',{name:'Unlock',exact:true}).waitFor();
   assert(await page.locator('[data-edit-schedule]').first().isDisabled());
   await page.locator('#plan-publish').click();await page.locator('#planning-publish-dialog [data-cancel]').click();assert(!writes.some(w=>w.path.endsWith('/publish')));
   await page.locator('#workflow-check').click();await page.locator('#conflict-publish').click();
   await page.locator('#planning-publish-dialog [data-confirm]').click();await page.locator('#planning-publish-dialog').waitFor({state:'detached'});
   await page.locator('#plan-list').waitFor({state:'attached'});assert.equal(await page.evaluate(()=>activeView),'timetable');
   assert.equal(writes.filter(w=>w.path.endsWith('/publish')).length,1);
   await page.locator('#navigation [data-view=generate]').click();await page.locator('#plan-run').waitFor();
   const beforeSteps=writes.length;
   assert(await page.locator('#generator-panel-0').isVisible());
   await page.locator('#generator-next').click();assert(await page.locator('#generator-panel-1').isVisible());
   const ruleSearch=page.locator('#plan-rule-search');
   await ruleSearch.fill('no course has this name');
   assert(await page.locator('[data-generator-rule-empty]').isVisible());
   assert.equal(await page.locator('[data-generator-rule]:visible').count(),0);
   await ruleSearch.fill('');
   assert.equal(await page.locator('[data-generator-rule]:visible').count(),courses.length);
   await page.locator('[data-generator-step="2"]').focus();await page.keyboard.press('Enter');
   assert(await page.locator('#generator-panel-2').isVisible());assert.equal(writes.length,beforeSteps);
   // Invalid preferences on a hidden step must be revealed without writing.
   await page.locator('#plan-preferences [name=max_classes_per_day]').fill('0');
   await page.locator('[data-generator-step="0"]').click();await page.locator('#plan-run').click();
   assert(await page.locator('#generator-panel-2').isVisible());assert.equal(writes.length,beforeSteps);
   await page.locator('#plan-preferences [name=max_classes_per_day]').fill('3');await page.locator('#plan-preferences [type=submit]').click();await page.getByText('Generation preferences saved.',{exact:true}).waitFor();assert.equal(prefs.max_classes_per_day,3);
   await page.locator('#plan-defaults').click();await page.getByText('Default preferences restored and saved.',{exact:true}).waitFor();assert.equal(prefs.max_classes_per_day,4);
   const beforeCancelledGeneration=writes.length;page.once('dialog',d=>d.dismiss());await page.locator('#plan-run').click();await page.waitForFunction(()=>!document.getElementById('plan-run').dataset.busy);assert.equal(writes.length,beforeCancelledGeneration,'Cancelled generation must not save settings, rules or schedules');
   blockedByLock=true;
   await page.locator('#plan-run').click();
   await page.locator('#planning-notice').filter({hasText:'CS0 · Group A'}).waitFor();
   assert.equal(writes.length,beforeCancelledGeneration,'Blocked preflight must not change the draft');
   blockedByLock=false;
   failure=true;page.once('dialog',d=>d.accept());await page.locator('#plan-run').click();await page.locator('#planning-notice').filter({hasText:'No suitable room'}).waitFor();assert(await page.locator('#plan-run').isEnabled());
   assert.deepEqual(writes.slice(beforeCancelledGeneration).map(write=>write.path),['/api/v1/planning/generate'],'Generation failure must not save preferences or rules');
   failure=false;page.once('dialog',d=>d.accept());await page.locator('#plan-run').click();await page.locator('#planning-notice').filter({hasText:'Quality score: 85/100'}).waitFor();
   for(const step of [0,1,2]){await page.locator('[data-generator-step="'+step+'"]').click();for(const width of [1440,768,390]){await page.setViewportSize({width,height:1000});for(const theme of ['light','dark']){await page.evaluate(t=>stage2aApplyTheme(t),theme);await page.waitForTimeout(150);assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));if(process.env.UX_SCREENSHOTS)await page.screenshot({path:`test-results/generator-step-${step}-${width}-${theme}.png`,fullPage:true});}}}
   await page.locator('[data-generator-step="0"]').click();
   for(const width of [1440,768,390]){await page.setViewportSize({width,height:1000});for(const theme of ['light','dark']){await page.evaluate(t=>stage2aApplyTheme(t),theme);await page.waitForTimeout(450);assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`${width} ${theme}`);await page.screenshot({path:`/tmp/planning-generation-${width}-${theme}.png`,fullPage:true});}}
   await page.locator('#plan-review').click();await page.locator('.campus-home-grid').waitFor();
  }else{
   assert.equal(await page.locator('#plan-list tbody tr').count(),1);
   assert(!(await page.locator('#content').innerText()).includes('other@example.com'));
   assert(!requests.some(path=>['/api/v1/users','/api/v1/courses','/api/v1/student-groups','/api/v1/instructors'].includes(path)));
   assert.equal(await page.locator('#plan-publish').count(),0);
   await page.setViewportSize({width:390,height:900});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
   if(role==='instructor'){assert.equal(await page.locator('#navigation [data-view=availability]').count(),1);await page.evaluate(()=>stage2aNavigate('availability'));await page.getByRole('heading',{name:'My availability'}).waitFor();}
  }
  assert.deepEqual(faults,[]);await context.close();
 }
 console.log('PASS Sprint 4–5 UI: admin generation/settings/reset/errors/score, publish confirmation, locks, AND filters/search, week navigation, personal isolation, instructor availability and responsive light/dark forms (mock APIs).');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
