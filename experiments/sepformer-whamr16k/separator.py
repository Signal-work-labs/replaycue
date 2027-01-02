#!/usr/bin/env python3
"""Isolated, research-only SepFormer WHAMR16k public-fixture separator.

Official model revision 21a5b500c6f52fddc387c5d9e5fb13ffd6f039c5 (Apache-2.0 card).
Do not execute downloaded hyperpyyaml or load arbitrary pickle objects; instantiate
known reviewed architecture and load exact state tensors using weights_only=True.
No network, user recordings, speaker identity, or application integration.
"""
import argparse
import hashlib
import json
import math
import resource
import sys
import time
from pathlib import Path
import wave

RATE=16000
WINDOW=3*RATE
HOP=WINDOW//2
MAX_SAMPLES=120*RATE
WEIGHTS={
 "encoder.ckpt":"31d23d395a408b887b8f6ac01e477f00bcba27f95785426359fb52d52f1dc6ed",
 "decoder.ckpt":"2d959cb46de5b15f008bf5476cf7c19bc680b310c7e10883e3eddfdbde533cb8",
 "masknet.ckpt":"e5fb8c690668e5d1bbbc9a8256974577093a09cd08e845e9f30024fdd33472ce",
}
MODEL_MANIFEST=hashlib.sha256(json.dumps(WEIGHTS,sort_keys=True,separators=(",",":")).encode()).hexdigest()
FIXTURES={
 "TS3003a-540-120.wav":"b46c2eef4d046495963588d435cd9601b862b2045102ec71cf5003e60e852851",
}

def digest(p):
 with Path(p).open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def verify(p,h):
 if not Path(p).is_file() or digest(p)!=h:raise ValueError("pinned artifact mismatch")

def load_audio(p):
 import numpy as np
 verify(p,FIXTURES[p.name])
 with wave.open(str(p),"rb") as w:
  if (w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getcomptype())!=(1,2,RATE,"NONE") or not 0<w.getnframes()<=MAX_SAMPLES:
   raise ValueError("invalid public fixture")
  frames=w.getnframes();raw=w.readframes(frames)
  if len(raw)!=frames*2:raise ValueError("truncated fixture")
 return np.frombuffer(raw,dtype="<i2").astype(np.float32)/32768.

def load_model(weights):
 import torch
 from speechbrain.lobes.models.dual_path import Encoder,Decoder,SBTransformerBlock,Dual_Path_Model
 torch.set_num_threads(2);torch.set_num_interop_threads(1)
 # Exact reviewed official inference hyperparameters; no YAML object creation.
 enc=Encoder(kernel_size=16,out_channels=256,in_channels=1)
 def transformer():
  return SBTransformerBlock(num_layers=8,d_model=256,nhead=8,d_ffn=1024,dropout=0,
          activation="relu",use_positional_encoding=True,norm_before=True,attention_type="regularMHA")
 mask=Dual_Path_Model(num_spks=2,in_channels=256,out_channels=256,num_layers=2,K=250,
       intra_model=transformer(),inter_model=transformer(),norm="ln",
       linear_layer_after_inter_intra=False,skip_around_intra=True,use_global_pos_enc=False)
 dec=Decoder(in_channels=256,out_channels=1,kernel_size=16,stride=8,bias=False)
 modules=(("encoder",enc),("masknet",mask),("decoder",dec))
 params=0
 for name,m in modules:
  path=weights/(name+".ckpt");verify(path,WEIGHTS[path.name])
  state=torch.load(path,map_location="cpu",weights_only=True)
  if not isinstance(state,dict) or not all(type(k) is str and isinstance(v,torch.Tensor) and torch.isfinite(v).all().item() for k,v in state.items()):
   raise ValueError("unexpected weight state")
  m.load_state_dict(state,strict=True);m.eval()
  params+=sum(p.numel() for p in m.parameters())
  del state
 return enc,mask,dec,params

def infer_window(modules,x):
 import torch
 import numpy as np
 enc,mask,dec,_=modules
 if len(x)!=WINDOW:raise ValueError("expected fixed 3s window")
 with torch.inference_mode():
  mix=torch.from_numpy(x).unsqueeze(0)
  mix_w=enc(mix);est_mask=mask(mix_w)
  sep_h=torch.stack([mix_w]*2)*est_mask
  est=torch.cat([dec(sep_h[i]).unsqueeze(-1)for i in range(2)],dim=-1)
  if est.size(1)<mix.size(1):
   est=torch.nn.functional.pad(est,(0,0,0,mix.size(1)-est.size(1)))
  est=est[:,:mix.size(1),:]
  out=est.squeeze(0).T.contiguous().numpy().copy()
 if out.shape!=(2,WINDOW) or not np.isfinite(out).all(): raise ValueError("invalid 2-stream output")
 return out

def permute(prev,cur):
 import numpy as np
 # Compare the same physical overlap only. No identity, embeddings or global labels.
 a=prev[:,HOP:];b=cur[:,:HOP]
 def corr(x,y):
  z=float(np.linalg.norm(x))*float(np.linalg.norm(y))
  return float(np.dot(x,y)/z) if z>1e-9 else 0.
 direct=corr(a[0],b[0])+corr(a[1],b[1]);swap=corr(a[0],b[1])+corr(a[1],b[0])
 if swap>direct:cur=cur[::-1].copy()
 return cur,swap>direct,abs(swap-direct),max(swap,direct)

