// Actual Punk Bar DOM, search worker and installed models. Mock only the desktop and clipboard.
const {chromium}=require(process.env.PLAYWRIGHT_PACKAGE||'playwright-core');
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {resolve,join}=require('node:path');
const {homedir}=require('node:os');
const {pathToFileURL}=require('node:url');
const assert=require('node:assert/strict');

(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_HEADLESS_SHELL});
  const python=join(homedir(),'Library/Application Support/Whisperpunk/Search/venv/bin/python');
  // Hold the writer lock in the parent so the fixture never starts scanning or running workflows.
  const worker=spawn(python,['-E','-B','-s','-u','-c',`
import fcntl,sys,subprocess,tempfile,pathlib
with tempfile.TemporaryDirectory() as d:
    with (pathlib.Path(d)/"writer.lock").open("a") as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        subprocess.run([sys.executable,"-E","-s","-B","-u",sys.argv[1],d,d],check=True)
`,resolve(process.env.SETUP_DIR||'scripts','launcher_worker.py')],{stdio:['pipe','pipe','inherit']});
  const pending=new Map(),requests=[],copied=[],errors=[];
  let height=0;
  createInterface({input:worker.stdout}).on('line',line=>{
    const {id,value,error}=JSON.parse(line);
    if(!pending.has(id))return;
    const reply=pending.get(id);
    pending.delete(id);
    if(error)reply.reject(error);else reply.resolve(value);
  });
  try{
    const page=await browser.newPage({viewport:{width:660,height:350}});
    page.setDefaultTimeout(8000);
    page.on('pageerror',e=>errors.push(e.message));
    await page.exposeFunction('bridge',(cmd,args={})=>{
      if(cmd==='launcher_bar'){
        const req=args.request;
        if(req.action==='state')return {saved:{},items:[],tools:[]};
        if(req.action==='workflows')return [];
        assert.equal(req.action,'translate');
        const id=requests.push(req.query);
        worker.stdin.write(JSON.stringify({...req,op:'bar',id})+'\n');
        return new Promise((resolve,reject)=>pending.set(id,{resolve,reject}));
      }
      if(cmd==='launcher_layout'){height=args.height;return;}
      if(cmd==='launcher_copy'){copied.push(args.text);return;}
      if(cmd==='launcher_apps')return [];
      if(cmd==='launcher_progress')return {phase:'ready'};
      if(cmd==='launcher_overview'||cmd==='desktop_catalog')return {};
      if(cmd==='launcher_monitor')return {cpu:1,byCPU:[],byRAM:[]};
      errors.push(cmd);
    });
    await page.addInitScript(()=>{
      window.listeners={};
      window.__TAURI__={core:{invoke:window.bridge},event:{listen:(key,fn)=>{listeners[key]=fn;}}};
    });
    await page.goto(pathToFileURL(resolve('web/launcher.html')).href);
    await page.evaluate(()=>listeners['launcher-open']({payload:'tr:'}));
    const input=page.locator('#query');
    const names=page.locator('.row[data-kind=translation] .name');
    await page.waitForTimeout(300);
    assert.deepEqual(requests,[]);
    await input.fill('tr: invest');
    await input.fill('tr: investigate');
    await names.first().waitFor();
    assert.equal(await names.first().textContent(),'расследовать');
    assert((await names.allTextContents()).includes('исследовать'));
    await page.waitForTimeout(180);
    await page.setViewportSize({width:660,height});
    if(process.env.PREVIEW)await page.screenshot({path:process.env.PREVIEW+'/translate.png'});
    await input.press('Enter');
    await page.waitForFunction(()=>document.querySelector('#status').textContent==='Copied');
    assert.deepEqual(copied,['расследовать']);
    await input.press('ArrowDown');
    await input.press('Enter');
    await page.waitForTimeout(150);
    assert.equal(copied[1],await names.nth(1).textContent());
    await input.fill('translate: расследовать');
    await page.getByText('investigate',{exact:true}).waitFor();
    assert.equal(await names.first().textContent(),'investigate');
    await input.press('Meta+k');
    await page.getByText('Translate back',{exact:true}).click();
    await page.getByText('расследовать',{exact:true}).waitFor();
    await input.fill('tr: 1234');
    await page.getByText(/Type English or Russian/).waitFor();
    assert.equal(await names.count(),0);
    assert.deepEqual(requests,['investigate','расследовать','investigate','1234']);
    assert.deepEqual(errors,[]);
    console.log('Punk Bar + worker passed both directions, debounce, alternate selection, copy, back translation and invalid input.');
  }finally{
    worker.stdin.end();
    await browser.close();
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
