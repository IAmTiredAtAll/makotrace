"use strict";
const $ = id => document.getElementById(id);
const infoTip = $("infoTip");
let infoAnchor = null;
function positionInfoTip() {
  if(infoTip.hidden || !infoAnchor)return;
  const rect=infoAnchor.getBoundingClientRect();
  infoTip.style.left=Math.max(8,Math.min(rect.left,innerWidth-infoTip.offsetWidth-8))+"px";
  infoTip.style.top=Math.max(8,Math.min(rect.top-infoTip.offsetHeight-6<8?rect.bottom+6:rect.top-infoTip.offsetHeight-6,innerHeight-infoTip.offsetHeight-8))+"px";
}
function showInfoTip(anchor) {
  infoAnchor=anchor;infoTip.textContent=anchor.dataset.tip;infoTip.hidden=false;positionInfoTip();
}
function hideInfoTip() {infoTip.hidden=true;infoAnchor=null;}
function bindInfoDots(root=document) {root.querySelectorAll(".info-dot").forEach(dot=>{
  if(!dot.hasAttribute("aria-label"))dot.setAttribute("aria-label","查看说明");dot.setAttribute("aria-describedby","infoTip");
  dot.addEventListener("pointerenter",()=>showInfoTip(dot));
  dot.addEventListener("pointerleave",()=>{if(document.activeElement!==dot)hideInfoTip();});
  dot.addEventListener("focus",()=>showInfoTip(dot));
  dot.addEventListener("blur",hideInfoTip);
  dot.addEventListener("keydown",event=>{if(event.key==="Escape")hideInfoTip();});
});}
bindInfoDots();
document.addEventListener("scroll",positionInfoTip,true);
window.addEventListener("resize",positionInfoTip);
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const STATUS_TEXT = {added:"新增",modified:"修改",removed:"删除",unchanged:"未变化"};
const KIND_TEXT = {function:"函数",method:"方法",async:"异步函数",class:"类",ghost:"未定目标",param:"参数",var:"变量",attr:"对象属性",ret:"返回值"};
const DKIND_TEXT = {write:"赋值",read:"读取",return:"返回",recv:"接收返回值",param:"传参"};
function edgeIO(d,short=false) {
  const clip=s=>{s=String(s??"").replace(/\s+/g," ");return short&&s.length>42?s.slice(0,41)+"…":s;};
  if(d.dkind)return [(DKIND_TEXT[d.dkind]||d.dkind)+"："+clip(d.expr||"表达式未记录")];
  const io=d.io||{},args=io.arguments||d.args||[],returns=io.returns||[],receivers=io.receivers||[];
  const lines=["传入："+clip(args.length?args.join(", "):"无显式参数")];
  if(returns.length)lines.push((returns.length>1?"可能返回式：":"返回式：")+clip(returns.map(r=>r.expr).join(" / ")));
  else lines.push("返回：未分析");
  if(io.returns_truncated)lines.push("返回候选仅列 "+returns.length+" / "+io.returns_total);
  if(!short&&returns.some(r=>r.note))lines.push("返回式可能为简写，完整内容见源码");
  if(receivers.length)lines.push("接到："+clip(receivers.map(n=>n.name).join(", ")));
  if(io.receiver_ambiguous&&!short)lines.push("本行有同目标的多次调用，未配对接收变量");
  if(d.confidence&&d.confidence!=="resolved")lines.unshift(d.confidence==="possible"?"目标可能，未确认":"目标未定");
  return lines;
}
const dataKinds = new Set(["param","var","attr","ret"]);
const palette = ["#168c92","#7761b5","#d38a28","#497dcc","#b56585","#548a50","#b86641","#518998"];
const fileNames = [...new Set(DATA.nodes.map(n => n.file).filter(Boolean))].sort();
function fileColor(i) {
  if(i<palette.length)return palette[i];
  const h=(i*137.508)%360,s=.48,l=.44;
  const v=n=>{const k=(n+h/30)%12;return Math.round(255*(l-s*Math.min(l,1-l)*Math.max(-1,Math.min(k-3,9-k,1)))).toString(16).padStart(2,"0");};
  return "#"+v(0)+v(8)+v(4);
}
const fileColors = new Map(fileNames.map((f,i) => [f, fileColor(i)]));
const diffMode = DATA.meta.mode === "diff";
const degrees = new Map(), incoming = new Map();
DATA.edges.forEach(e => {
  degrees.set(e.source,(degrees.get(e.source)||0)+1);
  degrees.set(e.target,(degrees.get(e.target)||0)+1);
  incoming.set(e.target,(incoming.get(e.target)||0)+1);
});
const state = {file:"", query:"", confidence:"all", kind:"all", status:"all", conditional:false,
  changes:false, selected:null, focusRoot:null, hops:0, layout:"atlas", axisMetric:"chain", forestRoot:null, bookRoot:null, files:null, overview:DATA.nodes.length>180, searchOnly:false, external:false};
