"""Fail-closed OSV gate on every PyPI/Rust lock and exact known native commit."""
from pathlib import Path
import json
import re
import sys
import tomllib
import urllib.request

ROOT = Path(__file__).resolve().parent
NATIVE = {
    "CTranslate2 4.9.4": "b2dc7a95117021d02025914bc5d98c4692e385e5",
    "ONNX Runtime 1.32.0": "fab30a46491a40f5e4c968b80e8a59acbbb91b53",
    "tokenizers 0.23.3": "301277072263fb3830eb66eec7e47adadf76f1dc",
    "NumPy 2.5.5": "afcbc6d21a88a7b59c5bfe115198e24ed51b3dae",
    "Silero VAD 6.3 upstream": "63d4a2a7bfce8cd9bb39ed8fa0afcb5236d73e01",
    "nlohmann JSON 3.12.0 upstream": "55f93686c01528224f448c19128836e7df245f72",
    "utf8proc 2.12.0 upstream": "79cdd5ab40c79afa559f689ffc13b76812dee1ac",
    "libopus 1.6.1 upstream": "22244de5a79bd1d6d623c32e72bf1954b56235be",
}


def main():
    names, queries = [], []
    for file in ("requirements.txt",):
        for name, version in re.findall(r"(?m)^([\w-]+)==([^\s]+)", (ROOT/file).read_text()):
            names.append(f"{name} {version}")
            queries.append({"package": {"ecosystem": "PyPI", "name": name}, "version": version})
    with (ROOT/"../ffmpeg-free-asr/decoder/Cargo.lock").open("rb") as stream:
        for p in tomllib.load(stream)["package"]:
            if p["name"] == "replaycue-audio-decode" and "source" not in p:
                continue
            if p.get("source") != "registry+https://github.com/rust-lang/crates.io-index" or not p.get("checksum"):
                raise ValueError("unrecognized crate source")
            names.append(f'{p["name"]} {p["version"]}')
            queries.append({"package": {"ecosystem": "crates.io","name": p["name"]}, "version": p["version"]})
    for name, commit in NATIVE.items():
        names.append(name)
        queries.append({"commit": commit})
    req = urllib.request.Request("https://api.osv.dev/v1/querybatch", data=json.dumps({"queries": queries}).encode(), headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=60) as response:
        results = json.load(response)["results"]
    if not isinstance(results,list) or len(results)!=len(queries):
        raise ValueError("incomplete OSV response")
    failed = False
    for name,result in zip(names,results,strict=True):
        if not isinstance(result,dict) or not set(result).issubset({"vulns"}) or not isinstance(result.get("vulns",[]),list):
            raise ValueError("unexpected OSV response")
        for vuln in result.get("vulns",[]):
            print(f"{name}: {vuln['id']}")
            failed=True
    print(f"{len(queries)} dependency/native/artifact queries: {'BLOCKED' if failed else 'no matched advisories'}")
    return int(failed)

if __name__=="__main__":
    sys.exit(main())
