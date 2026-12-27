// Use a disposable SQLite catalogue. Mail delivery, model lists and draft responses are synthetic.
const {chromium} = require(process.env.PLAYWRIGHT_PACKAGE || 'playwright-core');
const {spawn} = require('node:child_process');
const {mkdtempSync,rmSync} = require('node:fs');
const {tmpdir} = require('node:os');
const {join,resolve} = require('node:path');
const {createInterface} = require('node:readline');
const {pathToFileURL} = require('node:url');
const assert = require('node:assert/strict');
const fixture = `
import json,sys,sqlite3,time
from contextlib import closing
from email.utils import formatdate
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from launcher_files import Catalog
from workflows import MailWorkflow
from workflow_recipes import Recipes
import workflow_runs,workflow_prompts
root=Path(sys.argv[2]);data=root/"files";data.mkdir()
cat=Catalog(root/"index",[data]);cat.scan()
source=root/"mail.sqlite"
with closing(sqlite3.connect(source)) as db:
    db.executescript("CREATE TABLE documents(source TEXT PRIMARY KEY); CREATE TABLE chunks(source,text,metadata)")
mail=MailWorkflow(cat,source,decide=lambda _: {0},is_away=lambda:False,notify=lambda *_: (_ for _ in ()).throw(AssertionError("Unexpected delivery")))
recipes=Recipes(cat)
triage=dict(enabled=False,connected=False,status="Not connected",mode="preview",due=0)
for line in sys.stdin:
    item=json.loads(line);r=item['args'];answer={'id':item['id']}
    try:
        if item['name']=='workflow_control':
            a=r['action']
            workflow_runs.control(cat,mail,a,r.get('minutes'))
            if a=='enable':
                with closing(sqlite3.connect(source)) as db,db:
                    db.execute("INSERT INTO documents VALUES('gmail:sample')")
                    db.execute("INSERT INTO chunks VALUES('gmail:sample',?,?)",("Subject: Test\\nDate: "+formatdate(time.time()+1,usegmt=True)+"\\n\\nFixture.",'{"offset":0}'))
            if a=='run':
                mail.tick(time.time())
                with closing(cat.connect()) as db:
                    event,_=cat.notices.next(db,time.time());assert event['kind']=='important_mail'
                    cat.notices.acknowledge(db,event['id'],'accepted')
            out=workflow_runs.control(cat,mail);out['triage']=triage
        else:
            x=r['request'];op=x['op']
            if op=='models':out=[dict(id='Test Qwen',loaded=True,quant='Q4')]
            elif op=='tools':out=[]
            elif op=='draft':out=dict(title='Stretch',trigger='manual',minutes=60,source='none',query='',message='Stretch',enabled=True)
            else:
                out=recipes.command({**x,'action':op,'recipe':x.get('id'),'run':x.get('id')})
                if op=='run':workflow_prompts.run_one(cat,lambda p:'Synthetic answer to '+p['instructions'])
        answer['value']=out
    except Exception as e:answer['error']=str(e)
    print(json.dumps(answer),flush=True)
`;
(async()=>{
  const root=mkdtempSync(join(tmpdir(),'selflayer-workflows-'));
  const child=spawn('/usr/bin/python3',['-IB','-c',fixture,__dirname,root],{stdio:['pipe','pipe','inherit']});
  const requests=new Map();let sequence=0;
  createInterface({input:child.stdout}).on('line',s=>{const r=JSON.parse(s),pair=requests.get(r.id);requests.delete(r.id);r.error?pair.reject(Error(r.error)):pair.resolve(r.value);});
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_HEADLESS_SHELL});
  try{
    const page=await browser.newPage({viewport:{width:960,height:720}});page.setDefaultTimeout(8000);
    const actions=[]; const errors=[];page.on('pageerror',e=>errors.push(e.message));
    await page.exposeFunction('testWorkflow',(name,args)=>new Promise((resolve,reject)=>{
      actions.push([name,args?.action||args?.request?.op]); assert(['workflow_control','recipe_request'].includes(name));const id=++sequence;requests.set(id,{resolve,reject});child.stdin.write(JSON.stringify({name,args,id})+'\n');
    }));
    await page.addInitScript(()=>window.__TAURI__={core:{invoke:window.testWorkflow}});
    const base=pathToFileURL(resolve(__dirname,'../web/workflows.html')).href, loc=s=>page.locator(s), save=()=>loc('#save-task').click();
    const waitClosed=()=>loc('#sheet').waitFor({state:'hidden'});
    const search=loc('#search'), row=name=>page.locator('#tasks button').filter({hasText:name});
    await page.goto(base);await row('Mail heartbeat').waitFor();
    assert.equal(await loc('#tasks button').count(),3);
    await loc('#filter').selectOption('scheduled');await page.getByText('No scheduled tasks yet').waitFor();
    await loc('#empty-action').click();await loc('#instructions').fill('Weekly bulletin');await loc('#model').selectOption('Test Qwen');
    await loc('#repeat').selectOption('weekly');await loc('#time').fill('10:15');
    await loc('#advanced summary').click();await loc('#archive').check();await loc('#notify').selectOption('none');
    await loc('#effort').selectOption('low');await loc('#web-search').check();await loc('#load-model').check();await save();await waitClosed();
    await row('Weekly bulletin').click();assert.equal(await loc('#instructions').inputValue(),'Weekly bulletin');assert.equal(await loc('#effort').inputValue(),'low');
    if(!await loc('#advanced').evaluate(e=>e.open))await loc('#advanced summary').click();
    assert(await loc('#web-search').isChecked());assert(await loc('#archive').isChecked());assert(await loc('#load-model').isChecked());
    await loc('#run-recipe').click();await waitClosed();await loc('#history-tab').click();await loc('#history-filter').selectOption('archived');
    await page.getByRole('button',{name:'View result'}).click();await page.getByText('Synthetic answer to Weekly bulletin').waitFor();await page.keyboard.press('Escape');
    await loc('#tasks-tab').click();await row('Weekly bulletin').click();await loc('#pause-task').click();await waitClosed();
    await loc('#filter').selectOption('paused');await row('Weekly bulletin').click();await loc('#pause-task').click();await waitClosed();
    await loc('#filter').selectOption('all');await row('Mail heartbeat').click();await loc('#enabled').check();await page.getByText(/^Watching/).waitFor();
    await loc('#interval').selectOption('5');await loc('#engine').selectOption('studio');await loc('#run').click();await loc('#sheet[aria-busy]').waitFor({state:'hidden'});
    await loc('#close').click();await loc('#history-tab').click();await loc('#history-filter').selectOption('recent');
    try { await page.getByText('Manual · 1 message · Mac accepted').waitFor(); } catch(e) { throw Error(JSON.stringify({actions, visible:await loc('#runs').innerText(), notice:await loc('#sheet-status').innerText()})+' '+e); }
    await page.goto(base+'?workflow=mail');await loc('#settings-mail').waitFor();
    assert.equal(await loc('#engine').inputValue(),'studio');assert.equal(await loc('#interval').inputValue(),'5');await page.keyboard.press('Escape');
    await loc('#new-task').click();await loc('#type-tool').click();await loc('#recipe-ask').fill('Remind me to stretch.');
    await loc('#draft').click();await loc('#apply-plan').click();await waitClosed();await row('Stretch').waitFor();
    await search.fill('not-here');await page.getByText('No matching workflows').waitFor();await loc('#empty-action').click();await row('Stretch').waitFor();
    for(const [width,height] of [[960,700],[650,540],[360,385]]){
      await page.setViewportSize({width,height});
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      if(process.env.WF_SCREENSHOTS && width===960){
        await page.screenshot({path:join(process.env.WF_SCREENSHOTS,'list.png')});
      }
      await loc('#new-task').click();await loc('#advanced summary').click();
      assert(await page.evaluate(()=>{const d=document.querySelector('#sheet'),b=document.querySelector('#save-task').getBoundingClientRect();return d.scrollWidth<=d.clientWidth+1 && b.bottom<=innerHeight && b.right<=innerWidth;}));
      if(process.env.WF_SCREENSHOTS && width===960)await page.screenshot({path:join(process.env.WF_SCREENSHOTS,'sheet.png')});
      await page.keyboard.press('Escape');await waitClosed();assert(await loc('#new-task').evaluate(e=>e===document.activeElement));
    }
    await row('Stretch').click();await loc('#remove').click();await page.getByRole('button',{name:'Confirm delete'}).click();await waitClosed();await row('Stretch').waitFor({state:'hidden'});
    assert.deepEqual(errors,[]);
    console.log('Passed search, empty state, scheduling sheet, model options, archive/result, pause/resume, native mail controls, receipt, deep link, AI draft, deletion and 360–960 px layouts.');
  }finally{
    await browser.close();child.stdin.end();await new Promise(ok=>child.exitCode!==null?ok():child.once('exit',ok));
    rmSync(root,{recursive:true,force:true});
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
