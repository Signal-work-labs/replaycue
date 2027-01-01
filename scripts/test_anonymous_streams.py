import copy
import hashlib
from pathlib import Path
import runpy
import tempfile
import unittest
import wave

module=runpy.run_path(str(Path(__file__).resolve().parents[1]/"experiments/native-ct2-asr/anonymous_streams.py"))
validate=module["validate_bundle"]
SCHEMA=module["SCHEMA"]

class AnonymousEvidence(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.dir=Path(self.tmp.name)
        self.source=self.make_wave("source.wav", b"\x04\x00")
        self.a=self.make_wave("a.wav", b"\x01\x00")
        self.b=self.make_wave("b.wav", b"\x02\x00")
        self.bundle={"schema":SCHEMA,"source_sha256":self.sha(self.source),
                     "separator_sha256":"1"*64,"asr_image_sha256":"2"*64,
                     "duration_ms":1000,"streams":[
                         {"sha256":self.sha(self.a),"words":[{"start_ms":100,"end_ms":300,"word":"Hello"}]},
                         {"sha256":self.sha(self.b),"words":[{"start_ms":150,"end_ms":350,"word":"Yes"}]}
                     ]}
    def tearDown(self):
        self.tmp.cleanup()
    def make_wave(self,name,sample,frames=16000,channels=1):
        p=self.dir/name
        with wave.open(str(p),"wb") as w:
            w.setparams((channels,2,16000,0,"NONE","not compressed"))
            w.writeframes(sample*frames*channels)
        return p
    def sha(self,p):
        return hashlib.sha256(p.read_bytes()).hexdigest()
    def check(self,bundle=None,streams=None):
        return validate(bundle or self.bundle,self.source,streams or (self.a,self.b),
                        expected_source_sha256=self.sha(self.source),
                        expected_separator_sha256="1"*64,expected_asr_image_sha256="2"*64)
    def test_real_simultaneous_words_are_preserved_and_anonymous(self):
        r=self.check()
        self.assertEqual(len(r["raw_words"]),2)
        self.assertEqual(r["raw_words"],r["exact_acoustic_deduplicated_words"])
        self.assertEqual(set(r["raw_words"][0]),{"start_ms","end_ms","word"})
        self.assertFalse(r["speaker_attribution"])
        self.assertFalse(r["release_qualified"])
    def test_same_words_different_acoustics_not_deleted(self):
        self.bundle["streams"][1]["words"]=[{"start_ms":100,"end_ms":300,"word":"hello!"}]
        r=self.check()
        self.assertEqual(len(r["exact_acoustic_deduplicated_words"]),2)
        self.assertEqual(r["ambiguous_same_time_same_word_preserved"],1)
    def test_only_exact_same_acoustic_copy_is_suppressed_in_separate_view(self):
        self.bundle["streams"][1]["words"]=[{"start_ms":100,"end_ms":300,"word":"hello!"}]
        self.bundle["streams"][1]["sha256"]=self.sha(self.a)
        r=self.check(streams=(self.a,self.a))
        self.assertEqual(len(r["raw_words"]),2)
        self.assertEqual(len(r["exact_acoustic_deduplicated_words"]),1)
        self.assertEqual(r["exact_acoustic_duplicates_suppressed"],1)
    def test_distinct_token_boundaries_do_not_collapse(self):
        self.bundle["streams"][0]["words"]=[{"start_ms":100,"end_ms":300,"word":"a b"}]
        self.bundle["streams"][1]["words"]=[{"start_ms":100,"end_ms":300,"word":"ab"}]
        self.bundle["streams"][1]["sha256"]=self.sha(self.a)
        r=self.check(streams=(self.a,self.a))
        self.assertEqual(r["exact_acoustic_duplicates_suppressed"],0)
    def test_silent_copy_is_not_acoustic_evidence(self):
        silence=self.make_wave("silent.wav",b"\0\0")
        self.bundle["streams"][0]["sha256"]=self.bundle["streams"][1]["sha256"]=self.sha(silence)
        self.bundle["streams"][1]["words"]=[{"start_ms":100,"end_ms":300,"word":"hello!"}]
        r=self.check(streams=(silence,silence))
        self.assertEqual(r["exact_acoustic_duplicates_suppressed"],0)
    def test_within_stream_overlap_and_false_identity_rejected(self):
        wrong=copy.deepcopy(self.bundle)
        wrong["streams"][0]["words"].append({"start_ms":200,"end_ms":350,"word":"late"})
        with self.assertRaises(ValueError):self.check(wrong)
        wrong=copy.deepcopy(self.bundle)
        wrong["streams"][0]["speaker"]="Person A"
        with self.assertRaises(ValueError):self.check(wrong)
    def test_wrong_provenance_and_truncated_fixture_rejected(self):
        wrong=copy.deepcopy(self.bundle);wrong["separator_sha256"]="9"*64
        with self.assertRaises(ValueError):self.check(wrong)
        wrong=copy.deepcopy(self.bundle);wrong["streams"][1]["sha256"]=self.sha(self.a)
        with self.assertRaises(ValueError):self.check(wrong)
        short=self.make_wave("short.wav",b"\2\0",1000)
        wrong["streams"][1]["sha256"]=self.sha(short)
        with self.assertRaises(ValueError):self.check(wrong,(self.a,short))
    def test_bad_timestamp_and_schema_rejected(self):
        for value in (float("nan"),-1,True,1001):
            wrong=copy.deepcopy(self.bundle)
            wrong["streams"][0]["words"][0]["start_ms"]=value
            with self.assertRaises(ValueError):self.check(wrong)
        wrong=copy.deepcopy(self.bundle);wrong["schema"]=3
        with self.assertRaises(ValueError):self.check(wrong)
if __name__=="__main__":unittest.main()
