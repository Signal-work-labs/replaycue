"""Synthetic waveform arithmetic only; never imports or executes the model."""
from pathlib import Path
import runpy
import unittest
import numpy as np
m=runpy.run_path(str(Path(__file__).with_name("separator.py")))
class Stitching(unittest.TestCase):
    def test_window_permutation_and_sample_count(self):
        # Distinguishable deterministic test signals; model output is mocked.
        frames=m["WINDOW"]+m["HOP"]
        x=np.arange(frames,dtype=np.float32)/m["RATE"]
        count=[0]
        def mock(_model,z):
            a=np.stack([.2*np.sin(z*31),.3*np.cos(z*53)])
            count[0]+=1
            return a if count[0]==1 else a[::-1].copy()
        globals_=m["run"].__globals__
        orig=globals_["infer_window"];mem=globals_["current_rss"]
        try:
            globals_["infer_window"]=mock;globals_["current_rss"]=lambda:{}
            out,stats=m["run"](x,None,60)
        finally:
            globals_["infer_window"]=orig;globals_["current_rss"]=mem
        np.testing.assert_allclose(out,np.stack([.2*np.sin(x*31),.3*np.cos(x*53)]),atol=1e-6)
        self.assertEqual(stats["chunks"],2)
        self.assertEqual(stats["permutation_swaps"],1)
        self.assertEqual(out.shape,(2,frames))
    def test_silent_ambiguity_does_not_invent_identity(self):
        z=np.zeros((2,m["WINDOW"]),np.float32)
        out,swap,margin,corr=m["permute"](z,z)
        self.assertFalse(swap);self.assertEqual(margin,0);self.assertEqual(corr,0)
        np.testing.assert_array_equal(out,z)
if __name__=="__main__":unittest.main()
