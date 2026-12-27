// Native macOS click-through is limited to the answer, never its controls.
(function(root) {
  function regions(document, width, height) {
    const result = [];
    for (const element of document.querySelectorAll('button,input,textarea,select,summary')) {
      if (!element.getClientRects().length) continue;
      const rect = element.getBoundingClientRect();
      let left=Math.max(0,rect.left), top=Math.max(0,rect.top), right=Math.min(width,rect.right), bottom=Math.min(height,rect.bottom);
      const pane=element.closest('#messages,#history-list');
      if(pane) {
        const clip=pane.getBoundingClientRect();
        left=Math.max(left,clip.left); right=Math.min(right,clip.right);
        top=Math.max(top,clip.top); bottom=Math.min(bottom,clip.bottom);
      }
      if(right>left && bottom>top)result.push({x:left,y:top,width:right-left,height:bottom-top});
    }
    for (const id of ['messages','history-list']) {
      const pane=document.getElementById(id);
      if(pane && pane.getClientRects().length && pane.scrollHeight>pane.clientHeight) {
        const rect=pane.getBoundingClientRect();
        const left=Math.max(0,rect.right-16), top=Math.max(0,rect.top), right=Math.min(width,rect.right), bottom=Math.min(height,rect.bottom);
        if(right>left && bottom>top)result.push({x:left,y:top,width:right-left,height:bottom-top});
      }
    }
    return result;
  }
  function track(document, window, invoke) {
    if (!root.ResizeObserver || !root.MutationObserver) return;
    let scheduled=false, previous='';
    function schedule() {
      if(scheduled)return;
      scheduled=true;
      setTimeout(()=>{
        scheduled=false;
        const controls=regions(document,window.innerWidth,window.innerHeight), key=JSON.stringify(controls);
        if(key===previous)return;
        previous=key;
        invoke('response_hit_regions',{regions:controls}).catch(()=>{previous='';});
      },0);
    }
    new root.ResizeObserver(schedule).observe(document.getElementById('chat'));
    new root.MutationObserver(schedule).observe(document.getElementById('chat'),{subtree:true,childList:true,attributes:true});
    document.addEventListener('scroll',schedule,true);
    window.addEventListener('resize',schedule);
    schedule();
  }
  root.responseInput={regions,track};
})(typeof globalThis==='undefined'?window:globalThis);