const history = [];
const cy = cytoscape({container:$("cy"), minZoom:0.025,maxZoom:3,pixelRatio:1,
  elements:[...DATA.nodes,...DATA.ghosts,...(DATA.data_nodes||[]),...DATA.edges,...(DATA.data_edges||[])].map((d,i)=>({data:d,classes:d.source&&d.source===d.target?"self-loop":"",position:{x:(i%40)*260,y:Math.floor(i/40)*100}})),
  layout:{name:"preset"},
  style:[
    {selector:"node",style:{label:"data(label)",shape:"round-rectangle","background-color":"#fff",
      "border-color":n=>fileColors.get(n.data("file"))||"#94a3b8","border-width":n=>1.5+Math.min(2,(degrees.get(n.id())||0)/12),
      color:"#243b4a","font-size":11,width:n=>Math.max(60,Math.min(190,String(n.data("label")||"").length*7)),height:22,padding:n=>8+Math.min(7,Math.log2(1+(degrees.get(n.id())||0))*1.5),
      "text-valign":"center","text-halign":"center","text-wrap":"ellipsis","text-max-width":190,"min-zoomed-font-size":7}},
    {selector:'node[kind="class"]',style:{shape:"rectangle","border-width":3}},
    {selector:'node[kind="ghost"]',style:{shape:"ellipse","background-color":"#f3f4f6","border-color":"#9ca3af",color:"#6b7280","border-style":"dashed","font-size":10}},
    {selector:'node[kind="ghost"][?external]',style:{"background-color":"#eaf0f4","border-color":"#638497",shape:"hexagon"}},
    {selector:'node[kind="param"],node[kind="var"],node[kind="attr"],node[kind="ret"]',style:{shape:"tag","background-color":"#fef9c3","border-color":"#ca8a04","border-style":"dashed",color:"#713f12","font-size":10,padding:6}},
    {selector:'node.atlas-node',style:{shape:"ellipse",width:n=>6+Math.min(5,Math.log2(1+(degrees.get(n.id())||0))),height:8,padding:1,
      label:n=>MakoTextbook.lines((n.data("kind")==="ghost"?(n.data("external")?"◇ ":"? "):"")+MakoTextbook.name(n.data())+(n.data("kind")==="ghost"?n.data("external")?" · 外部":" · 未定":"()"),26).join("\n"),
      "background-color":n=>n.scratch("atlasColor")||"#46695e","border-color":n=>n.scratch("atlasColor")||"#46695e","border-width":1.5,
      "font-size":14,"font-family":"Consolas, Microsoft YaHei, monospace",color:"#33443f","text-valign":"top","text-halign":"center","text-margin-y":-12,
      "text-wrap":"wrap","text-max-width":235,"text-events":"yes"}},
    {selector:'node.atlas-node[kind="class"]',style:{shape:"diamond"}},
    {selector:'node.atlas-node[kind="ghost"]',style:{"background-color":"#fffdf8","border-color":"#8f978e","border-style":"dashed",color:"#788078"}},
    {selector:'node.atlas-node[kind="ghost"][?external]',style:{shape:"hexagon","border-color":"#637f88"}},
    {selector:'node.atlas-node[kind="param"],node.atlas-node[kind="var"],node.atlas-node[kind="attr"],node.atlas-node[kind="ret"]',style:{shape:"tag",label:"data(label)",width:n=>Math.max(60,Math.min(190,String(n.data("label")||"").length*7)),height:18,padding:6,"background-color":"#fef9c3","border-color":"#ca8a04","border-style":"dashed",color:"#713f12","font-size":11,"text-valign":"center","text-margin-y":0}},
    {selector:'node.forest-node',style:{"border-color":n=>n.scratch("treeColor")||"#168c92"}},
    {selector:'node[status="added"]',style:{"background-color":"#dcfce7","border-color":"#16a34a",color:"#14532d"}},
    {selector:'node[status="modified"]',style:{"background-color":"#fef9c3","border-color":"#ca8a04",color:"#713f12"}},
    {selector:'node[status="removed"]',style:{"background-color":"#fee2e2","border-color":"#dc2626",color:"#7f1d1d","border-style":"dashed"}},
    {selector:"edge",style:{width:1.3,"curve-style":"bezier","target-arrow-shape":"triangle","line-color":"#91a6b3","target-arrow-color":"#91a6b3",opacity:.5,"arrow-scale":.8}},
    {selector:'edge[confidence="possible"]',style:{"line-style":"dotted","line-color":"#a47b28","target-arrow-color":"#a47b28"}},
    {selector:'edge[confidence="unresolved"]',style:{"line-style":"dashed"}},
    {selector:"edge[?conditional]",style:{"line-style":"dashed"}},
    {selector:"edge[?external]",style:{"target-arrow-shape":"diamond"}},
    {selector:"edge[dkind]",style:{"line-style":"dotted","target-arrow-shape":"vee","line-color":"#a8a29e","target-arrow-color":"#a8a29e",width:1}},
    {selector:'edge[dkind="param"]',style:{"line-color":"#0ea5e9","target-arrow-color":"#0ea5e9"}},
    {selector:'edge[dkind="recv"]',style:{"line-color":"#14b8a6","target-arrow-color":"#14b8a6"}},
    {selector:'edge[status="added"]',style:{"line-color":"#16a34a","target-arrow-color":"#16a34a"}},
    {selector:'edge[status="removed"]',style:{"line-color":"#dc2626","target-arrow-color":"#dc2626","line-style":"dashed"}},
    {selector:"edge.self-loop",style:{"loop-direction":"-90deg","loop-sweep":"60deg","control-point-step-size":110}},
    {selector:"edge.atlas-edge",style:{"curve-style":"taxi","taxi-direction":"rightward","taxi-turn":"50%","taxi-turn-min-distance":25,width:1.2,opacity:.55}},
    {selector:"edge.atlas-edge.atlas-back,edge.atlas-edge[dkind]",style:{"curve-style":"bezier"}},
    {selector:"node.off-axis",style:{opacity:.55}},
    {selector:"edge.off-axis",style:{opacity:.16}},
    {selector:"node.axis-node",style:{"border-width":3,"underlay-color":"#087d85","underlay-opacity":.12,"underlay-padding":7,"font-weight":600}},
    {selector:"edge.axis-edge",style:{width:3,opacity:1}},
    {selector:"node.atlas-node.off-axis",style:{opacity:1}},
    {selector:"edge.atlas-edge.off-axis",style:{opacity:.5}},
    {selector:"node.atlas-node.axis-node",style:{"underlay-opacity":0,"font-weight":600}},
    {selector:"edge.atlas-edge.axis-edge",style:{width:1.8,opacity:.85}},
    {selector:"edge.io-label",style:{label:e=>edgeIO(e.data(),true).join("\n"),"font-size":12,opacity:1,"line-opacity":.5,"font-family":"Consolas, Microsoft YaHei, monospace",color:"#43554c","text-rotation":"none","text-wrap":"wrap","text-max-width":240,"text-background-color":"#fffdf8","text-background-opacity":.94,"text-background-padding":4,"text-border-width":.5,"text-border-color":"#dddcd0","text-border-opacity":1,"min-zoomed-font-size":8,"text-events":"no"}},
    {selector:"edge.io-label.axis-edge",style:{"line-opacity":.85}},
    {selector:"edge.io-label.focus",style:{"line-opacity":1}},
    {selector:".faded",style:{opacity:.13}},
    {selector:"node.focus",style:{"border-width":3.5,"text-outline-color":"#fff","text-outline-width":2,opacity:1}},
    {selector:"edge.focus",style:{width:3,opacity:1}}
  ]
});
// Stable public inspection point for offline acceptance; no network or private state.
window.makoTrace = {cy, state};
let flowModel = null, flowPlacement = null, forestModel = null, forestPlacement = null;
let bookNodes=[],bookEdges=[],bookKey="",bookRootId=null,bookSelectedEdge=null;
let atlasPlacement=null;
const s = DATA.meta.summary, conf = s.confidence;
$("meta").textContent = (diffMode ? "对比 "+DATA.meta.old_root+" → " : "")+DATA.meta.root+" · "+DATA.meta.files+" 个文件 · "+s.nodes+" 函数 · "+s.edges+" 调用边（确定 "+conf.resolved+" · 可能 "+(conf.possible||0)+" · 未定 "+conf.unresolved+(conf.external?"（其中已知外部 "+conf.external+"）":"")+" · 已识别条件 "+(s.conditional||0)+"）";
$("meta").title = $("meta").textContent;
$("edgeMode").value = "all";
$("changesLabel").hidden = !diffMode;

