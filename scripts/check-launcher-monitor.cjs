// Run the real launcher HTML with deterministic host samples and a controlled clock.
const {chromium}=require(process.env.PLAYWRIGHT_PACKAGE || 'playwright-core');
const {pathToFileURL}=require('node:url');
const {resolve}=require('node:path');
const assert=require('node:assert/strict');
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_HEADLESS_SHELL});
  try {
    const page=await browser.newPage({viewport:{width:700,height:424}});
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.clock.install();
    await page.addInitScript(()=>{
      window.listeners={};window.reads=0;
      window.__TAURI__={event:{listen:(n,f)=>{listeners[n]=f;return Promise.resolve();}},core:{invoke:async(n,args)=>{
        if(n==='launcher_monitor'){
          window.reads++;
          const row=name=>({name,detail:'PID 123',cpu:22,ram:100000000});
          return {cpu:24,load:2.3,gpu:64,ram:16e9,ramTotal:32e9,diskRate:1000,diskFree:10e9,diskTotal:100e9,
            processesOK:true,docker:'1 running',byCPU:[row('Build worker')],byRAM:[row('Model server')],
            dockerCPU:[row('Local database')],dockerRAM:[row('Local database')]};
        }
        if(n==='launcher_progress')return {phase:'ready',counts:{}};
        if(n==='launcher_overview')return {model:'test',profile:'Coding'};
        if(n==='launcher_bar')return {saved:{},items:[],tools:[]};
        if(n==='launcher_query')return {rows:[]};
        if(n==='launcher_contacts')return {contacts:[]};
        return [];
      }}};
    });
    await page.goto(pathToFileURL(resolve(__dirname,'../web/launcher.html')).href);
    assert.equal(await page.evaluate(()=>reads),0);
    await page.evaluate(()=>listeners['launcher-open']());
    const panel=page.locator('#home-monitor'), first=panel.locator('.proc-name').first();
    assert.equal(await first.textContent(),'Build worker');
    await page.locator('#process-sort').click();
    assert.equal(await first.textContent(),'Model server');
    await page.locator('#docker-status').click();
    assert.equal(await first.textContent(),'Local database');
    assert(await page.locator('#query').evaluate(e=>document.activeElement===e));
    await page.keyboard.type('4+2');
    const count=await page.evaluate(()=>reads);
    await page.clock.fastForward(9000);
    assert.equal(await panel.isVisible(),false);
    assert.equal(await page.evaluate(()=>reads),count);
    await page.locator('#query').fill('');
    assert.equal(await panel.isVisible(),true);
    await page.locator('#query').press('Meta+k');
    assert.equal(await panel.isVisible(),false);
    await page.keyboard.press('Escape');
    assert.equal(await panel.isVisible(),true);
    await page.setViewportSize({width:365,height:320});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.evaluate(()=>listeners['launcher-closed']());
    const closed=await page.evaluate(()=>reads);
    await page.clock.fastForward(15000);
    assert.equal(await page.evaluate(()=>reads),closed);
    assert.deepEqual(errors,[]);
    console.log('Passed home, sorting, container view, search, actions, narrow width and hidden polling checks.');
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
