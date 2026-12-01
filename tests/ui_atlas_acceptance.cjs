const assert=require('assert/strict'),fs=require('fs'),path=require('path'),{pathToFileURL}=require('url');
const pw=require(process.env.PLAYWRIGHT_MODULE||'playwright-core'),out=path.resolve('docs/acceptance/project-atlas-20261121');fs.mkdirSync(out,{recursive:true});
const report={date:'2026-11-21',checks:[],errors:[],warnings:[],network:[],metrics:[]};let current;
function check(name,pass,actual){report.checks.push({page:current,name,pass:!!pass,actual});console.log((pass?'PASS ':'FAIL ')+current+' '+name);assert.ok(pass,name);}
async function open(b,name){current=name;const p=await b.newPage({viewport:{width:1440,height:1000}});
 p.on('pageerror',e=>report.errors.push(e.stack));p.on('console',m=>{if(m.type()==='error')report.errors.push(m.text());if(m.type()==='warning')report.warnings.push(m.text());});p.on('request',r=>{if(/^https?:/.test(r.url()))report.network.push(r.url());});
 await p.goto(pathToFileURL(path.resolve('output/'+name+'.html')).href);await p.waitForFunction(()=>window.makoTrace&&document.getElementById('cy').dataset.layout==='atlas');return p;}
