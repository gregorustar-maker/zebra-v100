"""Synthetic Linux snapshots and portable passports; no real GPU, commands or privileges."""
import json
import os
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
CLI = PKG/'bin/zebra-v100'
DOCTOR = PKG/'zebra_doctor.py'
D = runpy.run_path(str(DOCTOR))
Z = runpy.run_path(str(PKG/'zmap_tools.py'))
RULE = '99-zebra-v100-headless.rules'
GIB = 1 << 30


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else (str(data)+'\n').encode())
    return path


def link(path, dest):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(os.path.relpath(dest, path.parent))


def configure_link(dev, width=16, speed='8.0', maximum=16):
    for key, value in [('current_link_width', width), ('max_link_width', maximum),
                       ('current_link_speed', speed+' GT/s PCIe'), ('max_link_speed', '8.0 GT/s PCIe')]:
        put(dev/key, value)


def bars(dev, size=32*GIB, start=64*GIB, flags=0x14220c, rom=True):
    lines = ['0xa0000000 0xa0ffffff 0x40200', f'{start:#018x} {start+size-1:#018x} {flags:#018x}']
    lines += ['0 0 0']*4 + ['0 0x7ffff 0x200' if rom else '0 0 0']
    return put(dev/'resource', '\n'.join(lines))


def config(control):
    data = bytearray(4096)
    struct.pack_into('<I', data, 0x100, (0x148 << 20) | 0x10001)
    struct.pack_into('<IHH', data, 0x148, 0x1000d, 0x3f, control)
    return bytes(data)


class Scratch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.root = self.tmp/'snapshot'
        self.root.mkdir()

    def cli(self, *args, script=CLI, code=0):
        proc = subprocess.run([sys.executable, '-I', script, *args], cwd=self.tmp,
                              text=True, capture_output=True, timeout=15)
        self.assertNotIn('Traceback', proc.stderr)
        self.assertEqual(proc.returncode, code, proc.stderr+proc.stdout)
        return proc.stdout


