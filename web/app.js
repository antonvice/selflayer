const overlay = new URLSearchParams(location.search).has('island');
document.documentElement.classList.toggle('overlay', overlay);
if (overlay && window.__TAURI__ && /^Mac/.test(globalThis.navigator?.platform || '')) {
  document.documentElement.classList.add('camera-island');
}
document.documentElement.classList.toggle('hud-hidden', overlay && Boolean(window.__TAURI__));
document.getElementById('island').hidden = !overlay;
function setupSettingsTabs(cancelCapture) {
  if (overlay) return;
  const pages = ['guide','shortcuts','actions','preferences','connections'];
  function selectTab() {
    const requested = location.hash.slice(1);
    const panel = pages.includes(requested) ? requested : 'guide';
    if (panel !== 'shortcuts') cancelCapture?.();
    for (const name of pages) {
      document.getElementById(name+'-panel').hidden = name !== panel;
      document.getElementById(name+'-tab').setAttribute('aria-current', name === panel ? 'page' : 'false');
    }
    window.connections?.select(panel === 'connections');
    document.querySelector('.language-control').hidden = panel !== 'preferences';
  }

  const search = document.getElementById('guide-search');
  const browse = document.getElementById('guide-browse');
  const reader = document.getElementById('guide-reader');
  const guide = document.getElementById('guide-panel');
  const topics = [...document.querySelectorAll('[data-topic]')].map(card => ({
    card, article: document.getElementById('guide-article-'+card.dataset.topic),
    heading: document.getElementById('guide-title-'+card.dataset.topic),
  }));
  let activeTopic = null;
  let browseScroll = 0;
  for (const topic of topics) {
    topic.card.addEventListener('click', () => {
      activeTopic = topic;
      browseScroll = guide.scrollTop;
      browse.hidden = true;
      reader.hidden = false;
      topic.article.hidden = false;
      guide.scrollTop = 0;
      topic.heading.focus();
    });
  }
  function backToTopics() {
    if (!activeTopic) return;
    activeTopic.article.hidden = true;
    reader.hidden = true;
    browse.hidden = false;
    activeTopic.card.focus({preventScroll:true});
    guide.scrollTop = browseScroll;
    activeTopic = null;
  }
  document.getElementById('guide-back').addEventListener('click', backToTopics);
  guide.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !activeTopic) return;
    event.preventDefault();
    backToTopics();
  });
  search.addEventListener('input', () => {
    const words = search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    for (const {card,article} of topics) {
      const text = (card.textContent+' '+article.textContent).toLowerCase();
      card.hidden = !words.every(word => text.includes(word));
    }
    document.getElementById('guide-empty').hidden = topics.some(({card}) => !card.hidden);
    guide.scrollTop = 0;
  });

  window.addEventListener('hashchange', selectTab);
  selectTab();
}
let hudLayoutRevision = 0;
const renderHud = createHudRenderer(document, layout => {
  if (overlay && window.__TAURI__) window.__TAURI__.core.invoke('hud_layout', {...layout,revision:++hudLayoutRevision}).catch(() => {});
});
if (!window.__TAURI__) {
  setupSettingsTabs();
  document.getElementById('shortcut').disabled = true;
  document.getElementById('cleanup').disabled = true;
  document.getElementById('language').disabled = true;
  document.getElementById('message').dataset.phase = 'error';
  document.getElementById('status-message').textContent = 'Open Selflayer.app. This browser preview cannot record or paste.';
} else {
const { invoke } = window.__TAURI__.core;
const { listen } = window.__TAURI__.event;
if(!overlay)document.getElementById('guide-live-workflows').onclick=()=>invoke('launcher_open_widget',{id:'live-workflows'});
const $ = id => document.getElementById(id);
let current, capturing = false, endingCapture = false;
const combination = new Set();
setupSettingsTabs(() => finishCapture(false));
function render(state) {
  current = state;
  if (overlay) {
    renderHud(state);
    return;
  }
  $('language').value = state.settings.language || 'en_ru';
  const dictation = shortcutName(state.settings.shortcut);
  if (!capturing) $('shortcut').textContent = dictation;
  $('guide-dictation-key').textContent = dictation;
  const newChatKey = shortcutName(state.new_chat_shortcut);
  if ($('new-chat-key').textContent !== newChatKey) $('new-chat-key').textContent = newChatKey;
  const launcher = shortcutName(state.launcher_shortcut || 'cmd+space');
  $('launcher-key').textContent = launcher;
  $('guide-launcher-key').textContent = launcher;
  $('guide-home-key').textContent = launcher;
  $('profile-key').textContent = shortcutName(state.profile_shortcut || 'ctrl+alt+cmd+p');
  renderCaptureKeys(state.capture_shortcuts);
  $('cleanup').checked = state.settings.s1_cleanup;
  const busy = ['arming','recording','transcribing','cleaning','deciding','delivering'].includes(state.phase);
  $('shortcut').disabled = busy; $('cleanup').disabled = busy; $('language').disabled = busy;
  $('live-glass').checked = !state.settings.disable_live_glass;
  $('live-glass').disabled = busy || state.ambient;
  $('app-style').checked = !!state.settings.app_style;
  $('app-style').disabled = busy || state.ambient || !state.settings.s1_cleanup;
  $('autonomy').disabled = busy || state.live || state.ambient;
  for (const radio of $('autonomy').querySelectorAll('input')) radio.checked = radio.value === (state.settings.autonomy || 'read_only');
  const permissionsReady = state.accessible && state.microphone_allowed;
  if (state.ambient) $('shortcut').disabled = $('cleanup').disabled = $('language').disabled = true;
  $('message').dataset.phase = permissionsReady ? state.phase : 'error';
  $('status-message').textContent = !state.accessible ? 'Accessibility needed' : !state.microphone_allowed ? 'Microphone needed' : state.message;
  $('status-message').title = state.message;
  $('retry').hidden = state.phase !== 'error';
  $('permission').hidden = permissionsReady;
}
function error(e) { $('status-message').textContent = String(e); $('message').dataset.phase = 'error'; }
$('chrome-access').addEventListener('click',async()=>{
  const button=$('chrome-access'), status=$('tabs-status');
  button.disabled=true;status.hidden=false;status.textContent='Choose Allow if macOS asks to control Chrome.';
  try {
    await invoke('chrome_access');
    status.textContent='Chrome access ready. In Chrome, tap ⌥ + Right ⌘ and say “What can I click?”';
  } catch(e) {status.textContent=String(e);}
  finally {button.disabled=false;}
});
$('connect-tabs').addEventListener('click',async()=>{
  const button=$('connect-tabs'), status=$('tabs-status');
  button.disabled=true;status.hidden=false;status.textContent='Connecting…';
  try {
    await invoke('launcher_connect_browser');
    status.textContent='In chrome://extensions, enable Developer mode and load the selected folder. Then choose “Index this site” on a page.';
  } catch(e) {status.textContent=String(e);}
  finally {button.disabled=false;}
});
awaitlessInit().catch(error);
async function awaitlessInit() {
  let received = false;
  await listen(overlay ? 'hud-status' : 'settings-status', event => { received = true; render(event.payload); });
  if (overlay) {
    let visibilityChanged = false;
    await listen('hud-visibility', event => {
      visibilityChanged = true;
      document.documentElement.classList.toggle('hud-hidden', !event.payload);
    });
    document.addEventListener('visibilitychange', () => document.documentElement.classList.toggle('hud-hidden', document.hidden));
    const visible = await window.__TAURI__.window.getCurrentWindow().isVisible();
    if (!visibilityChanged) document.documentElement.classList.toggle('hud-hidden', !visible);
  }
  const initial = await invoke('status');
  if (!received) render(initial);
}
$('language').addEventListener('change', async () => {
  try { await invoke('save_settings', {settings: {...current.settings, language:$('language').value}}); }
  catch(e) { render(current); error(e); }
});
$('allow').onclick = () => invoke('permissions').catch(error);
$('retry').onclick = () => invoke('retry').catch(error);
for (const id of ['autonomy','app-style','live-glass']) $(id).addEventListener('change', async ({target}) => {
  const change = id === 'autonomy' ? {autonomy: target.value}
    : id === 'live-glass' ? {disable_live_glass: !target.checked} : {app_style: target.checked};
  try { await invoke('save_settings', {settings:{...current.settings,...change}}); }
  catch(e) { render(current); error(e); }
});
$('cleanup').addEventListener('change', async () => {
  try { await invoke('save_settings', {settings: {...current.settings, s1_cleanup: $('cleanup').checked}}); } catch(e) { render(current); error(e); }
});
$('shortcut').onclick = async () => {
  if (!current || endingCapture) return;
  if (capturing) return finishCapture(false);
  capturing = true;
  combination.clear();
  $('shortcut').focus();
  $('shortcut').classList.add('capturing');
  $('shortcut').textContent = 'Press keys…';
  try { await invoke('capture_shortcut', {active:true}); }
  catch(e) { capturing = false; $('shortcut').classList.remove('capturing'); render(current); error(e); }
};
async function finishCapture(save) {
  if (!capturing) return;
  capturing = false;
  endingCapture = true;
  $('shortcut').classList.remove('capturing');
  try { if (save && combination.size) await invoke('save_settings', {settings:{...current.settings,shortcut:[...combination].join('+')}}); }
  catch(e) { error(e); }
  finally {
    try { await invoke('capture_shortcut',{active:false}); } catch(e) { error(e); }
    endingCapture = false;
    $('shortcut').textContent = shortcutName(current.settings.shortcut);
  }
}
window.addEventListener('keydown', event => {
  if (!capturing) return;
  event.preventDefault();
  if (event.code === 'Escape') { finishCapture(false); return; }
  mergeHotkeyParts(combination, event);
  $('shortcut').textContent = shortcutName([...combination].join('+'));
});
window.addEventListener('keyup', event => { if (capturing) { event.preventDefault(); finishCapture(true); } });
window.addEventListener('blur', () => { if (capturing) finishCapture(false); });
$('shortcut').addEventListener('blur', () => finishCapture(false));

}

if (overlay && !window.__TAURI__) {
  const phase = new URLSearchParams(location.search).get('preview') || 'recording';
  const messages = {recording:'Listening…', arming:'Starting microphone…', loading:'Preparing speech model…', transcribing:'Transcribing…', cleaning:'Cleaning up…', deciding:'Choosing a Mac action…', delivering:'Delivering dictation…', success:'Pasted', idle:'Ready when you are', error:'Microphone disconnected. Check your input device.'};
  renderHud({phase, message:messages[phase], text:['success','cleaning','delivering'].includes(phase) ? 'A little less typing. A little more flow.' : '', seconds:7, level:.65, settings:{backend:'default'}});
}
