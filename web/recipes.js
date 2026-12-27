'use strict';
function workflowZoneLabel(zone) {
  try {
    return new Intl.DateTimeFormat('en',{timeZone:zone,timeZoneName:'shortGeneric'}).formatToParts(new Date())
      .find(p=>p.type==='timeZoneName').value;
  } catch { return zone.split('/').pop().replaceAll('_',' '); }
}
/* Both editors hand their plans to the same revision-checked workflow store. */
function workflowForms(api, notice) {
  const el = id => document.getElementById(id);
  const value = id => el(id).value;
  const localZone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  const dayNames = ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
  let zone = localZone, modelRequest = 0, modelList = null, registry = [];
  const weekdays = dayNames.map((name, i) => {
    const b = document.createElement('button');
    b.type = 'button'; b.textContent = name; b.dataset.day = String(i+1);
    b.setAttribute('aria-pressed','false');
    b.onclick = () => b.setAttribute('aria-pressed',String(b.getAttribute('aria-pressed') !== 'true'));
    el('weekdays').append(b);
    return b;
  });
  function repeatFields() {
    const repeat = value('repeat');
    for (const [id,show] of Object.entries({'date-row':repeat==='once','interval-row':repeat==='interval',
      'month-row':repeat==='monthly','weekday-row':repeat==='weekly','time-row':repeat!=='interval'})) {
      const row = el(id); row.hidden = !show;
      for (const field of row.querySelectorAll('input')) { field.disabled = !show; field.required = show; }
    }
  }
  function setModel(id,list) {
    const select = el('model');
    const options = [new Option('Whichever is loaded',''), ...list.map(m=>new Option(m.id+(m.loaded?' · loaded':''),m.id))];
    if (id && !list.some(m=>m.id===id)) options.push(new Option(id,id));
    select.replaceChildren(...options); select.value=id; el('load-row').hidden=!id;
  }
  function showPrompt(plan) {
    const version = ++modelRequest;
    el('prompt-form').reset();
    el('advanced').open = false;
    el('task-name').value=plan?.title||''; el('instructions').value=plan?.instructions||'';
    zone=plan?.zone||localZone;
    el('zone').textContent=workflowZoneLabel(zone);
    el('zone').title=zone;
    const s=plan?.schedule||{kind:'daily',time:'09:00'};
    el('repeat').value=s.kind; el('time').value=s.time||'09:00';
    const tomorrow=new Date(); tomorrow.setDate(tomorrow.getDate()+1);
    const localDate=[tomorrow.getFullYear(), String(tomorrow.getMonth()+1).padStart(2,'0'), String(tomorrow.getDate()).padStart(2,'0')].join('-');
    el('date').value=s.date||localDate; el('repeat-minutes').value=s.minutes||60; el('month-day').value=s.day||1;
    const days=s.days||[new Date().getDay()||7];
    weekdays.forEach((b,i)=>b.setAttribute('aria-pressed',String(days.includes(i+1))));
    repeatFields();
    el('effort').value=plan?.effort||'default'; el('notify').value=plan?.notify||'all';
    el('archive').checked=!!plan?.archive; el('web-search').checked=!!plan?.webSearch; el('load-model').checked=!!plan?.load;
    el('model-state').hidden=true;
    setModel(plan?.model||'',modelList||[]);
    api({op:'models'}).then(list=>{
      if (version!==modelRequest)return;
      modelList=list; setModel(value('model'),list);
      if(!list.some(r=>r.loaded)){
        el('model-state').textContent='No local chat model is loaded.';
        el('model-state').hidden=false;
      }
    }).catch(()=>{
      if (version!==modelRequest)return;
      el('model-state').textContent='Studio is unavailable. You can still save the schedule.';
      el('model-state').hidden=false;
    });
  }
  el('repeat').onchange=repeatFields;
  el('model').onchange=()=>{el('load-row').hidden=!value('model');};
  function promptPlan(enabled) {
    const kind=value('repeat'), schedule={kind};
    if(kind==='interval')schedule.minutes=Number(value('repeat-minutes'));
    else schedule.time=value('time');
    if(kind==='once')schedule.date=value('date');
    if(kind==='monthly')schedule.day=Number(value('month-day'));
    if(kind==='weekly'){
      schedule.days=weekdays.filter(b=>b.getAttribute('aria-pressed')==='true').map(b=>Number(b.dataset.day));
      if(!schedule.days.length)throw Error('Select at least one weekday.');
    }
    return {kind:'prompt', trigger:'schedule',title:value('task-name').trim(),instructions:value('instructions').trim(),
      schedule,zone,model:value('model'),effort:value('effort'),notify:value('notify'),archive:el('archive').checked,
      webSearch:el('web-search').checked,load:!!value('model') && el('load-model').checked,enabled};
  }
  function steps(p) {
    if(p.action) return [p.action==='interval'?'Every '+p.minutes+' minutes':({
      enable:'Enable heartbeat',disable:'Pause heartbeat',away_on:'Telegram when away',away_off:'Mac notifications only',
      index_on:'Enable index alerts',index_off:'Pause index alerts'}[p.action]||p.action)];
    const when={manual:'Manual',schedule:'Every '+p.minutes+' min',files_added:'Files added',index_finished:'Index finished'};
    const items=[when[p.trigger]];
    if(p.source==='files')items.push('Find '+p.query);
    if(p.tool)items.push((registry.find(t=>t.id===p.tool.id)?.title||p.tool.id)+' · '+Object.values(p.tool.args)[0]);
    items.push(p.message,p.enabled?'On':'Off');
    return items;
  }
  function nodes(id,values) {
    el(id).replaceChildren(...values.map(value=>{const n=document.createElement('span');n.textContent=value;return n;}));
  }
  function showTool(plan,target) {
    el('recipe-ask').value='';el('proposal').hidden=true;
    const builtins={mail:['Schedule','Read mail index','Classify','Notify'],index:['Index event','Notify']};
    nodes('current-nodes',plan?steps(plan):builtins[target]||[]);
    if(!registry.length)api({op:'tools'}).then(list=>{registry=list;el('recipe-ask').title=list.map(t=>t.title).join(', ');}).catch(()=>{});
  }
  function draft(plan) {nodes('new-nodes',steps(plan));el('proposal').hidden=false;notice('Review the steps before applying.');}
  return {showPrompt,promptPlan,showTool,draft,leave:()=>{modelRequest++;}};
}