function remember() { history.push({...state,files:state.files===null?null:state.files.slice()}); if(history.length>40) history.shift(); }
function visibleNodes() { return cy.nodes().filter(n=>n.visible()); }
function fitReadable() {
  const chosen=state.selected&&cy.$id(state.selected).visible()?state.selected:flowModel?.axisNodes[0];
  const node=chosen?cy.$id(chosen):cy.collection();cy.zoom(1);
  if(node.length)cy.pan({x:190-node.position("x"),y:cy.height()/2-node.position("y")});else cy.center(visibleNodes());
}
$("readableBtn").addEventListener("click",fitReadable);
function fit() { if(state.layout==="book"){$("reading").scrollTo(0,0);$("bookDiagram").scrollTo(0,0);return;}const v=cy.elements().filter(e=>e.visible()); if(v.length) cy.fit(v,50); }
function nodeAllowed(n, changed) {
  const d=n.data();
  if(d.kind==="ghost") return $("ghostToggle").checked;
  if(dataKinds.has(d.kind) && !$("dataToggle").checked) return false;
  if(state.file && d.file!==state.file) return false;
  if(state.files!==null&&!state.files.includes(d.file))return false;
  if(state.searchOnly && state.query && !searchContains(state.query,d) && fuzzyBest(state.query,d)===null) return false;
  if(state.kind!=="all" && (state.kind==="data" ? !dataKinds.has(d.kind) : d.kind!==state.kind)) return false;
  if(state.status!=="all" && d.status!==state.status && !changed.has(n.id())) return false;
  if(state.changes && d.status==="unchanged" && !changed.has(n.id())) return false;
  return true;
}
function applyFilters(relayout=false, shouldFit=false) {
  $("tip").style.display="none";
  hideInfoTip();
  document.body.classList.toggle("reading-mode",state.layout==="book");
  document.body.classList.toggle("atlas-mode",state.layout==="atlas");
  $("reading").hidden=state.layout!=="book";
  $("filePicker").hidden=state.layout!=="atlas";$("atlasCaption").hidden=state.layout!=="atlas";$("readableBtn").hidden=state.layout!=="atlas";
  const changed = new Set();
  if(state.changes || state.status!=="all") cy.edges().forEach(e=>{
    const status=e.data("status");
    if(status && (state.status!=="all" ? status===state.status : status!=="unchanged")) {
      changed.add(e.data("source")); changed.add(e.data("target"));
    }
  });
  let nodes=cy.nodes().filter(n=>nodeAllowed(n,changed));
  const ids=new Set(nodes.map(n=>n.id()));
  // Ghosts have no file: only retain ghosts reached from eligible callers.
  nodes=nodes.filter(n=>n.data("kind")!=="ghost" || n.incomers("edge").some(e=>ids.has(e.data("source"))));
  const nodeIds=new Set(nodes.map(n=>n.id()));
  let edges=cy.edges().filter(e=>{
    const d=e.data();
    return nodeIds.has(d.source) && nodeIds.has(d.target)
      && (!d.dkind || $("dataToggle").checked)
      && (d.dkind || state.confidence==="all" || d.confidence===state.confidence)
      && (!state.conditional || !!d.conditional)
      && (!state.external || !!d.external)
      && (state.status==="all" || d.status===state.status)
      && (!state.changes || d.status!=="unchanged");
  });
  if(state.focusRoot) {
    const keep=new Set(nodeIds.has(state.focusRoot)?[state.focusRoot]:[]);
    let frontier=new Set(keep);
    for(let i=0;i<state.hops;i++) {
      const next=new Set();
      edges.forEach(e=>{const a=e.data("source"), b=e.data("target");
        if(frontier.has(a)) next.add(b); if(frontier.has(b)) next.add(a);});
      next.forEach(id=>keep.add(id)); frontier=next;
    }
    nodes=nodes.filter(n=>keep.has(n.id()));
    edges=edges.filter(e=>keep.has(e.data("source")) && keep.has(e.data("target")));
  }
  // Compute before density reduction; hiding edges must not change graph depth.
  bookNodes=nodes.map(n=>n.data());bookEdges=edges.map(e=>e.data());
  flowModel=["atlas","book","flow","forest"].includes(state.layout) ? MakoFlowAxis.analyse(bookNodes,bookEdges,
    {metric:["atlas","book"].includes(state.layout)?"chain":state.axisMetric,version:state.status==="removed"?"old":"new"}) : null;
  forestModel=["book","forest"].includes(state.layout) ? MakoParallelForest.analyse(flowModel,bookNodes,bookEdges,{activeRoot:state.forestRoot}) : null;
  window.makoTrace.axis=flowModel;
  window.makoTrace.forest=forestModel;
  const highlighted=forestModel||flowModel;
  const axisEdges=new Set(highlighted?[...highlighted.axisEdges,...highlighted.cycleEdges]:[]);
  if($("edgeMode").value==="related") edges=edges.filter(e=>axisEdges.has(e.id()) || e.data("source")===state.selected || e.data("target")===state.selected);
  cy.batch(()=>{cy.elements().hide(); nodes.show(); edges.show(); cy.elements().removeClass("faded focus");
    cy.elements().removeClass("axis-node axis-edge off-axis forest-node atlas-node atlas-edge atlas-back");
    if(state.layout==="atlas"){nodes.addClass("atlas-node");edges.addClass("atlas-edge");}
    if(highlighted) {
      nodes.union(edges).addClass("off-axis");
      if(forestModel) {
        forestModel.groups.forEach(g=>g.members.forEach(id=>cy.$id(id).scratch("treeColor",fileColor(g.id)).addClass("forest-node")));
        forestModel.cycles.forEach(c=>c.members.forEach(id=>cy.$id(id).removeClass("off-axis")));
      }
      highlighted.axisNodes.forEach(id=>cy.$id(id).removeClass("off-axis").addClass("axis-node"));
      [...highlighted.axisEdges,...highlighted.cycleEdges].forEach(id=>cy.$id(id).removeClass("off-axis").addClass("axis-edge"));
    }
    if(state.selected && nodeIds.has(state.selected)) {
      const n=cy.$id(state.selected), keep=n.closedNeighborhood().filter(e=>e.visible());
      cy.elements().not(keep).addClass("faded"); keep.addClass("focus");
    }
  });
  const calls=edges.filter(e=>!e.data("dkind")).length;
  $("status").textContent = nodes.length+" / "+cy.nodes().length+" 节点 · "+calls+" / "+DATA.edges.length+" 调用边可见"
    +(state.file?" · 文件："+state.file:"")+(state.focusRoot?" · "+state.hops+" 跳邻域":"")
    +($("edgeMode").value==="related"?" · 主干与选中相关边（可切换全部边）":"")
    +(state.changes?" · 含变更边端点上下文":"")+(DATA.errors.length?" · 扫描错误 "+DATA.errors.length:"");
  $("status").title=(DATA.errors||[]).join("\n");
  $("empty").hidden = nodes.length>0;
  $("backBtn").disabled=!history.length; $("exitFocus").disabled=!state.focusRoot;
  $("selectedName").textContent=state.selected || "选择一个函数，开始沿调用链探索";
  ["focus1","focus2","sourceBtn"].forEach(id=>$(id).disabled=!state.selected);
  $("selectionMeta").textContent=state.selected ? "调用度数 "+(degrees.get(state.selected)||0)+" · 双击查看源码" : "点击高亮上下游；拖动平移，滚轮缩放";
  document.querySelectorAll("#files button").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.file===state.file)));
  document.querySelectorAll("#legend button").forEach(b=>{
    const v=b.dataset.value, key=b.dataset.key;
    b.setAttribute("aria-pressed",String(key==="ghost"?$("ghostToggle").checked:key==="data"?$("dataToggle").checked:key==="conditional"?state.conditional:key==="external"?state.external:state[key]===v));
  });
  $("overview").hidden=["atlas","book"].includes(state.layout)||!state.overview; $("overviewBtn").setAttribute("aria-pressed",String(state.overview));
  renderFileChecks();
  renderAxisPanel();renderForestPanel();
  renderBook();
  updateEdgeLabels();
  if(relayout) runLayout(); else if(shouldFit) fit();
  drawGroups();
}
function runLayout() {
  const nodes=visibleNodes(), edges=cy.edges().filter(e=>e.visible());
  if(!nodes.length) {flowPlacement=null;forestPlacement=null;atlasPlacement=null;window.makoTrace.atlas=null;$("cy").dataset.layout=state.layout;return;}
  if(state.layout==="book") {
    renderBook();
  } else if(state.layout==="atlas") {
    const ids=new Set(nodes.map(n=>n.id())),relations=bookEdges.filter(e=>ids.has(e.source)&&ids.has(e.target));
    atlasPlacement=MakoProjectAtlas.place(nodes.map(n=>n.data()),relations,dagre,{axisNodes:flowModel.axisNodes});
    cy.batch(()=>{
      atlasPlacement.regions.forEach(r=>r.members.forEach(id=>cy.$id(id).scratch("atlasColor",fileColor(r.id))));
      nodes.updateStyle();
      nodes.forEach(n=>n.position(atlasPlacement.positions[n.id()]));
      edges.forEach(e=>{if(e.source().position("x")>=e.target().position("x"))e.addClass("atlas-back");});
    });
    window.makoTrace.atlas=atlasPlacement;
    fit();
    if(cy.zoom()<.65)fitReadable();
  } else if(state.layout==="forest") {
    const ids=new Set(nodes.map(n=>n.id()));
    const allEdges=cy.edges().filter(e=>ids.has(e.data("source"))&&ids.has(e.data("target")));
    const start=performance.now();
    forestPlacement=MakoParallelForest.place(forestModel,nodes.map(n=>n.data()),allEdges.map(e=>e.data()),dagre);
    cy.batch(()=>nodes.forEach(n=>n.position(forestPlacement.positions[n.id()])));
    window.makoTrace.forestPlacement=forestPlacement;
    $("cy").dataset.layoutMs=Math.round(performance.now()-start);
    fitForest(true);
  } else if(state.layout==="flow") {
    // Include all eligible relations in geometry, even when density hides edges.
    const ids=new Set(nodes.map(n=>n.id()));
    const allEdges=cy.edges().filter(e=>ids.has(e.data("source"))&&ids.has(e.data("target")));
    flowPlacement=MakoFlowAxis.place(flowModel,nodes.map(n=>n.data()),allEdges.map(e=>e.data()));
    cy.batch(()=>nodes.forEach(n=>n.position(flowPlacement.positions[n.id()])));
    fitAxis(true);
  } else if(state.layout==="files") {
    const groups=new Map(); nodes.forEach(n=>{const f=n.data("file")||"未定目标"; if(!groups.has(f))groups.set(f,[]); groups.get(f).push(n);});
    const crossIncoming=new Map();DATA.edges.forEach(e=>{const a=cy.$id(e.source).data("file"),b=cy.$id(e.target).data("file");if(a&&b&&a!==b)crossIncoming.set(b,(crossIncoming.get(b)||0)+1);});
    const packs=[...groups.entries()].sort((a,b)=>(crossIncoming.get(a[0])||0)-(crossIncoming.get(b[0])||0) || b[1].length-a[1].length || a[0].localeCompare(b[0]));
    const area=packs.reduce((sum,[f,ns])=>sum+(Math.ceil(Math.sqrt(ns.length))*235+80)*(Math.ceil(Math.sqrt(ns.length))*85+100),0);
    const rowWidth=Math.max(800,Math.sqrt(area*1.6)); let x=0,y=0,rowHeight=0;
    cy.batch(()=>packs.forEach(([f,ns])=>{
      ns.sort((a,b)=>(incoming.get(a.id())||0)-(incoming.get(b.id())||0) || (degrees.get(b.id())||0)-(degrees.get(a.id())||0) || a.id().localeCompare(b.id()));
      const cols=Math.max(1,Math.ceil(Math.sqrt(ns.length*0.6))), w=cols*235+90, h=Math.ceil(ns.length/cols)*85+100;
      if(x && x+w>rowWidth){x=0;y+=rowHeight+50;rowHeight=0;}
      ns.forEach((n,i)=>n.position({x:x+145+(i%cols)*235,y:y+80+Math.floor(i/cols)*85}));
      x+=w+50;rowHeight=Math.max(rowHeight,h);
    }));
    fit();
  } else {
    // breadthfirst stores depth on nodes. A subsequent filtered graph may leave
    // cyclic/unreachable nodes out of BFS; old depths break its barycentre sort.
    if(state.layout==="hierarchy")cy.nodes().removeScratch("breadthfirst");
    nodes.union(edges).layout({name:state.layout==="hierarchy"?"breadthfirst":state.layout,
      directed:true,animate:false,fit:true,padding:50,spacingFactor:1.25,avoidOverlap:true,
      nodeRepulsion:10000,idealEdgeLength:140,nodeOverlap:30,
      circle:false,grid:false,concentric:n=>degrees.get(n.id())||0,levelWidth:()=>4}).run();
  }
  if(state.focusRoot&&cy.$id(state.focusRoot).visible()) {
    cy.zoom(Math.min(1.4,Math.max(.7,cy.zoom())));cy.center(cy.$id(state.focusRoot));
  }
  $("cy").dataset.layout=state.layout;
  $("cy").dataset.layoutRevision=Number($("cy").dataset.layoutRevision||0)+1;
  drawGroups();
}
function selectNode(id, locate=false) {
  const node=cy.$id(id); if(!node.length)return;
  if(state.focusRoot && state.selected!==id) {remember();state.focusRoot=id;}
  state.selected=id; applyFilters(!!state.focusRoot);
  if(locate && node.visible()&&state.layout!=="book") {cy.fit(node.closedNeighborhood().filter(e=>e.visible()),60);cy.zoom(Math.min(1.4,cy.zoom()));cy.center(node);}
}
function updateEdgeLabels(hoverId=null) {
  const mode=$("edgeLabelMode").value,visible=cy.edges(":visible");
  cy.batch(()=>{cy.edges().removeClass("io-label");if(mode!=="off")visible.filter(e=>mode==="all"||visible.length<=24||e.id()===hoverId||e.data("source")===state.selected||e.data("target")===state.selected).addClass("io-label");});
  const count=cy.edges(".io-label:visible").length;
  $("edgeLabelNote").textContent=mode==="off"?"边上数据已隐藏；悬停仍可查看。":count+" / "+visible.length+" 条关系已标注"+(mode==="auto"&&visible.length>24?" · 选中函数或悬停边查看，可切全部":"");
}
$("edgeLabelMode").addEventListener("change",()=>updateEdgeLabels());
function fitAxis(readable=false) {
  if(!flowModel||!flowModel.axisNodes.length){fit();return;}
  cy.fit(cy.collection(flowModel.axisNodes.map(id=>cy.$id(id))),65);
  if(readable===true&&flowPlacement) {
    // Long chains start at a readable scale; the button still fits the full axis.
    const first=flowPlacement.boxes.find(b=>b.component===flowModel.path[0]);
    if(first) {const zoom=Math.min(1,Math.max(.8,cy.zoom()));cy.zoom(zoom);
      cy.pan({x:65-first.x1*zoom,y:cy.height()/2-first.y*zoom});}
  }
}
function forestPath() {
  if(!forestModel)return [];
  const entry=forestModel.entries.find(e=>e.id===state.forestRoot)||forestModel.entries[0];
  return entry?entry.path:[];
}
function readFrom(id) {
  remember();state.bookRoot=id;state.selected=null;state.focusRoot=null;state.hops=0;state.overview=false;bookSelectedEdge=null;
  applyFilters(true);$("reading").scrollTo(0,0);$("bookDiagram").scrollTo(0,0);
}
function renderBook() {
  if(state.layout!=="book")return;
  const known=new Set(bookNodes.map(n=>n.id));
  bookRootId=[state.focusRoot,state.bookRoot,forestModel?.entries[0]?.id,...bookNodes.map(n=>n.id)].find(id=>known.has(id));
  const root=cy.$id(bookRootId).data()||{},version=root.status==="removed"||state.status==="removed"?"old":"new";
  const key=JSON.stringify([bookRootId,version,bookNodes.map(n=>n.id),bookEdges.map(e=>e.id)]);
  if(key!==bookKey) {
    bookKey=key;bookSelectedEdge=null;
    const base=version===flowModel?.version?flowModel:MakoFlowAxis.analyse(bookNodes,bookEdges,{version});
    const model=MakoTextbook.build(bookNodes,bookEdges,bookRootId,{version,base});
    window.makoTrace.book={...model,root:bookRootId};
    $("bookProject").textContent=(DATA.meta.root||"项目").split(/[\\/]/).pop()+" · "+DATA.nodes.length+" 函数";
    $("bookTitle").textContent=model.items.length?MakoTextbook.name(root)+"()":"此范围没有可阅读的函数";
    $("bookChapter").textContent=(root.file||"目标未解析")+(root.lineno?" · L"+root.lineno:"")+" · "+(version==="old"?"旧版本":"新版本");
    $("bookSummary").textContent=model.items.length?"从这个起点读调用关系。最长确定无环链 "+model.length+" 个函数，本页画出 "+model.unique+" 个符号、"+model.links.length+" 处关系。":"可换起点或清除筛选继续阅读。";
    const entries=(forestModel?.entries||[]).filter(e=>e.length>1),choices=[...entries.map(e=>e.id),...(forestModel?.cycles||[]).map(c=>c.members[0])];
    $("bookChapters").innerHTML=entries.slice(0,4).map((e,i)=>'<button data-book-root="'+esc(e.id)+'" aria-pressed="'+(e.id===bookRootId)+'"><span>0'+(i+1)+'</span>'+esc(MakoTextbook.name(cy.$id(e.id).data()))+'<small>'+e.length+' 函数</small></button>').join("")
      +(choices.length?'<label>其他起点 <select id="bookRootSelect" aria-label="选择阅读起点"><option value="">'+choices.length+' 个起点 / 循环入口</option>'+choices.map(id=>'<option value="'+esc(id)+'">'+esc(MakoTextbook.name(cy.$id(id).data()))+'</option>').join("")+'</select></label>':"");
    $("bookDiagram").innerHTML=MakoTextbook.svg(model);
    $("bookCaption").textContent="图注"
      +(model.omitted?"另有 "+model.omitted+" 处直接后续关系暂未展开，点击「继续阅读」。":"")
      +(model.route&&model.route.length>model.spine.length?"长主轴分段阅读，完整链长 "+model.length+" 函数。":"")
      +"未定目标"+($("ghostToggle").checked?"已显示。":"已隐藏，可在右上角展开。")
      +(state.focusRoot?" 当前为一跳/二跳筛选范围。":"");
  }
  $("bookUnknown").textContent=$("ghostToggle").checked?"收起未定调用":"显示未定调用 · "+conf.unresolved;
  $("bookUnknown").setAttribute("aria-pressed",String($("ghostToggle").checked));
  document.querySelectorAll("[data-book-node]").forEach(g=>g.classList.toggle("book-selected",g.dataset.symbol===state.selected));
  renderBookDetails();
  const model=window.makoTrace.book;
  $("status").textContent="阅读视图 · 本页 "+model.unique+" 个符号 / "+DATA.nodes.length+" 个函数 · "+model.links.length+" 处关系 · 双击函数看源码 · 完整关系图可查看全部节点";
}
function renderBookDetails() {
  const id=state.selected||bookRootId,n=cy.$id(id),d=n.data()||{};
  $("bookSelected").textContent=d.id?MakoTextbook.name(d)+"()":"尚未选择";
  const edge=bookEdges.find(e=>e.id===bookSelectedEdge),relations=edge?[edge]:bookEdges.filter(e=>e.source===id).slice(0,5);
  $("bookFacts").innerHTML='<p>'+esc((d.file||"未定目标")+(d.lineno?" · L"+d.lineno:"")+(d.params?' · 参数：'+(Array.isArray(d.params)?d.params.join(", "):d.params):""))+'</p>'
    +(relations.length?relations.map(e=>'<div class="book-fact"><b>'+esc(MakoTextbook.edgeLabel(e))+' → '+esc(MakoTextbook.name(cy.$id(e.target).data()))+'</b><span>L'+(e.lineno||"?")+' · '+esc(e.confidence||e.dkind)+(e.external?' · 已知外部':"")+'</span>'
      +'<p>'+edgeIO(e).map(esc).join('<br>')+'</p>'
      +(e.guards?.length?'<p>'+e.guards.map(g=>esc(g.kind+' · '+(g.branch==="negative"?'否分支':'是分支')+' · '+g.expr+' · L'+g.lineno)).join('<br>')+'</p>':e.conditional?'<p>'+esc(e.condition||"条件调用")+'</p>':"")+'</div>').join(""):'<p class="hint">当前范围没有展开的出边；这不代表运行时没有调用。</p>');
  ["bookReroot","bookSource","bookFocus"].forEach(key=>$(key).disabled=!n.length);
}
$("bookChapters").addEventListener("click",ev=>{const b=ev.target.closest("[data-book-root]");if(b)readFrom(b.dataset.bookRoot);});
$("bookChapters").addEventListener("change",ev=>{if(ev.target.id==="bookRootSelect"&&ev.target.value)readFrom(ev.target.value);});
$("bookDiagram").addEventListener("click",ev=>{
  const expand=ev.target.closest("[data-book-expand]");if(expand){readFrom(expand.dataset.bookExpand);return;}
  const symbol=ev.target.closest("[data-book-node]");if(symbol){bookSelectedEdge=null;selectNode(symbol.dataset.symbol);return;}
  const link=ev.target.closest("[data-edge]");if(link){bookSelectedEdge=link.dataset.edge;renderBookDetails();}
});
$("bookDiagram").addEventListener("dblclick",ev=>{const g=ev.target.closest("[data-book-node]");if(g&&!ev.target.closest("[data-book-expand]"))openSource(cy.$id(g.dataset.symbol));});
$("bookDiagram").addEventListener("keydown",ev=>{if(ev.key!=="Enter"&&ev.key!==" ")return;const g=ev.target.closest("[data-book-node],[data-book-expand]");if(g){ev.preventDefault();g.dispatchEvent(new MouseEvent("click",{bubbles:true}));}});
$("bookUnknown").addEventListener("click",()=>{$("ghostToggle").checked=!$("ghostToggle").checked;applyFilters(true);});
$("bookReroot").addEventListener("click",()=>readFrom(state.selected||bookRootId));
$("bookSource").addEventListener("click",()=>openSource(cy.$id(state.selected||bookRootId)));
$("bookFocus").addEventListener("click",()=>{state.selected=state.selected||bookRootId;focus(1);});
$("bookGraph").addEventListener("click",()=>{state.layout="forest";$("layout").value="forest";state.overview=false;applyFilters(true);if(bookRootId)selectNode(bookRootId,true);});
function fitForest(readable=false) {
  const ids=forestPath();if(!ids.length){fit();return;}
  const nodes=cy.collection(ids.map(id=>cy.$id(id)));cy.fit(nodes,65);
  if(readable) {const first=cy.$id(ids[0]),zoom=Math.min(1,Math.max(.8,cy.zoom()));cy.zoom(zoom);
    cy.pan({x:180-first.position("x")*zoom,y:cy.height()/2-first.position("y")*zoom});}
}
function renderForestPanel() {
  $("forestPanel").hidden=state.layout!=="forest";
  if(state.layout!=="forest"||!forestModel)return;
  $("fitAxisBtn").hidden=false;
  const regions=forestModel.groups.filter(g=>!g.isolated);
  $("forestLength").textContent="最长 "+forestModel.length+" 函数";
  $("forestSummary").textContent=regions.length+" 个无环调用分区 · "+forestModel.cycles.length+" 个循环组另列。";
  $("forestEntries").innerHTML=forestModel.entries.filter(e=>e.length>1).map(e=>'<button data-forest-root="'+esc(e.id)+'" aria-pressed="'+(e.id===(state.forestRoot||forestModel.entries[0]?.id))+'" style="--tree-color:'+fileColor(e.group)+'"><b>'+e.length+' 函数 · '+esc(cy.$id(e.id).data("label"))+'</b><small>分区 '+(e.group+1)+' · 以此起点的最长无环链为横轴</small></button>').join("")
    +forestModel.cycles.map(c=>'<button data-cycle="'+c.id+'"><b>↻ 循环组 · '+c.members.length+' 函数</b><small>'+esc(c.members.map(id=>cy.$id(id).data("label")).join(" / "))+'</small></button>').join("");
  $("forestSteps").innerHTML=forestPath().map((id,i)=>'<button data-forest-step="'+esc(id)+'">'+(i+1)+'. '+esc(cy.$id(id).data("label"))+'</button>').join("");
}
$("forestEntries").addEventListener("click",ev=>{
  const b=ev.target.closest("button");if(!b||!forestModel)return;
  if(b.dataset.forestRoot) {remember();state.forestRoot=b.dataset.forestRoot;state.selected=null;state.overview=false;applyFilters(true);}
  else {const c=forestModel.cycles.find(c=>c.id===Number(b.dataset.cycle));if(c) {state.selected=null;applyFilters();const group=cy.collection(c.members.map(id=>cy.$id(id)));cy.fit(group,100);cy.zoom(Math.min(1.4,cy.zoom()));cy.center(group);}}
});
$("forestSteps").addEventListener("click",ev=>{const b=ev.target.closest("button");if(b)selectNode(b.dataset.forestStep,true);});
function renderAxisPanel() {
  const active=state.layout==="flow";
  $("axisPanel").hidden=!active;$("axisMetric").hidden=!active;$("fitAxisBtn").hidden=!active;
  if(!active||!flowModel)return;
  $("axisMetric").value=state.axisMetric;
  $("axisLength").textContent=state.axisMetric==="distance"
    ? flowModel.hops+" 次调用 / "+flowModel.length+" 函数"
    : flowModel.length+" 层 / "+flowModel.axisNodes.length+" 函数";
  $("axisSummary").textContent=(flowModel.version==="old"?"旧版本":"新版本")+" · 当前筛选的确定调用。"
    +(state.axisMetric==="chain"?"最长层级，循环组计 1 层。":"可达函数对中最长的最短路线。")
    +(flowModel.loopGroups?"主轴包含 "+flowModel.loopGroups+" 个循环组。":"")
    +(!flowModel.components.length?"没有可计入的函数。":!flowModel.callCount?"没有确定调用，只有独立函数。":"");
  const steps=state.axisMetric==="distance" ? flowModel.route.map(id=>[id]) : flowModel.path.map(id=>flowModel.components[id].members);
  $("axisSteps").innerHTML=steps.map((members,i)=>'<button data-axis-step="'+i+'">'+(i+1)+'. '+(members.length>1?'循环组 · '+members.length+' 个函数':esc(cy.$id(members[0]).data("label")))+'<small>'+esc(members.length>1?members.map(id=>cy.$id(id).data("label")).join(" / "):cy.$id(members[0]).data("file"))+'</small></button>').join("");
}
$("axisSteps").addEventListener("click",ev=>{
  const b=ev.target.closest("button");if(!b||!flowModel)return;
  const i=Number(b.dataset.axisStep), ids=state.axisMetric==="distance"?[flowModel.route[i]]:flowModel.components[flowModel.path[i]].members;
  state.selected=ids[0];applyFilters();
  const group=cy.collection(ids.map(id=>cy.$id(id)));cy.fit(group,100);cy.zoom(Math.min(1.4,cy.zoom()));cy.center(group);
});
$("fitAxisBtn").addEventListener("click",()=>state.layout==="forest"?fitForest():fitAxis());
$("axisMetric").addEventListener("change",ev=>{state.axisMetric=ev.target.value;state.overview=false;applyFilters(true);});
function jump(id) {
  remember(); state.file="";state.kind="all";state.status="all";state.changes=false;state.conditional=false;state.confidence="all";state.focusRoot=null;state.hops=0;state.overview=false;state.searchOnly=false;state.external=false;
  state.files=null;
  $("searchOnly").checked=false;
  $("changesToggle").checked=false;
  const node=cy.$id(id);if(node.data("kind")==="ghost")$("ghostToggle").checked=true;
  if(state.layout==="book")state.bookRoot=id;
  if(dataKinds.has(node.data("kind")))$("dataToggle").checked=true;
  selectNode(id,true); $("results").replaceChildren();
}
function setFile(file) {remember();state.file=file;state.files=null;state.focusRoot=null;state.selected=null;state.overview=false; applyFilters(true);}
function renderFileChecks() {
  const all=state.files===null,selected=all?fileNames:state.files;
  $("filePickCount").textContent=selected.length+" / "+fileNames.length;
  const query=$("filePickSearch").value.trim().toLowerCase();
  $("fileChecks").innerHTML=fileNames.filter(f=>f.toLowerCase().includes(query)).map(f=>'<label title="'+esc(f)+'"><input type="checkbox" data-pick-file="'+esc(f)+'" '+(selected.includes(f)?'checked':"")+'><span>'+esc(f)+'</span><small>'+DATA.nodes.filter(n=>n.file===f).length+'</small></label>').join("")||'<p class="hint">没有匹配的文件。</p>';
  const selectedIds=new Set(visibleNodes().map(n=>n.id()));
  const crossHidden=DATA.edges.filter(e=>{const a=cy.$id(e.source).data("file"),b=cy.$id(e.target).data("file");return a&&b&&a!==b&&selectedIds.has(e.source)!==selectedIds.has(e.target);}).length;
  $("atlasScope").textContent=(all?"整个项目":selected.length+" 个所选文件")+" · "+visibleNodes().length+" 节点 · "+cy.edges(":visible").length+" 条关系"+(crossHidden?" · "+crossHidden+" 条跨范围调用已隐藏":"");
}
$("filePickSearch").addEventListener("input",renderFileChecks);
$("fileChecks").addEventListener("change",ev=>{
  const input=ev.target.closest("[data-pick-file]");if(!input)return;
  remember();const selected=new Set(state.files===null?fileNames:state.files);
  if(input.checked)selected.add(input.dataset.pickFile);else selected.delete(input.dataset.pickFile);
  state.files=fileNames.filter(f=>selected.has(f));state.file="";state.focusRoot=null;state.selected=null;state.overview=false;applyFilters(true);
});
$("mergeAllBtn").addEventListener("click",()=>{remember();state.files=null;state.file="";state.focusRoot=null;state.selected=null;state.overview=false;applyFilters(true);});
$("clearFilePickBtn").addEventListener("click",()=>{remember();state.files=[];state.file="";state.focusRoot=null;state.selected=null;state.overview=false;applyFilters(true);});
function fuzzyScore(q,t){ // 子序列评分：连续+首字符奖励，位置/长度惩罚；无序返回 null
  let ti=0,score=0,run=0,first=-1;
  for(const ch of q){const idx=t.indexOf(ch,ti);
    if(idx<0)return null;
    score+=(idx===ti?run*2+2:1)+(idx===0?3:0);
    if(first<0)first=idx;
    run=(idx===ti)?run+1:0; ti=idx+1;}
  return score-first*0.1-t.length*0.01;
}
function searchContains(q,n){return [n.id,n.label,n.file].some(value=>String(value??"").toLowerCase().includes(q));}
function fuzzyBest(q,n){
  const candidates=[[0,n.label],[0,String(n.id).split("::").pop()],[1,n.file]];
  let best=null;
  for(const [priority,text] of candidates){
    const score=fuzzyScore(q,String(text??"").toLowerCase());
    if(score===null)continue;
    const rank=[priority,-score];
    if(best===null||rank[0]<best[0]||rank[0]===best[0]&&rank[1]<best[1])best=rank;
  }
  return best;
}
function compareSearchIds(a,b){return a.id<b.id?-1:a.id>b.id?1:0;}
function search() {
  hideInfoTip();
  state.query=$("search").value.trim().toLowerCase();
  if(!state.query){$("results").innerHTML="";if(state.searchOnly)applyFilters(true);return;}
  const exact=DATA.nodes.filter(n=>searchContains(state.query,n)).sort(compareSearchIds);
  const exactIds=new Set(exact.map(n=>n.id));
  const fuzzyHits=[];
  if(exact.length<60){ // 精确已够满页时不追加，减少噪音
    for(const n of DATA.nodes){
      if(exactIds.has(n.id))continue;
      const s=fuzzyBest(state.query,n);
      if(s!==null)fuzzyHits.push([s,n]);
    }
    fuzzyHits.sort((a,b)=>a[0][0]-b[0][0]||a[0][1]-b[0][1]||compareSearchIds(a[1],b[1]));
  }
  const shown=exact.concat(fuzzyHits.map(h=>h[1])).slice(0,60);
  const cap='<div class="hint search-caption">'+(shown.length?exact.length+' 个包含匹配'+(fuzzyHits.length?' · '+Math.min(fuzzyHits.length,60-exact.length)+' 个模糊匹配':'')+' · 最多显示 60 个':'没有匹配的函数')
    +'<button type="button" class="info-dot" aria-label="搜索匹配说明" data-tip="注意：模糊匹配按字符先后顺序查找，函数名优先于路径；≈ 标记模糊结果。Enter 定位首项。">?</button></div>';
  $("results").innerHTML=cap+shown.map(n=>'<button data-id="'+esc(n.id)+'">'+(!exactIds.has(n.id)?'<i class="fuzzy-mark" title="模糊匹配">≈</i> ':'')+'<b>'+esc(n.label)+'</b><small>'+esc(n.file)+' · L'+n.lineno+'</small></button>').join("");
  bindInfoDots($("results"));
  if(state.searchOnly)applyFilters(true);
}
$("searchOnly").addEventListener("change",e=>{state.searchOnly=e.target.checked;state.overview=false;applyFilters(true);});
$("search").addEventListener("input",search);
$("search").addEventListener("keydown",e=>{if(e.key==="Enter"){const b=$("results").querySelector("button[data-id]");if(b)jump(b.dataset.id);}if(e.key==="Escape")$("results").replaceChildren();});
$("results").addEventListener("click",e=>{const b=e.target.closest("button[data-id]");if(b)jump(b.dataset.id);});
document.addEventListener("keydown",e=>{if(e.key==="Escape"){closeSource();$("results").replaceChildren();}if((e.ctrlKey||e.metaKey)&&e.key==="k"){e.preventDefault();$("search").focus();}});
document.addEventListener("pointerdown",e=>{if(!e.target.closest(".search-wrap"))$("results").replaceChildren();});
$("files").innerHTML='<button data-file="" aria-pressed="true">全部文件 <span class="count">'+fileNames.length+'</span></button>'+fileNames.map(f=>'<button data-file="'+esc(f)+'" title="'+esc(f)+'"><i class="sw" style="background:'+fileColors.get(f)+'"></i><span class="path">'+esc(f)+'</span><span class="count">'+DATA.nodes.filter(n=>n.file===f).length+'</span></button>').join("");
$("files").addEventListener("click",e=>{const b=e.target.closest("button");if(b)setFile(b.dataset.file);});
$("cards").innerHTML=fileNames.map(f=>'<button data-file="'+esc(f)+'" style="--file-color:'+fileColors.get(f)+'"><b>'+esc(f)+'</b><span>'+DATA.nodes.filter(n=>n.file===f).length+' 个符号 · 点击展开</span></button>').join("");
$("cards").addEventListener("click",e=>{const b=e.target.closest("button");if(b)setFile(b.dataset.file);});
const entries=DATA.nodes.filter(n=>!(incoming.get(n.id)||0)).sort((a,b)=>(degrees.get(b.id)||0)-(degrees.get(a.id)||0)).slice(0,5);
$("entries").innerHTML=entries.map(n=>'<button data-id="'+esc(n.id)+'" title="'+esc(n.id)+'">↗ '+esc(n.label)+'</button>').join("") || '<span class="hint">存在循环或无零入度符号，请使用搜索。</span>';
$("entries").addEventListener("click",e=>{const b=e.target.closest("button");if(b)jump(b.dataset.id);});
function legendButton(key,value,text,color) {return '<button data-key="'+key+'" data-value="'+value+'" aria-pressed="false">'+(color?'<i class="sw" style="background:'+color+'"></i>':"")+text+'</button>';}
$("legend").innerHTML=legendButton("kind","function","函数")+legendButton("kind","method","方法")+legendButton("kind","class","类")
  +legendButton("confidence","resolved","确定 "+conf.resolved)+legendButton("confidence","possible","可能 "+(conf.possible||0))
  +legendButton("ghost","","未定目标 "+conf.unresolved)+legendButton("conditional","","已识别条件 · 虚线 "+(s.conditional||0))
  +legendButton("external","","已知外部 "+(conf.external||0))
  +legendButton("data","","数据节点")+(diffMode?Object.entries(STATUS_TEXT).map(([k,v])=>legendButton("status",k,v+" "+DATA.nodes.filter(n=>n.status===k).length,({added:"#dcfce7",modified:"#fef9c3",removed:"#fee2e2",unchanged:"#fff"})[k])).join(""):"");
