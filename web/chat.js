(async function() {
  const $ = id => document.getElementById(id), api = window.__TAURI__;
  if (!api) { $('notice').textContent = 'Open Selflayer.app'; for (const button of document.querySelectorAll('button')) button.disabled = true; return; }
  const {invoke} = api.core, {listen} = api.event;
  let active = null, capturing = false, attachment = null, config, ready = false, pendingCapture = false, pendingVoice = null;
  let session = null, conversation = null, turns = [], lookup = 0, pageRequest = 0;
  let stagedFiles = [], profiles = null;
  let inputsChanged = false, readingInputs = false;
  const copy = text => navigator.clipboard.writeText(text);
  function modelTooltip() {
    $('local').textContent = config.runtime === 'blazer' ? '● Blazer' : config.runtime === 'ollama' ? '● Ollama' : config.runtime === 'studio' ? '● Studio' : config.runtime === 'openrouter' ? '● OpenRouter' : config.runtime === 'gemini' ? '● Gemini' : '● Local';
    $('local').title = config.runtime === 'unsloth'
      ? 'Selflayer MLX · Qwen3.5 9B · 4-bit · stays warm until you switch engines or quit'
      : config.runtime === 'gguf' ? 'Selflayer llama.cpp · Qwen3.5 4B · Q4_K_M · local text and screenshots'
      : config.runtime === 'studio' ? `${config.model} · served by Unsloth Studio on this Mac`
      : config.runtime === 'openrouter' ? `${config.model} · submitted questions, screenshots and files are sent through OpenRouter · key stays private on this Mac`
      : config.runtime === 'gemini' ? `${config.model} · submitted questions, screenshots and files are sent to Google · key stays in Hermes`
      : `${config.model} · ${config.endpoint} · chat history saved on this Mac`;
    if(profiles?.active){$('local').dataset.profile=profiles.active;$('local').title+=' · '+profiles.active+' profile';}
  }
  async function readProfiles(result) {
    const next=result || await invoke('chat_profiles',{changeTo:null});
    if(!Array.isArray(next?.items))return;
    profiles=next;
    const options=next.items.map(name=>{const el=document.createElement('option');el.value=name;el.textContent=name;return el;});
    const add=document.createElement('option');add.value='';add.textContent='New profile…';
    $('profiles').replaceChildren(...options,add);$('profiles').value=next.active;
    $('undo-profile').hidden=!next.canUndo;$('add-profile').hidden=true;modelTooltip();
  }
  async function profileChange(action){
    try {
      const next=await invoke('chat_profiles',{changeTo:action});config=await invoke('chat_config');
      displayConfig();await readProfiles(next);$('profile-name').value='';notice();
    }catch(e){notice(String(e),true);}
  }
  $('profiles').onchange=e=>{
    if(!e.target.value){$('add-profile').hidden=false;$('profile-name').focus();return;}
    profileChange({op:'switch',name:e.target.value});
  };
  $('create-profile').onclick=()=>profileChange({op:'create',name:$('profile-name').value});
  $('undo-profile').onclick=()=>profileChange({op:'undo'});
  $('profile-name').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();$('create-profile').click();}};
  function notice(text = '', error = false) { $('notice').textContent = text; $('notice').classList.toggle('error', error); }
  function showFiles(files) {
    const changed=files.length!==stagedFiles.length || files.some((f,i)=>f.id!==stagedFiles[i].id || f.name!==stagedFiles[i].name || f.excerpt!==stagedFiles[i].excerpt);
    stagedFiles=files;
    $('file-chips').hidden=!files.length;
    if(!changed)return;
    $('file-chips').replaceChildren();
    for(const file of files){
      const button=document.createElement('button');
      button.type='button';button.textContent=file.name+(file.excerpt?' · excerpt':'')+' ×';
      button.title='Remove '+file.name+' from the next message to '+config.model;
      button.setAttribute('aria-label','Remove '+file.name);
      button.onclick=()=>invoke('chat_remove_file',{id:file.id,session}).then(consumeInputs).catch(e=>notice(String(e),true));
      $('file-chips').append(button);
    }
  }
  function phase(value) {
    if (!active) return;
    const labels={tabs:'Finding open tabs',loading:'Loading model',waiting:'Waiting for model',processing:active.messages.some(m=>m.image)?'Reading screenshot':'Preparing answer',streaming:'Streaming'};
    const label=labels[value] || 'Preparing answer';
    if($('notice').textContent!==label)notice(label);
  }
  function controls() {
    $('send').hidden = Boolean(active); $('stop').hidden = !active;
    $('capture').disabled = capturing;
    $('remove-voice-screenshot').disabled = capturing;
    $('settings-toggle').disabled = Boolean(active) || capturing;
  }
  function attach(image) {
    attachment = image;
    $('attachment').hidden = !image;
    if (image) {
      $('thumbnail').src = image.thumbnail; $('screenshot-preview').src = image.image;
      $('attachment-label').textContent = `Screenshot · ${image.width} × ${image.height}`;
    } else {
      $('thumbnail').removeAttribute('src'); $('screenshot-preview').removeAttribute('src');
    }
  }
  async function capture() {
    if (capturing) return;
    capturing = true; controls(); notice('Select a region…');
    try { await invoke('chat_capture'); }
    catch(e) { capturing = false; controls(); notice(String(e), true); }
  }
  function closeHistory() {
    ++lookup;
    $('history-panel').hidden = true;
    $('history-toggle').setAttribute('aria-expanded','false');
  }
  async function findChats() {
    const ticket = ++lookup, query = $('history-query').value.trim();
    try {
      const matches = await invoke('chat_search', {query,limit:30});
      if (ticket !== lookup) return;
      $('history-list').replaceChildren();
      $('history-empty').hidden = Boolean(matches.length);
      $('history-empty').textContent = query ? 'No matching chats' : 'No saved chats yet';
      for (const match of matches) {
        const row=document.createElement('div'), open=document.createElement('button'), remove=document.createElement('button');
        const title=document.createElement('strong'), preview=document.createElement('span');
        row.className='saved-chat'; open.className='resume'; remove.className='remove';
        title.textContent=match.title; preview.textContent=match.preview;
        open.title='Resume conversation'; open.append(title,preview);
        open.onclick=async () => {
          try { await invoke('chat_resume',{id:match.id}); closeHistory(); await consumeInputs(); }
          catch(e) { notice(String(e),true); }
        };
        remove.textContent='×'; remove.title='Delete this saved chat';
        remove.setAttribute('aria-label','Delete '+match.title);
        let confirm=false;
        remove.onclick=async () => {
          if (!confirm) {
            confirm=true; remove.textContent='Delete?'; remove.title='Confirm deletion of this chat and its screenshots';
            remove.setAttribute('aria-label',remove.title); return;
          }
          try { await invoke('chat_delete',{id:match.id}); await findChats(); await consumeInputs(); }
          catch(e) { notice(String(e),true); }
        };
        row.append(open,remove); $('history-list').append(row);
      }
    } catch(e) { if(ticket===lookup) notice(String(e),true); }
  }
  async function loadTurns(restore=false, older=false) {
    if (!conversation) return;
    const ticket=++pageRequest, id=conversation;
    const page=await invoke('chat_page',{id,before:older?turns[0]?.id:null});
    if(ticket!==pageRequest || id!==conversation) return;
    turns=older?[...page.turns,...turns]:page.turns;
    $('older-turns').hidden=!page.more;
    const last=turns.at(-1);
    $('transcript').hidden=!last;
    if($('transcript').open) {
      $('past-turns').replaceChildren();
      for(const turn of turns) {
        const group=document.createElement('section'), question=document.createElement('p'), answer=document.createElement('p');
        question.className='asked'; question.textContent=turn.question;
        question.title=turn.has_image?'Question with a screenshot':'Question';
        if(turn.files?.length)question.textContent+=' · '+turn.files.join(', ');
        group.append(question);
        if(turn!==last || !turn.answer) {
          answer.textContent=turn.answer || (turn.state==='error'?'Reply failed':'No completed reply');
          group.append(answer);
        }
        $('past-turns').append(group);
      }
    }
    if(restore && last && !active) {
      $('empty').hidden=true; $('response').hidden=false;
      $('response').title=last.question;
      chatView.render(document,$('response'),last.answer,copy);
      if(last.answer) $('question').placeholder='Ask a follow-up…';
      else { $('question').value=last.question; notice(last.state==='error'?'Previous reply failed':'Previous reply interrupted'); }
    }
  }
  $('history-toggle').onclick=() => {
    if(!$('history-panel').hidden) return closeHistory();
    $('history-panel').hidden=false; $('history-toggle').setAttribute('aria-expanded','true');
    $('history-query').focus(); return findChats();
  };
  $('history-query').oninput=findChats;
  $('transcript').ontoggle=()=>{ if($('transcript').open) return loadTurns().catch(e=>notice(String(e),true)); };
  $('older-turns').onclick=()=>loadTurns(false,true).catch(e=>notice(String(e),true));
  function resetConversation() {
    ++pageRequest; turns=[]; $('transcript').open=false; $('transcript').hidden=true; $('past-turns').replaceChildren();
    closeHistory();
    pendingCapture = false;
    pendingVoice = null;
    if (active) clearInterval(active.timer);
    active = null;
    $('elapsed').textContent = '';
    $('response').classList.remove('pending');
    $('response').removeAttribute('title');
    $('response').replaceChildren();
    $('response').hidden = true;
    $('empty').hidden = false;
    $('question').placeholder = 'Ask a question…';
    $('question').value = '';
    attach(null);
    showFiles([]);
    notice();
    $('chat-announcement').textContent = 'New chat';
  }
  async function consumeInputs() {
    if (!ready) return;
    inputsChanged = true;
    if (readingInputs) return;
    readingInputs = true;
    try {
      // Coalesce picker and voice events without reordering IPC results.
      while (inputsChanged) {
        inputsChanged = false;
        const update = await invoke('chat_take_inputs');
        if (update.session !== session) {
          session = update.session;
          resetConversation();
          conversation=update.conversation??null;
          if(conversation) {
            try { await loadTurns(true); } catch(e) { notice(String(e),true); }
          }
        } else {
          conversation=update.conversation??null;
          $('transcript').hidden=!conversation;
        }
        showFiles(update.files || []);
        const wasCapturing = capturing;
        capturing = update.capturing;
        $('voice-screenshot').hidden = !update.voice_screenshot_queued;
        controls();
        if (update.capture?.error) notice(update.capture.error, true);
        else if (update.capture?.image) { attach(update.capture.image); notice(); }
        else if (wasCapturing && !capturing && !active) notice();

        if (update.voice) { pendingVoice = update.voice; pendingCapture = false; }
        if (capturing) continue;
        if (pendingVoice) {
          if (active) stopActive();
          else flushVoice();
        } else if (update.capture?.image || pendingCapture) {
          pendingCapture = Boolean(active);
          if (active) stopActive();
          else $('composer').requestSubmit();
        }
      }
    } catch(e) { capturing = false; controls(); notice(String(e), true); }
    finally { readingInputs = false; }
  }
  function flushVoice() {
    if (!pendingVoice || active || capturing) return;
    const {text, screenshot, live_generation} = pendingVoice;
    pendingVoice = null;
    return submit(text, screenshot, true, live_generation);
  }
  function stopActive() {
    if (!active || active.stopRequested) return;
    active.stopRequested = true;
    invoke('chat_cancel', {id:active.id}).catch(e => notice(String(e), true));
  }
  async function clearVoiceScreenshot() {
    try {
      await invoke('chat_clear_voice_screenshot');
      await consumeInputs();
    } catch(e) { notice(String(e), true); }
  }
  let rendering = false;
  function scheduleRender() {
    if (rendering) return;
    rendering = true;
    setTimeout(() => {
      rendering = false; if (!active) return;
      const nearBottom = $('messages').scrollHeight - $('messages').scrollTop - $('messages').clientHeight < 80;
      chatView.render(document, $('response'), active.text, copy);
      if (nearBottom) $('messages').scrollTop = $('messages').scrollHeight;
    }, 60);
  }
  function finish(kind, error) {
    if (!active) return;
    const take = active; active = null;
    clearInterval(take.timer); $('elapsed').textContent='';
    $('response').classList.remove('pending');
    chatView.render(document, $('response'), take.text, copy);
    if (take.text && (kind === 'done' || kind === 'stopped')) {
      $('question').placeholder = 'Ask a follow-up…';
    }
    if (!pendingCapture && !pendingVoice && (kind === 'error' || (kind === 'stopped' && !take.text))) {
      if (!$('question').value.trim()) $('question').value = take.question;
      if (take.screenshot && !take.spoken) attach(take.screenshot);
    }
    notice(error || (kind === 'stopped' ? 'Stopped' : ''), Boolean(error));
    $('chat-announcement').textContent = kind === 'done' ? 'Reply ready' : kind === 'stopped' ? 'Reply stopped' : 'Reply failed';
    controls();
    if (pendingVoice) return flushVoice();
    if (pendingCapture && !capturing) { pendingCapture = false; $('composer').requestSubmit(); }
  }
  await listen('chat-stream', event => {
    const value = event.payload;
    if (!active || value.id !== active.id) return;
    if (value.kind === 'started') { if (active.stopRequested) invoke('chat_cancel', {id:active.id}).catch(e => notice(String(e), true)); }
    else if (value.kind === 'phase') phase(value.text);
    else if (value.kind === 'delta') { active.text += value.text; phase('streaming'); $('response').classList.remove('pending'); scheduleRender(); }
    else finish(value.kind, value.text);
  });
  await listen('chat-input-ready', consumeInputs);
  async function submit(question, screenshot, spoken = false, liveGeneration) {
    if (active || capturing) return;
    if (!chatView.context(question, screenshot?.image)) return;
    const messages = [{role:'user',content:chatView.context(question,screenshot?.image),...(screenshot?{image:screenshot.image}:{})}];
    $('empty').hidden = true; $('response').hidden = false; $('response').replaceChildren();
    $('response').classList.add('pending'); $('response').title = question.trim() || 'Screenshot';
    $('messages').scrollTop = 0;
    active = {id:crypto.randomUUID(), text:'', messages, question, screenshot, spoken, stopRequested:false};
    const clock=Date.now();
    active.timer=setInterval(()=>{$('elapsed').textContent=`${Math.floor((Date.now()-clock)/1000)}s`;},1000);
    const id = active.id;
    if ($('question').value===question) $('question').value = '';
    if (attachment===screenshot) attach(null);
    notice(); controls();
    phase('processing'); $('elapsed').textContent='0s';
    $('chat-announcement').textContent = 'Replying';
    try { await invoke('chat_send', {request:{id, messages}, session, ...(liveGeneration == null ? {} : {liveGeneration}), fileIds:stagedFiles.map(f=>f.id)}); }
    catch(e) { if (active?.id === id) finish('error', String(e)); }
  }
  $('composer').onsubmit = event => { event.preventDefault(); return submit($('question').value, attachment); };
  $('stop').onclick = stopActive;
  $('capture').onclick = capture;
  $('remove-attachment').onclick = () => attach(null);
  $('remove-voice-screenshot').onclick = clearVoiceScreenshot;
  $('clear').onclick = async () => {
    try {
      await invoke('chat_new_session');
      await consumeInputs();
      $('question').focus();
    } catch(e) { notice(String(e), true); }
  };
  $('hide').onclick = () => invoke('chat_hide').catch(e => notice(String(e), true));
  $('settings-toggle').onclick = () => { $('connection').hidden = !$('connection').hidden; $('settings-toggle').setAttribute('aria-expanded', String(!$('connection').hidden)); };
  $('dictation-settings').onclick = () => invoke('dictation_settings').catch(e => notice(String(e), true));
  $('open-models').onclick = () => invoke('models_open').catch(e=>notice(String(e),true));
  async function updateShortcutHelp() {
    const state = await invoke('status').catch(() => null);
    if (state) {
      $('help-dictation-key').textContent = `Hold ${shortcutName(state.settings.shortcut)}`;
      const newChatKey = shortcutName(state.new_chat_shortcut);
      $('help-new-chat-key').textContent = newChatKey;
      $('help-profile-key').textContent = shortcutName(state.profile_shortcut || 'ctrl+alt+cmd+p');
      $('clear').title = `New chat · ${newChatKey} · previous chats stay in History`;
      renderCaptureKeys(state.capture_shortcuts);
      const captureKey = shortcutName(state.capture_shortcuts.answer);
      $('capture-key-empty').textContent = captureKey;
      $('capture').title = `Capture and answer · ${captureKey}`;
    }
  }
  $('shortcut-help').ontoggle = () => { if ($('shortcut-help').open) return updateShortcutHelp(); };
  $('connection').onsubmit = async event => {
    event.preventDefault();
    try {
      const draft = {runtime:$('runtime').value, endpoint:$('endpoint').value.trim(), model:$('model').value.trim(), prompt:$('system-prompt').value};
      await invoke('chat_save_config', {config:draft,forProfile:profiles?.active || null}); config=draft;$('connection').hidden = true;
      if(profiles)await readProfiles();
      modelTooltip();
      $('settings-toggle').setAttribute('aria-expanded','false'); notice('Saved');
    } catch(e) { notice(String(e), true); }
  };
  $('question').addEventListener('keydown', event => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); $('composer').requestSubmit(); } });
  window.addEventListener('keydown', event => { if (event.key === 'Escape') { event.preventDefault(); $('hide').click(); } });
  $('drag-handle').addEventListener('mousedown', event => { if (event.button === 0) api.window.getCurrentWindow().startDragging().catch(e => notice(String(e), true)); });
  responseInput.track(document,window,invoke);
  config = await invoke('chat_config');
  $('runtime').value=config.runtime || 'studio';
  function runtime() {
    const engine=$('runtime').value;
    const managed=['unsloth','gguf'].includes(engine);
    const cloud=['gemini','openrouter'].includes($('runtime').value);
    const studio=$('runtime').value==='studio';
    if (cloud || studio) $('model').setAttribute('list', studio ? 'studio-models' : engine==='openrouter' ? 'router-models' : 'gemini-models');
    else $('model').removeAttribute('list');
    $('endpoint-row').hidden=managed || cloud || studio;
    $('endpoint').required=!managed && !cloud && !studio;
    $('model').readOnly=managed;
    if(managed)$('model').value=engine==='gguf'?'qwen3.5:4b':'mlx-community/Qwen3.5-9B-4bit';
    else if(studio && config.runtime!=='studio')$('model').value='unsloth/Qwen3.5-4B-GGUF';
    else if($('runtime').value==='gemini' && !$('model').value.startsWith('gemini-'))$('model').value='gemini-4-argon';
    else if($('runtime').value==='openrouter' && (!$('model').value.includes('/') || $('model').value.startsWith('mlx-community/')))$('model').value='moonshotai/kimi-k3.1-pro';
  }
  $('runtime').onchange=()=>{
    const next=$('runtime').value;
    const preset={blazer:['http://127.0.0.1:8080/v1','qwen3.5-4b'],ollama:['http://127.0.0.1:11434/v1','qwen3.5:4b']};
    if(next===config.runtime){$('endpoint').value=config.endpoint;$('model').value=config.model;}
    else if(preset[next])[$('endpoint').value,$('model').value]=preset[next];
    else if(next==='openai'){$('endpoint').value='';$('model').value='';}
    runtime();
  };
  function displayConfig() {
    $('runtime').value=config.runtime || 'studio'; $('endpoint').value=config.endpoint;
    $('model').value=config.model; $('system-prompt').value=config.prompt; modelTooltip(); runtime();
  }
  await listen('chat-config-changed',async()=>{config=await invoke('chat_config');displayConfig();await readProfiles();});
  displayConfig();
  readProfiles().catch(e=>{if(!$('connection').hidden)notice(String(e),true);});
  ready = true;
  updateShortcutHelp();
  await consumeInputs();
})().catch(error => { document.getElementById('notice').textContent = String(error); });
