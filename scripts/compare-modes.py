#!/usr/bin/env python3
"""Replay identical WAVs and command text through both packaged backends. Never paste/execute."""
import argparse
import json
import os
from pathlib import Path
import re
import select
import subprocess
import tempfile
import time

BASE=Path(__file__).resolve().parents[1]
DATA=Path.home()/'Library/Application Support/com.antonvice.murmur'
class Worker:
    def __init__(self, argv, logs):
        self.process=subprocess.Popen([str(a) for a in argv],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=logs,text=True,bufsize=1)
    def request(self, body, timeout=120):
        started=time.perf_counter()
        self.process.stdin.write(json.dumps(body)+'\n');self.process.stdin.flush()
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            if not select.select([self.process.stdout],[],[],max(0,deadline-time.monotonic()))[0]:
                break
            line=self.process.stdout.readline()
            if not line:
                raise RuntimeError('Worker exited unexpectedly; inspect worker.log')
            try:
                result=json.loads(line)
            except json.JSONDecodeError:
                continue
            if result.get('error'):
                raise RuntimeError(result['error'])
            rss=subprocess.check_output(['ps','-o','rss=','-p',str(self.process.pid)],text=True).strip()
            return result,time.perf_counter()-started,int(rss)/1024
        raise TimeoutError('Worker deadline exceeded')
    def close(self):
        self.process.terminate()
        try:self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:self.process.kill();self.process.wait()
def words(text):
    return re.findall(r"[\w']+",text.casefold())
def wer(reference, actual):
    a,b=words(reference),words(actual)
    previous=list(range(len(b)+1))
    for i,left in enumerate(a,1):
        current=[i]
        for j,right in enumerate(b,1):
            current.append(min(previous[j]+1,current[-1]+1,previous[j-1]+(left!=right)))
        previous=current
    return previous[-1]/len(a) if a else None

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('wav',type=Path,nargs='?',help='16 kHz mono PCM16 WAV, up to two minutes')
    p.add_argument('--app',type=Path,default=Path('/Applications/Selflayer.app'))
    p.add_argument('--reference',help='Expected words for basic normalized word error rate')
    p.add_argument('--repeats',type=int,default=3,help='First speech request cold, remaining requests warm')
    p.add_argument('--commands',type=Path,help='JSON array of command strings; never executed')
    p.add_argument('--targets',type=Path,help='Optional frozen inventories for reproducible routing; otherwise live system inventory')
    p.add_argument('--cleanup',action='store_true',help='Run the same S1 cleanup after each speech result')
    p.add_argument('--output',type=Path,default=BASE/'comparison-results'/time.strftime('%Y%m%d-%H%M%S'))
    args=p.parse_args()
    if not args.wav and not args.commands:p.error('Provide a WAV, --commands, or both')
    if not 1<=args.repeats<=20:p.error('--repeats must be 1–20')
    args.output.mkdir(parents=True,exist_ok=True)
    bin=args.app/'Contents/MacOS'
    report={'app':str(args.app),'default_model':'nemotron','speech':[],'commands':[],'notes':['Speech first request is cold; later requests reuse the same worker.','resident_mib is a post-request RSS sample, not peak memory.','Basic WER ignores case/punctuation but does not normalize written numbers.','All command results are dry runs; fixture targets do not prove native execution.']}
    with (args.output/'worker.log').open('w') as logs:
        if args.wav:
            import wave
            with wave.open(str(args.wav),'rb') as wav:
                if (wav.getnchannels(),wav.getframerate(),wav.getsampwidth())!=(1,16000,2) or wav.getnframes()>120*16000:
                    p.error('Expected 16 kHz mono PCM16 WAV, at most 120 seconds')
            for backend in ['default','cactus']:
                if backend=='cactus':argv=[bin/'whisperpunk-cactus','speech',DATA/'models/cactus/whistle/whistle.cact'];model='cactus'
                else:argv=[bin/'whisperpunk-nemotron',DATA/'models/nemotron-3.5-asr-streaming-0.6b-Q8_0.gguf'];model='nemotron'
                worker=Worker(argv,logs)
                s1=None
                try:
                    if args.cleanup:
                        s1=Worker([bin/'whisperpunk-s1','--serve','--model',DATA/'models/s1-mini/s1-mini-q4_k_m.gguf','--styling','semi-formal','--structure','prose','--context','general'],logs)
                    for i in range(args.repeats):
                        try:
                            result,seconds,rss=worker.request({'model':model,'path':str(args.wav.resolve())})
                            row={'backend':backend,'temperature':'cold' if i==0 else 'warm','seconds':seconds,'resident_mib':rss,'text':result.get('text','')}
                            if args.reference:row['wer']=wer(args.reference,row['text'])
                            if s1:
                                cleaned,cleanup_time,cleanup_rss=s1.request({'text':row['text']})
                                row.update(cleaned_text=cleaned['text'],cleanup_seconds=cleanup_time,cleanup_resident_mib=cleanup_rss)
                        except Exception as e:row={'backend':backend,'error':str(e)}
                        report['speech'].append(row);print(json.dumps(row),flush=True)
                finally:
                    worker.close()
                    if s1:s1.close()
        if args.commands:
            for backend in ['default','cactus']:
                argv=[str(bin/'whisperpunk'),'--check-commands-file',str(args.commands.resolve()),'--engine-mode',backend]
                if args.targets:argv+=['--targets-file',str(args.targets.resolve())]
                process=subprocess.Popen(argv,stdout=subprocess.PIPE,stderr=logs,text=True)
                try:
                    deadline=time.monotonic()+600
                    while process.poll() is None or select.select([process.stdout],[],[],0)[0]:
                        if time.monotonic()>deadline:raise TimeoutError('Command comparison timed out')
                        if not select.select([process.stdout],[],[],1)[0]:continue
                        line=process.stdout.readline()
                        if not line:break
                        row=json.loads(line);report['commands'].append(row);print(json.dumps(row),flush=True)
                    if process.wait()!=0:report['commands'].append({'backend':backend,'error':'Command worker failed; inspect worker.log'})
                finally:
                    if process.poll() is None:process.kill();process.wait()
    (args.output/'report.json').write_text(json.dumps(report,indent=2)+'\n')
    print('Saved:',args.output/'report.json')
if __name__=='__main__':main()
