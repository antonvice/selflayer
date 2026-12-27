const {invoke}=window.__TAURI__.core, {listen}=window.__TAURI__.event;
const $=s=>document.querySelector(s);
let width=0, status={phase:'idle'}, step, hover=false, pinned=false, hide, expiry, timer, cycle, current;
const poses={
  listen:[[3,850],[7,220],[3,780],[1,85]],
  work:[[4,800],[6,450],[4,800],[8,450]],
  ask:[[9,1050],[3,480]], success:[[5,450],[11,900]], error:[[10,1600]]
};
function animate(key) {
  if(current===key)return;
  clearTimeout(cycle);current=key;
  if(!key)return;
  let n=0;
  function frame(){
    const [id,ms]=poses[key][n++%poses[key].length], sprite=$('#mascot span');
    sprite.style.backgroundImage='url(selfie-'+(id<6?'poses':'reactions')+'.png)';
    sprite.style.backgroundPosition=[3.22,48.7,id<6?94.1:91.5][id%3]+'% '+(id%6>=3?100:0)+'%';
    if(poses[key].length>1 && !matchMedia('(prefers-reduced-motion: reduce)').matches)cycle=setTimeout(frame,ms);
  }
  frame();
}
function geometry(){
  const regions=['#mascot','main'].filter(s=>!$(s).hidden).map(s=>{
    // Hit testing and refraction use settled geometry, even during the arrival animation.
    const el=$(s);
    return {x:el.offsetLeft,y:el.offsetTop,width:el.offsetWidth,height:el.offsetHeight};
  });
  invoke('island_panel',{regions});
}
function entry({title,detail,date,open,deadline}){
  const el=document.createElement(open?'button':'div');
  el.className='entry';
  const a=document.createElement('b'),b=document.createElement('span');
  a.textContent=title;
  b.textContent=detail||'';
  if(date)b.textContent+=' · '+new Date(date*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
  if(deadline){
    const tick=()=>{const remain=Math.max(0,Math.ceil(deadline-Date.now()/1000)); b.textContent=Math.floor(remain/60)+':'+String(remain%60).padStart(2,'0');};
    tick();timer=setInterval(tick,1000);
  }
  el.append(a,b);el.title=a.textContent+' · '+b.textContent;
  if(open)el.onclick=()=>{pinned=false;hover=false;render();invoke('island_cards',{open});};
  return el;
}
let loading=0, unmount;
function custom(prefs){
  return widgetCatalog.list().find(w=>w.id===prefs.mode);
}
async function cards(){
  clearInterval(timer);
  unmount?.();unmount=null;
  const prefs=island.settings(), saved=custom(prefs);
  $('#state').textContent=status.live?'Live':saved?.title||prefs.mode;
  $('#source').hidden=prefs.mode!=='Weather';
  const id=++loading;
  const panel=$('#cards');
  if(saved){
    $('#source').hidden=!saved.blocks.some(b=>widgetCatalog.sources[b]==='forecast');
    unmount=widgetCatalog.mount(panel,saved);
    return;
  }
  if(prefs.mode==='Weather')return island.show(panel,prefs);
  panel.textContent='Checking your Mac…';
  try{
    if(prefs.mode==='Calendar'){
      const {access,rows}=await invoke('launcher_calendar',{query:'',authorize:false});
      if(id!==loading)return;
      if(access!=='ready')panel.textContent='Type calendar: in Punk Bar to allow Calendar access.';
      else if(!rows?.length)panel.textContent='No upcoming events';
      else panel.replaceChildren(...rows.slice(0,4).map(r=>entry({title:r.name,detail:r.preview,open:'Calendar'})));
      return;
    }
    const rows=await invoke('island_cards');
    if(id!==loading)return;
    if(!rows.some(r=>r.open==='workflows')) rows.push({title:'Workflows',detail:'View runs',open:'workflows'});
    if(!rows.some(r=>r.deadline))rows.push({title:'Timers',detail:'Start a timer',open:'timers'});
    $('#cards').replaceChildren(...rows.map(entry));
  } catch {if(id===loading)panel.textContent=prefs.mode+' unavailable';}
}
function render(){
  const {live,phase}=status, ask=!!step?.token;
  const show=!!step||hover||pinned;
  $('#mascot').hidden=!width;
  document.body.classList.toggle('ask',ask);
  $('#mascot').setAttribute('aria-expanded',String(show));
  animate(!width?null:ask?'ask':['success','error'].includes(phase)?phase:step?'work':['recording','ambient_listening'].includes(phase)?'listen':'work');
  $('main').hidden=!show;
  $('#stop').hidden=!live;
  $('#steps').hidden=!step;
  $('#pause').hidden=!live||!step?.pausable;
  $('#pause').disabled=false;
  $('footer').hidden=!ask;
  $('#state').textContent=step ? [step.app,step.step&&step.step+'/'+step.total,ask?'Approve '+step.effect:''].filter(Boolean).join(' · ') : live?'Live':show?custom(island.settings())?.title||island.settings().mode:'';
  if(step){
    $('#label').textContent=step.label;
    $('progress').max=step.total||1;$('progress').value=step.step||1;
  }
  const displayCards=show&&!step;
  $('#edit').hidden=!displayCards;
  if(!displayCards){loading++;unmount?.();unmount=null;clearInterval(timer);$('#source').hidden=true;$('#cards').replaceChildren();}
  else if($('#cards').hidden)cards();
  $('#cards').hidden=!displayCards;
  geometry();
}
function reply(allow){
  if(!step?.token)return;
  const token=step.token;
  $('#allow').disabled=$('#deny').disabled=true;
  invoke('companion_reply',{token,allow}).catch(()=>{if(step?.token===token){step=null;render();}});
}
window.addEventListener('storage',e=>{
  if([island.key,widgetCatalog.key].includes(e.key)&&!$('#cards').hidden)cards();
});
$('#edit').onclick=()=>{
  pinned=hover=false;render();
  invoke('launcher_open_widget',{id:'island'});
};
$('#source').onclick=()=>invoke('island_cards',{open:'weather-source'});
$('#pause').onclick=async()=>{
  $('#pause').disabled=true;
  await invoke('companion_reply',{token:0,allow:true});
};
$('#stop').onclick=()=>invoke('companion_reply',{token:0,allow:false});
$('#deny').onclick=()=>reply(false);
$('#allow').onclick=()=>reply(true);
$('#mascot').onclick=()=>{pinned=!pinned;if(!pinned)hover=false;render();};
new ResizeObserver(geometry).observe($('main'));
listen('island-hover',({payload})=>{
  clearTimeout(hide);
  hide=setTimeout(()=>{hover=payload;if(!hover)pinned=false;render();},payload?160:320);
});
listen('live-step',({payload})=>{
  clearTimeout(expiry);step=payload;
  $('#allow').disabled=$('#deny').disabled=false;
  if(!step.token)expiry=setTimeout(()=>{step=null;render();},3400);
  render();
});
listen('live-clear',({payload})=>{if(step?.token===payload){step=null;hover=pinned=false;render();}});
// Let AppKit decide when the island is actually visible, including delayed collapse.
listen('island-size',({payload:[w,h]})=>{
  width=w;
  document.body.style.setProperty('--half',w/2+'px');
  document.body.style.setProperty('--drop',h+'px');
  render();
});
listen('live-status',({payload})=>{
  status=payload;
  if(!status.live||['success','error','idle'].includes(status.phase))step=null;
  render();
});
render();
