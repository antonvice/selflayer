const {test} = require('node:test');
const {execFileSync} = require('node:child_process');
const {resolve} = require('node:path');

test('MLX streams each Unicode delta once, skips a cancelled cold request and keeps its model warm', () => {
  execFileSync('python3', ['-c', `
import importlib.util, sys, io, queue, json
from types import SimpleNamespace
spec=importlib.util.spec_from_file_location('worker',sys.argv[1])
w=importlib.util.module_from_spec(spec); spec.loader.exec_module(w)
loads=[]; generated=[]
def generate(backend,messages,images,system,limit):
    generated.append(messages[0]['content'])
    for word in ['', 'Привет', ' 👋', ' 👋']:
        yield SimpleNamespace(text=word, prompt_tokens=8, generation_tokens=3)
def load():
    loads.append(1)
    return (object(),object(),SimpleNamespace(hits=0))
w.load_engine=load
w.generate=generate
w.prepare_messages=lambda messages:(messages,[])
w.read_requests=lambda:None
w.jobs=queue.Queue()
w.jobs.put({'id':'old','messages':[{'content':'obsolete image'}]})
w.jobs.put({'id':'latest','messages':[{'content':'latest image'}]})
w.jobs.put(None)
w.cancelled_ids.add('old')
w.protocol=io.StringIO()
w.main()
events=[json.loads(line) for line in w.protocol.getvalue().splitlines()]
assert loads==[1]
assert generated==['latest image'], generated
assert next(event for event in events if event['id']=='old' and event['type']=='done')['stopped']
assert ''.join(e['text'] for e in events if e['type']=='delta')=='Привет 👋 👋'
assert events[-1]['stats']=={'prompt_tokens':8,'generation_tokens':3,'image_cache_hits':0}
assert any(e['type']=='status' and e['phase']=='loading' for e in events)
`,resolve(__dirname,'../scripts/unsloth_worker.py')],{stdio:'pipe'});
});