$("legend").addEventListener("click",e=>{const b=e.target.closest("button");if(!b)return;const k=b.dataset.key,v=b.dataset.value;
  if(k==="ghost"||k==="data") {const el=$(k==="ghost"?"ghostToggle":"dataToggle");el.checked=!el.checked;}
  else if(k==="conditional")state.conditional=!state.conditional;
  else if(k==="external"){state.external=!state.external;$("ghostToggle").checked=true;}
  else state[k]=state[k]===v?"all":v;
  if(k==="status" && state.status!=="all") {
    const first=DATA.nodes.find(n=>n.status===state.status && (!state.file||n.file===state.file));
    state.selected=first?first.id:null;
  }
  applyFilters(true);
});
["ghostToggle","dataToggle","edgeMode"].forEach(id=>$(id).addEventListener("change",()=>applyFilters(true)));
$("changesToggle").addEventListener("change",e=>{state.changes=e.target.checked;applyFilters(true);});
$("layout").addEventListener("change",e=>{const previous=state.layout;state.layout=e.target.value;if(state.layout==="atlas")$("edgeMode").value="all";else if(previous==="atlas")$("edgeMode").value=DATA.nodes.length>180?"related":"all";state.overview=false;applyFilters(true);});
$("fitBtn").addEventListener("click",fit);
$("overviewBtn").addEventListener("click",()=>{state.overview=!state.overview;applyFilters();});
function focus(hops) {if(!state.selected)return;remember();state.focusRoot=state.selected;state.hops=hops;state.overview=false;applyFilters(true);}
$("focus1").addEventListener("click",()=>focus(1)); $("focus2").addEventListener("click",()=>focus(2));
$("exitFocus").addEventListener("click",()=>{remember();state.focusRoot=null;state.hops=0;applyFilters(true);});
$("backBtn").addEventListener("click",()=>{if(history.length){Object.assign(state,history.pop());$("layout").value=state.layout;$("changesToggle").checked=state.changes;$("searchOnly").checked=state.searchOnly;$("search").value=state.query;applyFilters(true);}});
function reset() {Object.assign(state,{file:"",files:null,query:"",confidence:"all",kind:"all",status:"all",conditional:false,changes:false,selected:null,focusRoot:null,hops:0,overview:false,searchOnly:false,external:false,bookRoot:null});history.length=0;$("search").value="";$("filePickSearch").value="";$("results").replaceChildren();$("changesToggle").checked=false;$("searchOnly").checked=false;closeSource();applyFilters(true);}
$("resetBtn").addEventListener("click",reset); $("clearFilters").addEventListener("click",reset);
cy.on("tap","node",ev=>{const id=ev.target.id();if(state.selected===id){state.selected=null;applyFilters();}else selectNode(id);});
cy.on("tap",ev=>{if(ev.target===cy){state.selected=null;applyFilters();}});
cy.on("dbltap","node",ev=>openSource(ev.target));

