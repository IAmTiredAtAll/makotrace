/* Full selected-file graph geometry. No semantic nodes or calls are invented. */
(function(root){
  "use strict";
  const cmp=(a,b)=>a<b?-1:a>b?1:0;
  function place(nodes,edges,engine,options={}) {
    const Graph=engine.Graph||engine.graphlib.Graph,known=new Set(nodes.filter(n=>!["ghost","param","var","attr","ret"].includes(n.kind)).map(n=>n.id));
    const adj=new Map([...known].map(id=>[id,new Set()]));
    const calls=edges.filter(e=>!e.dkind&&known.has(e.source)&&known.has(e.target)).slice().sort((a,b)=>cmp(a.id,b.id));
    calls.forEach(e=>{adj.get(e.source).add(e.target);adj.get(e.target).add(e.source);});
    const seen=new Set(),groups=[],spine=new Set(options.axisNodes||[]);
    for(const id of [...known].sort(cmp)) {if(seen.has(id))continue;const members=[id];seen.add(id);
      for(let h=0;h<members.length;h++)for(const n of adj.get(members[h]))if(!seen.has(n)){seen.add(n);members.push(n);}
      members.sort(cmp);groups.push({members,main:members.some(id=>spine.has(id))});
    }
    groups.sort((a,b)=>Number(b.main)-Number(a.main)||b.members.length-a.members.length||cmp(a.members[0],b.members[0]));
    const blocks=groups.map((group,index)=>{
      const ids=new Set(group.members),g=new Graph({multigraph:true}).setGraph({rankdir:"LR",ranker:"network-simplex",nodesep:60,ranksep:110,marginx:24,marginy:46}).setDefaultEdgeLabel(()=>({}));
      group.members.forEach(id=>g.setNode(id,{width:250,height:86}));
      calls.forEach(e=>{if(ids.has(e.source)&&ids.has(e.target))g.setEdge(e.source,e.target,{weight:spine.has(e.source)&&spine.has(e.target)?8:1},e.id);});
      if(group.members.length>1)engine.layout(g);else {g.node(group.members[0]).x=150;g.node(group.members[0]).y=65;}
      const stations=(options.axisNodes||[]).filter(id=>ids.has(id)).map(id=>g.node(id)).sort((a,b)=>a.x-b.x);
      const baseline=x=>{if(stations.length<2)return 0;if(x<=stations[0].x)return stations[0].y;
        for(let i=1;i<stations.length;i++)if(x<=stations[i].x){const a=stations[i-1],b=stations[i];return a.y+(b.y-a.y)*(x-a.x)/(b.x-a.x||1);}return stations[stations.length-1].y;};
      const points=group.members.map(id=>{const p=g.node(id);return {id,x:p.x,y:p.y-baseline(p.x)};});
      const x1=Math.min(...points.map(p=>p.x))-150,y1=Math.min(...points.map(p=>p.y))-78;
      const w=Math.max(...points.map(p=>p.x))-x1+150,h=Math.max(...points.map(p=>p.y))-y1+65;
      return {...group,index,points,x1,y1,w,h};
    });
    const area=blocks.reduce((s,b)=>s+(b.w+80)*(b.h+80),0),rowWidth=Math.max(1400,Math.sqrt(area*1.8));
    const positions={},regions=[];let x=0,y=0,rowHeight=0;
    blocks.forEach(b=>{if(x&&x+b.w>rowWidth){x=0;y+=rowHeight+120;rowHeight=0;}
      b.points.forEach(p=>{positions[p.id]={x:p.x-b.x1+x,y:p.y-b.y1+y};});
      regions.push({id:b.index,members:b.members,main:b.main,x,y,w:b.w,h:b.h});x+=b.w+110;rowHeight=Math.max(rowHeight,b.h);
    });
    const related=new Map();edges.forEach(e=>{for(const [a,b]of[[e.source,e.target],[e.target,e.source]]){if(!related.has(a))related.set(a,[]);related.get(a).push(b);}});
    const occupied=Object.values(positions).slice();let detached=0;
    nodes.filter(n=>!positions[n.id]).forEach(n=>{
      const anchor=positions[n.owner]||(related.get(n.id)||[]).map(id=>positions[id]).find(Boolean);let p;
      if(anchor)for(let slot=0;slot<4000;slot++){const candidate={x:anchor.x+(Math.floor(slot/16)%3-1)*300,y:anchor.y+(slot%2?-1:1)*(Math.floor(slot/2)+1)*115};
        if(!occupied.some(o=>Math.abs(o.x-candidate.x)<255&&Math.abs(o.y-candidate.y)<100)){p=candidate;break;}}
      if(!p){p={x:150+(detached%5)*330,y:y+rowHeight+200+Math.floor(detached/5)*130};detached++;}
      positions[n.id]=p;occupied.push(p);
    });
    return {positions,regions,engine:"Dagre "+engine.version};
  }
  const api={place};if(typeof module!=="undefined"&&module.exports)module.exports=api;else root.MakoProjectAtlas=api;
})(typeof globalThis!=="undefined"?globalThis:this);
