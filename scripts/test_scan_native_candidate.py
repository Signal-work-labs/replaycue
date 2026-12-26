import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from scan_native_candidate import scan
from release_preflight import REV_LABEL


class NativeScanTests(unittest.TestCase):
    def test_exact_scans_and_fail_closed(self):
        revision = 'a'*40
        app, native = 'sha256:'+'b'*64, 'sha256:'+'c'*64
        evidence = dict(revision=revision, api=app, worker=app, **{'native-asr': native})
        def inspect(args, **kwargs):
            return json.dumps([dict(Id=args[-1], Os='linux', Architecture='arm64', Config={'Labels': {REV_LABEL: revision}})])
        calls = []
        def run(args, env, timeout):
            self.assertEqual(Path(args[-1]).read_text(), 'ignore: []\n')
            self.assertEqual(env['GRYPE_DB_REQUIRE_UPDATE_CHECK'], 'true')
            self.assertNotIn('GRYPE_IGNORE', env)
            calls.append(args[1:4])
            return SimpleNamespace(returncode=1 if 'medium' in args else 0)
        with patch('scan_native_candidate.subprocess.check_output', side_effect=inspect), patch('scan_native_candidate.subprocess.run', side_effect=run), patch.dict(os.environ, {'GRYPE_IGNORE':'true'}):
            with self.assertRaises(RuntimeError): scan(evidence, revision, '/scanner')
            self.assertEqual(calls, [[f'docker:{native}', '--fail-on', 'medium'], [f'docker:{app}', '--fail-on', 'high']])
            with self.assertRaises(ValueError): scan({**evidence, 'worker': 'latest'}, revision, '/scanner')
