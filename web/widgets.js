'use strict';
const el=id=>document.getElementById(id);
const invoke=window.__TAURI__.core.invoke;
const node=(tag,text)=>{const n=document.createElement(tag);n.textContent=text;return n;};
const when=stamp=>new Date(stamp*1000).toLocaleString([], {month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
let selected=null, version=0, lastRows='', timer, pending=false;
function point(row,field){
  if(row[field+'Point'])return row[field+'Point'];
  const candidates=[row[field+'Country'],...(row[field]||'').split(',').reverse()];
  for(const name of candidates){
    const key=name?.trim().toLowerCase();
    if(Object.hasOwn(countryPoints,key))return countryPoints[key];
  }
}
function draw(rows){
  const g=el('pins');g.replaceChildren();let mapped=0;
  function shape(tag,attrs,title){
    const n=document.createElementNS('http://www.w3.org/2000/svg',tag);
    for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);
    const t=document.createElementNS(n.namespaceURI,'title');t.textContent=title;n.append(t);g.append(n);
  }
  for(const row of rows){
    const points=['origin','destination'].map(field=>point(row,field)).map(v=>v&&[180+v[0],90-v[1]]);
    if(!points.some(Boolean))continue;
    mapped++;
    const [a,b]=points;
    if(a&&b){
      const mid=(a[0]+b[0])/2, top=Math.max(0,Math.min(a[1],b[1])-12);
      shape('path',{d:'M'+a+' Q'+mid+','+top+' '+b,stroke:'#5580c1',fill:'none','stroke-width':1},[row.origin,row.destination].join(' → '));
    }
    points.forEach((p,i)=>{if(p)shape('circle',{cx:p[0],cy:p[1],r:2.2,fill:i?'#a57cd2':'#408eac'},i?row.destination:row.origin);});
  }
  el('map-caption').textContent=mapped?'Origin → destination · Country-level locations are approximate':'Routes appear when shipment locations are available.';
}
function trackingLink(r){
  const n=encodeURIComponent(r.number||'');
  if(!n)return r.url;
  const official={UPS:'https://www.ups.com/track?tracknum=',USPS:'https://tools.usps.com/go/TrackConfirmAction?tLabels=',FedEx:'https://www.fedex.com/fedextrack/?trknbr=',DHL:'https://www.dhl.com/us-en/home/tracking.html?tracking-id='};
  const company=r.carrier||(/^1Z[A-Z0-9]{16}$/i.test(r.number)?'UPS':'');
  return official[company]?official[company]+n:r.url||'https://t.17track.net/en#nums='+n;
}
function showRows(rows){
  const holder=el('shipments'), opened=new Set([...holder.querySelectorAll('details[open]')].map(d=>d.dataset.key));
  holder.replaceChildren();draw(rows);
  if(!rows.length){holder.append(node('li','No tracked shipments yet.'));return;}
  for(const r of rows){
    const li=document.createElement('li'),d=document.createElement('details'),summary=document.createElement('summary');
    d.dataset.key=r.id; d.open=opened.has(d.dataset.key);
    const heading=node('span','');heading.append(node('strong',r.item||r.subject||'Shipment'),node('small',[r.merchant,r.carrier].filter(Boolean).join(' · ')));
    summary.append(heading,node('b',r.status));d.append(summary);
    const dl=document.createElement('dl');
    for(const [label,val] of [['Order',r.order],['Items',r.item],['Tracking',r.number],['From',r.origin],['To',r.destination],['Expected',r.eta],['Last carrier update',r.event],['Event time',r.eventTime],['Source',r.source],['Latest email',r.mailTime&&when(r.mailTime)],['Delivered',r.delivered&&when(r.delivered)]]){
      if(val)dl.append(node('dt',label),node('dd',val));
    }
    d.append(dl);
    for(const [label,url] of [['Track shipment',trackingLink(r)],['View Shop order',r.shopUrl],['Open email',r.thread&&'https://mail.google.com/mail/u/0/#all/'+encodeURIComponent(r.thread)]]){
      if(!url)continue;
      const button=node('button',label);button.type='button';button.onclick=()=>invoke('launcher_open_url',{url}).catch(e=>el('error').textContent=String(e));d.append(button);
    }
    const collect=node('button','Mark collected…');collect.type='button';collect.onclick=()=>{
      selected=r.id;
      el('collect-name').textContent=[r.item||r.subject||'Shipment',r.number||r.merchant].filter(Boolean).join(' · ');
      el('collect-dialog').returnValue='';el('collect-dialog').showModal();
    };d.append(collect);li.append(d);holder.append(li);
  }
}
function render(s){
  el('preview').textContent=s.count===1?'1 shipment':s.count+' shipments';
  el('enabled').checked=!!s.enabled;
  const shop=s.shop||{};
  el('shop-state').textContent=shop.pending?'Waiting for Shop approval…':shop.status||'';
  el('shop-account').disabled=!!shop.pending;
  el('shop-account').textContent=shop.enabled?'Disconnect Shop':'Connect Shop';
  el('shop-account').onclick=()=>load(shop.enabled?'shop_disconnect':'shop_connect');
  el('sync').textContent=[s.enabled?s.status:'Paused',s.last?'Last check '+when(s.last):'',s.enabled&&s.due>Date.now()/1000?'Next '+when(s.due):''].filter(Boolean).join(' · ');
  const current=JSON.stringify(s.rows);
  if(current!==lastRows){lastRows=current;showRows(s.rows);}
}
async function load(action='status',shipment=null){
  if(pending&&action==='status')return;
  const id=++version;pending=true;clearTimeout(timer);
  try{
    const state=await invoke('orders_control',{action,shipment});
    if(id===version){render(state);el('error').textContent='';}
  }catch(e){if(id===version)el('error').textContent=String(e);}
  finally{if(id===version){pending=false;if(!document.hidden)timer=setTimeout(()=>load(),12000);}}
}
const studio=createStudio();
let prefs=island.settings(), searchId=0, stopSample, revision=0;
function islandView(refresh=false){
  stopSample?.();
  stopSample=null;
  const saved=widgetCatalog.list(), custom=saved.find(w=>w.id===prefs.mode);
  const mode=el('island-mode');
  for(const opt of [...mode.options].slice(3))opt.remove();
  for(const item of saved)mode.add(new Option(item.title,item.id));
  const weather=prefs.mode==='Weather';
  el('island-mode').value=prefs.mode;
  el('weather-options').hidden=!weather;
  el('weather-preview').hidden=!(weather||custom);
  el('reload-weather').hidden=!!custom;
  el('weather-credit').hidden=!!custom&&!custom.blocks.some(b=>widgetCatalog.sources[b]==='forecast');
  el('preview-label').textContent=custom?.title||'Weather';
  if(custom){
    el('mode-help').hidden=true;
    stopSample=widgetCatalog.mount(el('weather-data'),custom);
    return;
  }
  el('mode-help').hidden=weather;
  if(!weather){
    el('mode-help').textContent=prefs.mode==='Calendar'?'Show up to four upcoming events. Type calendar: in Punk Bar to connect Calendar.':'Show timers, workflows and activity on this Mac.';
    return;
  }
  el('degrees').value=prefs.unit;
  el('degrees').options[0].textContent='Automatic ('+(island.fahrenheit('Auto')?'°F':'°C')+')';
  el('hourly').checked=prefs.hours;
  el('place-name').textContent=prefs.city?.name||'Current location';
  el('follow').hidden=!prefs.city;
  island.show(el('weather-data'),prefs,false,refresh);
}
function updateIsland(fields){
  Object.assign(prefs,fields);
  localStorage.setItem(island.key,JSON.stringify(prefs));
  islandView();
}
el('island-mode').onchange=e=>updateIsland({mode:e.target.value});
el('degrees').onchange=e=>updateIsland({unit:e.target.value});
el('hourly').onchange=e=>updateIsland({hours:e.target.checked});
el('reload-weather').onclick=()=>islandView(true);
el('weather-credit').onclick=()=>invoke('launcher_open_url',{url:'https://open-meteo.com/'});
function selectCity(city){
  searchId++;
  el('places').replaceChildren();
  el('city').value='';
  updateIsland({city});
}
el('follow').onclick=()=>selectCity(null);
el('city-search').onsubmit=async event=>{
  event.preventDefault();
  const query=el('city').value.trim(), id=++searchId, places=el('places');
  places.textContent='Searching…';
  try {
    const rows=await invoke('weather_places',{query});
    if(id!==searchId)return;
    places.textContent=rows.length?'':'No match. Try a nearby town.';
    for(const city of rows){
      const button=node('button',city.name);
      button.onclick=()=>selectCity(city);
      places.append(button);
    }
  } catch {if(id===searchId)places.textContent='Couldn’t find cities. Try again.';}
};
async function view(name,request){
  const rev=++revision;
  studio.stop();stopSample?.();stopSample=null;
  prefs=island.settings();
  const orders=name==='orders', edit=name==='island', build=name==='builder';
  el('builder').hidden=!build;
  el('island-widget').hidden=!edit;
  el('orders').hidden=!orders;
  el('library').hidden=!(orders||edit||build);
  el('gallery').hidden=orders||edit||build;
  el('error').textContent='';
  el('island-summary').textContent=prefs.mode==='Weather'?'Weather · '+(prefs.city?.name||'Current location'):widgetCatalog.list().find(w=>w.id===prefs.mode)?.title||prefs.mode;
  if(edit||build){
    clearTimeout(timer);version++;pending=false;
    if(edit)islandView();
    else{
      const draft=request||await invoke('widget_request');
      if(rev===revision)studio.open(draft||{});
    }
  } else {
    studio.gallery();
    load();
  }
}
el('island-card').onclick=()=>view('island');
el('live-card').onclick=()=>invoke('launcher_open_widget',{id:'live-workflows'}).catch(err=>el('live-card').querySelector('span').textContent=String(err));
el('library').onclick=()=>view('widgets');el('orders-card').onclick=()=>view('orders');
el('refresh').onclick=()=>load('refresh');el('enabled').onchange=e=>load(e.target.checked?'enable':'disable');
el('collect-dialog').addEventListener('close',()=>{
  const id=selected;selected=null;
  if(el('collect-dialog').returnValue==='confirm' && id)load('collect',id);
});
document.addEventListener('visibilitychange',()=>{clearTimeout(timer);if(!document.hidden&&el('island-widget').hidden&&el('builder').hidden)load();});
window.__TAURI__.event.listen('widgets-focus',({payload})=>view(payload));
view(new URLSearchParams(location.search).get('view'));
