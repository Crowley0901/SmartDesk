"use strict";
const $ = id => document.getElementById(id);
const el = (tag,txt,cls) => {const n=document.createElement(tag);if(txt!==undefined)n.textContent=txt;if(cls)n.className=cls;return n;};
let selected=null,selectionVersion=0,loading=false,pendingRef=null,session=null,authEpoch=0,adminBefore=null,adminEpoch=0,resetTarget=null;
let membershipTarget=null,policyTarget=null;
let queueEpoch=0,queueOffset=0,queueFilters={},exportBusy=false,queueReady=false;const queueLimit=20;
const categories=["Access","Network","Hardware","Software","Security","General"],priorities=["Normal","High","Critical"];
function notify(message,error=false){$("notice").textContent=message;$("notice").className=error?"error":""}
async function api(path,body){
 const epoch=authEpoch;
 const r=await fetch(path,body!==undefined?{method:"POST",headers:{"Content-Type":"application/json","X-SmartDesk-Request":"1"},body:JSON.stringify(body)}:{});
 const d=await r.json();
 if(epoch!==authEpoch)throw Error("Session changed.");
 if(!r.ok){if(r.status===401&&path!=="/api/auth/login")showLogin();throw Error(typeof d.detail==="string"?d.detail:"Check required fields and try again.");}
 return d;
}
function showLogin(){
 authEpoch++;selectionVersion++;escalationEpoch++;adminEpoch++;queueEpoch++;queueOffset=0;queueFilters={};exportBusy=false;queueReady=false;$("export-queue").disabled=true;$("queue-filter").reset();$("queue-count").textContent="";$("queue-prev").disabled=true;$("queue-next").disabled=true;session=null;selected=null;pendingRef=null;
 $("workspace").hidden=true;$("login-box").hidden=false;$("logout").hidden=true;$("identity").textContent="Local workspace";
 if($("dialog").open)$("dialog").close();
 if($("reset-dialog").open)$("reset-dialog").close();resetTarget=null;
 for(const id of ["membership-dialog","policy-dialog"])if($(id).open)$(id).close();membershipTarget=null;policyTarget=null;
 $("admin-panel").hidden=true;$("admin-toggle").setAttribute("aria-expanded","false");$("admin-toggle").hidden=true;
 for(const id of ["team-list","account-list","admin-history"])$(id).replaceChildren();
 for(const id of ["team-form","account-form","reset-form"])$(id).reset();$("admin-status").textContent="";
 for(const id of ["metrics","queue","escalation-list"])$(id).replaceChildren();
 $("detail").replaceChildren(el("h2","Incident details"),el("p","Select an incident or create one."));
 $("create-form").reset();
}
async function enter(user){
 session=user;authEpoch++;$("login-box").hidden=true;$("workspace").hidden=false;$("logout").hidden=false;
 $("identity").textContent=user.username+" · "+user.role+" · "+user.team;
 $("new-ticket").hidden=user.role==="viewer";$("scan-escalations").hidden=user.role!=="admin";$("admin-toggle").hidden=user.role!=="admin";
 const teams=await api("/api/teams");
 $("new-team").replaceChildren(...teams.map(t=>new Option(t,t)));$("new-team").value=user.team;
 $("queue-team-label").hidden=user.role!=="admin";$("team-filter").replaceChildren(new Option("All teams",""),...teams.map(t=>new Option(t,t)));
 await refresh();
}
function adminStatus(message,error=false){$("admin-status").textContent=message;$("admin-status").classList.toggle("error",error)}
function directoryRow(title,subtitle){const row=el("div",undefined,"directory-row"),text=el("div");text.append(el("strong",title),el("small",subtitle));row.append(text);return row}
async function loadAdmin(append=false){
 if(session?.role!=="admin")return;
 const epoch=++adminEpoch;
 const result=await api("/api/admin"+(append&&adminBefore?"?before="+adminBefore:""));
 if(epoch!==adminEpoch||session?.role!=="admin")return;
 if(!append){
  const teamSelect=$("team-filter"), teamValue=teamSelect.value;
  teamSelect.replaceChildren(new Option("All teams",""),...result.teams.map(t=>new Option(t.name,t.name)));
  if(result.teams.some(t=>t.name===teamValue))teamSelect.value=teamValue;
  $("team-list").replaceChildren(...result.teams.map(t=>{
    const row=directoryRow(t.name,t.active_accounts+" active accounts · "+t.active_incidents+" active incidents");
    const edit=el("button","SLA policy","secondary");edit.setAttribute("aria-label","SLA policy for "+t.name);
    edit.addEventListener("click",async()=>{edit.disabled=true;try{
      const data=await api("/api/admin/teams/"+encodeURIComponent(t.name)+"/sla");
      policyTarget={team:t.name,revision:data.revision};$("policy-target").textContent=t.name+" · Revision "+data.revision;
      $("policy-form").reset();$("policy-fields").replaceChildren();
      for(const [priority,durations] of Object.entries(data.durations))for(const [key,title] of [["response_minutes","response"],["resolution_minutes","resolution"]]){
        const label=el("label",priority+" "+title+" (min)"),input=el("input");input.type="number";input.name=priority.toLowerCase()+"_"+key;input.min="1";input.max="43200";input.step="1";input.required=true;input.value=durations[key];label.append(input);$("policy-fields").append(label);
      }
      $("policy-status").textContent="";$("policy-dialog").showModal();
    }catch(e){adminStatus(e.message,true)}finally{edit.disabled=false}});row.append(edit);return row;
  }));
  for(const id of ["account-team","new-team"]){const select=$(id),value=select.value;select.replaceChildren(...result.teams.map(t=>new Option(t.name,t.name)));if(result.teams.some(t=>t.name===value))select.value=value;else if(id==="new-team")select.value=session.team;}
  $("account-list").replaceChildren(...result.accounts.map(a=>{
    const row=directoryRow(a.username,a.role+" · "+a.team),controls=el("div",undefined,"directory-actions");
    controls.append(tag(a.active?"active":"disabled"));
    const reset=el("button","Reset password","secondary");reset.setAttribute("aria-label","Reset password for "+a.username);
    reset.addEventListener("click",()=>{resetTarget=a.username;$("reset-target").textContent="Account: "+a.username;$("reset-status").textContent="";$("reset-form").reset();$("reset-dialog").showModal()});controls.append(reset);
    if(a.username!==session.username){
    const edit=el("button","Edit membership","secondary");edit.setAttribute("aria-label","Edit membership for "+a.username);
    edit.addEventListener("click",()=>{membershipTarget=a;const form=$("membership-form");form.elements.team.replaceChildren(...result.teams.map(t=>new Option(t.name,t.name)));form.elements.role.value=a.role;form.elements.team.value=a.team;$("membership-target").textContent="Account: "+a.username;$("membership-status").textContent="";$("membership-dialog").showModal()});controls.append(edit);
    const toggle=el("button",a.active?"Disable":"Enable","secondary");toggle.setAttribute("aria-label",(a.active?"Disable ":"Enable ")+a.username);toggle.addEventListener("click",async()=>{
       if(a.active&&!window.confirm("Disable "+a.username+" and revoke all sessions?"))return;
       toggle.disabled=true;try{await api("/api/admin/accounts/"+encodeURIComponent(a.username)+"/state",{active:!a.active});adminStatus("Account access updated.");await loadAdmin()}catch(e){adminStatus(e.message,true)}finally{toggle.disabled=false}
    });controls.append(toggle);}
    row.append(controls);return row;
  }));
  $("admin-history").replaceChildren();
 }
 if(!result.events.length&&!append)$("admin-history").append(el("p","No administrative actions recorded yet."));
 for(const e of result.events)$("admin-history").append(directoryRow(e.action.replaceAll("_"," ")+" · "+e.target,e.actor+" · "+e.source+" · "+fmt(e.occurred_at)+" · "+e.detail));
 adminBefore=result.next_before;$("admin-more").hidden=!adminBefore;
}
$("admin-toggle").addEventListener("click",async()=>{const panel=$("admin-panel");panel.hidden=!panel.hidden;$("admin-toggle").setAttribute("aria-expanded",String(!panel.hidden));if(!panel.hidden)try{await loadAdmin()}catch(e){adminStatus(e.message,true)}});
$("admin-refresh").addEventListener("click",()=>loadAdmin().catch(e=>adminStatus(e.message,true)));
$("admin-more").addEventListener("click",()=>loadAdmin(true).catch(e=>adminStatus(e.message,true)));
for(const [id,path,success] of [["team-form","teams","Team created."],["account-form","accounts","Account created."]]){
 $(id).addEventListener("submit",async e=>{e.preventDefault();const form=e.currentTarget,button=form.querySelector("button");button.disabled=true;const body=Object.fromEntries(new FormData(form));try{await api("/api/admin/"+path,body);form.reset();adminStatus(success);await loadAdmin()}catch(err){adminStatus(err.message,true)}finally{if(form.elements.password)form.elements.password.value="";button.disabled=false}})
}
$("reset-cancel").addEventListener("click",()=>$("reset-dialog").close());
$("reset-dialog").addEventListener("close",()=>{$("reset-form").reset();resetTarget=null;$("reset-status").textContent=""});
$("reset-form").addEventListener("submit",async e=>{e.preventDefault();const form=e.currentTarget,target=resetTarget,btn=form.querySelector("button[type=submit]");if(!target)return;btn.disabled=true;try{await api("/api/admin/accounts/"+encodeURIComponent(target)+"/password",{password:form.elements.password.value});$("reset-dialog").close();if(target===session?.username){showLogin();$("login-status").textContent="Password changed. Sign in again."}else{adminStatus("Password reset; all account sessions revoked.");await loadAdmin()}}catch(err){$("reset-status").textContent=err.message}finally{form.reset();btn.disabled=false}});
for(const name of ["membership","policy"]){
 $(name+"-cancel").addEventListener("click",()=>$(name+"-dialog").close());
 $(name+"-dialog").addEventListener("close",()=>{$(name+"-form").reset();$(name+"-status").textContent="";if(name==="membership")membershipTarget=null;else policyTarget=null});
}
$("membership-form").addEventListener("submit",async e=>{
 e.preventDefault();const form=e.currentTarget,a=membershipTarget;if(!a)return;const button=form.querySelector("button[type=submit]");button.disabled=true;
 try{await api("/api/admin/accounts/"+encodeURIComponent(a.username)+"/membership",{role:form.elements.role.value,team:form.elements.team.value,expected_role:a.role,expected_team:a.team,expected_active:!!a.active});$("membership-dialog").close();adminStatus("Membership saved.");await loadAdmin()}catch(err){$("membership-status").textContent=err.message}finally{button.disabled=false}
});
$("policy-form").addEventListener("submit",async e=>{
 e.preventDefault();const form=e.currentTarget,p=policyTarget;if(!p)return;const button=form.querySelector("button[type=submit]");button.disabled=true;
 const body={expected_revision:p.revision,reason:form.elements.reason.value};
 for(const k of ["critical","high","normal"])body[k]={response_minutes:Number(form.elements[k+"_response_minutes"].value),resolution_minutes:Number(form.elements[k+"_resolution_minutes"].value)};
 try{await api("/api/admin/teams/"+encodeURIComponent(p.team)+"/sla",body);$("policy-dialog").close();adminStatus("SLA policy saved.");await loadAdmin()}catch(err){$("policy-status").textContent=err.message}finally{button.disabled=false}
});
$("login-form").addEventListener("submit",async e=>{
 e.preventDefault();const form=e.currentTarget,btn=form.querySelector("button");btn.disabled=true;$("login-status").textContent="";
 try{const user=await api("/api/auth/login",Object.fromEntries(new FormData(form)));form.reset();await enter(user);}
 catch(err){$("login-status").textContent=err.message;}finally{btn.disabled=false;}
});
$("logout").addEventListener("click",async()=>{try{await api("/api/auth/logout",{});showLogin();}catch(err){notify(err.message,true)}});
function tag(t){return el("span",t,"tag "+t.toLowerCase())}
function fmt(s){return s?new Date(s).toLocaleString():"—"}
function field(form,label,name,options,value){const wrapper=el("label",label);const select=el("select");select.name=name;select.setAttribute("aria-label",label);for(const option of options){const opt=el("option",option);opt.value=option;select.append(opt)}if(value!==undefined)select.value=value;wrapper.append(select);form.append(wrapper);return wrapper}
function renderMetrics(d){const root=$("metrics");root.replaceChildren();for(const [name,value] of [["Total incidents",d.total],["Active",d.active],["Response breached",d.response_breached],["Resolution breached",d.resolution_breached]]){const n=el("div",undefined,"metric");n.append(el("span",name),el("strong",String(value)));root.append(n)}}
function renderQueue(rows){const root=$("queue");root.replaceChildren();if(!rows.length){root.append(el("p","No incidents in this queue."));return}
for(const t of rows){const b=el("button",undefined,"ticket");b.type="button";b.setAttribute("aria-pressed",String(selected===t.id));b.append(el("small","INC-"+String(t.id).padStart(4,"0")+" · "+t.status),el("strong",t.title),tag(t.priority),el("small","  "+t.category+" · "+(t.assignee||"Unassigned")));if(Object.values(t.sla).some(x=>x.state==="breached"&&!x.completed_at)){b.append(el("small"," · Escalation due"))}b.addEventListener("click",()=>selectTicket(t.id));root.append(b)}}
let escalationBefore=null,escalationEpoch=0;
function renderEscalations(rows,append=false){
 const root=$("escalation-list");if(!append)root.replaceChildren();
 if(!rows.length&&!append)root.append(el("p","No recorded escalations. Check for overdue incidents."));
 for(const item of rows){
  const card=el("div",undefined,"escalation-row"),info=el("div"),actions=el("div",undefined,"escalation-actions");
  info.append(el("strong",item.title),el("small","INC-"+String(item.ticket_id).padStart(4,"0")+" · "+(item.clock==="response"?"First response":"Resolution")+" missed · Due "+fmt(item.due_at)));
  actions.append(tag(item.status));
  const open=el("button","View incident","secondary");open.addEventListener("click",()=>selectTicket(item.ticket_id));actions.append(open);
  if(item.status==="delivered"&&session?.role!=="viewer"){const read=el("button","Mark read","secondary");read.addEventListener("click",async()=>{read.disabled=true;try{await api("/api/escalations/"+item.id+"/read",{});await loadEscalations()}catch(e){notify(e.message,true);read.disabled=false}});actions.append(read)}
  card.append(info,actions);root.append(card);
 }
 escalationBefore=rows.length===20?rows[rows.length-1].id:null;$("more-escalations").hidden=!escalationBefore;
}
async function loadEscalations(append=false){
 const epoch=++escalationEpoch, before=append?escalationBefore:null;
 const data=await api("/api/escalations?limit=20"+(before?"&before="+before:""));
 if(epoch===escalationEpoch)renderEscalations(data,append);
}
$("scan-escalations").addEventListener("click",async()=>{const btn=$("scan-escalations");btn.disabled=true;try{const scan=await api("/api/escalations/scan",{});const delivery=await api("/api/escalations/deliver",{});notify(scan.created+" new breaches · "+delivery.delivered+" delivered locally.");await refresh()}catch(e){notify(e.message,true);await loadEscalations().catch(()=>{})}finally{btn.disabled=false}});
$("more-escalations").addEventListener("click",async()=>{const btn=$("more-escalations");btn.disabled=true;try{await loadEscalations(true)}catch(e){notify(e.message,true)}finally{btn.disabled=false}});
async function refresh(){
 const epoch=++queueEpoch;
 queueReady=false;$("export-queue").disabled=true;
 $("queue-prev").disabled=true;$("queue-next").disabled=true;
 const query=new URLSearchParams({...queueFilters,limit:String(queueLimit),offset:String(queueOffset)});
 const [page,m]=await Promise.all([api("/api/queue?"+query),api("/api/metrics/summary"),loadEscalations()]);
 if(epoch!==queueEpoch)return;
 if(queueOffset>0&&!page.items.length){queueOffset=Math.max(0,Math.floor((page.total-1)/queueLimit)*queueLimit);return refresh();}
 renderQueue(page.items);renderMetrics(m);
 $("queue-count").textContent=page.total?String(page.offset+1)+"–"+String(page.offset+page.items.length)+" of "+page.total+" incidents":"0 incidents";
 queueReady=true;$("export-queue").disabled=exportBusy;
 $("queue-prev").disabled=!page.has_previous;$("queue-next").disabled=!page.has_next;
}
function submitQueueFilters(){
 queueFilters={};
 for(const [key,id] of [["search","search-filter"],["status","status-filter"],["priority","priority-filter"],["team","team-filter"]]){
  const value=$(id).value.trim();if(value&&(key!=="team"||session?.role==="admin"))queueFilters[key]=value;
 }
 queueOffset=0;refresh().catch(e=>notify(e.message,true));
}
$("export-queue").addEventListener("click",async()=>{
 if(!session||exportBusy||!queueReady)return;
 const epoch=authEpoch,query=new URLSearchParams(queueFilters);
 exportBusy=true;$("export-queue").disabled=true;
 try{
  const response=await fetch("/api/queue/export.csv?"+query);
  if(epoch!==authEpoch)return;
  if(!response.ok){const d=await response.json();if(response.status===401)showLogin();throw Error(typeof d.detail==="string"?d.detail:"Export failed.");}
  const blob=await response.blob();if(epoch!==authEpoch)return;
  const url=URL.createObjectURL(blob),link=el("a");
  link.href=url;link.download="smartdesk-sla-report.csv";document.body.append(link);link.click();link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1000);notify("CSV report downloaded for applied filters.");
 }catch(e){if(epoch===authEpoch)notify(e.message,true);}
 finally{if(epoch===authEpoch){exportBusy=false;$("export-queue").disabled=!queueReady;}}
});
$("queue-filter").addEventListener("submit",e=>{e.preventDefault();submitQueueFilters()});
$("clear-filters").addEventListener("click",()=>{$("queue-filter").reset();submitQueueFilters()});
$("queue-prev").addEventListener("click",()=>{queueOffset=Math.max(0,queueOffset-queueLimit);refresh().catch(e=>notify(e.message,true))});
$("queue-next").addEventListener("click",()=>{queueOffset+=queueLimit;refresh().catch(e=>notify(e.message,true))});

