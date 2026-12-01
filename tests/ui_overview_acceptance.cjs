const assert=require('assert/strict'),fs=require('fs'),path=require('path'),{pathToFileURL}=require('url');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const out=path.resolve('docs/acceptance/overview-20261124');fs.mkdirSync(out,{recursive:true});
const records=JSON.parse(fs.readFileSync('output/overview-acceptance/cases.json','utf8'));
const report={checks:[],errors:[],network:[],parity_cases:0};
function check(name,ok){report.checks.push({name,passed:!!ok});console.log((ok?'PASS ':'FAIL ')+name);assert.ok(ok,name);}
(async()=>{let browser;try{
  browser=await pw.chromium.launch({channel:'msedge',headless:true});
  for(const record of records){
    const page=await browser.newPage({viewport:{width:1200,height:900}});
    page.on('pageerror',e=>report.errors.push(String(e)));page.on('request',r=>{if(/^https?:/.test(r.url()))report.network.push(r.url());});
    await page.goto(pathToFileURL(path.resolve('output/overview-acceptance/'+record.name+'.html')).href);
    await page.waitForFunction(()=>window.makoOverview);
    check(record.name+': default Chinese and at most ten nodes',await page.locator('#overviewTree li').count()<=10&&await page.evaluate(()=>makoOverview.view.language==='zh'));
    for(const expected of record.cases){
      const actual=await page.evaluate(v=>MakoOverview.project(OVERVIEW_MODEL,v.limit,v.language,v.focus),expected);
      assert.deepEqual(actual,expected,'Python/JS parity: '+record.name+' '+expected.focus+' '+expected.limit+' '+expected.language);
      report.parity_cases++;
    }
    check(record.name+': Python and browser projections agree',true);
    const expandable=await page.locator('#overviewTree li').evaluateAll(elements=>elements.find(e=>{
      const n=makoOverview.view.nodes.find(n=>n.id===e.dataset.node);return n.expand&&n.expand!==makoOverview.view.focus;
    })?.dataset.node);
    if(expandable){
      await page.locator('li[data-node="'+expandable+'"] > .tree-row > .node-label').click();
      check(record.name+': clicking expands within ten nodes',await page.locator('#overviewTree li').count()<=10&&await page.locator('#back').isEnabled());
      await page.locator('#back').click();check(record.name+': back restores project',await page.evaluate(()=>makoOverview.view.focus==='project'));
    }
    await page.locator('#limit').fill('3');await page.locator('#limit').press('Tab');
    check(record.name+': configured limit is enforced',await page.locator('#overviewTree li').count()<=3);
    await page.locator('#limit').fill('2');await page.locator('#limit').press('Tab');
    const more=page.locator('.more-button').first();
    if(await more.count()){
      const before=await page.evaluate(()=>makoOverview.view.focus);await more.click();
      check(record.name+': two-node paging advances instead of folding into itself',await page.locator('#overviewTree li').count()<=2&&await page.evaluate(old=>makoOverview.view.focus!==old,before));
      await page.locator('#home').click();
    }
    await page.locator('#limit').fill('10');await page.locator('#limit').press('Tab');
    await page.locator('#language').selectOption('en');
    check(record.name+': optional English switch',await page.evaluate(()=>makoOverview.view.language==='en'));
    await page.locator('#language').selectOption('zh');
    const details=page.locator('.evidence-button').first();
    if(await details.count()){
      await details.click();check(record.name+': evidence opens with original symbol identities',await page.locator('#evidence').isVisible()&&(await page.locator('#evidenceBody').textContent()).includes('::'));
      await page.locator('#closeEvidence').click();
    }
    await page.locator('#download').click();
    const copied=JSON.parse(await page.locator('#aiOutput').inputValue());
    check(record.name+': AI export remains bounded and excludes source payload',copied.nodes.length<=10&&!copied.sources&&!copied.groups&&!copied.members&&copied.language==='zh');
    await page.locator('#limit').fill('3');await page.locator('#limit').press('Tab');
    check(record.name+': changing view clears stale AI preview and copy status',await page.locator('#aiOutput').isHidden()
      && await page.locator('#aiOutput').inputValue()==='' && await page.locator('#copyStatus').innerText()==='');
    await page.locator('#limit').fill('10');await page.locator('#limit').press('Tab');
    await page.evaluate(()=>{document.getElementById('aiOutput').hidden=true;document.getElementById('copyStatus').textContent='';});
    for(const width of [1200,736,360]){
      await page.setViewportSize({width,height:900});
      check(record.name+': no horizontal clipping at '+width,await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      if(width===1200||width===360)await page.screenshot({path:path.join(out,record.name+'-'+width+'.png'),fullPage:true});
    }
    await page.close();
  }
  check('No page errors and no external network',!report.errors.length&&!report.network.length);
}catch(error){report.failure=String(error.stack||error);console.error(error);process.exitCode=1;}finally{
  if(browser)await browser.close();report.passed=!report.failure;fs.writeFileSync(path.join(out,'report.json'),JSON.stringify(report,null,2));
  console.log('TOTAL '+report.checks.length+'; PARITY '+report.parity_cases+'; PASSED '+report.passed);
}})();
