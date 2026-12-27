// Exercise the actual widget document against a synthetic shipment.
const {chromium}=require(process.env.PLAYWRIGHT_PACKAGE || 'playwright-core');
const assert=require('node:assert/strict');
const path=require('node:path');
const {pathToFileURL}=require('node:url');
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try{
    const page=await browser.newPage({viewport:{width:900,height:720}});
    const actions=[],errors=[];let collected=false, shopConnected=false;
    page.on('pageerror',e=>errors.push(e.message));
    await page.exposeFunction('command',(cmd,args)=>{
      actions.push([cmd,args.action,args.url]);
      if(cmd==='launcher_open_url')return;
      assert.equal(cmd,'orders_control');
      if(args.action==='shop_connect')shopConnected=true;
      if(args.action==='shop_disconnect')shopConnected=false;
      if(args.action==='collect'){assert.equal(args.shipment,'a'.repeat(64));collected=true;}
      return {shop:{enabled:shopConnected,status:shopConnected?'Up to date':'Disconnected'},count:collected?0:1,enabled:true,last:1_800_000_000,status:'Gmail up to date',rows:collected?[]:[
        {id:'a'.repeat(64),item:'Camera',merchant:'Photo shop',carrier:'UPS',origin:'Berlin, DE',destination:'Boston, US',number:'DEMO123456',
         thread:'a123',mailTime:1_800_000_000,status:'In transit'}]};
    });
    await page.addInitScript(()=>window.__TAURI__={core:{invoke:window.command},event:{listen:()=>{}}});
    await page.goto(pathToFileURL(path.resolve('web/widgets.html')).href);
    await page.getByText('1 shipment',{exact:true}).waitFor();
    await page.getByRole('button',{name:/Order tracking/}).click();
    await page.getByRole('button',{name:'Connect Shop',exact:true}).click();
    await page.getByRole('button',{name:'Disconnect Shop',exact:true}).click();
    await page.getByRole('button',{name:'Connect Shop',exact:true}).waitFor();
    const card=page.locator('#shipments summary');await card.click();
    await page.getByText('DEMO123456',{exact:true}).waitFor();
    assert.equal(await page.locator('#pins circle').count(),2);
    assert.equal(await page.locator('#pins path').count(),1);
    await page.getByRole('button',{name:'Track shipment'}).click();
    await page.getByRole('button',{name:'Open email'}).click();
    await page.getByRole('button',{name:'Refresh'}).click();
    await page.getByRole('button',{name:'Mark collected…'}).click();
    await page.getByRole('button',{name:'Cancel',exact:true}).click();assert.equal(collected,false);
    await card.waitFor();
    await page.getByRole('button',{name:'Mark collected…'}).click();await page.keyboard.press('Escape');assert.equal(collected,false);
    await page.getByRole('button',{name:'Mark collected…'}).click();
    await page.locator('#confirm-collect').click();await page.getByText('No tracked shipments yet.').waitFor();
    await page.setViewportSize({width:400,height:400});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    const urls=actions.filter(([name])=>name==='launcher_open_url').map(([, ,url])=>url);
    assert.deepEqual(urls,['https://www.ups.com/track?tracknum=DEMO123456','https://mail.google.com/mail/u/0/#all/a123']);
    assert(actions.some(([,action])=>action==='refresh'));
    assert(actions.some(([,action])=>action==='collect'));
    assert.deepEqual(errors,[]);
    console.log('Widget library, two map endpoints, shipment details, source email, refresh, collection cancellation, Escape, confirmation and narrow layout passed.');
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
