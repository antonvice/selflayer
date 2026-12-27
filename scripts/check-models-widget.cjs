// Run with the same Playwright installation and browser as check-launcher-home.cjs.
const {chromium}=require(process.env.PLAYWRIGHT_PACKAGE || 'playwright-core');
const assert=require('node:assert/strict');
const {resolve}=require('node:path');
const {pathToFileURL}=require('node:url');

(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_HEADLESS_SHELL});
  try {
    const page=await browser.newPage({viewport:{width:980,height:720}});
    page.setDefaultTimeout(5000);
    const errors=[],calls=[];page.on('pageerror',e=>errors.push(e.message));
    const large='unsloth/gemma-3-27b-it-GGUF',small='unsloth/Qwen3.5-4B-GGUF',mlx='mlx-community/Test-4bit';
    const make=(id,format='gguf')=>({id,format,task:'text-generation',downloads:321000,license:'apache-2.0'});
    let saved={model:'gemini-3.8-flash',runtime:'gemini'},offline=false,installed=false,finish=false;
    const variants=[['UD-Q4_K_XL',16826326752,17684066144],['BF16',54027964448,54885703840],['IQ1_S',6506339424,7364078816]];
    await page.exposeFunction('modelFixture',async(name,args={})=>{
      calls.push([name,args]);
      if(name==='models_catalog')return {hardware:{chip:'Apple M4',unified_memory_bytes:32*2**30},rows:[make(small)]};
      if(name==='chat_config')return saved;
      if(name==='models_hub'){
        if(args.query==='slow')await new Promise(r=>setTimeout(r,600));
        return args.format==='mlx'?[make(mlx,'mlx')]:args.query==='none'?[]:args.query==='slow'?[make('org/stale')]:[make(large),make(small)];
      }
      if(name==='studio_select'||name==='models_select'){saved={model:args.model,runtime:args.runtime||'studio'};return;}
      if(name==='train_open')return true;
      const a=args.request;
      if(name==='model_hub_request' && offline)throw Error('Studio unavailable');
      if(a?.op==='inventory')return {rows:[{...make(small),chatId:small},...(installed?[{...make(large),chatId:large}]:[])],freeDisk:110e9};
      if(a?.op==='variants'){
        const data=a.repo===large?variants:a.format==='mlx'?[['',4e9,4.1e9]]:[['Q4_K_M',2.7e9,3.4e9]];
        return {preferred:data[0][0],vision:true,variants:data.map(([quant,bytes,download],i)=>({quant,label:quant||'4bit',bytes,download,installed:(installed&&a.repo===large&&i===0)||a.repo===small}))};
      }
      if(a?.op==='download')return {state:'running',generation:3};
      if(a?.op==='transfer'){
        if(finish)installed=true;
        return {state:finish?'complete':'running',verified:finish,received:finish?a.bytes:2e9,total:a.bytes,generation:3};
      }
      throw Error('Unexpected call '+name);
    });
    await page.addInitScript(()=>{window.__TAURI__={core:{invoke:(...args)=>window.modelFixture(...args)}};});
    const url=pathToFileURL(resolve(__dirname,'../web/models.html')).href;
    await page.goto(url);
    await page.locator('.hub-pick .hub-fit').filter({hasText:'Slower replies'}).waitFor();assert.match(await page.locator('#hardware').textContent(),/Apple M4.*32 GiB/);
    assert.equal(await page.getByRole('button',{name:/Media|Generate|Voice settings/}).count(),0);
    const q=page.getByLabel('Compare quantizations');
    await page.getByRole('button',{name:/Smaller download/}).click();
    assert.equal(await q.inputValue(),'IQ1_S');
    await q.selectOption('BF16');await page.locator('.hub-pick .hub-fit').filter({hasText:'Over memory budget'}).waitFor();
    await q.selectOption('IQ1_S');await page.locator('.hub-pick .hub-fit').filter({hasText:'Quality tradeoff'}).waitFor();
    await q.selectOption('UD-Q4_K_XL');await page.locator('#download-model').click();
    await page.getByText(/2.0 GB of/).waitFor();
    await page.reload();await page.getByText(/2.0 GB of/).waitFor();
    finish=true;await page.getByText('Download verified in Studio’s model folder.').waitFor();
    await page.getByRole('button',{name:'Use for chat'}).click();
    await page.getByRole('button',{name:'Selected for chat'}).waitFor();
    assert.equal(saved.model,large+':UD-Q4_K_XL');
    await page.getByRole('button',{name:'Dismiss'}).click();
    const search=page.getByRole('searchbox');
    await search.fill('slow');await page.waitForTimeout(260);await search.fill('none');
    await page.getByText(/No matching models/).waitFor();await page.waitForTimeout(450);assert.equal(await page.locator('.hub-model').count(),0);
    await search.fill('');await page.getByLabel('Model format').selectOption('mlx');await page.getByRole('heading',{name:'Test-4bit'}).waitFor();
    await page.getByRole('button',{name:'On Device'}).click();await search.fill('qwen');
    await page.locator('.hub-model').waitFor();assert.equal(await page.locator('.hub-model').count(),1);
    await page.setViewportSize({width:360,height:450});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.getByRole('button',{name:'Train ↗'}).click();assert(calls.some(([c])=>c==='train_open'));
    offline=true;await page.getByRole('button',{name:'Refresh models'}).click();await page.getByText(/showing shared cache/).waitFor();
    for (const [model,runtime] of [['qwen3.5-4b','blazer'],['qwen3.5:4b','ollama']]) {
      await page.locator('#chat-model').selectOption(model);
      await page.waitForFunction(value=>document.getElementById('chat-model').value===value&&!document.getElementById('chat-model').disabled,model);
      assert.deepEqual(saved,{model,runtime});
    }
    await page.locator('#chat-model').selectOption('gemini-3.6-flash');await page.getByText('Selection saved').waitFor();
    assert.equal(saved.runtime,'gemini');assert.deepEqual(errors,[]);
    console.log('Model hub passed discovery, quant ratings, stale search, transfer, reopen, exact chat routing, Train, offline Gemini and 360px layout.');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
