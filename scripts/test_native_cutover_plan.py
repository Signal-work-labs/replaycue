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
                    "controller_app_held":True,"write_ingress_held":True,"legacy_worker_stopped":True,"incumbent_diarization":"none"},
        "backup":{"manifest_sha256":"3"*64,"object_manifest_sha256":"4"*64,"restored_versions":list(old),"backup_restored":True},
        "qualification":{"ci_revision":"a"*40,"model_manifest_sha256":"5"*64,"model_kind":"multilingual-small","language":"auto",
                        "native_full_boundary_passed":True,"language_profile_qualified":True,"diarization_compatible":True,
                        "model_manifest_verified":True,"spool_recovery_passed":True,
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
