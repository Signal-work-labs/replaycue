"""Synthetic negative and boundary controls, no external downloads."""
import unittest
from qualify import qualifies, parse_rttm, SCORE, FIXTURES


class QualificationTests(unittest.TestCase):
    def test_exact_release_thresholds(self):
        result = {"overall": {"der": .20}, "overlap": {"der": .40},
                  "predicted_known_speakers": 4, "reference_speakers": 4}
        self.assertTrue(qualifies(result))
        result["overall"]["der"] = .200001
        self.assertFalse(qualifies(result))
        result["overall"]["der"] = .19
        result["overlap"]["der"] = None
        self.assertFalse(qualifies(result))
        result["overlap"]["der"] = .27
        result["predicted_known_speakers"] = 3
        self.assertFalse(qualifies(result))

    def test_distinct_meeting_groups(self):
        self.assertEqual(len(FIXTURES), 4)
        self.assertEqual(len({fixture[1][:-1] for fixture in FIXTURES}), 4)
        self.assertEqual(sum(fixture[0] == "screening" for fixture in FIXTURES), 1)

    def test_permutation_and_overlap(self):
        pred = parse_rttm(["SPEAKER x 1 0.0 2.0 <NA> <NA> sp4 <NA> <NA>",
                           "SPEAKER x 1 1.0 2.0 <NA> <NA> sp2 <NA> <NA>"], "x")
        result = SCORE([(0,2,"B"),(1,3,"A")],pred,3)
        self.assertEqual(result["overall"]["der"],0)
        self.assertEqual(result["overlap"]["der"],0)

    def test_reject_invalid(self):
        for t in ("nan 1", "-1 2", "0 -1", "359 3"):
            with self.assertRaises(ValueError):
                parse_rttm([f"SPEAKER x 1 {t} <NA> <NA> sp <NA> <NA>"], "x")
        for lines in ([], ["SPEAKER y 1 0 1 <NA> <NA> sp <NA> <NA>"]):
            with self.assertRaises(ValueError):
                parse_rttm(lines, "x")


if __name__ == "__main__":
    unittest.main()
