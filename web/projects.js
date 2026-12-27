'use strict';
const $=id=>document.getElementById(id);
const invoke=(op,args={})=>window.__TAURI__.core.invoke('project_request',{request:{op,...args}});
let active=null,project=null,epoch=0,working=false,creating=false,rulesRevision=0;
const states={running:'Running',passed:'Passed',failed:'Failed',cancelled:'Cancelled',timed_out:'Timed out',interrupted:'Interrupted'};
function render(value) {
  const same=project?.id===value.id;
  const editing=same && $('brief').value!==project.brief;
  const editingRules=same && $('rules').value!==project.instructions.text;
  project=value;active=value.id;localStorage.setItem('whisperpunk.project',String(active));
  $('project').hidden=creating;$('empty').hidden=true;$('pick').value=String(active);
  $('path').textContent=value.folder;
  if(!editing)$('brief').value=value.brief;
  if(!same)$('project-rules').open=false;
  if(!editingRules || $('rules').value===value.instructions.text)loadRules();
  else rulesControls();
  $('save').hidden=$('brief').value===value.brief;
  $('tasks').replaceChildren();
  for(const task of value.tasks){
    const li=document.createElement('li'),label=document.createElement('label'),box=document.createElement('input');
    box.type='checkbox';box.checked=task.done;label.className=task.done?'done':'';
    box.onchange=()=>edit('mark',{id:value.id,task:task.id,done:box.checked});
    label.append(box,document.createTextNode(task.text));li.append(label);$('tasks').append(li);
  }
  const selected=same?$('recipe').value:'';
  $('recipe').replaceChildren();
  for(const r of value.available)$('recipe').add(new Option(r.label,r.kind));
  if(value.available.some(r=>r.kind===selected))$('recipe').value=selected;
  const running=value.checks.find(c=>c.state==='running');
  $('run').disabled=!value.available.length||!!running;
  $('cancel').hidden=!running;$('cancel').dataset.check=running?.id||'';
  $('missing').hidden=!!value.available.length;
  $('missing').textContent=value.onDisk?'No supported checks in this folder.':'The project folder is unavailable.';
  $('checks').replaceChildren();
  for(const check of value.checks){
    const li=document.createElement('li'),body=document.createElement('div'),name=document.createElement('strong'),stamp=document.createElement('span');
    body.className='item';name.textContent=(states[check.state]||check.state)+' · '+check.command;
    stamp.className='detail';stamp.textContent=new Date((check.finished||check.started)*1000).toLocaleString();
    body.append(name,stamp);
    if(check.detail){const d=document.createElement('details'),head=document.createElement('summary'),out=document.createElement('pre');
      head.textContent='Output';out.textContent=check.detail;d.append(head,out);body.append(d);}
    li.append(body);$('checks').append(li);
  }
}
function rulesControls(){
  const dirty=$('rules').value!==project.instructions.text;
  const stale=rulesRevision!==project.instructions.revision;
  $('rules-save').hidden=!dirty;$('rules-save').disabled=stale;
  $('rules-undo').hidden=!project.instructions.canUndo;$('rules-undo').disabled=dirty||stale;
  $('rules-reload').hidden=!stale;
}
function loadRules(){
  $('rules').value=project.instructions.text;rulesRevision=project.instructions.revision;rulesControls();
}
async function inspect(id){
  const ticket=++epoch;active=id;
  const value=await invoke('inspect',{id});
  if(ticket===epoch)render(value);
}
async function list(preferred) {
  const ticket=++epoch;
  const projects=await invoke('list');
  if(ticket!==epoch)return;
  $('pick').replaceChildren();for(const p of projects)$('pick').add(new Option(p.name,p.id));
  $('pick-row').hidden=creating||!projects.length;
  const wanted=projects.find(p=>p.id===preferred)||projects[0];
  if(wanted)await inspect(wanted.id);
  else{active=null;project=null;$('project').hidden=true;$('empty').hidden=creating;}
}
function createView(on){
  creating=on;$('create').hidden=!on;$('new').hidden=on;$('pick-row').hidden=on||!$('pick').options.length;
  $('project').hidden=on||!project;$('empty').hidden=on||!!project;
  if(on)$('name').focus();
}
function failed(e){$('status').textContent=String(e);}
async function edit(op,args){
  if(working)return;
  working=true;$('status').textContent='';
  try{
    const value=await invoke(op,args);
    if(op==='create'){createView(false);$('create').reset();await list(value.id);}
    else if(value && active===value.id){
      if(op==='instructions'){
        if($('rules').value===args.text)$('rules').value=value.instructions.text;
        rulesRevision=value.instructions.revision;
      }
      render(value);if(op==='add_task')$('task').value='';
    }
  }catch(e){failed(e);if(active && ['mark','instructions','undo_instructions'].includes(op))await inspect(active).catch(failed);}
  finally{working=false;}
}
$('new').onclick=()=>createView(true);
$('close-create').onclick=()=>createView(false);
$('pick').onchange=()=>inspect(Number($('pick').value)).catch(failed);
$('create').onsubmit=e=>{e.preventDefault();edit('create',{name:$('name').value,folder:$('folder').value,create_missing:$('create-folder').checked,brief:$('new-brief').value});};
$('brief').oninput=()=>$('save').hidden=$('brief').value===project?.brief;
$('brief-form').onsubmit=e=>{e.preventDefault();edit('save',{id:active,brief:$('brief').value});};
$('rules').oninput=rulesControls;
$('rules-reload').onclick=loadRules;
$('rules-form').onsubmit=e=>{e.preventDefault();edit('instructions',{id:active,revision:rulesRevision,text:$('rules').value});};
$('rules-undo').onclick=()=>edit('undo_instructions',{id:active,revision:rulesRevision});
$('add-task').onsubmit=e=>{e.preventDefault();edit('add_task',{id:active,text:$('task').value});};
$('chat').onclick=()=>edit('chat',{id:active});
$('run').onclick=()=>edit('run',{id:active,kind:$('recipe').value});
$('cancel').onclick=()=>edit('cancel',{check:Number($('cancel').dataset.check)});
window.__TAURI__.event.listen('project-check-finished',e=>{if(active===e.payload)inspect(active).catch(failed);}).catch(failed);
list(Number(localStorage.getItem('whisperpunk.project'))).catch(failed);
