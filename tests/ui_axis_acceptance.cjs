const assert=require('assert/strict');
const fs=require('fs');
const path=require('path');
const {pathToFileURL}=require('url');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const out=path.resolve('docs/acceptance/flow-axis-20261119');
fs.mkdirSync(out,{recursive:true});
const report={checks:[],errors:[],network:[],warnings:[]};let current;
function check(name,ok,actual){report.checks.push({page:current,name,pass:!!ok,actual});console.log((ok?'PASS ':'FAIL ')+current+' '+name+(actual===undefined?'':' '+JSON.stringify(actual)));assert.ok(ok,name);}
async function open(browser,name){current=name;const p=await browser.newPage({viewport:{width:1440,height:960}});
  p.on('pageerror',e=>{report.errors.push({page:name,error:e.stack||String(e)});console.error(e);});
  p.on('console',m=>{if(m.type()==='error')report.errors.push({page:name,error:m.text()});if(m.type()==='warning')report.warnings.push({page:name,warning:m.text()});});
  p.on('request',r=>{if(/^https?:/.test(r.url()))report.network.push(r.url());});
  await p.goto(pathToFileURL(path.resolve('output/'+name+'.html')).href);
  await p.waitForFunction(()=>window.makoTrace&&document.getElementById('cy').dataset.layout==='atlas');await p.locator('#layout').selectOption('flow');return p;}
async function draw(p,name){await p.mouse.move(1435,5);await p.screenshot({path:path.join(out,name+'.png')});}
async function fixture(browser){const p=await open(browser,'axis-demo');
  check('切换到原最长总主轴',await p.locator('#layout').inputValue()==='flow'&&await p.locator('#axisMetric').inputValue()==='chain');
  const initial=await p.evaluate(()=>({length:makoTrace.axis.length,hops:makoTrace.axis.hops,ids:makoTrace.axis.axisNodes}));
  check('捷径仍保留五层主干',initial.length===5&&initial.hops===4,initial);
  check('主干从左到右共线',await p.evaluate(()=>{const cy=makoTrace.cy,a=makoTrace.axis.axisNodes.map(id=>cy.$id(id).position());return a.every((q,i)=>q.y===a[0].y&&(!i||q.x>a[i-1].x));}));
  check('主轴步骤有序',await p.locator('#axisSteps button').count()===5);
  await p.locator('#axisSteps button').last().click();check('步骤定位可查看源码',(await p.locator('#selectedName').innerText()).endsWith('::notify')&&!(await p.locator('#sourceBtn').isDisabled()));
  await p.locator('#edgeMode').selectOption('related');
  check('仅相关边也保留整条主干',await p.evaluate(()=>makoTrace.axis.axisEdges.every(id=>makoTrace.cy.$id(id).visible())&&makoTrace.axis.length===5));
  await p.locator('#ghostToggle').check();check('未定分支不改变主干',await p.evaluate(()=>makoTrace.axis.length===5&&makoTrace.axis.axisNodes.every(id=>makoTrace.cy.$id(id).data('kind')!=='ghost')));
  await p.locator('#dataToggle').check();check('数据节点不改变主轴层数',await p.evaluate(()=>makoTrace.axis.length===5&&makoTrace.cy.nodes(':visible').some(n=>n.data('kind')==='param')));
  await p.locator('#dataToggle').uncheck();await p.locator('#ghostToggle').uncheck();
  await p.locator('#axisMetric').selectOption('distance');check('最远最短路与最长链区分',await p.evaluate(()=>makoTrace.axis.length===4&&makoTrace.axis.hops===3));
  await p.locator('#axisMetric').selectOption('chain');await p.locator('#fitAxisBtn').click();await draw(p,'shortcut-main-axis');
  await p.locator('#search').fill('cycle_');await p.locator('#searchOnly').check();
  check('循环只计一层并显示两函数',await p.evaluate(()=>makoTrace.axis.length===1&&makoTrace.axis.loopGroups===1&&makoTrace.axis.axisNodes.length===2));
  check('循环真实回边保留',await p.evaluate(()=>makoTrace.axis.cycleEdges.length===2&&makoTrace.axis.cycleEdges.every(id=>makoTrace.cy.$id(id).visible())));
  check('循环组文字明确',await p.locator('#axisSteps').innerText().then(t=>t.includes('循环组')));await draw(p,'cycle-group');
  await p.locator('#search').fill('no-such-function');check('空筛选可恢复',await p.locator('#empty').isVisible());await p.locator('#clearFilters').click();
  await p.locator('#layout').selectOption('files');check('旧布局可切回且去除主干样式',await p.locator('#axisPanel').isHidden()&&await p.evaluate(()=>makoTrace.cy.elements('.axis-node,.axis-edge').length===0));
  await p.locator('#layout').selectOption('flow');check('返回主轴重算成功',await p.evaluate(()=>makoTrace.axis.length===5));await p.close();}