// Source is a snapshot from the common payload, never a live filesystem fetch.
let sourceNode=null, sourceReturn=null;
function openSource(node) {
  $("tip").style.display="none";
  sourceNode=node; sourceReturn=document.activeElement;
  const d=node.data();$("sourceTitle").textContent=d.id;
  $("sourceVersion").value=d.status==="removed"?"old":"new";
  $("sourceVersion").hidden=!diffMode;$("sourcePanel").hidden=false;renderSource();$("closeSource").focus();
}
function renderSource() {
  const d=sourceNode.data(), version=$("sourceVersion").value;
  const text=((DATA.sources||{})[version]||{})[d.file];
  $("sourceLocation").textContent=(version==="old"?"旧版本":"新版本")+" · "+(d.file||"目标未解析")+" · L"+(d.lineno||"—")+" · 生成时源码快照";
  const start=d.lineno||0, end=d.end_lineno||start;
  if(text==null) {$("sourceCode").textContent=d.kind==="ghost"?"目标尚未解析，无法显示目标源码。请查看入边的调用位置。":"此版本没有可用源码（文件未保留、读取失败或该符号不存在）。";return;}
  // Node line ranges describe its represented version only; do not highlight
  // the other snapshot with stale line numbers.
  const ownVersion=d.status==="removed"?"old":"new";
  $("sourceCode").innerHTML=text.split(/\r?\n/).map((line,i)=>'<span class="code-line'+(version===ownVersion&&i+1>=start&&i+1<=end?' active':'')+'"><em>'+(i+1)+'</em>'+esc(line)+'</span>').join("");
  const active=$("sourceCode").querySelector(".active");if(active)active.scrollIntoView({block:"center"});else $("sourceCode").scrollTop=0;
}
function closeSource() {if(!$("sourcePanel").hidden){$("sourcePanel").hidden=true;if(sourceReturn&&sourceReturn.focus)sourceReturn.focus();}}
$("sourceVersion").addEventListener("change",renderSource);$("closeSource").addEventListener("click",closeSource);
$("sourceBtn").addEventListener("click",()=>{if(state.selected)openSource(cy.$id(state.selected));});
$("sourcePanel").addEventListener("keydown",e=>{if(e.key!=="Tab")return;const controls=[...$("sourcePanel").querySelectorAll("button,select,[tabindex]")].filter(el=>!el.hidden);const first=controls[0],last=controls[controls.length-1];if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus();}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus();}});

