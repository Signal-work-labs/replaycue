"""Report mixed-mono meeting *word* coverage without guessing speakers.

Public AMI CC-BY 4.0 speech only. One-to-one matching uses normalized exact
words and fixed 2s time tolerance; chronological WER is order-sensitive during
overlap, so report it separately. This regression test is not a broad language
or release certification. No transcript, personal labels, or raw audio is logged.
"""
import argparse
import collections
import json
import math
import re
from pathlib import Path
import runpy
import subprocess
import time
import wave
import xml.etree.ElementTree as ET
import zipfile

HERE = Path(__file__).resolve().parent
conv = runpy.run_path(str(HERE/'conversation-quality.py'))
fleurs = runpy.run_path(str(HERE/'fleurs-eval.py'))
wire = runpy.run_path(str(HERE.parents[1]/"services/api/src/callsight/asr_wire.py"))
DURATION = 360
TOLERANCE = 2.0
REV = '722d8891643e1e4dc62cfd0d198fa05a1646c3cc'
# TS is the discovered calibration regression; ES and EN are independent
# transcription groups. EN exposed a separate pre-existing alignment failure.
FIXTURES = (
    ('TS3003a', 'b6ce59ff735c234afdd94b13744aa26f6785af746170543fd03b33160e920a6d',
     '2f5b6520da83f11a3c3cbe43a45e0bc36e255d928a01d12702f4b3ee45d1d55b', 759),
    ('ES2004a', '3e2560b19bee6952c7c7ce041b0f1ea8a7ea9468044c4eea79d2a2c67e24ab0f',
     'f2f42057242935217b64907834a90cf1dfc5d98e6142605573fc298715eeed64', 564),
    ('EN2002a', 'a15017d0d3c871866971ee178052a0ce3a7e44d6fbf89fc23dcab326511b65f5',
     'b29aea20df9425293b0a26b71c5d7cc4c6ba5d65f038d84f97e25a899583a172', 1313),
)


def unit(text):
    return fleurs['units'](text, 'en')


def reference(annotations, meeting, expected):
    refs, segments = [], []
    with zipfile.ZipFile(annotations) as z:
        for sp in 'ABCD':
            for x in ET.fromstring(z.read(f'segments/{meeting}.{sp}.segments.xml')):
                a,b=float(x.attrib['transcriber_start']),float(x.attrib['transcriber_end'])
                if 0<=a<DURATION and b>a: segments.append((a,min(b,DURATION),sp))
            for x in ET.fromstring(z.read(f'words/{meeting}.{sp}.words.xml')):
                if x.tag!='w' or 'punc' in x.attrib or not {'starttime','endtime'}<=x.attrib.keys(): continue
                a,b=float(x.attrib['starttime']),float(x.attrib['endtime'])
                if 0<=a<b<=DURATION: refs.extend(((a+b)/2,sp,t) for t in unit(x.text or ''))
    refs.sort()
    if not refs or expected is not None and len(refs)!=expected or len({sp for _,sp,_ in refs})!=4:
        raise ValueError('reference drift')
    return [(t,w,any(a<=t<b and sp!=other for a,b,other in segments)) for t,sp,w in refs]


def score(refs,pred):
    if not refs or not all(math.isfinite(t) and 0<=t<=DURATION for t,_,_ in refs):
        raise ValueError('invalid reference')
    refs=sorted(refs);pred=sorted(pred)
    if not all(math.isfinite(t) and 0<=t<=DURATION for t,_ in pred):
        raise ValueError('invalid prediction')
    rg,pg=collections.defaultdict(list),collections.defaultdict(list)
    for k,(t,w,_) in enumerate(refs):rg[w].append((t,k))
    for t,w in pred:pg[w].append(t)
    matched=set()
    for w,rr in rg.items():
        pp=pg[w];i=j=0
        # Match each repeated token at most once within the fixed time window.
        while i<len(rr) and j<len(pp):
            t,k=rr[i];p=pp[j]
            if p<t-TOLERANCE:j+=1
            elif t<p-TOLERANCE:i+=1
            else:matched.add(k);i+=1;j+=1
    n=len(refs);o=sum(flag for _,_,flag in refs);m=len(matched);om=sum(refs[k][2] for k in matched)
    return {'reference_words':n,'hypothesis_words':len(pred),
            'chronological_wer':fleurs['edit']([w for _,w,_ in refs],[w for _,w in pred])/n,
            'time_constrained_word_recall':m/n,'overlap_reference_words':o,
            'overlap_word_recall':om/o if o else None,
            'nonoverlap_word_recall':(m-om)/(n-o) if n>o else None,
            'hypothesis_matched_fraction':m/len(pred) if pred else 0.0}


