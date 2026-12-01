const assert=require('assert/strict'),fs=require('fs'),path=require('path'),{pathToFileURL}=require('url');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright-core');
const out=path.resolve('docs/acceptance/parallel-forest-20261120');fs.mkdirSync(out,{recursive:true});
const report={date:'2026-11-20',checks:[],errors:[],warnings:[],network:[],metrics:[]};let current;
function check(name,pass,actual){report.checks.push({page:current,name,pass:!!pass,actual});console.log((pass?'PASS ':'FAIL ')+current+' '+name);assert.ok(pass,name);}
async function open(b,name){current=name;const p=await b.newPage({viewport:{width:1440,height:960}});
  p.on('pageerror',e=>report.errors.push({page:name,error:e.stack}));p.on('console',m=>{if(m.type()==='error')report.errors.push({page:name,error:m.text()});if(m.type()==='warning')report.warnings.push({page:name,warning:m.text()});});
  p.on('request',r=>{if(/^https?:/.test(r.url()))report.network.push(r.url());});
  await p.goto(pathToFileURL(path.resolve('output/'+name+'.html')).href);await p.waitForFunction(()=>window.makoTrace&&document.getElementById('cy').dataset.layout==='atlas');await p.locator('#layout').selectOption('forest');return p;
}
async function shot(p,name){await p.mouse.move(1435,4);await p.screenshot({path:path.join(out,name+'.png')});}
async function fixture(b){const p=await open(b,'axis-demo');
  check('切换平行调用树并内嵌 Dagre',await p.locator('#layout').inputValue()==='forest'&&await p.evaluate(()=>dagre.version==='3.1.3'));
  check('无环最长链五函数且循环另外列出',await p.evaluate(()=>makoTrace.forest.length===5&&makoTrace.forest.cycles.length===1&&makoTrace.forest.axisNodes.every(id=>!id.includes('cycle_'))));
  check('全部分区主干各自横向共线',await p.evaluate(()=>makoTrace.forest.groups.every(g=>{const ps=g.path.map(id=>makoTrace.cy.$id(id).position());return ps.every((q,i)=>q.y===ps[0].y&&(!i||q.x>ps[i-1].x));})));
  await p.locator('#edgeMode').selectOption('related');check('密度保留各主干及循环真实边',await p.evaluate(()=>[...makoTrace.forest.axisEdges,...makoTrace.forest.cycleEdges].every(id=>makoTrace.cy.$id(id).visible())));
  await p.locator('[data-cycle]').click();check('循环组可单独定位且坐标有效',await p.evaluate(()=>makoTrace.forest.cycles[0].members.every(id=>{const q=makoTrace.cy.$id(id).renderedPosition();return q.x>0&&q.y>0&&q.x<makoTrace.cy.width()&&q.y<makoTrace.cy.height();})));
  await shot(p,'cycle-region');await p.locator('[data-forest-root]').first().click();
  await p.locator('#forestSteps button').first().click();await p.locator('#sourceBtn').click();check('主干步骤保留源码操作',await p.locator('#sourcePanel').isVisible()&&(await p.locator('#sourceCode').innerText()).includes('def start'));
  await p.locator('#closeSource').click();await p.locator('#ghostToggle').check();await p.locator('#dataToggle').check();check('未定与数据开关不扩大确定主干',await p.evaluate(()=>makoTrace.forest.length===5));
  await p.locator('#search').fill('cycle_');await p.locator('#searchOnly').check();check('仅循环筛选没有虚构无环链',await p.evaluate(()=>makoTrace.forest.length===0&&makoTrace.forest.cycles.length===1));
  await p.locator('#search').fill('no-such-symbol');check('空集安全',await p.locator('#empty').isVisible());await p.locator('#clearFilters').click();
  await p.locator('#layout').selectOption('flow');check('原缩环总主轴仍可切回',await p.evaluate(()=>makoTrace.axis.length===5)&&await p.locator('#forestPanel').isHidden());await p.close();
}
async function real(b,name){const p=await open(b,name);await p.locator('#layout').selectOption('forest');
  const m=await p.evaluate(()=>({functions:DATA.nodes.length,calls:DATA.edges.length,regions:makoTrace.forest.groups.filter(g=>!g.isolated).length,
    cycles:makoTrace.forest.cycles.length,longest:makoTrace.forest.length,entries:makoTrace.forest.entries.filter(e=>e.length>1).length,
    layoutMs:Number(document.getElementById('cy').dataset.layoutMs),htmlEngine:makoTrace.forestPlacement.engine}));report.metrics.push({page:name,...m});
  check('真实图分区并保留全部节点',await p.evaluate(()=>makoTrace.forest.groups.filter(g=>!g.isolated).length>1&&makoTrace.cy.nodes().length===DATA.nodes.length+DATA.ghosts.length+(DATA.data_nodes||[]).length),m);
  check('每个分区主轴从左至右且无环',await p.evaluate(()=>{const m=makoTrace;return m.forest.groups.every(g=>{const ps=g.path.map(id=>m.cy.$id(id).position());return ps.every((q,i)=>q.y===ps[0].y&&(!i||q.x>ps[i-1].x))&&g.path.every(id=>!m.axis.components[m.axis.nodeComponent[id]].cyclic);});}));
  check('全部可见节点坐标有效且函数未复制',await p.evaluate(()=>makoTrace.cy.nodes(':visible').every(n=>Number.isFinite(n.position('x'))&&Number.isFinite(n.position('y')))&&makoTrace.cy.nodes().map(n=>n.id()).length===new Set(makoTrace.cy.nodes().map(n=>n.id())).size));
  check('不同调用分区颜色不同',await p.evaluate(()=>{const m=makoTrace,gs=m.forest.groups.filter(g=>!g.isolated);return new Set(gs.map(g=>m.cy.$id(g.members[0]).scratch('treeColor'))).size===gs.length;}));
  await p.locator('#fitBtn').click();await shot(p,name+'-overview');
  const root=await p.locator('[data-forest-root]').nth(1).getAttribute('data-forest-root');await p.locator('[data-forest-root]').nth(1).click();
  check('另一入口的最长链成为横轴',await p.evaluate(root=>{const m=makoTrace,e=m.forest.entries.find(e=>e.id===root),g=m.forest.groups[e.group];return m.state.forestRoot===root&&JSON.stringify(g.path)===JSON.stringify(e.path)&&g.path.every(id=>m.cy.$id(id).position('y')===m.cy.$id(root).position('y'));},root));
  await shot(p,name+'-entry');const before=await p.evaluate(()=>makoTrace.forest.length);await p.locator('#edgeMode').selectOption('related');check('密度不改变无环最长链',await p.evaluate(()=>makoTrace.forest.length)===before);
  if(name.startsWith('crystal')){
    check('Crystal 三函数无环链确实存在',await p.evaluate(()=>makoTrace.forest.entries.some(e=>e.id.endsWith('::setup.onNodeMouseDown')&&e.length===3)));
    const id=await p.evaluate(()=>DATA.nodes.find(n=>n.id.endsWith('::setup.onNodeMouseDown')).id);await p.locator('#search').fill('onNodeMouseDown');await p.locator('#search').press('Enter');
    const q=await p.evaluate(id=>{const cy=makoTrace.cy,p=cy.$id(id).renderedPosition(),r=cy.container().getBoundingClientRect();return{x:p.x+r.x,y:p.y+r.y};},id);await p.mouse.dblclick(q.x,q.y);await p.waitForFunction(()=>!document.getElementById('sourcePanel').hidden);
    check('真实双击仍打开源码',await p.locator('#sourceTitle').innerText()===id);await p.locator('#closeSource').click();
  }
  check('原始 payload 未改写',await p.evaluate(()=>({n:DATA.nodes.length,e:DATA.edges.length})).then(c=>c.n===m.functions&&c.e===m.calls));await p.close();
}
(async()=>{let b;try{b=await pw.chromium.launch({channel:'msedge',headless:true});await fixture(b);await real(b,'crystal-knowledge-notes-modern');await real(b,'chongfeng-dev');check('无页面异常或控制台错误',!report.errors.length,report.errors);check('离线零网络请求',!report.network.length,report.network);}catch(e){report.failure=e.stack;console.error(e);process.exitCode=1;}finally{if(b)await b.close();report.total=report.checks.length;report.failed=report.checks.filter(c=>!c.pass).length;fs.writeFileSync(path.join(out,'report.json'),JSON.stringify(report,null,2));console.log('TOTAL '+report.total+' / FAILED '+report.failed);}})();
