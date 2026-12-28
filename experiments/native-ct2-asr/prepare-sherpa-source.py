"""Materialize the pinned Sherpa source tree and source-only dependency closure.

No prebuilt Sherpa library is downloaded or executed. The compiler stage must
run with network disabled; missing nested FetchContent input fails closed.
ONNX Runtime is taken from the already locked native candidate, not duplicated.
"""
from pathlib import Path
import argparse
import hashlib
import json
import re
import subprocess
import tarfile
import urllib.request

HERE = Path(__file__).resolve().parent
LOCK = HERE / "sherpa-source-lock.json"
OLD_KISS = "febd4caeed32e33ad8b2e0bb5ea77542c40f18ec"
OLD_KISS_HASH = "497103e664168ebe39580b757adbe616f6cf85a16572af581ca7bc42d0ab13fd"


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(path,digest):
    if sha(path)!=digest:
        raise ValueError(f"source hash mismatch: {path.name}")


def fetch(row,path,cache=None):
    if cache is not None:
        local=cache/path.name
        verify(local,row["archive_sha256"])
        import shutil
        shutil.copyfile(local,path)
    else:
        subprocess.run(["curl","-fLSs","--retry","2","--max-time","180",row["archive_url"],"-o",str(path)],check=True)
        verify(path,row["archive_sha256"])


def audit(lock):
    components=[("sherpa-onnx",lock["sherpa"]["commit"]),("onnxruntime",lock["onnxruntime"]["commit"])]
    components += [(row["name"],row["commit"]) for row in lock["dependencies"]]
    if len({name for name,_ in components})!=len(components) or any(not re.fullmatch(r"[a-f0-9]{40}",commit) for _,commit in components):
        raise ValueError("invalid source inventory")
    req=urllib.request.Request("https://api.osv.dev/v1/querybatch",data=json.dumps(
        {"queries":[{"commit":commit} for _,commit in components]}).encode(),headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=60) as response:
        results=json.load(response)["results"]
    if not isinstance(results,list) or len(results)!=len(components):
        raise ValueError("incomplete OSV result")
    blocked=[]
    for (name,commit),r in zip(components,results,strict=True):
        if not isinstance(r,dict) or not isinstance(r.get("vulns",[]),list) or not set(r).issubset({"vulns"}):
            raise ValueError("invalid OSV result")
        blocked += [(name,v["id"]) for v in r.get("vulns",[])]
    if blocked:
        raise ValueError(f"source advisory gate blocked: {blocked}")
    print(f"{len(components)} pinned source commits: no matched advisories")


def materialize(root,lock,cache=None):
    root.mkdir(parents=True,exist_ok=False)
    archive=root/"sherpa-source.tar.gz"
    fetch(lock["sherpa"],archive,cache)
    with tarfile.open(archive) as t:
        # A pinned archive is still validated; do not extract escaping links.
        prefix=f"sherpa-onnx-{lock['sherpa']['commit']}/"
        for member in t.getmembers():
            if member.name==prefix[:-1]:
                continue
            if not member.name.startswith(prefix):
                raise ValueError("unexpected source archive root")
            member.name=member.name.removeprefix(prefix)
            if member.name:
                t.extract(member,root,filter="data")
    archive.unlink()
    artifacts=root/"replaycue-locked-artifacts"
    artifacts.mkdir()
    for dep in lock["dependencies"]:
        name=dep["name"]
        if not re.fullmatch(r"[a-z0-9-]+",name):
            raise ValueError("invalid archive name")
        if name=="eigen":
            # Nested Kaldi CMake recipes look for this exact source-root name.
            file=root/"eigen-5.0.1.tar.gz"
            if cache is not None:
                import shutil
                local=cache/file.name;verify(local,dep["archive_sha256"]);shutil.copyfile(local,file)
            else:
                fetch(dep,file)
            continue
        fname=name+(".zip" if name=="kissfft" else ".tar.gz")
        file=artifacts/fname
        fetch(dep,file,cache)
        recipe=root/"cmake"/dep["cmake_file"]
        text=recipe.read_text()
        if name=="kissfft":
            if OLD_KISS not in text or OLD_KISS_HASH not in text:
                raise ValueError("upstream KissFFT recipe drift")
            text=text.replace(OLD_KISS,dep["commit"]).replace(OLD_KISS_HASH,dep["archive_sha256"])
        if f"SHA256={dep['archive_sha256']}" not in text:
            raise ValueError(f"upstream recipe hash drift: {name}")
        text,n=re.subn(r'(set\([^\n ]+_URL\s+)"https://github\.com/[^"]+"',
                       lambda m:m.group(1)+'"'+f"${{CMAKE_SOURCE_DIR}}/replaycue-locked-artifacts/{fname}"+'"',
                       text,count=1)
        if n!=1:
            raise ValueError(f"upstream recipe URL drift: {name}")
        recipe.write_text(text)
    (root/"replaycue-source-lock.json").write_bytes(LOCK.read_bytes())


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory",type=Path)
    p.add_argument("--verified-cache",type=Path,help="optional local input archive cache, hashes still verified")
    args=p.parse_args()
    lock=json.loads(LOCK.read_text())
    audit(lock)
    materialize(args.directory.resolve(),lock,args.verified_cache)


if __name__=="__main__":main()
