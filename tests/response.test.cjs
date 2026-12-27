const assert = require('node:assert/strict');
const {test} = require('node:test');
const {readFileSync} = require('node:fs');
const vm = require('node:vm');
const read = name => readFileSync(`${__dirname}/../web/${name}`, 'utf8');

function element(tag = 'div') {
  const classes = new Set();
  return {tag, children:[], value:'', hidden:false, scrollHeight:300, scrollTop:0, clientHeight:300, focusCalls:0,
    classList:{add:x=>classes.add(x), remove:x=>classes.delete(x), toggle:(x,on)=>on?classes.add(x):classes.delete(x)},
    append(...children) {this.children.push(...children);}, replaceChildren() {this.children=[];},
    replaceChild(child, was) {this.children.splice(this.children.indexOf(was),1,child);},
    removeChild(child) {this.children.splice(this.children.indexOf(child),1);},
    get lastElementChild() {return this.children.at(-1);},
    requestSubmit() {return this.onsubmit({preventDefault(){}});},
    setAttribute() {}, removeAttribute() {}, addEventListener() {}, focus() {this.focusCalls++;}};
}
async function responseApp(options = {}) {
  const elements = new Map(), listeners = new Map(), timers = [], intervals = [], calls = [];
  const image = {image:'data:image/jpeg;base64,image',thumbnail:'thumbnail',width:100,height:100};
  let pending = options.pending || null;
  let docs = options.files || [];
  let pendingVoice = options.pendingVoice ? {text:options.pendingVoice, screenshot:null} : null;
  let selecting = false, staged = false, sequence = 0, session = 0, conversation=options.selected??null;
  const get = id => {if (!elements.has(id)) elements.set(id, element()); return elements.get(id);};
  async function newChat() {
    ++session; conversation=null; docs=[];
    selecting=false; staged=false; pending=null; pendingVoice=null;
    await listeners.get('chat-input-ready')();
  }
  const context = vm.createContext({TextEncoder, crypto:{randomUUID:()=> `request-${++sequence}`},
    document:{getElementById:get,createElement:element}, navigator:{clipboard:{writeText:async()=>{}}},
    setTimeout:callback=>timers.push(callback),
    setInterval:callback=>{intervals.push(callback); return intervals.length;},
    clearInterval:id=>{intervals[id-1]=null;},
    window:{addEventListener(){},__TAURI__:{core:{invoke:async(command,args)=>{
      calls.push({command,args});
      if (command==='chat_config') return options.config || {runtime:'unsloth',endpoint:'http://127.0.0.1:11434/v1',model:'mlx-community/Qwen3.5-9B-4bit',prompt:'Be concise.'};
      if (command==='status') return options.status;
      if (command==='chat_take_inputs') {
        const update = {session, conversation, files:docs, capturing:selecting, capture:selecting ? null : pending, voice:selecting ? null : pendingVoice, voice_screenshot_queued:staged};
        if (!selecting) { pending=null; pendingVoice=null; }
        return update;
      }
      if (command==='chat_new_session') await newChat();
      if (command==='chat_remove_file') docs=docs.filter(f=>f.id!==args.id);
      if (command==='chat_page') return options.page?.(args) || {turns:[],more:false};
      if (command==='chat_search') return options.search?.(args.query) || [];
      if (command==='chat_resume') {conversation=args.id; ++session; await listeners.get('chat-input-ready')();}
      if (command==='chat_delete' && args.id===conversation) await newChat();
      if (command==='chat_clear_voice_screenshot') staged=false;
      if (command==='chat_capture') {
        selecting = Boolean(options.deferCapture);
        if (!selecting) pending=options.captureError ? {error:options.captureError} : {image};
        await listeners.get('chat-input-ready')();
      }
    }},event:{listen:async(name,callback)=>{
      listeners.set(name,callback);
      if(name==='chat-input-ready' && options.earlyReady)await callback();
    }}}}});
  vm.runInContext(read('chat-render.js'),context);
  vm.runInContext(read('chat-hit.js'),context);
  vm.runInContext(read('keybind.js'),context);
  await vm.runInContext(read('chat.js'),context);
  return {get,elements,listeners,timers,intervals,calls,newChat,stream:payload=>listeners.get('chat-stream')({payload}),
    deliver:async result=>{selecting=false; pending=result; await listeners.get('chat-input-ready')();},
    stage:async()=>{staged=true; await listeners.get('chat-input-ready')();},
    voice:async (text,screenshot=null,live_generation)=>{if (screenshot) staged=false; pendingVoice={text,screenshot,live_generation}; await listeners.get('chat-input-ready')();}};
}

