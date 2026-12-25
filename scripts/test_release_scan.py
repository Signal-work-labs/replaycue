import json
import subprocess
import unittest
from unittest.mock import patch

from release_scan import scan_images

REV = "1" * 40
A = "sha256:" + "a" * 64
B = "sha256:" + "b" * 64
EVIDENCE = dict(revision=REV, api=A, worker=B)


def inspect(image, *, architecture="arm64", revision=REV):
    return json.dumps([{"Id": image, "Os": "linux", "Architecture": architecture,
                        "Config": {"Labels": {"org.opencontainers.image.revision": revision}}}])


class ScanTests(unittest.TestCase):
    @patch("release_scan.subprocess.run")
    @patch("release_scan.subprocess.check_output")
    def test_both_exact_images_scanned_even_on_failure(self, get, run):
        get.side_effect = [inspect(A), inspect(B)]
        run.side_effect = [subprocess.CompletedProcess([], 2), subprocess.CompletedProcess([], 0)]
        with self.assertRaisesRegex(RuntimeError, "security scan failed"):
            scan_images(EVIDENCE, REV, "/scanner")
        self.assertEqual([c.args[0][:4] for c in run.call_args_list], [
            ["/scanner", "docker:" + A, "--fail-on", "high"],
            ["/scanner", "docker:" + B, "--fail-on", "high"]])
        for call in run.call_args_list:
            self.assertEqual(call.args[0][4], "--config")
            self.assertEqual(call.kwargs["env"]["GRYPE_DB_REQUIRE_UPDATE_CHECK"], "true")

    @patch("release_scan.subprocess.run")
    @patch("release_scan.subprocess.check_output")
    def test_shared_image_is_scanned_once(self, get, run):
        get.return_value = inspect(A)
        run.return_value = subprocess.CompletedProcess([], 0)
        scan_images({**EVIDENCE, "worker": A}, REV, "/scanner")
        self.assertEqual(run.call_count, 1)

    @patch("release_scan.subprocess.run")
    @patch("release_scan.subprocess.check_output")
    def test_rejects_wrong_identity_platform_or_revision(self, get, run):
        for response in [inspect(B), inspect(A, architecture="amd64"), inspect(A, revision="2" * 40)]:
            get.return_value = response
            with self.assertRaises(ValueError):
                scan_images(EVIDENCE, REV, "/scanner")
        run.assert_not_called()

    @patch("release_scan.subprocess.check_output")
    def test_rejects_mutable_tag_or_mismatched_evidence_before_docker(self, get):
        for evidence in [{**EVIDENCE, "api": "callsight:latest"}, {**EVIDENCE, "revision": "0" * 40}, {"revision": REV, "api": A}]:
            with self.assertRaises(ValueError):
                scan_images(evidence, REV, "/scanner")
        get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
