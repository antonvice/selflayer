'use strict';
const ModelFit = (() => {
  const GiB = 2 ** 30;
  const gib = bytes => Number.isFinite(bytes) ? (bytes / GiB).toFixed(1) + ' GiB' : 'Unknown';
  const gb = bytes => !Number.isFinite(bytes) ? 'Unknown' : bytes < 1e9 ? (bytes / 1e6).toFixed(1) + ' MB' : (bytes / 1e9).toFixed(1) + ' GB';

  function precision(label) {
    const name = String(label).toUpperCase();
    if (/TQ1|TERNARY/.test(name)) return 1.6;
    if (/BF16|FP?16/.test(name)) return 16;
    if (/FP?32/.test(name)) return 32;
    const match = name.match(/(?:I?Q|MXFP|FP|INT)([1-8])|([1-8])[-_ ]?BIT/);
    return match ? Number(match[1] || match[2]) : null;
  }

  // Nominal bandwidth for single-bin Apple chips. Other bins use memory headroom alone.
  const bandwidth = {'Apple M2':100e9, 'Apple M3':100e9, 'Apple M4':120e9, 'Apple M4 Pro':273e9};
  function assess(v, model, hardware, disk) {
    const bits = precision(v.label);
    const ram = hardware?.unified_memory_bytes;
    const downloadBytes = v.installed ? 0 : (v.remaining ?? v.download);
    const diskShort = Number.isFinite(disk) && downloadBytes > disk;
    const reserve = Math.max(4 * GiB, ram * .20);
    const budget = ram - reserve;
    const weights = Math.max(0, v.bytes - (v.lookup || 0));
    const companion = Math.max(0, (v.download || v.bytes) - v.bytes);
    const runtime = Math.max(1.5 * GiB, weights * .12);
    const working = v.residentGiB > 0 ? v.residentGiB * GiB : weights + companion + runtime;
    const isLanguage = ['text-generation','image-text-to-text','conversational','text2text-generation','any-to-any'].includes(model.task) || (!model.task && Boolean(model.chatId));
    const capacity = bandwidth[hardware?.chip];
    const active = model.id.match(/[-_.]A(\d+(?:\.\d+)?)B(?:[-_.]|$)/i);
    const total = model.parameters || Number(model.id.match(/[-_.](\d+(?:\.\d+)?)B(?:[-_.]|$)/i)?.[1]) * 1e9;
    const fraction = active && total > 0 ? Math.min(1, Number(active[1])*1e9/total) : 1;
    // Below a 12 token/s bandwidth ceiling, even ideal single-stream decoding is relatively slow.
    const slow = capacity && isLanguage && weights * fraction > capacity / 12;
    const share = working / budget;
    let level = 'ready', label = 'Comfortable', reason = 'Room for the model, context and other apps.';
    if (!(ram > 0 && v.bytes > 0) || (!isLanguage && !v.residentGiB)) {
      level='unknown'; label='Unrated'; reason='More runtime or hardware information is needed to estimate this task.';
    } else if (working > budget) {
      level='blocked'; label='Over memory budget'; reason='The estimated working set exceeds the available model budget.';
    } else if (bits !== null && bits < 4) {
      level='tight'; label='Quality tradeoff'; reason='Strong compression can lose accuracy, especially on reasoning and code.';
    } else if (slow) {
      level='tight'; label='Slower replies'; reason='The active weights are large for this chip’s memory bandwidth.';
    } else if (share > .75) {
      level='tight'; label='Limited headroom'; reason='Longer prompts or other running models can push this Mac into swap.';
    } else if (model.format==='safetensors' && !model.chatId) {
      level='unknown'; label='Runtime unverified'; reason='Studio must support this base architecture to run or train it on this Mac.';
    } else if (bits === null && !v.residentGiB) {
      level='unknown'; label='Precision unknown'; reason='The package size is known, but its precision is unspecified.';
    } else if (!capacity && isLanguage && weights*fraction>4*GiB) {
      level='tight'; label='Speed unverified'; reason='The weights fit. Decode speed on this chip has not been estimated.';
    }
    if (diskShort) { level='blocked'; label='Low disk space'; reason='The remaining transfer exceeds free space in Studio’s model folder.'; }
    return {level,label,reason,bits,working,budget,reserve,share,slow:Boolean(slow),diskShort,
      knownMemory:ram > 0 && v.bytes > 0 && (isLanguage || v.residentGiB > 0),
      fidelity:bits===null?'Unspecified':bits<3?'Strong compression':bits<4?'Higher loss risk':bits<6?'Balanced precision':'Higher precision'};
  }

  function rank(variants, model, hardware, disk, preferred) {
    const rows = variants.map(v => ({...v, fit:assess(v,model,hardware,disk)}));
    // Prefer usable headroom, then precision. When decoding is bandwidth-bound, favor good four-bit quants.
    function score(row) {
      const f = row.fit;
      const tier = {ready:100,tight:50,unknown:0,blocked:-100}[f.level];
      const target = f.slow || f.share > .75 ? 4 : f.share < .30 ? 8 : 5;
      return tier - Math.abs((f.bits ?? 2)-target)*2.5 + (row.quant === preferred ? 1.7 : 0)
        + (/K_M|_XL/i.test(row.label) ? .5 : 0) - Math.min(f.share || 0, 2);
    }
    rows.sort((a,b)=>score(b)-score(a) || a.bytes-b.bytes || a.label.localeCompare(b.label));
    const best=rows.find(row=>['ready','tight'].includes(row.fit.level));
    if (best) best.recommended=true;
    return rows;
  }
  return {gb,gib,precision,assess,rank};
})();
if (typeof module !== 'undefined') module.exports = ModelFit;
