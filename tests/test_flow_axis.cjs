const assert = require('assert/strict');
const axis = require('../src/makotrace/assets/flow_axis.js');
const nodes = ids => ids.map(id=>({id,label:id,kind:'function'}));
const edges = pairs => pairs.map(([source,target],i)=>({id:'e'+i,source,target,confidence:'resolved'}));
const chain = (ids,pairs,options) => axis.analyse(nodes(ids),edges(pairs),options);
let checks=0;
function check(name, fn) {fn();checks++;console.log('PASS '+name);}
check('a shortcut must not shorten the longest call chain',()=>{
  const n=nodes(['a','b','c','d']),e=edges([['a','b'],['b','c'],['c','d'],['a','d']]);
  const longest=axis.analyse(n,e), diameter=axis.analyse(n,e,{metric:'distance'});
  assert.equal(longest.length,4);assert.equal(longest.hops,3);
  assert.equal(diameter.length,3);assert.equal(diameter.hops,2);
  for(let i=1;i<diameter.route.length;i++)assert.ok(e.some(x=>x.source===diameter.route[i-1]&&x.target===diameter.route[i]));
});
check('branching chooses the deeper branch',()=>{
  const model=chain(['a','b','c','d','e'],[['a','b'],['a','c'],['c','d'],['d','e']]);
  assert.deepEqual(model.axisNodes,['a','c','d','e']);
});
check('cycles are one level, never an invented sequence through every member',()=>{
  const model=chain(['a','b','c'],[['a','b'],['b','a'],['b','c']]);
  assert.equal(model.length,2);assert.equal(model.loopGroups,1);assert.equal(model.axisNodes.length,3);
  assert.equal(model.cycleEdges.length,2);assert.equal(model.axisEdges.length,1);
  assert.equal(model.components[model.path[0]].members.length,2);
});
check('diameter stays finite in a directed cycle and preserves a real route',()=>{
  const model=chain(['a','b','c'],[['a','b'],['b','c'],['c','a']],{metric:'distance'});
  assert.equal(model.hops,2);assert.equal(new Set(model.route).size,3);
  assert.equal(model.path.length,1);
});
check('self recursion remains a cycle with zero inter-group calls',()=>{
  const model=chain(['a'],[['a','a']]);assert.equal(model.length,1);assert.equal(model.hops,0);assert.equal(model.loopGroups,1);
});
check('unresolved, possible and data relations cannot lengthen a certain axis',()=>{
  const n=[...nodes(['a','b','c','d']),{id:'ghost',kind:'ghost'},{id:'param',kind:'param'}];
  const e=[...edges([['a','b']]),{id:'x',source:'b',target:'c',confidence:'possible'},
    {id:'y',source:'c',target:'d',confidence:'unresolved'},{id:'z',source:'b',target:'d',confidence:'resolved',dkind:'param'},
    {id:'g',source:'b',target:'ghost',confidence:'unresolved'}];
  const model=axis.analyse(n,e);assert.equal(model.length,2);assert.equal(model.callCount,1);assert.deepEqual(model.axisNodes,['a','b']);
});
check('Diff cannot combine new and removed edges into a fictional route',()=>{
  const n=nodes(['a','b','c']),e=edges([['a','b'],['b','c']]);e[0].status='added';e[1].status='removed';
  assert.equal(axis.analyse(n,e).length,2);assert.equal(axis.analyse(n,e,{version:'old'}).length,2);
});
check('empty and disconnected graphs work deterministically',()=>{
  assert.equal(axis.analyse([],[]).length,0);
  const n=nodes(['a','b','x','y','z']),e=edges([['a','b'],['x','y'],['y','z']]);
  const a=axis.analyse(n,e),b=axis.analyse(n.slice().reverse(),e.slice().reverse());
  assert.deepEqual(a.axisNodes,['x','y','z']);assert.deepEqual(a.axisNodes,b.axisNodes);
  assert.equal(a.weakGroups.length,2);
});
check('geometry keeps a horizontal axis, branches above/below it, and cycle members apart',()=>{
  const n=nodes(['a','b','c','d','x','y']),e=edges([['a','b'],['b','c'],['c','d'],['a','x'],['x','y'],['y','x']]);
  const model=axis.analyse(n,e), p=axis.place(model,n,e);
  model.path.forEach(id=>assert.equal(p.boxes.find(b=>b.component===id).y,0));
  for(let i=1;i<model.path.length;i++)assert.ok(p.boxes.find(b=>b.component===model.path[i]).x>p.boxes.find(b=>b.component===model.path[i-1]).x);
  const branch=p.boxes.find(b=>model.components[b.component].members.includes('x'));
  assert.notEqual(branch.y,0);
  assert.notDeepEqual(p.positions.x,p.positions.y);
  assert.equal(new Set(Object.values(p.positions).map(q=>q.x+':'+q.y)).size,n.length);
});
check('deep input does not depend on the JavaScript recursion limit',()=>{
  const n=nodes(Array.from({length:12000},(_,i)=>String(i).padStart(5,'0')));
  const e=n.slice(1).map((v,i)=>({id:'e'+i,source:n[i].id,target:v.id,confidence:'resolved'}));
  assert.equal(axis.analyse(n,e).length,12000);
});
console.log('TOTAL '+checks+' / FAILED 0');
