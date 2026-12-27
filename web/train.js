'use strict';
const byId = id => document.getElementById(id);
const pending = state => ['queued', 'training', 'verifying', 'stopping'].includes(state);
const invoke = request => window.__TAURI__.core.invoke('train_request', {request});
let snapshot, timer, changing = false, generation = 0, rowsKey = '', choice = '', recipeKey = '';

function action(text, title, request) {
  const button = document.createElement('button');
  button.textContent = text;
  button.title = title;
  button.dataset.key = request.op + '-' + request.id;
  button.onclick = () => change(request);
  return button;
}

function drawJob(job, selected, dictating) {
  const row = document.createElement('li'), body = document.createElement('div');
  body.className = 'item';
  const heading = document.createElement('strong'), detail = document.createElement('span');
  const state = dictating && ['training', 'verifying'].includes(job.state) ? 'Yielding to dictation' : job.state;
  heading.textContent = 'Run ' + job.id + ' · ' + state;
  detail.className = 'detail';
  detail.textContent = [job.recipe_name,job.steps+' steps','rank '+job.rank].filter(Boolean).join(' · ');
  if (job.baseline && job.evaluation) {
    const b = job.baseline, e = job.evaluation;
    detail.textContent += ' · held out ' + b.correct + '/' + b.total + ' → ' + e.correct + '/' + e.total;
    detail.title = Object.entries(e.by_intent).map(([key, v]) => key + ' ' + v.correct + '/' + v.total).join(' · ');
  }
  if (job.error) detail.textContent = job.error;
  body.append(heading, detail);
  if (job.state === 'training') {
    const progress = document.createElement('progress');
    progress.max = job.steps; progress.value = job.step;
    progress.setAttribute('aria-label', 'Run ' + job.id + ' training steps');
    body.append(progress);
  }
  row.append(body);
  if (job.state === 'ready' && job.id !== selected) row.append(action('Try adapter', 'Use this adapter for test utterances', {op:'select', id:job.id}));
  if (job.id === selected) {
    const tag = document.createElement('span'); tag.className = 'state'; tag.textContent = 'In use'; row.append(tag);
  }
  if (pending(job.state) && job.state !== 'stopping') row.append(action('Cancel', 'Stop this run and keep its last checkpoint', {op:'cancel', id:job.id}));
  if (['failed','cancelled','interrupted'].includes(job.state)) row.append(action('Resume', 'Continue from the last complete checkpoint, or start again if none exists', {op:'resume', id:job.id}));
  return row;
}

function render(data) {
  snapshot = data;
  const recipes=data.recipes || [];
  const selected=recipes.find(r=>r.id===choice) || recipes[0];
  choice=selected?.id || '';
  const options=JSON.stringify(recipes);
  if(recipeKey!==options){
    byId('recipes').replaceChildren(...recipes.map(r=>new Option(r.name,r.id)));
    recipeKey=options;
  }
  byId('recipes').value=choice;
  byId('recipe').textContent = selected?.name || data.recipe;
  byId('engine').textContent = data.available ? 'Local MLX' : 'Setup required';
  byId('engine').title = data.repo + ' · ' + data.revision;
  byId('dataset').textContent = data.available
    ? 'Laya · ' + (selected?.train ?? data.train) + ' training examples · ' + (selected?.test ?? data.test) + ' held out'
    : 'Install the multilingual Laya weights and local MLX environment.';
  byId('queue').disabled = !data.available || changing;
  const active = data.jobs.some(j => pending(j.state));
  byId('predict').disabled = !data.available || active || changing;
  byId('empty').hidden = data.jobs.length > 0;
  byId('selected').textContent = data.selected == null ? 'Base model' : 'Adapter from run ' + data.selected;
  byId('base').hidden = data.selected == null;
  const key = JSON.stringify([data.jobs, data.selected, data.dictating]);
  if (key !== rowsKey) {
    const focus = document.activeElement?.dataset.key;
    byId('jobs').replaceChildren(...data.jobs.map(j => drawJob(j, data.selected, data.dictating)));
    if (focus) [...byId('jobs').querySelectorAll('button')].find(b => b.dataset.key === focus)?.focus();
    rowsKey = key;
  }
  clearTimeout(timer);
  if (active && !document.hidden && !changing) timer = setTimeout(refresh, 1500);
}

async function refresh() {
  if (changing || document.hidden || byId('decision-view').hidden) return;
  const id = ++generation;
  try {
    const data = await invoke({op:'status'});
    if (id === generation) { byId('status').textContent = ''; render(data); }
  } catch (e) {
    if (id === generation) { byId('status').textContent = String(e); if (!document.hidden) timer = setTimeout(refresh, 5000); }
  }
}

async function change(request) {
  if (changing) return;
  changing = true; ++generation; clearTimeout(timer);
  byId('status').textContent = '';
  byId('queue').disabled = true; byId('predict').disabled = true;
  try {
    if (request.op === 'predict') {
      byId('prediction').textContent = 'Classifying…';
      const answer = await invoke(request);
      byId('prediction').textContent = answer.intent + ' · ' + Math.round(answer.probabilities[answer.intent] * 100) + '%';
    } else {
      snapshot = await invoke(request);
      if(request.op==='import')choice=request.data.id;
      if (request.op === 'select') byId('prediction').textContent = '';
    }
  } catch (e) {
    byId('status').textContent = String(e);
    if (request.op === 'predict') byId('prediction').textContent = '';
  } finally {
    changing = false;
    if (snapshot) render(snapshot);
  }
}
byId('recipes').onchange=()=>{choice=byId('recipes').value;byId('prediction').textContent='';if(snapshot)render(snapshot);};
byId('config').onsubmit = e => { e.preventDefault(); change({op:'enqueue',steps:Number(byId('steps').value),rank:Number(byId('rank').value),recipe:choice || null}); };
byId('try-form').onsubmit = e => { e.preventDefault(); change({op:'predict',text:byId('utterance').value.trim(),recipe:choice || null}); };
byId('import').onclick=()=>{if(!changing)byId('recipe-file').click();};
byId('recipe-file').onchange=async e=>{
  const file=e.target.files[0];e.target.value='';
  if(!file)return;
  try{
    if(file.size>256*1024)throw new Error('Choose a recipe under 256 KiB.');
    await change({op:'import',data:JSON.parse(await file.text())});
  }catch(err){byId('status').textContent=String(err);}
};
byId('template').onclick=async()=>{
  try{const recipe=await invoke({op:'template'});await navigator.clipboard.writeText(JSON.stringify(recipe,null,2));byId('status').textContent='Example JSON copied.';}
  catch(err){byId('status').textContent=String(err);}
};
byId('base').onclick = () => change({op:'select',id:null});
document.addEventListener('visibilitychange', () => {clearTimeout(timer); if (!document.hidden) refresh();});
for(const tab of ['decision','language']){
  byId(tab+'-tab').onclick=()=>{
    const decision=tab==='decision';
    byId('decision-view').hidden=!decision;byId('engine-jobs').hidden=decision;
    byId('decision-tab').setAttribute('aria-pressed',String(decision));byId('language-tab').setAttribute('aria-pressed',String(!decision));
    clearTimeout(timer);
    if(decision)refresh();
    document.dispatchEvent(new Event('engine-view'));
  };
}
refresh();