async function selectTicket(id){const epoch=++selectionVersion;selected=id;try{const t=await api("/api/tickets/"+id);const agents=await api("/api/teams/"+encodeURIComponent(t.team)+"/agents");if(epoch!==selectionVersion)return;renderDetail(t,agents);await refresh()}catch(e){notify(e.message,true)}}
function renderDetail(t,agents){const d=$("detail");d.replaceChildren(el("small","INC-"+String(t.id).padStart(4,"0")+" · Version "+t.version),el("h2",t.title),el("p",t.description));const facts=el("div",undefined,"facts");facts.append(tag(t.status),tag(t.priority),tag(t.category),tag(t.assignee||"Unassigned"),tag(t.team));d.append(facts);
const grid=el("div",undefined,"deadline-grid");for(const [key,title] of [["response","First response"],["resolution","Resolution"]]){const x=t.sla[key];const c=el("div",undefined,"deadline");c.append(el("strong",title),el("p","Due: "+fmt(x.due_at)),tag(x.state),el("p","Completed: "+fmt(x.completed_at)));grid.append(c)}d.append(el("small","SLA policy revision "+t.sla_policy_revision),grid);
const sug=el("div",undefined,"suggested");sug.append(el("strong",t.suggested.category+" · "+t.suggested.priority),el("p","Original suggestion · "+(t.suggested.abstained?"Abstained; human classification required":"Advisory similarity "+Math.round(t.suggested.top_similarity*100)+"%")));for(const m of t.suggested.matches){const a=el("div",undefined,"article");a.append(el("strong",m.id+" · "+m.title),el("p",m.guidance));sug.append(a)}d.append(el("h3","Triage suggestion"),sug);
if(t.status!=="Closed"&&session?.role!=="viewer"){d.append(el("h3","Incident actions"));const f=el("form");const opts=t.status==="Open"?["acknowledge","classify","note"]:t.status==="Acknowledged"?["start","assign","classify","note"]:t.status==="In progress"?["resolve","assign","classify","note"]:["close","reopen","classify","note"];
const action=field(f,"Action","action",opts);f.append(el("p","Acting as "+session.username));const assignee=field(f,"New assignee","assignee",agents);const category=field(f,"Category","category",["",...categories]);const priority=field(f,"Priority","priority",["",...priorities]);const note=el("label","Reason / note");const input=el("textarea");input.name="note";input.setAttribute("aria-label","Reason / note");input.maxLength=1000;input.rows=2;note.append(input);f.append(note);const submit=el("button","Apply action");submit.type="submit";f.append(submit);
function toggle(){const a=f.elements.action.value;assignee.hidden=a!=="assign";category.hidden=priority.hidden=a!=="classify"}action.addEventListener("change",toggle);toggle();
f.addEventListener("submit",async e=>{e.preventDefault();if(loading)return;loading=true;submit.disabled=true;const data=new FormData(f);const a=data.get("action");const body={expected_version:t.version,action:a,note:data.get("note")};if(a==="assign")body.assignee=data.get("assignee");if(a==="classify"){if(data.get("category"))body.category=data.get("category");if(data.get("priority"))body.priority=data.get("priority")}try{await api("/api/tickets/"+t.id+"/actions",body);notify("Action recorded.");await selectTicket(t.id)}catch(e){notify(e.message,true)}finally{loading=false;submit.disabled=false}});d.append(f)}
d.append(el("h3","Audit history"));for(const event of [...t.events].reverse()){const n=el("div",undefined,"event");n.append(el("strong",event.action+" · "+event.actor),el("time",fmt(event.occurred_at)),el("p",event.note||event.after_state.status));d.append(n)}}
$("new-ticket").addEventListener("click",()=>{if(!pendingRef)pendingRef=crypto.randomUUID();$("dialog").showModal()});
$("dismiss").addEventListener("click",()=>$("dialog").close());
$("create-form").addEventListener("submit",async e=>{e.preventDefault();const form=e.currentTarget;const btn=form.querySelector("button[type=submit]");btn.disabled=true;const data=Object.fromEntries(new FormData(form));data.client_ref=pendingRef||crypto.randomUUID();pendingRef=data.client_ref;try{const t=await api("/api/tickets",data);pendingRef=null;form.reset();$("new-team").value=session.team;$("dialog").close();notify("Incident created.");await selectTicket(t.id)}catch(err){notify(err.message,true)}finally{btn.disabled=false}});
$("refresh").addEventListener("click",()=>{if(selected)selectTicket(selected);else refresh().catch(e=>notify(e.message,true))});$("status-filter").addEventListener("change",submitQueueFilters);api("/api/me").then(enter).catch(()=>showLogin());
