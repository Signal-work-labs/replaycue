"""Report a small real-conversation diagnostic, never release authorization.

Only public CC BY 4.0 speech and reference annotations are read. No raw
recordings, transcripts, speaker identities or demographic metadata are logged.
"""
from pathlib import Path
import argparse
import hashlib
import io
import json
import math
import runpy
import re
import subprocess
import tempfile
import time
from types import SimpleNamespace
import wave
import xml.etree.ElementTree as ET
import zipfile

HERE = Path(__file__).resolve().parent
AMI = {
    "audio_url": "https://huggingface.co/datasets/FluidInference/ami-corpus-mirror/resolve/722d8891643e1e4dc62cfd0d198fa05a1646c3cc/sdm/EN2002a.Mix-Headset.wav",
    "audio_sha": "a15017d0d3c871866971ee178052a0ce3a7e44d6fbf89fc23dcab326511b65f5",
    "annotation_url": "https://groups.inf.ed.ac.uk/ami/AMICorpusAnnotations/ami_public_manual_1.6.2.zip",
    "annotation_sha": "b56e5babb2496b8795deeeda7e71178d7fbc9963f94276cf2a3f4b56ebbc9f9d",
    "slice_sha": "b29aea20df9425293b0a26b71c5d7cc4c6ba5d65f038d84f97e25a899583a172",
    "seconds": 360,
}
# Internal screening thresholds, not a certification or tuning target.
MAX_OIWER = .30
MAX_DER = .45
MAX_OVERLAP_DER = .65
# Rejected clips already count as full deletions in OIWER.
MAX_REJECTED = 5


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(url, path, digest):
    if not path.exists():
        tmp = path.with_suffix(path.suffix + ".part")
        subprocess.run(["curl", "-fLSs", "--retry", "2", "--max-time", "600", url, "-o", str(tmp)], check=True)
        if sha(tmp) != digest:
            tmp.unlink()
            raise ValueError("fixture hash mismatch")
        tmp.replace(path)
    if sha(path) != digest:
        raise ValueError("fixture hash mismatch")
    return path


def monsoon(assets):
    import pyarrow.parquet as pq
    m = json.loads((HERE / "monsoon-fixtures.json").read_text())
    url = f"https://huggingface.co/datasets/{m['dataset']}/resolve/{m['revision']}/data/test-00000-of-00001.parquet"
    table = pq.read_table(fetch(url, assets/"monsoon.parquet", m["parquet_sha256"]), columns=["audio", "lattice"])
    assert len(table) == 753
    out = []
    for row in m["rows"]:
        idx = row["index"]
        data = table["audio"][idx].as_py()["bytes"]
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise ValueError("audio row drift")
        with wave.open(io.BytesIO(data)) as w:
            assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 16000)
            assert abs(w.getnframes()/16000-row["duration"]) < .000001
        filename = f"monsoon-{idx:04d}.wav"
        (assets/filename).write_bytes(data)
        out.append((filename,table["lattice"][idx].as_py(),row["duration"]))
    return out


def reject_reason(e):
    """A fixed error label only; never transcript or audio content."""
    m = re.search(r"^native ASR failed: ([A-Za-z][A-Za-z0-9 _:.()/-]{0,60})$", str(e), re.M)
    if m:
        return m.group(1)
    if isinstance(e, RuntimeError):
        # fleurs-eval raises RuntimeError(stderr) on a non-zero exit; empty
        # stderr means the process died without reporting, e.g. OOM-killed.
        return "exit without message" if not str(e).strip() else "exit with other output"
    if isinstance(e, json.JSONDecodeError):
        return "unparsable output"
    if isinstance(e, AssertionError):
        return "eval check failed"
    if isinstance(e, ValueError) and str(e) == "empty hypothesis":
        return "empty hypothesis"
    return type(e).__name__


