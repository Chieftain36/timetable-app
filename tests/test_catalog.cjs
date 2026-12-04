const {chromium}=require('./browser.cjs'),fs=require('fs'),assert=require('assert');
(async()=>{const browser=await chromium.launch({headless:true,...(process.env.BROWSER_CHANNEL?{channel:process.env.BROWSER_CHANNEL}:{})});try{
const page=await browser.newPage();const faults=[];page.on('pageerror',e=>faults.push(e.message));let blocked=false,writes=[];
const data={courses:[{id:'c1',code:'CS1',name:'Math',description:'Core'}],rooms:[{id:'r1',room_type:'practical',building:'I',name:'I312',capacity:20,is_active:true}],groups:[{id:'g1',name:'CS101',code:'CS101',academic_year:'2026-2027',student_count:20,is_active:true}],slots:[]};
await page.route('http://app.test/**',route=>{const req=route.request(),path=new URL(req.url()).pathname;const json=(body,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(body)});if(path==='/')return route.fulfill({contentType:'text/html',body:fs.readFileSync('index.html','utf8')});const segments=path.split('/'),key=({'student-groups':'groups'})[segments[3]]||segments[3];if(req.method()==='GET')return json(data[key]||[]);writes.push(req.method());if(blocked)return json({detail:'Record is used by a schedule'},409);if(req.method()==='PATCH'){data[key][0]={...data[key][0],...req.postDataJSON()};return json(data[key][0]);}return route.fulfill({status:204});});
await page.goto('http://app.test/');await page.evaluate(data=>{localStorage.setItem(TOKEN_KEY,'test');tokenPayload={role:'admin'};cachedData=data;document.getElementById('login-view').classList.add('hidden');document.getElementById('app-view').classList.remove('hidden');},data);
for(const key of ['courses','rooms','groups']){
 await page.evaluate(key=>{activeView=key;renderEntityView(key);},key);
 await page.locator('[data-edit-record]').click();
 if(key==='rooms'){
  const capacity=page.locator('#catalog-dialog [name=capacity]');
  assert.equal(await page.locator('#catalog-dialog [name=name]').inputValue(),'I312');
  assert.equal(await capacity.inputValue(),'20');
  await page.locator('#catalog-dialog [name=room_type]').selectOption('lecture');
  assert.equal(await capacity.inputValue(),'20');
  await page.locator('#catalog-dialog [name=building]').selectOption('A');
  await page.locator('#catalog-dialog [name=name]').selectOption('A1');
  const count=writes.length;
  for(const invalid of ['','0','-5']){
   await capacity.fill(invalid);
   await page.locator('#catalog-dialog [type=submit]').click();
   assert.equal(writes.length,count);
   assert.equal(await capacity.getAttribute('aria-invalid'),'true');
  }
  await capacity.fill('20');
 }
 if(key==='courses'){
  const name=page.locator('#catalog-dialog [name=name]');
  const submit=page.locator('#catalog-dialog [type=submit]');
  assert.equal(await name.getAttribute('maxlength'),'200');
  const count=writes.length;
  for(const [value,error] of [['   ','required'],['()&','letter or digit'],['A'.repeat(201),'200 characters']]){
   await name.evaluate((input,value)=>{input.value=value;input.dispatchEvent(new Event('input',{bubbles:true}));},value);
   await submit.click();
   assert.equal(writes.length,count);
   assert((await name.evaluate(input=>input.validationMessage)).includes(error));
  }
  await name.fill('C++ & алгебра (B1): основы');
 }
 if(key==='groups')await page.locator('#catalog-dialog [name=student_count]').fill('25');
 await page.locator('#catalog-dialog [type=submit]').click();await page.locator('#catalog-dialog').waitFor({state:'detached'});
 await page.locator('[data-delete-record]').click();await page.locator('#catalog-dialog [data-cancel]').click();await page.locator('#catalog-dialog').waitFor({state:'detached'});assert.equal(await page.locator('[data-edit-record]').count(),1);
 blocked=true;await page.locator('[data-delete-record]').click();await page.locator('#catalog-dialog [type=submit]').click();await page.locator('[data-catalog-error]').filter({hasText:'used by a schedule'}).waitFor();assert.equal(await page.locator('[data-edit-record]').count(),1);
 blocked=false;await page.locator('#catalog-dialog [type=submit]').click();await page.locator('#catalog-dialog').waitFor({state:'detached'});assert.equal(await page.locator('[data-edit-record]').count(),0);
}
await page.evaluate(()=>{
 cachedData={
  users:[
   {id:'u1',email:'admin@example.com',role:'admin',created_at:'2026-09-12T12:00:00Z'},
   {id:'u2',email:'student@example.com',role:'student',created_at:'2026-11-12T12:00:00Z'},
  ],
  courses:[
   {id:'c1',code:'INF451',name:'Software Engineering',is_active:true},
   {id:'c2',code:'MDE190',name:'English',is_active:false},
  ],
  rooms:[
   {id:'r1',name:'D101',building:'D',room_type:'practical',capacity:20,is_active:true},
   {id:'r2',name:'I201',building:'I',room_type:null,capacity:null,is_active:true},
  ],
  groups:[
   {id:'g1',name:'CS101',code:'CS101',academic_year:'2026-2027',student_count:20,is_active:true},
   {id:'g2',name:'LAW101',code:'LAW101',academic_year:'2025-2026',student_count:40,is_active:true},
  ],
  instructors:[
   {id:'i1',email:'first@example.com',full_name:'First Instructor',department:'Engineering',is_active:true},
   {id:'i2',email:'second@example.com',full_name:'Second Instructor',department:'Law',is_active:false},
  ],
  slots:[],
 };
});
for(const [key,filters,expected] of [
 ['users',{role:'student',month:'2026-11'},'student@example.com'],
 ['courses',{prefix:'INF',status:'Active'},'Software Engineering'],
 ['rooms',{building:'I',type:'Unclassified',status:'Needs setup'},'I201'],
 ['groups',{year:'2026-2027',size:'Up to 20'},'CS101'],
 ['instructors',{department:'Law',status:'Inactive'},'Second Instructor'],
]){
 const render=()=>page.evaluate(key=>{activeView=key;renderEntityView(key);},key);
 await render();
 if(key==='rooms'){
  await page.locator('[data-catalog-filter="building"]').selectOption('I');
  assert.deepEqual(await page.locator('[data-catalog-filter="type"] option').allTextContents(),['All room types','Unclassified']);
  assert.deepEqual(await page.locator('[data-catalog-filter="status"] option').allTextContents(),['All statuses','Needs setup']);
  await page.locator('[data-catalog-clear]').click();
 }
 for(const [field,value] of Object.entries(filters)){
  await page.locator(`[data-catalog-filter="${field}"]`).selectOption(value);
 }
 const visible=page.locator('[data-catalog-row]:visible');
 assert.equal(await visible.count(),1);
 assert((await visible.innerText()).includes(expected));
 assert.equal(await page.locator('[data-catalog-count]').textContent(),'1 of 2 records');
 await render();
 assert.equal(await visible.count(),1);
 await page.locator('[data-catalog-search]').fill('no match in this directory');
 assert.equal(await visible.count(),0);
 assert(await page.locator('[data-catalog-no-match]').isVisible());
 await page.locator('[data-catalog-clear]').click();
 assert.equal(await visible.count(),2);
}
await page.evaluate(()=>{activeView='slots';renderEntityView('slots');});assert.equal(await page.locator('#slot-create-section #entity-form').count(),0);assert.equal(await page.locator('#slot-create-section #bulk-slots').count(),1);assert.equal(await page.locator('form form').count(),0);
assert.deepEqual(faults,[]);assert.equal(writes.filter(x=>x==='PATCH').length,3);console.log('PASS catalog edit/delete, cancellation, dependency errors, room defaults and integrated grid.');
}finally{await browser.close();}})().catch(e=>{console.error(e);process.exit(1)});
