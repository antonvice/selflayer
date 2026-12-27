'use strict';
(() => {
  const view = document.getElementById('engine-jobs');
  const el = name => document.getElementById('ej-' + name);
  const call = request => window.__TAURI__.core.invoke('engine_request', {request});
  const training = view.dataset.scope === 'train';
  const runsOnly = view.dataset.scope === 'media-runs';
  const kind = () => training ? 'llm' : el('kind')?.value;
  const names = {image:'Image', video:'Video', music:'Music', llm:'LoRA'};

  let catalog, jobs = [], selected = 0, timer, version = 0, busy = false, listKey = '';
  const visible = () => !document.hidden && !view.hidden && (!runsOnly || (view.open && !view.closest('section[hidden]')));
  const pending = state => ['queued','training','stopping'].includes(state);
  const status = text => { el('status').textContent = text; };
  const node = (tag,text) => { const n=document.createElement(tag); n.textContent=text; return n; };
  function controls() {
    if(runsOnly)return;
    const task = kind();
    el('submit').disabled = busy || !catalog || Boolean(catalog.reasons[task]);
    if (!training) {
      el('size-field').hidden = task === 'music';
      el('frames-field').hidden = task !== 'video';
      el('seconds-field').hidden = el('lyrics-field').hidden = task !== 'music';
      el('prompt').placeholder = {image:'Describe an image…',video:'Describe a scene and its motion…',music:'Describe the music…'}[task];
      el('engine').textContent = catalog?.models?.[task] || 'Unsloth Studio';
      el('lyrics').required=task==='music';
      el('install').hidden = !catalog || !['image','video'].includes(task) || !catalog.reasons[task];
      el('install').disabled = busy;
    }
  }
  function button(text, title, fn, key) {
    const b = node('button',text);
    b.type = 'button'; b.title = title; b.disabled = busy; b.dataset.action = key;
    b.onclick = fn;
    return b;
  }
  function metrics(job) {
    if (job.error) return job.error;
    const r=job.result;
    if (job.state === 'ready' && r) {
      const format = {image:r.width+' × '+r.height+' PNG', video:r.seconds ? r.seconds.toFixed(1)+' s MP4' : 'MP4',
        music:(r.sampleRate/1000)+' kHz · '+r.seconds?.toFixed(1)+' s',
        llm:r.train+' train · '+r.valid+' held out'+(Number.isFinite(r.validationLoss)?' · loss '+r.baselineLoss.toFixed(2)+' → '+r.validationLoss.toFixed(2):'')};
      return format[job.kind]+' · '+r.elapsed.toFixed(1)+' s to run';
    }
    if (job.state === 'training') return job.stage || 'Starting locally…';
    return job.model;
  }
  function showJobs() {
    const key = JSON.stringify([jobs,busy]);
    if (key === listKey) return;
    listKey = key;
    const focused = document.activeElement?.dataset.action;
    const rows = jobs.map(job => {
      const row = document.createElement('li'), info=document.createElement('div');
      info.className='item';
      const desc=node('span',metrics(job)); desc.className='detail';
      info.append(node('strong',names[job.kind]+' #'+job.id+' · '+(job.state==='training'?'running':job.state)),desc);
      if (job.summary) {const summary=node('span',job.summary); summary.className='ej-summary'; info.prepend(summary);}
      if (job.state==='training') {
        const p=document.createElement('progress'); p.max=job.steps;
        if(job.step>0)p.value=job.step;
        p.setAttribute('aria-label',job.stage || 'Working locally'); info.append(p);
      }
      row.append(info);
      const action = (label,title,fn) => row.append(button(label,title,fn,job.id+'-'+label));
      if (job.state==='ready') {
        action(training?'Try':'Preview',training?'Try this saved adapter':'Preview this output',()=>preview(job));
        action('Finder','Reveal the saved output in Finder',()=>mutate({op:'reveal',id:job.id}));
      } else if (['queued','training'].includes(job.state)) {
        action('Cancel','Stop this job',()=>mutate({op:'cancel',id:job.id}));
      } else if (['cancelled','failed','interrupted'].includes(job.state)) {
        action('Retry','Start again using the original settings and data',()=>mutate({op:'restart',id:job.id}));
      }
      return row;
    });
    el('list').replaceChildren(...rows);
    if(focused) [...el('list').querySelectorAll('button')].find(b=>b.dataset.action===focused)?.focus({preventScroll:true});
  }
  function schedule() {
    clearTimeout(timer);
    if(visible() && !busy && jobs.some(j=>pending(j.state))) timer=setTimeout(()=>refresh(false),1600);
  }
  async function refresh(withCatalog) {
    clearTimeout(timer);
    if(!visible() || busy)return;
    const token=++version;
    try {
      const [state,available]=await Promise.all([call({op:'status'}),!runsOnly && (withCatalog || !catalog) ? call({op:'catalog'}) : null]);
      if(token!==version || !visible())return;
      jobs=state.jobs;
      if(available) {
        catalog=available;
        if(training) {
          const old=el('model').value;
          el('model').replaceChildren(...available.llms.map(m=>new Option(m.name,m.id)));
          if(available.llms.some(m=>m.id===old))el('model').value=old;
        }
      }
      controls(); showJobs(); status(runsOnly ? (jobs.length ? '' : 'No media runs yet.') : catalog.reasons[kind()] || '');
    } catch(e) { if(token===version)status(String(e)); }
    finally { if(token===version)schedule(); }
  }
  async function mutate(request) {
    if(busy)return;
    ++version; clearTimeout(timer); busy=true; controls(); showJobs();
    const answer=el('answer');
    const note=request.op==='try'?'Running adapter…':request.op==='enqueue'?'Preparing job…':'';
    status(note);
    try {
      const result=await call(request);
      if(result?.jobs)jobs=result.jobs;
      if(request.op==='try' && answer?.isConnected && result)answer.textContent=result.text;
      status('');
    } catch(e){status(String(e));}
    finally{busy=false;controls();showJobs();schedule();}
  }
  async function preview(job) {
    const panel=el('preview'), token=++selected;
    const close=button('Close','Close preview',()=>{++selected;panel.replaceChildren();},'close-preview');
    const header=node('header',''); header.append(node('strong',names[job.kind]+' #'+job.id),close);
    panel.replaceChildren(header);
    if(training) {
      const form=node('form',''), input=document.createElement('input');
      input.placeholder='Ask this adapter…';input.required=true;input.maxLength=4000;input.setAttribute('aria-label','Adapter prompt');
      const run=node('button','Ask');run.type='submit';
      const out=node('output','');out.id='ej-answer';
      form.append(input,run);
      form.onsubmit=e=>{e.preventDefault();mutate({op:'try',id:job.id,text:input.value.trim()});};
      panel.append(form,out);input.focus();
    } else {
      try {
        const result=await call({op:'preview',id:job.id});
        if(token!==selected)return;
        const media=document.createElement({image:'img',video:'video',music:'audio'}[job.kind]);
        if(job.kind==='image')media.alt=job.summary || 'Generated image';
        else {media.controls=true;media.preload='metadata';}
        media.src=result.url;panel.append(media);
      } catch(e){if(token===selected)status(String(e));}
    }
    if(token===selected)panel.scrollIntoView({block:'nearest'});
  }
  if(!runsOnly)el('form').onsubmit=e=>{
    e.preventDefault();
    const task=kind(); let spec, pick=false;
    if(training){
      spec={kind:task,model:el('model').value,steps:Number(el('steps').value),rank:Number(el('rank').value)};
      pick=el('data').value==='file';
    } else {
      spec={kind:task,prompt:el('prompt').value,seed:el('seed').value===''?null:Number(el('seed').value)};
      if(task==='music'){spec.seconds=Number(el('seconds').value);spec.lyrics=el('lyrics').value;}
      else {spec.size=Number(el('size').value);if(task==='video')spec.seconds=Number(el('frames').value);}
    }
    mutate({op:'enqueue',spec,import:pick});
  };
  if(!training && !runsOnly)el('kind').onchange=()=>{
    const task=kind(); el('size').value='512';controls();status(catalog?.reasons[task] || '');
  };
  if(!training && !runsOnly)el('install').onclick=()=>window.__TAURI__.core.invoke('studio_open').catch(e=>status(String(e)));
  function changed(){++version;clearTimeout(timer);if(visible())refresh(true);}
  if(runsOnly)view.addEventListener('toggle',changed);
  document.addEventListener('engine-view',changed);
  document.addEventListener('visibilitychange',changed);
  controls();
})();
