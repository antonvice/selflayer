'use strict';

function makeCatalogEditor(request, notify) {
  const byId=id=>document.getElementById(id);
  const dialog=byId('catalog-editor'), form=byId('catalog-form'), fields=byId('catalog-fields');
  const feedback=byId('catalog-feedback'), submit=byId('catalog-submit'), close=byId('catalog-close');
  let saving=false, session=0, collect, afterSave, kind;
  const call=edit=>request({op:'hermes',action:kind,edit});
  const input=(tag='input')=>document.createElement(tag);
  function labeled(parent,title,control){
    const label=input('label'),span=input('span');
    span.textContent=title;label.append(span,control);parent.append(label);return control;
  }
  function required(label,tag='input'){
    const element=labeled(fields,label,input(tag));element.required=true;return element;
  }
  function end(){session++;dialog.close();fields.replaceChildren();collect=null;feedback.textContent='';}
  close.onclick=()=>{if(!saving)end();};
  dialog.oncancel=e=>{e.preventDefault();if(!saving)end();};
  async function perform(edit){
    if(saving)return;
    saving=true;const controls=[...form.elements].map(el=>[el,el.disabled]);
    controls.forEach(([el])=>el.disabled=true);
    feedback.textContent=edit.op==='install_skill'?'Downloading and checking the skill…':'Applying…';
    try{
      const result=await call(edit);
      end();notify(result.notice);await afterSave();
    }catch(e){feedback.textContent=String(e);}
    finally{saving=false;controls.forEach(([el,disabled])=>el.disabled=disabled);}
  }
  form.onsubmit=e=>{e.preventDefault();if(collect)perform(collect());};

  function toolForm(name,providers){
    if(!providers.length){feedback.textContent='Hermes lists no provider settings for this toolset.';return;}
    const select=labeled(fields,'Provider',input('select'));
    for(const p of providers)select.add(new Option(p.name,p.name,false,p.active));
    const params=input('div');params.className='stack';fields.append(params);
    function render(){
      params.replaceChildren();
      const provider=providers.find(p=>p.name===select.value);
      const capability=provider.capabilities?.length ? labeled(params,'Use for',input('select')) : null;
      for(const item of provider.capabilities||[])capability.add(new Option(item,item));
      const values=provider.fields.map(field=>{
        const entry=labeled(params,field.label,input());entry.type='password';entry.autocomplete='off';
        entry.placeholder=field.configured?'Configured · leave blank to keep':'Enter value';
        return [field.key,entry];
      });
      if(provider.setup){
        const install=input('button');install.type='button';install.textContent='Run provider setup';
        install.onclick=()=>perform({op:'run_setup',name,provider:provider.name});params.append(install);
      }
      collect=()=>({op:'save_setup',name,provider:provider.name,capability:capability?.value||null,
        fields:Object.fromEntries(values.filter(([,el])=>el.value.trim()).map(([key,el])=>[key,el.value]))});
    }
    select.onchange=render;render();
    submit.textContent='Save setup';submit.hidden=false;
  }
  async function show(surface,operation,name,refresh){
    if(dialog.open)return;
    const ticket=++session;kind=surface;afterSave=refresh;collect=null;
    fields.replaceChildren();feedback.textContent='';submit.hidden=true;
    byId('catalog-title').textContent={create_skill:'New skill',install_skill:'Install by link',read_skill:name,tool_setup:name+' setup'}[operation];
    dialog.showModal();
    if(operation==='create_skill'){
      const slug=required('Skill name');slug.placeholder='meeting-notes';
      const description=required('Description');description.placeholder='When should Hermes use this skill?';
      const body=required('Instructions','textarea');body.rows=9;
      collect=()=>({op:operation,name:slug.value.trim(),content:'---\nname: '+JSON.stringify(slug.value.trim())+'\ndescription: '+JSON.stringify(description.value.trim())+'\n---\n\n'+body.value.trim()+'\n'});
      submit.textContent='Create skill';submit.hidden=false;slug.focus();return;
    }
    if(operation==='install_skill'){
      const url=required('Skill link');url.type='url';url.placeholder='GitHub, skills.sh, or a direct SKILL.md link';
      collect=()=>({op:operation,url:url.value.trim()});submit.textContent='Install skill';submit.hidden=false;url.focus();return;
    }
    feedback.textContent='Reading Hermes…';
    try{
      const data=await call({op:operation,name});if(ticket!==session)return;
      feedback.textContent='';
      if(operation==='tool_setup'){toolForm(name,data.providers);return;}
      const body=required('SKILL.md','textarea');body.rows=15;body.spellcheck=false;body.value=data.content;
      collect=()=>({op:'save_skill',name,revision:data.revision,content:body.value});
      submit.textContent='Save skill';submit.hidden=false;
    }catch(e){if(ticket===session)feedback.textContent=String(e);}
  }
  return {show};
}
