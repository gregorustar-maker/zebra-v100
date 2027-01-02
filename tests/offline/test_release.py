"""Verify the standalone DKMS source and offline CLI, without privileges or devices."""
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class OfflineRelease(unittest.TestCase):
    def test_clean_dkms_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'dkms'
            runpy.run_path(str(ROOT / 'packaging/stage.py'))['stage'](src)
            self.assertFalse((src / 'reports').exists())
            self.assertTrue((src / 'tools/check_kernel_module.py').is_file())
            self.assertFalse(list(src.rglob('*.a')))
            self.assertFalse(list(src.rglob('*.ko')))
            self.assertIn('PACKAGE_VERSION="1.2.0"', (src / 'dkms.conf').read_text())

    def test_offline_plan(self):
        plan = subprocess.check_output(['bash', 'install.sh', '--offline', '--dry-run'],
                                       cwd=ROOT, text=True)
        self.assertNotIn('https://', plan)
        self.assertIn('1.2.0', plan)

    def test_cli_and_release_agree(self):
        version = subprocess.check_output([sys.executable, '-I', 'zebra-v100', '--version'],
                                          cwd=ROOT, text=True).strip()
        self.assertEqual('zebra-v100-' + version, runpy.run_path(str(ROOT / 'packaging/release.py'))['NAME'])


if __name__ == '__main__':
    unittest.main()
