import unittest
from prototype import Moment, parse_moments, transcript_json


def segment(start, end, text="hello"):
    return {"offsets": {"from": start, "to": end}, "text": text}


class ContractTests(unittest.TestCase):
    def test_valid_segment_keeps_actual_clip_timestamp(self):
        self.assertEqual(parse_moments({"transcription": [segment(5990, 9470)]}, "Speaker 2", 10500),
                         [Moment(5990, 9470, "Speaker 2", "hello")])

    def test_invalid_times_fail_closed(self):
        for item in [segment(-1, 100), segment(300, 200), segment(0, 99999),
                     segment("100", 200), segment(True, 200), segment(200, 200)]:
            with self.subTest(item=item), self.assertRaises(ValueError):
                parse_moments({"transcription": [item]}, "Speaker 1", 1000)
        with self.assertRaises(ValueError):
            parse_moments({"transcription": [segment(500, 800), segment(300, 400)]}, "Speaker 1", 1000)

    def test_stereo_merge_has_stable_ids_and_original_speakers(self):
        result = transcript_json("demo", [Moment(6000, 8000, "Speaker 2", "second"),
                                          Moment(0, 4000, "Speaker 1", "first")], True)
        self.assertEqual(result, {"call_id": "demo", "segments": [
            {"id": 0, "start_s": 0, "speaker": "Speaker 1", "text": "first"},
            {"id": 1, "start_s": 6, "speaker": "Speaker 2", "text": "second"},
        ], "stereo": True})

    def test_silence_cannot_return_success(self):
        with self.assertRaises(ValueError):
            transcript_json("silent", parse_moments({"transcription": [segment(0, 0, "")]}, "Speaker 1", 1000), False)


if __name__ == "__main__":
    unittest.main()
