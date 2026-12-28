import copy
import hashlib
import unittest
from pathlib import Path
from native_cutover_plan import assess, MIGRATION


def receipt():
    sha=lambda c: "sha256:"+c*64
    old={"0001_initial":"a"*64}
    new={**old,MIGRATION:hashlib.sha256((Path(__file__).resolve().parents[1]/"services/api/src/callsight/migrations"/f"{MIGRATION}.sql").read_bytes()).hexdigest()}
    incumbent={"api":sha("1"),"worker":sha("2")}
    volumes={"db-data":"callsight_db","minio-data":"callsight_minio","whisper-cache":"callsight_whisper"}
    return {"revision":"a"*40,
        "previous":{"images":incumbent,"migrations":old,"compose_sha256":"1"*64,"volumes":volumes},
        "candidate":{"images":{"api":sha("3"),"worker":sha("3"),"native-asr":sha("4")},"migrations":new,
                     "compose_sha256":"2"*64,"volumes":{**volumes,"native-socket":"callsight_socket","native-spool":"callsight_spool"},"revision":"a"*40},
        "observed":{"running_images":incumbent.copy(),"applied_versions":list(old),"processing_jobs":0,
                    "spool_free_bytes":4*1024**3,"memory_headroom_bytes":4*1024**3,
                    "controller_app_held":True,"write_ingress_held":True,"legacy_worker_stopped":True,"incumbent_diarization":"none",
                    "write_hold_started_utc":"2026-12-24T10:00:00Z","observed_at_utc":"2026-12-24T10:30:00Z"},
        "backup":{"manifest_sha256":"3"*64,"object_manifest_sha256":"4"*64,"restored_versions":list(old),"backup_restored":True,
                  "db_dump_sha256":"6"*64,"restore_report_sha256":"7"*64,"source_images":incumbent.copy(),
                  "source_volumes":volumes.copy(),"source_compose_sha256":"1"*64,
                  "captured_at_utc":"2026-12-24T10:05:00Z","restored_at_utc":"2026-12-24T10:20:00Z",
                  "backup_object_inventory_verified":True,"live_snapshot":True},
        "qualification":{"ci_revision":"a"*40,"model_manifest_sha256":"5"*64,"model_kind":"multilingual-small","language":"auto",
                        "native_full_boundary_passed":True,"language_profile_qualified":True,"diarization_compatible":True,
                        "model_manifest_verified":True,"spool_recovery_passed":True,
                        "embedded_provenance_verified":True,"meeting_quality_qualified":True,"overlap_quality_qualified":True,
                        "native_provenance_sha256":"8"*64,"meeting_report_sha256":"9"*64,"overlap_report_sha256":"a"*64,
                        "provider":"native_ct2_full","diarization_mode":"none",
                        "image_ids":{"api":sha("3"),"worker":sha("3"),"native-asr":sha("4")},"compose_sha256":"2"*64}}


