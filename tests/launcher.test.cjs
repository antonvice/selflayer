const test = require('node:test');
const assert = require('node:assert/strict');
const { launcherAction, launcherResults, indexProgress, searchScope } = require('../web/launcher.js');

const app = (name, bundle_id, short_name) => ({name, bundle_id, short_name, path:'/Applications/'+name+'.app'});
const inventory = [app('Calculator','com.apple.calculator'),app('Calendar','com.apple.iCal'),
  app('Activity Monitor','com.apple.ActivityMonitor'),app('Google Chrome','com.google.Chrome','Chrome'),
  app('ChatGPT','com.openai.codex'),app('Café','org.example.Cafe')];
const files = [{id:5,name:'calculator.py'},{id:6,name:'calc'}];

test('apps work on names, word prefixes, bundle filenames and known aliases without file results', () => {
  const samples = {'cALCulator.app':'Calculator','act mon':'Activity Monitor','chrome':'Google Chrome',
    'codex':'ChatGPT','com.openai.codex':'ChatGPT','cafe':'Café','ical':'Calendar'};
  for (const [q,want] of Object.entries(samples)) {
    const [row] = launcherResults(q,[],inventory,10);
    assert.equal(row.name,want); assert.equal(row.kind,'app');
    assert.equal(row.path,'/Applications/'+want+'.app');
  }
  const renamed={...app('Mon éditeur','org.example.other'),path:'/Applications/Editor.app'};
  assert.equal(launcherResults('editor.app',[],[renamed],10)[0].id,'org.example.other');
  for (const q of ['', '   ']) assert.deepEqual(launcherResults(q,[],inventory,10).map(r=>r.id),['ui','workflows','engine','harness']);
  for (const q of ['...','monitor browser']) assert.deepEqual(launcherResults(q,[],inventory,10),[]);
});

test('app names and abbreviations win over matching files, and file-only order is preserved', () => {
  const both = launcherResults('calculator',[...files,{id:7,name:'Calculator'}],inventory,10);
  assert.deepEqual(both.map(r => r.id),['com.apple.calculator',7,5,6]);
  assert.deepEqual(launcherResults('calc',files,inventory,10).map(r=>r.id),['com.apple.calculator',6,5]);
  for(const q of ['act mon','Activity Monitor']){
    const sameNames=[{id:8,name:'Activity Monitor'}, {id:9,name:'act mon'}];
    assert.equal(launcherResults(q,sameNames,inventory,10)[0].id,'com.apple.ActivityMonitor');
  }
  assert.deepEqual(launcherResults('calculator.py',files,inventory,10),files);
  assert.deepEqual(launcherResults('unrelated', files, inventory,10), files);
});

test('set prefers System Settings and apps precede files', () => {
  const apps = [
    app('Audio MIDI Setup','com.apple.audio.AudioMIDISetup'),
    app('Folder Actions Setup','com.apple.FolderActionsSetup'),
    app('System Settings','com.apple.systempreferences'),
  ];
  assert.deepEqual(launcherResults('set',[],apps,10).map(r=>r.name),['System Settings','Audio MIDI Setup','Folder Actions Setup']);
  assert.equal(launcherResults('preferences',[],apps,10)[0].name,'System Settings');
  const exactFile = {id:7,name:'setup'};
  assert.equal(launcherResults('setup',[exactFile],apps,10).at(-1),exactFile);
});

test('apps and files share the result limit and short searches leave room for files', () => {
  const apps=Array.from({length:55},(_,i)=>app('Alpha '+i,'example.alpha'+i));
  for(const limit of [10,50]) {
    const rows=launcherResults('a',files,apps,limit);
    assert.equal(rows.length,limit);assert.equal(rows[0].kind,'app');
    assert.deepEqual(rows.slice(-2),files);
    assert.equal(new Set(rows.map(row=>row.id)).size,limit);
  }
});

