const test=require('node:test');
const assert=require('node:assert/strict');
const {voiceRecipe,voiceRows,voiceCue}=require('../web/live-workflows.js');
const {launcherResults}=require('../web/launcher.js');

test('Live workflows can be opened from Punk Bar in English and Russian',()=>{
  for(const query of ['live workflows','learn workflow','voice workflows','сценарии']){
    assert.equal(launcherResults(query,[],[],10)[0].id,'live-workflows');
  }
});

test('editing preserves learned actions, screen summary and expansion intent',()=>{
  const recipe={steps:[{focus:'com.google.Chrome'},{find:''},{page:{kind:'button',label:'Filters'}},
    {window:'down'},{tab:2}],read:true,expanded:{3:false}};
  const rows=voiceRows(recipe);
  assert.deepEqual(voiceRecipe(rows,true),recipe);
  assert.equal(voiceCue('research',rows),'“Run workflow research with [topic]”');
  rows.splice(1,1);
  assert.deepEqual(voiceRecipe(rows,false).expanded,{2:false});
  assert.equal(voiceCue('research',rows),'“Run workflow research”');
});

test('manual actions retain native types and calculator expressions',()=>{
  const recipe={steps:[{focus:'com.apple.calculator'},{calculate:'7*5'},{control:'Clear'},
    {page:{kind:'list',label:''}}],read:false,expanded:{}};
  const rows=voiceRows(recipe);
  rows[1].value='7 × 5';
  assert.deepEqual(voiceRecipe(rows,false),recipe);
});