async function real(browser,name){const p=await open(browser,name);await p.locator('#layout').selectOption('flow');
  const summary=await p.evaluate(()=>({functions:DATA.nodes.length,calls:DATA.edges.length,levels:makoTrace.axis.length,axisFunctions:makoTrace.axis.axisNodes.length,cycles:makoTrace.axis.loopGroups,knownCalls:makoTrace.axis.callCount}));
  check('真实项目主轴计算',summary.levels>1&&summary.axisFunctions>=summary.levels,summary);
  check('主轴确定且坐标有效',await p.evaluate(()=>{const m=makoTrace,cy=m.cy;return m.axis.axisNodes.every(id=>{const n=cy.$id(id),q=n.position();return n.data('kind')!=='ghost'&&Number.isFinite(q.x)&&Number.isFinite(q.y);})&&m.axis.axisEdges.every(id=>cy.$id(id).data('confidence')==='resolved');}));
  check('真实项目以最长主轴为横轴',await p.evaluate(()=>{const m=makoTrace,b=m.axis.path.map(id=>m.axis.components[id].members).map(ids=>{const q=m.cy.collection(ids.map(id=>m.cy.$id(id))).boundingBox();return{x:(q.x1+q.x2)/2,y:(q.y1+q.y2)/2};});return b.every((q,i)=>Math.abs(q.y-b[0].y)<1&&(!i||q.x>b[i-1].x));}));
  check('初始视口从主轴入口开始且标签可读',await p.evaluate(()=>{const m=makoTrace,n=m.cy.$id(m.axis.axisNodes[0]),q=n.renderedPosition();return m.cy.zoom()>=.8&&q.x>0&&q.x<m.cy.width()&&q.y>0&&q.y<m.cy.height();}));
  await draw(p,name+'-axis');
  await p.locator('#edgeMode').selectOption('all');const first=await p.evaluate(()=>makoTrace.axis.length);await p.locator('#edgeMode').selectOption('related');
  check('密度不改变最长层级',await p.evaluate(()=>makoTrace.axis.length)===first);
  await p.locator('#axisMetric').selectOption('distance');check('最远最短路可切换',await p.evaluate(()=>makoTrace.axis.metric==='distance'&&makoTrace.axis.length>1));
  await p.locator('#axisMetric').selectOption('chain');await p.locator('#fitAxisBtn').click();
  const counts=await p.evaluate(()=>({nodes:DATA.nodes.length,edges:DATA.edges.length}));
  check('原始数据未删改',counts.nodes===summary.functions&&counts.edges===summary.calls);
  await p.close();}
(async()=>{let browser;try{browser=await pw.chromium.launch({channel:'msedge',headless:true});await fixture(browser);await real(browser,'crystal-knowledge-notes-modern');await real(browser,'chongfeng-dev');check('无页面异常',report.errors.length===0,report.errors);check('无网络请求',report.network.length===0,report.network);}catch(e){report.failure=String(e);console.error(e);process.exitCode=1;}finally{if(browser)await browser.close();report.total=report.checks.length;report.failed=report.checks.filter(c=>!c.pass).length;fs.writeFileSync(path.join(out,'report.json'),JSON.stringify(report,null,2));console.log('TOTAL '+report.total+' / FAILED '+report.failed);}})();
