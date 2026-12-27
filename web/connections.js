(() => {
  const el = id => document.getElementById(id);
  const panel = el('connections-panel');
  if (!panel || new URLSearchParams(location.search).has('island')) return;
  const invoke = async (name, args) => window.__TAURI__.core.invoke(name, args);
  const definitions = [
    ['mac','Mac permissions',[
      ['microphone','Microphone','Dictation and Selfie Live.','mac'],
      ['accessibility','Accessibility','Global shortcuts, paste and app controls.','mac'],
      ['calendar','Calendars','Full access lets Punk Bar and Selfie read events.','native'],
      ['screen','Screen recording','Screenshots and questions about your screen.','native'],
      ['contacts','Contacts','Find people in Punk Bar.','native'],
      ['reminders','Reminders','Create bill reminders from approved workflows.','native'],
      ['notifications','Notifications','Timers and local alerts. Focus may silence them.','notifications'],
      ['files','Files and folders','Test opens Desktop, Documents, Downloads and iCloud Drive. macOS may ask for access.','manual'],
    ]],
    ['mac','Automation',[
      ['com.google.Chrome','Google Chrome'],['com.apple.Notes','Notes'],['com.apple.Safari','Safari'],
      ['com.brave.Browser','Brave'],['com.microsoft.edgemac','Microsoft Edge'],
      ['org.chromium.Chromium','Chromium'],['com.vivaldi.Vivaldi','Vivaldi'],
    ].map(([id,name])=>[id,name,id==='com.apple.Notes'?'Save notes by voice.':'Read and control open tabs.','native'])],
    ['services','Connected services',[
      ['hermes','Hermes','Local gateway process and reported state.','services','harness'],
      ['telegram','Telegram','Private bot connection reported by Hermes.','services','harness'],
      ['gmail','Gmail','Test verifies the linked Google account without reading mail.','services','workflows'],
      ['shop','Shop','Last order sync. Manage sign-in in Orders.','services','orders'],
      ['studio','Unsloth Studio','Checks the local models API without loading a model.','studio','engine'],
      ['tabs','Chrome extension','Local bridge only. Choose “Index this site” in the extension for each site.','services'],
      ['gemini','Gemini','Local key check only. Quota and billing are untested.','tools','engine'],
      ['openrouter','OpenRouter','Local key check only. No paid request is sent.','tools','engine'],
    ]],
    ['tools','Tools and sharing',[
      ['bridge','Telegram memory','Read-only recall for your private bot chat.','services','harness'],
      ['agenda','Telegram calendar','Allow the private bot owner to ask about events.','services'],
      ['triage','Inbox triage','Scheduled sorting. Test Gmail to verify sign-in.','services','workflows'],
      ['mail','Mail search','Harness access to indexed mail.','tools','harness'],
      ['web','Web search','Harness permission to open web searches.','tools','harness'],
      ['cli','Project CLI','Harness permission for project commands.','tools','harness'],
      ['clipboard','Clipboard history','Choose retention in Punk Bar → ⌘K.','services'],
    ]],
  ];
  const labels = {
    waiting:'Checking',ask:'Grant needed',denied:'Blocked',limited:'Limited',ready:'Ready',missing:'Not installed',
    unknown:'Unverified',closed:'App closed',registered:'Registered',running:'Running',connected:'Connected',
    configured:'Configured',unconfigured:'Not set up',offline:'Offline',off:'Off',enabled:'Enabled',synced:'Last sync OK',
    preview:'Preview',review:'Review',retry:'Retrying',blocked:'Blocked',
  };
  const tone = state => ['ready','running','connected','synced','enabled'].includes(state) ? 'good'
    : ['denied','offline','blocked'].includes(state) ? 'bad' : state==='waiting'?'pending':'check';
  const rows = new Map(), states = {files:'review'}, pending = new Map();
  let requestedScreen=false, requestedAccessibility=false, active=false, filter='all', timer, busy=false, gmailTest, catalog=[];
  const list=el('access-list');
  for (const [category,title,items] of definitions) {
    const section=document.createElement('section');
    const heading=document.createElement('h3');
    heading.textContent=title;
    section.append(heading);
    list.append(section);
    for (const [id,name,detail,group,destination] of items) {
      const node=document.createElement('div');
      node.className='access-item';
      node.dataset.id=id;
      node.innerHTML='<div class="access-copy"><strong></strong><span class="access-state"></span><small></small></div><div class="access-buttons"><button class="test">Test</button><button class="fix"></button></div>';
      node.querySelector('strong').textContent=name;
      const test=node.querySelector('.test'), fix=node.querySelector('.fix');
      const row={node,id,name,detail,group,category,destination,test,fix};
      rows.set(id,row);
      test.setAttribute('aria-label','Test '+name);
      test.title=id==='files'||id==='gmail'?detail:'Recheck '+name+' without performing an action';
      test.onclick=()=>perform(row,'test');
      fix.onclick=()=>perform(row,fix.dataset.action);
      section.append(node);
    }
  }
  function status(id) {
    if (id==='gmail' && gmailTest && Date.now()-gmailTest.at<60000 && states.gmail===gmailTest.before) return gmailTest.state;
    const state=states[id] || 'waiting';
    if (state==='enabled') {
      if (id==='agenda' && states.calendar!=='ready') return 'blocked';
      if ((id==='agenda'||id==='bridge') && states.telegram!=='connected') return 'blocked';
      if (id==='triage' && ['denied','unconfigured'].includes(status('gmail'))) return 'blocked';
    }
    return state;
  }
  function action(row,state) {
    const {id,destination}=row;
    if (destination) return ['widget',{workflows:'Workflows',harness:'Harness',orders:'Orders',engine:'Engine'}[destination]];
    if (id==='clipboard') return ['manage','Manage'];
    if (id==='tabs') return ['extension',state==='registered'?'Set up':'Connect'];
    if (id==='agenda') {
      if (states.bridge!=='enabled') return ['widget','Harness'];
      return states.agenda==='enabled'?['revoke','Revoke']:['grant','Grant access'];
    }
    if (state==='closed') return ['launch','Open app'];
    if (id==='accessibility' && state==='denied' && !requestedAccessibility) return ['grant','Grant access'];
    if (state==='ask' && !(id==='screen' && requestedScreen)) return ['grant','Grant access'];
    return ['settings','Settings'];
  }
  function render() {
    let good=0, attention=0, total=0, shown=0;
    for (const row of rows.values()) {
      const {id,node,test,fix,category}=row;
      const state=status(id);
      const needs=['ask','limited','retry','denied','offline','blocked','unknown'].includes(state);
      node.hidden=state==='missing'||!(filter==='all'||category===filter||(filter==='attention'&&needs));
      if (state==='missing') continue;
      total++;
      if (needs) attention++;
      if (tone(state)==='good') good++;
      if (!node.hidden) shown++;
      node.dataset.tone=tone(state);
      node.querySelector('.access-state').textContent=labels[state]||labels.unknown;
      let hint=row.detail;
      if (state==='closed') hint='Open the app to check Automation access.';
      if (id==='agenda' && state==='blocked') hint=states.calendar!=='ready'?'Bridge enabled. Grant Calendars access on this Mac.':'Bridge enabled. Check the Telegram connection.';
      if (id==='bridge' && state==='blocked') hint='Memory sharing is enabled. Check the Telegram connection.';
      if (id==='agenda' && states.bridge==='off') hint='Connect Telegram memory in Harness first.';
      if (id==='screen' && state==='ask') hint='Allow Selflayer in Screen & System Audio Recording, then reopen it if prompted.';
      if (id==='calendar' && ['denied','limited'].includes(state)) hint='Choose Full Access for Selflayer in Calendars.';
      if (id==='studio' && state==='offline') hint='Start Unsloth Studio on this Mac, then test again.';
      if (id==='gmail' && state==='denied') hint='Reconnect the original Google account in Workflows.';
      node.querySelector('small').textContent=hint;
      const [verb,label]=action(row,state);
      fix.textContent=label;
      fix.dataset.action=verb;
      fix.setAttribute('aria-label',label+' · '+row.name);
      test.disabled=fix.disabled=busy||state==='waiting';
    }
    for (const section of list.children) section.hidden=!section.querySelector('.access-item:not([hidden])');
    el('access-catalog').hidden=!['tools','all'].includes(filter);
    el('access-summary').textContent=pending.size?'Checking access…':filter==='attention'&&!shown?'No issues detected':good+' ready  ·  '+attention+' need attention  ·  '+total+' checks';
    el('access-refresh').disabled=busy || pending.size>0;
  }
  function report(text='') {
    el('access-report').hidden=!text;
    el('access-report').textContent=text;
  }
  function check(group) {
    if (pending.has(group)) return pending.get(group);
    const task=invoke('connection_check',{group}).catch(()=>({})).then(result=>{
      for (const row of rows.values()) if (row.group===group) {
        states[row.id]=Object.hasOwn(labels,result?.[row.id])?result[row.id]:'unknown';
      }
      pending.delete(group);
      render();
    });
    pending.set(group,task);
    return task;
  }
  function refresh() {
    if (!active||busy||document.hidden) return;
    for (const group of ['mac','native','notifications','services','studio','tools']) check(group);
    render();
  }
  async function perform(row,verb) {
    if (busy) return;
    const {id,name,group,destination}=row;
    if (verb==='test' && id==='files' && !confirm('Open accessible search folders to test access? macOS may ask for permission. No files will be read.')) return;
    if (id==='agenda' && verb==='grant' && !confirm('Allow your private Telegram bot owner to read calendar events through Selflayer?')) return;
    busy=true;
    report('Checking '+name+'…');
    render();
    try {
      await Promise.all(pending.values());
      if (verb==='widget') {
        await invoke('launcher_open_widget',{id:destination||'harness'});
        report();
      } else if (verb==='extension') {
        await invoke('launcher_connect_browser');
        await check(group);
        report('Go to chrome://extensions, enable Developer mode and load the selected folder. Choose “Index this site” on the page.');
      } else if (verb==='test' && id==='gmail') {
        await check(group);
        const {gmail}=await invoke('connection_check',{group:'gmail_test'});
        gmailTest={state:gmail,at:Date.now(),before:states.gmail};
        report('Gmail · '+labels[gmail]);
      } else if (verb==='test' && id!=='files') {
        if (id==='agenda') await check('native');
        await check(group);
        report(name+' · '+labels[status(id)]);
      } else {
        await invoke('connection_action',{id,action:verb});
        if (verb==='settings'||verb==='manage') report('Return here and test '+name+' after making changes.');
        else {
          if (id==='accessibility' && verb==='grant') requestedAccessibility=true;
          if (id==='screen' && verb==='grant') requestedScreen=true;
          if (id==='files') states.files='ready';
          else await check(group);
          report(name+' · '+labels[status(id)]);
        }
      }
    } catch (error) {
      if (id==='files' && verb==='test') states.files='denied';
      report(name+' · '+String(error));
    } finally {
      busy=false;
      render();
    }
  }
  function showTools() {
    const query=el('catalog-search').value.toLowerCase().trim();
    const root=el('catalog-rows');
    root.replaceChildren();
    for (const {name,label,enabled,platform,tools} of catalog) {
      if (![name,label,...tools].join(' ').toLowerCase().includes(query)) continue;
      const node=document.createElement('div');
      node.className='access-item';
      node.dataset.tone=enabled?'good':'check';
      node.innerHTML='<div class="access-copy"><strong></strong><span class="access-state"></span><small></small></div>';
      node.querySelector('strong').textContent=label||name;
      node.querySelector('span').textContent=enabled?'Enabled':'Off';
      node.querySelector('small').textContent=[platform,tools.join(' · ')].filter(Boolean).join(' — ');
      root.append(node);
    }
    el('catalog-info').textContent=root.childElementCount+' of '+catalog.length+' toolsets · Configuration only. Manage in Harness → Tools.';
  }
  el('catalog-search').oninput=showTools;
  el('catalog-load').onclick=async event=>{
    const button=event.currentTarget;
    button.disabled=true;
    el('catalog-info').textContent='Reading the local Hermes catalog…';
    try {
      catalog=await invoke('connection_check',{group:'catalog'});
      el('catalog-search').hidden=false;
      showTools();
    } catch {
      el('catalog-rows').replaceChildren();
      el('catalog-search').hidden=true;
      el('catalog-info').textContent='Cannot read Hermes tools. Check the gateway in Services.';
    } finally { button.disabled=false; }
  };
  for (const tab of el('access-filters').children) tab.onclick=()=>{
    filter=tab.dataset.filter;
    for (const other of tab.parentNode.children) other.setAttribute('aria-pressed',String(tab===other));
    report();
    render();
  };
  el('access-refresh').onclick=()=>{gmailTest=null;states.files='review';report();refresh();};
  window.addEventListener('focus',refresh);
  document.addEventListener('visibilitychange',refresh);
  window.connections={select(visible){
    active=visible;
    clearInterval(timer);
    if (active) {
      refresh();
      timer=setInterval(()=>{if(document.hasFocus())refresh();},30000);
    } else { gmailTest=null; states.files='review'; report(); }
  }};
})();
