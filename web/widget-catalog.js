'use strict';
// The model proposes names, never markup, URLs, API methods or executable code.
const widgetCatalog=(()=>{
  const key='selflayer.widgets.v1';
  const sources={Clock:'time',Weather:'forecast',Hourly:'forecast',Calendar:'agenda',
    CPU:'mac',Memory:'mac',GPU:'mac',Disk:'mac',Processes:'mac'};
  const unitNames=['Auto','°C','°F'];
  const apiId=block=>/^api-([0-9a-f]{32})$/.exec(block)?.[1];
  function validate(raw){
    const blocks=raw?.blocks;
    if(!Array.isArray(blocks)||!blocks.length||blocks.length>5||new Set(blocks).size!==blocks.length||
        blocks.some(b=>typeof b!=='string'||(!Object.hasOwn(sources,b)&&!apiId(b))))return null;
    const title=typeof raw.title==='string'&&raw.title.trim();
    if(!title||title.length>60||!unitNames.includes(raw.unit))return null;
    const city=raw.city;
    if(city!==null&&(!city||typeof city.name!=='string'||!city.name||city.name.length>160||
       !Number.isFinite(city.latitude)||Math.abs(city.latitude)>90||!Number.isFinite(city.longitude)||Math.abs(city.longitude)>180))return null;
    const place=city&&{name:city.name,latitude:city.latitude,longitude:city.longitude};
    return {title,blocks,unit:raw.unit,city:blocks.some(b=>sources[b]==='forecast')?place:null};
  }
  function read(){
    const saved=JSON.parse(localStorage.getItem(key)||'[]');
    if(!Array.isArray(saved))throw Error('The widget library is unreadable.');
    return saved.map(item=>{
      const plan=validate(item);
      if(!plan||typeof item.id!=='string'||!/^[a-z0-9-]{1,48}$/.test(item.id))throw Error('A saved widget is invalid.');
      return {...plan,id:item.id};
    });
  }
  // A damaged library must not disable ordinary search or Live.
  function list(){
    try{return read();}catch{return [];}
  }
  function save(item){
    const plan=validate(item);
    if(!plan)throw Error('Check the widget name and sections.');
    const all=read(), id=item.id||crypto.randomUUID();
    localStorage.setItem(key,JSON.stringify([{...plan,id},...all.filter(w=>w.id!==id)]));
    return id;
  }
  // A2UI 1.0, Selflayer's read-only catalog. Recreate a surface on layout changes.
  function surface(plan){
    const parts=plan.blocks.map(block=>({id:block,component:apiId(block)?'Connector':block,data:{'@path':'/'+(sources[block]||block)}}));
    return {version:'1.0',createSurface:{surfaceId:plan.id||'preview',catalogId:'urn:selflayer:widgets:1',
      components:[{id:'root',component:'Column',children:parts.map(p=>p.id)},...parts]}};
  }
  function field(tag,text,cls){
    const el=document.createElement(tag);el.textContent=text;if(cls)el.className=cls;return el;
  }
  function metric(el,block,data){
    const value={CPU:data.cpu,GPU:data.gpu,Memory:data.ramTotal?100*data.ram/data.ramTotal:null,
      Disk:data.diskTotal?100*(1-data.diskFree/data.diskTotal):null}[block];
    el.className='widget-metric';
    el.append(field('span',block),field('b',Number.isFinite(value)?Math.round(value)+'%':'—'));
    if(Number.isFinite(value)){
      const meter=document.createElement('meter');meter.max=100;meter.value=value;
      meter.setAttribute('aria-label',block+' usage');el.append(meter);
    }
  }
  function render(el,block,data,prefs){
    el.replaceChildren();
    if(block==='Connector'){
      el.append(field('b',data.name));
      for(const {label,value} of data.rows){
        const line=field('div','','widget-line');
        line.append(field('span',label),field('strong',value??'—'));
        line.title=label+' · '+(value??'No data');
        el.append(line);
      }
      const stamp=new Date(data.updated*1000).toLocaleTimeString([],{hour:'numeric',minute:'2-digit'});
      el.append(field('small',data.host+' · '+stamp));
    }else if(block==='Clock'){
      const date=new Date(data);
      el.append(field('strong',date.toLocaleTimeString([],{hour:'numeric',minute:'2-digit'})),
        field('span',date.toLocaleDateString([],{weekday:'long',month:'short',day:'numeric'})));
    }else if(block==='Calendar'||block==='Processes'){
      const calendar=block==='Calendar',rows=calendar?data.rows:data.byCPU;
      el.append(field('b',calendar?'Up next':'Top processes'));
      if(calendar&&data.access!=='ready')el.append(field('p','Type calendar: in Punk Bar to allow access.'));
      else if(!rows?.length)el.append(field('p',calendar?'No upcoming events':'No process samples'));
      else for(const row of rows.slice(0,3)){
        const line=field('div','','widget-line');
        line.append(field('span',row.name),field('small',calendar?row.preview:Math.round(row.cpu)+'%'));
        el.append(line);
      }
    }else if(sources[block]==='forecast'){
      const card=island.forecast(data,{...prefs,hours:true});
      if(block==='Hourly')card.firstElementChild.remove();
      else card.querySelector('.hours')?.remove();
      el.append(card);
    }else metric(el,block,data);
  }
  function mount(host,item){
    const plan=validate(item);
    if(!plan)throw Error('Invalid widget layout.');
    const {surfaceId,components}=surface({...plan,id:item.id}).createSurface;
    const slots=new Map(), root=field('div','','widget-surface');
    host.replaceChildren(root);
    let group;
    for(const id of components[0].children){
      const part=components.find(c=>c.id===id), metric=['CPU','Memory','GPU','Disk'].includes(part.component);
      if(metric&&!group){group=field('div','','metric-group');root.append(group);}
      if(!metric)group=null;
      const slot=field('div','Loading…','widget-part');
      slot.dataset.block=id;
      (group||root).append(slot);
      const path=part.data['@path'];
      if(!slots.has(path))slots.set(path,[]);
      slots.get(path).push({slot,block:part.component});
    }
    let disposed=false;
    const pending=new Set(), revoked=new Set();
    const invoke=window.__TAURI__.core.invoke;
    function update({updateDataModel:change}){
      if(disposed||change.surfaceId!==surfaceId)return;
      for(const {slot,block} of slots.get(change.path))render(slot,block,change.value,plan);
    }
    async function refresh(path,authorize=false,force=false){
      const targets=slots.get(path);
      if(!targets||disposed||pending.has(path)||revoked.has(path))return;
      pending.add(path);
      try{
        const id=apiId(path.slice(1));
        const data=id?await invoke('widget_connector',{action:{op:'read',id}}):await {
          '/time':()=>Date.now(),
          '/forecast':()=>invoke('island_weather',{city:plan.city,authorize,refresh:force}),
          '/mac':()=>invoke('launcher_monitor'),
          '/agenda':()=>invoke('launcher_calendar',{query:'',authorize:false})
        }[path]();
        if(!revoked.has(path))update({version:'1.0',updateDataModel:{surfaceId,path,value:data}});
      }catch(e){
        if(disposed)return;
        const [first,...rest]=targets;
        for(const {slot} of rest)slot.replaceChildren();
        if(path==='/forecast')island.failure(first.slot,e,ask=>refresh(path,ask,true));
        else if(first.block==='Connector')first.slot.textContent=String(e).startsWith('Connection revoked')?'Disconnected · Choose a source in Widgets.':'API unavailable · Check the connection in Widgets.';
        else first.slot.textContent='Unable to load '+first.block+'.';
      }finally{pending.delete(path);}
    }
    // Refresh only mounted, visible data sources. A layout never starts a model or a workflow.
    const interval={'/time':15000,'/forecast':900000,'/mac':5000,'/agenda':60000};
    const timers=[];
    for(const path of slots.keys()){
      refresh(path);
      timers.push(setInterval(()=>{if(!document.hidden&&host.isConnected)refresh(path);},interval[path]||60000));
    }
    function disconnect(e){
      if(e.key!=='selflayer.revoked')return;
      const path='/api-'+e.newValue;
      revoked.add(path);
      for(const {slot} of slots.get(path)||[])slot.textContent='Disconnected · Choose a source in Widgets.';
    }
    window.addEventListener('storage',disconnect);
    return ()=>{disposed=true;timers.forEach(clearInterval);window.removeEventListener('storage',disconnect);};
  }
  return {key,sources,validate,list,save,surface,mount,apiId};
})();
if(typeof module!=='undefined')module.exports=widgetCatalog;
