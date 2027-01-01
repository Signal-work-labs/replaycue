import runpy
import unittest
from datetime import datetime,timezone,timedelta
from unittest.mock import patch,Mock
import json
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
    def test_repeated_separator_scan_is_required_to_score(self):
        g=m["guard"];manifest=g["source_manifest"]();image="sha256:"+"1"*64
        scan={"image":image,"db_built":datetime.now(timezone.utc).isoformat(),"severity_counts":{}}
        audit={"public_packages_audited":len(json.loads((m["HERE"]/"versions.json").read_text())),
               "advisory_matches":0,"source_manifest_sha256":manifest}
        validated={"elapsed_seconds":77.0,"stream_sha256":["a"*64,"b"*64]}
        receipt={"schema":g["EVIDENCE_SCHEMA"],"release_qualified":False,"deployment_authorized":False,
                 "local_scan":scan,"python_audit":audit,"separator":{},"calibration":validated}
        sc=Mock(return_value=scan);au=Mock(return_value=audit)
        with patch.dict(g,{"scan":sc,"audit_python":au,"validate_calibration":Mock(return_value=validated)}):
            self.assertEqual(m["verify_calibration_receipt"](receipt,Path("/out"),Path("/scanner"),"sha",Path("/db")),(validated,scan))
            sc.assert_called_once_with(image,Path("/scanner"),"sha",Path("/db"));au.assert_called_once_with(image)
            for change in ({"schema":"old"},{"calibration":{}},{"local_scan":dict(scan,image=m["IMAGE"])},
                    {"local_scan":dict(scan,severity_counts={"High":1})},
                    {"local_scan":dict(scan,db_built=(datetime.now(timezone.utc)-timedelta(days=2)).isoformat())},
                    {"python_audit":dict(audit,source_manifest_sha256={})}):
                sc.reset_mock();au.reset_mock()
                with self.assertRaises(ValueError):m["verify_calibration_receipt"](dict(receipt,**change),Path("/out"),Path("/scanner"),"sha",Path("/db"))
                sc.assert_not_called();au.assert_not_called()
            sc.side_effect=ValueError("fresh advisory gate failed")
            with self.assertRaises(ValueError):m["verify_calibration_receipt"](receipt,Path("/out"),Path("/scanner"),"sha",Path("/db"))
            au.assert_not_called()
if __name__=="__main__":unittest.main()