test('only an explicit Live question carries the session to the chat completion handler', async () => {
  const app=await responseApp();
  await app.voice('Explain the result',null,42);
  assert.equal(app.calls.find(c=>c.command==='chat_send').args.liveGeneration,42);
  const ordinary=await responseApp();
  await ordinary.voice('Another question');
  assert.equal(ordinary.calls.find(c=>c.command==='chat_send').args.liveGeneration,undefined);
});

test('a spoken question submits text without a screenshot and preserves a typed draft', async () => {
  const app=await responseApp();
  app.get('question').value='Unsent draft';
  await app.voice('Как написать двоичный поиск?');
  const request=app.calls.find(c=>c.command==='chat_send').args.request;
  assert.deepEqual(JSON.parse(JSON.stringify(request.messages)),[{role:'user',content:'Как написать двоичный поиск?'}]);
  assert.equal(app.calls.some(c=>c.command==='chat_capture'),false);
  assert.equal(app.get('question').value,'Unsent draft');
  assert.equal([...app.elements.values()].reduce((n,e)=>n+e.focusCalls,0),0);
});

test('staging documents waits for a question and only sends chips still present', async () => {
  const app=await responseApp({files:[{id:7,name:'notes.md',excerpt:false},{id:8,name:'report.pdf',excerpt:true}]});
  assert.equal(app.get('file-chips').hidden,false);
  assert.equal(app.calls.some(c=>c.command==='chat_send'),false);
  assert.equal(app.get('file-chips').children.length,2);
  await app.get('file-chips').children[1].onclick();
  assert.equal(app.get('file-chips').children.length,1);
  await app.voice('Summarize my note.');
  const args=app.calls.find(c=>c.command==='chat_send').args;
  assert.deepEqual(Array.from(args.fileIds),[7]);
  assert.equal(args.request.messages[0].content,'Summarize my note.');
  await app.newChat();
  assert.equal(app.get('file-chips').hidden,true);
});

test('hiding chat preserves the native session and follow-ups send only the new question', async () => {
  const app=await responseApp();
  await app.get('capture').onclick();
  app.stream({id:'request-1',kind:'delta',text:'The code has an off-by-one bug.'});
  app.stream({id:'request-1',kind:'done'});
  await app.get('hide').onclick();
  await app.voice('Explain the fix');
  const calls=app.calls.filter(c=>c.command==='chat_send');
  assert.equal(calls[0].args.session,calls[1].args.session);
  assert.deepEqual(JSON.parse(JSON.stringify(calls[1].args.request.messages)),[{role:'user',content:'Explain the fix'}]);
  assert.equal(app.calls.filter(c=>c.command==='chat_capture').length,1);
});

test('new chat clears history, the draft, queued inputs, and the active reply', async () => {
  const app = await responseApp();
  const sends = () => app.calls.filter(c=>c.command==='chat_send').map(c=>c.args);
  await app.get('capture').onclick();
  app.stream({id:'request-1',kind:'delta',text:'Old screenshot answer'});
  app.stream({id:'request-1',kind:'done'});
  await app.voice('Old follow-up');
  await app.voice('Queued old follow-up');
  await app.stage();
  app.get('question').value = 'Old draft';

  await app.newChat();
  app.stream({id:'request-2',kind:'delta',text:'Late answer'});
  app.stream({id:'request-2',kind:'done'});
  assert.equal(sends().length,2);
  assert.equal(app.get('response').hidden,true);
  assert.equal(app.get('empty').hidden,false);
  assert.equal(app.get('voice-screenshot').hidden,true);
  assert.equal(app.get('question').value,'');
  assert.equal(app.get('question').focusCalls,0);
  assert.equal(app.intervals.every(timer=>timer===null),true);

  await app.voice('First question in the new chat');
  const [{session, request}] = sends().slice(2);
  assert.equal(session,1);
  assert.deepEqual(JSON.parse(JSON.stringify(request.messages)),[{role:'user',content:'First question in the new chat'}]);
  app.stream({id:request.id,kind:'delta',text:'New answer'});
  app.stream({id:request.id,kind:'done'});
  const image = {image:'data:image/jpeg;base64,new',thumbnail:'thumb',width:20,height:30};
  await app.deliver({image});
  const context = sends().at(-1).request.messages;
  assert.equal(sends().at(-1).session,1);
  assert.equal(context.length,1);
  assert.equal(context[0].image,image.image);
});

