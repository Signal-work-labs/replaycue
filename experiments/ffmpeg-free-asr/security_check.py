"""Fail closed for every matched advisory, including native upstream commits.

OSV coverage is not complete, and the libopus vendoring provenance still needs
independent verification. This is one gate, not a certificate of safety.
"""
from pathlib import Path
import json
import sys
import tomllib
import urllib.request

ROOT = Path(__file__).resolve().parent
NATIVE = {
    "whisper.cpp v1.9.6": "96ec4d9823e9d0211944172da35f9f29134af990",
    "libopus 1.6.1 upstream": "22244de5a79bd1d6d623c32e72bf1954b56235be",
}


def main() -> int:
    with (ROOT / "decoder/Cargo.lock").open("rb") as stream:
        packages = tomllib.load(stream)["package"]
    names, queries = [], []
    for pkg in packages:
        if pkg["name"] == "replaycue-audio-decode" and "source" not in pkg:
            continue
        if pkg.get("source") != "registry+https://github.com/rust-lang/crates.io-index" or not pkg.get("checksum"):
            raise ValueError("unrecognized Rust dependency provenance")
        names.append(f'{pkg["name"]} {pkg["version"]}')
        queries.append({"package": {"ecosystem": "crates.io", "name": pkg["name"]}, "version": pkg["version"]})
    for name, commit in NATIVE.items():
        names.append(name)
        queries.append({"commit": commit})
    request = urllib.request.Request("https://api.osv.dev/v1/querybatch",
                                     data=json.dumps({"queries": queries}).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=60) as response:
        results = json.load(response)["results"]
    if not isinstance(results, list) or len(results) != len(queries):
        raise ValueError("incomplete OSV response")
    failed = False
    for name, result in zip(names, results, strict=True):
        if not isinstance(result, dict) or not set(result).issubset({"vulns"}) or not isinstance(result.get("vulns", []), list):
            raise ValueError("unexpected OSV response")
        for vuln in result.get("vulns", []):
            print(f"{name}: {vuln['id']}")
            failed = True
    print(f"Checked {len(queries)} locked dependencies/native commits; {'BLOCKED' if failed else 'no matching advisories'}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
