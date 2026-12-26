"""Limited-release policy: transcript data remains intact, identities do not."""
from unittest.mock import patch
from callsight.config import Settings
from callsight.models import Segment, Transcript, UNVERIFIED_SPEAKER
from callsight.service import analyze_transcript
from callsight.worker import name_speakers, without_speaker_attribution


def test_unverified_native_recording_keeps_every_word_and_time_without_claiming_identity():
    source = Transcript("recording", [Segment(0, 1.25, "Speaker 1", "Hello Acme"),
                                      Segment(1, 1.50, "Speaker 2", "I will send a quote")], True, 12.4)
    unverified = without_speaker_attribution(source)
    assert [(s.id, s.start_s, s.text) for s in unverified.segments] == [(s.id, s.start_s, s.text) for s in source.segments]
    assert unverified.duration_s == 12.4 and not unverified.stereo
    assert unverified.speakers == [UNVERIFIED_SPEAKER]
    assert name_speakers(unverified, {UNVERIFIED_SPEAKER: "Alex"}, UNVERIFIED_SPEAKER) == (unverified, None)
    # Reconstituting stored segments must preserve the no-attribution policy.
    restored = Transcript(unverified.call_id, unverified.segments, media_duration_s=unverified.duration_s)
    with patch("callsight.service.build_llm", side_effect=AssertionError("no role guessing")):
        report = analyze_transcript(restored, settings=Settings(competitors=("Acme",)))
    assert report.stats == {"speaker_attribution": "unverified"}
    assert report.talk_share == {} and "unverified" in report.summary
    assert all(i.kind == "competitor_mention" for i in report.insights)
    assert report.insights[0].evidence[0].speaker == UNVERIFIED_SPEAKER


def test_explicit_text_speaker_analysis_is_unchanged():
    report = analyze_transcript(Transcript("text", [Segment(0, 0, "Alex", "Hello"),
                                                      Segment(1, 10, "Priya", "Thanks")]), settings=Settings())
    assert report.speakers == ["Alex", "Priya"]
    assert "score" in report.stats and report.talk_share


def test_partial_transcript_metadata_and_unverified_words_remain_separate():
    from callsight.models import AudioGap
    source=Transcript("partial",[Segment(0,1,"Speaker 1","First"),Segment(1,3,"Speaker 1","Last")],
                      media_duration_s=5,unclear_audio=[AudioGap(1.3,2.1)])
    t=without_speaker_attribution(source)
    assert t.unclear_audio==source.unclear_audio and [s.text for s in t.segments]==["First","Last"]
    with patch("callsight.service.build_llm",side_effect=AssertionError("no role guessing")):
        report=analyze_transcript(t,settings=Settings())
    assert report.stats=={"speaker_attribution":"unverified","transcription_status":"partial",
                          "unclear_audio":[{"start_s":1.3,"end_s":2.1}]}
    assert report.summary.startswith("Partial transcript.") and report.talk_share=={}