test('the New chat button shares the native reset and focuses the composer', async () => {
  const app = await responseApp();
  await app.stage();
  await app.get('clear').onclick();
  assert.equal(app.calls.filter(c=>c.command==='chat_new_session').length,1);
  assert.equal(app.get('voice-screenshot').hidden,true);
  assert.equal(app.get('question').focusCalls,1);
});

test('a voice question ready before the response initializes is consumed exactly once', async () => {
  const app=await responseApp({pendingVoice:'Explain binary search',earlyReady:true});
  await app.listeners.get('chat-input-ready')();
  const requests=app.calls.filter(c=>c.command==='chat_send');
  assert.equal(requests.length,1);
  assert.equal(requests[0].args.request.messages[0].content,'Explain binary search');
});

test('a queued screenshot waits for a voice question and stays separate from typed drafts', async () => {
  const app=await responseApp();
  const sends=()=>app.calls.filter(c=>c.command==='chat_send').map(c=>c.args.request);
  const screenshot={image:'data:image/jpeg;base64,queued',thumbnail:'thumb',width:20,height:20};
  await app.stage();
  assert.equal(sends().length,0);
  assert.equal(app.get('voice-screenshot').hidden,false);
  app.get('question').value='Typed question';
  await app.get('composer').requestSubmit();
  assert.equal('image' in sends()[0].messages.at(-1),false);
  assert.equal(app.get('voice-screenshot').hidden,false);
  app.stream({id:'request-1',kind:'done'});

  app.get('question').value='Unsent draft';
  await app.voice('Explain this code',screenshot);
  assert.equal(sends()[1].messages.at(-1).content,'Explain this code');
  assert.equal(sends()[1].messages.at(-1).image,screenshot.image);
  assert.equal(app.get('question').value,'Unsent draft');
  assert.equal(app.get('voice-screenshot').hidden,true);
  app.stream({id:'request-2',kind:'error',text:'Model unavailable'});
  await app.get('composer').requestSubmit();
  assert.equal('image' in sends()[2].messages.at(-1),false,'failed voice capture cannot become a typed attachment');
});

test('queuing a voice screenshot leaves an active reply running and allows removal', async () => {
  const app=await responseApp();
  app.get('question').value='Current question';
  await app.get('composer').requestSubmit();
  await app.stage();
  assert.equal(app.calls.filter(c=>c.command==='chat_cancel').length,0);
  await app.get('remove-voice-screenshot').onclick();
  assert.equal(app.get('voice-screenshot').hidden,true);
  assert.equal(app.calls.filter(c=>c.command==='chat_clear_voice_screenshot').length,1);
});

test('newer voice questions cancel a streaming answer and only the latest queued question is sent', async () => {
  const app=await responseApp();
  app.get('question').value='Old question'; await app.get('composer').requestSubmit();
  app.stream({id:'request-1',kind:'delta',text:'Partial answer'});
  await app.voice('Superseded question');
  await app.voice('Latest question');
  assert.equal(app.calls.filter(c=>c.command==='chat_send').length,1);
  assert.equal(app.calls.some(c=>c.command==='chat_cancel' && c.args.id==='request-1'),true);
  app.stream({id:'request-1',kind:'stopped'});
  const requests=app.calls.filter(c=>c.command==='chat_send');
  assert.equal(requests.length,2);
  assert.equal(requests[1].args.request.messages.at(-1).content,'Latest question');
});

