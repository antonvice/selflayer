'use strict';
function launcherAction(event) {
  if (!event.isComposing && !event.ctrlKey && event.key==='Enter' && event.altKey && event.shiftKey && event.metaKey && !event.repeat) return 'attach';
  if (event.altKey || event.ctrlKey || event.isComposing) return '';
  if (event.metaKey && !event.shiftKey && !event.repeat && event.key?.toLowerCase()==='k') return 'actions';
  if (event.shiftKey && !event.metaKey && (event.key==='ArrowUp'||event.key==='ArrowDown')) return event.key==='ArrowUp'?'extend-up':'extend-down';
  if (event.key === 'Enter' && !event.repeat) return event.metaKey ? (event.shiftKey ? 'more' : 'reveal') : (event.shiftKey ? '' : 'open');
  if (event.metaKey || event.shiftKey) return '';
  return {ArrowDown:'next',ArrowUp:'previous',Escape:'hide',Tab:'ask'}[event.key] || '';
}
function calculate(query) {
  if (query.length > 120 || /^\d{1,4}[-/]\d{1,2}[-/]\d{1,4}$/.test(query.trim())) return null;
  const source = query.trim().replace(/^=\s*|\s*=$/g,'').replace(/[×x]/gi,'*')
    .replace(/÷/g,'/').replace(/−/g,'-').replace(/%\s+of\s+/gi,'%*').replace(/\s+/g,'');
  const tokens = source.match(/\d+(?:\.\d*)?|\.\d+|[+*/^()%\-]/g) || [];
  if (!source || tokens.join('') !== source) return null;
  let i=0, arithmetic=false;
  const precedence={'+':1,'-':1,'*':2,'/':2,'^':3};
  function expression(min=0) {
    const token=tokens[i++];
    let value;
    if(token==='(') {
      value=expression();
      if(tokens[i++]!==')')throw Error();
    } else if(token==='-'||token==='+') value=(token==='-'?-1:1)*expression(3);
    else if(token && /^\d|^\.\d/.test(token)) value=Number(token);
    else throw Error();
    if(tokens[i]==='%'){i++;value/=100;arithmetic=true;}
    while(precedence[tokens[i]]>=min) {
      const operator=tokens[i++], priority=precedence[operator];
      const rhs=expression(priority+(operator==='^'?0:1));
      arithmetic=true;
      if(operator==='+') value+=rhs;
      else if(operator==='-') value-=rhs;
      else if(operator==='*') value*=rhs;
      else if(operator==='/') value/=rhs;
      else value=value**rhs;
      if(!Number.isFinite(value))throw Error();
    }
    return value;
  }
  try {
    const result=expression();
    if(i===tokens.length && (arithmetic || /^\s*=/.test(query)) && Number.isFinite(result)) {
      return String(Number(result.toPrecision(15)));
    }
  } catch {}
  return null;
}
const homeWidgets = [
  ['ui','UI','Guide · Shortcuts','⌘', ['ui','guide','help','руководство']],
  ['workflows','Workflows','Tasks & Live workflows','↳', ['workflows','воркфлоу']],
  ['engine','Engine','Models & training','◈', ['engine','движок']],
  ['harness','Harness','Soul, tools & skills','⌬', ['harness','agent']],
];
const widgets=[
  ...homeWidgets.map(([id,name,preview,,keys])=>[id,name,preview,keys]),
  ['live-workflows','Live workflows','Teach Selfie and edit voice actions',['live workflows','voice workflows','learn workflow','workflow learning','сценарии']],
  ['builder','Create widget','Describe a new widget',['create widget','new widget','build widget','widget builder']],
  ['widgets','Widgets','Your widget library',['widgets','widget library']],
  ['island','Camera island','Weather, calendar and activity',['weather','island','forecast','погода']],
  ['orders','Order tracking','Shipments and delivery updates',['orders','tracking','shipments','посылки']],
  ['models','Models','Local engines and model checks',['models','модели']],
  ['train','Train','Training recipes and adapters',['train','training','обучение']],
  ['projects','Projects','Workspaces, tasks and checks',['projects','проекты']],
  ['shortcuts','Shortcuts','Selflayer keyboard shortcuts',['shortcuts','keyboard','сочетания клавиш']],
  ['settings','Settings','Selflayer preferences',['selflayer settings','настройки selflayer','whisperpunk settings']],
];
const appAliases = new Map([['com.apple.systempreferences',['settings','preferences','system preferences']]]);
const featuredCount = 5;
function searchScope(input) {
  const text=input.trim();
  if(/^(?:i want|i need|create|make|build|show me)\b.*\bwidget[.!?]?$/i.test(text))return {source:'widget',query:text};
  const translation=text.match(/^(?:tr|translate)\s*:\s*([\s\S]*)$/i);
  if(translation)return {source:'translate',query:translation[1].trim()};
  const match=text.match(/^(widget|contacts|gmail|clipboard|calendar|quicklinks|snippets|workflows|tools|favorites|recent|calculations|notes|note|memory|files|tabs|settings|layouts|timers|hotkeys)\s*:\s*([\s\S]*)$/i);
  if (!match) {
    const people=text.match(/^(?:contacts|people)\s+(.+)$/i);
    return people ? {source:'contacts',query:people[1]} : {source:'all',query:text};
  }
  const source=match[1].toLowerCase(), query=match[2].trim();
  const inbox=source==='gmail' && /^inbox\s*:/i.test(query);
  return {source,query:inbox?query.replace(/^inbox\s*:\s*/i,''):query,inbox};
}
const fold=s=>s.normalize('NFKD').replace(/\p{M}/gu,'').toLowerCase();
const rowKey=r=>r.kind+':'+r.id;
const libraryKind={quicklinks:'quicklink',snippets:'snippet',workflows:'workflow',tools:'tool'};
const scopeCommands=[
  ['settings','System Settings panes','Open a macOS preferences pane'],
  ['layouts','Window layouts','Arrange the active window'],
  ['timers','Timers','Start and manage timers'],
  ['hotkeys','Command hotkeys','View and change assigned shortcuts'],
  ['recent','Recent items','Reopen recently used results'],
  ['translate','Translate','English ↔ Russian · tr:'],
  ['calculations','Calculator history','Reuse a copied result'],
  ['note','Remember','Save a memory'],
  ['memory','Memory','Find a memory or explore its graph'],
  ['notes','Notes','Search and edit local notes'],
  ['files','File search','Search files and folders'],
  ['tabs','Open tabs','Browse and search connected Chrome tabs'],
  ['clipboard','Clipboard history','Search saved clips'],
  ['calendar','Calendar','Search upcoming events'],
  ['quicklinks','Quicklinks','Open saved links'],
  ['snippets','Snippets','Reuse saved text'],
  ['favorites','Favorites','Open pinned results'],
];
const desktopScopes=['settings','layouts','timers','hotkeys'];
const compactScopes=[...desktopScopes,'translate','recent','calculations','notes','note','memory','clipboard','calendar'];
const copyKinds=['translation','calculation','conversion','calculation-history','tool-result','snippet','clipboard'];
const fileResult=r=>r && Number.isInteger(r.id) && ['file','text','document','image','audio','video','folder','archive'].includes(r.kind);
const stateEntry=(state,r)=>state?.saved?.[rowKey(r)];
function nameMatch(query,name) {
  const terms=fold(query).split(/\s+/).filter(Boolean);
  return terms.every(term=>fold(name).includes(term));
}
function commandMatch(query, tools) {
  const q=query.trim(), lower=q.toLowerCase();
  const spec=tools?.find(t=>lower===t.prefix || (lower.startsWith(t.prefix) && /\s/.test(q[t.prefix.length])));
  return spec ? {spec,value:q.slice(spec.prefix.length).trim()} : null;
}
function unitQuery(query) {
  if (/^[+-]?\d[\d.]*\s*[a-z°][a-z° ]*\s+(?:to|in)\s+[a-z° ]+$/i.test(query)) return query;
  return null;
}
function webURL(query) {
  if (!/^(?:https?:\/\/|www\.)[^\s\\]+$/i.test(query)) return null;
  try {
    const url=new URL(/^www\./i.test(query)?'https://'+query:query);
    return !url.username&&!url.password&&url.hostname?url.href:null;
  } catch { return null; }
}
function barMatches(query,state) {
  const {saved={},items=[],workflows=[]}=state||{};
  const known=new Map([...workflows,...items].map(r=>[rowKey(r),r]));
  const savedRows=(predicate)=>Object.values(saved).filter(predicate).map(s=>{
    const row=known.get(rowKey(s.row))||s.row;
    return {...row,alias:s.alias};
  });
  const aliases=query?savedRows(s=>s.alias && fold(s.alias).startsWith(fold(query))):[];
  const library=[...workflows,...items].filter(r=>nameMatch(query,r.name)).sort((a,b)=>{
    const quality=r=>fold(r.name)===fold(query)?0:fold(r.name).startsWith(fold(query))?1:2;
    return quality(a)-quality(b) || (stateEntry(state,b)?.rank||0)-(stateEntry(state,a)?.rank||0) || a.name.localeCompare(b.name);
  });
  const recent=savedRows(s=>s.used>0).filter(r=>nameMatch(query,r.name))
    .sort((a,b)=>stateEntry(state,b).used-stateEntry(state,a).used);
  return {aliases,library,recent,favorites:savedRows(s=>s.pinned).filter(r=>nameMatch(query,r.name)||fold(r.alias).includes(fold(query)))};
}
function timerSeconds(query) {
  const match=/^(?:(?:start |set )?(?:a )?timer(?: for)?\s+)?(\d{1,6})\s*(s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?)$/i.exec(query.trim());
  if (!match) return null;
  const seconds=Number(match[1])*({s:1,m:60,h:3600}[match[2][0].toLowerCase()]);
  return seconds>=1&&seconds<=604800?seconds:null;
}
const timerLabel=n=>n%3600===0?n/3600+'h':n%60===0?n/60+'m':n+'s';
function desktopRows(scope, catalog={}, now=Date.now()) {
  const {source,query}=scope;
  if(source==='all'&&query.trim().length<2)return [];
  const rows=[];
  function add(id,name,group,keywords='',preview=group) {
    if(source!=='hotkeys' && !nameMatch(query,[name,keywords].join(' ')))return;
    rows.push({kind:'desktop',id,name,path:group,preview:catalog.bindings?.[id]||preview});
  }
  if(['all','settings','hotkeys'].includes(source))
    for(const [name,id,keywords] of catalog.panes||[])add('pane:'+id,name,'System Settings',keywords);
  if(['all','layouts','hotkeys'].includes(source))
    for(const [id,name,keywords] of [['left','Left half','tile snap left'],['right','Right half','tile snap right'],['center','Center window','centre middle'],['maximize','Maximize window','fill maximize maximise']])
      add('layout:'+id,name,'Window layouts',keywords);
  if(['all','hotkeys'].includes(source)){
    add('dictation:copy','Copy last dictation','Dictation','transcript clipboard recovery');
    add('dictation:paste','Paste here','Dictation','paste last dictation transcript recovery');
  }
  if(['all','timers','hotkeys'].includes(source)){
    const seconds=timerSeconds(query);
    if(seconds && source!=='hotkeys')return [{kind:'desktop',id:'timer:'+seconds,name:'Start '+timerLabel(seconds)+' timer',path:'Timers',preview:catalog.bindings?.['timer:'+seconds]||'Return to start'}];
    const presets=new Set([300,900,1500,...Object.keys(catalog.bindings||{}).filter(id=>/^timer:\d+$/.test(id)).map(id=>Number(id.slice(6)))]);
    for(const n of presets)add('timer:'+n,'Start '+timerLabel(n)+' timer','Timers','countdown');
    if(source==='timers'){
      const active=(catalog.timers||[]).map(id=>{
        const [,end,duration]=id.split('.');
        return {id,kind:'running-timer',name:timerLabel(Number(duration))+' timer',path:'Timers',
          preview:'Due '+new Date(Number(end)*1000).toLocaleTimeString([], {hour:'numeric',minute:'2-digit',second:'2-digit'}),end:Number(end)};
      }).filter(r=>r.end*1000>now&&nameMatch(query,r.name)).sort((a,b)=>a.end-b.end);
      rows.unshift(...active);
    }
  }
  if(source==='hotkeys') {
    for(const [id,name] of widgets)add('widget:'+id,name,'Selflayer');
    for(const tool of catalog.tools||[])add('tool:'+tool.id,tool.title,'Commands');
    return rows.filter(r=>catalog.bindings?.[r.id]&&nameMatch(query,r.name));
  }
  return rows.sort((a,b)=>Number(fold(b.name)===fold(query))-Number(fold(a.name)===fold(query)));
}
function launcherResults(query, files, apps, limit, chats=[], tabs=[], contacts=[], bar, memories=[]) {
  const q = fold(query.trim());
  const scope=searchScope(query);
  if(scope.source==='widget')return [{id:'builder',kind:'compose',name:'Create widget',path:'Selflayer',preview:scope.query||'Describe a new widget',draft:{prompt:scope.query}}];
  const {aliases,library,favorites}=barMatches(q,bar);
  const unique=rows=>{
    const seen=new Set();
    return rows.filter(r=>{
      const key=rowKey(r);
      if(seen.has(key))return false;
      seen.add(key);return true;
    });
  };
  const usage=r=>stateEntry(bar,r)?.rank||0;
  if (!q) {
    const home=homeWidgets.map(([id,name,preview,mark])=>({id,name,preview,mark,kind:"widget",path:"Selflayer"}));
    return unique([...home,...favorites]).slice(0,12);
  }
  const url=webURL(query);
  if(url) return [{id:'web-url',kind:'url',name:new URL(url).hostname,preview:url,path:url}];
  const answer=calculate(query);
  if(answer!==null) return [{id:'answer',kind:'calculation',name:answer,preview:'Return to copy',path:query}];
  const appName = q.replace(/\.app$/, '');
  const words = s => s.match(/[\p{L}\p{N}]+/gu) || [];
  const terms = words(appName);
  const matches = [];
  for (const app of apps) {
    if (!terms.length || !app.bundle_id || !app.path || !app.name) continue;
    const names = [app.name, app.path.split('/').pop().replace(/\.app$/i, ''), app.short_name, app.bundle_id.split('.').pop(),
      ...(appAliases.get(app.bundle_id) || [])].filter(Boolean).map(fold);
    let rank;
    if (names[0] === appName) rank = 0;
    else if (names.includes(appName) || fold(app.bundle_id) === q) rank = 1;
    else if (names.some(name => name.startsWith(appName))) rank = 2;
    else if (names.some(name => {
      const tokens = words(name);
      return tokens.some((_, start) => terms.every((term, i) => tokens[start + i]?.startsWith(term)));
    })) rank = terms.length > 1 ? 3 : 4;
    else continue;
    matches.push({rank, row:{id:app.bundle_id, kind:'app', name:app.name, path:app.path, preview:'Application'}});
  }
  matches.sort((a,b) => a.rank - b.rank || usage(b.row) - usage(a.row) || a.row.name.localeCompare(b.row.name) || a.row.id.localeCompare(b.row.id));
  const exactFiles = [], otherFiles = [];
  for (const file of files) (fold(file.name) === q ? exactFiles : otherFiles).push(file);
  const results = matches.map(match=>match.row);
  const saved=q.length>=2&&typeof widgetCatalog!=='undefined'?widgetCatalog.list().filter(w=>fold(w.title).includes(q))
    .map(w=>({id:w.id,kind:'compose',name:w.title,preview:'Your widget',path:'Selflayer',draft:{saved:w.id}})):[];
  const widgetRows=(exact)=>q.length<3?[]:widgets.filter(w=>{
    const names=w[3].map(fold);
    return exact?names.includes(q):!names.includes(q)&&names.some(n=>n.startsWith(q));
  }).map(([id,name,preview])=>({id,kind:'widget',name,preview,path:'Selflayer · Widget'}));
  const conversations=chats.map(c=>({kind:'chat',id:c.id,name:c.title,preview:c.preview,path:'Selflayer · Chat history'}));
  // Keep some file results reachable when a single letter matches dozens of apps.
  const reserve = appName.length===1 ? Math.min(2,files.length) : 0;
  const compareUsage=(a,b)=>usage(b)-usage(a);
  const prefixFiles=otherFiles.filter(r=>fold(r.name).startsWith(q));
  const restFiles=otherFiles.filter(r=>!fold(r.name).startsWith(q));
  const exactAlias=aliases.filter(r=>fold(r.alias)===q);
  const commands=q.length>=3 ? scopeCommands.filter(([id,name])=>q===id||q===fold(name)||(q.includes(' ')&&fold(name).startsWith(q)))
    .map(([id,name,preview])=>({id,kind:'scope',name,preview,path:'Punk Bar'})) : [];
  return unique([...exactAlias, ...[...contacts].sort(compareUsage), ...results.slice(0,limit-reserve),
    ...aliases,...saved,...widgetRows(true),...library,...commands,...desktopRows({source:'all',query},bar),...widgetRows(false),...memories,...[...tabs].sort(compareUsage),...conversations,
    ...exactFiles.sort(compareUsage),...prefixFiles.sort(compareUsage),...restFiles.sort(compareUsage)]).slice(0,limit);
}
const indexPhases = {
  starting: ['Starting', 'quiet', 'Opening the local index'],
  scanning: ['Finding files', 'active', 'Discovering filenames'],
  loading: ['Loading', 'active', 'Loading the local embedding model'],
  indexing: ['Indexing', 'active', 'Indexing files on this Mac'],
  publishing: ['Indexing', 'active', 'Updating the search index'],
  background: ['Indexing slowly', 'active', 'Indexing in small batches while you use your Mac'],
  dictation: ['Dictating', 'paused', 'Waiting for dictation to finish'],
  search: ['Searching', 'paused', 'An interactive search is using the model'],
  low_disk: ['Low disk space', 'paused', 'Waiting for free disk space'],
  ready: ['Ready', 'quiet', 'File indexing is up to date'],
  shared: ['Shared index', 'quiet', 'Another Selflayer process is updating this index'],
  media_wait: ['Media queued', 'paused', 'Waiting for idle time and the local Omni MLX model. Live gets priority.'],
  no_model: ['Spotlight search', 'quiet', 'Files and tabs remain searchable. Select local EmbeddingGemma 2 in Studio for semantic indexing.'],
  retrying: ['Retrying index', 'paused', 'The local search database returned an error. Content indexing will retry automatically.'],
  unavailable: ['Index stopped', 'quiet', 'Content indexing stopped. Searches can still use the existing index.'],
  reconnecting: ['Reconnecting', 'quiet', 'Waiting for the local search worker'],
};
function indexProgress(state) {
  const [title, activity, reason] = indexPhases[state.phase] || indexPhases.reconnecting;
  if (!state.counts) return {label:title, activity, percent:null, description:reason};
  const c = state.counts;
  const total = Object.values(c).reduce((sum,n) => sum+n, 0);
  const ready = c.ready || 0, metadata = c.metadata || 0, failed = c.failed || 0, pending = c.pending || 0;
  const indexed = ready+metadata, eligible = indexed+failed+pending;
  const percent = eligible ? 100*(indexed+failed)/eligible : null;
  const details = [state.phase==='background' ? reason+' · Speeds up after '+state.idleSeconds+' seconds without input' : reason,
    total.toLocaleString()+' filenames'+(state.scanning?' found so far':''),
    ready.toLocaleString()+' files indexed by content',metadata.toLocaleString()+' files indexed by metadata',
    pending.toLocaleString()+' pending'];
  if(percent!==null) details.push(percent.toFixed(2)+'% processed');
  if(c.name) details.push(c.name.toLocaleString()+' filename-only');
  if(c.offline) details.push(c.offline.toLocaleString()+' online-only');
  if(failed) details.push(failed.toLocaleString()+' unreadable');
  if(state.watching) details.push('Watching for file changes');
  const count = state.phase==='scanning' || state.phase==='no_model' ? total : indexed;
  return {label:title+' · '+count.toLocaleString(),activity,percent,description:details.join(' · ')};
}
if (typeof module !== 'undefined') module.exports = {desktopRows,timerSeconds,launcherAction,launcherResults,indexProgress,calculate,searchScope,barMatches,commandMatch,unitQuery,webURL};
if (typeof window !== 'undefined') {
  const {invoke} = window.__TAURI__.core;
  const $ = id => document.getElementById(id);
  const input=$('query'), list=$('results');
  // Only the tile under the pointer needs a moving reflection.
  const reflections=window.matchMedia('(hover:hover) and (prefers-reduced-motion:no-preference)');
  list.addEventListener('pointermove',event=>{
    if(!reflections.matches)return;
    const card=event.target.closest('.card');
    if(!card)return;
    const box=card.getBoundingClientRect();
    card.style.setProperty('--light',`${Math.round(event.clientX-box.left)}px ${Math.round(event.clientY-box.top)}px`);
  });
  let rows=[], selected=0, epoch=0, limit=10, delay, enrich, chosen=false, height, opening=null;
  let overview={};
  const barState={saved:{},items:[],tools:[],workflows:[]};
  let shelfRows=[], memoryRows=[], timerExpiry, memoryTimer, shelfStatus='', calendarAccess='';
  let actionRows=[], actionIndex=0, formSave=null, formMode='';
  const bar=(action,options={})=>invoke('launcher_bar',{request:{action,...options}});
  const panel=$('action-panel'), actionFilter=$('action-filter'), form=$('action-form');
  $('widget-library').onclick=()=>invoke('launcher_open_widget',{id:'widgets'}).catch(fail);
  const showMonitor=punkMonitor($('home-monitor'),()=>invoke('launcher_monitor'));
  const mediaDate=stamp=>new Date(stamp*1000).toLocaleString([], {month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
  const describeWorkflow=r=>{
    const next=r.next?(r.next*1000<=Date.now()?'Due now':mediaDate(r.next)):r.timing;
    return {...r, preview:r.lastOutcome+' · '+next, nextLabel:next};
  };
  const pinnable=r=>fileResult(r)||['app','contact','widget','workflow','quicklink','snippet','note','chat'].includes(r?.kind);
  const toolCall=(spec,value)=>({id:spec.id,args:{[spec.argument]:value}});
  const silentRefresh=()=>refreshBar().catch(()=>{});
  async function refreshBar(workflows=false) {
    const generation=viewGeneration;
    const refresh=async(action,apply)=>{
      const result=await bar(action);
      if (!result || !visible || viewGeneration!==generation) return;
      apply(result);
      render(fileRows,$('status').textContent,filesPending);
    };
    await Promise.all([
      refresh('state',data=>Object.assign(barState,data)),
      ...(workflows?[refresh('workflows',data=>{barState.workflows=data.map(describeWorkflow);})]:[]),
    ]);
  }
  async function copy(text) {
    await invoke('launcher_copy',{text});
    $('status').textContent='Copied';
  }
  function setQuery(value) {
    captureKey=null; input.value=value; input.focus(); search();
  }
  let apps=[], appsLoaded=false, appsRequest, fileRows=[], chatRows=[], tabRows=[], contactRows=[], filesPending=false;
  let contactLookup, contactAccess='', mailRows=[];
  let progressTimer, viewGeneration=0, revision=null, visible=false, workflowRefresh=0;
  let marked=new Map(), rangeStart=null, initialMarks;
  const attachable=r=>r && ['text','document','tab'].includes(r.kind);
  const thumbnails=new Map();
  function showProgress(state) {
    const display=indexProgress(state), badge=$('index-progress');
    if(badge.lastElementChild.textContent!==display.label) badge.lastElementChild.textContent=display.label;
    badge.dataset.activity=display.activity;
    badge.dataset.ready=String(state.phase==='ready');
    badge.style.setProperty('--done',(display.percent || 0)+'%');
    if(display.percent===null) badge.removeAttribute('aria-valuenow');
    else badge.setAttribute('aria-valuenow',display.percent.toFixed(3));
    if(badge.title!==display.description) {
      badge.title=display.description;
      badge.setAttribute('aria-valuetext',display.description);
    }
    badge.hidden=false;
  }
  async function updateProgress(generation) {
    try {
      const data=await invoke('launcher_progress');
      if(!visible || generation!==viewGeneration) return;
      showProgress(data);
      const scope=searchScope(input.value);
      if(revision!==null && revision!==data.revision && (['tabs','files'].includes(scope.source)||
          (scope.source==='all'&&scope.query&&!webURL(scope.query)&&!unitQuery(scope.query)&&!commandMatch(scope.query,barState.tools))))search(false);
      if((scope.source==='workflows'||rows.some(r=>r.kind==='workflow'))&&Date.now()>=workflowRefresh){
        workflowRefresh=Date.now()+15000;refreshBar(true).catch(()=>{});
      }
      revision=data.revision;
    } catch {
      if(visible && generation===viewGeneration) showProgress({phase:'reconnecting'});
    }
    if(visible && generation===viewGeneration) progressTimer=setTimeout(()=>updateProgress(generation),1000);
  }
  function refreshApps() {
    if (appsRequest) return;
    appsRequest=invoke('launcher_apps').then(inventory=>{
      apps=inventory; appsLoaded=true;
      if(visible && input.value.trim() && searchScope(input.value).source==='all') render(fileRows,'',filesPending);
    }).catch(error=>{if(visible) fail(error);}).finally(()=>{appsRequest=null;});
  }
  const paths={image:'M3 5h18v14H3z M4 17l5-5 3 3 3-4 5 6',audio:'M3 10v4m4-7v10m4-13v16m4-14v12m4-9v6',
    video:'M3 6h13v12H3z m13 4 5-3v10l-5-3',text:'m8 8-4 4 4 4m8-8 4 4-4 4m-3-11-2 14',
    app:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',chat:'M4 4h16v12H9l-5 4z M8 8h8m-8 4h5',
    contact:'M8 8a4 4 0 1 1 8 0a4 4 0 1 1-8 0M4 22v-2a8 5 0 0 1 16 0v2',
    mail:'M3 5h18v14H3z M3 6l9 7 9-7',
    calendar:'M4 5h16v15H4z M8 3v4m8-4v4M4 10h16',clip:'M8 5H5v16h14V5h-3M8 3h8v5H8z',
    'memory-graph':'M4 6l8-4 8 4-8 4z M4 11l8 4 8-4 M4 16l8 4 8-4',
    note:'M5 4h14v12l-4 4H5z M15 20v-4h4M8 8h8m-8 4h6',
    scope:'M5 5h14v14H5z M8 12h8m-3-3 3 3-3 3',
    quicklink:'m10 13 4-4m-5 6-2 2a3 3 0 0 1-4-4l3-3a3 3 0 0 1 4 0m4 4a3 3 0 0 0 4 0l3-3a3 3 0 0 0-4-4l-2 2',
    workflow:'M9 3h6v5H9z M5 16h6v5H5z M14 16h6v5h-6z M12 8v4m-4 4v-4h9v4',
    tool:'m7 8-4 4 4 4m10-8 4 4-4 4m-3-11-4 14',
    translation:'M2 5h12M8 2v3m3 0C10 10 6 14 2 16M5 8c1 3 3 5 6 7m0 7 5-12h1l5 12m-9-4h7',
    calculation:'M5 3h14v18H5z M8 7h8 M8 12h2m4 0h2m-8 4h2m4 0h2',
    widget:'M3 4h18v16H3z M3 9h18m-12 0v11',tab:'M3 5h18v14H3z M3 9h18m-14-3v2',file:'M6 3h8l4 4v14H6z M14 3v5h4',document:'M6 3h8l4 4v14H6z M9 12h6m-6 4h5'};
  function element(tag,cls,text='') {const el=document.createElement(tag);el.className=cls;el.textContent=text;return el;}
  function sizeLabel(n) {return n<1024?n+' B':n<1048576?Math.round(n/1024)+' KB':(n/1048576).toFixed(1)+' MB';}
  function resize() {
    $('widget-library').hidden=!!input.value.trim();
    showMonitor(visible && panel.hidden && !input.value.trim());
    const n=rows.length;
    const columns=Number(getComputedStyle(list).getPropertyValue('--columns'));
    const compact=list.classList.contains('compact-results');
    const cardRows=compact?0:Math.ceil(Math.min(n,featuredCount)/columns);
    const compactRows=Math.min(compact?10:5,Math.max(0,n-(compact?0:featuredCount)));
    const homeRows=Math.ceil(n/columns);
    const target=!panel.hidden ? (form.hidden ? 122+Math.max(1,Math.min(actionRows.length,7))*35 : formMode==='Note'?422:276) :
      rows[0]?.kind==='translation' ? Math.min(540,126+[...list.children].reduce((sum,row)=>sum+row.offsetHeight,0)) :
      input.value.trim() ? (n ? 126+cardRows*108+compactRows*34 : 165) : (columns===2 ? 124+homeRows*76 : 124+homeRows*96) + 218;
    if(height!==target) { height=target;invoke('launcher_layout',{height:target}).catch(fail); }
  }
  function fail(e) { $('status').textContent=String(e); }
  function highlight(scroll=false) {
    for (const [i,node] of [...list.children].entries()) {
      const checked=attachable(rows[i]) && marked.has(rows[i].id);
      node.dataset.active=String(i===selected);node.dataset.marked=String(Boolean(checked));
      node.setAttribute('aria-selected',String(marked.size?Boolean(checked):i===selected));
    }
    if(rows.length) {input.setAttribute('aria-activedescendant',list.children[selected].id);if(scroll)list.children[selected]?.scrollIntoView({block:'nearest'});}
    else input.removeAttribute('aria-activedescendant');
    $('open').disabled=!rows.length;
    const calc=copyKinds.includes(rows[selected]?.kind);
    const current=rows[selected];
    $('open').lastElementChild.textContent=current?.kind==='running-timer'?'Cancel timer':current?.kind==='desktop'?
      (current.id.startsWith('timer:')?'Start':current.id==='dictation:paste'?'Paste':current.id==='dictation:copy'?'Copy':'Run'):calc?'Copy':'Open';
    $('action-toggle').querySelector('span').textContent=marked.size?'Actions · '+marked.size:'Actions';
  }
  function icon(row,featured) {
    const box=element('div','file-icon');
    box.setAttribute('aria-hidden','true');
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.setAttribute('viewBox','0 0 24 24');
    const path=document.createElementNS(svg.namespaceURI,'path');
    const kind=row.kind==='compose'?'widget':['conversion','tool-result','calculation-history'].includes(row.kind)?'calculation':row.kind==='clipboard'?'clip':row.kind==='url'?'quicklink':row.kind;
    path.setAttribute('d',paths[kind]||paths.file);svg.append(path);box.append(svg);
    if(featured && (row.kind==='app' || row.kind==='image')) {
      const app=row.kind==='app';
      const key=app?'app:'+row.id+':'+row.path:'image:'+row.id;
      if(!thumbnails.has(key)) {
        if(thumbnails.size>=40)thumbnails.delete(thumbnails.keys().next().value);
        thumbnails.set(key,(app ? invoke('launcher_app_icon',{bundleId:row.id}) : invoke('launcher_thumbnail',{id:row.id})).catch(()=>null));
      }
      thumbnails.get(key).then(src=>{if(src&&box.isConnected){const img=element('img','');img.alt='';img.src=src;box.replaceChildren(img);}});
    }
    return box;
  }
  function render(next,status,waiting=false) {
    const keep=chosen?rows[selected]:null;
    const scope=searchScope(input.value);
    fileRows=next;filesPending=waiting;
    const local=barMatches(scope.query,barState);
    const command=scope.source==='all'&&commandMatch(scope.query,barState.tools);
    if(desktopScopes.includes(scope.source))rows=desktopRows(scope,barState);
    else if(scope.source==='all' && timerSeconds(scope.query))rows=desktopRows(scope,barState);
    else if(scope.source==='contacts')rows=contactRows;
    else if(scope.source==='note')rows=scope.query?[{id:'capture',kind:'remember',name:scope.query,path:'Personal memory',preview:'Return to remember'}]:[];
    else if(scope.source==='memory')rows=scope.query?memoryRows:[{id:'graph',kind:'memory-graph',name:'Open memory library',path:'Personal memory',preview:'Search, focus and explore corrections'}];
    else if(scope.source==='gmail')rows=mailRows;
    else if(['translate','calendar','clipboard','calculations','notes'].includes(scope.source)||(scope.source==='all'&&(unitQuery(scope.query)||/^convert\s+.+/i.test(scope.query))))rows=shelfRows;
    else if(scope.source==='favorites')rows=local.favorites.slice(0,limit);
    else if(scope.source==='recent')rows=local.recent.slice(0,limit);
    else if(scope.source==='files')rows=fileRows;
    else if(scope.source==='tabs')rows=tabRows;
    else if(scope.source==='tools')rows=barState.tools.filter(tool=>nameMatch(scope.query,tool.title+' '+tool.prefix))
      .map(spec=>({id:spec.id,kind:'tool',name:spec.title,path:'Commands',preview:spec.prefix+' '+spec.hint,spec,value:''}));
    else if(libraryKind[scope.source])rows=local.library.filter(row=>row.kind===libraryKind[scope.source]).slice(0,limit);
    else if(command&&shelfRows.length)rows=shelfRows;
    else if(command)rows=[{id:command.spec.id,kind:'tool',name:command.spec.title,path:'Commands',
      preview:command.value||command.spec.hint,...command}];
    else rows=launcherResults(input.value,next,apps,limit,chatRows,tabRows,contactRows,barState,memoryRows);
    const retained=keep==null?-1:rows.findIndex(r=>rowKey(r)===rowKey(keep));
    selected=retained<0?0:retained;
    const home = !input.value.trim();
    list.classList.toggle('home',home);
    list.classList.toggle('search-results',!home);
    const compact=compactScopes.includes(scope.source)||(rows.length===1&&['url',...copyKinds].includes(rows[0].kind));
    list.classList.toggle('compact-results',compact);
    const nodes=rows.map((r,i)=>{
      if(home){
        const card=element('div','row card');card.id=rowKey(r);card.dataset.card=r.id;card.dataset.kind=r.kind;card.title=r.preview||r.path;card.role='option';
        const glyph=element('span','card-mark',r.kind==='widget'?'':r.mark||'☆');
        glyph.setAttribute('aria-hidden','true');
        card.append(glyph,element('strong','',r.name),element('small','',(r.kind==='widget'&&overview[r.id])||r.preview));
        card.onmousedown=e=>e.preventDefault();
        card.onclick=()=>{selected=i;chosen=true;highlight();act('open').catch(fail);};
        return card;
      }
      const featured=!compact&&i<featuredCount, li=element('div',featured?'row card result-card':'row compact');li.dataset.kind=r.kind;li.id=r.kind+'-'+r.id;li.role='option';li.title=r.kind==='workflow'?'Last: '+r.lastOutcome+' · Next: '+r.nextLabel:r.path;
      const slash=r.path.lastIndexOf('/'), parent=r.path.slice(0,slash).replace(/^\/Users\/[^/]+(?=\/|$)/,'~');
      li.append(icon(r,featured));
      if(featured){
        li.append(element('strong','',r.name));
        if(r.kind==='workflow' && r.nextLabel) {
          li.append(element('small','',r.lastOutcome),element('small','','Next · '+r.nextLabel));
        } else if(r.kind!=='app')li.append(element('small','',r.alias ? 'Alias · '+r.alias : r.preview || parent || (Number.isFinite(r.size) ? sizeLabel(r.size) : '')));
      }else{
        const copy=element('div','copy');
        copy.append(element('div','name',r.name),element('div','path',fileResult(r)?parent:r.preview||r.path));
        li.append(copy);
      }
      li.onmousedown=e=>e.preventDefault();
      li.onclick=e=>{
        selected=i;chosen=true;rangeStart=null;
        if(e.shiftKey && attachable(r)){
          if(marked.has(r.id))marked.delete(r.id);
          else if(marked.size<4)marked.set(r.id,r.name);
          else fail('Choose up to four files.');
          highlight();return;
        }
        highlight();act(e.metaKey?'reveal':'open');
      };
      return li;
    });
    list.replaceChildren(...nodes);
    $('matches').hidden=!panel.hidden;input.setAttribute('aria-expanded',String(panel.hidden));
    const empty=scope.source==='translate' ? shelfStatus||'Type English or Russian after tr: or translate:' :
      scope.source==='contacts' && !scope.query ? 'Type a contact name' :
      scope.source==='gmail' && !scope.query && !scope.inbox ? 'Type a Gmail search' :
      scope.source==='clipboard' ? shelfStatus||'No matching clips' :
      scope.source==='calendar' ? shelfStatus||'No matching events in the next 30 days' :
      scope.source==='quicklinks' || scope.source==='snippets' ? 'Add one from Actions (⌘K)' : 'No matches';
    const emptyHints={note:'Type the memory to save',memory:'No matching memories',files:'Type a filename or phrase',tabs:'No matching connected tabs',
      recent:scope.query?'No matching recent items':'Recently used results appear here',calculations:'Copy a calculation to add it to history',
      timers:'Try 10m, 45 seconds, or 1h',hotkeys:'Select a command and press ⌘K to assign a shortcut',notes:'No matching notes · ⌘K to create one'};
    $('empty').hidden=Boolean(rows.length);$('empty').textContent=waiting?(scope.source==='translate'?'Translating on this Mac…':'Searching…'):emptyHints[scope.source]||empty;
    $('status').textContent=status||(rows.length ? rows.length+(rows.length===1?' result':' results') : '');$('more').querySelector('span').textContent=limit===50?'Top 10':'More';
    $('contacts-access').hidden=!['all','contacts'].includes(scope.source)||contactAccess!=='ask';
    $('open').hidden=home;
    $('calendar-access').hidden=scope.source!=='calendar'||calendarAccess!=='ask';
    $('more').hidden=home||[...desktopScopes,'translate','clipboard','calendar','tools','calculations','notes','memory','note'].includes(scope.source);
    $('more').title=limit===50?'Show the top 10 (Shift + Command + Return)':'Show up to 50 (Shift + Command + Return)';
    $('ask').disabled=!input.value.trim();highlight();resize();
  }
  let captureKey=null;
  function search(reset=true) {
    clearTimeout(delay);clearTimeout(enrich);clearTimeout(memoryTimer);clearTimeout(timerExpiry);const token=++epoch, q=input.value.trim();
    const scope=searchScope(q);
    contactLookup=null;
    if(reset){
      limit=10;chosen=false;chatRows=[];tabRows=[];contactRows=[];mailRows=[];shelfRows=[];memoryRows=[];
      contactAccess='';calendarAccess='';shelfStatus='';list.scrollTop=0;
      render([],'',Boolean(scope.query||scope.inbox) && !libraryKind[scope.source] && scope.source!=='favorites');
    }
    if(scope.source==='translate'){
      if(!scope.query)return;
      delay=setTimeout(async()=>{
        try{
          const data=await bar('translate',{query:scope.query});
          if(token!==epoch)return;
          shelfRows=data.results.map((name,i)=>({kind:'translation',name,id:'translation-'+i,path:scope.query,
            preview:i?'Alternative':data.direction+' · Offline'}));
          render([],'');
        }catch(error){
          if(token!==epoch)return;
          shelfStatus=String(error);
          render([],'');
        }
      },200);
      return;
    }
    if(scope.source==='timers'){
      invoke('desktop_timers').then(ids=>{
        if(token!==epoch)return;
        barState.timers=ids;render([],'');
        const deadlines=ids.map(id=>Number(id.split('.')[1])*1000-Date.now()).filter(ms=>ms>0);
        if(deadlines.length)timerExpiry=setTimeout(()=>{if(visible&&token===epoch)search(false);},Math.min(...deadlines)+50);
      }).catch(e=>{if(token===epoch)fail(e);});
    }
    if(desktopScopes.includes(scope.source)||scope.source==='widget'||scope.source==='note'||timerSeconds(q))return;
    const fetchMemories=async(attempt=0)=>{
      if(token!==epoch)return;
      try{
        const scoped=scope.source==='memory';
        const data=await bar('brain_recall',{query:scope.query,limit:scoped?limit:3});
        if(token!==epoch)return;
        memoryRows=(data.results||[]).map(r=>({id:r.id,kind:'memory-graph',name:r.excerpt||r.text,
          path:'Personal memory',preview:'Memory · '+(r.matched_by?.includes('meaning')?'Related meaning':r.effective_from)}));
        render(fileRows,scoped&&data.semantic==='unavailable'?'Word search · Studio unavailable':'',scoped?data.semantic_pending:filesPending);
        if(data.semantic_pending && attempt<35)memoryTimer=setTimeout(()=>fetchMemories(attempt+1),Math.min(900,180+attempt*75));
      }catch(e){if(token===epoch&&scope.source==='memory')fail(e);}
    };
    if(scope.source==='memory'){
      if(scope.query)memoryTimer=setTimeout(fetchMemories,100);
      return;
    }
    if(!q || webURL(q) || calculate(q)!==null)return;
    const unit=scope.source==='all' ? unitQuery(scope.query)||(/^convert\s+(.+)$/i.exec(q)?.[1]) : null;
    if(unit || ['clipboard','calendar','notes','calculations'].includes(scope.source)){
      delay=setTimeout(async()=>{
        try {
          const data=unit ? await bar('tool',{tool:{id:'convert',args:{expression:unit}}}) :
            scope.source==='clipboard' ? await bar('clipboard',{query:scope.query}) :
            scope.source==='calendar' ? await invoke('launcher_calendar',{query:scope.query,authorize:false}) :
            {rows:await bar(scope.source==='notes'?'notes_search':'calculations',{query:scope.query})};
          if(token!==epoch)return;
          if(unit) shelfRows=[{id:'unit',kind:'conversion',name:data.text,path:unit,preview:'Return to copy'}];
          else {
            shelfRows=data.rows||[];
            calendarAccess=data.access||'';
            shelfStatus=scope.source==='clipboard'&&!data.days?'Clipboard history is off · ⌘K to enable':
              data.access==='ask'?'Enable Calendar to search upcoming events':
              data.access==='denied'?'Allow Calendar in System Settings → Privacy & Security':
              data.access==='unavailable'?'Calendar requires macOS 14 or later':'';
          }
          render([],scope.source==='clipboard'&&data.days?data.days+'-day retention':'');
        }catch(error){if(token===epoch)render([],String(error));}
      },scope.source==='calendar'||scope.source==='clipboard'?100:30);
      return;
    }
    if(libraryKind[scope.source]||['favorites','recent'].includes(scope.source)||
        (scope.source==='all'&&commandMatch(scope.query,barState.tools))){
      if(!reset)render(fileRows,'',filesPending);
      return;
    }
    if(scope.source==='files'&&!scope.query)return;
    if(scope.source==='contacts' || scope.source==='all' && /^[\p{L}][\p{L}\p{M}\p{N} .’'-]{1,99}$/u.test(q)) {
      let request;
      contactLookup=()=>request ||= invoke('launcher_contacts',{query:scope.query,authorize:false}).then(found=>{
        if(token!==epoch)return;
        contactAccess=found.access;
        contactRows=(found.contacts||[]).map(person=>({id:person.id,kind:'contact',name:person.name,preview:'Open contact card',path:'Apple Contacts'}));
        const status=scope.source==='contacts' && found.access==='denied' ?
          'Allow Selflayer in System Settings → Privacy & Security → Contacts.' : '';
        render(fileRows,status,scope.source==='all'&&filesPending);
      }).catch(error=>{if(token===epoch&&scope.source==='contacts')render([],String(error));});
    }
    if(scope.source==='contacts'){delay=setTimeout(contactLookup,50);return;}
    if(scope.source==='gmail'){
      if(!scope.query&&!scope.inbox)return;
      delay=setTimeout(async()=>{
        try {
          const result=await invoke('launcher_mail_search',{query:scope.query,inbox:scope.inbox,limit});
          if(token!==epoch)return;
          mailRows=result.rows;
          render([],result.status);
        }catch(error){if(token===epoch)render([],String(error));}
      },240);
      return;
    }
    if(scope.source==='all' && scope.query.length>=2)memoryTimer=setTimeout(fetchMemories,150);
    let refined=false;
    const fetchLayer=async semantic=>{
      try {
        const scoped=['files','tabs'].includes(scope.source);
        const result=await invoke('launcher_query',{query:scope.query,limit,semantic,...(scoped?{source:scope.source}:{})});
        if(token!==epoch||(!semantic&&refined))return;
        if(semantic)refined=true;
        tabRows=result.tabs||[];
        render(result.rows,result.status,Boolean(scope.query)&&!semantic&&
          (scope.source==='tabs'?!tabRows.length:!result.rows.length));
      }catch(e){if(token===epoch)fail(e);}
    };
    delay=setTimeout(()=>{
      contactLookup?.();
      fetchLayer(false);
      if(scope.source!=='all')return;
      invoke('chat_search',{query:q,limit}).then(found=>{
        if(token!==epoch)return;
        chatRows=found; render(fileRows,'',filesPending);
      }).catch(e=>{if(token===epoch)fail(e);});
    },35);
    if(scope.query)enrich=setTimeout(()=>fetchLayer(true),210);
  }
  function editItem(kind,name='',value='',id=null){
    const kindName={quicklink:'Quicklink',snippet:'Snippet',note:'Note'}[kind];
    return editAction(kindName,name,value,async(title,content)=>{
      await bar(kind==='note'?'save_note':'save_item',{kind,item:id,name:title,value:content});
      await refreshBar();search();
    },{valuePlaceholder:kind==='quicklink'?'https://example.com/search?q={query}':
      kind==='snippet'?'Use {{date}} or {{time}} for the current value.':'Write a note…'});
  }
  async function openQuicklink(row,query=null){
    await invoke('launcher_quicklink',{id:row.id,query});
    await invoke('launcher_hide');
    bar('chosen',{row}).then(silentRefresh).catch(()=>{});
  }
  function itemActions(row,scope) {
    const out=[];
    const add=(name,run,key='')=>out.push({name,run,key});
    const open=name=>add(name,()=>act('open',row),'↵');
    const setAlias=()=>editAction('Alias',stateEntry(barState,row)?.alias||'',null,async name=>{
      await bar('alias',{row,value:name});await refreshBar();
    },{placeholder:'e.g. sett'});
    if(row?.kind==='desktop'){
      open(row.id==='dictation:paste'?'Paste here':row.name);
    }else if(row?.kind==='running-timer'){
      open('Cancel timer');
    }else if(fileResult(row)){
      open('Open file');
      add('Reveal in Finder',()=>act('reveal',row),'⌘↵');
      add('Copy path',()=>copy(row.path));
    }else if(row?.kind==='contact'){
      open('Open in Contacts');
      add('Copy name',()=>copy(row.name));
    }else if(row?.kind==='tab'){
      open('Focus tab');
      add('Copy link',()=>copy(row.path));
      add('Save tab as Quicklink',()=>editItem('quicklink',row.name.slice(0,80),row.path));
    }else if(row?.kind==='url'){
      open('Open in browser');
      add('Copy link',()=>copy(row.path));
      add('Save as quicklink',()=>editItem('quicklink',row.name.slice(0,80),row.path));
    }else if(row?.kind==='note'){
      open('Read or edit note');
      add('Copy note',async()=>copy((await bar('get_note',{item:row.id})).content));
      add('Delete note…',()=>editAction('Delete note', '', null, async name=>{
        if(name!==row.name)throw Error('Enter the note title exactly as shown.');
        await bar('delete_note',{item:row.id});
        await refreshBar();search();
      },{nameLabel:'Type the title to delete',placeholder:row.name,submit:'Delete'}));
    }else if(row?.kind==='translation'){
      open('Copy translation');
      add('Copy original',()=>copy(row.path));
      add('Translate back',()=>setQuery('tr: '+row.name));
    }else if(['calculation','conversion','tool-result','calculation-history'].includes(row?.kind)){
      open('Copy result');
      if(row.kind!=='tool-result'){
        add('Copy expression',()=>copy(row.path));
        add('Use result as input',()=>setQuery(row.name));
        if(row.kind==='calculation-history'){
          add('Use expression as input',()=>setQuery(row.path));
          add('Remove from history',async()=>{await bar('calculation_remove',{item:row.id});search();});
        }
      }
    }else if(row?.kind==='workflow'){
      open('Open workflow');
      if(row.runnable)add(row.runLabel||'Run now',async()=>{
        await bar('workflow_run',{workflow:row.id});
        await refreshBar(true);$('status').textContent='Run requested';
      });
      if(row.lastRun)add('Copy last outcome',()=>copy(row.lastOutcome+' · '+mediaDate(row.lastRun)));
      if(row.nextLabel)add('Copy next run',()=>copy(row.nextLabel));
    }else if(row?.kind==='calendar'){
      open('Open Calendar');
      add('Copy event details',()=>copy(row.name+' · '+row.preview+' · '+row.path));
    }else if(row?.kind==='clipboard'){
      open('Copy clip');
      add('Remove clip',async()=>{await bar('clipboard_remove',{item:row.id});search();});
    }else if(row?.kind==='snippet'||row?.kind==='quicklink'){
      open(row.kind==='snippet'?'Copy snippet':row.parameterized?'Enter search term':'Open quicklink');
      if(row.kind==='snippet')add('Copy raw snippet',async()=>copy((await bar('get_item',{item:row.id})).content));
      add(row.kind==='snippet'?'Edit snippet':'Edit quicklink',async()=>{
        const item=await bar('get_item',{item:row.id});
        if(!panel.hidden)editItem(row.kind,item.name,item.content,row.id);
      });
      add(row.kind==='snippet'?'Remove snippet':'Remove quicklink',async()=>{
        await bar('delete_item',{item:row.id});await refreshBar();search();
      });
    }else if(row?.kind==='tool'){
      open(row.value?'Run command':'Use command');
    }else if(row){
      open('Open');
      if(row.kind==='app')add('Reveal in Finder',()=>act('reveal',row),'⌘↵');
    }
    if(['desktop','widget','tool'].includes(row?.kind)){
      const id=row.kind==='desktop'?row.id:row.kind+':'+row.id;
      const current=barState.bindings?.[id]||'';
      const bind=async chord=>{
        await invoke('desktop_bind',{id,chord});
        Object.assign(barState,await invoke('desktop_catalog'));
        render(fileRows,'');
      };
      add(current?'Change global hotkey':'Assign global hotkey',()=>editAction('Command hotkey',current,null,bind,
        {nameLabel:'Shortcut · '+row.name,placeholder:'e.g. ctrl+option+l'}),current);
      if(current)add('Remove global hotkey',()=>bind(''));
    }
    if(marked.size||attachable(row))add(marked.size?'Attach '+marked.size+' to chat':'Attach to chat',()=>act('attach',row),'⇧⌥⌘↵');
    if(pinnable(row)){
      const saved=stateEntry(barState,row);
      add(saved?.pinned?'Remove favorite':'Add favorite',async()=>{await bar('pin',{row,value:!saved?.pinned});await refreshBar();});
      add(saved?.alias?'Edit alias':'Set alias',setAlias);
      if(saved?.alias)add('Remove alias',async()=>{await bar('alias',{row,value:''});await refreshBar();});
    }
    if(scope.source==='clipboard'){
      const retention=(label,days)=>add(label,async()=>{await bar('clipboard_retention',{days});search();});
      retention('Keep history for 1 day',1);
      retention('Keep history for 7 days',7);
      retention('Keep history for 30 days',30);
      retention('Turn history off and clear',0);
      add('Clear clipboard history',async()=>{await bar('clipboard_clear');search();});
    }
    if(!input.value.trim()||scope.source==='quicklinks')add('New quicklink',()=>editItem('quicklink'));
    if(!input.value.trim()||scope.source==='snippets')add('New snippet',()=>editItem('snippet'));
    if(!input.value.trim()||scope.source==='notes')add('New note',()=>editItem('note'));
    if(scope.source!=='clipboard')add('Clipboard history',()=>setQuery('Clipboard: '));
    if(!input.value.trim()){
      add('Search calendar',()=>setQuery('Calendar: '));
      add('Search workflows',()=>setQuery('Workflows: '));
      add('Browse commands',()=>setQuery('Tools: '));
      add('Find favorites',()=>setQuery('Favorites: '));
      add('Find quicklinks',()=>setQuery('Quicklinks: '));
      add('Find snippets',()=>setQuery('Snippets: '));
      add('Recent items',()=>setQuery('Recent: '));
      add('Calculator history',()=>setQuery('Calculations: '));
      add('Search notes',()=>setQuery('Notes: '));
      add('Browse open tabs',()=>setQuery('Tabs: '));
      add('Search files',()=>setQuery('Files: '));
    }
    if(input.value.trim() && scope.source==='all')add('Show more results',()=>act('more'),'⇧⌘↵');
    return out;
  }
  let availableActions=[];
  function paintActionFocus() {
    const options=[...$('action-list').children];
    for(const [i,node] of options.entries())node.setAttribute('aria-selected',String(i===actionIndex));
    if(options[actionIndex]){
      actionFilter.setAttribute('aria-activedescendant',options[actionIndex].id);
      options[actionIndex].scrollIntoView({block:'nearest'});
    }else actionFilter.removeAttribute('aria-activedescendant');
  }
  function filterActions(){
    actionIndex=0;
    actionRows=availableActions.filter(a=>nameMatch(actionFilter.value,a.name));
    $('action-list').replaceChildren(...actionRows.map((action,i)=>{
      const option=element('div','secondary-action');option.id='action-'+i;option.role='option';
      option.append(element('span','',action.name),element('kbd','',action.key));
      option.onmousedown=e=>e.preventDefault();option.onclick=()=>performAction(action);
      return option;
    }));
    $('action-status').textContent=actionRows.length?'':'No matching actions';
    paintActionFocus();resize();
  }
  function openActions(){
    if(!panel.hidden)return;
    const row=rows[selected];
    availableActions=itemActions(row,searchScope(input.value));
    $('action-title').textContent=row?.name||'Actions';
    panel.hidden=false;$('matches').hidden=true;input.setAttribute('aria-expanded','false');
    formSave=null; form.hidden=true;$('action-picker').hidden=false;$('action-status').textContent='';
    actionFilter.value='';filterActions();actionFilter.focus();
  }
  function closeActions(){
    panel.hidden=true;formSave=null;$('matches').hidden=false;input.setAttribute('aria-expanded','true');
    resize();input.focus();
  }
  async function performAction(action){
    if(!action)return;
    const generation=viewGeneration;
    try{
      const pending=action.run();
      // Editors replace the action list in place.
      if(formSave || action.name==='Edit snippet' || action.name==='Edit quicklink'){
        await pending;return;
      }
      if(!panel.hidden)closeActions();
      await pending;
    }catch(e){
      if(visible && generation===viewGeneration){
        if(panel.hidden)fail(e);else $('action-status').textContent=String(e);
      }
    }
  }
  function editAction(kind,name,value,save,options={}){
    formSave=save;formMode=kind;panel.hidden=false;$('matches').hidden=true;
    input.setAttribute('aria-expanded','false');
    $('action-picker').hidden=true;form.hidden=false;
    $('action-title').textContent=kind;
    $('action-name-label').firstElementChild.textContent=options.nameLabel||(kind==='Alias'?'Alias':'Name');
    $('action-name').value=name;$('action-name').placeholder=options.placeholder||'';
    $('action-name').maxLength=options.submit==='Open'?300:80;
    const valueLabel=$('action-value-label'), field=$('action-value');
    valueLabel.hidden=value===null;
    valueLabel.firstElementChild.textContent={Quicklink:'URL or path',Note:'Note text'}[kind]||'Snippet text';
    field.value=value??'';field.required=value!==null&&kind!=='Note';
    field.rows=kind==='Note'?8:3;field.placeholder=options.valuePlaceholder||'';
    form.querySelector('button[type=submit]').textContent=options.submit||'Save';
    $('action-status').textContent='';$('action-name').focus();resize();
  }
  $('action-name').addEventListener('keydown',event=>{
    if(formMode!=='Command hotkey'||!(event.metaKey||event.ctrlKey||event.altKey))return;
    const key=event.code.replace(/^(?:Key|Digit|Arrow)/,'').toLowerCase();
    if(!/^(?:[a-z0-9]|f(?:[1-9]|1[0-9]|20)|up|down|left|right|space)$/.test(key))return;
    event.preventDefault();event.stopPropagation();
    event.target.value=[event.ctrlKey&&'ctrl',event.altKey&&'option',event.shiftKey&&'shift',event.metaKey&&'cmd',key].filter(Boolean).join('+');
  });
  actionFilter.addEventListener('input',filterActions);
  $('action-close').onclick=closeActions;
  $('action-back').onclick=()=>{closeActions();openActions();};
  form.onsubmit=async e=>{
    e.preventDefault();
    if(!formSave)return;
    const save=formSave, button=form.querySelector('button[type=submit]');
    button.disabled=true;
    try{
      await save($('action-name').value,$('action-value').value);
      if(formSave===save){closeActions();$('status').textContent=button.textContent==='Delete'?'Deleted':'Saved';}
    }catch(e){if(formSave===save)$('action-status').textContent=String(e);}
    finally{button.disabled=false;}
  };
  async function act(action,target=null) {
    if(action==='actions'){panel.hidden?openActions():closeActions();return;}
    if(action==='hide'){opening=null;await invoke('launcher_hide');return;}
    if(opening===viewGeneration)return;
    if(action==='extend-up'||action==='extend-down'){
      if(!rows.length)return;
      if(rangeStart===null){rangeStart=selected;initialMarks=new Map(marked);}
      const next=Math.max(0,Math.min(rows.length-1,selected+(action==='extend-down'?1:-1))), nextMarks=new Map(initialMarks);
      for(const r of rows.slice(Math.min(rangeStart,next), Math.max(rangeStart,next)+1))if(attachable(r))nextMarks.set(r.id,r.name);
      if(nextMarks.size>4){fail('Choose up to four files.');return;}
      marked=nextMarks;selected=next;chosen=true;highlight(true);return;
    }
    if(action==='next'||action==='previous'){rangeStart=null;if(rows.length){chosen=true;selected=Math.max(0,Math.min(rows.length-1,selected+(action==='next'?1:-1)));highlight(true);}return;}
    if(action==='more'){if(input.value.trim()){limit=limit===50?10:50;search(false);}return;}
    if(!input.value.trim() && action!=='open' && !target)return;
    const generation=viewGeneration, query=input.value;
    opening=generation;
    try {
      if(action==='attach'){
        const file=target||rows[selected];
        const ids=marked.size?[...marked.keys()]:(attachable(file)?[file.id]:[]);
        if(ids.length)await invoke('launcher_attach',{ids});
        return;
      }
      if(action==='ask'){await invoke('launcher_ask',{question:query.trim()});return;}
      // Wait for higher-priority sources before acting on the default selection.
      if(query.trim() && !chosen && !target && !['desktop','running-timer'].includes(rows[selected]?.kind)) {
        const pending=[contactLookup?.()];
        if(searchScope(query).source==='all' && calculate(query)===null && !webURL(query) && !appsLoaded)pending.push(appsRequest);
        await Promise.allSettled(pending);
      }
      if(opening!==generation || !visible || generation!==viewGeneration || query!==input.value || (!rows.length && !target))return;
      const row=target||rows[selected], reveal=action==='reveal';
      if(reveal && row.kind!=='app' && !fileResult(row))return;
      if(row.kind==='desktop'){
        const result=await invoke('desktop_run',{id:row.id});
        if(visible&&generation===viewGeneration){
          if(row.id.startsWith('timer:')){setQuery('Timers: ');}
          else $('status').textContent=result;
        }
        return;
      }else if(row.kind==='running-timer'){
        barState.timers=await invoke('desktop_timers',{cancel:row.id});
        render([],'Timer cancelled');return;
      }else if(['calculation','conversion','calculation-history'].includes(row.kind)){
        await copy(row.name);
        if(row.kind!=='calculation-history'){
          await bar('calculation_save',{expression:row.path,result:row.name});
        }
      }else if(row.kind==='scope'){
        setQuery(row.id+': ');
      }else if(row.kind==='url'){
        await invoke('launcher_open_url',{url:row.path});await invoke('launcher_hide');
      }else if(row.kind==='remember'){
        const key=captureKey ||= crypto.randomUUID();
        await bar('brain_remember',{value:row.name,key});
        if(visible&&generation===viewGeneration&&query===input.value){setQuery('');$('status').textContent='Remembered';}
        return;
      }else if(row.kind==='memory-graph'){
        await bar('brain_graph',{item:row.id});await invoke('launcher_hide');return;
      }else if(row.kind==='note'){
        const item=await bar('get_note',{item:row.id});
        if(visible&&generation===viewGeneration&&query===input.value)editItem('note',item.name,item.content,row.id);
      }else if(row.kind==='workflow'){
        await invoke('launcher_workflow',{id:row.id});
        await invoke('launcher_hide');
      }else if(row.kind==='calendar'){
        await invoke('launcher_open_app',{bundleId:'com.apple.iCal',reveal:false});
        await invoke('launcher_hide');
      }else if(row.kind==='tool'){
        if(!row.value){setQuery(row.spec.prefix+' ');return;}
        const result=await bar('tool',{tool:toolCall(row.spec,row.value)});
        $('status').textContent=result.text;
        if(row.spec.id!=='notify'&&result.count){
          shelfRows=[{id:'tool-output',kind:'tool-result',name:result.text,path:row.spec.title,preview:'Return to copy'}];
          rows=shelfRows;render([],'');
        }
      }else if(row.kind==='tool-result'||row.kind==='translation'){
        await copy(row.name);
      }else if(row.kind==='quicklink'){
        if(row.parameterized){
          editAction(row.name,'',null,term=>openQuicklink(row,term),{nameLabel:'Search term',submit:'Open'});
        }else await openQuicklink(row);
        return;
      }else if(row.kind==='snippet' || row.kind==='clipboard'){
        const value=await bar(row.kind==='snippet'?'snippet_text':'clipboard_get',{item:row.id});
        await copy(value);
      }else if(row.kind==='contact'){
        if(!reveal){await invoke('launcher_open_contact',{id:row.id});await invoke('launcher_hide');}
      }else if(row.kind==='mail'){
        if(!reveal){await invoke('launcher_open_mail',{id:row.id,account:row.account||null});await invoke('launcher_hide');}
      }else if(row.kind==='chat'){
        if(!reveal)await invoke('chat_resume',{id:row.id});
      }else if(row.kind==='compose'){
        await invoke('launcher_open_widget',{id:'builder',draft:row.draft});
      }else if(row.kind==='widget'){
        if(!reveal)await invoke('launcher_open_widget',{id:row.id});
      }else if(row.kind==='app'){
        await invoke('launcher_open_app',{bundleId:row.id,reveal});
        if(visible && generation===viewGeneration) await invoke('launcher_hide');
      }else await invoke('launcher_open',{id:row.id,reveal});
      if(!reveal&&pinnable(row))bar('chosen',{row}).then(silentRefresh).catch(()=>{});
    }catch(e){if(visible && generation===viewGeneration)fail(e);}finally{if(opening===generation)opening=null;}
  }
  document.addEventListener('keydown',e=>{
    if(!panel.hidden || input.value.trim() || e.metaKey || e.altKey || e.ctrlKey || e.shiftKey || e.isComposing)return;
    const columns=Number(getComputedStyle(list).getPropertyValue('--columns'));
    const step={ArrowLeft:-1,ArrowRight:1,ArrowUp:-columns,ArrowDown:columns}[e.key];
    if(step!==undefined){e.preventDefault();e.stopImmediatePropagation();chosen=true;selected=Math.min(rows.length-1,Math.max(0,selected+step));highlight();}
  });
  input.addEventListener('input',()=>{captureKey=null;rangeStart=null;search();});
  document.addEventListener('keydown',e=>{
    if(!panel.hidden) {
      if(e.isComposing)return;
      if(e.key==='Escape'||launcherAction(e)==='actions'){e.preventDefault();closeActions();return;}
      if(!form.hidden || e.metaKey || e.ctrlKey || e.altKey || e.shiftKey)return;
      if(e.key==='ArrowDown'||e.key==='ArrowUp'){
        e.preventDefault();actionIndex=Math.min(Math.max(0,actionIndex+(e.key==='ArrowDown'?1:-1)),Math.max(0,actionRows.length-1));paintActionFocus();
      }else if(e.key==='Enter'&&e.target===actionFilter){
        e.preventDefault();performAction(actionRows[actionIndex]);
      }
      return;
    }
    const home=!input.value.trim()&&!e.ctrlKey&&!e.metaKey&&!e.altKey&&!e.shiftKey&&!e.isComposing;
    if(home && (e.key==='ArrowRight'||e.key==='ArrowLeft')){
      e.preventDefault();act(e.key==='ArrowRight'?'next':'previous').catch(fail);return;
    }
    const action=launcherAction(e);
    if(action&&(action!=='ask'||input.value.trim())){e.preventDefault();act(action).catch(fail);}
  });
  for(const id of ['open','ask','more']) $(id).onclick=()=>act(id).catch(fail);
  $('action-toggle').onclick=openActions;
  $('calendar-access').onclick=async()=>{
    try {
      const generation=viewGeneration;
      const result=await invoke('launcher_calendar',{query:'',authorize:true});
      if(generation!==viewGeneration)return;
      if(result.access==='ready')search();
      else fail('Allow Calendar in System Settings → Privacy & Security.');
    }catch(e){fail(e);}
  };
  $('contacts-access').onclick=async()=>{
    const generation=viewGeneration;
    try {
      const result=await invoke('launcher_contacts',{query:'',authorize:true});
      if(!visible||viewGeneration!==generation)return;
      if(result.access==='ready')search();
      else { $('contacts-access').hidden=true;fail('Allow Selflayer in System Settings → Privacy & Security → Contacts.'); }
    }catch(error){fail(error);}
  };
  function reset(){panel.hidden=true;formSave=null;input.value='';height=68;marked.clear();rangeStart=null;search();input.focus();}
  function opened(event){
    visible=true;document.documentElement.dataset.open='true';
    revision=null;clearTimeout(progressTimer);reset();if(typeof event?.payload==='string')setQuery(event.payload);showProgress({phase:'starting'});refreshApps();
    const generation=++viewGeneration;workflowRefresh=Date.now()+15000;updateProgress(generation);refreshBar(true).catch(()=>{});
    invoke('desktop_catalog').then(v=>{
      if(visible&&generation===viewGeneration){Object.assign(barState,v);render(fileRows,$('status').textContent,filesPending);}
    }).catch(fail);
    invoke('launcher_overview').then(v=>{
      if(!visible||viewGeneration!==generation)return;
      overview.engine=v.model==='qwen3.5:4b'?'Qwen3.5 4B':v.model;
      overview.harness=v.profile+' · Tools & skills';
      if(!input.value.trim())render([],'');
    }).catch(()=>{});
  }
  function closed(){
    visible=false;showMonitor(false);document.documentElement.dataset.open='false';
    ++viewGeneration;++epoch;clearTimeout(progressTimer);clearTimeout(delay);clearTimeout(enrich);clearTimeout(memoryTimer);clearTimeout(timerExpiry);
  }
  window.__TAURI__.event.listen('launcher-open',opened);
  window.__TAURI__.event.listen('launcher-closed',closed);
  window.addEventListener('focus',()=>{if(panel.hidden)input.focus();});window.addEventListener('resize',()=>{if(visible)resize();});reset();
  const w=window.__TAURI__.window?.getCurrentWindow();
  w?.isVisible().then(v=>{if(v&&!visible)opened();}).catch(()=>{});
}
