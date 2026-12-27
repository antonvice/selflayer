'use strict';

// Keep the expansion intent on the action as it moves. Live uses 1-based positions on disk.
const voiceActions = {
  focus:'Open app', find:'Find tab by topic', tab:'Select tab number',
  sources:'Scroll to sources', list:'List controls', field:'Focus field', link:'Click link',
  button:'Press button', click:'Click control', control:'Press app control',
  up:'Scroll up',down:'Scroll down',search:'Focus search',left:'Move window left',
  right:'Move window right',center:'Center window',maximize:'Maximize window',calculate:'Calculate'
};
const pageKinds=['sources','list','field','link','button','click'];
const labelKinds=['button','click','link','control','field'];
const windowKinds=['up','down','search','left','right','center','maximize'];
function voiceRows(recipe){
  return recipe.steps.map((step,i)=>{
    const [key,val]=Object.entries(step)[0];
    return {kind:key==='page'?val.kind:key==='window'?val:key,
      value:key==='page'?val.label:key==='window'?'':String(val),expand:recipe.expanded[i+1]};
  });
}
function voiceRecipe(rows,read){
  const expanded={};
  const steps=rows.map(({kind,value,expand},i)=>{
    const text=value.trim();
    if(typeof expand==='boolean')expanded[i+1]=expand;
    if(pageKinds.includes(kind))return {page:{kind,label:text}};
    if(windowKinds.includes(kind))return {window:kind};
    if(kind==='tab')return {tab:Number(text)};
    if(kind==='calculate')return {calculate:text.replace(/\s+/g,'').replace('×','*').replace('÷','/')};
    return {[kind]:text};
  });
  return {steps,read,expanded};
}
function voiceCue(name,rows){
  const title=name.trim().replace(/\s+/g,' ')||'your workflow';
  return '“Run workflow '+title+(rows.some(r=>r.kind==='find')?' with [topic]':'')+'”';
}
if(typeof module!=='undefined')module.exports={voiceRows,voiceRecipe,voiceCue};

