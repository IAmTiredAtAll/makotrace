const assert=require('assert/strict'),fs=require('fs'),vm=require('vm');
const atlas=require('../src/makotrace/assets/project_atlas.js');
const ctx={structuredClone};vm.createContext(ctx);vm.runInContext(fs.readFileSync('src/makotrace/assets/dagre.min.js','utf8'),ctx);
const ns=ids=>ids.map(id=>({id,kind:'function'}));
const es=pairs=>pairs.map(([source,target],i)=>({id:'e'+i,source,target,confidence:'resolved'}));
let total=0;function check(name,fn){fn();total++;console.log('PASS '+name);}
check('shared callees stay single and cross-file calls stay connected',()=>{
 const n=ns(['a','b','c','d','alone']),e=es([['a','c'],['b','c'],['c','d']]),p=atlas.place(n,e,ctx.dagre,{axisNodes:['a','c','d']});
 assert.equal(p.regions.length,2);assert.equal(Object.keys(p.positions).length,n.length);
 const q=['a','c','d'].map(id=>p.positions[id]);assert.ok(q.every((v,i)=>v.y===q[0].y&&(!i||v.x>q[i-1].x)));
 assert.equal(new Set(Object.values(p.positions).map(q=>q.x+','+q.y)).size,n.length);
});
check('cycles, parallel calls and self recursion terminate without changing input',()=>{
 const n=ns(['a','b','c']),e=es([['a','b'],['b','a'],['a','a'],['a','b'],['b','c']]),before=JSON.stringify({n,e}),p=atlas.place(n,e,ctx.dagre);
 assert.ok(Object.values(p.positions).every(q=>Number.isFinite(q.x)&&Number.isFinite(q.y)));
 assert.equal(JSON.stringify({n,e}),before);assert.equal(p.regions.length,1);
});
check('unknown targets and data nodes never merge independent known regions',()=>{
 const n=[...ns(['a','b']),{id:'g',kind:'ghost'},{id:'p',kind:'param',owner:'a'}],e=[...es([['a','g'],['b','g']]),{id:'data',source:'a',target:'p',dkind:'param'}];
 const p=atlas.place(n,e,ctx.dagre);assert.equal(p.regions.length,2);assert.equal(Object.keys(p.positions).length,4);
 const points=Object.values(p.positions);assert.equal(new Set(points.map(q=>q.x+','+q.y)).size,4);
});
check('empty selection and reordered input give stable results',()=>{
 assert.deepEqual(atlas.place([],[],ctx.dagre).positions,{});
 const n=ns(['a','b','c','d']),e=es([['a','c'],['b','c'],['c','d']]);
 assert.deepEqual(atlas.place(n,e,ctx.dagre),atlas.place(n.slice().reverse(),e.slice().reverse(),ctx.dagre));
});
console.log('TOTAL '+total+' / FAILED 0');
