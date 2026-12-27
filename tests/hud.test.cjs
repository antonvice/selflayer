const assert = require('node:assert/strict');
const {test} = require('node:test');
require('../web/hud.js');
const state = (phase, extra = {}) => ({phase, message:'Internal pipeline detail', text:'', level:.4, settings:{backend:'default'}, ...extra});
function hudDocument() {
  const nodes = new Map(), stats = {measurements:0, tags:[]};
  const element = () => ({dataset:{}, style:{setProperty(name,value){ this[name]=value; }}, writes:0, childNodes:[], value:'',
    set textContent(value) { this.value=value; this.childNodes=[]; this.writes++; },
    get textContent() { return this.childNodes.length ? this.childNodes.map(n=>n.textContent).join('') : this.value; },
    get scrollHeight() { stats.measurements++; return this.textContent.length; },
    getBoundingClientRect() { return {left:65,right:278,top:15,width:213,height:30}; },
    getAttribute(name) { return this[name]; },
    setAttribute(name,value) { this[name]=value; },
    replaceChildren(...children) { this.childNodes=children; this.value=''; this.writes++; },
  });
  return {nodes,stats,document:{
    createElement(tag) { stats.tags.push(tag); return element(); },
    createTextNode(text) { return {textContent:text}; },
    getElementById(id) { if (!nodes.has(id)) nodes.set(id,element()); return nodes.get(id); },
  }};
}

test('one quiet waveform and caption cover the entire dictation pipeline', () => {
  for (const phase of ['recording','transcribing','cleaning','deciding','delivering','success']) {
    const view = hudState(state(phase));
    assert.equal(view.mode, 'dictation');
    assert.equal(view.text, 'Dictating…');
    assert.ok(!view.text.includes('Internal'));
  }
});
test('the pill stays silent and hidden until the recorder has retained audio frames', () => {
  for (const phase of ['arming','loading']) {
    const view=hudState(state(phase));
    assert.equal(view.mode,'idle');
    assert.equal(view.text,'');
    assert.equal(view.announcement,'');
  }
  assert.equal(hudState(state('recording')).mode,'dictation');
  assert.equal(hudState(state('recording')).announcement,'Dictating.');
});
test('draft and final words retain the same surface across release and delivery', () => {
  for (const phase of ['recording','transcribing','cleaning','delivering','success']) {
    assert.equal(hudState(state(phase, {text:'Привет, hello'})).text, 'Привет, hello');
  }
  assert.equal(hudState(state('recording', {text:'Hello'})).draft, true);
  assert.equal(hudState(state('delivering', {text:'Hello'})).draft, false);
});
test('waveform uses actual audio levels and waits quietly outside capture', () => {
  for (const [input, output] of [[NaN,0], [Infinity,0], [-.2,0], [5,1], [.5,.5]]) {
    assert.equal(hudState(state('recording', {level:input})).level, output);
  }
  assert.equal(hudState(state('delivering', {level:1})).level, 0);
  assert.equal(hudState(state('recording')).waiting, false);
  assert.equal(hudState(state('transcribing')).waiting, true);
});
test('real errors remain visible, and idle feedback stays out of the way', () => {
  assert.equal(hudState(state('error', {message:'Microphone disconnected', text:'old draft'})).text, 'Microphone disconnected');
  assert.equal(hudState(state('idle', {message:'No speech detected'})).mode, 'idle');
  assert.equal(hudState(state('idle', {message:'Pasted'})).mode, 'dictation');
  assert.equal(hudState(state('recording', {settings:{backend:'cactus'}})).mode, 'dictation');
});
test('a clipboard fallback is visible and spoken when the focused view did not take the paste', () => {
  for (const message of ['Copied · press ⌘V to paste', 'Clipboard changed · check the field']) {
    const view = hudState(state('success', {message, text:'Long dictation'}));
    assert.equal(view.text, message);
    assert.equal(view.announcement, message);
    assert.equal(view.review, false);
  }
});
test('plain text and VoiceOver stay stable through drafts and internal stages', () => {
  const {document,nodes}=hudDocument();
  const render = createHudRenderer(document);
  render(state('arming'));
  render(state('recording'));
  const announcements = nodes.get('hud-announcement').writes;
  for (const phase of ['recording','transcribing','cleaning','deciding','delivering']) {
    render(state(phase, {text:'<script>plain text</script>'}));
  }
  assert.equal(nodes.get('hud-announcement').writes, announcements + 1);
  assert.equal(nodes.get('transcript').textContent, '<script>plain text</script>');
  render(state('error', {message:'Microphone disconnected'}));
  assert.equal(nodes.get('hud-announcement')['aria-live'], 'assertive');
  assert.equal(nodes.get('hud-announcement').writes, announcements + 2);
});

