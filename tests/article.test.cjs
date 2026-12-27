const assert = require('node:assert/strict');
const {test} = require('node:test');
const {readFileSync} = require('node:fs');
const vm = require('node:vm');

test('Article review preserves edits across image updates and resets on another report',async()=>{
  const controls = {style:{selectedIndex:0,length:3,add(){this.length++},remove(){this.length--}}};
  const ctx = {createRadialGradient:()=>({addColorStop(){}}),measureText:()=>({width:50}),
    fillRect(){this.image=false},clearRect(){},fillText(){},beginPath(){},stroke(){},
    moveTo(){},bezierCurveTo(){},drawImage(){this.image=true}};
  const data = {report:'one',url:'https://news.example/story',title:'Sample',summary:'1 supported',evidence:[],draft:'Draft one'};
  let refresh;
  const app = {event:{listen:async(_,fn)=>{refresh=fn}},core:{invoke:async()=>({...data})}};
  const env = vm.createContext({window:{__TAURI__:app},URL,Option:class{},Image:class{
    async decode(){if(this.src.endsWith('broken'))throw Error();this.naturalWidth=10;}
  },document:{getElementById:id=>controls[id]??={},querySelector:()=>({getContext:()=>ctx})}});
  await vm.runInContext(readFileSync(__dirname+'/../web/article.js','utf8'),env);
  assert.equal(controls.draft.value,'Draft one');
  assert.equal(ctx.image,false);
  controls.draft.value='My edits';
  data.image='valid';
  await refresh();
  assert.equal(ctx.image,true);
  assert.equal(controls.draft.value,'My edits');
  data.image='broken';
  await refresh();
  assert.equal(ctx.image,false);
  assert.equal(controls.style.length,3);
  assert.equal(controls.draft.value,'My edits');
  Object.assign(data,{report:'two',draft:'Another article',image:null});
  await refresh();
  assert.equal(controls.draft.value,'Another article');
  controls.draft.value='a'.repeat(3001);
  controls.draft.oninput();
  assert.ok(controls.linkedin.disabled);
});
