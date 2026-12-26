import unittest,runpy
from pathlib import Path
module=runpy.run_path(str(Path(__file__).with_name('meeting-coverage.py')))
score=module['score']
confidence_lines=module['confidence_lines']
class TestCoverage(unittest.TestCase):
    def test_one_to_one_and_overlap(self):
        r=[(1.,'same',False),(1.1,'same',True),(2.,'other',True),(10.,'late',False)]
        p=[(1.05,'same'),(2.,'other'),(6.,'late')]
        s=score(r,p)
        self.assertEqual(s['time_constrained_word_recall'],.5)
        self.assertEqual(s['overlap_word_recall'],.5)
        self.assertEqual(s['nonoverlap_word_recall'],.5)
        self.assertEqual(s['hypothesis_matched_fraction'],2/3)
    def test_diagnostics_retain_only_numeric_contract(self):
        block='RC_BLOCK start=0.000 end=248.000 core=0.000'
        row='RC_CONFIDENCE recovery=1 attempt=0 beam=5 chunk=2 start=26.118 end=26.778 core_start=26.118 core_end=26.778 tokens=2 no_speech=0.612650 score=-1.056150 vad_peak=0.881432 high=4 frames=21'
        self.assertEqual(confidence_lines(block+'\n'+row+'\n'+row+' private text\nRC_CONFIDENCE text=private'), [block,row])

    def test_rejected_and_wrong_timing(self):
        r=[(1.,'one',False),(2.,'two',True)]
        self.assertEqual(score(r,[])['chronological_wer'],1.)
        self.assertEqual(score(r,[(10.,'one')])['time_constrained_word_recall'],0.)
        with self.assertRaises(ValueError):score(r,[(float('nan'),'one')])
if __name__=='__main__':unittest.main()