test('Return variants open one file, reveal it, and expand the same search', () => {
  assert.equal(launcherAction({key:'Enter'}), 'open');
  assert.equal(launcherAction({key:'Enter', metaKey:true}), 'reveal');
  assert.equal(launcherAction({key:'Enter', metaKey:true, shiftKey:true}), 'more');
  assert.equal(launcherAction({key:'Enter',metaKey:true,shiftKey:true,altKey:true}), 'attach');
  assert.equal(launcherAction({key:'Enter',metaKey:true,shiftKey:true,altKey:true,ctrlKey:true}), '');
  assert.equal(launcherAction({key:'ArrowDown',shiftKey:true}), 'extend-down');
  assert.equal(launcherAction({key:'Tab'}), 'ask');
  assert.equal(launcherAction({key:'Escape'}), 'hide');
  assert.equal(launcherAction({key:'ArrowDown'}), 'next');
  assert.equal(launcherAction({key:'ArrowUp'}), 'previous');
});
test('composition, key repeat and unrelated shortcuts cannot open a file', () => {
  for (const flags of [{isComposing:true}, {repeat:true}, {ctrlKey:true}, {altKey:true}, {shiftKey:true}]) {
    assert.equal(launcherAction({key:'Enter',...flags}), '');
  }
  assert.equal(launcherAction({key:'Tab',shiftKey:true}), '');
});

test('the badge shows individual completions even when the rounded percentage stays fixed', () => {
  const state={counts:{pending:385839,ready:918,failed:1,offline:4,name:176588},phase:'indexing',idleSeconds:20,scanning:true,watching:true};
  const progress=indexProgress(state);
  assert.equal(progress.label,'Indexing · 918');
  const next=indexProgress({...state,counts:{...state.counts,pending:385838,ready:919}});
  assert.equal(next.label,'Indexing · 919');
  assert.equal(next.percent.toFixed(1),progress.percent.toFixed(1));
  assert.equal(progress.activity,'active');
  assert.match(progress.description,/563,350 filenames found so far/);
  assert.match(progress.description,/1 unreadable/);
  assert.match(progress.description,/Watching for file changes/);
  const slow=indexProgress({...state,phase:'background'});
  assert.equal(slow.label,'Indexing slowly · 918');
  assert.equal(slow.activity,'active');
  assert.match(slow.description,/20 seconds without input/);
  assert.equal(indexProgress({...state,phase:'dictation'}).activity,'paused');
  assert.equal(indexProgress({...state,phase:'low_disk'}).label,'Low disk space · 918');
});
test('metadata counts, worker failure, end of discovery and unavailable updates are distinct', () => {
  const counts={ready:6,metadata:2,failed:1,pending:1,name:20};
  const active=indexProgress({phase:'indexing',counts});
  assert.equal(active.percent,90);
  assert.equal(active.label,'Indexing · 8');
  assert.match(active.description,/2 files indexed by metadata/);
  assert.equal(indexProgress({phase:'scanning',counts}).label,'Finding files · 30');
  const retry=indexProgress({phase:'retrying',counts});
  assert.equal(retry.activity,'paused');
  assert.match(retry.description,/will retry automatically/);
  assert.equal(retry.percent,90);
  assert.equal(indexProgress({phase:'unavailable',counts}).activity,'quiet');
  assert.equal(indexProgress({phase:'ready',counts:{ready:2,metadata:1}}).label,'Ready · 3');
  assert.equal(indexProgress({phase:'reconnecting'}).percent,null);
});

test('search combines chat transcript hits with apps and files while preserving their distinct identities',()=>{
  const file={id:17,kind:'text',name:'Activity Monitor',path:'/tmp/activity.md',preview:'File'};
  const saved={id:17,title:'CPU usage',preview:'Activity Monitor is open',updated:1};
  const rows=launcherResults('activity monitor',[file],[app('Activity Monitor','example.monitor')],10,[saved]);
  assert.deepEqual(rows.map(x=>x.kind),['app','chat','text']);
  assert.equal(rows[1].preview,saved.preview);
  assert.equal(launcherResults('CPU',[],[],10,[saved])[0].id,saved.id);
});

test('widgets open by scoped English and Russian names while exact app names retain priority',()=>{
  for(const [q,id] of [['models','models'],['wor','workflows'],['проек','projects'],['обучение','train'],['shortcuts','shortcuts']]){
    const [widget]=launcherResults(q,[],[],10);
    assert.equal(widget.kind,'widget');assert.equal(widget.id,id);
  }
  assert.equal(launcherResults('mo',[],[],10).length,0);
  assert.equal(launcherResults('wor',[],[app('Word','example.word')],10)[0].kind,'app');
  assert.equal(launcherResults('models',[],[app('Models','example.models')],10)[0].kind,'app');
});

