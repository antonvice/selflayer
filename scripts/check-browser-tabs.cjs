// Run with Playwright and a full Chrome for Testing executable. Only synthetic pages are opened.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const http = require('node:http');
const readline = require('node:readline');
const {spawn, execFileSync} = require('node:child_process');
const {chromium} = require('playwright-core');

const repo = path.resolve(__dirname,'..');
const extensionId = 'jdckfpfocnghdgkhdefcfgcclmpgmlle';
const harness = `
import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from launcher_tabs import OpenTabs,socket_path
root=Path(sys.argv[2]);tabs=OpenTabs();tabs.serve(root)
print('ready',flush=True)
try:
    for line in sys.stdin:
        op,arg=json.loads(line)
        try:
            if op=='read': value=tabs.attachment(arg)
            elif op=='focus': value=tabs.focus(arg)
            else: value=tabs.search(arg)
            print(json.dumps({'value':value}),flush=True)
        except ValueError as e: print(json.dumps({'error':str(e)}),flush=True)
finally:
    address=socket_path(root);address.unlink(missing_ok=True);address.parent.rmdir()
`;

async function main() {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(),'wp-tab-check-'));
  const profile = path.join(temp,'profile'), extension = path.join(temp,'extension');
  const index = path.join(temp,'search'), home=path.join(temp,'home');
  fs.mkdirSync(home);fs.mkdirSync(index);
  fs.cpSync(path.join(repo,'integrations/chrome-tabs'),extension,{recursive:true});
  // A disposable Chrome profile can still find the Mac's installed native host.
  const testHost = 'com.antonvice.selflayer.fixture';
  const background = path.join(extension, 'background.js');
  fs.writeFileSync(background, fs.readFileSync(background, 'utf8').replace('com.antonvice.whisperpunk.tabs', testHost));
  const manifestPath = path.join(extension,'manifest.json');
  const manifest = JSON.parse(fs.readFileSync(manifestPath,'utf8'));
  assert.equal(manifest.host_permissions,undefined);
  // Pre-grant exactly one fixture host in this disposable copy. Real installations start with zero sites.
  manifest.host_permissions=['http://127.0.0.1/*'];
  fs.writeFileSync(manifestPath,JSON.stringify(manifest));
  const env={...process.env,HOME:home,WHISPERPUNK_TAB_INDEX:index};
  const chrome=process.env.WHISPERPUNK_TEST_CHROMIUM;
  assert.ok(chrome,'Set WHISPERPUNK_TEST_CHROMIUM to full Chrome for Testing');
  // Running from the app bundle or a disposable fixture does not require Chrome access to Documents.
  const hostDir=path.join(temp,'host');
  fs.mkdirSync(hostDir);
  for(const file of ['browser-tab-host.py','launcher_tabs.py'])fs.copyFileSync(path.join(repo,'scripts',file),path.join(hostDir,file));
  const src=process.env.WHISPERPUNK_TEST_TAB_HOST || path.join(hostDir,'browser-tab-host.py');
  const setup=path.join(repo,'scripts/setup-tabs.py');
  // Chrome may sanitize the host environment. Pin the synthetic index in the test host itself.
  const shim=path.join(temp,'test-host'), trace=path.join(temp,'host.log');
  fs.writeFileSync(shim,'#!/usr/bin/python3\nimport os,sys\n'+
    'with open('+JSON.stringify(trace)+',"a") as f:\n os.dup2(f.fileno(),2)\n print("origin match:",sys.argv[1:2]==['+JSON.stringify('chrome-extension://'+extensionId+'/')+'],file=f,flush=True)\n'+
    'os.environ["WHISPERPUNK_TAB_INDEX"]='+JSON.stringify(index)+'\nos.execv('+JSON.stringify(src)+',['+JSON.stringify(src)+']+sys.argv[1:])\n',{mode:0o755});
  const entry = execFileSync('/usr/bin/python3',['-IB',setup,'--directory',path.join(profile,'NativeMessagingHosts'),'--host',shim],{env,encoding:'utf8'}).trim();
  const registration = JSON.parse(fs.readFileSync(entry, 'utf8'));
  fs.writeFileSync(path.join(path.dirname(entry),testHost+'.json'), JSON.stringify({...registration,name:testHost}));
  const worker=spawn('/usr/bin/python3',['-IBu','-c',harness,path.join(repo,'scripts'),index],{env,stdio:['pipe','pipe','inherit']});
  const lines=readline.createInterface({input:worker.stdout})[Symbol.asyncIterator]();
  const request=async(op,arg)=>{
    worker.stdin.write(JSON.stringify([op,arg])+'\n');
    const row=JSON.parse((await lines.next()).value);
    if(row.error)throw new Error(row.error);
    return row.value;
  };
  async function until(check, description) {
    for(let tries=0;tries<100;tries++) {
      const value=await check();if(value)return value;
      await new Promise(r=>setTimeout(r,100));
    }
    throw new Error(description);
  }
  let browser, server;
  try {
    assert.equal((await lines.next()).value,'ready');
    server=http.createServer((req,res)=>{
      const newPage=req.url.startsWith('/notes');
      res.setHeader('content-type','text/html; charset=utf-8');
      res.end('<title>'+(newPage?'Notes':'EME reference')+'</title><main><p>'+
        (newPage?'Cobalt fixture':'Incremental centroids. Verification tag PINE-843.')+
        '</p><textarea>UNSUBMITTED-SENTINEL</textarea><p hidden>HIDDEN-SENTINEL</p></main>');
    });
    await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
    const url='http://127.0.0.1:'+server.address().port;
    browser=await chromium.launchPersistentContext(profile,{executablePath:chrome,env,headless:true,
      args:['--disable-extensions-except='+extension,'--load-extension='+extension,'--no-first-run']});
    const sw=browser.serviceWorkers()[0] || await browser.waitForEvent('serviceworker',{timeout:10000});
    assert.ok(sw.url().includes(extensionId));
    const source=await browser.newPage();
    await source.goto(url+'/algorithm?q=QUERY-SENTINEL');
    const row=await until(async()=>(await request('search','EME'))[0],'The chosen site did not reach the native host.').catch(async error=>{
      const status=await sw.evaluate(async()=>({connected:!!port,error:connectionError,sites:(await chrome.permissions.getAll()).origins,tracked:versions.size}));
      throw new Error(error.message+' '+JSON.stringify(status)+' '+(fs.existsSync(trace)?fs.readFileSync(trace,'utf8').slice(-512):'No host invocation.'));
    });
    const evidence=await request('read',row.id);
    assert.match(evidence.text,/PINE-843/);
    assert.doesNotMatch(evidence.text,/UNSUBMITTED|HIDDEN-SENTINEL|QUERY-SENTINEL/);
    const ungranted=await browser.newPage();
    await ungranted.goto(url.replace('127.0.0.1','localhost')+'/ungranted');
    await request('focus',row.id);
    assert.equal(await sw.evaluate(async()=>new URL((await chrome.tabs.query({active:true,lastFocusedWindow:true}))[0].url).pathname),'/algorithm');
    await source.evaluate(()=>{document.querySelector('p').textContent='Prismatic update';});
    await until(async()=>(await request('search','Prismatic'))[0],'Changed page text did not update');
    assert.equal((await request('search','PINE-843')).length,0);
    await assert.rejects(request('read',row.id),/closed/);
    await source.goto(url+'/notes');
    await until(async()=>(await request('search','Cobalt'))[0],'Navigation did not replace the index entry');
    assert.equal((await request('search','Prismatic')).length,0);
    await source.close();
    await until(async()=>!(await request('search','Cobalt')).length,'Closing a tab left its content in search');
    assert.equal((await request('search','EME')).length,0,'An ungranted host was indexed');
    console.log('Verified the native Chrome bridge, site scope, filtered content, tab focus, live edits, navigation and close.');
  } finally {
    if(browser)await browser.close();
    if(server)await new Promise(resolve=>server.close(resolve));
    worker.stdin.end();
    if(worker.exitCode===null)await new Promise(resolve=>worker.once('close',resolve));
    fs.rmSync(temp,{recursive:true,force:true});
  }
}
main().catch(e=>{console.error(e.message);process.exitCode=1;});
