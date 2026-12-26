"""Isolated ASR protocol tests use only fictional bytes and local sockets."""
import copy
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from callsight import asr_wire as wire
from callsight.config import Settings
from callsight.models import Segment
from callsight.providers.asr_selection import create_worker_asr

RESPONSE = {"version": 1, "duration_seconds": 10, "stereo": True,
            "words": [{"speaker": "Speaker 1", "start": 1.0, "end": 1.2, "word": " Hello"},
                      {"speaker": "Speaker 2", "start": 2.0, "end": 2.4, "word": " Thanks"},
                      {"speaker": "Speaker 1", "start": 4.0, "end": 4.3, "word": " Again"}]}


class ProviderTests(unittest.TestCase):
    def test_default_and_explicit_selection(self):
        with patch("callsight.providers.asr_selection.create") as factory:
            create_worker_asr(Settings.from_env({}))
            factory.assert_called_once_with("asr", "whisper", model="small", diarization="",
                                            diarization_model="pyannote/speaker-diarization-community-1", hf_token="")
        with self.assertRaisesRegex(ValueError, "unknown"):
            create_worker_asr(Settings.from_env({"CALLSIGHT_ASR_PROVIDER": "typo"}))
        with self.assertRaisesRegex(ValueError, "absolute"):
            create_worker_asr(Settings.from_env({"CALLSIGHT_ASR_PROVIDER": "direct_ct2"}))
        with self.assertRaisesRegex(ValueError, "diarization"):
            create_worker_asr(Settings(asr_provider="direct_ct2", direct_ct2_socket="/tmp/example.sock", diarization="pyannote"))

    def test_result_rejects_invalid_evidence(self):
        for key, value in (("duration_seconds", 601), ("duration_seconds", float("nan")), ("stereo", False), ("version", True)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                wire.validate_result({**RESPONSE, key: value})
        for field, value in (("start", float("inf")), ("end", 11), ("speaker", "Someone else"), ("word", "")):
            data = copy.deepcopy(RESPONSE)
            data["words"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                wire.validate_result(data)
        data = copy.deepcopy(RESPONSE)
        data["words"][2]["start"] = 0
        with self.assertRaises(ValueError):
            wire.validate_result(data)
        with self.assertRaisesRegex(ValueError, "no speech"):
            wire.validate_result({"version": 1,"error": "no_speech"})

    def test_transport_contract_and_real_provider(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as temp:
            path = str(Path(temp)/"s")
            recording = Path(temp)/"local.mp3"
            recording.write_bytes(b"fictional recording")
            errors = []
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.bind(path)
                server.listen(1)
                server.settimeout(5)
                def respond():
                    try:
                        conn,_ = server.accept()
                        with conn:
                            deadline = time.monotonic()+5
                            self.assertEqual(wire.HEADER.unpack(wire.read_exact(conn,wire.HEADER.size,deadline)),
                                             (wire.MAGIC,b"MP3 ",len(b"fictional recording")))
                            self.assertEqual(wire.read_exact(conn,len(b"fictional recording"),deadline),b"fictional recording")
                            wire.require_eof(conn,deadline)
                            wire.send_json(conn,RESPONSE,deadline)
                    except BaseException as exc:
                        errors.append(exc)
                thread=threading.Thread(target=respond,daemon=True)
                thread.start()
                asr=create_worker_asr(Settings(asr_provider="direct_ct2",direct_ct2_socket=path))
                actual=asr.transcribe(str(recording),"fictional-call")
                thread.join(6)
                self.assertFalse(thread.is_alive())
                self.assertFalse(errors)
                self.assertEqual(actual.call_id,"fictional-call")
                self.assertTrue(actual.stereo)
                self.assertEqual(actual.duration_s, 10)
                self.assertEqual(actual.segments,[Segment(0,1.0,"Speaker 1","Hello"),
                                                  Segment(1,2.0,"Speaker 2","Thanks"),
                                                  Segment(2,4.0,"Speaker 1","Again")])

    def test_continuous_speech_has_bounded_turns_without_losing_words(self):
        from callsight.providers.whisper_asr import split_on_pauses
        from callsight.models import Transcript
        from callsight.worker import name_speakers
        words = [(float(i), float(i+1), f" w{i}") for i in range(170)]
        legacy = split_on_pauses(words)
        self.assertEqual(len(legacy), 1)
        bounded = split_on_pauses(words, max_turn_s=20)
        self.assertEqual([s for s, _ in bounded], list(range(0, 170, 20)))
        self.assertEqual(" ".join(t for _, t in bounded), legacy[0][1])
        transcript = Transcript("test", [Segment(0,1,"Speaker 1","hello")], True, 170)
        renamed, rep = name_speakers(transcript, {"Speaker 1":"Anonymized"}, "Anonymized")
        self.assertEqual(renamed.duration_s, 170)
        self.assertEqual(rep,"Anonymized")

    def test_long_protocol_is_explicit_and_short_limits_are_unchanged(self):
        long = create_worker_asr(Settings(asr_provider="native_ct2_long", direct_ct2_socket="/tmp/asr.sock"))
        self.assertEqual(long._magic, b"RCASR002")
        self.assertEqual(long._max_upload, 500 * 1024 * 1024)
        self.assertEqual(long._max_duration, 7200)
        self.assertLess(long._deadline_s, 7200)
        with self.assertRaises(ValueError):
            wire.validate_result({**RESPONSE, "duration_seconds": 660})
        wire.validate_result({**RESPONSE, "duration_seconds": 660}, max_duration=wire.LONG_MAX_DURATION)
        with self.assertRaises(ValueError):
            wire.validate_result({**RESPONSE, "duration_seconds": 7201}, max_duration=wire.LONG_MAX_DURATION)
        with self.assertRaisesRegex(ValueError, "diarization"):
            create_worker_asr(Settings(asr_provider="native_ct2_long", direct_ct2_socket="/tmp/asr.sock", diarization="pyannote"))

    def test_connection_failure_does_not_fall_back(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as temp:
            recording=Path(temp)/"x.wav"
            recording.write_bytes(b"fake")
            provider=create_worker_asr(Settings(asr_provider="direct_ct2",direct_ct2_socket=str(Path(temp)/"missing")))
            with self.assertRaisesRegex(RuntimeError,"connection failed"):
                provider.transcribe(str(recording),"id")
            with self.assertRaises(TypeError):
                provider.transcribe(b"fake","id")

    def test_invalid_or_oversized_recording_rejected_before_connection(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as temp:
            provider=create_worker_asr(Settings(asr_provider="direct_ct2",direct_ct2_socket=str(Path(temp)/"missing")))
            for name,size in (("x.wav",0),("y.wav",wire.MAX_UPLOAD+1),("z.txt",1)):
                path=Path(temp)/name
                with path.open("wb") as f:
                    f.truncate(size)
                with self.assertRaises(ValueError):
                    provider.transcribe(str(path),"id")

    def test_receive_rejects_truncated_overlong_and_extra_bytes(self):
        for frame in (wire.LENGTH.pack(0),wire.LENGTH.pack(wire.MAX_RESPONSE+1),
                      wire.LENGTH.pack(20)+b"{}",wire.LENGTH.pack(2)+b"{}x"):
            a,b=socket.socketpair()
            with a,b:
                a.sendall(frame)
                a.shutdown(socket.SHUT_WR)
                with self.assertRaises(ValueError):
                    wire.receive_json(b,time.monotonic()+1)


if __name__ == "__main__":
    unittest.main()


def test_full_provider_has_separate_protocol_and_duration_limit():
    from callsight import asr_wire as wire
    from callsight.config import Settings
    from callsight.providers.asr_selection import create_worker_asr
    full = create_worker_asr(Settings(asr_provider="native_ct2_full", direct_ct2_socket="/tmp/asr.sock"))
    assert full._magic == wire.FULL_MAGIC and full._magic not in (wire.MAGIC, wire.LONG_MAGIC)
    assert full._max_duration == 28800 and full._max_upload == 500*1024*1024
    assert full._deadline_s > 2*3600


def test_diarization_protocol_rejects_downgrade_and_invalid_speakers():
    import pytest
    v4 = create_worker_asr(Settings(asr_provider="native_ct2_diarized",
                                   direct_ct2_socket="/tmp/asr.sock", diarization="sherpa"))
    assert v4._magic == b"RCASR004"
    for provider,mode in (("native_ct2_full","sherpa"),("native_ct2_diarized",""),("native_ct2_diarized","pyannote")):
        with pytest.raises(ValueError,match="diarization"):
            create_worker_asr(Settings(asr_provider=provider,direct_ct2_socket="/tmp/asr.sock",diarization=mode))
    r={**RESPONSE,"version":2,"stereo":False}
    r["words"]=copy.deepcopy(RESPONSE["words"])
    r["words"][1]["speaker"]="Speaker 16"
    r["words"][2]["speaker"]="Unknown speaker"
    assert wire.validate_result(r,diarization=True)[0] is False
    with pytest.raises(ValueError):wire.validate_result(r)
    with pytest.raises(ValueError):wire.validate_result(RESPONSE,diarization=True)
    r["words"][1]["speaker"]="Speaker 17"
    with pytest.raises(ValueError):wire.validate_result(r,diarization=True)
    r["words"][1]["speaker"]="Speaker 16"
    r["stereo"]=True
    with pytest.raises(ValueError):wire.validate_result(r,diarization=True)


def test_diarized_provider_keeps_short_speaker_changes_and_unknown_words():
    with tempfile.TemporaryDirectory(dir="/tmp") as temp:
        path=str(Path(temp)/"s")
        recording=Path(temp)/"sample.wav";recording.write_bytes(b"fixture")
        response={"version":2,"duration_seconds":10,"stereo":False,
                  "words":[{"start":0.0,"end":.2,"speaker":"Speaker 1","word":" first"},
                           {"start":.2,"end":.4,"speaker":"Speaker 2","word":" second"},
                           {"start":.4,"end":.5,"speaker":"Speaker 1","word":" third"},
                           {"start":.5,"end":.6,"speaker":"Unknown speaker","word":" uncertain"}]}
        errors=[]
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as server:
            server.bind(path);server.listen(1);server.settimeout(5)
            def serve():
                try:
                    with server.accept()[0] as conn:
                        deadline=time.monotonic()+5
                        assert wire.HEADER.unpack(wire.read_exact(conn,wire.HEADER.size,deadline))==(wire.DIARIZED_MAGIC,b"WAV ",7)
                        assert wire.read_exact(conn,7,deadline)==b"fixture"
                        wire.require_eof(conn,deadline);wire.send_json(conn,response,deadline)
                except BaseException as exc:errors.append(exc)
            t=threading.Thread(target=serve,daemon=True);t.start()
            provider=create_worker_asr(Settings(asr_provider="native_ct2_diarized",direct_ct2_socket=path,diarization="sherpa"))
            actual=provider.transcribe(str(recording),"synthetic");t.join(6)
            assert not t.is_alive() and not errors
            assert not actual.stereo and actual.duration_s==10
            assert [(s.speaker,s.text) for s in actual.segments]==[("Speaker 1","first"),("Speaker 2","second"),("Speaker 1","third"),("Unknown speaker","uncertain")]


def test_version3_partial_response_is_explicit_and_fail_closed():
    import pytest
    valid = {"version":3,"duration_seconds":10,"stereo":False,
             "words":[{"speaker":"Speaker 1","start":1.0,"end":1.2,"word":" Hello"},
                      {"speaker":"Speaker 1","start":4.0,"end":4.3,"word":" Again"}],
             "unclear_audio":[{"start":2.0,"end":2.82}]}
    assert wire.validate_result(valid,allow_partial=True)[1]==valid["words"]
    with pytest.raises(ValueError): wire.validate_result(valid)
    with pytest.raises(ValueError): wire.validate_result(valid,allow_partial=True,diarization=True)
    for bad in ([],[{"start":1.1,"end":2.0}],[{"start":2.0,"end":6.0}],
                [{"start":2.0,"end":3.0},{"start":2.9,"end":3.1}],
                [{"start":float('nan'),"end":3.0}],[{"start":2.0,"end":True}],
                [{"start":2.0,"end":2.82,"word":"invented"}]):
        with pytest.raises(ValueError): wire.validate_result({**valid,"unclear_audio":bad},allow_partial=True)
    with pytest.raises(ValueError): wire.validate_result({**valid,"stereo":True},allow_partial=True)
    with pytest.raises(ValueError): wire.validate_result({**valid,"words":[]},allow_partial=True)
    with pytest.raises(ValueError): wire.validate_result({**valid,"version":1},allow_partial=True)


def test_native_full_provider_keeps_gap_separate_from_words():
    from callsight.models import AudioGap
    with tempfile.TemporaryDirectory(dir="/tmp") as temp:
        path=str(Path(temp)/"s");recording=Path(temp)/"local.wav";recording.write_bytes(b"fixture")
        response={"version":3,"duration_seconds":5,"stereo":False,
                  "words":[{"speaker":"Speaker 1","start":1.0,"end":1.2,"word":" Hello"},
                           {"speaker":"Speaker 1","start":1.9,"end":2.3,"word":" Again"}],
                  "unclear_audio":[{"start":1.3,"end":1.8}]}
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as server:
            server.bind(path);server.listen(1);server.settimeout(5)
            errors=[]
            def respond():
                try:
                    conn,_=server.accept()
                    with conn:
                        deadline=time.monotonic()+5
                        assert wire.HEADER.unpack(wire.read_exact(conn,wire.HEADER.size,deadline))==(wire.FULL_MAGIC,b"WAV ",7)
                        assert wire.read_exact(conn,7,deadline)==b"fixture"
                        wire.require_eof(conn,deadline);wire.send_json(conn,response,deadline)
                except BaseException as e: errors.append(e)
            thread=threading.Thread(target=respond,daemon=True);thread.start()
            actual=create_worker_asr(Settings(asr_provider="native_ct2_full",direct_ct2_socket=path)).transcribe(str(recording),"test")
            thread.join(6);assert not thread.is_alive() and not errors
            assert actual.unclear_audio==[AudioGap(1.3,1.8)] and actual.duration_s==5
            assert [s.text for s in actual.segments]==["Hello","Again"]
