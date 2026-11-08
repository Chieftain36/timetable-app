const {chromium} = require('./browser.cjs');
const fs = require('fs');
const assert = require('assert');
(async()=>{
  const browser=await chromium.launch({headless:true,...(process.env.BROWSER_CHANNEL?{channel:process.env.BROWSER_CHANNEL}:{})});
  try {
    const page=await browser.newPage({viewport:{width:1440,height:1100}});
    const faults=[];page.on('pageerror',e=>faults.push(e.message));
    let slots=[
      {id:'s1',day_of_week:1,start_time:'08:30:00',end_time:'09:20:00',is_active:true},
      {id:'s2',day_of_week:1,start_time:'09:30:00',end_time:'10:20:00',is_active:true},
      {id:'s3',day_of_week:2,start_time:'08:30:00',end_time:'09:20:00',is_active:true},
      {id:'s4',day_of_week:3,start_time:'10:30:00',end_time:'11:20:00',is_active:false},
    ];
    let blocked=false, writes=[];
    await page.route('http://app.test/**',async route=>{
      const request=route.request(),url=new URL(request.url());
      const json=(data,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(data)});
      if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:fs.readFileSync('index.html','utf8')});
      if(request.method()==='GET'&&url.pathname==='/api/v1/time-slots')return json(slots);
      if(['PATCH','DELETE'].includes(request.method())){
        writes.push(request.method());
        await new Promise(resolve=>setTimeout(resolve,120));
        if(blocked)return json({detail:'This slot is scheduled; remove or update its classes first'},409);
        const id=url.pathname.split('/').pop();
        if(request.method()==='DELETE'){slots=slots.filter(row=>row.id!==id);return route.fulfill({status:204});}
        slots=slots.map(row=>row.id===id?{...row,...request.postDataJSON()}:row);
        return json(slots.find(row=>row.id===id));
      }
      return json({detail:'Not found'},404);
    });
    await page.goto('http://app.test/');
    await page.evaluate(rows=>{
      localStorage.setItem(TOKEN_KEY,'test');tokenPayload={role:'admin'};activeView='slots';cachedData.slots=rows;
      document.getElementById('login-view').classList.add('hidden');document.getElementById('app-view').classList.remove('hidden');
      stage2aIdentity();renderNavigation();renderEntityView('slots');
    },slots);
    assert.equal(await page.locator('[data-slot-day]').count(),6);
    assert.equal(await page.locator('.slot-group-day').count(),1);
    assert.equal(await page.locator('.slot-group-day').getAttribute('rowspan'),'2');
    await page.locator('[data-slot-day="6"]').focus();await page.keyboard.press('Enter');
    await page.getByText('No slots for Saturday yet.').waitFor();
    assert(await page.locator('[data-slot-day="6"]').evaluate(el=>el===document.activeElement));
    assert.equal(writes.length,0);
    await page.locator('[data-slot-day="1"]').click();
    for(const width of [1440,768,390]){await page.setViewportSize({width,height:1000});for(const theme of ['light','dark']){
      await page.evaluate(t=>stage2aApplyTheme(t),theme);await page.waitForTimeout(300);
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      const colors=await page.evaluate(()=>{
       const probe=document.createElement('span');probe.style.background='var(--surface)';document.body.append(probe);const surface=getComputedStyle(probe).backgroundColor;probe.remove();
       return{surface,actual:['.slot-library','.slot-stats>div','#bulk-slots','.slot-table td'].map(selector=>getComputedStyle(document.querySelector(selector)).backgroundColor)};
      });assert(colors.actual.every(color=>color===colors.surface),JSON.stringify(colors));
      if(theme==='dark'){for(const selector of ['#bulk-slots fieldset label','#bulk-slots input[name=start]','.slot-plan-preview','.slot-plan-times span']){const rgb=await page.locator(selector).first().evaluate(el=>getComputedStyle(el).backgroundColor.match(/\d+/g).slice(0,3).map(Number));assert(rgb.every(n=>n<100),selector+': '+rgb);}}
      if(process.env.UX_SCREENSHOTS){await page.evaluate(()=>scrollTo(0,0));await page.screenshot({path:`test-results/slots-page-${width}-${theme}.png`,fullPage:true});await page.locator('.slot-library').screenshot({path:`test-results/slots-library-${width}-${theme}.png`});}
    }}
    await page.setViewportSize({width:1440,height:1000});
    if(process.env.SCREENSHOT_PATH)await page.screenshot({path:process.env.SCREENSHOT_PATH,fullPage:true});
    await page.locator('[data-slot-day="2"]').click();assert.equal(await page.locator('[data-edit-slot]').count(),1);
    await page.locator('[data-slot-day="1"]').click();
    await page.locator('[data-edit-slot="s1"]').click();
    assert.equal(await page.locator('#slot-dialog [name=start_time]').inputValue(),'08:30');
    assert.notEqual(await page.locator('#slot-dialog').evaluate(el=>getComputedStyle(el).backgroundColor),'rgb(255, 255, 255)');
    if(process.env.UX_SCREENSHOTS)await page.locator('#slot-dialog').screenshot({path:'test-results/slots-dialog-dark.png'});
    await page.locator('#slot-dialog [name=end_time]').fill('10:00');
    await page.getByRole('button',{name:'Save changes',exact:true}).click();
    await page.locator('[data-slot-error]').filter({hasText:'overlap'}).waitFor();assert.equal(writes.length,0);
    await page.locator('#slot-dialog [name=start_time]').fill('08:00');
    await page.locator('#slot-dialog [name=end_time]').fill('08:50');
    await page.getByRole('button',{name:'Save changes',exact:true}).click();
    await page.locator('#slot-dialog').waitFor({state:'detached'});
    assert.equal(slots[0].start_time,'08:00');assert.deepEqual(writes,['PATCH']);
    assert((await page.locator('.slot-table').textContent()).includes('08:00'));
    await page.locator('[data-delete-slot="s1"]').click();
    await page.getByRole('button',{name:'Cancel',exact:true}).click();assert.equal(writes.length,1);
    blocked=true;
    await page.locator('[data-delete-slot="s1"]').click();
    await page.getByRole('button',{name:'Delete slot',exact:true}).click();
    await page.locator('[data-slot-error]').filter({hasText:'scheduled'}).waitFor();assert.equal(slots.length,4);
    blocked=false;
    await page.getByRole('button',{name:'Delete slot',exact:true}).click();
    await page.locator('#slot-dialog').waitFor({state:'detached'});assert.equal(await page.locator('[data-delete-slot="s1"]').count(),0);
    assert.deepEqual(writes,['PATCH','DELETE','DELETE']);
    await page.setViewportSize({width:390,height:844});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.locator('[data-edit-slot="s2"]').click();
    assert(await page.locator('#slot-dialog').isVisible());
    await page.keyboard.press('Escape');await page.locator('#slot-dialog').waitFor({state:'detached'});
    assert.deepEqual(faults,[]);
    console.log('PASS: slot edit/prefill/overlap, deletion cancel/409/retry/204, dynamic rows, filters and mobile dialog.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
