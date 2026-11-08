const {chromium}=require('./browser.cjs'),fs=require('fs'),assert=require('assert');
(async()=>{const browser=await chromium.launch({headless:true});try{
 const page=await browser.newPage();const faults=[],writes=[];page.on('pageerror',e=>faults.push(e.message));let fail=false,empty=false,release;
 await page.route('http://app.test/**',async route=>{
  const req=route.request(),pathname=new URL(req.url()).pathname;
  if(pathname==='/')return route.fulfill({contentType:'text/html',body:fs.readFileSync('index.html','utf8')});
  if(req.method()!=='GET')writes.push(req.method());
  if(release){const wait=release;release=null;await wait;}
  return route.fulfill({status:fail?503:200,contentType:'application/json',body:JSON.stringify(fail?{detail:'Check unavailable'}:{conflicts:empty?[]:[{type:'room_double_booking',schedule_ids:['s1','s2'],detail:'Room is used twice <script>bad()</script>'}]})});
 });
 await page.goto('http://app.test/');
 await page.evaluate(()=>{localStorage.setItem(TOKEN_KEY,'fixture');tokenPayload={role:'admin'};activeView='conflicts';cachedData={schedules:[{id:'s1',course_code:'CS101',group_name:'Group A',day_of_week:1,start_time:'09:00',end_time:'10:00',room_name:'D101'}]};document.getElementById('login-view').classList.add('hidden');document.getElementById('app-view').classList.remove('hidden');renderNavigation();renderConflicts();});
 await page.getByRole('heading',{name:'Room used twice',exact:true}).waitFor();
 assert((await page.locator('.campus-conflict').innerText()).includes('CS101 · Group A'));
 assert((await page.locator('.campus-conflict').innerText()).includes('Class ID: s2'));
 assert((await page.locator('.campus-next-step').innerText()).includes('different time'));
 assert.equal(await page.locator('.campus-conflict script').count(),0);
 assert.equal(await page.locator('#conflict-publish').count(),0);
 assert((await page.locator('#conflict-timetable').innerText()).includes('fix conflicts'));
 for(const width of [1440,768,390]){await page.setViewportSize({width,height:1000});for(const theme of ['light','dark']){await page.evaluate(t=>stage2aApplyTheme(t),theme);await page.waitForTimeout(260);assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));if(process.env.UX_SCREENSHOTS)await page.screenshot({path:`test-results/stage-five-conflicts-${width}-${theme}.png`,fullPage:true});}}
 fail=true;await page.locator('#conflict-refresh').click();await page.locator('#conflict-retry').waitFor();
 fail=false;empty=true;await page.locator('#conflict-retry').click();await page.getByRole('heading',{name:'No timetable conflicts were found.'}).waitFor();assert.equal(writes.length,0);
 assert.equal(await page.locator('#conflict-publish').count(),0); // Unsupported publication stays hidden.
 await page.evaluate(()=>{sprint2Schema={paths:{'/api/v1/planning/publish':{post:{}}}};renderConflicts();});
 await page.locator('#conflict-publish').click();
 await page.keyboard.press('Escape');
 await page.locator('#planning-publish-dialog').waitFor({state:'detached'});
 assert(await page.locator('#conflict-publish').evaluate(el=>el===document.activeElement));
 assert.equal(writes.length,0);
 for(const width of [1440,768,390]){await page.setViewportSize({width,height:1000});for(const theme of ['light','dark']){await page.evaluate(t=>stage2aApplyTheme(t),theme);await page.waitForTimeout(400);assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));if(process.env.UX_SCREENSHOTS)await page.screenshot({path:`test-results/workflow-publication-${width}-${theme}.png`,fullPage:true});}}
 await page.locator('#conflict-publish').click();fail=true;
 await page.locator('#planning-publish-dialog [data-confirm]').click();
 await page.locator('#planning-publish-dialog [data-error]:not([hidden])').waitFor();
 assert.equal(await page.locator('#planning-publish-dialog [data-confirm]').isEnabled(),true);
 await page.locator('#planning-publish-dialog [data-cancel]').click();fail=false;
 // A response arriving after navigation must not replace the newly selected page.
 let finish;release=new Promise(resolve=>finish=resolve);await page.locator('#conflict-refresh').click();
 await page.locator('.campus-loading').waitFor({state:'visible'});
 assert.equal(await page.locator('.campus-loading').getAttribute('role'),'status');
 assert.equal(await page.locator('.campus-loading-lines').getAttribute('aria-hidden'),'true');
 await page.emulateMedia({reducedMotion:'reduce'});
 assert.equal(await page.locator('.campus-loading-lines i').first().evaluate(el=>getComputedStyle(el).animationName),'none');
 await page.emulateMedia({reducedMotion:'no-preference'});
 assert.equal(await page.locator('.campus-loading-lines i').first().evaluate(el=>getComputedStyle(el).animationName),'campus-skeleton');
 for(const width of [1440,768,390]){await page.setViewportSize({width,height:1000});await page.waitForTimeout(400);assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));if(process.env.UX_SCREENSHOTS)await page.screenshot({path:`test-results/stage-six-loading-${width}.png`});}
 await page.evaluate(()=>{activeView='courses';document.getElementById('content').textContent='Course page remains';});finish();await page.waitForTimeout(150);assert.equal(await page.locator('#content').innerText(),'Course page remains');
 assert.deepEqual(faults,[]);console.log('PASS conflict UX: readable reasons, safe text, recovery, empty state, stale-read guard, responsive light/dark, publish cancellation/focus and server failure.');
}finally{await browser.close();}})().catch(e=>{console.error(e);process.exitCode=1;});