class Doctor(Scratch):
    def setUp(self):
        super().setUp()
        self.dmi = self.root/'sys/class/dmi/id'
        for field, value in [('board_vendor', 'ASUSTeK COMPUTER INC.'), ('sys_vendor', 'Acme'),
                             ('board_name', 'Board A'), ('bios_version', 'TEST-1')]:
            put(self.dmi/field, value)
        self.efi = put(self.root/'sys/firmware/efi/efivars/SecureBoot-test', b'\x07\0\0\0\0')
        self.cmd = put(self.root/'proc/cmdline', 'quiet intel_iommu=on iommu=pt secret=omit-me')
        put(self.root/'proc/sys/kernel/osrelease', '6.12-test')
        self.headers = put(self.root/'lib/modules/6.12-test/build/Makefile', '')
        self.dkms = put(self.root/'usr/sbin/dkms', 'not executed')
        self.rule = put(self.root/'etc/udev/rules.d'/RULE, (PKG/RULE).read_bytes())
        self.pci = self.root/'sys/bus/pci/devices'
        self.bridge = self.root/'sys/devices/pci0000:00/0000:00:01.0'
        configure_link(self.bridge)
        put(self.bridge/'vendor', '0x8086')
        put(self.bridge/'config', config(1))
        link(self.pci/self.bridge.name, self.bridge)
        self.dev = self.gpu(1)
        self.hw = self.dev/'hwmon/hwmon1'
        self.group = self.root/'sys/kernel/iommu_groups/1'

    def gpu(self, bus, chip='1db5', parent=None):
        dev = (parent or self.bridge)/f'0000:{bus:02x}:00.0'
        link(self.pci/dev.name, dev)
        for key, value in [('vendor', '0x10de'), ('device', '0x'+chip), ('class', '0x030200')]:
            put(dev/key, value)
        group = self.root/f'sys/kernel/iommu_groups/{bus}'
        put(group/'type', 'identity')
        link(group/'devices'/dev.name, dev)
        link(dev/'iommu_group', group)
        configure_link(dev)
        bars(dev, start=bus*64*GIB)
        put(dev/'hwmon/hwmon1/temp1_input', '42750')
        put(dev/'hwmon/hwmon1/power1_input', '48800000')
        put(dev/'nvidia_rs_zebra', f'BOARD_{bus} CACHED 8388608 7 11')
        return dev

    def report(self):
        return D['diagnose'](self.root)

    def check(self, key, status, text='', bdf=None):
        rows = [r for r in self.report()['checks'] if r['check'] == key and (not bdf or r['bdf'] == bdf)]
        self.assertTrue(any(r['status'] == status and text in r['message'] for r in rows), (key, status, text, rows))

    def test_clean_cluster_isolated_json_and_text(self):
        second = self.gpu(2, '1db4')
        bars(second, 16*GIB, 128*GIB)
        put(second/'nvidia_rs_zebra', 'BOARD_2 HEALTHY 4194304 0 23')
        put(self.tmp/'zebra_doctor.py', 'raise RuntimeError("shadow")')
        result = self.report()
        self.assertEqual(result['status'], 'PASS', result)
        self.assertEqual(result['dmi']['board_name'], 'Board A')
        self.assertEqual(result['gpus'], [self.dev.name, second.name])
        text = self.cli('doctor', '--sysroot', self.root)
        self.assertIn('16 GiB', text)
        self.assertIn('32 GiB', text)
        raw = self.cli('doctor', '--sysroot', self.root, '--json')
        self.assertNotIn('BOARD_1', raw)
        self.assertNotIn('omit-me', raw)
        self.assertEqual(json.loads(raw), result)
        self.assertEqual(self.cli('--sysroot', self.root, '--json', script=DOCTOR), raw)

    def test_installed_layout(self):
        prefix = self.tmp/'prefix'
        cli = put(prefix/'bin/zebra-v100', CLI.read_bytes())
        for module in ('zebra_doctor.py', 'zmap_tools.py'):
            put(prefix/'lib/zebra-v100'/module, (PKG/module).read_bytes())
        self.assertEqual(json.loads(self.cli('doctor', '--json', '--sysroot', self.root, script=cli)), self.report())

    def test_missing_above_4g(self):
        bars(self.dev, 1, 0, 0)
        self.check('BAR1', 'FAIL', 'Advanced -> PCI Subsystem Settings -> Above 4G Decoding = Enabled')
        self.assertEqual(json.loads(self.cli('doctor', '--sysroot', self.root, '--json', code=1))['status'], 'FAIL')
        bars(self.dev, flags=0x20000200)
        self.check('BAR1', 'FAIL', 'Unassigned')
        put(self.dmi/'board_vendor', 'Super Micro Computer, Inc.')
        self.check('BAR1', 'FAIL', 'MMIOH Base = 256G/512G')
        self.check('BAR1', 'FAIL', 'MMIO High Granularity Size')

    def test_partial_aperture_and_oem_fallbacks(self):
        bars(self.dev, 256 << 20, 3*GIB)
        put(self.dmi/'board_vendor', 'OEM')
        for vendor, key in [('Micro-Star International', 'MSI'), ('Gigabyte Technology', 'Gigabyte'),
                            ('ASRockRack', 'ASRock'), ('Dell Inc.', 'Dell'), ('Hewlett Packard Enterprise', 'HPE'),
                            ('Unknown', '64-bit MMIO')]:
            put(self.dmi/'sys_vendor', vendor)
            self.check('BAR1', 'WARN', key)
        self.check('BAR1', 'WARN', '256 MiB')
        bars(self.dev, 16*GIB)
        self.check('BAR1', 'WARN', '32 GiB')

    def test_bar0_and_invalid_resources(self):
        put(self.dev/'resource', '0 0 0\n0x123 xyz 0x200')
        self.check('BAR0', 'FAIL')
        self.check('BAR1', 'WARN', 'malformed')
        (self.dev/'resource').unlink()
        self.check('BAR0', 'WARN')

    def test_iommu_strict_is_not_a_bar_diagnosis(self):
        put(self.cmd, 'intel_iommu=on,strict iommu.strict=1 test=iommu=pt')
        put(self.group/'type', 'DMA')
        self.check('iommu', 'WARN', 'Strict')
        self.check('iommu', 'WARN', 'iommu.passthrough=1')
        self.check('iommu', 'WARN', 'VM/VFIO')
        put(self.group/'type', 'identity')
        self.check('iommu', 'PASS')
        (self.group/'type').unlink()
        self.check('iommu', 'WARN')
        for arg in ('iommu=pt', 'iommu.passthrough=1'):
            put(self.cmd, arg)
            self.check('iommu', 'PASS')
        (self.dev/'iommu_group').unlink()
        put(self.group/'type', 'DMA-FQ')
        self.check('iommu', 'WARN', 'translation reported')
        put(self.group/'type', 'blocked')
        self.check('iommu', 'WARN', 'ownership')
        shutil.rmtree(self.group)
        self.check('iommu', 'WARN', 'VT-d')

    def test_riser_and_idle_links(self):
        for width, speed, gen in [(2, '8', 3), (4, '8.0', 3), (1, '2.5', 1), (16, '5.0', 2)]:
            configure_link(self.dev, width, speed)
            self.check('link', 'WARN', f'Gen{gen} x{width} / max Gen3 x16')
        configure_link(self.dev, 8, maximum=8)
        self.check('link', 'PASS', 'Gen3 x8')
        put(self.dev/'max_link_width', 'Unknown')
        self.check('link', 'WARN', 'incomplete')

    def test_hybrid_rtx_and_four_v100s_behind_switch(self):
        put(self.dev/'device', '0x2684')
        put(self.dev/'class', '0x030000')
        put(self.dev/'resource', '0 0 0\n0 0 0')
        switch = self.bridge/'0000:02:00.0'
        put(switch/'vendor', '0x10b5')
        put(switch/'device', '0x8747')
        configure_link(switch, 4)
        put(switch/'config', config(0x0c))
        link(self.pci/switch.name, switch)
        for bus in range(3, 7):
            self.gpu(bus, parent=switch)
        result = self.report()
        self.assertEqual(len(result['gpus']), 4)
        self.assertEqual(result['other_nvidia'], [self.dev.name])
        self.assertEqual(result['status'], 'WARN')
        self.assertEqual(sum(r['check'] == 'acs' for r in result['checks']), 8)
        for bdf in result['gpus']:
            self.check('acs', 'WARN', 'PEX8747', bdf)
            self.check('link', 'WARN', 'PEX8747 [0x10b5:8747]: Gen3 x4', bdf)
        put(switch/'config', bytes(64))
        self.check('acs', 'WARN', 'ACS unknown')

    def test_switch_ids_and_egress_control(self):
        put(self.bridge/'config', config(0x20))
        for vendor, chip, model in [('10b5', '8749', 'PEX8749'), ('1000', 'c030', 'PEX88048'),
                                    ('14e4', 'ffff', 'Broadcom bridge')]:
            put(self.bridge/'vendor', '0x'+vendor)
            put(self.bridge/'device', '0x'+chip)
            self.check('acs', 'WARN', model)

    def test_acs_capability_chain(self):
        parse = D['acs_control']
        self.assertEqual(parse(config(0)), 0)  # capability bits alone are not control
        self.assertEqual(parse(config(0x20)), 0x20)
        self.assertEqual(parse(bytes(4096)), 0)
        for raw in [config(1)[:0x14f], b'\xff'*4096, config(0xffff), bytes(64)]:
            self.assertIsNone(parse(raw))
        for bad in [0x100, 0x101, 4, 0xffc]:
            data = bytearray(config(1)[:512])
            struct.pack_into('<I', data, 0x100, (bad << 20) | 1)
            self.assertIsNone(parse(data))

    def test_thermal_sensor_and_power(self):
        self.check('temperature', 'PASS', '42.75 °C')
        put(self.hw/'temp1_input', 80000)
        self.check('temperature', 'WARN', 'warn/stop')
        put(self.hw/'temp1_max', 70000)
        put(self.hw/'temp1_input', 71000)
        self.check('temperature', 'WARN')
        put(self.hw/'temp1_crit', 83000)
        put(self.hw/'temp1_input', 83000)
        self.check('temperature', 'FAIL', 'warn/stop')
        put(self.hw/'power1_input', 310000000)
        self.check('power', 'WARN', '310 W')
        put(self.hw/'temp1_input', 'N/A')
        (self.hw/'power1_input').unlink()
        self.check('temperature', 'WARN', 'No valid')
        self.check('power', 'WARN', '300 W')

    def test_hwmon_class_matching(self):
        shutil.rmtree(self.hw)
        h = self.root/'sys/class/hwmon/hwmon3'
        put(h/'temp1_input', 95000)
        link(h/'device', self.bridge)
        self.check('temperature', 'WARN')
        (h/'device').unlink()
        link(h/'device', self.dev)
        self.check('temperature', 'FAIL')

    def test_rom_is_not_inforom(self):
        bars(self.dev, rom=False)
        (self.dev/'nvidia_rs_zebra').unlink()
        self.check('rom', 'WARN', 'Expansion ROM')
        self.check('identity', 'WARN', 'InfoROM/OBD')
        put(self.dev/'rom', 'do not read')
        put(self.dev/'nvidia_rs_zebra', '- CACHED 8388608 0 1')
        self.check('rom', 'PASS')
        self.check('identity', 'WARN')
        self.assertNotIn('do not read', str(self.report()))

    def test_nouveau_and_foreign_owner(self):
        (self.root/'sys/module/nouveau').mkdir(parents=True)
        self.check('nouveau', 'WARN')
        for driver in ['nouveau', 'vfio-pci']:
            link(self.dev/'driver', self.root/'sys/bus/pci/drivers'/driver)
            self.check('driver', 'FAIL', driver)
            (self.dev/'driver').unlink()
        put(self.dev/'boot_vga', 1)
        self.check('driver', 'FAIL', 'boot display')
        put(self.dev/'driver_override', 'vfio-pci')
        self.check('override', 'FAIL', 'VFIO')

    def test_stock_version_and_dedicated_alias(self):
        version = put(self.root/'sys/module/nvidia/version', '590.00')
        self.check('nvidia', 'FAIL', '580.178.04')
        put(version, '580.178.04')
        self.check('nvidia', 'PASS')
        version.unlink()
        self.check('nvidia', 'WARN')
        version.parent.rmdir()
        put(self.root/'sys/module/nvidia_rs/version', 'local')
        link(version.parent, version.parent.with_name('nvidia_rs'))
        self.assertEqual(self.report()['status'], 'PASS')

    def test_mutter_seat0_overrides_installed_rule(self):
        put(self.dev/'drm/card3/dev', '226:3')
        state = put(self.root/'run/udev/data/c226:3', 'E:ID_SEAT=seat0')
        self.check('headless', 'WARN', 'seat0')
        put(state, 'E:ID_SEAT=seat-zebra')
        self.check('headless', 'PASS')
        self.rule.unlink()
        self.check('headless', 'WARN', 'GDM/Mutter')

    def test_secure_boot_and_build_prerequisites(self):
        put(self.efi, b'\x07\0\0\0\1')
        self.check('secure_boot', 'WARN', 'MOK')
        put(self.efi, b'\x01')
        self.check('secure_boot', 'WARN', 'unknown')
        self.headers.unlink()
        self.dkms.unlink()
        self.check('headers', 'WARN')
        self.check('dkms', 'WARN')

    def test_empty_snapshot_and_escaping_links(self):
        other = self.tmp/'empty'
        link(other/'sys', self.root/'sys')
        link(other/'proc', other/'proc')
        self.assertEqual(D['diagnose'](other)['gpus'], [])
        self.assertEqual(D['diagnose'](other)['status'], 'FAIL')
        self.assertNotIn('ASUS', str(D['diagnose'](other)))

    def test_read_only(self):
        opened = Path.open

        def guard(path, mode='r', *args, **kwargs):
            self.assertIn(mode, ('r', 'rb'))
            self.assertTrue(path.is_relative_to(self.root))
            self.assertNotIn(path.name, ('rom', 'resource0', 'resource1'))
            return opened(path, mode, *args, **kwargs)

        put(self.dev/'rom', 'disabled')
        with mock.patch.object(Path, 'open', guard), mock.patch.object(subprocess, 'Popen', side_effect=AssertionError):
            self.assertEqual(self.report()['status'], 'PASS')