def language_diagnostic(args):
    from voi_oiwer import oiwer
    native = runpy.run_path(str(HERE/"fleurs-eval.py"))["native"]
    samples = monsoon(args.assets)
    stats = {}
    for kind,model in (("multilingual-small",args.baseline),("hindi-small",args.specialized)):
        errors=words=rejected=0
        reasons={}
        wall=0.
        for file, lattice, duration in samples:
            start=time.monotonic()
            try:
                out = native(SimpleNamespace(image=args.image, assets=args.assets, model=model, vad=args.vad),file,"hi",kind)
                hypothesis = "".join(w["word"] for w in out["words"])
                if not hypothesis.strip():
                    raise ValueError("empty hypothesis")
            except Exception as e:
                # Full reference deletions, never remove failed clips.
                hypothesis = ""
                rejected += 1
                reasons[reject_reason(e)] = reasons.get(reject_reason(e), 0) + 1
            _,_,_,_,ops,n,*_ = oiwer(hypothesis,lattice,"hindi")
            if n <= 0:
                raise ValueError("invalid reference word count")
            errors += sum(ops); words += n; wall += time.monotonic()-start
        stats[kind] = {"errors":errors,"reference_words":words,"rejected":rejected,"oiwer":errors/words,
                       "audio_seconds":round(sum(x[2] for x in samples), 2), "elapsed_seconds":round(wall,2),
                       "reject_reasons":reasons}
    stats["screening_passed"] = (stats["hindi-small"]["rejected"] <= MAX_REJECTED and
                                 stats["hindi-small"]["oiwer"] <= MAX_OIWER and
                                 stats["hindi-small"]["oiwer"] <= .8 * stats["multilingual-small"]["oiwer"])
    return stats


def reference_ami(assets):
    src=fetch(AMI["audio_url"],assets/"ami-source.wav",AMI["audio_sha"])
    annotation=fetch(AMI["annotation_url"],assets/"ami-annotations.zip",AMI["annotation_sha"])
    clip=assets/"ami-first-360s.wav"
    with wave.open(str(src)) as in_file,wave.open(str(clip),"wb") as out:
        assert (in_file.getnchannels(),in_file.getsampwidth(),in_file.getframerate())==(1,2,16000)
        out.setparams(in_file.getparams())
        out.writeframes(in_file.readframes(AMI["seconds"]*16000))
    assert sha(clip)==AMI["slice_sha"]
    refs=[]
    with zipfile.ZipFile(annotation) as z:
        for sp in "ABCD":
            root=ET.fromstring(z.read(f"segments/EN2002a.{sp}.segments.xml"))
            for x in root:
                a,b=float(x.attrib["transcriber_start"]),float(x.attrib["transcriber_end"])
                if 0<=a<AMI["seconds"] and b>a:
                    refs.append((a,min(b,AMI["seconds"]),sp))
    assert len(refs)==110
    return clip,refs


def diarization_score(refs, predictions, seconds, frame=.01):
    """Frame-based DER, no collar, global optimal one-to-one label assignment.

    Unknown (0) counts as speaker activity but is never mapped to a reference.
    Overlap is scored separately, using the same global mapping.
    """
    if not math.isfinite(seconds) or not 0 < seconds <= 28800:
        raise ValueError("invalid recording duration")
    frames=round(seconds/frame)
    if frames <= 0:
        raise ValueError("no frames")
    def raster(segments):
        out=[set() for _ in range(frames)]
        for a,b,sp in segments:
            if not all(map(math.isfinite,(a,b))) or not 0<=a<b<=seconds+.002:
                raise ValueError("invalid segment bounds")
            for i in range(max(0, round(a/frame)),min(frames,round(b/frame))):
                out[i].add(sp)
        return out
    ref,hyp = raster(refs),raster(predictions)
    rlabels=sorted({s for x in ref for s in x})
    hlabels=sorted({s for x in hyp for s in x if s != 0})
    if not rlabels or len(rlabels)>16 or len(hlabels)>16:
        raise ValueError("unsupported speaker count")
    weights={(p,r):0 for p in hlabels for r in rlabels}
    for r,h in zip(ref,hyp):
        for p in h:
            if p!=0:
                for s in r:weights[p,s]+=1
    # DP over reference labels, each prediction can be unmatched.
    states={0:(0,{})}
    for p in hlabels:
        nxt=dict(states)
        for used,(score,mapping) in states.items():
            for i,s in enumerate(rlabels):
                if used & (1<<i):
                    continue
                mask=used|(1<<i); value=score+weights[p,s]
                if mask not in nxt or value>nxt[mask][0]:
                    nxt[mask]=(value,{**mapping,p:s})
        states=nxt
    _,mapping=max(states.values(),key=lambda x:x[0])
    all_counts=[0,0,0,0]; overlap=[0,0,0,0]
    overlap_frames=unknown_frames=0
    for r,h in zip(ref,hyp):
        correct=sum(mapping.get(p) in r for p in h if p!=0)
        counts=(len(r),max(0,len(r)-len(h)),max(0,len(h)-len(r)),min(len(r),len(h))-correct)
        for i,value in enumerate(counts):all_counts[i]+=value
        if len(r)>1:
            overlap_frames+=1
            for i,value in enumerate(counts):overlap[i]+=value
        if 0 in h:unknown_frames+=1
    def aggregate(c):
        return dict(reference_speaker_seconds=round(c[0]*frame,3),miss_seconds=round(c[1]*frame,3),
                    false_alarm_seconds=round(c[2]*frame,3),confusion_seconds=round(c[3]*frame,3),
                    der=sum(c[1:])/c[0] if c[0] else None)
    return {"overall":aggregate(all_counts),"overlap":aggregate(overlap),"reference_speakers":len(rlabels),
            "predicted_known_speakers":len(hlabels),"overlap_seconds":round(overlap_frames*frame,3),
            "unknown_seconds":round(unknown_frames*frame,3)}


