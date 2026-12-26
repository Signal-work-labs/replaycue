from pathlib import Path
import json, subprocess, tempfile
import direct
import ctranslate2 as ct2
import numpy as np
from tokenizers import Tokenizer
direct.verify(Path('/assets/jfk.flac'), '63a4b1e4c1dc655ac70961ffbf518acd249df237e5a0152faae9a4a836949715', 5*1024*1024)
model_path=Path('/assets/model')
if set(x.name for x in model_path.iterdir()) != set(direct.HASHES):
    raise ValueError("unexpected model files")
for name, digest in direct.HASHES.items():
    direct.verify(model_path / name, digest, 100*1024*1024)
with tempfile.TemporaryDirectory() as tmp:
    meta=json.loads(subprocess.check_output(['/usr/local/bin/replaycue-audio-decode','/assets/jfk.flac',tmp]))
    if meta['channels'] not in (1, 2):
        raise ValueError('unexpected fixture layout')
    # Probe the first channel only; speaker separation is outside this test.
    pcm=direct.read_pcm(Path(tmp)/'channel-1.wav',meta['sample_rate'],meta['frames'])
    audio=direct.resample(pcm,meta['sample_rate'])
    mel=direct.features(audio)
    frames=min(3000,(len(audio)+159)//160)
    mel.astype('<f4').tofile('/out/features.f32')
    tok=Tokenizer.from_file('/assets/model/tokenizer.json')
    sot,nts=tok.token_to_id('<|startoftranscript|>'),tok.token_to_id('<|notimestamps|>')
    model=ct2.models.Whisper('/assets/model',device='cpu',compute_type='int8',intra_threads=4)
    enc=model.encode(ct2.StorageView.from_array(mel[None,...]))
    result=model.generate(enc,[[sot,nts]],beam_size=5,return_no_speech_prob=True)[0]
    aligned=model.align(enc,[sot],[result.sequences_ids[0]],frames)[0]
    Path('/out/expected.txt').write_text(' '.join(map(str,result.sequences_ids[0]))+'\n'+' '.join(f'{i}:{j}' for i,j in aligned.alignments)+'\n')
    Path('/out/args.txt').write_text(f'{sot} {nts} {frames}\n')
    print(tok.decode(result.sequences_ids[0]))