class CutoverTests(unittest.TestCase):
    def test_review_only_additive_migration(self):
        result=assess(receipt())
        self.assertEqual(result["decision"],"eligible_for_operator_review")
        self.assertIs(result["deployment_authorized"],False)
        self.assertIs(result["automatic_rollback_allowed"],False)
        self.assertIs(result["rollback_requires_restored_backup"],True)
        self.assertEqual(result["cutover_roles"],["api","worker","native-asr"])

    def test_active_work_and_unqualified_features_block(self):
        r=receipt()
        r["observed"].update(processing_jobs=2,controller_app_held=False,spool_free_bytes=1)
        r["qualification"]["diarization_compatible"]=False
        result=assess(r)
        self.assertEqual(result["decision"],"blocked")
        for v in ("active jobs must drain","controller_app_held","insufficient private spool disk","diarization_compatible"):
            self.assertIn(v,result["blockers"])

    def test_drift_and_bad_evidence_refused(self):
        cases=[
            ("observed","applied_versions",[]),
            ("candidate","revision","b"*40),
            ("qualification","ci_revision","b"*40),
            ("backup","restored_versions",[]),
        ]
        for section,key,value in cases:
            r=receipt();r[section][key]=value
            with self.subTest(section=section,key=key), self.assertRaises(ValueError):
                assess(r)
        r=receipt();r["candidate"]["volumes"]["db-data"]="other_db"
        with self.assertRaises(ValueError):assess(r)
        r=receipt();r["candidate"]["migrations"][MIGRATION]="b"*64
        with self.assertRaises(ValueError):assess(r)
        r=receipt();r["candidate"]["images"]["native-asr"]="native:latest"
        with self.assertRaises(ValueError):assess(r)


    def test_no_implicit_diarization_downgrade_and_exact_receipt(self):
        r=receipt()
        r["observed"]["incumbent_diarization"]="pyannote"
        self.assertIn("incumbent mono diarization cannot be silently disabled",assess(r)["blockers"])
        r["qualification"].update(provider="native_ct2_diarized",diarization_mode="sherpa")
        self.assertEqual(assess(r)["decision"],"eligible_for_operator_review")
        # A passing test on V3 or a different image/config is not V4 evidence.
        for field,value in (("provider","native_ct2_full"),("compose_sha256","b"*64),("image_ids",{"api":"sha256:"+"3"*64,"worker":"sha256:"+"3"*64,"native-asr":"sha256:"+"5"*64})):
            bad=copy.deepcopy(r);bad["qualification"][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):
                assess(bad)

    def test_separate_transcription_scope_does_not_claim_full_quality(self):
        r = receipt()
        q = r["qualification"]
        for field in ("meeting_quality_qualified", "overlap_quality_qualified", "diarization_compatible"):
            del q[field]
        q.update(release_scope="transcription_only", scope_approval_sha256="d"*64,
                 attribution_policy_report_sha256="e"*64, partial_scope_approval_sha256="f"*64,
                 partial_policy_report_sha256="a"*64, partial_transcription_policy_verified=True,
                 model_kind="multilingual-small", language="en", language_profile_report_sha256="c"*64,
                 language_profile_guard_verified=True, incumbent_rollback_rehearsal_sha256="b"*64,
                 incumbent_rollback_rehearsal_verified=True,
                 speaker_attribution_disabled_verified=True,
                 transcription_meeting_quality_qualified=True, transcription_overlap_quality_qualified=True)
        r["observed"]["incumbent_diarization"] = "pyannote"
        result = assess(r)
        self.assertEqual(result["decision"], "eligible_for_operator_review")
        self.assertEqual(result["release_scope"], "transcription_only")
        self.assertFalse(result["deployment_authorized"])
        for field in ("language_profile_guard_verified", "incumbent_rollback_rehearsal_verified", "speaker_attribution_disabled_verified", "partial_transcription_policy_verified", "transcription_meeting_quality_qualified",
                      "transcription_overlap_quality_qualified"):
            bad = copy.deepcopy(r); bad["qualification"][field] = False
            self.assertIn(field, assess(bad)["blockers"])
        for kind, lang in (("multilingual-small", "auto"), ("multilingual-small", "hi"), ("english", "en"), ("hindi-small", "hi")):
            bad = copy.deepcopy(r); bad["qualification"].update(model_kind=kind, language=lang)
            with self.subTest(kind=kind, language=lang), self.assertRaises(ValueError):
                assess(bad)
        for field in ("language_profile_report_sha256", "incumbent_rollback_rehearsal_sha256"):
            bad = copy.deepcopy(r); del bad["qualification"][field]
            with self.subTest(field=field), self.assertRaises(ValueError): assess(bad)
        bad = copy.deepcopy(r); del bad["qualification"]["scope_approval_sha256"]
        with self.assertRaises(ValueError): assess(bad)
        bad = copy.deepcopy(r); bad["qualification"].update(provider="native_ct2_diarized", diarization_mode="sherpa")
        with self.assertRaises(ValueError): assess(bad)

    def test_real_backup_and_new_quality_reports_required(self):
        for section,key in (("backup","live_snapshot"),("backup","backup_object_inventory_verified"),
                            ("qualification","embedded_provenance_verified"),("qualification","meeting_quality_qualified"),
                            ("qualification","overlap_quality_qualified")):
            r=receipt();r[section][key]=False
            self.assertIn(key,assess(r)["blockers"])
        for section,key,value in (
            ("backup","captured_at_utc","2026-12-24T09:59:59Z"),
            ("backup","restored_at_utc","2026-12-24T10:31:00Z"),
            ("backup","source_compose_sha256","f"*64),
            ("backup","source_volumes",{"db-data":"wrong"}),
            ("qualification","native_provenance_sha256","not-a-digest"),
            ("observed","observed_at_utc","2026-12-24T10:30:00+00:00"),
        ):
            r=receipt();r[section][key]=value
            with self.subTest(section=section,key=key), self.assertRaises(ValueError):
                assess(r)
        r=receipt();del r["qualification"]["overlap_report_sha256"]
        with self.assertRaises(ValueError):assess(r)