const tip=$("tip");
function showTip(content,pos) {const rect=$("cy").getBoundingClientRect();tip.innerHTML=content;tip.style.display="block";tip.style.left=Math.max(8,Math.min(rect.x+pos.x+16,innerWidth-tip.offsetWidth-10))+"px";tip.style.top=Math.max(8,Math.min(rect.y+pos.y+12,innerHeight-tip.offsetHeight-10))+"px";}
cy.on("mouseover","node",ev=>{
  const d=ev.target.data();let t="<b>"+esc(d.id)+"</b><br>类别："+esc(KIND_TEXT[d.kind]||d.kind);
  if(d.status)t+=" · 变更："+esc(STATUS_TEXT[d.status]||d.status);
  if(d.kind==="ghost")t+="<br>未定调用："+d.count+" 处"+(d.external?" · 已知外部（标准库/外部模块）":"")+"<br>位置：见入边 tooltip（按调用点）";
  else if(dataKinds.has(d.kind))t+="<br>属于："+esc(d.owner)+(d.note?"<br>"+esc(d.note):"")+"<br>位置："+esc(d.file)+" L"+d.lineno;
  else t+="<br>参数：( "+esc((d.params||[]).join(", "))+" )<br>控制结构："+(Object.entries(d.control||{}).map(([k,v])=>esc(k)+"×"+v).join("　")||"—")+(d.doc?"<br>说明："+esc(d.doc):"")+"<br>位置："+esc(d.file)+" L"+d.lineno+"<br>双击查看源码 · 调用度数 "+(degrees.get(d.id)||0);
  showTip(t,ev.renderedPosition||ev.position);
});
cy.on("mouseover","edge",ev=>{
  const d=ev.target.data();let t=(d.dkind?(DKIND_TEXT[d.dkind]||d.dkind)+"：":"")+"<b>"+esc(d.source)+"</b> → <b>"+esc(d.target)+"</b>";
  updateEdgeLabels(ev.target.id());
  t+="<br>可信度："+esc(d.confidence||"未标注");
  if(d.dkind)t+="<br>表达式："+esc(d.expr);else t+="<br>实参：( "+esc((d.args||[]).join(", "))+" )";
  if(!d.dkind)t+="<br>"+edgeIO(d).map(esc).join("<br>")+"<br>以上是源码表达式，返回式为候选，不代表本次实际数值。";
  if(d.external)t+="<br>已知外部目标（标准库/外部模块，非本项目函数）";
  if(d.guards&&d.guards.length) {
    const kinds={if:"if",ternary:"三元",loop:"循环",optional_chain:"可选链",logical:"短路"};
    t+="<br>执行条件："+d.guards.map(g=>esc(kinds[g.kind]||g.kind)+" · "+(g.branch==="negative"?"否":"是")+"分支 · "+esc(g.expr)+" · L"+g.lineno).join("<br>　　　　");
  } else if(d.conditional)t+="<br>执行条件："+esc(d.condition);
  t+="<br>行号：L"+d.lineno;
  if(d.status)t+=" · 变更："+esc(STATUS_TEXT[d.status]||d.status);
  if(d.note)t+="<br>说明："+esc(d.note);
  showTip(t,ev.renderedPosition||ev.position);
});
cy.on("mouseout","node edge",()=>{tip.style.display="none";updateEdgeLabels();});
document.addEventListener("pointermove",e=>{if(!e.target.closest("#cy"))tip.style.display="none";});