function liveWorkflows(invoke,el,node,set){
  const editor=el('voice-editor'), form=el('voice-form'), input=el('voice-name'), list=el('voice-list');
  const api=request=>invoke('live_workflows',{request});
  const apps=new Map([['com.google.Chrome','Google Chrome'],['com.apple.Safari','Safari'],['com.apple.calculator','Calculator']]);
  let entries={},previous=null,rows=[],ticket=0,confirming=false,saving=false,inventory;
  const notice=text=>set('voice-notice',text);
  const appName=id=>apps.get(id)||id.split('.').pop()||id;
  const btn=(title,action,description)=>{
    const b=node('button',title); b.type='button'; b.onclick=action;
    if(description){b.title=description;b.setAttribute('aria-label',description);}
    return b;
  };
  function choices(options,current,label,change){
    const select=node('select'); select.setAttribute('aria-label',label);
    for(const [value,title] of options)select.add(new Option(title,value));
    select.value=current; select.onchange=()=>change(select.value);
    return select;
  }
  function render(){
    const q=el('search').value.trim().toLowerCase();
    list.replaceChildren();
    for(const [name,recipe] of Object.entries(entries)){
      const actions=voiceRows(recipe);
      const labels=actions.map(({kind,value,expand})=>kind==='focus'?appName(value):
        (typeof expand==='boolean'?(expand?'Expand':'Collapse'):voiceActions[kind])+(value?' '+value:''));
      if(recipe.read)labels.push('Summarize');
      if(![name,...labels].some(text=>text.toLowerCase().includes(q)))continue;
      const row=btn('',()=>open({name,recipe}),'Edit '+name);
      row.className='voice-row';
      const copy=node('span',null,'voice-copy');
      copy.append(node('strong',name),node('span',labels.join('  →  ')),node('small',voiceCue(name,actions)));
      row.append(copy,node('span','Edit','voice-edit'));
      list.append(row);
    }
    el('voice-count').textContent=list.children.length;
    if(!list.children.length){
      const empty=node('div',null,'voice-empty');
      empty.append(node('strong',q?'No matching workflows':'No saved workflows yet'),
        node('p',q?'Try another name, app or action.':'Teach one by voice or build it here without opening any apps.'));
      if(!q)empty.append(btn('＋ Create workflow',()=>open()));
      list.append(empty);
    }
  }
  async function refresh(){
    const id=++ticket;
    if(!inventory){
      inventory=invoke('launcher_apps').then(items=>{
        for(const app of items)if(app.bundle_id&&app.name)apps.set(app.bundle_id,app.name);
        if(editor.open&&!saving)draw();
        render();
      }).catch(()=>{inventory=null;});
    }
    try{
      const latest=await api('list');
      if(ticket!==id||el('voice-library').hidden)return;
      entries=latest; render(); set('status','');
    }catch(err){if(ticket===id&&!el('voice-library').hidden)set('status',String(err));}
  }
  function updateCue(){el('voice-cue').textContent='Say '+voiceCue(input.value,rows);}
  function resetDelete(){
    confirming=false; el('voice-delete').textContent='Delete…'; notice('');
  }
  function open(existing=null,example=false){
    previous=existing;
    resetDelete();
    el('voice-title').textContent=previous?'Edit Live workflow':'New Live workflow';
    el('voice-delete').hidden=!previous;
    input.value=previous?.name||(example?'research':'');
    rows=previous?voiceRows(previous.recipe):[{kind:'focus',value:example?'com.google.Chrome':''}];
    if(example)rows.push({kind:'find',value:''},{kind:'sources',value:''});
    el('voice-read').checked=previous?.recipe.read||false;
    draw(); editor.showModal(); editor.querySelector('.wf-sheet-scroll').scrollTop=0;
    input.focus(); input.select();
  }
  function draw(){
    updateCue();
    el('voice-limit').textContent=rows.length+' of 5';
    el('voice-add').disabled=rows.length>=5;
    const steps=el('voice-steps');
    steps.replaceChildren();
    rows.forEach((row,i)=>{
      const n=i+1, box=node('div',null,'voice-step'), head=node('div',null,'voice-step-head');
      const types=Object.entries(voiceActions).filter(([kind])=>!i?kind==='focus':
        kind!=='find'||row.kind==='find'||!rows.some(r=>r.kind==='find'));
      const type=choices(types,row.kind,'Action '+n,kind=>{rows[i]={kind,value:''};draw();});
      type.disabled=!i;
      head.append(node('span',n,'voice-number'),type);
      const move=offset=>{resetDelete();rows.splice(i+offset,0,...rows.splice(i,1));draw();};
      if(i){
        const up=btn('↑',()=>move(-1),'Move step '+n+' up'), down=btn('↓',()=>move(1),'Move step '+n+' down');
        up.disabled=i===1;down.disabled=n===rows.length;
        head.append(up,down,btn('×',()=>{resetDelete();rows.splice(i,1);draw();},'Remove step '+n));
      }
      box.append(head);
      if(row.kind==='focus'){
        const items=[...apps].sort((a,b)=>a[1].localeCompare(b[1]));
        if(row.value&&!apps.has(row.value))items.unshift([row.value,appName(row.value)+' (unavailable)']);
        const app=choices([['','Choose an application…'],...items],row.value,'Application '+n,value=>row.value=value);
        app.required=true;box.append(app);
      }else if(row.kind==='find'){
        box.append(node('p','Say “with” and the tab topic each time you run this workflow.','voice-help'));
      }else if(labelKinds.includes(row.kind)||['calculate','tab'].includes(row.kind)){
        const entry=node('input');entry.required=true;entry.maxLength=160;entry.value=row.value;
        entry.placeholder=({tab:'Tab number',calculate:'e.g. 7+5'})[row.kind]||'Exact visible label';
        entry.setAttribute('aria-label',entry.placeholder+' for step '+n);
        if(row.kind==='tab'){entry.type='number';entry.min=1;entry.max=999;}
        entry.oninput=()=>row.value=entry.value;
        box.append(entry);
        if(['click','control','button','link'].includes(row.kind)||row.expand!==undefined){
          box.append(choices([['','Press once'],['true','Expand'],['false','Collapse']],String(row.expand??''),'Effect '+n,
            v=>row.expand=v===''?undefined:v==='true'));
        }
      }
      steps.append(box);
    });
  }
  async function commit(request){
    if(saving)return;
    saving=true; ++ticket;
    form.inert=true; editor.querySelector('footer').inert=true;el('voice-close').disabled=true;
    try{
      entries=await api(request);
      el('search').value=''; render(); editor.close();
    }catch(err){resetDelete();notice(String(err));}
    finally{saving=false; form.inert=false;editor.querySelector('footer').inert=false;el('voice-close').disabled=false;}
  }
  el('voice-add').onclick=()=>{
    if(rows.length>=5)return;
    resetDelete();
    rows.push({kind:'down',value:''});draw();
    el('voice-steps').lastChild.querySelector('select').focus();
  };
  el('voice-example').onclick=()=>open(null,true);
  input.oninput=updateCue;
  form.addEventListener('input',resetDelete);
  form.onsubmit=e=>{
    e.preventDefault();
    if(confirming){resetDelete();return;}
    const entry={name:input.value,recipe:voiceRecipe(rows,el('voice-read').checked)};
    commit({save:{previous,entry}});
  };
  el('voice-delete').onclick=()=>{
    if(!previous)return;
    if(confirming)return commit({delete:previous});
    confirming=true;el('voice-delete').textContent='Confirm delete';
    notice('Remove “'+previous.name+'” from Selfie Live? This cannot be undone.');
  };
  el('voice-close').onclick=el('voice-cancel').onclick=()=>editor.close();
  editor.oncancel=e=>{if(saving)e.preventDefault();};
  return {render,refresh,create:()=>open()};
}
