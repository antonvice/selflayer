// Exercise the Projects controls offscreen. The native project tests cover real folders, SQLite and subprocesses.
const assert = require('node:assert/strict');
const {resolve} = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require('playwright-core');

(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.CHROMIUM_HEADLESS_SHELL});
  try {
    const page = await browser.newPage({viewport:{width:360,height:500}});
    const errors = [], projects = [], events = [];
    const recipe = {kind:'python', label:'python3 -m unittest discover -s tests'};
    page.on('pageerror', error => errors.push(error.message));
    await page.exposeFunction('projectTestInvoke', async (name, {request}) => {
      assert.equal(name, 'project_request');
      const {op,id} = request;
      events.push(request);
      if(op === 'list')return projects.map(({id,name})=>({id,name}));
      if(op === 'create'){
        const record = {id:projects.length+1,name:request.name,folder:request.folder,brief:request.brief,
          tasks:[],checks:[],available:[recipe],onDisk:true,instructions:{revision:0,text:'',canUndo:false}};
        projects.push(record);
        return record;
      }
      if(op === 'cancel')return null; // Completion arrives independently from the native child.
      const project = projects.find(p=>p.id===id);
      assert.ok(project);
      switch(op){
        case 'inspect': break;
        case 'save': project.brief=request.brief; break;
        case 'instructions':
          assert.equal(request.revision,project.instructions.revision);
          project.previous=project.instructions.text;
          project.instructions={text:request.text.trim(),revision:request.revision+1,canUndo:true}; break;
        case 'undo_instructions':
          assert.equal(request.revision,project.instructions.revision);
          project.instructions={text:project.previous,revision:request.revision+1,canUndo:false}; break;
        case 'add_task': project.tasks.push({id:project.tasks.length+1,text:request.text,done:false}); break;
        case 'mark': project.tasks.find(t=>t.id===request.task).done=request.done; break;
        case 'run': project.checks.unshift({id:project.checks.length+1,command:recipe.label,state:'running',started:1}); break;
        case 'chat': return null;
        default: throw Error(op);
      }
      return project;
    });
    await page.addInitScript(() => {
      window.__TAURI__ = {core:{invoke:window.projectTestInvoke},event:{listen:async(name,callback)=>{
        window.addEventListener(name,e=>callback({payload:e.detail}));
      }}};
    });
    const finish = async (state, detail) => {
      Object.assign(projects[0].checks[0],{state,detail,finished:2});
      await page.evaluate(()=>window.dispatchEvent(new CustomEvent('project-check-finished',{detail:1})));
    };
    const button = name=>page.getByRole('button',{name,exact:true});
    await page.goto(pathToFileURL(resolve(__dirname,'../web/projects.html')).href);
    await page.getByText('Add a project to save its brief and tasks.').waitFor();
    await button('New project…').click();
    await page.getByLabel('Name',{exact:true}).fill('Sample');
    await page.getByLabel('Local folder').fill('/fixture/site');
    await page.getByLabel('Create folder if missing').check();
    await page.locator('#new-brief').fill('Build a home page');
    await button('Save project').click();
    await page.locator('#project').waitFor();
    assert.equal(events.find(e=>e.op==='create').create_missing,true);
    await page.getByText('Chat instructions',{exact:true}).click();
    await page.getByLabel('Project chat instructions').fill('Use metric units.');
    await button('Save instructions').click();
    await button('Undo edit').waitFor();
    await button('Undo edit').click();
    await button('Undo edit').waitFor({state:'hidden'});
    assert.equal(await page.getByLabel('Project chat instructions').inputValue(),'');
    await page.getByLabel('New task').fill('Add a title');
    await button('Add').click();
    await page.getByRole('checkbox',{name:'Add a title'}).check();
    await page.locator('#tasks .done').waitFor();
    await button('Run').click();
    await page.getByText('Running · '+recipe.label).waitFor();
    await page.locator('#brief').fill('Draft still being edited');
    await finish('failed','AssertionError: title');
    await page.getByText('Failed · '+recipe.label).waitFor();
    assert.equal(await page.locator('#brief').inputValue(),'Draft still being edited');
    await page.getByText('Output',{exact:true}).click();
    await page.getByText('AssertionError: title').waitFor();
    await button('Save brief').click();
    await button('Save brief').waitFor({state:'hidden'});
    await button('Run').click();
    await button('Cancel check').click();
    await page.waitForFunction(()=>!document.getElementById('cancel').hidden);
    assert.equal(events.filter(e=>e.op==='cancel').at(-1).check,2);
    await finish('cancelled','Stopped');
    await page.getByText('Cancelled · '+recipe.label).waitFor();
    await button('Run').click();
    await page.getByText('Running · '+recipe.label).waitFor();
    await finish('passed','Ran 1 test');
    await page.reload();
    await page.getByText('Passed · '+recipe.label).waitFor();
    assert.equal(await page.locator('#brief').inputValue(),'Draft still being edited');
    assert(await page.getByRole('checkbox',{name:'Add a title'}).isChecked());
    await button('Open chat').click();
    assert.equal(events.filter(e=>e.op==='chat').at(-1).id,1);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    assert.deepEqual(errors,[]);
    console.log('Verified workspace creation, scoped instructions and undo, tasks, preserved draft, failing and passing checks, cancellation and linked chat at 360px.');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
