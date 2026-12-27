'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const call = (name, args={}) => window.__TAURI__.core.invoke(name,args);
  const hub = (op,args={}) => call('model_hub_request',{request:{op,...args}});
  const {gb,gib,rank} = ModelFit;
  const compact = new Intl.NumberFormat(undefined,{notation:'compact',maximumFractionDigits:1});
  const make = (tag,text,style) => {
    const node=document.createElement(tag);
    if (text != null) node.textContent=text;
    if (style) node.className=style;
    return node;
  };
  const button = (label,fn,style) => {const b=make('button',label,style);b.type='button';b.onclick=fn;return b;};
  const shortName = id => id.split('/').pop();
  const publisher = id => id.includes('/') ? id.split('/')[0] : 'Local model';
  const type = task => task ? task.replaceAll('-',' ') : '';
  const formatOf = m => m.format==='safetensors' && /mlx/i.test(m.id) ? 'mlx' : m.format;
  const localRow = id => inventory.find(m=>m.id===id);
  let source='discover', hardware=null, disk=null, inventory=[], fallback=[], studioError='', currentConfig=null;
  let models=[], selected=null, plan=null, detailError='', chosen=null, detailBusy=false, listBusy=false;
  let listVersion=0, detailVersion=0, refreshVersion=0, configVersion=0, choosing=false, debounce, transferTimer;
  let job=null, polling=false, transferBusy=false;
  const transferKey='selflayer.model-hub.transfer.v1';

  function showHardware() {
    const bits=[hardware?.chip||'Mac hardware unavailable'];
    if (hardware?.unified_memory_bytes) bits.push(Math.round(hardware.unified_memory_bytes/2**30)+' GiB unified memory');
    if (disk!=null) bits.push(gib(disk)+' free');
    $('hardware').textContent=bits.join('  ·  ');
  }
  function routeOptions() {
    const local=inventory.filter(m=>m.chatId).map(m=>{
      const o=new Option(m.chatId,m.chatId);o.dataset.runtime='studio';return o;
    });
    if (currentConfig?.runtime==='studio' && !local.some(o=>o.value===currentConfig.model)) {
      const o=new Option(currentConfig.model,currentConfig.model);o.dataset.runtime='studio';local.push(o);
    }
    $('studio-models').replaceChildren(...local);
    const select=$('chat-model');
    const option=[...select.options].find(o=>o.value===currentConfig?.model && o.dataset.runtime===currentConfig?.runtime);
    select.options[0].textContent=option ? 'Choose a model…' : currentConfig?.model || 'Choose a model…';
    select.selectedIndex=option?.index ?? 0;
    select.disabled=choosing;
    select.title=currentConfig?.runtime==='gemini'?'The selected screenshot or prompt is sent to Google.':'Model used for chat, voice questions and ⌘S.';
  }
  async function readRoute() {
    const version=++configVersion;
    try {
      const value=await call('chat_config');
      if (version===configVersion && !choosing) {currentConfig=value;routeOptions();}
    } catch(e) {if(version===configVersion)$('route-note').textContent=String(e);}
  }
  async function selectRoute(model,runtime) {
    if (!model || !runtime || choosing) return;
    ++configVersion; choosing=true;routeOptions();renderDetail();
    try {
      if (runtime==='gemini') await call('models_select',{model,runtime});
      else await call('studio_select',{model});
      currentConfig={model,runtime};$('route-note').textContent='Selection saved';
    } catch(e) {$('route-note').textContent=String(e);}
    finally {choosing=false;routeOptions();renderDetail();}
  }
  $('chat-model').onchange=e=>{const o=e.target.selectedOptions[0];if(o.dataset.runtime)selectRoute(o.value,o.dataset.runtime);else routeOptions();};
  $('train').onclick=()=>call('train_open').catch(e=>{$('route-note').textContent=String(e);});
  window.addEventListener('focus',()=>{if(!choosing)readRoute();});

  async function readDevice() {
    const version=++refreshVersion;
    const [profile,local] = await Promise.allSettled([call('models_catalog'),hub('inventory')]);
    if(version!==refreshVersion)return;
    if(profile.status==='fulfilled') {
      hardware=profile.value.hardware;fallback=(profile.value.rows||[]).map(m=>({id:m.id,format:'cache',bytes:m.bytes}));
    }
    if(local.status==='fulfilled') {
      inventory=local.value.rows;disk=local.value.freeDisk;studioError='';
    } else {
      inventory=[];disk=null;studioError=String(local.reason);
    }
    showHardware();routeOptions();
    if(source==='local') loadList(); else renderDetail();
  }

  function list() {
    const parent=$('model-list');
    parent.replaceChildren();
    for(const m of models) {
      const b=button('',()=>openModel(m),'hub-model');
      b.dataset.id=m.id;b.setAttribute('aria-pressed',String(selected?.id===m.id));b.title=m.id;
      const mark=make('span',publisher(m.id).slice(0,1).toUpperCase(),'hub-author-mark');
      mark.setAttribute('aria-hidden','true');mark.dataset.tint=String(m.id.charCodeAt(0)%4);
      const info=make('span',null,'hub-model-text');info.append(make('strong',shortName(m.id)),make('small',publisher(m.id)));
      const meta=m.downloads!=null?'↓ '+compact.format(m.downloads):m.partial?'Partial':m.bytes?gb(m.bytes):'';
      b.append(mark,info,make('small',meta,'hub-model-meta'));parent.append(b);
    }
    $('count').textContent=models.length ? String(models.length) : '';
  }
  function clearSelection() {
    ++detailVersion;selected=null;chosen=null;plan=null;detailError='';detailBusy=false;
    list();renderDetail();
  }
  function applyList(rows,wanted) {
    models=rows;
    const current=source==='local' && currentConfig?.runtime==='studio' ? currentConfig.model.split(':')[0] : null;
    const pick=models.find(m=>m.id===wanted) || models.find(m=>current && m.chatId===current)
      || (source==='local' && models.find(m=>m.chatId)) || models[0];
    if(pick) openModel(pick); else clearSelection();
  }
  async function loadList() {
    clearTimeout(debounce);
    const epoch=++listVersion,old=selected?.id,q=$('query').value.trim();
    models=[];listBusy=true;clearSelection();
    if(source==='local') {
      const rows=(studioError?fallback:inventory).filter(m=>m.id.toLowerCase().includes(q.toLowerCase()));
      listBusy=false;
      $('list-status').textContent=studioError?'Studio unavailable · showing shared cache':rows.length?'':'No matching on-device models.';
      applyList(rows,old||currentConfig?.model?.split(':')[0]);return;
    }
    $('source-title').textContent=q ? 'Hugging Face' : ($('format').value==='mlx'?'MLX Community':'Unsloth')+' on Hugging Face';
    $('list-status').textContent='Searching Hugging Face…';
    try {
      const result=await call('models_hub',{query:q,format:$('format').value,sort:$('sort').value});
      if(epoch!==listVersion)return;
      listBusy=false;$('list-status').textContent=result.length?'':'No matching models. Try another name or format.';
      applyList(result,old);
    } catch(e) {
      if(epoch===listVersion){listBusy=false;$('list-status').textContent=String(e);renderDetail();}
    }
  }
  async function openModel(m) {
    const ticket=++detailVersion;
    selected=m;chosen=null;plan=null;detailError='';detailBusy=false;
    for(const b of $('model-list').children)b.setAttribute('aria-pressed',String(b.dataset.id===m.id));
    if(!$('model-list').children.length)list();
    const fmt=formatOf(m);
    if(fmt==='other' || (source==='local' && (fmt!=='gguf' || !m.id.includes('/')))) {renderDetail();return;}
    detailBusy=true;renderDetail();
    try {
      const value=await hub('variants',{repo:m.id,format:fmt,offline:source==='local'});
      if(ticket===detailVersion)plan=value;
    } catch(e) {if(ticket===detailVersion)detailError=String(e);}
    finally {if(ticket===detailVersion){detailBusy=false;renderDetail();}}
  }
  function switchSource(where) {
    source=where;
    for(const id of ['local','discover'])$(id).setAttribute('aria-pressed',String(id===source));
    $('source-title').textContent=source==='local'?'Local library':'Hugging Face';
    $('sort').hidden=$('format').hidden=source==='local';
    const hint=source==='local'?'Search this Mac':'Search Hugging Face';
    $('query').value='';$('query').placeholder=hint+'…';$('query').setAttribute('aria-label',hint+' models');
    loadList();
  }
  $('local').onclick=()=>switchSource('local');$('discover').onclick=()=>switchSource('discover');
  $('query').oninput=()=>{
    ++listVersion;clearTimeout(debounce);
    if(source==='local'){loadList();return;}
    ++detailVersion;models=[];listBusy=true;clearSelection();$('list-status').textContent='Searching Hugging Face…';
    debounce=setTimeout(loadList,220);
  };
  $('sort').onchange=$('format').onchange=loadList;
  $('refresh').onclick=()=>{readDevice();if(source==='discover')loadList();};
  $('model-list').addEventListener('keydown',e=>{
    if(!['ArrowDown','ArrowUp','Home','End'].includes(e.key))return;
    const rows=[...$('model-list').children],i=rows.indexOf(document.activeElement);
    if(i<0)return;
    const n=e.key==='Home'?0:e.key==='End'?rows.length-1:Math.max(0,Math.min(rows.length-1,i+(e.key==='ArrowDown'?1:-1)));
    e.preventDefault();rows[n].focus();rows[n].click();
  });

  function message(text) { return make('p',text,'hub-empty'); }
  function findQuants(model) {
    const controls=make('div',null,'hub-pick-actions');
    for(const fmt of ['gguf','mlx'])controls.append(button('Find '+fmt.toUpperCase()+' editions',()=>{
      $('query').value=shortName(model.id).replace(/[-_.](gguf|mlx|bf16|fp16)$/i,'');$('format').value=fmt;loadList();
    }));
    return controls;
  }
  function badge(fit) {const el=make('span',fit.label,'hub-fit');el.dataset.level=fit.level;el.title=fit.reason;return el;}
  function renderDetail() {
    const panel=$('detail');
    const focusId=panel.contains(document.activeElement)?document.activeElement.id:'';
    const scroll=panel.scrollTop;
    panel.replaceChildren();
    if(!selected) {panel.append(message(listBusy?'Finding models…':'Select a model to compare its quantizations.'));return;}
    const m=selected, local=localRow(m.id), installed=source==='local';
    const format=formatOf(m), chatId=local?.chatId;
    const head=make('div',null,'hub-identity');
    head.append(make('small',publisher(m.id),'hub-publisher'),make('h2',shortName(m.id)));
    const tags=make('div',null,'hub-tags');
    for(const tag of [format==='cache'?'Cached files':format?.toUpperCase(),type(m.task),m.parameters?compact.format(m.parameters)+' params':'', plan?.vision && m.task!=='image-text-to-text'?'Vision':'',m.license]) {
      if(tag)tags.append(make('span',tag));
    }
    head.append(tags);panel.append(head);
    if(detailBusy){panel.append(message('Reading package sizes from Studio…'));return;}
    if(detailError) {
      panel.append(message(detailError),button('Retry',()=>openModel(m)),button('Open Studio ↗',()=>call('studio_open').catch(e=>{$('route-note').textContent=String(e);})));
      return;
    }
    let variants=plan?.variants||[];
    if(!variants.length && installed && !m.partial && (['mlx','safetensors'].includes(format) || (format==='gguf' && m.quant && !m.id.includes('/')))) {
      variants=[{quant:'',label:m.quant||shortName(m.id).match(/(?:\d[-_]?bits?|mxfp4|bf16)/i)?.[0]||'Base checkpoint',
        bytes:m.bytes,download:m.bytes,installed:true}];
    }
    const ordered=rank(variants,{...m,format,chatId},hardware,disk,plan?.preferred);
    const v=ordered.find(r=>r.quant===chosen)||ordered[0];
    if(!v) {
      const note=installed?[m.bytes?gb(m.bytes):'',m.partial?'Partial download':format==='cache'?'Cached files':'On device'].filter(Boolean).join(' · '):'Studio did not identify a downloadable checkpoint in this repository.';
      panel.append(message(note));
      if(chatId)addChatAction(panel,chatId);
      if(!installed && ['safetensors','other'].includes(format))panel.append(findQuants(m));
      return;
    }
    const box=make('div',null,'hub-pick');
    const cap=make('div',null,'hub-pick-cap');
    cap.append(make('span',v.recommended?'Recommended for this Mac':'Selected quantization','hub-eyebrow'),badge(v.fit));
    const size=make('div',null,'hub-variant-title');size.append(make('h3',v.label),make('span',gb(v.download)+' package'));
    box.append(cap,size,make('p',v.fit.reason,'hub-reason'));
    if(v.fit.bits!==null)box.append(make('small',v.fit.bits+'-bit · '+v.fit.fidelity,'hub-precision'));
    if(v.fit.knownMemory) {
      const memory=make('div',null,'hub-memory');
      const meter=document.createElement('meter');meter.min=0;meter.max=Math.max(1,hardware.unified_memory_bytes);
      meter.value=v.fit.working;meter.setAttribute('aria-label','Estimated memory use');meter.dataset.level=v.fit.level;
      memory.append(meter,make('small','≈ '+gib(v.fit.working)+' working set · '+gib(v.fit.budget)+' budget'));
      box.append(memory);
    }
    const actions=make('div',null,'hub-pick-actions');
    if(v.installed) {
      if(chatId) addChatAction(actions,v.quant ? m.id+':'+v.quant : chatId);
      else actions.append(make('span','On device','hub-installed'));
    } else {
      const b=button('Download '+gb(v.remaining??v.download),()=>startDownload(m,format,v),'hub-primary');
      b.id='download-model';b.disabled=!!job||transferBusy||v.fit.diskShort;
      b.title=v.fit.diskShort?v.fit.reason:'Download this package into Studio’s shared model folder';actions.append(b);
    }
    const explanation=make('details',null,'hub-method');
    explanation.append(make('summary','How fit is estimated'),make('p',v.fit.knownMemory
      ? 'Estimated for one short conversation (about 4K tokens). The budget reserves '+gib(v.fit.reserve)+' for macOS and apps. Sizes include known companions and an allowance for context and runtime. Precision indicates expected quality loss. Speed and accuracy need a benchmark on your task.'
      : 'Disk sizes come from the package listing. Runtime memory and accuracy depend on the task and inference backend.'));
    box.append(actions,explanation);panel.append(box);
    if(!installed && format==='safetensors')panel.append(findQuants(m));
    if(ordered.length>1) {
      const label=make('label',null,'hub-variants');label.append(make('span','Compare quantizations'));
      const select=document.createElement('select');select.id='quant';select.setAttribute('aria-label','Compare quantizations');
      for(const item of ordered)select.add(new Option((item.recommended?'★ ':'')+item.label+' · '+gb(item.download)+' · '+item.fit.label+(item.installed?' · On device':''),item.quant));
      select.value=v.quant;
      select.onchange=()=>{chosen=select.value;renderDetail();};
      label.append(select);panel.append(label);
      // Contrast genuinely different choices; near-identical four-bit editions stay in the menu.
      const alternatives=make('div',null,'hub-alternatives');
      const viable=ordered.filter(r=>r!==v && r.fit.bits && !r.fit.diskShort);
      const best=ordered.find(r=>r.recommended);
      const smaller=viable.filter(r=>r.download<v.download*.85).sort((a,b)=>b.fit.bits-a.fit.bits || b.download-a.download)[0];
      const finer=viable.filter(r=>r.fit.bits>v.fit.bits).sort((a,b)=>(a.fit.level==='blocked')-(b.fit.level==='blocked') || a.fit.bits-b.fit.bits || a.download-b.download)[0];
      const seen=new Set([v.quant]);
      for(const [row,hint] of [[best,'Recommended'],[smaller,'Smaller download'],[finer,'Higher precision']]) {
        if(!row || seen.has(row.quant))continue;
        seen.add(row.quant);
        const b=button('',()=>{chosen=row.quant;renderDetail();$('quant')?.focus({preventScroll:true});},'hub-alternative');
        const dot=badge(row.fit);dot.setAttribute('aria-label',row.fit.label);
        b.append(make('small',hint),make('strong',row.label),make('span',gb(row.download)),dot);
        alternatives.append(b);
        if(alternatives.children.length===2)break;
      }
      if(alternatives.childElementCount)panel.append(alternatives);
    }
    if(focusId)panel.querySelector('#'+focusId)?.focus({preventScroll:true});
    panel.scrollTop=scroll;
  }
  function addChatAction(where,id) {
    const isCurrent=currentConfig?.runtime==='studio'&&currentConfig?.model===id;
    const b=button(isCurrent?'Selected for chat':'Use for chat',()=>selectRoute(id,'studio'),'hub-primary');
    b.id='use-model';b.disabled=isCurrent||choosing;where.append(b);
  }

  function remember() {
    try {if(job)localStorage.setItem(transferKey,JSON.stringify(job));else localStorage.removeItem(transferKey);}
    catch {}
  }
  function closeTransfer() {clearTimeout(transferTimer);job=null;remember();$('transfer').hidden=true;renderDetail();}
  function transferView(title,note,active,received,total) {
    $('transfer').hidden=false;$('transfer-title').textContent=title;$('transfer-note').textContent=note;
    const bar=$('transfer-progress');bar.hidden=!active;
    if(total>0){bar.max=total;bar.value=Math.min(total,received||0);}else bar.removeAttribute('value');
    const action=$('transfer-action');action.textContent=active?'Cancel':'Dismiss';
    action.disabled=active&&(!job?.generation||transferBusy||Boolean(job?.cancelling));
    action.onclick=active?cancelDownload:closeTransfer;
  }
  function queuePoll(delay=1800) {
    clearTimeout(transferTimer);
    if(job&&!document.hidden)transferTimer=setTimeout(poll,delay);
  }
  async function poll() {
    const current=job;
    if(!current||polling||document.hidden)return;
    polling=true;
    try {
      const r=await hub('transfer',current);
      if(job!==current)return;
      if(r.generation && current.generation && r.generation!==current.generation) {
        finish('A newer Studio transfer replaced this one.');return;
      }
      if(r.verified && ['complete','idle'].includes(r.state)) {
        finish('Download verified in Studio’s model folder.');readDevice();
        if(source==='discover' && selected?.id===current.repo)openModel(selected);
        return;
      }
      if(['error','cancelled','idle','complete'].includes(r.state)) {
        finish(r.error || (r.state==='cancelled'?'Download cancelled.':'Studio could not verify a complete package.'));return;
      }
      transferView(current.repo,current.cancelling||r.state==='cancelling'?'Cancelling…':gb(r.received||0)+' of '+gb(r.total||current.bytes),true,r.received,r.total||current.bytes);
      queuePoll();
    } catch(e) {if(job===current){transferView(current.repo,String(e)+' · Reconnecting…',true);queuePoll(5000);}}
    finally {polling=false;}
  }
  function finish(note) {
    const title=job.repo;clearTimeout(transferTimer);job=null;remember();transferView(title,note,false);renderDetail();
  }
  async function startDownload(m,format,v) {
    if(job||transferBusy)return;
    transferBusy=true;renderDetail();transferView(m.id,'Preparing '+v.label+'…',true);
    const target={repo:m.id,format,quant:v.quant,bytes:v.download};
    try {
      const r=await hub('download',target);
      if(r.verified) {
        transferView(m.id,'Already in Studio’s model folder.',false);readDevice();
        if(selected?.id===m.id)openModel(m);
      } else {
        job={...target,generation:r.generation};remember();queuePoll(0);
      }
    } catch(e) {transferView(m.id,String(e),false);}
    finally {transferBusy=false;renderDetail();}
  }
  async function cancelDownload() {
    if(!job||!job.generation||transferBusy)return;
    const current=job;transferBusy=true;transferView(current.repo,'Cancelling…',true);
    try {await hub('cancel',current);if(job===current){current.cancelling=true;remember();queuePoll(0);}}
    catch(e){if(job===current){transferView(current.repo,String(e),true);queuePoll();}}
    finally{transferBusy=false;}
  }
  document.addEventListener('visibilitychange',()=>{if(document.hidden)clearTimeout(transferTimer);else queuePoll(0);});
  try {job=JSON.parse(localStorage.getItem(transferKey));}catch {}
  if(job){transferView(job.repo,'Checking transfer…',true);queuePoll(0);}
  readRoute();readDevice();loadList();
})();
