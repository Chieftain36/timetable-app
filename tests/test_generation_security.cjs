const {chromium} = require('./browser.cjs');
const fs = require('fs');
const assert = require('assert');

(async () => {
  const browser = await chromium.launch({headless: true});
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(10000);
    const errors = [], writes = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', async route => {
      const request = route.request(), path = new URL(request.url()).pathname;
      const json = (body, status = 200) => route.fulfill({status, contentType: 'application/json', body: JSON.stringify(body)});
      if (path === '/') return route.fulfill({contentType: 'text/html', body: fs.readFileSync('index.html', 'utf8')});
      if (path === '/api/v1/schedules/generate') {
        writes.push(request.postDataJSON());
        return json({detail: 'Legacy generation is unavailable'}, 404);
      }
      const fixtures = {
        '/api/v1/time-slots': [],
        '/api/v1/courses': [{id: 'c1', is_active: true}],
        '/api/v1/student-groups': [{id: 'g1', is_active: true}],
        '/api/v1/instructors': [{id: 'i1', is_active: true}],
        '/api/v1/schedules': [{id: 's1'}, {id: 's2'}],
      };
      if (fixtures[path]) return json(fixtures[path]);
      return json({}, 404);
    });
    await page.goto('http://app.test/');
    await page.evaluate(() => {
      localStorage.setItem(TOKEN_KEY, 'synthetic-token'); tokenPayload = {role: 'admin'};
      document.getElementById('login-view').classList.add('hidden');
      document.getElementById('app-view').classList.remove('hidden');
      activeView = 'generate'; renderNavigation(); renderGenerateView();
    });
    await page.getByText('Timetable generation requires the current planning API.', {exact: false}).waitFor();
    assert.equal(await page.locator('textarea[name=assignments], #generate-form').count(), 0);
    assert.deepEqual(writes, [], 'The legacy screen must never generate or replace schedules.');
    for (const width of [1440, 768, 390]) {
      await page.setViewportSize({width, height: 900});
      for (const theme of ['light', 'dark']) {
        await page.evaluate(theme => stage2aApplyTheme(theme), theme);
        await page.waitForTimeout(400);
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${width} ${theme}`);
      }
    }
    assert.deepEqual(errors, []);
    console.log('PASS: legacy generation is unavailable without UUID forms or writes, including narrow and dark layouts.');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
