const {test}=require('node:test');
const assert=require('node:assert/strict');
const {assess,rank,precision}=require('../web/models.js');

const mac={chip:'Apple M4',unified_memory_bytes:32*2**30};
const gemma={id:'unsloth/gemma-3-27b-it-GGUF',task:'image-text-to-text',parameters:27009346304};
const variant=(label,bytes,download=bytes)=>({label,quant:label,bytes,download});
const q4=variant('UD-Q4_K_XL',16826326752,17684066144);
const bf16=variant('BF16',54027964448,54885703840);
const one=variant('IQ1_S',6506339424,7364078816);
test('on a 32 GiB base M4, dense 27B four-bit fits with a speed tradeoff, 16-bit exceeds budget',()=>{
  const rows=rank([one,bf16,q4],gemma,mac,110e9,'UD-Q4_K_XL');
  assert.equal(rows[0].label,q4.label);assert.equal(rows[0].recommended,true);
  assert.equal(rows[0].fit.label,'Slower replies');
  assert.equal(rows.find(r=>r.label==='IQ1_S').fit.label,'Quality tradeoff');
  assert.equal(rows.find(r=>r.label==='BF16').fit.level,'blocked');
  assert(rows[0].fit.working>q4.download && rows[0].fit.budget<mac.unified_memory_bytes);
});
test('small language quant is green, incomplete information is neutral, red is never recommended',()=>{
  const q=variant('Q5_K_M',3e9);
  assert.equal(assess(q,gemma,mac,100e9).level,'ready');
  assert.equal(assess(q,gemma,null,100e9).level,'unknown');
  assert.equal(assess(q,{id:'video',task:'text-to-video'},mac,100e9).level,'unknown');
  assert.equal(assess(variant('unknown',3e9),gemma,mac,100e9).level,'unknown');
  assert.equal(rank([bf16],gemma,mac,100e9)[0].recommended,undefined);
});
test('transfer capacity uses remaining bytes and installed variants need no free disk',()=>{
  assert.equal(assess(q4,gemma,mac,1e9).label,'Low disk space');
  assert.equal(assess({...q4,remaining:1e6},gemma,mac,2e6).diskShort,false);
  assert.equal(assess({...q4,installed:true},gemma,mac,0).diskShort,false);
});
test('MoE uses all resident weights for memory but active weights for the speed estimate',()=>{
  const sparse={id:'owner/Qwen-27B-A3B-GGUF',task:'text-generation'};
  const dense=assess(q4,gemma,mac,100e9), moe=assess(q4,sparse,mac,100e9);
  assert.equal(dense.working,moe.working);assert.equal(dense.slow,true);assert.equal(moe.slow,false);
  assert.equal(assess(bf16,sparse,mac,100e9).level,'blocked');
});
test('detects MLX, dynamic, integer and ternary formats',()=>{
  assert.deepEqual(['4-bit','mxfp4','UD-IQ2_XXS','UD-TQ1_0','BF16','f16','3bits','unspecified'].map(precision),[4,4,2,1.6,16,16,3,null]);
});