def meeting_diagnostic(args):
    clip,reference=reference_ami(args.assets)
    start=time.monotonic()
    out=subprocess.run(["docker","run","--rm","--network","none","--read-only","--cap-drop","ALL",
        "--security-opt","no-new-privileges","--memory","2g","--cpus","2","--pids-limit","128",
        "-v",f"{clip}:/clip.wav:ro","-v",f"{args.segmentation}:/seg.onnx:ro","-v",f"{args.embedding}:/embed.onnx:ro",
        "--entrypoint","/opt/diarization/bin/replaycue-diarize",args.diarized_image,
        "/seg.onnx","/embed.onnx","/clip.wav","120"],capture_output=True,text=True,timeout=1800,check=True)
    preds=[]
    for line in out.stdout.splitlines():
        a,b,p=line.split()
        preds.append((float(a),float(b),int(p)))
    result=diarization_score(reference,preds,AMI["seconds"])
    result["elapsed_seconds"]=round(time.monotonic()-start,2)
    result["screening_passed"] = (result["overall"]["der"]<=MAX_DER and
                                  result["overlap"]["der"] is not None and
                                  result["overlap"]["der"]<=MAX_OVERLAP_DER)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("assets","baseline","specialized","vad","segmentation","embedding"):
        p.add_argument("--"+k,type=lambda x:Path(x).resolve(),required=True)
    p.add_argument("--image",required=True)
    p.add_argument("--diarized-image",required=True)
    p.add_argument("--report-only",action="store_true",help="Exploratory metrics are not an affirmative release qualification")
    args=p.parse_args()
    for image in (args.image,args.diarized_image):
        if not re.fullmatch(r"sha256:[a-f0-9]{64}",image):
            raise ValueError("exact local image ID required")
        actual=subprocess.check_output(["docker","image","inspect",image,"--format","{{.Id}} {{.Architecture}}"],text=True).strip()
        if actual!=image+" arm64":
            raise ValueError("candidate image identity or architecture mismatch")
    args.assets.mkdir(parents=True,exist_ok=True)
    args.assets.chmod(0o755)
    # Re-verify both ASR model inputs; never accept an unpinned model.
    hindi=runpy.run_path(str(HERE/"hindi-eval.py"))["FILES"]
    for f,digest in hindi.items():assert sha(args.specialized/f)==digest
    baseline={
        "config.json":"b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828",
        "model.bin":"3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
        "tokenizer.json":"fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
        "vocabulary.txt":"34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
    }
    for f,digest in baseline.items():assert sha(args.baseline/f)==digest
    assert sha(args.vad)=="59892301a48e373121ff29ef512598b4e5ff7ebba1a461e05d490fb3c21b354b"
    assert sha(args.segmentation)=="220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079"
    assert sha(args.embedding)=="6928c40c3b5c695352998c261cb6f2250c4e52a991e324c0f63c2e10fe7c31f8"
    language=language_diagnostic(args);print(json.dumps({"monsoon":language}),flush=True)
    meeting=meeting_diagnostic(args);print(json.dumps({"ami":meeting}),flush=True)
    passed=language["screening_passed"] and meeting["screening_passed"]
    print(json.dumps({"screening_passed":passed,"release_qualified":False}),flush=True)
    return 0 if passed or args.report_only else 1


if __name__=="__main__":
    raise SystemExit(main())
