"""Run installer functions in a disposable tree, with no privileged path override in production."""
from pathlib import Path
import os
import subprocess as sp
import tempfile
import unittest

PKG = Path(__file__).resolve().parents[1]
INSTALL = PKG/'install.sh'
UPGRADE = PKG/'upgrade.sh'


class Upgrade(unittest.TestCase):
    def test_syntax_and_plan(self):
        for path in (INSTALL, UPGRADE):
            sp.run(['bash', '-n', str(path)], check=True)
        plan = sp.check_output(['bash', str(INSTALL), '--dry-run', '--upgrade'], text=True)
        for word in ('DRY RUN', 'UPGRADE', 'preserve .zmap', 'DKMS'):
            self.assertIn(word, plan)
        self.assertNotIn('Unload NVIDIA', plan)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = self.root/'var/lib/zebra-v100'
        self.bin = self.root/'usr/local/bin/zebra-v100'
        self.unit = self.root/'etc/systemd/system/zebra-v100.service'
        self.ko = self.root/'lib/modules/test/updates/dkms/nvidia_rs.ko'
        self.saved = [self.root / p for p in ('lib/firmware/nvidia-rs/zebra/a.zmap',
                      'lib/firmware/nvidia-rs/zebra/b.zmap', 'etc/zebra-v100/profiles.conf',
                      'var/cache/zebra-v100/data', 'var/lib/zebra-v100/toolchain/rustc')]
        for path in self.saved + [self.bin, self.unit, self.ko, self.store/'installed', self.store/'dkms']:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('old')
        self.bin.write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> events\n')
        self.bin.chmod(0o755)
        self.old = self.bin.read_bytes()
        lib = self.root/'usr/local/lib/zebra-v100'
        lib.mkdir(parents=True)
        (lib/'qualify.py').write_text('legacy helper')
        (self.bin.parent/'zebra-v100-inspector').symlink_to('zebra-v100')
        for path in ('packaging/bin/zebra-v100', 'packaging/zebra-v100.service', 'packaging/qualify.py',
                     'packaging/zebra_inspector.py', 'packaging/zebra_doctor.py', 'packaging/zmap_tools.py',
                     'tools/rmapi_namespace_launcher.py', 'packaging/zebra-v100-inspector.desktop'):
            p = self.root/path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(self.old+b'# new\n')

    def simulate(self, state='stopped', count=0, fail='', version='1.1.0'):
        src = INSTALL.read_text()
        paths = src[src.index('name=zebra-v100 ver='):src.index('if ((EUID==0))')]
        detect = next(line for line in src.splitlines() if 'then upgrade=1' in line)
        funcs = src[src.index('stage_source()'):src.index('if ((upgrade)); then\n    . packaging/upgrade.sh')]
        script = paths+detect+'\n'+funcs+UPGRADE.read_text()
        script = script.replace('^(/usr)?/lib/modules/', '^$PWD/lib/modules/')
        for prefix in ('/usr/', '/etc/', '/var/', '/lib/firmware/'):
            script = script.replace('='+prefix, '=$PWD'+prefix).replace(' '+prefix, ' "$PWD"'+prefix)
        script = script.replace('mv -T ', 'mv ').replace('mv -fT ', 'mv -f ')
        script = 'set -eo pipefail\nupgrade=0\n'+script+r'''
[[ $upgrade == 1 && $store == "$PWD/var/lib/zebra-v100" && $bin == "$PWD/usr/local/bin/zebra-v100" ]]
k=test rust=/nonexistent
log_event() { printf '%s\n' "$*" >>events; }
stage_source() { mkdir -p "$source_dir"; }
cluster_state() { printf '%s\n' "$state"; }
systemctl() { log_event "$@"; }
depmod() { log_event depmod; }
sha256sum() { printf 'checksum\n'; }
modinfo() {
    if [[ $1 == -n ]]; then printf '%s\n' "$PWD/lib/modules/test/updates/dkms/nvidia_rs.ko"
    elif [[ $fail == foreign ]]; then printf 'unknown\n'
    else printf 'v100_zebra_auto_fastcheck: bool\npci_target: string\n'; fi
}
dkms() {
    log_event "$@"
    if [[ $1 == status ]]; then printf 'zebra-v100/%s, test, x86_64: installed\n' "$old"; fi
    if [[ $1 == "$fail" ]]; then return 44; fi
}
upgrade_zebra
'''
        result = sp.run(['bash', '-c', script], cwd=self.root, text=True, stdout=sp.PIPE, stderr=sp.STDOUT,
                        env=dict(os.environ, state=state, count=str(count), fail=fail, old=version))
        self.assertEqual(result.returncode == 0, not fail, result.stdout)
        for path in self.saved:
            self.assertEqual(path.read_text(), 'old')
        events = self.root/'events'
        self.events = events.read_text() if events.exists() else ''
        if fail:
            self.assertEqual(self.bin.read_bytes(), self.old)
            self.assertEqual(self.unit.read_text(), 'old')
            self.assertNotIn('down', self.events)
            self.assertNotIn('remove -m zebra-v100 -v '+version, self.events)
            return result.stdout
        backup, = self.store.glob('rollback-'+version+'-*')
        self.assertEqual(backup.stat().st_mode & 0o777, 0o700)
        self.assertEqual((backup/self.bin.name).read_bytes(), self.old)
        self.assertEqual((backup/'lib/zebra-v100/qualify.py').read_text(), 'legacy helper')
        self.assertEqual((backup/'passports/a.zmap').read_text(), 'old')
        self.assertEqual((backup/'config/profiles.conf').read_text(), 'old')
        for f in (self.ko, self.unit):
            self.assertEqual((backup/f.name).read_text(), 'old')
        self.assertIn('# new', self.bin.read_text())
        self.assertIn('daemon-reload', self.events)
        self.assertLess(self.events.index('build '), self.events.index('install '))
        self.assertLess(self.events.index('install '), self.events.index('remove -m zebra-v100 -v '+version))
        return result.stdout

    def test_absent(self):
        self.simulate()
        self.assertNotIn('down', self.events)
        self.assertNotIn('\nup\n', self.events)

    def test_busy(self):
        self.assertIn('sudo zebra-v100 down && sudo zebra-v100 up', self.simulate('defer', 3))
        self.assertNotIn('down', self.events)
        self.assertNotIn('\nup\n', self.events)

    def test_idle_legacy(self):
        self.simulate('idle', 1, version='1.0.3')
        self.assertLess(self.events.index('build '), self.events.index('down'))
        self.assertLess(self.events.index('down'), self.events.index('install '))
        self.assertLess(self.events.index('remove '), self.events.index('\nup\n'))

    def test_failed_build(self):
        self.simulate('idle', 1, fail='build')
        self.assertIn('remove -m zebra-v100 -v 1.1.1', self.events)
        self.assertFalse((self.root/'usr/src/zebra-v100-1.1.1').exists())

    def test_foreign(self):
        self.simulate(fail='foreign')
        self.assertNotIn('add ', self.events)
