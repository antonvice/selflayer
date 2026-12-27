const test=require('node:test');
const assert=require('node:assert/strict');
const catalog=require('../web/widget-catalog.js');
const {launcherResults}=require('../web/launcher.js');
const plan={title:'Morning',unit:'Auto',city:null,blocks:['Weather','Clock','Calendar']};

test('widget routes are explicit, and ordinary file searches remain ordinary',()=>{
  for(const prompt of ['widget: weather and a clock','I want wether widget','build a weather widget']){
    const [row]=launcherResults(prompt,[],[],10);
    assert.equal(row.kind,'compose');
    assert.equal(row.draft.prompt,prompt.replace('widget: ',''));
  }
  assert.equal(launcherResults('my widget', [{name:'my widget',id:10}],[],10)[0].id,10);
});

test('invalid model output cannot supply code, arbitrary sources or URLs',()=>{
  for(const blocks of [[],['fetch'],['constructor'],['CPU','CPU'],['CPU','GPU','Clock','Weather','Disk','Memory'],[{}]]){
    assert.equal(catalog.validate({...plan,blocks}),null);
  }
  assert.deepEqual(catalog.validate({...plan,js:'alert()',url:'https://example.org'}),plan);
  assert.equal(catalog.validate({...plan,city:{name:'Berlin',latitude:200,longitude:10}}),null);
  assert.equal(catalog.validate({...plan,title:' '}),null);
});

test('surface uses ordered A2UI components and read-only data bindings',()=>{
  const {version,createSurface}=catalog.surface(plan);
  assert.equal(version,'1.0');
  assert.deepEqual(createSurface.components[0],{id:'root',component:'Column',children:plan.blocks});
  assert.deepEqual(createSurface.components.slice(1).map(b=>b.data['@path']),['/forecast','/time','/agenda']);
});

const {apiOperations,apiSuggestion}=require('../web/widget-connectors.js');
test('OpenAPI discover offers GET only, resolves base URLs and shows missing parameters',()=>{
  const spec={openapi:'3.1.0',servers:[{url:'/v1'}],paths:{
    '/report/{id}':{parameters:[{in:'query',name:'sort'}],get:{summary:'Counts',parameters:[{in:'query',name:'day',required:true}]}},
    '/write':{post:{}},'/delete':{delete:{}},'/insecure':{get:{servers:[{url:'http://a.example.com'}]}},
    '/account':{get:{servers:[{url:'https://other.example.com'}]}},
    '/external':{'$ref':'https://remote.example.com/'}
  }};
  assert.deepEqual(apiOperations(spec,'https://sales.example.com/docs/schema.json').map(v=>v.url),[
    'https://sales.example.com/v1/report/{id}?day={day}','https://other.example.com/account']);
  assert.equal(apiOperations({swagger:'2.0',host:'stats.example.org',basePath:'/v2/',paths:{'/sales':{get:{}}}},'https://example.org')[0].url,'https://stats.example.org/v2/sales');
});
test('API examples suggest reviewable addresses without automatic connections',()=>{
  assert.equal(apiSuggestion('widget for Ethereum in euros EUR').url,'https://api.coinbase.com/v2/prices/ETH-EUR/spot');
  assert.equal(apiSuggestion('XRP-USD price').url,'https://api.coinbase.com/v2/prices/XRP-USD/spot');
  assert.equal(apiSuggestion('Track flight BAW 117').url,'https://api.adsb.lol/v2/callsign/BAW117');
  assert.match(apiSuggestion('flight widget').url,/\{callsign\}/);
  assert.equal(apiSuggestion('show my calendar'),undefined);
});
test('saved API layouts bind only opaque IDs and discard supplied credentials',()=>{
  const id='api-'+'ab'.repeat(16);
  const validated=catalog.validate({...plan,blocks:[id,'Clock'],secret:'x',url:'https://example.org'});
  assert.deepEqual(validated,{...plan,blocks:[id,'Clock']});
  assert.deepEqual(catalog.surface(validated).createSurface.components[1],{id,component:'Connector',data:{'@path':'/'+id}});
  for(const block of ['api-','api-https://example.org',id+'/foo','api-__proto__'])assert.equal(catalog.validate({...plan,blocks:[block]}),null);
});