// Background file regions follow graph pan/zoom without adding semantic nodes.
function canvasContext(id) {const c=$(id),r=c.getBoundingClientRect(),ratio=devicePixelRatio||1;
  if(c.width!==Math.round(r.width*ratio)||c.height!==Math.round(r.height*ratio)){c.width=Math.round(r.width*ratio);c.height=Math.round(r.height*ratio);}
  const ctx=c.getContext("2d");ctx.setTransform(ratio,0,0,ratio,0,0);ctx.clearRect(0,0,r.width,r.height);return ctx;}
function drawGroups() {
  const ctx=canvasContext("groups");
  if(state.layout==="atlas"&&atlasPlacement) {
    const zoom=cy.zoom(),pan=cy.pan();if(zoom<.45)return;
    atlasPlacement.regions.filter(r=>r.members.length>1).forEach(r=>{const c=fileColor(r.id),nodes=cy.collection(r.members.map(id=>cy.$id(id))),b=nodes.boundingBox();
      const x=b.x1*zoom+pan.x-14,y=b.y1*zoom+pan.y-24,w=b.w*zoom+28;
      ctx.strokeStyle=c+"33";ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(x,y+7);ctx.lineTo(x+Math.min(w,160),y+7);ctx.stroke();
      ctx.fillStyle=c;ctx.font="10px system-ui";ctx.fillText("调用分区 "+(r.id+1)+" · "+r.members.length+" 符号",x,y,Math.max(1,w));
    });return;
  }
  if(state.layout==="forest"&&forestModel&&forestPlacement) {
    const z=cy.zoom(),pan=cy.pan();
    forestPlacement.regions.forEach(r=>{
      const group=cy.collection(r.members.map(id=>cy.$id(id))),b=group.boundingBox({includeLabels:false});
      const color=r.cyclic?"#b87920":r.isolated?"#718391":fileColor(r.id);
      const x=b.x1*z+pan.x-22,y=b.y1*z+pan.y-38,w=b.w*z+44,h=b.h*z+60;
      ctx.fillStyle=color+"09";ctx.strokeStyle=color+"55";ctx.lineWidth=1;ctx.fillRect(x,y,w,h);ctx.strokeRect(x,y,w,h);
      ctx.fillStyle=color;ctx.font="600 11px system-ui";
      const label=r.cyclic?"↻ 循环组 · 不计入无环主干":r.isolated?"独立函数 · 当前范围无确定的非循环调用":"调用分区 "+(r.id+1)+" · 当前横轴 "+r.path.length+" 函数 · Dagre";
      if(z>=.4)ctx.fillText(label,x+10,y+19,Math.max(1,w-20));
    });return;
  }
  if(state.layout==="flow"&&flowModel&&flowPlacement) {
    const z=cy.zoom(),p=cy.pan(), needed=new Set(flowModel.path);
    const boxes=flowPlacement.boxes.filter(b=>needed.has(b.component)||flowModel.components[b.component].cyclic).map(b=>{
      const c=flowModel.components[b.component], group=cy.collection(c.members.map(id=>cy.$id(id)));
      const q=group.boundingBox({includeLabels:false});
      return {...b,x1:q.x1-18,y1:q.y1-18,w:q.w+36,h:q.h+36,x:(q.x1+q.x2)/2,y:(q.y1+q.y2)/2};
    });
    const path=flowModel.path.map(id=>boxes.find(b=>b.component===id)).filter(Boolean);
    if(path.length>1){ctx.beginPath();ctx.strokeStyle="#087d8544";ctx.lineWidth=3;ctx.setLineDash([3,6]);path.forEach((b,i)=>{const x=b.x*z+p.x,y=b.y*z+p.y;i?ctx.lineTo(x,y):ctx.moveTo(x,y);});ctx.stroke();ctx.setLineDash([]);}
    boxes.filter(b=>flowModel.components[b.component].cyclic).forEach(b=>{
      const x=b.x1*z+p.x-10,y=b.y1*z+p.y-18,w=b.w*z+20,h=b.h*z+36;
      ctx.fillStyle="#087d8508";ctx.strokeStyle="#087d8566";ctx.strokeRect(x,y,w,h);ctx.fillRect(x,y,w,h);
      ctx.fillStyle="#087d85";ctx.font="11px system-ui";ctx.fillText("循环组 · "+flowModel.components[b.component].members.length+" 函数",x+8,y+15);
    });
    return;
  }
  if(state.layout!=="files")return;
  const groups=new Map();visibleNodes().forEach(n=>{const f=n.data("file")||"未定目标";if(!groups.has(f))groups.set(f,cy.collection());groups.set(f,groups.get(f).union(n));});
  const z=cy.zoom(),p=cy.pan();groups.forEach((nodes,f)=>{const b=nodes.boundingBox(),c=fileColors.get(f)||"#84959f";
    const x=b.x1*z+p.x-22,y=b.y1*z+p.y-38,w=b.w*z+44,h=b.h*z+60;
    ctx.fillStyle=c+"09";ctx.strokeStyle=c+"55";ctx.lineWidth=1;ctx.beginPath();ctx.rect(x,y,w,h);ctx.fill();ctx.stroke();
    ctx.font="600 11px system-ui";ctx.fillStyle=c;ctx.fillText(f+" · "+nodes.length,x+10,y+19,Math.max(1,w-20));
  });
}
let drawPending=false;cy.on("pan zoom position",()=>{if(!drawPending){drawPending=true;requestAnimationFrame(()=>{drawPending=false;drawGroups();});}});
new ResizeObserver(()=>{cy.resize();drawGroups();}).observe($("stage"));

