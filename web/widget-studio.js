'use strict';
function createStudio(){
  const catalog=widgetCatalog, status=el('studio-status'), prompt=el('widget-prompt'), name=el('widget-name');
  const examples=[
    ['Local weather','Weather',['Weather','Hourly']],
    ['Morning briefing','Morning briefing',['Clock','Weather','Calendar']],
    ['Mac load','Mac load',['CPU','Memory','GPU','Disk','Processes']]
  ];
  const credit=el('sample-credit'), content=el('sample-content'), pin=el('pin-widget');
  let draft, savedId, generation=0, dispose, proposed;
  const api=createConnections(addSource);
  function addSource(c){
    const block='api-'+c.id;
    if(!el('builder').hidden&&draft){
      if(draft.blocks.includes(block)){status.textContent='Already in this widget.';return;}
      apply({...draft,blocks:[...draft.blocks,block]});
    }else view('builder',{example:{title:c.name,blocks:[block],unit:'Auto',city:null}});
  }
  el('api-manage').onclick=()=>api.show();
  el('api-add').onclick=()=>api.show({term:prompt.value.trim()});
  function stop(){
    if(el('api').open)api.close();
    generation++;dispose?.();dispose=null;
  }
  function gallery(){
    const saved=catalog.list(), holder=el('my-widgets');
    holder.replaceChildren();
    holder.hidden=!saved.length;
    if(!saved.length)return;
    if(saved.some(item=>item.blocks.some(catalog.apiId))){
      const id=generation;
      api.lookup('').then(()=>{
        if(id!==generation)return;
        holder.querySelectorAll('button span').forEach((span,i)=>span.textContent=saved[i].blocks.map(api.label).join(' · '));
      });
    }
    holder.append(node('h2','Your widgets'));
    for(const item of saved){
      const button=node('button','');
      button.append(node('strong',item.title),node('span',item.blocks.map(api.label).join(' · ')));
      if(item.id===island.settings().mode)button.append(node('small','On island'));
      button.onclick=()=>view('builder',{saved:item.id});
      holder.append(button);
    }
  }
  function busy(value){
    el('compose').disabled=value;
    el('api-add').disabled=value||draft?.blocks.length>=5;
    el('save-widget').disabled=value||!draft||!name.value.trim();
    el('widget-form').setAttribute('aria-busy',String(value));
    el('compose').textContent=value?'Designing…':draft?'Apply changes':'Build preview';
    el('layout-controls').inert=value;
    prompt.readOnly=value;
  }
  function render(plan){
    stop();
    proposed=null;
    el('choose-city').hidden=true;
    status.textContent='';
    draft=plan;
    content.replaceChildren();
    el('layout-controls').hidden=!draft;
    el('builder').querySelector('.examples').hidden=!!draft;
    el('widget-form').querySelector('label').textContent=draft?'What should change?':'Describe your widget';
    prompt.placeholder=draft?'Add my next meetings, remove the clock…':'Show local weather, then my next meeting';
    el('sample-name').textContent=draft?.title||'Preview';
    credit.hidden=!draft?.blocks.some(b=>catalog.sources[b]==='forecast');
    if(draft){
      name.value=draft.title;
      const add=el('add-block');
      add.replaceChildren(new Option('+ Add section',''));
      add.disabled=draft.blocks.length>=5;
      if(add.disabled)add.options[0].textContent='5 sections max';
      for(const block of Object.keys(catalog.sources)){
        if(!draft.blocks.includes(block))add.add(new Option(block,block));
      }
      el('widget-unit').hidden=credit.hidden;
      el('widget-unit').value=draft.unit;
      dispose=catalog.mount(content,draft);
      el('block-list').replaceChildren(...draft.blocks.map((block,i)=>{
        const row=node('div','');
        row.append(node('span',api.label(block)));
        for(const [label,title,action,disabled] of [
          ['↑','Move '+api.label(block)+' up',b=>b.splice(i-1,0,...b.splice(i,1)),i===0],
          ['↓','Move '+api.label(block)+' down',b=>b.splice(i+1,0,...b.splice(i,1)),i===draft.blocks.length-1],
          ['×','Remove '+api.label(block),b=>b.splice(i,1),draft.blocks.length===1]]){
          const btn=node('button',label);btn.title=title;btn.setAttribute('aria-label',title);btn.disabled=disabled;
          btn.onclick=()=>{const blocks=draft.blocks.slice();action(blocks);render({...draft,blocks});};
          row.append(btn);
        }
        return row;
      }));
    }else{
      content.append(node('p','Describe a widget or pick a starting point.'));
    }
    busy(false);
  }
  function apply(plan){
    const valid=catalog.validate(plan);
    if(!valid){status.textContent='Choose up to five sections from weather, clock, calendar and Mac activity.';return;}
    prompt.value='';
    render(valid);
  }
  async function compose(){
    const request=prompt.value.trim();
    if(!request||el('compose').disabled)return;
    if(!draft&&/^(?:(?:i want|make|create|show me) )?(?:a )?(?:local )?wea?ther(?: widget)?[.!?]?$/i.test(request)){
      apply({title:'Weather',blocks:['Weather','Hourly'],unit:'Auto',city:null});return;
    }
    const id=++generation;
    const source=apiSuggestion(request);
    if(source&&/https?:\/\//i.test(request)){
      prompt.value='';
      if(draft?.blocks.length>=5){status.textContent='Remove a section to connect another source.';return;}
      api.show(/openapi|swagger/i.test(request)?{term:source.url}:source);return;
    }
    if(!draft||draft.blocks.length<5){
      const saved=await api.lookup(request);
      if(id!==generation)return;
      if(saved){addSource(saved);return;}
      if(source){api.show(source);return;}
      if(/^api:/i.test(request)){api.show({term:request.slice(4).trim()});return;}
    }
    el('choose-city').hidden=true;
    busy(true);
    status.textContent='Asking local Qwen for a layout…';
    try{
      const previous=draft?{title:draft.title,blocks:draft.blocks,city:draft.city?.name||'',unit:draft.unit}:null;
      const result=await invoke('widget_plan',{request,previous});
      if(id!==generation)return;
      const plan=catalog.validate({title:result.title,blocks:result.blocks,unit:result.unit||'Auto',city:null});
      if(!plan||plan.blocks.some(b=>catalog.apiId(b)&&!previous?.blocks.includes(b))){
        if(typeof result.search==='string'&&result.search.trim()&&(!draft||draft.blocks.length<5)){
          api.show({term:result.search.trim().slice(0,80)});return;
        }
        status.textContent='No matching layout. Choose Connect API to find another source.';
        return;
      }
      if(!/°[fc]|fahrenheit|celsius|цельси|фаренгейт/i.test(request))plan.unit=previous?.unit||'Auto';
      if(result.city&&plan.blocks.some(b=>catalog.sources[b]==='forecast')){
        if(result.city===previous?.city)plan.city=draft.city;
        else{
          proposed=plan;
          el('choose-city').hidden=false;
          el('city-matches').replaceChildren();
          el('widget-city').value=String(result.city).slice(0,80);
          status.textContent='Confirm the city to look up with Open-Meteo.';
          return;
        }
      }
      apply(plan);
    }catch{if(id===generation)status.textContent='Local design unavailable. Check Unsloth Studio and Qwen 4B, or use a starting point.';}
    finally{if(id===generation)busy(false);}
  }
  el('widget-place').onsubmit=async e=>{
    e.preventDefault();
    const id=++generation, matches=el('city-matches');
    matches.textContent='Finding cities…';
    try{
      const rows=await invoke('weather_places',{query:el('widget-city').value.trim()});
      if(id!==generation)return;
      matches.textContent=rows.length?'':'Try a nearby city.';
      for(const city of rows){
        const button=node('button',city.name);
        button.onclick=()=>apply({...proposed,city});
        matches.append(button);
      }
    }catch{if(id===generation)matches.textContent='City search unavailable.';}
  };
  function open({saved,prompt:text,example}={}){
    savedId=saved;
    pin.checked=!!saved&&saved===island.settings().mode;
    el('remove-widget').hidden=!saved;
    el('builder-heading').textContent=saved?'Edit widget':'New widget';
    prompt.value=text||'';
    render(saved?catalog.list().find(w=>w.id===saved):example);
    if(draft?.blocks.some(catalog.apiId)){
      const id=generation;
      api.lookup('').then(()=>{
        if(id!==generation)return;
        el('block-list').querySelectorAll('span').forEach((span,i)=>span.textContent=api.label(draft.blocks[i]));
      });
    }
    if(text)compose();
    else if(!draft)prompt.focus();
  }
  el('quick-build').onsubmit=e=>{
    e.preventDefault();view('builder',{prompt:el('description').value.trim()});el('description').value='';
  };
  for(const holder of document.querySelectorAll('.examples')){
    for(const [label,title,blocks] of examples){
      const button=node('button',label);button.type='button';
      button.onclick=()=>view('builder',{example:{title,blocks,unit:'Auto',city:null}});
      holder.append(button);
    }
  }
  el('add-block').onchange=e=>{
    if(e.target.value)render({...draft,blocks:[...draft.blocks,e.target.value]});
  };
  el('widget-unit').onchange=e=>render({...draft,unit:e.target.value});
  name.oninput=()=>{
    draft.title=name.value.trim();
    el('sample-name').textContent=draft.title||'Preview';
    busy(false);
  };
  el('widget-form').onsubmit=e=>{e.preventDefault();compose();};
  prompt.onkeydown=e=>{
    if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();el('widget-form').requestSubmit();}
  };
  function finish(id){
    const config=island.settings();
    if((id&&pin.checked)||(savedId&&savedId===config.mode)){
      config.mode=id&&pin.checked?id:'Weather';
      localStorage.setItem(island.key,JSON.stringify(config));
    }
    view('widgets');
  }
  el('save-widget').onclick=()=>{
    try{finish(catalog.save({...draft,id:savedId}));}
    catch{status.textContent='Couldn’t save this layout. Check the name and local storage.';}
  };
  el('remove-widget').onclick=()=>el('delete-widget').showModal();
  el('delete-widget').onclose=()=>{
    const dlg=el('delete-widget');
    if(dlg.returnValue!=='delete'||!savedId)return;
    dlg.returnValue='';
    localStorage.setItem(catalog.key,JSON.stringify(catalog.list().filter(w=>w.id!==savedId)));
    finish(null);
  };
  credit.onclick=()=>invoke('launcher_open_url',{url:'https://open-meteo.com/'});
  return {open,stop,gallery};
}
