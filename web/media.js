'use strict';
(()=>{
 const $=id=>document.getElementById(id),invoke=window.__TAURI__.core.invoke;
 function section(tab){
   for(const [key,id] of [['models','inventory-view'],['media','media-view'],['generate','engine-jobs']]){
     $(id).hidden=key!==tab;$(key+'-tab').setAttribute('aria-pressed',String(key===tab));
   }
   document.dispatchEvent(new Event('engine-view'));
 }
 for(const key of ['models','media','generate'])$(key+'-tab').onclick=()=>section(key);
 $('voice-settings').onclick=()=>invoke('launcher_open_widget',{id:'preferences'}).catch(e=>{$('status').textContent=String(e);});
 $('media-kind').onchange=()=>{const kind=$('media-kind').value;$('media-question').hidden=kind==='audio';$('media-answer').textContent='';
   $('media-hint').textContent={audio:'Nemotron · clips up to two minutes',image:'Compact 4B · local vision',video:'Compact 4B · four sampled frames'}[kind];};
 $('choose-media').onclick=async()=>{
   const kind=$('media-kind').value;
   $('choose-media').disabled=$('media-kind').disabled=true;$('media-answer').textContent='Working locally…';
   try{const answer=await invoke('engine_media',{kind,question:$('media-question').value});$('media-answer').textContent=answer?.text||'';}
   catch(e){$('media-answer').textContent=String(e);}finally{$('choose-media').disabled=$('media-kind').disabled=false;}
 };
})();
