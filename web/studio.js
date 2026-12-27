'use strict';
(() => {
  const el = id => document.getElementById(id);
  const call = (op, args = {}) => window.__TAURI__.core.invoke('studio_train_request', {request:{op, ...args}});
  const node = (tag, value, cls) => {
    const n = document.createElement(tag);
    if (value != null) n.textContent = value;
    if (cls) n.className = cls;
    return n;
  };
  function button(text, fn, cls) {
    const b = node('button', text, cls); b.type = 'button'; b.onclick = fn; return b;
  }
  function uuid() {
    // WKWebView can omit randomUUID on a custom app scheme.
    if (crypto.randomUUID) return crypto.randomUUID();
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    const hex = Array.from(bytes, b=>b.toString(16).padStart(2,'0')).join('');
    return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
  }
  function message(text = '', error = false) {
    el('notice').textContent = text; el('notice').hidden = !text; el('notice').classList.toggle('error', error);
  }
  const option = (value, text) => new Option(text,value);
  const value = id => el(id).value;
  let page = 'configure', revision = 0, catalog, locked = false, timer, historyKey, runId;
  let library, ref, graph, doc, recipeJob, sampleRows, draftId, startId, pendingRun;
  let latestRequest = 0, schemaKey = '', schema, schemaVersion = 0;
  const activeJob = j => j && !['completed','cancelled','error','failed'].includes(j.status);
  function lock(on) {
    locked = on;
    for (const id of ['upload-data','pick-document','save-recipe','check','preview','full','back-recipes','refresh']) el(id).disabled = on;
    for (const n of document.querySelectorAll('[data-page], #gallery button')) n.disabled = on;
    preview();
  }
  async function act(fn, pending) {
    if (locked) return;
    ++revision; clearTimeout(timer); lock(true); message(pending);
    try { await fn(); } catch (e) { message(String(e), true); }
    finally { lock(false); schedule(); }
  }
  function navigation(next) {
    ++revision; clearTimeout(timer); page = next;
    for (const id of ['configure','recipes','runs']) el(id).hidden = id !== next;
    document.querySelectorAll('[data-page]').forEach(b => b.setAttribute('aria-pressed',String(b.dataset.page === next)));
    el('engine-jobs').hidden = next !== 'runs' || !el('quick').open;
    document.dispatchEvent(new Event('engine-view'));
  }
  function navigate(next) { navigation(next); message(); refresh(); }
  function drawModels() {
    const rows = (catalog?.models || []).filter(m => m.kind === 'language');
    const old = value('base');
    el('base').replaceChildren(...rows.map(m => option(m.id, m.name)));
    if (rows.some(r => r.id === old)) el('base').value = old;
    if (!rows.length) el('base').add(option('', 'No trainable model on device'));
    preview();
  }
  function drawSets(rows, selected = value('dataset-choice')) {
    catalog.datasets = rows;
    const list = el('dataset-choice');
    list.replaceChildren(option('', 'Choose a dataset…'), ...rows.map(r => option(r.id, r.label + (r.source === 'recipe' ? ' · recipe' : ''))));
    if (rows.some(r => r.id === selected)) list.value = selected;
    preview();
  }
  function spec() {
    const local = value('source') === 'local';
    return {model:value('base'), method:value('method'), source:value('source'), dataset:local ? value('dataset-choice') : value('hub-id').trim(),
      userColumn:value('user-column'), answerColumn:value('answer-column'),
      subset:value('subset').trim(), split:value('split').trim(), name:value('run-name').trim(), length:value('length'),
      ...Object.fromEntries(['count','batch','accumulation','context','rank','rate'].map(id => [id,Number(value(id))]))};
  }
  async function inspect() {
    const s = spec(), key = JSON.stringify([s.source,s.dataset,s.subset,s.split]);
    if (key === schemaKey) return;
    schemaKey = key; const serial = ++schemaVersion; schema = null;
    el('mapping').hidden = true; el('format-info').textContent = s.dataset ? 'Checking dataset in Studio…' : ''; preview();
    if (!s.dataset) return;
    try {
      const result = await call('inspect',{spec:s});
      if (serial !== schemaVersion) return;
      schema = result;
      el('format-info').textContent = [result.hint,result.rows!=null ? result.rows+' rows' : null].filter(Boolean).join(' · ');
      if (!result.ready && result.columns.length >= 2) {
        for(const id of ['user-column','answer-column']) el(id).replaceChildren(option('', 'Choose a column…'),...result.columns.map(c=>option(c,c)));
        el('mapping').hidden = false;
      }
    } catch(e) { if (serial === schemaVersion) { schemaKey=''; el('format-info').textContent=String(e); } }
    finally { if (serial === schemaVersion) preview(); }
  }
  function preview() {
    const s = spec(), m = catalog?.models.find(m => m.id === s.model), local = s.source === 'local';
    el('local-field').hidden = el('local-actions').hidden = !local;
    el('hub-field').hidden = el('hub-options').hidden = local;
    el('dataset-choice').required = local; el('hub-id').required = !local;
    el('count-label').firstElementChild.textContent = s.length === 'steps' ? 'Steps' : 'Epochs';
    el('count').max = s.length === 'steps' ? 10000 : 100;
    el('method').options[1].disabled = !m?.full;
    el('method').options[1].title = m?.full ? '' : 'Full tuning needs unquantized weights.';
    if (!m?.full && s.method === 'full') el('method').value = s.method = 'lora';
    el('rank-field').hidden = s.method === 'full';
    el('preview-name').textContent = m?.name || 'Choose a base model';
    const chosen = catalog?.datasets.find(r => r.id === s.dataset);
    el('preview-set').textContent = local ? (chosen?.label || 'Choose a Studio dataset') : s.dataset || 'Enter a Hugging Face dataset';
    const rows = [['Method',s.method==='full'?'Full fine-tune':'LoRA · rank '+s.rank],['Length',s.count+' '+s.length],
      ['Effective batch',s.batch*s.accumulation],['Learning rate',s.rate]];
    if (chosen?.rows != null && local) rows.push(['Dataset rows',chosen.rows]);

    el('preview-details').replaceChildren(...rows.flatMap(([k,v]) => [node('dt',k),node('dd',v)]));
    const mapped = !el('mapping').hidden && s.userColumn && s.answerColumn && s.userColumn !== s.answerColumn;
    const checked = schemaKey === JSON.stringify([s.source,s.dataset,s.subset,s.split]) && (schema?.ready || mapped);
    el('start').disabled = locked || !m || !checked || !el('train-form').checkValidity();
  }
  async function loadCatalog(token) {
    const data = await call('catalog'); if (token !== revision) return;
    catalog = data;
    el('hardware').textContent = ['Unsloth Studio',data.backend?.toUpperCase(),data.memory ? data.memory+' GiB' : null].filter(Boolean).join(' · ');
    drawModels(); drawSets(data.datasets); await inspect();
  }
  function cards(id, rows, type) {
    const nodes = rows.map((r,i) => {
      const b = button('', () => openRecipe({type,id:r.id}), 'recipe-tile');
      b.dataset.tint = String(i%4); b.append(node('i',type === 'saved' ? '▤' : ['◇','▧','⊙','⌘'][i%4]),node('strong',r.name));
      if (r.description) b.append(node('small',r.description));
      return b;
    });
    el(id).replaceChildren(...(nodes.length ? nodes : [node('p',type === 'saved' ? 'No saved recipes yet.' : 'Studio’s learning recipes are unavailable.', 'detail')]));
  }
  function showLibrary() { ref = null; graph = null; doc = null; el('editor').hidden = true; el('gallery').hidden = false; }
  async function openRecipe(next) {
    const version = ++revision;
    message('Reading recipe…');
    try {
      const data = await call('recipe',{ref:next}); if (page !== 'recipes' || version !== revision) return;
      ref = next; graph = data; doc = null; draftId = uuid();
      el('gallery').hidden = true; el('editor').hidden = false;
      el('recipe-name').value = data.name; el('recipe-rows').value = data.rows;
      el('seed-row').hidden = !data.seed; el('pick-document').hidden = data.seed !== 'unstructured';
      el('seed-name').textContent = data.file || ({unstructured:'Source document',hf:'Hugging Face seed dataset'}[data.seed] || data.seed || '');
      el('recipe-source-row').hidden = !['hf','github_repo'].includes(data.seed);
      el('recipe-source').value = data.seedValue || '';
      const past=el('past-builds'); past.hidden=!data.runs?.length;
      past.replaceChildren(node('h3','Recent recipe runs'),...(data.runs||[]).map(r=>node('p',r.kind+' · '+r.status+' · '+r.rows+' rows','detail')));
      el('provider-row').hidden = !data.providers.length;
      const models = data.localModels || [];
      el('recipe-model').replaceChildren(option('',data.configured ? 'Saved configuration · '+data.providers.join(', ') : 'Choose a local model…'),...models.map(m => option(m,m)));
      if (!data.configured && models.length) el('recipe-model').value = models.find(m=>/(?:^|[-_/])4b(?:[-_:]|$)/i.test(m)) || models[0];
      const outputs = data.blocks.filter(c=>c.output).map(c=>node('code',c.name));
      el('output-columns').hidden=!outputs.length;
      el('output-columns').replaceChildren(node('span','Output columns','detail'),...outputs);
      const blocks = data.blocks.map(c => {
        const d=node('details', null,'block'); const title=node('summary'); title.append(node('strong',c.name),node('small',c.kind)); d.append(title);
        const upstream=data.edges.filter(e=>e.target===c.name).map(e=>e.source);
        if (upstream.length) d.append(node('small','Inputs · '+upstream.join(', '),'detail'));
        if (c.field) {
          const label=node('label',c.field === 'expr' ? 'Expression' : 'Prompt');
          const input=node('textarea'); input.value=c.text; input.dataset.block=c.name; input.rows=3; input.maxLength=24000; label.append(input); d.append(label);
        } else d.append(node('small',c.output?'Included in output':'Intermediate column','detail'));
        return d;
      });
      el('blocks').replaceChildren(...blocks); drawRecipeJob(); message();
      schedule();
    } catch(e) { if (version === revision) message(String(e),true); }
  }
  function recipeArgs(action) {
    const edits = {};
    for (const input of el('blocks').querySelectorAll('textarea')) {
      if (input.value !== graph.blocks.find(c => c.name === input.dataset.block).text) edits[input.dataset.block] = input.value;
    }
    return {ref, action, name:value('recipe-name'), rows:Number(value('recipe-rows')), edits, version:graph.version,
            seedValue:el('recipe-source-row').hidden || value('recipe-source')===graph.seedValue ? null : value('recipe-source'),
            document:doc, localModel:value('recipe-model'), newId:draftId};
  }
  function runRecipe(action) {
    act(async()=>{
      const r = await call('apply',recipeArgs(action));
      if (action === 'save') {
        ref = {type:'saved',id:r.id}; graph.version = r.version; library=null;
        graph.name=value('recipe-name'); graph.seedValue=value('recipe-source');
        for(const input of el('blocks').querySelectorAll('textarea'))graph.blocks.find(c=>c.name===input.dataset.block).text=input.value;
        message('Saved in Unsloth Studio.');
      } else if (action === 'check') message('Studio validated this recipe.');
      else {
        sampleRows=null; recipeJob={job_id:r.id,status:'starting',execution_type:action};
        localStorage.setItem('selflayer-recipe-run',JSON.stringify({id:r.id,recipe:r.recipeId,ref:ref.id}));
        drawRecipeJob(); message(r.warning || '');
        await readRecipeJob(revision);
      }
    }, {save:'Saving in Studio…',check:'Checking recipe…',preview:'Preparing preview…',full:'Starting dataset build…'}[action]);
  }
  function drawRecipeJob() {
    const out=el('recipe-result'), j=recipeJob; out.replaceChildren();
    let tracked; try { tracked=JSON.parse(localStorage.getItem('selflayer-recipe-run')); } catch {}
    const belongs = !ref || (j?.job_id===tracked?.id && [tracked?.ref,tracked?.recipe].includes(ref.id)) || graph?.runs?.some(r=>r.jobId===j?.job_id);
    out.hidden=!j || !belongs;
    if (out.hidden) return;
    const header=node('header'); header.append(node('h2',j.execution_type === 'preview' ? 'Recipe preview' : 'Dataset build'),node('small',j.status,'train-caption')); out.append(header);
    if (j.error) out.append(node('p',j.error,'error'));
    if (activeJob(j)) {
      const p=node('progress'); p.max=100; if(j.progress?.percent > 0)p.value=j.progress.percent;
      p.setAttribute('aria-label','Recipe progress'); out.append(p,node('small',j.stage || 'Running in Studio','detail'),
        button('Cancel',()=>act(async()=>{await call('cancelrecipe',{id:j.job_id});message('Cancelling recipe…');await readRecipeJob(revision);},'Cancelling…')));
    } else if (j.status === 'completed') {
      if (sampleRows) {
        for (const row of sampleRows) { const s=node('details',null,'block'); s.open=true;
          s.append(node('summary',Object.keys(row).join(' · ')),node('pre',Object.values(row).join('\n'))); out.append(s); }
      } else out.append(button('View sample rows',()=>act(async()=>{await readRecipeJob(revision,true);message();},'Reading sample…')));
      if (j.dataset) out.append(button('Use for training →',()=>act(async()=>{
        navigation('configure'); await loadCatalog(revision); el('source').value='local'; el('dataset-choice').value=j.dataset; startId=null; await inspect(); message();
      },'Opening dataset…'),'train-primary'));
    }
  }
  async function readRecipeJob(token,samples=false) {
    const args=recipeJob?.job_id ? {id:recipeJob.job_id} : {};
    let tracked; try { tracked=JSON.parse(localStorage.getItem('selflayer-recipe-run')); } catch {}
    let r;
    try { r=await call('recipejob',{...args,samples,recipeId:args.id && args.id===tracked?.id ? tracked.recipe : null}); }
    catch(e) {
      if (!args.id || !String(e).includes('Studio 404')) throw e;
      r=await call('recipejob',{samples:false}); sampleRows=null;
    }
    if(token!==revision)return;
    recipeJob=r.job;
    if(samples)sampleRows=r.job?.samples;
    if (!args.id && r.job?.job_id === tracked?.id && tracked?.recipe && !activeJob(r.job)) {
      await call('recipejob',{id:r.job.job_id,recipeId:tracked.recipe});
    }
    drawRecipeJob();
  }
  function current(j) {
    const out=el('current-run');out.replaceChildren(node('h2','Current run'));if (pendingRun && (j.id===pendingRun.id && (j.active || ['completed','error','stopped'].includes(j.phase)) || Date.now()>pendingRun.until)) pendingRun=null;
    runId=j.active ? j.id : pendingRun?.id;
    if (pendingRun && !j.active) {out.append(node('p','Studio accepted the run. Waiting for the trainer…','detail'));return;}
    if (!runId) {out.append(node('p',j.phase==='error' ? j.message : 'No training in progress.','detail'));return;}
    const bar=node('progress'); bar.setAttribute('aria-label','Training progress');
    if(j.total>0 && j.step!=null){bar.max=j.total;bar.value=j.step;}
    out.append(node('strong',j.phase.replaceAll('_',' ')),node('p',j.message,'detail'),bar,
      node('small',[j.step!=null?'Step '+j.step:null,j.loss!=null?'Loss '+Number(j.loss).toFixed(3):null].filter(Boolean).join(' · '),'detail'),
      button('Stop & save',()=>act(async()=>{await call('stop',{id:j.id});message('Studio is stopping this run.');},'Stopping…')));
  }
  function drawHistory(r) {
    const key=JSON.stringify(r); if(key===historyKey)return;
    historyKey=key; el('history-count').textContent=r.runs.length<r.total?r.runs.length+' of '+r.total:String(r.total);
    const list=r.runs.map(j=>{
      const d=node('details',null,'block history-item'), title=node('summary');
      title.append(node('strong', j.project_name || j.display_name || j.model_name?.split('/').pop()),node('small',j.status));d.append(title);
      const facts=[['Model',j.model_name],['Dataset',j.dataset_name],['Steps',j.final_step],['Final loss',j.final_loss!=null?Number(j.final_loss).toFixed(4):null],
        ['Duration',j.duration_seconds!=null?Math.round(j.duration_seconds)+' s':null],['Output',j.artifacts_available?'Available in Studio':null],['Error',j.error_message]];
      const dl=node('dl');dl.append(...facts.filter(([,v])=>v!=null).flatMap(([k,v])=>[node('dt',k),node('dd',v)]));d.append(dl);return d;
    });
    el('history').replaceChildren(...(list.length?list:[node('p','Completed runs appear here.','detail')]));
  }
  function schedule() {
    clearTimeout(timer);
    if (document.hidden || locked) return;
    if ((page==='runs' && runId) || (page==='recipes' && activeJob(recipeJob))) timer=setTimeout(()=>refresh(true),2000);
  }
  async function refresh(poll=false) {
    const token=revision, request=++latestRequest;
    try {
      if(page==='configure')await loadCatalog(token);
      else if(page==='recipes'){
        if (!ref && (!poll || !library)) {
          const data=await call('recipes'); if(token!==revision||request!==latestRequest)return;
          library=data; cards('saved',data.saved,'saved'); cards('templates',data.templates,'template');
        }
        await readRecipeJob(token);
      }else{
        const wasRunning=Boolean(runId);
        const state=await call('current');if(token!==revision||request!==latestRequest)return;current(state);
        if (!poll || (wasRunning && !runId)) {
          const r=await call('history');if(token!==revision||request!==latestRequest)return;drawHistory(r);
        }
      }
    }catch(e){if(token===revision)message(String(e),true);}
    finally{if(token===revision && request===latestRequest)schedule();}
  }
  for (const b of document.querySelectorAll('[data-page]')) b.onclick=()=>navigate(b.dataset.page);
  el('refresh').onclick=()=>{++revision;schemaKey='';if(page==='recipes'){recipeJob=null;sampleRows=null;}message();refresh();};

  el('train-form').oninput=()=>{startId=null;preview();};
  el('train-form').onchange=e=>{startId=null;preview();if(['source','dataset-choice','hub-id','subset','split'].includes(e.target.id))inspect();};
  el('train-form').onsubmit=e=>{
    e.preventDefault();if(el('start').disabled)return;
    act(async()=>{
      startId ||= uuid();
      let r;
      try { r=await call('start',{spec:{...spec(),requestId:startId}}); }
      catch(e) { if(!String(e).toLowerCase().includes('unavailable'))startId=null; throw e; }
      startId=null;
      runId=r.id; pendingRun={id:r.id,until:Date.now()+30000}; navigation('runs');message('Run accepted by Studio.');await refresh();
    },'Submitting run to Studio…');
  };
  el('upload-data').onclick=()=>act(async()=>{
    const r=await call('upload'); if(!r){message();return;} if(!catalog)await loadCatalog(revision);const d=await call('datasets');drawSets(d.datasets,r.id);await inspect();startId=null;message('Dataset imported into Studio.');
  },'Choose a dataset…');
  el('from-recipes').onclick=()=>navigate('recipes');
  el('pick-document').onclick=()=>act(async()=>{const r=await call('document'); if(r){doc=r;el('seed-name').textContent=r.name;}message();},'Choose a source document…');
  el('back-recipes').onclick=()=>{showLibrary();navigate('recipes');};
  for (const id of ['check','preview','full']) el(id).onclick=()=>runRecipe(id);
  el('save-recipe').onclick=()=>runRecipe('save');
  el('open-studio').onclick=()=>window.__TAURI__.core.invoke('studio_open').catch(e=>message(String(e),true));
  el('quick').ontoggle=()=>{el('engine-jobs').hidden=page!=='runs'||!el('quick').open;document.dispatchEvent(new Event('engine-view'));};
  el('decision-form').onsubmit=async e=>{
    e.preventDefault();const b=e.target.querySelector('button');b.disabled=true;el('prediction').textContent='Classifying…';
    try{const r=await window.__TAURI__.core.invoke('engine_request',{request:{op:'decision',text:value('utterance')}});
      el('prediction').textContent=r.choice+' · '+Math.round(r.probabilities[r.choice]*100)+'%';
    }catch(error){el('prediction').textContent=String(error);}finally{b.disabled=false;}
  };
  document.addEventListener('visibilitychange',()=>{if(document.hidden)clearTimeout(timer);else if(!locked)refresh();});
  refresh();
})();
