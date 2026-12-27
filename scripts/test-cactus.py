#!/usr/bin/env python3
"""Real native Whistle checks: silence, speech, long audio, bad input, recovery."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import wave

p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--binary',type=Path,default=Path('/Applications/Selflayer.app/Contents/MacOS/whisperpunk-cactus'))
p.add_argument('--speech',type=Path,required=True,help='Known short 16 kHz mono PCM16 speech WAV')
a=p.parse_args()
model=Path.home()/'Library/Application Support/com.antonvice.murmur/models/cactus/whistle/whistle.cact'
worker=subprocess.Popen([str(a.binary),'speech',str(model)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
def request(body):
    worker.stdin.write(json.dumps(body)+'\n');worker.stdin.flush()
    return json.loads(worker.stdout.readline())
try:
    assert request({'path':None})['ready']
    first=request({'path':str(a.speech.resolve())})
    assert first.get('text'),first
    assert request({'path':'/missing-whisperpunk-fixture.wav'}).get('error')
    assert request({'path':str(a.speech.resolve())})['text']==first['text']
    with tempfile.TemporaryDirectory() as directory:
        def save(name,frames):
            path=Path(directory)/name
            with wave.open(str(path),'wb') as wav:
                wav.setparams((1,2,16000,0,'NONE','not compressed'));wav.writeframes(frames)
            return str(path)
        silence=save('silence.wav',b'\0'*(16000*2*3))
        assert not request({'path':silence}).get('text'), 'Silence produced a transcript'
        with wave.open(str(a.speech),'rb') as wav:
            frames=wav.readframes(wav.getnframes())
        copies=max(2,32*16000*2//len(frames)+1)
        long=save('long.wav',frames*copies)
        result=request({'path':long})
        assert result.get('chunks',0)>=2 and result.get('text'),result
        assert result['words'][-1]['end']>30,result
        oversize=save('oversize.wav',b'\0'*(121*16000*2))
        assert request({'path':oversize}).get('error')
        assert request({'path':str(a.speech.resolve())})['text']==first['text']
        print(json.dumps({'short':first['text'],'long_chunks':result['chunks'],'long_seconds':result['words'][-1]['end'],'silence_recovery_and_limits':'passed'}))
finally:
    worker.terminate();worker.wait(timeout=5)
