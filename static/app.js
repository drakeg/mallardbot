/* MallardBot client: accessible, dependency-free, no provider credentials in browser state. */
const $ = (sel, root=document) => root.querySelector(sel);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
let state = {claimed:true, user:null, agents:[], chats:[], branding:{site_name:"MallardBot",accent_color:"#5bd5bd"}};
let mcpServers=[], editingMcp=null, health=null, modelNote="", memoryEdit=null, tools=[], files=[], live=new Map(), pollTimer;
let repos=[], workItems=[], workOpen=null, workEdit=false, restoreCheck=null, savedBackups=[];
let commands=null, people=[];
let accounts={mcp:[],github:null,bots:[]}, bots=[], editingBot=null, triggers=[], editingTrigger=null, linkCode=null;
let providers=[], users=[], audits=[], screen="home", chatId=null, chatData=null, editId=null, editingProvider=null, schedules=[], connectors=[], editingConnector=null, inbox={unread:0,items:[]}, inboxTimer, editingSchedule=null, scheduleTimer, discovered=[], discoveredProvider=null, toastTimer;
const admin = () => state.user && ["owner","admin"].includes(state.user.role);
const brand = () => esc(state.branding.site_name);
const duckKinds={mallard:"Classic mallard",developer:"Developer",scout:"Scout",planner:"Planner",creative:"Creative",guard:"Guard",helper:"Duckling"};
function duck(a,mode=""){const kind=Object.hasOwn(duckKinds,a?.avatar)?a.avatar:"mallard";return '<img class="duck '+mode+'" src="/static/ducks/'+kind+'.svg" alt="" aria-hidden="true">';}
function toast(message,error=false) {
  const el=$("#toast"); el.textContent=message;el.className="show"+(error?" error":"");
  clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.className="",5000);
}
async function api(path,opts={}) {
  const headers={"Content-Type":"application/json"};
  if(state.csrf) headers["x-csrf-token"]=state.csrf;
  const r=await fetch(path,{credentials:"same-origin",headers,...opts});
  const data=await r.json().catch(()=>({}));
  if(!r.ok)throw Error(typeof data.detail==="string"?data.detail:Array.isArray(data.detail)&&data.detail[0]?.msg?data.detail[0].msg.replace("Value error, ",""):"Request failed ("+r.status+")");
  return data;
}
async function refresh() {
  state=await api("/api/state");
  document.documentElement.style.setProperty("--accent",state.branding.accent_color);
  if(state.user){
    [providers,state.agents,state.chats,tools,schedules,connectors,inbox,accounts,triggers]=await Promise.all([api("/api/providers"),api("/api/agents"),api("/api/chats"),api("/api/tools"),api("/api/schedules"),api("/api/connectors"),api("/api/notifications"),api("/api/accounts"),api("/api/triggers")]);
    watchInbox();
    if(admin())[users,mcpServers,bots]=await Promise.all([api("/api/users"),api("/api/mcp-servers"),api("/api/bots")]);
  }
  render();
}
const icon = s => '<span class="symbol" aria-hidden="true">'+s+'</span>';
const button = (label,action,cls="",attr="") => '<button class="button '+cls+'" data-action="'+action+'" '+attr+'>'+label+'</button>';
function render() {
  document.title=state.branding.site_name+" — Your AI workspace";
  if(!state.user){$("#root").innerHTML=authScreen();return;}
  $("#root").innerHTML='<div class="app"><aside class="rail">'+sidebar()+'</aside><div class="main">'+topbar()+
    (screen==="chat"?chatScreen():screen==="agents"?agentsScreen():screen==="models"?modelsScreen():screen==="work"?workScreen():screen==="files"?filesScreen():screen==="schedules"?schedulesScreen():screen==="notifications"?inboxScreen():screen==="users"?usersScreen():screen==="settings"?settingsScreen():homeScreen())+
    '<footer>Independent AI infrastructure · <a href="https://github.com/drakeg/mallardbot" target="_blank" rel="noopener">Open-source MIT</a> · Developed by Mad Mallard Solutions</footer></div></div>';
  if(screen==="chat") {const thread=$(".chat-thread"); if(thread)thread.scrollTop=thread.scrollHeight;}
}
function authScreen() {
  let setup=!state.claimed;
  return '<div class="auth-page"><div class="auth-layout"><div class="brand"><div class="brandmark">'+duck(null)+'</div>'+brand()+'</div><div class="auth-card">'+
    '<p class="eyebrow">'+(setup?"First run · Owner setup":"Private AI workspace")+'</p><h1>'+(setup?"Make it yours.":"Welcome back.")+'</h1>'+
    '<p class="lede">'+(setup?"Create the first owner account to claim this installation. No setup tokens or preset credentials.":"Sign in to access your agents, models, and conversations.")+'</p>'+
    '<form id="auth-form"><div class="field"><label for="username">Username</label><input id="username" name="username" autocomplete="username" required minlength="3" maxlength="80"></div>'+
    '<div class="field"><label for="password">Password</label><input id="password" name="password" type="password" autocomplete="'+(setup?"new-password":"current-password")+'" required minlength="12"></div>'+
    '<button class="button primary" type="submit">'+(setup?"Create owner account":"Sign in")+'</button></form>'+
    (setup?'<details class="hint" '+(restoreCheck?"open":"")+'><summary>Moving from another MallardBot? Restore a backup</summary>'+restoreForm()+'</details>':"")+
    '<p class="hint">'+(setup?"For security, claim this installation on a trusted local or private network.":"Your AI providers run under your own accounts or on your own hardware.")+'</p>'+(setup?"":'<details class="hint"><summary>Forgot your password?</summary><p>Whoever runs this server can set a new one. In the MallardBot folder on the server:</p><pre>docker compose exec mallardbot python -m app.recover</pre><p>That resets the owner. Add a username to reset someone else.</p></details>')+'</div>'+
    '<p class="auth-caption">Your AI. Your models. Your flock.</p></div></div>';
}
function restoreForm(){
 const r=restoreCheck, used=!!state.user;
 if(!r)return '<p>'+(used?"Everything here is replaced by the backup. A copy of the present state is saved on the server first.":"Accounts, agents, conversations and files come back as they were. You then sign in with your old password.")+'</p><label class="button small" for="restore-file">Choose backup file</label><input id="restore-file" type="file" accept=".gz,.tgz,application/gzip" class="visually-hidden">';
 if(r.busy)return '<p role="status">'+esc(r.busy)+'</p>';
 return '<form id="restore-form" class="link-code"><p><strong>'+esc(r.file)+'</strong> is complete. Made '+esc(when(r.created_at))+' with '+r.accounts+' account(s), '+r.conversations+' conversation(s) and '+r.files+' file(s).</p>'+
 '<p class="hint">Its schedules and chat bots start right away. If the original is still running, stop it first.</p>'+
 (used?'<div class="field"><label for="restore-password">Your password</label><input id="restore-password" name="password" type="password" autocomplete="current-password" required></div>':"")+
 '<div class="actions"><button class="button '+(used?"danger":"primary")+'" type="submit">'+(used?"Replace everything and restore":"Restore this backup")+'</button>'+button("Cancel","cancel-restore","small",'type="button"')+'</div></form>';
}
function backupPanel(){
 return '<div class="panel section" id="backup"><h3>Backup and restore</h3><p class="hint">One file with every account, conversation, setting and workspace file. It also holds the encryption key and saved tokens, so anyone who has it can read everything. Store it like a password.</p>'+
 '<form id="backup-form"><div class="field"><label for="backup-password">Your password</label><div class="inline"><input id="backup-password" name="password" type="password" autocomplete="current-password" required><button class="button primary" type="submit">Download backup</button></div></div>'+
 (savedBackups.length?'<div class="field"><label for="backup-name">Which one</label><select id="backup-name" name="name"><option value="">New backup of the present state</option>'+savedBackups.map(b=>'<option value="'+esc(b.name)+'">'+esc(b.name)+' ('+(b.size/1e6).toFixed(1)+' MB)</option>').join("")+'</select><p class="hint">The server keeps the last three states from before a restore.</p></div>':"")+'</form>'+
 '<details class="section" '+(restoreCheck?"open":"")+'><summary>Restore a backup</summary>'+restoreForm()+'</details></div>';
}
async function checkRestore(file){
 restoreCheck={busy:"Uploading and checking "+file.name+"…"};render();
 try{
  const r=await fetch("/api/restore/check",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/gzip",...(state.csrf?{"x-csrf-token":state.csrf}:{})},body:file});
  const d=await r.json().catch(()=>({}));
  if(!r.ok)throw Error(typeof d.detail==="string"?d.detail:"The file could not be checked ("+r.status+")");
  restoreCheck={...d,file:file.name};
 }catch(e){restoreCheck=null;throw e;}finally{render();}
}
const WORK={open:"Open",in_progress:"In progress",blocked:"Blocked",done:"Done"};
async function loadWork(){workItems=await api("/api/work");if(screen==="work"&&!workOpen)render();}
function workScreen(){
 if(workEdit)return workEditor();
 if(workOpen)return workView();
 return '<main class="content"><div class="space"><div><p class="eyebrow">Work</p><h1>One list for the whole flock.</h1><p class="lede">Work items carry over between your conversations and agents. Agents with the work item tools can read, add and update them. Only you can see yours, until you share one.</p></div>'+button("＋ New item","create-work","primary")+'</div>'+
 (workItems.length?Object.entries(WORK).map(([s,label])=>{const items=workItems.filter(i=>i.status===s);return items.length?'<section class="section" data-work="'+s+'"><h2>'+label+' <span class="pill">'+items.length+'</span></h2><div class="panel">'+items.map(i=>'<div class="listrow"><div><strong>#'+i.id+' '+esc(i.title)+'</strong>'+(i.shared?' <span class="pill">'+(i.role==="owner"?"Shared":"From "+esc(i.owner))+'</span>':"")+'<p>'+esc(agentName(i.agent_id)?agentName(i.agent_id)+" · ":"")+'Changed '+esc(when(i.updated_at))+'</p></div><div class="actions">'+button("Open","open-work","small",'data-id="'+i.id+'"')+'</div></div>').join("")+'</div></section>':"";}).join(""):
 '<div class="empty"><div class="big">☑</div><h2>Nothing on the list</h2><p class="lede">Add a task here, or ask an agent to add one.</p></div>')+'</main>';
}
const agentName = id => state.agents.find(a=>a.id===id)?.name||"";
function workView(){
 const i=workOpen,mine=i.role==="owner",edit=i.role!=="view";
 return '<main class="content form-width"><div class="space"><div><p class="eyebrow">Work item #'+i.id+'</p><h1>'+esc(i.title)+'</h1><p><span class="pill">'+WORK[i.status]+'</span>'+(agentName(i.agent_id)?' For '+esc(agentName(i.agent_id)):"")+(mine?"":' Shared by '+esc(i.owner)+(edit?"":" · View only"))+'</p></div>'+button("Back","close-work","small")+'</div>'+
 (i.details?'<div class="panel work-text">'+esc(i.details)+'</div>':"")+
 '<div class="panel section"><div class="inline"><label for="work-agent" class="visually-hidden">Agent</label><select id="work-agent">'+state.agents.filter(a=>a.enabled).map(a=>'<option value="'+a.id+'" '+(a.id===i.agent_id?"selected":"")+'>'+esc(a.name)+'</option>').join("")+'</select>'+button("Work on this","start-work","primary",state.agents.some(a=>a.enabled)?"":"disabled")+(edit?button("Edit","edit-work"):"")+'</div><p class="hint">Opens a new conversation with the item filled in. You can change it before sending.</p></div>'+
 sharePanel(i,mine)+
 '<div class="panel section"><h3>History</h3>'+(i.notes.length?i.notes.map(n=>'<div class="listrow"><div><strong>'+esc(n.agent_name?n.agent_name+(n.author&&n.author!==state.user.username?" for "+n.author:""):n.author===state.user.username?"You":n.author)+'</strong><p class="work-text">'+esc(n.content)+'</p><p>'+esc(when(n.created_at))+'</p></div>'+(n.chat_id?button("Conversation","open-chat","small",'data-id="'+n.chat_id+'"'):"")+'</div>').join(""):'<p class="hint">No notes yet.</p>')+
 (edit?'<form id="note-form"><div class="field"><label for="work-note">Add a note</label><textarea id="work-note" name="content" required maxlength="4000" rows="3"></textarea></div><button class="button" type="submit">Add note</button></form>':"")+'</div></main>';
}
const ROLE={view:"Can view",edit:"Can edit"};
function sharePanel(i,mine){
 const free=people.filter(p=>!i.shares.some(s=>s.user_id===p.id));
 return '<div class="panel section" id="sharing"><h3>Sharing</h3>'+(i.shares.length?i.shares.map(s=>'<div class="listrow"><div><strong>'+esc(s.username)+'</strong>'+(mine?"":'<p>'+ROLE[s.role]+'</p>')+'</div><div class="actions">'+
 (mine?'<select data-share="'+s.user_id+'" aria-label="Access for '+esc(s.username)+'">'+Object.entries(ROLE).map(([k,l])=>'<option value="'+k+'" '+(k===s.role?"selected":"")+'>'+l+'</option>').join("")+'</select>'+button("Remove","unshare-work","small",'data-id="'+s.user_id+'"'):
  s.user_id===state.user.id?button("Leave","leave-work","small"):"")+'</div></div>').join(""):'<p class="hint">Only you can see this item.</p>')+
 (mine?(free.length?'<form id="share-form" class="inline"><select name="user_id" aria-label="Person">'+free.map(p=>'<option value="'+p.id+'">'+esc(p.username)+'</option>').join("")+'</select><select name="role" aria-label="Access"><option value="edit">Can edit</option><option value="view">Can view</option></select><button class="button" type="submit">Share</button></form>':i.shares.length?"":'<p class="hint">Add people under Team to share with them.</p>')+
 '<p class="hint">They see the details and the whole history, including earlier notes, but not your conversations. Agents need approval for each change to a shared item.</p>':"")+'</div>';
}
function workEditor(){
 const i=workOpen||{title:"",details:"",status:"open"};
 return '<main class="content form-width"><div class="space"><h1>'+(i.id?"Edit work item":"New work item")+'</h1>'+button("Cancel","cancel-work","small")+'</div><form id="work-form" class="panel">'+
 '<div class="field"><label for="w-title">Title</label><input id="w-title" name="title" required maxlength="200" value="'+esc(i.title)+'"></div>'+
 '<div class="field"><label for="w-details">Details</label><textarea id="w-details" name="details" maxlength="8000" rows="8">'+esc(i.details)+'</textarea></div>'+
 '<div class="field"><label for="w-status">Status</label><select id="w-status" name="status">'+Object.entries(WORK).map(([k,l])=>'<option value="'+k+'" '+(k===i.status?"selected":"")+'>'+l+'</option>').join("")+'</select></div>'+
 '<div class="field"><label for="w-agent">For agent</label><select id="w-agent" name="agent_id"><option value="">Any</option>'+state.agents.map(a=>'<option value="'+a.id+'" '+(a.id===i.agent_id?"selected":"")+'>'+esc(a.name)+'</option>').join("")+'</select></div>'+
 '<div class="actions"><button class="button primary" type="submit">Save</button>'+(i.id&&i.role==="owner"?button("Delete","delete-work","danger",'type="button"'):"")+'</div></form></main>';
}
const RULES={write:["Change files",["ask","always","allow","block"]],switch:["Switch branches",["ask","allow","block"]],commit:["Commit",["ask","block"]],push:["Push to GitHub",["ask","block"]],pull_request:["Open pull requests",["ask","block"]],remove:["Delete this clone",["ask","block"]],command:["Run commands",["ask","block"]]};
const RULE={ask:"Ask",always:"Ask every time",allow:"Allow without asking",block:"Never"};
function reposPanel(){
 return repos.length?'<div class="section"><h2>Repositories</h2><p class="hint">Your rules for every agent, on top of the tools an administrator granted. “Ask” for file changes follows “Allow for this chat”; “Ask every time” does not. “Allow without asking” also covers scheduled, webhook and chat bot runs.</p>'+
 repos.map(r=>'<details class="panel section" data-repo="'+esc(r.repo)+'"><summary><strong>'+esc(r.repo)+'</strong>'+(r.cloned?"":' <span class="pill">Not cloned</span>')+(Object.values(r.rules).some(v=>v!=="ask")?' <span class="pill ok">Custom rules</span>':"")+'</summary><div class="rule-grid">'+
 Object.entries(RULES).map(([k,[label,choices]])=>'<div class="field"><label for="rule-'+esc(r.repo)+k+'">'+label+'</label><select id="rule-'+esc(r.repo)+k+'" data-rule="'+k+'">'+choices.map(c=>'<option value="'+c+'" '+(c===r.rules[k]?"selected":"")+'>'+RULE[c]+'</option>').join("")+'</select></div>').join("")+'</div></details>').join("")+'</div>':"";
}
function sidebar() {
  const navs=[["home","⌂","Workspace"],["chat","◫","Chat"],["agents","✣","Agents"],["models","◈","Models"],["work","☑","Work"],["schedules","◷","Schedules"],["files","▤","Files"]];
  if(admin())navs.push(["users","♧","Team"]);
  navs.push(["settings","⚙","Settings"]);
  return '<div class="brand"><div class="brandmark">'+duck(null)+'</div>'+brand()+'</div><nav>'+
   navs.map(([id,s,label])=>'<button class="navbtn '+(screen===id?"active":"")+'" data-screen="'+id+'">'+icon(s)+label+(id==="schedules"&&waitingCount()?' <span class="pill" aria-label="'+waitingCount()+' need approval">'+waitingCount()+'</span>':"")+'</button>').join("")+
   '</nav><small>Conversations</small><div class="chats">'+state.chats.map(c=>'<button class="chat-link '+(screen==="chat"&&chatId===c.id?"active":"")+'" data-chat="'+c.id+'">'+esc(c.title)+'</button>').join("")+'</div>'+
   '<div class="rail-bottom"><div class="identity"><strong>'+esc(state.user.username)+'</strong><div>'+esc(state.user.role)+' account</div></div>'+
   '<button class="button flat small" data-action="logout" style="margin-top:12px">Sign out ↗</button></div>';
}
function topbar(){
  return '<header class="topbar"><div class="crumb">'+esc(screen==="home"?"Workspace":screen==="models"?"Model connections":screen==="users"?"Team access":screen==="settings"?"Administration":screen)+"</div>"+
    '<div class="top-actions"><button class="button flat small" data-screen="notifications" id="inbox-button">'+inboxLabel()+'</button><span class="chip hide-small"><span class="dot"></span> Self-hosted</span>'+
    '<button class="button flat small mobile-only" data-action="logout">Sign out</button></div></header>'+
    (state.chats.length?'<div class="mobile-only chat-picker"><select id="chat-picker" aria-label="Open a conversation"><option value="">Conversations…</option>'+
      state.chats.map(c=>'<option value="'+c.id+'" '+(screen==="chat"&&chatId===c.id?"selected":"")+'>'+esc(c.title)+'</option>').join("")+'</select></div>':"");
}
function homeScreen(){
  return '<main class="content flock-home"><p class="eyebrow">Personal AI control center</p>'+
  '<div class="space flock-hero"><div class="hero-copy"><h1>Welcome to '+brand()+'</h1><p class="lede">Your AI. Your models. Your flock. Bring your own models and give every assistant a personality.</p><div class="actions">'+button("＋ New conversation","new-chat","primary")+'<button class="button" data-screen="agents">Manage flock</button></div></div>'+
  '<div class="hero-companion">'+duck(null,"idle")+'</div></div>'+
  '<p class="eyebrow section">Your flock</p>'+
  (state.agents.length?'<div class="cols flock-grid">'+state.agents.filter(a=>a.enabled).map(a=>'<div class="tile flock-tile"><div class="tile-top">'+duck(a,"idle")+'<span class="pill">'+esc(a.model)+'</span></div><h3>'+esc(a.name)+'</h3><p>'+esc(a.description||"A focused, configurable AI assistant.")+'</p>'+
    '<div class="actions">'+button("Start chatting ↗","start-agent","primary small",'data-id="'+a.id+'"')+(admin()?button("Change mascot","edit-agent","small",'data-id="'+a.id+'"'):"")+'</div></div>').join("")+'</div>':emptyBlock("No agents yet","Connect a model server, then build your first assistant.",admin()?"models":"chat","Configure models"))+
  '<div class="section"><div class="space"><h2>Recent conversations</h2><span class="muted">'+state.chats.length+' total</span></div>'+
  (state.chats.length?'<div class="panel">'+state.chats.slice(0,6).map(c=>'<div class="listrow"><div><strong>'+esc(c.title)+'</strong><p>'+esc((state.agents.find(a=>a.id===c.agent_id)||{}).name||"Agent")+'</p></div>'+button("Open","open-chat","small",'data-id="'+c.id+'"')+'</div>').join("")+'</div>':'<p class="muted">Your conversations will appear here.</p>')+'</div></main>';
}
function emptyBlock(title,desc,dest,label){
 return '<div class="empty"><div class="big">✦</div><h2>'+esc(title)+'</h2><p class="lede">'+esc(desc)+'</p><button class="button primary" data-screen="'+dest+'">'+esc(label)+'</button></div>';
}
function agentsScreen(){
 if(memoryEdit!==null)return memoryEditor();
 if(editId!==null)return agentEditor();
 return '<main class="content"><div class="space"><div><p class="eyebrow">Agent studio</p><h1>Agents, with purpose.</h1><p class="lede">Each assistant gets its own identity, instructions, and model. Agents can be reconfigured without losing past conversations.</p></div>'+
 (admin()?button("＋ Create agent","create-agent","primary"):"")+'</div>'+
 (state.agents.length?'<div class="cols">'+state.agents.map(a=>'<div class="tile flock-tile"><div class="tile-top">'+duck(a)+'<span class="pill">'+(a.enabled?"Active":"Paused")+'</span></div><h3>'+esc(a.name)+'</h3><p>'+esc(a.description||"No description")+'</p><div class="metadata">'+esc(a.model)+(hasMemory(a.id)?' · Memory saved':'')+'</div>'+
 '<div class="actions">'+(a.enabled?button("Chat","start-agent","primary small",'data-id="'+a.id+'"'):"")+button("Memory","edit-memory","small",'data-id="'+a.id+'"')+(admin()?button("Edit / mascot","edit-agent","small",'data-id="'+a.id+'"'):"")+'</div></div>').join("")+'</div>':emptyBlock("Build your first agent","Connect your model endpoint first, then assign a model and custom instructions.",admin()?"models":"home","Open model settings"))+'</main>';
}
const hasMemory = id => (state.memory_agent_ids||[]).includes(id);
function memoryEditor(){
 const a=state.agents.find(x=>x.id===memoryEdit.id);
 return '<main class="content form-width"><div class="space"><h1>Memory — '+esc(a?.name)+'</h1>'+button("Cancel","cancel-memory","small")+'</div>'+
 '<form id="memory-form" class="panel"><div class="field"><label for="memory-content">Your private agent memory</label><textarea id="memory-content" name="content" maxlength="8000" rows="10">'+esc(memoryEdit.content)+'</textarea><p class="hint">Included in future requests to this agent’s configured model. Agents with the “Save to memory” tool can suggest a line, which is added only if you approve it. Only you can see this. Do not store secrets.</p></div><div class="actions"><button class="button primary" type="submit">Save memory</button>'+(memoryEdit.content?button("Delete memory","delete-memory","danger",'type="button"'):"")+'</div></form></main>';
}
function agentEditor(){
 const a=state.agents.find(x=>x.id===editId)||{name:"",description:"",instructions:"You are a helpful, accurate assistant. Use only the information available to you; admit uncertainty.",provider_id:providers[0]?.id,model:"",temperature:0.7,enabled:true,tools:[],handoffs:[],mcp_tools:[]};
 const others=state.agents.filter(x=>x.id!==a.id);
 return '<main class="content form-width"><div class="space"><div><p class="eyebrow">Agent studio</p><h1>'+(a.id?"Edit agent":"Create an agent")+'</h1></div>'+button("Cancel","cancel-edit","small")+'</div>'+
 '<form id="agent-form" class="panel"><div class="field"><label>Name</label><input name="name" required minlength="2" maxlength="80" value="'+esc(a.name)+'" placeholder="Research assistant"></div>'+
 '<fieldset class="field tools"><legend>Choose your mascot</legend><div class="duck-options">'+Object.entries(duckKinds).map(([key,label])=>'<label class="duck-choice"><input type="radio" name="avatar" value="'+key+'" '+((a.avatar||"mallard")===key?"checked":"")+'>'+duck({avatar:key})+'<span>'+label+'</span></label>').join("")+'</div></fieldset>'+
 '<div class="field"><label>Description</label><input name="description" maxlength="1500" value="'+esc(a.description)+'" placeholder="Helps me compare sources and summarize findings"></div>'+
 '<div class="field"><label>Provider</label><select name="provider_id" id="agent-provider">'+providers.map(p=>'<option value="'+p.id+'" '+(p.id===a.provider_id?"selected":"")+'>'+esc(p.name)+'</option>').join("")+'</select></div>'+
 '<div class="field"><label>Model identifier</label><div class="inline"><input name="model" list="model-options" required value="'+esc(a.model)+'" placeholder="llama3.2"><button type="button" class="button" data-action="discover-agent">Discover</button></div><datalist id="model-options">'+discovered.map(m=>'<option value="'+esc(m)+'"></option>').join("")+'</datalist><p class="hint">Type a model name or discover installed models from this provider.</p></div>'+
 '<div class="field"><label>System instructions</label><textarea name="instructions" required rows="7">'+esc(a.instructions)+'</textarea></div>'+
 '<div class="field"><label>Temperature (0–2)</label><input type="number" step="0.1" min="0" max="2" name="temperature" value="'+a.temperature+'"></div>'+
 '<fieldset class="field tools"><legend>Tools</legend><p class="hint">Off by default. Enable Clone GitHub repositories and the file tools for repository work. Your model must support tool calling. Tools marked “asks first” need approval. Workspace actions can be allowed for the current conversation.</p>'+
 tools.map(t=>'<label class="checklabel"><input type="checkbox" data-tool="'+esc(t.name)+'" '+(a.tools.includes(t.name)?"checked":"")+'> '+esc(t.label)+(t.needs_approval?' <span class="pill">Asks first</span>':"")+'</label>').join("")+'</fieldset>'+
 mcpGrants(a)+
 (others.length?'<fieldset class="field tools"><legend>Can hand off to</legend><p class="hint">The agent may pass a conversation to these agents without asking. Each uses its own model connection and tools, and sees the conversation.</p>'+
 others.map(o=>'<label class="checklabel"><input type="checkbox" data-handoff="'+o.id+'" '+(a.handoffs.includes(o.id)?"checked":"")+'> '+esc(o.name)+(o.enabled?"":" (paused)")+'</label>').join("")+'</fieldset>':"")+
 '<label class="checklabel"><input type="checkbox" name="enabled" '+(a.enabled?"checked":"")+'> Active agent</label>'+
 '<div class="actions"><button class="button primary" type="submit">Save agent</button>'+(a.id?button("Delete","delete-agent","danger",'data-id="'+a.id+'"'):"")+'</div></form></main>';
}
function mcpGrants(a){
 return mcpServers.filter(s=>s.tools.length).map(s=>'<fieldset class="field tools"><legend>MCP · '+esc(s.name)+(s.enabled?"":" (off)")+'</legend><p class="hint">Runs on '+esc(s.host)+'. Asks before every call.</p>'+
 s.tools.map(t=>{const g=a.mcp_tools.find(x=>x.server_id===s.id&&x.tool===t.name),same=g&&g.fingerprint===t.fingerprint;
  return '<label class="checklabel mcp-tool"><input type="checkbox" data-mcp="'+s.id+'" data-tool-name="'+esc(t.name)+'" data-fingerprint="'+esc(t.fingerprint)+'" '+(same?"checked":"")+'> <span>'+esc(t.name)+(g&&!same?' <span class="pill warn">Changed since granted</span>':"")+'<small class="hint">'+esc(t.description.slice(0,200))+'</small></span></label>';}).join("")+'</fieldset>').join("");
}
const HEALTH={ok:"OK",warn:"Check",fail:"Failed",skip:"Skipped"};
function healthPanel(){
 const p=providers.find(x=>x.id===health.id);
 return '<div class="section panel" id="health"><div class="space"><h3>Agent readiness — '+esc(p?.name||"Provider")+'</h3>'+button("Close","close-health","small flat")+'</div>'+
 '<form id="health-form"><div class="field"><label for="health-model">Model to test</label><div class="inline"><input id="health-model" name="model" list="health-models" maxlength="200" value="'+esc(health.model)+'" placeholder="Model identifier"><button class="button primary" type="submit" '+(health.running?"disabled":"")+'>'+(health.running?"Testing…":"Run test")+'</button></div>'+
 '<datalist id="health-models">'+(discoveredProvider===health.id?discovered:[]).map(m=>'<option value="'+esc(m)+'"></option>').join("")+'</datalist><p class="hint">Sends up to four short requests. A paid provider may charge for them, and a large local model can take a minute to load.</p></div></form>'+
 (health.steps||[]).map(s=>'<div class="listrow" data-step="'+esc(s.status)+'"><div><strong>'+esc(s.name)+'</strong><p>'+esc(s.detail)+(s.ms?' · '+(s.ms/1000).toFixed(1)+' s':"")+'</p></div><span class="pill '+esc(s.status)+'">'+esc(HEALTH[s.status]||s.status)+'</span></div>').join("")+'</div>';
}
function modelsScreen(){
 if(editingProvider!==null)return providerEditor();
 return '<main class="content"><div class="space"><div><p class="eyebrow">Model independence</p><h1>Bring your own intelligence.</h1><p class="lede">Run Ollama, LM Studio, llama.cpp, vLLM, or any OpenAI-compatible API. Your model credentials stay on your server.</p></div>'+
 (admin()?button("＋ Add connection","add-provider","primary"):"")+'</div>'+
 '<div class="panel">'+(providers.length?providers.map(p=>'<div class="listrow"><div class="inline"><div class="avatar">◈</div><div><strong>'+esc(p.name)+'</strong><p>'+esc(p.base_url)+' · '+(p.has_key?"API key saved":"No API key")+'</p></div></div><div class="actions">'+button("Test & list models","test-provider","small",'data-id="'+p.id+'"')+(admin()?button("Test agent readiness","open-health","small",'data-id="'+p.id+'"'+(p.enabled?"":" disabled"))+button("Configure","edit-provider","small",'data-id="'+p.id+'"'):"")+'</div></div>').join(""):'<p>No connections yet.</p>')+'</div>'+
 (health?healthPanel():"")+
 (discoveredProvider!==null?'<div class="section panel"><h3>Discovered models — '+esc(providers.find(p=>p.id===discoveredProvider)?.name||"Provider")+'</h3><p class="hint">'+(discovered.map(esc).join(" · ")||"No models listed. Install a model or enter its identifier manually.")+'</p>'+(modelNote?'<p class="run-note">'+esc(modelNote)+'</p>':"")+'</div>':"")+
 '<div class="section panel"><h3>Quick connection examples</h3><p class="hint"><strong>Ollama:</strong> http://127.0.0.1:11434/v1 (direct install) · http://host.docker.internal:11434/v1 (Docker on Mac)'+
 '<br><strong>LM Studio:</strong> http://127.0.0.1:1234/v1 · <strong>vLLM:</strong> https://your-server.example/v1</p></div></main>';
}
function providerEditor(){
 const p=providers.find(x=>x.id===editingProvider)||{name:"",base_url:"",enabled:true,has_key:false};
 return '<main class="content form-width"><div class="space"><div><p class="eyebrow">Model connections</p><h1>'+(p.id?"Configure connection":"Add a provider")+'</h1></div>'+button("Cancel","cancel-edit","small")+'</div>'+
 '<form id="provider-form" class="panel"><div class="field"><label>Display name</label><input name="name" required minlength="2" maxlength="80" value="'+esc(p.name)+'" placeholder="My local Ollama"></div>'+
 '<div class="field"><label>OpenAI-compatible base URL</label><input name="base_url" type="url" required value="'+esc(p.base_url)+'" placeholder="http://localhost:11434/v1"></div>'+
 '<div class="field"><label>API key '+(p.has_key?"(already saved — leave blank to keep)":"(optional for local servers)")+'</label><input name="api_key" type="password" autocomplete="off" placeholder="sk-…"><p class="hint">Keys are encrypted at rest. Existing keys are never displayed.</p></div>'+
 '<label class="checklabel"><input type="checkbox" name="enabled" '+(p.enabled?"checked":"")+'> Enable connection</label>'+
 '<div class="actions"><button class="button primary" type="submit">Save connection</button>'+(p.id?button("Delete","delete-provider","danger",'data-id="'+p.id+'"'):"")+'</div></form></main>';
}
function chatScreen(){
 if(!chatData){
   return '<main class="content">'+(state.agents.filter(a=>a.enabled).length?
    '<p class="eyebrow">Start here</p><h1>Choose your agent.</h1><p class="lede">A new conversation uses the selected agent’s current instructions and model.</p><div class="cols section">'+
    state.agents.filter(a=>a.enabled).map(a=>'<div class="tile">'+duck(a)+'<h3>'+esc(a.name)+'</h3><p>'+esc(a.description)+'</p>'+
    button("Start conversation","start-agent","primary",'data-id="'+a.id+'"')+'</div>').join("")+'</div>':
    emptyBlock("No active agents","An administrator must configure a provider and create an agent.",admin()?"models":"home","Get started"))+'</main>';
 }
 const a=state.agents.find(x=>x.id===chatData.agent_id), stream=live.get(chatData.id), status=chatData.run?.status;
 const loading=busy(), waiting=!loading&&status==="awaiting_approval";
 return '<div class="chat-layout"><div class="chat-header"><div class="inline">'+duck(a)+'<div><strong>'+esc(a?.name||"Agent")+'</strong><div class="hint">'+esc(a?.model||"")+'</div></div></div>'+
 '<div class="actions">'+button("Memory","edit-memory","small",'data-id="'+chatData.agent_id+'"')+button("＋ New","new-chat","small") +button("Delete","delete-chat","small danger",'data-id="'+chatData.id+'"')+'</div></div>'+
 (chatData.workspace_auto_tools?.length?'<div class="approval-banner"><div><strong>Workspace actions allowed for this chat</strong><p class="hint">'+esc(chatData.workspace_auto_tools.map(n=>tools.find(t=>t.name===n)?.label||n).join(' · '))+' · Other sensitive actions still ask first.</p></div>'+(!loading?button("Revoke","revoke-workspace","small"):'<span class="hint">Stop to revoke</span>')+'</div>':'')+
 '<div class="chat-thread" aria-live="polite">'+(chatData.messages.length?chatData.messages.map(m=>'<article class="message '+esc(m.role)+'">'+(m.role==="user"?'<div class="avatar">U</div>':duck(state.agents.find(x=>x.name===m.agent_name)||a))+'<div><div class="who">'+(m.role==="user"?"You":esc(m.agent_name||a?.name||"Agent"))+'</div><div class="body">'+esc(m.content)+'</div>'+(m.tool_calls||[]).map(toolCard).join("")+'</div></article>').join(""):
 '<div class="chat-empty">'+duck(a,"idle")+'<h1>What can I help you with?</h1><p class="lede">Powered by '+esc(a?.model||"your configured model")+'. This conversation stays in your workspace.</p></div>')+
 (loading?'<article class="message">'+duck(a,"working")+'<div id="live-body" class="body'+(stream?.text?"":" muted")+'">'+esc(stream?.text||stream?.notice||"Thinking…")+'</div></article>':"")+
 (!loading&&["error","cancelled","interrupted"].includes(status)?'<p class="run-note" role="status">'+esc(chatData.run.error||(status==="cancelled"?"Stopped.":"The response was interrupted."))+'</p>':"")+
 (!loading&&!waiting&&chatData.messages.length?'<div class="run-actions">'+button(status==="completed"||!status?"↻ Regenerate":"↻ Retry","retry","small flat")+'</div>':"")+'</div>'+
 '<form class="composer" id="message-form"><textarea name="content" required rows="2" maxlength="20000" aria-label="Message" placeholder="'+(waiting?"Approve or deny the request above to continue":"Message "+esc(a?.name||"agent")+"…")+'" '+(loading||waiting?"disabled":"")+'></textarea>'+
 (loading||waiting?button("■ Stop","cancel-run","danger",'type="button"'):'<button class="button primary" type="submit" aria-label="Send message">Send ↑</button>')+'</form>'+
 '<div class="chat-helper">Your model may run locally or remotely, according to your selected provider.</div></div>';
}
const CALL_LABEL={pending:"Needs your approval",approved:"Approved",executing:"Working…",done:"Done",error:"Failed",denied:"Not run",cancelled:"Stopped"};
const PUBLISH={git_commit:"What will be committed",git_push:"What will be sent",git_open_pr:"Pull request",run_command:"What will run",work_update:"Shared item"};
// Output as a terminal would leave it: no colour codes, and a progress bar shows only its last state.
const tidy = t => t.replace(/\x1b(\[[0-?]*[ -\/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\))/g,"").split("\n").map(l=>{l=l.replace(/\r+$/,"");return l.slice(l.lastIndexOf("\r")+1);}).join("\n");
const progressOf = c => live.get(chatId)?.progress[c.id]??c.progress??"";
function toolCard(c){
 const label=c.label||(tools.find(t=>t.name===c.tool)||{}).label||(c.tool==="hand_off"?"Handoff":c.tool), pending=c.status==="pending"&&!busy();
 const names={url:"Source URL",path:"Workspace path",content:"Proposed file content",connector:"Destination",note:c.tool==="work_update"?"Note to add":"Memory to add",id:"Work item",status:"New status",command:"Command",subject:"Subject",message:"Message",branch:"Branch",create:"Start a new branch",against:"Compare with",file:"File",files:"Only these files",title:"Title",body:"Description",base:"Merge into",draft:"Draft"};
 const scope=c.scope_approved?' <span class="pill">Allowed without asking</span>':"";
 return '<div class="tool-card '+esc(c.status)+'"><div class="space"><strong>'+esc(label)+'</strong><span class="pill">'+esc(CALL_LABEL[c.status]||c.status)+'</span></div>'+scope+
  (c.note?'<p class="tool-purpose">'+esc(c.note)+'</p>':"")+
  Object.entries(c.arguments).filter(([k,v])=>c.label||v!==""&&!(Array.isArray(v)&&!v.length)).map(([k,v])=>'<div class="tool-arg-label">'+esc(names[k]||k)+'</div><pre>'+esc(typeof v==="string"?v:JSON.stringify(v))+'</pre>').join("")+
  (c.preview?'<div class="tool-arg-label">'+(PUBLISH[c.tool]||"Proposed changes")+'</div><pre class="tool-diff">'+esc(c.preview)+'</pre>':"")+
  (c.status==="executing"?'<pre class="tool-live" data-live="'+c.id+'" aria-live="off" tabindex="0" aria-label="Live output"'+(progressOf(c)?"":" hidden")+'>'+esc(tidy(progressOf(c)))+'</pre>'+(c.tool==="run_command"?'<div class="actions">'+button("■ Stop command","stop-call","danger small",'data-id="'+c.id+'"')+'</div>':""):"")+
  (c.result?'<details'+(c.result.length<600?' open':'')+'><summary>Result</summary><pre>'+esc(c.result)+'</pre></details>':"")+
  (pending?'<div class="actions">'+button("Allow once","approve-call","primary small",'data-id="'+c.id+'"')+
    (c.can_allow_workspace?button("Allow for this chat","allow-workspace","small",'data-id="'+c.id+'"'):"")+
    button("Deny","deny-call","small",'data-id="'+c.id+'"')+'</div>'+
    (c.can_allow_workspace?'<p class="hint">Allow for this chat covers granted repository cloning and file creation or replacement, including future turns, except where your repository rules say otherwise. Switching branches, commits, pushes, pull requests, repository deletion, web requests, commands, MCP tools, memory and sending messages still require individual approval.</p>':""):"")+'</div>';
}
function filesScreen(){
 return '<main class="content"><div class="space"><div><p class="eyebrow">Private workspace</p><h1>Your files.</h1><p class="lede">Files and cloned repositories that agents with file tools can use in your conversations. Other users cannot see them.</p></div>'+
 '<label class="button primary" for="file-upload">＋ Add text files</label><input id="file-upload" type="file" multiple class="visually-hidden"></div>'+
 (files.length?'<div class="panel">'+files.map(f=>'<div class="listrow"><div><strong>'+esc(f.path)+'</strong><p>'+(f.size<1024?f.size+" bytes":(f.size/1024).toFixed(1)+" KB")+'</p></div><div class="actions">'+
  '<a class="button small" download="'+esc(f.path.split("/").pop())+'" href="/api/files/content?path='+encodeURIComponent(f.path)+'">Download</a>'+button("Delete","delete-file","small danger",'data-path="'+esc(f.path)+'"')+'</div></div>').join("")+'</div>':
 '<div class="empty"><div class="big">▤</div><h2>No files yet</h2><p class="lede">Add notes, CSVs or documents saved as text, up to 1 MB each.</p></div>')+reposPanel()+'</main>';
}
const waitingCount = () => schedules.filter(s=>s.jobs.some(j=>j.status==="waiting")).length+triggers.filter(t=>t.events.some(e=>e.status==="waiting")).length;
const DAYS=["Mon","Tue","Wed","Thu","Fri","Sat","Sun"];
const JOB_LABEL={queued:"Queued",running:"Running",waiting:"Needs approval",completed:"Done",error:"Failed",cancelled:"Stopped",skipped:"Skipped"};
const when = t => t?new Date(t).toLocaleString([],{dateStyle:"medium",timeStyle:"short"}):"";
function timing(s){
 if(s.every_minutes)return "Every "+(s.every_minutes%1440===0?s.every_minutes/1440+" day(s)":s.every_minutes%60===0?s.every_minutes/60+" hour(s)":s.every_minutes+" minutes");
 const d=s.days.join("");
 return (d==="0123456"?"Every day":d==="01234"?"Weekdays":s.days.map(x=>DAYS[x]).join(", "))+" at "+s.at_time+" ("+s.timezone+")";
}
function jobRow(j){
 const note=j.status==="queued"&&j.attempts?"Attempt "+(j.attempts+1)+" at "+when(j.next_attempt_at)+". "+j.error:j.error;
 return '<div class="listrow"><div><strong>'+esc(when(j.due_at))+'</strong>'+(note?'<p>'+esc(note)+'</p>':"")+'</div><div class="actions"><span class="pill">'+esc(JOB_LABEL[j.status]||j.status)+'</span>'+
  (j.chat_id?button(j.status==="waiting"?"Review":"Open","open-chat","small"+(j.status==="waiting"?" primary":""),'data-id="'+j.chat_id+'"'):"")+'</div></div>';
}
function schedulesScreen(){
 if(editingSchedule!==null)return scheduleEditor();
 if(editingTrigger!==null)return triggerEditor();
 return '<main class="content"><div class="space"><div><p class="eyebrow">Automation</p><h1>Work on a schedule.</h1><p class="lede">Run an agent at set times. Tools that ask first still wait for your approval.</p></div>'+
 button("＋ New schedule","create-schedule","primary",state.agents.some(a=>a.enabled)?"":"disabled")+'</div>'+
 (schedules.length?schedules.map(s=>'<section class="panel section" data-schedule="'+s.id+'"><div class="space"><div><h3>'+esc(s.name)+'</h3><p class="hint">'+esc(timing(s))+' · '+esc((state.agents.find(a=>a.id===s.agent_id)||{}).name||"Agent")+'<br>'+(s.enabled?"Next run "+esc(when(s.next_due_at)):"Paused")+'</p></div>'+
  '<div class="actions">'+button("Run now","run-schedule","small",'data-id="'+s.id+'"')+button(s.enabled?"Pause":"Resume","toggle-schedule","small",'data-id="'+s.id+'"')+button("Edit","edit-schedule","small",'data-id="'+s.id+'"')+'</div></div>'+
  (s.jobs.length?s.jobs.slice(0,5).map(jobRow).join(""):'<p class="hint">No runs yet.</p>')+'</section>').join(""):
 '<div class="empty"><div class="big">◷</div><h2>No schedules yet</h2><p class="lede">'+(state.agents.some(a=>a.enabled)?"Try a weekday morning summary of your workspace files.":"Create an active agent first.")+'</p></div>')+triggersPanel()+'</main>';
}
function triggersPanel(){
 return '<div class="space section"><div><h2>Webhook triggers</h2><p class="hint">Start an agent when another system calls an address, such as GitHub, a form or a home automation.</p></div>'+button("＋ New trigger","create-trigger","",state.agents.some(a=>a.enabled)?"":"disabled")+'</div>'+
 triggers.map(t=>'<section class="panel section" data-trigger="'+t.id+'"><div class="space"><div><h3>'+esc(t.name)+'</h3><p class="hint">'+esc((state.agents.find(a=>a.id===t.agent_id)||{}).name||"Agent")+(t.signed?" · Signature required":"")+(t.enabled?"":" · Off")+'</p></div><div class="actions">'+button("Edit","edit-trigger","small",'data-id="'+t.id+'"')+'</div></div>'+
  copyBox("Address (keep it private: anyone who has it can start this agent)",location.origin+t.path)+
  (t.events.length?t.events.map(e=>'<div class="listrow"><div><strong>'+esc(when(e.created_at))+'</strong>'+(e.error?'<p>'+esc(e.error)+'</p>':"")+'</div><div class="actions"><span class="pill">'+esc(JOB_LABEL[e.status]||e.status)+'</span>'+(e.chat_id?button(e.status==="waiting"?"Review":"Open","open-chat","small"+(e.status==="waiting"?" primary":""),'data-id="'+e.chat_id+'"'):"")+'</div></div>').join(""):'<p class="hint">No calls yet.</p>')+'</section>').join("");
}
const copyBox = (label,value) => '<div class="field"><label>'+esc(label)+'</label><div class="inline"><input readonly value="'+esc(value)+'"><button type="button" class="button small" data-action="copy">Copy</button></div></div>';
function triggerEditor(){
 const t=triggers.find(x=>x.id===editingTrigger)||{name:"",prompt:"",enabled:true,signed:false};
 return '<main class="content form-width"><div class="space"><div><p class="eyebrow">Automation</p><h1>'+(t.id?"Edit trigger":"New webhook trigger")+'</h1></div>'+button("Cancel","cancel-edit","small")+'</div>'+
 '<form id="trigger-form" class="panel"><div class="field"><label for="t-name">Name</label><input id="t-name" name="name" required minlength="2" maxlength="80" value="'+esc(t.name)+'" placeholder="New issue"></div>'+
 '<div class="field"><label for="t-agent">Agent</label><select id="t-agent" name="agent_id">'+state.agents.filter(a=>a.enabled||a.id===t.agent_id).map(a=>'<option value="'+a.id+'" '+(a.id===t.agent_id?"selected":"")+'>'+esc(a.name)+(a.enabled?"":" (paused)")+'</option>').join("")+'</select></div>'+
 '<div class="field"><label for="t-prompt">What should it do?</label><textarea id="t-prompt" name="prompt" required maxlength="20000" rows="5" placeholder="Summarize this issue and suggest a priority.">'+esc(t.prompt)+'</textarea><p class="hint">What the caller sends is added below this, marked as untrusted. Tools that ask first still wait for you.</p></div>'+
 '<div class="field"><label for="t-secret">Signing secret '+(t.signed?"(saved — leave blank to keep)":"(optional)")+'</label><input id="t-secret" name="signing_secret" type="password" autocomplete="new-password" maxlength="500"><p class="hint">Use the same secret in GitHub’s webhook settings. Calls without a valid signature are then refused.</p></div>'+
 (t.signed?'<label class="checklabel"><input type="checkbox" name="clear_signing"> Stop requiring a signature</label>':"")+
 '<label class="checklabel"><input type="checkbox" name="enabled" '+(t.enabled?"checked":"")+'> Active</label>'+
 '<div class="actions"><button class="button primary" type="submit">Save trigger</button>'+(t.id?button("Replace address","renew-trigger","",'type="button" data-id="'+t.id+'"')+button("Delete","delete-trigger","danger",'type="button" data-id="'+t.id+'"'):"")+'</div></form></main>';
}
function scheduleEditor(){
 const s=schedules.find(x=>x.id===editingSchedule)||{name:"",prompt:"",every_minutes:null,at_time:"08:00",days:[0,1,2,3,4],timezone:Intl.DateTimeFormat().resolvedOptions().timeZone||"UTC",enabled:true};
 const interval=!!s.every_minutes, unit=s.every_minutes%1440===0?1440:s.every_minutes%60===0?60:1;
 return '<main class="content form-width"><div class="space"><div><p class="eyebrow">Automation</p><h1>'+(s.id?"Edit schedule":"New schedule")+'</h1></div>'+button("Cancel","cancel-edit","small")+'</div>'+
 '<form id="schedule-form" class="panel"><div class="field"><label for="s-name">Name</label><input id="s-name" name="name" required minlength="2" maxlength="80" value="'+esc(s.name)+'" placeholder="Morning summary"></div>'+
 '<div class="field"><label for="s-agent">Agent</label><select id="s-agent" name="agent_id">'+state.agents.filter(a=>a.enabled||a.id===s.agent_id).map(a=>'<option value="'+a.id+'" '+(a.id===s.agent_id?"selected":"")+'>'+esc(a.name)+(a.enabled?"":" (paused)")+'</option>').join("")+'</select></div>'+
 '<div class="field"><label for="s-prompt">What should it do?</label><textarea id="s-prompt" name="prompt" required maxlength="20000" rows="5">'+esc(s.prompt)+'</textarea></div>'+
 '<div class="field"><label for="s-kind">Repeat</label><select id="s-kind" name="kind"><option value="days">At a set time</option><option value="interval" '+(interval?"selected":"")+'>At an interval</option></select></div>'+
 '<div data-kind="days" '+(interval?"hidden":"")+'><fieldset class="field tools"><legend>Days</legend><div class="actions">'+DAYS.map((d,i)=>'<label class="checklabel"><input type="checkbox" data-day="'+i+'" '+(s.days.includes(i)?"checked":"")+'> '+d+'</label>').join("")+'</div></fieldset>'+
 '<div class="field"><label for="s-time">Time</label><input id="s-time" type="time" name="at_time" value="'+esc(s.at_time||"08:00")+'"></div><div class="field"><label for="s-zone">Time zone</label><input id="s-zone" name="timezone" maxlength="64" value="'+esc(s.timezone)+'"></div></div>'+
 '<div data-kind="interval" '+(interval?"":"hidden")+'><div class="field"><label for="s-every">Every (15 minutes to 7 days)</label><div class="inline"><input id="s-every" type="number" min="1" name="every" value="'+(interval?s.every_minutes/unit:1)+'"><select name="unit" aria-label="Unit">'+
 [[1,"minutes"],[60,"hours"],[1440,"days"]].map(([v,l])=>'<option value="'+v+'" '+(v===(interval?unit:60)?"selected":"")+'>'+l+'</option>').join("")+'</select></div></div></div>'+
 '<p class="hint">Each run is its own conversation. The newest 50 are kept; older ones are deleted unless you replied in them. If the server was off, one catch-up run starts when it returns.</p>'+
 '<label class="checklabel"><input type="checkbox" name="enabled" '+(s.enabled?"checked":"")+'> Active</label>'+
 '<div class="actions"><button class="button primary" type="submit">Save schedule</button>'+(s.id?button("Delete","delete-schedule","danger",'type="button" data-id="'+s.id+'"'):"")+'</div></form></main>';
}
async function loadSchedules(){[schedules,triggers]=await Promise.all([api("/api/schedules"),api("/api/triggers")]);if(screen==="schedules"&&editingSchedule===null&&editingTrigger===null&&!document.activeElement?.readOnly)render();watchSchedules();}
function watchSchedules(){
 clearTimeout(scheduleTimer);
 if(screen==="schedules"&&state.user)scheduleTimer=setTimeout(()=>{if(screen==="schedules")loadSchedules().catch(()=>watchSchedules());},5000);
}
function usersScreen(){
 if(!admin()){screen="home";return homeScreen();}
 return '<main class="content"><div class="space"><div><p class="eyebrow">Access management</p><h1>Your team, your rules.</h1><p class="lede">Individual accounts and revocable sessions. Administrators can manage users, but the owner account remains protected.</p></div></div>'+
 '<div class="cols"><section class="panel"><h3>Members</h3>'+
 users.map(u=>'<div class="listrow"><div><strong>'+esc(u.username)+'</strong><p>'+esc(u.role)+' · '+(u.enabled?"Active":"Disabled")+'</p></div>'+
 (u.role!=="owner"?'<div class="actions"><button class="button small" data-action="toggle-user" data-id="'+u.id+'">'+(u.enabled?"Disable":"Enable")+'</button>'+
 '<button class="button small" data-action="toggle-role" data-id="'+u.id+'">'+(u.role==="admin"?"Make member":"Make admin")+'</button></div>':'<span class="pill">Owner</span>')+'</div>').join("")+'</section>'+
 '<section class="panel"><h3>Add team member</h3><form id="user-form"><div class="field"><label>Username</label><input name="username" required minlength="3"></div>'+
 '<div class="field"><label>Temporary password (12+ characters)</label><input name="password" type="password" required minlength="12" autocomplete="new-password"></div>'+
 '<div class="field"><label>Role</label><select name="role"><option value="member">Member</option><option value="admin">Administrator</option></select></div>'+
 '<button type="submit" class="button primary">Create account</button></form><p class="hint section">Share the temporary password securely. Members can change it after signing in.</p></section></div></main>';
}
const inboxLabel = () => "Notifications"+(inbox.unread?' <span class="pill">'+inbox.unread+'</span>':"");
function watchInbox(){
 clearTimeout(inboxTimer);
 inboxTimer=setTimeout(async()=>{
  if(!state.user)return;
  try{inbox=await api("/api/notifications");const el=$("#inbox-button");if(el)el.innerHTML=inboxLabel();if(screen==="notifications")render();}catch{}
  watchInbox();
 },20000);
}
function inboxScreen(){
 return '<main class="content"><div class="space"><div><p class="eyebrow">Notifications</p><h1>What needs you.</h1><p class="lede">Scheduled, webhook and chat bot runs that failed or wait for approval. To get them elsewhere too, choose a connector in Settings.</p></div>'+
 (inbox.unread?button("Mark all read","read-all"):"")+'</div>'+
 (inbox.items.length?'<div class="panel">'+inbox.items.map(n=>'<div class="listrow"><div><strong>'+esc(n.title)+'</strong><p>'+esc(when(n.created_at))+(n.delivery==="failed"?" · Not delivered: "+esc(n.delivery_error):n.delivery==="pending"?" · Sending":n.delivery==="sent"?" · Sent":"")+'</p></div><div class="actions">'+(n.read?"":'<span class="pill">New</span>')+
  (n.chat_id?button("Open","open-notification","small",'data-id="'+n.id+'"'):"")+'</div></div>').join("")+'</div>':'<div class="empty"><div class="big">✓</div><h2>All clear</h2></div>')+'</main>';
}
const KIND={webhook:"Webhook",slack:"Slack",discord:"Discord",email:"Email",telegram:"Telegram"};
function connectorsPanel(){
 return '<div class="panel section"><div class="space"><h3>Connectors</h3>'+button("＋ Add connector","create-connector","small")+'</div>'+
 (connectors.length?connectors.map(c=>'<div class="listrow"><div><strong>'+esc(c.name)+'</strong><p>'+esc(KIND[c.kind])+' · '+esc(c.kind==="email"?c.config.to_addrs.join(", "):c.config.host)+(c.enabled?"":" · Off")+'</p></div><div class="actions">'+button("Send test","test-connector","small",'data-id="'+c.id+'"')+button("Edit","edit-connector","small",'data-id="'+c.id+'"')+'</div></div>').join(""):
 '<p class="hint">Send notifications and approved agent messages to Slack, Discord, email or your own webhook.</p>')+'</div>';
}
function mcpPanel(){
 return '<div class="panel section"><div class="space"><h3>MCP servers</h3>'+button("＋ Add MCP server","create-mcp","small")+'</div>'+
 (mcpServers.length?mcpServers.map(s=>'<div class="listrow"><div><strong>'+esc(s.name)+'</strong><p>'+esc(s.host)+(s.enabled?"":" · Off")+(s.auth==="oauth"?" · Personal sign-in":"")+' · '+(s.error?esc(s.error):s.checked_at?s.tools.length+' tools, loaded '+esc(when(s.checked_at)):"Tools not loaded yet")+'</p>'+
  (s.tools.length||s.skipped.length?'<details><summary>Tools</summary>'+s.tools.map(t=>'<p><strong>'+esc(t.name)+'</strong> '+esc(t.description.slice(0,300))+'</p>').join("")+(s.skipped.length?'<p>Skipped: '+esc(s.skipped.join("; "))+'</p>':"")+'</details>':"")+
  '</div><div class="actions">'+button("Load tools","load-mcp","small",'data-id="'+s.id+'"')+button("Edit","edit-mcp","small",'data-id="'+s.id+'"')+'</div></div>').join(""):
 '<p class="hint">Connect tools from other systems that speak the Model Context Protocol. Nothing is available to an agent until you select it in the agent’s settings.</p>')+'</div>';
}
function mcpEditor(){
 const s=mcpServers.find(x=>x.id===editingMcp)||{name:"",enabled:true,header:"Authorization",has_token:false,auth:"token",client_id:""}, personal=s.auth==="oauth";
 return '<main class="content form-width"><div class="space"><div><p class="eyebrow">MCP servers</p><h1>'+(s.id?"Edit MCP server":"Add an MCP server")+'</h1></div>'+button("Cancel","cancel-edit","small")+'</div>'+
 '<form id="mcp-form" class="panel"><div class="field"><label for="m-name">Name</label><input id="m-name" name="name" required minlength="2" maxlength="80" value="'+esc(s.name)+'" placeholder="Help desk"></div>'+
 '<div class="field"><label for="m-url">Server URL'+(s.id?" (saved — leave blank to keep)":"")+'</label><input id="m-url" name="url" type="url" autocomplete="off" maxlength="2000" '+(s.id?"":"required")+' placeholder="https://example.com/mcp"><p class="hint">Streamable HTTP servers only. Plain http works on your local network. A new address ends every grant of this server’s tools.</p></div>'+
 '<div class="field"><label for="m-auth">Access</label><select id="m-auth" name="auth"><option value="token">One shared token, or none</option><option value="oauth" '+(personal?"selected":"")+'>Each person signs in (OAuth)</option></select>'+(s.id?'<p class="hint">Changing this ends every grant of this server’s tools until you select them again.</p>':"")+'</div>'+
 '<div data-access="oauth" '+(personal?"":"hidden")+'><p class="hint">People connect their own account under Settings, and tools act with that person’s access. Most servers need MallardBot to be open at an https or localhost address.</p><details '+(s.client_id?"open":"")+'><summary>The server gave me a client ID</summary><div class="field"><label for="m-client">Client ID</label><input id="m-client" name="client_id" maxlength="2000" autocomplete="off" value="'+esc(s.client_id)+'"></div>'+
 '<div class="field"><label for="m-secret">Client secret '+(s.has_client_secret?"(saved — leave blank to keep)":"(if any)")+'</label><input id="m-secret" name="client_secret" type="password" autocomplete="new-password"></div><p class="hint">Return address to register there: '+esc(location.origin)+'/oauth/mcp/callback</p></details></div>'+
 '<div data-access="token" '+(personal?"hidden":"")+'><div class="field"><label for="m-token">Access token '+(s.has_token?"(saved — leave blank to keep)":"(optional)")+'</label><input id="m-token" name="token" type="password" autocomplete="new-password"></div>'+
 '<div class="field"><label for="m-header">Send the token in this header</label><input id="m-header" name="header" required maxlength="64" value="'+esc(s.header)+'"><p class="hint">Authorization adds “Bearer” for you. Everyone who chats with a granted agent uses this one token, so give it only the access they should share.</p></div>'+
 (s.has_token?'<label class="checklabel"><input type="checkbox" name="clear_token"> Remove the saved token</label>':"")+'</div>'+
 '<label class="checklabel"><input type="checkbox" name="enabled" '+(s.enabled?"checked":"")+'> Active</label>'+
 '<div class="actions"><button class="button primary" type="submit">Save and load tools</button>'+(s.id?button("Delete","delete-mcp","danger",'type="button" data-id="'+s.id+'"'):"")+'</div></form></main>';
}
async function signIn(id){location.href=(await api("/api/accounts/mcp/"+id+"/sign-in",{method:"POST"})).url;}
function accountsPanel(){
 const row=(title,detail,actions)=>'<div class="listrow"><div><strong>'+esc(title)+'</strong><p>'+esc(detail)+'</p></div><div class="actions">'+actions+'</div></div>';
 return '<div class="panel section" id="accounts"><h3>Your connected accounts</h3><p class="hint">Only your own conversations use these.</p>'+
 accounts.mcp.map(a=>row(a.name,a.connected?"Signed in · "+a.host:a.error?a.error+" Sign in again.":"Not signed in · "+a.host,button(a.connected?"Sign in again":"Sign in","mcp-sign-in","small"+(a.connected?"":" primary"),'data-id="'+a.id+'"')+(a.connected||a.error?button("Sign out","mcp-sign-out","small",'data-id="'+a.id+'"'):""))).join("")+
 accounts.bots.map(b=>row(b.name,(KIND[b.kind]||b.kind)+(b.username?" · @"+b.username:"")+(b.linked?" · "+b.linked:" · Not connected"),button(b.linked?"Reconnect":"Connect","link-bot","small"+(b.linked?"":" primary"),'data-id="'+b.id+'"')+(b.linked?button("Disconnect","unlink-bot","small",'data-id="'+b.id+'"'):""))+
  (linkCode?.id===b.id?'<div class="link-code">'+(linkCode.url?'<p><a class="button primary" href="'+esc(linkCode.url)+'" target="_blank" rel="noopener">Open Telegram and press Start</a></p>':"")+copyBox((linkCode.url?"Or send":"Send")+" this to the bot as a direct message within 15 minutes",linkCode.message)+'</div>':"")).join("")+
 (accounts.github?row("GitHub","Connected as "+accounts.github.login,button("Disconnect","github-out","small")):
  '<form id="github-form"><div class="field"><label for="g-token">GitHub token, for private repositories and pull requests</label><div class="inline"><input id="g-token" name="token" type="password" required maxlength="300" autocomplete="off" placeholder="github_pat_…"><button class="button small" type="submit">Connect</button></div>'+
  '<p class="hint"><a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener">Create a fine-grained token</a> for the repositories you want, with Contents access, read-only. To let agents push and open pull requests, which you approve each time, choose read and write for Contents and Pull requests.</p></div></form>')+'</div>';
}
function botsPanel(){
 return '<div class="panel section"><div class="space"><h3>Chat bots</h3>'+button("＋ Add bot","create-bot","small",state.agents.length?"":"disabled")+'</div>'+
 (bots.length?bots.map(b=>'<div class="listrow"><div><strong>'+esc(b.name)+'</strong><p>'+esc(KIND[b.kind]||b.kind)+(b.username?" · @"+esc(b.username):"")+' · '+esc((state.agents.find(a=>a.id===b.agent_id)||{}).name||"Agent")+' · '+esc(!b.enabled?"Off":b.status==="connected"?"Connected":b.error||"Connecting…")+
  (b.invite?' · <a href="'+esc(b.invite)+'" target="_blank" rel="noopener">Add it to a server</a>':"")+'</p></div><div class="actions">'+button("Edit","edit-bot","small",'data-id="'+b.id+'"')+'</div></div>').join(""):
 '<p class="hint">Talk to an agent from Telegram or Discord. Works on a home network: no public address is needed.</p>')+'</div>';
}
function botEditor(){
 const b=bots.find(x=>x.id===editingBot)||{name:"",kind:"telegram",enabled:true};
 return '<main class="content form-width"><div class="space"><div><p class="eyebrow">Chat bots</p><h1>'+(b.id?"Edit bot":"Add a bot")+'</h1></div>'+button("Cancel","cancel-edit","small")+'</div>'+
 '<form id="bot-form" class="panel"><div class="field"><label for="b-name">Name</label><input id="b-name" name="name" required minlength="2" maxlength="80" value="'+esc(b.name)+'" placeholder="Flock on Telegram"></div>'+
 '<div class="field"><label for="b-kind">Type</label><select id="b-kind" name="kind" '+(b.id?"disabled":"")+'><option value="telegram">Telegram</option><option value="discord" '+(b.kind==="discord"?"selected":"")+'>Discord</option></select></div>'+
 '<div class="field"><label for="b-agent">Agent</label><select id="b-agent" name="agent_id">'+state.agents.filter(a=>a.enabled||a.id===b.agent_id).map(a=>'<option value="'+a.id+'" '+(a.id===b.agent_id?"selected":"")+'>'+esc(a.name)+'</option>').join("")+'</select></div>'+
 '<div class="field"><label for="b-token">Bot token'+(b.id?" (saved — leave blank to keep)":"")+'</label><input id="b-token" name="token" type="password" autocomplete="new-password" maxlength="300" '+(b.id?"":"required")+'>'+
 '<p class="hint" data-bot="telegram" '+(b.kind==="telegram"?"":"hidden")+'>In Telegram, message <a href="https://t.me/BotFather" target="_blank" rel="noopener">@BotFather</a>, send /newbot, and paste the token it gives you.</p>'+
 '<p class="hint" data-bot="discord" '+(b.kind==="discord"?"":"hidden")+'>In the <a href="https://discord.com/developers/applications" target="_blank" rel="noopener">Developer Portal</a>, create an application, open Bot, and reset its token. After saving, add it to a server you share, then message it directly.</p></div>'+
 '<p class="hint">Messages pass through that service. The bot answers only people who connect their own MallardBot account, in direct messages.</p>'+
 '<label class="checklabel"><input type="checkbox" name="enabled" '+(b.enabled?"checked":"")+'> Active</label>'+
 '<div class="actions"><button class="button primary" type="submit">Save bot</button>'+(b.id?button("Delete","delete-bot","danger",'type="button" data-id="'+b.id+'"'):"")+'</div></form></main>';
}
async function loadBots(){[accounts,bots]=await Promise.all([api("/api/accounts"),admin()?api("/api/bots"):[]]);if(screen==="settings"&&editingBot===null&&editingMcp===null&&editingConnector===null&&!$("main form :focus")&&![...document.querySelectorAll("main input[type=password]")].some(x=>x.value))render();}
async function loadMcp(id){
 try{
  const d=await api("/api/mcp-servers/"+id+"/refresh",{method:"POST"});await refresh();
  const lost=d.changed.length+d.removed.length;
  toast(d.tools.length+" tools loaded."+(lost?" "+lost+" changed or removed: agents lost them until you review their settings.":" Select them in an agent’s settings."),!!lost);
 }catch(e){await refresh();throw e;}
}
function connectorEditor(){
 const c=connectors.find(x=>x.id===editingConnector)||{name:"",kind:"slack",enabled:true,config:{}}, g=c.config, mail=c.kind==="email";
 const field=(label,name,value,extra="")=>'<div class="field"><label for="c-'+name+'">'+label+'</label><input id="c-'+name+'" name="'+name+'" value="'+esc(value)+'" '+extra+'></div>';
 return '<main class="content form-width"><div class="space"><div><p class="eyebrow">Connectors</p><h1>'+(c.id?"Edit connector":"Add a connector")+'</h1></div>'+button("Cancel","cancel-edit","small")+'</div>'+
 '<form id="connector-form" class="panel">'+field("Name","name",c.name,'required minlength="2" maxlength="80" placeholder="Team channel"')+
 '<div class="field"><label for="c-kind">Type</label><select id="c-kind" name="kind" '+(c.id?"disabled":"")+'>'+Object.entries(KIND).filter(([k])=>k!=="telegram").map(([k,l])=>'<option value="'+k+'" '+(k===c.kind?"selected":"")+'>'+l+'</option>').join("")+'</select></div>'+
 '<div data-connector="web" '+(mail?"hidden":"")+'>'+field("Webhook URL"+(c.id?" (saved — leave blank to keep)":""),"url","",'type="url" autocomplete="off" placeholder="https://…"')+
 '<div data-connector="webhook" '+(c.kind==="webhook"?"":"hidden")+'>'+field("Signing secret "+(g.signed?"(saved — leave blank to keep)":"(optional)"),"signing_secret","",'type="password" autocomplete="off"')+'</div></div>'+
 '<div data-connector="email" '+(mail?"":"hidden")+'>'+field("Mail server","host",mail?g.host:"",'placeholder="smtp.example.com"')+field("Port","port",g.port||587,'type="number" min="1" max="65535"')+
 '<div class="field"><label for="c-security">Security</label><select id="c-security" name="security">'+[["starttls","STARTTLS"],["tls","TLS"],["none","None (local server only)"]].map(([v,l])=>'<option value="'+v+'" '+(v===g.security?"selected":"")+'>'+l+'</option>').join("")+'</select></div>'+
 field("User name","username",g.username||"",'autocomplete="off"')+field("Password"+(g.has_password?" (saved — leave blank to keep)":""),"password","",'type="password" autocomplete="new-password"')+
 field("From","from_addr",g.from_addr||"",'type="email"')+field("To (separate with commas)","to_addrs",(g.to_addrs||[]).join(", "))+'</div>'+
 '<p class="hint">Everyone can use this connector for their notifications. Agents need the “Send messages” tool, and ask before each message.</p>'+
 '<label class="checklabel"><input type="checkbox" name="enabled" '+(c.enabled?"checked":"")+'> Active</label>'+
 '<div class="actions"><button class="button primary" type="submit">Save connector</button>'+(c.id?button("Delete","delete-connector","danger",'type="button" data-id="'+c.id+'"'):"")+'</div></form></main>';
}
const RAN={running:"Running",finished:"Exit ",timeout:"Time limit",stopped:"Stopped",failed:"Failed",interrupted:"Interrupted"};
function commandsPanel(){
 const c=commands;
 if(!c)return "";
 return '<div class="panel section" id="commands"><h3>Commands <span class="pill '+(c.enabled?"ok":"")+'">'+(c.enabled?"On":"Off")+'</span></h3><p class="hint">Lets agents with the <strong>Run commands</strong> tool run tests and other programs on a copy of a repository. Each command needs its user’s approval, has no network, and cannot change files.</p>'+
 (c.available?"":'<p class="run-note">The command runner is not running. Start it on the server with docker compose up -d.</p>')+
 '<form id="commands-form"><label class="checklabel"><input type="checkbox" name="enabled" '+(c.enabled?"checked":"")+'> Allow commands</label>'+
 '<div class="field"><label for="c-allowed">Allowed commands, one per line</label><textarea id="c-allowed" name="allowed" rows="6" spellcheck="false">'+esc((c.allowed.length?c.allowed:["pytest","python -m pytest","node --test","make test"]).join("\n"))+'</textarea><p class="hint">Anything may follow what you list: “pytest” also allows “pytest -q tests”. Listing only “python” or “node” allows any program in that language. Python, pytest, Node.js, Git and make are installed.</p></div>'+
 '<div class="field"><label for="c-timeout">Time limit in seconds</label><input id="c-timeout" type="number" name="timeout" min="5" max="600" required value="'+c.timeout+'"></div><button class="button primary" type="submit">Save</button></form>'+
 '<details class="section"><summary>Command log ('+c.runs.length+(c.runs.length===50?" newest":"")+')</summary>'+(c.runs.map(r=>'<div class="listrow"><div><strong class="mono">'+esc(r.command)+'</strong><p>'+esc(when(r.created_at))+' · '+esc(r.username)+(r.agent_name?' · '+esc(r.agent_name):"")+(r.path?' · '+esc(r.path):"")+(r.seconds!=null?' · '+r.seconds.toFixed(1)+' s':"")+'</p></div><span class="pill">'+RAN[r.status]+(r.status==="finished"?r.exit_code:"")+'</span></div>').join("")||'<p class="hint">Nothing has run yet.</p>')+'</details></div>';
}
async function loadCommands(){const shown=screen;commands=await api("/api/commands");if(screen==="settings"&&shown===screen&&editingBot===null&&editingMcp===null&&editingConnector===null)render();}
function settingsScreen(){
 if(editingConnector!==null)return connectorEditor();
 if(editingMcp!==null)return mcpEditor();
 if(editingBot!==null)return botEditor();
 return '<main class="content form-width"><p class="eyebrow">Settings</p><h1>'+(admin()?"Make the workspace yours.":"Your account.")+'</h1>'+
 (admin()?'<form id="settings-form" class="panel section"><h3>Appearance</h3><div class="field"><label>Workspace name</label><input name="site_name" value="'+brand()+'" required></div>'+
 '<div class="field"><label>Accent color</label><input type="color" name="accent_color" value="'+esc(state.branding.accent_color)+'" style="height:45px;padding:5px;max-width:130px"></div>'+
 '<button class="button primary" type="submit">Save settings</button></form>':"")+
 accountsPanel()+(admin()?connectorsPanel()+mcpPanel()+botsPanel()+commandsPanel():"")+
 '<div class="panel section"><h3>Your notifications</h3><div class="field"><label for="notify-connector">Also send them to</label><select id="notify-connector"><option value="">Nowhere else</option>'+
 connectors.filter(c=>c.enabled).map(c=>'<option value="'+c.id+'" '+(c.id===state.notify_connector_id?"selected":"")+'>'+esc(c.name)+' ('+KIND[c.kind]+')</option>').join("")+'</select><p class="hint">Others who can see that destination will see the names of your schedules.</p></div></div>'+
 '<div class="panel section"><h3>Change your password</h3><form id="password-form"><div class="field"><label>Current password</label><input type="password" name="old_password" required></div>'+
 '<div class="field"><label>New password (12+ characters)</label><input type="password" name="new_password" required minlength="12"></div><button class="button" type="submit">Update password</button></form></div>'+
 (state.user.role==="owner"?backupPanel():"")+(admin()?'<div class="panel section"><h3>Recent activity</h3>'+(audits.length?audits.slice(0,12).map(a=>'<div class="listrow"><div><strong>'+esc(a.action)+'</strong><p>'+esc(a.created_at)+' · '+esc(a.details)+'</p></div></div>').join(""):'<p class="hint">Open this tab to load the audit log.</p>')+'</div>':"")+'</main>';
}
async function enterChat(id) {
 const data=await api("/api/chats/"+id);
 chatData=data;chatId=id;screen="chat";render();watchRun();
}
const viewing = id => screen==="chat"&&chatId===id&&chatData;
const busy = () => live.has(chatId)||chatData?.run?.status==="running";
async function reloadChat(id){
 const data=await api("/api/chats/"+id);
 if(viewing(id)){chatData=data;render();watchRun();}
}
// A run started in another tab, or before a reload, has no local stream: poll until it ends.
function watchRun(){
 clearTimeout(pollTimer);
 const id=chatId;
 if(chatData?.run?.status==="running"&&!live.has(id))pollTimer=setTimeout(()=>{if(viewing(id))reloadChat(id).catch(e=>toast(e.message,true));},2000);
}
async function streamRun(id,action,body){
 const run={text:"",progress:{}};live.set(id,run);
 if(viewing(id))render();
 try{
  const r=await fetch("/api/chats/"+id+"/"+action,{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json","x-csrf-token":state.csrf},body:body?JSON.stringify(body):undefined});
  if(!r.ok){const d=await r.json().catch(()=>({}));const e=Error(typeof d.detail==="string"?d.detail:"Request failed ("+r.status+")");e.rejected=true;throw e;}
  const reader=r.body.getReader(),decoder=new TextDecoder();let rest="";
  for(;;){
   const {done,value}=await reader.read();
   if(done)break;
   const lines=(rest+decoder.decode(value,{stream:true})).split("\n");rest=lines.pop();
   for(const line of lines){
    const e=JSON.parse(line);
    if(e.type==="delta"){run.notice="";run.text+=e.text;showLive(id,run);}
    else if(e.type==="notice"){run.notice=e.text;showLive(id,run);}
    else if(e.type==="progress"){const known=run.progress[e.call]??callOf(e.call)?.progress??"";if(e.at<=known.length){run.progress[e.call]=known.slice(0,e.at)+e.text;showProgress(id,e.call);}}
    else if(e.type==="step"){run.text="";if(viewing(id))await reloadChat(id);}
   }
  }
 }finally{
  live.delete(id);
  state.chats=await api("/api/chats").catch(()=>state.chats);
  await reloadChat(id).catch(()=>{});
 }
}
const callOf = id => chatData?.messages.flatMap(m=>m.tool_calls||[]).find(c=>c.id===id);
function showProgress(id,call){
 const el=$('[data-live="'+call+'"]'),c=callOf(call);
 if(!viewing(id)||!el||!c)return;
 const pinned=el.scrollHeight-el.scrollTop-el.clientHeight<40;
 el.hidden=false;el.textContent=tidy(progressOf(c));
 if(pinned)el.scrollTop=el.scrollHeight;
}
function showLive(id,run){
 const el=$("#live-body"),thread=$(".chat-thread");
 if(!viewing(id)||!el)return;
 const pinned=thread.scrollHeight-thread.scrollTop-thread.clientHeight<80;
 el.classList.toggle("muted",!run.text);el.textContent=run.text||run.notice||"Thinking…";
 if(pinned)thread.scrollTop=thread.scrollHeight;
}
async function loadFiles(){[files,repos]=await Promise.all([api("/api/files"),api("/api/repositories")]);if(screen==="files")render();}
async function startAgent(id){
 const c=await api("/api/chats",{method:"POST",body:JSON.stringify({agent_id:id})});
 await refresh(); await enterChat(c.id);
}
document.addEventListener("click",async event=>{
 const screenEl=event.target.closest("[data-screen]");
 if(screenEl){screen=screenEl.dataset.screen;memoryEdit=null;health=null;editingMcp=null;editingBot=null;editingTrigger=null;linkCode=null;editId=null;editingProvider=null;editingSchedule=null;editingConnector=null;if(screen==="notifications"){try{inbox=await api("/api/notifications")}catch(e){toast(e.message,true)}}if(screen==="schedules"){render();loadSchedules().catch(e=>toast(e.message,true));return;}if(screen==="chat"){chatData=null;chatId=null;}workOpen=null;workEdit=false;restoreCheck=null;if(screen==="work"){render();loadWork().catch(e=>toast(e.message,true));return;}if(screen==="files"){try{await loadFiles()}catch(e){toast(e.message,true)}}if(screen==="settings"&&state.user.role==="owner"){savedBackups=await api("/api/backups").catch(()=>[]);}if(screen==="settings"&&admin()){try{[audits,commands]=await Promise.all([api("/api/audit"),api("/api/commands")])}catch(e){toast(e.message,true)}}render();if(screen==="settings")loadBots().catch(()=>{});return;}
 const chatEl=event.target.closest("[data-chat]");
 if(chatEl){try{await enterChat(Number(chatEl.dataset.chat))}catch(e){toast(e.message,true)}return;}
 const btn=event.target.closest("[data-action]");
 if(!btn)return;
 const action=btn.dataset.action,id=Number(btn.dataset.id);
 try{
   switch(action){
   case "logout":memoryEdit=null;health=null;editingMcp=null;editingBot=null;editingTrigger=null;linkCode=null;await api("/api/logout",{method:"POST"});chatData=null;screen="home";await refresh();break;
   case "new-chat":screen="chat";chatData=null;chatId=null;render();break;
   case "cancel-run":btn.disabled=true;await api("/api/chats/"+chatId+"/cancel",{method:"POST"});if(!live.has(chatId))await reloadChat(chatId);break;
   case "stop-call":btn.disabled=true;await api("/api/tool-calls/"+id+"/stop",{method:"POST"});if(!live.has(chatId))await reloadChat(chatId);break;
   case "retry":await streamRun(chatId,"retry");break;
   case "revoke-workspace":{const chat=chatId;btn.disabled=true;await api("/api/chats/"+chat+"/workspace-approval/revoke",{method:"POST"});await reloadChat(chat);break;}
   case "approve-call":case "allow-workspace":case "deny-call":{const chat=chatId;btn.disabled=true;
    const d=await api("/api/tool-calls/"+id+"/decision",{method:"POST",body:JSON.stringify({approve:action!=="deny-call",allow_workspace:action==="allow-workspace"})});
    if(d.remaining)await reloadChat(chat);else await streamRun(chat,"resume");break;}
   case "cancel-restore":restoreCheck=null;render();break;
   case "create-work":workOpen=null;workEdit=true;render();break;
   case "open-work":[workOpen,people]=await Promise.all([api("/api/work/"+id),api("/api/people")]);render();break;
   case "unshare-work":await api("/api/work/"+workOpen.id+"/shares/"+id,{method:"DELETE"});workOpen=await api("/api/work/"+workOpen.id);render();break;
   case "leave-work":if(confirm("Remove this item from your list? Only its owner can share it with you again.")){await api("/api/work/"+workOpen.id+"/shares/"+state.user.id,{method:"DELETE"});workOpen=null;render();await loadWork();}break;
   case "close-work":workOpen=null;render();await loadWork();break;
   case "edit-work":workEdit=true;render();break;
   case "cancel-work":workEdit=false;render();break;
   case "delete-work":if(confirm("Permanently delete this item and its history?")){await api("/api/work/"+workOpen.id,{method:"DELETE"});workOpen=null;workEdit=false;render();await loadWork();}break;
   case "start-work":{const i=workOpen;btn.disabled=true;await startAgent(Number($("#work-agent").value));const box=$("#message-form textarea");if(box){box.value="Work on item #"+i.id+": "+i.title+(i.details?"\n\n"+i.details:"");box.focus();}break;}
   case "delete-file":if(confirm("Permanently delete "+btn.dataset.path+"?")){await api("/api/files?path="+encodeURIComponent(btn.dataset.path),{method:"DELETE"});await loadFiles();}break;
   case "start-agent":await startAgent(id);break;
   case "open-chat":await enterChat(id);break;
   case "create-agent":editId=0;discovered=[];render();break;
   case "delete-memory":if(confirm("Permanently delete everything saved for this agent?")){await api("/api/agents/"+memoryEdit.id+"/memory",{method:"DELETE"});memoryEdit=null;await refresh();toast("Memory deleted");}break;
   case "edit-memory":{const data=await api("/api/agents/"+id+"/memory");screen="agents";editId=null;memoryEdit={id,content:data.content};render();break;}
   case "cancel-memory":memoryEdit=null;render();break;
   case "edit-agent":screen="agents";editId=id;discovered=[];render();break;
   case "add-provider":editingProvider=0;render();break;
   case "edit-provider":editingProvider=id;render();break;
   case "cancel-edit":editingMcp=null;editingBot=null;editingTrigger=null;editingConnector=null;editingSchedule=null;editId=null;editingProvider=null;render();break;
   case "read-all":await api("/api/notifications/read",{method:"POST",body:"{}"});inbox=await api("/api/notifications");render();break;
   case "open-notification":{const n=inbox.items.find(x=>x.id===id);await api("/api/notifications/read",{method:"POST",body:JSON.stringify({ids:[id]})});inbox=await api("/api/notifications");await enterChat(n.chat_id);break;}
   case "create-connector":editingConnector=0;render();break;
   case "edit-connector":editingConnector=id;render();break;
   case "test-connector":btn.disabled=true;try{await api("/api/connectors/"+id+"/test",{method:"POST"});toast("Test message sent");}finally{btn.disabled=false;}break;
   case "delete-connector":if(confirm("Delete this connector? Notifications sent through it will stop.")){await api("/api/connectors/"+id,{method:"DELETE"});editingConnector=null;await refresh();}break;
   case "copy":{const box=btn.previousElementSibling;box.select();try{await navigator.clipboard.writeText(box.value);}catch{document.execCommand("copy");}box.blur();toast("Copied");break;}
   case "mcp-sign-in":btn.disabled=true;try{await signIn(id);}finally{btn.disabled=false;}break;
   case "mcp-sign-out":if(confirm("Sign out? Agents can no longer act for you there.")){await api("/api/accounts/mcp/"+id,{method:"DELETE"});await loadBots();toast("Signed out");}break;
   case "github-out":if(confirm("Disconnect GitHub? Cloned repositories stay in your workspace.")){await api("/api/accounts/github",{method:"DELETE"});await loadBots();toast("GitHub disconnected");}break;
   case "link-bot":linkCode={id,...await api("/api/accounts/bots/"+id+"/link",{method:"POST"})};render();$(".link-code")?.scrollIntoView({block:"nearest"});break;
   case "unlink-bot":if(confirm("Disconnect this chat account? The bot stops answering you there.")){await api("/api/accounts/bots/"+id,{method:"DELETE"});linkCode=null;await loadBots();}break;
   case "create-bot":editingBot=0;render();break;
   case "edit-bot":editingBot=id;render();break;
   case "delete-bot":if(confirm("Delete this bot? Everyone connected to it is disconnected.")){await api("/api/bots/"+id,{method:"DELETE"});editingBot=null;await refresh();}break;
   case "create-trigger":editingTrigger=0;render();break;
   case "edit-trigger":editingTrigger=id;render();break;
   case "renew-trigger":if(confirm("Replace the address? The old one stops working at once.")){await api("/api/triggers/"+id+"/new-address",{method:"POST"});editingTrigger=null;await loadSchedules();toast("New address ready");}break;
   case "delete-trigger":if(confirm("Delete this trigger and its history? Conversations you replied in are kept.")){await api("/api/triggers/"+id,{method:"DELETE"});editingTrigger=null;await loadSchedules();}break;
   case "create-schedule":editingSchedule=0;render();break;
   case "edit-schedule":editingSchedule=id;render();break;
   case "run-schedule":await api("/api/schedules/"+id+"/run",{method:"POST"});toast("Run queued");await loadSchedules();break;
   case "toggle-schedule":{const s=schedules.find(x=>x.id===id);await api("/api/schedules/"+id,{method:"PUT",body:JSON.stringify({...s,enabled:!s.enabled})});await loadSchedules();break;}
   case "delete-schedule":if(confirm("Delete this schedule and its run history? Conversations you replied in are kept.")){await api("/api/schedules/"+id,{method:"DELETE"});editingSchedule=null;await loadSchedules();}break;
   case "test-provider":{discovered=[];discoveredProvider=null;render();const data=await api("/api/providers/"+id+"/models");discovered=data.models;modelNote=data.note||"";discoveredProvider=id;toast("Connected. Found "+discovered.length+" models.");render();break;}
   case "open-health":health={id,model:state.agents.find(a=>a.provider_id===id)?.model||(discoveredProvider===id?discovered[0]:"")||"",steps:null};render();$("#health-model").focus();break;
   case "close-health":health=null;render();break;
   case "create-mcp":editingMcp=0;render();break;
   case "edit-mcp":editingMcp=id;render();break;
   case "load-mcp":btn.disabled=true;await loadMcp(id);break;
   case "delete-mcp":if(confirm("Delete this MCP server? Agents lose its tools immediately.")){await api("/api/mcp-servers/"+id,{method:"DELETE"});editingMcp=null;await refresh();}break;
   case "discover-agent":{const id=Number($("#agent-provider").value);const data=await api("/api/providers/"+id+"/models");discovered=data.models;const dl=$("#model-options");dl.innerHTML=discovered.map(m=>'<option value="'+esc(m)+'"></option>').join("");toast(data.note||"Found "+discovered.length+" models.",!!data.note);break;}
   case "delete-agent":if(confirm("Delete this unused agent?")){await api("/api/agents/"+id,{method:"DELETE"});editId=null;await refresh()}break;
   case "delete-provider":if(confirm("Delete this connection?")){await api("/api/providers/"+id,{method:"DELETE"});editingProvider=null;await refresh()}break;
   case "delete-chat":if(confirm("Permanently delete this conversation?")){await api("/api/chats/"+id,{method:"DELETE"});chatData=null;chatId=null;await refresh();screen="home";render()}break;
   case "toggle-user":{const u=users.find(x=>x.id===id);await api("/api/users/"+id,{method:"PUT",body:JSON.stringify({enabled:!u.enabled,role:u.role})});await refresh();break;}
   case "toggle-role":{const u=users.find(x=>x.id===id);await api("/api/users/"+id,{method:"PUT",body:JSON.stringify({enabled:u.enabled,role:u.role==="admin"?"member":"admin"})});await refresh();break;}
   }
 }catch(e){toast(e.message,true)}
});
document.addEventListener("submit",async event=>{
 const form=event.target;if(!form.id)return;event.preventDefault();
 const body=Object.fromEntries(new FormData(form).entries());
 const submit=$('button[type="submit"]',form);if(submit)submit.disabled=true;
 try{
  if(form.id==="auth-form"){
   await api(state.claimed?"/api/login":"/api/bootstrap",{method:"POST",body:JSON.stringify(body)});screen="home";await refresh();await openLink();
  }else if(form.id==="backup-form"){
   submit.textContent="Preparing…";
   try{
    const r=await fetch("/api/backup",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json","x-csrf-token":state.csrf},body:JSON.stringify({password:body.password,name:body.name||""})});
    if(!r.ok){const d=await r.json().catch(()=>({}));throw Error(typeof d.detail==="string"?d.detail:"The backup failed ("+r.status+")");}
    const link=document.createElement("a");link.href=URL.createObjectURL(await r.blob());link.download=r.headers.get("content-disposition")?.match(/filename="([^"]+)"/)?.[1]||"mallardbot-backup.tar.gz";
    document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(link.href),60000);form.reset();toast("Backup downloaded. Store it somewhere safe.");
   }finally{submit.textContent="Download backup";}
  }else if(form.id==="restore-form"){
   const r=restoreCheck,used=!!state.user;
   if(used&&!confirm("Replace everything in this MallardBot with the backup? Everyone is signed out."))return;
   restoreCheck={busy:"Restoring. Keep this page open…"};render();
   try{const d=await api("/api/restore",{method:"POST",body:JSON.stringify({upload:r.upload,password:body.password||""})});
    restoreCheck=null;chatData=null;chatId=null;screen="home";await refresh();toast("Restored. Sign in with an account from the backup."+(d.saved?" The previous state is saved on the server.":""));
   }catch(e){restoreCheck=state.claimed&&!state.user?null:r;render();throw e;}
  }else if(form.id==="work-form"){
   const d=await api(workOpen?"/api/work/"+workOpen.id:"/api/work",{method:workOpen?"PUT":"POST",body:JSON.stringify({...body,agent_id:body.agent_id?Number(body.agent_id):null,version:workOpen?.version??null})});
   people=await api("/api/people");workOpen=d;workEdit=false;render();toast("Work item saved");
  }else if(form.id==="share-form"){
   workOpen=await api("/api/work/"+workOpen.id+"/shares",{method:"PUT",body:JSON.stringify({user_id:Number(body.user_id),role:body.role})});render();toast("Shared");
  }else if(form.id==="commands-form"){
   await api("/api/commands",{method:"PUT",body:JSON.stringify({enabled:form.elements.enabled.checked,allowed:body.allowed.split("\n"),timeout:Number(body.timeout)})});await loadCommands();toast("Commands saved");
  }else if(form.id==="note-form"){
   workOpen=await api("/api/work/"+workOpen.id+"/notes",{method:"POST",body:JSON.stringify(body)});render();
  }else if(form.id==="memory-form"){
   await api("/api/agents/"+memoryEdit.id+"/memory",{method:"PUT",body:JSON.stringify({...body,previous:memoryEdit.content})});memoryEdit=null;await refresh();toast(body.content.trim()?"Memory saved":"Memory deleted");
  }else if(form.id==="agent-form"){
   const payload={...body,provider_id:Number(body.provider_id),temperature:Number(body.temperature),tools:[...form.querySelectorAll("[data-tool]:checked")].map(x=>x.dataset.tool),mcp_tools:[...form.querySelectorAll("[data-mcp]:checked")].map(x=>({server_id:Number(x.dataset.mcp),tool:x.dataset.toolName,fingerprint:x.dataset.fingerprint})),handoffs:[...form.querySelectorAll("[data-handoff]:checked")].map(x=>Number(x.dataset.handoff)),enabled:form.elements.enabled.checked};
   await api(editId?"/api/agents/"+editId:"/api/agents",{method:editId?"PUT":"POST",body:JSON.stringify(payload)});
   editId=null;await refresh();toast("Agent saved");
  }else if(form.id==="provider-form"){
   const payload={...body,enabled:form.elements.enabled.checked};
   if(!payload.api_key && editingProvider)delete payload.api_key;
   await api(editingProvider?"/api/providers/"+editingProvider:"/api/providers",{method:editingProvider?"PUT":"POST",body:JSON.stringify(payload)});
   editingProvider=null;await refresh();toast("Model connection saved");
  }else if(form.id==="health-form"){
   const run=health={...health,model:body.model.trim(),steps:null,running:true};render();
   try{const d=await api("/api/providers/"+run.id+"/check",{method:"POST",body:JSON.stringify({model:run.model})});run.steps=d.steps;run.model=d.model;}
   finally{run.running=false;if(health===run&&screen==="models")render();}
  }else if(form.id==="mcp-form"){
   const s=await api(editingMcp?"/api/mcp-servers/"+editingMcp:"/api/mcp-servers",{method:editingMcp?"PUT":"POST",body:JSON.stringify({...body,clear_token:!!form.elements.clear_token?.checked,enabled:form.elements.enabled.checked})});
   editingMcp=null;await refresh();toast("MCP server saved");
   if(s.enabled){if(s.auth==="oauth"&&!accounts.mcp.find(a=>a.id===s.id)?.connected)await signIn(s.id);else await loadMcp(s.id);}
  }else if(form.id==="github-form"){
   const d=await api("/api/accounts/github",{method:"PUT",body:JSON.stringify(body)});await loadBots();render();toast("GitHub connected as "+d.login);
  }else if(form.id==="bot-form"){
   await api(editingBot?"/api/bots/"+editingBot:"/api/bots",{method:editingBot?"PUT":"POST",body:JSON.stringify({...body,kind:form.elements.kind.value,agent_id:Number(body.agent_id),enabled:form.elements.enabled.checked})});
   editingBot=null;await refresh();toast("Bot saved");for(const wait of [2000,6000])setTimeout(()=>loadBots().catch(()=>{}),wait);
  }else if(form.id==="trigger-form"){
   await api(editingTrigger?"/api/triggers/"+editingTrigger:"/api/triggers",{method:editingTrigger?"PUT":"POST",body:JSON.stringify({...body,agent_id:Number(body.agent_id),clear_signing:!!form.elements.clear_signing?.checked,enabled:form.elements.enabled.checked})});
   editingTrigger=null;await loadSchedules();toast("Trigger saved");
  }else if(form.id==="connector-form"){
   const payload={...body,kind:form.elements.kind.value,port:Number(body.port)||587,to_addrs:body.to_addrs.split(",").map(x=>x.trim()).filter(Boolean),enabled:form.elements.enabled.checked};
   await api(editingConnector?"/api/connectors/"+editingConnector:"/api/connectors",{method:editingConnector?"PUT":"POST",body:JSON.stringify(payload)});
   editingConnector=null;await refresh();toast("Connector saved");
  }else if(form.id==="schedule-form"){
   const interval=body.kind==="interval";
   const payload={name:body.name,agent_id:Number(body.agent_id),prompt:body.prompt,enabled:form.elements.enabled.checked,timezone:body.timezone.trim()||"UTC",
    every_minutes:interval?Number(body.every)*Number(body.unit):null,at_time:interval?"":body.at_time,days:interval?[]:[...form.querySelectorAll("[data-day]:checked")].map(x=>Number(x.dataset.day))};
   if(interval&&(payload.every_minutes<15||payload.every_minutes>10080))throw Error("Choose an interval from 15 minutes to 7 days");
   if(!interval&&!(payload.at_time&&payload.days.length))throw Error("Choose a time and at least one day");
   await api(editingSchedule?"/api/schedules/"+editingSchedule:"/api/schedules",{method:editingSchedule?"PUT":"POST",body:JSON.stringify(payload)});
   editingSchedule=null;await loadSchedules();toast("Schedule saved");
  }else if(form.id==="message-form"){
   const value=body.content.trim(),id=chatId;
   if(!value||busy())return;
   chatData.messages.push({role:"user",content:value});
   try{await streamRun(id,"stream",{content:value});}
   catch(e){const box=$("#message-form textarea");if(e.rejected&&viewing(id)&&box)box.value=value;throw e;}
  }else if(form.id==="user-form"){
   await api("/api/users",{method:"POST",body:JSON.stringify(body)});await refresh();toast("Account created");
  }else if(form.id==="settings-form"){
   state.branding=await api("/api/settings",{method:"PUT",body:JSON.stringify(body)});await refresh();toast("Appearance saved");
  }else if(form.id==="password-form"){
   await api("/api/profile/password",{method:"POST",body:JSON.stringify(body)});form.reset();toast("Password changed; other sessions revoked");
  }
 }catch(e){
   toast(e.message,true);
 }finally{if(submit&&submit.isConnected)submit.disabled=false;}
});
document.addEventListener("change",async event=>{
 const el=event.target;
 try{
  if(el.id==="c-kind"){const show={web:el.value!=="email",webhook:el.value==="webhook",email:el.value==="email"};document.querySelectorAll("[data-connector]").forEach(x=>x.hidden=!show[x.dataset.connector]);}
  if(el.id==="m-auth")document.querySelectorAll("[data-access]").forEach(x=>x.hidden=x.dataset.access!==el.value);
  if(el.id==="b-kind")document.querySelectorAll("[data-bot]").forEach(x=>x.hidden=x.dataset.bot!==el.value);
  if(el.id==="notify-connector"){const v=el.value?Number(el.value):null;await api("/api/profile/notifications",{method:"PUT",body:JSON.stringify({connector_id:v})});state.notify_connector_id=v;toast("Notifications updated");}
  if(el.id==="s-kind")document.querySelectorAll("[data-kind]").forEach(x=>x.hidden=x.dataset.kind!==el.value);
  if(el.dataset.share){workOpen=await api("/api/work/"+workOpen.id+"/shares",{method:"PUT",body:JSON.stringify({user_id:Number(el.dataset.share),role:el.value})});render();toast("Access changed");}
  if(el.id==="restore-file"&&el.files[0])await checkRestore(el.files[0]);
  if(el.dataset.rule){
   const repo=el.closest("[data-repo]").dataset.repo;
   try{const d=await api("/api/repositories/"+repo+"/rules",{method:"PUT",body:JSON.stringify({rules:{[el.dataset.rule]:el.value}})});Object.assign(repos.find(r=>r.repo===repo),d);toast("Rule saved for "+repo);}
   catch(e){el.value=repos.find(r=>r.repo===repo).rules[el.dataset.rule];throw e;}
  }
  if(el.id==="chat-picker"&&el.value)await enterChat(Number(el.value));
  if(el.id==="file-upload"){
   for(const f of el.files){
    if(f.size>1000000)throw Error(f.name+" is larger than 1 MB");
    const bytes=await f.arrayBuffer();let content;
    try{content=new TextDecoder("utf-8",{fatal:true,ignoreBOM:true}).decode(bytes);}catch{throw Error(f.name+" is not a UTF-8 text file");}
    if(files.some(x=>x.path===f.name)&&!confirm("Replace the existing "+f.name+"?"))continue;
    await api("/api/files",{method:"PUT",body:JSON.stringify({path:f.name,content})});
   }
   await loadFiles();
  }
 }catch(e){toast(e.message,true);if(el.id==="file-upload")loadFiles().catch(()=>{});}
});
// Enter sends on devices with a keyboard; Shift+Enter adds a line.
document.addEventListener("keydown",event=>{
 if(event.key==="Enter"&&!event.shiftKey&&!event.isComposing&&event.target.closest("#message-form textarea")&&matchMedia("(pointer:fine)").matches){event.preventDefault();event.target.form.requestSubmit();}
});
// Links in notifications open their conversation.
async function openLink(){const m=location.hash.match(/^#chat-(\d+)$/);if(m&&state.user){history.replaceState(null,"","/");await enterChat(Number(m[1])).catch(e=>toast(e.message,true));}}
window.addEventListener("hashchange",openLink);
// Back from an MCP sign-in server. The code leaves the address bar before anything else happens.
const answer=location.pathname==="/oauth/mcp/callback"?Object.fromEntries(new URLSearchParams(location.search)):null;
if(answer)history.replaceState(null,"","/");
async function finishSignIn(){
 if(!answer||!state.user)return;
 screen="settings";
 try{
  const d=await api("/api/accounts/mcp/finish",{method:"POST",body:JSON.stringify({state:answer.state||"",code:answer.code||"",iss:answer.iss||"",error:answer.error||""})});
  await refresh();toast("Signed in to "+d.name);
  if(admin()&&!mcpServers.find(s=>s.id===d.id)?.tools.length)await loadMcp(d.id);
 }catch(e){render();toast(e.message,true);}
}
refresh().then(openLink).then(finishSignIn).catch(e=>{toast(e.message,true);$("#root").innerHTML='<main class="loading">Unable to open workspace. Reload to retry.</main>'});
