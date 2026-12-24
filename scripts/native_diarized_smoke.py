"""Run only in disposable qualification Compose. Verify actual worker output."""
import collections
import json
from pathlib import Path
import time
import uuid
import wave
import httpx
from callsight import auth,store
from callsight.config import Settings

settings=Settings.from_env()
assert settings.database_url=="postgresql://callsight:callsight-dev-only@db:5432/callsight"
assert settings.s3_endpoint=="minio:9000" and settings.llm_provider=="none"
fixture=Path("/tmp/diarization.wav")
intervals=json.loads(Path("/tmp/diarization.json").read_text())
with wave.open(str(fixture)) as wav: duration=wav.getnframes()/wav.getframerate()
org="diarization-qualification-"+uuid.uuid4().hex
with store.connect(settings.database_url) as conn: token=auth.create_key(conn,org,"qualification",admin=True)
with httpx.Client(base_url="http://127.0.0.1:8000",timeout=30,headers={"Authorization":"Bearer "+token}) as client:
    with fixture.open("rb") as f:
        response=client.post("/v1/calls/upload",files={"file":("public-speech.wav",f)},data={"call_id":org})
    assert response.status_code==202,response.status_code
    call_id=response.json()["id"]
    end=time.monotonic()+900
    while time.monotonic()<end:
        d=client.get(f"/v1/calls/{call_id}"); d.raise_for_status(); detail=d.json()
        assert detail["status"]!="failed",detail.get("error")
        if detail["status"]=="done":break
        time.sleep(2)
    else:raise AssertionError("actual worker timeout")
    assert abs(detail["duration_s"]-duration)<.01 and detail["summary"] and detail["stats"]
    known=set(detail["speakers"])-{"Unknown speaker"}
    assert len(known)==2,detail["speakers"]
    mapping={}
    for expected,a,b in intervals:
        words=collections.Counter()
        for turn in detail["segments"]:
            if a-.15<=turn["start_s"]<=b+.15:
                words[turn["speaker"]]+=len(turn["text"].split())
        assert words,expected
        label,count=words.most_common(1)[0]
        assert label!="Unknown speaker" and count>=6 and count/sum(words.values())>=.70,words
        assert mapping.setdefault(expected,label)==label,mapping
    assert len(set(mapping.values()))==2,mapping
    response=client.get(f"/v1/calls/{call_id}/recording",headers={"Range":"bytes=0-15"})
    assert response.status_code==206 and response.content==fixture.read_bytes()[:16]
    print("V4 actual worker: both anonymous voices consistent across 120s boundary; persisted report and audio playback")