// Particles illustrate static data relations only; never imply execution order.
let frame=0, flowFrames=0, lastFrame=0;
const reduced=matchMedia("(prefers-reduced-motion: reduce)");
function animateFlow(now) {
  frame=0;if(!$("animateToggle").checked||document.hidden||reduced.matches)return;
  if(now-lastFrame>32){lastFrame=now;const ctx=canvasContext("flow"), edges=cy.edges("[dkind]").filter(e=>e.visible()).slice(0,60);flowFrames++;
    edges.forEach((e,i)=>{const a=e.renderedSourceEndpoint(),b=e.renderedTargetEndpoint(),m=e.renderedMidpoint();
      if(!a||!b||!m||![a.x,a.y,b.x,b.y,m.x,m.y].every(Number.isFinite))return;
      const t=(now/1800+i*.137)%1,c={x:2*m.x-(a.x+b.x)/2,y:2*m.y-(a.y+b.y)/2};
      const x=(1-t)*(1-t)*a.x+2*(1-t)*t*c.x+t*t*b.x,y=(1-t)*(1-t)*a.y+2*(1-t)*t*c.y+t*t*b.y;
      ctx.fillStyle=e.data("confidence")==="unresolved"?"#8a96a1":"#078d9c";ctx.beginPath();ctx.arc(x,y,3,0,Math.PI*2);ctx.fill();
    });$("flow").dataset.frames=flowFrames;$("flow").dataset.edges=edges.length;
  }frame=requestAnimationFrame(animateFlow);
}
function updateFlow() {if(frame)cancelAnimationFrame(frame);frame=0;canvasContext("flow");
  if($("animateToggle").checked){if(!$("dataToggle").checked){$("dataToggle").checked=true;applyFilters(true);}if(!reduced.matches&&!document.hidden&&(DATA.data_edges||[]).length)frame=requestAnimationFrame(animateFlow);}
  $("animationNote").textContent=reduced.matches?"系统已启用减少动态效果，粒子已暂停。":!(DATA.data_edges||[]).length?"此快照没有已分析的数据边；旧 JS/TS 快照可重新分析生成。":"";
}
$("animateToggle").addEventListener("change",updateFlow);document.addEventListener("visibilitychange",updateFlow);reduced.addEventListener("change",updateFlow);
applyFilters(true);
