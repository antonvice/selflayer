// Real Settings DOM, controlled native replies. No access prompts or network calls.
const {chromium}=require(process.env.PLAYWRIGHT_PACKAGE||'playwright-core');
const assert=require('node:assert/strict');
const {pathToFileURL}=require('node:url');
const {resolve}=require('node:path');
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_HEADLESS_SHELL});
  try {
    const page=await browser.newPage({viewport:{width:620,height:600}});
    page.setDefaultTimeout(5000);
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.addInitScript(()=>{
      window.calls=[];
      let calendar='ask';
      window.__TAURI__={event:{listen:async()=>{}},core:{invoke:async(name,args)=>{
        window.calls.push([name,args]);
        if(name==='status')return {phase:'idle', message:'Ready', accessible:true,microphone_allowed:true,
          settings:{language:'en_ru',shortcut:'cmd_right'},new_chat_shortcut:'ctrl+alt+cmd+n', capture_shortcuts:{answer:'cmd+s'}};
        if(name==='connection_action'&&args.id==='calendar'&&args.action==='grant')calendar='ready';
        if(name==='connection_check') {
          if(args.group==='studio')throw Error('simulated unavailable Studio');
          if(args.group==='catalog')return [{label:'Sample',enabled:true,tools:['web_search']}];
          if(args.group==='gmail_test')return {gmail:'ready'};
          return {calendar,microphone:'ready',accessibility:'ready',screen:'ready',contacts:'denied',reminders:'ask',
            notifications:'ready',telegram:'connected',agenda:'enabled',bridge:'enabled',gmail:'configured'};
        }
      }}};
    });
    await page.goto(pathToFileURL(resolve(__dirname,'../web/index.html')).href);
    await page.click('#connections-tab');
    await page.waitForSelector('[data-id="calendar"] [data-action=grant]');
    const initial=await page.evaluate(()=>calls);
    assert(!initial.some(([name,args])=>name==='connection_action'||['catalog','gmail_test'].includes(args?.group)));
    const state=id=>page.textContent('[data-id="'+id+'"] .access-state');
    assert.equal(await state('agenda'),'Blocked');
    assert.equal(await state('studio'),'Unverified');
    assert.equal(await state('gmail'),'Configured');
    await page.click('[data-id="contacts"] .fix');
    await page.waitForFunction(()=>window.calls.some(([n,a])=>n==='connection_action'&&a.id==='contacts'&&a.action==='settings'));
    await page.click('#access-refresh');
    await page.waitForFunction(()=>!document.getElementById('access-refresh').disabled);
    assert.equal(await state('calendar'),'Grant needed');
    if(process.argv[2])await page.screenshot({path:process.argv[2]});
    await page.click('[data-id="calendar"] .fix');
    assert.equal(await state('agenda'),'Enabled');
    await page.click('[data-filter=attention]');
    assert(!await page.isVisible('[data-id="calendar"]'));
    assert(await page.isVisible('[data-id="contacts"]'));
    await page.click('[data-filter=services]');
    await page.click('[data-id="gmail"] .test');
    assert.equal(await state('gmail'),'Ready');
    await page.click('[data-id="gmail"] .fix');
    assert(await page.evaluate(()=>calls.some(([n,a])=>n==='launcher_open_widget'&&a.id==='workflows')));
    await page.click('[data-filter=tools]');
    await page.click('#catalog-load');
    await page.fill('#catalog-search','web_search');
    assert.match(await page.textContent('#catalog-rows'),/Sample/);
    await page.setViewportSize({width:360,height:350});
    await page.emulateMedia({colorScheme:'dark'});
    await page.click('[data-filter=all]');
    assert(await page.evaluate(()=>{const p=document.querySelector('#connections-panel');return p.clientWidth>=p.scrollWidth&&p.clientHeight>100;}));
    await page.click('#preferences-tab');
    await page.locator('#connections-panel').waitFor({state:'hidden'});
    const count=await page.evaluate(()=>calls.length);
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
    assert.equal(await page.evaluate(()=>calls.length),count);
    assert.deepEqual(errors,[]);
    console.log('PASS access checks, no implicit grants, dependency status, filters, tool lookup, narrow dark layout and navigation');
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
