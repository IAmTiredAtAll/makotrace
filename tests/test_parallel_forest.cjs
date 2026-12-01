const assert=require('assert/strict'),fs=require('fs'),vm=require('vm');
const axis=require('../src/makotrace/assets/flow_axis.js'),forest=require('../src/makotrace/assets/parallel_forest.js');
const ctx={structuredClone};vm.createContext(ctx);vm.runInContext(fs.readFileSync('src/makotrace/assets/dagre.min.js','utf8'),ctx);
const nodes=ids=>ids.map(id=>({id,kind:'function'}));
const edges=pairs=>pairs.map(([source,target],i)=>({id:'e'+i,source,target,confidence:'resolved'}));
const model=(n,e,opts)=>forest.analyse(axis.analyse(n,e,opts),n,e,opts);
let checks=0;function check(name,fn){fn();checks++;console.log('PASS '+name);}
check('acyclic chains are not displaced by a longer condensed cycle route',()=>{
  const n=nodes(['a','b','c','x','y','z']),e=edges([['a','b'],['b','c'],['x','y'],['y','x'],['y','z']]),m=model(n,e);
  assert.equal(m.length,3);assert.deepEqual(m.entries[0].path,['a','b','c']);assert.equal(m.cycles.length,1);
  assert.ok(m.axisNodes.every(id=>!['x','y'].includes(id)));assert.deepEqual(m.cycleEdges,['e2','e3']);
});
check('parallel components each retain their own longest chain',()=>{
  const n=nodes(['a','b','c','x','y','alone']),e=edges([['a','b'],['b','c'],['x','y']]),m=model(n,e),p=forest.place(m,n,e,ctx.dagre);
  for(const g of m.groups.filter(g=>!g.isolated)) {const q=g.path.map(id=>p.positions[id]);assert.ok(q.every((v,i)=>v.y===q[0].y&&(!i||v.x>q[i-1].x)));}
  assert.notEqual(p.positions.a.y,p.positions.x.y);assert.equal(Object.keys(p.positions).length,n.length);assert.equal(p.engine,'Dagre 3.1.3');
});
check('shared callees stay single; every root has its own true longest path',()=>{
  const n=nodes(['a','b','c','d','e']),e=edges([['a','c'],['c','d'],['b','d'],['b','e']]);
  const m=model(n,e),b=model(n,e,{activeRoot:'b'}),p=forest.place(b,n,e,ctx.dagre);
  assert.equal(m.groups.length,1);assert.deepEqual(m.entries.find(e=>e.id==='a').path,['a','c','d']);
  assert.deepEqual(b.groups[0].path,['b','d']);assert.equal(Object.keys(p.positions).length,5);assert.equal(p.positions.b.y,p.positions.d.y);
  assert.ok(p.positions.a.x<p.positions.c.x&&p.positions.c.x<p.positions.d.x);
});
check('self recursion remains visible but is excluded from acyclic spines',()=>{
  const n=nodes(['a','b']),e=edges([['a','a'],['a','b']]),m=model(n,e),p=forest.place(m,n,e,ctx.dagre);
  assert.equal(m.cycles.length,1);assert.equal(m.length,1);assert.equal(m.axisNodes.includes('a'),false);assert.ok(p.positions.a&&p.positions.b);
});
check('uncertain and data edges cannot create a forest chain',()=>{
  const n=nodes(['a','b','c']),e=edges([['a','b'],['b','c']]);e[1].confidence='possible';
  e.push({id:'d',source:'b',target:'c',confidence:'resolved',dkind:'param'});assert.equal(model(n,e).length,2);
});
check('diff snapshots and empty filters retain their boundaries',()=>{
  const n=nodes(['a','b','c']),e=edges([['a','b'],['b','c']]);e[0].status='added';e[1].status='removed';
  assert.equal(model(n,e).length,2);assert.equal(model(n,e,{version:'old'}).length,2);
  assert.deepEqual(forest.place(model([],[]),[],[],ctx.dagre).positions,{});
});
check('input order does not change analysis or layout',()=>{
  const n=nodes(['a','b','c','d']),e=edges([['a','c'],['b','c'],['c','d']]),a=model(n,e),b=model(n.slice().reverse(),e.slice().reverse());
  assert.deepEqual(a,b);assert.deepEqual(forest.place(a,n,e,ctx.dagre).positions,forest.place(b,n,e,ctx.dagre).positions);
});
console.log('TOTAL '+checks+' / FAILED 0');
