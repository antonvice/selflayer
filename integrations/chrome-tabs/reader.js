(() => {
  // The observer signals a change. Reading still goes through the extension's current site grant.
  if(!globalThis.whisperpunkObserver && document.body) {
    let timer;
    const observer=new MutationObserver(()=>{
      if(timer)return;
      timer=setTimeout(()=>{
        timer=0;
        chrome.runtime.sendMessage({op:'changed'}).catch(()=>observer.disconnect());
      },1800);
    });
    observer.observe(document.body,{childList:true,subtree:true,characterData:true});
    globalThis.whisperpunkObserver=observer;
  }
  const root=document.querySelector('main,article,[role=main]') || document.body;
  if(!root || location.username || location.password)return null;
  const excluded='input,textarea,select,button,script,style,noscript,svg,form,[contenteditable]:not([contenteditable=false]),[role=textbox],[hidden],[inert],[aria-hidden=true]';
  const walker=document.createTreeWalker(root,NodeFilter.SHOW_ELEMENT|NodeFilter.SHOW_TEXT,{
    acceptNode(node) {
      if(node.nodeType===Node.ELEMENT_NODE) {
        if(node.matches(excluded))return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_SKIP;
      }
      return NodeFilter.FILTER_ACCEPT;
    }
  });
  let text='', node, scanned=0;
  if(!root.closest(excluded))while(scanned++<16000 && text.length<12000 && (node=walker.nextNode())) {
    const part=node.textContent.trim();
    if(part && node.parentElement?.checkVisibility({visibilityProperty:true,opacityProperty:true}))
      text+=' '+part.slice(0,12000-text.length);
  }
  return {name:document.title.slice(0,240),url:location.origin+location.pathname,text:text.trim()};
})();
