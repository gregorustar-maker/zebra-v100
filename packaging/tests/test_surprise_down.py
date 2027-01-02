import contextlib
import io
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

PKG = Path(__file__).resolve().parents[1]


class SurpriseDown(unittest.TestCase):
    def test_release(self):
        self.assertIn('TimeoutStopSec=15s', (PKG/'zebra-v100.service').read_text().splitlines())
        self.assertEqual('zebra-v100-1.2.0', runpy.run_path(str(PKG/'release.py'))['NAME'])
        for path in ('dkms.conf', 'install.sh', 'uninstall.sh', '../version.mk', '../Cargo.toml'):
            self.assertIn('1.2.0', (PKG/path).read_text())

    def test_endpoint_loss(self):
        cli = runpy.run_path(str(PKG/'bin/zebra-v100'))
        inspector = runpy.run_path(str(PKG/'zebra_inspector.py'))
        for key, value in [('config', b'\xff'*4), ('current_link_width', b'0\n')]:
            with self.subTest(key=key), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                pci = root/'sys/bus/pci/devices'
                gpu = pci/'0000:01:00.0'
                gpu.mkdir(parents=True)
                for name, word in dict(vendor='0x10de', device='0x1db1', **{'class': '0x030200'}).items():
                    (gpu/name).write_text(word)
                (gpu/key).write_bytes(value)
                (gpu/'nvidia_rs_metrics').write_text('gpc_khz=1234000')
                d = cli['doctor']
                report = d['diagnose'](root)
                self.assertTrue(any(c['status']=='FAIL' and c.get('pcie_state')=='PCIE_LINK_DOWN'
                                    for c in report['checks']))
                view = inspector['collect'](root)
                self.assertIn('PCIE_LINK_DOWN', inspector['summary'](view))
                self.assertIsNone(view['gpus'][0]['sensors']['gpu_c'])
                state = root/'state'
                state.write_text(json.dumps(dict(drivers={gpu.name: 'nvidia'}, ready=True)))
                with patch.dict(cli['status'].__globals__, PCI=pci, STATE=state), \
                        contextlib.redirect_stdout(io.StringIO()) as out:
                    cli['status'](True)
                    self.assertIn('PCIE_LINK_DOWN', out.getvalue())
                    with self.assertRaisesRegex(SystemExit, 'PCIE_LINK_DOWN'):
                        cli['down'](True)
                    self.assertFalse(json.loads(state.read_text())['ready'])
                (gpu/key).write_bytes(b'')
                (gpu/'config').write_bytes(b'\xff'*3)
                self.assertIsNone(d['link_loss'](d['Snapshot'](root), gpu))