def fixture(assets,meeting,src_sha,clip_sha):
    src=conv['fetch'](f'https://huggingface.co/datasets/FluidInference/ami-corpus-mirror/resolve/{REV}/sdm/{meeting}.Mix-Headset.wav',assets/f'{meeting}-source.wav',src_sha)
    clip=assets/f'{meeting}.wav'
    if not clip.exists():
        with wave.open(str(src)) as r,wave.open(str(clip),'wb') as w:
            if (r.getnchannels(),r.getsampwidth(),r.getframerate())!=(1,2,16000) or r.getnframes()<DURATION*16000:
                raise ValueError('fixture format drift')
            w.setparams(r.getparams());w.writeframes(r.readframes(DURATION*16000))
    if conv['sha'](clip)!=clip_sha: raise ValueError('fixture digest mismatch')
    return clip


def confidence_lines(stderr):
    # Accept only the exact numeric schema, not arbitrary process output.
    number=r"[-+]?(?:[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?|nan|inf)"
    block=rf"RC_BLOCK start={number} end={number} core={number}"
    conf=rf"RC_CONFIDENCE recovery=[01] attempt=[0-2] beam=[0-9]+ chunk=[0-9]+ start={number} end={number} core_start={number} core_end={number} tokens=[0-9]+ no_speech={number} score={number} vad_peak={number} high=[0-9]+ frames=[0-9]+"
    return [line for line in stderr.splitlines() if re.fullmatch(block,line) or re.fullmatch(conf,line)]


def infer(args,clip):
    p=subprocess.run(['docker','run','--rm','--network','none','--read-only','--cap-drop','ALL',
        '--security-opt','no-new-privileges','--memory','2g','--cpus','2','--pids-limit','128',
        '--tmpfs','/tmp:rw,nosuid,nodev,noexec,size=32m',
        '--tmpfs','/spool:rw,nosuid,nodev,noexec,size=512m,mode=0700,uid=65532,gid=65532',
        '-v',f'{args.assets}:/speech:ro',
        '-v',f'{args.model}:/model:ro','-v',f'{args.vad}:/vad.onnx:ro',
        *(['-e','REPLAYCUE_ENGINE_DIAGNOSTIC=1'] if args.diagnostic else []),args.image,
        '/usr/local/bin/native-asr','--source-full',f'/speech/{clip.name}','/model','/vad.onnx','multilingual-small','en','/spool'],
        text=True,capture_output=True,timeout=900)
    if args.diagnostic:
        for line in confidence_lines(p.stderr):print(line,flush=True)
    if p.returncode:
        failures=[line for line in p.stderr.splitlines() if re.fullmatch(r"native ASR failed: [A-Za-z][A-Za-z0-9 _:.()/-]{0,60}",line)]
        raise RuntimeError(failures[-1] if failures else "native ASR failed: unclassified runtime failure")
    out=json.loads(p.stdout)
    if out.get('version') not in (1,3) or out.get('stereo') is not False or abs(out['duration_seconds']-DURATION)>.01:
        raise ValueError('invalid response shape')
    wire["validate_result"](out, max_duration=DURATION, allow_partial=True)
    words=out['words']
    if not words or len(words)>100000 or not all(math.isfinite(w['start']) and math.isfinite(w['end']) and 0<=w['start']<=w['end']<=DURATION for w in words):
        raise ValueError('invalid timestamp or empty recording')
    if not all(a['end']<=b['start']+.002 for a,b in zip(words,words[1:])): raise ValueError('invalid timestamp ordering')
    pred=[((w['start']+w['end'])/2,t) for w in words for t in unit(w['word'])]
    if not pred: raise ValueError('empty hypothesis')
    return pred, out.get("unclear_audio", [])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--image',required=True)
    p.add_argument('--meeting',choices=[f[0] for f in FIXTURES])
    p.add_argument('--diagnostic',action='store_true',help='emit only numeric confidence diagnostics')
    for n in ('assets','model','vad'):p.add_argument('--'+n,type=lambda s:Path(s).resolve(),required=True)
    args=p.parse_args();args.assets.mkdir(parents=True,exist_ok=True)
    annotations=conv['fetch'](conv['AMI']['annotation_url'],args.assets/'ami-annotations.zip',conv['AMI']['annotation_sha'])
    all_ok=True; all_complete=True
    for meeting,src_sha,clip_sha,expected in FIXTURES:
        if args.meeting and meeting!=args.meeting:continue
        clip=fixture(args.assets,meeting,src_sha,clip_sha);refs=reference(annotations,meeting,expected)
        begin=time.monotonic();reject=None
        try:pred,gaps=infer(args,clip)
        except Exception as e:pred=[];gaps=[];reject=conv['reject_reason'](e);all_ok=False
        if reject or gaps:all_complete=False
        result=score(refs,pred);result.update(reject=reject,elapsed_seconds=round(time.monotonic()-begin,2),
            transcription_status="failed" if reject else "partial" if gaps else "complete",
            unclear_audio=gaps, unclear_audio_seconds=round(sum(g["end"]-g["start"] for g in gaps),3))
        print(json.dumps({meeting:result}),flush=True)
    print(json.dumps({'valid_transcript_on_each_meeting':all_ok,'all_transcripts_complete':all_complete,'release_qualified':False}),flush=True)
    # A complete recording rejection is a regression, even though a passing
    # diagnostic still requires representative independent release evidence.
    return 0 if all_ok else 1


if __name__=='__main__':raise SystemExit(main())