def current_rss():
 peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
 def read(p):
  try:return int(Path(p).read_text().strip())
  except (OSError,ValueError):return None
 return {"process_peak_rss_bytes":peak_kib*1024,"cgroup_memory_peak_bytes":read("/sys/fs/cgroup/memory.peak"),
         "cgroup_memory_limit_bytes":read("/sys/fs/cgroup/memory.max")}

def run(x,modules,deadline):
 import numpy as np
 frames=len(x);out=np.zeros((2,frames),np.float32);norm=np.zeros(frames,np.float32)
 ramp=np.linspace(0.,1.,HOP,endpoint=False,dtype=np.float32)
 prev=None;swaps=0;ambiguous=0;chunks=0;low_corr=0;begin=time.monotonic()
 for start in range(0,frames,HOP):
  if time.monotonic()-begin>deadline:raise TimeoutError("separator time budget exceeded")
  length=min(WINDOW,frames-start)
  if start and length<=HOP and start+HOP>=frames:break
  segment=np.zeros(WINDOW,np.float32);segment[:length]=x[start:start+length]
  cur=infer_window(modules,segment)
  if prev is not None:
   cur,swapped,margin,strength=permute(prev,cur)
   swaps+=swapped;ambiguous+=margin<.05;low_corr+=strength<.2
  weights=np.ones(WINDOW,np.float32)
  if start>0:weights[:HOP]=ramp
  if start+WINDOW<frames:weights[HOP:]=1.-ramp
  out[:,start:start+length]+=cur[:,:length]*weights[:length]
  norm[start:start+length]+=weights[:length]
  prev=cur;chunks+=1
  if chunks%10==0:print(json.dumps({"chunks_completed":chunks,"elapsed_s":round(time.monotonic()-begin,2),**current_rss()}),flush=True)
 if time.monotonic()-begin>deadline:raise TimeoutError("separator time budget exceeded")
 if not np.all(norm>0):raise ValueError("stitching uncovered samples")
 out/=norm
 if not np.isfinite(out).all():raise ValueError("nonfinite stitched output")
 peak=float(np.max(np.abs(out)))
 gain=min(1.,.98/peak) if peak else 1.
 reconstruction_rms=float(np.sqrt(np.mean(np.square(out.sum(axis=0)-x))))
 out*=gain
 return out,{"chunks":chunks,"permutation_swaps":swaps,"ambiguous_permutation_windows":ambiguous,
             "low_correlation_windows":low_corr,"gain":gain,"raw_peak":peak,"mixture_reconstruction_rms":reconstruction_rms,
             "separation_elapsed_s":round(time.monotonic()-begin,2),**current_rss()}

def write_wav(p,a):
 import numpy as np
 pcm=np.clip(np.rint(a*32768.),-32768,32767).astype("<i2")
 with wave.open(str(p),"wb") as w:
  w.setparams((1,2,RATE,0,"NONE","not compressed"));w.writeframes(pcm.tobytes())
 return digest(p)

def main():
 if sys.platform!="linux":raise RuntimeError("model execution requires guarded disposable Linux ARM64 container")
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument("--fixture",required=True,type=Path);p.add_argument("--weights",required=True,type=Path)
 p.add_argument("--out",type=Path);p.add_argument("--probe",action="store_true")
 p.add_argument("--deadline",type=float,default=300.)
 a=p.parse_args()
 if a.fixture.name not in FIXTURES:raise ValueError("only pinned public fixture")
 if not 0<a.deadline<=300:raise ValueError("deadline")
 begin=time.monotonic();x=load_audio(a.fixture)
 model=load_model(a.weights)
 info={"model_manifest_sha256":MODEL_MANIFEST,"parameters":model[-1],
       "model_load_s":round(time.monotonic()-begin,3),"window_seconds":3,"hop_seconds":1.5,
       "source_sha256":digest(a.fixture),"release_qualified":False,**current_rss()}
 print(json.dumps(info),flush=True)
 if a.probe:
  import numpy as np
  t=time.monotonic();y=infer_window(model,x[:WINDOW].copy())
  print(json.dumps({"probe_inference_seconds":round(time.monotonic()-t,3),"output_shape":list(y.shape),
       "rms_streams":[float(np.sqrt(np.mean(v*v)))for v in y],**current_rss(),"release_qualified":False}),flush=True);return
 if a.out is None:raise ValueError("require explicit disposable output dir")
 out,stats=run(x,model,a.deadline)
 ph=[]
 for i in range(2):
  dest=a.out/f"anonymous-{i}.wav"
  ph.append(write_wav(dest,out[i]))
 print(json.dumps({**info,**stats,"stream_sha256":ph,"frames":len(x),"sample_rate":RATE,
       "duration_ms":len(x)//16,"release_qualified":False}),flush=True)

if __name__=="__main__":main()
