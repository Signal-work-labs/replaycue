import json
import unittest
from unittest.mock import patch

import release_preflight as release


class ReleasePreflightTests(unittest.TestCase):
    def test_legacy_two_role_preflight_refuses_native_rollout(self):
        import contextlib, io, sys
        with patch.object(sys, "argv", ["release_preflight.py", "preflight", "a" * 40]), \
             patch.object(release, "build") as build, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                release.main()
            build.assert_not_called()

    def test_image_identity_must_not_be_mutable(self):
        with patch.object(release, "command") as command:
            with self.assertRaisesRegex(ValueError, "sha256"):
                release.inspect_image("callsight-api:latest", "api")
            command.assert_not_called()

    def test_candidate_label_and_api_worker_migration_parity(self):
        api = {"image": "api", "revision": "old", "migrations": {"0001": "a"}}
        worker = {"image": "worker", "revision": "new", "migrations": {"0001": "a"}}
        with patch.object(release, "inspect_image", side_effect=[api, worker]):
            with self.assertRaisesRegex(ValueError, "revision"):
                release.pair("api", "worker", "new")
        with patch.object(release, "inspect_image", side_effect=[api, {**worker, "migrations": {"0002": "b"}}]):
            with self.assertRaisesRegex(ValueError, "identical"):
                release.pair("api", "worker")

    def test_baseline_and_candidate_use_distinct_probe_modes(self):
        image = "sha256:" + "a" * 64
        inspect = json.dumps([{"Id": image, "Config": {"Labels": {}}}])
        with patch.object(release, "command", side_effect=[inspect, "{}", inspect, "{}"]) as command:
            release.inspect_image(image, "worker")
            release.inspect_image(image, "worker", candidate=True)
        self.assertEqual(command.call_args_list[1].args[-2:], ("worker", "baseline"))
        self.assertEqual(command.call_args_list[3].args[-2:], ("worker", "candidate"))

    def test_schema_changes_never_issue_rollback_instructions(self):
        previous = {"api": "old-a", "worker": "old-w", "migrations": {"0001": "original"}}
        for migrations in ({"0001": "changed"}, {"0001": "original", "0002": "added"}, {}):
            with self.assertRaisesRegex(ValueError, "unsafe"):
                release.rollback(previous, {"migrations": migrations}, ["0001"])

    def test_applied_schema_is_required_and_matches_exactly(self):
        previous = {"api": "old-a", "worker": "old-w", "migrations": {"0001": "file"}}
        for applied in ([], ["0002"], ["0001", "0002"], ["0001", "0001"], {"0001": True}):
            with self.assertRaisesRegex(ValueError, "live DB"):
                release.rollback(previous, previous, applied)
        self.assertEqual(release.rollback(previous, previous, ["0001"]), {
            "services": {
                "api": {"image": "old-a", "pull_policy": "never"},
                "worker": {"image": "old-w", "pull_policy": "never"},
            }
        })

class NativeReleasePreflightTests(unittest.TestCase):
    def test_rollback_refuses_incomplete_candidate_and_schema_drift(self):
        import native_release_preflight as native
        old = {"api": "sha256:" + "a"*64, "worker": "sha256:" + "b"*64, "migrations": {"1": "hash"}}
        candidate = {"api": "sha256:" + "c"*64, "worker": "sha256:" + "c"*64,
                     "native-asr": "sha256:" + "d"*64, "migrations": {"1": "hash"}}
        for invalid in ({**candidate, "native-asr": "native:latest"},
                        {**candidate, "worker": old["worker"]},
                        {**candidate, "migrations": {"1": "changed"}}):
            with self.assertRaises(ValueError):
                native.rollback_plan(old, invalid, ["1"])
        with self.assertRaises(ValueError):
            native.rollback_plan(old, candidate, [])
        plan = native.rollback_plan(old, candidate, ["1"])
        self.assertEqual(plan["stop_before_restore"], ["worker", "api", "native-asr"])
        self.assertTrue(plan["native_candidate_overlay_must_be_removed"])
        self.assertFalse(plan["automatic_live_rollback_allowed"])
        self.assertEqual(plan["restore_with_original_legacy_configuration"], release.override(old))

    def test_candidate_requires_matching_exact_revision_and_migrations(self):
        import native_release_preflight as native
        rev = "a"*40
        image = "sha256:" + "b"*64
        sidecar = "sha256:" + "c"*64
        app = {"image": image, "revision": rev, "migrations": {"1": "hash"}}
        with patch.object(release, "inspect_image", side_effect=[app, {**app, "revision": "old"}]):
            with self.assertRaises(ValueError):
                native.candidate(image, sidecar, rev)
        with patch.object(release, "inspect_image", side_effect=[app, app]), patch.object(native, "inspect_native") as check:
            self.assertEqual(native.candidate(image, sidecar, rev)["native-asr"], sidecar)
            check.assert_called_once_with(sidecar, rev)


if __name__ == "__main__":
    unittest.main()
