/* Run after generating output/release-0.3.6-demo.html with current package assets. */
const assert = require('assert/strict');
const fs = require('fs');
const path = require('path');
const {spawnSync} = require('child_process');
const {pathToFileURL} = require('url');
const pw = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const out = path.resolve('docs/acceptance/release-0.3.6/ui');
fs.mkdirSync(out, {recursive:true});
const work = fs.mkdtempSync(path.resolve('output/search-acceptance-'));
const report = {checks:[], errors:[], network:[]};
function check(name, passed) {
  report.checks.push({name, passed:!!passed});
  console.log((passed ? 'PASS ' : 'FAIL ') + name);
  assert.ok(passed, name);
}
function symbol(file, label) {
  return {id:file+'::'+label, file, label, kind:'function', lineno:1, end_lineno:1, params:[], control:{}};
}
const nodes = [symbol('z.py','sve'), symbol('a.py','save'), symbol('b.py','solve'),
  symbol('save.py','run'), symbol('views.py','start'), symbol('notes.py','summarizeNote'),
  symbol('very/long/directory/name/z.py','advanceTime'), symbol('a.py','advanceTime.callback'),
  symbol('notes.py','保存设置'), symbol('markup.py','<img src=x onerror=alert(1)>'),
  ...Array.from({length:70}, (_,i)=>symbol('bulk.py','bulk'+String(i).padStart(2,'0')))];
const payload = {meta:{root:'search fixture',mode:'single',files:new Set(nodes.map(n=>n.file)).size,
  summary:{nodes:nodes.length,edges:0,confidence:{resolved:0,possible:0,unresolved:0}}},
  nodes, edges:[], ghosts:[], data_nodes:[], data_edges:[], errors:[], sources:{new:{}}};
