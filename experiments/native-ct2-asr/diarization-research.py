"""Reproduce a controlled mono diarization feasibility test; never deploys.

Use only the verified vendor executable/models documented in the companion
notes and pinned public speech. This evaluates within-recording anonymous
speaker continuity, not a diarization error rate or biometric identity.
"""
from pathlib import Path
import argparse
import array
import hashlib
import json
import re
import subprocess
import tempfile
import wave

HASHES={
    "jfk":"63a4b1e4c1dc655ac70961ffbf518acd249df237e5a0152faae9a4a836949715",
    "french":"f3bcc73d77ba26bb9c312383cc1a56a84a2c3a8eaa93ff321783c2353c6f9790",
    "segmentation":"220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079",
    "embedding":"6928c40c3b5c695352998c261cb6f2250c4e52a991e324c0f63c2e10fe7c31f8",
}


def read_pcm(path):
    with wave.open(str(path)) as f:
        assert f.getframerate()==16000 and f.getsampwidth()==2 and f.getnchannels()==1
        return array.array("h",f.readframes(f.getnframes()))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("decoder","sherpa",*HASHES):p.add_argument("--"+key,type=Path,required=True)
    a=p.parse_args()
    for key,digest in HASHES.items():
        actual=hashlib.sha256(getattr(a,key).read_bytes()).hexdigest()
        assert actual==digest,key
    with tempfile.TemporaryDirectory(prefix="rc-diarization-proof-") as tmp:
        root=Path(tmp); out=root/"jfk";out.mkdir()
        subprocess.run([str(a.decoder),str(a.jfk),str(out),"--max-seconds","600",
                        "--max-pcm-bytes","125829120","--resample-16k"],check=True,timeout=90)
        l,r=(read_pcm(out/f"channel-{i}.wav") for i in (1,2))
        first=array.array("h",((x+y)//2 for x,y in zip(l,r)))
        second=read_pcm(a.french)
        combined=root/"two-public-speakers.wav"
        expected=[]; pos=0
        with wave.open(str(combined),"wb") as f:
            f.setparams((1,2,16000,0,"NONE","not compressed"))
            for label,pcm in (("A",first),("B",second),("A",first),("B",second)):
                expected.append((label,pos/16000,(pos+len(pcm))/16000))
                f.writeframes(pcm.tobytes()); f.writeframes(bytes(32000));pos+=len(pcm)+16000
        result=subprocess.run([str(a.sherpa),"--segmentation.pyannote-model="+str(a.segmentation),
                               "--embedding.model="+str(a.embedding),"--clustering.num-clusters=-1",
                               "--segmentation.num-threads=2","--embedding.num-threads=2",str(combined)],
                              check=True,text=True,capture_output=True,timeout=180)
        segments=[(float(s),float(e),label) for s,e,label in re.findall(r"(?m)^([0-9.]+) -- ([0-9.]+) (speaker_\d+)\s*$",result.stdout+result.stderr)]
        assert segments,"no valid speaker segments"
        labels={label for _,_,label in segments}
        assert len(labels)==2,f"expected two anonymous speakers; got {len(labels)}"
        mapped={}
        for expected_label,start,end in expected:
            scores={}
            for s,e,label in segments:
                overlap=max(0,min(e,end)-max(s,start))
                scores[label]=scores.get(label,0)+overlap
            match=max(scores,key=scores.get)
            assert scores[match]>2,f"missing speech in {expected_label} interval"
            assert scores[match] / sum(scores.values()) >= .98,"split/overlapping speaker label"
            previous=mapped.setdefault(expected_label,match)
            assert previous==match,"same repeated voice changed label"
        assert len(set(mapped.values()))==2,"different speakers merged"
        print(json.dumps({"duration":pos/16000,"anonymous_speakers":len(labels),
                          "reference_intervals":len(expected),"continuity":"pass","release_qualified":False}))
if __name__=="__main__":
    main()
