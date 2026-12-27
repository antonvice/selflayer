'use strict';
const $=id=>document.getElementById(id);
const fragment=new URLSearchParams(location.hash.slice(1));
const token=fragment.get('session');
let selected=fragment.get('id'), serial=0, searchSerial=0;
history.replaceState(null,'',location.pathname);
async function api(op,args){
  const r=await fetch('/api/'+op,{method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:JSON.stringify(args)});
  if(!r.ok)throw Error(r.status===403?'Session expired. Reopen the graph from Punk Bar.':'Memory request failed');
  return r.json();
}
function button(node){
  const b=document.createElement('button');
  b.textContent=(node.excerpt||node.text).slice(0,95);b.title=node.text;
  b.setAttribute('aria-current',String(node.id===selected));
  b.onclick=()=>focusRecord(node.id).catch(report);
  return b;
}
function report(e){$('status').textContent=e.message;}
async function focusRecord(id){
  selected=id;const ticket=++serial;
  const [record,g]=await Promise.all([api('get',{id,current_source:true}),api('neighborhood',{id,history:$('history').checked,depth:Number($('depth').value)})]);
  if(ticket!==serial)return;
  $('detail').hidden=false;
  $('source').textContent=record.source.label||'Saved memory';
  for(const b of $('results').children)b.setAttribute('aria-current',String(b.dataset.id===id));
  $('quote').textContent=record.text;
  $('current').textContent=record.current_source?.text||'Source no longer present';
  $('dates').textContent='Effective '+record.effective_from+' · Recorded '+new Date(record.recorded_at).toLocaleString();
  $('location').textContent=[record.source.label,record.path,record.stale?'Evidence has been edited or removed':'Original evidence'].filter(Boolean).join(' · ');
  $('revision').textContent=record.id+' · '+record.revision;
  const byId=new Map(g.nodes.map(r=>[r.id,r]));
  const elements=g.edges.map(e=>{
    const box=document.createElement('div');box.className='edge';
    const label=document.createElement('span');label.textContent=e.type+' →';
    box.append(button(byId.get(e.source)),label,button(byId.get(e.target)));return box;
  });
  if(!elements.length){const msg=document.createElement('small');msg.textContent='No visible connections';elements.push(msg);}
  $('graph').replaceChildren(...elements);
}
async function list(query, initialId=null){
  const ticket=++searchSerial;let found;
  $('list-title').textContent=query?'Search results':'Recently saved';
  for(let attempt=0;attempt<36;attempt++){
    found=query?await api('recall',{query}):await api('recent',{limit:20});
    if(ticket!==searchSerial)return;
    $('status').textContent=found.semantic_pending?'Searching by meaning…':found.status==='conflict'?'Conflicting sources':
      found.results.length?(query && found.semantic==='unavailable'?'Word matches · Studio unavailable':''):
      query?'No matching memories':'Save your first memory with note: in Punk Bar.';
    const cards=found.results.map(r=>{
      const b=button(r);b.className='memory';b.dataset.id=r.id;
      const title=document.createElement('strong'),meta=document.createElement('small');
      title.textContent=r.excerpt||r.text;
      meta.textContent=[r.effective_from,r.matched_by?.includes('meaning')?'Related meaning':r.source.label].filter(Boolean).join(' · ');
      b.replaceChildren(title,meta);return b;
    });
    $('results').replaceChildren(...cards);
    if(!found.semantic_pending)break;
    await new Promise(resolve=>setTimeout(resolve,400));
  }
  if(initialId||found.results.length)await focusRecord(initialId||found.results[0].id);
  else{$('detail').hidden=true;selected=null;serial++;}
}
$('search').onsubmit=e=>{e.preventDefault();list($('q').value.trim()).catch(report);};
for(const id of ['history','depth'])$(id).onchange=()=>selected&&focusRecord(selected).catch(report);
list('',selected).catch(report);