test('long dictation follows its newest lines without remeasuring on meter ticks', () => {
  const {document,nodes,stats}=hudDocument();
  const render = createHudRenderer(document);
  const text = 'First words. '.repeat(80) + 'Последние слова. Final words.';
  render(state('recording', {text}));
  const transcript = nodes.get('transcript');
  assert.equal(transcript.textContent, text);
  assert.equal(transcript.scrollTop, text.length);
  assert.ok(transcript['aria-label'].endsWith('Final words.'));
  assert.equal(transcript.title,'Live draft · finalized on release');
  for (const phase of ['recording','transcribing','delivering']) render(state(phase, {text, level:.8}));
  assert.equal(stats.measurements, 2);
  render(state('recording', {text:text + ' Next words.'}));
  assert.equal(transcript.scrollTop, text.length + 12);
  assert.equal(stats.measurements, 3);
  render(state('error', {message:'Microphone failed. '.repeat(20)}));
  assert.equal(transcript.scrollTop, 0);
});

test('only the changed ending animates, including partial words and Unicode', () => {
  assert.deepEqual(hudTextParts('Hello wor','Hello world. Привет 👩🏽‍💻'), {
    prefix:'Hello ',tail:['world.',' ','Привет',' ','👩🏽‍💻'],
  });
  for (const [before,after] of [['abc','ab'],['',''],['👩','👩🏽‍💻'],['Hello','Hello\nмир\u00a0👩🏽‍💻']]) {
    const parts=hudTextParts(before,after);
    assert.equal(parts.prefix+parts.tail.join(''),after);
  }
  const text='words '.repeat(1000)+'Последние слова.';
  const parts=hudTextParts('totally different',text);
  assert.equal(parts.tail.filter(x=>/\S/u.test(x)).length,12);
  assert.equal(parts.prefix+parts.tail.join(''),text);
});
test('word arrivals keep text immediate and safe, then settle without replaying on release', () => {
  const {document,nodes,stats}=hudDocument();
  const render=createHudRenderer(document);
  render(state('recording',{text:'Hello world'}));
  render(state('recording',{text:'Hello world, привет <img onerror=bad()>'}));
  const transcript=nodes.get('transcript'), content=transcript.childNodes[0];
  const animated=content.childNodes.filter(n=>n.className==='word-new');
  assert.equal(content.childNodes[0].textContent,'Hello ');
  assert.deepEqual(animated.map(n=>n.textContent),['world,','привет','<img','onerror=bad()>']);
  assert.equal(animated[3].style['--word-delay'],'36ms');
  assert.equal(transcript.textContent,'Hello world, привет <img onerror=bad()>');
  assert.ok(transcript['aria-label'].endsWith(transcript.textContent));
  assert.equal(content['aria-hidden'],'true');
  assert.ok(stats.tags.every(tag=>tag==='span'));
  const writes=transcript.writes, measurements=stats.measurements;
  render(state('recording',{text:transcript.textContent,level:.9}));
  render(state('transcribing',{text:transcript.textContent}));
  assert.equal(nodes.get('island').dataset.live,'false');
  assert.equal(transcript.childNodes[0],content);
  assert.equal(transcript.writes,writes);
  assert.equal(stats.measurements,measurements+1); // one expansion measurement
  render(state('error',{message:'Microphone disconnected'}));
  assert.equal(transcript.textContent,'Microphone disconnected');
  assert.equal(transcript.childNodes[0].childNodes.length,1);
});

