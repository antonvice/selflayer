// Exercise the real WebView assets with a synthetic native bridge and no user data.
const {chromium}=require(process.env.PLAYWRIGHT_PACKAGE||'playwright-core');
const assert=require('node:assert/strict');
const {pathToFileURL}=require('node:url');
const {resolve}=require('node:path');
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM_HEADLESS_SHELL});
 try{
  const page=await browser.newPage({viewport:{width:380,height:368},deviceScaleFactor:2});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>{
   window.handlers={};window.calls=[];
   window.__TAURI__={event:{listen:(key,fn)=>window.handlers[key]=fn},
     core:{invoke:async(name,args)=>{window.calls.push([name,args]);if(name==='island_weather'){
       if(window.weatherError)throw window.weatherError;
       if(!args.city&&!args.authorize&&!window.allowed)throw 'permission';
       if(args.authorize)window.allowed=true;
       return {current:{temperature_2m:12,weather_code:2,is_day:1,apparent_temperature:9,time:'2026-12-22T22:45'},
         daily:{temperature_2m_min:[5],temperature_2m_max:[14]},
         hourly:{time:['2026-12-22T22:00','2026-12-22T23:00',...[0,1,2,3].map(n=>'2026-12-23T0'+n+':00')],
          temperature_2m:[12,11,10,10,9,9],weather_code:[1,1,2,3,61,61],is_day:[1,0,0,0,0,0],precipitation_probability:[0,0,10,20,55,80]}};
      }
      if(name==='launcher_calendar')return {access:'ready',rows:[{name:'Design review',preview:'Tomorrow'}]};
      if(name==='weather_places')return [{name:'Berlin, DE',latitude:52.52,longitude:13.4}];
      return [{title:'Inbox triage',detail:'Complete',open:'workflows'}];}}};
  });
  await page.goto(pathToFileURL(resolve(__dirname,'../web/companion.html')).href);
  const event=(key,payload)=>page.evaluate(([key,payload])=>window.handlers[key]({payload}),[key,payload]);
  const idle=async()=>{
    assert.equal(await page.isVisible('#mascot'),false);
    assert.equal(await page.isVisible('main'),false);
    assert.deepEqual(await page.evaluate(()=>calls.filter(([name])=>name==='island_panel').at(-1)[1].regions),[]);
    assert.equal(await page.evaluate(()=>document.getAnimations().length),0);
  };
  await idle();
  await event('island-hover',true);
  await page.getByText('Use current location',{exact:true}).waitFor();
  assert.deepEqual(await page.evaluate(()=>calls.filter(c=>c[0]==='island_weather').map(c=>c[1])),[{city:null,authorize:false,refresh:false}]);
  assert.equal(await page.evaluate(()=>calls.some(c=>c[0]==='island_cards')),false);
  await page.getByText('Use current location',{exact:true}).click();
  await page.waitForSelector('.forecast');
  assert.equal(await page.locator('.hours>div').count(),5);
  assert.equal(await page.locator('.hours span').first().textContent(),'23:00');
  await page.waitForTimeout(220);
  if(process.env.PREVIEW)await page.screenshot({path:process.env.PREVIEW+'/forecast.png',omitBackground:true});
  await page.click('#edit');
  assert.ok(await page.evaluate(()=>calls.some(([k,a])=>k==='launcher_open_widget'&&a.id==='island')));
  const url=pathToFileURL(resolve(__dirname,'../web/widgets.html')).href+'?view=island';
  await page.goto(url);
  await page.selectOption('#degrees','°F');
  await page.fill('#city','Berlin');await page.press('#city','Enter');
  await page.click('#places button');
  assert.equal(await page.locator('.forecast strong').textContent(),'54°F');
  assert.equal(await page.evaluate(()=>calls.some(([k])=>k==='orders_control')),false);
  if(process.env.PREVIEW){
    await page.setViewportSize({width:900,height:720});
    await page.screenshot({path:process.env.PREVIEW+'/editor.png'});
    await page.setViewportSize({width:380,height:368});
  }
  await page.uncheck('#hourly');
  await page.reload();
  assert.equal(await page.locator('#place-name').textContent(),'Berlin, DE');
  assert.equal(await page.locator('.hours').count(),0);
  await page.click('#follow');
  await page.waitForSelector('.weather-message button');
  await page.evaluate(()=>window.weatherError='denied');
  await page.click('#reload-weather');
  await page.getByText('Open Location Services').click();
  assert.ok(await page.evaluate(()=>calls.some(([k,a])=>k==='connection_action'&&a.action==='settings'&&a.id==='location')));
  await page.evaluate(()=>window.weatherError='offline');
  await page.click('#reload-weather');
  await page.getByText('Try again').waitFor();
  await page.evaluate(()=>{window.weatherError=null;window.allowed=true;});
  await page.getByText('Try again').click();
  await page.selectOption('#degrees','°C');
  assert.equal(await page.locator('.forecast strong').textContent(),'12°C');
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.selectOption('#island-mode','Calendar');
  await page.goto(pathToFileURL(resolve(__dirname,'../web/companion.html')).href);
  await event('island-hover',true);
  await page.getByText('Design review').waitFor();
  await page.evaluate(()=>{localStorage.setItem(island.key,JSON.stringify({mode:'Activity'}));window.dispatchEvent(new StorageEvent('storage',{key:island.key}));});
  await page.waitForSelector('.entry');
  assert.match(await page.textContent('main'),/Inbox triage/);
  const card=await page.evaluate(()=>calls.filter(([key])=>key==='island_panel').at(-1)[1].regions[0]);
  assert.deepEqual([card.x,card.y,card.width],[14,4,352]);
  await event('island-hover',false);
  await page.waitForTimeout(100);
  await event('island-hover',true);
  await page.waitForTimeout(360);
  assert.equal(await page.isVisible('main'),true);
  await event('island-hover',false);await page.waitForSelector('main',{state:'hidden'});
  const expanded=async(phase,w,h)=>{
    await event('live-status',{live:phase.startsWith('ambient'),phase});
    await event('island-size',[w,h]);
    await page.waitForTimeout(210);
    const box=await page.locator('#mascot').boundingBox(),left=(380-w)/2;
    assert.ok(box && box.x>=left && box.x+box.width<=left+52 && box.y>=0 && box.y+box.height<=h);
  };
  await expanded('recording',300,50);
  await expanded('transcribing',300,138);
  const hud=await browser.newPage({viewport:{width:300,height:152}});
  await hud.goto(pathToFileURL(resolve(__dirname,'../web/index.html')).href+'?island&preview=transcribing');
  const mascot=await page.locator('#mascot').boundingBox();
  for(const live of [false,true]){
    await hud.setViewportSize({width:300,height:64});
    const height=await hud.evaluate(live=>{
      document.documentElement.classList.add('camera-island');
      let height;
      const render=createHudRenderer(document,layout=>{height=layout.height});
      const text='Слова на экране. Long text. '.repeat(30);
      render({phase:'recording',text});
      render({phase:live?'success':'transcribing',message:live?'Live · Answer':'',text});
      return height;
    },live);
    assert.equal(height,live?250:106);
    await hud.setViewportSize({width:300,height});
    const text=await hud.locator('#transcript').boundingBox();
    assert.ok(text.x+40>=mascot.x+mascot.width && text.x+text.width<=300-(live?47:17));
    assert.equal(text.height,height-34);
    assert.ok(await hud.locator('#transcript').evaluate((el,live)=>el.scrollHeight>el.clientHeight &&
      (live?el.scrollTop===0:Math.abs(el.scrollTop+el.clientHeight-el.scrollHeight)<=1),live));
  }
  await hud.close();
  await event('island-size',[0,0]);
  await idle();
  await expanded('ambient_starting',214,42);
  await expanded('ambient_listening',214,42);
  await event('live-step',{step:2,total:3,label:'Delete <img onerror=alert()>',app:'Test',token:42,effect:'delete'});
  assert.equal(await page.locator('img').count(),0);
  assert.equal(await page.locator('#allow').isVisible(),true);
  await page.click('#allow');
  assert.deepEqual(await page.evaluate(()=>calls.filter(c=>c[0]==='companion_reply')),[['companion_reply',{token:42,allow:true}]]);
  await event('live-clear',41);
  assert.equal(await page.isVisible('footer'),true);
  await event('live-clear',42);
  assert.equal(await page.isVisible('footer'),false);
  await event('live-step',{label:'Press Settings',app:'Test',token:43,effect:'write'});
  await page.click('#deny');await page.click('#stop');
  assert.deepEqual(await page.evaluate(()=>calls.filter(c=>c[0]==='companion_reply').slice(-2).map(c=>c[1])),[{token:43,allow:false},{token:0,allow:false}]);
  await event('live-step',{label:'Inspect controls',step:2,total:3,pausable:true});
  await page.click('#pause');
  assert.deepEqual(await page.evaluate(()=>calls.at(-1)),['companion_reply',{token:0,allow:true}]);
  await event('live-step',{label:'Single step'});
  assert.equal(await page.isVisible('#pause'),false);
  await event('live-status',{live:false,phase:'idle'});
  await event('island-size',[0,0]);
  await idle();
  assert.deepEqual(errors,[]);
  console.log('Weather consent, forecast, midnight, editor persistence, units, denied access, offline retry, Calendar, hidden idle, mascot bounds, island cards, pause, approval, stale clear, rejection, stop and text escaping passed.');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
