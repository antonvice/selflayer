// Shared by the hover panel and its editable preview in Widgets.
const island = (() => {
  const key='selflayer.island';
  function settings(){
    let prefs;
    try { prefs=JSON.parse(localStorage.getItem(key)); } catch {}
    return {mode:'Weather',unit:'Auto',city:null,hours:true,...prefs};
  }
  function fahrenheit(unit){
    if(unit!=='Auto')return unit==='°F';
    const region=new Intl.Locale(navigator.language).maximize().region;
    return ['US','BS','BZ','KY','PW','FM','MH','LR'].includes(region);
  }
  function sky(code,day){
    if(code===0)return [day?'Clear skies':'Clear night',day?'sun':'moon'];
    if(code<=2)return [code===1?'Mostly clear':'Partly cloudy',day?'part':'night'];
    if(code===3)return ['Overcast','cloud'];
    if(code<=48)return ['Fog','fog'];
    if(code<=57)return ['Drizzle','rain'];
    if(code<=67)return [code>=66?'Freezing rain':'Rain','rain'];
    if(code<=77||code===85||code===86)return ['Snow','snow'];
    if(code<=82)return ['Showers','rain'];
    return ['Thunderstorms','storm'];
  }
  function icon(type){
    const sun='<circle cx="20" cy="20" r="9" fill="#ffd37c" stroke="none"/><path stroke="#ffd783" d="M20 4v3m0 26v3M4 20h3m26 0h3M9 9l2 2m18 18 2 2M9 31l2-2m18-18 2-2"/>';
    const moon='<path fill="#ffebbb" stroke="none" d="M22 6a14 14 0 1 0 12 20A15 15 0 0 1 22 6"/>';
    const cloud='<path fill="currentColor" stroke="none" d="M10 28a7.5 7.5 0 0 1-.7-15A10.4 10.4 0 0 1 29 15a6.5 6.5 0 0 1 1 13Z"/>';
    const under={rain:'<path stroke="#90dfff" d="M12 31l-2 4m10-4-2 5m10-5-2 4"/>',snow:'<path d="M12 33h.1m8 2h.1m8-2h.1"/>',fog:'<path d="M7 32h26M12 36h16"/>',storm:'<path fill="#ffda73" stroke="none" d="M20 23h6l-5 7h3l-9 9 3-7h-4Z"/>'};
    const both=type==='part'||type==='night';
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 40 40');
    svg.setAttribute('aria-hidden','true');
    svg.innerHTML=type==='sun'?sun:type==='moon'?moon:both?
      '<g transform="translate(13 0) scale(.68)">'+(type==='part'?sun:moon)+'</g><g transform="translate(0 7) scale(.91)">'+cloud+'</g>':cloud+(under[type]||'');
    return svg;
  }
  function node(tag,text){
    const el=document.createElement(tag);el.textContent=text;return el;
  }
  function forecast({current:c,hourly:h,daily:d},prefs){
    const f=fahrenheit(prefs.unit);
    const temp=v=>Number.isFinite(v)?Math.round(f?v*1.8+32:v)+'°':'–';
    const card=node('div','');
    card.className='forecast'+(c.is_day?'':' night');
    const now=node('div',''), summary=node('div','');
    const [label,symbol]=sky(c.weather_code,c.is_day);
    const name=node('b',prefs.city?.name||'Current location');
    name.title=name.textContent;
    summary.append(name,node('span',label+' · Feels like '+temp(c.apparent_temperature)),
      node('span','↑ '+temp(d.temperature_2m_max[0])+'   ↓ '+temp(d.temperature_2m_min[0])));
    const value=node('strong',temp(c.temperature_2m));
    value.append(node('sup',f?'F':'C'));
    now.append(icon(symbol),summary,value);
    card.append(now);
    if(prefs.hours){
      const hours=node('div','');hours.className='hours';
      // Compare provider-local timestamps so travel and midnight don't shift the forecast.
      const start=h.time.findIndex(time=>time>c.time);
      if(start>=0)for(let i=start;i<Math.min(start+5,h.time.length);i++){
        const hour=node('div',''),[condition,mark]=sky(h.weather_code[i],h.is_day[i]);
        const time=h.time[i].slice(11,16), chance=h.precipitation_probability[i];
        const title=[time,condition,temp(h.temperature_2m[i]),chance==null?'':chance+'% precipitation'].join(' ');
        hour.title=title;hour.setAttribute('aria-label',title);
        hour.append(node('span',time),icon(mark),node('b',temp(h.temperature_2m[i])));
        if(chance>=20)hour.append(node('small',chance+'%'));
        hours.append(hour);
      }
      card.append(hours);
    }
    return card;
  }
  async function show(el,prefs,authorize=false,refresh=false){
    const loading=node('div',authorize?'Waiting for macOS location…':'Getting forecast…');
    loading.className='weather-message';
    el.replaceChildren(loading);
    try {
      const data=await window.__TAURI__.core.invoke('island_weather',{city:prefs.city,authorize,refresh});
      loading.replaceWith(forecast(data,prefs));
    } catch(err){
      failure(loading,err,ask=>show(el,prefs,ask,true));
    }
  }
  function failure(loading,err,retryRequest){
      loading.className='weather-message';
      const messages={
        permission:'Use your Mac’s location for local weather, or choose a city in Edit.',
        denied:'Allow Selflayer in System Settings → Privacy & Security → Location Services, or choose a city in Edit.',
        location:'No location fix. Check Wi-Fi or choose a city in Edit.'
      };
      const ask=err==='permission';
      loading.textContent=messages[err]||'Forecast unavailable. Check your connection.';
      const retry=node('button',ask?'Use current location':err==='denied'?'Open Location Services':'Try again');
      retry.onclick=()=>err==='denied'?
        window.__TAURI__.core.invoke('connection_action',{action:'settings',id:'location'}):retryRequest(ask);
      loading.append(retry);
  }
  return {key,settings,show,fahrenheit,forecast,failure};
})();
