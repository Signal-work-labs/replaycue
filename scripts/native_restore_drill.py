"""Disposable previous-schema backup/restore drill; never run against live data."""
import hashlib,json,sys,uuid
from pathlib import Path
import psycopg
from callsight import auth,store,recordings
from callsight.config import Settings
from callsight import migrate as migrator
from psycopg.rows import dict_row

HERE=Path(sys.argv[2]) if len(sys.argv)==3 else Path("/exchange")
settings=Settings.from_env()
assert settings.database_url=="postgresql://callsight:callsight-dev-only@db:5432/callsight"
assert settings.s3_endpoint=="minio:9000" and settings.s3_secret_key=="callsight-dev-only"
last="0028_call_claim_heartbeat"
files=migrator.pending_files()
action=sys.argv[1]
incumbent = action in {"source-incumbent", "restore-incumbent", "legacy-verify"}
if incumbent:
    assert files[-1][0]=="0027_zoom_delivery_recovery", "unexpected predecessor schema"
    prior=[name for name,_ in files]
else:
    assert files[-1][0]==last
    prior=[name for name,_ in files[:-1]]

def snapshot():
    with psycopg.connect(settings.database_url,row_factory=dict_row) as conn:
        rows=conn.execute("SELECT id::text,org_id::text,external_id,status,recording_key,summary FROM calls ORDER BY id").fetchall()
        segs=conn.execute("SELECT call_id::text,idx,start_s,speaker,text FROM segments ORDER BY call_id,idx").fetchall()
        versions=[r["version"] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
    return {"calls":rows,"segments":segs,"versions":versions}

if action in {"source", "source-incumbent"}:
    # Use only original numbered migrations, never edit or reverse a schema.
    if not incumbent: migrator.pending_files=lambda:files[:-1]
    assert migrator.migrate(settings.database_url)==prior
    with store.connect(settings.database_url) as conn:
        auth.create_key(conn,"restore-drill","synthetic",admin=True)
        org=conn.execute("SELECT id FROM orgs WHERE name='restore-drill'").fetchone()["id"]
        call=uuid.uuid4();queued=uuid.uuid4();key=f"{call}/recording.flac"
        store.create_queued_call(conn,org,call,"public-source",key)
        store.create_queued_call(conn,org,queued,"remaining-queue",key if incumbent else None)
        conn.execute("UPDATE calls SET status='done',summary='Verified synthetic call',duration_s=11 WHERE id=%s",(call,))
        conn.execute("INSERT INTO segments(call_id,idx,start_s,speaker,text) VALUES(%s,0,0,'Speaker 1','Synthetic evidence')",(call,))
    original=HERE/"public.flac"
    assert hashlib.sha256(original.read_bytes()).hexdigest()=="63a4b1e4c1dc655ac70961ffbf518acd249df237e5a0152faae9a4a836949715"
    recordings.upload_file(settings,key,str(original),"audio/flac")
    # Copy from the actual object service, not from the source fixture.
    backup=HERE/"recording-backup.flac"
    recordings.download(settings,key,str(backup))
    assert original.read_bytes()==backup.read_bytes()
    manifest={"state":snapshot(),"recording_key":key,"recording_sha256":hashlib.sha256(backup.read_bytes()).hexdigest()}
    assert manifest["state"]["versions"]==prior
    (HERE/"object-manifest.json").write_text(json.dumps(manifest,sort_keys=True))
    print("Previous schema and synthetic records backed up from PostgreSQL and object storage")
elif action in {"restore", "restore-incumbent"}:
    manifest=json.loads((HERE/"object-manifest.json").read_text())
    assert snapshot()==manifest["state"],"previous schema/records differ after pg_restore"
    backup=HERE/"recording-backup.flac"
    assert hashlib.sha256(backup.read_bytes()).hexdigest()==manifest["recording_sha256"]
    recordings.upload_file(settings,manifest["recording_key"],str(backup),"audio/flac")
    restored=HERE/"restored.flac"
    recordings.download(settings,manifest["recording_key"],str(restored))
    assert hashlib.sha256(restored.read_bytes()).hexdigest()==manifest["recording_sha256"]
    # The reverse rehearsal first verifies the unmodified predecessor; never
    # start an older app against a newer schema.
    if incumbent:
        assert migrator.migrate(settings.database_url)==[]
        assert snapshot()==manifest["state"]
        print("Exact predecessor restored: schema, records and object bytes verified")
        sys.exit(0)
    # Check forward migration on the restored predecessor, not an empty DB.
    assert migrator.migrate(settings.database_url)==[last]
    assert migrator.migrate(settings.database_url)==[]
    state=snapshot()
    assert state["versions"]==prior+[last]
    assert state["calls"]==manifest["state"]["calls"] and state["segments"]==manifest["state"]["segments"]
    with store.connect(settings.database_url) as conn:
        job=store.claim_job(conn)
        assert job and str(job["id"])==next(c["id"] for c in state["calls"] if c["status"]=="queued")
        row=conn.execute("SELECT claimed_at,claim_heartbeat_at FROM calls WHERE id=%s",(job["id"],)).fetchone()
        assert row and row["claim_heartbeat_at"] is not None and row["claimed_at"] is not None
    print("Restore drill passed: predecessor rows, transcript, exact object bytes, additive migration, queue claim")
elif action=="legacy-verify":
    import httpx,time
    manifest=json.loads((HERE/"object-manifest.json").read_text())
    state=manifest["state"]
    with store.connect(settings.database_url) as conn:
        token=auth.create_key(conn,"restore-drill","rollback-check",admin=True)
    completed=next(c for c in state["calls"] if c["status"]=="done")
    queued=next(c for c in state["calls"] if c["status"]=="queued")
    with httpx.Client(base_url="http://127.0.0.1:8000",timeout=30) as client:
        assert client.get("/v1/calls").status_code==401
        client.headers["Authorization"]="Bearer "+token
        old=client.get(f"/v1/calls/{completed['id']}")
        assert old.status_code==200 and old.json()["summary"]==completed["summary"]
        assert old.json()["segments"][0]["text"]=="Synthetic evidence"
        playback=client.get(f"/v1/calls/{completed['id']}/recording",headers={"Range":"bytes=0-15"})
        assert playback.status_code==206 and playback.content==(HERE/"public.flac").read_bytes()[:16]
        def await_done(id):
            for _ in range(900):
                item=client.get(f"/v1/calls/{id}").json()
                if item["status"]=="done":
                    assert sum(len(seg["text"].split()) for seg in item["segments"])>=10
                    return
                assert item["status"]!="failed","exact incumbent worker failed"
                time.sleep(1)
            raise AssertionError("exact incumbent worker timed out")
        await_done(queued["id"])
        with (HERE/"public.flac").open("rb") as f:
            response=client.post("/v1/calls/upload",files={"file":("public.flac",f)},data={"call_id":"rollback-new-upload"})
        assert response.status_code==202
        await_done(response.json()["id"])
    assert snapshot()["versions"]==prior
    print("Exact prior API/worker: retained transcript and playback, restored queue and new recording passed")
else:
    raise ValueError("unsupported disposable action")
