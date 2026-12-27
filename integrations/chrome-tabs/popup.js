'use strict';
(async()=>{
  const button=document.querySelector('#toggle'), status=document.querySelector('#status');
  const [tab]=await chrome.tabs.query({active:true,currentWindow:true});
  if(!tab?.url || tab.incognito || !/^https?:\/\//.test(tab.url)){
    status.textContent='Open a web page to choose a site.';return;
  }
  const url=new URL(tab.url), origins=[url.protocol+'//'+url.hostname+'/*'];
  document.querySelector('#site').textContent=url.hostname;
  let granted=await chrome.permissions.contains({origins});
  function paint(){button.textContent=granted?'Stop indexing this site':'Index this site';button.disabled=false;}
  async function state(){
    const reply=await chrome.runtime.sendMessage({op:'status'});
    status.textContent=granted?(reply?.connected?'Open pages are searchable on this Mac.':'Waiting for Selflayer.'):
      'Only sites you choose appear in Selflayer search.';
    if(granted && !reply?.connected && reply?.error)status.title=reply.error;
  }
  button.onclick=async()=>{
    button.disabled=true;
    try{
      if(granted)await chrome.permissions.remove({origins});else await chrome.permissions.request({origins});
      granted=await chrome.permissions.contains({origins});paint();await state();
    }catch{paint();status.textContent='Chrome could not change this site’s access.';}
  };
  paint();await state();
})().catch(()=>{document.querySelector('#status').textContent='Open a web page to choose a site.';});