const snapshot = path.join(work,'snapshot.json');
fs.writeFileSync(snapshot, JSON.stringify(payload));
const base = path.resolve('output/release-0.3.6-demo.html');
const html = fs.readFileSync(base,'utf8').replace(/const DATA = .*;\r?\n/, ()=>'const DATA = '+JSON.stringify(payload).replace(/<\//g,'<\\/')+';\n');
const pagePath = path.join(work,'search.html');
fs.writeFileSync(pagePath,html);
function query(text) {
  const result = spawnSync(process.env.PYTHON || 'python', ['-X','utf8','-m','makotrace.cli','query',snapshot,
    '--snapshot','--action','search','--text',text,'--fuzzy','--limit','100'], {encoding:'utf8'});
  assert.equal(result.status,0,result.stderr+result.stdout);
  return JSON.parse(result.stdout).data.symbols.map(n=>n.id).slice(0,60);
}
async function open(browser, file) {
  const page = await browser.newPage({viewport:{width:1200,height:850}});
  page.on('pageerror',e=>report.errors.push(String(e)));
  page.on('request',r=>{if(/^https?:/.test(r.url()))report.network.push(r.url());});
  await page.goto(pathToFileURL(file).href);
  await page.waitForFunction(()=>window.makoTrace && document.getElementById('cy').dataset.layout==='atlas');
  return page;
}
async function boundedTip(page) {
  return page.locator('#infoTip').evaluate(el=>{
    const r=el.getBoundingClientRect();
    return !el.hidden && el.parentElement===document.body && r.x>=7 && r.y>=7 && r.right<=innerWidth-7 && r.bottom<=innerHeight-7;
  });
}
(async()=>{
  let browser;
  try {
    browser=await pw.chromium.launch({channel:'msedge',headless:true});
    const page=await open(browser,pagePath);
    for(const text of ['sve','adtm','em','save','保设','SVE','::start','bulk','no-such-symbol']) {
      await page.locator('#search').fill(text);
      const actual=await page.locator('#results button[data-id]').evaluateAll(elements=>elements.map(e=>e.dataset.id));
      check('Browser and CLI agree: '+text,JSON.stringify(actual)===JSON.stringify(query(text)));
    }
    await page.locator('#search').fill('save');
    check('No cross-field match for start in views.py',await page.locator('#results button[data-id="views.py::start"]').count()===0);
    await page.locator('#search').fill('sve');
    check('Substring first; fuzzy results carry marker',await page.locator('#results button[data-id]').first().getAttribute('data-id')==='z.py::sve'
      && await page.locator('#results button[data-id="a.py::save"] .fuzzy-mark').count()===1);
    const expectedVisible=query('sve').sort();
    await page.locator('#searchOnly').check();
    check('Search-only filter retains fuzzy hits',await page.evaluate(found=>{
      const visible=makoTrace.cy.nodes(':visible').map(n=>n.id()).sort();
      return JSON.stringify(visible)===JSON.stringify(found);
    },expectedVisible));
    await page.locator('#search').fill('sve');
    await page.locator('#search').press('Enter');
    check('Enter selects a result rather than the help button',await page.evaluate(()=>makoTrace.state.selected==='z.py::sve'));
    await page.locator('#search').fill('no-such-symbol');
    await page.locator('#search').press('Enter');
    check('Empty search has no phantom selection',await page.locator('#results button[data-id]').count()===0
      && (await page.locator('#results').innerText()).includes('没有匹配'));
    const help=page.locator('#results .info-dot');
    await help.click();
    check('Search help opens without selecting a symbol',await boundedTip(page)
      && (await page.locator('#infoTip').innerText()).includes('模糊匹配'));
    await page.keyboard.press('Escape');
    check('Escape dismisses help',await page.locator('#infoTip').isHidden());
    await page.locator('#search').fill('img');
    check('Search labels render as text',await page.locator('#results img').count()===0
      && (await page.locator('#results button[data-id]').innerText()).includes('<img'));
    await page.screenshot({path:path.join(out,'search.png')});
    await page.close();

    const demo=await open(browser,base);
    const footer=demo.locator('.status-row .info-dot');
    await footer.hover();
    check('Footer help is beside the status and inside viewport',await boundedTip(demo)
      && await footer.evaluate(el=>{const r=el.getBoundingClientRect();return r.bottom>innerHeight-30;}));
    await demo.mouse.move(1100,5);
    await footer.focus();
    check('Keyboard focus shows help with visible outline',await boundedTip(demo)
      && await footer.evaluate(el=>parseFloat(getComputedStyle(el).outlineWidth)>0));
    await demo.keyboard.press('Tab');
    check('Leaving focus dismisses help',await demo.locator('#infoTip').isHidden());
    await demo.locator('#layout').selectOption('flow');
    await demo.setViewportSize({width:800,height:700});
    const sidebar=demo.locator('#axisPanel .info-dot');
    await sidebar.focus();
    check('Sidebar tooltip escapes scrolling panel and stays in viewport',await boundedTip(demo));
    await demo.screenshot({path:path.join(out,'sidebar-help.png')});
    await sidebar.evaluate(el=>el.dataset.tip='注意：<img src=x onerror=alert(1)>');
    await sidebar.hover();
    check('Tooltip content renders as plain text',await demo.locator('#infoTip img').count()===0
      && (await demo.locator('#infoTip').innerText()).includes('<img'));
    await demo.locator('#layout').selectOption('book');
    check('Reading mode hides footer help with its status',await demo.locator('.status-row').isHidden());
    await demo.locator('.book-caption .info-dot').focus();
    check('Reading caption help works on keyboard focus',await boundedTip(demo)
      && (await demo.locator('#infoTip').innerText()).includes('不代表先后'));
    check('No page errors or external requests',report.errors.length===0 && report.network.length===0);
  } catch(error) {
    report.failure=String(error.stack||error);
    console.error(error);
    process.exitCode=1;
  } finally {
    if(browser)await browser.close();
    report.passed=!report.failure;
    fs.writeFileSync(path.join(out,'report.json'),JSON.stringify(report,null,2)+'\n');
    console.log('TOTAL '+report.checks.length+' / PASSED '+report.passed);
  }
})();
