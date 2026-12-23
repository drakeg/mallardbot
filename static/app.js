/* MallardBot client: accessible, dependency-free, no provider credentials in browser state. */
const $ = (sel, root=document) => root.querySelector(sel);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
let state = {claimed:true, user:null, agents:[], chats:[], branding:{site_name:"MallardBot",accent_color:"#5bd5bd"}};
let providers=[], users=[], audits=[], screen="home", chatId=null, chatData=null, editId=null, editingProvider=null, loading=false, discovered=[], toastTimer;
const admin = () => state.user && ["owner","admin"].includes(state.user.role);
const brand = () => esc(state.branding.site_name);
function toast(message,error=false) {
  const el=$("#toast"); el.textContent=message;el.className="show"+(error?" error":"");
  clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.className="",5000);
}
async function api(path,opts={}) {
  const headers={"Content-Type":"application/json"};
  if(state.csrf) headers["x-csrf-token"]=state.csrf;
  const r=await fetch(path,{credentials:"same-origin",headers,...opts});
  const data=await r.json().catch(()=>({}));
  if(!r.ok)throw Error(typeof data.detail==="string"?data.detail:"Request failed ("+r.status+")");
  return data;
}
async function refresh() {
  state=await api("/api/state");
  document.documentElement.style.setProperty("--accent",state.branding.accent_color);
  if(state.user){
    [providers,state.agents,state.chats]=await Promise.all([api("/api/providers"),api("/api/agents"),api("/api/chats")]);
    if(admin())users=await api("/api/users");
  }
  render();
}
const icon = s => '<span class="symbol" aria-hidden="true">'+s+'</span>';
const button = (label,action,cls="",attr="") => '<button class="button '+cls+'" data-action="'+action+'" '+attr+'>'+label+'</button>';
function render() {
  document.title=state.branding.site_name+" — Your AI workspace";
  if(!state.user){$("#root").innerHTML=authScreen();return;}
  $("#root").innerHTML='<div class="app"><aside class="rail">'+sidebar()+'</aside><div class="main">'+topbar()+
    (screen==="chat"?chatScreen():screen==="agents"?agentsScreen():screen==="models"?modelsScreen():screen==="users"?usersScreen():screen==="settings"?settingsScreen():homeScreen())+
    '<footer>Independent AI infrastructure · <a href="https://github.com/drakeg/mallardbot" target="_blank" rel="noopener">Open-source MIT</a> · Developed by Mad Mallard Solutions</footer></div></div>';
  if(screen==="chat") {const thread=$(".chat-thread"); if(thread)thread.scrollTop=thread.scrollHeight;}
}
function authScreen() {
  let setup=!state.claimed;
  return '<div class="auth-page"><div class="auth-layout"><div class="brand"><div class="brandmark">M</div>'+brand()+'</div><div class="auth-card">'+
    '<p class="eyebrow">'+(setup?"First run · Owner setup":"Private AI workspace")+'</p><h1>'+(setup?"Make it yours.":"Welcome back.")+'</h1>'+
    '<p class="lede">'+(setup?"Create the first owner account to claim this installation. No setup tokens or preset credentials.":"Sign in to access your agents, models, and conversations.")+'</p>'+
    '<form id="auth-form"><div class="field"><label for="username">Username</label><input id="username" name="username" autocomplete="username" required minlength="3" maxlength="80"></div>'+
    '<div class="field"><label for="password">Password</label><input id="password" name="password" type="password" autocomplete="'+(setup?"new-password":"current-password")+'" required minlength="12"></div>'+
    '<button class="button primary" type="submit">'+(setup?"Create owner account":"Sign in")+'</button></form>'+
    '<p class="hint">'+(setup?"For security, claim this installation on a trusted local or private network.":"Your AI providers run under your own accounts or on your own hardware.")+'</p></div>'+
    '<p class="auth-caption">Your agents. Your models. Your control.</p></div></div>';
}
function sidebar() {
  const navs=[["home","⌂","Workspace"],["chat","◫","Chat"],["agents","✣","Agents"],["models","◈","Models"]];
  if(admin())navs.push(["users","♧","Team"],["settings","⚙","Settings"]);
  return '<div class="brand"><div class="brandmark">M</div>'+brand()+'</div><nav>'+
   navs.map(([id,s,label])=>'<button class="navbtn '+(screen===id?"active":"")+'" data-screen="'+id+'">'+icon(s)+label+'</button>').join("")+
   '</nav><small>Conversations</small><div class="chats">'+state.chats.map(c=>'<button class="chat-link '+(screen==="chat"&&chatId===c.id?"active":"")+'" data-chat="'+c.id+'">'+esc(c.title)+'</button>').join("")+'</div>'+
   '<div class="rail-bottom"><div class="identity"><strong>'+esc(state.user.username)+'</strong><div>'+esc(state.user.role)+' account</div></div>'+
   '<button class="button flat small" data-action="logout" style="margin-top:12px">Sign out ↗</button></div>';
}
function topbar(){
  return '<header class="topbar"><div class="crumb">'+esc(screen==="home"?"Workspace":screen==="models"?"Model connections":screen==="users"?"Team access":screen==="settings"?"Administration":screen)+"</div>"+
    '<div class="top-actions"><span class="chip"><span class="dot"></span> Self-hosted</span></div></header>';
}
function homeScreen(){
  return '<main class="content"><p class="eyebrow">Personal AI control center</p>'+
  '<div class="space"><div><h1>Good to have you here.</h1><p class="lede">One workspace for independent AI agents. Connect your own inference server, choose any compatible model, and take control of your workflow.</p></div>'+
  button("＋ New conversation","new-chat","primary")+'</div>'+
  '<p class="eyebrow section">Your agents</p>'+
  (state.agents.length?'<div class="cols">'+state.agents.filter(a=>a.enabled).map(a=>'<div class="tile"><div class="tile-top"><div class="avatar">'+esc(a.name[0].toUpperCase())+'</div><span class="pill">'+esc(a.model)+'</span></div><h3>'+esc(a.name)+'</h3><p>'+esc(a.description||"A focused, configurable AI assistant.")+'</p>'+
    '<div class="actions">'+button("Start chatting ↗","start-agent","primary small",'data-id="'+a.id+'"')+'</div></div>').join("")+'</div>':emptyBlock("No agents yet","Connect a model server, then build your first assistant.",admin()?"models":"chat","Configure models"))+
  '<div class="section"><div class="space"><h2>Recent conversations</h2><span class="muted">'+state.chats.length+' total</span></div>'+
  (state.chats.length?'<div class="panel">'+state.chats.slice(0,6).map(c=>'<div class="listrow"><div><strong>'+esc(c.title)+'</strong><p>'+esc((state.agents.find(a=>a.id===c.agent_id)||{}).name||"Agent")+'</p></div>'+button("Open","open-chat","small",'data-id="'+c.id+'"')+'</div>').join("")+'</div>':'<p class="muted">Your conversations will appear here.</p>')+'</div></main>';
}
function emptyBlock(title,desc,dest,label){
 return '<div class="empty"><div class="big">✦</div><h2>'+esc(title)+'</h2><p class="lede">'+esc(desc)+'</p><button class="button primary" data-screen="'+dest+'">'+esc(label)+'</button></div>';
}
function agentsScreen(){
 if(editId!==null)return agentEditor();
 return '<main class="content"><div class="space"><div><p class="eyebrow">Agent studio</p><h1>Agents, with purpose.</h1><p class="lede">Each assistant gets its own identity, instructions, and model. Agents can be reconfigured without losing past conversations.</p></div>'+
 (admin()?button("＋ Create agent","create-agent","primary"):"")+'</div>'+
 (state.agents.length?'<div class="cols">'+state.agents.map(a=>'<div class="tile"><div class="tile-top"><div class="avatar">'+esc(a.name[0].toUpperCase())+'</div><span class="pill">'+(a.enabled?"Active":"Paused")+'</span></div><h3>'+esc(a.name)+'</h3><p>'+esc(a.description||"No description")+'</p><div class="metadata">'+esc(a.model)+'</div>'+
 '<div class="actions">'+(a.enabled?button("Chat","start-agent","primary small",'data-id="'+a.id+'"'):"")+(admin()?button("Edit","edit-agent","small",'data-id="'+a.id+'"'):"")+'</div></div>').join("")+'</div>':emptyBlock("Build your first agent","Connect your model endpoint first, then assign a model and custom instructions.",admin()?"models":"home","Open model settings"))+'</main>';
}
function agentEditor(){
 const a=state.agents.find(x=>x.id===editId)||{name:"",description:"",instructions:"You are a helpful, accurate assistant. Use only the information available to you; admit uncertainty.",provider_id:providers[0]?.id,model:"",temperature:0.7,enabled:true};
 return '<main class="content form-width"><div class="space"><div><p class="eyebrow">Agent studio</p><h1>'+(a.id?"Edit agent":"Create an agent")+'</h1></div>'+button("Cancel","cancel-edit","small")+'</div>'+
 '<form id="agent-form" class="panel"><div class="field"><label>Name</label><input name="name" required minlength="2" maxlength="80" value="'+esc(a.name)+'" placeholder="Research assistant"></div>'+
 '<div class="field"><label>Description</label><input name="description" maxlength="1500" value="'+esc(a.description)+'" placeholder="Helps me compare sources and summarize findings"></div>'+
 '<div class="field"><label>Provider</label><select name="provider_id" id="agent-provider">'+providers.map(p=>'<option value="'+p.id+'" '+(p.id===a.provider_id?"selected":"")+'>'+esc(p.name)+'</option>').join("")+'</select></div>'+
 '<div class="field"><label>Model identifier</label><div class="inline"><input name="model" list="model-options" required value="'+esc(a.model)+'" placeholder="llama3.2"><button type="button" class="button" data-action="discover-agent">Discover</button></div><datalist id="model-options">'+discovered.map(m=>'<option value="'+esc(m)+'"></option>').join("")+'</datalist><p class="hint">Type a model name or discover installed models from this provider.</p></div>'+
 '<div class="field"><label>System instructions</label><textarea name="instructions" required rows="7">'+esc(a.instructions)+'</textarea></div>'+
 '<div class="field"><label>Temperature (0–2)</label><input type="number" step="0.1" min="0" max="2" name="temperature" value="'+a.temperature+'"></div>'+
 '<label class="checklabel"><input type="checkbox" name="enabled" '+(a.enabled?"checked":"")+'> Active agent</label>'+
 '<div class="actions"><button class="button primary" type="submit">Save agent</button>'+(a.id?button("Delete","delete-agent","danger",'data-id="'+a.id+'"'):"")+'</div></form></main>';
}
function modelsScreen(){
 if(editingProvider!==null)return providerEditor();
 return '<main class="content"><div class="space"><div><p class="eyebrow">Model independence</p><h1>Bring your own intelligence.</h1><p class="lede">Run Ollama, LM Studio, llama.cpp, vLLM, or any OpenAI-compatible API. Your model credentials stay on your server.</p></div>'+
 (admin()?button("＋ Add connection","add-provider","primary"):"")+'</div>'+
 '<div class="panel">'+(providers.length?providers.map(p=>'<div class="listrow"><div class="inline"><div class="avatar">◈</div><div><strong>'+esc(p.name)+'</strong><p>'+esc(p.base_url)+' · '+(p.has_key?"API key saved":"No API key")+'</p></div></div><div class="actions">'+button("Test & list models","test-provider","small",'data-id="'+p.id+'"')+(admin()?button("Configure","edit-provider","small",'data-id="'+p.id+'"'):"")+'</div></div>').join(""):'<p>No connections yet.</p>')+'</div>'+
 (discovered.length?'<div class="section panel"><h3>Discovered models</h3><p class="hint">'+discovered.map(esc).join(" · ")+'</p></div>':"")+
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
    state.agents.filter(a=>a.enabled).map(a=>'<div class="tile"><div class="avatar">'+esc(a.name[0])+'</div><h3>'+esc(a.name)+'</h3><p>'+esc(a.description)+'</p>'+
    button("Start conversation","start-agent","primary",'data-id="'+a.id+'"')+'</div>').join("")+'</div>':
    emptyBlock("No active agents","An administrator must configure a provider and create an agent.",admin()?"models":"home","Get started"))+'</main>';
 }
 const a=state.agents.find(x=>x.id===chatData.agent_id);
 return '<div class="chat-layout"><div class="chat-header"><div class="inline"><div class="avatar">'+esc(a?.name[0]||"A")+'</div><div><strong>'+esc(a?.name||"Agent")+'</strong><div class="hint">'+esc(a?.model||"")+'</div></div></div>'+
 '<div class="actions">'+button("＋ New","new-chat","small") +button("Delete","delete-chat","small danger",'data-id="'+chatData.id+'"')+'</div></div>'+
 '<div class="chat-thread" aria-live="polite">'+(chatData.messages.length?chatData.messages.map(m=>'<article class="message '+esc(m.role)+'"><div class="avatar">'+(m.role==="user"?"U":esc(a?.name[0]||"A"))+'</div><div><div class="who">'+(m.role==="user"?"You":esc(a?.name||"Agent"))+'</div><div class="body">'+esc(m.content)+'</div></div></article>').join(""):
 '<div class="chat-empty"><div class="avatar">✦</div><h1>What can I help you with?</h1><p class="lede">Powered by '+esc(a?.model||"your configured model")+'. This conversation stays in your workspace.</p></div>')+
 (loading?'<article class="message"><div class="avatar">✦</div><div class="body muted">Thinking…</div></article>':"")+'</div>'+
 '<form class="composer" id="message-form"><textarea name="content" required rows="2" maxlength="20000" placeholder="Message '+esc(a?.name||"agent")+'…" '+(loading?"disabled":"")+'></textarea><button class="button primary" type="submit" '+(loading?"disabled":"")+' aria-label="Send message">Send ↑</button></form>'+
 '<div class="chat-helper">Your model may run locally or remotely, according to your selected provider.</div></div>';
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
function settingsScreen(){
 return '<main class="content form-width"><p class="eyebrow">Administration</p><h1>Make the workspace yours.</h1><p class="lede">Branding and account controls are stored in the application database.</p>'+
 '<form id="settings-form" class="panel section"><h3>Appearance</h3><div class="field"><label>Workspace name</label><input name="site_name" value="'+brand()+'" required></div>'+
 '<div class="field"><label>Accent color</label><input type="color" name="accent_color" value="'+esc(state.branding.accent_color)+'" style="height:45px;padding:5px;max-width:130px"></div>'+
 '<button class="button primary" type="submit">Save settings</button></form>'+
 '<div class="panel section"><h3>Change your password</h3><form id="password-form"><div class="field"><label>Current password</label><input type="password" name="old_password" required></div>'+
 '<div class="field"><label>New password (12+ characters)</label><input type="password" name="new_password" required minlength="12"></div><button class="button" type="submit">Update password</button></form></div>'+
 '<div class="panel section"><h3>Recent administrative activity</h3>'+(audits.length?audits.slice(0,12).map(a=>'<div class="listrow"><div><strong>'+esc(a.action)+'</strong><p>'+esc(a.created_at)+'</p></div></div>').join(""):'<p class="hint">Open this tab to load the audit log.</p>')+'</div></main>';
}
async function enterChat(id) {
 chatData=await api("/api/chats/"+id); chatId=id;screen="chat"; render();
}
async function startAgent(id){
 const c=await api("/api/chats",{method:"POST",body:JSON.stringify({agent_id:id})});
 await refresh(); await enterChat(c.id);
}
document.addEventListener("click",async event=>{
 const screenEl=event.target.closest("[data-screen]");
 if(screenEl){screen=screenEl.dataset.screen;editId=null;editingProvider=null;if(screen==="chat")chatData=null;if(screen==="settings"&&admin()){try{audits=await api("/api/audit")}catch(e){toast(e.message,true)}}render();return;}
 const chatEl=event.target.closest("[data-chat]");
 if(chatEl){try{await enterChat(Number(chatEl.dataset.chat))}catch(e){toast(e.message,true)}return;}
 const btn=event.target.closest("[data-action]");
 if(!btn)return;
 const action=btn.dataset.action,id=Number(btn.dataset.id);
 try{
   switch(action){
   case "logout":await api("/api/logout",{method:"POST"});chatData=null;screen="home";await refresh();break;
   case "new-chat":screen="chat";chatData=null;render();break;
   case "start-agent":await startAgent(id);break;
   case "open-chat":await enterChat(id);break;
   case "create-agent":editId=0;discovered=[];render();break;
   case "edit-agent":editId=id;discovered=[];render();break;
   case "add-provider":editingProvider=0;render();break;
   case "edit-provider":editingProvider=id;render();break;
   case "cancel-edit":editId=null;editingProvider=null;render();break;
   case "test-provider":{const data=await api("/api/providers/"+id+"/models");discovered=data.models;toast("Connected. Found "+discovered.length+" models.");render();break;}
   case "discover-agent":{const id=Number($("#agent-provider").value);const data=await api("/api/providers/"+id+"/models");discovered=data.models;const dl=$("#model-options");dl.innerHTML=discovered.map(m=>'<option value="'+esc(m)+'"></option>').join("");toast("Found "+discovered.length+" models.");break;}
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
   await api(state.claimed?"/api/login":"/api/bootstrap",{method:"POST",body:JSON.stringify(body)});screen="home";await refresh();
  }else if(form.id==="agent-form"){
   const payload={...body,provider_id:Number(body.provider_id),temperature:Number(body.temperature),enabled:form.elements.enabled.checked};
   await api(editId?"/api/agents/"+editId:"/api/agents",{method:editId?"PUT":"POST",body:JSON.stringify(payload)});
   editId=null;await refresh();toast("Agent saved");
  }else if(form.id==="provider-form"){
   const payload={...body,enabled:form.elements.enabled.checked};
   if(!payload.api_key && editingProvider)delete payload.api_key;
   await api(editingProvider?"/api/providers/"+editingProvider:"/api/providers",{method:editingProvider?"PUT":"POST",body:JSON.stringify(payload)});
   editingProvider=null;await refresh();toast("Model connection saved");
  }else if(form.id==="message-form"){
   if(loading)return;
   loading=true;
   const value=body.content.trim();
   if(!value){loading=false;return}
   const old=[...chatData.messages];
   chatData.messages.push({role:"user",content:value});render();
   const r=await api("/api/chats/"+chatId+"/messages",{method:"POST",body:JSON.stringify({content:value})});
   loading=false;
   await enterChat(chatId);state.chats=await api("/api/chats");
   render();
  }else if(form.id==="user-form"){
   await api("/api/users",{method:"POST",body:JSON.stringify(body)});await refresh();toast("Account created");
  }else if(form.id==="settings-form"){
   state.branding=await api("/api/settings",{method:"PUT",body:JSON.stringify(body)});await refresh();toast("Appearance saved");
  }else if(form.id==="password-form"){
   await api("/api/profile/password",{method:"POST",body:JSON.stringify(body)});form.reset();toast("Password changed; other sessions revoked");
  }
 }catch(e){
   if(form.id==="message-form"){loading=false;await enterChat(chatId).catch(()=>{});}
   toast(e.message,true);
 }finally{if(submit&&submit.isConnected)submit.disabled=false;}
});
refresh().catch(e=>{toast(e.message,true);$("#root").innerHTML='<main class="loading">Unable to open workspace. Reload to retry.</main>'});
