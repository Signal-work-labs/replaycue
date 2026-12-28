"""Offline validation for the ReplayCue three-role controller transition.

Receipts are sanitized operator-provided evidence, not proof of its truth.
Never contacts, modifies, or authorizes a live deployment.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

from release_preflight import IMAGE, REV

MIGRATION = "0028_call_claim_heartbeat"
SHA = re.compile(r"[0-9a-f]{64}\Z")
ROLES = {"api", "worker", "native-asr"}
MIN_SPOOL_FREE = 3 * 1024**3
MIN_MEMORY_HEADROOM = 3 * 1024**3
FLAGS = {
    "controller_app_held", "write_ingress_held", "legacy_worker_stopped",
    "backup_restored", "model_manifest_verified", "native_full_boundary_passed",
    "language_profile_qualified", "diarization_compatible", "spool_recovery_passed",
    "embedded_provenance_verified", "meeting_quality_qualified", "overlap_quality_qualified",
    "backup_object_inventory_verified", "live_snapshot",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def exact_keys(value, keys, label):
    require(isinstance(value, dict) and set(value) == keys, f"{label}: unexpected/missing fields")


def digest(value, label):
    require(isinstance(value, str) and SHA.fullmatch(value), f"{label}: SHA-256 required")


def utc(value, label):
    require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value),
            f"{label}: UTC timestamp required")
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ValueError(f"{label}: invalid UTC timestamp") from exc


def images(value, roles):
    exact_keys(value, roles, "images")
    require(all(isinstance(v,str) and IMAGE.fullmatch(v) for v in value.values()), "exact local image IDs required")


def migrations(value):
    require(isinstance(value, dict) and value, "migration fingerprint required")
    for key, checksum in value.items():
        require(isinstance(key, str) and re.fullmatch(r"\d{4}_[a-z0-9_]+",key), "invalid migration name")
        digest(checksum, key)


def assess(receipt):
    exact_keys(receipt, {"revision","previous","candidate","observed","backup","qualification"}, "receipt")
    revision = receipt["revision"]
    require(isinstance(revision,str) and REV.fullmatch(revision), "full candidate revision required")
    previous, candidate, observed, backup, qualification = (
        receipt[k] for k in ("previous","candidate","observed","backup","qualification")
    )
    exact_keys(previous, {"images","migrations","compose_sha256","volumes"}, "previous")
    exact_keys(candidate, {"images","migrations","compose_sha256","volumes","revision"}, "candidate")
    require(candidate["revision"]==revision, "candidate revision mismatch")
    images(previous["images"], {"api","worker"})
    images(candidate["images"], ROLES)
    require(candidate["images"]["api"]==candidate["images"]["worker"], "candidate API and worker must match")
    require(candidate["images"]["native-asr"]!=candidate["images"]["api"], "native must be a distinct immutable image")
    for v in (previous,candidate):
        migrations(v["migrations"]);digest(v["compose_sha256"],"compose")
    old,new=previous["migrations"],candidate["migrations"]
    require(all(new.get(k)==v for k,v in old.items()), "existing migration changed or disappeared")
    added=set(new)-set(old)
    expected_hash=hashlib.sha256((Path(__file__).resolve().parents[1]/"services/api/src/callsight/migrations"/f"{MIGRATION}.sql").read_bytes()).hexdigest()
    require(not added or (added=={MIGRATION} and new[MIGRATION]==expected_hash),
            "unknown schema transition; reviewed migration plan required")
    exact_keys(previous["volumes"],{"db-data","minio-data","whisper-cache"},"previous volumes")
    exact_keys(candidate["volumes"],{"db-data","minio-data","whisper-cache","native-socket","native-spool"},"candidate volumes")
    for name in previous["volumes"]:
        require(candidate["volumes"][name]==previous["volumes"][name],"incumbent persistent volume changed")
    require(all(isinstance(x,str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}",x) for x in candidate["volumes"].values()),"invalid volume identity")
    require(len(set(candidate["volumes"].values()))==len(candidate["volumes"]),"shared spool/socket/persistent volume identity")
    exact_keys(observed,{"running_images","applied_versions","processing_jobs","spool_free_bytes","memory_headroom_bytes",
                         "controller_app_held","write_ingress_held","legacy_worker_stopped","incumbent_diarization",
                         "write_hold_started_utc","observed_at_utc"},"host evidence")
    require(observed["incumbent_diarization"] in ("none","pyannote"),"unknown incumbent diarization profile")
    images(observed["running_images"],{"api","worker"})
    require(observed["running_images"]==previous["images"],"observed incumbent image drift")
    applied=observed["applied_versions"]
    require(isinstance(applied,list) and len(applied)==len(set(applied)) and set(applied)==set(old),"applied migrations differ")
    for name in ("processing_jobs","spool_free_bytes","memory_headroom_bytes"):
        require(type(observed[name]) is int and observed[name]>=0,f"{name}: nonnegative integer required")
    exact_keys(backup,{"manifest_sha256","object_manifest_sha256","restored_versions","backup_restored",
                       "db_dump_sha256","restore_report_sha256","source_images","source_volumes",
                       "source_compose_sha256","captured_at_utc","restored_at_utc",
                       "backup_object_inventory_verified","live_snapshot"},"backup")
    for field in ("manifest_sha256","object_manifest_sha256","db_dump_sha256","restore_report_sha256","source_compose_sha256"):
        digest(backup[field],field)
    images(backup["source_images"], {"api","worker"})
    require(backup["source_images"]==previous["images"],"backup incumbent image mismatch")
    require(backup["source_volumes"]==previous["volumes"],"backup incumbent volume mismatch")
    require(backup["source_compose_sha256"]==previous["compose_sha256"],"backup incumbent configuration mismatch")
    held,captured,restored_at,observed_at=(utc(value,label) for value,label in (
        (observed["write_hold_started_utc"],"write hold"),
        (backup["captured_at_utc"],"backup capture"),
        (backup["restored_at_utc"],"backup restore"),
        (observed["observed_at_utc"],"host observation")))
    require(held<=captured<=restored_at<=observed_at,"backup is not bound to held and observed predecessor")

    restored=backup["restored_versions"]
    require(isinstance(restored,list) and len(restored)==len(set(restored)) and set(restored)==set(old),"backup restore schema mismatch")
    limited = qualification.get("release_scope") == "transcription_only"
    limited_fields = {"release_scope", "scope_approval_sha256", "attribution_policy_report_sha256",
                      "partial_scope_approval_sha256", "partial_policy_report_sha256", "partial_transcription_policy_verified",
                      "language_profile_report_sha256", "language_profile_guard_verified",
                      "incumbent_rollback_rehearsal_sha256", "incumbent_rollback_rehearsal_verified",
                      "speaker_attribution_disabled_verified", "transcription_meeting_quality_qualified",
                      "transcription_overlap_quality_qualified"} if limited else set()
    exact_keys(qualification,({"ci_revision","model_manifest_sha256","model_kind","language","native_full_boundary_passed",
                              "language_profile_qualified","diarization_compatible","model_manifest_verified","spool_recovery_passed",
                              "embedded_provenance_verified","meeting_quality_qualified","overlap_quality_qualified",
                              "native_provenance_sha256","meeting_report_sha256","overlap_report_sha256",
                              "provider","diarization_mode","image_ids","compose_sha256"} | limited_fields) - (
                   {"meeting_quality_qualified", "overlap_quality_qualified", "diarization_compatible"} if limited else set()),
               "qualification")
    require(qualification["ci_revision"]==revision,"CI result is for another revision")
    for field in ("model_manifest_sha256","native_provenance_sha256","meeting_report_sha256","overlap_report_sha256"):
        digest(qualification[field],field)
    images(qualification["image_ids"],ROLES)
    require(qualification["image_ids"]==candidate["images"],"qualification image identities differ")
    require(qualification["compose_sha256"]==candidate["compose_sha256"],"qualification compose fingerprint differs")
    require((qualification["provider"],qualification["diarization_mode"]) in {
        ("native_ct2_full","none"),("native_ct2_diarized","sherpa")},"provider and diarization mode mismatch")
    require(qualification["model_kind"] in {"english","multilingual-tiny","multilingual-small"},
            "explicit supported model kind required")
    require(isinstance(qualification["language"],str) and re.fullmatch(r"(auto|[a-z]{2,3})",qualification["language"]),
            "explicit language required")
    require(qualification["model_kind"]!="english" or qualification["language"]=="en","English model/language mismatch")
    expected_flags = FLAGS
    if limited:
        for field in ("scope_approval_sha256", "attribution_policy_report_sha256", "partial_scope_approval_sha256", "partial_policy_report_sha256"):
            digest(qualification[field], field)
        require(qualification["provider"] == "native_ct2_full" and qualification["diarization_mode"] == "none",
                "transcription-only scope must not activate diarization")
        require((qualification["model_kind"], qualification["language"]) == ("multilingual-small", "en"),
                "limited release only permits fixed English meeting-tested profile; Hindi, auto and mixed-language remain unqualified")
        for field in ("language_profile_report_sha256", "incumbent_rollback_rehearsal_sha256"):
            digest(qualification[field], field)
        # Do not pretend disabled speaker recognition passed the original full-feature
        # gates. This separately scoped contract demands actual transcript/overlap quality
        # and a verified no-attribution UI/API/worker policy, plus scope authorization.
        expected_flags = (FLAGS - {"meeting_quality_qualified", "overlap_quality_qualified", "diarization_compatible"}) | {
            "speaker_attribution_disabled_verified", "partial_transcription_policy_verified", "transcription_meeting_quality_qualified",
            "transcription_overlap_quality_qualified", "language_profile_guard_verified", "incumbent_rollback_rehearsal_verified"}
    all_flags={k:v for data in (observed,backup,qualification) for k,v in data.items() if k in expected_flags}
    require(set(all_flags)==expected_flags and all(type(x) is bool for x in all_flags.values()), "qualification flags must be JSON booleans")
    blocked=[k for k,v in all_flags.items() if not v]
    if not limited and observed["incumbent_diarization"]=="pyannote" and qualification["diarization_mode"]!="sherpa":
        blocked.append("incumbent mono diarization cannot be silently disabled")
    if observed["processing_jobs"]:blocked.append("active jobs must drain")
    if observed["spool_free_bytes"]<MIN_SPOOL_FREE:blocked.append("insufficient private spool disk")
    if observed["memory_headroom_bytes"]<MIN_MEMORY_HEADROOM:blocked.append("insufficient measured memory headroom")
    return {"decision":"blocked" if blocked else "eligible_for_operator_review",
            "blockers":sorted(blocked), "deployment_authorized":False, "revision":revision,
            "release_scope": "transcription_only" if limited else "full",
            "cutover_roles":["api","worker","native-asr"], "schema_added":sorted(added),
            "automatic_rollback_allowed":False,
            "rollback_requires_restored_backup":bool(added),
            "preserve_volumes":["db-data","minio-data","whisper-cache"],
            "sequence":["hold only ReplayCue under the shared controller lock",
                        "pause write ingress and drain active claims; record the hold timestamp",
                        "capture incumbent DB and objects while held, independently restore and hash the report",
                        "stage exact native/app images and verified read-only models",
                        "recheck the live hold, image identities and backup evidence before any operator-approved switch",
                        "verify identities, health, private-route denial and synthetic recording flow",
                        "keep controller paused until separate operator review"],
            "receipt_is_operator_asserted_evidence":True}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("receipt",type=Path)
    args=p.parse_args()
    try:
        with args.receipt.open("rb") as f:
            raw=f.read(65537)
        require(len(raw)<=65536,"receipt too large")
        def unique(pairs):
            result={}
            for k,v in pairs:
                require(k not in result,"duplicate receipt field")
                result[k]=v
            return result
        result=assess(json.loads(raw,object_pairs_hook=unique))
    except (OSError,ValueError,TypeError,KeyError) as exc:
        p.exit(2,f"Refused: {exc}\n")
    print(json.dumps(result,indent=2))
    return 1 if result["blockers"] else 0


if __name__=="__main__":
    raise SystemExit(main())
