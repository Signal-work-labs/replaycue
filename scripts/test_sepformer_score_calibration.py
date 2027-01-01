import runpy
import unittest
from pathlib import Path
m=runpy.run_path(str(Path(__file__).resolve().parents[1]/"experiments/sepformer-whamr16k/score_calibration.py"))
class SeparationScore(unittest.TestCase):
    def test_duplicate_candidates_one_to_one_not_removal(self):
        self.assertEqual(m["potential_duplicates"]([(1.,"yes"),(1.1,"yes"),(9.,"late")],[(1.05,"yes"),(1.7,"yes"),(8.,"late")]),1)
    def test_research_screen_requires_quality_resource_and_completeness(self):
        metrics={"reference_words":166,"overlap_reference_words":54,
                 "overlap_word_recall":42/54,"nonoverlap_word_recall":83/112,"chronological_wer":47/166}
        s=[{"status":"complete","unclear_seconds":0,"elapsed_seconds":40.,"peak_memory_bytes":1000000}]*2
        r=m["calibration_screen"](metrics,s,100.)
        self.assertTrue(r["ready_to_freeze_for_independent_holdout"])
        self.assertFalse(r["release_qualified"])
        self.assertFalse(m["calibration_screen"](dict(metrics,overlap_word_recall=40/54),s,100.)["quality_screen_passed"])
        self.assertFalse(m["calibration_screen"](metrics,s,250.)["resource_screen_passed"])
        self.assertFalse(m["calibration_screen"](metrics,[dict(s[0],status="partial"),s[1]],100.)["quality_screen_passed"])
if __name__=="__main__":unittest.main()
