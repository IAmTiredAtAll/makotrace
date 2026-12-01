/* Bounded reading projection of the existing payload. */
(function(root) {
  "use strict";
  const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const compare=(a,b)=>a<b?-1:a>b?1:0;
  const name=n=>String(n.label||n.id).replace(/^ghost:/,"").replace(/^setup\./,"");
  function build(nodes,edges,rootId,options={}) {
    const old=options.version==="old",excluded=old?"added":"removed";
    const byId=new Map(nodes.filter(n=>n.status!==excluded).map(n=>[n.id,n]));
    if(!byId.has(rootId))return {items:[],links:[],spine:[],length:0,omitted:0,width:800,height:240,unique:0};
    const calls=edges.filter(e=>e.status!==excluded&&byId.has(e.source)&&byId.has(e.target)).slice()
      .sort((a,b)=>(a.lineno||0)-(b.lineno||0)||compare(a.id,b.id));
    const adjacency=new Map([...byId.keys()].map(id=>[id,[]]));calls.forEach(e=>adjacency.get(e.source).push(e));
    const cyclic=new Set((options.base?.components||[]).filter(c=>c.cyclic).flatMap(c=>c.members));
    const known=new Set([...byId.values()].filter(n=>["function","method","async"].includes(n.kind)&&!cyclic.has(n.id)).map(n=>n.id));
    const dag=calls.filter(e=>!e.dkind&&e.confidence==="resolved"&&known.has(e.source)&&known.has(e.target));
    const degree=new Map([...known].map(id=>[id,0])),out=new Map([...known].map(id=>[id,[]]));
    dag.forEach(e=>{degree.set(e.target,degree.get(e.target)+1);out.get(e.source).push(e);});
    const queue=[...known].filter(id=>!degree.get(id)).sort(compare);
    for(let h=0;h<queue.length;h++)for(const e of out.get(queue[h])) {degree.set(e.target,degree.get(e.target)-1);if(!degree.get(e.target))queue.push(e.target);}
    const depth=new Map(),next=new Map();
    for(let i=queue.length-1;i>=0;i--) {const id=queue[i];depth.set(id,1);
      for(const e of out.get(id).slice().sort((a,b)=>compare(a.target,b.target)||compare(a.id,b.id)))if(1+(depth.get(e.target)||0)>depth.get(id)) {depth.set(id,1+depth.get(e.target));next.set(id,e);}}
    const route=[rootId],routeEdges=[];
    while(next.has(route[route.length-1])) {const e=next.get(route[route.length-1]);routeEdges.push(e);route.push(e.target);}
    const limit=Math.max(1,options.maxNodes||42),mainIds=route.slice(0,Math.min(options.maxSpine||5,limit));
    let sequence=mainIds.length,omitted=0;
    const items=[],links=[],definitions=new Map();
    const spine=mainIds.map((id,i)=>{const it={key:"o"+items.length,id,node:byId.get(id),number:i+1,ref:null,hidden:0,main:true,x:45+i*350,y:78};
      items.push(it);definitions.set(id,it);if(i)links.push({source:items[i-1].key,target:it.key,edge:routeEdges[i-1],main:true});return it;});
    function branch(e,parent,ancestors,level,lane) {
      if(items.length>=limit){parent.hidden++;omitted++;return;}
      // A ghost ID groups a raw expression, not a proven function identity.
      const ghost=byId.get(e.target).kind==="ghost";
      const ref=ghost?null:ancestors.has(e.target)?"cycle":definitions.has(e.target)?"shared":null;
      const it={key:"o"+items.length,id:e.target,node:byId.get(e.target),parent:parent.key,edge:e,ref,
        number:ghost?null:ref?definitions.get(e.target)?.number:++sequence,reference:ref?definitions.get(e.target)?.key:null,
        hidden:0,x:lane.x+28*level,y:lane.y};
      items.push(it);links.push({source:parent.key,target:it.key,edge:e});lane.y+=Math.max(110,lines(name(it.node)).length*19+90);
      if(ref)return;if(!ghost)definitions.set(e.target,it);
      const children=adjacency.get(e.target)||[];
      if(level>=(options.maxDepth||3)){it.hidden=children.length;omitted+=children.length;return;}
      const path=new Set(ancestors);path.add(e.target);children.forEach(child=>branch(child,it,path,level+1,lane));
    }
    spine.forEach((it,i)=>{const children=adjacency.get(it.id)||[];
      if(i===spine.length-1&&route.length>spine.length){it.hidden=children.length;omitted+=children.length;return;}
      const ancestors=new Set(mainIds.slice(0,i+1)),lane={x:it.x,y:it.y+Math.max(120,lines(name(it.node)).length*19+90)};
      children.filter(e=>e.id!==routeEdges[i]?.id).forEach(e=>branch(e,it,ancestors,1,lane));
    });
    return {items,links,spine:spine.map(it=>it.key),route,length:route.length,omitted,
      unique:new Set(items.map(it=>it.id)).size,width:Math.max(780,mainIds.length*350+10),
      height:Math.max(290,Math.max(...items.map(it=>it.y+lines(name(it.node)+(it.node.kind==="ghost"?"":"()")).length*19+(it.hidden?110:60)))+25),version:old?"old":"new"};
  }
  function lines(text,max=23) {
    const words=text.replace(/([a-z\d])([A-Z])/g,"$1\u200b$2").split(/\u200b|(?<=[._/])/),result=[];let line="";
    words.forEach(word=>{while(word.length>max){if(line){result.push(line);line="";}result.push(word.slice(0,max));word=word.slice(max);}
      if(line.length+word.length>max&&line){result.push(line);line="";}line+=word;});if(line)result.push(line);return result;
  }
  const edgeLabel=e=>e.dkind?({write:"赋值",read:"读取",param:"传参",recv:"接收返回值",return:"返回"}[e.dkind]||e.dkind)
    :e.confidence==="unresolved"?(e.external?"外部目标":"未定目标"):e.confidence==="possible"?"可能调用":e.conditional?"条件调用":"调用";
  const edgeTitle=e=>[edgeLabel(e),"L"+(e.lineno||"?"),e.condition,e.note,...(e.guards||[]).map(g=>g.text||g.expr)].filter(Boolean).join("\n");
  function svg(model) {
    const byKey=new Map(model.items.map(it=>[it.key,it]));
    const paths=model.links.map(l=>{const a=byKey.get(l.source),b=byKey.get(l.target),e=l.edge;
      const d=l.main?`M${a.x+239},${a.y} H${b.x-19}`:`M${a.x},${a.y+15} V${b.y} H${b.x-14}`;
      const x=l.main?(a.x+239+b.x-19)/2:b.x+25,y=l.main?b.y-13:b.y-24;
      const dashed=e.confidence!=="resolved"||e.conditional||e.dkind||e.status==="removed";
      const color=e.status==="added"?"#287b46":e.status==="removed"?"#b33b36":e.confidence==="possible"?"#a57924":"#626c79";
      return `<g class="book-relation" data-edge="${esc(e.id)}"><title>${esc(edgeTitle(e))}</title><path d="${d}" fill="none" stroke="${color}" stroke-width="${l.main?1.6:1.2}" ${dashed?'stroke-dasharray="5 4"':""} marker-end="url(#bookArrow)"/><text x="${x}" y="${y}" text-anchor="${l.main?"middle":"start"}" class="book-edge-label">${esc(edgeLabel(e))}${l.main?"":" · L"+(e.lineno||"?")}</text></g>`;
    }).join("");
    const content=model.items.map(it=>{const n=it.node,ghost=n.kind==="ghost",label=name(n)+(ghost?"":"()"),wrapped=lines(label);
      const color=n.status==="added"?"#287b46":n.status==="removed"?"#b33b36":n.status==="modified"?"#9b7713":it.main?"#284e69":"#485f59";
      const file=n.file?String(n.file).split(/[\\/]/).pop()+" : "+n.lineno:ghost?(n.external?"已知外部 · 非项目函数":"未定目标 · 无确定源码"):n.kind;
      const subtitle=it.ref==="cycle"?"↻ 递归回指 · 见 "+it.number:it.ref?"↗ 共享引用 · 见 "+it.number:file;
      const offset=(wrapped.length-1)*19;
      return `<g class="book-symbol${it.main?' book-main':''}${it.ref?' book-reference':''}${ghost?' book-unknown':''}" data-book-node="${it.key}" data-symbol="${esc(it.id)}" role="button" tabindex="0" aria-label="${esc(label+(it.ref?'，'+subtitle:''))}" transform="translate(${it.x} ${it.y})" style="--symbol-color:${color}"><title>${esc(n.id+"\n"+file+(it.edge?'\n'+edgeTitle(it.edge):""))}</title><circle r="12" fill="${it.main?color:"#fffdf8"}" stroke="${color}" stroke-width="1.3" ${ghost?'stroke-dasharray="3 3"':""}/><text class="book-number" text-anchor="middle" y="4" fill="${it.main?'#fff':color}">${it.ref?'↗':ghost?'?':it.number}</text><text class="book-function" x="25" y="5">${wrapped.map((line,i)=>`<tspan x="25" dy="${i?'19':'0'}">${esc(line)}</tspan>`).join("")}</text><text class="book-location" x="25" y="${28+offset}">${esc(subtitle)}</text>${n.status&&n.status!=="unchanged"?`<text x="25" y="${46+offset}" class="book-status" fill="${color}">${esc({added:"新增",removed:"删除",modified:"修改"}[n.status]||n.status)}</text>`:""}${it.hidden?`<g class="book-expand" data-book-expand="${esc(it.id)}" role="button" tabindex="0" aria-label="继续阅读 ${esc(name(n))}"><rect x="22" y="${48+offset}" width="211" height="26" rx="2"/><text x="29" y="${65+offset}">＋ ${it.hidden} 处后续关系 · 继续阅读 →</text></g>`:""}</g>`;
    }).join("");
    return `<svg xmlns="http://www.w3.org/2000/svg" width="${model.width}" height="${model.height}" role="img" aria-label="函数调用阅读图"><defs><marker id="bookArrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M1 1 L7 4 L1 7" fill="none" stroke="#626c79" stroke-width="1.3"/></marker></defs>${paths}${content}</svg>`;
  }
  const api={build,svg,name,lines,edgeLabel};if(typeof module!=="undefined"&&module.exports)module.exports=api;else root.MakoTextbook=api;
})(typeof globalThis!=="undefined"?globalThis:this);
