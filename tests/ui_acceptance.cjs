/* Offline UI acceptance. Run from repo root with PLAYWRIGHT_MODULE or installed playwright-core. */
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const assert = require('assert/strict');
const pw = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const output = path.resolve('docs/acceptance/ui-20261119');
fs.mkdirSync(output, { recursive: true });
const report = { date: '2026-11-19', browser: 'Edge / Playwright', viewport: '1440x960', checks: [], errors: [], network: [], warnings: [] };
let pageName = '';
function check(name, ok, actual) {
  report.checks.push({ page: pageName, name, pass: !!ok, actual });
  console.log(`${ok ? 'PASS' : 'FAIL'} [${pageName}] ${name}${actual === undefined ? '' : ' '+JSON.stringify(actual)}`);
  assert.ok(ok, name);
}
async function inspect(page, fn, arg) { return page.evaluate(({ source, arg }) => (new Function('cy', 'arg', 'return ('+source+')(cy,arg)'))(window.makoTrace.cy,arg), { source: fn.toString(), arg }); }
async function open(browser, name, options={}) {
  pageName = name;
  const p = await browser.newPage({viewport:{width:1440,height:960}, ...options});
  p.on('pageerror', e => {report.errors.push({page:name,error:e.stack||String(e)});console.error('PAGEERROR',name,e.stack||String(e));});
  p.on('console', m => {if(m.type()==='error') report.errors.push({page:name,error:m.text()});if(m.type()==='warning')report.warnings.push({page:name,warning:m.text()});});
  p.on('request', r => {if(/^https?:/.test(r.url()))report.network.push(r.url());});
  await p.goto(pathToFileURL(path.resolve('output/'+name+'.html')).href);
  await p.waitForFunction(()=>window.makoTrace && document.getElementById('status').textContent.includes('节点'));
  await p.locator('#layout').selectOption('forest');
  return p;
}
async function point(p,id) {
  await inspect(p,(cy,id)=>{const n=cy.$id(id),q=n.renderedPosition();if(q.x<20||q.y<20||q.x>cy.width()-20||q.y>cy.height()-20){cy.fit(n.closedNeighborhood().filter(e=>e.visible()),60);cy.zoom(Math.min(1.4,cy.zoom()));cy.center(n);}},id);
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  return inspect(p,(cy,id)=>{const q=cy.$id(id).renderedPosition(),r=cy.container().getBoundingClientRect();return {x:r.x+q.x,y:r.y+q.y};},id);
}
async function clickNode(p,id,twice=false) {const q=await point(p,id);await p.mouse[twice?'dblclick':'click'](q.x,q.y);await p.waitForTimeout(400);}
async function locate(p,text) {await p.locator('#search').fill(text);await p.locator('#search').press('Enter');await p.waitForTimeout(100);}
async function hoverNode(p,id) {const q=await point(p,id);await p.mouse.move(q.x,q.y);await p.waitForTimeout(100);return p.locator('#tip').innerText();}
async function hoverEdge(p,id,phrase) {
  await inspect(p,(cy,id)=>cy.fit(cy.$id(id).connectedNodes(),100),id);
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const points=await inspect(p,(cy,id)=>{const e=cy.$id(id),a=e.renderedSourceEndpoint(),b=e.renderedTargetEndpoint(),m=e.renderedMidpoint(),r=cy.container().getBoundingClientRect();const c={x:2*m.x-(a.x+b.x)/2,y:2*m.y-(a.y+b.y)/2};return [.5,.3,.7,.2,.8].map(t=>({x:r.x+(1-t)**2*a.x+2*(1-t)*t*c.x+t*t*b.x,y:r.y+(1-t)**2*a.y+2*(1-t)*t*c.y+t*t*b.y}));},id);
  for(const q of points){for(const [dx,dy] of [[0,0],[2,0],[-2,0],[0,2],[0,-2]]){await p.mouse.move(q.x+dx,q.y+dy);await p.waitForTimeout(70);const tip=await p.locator('#tip').innerText();if(tip.includes(phrase)&&await p.locator('#tip').isVisible())return tip;}}
  return '';
}
async function screenshot(p,name) {await p.mouse.move(1435,4);await p.screenshot({path:path.join(output,name+'.png')});}
async function single(browser) {
  const p=await open(browser,'calls_demo');
  await p.locator('#layout').selectOption('files');
  check('既有元素与默认开关',await inspect(p,cy=>cy.nodes().length===53 && cy.edges().length===57 && cy.nodes('[kind="ghost"]:visible').length===0 && cy.edges('[dkind]:visible').length===0));
  check('文件边框颜色有区分',await inspect(p,cy=>new Set(cy.nodes(':visible').map(n=>n.style('border-color'))).size===3));
  const first=await inspect(p,cy=>cy.nodes(':visible')[0].id());
  const tip=await hoverNode(p,first);
  check('函数悬停保留参数/控制结构/行号',['参数','控制结构','位置'].every(t=>tip.includes(t)),tip);
  await clickNode(p,first);
  check('点击高亮',await inspect(p,cy=>cy.nodes('.focus').length>0 && cy.elements('.faded').length>0));
  await clickNode(p,first);
  check('再次点击取消高亮',await inspect(p,cy=>cy.elements('.focus,.faded').length===0));
  await clickNode(p,first);
  const rect=await p.locator('#cy').boundingBox();await p.mouse.click(rect.x+5,rect.y+5);
  check('点击画布空白取消高亮',await inspect(p,cy=>cy.elements('.focus,.faded').length===0));
  await p.locator('#ghostToggle').check();await p.locator('#fitBtn').click();
  check('未定开关保留所有未定目标',await inspect(p,cy=>cy.nodes('[kind="ghost"]:visible').length===10));
  const ghost=await inspect(p,cy=>cy.nodes('[kind="ghost"]:visible')[0].id());
  const ghostTip=await hoverNode(p,ghost);check('未定悬停诚实且无 undefined',ghostTip.includes('未定调用')&&!ghostTip.includes('undefined'),ghostTip);
  await p.locator('#ghostToggle').uncheck();
  await p.locator('#dataToggle').check();
  check('数据开关保留所有数据边',await inspect(p,cy=>cy.edges('[dkind]:visible').length===40));
  const de=await inspect(p,cy=>cy.edges('[dkind]:visible').filter(e=>e.source().id()!==e.target().id())[0].id());
  const dt=await hoverEdge(p,de,'表达式');check('数据边悬停',dt.includes('表达式')&&dt.includes('行号'),dt);
  await p.locator('#fitBtn').click();await p.locator('#animateToggle').check();await p.waitForFunction(()=>Number(document.getElementById('flow').dataset.frames)>3);
  const frames=await p.locator('#flow').getAttribute('data-frames');await p.waitForTimeout(180);
  check('粒子逐帧前进且数量受限',Number(await p.locator('#flow').getAttribute('data-frames'))>Number(frames)&&Number(await p.locator('#flow').getAttribute('data-edges'))<=60);
  await screenshot(p,'data-animation');await p.locator('#animateToggle').uncheck();
  const stopped=await p.locator('#flow').getAttribute('data-frames');await p.waitForTimeout(120);check('动画可停止',await p.locator('#flow').getAttribute('data-frames')===stopped);
  await p.locator('#dataToggle').uncheck();await p.locator('#resetBtn').click();
  await locate(p,'parse_args');
  check('搜索 Enter 定位',await p.locator('#selectedName').innerText()==='app.py::parse_args');
  await clickNode(p,'app.py::parse_args',true);
  check('真实鼠标双击打开源码',await p.locator('#sourcePanel').isVisible());
  check('源码抽屉不被悬停卡遮挡',!(await p.locator('#tip').isVisible()));
  check('源码快照与行号',await p.locator('#sourceCode').innerText().then(t=>t.includes('def parse_args')&&t.includes('14')));
  check('定义范围高亮',await p.locator('#sourceCode .active').count()>0);
  await screenshot(p,'source');await p.keyboard.press('Escape');check('Esc 关闭源码',!(await p.locator('#sourcePanel').isVisible()));
  await p.locator('#search').fill('report.py');check('文件名搜索',await p.locator('#results button').count()===5);
  await p.locator('#searchOnly').check();check('搜索结果过滤',await inspect(p,cy=>cy.nodes(':visible').every(n=>n.data('file')==='report.py')));
  await p.locator('#search').fill('no-such-symbol-987');check('空结果可恢复',await p.locator('#empty').isVisible());
  await p.locator('#clearFilters').click();check('清除恢复',await inspect(p,cy=>cy.nodes(':visible').length===10));
  await p.locator('#legend [data-key="confidence"][data-value="resolved"]').click();check('可信度图例可筛选',await inspect(p,cy=>cy.edges(':visible').length===5&&cy.edges(':visible').every(e=>e.data('confidence')==='resolved')));
  await p.locator('#resetBtn').click();
  await p.locator('#overviewBtn').click();check('文件概览',await p.locator('#cards button').count()===3);
  await p.locator('#cards [data-file="report.py"]').click();check('聚合卡片展开文件',await inspect(p,cy=>cy.nodes(':visible').length===5&&cy.nodes(':visible').every(n=>n.data('file')==='report.py')));
  await p.locator('#resetBtn').click();await screenshot(p,'calls-demo');
  const zoom=await inspect(p,cy=>cy.zoom());await p.mouse.move(rect.x+rect.width/2,rect.y+rect.height/2);await p.mouse.wheel(0,-150);await p.waitForTimeout(250);check('真实滚轮缩放',await inspect(p,cy=>cy.zoom())!==zoom);
  const pan=await inspect(p,cy=>cy.pan());await p.mouse.move(rect.x+10,rect.y+30);await p.mouse.down();await p.mouse.move(rect.x+80,rect.y+90,{steps:8});await p.mouse.up();check('真实空白拖动平移',JSON.stringify(await inspect(p,cy=>cy.pan()))!==JSON.stringify(pan));
  await p.close();
}
async function large(browser) {
  const p=await open(browser,'chongfeng-dev');
  const actual=await p.evaluate(()=>({nodes:DATA.nodes.length,edges:DATA.edges.length,conditional:DATA.meta.summary.conditional,errors:DATA.errors.length,files:Object.keys(DATA.sources.new).length}));
  check('真实 852 节点 / 2847 边 / 1189 条件边',actual.nodes===852&&actual.edges===2847&&actual.conditional===1189&&actual.errors===0,actual);
  await p.locator('#overviewBtn').click();
  check('大图可打开文件概览与相关边模式',await p.locator('#overview').isVisible()&&await p.locator('#edgeMode').inputValue()==='related');
  await screenshot(p,'large-overview');
  const target=await p.evaluate(()=>{const counts={};DATA.edges.filter(e=>e.confidence==='resolved').forEach(e=>counts[e.source]=(counts[e.source]||0)+1);const id=Object.keys(counts).sort((a,b)=>counts[b]-counts[a])[0];return DATA.nodes.find(n=>n.id===id);});
  await locate(p,target.label);
  // A label may have multiple files; use its exact result when ambiguous.
  if(await p.locator('#selectedName').innerText()!==target.id){await p.locator('#search').fill(target.id);await p.locator('#search').fill(target.label);await p.locator('#results button').filter({hasText:target.file}).first().click();}
  check('大图搜索定位',await p.locator('#selectedName').innerText()===target.id,target.id);
  await p.locator('#focus1').click();
  const one=await inspect(p,cy=>cy.nodes(':visible').map(n=>n.id()));
  check('一跳邻域准确',await inspect(p,(cy,arg)=>{const root=cy.$id(arg.id),expected=root.closedNeighborhood().nodes().filter(n=>n.data('kind')!=='ghost');return JSON.stringify(expected.map(n=>n.id()).sort())===JSON.stringify(arg.one.sort());},{id:target.id,one}),one.length);
  await p.locator('#focus2').click();const two=await inspect(p,cy=>cy.nodes(':visible').length);check('二跳扩大且保留中心',two>=one.length&&await inspect(p,(cy,id)=>cy.$id(id).visible(),target.id),two);
  const neighbor=await inspect(p,(cy,id)=>cy.nodes(':visible').filter(n=>n.id()!==id)[0].id(),target.id);await clickNode(p,neighbor);
  check('局部沿链探索换中心',await p.evaluate(()=>state.focusRoot)===neighbor);
  await p.locator('#backBtn').click();check('上一步恢复中心',await p.evaluate(()=>state.focusRoot)===target.id);
  await p.locator('#exitFocus').click();check('退出局部恢复全部节点',await inspect(p,cy=>cy.nodes(':visible').length===852));
  await p.locator('#files button').nth(1).click();check('文件筛选保留该文件',await inspect(p,cy=>new Set(cy.nodes(':visible').map(n=>n.data('file'))).size===1));
  await p.locator('#resetBtn').click();await locate(p,target.label);await p.locator('#focus1').click();await p.locator('#edgeMode').selectOption('all');
  for(const layout of ['hierarchy','concentric','grid','cose','files']){const before=Number(await p.locator('#cy').getAttribute('data-layout-revision'));await p.locator('#layout').selectOption(layout);check('局部布局 '+layout,Number(await p.locator('#cy').getAttribute('data-layout-revision'))>before&&await p.locator('#cy').getAttribute('data-layout')===layout&&await inspect(p,cy=>cy.nodes(':visible').every(n=>Number.isFinite(n.position('x'))&&Number.isFinite(n.position('y')))));}
  await screenshot(p,'large-neighborhood');await p.locator('#layout').selectOption('hierarchy');await screenshot(p,'large-hierarchy');
  await p.locator('#exitFocus').click();await p.locator('#edgeMode').selectOption('all');await p.locator('#layout').selectOption('hierarchy');
  check('大图层级布局保留所有节点和确定边',await inspect(p,cy=>cy.nodes(':visible').length===852&&cy.edges(':visible').length===1031));
  await p.locator('#legend [data-key="external"]').click();check('已知外部筛选不冒充确定',await inspect(p,cy=>cy.edges(':visible').length===339&&cy.edges(':visible').every(e=>e.data('external')&&e.data('confidence')==='unresolved')));
  await p.locator('#animateToggle').check();check('JS/TS 无数据边时明确说明',Number(await p.locator('#flow').getAttribute('data-frames'))===0&&(await p.locator('#animationNote').innerText()).includes('没有已分析的数据边'));await p.locator('#animateToggle').uncheck();
  await p.locator('#resetBtn').click();await p.locator('#edgeMode').selectOption('related');await p.locator('#overviewBtn').click();await p.close();
}
async function notes(browser) {
  const p=await open(browser,'ui-guards');
  await p.locator('#ghostToggle').check();await p.locator('#legend [data-key="conditional"]').click();await p.locator('#layout').selectOption('hierarchy');
  check('条件筛选与虚线',await inspect(p,cy=>cy.edges(':visible').length===3&&cy.edges(':visible').every(e=>e.data('conditional')&&e.style('line-style')==='dashed')));
  const id=await inspect(p,cy=>cy.edges().filter(e=>e.data('lineno')===8&&e.data('conditional'))[0].id());
  await inspect(p,(cy,id)=>cy.fit(cy.$id(id).connectedNodes(),80),id);
  const tip=await hoverEdge(p,id,'执行条件');check('guards 结构化原行号与未定语义',tip.includes('执行条件：可选链 · 是分支')&&tip.includes('obj · L8')&&tip.includes('unresolved'),tip);
  await p.close();
}
async function diff(browser) {
  const p=await open(browser,'acceptance-diff');
  check('Diff 填色与删除虚线',await inspect(p,cy=>['added','modified','removed'].every((s,i)=>{const n=cy.nodes('[status="'+s+'"]')[0];return n.style('background-color')===['rgb(220,252,231)','rgb(254,249,195)','rgb(254,226,226)'][i]&&(s!=='removed'||n.style('border-style')==='dashed');})));
  await p.locator('#changesToggle').check();check('只看变更保留变更边端点',await inspect(p,cy=>cy.nodes(':visible').every(n=>n.data('status')!=='unchanged'||n.connectedEdges().some(e=>e.data('status')!=='unchanged'))));
  await p.locator('#legend [data-key="status"][data-value="removed"]').click();check('Diff 删除计数筛选与定位',await inspect(p,cy=>cy.nodes(':visible').some(n=>n.data('status')==='removed'))&&await p.locator('#selectedName').innerText().then(t=>t.includes('_parse_int')||t.includes('add_user')));
  await p.locator('#resetBtn').click();await locate(p,'_parse_int');await p.locator('#sourceBtn').click();
  check('删除函数默认旧源码',await p.locator('#sourceVersion').inputValue()==='old'&&(await p.locator('#sourceCode').innerText()).includes('def _parse_int'));
  await p.locator('#sourceVersion').selectOption('new');check('源码可切新版本',!(await p.locator('#sourceCode').innerText()).includes('def _parse_int'));
  await p.keyboard.press('Escape');await p.locator('#dataToggle').check();check('Diff 数据边与所有端点',await inspect(p,cy=>cy.edges('[dkind]:visible').length===45&&cy.edges().every(e=>e.source().length&&e.target().length)));
  await screenshot(p,'diff');await p.close();
}
async function reduced(browser) {
  const p=await open(browser,'calls_demo',{reducedMotion:'reduce'});await p.locator('#animateToggle').check();await p.waitForTimeout(200);
  check('减少动态效果偏好暂停动画',Number(await p.locator('#flow').getAttribute('data-frames'))===0&&(await p.locator('#animationNote').innerText()).includes('暂停'));
  await p.close();
}
(async()=>{
  let browser;
  try {browser=await pw.chromium.launch({channel:process.env.BROWSER_CHANNEL||'msedge',headless:true});const cases={single,large,notes,diff,reduced};for(const name of (process.env.UI_CASES||'single,large,notes,diff,reduced').split(','))await cases[name](browser);check('全程无页面错误',report.errors.length===0,report.errors);check('单文件无网络请求',report.network.length===0,report.network);}
  catch(e){report.failure=String(e);console.error(e);process.exitCode=1;}
  finally {if(browser)await browser.close();report.total=report.checks.length;report.failed=report.checks.filter(c=>!c.pass).length;fs.writeFileSync(path.join(output,'report.json'),JSON.stringify(report,null,2));console.log(`TOTAL ${report.total} / FAILED ${report.failed}`);}
})();
