const assert = require('node:assert/strict');
const {test} = require('node:test');
const {readFileSync} = require('node:fs');
const {setImmediate: nextTurn} = require('node:timers/promises');
const vm = require('node:vm');
const read = name => readFileSync(`${__dirname}/../web/${name}`, 'utf8');

async function openView(search = '', hash = '') {
  const html = read('index.html'), events = new Map(), calls = [], hud = [];
  function element() {
    return {dataset:{}, classList:{toggle(){}, add(){}, remove(){}}, focus(){},
      addEventListener(name, handler) { this['on'+name] = handler; },
      setAttribute(name, value) { this[name] = value; }};
  }
  const ids = new Map(Array.from(html.matchAll(/\bid="([^"]+)"/g), match => [match[1], element()]));
  const levels = Array.from(html.matchAll(/name="autonomy" value="([^"]+)"/g),m=>({value:m[1]}));
  ids.get('autonomy').querySelectorAll=()=>levels;
  const topics = Array.from(html.matchAll(/data-topic="([^"]+)"[\s\S]*?<strong>(.*?)<\/strong>/g), match=>
    Object.assign(element(),{dataset:{topic:match[1]},textContent:match[2]}));
  for (const match of html.matchAll(/<article id="(guide-article-[^"]+)"[\s\S]*?>([\s\S]*?)<\/article>/g)) {
    Object.assign(ids.get(match[1]),{hidden:true,textContent:match[2].replace(/<[^>]+>/g,'')});
  }
  const languageControl = element(), location = {search, hash};
  const get = id => ids.get(id);
  get('language').options = ['en_ru','en','ru'].map(value => ({value}));
  const initial = {phase:'idle', message:'Ready', accessible:true, microphone_allowed:true,
    settings:{backend:'default', action_model:'needle3', language:'ru', shortcut:'cmd_right'},
    new_chat_shortcut:'ctrl+alt+cmd+n', capture_shortcuts:{answer:'cmd+s'}};
  const api = {event:{listen:async (name, handler) => events.set(name, handler)},
    window:{getCurrentWindow:() => ({isVisible:async () => true})},
    core:{async invoke(name, args) { calls.push({name, args}); if (name === 'status') return initial; }}};
  const window = {...element(), __TAURI__:api};
  const context = vm.createContext({URLSearchParams, location, window,
    history:{replaceState(_state, _title, value) { location.hash = value; }},
    document:{...element(), documentElement:element(), getElementById:get,
      querySelectorAll:() => topics, querySelector:() => languageControl},
    createHudRenderer:() => state => hud.push(state)});
  vm.runInContext(read('keybind.js'), context);
  vm.runInContext(read('app.js'), context);
  await nextTurn();
  return {get, topics, location, window, events, calls, hud, initial};
}

test('Settings and pill subscribe to separate status streams and receive the initial state', async () => {
  const settings = await openView(), pill = await openView('?island');
  assert.equal(settings.events.has('hud-status'), false);
  assert.equal(pill.events.has('settings-status'), false);
  assert.equal(settings.get('status-message').textContent,'Ready');
  assert.deepEqual(pill.hud, [pill.initial]);
  settings.events.get('settings-status')({payload:{...settings.initial, microphone_allowed:false}});
  assert.equal(settings.get('permission').hidden, false);
  assert.equal(settings.get('status-message').textContent,'Microphone needed');
  pill.events.get('hud-status')({payload:{...pill.initial, text:'Latest draft'}});
  assert.equal(pill.hud.at(-1).text, 'Latest draft');
});

test('Chrome control consent is explicit and separate from site indexing', async () => {
  const {get, calls} = await openView('', '#preferences');
  assert.equal(calls.some(c => c.name === 'chrome_access'), false);
  await get('chrome-access').onclick();
  assert.equal(calls.at(-1).name, 'chrome_access');
  assert.match(get('tabs-status').textContent, /Chrome access ready/);
  assert.equal(get('chrome-access').disabled, false);
  assert.equal(calls.some(c => c.name === 'launcher_connect_browser'), false);
});

test('spoken help links select the right panel and release shortcut capture without saving', async () => {
  const {get, calls, location, window} = await openView('', '#actions');
  assert.equal(get('actions-panel').hidden, false);
  assert.equal(get('whistle-option'), undefined);
  location.hash = '#shortcuts';
  window.onhashchange();
  await get('shortcut').onclick();
  location.hash = '#actions';
  window.onhashchange();
  await nextTurn();
  assert.equal(get('actions-panel').hidden, false);
  assert.deepEqual(calls.filter(call => call.name === 'capture_shortcut').map(call => call.args.active), [true,false]);
  assert.equal(calls.some(call => call.name === 'save_settings'), false);
  assert.equal(get('shortcut').textContent, 'Right ⌘');
});

test('Guide opens by default, filters topics, and keeps live shortcuts in reach', async () => {
  const {get, topics, location, window, events, initial}=await openView();
  assert.equal(get('guide-panel').hidden,false);
  assert.equal(get('guide-tab')['aria-current'],'page');
  assert.equal(get('shortcuts-panel').hidden,true);
  const search=get('guide-search');
  search.value='clipboard retention';
  search.oninput();
  assert.equal(topics.filter(topic=>!topic.hidden).length,1);
  const card=topics.find(topic=>!topic.hidden);
  card.onclick();
  assert.equal(get('guide-reader').hidden,false);
  assert.equal(get('guide-article-saved').hidden,false);
  get('guide-back').onclick();
  assert.equal(get('guide-reader').hidden,true);
  search.value='missingtopic';
  search.oninput();
  assert.equal(get('guide-empty').hidden,false);
  search.value='';
  search.oninput();
  assert.equal(topics.filter(topic=>!topic.hidden).length,7);
  events.get('settings-status')({payload:{...initial,launcher_shortcut:'alt+cmd+space',settings:{...initial.settings,shortcut:'ctrl+alt+x'}}});
  assert.equal(get('guide-launcher-key').textContent,get('launcher-key').textContent);
  assert.equal(get('guide-dictation-key').textContent,get('shortcut').textContent);
  location.hash='#shortcuts';
  window.onhashchange();
  assert.equal(get('guide-panel').hidden,true);
  assert.equal(get('shortcuts-panel').hidden,false);
});

test('live glass defaults on and disabling it keeps the dictation settings', async () => {
  const {get,calls,initial,events}=await openView('', '#preferences');
  const toggle=get('live-glass');
  assert.equal(toggle.checked,true);
  toggle.checked=false;
  await toggle.onchange({target:toggle});
  const {settings}=calls.at(-1).args;
  assert.equal(settings.disable_live_glass,true);
  assert.equal(settings.shortcut,initial.settings.shortcut);
  events.get('settings-status')({payload:{...initial,settings}});
  assert.equal(toggle.checked,false);
});

test('Live permissions default to read only and lock during a session', async () => {
  const {get,events,calls,initial}=await openView('', '#preferences');
  const group=get('autonomy'), radios=group.querySelectorAll('input');
  assert.equal(radios.length,4);
  assert.equal(radios.find(x=>x.checked).value,'read_only');
  await group.onchange({target:radios[1]});
  assert.equal(calls.at(-1).args.settings.autonomy,'ask_changes');
  events.get('settings-status')({payload:{...initial,live:true,settings:{...initial.settings,autonomy:'ask_deletes'}}});
  assert.equal(group.disabled,true);
  assert.equal(radios.find(x=>x.checked).value,'ask_deletes');
});
