// Runs the shipped webviews against the same Studio queue client used by Tauri.
// Supply a scratch queue directory; the speech, chat and production history stay untouched.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {readFileSync} = require('node:fs');
const {join,resolve} = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require('playwright-core');
const [root, setup] = process.argv.slice(2);
if (!root || !setup) throw Error('Supply a scratch queue directory and the packaged setup directory.');
const python='/usr/bin/python3';
function queue(scope,request){
  return new Promise((ok,fail)=>{
    const child=spawn(python,['-IB',join(setup,'training_queue.py'),'--root',root,'--python',python,'engine']);
    let out=''; child.stdout.setEncoding('utf8').on('data',chunk=>{out+=chunk;});
    child.on('error',fail);
    child.on('close',code=>{try{const result=JSON.parse(out);if(code)throw Error(result.error);ok(result);}catch(e){fail(e);}});
    child.stdin.end(JSON.stringify({...request,scope}));
  });
}
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_HEADLESS_SHELL});
  const errors=[];
  async function open(scope){
    const page=await browser.newPage({viewport:{width:360,height:495}});
    page.on('pageerror',error=>errors.push(error.message));
    await page.exposeFunction('engineIPC',async(name,args)=>{
      if(name==='chat_config')return {runtime:'studio',model:'unsloth/Qwen3.5-4B-GGUF'};
      assert.equal(name,'engine_request'); const req=args.request;
      if(req.op==='preview'){
        const {kind,artifact}=await queue(scope,{op:'artifact',id:req.id});
        assert.equal(kind,'music');
        return {url:'data:audio/wav;base64,'+readFileSync(join(root,String(req.id),artifact)).toString('base64')};
      }
      return queue(scope,req);
    });
    await page.addInitScript(()=>{window.__TAURI__={core:{invoke:(name,args)=>window.engineIPC(name,args||{})}};});
    await page.goto(pathToFileURL(resolve(__dirname,'../web/'+scope+'.html')).href);
    return page;
  }
  try{
    const train=await open('train');
    await train.locator('#utterance').fill('Open Calendar');
    await train.locator('#decision-form button').click();
    await train.waitForFunction(()=>document.querySelector('#prediction').textContent.includes('%'),null,{timeout:60000});
    await train.locator('#language-tab').click();
    await train.waitForFunction(()=>document.querySelector('#ej-model').options.length>0);
    const media=await open('models');
    await media.waitForFunction(()=>document.querySelector('#studio-model').value.includes('4B'));
    await media.locator('#generate-tab').click();
    for(const kind of ['image','video']){
      await media.locator('#ej-kind').selectOption(kind);
      await media.waitForFunction(()=>!document.querySelector('#ej-submit').disabled || document.querySelector('#ej-status').textContent.includes('Studio'));
      if(await media.locator('#ej-submit').isDisabled())
        assert.match(await media.locator('#ej-status').textContent(),/Studio/);
    }
    await media.locator('#ej-kind').selectOption('music');
    await media.locator('#ej-prompt').fill('Soft piano lullaby');await media.locator('#ej-lyrics').fill('[verse] The little blue river sings.');
    await media.locator('#ej-seconds').selectOption('5');
    await media.locator('#ej-submit').click();
    await media.getByRole('button',{name:'Preview',exact:true}).first().waitFor({timeout:360000});
    await media.getByRole('button',{name:'Preview',exact:true}).first().click();
    await media.waitForFunction(()=>document.querySelector('#ej-preview audio')?.duration>0);
    const length=await media.locator('#ej-preview audio').evaluate(e=>e.duration);
    for(const page of [train,media]){
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
    }
    assert.deepEqual(errors,[]);
    console.log('Studio decision and language selector, visual slots and playable WAV preview passed at 360px. Audio length:',length);
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
