/* Parallel acyclic call regions; shared functions are never duplicated. */
(function(root) {
  "use strict";
  const cmp=(a,b)=>a<b?-1:a>b?1:0;
  function analyse(base,nodes,edges,options={}) {
    const excluded=base.version==="old"?"added":"removed";
    const cycles=base.components.filter(c=>c.cyclic);
    const ids=base.components.filter(c=>!c.cyclic).flatMap(c=>c.members).sort(cmp);
    const known=new Set(ids), adj=new Map(ids.map(id=>[id,new Set()])), back=new Map(ids.map(id=>[id,new Set()]));
    const calls=edges.filter(e=>!e.dkind&&e.confidence==="resolved"&&e.status!==excluded
      &&Object.hasOwn(base.nodeComponent,e.source)&&Object.hasOwn(base.nodeComponent,e.target)).slice().sort((a,b)=>cmp(a.id,b.id));
    const links=new Map();
    calls.forEach(e=>{if(known.has(e.source)&&known.has(e.target)) {
      adj.get(e.source).add(e.target);back.get(e.target).add(e.source);
      const key=JSON.stringify([e.source,e.target]);
      if(!links.has(key)||cmp(e.id,links.get(key))<0)links.set(key,e.id);
    }});
    const degree=new Map(ids.map(id=>[id,back.get(id).size]));
    const queue=ids.filter(id=>!degree.get(id)), topo=[];
    for(let h=0;h<queue.length;h++) {const id=queue[h];topo.push(id);
      for(const n of [...adj.get(id)].sort(cmp)) {degree.set(n,degree.get(n)-1);if(!degree.get(n))queue.push(n);}}
    const depth=new Map(), next=new Map();
    for(let i=topo.length-1;i>=0;i--) {const id=topo[i];depth.set(id,1);
      for(const n of [...adj.get(id)].sort(cmp))if(1+depth.get(n)>depth.get(id)) {depth.set(id,1+depth.get(n));next.set(id,n);}}
    const route=id=>{const path=[];for(let n=id;n!==undefined;n=next.get(n))path.push(n);return path;};
    const seen=new Set(), groups=[];
    for(const start of ids) {if(seen.has(start))continue;
      const members=[start];seen.add(start);
      for(let h=0;h<members.length;h++)for(const n of [...adj.get(members[h]),...back.get(members[h])])if(!seen.has(n)){seen.add(n);members.push(n);}
      members.sort(cmp);
      const roots=members.filter(id=>!back.get(id).size).sort((a,b)=>depth.get(b)-depth.get(a)||cmp(a,b));
      const entry=roots.includes(options.activeRoot)?options.activeRoot:roots[0];
      groups.push({members,roots,path:route(entry),longest:depth.get(roots[0]),isolated:members.length===1});
    }
    groups.sort((a,b)=>b.longest-a.longest||b.members.length-a.members.length||cmp(a.members[0],b.members[0]));
    groups.forEach((g,i)=>{g.id=i;});
    const entries=groups.flatMap(g=>g.roots.map(id=>({id,group:g.id,path:route(id),length:depth.get(id)})))
      .sort((a,b)=>b.length-a.length||cmp(a.id,b.id));
    const axisNodes=groups.flatMap(g=>g.path), axisEdges=groups.flatMap(g=>g.path.slice(1).map((id,i)=>links.get(JSON.stringify([g.path[i],id]))));
    const cycleEdges=calls.filter(e=>base.nodeComponent[e.source]===base.nodeComponent[e.target]
      &&base.components[base.nodeComponent[e.source]].cyclic).map(e=>e.id);
    return {groups,entries,cycles,axisNodes,axisEdges,cycleEdges,version:base.version,
      length:Math.max(0,...groups.map(g=>g.longest)),callCount:calls.length,
      acyclicCalls:calls.filter(e=>known.has(e.source)&&known.has(e.target))};
  }
  function place(model,nodes,edges,engine) {
    const positions={},regions=[];let top=0;
    const Graph=engine.Graph||(engine.graphlib&&engine.graphlib.Graph);
    model.groups.filter(g=>!g.isolated).forEach(g=>{
      const graph=new Graph().setGraph({rankdir:"LR",ranker:"longest-path",nodesep:40,ranksep:80,marginx:0,marginy:0}).setDefaultEdgeLabel(()=>({}));
      g.members.forEach(id=>graph.setNode(id,{width:240,height:64}));
      const members=new Set(g.members), spine=new Set(g.path.slice(1).map((id,i)=>JSON.stringify([g.path[i],id])));
      model.acyclicCalls.forEach(e=>{if(members.has(e.source)&&members.has(e.target))graph.setEdge(e.source,e.target,{weight:spine.has(JSON.stringify([e.source,e.target]))?10:1});});
      engine.layout(graph);
      const stations=g.path.map(id=>graph.node(id)).sort((a,b)=>a.x-b.x);
      const baseline=x=>{
        if(x<=stations[0].x)return stations[0].y;
        for(let i=1;i<stations.length;i++)if(x<=stations[i].x) {const a=stations[i-1],b=stations[i];return a.y+(b.y-a.y)*(x-a.x)/(b.x-a.x);}
        return stations[stations.length-1].y;
      };
      const local=g.members.map(id=>{const p=graph.node(id);return{id,x:p.x,y:p.y-baseline(p.x)};});
      const minY=Math.min(...local.map(p=>p.y))-65,maxY=Math.max(...local.map(p=>p.y))+65;
      const shift=top-minY;
      local.forEach(p=>{positions[p.id]={x:p.x,y:p.y+shift};});
      regions.push({id:g.id,members:g.members,path:g.path,cyclic:false});top+=maxY-minY+90;
    });
    // Cycles are visible in their own region, never appended to an acyclic chain.
    model.cycles.forEach(c=>{
      const cols=Math.min(4,Math.ceil(Math.sqrt(c.members.length)));
      c.members.forEach((id,i)=>{positions[id]={x:120+(i%cols)*320,y:top+60+Math.floor(i/cols)*100};});
      regions.push({id:"cycle"+c.id,members:c.members,path:[],cyclic:true});top+=Math.ceil(c.members.length/cols)*100+90;
    });
    const singles=model.groups.filter(g=>g.isolated).flatMap(g=>g.members);
    singles.forEach((id,i)=>{positions[id]={x:120+(i%4)*320,y:top+60+Math.floor(i/4)*100};});
    if(singles.length)regions.push({id:"singles",members:singles,path:[],isolated:true});
    top+=Math.ceil(singles.length/4)*100+100;
    const neighbours=new Map();edges.forEach(e=>{for(const [a,b]of[[e.source,e.target],[e.target,e.source]]){if(!neighbours.has(a))neighbours.set(a,[]);neighbours.get(a).push(b);}});
    const occupied=Object.values(positions).slice();let detached=0;
    nodes.filter(n=>!positions[n.id]).forEach(n=>{
      const anchor=positions[n.owner]||(neighbours.get(n.id)||[]).map(id=>positions[id]).find(Boolean);let p;
      if(anchor)for(let slot=1;slot<3000;slot++) {
        const candidate={x:anchor.x+(Math.floor((slot-1)/16)%3)*320,y:anchor.y+(slot%2?1:-1)*Math.ceil(slot/2)*90};
        if(!occupied.some(o=>Math.abs(o.x-candidate.x)<260&&Math.abs(o.y-candidate.y)<75)){p=candidate;break;}
      }
      if(!p){p={x:120+(detached%4)*320,y:top+Math.floor(detached/4)*100};detached++;}
      positions[n.id]=p;occupied.push(p);
    });
    return {positions,regions,engine:"Dagre "+engine.version};
  }
  const api={analyse,place};
  if(typeof module!=="undefined"&&module.exports)module.exports=api;else root.MakoParallelForest=api;
})(typeof globalThis!=="undefined"?globalThis:this);