async function shot(p,name){await p.mouse.move(1435,4);await p.screenshot({path:path.join(out,name+'.png')});}
async function choose(p,file){await p.locator('#fileChecks input[data-pick-file="'+file+'"]').check();}
(async()=>{let b;try{b=await pw.chromium.launch({channel:'msedge',headless:true});let p=await open(b,'calls_demo');
 check('默认综合图和常驻三文件勾选目录',await p.locator('#filePicker').isVisible()&&await p.locator('#fileChecks input:checked').count()===3&&await p.locator('#reading').isHidden());
 const files=await p.evaluate(()=>[...new Set(DATA.nodes.map(n=>n.file))].sort());
 await p.locator('#clearFilePickBtn').click();check('全不选为空且不残留关系',await p.locator('#empty').isVisible()&&await p.evaluate(()=>makoTrace.cy.elements(':visible').length===0));
 await choose(p,files[0]);check('单选仅显示该文件及内部边',await p.evaluate(f=>{const cy=makoTrace.cy;return cy.nodes(':visible').length>0&&cy.nodes(':visible').every(n=>n.data('file')===f)&&cy.edges(':visible').every(e=>e.source().data('file')===f&&e.target().data('file')===f);},files[0]));
 const pair=await p.evaluate(()=>{const n=new Map(DATA.nodes.map(n=>[n.id,n]));return DATA.edges.map(e=>({e,a:n.get(e.source),b:n.get(e.target)})).find(x=>x.a&&x.b&&x.a.file!==x.b.file);});
 await p.locator('#clearFilePickBtn').click();await choose(p,pair.a.file);await choose(p,pair.b.file);
 check('多选保留两个文件之间同一真实调用边',await p.evaluate(id=>makoTrace.cy.$id(id).visible()&&makoTrace.state.files.length===2,pair.e.id));
 check('未选文件及其边隐藏，范围计数明确',await p.evaluate(()=>makoTrace.cy.nodes(':visible').every(n=>makoTrace.state.files.includes(n.data('file'))))&&(await p.locator('#atlasScope').innerText()).includes('2 个所选文件'));
 await p.locator('#filePickSearch').fill(pair.a.file);check('目录搜索不改变勾选集合',await p.locator('#fileChecks input').count()===1&&await p.evaluate(()=>makoTrace.state.files.length===2));await p.locator('#filePickSearch').fill('');
 await p.locator('#mergeAllBtn').click();check('整个项目恢复全部文件和调用',await p.evaluate(()=>makoTrace.state.files===null&&makoTrace.cy.nodes(':visible').length===DATA.nodes.length));
 await p.locator('#backBtn').click();check('返回恢复上一次多文件集合',await p.evaluate(()=>makoTrace.state.files.length===2));await p.locator('#mergeAllBtn').click();
 const id=await p.evaluate(()=>DATA.nodes.find(n=>n.label==='main').id);await p.locator('#search').fill('main');await p.locator('#search').press('Enter');
 const point=await p.evaluate(id=>{const cy=makoTrace.cy,n=cy.$id(id);cy.zoom(1);cy.center(n);const q=n.renderedPosition(),r=cy.container().getBoundingClientRect();return{x:r.x+q.x,y:r.y+q.y};},id);
 await p.mouse.dblclick(point.x,point.y);check('圆点真实双击可读同源源码',await p.locator('#sourcePanel').isVisible()&&(await p.locator('#sourceCode').innerText()).includes('def main'));await p.locator('#closeSource').click();
 await p.locator('#focus1').click();check('综合图支持一跳邻域并可退出',await p.evaluate(()=>makoTrace.state.hops===1)&&await p.locator('#exitFocus').isEnabled());await p.locator('#exitFocus').click();
 await p.locator('#ghostToggle').check();check('未定/外部仍为虚线和独立箭头语义',await p.evaluate(()=>{const cy=makoTrace.cy;return cy.nodes(':visible').some(n=>n.data('kind')==='ghost'&&n.style('border-style')==='dashed')&&cy.edges(':visible').some(e=>e.data('external')&&e.style('target-arrow-shape')==='diamond');}));
 await p.locator('#dataToggle').check();await p.locator('#animateToggle').check();check('数据边和可选粒子动画保留',await p.evaluate(()=>makoTrace.cy.edges(':visible').some(e=>e.data('dkind'))&&makoTrace.cy.nodes(':visible').filter(n=>['param','var','attr','ret'].includes(n.data('kind'))).every(n=>n.style('shape')==='tag'&&n.style('label')===n.data('label')))&&await p.locator('#animateToggle').isChecked());
 await p.locator('#animateToggle').uncheck();await p.locator('#dataToggle').uncheck();await p.locator('#ghostToggle').uncheck();await p.locator('#resetBtn').click();await shot(p,'demo-merged');await p.close();
 for(const name of ['crystal-knowledge-notes-modern','chongfeng-dev']){p=await open(b,name);
 const m=await p.evaluate(()=>({nodes:DATA.nodes.length,calls:DATA.edges.length,visibleNodes:makoTrace.cy.nodes(':visible').length,visibleCalls:makoTrace.cy.edges(':visible').length,regions:makoTrace.atlas.regions.length,zoom:makoTrace.cy.zoom(),chain:makoTrace.axis.length}));report.metrics.push({page:name,...m});
 check('真实项目完整节点和确定调用均在综合图',m.nodes===m.visibleNodes&&m.visibleCalls>0,m);
 check('调用分区实际颜色不同',await p.evaluate(()=>new Set(makoTrace.atlas.regions.map(r=>makoTrace.cy.$id(r.members[0]).style('background-color'))).size>1));
 check('正常字号和全部坐标有效',await p.evaluate(()=>makoTrace.cy.zoom()>=.65&&makoTrace.cy.nodes(':visible').every(n=>n.style('shape')!=='round-rectangle'&&parseFloat(n.style('font-size'))>=14&&Number.isFinite(n.position('x'))&&Number.isFinite(n.position('y')))));
 await shot(p,name+'-readable');await p.locator('#fitBtn').click();const z=await p.evaluate(()=>makoTrace.cy.zoom());await shot(p,name+'-overview');await p.locator('#readableBtn').click();check('综合总览与可读字号均可使用',await p.evaluate(()=>makoTrace.cy.zoom())===1&&z<=1);
 await p.locator('#layout').selectOption('hierarchy');check('可切换原分层布局',await p.locator('#cy').getAttribute('data-layout')==='hierarchy');await p.locator('#layout').selectOption('atlas');check('切回综合图恢复全部调用边模式',await p.locator('#edgeMode').inputValue()==='all');await p.close();}
 p=await open(b,'acceptance-diff');check('Diff 颜色继续覆盖分区颜色',await p.evaluate(()=>makoTrace.cy.nodes(':visible').some(n=>n.data('status')==='added'&&n.style('border-color')==='rgb(22,163,74)')));await p.locator('#changesToggle').check();check('只看变更保留变更端点上下文',await p.evaluate(()=>makoTrace.cy.edges(':visible').every(e=>e.data('status')!=='unchanged')));await shot(p,'diff-merged');await p.close();
 check('页面无异常、警告或外部网络',!report.errors.length&&!report.warnings.length&&!report.network.length,{errors:report.errors,warnings:report.warnings,network:report.network});
 }catch(e){report.failure=e.stack;console.error(e);process.exitCode=1;}finally{if(b)await b.close();report.total=report.checks.length;report.failed=report.checks.filter(c=>!c.pass).length;fs.writeFileSync(path.join(out,'report.json'),JSON.stringify(report,null,2));console.log('TOTAL '+report.total+' / FAILED '+report.failed);}})();
