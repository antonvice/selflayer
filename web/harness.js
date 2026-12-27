'use strict';
const $=id=>document.getElementById(id), invoke=window.__TAURI__.core.invoke;
const request=command=>invoke('harness_request',{command});
const message=text=>{$('status').textContent=text;};
let settings;
function busy(form,value){for(const input of form.elements)input.disabled=value;}
function run(fn){return async event=>{event?.preventDefault();try{message('');await fn();}catch(e){message(String(e));}};}
function applyTools(tools){
  settings=tools;for(const name of ['gmail','web','cli'])$(name).checked=tools[name];
  for(const el of $('gmail-search').elements)el.disabled=!tools.gmail;
  $('provider').value=tools.search;$('provider').disabled=!tools.web;
  for(const el of $('search-form').elements)el.disabled=!tools.web;
}
for(const b of document.querySelectorAll('[data-tab]'))b.onclick=run(async()=>{
  for(const item of document.querySelectorAll('[data-tab]')){
    const selected=b===item;item.setAttribute('aria-pressed',String(selected));$(item.dataset.tab).hidden=!selected;
  }
  document.dispatchEvent(new Event('engine-view'));
  if(b.dataset.tab==='soul'&&!soulDirty()&&!soulBusy)await loadSoul();
  if(b.dataset.tab==='hermes')await hermes('status');
  if(catalogs[b.dataset.tab])await catalogs[b.dataset.tab].load();
});
for(const id of ['workflows','projects','actions'])$(id).onclick=run(()=>invoke('launcher_open_widget',{id}));
let soulOriginal, soulBusy=false;
const soulEditor=makeSoulEditor(soulControls);
const editorValue=text=>(text??'').replace(/\r\n?/g,'\n');
function soulDirty(){return soulOriginal!==undefined && soulEditor.value()!==editorValue(soulOriginal);}
function soulControls(){
  const dirty=soulDirty();
  $('soul-input').disabled=soulBusy||soulOriginal===undefined;
  $('soul-section').disabled=$('soul-mode').disabled=soulBusy;
  $('soul-save').disabled=soulBusy||!dirty||!soulEditor.valid();
  $('soul-reload').disabled=soulBusy;
  $('soul-reload').textContent=dirty?'Discard edits and reload':'Reload';
  $('soul-state').textContent=dirty?'Unsaved changes':'';
}
async function soulTask(fn){
  if(soulBusy)return;
  soulBusy=true;soulControls();
  try{await fn();}finally{soulBusy=false;soulControls();}
}
function loadSoul(){return soulTask(async()=>{
  const text=await request({op:'read_soul'});
  soulOriginal=text;soulEditor.set(editorValue(text));
  if(text===null)message('No SOUL.md yet. Save an edit to create it.');
});}
$('soul-reload').onclick=run(loadSoul);
$('soul-save').onclick=run(()=>soulTask(async()=>{
  let text=soulEditor.value();
  if(personaDocument(editorValue(soulOriginal))&&!personaDocument(text))throw new Error('Correct the persona JSON before saving.');
  if(soulOriginal?.includes('\r\n')&&!soulOriginal.replaceAll('\r\n','').includes('\n'))text=text.replaceAll('\n','\r\n');
  await request({op:'save_soul',before:soulOriginal,text});
  soulOriginal=text;message('Saved for Selflayer and Hermes.');
}));
for(const id of ['gmail','web','cli','provider'])$(id).onchange=run(async()=>{
  const previous=settings;
  try{applyTools(await request({op:'tools',settings:{gmail:$('gmail').checked,web:$('web').checked,cli:$('cli').checked,search:$('provider').value}}));}
  catch(e){applyTools(previous);throw e;}
});
$('search-form').onsubmit=run(()=>request({op:'web',query:$('web-query').value}));
run(async()=>applyTools((await request({op:'status'})).tools))();
run(loadSoul)();

$('gmail-search').onsubmit=run(async()=>{const rows=await request({op:'mail',query:$('gmail-query').value});
 $('mail-matches').replaceChildren(...rows.map(text=>{const li=document.createElement('li');li.textContent=text;return li;}));
 if(!rows.length)message('No matches in the 300 most recent indexed messages.');
});
$('tool-kind').onchange=()=>{const music=$('tool-kind').value==='music';$('tool-lyrics').hidden=!music;$('tool-lyrics').required=music;};
$('media-tool').onsubmit=run(async()=>{
 const form=$('media-tool');busy(form,true);
 try{const result=await request({op:'generate',kind:$('tool-kind').value,prompt:$('tool-prompt').value,lyrics:$('tool-lyrics').value});
 document.dispatchEvent(new Event('engine-view'));message('Job #'+result.job+' queued. Open Media runs for the result.');}
 finally{busy(form,false);}
});

