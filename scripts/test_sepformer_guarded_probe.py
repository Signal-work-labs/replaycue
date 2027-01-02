import copy
from datetime import datetime,timezone,timedelta
from pathlib import Path
import runpy
import unittest
import tempfile
import hashlib
import wave
import json
m=runpy.run_path(str(Path(__file__).resolve().parents[1]/"experiments/sepformer-whamr16k/guarded_probe.py"))
IMAGE="sha256:"+"1"*64
NOW=datetime(2027,1,1,12,tzinfo=timezone.utc)
class GuardedProbe(unittest.TestCase):
    def report(self):
        return {"descriptor":{"name":"grype","version":"test","configuration":{"fail-on-severity":"medium","only-fixed":False,"only-notfixed":False,"ignore-wontfix":"","exclude":[],"vex-documents":[]},"db":{"status":{"valid":True,"built":NOW.isoformat()}}},
                "source":{"type":"image","target":{"imageID":IMAGE,"architecture":"arm64","os":"linux"}},
                "matches":[]}
    def test_clean_exact_scan(self):
        self.assertEqual(m["validate_scan"](self.report(),IMAGE,NOW)["image"],IMAGE)
    def test_advisory_gate_not_weakened(self):
        for sev in ("Medium","High","Critical"):
            r=self.report();r["matches"].append({"vulnerability":{"severity":sev}})
            with self.assertRaises(ValueError):m["validate_scan"](r,IMAGE,NOW)
    def test_invalid_report_or_stale_db(self):
        for key,val in [("imageID","sha256:"+"2"*64),("architecture","amd64")]:
            r=self.report();r["source"]["target"][key]=val
            with self.assertRaises(ValueError):m["validate_scan"](r,IMAGE,NOW)
        r=self.report();r["descriptor"]["db"]["status"]["built"]=(NOW-timedelta(days=2)).isoformat()
        with self.assertRaises(ValueError):m["validate_scan"](r,IMAGE,NOW)
        r=self.report();r["descriptor"]["db"]["status"]["valid"]=False
        with self.assertRaises(ValueError):m["validate_scan"](r,IMAGE,NOW)
    def test_filtering_not_accepted(self):
        for key,val in (("only-fixed",True),("ignore-wontfix",True),("fail-on-severity","critical"),("exclude",["bad"]),("vex-documents",["bad"])):
            r=self.report();r["descriptor"]["configuration"][key]=val
            with self.assertRaises(ValueError):m["validate_scan"](r,IMAGE,NOW)
    def test_exact_osv_cardinality_and_no_advisories(self):
        v={"torch":"2.16.0","speechbrain":"1.1.2"}
        self.assertEqual(m["validate_osv"](v,{"results":[{},{}]})["advisory_matches"],0)
        for response in ({"results":[{}]}, {"results":[{"vulns":[{"id":"TEST"}]},{}]}):
            with self.assertRaises(ValueError):m["validate_osv"](v,response)
    def test_image_config_and_exact_installed_code(self):
        config={"Entrypoint":["python","-B","/opt/sep/separator.py"],"User":"65532:65532","Cmd":None,
          "Env":["PYTHONPATH=/opt/sep/site","PYTHONNOUSERSITE=1","PYTHONDONTWRITEBYTECODE=1",
            "HF_HUB_OFFLINE=1","HF_DATASETS_OFFLINE=1","TRANSFORMERS_OFFLINE=1","HOME=/tmp",
            "OMP_NUM_THREADS=2","MKL_NUM_THREADS=2","OPENBLAS_NUM_THREADS=2"]}
        m["validate_image_config"](config)
        for patch in ({"User":"root"},{"Entrypoint":["python","different.py"]},{"Cmd":["--other"]},
          {"Env":config["Env"]+["PYTHONPATH=/other"]},{"Env":config["Env"]+["LD_PRELOAD=/bad.so"]}):
            with self.assertRaises(ValueError):m["validate_image_config"](dict(config,**patch))
        versions=json.loads((m["HERE"]/"versions.json").read_text())
        source=m["source_manifest"]()
        receipt={"packages":[[name,version+("+cpu" if name in ("torch","torchaudio") else "")] for name,version in versions.items()],
                 "file_sha256":{k:source[k] for k in m["IMAGE_FILES"]}}
        self.assertEqual(m["validate_installed"](versions,receipt),source)
        for change in ({"file_sha256":dict(receipt["file_sha256"],**{"separator.py":"0"*64})},
            {"packages":receipt["packages"]+[receipt["packages"][0]]},
            {"packages":[[k,v+"+other"] if k=="numpy" else [k,v] for k,v in receipt["packages"]]}):
            with self.assertRaises(ValueError):m["validate_installed"](versions,dict(receipt,**change))

    def test_calibration_resource_and_stream_digest(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)
            for i in range(2):
                with wave.open(str(out/f"anonymous-{i}.wav"),"wb") as w:
                    w.setparams((1,2,16000,0,"NONE","not compressed"));w.writeframes(bytes([i,0])*1920000)
            hashes=[hashlib.sha256((out/f"anonymous-{i}.wav").read_bytes()).hexdigest() for i in range(2)]
            result={"release_qualified":False,"model_manifest_sha256":m["MODEL"],"source_sha256":m["FIXTURE_SHA"],
                    "frames":1920000,"duration_ms":120000,"sample_rate":16000,"chunks":79,
                    "process_peak_rss_bytes":1000,"cgroup_memory_peak_bytes":2000,"cgroup_memory_limit_bytes":m["MEMORY"],
                    "separation_elapsed_s":75.0,"model_load_s":2.0,"stream_sha256":hashes}
            self.assertEqual(m["validate_calibration"](result,out)["elapsed_seconds"],77.)
            for k,value in (("chunks",78),("separation_elapsed_s",301.),("frames",1919999),("stream_sha256",["0"*64,"1"*64])):
                bad=copy.deepcopy(result);bad[k]=value
                with self.assertRaises(ValueError):m["validate_calibration"](bad,out)
    def test_probe_shape_resource_and_provenance(self):
        h={"model_manifest_sha256":m["MODEL"],"source_sha256":m["FIXTURE_SHA"],
           "model_load_s":2.0,"release_qualified":False}
        r={"release_qualified":False,"output_shape":[2,48000],"probe_inference_seconds":1.0,
           "process_peak_rss_bytes":100000,"cgroup_memory_peak_bytes":200000,
           "cgroup_memory_limit_bytes":m["MEMORY"],"rms_streams":[.1,.2]}
        self.assertEqual(m["validate_probe"](h,r)["estimated_79_window_seconds"],81.)
        for k,value in (("cgroup_memory_peak_bytes",m["MEMORY"]+1),("output_shape",[1,48000]),
                        ("probe_inference_seconds",float("nan")),("cgroup_memory_limit_bytes",None)):
            q=copy.deepcopy(r);q[k]=value
            with self.assertRaises(ValueError):m["validate_probe"](h,q)
        h["source_sha256"]="0"*64
        with self.assertRaises(ValueError):m["validate_probe"](h,r)

if __name__=="__main__":unittest.main()
