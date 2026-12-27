'use strict';
// Read only the GET catalog. Never follow references or execute anything in the document.
function apiOperations(spec,source){
  const rows=[];
  for(const [path,entry] of Object.entries(spec.paths||{})){
    const op=entry?.get;
    if(!path.startsWith('/')||!op||typeof op!=='object')continue;
    const server=(op.servers||entry.servers||spec.servers)?.[0];
    let base=server?.url;
    if(!base&&spec.host)base='https://'+spec.host+(spec.basePath||'');
    try{
      base=String(base||'/').replace(/\{([^{}]+)\}/g,(_,key)=>server?.variables?.[key]?.default??'{'+key+'}');
      const url=new URL(base,source);
      if(url.protocol!=='https:'||url.username||url.password||url.search||url.hash)continue;
      const required=new Set();
      for(const params of [entry.parameters,op.parameters]){
        if(!Array.isArray(params))continue;
        for(const p of params){
          if(p?.in==='query'&&p.required&&/^[\w.-]+$/.test(p.name))required.add(p.name+'={'+p.name+'}');
        }
      }
      const address=url.href.replace(/\/$/,'')+path+(required.size?'?'+[...required].join('&'):'');
      if(address.length<=2048)rows.push({name:String(op.summary||op.operationId||path).slice(0,100),url:address});
    }catch{continue;}
  }
  return rows;
}
function apiSuggestion(request){
  const url=request.match(/https?:\/\/\S+/i)?.[0];
  if(url)return {url};
  if(/\b(flight|aircraft|callsign)\b|рейс/iu.test(request)){
    const call=request.match(/\b([a-z]{3})[ -]?(\d{1,4}[a-z]?)\b/i);
    const id=call?(call[1]+call[2]).toUpperCase():'{callsign}';
    return {name:call?'Flight '+id:'Flight tracker',url:'https://api.adsb.lol/v2/callsign/'+id,minutes:1};
  }
  if(/\b(bitcoin|btc|ethereum|eth|crypto|solana|dogecoin|[a-z]{2,6}[\/-](?:usd|eur|gbp|cad|jpy|aud))\b|биткоин|крипт/i.test(request)){
    const pair=request.match(/\b([A-Z]{2,6})[\/-](USD|EUR|GBP|CAD|JPY|AUD)\b/i);
    const coin=pair?pair[1].toUpperCase():/ethereum|\beth\b/i.test(request)?'ETH':/solana|\bsol\b/i.test(request)?'SOL':/doge/i.test(request)?'DOGE':'BTC';
    const fiat=request.match(/\b(USD|EUR|GBP|CAD|JPY|AUD)\b/i)?.[0].toUpperCase()||'USD';
    return {name:coin+' / '+fiat,url:'https://api.coinbase.com/v2/prices/'+coin+'-'+fiat+'/spot',minutes:5};
  }
}
function createConnections(add){
  const dialog=el('api'),body=el('api-body'),msg=el('api-message'),query=el('api-query'),results=el('api-results');
  const url=el('api-url'),auth=el('api-auth'),secret=el('api-secret'),fields=el('api-fields'),name=el('api-name');
  const call=(op,args={})=>invoke('widget_connector',{action:{op,...args}});
  let version=0,ticket,connections=[];
  function stage(step){
    el('api-home').hidden=step!=='home';
    el('api-review').hidden=step==='home';
    el('api-request').hidden=step!=='request';
    el('api-permission').hidden=step!=='grant';
    el('api-heading').textContent={home:'API connections',request:'Review request',grant:'Choose what to share'}[step];
    el('api-back').textContent=step==='grant'?'‹ Edit request':'‹ Sources';
    msg.textContent='';
    dialog.scrollTop=0;
  }
  async function run(text,task,done){
    const id=++version;
    body.inert=true;msg.textContent=text;
    try{
      const value=await task();
      if(id===version){body.inert=false;msg.textContent='';done(value);}
    }catch(e){if(id===version)msg.textContent=String(e).slice(0,200);}
    finally{if(id===version)body.inert=false;}
  }
  function close(){
    version++;secret.value='';ticket=null;body.inert=false;
    fields.replaceChildren();results.replaceChildren();query.value='';url.value='';
    el('api-detail').textContent='';el('api-saved').replaceChildren();
    dialog.close();
  }
  dialog.oncancel=e=>{e.preventDefault();close();};
  el('api-close').onclick=close;
  document.addEventListener('visibilitychange',()=>{if(document.hidden&&dialog.open)close();});
  function attach(c){close();add(c);}
  function saved(){
    const list=el('api-saved');
    list.replaceChildren();
    if(!connections.length)list.append(node('small','Connections you approve here can be reused in any widget.'));
    for(const c of connections){
      const row=node('div',''),info=node('div',''),use=node('button','Add'),revoke=node('button','Revoke');
      row.className='api-flex';
      info.append(node('strong',c.name),node('small',c.url),node('small',auth.querySelector('[value="'+c.auth+'"]').textContent+' · '+c.minutes+' min · '+c.fields.map(f=>f.label).join(', ')));
      use.onclick=()=>attach(c);
      revoke.onclick=()=>{
        if(revoke.textContent==='Revoke'){revoke.textContent='Confirm revoke';revoke.className='danger';msg.textContent='Stops all widgets using this source and removes its saved credential.';return;}
        run('Disconnecting…',()=>call('revoke',{id:c.id}),()=>{
          connections=connections.filter(v=>v.id!==c.id);
          saved();
          localStorage.setItem('selflayer.revoked',c.id);
          window.dispatchEvent(new StorageEvent('storage',{key:'selflayer.revoked',newValue:c.id}));
        });
      };
      row.append(info,use,revoke);list.append(row);
    }
  }
  function home(term=''){
    secret.value='';ticket=null;fields.replaceChildren();
    stage('home');query.value=term;query.oninput();
    run('Checking saved connections…',()=>call('list'),data=>{connections=data;saved();query.focus();});
  }
  function review(source){
    stage('request');auth.value='public';auth.onchange();
    url.value=source.url;url.oninput();
    name.value=(source.name||'').slice(0,60);
    el('api-minutes').value=String(source.minutes||15);
    url.focus();
    const token=url.value.match(/\{[^}]+\}/);
    if(token)url.setSelectionRange(token.index,token.index+token[0].length);
  }
  function show(source){
    if(!dialog.open)dialog.showModal();
    if(source?.url)review(source);
    else home(source?.term||'');
  }
  el('api-back').onclick=()=>{
    if(el('api-permission').hidden)home();
    else {stage('request');fields.replaceChildren();ticket=null;}
  };
  el('api-coin').onclick=()=>review(apiSuggestion('BTC'));
  el('api-plane').onclick=()=>review(apiSuggestion('flight'));
  query.oninput=()=>{
    const direct=/^https?:/i.test(query.value.trim());
    results.replaceChildren();el('api-suggestions').hidden=false;
    el('api-find').textContent=direct?'Set up GET':'Search';
    el('api-spec').hidden=!direct;
    el('api-hint').textContent=direct?'Use a JSON endpoint or read a public OpenAPI JSON definition once.':'Downloads the APIs.guru catalog on first search. Your search stays on this Mac.';
  };
  function options(items,select,container){
    container.replaceChildren();
    if(!items.length)container.append(node('small','No matches. Try another keyword or paste a JSON endpoint.'));
    for(const item of items.slice(0,30)){
      const button=node('button','');
      button.append(node('strong',item.name||item.id),node('small',item.url));
      button.onclick=()=>select(item);container.append(button);
    }
  }
  function discover(source){
    run('Reading public API definition…',()=>call('discover',{url:source.url}),spec=>{
      const ops=apiOperations(spec,source.url);
      const filter=node('input',''),list=node('div','');
      filter.placeholder='Filter '+ops.length+' HTTPS GET operations';
      filter.setAttribute('aria-label','Filter operations');
      filter.oninput=()=>options(ops.filter(v=>(v.name+' '+v.url).toLowerCase().includes(filter.value.toLowerCase())),review,list);
      el('api-suggestions').hidden=true;
      results.replaceChildren(node('h3',String(spec.info?.title||'Read operations')),filter,list);
      filter.oninput();filter.focus();
    });
  }
  el('api-spec').onclick=()=>discover({url:query.value.trim()});
  el('api-search').onsubmit=e=>{
    e.preventDefault();
    if(!el('api-spec').hidden)return review({url:query.value.trim()});
    run('Searching APIs.guru…',()=>call('directory',{query:query.value.trim()}),data=>{
      el('api-suggestions').hidden=true;
      const list=node('div','');results.replaceChildren(node('h3','Select a definition to read once'),list);
      options(data,discover,list);
    });
  };
  url.oninput=()=>{
    let host='';
    try{host=new URL(url.value.trim()).hostname;}catch{}
    const missing=url.value.match(/\{[^}]*\}/g);
    el('api-preview').disabled=!host||!!missing;
    el('api-destination').textContent=host?'One request to '+host+'. No redirects.':'Enter an HTTPS address.';
    el('api-help').textContent=missing?'Replace '+missing.join(', ')+' in the address.'+(host==='api.adsb.lol'?' Use an ICAO callsign like BAW117.':''):
      host==='api.coinbase.com'?'Edit the pair in the address, for example ETH-EUR.':
      'Use a read-only JSON endpoint. Never put credentials in the address.';
    secret.value='';
  };
  auth.onchange=()=>{
    secret.value='';secret.required=auth.value!=='public';
    el('api-key-wrap').hidden=!secret.required;
  };
  function grant(data){
    stage('grant');ticket=data.ticket;
    const host=new URL(data.url).hostname;
    el('api-origin').textContent=host;
    el('api-detail').textContent='GET '+data.url+' · '+auth.selectedOptions[0].textContent;
    if(!name.value.trim())name.value=host.slice(0,60);
    el('api-grant').textContent='Allow this exact GET while a widget is open, until revoked.'+(secret.required?' Credential saved in Keychain.':'');
    const flight=host==='api.adsb.lol',coin=host==='api.coinbase.com';
    const hints=flight?{'/total':'Aircraft visible','/ac/0/alt_baro':'Altitude (ft)','/ac/0/gs':'Speed (kt)','/ac/0/lat':'Latitude','/ac/0/lon':'Longitude'}:
      coin?{'/data/amount':'Spot price','/data/currency':'Currency'}:{};
    if(flight&&data.values['/total']===0)msg.textContent='No aircraft reporting. Live fields will fill in when this callsign appears.';
    fields.replaceChildren();
    const entries=Object.entries(data.values);
    entries.sort(([a],[b])=>Number(Object.hasOwn(hints,b))-Number(Object.hasOwn(hints,a)));
    for(const [i,[path,value]] of entries.entries()){
      const row=node('div',''),box=node('input',''),label=node('input',''),sample=node('span',value??'—');
      const initial=path.split('/').pop().replace(/[_-]/g,' ').replace(/^./,c=>c.toUpperCase())||'Value';
      box.type='checkbox';box.value=path;box.checked=flight||coin?Object.hasOwn(hints,path):i<3;
      box.setAttribute('aria-label','Show '+(path||'value'));
      label.value=(hints[path]||initial).slice(0,40);label.maxLength=40;
      label.setAttribute('aria-label','Label for '+(path||'value'));
      sample.title=sample.textContent;
      const detail=node('div','');detail.append(sample,node('small',path||'/'));
      row.append(box,label,detail);fields.append(row);
    }
    fields.onchange();
  }
  fields.onchange=()=>{
    const n=fields.querySelectorAll(':checked').length;
    el('api-approve').disabled=!n||n>5;
    for(const box of fields.querySelectorAll('[type=checkbox]'))box.disabled=n>=5&&!box.checked;
  };
  el('api-request').onsubmit=e=>{
    e.preventDefault();
    run('Requesting a sample…',()=>call('preview',{url:url.value.trim(),auth:auth.value,secret:secret.value}),grant);
  };
  el('api-permission').onsubmit=e=>{
    e.preventDefault();
    const selected=[...fields.querySelectorAll(':checked')].map(b=>({path:b.value,label:b.nextElementSibling.value.trim()}));
    run('Saving permission…',()=>call('approve',{ticket,name:name.value.trim(),minutes:Number(el('api-minutes').value),fields:selected,secret:secret.value}),c=>{
      connections.push(c);attach(c);
    });
  };
  const label=block=>widgetCatalog.apiId(block)?connections.find(c=>c.id===widgetCatalog.apiId(block))?.name||'API data':block;
  async function lookup(request){
    if(!connections.length)connections=await call('list').catch(()=>[]);
    if(!Array.isArray(connections))connections=[];
    return connections.find(c=>c.name.toLowerCase()===request.toLowerCase().replace(/^(?:add|show|use) /,'').replace(/ widget$/,''));
  }
  return {show,close,label,lookup};
}
if(typeof module!=='undefined')module.exports={apiSuggestion,apiOperations};