test('release follows the latest four lines and respects scrolling back during corrections', () => {
  const {document,nodes}=hudDocument(), layouts=[];
  const render=createHudRenderer(document,layout=>layouts.push(layout));
  const text='First words. '.repeat(50)+'Last words.';
  render(state('recording',{text}));
  const transcript=nodes.get('transcript');
  assert.equal(transcript.scrollTop,text.length);
  render(state('transcribing',{text}));
  assert.equal(nodes.get('island').dataset.review,'true');
  assert.equal(nodes.get('island').dataset.waiting,'true');
  assert.equal(transcript.scrollTop,text.length);
  assert.equal(transcript.dataset.paragraph,'true');
  assert.deepEqual(layouts.at(-1),{height:106,regions:[{x:266,y:15,width:12,height:72}]});
  transcript.clientHeight=72;
  transcript.scrollTop=text.length-72;
  render(state('cleaning',{text:text+' End.'}));
  assert.equal(transcript.scrollTop,text.length+5);
  transcript.scrollTop=90;
  render(state('delivering',{text:text+' Final correction.'}));
  assert.equal(transcript.scrollTop,90);
  render(state('success',{text:transcript.textContent}));
  assert.equal(nodes.get('island').dataset.waiting,'false');
  assert.equal(nodes.get('island').dataset.review,'true');
  render(state('arming'));
  assert.equal(nodes.get('island').dataset.review,'false');
  assert.equal(transcript.dataset.paragraph,'false');
  assert.deepEqual(layouts.at(-1),{height:64,regions:[]});
});

test('long Live answers still start at the top and keep their reading space', () => {
  const {document,nodes}=hudDocument(), layouts=[];
  createHudRenderer(document,layout=>layouts.push(layout))(state('success',{message:'Live · Answer',text:'Answer '.repeat(80)}));
  assert.equal(nodes.get('transcript').scrollTop,0);
  assert.equal(layouts.at(-1).height,250);
});

test('final corrections fade only the revised words and a later status never replays them', () => {
  const {document,nodes}=hudDocument(), render=createHudRenderer(document);
  render(state('recording',{text:'Open проект тест'}));
  render(state('transcribing',{text:'Open проект Тест сегодня.'}));
  const transcript=nodes.get('transcript'), content=transcript.childNodes[0];
  assert.equal(content.childNodes[0].textContent,'Open проект ');
  assert.deepEqual(content.childNodes.filter(n=>n.className==='word-final').map(n=>n.textContent),['Тест','сегодня.']);
  render(state('success',{text:'Open проект Тест сегодня.'}));
  assert.equal(transcript.childNodes[0],content);
  const long='Привет '.repeat(800)+'👩🏽‍💻';
  render(state('transcribing',{text:long}));
  assert.equal(transcript.textContent,long);
  assert.equal(transcript.childNodes[0].childNodes.filter(n=>n.className==='word-final').length,12);
});

test('Live distinguishes a failed turn from an interrupted session', () => {
  for (const [message, expected] of [['Live · Qwen unavailable', 'Still listening · Qwen unavailable'], ['Live stopped · Microphone disconnected', 'Live stopped · Microphone disconnected']]) {
    const {document,nodes} = hudDocument();
    globalThis.createHudRenderer(document)(state('error',{message,text:'old text'}));
    assert.equal(nodes.get('transcript').textContent,expected);
    assert.equal(nodes.get('hud-announcement').textContent,expected);
  }
});

test('Live answers stay plain text and are announced as answers', () => {
  const {document,nodes}=hudDocument();
  const render=globalThis.createHudRenderer(document);
  const text='Слева синий квадрат. <button>Scroll down</button>';
  render(state('success',{message:'Live · Omni',text}));
  assert.equal(nodes.get('transcript').textContent,text);
  assert.equal(nodes.get('hud-announcement').textContent,text);
  assert.equal(nodes.get('island').dataset.review,'true');
});
