'use strict';
const resultNames = {quiet:'No important mail',important:'Important mail',stale:'Mail index is stale',
  retrying:'Local check will retry',queued:'New files queued',finished:'Indexing finished'};
const triggerNames = {manual:'Manual',schedule:'Scheduled',retry:'Retry',backlog:'Continued',event:'Event'};
function describeRun(run) {
  const details=[run.trigger==='event' && run.workflow==='index'?'File index':triggerNames[run.trigger]||run.trigger];
  if(run.matches>0 && run.workflow!=='triage') {
    const noun=run.workflow==='mail'?'message':'file';
    details.push(run.matches+' '+noun+(run.matches===1?'':'s'));
  }
  if(run.macos)details.push('Mac '+run.macos);
  if(run.telegram)details.push('Telegram '+run.telegram);
  return {title:resultNames[run.result]||run.result,detail:details.join(' · ')};
}
if(typeof module!=='undefined')module.exports={describeRun};
if(typeof document!=='undefined')(()=>{
  const el=id=>document.getElementById(id), sheet=el('sheet');
  const invoke=window.__TAURI__.core.invoke, api=request=>invoke('recipe_request',{request});
  let data, view='tasks', active=null, type='', proposal=null, busy=false, generation=0, fetchId=0, timer=0;
  let confirmDelete=false, previousFocus, listKey='', pendingTarget=new URLSearchParams(location.search).get('workflow');
  const node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
  const set=(id,text)=>{el(id).textContent=text;el(id).hidden=!text;};
  const notice=text=>set('sheet-status',text);
  const forms=workflowForms(api,notice);
  const live=liveWorkflows(invoke, el, node, set);
  const stamp=seconds=>new Date(seconds*1000).toLocaleString([], {month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
  function schedule(p) {
    const s=p.schedule;
    if(!s)return ({manual:'Manual',schedule:'Every '+p.minutes+' min',files_added:'When files are added',index_finished:'When indexing finishes'})[p.trigger];
    if(s.kind==='interval')return s.minutes===60?'Hourly':'Every '+s.minutes+' min';
    const when=s.kind==='once'?s.date:s.kind==='monthly'?'Monthly · day '+s.day:
      s.kind==='weekly'?s.days.map(n=>['Mon','Tue','Wed','Thu','Fri','Sat','Sun'][n-1]).join(', '):'Daily';
    return when+' · '+s.time+' '+workflowZoneLabel(p.zone);
  }
  const builtinNames={mail:'Mail heartbeat',triage:'Gmail triage',index:'Index alerts',orders:'Order tracking'};
  function tasks() {
    if(!data)return [];
    const m=data.mail,t=data.triage;
    const rows=[{id:'mail',name:builtinNames.mail,icon:'mail',group:m.enabled?'scheduled':'paused',enabled:m.enabled,
      timing:'Every '+m.minutes+' min',due:m.enabled?m.due:0,summary:m.status},
      {id:'index',name:builtinNames.index,icon:'index',group:data.index?'event':'paused',enabled:data.index,timing:'On index events',summary:'Notify when indexing finishes'}];
    if(t)rows.splice(1,0,{id:'triage',name:builtinNames.triage,icon:'triage',group:t.enabled?'scheduled':'paused',
      enabled:t.enabled,timing:(t.mode==='sort'?'Hourly':'Every 5 min')+' · '+({sort:'Sort quietly',preview:'Preview only',apply:'Apply & draft',send:'Apply & send'}[t.mode]||t.mode),due:t.enabled?t.due:0,summary:t.status});
    if(data.orders)rows.push({id:'orders',name:'Order tracking',icon:'orders',group:data.orders.enabled?'scheduled':'paused',enabled:data.orders.enabled,timing:'8 AM · Noon · 5 PM',due:data.orders.due,summary:data.orders.status});
    for(const r of data.recipes||[]){
      const p=r.plan, prompt=p.kind==='prompt';
      const group=!p.enabled?'paused':prompt && !r.due?'completed':p.trigger==='schedule'?'scheduled':p.trigger==='manual'?'manual':'event';
      rows.push({id:String(r.id),name:p.title,icon:prompt?'prompt':'tool',enabled:p.enabled,group,record:r,
        timing:schedule(p),due:group==='scheduled'?r.due:0,summary:prompt?p.instructions:p.message,
        progress:r.queued==null?'':r.queued?'Running':'Queued'});
    }
    return rows;
  }
  const symbols={mail:'✉',triage:'≋',index:'⌗',orders:'▣',prompt:'✧',tool:'⌘'};
  function openTask(id) {
    const task=tasks().find(t=>t.id===String(id));
    if(!task)return false;
    open(task,task.record?(task.record.plan.kind==='prompt'?'prompt':'tool'):'builtin');
    return true;
  }
  function empty(title,hint,button,fn) {
    el('empty-title').textContent=title;el('empty-hint').textContent=hint;
    const b=el('empty-action');b.hidden=!button;b.textContent=button||'';b.onclick=fn||null;
    el('empty-state').hidden=false;
  }
  function showList(force=false) {
    if(view==='live')return live.render();
    if(!data)return;
    const all=tasks(), q=el('search').value.trim().toLocaleLowerCase(), names=new Map(all.map(r=>[r.record?'recipe-'+r.id:r.id,r.name]));
    const rows=all.filter(r=>(el('filter').value==='all'||r.group===el('filter').value) &&
      [r.name,r.summary,r.timing].some(v=>v?.toLocaleLowerCase().includes(q)));
    const history=el('history-filter').value==='archived'?(data.archivedRuns||[]):data.runs;
    const runs=history.filter(r=>[r.title,names.get(r.workflow),describeRun(r).title].some(v=>v?.toLocaleLowerCase().includes(q)));
    const key=JSON.stringify([view,q,el('filter').value,el('history-filter').value,view==='tasks'?rows:[runs,[...names]]]);
    if(!force && key===listKey)return;
    listKey=key;
    const prev=document.activeElement?.dataset.row;
    el('empty-state').hidden=true;el('tasks').hidden=view!=='tasks';el('runs').hidden=view!=='history';
    el('filter').hidden=view!=='tasks';el('history-filter').hidden=view!=='history';
    el('tasks-tab').setAttribute('aria-pressed',String(view==='tasks'));el('history-tab').setAttribute('aria-pressed',String(view==='history'));
    if(view==='tasks'){
      el('tasks').replaceChildren(...rows.map(r=>{
        const li=node('li'),b=node('button',null,'wf-row');b.type='button';b.dataset.row=r.id;
        const icon=node('span',symbols[r.icon],'wf-icon');icon.dataset.icon=r.icon;icon.setAttribute('aria-hidden','true');
        const name=node('span',null,'wf-copy');name.append(node('strong',r.name),node('small',r.timing));
        const meta=node('span',null,'wf-meta'),status=r.progress||({paused:'Paused',completed:'Completed',manual:'Manual',event:'Listening',scheduled:'Scheduled'}[r.group]);
        const label=node('span',status,'wf-state');label.dataset.state=r.progress?'active':r.group;meta.append(label);
        if(r.due>0)meta.append(node('small','Next '+stamp(r.due)));
        const chevron=node('span','›','wf-chevron');chevron.setAttribute('aria-hidden','true');
        b.append(icon,name,meta,chevron);b.onclick=()=>openTask(r.id);li.append(b);return li;
      }));
      if(!rows.length){
        if(q)empty('No matching workflows','Try another name or a word from the instructions.','Clear search',()=>{el('search').value='';showList();el('search').focus();});
        else empty(el('filter').value==='scheduled'?'No scheduled tasks yet':'No workflows here',
          'Schedule a prompt to run with a local model.','＋ Create a task',()=>open(null,'prompt'));
      }
    }else{
      el('runs').replaceChildren(...runs.map(r=>{
        const li=node('li',null,'wf-receipt'),details=describeRun(r),name=r.title||names.get(r.workflow)||'Workflow';
        const copy=node('div',null,'wf-copy');copy.append(node('strong',name+' · '+details.title),node('small',details.detail));
        if(r.telegramReceipt)copy.title='Telegram message '+r.telegramReceipt;
        const time=node('time',stamp(r.finished));time.dateTime=new Date(r.finished*1000).toISOString();
        li.append(copy,time);
        if(r.hasAnswer){const b=node('button','View result');b.type='button';b.onclick=()=>openAnswer(r,name);li.append(b);}
        return li;
      }));
      if(!runs.length)empty(q?'No matching runs':el('history-filter').value==='archived'?'No archived runs':'No runs yet',
        q?'Try another search.':'Finished runs and delivery receipts appear here.');
    }
    if(prev && !sheet.open)Array.from(el('tasks').querySelectorAll('[data-row]')).find(b=>b.dataset.row===prev)?.focus({preventScroll:true});
  }
  function builtins(){
    const m=data.mail,t=data.triage;
    el('enabled').checked=!!m.enabled;el('away').checked=!!m.telegram;el('away').disabled=!m.enabled;
    el('interval').value=String(m.minutes);el('engine').value=m.engine||'gguf';el('index').checked=!!data.index;
    el('mail-state').textContent=m.status==='Watching · mail sync stale'?'Gmail index is offline · no fresh mail':m.status;
    el('run').disabled=!m.enabled||['Checking','Queued'].includes(m.status);
    set('source-age',Number.isFinite(m.indexUpdated)?'Index updated '+stamp(m.indexUpdated):'');
    if(data.orders)set('orders-state',data.orders.status+' · '+data.orders.count+' shipments');
    if(!t)return;
    el('triage-enabled').checked=!!t.enabled;el('triage-enabled').disabled=!t.connected;
    el('triage-run').disabled=!t.connected||['Queued','Checking'].includes(t.status);
    el('triage-connect').textContent=t.connected?'Reconnect Gmail':'Connect Gmail';el('triage-connect').disabled=t.status==='Waiting for Google consent';
    el('triage-interval').textContent=t.mode==='sort'?'Hourly':'Every 5 min';
    el('triage-folder').hidden=el('triage-macos').hidden=t.mode==='sort';
    el('triage-mode').value=t.mode;el('triage-reset').hidden=!t.status.includes('history expired');
    el('triage-state').textContent=[t.status,t.pending?t.pending+' queued':'',t.macStatus].filter(Boolean).join(' · ');
    el('triage-mode-detail').textContent={sort:'GLiDE sorts unread inbox mail hourly. Nemotron checks uncertain cases. Labels only, with no alerts or replies.',preview:'Records decisions only.',apply:'Unread inbox only. Labels mail, moves junk, and drafts recruiter replies.',send:'Unread inbox only. Labels mail, moves junk, and sends your saved recruiter reply and résumé.'}[t.mode];
  }
  function schedulePoll(){
    clearTimeout(timer);if(document.hidden||busy)return;
    const statuses=[data?.mail?.status,data?.triage?.status];
    const activeRun=statuses.some(s=>['Queued','Checking','Waiting for Google consent','Testing sample'].includes(s)) || data?.recipes?.some(r=>r.queued!=null);
    timer=setTimeout(()=>refresh(),activeRun?2000:15000);
  }
  async function refresh(){
    if(busy)return;
    if(view==='live')return live.refresh();
    const id=++fetchId;
    try{
      const state=await invoke('workflow_control',{action:'status',minutes:null});
      if(id!==fetchId)return;
      data=state;set('status','');showList();if(type==='builtin' && sheet.open)builtins();
      if(sheet.open && active?.record)el('run-recipe').disabled=state.recipes?.find(r=>r.id===active.record.id)?.queued!=null;
      if(pendingTarget!=null){const target=pendingTarget;pendingTarget=null;if(!openTask(target))set('status','This workflow no longer exists.');}
    }catch(e){if(id===fetchId)set('status','Could not refresh workflows. '+String(e));}
    finally{if(id===fetchId)schedulePoll();}
  }
  function open(task,mode){
    if(busy)return;
    if(!sheet.open)previousFocus=document.activeElement;
    generation++;active=task;type=mode;proposal=null;confirmDelete=false;forms.leave();notice('');
    const prompt=type==='prompt', builtin=type==='builtin', custom=!!task?.record;
    el('sheet-title').textContent=task?(builtin?task.name:prompt?'Edit scheduled task':'Edit tool workflow'):(prompt?'Schedule a task':'Create a tool workflow');
    el('task-type').hidden=!!task||type==='answer';
    el('type-prompt').setAttribute('aria-pressed',String(prompt));el('type-tool').setAttribute('aria-pressed',String(!prompt));
    el('prompt-form').hidden=!prompt;el('tool-panel').hidden=!(type==='tool'||builtin && ['mail','index'].includes(task.id));
    for(const id of Object.keys(builtinNames))el('settings-'+id).hidden=!(builtin && task.id===id);
    if(!el('tool-panel').hidden)forms.showTool(task?.record?.plan,task?.id);
    el('task-info').hidden=true;el('task-info').replaceChildren();
    if(prompt)forms.showPrompt(task?.record?.plan);
    if(builtin)builtins();
    el('save-task').hidden=!prompt;el('save-task').textContent=task?'Save changes':'Create task';
    el('run-recipe').hidden=!custom;el('run-recipe').disabled=custom && task.record.queued!=null;
    el('pause-task').hidden=!custom;el('pause-task').textContent=task?.enabled?'Pause':'Resume';
    el('remove').hidden=!custom;el('remove').textContent='Delete…';
    if(!sheet.open)sheet.showModal();
    sheet.querySelector('.wf-sheet-scroll').scrollTop=0;
    const focus=prompt?el('task-name'):type==='tool'?el('recipe-ask'):el('close');
    focus.focus({preventScroll:true});
  }
  function closeSheet(){sheet.close();}
  sheet.addEventListener('close',()=>{generation++;forms.leave();type='';active=null;proposal=null;previousFocus?.isConnected?previousFocus.focus({preventScroll:true}):el('new-task').focus();});
  sheet.addEventListener('cancel',e=>{if(busy)e.preventDefault();});
  async function action(fn){
    if(busy)return;busy=true;++fetchId;clearTimeout(timer);notice('');
    sheet.setAttribute('aria-busy','true');
    const controls=Array.from(sheet.querySelectorAll('button,input,textarea,select'),field=>[field,field.disabled]);
    for(const [field] of controls)field.disabled=true;
    for(const element of sheet.children)element.inert=true;
    try{await fn();}catch(e){notice(e?.message||String(e));}
    finally{
      for(const element of sheet.children)element.inert=false;
      for(const [field,wasDisabled] of controls)field.disabled=wasDisabled;
      if(sheet.open && type==='builtin' && data)builtins();
      sheet.removeAttribute('aria-busy');busy=false;await refresh();
    }
  }
  async function control(cmd,minutes=null){return invoke('workflow_control',{action:cmd,minutes});}
  const builtinCommand=(cmd,minutes)=>action(async()=>{data=await control(cmd,minutes);builtins();showList();});
  el('enabled').onchange=e=>builtinCommand(e.target.checked?'enable':'disable');
  el('away').onchange=e=>builtinCommand(e.target.checked?'away_on':'away_off');
  el('index').onchange=e=>builtinCommand(e.target.checked?'index_on':'index_off');
  el('interval').onchange=e=>builtinCommand('interval',Number(e.target.value));el('engine').onchange=e=>builtinCommand('engine_'+e.target.value);
  el('run').onclick=()=>builtinCommand('run');
  el('orders-open').onclick=()=>invoke('launcher_open_widget',{id:'orders'}).catch(e=>notice(String(e)));
  el('triage-enabled').onchange=e=>builtinCommand(e.target.checked?'triage_enable':'triage_disable');
  el('triage-mode').onchange=e=>builtinCommand('triage_'+e.target.value);
  for(const k of ['connect','run','sample','folder','macos','reset'])el('triage-'+k).onclick=()=>builtinCommand('triage_'+k);
  function save(plan){return api({op:'save',id:active?.record?.id??null,revision:active?.record?.revision||0,plan});}
  el('prompt-form').onsubmit=e=>{e.preventDefault();action(async()=>{await save(forms.promptPlan(active?!!active.enabled:true));closeSheet();});};
  el('recipe-editor').onsubmit=e=>{e.preventDefault();action(async()=>{
    proposal=null;el('proposal').hidden=true;notice('Drafting locally…');
    const target=type==='builtin'?active.id:'custom';
    const current=target==='mail'?data.mail:target==='index'?{enabled:data.index}:active?.record?.plan||{};
    proposal=await api({op:'draft',target,current,instruction:el('recipe-ask').value});forms.draft(proposal);
  });};
  el('discard-plan').onclick=()=>{proposal=null;el('proposal').hidden=true;notice('');};
  el('apply-plan').onclick=()=>action(async()=>{
    if(!proposal)return;
    if(type==='builtin')await control(proposal.action,proposal.action==='interval'?proposal.minutes:null);
    else await save(proposal);
    closeSheet();
  });
  el('run-recipe').onclick=()=>action(async()=>{await api({op:'run',id:active.record.id});closeSheet();});
  el('pause-task').onclick=()=>action(async()=>{await save({...active.record.plan,enabled:!active.enabled});closeSheet();});
  el('remove').onclick=()=>{
    if(!confirmDelete){confirmDelete=true;el('remove').textContent='Confirm delete';notice('Delete this workflow? Its run history stays available.');return;}
    action(async()=>{await api({op:'delete',id:active.record.id,revision:active.record.revision});closeSheet();});
  };
  async function openAnswer(run,name){
    open(null,'answer');const token=generation;el('sheet-title').textContent=name;notice('Loading result…');
    try{const answer=await api({op:'answer',id:run.id});if(token!==generation)return;
      const out=el('task-info');out.hidden=false;out.append(node('small',stamp(run.finished)),node('pre',answer));notice('');
    }catch(e){if(token===generation)notice(String(e));}
  }
  el('new-task').onclick=()=>view==='live'?live.create():open(null,'prompt');el('type-prompt').onclick=()=>open(null,'prompt');el('type-tool').onclick=()=>open(null,'tool');
  el('close').onclick=closeSheet;el('refresh').onclick=refresh;el('search').oninput=()=>showList();
  el('filter').onchange=el('history-filter').onchange=()=>showList();
  function switchView(next,target=null){
    clearTimeout(timer); ++fetchId;
    view=next; pendingTarget=target; listKey='';
    const voice=next==='live';
    el('search').value='';
    el('search').placeholder=voice?'Search Live workflows':next==='tasks'?'Search workflows':'Search run history';
    el('new-task').lastChild.textContent=voice?' New workflow':' New task';
    el('voice-library').hidden=!voice;
    for(const tab of ['live','tasks','history'])el(tab+'-tab').setAttribute('aria-pressed',String(tab===next));
    for(const id of ['filter','history-filter','tasks','runs','empty-state'])el(id).hidden=true;
    set('status','');
    if(!voice)showList(true);
    refresh();
  }
  const navigate=target=>target==='live'?switchView('live'):switchView('tasks',target);
  for(const tab of ['live','tasks','history'])el(tab+'-tab').onclick=()=>switchView(tab);
  window.__TAURI__.event?.listen('workflow-focus',({payload})=>{if(!sheet.open&&!el('voice-editor').open)navigate(String(payload));});
  window.__TAURI__.event?.listen('live-workflows-changed',()=>{if(view==='live')live.refresh();});
  document.addEventListener('visibilitychange',()=>{clearTimeout(timer);if(!document.hidden)refresh();});
  navigate(pendingTarget);
})();