class Merge(Scratch):
    def setUp(self):
        super().setUp()
        self.a, self.b, self.out = (self.root/name for name in ('a.zmap', 'b.zmap', 'out.zmap'))
        self.merge = Z['merge_zmaps']
        self.data = Z['pack'](bytes(1 << 19), 'BOARD_A')
        put(self.a, self.data)
        put(self.b, self.data)

    def test_union_crc_weight_commutativity_and_idempotence(self):
        size = 1 << 19
        put(self.a, Z['pack'](b'\x81'+bytes(size-1), 'BOARD_A'))
        put(self.b, Z['pack'](b'\x03'+bytes(size-2)+b'\x80', 'BOARD_A'))
        expected = b'\x83'+bytes(size-2)+b'\x80'
        result = self.merge(self.a, self.b, self.out)
        self.assertEqual(result, ('BOARD_A', 2, size*8, 4, zlib.crc32(expected)))
        self.assertEqual(self.out.read_bytes()[64:], expected)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)
        for i, args in enumerate([(self.b, self.a), (self.out, self.out), (self.out, self.a)]):
            repeat = self.root/str(i)
            self.merge(*args, repeat)
            self.assertEqual(repeat.read_bytes(), self.out.read_bytes())

    def test_legacy_and_v2_cli(self):
        put(self.a, Z['pack'](bytes(1 << 20), 'BOARD_A', 1))
        put(self.b, Z['pack'](b'\xff'*(1 << 20), 'BOARD_A'))
        self.assertIn('raw_bad_pfns=8388608', self.cli('zmap', 'merge', self.a, self.b, self.out))
        self.assertEqual(self.out.read_bytes(), self.b.read_bytes())
        self.assertIn('v2', self.cli('zmap', 'verify', self.out))

    def test_corruption_and_incompatible_maps(self):
        for invalid in [self.data[:63], self.data+b'X', Z['pack'](bytes(1 << 19), 'BOARD_B'),
                        Z['pack'](bytes(1 << 20), 'BOARD_A')]:
            put(self.b, invalid)
            with self.assertRaises(ValueError):
                self.merge(self.a, self.b, self.out)
        for index in (0, 12, 39, 40, 44, 52, 64, len(self.data)-1):
            bad = bytearray(self.data)
            bad[index] ^= 1
            put(self.b, bytes(bad))
            for args in [(self.a, self.b), (self.b, self.a)]:
                with self.assertRaises(ValueError):
                    self.merge(*args, self.out)
        self.assertFalse(self.out.exists())
        self.cli('zmap', 'merge', self.a, self.b, self.out, code=1)

    def test_no_clobber_or_temp_leaks(self):
        put(self.out, b'keep')
        for dest in [self.a, self.b, self.out]:
            with self.assertRaises(FileExistsError):
                self.merge(self.a, self.b, dest)
        self.assertEqual(self.out.read_bytes(), b'keep')
        self.out.unlink()
        link(self.out, self.a)
        with self.assertRaises(ValueError):
            self.merge(self.a, self.b, self.out)
        self.assertEqual(self.a.read_bytes(), self.data)
        self.out.unlink()
        with mock.patch.object(os, 'fsync', side_effect=OSError), self.assertRaises(OSError):
            self.merge(self.a, self.b, self.out)
        self.assertEqual(set(self.root.iterdir()), {self.a, self.b})


if __name__ == '__main__':
    unittest.main()
