// Exercise Train's user paths in an isolated browser. Studio integration is tested on the Mac.
const {chromium}=require(process.env.PLAYWRIGHT_PACKAGE || 'playwright-core');
const assert=require('node:assert/strict');
const {resolve}=require('node:path');
const {pathToFileURL}=require('node:url');
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_HEADLESS_SHELL});
  try {
    const page=await browser.newPage({viewport:{width:1000,height:720}});page.setDefaultTimeout(6000);
    const errors=[],calls=[],models=[{id:'qwen',name:'Qwen 9B',kind:'language'}];
    const sets=[{id:'local1',label:'Training examples',rows:32,source:'upload'},{id:'built',label:'My generated dataset',rows:5,source:'recipe'}];
    let recipeJob=null, submitted=null, offline=false, importCount=0;
    page.on('pageerror',e=>errors.push(e.message));
    await page.exposeFunction('ipc',async(name,{request:r}={})=>{
      if(name==='studio_open')return;
      calls.push(r.op);
      if(name==='engine_request'){
        if(r.op==='decision')return {choice:'act',probabilities:{act:.9}};
        if(r.op==='status')return {jobs:[]};
        if(r.op==='catalog')return {llms:[{id:'qwen',name:'Qwen'}],reasons:{llm:''}};
      }
      if(offline)throw Error('Unsloth Studio is unavailable');
      switch(r.op){
        case 'catalog':return {models,datasets:sets,backend:'mlx',memory:32};
        case 'datasets':return {datasets:sets};
        case 'upload':return ++importCount===1?null:sets[0];
        case 'inspect':return r.spec.dataset==='owner/custom'?{ready:false,hint:'Choose columns',columns:['question','result']}:
          {ready:true,hint:'Plain text',columns:['text','source_file'],rows:5};
        case 'recipes':return {saved:[],templates:[{id:'pdf',name:'PDF Document QA',description:'Ground answers in a document.'}]};
        case 'recipe':return {name:'PDF Document QA',seed:'unstructured',rows:5,providers:['Studio'],configured:false,
          localModels:['Qwen 4B'],blocks:[{name:'instruction',kind:'expression',field:'expr',text:'{{ question }}'}],edges:[]};
        case 'document':return {block:'a',file:'b',name:'sample.pdf'};
        case 'apply':
          assert.equal(r.document.name,'sample.pdf');if(r.ref.type==='template')assert.equal(r.edits.instruction,'{{ answer }}');
          if(r.action==='save')return {id:'saved',version:100};
          if(r.action==='check')return {valid:true};
          recipeJob={job_id:'job',execution_type:r.action,status:'completed',dataset:r.action==='full'?'built':null};
          return {id:'job',recipeId:'saved'};
        case 'recipejob':return {job:recipeJob && {...recipeJob,samples:r.samples?[{instruction:'Hello',output:'World'}]:null}};
        case 'start':submitted=r.spec;return {id:'train1',state:'queued'};
        case 'current':return {id:'train1',active:Boolean(submitted),phase:'training',message:'Training Qwen',step:1,total:4};
        case 'history':return {total:1,runs:[{project_name:'Saved adapter',id:'older',status:'completed',final_loss:.93,final_step:1}]};
        case 'stop':assert.equal(r.id,'train1');submitted=null;return {};
        default:throw Error('Unexpected '+r.op);
      }
    });
    await page.addInitScript(()=>{window.__TAURI__={core:{invoke:window.ipc}};});
    await page.goto(pathToFileURL(resolve(__dirname,'../web/train.html')).href);
    await page.getByText(/MLX · 32 GiB/).waitFor();
    assert(await page.locator('#start').isDisabled());
    await page.locator('#upload-data').click();assert.equal(await page.locator('#dataset-choice').inputValue(),'');
    await page.locator('#upload-data').click();await page.getByText('Dataset imported into Studio.').waitFor();assert.equal(await page.locator('#dataset-choice').inputValue(),'local1');
    assert.equal(await page.locator('#family').count(),0);
    await page.locator('#from-recipes').click();await page.getByRole('button',{name:/PDF Document QA/}).click();
    await page.locator('#pick-document').click();await page.getByText('sample.pdf').waitFor();
    await page.locator('#blocks summary').click();await page.getByLabel('Expression').fill('{{ answer }}');
    await page.locator('#check').click();await page.getByText('Studio validated this recipe.').waitFor();
    await page.locator('#save-recipe').click();await page.getByText('Saved in Unsloth Studio.').waitFor();
    await page.locator('#preview').click();await page.getByRole('button',{name:'View sample rows'}).click();await page.getByText(/Hello\s+World/).waitFor();
    assert.equal(await page.getByRole('button',{name:'Use for training →'}).count(),0);
    await page.locator('#full').click();await page.getByRole('button',{name:'Use for training →'}).click();await page.getByText('Plain text · 5 rows').waitFor();
    assert.equal(await page.locator('#dataset-choice').inputValue(),'built');await page.locator('#start').click();
    await page.getByText('Training Qwen',{exact:true}).waitFor();assert.equal(submitted.dataset,'built');assert(submitted.requestId);
    await page.getByRole('button',{name:'Stop & save'}).click();await page.getByText('Studio is stopping this run.').waitFor();
    await page.getByText('Quick tune & saved adapters').click();await page.locator('#ej-model option').waitFor({state:'attached'});
    await page.locator('[data-page=configure]').click();
    await page.locator('#source').selectOption('hub');
    await page.locator('#hub-id').fill('owner/custom');await page.locator('#hub-id').press('Tab');
    await page.locator('#mapping').waitFor();assert(await page.locator('#start').isDisabled());
    await page.locator('#user-column').selectOption('question');await page.locator('#answer-column').selectOption('result');assert(await page.locator('#start').isEnabled());
    for(const width of [360,650,1000]){
      await page.setViewportSize({width,height:680});
      for(const id of ['configure','recipes','runs']){
        await page.locator('[data-page='+id+']').click();assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      }
    }
    await page.locator('[data-page=configure]').click();offline=true;await page.locator('#refresh').click();await page.getByText(/Studio is unavailable/).waitFor();
    assert.deepEqual(errors,[]);console.log('Passed Train navigation, preflight and mapping, cancelled/imported files, recipe edits, preview/build handoff, training submission, stop, saved adapters, offline and 360/650/1000 px layouts.');
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