test('voice queued during a region selection sends text while leaving the selected image unsent', async () => {
  const app=await responseApp({deferCapture:true});
  await app.get('capture').onclick();
  await app.voice('A question without this image');
  assert.equal(app.calls.filter(c=>c.command==='chat_send').length,0);
  await app.deliver({image:{image:'data:image/jpeg;base64,pending',thumbnail:'thumb',width:20,height:20}});
  const requests=app.calls.filter(c=>c.command==='chat_send');
  assert.equal(requests.length,1);
  assert.equal('image' in requests[0].args.request.messages.at(-1),false);
  assert.equal(app.get('attachment').hidden,false);
});

test('Gemini clearly identifies cloud use and hidden endpoint fields cannot block saving', async () => {
  const app = await responseApp({config:{runtime:'gemini',endpoint:'http://127.0.0.1:11434/v1',model:'gemini-4-argon',prompt:'Be concise.'}});
  assert.equal(app.get('local').textContent,'● Gemini');
  assert.match(app.get('local').title,/sent to Google/);
  assert.equal(app.get('endpoint-row').hidden,true);
  assert.equal(app.get('endpoint').required,false);
  assert.equal(app.get('model').readOnly,false);
  await app.get('connection').onsubmit({preventDefault(){}});
  const saved=app.calls.find(call=>call.command==='chat_save_config').args.config;
  assert.equal(saved.model,'gemini-4-argon');
  assert.equal(saved.runtime,'gemini');
  assert.equal('api_key' in saved,false);
});

test('OpenRouter uses the selected screenshot model and never exposes the private key to the form', async () => {
  const app=await responseApp({config:{runtime:'openrouter',endpoint:'http://127.0.0.1:11434/v1',model:'moonshotai/kimi-k3.1-pro',prompt:'Be concise.'}});
  assert.equal(app.get('local').textContent,'● OpenRouter');
  assert.match(app.get('local').title,/sent through OpenRouter/);
  assert.equal(app.get('endpoint').required,false);
  await app.get('connection').onsubmit({preventDefault(){}});
  const saved=app.calls.find(call=>call.command==='chat_save_config').args.config;
  assert.equal(saved.model,'moonshotai/kimi-k3.1-pro');
  assert.deepEqual(Object.keys(saved).sort(),['endpoint','model','prompt','runtime']);
});

test('inactive responses stream before completion and never focus the input on capture or completion', async () => {
  const app = await responseApp();
  await app.get('capture').onclick();
  const send = app.calls.find(call=>call.command==='chat_send');
  assert.equal(send.args.request.messages[0].image,'data:image/jpeg;base64,image','capture must send automatically');
  assert.match(send.args.request.messages[0].content,/Explain this screenshot/);
  app.stream({id:'request-1',kind:'delta',text:'Partial answer'});
  assert.equal(app.timers.length,1,'a background timer renders without requestAnimationFrame');
  app.timers.shift()();
  assert.equal(app.get('response').children[0].textContent,'Partial answer');
  assert.equal(app.get('send').hidden,true,'reply is still in progress');
  app.stream({id:'request-1',kind:'done',text:''});
  assert.equal(app.get('response').children[0].textContent,'Partial answer');
  assert.equal(app.get('send').hidden,false);
  assert.equal([...app.elements.values()].reduce((n,e)=>n+e.focusCalls,0),0);
  assert.equal(app.calls.some(call=>/focus|show|open/.test(call.command)),false);
});

test('warm-up progress appears before text and the timer stops on completion', async () => {
  const app=await responseApp();
  app.get('question').value='Explain';
  await app.get('composer').requestSubmit();
  app.stream({id:'request-1',kind:'phase',text:'loading'});
  assert.equal(app.get('notice').textContent,'Loading model');
  assert.equal(app.get('elapsed').textContent,'0s');
  app.stream({id:'request-1',kind:'phase',text:'waiting'});
  assert.equal(app.get('notice').textContent,'Waiting for model');
  app.stream({id:'request-1',kind:'delta',text:'Ready'});
  assert.equal(app.get('notice').textContent,'Streaming');
  app.stream({id:'request-1',kind:'done'});
  assert.equal(app.get('elapsed').textContent,'');
  assert.equal(app.intervals.filter(Boolean).length,0);
});

