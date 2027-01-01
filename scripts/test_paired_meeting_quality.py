import runpy
import unittest
import tempfile
import zipfile
from pathlib import Path
m=runpy.run_path(str(Path(__file__).resolve().parents[1]/"experiments/native-ct2-asr/paired-meeting-quality.py"))
class PairedQuality(unittest.TestCase):
    def test_repeat_and_overlap_one_to_one(self):
        r=[(1.,"same",False),(1.1,"same",True),(2.,"other",True),(10.,"late",False)]
        p=[(1.05,"same"),(2.,"other"),(6.,"late")]
        s=m["score"](r,p)
        self.assertEqual(s["matched_words"],2)
        self.assertEqual(s["overlap_word_recall"],.5)
        self.assertEqual(s["uncovered_reference_words"],2)
        self.assertEqual(s["time_constrained_chronological_wer"],.75)
    def test_wrong_time_not_substitution(self):
        r=[(1.,"one",False)]
        self.assertEqual(m["time_constrained_edits"](r,[(10.,"one")]),2)
        self.assertEqual(m["time_constrained_edits"](r,[(1.5,"one")]),0)
        self.assertEqual(m["time_constrained_edits"](r,[(1.5,"two")]),1)
        self.assertEqual(m["score"](r,[])["matched_timestamp_abs_p95_s"],None)
    def test_reference_window_keeps_crossing_activity_not_crossing_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"reference.zip"
            with zipfile.ZipFile(path,"w") as z:
                for channel in "ABCD":
                    segments={"A":"<s transcriber_start='1' transcriber_end='3'/>",
                              "B":"<s transcriber_start='0' transcriber_end='2.2'/>"}.get(channel,"")
                    words={"A":"<w starttime='1.5' endtime='2'>Hello</w><w starttime='2.5' endtime='2.8'>late</w>",
                           "B":"<w starttime='.5' endtime='1.1'>cut</w><w starttime='1.1' endtime='1.2'>Yes</w>"}.get(channel,"")
                    z.writestr(f"segments/test.{channel}.segments.xml",f"<root>{segments}</root>")
                    z.writestr(f"words/test.{channel}.words.xml",f"<root>{words}</root>")
            refs=m["reference"](path,"test",1,2)
            self.assertEqual([(w,o) for _,w,o in refs],[("yes",True),("hello",True),("late",False)])
            self.assertAlmostEqual(refs[0][0],.15)
    def test_exact_image_not_tag_and_invalid_asset(self):
        with self.assertRaises(ValueError):m["identity"]("replaycue:latest")
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"fixture";p.write_bytes(b"changed")
            with self.assertRaises(ValueError):m["verify"](p,"0"*64)
    def test_paired_match_partitions_no_lexical_output(self):
        refs=[(1.,"one",True),(2.,"two",True),(3.,"three",False),(4.,"four",False)]
        left=[(1.,"one"),(2.,"two")]
        right=[(1.,"one"),(3.,"three")]
        p=m["paired_matches"](refs,left,right,[(0,56000,0,48000)])
        self.assertEqual(p["reference_match_partitions"]["overlap"],{"both":1,"incumbent_only":1})
        self.assertEqual(p["reference_match_partitions"]["nonoverlap"],{"candidate_only":1,"neither":1})
        self.assertEqual(p["reference_match_by_native_plan"]["outside_native_spans"],{"neither":1})
        self.assertNotIn("three",str(p))
    def test_numeric_plan_is_bounded_and_owned(self):
        self.assertEqual(m["checked_plan"]({"plan":[[0,100,0,100],[90,200,100,200]]}),[[0,100,0,100],[90,200,100,200]])
        for plan in ([[0,100,0,100],[90,200,95,200]],[[0,100,0,True]],[[-1,100,0,100]],[]):
            with self.assertRaises(ValueError):m["checked_plan"]({"plan":plan})
    def test_simultaneous_order_not_hidden(self):
        r=[(1.,"alpha",True),(1.1,"beta",True)]
        p=[(1.,"beta"),(1.1,"alpha")]
        s=m["score"](r,p)
        self.assertEqual(s["time_constrained_word_recall"],1.)
        self.assertGreater(s["time_constrained_chronological_wer"],0)
if __name__=="__main__":unittest.main()
