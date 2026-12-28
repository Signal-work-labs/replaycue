"""Compare exact native Hindi profiles on nine preselected public FLEURS clips.

This is a small screening gate; it is not conversational Hindi/Hinglish release
qualification. Rejections count as full reference deletions and block the gate.
"""
from pathlib import Path
import argparse,hashlib,json,runpy,subprocess,time
from types import SimpleNamespace

helper=runpy.run_path(str(Path(__file__).with_name("fleurs-eval.py")))
native,units,edit=map(helper.__getitem__,("native","units","edit"))
PINS=[
"38cf0e883d64ae257288bce89cf41a9c4a693b218c3381d5bd462d90bf7b7ed6",
"39f91e5112c883518169024a6853921d2f4bea402f1e6a3bd3c05d99f9a5fae9",
"3423fa5ade955d770be244a88158ae875d0b30d84b5fda63a682aa2042ccccf3",
"82c6f2f156f1e2a2bfbc2c88e228c102e304e92ba228ef7f7171ecceb359af01",
"4641aae648169bbdd1be72e8c940a2773390a3753d6aac04febb9ff05afd42a4",
"3a0e7c20df4f601e65045bd80b376fb4190ac70dc43dcb8d8cd1b8e2a9d3d3b1",
"16222cd2193f43b92242a375ab66c7ace5c15ff77d780a02d5b3f2326f5da5e5",
"69e66f2b7ad1ebaa1a5ecb5d16b726d28f23cc39f833e99f0811db609c2f54bc",
"bc5230a5dd011fce5c2aa6a13648a461270d2b74370df31e8890cc15d72c1076"]
DATA="https://huggingface.co/datasets/FluidInference/fleurs-full/resolve/1cca811bb8ea4d370345f108f00518167040282c/hi_in/"
MODEL="https://huggingface.co/collabora/faster-whisper-small-hindi/resolve/92e09a8982af971cf2033ed592d4ef8b249baad2/"
FILES={"config.json":"a009751ea519c21514a766f08b33784c0ce0aef4f3fafdc3687f56e33ef35b1a",
"tokenizer.json":"27fc476bfe7f17299480be2273fc0608e4d5a99aba2ab5dec5374b4482d1a566",
"vocabulary.json":"5ad28279db5e546349708b9a74736e2c018737ac5a600f1048f1f26c99b85b47",
"preprocessor_config.json":"a6a76d28c93edb273669eb9e0b0636a2bddbb1272c3261e47b7ca6dfdbac1b8d",
"model.bin":"0ad00358a5dd71fc8e094a768caa1f67dad9dbb107641cc6323502a0bf7c2ef7"}

def fetch(base,name,where,digest):
    p=where/name
    if not p.exists():subprocess.run(["curl","-fLSs","--retry","3","--max-time","600",base+name,"-o",str(p)],check=True)
    with p.open("rb") as f:actual=hashlib.file_digest(f,"sha256").hexdigest()
    assert actual==digest,name
    p.chmod(0o644)
    return p

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--image",required=True)
    for key in ("assets","baseline","specialized","vad"):p.add_argument("--"+key,type=lambda x:Path(x).resolve(),required=True)
    a=p.parse_args()
    a.specialized.mkdir(exist_ok=True);a.specialized.chmod(0o755)
    for name,digest in FILES.items():fetch(MODEL,name,a.specialized,digest)
    # The pinned conversion explicitly has no model-default suppression list.
    # Verify its timestamp layout and keep the native accuracy gates intact.
    config=json.loads((a.specialized/"config.json").read_text())
    vocab=json.loads((a.specialized/"vocabulary.json").read_text())
    assert config["suppress_ids"]==[] and config["suppress_ids_begin"]==[220,50257]
    assert len(vocab)==51865 and vocab[50257]=="<|endoftext|>" and vocab[50363]=="<|notimestamps|>"
    assert all(x.startswith("<|") and x.endswith("|>") for x in vocab[50258:])
    assert vocab[50364:]==[f"<|{i/50:.2f}|>" for i in range(1501)]
    ref_file=fetch(DATA,"hi_in.trans.txt",a.assets,"11eea71070b83b41501119abe92dd46cdd2d59019b7d0b4434ef60b533a710dd")
    refs=dict(x.split(" ",1) for x in ref_file.read_text().splitlines() if x.strip())
    names=[f"hi_in_{i:04d}.wav" for i in range(len(PINS))]
    for name,digest in zip(names,PINS):fetch(DATA,name,a.assets,digest)
    stats={}
    for kind,model in (("multilingual-small",a.baseline),("hindi-small",a.specialized)):
        args=SimpleNamespace(image=a.image,assets=a.assets,model=model,vad=a.vad)
        errors=total=rejected=0;elapsed=0.
        for name in names:
            ref=units(refs[Path(name).stem],"hi");total+=len(ref)
            start=time.monotonic()
            try:
                out=native(args,name,"hi",kind)
                pred="".join(w["word"] for w in out["words"])
                error=edit(ref,units(pred,"hi"))
                assert any("\u0900"<=c<="\u097f" for c in pred),"wrong script"
            except Exception as exc:
                error=len(ref);rejected+=1
                print(json.dumps({"model":kind,"file":name,"rejected":str(exc)}),flush=True)
            seconds=time.monotonic()-start;errors+=error;elapsed+=seconds
            print(json.dumps({"model":kind,"file":name,"errors":error,"units":len(ref),"seconds":round(seconds,2)}),flush=True)
        stats[kind]={"errors":errors,"units":total,"rejected":rejected,"wer":errors/total,"elapsed_seconds":round(elapsed,2)}
    print(json.dumps(stats,indent=2),flush=True)
    baseline,hindi=stats["multilingual-small"],stats["hindi-small"]
    passed=not hindi["rejected"] and hindi["wer"]<=.30 and hindi["wer"]<=.8*baseline["wer"]
    print(json.dumps({"screening_gate_passed":passed,"release_qualified":False,"reason":"Small read-speech screening only; conversational Hindi and Hinglish still need representative evaluation"}),flush=True)
    assert passed,"Hindi-specialized model did not pass the predefined screening gate"

if __name__=="__main__":main()
