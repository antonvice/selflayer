// Real widget DOM and synthetic bridge. No API or Keychain access.
const {chromium}=require(process.env.PLAYWRIGHT_PACKAGE||'playwright-core');
const assert=require('node:assert/strict');
const {pathToFileURL}=require('node:url');
const {resolve}=require('node:path');
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM_HEADLESS_SHELL});
 try{
  const page=await browser.newPage({viewport:{width:940,height:740}});
  page.setDefaultTimeout(4500);
  const calls=[],errors=[],id='ab'.repeat(16);
  let saved;
  page.on('pageerror',e=>errors.push(e.message));
  await page.exposeFunction('command',(cmd,{action:a}={})=>{
    if(cmd==='orders_control')return {rows:[],count:0};
    if(cmd==='widget_plan')return {blocks:[],search:'sales'};
    if(cmd!=='widget_connector')throw Error(cmd);
    calls.push(a.op);
    switch(a.op){
      case 'list':return saved?[saved]:[];
      case 'directory':return [{name:'Sales analytics',url:'https://api.apis.guru/v2/specs/example/openapi.json'}];
      case 'discover':return {openapi:'3.0.0',servers:[{url:'https://metrics.example.org/v2'}],paths:{
        '/accounts':{post:{}},'/sales/{region}':{get:{summary:'Regional sales'}}}};
      case 'preview':
        assert.equal(a.auth,'bearer');assert.equal(a.secret,'mock-secret');
        return {ticket:id,url:a.url,values:{'/sales/count':42,'/sales/total':12040,'/sales/returns':0,'/other':'<iframe src="evil">'}};
      case 'approve':
        assert.equal(a.ticket,id);assert.equal(a.fields.length,2);assert.equal(a.minutes,5);
        assert.equal(a.fields[0].label,'Orders');
        return saved={id,name:a.name,url:'https://metrics.example.org/v2/sales/us',auth:'bearer',fields:a.fields,minutes:a.minutes};
      case 'read':
        assert.deepEqual(a,{op:'read',id});
        return {host:'metrics.example.org',name:saved.name,updated:Math.round(Date.now()/1000),rows:saved.fields.map((f,i)=>({label:f.label,value:[42,12040][i]}))};
      case 'revoke':assert.equal(a.id,id);saved=null;return;
      default:throw Error(a.op);
    }
  });
  await page.addInitScript(()=>{window.__TAURI__={core:{invoke:window.command},event:{listen:()=>{}}};});
  const snap=async name=>{if(process.env.PREVIEW)await page.screenshot({path:process.env.PREVIEW+'/'+name+'.png'});};
  await page.goto(pathToFileURL(resolve('web/widgets.html')).href);
  await page.click('#api-manage');
  await page.waitForSelector('#api-saved small');
  await snap('api-home');
  await page.click('#api-close');
  await page.fill('#description','My sales widget');await page.click('#quick-build button');
  await page.waitForSelector('#api-saved small');
  assert.equal(await page.inputValue('#api-query'),'sales');
  assert(!calls.includes('directory'));
  await page.click('#api-find');await page.click('#api-results button');
  await page.getByText('Regional sales').click();
  assert.equal(await page.inputValue('#api-url'),'https://metrics.example.org/v2/sales/{region}');
  assert(await page.isDisabled('#api-preview'));
  await page.fill('#api-url','https://metrics.example.org/v2/sales/us');
  await page.selectOption('#api-auth','bearer');await page.fill('#api-secret','mock-secret');
  assert(!calls.includes('preview'));await snap('api-review');
  await page.click('#api-preview');
  await page.waitForSelector('#api-fields input');assert(!calls.includes('approve'));
  assert.equal(await page.locator('iframe').count(),0);
  await page.getByLabel('Label for /sales/count').fill('Orders');
  await page.getByLabel('Show /sales/returns').uncheck();
  await page.selectOption('#api-minutes','5');
  await snap('api-grant');
  await page.click('#api-approve');
  await page.waitForSelector('#sample-content .widget-line');
  await snap('api-sample');
  assert.equal(await page.inputValue('#api-secret'),'');
  await page.click('#save-widget');
  const store=await page.evaluate(()=>JSON.stringify(localStorage));
  assert(store.includes('api-'+id));assert(!/mock-secret|metrics.example.org|12040/.test(store));
  await page.click('#api-manage');await page.getByRole('button',{name:'Add',exact:true}).click();
  await page.waitForSelector('#sample-content .widget-line');
  assert.equal(calls.filter(x=>x==='preview').length,1);
  await page.selectOption('#add-block','Clock');
  await page.waitForSelector('#sample-content [data-block=Clock]');
  await page.waitForSelector('#sample-content .widget-line');
  await page.click('#api-add');await page.getByText('Revoke',{exact:true}).click();
  assert(!calls.includes('revoke'));await page.getByText('Confirm revoke').click();
  await page.waitForFunction(()=>document.querySelector('#sample-content').textContent.includes('Disconnected'));
  assert(!saved);
  assert.equal(await page.locator('#sample-content [data-block=Clock]').count(),1);
  await page.setViewportSize({width:400,height:420});
  await page.emulateMedia({colorScheme:'dark'});
  await snap('api-narrow');
  assert(await page.locator('#api').evaluate(d=>d.scrollWidth<=d.clientWidth));
  await page.click('#api-close');
  await page.click('#library');await page.fill('#description','Track flight BAW117');await page.click('#quick-build button');
  await page.waitForSelector('#api-url');assert.equal(await page.inputValue('#api-url'),'https://api.adsb.lol/v2/callsign/BAW117');
  await page.selectOption('#api-auth','key');
  await page.fill('#api-secret','not-a-real-key');
  await page.fill('#api-url','https://other.example.com/report');
  assert.equal(await page.inputValue('#api-secret'),'');
  await page.keyboard.press('Escape');
  assert.equal(calls.filter(x=>x==='preview').length,1);
  assert.deepEqual(errors,[]);
  console.log('Discovery, explicit preview, field selection, save, reuse, revoke and cancel passed.');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
