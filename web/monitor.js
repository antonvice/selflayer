'use strict';
function punkMonitor(root, request) {
  const get = id => root.querySelector('#'+id);
  const cells = [...root.querySelectorAll('.resource')];
  const rows = get('process-rows'), sort = get('process-sort');
  const fmt = (value, unit, digits=0) => Number.isFinite(value) ? value.toFixed(digits)+unit : '—';
  const gb = n => Number.isFinite(n) ? fmt(n/2**30,' GiB',1) : '—';
  const pct = (n,total) => Number.isFinite(n) && total>0 ? 100*n/total : null;
  let active=false, waiting=false, timer, generation=0, sample=null, byRam=false, containersOnly=false;
  function metric(cell,value,detail,percent) {
    cell.querySelector('strong').textContent=value;
    cell.querySelector('small').textContent=detail;
    const meter=cell.querySelector('i');
    meter.style.setProperty('--fill',Math.min(100,Math.max(0,percent||0))+'%');
  }
  function paint() {
    const s=sample || {}, ram=pct(s.ram,s.ramTotal);
    metric(cells[0],fmt(s.cpu,'%'), 'Load '+fmt(s.load,'',1), s.cpu);
    metric(cells[1],fmt(ram,'%'), gb(s.ram)+' used',ram);
    metric(cells[2],Number.isFinite(s.diskRate)?fmt(s.diskRate/2**20,' MiB/s',1):'—',gb(s.diskFree)+' free',pct(s.diskTotal-s.diskFree,s.diskTotal));
    metric(cells[3],fmt(s.gpu,'%'), 'GPU activity',s.gpu);
    get('process-heading').textContent=containersOnly?'Top containers':'Top processes';
    get('docker-status').setAttribute('aria-pressed',String(containersOnly));
    get('docker-status').title=containersOnly?'Show all processes':'Show Docker containers only';
    get('docker-status').textContent=s.docker?'Docker · '+s.docker:'';
    sort.textContent=byRam?'Memory ↓':'CPU ↓';
    sort.title=byRam?'Show top five by CPU':'Show top five by memory';
    rows.replaceChildren();
    for (const item of s[(containersOnly?"docker":"by")+(byRam?"RAM":"CPU")]||[]) {
      const row=document.createElement('div');
      row.className='process-row';
      for (const [cls,value] of [['proc-name',item.name],['proc-detail',item.detail],['proc-cpu',fmt(item.cpu,'%',1)],['proc-mem',item.ram<2**30?fmt(item.ram/2**20,' MiB'):gb(item.ram)]]) {
        const field=document.createElement('span');field.className=cls;field.textContent=value;row.append(field);
      }
      row.title=item.name+' · '+item.detail; rows.append(row);
    }
    if (!rows.childElementCount) rows.textContent=!sample?'Reading activity…':containersOnly?'No container samples':s.processesOK?'No matching processes':'Process list unavailable';
  }
  get('docker-status').onclick=()=>{containersOnly=!containersOnly;paint();};
  // Mouse inspection keeps the search field ready for typing. Tab still focuses the buttons.
  for (const button of [sort,get('docker-status')]) button.onmousedown=event=>event.preventDefault();
  sort.onclick=()=>{byRam=!byRam;paint();};
  async function refresh() {
    if(!active || waiting)return;
    waiting=true;
    const id=generation;
    try {
      const value=await request();
      if(active && generation===id){sample=value;paint();}
    } catch {
      if(active && generation===id){sample=null;paint();rows.textContent='Activity unavailable';}
    } finally {
      waiting=false;
      if(active)timer=setTimeout(refresh,generation!==id?0:3000);
    }
  }
  return (show)=>{
    if(active===show)return;
    active=show;root.hidden=!show;++generation;clearTimeout(timer);
    if(show){sample=null;paint();refresh();}
  };
}
