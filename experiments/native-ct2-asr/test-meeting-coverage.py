import unittest,runpy
from pathlib import Path
score=runpy.run_path(str(Path(__file__).with_name('meeting-coverage.py')))['score']
class TestCoverage(unittest.TestCase):
    def test_one_to_one_and_overlap(self):
        r=[(1.,'same',False),(1.1,'same',True),(2.,'other',True),(10.,'late',False)]
        p=[(1.05,'same'),(2.,'other'),(6.,'late')]
        s=score(r,p)
        self.assertEqual(s['time_constrained_word_recall'],.5)
        self.assertEqual(s['overlap_word_recall'],.5)
        self.assertEqual(s['nonoverlap_word_recall'],.5)
        self.assertEqual(s['hypothesis_matched_fraction'],2/3)
    def test_rejected_and_wrong_timing(self):
        r=[(1.,'one',False),(2.,'two',True)]
        self.assertEqual(score(r,[])['chronological_wer'],1.)
        self.assertEqual(score(r,[(10.,'one')])['time_constrained_word_recall'],0.)
        with self.assertRaises(ValueError):score(r,[(float('nan'),'one')])
if __name__=='__main__':unittest.main()
