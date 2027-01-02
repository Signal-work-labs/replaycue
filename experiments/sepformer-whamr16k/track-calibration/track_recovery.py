#!/usr/bin/env python3
"""Public AMI four-channel calibration, not a mono separation or release test.

The four original headset channels are anonymous to this experiment; no
speaker identification or word-level outputs leave this local process. The
raw merge never suppresses concurrent tokens. The existing wire guard is
applied independently to every track. No runtime/app changes.
"""
from pathlib import Path
import argparse, hashlib, json, math, re, runpy, subprocess, time, wave

IMAGE = 'sha256:0692c4948f398c6e6d4a88436c5f3599ccca748c473a495bc8081f499104080f'
SCANNER_SHA = 'f2fb53edfb29b781027b92db2d2b9299926d39c04b3dda6f683047dc0f34e388'
MIX_SHA = 'b46c2eef4d046495963588d435cd9601b862b2045102ec71cf5003e60e852851'
DURATION = 120
MEMORY = 2*1024**3

def verify_audio(path, digest):
    if path.stat().st_size != 3840044 or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError('fixture hash or size mismatch')
    with wave.open(str(path), 'rb') as wav:
        if (wav.getnchannels(),wav.getsampwidth(),wav.getframerate(),wav.getnframes(),wav.getcomptype()) != (1,2,16000,1920000,'NONE'):
            raise ValueError('wrong fixture format or duration')

def infer(path, assets, paired):
    args=['docker','run','--rm','--pull','never','--network','none','--read-only','--user','65532:65532',
          '--cap-drop','ALL','--security-opt','no-new-privileges','--memory','2g','--memory-swap','2g','--cpus','2','--pids-limit','128',
          '--tmpfs','/tmp:rw,nosuid,nodev,noexec,size=32m','--tmpfs','/spool:rw,nosuid,nodev,noexec,size=512m,mode=0700,uid=65532,gid=65532',
          '-v',f'{path.resolve()}:/speech/stream.wav:ro','-v',f'{assets.resolve()/"model"}:/model:ro','-v',f'{assets.resolve()/"vad.onnx"}:/vad.onnx:ro',
          '--entrypoint','sh',IMAGE,'-c',"/usr/local/bin/native-asr --source-full /speech/stream.wav /model /vad.onnx multilingual-small en /spool; rc=$?; if [ -r /sys/fs/cgroup/memory.peak ]; then printf 'RC_MEMORY_PEAK=%s\\n' \"$(cat /sys/fs/cgroup/memory.peak)\" >&2; fi; exit \"$rc\""]
    start=time.monotonic()
    try:
        proc=subprocess.run(args,capture_output=True,text=True,timeout=300)
    except subprocess.TimeoutExpired:
        return [],{'status':'timeout','elapsed_seconds':300,'peak_memory_bytes':None,'unclear_seconds':None}
    peak=next((int(m[1]) for line in proc.stderr.splitlines() if (m:=re.fullmatch(r'RC_MEMORY_PEAK=([0-9]+)',line))),None)
    info={'status':'reject','elapsed_seconds':round(time.monotonic()-start,3),'peak_memory_bytes':peak,'unclear_seconds':None}
    if proc.returncode:
        info['exit_code']=proc.returncode
        return [],info
    if len(proc.stdout.encode())>16*1024**2:
        raise ValueError('oversized native result')
    result=json.loads(proc.stdout)
    if result.get('error')=='no_speech':
        info['status']='no_speech'; return [],info
    if result.get('stereo') is not False or abs(result['duration_seconds']-DURATION)>.01:
        raise ValueError('wrong native result duration')
    paired['coverage']['wire']['validate_result'](result,max_duration=DURATION,allow_partial=True)
    words=result['words']
    if not words or len(words)>100000 or not all(math.isfinite(w['start']) and math.isfinite(w['end']) and 0<=w['start']<=w['end']<=DURATION+.002 for w in words):
        raise ValueError('invalid native observations')
    if not all(a['end']<=b['start']+.002 for a,b in zip(words,words[1:])):
        raise ValueError('nonmonotonic within track')
    pred=[(min(DURATION,(w['start']+w['end'])/2),t) for w in words for t in paired['unit'](w['word'])]
    gaps=result.get('unclear_audio',[])
    info.update(status='partial' if gaps else 'complete',unclear_seconds=round(sum(g['end']-g['start'] for g in gaps),3),normalized_words=len(pred))
    return pred,info

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('repo','scanner','db','assets','annotations','mix','tracks','manifest'):
        p.add_argument('--'+name,required=True,type=Path)
    a=p.parse_args()
    guard=runpy.run_path(str(a.repo/'experiments/sepformer-whamr16k/guarded_probe.py'))
    paired=runpy.run_path(str(a.repo/'experiments/native-ct2-asr/paired-meeting-quality.py'))
    if hashlib.sha256(a.manifest.read_bytes()).hexdigest()!="5ab281ce2d9db7bb0b7d96f6630303a14eed06660aba1fe4ddf9063777748f7a": raise ValueError("unexpected public fixture manifest")
    manifest=json.loads(a.manifest.read_text())
    if set(manifest)!=set(str(i) for i in range(4)):
        raise ValueError('exact four-track provenance is required')
    paths=[a.tracks/f'track-{i}.wav' for i in range(4)]
    verify_audio(a.mix,MIX_SHA)
    for i,path in enumerate(paths): verify_audio(path,manifest[str(i)])
    for name,digest in paired['ASSET_DIGESTS'].items(): paired['verify'](a.assets/name,digest)
    paired['verify'](a.annotations,paired['conv']['AMI']['annotation_sha'])
    refs=paired['reference'](a.annotations,'TS3003a',540)
    if len(refs)!=166 or sum(o for _,_,o in refs)!=54: raise ValueError('wrong benchmark reference')
    scan=guard['scan'](IMAGE,a.scanner,SCANNER_SHA,a.db)
    print(json.dumps({'native_exact_scan':scan,'release_qualified':False,'source':'AMI CC BY 4.0 TS3003a preselected 540–660s','track_sha256':manifest}),flush=True)
    mix, mix_info=infer(a.mix,a.assets,paired)
    print(json.dumps({'mixed_mono':paired['score'](refs,mix),'info':mix_info}),flush=True)
    merged=[]; infos=[]
    for path in paths:
        pred,info=infer(path,a.assets,paired); merged.extend(pred);infos.append(info)
        print(json.dumps({'completed_track_count':len(infos),'info':info}),flush=True)
    print(json.dumps({'raw_four_track_score':paired['score'](refs,merged),'track_results':infos,'total_track_seconds':round(sum(x['elapsed_seconds'] for x in infos),3),'all_tracks_complete':all(x['status']=='complete' and x['unclear_seconds']==0 and type(x['peak_memory_bytes']) is int and 0<x['peak_memory_bytes']<=MEMORY for x in infos),'speaker_attribution':False,'mixed_mono_separation_qualified':False,'release_qualified':False}),flush=True)

if __name__=='__main__': main()
