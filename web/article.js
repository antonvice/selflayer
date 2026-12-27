'use strict';
const $ = id => document.getElementById(id);
const call = (op,args={}) => window.__TAURI__.core.invoke('article_review',{op,...args});
let report, illustration;
function cover() {
  const c=$('style').selectedIndex;
  const g=document.querySelector('canvas').getContext('2d');
  if(c===3 && illustration){g.clearRect(0,0,1200,1200);g.drawImage(illustration,0,0,1200,1200);return;}
  const [base, light, glow]=[['#161734','#a4eeff','#a57dff'],['#073033','#d1ffcb','#2dc3b9'],['#351924','#ffe3a1','#fe7374']][c%3];
  g.fillStyle=base; g.fillRect(0,0,1200,1200);
  const aura=g.createRadialGradient(780,930,5,780,930,780);
  aura.addColorStop(0,glow+'9f'); aura.addColorStop(1,base+'00');
  g.fillStyle=aura; g.fillRect(0,0,1200,1200);
  g.lineWidth=2;
  for(let i=0;i<76;i++){
    g.beginPath();
    g.moveTo(-30,805+i*5);
    g.bezierCurveTo(420,1150-i*8,750,385+i*14,1250,810+i*6);
    g.strokeStyle=i%6===0 ? light+'ce' : glow+'99'; g.stroke();
  }
  g.fillStyle=light; g.font='600 30px -apple-system, sans-serif';
  g.fillText('READING NOTES',76,100);
  g.textAlign='right'; g.fillText(new URL(report.url).hostname,1124,100,630); g.textAlign='left';
  g.fillStyle='#ffffff';
  let size=90, lines;
  do {
    g.font='700 '+size+'px -apple-system, sans-serif';
    lines=[''];
    for(const word of report.title.split(/\s+/)){
      const next=(lines.at(-1)+' '+word).trim();
      if(lines.at(-1) && g.measureText(next).width>1048) lines.push(word);
      else lines[lines.length-1]=next;
    }
    if(lines.length*size*1.12<550) break;
    size-=4;
  }while(size>=34);
  lines.forEach((line,i)=>g.fillText(line,76,185+size*.8+i*size*1.12,1048));
  g.fillStyle=light;g.font='600 30px -apple-system, sans-serif';
  g.fillText('Reality Check   /   '+report.summary,76,1134,1048);
}
function count(){
  const n=Array.from($('draft').value.trim()).length;
  $('count').textContent=n.toLocaleString()+' / 3,000';
  $('copy').disabled=$('linkedin').disabled=!n || n>3000;
}
async function load(){
  const data=await call('read');
  if(!data) return;
  if(report?.report!==data.report) $('draft').value=data.draft;
  report=data;
  $('writer').textContent=data.writer;
  const styles=$('style');
  if(data.image){
    const img=new Image();
    img.src='data:image/png;base64,'+data.image;
    try { await img.decode(); } catch {
      if(report!==data) return;
      styles.selectedIndex=0;
      if(styles.length===4) styles.remove(3);
      $('status').textContent='Unable to display the Studio image. Using the local cover.';
    }
    if(report!==data) return;
    if(img.naturalWidth){
      illustration=img;
      if(styles.length===3) styles.add(new Option('Studio image'));
      styles.selectedIndex=3;
    }
  } else if(styles.length===4){styles.selectedIndex=0;styles.remove(3);}
  $('summary').textContent=data.summary;
  $('sources').textContent='Report stays on this Mac. '+(data.evidence.length ? 'Draft includes public source links.' : 'No public evidence links were available.');
  count();cover();
}
$('draft').oninput=count;
$('style').onchange=cover;
for(const op of ['copy','image','linkedin','report']){
  $(op).onclick=async()=>{
    $(op).disabled=true;
    try {
      const args=op==='image' ? {png:document.querySelector('canvas').toDataURL().split(',')[1]} : {text:$('draft').value};
      await call(op,args);
      $('status').textContent={copy:'Draft copied.',image:'Cover saved in Downloads.',linkedin:'Paste with ⌘V and attach the PNG before posting.',report:'Opened your private report.'}[op];
    } catch(e){ $('status').textContent=String(e); }
    finally { $(op).disabled=false; count(); }
  };
}
window.__TAURI__.event.listen('article-ready',load).then(load).catch(e=>{$('status').textContent=String(e);});
