// Keep internal pipeline stages out of the compact dictation surface.
globalThis.hudState = state => {
  const phase = state.phase;
  const idle = ['arming', 'loading'].includes(phase) || phase === 'idle' && state.message !== 'Pasted';
  const omni = state.message?.startsWith('Live ·');
  const error = phase === 'error';
  const problem = error && omni ? state.message.replace(/^Live · /, 'Still listening · ') : state.message;
  const pasteNotice = phase === 'success' && ['Copied · press ⌘V to paste', 'Clipboard changed · check the field'].includes(state.message);
  const level = Number(state.level);
  return {
    mode:error ? 'error' : idle ? 'idle' : 'dictation',
    text:error || pasteNotice ? problem || 'Dictation failed. Try again.' : idle ? '' : state.text || 'Dictating…',
    draft:phase === 'recording' && Boolean(state.text),
    waiting:!['recording', 'success', 'idle', 'error'].includes(phase),
    review:!pasteNotice && ['transcribing', 'cleaning', 'deciding', 'delivering', 'success'].includes(phase),
    level:phase === 'recording' && Number.isFinite(level) ? Math.min(1, Math.max(0, level)) : 0,
    announcement:error || pasteNotice ? problem || 'Dictation failed. Try again.' : omni ? state.text : idle ? '' : phase === 'success' ? 'Dictation finished.' : phase === 'recording' ? 'Dictating.' : 'Finishing dictation.',
  };
};

// Split only the changed ending. A long correction still animates at most the
// latest twelve words; the rest stays ordinary text, not hundreds of layers.
globalThis.hudTextParts = (previous, text) => {
  let common = 0;
  while (common < previous.length && common < text.length && previous[common] === text[common]) common++;
  let start = text.length;
  for (let i = 0, end = start; i < 12; i++) {
    while (end && /\s/u.test(text[end - 1])) end--;
    if (end <= common) break;
    while (end && !/\s/u.test(text[end - 1])) end--;
    start = end;
  }
  return {prefix:text.slice(0, start), tail:text.slice(start).match(/\s+|\S+/gu) || []};
};

globalThis.createHudRenderer = (document, onLayout = () => {}) => {
  const $ = id => document.getElementById(id);
  let announcement = '';
  let transcriptText = null;
  let review = false, lastLayout = '';
  const setText = (id, value) => { if ($(id).textContent === value) return false; $(id).textContent = value; return true; };
  return state => {
    const view = hudState(state);
    $('island').dataset.state = view.mode;
    $('island').dataset.waiting = String(view.waiting);
    $('island').dataset.live = String(view.draft);
    const liveAnswer = state.message?.startsWith('Live ·') === true;
    $('island').dataset.listening = String(liveAnswer);
    $('island').dataset.review = String(view.review);
    $('island').style.setProperty('--level', view.level);
    // Text is present immediately; CSS decorates its arrival without holding
    // back words. Meter ticks neither rebuild these nodes nor measure layout.
    const changed = transcriptText !== view.text;
    const transcript = $('transcript');
    const previousScroll = changed && review ? transcript.scrollTop : 0;
    // Follow the last spoken line through final corrections unless the user scrolled up.
    const followEnd = view.review && !liveAnswer &&
      (!review || (changed && previousScroll + transcript.clientHeight >= transcript.scrollHeight - 1));
    if (changed) {
      const content = document.createElement('span');
      content.setAttribute('aria-hidden', 'true');
      const reveal = Boolean(state.text) && (view.draft || view.review);
      const {prefix, tail} = reveal ? hudTextParts(transcriptText || '', view.text) : {prefix:view.text, tail:[]};
      const children = [document.createTextNode(prefix)];
      let word = 0;
      for (const part of tail) {
        if (/^\s+$/u.test(part)) children.push(document.createTextNode(part));
        else {
          const node = document.createElement('span');
          node.className = view.review ? 'word-final' : 'word-new';
          node.textContent = part;
          node.style.setProperty('--word-delay', `${word++ * 12}ms`);
          children.push(node);
        }
      }
      content.replaceChildren(...children);
      $('transcript').replaceChildren(content);
      transcriptText = view.text;
    }
    if (changed || review !== view.review) {
      const fullHeight = view.mode === 'error' ? 0 : transcript.scrollHeight;
      transcript.dataset.paragraph = String(view.review && fullHeight > 54);
      // Four lines for dictation. Keep room for longer Selfie Live answers.
      const maxHeight = 34 + 18 * (liveAnswer ? 12 : 4);
      const height = view.review ? Math.min(maxHeight, Math.max(64, fullHeight + 34)) : 64;
      if (view.review) transcript.scrollTop = followEnd ? fullHeight : previousScroll;
      else transcript.scrollTop = view.mode === 'error' ? 0 : fullHeight;
      const regions = [];
      if (view.review && fullHeight > height - 34) {
        const rect = transcript.getBoundingClientRect();
        regions.push({x:rect.right - 12,y:rect.top,width:12,height:height - 34});
      }
      const layout = {height,regions};
      const key = JSON.stringify(layout);
      if (lastLayout !== key) { onLayout(layout); lastLayout = key; }
      review = view.review;
    }
    // Keep dictated content inside the protected view, not an OS tooltip window.
    $('transcript').title = view.mode === 'error' ? view.text : state.message?.startsWith('Live ·') ? 'Selfie Live · Local answer' : view.draft ? 'Live draft · finalized on release' : view.review ? 'Full transcript · scroll on the right edge' : '';
    $('transcript').setAttribute('aria-label', view.draft ? `Live draft; finalized on release. ${view.text}` : view.text || 'Dictation text');
    // Announce the listening/finishing boundary once, never individual words.
    if (announcement !== view.announcement) {
      $('hud-announcement').setAttribute('aria-live', view.mode === 'error' ? 'assertive' : 'polite');
      setText('hud-announcement', view.announcement);
      announcement = view.announcement;
    }
  };
};
