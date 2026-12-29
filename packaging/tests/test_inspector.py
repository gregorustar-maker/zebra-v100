"""Read-only snapshot, isolated launch and native Tk (or headless widget double)."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
CLI = PKG/'bin/zebra-v100'
I = runpy.run_path(str(PKG/'zebra_inspector.py'))


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(text)+'\n')


class InspectorTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.params = self.root/'sys/module/nvidia_rs/parameters'
        self.pci = self.root/'sys/bus/pci/devices'
        self.gpu = self.pci/'0000:01:00.0'
        self.hw = self.gpu/'hwmon/hwmon0'
        for k, v in dict(vendor='0x10de', device='0x1db5', **{'class': '0x030200'},
                         current_link_width=8, max_link_width=16, current_link_speed='5.0 GT/s PCIe',
                         max_link_speed='8.0 GT/s PCIe', resource='2000 2fff 200\n0 0 0',
                         nvidia_rs_zebra='BOARD_A CACHED 8388608 2097152 37',
                         nvidia_rs_metrics='ecid=0 pbl=11 pbl_added=7 active=15 masked=16 failed=32 '
                         'open_loop=0 gr_kib=64 xbar_cap=74 xbar_khz=555000 sys_khz=600000 '
                         'nvd_khz=510000 mem_khz=877500 session_faults=8 hbm_steps=0').items():
            put(self.gpu/k, v)
        for k, v in dict(gpc_clock_mhz=1290, temp1_input=61000, temp2_input=73000,
                         temp2_label='hotspot', temp3_label='mem', temp3_input=56500,
                         power1_input=142500000, in0_input=875, gpu_util_pct=33).items():
            put(self.hw/k, v)
        put(self.params/'v100_zebra_mask', 'Y')
        put(self.params/'v100_nvlink_disable_mask', '0x10')
        put(self.params/'v100_hbm_ndiv', 82)
        put(self.params/'disable_ecc', 1)
        put(self.params/'driver_version', '580.178.04')

    def cli(self, *args):
        env = {**os.environ, 'DISPLAY': '', 'WAYLAND_DISPLAY': ''}
        return subprocess.check_output([sys.executable, '-I', CLI, *args, '--sysroot', self.root],
                                       env=env, text=True, cwd=self.root, timeout=15)

    def test_summary_json_and_fallback(self):
        report = I['collect'](self.root)
        self.assertEqual(json.loads(self.cli('info', '--json')), report)
        text = self.cli('info')
        self.assertEqual(text, I['summary'](report)+'\n')
        self.assertEqual(self.cli('gui'), text)
        for item in (*I['GROUPS'], 'Tesla V100-SXM2-32GB', 'Gen2 x8 @ Gen3 x16', '24.000 GiB',
                     '75.000%', 'InfoROM OBD', '64 KiB GR', 'L5', '555 MHz', 'BAR1', 'Unassigned'):
            self.assertIn(item, text)
        gpu, = report['gpus']
        self.assertEqual(gpu['sensors']['hbm_ndiv'], 65)  # not the requested 82
        self.assertEqual(gpu['sensors']['hbm_c'], 56.5)
        self.assertEqual(gpu['sensors']['power_w'], 142.5)
        self.assertEqual(gpu['flags'], ['ZEBRA_MASK', 'VIRTUAL_GR_64K', 'XBAR_CAP', 'NVLINK_MASK'])
        self.assertEqual(list(gpu['nvlink'].values()), ['ACTIVE']*4 + ['MASKED']*2)
        self.assertEqual(gpu['memory']['session_faults'], 8)

    def test_multiple_cards_and_local_policy(self):
        second = self.pci/'0000:02:00.0'
        for dev, chip in [(second, '1db1'), (self.pci/'0000:03:00.0', '2684')]:
            put(dev/'vendor', '0x10de')
            put(dev/'device', '0x'+chip)
            put(dev/'class', '0x030200')
        put(second/'nvidia_rs_zebra', 'ECID'+'A'*16+' CALIBRATED 4194304 0 45')
        put(second/'nvidia_rs_metrics', 'ecid=1 open_loop=1 mem_khz=702000 hbm_steps=2 '
            'test_pfn=0 test_added=1 pbl=-5 active=0 masked=16 failed=0')
        put(second/'hwmon/hwmon1/power1_input', 100000000)
        a, b = json.loads(self.cli('info', '--json'))['gpus']
        self.assertEqual(a['mode'], 'Hybrid')
        self.assertEqual(b['memory']['live_mib'], 16384-1/256)
        self.assertIsNone(b['memory']['session_faults'])
        self.assertEqual(b['id_source'], 'Silicon Fuse ECID')
        self.assertEqual(b['sensors']['hbm_mode'], 'Underclock Rescue')
        self.assertIsNone(b['sensors']['power_w'])
        self.assertEqual(b['nvlink']['L0'], 'OFF')
        self.assertNotIn('XBAR_CAP', b['flags'])
        for key in ('ECID_FUSE_ID', 'NO_PMGR_OPEN_LOOP', 'HBM_STEPDOWN'):
            self.assertIn(key, b['flags'])
            self.assertNotIn(key, a['flags'])

    def test_unknown_not_zero_and_no_sysroot_escape(self):
        put(self.gpu/'nvidia_rs_zebra', 'BOARD_A HEALTHY 4194304 5000000 -1')
        (self.gpu/'nvidia_rs_metrics').unlink()
        (self.hw/'temp1_input').unlink()
        (self.hw/'temp1_input').symlink_to(PKG/'zebra_inspector.py')
        card, = I['collect'](self.root)['gpus']
        self.assertIsNone(card['memory']['live_gib'])
        self.assertIsNone(card['sensors']['gpu_c'])
        self.assertEqual(card['flags'], [])
        self.assertEqual(I['collect'](self.root/'empty')['gpus'], [])

    def test_no_tk(self):
        with mock.patch.dict(os.environ, DISPLAY=':0'), mock.patch.dict(sys.modules, tkinter=None), \
                mock.patch('builtins.print') as output:
            args = mock.Mock(cmd='gui', sysroot=self.root, json=False)
            self.assertEqual(I['run'](args), 0)
            self.assertIn('BOARD_A', output.call_args.args[0])

    def test_window_and_refresh(self):
        try:
            import tkinter as tk
            from tkinter import ttk
        except ImportError:
            tk = ttk = None
        root = None
        if tk and (sys.platform == 'darwin' or os.getenv('DISPLAY')):
            try:
                root = tk.Tk()
            except tk.TclError:
                pass
        if root is None:
            tk, ttk, root = mock.MagicMock(), mock.MagicMock(), mock.MagicMock()
            root.after = mock.Mock()
        else:
            root.withdraw()
            self.addCleanup(root.destroy)
        window = I['Inspector'](root, tk, ttk, self.root)
        self.assertEqual(len(window.fields), 35)
        self.assertEqual(len(window.logs), 3)
        self.assertEqual(window.ratio, 75)
        put(self.hw/'temp1_input', 82000)
        window.refresh()
        self.assertEqual(window.report['gpus'][0]['sensors']['guard'], 'Critical')
        if isinstance(root, mock.Mock):
            root.after.assert_called_once_with(1000, window.tick)
        else:
            root.update_idletasks()
            self.assertEqual(root.title(), I['TITLE'])
            self.assertIn('Critical', window.logs[0].get('1.0', 'end'))
            self.assertIn('GPU 1 / 1', window.picker.get())
            with mock.patch('tkinter.filedialog.asksaveasfilename', return_value=str(self.root/'report.json')):
                window.export()
            self.assertEqual(json.loads((self.root/'report.json').read_text()), window.report)

    def test_text_and_packaging(self):
        paths = [PKG/'zebra_doctor.py', PKG/'zebra_inspector.py', PKG.parent/'README.md',
                 PKG.parent/'src/nvidia/src/gpu/nvlink_gv100.rs']
        paths.extend(PKG.parent/'docs'/name for name in ('RESCUE_CAPABILITIES.md',
                     'README_RESCUE_MATRIX_SNIPPET.md', 'CLEAN_INSTALL_GUIDE.md', 'HOW_IT_WORKS.md'))
        for path in paths:
            self.assertNotRegex(path.read_text().lower(),
                r'\b(?:clean|inspect|reseat|wiggle|replace)\b.{0,30}\b(?:sxm2|riser|contacts?|thermal pads?)\b|'
                r'потрите|спиртом|термопроклад|пошевелите|осмотр контактов|riser seating|forced airflow')
        for name in ('zebra_doctor.py', 'zebra_inspector.py', 'zmap_tools.py'):
            self.assertNotRegex((PKG/name).read_text(), r'(?i)subprocess|requests\.|urllib|socket\.|https?://|webhook|telegram')
        desktop = (PKG/'zebra-v100-inspector.desktop').read_text()
        self.assertIn('Exec=/usr/local/bin/zebra-v100 gui', desktop)
        for name in ('install.sh', 'uninstall.sh', 'stage.py', 'release.py'):
            for asset in ('zebra_inspector.py', 'zebra-v100-inspector.desktop'):
                self.assertIn(asset, (PKG/name).read_text())


if __name__ == '__main__':
    unittest.main()
