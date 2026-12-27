// Exercise the production webviews headlessly with a synthetic native bridge.
const {chromium} = require(process.env.PLAYWRIGHT_PACKAGE || 'playwright-core');
const assert = require('node:assert/strict');
const {resolve} = require('node:path');
const {pathToFileURL} = require('node:url');

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_HEADLESS_SHELL, headless:true});
  try {
    const page = await browser.newPage({viewport:{width:660,height:172}});
    const calls=[], errors=[], recipes=[], bindings={};
    const originalSoul='# Hermes Agent Persona\n{ "identity": {"names":{"nickname":"River"}, "origin":{"birthplace":{"@type":"Place","city":"Riga"}}}, "linguistics":{"text_style":{"verbosity_level":0.6}}, "version": 1.000 }';
    let hermesSoul=originalSoul, skillEnabled=true, skillContent='Original instructions';
    const tools={gmail:true, web:false, cli:true, search:'duckduckgo'};
    const plan={title:'Stretch',trigger:'schedule',minutes:30,source:'none',query:'',message:'Time to stretch',enabled:true};
    const apps=[
      ['com.apple.audio.AudioMIDISetup','Audio MIDI Setup'],
      ['com.apple.FolderActionsSetup','Folder Actions Setup'],
      ['com.apple.systempreferences','System Settings'],
    ].map(([bundle_id,name])=>({bundle_id,name,path:'/Applications/'+name+'.app'}));
    const files=Array.from({length:47},(_,i)=>({
      id:i+1,kind:'text',name:'Settings notes '+(i+1)+'.txt',path:'/tmp/settings-'+(i+1)+'.txt',preview:'Short settings note',
    }));
    page.on('pageerror', error=>errors.push(error.message));
    page.setDefaultTimeout(5000);
    await page.exposeFunction('widgetFixture', (cmd,args={})=>{
      calls.push([cmd,args]);
      switch(cmd) {
        case 'launcher_overview': return {shortcut:'cmd_right',profile:'Coding',model:'qwen3.5:4b'};
        case 'desktop_catalog': return {panes:require('../web/settings-panes.json'),bindings};
        case 'desktop_timers': return [];
        case 'desktop_bind': if(args.chord)bindings[args.id]=args.chord;else delete bindings[args.id];return null;
        case 'desktop_run': return 'Command completed';
        case 'launcher_apps': return apps;
        case 'launcher_app_icon':
          return args.bundleId==='com.apple.systempreferences'
            ? 'data:image/svg+xml,%3Csvg xmlns="http://www.w3.org/2000/svg" width="64" height="64"%3E%3Crect width="64" height="64" fill="gray"/%3E%3C/svg%3E'
            : null;
        case 'launcher_progress': return {phase:'ready',counts:{}};
        case 'launcher_monitor': return {cpu:12,load:2,ram:8e9,ramTotal:32e9,diskRate:0,
          diskFree:20e9,diskTotal:100e9,gpu:8,docker:'Offline',processesOK:true,byCPU:[],byRAM:[]};
        case 'launcher_contacts': return {access:'allowed',contacts:[]};
        case 'launcher_bar': return args.request.action==='state'?{saved:{},items:[],tools:[]}:[];
        case 'launcher_query': return {rows:args.query==='set'?files.slice(0,args.limit):[]};
        case 'launcher_layout': case 'launcher_open_widget': case 'launcher_open_app': case 'launcher_hide': case 'chat_resume': return null;
        case 'chat_search': return !args.query||args.query==='binary'?[{id:19,title:'Binary search',preview:'Search a sorted list'}]:[];
        case 'chat_profiles': return {items:['Coding','General'],active:'Coding'};
        case 'chat_config': return {prompt:'Explain code.'};
        case 'harness_request':
          if(args.command.op==='status')return {tools,soul:'Be concise.'};
          if(args.command.op==='tools')return Object.assign(tools,args.command.settings);
          if(args.command.op==='read_soul')return hermesSoul;
          if(args.command.op==='hermes'){
            const edit=args.command.edit;
            if(edit){
              if(edit.op==='read_skill')return {content:skillContent,revision:'fixture-revision'};
              if(edit.op==='create_skill'||edit.op==='save_skill')skillContent=edit.content;
              if(edit.op==='tool_setup')return {providers:[{name:'Example',active:true,capabilities:[],setup:false,fields:[{key:'EXAMPLE',label:'API key',configured:true}]}]};
              return {notice:'Applied.'};
            }
            if(args.command.action==='skills'){
              if(args.command.change)skillEnabled=args.command.change.enabled;
              return [{name:'skill-demo',enabled:skillEnabled,description:'Notes utility',category:'notes'}];
            }
            return [{name:'web',label:'Web tools',enabled:true,tools:['fetch_example']}];
          }
          if(args.command.op==='save_soul'){
            if(args.command.before!==hermesSoul)throw new Error('Hermes SOUL.md changed on disk.');
            hermesSoul=args.command.text;return null;
          }
          break;
        case 'models_catalog': return {rows:[],offline:[],hardware:null,selected:{model:'qwen3.5:4b',runtime:'gguf'}};
        case 'model_hub_request': return {rows:[],freeDisk:25e9};
        case 'models_hub': return [];
        case 'train_open': return null;
        case 'engine_request':
          if(args.request.op==='status')return {jobs:[]};
          break;
        case 'workflow_control': return {mail:{enabled:false,status:'Off',minutes:60,engine:'gguf'},index:true,runs:[],recipes,orders:{enabled:true,count:1,status:'Gmail up to date'}};
        case 'recipe_request':
          if(['tools','models'].includes(args.request.op))return [];
          if(args.request.op==='list')return recipes;
          if(args.request.op==='draft')return plan;
          if(args.request.op==='save'){const row={id:1,revision:1,plan:args.request.plan};recipes.push(row);return row;}
          if(args.request.op==='run')return null;
          break;
      }
      throw Error('Unexpected fixture call '+cmd);
    });
    await page.addInitScript(()=>{
      window.listeners={};
      window.__TAURI__={core:{invoke:(...a)=>window.widgetFixture(...a)},
        event:{listen:(name,fn)=>{window.listeners[name]=fn;return Promise.resolve();}}};
    });
    const open=async file=>page.goto(pathToFileURL(resolve(__dirname,'../web',file+'.html')).href);
    const fits=()=>page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth);
    await open('launcher');
    await page.evaluate(()=>listeners['launcher-open']());
    await page.locator('[data-card=ui] strong').waitFor();
    assert.deepEqual(await page.locator('.card strong').allTextContents(),['UI','Workflows','Engine','Harness']);
    const glyphs=await page.locator('.card-mark').evaluateAll(marks=>marks.map(mark=>getComputedStyle(mark,'::after').backgroundPosition));
    assert.equal(new Set(glyphs).size,4);
    await page.locator('#widget-library').click();assert(calls.some(([c,a])=>c==='launcher_open_widget'&&a.id==='widgets'));
    const input=page.getByRole('combobox');
    await input.focus();
    await input.press('ArrowRight');await input.press('Enter');
    await page.waitForFunction(()=>document.querySelector('[data-card=workflows]').dataset.active==='true');
    assert(calls.some(([c,a])=>c==='launcher_open_widget'&&a.id==='workflows'));
    await input.fill('Settings: microphone');
    await page.getByRole('option',{name:/Sound/}).waitFor();
    await input.press('Enter');
    await page.waitForFunction(()=>document.querySelector('#status').textContent==='Command completed');
    assert(calls.some(([c,a])=>c==='desktop_run'&&a.id==='pane:com.apple.Sound-Settings.extension'));
    await input.fill('Layouts: left');await input.press('Meta+k');
    await page.getByText('Assign global hotkey',{exact:true}).click();
    await page.locator('#action-name').fill('ctrl+option+l');
    await page.locator('#action-form button[type=submit]').click();
    await input.fill('Hotkeys:');await page.getByRole('option',{name:/Left half/}).waitFor();
    await input.press('Meta+k');await page.getByText('Remove global hotkey',{exact:true}).click();
    await page.waitForFunction(()=>!document.querySelectorAll('#results .row').length);
    assert(calls.some(([c,a])=>c==='desktop_bind'&&a.id==='layout:left'&&a.chord===''));
    await input.fill('timer 12s');await page.getByRole('option',{name:/Start 12s timer/}).waitFor();
    await input.press('Enter');await page.waitForFunction(()=>document.querySelector('#query').value.trim()==='Timers:');
    await input.fill('binary');await page.getByRole('option',{name:/Binary search/}).waitFor();
    await page.setViewportSize({width:660,height:404});
    await input.fill('set');
    await page.waitForFunction(()=>document.querySelectorAll('#results .row').length===10);
    const cards=page.locator('.result-card');
    assert.deepEqual(await cards.locator('strong').allTextContents(),[
      'System Settings','Audio MIDI Setup','Folder Actions Setup','Settings notes 1.txt','Settings notes 2.txt',
    ]);
    await cards.first().locator('img').waitFor();
    assert.equal(await cards.nth(1).locator('svg').count(),1);
    const compact=page.locator('#results .compact');
    assert.equal(await compact.count(),5);
    const boxes=await cards.evaluateAll(nodes=>nodes.map(n=>[n.offsetTop,n.offsetLeft]));
    assert(boxes.every(([top,left],i)=>top===boxes[0][0]&&(!i||left>boxes[i-1][1])));
    await page.waitForFunction(() => {
      const card = document.querySelector('.result-card'), row = document.querySelector('#results .compact');
      return card && row && row.getBoundingClientRect().top > card.getBoundingClientRect().top;
    });
    await compact.last().hover();
    assert.equal(await input.getAttribute('aria-activedescendant'),'app-com.apple.systempreferences');
    assert.equal(await page.locator('.row[data-active="true"]').count(),1);
    await input.press('Enter');
    assert(calls.some(([c,a])=>c==='launcher_open_app'&&a.bundleId==='com.apple.systempreferences'&&!a.reveal));
    for(let i=0;i<5;i++)await input.press('ArrowDown');
    assert.equal(await input.getAttribute('aria-activedescendant'),'text-3');
    await cards.first().hover();
    assert.equal(await input.getAttribute('aria-activedescendant'),'text-3');
    await input.press('Shift+ArrowDown');
    assert.equal(await page.locator('.row[data-marked="true"]').count(),2);
    await input.press('Meta+Shift+Enter');
    await page.waitForFunction(()=>document.querySelectorAll('#results .row').length===50);
    assert.equal(await cards.count(),5);
    assert.equal(await compact.count(),45);
    await page.setViewportSize({width:360,height:500});
    await page.waitForFunction(() => {
      const cards = document.querySelectorAll('.result-card');
      return cards.length === 5 && cards[3].offsetTop > cards[0].offsetTop;
    });
    const narrow=await cards.evaluateAll(nodes=>nodes.map(n=>n.offsetTop));
    assert.equal(narrow[0],narrow[2]);assert(narrow[3]>narrow[0]);assert(await fits());
    await input.fill('set ');
    await input.press('Meta+Enter');
    assert(calls.some(([c,a])=>c==='launcher_open_app'&&a.bundleId==='com.apple.systempreferences'&&a.reveal));
    await input.fill('');await page.setViewportSize({width:360,height:235});
    await page.locator('[data-card=engine]').click();
    assert(calls.some(([c,a])=>c==='launcher_open_widget'&&a.id==='engine'));
    assert(await fits());
    const visibleCards=await page.locator('.card').evaluateAll(nodes=>nodes.every(n=>n.getBoundingClientRect().bottom<=innerHeight));
    assert(visibleCards);
    await page.setViewportSize({width:360,height:450});
    await open('harness');
    assert.equal(await page.getByRole('button',{name:/^(Chats|Profiles)$/}).count(),0);
    await page.getByLabel('Response instructions', {exact:true}).waitFor();
    assert.equal(await page.locator('#soul-section option:checked').innerText(), 'Essentials');
    assert.equal(await page.getByRole('slider', {name:'Reply length'}).inputValue(), '0.6');
    await page.getByLabel('Edit section').selectOption('identity');
    await page.getByLabel('City', {exact:true}).waitFor();
    assert.equal(await page.locator('#soul-fields details').count(), 0);
    assert.equal(await page.getByText('@type', {exact:true}).count(), 0);
    await page.getByLabel('Edit section').selectOption('');
    await page.getByLabel('Nickname').fill('Comet');
    await page.getByRole('button',{name:'Save to Hermes'}).click();
    assert.equal(hermesSoul,originalSoul.replace('River','Comet'));
    const directions = 'Give the answer first.\n\n---\n\nUse examples.';
    await page.getByLabel('Response instructions', {exact:true}).fill(directions);
    await page.getByRole('slider', {name:'Reply length'}).press('ArrowRight');
    await page.getByLabel('Edit section').selectOption('identity');
    await page.getByLabel('Edit section').selectOption('');
    assert.equal(await page.getByLabel('Response instructions', {exact:true}).inputValue(), directions);
    await page.getByRole('button',{name:'Save to Hermes'}).click();
    assert.equal(hermesSoul, '## Response instructions\n'+directions+'\n\n---\n\n'+originalSoul.replace('River','Comet').replace('0.6','0.61'));
    await page.getByRole('button', {name:'Reload', exact:true}).click();
    assert.equal(await page.getByLabel('Response instructions', {exact:true}).inputValue(), directions);
    assert(await fits());
    await page.getByRole('button',{name:'Skills',exact:true}).click();
    await page.getByRole('button',{name:'New skill'}).click();
    await page.getByLabel('Skill name',{exact:true}).fill('note-editor');
    await page.getByLabel('Description',{exact:true}).fill('Edit one note.');
    await page.getByLabel('Instructions',{exact:true}).fill('Use plain language.');
    await page.getByRole('button',{name:'Create skill',exact:true}).click();
    await page.locator('#catalog-editor').waitFor({state:'hidden'});
    assert(skillContent.includes('name: "note-editor"'));
    await page.getByRole('button',{name:'Install by link'}).click();
    await page.getByLabel('Skill link').fill('https://example.org/SKILL.md');
    await page.getByRole('button',{name:'Install skill',exact:true}).click();
    await page.locator('#catalog-editor').waitFor({state:'hidden'});
    assert(calls.some(([c,a])=>c==='harness_request'&&a.command.edit?.url==='https://example.org/SKILL.md'));
    await page.locator('#skills-catalog summary').filter({hasText:'skill-demo'}).click();
    await page.getByRole('button',{name:'Edit skill',exact:true}).click();
    await page.getByLabel('SKILL.md',{exact:true}).fill('Revised instructions');
    await page.getByRole('button',{name:'Save skill',exact:true}).click();
    await page.locator('#catalog-editor').waitFor({state:'hidden'});
    assert.equal(skillContent,'Revised instructions');
    await page.locator('#skills-catalog summary').filter({hasText:'skill-demo'}).click();
    await page.getByRole('button',{name:'Disable skill'}).click();
    await page.getByText('Disabled',{exact:true}).waitFor();
    await page.getByRole('button',{name:'Tools',exact:true}).click();
    await page.getByLabel('Find a Hermes tool or toolset…').fill('fetch_example');
    await page.getByText('Web tools',{exact:true}).waitFor();
    await page.getByText('Web tools',{exact:true}).click();
    await page.getByRole('button',{name:'Set up',exact:true}).click();
    const keyField=page.getByLabel('API key',{exact:true});
    assert.equal(await keyField.getAttribute('type'),'password');
    assert.equal(await keyField.inputValue(),'');
    await keyField.fill('fixture-only');
    await page.getByRole('button',{name:'Save setup',exact:true}).click();
    await page.locator('#catalog-editor').waitFor({state:'hidden'});
    assert(calls.some(([c,a])=>c==='harness_request'&&a.command.edit?.fields?.EXAMPLE==='fixture-only'));
    await page.getByText('Selflayer tools',{exact:true}).click();
    await page.getByLabel('Web search',{exact:true}).check();
    assert.equal(tools.web,true);
    await page.getByText('Media runs',{exact:true}).click();await page.getByText('No media runs yet.').waitFor();
    await page.getByRole('button',{name:'Soul',exact:true}).click();
    await page.getByRole('button',{name:'Source',exact:true}).click();
    const sourceEdit=originalSoul.replace('River','Another edit');
    await page.locator('#soul-text').fill(sourceEdit);
    hermesSoul='Edited externally.';
    await page.getByRole('button',{name:'Save to Hermes'}).click();
    await page.getByText(/SOUL.md changed on disk/).waitFor();
    assert.equal(await page.locator('#soul-text').inputValue(),sourceEdit);
    assert.equal(hermesSoul,'Edited externally.');
    await page.getByRole('button',{name:'Discard edits and reload'}).click();
    await page.waitForFunction(()=>document.querySelector('#soul-text').value==='Edited externally.');
    await page.locator('#soul-text').fill('Saved manually.');
    await page.getByRole('button',{name:'Save to Hermes'}).click();
    assert.equal(hermesSoul,'Saved manually.');
    assert(await fits());
    await open('workflows');await page.locator('[data-row=orders]').click();await page.locator('#orders-open').click();
    assert(calls.some(([c,a])=>c==='launcher_open_widget'&&a.id==='orders'));await page.locator('#close').click();
    await page.locator('#new-task').click();await page.locator('#type-tool').click();await page.locator('#recipe-ask').fill('Every 30 minutes remind me to stretch.');
    await page.locator('#draft').click();
    await page.getByText('Every 30 min',{exact:true}).waitFor();
    await page.locator('#apply-plan').click();
    await page.locator('[data-row="1"]').click();await page.locator('#run-recipe').click();
    assert.equal(recipes.length,1);
    assert(calls.some(([c,a])=>c==='recipe_request'&&a.request.op==='run'&&a.request.id===1));
    assert(await fits());
    await open('models');await page.getByRole('searchbox').waitFor();
    await page.getByRole('button',{name:'On Device'}).click();await page.getByRole('button',{name:'Train ↗'}).click();
    assert(calls.some(([c])=>c==='train_open'));
    assert(await fits());assert.deepEqual(errors,[]);
    console.log('Passed Selflayer Search home and search cards, icons, ranked and expanded results, keyboard and pointer navigation, chat history, tool settings, instruction edits, workflows, model discovery, training access, and narrow layouts.');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
