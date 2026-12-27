// Exercise the real launcher, library and hover documents with synthetic data only.
const {chromium}=require(process.env.PLAYWRIGHT_PACKAGE||'playwright-core');
const assert=require('node:assert/strict');
const {pathToFileURL}=require('node:url');
const {resolve}=require('node:path');
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM_HEADLESS_SHELL});
 try{
  const page=await browser.newPage({viewport:{width:900,height:720}});
  page.setDefaultTimeout(4000);
  const calls=[],errors=[];
  let draft,previous;
  page.on('pageerror',e=>{errors.push(e.message);console.error(e.message);});
  await page.exposeFunction('command',(cmd,args={})=>{
    calls.push(cmd);
    switch(cmd){
      case 'launcher_overview':return {};
      case 'launcher_apps':return [];
      case 'launcher_bar':return {};
      case 'launcher_monitor':return {cpu:17,ram:5,ramTotal:10,gpu:6,byCPU:[]};
      case 'launcher_open_widget':draft=args.draft;return;
      case 'widget_request':return draft;
      case 'widget_plan':
        previous=args.previous;
        if(args.request==='bad')return {blocks:['fetch'],title:'test',url:'untrusted'};
        return {blocks:['Weather','CPU','Memory','Calendar'],title:'Morning report',unit:'Auto',city:''};
      case 'launcher_calendar':return {access:'ready',rows:[{name:'Design review',preview:'10 AM'},{name:'Stand-up',preview:'11 AM'}]};
      case 'orders_control':return {rows:[],count:0};
      case 'island_weather':return {current:{temperature_2m:16,weather_code:2,is_day:1,apparent_temperature:15,time:'2026-12-22T12:30'},
        daily:{temperature_2m_min:[13],temperature_2m_max:[19]},
        hourly:{time:[13,14,15,16,17].map(n=>'2026-12-22T'+n+':00'),temperature_2m:[16,17,16,15,14],is_day:[1,1,1,1,1],weather_code:[1,2,3,61,61],precipitation_probability:[0,5,20,60,80]}};
      default:return {};
    }
  });
  await page.addInitScript(()=>{
    window.events={};
    window.__TAURI__={core:{invoke:window.command},event:{listen:(name,fn)=>window.events[name]=fn}};
  });
  const go=async name=>page.goto(pathToFileURL(resolve('web/'+name+'.html')).href+(name==='widgets'?'?view=builder':''));
  const snap=async name=>{if(process.env.PREVIEW)await page.screenshot({path:process.env.PREVIEW+'/'+name+'.png'});};
  await go('launcher');
  await page.evaluate(()=>events['launcher-open']());
  await page.fill('#query','I want wether widget');
  await page.getByText('Create widget',{exact:true}).waitFor();
  await page.press('#query','Enter');
  await page.waitForTimeout(100);
  assert.equal(draft?.prompt,'I want wether widget');
  await go('widgets');
  await page.waitForSelector('.hours');
  assert.equal(calls.filter(c=>c==='island_weather').length,1);
  assert(!calls.includes('widget_plan'));
  await page.fill('#widget-prompt','add CPU and RAM and my next meetings');
  await page.press('#widget-prompt','Enter');
  await page.getByText('Design review',{exact:true}).waitFor();
  assert.deepEqual(previous.blocks,['Weather','Hourly']);
  assert.equal(calls.filter(c=>c==='launcher_monitor').length,2); // one launcher sample, one for both metrics
  await snap('studio');
  await page.selectOption('#add-block','Clock');
  await page.waitForSelector('[data-block=Clock]');
  await page.getByRole('button',{name:'Remove Clock'}).click();
  await page.selectOption('#widget-unit','°C');
  await page.getByText('16°C',{exact:true}).waitFor();
  await page.fill('#widget-prompt','bad');
  await page.press('#widget-prompt','Enter');
  await page.getByText(/No matching layout/).waitFor();
  await page.getByText('Design review',{exact:true}).waitFor();
  await page.getByRole('button',{name:'Move Memory up'}).click();
  await page.fill('#widget-name','Morning desk');
  await page.check('#pin-widget');
  await page.click('#save-widget');
  await page.waitForSelector('#my-widgets button');
  await snap('library');
  assert(!await page.evaluate(()=>JSON.stringify(localStorage).includes('Design review')));
  await go('companion');
  await page.evaluate(()=>events['island-hover']({payload:true}));
  await page.getByText('Design review',{exact:true}).waitFor();
  assert.deepEqual(await page.locator('.widget-metric span').allTextContents(),['Memory','CPU']);
  assert.equal(calls.filter(c=>c==='widget_plan').length,2);
  await page.evaluate(()=>events['live-step']({payload:{label:'Approve action',token:2}}));
  assert.equal(await page.locator('.widget-surface').count(),0);
  await go('launcher');
  await page.evaluate(()=>events['launcher-open']());
  await page.fill('#query','Morning desk');
  await page.getByText('Morning desk',{exact:true}).waitFor();
  await page.press('#query','Enter');
  await page.waitForTimeout(100);
  assert(draft.saved);
  await go('widgets');
  await page.getByText('Edit widget',{exact:true}).waitFor();
  assert.equal(await page.inputValue('#widget-name'),'Morning desk');
  await page.setViewportSize({width:400,height:460});
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.click('#remove-widget');
  await page.click('#delete-widget [value=delete]');
  await page.waitForSelector('#gallery');
  assert.equal(await page.evaluate(()=>island.settings().mode),'Weather');
  assert.equal(await page.locator('#my-widgets button').count(),0);
  assert.deepEqual(errors,[]);
  console.log('Punk Bar → preview → revise → save → hover → reopen → delete passed.');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
