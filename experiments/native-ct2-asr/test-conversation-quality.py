import runpy
import unittest
from pathlib import Path

_cq=runpy.run_path(str(Path(__file__).with_name("conversation-quality.py")))
score=_cq["diarization_score"]
reason=_cq["reject_reason"]

class DiarizationScorerTests(unittest.TestCase):
    def test_overlap_and_permutation(self):
        refs=[(0,2,"A"),(1,3,"B")]
        predicted=[(0,2,2),(1,3,1)]
        x=score(refs,predicted,3)
        self.assertEqual(x["overall"]["der"],0)
        self.assertEqual(x["overlap"]["der"],0)
        self.assertEqual(x["overlap_seconds"],1)

    def test_unknown_is_not_matches(self):
        x=score([(0,2,"A")],[(0,2,0)],2)
        self.assertEqual(x["overall"]["der"],1)
        self.assertEqual(x["overall"]["confusion_seconds"],2)
        self.assertEqual(x["unknown_seconds"],2)

    def test_overlap_miss_and_false_alarm(self):
        x=score([(0,2,"A"),(1,2,"B")],[(0,3,1)],3)
        self.assertEqual(x["overall"]["miss_seconds"],1)
        self.assertEqual(x["overall"]["false_alarm_seconds"],1)
        self.assertEqual(x["overlap"]["der"],.5)

    def test_reject_reason_keeps_only_fixed_labels(self):
        self.assertEqual(reason(RuntimeError("native ASR failed: invalid word")),"invalid word")
        self.assertEqual(reason(RuntimeError("native ASR failed: कुछ text")),"exit with other output")
        self.assertEqual(reason(RuntimeError("")),"exit without message")
        self.assertEqual(reason(RuntimeError("warn\nnative ASR failed: Deadline exceeded (180s)")),"Deadline exceeded (180s)")
        self.assertEqual(reason(AssertionError("monsoon-0001.wav")),"eval check failed")
        self.assertEqual(reason(ValueError("empty hypothesis")),"empty hypothesis")

    def test_bad_bounds(self):
        with self.assertRaises(ValueError):score([(0,1,"A")],[(0,9,1)],1)

if __name__=="__main__":unittest.main()
