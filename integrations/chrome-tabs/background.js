'use strict';
const host = 'com.antonvice.whisperpunk.tabs';
const versions = new Map();
let port = null, connectionError = '';

function site(value) {
  try {const u=new URL(value);return ['https:','http:'].includes(u.protocol) ? u.protocol+'//'+u.hostname+'/*' : null;}
  catch {return null;}
}
function safeURL(value) {
  const u=new URL(value);
  if(u.username || u.password)return null;
  return u.origin+u.pathname;
}
function next(id) {
  const token={};
  versions.set(id,token);
  return token;
}
function remove(id) {
  versions.delete(id);
  port?.postMessage({op:'drop',tab:id});
}
async function refresh(tab) {
  const channel=port, id=tab.id, origin=site(tab.url);
  if(!channel || !Number.isInteger(id))return;
  if(!origin || tab.incognito || tab.discarded){remove(id);return;}
  const epoch=next(id);
  const permitted=await chrome.permissions.contains({origins:[origin]});
  if(versions.get(id)!==epoch || channel!==port)return;
  if(!permitted){remove(id);return;}
  try {
    const [result]=await chrome.scripting.executeScript({target:{tabId:id},files:['reader.js']});
    if(versions.get(id)!==epoch || channel!==port || !result?.result)return;
    const entry=result.result;
    if(entry.url!==safeURL(tab.url))return;
    channel.postMessage({op:'put',tab:id,...entry});
  }catch {if(versions.get(id)===epoch)remove(id);}
}
async function synchronize() {
  for(const tab of await chrome.tabs.query({})) {
    if(!port)break;
    await refresh(tab);
  }
}
async function connect() {
  if(port || !(await chrome.permissions.getAll()).origins?.length || port)return;
  const channel=chrome.runtime.connectNative(host);
  port=channel;connectionError='';
  channel.onMessage.addListener(async msg=>{
    if(msg.op!=='focus')return;
    let ok=false;
    try {
      const tab=await chrome.tabs.get(msg.tab);
      const origin=site(tab.url);
      const matches=t=>!t.incognito && !t.discarded && !t.pendingUrl && t.windowId===tab.windowId &&
        t.url===tab.url && safeURL(t.url)===msg.url && port===channel;
      if(origin && matches(tab) && await chrome.permissions.contains({origins:[origin]}) &&
          matches(await chrome.tabs.get(tab.id))){
        const selected=await chrome.tabs.update(tab.id,{active:true});
        if(selected?.active && matches(selected)){
          const win=await chrome.windows.update(tab.windowId,{focused:true});
          const current=await chrome.tabs.get(tab.id);
          ok=win.focused && current.active && matches(current);
        }
      }
    }catch {}
    if(port===channel)channel.postMessage({op:'focused',tab:msg.tab,request:msg.request,ok});
  });
  channel.onDisconnect.addListener(()=>{
    connectionError=chrome.runtime.lastError?.message || '';
    if(port!==channel)return;
    versions.clear();port=null;
    chrome.permissions.getAll().then(p=>{
      if(p.origins?.length)chrome.alarms.create('reconnect',{delayInMinutes:1});
    });
  });
  await synchronize();
}
chrome.tabs.onUpdated.addListener((id,change,tab)=>{
  if(change.url || change.status==='loading' || change.discarded)remove(id);
  if(tab.status==='complete' && (change.url || change.status || change.title))refresh(tab);
});
chrome.tabs.onRemoved.addListener(remove);
chrome.tabs.onReplaced.addListener((added,removed)=>{remove(removed);chrome.tabs.get(added).then(refresh).catch(()=>{});});
chrome.permissions.onAdded.addListener(()=>{if(port)synchronize();else connect();});
chrome.permissions.onRemoved.addListener(async()=>{
  // Invalidate pending captures before checking which grants survived.
  for(const id of Array.from(versions.keys()))remove(id);
  if((await chrome.permissions.getAll()).origins?.length){await synchronize();}
  else {port?.disconnect();port=null;chrome.alarms.clear('reconnect');}
});
chrome.runtime.onMessage.addListener((message,sender,respond)=>{
  if(message.op==='status' && !sender.tab){respond({connected:Boolean(port),error:connectionError});return;}
  if(message.op==='changed' && sender.tab && versions.has(sender.tab.id)){
    chrome.tabs.get(sender.tab.id).then(refresh).catch(()=>{});
  }
});
chrome.alarms.onAlarm.addListener(alarm=>{if(alarm.name==='reconnect')connect();});
chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
connect();