test('click-through regions contain controls only and clip scrolled code buttons', () => {
  const context=vm.createContext({});
  vm.runInContext(read('chat-hit.js'),context);
  const control=(rect,clip)=>({getClientRects:()=>[rect],getBoundingClientRect:()=>rect,closest:()=>clip?{getBoundingClientRect:()=>clip}:null});
  const controls=[control({left:10,top:410,right:800,bottom:445}),
    control({left:100,top:20,right:140,bottom:45},{left:0,top:33,right:840,bottom:390}),
    {getClientRects:()=>[]}];
  const result=context.responseInput.regions({getElementById:()=>null,querySelectorAll:selector=>{
    assert.equal(selector,'button,input,textarea,select,summary'); return controls;
  }},840,480);
  assert.deepEqual(JSON.parse(JSON.stringify(result)),[
    {x:10,y:410,width:790,height:35},{x:100,y:33,width:40,height:12},
  ]);
});

test('the scrollbar accepts wheel input only when the answer overflows', () => {
  const context=vm.createContext({});
  vm.runInContext(read('chat-hit.js'),context);
  const pane={scrollHeight:900,clientHeight:360,getClientRects:()=>[1],getBoundingClientRect:()=>({left:1,top:34,right:839,bottom:394})};
  const document={querySelectorAll:()=>[],getElementById:id=>id==='messages'?pane:null};
  const controls=()=>JSON.parse(JSON.stringify(context.responseInput.regions(document,840,480)));
  assert.deepEqual(controls(),[{x:823,y:34,width:16,height:360}]);
  pane.scrollHeight=pane.clientHeight;
  assert.deepEqual(controls(),[],'an empty reply must not block clicks at its right edge');
  pane.scrollHeight=900; pane.getClientRects=()=>[];
  assert.deepEqual(controls(),[],'a hidden pane must not intercept input');
});

test('a screenshot completed before the frontend is ready is recovered and submitted exactly once', async () => {
  const image={image:'data:image/jpeg;base64,early',thumbnail:'thumb',width:120,height:90};
  const app=await responseApp({pending:{image},earlyReady:true});
  await app.listeners.get('chat-input-ready')();
  const sends=app.calls.filter(call=>call.command==='chat_send');
  assert.equal(sends.length,1);
  assert.equal(sends[0].args.request.messages[0].image,image.image);
  assert.equal(app.get('question').focusCalls,0);
});

test('a screenshot arriving during a reply cancels it and submits the new image without stale text', async () => {
  const app=await responseApp();
  app.get('question').value='Old question';
  await app.get('composer').onsubmit({preventDefault(){}});
  await app.deliver({image:{image:'data:image/jpeg;base64,new',thumbnail:'thumb',width:20,height:30}});
  assert.equal(app.calls.filter(call=>call.command==='chat_cancel').length,1);
  app.stream({id:'request-1',kind:'stopped'});
  const sends=app.calls.filter(call=>call.command==='chat_send');
  assert.equal(sends.length,2);
  assert.equal(sends[1].args.request.id,'request-2');
  assert.equal(sends[1].args.request.messages.at(-1).image,'data:image/jpeg;base64,new');
  assert.match(sends[1].args.request.messages.at(-1).content,/Explain this screenshot/);
});

test('picker failure is visible and a later screenshot can still start an answer', async () => {
  const app=await responseApp({captureError:'Screen capture failed'});
  await app.get('capture').onclick();
  assert.equal(app.get('notice').textContent,'Screen capture failed');
  assert.equal(app.get('capture').disabled,false);
  assert.equal(app.calls.some(call=>call.command==='chat_send'),false);
  await app.deliver({image:{image:'data:image/jpeg;base64,retry',thumbnail:'thumb',width:20,height:30}});
  assert.equal(app.calls.filter(call=>call.command==='chat_send').length,1);
});

