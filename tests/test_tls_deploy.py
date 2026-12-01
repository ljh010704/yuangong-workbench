"""Check certificate deployment failures against isolated test keys; never mutate live TLS files."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('tls_deployment',ROOT/'deploy/install_tls.py');deploy=importlib.util.module_from_spec(spec);spec.loader.exec_module(deploy)

class CertificateDeploymentTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.tls=Path(self.tmp.name);self.saved=deploy.TLS;deploy.TLS=self.tls
        incoming=self.tls/'incoming';incoming.mkdir(mode=0o700)
        (self.tls/'old').mkdir();(self.tls/'current').symlink_to('old')
        command=['openssl','req','-x509','-newkey','ec','-pkeyopt','ec_paramgen_curve:P-256','-nodes','-keyout',str(incoming/'key.pem'),'-out',str(incoming/'fullchain.pem'),'-days','2','-subj','/CN=wrong.invalid','-addext','subjectAltName=DNS:wrong.invalid']
        subprocess.run(command,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def tearDown(self):deploy.TLS=self.saved;self.tmp.cleanup()
    def assertOldKept(self):
        self.assertEqual((self.tls/'current').readlink(),Path('old'))
        self.assertEqual(json.loads((self.tls/'install-status.json').read_text())['status'],'failed_previous_certificate_kept')
    def test_untrusted_or_wrong_domain_chain_is_rejected(self):
        self.assertEqual(deploy.main(),1);self.assertOldKept()
    def test_mismatched_key_is_rejected(self):
        subprocess.run(['openssl','genpkey','-algorithm','EC','-pkeyopt','ec_paramgen_curve:P-256','-out',str(self.tls/'incoming/key.pem')],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        self.assertEqual(deploy.main(),1);self.assertOldKept()
    def test_nginx_validation_failure_rolls_back_pair_and_preserves_failure_history(self):
        original=deploy.command
        def command(args):
            if args[:2]==['openssl','verify']:return b'ok'
            if args[0]==str(deploy.NGINX):raise RuntimeError('proxy configuration invalid')
            return original(args)
        with patch.object(deploy,'command',side_effect=command):self.assertEqual(deploy.main(),1)
        self.assertOldKept()
        deploy.record({'status':'reloaded','checked_at':'test-success'})
        status=json.loads((self.tls/'install-status.json').read_text())
        self.assertIn('last_failure_at',status);self.assertEqual(status['last_success_at'],'test-success')
        self.assertEqual(len((self.tls/'install-history.jsonl').read_text().splitlines()),2)

class RenewalRecordTests(unittest.TestCase):
    def test_failure_and_recovery_keep_failure_record(self):
        import runpy,shutil
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'deploy').mkdir();script=root/'deploy/check_renewal.py';shutil.copyfile(ROOT/'deploy/check_renewal.py',script)
            for code in (1,0):
                with patch('subprocess.run',return_value=SimpleNamespace(returncode=code)):
                    with self.assertRaises(SystemExit) as result:runpy.run_path(str(script),run_name='__main__')
                self.assertEqual(result.exception.code,code)
            status=json.loads((root/'runtime/tls/renewal-status.json').read_text())
            self.assertEqual(status['status'],'check_completed');self.assertIn('last_failure_at',status);self.assertIn('last_success_at',status)
            self.assertEqual(len((root/'runtime/tls/renewal-history.jsonl').read_text().splitlines()),2)
    def test_timeout_is_recorded_without_secret_output(self):
        import runpy,shutil
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'deploy').mkdir();script=root/'deploy/check_renewal.py';shutil.copyfile(ROOT/'deploy/check_renewal.py',script)
            with patch('subprocess.run',side_effect=subprocess.TimeoutExpired('acme-check',1800)):
                with self.assertRaises(SystemExit) as result:runpy.run_path(str(script),run_name='__main__')
            self.assertEqual(result.exception.code,1)
            status=json.loads((root/'runtime/tls/renewal-status.json').read_text());self.assertEqual(status['exit_code'],124)

    def test_missing_acme_client_is_recorded(self):
        import runpy,shutil
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'deploy').mkdir();script=root/'deploy/check_renewal.py';shutil.copyfile(ROOT/'deploy/check_renewal.py',script)
            with patch('subprocess.run',side_effect=FileNotFoundError('client missing')):
                with self.assertRaises(SystemExit) as result:runpy.run_path(str(script),run_name='__main__')
            self.assertEqual(result.exception.code,1)
            self.assertEqual(json.loads((root/'runtime/tls/renewal-status.json').read_text())['exit_code'],127)

if __name__=='__main__':unittest.main()