async function hermes(action){
  const toggle=$('hermes-toggle'), refresh=$('hermes-refresh');
  toggle.disabled=refresh.disabled=true;
  try{
    const state=await request({op:'hermes',action});
    $('hermes-state').textContent=`Gateway ${state.gateway} · Telegram ${state.telegram} · Memory ${state.connected?'shared (read-only)':'disconnected'}`;
    toggle.textContent=state.connected?'Disconnect memory':'Connect memory';
    toggle.onclick=run(()=>hermes(state.connected?'disconnect':'connect'));
    toggle.disabled=!state.configured&&!state.connected;
  }finally{refresh.disabled=false;}
}
$('hermes-refresh').onclick=run(()=>hermes('status'));

function createCatalog(kind){
  const host=$(kind+'-catalog'),search=document.createElement('input'),refresh=document.createElement('button');
  const bar=document.createElement('div'),count=document.createElement('small'),list=document.createElement('div');
  bar.className='tab-actions';list.className='catalog-rows';search.type='search';
  search.placeholder=kind==='tools'?'Find a Hermes tool or toolset…':'Find an installed skill…';
  search.setAttribute('aria-label',search.placeholder);refresh.textContent='Refresh';
  count.setAttribute('role','status');bar.append(search,refresh);host.append(bar,count,list);
  const openEditor=(operation,name)=>catalogEditor.show(kind,operation,name,()=>load(true));
  if(kind==='skills'){
    for(const [label,op] of [['New skill','create_skill'],['Install by link','install_skill']]){
      const add=document.createElement('button');add.textContent=label;add.onclick=()=>openEditor(op);bar.append(add);
    }
  }
  let rows=null,pending=false;
  function draw(){
    const query=search.value.trim().toLowerCase();
    const matches=(rows||[]).filter(row=>[row.name,row.label,row.description,row.category,...(row.tools||[])].some(v=>v?.toLowerCase().includes(query)));
    count.textContent=matches.length+' '+(kind==='tools'?'toolsets':'skills')+' · '+matches.filter(row=>row.enabled).length+' enabled';
    list.replaceChildren(...matches.map(row=>{
      const details=document.createElement('details'),summary=document.createElement('summary'),name=document.createElement('strong');
      name.textContent=row.label||row.name;
      const state=document.createElement('small');state.textContent=row.enabled?'Enabled':'Disabled';
      summary.append(name,state);details.append(summary);
      const info=document.createElement('p');info.textContent=row.description||'';details.append(info);
      const meta=document.createElement('small');meta.textContent=kind==='tools'?[row.name,row.platform_label].filter(Boolean).join(' · '):[row.category,row.provenance].filter(Boolean).join(' · ');details.append(meta);
      if(row.tools?.length){
        const names=document.createElement('ul');
        for(const tool of row.tools){const li=document.createElement('li');li.textContent=tool;names.append(li);}
        details.append(names);
      }
      const toggle=document.createElement('button');
      toggle.textContent=(row.enabled?'Disable ':'Enable ')+(kind==='tools'?'toolset':'skill');
      toggle.disabled=pending;
      if(kind==='tools')toggle.title='Apply in Hermes for '+(row.platform_label||'the default platform')+'. Hermes may run setup when enabling this toolset.';
      toggle.onclick=run(async()=>{
        if(pending)return;
        pending=true;refresh.disabled=true;toggle.disabled=true;
        try{rows=await request({op:'hermes',action:kind,change:{name:row.name,enabled:!row.enabled}});}
        finally{pending=false;refresh.disabled=false;draw();}
      });
      const edit=document.createElement('button');
      edit.textContent=kind==='skills'?'Edit skill':'Set up';
      edit.onclick=()=>openEditor(kind==='skills'?'read_skill':'tool_setup',row.name);
      const actions=document.createElement('div');actions.className='tab-actions';actions.append(edit,toggle);
      details.append(actions);return details;
    }));
  }
  async function load(force=false){
    if(pending||(!force&&rows))return;
    pending=true;refresh.disabled=true;count.textContent='Reading Hermes…';
    try{rows=await request({op:'hermes',action:kind});pending=false;draw();}
    catch{count.textContent=rows?'Refresh failed. Showing previous results.':'Hermes catalog unavailable. Try Refresh.';}
    finally{pending=false;refresh.disabled=false;}
  }
  refresh.onclick=()=>load(true);search.oninput=()=>{if(rows)draw();};return {load};
}
const catalogEditor=makeCatalogEditor(request,message);
const catalogs={tools:createCatalog('tools'),skills:createCatalog('skills')};