test('late stream events cannot replace a newer response and Stop reaches the active request', async () => {
  const app = await responseApp();
  app.get('question').value='Hello';
  await app.get('composer').onsubmit({preventDefault(){}});
  app.get('stop').onclick();
  app.stream({id:'request-1',kind:'started'});
  app.stream({id:'old-request',kind:'delta',text:'Stale'});
  app.stream({id:'request-1',kind:'delta',text:'Current'});
  app.stream({id:'old-request',kind:'done'});
  app.stream({id:'request-1',kind:'stopped'});
  assert.equal(app.get('response').children[0].textContent,'Current');
  assert.equal(app.calls.filter(call=>call.command==='chat_cancel').length,2,'Stop before the backend started is retried');
  assert.equal(app.get('question').focusCalls,0);
});

test('C++ and Python code highlight locally while escaped HTML stays inert', () => {
  const context=vm.createContext({});
  vm.runInContext(read('vendor/prism.js'),context);
  vm.runInContext(read('chat-render.js'),context);
  const target=element();
  context.chatView.render({createElement:element},target,'```c++\nint main() { return 0; }\n```\n```python\nprint("<img onerror=evil()>")\n```',()=>{});
  const cpp=target.children[0].children[1].children[0].innerHTML;
  const python=target.children[2].children[1].children[0].innerHTML;
  assert.match(cpp,/token keyword/);
  assert.match(python,/token string/);
  assert.match(python,/&lt;img/);
  assert.doesNotMatch(python,/<img/);
});

test('streaming keeps completed code, Copy feedback and changed fenced blocks in sync', async () => {
  let highlights = 0, copied;
  const context = vm.createContext({Prism:{languages:{python:{}}, highlight:source=>{highlights++; return source;}}});
  vm.runInContext(read('chat-render.js'), context);
  const target = element();
  const render = value => context.chatView.render({createElement:element}, target, value, source=>{copied = source;});
  const fence = '```py\nreturn 0\n```';
  render(fence);
  const block = target.children[0], button = block.children[0].children[1];
  await button.onclick();
  for (let n=1; n<=100; n++) render(fence + '\n' + 'x'.repeat(n));
  assert.equal(highlights,1);
  assert.equal(target.children[0],block);
  assert.equal(button.textContent,'Copied');
  render('```py\nreturn 1');
  assert.equal(highlights,2);
  assert.equal(target.children.length,1);
  assert.equal(button.textContent,'Copy');
  await button.onclick();
  assert.equal(copied,'return 1');
  render('plain');
  assert.equal(target.children[0].textContent,'plain');
  render('');
  assert.equal(target.children.length,0);
});

test('saved chats reopen inside the response, restore earlier text and require a second click to delete', async()=>{
  const stored={id:42,title:'Build question',preview:'LIME-742',updated:1};
  const app=await responseApp({search:()=>[stored],page:()=>({more:false,turns:[
    {id:1,question:'Read the tag',answer:'LIME-742',state:'done',has_image:true},
    {id:2,question:'Is that correct?',answer:'Yes.',state:'done',has_image:false},
  ]})});
  await app.get('history-toggle').onclick();
  const row=app.get('history-list').children[0];
  await row.children[0].onclick();
  assert.equal(app.get('response').children[0].textContent,'Yes.');
  assert.equal(app.get('question').placeholder,'Ask a follow-up…');
  assert.equal(app.get('question').focusCalls,0,'resuming a conversation must not seize focus');
  app.get('transcript').open=true;
  await app.get('transcript').ontoggle();
  assert.equal(app.get('past-turns').children[0].children[1].textContent,'LIME-742');
  await app.get('history-toggle').onclick();
  const remove=app.get('history-list').children[0].children[1];
  await remove.onclick();
  assert.equal(app.calls.filter(c=>c.command==='chat_delete').length,0);
  await remove.onclick();
  assert.equal(app.calls.filter(c=>c.command==='chat_delete').length,1);
  assert.equal(app.get('response').hidden,true);
});

test('a restored interrupted question stays editable and is never resubmitted automatically',async()=>{
  const app=await responseApp({selected:8,page:()=>({more:false,turns:[{id:1,question:'Pending question',answer:'',state:'interrupted'}]})});
  assert.equal(app.get('question').value,'Pending question');
  assert.equal(app.calls.filter(c=>c.command==='chat_send').length,0);
  assert.match(app.get('notice').textContent,/interrupted/);
});