test('inline arithmetic handles precedence, fractions, percentages and copyable results', () => {
  const {calculate}=require('../web/launcher.js');
  for (const [expression,expected] of [['(2+3) × 4','20'],['2^3^2','512'],['-2^2','-4'],['15% of 240','36'],['0.1 + 0.2','0.3'],['= 8÷4','2'],['8/0',null],['1234',null],['2026-12-06',null],['file 3x2',null],['1 +',null]]) {
    assert.equal(calculate(expression),expected,expression);
  }
  assert.equal(launcherResults('23 * 7',[],[],10)[0].name,'161');
});

test('contacts take priority over apps and files, even with exact name collisions', () => {
  const person={id:'contact-1',kind:'contact',name:'Мама',preview:'Open contact card',path:'Apple Contacts'};
  const file={id:'file-1',kind:'text',name:'mama',path:'/tmp/mama'};
  assert.deepEqual(launcherResults('mama',[file],[app('Mama','example.mama')],10,[],[],[person]).map(r=>r.kind),
    ['contact','app','text']);
});

test('source selectors are case-insensitive and Gmail operators remain intact', () => {
  assert.deepEqual(searchScope('mama'),{source:'all',query:'mama'});
  assert.deepEqual(searchScope(' Contacts: мама '),{source:'contacts',query:'мама',inbox:false});
  assert.deepEqual(searchScope('Gmail:from:jobs@example.test'),{source:'gmail',query:'from:jobs@example.test',inbox:false});
  assert.deepEqual(searchScope('GMAIL:Inbox: subject:invoice'),{source:'gmail',query:'subject:invoice',inbox:true});
  assert.deepEqual(searchScope('Gmail:inbox:'),{source:'gmail',query:'',inbox:true});
});

test('Punk Bar uses Cmd+K, supports local scopes and handles explicit tool prefixes',()=>{
  const {commandMatch,unitQuery}=require('../web/launcher.js');
  assert.equal(launcherAction({key:'k',metaKey:true}),'actions');
  assert.equal(launcherAction({key:'k',metaKey:true,shiftKey:true}),'');
  assert.equal(launcherAction({key:'k',metaKey:true,isComposing:true}),'');
  assert.deepEqual(searchScope('Calendar: design'),{source:'calendar',query:'design',inbox:false});
  assert.equal(searchScope('Clipboard: hello').source,'clipboard');
  const tool={id:'convert',prefix:'convert'};
  assert.deepEqual(commandMatch('Convert 5 km to mi',[tool]),{spec:tool,value:'5 km to mi'});
  assert.equal(commandMatch('converter',[tool]),null);
  assert.equal(unitQuery('5 km to mi'),'5 km to mi');
  assert.equal(unitQuery('3 * 8'),null);
});

test('launcher promotes an explicit alias and learns among equally matching apps',()=>{
  const apps=[
    {bundle_id:'demo.apple',name:'Paint Alpha',path:'/Applications/Paint Alpha.app'},
    {bundle_id:'demo.beta',name:'Paint Beta',path:'/Applications/Paint Beta.app'}
  ];
  const item={id:51,kind:'quicklink',name:'Saved Project',path:'Quicklinks',preview:'https://example.org'};
  const workflow={id:'recipe-1',kind:'workflow',name:'Meeting workflow',path:'Workflows'};
  const bar={items:[item],workflows:[workflow],saved:{
    'app:demo.beta':{row:{id:'demo.beta',kind:'app',name:'Paint Beta'},rank:3},
    'quicklink:51':{row:item,alias:'quick',pinned:true},
  }};
  const search=q=>launcherResults(q,[],apps,10,[],[],[],bar);
  assert.equal(search('paint')[0].id,'demo.beta');
  assert.equal(search('quick')[0].id,51);
  assert.equal(search('meeting')[0].id,'recipe-1');
  assert.equal(search('').at(-1).id,51);
});

