/* The same bounded projection as overview.project_overview, for offline expansion. */
(function(root){
  "use strict";
  function children(model,focus){
    const groups=model.groups;
    if(focus.startsWith("more:")){const at=focus.lastIndexOf(":"),parent=focus.slice(5,at),offset=Number(focus.slice(at+1));return children(model,parent).slice(offset);}
    if(focus==="project")return model.entries;
    if(model.sections[focus])return model.sections[focus].roots.map(target=>({target,relation:"contains"}));
    if(focus.startsWith("members:"))return groups[focus.slice(8)].members.map(operation=>({operation,relation:"contains"}));
    const group=groups[focus],result=group.children.slice();
    if(group.members.length>1)result.push({members:focus,relation:"contains"});
    if(group.uncertain.length)result.push({uncertain:focus,relation:"uncertain"});
    return result;
  }
  function project(model,limit=10,language="zh",focus="project"){
    if(!Number.isInteger(limit)||limit<1||limit>100)throw Error("overview limit must be from 1 to 100");
    focus=model.group_of[focus]||focus;
    const groups=model.groups,zh=language==="zh";
    let title=zh?"项目逻辑概览":"Project logic overview";
    if(groups[focus])title=groups[focus].labels[language];
    else if(model.sections[focus])title=model.sections[focus].labels[language];
    else if(focus.startsWith("members:"))title=zh?"组内操作":"Operations in this group";
    else if(focus.startsWith("more:"))title=zh?"其余逻辑分支":"More logic branches";
    const first={id:"n0",parent:null,text:title,kind:"root",expand:focus};
    if(groups[focus])Object.assign(first,{group:focus,symbol:groups[focus].members[0],count:groups[focus].members.length});
    if(groups[focus]?.internal_conditions.length)first.internal_conditions=groups[focus].internal_conditions.length;
    const items=[first],seen=new Set(groups[focus]?[focus]:[]),queue=[[first,focus]];
    function append(parent,candidate){
      const item={id:"n"+items.length,parent:parent.id,relation:candidate.relation||"calls"};
      if(candidate.section){
        const key=candidate.section;Object.assign(item,{text:model.sections[key].labels[language],kind:"section",section:key,count:model.sections[key].roots.length,expand:key});queue.push([item,key]);
      }else if(candidate.target){
        const key=candidate.target,group=groups[key],repeated=seen.has(key);
        Object.assign(item,{text:(repeated?(zh?"参见：":"See: "):"")+group.labels[language],kind:repeated?"reference":group.kind,
          group:key,symbol:group.members[0],count:group.members.length,expand:key,label_source:group.label_sources[language]});
        if(group.internal_conditions.length)item.internal_conditions=group.internal_conditions.length;
        if(candidate.conditional){
          const partial=candidate.conditional<(candidate.calls||candidate.conditional);
          item.condition=partial?(zh?"部分调用有条件":"Some calls are conditional"):(zh?"满足条件时调用":"Called under a condition");
          item.guards=(candidate.guards||[]).slice(0,2).map(s=>Array.from(s).slice(0,120).join(""));
          if((candidate.guards||[]).length>2||(candidate.guards||[]).some(s=>Array.from(s).length>120))item.guards_truncated=true;
        }
        if(!repeated){seen.add(key);queue.push([item,key]);}
      }else if(candidate.operation){
        const member=model.members[candidate.operation];Object.assign(item,{text:member.labels[language],kind:"operation",symbol:member.id,label_source:member.label_sources[language]});
      }else if(candidate.members){
        const key=candidate.members,count=groups[key].members.length;Object.assign(item,{text:zh?"展开 "+count+" 项内部操作":"Explore "+count+" internal operations",kind:"members",count,expand:"members:"+key,group:key});
      }else if(candidate.uncertain){
        const key=candidate.uncertain,count=groups[key].uncertain.length;Object.assign(item,{text:zh?"另有 "+count+" 处外部或未定调用":count+" external or uncertain call sites",kind:"uncertain",count,group:key});
      }
      items.push(item);
    }
    for(let cursor=0;cursor<queue.length;cursor++){
      const [parent,key]=queue[cursor],branches=children(model,key),available=limit-items.length;
      if(!branches.length)delete parent.expand;
      else if(!available)parent.hidden=branches.length;
      else{
        if(available===1&&branches.length>1){
          append(parent,branches[0]);let origin=key,offset=1;
          if(key.startsWith("more:")){const at=key.lastIndexOf(":");origin=key.slice(5,at);offset+=Number(key.slice(at+1));}
          parent.more="more:"+origin+":"+offset;parent.remaining=branches.length-1;continue;
        }
        const capacity=key==="project"&&limit>=6&&branches.length>3?Math.min(available,3):available;
        const shown=branches.length<=capacity?branches.length:capacity-1;
        branches.slice(0,shown).forEach(child=>append(parent,child));
        if(shown<branches.length){
          let offset=shown,origin=key;
          if(key.startsWith("more:")){const at=key.lastIndexOf(":");origin=key.slice(5,at);offset+=Number(key.slice(at+1));}
          const count=branches.length-shown;items.push({id:"n"+items.length,parent:parent.id,kind:"fold",text:zh?"其余 "+count+" 条逻辑分支":count+" more logic branches",count,expand:"more:"+origin+":"+offset,relation:"contains"});
        }
      }
    }
    return {schema:model.schema,language,limit,focus,nodes:items,summary:{...model.summary}};
  }
  root.MakoOverview={project};
  if(typeof document==="undefined"||!document.getElementById("overviewTree"))return;
  const $=id=>document.getElementById(id),model=root.OVERVIEW_MODEL,settings=root.OVERVIEW_SETTINGS;
  let focus=settings.focus||"project",limit=settings.limit||10,language=settings.language||"zh",view,history=[];
  const text=(zh,en)=>language==="zh"?zh:en;
  function make(tag,value,className){const el=document.createElement(tag);if(value!=null)el.textContent=value;if(className)el.className=className;return el;}
  function navigate(target){if(target===focus)return;history.push(focus);focus=target;render();}
  function evidence(node){
    $("evidence").hidden=false;$("evidenceTitle").textContent=node.text;const body=$("evidenceBody");body.replaceChildren();
    const ids=node.group?model.groups[node.group].members:node.symbol?[node.symbol]:[];
    const list=make("div");
    ids.forEach(id=>{
      const member=model.members[id],details=make("details"),summary=make("summary",member.labels[language]);
      details.append(summary,make("p",id+" · "+(member.file||"")+":"+(member.lineno||"?"),"source-location"));
      const origin=member.label_sources[language],origins={name:text("函数名称推导","function name"),structure:text("代码结构概括","code structure"),docstring:text("函数文档","docstring"),mako:text("mako 注释","mako comment")};details.append(make("p",text("说明来源：","Description source: ")+(origins[origin]||origin),"source-location"));
      member.annotations.forEach(note=>details.append(make("p",note.text)));
      const source=model.sources[member.file];
      if(source!=null){const pre=make("pre"),code=make("code",source.split(/\r?\n/).slice(Math.max(0,(member.lineno||1)-1),Math.min(member.end_lineno||member.lineno||1,(member.lineno||1)+79)).join("\n"));pre.append(code);details.append(pre);}
      list.append(details);
    });
    if(node.guards?.length)list.append(make("p",text("条件：","Conditions: ")+node.guards.join("; ")));
    if(node.group)model.groups[node.group].internal_conditions.forEach(call=>list.append(make("p",text("组内条件：","Internal condition: ")+(call.guards.map(g=>["negative","false","falsy","else"].includes(g.branch)?"not ("+(g.expr||g.text||"")+")":g.expr||g.text||"").join("; ")||call.condition||text("条件已识别","condition detected")),"source-location")));
    if(node.kind==="uncertain"&&node.group){
      model.groups[node.group].uncertain.forEach(call=>list.append(make("p",String(call.target)+" · "+call.confidence+" · L"+(call.lineno||"?"),"source-location")));
    }
    body.append(list);$("evidence").scrollIntoView({block:"nearest",behavior:"auto"});
  }
  function render(){
    view=project(model,limit,language,focus);root.makoOverview={model,view,navigate};
    $("aiOutput").hidden=true;$("aiOutput").value="";$("copyStatus").textContent="";
    $("evidence").hidden=true;$("back").disabled=!history.length;$("limit").value=limit;$("language").value=language;
    $("viewTitle").textContent=view.nodes[0].text;
    $("scope").textContent=text(model.summary.functions+" 个函数，归为 "+model.summary.groups+" 组 · 本页 "+view.nodes.length+" 个节点",model.summary.functions+" functions in "+model.summary.groups+" groups · "+view.nodes.length+" nodes on this page");
    $("back").textContent=text("返回上层","Back");$("home").textContent=text("整个项目","Whole project");
    $("limitLabel").textContent=text("节点上限","Node limit");$("closeEvidence").textContent=text("收起依据","Close evidence");
    const tree=$("overviewTree");tree.replaceChildren();const lists=new Map([[null,tree]]);
    view.nodes.forEach(node=>{
      const li=make("li"),row=make("div",null,"tree-row"),button=make("button",node.text,"node-label");
      li.dataset.node=node.id;li.dataset.kind=node.kind;button.type="button";
      if(node.expand){button.addEventListener("click",()=>navigate(node.expand));button.setAttribute("aria-label",node.text+text("，展开","; expand"));}
      else button.addEventListener("click",()=>evidence(node));
      row.append(button);
      if(node.condition)row.append(make("span",text("有条件","Conditional"),"condition"));
      if(node.kind==="cycle")row.append(make("span",text("循环组","Cycle"),"condition"));
      if(node.internal_conditions)row.append(make("span",text("内部有条件","Internal conditions"),"condition"));
      if(node.expand&&node.expand!==focus)row.append(make("span","↗","expand-mark"));
      if(node.more){const more=make("button",text("其余 "+node.remaining+" 项",node.remaining+" more"),"more-button");more.type="button";more.addEventListener("click",()=>navigate(node.more));row.append(more);}
      if(node.symbol||node.group){const detail=make("button",text("依据","Evidence"),"evidence-button");detail.type="button";detail.addEventListener("click",()=>evidence(node));row.append(detail);}
      li.append(row);const childrenList=make("ul");li.append(childrenList);lists.set(node.id,childrenList);lists.get(node.parent).append(li);
    });
    $("download").textContent=text("复制 AI 概览","Copy AI overview");
  }
  $("back").addEventListener("click",()=>{if(history.length){focus=history.pop();render();}});
  $("home").addEventListener("click",()=>{history=[];focus="project";render();});
  $("limit").addEventListener("change",()=>{const next=Number($("limit").value);if(Number.isInteger(next)&&next>=1&&next<=100){limit=next;render();}else $("limit").value=limit;});
  $("language").addEventListener("change",()=>{language=$("language").value;render();});
  $("closeEvidence").addEventListener("click",()=>{$("evidence").hidden=true;});
  $("download").addEventListener("click",async()=>{
    const output=$("aiOutput");output.hidden=false;output.value=JSON.stringify(view);output.focus();output.select();
    try{await navigator.clipboard.writeText(output.value);$("copyStatus").textContent=text("已复制","Copied");}catch(_){$("copyStatus").textContent=text("已选中，可直接复制","Selected; copy the text");}
  });
  render();
})(typeof globalThis!=="undefined"?globalThis:this);