test('Punk Bar recognizes web addresses, source commands, and recency without changing normal app order',()=>{
  const {webURL,barMatches}=require('../web/launcher.js');
  assert.equal(webURL('www.example.org/a?b=1'),'https://www.example.org/a?b=1');
  assert.equal(webURL('https://alice@example.org'),null);
  assert.equal(webURL('javascript:alert(1)'),null);
  assert.equal(webURL('example.txt'),null);
  assert.equal(launcherResults('https://example.org',[],[],10)[0].kind,'url');
  assert.equal(launcherResults('calculator history',[],[],10)[0].id,'calculations');
  assert.equal(searchScope('Tabs: finance').source,'tabs');
  assert.equal(searchScope('Files: quarter').query,'quarter');
  const saved={
    'app:first':{row:{kind:'app',id:'first',name:'Fixture App'},used:20,rank:2,alias:''},
    'file:2':{row:{kind:'file',id:2,name:'Fixture.pdf'},used:15,rank:9,alias:''},
    'file:3':{row:{kind:'file',id:3,name:'Fixture New'},used:0,pinned:true,alias:''}
  };
  assert.deepEqual(barMatches('fixture',{saved}).recent.map(r=>r.id),['first',2]);
});

test('explicit memory scopes preserve note text and the plural notes shelf',()=>{
  assert.deepEqual(searchScope('Note: Remember Case: 29'),{source:'note',query:'Remember Case: 29',inbox:false});
  assert.equal(searchScope('memory: Rose').source,'memory');
  assert.equal(searchScope('notes: Rose').source,'notes');
  assert.equal(searchScope('write a note: Rose').source,'all');
});

test('plain queries offer memories while keeping contacts and matching apps first',()=>{
  const memory={kind:'memory-graph',id:'m1',name:'Spare key',path:'Personal memory'};
  const file={kind:'file',id:18,name:'orange',path:'/tmp/orange'};
  const contact={kind:'contact',id:'c1',name:'Orange'};
  const rows=launcherResults('orange',[file],[app('Orange','com.example.orange')],10,[],[],[contact],{},[memory]);
  assert.deepEqual(rows.map(r=>r.kind),['contact','app','memory-graph','file']);
  assert.equal(launcherResults('2+2',[file],[],10,[],[],[],{},[memory])[0].kind,'calculation');
});

test('desktop commands support pane keywords, layouts, recovery, and assigned hotkeys',()=>{
  const {desktopRows}=require('../web/launcher.js');
  const catalog={panes:require('../web/settings-panes.json'),bindings:{'layout:right':'ctrl+alt+r','tool:convert':'ctrl+alt+c'},
    tools:[{id:'convert',title:'Convert units'}]};
  const ids=q=>desktopRows(searchScope(q),catalog).map(r=>r.id);
  assert(ids('settings: microphone').includes('pane:com.apple.Sound-Settings.extension'));
  assert.deepEqual(ids('layouts: left'),['layout:left']);
  assert.deepEqual(ids('Copy last dictation'),['dictation:copy']);
  assert.deepEqual(ids('Paste here'),['dictation:paste']);
  assert.deepEqual(ids('hotkeys:'),['layout:right','tool:convert']);
  assert.deepEqual(ids('hotkeys: 13s'),[]);
});
test('timers validate the duration and show only pending deadlines',()=>{
  const {timerSeconds,desktopRows}=require('../web/launcher.js');
  for(const [q,n] of [['start a timer for 5 minutes',300],['1h',3600],['168 hours',604800],['169 hours',null],['0s',null],['-5s',null],['1',null]])assert.equal(timerSeconds(q),n);
  assert.equal(desktopRows(searchScope('timer 37s'))[0].id,'timer:37');
  const rows=desktopRows(searchScope('Timers:'),{timers:['punk-timer.100.5.a','punk-timer.101.10.b']},100000);
  assert.equal(rows[0].id,'punk-timer.101.10.b');
  assert.equal(rows.filter(r=>r.kind==='running-timer').length,1);
});

test('Translation aliases keep source text intact and require the colon',()=>{
  for(const input of ['tr: investigate','TRANSLATE: investigate','Tr :investigate']){
    assert.deepEqual(searchScope(input),{source:'translate',query:'investigate'});
  }
  assert.equal(searchScope('translate: Что значит tr: ?').query,'Что значит tr: ?');
  assert.equal(searchScope('tr:').query,'');
  assert.equal(searchScope('train').source,'all');
  assert.equal(searchScope('translation notes').source,'all');
  assert.equal(launcherResults('translate',[],[],10)[0].id,'translate');
});
